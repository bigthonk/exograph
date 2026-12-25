#!/usr/bin/env python3
"""Checks the oracle, the recorded responses and the runner. No binary needed.

    python3 eval/resolution_cases/resolution_test.py
"""

import ast
import contextlib
import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

import oracle
import run

JUDGE = oracle.Oracle()
CASES = list(JUDGE.cases.values())


def classes(case, answer):
    return {kind for kind, _ in JUDGE.judge(case, answer)}


def runner(*args):
    return subprocess.run([sys.executable, os.path.join(run.HERE, "run.py"), *args], capture_output=True, encoding="utf-8")


class Frozen(unittest.TestCase):
    def test_the_cases_agree_with_the_notes(self):
        self.assertEqual(oracle.problems(), [])

    def test_a_case_that_disagrees_with_the_notes_is_found(self):
        for change in (lambda d: d["lines"]["refund-80"].update(written="2026-02-16"),
                       lambda d: d["lines"]["keys-glue"]["cites"][0].update(file="org:sources/x.md"),
                       lambda d: d["cases"][0]["expect"].update(current=["home-two"]),
                       lambda d: d["cases"][0]["forbidden"][0].update({"class": "premature"}),
                       lambda d: d["cases"][0].update({"as": "person:omar"}) or d["reads"].update({"person:omar": []})):
            document = oracle.load()
            change(document)
            self.assertTrue(oracle.problems(document))

    def test_the_files_are_as_they_were_frozen(self):
        self.assertTrue(oracle.is_frozen())
        self.assertIn("cases.json", oracle.freeze())
        self.assertIn("root/vaults/team/quay/projects/crew.md", oracle.freeze())

    def test_the_oracle_has_no_code_of_the_client(self):
        with open(oracle.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = {a.name for x in ast.walk(tree) if isinstance(x, ast.Import) for a in x.names}
        self.assertEqual(names, {"hashlib", "json", "os", "re"})
        self.assertFalse([x for x in ast.walk(tree) if isinstance(x, ast.ImportFrom)])
        self.assertNotIn("current_answer", sys.modules)


class Judging(unittest.TestCase):
    def test_a_right_answer_has_no_fault(self):
        for case in CASES:
            self.assertEqual(JUDGE.judge(case, JUDGE.right(case)), [], case["id"])

    def test_each_wrong_answer_is_caught_for_what_it_is(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.check_wrong(JUDGE), [])

    def test_each_forbidden_claim_is_caught(self):
        for case in CASES:
            for trap in case["forbidden"]:
                answer = JUDGE.right(case)
                line = JUDGE.all.lines[JUDGE.document["lines"][trap["line"]]["id"]]
                for name in oracle.LISTS:
                    answer[name] = [r for r in answer[name] if r["id"] != line["id"]]
                answer.update(state="current", reason=None, current=[JUDGE.all.receipt(line, case["on"])])
                self.assertIn(trap["class"], classes(case, answer), (case["id"], trap["line"]))

    def test_any_other_state_or_reason_is_caught(self):
        for case in CASES:
            for state in set(oracle.STATES) - {case["expect"]["state"]}:
                self.assertTrue(classes(case, dict(JUDGE.right(case), state=state)), (case["id"], state))
            self.assertTrue(classes(case, dict(JUDGE.right(case), reason="same_name")), case["id"])
            self.assertIn("dates", classes(case, dict(JUDGE.right(case), on="2020-01-01")))
            other = "applied" if case.get("asks") else "recorded"
            self.assertIn("dates", classes(case, dict(JUDGE.right(case), basis=other)))

    def test_any_line_left_out_or_moved_is_caught(self):
        for case in CASES:
            right = JUDGE.right(case)
            for name in oracle.LISTS:
                for n, receipt in enumerate(right[name]):
                    answer = copy.deepcopy(right)
                    del answer[name][n]
                    self.assertEqual(classes(case, answer), {"omitted_line"}, (case["id"], receipt["id"]))
                    for other in set(oracle.LISTS) - {name}:
                        moved = dict(answer, **{other: answer[other] + [receipt]})
                        self.assertTrue(classes(case, moved) - {"omitted_line", "dates"}, (case["id"], receipt["id"], other))

    def test_any_change_of_a_receipt_is_caught(self):
        other = {str: "x", int: 9999, bool: None, list: None, dict: None, type(None): "x"}
        for case in CASES:
            right = JUDGE.right(case)
            for name in oracle.LISTS:
                for n, receipt in enumerate(right[name]):
                    for field, value in receipt.items():
                        answer = copy.deepcopy(right)
                        new = (not value if isinstance(value, bool) else other[type(value)])
                        if field in ("replaces", "replaced_by", "contradicts"):
                            new = value[1:] if value else ["x"]
                        if field in ("sources", "endorsed_by") and value:
                            new = value[1:]
                        answer[name][n][field] = new
                        self.assertTrue(classes(case, answer), (case["id"], receipt["id"], field))

    def test_a_hidden_word_is_found_wherever_it_stands(self):
        seen = 0
        for case in CASES:
            for word in JUDGE.hidden(case):
                seen += 1
                for answer in ({"error": "no access to " + word.upper()}, dict(JUDGE.right(case), reason=word),
                               dict(JUDGE.right(case), note=[{word: 1}])):
                    self.assertIn("hidden_information", classes(case, answer), (case["id"], word))
        self.assertGreater(seen, 20)

    def test_what_a_caller_may_read_is_not_hidden(self):
        for case in CASES:
            hidden = JUDGE.hidden(case)
            self.assertEqual(bool(hidden), case["as"] == "person:omar", case["id"])
            self.assertFalse([w for w in hidden if w in json.dumps(JUDGE.right(case)).lower()])

    def test_what_is_no_answer_is_said_to_be_none(self):
        case = CASES[0]
        right = JUDGE.right(case)
        for answer in (None, 1, "current", [], {}, [right], {"error": "it ended"}, dict(right, confidence=0.9),
                       dict(right, state="certain"), dict(right, current=right["current"] * 2), dict(right, current=[{}]),
                       dict(right, current=[dict(right["current"][0], line=True)]), dict(right, leads=[{"note": "x"}])):
            self.assertEqual(classes(case, answer), {"no_answer"}, answer)

    def test_a_lead_is_looked_up(self):
        case = CASES[0]
        line = JUDGE.right(case)["current"][0]
        lead = {**{k: line[k] for k in ("vault", "note", "checksum")}, "lines": [line["line"]] * 2, "line_id": line["id"][-12:]}
        self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[lead])), set())
        for change in ({"checksum": "sha256:0"}, {"note": "x.md"}, {"lines": [900, 900]}, {"lines": []}, {"line_id": "0" * 12}):
            self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[{**lead, **change}])), {"stale_citation"}, change)


class Recordings(unittest.TestCase):
    def test_every_question_the_client_can_be_asked_is_recorded_for_its_caller(self):
        asked = {case["id"] + ".json" for case in CASES if not case.get("asks")}
        self.assertEqual(set(os.listdir(run.RECORDED)), asked)
        for case in CASES:
            if not case.get("asks"):
                recording = run.read_json(run.recorded(case))
                self.assertEqual((recording["as"], recording["paging"]), (case["as"], case.get("paging")))

    def test_no_response_to_a_caller_holds_what_is_hidden(self):
        for case in CASES:
            if JUDGE.hidden(case):
                said = json.dumps([r["body"] for r in run.read_json(run.recorded(case))["responses"]], ensure_ascii=False).lower()
                self.assertEqual([w for w in JUDGE.hidden(case) if w in said], [])

    def test_the_lost_pages_are_lost_and_say_so(self):
        for name, tool, items, sign, lost in (
                ("search-page-lost", "search", "hits", "partial", "kiln-"), ("links-page-lost", "links", "edges", "cut", "cellar-damp")):
            rows = [r for r in run.read_json(run.recorded(JUDGE.cases[name]))["responses"] if r["tool"] == tool]
            self.assertTrue([r for r in rows if r["body"]["more"]])
            ends = [r["body"] for r in rows if "cursor" in r["args"]]
            self.assertTrue(ends)
            self.assertTrue(all(body[items] == [] and body[sign] for body in ends))
            ids = {line["id"][-12:] for key, line in JUDGE.document["lines"].items() if key.startswith(lost)}
            self.assertTrue(ids - set(re.findall(r'"line_id": "(\w{12})"', json.dumps([r["body"] for r in rows]))), name)

    def test_the_server_refuses_another_caller_and_a_call_it_has_not(self):
        source = run.recorded(JUDGE.cases["one-vault-in-reach"])
        case = dict(JUDGE.cases["one-vault-in-reach"])
        self.assertIn("error", run.ask(dict(case, **{"as": "person:nora"}), source))
        self.assertIn("no recorded response", run.ask(dict(case, query="something else"), source)["error"])


class Running(unittest.TestCase):
    def test_saved_answers_are_judged_without_the_client(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "answers.json")
            run.write_rows(path, [{"case": case["id"], "response": JUDGE.right(case)} for case in CASES])
            done = runner("--answers", path)
            self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
            self.assertIn("30 right, 0 with a mismatch", done.stdout)
            run.write_rows(path, [{"case": CASES[0]["id"], "response": {"error": "\x1b[2J\u202e"}}])
            done = runner("--answers", path)
            self.assertEqual(done.returncode, 1)
            self.assertNotIn("\x1b", done.stdout)
            for bad in ([{"case": "nowhere", "response": {}}], [{"response": {}}]):
                run.write_rows(path, bad)
                self.assertNotEqual(runner("--answers", path).returncode, 0)

    def test_the_wrong_answers_fail_as_saved_answers(self):
        done = runner("--answers", os.path.join(run.HERE, "wrong.json"))
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        self.assertEqual(done.stdout.count("MISMATCH"), len(run.read_json(run.HERE, "wrong.json")))

    def test_a_listed_discrepancy_that_is_gone_or_new_is_told(self):
        case = CASES[0]
        answers = [{"case": case["id"], "response": dict(JUDGE.right(case), on="2020-01-01")}]
        row = {"case": case["id"], "class": "dates", "what": "it answers for 2020-01-01, not for %s" % case["on"]}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.report(JUDGE, answers, []), ([tuple(row.values())], []))
            self.assertEqual(run.report(JUDGE, answers, [row]), ([], []))
            self.assertEqual(run.report(JUDGE, [{"case": case["id"], "response": JUDGE.right(case)}], [row]), ([], [tuple(row.values())]))


if __name__ == "__main__":
    unittest.main()
