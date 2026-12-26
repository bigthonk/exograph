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
    """Run a CredentialDrill instance while capturing BOTH stdout and stderr."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        report = drill_obj.run()
        encoded, exit_code = drill_obj.serialize_safe(report)
    return json.loads(encoded), encoded, out_buf.getvalue(), err_buf.getvalue(), exit_code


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

    def assert_no_secrets_leaked(self, drill_obj, encoded_report, direct_stdout, stderr_text, extra_canaries=()):
        # Use sanitized failure messages so assertion output never echoes secrets.
        self.assertEqual(direct_stdout, "", "drill emitted unexpected direct stdout during phases")
        combined = encoded_report + "\n" + direct_stdout + "\n" + stderr_text
        self.assertIsNone(mcp_client.ANY_TOKEN_RE.search(combined), "token pattern appeared in drill output")
        self.assertFalse(drill_obj.private_canary in combined, "private canary appeared in drill output")
        if drill_obj.root is not None:
            for secret in drill_obj.root.secrets:
                self.assertFalse(secret in combined, "issued secret value appeared in drill output")
        for canary in extra_canaries:
            self.assertFalse(canary in combined, "extra canary appeared in drill output")

    def test_successful_rotation_and_revocation_cli(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "drill.py"), "--binary", self.binary, "--expires", "1h"],
            env=self.clean_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, drill.EXIT_PASS, "CLI drill did not exit 0")
        report = json.loads(proc.stdout)
        self.assertEqual(report["schema"], drill.SCHEMA)
        self.assertEqual(report["target"], "disposable_local")
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["outcome_class"], "verified")
        self.assertEqual(report["exit_code"], 0)
        self.assertIsInstance(report["server_version"], str)
        self.assertRegex(report["server_version"], drill.VERSION_RE)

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

        self.assertIsNone(
            mcp_client.ANY_TOKEN_RE.search(proc.stdout + proc.stderr),
            "token pattern appeared in CLI output",
        )

    def test_replacement_refused(self):
        class RefusedReplacementDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                tampered = "exg_%s_%s" % (rec["id"], "f" * 64)
                self.root.register_secret(tampered)
                tf.shred_and_unlink()
                bad_tf = mcp_client.PrivateTokenFile.create(
                    self.root.tokens_dir, "builder_new-tampered-%s.token" % rec["id"], tampered,
                )
                self.root.token_files.append(bad_tf)
                return rec, bad_tf

        d = RefusedReplacementDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)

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

        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertTrue(report["recovery"]["needed"])
        self.assertTrue(any("do not run" in s.lower() or "leave the" in s.lower()
                            for s in report["recovery"]["steps"]))
        self.assertIn("builder_old", report["recovery"]["credentials_expiry"])
        self.assertIn("builder_new", report["recovery"]["credentials_expiry"])
        self.assertTrue(report["cleanup"]["temp_removed"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_wrong_agent_owner(self):
        class WrongOwnerDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                bad_config = self.config_toml.replace(
                    '[agents.builder]\nowner = "team:engineering"',
                    '[agents.builder]\nowner = "person:dana"',
                )
                self.root.write_config(bad_config)
                return super().issue_replacement_credential()

        d = WrongOwnerDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)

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
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_wrong_identity_chain(self):
        class WrongChainDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                return self.root.issue_credential(
                    "builder_new", "agent:reviewer", for_identities=("person:dana",),
                    expires=self.options.expires,
                )

        d = WrongChainDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)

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
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_old_session_still_open_and_token_substitution_detected(self):
        class StaleOpenSessionDrill(drill.CredentialDrill):
            def revoke_previous_credential(self, cred_id):
                return {"id": cred_id, "state": "revoked", "revoked": "2026-12-26T00:00:00Z"}

            def _refresh_credential_states(self):
                by_id = super()._refresh_credential_states()
                if self.old_credential_revoked:
                    old_id = self.credentials["builder_old"]["id"]
                    by_id[old_id] = dict(by_id[old_id], state="revoked", revoked="2026-12-26T00:00:00Z")
                    self.credentials["builder_old"]["state"] = "revoked"
                    self.credentials["builder_old"]["revoked"] = "2026-12-26T00:00:00Z"
                return by_id

        d1 = StaleOpenSessionDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_FAIL)
        self.assertEqual(r1["verdict"], "fail")
        self.assertEqual(r1["outcome_class"], "negative")
        self.assertEqual(phase_map(r1)["verify_post_revocation"]["failure"]["reason"], "old_session_still_open")
        self.assertTrue(r1["recovery"]["needed"])
        self.assertTrue(any("sigterm" in s.lower() or "restart" in s.lower() for s in r1["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # If the old token file is swapped with a different invalid token before post-revocation
        # probes, digest binding catches the tampering as inconclusive instead of falsely passing.
        class SwappedTokenDrill(StaleOpenSessionDrill):
            def phase_revoke_previous(self):
                ev = super().phase_revoke_previous()
                old_tf = self.token_files["builder_old"]
                bogus = "exg_%s_%s" % (self.credentials["builder_old"]["id"], "0" * 64)
                self.root.register_secret(bogus)
                with open(old_tf.path, "w", encoding="ascii") as handle:
                    handle.write(bogus + "\n")
                return ev

        d2 = SwappedTokenDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r2["verdict"], "inconclusive")
        self.assertEqual(phase_map(r2)["verify_post_revocation"]["failure"]["reason"], "token_file_modified")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

    def test_unaffected_reviewer_interruption_detected(self):
        class InterruptedReviewerDrill(drill.CredentialDrill):
            def phase_revoke_previous(self):
                ev = super().phase_revoke_previous()
                self.root.revoke_credential(self.credentials["reviewer"]["id"])
                return ev

        d = InterruptedReviewerDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)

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
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_access_boundary_breach_and_mixed_search_disclosure_detected(self):
        # 1. Widened ceiling exposing person/dana in status.
        class WidenedCeilingDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                widened = self.config_toml.replace(
                    '[agents.builder]\nowner = "team:engineering"\nteams = ["engineering"]\nceiling = ["org", "team"]',
                    '[agents.builder]\nowner = "team:engineering"\nteams = ["engineering"]\nceiling = ["org", "team", "person"]',
                )
                self.root.write_config(widened)
                return super().issue_replacement_credential()

        d1 = WidenedCeilingDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r1)["verify_replacement"]["failure"]["reason"], "boundary_breach")
        self.assertEqual(phase_map(r1)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r1["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 2. Scoped team search returns expected team hit alongside a forbidden person/dana hit.
        class MixedSearchLeakDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                orig_tool = self.clients["reviewer"].tool

                def leaky_search(name, arguments, timeout=None, refused_reason="token_refused"):
                    body = orig_tool(name, arguments, timeout=timeout, refused_reason=refused_reason)
                    if name == "search" and body.get("hits"):
                        leaked_hit = {
                            "line": {
                                "loc": {
                                    "vault": drill.PRIVATE_VAULT,
                                    "note": self.private_note,
                                    "lines": [1, 1],
                                    "line_id": "deadbeef1234",
                                },
                            },
                        }
                        return dict(body, hits=list(body["hits"]) + [leaked_hit])
                    return body

                self.clients["reviewer"].tool = leaky_search
                return super().phase_cross_client_lookup()

        d2 = MixedSearchLeakDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["failure"]["reason"], "boundary_breach")
        self.assertEqual(phase_map(r2)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r2["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

    def test_missing_data_distinguished_from_negative_result(self):
        # 1. Partial status response must NOT authorize revocation (exit 3, inconclusive).
        class PartialStatusDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_tool = mcp_client.McpClient.tool

                def partial_status(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                    body = orig_tool(client_self, name, arguments, timeout=timeout, refused_reason=refused_reason)
                    if client_self.role == "builder_new" and name == "status":
                        return dict(body, partial=True)
                    return body

                with patch.object(mcp_client.McpClient, "tool", partial_status):
                    return super().phase_verify_replacement()

        d0 = PartialStatusDrill(self.make_options())
        r0, enc0, out0, err0, code0 = run_drill_in_process(d0)
        self.assertEqual(code0, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(r0["verdict"], "inconclusive")
        self.assertEqual(r0["outcome_class"], "missing_data")
        self.assertEqual(phase_map(r0)["verify_replacement"]["failure"]["reason"], "incomplete_response")
        self.assertEqual(phase_map(r0)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r0["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d0.root.workspace))
        self.assert_no_secrets_leaked(d0, enc0, out0, err0)

        # 2. Missing server.identity_trust or missing search hits -> inconclusive (3), not negative (1).
        class MissingIdentityTrustDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_tool = mcp_client.McpClient.tool

                def drop_trust(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                    body = orig_tool(client_self, name, arguments, timeout=timeout, refused_reason=refused_reason)
                    if client_self.role == "builder_new" and name == "status":
                        server = dict(body["server"])
                        server.pop("identity_trust", None)
                        return dict(body, server=server)
                    return body

                with patch.object(mcp_client.McpClient, "tool", drop_trust):
                    return super().phase_verify_replacement()

        d_trust = MissingIdentityTrustDrill(self.make_options())
        rt, enct, outt, errt, codet = run_drill_in_process(d_trust)
        self.assertEqual(codet, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(rt)["verify_replacement"]["failure"]["reason"], "missing_identity_trust")
        self.assertEqual(phase_map(rt)["revoke_previous"]["status"], "not_run")
        self.assertFalse(os.path.lexists(d_trust.root.workspace))
        self.assert_no_secrets_leaked(d_trust, enct, outt, errt)

        # 3. Corrupt credential file causes `credential list` to skip an unreadable file -> inconclusive (3).
        class CorruptCredentialStoreDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                corrupt = os.path.join(self.root.root, "credentials", "bad000000000.json")
                with open(corrupt, "w", encoding="utf-8") as handle:
                    handle.write("{not valid json\n")
                os.chmod(corrupt, 0o600)
                return rec, tf

        d1 = CorruptCredentialStoreDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r1)["issue_replacement"]["failure"]["reason"], "unreadable_credential_file")
        self.assertEqual(phase_map(r1)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r1["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 4. Stale index timeout during cross-client lookup -> inconclusive (3), not negative (1).
        class StaleIndexDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                orig_tool = self.clients["reviewer"].tool

                def stale_tool(name, arguments, timeout=None, refused_reason="token_refused"):
                    if name == "search":
                        raise mcp_client.ToolCallError(
                            "not_indexed", {"error": {"code": "not_indexed"}}, client="reviewer",
                        )
                    return orig_tool(name, arguments, timeout=timeout, refused_reason=refused_reason)

                self.clients["reviewer"].tool = stale_tool
                return super().phase_cross_client_lookup()

        d2 = StaleIndexDrill(self.make_options(index_wait=0.3))
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["failure"]["reason"], "index_not_ready")
        self.assertEqual(phase_map(r2)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r2["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # 5. Missing binary -> inconclusive (3) with setup-specific recovery steps.
        d3 = drill.CredentialDrill(self.make_options(binary="/nonexistent/exograph-missing"))
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r3)["setup"]["failure"]["reason"], "no_binary")
        self.assertFalse(r3["recovery"]["previous_credential_retired"])
        self.assertTrue(any("--binary" in s for s in r3["recovery"]["steps"]))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3)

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
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(exit_code, drill.EXIT_PASS)
        self.assertEqual(observed_dir_modes, [0o700, 0o700])
        self.assertEqual(observed_modes, [0o600, 0o600, 0o600, 0o600])
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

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
        self.assertFalse(d.private_canary in safe_json, "private canary leaked in redacted report")
        safe_body = json.loads(safe_json)
        self.assertEqual(safe_body["failure"]["reason"], "secret_leak_detected")
        self.assertIn("credentials", safe_body)

    def test_cleanup_on_exceptions_shutdown_timeout_and_between_phase_interrupt(self):
        # 1. Unhandled exception mid-drill still cleans up server, token files, and workspace.
        exception_canary = "exception-secret-canary-987654321"
        captured = {}

        class CrashingDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                captured["workspace"] = self.root.workspace
                captured["process"] = self.root.process
                captured["token_paths"] = [tf.path for tf in self.root.token_files]
                self.root.register_secret(exception_canary)
                raise RuntimeError("simulated mid-drill crash: " + exception_canary)

        d1 = CrashingDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r1)["cross_client_lookup"]["failure"]["reason"], "unexpected_RuntimeError")
        self.assertEqual(phase_map(r1)["revoke_previous"]["status"], "not_run")
        self.assertFalse(r1["recovery"]["previous_credential_retired"])
        self.assertIsNotNone(captured["process"].poll())
        for path in captured["token_paths"]:
            self.assertFalse(os.path.lexists(path))
        self.assertFalse(os.path.lexists(captured["workspace"]))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1, extra_canaries=(exception_canary,))

        # 2. Server shutdown timeout during cleanup still shreds every token and removes workspace.
        captured2 = {}

        class HangingShutdownDrill(drill.CredentialDrill):
            def _run_cleanup(self):
                proc = self.root.process
                captured2["proc"] = proc
                captured2["workspace"] = self.root.workspace
                captured2["token_paths"] = [tf.path for tf in self.root.token_files]
                orig_wait = proc.wait
                try:
                    with patch.object(proc, "wait", side_effect=subprocess.TimeoutExpired("exograph", 1)), \
                            patch.object(proc, "poll", return_value=None):
                        return super()._run_cleanup()
                finally:
                    proc.kill()
                    orig_wait(timeout=10)

        d2 = HangingShutdownDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r2)["cleanup"]["failure"]["reason"], "cleanup_incomplete")
        self.assertFalse(r2["cleanup"]["server_stopped"])
        self.assertTrue(r2["cleanup"]["temp_removed"])
        self.assertEqual(r2["cleanup"]["token_files_removed"], 4)
        for path in captured2["token_paths"]:
            self.assertFalse(os.path.lexists(path))
        self.assertFalse(os.path.lexists(captured2["workspace"]))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # 3. KeyboardInterrupt between phases (e.g. inside _log_phase after baseline)
        # must report recovery.needed=True and previous_credential_retired=False.
        class BetweenPhaseInterruptDrill(drill.CredentialDrill):
            def _log_phase(self, entry):
                super()._log_phase(entry)
                if entry["phase"] == "baseline":
                    raise KeyboardInterrupt

        d3 = BetweenPhaseInterruptDrill(self.make_options())
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_INTERRUPTED)
        self.assertEqual(r3["verdict"], "inconclusive")
        self.assertTrue(r3["recovery"]["needed"])
        self.assertFalse(r3["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d3.root.workspace))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3)

    def test_duplicate_id_and_cleanup_secret_leak_not_suppressed(self):
        # 1. Duplicate ID must not advise revoking the active credential ID.
        class DuplicateIdDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                return dict(rec, id=self.credentials["builder_old"]["id"]), tf

        d1 = DuplicateIdDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r1)["issue_replacement"]["failure"]["reason"], "duplicate_credential_id")
        self.assertFalse(r1["recovery"]["previous_credential_retired"])
        self.assertFalse(any("retire only that unverified replacement" in s.lower()
                             for s in r1["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 2. Secret leak detected during cleanup refresh must NOT be suppressed.
        class CleanupLeakDrill(drill.CredentialDrill):
            def _run_cleanup(self):
                with patch.object(
                    self.root, "list_credentials",
                    side_effect=mcp_client.DrillFailure(
                        "negative", "secret_leak", "credential_list_leaked_secret",
                        "exograph credential list output contained a secret token",
                    ),
                ):
                    return super()._run_cleanup()

        d2 = CleanupLeakDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(r2["verdict"], "fail")
        self.assertEqual(phase_map(r2)["cleanup"]["failure"]["reason"], "credential_list_leaked_secret")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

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
                self.assertIn("credentials", body)
                self.assertFalse(fake_token in (proc.stdout + proc.stderr), "token echoed on invalid CLI args")
                self.assertFalse("memory.example.org" in (proc.stdout + proc.stderr), "URL echoed on invalid CLI args")


if __name__ == "__main__":
    unittest.main()
