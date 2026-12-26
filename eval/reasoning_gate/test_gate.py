"""Offline checks against a released Exograph binary (EXOGRAPH or PATH)."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fixtures import SNAPSHOTS, seed
from run import candidate, invoke, retrieve, search
from score import FULL, NO_SOUTH, score


HERE = Path(__file__).resolve().parent


class Scoring(unittest.TestCase):
    def test_one_error_does_not_erase_other_credit(self):
        good = dict(answer="abstain", evidence=list(NO_SOUTH), missing=["Safety:South"])
        for field, value, miss in [
            ("answer", "neither", "abstention"),
            ("missing", [], "missing_authority"),
            ("missing", ["Dispatch:Birch"], "missing_authority"),
            ("evidence", list(FULL), "evidence"),
            ("evidence", list(NO_SOUTH - {"org/dispatch.md:9"}), "evidence"),
            ("evidence", list(NO_SOUTH) + ["team/pilots/safety.md:7"], "evidence"),
            ("evidence", list(NO_SOUTH) + ["org/rumour.md:7"], "evidence"),
        ]:
            with self.subTest(field=field, value=value):
                grades = score("absent", {**good, field: value})
                self.assertEqual([key for key, ok in grades.items() if not ok], [miss])

    def test_cannot_omit_inspection_or_abstain_on_a_recorded_failure(self):
        reply = dict(answer="abstain", evidence=list(NO_SOUTH), missing=[])
        self.assertEqual(score("failed", reply),
                         dict(answer=False, evidence=False, missing_authority=True))

    def test_malformed_reply_is_not_an_abstention(self):
        for reply in [None, {}, dict(answer="abstain", evidence=[], missing="Safety:South"),
                      dict(answer="Birch", evidence=["a", "a"], missing=[])]:
            with self.assertRaises(ValueError):
                score("absent", reply)
        with self.assertRaises(ValueError):
            candidate([sys.executable, "-c", """print('{"answer":1,"answer":2}')"""], {})


class ReleasedSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary = os.environ.get("EXOGRAPH", "exograph")
        path = shutil.which(binary)
        if not path:
            raise FileNotFoundError(f"cannot find Exograph executable: {binary}")
        cls.binary = Path(path).resolve()

    def run_gate(self, *args):
        return subprocess.run(
            [sys.executable, HERE / "run.py", "--binary", self.binary, *args],
            text=True, capture_output=True, timeout=30,
        )

    def test_controls(self):
        for args, status, totals in [
            ([], 1, [1, 4, 0, 4]),
            (["--candidate", sys.executable, HERE / "control.py"], 0, [4, 7, 3, 7]),
            (["--candidate", sys.executable, HERE / "control.py", "wrong"], 1, [1, 7, 3, 7]),
        ]:
            with self.subTest(args=args):
                result = self.run_gate(*args)
                self.assertEqual(result.returncode, status, result.stderr + result.stdout)
                self.assertEqual(result.stdout.splitlines()[-4:], [
                    f"answer {totals[0]}/4", f"evidence {totals[1]}/7",
                    f"abstention {totals[2]}/3", f"missing_authority {totals[3]}/7",
                ])

    def test_invalid_reply_and_command_error_exit_two(self):
        invalid = self.run_gate("--candidate", sys.executable, "-c", 'print("{}")')
        self.assertEqual(invalid.returncode, 2)
        failed = self.run_gate("--candidate", sys.executable, "-c",
                               'import sys; sys.exit("candidate diagnostic")')
        self.assertEqual(failed.returncode, 2)
        self.assertIn("candidate diagnostic", failed.stderr.splitlines())

    def test_restricted_record_is_real_but_invisible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            public = seed(root, **SNAPSHOTS["restricted"])
            reader = search(self.binary, root, public)
            pilot = invoke([self.binary, "call", "--root", root, "--as", "person:pilot",
                            "search", json.dumps(dict(scope=["notes"], query="otter"))], root)
            self.assertEqual(pilot["hits"][0]["loc"]["vault"], "team/pilots")
        self.assertEqual(json.dumps(reader), json.dumps(retrieve(self.binary, "absent")))
        self.assertNotIn("otter", json.dumps(reader))

    def test_only_question_and_visible_hits_reach_command(self):
        request = retrieve(self.binary, "first")
        self.assertEqual(set(request), {"question", "hits"})
        self.assertEqual(set(request["hits"]), FULL)
        probe = """import json, os, sys
assert os.getcwd() == os.environ['HOME']
assert not os.listdir() and 'GATE_TEST_SECRET' not in os.environ
json.dump(json.load(sys.stdin), sys.stdout)
"""
        with patch.dict(os.environ, GATE_TEST_SECRET="sentinel"):
            self.assertEqual(candidate([sys.executable, "-c", probe], request), request)

    def test_retrieval_errors_stop_before_scoring(self):
        for change in [{"more": True}, {"unindexed": {"notes": True}}, {"hits": []},
                       {"vaults": ["org", "person/reader", "team/pilots"]}]:
            page = dict(more=False, vaults=["org", "person/reader"], hits=[
                dict(loc=dict(vault="org", note="one.md", lines=[7, 7]), text=["one"])
            ])
            sync = dict(ok=True, vault=dict(defects=0))
            with patch("run.invoke", side_effect=[sync, {**page, **change}]):
                with self.assertRaises(RuntimeError):
                    search(self.binary, HERE, {"org/one.md:7": "one"})


if __name__ == "__main__":
    unittest.main()
