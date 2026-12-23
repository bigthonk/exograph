"""Scoring checks independent of any particular retrieval result."""

import json
import unittest
from unittest.mock import Mock, patch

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

    def test_alias_alone_is_not_a_current_answer(self):
        questions = run.table("questions.tsv")
        pins = run.table("expected.tsv")
        pins["15"].update(note="sources/planning.md", line="3")
        with patch.object(run, "table", side_effect=[questions, pins]):
            with self.assertRaisesRegex(ValueError, "15: pinned evidence moved"):
                run.cases()

    def test_partial_is_a_view_of_words(self):
        words = run.Response([OTHER, TARGET], 120, True)
        literal = run.Response([], 40, False)
        rows = list(run.measure(TARGET, words, literal))
        self.assertEqual(rows, [
            ("words", "abstain", None, 120, True),
            ("literal", "abstain", None, 40, False),
            ("words+partial", "wrong-current", 2, 120, True),
        ])

    def test_weekly_rotation_fallback_from_mcp(self):
        hits = []
        for note, line, score in [("sources/planning.md", 10, 1.0),
                                  ("sources/operations.md", 9, 0.9779)]:
            loc = {"vault": "org", "note": note, "lines": [line, line],
                   "checksum": run.FIXTURES["org", note][0]}
            hits.append({"scope": "notes", "loc": loc, "score": score, "matched": 1})
        body = {"match": "partial", "words": 2, "hits": hits, "more": False,
                "vaults": ["agent/scout", "org", "person/lee"]}
        server = Mock()
        server.request.return_value = {"result": {
            "structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}}
        words = run.search(server, "weekly rotation", "words")
        self.assertTrue(words.partial)
        self.assertEqual(words.locations, [("org", "sources/planning.md", 10),
                                           ("org", "sources/operations.md", 9)])

    def test_top_five_includes_misses_in_denominator(self):
        rows = [("correct", 1, 50, False), ("wrong-current", 5, 70, True),
                ("wrong-current", 6, 90, True), ("abstain", None, 30, False)]
        self.assertEqual(run.summary(rows, True),
                         ("1/4", "2/4", 2, 0, 1, 2, "4.0", "60.0"))
        self.assertEqual(run.summary([("false-positive", None, 5, False)], False),
                         ("-", "-", 0, 1, 0, 0, "-", "5.0"))

    def test_search_measures_mcp_text_and_rejects_private_or_incomplete_results(self):
        server = Mock()
        body = {"hits": [], "vaults": ["agent/scout", "org", "person/lee"], "more": False}

        def answer():
            text = json.dumps(body, indent=2)
            server.request.return_value = {"result": {
                "structuredContent": body, "content": [{"type": "text", "text": text}]}}
            return run.search(server, "weekly rotation", "words")

        self.assertEqual(answer(), run.Response([], len(json.dumps(body, indent=2).encode()), False))
        for vaults in (["org"], ["agent/scout", "org", "person/lee", run.PRIVATE]):
            body["vaults"] = vaults
            with self.assertRaisesRegex(RuntimeError, "unexpected vaults"):
                answer()
        body.update(vaults=["agent/scout", "org", "person/lee"], more=True, cursor="next")
        with self.assertRaisesRegex(RuntimeError, "incomplete search"):
            answer()
        body.pop("cursor")
        body.update(more=False, cut=True)
        with self.assertRaisesRegex(RuntimeError, "incomplete search"):
            answer()
        del body["cut"]
        note = "sources/operations.md"
        loc = {"vault": "org", "note": note, "lines": [2, 2],
               "checksum": run.FIXTURES["org", note][0], "cut": True}
        body["hits"] = [{"scope": "notes", "score": 1, "loc": loc}]
        with self.assertRaisesRegex(RuntimeError, "incomplete search"):
            answer()
        del loc["cut"]
        self.assertEqual(answer().locations, [("org", note, 2)])

    def test_private_checksum_cannot_pass_for_a_shared_hit(self):
        note = "sources/operations.md"
        loc = {"vault": "org", "note": note, "lines": [2, 2],
               "checksum": run.FIXTURES[run.PRIVATE, note][0]}
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            run.location(loc)
        loc["checksum"] = run.FIXTURES["org", note][0]
        pin = run.location(loc)
        del loc["lines"]
        self.assertEqual(run.score(pin, [run.location(loc), pin]), ("wrong-current", 2))


if __name__ == "__main__":
    unittest.main()
