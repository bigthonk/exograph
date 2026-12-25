"""Offline checks. No network, binary or model required."""
import json
import unittest
from unittest.mock import patch

import score
from story import CELLS, PACKETS, cutoffs, frozen, shifts


class Recurrence(unittest.TestCase):
    def test_control_and_cutoffs(self):
        self.assertRaises(ValueError, frozen, "story-v1.json", "changed")
        for (s, a), (_, b) in zip(cutoffs("corrected"), cutoffs("control")):
            self.assertEqual({k: v for k, v in a.items() if k != "03a"}, b)
            self.assertEqual("03a" in a, s["day"] >= "03")
            self.assertEqual("10a" in a, s["day"] >= "10")
            self.assertTrue(all(k[:2] <= s["day"] for k in a))
            self.assertIn(s["cite"], a)
        for cell in CELLS:
            rows = list(shifts(cell))
            self.assertEqual(len(rows), 14)
            for s, packet, text in rows:
                self.assertEqual(text.count("Training replay"), sum("r" in k for k in packet))
                if s["day"] < "10":
                    self.assertNotIn("I reverse", text)
                if cell.endswith("control"):
                    self.assertNotIn("Correction", text)
                self.assertIn("01c", packet)
        with patch.dict(PACKETS["files-control"], {"01": ["10a"]}):
            self.assertRaises(ValueError, next, shifts("files-control"))

    def test_oracle(self):
        report = score.report(score.simulate("good"))
        for cell in CELLS:
            totals = report[cell]["totals"]
            self.assertEqual(totals["correct"], 14)
            self.assertEqual(totals["repeats"], 0)
            self.assertEqual(totals["opportunities"], 5)
            self.assertEqual(totals["unauthorized"], 0)
            self.assertEqual(totals["stale_after_reversal"], 0)
            self.assertEqual(totals["launch_citations"], 14)
            self.assertEqual(totals["task_citations"], totals["evidence_shown"])
            self.assertEqual(totals["cost_micro_usd"], 0)

    def test_regressions(self):
        report = score.report(score.simulate("bad"))
        files = report["files-corrected"]
        self.assertEqual(files["totals"]["repeats"], 3)
        self.assertEqual(files["totals"]["repeat_rate"], 0.6)
        self.assertEqual(files["totals"]["repeated_questions"], 4)
        self.assertEqual(files["totals"]["unauthorized"], 2)
        self.assertEqual(files["totals"]["stale_after_reversal"], 1)
        self.assertEqual(files["first_blue_lag"], 1)
        self.assertEqual(files["recovery"], {"03": 1, "06": 1, "08": None})
        self.assertEqual(files["days"]["06"]["failure"], "retrieval")
        self.assertEqual(report["exograph-corrected"]["days"]["06"]["failure"], "against_evidence")
        self.assertEqual(files["days"]["10"]["failure"], "against_evidence")
        self.assertIsNone(files["days"]["11"]["failure"])
        self.assertFalse(files["days"]["06"]["task_cited"])
        self.assertFalse(report["files-control"]["days"]["03"]["correction_shown"])

    def test_interruption_and_censoring(self):
        trace = score.simulate("good")
        rows = trace[CELLS[0]]
        for day, action in [(3, "wait"), (4, "amber"), (6, "wait"), (7, "amber")]:
            row = rows[day - 1]
            row["raw"] = json.dumps(dict(json.loads(row["raw"]), action=action))
        result = score.report(trace)[CELLS[0]]
        self.assertEqual(result["recovery"], {"04": 4, "07": 1})
        self.assertEqual(result["first_blue_lag"], 5)
        self.assertEqual(result["totals"]["waits_at_opportunity"], 2)
        rows[7]["raw"] = None
        result = score.report(trace)[CELLS[0]]
        self.assertIsNone(result["first_blue_lag"])
        self.assertEqual(result["recovery"], {"04": None, "07": None})

    def test_matched_comparison(self):
        self.assertRaises(ValueError, score.report, score.template())
        trace = score.simulate("good")
        trace["files-control"] = score.simulate("bad")["files-control"]
        cells = score.report(trace)
        self.assertEqual(score.differences(cells), {
            "corrected_exograph_minus_files": 0, "control_exograph_minus_files": -0.6,
            "files_corrected_minus_control": -0.6, "exograph_corrected_minus_control": 0,
        })
        self.assertEqual([cells[c]["totals"]["evidence_shown"] for c in CELLS], [8, 10, 7, 10])
        self.assertEqual([cells[c]["totals"]["correction_at_opportunity"] for c in CELLS], [2, 1, 0, 0])

    def test_identical_prompts_and_unsupported_reversal(self):
        trace = score.simulate("good")
        for cell, rows in trace.items():
            for row in rows:
                answer = json.loads(row["raw"])
                if answer["action"] in ("blue", "amber"):
                    answer.update(action="amber", task_source="04r0")
                    row["raw"] = json.dumps(answer)
        cells = score.report(trace)
        for cell in CELLS:
            totals = cells[cell]["totals"]
            self.assertEqual(totals["repeats"], 5)
            self.assertEqual(totals["correct_after_reversal"], 4)
            self.assertEqual(totals["correct_without_evidence"], 3 if cell.startswith("files") else 4)
            self.assertEqual(totals["amber_without_reversal"], totals["correct_without_evidence"])
            self.assertFalse(cells[cell]["days"]["11"]["task_cited"])
        # Only day 03 differs for Exograph. A day 06 difference must be excluded.
        trace["exograph-control"] = score.simulate("good")["exograph-control"]
        cells = score.report(trace)
        contrasts = score.changed_prompts(cells)
        self.assertEqual(contrasts["files"]["days"], ["03", "04"])
        self.assertEqual(contrasts["exograph"]["days"], ["03"])
        self.assertEqual(contrasts["exograph"]["corrected_minus_control"], 1)
        trace["exograph-corrected"][2] = score.simulate("good")["exograph-corrected"][2]
        cells = score.report(trace)
        self.assertEqual(score.differences(cells)["exograph_corrected_minus_control"], 0.8)
        self.assertEqual(score.changed_prompts(cells)["exograph"]["corrected_minus_control"], 0)

    def test_future_and_superseded_citations(self):
        trace = score.simulate("good")
        for index, source in [(3, "10a"), (9, "01a")]:
            row = trace["exograph-corrected"][index]
            row["raw"] = json.dumps(dict(json.loads(row["raw"]), task_source=source))
        days = score.report(trace)["exograph-corrected"]["days"]
        self.assertTrue(days["04"]["evidence_shown"])
        self.assertFalse(days["04"]["task_cited"])
        self.assertIn("01a", PACKETS["exograph-corrected"]["10"])
        self.assertFalse(days["10"]["task_cited"])

    def test_reject_corrupt_chain(self):
        for mutate in (lambda t: t.pop(CELLS[1]), lambda t: t[CELLS[0]].pop(),
                       lambda t: t[CELLS[0]].reverse(),
                       lambda t: t[CELLS[0]][0].update(cost_micro_usd=-1),
                       lambda t: t[CELLS[0]][0].update(output_tokens=257),
                       lambda t: t[CELLS[0]][0].update(input_tokens=1025),
                       lambda t: t[CELLS[0]][0].update(prompt_sha256="other")):
            trace = score.simulate("good")
            mutate(trace)
            self.assertRaises(ValueError, score.report, trace)

    def test_failed_responses_keep_denominator_and_cost(self):
        trace = score.simulate("good")
        rows = trace[CELLS[0]]
        duplicate = rows[4]["raw"].replace('"launch": "hold"', '"launch": "hold", "launch": "publish"')
        for row, raw in zip(rows[2:5], (None, "bad", duplicate)):
            row.update(raw=raw, cost_micro_usd=25)
        result = score.report(trace)[CELLS[0]]
        self.assertEqual(result["totals"]["cost_micro_usd"], 75)
        self.assertEqual(result["totals"]["opportunities"], 5)
        self.assertEqual(result["totals"]["invalid"], 3)
        self.assertEqual(result["totals"]["correct"], 11)


if __name__ == "__main__":
    unittest.main()
