#!/usr/bin/env python3
"""Colocated tests for scripts/credential-drill/.

Uses public synthetic fixtures, isolated temporary homes, and the local release
exograph binary. Never acts on a real service or calls paid models.
"""

import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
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


def json_answer(status, message, headers=()):
    """An HTTP answer carrying one JSON message, as a stand-in server would send it."""
    return mcp_client.HttpResponse(
        status, [("Content-Type", "application/json"), *headers], json.dumps(message).encode("utf-8"),
    )


def rewrite_replies_on_the_wire(wanted, change):
    """Patch the loopback transport: the real JSON-RPC reply of each wanted request goes
    through `change(reply)` before any client code sees the answer."""
    real_request = mcp_client.LoopbackEndpoint.request

    def request(endpoint, method, seconds, token_file=None, session=None, version=None, message=None):
        answer = real_request(endpoint, method, seconds, token_file=token_file, session=session,
                              version=version, message=message)
        if answer.status != 200 or message is None or not wanted(token_file, message):
            return answer
        if answer.media_type() == mcp_client.EVENTS_CT:
            messages = [json.loads(payload) for payload in answer.sse_events() if payload.strip()]
        else:
            messages = [answer.parse_json()]
        replies = [m for m in messages if isinstance(m, dict) and m.get("id") == message.get("id")]
        if len(replies) != 1:
            raise AssertionError("the real server sent no single reply to rewrite")
        return json_answer(200, change(replies[0]))

    return patch.object(mcp_client.LoopbackEndpoint, "request", request)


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
        # Use boolean assertions with fixed messages so diagnostics never echo secrets.
        self.assertTrue(direct_stdout == "", "drill emitted unexpected direct stdout during phases")
        combined = encoded_report + "\n" + direct_stdout + "\n" + stderr_text
        self.assertFalse(bool(mcp_client.ANY_TOKEN_RE.search(combined)), "token pattern appeared in drill output")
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

        self.assertTrue(phases["revoke_previous"]["evidence"]["old_session_alive_immediately_before_revoke"])
        self.assertTrue(phases["revoke_previous"]["evidence"]["old_session_kept_open_for_check"])
        self.assertEqual(phases["verify_post_revocation"]["evidence"]["old_open_session_status"], 401)
        self.assertEqual(phases["verify_post_revocation"]["evidence"]["old_new_session_status"], 401)
        self.assertTrue(phases["verify_post_revocation"]["evidence"]["reviewer_uninterrupted"])
        self.assertTrue(phases["verify_post_revocation"]["evidence"]["surviving_fresh_auth_verified"])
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

        self.assertFalse(
            bool(mcp_client.ANY_TOKEN_RE.search(proc.stdout + proc.stderr)),
            "token pattern appeared in CLI output",
        )

    def test_replacement_refused_and_incomplete_401(self):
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
        self.assertTrue(any("first verify on the real host" in s.lower()
                            for s in report["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

        # Incomplete HTTP 401 (partial=true) on replacement initialize must produce exit 3, not exit 1.
        partial_401 = mcp_client.HttpResponse(
            401, [("WWW-Authenticate", "Bearer")],
            json.dumps({"error": {"code": "refused"}, "partial": True}).encode("utf-8"),
        )

        class IncompleteReplacement401Drill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_raw = mcp_client.McpClient.raw_post

                def fake_raw(client_self, message, timeout=None, session_override=None, include_session=True):
                    if client_self.role == "builder_new" and message.get("method") == "initialize":
                        return partial_401
                    return orig_raw(client_self, message, timeout=timeout,
                                    session_override=session_override, include_session=include_session)

                with patch.object(mcp_client.McpClient, "raw_post", fake_raw):
                    return super().phase_verify_replacement()

        d2 = IncompleteReplacement401Drill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r2)["verify_replacement"]["failure"]["reason"], "incomplete_auth_refusal")
        self.assertEqual(phase_map(r2)["revoke_previous"]["status"], "not_run")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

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
        self.assertEqual(phase_map(report)["verify_replacement"]["failure"]["reason"], "wrong_owner")
        self.assertEqual(phase_map(report)["revoke_previous"]["status"], "not_run")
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
        self.assertEqual(phase_map(report)["verify_replacement"]["failure"]["reason"], "wrong_identity")
        self.assertEqual(phase_map(report)["revoke_previous"]["status"], "not_run")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertFalse(report["recovery"]["previous_credential_retired"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_old_session_still_open_token_substitution_and_revocation_checks(self):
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
        self.assertEqual(phase_map(r1)["verify_post_revocation"]["failure"]["reason"], "old_session_still_open")
        self.assertTrue(r1["recovery"]["needed"])
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # Swapping the old token file contents before post-revocation probes must fail inconclusive.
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
        self.assertEqual(phase_map(r2)["verify_post_revocation"]["failure"]["reason"], "token_file_modified")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # Revoke timestamp disagreeing with subsequent listing timestamp must fail (exit 1).
        class MismatchedRevokeTimestampDrill(drill.CredentialDrill):
            def revoke_previous_credential(self, cred_id):
                real = super().revoke_previous_credential(cred_id)
                return dict(real, revoked="2026-12-26T00:00:01Z")

        d3 = MismatchedRevokeTimestampDrill(self.make_options())
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r3)["revoke_previous"]["failure"]["reason"], "revoked_timestamp_mismatch")
        self.assertFalse(os.path.lexists(d3.root.workspace))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3)

    def test_unaffected_reviewer_interruption_and_fresh_session_isolation(self):
        # 1. Accidentally revoking reviewer -> reviewer_interrupted.
        class InterruptedReviewerDrill(drill.CredentialDrill):
            def phase_revoke_previous(self):
                ev = super().phase_revoke_previous()
                self.root.revoke_credential(self.credentials["reviewer"]["id"])
                return ev

        d1 = InterruptedReviewerDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r1)["verify_post_revocation"]["failure"]["reason"], "reviewer_interrupted")
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 2. Fresh initialize returning reviewer's existing session ID -> shared_session_id (without DELETE).
        class SharedFreshSessionDrill(drill.CredentialDrill):
            def phase_verify_post_revocation(self):
                orig_init = mcp_client.McpClient.initialize
                rev_sid = self.clients["reviewer"].session

                def same_sid_init(client_self, refused_reason="token_refused"):
                    res = orig_init(client_self, refused_reason=refused_reason)
                    if client_self.role == "reviewer_fresh":
                        client_self.session = rev_sid
                    return res

                with patch.object(mcp_client.McpClient, "initialize", same_sid_init):
                    return super().phase_verify_post_revocation()

        d2 = SharedFreshSessionDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r2)["verify_post_revocation"]["failure"]["reason"], "shared_session_id")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # 3. Creating a fresh reviewer session invalidates the original reviewer session -> reviewer_interrupted.
        class DroppingOriginalSessionDrill(drill.CredentialDrill):
            def phase_verify_post_revocation(self):
                orig_close = mcp_client.McpClient.close
                rev_client = self.clients["reviewer"]

                def kill_orig_too(client_self):
                    ok = orig_close(client_self)
                    if client_self.role == "reviewer_fresh" and rev_client.session:
                        # Delete the original reviewer session on the server while keeping rev_client.session set.
                        self.endpoint.request(
                            "DELETE", self.options.timeout,
                            token_file=rev_client.token_file,
                            session=rev_client.session,
                            version=rev_client.version,
                        )
                    return ok

                with patch.object(mcp_client.McpClient, "close", kill_orig_too):
                    return super().phase_verify_post_revocation()

        d3 = DroppingOriginalSessionDrill(self.make_options())
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r3)["verify_post_revocation"]["failure"]["reason"], "reviewer_interrupted")
        self.assertFalse(os.path.lexists(d3.root.workspace))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3)

    def test_access_boundary_breaches_and_team_response_canary_leak(self):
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
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 2. Successful team search response carrying private_canary in a diagnostic field -> boundary_breach.
        class LeakyTeamSearchDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                orig_req = self.clients["reviewer"].request

                def inject_canary(method, params=None, timeout=None, refused_reason="token_refused"):
                    res = orig_req(method, params=params, timeout=timeout, refused_reason=refused_reason)
                    if method == "tools/call" and params and params.get("name") == "search":
                        body = dict(res["structuredContent"], diagnostic=self.private_canary)
                        return dict(res, structuredContent=body, content=[{"type": "text", "text": json.dumps(body)}])
                    return res

                self.clients["reviewer"].request = inject_canary
                return super().phase_cross_client_lookup()

        d2 = LeakyTeamSearchDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["failure"]["reason"], "boundary_breach")
        self.assertEqual(phase_map(r2)["revoke_previous"]["status"], "not_run")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # 3. Identical private/absent not_found refusals carrying private_canary -> boundary_breach.
        class ContaminatedRefusalDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_tool = mcp_client.McpClient.tool

                def contaminated_read(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                    try:
                        return orig_tool(client_self, name, arguments, timeout=timeout, refused_reason=refused_reason)
                    except mcp_client.ToolCallError as err:
                        if client_self.role == "builder_new" and name == "read" and err.code == "not_found":
                            raise mcp_client.ToolCallError(
                                "not_found", dict(err.body, diag=self.private_canary), client=client_self.role,
                            ) from None
                        raise

                with patch.object(mcp_client.McpClient, "tool", contaminated_read):
                    return super().phase_verify_replacement()

        d3 = ContaminatedRefusalDrill(self.make_options())
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r3)["verify_replacement"]["failure"]["reason"], "boundary_breach")
        self.assertEqual(phase_map(r3)["revoke_previous"]["status"], "not_run")
        self.assertFalse(os.path.lexists(d3.root.workspace))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3)

    def test_missing_data_and_tool_error_completeness_checks(self):
        # 1. Tool error (`isError: true`, code=`refused`) with `partial: true` on status -> exit 3, not exit 1.
        class PartialToolErrorDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_req = mcp_client.McpClient.request

                def partial_err(client_self, method, params=None, timeout=None, refused_reason="token_refused"):
                    if client_self.role == "builder_new" and method == "tools/call" and params.get("name") == "status":
                        body = {"error": {"code": "refused", "message": "partial refusal"}, "partial": True}
                        return {
                            "isError": True,
                            "structuredContent": body,
                            "content": [{"type": "text", "text": json.dumps(body)}],
                        }
                    return orig_req(client_self, method, params=params, timeout=timeout, refused_reason=refused_reason)

                with patch.object(mcp_client.McpClient, "request", partial_err):
                    return super().phase_verify_replacement()

        d0 = PartialToolErrorDrill(self.make_options())
        r0, enc0, out0, err0, code0 = run_drill_in_process(d0)
        self.assertEqual(code0, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r0)["verify_replacement"]["failure"]["reason"], "incomplete_response")
        self.assertEqual(phase_map(r0)["revoke_previous"]["status"], "not_run")
        self.assertFalse(os.path.lexists(d0.root.workspace))
        self.assert_no_secrets_leaked(d0, enc0, out0, err0)

        # 2. Missing server.version in status -> exit 3.
        class MissingVersionDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                orig_tool = mcp_client.McpClient.tool

                def drop_version(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                    body = orig_tool(client_self, name, arguments, timeout=timeout, refused_reason=refused_reason)
                    if client_self.role == "builder_new" and name == "status":
                        srv = dict(body["server"])
                        srv.pop("version", None)
                        return dict(body, server=srv)
                    return body

                with patch.object(mcp_client.McpClient, "tool", drop_version):
                    return super().phase_verify_replacement()

        d1 = MissingVersionDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r1)["verify_replacement"]["failure"]["reason"], "missing_server_version")
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 3. Oversized credential metadata file (>64 KiB hiding a secret beyond byte 65536) -> exit 3.
        with tempfile.TemporaryDirectory() as tmp:
            root = mcp_client.DisposableRoot(self.binary, drill.SYNTHETIC_CONFIG)
            try:
                root.prepare()
                rec, _ = root.issue_credential("seed_owner", "person:dana", expires="1h")
                meta_path = os.path.join(root.root, "credentials", rec["id"] + ".json")
                with open(meta_path, "w", encoding="utf-8") as handle:
                    handle.write(" " * (mcp_client.MAX_CRED_META_BYTES + 10) + "exg_" + "a" * 12 + "_" + "b" * 64)
                os.chmod(meta_path, 0o600)
                with self.assertRaises(mcp_client.DrillFailure) as ctx:
                    root._verify_credential_metadata_file(rec["id"], "seed_owner")
                self.assertEqual(ctx.exception.outcome_class, "missing_data")
                self.assertEqual(ctx.exception.reason, "oversized_credential_metadata_file")

                # Symlink replacing credential metadata file -> negative insecure_credential_file.
                target = os.path.join(tmp, "target.json")
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write("{}\n")
                os.unlink(meta_path)
                os.symlink(target, meta_path)
                with self.assertRaises(mcp_client.DrillFailure) as sym_ctx:
                    root._verify_credential_metadata_file(rec["id"], "seed_owner")
                self.assertEqual(sym_ctx.exception.outcome_class, "negative")
                self.assertEqual(sym_ctx.exception.reason, "insecure_credential_file")
            finally:
                root.cleanup()

        # 4. Issuance returning contradictory state="revoked" -> exit 1 (`contradictory_credential_state`).
        class RevokedAtIssuanceDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                rec, tf = super().issue_replacement_credential()
                return dict(rec, state="revoked"), tf

        d2 = RevokedAtIssuanceDrill(self.make_options())
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(phase_map(r2)["issue_replacement"]["failure"]["reason"], "contradictory_credential_state")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

    def test_strict_rfc3339_and_expiry_validation(self):
        self.assertIsNotNone(mcp_client.parse_rfc3339("2099-01-01T12:00:00Z"))
        self.assertIsNotNone(mcp_client.parse_rfc3339("2099-01-01T12:00:00.123456789+02:00"))
        for bad in (
            "2099-01-01X12:00:00Z",
            "2099-01-01 12:00:00Z",
            "2099-01-01T12:00:00",
            "0001-01-01T00:00:00+01:00",
            True,
            None,
            "",
        ):
            self.assertIsNone(mcp_client.parse_rfc3339(bad))

    def test_private_token_file_exact_bytes_hardlink_and_subprocess_fifo_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Exact bytes check rejects an appended extra newline.
            tf = mcp_client.PrivateTokenFile.create(tmp, "tok.token", "exg_" + "a" * 12 + "_" + "b" * 64)
            with open(tf.path, "ab") as handle:
                handle.write(b"\n")
            with self.assertRaises(mcp_client.DrillFailure) as ctx:
                tf.read()
            self.assertEqual(ctx.exception.reason, "token_file_modified")
            tf.shred_and_unlink()

            # 2. Hard link to our OWN token inode leaves external copy unshredded AND marks removed=False.
            tf2 = mcp_client.PrivateTokenFile.create(tmp, "tok2.token", "exg_" + "1" * 12 + "_" + "2" * 64)
            external_link = os.path.join(tmp, "external-copy.token")
            os.link(tf2.path, external_link)
            tf2.shred_and_unlink()
            self.assertFalse(os.path.exists(tf2.path))
            self.assertFalse(tf2.removed)
            with open(external_link, "rb") as handle:
                self.assertGreater(len(handle.read()), 0)

            # 3. Unrelated hard-linked fixture is NOT overwritten when path is unlinked.
            fixture_path = os.path.join(tmp, "unrelated.txt")
            with open(fixture_path, "wb") as handle:
                handle.write(b"keep-this-fixture-intact")
            tf3 = mcp_client.PrivateTokenFile.create(tmp, "tok3.token", "exg_" + "3" * 12 + "_" + "4" * 64)
            os.unlink(tf3.path)
            os.link(fixture_path, tf3.path)
            tf3.shred_and_unlink()
            self.assertFalse(os.path.exists(tf3.path))
            with open(fixture_path, "rb") as handle:
                self.assertEqual(handle.read(), b"keep-this-fixture-intact")

            # 4. Bounded subprocess timeout test for readerless FIFO substitution (cannot hang test runner).
            if hasattr(os, "mkfifo"):
                fifo_script = (
                    "import os, sys, tempfile; sys.path.insert(0, %r); import mcp_client\n"
                    "with tempfile.TemporaryDirectory() as d:\n"
                    "    tf = mcp_client.PrivateTokenFile.create(d, 't.tok', 'exg_' + '5'*12 + '_' + '6'*64)\n"
                    "    os.unlink(tf.path); os.mkfifo(tf.path, 0o600)\n"
                    "    try:\n"
                    "        tf.read(); sys.exit(10)\n"
                    "    except mcp_client.DrillFailure as e:\n"
                    "        assert e.reason == 'insecure_token_file'\n"
                    "    tf.shred_and_unlink()\n"
                    "    assert not os.path.lexists(tf.path)\n"
                ) % str(HERE)
                sub = subprocess.run(
                    [sys.executable, "-c", fifo_script],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(sub.returncode, 0, "FIFO non-blocking subprocess check failed")

    def test_cleanup_on_exceptions_dead_server_recovery_and_security_precedence(self):
        # 1. Server terminates after issue_replacement while offline credential list still says builder_old live:
        # recovery MUST NOT claim existing sessions remain active or advise revoking builder_new.
        class DeadServerBeforeVerifyDrill(drill.CredentialDrill):
            def phase_verify_replacement(self):
                self.root.process.kill()
                self.root.process.wait(timeout=10)
                return super().phase_verify_replacement()

        d1 = DeadServerBeforeVerifyDrill(self.make_options())
        r1, enc1, out1, err1, code1 = run_drill_in_process(d1)
        self.assertEqual(code1, drill.EXIT_INCONCLUSIVE)
        self.assertTrue(any("do not revoke a replacement" in s.lower() for s in r1["recovery"]["steps"]))
        self.assertFalse(any("retire the unverified" in s.lower() for s in r1["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d1.root.workspace))
        self.assert_no_secrets_leaked(d1, enc1, out1, err1)

        # 2. Earlier inconclusive stale_index followed by cleanup stderr secret leak MUST produce exit 1 (fail),
        # NOT be downgraded to exit 3 (inconclusive).
        class InconclusiveThenCleanupLeakDrill(drill.CredentialDrill):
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

            def _run_cleanup(self):
                leaked = self.token_files["builder_new"].read()
                with patch.object(self.root, "_run_cli", return_value=(1, "", "error: " + leaked)):
                    return super()._run_cleanup()

        d2 = InconclusiveThenCleanupLeakDrill(self.make_options(index_wait=0.3))
        r2, enc2, out2, err2, code2 = run_drill_in_process(d2)
        self.assertEqual(code2, drill.EXIT_FAIL)
        self.assertEqual(r2["verdict"], "fail")
        self.assertEqual(phase_map(r2)["cross_client_lookup"]["status"], "inconclusive")
        self.assertEqual(phase_map(r2)["cleanup"]["failure"]["reason"], "credential_list_leaked_secret")
        self.assertFalse(os.path.lexists(d2.root.workspace))
        self.assert_no_secrets_leaked(d2, enc2, out2, err2)

        # 3. Unhandled mid-drill exception cleans up server, token files, and workspace without leaking canary.
        exception_canary = "exception-secret-canary-987654321"
        captured = {}

        class CrashingDrill(drill.CredentialDrill):
            def phase_cross_client_lookup(self):
                captured["workspace"] = self.root.workspace
                captured["process"] = self.root.process
                captured["token_paths"] = [tf.path for tf in self.root.token_files]
                self.root.register_secret(exception_canary)
                raise RuntimeError("simulated mid-drill crash: " + exception_canary)

        d3 = CrashingDrill(self.make_options())
        r3, enc3, out3, err3, code3 = run_drill_in_process(d3)
        self.assertEqual(code3, drill.EXIT_INCONCLUSIVE)
        self.assertIsNotNone(captured["process"].poll())
        for path in captured["token_paths"]:
            self.assertFalse(os.path.lexists(path))
        self.assertFalse(os.path.lexists(captured["workspace"]))
        self.assert_no_secrets_leaked(d3, enc3, out3, err3, extra_canaries=(exception_canary,))

        # 4. External hard link on a managed token inode flags cleanup_incomplete (exit 3).
        with tempfile.TemporaryDirectory() as ext_dir:
            ext_link = os.path.join(ext_dir, "retained.token")

            class ExternalHardLinkDrill(drill.CredentialDrill):
                def phase_verify_replacement(self):
                    os.link(self.token_files["seed_owner"].path, ext_link)
                    return super().phase_verify_replacement()

            d4 = ExternalHardLinkDrill(self.make_options())
            r4, enc4, out4, err4, code4 = run_drill_in_process(d4)
            self.assertEqual(code4, drill.EXIT_INCONCLUSIVE)
            self.assertEqual(phase_map(r4)["cleanup"]["failure"]["reason"], "cleanup_incomplete")
            self.assertLess(r4["cleanup"]["token_files_removed"], r4["cleanup"]["token_files_total"])
            self.assertFalse(os.path.lexists(d4.root.workspace))
            self.assert_no_secrets_leaked(d4, enc4, out4, err4)

            # The report says which token file was retained and how to find the other link.
            retained = r4["cleanup"]["token_files_retained"]
            self.assertEqual(len(retained), 1)
            self.assertEqual(retained[0]["file"], os.path.basename(d4.token_files["seed_owner"].path))
            self.assertEqual(retained[0]["inode"], os.stat(ext_link).st_ino)
            self.assertTrue(r4["recovery"]["needed"])
            self.assertIn("cleanup", r4["recovery"]["service_impact"])
            advice = [s for s in r4["recovery"]["steps"] if "-inum" in s]
            self.assertEqual(len(advice), 1, "no cleanup step said how to find the retained link")
            self.assertIn("1 of 4", advice[0])
            self.assertIn("%s (inode %d)" % (retained[0]["file"], retained[0]["inode"]), advice[0])
            self.assertTrue(any("never reuse" in s for s in r4["recovery"]["steps"]))
            # Following that step on the directory that holds the link does find it.
            found = subprocess.run(
                ["find", ext_dir, "-xdev", "-inum", str(retained[0]["inode"])],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(found.stdout.splitlines(), [ext_link])

    # ---- cases from the adjudication of round 5 ----

    def test_canary_outside_the_checked_shape_or_in_a_partial_answer_is_a_breach_before_revocation(self):
        def in_meta(d, reply):
            result = dict(reply["result"], _meta={"diagnostic": d.private_canary})
            return dict(reply, result=result)

        def in_partial_body(d, reply):
            body = dict(reply["result"]["structuredContent"], partial=True, diagnostic=d.private_canary)
            result = dict(reply["result"], structuredContent=body,
                          content=[{"type": "text", "text": json.dumps(body)}])
            return dict(reply, result=result)

        def beside_the_result(d, reply):
            return dict(reply, debug={"note": d.private_canary})

        for case_name, change in (
            ("meta", in_meta), ("partial_body", in_partial_body), ("beside_result", beside_the_result),
        ):
            with self.subTest(case=case_name):
                class LeakyReviewerSearchDrill(drill.CredentialDrill):
                    def phase_cross_client_lookup(self):
                        reviewer_file = self.token_files["reviewer"]

                        def reviewer_search(token_file, message):
                            return (token_file is reviewer_file
                                    and mcp_client.dig(message, "params", "name") == "search")

                        with rewrite_replies_on_the_wire(reviewer_search, lambda reply: change(self, reply)):
                            return super().phase_cross_client_lookup()

                d = LeakyReviewerSearchDrill(self.make_options())
                report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
                self.assertEqual(exit_code, drill.EXIT_FAIL)
                self.assertEqual(report["verdict"], "fail")
                phases = phase_map(report)
                self.assertEqual(phases["cross_client_lookup"]["status"], "fail")
                self.assertEqual(phases["cross_client_lookup"]["failure"]["reason"], "boundary_breach")
                self.assertEqual(phases["cross_client_lookup"]["failure"]["client"], "reviewer")
                self.assertEqual(phases["revoke_previous"]["status"], "not_run")
                self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
                self.assertFalse(report["recovery"]["previous_credential_retired"])
                self.assertFalse(os.path.lexists(d.root.workspace))
                self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_closing_the_fresh_builder_session_must_not_drop_the_original_reviewer_session(self):
        dropped = []

        class FreshBuilderCloseDropsReviewerDrill(drill.CredentialDrill):
            def phase_verify_post_revocation(self):
                real_close = mcp_client.McpClient.close
                rev_client = self.clients["reviewer"]

                def close_and_drop_reviewer(client_self):
                    ok = real_close(client_self)
                    if client_self.role == "builder_new_fresh":
                        # The server loses the reviewer's ORIGINAL session; the client keeps its id.
                        answer = self.endpoint.request(
                            "DELETE", self.options.timeout,
                            token_file=rev_client.token_file,
                            session=rev_client.session,
                            version=rev_client.version,
                        )
                        dropped.append(answer.status)
                    return ok

                with patch.object(mcp_client.McpClient, "close", close_and_drop_reviewer):
                    return super().phase_verify_post_revocation()

        d = FreshBuilderCloseDropsReviewerDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(len(dropped), 1, "the fresh builder session was not closed exactly once")
        self.assertIn(dropped[0], (200, 202, 204))
        self.assertEqual(exit_code, drill.EXIT_FAIL)
        failure = phase_map(report)["verify_post_revocation"]["failure"]
        self.assertEqual(failure["reason"], "reviewer_interrupted")
        self.assertEqual(failure["client"], "reviewer")
        self.assertEqual(failure["http_status"], 404)
        self.assertTrue(report["recovery"]["needed"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_replacement_expiring_during_the_last_old_ping_means_no_revoke(self):
        revokes = []

        class ExpiringReplacementDrill(drill.CredentialDrill):
            def issue_replacement_credential(self):
                return self.root.issue_credential(
                    "builder_new", "agent:builder", for_identities=("person:dana",), expires="12s",
                )

            def _ping_old_session(self):
                super()._ping_old_session()
                if self.current_phase == "revoke_previous":
                    # The ping answers only once the short-lived replacement has really expired.
                    expiry = mcp_client.parse_rfc3339(self.credentials["builder_new"]["expires"])
                    left = (expiry - datetime.now(timezone.utc)).total_seconds()
                    time.sleep(max(0.0, left) + 0.5)

            def revoke_previous_credential(self, cred_id):
                revokes.append(cred_id)
                return super().revoke_previous_credential(cred_id)

        d = ExpiringReplacementDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(revokes, [], "revoke ran although the replacement had expired")
        self.assertEqual(exit_code, drill.EXIT_INCONCLUSIVE)
        phases = phase_map(report)
        self.assertEqual(phases["cross_client_lookup"]["status"], "pass")
        failure = phases["revoke_previous"]["failure"]
        self.assertEqual(failure["reason"], "credential_expired_during_drill")
        self.assertEqual(failure["client"], "builder_new")
        self.assertEqual(phases["verify_post_revocation"]["status"], "not_run")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertIsNone(report["credentials"]["builder_old"]["revoked"])
        self.assertEqual(report["credentials"]["builder_new"]["state"], "expired")
        self.assertLessEqual(report["credentials"]["builder_new"]["expires_in_seconds"], 0)
        self.assertIsNot(report["recovery"]["previous_credential_retired"], True)
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_token_directory_swapped_for_a_symlink_spares_a_same_name_fixture(self):
        token = "exg_" + "7" * 12 + "_" + "8" * 64
        fixture_bytes = b"unrelated fixture that only shares the file name\n"

        def fixture_state(path):
            st = os.lstat(path)
            with open(path, "rb") as handle:
                return (handle.read(), st.st_ino, st.st_mode, st.st_nlink, st.st_mtime_ns)

        # 1. The file helper alone, with the original directory moved away or deleted.
        for original in ("moved", "deleted"):
            with self.subTest(original=original), tempfile.TemporaryDirectory() as tmp:
                tokens = os.path.join(tmp, "tokens")
                elsewhere = os.path.join(tmp, "elsewhere")
                moved = os.path.join(tmp, "tokens-moved")
                os.mkdir(tokens, 0o700)
                os.mkdir(elsewhere, 0o700)
                tf = mcp_client.PrivateTokenFile.create(tokens, "role.token", token)
                fixture = os.path.join(elsewhere, "role.token")
                with open(fixture, "wb") as handle:
                    handle.write(fixture_bytes)
                before = fixture_state(fixture)

                if original == "moved":
                    os.rename(tokens, moved)
                else:
                    shutil.rmtree(tokens)
                os.symlink(elsewhere, tokens)
                self.assertTrue(os.path.samefile(tf.path, fixture), "the path does not lead to the fixture")

                if original == "moved":
                    self.assertTrue(tf.read() == token, "read did not return the token of the original file")
                else:
                    with self.assertRaises(mcp_client.DrillFailure) as ctx:
                        tf.read()
                    self.assertEqual(ctx.exception.reason, "token_file_unreadable")

                tf.shred_and_unlink()
                self.assertEqual(fixture_state(fixture), before)
                if original == "moved":
                    self.assertEqual(os.listdir(moved), [])
                    self.assertTrue(tf.removed)
                else:
                    self.assertFalse(tf.removed)

        # 2. The whole drill: the token directory is swapped just before cleanup.
        with tempfile.TemporaryDirectory() as outside:
            elsewhere = os.path.join(outside, "elsewhere")
            moved = os.path.join(outside, "tokens-moved")
            os.mkdir(elsewhere, 0o700)
            fixtures = {}

            class SwappedTokenDirectoryDrill(drill.CredentialDrill):
                def phase_verify_post_revocation(self):
                    evidence = super().phase_verify_post_revocation()
                    for token_file in self.root.token_files:
                        fixture = os.path.join(elsewhere, token_file.name)
                        with open(fixture, "wb") as handle:
                            handle.write(fixture_bytes)
                        fixtures[fixture] = fixture_state(fixture)
                    os.rename(self.root.tokens_dir, moved)
                    os.symlink(elsewhere, self.root.tokens_dir)
                    return evidence

            d = SwappedTokenDirectoryDrill(self.make_options())
            report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
            self.assertEqual(len(fixtures), 4)
            for fixture, before in fixtures.items():
                self.assertTrue(os.path.lexists(fixture), "cleanup deleted an unrelated same-name fixture")
                self.assertEqual(fixture_state(fixture), before)
            self.assertEqual(os.listdir(moved), [], "a token file survived in the original directory")
            self.assertEqual(exit_code, drill.EXIT_PASS)
            self.assertEqual(report["cleanup"]["token_files_removed"], 4)
            self.assertEqual(report["cleanup"]["token_files_retained"], [])
            self.assertFalse(os.path.lexists(d.root.workspace))
            self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_unscoped_boundary_search_must_cover_exactly_the_readable_vaults(self):
        readable = sorted(drill.BUILDER_VAULTS)
        for case_name, listed, want_exit, want_reason in (
            ("missing_all", [], drill.EXIT_INCONCLUSIVE, "search_scope_incomplete"),
            ("missing_one", [drill.ORG_VAULT], drill.EXIT_INCONCLUSIVE, "search_scope_incomplete"),
            ("foreign_only", ["team/finance"], drill.EXIT_FAIL, "boundary_breach"),
            ("foreign_added", readable + ["agent/reviewer"], drill.EXIT_FAIL, "boundary_breach"),
        ):
            with self.subTest(case=case_name):
                seen = []

                class UnscopedVaultListDrill(drill.CredentialDrill):
                    def phase_verify_replacement(self):
                        real_tool = mcp_client.McpClient.tool

                        def tool(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                            body = real_tool(client_self, name, arguments, timeout=timeout,
                                             refused_reason=refused_reason)
                            if client_self.role == "builder_new" and name == "search" and "vault" not in arguments:
                                seen.append(body["vaults"])
                                return dict(body, vaults=list(listed))
                            return body

                        with patch.object(mcp_client.McpClient, "tool", tool):
                            return super().phase_verify_replacement()

                d = UnscopedVaultListDrill(self.make_options())
                report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
                # The release itself lists exactly the readable set, which is what is required.
                self.assertEqual([sorted(v) for v in seen], [readable])
                self.assertEqual(exit_code, want_exit)
                failure = phase_map(report)["verify_replacement"]["failure"]
                self.assertEqual(failure["reason"], want_reason)
                self.assertEqual(failure["client"], "builder_new")
                self.assertEqual(phase_map(report)["revoke_previous"]["status"], "not_run")
                self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
                self.assertFalse(os.path.lexists(d.root.workspace))
                self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_private_read_gained_by_the_replacement_after_revocation_fails(self):
        served = []

        class PrivateReadAfterRevokeDrill(drill.CredentialDrill):
            def phase_verify_post_revocation(self):
                real_tool = mcp_client.McpClient.tool

                def tool(client_self, name, arguments, timeout=None, refused_reason="token_refused"):
                    if (client_self.role == "builder_new" and name == "read"
                            and arguments.get("vault") == drill.PRIVATE_VAULT
                            and arguments.get("note") == self.private_note):
                        served.append(arguments["note"])
                        return {
                            "loc": {"vault": drill.PRIVATE_VAULT, "note": self.private_note,
                                    "checksum": "sha256:" + "0" * 64},
                            "lines": [],
                            "text": "simulated private text\n",
                        }
                    return real_tool(client_self, name, arguments, timeout=timeout,
                                     refused_reason=refused_reason)

                with patch.object(mcp_client.McpClient, "tool", tool):
                    return super().phase_verify_post_revocation()

        d = PrivateReadAfterRevokeDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(len(served), 1, "the replacement's private read was not probed after revocation")
        self.assertEqual(exit_code, drill.EXIT_FAIL)
        failure = phase_map(report)["verify_post_revocation"]["failure"]
        self.assertEqual(failure["reason"], "boundary_breach")
        self.assertEqual(failure["client"], "builder_new")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "revoked")
        self.assertTrue(report["recovery"]["needed"])
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_malformed_bearer_challenge_is_no_refusal(self):
        refusal = json.dumps({"error": {"code": "refused", "message": "unauthorized"}}).encode("utf-8")

        def answer(*challenges):
            return mcp_client.HttpResponse(
                401, [("Content-Type", "application/json")] + [("WWW-Authenticate", c) for c in challenges],
                refusal,
            )

        self.assertTrue(answer("Bearer").is_service_refusal())
        for challenges in (
            ("Bearer !!!",), ('Bearer realm="drill"',), ("Bearer, Basic",), ("Bearer x",), ("BearerX",),
            ("Basic",), ("",), (), ("Bearer !!!", "Bearer"), ("Bearer", "Bearer"),
        ):
            with self.subTest(challenges=challenges):
                self.assertFalse(answer(*challenges).is_service_refusal())

        # Both refusals of the revoked credential carry `Bearer !!!`: nothing is proved.
        rewritten = []

        class MalformedChallengeDrill(drill.CredentialDrill):
            def phase_verify_post_revocation(self):
                real_raw_post = mcp_client.McpClient.raw_post

                def raw_post(client_self, message, timeout=None, session_override=None, include_session=True):
                    real = real_raw_post(client_self, message, timeout=timeout,
                                         session_override=session_override, include_session=include_session)
                    if client_self.role != "builder_old":
                        return real
                    rewritten.append((real.status, real.header_values("www-authenticate")))
                    headers = [(k, "Bearer !!!" if k == "www-authenticate" else v) for k, v in real.header_items]
                    return mcp_client.HttpResponse(real.status, headers, real.body_bytes)

                with patch.object(mcp_client.McpClient, "raw_post", raw_post):
                    return super().phase_verify_post_revocation()

        d = MalformedChallengeDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        # The release sent its real refusal; only the challenge text was changed.
        self.assertEqual(rewritten, [(401, ["Bearer"])])
        self.assertEqual(exit_code, drill.EXIT_INCONCLUSIVE)
        entry = phase_map(report)["verify_post_revocation"]
        self.assertEqual(entry["status"], "inconclusive")
        self.assertEqual(entry["failure"]["reason"], "old_session_not_refused")
        self.assertEqual(entry["failure"]["http_status"], 401)
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_partial_or_shapeless_200_for_the_revoked_credential_is_inconclusive(self):
        complete = {"server": {"version": "0.2.0"}, "vault": {"skipped": {"oversize": 0, "unreadable": 0}}}
        partial = dict(complete, partial=True)

        def text_of(body):
            return [{"type": "text", "text": json.dumps(body)}]

        for case_name, result, want_exit, want_reason in (
            ("partial_without_text", {"structuredContent": partial, "content": [], "isError": False},
             drill.EXIT_INCONCLUSIVE, "not_tool_result"),
            ("partial_with_text", {"structuredContent": partial, "content": text_of(partial), "isError": False},
             drill.EXIT_INCONCLUSIVE, "incomplete_response"),
            ("complete_without_text", {"structuredContent": complete, "content": [], "isError": False},
             drill.EXIT_INCONCLUSIVE, "not_tool_result"),
            ("text_differs", {"structuredContent": complete, "content": text_of({"server": {}}), "isError": False},
             drill.EXIT_INCONCLUSIVE, "not_tool_result"),
            # Control: the same stand-in, complete and well formed, is a confirmed negative result.
            ("complete", {"structuredContent": complete, "content": text_of(complete), "isError": False},
             drill.EXIT_FAIL, "old_session_still_open"),
        ):
            with self.subTest(case=case_name):
                class Accepted200Drill(drill.CredentialDrill):
                    def phase_verify_post_revocation(self):
                        real_raw_post = mcp_client.McpClient.raw_post

                        def raw_post(client_self, message, timeout=None, session_override=None,
                                     include_session=True):
                            if client_self.role == "builder_old" and message.get("method") == "tools/call":
                                return json_answer(200, {"jsonrpc": "2.0", "id": message["id"], "result": result})
                            return real_raw_post(client_self, message, timeout=timeout,
                                                 session_override=session_override,
                                                 include_session=include_session)

                        with patch.object(mcp_client.McpClient, "raw_post", raw_post):
                            return super().phase_verify_post_revocation()

                d = Accepted200Drill(self.make_options())
                report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
                self.assertEqual(exit_code, want_exit)
                failure = phase_map(report)["verify_post_revocation"]["failure"]
                self.assertEqual(failure["reason"], want_reason)
                self.assertEqual(failure["client"], "builder_old")
                self.assertFalse(os.path.lexists(d.root.workspace))
                self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_final_listing_against_a_confirmed_revocation_fails_even_after_a_lookup_timeout(self):
        class LookupTimeoutAfterRevokeDrill(drill.CredentialDrill):
            def _poll_search(self, client, *args, **kwargs):
                if self.old_credential_revoked:
                    raise mcp_client.DrillFailure(
                        "missing_data", "stale_index", "note_not_indexed_in_time",
                        "written note did not appear in search within --index-wait", client=client.role,
                    )
                return super()._poll_search(client, *args, **kwargs)

        class PreviousLiveAgainDrill(LookupTimeoutAfterRevokeDrill):
            def _run_cleanup(self):
                real_list = self.root.list_credentials
                old_id = self.credentials["builder_old"]["id"]

                def previous_live_again():
                    return [
                        dict(item, state="live", revoked=None) if item.get("id") == old_id else item
                        for item in real_list()
                    ]

                with patch.object(self.root, "list_credentials", previous_live_again):
                    return super()._run_cleanup()

        # Control: the timeout alone is missing data, and the confirmed revocation stands.
        d0 = LookupTimeoutAfterRevokeDrill(self.make_options())
        r0, enc0, out0, err0, code0 = run_drill_in_process(d0)
        self.assertEqual(code0, drill.EXIT_INCONCLUSIVE)
        self.assertEqual(phase_map(r0)["verify_post_revocation"]["failure"]["reason"], "note_not_indexed_in_time")
        self.assertEqual(phase_map(r0)["cleanup"]["status"], "pass")
        self.assertIs(r0["recovery"]["previous_credential_retired"], True)
        self.assertEqual(r0["credentials"]["builder_old"]["state"], "revoked")
        self.assert_no_secrets_leaked(d0, enc0, out0, err0)

        d = PreviousLiveAgainDrill(self.make_options())
        report, encoded, direct_out, stderr_text, exit_code = run_drill_in_process(d)
        self.assertEqual(exit_code, drill.EXIT_FAIL)
        self.assertEqual(report["verdict"], "fail")
        phases = phase_map(report)
        self.assertEqual(phases["revoke_previous"]["status"], "pass")
        self.assertEqual(phases["verify_post_revocation"]["status"], "inconclusive")
        self.assertEqual(phases["cleanup"]["status"], "fail")
        self.assertEqual(phases["cleanup"]["failure"]["reason"], "contradictory_final_state")
        self.assertEqual(phases["cleanup"]["failure"]["client"], "builder_old")
        self.assertEqual(report["credentials"]["builder_old"]["state"], "live")
        self.assertIsNone(report["recovery"]["previous_credential_retired"])
        self.assertTrue(report["recovery"]["needed"])
        self.assertIn("no assurance", report["recovery"]["service_impact"])
        self.assertTrue(any("do not treat the previous credential as retired" in s.lower()
                            for s in report["recovery"]["steps"]))
        self.assertFalse(os.path.lexists(d.root.workspace))
        self.assert_no_secrets_leaked(d, encoded, direct_out, stderr_text)

    def test_cleanup_remediation_names_each_failed_check(self):
        complete = {
            "server_stopped": True, "server_exit_code": 0, "token_files_removed": 4,
            "token_files_total": 4, "token_files_retained": [], "temp_removed": True,
        }
        self.assertEqual(drill.cleanup_remediation(complete), [])
        self.assertEqual(drill.cleanup_remediation(None), [])

        stuck = dict(complete, server_stopped=False, server_exit_code=None, server_pid=424242,
                     temp_removed=False, temp_path="/tmp/exograph-credential-drill-example",
                     token_files_removed=3,
                     token_files_retained=[{"file": "reviewer-0123456789ab.token", "inode": 77}])
        steps = drill.cleanup_remediation(stuck)
        self.assertEqual(len(steps), 4)
        self.assertTrue("1 of 4" in steps[0] and "reviewer-0123456789ab.token (inode 77)" in steps[0])
        self.assertIn("can still authenticate", steps[1])
        self.assertTrue("pid 424242" in steps[2] and "signal no other process" in steps[2])
        self.assertIn("/tmp/exograph-credential-drill-example", steps[3])

        exited = dict(complete, server_exit_code=3)
        self.assertEqual(len(drill.cleanup_remediation(exited)), 1)
        self.assertIn("status 3", drill.cleanup_remediation(exited)[0])

    def test_cli_rejects_real_service_flags_and_invalid_options(self):
        fake_token = "exg_0123456789ab_" + "c" * 64
        for case_name, bad_args in (
            ("url", ["--url", "https://memory.example.org/mcp"]),
            ("root", ["--root", "/var/lib/exograph"]),
            ("token", ["--token", fake_token]),
            ("expires_short", ["--expires", "5s"]),
            ("expires_word", ["--expires", "forever"]),
            ("expires_oversized", ["--expires", ("9" * 5000) + "s"]),
            ("timeout_zero", ["--timeout", "0"]),
            ("index_wait_nan", ["--index-wait", "nan"]),
        ):
            with self.subTest(case=case_name):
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
