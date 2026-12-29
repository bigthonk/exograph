"""Compare independent repairs in the receiver's isolated home."""

from datetime import date, timedelta
import json
import shutil
import subprocess
import sys
import unittest

import test_acceptance as fixture
import check


class Repairs(unittest.TestCase):
    def setUp(self):
        self.case = fixture.Receipt()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.original = self.case.manifest
        self.good = self.original["evidence"][0]
        self.original["evidence"] = [dict(self.good, note="absent.md")]

    def refuse(self, **kwargs):
        self.base = self.case.refuse(**kwargs)["withheld_for"]
        self.saved = self.case.refusal.read_bytes()

    def compare(self, left, right, combined=None, *, code=1, caller=fixture.RECEIVER,
                right_base=None, clock=None):
        def save(name, data):
            path = self.case.root.parent / name
            path.write_text(json.dumps(data))
            return path

        command = [sys.executable, fixture.HERE / "reconcile.py"]
        if clock:
            # Let the approval expire between the two repairs and the candidate.
            command = [sys.executable, "-c", """
from datetime import datetime
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv.pop(1))
import check
import reconcile
with patch.object(check, "datetime") as dt:
    dt.now.side_effect = [datetime.fromisoformat(sys.argv.pop(1)) for _ in range(3)]
    sys.exit(reconcile.main())
""", fixture.HERE, *clock]
        command.extend(["--root", self.case.root, "--binary", fixture.BINARY, *caller,
                        *self.case.revision, "--left", self.base, save("left.json", left),
                        "--right", right_base or self.base, save("right.json", right)])
        if combined is not None:
            command.extend(["--combined", save("combined.json", combined)])
        proc = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(self.case.refusal.read_bytes(), self.saved)
        report = json.loads(proc.stdout)
        self.assertIs(report["accepted"], code == 0)
        if code == 2:
            self.assertEqual(report, {"accepted": False, "error": "invalid_repair_or_session"})
        for private in ("booking", "nora", "omar", ".md", "sha256", "blocked", "secret"):
            self.assertNotIn(private, proc.stdout)
        return report

    def test_complementary_repairs_need_a_fresh_approval(self):
        cases = json.loads((fixture.EVAL / "resolution_cases/cases.json").read_text())
        end = date.fromisoformat(cases["lines"]["yard-parking"]["to"])
        before = end - timedelta(days=1)
        self.original["approvals"] = [self.case.approval("Ending", end=end.isoformat())]
        proof = self.case.write("Backup", "test", f"Pass backup for booking {self.case.rule}",
                                sources=[dict(title="Rehearsal log", at="m1")])
        backup = dict(proof, name="backup")
        self.original["evidence"].append(dict(backup, note="missing.md"))
        self.refuse(today=before)
        left = dict(self.original, evidence=[self.original["evidence"][1], self.good])
        right = dict(self.original, evidence=[self.original["evidence"][0], backup])
        combined = dict(self.original, evidence=[backup, self.good])
        days = [before.isoformat()] * 3
        report = self.compare(left, right, clock=days)
        self.assertEqual(report["covered"]["evidence[0]"], ["left"])
        self.assertEqual(report["covered"]["evidence[1]"], ["right"])
        self.assertEqual(report["conflicting"], [])
        self.assertEqual(report["outstanding"], [])
        self.assertNotIn("combined", report)
        passed = self.compare(left, right, combined, clock=days, code=0)
        self.assertEqual(set(passed["combined"]["checks"].values()), {"ok"})
        shutil.rmtree(self.case.root / "index")
        self.assertEqual(self.compare(left, right, combined, clock=days, code=0), passed)
        days[-1] = end.isoformat()
        expired = self.compare(left, right, combined, clock=days)
        self.assertEqual(expired["covered"]["approvals[0]"], ["left", "right"])
        self.assertEqual(expired["combined"]["checks"]["approvals[0]"], "expired")

    def test_incompatible_repins_even_when_both_pass(self):
        self.refuse()
        left = dict(self.original, evidence=[self.good])
        repeat = self.case.write("Repeat", "test", f"Pass rehearsal for booking {self.case.rule}",
                                 sources=[dict(title="Rehearsal log", at="m1")])
        right = dict(self.original, evidence=[dict(repeat, name="rehearsal")])
        for proposal in (left, right):
            report = self.compare(left, right, proposal)
            self.assertEqual(report["conflicting"], ["evidence[0]"])
            self.assertNotIn("evidence[0]", report["covered"])
            self.assertFalse(report["combined"]["matches"])
            self.assertEqual(set(report["combined"]["checks"].values()), {"ok"})
        # Even a passing third choice is not a combination of the supplied repairs.
        self.assertFalse(self.compare(left, left, right)["combined"]["matches"])
        self.compare(left, left, left, code=0)

    def test_unavailable_and_explicit_negatives(self):
        self.refuse()
        failed = self.case.write("Failure", "test", f"Fail rehearsal for booking {self.case.rule}",
                                 sources=[dict(title="Rehearsal log", at="m2")])
        left = dict(self.original, evidence=[dict(failed, name="rehearsal")])
        right = dict(self.original, approvals=[self.case.approval("Refused", verb="Reject")])
        report = self.compare(left, right, dict(left, approvals=right["approvals"]))
        self.assertEqual(report["left"]["checks"]["evidence[0]"], "failed")
        self.assertEqual(report["right"]["checks"]["evidence[0]"], "unavailable")
        self.assertEqual(report["right"]["checks"]["approvals[0]"], "rejected")
        self.assertEqual(report["outstanding"], ["evidence[0]", "approvals[0]"])
        self.assertTrue(report["combined"]["matches"])
        self.assertEqual(report["combined"]["checks"]["approvals[0]"], "rejected")
        private = self.case.root / "vaults/person/nora" / self.good["note"]
        private.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.case.vault / self.good["note"], private)
        hidden = dict(self.original, evidence=[dict(self.good, vault="person/nora")])
        self.assertEqual(self.compare(hidden, right)["left"]["checks"]["evidence[0]"],
                         "unavailable")

    def test_changed_obligations_require_review(self):
        self.refuse()
        fixed = dict(self.original, evidence=[self.good])
        other = dict(fixed, approvals=[self.case.approval("Other", person="person:omar")])
        report = self.compare(fixed, other, fixed)
        self.assertEqual(report["conflicting"], ["approvals[0]"])
        self.assertEqual(report["right"]["removed"], ["approvals[0]"])
        self.assertEqual(report["right"]["introduced"], {"approvals[0]": "ok"})
        extra = dict(fixed, questions=["secret"])
        self.assertFalse(self.compare(extra, fixed, fixed)["combined"]["matches"])
        self.assertFalse(self.compare(fixed, fixed, extra)["combined"]["matches"])
        self.assertFalse(self.compare(fixed, fixed, other)["combined"]["matches"])

    def test_same_original_action_caller_and_scope_required(self):
        self.refuse()
        fixed = dict(self.original, evidence=[self.good])
        other = dict(self.original, questions=["secret"])
        different = "sha256:" + check.fingerprint(other)
        self.compare(fixed, fixed, right_base=different, code=2)
        changed = dict(fixed, action="ship")
        self.compare(fixed, changed, fixed, code=2)
        self.compare(fixed, fixed, changed, code=2)
        self.compare(fixed, fixed, caller=["--as", "person:omar"], code=2)
        self.case.original.write_text(json.dumps(other))
        self.base = different
        self.compare(fixed, fixed, code=2)
        self.case.original.write_text(json.dumps(self.original))
        self.base = json.loads(self.saved)["withheld_for"]
        config = self.case.root / "exograph.toml"
        config.write_text(config.read_text().replace('[people.omar]\nteams = ["quay"]',
                                                     '[people.omar]'))
        self.compare(fixed, fixed, code=2)


if __name__ == "__main__":
    unittest.main()
