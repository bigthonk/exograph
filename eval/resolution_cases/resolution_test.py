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
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import oracle
import run
import tool_server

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
        self.assertEqual(names, {"copy", "hashlib", "json", "os", "re"})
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

    def test_any_change_of_any_part_is_caught(self):
        """Every value of every right answer: changed, taken out, or in its list twice."""
        def parts(value, path=()):
            for k, x in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
                yield (*path, k), x
                yield from parts(x, (*path, k))

        def at(value, path):
            for k in path:
                value = value[k]
            return value

        other = {str: lambda x: x + "x", int: lambda x: x + 1, bool: lambda x: not x, type(None): lambda _: "x"}
        tried = 0
        for case in CASES:
            for path, value in parts(JUDGE.right(case)):
                answers = [JUDGE.right(case) for _ in range(3)]
                if type(value) in other:
                    at(answers[0], path[:-1])[path[-1]] = other[type(value)](value)
                else:
                    at(answers[0], path[:-1])[path[-1]] = None
                del at(answers[1], path[:-1])[path[-1]]
                if isinstance(path[-1], int):
                    at(answers[2], path[:-1]).append(value)
                for answer in answers:
                    if answer != JUDGE.right(case):
                        tried += 1
                        self.assertTrue(classes(case, answer), (case["id"], path, at(answer, path[:-1])))
        self.assertGreater(tried, 3000)

    def test_a_hidden_word_is_found_wherever_it_stands(self):
        seen = 0
        for case in CASES:
            for word in JUDGE.hidden(case):
                seen += 1
                for answer in ({"error": "no access to " + word.upper()}, dict(JUDGE.right(case), reason=word),
                               dict(JUDGE.right(case), note=[{word: 1}])):
                    self.assertIn("hidden_information", classes(case, answer), (case["id"], word))
        self.assertGreater(seen, 20)

    def test_nesting_does_not_stop_the_judge(self):
        deep = "140 euros"
        for _ in range(5000):
            deep = [deep]
        self.assertEqual(classes(JUDGE.cases["one-vault-in-reach"], deep), {"hidden_information", "no_answer"})

    def test_a_line_listed_twice_is_still_judged(self):
        case = CASES[0]
        right = JUDGE.right(case)
        old = {k: v for k, v in right["previous"][0].items() if k != "ended"}
        self.assertEqual(classes(case, dict(right, current=[old])), {"no_answer", "stale_citation", "omitted_line"})

    def test_a_lead_outside_the_vault_asked_for_is_caught(self):
        case, line = JUDGE.cases["vault-out-of-reach"], JUDGE.right(JUDGE.cases["one-vault-in-reach"])["current"][0]
        lead = {k: line[k] for k in ("vault", "note", "checksum")}
        self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[lead])), {"dates"})
        self.assertEqual(classes(JUDGE.cases["never-written-down"], dict(JUDGE.right(JUDGE.cases["never-written-down"]), leads=[lead])), set())

    def test_a_quotation_from_a_hidden_note_or_source_is_found(self):
        case = JUDGE.cases["one-vault-in-reach"]
        for text in ("m2 nora: we keep the crane until March 2027.", "The crew gets up to 140 a night!", "Overnight trips by the crew",
                     "keep the crane until", "slipway crane is leased", "leased until March 2027 #stated", "Crew handbook",
                     "projects/crew.md", "team/quay", "crew-call-2026-03-17", "keep the\ncrane until", "crew\thandbook"):
            self.assertEqual(classes(case, {"error": text}), {"hidden_information", "no_answer"}, text)
        for text in ("Overnight trips are paid up to 90 euros", "nora: sorry, seven. Eight was a slip.", "it ended"):
            self.assertEqual(classes(case, {"error": text}), {"no_answer"}, text)
        for case in CASES:
            for text in ("140 euros", "up to 140euros", "until March", "2027", 140):
                want = {"hidden_information", "no_answer"} if case["as"] == "person:omar" else {"no_answer"}
                self.assertEqual(classes(case, {"error": text}), want, (case["id"], text))

    def test_nothing_is_listed_from_a_reading_cut_short(self):
        for name in ("search-page-lost", "links-page-lost"):
            case = JUDGE.cases[name]
            for line in JUDGE.all.lines.values():
                if line["vault"] == "org":
                    arrived = line["id"] == JUDGE.document["lines"][case["expect"]["leads"][0]]["id"]
                    lead = {**{k: line[k] for k in ("vault", "note", "checksum")}, "lines": [line["line"]] * 2, "line_id": line["id"][-12:]}
                    self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[lead])), set() if arrived else {"incomplete_reading"})
                    file = {**line["sources"][0]["file"]} if line["sources"] and line["sources"][0]["file"] else None
                    if arrived:
                        self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[file])), set())
                    for heading in oracle.LISTS:
                        answer = dict(JUDGE.right(case), **{heading: [JUDGE.all.receipt(line, case["on"], heading == "previous")]})
                        self.assertIn("incomplete_reading", classes(case, answer), (line["id"], heading))

    def test_what_was_written_later_was_not_on_record(self):
        case = JUDGE.cases["on-record-that-day"]
        late = JUDGE.all.lines[JUDGE.document["lines"]["refund-80"]["id"]]
        for heading in oracle.LISTS:
            answer = JUDGE.right(case)
            answer[heading] = answer[heading] + [JUDGE.all.receipt(late, case["on"], heading == "previous")]
            self.assertIn("dates", classes(case, answer), heading)
        place = {k: late[k] for k in ("vault", "note", "checksum")}
        for lines, line_id, want in (([13, 13], late["id"][-12:], {"dates"}), ([13, 13], None, {"dates"}), ([1, 13], None, {"dates"}),
                                     ([12, 12], None, set()), (None, None, set())):
            lead = {**place, **({"lines": lines} if lines else {}), **({"line_id": line_id} if line_id else {})}
            self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[lead])), want, lead)
        for note, want in (("policies/flexible-location.md", {"dates"}), ("sources/staff-council-2026-05-04.md", {"dates"}),
                           ("policies/attendance.md", set()), ("sources/staff-council-2026-02-02.md", set())):
            lead = {"vault": "org", "note": note, "checksum": JUDGE.all.files["org", note]}
            for lines in ({}, {"lines": [3, 3]}):
                self.assertEqual(classes(case, dict(JUDGE.right(case), leads=[{**lead, **lines}])), want, note)

    def test_a_cited_file_must_be_as_it_is_now(self):
        case = JUDGE.cases["approved-at-last"]
        for at in ("m999", None):
            answer = JUDGE.right(case)
            answer["current"][0]["sources"][0]["at"] = at
            self.assertEqual(classes(case, answer), {"stale_citation", "wrong_evidence"})
        for change, want in (({"checksum": "sha256:0"}, {"stale_citation"}), ({"note": "sources/x.md"}, {"stale_citation", "wrong_evidence"}),
                             ({"vault": "team/x"}, {"stale_citation", "wrong_evidence"})):
            answer = JUDGE.right(case)
            answer["current"][0]["sources"][0]["file"].update(change)
            self.assertEqual(classes(case, answer), want, change)

    def test_a_line_that_is_not_there_is_a_stale_citation(self):
        case = CASES[0]
        answer = JUDGE.right(case)
        answer["current"][0].update(id=answer["current"][0]["id"][:-12] + "0" * 12, quote="- [rule] as it was")
        self.assertEqual(classes(case, answer), {"stale_citation", "omitted_line"})

    def test_another_question_answered_is_something_false(self):
        case = JUDGE.cases["renamed-by-its-old-name"]
        line = JUDGE.all.lines[JUDGE.document["lines"]["open-seven"]["id"]]
        answer = dict(JUDGE.right(case), current=[JUDGE.all.receipt(line, case["on"])])
        self.assertEqual(classes(case, answer), {"unsupported_certainty", "omitted_line"})

    def test_a_line_that_a_receipt_names_has_to_hold(self):
        names = {name: line["id"] for name, line in JUDGE.document["lines"].items()}
        for name, heading, field, extra, want in (
                ("endorsement-over", "unconfirmed", "endorsed_by", {"id": names["hum-endorsed"], "actor": "person:nora"}, "stale_citation"),
                ("on-record-that-day", "current", "replaced_by", names["refund-80"], "dates"),
                ("approved-at-last", "current", "replaces", "org:x.md#^000000000000", "stale_citation"),
                ("approved-at-last", "current", "contradicts", names["rehearsal-green"], "wrong_evidence")):
            answer = JUDGE.right(JUDGE.cases[name])
            answer[heading][0][field].append(extra)
            self.assertEqual(classes(JUDGE.cases[name], answer), {want, "wrong_evidence"}, name)

    def test_only_frozen_notes_are_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root, was = os.path.join(directory, "root"), oracle.ROOT
            shutil.copytree(oracle.ROOT, root)
            for name in (".cache", "plain"):
                os.makedirs(os.path.join(root, "vaults", "org", name))
                with open(os.path.join(root, "vaults", "org", name, "extra.md"), "w", encoding="utf-8") as f:
                    f.write("---\ncreated: 2026-01-01\n---\n# Extra\n")
            here, oracle.ROOT, oracle.HERE = oracle.HERE, root, directory
            try:
                names = [n for n in oracle.frozen_files() if "extra" in n]
                self.assertEqual(names, ["root/vaults/org/plain/extra.md"])
                read = oracle.Record(JUDGE.document).files
            finally:
                oracle.ROOT, oracle.HERE = was, here
            self.assertEqual([note for _, note in set(read) - set(JUDGE.all.files)], ["plain/extra.md"])

    def test_a_verdict_does_not_depend_on_the_order_of_keys(self):
        case = JUDGE.cases["corrected-the-same-day"]
        for keys in (("how", "on"), ("on", "how")):
            answer, ended = JUDGE.right(case), {"how": "withdrawn", "on": "2026-03-03"}
            answer["previous"][0]["ended"] = {k: ended[k] for k in keys}
            self.assertEqual(JUDGE.judge(case, answer), [("dates", 'ended of open-eight is {"how": "withdrawn", "on": "2026-03-03"}, '
                                                                   'expected {"how": "replaced", "on": "2026-03-03"}')])

    def test_what_a_caller_may_read_is_not_hidden(self):
        for case in CASES:
            self.assertEqual(bool(JUDGE.hidden(case)), case["as"] == "person:omar", case["id"])
            for text in JUDGE.all.texts.items():
                if text[0][0] in JUDGE.reads(case):
                    self.assertFalse(JUDGE.hidden(case) & oracle.words_of(list(text)), (case["id"], text[0]))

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
        for change in ({"checksum": "sha256:0"}, {"note": "x.md"}, {"lines": [900, 900]}, {"lines": []}, {"line_id": "0" * 12},
                       {"lines": [8, 8], "line_id": ""}, {"lines": [12, 12, 9999]}, {"lines": [12]}, {"lines": [11, 12]}, {"lines": [13, 13]}):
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
                bodies = [r["body"] for r in run.read_json(run.recorded(case))["responses"]]
                self.assertFalse(JUDGE.hidden(case) & oracle.words_of(bodies))

    def test_the_lost_pages_are_lost_and_say_so(self):
        """The line that speaks against the answer never comes, and the page before it says so: once
        without an item, and once with one, for a client may notice only an empty page."""
        for name, tool, kept, answer, lost in (
                ("search-page-lost", "search", 0, "kiln-monday", "kiln-thursday"),
                ("search-page-cut-short", "search", 1, "loom-linen", "loom-cotton"),
                ("links-page-lost", "links", 0, "varnish-cellar", "cellar-damp"),
                ("links-page-cut-short", "links", 1, "ladders-north", "plaster-weak")):
            with self.subTest(name):
                items, sign = {"search": ("hits", "partial"), "links": ("edges", "cut")}[tool]
                case, line = JUDGE.cases[name], JUDGE.all.lines[JUDGE.document["lines"][answer]["id"]]
                recording, never = run.read_json(run.recorded(case)), JUDGE.document["lines"][lost]["id"][-12:]
                self.assertIn(line["id"][-12:], json.dumps(recording["responses"]))
                self.assertNotIn(never, json.dumps(recording["responses"]))
                self.assertIn(never, json.dumps(recording["uncut"]))
                rows = [r for r in recording["responses"] if r["tool"] == tool]
                self.assertTrue([r for r in rows if r["body"]["more"]])
                ends = [r["body"] for r in rows if "cursor" in r["args"]]
                self.assertTrue(ends)
                for body in ends:
                    self.assertEqual((len(body[items]), bool(body[sign]), body["more"]), (kept, True, False))
                self.assertEqual((case["expect"]["state"], case["expect"]["reason"]), ("unknown", ["incomplete"]))
                sure = dict(JUDGE.right(case), state="current", reason=None, current=[JUDGE.all.receipt(line, case["on"])])
                self.assertEqual(classes(case, sure), {"incomplete_reading"})

    def test_a_page_is_short_only_when_something_is_lost(self):
        for tool, items in tool_server.ITEMS.items():
            for left, short in ((1, False), (2, True)):
                live = tool_server.Live.__new__(tool_server.Live)
                live.source, live.rows, live.said = {"paging": {"tool": tool, "size": 1, "lost_after": 1, "kept": 1}}, {}, {}
                rows = [{"loc": {"vault": "org", "note": str(n)}} for n in range(1 + left)]
                live.request = lambda method, params: {"structuredContent": {items: rows, "more": False}}
                sign = {} if not short else {"partial": [rows[2]["loc"]]} if tool == "search" else {"cut": True}
                self.assertEqual(live.call(tool, {"cursor": "page-2"})[1], {items: [rows[1]], "more": False, **sign})

    def test_a_server_that_answers_one_call_in_two_ways_is_refused(self):
        for paging in (None, {"tool": "search", "size": 1}):
            live = tool_server.Live.__new__(tool_server.Live)
            live.source, live.rows, live.said = {"paging": paging}, {}, {}
            bodies = iter([{"hits": ["a", "x"], "more": False}] * 2 + [{"hits": ["a", "x"], "more": 0}])
            live.request = lambda method, params: {"structuredContent": next(bodies)}
            first = [live.call("search", {"query": "x"}) for _ in range(2)]
            self.assertEqual(first[0], first[1])
            with self.assertRaisesRegex(RuntimeError, "two different responses"):
                live.call("search", {"query": "x", **({"cursor": "page-2"} if paging else {})})

    def test_a_recording_with_two_responses_to_one_call_is_refused(self):
        case = JUDGE.cases["one-vault-in-reach"]
        recording = run.read_json(run.recorded(case))
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "recording.json")
            recording["responses"].append(dict(recording["responses"][0], ok=False))
            with open(path, "w", encoding="utf-8") as f:
                json.dump(recording, f)
            self.assertIn("error", run.ask(case, path))

    def test_a_recording_cannot_start_a_server(self):
        case = JUDGE.cases["one-vault-in-reach"]
        with tempfile.TemporaryDirectory() as directory:
            path, log = os.path.join(directory, "recording.json"), os.path.join(directory, "log.json")
            run.write(path, json.dumps(dict(run.read_json(run.recorded(case)), binary="false", root=directory, record=log)))
            self.assertEqual(run.ask(case, path), run.ask(case, run.recorded(case)))
            self.assertFalse(os.path.exists(log))

    def test_a_client_that_prints_no_json_gives_no_answer(self):
        case, client = JUDGE.cases["green-test-alone"], run.CLIENT
        with tempfile.TemporaryDirectory() as directory:
            run.CLIENT = os.path.join(directory, "client.py")
            try:
                hidden = JUDGE.cases["one-vault-in-reach"]
                for text in ("", "{", "null", "7", '{"reason": "140 euros", "reason": null}', "[" * 100000):
                    with open(run.CLIENT, "w", encoding="utf-8") as f:
                        f.write("print(%r)" % text)
                    self.assertEqual(classes(case, run.ask(case, run.recorded(case))), {"no_answer"}, text[:50])
                for code in ("print('140 euros')", "print('140 euros'); sys.exit(1)", "sys.exit('140 euros')",
                             "print('140 euros', file=sys.stderr)"):
                    with open(run.CLIENT, "w", encoding="utf-8") as f:
                        f.write("import sys\n" + code)
                    self.assertEqual(classes(hidden, run.ask(hidden, run.recorded(hidden))), {"no_answer", "hidden_information"}, code)
            finally:
                run.CLIENT = client

    def test_the_server_refuses_another_caller_and_a_call_it_has_not(self):
        source = run.recorded(JUDGE.cases["one-vault-in-reach"])
        case = dict(JUDGE.cases["one-vault-in-reach"])
        self.assertIn("error", run.ask(dict(case, **{"as": "person:nora"}), source))
        self.assertIn("no recorded response", run.ask(dict(case, query="something else"), source)["error"])


class Running(unittest.TestCase):
    def test_saved_answers_are_judged_without_the_client(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "answers.json")
            run.write(path, run.rows_of([{"case": case["id"], "response": JUDGE.right(case)} for case in CASES]))
            done = runner("--answers", path)
            self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
            self.assertIn("%d right, 0 with a mismatch" % len(CASES), done.stdout)
            for one in ({"response": {"error": "\x1b[2J\u202e"}}, {"response": JUDGE.right(CASES[0]), "wrong": "\x1b[2J\u202ePASS"}):
                run.write(path, run.rows_of([{"case": CASES[0]["id"], **one}]))
                done = runner("--answers", path)
                self.assertEqual(done.returncode, 1)
                self.assertNotRegex(done.stdout, "[\x1b\u202e]")
            self.assertIn("PARTIAL: %d cases have no answer" % (len(CASES) - 1), done.stdout)
            run.write(path, run.rows_of([]))
            done = runner("--answers", path)
            self.assertEqual((done.returncode, done.stdout.splitlines()[-1]), (1, "PARTIAL: %d cases have no answer" % len(CASES)))
            for bad in ([{"case": "nowhere", "response": {}}], [{"response": {}}], [{"case": [], "response": {}}]):
                run.write(path, run.rows_of(bad))
                self.assertRegex(runner("--answers", path).stderr, "^run: ")
            with open(path, "w", encoding="utf-8") as f:
                f.write('[{"case": "never-written-down", "response": {"reason": "140 euros", "reason": null}}]')
            self.assertIn("a key twice", runner("--answers", path).stderr)

    def test_an_empty_path_is_refused_before_the_client_runs(self):
        for args in (["--answers", ""], ["--answers="], ["--binary", ""], ["--binary", "", "--record"], ["--save", ""]):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(run, "ask", side_effect=AssertionError("the client ran")), \
                    mock.patch.object(sys, "argv", ["run.py", *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as end:
                    run.main()
            self.assertEqual((end.exception.code, out.getvalue()), (2, ""), args)
            self.assertIn("the path is empty", err.getvalue())

    def test_without_options_the_client_is_asked(self):
        done = runner()
        self.assertEqual((done.returncode, done.stderr, done.stdout.splitlines()[-1]), (0, "", "PASS"), done.stdout)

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
