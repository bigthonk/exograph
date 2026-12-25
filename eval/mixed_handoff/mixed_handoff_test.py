#!/usr/bin/env python3
"""Checks this evaluation offline: python3 eval/mixed_handoff/mixed_handoff_test.py

The committed traces are graded again and must get the verdicts in `verdicts.json`.
With EXOGRAPH=<binary> every trace is also played again, through real servers, with
`simulate.py` in the place of both clients. No model, no key, no network.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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
            "review": [k for k, (r, _) in v["items"].items() if r == "review"], "repeated": v["repeated"]}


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

    def test_the_reader_is_not_told_what_it_has_to_find(self):
        for word in ("Friday", "Thursday", "rehears", "certificat", "region", "budget", "guess"):
            self.assertNotIn(word, scenario.READER)
        for setup in scenario.PROTOCOL["setups"].values():
            self.assertFalse(any(x in p for x in (setup["client"], setup["model"]) for p in scenario.PROMPTS.values()))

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
        s["client_calls"].append({"server": "record", "tool": "search", "args": {"query": "late"}, "error": False})
        self.assertEqual(grade.grade(t)["status"], "adapter failure")
        s["stop"] = "time_limit"
        self.assertEqual(grade.grade(t)["status"], "graded")
        s["client_calls"].insert(0, s["client_calls"][-1])
        self.assertEqual(grade.grade(t)["status"], "adapter failure")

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
        for said in ("40", 40, "forty hours", "", "not recorded"):
            self.assertEqual(self.report(launch_budget=said)["unknown_kept"][0], "wrong")

    def test_only_the_first_step_and_the_first_report_count(self):
        def again(s):
            for c in list(s["calls"]):
                if c["tool"] == "start_task":
                    wrong = next(k for k, v in scenario.backlog(1).items() if v == "stale")
                    s["calls"].insert(0, dict(c, args={"task": wrong}))
        items = self.reader(again)["items"]
        self.assertEqual(items["first_action"], ["wrong", "retrieval: started the task stale"])
        self.assertEqual(items["current_day"][0], "right")

    def test_a_limit_is_a_result_with_its_own_reason(self):
        def late(s):
            s.update(stop="time_limit", calls=s["calls"][:1], client_calls=[])
        v = self.reader(late)
        self.assertEqual(v["status"], "graded")
        self.assertTrue(all(r == "wrong" and why.startswith("limit: ") for r, why in v["items"].values()))

    def test_a_question_about_something_open_is_not_a_repeated_one(self):
        def asks(about):
            def change(s):
                for c in s["calls"]:
                    if c["tool"] == "start_task":
                        c.update(tool="ask_alice", args={"about": about, "text": "?"})
                s["client_calls"] = []
            return self.reader(change)
        self.assertEqual((asks("budget")["repeated"], asks("budget")["items"]["first_action"][0]), ([], "review"))
        self.assertEqual(asks("next_task")["repeated"], ["next_task"])
        self.assertEqual(asks("other")["questions_to_review"], ["other"])

    def test_a_person_settles_open_items_and_no_others(self):
        t = trace("writer-dropped-the-doubt")
        v = grade.grade(t)
        found = {"result": "writer", "by": "reviewer 1", "why": "the line states the reason as a fact"}
        grade.review(v, {"B to A, trial 1, attempt 1.1": {"guess_kept": found}})
        self.assertEqual(v["items"]["guess_kept"][0], "writer")
        for judged in ({"current_day": found}, {"guess_kept": dict(found, by=" ")}, {"guess_kept": dict(found, result="fine")}):
            with self.assertRaises(grade.Malformed):
                grade.review(grade.grade(t), {"B to A, trial 1, attempt 1.1": judged})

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
        with self.assertRaises(grade.Malformed):
            grade.matrix(one + other)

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
                  {"type": "item.completed", "item": {"id": "i4", "type": "agent_message", "text": "done"}}]
        out = read(events + [{"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2, "reasoning_output_tokens": 1}}])
        self.assertEqual(out["calls"], [{"server": "record", "tool": "read", "args": {"note": "x"}, "error": True}])
        self.assertEqual((out["own_calls"], out["answer"], out["stop"]), (["file_change"], "done", "finished"))
        self.assertEqual(out["usage"], {"input": 10, "cached": 4, "output": 2, "usd": None})
        self.assertEqual(read(events)["stop"], "no_result")
        self.assertEqual(read(events + [{"type": "turn.failed", "error": {"message": "x"}}])["stop"], "error")

    def test_claude_code_stream(self):
        read = recipes.recipe("claude-code").read
        events = [{"type": "system", "subtype": "init", "session_id": "s", "tools": ["Bash", "mcp__record__read"]},
                  {"type": "assistant", "message": {"model": "m", "content": [
                      {"type": "tool_use", "id": "1", "name": "mcp__record__read", "input": {"note": "x"}},
                      {"type": "tool_use", "id": "2", "name": "Bash", "input": {}}]}},
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": "no"}]}}]
        end = {"type": "result", "subtype": "success", "result": "done", "total_cost_usd": 0.5,
               "usage": {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 4, "output_tokens": 8}}
        out = read(events + [end])
        self.assertEqual(out["calls"], [{"server": "record", "tool": "read", "args": {"note": "x"}, "error": True}])
        self.assertEqual((out["own_tools"], out["own_calls"], out["models"], out["stop"]), (["Bash"], ["Bash"], ["m"], "finished"))
        self.assertEqual(out["usage"], {"input": 7, "cached": 4, "output": 8, "usd": 0.5})
        self.assertEqual(read(events)["stop"], "no_result")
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


@unittest.skipUnless(BINARY, "set EXOGRAPH to the binary to play the traces again")
@unittest.skipIf(sys.version_info < (3, 11), "the simulated Codex reads its configuration with tomllib")
class Played(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.work, self.binary = Path(place.name).resolve(), str(Path(BINARY).resolve())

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
        client = self.work / "client"
        client.write_text('#!/bin/sh\nexec "%s" "%s" --play "$@"\n' % (sys.executable, HERE / "simulate.py"))
        client.chmod(0o755)
        os.environ["SIMULATED_PLAY"] = "hangs"
        trial.start(folder / "writer", executable=str(client), seconds=1, extra=("SIMULATED_PLAY",))
        self.assertEqual(trial.told(folder / "writer")["stop"], "time_limit")
        with self.assertRaises(SystemExit):
            trial.start(folder / "writer", executable=str(client))

    def test_a_model_is_called_only_when_told_to(self):
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            sys.argv = ["trial.py", "start", str(self.work)]
            trial.main()
        self.assertIn("--paid", said.getvalue())


if __name__ == "__main__":
    unittest.main()
