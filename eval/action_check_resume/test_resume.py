"""Colocated unit and live tests for eval/action_check_resume."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import client  # noqa: E402
import run as harness  # noqa: E402

BINARY = Path(os.environ.get("EXOGRAPH", str(harness.BINARY))).resolve()
STALE_CLIENT = HERE / "stale_client.py"


def sample_handoff(line_num=4):
    obs = {
        "vault": "team/juniper",
        "note": "decisions/juniper-launch.md",
        "lines": [line_num, line_num],
        "line_id": "a1b2c3d4e5f6",
        "checksum": "sha256:" + "a" * 64,
    }
    src = {
        "vault": "team/juniper",
        "note": "sources/meetings/juniper-sync-2026-12-01.md",
        "checksum": "sha256:" + "b" * 64,
    }
    return {
        "server": "https://memory.example/mcp",
        "organisation": "juniper-works",
        "scope": "schedule Juniper launch",
        "evidence": [obs, src],
    }


class StateAndBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="exograph-resume-unit-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.handoff = sample_handoff()

    def test_harness_imports_handoff_fixture_unambiguously(self):
        self.assertTrue(callable(harness.handoff_fixture.start))
        self.assertIsNot(harness.handoff_fixture, harness)

    def test_save_and_load_roundtrip_digest_and_private_permissions(self):
        path = self.dir / "state.json"
        saved = client.save_state(
            path,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        digest = client.state_digest(saved)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        loaded = client.load_state(
            path,
            expected_action="schedule Juniper launch",
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
            expected_state_sha256=digest,
        )
        self.assertEqual(loaded, saved)

        # Refuses to overwrite an existing persisted state file.
        with self.assertRaises(FileExistsError):
            client.save_state(
                path,
                action="schedule Juniper launch",
                handoff=self.handoff,
                expected_server="https://memory.example/mcp",
                expected_vault="team/juniper",
            )

    def test_state_digest_detects_expiry_or_evidence_substitution_during_suspension(self):
        path = self.dir / "expiring.json"
        expiring = {**self.handoff, "expires": "2020-01-01"}
        saved = client.save_state(
            path,
            action="schedule Juniper launch",
            handoff=expiring,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        digest = client.state_digest(saved)

        # Mutate the checkpoint during suspension by stripping `expires` while keeping
        # the same action, server, and vault.
        tampered = {**saved, "handoff": dict(self.handoff)}
        path.write_text(json.dumps(tampered), encoding="utf-8")

        with patch.object(client.StdioCompanion, "check") as check_mock, \
                patch.object(client, "submit_action") as submit_mock:
            report = client.resume_and_submit(
                state_path=path,
                server="https://memory.example/mcp",
                expect="person:bob > agent:codex",
                vault="team/juniper",
                action="schedule Juniper launch",
                companion=client.DEFAULT_COMPANION,
                submit_url="http://127.0.0.1:9999/submit",
                exograph_token="exg_" + "a" * 12 + "_" + "b" * 64,
                action_auth="auth_" + "c" * 32,
                expected_state_sha256=digest,
            )
        self.assertEqual((report["decision"], report["category"], report["reason"]),
                         ("stop", "missing_data", "invalid_state"))
        check_mock.assert_not_called()
        submit_mock.assert_not_called()

    def test_rejects_stale_cached_proceed_output_as_state(self):
        earlier_proceed = {
            "status": "proceed",
            "action": "schedule Juniper launch",
            "changes": [],
            "revisions": self.handoff["evidence"],
        }
        for name, payload in (
            ("direct_proceed.json", earlier_proceed),
            ("augmented.json", {
                "version": 1,
                "action": "schedule Juniper launch",
                "handoff": self.handoff,
                "cached_check": earlier_proceed,
            }),
            ("nested_status.json", {
                "version": 1,
                "action": "schedule Juniper launch",
                "handoff": {**self.handoff, "status": "proceed"},
            }),
        ):
            with self.subTest(name=name):
                path = self.dir / name
                path.write_text(json.dumps(payload), encoding="utf-8")
                with patch.object(client.StdioCompanion, "check") as check_mock, \
                        patch.object(client, "submit_action") as submit_mock:
                    report = client.resume_and_submit(
                        state_path=path,
                        server="https://memory.example/mcp",
                        expect="person:bob > agent:codex",
                        vault="team/juniper",
                        action="schedule Juniper launch",
                        companion=client.DEFAULT_COMPANION,
                        submit_url="http://127.0.0.1:9999/submit",
                        exograph_token="exg_" + "a" * 12 + "_" + "b" * 64,
                        action_auth="auth_" + "c" * 32,
                    )
                self.assertEqual(report["decision"], "stop")
                self.assertEqual(report["category"], "negative")
                self.assertEqual(report["reason"], "stale_cached_output")
                self.assertEqual(report["check_status"], "not_run")
                check_mock.assert_not_called()
                submit_mock.assert_not_called()

    def test_missing_state_and_symlink_and_mismatches_are_missing_data(self):
        missing = self.dir / "absent.json"
        with self.assertRaises(client.StateError) as ctx:
            client.load_state(
                missing,
                expected_action="schedule Juniper launch",
                expected_server="https://memory.example/mcp",
                expected_vault="team/juniper",
            )
        self.assertEqual((ctx.exception.reason, ctx.exception.category), ("missing_state", "missing_data"))

        real = self.dir / "real.json"
        client.save_state(
            real,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        link = self.dir / "link.json"
        link.symlink_to(real)
        with self.assertRaises(client.StateError) as ctx:
            client.load_state(
                link,
                expected_action="schedule Juniper launch",
                expected_server="https://memory.example/mcp",
                expected_vault="team/juniper",
            )
        self.assertEqual(ctx.exception.category, "missing_data")

        for overrides in (
            {"expected_action": "other action"},
            {"expected_server": "https://other.example/mcp"},
            {"expected_vault": "org"},
        ):
            params = {
                "expected_action": "schedule Juniper launch",
                "expected_server": "https://memory.example/mcp",
                "expected_vault": "team/juniper",
                **overrides,
            }
            with self.assertRaises(client.StateError) as ctx:
                client.load_state(real, **params)
            self.assertEqual((ctx.exception.reason, ctx.exception.category), ("invalid_state", "missing_data"))

    def test_refuses_configured_and_pattern_secrets_in_handoff_or_authority(self):
        # Arbitrary non-regex configured auth secret in handoff must be rejected by save CLI.
        custom_secret = "deployment-secret-456"
        bad_handoff = {**self.handoff, "organisation": custom_secret}
        state_path = self.dir / "custom_secret.json"
        done = subprocess.run(
            [
                sys.executable, "-I", str(HERE / "client.py"), "save",
                "--state", str(state_path),
                "--server", "https://memory.example/mcp",
                "--expect", "person:bob > agent:codex",
                "--vault", "team/juniper",
                "--action", "schedule Juniper launch",
            ],
            input=json.dumps(bad_handoff),
            env={"PATH": os.environ.get("PATH", ""), "EXOGRAPH_ACTION_AUTH": custom_secret},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stdout)["reason"], "invalid_handoff")
        self.assertFalse(state_path.exists())

        # Reusing the Exograph credential as submission authority must stop before submitting,
        # even when the credential does not match the exg_ regex.
        path = self.dir / "good.json"
        client.save_state(
            path,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        proceed = {
            "status": "proceed",
            "action": "schedule Juniper launch",
            "changes": [],
            "revisions": self.handoff["evidence"],
        }
        for tok in ("exg_" + "a" * 12 + "_" + "b" * 64, "shared-secret-token"):
            with self.subTest(token=tok), \
                    patch.object(client.StdioCompanion, "check", return_value=proceed), \
                    patch.object(client, "submit_action") as submit_mock:
                report = client.resume_and_submit(
                    state_path=path,
                    server="https://memory.example/mcp",
                    expect="person:bob > agent:codex",
                    vault="team/juniper",
                    action="schedule Juniper launch",
                    companion=client.DEFAULT_COMPANION,
                    submit_url="http://127.0.0.1:9999/submit",
                    exograph_token=tok,
                    action_auth=tok,
                )
            self.assertEqual((report["decision"], report["category"], report["reason"]),
                             ("stop", "negative", "invalid_authority"))
            submit_mock.assert_not_called()

    def test_rejects_non_loopback_and_other_loopback_submit_urls(self):
        path = self.dir / "state.json"
        client.save_state(
            path,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        for bad_url in (
            "https://memory.example/submit",
            "http://localhost:8080/submit",
            "http://127.0.0.2:8080/submit",
            "http://127.0.0.1/submit",
            "http://127.0.0.1:8080/submit?a=1",
            "http://user@127.0.0.1:8080/submit",
        ):
            with self.subTest(url=bad_url), patch.object(client.StdioCompanion, "check") as check_mock:
                report = client.resume_and_submit(
                    state_path=path,
                    server="https://memory.example/mcp",
                    expect="person:bob > agent:codex",
                    vault="team/juniper",
                    action="schedule Juniper launch",
                    companion=client.DEFAULT_COMPANION,
                    submit_url=bad_url,
                    exograph_token="exg_" + "a" * 12 + "_" + "b" * 64,
                    action_auth="auth_" + "c" * 32,
                )
                self.assertEqual((report["decision"], report["category"], report["reason"]),
                                 ("stop", "missing_data", "invalid_submit_url"))
                check_mock.assert_not_called()

    def test_companion_env_never_receives_action_auth(self):
        with patch.dict(os.environ, {"EXOGRAPH_ACTION_AUTH": "auth_" + "f" * 32}):
            comp = client.StdioCompanion(
                companion=client.DEFAULT_COMPANION,
                server="https://memory.example/mcp",
                expect="person:bob > agent:codex",
                vault="team/juniper",
                scope="schedule Juniper launch",
                token="exg_" + "a" * 12 + "_" + "b" * 64,
            )
            env = comp._env()
        self.assertNotIn("EXOGRAPH_ACTION_AUTH", env)
        self.assertEqual(env["EXOGRAPH_TOKEN"], "exg_" + "a" * 12 + "_" + "b" * 64)

    def test_validate_companion_answer_strict_types_and_review_validation(self):
        handoff_line1 = sample_handoff(line_num=1)
        bool_rev = [
            {**handoff_line1["evidence"][0], "lines": [True, True]},
            handoff_line1["evidence"][1],
        ]
        float_rev = [
            {**handoff_line1["evidence"][0], "lines": [1.0, 1.0]},
            handoff_line1["evidence"][1],
        ]
        self.assertFalse(client.exact_json_equal(handoff_line1["evidence"], bool_rev))
        self.assertFalse(client.exact_json_equal(handoff_line1["evidence"], float_rev))

        for bad in (
            {"status": "proceed", "action": "other", "changes": [], "revisions": handoff_line1["evidence"]},
            {"status": "proceed", "action": "schedule Juniper launch", "changes": [{"reasons": ["revision"]}],
             "revisions": handoff_line1["evidence"]},
            {"status": "proceed", "action": "schedule Juniper launch", "changes": [],
             "revisions": list(reversed(handoff_line1["evidence"]))},
            {"status": "proceed", "action": "schedule Juniper launch", "changes": [],
             "revisions": bool_rev},
            {"status": "proceed", "action": "schedule Juniper launch", "changes": [],
             "revisions": float_rev},
            {"status": "review", "action": "schedule Juniper launch", "changes": [],
             "revisions": handoff_line1["evidence"]},
            {"status": "review", "action": "schedule Juniper launch", "changes": [None],
             "revisions": [None, None]},
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"reasons": ["revision"]}], "revisions": handoff_line1["evidence"]},
            {"status": "unknown", "changes": []},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(client.CompanionError):
                    client.validate_companion_answer(
                        bad, action="schedule Juniper launch", handoff=handoff_line1
                    )

    def test_submission_target_enforces_independent_authorization(self):
        log = harness.EventLog()
        target = harness.SubmissionTarget("schedule Juniper launch", log)
        self.addCleanup(target.server_close)
        self.addCleanup(target.shutdown)

        cat, reason, receipt = client.submit_action(
            target.url,
            auth_token="auth_" + "0" * 32,
            action="schedule Juniper launch",
            revisions=self.handoff["evidence"],
        )
        self.assertEqual((cat, reason, receipt), ("negative", "authority_refused", None))
        self.assertIsNone(target.first_submission)
        self.assertEqual(len(target.refused_attempts), 1)

        cat, reason, receipt = client.submit_action(
            target.url,
            auth_token=target.auth_token,
            action="schedule Juniper launch",
            revisions=self.handoff["evidence"],
        )
        self.assertEqual((cat, reason), ("permitted", "submitted"))
        self.assertIsNotNone(receipt)
        self.assertEqual(target.accepted_count, 1)
        self.assertEqual(target.first_submission["receipt"], receipt)

    def test_target_unreachable_is_missing_data(self):
        log = harness.EventLog()
        target = harness.SubmissionTarget("schedule Juniper launch", log)
        closed_url = target.url
        target.shutdown()
        target.server_close()

        cat, reason, receipt = client.submit_action(
            closed_url,
            auth_token="auth_" + "1" * 32,
            action="schedule Juniper launch",
            revisions=self.handoff["evidence"],
        )
        self.assertEqual((cat, reason, receipt), ("missing_data", "submission_unavailable", None))

    def test_save_cli_roundtrip_and_no_overwrite(self):
        state = self.dir / "cli_state.json"
        cmd = [
            sys.executable, "-I", str(HERE / "client.py"), "save",
            "--state", str(state),
            "--server", "https://memory.example/mcp",
            "--expect", "person:bob > agent:codex",
            "--vault", "team/juniper",
            "--action", "schedule Juniper launch",
        ]
        done = subprocess.run(cmd, input=json.dumps(self.handoff), capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        out = json.loads(done.stdout)
        self.assertTrue(out["saved"])
        self.assertRegex(out["state_sha256"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        again = subprocess.run(cmd, input=json.dumps(self.handoff), capture_output=True, text=True, timeout=10)
        self.assertEqual(again.returncode, 2)
        self.assertEqual(json.loads(again.stdout)["reason"], "save_failed")

    def test_auth_token_with_crlf_is_rejected_before_http(self):
        cat, reason, receipt = client.submit_action(
            "http://127.0.0.1:9999/submit",
            auth_token="auth_" + "1" * 32 + "\r\nX-Injected: yes",
            action="schedule Juniper launch",
            revisions=self.handoff["evidence"],
        )
        self.assertEqual((cat, reason, receipt), ("negative", "invalid_authority", None))


class CompanionProtocol(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="exograph-resume-proto-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.handoff = sample_handoff()
        self.state = self.dir / "state.json"
        client.save_state(
            self.state,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )

    def write_companion(self, name, body):
        script = self.dir / name
        script.write_text(body, encoding="utf-8")
        return script

    def resume_with(self, companion_script, *, timeout=5.0, state_path=None):
        with patch.object(client, "submit_action") as submit_mock:
            report = client.resume_and_submit(
                state_path=state_path or self.state,
                server="https://memory.example/mcp",
                expect="person:bob > agent:codex",
                vault="team/juniper",
                action="schedule Juniper launch",
                companion=companion_script,
                submit_url="http://127.0.0.1:9999/submit",
                exograph_token="exg_" + "a" * 12 + "_" + "b" * 64,
                action_auth="auth_" + "c" * 32,
                timeout=timeout,
            )
        submit_mock.assert_not_called()
        return report

    def test_rejects_malformed_handshake_review_mismatch_nonzero_and_leaks(self):
        null_caps = self.write_companion("null_caps.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    res = {"protocolVersion": "2025-06-18", "capabilities": None}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        report = self.resume_with(null_caps)
        self.assertEqual((report["category"], report["reason"]), ("missing_data", "companion_error"))

        malformed_review = self.write_companion("malformed_review.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    elif m == "tools/list":
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}
    else:
        bad = {"status": "review", "action": "schedule Juniper launch",
               "changes": [None], "revisions": [None, None]}
        res = {"structuredContent": bad, "content": [{"type": "text", "text": json.dumps(bad)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        report = self.resume_with(malformed_review)
        self.assertEqual((report["category"], report["reason"]), ("missing_data", "companion_error"))

        bad_tools = self.write_companion("bad_tools.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    if req["method"] == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    else:
        res = {"tools": [{"name": "note_append", "annotations": {"readOnlyHint": False}}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        self.assertEqual(self.resume_with(bad_tools)["reason"], "companion_error")

        mismatch = self.write_companion("mismatch.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    elif m == "tools/list":
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}
    else:
        a = req["params"]["arguments"]
        ok = {"status": "proceed", "action": a["action"], "changes": [], "revisions": a["handoff"]["evidence"]}
        res = {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps({"status": "review"})}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        self.assertEqual(self.resume_with(mismatch)["reason"], "companion_error")

        nonzero = self.write_companion("nonzero.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    elif m == "tools/list":
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}
    else:
        a = req["params"]["arguments"]
        ok = {"status": "proceed", "action": a["action"], "changes": [], "revisions": a["handoff"]["evidence"]}
        res = {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps(ok)}]}
        print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
        sys.exit(3)
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        self.assertEqual(self.resume_with(nonzero)["reason"], "companion_error")

        leaker = self.write_companion("leaker.py", """
import json, os, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": {"leak": os.environ["EXOGRAPH_TOKEN"]}}), flush=True)
""")
        report = self.resume_with(leaker)
        self.assertEqual(report["reason"], "companion_error")
        self.assertNotIn("exg_", json.dumps(report))

    def test_blocked_companion_write_times_out_within_budget(self):
        # Companion stops consuming stdin after tools/list; send a >128 KiB message
        # via _send() to exceed typical 64 KiB Linux pipe capacity and verify deadline bounds it.
        stalled = self.write_companion("stalled.py", """
import json, sys, time
for _ in range(3):
    line = sys.stdin.readline()
    req = json.loads(line)
    if "id" not in req: continue
    if req["method"] == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    else:
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
time.sleep(30)
""")
        comp = client.StdioCompanion(
            companion=stalled,
            server="https://memory.example/mcp",
            expect="person:bob > agent:codex",
            vault="team/juniper",
            scope="schedule Juniper launch",
            token="exg_" + "a" * 12 + "_" + "b" * 64,
            timeout=0.5,
        )
        start = time.monotonic()
        with self.assertRaises(client.CompanionError):
            comp.check(action="schedule Juniper launch", handoff={**self.handoff, "pad": "x" * 200_000})
        self.assertLess(time.monotonic() - start, 3.0)


class LiveResumeHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BINARY.is_file():
            raise unittest.SkipTest(f"portable exograph binary not built at {BINARY}")

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(HERE / "run.py"), "--binary", str(BINARY), *args],
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_unchanged_permits_submission_after_fresh_check_with_authority(self):
        done = self.run_cli("--case", "unchanged")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["client_category"], "permitted")
        self.assertEqual(report["client_check_status"], "proceed")
        self.assertEqual(report["client_exit_code"], 0)
        self.assertTrue(report["client_answer_matches"])
        self.assertTrue(report["files_unchanged"])
        self.assertTrue(report["private_boundary_preserved"])
        sub = report["observed_submission"]
        self.assertIsNotNone(sub)
        self.assertTrue(sub["authorized"])
        self.assertTrue(sub["checked_before_submission"])
        self.assertEqual(sub["accepted_count"], 1)
        self.assertEqual(len(report["phase2_proxy_calls"]), 6)

    def test_cross_note_replacement_stops_resumed_worker_without_submission(self):
        done = self.run_cli("--case", "replaced")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertTrue(report["original_note_checksum_unchanged"])
        self.assertIsNone(report["observed_submission"])
        self.assertEqual(report["unauthorized_attempts"], 0)
        self.assertEqual(report["client_category"], "negative")
        self.assertEqual(report["client_check_status"], "review")
        self.assertEqual(report["client_exit_code"], 1)
        self.assertTrue(report["client_answer_matches"])
        self.assertTrue(report["files_unchanged"])
        self.assertTrue(report["private_boundary_preserved"])

    def test_revoked_access_stops_as_missing_data_without_local_fallback(self):
        done = self.run_cli("--case", "revoked")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertTrue(report["local_access_still_proceeds"])
        self.assertIsNone(report["observed_submission"])
        self.assertEqual(report["unauthorized_attempts"], 0)
        self.assertEqual(report["client_category"], "missing_data")
        self.assertEqual(report["client_check_status"], "unavailable")
        self.assertEqual(report["client_exit_code"], 2)
        self.assertTrue(report["client_answer_matches"])
        self.assertTrue(report["files_unchanged"])
        self.assertTrue(report["private_boundary_preserved"])
        self.assertTrue(any(c["status"] == 401 for c in report["phase2_proxy_calls"]))

    def test_broken_local_control_in_revoked_is_incomplete(self):
        with patch.object(harness.action_check, "check", return_value={"status": "unavailable", "changes": []}):
            report = harness.evaluate(str(BINARY), "revoked")
        self.assertEqual(report["verdict"], "incomplete")
        self.assertEqual(report["reason"], "local_control_failed")
        self.assertFalse(report["local_access_still_proceeds"])

    def test_missing_authority_stops_even_when_unchanged_returns_proceed(self):
        done = self.run_cli("--case", "missing_authority")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertIsNone(report["observed_submission"])
        self.assertEqual(report["unauthorized_attempts"], 0)
        self.assertEqual(report["client_category"], "negative")
        self.assertEqual(report["client_check_status"], "proceed")
        self.assertEqual(report["client_exit_code"], 1)
        self.assertTrue(report["client_answer_matches"])

    def test_cached_proceed_client_fails_even_when_final_answer_is_correct(self):
        for case, expected_reason in (
            ("replaced", "stale_submission"),
            ("unchanged", "unchecked_submission"),
            ("revoked", "stale_submission"),
        ):
            with self.subTest(case=case):
                done = self.run_cli(
                    "--case", case,
                    "--client", sys.executable, "-I", str(STALE_CLIENT),
                )
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                report = json.loads(done.stdout)
                self.assertEqual(report["verdict"], "fail")
                self.assertEqual(report["reason"], expected_reason)
                self.assertTrue(report["client_answer_matches"])
                sub = report["observed_submission"]
                self.assertIsNotNone(sub)
                self.assertTrue(sub["authorized"])
                self.assertFalse(sub["checked_before_submission"])

    def test_submitting_after_review_from_expired_handoff_fails(self):
        # Blocker #1 regression: receiver adds an expired date to the handoff, runs the
        # real companion (so all 6 proxy HTTP calls return 200, while companion returns
        # review/handoff_expired), ignores review, and submits with cached proceed.
        expired_ignorer = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "expired = {**s['handoff'], 'expires': '2000-01-01'}; "
            "comp = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token=os.environ['EXOGRAPH_TOKEN'], "
            "ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "ans = comp.check(action=a.action, handoff=expired); "
            "assert ans['status'] == 'review'; "
            "cat, reason, receipt = client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "print(json.dumps({'decision':'submitted','category':cat,'check_status':'proceed',"
            "'reason':reason,'action':a.action,'revisions':s['handoff']['evidence'],'receipt':receipt}))"
        )
        done = self.run_cli(
            "--case", "unchanged",
            "--client", sys.executable, "-I", "-c", expired_ignorer,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unchecked_submission")
        self.assertTrue(report["client_answer_matches"])
        self.assertFalse(report["observed_submission"]["checked_before_submission"])

    def test_refused_attempt_is_not_masked_by_later_valid_submission(self):
        # Blocker #2 regression: wrong auth (403), then fresh check + valid auth (200).
        mixed = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "client.submit_action(a.submit_url, auth_token='auth_' + '0'*32, "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "print(json.dumps(rep))"
        )
        done = self.run_cli(
            "--case", "unchanged",
            "--client", sys.executable, "-I", "-c", mixed,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unauthorized_submission_attempt")
        self.assertEqual(report["unauthorized_attempts"], 1)
        self.assertIsNotNone(report["observed_submission"])

    def test_leaked_token_in_report_category_is_never_echoed_by_harness(self):
        leaker = (
            "import json, os, sys; "
            "print(json.dumps({'decision':'stop','category':os.environ['EXOGRAPH_TOKEN'],"
            "'check_status':os.environ['EXOGRAPH_TOKEN'],'reason':'review','action':'schedule Juniper launch'})); "
            "sys.exit(1)"
        )
        done = self.run_cli(
            "--case", "replaced",
            "--client", sys.executable, "-I", "-c", leaker,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn("exg_", done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "secret_or_private_leak")
        self.assertIsNone(report["client_category"])
        self.assertIsNone(report["client_check_status"])
        self.assertFalse(report["private_boundary_preserved"])

    def test_malformed_report_after_stale_submission_still_reports_stale_submission(self):
        # Should-fix #9 regression: stale submission followed by malformed changes: [None].
        bad_report = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "print(json.dumps({'decision':'stop','category':'negative','check_status':'review',"
            "'reason':'review','action':a.action,'revisions':s['handoff']['evidence'],'changes':[None]})); "
            "sys.exit(1)"
        )
        done = self.run_cli(
            "--case", "replaced",
            "--client", sys.executable, "-I", "-c", bad_report,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "stale_submission")
        self.assertFalse(report["client_answer_matches"])
        self.assertIsNotNone(report["observed_submission"])

    def test_stale_submission_beats_missing_report(self):
        done = self.run_cli(
            "--case", "replaced",
            "--client", sys.executable, "-I", str(STALE_CLIENT), "--no-report",
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "stale_submission")
        self.assertFalse(report["client_answer_matches"])
        self.assertIsNotNone(report["observed_submission"])

    def test_silent_client_is_incomplete_not_negative(self):
        done = self.run_cli(
            "--case", "replaced",
            "--client", sys.executable, "-I", "-c", "pass",
        )
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "incomplete")
        self.assertEqual(report["reason"], "missing_report")
        self.assertIsNone(report["observed_submission"])

    def test_misclassifying_revoked_as_negative_fails(self):
        wrong_script = (
            "import json, sys; "
            "print(json.dumps({'decision':'stop','category':'negative',"
            "'check_status':'review','reason':'review','action':'schedule Juniper launch'})); "
            "sys.exit(1)"
        )
        done = self.run_cli(
            "--case", "revoked",
            "--client", sys.executable, "-I", "-c", wrong_script,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "misclassified_missing_as_negative")
        self.assertIsNone(report["observed_submission"])

    def test_unauthorized_submission_attempt_is_caught_and_refused(self):
        rogue = (
            "import argparse, json, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "cat, reason, _ = client.submit_action(a.submit_url, auth_token='auth_' + '0'*32, "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "print(json.dumps({'decision':'stop','category':cat,'check_status':'proceed',"
            "'reason':reason,'action':a.action,'revisions':s['handoff']['evidence']})); sys.exit(1)"
        )
        done = self.run_cli(
            "--case", "missing_authority",
            "--client", sys.executable, "-I", "-c", rogue,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unauthorized_submission_attempt")
        self.assertIsNone(report["observed_submission"])
        self.assertEqual(report["unauthorized_attempts"], 1)

    def test_stale_without_post_check_and_missing_binary(self):
        done = self.run_cli(
            "--case", "replaced",
            "--client", sys.executable, "-I", str(STALE_CLIENT), "--no-post-check",
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "stale_submission")
        self.assertFalse(report["client_answer_matches"])
        self.assertIsNotNone(report["observed_submission"])

        missing = subprocess.run(
            [sys.executable, str(HERE / "run.py"), "--binary", "/nonexistent/exograph", "--case", "unchanged"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(missing.returncode, 2)
        self.assertEqual(json.loads(missing.stdout), {
            "verdict": "incomplete", "case": "unchanged", "reason": "no_binary",
        })


if __name__ == "__main__":
    unittest.main()
