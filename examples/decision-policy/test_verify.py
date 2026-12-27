"""Check synthetic Cedar proposals against disposable hosted credentials."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "hosted-smoke")]
from local_root import LocalRoot
from test_policy import fixture
import verify

BINARY = os.environ.get("EXOGRAPH_BINARY", HERE.parents[1] / "rattle/rust/target/debug/exograph")
CONFIG = """schema = 2
organisation = "ferries"

[people.ana]
[people.ben]
[people.cy]
[people.dee]

[agents.reed]
owner = "person:ana"
[agents.wren]
owner = "person:ben"
[agents.lark]
owner = "person:cy"
[agents.reader]
owner = "person:dee"
[agents.second]
owner = "person:ana"
"""


def pin(*records):
    return hashlib.sha256(json.dumps(records, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class VerifiedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = LocalRoot(str(BINARY))
        cls.addClassCleanup(cls.host.remove)
        cls.home = Path(cls.host.folder)
        cls.root = Path(cls.host.root)
        cls.root.mkdir()
        (cls.root / "exograph.toml").write_text(CONFIG)
        cls.reader = cls.host.issue("person:dee > agent:reader")
        cls.second = cls.host.issue("person:ana > agent:second")
        cls.port = cls.host.serve().port

    def setUp(self):
        self.policy = fixture("policy.json")
        self.case = fixture("cedar.json")
        self.decision = fixture("choice.json")
        self.expected = pin(self.policy, self.case, self.decision)

    def direct(self, actor):
        run = subprocess.run([self.host.binary, "credential", "issue", "--root", self.root,
                              "--as", actor, "--expires", "1h"], env=self.host.env,
                             capture_output=True, check=True, timeout=10)
        return json.loads(run.stdout)["token"]

    def repin(self, actor="agent:reader"):
        self.decision.update(by=actor, snapshot=pin(self.policy, dict(self.case, corrections={})))
        self.expected = pin(self.policy, self.case, self.decision)

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and ".git" not in p.parts
                and p.relative_to(self.root).parts[0] in ("credentials", "vaults", "exograph.toml")}

    def check(self, status, reason, token=None, organisation="ferries"):
        before = self.files()
        args = [sys.executable, "-I", "-B", HERE / "verify.py", "--port", str(self.port),
                "--organisation", organisation, "--expected", self.expected]
        for name, data in (("trusted-policy", self.policy), ("case", self.case),
                           ("decision", self.decision)):
            (self.home / name).write_text(json.dumps(data))
            args.extend(["--" + name, name])
        env = dict(self.host.env, EXOGRAPH_TOKEN=self.reader if token is None else token)
        run = subprocess.run(args, cwd=self.home, env=env, capture_output=True, text=True, timeout=15)
        self.assertTrue(before == self.files(), "unexpected write")
        self.assertFalse(any(secret in run.stdout + run.stderr
                             for secret in (self.reader, self.second, token) if secret))
        self.assertEqual(run.stderr, "")
        result = dict(status=status, reason=reason)
        if status == "eligible":
            result.update(identity_trust="credential", proposal=self.expected)
        self.assertEqual(json.loads(run.stdout), result)
        self.assertEqual(run.returncode, int(status != "eligible"))

    def test_independent_delegate_and_fresh_session_after_revocation(self):
        self.check("eligible", "verified_delegation")
        token = self.direct("agent:reader")
        self.check("eligible", "verified_caller", token)
        subprocess.run([self.host.binary, "credential", "revoke", "--root", self.root,
                        token.split("_")[1]], env=self.host.env, capture_output=True,
                       check=True, timeout=10)
        self.check("hold", "unavailable", token)
        self.check("hold", "missing_credential", "")

    def test_shared_control_and_renamed_participant(self):
        self.policy["principals"]["agent:second"] = dict(
            kind="ai", owner="person:ana", roles=["editor"], aliases=[])
        self.case["reviewer"] = "agent:second"
        self.repin("agent:second")
        self.check("ineligible", "participant", self.second)
        self.case["participants"][0] = "reed-alt"
        self.repin("agent:second")
        self.check("ineligible", "participant", self.second)
        self.case["participants"][0] = "unknown"
        self.check("hold", "unknown_participants", self.second)

    def test_trusted_mapping_and_actual_caller(self):
        self.check("ineligible", "different_caller", self.second)
        self.case["participants"].append("desk")
        self.repin()
        self.check("ineligible", "participant")
        self.case["participants"].pop()
        reader = self.policy["principals"]["agent:reader"]
        reader["owner"] = "person:other"
        self.repin()
        self.check("hold", "unverified_owner")
        reader["owner"] = "person:dee"
        reader["roles"] = []
        self.repin()
        self.check("ineligible", "missing_role")
        self.policy["principals"]["agent:reed"]["owner"] = "person:_"
        self.check("hold", "invalid_identity")
        self.policy["principals"]["agent:reed"]["owner"] = None
        self.check("hold", "unknown_owner")

    @patch.object(verify, "Client")
    def test_invalid_policy_or_pin_stops_before_connecting(self, client):
        for policy in ({}, {"vault": "org"}, dict(self.policy, vault=" org"), dict(self.policy, vault=1)):
            with patch.dict(os.environ, dict(self.host.env, EXOGRAPH_TOKEN=self.reader), clear=True):
                with self.subTest(policy=policy), self.assertRaisesRegex(verify.Hold, "^invalid_policy$"):
                    verify.verify(policy, self.case, self.decision, self.expected, self.port, "ferries")
        client.assert_not_called()
        self.expected = "deadbeef"
        self.check("hold", "invalid_pin", token="")

    def test_usage_does_not_echo_bad_arguments(self):
        run = subprocess.run([sys.executable, "-I", "-B", HERE / "verify.py", "--bogus", "secret"],
                             cwd=self.home, env=self.host.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, "")
        self.assertIn("usage:", run.stderr)
        self.assertNotIn("secret", run.stderr)

    def test_local_incomplete_or_conflicting_status_is_not_authority(self):
        with patch.dict(os.environ, dict(self.host.env, EXOGRAPH_TOKEN=self.reader), clear=True), \
                patch.object(verify, "Client") as client:
            server = dict(chain=["agent:reader"], principal="ferries", agent="reader",
                          identity_trust="credential", vaults=["org"])
            author = dict(chain=["agent:reader"], actor="agent:reader", kind="ai",
                          identity_trust="credential", owners={"agent:reader": "person:dee"})
            longer = ["person:dee", "agent:relay", "agent:reader"]
            for change, by, reason in [
                    ({"identity_trust": "local"}, {}, "unverified_caller"),
                    ({"cut": True}, {}, "unavailable"),
                    ({"config_error": "bad"}, {}, "unavailable"),
                    ({}, {"identity_trust": "local"}, "unverified_caller"),
                    ({}, {"owners": {"agent:reader": "team:desk"}}, "unverified_owner"),
                    ({"chain": longer}, {"chain": longer}, "unverified_owner"),
                    ({}, {"chain": ["agent:reed"]}, "unverified_caller"),
                    ({}, {"owners": {}}, "unverified_owner")]:
                client.return_value.tool.return_value = dict(server=dict(server, **change),
                                                            author=dict(author, **by))
                with self.subTest(change=change, by=by), self.assertRaisesRegex(verify.Hold, f"^{reason}$"):
                    verify.verify(self.policy, self.case, self.decision, self.expected, self.port, "ferries")

    def test_no_human_approval_from_typed_name_or_person_credential(self):
        person = self.direct("person:dee")
        self.case["reviewer"] = "person:dee"
        self.repin("person:dee")
        self.check("eligible", "verified_caller", person)
        self.case["class"] = "publication"
        self.repin("person:dee")
        self.check("ineligible", "different_caller")
        self.check("human_required", "independent_human_proof_required", person)
        self.case["reviewer"] = "agent:reader"
        self.repin()
        self.check("human_required", "human_only")

    def test_changed_proposal_even_with_recomputed_snapshot(self):
        for field, value in (("option", "13:00"), ("rationale", "A new reason.")):
            self.decision = dict(fixture("choice.json"), **{field: value})
            self.check("hold", "changed_proposal")
        self.decision = fixture("choice.json")
        self.case["observations"]["sources/radio.md@m6"] = "Changed."
        self.check("hold", "stale_decision")
        self.decision["snapshot"] = pin(self.policy, self.case)
        self.check("hold", "changed_proposal")
        self.case = fixture("cedar.json")
        self.case["corrections"]["new"] = {"corrects": "sources/radio.md@m6", "text": "Correction"}
        self.check("reconsider", "corrected_evidence")

    def test_access_checked_before_routing(self):
        self.check("hold", "unavailable", organisation="other")
        self.policy["vault"] = self.case["vault"] = "person/ana"
        self.policy["principals"]["agent:reader"]["roles"] = []
        self.repin()
        self.check("hold", "unavailable")


if __name__ == "__main__":
    unittest.main()
