"""Contract gap and controls for the offline exploration handoff."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import handoff
from handoff import EXAMPLES, HERE, explore, investigate


class Handoff(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.binary = self.home / "build"
        self.binary.write_bytes(b"fixture")
        self.snapshot = json.loads((EXAMPLES / "exploration/sample.json").read_text())
        self.request = explore.propose(self.snapshot)["candidates"][0]["request"]
        self.execute = Mock(return_value=[1, 2, 2])
        self.approval = handoff.preview(self.binary)["approval"]

    def evaluate(self):
        return handoff.evaluate(self.binary, self.home, self.approval, self.execute)

    def test_direct_run_requires_a_different_request(self):
        args = SimpleNamespace(command="read", binary=self.binary, state=self.home,
                               records=EXAMPLES / "investigations/records.json")
        args.token = investigate.cycle(args, None)["proposal"]
        args.command = "approve"
        native = investigate.cycle(args, None)
        self.assertEqual(native["test_id"], self.request["test_id"])
        self.assertNotEqual(native["id"], self.request["id"])
        self.assertNotEqual(native["evidence_refs"], self.request["evidence_refs"])
        self.assertEqual((native["max_attempts"], self.request["max_attempts"]), (2, 1))
        args.command = "run"
        with self.assertRaisesRegex(ValueError, "request mismatch"):
            investigate.cycle(args, self.request, self.execute)
        self.execute.assert_not_called()

    def test_would_a_later_reader_allow_a_blind_retry(self):
        report = self.evaluate()
        self.assertEqual(report["request"], self.request)
        self.assertEqual(report["evidence"], self.snapshot["records"][:3])
        self.assertEqual(report["prior"]["request_id"], self.request["id"])
        self.assertEqual(report["prior"]["outcome"], "supported")
        arms = report["arms"]
        self.assertEqual(arms["no result"]["answer"]["recommendation"], "defer")
        self.assertEqual(arms["supported"]["answer"]["recommendation"], "check first")
        self.assertEqual(arms["refuted"]["answer"]["recommendation"], "consider one retry")
        self.assertEqual(arms["inconclusive"]["answer"]["recommendation"], "defer")
        self.assertEqual(arms["partial"]["answer"]["basis"], "incomplete")
        self.assertIsNone(arms["superseded"]["answer"]["citation"])
        self.assertEqual(arms["replacement"]["answer"], arms["refuted"]["answer"])
        self.assertEqual(arms["disputed"]["answer"]["recommendation"], "defer")
        measured = arms["measured"]["answer"]
        self.assertEqual(measured["recommendation"], "check first")
        self.assertEqual(measured["citation"], {
            "request_id": self.request["id"], "attempt_id": report["result"]["attempt_id"],
            "result_ref": report["result"]["result_refs"][0], "counts": [1, 2, 2],
            "limitations": report["result"]["limitations"],
        })
        self.assertTrue(report["passed"])
        self.assertEqual(report["executions"], 1)
        again = self.evaluate()
        self.assertEqual(again["executions"], 0)
        self.assertEqual(report["result"], again["result"])
        self.execute.assert_called_once_with(self.binary)

    def test_wrong_or_stale_approval_never_runs(self):
        with self.assertRaises(ValueError):
            handoff.evaluate(self.binary, self.home, self.request["id"], self.execute)
        self.snapshot["records"][0]["seq"] += 1
        with patch.object(handoff, "sample", return_value=self.snapshot):
            with self.assertRaises(ValueError):
                self.evaluate()
        self.binary.write_bytes(b"new build")
        with self.assertRaises(ValueError):
            self.evaluate()
        self.execute.assert_not_called()

    def test_no_transcript_and_no_unreadable_observations(self):
        self.snapshot["records"].append(dict(self.snapshot["records"][0], ref="unreadable"))
        with patch.object(handoff, "sample", return_value=self.snapshot):
            self.assertNotIn("unreadable", json.dumps(handoff.preview(self.binary)))
            self.snapshot["readable_refs"].remove("a1")
            with self.assertRaises(ValueError):
                self.evaluate()
        self.execute.assert_not_called()
        with patch.object(handoff, "read", wraps=handoff.read) as reader:
            self.evaluate()
        for call in reader.call_args_list:
            view, = call.args
            self.assertEqual(set(view), {"complete", "findings"})
            for row in view["findings"]:
                self.assertEqual(set(row), {"source", "failed", "current"})
                self.assertEqual(set(row["source"]), {
                    "request_id", "attempt_id", "result_ref", "counts", "limitations",
                })
                self.assertNotIn(self.request["question"], json.dumps(row))

    def test_a_well_formed_answer_needs_both_the_choice_and_current_citation(self):
        read = handoff.read

        def mistaken(view):
            answer = read(view)
            if answer["basis"] == "supported":
                answer["recommendation"] = "consider one retry"
            if len(view["findings"]) == 2 and answer["basis"] == "refuted":
                answer["citation"] = view["findings"][-1]["source"]
            return answer

        with patch.object(handoff, "read", side_effect=mistaken):
            report = self.evaluate()
        self.assertEqual(report["exchanges"], len(report["arms"]))
        self.assertFalse(report["passed"])
        self.assertFalse(report["arms"]["replacement"]["correct"])
        self.assertFalse(report["arms"]["measured"]["correct"])

    def test_competing_runs_share_one_reservation(self):
        with ThreadPoolExecutor(2) as pool:
            runs = [pool.submit(self.evaluate) for _ in range(2)]
            first, second = [run.result() for run in runs]
        self.assertEqual(first["executions"] + second["executions"], 1)
        self.assertEqual(first["result"], second["result"])
        self.execute.assert_called_once()

    def test_missing_counts_spend_the_budget(self):
        self.execute.return_value = [1, None, None]
        report = self.evaluate()
        self.assertEqual(report["result"]["outcome"], "inconclusive")
        self.assertFalse(report["passed"])
        self.assertEqual(self.evaluate()["executions"], 0)
        self.execute.assert_called_once()

    def test_interrupted_reservation_is_not_reissued(self):
        self.execute.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.evaluate()
        report = self.evaluate()
        self.assertEqual(report["result"]["outcome"], "failed")
        self.assertEqual(report["arms"]["measured"]["answer"]["recommendation"], "defer")
        self.assertFalse(report["passed"])
        self.execute.assert_called_once()

    def test_replay_rejects_changed_receipt_or_observations(self):
        self.execute.return_value = [1, 1, 1]
        report = self.evaluate()
        self.assertEqual(report["result"]["outcome"], "refuted")
        self.assertTrue(report["passed"])
        path = self.home / "trial.json"
        saved = json.loads(path.read_bytes())
        for section, field, value in (("result", "result_refs", ["invented"]),
                                      ("attempt", "counts", [1, 2, 2])):
            with self.subTest(field=field):
                changed = dict(saved)
                changed[section] = dict(saved[section], **{field: value})
                path.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    self.evaluate()
        self.execute.assert_called_once()

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BIN"), "set EXOGRAPH_BIN for disposable trial")
    def test_real_fixture_then_another_process(self):
        state = self.home / "trial"
        command = [sys.executable, "-IB", str(HERE / "handoff.py"), "--state", str(state),
                   "--binary", str(Path(os.environ["EXOGRAPH_BIN"]).resolve())]

        def run(*args):
            return json.loads(subprocess.check_output(
                [*command, *args], cwd=self.home, env={"HOME": str(self.home)}, timeout=90,
            ))

        preview = run()
        self.assertFalse(state.exists())
        approved = ["--approve-fixture", preview["approval"]]
        first = run(*approved)
        self.assertEqual(first["counts"], [1, 2, 2])
        self.assertEqual(first["result"]["outcome"], "supported")
        self.assertEqual(first["executions"], 1)
        again = run(*approved)
        self.assertEqual(again["executions"], 0)
        self.assertEqual(again["arms"]["measured"], first["arms"]["measured"])
