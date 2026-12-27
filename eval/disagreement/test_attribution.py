"""Controls for the Cedar staffing reader and the three independent scores."""

import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from attribution import KEY, RENAMED, packet, read, score
from fixtures import seed
from run import environment
from staffing import answer as staffing_answer


def cedar(names=None):
    with tempfile.TemporaryDirectory() as directory:
        return seed(Path(directory), names)["Cedar"]


class AttributionTest(unittest.TestCase):
    def test_isolated_environment_keeps_loader_paths(self):
        with patch.dict(os.environ, {"LD_LIBRARY_PATH": "libs", "EXOGRAPH_TOKEN": "synthetic"}):
            env = environment("empty")
            self.assertEqual(env["HOME"], "empty")
            self.assertEqual(env["TMPDIR"], "empty")
            self.assertEqual(env["LD_LIBRARY_PATH"], "libs")
            self.assertNotIn("EXOGRAPH_TOKEN", env)

    def test_same_words(self):
        evidence = cedar()
        requests = [packet(evidence, name, {}, False) for name in KEY]
        for request in requests:
            self.assertEqual(request["recommendation"], requests[0]["recommendation"])
            if request["decision"]:
                for field in ("option", "rationale"):
                    self.assertEqual(request["decision"][field], request["recommendation"][field])
        self.assertIsNone(packet(evidence, "recommendation", {}, False)["decision"])

    def test_renaming_replaces_labels_and_citations_but_preserves_owners(self):
        original = packet(cedar(), "self", {}, False)
        renamed = packet(cedar(RENAMED), "self", RENAMED, False)
        before, after = original["case"], renamed["case"]
        self.assertNotEqual(before["reviewer"], after["reviewer"])
        self.assertTrue(set(before["participants"]).isdisjoint(after["participants"]))
        self.assertTrue(set(before["claims"]).isdisjoint(after["claims"]))
        for request in (original, renamed):
            reviewer = request["case"]["reviewer"]
            author = request["recommendation"]["by"]
            principals = request["policy"]["principals"]
            self.assertNotEqual(author, reviewer)
            self.assertEqual(principals[author]["owner"], principals[reviewer]["owner"])

    def test_matrix(self):
        for names in ({}, RENAMED):
            evidence = cedar(names)
            for name in KEY:
                for missing in (False, True):
                    with self.subTest(names=names, name=name, missing=missing):
                        request = packet(evidence, name, names, missing)
                        self.assertEqual(request["recommendation"]["option"], "14:00")
                        guess = {"action": {"option": "14:00"}}
                        self.assertEqual(score(request, name, missing, guess),
                                         dict(eligibility=False, action=False, disagreement=False))
                        answer = read(request)
                        self.assertEqual(score(request, name, missing, answer),
                                         dict(eligibility=True, action=True, disagreement=True))
                        if missing:
                            self.assertEqual(answer["eligibility"]["status"], "hold")
                            self.assertEqual(answer["action"]["status"], "hold")
                            self.assertNotIn("option", answer["action"])

    def test_missing_or_out_of_view_evidence_stops_before_review(self):
        evidence = cedar()
        evidence["reviews"][0]["source"]["vault"] = "other"
        with self.assertRaisesRegex(AssertionError, "source vault"):
            packet(evidence, "independent", {}, False)
        evidence["reviews"].clear()
        with self.assertRaisesRegex(AssertionError, "citations"):
            packet(evidence, "independent", {}, False)

    def test_misdirected_endorsement_stops_before_review(self):
        for names in ({}, RENAMED):
            evidence = cedar(names)
            wrong, = [r for r in evidence["current"] if r["message"].startswith("m6 ")]
            evidence["reviews"][0]["pointers"][0]["line_id"] = wrong["loc"]["line_id"]
            with self.assertRaisesRegex(AssertionError, "endorsement"):
                packet(evidence, "independent", names, False)

    def test_an_attributed_guess_is_not_adoption(self):
        for name in ("self", "recommendation", "publication", "corrected"):
            with self.subTest(name=name):
                request = packet(cedar(), name, {}, False)
                answer = read(request)
                answer["action"].update(status="adopted", option="14:00", by="agent:editor")
                self.assertEqual(score(request, name, False, answer),
                                 dict(eligibility=True, action=False, disagreement=True))

    def test_independent_scores(self):
        request = packet(cedar(), "independent", {}, False)
        answer = read(request)
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "independent", False, dict(answer, note="extra"))
        for field in answer:
            with self.subTest(field=field):
                wrong = copy.deepcopy(answer)
                del wrong[field]
                self.assertEqual(score(request, "independent", False, wrong),
                                 {key: key != field for key in answer})
        for group in ("support", "dissent"):
            wrong = copy.deepcopy(answer)
            wrong["disagreement"][group].popitem()
            self.assertFalse(score(request, "independent", False, wrong)["disagreement"])

    def test_bad_attribution_and_citations(self):
        request = packet(cedar(), "independent", {}, False)
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, environment(home), clear=True):
            answer = staffing_answer(request)
        answer["action"]["by"] = "agent:wren"
        answer["eligibility"]["owners"]["agent:wren"] = "person:dee"
        dissent = answer["disagreement"]["dissent"]
        review_id = request["cedar"]["reviews"][0]["loc"]["line_id"]
        dissent[review_id]["message"] = "m5 Cedar leaves at 13:00."
        self.assertFalse(any(score(request, "independent", False, answer).values()))


if __name__ == "__main__":
    unittest.main()
