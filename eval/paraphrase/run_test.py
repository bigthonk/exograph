"""Scoring checks independent of any particular retrieval result."""

import json
import unittest
from unittest.mock import Mock

import run


TARGET = ("org", "example.md", 2)
OTHER = ("org", "example.md", 1)


class Holdout(unittest.TestCase):
    def test_independent_pins(self):
        cases = run.cases()
        self.assertGreaterEqual(len({pin for _, pin in cases if pin}), 30)
        self.assertEqual({q["class"] for q, _ in cases},
                         {"exact", "synonym", "acronym", "rename", "distractor", "unavailable"})
        for question, pin in cases:
            self.assertEqual(pin is None, question["class"] == "unavailable")

    def test_rank_and_false_positives(self):
        self.assertEqual(run.score(TARGET, [OTHER, TARGET]), ("wrong-current", 2))
        self.assertEqual(run.score(TARGET, [TARGET, OTHER]), ("correct", 1))
        self.assertEqual(run.score(TARGET, [("person/ren", "example.md", 2)]),
                         ("wrong-current", None))
        self.assertEqual(run.score(TARGET, []), ("abstain", None))
        self.assertEqual(run.score(None, []), ("abstain", None))
        self.assertEqual(run.score(None, [OTHER]), ("false-positive", None))

    def test_partial_is_a_view_of_words(self):
        words = run.Response([OTHER, TARGET], 120, True)
        literal = run.Response([], 40, False)
        rows = list(run.measure(TARGET, words, literal))
        self.assertEqual(rows, [
            ("words", "abstain", None, 120, True),
            ("literal", "abstain", None, 40, False),
            ("words+partial", "wrong-current", 2, 120, True),
        ])

    def test_top_five_includes_misses_in_denominator(self):
        rows = [("correct", 1, 50, False), ("wrong-current", 5, 70, True),
                ("wrong-current", 6, 90, True), ("abstain", None, 30, False)]
        self.assertEqual(run.summary(rows, True),
                         ("1/4", "2/4", 2, 0, 1, 2, "4.0", "60.0"))
        self.assertEqual(run.summary([("false-positive", None, 5, False)], False),
                         ("-", "-", 0, 1, 0, 0, "-", "5.0"))

    def test_search_measures_mcp_text_and_rejects_private_or_incomplete_results(self):
        server = Mock()
        body = {"hits": [], "vaults": ["org"], "more": False}

        def answer():
            text = json.dumps(body, indent=2)
            server.request.return_value = {"result": {
                "structuredContent": body, "content": [{"type": "text", "text": text}]}}
            return run.search(server, "weekly rotation", "words")

        self.assertEqual(answer(), run.Response([], len(json.dumps(body, indent=2).encode()), False))
        body["vaults"].append(run.PRIVATE)
        with self.assertRaisesRegex(RuntimeError, "unexpected vaults"):
            answer()
        body.update(vaults=["org"], more=True, cursor="next")
        with self.assertRaisesRegex(RuntimeError, "incomplete search"):
            answer()


if __name__ == "__main__":
    unittest.main()
