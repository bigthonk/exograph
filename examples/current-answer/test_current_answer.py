#!/usr/bin/env python3
"""Tests of the current-answer example, offline, on responses recorded from a real server.

    python3 examples/current-answer/test_current_answer.py

record.py --check compares the recording with a binary.
"""

import os
import unittest

import baseline
import current_answer as ca
from fixture_root import FIXTURE
from tool_client import Replay, Session

DOCUMENT = baseline.load_cases()
ALIAS = {place: alias for alias, place in DOCUMENT["lines"].items()}
CASES = {case["id"]: case for case in DOCUMENT["cases"]}
LISTS = ("current", "previous", "upcoming", "unconfirmed", "undated")


def ask(case, client=None, **more):
    return ca.current_answer(client or Replay(baseline.RESPONSES), case["query"], case["on"],
                             case.get("project"), case.get("vault"), **more)


def summary(answer):
    """The answer in the words of cases.json."""
    out = {"state": answer["state"]}
    if answer["reason"]:
        out["reason"] = answer["reason"]
    for name in LISTS:
        if answer[name]:
            out[name] = {ALIAS[receipt["id"]] for receipt in answer[name]}
    if "projects" in answer:
        out["projects"] = {"%(vault)s:%(note)s" % p: summary(p["answer"]) for p in answer["projects"]}
    return out


def expected(expect):
    out = {k: set(v) if k in LISTS else v for k, v in expect.items()}
    if "projects" in out:
        out["projects"] = {name: expected(e) for name, e in out["projects"].items()}
    return out


def receipts(answer):
    for name in LISTS:
        yield from answer[name]
    for project in answer.get("projects", []):
        yield from receipts(project["answer"])


class Changed:
    """The recorded responses, each passed through `change(tool, args, body)`."""

    def __init__(self, change):
        self.replay, self.change, self.calls = Replay(baseline.RESPONSES), change, 0

    def call(self, tool, args):
        self.calls += 1
        ok, body = self.replay.call(tool, args)
        self.change(tool, args, body)
        return ok, body


class Answers(unittest.TestCase):
    def test_every_case(self):
        for name, case in CASES.items():
            with self.subTest(name):
                self.assertEqual(summary(ask(case)), expected(case["expect"]))

    def test_the_first_hit_alone_does_not_do(self):
        scores = baseline.score(Replay(baseline.RESPONSES), DOCUMENT).values()
        self.assertEqual((sum(p for p, _ in scores), sum(d for _, d in scores), len(scores)),
                         (10, 14, 34))

    def test_quotes_and_sources_are_in_the_files(self):
        seen = 0
        for case in CASES.values():
            for receipt in receipts(ask(case)):
                with self.subTest(case["id"], line=receipt["id"]):
                    path = os.path.join(FIXTURE, "vaults", receipt["vault"], receipt["note"])
                    with open(path, encoding="utf-8") as f:
                        self.assertEqual(receipt["quote"], f.read().split("\n")[receipt["line"] - 1])
                    for note in receipt["source_notes"]:
                        self.assertTrue(note["note"].startswith("sources/"))
                        self.assertTrue(os.path.isfile(
                            os.path.join(FIXTURE, "vaults", note["vault"], note["note"])))
                    self.assertEqual(receipt["has_source"], bool(receipt["source_notes"]))
                    seen += 1
        self.assertGreater(seen, 40)

    def test_raw_history_search_still_leads_with_the_old_wording(self):
        ok, body = Replay(baseline.RESPONSES).call("search", {
            "query": "support rota", "scope": ["notes"], "limit": 200})
        ids = [h["loc"]["line_id"] for h in body["hits"] if "line_id" in h["loc"]]
        self.assertTrue(ok)
        self.assertEqual(ids, [DOCUMENT["lines"]["rota-tuesday"].split("^")[1]])


class Text(unittest.TestCase):
    def text(self, name):
        return "\n".join(ca.show(ask(CASES[name])))

    def test_a_dispute_shows_both_quotes(self):
        text = self.text("conflicting-lines")
        self.assertTrue(text.startswith("DISPUTED"))
        self.assertIn("kept for 90 days", text)
        self.assertIn("kept for 30 days", text)

    def test_sources_and_their_absence(self):
        self.assertIn("source: [[Weekly 2026-12-01]] at m5", self.text("changed-wording"))
        self.assertIn("file: org:sources/weekly-2026-12-01.md", self.text("changed-wording"))
        self.assertRegex(self.text("no-source"), r"(?m)^ +NO SOURCE$")
        self.assertIn("NO SOURCE: stated without one (retention call 2026-11-21)", self.text("owner-fiat"))
        self.assertIn("SOURCE NOT FOUND: [[Badge handbook]] at p.4", self.text("missing-source"))

    def test_how_a_previous_line_ended(self):
        self.assertIn("; replaced 2026-12-01", self.text("changed-wording"))
        self.assertIn("; answered 2026-10-09", self.text("answered-objection"))
        self.assertIn("; ended 2026-11-15", self.text("ended"))

    def test_terminal_escapes_are_shown_not_sent(self):
        self.assertEqual(ca.printable("a\x1b[2Jb\u202ec\u00e9"), "a\\u001b[2Jb\\u202ec\u00e9")


class Trust(unittest.TestCase):
    """When the calls do not fit together there is no confident answer."""

    case = CASES["changed-wording"]

    def test_an_answer_cut_short_is_not_current(self):
        def cut(tool, args, body):
            if tool == "search" and "as_of" not in args:
                body["partial"] = [{"vault": "org", "note": "policies/on-call.md"}]
        answer = ask(self.case, Changed(cut))
        self.assertEqual((answer["state"], answer["reason"]), ("unknown", "incomplete"))
        self.assertIn("may not be the whole answer", "\n".join(ca.show(answer)))

    def test_more_lines_than_the_limit_is_not_current(self):
        limit, ca.MAX_LINES = ca.MAX_LINES, 1
        try:
            answer = ask(self.case)
        finally:
            ca.MAX_LINES = limit
        self.assertEqual((answer["state"], answer["reason"]), ("unknown", "incomplete"))

    def test_every_page_is_read(self):
        class Paged:
            """One hit per page."""
            replay = Replay(baseline.RESPONSES)

            def call(self, tool, args):
                args = dict(args)
                at = int(args.pop("cursor", 0))
                ok, body = self.replay.call(tool, args)
                if tool == "search" and len(body["hits"]) > 1:
                    more = at + 1 < len(body["hits"])
                    body.update(hits=body["hits"][at:at + 1], more=more)
                    if more:
                        body["cursor"] = str(at + 1)
                return ok, body

        for name in ("conflicting-lines", "same-name-projects"):
            self.assertEqual(ask(CASES[name], Paged()), ask(CASES[name]))

    def test_a_note_that_changes_once_is_asked_again(self):
        state = {"changed": False}

        def change(tool, args, body):
            if tool == "read" and not state["changed"]:
                state["changed"] = True
                body["loc"]["checksum"] = "sha256:" + "0" * 64
        self.assertEqual(ask(self.case, Changed(change), waits=(0,)), ask(self.case))
        self.assertTrue(state["changed"])

    def test_a_note_that_keeps_changing_is_an_error(self):
        def change(tool, args, body):
            if tool == "read":
                body["loc"]["checksum"] = "sha256:" + "0" * 64
        with self.assertRaises(ca.Moved):
            ask(self.case, Changed(change), waits=(0, 0))

    def test_a_quote_that_is_not_the_line_is_refused(self):
        def change(tool, args, body):
            if tool == "read":
                body["text"] = body["text"].replace("Thursday", "Friday")
        with self.assertRaises(ca.Moved):
            ask(self.case, Changed(change), waits=())

    def test_a_dated_search_that_disagrees_is_refused(self):
        def change(tool, args, body):
            if tool == "search" and "as_of" in args:
                body["hits"] = []
        with self.assertRaises(ca.Moved):
            ask(CASES["conflicting-lines"], Changed(change), waits=())

    def test_a_named_project_takes_no_line_of_another_note(self):
        case = CASES["same-name-chosen"]
        ok, other = Replay(baseline.RESPONSES).call("search", {
            "query": "audit logs", "scope": ["notes"], "limit": ca.PAGE, "verbosity": "detailed"})
        self.assertTrue(ok)

        def change(tool, args, body):   # as a path holding `*` could match two notes
            if tool == "search":
                body["hits"] += [{**hit, "text": ["launch date"]} for hit in other["hits"]]
        self.assertEqual(ask(case, Changed(change)), ask(case))

    def test_a_caller_without_a_vault_is_told_so(self):
        def change(tool, args, body):
            body.update(hits=[], vaults=[])
        answer = ask(CASES["no-evidence"], Changed(change))
        self.assertEqual((answer["state"], answer["reason"]), ("unknown", "no_vault"))

    def test_a_day_is_needed(self):
        for on in ("2026-12", "2026-02-30", "main"):
            with self.assertRaises(ValueError):
                ask({**self.case, "on": on})

    def test_the_session_cannot_write(self):
        with self.assertRaises(ValueError):
            Session.call(object(), "note_append", {})


if __name__ == "__main__":
    unittest.main()
