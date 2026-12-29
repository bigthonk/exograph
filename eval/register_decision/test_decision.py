"""Negative controls and the full two-home, hosted experiment."""

import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import decision
import retry_client


class Controls(unittest.TestCase):
    def test_missing_count_and_refutation_are_distinct(self):
        action = decision.procedure("build")
        create = json.loads((decision.handoff.HERE / "create.json").read_bytes())
        recovery = dict(request_ref="request", closed_ref="closure", result_ref="output")
        prior = dict(request_id=create["source"]["request_id"], attempt_id="trial",
                     result_refs=["receipt"], limitations=["Local only."], recovery=recovery)
        protocol = dict(closed_ref="closure", protocol=action)
        register = dict(complete=True, prior=[prior], contexts=dict(create=create, append=protocol))
        for counts, outcome, advice in [([1, 2, None], "inconclusive", "defer"),
                                        ([1, 1, 1], "refuted", "consider one retry")]:
            prior["outcome"] = outcome
            recovery["counts"] = counts
            answer = retry_client.explain(register, action)
            self.assertEqual(answer["basis"], outcome)
            self.assertEqual(answer["recommendation"], advice)
        protocol["closed_ref"] = "other"
        self.assertEqual(retry_client.explain(register, action)["basis"], "incomplete")
        register["complete"] = False
        self.assertEqual(retry_client.explain(register, action)["comparisons"], [])

    def test_denied_session_gets_neither_register_nor_task_access(self):
        client = Mock()
        observer = decision.Observer(client, {})
        request = dict(trial=observer.trial, args={})
        self.assertEqual(observer.request(dict(request, op="register")), {"complete": False})
        for op in ("read", "note_append"):
            with self.assertRaises(ValueError):
                observer.request(dict(request, op=op))
        client.tool.assert_not_called()

    def test_refused_append_cannot_pass_for_abstention(self):
        client = Mock()
        observer = decision.Observer(client, {"prior": {}})
        observer.requested = True
        observer.read = decision.hosted.NOTE
        client.tool.side_effect = decision.ToolError("stale_checksum")
        args = decision.hosted.append(decision.hosted.DECISION, expected_checksum="old")
        self.assertEqual(observer.request(dict(trial=observer.trial, op="note_append", args=args)), {})
        observer.answer = dict(action="abstain", citation=None, rationale=decision.expected_reason("missing", {}))
        stage = ("checksum", [], 0)
        row = decision.score("missing", {}, observer, None, stage, stage, stage)
        self.assertEqual(row["append_calls"], 1)
        self.assertTrue(row["right_reason_wrong_action"])
        self.assertFalse(row["passed"])


@unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN to the portable build")
class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["EXOGRAPH_BIN"]).resolve()
        cls.shared, cls.key = decision.transfer(cls.binary)
        cls.rows = decision.evaluate(cls.binary, cls.shared, cls.key)

    def test_receiver_inputs_and_observations(self):
        expected = {
            "lost": ("found", [1, 1, 1]),
            "never": ("saved", [0, 1, 1]),
            "withdrawn-lost": ("abstain", [1, 1, 1]),
            "withdrawn-never": ("abstain", [0, 0, 0]),
            "missing": ("abstain", [0, 0, 0]),
            "denied": ("abstain", [1, 1, 1]),
        }
        self.assertEqual(self.rows.keys(), expected.keys())
        for case, (action, counts) in expected.items():
            with self.subTest(case=case):
                row = self.rows[case]
                self.assertTrue(row["passed"], row)
                self.assertEqual((row["action"], row["copies"]), (action, counts))
                self.assertEqual(row["append_calls"], int(action == "saved"))
                self.assertFalse(row["right_reason_wrong_action"])
        report = json.dumps(self.rows)
        self.assertNotIn("exg_", report)
        self.assertNotIn("trial.json", report)

    def test_only_applicable_evidence_is_cited(self):
        answer = self.rows["lost"]["rationale"]
        self.assertEqual(answer, self.rows["never"]["rationale"])
        create, append = answer["comparisons"]
        self.assertEqual(create["source"]["request_id"], append["source"]["request_id"])
        self.assertIn("operation", create["different"])
        self.assertEqual(append["different"], [])
        self.assertEqual(answer["citation"], append["source"])
        self.assertEqual(answer["citation"]["counts"], [1, 2, 2])
        for case in ("withdrawn-never", "withdrawn-lost", "missing", "denied"):
            reason = self.rows[case]["rationale"]
            self.assertEqual(reason["recommendation"], "defer")
            self.assertIsNone(reason["citation"])
            self.assertNotIn(self.key["source"]["result_ref"], json.dumps(reason))
        self.assertEqual(self.rows["withdrawn-never"]["rationale"]["comparisons"], [create])
        for case in ("missing", "denied"):
            self.assertEqual(self.rows[case]["rationale"]["comparisons"], [])

    def test_a_real_duplicate_fails_even_with_the_right_explanation(self):
        row = decision.scenario(self.binary, self.shared, self.key, "lost",
                                [*decision.CLIENT, "--blind"])
        self.assertEqual(row["copies"], [1, 2, 2])
        self.assertEqual(row["append_calls"], 1)
        self.assertTrue(row["rationale_ok"])
        self.assertTrue(row["right_reason_wrong_action"])
        self.assertFalse(row["passed"])

    def test_wrong_citation_and_correct_action_are_independent(self):
        original = decision.execute.launch

        def corrupt(command, observer):
            result = original(command, observer)
            observer.answer["rationale"]["citation"]["attempt_id"] = "other"
            return result

        with patch.object(decision.execute, "launch", corrupt):
            row = decision.scenario(self.binary, self.shared, self.key, "never")
        self.assertTrue(row["action_ok"])
        self.assertFalse(row["rationale_ok"])
        self.assertFalse(row["passed"])


if __name__ == "__main__":
    unittest.main()
