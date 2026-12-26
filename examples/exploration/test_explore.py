"""Offline evaluation of question selection and the handoff to a human."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import explore


HERE = Path(__file__).resolve().parent


def sample():
    return json.loads((HERE / "sample.json").read_text(encoding="utf-8"))


def candidates(snapshot):
    report = explore.propose(snapshot)
    if report["coverage"] != "complete":
        raise AssertionError("Expected a complete search")
    return report["candidates"]


def tests(snapshot):
    return [item["request"]["test_id"] for item in candidates(snapshot)]


class Exploration(unittest.TestCase):
    def setUp(self):
        self.data = sample()
        self.policy = self.data["policy"]

    def test_origins_in_continuity_lift(self):
        timeline = HERE.parents[1] / "eval/continuity/timeline-v1.json"
        story = json.loads(timeline.read_text(encoding="utf-8"))
        records = {}
        for window in story["windows"]:
            for source in window["sources"]:
                if "lift" in source["messages"][0].lower():
                    records[source["title"]] = source
            expected = story["expected"][window["cutoff"]]["lift"]
            self.assertEqual(len(records), expected["reports"])
            origins = explore.origins(records)
            self.assertEqual({ref + " m1" for ref in origins.values()}, set(expected["origins"]))

    def test_new_cross_project_question(self):
        first = candidates(self.data)[0]
        self.assertEqual(set(first), {
            "request", "novelty_reason", "estimated_resources", "stop_condition",
        })
        self.assertEqual(first["estimated_resources"], {"minutes": 6})
        request = first["request"]
        self.assertEqual(set(request), {
            "version", "id", "question", "decision_refs", "evidence_refs",
            "hypotheses", "test_id", "outcome_rules", "max_attempts",
        })
        self.assertEqual(request["version"], 1)
        self.assertEqual(request["max_attempts"], 1)
        self.assertEqual(request["test_id"], "retry_after_ack_loss")
        self.assertEqual(request["decision_refs"], [])
        self.assertEqual(request["evidence_refs"], ["a1", "b1", "c1"])
        for name in ("Quill", "Atlas", "Loft"):
            self.assertIn(name, first["novelty_reason"])
        self.assertEqual(len(set(request["hypotheses"])), 2)
        self.assertEqual(request["outcome_rules"],
                         {"single_save": "refuted", "duplicate_save": "supported"})
        self.assertIn("minutes", first["stop_condition"])
        self.data["records"].reverse()
        self.assertEqual(first, candidates(self.data)[0])

    def test_caps_and_topic_boundary(self):
        self.assertEqual(tests(self.data), ["retry_after_ack_loss", "rename"])
        self.policy.update(minutes=20)
        self.assertEqual(tests(self.data), ["retry_after_ack_loss", "rename"])
        self.policy.update(per_topic=2, minutes=9)
        self.assertEqual(tests(self.data), ["retry_after_ack_loss"])
        self.policy.update(per_topic=2, minutes=20)
        self.assertEqual(tests(self.data), ["retry_after_ack_loss", "rename", "restart"])
        self.policy.update(topics=["writes"], limit=1)
        self.assertEqual(tests(self.data), ["retry_after_ack_loss"])
        self.policy.update(topics=["search"])
        self.assertEqual(tests(self.data), ["rename"])
        self.policy.update(topics=["writes", "search"], minutes=4)
        self.assertEqual(tests(self.data), ["rename"])
        self.policy.update(minutes=0)
        self.assertEqual(tests(self.data), [])

    def test_copy_and_coincidence_do_not_count(self):
        self.policy.update(topics=["writes"])
        self.data["records"] = [row for row in self.data["records"]
                                if row["ref"] in {"a1", "copy", "d1"}]
        self.data["readable_refs"] = ["a1", "copy", "d1"]
        self.data["records"][1].update(project="Atlas", trigger="retry_after_ack_loss",
                                      symptom="duplicate_save", seq=100)
        self.assertEqual(explore.propose(self.data),
                         {"coverage": "complete", "candidates": [], "prior": []})

    def test_missing_source_and_copy_cycle(self):
        self.data["records"].append(dict(self.data["records"][0], ref="unavailable"))
        for target in ("unavailable", "copy"):
            self.data["records"][3]["repeats"] = target
            report = explore.propose(self.data)
            self.assertEqual(report, {"coverage": "incomplete", "candidates": [], "prior": []})

    def test_no_silent_truncation_of_evidence(self):
        for i in range(30):
            if i == 29:
                self.assertEqual(len(candidates(self.data)[0]["request"]["evidence_refs"]), 32)
            ref = f"extra-{i}"
            self.data["readable_refs"].append(ref)
            self.data["records"].append(dict(self.data["records"][0], ref=ref, seq=9 + i))
        self.assertEqual(explore.propose(self.data),
                         {"coverage": "incomplete", "candidates": [], "prior": []})

    def test_incomplete_input_is_not_an_empty_search(self):
        for change in ({"complete": 1}, {"history": None}, {"records": []},
                       {"policy": dict(self.policy, minutes=True)},
                       {"policy": dict(self.policy, topics=["Writes"])},
                       {"records": self.data["records"] * 2}):
            report = explore.propose(dict(self.data, **change))
            self.assertEqual(report, {"coverage": "incomplete", "candidates": [], "prior": []})

    def test_long_ref_and_indirect_cycle(self):
        self.data["records"].append({"ref": "second", "repeats": "copy"})
        self.data["readable_refs"].append("second")
        self.data["records"][3]["repeats"] = "second"
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")
        self.data["records"][3]["repeats"] = "a1"
        self.assertEqual(explore.propose(self.data)["coverage"], "complete")
        self.data["records"][0]["ref"] = "x" * 257
        self.data["readable_refs"][0] = "x" * 257
        self.data["records"][3]["repeats"] = "x" * 257
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def test_outside_scope_cannot_change_output(self):
        self.policy["projects"] = ["Atlas", "Quill"]
        before = explore.propose(self.data)
        self.assertNotIn("Loft", json.dumps(before))
        self.data["records"].append(dict(self.data["records"][0], ref="private", seq=50))
        self.assertEqual(explore.propose(self.data), before)
        self.data["complete"] = False
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def remember(self, outcome):
        request = candidates(self.data)[0]["request"]
        request["question"] = "Can a save happen twice?"
        request["id"] = "other-wording"
        request["evidence_refs"][0] = "copy"
        entry = {"request": request}
        if outcome:
            self.data["readable_context_refs"] = ["trial"]
            entry["closed_seq"] = 9
            entry["result"] = {
                "version": 1, "request_id": request["id"], "attempt_id": "run1",
                "outcome": outcome, "result_refs": ["trial"], "limitations": ["Synthetic"],
            }
        self.data["history"].append(entry)

    def test_pending_and_completed_paraphrases(self):
        for outcome in (None, "refuted", "supported", "inconclusive", "failed"):
            with self.subTest(outcome=outcome):
                self.data["history"].clear()
                self.remember(outcome)
                original = copy.deepcopy(self.data)
                report = explore.propose(self.data)
                self.assertNotIn("retry_after_ack_loss", tests(self.data))
                self.assertEqual(report["prior"][0]["outcome"], outcome or "pending")
                self.assertEqual(report["prior"][0]["evidence_refs"], ["a1", "b1", "c1"])
                if outcome:
                    self.assertEqual(report["prior"][0]["result_refs"], ["trial"])
                    self.assertEqual(report["prior"][0]["limitations"], ["Synthetic"])
                    self.assertEqual(report["prior"][0]["attempt_id"], "run1")
                self.assertEqual(report["prior"][0]["request_id"], "other-wording")
                self.assertEqual(self.data, original)

    def test_counterevidence_does_not_count_as_another_failure(self):
        self.data["records"][2]["symptom"] = "single_save"
        self.data["records"][1]["symptom"] = "single_save"
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["records"][1]["symptom"] = "duplicate_save"
        self.policy["topics"] = ["writes"]
        proposal = candidates(self.data)[0]
        self.assertIn("single_save", proposal["novelty_reason"])
        self.assertIn("c1", proposal["request"]["evidence_refs"])

    def test_shared_request_can_cite_both_sides(self):
        self.remember(None)
        self.data["readable_refs"].append("s1")
        self.data["records"].append(dict(self.data["records"][1], ref="s1", seq=8,
                                         symptom="single_save"))
        self.data["readable_context_refs"] = ["decision"]
        self.data["history"][0]["request"].update(
            evidence_refs=["a1", "s1"], decision_refs=["decision"])
        self.assertEqual(tests(self.data), ["rename"])
        self.assertEqual(explore.propose(self.data)["prior"][0]["outcome"], "pending")

    def test_a_trial_cannot_reopen_itself(self):
        self.remember("supported")
        self.data["readable_refs"].extend(["trial", "replay"])
        self.data["records"].extend([dict(self.data["records"][0], ref="trial", seq=10),
                                     {"ref": "replay", "repeats": "trial"}])
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["records"][-2]["symptom"] = "single_save"
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["records"][-2]["project"] = "Elsewhere"
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def test_trial_without_measurement_does_not_hide_other_questions(self):
        for outcome in ("failed", "inconclusive"):
            self.data = sample()
            self.remember(outcome)
            self.data["readable_refs"].append("trial")
            self.data["records"].append(dict(self.data["records"][0], ref="trial",
                                             seq=9, symptom="timeout"))
            self.assertEqual(tests(self.data), ["rename"])
            self.assertEqual(explore.propose(self.data)["prior"][0]["outcome"], outcome)

    def test_a_trial_output_cannot_be_its_own_input(self):
        self.remember("refuted")
        self.data["readable_context_refs"].append("a1")
        self.data["history"][0]["result"]["result_refs"].append("a1")
        # The request cites a copy of a1.
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def test_a_later_success_alone_does_not_reopen_a_failure_pattern(self):
        self.remember("supported")
        self.data["readable_refs"].append("s1")
        self.data["records"].append(dict(self.data["records"][1], ref="s1", seq=10,
                                         symptom="single_save"))
        self.assertNotIn("retry_after_ack_loss", tests(self.data))

    def test_tied_closures_do_not_depend_on_input_order(self):
        self.remember("refuted")
        second = copy.deepcopy(self.data["history"][0])
        second["request"]["id"] = "second"
        second["result"].update(request_id="second", attempt_id="run2", outcome="failed")
        self.data["history"].append(second)
        self.data["readable_refs"].append("fresh")
        self.data["records"].append(dict(self.data["records"][0], ref="fresh", seq=10))
        first = candidates(self.data)[0]
        self.data["history"].reverse()
        self.assertEqual(first, candidates(self.data)[0])

    def test_only_later_independent_observation_reopens(self):
        first_id = candidates(self.data)[0]["request"]["id"]
        self.remember("refuted")
        row = dict(self.data["records"][0], ref="fresh", seq=1)
        self.data["records"].append(row)
        self.data["readable_refs"].append("fresh")
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        row.update(seq=9)
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        row.update(seq=10, repeats="b1")
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        del row["repeats"]
        reopened = candidates(self.data)[0]
        self.assertNotEqual(first_id, reopened["request"]["id"])
        self.assertIn("fresh", reopened["request"]["evidence_refs"])
        self.assertIn("refuted", reopened["novelty_reason"])
        self.assertIn("fresh", reopened["novelty_reason"])
        self.assertEqual(explore.propose(self.data)["prior"][0]["outcome"], "refuted")
        del self.data["history"][0]["result"]
        del self.data["history"][0]["closed_seq"]
        self.assertNotIn("retry_after_ack_loss", tests(self.data))

    def test_latest_closure_wins_in_either_order(self):
        self.remember("refuted")
        self.data["readable_refs"].append("fresh")
        self.data["records"].append(dict(self.data["records"][0], ref="fresh", seq=10))
        request = candidates(self.data)[0]["request"]
        self.data["history"].append({"request": request})
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["history"][-1].update(closed_seq=11, result={
            "version": 1, "request_id": request["id"], "attempt_id": "run2",
            "outcome": "failed", "result_refs": [], "limitations": ["Timeout"],
        })
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["history"].reverse()
        self.assertNotIn("retry_after_ack_loss", tests(self.data))
        self.data["readable_refs"].append("another")
        self.data["records"].append(dict(self.data["records"][0], ref="another", seq=12))
        reason = candidates(self.data)[0]["novelty_reason"]
        self.assertIn("refuted", reason)
        self.assertIn("failed", reason)

    def test_inconsistent_history(self):
        self.remember("refuted")
        entry = self.data["history"][0]
        self.data["history"].append(copy.deepcopy(entry))
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")
        self.data["history"].pop()
        entry["closed_seq"] = 2
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")
        entry["closed_seq"] = 9
        entry["request"]["evidence_refs"].append("a3")
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def test_missing_or_wrong_result_cannot_become_a_negative(self):
        self.remember("refuted")
        entry = self.data["history"][0]
        result = entry["result"]
        for change in ({"result_refs": ["hidden"]}, {"result_refs": []},
                       {"request_id": "unrelated"}, {"outcome": "no_data"}):
            entry["result"] = dict(result, **change)
            self.assertEqual(explore.propose(self.data),
                             {"coverage": "incomplete", "candidates": [], "prior": []})
        entry["result"] = result
        del result["limitations"]
        self.assertEqual(explore.propose(self.data)["coverage"], "incomplete")

    def test_partial_history_does_not_leak_or_reissue_work(self):
        self.remember("refuted")
        self.policy["topics"] = ["search"]
        self.assertEqual(tests(self.data), ["rename"])
        self.assertEqual(explore.propose(self.data)["prior"], [])
        self.policy.update(projects=["Atlas", "Quill"], topics=["writes"])
        self.assertEqual(explore.propose(self.data),
                         {"coverage": "incomplete", "candidates": [], "prior": []})

    def test_disjoint_projects_cannot_bypass_history(self):
        for outcome in (None, "refuted"):
            self.data = sample()
            self.data["policy"]["projects"] = ["Quill", "Atlas"]
            self.remember(outcome)
            self.data["records"].append(dict(self.data["records"][0],
                                             ref="e1", project="Dune", seq=9))
            self.data["readable_refs"].append("e1")
            self.data["policy"]["projects"] = ["Loft", "Dune"]
            self.assertEqual(explore.propose(self.data),
                             {"coverage": "incomplete", "candidates": [], "prior": []})

    def test_command_reads_only_stdin(self):
        with tempfile.TemporaryDirectory() as home:
            command = [sys.executable, "-I", str(HERE / "explore.py")]
            result = subprocess.run(command, cwd=home, env={"HOME": home}, text=True,
                                    input=json.dumps(self.data), capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout), explore.propose(self.data))
            self.data["complete"] = False
            result = subprocess.run(command, cwd=home, env={"HOME": home}, text=True,
                                    input=json.dumps(self.data), capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["coverage"], "incomplete")
            for invalid in ('{"private": 0, "private": 1}', '{"private"'):
                result = subprocess.run(command, cwd=home, env={"HOME": home}, text=True,
                                        input=invalid, capture_output=True)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "Invalid snapshot JSON\n")
            self.assertEqual(list(Path(home).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
