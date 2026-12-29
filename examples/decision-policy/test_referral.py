"""Replay the publication question against the real planner in isolated homes."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY", HERE.parents[1] / "rattle/rust/target/debug/exograph")


def proposal(actor, status):
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run(
            [sys.executable, "-B", HERE.parent / "common-assumptions/demo.py",
             "--binary", Path(BINARY).resolve(), "--as", actor, "--publication", "--budget", "2"],
            cwd=home, env={"HOME": home, "PATH": os.environ["PATH"]},
            capture_output=True, text=True, timeout=30)
        if run.returncode != status:
            raise AssertionError(run.stderr or run.stdout)
        return run.stdout


class ReferralTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.alex = proposal("person:alex", 0)
        cls.bob = proposal("person:bob", 1)

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.plan = json.loads(self.alex)
        self.case = json.loads((HERE / "eval/calendar.json").read_text(encoding="utf-8"))
        self.policy = json.loads((HERE / "policy.json").read_text(encoding="utf-8"))

    def repin(self):
        data = json.dumps([self.plan], sort_keys=True, separators=(",", ":"))
        self.case["receipt"]["plan_digest"] = hashlib.sha256(data.encode()).hexdigest()

    def refer(self, status, reviewers=("desk", "person:dee")):
        args = [sys.executable, "-I", "-B", HERE / "refer.py"]
        for name, value in (("plan", self.plan), ("case", self.case), ("policy", self.policy)):
            (self.home / name).write_text(json.dumps(value), encoding="utf-8")
            args.extend(["--" + name, name])
        for name in reviewers:
            args.extend(["--reviewer", name])
        before = {p: p.read_bytes() for p in self.home.iterdir()}
        run = subprocess.run(args, cwd=self.home, env={"HOME": str(self.home)},
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.stderr, "")
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], status, result)
        self.assertEqual(run.returncode, int(status != "referred"))
        self.assertEqual(before, {p: p.read_bytes() for p in self.home.iterdir()})
        if status in ("hold", "unresolved"):
            self.assertEqual(set(result), {"status", "reason"})
        else:
            self.assertFalse(result["authorized"])
            self.assertEqual(result["choice"], "pending")
            self.assertEqual(result["new_trials"], [])
            self.assertEqual(result["identity_trust"], "self_report")
            self.assertEqual(result["required_role"], "editor")
            self.assertEqual(result["question"], self.case["scope"])
        return result

    def test_same_result_different_destinations(self):
        human = self.refer("referred")
        self.assertTrue(human["human_only"])
        self.assertEqual(human["destination"], "person:dee")
        need_person = self.refer("pending", ["desk"])
        self.assertEqual(need_person["reason"], "human_required")
        self.assertIsNone(need_person["destination"])
        self.policy["classes"]["publication"]["human_only"] = False
        self.policy["version"] = "autonomous-1"
        agent = self.refer("referred")
        self.assertFalse(agent["human_only"])
        self.assertEqual(agent["destination"], "agent:reader")
        unavailable = self.refer("pending", ["reed-alt", "agent:lark"])
        self.assertIsNone(unavailable["destination"])
        self.assertEqual(unavailable["reason"], "participant")
        nobody = self.refer("pending", [])
        self.assertIsNone(nobody["destination"])
        self.assertEqual(nobody["reason"], "no_candidates")
        evidence = human["evidence"]
        for other in (agent, unavailable, need_person, nobody):
            self.assertEqual(evidence, other["evidence"])
        self.assertEqual(evidence["confirmed"], "day")
        self.assertEqual(evidence["receipt"], self.case["receipt"])
        self.assertEqual(evidence["predictions"], self.plan["protocol"]["predict"])
        self.assertEqual(evidence["substitution"], {"day": "day-v2"})
        self.assertEqual(evidence["controls"], ["garden-ok", "pay-ok"])
        self.assertEqual(evidence["positions"], [
            dict(row, **credit) for row, credit in zip(
                self.plan["disagreement"]["propositions"], self.case["attributions"])])

    def test_no_owner_or_role_bypass(self):
        for participant in ("agent:reader", "person:dee"):
            self.case["participants"].append(participant)
            blocked = self.refer("pending")
            self.assertIsNone(blocked["destination"])
            self.assertEqual(blocked["reason"], "participant")
            self.case["participants"].pop()
        self.policy["principals"]["person:dee"]["roles"] = []
        blocked = self.refer("pending")
        self.assertIsNone(blocked["destination"])
        self.assertEqual(blocked["reason"], "missing_role")
        self.policy["classes"]["publication"]["human_only"] = False
        mixed = self.refer("pending", ["person:dee", "reed-alt"])
        self.assertEqual(mixed["reason"], "no_eligible_reviewer")
        self.assertEqual(mixed["rejections"], ["missing_role", "participant"])
        self.assertEqual(self.refer("pending", ["reed-alt", "person:dee"]), mixed)
        self.refer("hold", ["unknown"])
        self.case["participants"].remove("agent:reed")
        self.refer("hold")

    def test_missing_policy_or_attribution_is_not_an_empty_roster(self):
        self.policy["classes"]["publication"]["human_only"] = None
        self.refer("hold", [])
        self.policy["classes"]["publication"]["human_only"] = True
        self.case["attributions"][-1]["option"] = "builder alone"
        self.assertEqual(self.refer("hold")["reason"], "no_disagreement")
        self.case["attributions"].pop()
        self.refer("hold")

    def test_missing_is_different_from_a_negative_result(self):
        outcomes = self.case["receipt"]["observed"]
        del outcomes["pay"]
        self.refer("hold")
        outcomes["pay"] = "fail"
        self.assertEqual(self.refer("unresolved")["reason"], "no_matching_prediction")
        outcomes["garden"] = "fail"
        self.assertEqual(self.refer("referred")["evidence"]["confirmed"], "clock")
        outcomes["pay-ok"] = "fail"
        self.assertEqual(self.refer("unresolved")["reason"], "failed_control")

    def test_incomplete_or_changed_evidence_does_not_escape(self):
        self.case["complete"] = False
        self.refer("hold")
        self.case["complete"] = True
        self.case["vault"] = "elsewhere"
        self.refer("hold")
        self.case["vault"] = "org"
        self.plan["protocol"]["replace"]["day"] = "day-v3"
        self.assertEqual(self.refer("hold")["reason"], "changed_plan")
        self.plan = json.loads(self.bob)
        self.repin()
        self.refer("hold")
        self.plan = json.loads(self.alex)
        self.plan["disagreement"] = json.loads(self.bob)["disagreement"]
        self.repin()
        self.assertEqual(self.refer("hold")["reason"], "incomplete_disagreement")
        self.case["receipt"]["observed"]["pay-ok"] = "fail"
        self.refer("hold")

    def test_ambiguous_or_incomplete_plan(self):
        for change, reason in (("identical", "ambiguous_predictions"),
                               ("missing", "incomplete_comparison"),
                               ("citation", "missing_citation"),
                               ("dissent", "missing_attribution")):
            with self.subTest(change=change):
                self.plan = json.loads(self.alex)
                predictions = self.plan["protocol"]["predict"]
                rows = self.plan["disagreement"]["propositions"]
                if change == "identical":
                    predictions["day"] = predictions["clock"]
                elif change == "missing":
                    del predictions["clock"]["garden"]
                elif change == "citation":
                    del rows[-1]["loc"]
                else:
                    rows.pop()
                self.repin()
                self.assertEqual(self.refer("hold")["reason"], reason)

    def test_invalid_flag_is_a_usage_error(self):
        run = subprocess.run([sys.executable, "-I", "-B", HERE / "refer.py",
                              "--plan", "plan", "--policy", "policy", "--case", "case", "--bogus"],
                             cwd=self.home, env={"HOME": str(self.home)},
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, "")
        self.assertIn("--bogus", run.stderr)


if __name__ == "__main__":
    unittest.main()
