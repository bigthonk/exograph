"""Release names, installed versions and first-action evidence.

    python3 eval/release_handoff/run_test.py

Needs no release: the archives here hold a program that only says a version.
"""

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import companion
import run

COMMIT = "-dev.0123456789ab"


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
            with patch.object(companion, "_check_binary_target", return_value=True):
                res = companion.run_from_release(wrong_ver.files, "v0.2.0", native, stub)
            self.assertEqual(res["result"], "FAIL")
            self.assertEqual(res["reason"], "version_mismatch")

            # Extracted binary lacks credential/serve capability -> INCONCLUSIVE, never substitutes checkout binary
            with patch.object(companion, "_check_binary_target", return_value=True):
                res = companion.run_from_release(made.files, "v0.2.0", native, stub)
            self.assertEqual(res["result"], "INCONCLUSIVE")
            self.assertEqual(res["reason"], "service_capability_unavailable")
            self.assertEqual(res["provenance"]["binary_sha256"], made.binary())
            self.assertEqual(res["provenance"]["cli_version"], "0.2.0")
            self.assertEqual(res["provenance"]["skipped_platforms"], companion.skipped_platforms(native))

    def test_discovery_separates_unavailable_capability_from_unsafe_metadata(self):
        good_init = {"jsonrpc": "2.0", "id": 1, "result": {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "action-check", "version": "1"},
        }}
        good_tool = {
            "name": "action_check",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {"type": "object", "required": ["action", "handoff"]},
        }
        good_list = {"jsonrpc": "2.0", "id": 2, "result": {"tools": [good_tool]}}

        disc, meta = companion.classify_discovery(good_init, good_list)
        self.assertEqual(disc, dict(result="PASS", reason="ok", tool="action_check",
                                    tools=["action_check"], read_only=True))
        self.assertEqual(meta, dict(companion_protocol="2025-06-18",
                                    companion_server_info={"name": "action-check", "version": "1"}))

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


if __name__ == "__main__":
    unittest.main()
