"""Run the command against a disposable hosted Exograph behind the smoke test's TLS proxy."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import audit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples/hosted-smoke"))
import test_smoke  # noqa: E402

POLICY = {
    "organisation": "smoke",
    "chain": ["person:ben", "agent:smoke-reader"],
    "required_reads": ["team/smoke"],
    "allowed_writes": [],
}
NO_DRIFT = {
    "new_writes": 0, "removed_writes": 0, "new_writes_outside_policy": 0,
    "new_allowed_writes": [], "new_writable_reads": [],
    "lost_required_reads": [], "lost_current_reads": [],
    "added_reads": 0, "removed_reads": 0, "policy_changes": {},
}


class Audit(test_smoke.Case):
    def setUp(self):
        super().setUp()
        self.service = test_smoke.LocalRoot(test_smoke.BINARY)
        self.addCleanup(self.service.remove)
        upstream, tokens = self.service.start()
        self.token, self.other = tokens["B"], tokens["A"]
        self.proxy = test_smoke.Proxy(self.pair, upstream)
        self.addCleanup(self.proxy.server_close)
        self.addCleanup(self.proxy.shutdown)
        self.policy = Path(self.temporary, "policy.json")
        self.policy.write_text(json.dumps(POLICY))
        self.before = Path(self.temporary, "before.json")
        self.after = Path(self.temporary, "after.json")

    def audit(self, code, *, adapter="read-only", token="env:WORKER", interrupt=False,
              save=None, **changes):
        if changes:
            self.policy.write_text(json.dumps(dict(POLICY, **changes)))
        args = ["--policy", self.policy, "--adapter", adapter, "--url", self.proxy.url,
                "--ca-file", self.certificate, "--token", token]
        if save:
            args.extend(["--save-observation", save])
        return self.command(code, args, interrupt)

    def compare(self, code, *extra):
        seen = len(self.proxy.seen)
        report = self.command(code, ["--compare", self.before, self.after, *extra])
        self.assertEqual(len(self.proxy.seen), seen)
        return report

    def command(self, code, args, interrupt=False):
        if interrupt:
            release = threading.Event()

            def hold_status(seen):
                if seen["tool"] == "status":
                    release.wait(10)
                    return "hang up"

            self.proxy.answer = hold_status
        with subprocess.Popen(
            [sys.executable, "-B", HERE / "audit.py", *args],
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
                   "person:", "agent:", "team/", "person/", "agent/", "smoke", test_smoke.CANARY]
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

    def test_grant_and_removal(self):
        config = Path(self.service.root, "exograph.toml")
        original = config.read_text()
        agent = "[agents.smoke-reader]"
        limited = original.replace(agent, agent + '\nceiling = ["agent"]')
        policy = dict(required_reads=["agent/smoke-reader", "team/smoke"],
                      allowed_writes=["team/smoke", "org", "person/ben"])
        config.write_text(limited)
        self.audit(1, save=self.before, **policy)
        config.write_text(original)
        self.audit(0, save=self.after, **policy)
        grant = self.compare(1)["drift"]
        self.assertEqual(grant["new_writes"], 3)
        self.assertEqual(grant["new_writable_reads"], [2])
        self.assertEqual(grant["new_allowed_writes"], [1, 2, 3])
        self.assertEqual(grant["new_writes_outside_policy"], 0)
        self.assertEqual(grant["lost_required_reads"], [])
        self.assertEqual(grant["policy_changes"], {})

        self.after.replace(self.before)
        config.write_text(limited)
        self.audit(1, save=self.after)
        removal = self.compare(1)["drift"]
        self.assertEqual(removal["new_writes"], 0)
        self.assertEqual(removal["lost_required_reads"], [2])
        self.assertEqual(removal["lost_current_reads"], [2])
        self.assertEqual(removal["removed_writes"], 3)
        self.assertEqual(removal["policy_changes"], {})

    def test_policy_only_and_unchanged(self):
        self.audit(1, save=self.before)
        self.audit(0, save=self.after, allowed_writes=["team/smoke", "org", "person/ben"],
                   required_reads=["org", "team/smoke"], adapter="read-write")
        drift = self.compare(1)["drift"]
        self.assertEqual(drift["new_writes"], 0)
        self.assertEqual(drift["new_allowed_writes"], [])
        self.assertEqual(drift["lost_required_reads"], [])
        self.assertEqual(drift["policy_changes"], {
            "required_reads": {"added": [1], "removed": []},
            "allowed_writes": {"added": [1, 2, 3], "removed": []},
            "adapter_intent": True,
        })
        self.after.replace(self.before)
        self.token = self.service.issue(test_smoke.CHAINS["B"])
        self.audit(0, save=self.after, adapter="read-write")
        self.assertEqual(self.compare(0)["drift"]["policy_changes"], {})
        self.compare(2, "--token", "env:WORKER")
        self.compare(2, "--compare", self.before, self.after)

    def test_adapter_only(self):
        self.audit(0, save=self.before, allowed_writes=["team/smoke", "org", "person/ben"])
        self.audit(0, save=self.after, adapter="read-write")
        self.assertEqual(self.compare(1)["drift"], dict(NO_DRIFT, policy_changes={"adapter_intent": True}))

    def test_same_count_replacement_and_changed_requirements(self):
        self.audit(1, save=self.before)
        config = Path(self.service.root, "exograph.toml")
        ben = '[people.ben]\nteams = ["smoke"]'
        config.write_text(config.read_text().replace(ben, '[people.ben]\nteams = ["other"]'))
        self.audit(1, save=self.after, required_reads=["team/other", "team/absent"])
        report = self.compare(1)
        self.assertEqual(report["write_count"], 3)
        self.assertEqual(report["missing_reads"], [2])
        drift = report["drift"]
        self.assertEqual(drift["new_writes"], 1)
        self.assertEqual(drift["new_writes_outside_policy"], 1)
        self.assertEqual(drift["removed_writes"], 1)
        self.assertEqual(drift["lost_required_reads"], [1])
        self.assertEqual(drift["lost_current_reads"], [])
        self.assertEqual(drift["policy_changes"]["required_reads"], {"added": [1, 2], "removed": [1]})

    def test_incompatible_reviews_withhold_reach(self):
        def refused(reason):
            report = self.compare(3)
            self.assertEqual(report["warnings"], [reason])
            self.assertIsNone(report["drift"])
            self.assertIsNone(report["write_count"])
            self.after.unlink()

        scope = ["org", "team/smoke"]
        self.audit(1, save=self.before, required_reads=scope, allowed_writes=scope)
        for field in ("required_reads", "allowed_writes"):
            self.audit(1, save=self.after, **{field: ["team/smoke", "team/new", "org"]})
            refused("reordered_scope")
        self.token = self.other
        self.audit(1, save=self.after, chain=["person:ada", "agent:smoke-writer"])
        refused("identity_mismatch")
        self.token = self.service.issue(test_smoke.CHAINS["B"])
        self.after.write_bytes(self.before.read_bytes())
        self.after.chmod(0o600)
        refused("same_observation")
        self.proxy = test_smoke.Proxy(self.pair, self.proxy.upstream)
        self.addCleanup(self.proxy.server_close)
        self.addCleanup(self.proxy.shutdown)
        self.audit(1, save=self.after, required_reads=scope, allowed_writes=scope)
        refused("endpoint_mismatch")

    def test_changed_organisation_behind_the_same_url(self):
        self.audit(1, save=self.before)
        # Contract 7.4 requires a restart for an organisation change.
        self.service.process.terminate()
        self.assertEqual(self.service.process.wait(timeout=45), 0)
        config = Path(self.service.root, "exograph.toml")
        config.write_text(config.read_text().replace('organisation = "smoke"', 'organisation = "other"'))
        self.token = self.service.issue(test_smoke.CHAINS["B"])
        self.proxy.upstream = self.service.serve()
        self.assertTrue(self.audit(1, save=self.after, organisation="other")["observation_saved"])
        report = self.compare(3)
        self.assertEqual(report["warnings"], ["identity_mismatch"])
        self.assertIsNone(report["drift"])
        self.assertIsNone(report["write_count"])

    def test_private_observations_and_invalid_evidence(self):
        self.assertTrue(self.audit(1, save=self.before)["observation_saved"])
        self.assertEqual(self.before.stat().st_mode & 0o777, 0o600)
        original = self.before.read_text()
        self.assertNotIn("exg_", original)
        for request in self.proxy.seen:
            if request["session"]:
                self.assertNotIn(request["session"], original)
        self.assertFalse(self.audit(2, save=self.before)["observation_saved"])
        self.assertEqual(self.before.read_text(), original)
        self.audit(1, save=self.after)
        unchanged = self.compare(1)
        self.assertEqual(unchanged["unexpected_writes"], 3)
        self.assertEqual(unchanged["drift"], NO_DRIFT)
        self.after.chmod(0o644)
        self.assertIsNone(self.compare(3)["drift"])
        self.after.chmod(0o600)
        valid = self.after.read_text()
        for edit in (lambda o: o.pop("policy"), lambda o: o["server"].pop("vaults"),
                     lambda o: o["server"].pop("write_vaults"),
                     lambda o: o["server"].update(identity_trust="local"),
                     lambda o: o["server"].update(vaults=[]),
                     lambda o: o["server"].update(principal="other"),
                     lambda o: o["server"].update(cut=True),
                     lambda o: o["policy"].update(required_reads=["org", "org"])):
            obs = json.loads(valid)
            edit(obs)
            self.after.write_text(json.dumps(obs))
            self.assertIsNone(self.compare(3)["drift"])
        self.after.write_text('{"policy": {},' + valid[1:])
        self.assertIsNone(self.compare(3)["drift"])
        self.after.unlink()
        self.after.symlink_to(self.before)
        self.assertIn("invalid_observation", self.compare(3)["warnings"])

    def test_temporary_name_cleanup_failure_after_publication(self):
        report = audit.new_report()
        args = ["audit.py", "--policy", str(self.policy), "--url", self.proxy.url,
                "--ca-file", self.certificate, "--token", "env:WORKER", "--adapter", "read-only",
                "--save-observation", str(self.after)]
        env = dict(self.service.env, WORKER=self.token)
        with patch.object(sys, "argv", args), patch.dict("os.environ", env, clear=True), \
                patch("audit.os.unlink", side_effect=OSError), self.assertRaises(audit.Failure) as error:
            audit.audit(report)
        self.assertTrue(self.after.is_file())
        self.assertTrue(report["observation_saved"])
        self.assertEqual(error.exception.reason, "observation_cleanup_failed")

    def test_failed_status_cannot_supply_a_review(self):
        self.audit(1, save=self.before)
        for edit in (lambda s: s.pop("write_vaults"), lambda s: s.pop("vaults"), lambda s: s.pop("agent"),
                     lambda s: s.update(identity_trust="local"), lambda s: s.update(agent="other")):
            def change(seen, body):
                if seen["tool"] == "status":
                    edit(body["server"])

            self.proxy.change = change
            self.assertFalse(self.audit(3, save=self.after)["observation_saved"])
            self.assertFalse(self.after.exists())
            self.assertIsNone(self.compare(3)["drift"])
        self.proxy.change = lambda *_: None
        self.assertFalse(self.audit(1, save=self.after, organisation="other")["observation_saved"])
        self.proxy.answer = lambda seen: test_smoke.refused(403) if seen["http"] == "DELETE" else None
        self.assertFalse(self.audit(3, save=self.after, **POLICY)["observation_saved"])
        self.assertFalse(self.after.exists())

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
