"""Run the command against a disposable hosted Exograph behind the smoke test's TLS proxy."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples/hosted-smoke"))
import test_smoke  # noqa: E402

POLICY = {
    "organisation": "smoke",
    "chain": ["person:ben", "agent:smoke-reader"],
    "required_reads": ["team/smoke"],
    "allowed_writes": [],
}


class Audit(test_smoke.Case):
    def setUp(self):
        super().setUp()
        self.service = test_smoke.LocalRoot(test_smoke.BINARY)
        self.addCleanup(self.service.remove)
        upstream, tokens = self.service.start()
        self.token = tokens["B"]
        self.proxy = test_smoke.Proxy(self.pair, upstream)
        self.addCleanup(self.proxy.server_close)
        self.addCleanup(self.proxy.shutdown)
        self.policy = Path(self.temporary, "policy.json")
        self.policy.write_text(json.dumps(POLICY))

    def audit(self, code, *, adapter="read-only", token="env:WORKER", interrupt=False, **changes):
        if changes:
            self.policy.write_text(json.dumps(dict(POLICY, **changes)))
        if interrupt:
            release = threading.Event()

            def hold_status(seen):
                if seen["tool"] == "status":
                    release.wait(10)
                    return "hang up"

            self.proxy.answer = hold_status
        with subprocess.Popen(
            [sys.executable, "-B", HERE / "audit.py", "--policy", self.policy,
             "--adapter", adapter, "--url", self.proxy.url, "--ca-file", self.certificate,
             "--token", token],
            env=dict(self.service.env, WORKER=self.token), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        ) as run:
            try:
                if interrupt:
                    test_smoke.wait_for(lambda: self.proxy.tools("status"))
                    run.send_signal(signal.SIGINT)
                out, err = run.communicate(timeout=45)
            finally:
                if interrupt:
                    release.set()
                if run.poll() is None:
                    run.kill()
        output = out + err
        private = [self.token, "exg_", self.proxy.url, self.temporary, self.service.folder,
                   "person:", "agent:", "team/", "smoke", test_smoke.CANARY]
        private.extend(s["session"] for s in self.proxy.seen if s["session"])
        self.assertFalse(any(secret in output for secret in private), "private data in output")
        self.assertEqual(run.returncode, code, output)
        self.assertEqual(err, "")
        # Includes failures. Never send a policy vault to the service or probe a write.
        self.assertTrue(all(s["tool"] == "status" and s["arguments"] == {}
                            for s in self.proxy.seen if s["method"] == "tools/call"))
        report = json.loads(out)
        self.assertEqual(report["result"], ("match", "mismatch", "invalid_input", "unverified")[code])
        return report

    def test_interruption_is_redacted(self):
        self.assertIn("interrupted", self.audit(3, interrupt=True)["warnings"])

    def test_reader_credential_can_write(self):
        report = self.audit(1)
        self.assertEqual(report["adapter_intent"], "read-only")
        self.assertEqual(report["adapter_enforcement"], "unverified")
        self.assertEqual(report["identity_trust"], "credential")
        self.assertEqual(report["missing_reads"], [])
        self.assertEqual(report["writable_reads"], [1])
        self.assertEqual(report["unexpected_writes"], 3)
        self.assertIn("unexpected_write_access", report["warnings"])
        self.assertEqual(len(self.proxy.tools("status")), 1)
        self.assertTrue(any(s["http"] == "DELETE" for s in self.proxy.seen))

    def test_wrong_team_and_writes_elsewhere(self):
        report = self.audit(1, required_reads=["team/other"], allowed_writes=["org", "person/ben"])
        self.assertEqual(report["missing_reads"], [1])
        self.assertEqual(report["unexpected_writes"], 1)
        self.assertIn("missing_read_access", report["warnings"])

    def test_credential_limited_to_reading_owned_agent_vaults(self):
        config = Path(self.service.root, "exograph.toml")
        agent = "[agents.smoke-reader]"
        config.write_text(config.read_text().replace(agent, agent + '\nceiling = ["agent"]'))
        report = self.audit(0, required_reads=["agent/smoke-reader"])
        self.assertEqual(report["write_count"], 0)
        self.assertEqual(report["warnings"], [])

    def test_permitted_writes_and_private_file(self):
        path = Path(self.temporary, "secret")
        path.touch(mode=0o600)
        path.write_text(self.token)
        allowed = ["team/smoke", "org", "person/ben"]
        report = self.audit(0, token="file:" + str(path), allowed_writes=allowed, adapter="read-write")
        self.assertEqual(report["unexpected_writes"], 0)
        self.assertEqual(report["warnings"], [])
        report = self.audit(0, adapter="read-only", allowed_writes=allowed)
        self.assertEqual(report["warnings"], ["credential_writable_despite_adapter_intent"])
        path.chmod(0o644)
        self.audit(2, token="file:" + str(path))

    def test_revoked_is_unknown(self):
        subprocess.run([test_smoke.BINARY, "credential", "revoke", "--root", self.service.root,
                        self.token.split("_")[1]], env=self.service.env, capture_output=True, check=True)
        report = self.audit(3)
        self.assertIn("token_refused", report["warnings"])
        self.assertIsNone(report["unexpected_writes"])
        self.assertIsNone(report["missing_reads"])

    def test_local_status_is_not_credential_evidence(self):
        local = subprocess.check_output(
            [test_smoke.BINARY, "call", "--root", self.service.root, "--as", POLICY["chain"][1],
             "--for", POLICY["chain"][0], "status", "{}"], env=self.service.env)

        def substitute(seen, body):
            if seen["tool"] == "status":
                body.update(json.loads(local))

        self.proxy.change = substitute
        report = self.audit(3)
        self.assertEqual(report["identity_trust"], "local")
        self.assertIn("unverified_identity", report["warnings"])
        self.assertIsNone(report["unexpected_writes"])

    def test_another_organisation_or_identity(self):
        for change in ({"organisation": "other"}, {"chain": ["person:ben"]}):
            report = self.audit(1, **change)
            self.assertIn("identity_mismatch", report["warnings"])
            self.assertIsNone(report["missing_reads"])

    def test_incomplete_or_malformed_data_never_passes(self):
        def altered_status(edit):
            def change(seen, body):
                if seen["tool"] == "status":
                    edit(body, body["server"])

            self.proxy.change = change
            return self.audit(3)

        for edit in (lambda b, s: b.update(cut=True), lambda b, s: s.update(cut=True),
                     lambda b, s: s.update(config_error=test_smoke.CANARY),
                     lambda b, s: s.pop("chain"), lambda b, s: s.pop("identity_trust"),
                     lambda b, s: s.update(write_vaults=[{}]), lambda b, s: s.pop("write_vaults"),
                     lambda b, s: s.update(vaults=[])):
            report = altered_status(edit)
            self.assertIsNone(report["unexpected_writes"])
        report = altered_status(lambda b, s: s.pop("vaults"))
        self.assertIsNone(report["missing_reads"])
        self.assertEqual(report["unexpected_writes"], 3)

    def test_no_token_on_redirect(self):
        self.proxy.answer = lambda _: (302, {"Location": self.proxy.url}, test_smoke.CANARY.encode())
        self.audit(3)
        self.assertEqual(len(self.proxy.seen), 1)
        self.assertFalse(self.proxy.seen[0]["token"])

    def test_cleanup_failure_keeps_the_warning(self):
        self.proxy.answer = lambda seen: test_smoke.refused(403) if seen["http"] == "DELETE" else None
        report = self.audit(3)
        self.assertIn("session_cleanup_failed", report["warnings"])
        self.assertIn("unexpected_write_access", report["warnings"])

    def test_bad_inputs_never_connect(self):
        self.assertIn("usage", self.audit(2, token=self.token)["warnings"])
        self.assertIn("usage", self.audit(2, adapter=self.token)["warnings"])
        self.assertIn("invalid_policy", self.audit(2, allowed_writes=None)["warnings"])
        self.assertIn("invalid_policy", self.audit(2, required_reads=["team/*"])["warnings"])
        self.policy.write_text('{"allowed_writes": [],' + json.dumps(POLICY)[1:])
        self.assertIn("invalid_policy", self.audit(2)["warnings"])
        self.assertFalse(self.proxy.seen)


if __name__ == "__main__":
    unittest.main()
