"""Exercise the command in an empty home, with no server or model."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


def fixture(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


class PolicyTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.case = fixture("cedar.json")
        self.policy = fixture("policy.json")

    def run_case(self, decision=None, *, status="eligible"):
        inputs = {"case": self.case, "policy": self.policy, "decision": decision}
        args = [sys.executable, "-I", HERE / "evaluate.py"]
        for name, data in inputs.items():
            if data is not None:
                args.extend(["--" + name, name])
                text = data if isinstance(data, str) else json.dumps(data)
                (self.home / name).write_text(text, encoding="utf-8")
        before = {p: p.read_bytes() for p in self.home.iterdir()}
        run = subprocess.run(args, cwd=self.home, env={"HOME": str(self.home)},
                             text=True, capture_output=True, timeout=10)
        self.assertEqual(run.stderr, "")
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], status, result)
        self.assertEqual(run.returncode, int(status not in ("eligible", "adopted")))
        self.assertEqual(before, {p: p.read_bytes() for p in self.home.iterdir()})
        return result

    def test_invalid_flag_is_a_usage_error(self):
        run = subprocess.run([sys.executable, "-I", HERE / "evaluate.py", "--bogus"],
                             cwd=self.home, env={"HOME": str(self.home)},
                             text=True, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, "")
        self.assertIn("--bogus", run.stderr)

    def test_cedar(self):
        result = self.run_case()
        self.assertEqual(result["identity_trust"], "self_report")
        self.assertEqual(result["reviewer"], "agent:reader")
        self.assertEqual(result["shared_sources"],
                         {"sources/radio.md@m5": ["c81d4842b021", "f7af39c184b7"]})
        self.assertNotIn("decision", result)
        record = self.run_case(fixture("choice.json"), status="adopted")
        self.assertEqual(record["identity_trust"], "self_report")
        self.assertEqual(record["proposal"],
                         "b74a9b90107500588dc482037b63cdcd2a67014e829a17ef378df0cfa9367fb7")
        other = self.run_case(dict(fixture("choice.json"), option="13:00"), status="adopted")
        self.assertNotEqual(record["proposal"], other["proposal"])
        self.assertEqual(record["case"], self.case)
        self.assertEqual(record["policy_version"], "ferries-1")
        self.assertEqual(record["decision"]["option"], "14:00")
        self.assertEqual(record["decision"]["dissent"], ["c81d4842b021", "f7af39c184b7"])
        self.assertEqual(record["decision"]["supports"], ["b0313a728666"])
        self.assertEqual(record["decision"]["rationale"], fixture("choice.json")["rationale"])
        self.assertIn("correction", record["decision"]["reopen_if"])

    @unittest.skipUnless(os.environ.get("DISAGREEMENT_REPORT"), "optional rebuild report")
    def test_matches_rebuilt_cedar(self):
        report = json.loads(Path(os.environ["DISAGREEMENT_REPORT"]).read_text(encoding="utf-8"))
        cedar = report["answers"]["Cedar"]
        self.assertEqual(cedar["status"], "disputed")
        rows = cedar["current"] + cedar["reviews"]
        claims = self.case["claims"]
        self.assertEqual(set(claims), {row["loc"]["line_id"] for row in rows})
        for row in rows:
            claim = claims[row["loc"]["line_id"]]
            actor = row["author"]["actor"]
            self.assertEqual(claim["by"], actor)
            self.assertEqual(self.policy["principals"][actor]["owner"], row["author"]["owners"][actor])
            self.assertEqual(row["loc"]["vault"], self.case["vault"])
            self.assertEqual(row["source"]["vault"], self.case["vault"])
            marker, message = row["message"].split(" ", 1)
            source = row["source"]["note"] + "@" + marker
            self.assertEqual(claim["sources"], [source])
            self.assertEqual(self.case["observations"][source], message)
            parents = [p["line_id"] for p in row["pointers"] if p["type"] == "endorses"]
            self.assertEqual(claim["depends_on"], parents)
            if parents:
                self.assertEqual(claim["option"], claims[parents[0]]["option"])
            else:
                self.assertIn(claim["option"], message)
        self.run_case(fixture("choice.json"), status="adopted")

    def test_participation_and_authority(self):
        for name in ("reed-alt", "agent:lark"):
            self.case["reviewer"] = name
            self.assertEqual(self.run_case(status="ineligible")["reason"], "participant")
        self.case["reviewer"] = "desk"
        self.assertEqual(self.run_case()["reviewer"], "agent:reader")
        self.case["participants"].append("person:dee")
        self.assertEqual(self.run_case(status="ineligible")["reason"], "participant")
        self.case["participants"].pop()
        self.policy["principals"]["agent:reader"]["roles"] = []
        self.assertEqual(self.run_case(status="ineligible")["reason"], "missing_role")

    def test_participant_list_cannot_hide_a_claim_or_owner(self):
        self.case["participants"].remove("agent:reed")
        self.case["reviewer"] = "reed-alt"
        self.assertEqual(self.run_case(status="hold")["reason"], "unlisted_author")
        self.case["participants"].append("reed-alt")
        self.case["reviewer"] = "agent:reader"
        self.policy["principals"]["agent:reader"]["owner"] = "person:ana"
        self.run_case(status="ineligible")
        self.policy["principals"]["agent:reader"]["owner"] = None
        self.run_case(status="hold")

    def test_human_gate(self):
        self.case["class"] = "publication"
        for reviewer in ("desk", "agent:reader"):
            self.case["reviewer"] = reviewer
            result = self.run_case(fixture("choice.json"), status="human_required")
            self.assertNotIn("decision", result)
        self.case["reviewer"] = "person:dee"
        route = self.run_case()
        choice = fixture("choice.json")
        choice["snapshot"] = route["snapshot"]
        self.assertEqual(self.run_case(choice, status="hold")["reason"], "wrong_reviewer")
        choice["by"] = "person:dee"
        self.run_case(choice, status="adopted")
        self.case["reviewer"] = "agent:reader"
        self.policy["principals"]["agent:reader"]["kind"] = "human"
        self.assertEqual(self.run_case(status="hold")["reason"], "invalid_human")
        self.policy = fixture("policy.json")
        self.policy["classes"]["publication"]["human_only"] = 0
        self.assertEqual(self.run_case(status="hold")["reason"], "invalid_rule")

    def test_publication_still_requires_an_independent_human_editor(self):
        self.case.update({"class": "publication", "reviewer": "person:dee"})
        self.case["participants"].append("agent:reader")
        self.assertEqual(self.run_case(status="ineligible")["reason"], "participant")
        self.case["participants"].pop()
        self.policy["principals"]["person:dee"]["roles"] = []
        self.assertEqual(self.run_case(status="ineligible")["reason"], "missing_role")

    def test_malformed_required_role_is_not_a_denial(self):
        self.policy["classes"]["draft"]["role"] = " editor "
        self.assertEqual(self.run_case(status="hold")["reason"], "invalid_rule")

    def test_missing_or_ambiguous_policy(self):
        for bad in (None, {}, "not json", '{"version":"a","version":"b"}'):
            self.policy = bad
            self.assertNotIn("decision", self.run_case(status="hold"))
        self.policy = fixture("policy.json")
        self.policy["principals"]["agent:reader"]["aliases"].append("reed-alt")
        self.assertEqual(self.run_case(status="hold")["reason"], "ambiguous_alias")
        self.policy["principals"]["agent:reader"]["aliases"] = ["Desk"]
        self.assertEqual(self.run_case(status="hold")["reason"], "invalid_alias")

    def test_padded_record_ids_hold_even_without_references(self):
        for group, reason in (("observations", "missing_observation"),
                              ("claims", "invalid_claim"),
                              ("corrections", "invalid_correction")):
            with self.subTest(group=group):
                self.case = fixture("cedar.json")
                self.case["corrections"]["sources/radio.md@m12"] = {
                    "corrects": "sources/radio.md@m6", "text": "Wrong ferry."}
                records = self.case[group]
                key = " " + next(iter(records)) + " "
                records[key] = next(iter(records.values()))
                self.assertEqual(self.run_case(status="hold")["reason"], reason)

    def test_unknown_is_not_a_denial(self):
        for key, value in (("class", "unknown"), ("reviewer", "unknown"),
                           ("complete", False), ("complete", 1), ("participants", []),
                           ("observations", {}), ("corrections", None)):
            with self.subTest(key=key):
                self.case = dict(fixture("cedar.json"), **{key: value})
                self.run_case(status="hold")
        self.case = dict(fixture("cedar.json"), vault="elsewhere")
        self.assertNotIn("case", self.run_case(status="hold"))

    def test_ambiguous_or_missing_case_data_holds_without_echoing_evidence(self):
        for bad in (None, "null", '{"complete":false,"complete":true}',
                    dict(self.case, participants=["unresolved"]),
                    dict(self.case, reviewer={"kind": "human"}),
                    dict(self.case, extra="unrecognized"), dict(self.case, claims=[])):
            with self.subTest(case=bad):
                self.case = bad
                result = self.run_case(status="hold")
                self.assertEqual(set(result), {"status", "reason"})

    def test_evidence_graph(self):
        claims = self.case["claims"]
        claims["b0313a728666"]["depends_on"] = ["f7af39c184b7"]
        self.assertEqual(len(self.run_case()["shared_sources"]["sources/radio.md@m5"]), 3)
        for bad in (["unknown"], ["b0313a728666"], "c81d4842b021"):
            claims["c81d4842b021"]["depends_on"] = bad
            self.run_case(status="hold")

    def test_shared_direct_source_is_not_an_extra_vote(self):
        repeat = self.case["claims"]["f7af39c184b7"]
        repeat.update(sources=["sources/radio.md@m5"], depends_on=[])
        route = self.run_case()
        self.assertNotIn("decision", route)
        self.assertEqual(route["shared_sources"]["sources/radio.md@m5"],
                         ["c81d4842b021", "f7af39c184b7"])
        repeat["sources"] = ["unread"]
        self.run_case(status="hold")

    def test_correction_keeps_original_and_reopens_choice(self):
        choice = fixture("choice.json")
        old = self.run_case(choice, status="adopted")
        self.case["corrections"]["sources/radio.md@m12"] = {
            "corrects": "sources/radio.md@m6", "text": "14:00 was for another ferry."}
        new = self.run_case(choice, status="reconsider")
        self.assertEqual(new["case"], self.case)
        self.assertEqual(new["previous_decision"], old["decision"])
        self.assertNotIn("decision", new)
        self.run_case(status="reconsider")
        change = self.case["corrections"]["sources/radio.md@m12"]
        self.case["corrections"] = {"sources/radio.md@m6": change}
        self.run_case(choice, status="hold")
        self.case["corrections"] = {"sources/radio.md@m12": dict(change, corrects="missing")}
        self.run_case(choice, status="hold")

    def test_decision_cannot_move_to_a_different_case_or_policy(self):
        choice = fixture("choice.json")
        other = self.run_case(dict(choice, option="15:00"), status="hold")
        self.assertEqual(other["reason"], "unknown_option")
        blank = self.run_case(dict(choice, rationale=" "), status="hold")
        self.assertEqual(blank["reason"], "missing_rationale")
        self.case["observations"]["sources/radio.md@m6"] = "Changed in place."
        self.assertEqual(self.run_case(choice, status="hold")["reason"], "stale_decision")
        self.case = fixture("cedar.json")
        self.case["scope"] = "Tomorrow"
        self.assertEqual(self.run_case(choice, status="hold")["reason"], "stale_decision")
        self.case = fixture("cedar.json")
        self.policy["version"] = "ferries-2"
        self.assertEqual(self.run_case(choice, status="hold")["reason"], "stale_decision")


if __name__ == "__main__":
    unittest.main()
