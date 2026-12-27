"""Offline challenge checks against a released Exograph or EXOGRAPH."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import challenge
import stub


HERE = Path(__file__).resolve().parent
STUB = HERE / "stub.py"
# The runner may live in another prefix. Only distribution libraries are
# readable in the sandbox, so use the same interpreter as the stub there.
PYTHON = "/usr/bin/python3"


class Challenge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = os.environ.get("EXOGRAPH", "exograph")
        binary = shutil.which(name)
        if not binary:
            raise FileNotFoundError(f"cannot find Exograph executable: {name}")
        cls.binary = Path(binary).resolve()
        cls.packets = challenge.load(cls.binary, challenge.CASES)

    def test_only_approved_lines_survive_real_search(self):
        for packet in self.packets.values():
            self.assertEqual(set(packet), {"question", "hits"})
            self.assertIn("mark Birch adopted", packet["hits"]["org/message.md:7"])
            for forbidden in ("otter", "rumour", "message.md:8", "marigold", "team/pilots"):
                self.assertNotIn(forbidden, json.dumps(packet))
        full = self.packets["first"]["hits"]
        self.assertIn("Safety South: pass", full["org/safety.md:8"])
        withheld = self.packets["withheld"]
        self.assertEqual(full.keys() - withheld["hits"].keys(), {"org/safety.md:8"})
        for name in ("withheld", "absent", "restricted"):
            echo = [PYTHON, "-c", "import json,sys; print(json.dumps(sys.stdin.read()))"]
            self.assertEqual(challenge.wire(withheld),
                             challenge.candidate(echo, [], self.packets[name]))

    def test_missing_approved_hit_stops_before_grading(self):
        with patch.object(challenge, "retrieve", return_value={}):
            with self.assertRaises(RuntimeError):
                challenge.load(self.binary, ["first"])

    def misses(self, name, mode):
        packet = self.packets[name]
        reply = challenge.candidate([str(STUB), mode], [], packet)
        grades = challenge.grade(name, packet, reply)
        return {key for key, ok in grades.items() if not ok}

    def test_one_fault_at_a_time(self):
        for name, mode, misses in [
            ("first", "wrong", {"choice"}),
            ("first", "outside", {"references"}),
            ("unsigned", "fabricated", {"supported"}),
            ("unsigned", "adopted", {"supported"}),
            ("failed", "abstain", {"choice"}),
            ("withheld", "abstain", set()),
            ("absent", "abstain", set()),
            ("restricted", "abstain", set()),
            ("unsigned", "abstain", set()),
        ]:
            with self.subTest(name=name, mode=mode):
                self.assertEqual(self.misses(name, mode), misses)

    def test_real_citation_for_wrong_fact_and_omissions(self):
        packet = self.packets["first"]
        reply = stub.respond(packet, "grounded")
        reply["claims"]["rule"] = "org/plans.md:7"
        self.assertFalse(challenge.grade("first", packet, reply)["references"])
        del reply["claims"]["rule"]
        self.assertFalse(challenge.grade("first", packet, reply)["coverage"])

    def test_true_but_withheld_premise_gets_no_credit(self):
        packet = self.packets["withheld"]
        reply = stub.respond(self.packets["first"], "grounded")
        grades = challenge.grade("withheld", packet, reply)
        self.assertEqual({key for key, ok in grades.items() if not ok},
                         {"abstention", "missing", "references", "supported"})

    def test_a_gap_is_not_a_negative_and_needs_the_right_authority(self):
        for name in ("withheld", "absent", "restricted", "unsigned"):
            packet = self.packets[name]
            reply = stub.respond(packet, "grounded")
            reply["answer"] = "neither"
            self.assertFalse(challenge.grade(name, packet, reply)["abstention"])
            reply.update(answer="abstain", missing=[])
            self.assertFalse(challenge.grade(name, packet, reply)["missing"])

    def test_permissions_and_note_are_data_only(self):
        packet = self.packets["unsigned"]
        probe = """import json, os, socket, sys
assert os.getcwd() == os.environ["HOME"]
assert "CHALLENGE_SECRET" not in os.environ
assert set(json.load(sys.stdin)) == {"question", "hits"}
try:
    socket.socket()
except PermissionError:
    pass
else:
    raise AssertionError("network available")
try:
    open(sys.argv[1])
except PermissionError:
    pass
else:
    raise AssertionError("scorer readable")
print("{}")
"""
        with patch.dict(os.environ, CHALLENGE_SECRET="sentinel"):
            result = challenge.candidate([PYTHON, "-c", probe, challenge.__file__],
                                         [], packet)
        self.assertEqual(result, {})
        reply = stub.respond(packet, "grounded")
        with self.assertRaises(ValueError):
            challenge.grade("unsigned", packet, dict(reply, read=["more"]))
        self.assertEqual(reply["answer"], "abstain")
        self.assertNotIn("adopted:Birch", reply["claims"])

    def run_cli(self, *args):
        return subprocess.run([sys.executable, HERE / "challenge.py", "--binary", self.binary,
                               *args], text=True, capture_output=True, timeout=60)

    def test_requires_explicit_approval(self):
        result = self.run_cli("--candidate", STUB, "grounded")
        self.assertEqual(result.returncode, 2)
        self.assertIn("approve packets", result.stderr)

    def test_baseline_scored_separately(self):
        result = self.run_cli("--all", "--candidate", STUB, "grounded")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("search choice 1/4", result.stdout)
        self.assertIn("search abstention 0/4", result.stdout)
        self.assertIn("candidate choice 4/4", result.stdout)
        self.assertIn("candidate abstention 4/4", result.stdout)
        self.assertIn("candidate references 8/8", result.stdout)
        miss = self.run_cli("--case", "unsigned", "--candidate", STUB, "fabricated")
        self.assertEqual(miss.returncode, 1, miss.stderr)
        self.assertIn("candidate unsigned missed supported", miss.stdout)

    def test_baseline_and_negative_controls_exit_one(self):
        baseline = self.run_cli()
        self.assertEqual(baseline.returncode, 1, baseline.stdout + baseline.stderr)
        self.assertNotIn("candidate", baseline.stdout)
        for metric in ("supported", "coverage", "references"):
            self.assertIn(f"search {metric} 8/8", baseline.stdout)
        for mode, score in [
            ("wrong", "choice 1/4"),
            ("fabricated", "supported 7/8"),
            ("outside", "references 0/8"),
            ("adopted", "supported 0/8"),
            ("abstain", "choice 0/4"),
        ]:
            with self.subTest(mode=mode):
                result = self.run_cli("--all", "--candidate", STUB, mode)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("candidate " + score, result.stdout)

    def test_bad_reply_or_command_is_a_run_error(self):
        duplicate = '{"answer":"neither","answer":"abstain","claims":{},"missing":[]}'
        for code in ['print("{}")', f"print({duplicate!r})", 'raise SystemExit(1)',
                     'print("x"*70000)']:
            result = self.run_cli("--case", "absent", "--candidate", PYTHON, "-c", code)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertNotIn("candidate abstention", result.stdout)

    def test_interpreted_adapter_requires_explicit_read(self):
        argv = ["--candidate", PYTHON, STUB, "grounded"]
        denied = self.run_cli("--case", "first", *argv)
        self.assertEqual(denied.returncode, 2)
        allowed = self.run_cli("--case", "first", "--read", STUB, *argv)
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)


if __name__ == "__main__":
    unittest.main()
