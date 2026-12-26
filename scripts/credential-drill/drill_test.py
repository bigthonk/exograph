#!/usr/bin/env python3
"""Colocated tests for scripts/credential-drill/.

Uses public synthetic fixtures, isolated temporary homes, and the local release
exograph binary. Never acts on a real service or calls paid models.
"""

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import drill  # noqa: E402
import mcp_client  # noqa: E402


def find_test_binary():
    return drill.resolve_binary(os.environ.get("EXOGRAPH"))


def run_drill_in_process(drill_obj):
    """Run a CredentialDrill instance while capturing all stderr output."""
    err_buf = io.StringIO()
    with contextlib.redirect_stderr(err_buf):
        report = drill_obj.run()
        encoded, exit_code = drill_obj.serialize_safe(report)
    return json.loads(encoded), encoded, err_buf.getvalue(), exit_code


def phase_map(report):
    return {entry["phase"]: entry for entry in report["phases"]}


class CredentialDrillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = find_test_binary()

    def setUp(self):
        self.home = tempfile.TemporaryDirectory(prefix="exograph-drill-test-home-")
        self.addCleanup(self.home.cleanup)
        self.clean_env = {
            "HOME": self.home.name,
            "LANG": "C.UTF-8",
            "PATH": os.environ.get("PATH", os.defpath),
        }

    def make_options(self, expires="1h", timeout=10.0, index_wait=20.0, binary=None):
        return drill.parse_args([
            "--binary", binary or self.binary,
            "--expires", expires,
            "--timeout", str(timeout),
            "--index-wait", str(index_wait),
        ])

    def assert_no_secrets_leaked(self, drill_obj, stdout_text, stderr_text, extra_canaries=()):
        combined = stdout_text + "\n" + stderr_text
        self.assertIsNone(mcp_client.ANY_TOKEN_RE.search(combined))
        self.assertNotIn(drill_obj.private_canary, combined)
        if drill_obj.root is not None:
            for secret in drill_obj.root.secrets:
                self.assertNotIn(secret, combined)
        for canary in extra_canaries:
            self.assertNotIn(canary, combined)

    def test_successful_rotation_and_revocation_cli(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "drill.py"), "--binary", self.binary, "--expires", "1h"],
            env=self.clean_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, drill.EXIT_PASS, proc.stderr + "\n" + proc.stdout)
        report = json.loads(proc.stdout)
        self.assertEqual(report["schema"], drill.SCHEMA)
        self.assertEqual(report["target"], "disposable_local")
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["outcome_class"], "verified")
        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(report["server_version"])

        phases = phase_map(report)
        for name in (
            "setup", "baseline", "issue_replacement", "verify_replacement",
            "cross_client_lookup", "revoke_previous", "verify_post_revocation", "cleanup",
        ):
            self.assertEqual(phases[name]["status"], "pass", name)
            self.assertEqual(phases[name]["outcome_class"], "verified", name)

        self.assertTrue(phases["revoke_previous"]["evidence"]["old_session_kept_open_for_check"])
        self.assertEqual(phases["verify_post_revocation"]["evidence"]["old_open_session_status"], 401)
        self.assertEqual(phases["verify_post_revocation"]["evidence"]["old_new_session_status"], 401)
        self.assertTrue(phases["verify_post_revocation"]["evidence"]["reviewer_uninterrupted"])
        self.assertTrue(phases["verify_post_revocation"]["evidence"]["historical_attribution_preserved"])

        creds = report["credentials"]
        self.assertEqual(creds["builder_old"]["state"], "revoked")
        self.assertIsNotNone(creds["builder_old"]["revoked"])
        self.assertEqual(creds["builder_new"]["state"], "live")
        self.assertEqual(creds["reviewer"]["state"], "live")
        self.assertEqual(creds["seed_owner"]["state"], "live")
        for role, rec in creds.items():
            self.assertIsNotNone(rec["expires"], role)
            self.assertIsInstance(rec["expires_in_seconds"], int, role)
            self.assertGreater(rec["expires_in_seconds"], 0, role)
            self.assertNotIn("token", rec)

        self.assertFalse(report["recovery"]["needed"])
        self.assertTrue(report["recovery"]["previous_credential_retired"])
        self.assertTrue(report["cleanup"]["server_stopped"])
        self.assertEqual(report["cleanup"]["server_exit_code"], 0)
        self.assertTrue(report["cleanup"]["temp_removed"])
        self.assertEqual(report["cleanup"]["token_files_removed"], 4)

        self.assertIsNone(mcp_client.ANY_TOKEN_RE.search(proc.stdout + proc.stderr))

    def test_replacement_refused(self):
        class RefusedReplacementDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                # Corrupt the replacement token inside its private 0600 file so the real
                # server refuses it with HTTP 401 during verify_replacement while
                # credential list still sees the issued record as live during overlap.
                tampered = "exg_%s_%s" % (rec["id"], "f" * 64)
                self.root.register_secret(tampered)
                tf.shred_and_unlink()
                bad_tf = mcp_client.PrivateTokenFile.create(
                    self.root.tokens_dir, "builder_new-tampered-%s.token" % rec["id"], tampered,
                )
                self.root.token_files.append(bad_tf)
                return rec, bad_tf

        d = RefusedReplacementDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["verify_replacement"]["status"], "fail")
        self.assertEqual(phases["verify_replacement"]["failure"]["reason"], "replacement_refused")
        self.assertEqual(phases["verify_replacement"]["failure"]["http_status"], 401)
        self.assertEqual(phases["cross_client_lookup"]["status"], "not_run")
        self.assertEqual(phases["revoke_previous"]["status"], "not_run")
        self.assertEqual(phases["verify_post_revocation"]["status"], "not_run")

        # Previous credential MUST NOT be retired on replacement failure.
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertTrue(report["recovery"]["needed"])
        self.assertTrue(any("do not run" in s.lower() or "leave the previous" in s.lower()
                            for s in report["recovery"]["steps"]))
        self.assertIn("builder_old", report["recovery"]["credentials_expiry"])
        self.assertIn("builder_new", report["recovery"]["credentials_expiry"])
        self.assertTrue(report["cleanup"]["temp_removed"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_wrong_agent_owner(self):
        class WrongOwnerDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                # Mutate builder's owner in exograph.toml before replacement verification;
                # the server reloads [people] and [agents] on every request (contract 7.4).
                bad_config = self.config_toml.replace(
                    '[agents.builder]\nowner = "team:engineering"',
                    '[agents.builder]\nowner = "person:dana"',
                )
                self.root.write_config(bad_config)
                return super().issue_replacement_credential()

        d = WrongOwnerDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["verify_replacement"]["status"], "fail")
        self.assertEqual(phases["verify_replacement"]["failure"]["reason"], "wrong_owner")
        self.assertEqual(phases["revoke_previous"]["status"], "not_run")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertTrue(any("owner" in s.lower() for s in report["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_wrong_identity_chain(self):
        class WrongChainDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                # Operator accidentally issued replacement for agent:reviewer instead of agent:builder.
                return self.root.issue_credential(
                    "builder_new", "agent:reviewer", for_identities=("person:dana",),
                    expires=self.options.expires,
                )

        d = WrongChainDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["verify_replacement"]["status"], "fail")
        self.assertEqual(phases["verify_replacement"]["failure"]["reason"], "wrong_identity")
        self.assertEqual(phases["revoke_previous"]["status"], "not_run")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_old_session_still_open_detected(self):
        class StaleOpenSessionDrill(drill.CredentialDrill):
            def revoke_previous_credential(self, cred_id):
                # Simulate a broken revocation: pretend revoke succeeded without actually
                # revoking builder_old on the server, and spoof credential list so
                # revoke_previous passes and verify_post_revocation hits the live open session.
                return {
                    "id": cred_id,
                    "state": "revoked",
                    "revoked": "2026-12-26T00:00:00Z",
                }

            def _refresh_credential_states(self):
                by_id = super()._refresh_credential_states()
                if self.old_credential_revoked:
                    old_id = self.credentials["builder_old"]["id"]
                    by_id[old_id] = dict(by_id[old_id], state="revoked", revoked="2026-12-26T00:00:00Z")
                    self.credentials["builder_old"]["state"] = "revoked"
                    self.credentials["builder_old"]["revoked"] = "2026-12-26T00:00:00Z"
                return by_id

        d = StaleOpenSessionDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["revoke_previous"]["status"], "pass")
        self.assertEqual(phases["verify_post_revocation"]["status"], "fail")
        self.assertEqual(phases["verify_post_revocation"]["failure"]["reason"], "old_session_still_open")
        self.assertEqual(phases["verify_post_revocation"]["failure"]["http_status"], 200)
        self.assertTrue(report["recovery"]["needed"])
        self.assertTrue(any("sigterm" in s.lower() or "restart" in s.lower()
                            for s in report["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_unaffected_reviewer_interruption_detected(self):
        class InterruptedReviewerDrill(drill.CredentialDrill):
            def phase_revoke_previous(self):
                ev = super().phase_revoke_previous()
                # Simulate an operator mistakenly revoking the reviewer credential right after.
                self.root.revoke_credential(self.credentials["reviewer"]["id"])
                return ev

        d = InterruptedReviewerDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["verify_post_revocation"]["status"], "fail")
        self.assertEqual(phases["verify_post_revocation"]["failure"]["reason"], "reviewer_interrupted")
        self.assertEqual(report["credentials"]["reviewer"]["state"], "revoked")
        self.assertTrue(report["recovery"]["needed"])
        self.assertTrue(any(report["credentials"]["reviewer"]["id"] in s
                            for s in report["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_access_boundary_breach_detected_before_revocation(self):
        class WidenedCeilingDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                # Accidentally drop the ceiling restriction on agent:builder so it can see person/dana.
                widened = self.config_toml.replace(
                    '[agents.builder]\nowner = "team:engineering"\nteams = ["engineering"]\nceiling = ["org", "team"]',
                    '[agents.builder]\nowner = "team:engineering"\nteams = ["engineering"]\nceiling = ["org", "team", "person"]',
                )
                self.root.write_config(widened)
                return super().issue_replacement_credential()

        d = WidenedCeilingDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["outcome_class"], "negative")
        phases = phase_map(report)
        self.assertEqual(phases["verify_replacement"]["status"], "fail")
        self.assertEqual(phases["verify_replacement"]["failure"]["reason"], "boundary_breach")
        self.assertEqual(phases["revoke_previous"]["status"], "not_run")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

    def test_missing_data_distinguished_from_negative_result(self):
        # 1. Corrupt credential file causes `credential list` to skip an unreadable file -> inconclusive (3).
        class CorruptCredentialStoreDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                corrupt = os.path.join(self.root.root, "credentials", "bad000000000.json")
                with open(corrupt, "w", encoding="utf-8") as handle:
                    handle.write("{not valid json\n")
                os.chmod(corrupt, 0o600)
                return rec, tf

        d1 = CorruptCredentialStoreDrill(self.make_options())
        r1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r1["verdict"], "inconclusive")
        self.assertEqual(r1["outcome_class"], "missing_data")
        self.assertEqual(phase_map(r1)["issue_replacement"]["status"], "inconclusive")
        self.assertEqual(phase_map(r1)["issue_replacement"]["failure"]["reason"], "unreadable_credential_file")
        self.assertEqual(phase_map(r1)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r1["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, out1, err1)

        # 2. Partial search response during cross-client lookup -> inconclusive (3), not negative (1).
        class PartialSearchDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                orig_tool = self.clients["reviewer"].tool

                def partial_tool(name, arguments, timeout=None, refused_reason="token_refused"):
                    body = orig_tool(name, arguments, timeout=timeout, refused_reason=refused_reason)
                    if name == "search":
                        return dict(body, partial=True)
                    return body

                self.clients["reviewer"].tool = partial_tool
                return super().phase_cross_client_lookup()

        d2 = PartialSearchDrill(self.make_options())
        r2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r2["verdict"], "inconclusive")
        self.assertEqual(r2["outcome_class"], "missing_data")
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["status"], "inconclusive")
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["failure"]["reason"], "incomplete_response")
        self.assertEqual(phase_map(r2)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r2["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, out2, err2)

        # 3. Missing binary -> inconclusive (3) with setup-specific recovery steps.
        d3 = drill.CredentialDrill(self.make_options(binary="/nonexistent/exograph-missing"))
        r3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r3["verdict"], "inconclusive")
        self.assertEqual(phase_map(r3)["setup"]["failure"]["reason"], "no_binary")
        self.assertFalse(r3["recovery"]["previous_credential_retired"])
        self.assertTrue(any("--binary" in s for s in r3["recovery"]["steps"]))
        self.assert_no_secrets_leaked(d3, out3, err3)

        # 4. Stale index timeout during cross-client lookup -> inconclusive (3), not negative (1).
        class StaleIndexDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                orig_tool = self.clients["reviewer"].tool

                def stale_tool(name, arguments, timeout=None, refused_reason="token_refused"):
                    if name == "search":
                        raise mcp_client.ToolCallError("not_indexed", {"error": {"code": "not_indexed"}}, client="reviewer")
                    return orig_tool(name, arguments, timeout=timeout, refused_reason=refused_reason)

                self.clients["reviewer"].tool = stale_tool
                return super().phase_cross_client_lookup()

        d4 = StaleIndexDrill(self.make_options(index_wait=0.3))
        r4, out4, err4, code4 = run_drill_in_process(d4)
        self.assertEqual(code4, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r4["verdict"], "inconclusive")
        self.assertEqual(r4["outcome_class"], "missing_data")
        self.assertEqual(phase_map(r4)["cross_client_lookup"]["failure"]["reason"], "index_not_ready")
        self.assertEqual(phase_map(r4)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r4["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d4.root.workspace))
        self.assert_no_secrets_leaked(d4, out4, err4)

    def test_private_token_file_modes_and_secret_canary_guard(self):
        observed_modes = []
        observed_dir_modes = []

        class InspectingDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                observed_dir_modes.append(stat.S_IMODE(os.lstat(self.root.workspace).st_mode))
                observed_dir_modes.append(stat.S_IMODE(os.lstat(self.root.tokens_dir).st_mode))
                for tf in self.root.token_files:
                    observed_modes.append(stat.S_IMODE(os.lstat(tf.path).st_mode))
                return super().phase_verify_replacement()

        d = InspectingDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(exit_code, drill.EXIT_PASS)
        self.assertEqual(observed_dir_modes, [0o700, 0o700])
        self.assertEqual(observed_modes, [0o600, 0o600, 0o600, 0o600])
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text)

        # PrivateTokenFile must refuse a group/world-readable token file.
        with tempfile.TemporaryDirectory() as tmp:
            tf = mcp_client.PrivateTokenFile.create(tmp, "tok.token", "exg_" + "a" * 12 + "_" + "b" * 64)
            os.chmod(tf.path, 0o644)
            with self.assertRaises(mcp_client.DrillFailure) as ctx:
                tf.read()
            self.assertEqual(ctx.exception.reason, "insecure_token_file")
            self.assertEqual(ctx.exception.outcome_class, "negative")
            tf.shred_and_unlink()
            self.assertFalse(os.path.exists(tf.path))

        # serialize_safe must refuse to emit a report if a secret canary is injected.
        leaky = dict(report, server_version=d.private_canary)
        safe_json, safe_code = d.serialize_safe(leaky)
        self.assertEqual(safe_code, drill.EXIT_FAIL)
        self.assertNotIn(d.private_canary, safe_json)
        self.assertEqual(json.loads(safe_json)["failure"]["reason"], "secret_leak_detected")

    def test_cleanup_on_exceptions(self):
        exception_canary = "exception-secret-canary-987654321"
        captured = {}

        class CrashingDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                captured["workspace"] = self.root.workspace
                captured["process"] = self.root.process
                captured["token_paths"] = [tf.path for tf in self.root.token_files]
                self.root.register_secret(exception_canary)
                raise RuntimeError("simulated mid-drill crash: " + exception_canary)

        d = CrashingDrill(self.make_options())
        report, stdout_text, stderr_text, exit_code = run_drill_in_process(d)

        self.assertEqual(exit_code, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertEqual(report["outcome_class"], "missing_data")
        phases = phase_map(report)
        self.assertEqual(phases["cross_client_lookup"]["status"], "inconclusive")
        self.assertEqual(phases["cross_client_lookup"]["failure"]["reason"], "unexpected_RuntimeError")
        self.assertEqual(phases["revoke_previous"]["status"], "not_run")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertTrue(report["recovery"]["needed"])

        # Server must be terminated, token files shredded/deleted, workspace completely removed.
        self.assertIsNotNone(captured["process"].poll())
        for path in captured["token_paths"]:
            self.assertFalse(os.path.lexists(path))
        self.assertFalse(os.path.lexists(captured["workspace"]))
        self.assertTrue(report["cleanup"]["server_stopped"])
        self.assertTrue(report["cleanup"]["temp_removed"])
        self.assertEqual(report["cleanup"]["token_files_removed"], 4)
        self.assert_no_secrets_leaked(d, stdout_text, stderr_text, extra_canaries=(exception_canary,))

    def test_cli_rejects_real_service_flags_and_invalid_options(self):
        fake_token = "exg_0123456789ab_" + "c" * 64
        for bad_args in (
            ["--url", "https://memory.example.org/mcp"],
            ["--root", "/var/lib/exograph"],
            ["--token", fake_token],
            ["--expires", "5s"],
            ["--expires", "forever"],
            ["--timeout", "0"],
            ["--index-wait", "nan"],
        ):
            with self.subTest(args=bad_args):
                proc = subprocess.run(
                    [sys.executable, str(HERE / "drill.py"), *bad_args],
                    env=self.clean_env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, drill.EXIT_USAGE)
                body = json.loads(proc.stdout)
                self.assertEqual(body["verdict"], "invalid_arguments")
                self.assertNotIn(fake_token, proc.stdout + proc.stderr)
                self.assertNotIn("memory.example.org", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
