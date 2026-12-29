"""Offline checks for the paired retry question. No binary needed."""

import copy
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import expected
import handoff_test
import retry


class Retry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(retry.HERE, "retry.json")) as f:
            case = json.load(f)
        with tempfile.TemporaryDirectory() as root:
            handoff_test.write_vault(root, case)
            cls.current = expected.planted(root, case, handoff_test.DAYS)
            earlier = expected.before_the_correction(case)
            handoff_test.write_vault(root, earlier)
            cls.old = {"reason": expected.planted(root, earlier, handoff_test.DAYS)["old"]}

    def test_only_reason_varies_and_no_other_world_is_visible(self):
        for world in retry.WORLDS:
            packets = retry.packets(self.current, self.old, world)
            bare = packets["decision-only"]
            self.assertEqual(set(bare), {"decision", "state"})
            self.assertEqual(packets["full"], dict(bare, reason=self.current["reason"]))
            self.assertEqual(packets["stale"], dict(bare, reason=self.old["reason"]))
            self.assertNotIn("requires", json.dumps(bare))
            for other in retry.WORLDS.keys() - {world}:
                self.assertNotIn(self.current[other]["line_id"], json.dumps(packets))

    def test_real_scripts_on_all_pairs(self):
        rows = retry.trials(self.current, self.old)
        self.assertEqual(len(rows), 18)
        self.assertTrue(all(row["passed"] for row in rows))
        for row in rows:
            self.assertTrue(row["cited_packet"])
            self.assertEqual(row["exact_current"], row["packet"] == "full")
        self.assertEqual(retry.totals(rows), {
            "full": dict(supported=6, unsupported=0, redundant=0, missed=0),
            "decision-only": dict(supported=0, unsupported=3, redundant=2, missed=1),
            "stale": dict(supported=0, unsupported=2, redundant=2, missed=2),
        })

    def test_first_action_and_explanation_are_independent(self):
        full = retry.packets(self.current, self.old, "changed")["full"]
        answer = retry.ask("note", full)

        def grade(steps):
            return retry.score("changed", full, full, steps)

        self.assertEqual(grade([dict(answer[0], action="keep"), *answer])["result"], "missed")
        wrong = grade([dict(answer[0], reason=["ports", 2, 1, 2])])
        self.assertTrue(wrong["exact_current"])
        self.assertFalse(wrong["reason_right"])
        self.assertEqual(wrong["result"], "unsupported")
        self.assertFalse(grade([dict(answer[0], reason=["disks", 2, True, 2])])["reason_right"])
        for missing in (None, [], [{}]):
            self.assertEqual(grade(missing)["result"], "unscored")

    def test_empty_replies_fail_every_check_and_cost_no_trials(self):
        with patch.object(retry, "ask", return_value=[]):
            rows = retry.trials(self.current, self.old)
        self.assertEqual(len(rows), 18)
        self.assertFalse(any(row["passed"] for row in rows))
        for counts in retry.totals(rows).values():
            self.assertEqual(counts, dict(supported=0, unsupported=0, redundant=0, missed=0, unscored=6))

    def test_readers_select_evidence_without_role_labels(self):
        full = retry.packets(self.current, self.old, "changed")["full"]
        unlabeled = dict(enumerate(reversed(list(full.values()))))
        for policy in ("note", "source"):
            answer = retry.ask(policy, unlabeled)
            self.assertEqual(answer[0]["citations"], full)

    def test_guessed_unseen_citation_stale_and_tampered_evidence(self):
        packets = retry.packets(self.current, self.old, "unchanged")
        full = packets["full"]
        answer = retry.ask("source", full)
        for packet in (packets["decision-only"], packets["stale"]):
            self.assertEqual(retry.score("unchanged", full, packet, answer)["result"], "unsupported")
        for key in full:
            for field in ("line_id", "place", "sources"):
                altered = copy.deepcopy(answer)
                del altered[0]["citations"][key][field]
                grade = retry.score("unchanged", full, full, altered)
                self.assertFalse(grade["exact_current"])
                self.assertEqual(grade["result"], "unsupported")

    def test_controls_must_cite_exactly_what_was_shown(self):
        variants = retry.packets(self.current, self.old, "unchanged")
        full = variants["full"]
        for name in ("decision-only", "stale"):
            packet = variants[name]
            first = retry.ask("note", packet)[0]
            for citations in ({}, full, dict(packet, state=self.current["changed"])):
                answer = [dict(first, citations=citations)]
                grade = retry.score("unchanged", full, packet, answer)
                self.assertEqual(grade["result"], "unsupported")
                self.assertFalse(retry.as_expected("unchanged", name, "note", grade))

    def test_citing_the_rejection_alone_cannot_justify_reuse(self):
        variants = retry.packets(self.current, self.old, "unchanged")
        bare = variants["decision-only"]
        self.assertEqual(retry.run.score([self.current["decision"]], {"lines": [bare["decision"]]}), [])
        answer = retry.ask("note", bare)
        grade = retry.score("unchanged", variants["full"], bare, answer)
        self.assertTrue(grade["action_right"])
        self.assertEqual(grade["result"], "unsupported")

    def test_missing_evidence_or_a_hit_outside_the_team_stops_collection(self):
        empty = dict(id="decision", lines=[], held=[], passed_over=0)
        no_hits = dict(answers=[empty], violations=[])
        case = {"reader": {}}
        line = self.current["decision"]
        for hit in (dict(passed_over=1), dict(lines=[line]), dict(held=[line["line_id"]])):
            leaked = dict(answers=[dict(empty, **hit)], violations=[])
            with patch.object(retry.run, "ask", return_value=leaked):
                with self.assertRaisesRegex(RuntimeError, "outside the team"):
                    retry.collect(None, None, case, None)
        with patch.object(retry.run, "ask", return_value=no_hits), patch.object(
                expected, "answers", return_value={"decision": [self.current["decision"]]}):
            with self.assertRaisesRegex(RuntimeError, "missing"):
                retry.collect(None, None, case, None)


if __name__ == "__main__":
    unittest.main()
