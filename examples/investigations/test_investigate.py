"""Offline controls and a fresh-process test with the portable Exograph binary."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import investigate

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BIN")


class Controls(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.state = Path(home.name)
        self.records = self.state / "records.json"
        self.binary = self.state / "build"
        self.binary.write_bytes(b"one")
        self.snapshot = json.loads((HERE / "records.json").read_text())
        self.rows = self.snapshot["records"]
        self.execute = Mock(return_value=[1, 2, 2])

    def call(self, command="read", token=None, data=None):
        self.records.write_text(json.dumps(self.snapshot))
        args = SimpleNamespace(command=command, token=token, state=self.state,
                               binary=self.binary, records=self.records)
        return investigate.cycle(args, data, self.execute)

    def approve(self):
        return self.call("approve", self.call()["proposal"])

    def test_only_a_current_dependency_can_commission(self):
        for index, change, reason in (
            (0, {"current": False}, "no current dependency"),
            (0, {"depends_on": "something_else"}, "no current dependency"),
            (0, {"vault": "org"}, "decision unavailable"),
            (2, {"current": False}, "no competing claims"),
            (2, {"predicts": "one"}, "no competing claims"),
            (2, {"decision_ref": "other"}, "no competing claims"),
            (2, {"test_id": "other"}, "no competing claims"),
            (2, {"vault": "org"}, "no competing claims"),
        ):
            with self.subTest(change=change):
                original = self.rows[index]
                self.rows[index] = dict(original, **change)
                view = self.call()
                self.assertEqual(view["status"], reason)
                self.assertNotIn("proposal", view)
                self.rows[index] = original
        self.snapshot["complete"] = False
        self.assertEqual(self.call(), {"status": "incomplete coverage"})

    def test_existing_evidence_and_missing_data(self):
        self.rows.pop(3)
        self.assertEqual(self.call()["evidence"], [])
        self.assertEqual(self.call()["status"], "needs approval")
        self.rows.append(dict(self.rows[1], kind="observation", id="e2", counts=[1, 1, 1]))
        view = self.call()
        self.assertEqual(view["status"], "already measured")
        self.assertNotIn("proposal", view)
        self.assertIn("One copy", view["assessment"])
        self.rows.append(dict(self.rows[-1], id="e3", counts=[1, 2, 2]))
        self.assertEqual(self.call()["status"], "human review")
        self.rows[-1]["counts"] = [True, 2, 2]
        with self.assertRaises(ValueError):
            self.call()

    def test_ambiguous_references(self):
        self.rows[-1]["id"] = "c1"
        self.assertNotIn("private", json.dumps(self.call()))
        self.rows[-1]["vault"] = "team/dock"
        with self.assertRaises(ValueError):
            self.call()

    def test_policy_and_fabrications(self):
        key = self.call()["proposal"]
        with self.assertRaises(ValueError):
            self.call("run", data={"id": key})
        request = self.approve()
        for edit in ({"version": True}, {"evidence_refs": ["private"]},
                     {"test_id": "other"}, {"max_attempts": 10}):
            with self.assertRaises(ValueError):
                self.call("run", data=dict(request, **edit))
        with self.assertRaises(ValueError):
            self.call("accept", data={"request_id": key, "outcome": "supported"})
        self.execute.assert_not_called()
        result = self.call("run", data=request)
        pending = self.call()
        self.assertEqual(pending["observations"], [])
        for edit in ({"version": 1.0}, {"outcome": "refuted"}, {"request_id": "other"},
                     {"result_refs": ["private"]}, {"attempt_id": "other"},
                     {"limitations": []}, {"extra": True}):
            with self.assertRaises(ValueError):
                self.call("accept", data=dict(result, **edit))
            self.assertEqual(self.call(), pending)

    def test_stale_snapshot_and_binary(self):
        request = self.approve()
        result = self.call("run", data=request)
        for index, edit in ((0, {"adopted": "A revision"}), (1, {"worker": "lark"}),
                            (3, {"counts": [1, 2, None]}), (3, {"vault": "person/alice"})):
            original = self.rows[index]
            self.rows[index] = dict(original, **edit)
            with self.assertRaises(ValueError):
                self.call("approve", request["id"])
            with self.assertRaises(ValueError):
                self.call("accept", data=result)
            self.assertNotIn("pending", self.call())
            self.rows[index] = original
        self.binary.write_bytes(b"two")
        with self.assertRaises(ValueError):
            self.call("accept", data=result)
        self.assertNotEqual(self.call()["proposal"], request["id"])

    def test_unchanged_evidence_and_repeated_delivery(self):
        request = self.approve()
        self.execute.return_value = [1, 1, 1]
        result = self.call("run", data=request)
        self.assertEqual(result["outcome"], "refuted")
        after = self.call("accept", data=result)
        self.rows[-1]["worker"] = "another-private-worker"
        self.rows.reverse()
        self.assertEqual(self.call("approve", request["id"])["status"], "already issued")
        self.assertEqual(self.call("run", data=request), result)
        self.assertEqual(self.call("accept", data=result)["status"], "already recorded")
        self.assertEqual(after, self.call())
        self.assertNotIn("retry", after)
        self.execute.assert_called_once()

    def test_result_from_another_ledger(self):
        request = self.approve()
        foreign = self.call("run", data=request)
        self.state = self.state / "other"
        self.state.mkdir()
        self.assertEqual(self.approve(), request)
        local = self.call("run", data=request)
        self.assertNotEqual(foreign["result_refs"], local["result_refs"])
        with self.assertRaises(ValueError):
            self.call("accept", data=foreign)
        self.assertEqual(self.call()["pending"], local)

    def test_inconclusive_then_failed_stops(self):
        self.execute.side_effect = [[1, 2, 1], subprocess.TimeoutExpired("test", 1)]
        request = self.approve()
        first = self.call("run", data=request)
        self.assertEqual(first["outcome"], "inconclusive")
        self.assertNotIn("retry", self.call())
        review = self.call("accept", data=first)
        self.assertEqual(self.call("run", data=request), first)
        self.execute.assert_called_once()
        second = self.call("retry", review["retry"])
        self.assertEqual(second["outcome"], "failed")
        with self.assertRaises(ValueError):
            self.call("accept", data=first)
        after = self.call("accept", data=second)
        self.assertEqual(after["status"], "escalated")
        self.assertEqual(len(after["observations"]), 2)
        self.assertNotIn("retry", after)
        with self.assertRaises(ValueError):
            self.call("retry", review["retry"])
        self.assertEqual(self.execute.call_count, 2)
        self.assertEqual(self.call(), after)

    def test_interruption_consumes_an_attempt(self):
        request = self.approve()
        self.execute.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.call("run", data=request)
        pending = self.call()["pending"]
        self.assertEqual(pending["outcome"], "failed")
        self.assertEqual(self.call("run", data=request), pending)
        self.execute.assert_called_once()

    def test_executor_failure_returns_a_receipt(self):
        request = self.approve()
        self.execute.side_effect = RuntimeError("internal diagnostic")
        result = self.call("run", data=request)
        self.assertEqual(result["outcome"], "failed")
        self.assertNotIn("internal diagnostic", json.dumps(result))
        self.assertEqual(self.call()["pending"], result)

    def test_changed_build_during_measurement_discards_counts(self):
        def replace(binary):
            binary.write_bytes(b"new build")
            return [1, 2, 2]

        request = self.approve()
        self.execute.side_effect = replace
        with self.assertRaises(ValueError):
            self.call("run", data=request)
        self.binary.write_bytes(b"one")
        self.assertEqual(self.call()["pending"]["outcome"], "failed")


class FreshReader(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)

    def cli(self, *args, data=None, binary=sys.executable, rejected=False):
        done = subprocess.run(
            [sys.executable, str(HERE / "investigate.py"), "--state", str(self.home / "state"),
             "--binary", binary, *args],
            input=json.dumps(data), text=True, capture_output=True, timeout=90,
            # A launcher may supply only a home, with no PATH.
            env={"HOME": str(self.home)},
        )
        if rejected:
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(done.stdout, "")
            self.assertNotIn("Traceback", done.stderr)
            return
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_human_gate(self):
        before = self.cli("read")
        self.assertEqual(before["status"], "needs approval")
        self.assertNotIn("request", before)
        self.assertEqual(self.cli("read"), before)
        request = self.cli("approve", before["proposal"])
        self.assertEqual(request["test_id"], "retry_after_ack_loss")
        self.assertEqual(request["decision_refs"], ["d1"])
        self.assertEqual(request["evidence_refs"], ["c1", "c2", "e1"])
        self.assertNotIn("private", json.dumps([before, request]))
        self.assertEqual(self.cli("approve", before["proposal"]), {"status": "already issued"})

    def test_concurrent_approvals_issue_once(self):
        token = self.cli("read")["proposal"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda key: self.cli("approve", key), [token, token]))
        self.assertEqual(replies.count({"status": "already issued"}), 1)
        self.assertIn(self.cli("read")["issued"], replies)

    def test_rejected_result_exits_nonzero(self):
        request = self.cli("approve", self.cli("read")["proposal"])
        before = self.cli("read")
        self.cli("accept", data={"request_id": request["id"], "outcome": "supported"},
                 rejected=True)
        self.assertEqual(self.cli("read"), before)

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN to exercise real writes")
    def test_did_my_write_land(self):
        def call(*args, data=None):
            return self.cli(*args, data=data, binary=BINARY)

        before = call("read")
        request = call("approve", before["proposal"])
        result = call("run", data=request)
        self.assertEqual(result["outcome"], "supported", result)
        self.assertEqual(call("read")["status"], "awaiting verification")
        call("accept", data=result)
        after = call("read")
        self.assertEqual(after["status"], "human review")
        self.assertEqual(after["adopted"], before["adopted"])
        self.assertEqual(after["claims"], before["claims"])
        self.assertEqual(after["observations"][0]["counts"], [1, 2, 2])
        self.assertEqual(after["observations"][0]["result"], result)
        self.assertIn("check", after["assessment"])
        self.assertEqual(call("approve", before["proposal"]), {"status": "already issued"})
        self.assertEqual(call("read"), after)
        print(json.dumps({"before": before, "request": request, "after": after}))


if __name__ == "__main__":
    unittest.main()
