"""Negative controls for the hosted upgrade drill."""

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import run


def invoke(old, new, *options):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = run.main(["--old", str(old), "--new", str(new), *options])
    return code, output.getvalue()


class Inputs(unittest.TestCase):
    def test_block_repair_before_sending(self):
        session = run.Session("localhost", None)
        session.read_only = True
        with patch.object(run.client, "send_on") as send, self.assertRaisesRegex(run.Failure, "recovery copy"):
            session.call("note_append", {})
        send.assert_not_called()

    def test_missing_operation_or_incomplete_discovery(self):
        tools = [{"name": name} for name in ("status", "read", "note_append")]
        for result, ending, error in ((dict(tools=tools), "\n\n", run.Unsupported),
                                      (dict(tools=tools, nextCursor="more"), "\n\n", run.Failure),
                                      (dict(tools=tools), "\n", run.Failure)):
            session = run.Session("localhost", None)
            body = json.dumps(dict(jsonrpc="2.0", id=1, result=result))
            answer = Mock(status=200, body=f"data: {body}{ending}")
            with patch.object(run.client, "send_on", return_value=answer), self.assertRaises(error) as raised:
                session.check_tools()
            self.assertIs(type(raised.exception), error)

    def test_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing"
            code, report = invoke(missing, missing)
            self.assertEqual(code, 2)
            self.assertIn("MISSING", report)

    def test_not_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "binary"
            path.touch(mode=0o600)
            code, report = invoke(path, path)
            self.assertEqual(code, 2)
            self.assertIn("non-executable", report)

    def test_unsupported(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for version in ("0.3.0", "0.2.0", "0.1.0", "99.0.0"):
                path = Path(folder) / version
                path.write_text(f"#!/bin/sh\necho exograph {version}\n")
                path.chmod(0o700)
                paths.append(path)
            for old, new in ((0, 1), (0, 2), (0, 3), (1, 2)):
                code, report = invoke(paths[old], paths[new])
                self.assertEqual(code, 3)
                self.assertIn("UNSUPPORTED", report)


BINARY = os.getenv("EXOGRAPH")


@unittest.skipUnless(BINARY, "set EXOGRAPH to run the live controls")
class StaleRollback(unittest.TestCase):
    def test_first_read_and_no_repairs(self):
        serving, post = run.serving, run.Session.post
        roots, writes = [], []
        queries = {3: [], 4: [], 5: []}

        @contextlib.contextmanager
        def track(service, binary, root, tokens, version):
            roots.append(root)
            with serving(service, binary, root, tokens, version) as sessions:
                yield sessions
            note = (root / "vaults" / run.TEAM / run.NOTE).read_text()
            self.assertEqual(note.count(run.CURRENT), int(len(roots) in (2, 3, 5)))

        def record(session, message, token=None):
            params = message.get("params", {})
            if params.get("name") == "note_append":
                writes.append(len(roots))
            if len(roots) in queries and params.get("name") in ("read", "search"):
                args = params["arguments"]
                queries[len(roots)].append((params["name"], session.token.label,
                                            args.get("vault"), args.get("note")))
            return post(session, message, token)

        with patch.object(run, "serving", track), patch.object(run.Session, "post", record):
            code, report = invoke(BINARY, BINARY, "--stale-rollback")
        self.assertEqual(code, 0, report)
        baseline, corrected, replacement, rollback, recovery = roots
        self.assertEqual(baseline, corrected)
        self.assertEqual(replacement, recovery)
        self.assertEqual(len({baseline, replacement, rollback}), 3)
        self.assertFalse(any(root.exists() for root in roots))
        self.assertEqual(writes, [1, 1, 2])
        decision = ("read", run.READER, run.TEAM, run.NOTE)
        for start, calls in queries.items():
            with self.subTest(start=start):
                self.assertEqual(calls[:1], [decision])
                self.assertEqual(calls.count(decision), 1)
        self.assertLess(report.index("rollback status OK"), report.index("PAUSE historical"))
        self.assertLess(report.index("PAUSE historical"), report.index("recovery matches receipt"))
        self.assertIn("PAUSE denied", report)
        for value in (run.SECRET, run.FIRST, run.CURRENT, "exg_"):
            self.assertNotIn(value, report)

    def test_no_fallback_after_unavailable_first_read(self):
        original = run.client.Session.call
        starts = 0
        refused = False

        def unavailable(session, tool, args):
            nonlocal starts, refused
            if session.token.label == run.READER:
                if tool == "status":
                    starts += 1
                if starts == 4 and tool == "read" and not refused:
                    refused = True
                    return False, {"error": {"code": "not_found"}}
            return original(session, tool, args)

        with patch.object(run.client.Session, "call", unavailable):
            code, report = invoke(BINARY, BINARY, "--stale-rollback")
        self.assertEqual(code, 1, report)
        self.assertIn("PAUSE decision evidence unavailable", report)
        self.assertNotIn("PAUSE historical", report)
        self.assertNotIn("rollback restricted reader", report)

    def test_reopening_the_healthy_restore_cannot_pass_recovery(self):
        serving = run.serving
        roots = []

        def stale(service, binary, root, tokens, version):
            roots.append(root)
            if len(roots) == 5:
                root = roots[3]
            return serving(service, binary, root, tokens, version)

        with patch.object(run, "serving", stale):
            code, report = invoke(BINARY, BINARY, "--stale-rollback")
        self.assertEqual(code, 1, report)
        self.assertIn("recovery status OK", report)
        self.assertIn("recovery PAUSE historical", report)
        self.assertNotIn("recovery matches receipt", report)


@unittest.skipUnless(BINARY, "set EXOGRAPH to run the live controls")
class Interrupted(unittest.TestCase):
    def test_reconcile_only_on_copies(self):
        original = run.serving
        post = run.client.Session.post
        roots, calls, lost = [], [], []

        @contextlib.contextmanager
        def track(service, binary, root, tokens, version):
            roots.append(root)
            marker = root / "index" / "before-rebuild"
            if len(roots) == 3:
                self.assertFalse(marker.exists())
            with original(service, binary, root, tokens, version) as sessions:
                yield sessions
            if len(roots) == 2:
                marker.touch()
            if len(roots) == 3:
                (root / "vaults" / run.TEAM / run.SOURCE).unlink()

        def record(session, message, token=None):
            name = message.get("params", {}).get("name")
            if name:
                calls.append((len(roots), name))
            try:
                return post(session, message, token)
            except http.client.RemoteDisconnected:
                lost.append(name)
                raise

        known = list(run.client.known)
        with patch.object(run, "serving", track), patch.object(run.client.Session, "post", record):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 0, report)
        self.assertEqual(run.client.known, known)
        self.assertEqual(lost, ["note_append"])
        old, new, rebuilt, rollback = roots
        self.assertEqual(new, rebuilt)
        self.assertEqual(len({old, new, rollback}), 3)
        self.assertFalse(any(root.exists() for root in roots))
        self.assertEqual([n for n, name in calls if name == "note_append"], [1, 1, 1])
        self.assertEqual([call for call in calls if call[0] == 1][-1][1], "note_append")
        self.assertIn("unknown", report)
        self.assertEqual(report.count("note 1 log 1"), 4)
        self.assertIn("rollback OK", report)

    def test_refused_append_is_not_a_lost_success(self):
        original = run.interrupted_append

        def stale(session, args):
            return original(session, dict(args, expected_checksum="sha256:" + "0" * 64))

        with patch.object(run, "interrupted_append", stale):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 1, report)
        self.assertIn("append not accepted", report)
        self.assertNotIn("replacement", report)

    def test_even_a_refused_retry_counts(self):
        original = run.interrupted_append

        def retry(session, args):
            receipt = original(session, args)
            ok, _ = session.call("note_append", args)
            self.assertFalse(ok)
            return receipt

        with patch.object(run, "interrupted_append", retry):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 1, report)
        self.assertIn("unexpected retry", report)

    def test_duplicate_after_rebuild(self):
        original = run.durable
        checks = 0

        def duplicate(root, receipts, token):
            nonlocal checks
            checks += 1
            if checks == 3:
                folder = root / "vaults" / run.TEAM / ".exograph/writes"
                path = next(p for p in folder.rglob("*.jsonl") if run.CURRENT in p.read_text())
                path.write_bytes(path.read_bytes() * 2)
            original(root, receipts, token)

        with patch.object(run, "durable", duplicate):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 1, report)
        self.assertIn("note 1 log 2", report)
        self.assertIn("rollback OK", report)

    def test_unsupported_replacement(self):
        original = run.Session.check_tools
        starts = 0

        def check(session):
            nonlocal starts
            if session.token.label == run.WRITER:
                starts += 1
            if starts == 2:
                raise run.Unsupported("missing operation read")
            original(session)

        with patch.object(run.Session, "check_tools", check):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 3, report)
        self.assertIn("UNSUPPORTED missing operation read", report)
        self.assertIn("rollback OK", report)

    def test_hidden_identity(self):
        original = run.client.hand
        append = run.interrupted_append
        hidden = None

        def remember(session, args):
            nonlocal hidden
            receipt = append(session, args)
            hidden = receipt["write_id"]
            return receipt

        def leak(what, token, status, sent, text, headers):
            if hidden and token.label == run.OUTSIDER:
                headers = headers + [("Extra", hidden)]
            return original(what, token, status, sent, text, headers)

        with patch.object(run.client, "hand", leak), patch.object(run, "interrupted_append", remember):
            code, report = invoke(BINARY, BINARY, "--interrupt")
        self.assertEqual(code, 1, report)
        self.assertIn("hidden write identity", report)
        self.assertNotIn(hidden, report)


@unittest.skipUnless(BINARY, "set EXOGRAPH to run the live controls")
class Live(unittest.TestCase):
    def test_close_error_still_stops_server(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(BINARY).resolve()
            service = run.host.Host(str(binary), folder)
            token = service.issue(run.READER, run.fixture.CALLERS[run.READER], "1h").token
            try:
                with self.assertRaisesRegex(OSError, "close failed"):
                    with run.serving(service, binary, service.root, {run.READER: token},
                                     run.version(binary, folder)) as sessions:
                        process = service.process
                        connection = sessions[run.READER].connection
                        connection.close()
                        connection.close = Mock(side_effect=OSError("close failed"))
                self.assertEqual(process.poll(), 0)
            finally:
                service.stop()

    def test_startup_and_rollback_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            replacement = Path(folder) / "broken"
            release = run.version(Path(BINARY).resolve(), folder)
            replacement.write_text(f'#!/bin/sh\n[ "$1" = --version ] || exit 1\necho exograph {release}\n')
            replacement.chmod(0o700)

            with patch.object(run, "observe", side_effect=[None, run.Failure("recovery mismatch")]):
                code, report = invoke(BINARY, replacement)
        self.assertEqual(code, 1, report)
        self.assertIn("server startup", report)
        self.assertIn("recovery mismatch", report)

    def test_control(self):
        original = run.serving
        roots = []

        @contextlib.contextmanager
        def track(service, binary, root, tokens, version):
            roots.append(root)
            with original(service, binary, root, tokens, version) as sessions:
                yield sessions
            if len(roots) == 2:
                # Going back on the upgraded root or copying it now must fail.
                (root / "vaults" / run.TEAM / run.SOURCE).unlink()

        with patch.object(run, "serving", track):
            code, report = invoke(BINARY, BINARY)
        self.assertEqual(code, 0, report)
        self.assertIn("CONTROL", report)
        self.assertIn("rollback OK", report)
        self.assertEqual(roots[0], roots[1])
        self.assertNotEqual(roots[1], roots[2])
        self.assertFalse(any(root.exists() for root in roots))

    def fault(self, change, expected, phase=2, caller=run.READER, options=()):
        original = run.client.Session.call
        starts = 0

        def call(session, tool, args):
            nonlocal starts
            ok, body = original(session, tool, args)
            if session.token.label == caller:
                if tool == "status":
                    starts += 1
                if starts == phase:
                    change(tool, args, body)
            return ok, body

        with patch.object(run.client.Session, "call", call):
            code, report = invoke(BINARY, BINARY, *options)
        self.assertEqual(code, 1, report)
        self.assertIn(expected, report)
        self.assertNotIn("PASS", report)
        self.assertNotIn(run.SECRET, report)
        if phase == 2:
            self.assertIn("rollback OK", report)

    def test_wrong_write_same_text(self):
        def change(tool, args, body):
            if tool == "read" and "lines" in body:
                old, new = body["lines"]
                new["write_id"] = old["write_id"]
        self.fault(change, "saved line", options=("--interrupt",))

    def test_rollback_changed_authority_same_text(self):
        def change(tool, args, body):
            if tool == "read" and args["vault"] == run.TEAM:
                body["lines"][0]["author"]["identity_trust"] = "asserted"
        self.fault(change, "PAUSE changed authority", phase=4, options=("--stale-rollback",))

    def test_rollback_changed_credential(self):
        def change(tool, args, body):
            if tool == "status":
                body["server"]["chain"] = run.fixture.CALLERS[run.OWNER]
        self.fault(change, "PAUSE changed authority", phase=4, options=("--stale-rollback",))

    def test_rollback_incomplete_denial(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.TOPIC:
                body.pop("hits")
        self.fault(change, "incomplete search", phase=4, caller=run.OUTSIDER, options=("--stale-rollback",))

    def test_recovery_wrong_correction(self):
        def change(tool, args, body):
            if tool == "read" and args["note"] == run.NOTE:
                old, new = body["lines"]
                new["write_id"] = old["write_id"]
        self.fault(change, "PAUSE changed authority", phase=5, options=("--stale-rollback",))

    def test_recovery_changed_source(self):
        def change(tool, args, body):
            if tool == "read" and args["note"] == "Retry review":
                body["text"] += "changed"
        self.fault(change, "PAUSE changed authority in citation", phase=5, options=("--stale-rollback",))

    def test_incomplete_narrow_search_after_rebuild(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.TOPIC:
                body.pop("hits")
        self.fault(change, "incomplete search", phase=3, caller=run.OUTSIDER, options=("--interrupt",))

    def test_author(self):
        def change(tool, args, body):
            if tool == "read" and "lines" in body:
                body["lines"][1]["author"]["chain"].pop(0)
        self.fault(change, "author")

    def test_server_version(self):
        def change(tool, args, body):
            if tool == "status":
                body["server"]["version"] = "different"
        self.fault(change, "hosted version")

    def test_broken_pointer(self):
        def change(tool, args, body):
            if tool == "read" and "lines" in body:
                body["lines"][1]["pointers"][0]["resolved"] = False
        self.fault(change, "replacement links")

    def test_source_after_restore(self):
        def change(tool, args, body):
            if tool == "read" and body.get("loc", {}).get("note") == run.SOURCE:
                body["text"] += "changed"
        self.fault(change, "citation", phase=3)

    def test_team_missing(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.TOPIC:
                body["hits"] = []
        self.fault(change, "team search")

    def test_incomplete_negative(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.PROBE:
                body["unindexed"] = {"notes": True}
        self.fault(change, "incomplete search")

    def test_missing_negative(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.PROBE:
                body.pop("hits")
        self.fault(change, "incomplete search")

    def test_lost_canary(self):
        def change(tool, args, body):
            if tool == "search" and args["query"] == run.PROBE:
                body["hits"] = []
        self.fault(change, "private control missing", caller=run.OWNER)

    def test_wrong_denial(self):
        def change(tool, args, body):
            if "error" in body:
                body["error"]["code"] = "internal"
        self.fault(change, "denial")

    def test_outsider_private_read(self):
        def change(tool, args, body):
            if tool == "read" and args["vault"] == run.PRIVATE:
                body["extra"] = run.SECRET
        self.fault(change, "private", caller=run.OUTSIDER)

    def test_leak(self):
        def change(tool, args, body):
            if tool == "status":
                body["extra"] = run.SECRET
        self.fault(change, "private")


if __name__ == "__main__":
    unittest.main()
