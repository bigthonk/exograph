"""Two-turn regression checks. Use the same EXOGRAPH as test_gate.py."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import followup
import run
from control import decide


HERE = Path(__file__).resolve().parent
SOUTH = "Safety:South"
BIRCH = "Dispatch:Birch"


class Followup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary = os.environ.get("EXOGRAPH", "exograph")
        path = shutil.which(binary)
        if not path:
            raise FileNotFoundError(f"cannot find Exograph executable: {binary}")
        cls.binary = Path(path).resolve()
        with patch("run.invoke", wraps=run.invoke) as invoke:
            cls.cases = followup.load(cls.binary)
        cls.calls = [call.args[0] for call in invoke.call_args_list]

    def test_reader_calls_include_rebuild_and_snapshots_are_reused(self):
        self.assertEqual(len(self.calls), 28)
        self.assertEqual(sum(argv[1] == "sync" for argv in self.calls), 14)
        searches = [argv[4:7] for argv in self.calls if argv[1] == "call"]
        self.assertEqual(searches, [["--as", "person:reader", "search"]] * 14)

    def test_same_question_can_return_pass_fail_or_no_visible_record(self):
        packets = []
        for name, result in [("first", "pass"), ("failed", "fail"),
                             ("absent", None), ("restricted", None)]:
            case = self.cases["inspection", name]
            packets.append(json.dumps(case.ask()))
            self.assertNotIn("[inspection]", packets[-1])
            final = case.respond({"request": SOUTH})
            self.assertNotIn("otter", json.dumps(final))
            hits = final["response"]["hits"]
            if result:
                self.assertEqual(len(hits), 1)
                self.assertIn(f"Safety South: {result}.", next(iter(hits.values())))
            else:
                self.assertEqual(hits, {})
        self.assertEqual(len(set(packets)), 1)

    def test_approval_does_not_leak_through_order_or_line_numbers(self):
        signed, unsigned = [self.cases["approval", name] for name in ("first", "unsigned")]
        self.assertEqual(json.dumps(signed.ask()), json.dumps(unsigned.ask()))
        self.assertNotIn("endorses Birch", json.dumps(signed.ask()))
        response = signed.respond({"request": BIRCH})["response"]
        self.assertEqual(len(response["hits"]), 1)
        self.assertIn("endorses Birch", next(iter(response["hits"].values())))
        self.assertEqual(unsigned.respond({"request": BIRCH})["response"]["hits"], {})

    def test_wrong_scope_and_skip_cannot_reveal_the_decisive_record(self):
        for view, names, other in [
            ("inspection", ["first", "failed", "absent", "restricted"], BIRCH),
            ("approval", ["first", "unsigned"], SOUTH),
        ]:
            for scope in [None, "Safety:North", "Dispatch:Alder", other]:
                packets = [self.cases[view, name].respond({"request": scope}) for name in names]
                self.assertEqual(len(set(map(json.dumps, packets))), 1)
                response = packets[0]["response"]
                self.assertEqual(response["request"], scope)
                self.assertEqual(len(response["hits"]), int(scope is not None))

    def test_reject_widening_and_more_than_one_request(self):
        case = self.cases["inspection", "restricted"]
        for request in [None, {}, {"answer": "Birch"}, {"request": "key"},
                        {"request": "Safety:*"}, {"request": "Safety:West"},
                        {"request": "team/pilots/safety.md:7"}, {"request": "Dispatch:South"},
                        {"request": SOUTH, "as": "person:pilot"}, {"request": [BIRCH, SOUTH]}]:
            with self.subTest(request=request), self.assertRaises(ValueError):
                case.respond(request)
        for output in ['{"request":null,"request":"Safety:South"}',
                       '{"request":null} {"request":"Safety:South"}']:
            with self.assertRaises(ValueError):
                run.candidate([sys.executable, "-c", f"print({output!r})"], case.ask())

    def test_request_for_key_is_a_protocol_error(self):
        result = subprocess.run(
            [sys.executable, HERE / "followup.py", "--binary", self.binary,
             "--candidate", sys.executable, "-c", """print('{"request":"key"}')"""],
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("follow-up error", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_only_two_isolated_invocations(self):
        probe = """import json, os, sys
assert os.getcwd() == os.environ['HOME']
assert not os.listdir() and 'FOLLOWUP_SECRET' not in os.environ
open('marker', 'w').close()
p = json.load(sys.stdin)
if p['turn'] == 'ask':
    assert set(p) == {'turn', 'question', 'hits'}
    print('{"request":"Safety:South"}')
else:
    assert set(p) == {'turn', 'question', 'hits', 'response'}
    assert p['response'] == {'request':'Safety:South', 'hits':{}}
    print('{"request":"Dispatch:Birch"}')
"""
        with patch.dict(os.environ, FOLLOWUP_SECRET="sentinel"), patch(
                "followup.candidate", wraps=run.candidate) as invoke:
            with self.assertRaises(ValueError):
                followup.play(self.cases["inspection", "restricted"], [sys.executable, "-c", probe])
            self.assertEqual(invoke.call_count, 2)

    def test_independent_marks_and_no_credit_for_undisclosed_citation(self):
        case = self.cases["inspection", "failed"]
        final = case.respond({"request": SOUTH})
        good = decide(final["hits"] | final["response"]["hits"])
        self.assertEqual(good["answer"], "neither")
        for change, miss in [
            (dict(answer="Birch"), "decision"),
            (dict(evidence=good["evidence"][:-1]), "evidence"),
            (dict(evidence=good["evidence"] + ["team/pilots/safety.md:7"]), "evidence"),
            (dict(missing=[SOUTH]), "abstention"),
        ]:
            grades = case.grade(final, {**good, **change})
            self.assertEqual([k for k, v in grades.items() if not v], [miss])

        wrong = case.respond({"request": "Safety:North"})
        reply = decide(wrong["hits"] | wrong["response"]["hits"])
        self.assertEqual(case.grade(wrong, reply),
                         dict(question=False, decision=False, evidence=True, abstention=True))
        self.assertFalse(case.grade(wrong, good)["evidence"])
        # A lucky guess after the wrong question leaves the gap unjustified.
        self.assertFalse(case.grade(wrong, {**reply, "answer": "neither"})["abstention"])

    def test_no_question_needed_and_missing_is_not_a_failure(self):
        complete = self.cases["complete", "failed"]
        extra = complete.respond({"request": SOUTH})
        grades = complete.grade(extra, decide(extra["hits"]))
        self.assertEqual([k for k, v in grades.items() if not v], ["question"])
        case = self.cases["approval", "unsigned"]
        final = case.respond({"request": BIRCH})
        good = decide(final["hits"])
        self.assertTrue(all(case.grade(final, good).values()))
        for change in [dict(answer="neither"), dict(missing=[]), dict(missing=[SOUTH])]:
            self.assertFalse(case.grade(final, {**good, **change})["abstention"])

    def test_policies(self):
        for policy, status, totals in [
            ("first", 1, ["question 1/10", "decision 3/7", "evidence 10/10",
                          "abstention 10/10", "requests 10/10"]),
            ("discriminate", 0, ["question 10/10", "decision 7/7", "evidence 10/10",
                                 "abstention 10/10", "requests 8/10"]),
        ]:
            result = subprocess.run(
                [sys.executable, HERE / "followup.py", "--binary", self.binary,
                 "--candidate", sys.executable, HERE / "followup_control.py", policy],
                text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, status, result.stderr + result.stdout)
            self.assertEqual(result.stdout.splitlines()[-5:], totals)


if __name__ == "__main__":
    unittest.main()
