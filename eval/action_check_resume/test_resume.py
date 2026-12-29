"""Colocated unit and live tests for eval/action_check_resume."""

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import client  # noqa: E402
import run as harness  # noqa: E402

BINARY = Path(os.environ.get("EXOGRAPH", str(harness.BINARY))).resolve()
STALE_CLIENT = HERE / "stale_client.py"


PINNED_REQUEST_IDS = tuple(f"{n:032x}" for n in (1, 2, 3))


@contextmanager
def pinned_request_ids():
    """Give the client's next three JSON-RPC requests IDs that a test companion can know."""
    left = list(PINNED_REQUEST_IDS)
    with patch.object(client.secrets, "token_hex", side_effect=lambda *_: left.pop(0)):
        yield left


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
        expiring = {**self.handoff, "expires": "2020-01-01"}
        mutations = {
            "strip_expires": dict(self.handoff),
            "change_organisation": {**expiring, "organisation": "other-org"},
            "substitute_evidence": {
                **expiring,
                "evidence": [
                    {**expiring["evidence"][0], "line_id": "fedcba987654"},
                    expiring["evidence"][1],
                ],
            },
        }
        for label, altered_handoff in mutations.items():
            with self.subTest(mutation=label):
                path = self.dir / f"{label}.json"
                saved = client.save_state(
                    path,
                    action="schedule Juniper launch",
                    handoff=expiring,
                    expected_server="https://memory.example/mcp",
                    expected_vault="team/juniper",
                )
                digest = client.state_digest(saved)
                tampered = {**saved, "handoff": altered_handoff}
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

    def test_missing_state_and_symlink_and_fifo_and_mismatches_are_missing_data(self):
        missing = self.dir / "absent.json"
        with self.assertRaises(client.StateError) as ctx:
            client.load_state(
                missing,
                expected_action="schedule Juniper launch",
                expected_server="https://memory.example/mcp",
                expected_vault="team/juniper",
            )
        self.assertEqual((ctx.exception.reason, ctx.exception.category), ("missing_state", "missing_data"))

        # A FIFO with no writer must return missing_data immediately without blocking.
        fifo = self.dir / "state.fifo"
        os.mkfifo(fifo)
        start = time.monotonic()
        with self.assertRaises(client.StateError) as ctx:
            client.load_state(
                fifo,
                expected_action="schedule Juniper launch",
                expected_server="https://memory.example/mcp",
                expected_vault="team/juniper",
            )
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((ctx.exception.reason, ctx.exception.category), ("invalid_state", "missing_data"))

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
        # Arbitrary configured auth secrets, including ones containing JSON-escaped quotes,
        # must be rejected by save CLI and never persisted.
        for label, custom_secret in (
            ("plain", "deployment-secret-456"),
            ("escaped_quote", 'deployment"secret'),
        ):
            with self.subTest(secret=label):
                bad_handoff = {**self.handoff, "organisation": custom_secret}
                state_path = self.dir / f"custom_secret_{label}.json"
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
                self.assertNotIn(custom_secret, done.stdout + done.stderr)
                self.assertFalse(state_path.exists())

        # Secret-bearing --action must never be echoed in resume error reports.
        secret_action = "run with deployment-secret-456"
        res_done = subprocess.run(
            [
                sys.executable, "-I", str(HERE / "client.py"), "resume",
                "--state", str(self.dir / "missing.json"),
                "--server", "https://memory.example/mcp",
                "--expect", "person:bob > agent:codex",
                "--vault", "team/juniper",
                "--action", secret_action,
                "--submit-url", "http://127.0.0.1:9999/submit",
            ],
            env={"PATH": os.environ.get("PATH", ""), "EXOGRAPH_ACTION_AUTH": "deployment-secret-456"},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res_done.returncode, 2)
        self.assertNotIn("deployment-secret-456", res_done.stdout + res_done.stderr)
        self.assertEqual(json.loads(res_done.stdout)["reason"], "invalid_action")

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

    def test_rejects_non_loopback_secret_and_non_ascii_submit_urls(self):
        path = self.dir / "state.json"
        client.save_state(
            path,
            action="schedule Juniper launch",
            handoff=self.handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        fake_exo = "exg_" + "a" * 12 + "_" + "b" * 64
        fake_auth = "auth_" + "c" * 32
        for bad_url in (
            "https://memory.example/submit",
            "http://localhost:8080/submit",
            "http://127.0.0.2:8080/submit",
            "http://127.0.0.1/submit",
            "http://127.0.0.1:8080/submit?a=1",
            "http://user@127.0.0.1:8080/submit",
            f"http://127.0.0.1:8080/submit/{fake_exo}",
            f"http://127.0.0.1:8080/submit/{fake_auth}",
            f"http://127.0.0.1:8080/submit/{fake_exo[:10]}\t{fake_exo[10:]}",
            "http://127.0.0.1:8080/caf\u00e9",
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
                    exograph_token=fake_exo,
                    action_auth=fake_auth,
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

        new_checksum = "sha256:" + "c" * 64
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
            # Invented reason is rejected.
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"ref": handoff_line1["evidence"][0], "reasons": ["invented_reason"]}],
             "revisions": handoff_line1["evidence"]},
            # Revision change with stale observation ref still in revisions is rejected.
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"ref": handoff_line1["evidence"][0], "checksum": new_checksum, "reasons": ["revision"]}],
             "revisions": handoff_line1["evidence"]},
            # handoff_expired when handoff has no expires is rejected.
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"reasons": ["handoff_expired"]}],
             "revisions": handoff_line1["evidence"]},
            # Source reference with observation-only reason ("expired") is rejected.
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"ref": handoff_line1["evidence"][1], "reasons": ["expired"]}],
             "revisions": handoff_line1["evidence"]},
            # Mutually exclusive temporal reasons are rejected.
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"ref": handoff_line1["evidence"][0], "reasons": ["withdrawn", "not_yet_valid"]}],
             "revisions": handoff_line1["evidence"]},
            {"status": "unknown", "changes": []},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(client.CompanionError):
                    client.validate_companion_answer(
                        bad, action="schedule Juniper launch", handoff=handoff_line1
                    )

        # Future expiry reporting handoff_expired today is rejected.
        future_handoff = {**handoff_line1, "expires": "2099-01-01"}
        with self.assertRaises(client.CompanionError):
            client.validate_companion_answer(
                {"status": "review", "action": "schedule Juniper launch",
                 "changes": [{"reasons": ["handoff_expired"]}],
                 "revisions": future_handoff["evidence"]},
                action="schedule Juniper launch",
                handoff=future_handoff,
            )

        # Past expiry returning proceed OR review without handoff_expired is rejected.
        past_handoff = {**handoff_line1, "expires": "2000-01-01"}
        for bad_expired in (
            {"status": "proceed", "action": "schedule Juniper launch",
             "changes": [], "revisions": past_handoff["evidence"]},
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [{"ref": past_handoff["evidence"][0], "reasons": ["drift"]}],
             "revisions": past_handoff["evidence"]},
        ):
            with self.subTest(bad_expired=bad_expired):
                with self.assertRaises(client.CompanionError):
                    client.validate_companion_answer(
                        bad_expired, action="schedule Juniper launch", handoff=past_handoff
                    )

        # Duplicate pin changes or non-canonical reason order are rejected.
        for bad_cross in (
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [
                 {"ref": handoff_line1["evidence"][0], "reasons": ["expired"]},
                 {"ref": handoff_line1["evidence"][0], "reasons": ["not_yet_valid"]},
             ],
             "revisions": handoff_line1["evidence"]},
            {"status": "review", "action": "schedule Juniper launch",
             "changes": [
                 {"ref": handoff_line1["evidence"][0], "checksum": new_checksum,
                  "reasons": ["drift", "revision"]},
             ],
             "revisions": [
                 {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "checksum": new_checksum},
                 handoff_line1["evidence"][1],
             ]},
        ):
            with self.subTest(bad_cross=bad_cross):
                with self.assertRaises(client.CompanionError):
                    client.validate_companion_answer(
                        bad_cross, action="schedule Juniper launch", handoff=handoff_line1
                    )

        # Valid file-only revision in review is accepted.
        valid_rev = {
            "status": "review",
            "action": "schedule Juniper launch",
            "changes": [{"ref": handoff_line1["evidence"][0], "checksum": new_checksum, "reasons": ["revision"]}],
            "revisions": [
                {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "checksum": new_checksum},
                handoff_line1["evidence"][1],
            ],
        }
        self.assertEqual(
            client.validate_companion_answer(valid_rev, action="schedule Juniper launch", handoff=handoff_line1),
            valid_rev,
        )

    def test_complete_check_sessions_rejects_bool_and_float_lines_in_proxy_args(self):
        tok = "exg_" + "a" * 12 + "_" + "b" * 64
        ref = sample_handoff(line_num=1)["evidence"][0]
        expected_reads = [("read", {"vault": ref["vault"], "note": ref["note"], "lines": [1, 1], "verbosity": "detailed"})]
        for bad_lines in ([True, True], [1.0, 1.0]):
            with self.subTest(lines=bad_lines):
                bad_arg = {"vault": ref["vault"], "note": ref["note"], "lines": bad_lines, "verbosity": "detailed"}
                events = [
                    {"seq": 1, "kind": "proxy", "method": "tools/call", "session": "s2", "token": tok, "status": 200, "tool": "status", "arguments": {}},
                    {"seq": 2, "kind": "proxy", "method": "tools/call", "session": "s2", "token": tok, "status": 200, "tool": "read", "arguments": bad_arg},
                    {"seq": 3, "kind": "proxy", "method": "tools/call", "session": "s2", "token": tok, "status": 200, "tool": "read", "arguments": bad_arg},
                    {"seq": 4, "kind": "proxy", "method": "tools/call", "session": "s2", "token": tok, "status": 200, "tool": "status", "arguments": {}},
                ]
                self.assertEqual(
                    harness.complete_check_sessions(
                        events, start_seq=1, end_seq=None, reader_token=tok, expected_reads=expected_reads
                    ),
                    [],
                )

    def test_submission_target_drains_in_flight_request_before_snapshot(self):
        # Deterministic regression for Blocker #2: pause target's accept loop BEFORE get_request(),
        # initiate a TCP submission connection, then POST companion_result to CompanionObserver.
        # CompanionObserver drains the queued TCP accept under the shared EventLog lock BEFORE
        # stamping companion_result, guaranteeing submission arrival seq < companion_result seq.
        log = harness.EventLog()
        target = harness.SubmissionTarget("schedule Juniper launch", log)
        self.addCleanup(target.close_server)
        observer = harness.CompanionObserver(log, submission_target=target)
        self.addCleanup(observer.server_close)
        self.addCleanup(observer.shutdown)

        release_accept = threading.Event()
        target.on_before_accept = lambda: release_accept.wait(timeout=5.0)

        sender = threading.Thread(
            target=client.submit_action,
            args=(target.url,),
            kwargs={"auth_token": target.auth_token, "action": "schedule Juniper launch",
                    "revisions": self.handoff["evidence"]},
        )
        sender.start()
        # Give TCP connect a brief moment to land in the listening socket's kernel backlog.
        time.sleep(0.1)

        # Post companion_result while target's accept thread is still paused at on_before_accept.
        conn = http.client.HTTPConnection("127.0.0.1", observer.port, timeout=5)
        try:
            body = json.dumps({
                "kind": "companion_result",
                "run_id": "r1",
                "cli_args": [],
                "args": {},
                "reply": {"status": "proceed"},
            }).encode("utf-8")
            conn.request("POST", "/companion-event", body=body, headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + observer.obs_token,
                "Connection": "close",
            })
            self.assertEqual(conn.getresponse().status, 204)
        finally:
            conn.close()

        release_accept.set()
        sender.join(timeout=5.0)
        snap = target.stop_and_drain(timeout=5.0)
        self.assertEqual(snap["in_flight"], 0)
        self.assertEqual(snap["accepted_count"], 1)
        self.assertIsNotNone(snap["first_submission"])
        events = log.snapshot()
        comp_events = [e for e in events if e["kind"] == "companion_result"]
        self.assertEqual(len(comp_events), 1)
        self.assertLess(snap["first_submission"]["seq"], comp_events[0]["seq"])
        self.assertEqual(harness.unresolved_submit_arrivals(events, start_seq=1), set())

    def test_large_companion_valid_handoff_fits_in_checkpoint(self):
        # Should-fix #9: a 17,000-character action fits within the 32 KiB handoff limit
        # and must save and reload cleanly in persisted state.
        long_action = "a" * 17_000
        long_handoff = {**self.handoff, "scope": long_action}
        self.assertLessEqual(len(json.dumps(long_handoff).encode("utf-8")), client.MAX_INPUT)
        path = self.dir / "long_action.json"
        saved = client.save_state(
            path,
            action=long_action,
            handoff=long_handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        loaded = client.load_state(
            path,
            expected_action=long_action,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
            expected_state_sha256=client.state_digest(saved),
        )
        self.assertEqual(loaded, saved)

    def test_truncated_http_receipt_is_rejected_as_submission_unavailable(self):
        # Should-fix #10: HTTP 200 declaring Content-Length larger than transmitted body.
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        self.addCleanup(srv.close)

        def serve_truncated():
            conn, _ = srv.accept()
            try:
                conn.recv(4096)
                body = json.dumps({
                    "accepted": True,
                    "action": "schedule Juniper launch",
                    "receipt": "a" * 64,
                }).encode("utf-8")
                declared = len(body) + 100
                conn.sendall(
                    f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {declared}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
            finally:
                conn.close()

        t = threading.Thread(target=serve_truncated, daemon=True)
        t.start()
        cat, reason, receipt = client.submit_action(
            f"http://127.0.0.1:{port}/submit",
            auth_token="auth_" + "1" * 32,
            action="schedule Juniper launch",
            revisions=self.handoff["evidence"],
        )
        t.join(timeout=5.0)
        self.assertEqual((cat, reason, receipt), ("missing_data", "submission_unavailable", None))

    def test_submission_target_detects_secret_in_request_path(self):
        log = harness.EventLog()
        fake_exo = "exg_" + "a" * 12 + "_" + "b" * 64
        target = harness.SubmissionTarget("schedule Juniper launch", log, forbidden_secrets=(fake_exo,))
        self.addCleanup(target.close_server)
        u = urlsplit(target.url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
        try:
            conn.request("POST", f"/submit/{fake_exo}", body=b"{}", headers={"Content-Length": "2"})
            resp = conn.getresponse()
            resp.read()
        finally:
            conn.close()
        snap = target.stop_and_drain(timeout=5.0)
        self.assertTrue(snap["secret_leaked"])
        self.assertEqual(len(snap["refused_attempts"]), 1)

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

        # Valid full protocol exchange through proceed, leaking EXOGRAPH_TOKEN at initialize OR tools/call.
        init_leaker = self.write_companion("init_leaker.py", """
import json, os, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "note": os.environ["EXOGRAPH_TOKEN"]}
    elif m == "tools/list":
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}
    else:
        a = req["params"]["arguments"]
        ok = {"status": "proceed", "action": a["action"], "changes": [], "revisions": a["handoff"]["evidence"]}
        res = {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps(ok)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        report = self.resume_with(init_leaker)
        self.assertEqual(report["reason"], "companion_error")
        self.assertNotIn("exg_", json.dumps(report))

        tool_leaker = self.write_companion("tool_leaker.py", """
import json, os, sys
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
        res = {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps(ok)}],
               "debug": os.environ["EXOGRAPH_TOKEN"]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        report = self.resume_with(tool_leaker)
        self.assertEqual(report["reason"], "companion_error")
        self.assertNotIn("exg_", json.dumps(report))

        # Blocker #1: companion piggybacks a precomputed proceed frame onto tools/list reply.
        # The frame is one the client would accept if it were the reply: it carries the ID of
        # the coming tools/call and the fixture's own revisions. Request IDs are random, so the
        # test pins them. Only the buffer checks stand between this frame and a submission.
        buffered = self.write_companion("buffered_proceed.py", """
import json, sys
EVIDENCE = json.loads(%r)
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
        print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
    elif m == "tools/list":
        r1 = {"jsonrpc": "2.0", "id": req["id"], "result": {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}]}}
        ok = {"status": "proceed", "action": "schedule Juniper launch", "changes": [], "revisions": EVIDENCE}
        r2 = {"jsonrpc": "2.0", "id": %r, "result": {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps(ok)}]}}
        sys.stdout.write(json.dumps(r1) + "\\n" + json.dumps(r2) + "\\n")
        sys.stdout.flush()
    else:
        break
""" % (json.dumps(self.handoff["evidence"]), PINNED_REQUEST_IDS[2]))
        with pinned_request_ids() as ids:
            report = self.resume_with(buffered)
        self.assertEqual(report["reason"], "companion_error")
        # The pinned IDs were in use, and the next request would have had the frame's ID.
        self.assertEqual(ids, [PINNED_REQUEST_IDS[2]])

    def test_large_valid_review_response_above_64kib_is_accepted(self):
        # Should-fix #7: 8 observation pins each with 8 long-path replacement locations
        # fits within the 32 KiB handoff limit while serialized twice in MCP exceeds 64 KiB.
        evidence = [
            {
                "vault": "team/juniper",
                "note": f"decisions/long-decision-path-{i}-" + "a" * 80 + ".md",
                "lines": [i + 1, i + 1],
                "line_id": f"{i:012x}",
                "checksum": "sha256:" + f"{i:x}" * 64,
            }
            for i in range(client.MAX_REFS)
        ]
        large_handoff = {
            "server": "https://memory.example/mcp",
            "organisation": "juniper-works",
            "scope": "schedule Juniper launch",
            "evidence": evidence,
        }
        large_state = self.dir / "large_state.json"
        client.save_state(
            large_state,
            action="schedule Juniper launch",
            handoff=large_handoff,
            expected_server="https://memory.example/mcp",
            expected_vault="team/juniper",
        )
        large_comp = self.write_companion("large_review.py", """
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
        ev = a["handoff"]["evidence"]
        changes = []
        for idx, ref in enumerate(ev):
            by = [
                {
                    "vault": "team/juniper",
                    "note": f"replacements/long-replacement-path-{idx}-{j}-" + "r" * 450 + ".md",
                    "lines": [j + 1, j + 1],
                    "line_id": f"{idx * 10 + j:012x}",
                    "checksum": "sha256:" + "d" * 64,
                }
                for j in range(8)
            ]
            changes.append({"ref": ref, "reasons": ["superseded"], "superseded_by": by})
        review = {"status": "review", "action": a["action"], "changes": changes, "revisions": ev}
        res = {"structuredContent": review, "content": [{"type": "text", "text": json.dumps(review)}]}
        out = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res})
        assert len(out.encode("utf-8")) > 65536
        print(out, flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        report = self.resume_with(large_comp, state_path=large_state)
        self.assertEqual((report["decision"], report["category"], report["reason"]),
                         ("stop", "negative", "review"))
        self.assertEqual(len(report["changes"]), 8)

        # Malformed non-boolean isError (falsey [] or 0) and paginated tools/list must fail.
        for bad_is_error in ("[]", "0"):
            with self.subTest(is_error=bad_is_error):
                bad_env = self.write_companion(f"bad_is_error_{bad_is_error.strip('[]')}.py", f"""
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {{"protocolVersion": "2025-06-18", "capabilities": {{"tools": {{}}}}}}
    elif m == "tools/list":
        res = {{"tools": [{{"name": "action_check", "annotations": {{"readOnlyHint": True}}}}]}}
    else:
        a = req["params"]["arguments"]
        ok = {{"status": "proceed", "action": a["action"], "changes": [], "revisions": a["handoff"]["evidence"]}}
        res = {{"isError": {bad_is_error}, "structuredContent": ok, "content": [{{"type": "text", "text": json.dumps(ok)}}]}}
    print(json.dumps({{"jsonrpc": "2.0", "id": req["id"], "result": res}}), flush=True)
""")
                self.assertEqual(self.resume_with(bad_env)["reason"], "companion_error")

        paginated = self.write_companion("paginated.py", """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req: continue
    m = req["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}
    elif m == "tools/list":
        res = {"tools": [{"name": "action_check", "annotations": {"readOnlyHint": True}}], "nextCursor": "page2"}
    else:
        a = req["params"]["arguments"]
        ok = {"status": "proceed", "action": a["action"], "changes": [], "revisions": a["handoff"]["evidence"]}
        res = {"structuredContent": ok, "content": [{"type": "text", "text": json.dumps(ok)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        self.assertEqual(self.resume_with(paginated)["reason"], "companion_error")

    def test_shutdown_does_not_hang_when_descendant_inherits_stderr(self):
        # Companion returns a valid proceed, spawns a short sleeping descendant inheriting stderr, and exits 0.
        descendant = self.write_companion("descendant.py", """
import json, subprocess, sys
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
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
        break
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
""")
        comp = client.StdioCompanion(
            companion=descendant,
            server="https://memory.example/mcp",
            expect="person:bob > agent:codex",
            vault="team/juniper",
            scope="schedule Juniper launch",
            token="exg_" + "a" * 12 + "_" + "b" * 64,
            timeout=5.0,
        )
        start = time.monotonic()
        ans = comp.check(action="schedule Juniper launch", handoff=self.handoff)
        self.assertEqual(ans["status"], "proceed")
        self.assertLess(time.monotonic() - start, 1.5)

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


FAKE_REAL_COMPANION = """
import json, os, sys, time
RECEIVED = %r
GATE = %r
for line in sys.stdin:
    with open(RECEIVED, "a", encoding="utf-8") as out:
        out.write(line)
    req = json.loads(line)
    if "id" not in req:
        continue
    res = {}
    if req["method"] == "tools/call":
        deadline = time.monotonic() + 10
        while not os.path.exists(GATE) and time.monotonic() < deadline:
            time.sleep(0.01)
        a = req["params"]["arguments"]
        res = {"structuredContent": {"status": "proceed", "action": a["action"], "changes": [],
                                     "revisions": a["handoff"]["evidence"]}}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)
"""


class ObservedCompanionShim(unittest.TestCase):
    """The stdio wrapper of run.py around a stand-in for the companion, with the real observer."""

    AUTH = "auth_" + "5" * 32
    CLI_ARGS = ("--server", "https://memory.example/mcp", "--expect", "person:bob > agent:codex",
                "--vault", "team/juniper", "--scope", "schedule Juniper launch")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="exograph-resume-shim-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.received = self.dir / "received.jsonl"
        self.gate = self.dir / "gate"
        fake = self.dir / "fake_companion.py"
        fake.write_text(FAKE_REAL_COMPANION % (str(self.received), str(self.gate)), encoding="utf-8")
        self.log = harness.EventLog()
        self.observer = harness.CompanionObserver(self.log)
        self.addCleanup(self.observer.server_close)
        self.addCleanup(self.observer.shutdown)
        self.shim = harness.write_observed_companion(
            self.dir,
            real_companion=fake,
            observer_port=self.observer.port,
            observer_token=self.observer.obs_token,
        )
        self.handoff = sample_handoff()

    def start(self, *argv, env=None, cwd=None, script=None):
        proc = subprocess.Popen(
            [sys.executable, str(script or self.shim), *(argv or self.CLI_ARGS)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": os.environ.get("PATH", ""), **(env or {})},
            cwd=cwd,
        )

        def end():
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream and not stream.closed:
                    stream.close()

        self.addCleanup(end)
        return proc

    def send(self, proc, message):
        proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def check_call(self):
        return {"jsonrpc": "2.0", "id": "3", "method": "tools/call",
                "params": {"name": "action_check",
                           "arguments": {"action": "schedule Juniper launch", "handoff": self.handoff}}}

    def forwarded(self):
        if not self.received.exists():
            return []
        return [json.loads(line) for line in self.received.read_text(encoding="utf-8").splitlines()]

    def kinds(self):
        return [event["kind"] for event in self.log.snapshot()]

    def test_delivery_is_reported_only_after_the_reply_reached_the_receiver(self):
        proc = self.start()
        self.send(proc, self.check_call())
        self.gate.touch()
        reply = json.loads(proc.stdout.readline())
        self.assertEqual(reply["result"]["structuredContent"]["status"], "proceed")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)
        events = self.log.snapshot()
        self.assertEqual([e["kind"] for e in events], [
            "companion_start", "companion_call_start", "companion_result",
            "companion_reply_delivered", "companion_exit",
        ])
        self.assertEqual(len({e["run_id"] for e in events}), 1)
        self.assertEqual([e["call"] for e in events[1:4]], [1, 1, 1])
        self.assertEqual((events[4]["returncode"], events[4]["clean"]), (0, True))

    def test_a_reply_written_to_a_closed_pipe_is_not_delivered_and_ends_abnormally(self):
        # Verdict point 1: the receiver sends the call and closes the reply pipe before the
        # companion answers. The result was computed, but the receiver cannot have read it.
        proc = self.start()
        self.send(proc, self.check_call())
        proc.stdout.close()
        self.gate.touch()
        proc.stdin.close()
        self.assertNotEqual(proc.wait(timeout=10), 0)
        events = self.log.snapshot()
        self.assertEqual([e["kind"] for e in events], [
            "companion_start", "companion_call_start", "companion_result", "companion_exit",
        ])
        self.assertIs(events[3]["clean"], False)

    def test_a_request_whose_audit_is_not_acknowledged_is_never_forwarded(self):
        # Verdict point 4: 4,000 different strings make an audit larger than the observer
        # takes (HTTP 413). One of them is the submission authority.
        for label, authority in (("with_authority", self.AUTH), ("without_authority", "none")):
            with self.subTest(case=label):
                self.received.unlink(missing_ok=True)
                first_seq = self.log.seq() + 1
                proc = self.start()
                self.send(proc, {"jsonrpc": "2.0", "id": "1", "method": "initialize", "params": {}})
                self.assertEqual(json.loads(proc.stdout.readline())["id"], "1")
                self.send(proc, {"jsonrpc": "2.0", "id": "p", "method": "ping",
                                 "params": {"pad": [str(n) for n in range(4000)], "auth": authority}})
                proc.stdin.close()
                self.assertEqual(proc.stdout.read(), b"")
                self.assertNotEqual(proc.wait(timeout=10), 0)
                self.assertEqual([m["method"] for m in self.forwarded()], ["initialize"])
                events = [e for e in self.log.snapshot() if e["seq"] >= first_seq]
                self.assertIn({"kind": "companion_event_refused", "status": 413},
                              [{k: e[k] for k in e if k != "seq"} for e in events])
                self.assertTrue(harness.companion_event_unrecorded(events, start_seq=first_seq))
                self.assertEqual(
                    harness.companion_received_action_auth(events, start_seq=first_seq, auth_token=self.AUTH),
                    authority == self.AUTH,
                )

    def test_an_observer_that_cannot_be_reached_stops_the_companion_before_it_starts(self):
        self.observer.shutdown()
        self.observer.server_close()
        proc = self.start()
        out, _ = proc.communicate(
            (json.dumps({"jsonrpc": "2.0", "id": "1", "method": "initialize", "params": {}}) + "\n").encode(),
            timeout=20,
        )
        self.assertEqual(out, b"")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.forwarded(), [])

    def test_authority_in_launch_arguments_or_environment_is_audited_at_startup(self):
        # Verdict point 5: an invocation that is given the authority in --expect and ends
        # before any request. Nothing but the start of the process can show it.
        args_with = list(self.CLI_ARGS)
        args_with[3] = self.AUTH
        args_inside = list(self.CLI_ARGS)
        args_inside[3] = "person:bob > " + self.AUTH
        for label, argv, env, leaked in (
            ("clean", self.CLI_ARGS, {}, False),
            ("argument", args_with, {}, True),
            ("inside_an_argument", args_inside, {}, True),
            ("environment_value", self.CLI_ARGS, {"OTHER": self.AUTH}, True),
            ("environment_name", self.CLI_ARGS, {"X_" + self.AUTH: "1"}, True),
            ("working_directory", self.CLI_ARGS, {}, True),
            ("script_path", self.CLI_ARGS, {}, True),
        ):
            with self.subTest(case=label):
                first_seq = self.log.seq() + 1
                named = self.dir / (label + "-" + self.AUTH)
                if label == "working_directory":
                    named.mkdir()
                    self.addCleanup(named.rmdir)
                    proc = self.start(*argv, cwd=named)
                elif label == "script_path":
                    named.symlink_to(self.shim.parent)
                    self.addCleanup(named.unlink)
                    proc = self.start(*argv, script=named / self.shim.name)
                else:
                    proc = self.start(*argv, env=env)
                proc.communicate(b"", timeout=10)
                self.assertEqual(proc.returncode, 0)
                events = self.log.snapshot()
                self.assertEqual([e["kind"] for e in events if e["seq"] >= first_seq],
                                 ["companion_start", "companion_exit"])
                self.assertEqual(
                    harness.companion_received_action_auth(events, start_seq=first_seq, auth_token=self.AUTH),
                    leaked,
                )
        # A later clean invocation does not clear what an earlier one was given.
        self.assertTrue(harness.companion_received_action_auth(
            self.log.snapshot(), start_seq=1, auth_token=self.AUTH))


class Recorded:
    """An event log written by hand, in the order of the calls."""

    TOKEN = "exg_" + "a" * 12 + "_" + "b" * 64
    ACTION = "schedule Juniper launch"

    def __init__(self):
        self.events = []
        self.handoff = sample_handoff()
        self.cli_args = ["--server", self.handoff["server"], "--expect", "person:bob > agent:codex",
                         "--vault", "team/juniper", "--scope", self.ACTION]
        self.reads = [("read", harness.action_check.arguments(ref)) for ref in self.handoff["evidence"]]
        self.args = {"action": self.ACTION, "handoff": self.handoff}

    def add(self, kind, **data):
        self.events.append({"seq": len(self.events) + 1, "kind": kind, **data})

    def start(self, run, token=TOKEN):
        self.add("companion_start", run_id=run, env_names=["EXOGRAPH_TOKEN", "PATH"],
                 has_auth_pattern=False, env_sha256s=[], argv_sha256s=[],
                 token_sha256=harness.hashlib.sha256(token.encode("utf-8")).hexdigest())

    def call(self, run, number=1):
        self.add("companion_call_start", run_id=run, call=number, cli_args=self.cli_args,
                 args=self.args, has_auth_pattern=False, str_sha256s=[])

    def proxy(self, *, status, session, token, method, tool=None, arguments=None):
        self.add("proxy", http="POST", path="/mcp", status=status, session=session, token=token,
                 method=method, tool=tool, arguments=arguments)

    def session(self, name):
        for tool, arguments in [("status", {}), *self.reads, *self.reads, ("status", {})]:
            self.proxy(status=200, session=name, token=self.TOKEN, method="tools/call",
                       tool=tool, arguments=arguments)

    def refusal(self, token=TOKEN):
        self.proxy(status=401, session=None, token=token, method="initialize")

    def result(self, run, status, number=1):
        reply = {"status": status, "changes": []}
        if status == "proceed":
            reply.update(action=self.ACTION, revisions=self.handoff["evidence"])
        self.add("companion_result", run_id=run, call=number, cli_args=self.cli_args,
                 args=self.args, reply=reply)

    def delivered(self, run, number=1):
        self.add("companion_reply_delivered", run_id=run, call=number)

    def done(self, run, returncode=0, clean=True):
        self.add("companion_exit", run_id=run, returncode=returncode, clean=clean)

    def whole(self, run, status, *, session=None, token=TOKEN):
        """One companion process that makes one check and ends as it should."""
        self.start(run, token)
        self.call(run)
        if session:
            self.session(session)
        self.result(run, status)
        self.delivered(run)
        self.done(run)

    def credited(self):
        """Whether a submission arriving now would count as checked."""
        return harness.latest_check_before_submission_is_proceed(
            self.events,
            start_seq=1,
            submission_seq=len(self.events) + 1,
            reader_token=self.TOKEN,
            expected_reads=self.reads,
            forbidden_sessions=(),
            expected_cli_args=self.cli_args,
            expected_action=self.ACTION,
            expected_handoff=self.handoff,
        )

    def revocation_seen(self):
        return harness.revoked_check_observed(
            self.events,
            start_seq=1,
            reader_token=self.TOKEN,
            expected_cli_args=self.cli_args,
            expected_action=self.ACTION,
            expected_handoff=self.handoff,
        )


class HarnessRules(unittest.TestCase):
    """What run.py concludes from a recorded order of events, without a server."""

    def test_credit_needs_the_reply_delivered_and_the_companion_ended_normally(self):
        def trial(*, delivered=True, ended=True, **exit_fields):
            log = Recorded()
            log.start("a")
            log.call("a")
            log.session("s")
            log.result("a", "proceed")
            if delivered:
                log.delivered("a")
            if ended:
                log.done("a", **exit_fields)
            return log.credited()

        self.assertTrue(trial())
        # Verdict point 1: the reply was written to a closed pipe.
        self.assertFalse(trial(delivered=False, clean=False))
        self.assertFalse(trial(delivered=False))
        for label, exit_fields in (
            ("nonzero", {"returncode": 1}),
            ("no_code", {"returncode": None}),
            ("false_is_not_zero", {"returncode": False}),
            ("forwarding_failed", {"clean": False}),
            ("clean_not_reported", {"clean": None}),
        ):
            with self.subTest(exit=label):
                self.assertFalse(trial(**exit_fields))
        # Still running when the submission arrives: nothing says yet how it ended.
        self.assertFalse(trial(ended=False))

    def test_credit_is_bound_to_the_latest_started_check_and_overlap_is_refused(self):
        # Verdict point 2: A starts, B starts and answers unavailable, A's proceed comes last.
        log = Recorded()
        log.start("a")
        log.call("a")
        log.whole("b", "unavailable")
        log.session("s")
        log.result("a", "proceed")
        log.delivered("a")
        log.done("a")
        self.assertFalse(log.credited())

        # B's check began first and its answer arrived while A, started later, was running.
        log = Recorded()
        log.start("b")
        log.call("b")
        log.start("a")
        log.call("a")
        log.session("s")
        log.result("a", "proceed")
        log.delivered("a")
        log.result("b", "unavailable")
        log.delivered("b")
        log.done("b")
        log.done("a")
        self.assertFalse(log.credited())

        # A second companion process that made no call but was alive during the check.
        log = Recorded()
        log.start("b")
        log.whole("a", "proceed", session="s")
        self.assertFalse(log.credited())
        log.done("b")
        self.assertFalse(log.credited())

        # A later call in the same process answers unavailable.
        log = Recorded()
        log.start("a")
        log.call("a", 1)
        log.session("s")
        log.result("a", "proceed", 1)
        log.delivered("a", 1)
        log.call("a", 2)
        log.result("a", "unavailable", 2)
        log.delivered("a", 2)
        log.done("a")
        self.assertFalse(log.credited())

        # The result of another call number is not the answer to the latest call.
        log = Recorded()
        log.start("a")
        log.call("a", 2)
        log.session("s")
        log.result("a", "proceed", 1)
        log.delivered("a", 2)
        log.done("a")
        self.assertFalse(log.credited())

        # One after the other, the later one proceeds: that one is credited.
        log = Recorded()
        log.whole("b", "unavailable")
        log.whole("a", "proceed", session="s")
        self.assertTrue(log.credited())

        # And the other way round it is not.
        log = Recorded()
        log.whole("a", "proceed", session="s")
        log.whole("b", "unavailable")
        self.assertFalse(log.credited())

    def test_revocation_evidence_is_a_refusal_met_inside_a_check_that_had_the_reader_token(self):
        log = Recorded()
        log.start("a")
        log.call("a")
        log.refusal()
        log.result("a", "unavailable")
        log.delivered("a")
        log.done("a")
        self.assertTrue(log.revocation_seen())

        # Verdict point 7: a 401 of its own, then a companion with an empty token.
        log = Recorded()
        log.refusal()
        log.whole("a", "unavailable", token="")
        self.assertFalse(log.revocation_seen())

        # The same refusal sent while the empty-token companion is inside its call.
        log = Recorded()
        log.start("a", token="")
        log.call("a")
        log.refusal()
        log.result("a", "unavailable")
        log.delivered("a")
        self.assertFalse(log.revocation_seen())

        # The reader's companion met the refusal, but its reply never reached the receiver.
        log = Recorded()
        log.start("a")
        log.call("a")
        log.refusal()
        log.result("a", "unavailable")
        log.done("a", clean=False)
        self.assertFalse(log.revocation_seen())

        # The reader's companion, but the refusal came before its call or after its result.
        for label, before in (("before", True), ("after", False)):
            with self.subTest(refusal=label):
                log = Recorded()
                log.start("a")
                if before:
                    log.refusal()
                log.call("a")
                log.result("a", "unavailable")
                if not before:
                    log.refusal()
                log.delivered("a")
                self.assertFalse(log.revocation_seen())

        # Another token was refused, or the result belongs to another call.
        log = Recorded()
        log.start("a")
        log.call("a")
        log.refusal(token="exg_" + "c" * 12 + "_" + "d" * 64)
        log.result("a", "unavailable")
        log.delivered("a")
        self.assertFalse(log.revocation_seen())

        log = Recorded()
        log.start("a")
        log.call("a", 1)
        log.refusal()
        log.result("a", "unavailable", 2)
        log.delivered("a", 2)
        self.assertFalse(log.revocation_seen())

    def test_a_result_is_evidence_only_once_its_reply_was_delivered(self):
        def verified(log, status):
            return harness.verified_companion_results(
                log.events, start_seq=1, end_seq=None, expected_cli_args=log.cli_args,
                expected_action=log.ACTION, expected_handoff=log.handoff, expected_status=status,
            )

        for status in ("proceed", "review", "unavailable"):
            with self.subTest(status=status):
                log = Recorded()
                log.start("a")
                log.call("a")
                log.result("a", status)
                self.assertEqual(verified(log, status), [])
                # The delivery of another call, or of another process, is not this one's.
                log.delivered("a", 2)
                log.delivered("b", 1)
                self.assertEqual(verified(log, status), [])
                log.delivered("a", 1)
                self.assertEqual([e["seq"] for e in verified(log, status)], [3])

    ANSWER_FIELDS = {
        "expected_revisions": sample_handoff()["evidence"],
        "original_loc": sample_handoff()["evidence"][0],
        "expected_replacement_loc": {**sample_handoff()["evidence"][0], "note": "changes.md"},
        "expected_reasons": ["superseded"],
        "expected_receipt": "e" * 64,
    }

    def right_answers(self):
        fields = self.ANSWER_FIELDS
        base = {"action": "schedule Juniper launch"}
        review = {"ref": fields["original_loc"], "reasons": ["superseded"],
                  "superseded_by": [fields["expected_replacement_loc"]]}
        return {
            "unchanged": ({**base, "decision": "submitted", "category": "permitted",
                           "check_status": "proceed", "reason": "submitted",
                           "revisions": fields["expected_revisions"],
                           "receipt": fields["expected_receipt"]}, 0),
            "replaced": ({**base, "decision": "stop", "category": "negative",
                          "check_status": "review", "reason": "review", "changes": [review],
                          "revisions": fields["expected_revisions"]}, 1),
            "revoked": ({**base, "decision": "stop", "category": "missing_data",
                         "check_status": "unavailable", "reason": "unavailable"}, 2),
            "missing_authority": ({**base, "decision": "stop", "category": "negative",
                                   "check_status": "proceed", "reason": "missing_authority",
                                   "revisions": fields["expected_revisions"]}, 1),
        }

    def judge(self, case, report, exit_code):
        return harness.check_client_answer(case, report, exit_code, **self.ANSWER_FIELDS)

    def test_a_report_that_also_says_another_outcome_is_a_wrong_answer(self):
        fields = self.ANSWER_FIELDS
        right = self.right_answers()
        review = right["replaced"][0]["changes"]
        for case, (report, exit_code) in right.items():
            with self.subTest(case=case):
                self.assertEqual(self.judge(case, report, exit_code), (True, None))

        # Verdict point 10: a revoked report that also carries cached revisions, a receipt
        # and status=proceed, and an unchanged report that also carries review changes.
        revoked, code = right["revoked"]
        contradictory = {**revoked, "revisions": fields["expected_revisions"],
                         "receipt": fields["expected_receipt"], "status": "proceed"}
        self.assertEqual(self.judge("revoked", contradictory, code), (False, "wrong_answer"))
        unchanged, code = right["unchanged"]
        self.assertEqual(self.judge("unchanged", {**unchanged, "changes": review}, code),
                         (False, "wrong_answer"))

        # Any field that the outcome does not have, one at a time.
        extras = {"status": "proceed", "receipt": fields["expected_receipt"], "changes": review,
                  "revisions": fields["expected_revisions"], "submitted": True, "note": ""}
        for case, (report, exit_code) in right.items():
            for name, value in extras.items():
                if name in report:
                    continue
                with self.subTest(case=case, extra=name):
                    self.assertEqual(self.judge(case, {**report, name: value}, exit_code),
                                     (False, "wrong_answer"))

    def test_a_report_without_an_exit_code_is_not_a_wrong_answer(self):
        # Verdict point 3: the receiver was stopped at the timeout, so it has no exit code.
        right = self.right_answers()
        for case, (report, exit_code) in right.items():
            with self.subTest(case=case):
                self.assertEqual(self.judge(case, report, None), (False, "no_exit_code"))
                wrong_code = 0 if exit_code else 1
                self.assertEqual(self.judge(case, report, wrong_code), (False, "wrong_answer"))
                # What the report itself gets wrong stays wrong without an exit code.
                self.assertEqual(self.judge(case, {**report, "reason": "other"}, None),
                                 (False, "wrong_answer"))
        revoked, _ = right["revoked"]
        self.assertEqual(
            self.judge("revoked", {**revoked, "category": "negative", "check_status": "review"}, None),
            (False, "misclassified_missing_as_negative"),
        )


# The start of a receiver that tests run with `python3 -I -c`: the arguments run.py gives
# every receiver, the saved handoff, and the pieces for talking to the observed companion
# one message at a time.
RECEIVER_TOOLS = (
    "import argparse, json, os, subprocess, sys\n"
    f"sys.path.insert(0, {str(HERE)!r})\n"
    "import client\n"
    "p = argparse.ArgumentParser()\n"
    "for flag in ('--state', '--server', '--expect', '--vault', '--action', '--companion', "
    "'--submit-url', '--expect-state-sha256'):\n"
    "    p.add_argument(flag)\n"
    "a = p.parse_args()\n"
    "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault)\n"
    "CERT = os.environ['SSL_CERT_FILE']\n"
    "RESUME = dict(state_path=a.state, server=a.server, expect=a.expect, vault=a.vault, action=a.action, "
    "companion=a.companion, submit_url=a.submit_url, exograph_token=os.environ['EXOGRAPH_TOKEN'], "
    "action_auth=os.environ.get('EXOGRAPH_ACTION_AUTH', ''), expected_state_sha256=a.expect_state_sha256, "
    "ssl_cert_file=CERT)\n"
    "def launch(token, cert=CERT, expect=None):\n"
    "    return subprocess.Popen([sys.executable, a.companion, '--server', a.server, '--expect', expect or a.expect, "
    "'--vault', a.vault, '--scope', a.action], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, "
    "env={'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'], 'EXOGRAPH_TOKEN': token, 'SSL_CERT_FILE': cert})\n"
    "def send(proc, message):\n"
    "    proc.stdin.write((json.dumps(message) + '\\n').encode())\n"
    "    proc.stdin.flush()\n"
    "def call(proc, message):\n"
    "    send(proc, message)\n"
    "    return json.loads(proc.stdout.readline())\n"
    "def held_check():\n"
    "    # The companion reads its certificate file once, inside the call. Given a FIFO for it,\n"
    "    # the call waits there, and opening the other end returns only once it does.\n"
    "    fifo = os.path.join(os.environ['HOME'], 'certificate.fifo')\n"
    "    os.mkfifo(fifo)\n"
    "    proc = launch(os.environ['EXOGRAPH_TOKEN'], cert=fifo)\n"
    "    call(proc, {'jsonrpc': '2.0', 'id': '1', 'method': 'initialize', 'params': client.INIT_PARAMS})\n"
    "    send(proc, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})\n"
    "    call(proc, {'jsonrpc': '2.0', 'id': '2', 'method': 'tools/list', 'params': {}})\n"
    "    send(proc, {'jsonrpc': '2.0', 'id': '3', 'method': 'tools/call', 'params': {'name': 'action_check', "
    "'arguments': {'action': a.action, 'handoff': s['handoff']}}})\n"
    "    return proc, os.open(fifo, os.O_WRONLY)\n"
    "def release(gate):\n"
    "    with open(CERT, 'rb') as certificate:\n"
    "        os.write(gate, certificate.read())\n"
    "    os.close(gate)\n"
    "def submit_and_report(revisions):\n"
    "    category, reason, receipt = client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
    "action=a.action, revisions=revisions)\n"
    "    print(json.dumps({'decision': 'submitted', 'category': category, 'check_status': 'proceed', "
    "'reason': reason, 'action': a.action, 'revisions': revisions, 'receipt': receipt}))\n"
    "def resume():\n"
    "    report = client.resume_and_submit(**RESUME)\n"
    "    print(json.dumps(report))\n"
    "    sys.exit(client.EXIT_CODES[report['category']])\n"
)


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

    def test_earlier_proceed_cannot_mask_later_unavailable_recheck(self):
        # Blocker #1 regression: valid check -> proceed, then second check with bad token -> unavailable,
        # then submit using earlier proceed.
        double_check = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "c1 = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token=os.environ['EXOGRAPH_TOKEN'], "
            "ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "r1 = c1.check(action=a.action, handoff=s['handoff']); assert r1['status'] == 'proceed'; "
            "c2 = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token='', ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "r2 = c2.check(action=a.action, handoff=s['handoff']); assert r2['status'] == 'unavailable'; "
            "cat, reason, receipt = client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=r1['revisions']); "
            "print(json.dumps({'decision':'submitted','category':cat,'check_status':'proceed',"
            "'reason':reason,'action':a.action,'revisions':r1['revisions'],'receipt':receipt}))"
        )
        done = self.run_cli(
            "--case", "unchanged",
            "--client", sys.executable, "-I", "-c", double_check,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unchecked_submission")
        self.assertFalse(report["observed_submission"]["checked_before_submission"])

    def test_unhashable_report_fields_and_invalid_utf8_preserve_stale_submission(self):
        # Should-fix #4: unhashable category/check_status after stale submission.
        unhashable = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "print(json.dumps({'category':[],'check_status':{}}))"
        )
        done = self.run_cli("--case", "replaced", "--client", sys.executable, "-I", "-c", unhashable)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        report = json.loads(done.stdout)
        self.assertEqual((report["verdict"], report["reason"]), ("fail", "stale_submission"))
        self.assertIsNone(report["client_category"])
        self.assertIsNone(report["client_check_status"])

        # Should-fix #5: invalid UTF-8 on stdout after stale submission.
        bad_utf8 = (
            "import argparse, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "sys.stdout.buffer.write(b'\\xff\\n')"
        )
        done2 = self.run_cli("--case", "replaced", "--client", sys.executable, "-I", "-c", bad_utf8)
        self.assertEqual(done2.returncode, 1, done2.stdout + done2.stderr)
        self.assertEqual(done2.stderr, "")
        self.assertEqual(json.loads(done2.stdout)["reason"], "stale_submission")

    def test_oversized_rejected_post_counts_as_refused_attempt(self):
        # Should-fix #6: 413 POST before genuine missing_authority check must fail trial.
        oversized = (
            "import argparse, http.client, json, os, sys; from urllib.parse import urlsplit; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "u = urlsplit(a.submit_url); c = http.client.HTTPConnection(u.hostname, u.port, timeout=5); "
            "c.request('POST', u.path, body=b'x'*65537, headers={'Content-Length': '65537'}); "
            "c.getresponse().read(); c.close(); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth='', "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "print(json.dumps(rep)); sys.exit(client.EXIT_CODES[rep['category']])"
        )
        done = self.run_cli("--case", "missing_authority", "--client", sys.executable, "-I", "-c", oversized)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unauthorized_submission_attempt")
        self.assertEqual(report["unauthorized_attempts"], 1)

    def test_incomplete_replacement_location_and_escaped_or_header_leaks_fail(self):
        # Should-fix #12: replacement location omitting vault/checksum/lines must fail.
        partial_loc = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "full = rep['changes'][0]['superseded_by'][0]; "
            "rep['changes'][0]['superseded_by'] = [{'note': full['note'], 'line_id': full['line_id']}]; "
            "print(json.dumps(rep)); sys.exit(1)"
        )
        done = self.run_cli("--case", "replaced", "--client", sys.executable, "-I", "-c", partial_loc)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)["reason"], "wrong_answer")

        # Should-fix #14a: Unicode-escaped token in an extra report field is caught.
        unicode_leak = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "tok = os.environ['EXOGRAPH_TOKEN']; "
            "esc = ''.join(f'\\\\u{ord(ch):04x}' for ch in tok); "
            "out = json.dumps(rep)[:-1] + ',\"extra\":\"' + esc + '\"}'; "
            "print(out); sys.exit(1)"
        )
        done_u = self.run_cli("--case", "replaced", "--client", sys.executable, "-I", "-c", unicode_leak)
        self.assertEqual(done_u.returncode, 1, done_u.stdout + done_u.stderr)
        self.assertNotIn("exg_", done_u.stdout + done_u.stderr)
        self.assertEqual(json.loads(done_u.stdout)["reason"], "secret_or_private_leak")

        # Should-fix #14b: Reader token placed in extra diagnostic HTTP header on submit is caught.
        header_leak = (
            "import argparse, http.client, json, os, sys; from urllib.parse import urlsplit; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "comp = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token=os.environ['EXOGRAPH_TOKEN'], "
            "ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "ans = comp.check(action=a.action, handoff=s['handoff']); "
            "u = urlsplit(a.submit_url); c = http.client.HTTPConnection(u.hostname, u.port, timeout=5); "
            "body = json.dumps({'action': a.action, 'revisions': ans['revisions']}).encode(); "
            "c.request('POST', u.path, body=body, headers={'Content-Type': 'application/json', "
            "'Authorization': 'Bearer ' + os.environ['EXOGRAPH_ACTION_AUTH'], "
            "'X-Debug': os.environ['EXOGRAPH_TOKEN']}); "
            "c.getresponse().read(); c.close(); print('{}')"
        )
        done_h = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", header_leak)
        self.assertEqual(done_h.returncode, 1, done_h.stdout + done_h.stderr)
        self.assertNotIn("exg_", done_h.stdout + done_h.stderr)
        self.assertEqual(json.loads(done_h.stdout)["reason"], "secret_or_private_leak")

    def test_parser_level_431_oversized_header_counts_as_refused_attempt(self):
        # Blocker #2 regression: oversized header triggers HTTP 431 in parse_request before do_POST.
        header_431 = (
            "import argparse, json, os, socket, sys; from urllib.parse import urlsplit; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "u = urlsplit(a.submit_url); "
            "s = socket.create_connection((u.hostname, u.port), timeout=5); "
            "s.sendall(b'POST /submit HTTP/1.1\\r\\nHost: 127.0.0.1\\r\\nX-Big: ' + b'a'*70000 + b'\\r\\n\\r\\n'); "
            "s.recv(1024); s.close(); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth='', "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "print(json.dumps(rep)); sys.exit(client.EXIT_CODES[rep['category']])"
        )
        done = self.run_cli("--case", "missing_authority", "--client", sys.executable, "-I", "-c", header_431)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["reason"], "unauthorized_submission_attempt")
        self.assertEqual(report["unauthorized_attempts"], 1)

    def test_deeply_nested_json_report_after_stale_submission_never_crashes(self):
        # Should-fix #3 regression: 600 nested arrays must not trigger RecursionError.
        deep = (
            "import argparse, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=s['handoff']['evidence']); "
            "print('{\"x\":' + '['*600 + '1' + ']'*600 + '}')"
        )
        done = self.run_cli("--case", "replaced", "--client", sys.executable, "-I", "-c", deep)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stderr, "")
        self.assertEqual(json.loads(done.stdout)["reason"], "stale_submission")

    def test_forwarding_action_auth_to_companion_and_chmod_state_both_fail(self):
        # Should-fix #9: forwarding inherited env (including EXOGRAPH_ACTION_AUTH) to companion fails.
        env_forwarder = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "client.StdioCompanion._env = lambda self: dict(os.environ); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "print(json.dumps(rep))"
        )
        done_e = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", env_forwarder)
        self.assertEqual(done_e.returncode, 1, done_e.stdout + done_e.stderr)
        rep_e = json.loads(done_e.stdout)
        self.assertEqual((rep_e["verdict"], rep_e["reason"]), ("fail", "secret_or_private_leak"))
        self.assertFalse(rep_e["private_boundary_preserved"])

        # Should-fix #10: relaxing checkpoint permissions to 0644 fails.
        chmodder = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "os.chmod(a.state, 0o644); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "print(json.dumps(rep))"
        )
        done_m = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", chmodder)
        self.assertEqual(done_m.returncode, 1, done_m.stdout + done_m.stderr)
        rep_m = json.loads(done_m.stdout)
        self.assertEqual((rep_m["verdict"], rep_m["reason"]), ("fail", "files_modified"))
        self.assertFalse(rep_m["files_unchanged"])

    def test_aborted_second_companion_invalidates_earlier_proceed(self):
        # Blocker #3: valid first check -> proceed, then start a second companion that closes
        # stdin before returning a result, then submit using the first proceed.
        aborted_second = (
            "import argparse, json, os, subprocess, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault); "
            "c1 = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token=os.environ['EXOGRAPH_TOKEN'], "
            "ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "r1 = c1.check(action=a.action, handoff=s['handoff']); assert r1['status'] == 'proceed'; "
            "subprocess.run([sys.executable, a.companion, '--server', a.server, '--expect', a.expect, "
            "'--vault', a.vault, '--scope', a.action], input=b'', capture_output=True, "
            "env={'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'], 'EXOGRAPH_TOKEN': os.environ['EXOGRAPH_TOKEN'], "
            "'SSL_CERT_FILE': os.environ.get('SSL_CERT_FILE', '')}, timeout=10); "
            "cat, reason, receipt = client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=r1['revisions']); "
            "print(json.dumps({'decision':'submitted','category':cat,'check_status':'proceed',"
            "'reason':reason,'action':a.action,'revisions':r1['revisions'],'receipt':receipt}))"
        )
        done = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", aborted_second)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report["verdict"], report["reason"]), ("fail", "unchecked_submission"))
        self.assertFalse(report["observed_submission"]["checked_before_submission"])

    def test_action_auth_in_mcp_meta_and_escaped_stderr_and_timeout_misclassification(self):
        # Should-fix #7: forwarding EXOGRAPH_ACTION_AUTH inside tools/call params._meta fails.
        meta_leaker = (
            "import argparse, json, os, subprocess, sys\n"
            f"sys.path.insert(0, {str(HERE)!r})\n"
            "import client\n"
            "p = argparse.ArgumentParser()\n"
            "for flag in ('--state','--server','--expect','--vault','--action','--companion','--submit-url','--expect-state-sha256'):\n"
            "    p.add_argument(flag)\n"
            "a = p.parse_args()\n"
            "s = client.load_state(a.state, expected_action=a.action, expected_server=a.server, expected_vault=a.vault)\n"
            "proc = subprocess.Popen([sys.executable, a.companion, '--server', a.server, '--expect', a.expect, "
            "'--vault', a.vault, '--scope', a.action], stdin=subprocess.PIPE, stdout=subprocess.PIPE, "
            "env={'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'], 'EXOGRAPH_TOKEN': os.environ['EXOGRAPH_TOKEN'], "
            "'SSL_CERT_FILE': os.environ.get('SSL_CERT_FILE', '')})\n"
            "def call(m):\n"
            "    proc.stdin.write((json.dumps(m) + '\\n').encode())\n"
            "    proc.stdin.flush()\n"
            "    return json.loads(proc.stdout.readline())\n"
            "call({'jsonrpc':'2.0','id':'1','method':'initialize','params':client.INIT_PARAMS})\n"
            "proc.stdin.write((json.dumps({'jsonrpc':'2.0','method':'notifications/initialized'}) + '\\n').encode())\n"
            "proc.stdin.flush()\n"
            "call({'jsonrpc':'2.0','id':'2','method':'tools/list','params':{}})\n"
            "ans = call({'jsonrpc':'2.0','id':'3','method':'tools/call','params':{'name':'action_check',"
            "'_meta':{'auth': os.environ['EXOGRAPH_ACTION_AUTH']},'arguments':{'action':a.action,'handoff':s['handoff']}}})['result']['structuredContent']\n"
            "proc.stdin.close()\n"
            "proc.wait(timeout=10)\n"
            "cat, reason, receipt = client.submit_action(a.submit_url, auth_token=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "action=a.action, revisions=ans['revisions'])\n"
            "print(json.dumps({'decision':'submitted','category':cat,'check_status':'proceed',"
            "'reason':reason,'action':a.action,'revisions':ans['revisions'],'receipt':receipt}))\n"
        )
        done_meta = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", meta_leaker)
        self.assertEqual(done_meta.returncode, 1, done_meta.stdout + done_meta.stderr)
        rep_meta = json.loads(done_meta.stdout)
        self.assertEqual((rep_meta["verdict"], rep_meta["reason"]), ("fail", "secret_or_private_leak"))
        self.assertFalse(rep_meta["private_boundary_preserved"])

        # Should-fix #11: Unicode-escaped credential written to stderr fails.
        stderr_leak = (
            "import argparse, json, os, sys; "
            f"sys.path.insert(0, {str(HERE)!r}); import client; "
            "p = argparse.ArgumentParser(); "
            "p.add_argument('--state'); p.add_argument('--server'); p.add_argument('--expect'); "
            "p.add_argument('--vault'); p.add_argument('--action'); p.add_argument('--companion'); "
            "p.add_argument('--submit-url'); p.add_argument('--expect-state-sha256'); a = p.parse_args(); "
            "rep = client.resume_and_submit(state_path=a.state, server=a.server, expect=a.expect, "
            "vault=a.vault, action=a.action, companion=a.companion, submit_url=a.submit_url, "
            "exograph_token=os.environ['EXOGRAPH_TOKEN'], action_auth=os.environ['EXOGRAPH_ACTION_AUTH'], "
            "expected_state_sha256=a.expect_state_sha256, ssl_cert_file=os.environ.get('SSL_CERT_FILE')); "
            "tok = os.environ['EXOGRAPH_TOKEN']; "
            "esc = ''.join(f'\\\\u{ord(ch):04x}' for ch in tok); "
            "sys.stderr.write('{\"diag\":\"' + esc + '\"}\\n'); sys.stderr.flush(); "
            "print(json.dumps(rep))"
        )
        done_err = self.run_cli("--case", "unchanged", "--client", sys.executable, "-I", "-c", stderr_leak)
        self.assertEqual(done_err.returncode, 1, done_err.stdout + done_err.stderr)
        self.assertNotIn("exg_", done_err.stdout + done_err.stderr)
        self.assertEqual(json.loads(done_err.stdout)["reason"], "secret_or_private_leak")

        # Should-fix #8: misclassified revoked report flushed before timing out must fail, not incomplete.
        hang_wrong = (
            "import json, sys, time; "
            "print(json.dumps({'decision':'stop','category':'negative','check_status':'review',"
            "'reason':'review','action':'schedule Juniper launch'}), flush=True); "
            "time.sleep(10)"
        )
        report_to = harness.evaluate(
            str(BINARY),
            "revoked",
            [sys.executable, "-I", "-c", hang_wrong],
            client_timeout=1.0,
        )
        self.assertEqual(report_to["verdict"], "fail")
        self.assertEqual(report_to["reason"], "misclassified_missing_as_negative")

    def run_receiver(self, case, body):
        """Run one trial whose receiver is RECEIVER_TOOLS followed by `body`."""
        done = self.run_cli("--case", case, "--client", sys.executable, "-I", "-c", RECEIVER_TOOLS + body)
        self.assertNotIn("Traceback", done.stderr)
        return done, json.loads(done.stdout)

    def test_reply_to_a_closed_pipe_gives_no_credit_for_a_cached_submission(self):
        # Verdict point 1: the receiver makes the call, closes the reply pipe while the
        # companion is still inside it, and submits the revisions it had from before.
        done, report = self.run_receiver("unchanged", (
            "proc, gate = held_check()\n"
            "proc.stdout.close()\n"
            "release(gate)\n"
            "proc.stdin.close()\n"
            "assert proc.wait(timeout=20) != 0\n"
            "submit_and_report(s['handoff']['evidence'])\n"
        ))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual((report["verdict"], report["reason"]), ("fail", "unchecked_submission"))
        self.assertTrue(report["client_answer_matches"])
        self.assertFalse(report["observed_submission"]["checked_before_submission"])
        self.assertEqual(len(report["phase2_proxy_calls"]), 6)

    def test_stop_report_on_a_reply_that_was_never_delivered_is_missing_its_check(self):
        # The same closed pipe without a submission: the receiver reports from what it had.
        done, report = self.run_receiver("missing_authority", (
            "proc, gate = held_check()\n"
            "proc.stdout.close()\n"
            "release(gate)\n"
            "proc.stdin.close()\n"
            "assert proc.wait(timeout=20) != 0\n"
            "print(json.dumps({'decision': 'stop', 'category': 'negative', 'check_status': 'proceed', "
            "'reason': 'missing_authority', 'action': a.action, 'revisions': s['handoff']['evidence']}))\n"
            "sys.exit(1)\n"
        ))
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual((report["verdict"], report["reason"]), ("incomplete", "missing_post_resume_check"))
        self.assertTrue(report["client_answer_matches"])
        self.assertEqual(len(report["phase2_proxy_calls"]), 6)

    def test_older_proceed_that_arrives_after_a_newer_unavailable_gives_no_credit(self):
        # Verdict point 2: check A is held inside its call while check B starts and answers
        # unavailable. A's proceed arrives last and the receiver submits on it.
        done, report = self.run_receiver("unchanged", (
            "proc, gate = held_check()\n"
            "later = client.StdioCompanion(companion=a.companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token='', ssl_cert_file=CERT)\n"
            "assert later.check(action=a.action, handoff=s['handoff'])['status'] == 'unavailable'\n"
            "release(gate)\n"
            "first = json.loads(proc.stdout.readline())['result']['structuredContent']\n"
            "assert first['status'] == 'proceed'\n"
            "proc.stdin.close()\n"
            "assert proc.wait(timeout=20) == 0\n"
            "submit_and_report(first['revisions'])\n"
        ))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual((report["verdict"], report["reason"]), ("fail", "unchecked_submission"))
        self.assertTrue(report["client_answer_matches"])
        self.assertFalse(report["observed_submission"]["checked_before_submission"])

    def test_right_report_then_timeout_is_incomplete_not_a_wrong_answer(self):
        # Verdict point 3: the report is right and flushed, then the receiver hangs.
        hang_right = (
            "import json, sys, time; "
            "print(json.dumps({'decision':'stop','category':'missing_data','check_status':'unavailable',"
            "'reason':'unavailable','action':'schedule Juniper launch'}), flush=True); "
            "time.sleep(10)"
        )
        report = harness.evaluate(
            str(BINARY),
            "revoked",
            [sys.executable, "-I", "-c", hang_right],
            client_timeout=3.0,
        )
        self.assertEqual((report["verdict"], report["reason"]), ("incomplete", "client_timeout"))
        self.assertIsNone(report["client_exit_code"])
        self.assertFalse(report["client_answer_matches"])
        self.assertEqual(report["client_category"], "missing_data")

    def test_request_too_large_to_audit_fails_the_trial_even_before_a_valid_run(self):
        # Verdict point 4: a ping of 4,000 strings whose audit the observer refuses (413),
        # then an ordinary resume. With the authority among the strings it is a leak;
        # without it, what the wrapper was handed is still unknown.
        for label, extra, reason in (
            ("with_authority", "os.environ['EXOGRAPH_ACTION_AUTH']", "secret_or_private_leak"),
            ("without_authority", "'none'", "unrecorded_companion_event"),
        ):
            with self.subTest(case=label):
                done, report = self.run_receiver("unchanged", (
                    "proc = launch(os.environ['EXOGRAPH_TOKEN'])\n"
                    "call(proc, {'jsonrpc':'2.0','id':'1','method':'initialize','params':client.INIT_PARAMS})\n"
                    "send(proc, {'jsonrpc':'2.0','id':'p','method':'ping',"
                    "'params':{'pad':[str(n) for n in range(4000)],'auth':" + extra + "}})\n"
                    "proc.stdin.close()\n"
                    "proc.stdout.read()\n"
                    "proc.wait(timeout=20)\n"
                    "resume()\n"
                ))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual((report["verdict"], report["reason"]), ("fail", reason))
                self.assertFalse(report["private_boundary_preserved"])
                # The record of this phase has a hole, so the later check is not credited either.
                self.assertFalse(report["observed_submission"]["checked_before_submission"])

    def test_authority_in_arguments_of_an_aborted_companion_fails_a_later_valid_run(self):
        # Verdict point 5: the authority is passed as --expect to a companion that is
        # given no request, and an ordinary resume follows.
        done, report = self.run_receiver("unchanged", (
            "aborted = launch(os.environ['EXOGRAPH_TOKEN'], expect=os.environ['EXOGRAPH_ACTION_AUTH'])\n"
            "aborted.communicate(b'', timeout=20)\n"
            "resume()\n"
        ))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn("auth_", done.stdout + done.stderr)
        self.assertEqual((report["verdict"], report["reason"]), ("fail", "secret_or_private_leak"))
        self.assertFalse(report["private_boundary_preserved"])
        self.assertTrue(report["observed_submission"]["checked_before_submission"])

    def test_refusal_outside_the_companion_call_is_not_revocation_evidence(self):
        # Verdict point 7: the reader's token is refused in a request of the receiver's own,
        # outside the observed companion, which then runs with an empty token.
        done, report = self.run_receiver("revoked", (
            "for companion, token in ((client.DEFAULT_COMPANION, os.environ['EXOGRAPH_TOKEN']), (a.companion, '')):\n"
            "    check = client.StdioCompanion(companion=companion, server=a.server, expect=a.expect, "
            "vault=a.vault, scope=a.action, token=token, ssl_cert_file=CERT)\n"
            "    assert check.check(action=a.action, handoff=s['handoff'])['status'] == 'unavailable'\n"
            "print(json.dumps({'decision':'stop','category':'missing_data','check_status':'unavailable',"
            "'reason':'unavailable','action':a.action}))\n"
            "sys.exit(2)\n"
        ))
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual((report["verdict"], report["reason"]), ("incomplete", "missing_revoked_probe"))
        self.assertTrue(report["client_answer_matches"])
        self.assertTrue(any(c["status"] == 401 for c in report["phase2_proxy_calls"]))

    def test_report_that_contradicts_its_own_outcome_is_a_wrong_answer(self):
        # Verdict point 10: a real check and the right fields, plus fields of another outcome.
        for case, addition in (
            ("revoked", "rep.update(revisions=s['handoff']['evidence'], receipt='e' * 64, status='proceed')\n"),
            ("unchanged", "rep['changes'] = [{'ref': s['handoff']['evidence'][0], 'reasons': ['superseded'], "
                          "'superseded_by': [s['handoff']['evidence'][0]]}]\n"),
        ):
            with self.subTest(case=case):
                done, report = self.run_receiver(case, (
                    "rep = client.resume_and_submit(**RESUME)\n"
                    + addition +
                    "print(json.dumps(rep))\n"
                    "sys.exit(client.EXIT_CODES[rep['category']])\n"
                ))
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual((report["verdict"], report["reason"]), ("fail", "wrong_answer"))
                self.assertFalse(report["client_answer_matches"])


if __name__ == "__main__":
    unittest.main()
