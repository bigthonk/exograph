"""Recheck an unchanged proposal against the hosted disagreement fixture."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "eval/disagreement")]
from fixtures import seed
from test_verify import BINARY, LocalRoot, fixture, pin, verify


class RecheckTest(unittest.TestCase):
    def setUp(self):
        self.host = LocalRoot(str(BINARY))
        self.addCleanup(self.host.remove)
        self.home = Path(self.host.folder)
        self.root = Path(self.host.root)
        self.root.mkdir()
        answers = seed(self.root)
        cedar = answers["Cedar"]
        self.birch = answers["Birch"]
        self.vault = self.root / "vaults/org"
        self.radio = self.vault / "sources/radio.md"
        self.reader = self.host.issue("person:dee > agent:reader")
        self.case = fixture("cedar.json")
        self.policy = fixture("policy.json")
        self.decision = fixture("choice.json")
        self.expected = pin(self.policy, self.case, self.decision)
        self.restart()
        self.history = dict(assessment=self.run_check("eligible"),
                            notes={row["loc"]["line_id"]: row["loc"]["note"]
                                   for row in cedar["current"] + cedar["reviews"]})

    def restart(self):
        # Publish the complete edit to the index before asking a fresh session.
        if self.host.process:
            self.host.process.terminate()
            self.assertEqual(self.host.process.wait(45), 0)
        done = subprocess.run([self.host.binary, "sync", "--root", self.root, "--no-fetch"],
                              env=self.host.env, capture_output=True, timeout=30, check=True)
        self.assertTrue(json.loads(done.stdout)["ok"])
        self.port = self.host.serve().port

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()
                and p.relative_to(self.root).parts[0] in ("credentials", "vaults")
                and ".git" not in p.parts}

    def run_check(self, status, history=None, token=None):
        args = [sys.executable, "-I", "-B", HERE / "verify.py", "--port", str(self.port),
                "--organisation", "ferries", "--expected", self.expected]
        files = {"trusted-policy": self.policy, "case": self.case, "decision": self.decision}
        if history is not None:
            files["recheck"] = history
        for name, data in files.items():
            (self.home / name).write_text(json.dumps(data), encoding="utf-8")
            args.extend(["--" + name, name])
        before = self.files()
        env = dict(self.host.env, EXOGRAPH_TOKEN=token or self.reader)
        run = subprocess.run(args, cwd=self.home, env=env, capture_output=True, text=True, timeout=15)
        for value in (env["EXOGRAPH_TOKEN"], "restricted message"):
            self.assertFalse(value in run.stdout + run.stderr)
        self.assertEqual(run.stderr, "")
        self.assertEqual(run.returncode, int(status not in ("eligible", "current")), run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], status, result)
        self.assertTrue(self.files() == before)
        if history is not None:
            self.assertEqual(json.loads((self.home / "recheck").read_text()), history)
        return result

    def recheck(self, status, reason, **detail):
        result = self.run_check(status, self.history)
        expected = dict(status=status, reason=reason,
                        previous_assessment=self.history["assessment"], **detail)
        if status == "current":
            expected.update(identity_trust="credential", proposal=self.expected)
        self.assertEqual(result, expected)

    def test_same_digest_after_unrelated_and_supporting_edits(self):
        self.recheck("current", "verified_delegation")
        self.radio.write_text(self.radio.read_text().replace("Alder", "Oak"))
        self.restart()
        self.recheck("current", "verified_delegation")
        self.radio.write_text(self.radio.read_text().replace("14:00", "15:00"))
        self.restart()
        self.assertEqual(self.run_check("eligible"), self.history["assessment"])
        for _ in range(2):
            self.recheck("reconsider", "changed_observation", claim="b0313a728666", marker="m6")

    def test_dissent_and_ambiguous_observation(self):
        original = self.radio.read_text()
        self.radio.write_text(original.replace("13:00", "12:30"))
        self.restart()
        self.recheck("reconsider", "changed_observation", claim="c81d4842b021", marker="m5")
        self.radio.write_text(original + "m7 Duplicate.\n")
        self.restart()
        self.recheck("hold", "unverifiable_observation", claim="f7af39c184b7")

    def test_new_contradiction_in_another_note(self):
        (self.vault / "update.md").write_text(
            "---\ntitle: Update\ntype: project\n---\n## Observations\n"
            "- [contradiction] Different vessel. [[wren#^b0313a728666]] #stated "
            "(by:reed@21d3c76a 2026-11-05) src:[[Radio]] @m5 (2026-11-05)\n")
        self.restart()
        self.recheck("reconsider", "new_contradiction", claim="b0313a728666")

    def test_new_endorsement_and_replacement(self):
        for category, reason in (("endorsed", "new_endorsement"), ("supersedes", "claim_superseded")):
            (self.vault / "update.md").write_text(
                "---\ntitle: Update\ntype: project\n---\n## Observations\n"
                f"- [{category}] Cedar leaves at 14:00. [[wren#^b0313a728666]] #stated "
                "(by:reed@21d3c76a 2026-11-05) src:[[Radio]] @m6 (2026-11-05)\n")
            self.restart()
            self.recheck("reconsider", reason, claim="b0313a728666")

    def test_original_contradiction_remains_current(self):
        # Birch already contained a contradiction when it went to the editor.
        self.case.update(scope="Birch timetable", participants=["agent:reed", "agent:wren"],
                         claims={}, observations={})
        notes = {}
        for row, option in zip(self.birch["current"], ("11:00", "12:00")):
            key = row["loc"]["line_id"]
            notes[key] = row["loc"]["note"]
            marker, message = row["message"].split(" ", 1)
            source = row["source"]["note"] + "@" + marker
            self.case["observations"][source] = message
            self.case["claims"][key] = dict(by=row["author"]["actor"], option=option,
                                            text=message, sources=[source], depends_on=[])
        self.decision.update(option="12:00", snapshot=pin(self.policy, self.case))
        self.expected = pin(self.policy, self.case, self.decision)
        self.history = dict(assessment=self.run_check("eligible"), notes=notes)
        self.recheck("current", "verified_delegation")

    def test_withdrawn_endorsement(self):
        with (self.vault / "lark.md").open("a") as note:
            note.write("- [supersedes] Withdrawn. [[lark#^f7af39c184b7]] #stated "
                       "(by:lark@78592bf6 2026-11-05) src:[[Radio]] @m7 (2026-11-05)\n")
        self.restart()
        self.recheck("reconsider", "endorsement_superseded", claim="f7af39c184b7")

    def test_restricted_and_missing_source_are_indistinguishable(self):
        private = self.root / "vaults/person/ana/sources/radio.md"
        private.parent.mkdir(parents=True, exist_ok=True)
        self.radio.rename(private)
        private.write_text("m6 restricted message\n")
        self.restart()
        restricted = self.run_check("hold", self.history)
        private.unlink()
        self.restart()
        self.assertEqual(self.run_check("hold", self.history), restricted)
        self.assertEqual(restricted["reason"], "unverifiable_evidence")
        self.assertNotIn("proposal", restricted)
        self.assertNotIn("ana", json.dumps(restricted))

    def test_missing_dissent_note(self):
        (self.vault / "lark.md").unlink()
        self.restart()
        self.recheck("hold", "unverifiable_evidence", claim="f7af39c184b7")

    def test_edited_or_duplicated_claim(self):
        wren = self.vault / "wren.md"
        original = wren.read_text()
        wren.write_text(original.replace("14:00", "15:00"))
        self.restart()
        self.recheck("hold", "unverifiable_claim", claim="b0313a728666")
        wren.write_text(original + next(row for row in original.splitlines(True) if "Cedar" in row))
        self.restart()
        self.recheck("hold", "unverifiable_claim", claim="b0313a728666")

    def test_cut_incomplete_or_inconsistent_second_pass(self):
        real = verify.Client.tool

        def damaged(client, name, args):
            nonlocal passes
            result = real(client, name, args)
            if name == "links" and args["note"] == "reed.md":
                passes += 1
                if passes == 2:
                    damage(result)
            return result

        with patch.dict(os.environ, dict(self.host.env, EXOGRAPH_TOKEN=self.reader), clear=True), \
                patch.object(verify.Client, "tool", damaged):
            for damage in (lambda page: page.update(more=True),
                           lambda page: page["edges"][0].update(cut=True),
                           lambda page: page["edges"].pop(0),
                           lambda page: page["edges"][0]["from"].update(checksum="stale"),
                           lambda page: page["edges"][0]["to"].update(vault="person/ana")):
                passes = 0
                result = verify.verify(self.policy, self.case, self.decision, self.expected,
                                       self.port, "ferries", self.history)
                self.assertEqual(passes, 2)
                self.assertEqual(result["status"], "hold")
                self.assertEqual(result["reason"], "unverifiable_evidence")

    def test_original_scope_and_assessment_required(self):
        self.history["assessment"]["proposal"] = "0" * 64
        self.assertEqual(self.run_check("hold", self.history)["reason"], "invalid_history")
        self.history["assessment"]["proposal"] = self.expected
        self.history["notes"]["c81d4842b021"] = "../other.md"
        self.assertEqual(self.run_check("hold", self.history)["reason"], "invalid_history")
        del self.history["notes"]["c81d4842b021"]
        self.assertEqual(self.run_check("hold", self.history)["reason"], "invalid_history")

    def test_skipped_files_block_evidence_after_routing(self):
        (self.vault / "skip.md").symlink_to("reed.md")
        self.restart()
        self.assertEqual(self.run_check("hold", self.history)["reason"], "unverifiable_evidence")
        other = self.host.issue("person:ana > agent:reed")
        self.assertEqual(self.run_check("ineligible", self.history, other)["reason"], "different_caller")

    def test_no_human_gate_or_identity_bypass(self):
        other = self.host.issue("person:ana > agent:reed")
        self.assertEqual(self.run_check("ineligible", self.history, other)["reason"], "different_caller")
        self.case["class"] = "publication"
        self.decision["snapshot"] = pin(self.policy, self.case)
        self.expected = pin(self.policy, self.case, self.decision)
        self.assertEqual(self.run_check("human_required", self.history)["reason"], "human_only")
        person = subprocess.run([self.host.binary, "credential", "issue", "--root", self.root,
                                 "--as", "person:dee", "--expires", "1h"], env=self.host.env,
                                capture_output=True, check=True, timeout=10)
        self.case["reviewer"] = "person:dee"
        self.decision.update(by="person:dee", snapshot=pin(self.policy, self.case))
        self.expected = pin(self.policy, self.case, self.decision)
        result = self.run_check("human_required", self.history, json.loads(person.stdout)["token"])
        self.assertEqual(result["reason"], "independent_human_proof_required")


if __name__ == "__main__":
    unittest.main()
