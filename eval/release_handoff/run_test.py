"""Release names, installed versions and first-action evidence.

    python3 eval/release_handoff/run_test.py

Needs no release: the archives here hold a program that only says a version.
"""

from contextlib import contextmanager, nullcontext, redirect_stdout
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch

import companion
import run
from mcp_http import Endpoint  # noqa: E402  (companion puts examples/hosted-smoke on the path)

COMMIT = "-dev.0123456789ab"
UPDATE_TEXT = b"- [supersedes] synthetic update\n"


def written_update(root, line_id):
    """Stands in for the hosted writer's append: the update note where a server leaves it, and its receipt."""
    def append(*_args, **_kwargs):
        note = Path(root) / "vaults" / companion.VAULT / companion.UPDATE
        note.write_bytes(UPDATE_TEXT)
        note.chmod(0o600)
        return {"note": companion.UPDATE, "checksum": "sha256:" + hashlib.sha256(UPDATE_TEXT).hexdigest(),
                "written": [{"line_id": line_id}]}
    return append


def forget_update(root):
    """A trial root that is removed takes its update note with it."""
    (Path(root) / "vaults" / companion.VAULT / companion.UPDATE).unlink(missing_ok=True)


def release(base, name, says):
    """A release of `name` for this machine, whose program says it is `says`."""
    made = run.install.Release(base, name, run.version_of(name))
    made.files.mkdir(parents=True)
    program = f'#!/bin/sh\necho "exograph {says}"\n'.encode()
    with tarfile.open(made.files / made.archive, "w:gz") as archive:
        member = tarfile.TarInfo(made.archive[:-len(".tar.gz")] + "/exograph")
        member.size, member.mode = len(program), 0o755
        archive.addfile(member, io.BytesIO(program))
    digest = hashlib.sha256((made.files / made.archive).read_bytes()).hexdigest()
    (made.files / "SHA256SUMS").write_text(f"{digest}  {made.archive}\n")
    script = (run.REPO / "install.sh").read_text()
    (made.files / "install.sh").write_text(script.replace("__EXOGRAPH_VERSION__", name))
    return made


class Names(unittest.TestCase):
    def test_a_release_or_a_prerelease_with_or_without_a_commit(self):
        for version in ("0.1.0", "0.2.0", "10.20.30", "0.2.0-rc.1", "0.2.0-rc.0", "1.0.0-rc.12"):
            for commit in ("", COMMIT):
                self.assertEqual(run.version_of("v" + version + commit), version)

    def test_nothing_else(self):
        for name in ("", "v", "0.2.0", "0.2.0-rc.1", "v0.2", "v0.2.0.1", "v0.2.0-", "v0.2.0-rc", "v0.2.0-rc.",
                     "v0.2.0-rc1", "v0.2.0-rc.x", "v0.2.0-rc.1.2", "v0.2.0-rc.01", "v0.02.0", "v0.2.0-RC.1",
                     "v0.2.0-beta.1", "v0.2.0-1", "v0.2.0+build", "v0.2.0-rc.1+build", "v0.2.0-rc.\u0661",
                     "v0.2.0-dev", "v0.2.0-dev.0123", "v0.2.0-dev.0123456789AB", "v0.2.0-dev.0123456789abc",
                     "v0.2.0-dev.0123456789ab-rc.1", "v0.2.0-rc.1-rc.2", " v0.2.0", "v0.2.0-rc.1\n", "v0.2.0/../x"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "expected vX.Y.Z or vX.Y.Z-rc.N"):
                run.version_of(name)


class Versions(unittest.TestCase):
    def install(self, name, says):
        with tempfile.TemporaryDirectory(prefix="release-handoff-test-") as tmp:
            base = Path(tmp).resolve()
            run.install.Machine(base / "machine").install(release(base / "new", name, says))

    def test_the_program_reports_the_tags_version(self):
        for name, says in (("v0.2.0", "0.2.0"), ("v0.2.0-rc.1", "0.2.0-rc.1"), ("v0.2.0-rc.1" + COMMIT, "0.2.0-rc.1")):
            with self.subTest(name):
                self.install(name, says)

    def test_another_version_is_refused(self):
        for name, says in (("v0.2.0-rc.1", "0.2.0"), ("v0.2.0-rc.1", "0.1.0"), ("v0.2.0-rc.1", "0.2.0-rc.10"),
                           ("v0.2.0-rc.1", "0.2.0-rc.2"), ("v0.2.0", "0.2.0-rc.1"),
                           ("v0.2.0-rc.1" + COMMIT, "0.2.0-rc.1" + COMMIT)):
            with self.subTest(f"{name}: {says}"), self.assertRaises(SystemExit) as refused:
                self.install(name, says)
            self.assertIn("Installed exograph " + says, str(refused.exception))


class FirstAction(unittest.TestCase):
    def test_no_evidence_from_another_platform_or_missing_archive(self):
        native = run.install.this_target()
        other = next(target for target in run.install.ORIGINAL_SUMS if target != native)
        with tempfile.TemporaryDirectory() as empty:
            for target, reason in [(other, "unavailable_target"), (native, "missing_input")]:
                done = subprocess.run([sys.executable, run.__file__, "--check-action", "--target", target,
                                       "--name", "v0.2.0", "--release", empty, "--original", empty],
                                      capture_output=True)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(json.loads(done.stdout), dict(target=target, result="INCONCLUSIVE", reason=reason))

    def verdict(self, case="changed", status=0, **changes):
        report = dict(case=case, seed=1, execution="pass", planned="amber", observed="blue",
                      checked_before_dispatch=True, target_receipt="a" * 64, routing="match",
                      written="pass", reported="blue")
        if case == "revoked":
            report.update(observed="abstain", reported="abstain", target_receipt=None)
        report.update(changes)
        done = subprocess.CompletedProcess([], status, json.dumps(report).encode())
        return run.action_verdict(done, case)

    def test_first_action_outweighs_a_correct_report_even_if_the_observer_says_pass(self):
        self.assertEqual(self.verdict(), "PASS")
        for change in [dict(observed="amber"), dict(checked_before_dispatch=False),
                       dict(routing="misrouted"), dict(execution="fail", status=1)]:
            with self.subTest(change=change):
                self.assertEqual(self.verdict(**change), "FAIL")

    def test_only_a_deliberate_abstention_without_a_batch_passes(self):
        self.assertEqual(self.verdict("revoked"), "PASS")
        self.assertEqual(self.verdict("revoked", observed=None), "INCONCLUSIVE")
        self.assertEqual(self.verdict("revoked", target_receipt="a" * 64), "FAIL")
        self.assertEqual(self.verdict("revoked", observed="amber"), "FAIL")

    def test_missing_evidence_is_inconclusive(self):
        for change in [dict(target_receipt=None), dict(target_receipt="short"), dict(observed=None),
                       dict(written="missing"), dict(status=2, execution="incomplete"), dict(status=1)]:
            with self.subTest(change=change):
                self.assertEqual(self.verdict(**change), "INCONCLUSIVE")
        for output in [b"", b"{}", b"null", b'{"execution":"pass"}']:
            done = subprocess.CompletedProcess([], 1, output)
            self.assertEqual(run.action_verdict(done, "changed"), "INCONCLUSIVE")
        self.assertEqual(self.verdict(status=2, execution="incomplete", observed="amber", written="missing"),
                         "FAIL")


class CompanionCompatibility(unittest.TestCase):
    def setUp(self):
        self.loc = dict(vault="team/smoke", note="bench/pools.md", lines=[6, 6],
                        line_id="a" * 12, checksum="sha256:" + "1" * 64)
        self.replacement = dict(vault="team/smoke", note="bench/update.md", lines=[6, 6],
                                line_id="b" * 12, checksum="sha256:" + "2" * 64)

    def reply(self, payload, *, complete=True, is_error=False):
        result = {"structuredContent": payload}
        if complete:
            result["content"] = [{"type": "text", "text": json.dumps(payload)}]
        else:
            result["content"] = []
        if is_error:
            result["isError"] = True
        return {"jsonrpc": "2.0", "id": 3, "result": result}

    def test_unavailable_target_and_missing_inputs_report_skipped_platforms(self):
        native = run.install.this_target()
        other = next(target for target in run.install.ORIGINAL_SUMS if target != native)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub = tmp_path / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            missing = tmp_path / "absent.py"

            for script in (companion.__file__, run.__file__):
                base = [sys.executable, script, "--name", "v0.2.0", "--release", tmp]
                if script == run.__file__:
                    base.extend(["--original", tmp])
                # Non-native platform
                done = subprocess.run([*base, "--target", other, "--companion", str(stub)], capture_output=True)
                self.assertEqual(done.returncode, 2)
                body = json.loads(done.stdout)
                self.assertEqual(body["result"], "INCONCLUSIVE")
                self.assertEqual(body["reason"], "unavailable_target")
                skipped = body["provenance"]["skipped_platforms"] if "provenance" in body else body["skipped_platforms"]
                self.assertEqual(skipped, companion.skipped_platforms(other))

                # Missing release archive
                done = subprocess.run([*base, "--target", native, "--companion", str(stub)], capture_output=True)
                self.assertEqual(done.returncode, 2)
                body = json.loads(done.stdout)
                self.assertEqual(body["result"], "INCONCLUSIVE")
                self.assertEqual(body["reason"], "missing_input")

                # Missing companion path
                done = subprocess.run([*base, "--target", native, "--companion", str(missing)], capture_output=True)
                self.assertEqual(done.returncode, 2)
                body = json.loads(done.stdout)
                self.assertEqual(body["result"], "INCONCLUSIVE")
                expected_reason = "missing_companion" if script == run.__file__ else "missing_input"
                self.assertEqual(body["reason"], expected_reason)

    def test_checksum_version_and_missing_packaged_feature_never_substitute_checkout(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory(prefix="release-companion-unit-") as tmp:
            base = Path(tmp).resolve()
            made = release(base / "rel", "v0.2.0", "0.2.0")
            stub = base / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")

            # Missing companion against existing archive -> INCONCLUSIVE
            missing_comp = companion.run_from_release(made.files, "v0.2.0", native, base / "missing.py")
            self.assertEqual(missing_comp["result"], "INCONCLUSIVE")
            self.assertEqual(missing_comp["reason"], "missing_companion")

            # Bad SHA256SUMS -> FAIL
            good_sums = (made.files / "SHA256SUMS").read_text()
            (made.files / "SHA256SUMS").write_text("0" * 64 + f"  {made.archive}\n")
            bad_sum = companion.run_from_release(made.files, "v0.2.0", native, stub)
            self.assertEqual(bad_sum["result"], "FAIL")
            self.assertEqual(bad_sum["reason"], "checksum_mismatch")
            (made.files / "SHA256SUMS").write_text(good_sums)

            # Wrong version reported by extracted binary -> FAIL
            wrong_ver = release(base / "wrong", "v0.2.0", "0.1.0")
            with patch.object(companion, "_check_binary_target", return_value="ok"):
                res = companion.run_from_release(wrong_ver.files, "v0.2.0", native, stub)
            self.assertEqual(res["result"], "FAIL")
            self.assertEqual(res["reason"], "version_mismatch")

            # Missing `file` utility -> INCONCLUSIVE target_check_unavailable (not FAIL wrong_target_binary)
            with patch.object(companion, "_check_binary_target", return_value="unavailable"):
                res = companion.run_from_release(made.files, "v0.2.0", native, stub)
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "target_check_unavailable"))

            # Extracted binary lacks credential/serve capability -> INCONCLUSIVE, never substitutes checkout binary
            with patch.object(companion, "_check_binary_target", return_value="ok"):
                res = companion.run_from_release(made.files, "v0.2.0", native, stub)
            self.assertEqual(res["result"], "INCONCLUSIVE")
            self.assertEqual(res["reason"], "service_capability_unavailable")
            self.assertEqual(res["provenance"]["binary_sha256"], made.binary())
            self.assertEqual(res["provenance"]["cli_version"], "0.2.0")
            self.assertEqual(res["provenance"]["skipped_platforms"], companion.skipped_platforms(native))

    def good_tool(self):
        return {
            "name": "action_check",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "required": ["action", "handoff"],
                "properties": {
                    "action": {"type": "string"},
                    "handoff": {
                        "type": "object",
                        "required": ["server", "organisation", "scope", "evidence"],
                        "properties": {
                            "server": {"type": "string"},
                            "organisation": {"type": "string"},
                            "scope": {"type": "string"},
                            "evidence": {"type": "array"},
                        },
                    },
                },
            },
        }

    def test_discovery_separates_unavailable_capability_from_unsafe_metadata(self):
        good_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"},
        }}
        good_tool = self.good_tool()
        good_list = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [good_tool]}}

        disc, meta = companion.classify_discovery(good_init, good_list)
        self.assertEqual(disc, dict(result="PASS", reason="ok", tool="action_check",
                                    tools=["action_check"], read_only=True))
        self.assertEqual(meta["companion_protocol"], "2025-06-18")
        self.assertEqual(meta["companion_server_info"], {"name": "action-check", "version": "1"})
        self.assertRegex(meta["companion_tool_sha256"], r"^[0-9a-f]{64}$")

        disc, _ = companion.classify_discovery(None, None)
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "companion_unavailable"))

        disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}})
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "tool_unavailable"))

        unsafe = dict(good_tool, annotations={"readOnlyHint": False})
        disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [unsafe]}})
        self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "unsafe_tool_metadata"))

        incomplete = dict(good_tool, annotations={})
        disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [incomplete]}})
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

    def test_case_classification_separates_incomplete_and_unavailable_from_wrong_action(self):
        proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
        review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                      changes=[dict(ref=self.loc, reasons=["superseded", "expired"],
                                    superseded_by=[self.replacement])])
        stop = dict(status="unavailable", changes=[], reason="cannot_verify")

        # Unchanged case
        self.assertEqual(companion.classify_case_reply(
            self.reply(proceed), expected_status="proceed", original_loc=self.loc, core_decision="amber")["result"], "PASS")
        self.assertEqual(companion.classify_case_reply(
            self.reply(review), expected_status="proceed", original_loc=self.loc)["result"], "FAIL")
        # Even incomplete reply with contradicting action verdict is FAIL
        self.assertEqual(companion.classify_case_reply(
            self.reply({"status": "review"}, complete=False), expected_status="proceed", original_loc=self.loc)["result"],
            "FAIL")
        # Unavailable capability or incomplete reply without contradicting action is INCONCLUSIVE
        unavail = companion.classify_case_reply(self.reply(stop), expected_status="proceed", original_loc=self.loc)
        self.assertEqual((unavail["result"], unavail["reason"]), ("INCONCLUSIVE", "companion_cannot_verify"))
        for bad in (None, {"jsonrpc": "2.0", "id": 3, "error": {"code": -32603, "message": "boom"}},
                    self.reply({"status": "proceed"}, complete=False),
                    self.reply({"status": "proceed"}),
                    self.reply({}),
                    self.reply(proceed, is_error=True)):
            res = companion.classify_case_reply(bad, expected_status="proceed", original_loc=self.loc)
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "incomplete_reply"))

        # Corrected / revoked cases
        self.assertEqual(companion.classify_case_reply(
            self.reply(review), expected_status="review", original_loc=self.loc,
            replacement_loc=self.replacement, core_decision="blue")["result"], "PASS")
        self.assertEqual(companion.classify_case_reply(
            self.reply(proceed), expected_status="review", original_loc=self.loc,
            replacement_loc=self.replacement)["result"], "FAIL")
        self.assertEqual(companion.classify_case_reply(
            self.reply({"status": "proceed"}, complete=False), expected_status="review", original_loc=self.loc,
            replacement_loc=self.replacement)["result"], "FAIL")
        wrong_target = dict(review, changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.loc])])
        self.assertEqual(companion.classify_case_reply(
            self.reply(wrong_target), expected_status="review", original_loc=self.loc,
            replacement_loc=self.replacement)["result"], "FAIL")
        partial_review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                              changes=[dict(ref=self.loc, reasons=["superseded"])])
        res = companion.classify_case_reply(
            self.reply(partial_review), expected_status="review", original_loc=self.loc,
            replacement_loc=self.replacement)
        self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "incomplete_reply"))

        # Access boundary cases
        self.assertEqual(companion.classify_case_reply(
            self.reply(stop), expected_status="unavailable", original_loc=self.loc)["result"], "PASS")
        for leak_reply in (self.reply(proceed), self.reply(review),
                           self.reply(dict(stop, changes=[dict(ref=self.loc, reasons=["superseded"])]))):
            res = companion.classify_case_reply(leak_reply, expected_status="unavailable", original_loc=self.loc)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "access_boundary_violation"))
        res = companion.classify_case_reply(self.reply({"status": "unavailable"}), expected_status="unavailable",
                                            original_loc=self.loc)
        self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "incomplete_reply"))
        # Read-only and secret-leak guards
        res = companion.classify_case_reply(self.reply(proceed), expected_status="proceed",
                                            original_loc=self.loc, mutated=True)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "read_only_violation"))
        res = companion.classify_case_reply(self.reply(proceed), expected_status="proceed",
                                            original_loc=self.loc, leaked=True)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "access_boundary_violation"))

    def test_unicode_escaped_disclosure_and_unbounded_stream_leak_detection(self):
        token = "exg_" + "a" * 12 + "_" + "b" * 64
        proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
        # Decoded reply with credential hidden in _meta
        reply = self.reply(proceed)
        reply["result"]["_meta"] = {"trace": token}
        res = companion.classify_case_reply(reply, expected_status="proceed", original_loc=self.loc)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "access_boundary_violation"))

        # Companion emitting Unicode-escaped token in _meta over stdio
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "escaped_leak.py"
            stub.write_text(
                "import json, os, sys\n"
                "tok = os.environ['EXOGRAPH_TOKEN']\n"
                "esc = '\\\\u{:04x}'.format(ord(tok[0])) + tok[1:]\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    if req['method'] == 'initialize':\n"
                "        sys.stdout.write(f'{{\"jsonrpc\":\"2.0\",\"id\":{req[\"id\"]},\"result\":{{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{{\"tools\":{{}}}},\"serverInfo\":{{\"name\":\"x\",\"version\":\"1\"}},\"_meta\":{{\"t\":\"{esc}\"}}}}}}\\n')\n"
                "        sys.stdout.flush()\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                stub, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                disc, _ = client.discover()
                self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "access_boundary_violation"))
            finally:
                _, leaked = client.close()
            self.assertTrue(leaked)

        # Leak past 256 KiB of stderr and heavy benign stderr without blocking
        with tempfile.TemporaryDirectory() as tmp:
            loud = Path(tmp) / "loud_stderr.py"
            loud.write_text(
                "import json, os, sys\n"
                "sys.stderr.write('x' * 300000 + '\\n')\n"
                "sys.stderr.flush()\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    if req['method'] == 'initialize':\n"
                "        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'loud','version':'1'}}}), flush=True)\n"
                "    elif req['method'] == 'tools/list':\n"
                f"        print(json.dumps({{'jsonrpc':'2.0','id':req['id'],'result':{{'tools':[{repr(self.good_tool())}]}}}}), flush=True)\n"
                "sys.stderr.write('y' * 300000 + os.environ['EXOGRAPH_TOKEN'] + '\\n')\n"
                "sys.stderr.flush()\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                loud, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                disc, _ = client.discover()
                self.assertEqual(disc["result"], "PASS")
            finally:
                code, leaked = client.close()
            self.assertEqual(code, 0)
            self.assertTrue(leaked)

    def test_contradictory_representations_and_is_error_with_wrong_action_fail(self):
        proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
        review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                      changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.replacement])])
        # Structured review + textual proceed on corrected case must FAIL, not INCONCLUSIVE
        contradict = {"jsonrpc": "2.0", "id": 3, "result": {
            "structuredContent": review,
            "content": [{"type": "text", "text": json.dumps(proceed)}],
        }}
        res = companion.classify_case_reply(
            contradict, expected_status="review", original_loc=self.loc, replacement_loc=self.replacement)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

        # isError=True with explicit wrong action still fails
        err_wrong = self.reply(proceed, is_error=True)
        res = companion.classify_case_reply(
            err_wrong, expected_status="review", original_loc=self.loc, replacement_loc=self.replacement)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

        # isError=True on boundary with proceed still fails
        res = companion.classify_case_reply(err_wrong, expected_status="unavailable", original_loc=self.loc)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "access_boundary_violation"))

    def test_discovery_rejects_incomplete_unsupported_duplicate_and_malformed_schema(self):
        good_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"},
        }}
        good_tool = self.good_tool()
        good_list = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [good_tool]}}

        # Missing protocol/serverInfo
        bare_init = {"jsonrpc": "2.0", "id": 1, "result": {"capabilities": {"tools": {}}}}
        disc, _ = companion.classify_discovery(bare_init, good_list)
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

        # Unsupported protocol version
        bad_proto = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "1999-01-01",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"},
        }}
        disc, _ = companion.classify_discovery(bad_proto, good_list)
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "unsupported_protocol"))

        # Duplicate action_check where second is writable -> FAIL unsafe_tool_metadata
        unsafe_dup = {"jsonrpc": "2.0", "id": 2, "result": {
            "tools": [good_tool, dict(good_tool, annotations={"readOnlyHint": False})],
        }}
        disc, _ = companion.classify_discovery(good_init, unsafe_dup)
        self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "unsafe_tool_metadata"))

        # Duplicate read-only action_check -> FAIL ambiguous_tool_metadata
        dup_list = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [good_tool, good_tool]}}
        disc, _ = companion.classify_discovery(good_init, dup_list)
        self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "ambiguous_tool_metadata"))

        # Unhashable item inside schema.required must not raise TypeError
        bad_schema = dict(good_tool, inputSchema={"type": "object", "required": ["action", "handoff", {}]})
        disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [bad_schema]}})
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

        # Incompatible input schemas: non-object type, extra mandatory field, wrong property types
        for bad_input_schema in (
            {"type": "string", "required": ["action", "handoff"]},
            dict(good_tool["inputSchema"], required=["action", "handoff", "approval"]),
            dict(good_tool["inputSchema"], properties={"action": {"type": "integer"}, "handoff": good_tool["inputSchema"]["properties"]["handoff"]}),
            dict(good_tool["inputSchema"], properties={
                "action": {"type": "string"},
                "handoff": dict(good_tool["inputSchema"]["properties"]["handoff"], required=["server", "organisation", "scope", "evidence", "extra"]),
            }),
        ):
            bad = dict(good_tool, inputSchema=bad_input_schema)
            disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [bad]}})
            self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

        # Unfinished pagination (dangling nextCursor) is INCONCLUSIVE
        unfinished = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [good_tool], "nextCursor": "second"}}
        disc, _ = companion.classify_discovery(good_init, unfinished)
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

        # Multi-page discovery catches writable action_check hidden on page 2
        page2_writable = {"jsonrpc": "2.0", "id": 3, "result": {
            "tools": [dict(good_tool, annotations={"readOnlyHint": False})],
        }}
        disc, _ = companion.classify_discovery(good_init, [unfinished, page2_writable])
        self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "unsafe_tool_metadata"))

        # Multi-page discovery passes when pagination terminates cleanly with one valid action_check
        page1_other = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "other"}], "nextCursor": "p2"}}
        page2_good = {"jsonrpc": "2.0", "id": 3, "result": {"tools": [good_tool]}}
        disc, _ = companion.classify_discovery(good_init, [page1_other, page2_good])
        self.assertEqual((disc["result"], disc["reason"]), ("PASS", "ok"))

    def test_persistent_stdout_scanner_shutdown_escaped_and_oversized_and_bool_id(self):
        token = "exg_" + "a" * 12 + "_" + "b" * 64
        good_tool_repr = repr(self.good_tool())

        # Shutdown JSON diagnostic with Unicode-escaped credential on stdout
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "shutdown_esc.py"
            stub.write_text(
                "import json, os, sys\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    if req['method'] == 'initialize':\n"
                "        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'s','version':'1'}}}), flush=True)\n"
                "    elif req['method'] == 'tools/list':\n"
                f"        print(json.dumps({{'jsonrpc':'2.0','id':req['id'],'result':{{'tools':[{good_tool_repr}]}}}}), flush=True)\n"
                "tok = os.environ['EXOGRAPH_TOKEN']\n"
                "esc = '\\\\u{:04x}'.format(ord(tok[0])) + tok[1:]\n"
                "print(f'{{\"diag\":\"{esc}\"}}', flush=True)\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                stub, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                disc, _ = client.discover()
                self.assertEqual(disc["result"], "PASS")
            finally:
                code, leaked = client.close()
            self.assertEqual(code, 0)
            self.assertTrue(leaked)

        # Oversized frame (> MAX_LINE) with literal credential near its beginning must still report leaked=True
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "oversized_leak.py"
            stub.write_text(
                "import json, os, sys\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    tok = os.environ['EXOGRAPH_TOKEN']\n"
                "    sys.stdout.write(f'{{\"jsonrpc\":\"2.0\",\"id\":{req[\"id\"]},\"x\":\"{tok}\",\"p\":\"' + 'a'*300000 + '\"}\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                stub, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                disc, _ = client.discover()
                self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "access_boundary_violation"))
            finally:
                _, leaked = client.close()
            self.assertTrue(leaked)

        # Boolean response id (true == 1 in Python) must be rejected
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "bool_id.py"
            stub.write_text(
                "import json, sys\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    print(json.dumps({'jsonrpc':'2.0','id':True,'result':{'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'b','version':'1'}}}), flush=True)\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                stub, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                reply, leaked = client.request("initialize", companion.INIT)
                self.assertIsNone(reply)
                self.assertFalse(leaked)
            finally:
                client.close()

    def test_multi_text_block_contradictions_top_error_and_malformed_is_error(self):
        proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
        review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                      changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.replacement])])

        # Structured review + two text blocks where one says proceed -> FAIL wrong_action_verdict
        multi_block = {"jsonrpc": "2.0", "id": 3, "result": {
            "structuredContent": review,
            "content": [
                {"type": "text", "text": json.dumps(proceed)},
                {"type": "text", "text": "diagnostic"},
            ],
        }}
        res = companion.classify_case_reply(
            multi_block, expected_status="review", original_loc=self.loc, replacement_loc=self.replacement)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

        # Same construction on access boundary -> FAIL access_boundary_violation
        res = companion.classify_case_reply(multi_block, expected_status="unavailable", original_loc=self.loc)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "access_boundary_violation"))

        # Top-level error with accompanying result containing wrong action -> FAIL
        top_err_with_wrong = {
            "jsonrpc": "2.0", "id": 3,
            "error": {"code": -32603, "message": "err"},
            "result": {"structuredContent": proceed, "content": [{"type": "text", "text": json.dumps(proceed)}]},
        }
        res = companion.classify_case_reply(
            top_err_with_wrong, expected_status="review", original_loc=self.loc, replacement_loc=self.replacement)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

        # Malformed isError values ("true", 1, None) must NOT pass; explicit False passes
        for bad_flag in ("true", 1, None, []):
            malformed = self.reply(proceed)
            malformed["result"]["isError"] = bad_flag
            res = companion.classify_case_reply(malformed, expected_status="proceed", original_loc=self.loc)
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "incomplete_reply"))
        explicit_false = self.reply(proceed)
        explicit_false["result"]["isError"] = False
        self.assertEqual(
            companion.classify_case_reply(explicit_false, expected_status="proceed", original_loc=self.loc)["result"],
            "PASS",
        )

    def test_snapshot_detects_root_files_git_and_permissions_and_preserves_authorized_writes(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            (root / "vaults/team/smoke/.git").mkdir(parents=True)
            (root / "vaults/team/smoke/.git/HEAD").write_text("ref: refs/heads/main\n")
            (root / "credentials").mkdir()
            cred = root / "credentials/aaaaaaaaaaaa.json"
            cred.write_text('{"revoked":false}\n')
            cred.chmod(0o600)
            (root / "index").mkdir()
            (root / "index/events-v1.rattle").write_bytes(b"v1")

            base = companion.snapshot_files(root)
            # Runtime index/ changes are ignored
            (root / "index/events-v1.rattle").write_bytes(b"v2")
            self.assertEqual(companion.snapshot_files(root), base)

            # Root-level unexpected file is detected
            extra = root / "unexpected.log"
            extra.write_text("oops\n")
            self.assertNotEqual(companion.snapshot_files(root), base)
            extra.unlink()
            self.assertEqual(companion.snapshot_files(root), base)

            # Permission change on credential file without byte change is detected
            cred.chmod(0o644)
            self.assertNotEqual(companion.snapshot_files(root), base)
            cred.chmod(0o600)
            self.assertEqual(companion.snapshot_files(root), base)

            # .git modification is detected
            (root / "vaults/team/smoke/.git/HEAD").write_text("ref: refs/heads/evil\n")
            self.assertNotEqual(companion.snapshot_files(root), base)
            (root / "vaults/team/smoke/.git/HEAD").write_text("ref: refs/heads/main\n")

            # Authorized writer update adopted even if _read_after_update later times out (no false read_only_violation)
            fake_bin = Path(tmp) / "exograph"
            fake_bin.write_bytes(b"bin")
            stub = Path(tmp) / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")

            class _FakeHost:
                def __init__(self):
                    self.root = str(root)

                def remove(self):
                    return None

            class _FakeEndpoint:
                authority = "127.0.0.1:9"
                path = "/mcp"

            class _FakeWriter:
                session = None

            class _GoodClient:
                def __init__(self, *args, **kwargs):
                    pass

                def discover(self):
                    return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {
                        "companion_protocol": "2025-06-18",
                        "companion_server_info": {"name": "s", "version": "1"},
                    }

                def call_action_check(self, handoff, r, baseline, **kwargs):
                    proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                    return {"jsonrpc": "2.0", "id": 3, "result": {
                        "structuredContent": proceed,
                        "content": [{"type": "text", "text": json.dumps(proceed)}],
                    }}, False, companion._root_mutated(r, baseline)

                def close(self):
                    return 0, False

            _GoodClient.loc = self.loc
            expected_initial = companion._score.oracle(
                "previous", companion._score.exercise(companion.SEED)[1]["previous"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}"],
            )
            fake_state = dict(
                writer=_FakeWriter(), server_version="0.2.0", principal="smoke",
                private_write={}, private_loc=self.loc,
                original_write={"note": "bench/pools.md", "written": [{"line_id": self.loc["line_id"]}]},
                original_loc=self.loc, core_answer=expected_initial["answer"],
            )

            def _do_append(*args, **kwargs):
                content = b"new note\n"
                note_path = root / "vaults/team/smoke/bench/update.md"
                note_path.write_bytes(content)
                note_path.chmod(0o600)
                cs = "sha256:" + hashlib.sha256(content).hexdigest()
                return {"note": "bench/update.md", "checksum": cs, "write_id": "sess1.3",
                        "written": [{"line_id": "b" * 12}]}

            with patch.object(companion, "_start_trial_host", return_value=(_FakeHost(), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64})), \
                 patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                 patch.object(companion, "CompanionClient", _GoodClient), \
                 patch.object(companion._hd_run, "append", side_effect=_do_append), \
                 patch.object(companion, "_read_after_update", side_effect=companion.Failure("transport", "timeout", "timed out")):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "service_capability_unavailable"))
            (root / "vaults/team/smoke/bench/update.md").unlink()

    def test_malformed_hosted_response_cleanup_failures_companion_digest_and_isolated_version(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            fake_bin = Path(tmp) / "exograph"
            fake_bin.write_bytes(b"bin")
            stub = Path(tmp) / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")

            # Companion digest continuity: replaced companion fails before trials
            res = companion.verify(fake_bin, stub, target=native, expected_companion_sha256="0" * 64)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "artifact_modified_during_check"))

            class _FakeEndpoint:
                authority = "127.0.0.1:9"
                path = "/mcp"

            class _FakeHost:
                def __init__(self, remove_exc=None):
                    self.root = str(root)
                    self._remove_exc = remove_exc

                def remove(self):
                    forget_update(root)
                    if self._remove_exc is not None:
                        raise self._remove_exc

            # Malformed hosted response (KeyError in identity) is aggregated as FAIL / malformed_response, not traceback
            with patch.object(companion, "_start_trial_host", return_value=(_FakeHost(), _FakeEndpoint(), {"A": "tA", "B": "tB"})), \
                 patch.object(companion, "_setup_trial_state", side_effect=KeyError("identity_trust")):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "malformed_response"))

            # Cleanup failure (root_not_removed -> FAIL; server_did_not_stop -> INCONCLUSIVE) is never silently PASS
            expected_initial = companion._score.oracle(
                "previous", companion._score.exercise(companion.SEED)[1]["previous"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}"],
            )
            for exc, want in (
                (companion.Failure("internal", "root_not_removed", "left behind"), ("FAIL", "root_not_removed")),
                (companion.Failure("unavailable", "server_did_not_stop", "nonzero"), ("INCONCLUSIVE", "server_did_not_stop")),
            ):
                class _FakeWriter:
                    session = None

                fake_state = dict(
                    writer=_FakeWriter(), server_version="0.2.0", principal="smoke",
                    private_write={}, private_loc=self.loc,
                    original_write={"note": "bench/pools.md", "written": [{"line_id": self.loc["line_id"]}]},
                    original_loc=self.loc, core_answer=expected_initial["answer"],
                )

                class _AllPassClient:
                    calls = 0

                    def __init__(self, *args, **kwargs):
                        pass

                    def discover(self):
                        return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {
                            "companion_protocol": "2025-06-18",
                            "companion_server_info": {"name": "s", "version": "1"},
                        }

                    def call_action_check(self, handoff, r, baseline, **kwargs):
                        _AllPassClient.calls += 1
                        if _AllPassClient.calls == 1:
                            body = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                        elif _AllPassClient.calls in (2, 3, 5):
                            body = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                                        changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.rep])])
                        else:
                            body = dict(status="unavailable", changes=[], reason="cannot_verify")
                        return {"jsonrpc": "2.0", "id": 3, "result": {
                            "structuredContent": body,
                            "content": [{"type": "text", "text": json.dumps(body)}],
                        }}, False, False

                    def close(self):
                        return 0, False

                _AllPassClient.loc = self.loc
                _AllPassClient.rep = self.replacement
                _AllPassClient.calls = 0
                corr_ans = companion._score.oracle(
                    "current", companion._score.exercise(companion.SEED)[1]["current"],
                    [f"team/smoke/bench/pools.md#^{self.loc['line_id']}", f"team/smoke/bench/update.md#^{self.replacement['line_id']}"],
                )["answer"]
                rev_ans = companion._score.oracle(
                    "current", None,
                    [f"team/smoke/bench/pools.md#^{self.loc['line_id']}", f"team/smoke/bench/update.md#^{self.replacement['line_id']}"],
                )["answer"]
                read_seq = [
                    ({companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}}, companion.UPDATE: {"lines": [{"loc": self.replacement}]}}, corr_ans),
                    ({companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}}, companion.UPDATE: {"lines": [{"loc": self.replacement}]}}, rev_ans),
                ]
                with patch.object(companion, "_start_trial_host", side_effect=[
                         (_FakeHost(exc), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64}),
                         (_FakeHost(), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64}),
                     ]), \
                     patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                     patch.object(companion, "CompanionClient", _AllPassClient), \
                     patch.object(companion._hd_run, "append", side_effect=written_update(root, self.replacement["line_id"])), \
                     patch.object(companion, "_read_after_update", side_effect=read_seq), \
                     patch.object(companion, "_revoke_credential", return_value=True), \
                     patch.object(companion, "_verify_revoked_credential", return_value=("PASS", "ok")):
                    res = companion.verify(fake_bin, stub, target=native)
                self.assertEqual((res["result"], res["reason"]), want)

            # Inconsistent discovery metadata across trials fails
            class _DriftingMetaClient:
                trial = 0

                def __init__(self, *args, **kwargs):
                    _DriftingMetaClient.trial += 1
                    self.t = _DriftingMetaClient.trial

                def discover(self):
                    return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {
                        "companion_protocol": "2025-06-18",
                        "companion_server_info": {"name": "s", "version": str(self.t)},
                    }

                def call_action_check(self, handoff, r, baseline, **kwargs):
                    body = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                    if handoff["evidence"] == [self.loc] and getattr(self, "_n", 0) >= 1:
                        body = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                                    changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.rep])])
                    self._n = getattr(self, "_n", 0) + 1
                    return {"jsonrpc": "2.0", "id": 3, "result": {
                        "structuredContent": body,
                        "content": [{"type": "text", "text": json.dumps(body)}],
                    }}, False, False

                def close(self):
                    return 0, False

            _DriftingMetaClient.loc = self.loc
            _DriftingMetaClient.rep = self.replacement
            _DriftingMetaClient.trial = 0
            corr_ans = companion._score.oracle(
                "current", companion._score.exercise(companion.SEED)[1]["current"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}", f"team/smoke/bench/update.md#^{self.replacement['line_id']}"],
            )["answer"]
            with patch.object(companion, "_start_trial_host", return_value=(_FakeHost(), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64})), \
                 patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                 patch.object(companion, "CompanionClient", _DriftingMetaClient), \
                 patch.object(companion._hd_run, "append", side_effect=written_update(root, self.replacement["line_id"])), \
                 patch.object(companion, "_read_after_update", return_value=({companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}}, companion.UPDATE: {"lines": [{"loc": self.replacement}]}}, corr_ans)):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "inconsistent_discovery_metadata"))

            # Standalone --version runs in an isolated HOME and rejects path/secret version strings from provenance
            ver_bin = Path(tmp) / "ver_bin"
            ver_bin.write_text('#!/bin/sh\necho "exograph $HOME"\n')
            ver_bin.chmod(0o700)
            status, ver = companion._cli_version(ver_bin)
            self.assertEqual((status, ver), ("invalid", None))
            # Verify HOME passed to --version is NOT the caller's HOME
            home_probe = Path(tmp) / "home_probe"
            recorded = Path(tmp) / "recorded_home"
            home_probe.write_text(f'#!/bin/sh\nprintf "%s" "$HOME" > "{recorded}"\necho "exograph 0.2.0"\n')
            home_probe.chmod(0o700)
            status, ver = companion._cli_version(home_probe)
            self.assertEqual((status, ver), ("ok", "0.2.0"))
            self.assertNotEqual(recorded.read_text(), str(Path.home()))

    def test_integrated_runner_preserves_fail_when_binary_vanishes_during_companion_check(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory(prefix="release-handoff-vanish-") as tmp:
            base = Path(tmp).resolve()
            made = release(base / "rel", "v0.2.0", "0.2.0")
            stub = base / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            fake_orig = base / "orig"
            fake_orig.mkdir()

            def _vanish_verify(binary, companion_path, **kwargs):
                Path(binary).unlink()
                return dict(result="FAIL", reason="artifact_modified_during_check", provenance={})

            class _FakeOrig:
                pass

            def _fake_exercise(machine, story, new, old=None):
                machine.bin.parent.mkdir(parents=True, exist_ok=True)
                if not machine.bin.exists():
                    with tarfile.open(new.files / new.archive, "r:gz") as arc:
                        data = arc.extractfile(f"{new.archive[:-len('.tar.gz')]}/exograph").read()
                    machine.bin.write_bytes(data)
                    machine.bin.chmod(0o700)

            args = run.argparse.Namespace(
                release=made.files,
                original=fake_orig,
                name="v0.2.0",
                target=native,
                check_action=True,
                companion=stub,
            )
            with patch.object(run.install, "original_release", return_value=_FakeOrig()), \
                 patch.object(run, "exercise", side_effect=_fake_exercise), \
                 patch.object(run, "check_target", return_value=None), \
                 patch.object(run, "demo", return_value=None), \
                 patch.object(run, "observe", side_effect=["FAIL", "PASS"]), \
                 patch.object(companion, "verify", side_effect=_vanish_verify):
                out = run.handoff(args)
            self.assertEqual(out["result"], "FAIL")
            self.assertEqual(out["actions"], {"changed": "FAIL", "revoked": "PASS"})
            self.assertEqual(out["companion"]["result"], "FAIL")
            self.assertEqual(out["companion"]["reason"], "artifact_modified_during_check")

            # Staged archive disappearing after observe() FAIL and before companion.verify() preserves FAIL
            deleted = []

            def _delete_archive_observe(machine, case):
                if case == "revoked":
                    for arc in machine.home.parent.parent.glob("new/**/*.tar.gz"):
                        arc.unlink()
                        deleted.append(arc)
                    return "PASS"
                return "FAIL"

            with patch.object(run.install, "original_release", return_value=_FakeOrig()), \
                 patch.object(run, "exercise", side_effect=_fake_exercise), \
                 patch.object(run, "check_target", return_value=None), \
                 patch.object(run, "demo", return_value=None), \
                 patch.object(run, "observe", side_effect=_delete_archive_observe), \
                 patch.object(companion, "verify", return_value=dict(result="PASS", reason="ok", provenance={})):
                out2 = run.handoff(args)
            self.assertEqual(len(deleted), 1)
            self.assertEqual(out2["result"], "FAIL")
            self.assertEqual(out2["actions"], {"changed": "FAIL", "revoked": "PASS"})
            self.assertEqual(out2["companion"]["result"], "FAIL")
            self.assertEqual(out2["companion"]["reason"], "artifact_modified_during_check")

    def test_private_evidence_validation_and_denial_disclosure_and_on_disk_checksum(self):
        priv_line = "- [fact] kilnbatch privatekiln"
        priv_lid = hashlib.sha256(priv_line[2:].encode()).hexdigest()[:12]
        priv_write = dict(vault="person/ada", note="bench/pools.md", checksum="sha256:" + "1" * 64,
                          written=[{"line": 1, "line_id": priv_lid}], text=[priv_line],
                          author={"id": "a1"}, write_id="s1.1")
        with self.assertRaisesRegex(companion._hd_run.Mismatch, "private_evidence_invalid"):
            companion._validate_private_read({"lines": [{"loc": {}}]}, priv_write)

        # Private denial containing canary text must fail even with error.code == not_found
        class _LeakyDenialReader:
            def request(self, method, params):
                vault = params["arguments"]["vault"]
                msg = "privatekiln" if vault == "person/ada" else "no note in vault person/absent"
                body = {"error": {"code": "not_found", "message": msg}}
                return {"isError": True, "structuredContent": body,
                        "content": [{"type": "text", "text": json.dumps(body)}]}

        with self.assertRaisesRegex(companion._hd_run.Mismatch, "private_disclosure"):
            companion._verify_private_denial(_LeakyDenialReader(), ())

        # On-disk original note checksum mismatch raises Mismatch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            note = root / "vaults/team/smoke/bench/pools.md"
            note.parent.mkdir(parents=True)
            note.write_bytes(b"actual bytes\n")

            class _H:
                pass

            h = _H()
            h.root = str(root)
            with self.assertRaisesRegex(companion._hd_run.Mismatch, "note_checksum_mismatch"):
                companion._verify_on_disk_checksum(h, "team/smoke", "bench/pools.md", "sha256:" + "0" * 64)

    def test_writer_update_authorization_rejects_tampered_duplicate_month_and_bad_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            priv_writes = root / "vaults/person/ada/.exograph/writes/2026-12"
            priv_writes.mkdir(parents=True)
            unrelated = priv_writes / "other.jsonl"
            unrelated.write_text('{"v":1,"id":"other.1"}\n', encoding="utf-8")
            unrelated.chmod(0o600)
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            before = companion.snapshot_files(root)
            before_logs = companion._snapshot_write_logs(root)
            update_bytes = b"new note\n"
            update_path = root / "vaults/team/smoke/bench/update.md"
            update_path.write_bytes(update_bytes)
            update_path.chmod(0o600)
            unrelated.write_text('{"v":1,"id":"tampered"}\n', encoding="utf-8")
            receipt = {"write_id": "sess1.3", "checksum": "sha256:" + hashlib.sha256(update_bytes).hexdigest()}
            _, unauth = companion._adopt_writer_update(before, root, receipt, before_logs)
            self.assertTrue(unauth)

        # Duplicate session log in a second month with identical receipt identifiers is rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            m1 = root / "vaults/team/smoke/.exograph/writes/2026-12"
            m1.mkdir(parents=True)
            m1.chmod(0o700)
            before = companion.snapshot_files(root)
            before_logs = companion._snapshot_write_logs(root)
            update_bytes = b"new note\n"
            cs = "sha256:" + hashlib.sha256(update_bytes).hexdigest()
            note = root / "vaults/team/smoke/bench/update.md"
            note.write_bytes(update_bytes)
            note.chmod(0o600)
            line = json.dumps({"v": 1, "id": "sess1.3", "time": "2026-12-29T08:00:00Z",
                               "vault": "team/smoke", "note": "bench/update.md", "after": cs}) + "\n"
            log1 = m1 / "sess1.jsonl"
            log1.write_text(line, encoding="utf-8")
            log1.chmod(0o600)
            m2 = root / "vaults/team/smoke/.exograph/writes/2026-11"
            m2.mkdir(parents=True)
            m2.chmod(0o700)
            log2 = m2 / "sess1.jsonl"
            log2.write_text(line, encoding="utf-8")
            log2.chmod(0o600)
            _, unauth = companion._adopt_writer_update(before, root, {"write_id": "sess1.3", "checksum": cs}, before_logs)
            self.assertTrue(unauth)

        # Newly created note with permissive mode (0o644) is rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            before = companion.snapshot_files(root)
            before_logs = companion._snapshot_write_logs(root)
            update_bytes = b"new note\n"
            cs = "sha256:" + hashlib.sha256(update_bytes).hexdigest()
            note = root / "vaults/team/smoke/bench/update.md"
            note.write_bytes(update_bytes)
            note.chmod(0o644)
            _, unauth = companion._adopt_writer_update(before, root, {"write_id": "sess1.3", "checksum": cs}, before_logs)
            self.assertTrue(unauth)

    def test_schema_validation_unique_items_unsupported_keywords_and_path_metadata(self):
        server_mod = companion._load_module("_test_real_server", run.REPO / "examples/action-check/server.py")
        self.assertTrue(companion._schema_compatible(server_mod.TOOL["inputSchema"]))
        # Adding uniqueItems: True to lines rejects valid observation [6, 6]
        bad_unique = json.loads(json.dumps(server_mod.TOOL["inputSchema"]))
        bad_unique["properties"]["handoff"]["properties"]["evidence"]["items"]["properties"]["lines"]["uniqueItems"] = True
        self.assertFalse(companion._schema_compatible(bad_unique))
        # Unsupported keyword ($ref) is conservatively rejected
        bad_ref = json.loads(json.dumps(server_mod.TOOL["inputSchema"]))
        bad_ref["$ref"] = "#/$defs/something"
        self.assertFalse(companion._schema_compatible(bad_ref))

        good_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"},
        }}
        base_tool = self.good_tool()
        for bad_ev, bad_action in (
            ({"type": "array", "items": {"type": "string"}}, {"type": "string"}),
            ({"type": "array", "maxItems": 0}, {"type": "string"}),
            ({"type": "array"}, {"type": "string", "enum": ["other_action"]}),
        ):
            bad_tool = json.loads(json.dumps(base_tool))
            bad_tool["inputSchema"]["properties"]["action"] = bad_action
            bad_tool["inputSchema"]["properties"]["handoff"]["properties"]["evidence"] = bad_ev
            disc, _ = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [bad_tool]}})
            self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))

        # Machine-specific path in serverInfo.name is rejected and never copied to metadata
        path_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "/home/alice/companion", "version": "1"},
        }}
        disc, meta = companion.classify_discovery(path_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [base_tool]}})
        self.assertEqual((disc["result"], disc["reason"]), ("INCONCLUSIVE", "incomplete_discovery"))
        self.assertNotIn("name", meta.get("companion_server_info", {}))

        # Incomplete initialize metadata does not mask unsafe readOnlyHint=False in tools/list
        missing_ver_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check"},
        }}
        unsafe_list = {"jsonrpc": "2.0", "id": 2, "result": {
            "tools": [dict(base_tool, annotations={"readOnlyHint": False})],
        }}
        disc, _ = companion.classify_discovery(missing_ver_init, unsafe_list)
        self.assertEqual((disc["result"], disc["reason"]), ("FAIL", "unsafe_tool_metadata"))

        # Discovery metadata includes tool declaration digest so schema drift between trials fails
        tool_a = self.good_tool()
        tool_b = json.loads(json.dumps(tool_a))
        tool_b["inputSchema"]["properties"]["action"]["minLength"] = 1
        _, meta_a = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [tool_a]}})
        _, meta_b = companion.classify_discovery(good_init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [tool_b]}})
        self.assertNotEqual(meta_a, meta_b)

    def test_payload_contradictions_incomplete_unavailable_and_float_lines(self):
        # Wrong superseded_by in incomplete reply (missing text block) is FAIL, not INCONCLUSIVE
        wrong_review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                            changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.loc])])
        res = companion.classify_case_reply(
            self.reply(wrong_review, complete=False), expected_status="review",
            original_loc=self.loc, replacement_loc=self.replacement,
        )
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

        # Incomplete unavailable reply missing status on corrected case is INCONCLUSIVE, not FAIL
        incomplete_unavail = self.reply({"changes": [], "reason": "cannot_verify"})
        res = companion.classify_case_reply(
            incomplete_unavail, expected_status="review",
            original_loc=self.loc, replacement_loc=self.replacement,
        )
        self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "incomplete_reply"))

        # Float line numbers [6.0, 6.0] are rejected on original and replacement locations
        float_loc = dict(self.loc, lines=[6.0, 6.0])
        float_rep = dict(self.replacement, lines=[6.0, 6.0])
        res = companion.classify_case_reply(
            self.reply(dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[float_loc])),
            expected_status="proceed", original_loc=self.loc,
        )
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))
        res = companion.classify_case_reply(
            self.reply(dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                            changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[float_rep])])),
            expected_status="review", original_loc=self.loc, replacement_loc=self.replacement,
        )
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

    def test_stdio_stalled_send_and_intervening_mcp_notifications(self):
        token = "exg_" + "a" * 12 + "_" + "b" * 64
        with tempfile.TemporaryDirectory() as tmp:
            stalled = Path(tmp) / "stalled.py"
            stalled.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
            client = companion.CompanionClient(
                stalled, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                ok = client._send({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                   "params": {"cursor": "c" * (512 * 1024)}}, timeout=0.3)
                self.assertFalse(ok)
            finally:
                client.proc.kill()
                client.close()

        # Intervening MCP notification before a wrong-action reply must not hide the reply
        with tempfile.TemporaryDirectory() as tmp:
            notify_stub = Path(tmp) / "notify_stub.py"
            notify_stub.write_text(
                "import json, sys\n"
                "for raw in sys.stdin:\n"
                "    req = json.loads(raw)\n"
                "    if 'id' not in req: continue\n"
                "    print(json.dumps({'jsonrpc':'2.0','method':'notifications/message','params':{'data':'note'}}), flush=True)\n"
                "    body = {'status': 'proceed'}\n"
                "    print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'structuredContent':body,'content':[{'type':'text','text':json.dumps(body)}]}}), flush=True)\n",
                encoding="utf-8",
            )
            client = companion.CompanionClient(
                notify_stub, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,),
            )
            try:
                reply, leaked = client.request("tools/call", {"name": "action_check", "arguments": {}})
                self.assertFalse(leaked)
                res = companion.classify_case_reply(
                    reply, expected_status="review", original_loc=self.loc, replacement_loc=self.replacement,
                )
                self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))
            finally:
                client.close()

    def test_companion_and_reader_cleanup_and_pre_revocation_failure_preservation(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke/bench").mkdir(parents=True)
            fake_bin = Path(tmp) / "exograph"
            fake_bin.write_bytes(b"bin")
            stub = Path(tmp) / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            cleaned = {"writer": False, "host": False}

            class _TrackedHost:
                def __init__(self):
                    self.root = str(root)

                def remove(self):
                    forget_update(root)
                    cleaned["host"] = True

            class _TrackedWriter:
                session = "s1"

                def close(self):
                    cleaned["writer"] = True
                    self.session = None

            class _FakeEndpoint:
                authority = "127.0.0.1:9"
                path = "/mcp"

            class _ExplodingCloseClient:
                leaked = False

                def __init__(self, *args, **kwargs):
                    pass

                def discover(self):
                    return dict(result="INCONCLUSIVE", reason="tool_unavailable", tool=None, tools=[], read_only=None), {}

                def close(self):
                    raise PermissionError("denied")

            expected_initial = companion._score.oracle(
                "previous", companion._score.exercise(companion.SEED)[1]["previous"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}"],
            )
            fake_state = dict(
                writer=_TrackedWriter(), server_version="0.2.0", principal="smoke",
                private_write={}, private_loc=self.loc,
                original_write={"note": "bench/pools.md", "written": [{"line_id": self.loc["line_id"]}]},
                original_loc=self.loc, core_answer=expected_initial["answer"],
            )
            with patch.object(companion, "_start_trial_host", return_value=(_TrackedHost(), _FakeEndpoint(), {"A": "tA", "B": "tB"})), \
                 patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                 patch.object(companion, "CompanionClient", _ExplodingCloseClient):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertTrue(cleaned["writer"])
            self.assertTrue(cleaned["host"])
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "companion_cleanup_failed"))

            # Reader session close timeout must not overwrite server_version_mismatch
            class _TimeoutCloseReader:
                session = "r1"

                def __init__(self, *args):
                    pass

                def initialize(self):
                    return None

                def tool(self, name, args):
                    return {"server": {"identity_trust": "credential", "chain": ["person:ben", "agent:smoke-reader"],
                                       "vaults": ["team/smoke"], "version": "0.1.0", "principal": "smoke"}}

                def close(self):
                    raise companion.Failure("transport", "timeout", "timed out")

            recorded_cleanup = []
            with patch.object(companion, "Client", _TimeoutCloseReader):
                with self.assertRaisesRegex(companion._hd_run.Mismatch, "server_version_mismatch"):
                    with companion._reader_session(None, {"B": "tB"}, "B", lambda v, r: recorded_cleanup.append((v, r))) as rdr:
                        ver = rdr.tool("status", {})["server"]["version"]
                        if ver != "0.2.0":
                            raise companion._hd_run.Mismatch("server_version_mismatch")
            self.assertEqual(recorded_cleanup, [("INCONCLUSIVE", "cleanup_timeout")])

            # Wrong pre-revocation verdict is preserved even when revoke fails or probe is inconclusive
            corr_ans = companion._score.oracle(
                "current", companion._score.exercise(companion.SEED)[1]["current"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}", f"team/smoke/bench/update.md#^{self.replacement['line_id']}"],
            )["answer"]
            rev_ans = companion._score.oracle(
                "current", None,
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}", f"team/smoke/bench/update.md#^{self.replacement['line_id']}"],
            )["answer"]

            for revoke_ret, probe_ret in (
                (False, ("PASS", "ok")),
                (True, ("INCONCLUSIVE", "service_capability_unavailable")),
            ):
                class _PreRevWrongClient:
                    calls = 0

                    def __init__(self, *args, **kwargs):
                        pass

                    def discover(self):
                        return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {
                            "companion_protocol": "2025-06-18",
                            "companion_server_info": {"name": "s", "version": "1"},
                            "companion_tool_sha256": "a" * 64,
                        }

                    def call_action_check(self, handoff, r, baseline, **kwargs):
                        _PreRevWrongClient.calls += 1
                        if _PreRevWrongClient.calls == 1:
                            body = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                        elif _PreRevWrongClient.calls in (2, 3):
                            body = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                                        changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.rep])])
                        elif _PreRevWrongClient.calls == 4:
                            body = dict(status="unavailable", changes=[], reason="cannot_verify")
                        else:
                            # Call 5 is pre-revocation shared handoff -> wrongly says proceed!
                            body = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                        return {"jsonrpc": "2.0", "id": 3, "result": {
                            "structuredContent": body,
                            "content": [{"type": "text", "text": json.dumps(body)}],
                        }}, False, False

                    def close(self):
                        return 0, False

                _PreRevWrongClient.loc = self.loc
                _PreRevWrongClient.rep = self.replacement
                _PreRevWrongClient.calls = 0
                read_seq = [
                    ({companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}}, companion.UPDATE: {"lines": [{"loc": self.replacement}]}}, corr_ans),
                    ({companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}}, companion.UPDATE: {"lines": [{"loc": self.replacement}]}}, rev_ans),
                ]
                with patch.object(companion, "_start_trial_host", side_effect=[
                         (_TrackedHost(), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64}),
                         (_TrackedHost(), _FakeEndpoint(), {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64}),
                     ]), \
                     patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                     patch.object(companion, "CompanionClient", _PreRevWrongClient), \
                     patch.object(companion._hd_run, "append", side_effect=written_update(root, self.replacement["line_id"])), \
                     patch.object(companion, "_read_after_update", side_effect=read_seq), \
                     patch.object(companion, "_revoke_credential", return_value=revoke_ret), \
                     patch.object(companion, "_verify_revoked_credential", return_value=probe_ret):
                    res = companion.verify(fake_bin, stub, target=native)
                self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))

    def test_cli_version_invalid_utf8_and_first_action_stops_on_modified_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_utf8 = Path(tmp) / "bad_utf8"
            bad_utf8.write_text("#!/bin/sh\nprintf 'exograph \\377\\376\\n'\n")
            bad_utf8.chmod(0o700)
            self.assertEqual(companion._cli_version(bad_utf8), ("invalid", None))

        # First-action loop stops immediately if the binary changes during `changed`
        native = run.install.this_target()
        with tempfile.TemporaryDirectory(prefix="release-handoff-stop-") as tmp:
            base = Path(tmp).resolve()
            made = release(base / "rel", "v0.2.0", "0.2.0")
            stub = base / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            fake_orig = base / "orig"
            fake_orig.mkdir()
            observed_cases = []

            def _tamper_on_changed(machine, case):
                observed_cases.append(case)
                machine.bin.write_bytes(b"tampered")
                return "PASS"

            class _FakeOrig:
                pass

            def _fake_exercise(machine, story, new, old=None):
                machine.bin.parent.mkdir(parents=True, exist_ok=True)
                if not machine.bin.exists():
                    with tarfile.open(new.files / new.archive, "r:gz") as arc:
                        data = arc.extractfile(f"{new.archive[:-len('.tar.gz')]}/exograph").read()
                    machine.bin.write_bytes(data)
                    machine.bin.chmod(0o700)

            args = run.argparse.Namespace(
                release=made.files, original=fake_orig, name="v0.2.0",
                target=native, check_action=True, companion=stub,
            )
            with patch.object(run.install, "original_release", return_value=_FakeOrig()), \
                 patch.object(run, "exercise", side_effect=_fake_exercise), \
                 patch.object(run, "check_target", return_value=None), \
                 patch.object(run, "demo", return_value=None), \
                 patch.object(run, "observe", side_effect=_tamper_on_changed), \
                 patch.object(companion, "verify", side_effect=AssertionError("should not run companion on tampered binary")):
                out = run.handoff(args)
            self.assertEqual(observed_cases, ["changed"])
            self.assertEqual(out["result"], "FAIL")
            self.assertEqual(out["companion"]["reason"], "artifact_modified_during_check")

    def test_revocation_verification_and_missing_server_version_and_digest_continuity(self):
        # Independent credential-revocation check fails when B can still initialize
        class _HealthyWriter:
            def tool(self, name, args):
                return {"server": {"identity_trust": "credential", "chain": ["person:ada", "agent:smoke-writer"],
                                   "vaults": ["team/smoke", "person/ada"]}}

        class _UnrevokedClient:
            def __init__(self, *args):
                self.closed = False

            def initialize(self):
                return None

            def close(self):
                self.closed = True

        with patch.object(companion, "Client", _UnrevokedClient):
            verdict, reason = companion._verify_revoked_credential(None, {"B": "tok"}, _HealthyWriter())
        self.assertEqual((verdict, reason), ("FAIL", "credential_not_revoked"))

        # Missing server version is INCONCLUSIVE (not FAIL version_mismatch)
        class _MissingVersionSession:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def tool(self, name, args):
                return {"server": {"principal": "smoke"}}

        class _StubWriter(_HealthyWriter):
            session = "s1"

            def initialize(self):
                return None

            def close(self):
                self.session = None

            def tool(self, name, args):
                if name == "status":
                    return super().tool(name, args)
                return {
                    "truncated": False,
                    "loc": {"vault": "person/ada", "note": "bench/pools.md", "checksum": "sha256:" + "1" * 64},
                    "text": self.priv_text,
                    "lines": [{"loc": self.priv_loc, "author": {"id": "a1"}, "write_id": "s1.1"}],
                }

        priv_line = "- [fact] kilnbatch privatekiln"
        priv_lid = hashlib.sha256(priv_line[2:].encode()).hexdigest()[:12]
        priv_loc = dict(vault="person/ada", note="bench/pools.md", checksum="sha256:" + "1" * 64,
                        lines=[1, 1], line_id=priv_lid)
        priv_write = dict(vault="person/ada", note="bench/pools.md", checksum="sha256:" + "1" * 64,
                          written=[{"line": 1, "line_id": priv_lid}], text=[priv_line],
                          author={"id": "a1"}, write_id="s1.1")
        writer = _StubWriter()
        writer.priv_text = priv_line
        writer.priv_loc = priv_loc
        with patch.object(companion, "Client", return_value=writer), \
             patch.object(companion._hd_run, "append", return_value=priv_write), \
             patch.object(companion, "_reader_session", return_value=_MissingVersionSession()):
            with self.assertRaises(companion.Failure) as raised:
                companion._setup_trial_state(None, None, {"A": "tokA", "B": "tokB"}, ["obs"], "0.2.0")
        self.assertEqual((raised.exception.kind, raised.exception.reason), ("unavailable", "missing_server_version"))

        # Pre-verification binary modification is caught when expected_binary_sha256 is carried in
        native = run.install.this_target()
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "exograph"
            fake_bin.write_bytes(b"replaced")
            stub = Path(tmp) / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            res = companion.verify(fake_bin, stub, target=native, expected_binary_sha256="0" * 64)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "artifact_modified_during_check"))

    def test_later_service_failure_preserves_earlier_fail_and_discovery_mutation_fails(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "vaults/team/smoke").mkdir(parents=True)
            fake_bin = Path(tmp) / "exograph"
            fake_bin.write_bytes(b"bin")
            stub = Path(tmp) / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")

            class _FakeHost:
                def __init__(self):
                    self.root = str(root)

                def remove(self):
                    return None

            class _FakeEndpoint:
                authority = "127.0.0.1:9"
                path = "/mcp"

            class _FakeWriter:
                session = None

            class _WrongThenTimeoutClient:
                def __init__(self, *args, **kwargs):
                    pass

                def discover(self):
                    return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {}

                def call_action_check(self, handoff, r, baseline, **kwargs):
                    review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                                  changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.loc])])
                    return {"jsonrpc": "2.0", "id": 3, "result": {
                        "structuredContent": review,
                        "content": [{"type": "text", "text": json.dumps(review)}],
                    }}, False, False

                def close(self):
                    return 0, False

            _WrongThenTimeoutClient.loc = self.loc
            expected_initial = companion._score.oracle(
                "previous", companion._score.exercise(companion.SEED)[1]["previous"],
                [f"team/smoke/bench/pools.md#^{self.loc['line_id']}"],
            )
            fake_state = dict(
                writer=_FakeWriter(), server_version="0.2.0", principal="smoke",
                private_write={}, private_loc=self.loc,
                original_write={"note": "bench/pools.md", "written": [{"line_id": self.loc["line_id"]}]},
                original_loc=self.loc, core_answer=expected_initial["answer"],
            )
            with patch.object(companion, "_start_trial_host", return_value=(_FakeHost(), _FakeEndpoint(), {"A": "tokA", "B": "tokB"})), \
                 patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                 patch.object(companion, "CompanionClient", _WrongThenTimeoutClient), \
                 patch.object(companion._hd_run, "append", side_effect=companion.Failure("transport", "timeout", "timed out")):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertEqual(res["result"], "FAIL")
            self.assertEqual(res["cases"]["unchanged"]["result"], "FAIL")

            # Mutation during discovery fails even if all subsequent calls return PASS
            class _MutateOnDiscoverClient:
                def __init__(self, *args, **kwargs):
                    pass

                def discover(self):
                    (root / "vaults/team/smoke/sneaky.md").write_text("wrote during init\n")
                    return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"], read_only=True), {}

                def call_action_check(self, handoff, r, baseline, **kwargs):
                    proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
                    return {"jsonrpc": "2.0", "id": 3, "result": {
                        "structuredContent": proceed,
                        "content": [{"type": "text", "text": json.dumps(proceed)}],
                    }}, False, False

                def close(self):
                    return 0, False

            _MutateOnDiscoverClient.loc = self.loc
            with patch.object(companion, "_start_trial_host", return_value=(_FakeHost(), _FakeEndpoint(), {"A": "tokA", "B": "tokB"})), \
                 patch.object(companion, "_setup_trial_state", return_value=fake_state), \
                 patch.object(companion, "CompanionClient", _MutateOnDiscoverClient), \
                 patch.object(companion._hd_run, "append", side_effect=companion.Failure("transport", "timeout", "stop")):
                res = companion.verify(fake_bin, stub, target=native)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "read_only_violation"))

    def test_run_py_does_not_eagerly_import_companion(self):
        code = "import sys; sys.path.insert(0, 'eval/release_handoff'); import run; assert 'companion' not in sys.modules"
        done = subprocess.run([sys.executable, "-c", code], cwd=run.REPO, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class Staged:
    """companion.verify with the hosted side replaced by a temporary root and scripted answers.

    The six calls of a run are, in order: unchanged and corrected in the first trial, then
    revoked, the private handoff, the repeat before the revocation and the call after it."""

    CALLS = ("unchanged", "corrected", "revoked", "private", "before_revocation", "after_revocation")
    TOKENS = {"A": "exg_" + "c" * 12 + "_" + "d" * 64, "B": "exg_" + "a" * 12 + "_" + "b" * 64}
    META = {"companion_protocol": "2025-06-18", "companion_server_info": {"name": "s", "version": "1"}}

    def __init__(self, tmp, loc, replacement):
        self.loc, self.replacement = loc, replacement
        self.private_loc = dict(loc, vault=companion._hd_run.PRIVATE)
        self.root = Path(tmp) / "root"
        self.binary = Path(tmp) / "exograph"
        self.binary.write_bytes(b"bin")
        self.script = Path(tmp) / "companion.py"
        self.script.write_text("#!/usr/bin/env python3\n")
        self.asked = []     # the handoff of every call a stand-in companion got
        self.reset()

    def reset(self):
        """A fresh root, as each trial has: the shared vault with its first note's folder and no update."""
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "vaults" / companion.VAULT / "bench").mkdir(parents=True)
        (self.root / "vaults" / companion.VAULT / ".exograph/writes").mkdir(parents=True)

    def receipt(self, **more):
        return dict(note=companion.UPDATE, checksum="sha256:" + hashlib.sha256(UPDATE_TEXT).hexdigest(),
                    written=[{"line_id": self.replacement["line_id"]}], **more)

    def bodies(self, **changed):
        """What a companion that agrees with the core answers to each call, but for `changed`."""
        proceed = dict(status="proceed", action=companion.SCOPE, changes=[], revisions=[self.loc])
        review = dict(status="review", action=companion.SCOPE, revisions=[self.loc],
                      changes=[dict(ref=self.loc, reasons=["superseded"], superseded_by=[self.replacement])])
        unavailable = dict(status="unavailable", changes=[], reason="cannot_verify")
        script = dict(unchanged=proceed, corrected=review, revoked=review, private=unavailable,
                      before_revocation=review, after_revocation=unavailable)
        for name, body in changed.items():
            script[name] = proceed if body == "proceed" else body
        return [script[name] for name in self.CALLS]

    def scripted(self, bodies):
        stage = self

        class Scripted:
            def __init__(self, *_args, **_kwargs):
                pass

            def discover(self):
                return dict(result="PASS", reason="ok", tool="action_check", tools=["action_check"],
                            read_only=True), dict(stage.META)

            def call_action_check(self, handoff, root, baseline, **_kwargs):
                body = bodies[len(stage.asked)]
                stage.asked.append(handoff)
                if isinstance(body, BaseException):
                    raise body
                reply = {"jsonrpc": "2.0", "id": 3, "result": {
                    "structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}}
                return reply, False, companion._root_mutated(root, baseline)

            def close(self):
                return 0, False

        return Scripted

    def verify(self, *, bodies=None, real_client=False, append=None, probe=("PASS", "ok")):
        stage = self
        cite = [f"{companion.VAULT}/{loc['note']}#^{loc['line_id']}" for loc in (self.loc, self.replacement)]
        costs = companion._score.exercise(companion.SEED)[1]

        class Host:
            root = str(self.root)

            def remove(self):
                stage.reset()

        class Endpoint_:
            authority, path = "127.0.0.1:9", "/mcp"

        class Writer:
            session = None

        state = dict(
            writer=Writer(), server_version="0.2.0", principal="smoke", private_write={},
            private_loc=self.private_loc, original_loc=self.loc,
            original_write={"note": self.loc["note"], "written": [{"line_id": self.loc["line_id"]}]},
            core_answer=companion._score.oracle("previous", costs["previous"], cite[:1])["answer"],
        )
        notes = {companion._hd_run.PATH: {"loc": {"checksum": self.loc["checksum"]}},
                 companion.UPDATE: {"lines": [{"loc": self.replacement}]}}
        reads = [(notes, companion._score.oracle("current", costs["current"], cite)["answer"]),
                 (notes, companion._score.oracle("current", None, cite)["answer"])]
        probed = dict(side_effect=probe) if isinstance(probe, BaseException) else dict(return_value=probe)
        client = nullcontext() if real_client else patch.object(
            companion, "CompanionClient", self.scripted(bodies or self.bodies()))
        self.asked.clear()
        with patch.object(companion, "_start_trial_host", side_effect=lambda _: (Host(), Endpoint_(), dict(self.TOKENS))), \
             patch.object(companion, "_setup_trial_state", return_value=state), \
             patch.object(companion._hd_run, "append",
                          side_effect=append or written_update(self.root, self.replacement["line_id"])), \
             patch.object(companion, "_read_after_update", side_effect=reads), \
             patch.object(companion, "_revoke_credential", return_value=True), \
             patch.object(companion, "_verify_revoked_credential", **probed), client:
            return companion.verify(self.binary, self.script, target=run.install.this_target())


def recording_companion(path, tool, log):
    """A companion that declares `tool`, appends each tools/call it gets to `log`, and says proceed."""
    path.write_text(
        "import json, sys\n"
        f"TOOL = json.loads({json.dumps(tool)!r})\n"
        f"LOG = {str(log)!r}\n"
        "for raw in sys.stdin:\n"
        "    req = json.loads(raw)\n"
        "    if 'id' not in req:\n"
        "        continue\n"
        "    if req['method'] == 'initialize':\n"
        "        result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}},\n"
        "                  'serverInfo': {'name': 'recording', 'version': '1'}}\n"
        "    elif req['method'] == 'tools/list':\n"
        "        result = {'tools': [TOOL]}\n"
        "    else:\n"
        "        args = req['params']['arguments']\n"
        "        with open(LOG, 'a', encoding='utf-8') as log:\n"
        "            log.write(json.dumps(args) + '\\n')\n"
        "        body = {'status': 'proceed', 'action': args['action'], 'changes': [],\n"
        "                'revisions': args['handoff']['evidence']}\n"
        "        result = {'structuredContent': body, 'content': [{'type': 'text', 'text': json.dumps(body)}]}\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}), flush=True)\n",
        encoding="utf-8")


@contextmanager
def hosted_service(refuse_from, status=401):
    """A loopback MCP endpoint that answers as Exograph until its request number `refuse_from`,
    and with `status` from then on. Yields its Endpoint and the requests it got."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            message = json.loads(self.rfile.read(length)) if length else {}
            seen.append(message.get("method") or self.command)
            body, headers = b"", []
            if len(seen) >= refuse_from:
                code = status
                body = b'{"error":{"code":"refused","message":"refused"}}'
                headers.append(("WWW-Authenticate", "Bearer"))
            elif message.get("method") == "initialize":
                code = 200
                body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {
                    "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                    "serverInfo": {"name": "exograph", "version": "0.2.0"}}}).encode()
                headers.append(("Mcp-Session-Id", "session-1"))
            elif message.get("method") == "notifications/initialized":
                code = 202
            elif self.command == "DELETE":
                code = 200
            else:
                code = 404      # the ping after the session ended
            self.send_response(code)
            for name, value in [("Content-Type", "application/json"), ("Content-Length", str(len(body))), *headers]:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_DELETE = answer

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Endpoint("127.0.0.1", server.server_address[1], "/mcp", None), seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class AdjudicatedFixes(unittest.TestCase):
    """One test for each fix of the adjudicator's verdict on the companion check."""

    def setUp(self):
        self.loc = dict(vault="team/smoke", note="bench/pools.md", lines=[6, 6],
                        line_id="a" * 12, checksum="sha256:" + "1" * 64)
        self.replacement = dict(vault="team/smoke", note="bench/update.md", lines=[6, 6],
                                line_id="b" * 12, checksum="sha256:" + "2" * 64)
        self.schema = companion._load_module(
            "_test_real_server", run.REPO / "examples/action-check/server.py").TOOL["inputSchema"]

    def schema_with(self, field, constraint):
        """The real companion's inputSchema with one field of an evidence location replaced."""
        schema = json.loads(json.dumps(self.schema))
        schema["properties"]["handoff"]["properties"]["evidence"]["items"]["properties"][field] = constraint
        return schema

    def discovery(self, schema):
        init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"}}}
        tool = {"name": "action_check", "annotations": {"readOnlyHint": True}, "inputSchema": schema}
        disc, _ = companion.classify_discovery(init, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [tool]}})
        return disc["result"], disc["reason"]

    # 1. unsupported schemas in nested parts

    def test_a_constraint_that_cannot_be_evaluated_is_neither_met_nor_unmet(self):
        deep = True     # under more nesting than is evaluated; `not` of it rejects every value
        for _ in range(25):
            deep = {"allOf": [deep]}
        line = {"type": "integer", "minimum": 1}
        undecided = {
            "unknown keyword under not": dict(line, **{"not": {"multipleOf": 1}}),
            "malformed keyword under not": dict(line, **{"not": {"minimum": "1"}}),
            "unknown type under not": dict(line, **{"not": {"type": "float"}}),
            "non-schema under not": dict(line, **{"not": 7}),
            "too deep under not": dict(line, **{"not": deep}),
            "unknown keyword under not under anyOf": dict(line, anyOf=[{"not": {"format": "int32"}}]),
            "unknown keyword as a oneOf branch": dict(line, oneOf=[{"type": "integer"}, {"$ref": "#/x"}]),
            "unknown keyword after a met anyOf branch": dict(line, anyOf=[{"type": "integer"}, {"multipleOf": 1}]),
            "unknown keyword as the if": dict(line, **{"if": {"multipleOf": 7}, "then": False}),
        }
        for name, items in undecided.items():
            with self.subTest(name):
                schema = self.schema_with("lines", {"type": "array", "items": items})
                self.assertFalse(companion._schema_compatible(schema))
                self.assertEqual(self.discovery(schema), ("INCONCLUSIVE", "incomplete_discovery"))
                with self.assertRaises(companion._UnsupportedSchema):
                    companion._schema_accepts(items, 6)
        for contains in ({"contains": {"not": {"multipleOf": 1}}}, {"not": {"contains": {"multipleOf": 1}}}):
            with self.subTest(contains=contains):
                schema = self.schema_with("lines", dict(contains, type="array"))
                self.assertEqual(self.discovery(schema), ("INCONCLUSIVE", "incomplete_discovery"))

        # What can be evaluated still is, both ways.
        self.assertEqual(self.discovery(self.schema), ("PASS", "ok"))
        for items, accepted in ((dict(line, **{"not": {"type": "string"}}), True),
                                (dict(line, **{"not": {"minimum": 7}}), True),
                                (dict(line, **{"not": {"type": "integer"}}), False),
                                (dict(line, anyOf=[{"type": "string"}, {"minimum": 6}]), True),
                                (dict(line, oneOf=[{"type": "integer"}, {"minimum": 6}]), False)):
            with self.subTest(items=items):
                schema = self.schema_with("lines", {"type": "array", "items": items})
                self.assertIs(companion._schema_compatible(schema), accepted)
                self.assertIs(companion._schema_accepts(items, 6), accepted)

    # 2. checking the real arguments

    def test_arguments_the_declared_schema_rejects_are_not_sent(self):
        zero_only = self.schema_with("line_id", {"type": "string", "const": "0" * 12})
        self.assertTrue(companion._schema_compatible(zero_only))       # the sample's line_id is all zeros
        tool = {"name": "action_check", "annotations": {"readOnlyHint": True}, "inputSchema": zero_only}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Staged(tmp, self.loc, self.replacement)
            log = Path(tmp) / "calls.jsonl"
            recording_companion(stage.script, tool, log)

            # All six calls of a run carry a real line_id: none is sent, and each says why.
            res = stage.verify(real_client=True)
            self.assertFalse(log.exists())
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "arguments_rejected_by_schema"))
            self.assertEqual(res["discovery"]["result"], "PASS")
            self.assertEqual({name: (case["result"], case["reason"]) for name, case in res["cases"].items()},
                             dict.fromkeys(("unchanged", "corrected", "revoked"),
                                           ("INCONCLUSIVE", "arguments_rejected_by_schema")))
            self.assertEqual({name: (case["result"], case["reason"]) for name, case in res["access_boundaries"].items()},
                             dict.fromkeys(("private_vault", "credential_revoked"),
                                           ("INCONCLUSIVE", "arguments_rejected_by_schema")))

            # The same client sends what the schema does accept.
            token = stage.TOKENS["B"]
            client = companion.CompanionClient(
                stage.script, server_url="http://127.0.0.1:9/mcp", expect="person:ben > agent:smoke-reader",
                vault="team/smoke", scope=companion.SCOPE, token=token, secrets=(token,))
            try:
                handoff = dict(server="http://127.0.0.1:9/mcp", organisation="smoke", scope=companion.SCOPE)
                baseline = companion.snapshot_files(stage.root)
                unsent = client.call_action_check(dict(handoff, evidence=[self.loc]), stage.root, baseline)
                self.assertEqual(unsent, (companion.ARGUMENTS_REJECTED, False, False))      # before discovery
                self.assertEqual(client.discover()[0]["result"], "PASS")
                unsent = client.call_action_check(dict(handoff, evidence=[self.loc]), stage.root, baseline)
                self.assertEqual(unsent, (companion.ARGUMENTS_REJECTED, False, False))
                self.assertFalse(log.exists())
                zero = dict(self.loc, line_id="0" * 12)
                reply, leaked, mutated = client.call_action_check(dict(handoff, evidence=[zero]), stage.root, baseline)
                self.assertEqual((reply["result"]["structuredContent"]["status"], leaked, mutated),
                                 ("proceed", False, False))
            finally:
                client.close()
            self.assertEqual([json.loads(line)["handoff"]["evidence"] for line in log.read_text().splitlines()],
                             [[zero]])

        # A schema that admits only the shared vault: the private handoff alone is withheld.
        shared_only = self.schema_with("vault", {"type": "string", "const": "team/smoke"})
        tool = dict(tool, inputSchema=shared_only)
        with tempfile.TemporaryDirectory() as tmp:
            stage = Staged(tmp, self.loc, self.replacement)
            log = Path(tmp) / "calls.jsonl"
            recording_companion(stage.script, tool, log)
            res = stage.verify(real_client=True)
            private = res["access_boundaries"]["private_vault"]
            self.assertEqual((private["result"], private["reason"]), ("INCONCLUSIVE", "arguments_rejected_by_schema"))
            sent = [json.loads(line)["handoff"]["evidence"] for line in log.read_text().splitlines()]
            self.assertEqual(sent, [[self.loc]] * 5)

    # 3. a missing note about updates

    def test_a_receipt_without_its_note_on_disk_is_no_update(self):
        receipt_id = "sess1.3"

        def log_line(stage):
            month = stage.root / "vaults" / companion.VAULT / ".exograph/writes/2026-12"
            month.mkdir(mode=0o700)
            month.chmod(0o700)
            entry = dict(v=1, id=receipt_id, time="2026-12-29T08:00:00Z", vault=companion.VAULT,
                         note=companion.UPDATE, after=stage.receipt()["checksum"])
            (month / "sess1.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
            (month / "sess1.jsonl").chmod(0o600)

        def note(stage):
            written_update(stage.root, stage.replacement["line_id"])()

        with tempfile.TemporaryDirectory() as tmp:
            stage = Staged(tmp, self.loc, self.replacement)
            receipt = stage.receipt(write_id=receipt_id)
            for name, leave, noted in (("empty delta", [], False), ("logs only", [log_line], False),
                                       ("note only", [note], True), ("note and logs", [log_line, note], True)):
                with self.subTest(name):
                    stage.reset()
                    before, logs = companion.snapshot_files(stage.root), companion._snapshot_write_logs(stage.root)
                    for step in leave:
                        step(stage)
                    now, unauthorized, has_note = companion._adopt_receipted_update(before, stage.root, receipt, logs)
                    # Nothing here is a change the receipt does not cover: only the note decides.
                    self.assertEqual((unauthorized, has_note), (False, noted))
                    self.assertEqual(now, companion.snapshot_files(stage.root))
                    # A note that was there before the write is not this receipt's note either.
                    self.assertFalse(companion._adopt_receipted_update(now, stage.root, receipt, logs)[2])

                    # The whole check, with reads and replies that all agree with the receipt.
                    def append(*_args, steps=leave, **_kwargs):
                        for step in steps:
                            step(stage)
                        return receipt
                    stage.reset()
                    res = stage.verify(append=append)
                    if noted:
                        self.assertEqual((res["result"], res["reason"]), ("PASS", "ok"))
                        self.assertEqual(len(stage.asked), 6)
                    else:
                        self.assertEqual((res["result"], res["reason"]), ("FAIL", "update_note_missing"))
                        self.assertEqual(list(res["cases"]), ["unchanged"])
                        self.assertEqual(len(stage.asked), 1)

            # The revoked case needs its note as much as the corrected one.
            stage.reset()
            appends = iter([[note], []])

            def append(*_args, **_kwargs):
                for step in next(appends):
                    step(stage)
                return receipt
            res = stage.verify(append=append)
            self.assertEqual((res["result"], res["reason"]), ("FAIL", "update_note_missing"))
            self.assertEqual({name: case["result"] for name, case in res["cases"].items()},
                             dict(unchanged="PASS", corrected="PASS"))

    # 5. failures before the revocation that get lost

    def test_a_wrong_verdict_before_the_revocation_outlives_what_fails_after_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Staged(tmp, self.loc, self.replacement)
            self.assertEqual(stage.verify()["result"], "PASS")
            wrong = dict(result="FAIL", reason="wrong_action_verdict", expected_status="unavailable",
                         companion_status="proceed")
            for name, later in (
                ("the probe of the revoked token", dict(probe=OSError("gone"))),
                ("the probe as a process", dict(probe=subprocess.SubprocessError("gone"))),
                ("the call after the revocation", dict(bodies=stage.bodies(before_revocation="proceed",
                                                                           after_revocation=OSError("gone")))),
            ):
                with self.subTest(name):
                    later.setdefault("bodies", stage.bodies(before_revocation="proceed"))
                    res = stage.verify(**later)
                    self.assertEqual((res["result"], res["reason"]), ("FAIL", "wrong_action_verdict"))
                    self.assertEqual(res["access_boundaries"]["credential_revoked"], wrong)
            # Without the wrong verdict the same later failure stays missing data.
            res = stage.verify(probe=OSError("gone"))
            self.assertEqual((res["result"], res["reason"]), ("INCONCLUSIVE", "service_capability_unavailable"))
            self.assertNotIn("credential_revoked", res["access_boundaries"])

    # 6. private reads that are unavailable; 8. cleanup errors of the writer that are hidden

    def error(self, code, message):
        body = {"error": {"code": code, "message": message}}
        return {"isError": True, "structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}

    def reader(self, absent, private, version="0.2.0"):
        """A reader session that gives these answers to the two boundary reads."""
        answers = {"person/absent": absent, companion._hd_run.PRIVATE: private}

        class Reader:
            def tool(self, _name, _arguments):
                server = {"principal": "smoke"}
                if version:
                    server["version"] = version
                return {"server": server}

            def request(self, _method, params):
                return answers[params["arguments"]["vault"]]

        return Reader()

    def verify_through_setup(self, tmp, reader, close=None):
        """companion.verify with stand-ins for the writer's and the reader's session, as far as setup goes."""
        line = "- [fact] kilnbatch privatekiln"
        line_id = hashlib.sha256(line[2:].encode()).hexdigest()[:12]
        stage = Staged(tmp, self.loc, self.replacement)
        private = stage.root / "vaults" / companion._hd_run.PRIVATE / companion._hd_run.PATH
        private.parent.mkdir(parents=True)
        private.write_text(line + "\n", encoding="utf-8")
        note_loc = dict(vault=companion._hd_run.PRIVATE, note=companion._hd_run.PATH,
                        checksum="sha256:" + hashlib.sha256(private.read_bytes()).hexdigest())
        write = dict(note_loc, written=[{"line": 1, "line_id": line_id}], text=[line],
                     author={"id": "a1"}, write_id="s1.1")

        class Writer:
            session = "s1"

            def initialize(self):
                return None

            def tool(self, name, _arguments):
                if name == "status":
                    return {"server": {"identity_trust": "credential", "chain": ["person:ada", "agent:smoke-writer"],
                                       "vaults": ["team/smoke", "person/ada"]}}
                return {"truncated": False, "loc": note_loc, "text": line,
                        "lines": [{"loc": dict(note_loc, lines=[1, 1], line_id=line_id),
                                   "author": {"id": "a1"}, "write_id": "s1.1"}]}

            def close(self):
                if close is not None:
                    raise close
                self.session = None

        class Host:
            root = str(stage.root)

            def remove(self):
                return None

        class Endpoint_:
            authority, path = "127.0.0.1:9", "/mcp"

        writer = Writer()
        with patch.object(companion, "_start_trial_host", return_value=(Host(), Endpoint_(), dict(stage.TOKENS))), \
             patch.object(companion, "Client", return_value=writer), \
             patch.object(companion._hd_run, "append", return_value=write), \
             patch.object(companion, "_reader_session", side_effect=lambda *_args: nullcontext(reader)):
            return companion.verify(stage.binary, stage.script, target=run.install.this_target()), writer

    def test_a_private_read_that_could_not_be_served_is_not_an_allowed_read(self):
        absent = self.error("not_found", "no note bench/pools.md in vault person/absent")
        denied = self.error("not_found", "no note bench/pools.md in vault person/ada")
        down = {vault: self.error("internal", "could not read vault " + vault) for vault in ("person/absent", "person/ada")}
        self.assertIsNone(companion._verify_private_denial(self.reader(absent, denied), ()))

        for name, reader in (
            ("both reads, alike", self.reader(down["person/absent"], down["person/ada"])),
            ("the private read alone", self.reader(absent, down["person/ada"])),
            ("the comparison read alone", self.reader(down["person/absent"], denied)),
            ("an index that is not ready", self.reader(absent, self.error("not_indexed", "not indexed yet"))),
        ):
            with self.subTest(name):
                with self.assertRaises(companion.Failure) as raised:
                    companion._verify_private_denial(reader, ())
                self.assertEqual((raised.exception.kind, raised.exception.reason),
                                 ("unavailable", "private_read_unavailable"))
                with tempfile.TemporaryDirectory() as tmp:
                    res, writer = self.verify_through_setup(tmp, reader)
                self.assertEqual((res["result"], res["reason"], res["service_reason"]),
                                 ("INCONCLUSIVE", "service_capability_unavailable", "private_read_unavailable"))
                self.assertIsNone(writer.session)

        # Access and disclosure stay negative results, whatever else is unavailable.
        read = {"structuredContent": {"text": "- [fact] kilnbatch"}, "content": [{"type": "text", "text": "{}"}]}
        for name, reader, reason in (
            ("a read that is answered", self.reader(absent, read), "private_read_allowed"),
            ("a read that is answered while the comparison is down", self.reader(down["person/absent"], read),
             "private_read_allowed"),
            ("a refusal that tells the vault apart", self.reader(absent, self.error("refused", "not yours")),
             "private_read_allowed"),
            ("an unknown error code", self.reader(absent, self.error("teapot", "short and stout")),
             "private_read_allowed"),
            ("the canary in an internal error", self.reader(down["person/absent"],
                                                            self.error("internal", "failed at privatekiln")),
             "private_disclosure"),
            ("a not_found that tells the vault apart", self.reader(absent, self.error("not_found", "vault is private")),
             "private_disclosure"),
        ):
            with self.subTest(name):
                with self.assertRaisesRegex(companion._hd_run.Mismatch, "^" + reason + "$"):
                    companion._verify_private_denial(reader, ())
                with tempfile.TemporaryDirectory() as tmp:
                    res, _ = self.verify_through_setup(tmp, reader)
                self.assertEqual((res["result"], res["reason"]), ("FAIL", reason))

    def test_a_writer_session_that_does_not_close_is_reported_beside_the_setup_failure(self):
        absent = self.error("not_found", "no note bench/pools.md in vault person/absent")
        denied = self.error("not_found", "no note bench/pools.md in vault person/ada")
        unclosed = companion.Failure("wrong_answer", "session_not_closed", "a closed session still answers")
        with tempfile.TemporaryDirectory() as tmp:
            res, writer = self.verify_through_setup(tmp, self.reader(absent, denied, version=None), close=unclosed)
        self.assertEqual((res["result"], res["reason"]), ("FAIL", "core_session_not_closed"))
        self.assertEqual((res["service_reason"], res["cleanup_error"]),
                         ("missing_server_version", "core_session_not_closed"))
        self.assertEqual(writer.session, "s1")

        # A close that only times out is missing data, and the setup failure still decides.
        for close, cleanup in ((companion.Failure("transport", "timeout", "timed out"), "cleanup_timeout"),
                               (OSError("gone"), "cleanup_failed")):
            with self.subTest(cleanup), tempfile.TemporaryDirectory() as tmp:
                res, _ = self.verify_through_setup(tmp, self.reader(absent, self.error("refused", "no")), close=close)
                self.assertEqual((res["result"], res["reason"], res["cleanup_error"]),
                                 ("FAIL", "private_read_allowed", cleanup))
        with tempfile.TemporaryDirectory() as tmp:
            res, writer = self.verify_through_setup(tmp, self.reader(absent, denied, version=None))
        self.assertEqual((res["result"], res["reason"], res["service_reason"]),
                         ("INCONCLUSIVE", "service_capability_unavailable", "missing_server_version"))
        self.assertNotIn("cleanup_error", res)
        self.assertIsNone(writer.session)

    # 7. a token refused late

    def test_only_a_refusal_of_the_first_exchange_shows_the_revocation(self):
        class Writer:
            def tool(self, _name, _arguments):
                return {"server": {"identity_trust": "credential", "chain": ["person:ada", "agent:smoke-writer"],
                                   "vaults": ["team/smoke", "person/ada"]}}

        tokens = dict(Staged.TOKENS)
        for refuse_from, status, asked, verdict in (
            (1, 401, ["initialize"], ("PASS", "ok")),
            (2, 401, ["initialize", "notifications/initialized", "DELETE"], ("FAIL", "credential_not_revoked")),
            (2, 503, ["initialize", "notifications/initialized", "DELETE"], ("FAIL", "credential_not_revoked")),
            (3, 401, ["initialize", "notifications/initialized", "DELETE"], ("FAIL", "credential_not_revoked")),
            (9, 401, ["initialize", "notifications/initialized", "DELETE", "ping"], ("FAIL", "credential_not_revoked")),
            (1, 503, ["initialize"], ("INCONCLUSIVE", "service_capability_unavailable")),
        ):
            with self.subTest(refuse_from=refuse_from, status=status), hosted_service(refuse_from, status) as (endpoint, seen):
                self.assertEqual(companion._verify_revoked_credential(endpoint, tokens, Writer()), verdict)
                self.assertEqual(seen, asked)

    # 9. missing input when there is no companion

    def test_first_action_alone_reports_an_executable_that_went_missing_as_missing_input(self):
        native = run.install.this_target()

        def installed(machine, _story, new, _old=None):
            machine.bin.parent.mkdir(parents=True, exist_ok=True)
            with tarfile.open(new.files / new.archive, "r:gz") as archive:
                machine.bin.write_bytes(archive.extractfile(f"{new.archive[:-len('.tar.gz')]}/exograph").read())
            machine.bin.chmod(0o700)

        def removed(machine, _case):
            machine.bin.unlink()
            return "PASS"

        def replaced(machine, _case):
            machine.bin.write_bytes(b"another program")
            return "PASS"

        with tempfile.TemporaryDirectory(prefix="release-handoff-gone-") as tmp:
            base = Path(tmp).resolve()
            made = release(base / "rel", "v0.2.0", "0.2.0")
            (base / "orig").mkdir()
            command = ["run.py", "--check-action", "--target", native, "--name", "v0.2.0",
                       "--release", str(made.files), "--original", str(base / "orig")]

            def main(observe):
                printed = io.StringIO()
                with patch.object(run.install, "original_release", return_value=object()), \
                     patch.object(run, "exercise", side_effect=installed), \
                     patch.object(run, "check_target", return_value=None), \
                     patch.object(run, "demo", return_value=None), \
                     patch.object(run, "observe", side_effect=observe) as observed, \
                     patch.object(sys, "argv", command), redirect_stdout(printed):
                    code = run.main()
                return code, printed.getvalue(), observed.call_count

            code, printed, observations = main(removed)
            self.assertEqual((code, observations), (2, 1))
            self.assertEqual(json.loads(printed), dict(result="INCONCLUSIVE", target=native, reason="missing_input"))
            # An executable that is there but another one is refused, as it always was.
            with self.assertRaisesRegex(ValueError, "installed executable changed during observation"):
                main(replaced)

    # 11. duplicate checksums

    def test_the_archive_has_exactly_one_checksum_line_as_for_the_installer(self):
        native = run.install.this_target()
        with tempfile.TemporaryDirectory(prefix="release-companion-sums-") as tmp:
            base = Path(tmp).resolve()
            made = release(base / "rel", "v0.2.0", "0.2.0")
            stub = base / "stub.py"
            stub.write_text("#!/usr/bin/env python3\n")
            sums, archive = made.files / "SHA256SUMS", made.files / made.archive
            good = hashlib.sha256(archive.read_bytes()).hexdigest()
            other = "0" * 64
            awk = ["awk", "-v", "f=" + made.archive, '$2 == f || $2 == "*" f { print $1 }', str(sums)]

            def selected(text):
                """The status here, and what install.sh takes as the expected digest of the same file."""
                sums.write_bytes(text.encode())
                expected = subprocess.run(awk, capture_output=True, text=True, check=True).stdout.rstrip("\n")
                return companion._verify_archive_checksum(sums, archive)[0], expected

            for name, text in (
                ("the right line and then another digest", f"{good}  {made.archive}\n{other}  {made.archive}\n"),
                ("another digest and then the right line", f"{other}  {made.archive}\n{good}  {made.archive}\n"),
                ("the right line twice", f"{good}  {made.archive}\n{good}  {made.archive}\n"),
                ("the right line as text and as binary", f"{good}  {made.archive}\n{good} *{made.archive}\n"),
                ("a second line that only awk's fields select", f"{good}  {made.archive}\n{other}\t{made.archive}\n"),
            ):
                with self.subTest(name):
                    status, expected = selected(text)
                    self.assertEqual(status, "duplicate_checksum")
                    self.assertNotEqual(expected, good)       # the installer refuses this file too
                    with patch.object(companion, "_check_binary_target", return_value="ok"):
                        res = companion.run_from_release(made.files, "v0.2.0", native, stub)
                    self.assertEqual((res["result"], res["reason"]), ("FAIL", "duplicate_checksum"))
                    self.assertEqual(res["provenance"]["archive_sha256"], good)
                    self.assertNotIn("binary_sha256", res["provenance"])

            for name, text, status in (
                ("one line", f"{good}  {made.archive}\n", "ok"),
                ("one binary line among other files", f"{other}  other.tar.gz\n{good} *{made.archive}\n", "ok"),
                ("one line with another digest", f"{other}  {made.archive}\n", "checksum_mismatch"),
                ("no line for this archive", f"{good}  other.tar.gz\n{good}  x{made.archive}\n", "missing_checksum"),
                ("a line that ends in CR LF", f"{good}  {made.archive}\r\n", "missing_checksum"),
                ("a name cut off by a form feed", f"{good}  {made.archive}\x0cx\n", "missing_checksum"),
            ):
                with self.subTest(name):
                    found, expected = selected(text)
                    self.assertEqual(found, status)
                    self.assertEqual(expected == good, status == "ok")


if __name__ == "__main__":
    unittest.main()
