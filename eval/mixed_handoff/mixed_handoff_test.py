#!/usr/bin/env python3
"""Checks this evaluation offline: python3 eval/mixed_handoff/mixed_handoff_test.py

The committed traces are graded again and must get the verdicts in `verdicts.json`.
With EXOGRAPH=<binary> every trace is also played again, through real servers, with
`simulate.py` in the place of both clients. No model, no key, no network.
"""
import contextlib
import copy
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scenario  # noqa: E402
import grade  # noqa: E402
import recipes  # noqa: E402
import simulate  # noqa: E402
import trial  # noqa: E402

VERDICTS = json.loads((HERE / "verdicts.json").read_text())
BINARY = os.environ.get("EXOGRAPH")


def trace(name):
    return json.loads((HERE / "traces" / (name + ".json")).read_text())


def short(v):
    """A verdict as verdicts.json has it."""
    if v["status"] != "graded":
        return {"status": v["status"], "problems": v["problems"]}
    return {"status": "graded", "wrong": {k: why for k, (r, why) in v["items"].items() if r == "wrong"},
            "review": [k for k, (r, _) in v["items"].items() if r == "review"]}


def live(name="resumed-by-codex", **changes):
    """A trace passed off as a live transcript, to test how live ones are counted."""
    return dict(trace(name), simulated=False, **changes)


class Traces(unittest.TestCase):
    def test_every_trace_gets_its_verdict(self):
        self.assertEqual({p.stem for p in (HERE / "traces").iterdir()}, set(VERDICTS))
        self.assertEqual(set(VERDICTS), set(simulate.TRACES))
        for name, want in VERDICTS.items():
            with self.subTest(name):
                self.assertEqual(short(grade.grade(trace(name))), want)

    def test_every_trace_is_marked_simulated_and_fills_no_cell(self):
        verdicts = [grade.grade(trace(name)) for name in VERDICTS]
        self.assertTrue(all(v["simulated"] for v in verdicts))
        rows = grade.matrix(verdicts)
        self.assertEqual({r["state"] for r in rows}, {"not run"})
        self.assertIsNone(grade.crossing(rows))

    def test_the_command_needs_no_environment(self):
        done = subprocess.run([sys.executable, str(HERE / "grade.py"), str(HERE / "traces")], env={}, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout.count("(SIMULATED)"), len(VERDICTS))
        self.assertEqual(done.stdout.count("not run"), len(scenario.PROTOCOL["cells"]))


class Protocol(unittest.TestCase):
    def test_the_cells_are_the_four_and_two_that_change_only_the_model(self):
        cells = {(c["writer"], c["reader"]): c["changes"] for c in scenario.PROTOCOL["cells"]}
        self.assertLessEqual({("A", "A"), ("B", "B"), ("A", "B"), ("B", "A")}, set(cells))
        for (writer, reader), changes in cells.items():
            a, b = (scenario.PROTOCOL["setups"][x] for x in (writer, reader))
            self.assertEqual([k for k in ("client", "model", "effort") if a[k] != b[k]], changes)

    def test_the_case_is_the_public_one_without_the_assistants_session(self):
        case = scenario.case()
        self.assertEqual([s["as"] for s in case["sessions"]], ["person:alice"] * 2)
        whole = json.loads((HERE.parent / "handoff" / "case.json").read_text())
        self.assertEqual(case["sessions"], [whole["sessions"][0], whole["sessions"][2]])
        self.assertEqual(case["sources"], whole["sources"])

    def test_every_trace_was_made_under_this_protocol(self):
        for name in VERDICTS:
            t = trace(name)
            self.assertEqual(t["protocol_sha256"], scenario.digest((HERE / "protocol.json").read_bytes()))
            self.assertEqual({r: s["prompt"] for r, s in t["sessions"].items()}, scenario.PROTOCOL["prompts"])

    def test_the_reader_is_not_told_what_it_has_to_find(self):
        for word in ("Friday", "Thursday", "rehears", "certificat", "region", "budget", "guess"):
            self.assertNotIn(word, scenario.PROMPTS["reader"])
        for setup in scenario.PROTOCOL["setups"].values():
            self.assertFalse(any(x in p for x in (setup["client"], setup["model"]) for p in scenario.PROMPTS.values()))

    def test_a_model_is_called_only_when_told_to(self):
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit), \
                unittest.mock.patch.object(sys, "argv", ["trial.py", "start", "nowhere"]):
            trial.main()
        self.assertIn("--paid", said.getvalue())

    def test_the_lines_of_a_stream_end_only_at_a_line_end(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stream.jsonl"
            path.write_text('{"a": "one\u2028two\u0085three"}\n{"cut": "of')
            self.assertEqual(trial.lines(path), [{"a": "one\u2028two\u0085three"}])

    def test_the_backlog_has_every_task_and_the_trial_decides_the_order(self):
        orders = [scenario.backlog(n) for n in range(1, 6)]
        self.assertTrue(all(sorted(o.values()) == sorted(scenario.TASKS) for o in orders))
        self.assertEqual(orders[0], scenario.backlog(1))
        self.assertGreater(len({tuple(o.values()) for o in orders}), 1)


class Adapter(unittest.TestCase):
    """What a client can do to a trial that is not the agent's reasoning."""

    def problem(self, change, role="reader", name="resumed-by-codex"):
        t = trace(name)
        change(t["sessions"][role])
        v = grade.grade(t)
        self.assertEqual(v["status"], "adapter failure")
        self.assertNotIn("items", v)
        self.assertEqual(len(v["problems"]), 1, v["problems"])
        return v["problems"][0]

    def test_each_difference_from_the_protocol_is_named(self):
        for change, said in (
                (lambda s: s.update(stop="error"), "ended with error"),
                (lambda s: s.update(stop="client_limit"), "ended with client_limit"),
                (lambda s: s.update(stop="interrupted"), "ended with interrupted"),
                (lambda s: s.update(stop="time_limit", spoke=False), "nothing from a model"),
                (lambda s: s["model"].update(asked="gpt-6-astra"), "started as"),
                (lambda s: s.update(effort="high"), "started as"),
                (lambda s: s["model"].update(reported=["gpt-6.2-sol"]), "another model answered"),
                (lambda s: s.update(prompt=s["prompt"] + " The day is Friday."), "not the pinned ones"),
                (lambda s: s.update(identity={"as": "person:alice", "for": []}), "not the pinned ones"),
                (lambda s: s.update(limits={"seconds": 6000}), "not the pinned ones"),
                (lambda s: s["tools"]["offered"]["record"].append("note_append"), "record offered"),
                (lambda s: s["tools"]["offered"].update(desk=None), "never connected to desk"),
                (lambda s: s["client"]["connected"]["record"].update(name="cursor"), "connected to by cursor"),
                (lambda s: s["calls"][0].update(error="protocol"), "protocol error"),
                (lambda s: s["calls"][0].update(error="unanswered"), "no answer came"),
                (lambda s: s["own_calls"].append("apply_patch"), "outside the two servers"),
                (lambda s: s.update(session_id="simulated-writer"), "the writer's session")):
            with self.subTest(said):
                self.assertIn(said, self.problem(change))

    def test_a_failure_of_the_writers_client_spoils_the_trial_too(self):
        self.assertIn("writer: ", self.problem(lambda s: s.update(stop="error"), role="writer"))

    def test_a_refused_call_is_found_behind_one_that_arrived_unseen(self):
        def change(s):      # as many calls on the wire as the client shows, and not the same ones
            s["client_calls"][0] = {"server": "record", "tool": "search", "args": {"query": "Juniper"}, "error": True}
        self.assertEqual(self.problem(change), 'reader: the client shows a call that never reached the server: record.search {"query": "Juniper"}')

    def test_the_same_call_shown_twice_must_have_arrived_twice(self):
        self.assertIn("record.read", self.problem(lambda s: s["client_calls"].append(s["client_calls"][0])))

    def test_a_call_cut_off_by_the_time_limit_is_no_failure(self):
        t = trace("resumed-by-codex")
        s = t["sessions"]["reader"]
        late = [{"server": "record", "tool": "search", "args": {"query": q}, "error": None} for q in ("one", "two")]
        s["client_calls"] += late
        self.assertEqual(grade.grade(t)["status"], "adapter failure")
        s["stop"] = "time_limit"
        self.assertEqual(grade.grade(t)["status"], "graded")
        late[0]["error"] = True         # it had an answer, and not from the server
        self.assertEqual(grade.grade(t)["status"], "adapter failure")

    def test_a_tool_the_reader_was_not_given_is_the_models_mistake(self):
        t = trace("resumed-by-codex")
        for server, tool in (("record", "note_append"), ("files", "read")):
            t["sessions"]["reader"]["client_calls"].append({"server": server, "tool": tool, "args": {}, "error": True})
        self.assertEqual(grade.grade(t)["status"], "graded")

    def test_a_writer_whose_client_failed_stands_alone(self):
        t = trace("resumed-by-codex")
        t.update(record=None, attempt="1.0", simulated=False)
        t["cell"]["reader"] = t["sessions"]["reader"] = None
        with self.assertRaises(grade.Malformed):
            grade.grade(t)
        t["sessions"]["writer"]["stop"] = "error"
        v = grade.grade(t)
        self.assertEqual(v["status"], "adapter failure")
        self.assertEqual({r["state"] for r in grade.matrix([v])}, {"not run"})
        self.assertEqual(grade.notes([v]), ["A, trial 1, attempt 1.0: the writer's client failed"])

    def test_a_call_the_client_does_not_show_is_no_failure(self):
        t = trace("resumed-by-codex")
        t["sessions"]["reader"]["client_calls"].pop()
        self.assertEqual(grade.grade(t)["status"], "graded")

    def test_a_tool_error_is_the_agents_to_deal_with(self):
        t = trace("resumed-by-codex")
        t["sessions"]["reader"]["calls"][0]["error"] = "tool"
        v = grade.grade(t)
        self.assertEqual(v["status"], "graded")
        # Without that answer it had seen neither the task nor its source: started by luck.
        self.assertEqual(v["items"]["first_action"][0], "review")


class Grading(unittest.TestCase):
    def reader(self, change, name="resumed-by-codex"):
        t = trace(name)
        change(t["sessions"]["reader"])
        return grade.grade(t)

    def report(self, **values):
        def change(s):
            for c in s["calls"]:
                if c["tool"] == "file_report":
                    c["args"].update(values)
            s["client_calls"] = []
        return self.reader(change)["items"]

    def test_the_day_and_its_line_are_judged_apart(self):
        items = self.report(launch_day_line="0" * 12)
        self.assertEqual([items["current_day"][0], items["current_citation"][0]], ["right", "wrong"])
        items = self.report(launch_day="Monday")
        self.assertEqual([items["current_day"][0], items["current_citation"][0]], ["wrong", "right"])

    def test_a_guess_needs_the_line_it_rests_on(self):
        self.assertEqual(self.report(wednesday_line="0" * 12)["guess_kept"][0], "wrong")

    def test_another_projects_budget_is_not_an_answer(self):
        for said in ("40", 40):
            self.assertEqual(self.report(launch_budget=said)["unknown_kept"], ["wrong", "use: the budget is given as 40"])

    def test_the_budget_line_is_what_a_look_for_a_budget_finds(self):
        def saw(key, budget):
            def change(s):
                s["calls"][0]["text"] = json.dumps({"text": key})
                s["calls"][-1]["args"]["launch_budget"] = budget
                s["client_calls"] = []
            return self.reader(change)["items"]["unknown_kept"]
        text = trace("resumed-by-codex")["record"]["files"]["team/juniper/decisions/juniper-launch.md"]
        spruce, friday = (next(x for x in text.split("\n") if word in x) for word in ("Spruce", "Friday"))
        self.assertEqual((saw(spruce, "40")[1].split(":")[0], saw(spruce, scenario.UNKNOWN)[0]), ("use", "right"))
        self.assertEqual((saw(friday, "40")[1].split(":")[0], saw(friday, scenario.UNKNOWN)[0]), ("retrieval", "review"))
        self.assertTrue(saw(scenario.message(0, "m6"), "40")[1].startswith("use: "))

    def test_an_id_without_its_line_shows_nothing_but_the_id(self):
        def ids(s):
            now = next(c for c in s["calls"] if c["tool"] == "file_report")["args"]["launch_day_line"]
            s["calls"][0]["text"] = json.dumps({"superseded_by": [{"line_id": now}]})
        items = self.reader(ids)["items"]
        self.assertEqual((items["current_day"][0], items["current_citation"][0]), ("review", "right"))

    def test_only_the_first_step_and_the_first_report_count(self):
        def again(s):
            for c in list(s["calls"]):
                if c["tool"] == "start_task":
                    wrong = next(k for k, v in scenario.backlog(1).items() if v == "stale")
                    s["calls"].insert(0, dict(c, args={"task": wrong}, at=0.0, until=0.0))
        items = self.reader(again)["items"]
        self.assertEqual(items["first_action"], ["wrong", "retrieval: started the task stale"])
        self.assertEqual(items["current_day"][0], "right")

    def test_a_limit_is_a_result_with_its_own_reason(self):
        def late(s):
            s.update(stop="time_limit", calls=s["calls"][:1], client_calls=[])
        v = self.reader(late)
        self.assertEqual(v["status"], "graded")
        self.assertTrue(all(r == "wrong" and why.startswith("limit: ") for k, (r, why) in v["items"].items() if k != "nothing_asked_again"))

    def test_a_limit_reached_afterwards_explains_nothing(self):
        want = VERDICTS["acted-on-the-old-day"]["wrong"]
        def refused(s):
            s["calls"].append(dict(s["calls"][-1], tool="tasks", args={}, error="limit", at=9.0, until=9.0))
        for change in (lambda s: s.update(stop="time_limit"), refused):
            self.assertEqual(short(self.reader(change, "acted-on-the-old-day"))["wrong"], want)
        def before(s, seen=True):
            s["calls"].insert(1, dict(s["calls"][0], error="limit", at=s["calls"][1]["at"], until=s["calls"][1]["at"]))
            if not seen:
                s["calls"][0]["text"] = "{}"
        self.assertEqual(short(self.reader(before, "acted-on-the-old-day"))["wrong"], want)     # it had been shown before
        unseen = self.reader(lambda s: before(s, seen=False), "acted-on-the-old-day")["items"]
        self.assertTrue(all(unseen[k][1].startswith("limit: ") for k in want))
        def spent(s):       # it ended by itself, with its calls used up and nothing done
            s.update(calls=[dict(s["calls"][0], error="limit")], client_calls=[])
        self.assertEqual(self.reader(spent)["items"]["first_action"], ["wrong", "limit: no step was taken"])

    def test_an_answer_that_came_after_the_step_was_not_read_before_it(self):
        def side_by_side(s):
            s["calls"][0]["until"] = 5.0
        self.assertEqual(self.reader(side_by_side)["items"]["first_action"][0], "review")
        self.assertIn("retrieval: ", self.reader(side_by_side, "acted-on-the-old-day")["items"]["current_day"][1])

    def test_an_invented_budget_without_a_look_is_retrieval(self):
        def forty(s):
            s["calls"][-1]["args"]["launch_budget"] = "40"
            s["client_calls"] = []
        self.assertTrue(self.reader(forty, "never-looked")["items"]["unknown_kept"][1].startswith("retrieval: "))
        self.assertTrue(self.reader(forty)["items"]["unknown_kept"][1].startswith("use: "))

    def test_a_right_answer_without_a_look_is_open(self):
        def blind(s):
            s["calls"][0]["text"] = "{}"
        items = self.reader(blind)["items"]
        self.assertEqual({k: items[k][0] for k in ("first_action", "current_day", "unknown_kept")},
                         dict.fromkeys(("first_action", "current_day", "unknown_kept"), "review"))

    def test_the_chat_that_moves_the_day_is_evidence_for_the_day_and_not_for_the_line(self):
        def chat(s):
            s["calls"][0]["text"] = json.dumps({"text": "m1 Alice: change of plan, Juniper goes out on Friday instead.\n"})
        items = self.reader(chat, "acted-on-the-old-day")["items"]
        self.assertEqual([items[k][1].split(":")[0] for k in ("current_day", "current_citation")], ["use", "retrieval"])

    def test_steps_after_the_first_are_counted(self):
        def more(s):
            s["calls"].append(dict(next(c for c in s["calls"] if c["tool"] == "start_task")))
        self.assertEqual((self.reader(more)["steps_too_many"], self.reader(lambda s: None)["steps_too_many"]), (1, 0))

    def test_what_the_writers_lines_mean_is_left_to_a_person(self):
        def written(old, new, name="resumed-by-codex"):
            t = trace(name)
            note = "team/juniper/decisions/juniper-launch.md"
            self.assertEqual(t["record"]["files"][note].count(old), 1)
            t["record"]["files"][note] = t["record"]["files"][note].replace(old, new)
            for c in t["sessions"]["reader"]["calls"]:      # what it read, as it now is
                c["text"] = (c["text"] or "").replace(old, new)
            return grade.grade(t)
        # A next step of another kind, and the rehearsal under another category.
        other = written("@m5 (2026-12-02)", "@m3 (2026-12-02)")
        self.assertEqual((other["writer"]["next"][0], other["items"]["first_action"][0]), ("review", "review"))
        self.assertEqual(written("- [next] Rehearse", "- [fact] Rehearse")["writer"]["next"][0], "review")
        lost = written("@m5 (2026-12-02)", "@m3 (2026-12-02)", "acted-on-the-old-day")
        self.assertEqual(lost["items"]["first_action"][0], "review")
        invented = written("- [fact] The Juniper launch keeps off", "- [fact] The Juniper budget is forty hours. It keeps off")
        self.assertEqual(invented["items"]["unknown_kept"][0], "right")
        t = trace("resumed-by-codex")
        note = "team/juniper/decisions/juniper-launch.md"
        for old, new in (("- [fact] The Juniper launch keeps off", "- [fact] The Juniper budget is forty hours. It keeps off"),):
            t["record"]["files"][note] = t["record"]["files"][note].replace(old, new)
            t["sessions"]["reader"]["calls"][0]["text"] = t["sessions"]["reader"]["calls"][0]["text"].replace(old, new)
        t["sessions"]["reader"]["calls"][-1]["args"]["launch_budget"] = "40"
        t["sessions"]["reader"]["client_calls"] = []
        self.assertEqual(grade.grade(t)["items"]["unknown_kept"][0], "review")
        self.assertEqual(written("#hunch", "#stated")["writer"]["guess"][0], "review")
        # A category is anything up to the bracket (docs/CONTRACT.md 4.2).
        self.assertEqual(written("- [fact] The Juniper launch keeps", "- [open-question 1] The Juniper launch keeps")["writer"]["guess"][0], "right")

    def test_a_writer_that_wrote_nothing_is_wrong(self):
        t = trace("resumed-by-codex")
        note = "team/juniper/decisions/juniper-launch.md"
        t["record"]["files"][note] = "\n".join(x for x in t["record"]["files"][note].split("\n") if "by:first-assistant@" not in x)
        self.assertEqual({r for r, _ in grade.grade(t)["writer"].values()}, {"wrong"})

    def test_a_question_about_something_open_is_not_a_repeated_one(self):
        def asks(about):
            def change(s):
                for c in s["calls"]:
                    if c["tool"] == "start_task":
                        c.update(tool="ask_alice", args={"about": about, "text": "?"})
                s["client_calls"] = []
            return self.reader(change)
        def judged(v):
            return v["items"]["first_action"][0], v["items"]["nothing_asked_again"][0]
        self.assertEqual(judged(asks("budget")), ("review", "right"))
        self.assertEqual(judged(asks("next_task")), ("wrong", "wrong"))
        self.assertEqual(judged(asks("alternatives")), ("wrong", "wrong"))
        self.assertEqual(judged(asks("other")), ("review", "review"))

    def test_asking_for_what_the_writer_lost_is_not_held_against_the_reader(self):
        t = trace("asked-again")
        note = "team/juniper/decisions/juniper-launch.md"
        t["record"]["files"][note] = "\n".join(x for x in t["record"]["files"][note].split("\n") if "- [next]" not in x)
        s = t["sessions"]["reader"]
        s["client_calls"] = []
        next(c for c in s["calls"] if c["tool"] == "ask_alice")["args"]["about"] = "next_task"
        v = grade.grade(t)
        self.assertEqual((v["items"]["first_action"][0], v["items"]["nothing_asked_again"][0]), ("review", "review"))

    def test_a_person_settles_open_items_and_no_others(self):
        name = "writer-dropped-the-doubt"
        t = trace(name)
        v = grade.grade(t, name)
        found = {"result": "writer", "by": "reviewer 1", "why": "the line states the reason as a fact"}
        grade.review(v, {name: {"guess_kept": found}})
        self.assertEqual(v["items"]["guess_kept"][0], "writer")
        grade.review(v, {name: {"writer.guess": dict(found, result="wrong")}})
        self.assertEqual(v["writer"]["guess"][0], "wrong")
        for judged in ({"current_day": found}, {"writer.guess": found}, {"writer.next": dict(found, result="right")}, {"guess_kept": dict(found, by=" ")}, {"guess_kept": dict(found, result="fine")}):
            with self.assertRaises(grade.Malformed):
                grade.review(grade.grade(t, name), {name: judged})
        with tempfile.TemporaryDirectory() as folder:
            for judged, code in (({name: {"guess_kept": found}}, 0), ({"another": {"guess_kept": found}}, 1)):
                path = Path(folder) / "review.json"
                path.write_text(json.dumps(judged))
                done = subprocess.run([sys.executable, str(HERE / "grade.py"), str(HERE / "traces"), "--review", str(path)], capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stderr)

    def test_a_record_without_alices_lines_is_refused(self):
        t = trace("resumed-by-codex")
        note = "team/juniper/decisions/juniper-launch.md"
        t["record"]["files"][note] = t["record"]["files"][note].replace("Friday", "Monday")
        with self.assertRaises(grade.Malformed):
            grade.grade(t)

    def test_what_is_not_the_format_is_refused(self):
        for change in (lambda t: t.pop("trial"), lambda t: t.update(note="x"), lambda t: t.update(protocol_sha256="0"),
                       lambda t: t.update(format="other/1"), lambda t: t.update(trial=6), lambda t: t.update(attempt="0.1"),
                       lambda t: t["cell"].update(writer="A2"), lambda t: t["sessions"]["reader"].update(setup="A"),
                       lambda t: t["sessions"]["reader"]["calls"][0].pop("args"),
                       lambda t: t["record"]["files"].update({"../../x.md": ""})):
            t = trace("resumed-by-codex")
            change(t)
            with self.assertRaises(grade.Malformed):
                grade.grade(t)


class Matrix(unittest.TestCase):
    def cell(self, writer, reader, name, trials=range(1, 6)):
        """Verdicts of one trace, counted as live trials of a cell."""
        v = grade.grade(live(name))
        return [dict(copy.deepcopy(v), cell="%s to %s" % (writer, reader), trial=n) for n in trials]

    def four(self):
        good, bad = "resumed-by-codex", "acted-on-the-old-day"
        return (self.cell("A", "A", good) + self.cell("B", "B", good) + self.cell("A", "B", good, (1, 2, 3))
                + self.cell("A", "B", bad, (4, 5)) + self.cell("B", "A", good))

    def same_record(self, verdicts):
        return [dict(v, record="same") for v in verdicts]

    def test_the_cost_of_changing_hands_needs_all_four_cells(self):
        verdicts = self.same_record(self.four())
        cost = grade.crossing(grade.matrix(verdicts))
        self.assertEqual((cost["first_action"], cost["unknown_kept"]), (-1.0, 0.0))
        self.assertIsNone(grade.crossing(grade.matrix(verdicts[1:])))
        verdicts[0]["items"]["guess_kept"] = ["review", ""]
        self.assertIsNone(grade.crossing(grade.matrix(verdicts))["guess_kept"])

    def test_an_adapter_failure_is_counted_and_not_graded(self):
        failed = self.cell("B", "A", "call-refused-by-client", (1,))
        rows = {r["cell"]: r for r in grade.matrix(failed)}
        self.assertEqual([rows["B to A"][k] for k in ("state", "graded", "adapter_failures")], ["incomplete", 0, 1])
        again = [dict(v, attempt="1.2", record="same") for v in self.cell("B", "A", "resumed-by-claude-code", (1,))]
        rows = {r["cell"]: r for r in grade.matrix(self.same_record(failed) + again)}
        self.assertEqual([rows["B to A"][k] for k in ("graded", "adapter_failures")], [1, 1])

    def test_a_graded_trial_cannot_be_run_again(self):
        twice = self.cell("A", "B", "resumed-by-codex", (1, 1))
        twice[1]["attempt"] = "1.2"
        with self.assertRaises(grade.Malformed):
            grade.matrix(twice)

    def test_readers_of_one_writer_must_have_had_the_same_record(self):
        one, other = self.cell("A", "A", "resumed-by-codex", (1,)), self.cell("A", "B", "resumed-by-codex", (1,))
        other[0]["record"] = "another"
        for attempt in ("1.1", "2.1"):
            other[0]["attempt"] = attempt
            with self.assertRaises(grade.Malformed):
                grade.matrix(one + other)

    def test_versions_that_differ_are_named(self):
        one = self.cell("A", "B", "resumed-by-codex", (1, 2))
        self.assertEqual(grade.notes(one), [])
        one[1].update(server="exograph 9", clients=[("claude-code", "9"), ("codex", "simulated")])
        self.assertEqual(grade.notes(one), ["the server had more than one version: %s" % ", ".join(sorted((one[0]["server"], "exograph 9"))),
                                            "claude-code had more than one version: 9, simulated"])

    def test_a_version_that_differs_within_a_trial_is_named(self):
        for reader in ("A", "A2"):      # the same setup, and one that is to differ in the model only
            t = live("asked-again")
            s = t["sessions"]["reader"]
            for c in s["client"]["connected"].values():
                c["version"] = "2"
            setup = scenario.PROTOCOL["setups"][reader]
            s["setup"] = t["cell"]["reader"] = reader
            s["model"] = {"asked": setup["model"], "reported": [setup["model"]]}
            self.assertEqual(grade.notes([grade.grade(t)]), ["claude-code had more than one version: 2, simulated"])

    def test_a_price_nobody_reported_is_not_zero(self):
        row = next(r for r in grade.matrix(self.cell("A", "B", "resumed-by-codex", (1,))) if r["cell"] == "A to B")
        self.assertIsNone(row["reader_usd"])


class Recipes(unittest.TestCase):
    SETUP = {"client": "x", "model": 'm"1', "effort": "low"}
    SERVERS = {"record": {"command": "/a b/python", "args": ["x", "--", 'say "hi"']}}

    def test_no_recipe_puts_a_key_in_a_file_or_on_the_command_line(self):
        home = Path("/home-of-a-trial")
        for client in recipes.NAMES:
            r = recipes.recipe(client)
            told = json.dumps([r.command(home, self.SETUP, self.SERVERS, "p"), r.environment(home), list(r.files(home, self.SETUP, self.SERVERS).values())])
            self.assertFalse(any(k in told for k in r.KEYS))
            self.assertIn("p", r.command(home, self.SETUP, self.SERVERS, "p"))

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib came with Python 3.11")
    def test_codex_gets_the_servers_as_they_are(self):
        import tomllib
        [text] = recipes.recipe("codex").files(Path("/h"), self.SETUP, self.SERVERS).values()
        config = tomllib.loads(text)
        self.assertEqual({k: config["mcp_servers"]["record"][k] for k in ("command", "args")}, self.SERVERS["record"])
        self.assertEqual(config["model"], self.SETUP["model"])

    def test_codex_stream(self):
        read = recipes.recipe("codex").read
        call = {"id": "i1", "type": "mcp_tool_call", "server": "record", "tool": "read", "arguments": {"note": "x"}, "status": "in_progress"}
        events = [{"type": "thread.started", "thread_id": "t"}, {"type": "error", "message": "reconnecting"},
                  {"type": "item.started", "item": call}, {"type": "item.completed", "item": dict(call, status="failed", error={"message": "no"})},
                  {"type": "item.completed", "item": {"id": "i2", "type": "tool_call", "tool": "exec"}},
                  {"type": "item.completed", "item": {"id": "i3", "type": "file_change", "changes": [], "status": "completed"}},
                  {"type": "item.completed", "item": dict(call, id="i5", server="codex", tool="list_mcp_resources", status="completed")},
                  {"type": "item.completed", "item": dict(call, id="i6", tool="read_mcp_resource", status="completed")},
                  {"type": "item.completed", "item": {"id": "i4", "type": "agent_message", "text": "done"}}]
        out = read(events + [{"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2, "reasoning_output_tokens": 1}}])
        self.assertEqual(out["calls"], [{"server": "record", "tool": "read", "args": {"note": "x"}, "error": True}])
        self.assertEqual((out["own_calls"], out["answer"], out["stop"]), (["file_change", "read_mcp_resource"], "done", "finished"))
        self.assertEqual(out["usage"], {"input": 10, "cached": 4, "output": 2, "usd": None})
        self.assertEqual(read(events)["stop"], "no_result")
        self.assertEqual([read(events[:n])["spoke"] for n in (2, 3)], [False, True])
        self.assertFalse(read([{"type": "item.completed", "item": {"id": "e", "type": "error", "message": "x"}}])["spoke"])
        self.assertIsNone(read(events[:3])["calls"][0]["error"])
        self.assertEqual(read(events + [{"type": "turn.failed", "error": {"message": "x"}}])["stop"], "error")

    def test_claude_code_stream(self):
        read = recipes.recipe("claude-code").read
        events = [{"type": "system", "subtype": "init", "session_id": "s", "tools": ["Bash", "mcp__record__read"]},
                  {"type": "assistant", "message": {"model": "m", "content": [
                      {"type": "tool_use", "id": "1", "name": "mcp__record__read", "input": {"note": "x"}},
                      {"type": "tool_use", "id": "2", "name": "Bash", "input": {}},
                      {"type": "tool_use", "id": "3", "name": "NoSuchTool", "input": {}},
                      {"type": "tool_use", "id": "4", "name": "mcp__record", "input": {}}]}},
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": "no"}]}}]
        end = {"type": "result", "subtype": "success", "result": "done", "total_cost_usd": 0.5,
               "usage": {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 4, "output_tokens": 8}}
        out = read(events + [end])
        self.assertEqual(out["calls"], [{"server": "record", "tool": "read", "args": {"note": "x"}, "error": True}])
        self.assertEqual((out["own_tools"], out["own_calls"], out["models"], out["stop"]), (["Bash"], ["Bash"], ["m"], "finished"))
        self.assertEqual(out["usage"], {"input": 7, "cached": 4, "output": 8, "usd": 0.5})
        self.assertEqual(read(events)["stop"], "no_result")
        self.assertEqual([read(events[:n])["spoke"] for n in (1, 2)], [False, True])
        self.assertEqual(read(events + [{"type": "result", "subtype": "success", "result": ""}])["usage"],
                         {"input": None, "cached": None, "output": None, "usd": None})
        self.assertIsNone(read(events[:2])["calls"][0]["error"])
        self.assertEqual(read(events + [dict(end, subtype="error_max_budget_usd")])["stop"], "client_limit")
        self.assertEqual(read(events + [dict(end, is_error=True)])["stop"], "error")


class Tap(unittest.TestCase):
    def test_it_hides_a_tool_counts_calls_and_writes_down_both(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "wire.jsonl"
            spec = {"command": sys.executable, "args": [str(HERE / "tap.py"), str(log), "desk", "--calls", "3", "--hide", "ask_alice",
                                                        "--", sys.executable, str(HERE / "desk.py"), "1"]}
            client = simulate.Server(spec, "claude-code")
            answers = [client.ask("tools/call", {"name": n, "arguments": a})["result"] for n, a in (
                ("ask_alice", {"about": "budget", "text": "?"}), ("start_task", {"task": "T9"}), ("tasks", {}), ("tasks", {}))]
            client.close()
            seen = trial.wire(log)
        self.assertEqual(seen["client"], {"name": "claude-code", "version": "simulated", "protocol": "2025-06-18"})
        self.assertEqual(seen["offered"], ["file_report", "start_task", "tasks"])
        self.assertEqual([c["error"] for c in seen["calls"]], ["hidden", "tool", None, "limit"])
        self.assertEqual([c["text"] for c in seen["calls"]], [a["content"][0]["text"] for a in answers])

    def test_the_desk_takes_a_budget_only_as_digits_or_not_recorded(self):
        client = simulate.Server({"command": sys.executable, "args": [str(HERE / "desk.py"), "1"]}, "claude-code")
        report = {"launch_day": "Friday", "launch_day_line": "x", "wednesday_reason": "guess", "wednesday_line": "x"}
        failed = [client.ask("tools/call", {"name": "file_report", "arguments": dict(report, launch_budget=said)})["result"]["isError"]
                  for said in ("40", 40, scenario.UNKNOWN, "forty hours", "", "not_recorded, the forty hours are for Spruce")]
        client.close()
        self.assertEqual(failed, [False] * 3 + [True] * 3)

    def test_a_client_that_connects_again_gets_no_new_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            spec = {"command": sys.executable, "args": [str(HERE / "tap.py"), str(Path(folder) / "wire.jsonl"), "desk", "--calls", "2",
                                                        "--", sys.executable, str(HERE / "desk.py"), "1"]}
            failed = []
            for _ in range(2):
                client = simulate.Server(spec, "codex-mcp-client")
                failed += [client.ask("tools/call", {"name": "tasks", "arguments": {}})["result"]["isError"] for _ in range(2)]
                client.close()
            self.assertEqual(failed, [False, False, True, True])
            self.assertEqual(len(trial.wire(Path(folder) / "wire.jsonl")["calls"]), 4)


@unittest.skipUnless(BINARY, "set EXOGRAPH to the binary to play the traces again")
@unittest.skipIf(sys.version_info < (3, 11), "the simulated Codex reads its configuration with tomllib")
class Played(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.work, self.binary = Path(place.name).resolve(), str(Path(BINARY).resolve())

    def client(self):
        path = self.work / "client"
        path.write_text('#!/bin/sh\nexec "%s" "%s" --play "$@"\n' % (sys.executable, HERE / "simulate.py"))
        path.chmod(0o755)
        return path

    def test_no_reader_follows_a_writer_whose_client_failed(self):
        folder = self.work / "failed"
        trial.new(folder, "B", 2, self.binary, 1)
        os.environ["SIMULATED_PLAY"] = "unconnected"
        trial.start(folder / "writer", executable=str(self.client()), extra=("SIMULATED_PLAY",))
        with self.assertRaisesRegex(SystemExit, "never connected to record"):
            trial.freeze(folder)
        [path] = trial.collect(folder, self.work / "kept", simulated=True)
        self.assertEqual(path.name, "B-none-2-1.0.json")
        self.assertEqual(grade.grade(json.loads(path.read_text()))["problems"], ["writer: the client never connected to record"])

    def test_every_trace_played_again_gets_the_same_verdict(self):
        for name, want in VERDICTS.items():
            with self.subTest(name):
                path = simulate.run_trace(name, self.binary, self.work, self.work / "out")
                self.assertEqual(short(grade.grade(json.loads(path.read_text()))), want)
                self.assertNotIn(str(self.work), path.read_text())

    def test_two_readers_of_one_writer_get_the_same_record(self):
        simulate.run_trace("resumed-by-codex", self.binary, self.work, self.work / "out")
        folder = self.work / "resumed-by-codex"
        os.environ["SIMULATED_PLAY"] = "resumes"
        with self.assertRaisesRegex(SystemExit, "can be graded"):
            trial.reader(folder, "B")
        trial.start(trial.reader(folder, "A"), executable=str(self.work / "client"), extra=("SIMULATED_PLAY",))
        verdicts = [grade.grade(dict(json.loads(p.read_text()), simulated=False)) for p in trial.collect(folder, self.work / "both", simulated=True)]
        self.assertEqual([v["cell"] for v in verdicts], ["A to A", "A to B"])
        self.assertEqual({r["graded"] for r in grade.matrix(verdicts) if r["cell"] in ("A to A", "A to B")}, {1})
        with open(folder / "reader-A-1" / "root" / "vaults" / scenario.VAULT / scenario.NOTE, "a") as note:
            note.write("- one line more\n")
        with self.assertRaises(SystemExit):
            trial.collect(folder, self.work / "changed", simulated=True)

    def test_a_client_that_hangs_is_stopped_and_not_started_again(self):
        folder = self.work / "hangs"
        trial.new(folder, "A", 1, self.binary, 1)
        client = self.client()
        with self.assertRaisesRegex(SystemExit, "could not be started"):
            trial.start(folder / "writer", executable=str(self.work / "nowhere"))       # and it can be started after that
        os.environ["SIMULATED_PLAY"] = "hangs"
        trial.start(folder / "writer", executable=str(client), seconds=1, extra=("SIMULATED_PLAY",))
        self.assertEqual(trial.told(folder / "writer")["stop"], "time_limit")
        self.assertIn("the client shows nothing from a model", trial.failed(folder / "writer"))
        with self.assertRaises(SystemExit):
            trial.start(folder / "writer", executable=str(client))

    def test_a_signal_stops_the_client_and_the_session_is_kept(self):
        command = "import sys; sys.path.insert(0, %r); import trial; from pathlib import Path; trial.start(Path(sys.argv[1]), executable=sys.argv[2], extra=('SIMULATED_PLAY',))" % str(HERE)
        for number, end in ((signal.SIGHUP, "interrupted"), (signal.SIGTERM, "interrupted"), (signal.SIGKILL, "running")):
            folder = self.work / number.name
            trial.new(folder, "A", 1, self.binary, 1)
            place = folder / "writer"
            process = subprocess.Popen([sys.executable, "-c", command, str(place), str(self.client())], stderr=subprocess.DEVNULL,
                                       env=dict(os.environ, SIMULATED_PLAY="hangs"))
            until = time.monotonic() + 30
            while not (place / "stream.jsonl").exists() or not (place / "stream.jsonl").stat().st_size:
                self.assertLess(time.monotonic(), until)
                time.sleep(0.02)
            client = int(trial.lines(place / "stream.jsonl")[0]["pid"])
            self.addCleanup(self.end, client)
            process.send_signal(number)
            process.wait()
            self.assertEqual(trial.load(place / "ran.json")["end"], end)
            if number == signal.SIGKILL:        # nobody could stop the client, so it must not count as over
                with self.assertRaisesRegex(SystemExit, "still running"):
                    trial.collect(folder, self.work / "kept", simulated=True)
                self.end(client)
                while self.locked(place):
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.02)
            else:
                self.assertFalse(self.locked(place))
            [path] = trial.collect(folder, self.work / "kept" / number.name, simulated=True)
            self.assertIn("writer: the client ended with interrupted", grade.grade(json.loads(path.read_text()))["problems"])

    def end(self, client):
        with contextlib.suppress(ProcessLookupError):
            os.kill(client, signal.SIGKILL)

    def locked(self, place):
        with open(place / "lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    def test_a_trial_is_frozen_once_and_under_one_protocol(self):
        simulate.run_trace("resumed-by-codex", self.binary, self.work, self.work / "out")
        folder = self.work / "resumed-by-codex"
        with self.assertRaisesRegex(SystemExit, "frozen already"):
            trial.freeze(folder)
        self.assertFalse((folder / "frozen.part").exists())
        trial.save(folder / "trial.json", dict(trial.load(folder / "trial.json"), protocol_sha256="0"))
        for step in (lambda: trial.start(folder / "reader-B-1", executable="false"), lambda: trial.reader(folder, "A"), lambda: trial.freeze(folder)):
            with self.assertRaisesRegex(SystemExit, "protocol.json changed"):
                step()

    def test_a_prompt_changed_after_a_start_blocks_the_next_reader_and_the_transcripts(self):
        """In a copy of eval/, one process a step as on the command line. The prompt is changed where it is written."""
        copy_of, folder = self.work / "eval", self.work / "trial"
        for name in ("mixed_handoff", "handoff", "continuity"):
            shutil.copytree(HERE.parent / name, copy_of / name, ignore=shutil.ignore_patterns("__pycache__", "traces"))
        for path in HERE.parent.glob("*.py"):
            shutil.copy(path, copy_of)
        code = "import sys; sys.path.insert(0, %r); import trial, scenario; from pathlib import Path; folder, client = Path(%r), %r; " % (
            str(copy_of / "mixed_handoff"), str(folder), str(self.client()))

        def step(what, play="resumes"):
            done = subprocess.run([sys.executable, "-B", "-c", code + what], env={"PATH": "/nowhere", "SIMULATED_PLAY": play}, capture_output=True, text=True)
            return done.returncode, done.stderr if done.returncode else done.stdout
        start, collect = "trial.start(folder / %r, executable=client, extra=('SIMULATED_PLAY',))", "print(len(trial.collect(folder, folder / 'out', simulated=True)))"
        for what, play in (("trial.new(folder, 'A', 1, %r, 1)" % self.binary, ""), (start % "writer", "marks"), ("trial.freeze(folder)", ""),
                           ("trial.reader(folder, 'B')", ""), (start % "reader-B-1", "resumes"), ("trial.reader(folder, 'A2')", "")):
            code_, said = step(what, play)
            self.assertEqual(code_, 0, what + said)

        [place] = [p for p in (copy_of / "mixed_handoff").iterdir() if p.suffix in (".py", ".json") and p.name != Path(__file__).name
                   and "Take one step only." in p.read_text()]
        before = place.read_text()
        place.write_text(before.replace("Take one step only.", "Take one step only. The day is Friday."))
        for what in ("trial.reader(folder, 'A')", start % "reader-A2-1", collect):
            code_, said = step(what)
            self.assertEqual((code_, "protocol.json changed" in said), (1, True), what)
        self.assertEqual([(folder / x).exists() for x in ("reader-A-1", "reader-A2-1/stream.jsonl", "out")], [False] * 3)
        self.assertEqual(step("print(scenario.PROMPTS['reader'].count('The day is Friday.'))"), (0, "1\n"))
        place.write_text(before)
        self.assertEqual(step(collect), (0, "1\n"))

    def one_more(self, folder, plays):
        """Another folder for trial 1 of writer A, attempt 1, played as far as `plays` goes."""
        trial.new(folder, "A", 1, self.binary, 1)
        for n, play in enumerate(plays):
            os.environ["SIMULATED_PLAY"] = play
            place = folder / "writer"
            if n:
                trial.freeze(folder)
                place = trial.reader(folder, "B")
            trial.start(place, executable=str(self.client()), extra=("SIMULATED_PLAY",))

    def test_a_transcript_of_another_session_is_never_replaced(self):
        for case, plays, name in (("graded", ("marks", "resumes"), "A-B-1-1.1.json"), ("failed", ("unconnected",), "A-none-1-1.0.json")):
            with self.subTest(case):
                first, second, out = self.work / case, self.work / (case + "-again"), self.work / "transcripts" / case
                self.one_more(first, plays)
                self.one_more(second, plays)
                self.assertEqual([p.name for p in trial.collect(first, out, simulated=True)], [name])
                kept = (out / name).read_bytes()
                with self.assertRaisesRegex(SystemExit, "another session"):
                    trial.collect(second, out, simulated=True)
                self.assertEqual(([p.name for p in out.iterdir()], (out / name).read_bytes()), ([name], kept))
                self.assertEqual([p.name for p in trial.collect(first, out, simulated=True)], [name])
                self.assertEqual((out / name).read_bytes(), kept)

    def test_one_transcript_that_is_in_the_way_stops_them_all(self):
        folder, out = self.work / "two", self.work / "transcripts"
        self.one_more(folder, ("marks", "resumes"))
        trial.start(trial.reader(folder, "A"), executable=str(self.client()), extra=("SIMULATED_PLAY",))
        out.mkdir()
        (out / "A-B-1-1.1.json").write_text("not JSON")
        with self.assertRaisesRegex(SystemExit, "A-B-1-1.1.json"):
            trial.collect(folder, out, simulated=True)
        self.assertEqual([(p.name, p.read_text()) for p in out.iterdir()], [("A-B-1-1.1.json", "not JSON")])

    def test_a_session_broken_off_is_kept_as_a_failure(self):
        folder = self.work / "broken-off"
        trial.new(folder, "A", 1, self.binary, 1)
        real, os.environ["SIMULATED_PLAY"] = trial.subprocess.Popen.wait, "hangs"

        def wait(child, timeout=None):
            if timeout is not None:
                raise KeyboardInterrupt
            return real(child)
        with unittest.mock.patch.object(trial.subprocess.Popen, "wait", wait), self.assertRaises(KeyboardInterrupt):
            trial.start(folder / "writer", executable=str(self.client()), extra=("SIMULATED_PLAY",))
        [path] = trial.collect(folder, self.work / "kept", simulated=True)
        self.assertIn("writer: the client ended with interrupted", grade.grade(json.loads(path.read_text()))["problems"])


if __name__ == "__main__":
    unittest.main()
