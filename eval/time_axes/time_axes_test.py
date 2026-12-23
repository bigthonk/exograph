#!/usr/bin/env python3
"""Checks the evaluation itself, without a server: python3 eval/time_axes/time_axes_test.py

The committed answers are worked out again from the dates on the lines, and the runner is
shown to notice each kind of wrong answer below. Python standard library only.
"""

import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import expected  # noqa: E402
import run  # noqa: E402

CASE = run.load()
BEFORE = run.note_lines(os.path.join(HERE, "root"), CASE)
STATES = {"before": BEFORE, "after": BEFORE + [CASE["correction"]["line"]]}
IDS = {k: l["line_id"] for k, l in CASE["lines"].items()}


def keys(line_ids):
    names = {i: k for k, i in IDS.items()}
    return sorted(names[i] for i in line_ids)


class TheCase(unittest.TestCase):
    def test_the_lines_have_the_committed_dates(self):
        for state, lines in STATES.items():
            roles = expected.roles(lines)
            self.assertEqual(keys(roles), sorted(k for k, l in CASE["lines"].items() if l[state]))
            for k, line in CASE["lines"].items():
                if not line[state]:
                    continue
                r = roles[line["line_id"]]
                valid = {"from": r["from"], **({"to": r["to"]} if r["to"] else {})} if r["from"] else None
                self.assertEqual((r["date"], r["written"], valid, keys(r["superseded_by"])),
                                 (line["date"], line["written"], line[state]["valid"], line[state]["superseded_by"]), k)

    def test_every_answer_follows_from_the_dates(self):
        for q in CASE["questions"]:
            for state, lines in STATES.items():
                got = expected.search(lines, q["call"]) if "call" in q else expected.written(lines, q)
                self.assertEqual(keys(got), q[state], (q["id"], state))
                for n in q.get("nearest", []):
                    self.assertEqual(keys(expected.search(lines, n["call"])), n[state], (q["id"], n["call"], state))

    def test_the_correction_has_three_different_dates(self):
        late = CASE["lines"]["late"]
        self.assertLess(late["date"], late["after"]["valid"]["from"])
        self.assertLess(late["after"]["valid"]["from"], late["written"])

    def test_note_append_is_given_the_committed_correction(self):
        a = CASE["correction"]["append"]
        self.assertEqual(CASE["correction"]["line"], "- [%s] @effective:%s %s #%s (by:alice 2026-03-10) src:[[%s]] @%s (%s)" % (
            a["category"], a["effective_from"], a["text"], a["provenance"],
            a["sources"][0]["title"], a["sources"][0]["at"], a["date"]))

    def test_a_correction_with_no_date_closes_the_old_line_on_its_stamp(self):
        late = CASE["correction"]["line"].replace("@effective:2026-02-16 ", "").replace(" (2026-02-13)", "")
        self.assertEqual(expected.roles(BEFORE + [late])[IDS["first"]]["to"], "2026-03-10")
        self.assertEqual(expected.search(BEFORE + [late], {"query": "refund limit", "as_of": "2026-03-15"}), [])
        unstamped = late.replace(" (by:alice 2026-03-10)", "")
        self.assertIsNone(expected.roles(BEFORE + [unstamped])[IDS["first"]]["to"])

    def test_a_line_with_no_stamp_has_no_known_write_time(self):
        with self.assertRaises(ValueError):
            expected.written(BEFORE, {"id": "courier", "query": "courier", "on": "2026-02-20"})


class TheRunner(unittest.TestCase):
    BY = {IDS["first"]: [IDS["late"]], IDS["late"]: []}
    VALID = {IDS[k]: CASE["lines"][k]["after"]["valid"] for k in ("first", "late")}

    def body(self, **changes):
        first = {"loc": {"line_id": IDS["first"]}, "superseded_by": [{"line_id": IDS["late"]}]}
        return dict({"hits": [first], "more": False}, **changes)

    def problems(self, body, want=("first",)):
        return run.search_problems(body, [IDS[k] for k in want], self.BY, self.VALID)

    def test_the_right_answer_has_no_problem(self):
        self.assertEqual(self.problems(self.body()), [])
        self.assertEqual(self.problems({"hits": [], "more": False}, ()), [])

    def test_a_wrong_answer_is_noticed(self):
        self.assertTrue(self.problems(self.body(hits=[])))
        self.assertTrue(self.problems(self.body(), ()))
        self.assertTrue(self.problems(self.body(), ("late",)))
        self.assertTrue(self.problems(self.body(more=True)))
        self.assertTrue(self.problems(self.body(hits=self.body()["hits"] * 2)))

    def test_a_wrong_range_in_a_detailed_hit_is_noticed(self):
        hit = dict(self.body()["hits"][0], line={"valid": CASE["lines"]["first"]["after"]["valid"]})
        self.assertEqual(self.problems(self.body(hits=[hit])), [])
        hit["line"] = {"valid": {"from": "2026-02-02"}}
        self.assertTrue(self.problems(self.body(hits=[hit])))

    def test_only_the_stamp_may_differ_in_a_line_the_server_wrote(self):
        line = CASE["correction"]["line"]
        self.assertEqual(run.without_stamp(line), run.without_stamp(
            line.replace("(by:alice 2026-03-10)", "(by:alice@4c525927 2026-12-23)")))
        for a, b in ((" @m1", ""), ("(by:alice ", "(by:bob ")):
            self.assertNotEqual(run.without_stamp(line), run.without_stamp(line.replace(a, b)))

    def test_a_missing_later_pointer_is_noticed(self):
        self.assertTrue(self.problems(self.body(hits=[{"loc": {"line_id": IDS["first"]}}])))

    def test_a_scope_that_was_skipped_is_not_no_results(self):
        self.assertTrue(self.problems(
            {"hits": [], "more": False, "skipped": [{"scope": "notes", "filter": "as_of"}]}, ()))

    def test_a_question_that_a_call_answers_is_no_longer_unsupported(self):
        unsupported = [q for q in CASE["questions"] if "nearest" in q]
        self.assertEqual(len(unsupported), 2)
        for q in unsupported:
            self.assertEqual(run.nearest_problems(q), [])
            q = copy.deepcopy(q)
            q["nearest"][0].update(before=q["before"], after=q["after"])
            self.assertTrue(run.nearest_problems(q))

    def test_each_wrong_date_or_pointer_is_noticed(self):
        want = CASE["lines"]["first"]
        right = {"date": want["date"], "written": want["written"], "valid": want["after"]["valid"],
                 "superseded_by": [{"line_id": IDS["late"]}]}
        self.assertEqual(run.role_problems(right, want, IDS, "after"), [])
        for field in right:
            wrong = {k: v for k, v in right.items() if k != field}
            self.assertEqual(len(run.role_problems(wrong, want, IDS, "after")), 1, field)
        self.assertEqual(len(run.role_problems(dict(right, write_id="0123456789ab.1"), want, IDS, "after")), 1)


if __name__ == "__main__":
    unittest.main()
