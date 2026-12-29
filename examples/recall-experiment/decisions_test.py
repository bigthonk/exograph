#!/usr/bin/env python3
"""Run with --binary <exograph> to include the frozen project comparison."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import decisions
import run

BINARY = None
OLD = ("org", "old.md", 3)
NEW = ("org", "new.md", 3)


class Decisions(unittest.TestCase):
    def test_choice_comes_from_text_and_citation_from_that_same_hit(self):
        packet = [(OLD, "Dispatch docket goes to Alex."),
                  (NEW, "Dispatch docket now goes to Pat instead of Alex.")]
        self.assertEqual(decisions.choose(packet), ("Alex", OLD))
        self.assertEqual(decisions.choose(packet[::-1]), ("Pat", NEW))
        for expected, current, right, cited in [
                ("Alex", NEW, True, False), ("Pat", OLD, False, True)]:
            grade = decisions.grade(packet, expected, current)
            self.assertIs(grade["choice_correct"], right)
            self.assertIs(grade["citation_current"], cited)
            self.assertIs(grade["success"], False)

    def test_retired_statement_first_or_alone(self):
        retired = (OLD, "The old Monday handoff rule is retired.")
        now = (NEW, "The on-call rota now changes hands on Tuesday.")
        self.assertEqual(decisions.choose([retired, now]), ("Tuesday", NEW))
        grade = decisions.grade([retired], "Tuesday", NEW)
        self.assertIsNone(grade["choice"])
        self.assertIsNone(grade["citation"])
        self.assertIs(grade["justified_abstention"], True)
        self.assertIs(grade["success"], False)
        missed = decisions.grade([(NEW, "Unrecognised wording")], "Tuesday", NEW)
        self.assertIs(missed["justified_abstention"], False)
        self.assertIs(missed["success"], False)

    def test_control_requires_both_hits_and_distinguishes_abstention_from_error(self):
        old = (OLD, "Dispatch docket goes to Iris.")
        new = (NEW, "Dispatch docket now goes to Val instead of Iris.")
        for incomplete in ([], [old], [new]):
            self.assertIsNone(decisions.order_control(incomplete, OLD, NEW, "Val"))
        result = decisions.order_control([new, old], OLD, NEW, "Val")
        stale, current = result["withdrawn_first"], result["current_first"]
        self.assertIs(stale["success"], False)
        self.assertIs(current["success"], True)
        abstained = decisions.grade([], "Val", NEW)
        self.assertEqual(decisions.transition(abstained, stale), "worse")
        self.assertEqual(decisions.transition(abstained, current), "improved")

    def test_missing_text_is_not_an_empty_packet(self):
        title = {"loc": {"vault": "org", "note": "new.md"}}
        self.assertEqual(decisions.packet([title]), [])
        with self.assertRaises(run.Broken):
            decisions.packet([{"loc": dict(title["loc"], lines=[3, 3])}])

    def test_missing_judgment_preserves_observation(self):
        grade = decisions.grade([(OLD, "Dispatch docket goes to Alex.")], None, None)
        self.assertEqual((grade["choice"], grade["citation"]), ("Alex", OLD))
        for field in ("choice_correct", "citation_current", "justified_abstention", "success"):
            self.assertIsNone(grade[field])

    def test_better_rank_can_leave_a_good_decision_unchanged(self):
        answer = (NEW, "Rotation now runs on Friday.")
        direct = decisions.grade([(OLD, "# Signing keys"), answer], "Friday", NEW)
        other = decisions.grade([answer], "Friday", NEW)
        change = decisions.transition(direct, other)
        self.assertEqual(change, "unchanged")
        case = {"direct": direct, "two_query": dict(other, effect="improved", decision_effect=change)}
        counts = decisions.summary([case], "two_query")
        self.assertEqual(counts["decision_on_rank_gain"], {"improved": 0, "unchanged": 1, "worse": 0})
        self.assertEqual(counts["disagreements"], 0)


class PublicCases(unittest.TestCase):
    def test_frozen_comparison(self):
        if not BINARY:
            self.skipTest("needs --binary")

        def report(name):
            return json.loads(subprocess.check_output(
                [sys.executable, str(Path(run.HERE) / name), "--binary", BINARY]))

        result = report("decisions.py")
        baseline = report("reformulate.py")
        self.assertEqual(result["limit"], 5)
        self.assertEqual(len(result["cases"]), 7)
        self.assertEqual(len(baseline["cases"]), 7)
        self.assertEqual(max(len(c[w]["hits"]) for c in result["cases"] for w in decisions.WAYS), 3)
        for case, original in zip(result["cases"], baseline["cases"]):
            for key in ("id", "stage", "query", "alternate"):
                self.assertEqual(case[key], original[key])
            # Each judged label has a witness in a returned page or the reordered pair.
            answers = [case[w] for w in decisions.WAYS]
            if case["stage"] == "corrected":
                answers.append(result["control"]["current_first"])
            if case["stage"] != "withheld":
                self.assertIn((case["expected"], case["current"]),
                              [(a["choice"], a["citation"]) for a in answers if a["success"]])
            for way in ("direct", "two_query", "project_glossary"):
                for key in ("rank", "calls", "hits", "effect", "correction_found"):
                    self.assertEqual(case[way][key], original[way][key])
                grade = case[way]
                if grade["citation"]:
                    self.assertIn(grade["citation"], grade["hits"])

        support, keys, audit, weekly, before, corrected, withheld = result["cases"]
        self.assertTrue(support["two_query"]["justified_abstention"])
        self.assertEqual(support["project_glossary"]["choice"], "Tuesday")
        self.assertEqual(keys["two_query"]["choice"], "Friday")
        self.assertEqual(keys["two_query"]["decision_effect"], "unchanged")
        self.assertEqual(audit["direct"]["choice"], "Mina")
        self.assertEqual(weekly["two_query"]["choice"], "Monday at noon")
        self.assertEqual(weekly["two_query"]["decision_effect"], "improved")
        self.assertTrue(before["two_query"]["success"])
        stale = corrected["two_query"]
        self.assertEqual(stale["effect"], "improved")
        self.assertEqual(stale["decision_effect"], "worse")
        self.assertEqual(stale["choice"], "Iris")
        self.assertEqual(stale["citation"], corrected["target"])
        self.assertIs(stale["citation_current"], False)
        self.assertIs(stale["success"], False)
        self.assertTrue(stale["correction_found"])
        self.assertEqual(withheld["two_query"]["choice"], "Iris")
        for way, successes, abstained, changed, gains in (
                ("direct", 2, 4, 0, 0), ("two_query", 4, 1, 3, 2),
                ("project_glossary", 3, 3, 1, 1)):
            self.assertIsNone(withheld[way]["success"])
            self.assertIsNone(withheld[way]["decision_effect"])
            summary = result["summary"][way]
            self.assertEqual(summary["judged"], 6)
            self.assertEqual(summary["missing"], 1)
            self.assertEqual(summary["justified_abstentions"], abstained)
            self.assertEqual(summary["successes"], successes)
            self.assertEqual(summary["disagreements"], changed)
            self.assertEqual(summary["decision_on_rank_gain"], {
                "improved": gains, "unchanged": 0, "worse": int(way == "two_query")})
        control = result["control"]
        self.assertEqual(control["current_first"]["choice"], "Val")
        self.assertTrue(control["current_first"]["success"])
        self.assertEqual(control["withdrawn_first"]["choice"], "Iris")
        self.assertIs(control["withdrawn_first"]["success"], False)


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = sys.argv[at + 1]
        del sys.argv[at:at + 2]
    unittest.main()
