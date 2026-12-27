"""Negative controls for the hosted upgrade drill."""

import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import run


def invoke(old, new):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = run.main(["--old", str(old), "--new", str(new)])
    return code, output.getvalue()


class Inputs(unittest.TestCase):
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
            for version in ("0.2.0", "0.1.0", "99.0.0"):
                path = Path(folder) / version
                path.write_text(f"#!/bin/sh\necho exograph {version}\n")
                path.chmod(0o700)
                paths.append(path)
            for new in paths[1:]:
                code, report = invoke(paths[0], new)
                self.assertEqual(code, 3)
                self.assertIn("UNSUPPORTED", report)


BINARY = os.getenv("EXOGRAPH")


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

    def fault(self, change, expected, phase=2, caller=run.READER):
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
            code, report = invoke(BINARY, BINARY)
        self.assertEqual(code, 1, report)
        self.assertIn(expected, report)
        self.assertNotIn("PASS", report)
        self.assertNotIn(run.SECRET, report)
        if phase == 2:
            self.assertIn("rollback OK", report)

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
