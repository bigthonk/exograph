"""The published exploration request through the local investigation CLI."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import investigate

HERE = Path(__file__).resolve().parent
EXPLORATION = HERE.parent / "exploration"
BINARY = os.environ.get("EXOGRAPH_BIN")


class Import(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.snapshot = json.loads((EXPLORATION / "sample.json").read_bytes())
        self.request, = [p["request"] for p in self.propose()["candidates"]
                         if p["request"]["test_id"] == "retry_after_ack_loss"]
        self.source = self.home / "request.json"
        self.source.write_text(json.dumps(self.request))
        self.binary = self.home / "exograph"
        self.binary.write_text('#!/bin/sh\necho ran >> "$0.calls"\necho failed >&2\nexit 1\n')
        self.binary.chmod(0o700)
        self.execute = Mock(return_value=[1, 2, 2])

    def propose(self):
        return json.loads(subprocess.check_output(
            [sys.executable, "-IB", EXPLORATION / "explore.py"], cwd=self.home,
            env={"HOME": str(self.home)}, input=json.dumps(self.snapshot).encode(), timeout=10))

    def cli(self, *command, data=None, rejected=False):
        done = subprocess.run(
            [sys.executable, "-B", HERE / "investigate.py", "--state", self.home / "state",
             "--binary", self.binary, "--import-request", self.source, *command],
            input=json.dumps(data), text=True, capture_output=True, timeout=90,
            cwd=self.home, env={"HOME": str(self.home)})
        if rejected:
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(done.stdout, "")
            self.assertNotIn("Traceback", done.stderr)
            return
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def close(self, receipt):
        self.assertEqual(receipt["request_id"], self.request["id"])
        after = self.cli("accept", data=receipt)
        self.assertNotIn("retry", after)
        self.assertEqual(after, self.cli("read"))
        observation, = after["observations"]
        self.assertEqual(observation["result"], receipt)
        self.snapshot["readable_context_refs"] = receipt["result_refs"]
        self.snapshot["history"].append(dict(request=self.request, result=receipt, closed_seq=9))
        report = self.propose()
        self.assertEqual(report["coverage"], "complete")
        prior, = report["prior"]
        for key in ("request_id", "attempt_id", "outcome", "result_refs", "limitations"):
            self.assertEqual(prior[key], receipt[key])
        self.assertEqual([p["request"]["test_id"] for p in report["candidates"]], ["rename"])
        return observation["counts"]

    def test_failed_first_attempt_spends_the_only_grant(self):
        view = self.cli("read")
        self.assertEqual(view["request"], self.request)
        self.assertEqual(view["evidence"], self.snapshot["records"][:3])
        self.cli("run", data=self.request, rejected=True)
        self.cli("approve", self.request["id"], rejected=True)
        self.assertEqual(self.cli("approve", view["proposal"]), self.request)
        self.cli("run", data=dict(self.request, max_attempts=2), rejected=True)
        calls = self.home / "exograph.calls"
        self.assertFalse(calls.exists())
        with ThreadPoolExecutor(2) as pool:
            first, again = pool.map(lambda req: self.cli("run", data=req), [self.request] * 2)
        self.assertEqual(first, again)
        self.assertEqual(first["outcome"], "failed")
        self.cli("accept", data=dict(first, outcome="refuted"), rejected=True)
        self.assertIsNone(self.close(first))
        self.cli("retry", view["proposal"], rejected=True)
        self.assertEqual(self.cli("approve", view["proposal"]), {"status": "already issued"})
        self.assertEqual(self.cli("run", data=self.request), first)
        self.assertEqual(calls.read_text().splitlines(), ["ran"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for disposable writes")
    def test_installed_command_and_replay(self):
        shutil.copy2(BINARY, self.binary)
        request = self.cli("approve", self.cli("read")["proposal"])
        self.assertEqual(request, self.request)
        receipt = self.cli("run", data=request)
        self.assertEqual(receipt["outcome"], "supported")
        self.assertEqual(self.close(receipt), [1, 2, 2])
        self.assertEqual(self.cli("run", data=request), receipt)

    def call(self, command="read", token=None, data=None):
        args = SimpleNamespace(command=command, token=token, import_request=self.source,
                               state=self.home, binary=self.binary)
        return investigate.cycle(args, data, self.execute)

    def test_only_the_published_request_is_eligible(self):
        approval = self.call()["proposal"]
        for change in ({"version": True}, {"version": 1.0}, {"id": "../other"},
                       {"test_id": "rename"}, {"decision_refs": ["d1"]},
                       {"question": "other"}, {"hypotheses": ["other"]},
                       {"outcome_rules": {"single_save": "supported"}},
                       {"evidence_refs": ["a1", "b1"]}, {"evidence_refs": ["copy", "b1", "c1"]},
                       {"evidence_refs": ["b1", "a1", "c1"]},
                       {"evidence_refs": ["a1", "b1", "private"]}, {"extra": "private"},
                       *({"max_attempts": n} for n in (0, 2, True, 1.0))):
            with self.subTest(change=change):
                changed = dict(self.request, **change)
                original = json.dumps(changed)
                self.source.write_text(original)
                view = self.call()
                self.assertEqual(view["status"], "incompatible request")
                self.assertNotIn("private", json.dumps(view))
                self.assertNotIn("proposal", view)
                with self.assertRaises(ValueError):
                    self.call("approve", approval)
                with self.assertRaises(ValueError):
                    self.call("run", data=changed)
                self.assertEqual(self.source.read_text(), original)
        self.execute.assert_not_called()

    def test_stale_or_unreadable_premises(self):
        approval = self.call()["proposal"]
        self.call("approve", approval)
        sample = self.home / "sample.json"
        changed = self.snapshot["records"].copy()
        changed[0] = dict(changed[0], seq=8)
        with patch.object(investigate, "SAMPLE", sample):
            for edit in ({"records": changed}, {"complete": False},
                         {"readable_refs": self.snapshot["readable_refs"][1:]},
                         {"policy": dict(self.snapshot["policy"], minutes=0)}):
                sample.write_text(json.dumps(dict(self.snapshot, **edit)))
                self.assertNotIn("proposal", self.call())
                with self.assertRaises(ValueError):
                    self.call("run", data=self.request)
        self.execute.assert_not_called()

    def test_unavailable_proposer_blocks_approval(self):
        approval = self.call()["proposal"]
        with patch.dict(sys.modules, {"explore": None}):
            self.assertEqual(self.call(), {"status": "proposer unavailable"})
            with self.assertRaises(ValueError):
                self.call("approve", approval)
        self.execute.assert_not_called()

    def test_different_build_cannot_use_or_renew_approval(self):
        approval = self.call()["proposal"]
        self.call("approve", approval)
        self.binary.write_bytes(b"changed")
        self.assertEqual(self.call(), {"status": "stale approval"})
        preview, _ = investigate.imported_proposal(self.source, self.binary)
        self.assertNotEqual(preview["proposal"], approval)
        with self.assertRaises(ValueError):
            self.call("approve", preview["proposal"])
        with self.assertRaises(ValueError):
            self.call("run", data=self.request)
        with self.assertRaises(ValueError):
            self.call("approve", approval)
        self.execute.assert_not_called()

    def test_interrupted_attempt_and_ambiguous_replacement(self):
        self.call("approve", self.call()["proposal"])
        original = self.source.read_text()
        self.source.write_text('{"max_attempts":2,' + original[1:])
        self.assertEqual(self.call(), {"status": "invalid request JSON"})
        with self.assertRaises(ValueError):
            self.call("run", data=self.request)
        self.execute.assert_not_called()
        self.source.write_text(original)
        self.execute.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.call("run", data=self.request)
        first = self.call("run", data=self.request)
        self.assertEqual(first["outcome"], "failed")
        self.assertEqual(self.call("accept", data=first)["status"], "exhausted")
        self.execute.assert_called_once()

    def test_missing_counts_are_not_a_refutation(self):
        self.execute.return_value = [1, None, None]
        self.call("approve", self.call()["proposal"])
        first = self.call("run", data=self.request)
        self.assertEqual(first["outcome"], "inconclusive")
        self.assertNotIn("retry", self.call("accept", data=first))
        self.assertEqual(first, self.call("run", data=self.request))
        self.execute.assert_called_once()

    def test_verified_single_copy_refutes_the_duplicate(self):
        self.execute.return_value = [1, 1, 1]
        self.call("approve", self.call()["proposal"])
        receipt = self.call("run", data=self.request)
        self.assertEqual(receipt["outcome"], "refuted")
        self.assertEqual(self.call("accept", data=receipt)["status"], "complete")
        self.execute.assert_called_once()


if __name__ == "__main__":
    unittest.main()
