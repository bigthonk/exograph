#!/usr/bin/env python3
"""Checks of run.py that need no exograph: python3 eval/context_cost/run_test.py

The server is a stand-in that gives fixed answers. run.py itself checks the real one.
"""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402

NOTE = {"vault": "org", "note": run.HANDOFF, "checksum": "sha256:1"}
OLD = "- [decision] Finished exports are kept for 30 days #stated"
NEW = "- [supersedes] Finished exports are kept for 14 days, replacing [[Export service handoff#^aaa]]"
ANSWER = [("14 days", "org/%s#^0abfb358e64a" % run.HANDOFF)]
PATTERN = run.QUESTIONS["decision"]["answer"]


def hit(line, line_id, text=None, superseded=False):
    out = {"loc": dict(NOTE, lines=[line, line], line_id=line_id)}
    if superseded:
        out["superseded_by"] = [dict(NOTE, lines=[20, 20], line_id="0abfb358e64a")]
    if text:
        out["text"] = [text]
    return out


def served(text, lines=None, **more):
    loc = dict(NOTE, lines=lines) if lines else NOTE
    return dict({"loc": loc, "text": text, "truncated": False}, **more)


class StandIn:
    """A session that gives the next of `bodies` to each request."""

    def __init__(self, *bodies):
        self.bodies, self.calls = list(bodies), []

    def ask(self, tool, **args):
        self.calls.append((tool, args))
        return self.bodies.pop(0)


def ask(strategy, *bodies, pattern=PATTERN):
    session, reader = StandIn(*bodies), run.Reader(pattern)
    run.STRATEGIES[strategy](session, reader, "a query")
    return reader.answers(), session.calls


class Strategies(unittest.TestCase):
    def test_targeted_reads_skip_a_superseded_hit_and_stop_at_the_answer(self):
        answers, calls = ask(
            "concise search, targeted reads",
            {"hits": [hit(15, "aaa", superseded=True), hit(20, "0abfb358e64a"), hit(23, "bbb")]},
            served(NEW + "\n", [20, 20]))
        self.assertEqual(answers, ANSWER)
        self.assertEqual([tool for tool, _ in calls], ["search", "read"])
        self.assertEqual(calls[1][1], {"vault": "org", "note": run.HANDOFF, "lines": [20, 20]})
        self.assertNotIn("verbosity", calls[0][1])

    def test_targeted_reads_try_every_hit_before_there_is_no_answer(self):
        answers, calls = ask(
            "concise search, targeted reads", {"hits": [hit(12, "aaa"), hit(13, "bbb")]},
            served("- [fact] one\n", [12, 12]), served("- [fact] two\n", [13, 13]))
        self.assertEqual((answers, len(calls)), ([], 3))

    def test_a_detailed_search_answers_from_the_hits(self):
        answers, calls = ask("detailed search", {"hits": [
            hit(15, "aaa", OLD, superseded=True), hit(20, "0abfb358e64a", NEW)]})
        self.assertEqual((answers, len(calls)), (ANSWER, 1))

    def test_a_full_read_takes_the_answer_from_the_note_and_reads_it_once(self):
        search = {"hits": [hit(3, "aaa", OLD, superseded=True), hit(4, "0abfb358e64a", NEW)]}
        text = "# Export service handoff\n\n%s\n%s\n" % (OLD, NEW)
        answers, calls = ask("detailed search, full note", search,
                             served(text, superseded=[{"line": 3, "by": []}]))
        self.assertEqual((answers, len(calls)), (ANSWER, 2))
        answers, _ = ask("detailed search, full note", search, served("# Export service handoff\n"))
        self.assertEqual(answers, [], "the text of the hit was taken for the note's")


class FakeServer:
    """mcp.Server with a fixed tool list and exit code."""

    def __init__(self, listed, wire=None, violations=(), code=0):
        line = wire or run.compact({"result": {"tools": listed}})
        self.proc = SimpleNamespace(stdout=io.BytesIO(line.encode()))
        self.listed, self.violations, self.code, self.closed = listed, list(violations), code, 0
        self.answer = None

    def call(self, tool, args):
        text = run.compact(self.answer)
        frame = {"result": {"content": [{"type": "text", "text": text}], "structuredContent": self.answer}}
        self.proc.stdout.stream = io.BytesIO(run.compact(frame).encode())
        self.proc.stdout.readline()
        return True, self.answer, 0.0

    def handshake(self):
        pass

    def tools(self):
        self.proc.stdout.readline()
        return self.listed

    def close(self):
        self.closed += 1
        return self.code


class Sessions(unittest.TestCase):
    TOOLS = [dict(tool, name=name) for name, tool in run.mcp.contract_tools().items()]

    def session(self, server, failure=None):
        """The bytes of the tool list; the server must be closed once whatever happens."""
        try:
            with mock.patch.object(run.mcp, "Server", return_value=server):
                with run.Session("exograph", "root") as session:
                    if failure:
                        raise failure
                    return session.tools_bytes
        finally:
            self.assertEqual(server.closed, 1)

    def test_the_contract_s_tool_list_is_counted_as_sent(self):
        self.assertEqual(self.session(FakeServer(self.TOOLS)), run.size(self.TOOLS))

    def test_a_session_that_breaks_the_contract_fails(self):
        for name, server in {
            "a tool missing": FakeServer(self.TOOLS[1:]),
            "a tool twice": FakeServer(self.TOOLS + self.TOOLS[:1]),
            "a description changed": FakeServer([dict(self.TOOLS[0], description="")] + self.TOOLS[1:]),
            "other bytes on the wire": FakeServer(self.TOOLS, wire=run.json.dumps(self.TOOLS)),
            "a response shape broken": FakeServer(self.TOOLS, violations=["search: no hits"]),
            "a bad exit": FakeServer(self.TOOLS, code=1),
        }.items():
            with self.subTest(name), self.assertRaises(run.Failed):
                self.session(server)

    def test_a_call_counts_its_arguments_and_the_text_block_once(self):
        server = FakeServer(self.TOOLS)
        server.answer = {"text": "café"}
        with mock.patch.object(run.mcp, "Server", return_value=server):
            with run.Session("exograph", "root") as session:
                self.assertEqual(session.ask("read", note="é.md"), server.answer)
        self.assertEqual(session.calls, [{"tool": "read", "arguments": {"note": "é.md"},
                                          "argument_bytes": len('{"note":"e.md"}') + 1,
                                          "returned_bytes": len('{"text":"cafe"}') + 1}])

    def test_a_failure_in_a_session_is_the_one_reported(self):
        with self.assertRaisesRegex(run.Failed, "the first"):
            self.session(FakeServer(self.TOOLS, code=1), run.Failed("the first"))


class Answers(unittest.TestCase):
    def test_a_line_that_only_mentions_the_answer_is_not_a_decision(self):
        reader = run.Reader(PATTERN)
        reader.read(served("- [hunch] Finished exports are kept for 14 days\n"))
        self.assertEqual(reader.answers(), [])

    def test_an_id_of_another_version_of_the_note_is_not_the_source(self):
        reader = run.Reader(PATTERN)
        reader.search({"hits": [hit(1, "0abfb358e64a")]})
        reader.read({"loc": dict(NOTE, checksum="sha256:2"), "text": NEW, "truncated": False})
        self.assertEqual(reader.answers(), [("14 days", "org/%s#^None" % run.HANDOFF)])

    def test_reading_the_line_above_keeps_a_line_already_served(self):
        reader = run.Reader(PATTERN)
        reader.read(served(NEW + "\n", [20, 20]))
        reader.read(served("- [fact] one\n", [19, 19]))
        self.assertTrue(reader.was_served("kept for 14 days"))

    def test_a_read_that_was_cut_short_fails(self):
        with self.assertRaises(run.Failed):
            run.Reader(PATTERN).read(dict(served(NEW), truncated=True))

    def test_every_wrong_answer_is_a_problem(self):
        def wrong(name, answers, served=True):
            return bool(run.problems([run.row(name, "detailed search", answers, served, 0, [])]))

        self.assertFalse(wrong("decision", ANSWER))
        self.assertFalse(wrong("no-answer", []))
        self.assertTrue(wrong("decision", []))
        self.assertTrue(wrong("decision", [("30 days", ANSWER[0][1])]))
        self.assertTrue(wrong("decision", [("14 days", "org/other.md#^0abfb358e64a")]))
        self.assertTrue(wrong("decision", ANSWER + ANSWER))
        self.assertTrue(wrong("no-answer", ANSWER))
        self.assertTrue(wrong("no-answer", [], served=False), "an empty search passed for no answer")

    def test_a_control_must_give_its_own_answer(self):
        def control(answers):
            row = run.row("decision", "detailed search", answers, True, 0, [])
            with mock.patch.object(run, "prepare"), mock.patch.object(run, "measure", return_value=row):
                run.control(None, None, "decision", None, run.WITHOUT_CURRENT)

        control(run.WITHOUT_CURRENT)
        for answers in (ANSWER, []):
            with self.assertRaises(run.Failed):
                control(answers)


class Counts(unittest.TestCase):
    def test_bytes_are_those_of_compact_json_in_utf8(self):
        self.assertEqual(run.size({"query": "é", "limit": 5}), len('{"query":"é","limit":5}') + 1)

    def test_a_row_keeps_the_categories_apart(self):
        call = lambda tool, sent, back: {"tool": tool, "argument_bytes": sent, "returned_bytes": back}
        r = run.row("decision", "detailed search", ANSWER, True, 1000,
                    [call("search", 10, 200), call("read", 20, 300), call("read", 30, 400)])
        self.assertEqual(r["requests"], {"tools/list": 1, "search": 1, "read": 2})
        self.assertEqual(r["bytes"], {"tools/list": 1000, "arguments": 60, "returned": 900, "total": 1960})


class Report(unittest.TestCase):
    def main(self, *results):
        """main() with the server's part replaced: (exit, output, what --out holds)."""
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(run.os.environ), \
                mock.patch.object(run, "prepare"), mock.patch.object(run, "control"), \
                mock.patch.object(run, "measure_all", side_effect=list(results)), \
                contextlib.redirect_stdout(out):
            path = Path(tmp) / "report.json"
            path.write_text("null")  # the report of an earlier run
            argv = ["run.py", "--binary", "/bin/echo", "--out", str(path)]
            with mock.patch.object(sys, "argv", argv):
                try:
                    run.main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            return code, out.getvalue(), run.json.loads(path.read_text()) if path.exists() else None

    def rows(self, answers=ANSWER, returned=5):
        calls = [{"tool": "search", "argument_bytes": 4, "returned_bytes": returned}]
        return [run.row("decision", "detailed search", answers, True, 9, calls)]

    def test_estimates_are_labelled_and_apart_from_what_was_measured(self):
        code, text, report = self.main(self.rows(), self.rows())
        self.assertEqual(code, 0)
        self.assertIsNone(report["measured_tokens"])
        self.assertNotIn("tokens", str(report["measured"]))
        self.assertEqual(report["estimated_tokens"]["rows"][0]["tokens"],
                         {"tools/list": 3, "arguments": 1, "returned": 2, "total": 5})
        self.assertLess(text.index("MEASURED: requests and bytes"), text.index("ESTIMATED TOKENS: "))
        self.assertIn("MEASURED TOKENS: none", text)

    def test_a_missing_answer_fails_and_leaves_no_report(self):
        code, _, report = self.main(self.rows([]), self.rows([]))
        self.assertIn("expected [('14 days'", code)
        self.assertIsNone(report)

    def test_a_server_that_dies_is_a_failure_and_not_a_traceback(self):
        for error in (RuntimeError("the server closed its output"), FileNotFoundError("no such binary")):
            code, _, report = self.main(error)
            self.assertEqual(code, "FAIL\n%s" % error)
            self.assertIsNone(report)

    def test_a_second_run_that_differs_fails(self):
        code, _, report = self.main(self.rows(), self.rows(returned=6))
        self.assertIn("a second run", code)
        self.assertIsNone(report)


if __name__ == "__main__":
    unittest.main()
