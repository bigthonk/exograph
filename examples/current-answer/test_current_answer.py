#!/usr/bin/env python3
"""Tests of the current-answer example, offline, on responses recorded from a real server.

    python3 examples/current-answer/test_current_answer.py

record.py --check compares the recording with a binary.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import unicodedata
import unittest
import unittest.mock

import baseline
import current_answer as ca
from cases import LISTS, RESPONSES, load_cases, receipts, wrong
from fixture_root import FIXTURE, WHITE, id_of
from tool_client import Recorder, Replay, Session

DOCUMENT = load_cases()
CASES = {case["id"]: case for case in DOCUMENT["cases"]}
# Reviews of a line, which no list shows, and a decision that must not turn up at all.
NOT_LISTED = {"latency-endorsed", "battery-self-endorsed", "printer-endorsed", "hum-endorsed", "both-seen",
              "both-confirmed", "bottles-upstairs"}


def ask(case, client=None, **more):
    return ca.current_answer(client or Replay(RESPONSES), case["query"], case["on"],
                             case.get("project"), case.get("vault"), **{"settle": 0, **more})


class Changed:
    """The recorded responses, each passed through `change(tool, args, body)`. With
    `lenient`, a call that was not recorded finds nothing."""

    def __init__(self, change, lenient=False):
        self.replay, self.change, self.lenient = Replay(RESPONSES), change, lenient

    def call(self, tool, args):
        try:
            ok, body = self.replay.call(tool, args)
        except LookupError:
            if not self.lenient:
                raise
            return False, {"error": {"code": "not_found", "message": "not recorded"}}
        self.change(tool, args, body)
        return ok, body


class Answers(unittest.TestCase):
    def test_every_case(self):
        for name, case in CASES.items():
            with self.subTest(name):
                self.assertEqual(wrong(ask(case), case, DOCUMENT), [])

    def test_the_first_hit_alone_does_not_do(self):
        scores = baseline.score(Replay(RESPONSES), DOCUMENT).values()
        self.assertEqual((sum(p for p, _ in scores), sum(d for _, d in scores), len(scores)),
                         (19, 34, 89))

    def test_receipts_match_the_files(self):
        def checksum(path):
            with open(path, "rb") as f:
                return "sha256:" + hashlib.sha256(f.read()).hexdigest()
        seen = set()
        for case in CASES.values():
            for receipt in receipts(ask(case)):
                with self.subTest(case["id"], line=receipt["id"]):
                    path = os.path.join(FIXTURE, "vaults", receipt["vault"], receipt["note"])
                    with open(path, encoding="utf-8") as f:
                        rows = f.read().split("\n")
                    # The server has rules for what is no line though it looks like one. The fixture needs none of them.
                    self.assertFalse([x for x in rows if x.lstrip(WHITE).startswith(("```", "~~~"))])
                    self.assertEqual((rows[0], [x for x in rows if x.rstrip(WHITE) in ("---", "...")]), ("---", ["---", "---"]))
                    self.assertFalse([x for x in rows[:rows.index("---", 1)] if x.lstrip(WHITE).startswith("- ")])
                    quote = rows[receipt["line"] - 1]
                    self.assertEqual(receipt["quote"], quote)
                    self.assertEqual(receipt["checksum"], checksum(path))
                    self.assertEqual(receipt["id"], "%s:%s#^%s" % (receipt["vault"], receipt["note"], id_of(quote)))
                    self.assertEqual([(x["line"], x["quote"]) for x in [receipt] + receipt["copies"]],
                                     [(n, row) for n, row in enumerate(rows, 1)
                                      if row.lstrip(WHITE).startswith("- ") and id_of(row) == id_of(quote)])
                    stamp = re.search(r"^\s*- \[(\w+)\].* #(\w+)(?: \(by:(\w+) .*)?$", quote)
                    self.assertEqual((receipt["category"], receipt["provenance"]), stamp.group(1, 2))
                    who = stamp.group(3) or "alice"   # unstamped lines are the note author's
                    by = ("agent:scout", "ai") if who == "scout" else ("person:" + who, "human")
                    self.assertEqual((receipt["by"]["actor"], receipt["by"]["kind"]), by)
                    for source in receipt["sources"]:
                        if source["file"]:
                            path = os.path.join(FIXTURE, "vaults", source["file"]["vault"], source["file"]["note"])
                            with open(path, encoding="utf-8") as f:
                                text = f.read()
                            self.assertEqual(source["file"]["checksum"], checksum(path))
                            self.assertIn("\ntitle: %s\n" % source["target"], text)
                            self.assertIn("\n%s " % source["at"], text)
                    self.assertEqual(receipt["has_source"], any(
                        x["file"] and x["file"]["note"].startswith("sources/") for x in receipt["sources"])
                        or any(x["drift"] in ("none", "changed") for x in receipt["anchors"]))
                    seen.add(receipt["id"])
        self.assertEqual(seen, {x for name, x in DOCUMENT["lines"].items() if name not in NOT_LISTED})

    def test_each_copy_of_a_line_has_its_citation(self):
        case = CASES["line-written-twice"]
        cited = set()

        def less(tool, args, body):
            """The second copy of a line loses the link to its source."""
            for edge in body.get("edges") or []:
                if edge["name"] == "src":
                    cited.add((edge["from"]["note"], edge["from"]["line_id"], edge["from"]["lines"][0]))
            last = {x[:2]: x[2] for x in sorted(cited)}
            if tool == "links":
                body["edges"] = [e for e in body["edges"] if e["name"] != "src" or [last[e["from"]["note"], e["from"]["line_id"]]] * 2
                                 != e["from"]["lines"]]
        self.assertEqual(ask(case, Changed(lambda *_: None))["state"], "current")
        self.assertRaises(ca.Moved, ask, case, Changed(less), waits=())
        self.assertGreater(len(cited), len({x[:2] for x in cited}))

    def test_only_a_human_can_endorse(self):
        endorsed = ask(CASES["endorsed-inference"])["current"][0]
        self.assertEqual(endorsed["provenance"], "inferred")
        self.assertEqual(endorsed["endorsed_by"], [
            {"id": DOCUMENT["lines"]["latency-endorsed"], "actor": "person:alice"}])
        by_agent = ask(CASES["endorsed-by-an-agent"])["unconfirmed"][0]
        self.assertEqual(by_agent["endorsed_by"], [])

    def test_a_receipt_ends_on_the_day_the_line_stopped(self):
        for name, to in (("replaced-inside-its-range", "2026-11-20"), ("ended", "2026-11-15"),
                         ("changed-wording", "2026-12-01")):
            receipt = ask(CASES[name])["previous"][0]
            self.assertEqual((receipt["to"], receipt["ended"]["on"]), (to, to))
        self.assertEqual(ask(CASES["future-replacement"])["current"][0]["to"], "2027-01-01")

    def test_a_change_to_be_withdrawn_before_its_first_day_ends_nothing(self):
        for name in ("planned-change-with-a-withdrawal-planned-before-it", "planned-change-after-its-withdrawal"):
            self.assertIsNone(ask(CASES[name])["current"][0]["to"])
        before = ask(CASES["planned-change-with-a-withdrawal-planned-before-it"])
        plan = next(x for x in before["upcoming"] if x["id"] == DOCUMENT["lines"]["bridge-plan"])
        self.assertEqual((plan["to"], plan["ended"]), (None, {"how": "to be withdrawn", "on": "2026-12-15"}))
        self.assertIn("from 2027-01-01; to be withdrawn 2026-12-15", "\n".join(ca.show(before)))

    def test_a_withdrawal_that_was_itself_withdrawn_gives_no_date(self):
        ended = {x["id"]: x.get("ended") for x in ask(CASES["plan-withdrawn-twice-once-in-vain"])["upcoming"]}
        for name, want in (("hose-red", "2026-12-20"), ("hose-off-early", "2026-12-12"), ("hose-wait", None)):
            self.assertEqual(ended[DOCUMENT["lines"][name]], want and {"how": "to be withdrawn", "on": want})

    def test_no_receipt_ends_before_it_starts(self):
        for case in CASES.values():
            for receipt in receipts(ask(case)):
                if receipt["from"] and receipt["to"]:
                    self.assertLessEqual(receipt["from"], receipt["to"], case["id"])

    def test_an_inference_is_not_reported_as_having_ended_a_line(self):
        lines = DOCUMENT["lines"]

        def dates(case, on, name):
            """The confirmed end of a line, and how it stopped if it did."""
            answer = ask({**CASES[case], "on": on})
            receipt = next(x for x in receipts(answer) if x["id"] == lines[name])
            return receipt["to"], tuple(receipt.get("ended", {}).values())
        plan, parcels = "inferred-withdrawal-of-an-old-plan", "inference-cannot-withdraw-a-replacement"
        for case, on, name, want in (
                (plan, "2027-04-02", "shuttle-hourly", ("2027-02-01", ("replaced", "2027-02-01"))),
                (plan, "2027-04-02", "shuttle-half", ("2027-03-01", ("replaced", "2027-03-01"))),
                (plan, "2027-02-10", "shuttle-half", ("2027-03-01", ("unconfirmed replacement", "2026-12-04"))),
                (parcels, "2026-11-25", "parcels-desk", (None, ())),
                (parcels, "2026-12-10", "parcels-desk", (None, ("unconfirmed replacement", "2026-12-06")))):
            with self.subTest(name, on=on):
                self.assertEqual(dates(case, on, name), want)

    def test_a_line_that_goes_on_after_a_withdrawn_change_shows_no_end(self):
        answer = ask(CASES["withdrawn-change-on-its-day"])
        self.assertEqual([x["to"] for x in answer["current"]], [None, None])

    def test_a_line_written_twice_is_cited_in_both_places(self):
        for name in ("line-written-twice", "line-written-twice-other-words"):
            answer = ask(CASES[name])
            for receipt in answer["current"] + answer["previous"]:
                self.assertEqual(len(receipt["copies"]), 1)
                self.assertEqual(receipt["copies"][0]["quote"].strip(), receipt["quote"].strip())
                self.assertTrue(receipt["has_source"])
            self.assertEqual(answer["previous"][0]["replaced_by"], [answer["current"][0]["id"]])
            self.assertIn("line 22, and the same again on line 23", "\n".join(ca.show(answer)))

    def test_raw_history_search_still_leads_with_the_old_wording(self):
        ok, body = Replay(RESPONSES).call("search", {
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
        self.assertIn("source: [[Weekly 2026-12-01]] at m5, file org:sources/weekly-2026-12-01.md (m5 in it not checked)", self.text("changed-wording"))
        self.assertIn("file org:sources/weekly-2026-12-01.md", self.text("changed-wording"))
        self.assertRegex(self.text("no-source"), r"(?m)^ +NO SOURCE$")
        self.assertIn("NO SOURCE; the writer noted: retention call 2026-11-21", self.text("owner-fiat"))
        self.assertIn("SOURCE NOT FOUND: [[Badge handbook]] at p.4", self.text("missing-source"))

    def test_how_a_previous_line_ended(self):
        self.assertIn("; replaced 2026-12-01", self.text("changed-wording"))
        self.assertIn("; withdrawn 2026-12-04", self.text("withdrawn-change"))
        self.assertIn("; ended 2026-11-15", self.text("ended"))
        self.assertIn("from 2026-12-01 to 2026-12-01; replaced 2026-12-01", self.text("corrected-the-same-day"))

    def test_terminal_escapes_are_shown_not_sent(self):
        self.assertEqual(ca.printable("a\x1b[2Jb\u202ec\u00e9"), "a\\u001b[2Jb\\u202ec\u00e9")
        marks = [c for c in map(chr, range(0x20, sys.maxunicode)) if unicodedata.bidirectional(c) in (
            "LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI", "B")] + ["\u061c", "\u200e", "\u200f", "\u2028"]
        self.assertEqual([c for c in marks if ca.printable(c) == c], [])


class Trust(unittest.TestCase):
    """When the calls do not fit together there is no confident answer."""

    case = CASES["changed-wording"]

    def assert_incomplete(self, answer, reason="incomplete"):
        self.assertEqual((answer["state"], answer["reason"]), ("unknown", reason))
        for name in LISTS:
            self.assertEqual(answer[name], [])

    def assert_refused(self, name, change):
        with self.assertRaises(ca.Moved):
            ask(CASES[name], Changed(change), waits=())

    def test_an_answer_cut_short_is_not_current(self):
        def cut(tool, args, body):
            if tool == "search" and "as_of" not in args:
                body["partial"] = [{"vault": "org", "note": "policies/on-call.md"}]
        answer = ask(self.case, Changed(cut))
        self.assert_incomplete(answer)

    def test_more_lines_than_the_limit_is_not_current(self):
        limit, ca.MAX_LINES = ca.MAX_LINES, 1
        try:
            answer = ask(self.case)
        finally:
            ca.MAX_LINES = limit
        self.assert_incomplete(answer)

    def test_a_replaced_line_whose_replacement_was_not_read_is_not_shown_as_holding(self):
        limit, ca.MAX_LINES = ca.MAX_LINES, 1
        try:
            answer = ask(CASES["replaced-inside-its-range"])
        finally:
            ca.MAX_LINES = limit
        self.assert_incomplete(answer)
        self.assertTrue(answer["leads"])

    def test_a_read_cut_short_while_writing_the_receipt(self):
        reader = DOCUMENT["lines"]["latency-endorsed"].split("^")[1]

        def change(tool, args, body):
            if tool == "links" and args["line_id"] == reader:
                body["partial"] = True
        self.assert_incomplete(ask(CASES["endorsed-inference"], Changed(change)))

    def test_every_page_is_read(self):
        class Paged:
            """One hit per page."""
            replay = Replay(RESPONSES)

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

    def assert_whole_note_refused(self, change):
        """Refused when `change` is made to the lines that a whole note is read to hold."""
        def whole(tool, args, body):
            if tool == "read" and "max_lines" in args and "verbosity" in args and args["note"].endswith("quay.md"):
                change(body)
        self.assert_refused("line-written-twice", whole)

    def test_a_whole_note_that_disagrees_with_the_lines_read_is_refused(self):
        def daily(body):
            return [x for x in body["lines"] if x["loc"]["lines"][0] in (22, 23)]

        def without_a_place(body):   # the search saw the line there
            body["lines"].remove(daily(body)[1])

        def another_place(body):
            body["lines"].append({**daily(body)[0], "loc": {**daily(body)[0]["loc"], "lines": [24, 24]}})

        def a_place_without_it(body):   # which nothing else named
            body["lines"].append({**daily(body)[0], "loc": {**daily(body)[0]["loc"], "lines": [9, 9]}})

        def no_replacement(body):
            for line in daily(body):
                line.pop("superseded_by")

        def one_replacement(body):   # another note was written between two pages
            daily(body)[1].pop("superseded_by")

        def moved(body):
            body["loc"]["checksum"] = "sha256:" + "0" * 64

        def one_line_moved(body):
            daily(body)[1]["loc"]["checksum"] = "sha256:" + "0" * 64

        def no_marker(body):   # at the last line, which only this read shows
            before, _, after = body["text"].rpartition("- [supersedes]")
            body["text"] = before + "[supersedes]" + after

        def another_indent(body):   # the id is the same
            before, _, after = body["text"].rpartition("- [supersedes]")
            body["text"] = before + "  - [supersedes]" + after

        def another_author(body):   # the root's configuration changed
            daily(body)[1]["author"] = {**daily(body)[1]["author"], "kind": "ai"}

        for change in (without_a_place, another_place, a_place_without_it, no_replacement,
                       one_replacement, moved, one_line_moved, no_marker, another_indent, another_author):
            with self.subTest(change.__name__):
                self.assert_whole_note_refused(change)

        def one_line(tool, args, body):   # the id is the same, and only the whole note is right
            if tool == "read" and "max_lines" not in args and body["text"].startswith("- [rule] The island"):
                body["text"] = " " + body["text"]
        self.assert_refused("line-written-twice", one_line)

    def test_code_that_changed_between_two_places_is_refused(self):
        def change(drift):
            def anchored(tool, args, body):   # a repository moves apart from the note
                for hit in body["hits"] if tool == "search" else []:
                    if "line" in hit:
                        hit["line"]["anchors"] = [{"anchor": "code://a", "drift": "none"}]
                for line in body.get("lines", []) if tool == "read" else []:
                    last = "max_lines" in args and line["loc"]["lines"][0] == 23
                    line["anchors"] = [{"anchor": "code://a", "drift": drift if last else "none"}]
            return anchored
        self.assert_refused("line-written-twice", change("gone"))
        self.assertEqual(ask(CASES["line-written-twice"], Changed(change("none")))["state"], "current")

    def test_an_endorsement_withdrawn_while_its_note_is_read_again_is_refused(self):
        withdrawal = DOCUMENT["lines"]["mail-1y"]
        endorsement = DOCUMENT["lines"]["latency-endorsed"].split("^")[1]

        def change(tool, args, body):
            if tool == "read" and "max_lines" in args:
                for line in body["lines"]:
                    if line["loc"]["line_id"] == endorsement:
                        line["superseded_by"] = [{"vault": "org", "note": "policies/retention.md", "lines": [1, 1],
                                                  "checksum": "sha256:1", "line_id": withdrawal.split("^")[1]}]
        self.assert_refused("endorsed-inference", change)

        def gone(tool, args, body):
            if tool == "read" and "max_lines" in args:
                body["lines"] = [x for x in body["lines"] if x["loc"]["line_id"] != endorsement]
        self.assert_refused("endorsed-inference", gone)

    def test_a_note_that_is_missing_once_is_asked_again(self):
        class Missing:
            """The first call that `match` holds for finds no note."""
            def __init__(self, match):
                self.replay, self.match, self.missed = Replay(RESPONSES), match, False

            def call(self, tool, args):
                if not self.missed and self.match(tool, args):
                    self.missed = True
                    return False, {"error": {"code": "not_found", "message": ""}}
                return self.replay.call(tool, args)
        for name in ("same-name-chosen", "changed-wording"):
            client = Missing(lambda tool, args: tool == "read" and "max_lines" in args)
            self.assertEqual(ask(CASES[name], client, waits=(0,)), ask(CASES[name]))
            self.assertTrue(client.missed)

    def test_a_note_that_is_not_utf8_is_not_trusted(self):
        def change(tool, args, body):   # the server shows such bytes as U+FFFD
            if tool == "read" and "max_lines" in args:
                body["text"] = body["text"].replace("title:", "title\ufffd", 1)
        self.assert_incomplete(ask(self.case, Changed(change)), "damaged_text")

    def test_another_note_seen_to_have_changed_is_refused(self):
        def change(tool, args, body):   # a change to it replaces a line that is no part of the answer
            if tool == "read" and "max_lines" in args and args["note"].endswith("hosting.md"):
                other = next(x for x in body["lines"] if x["loc"]["line_id"] == outage)
                other["superseded_by"] = [{"vault": "org", "note": "reviews/contracts.md", "lines": [13, 13],
                                           "checksum": "sha256:" + "0" * 64, "line_id": "0" * 12}]
        outage = DOCUMENT["lines"]["outage-dns"].split("^")[1]
        self.assert_refused("explicit-contradiction", change)

        def title(tool, args, body):   # told by a read that gives no more than the text
            if tool == "read" and args.get("max_lines") == 100:
                body["superseded"] = [{"line": 12, "by": [{"vault": "org", "note": "policies/north-desk.md", "lines": [13, 13],
                                                           "checksum": "sha256:" + "0" * 64, "line_id": "0" * 12}]}]
        self.assert_refused("same-line-in-two-notes", title)

    def test_a_place_only_a_replacement_names_is_checked(self):
        for place in (999, 12):   # past the end, and another line
            def change(tool, args, body):
                if tool == "search":
                    for hit in body["hits"]:
                        for loc in hit.get("superseded_by", []):
                            loc["lines"] = [place, place]
            self.assert_refused("line-written-twice", change)

    def test_a_long_note_is_read_in_pages(self):
        class Paged:
            """Whole notes come `size` lines at a time; more lines than that are cut short."""
            replay, asked = Replay(RESPONSES), []

            def __init__(self, size):
                self.size = size

            def call(self, tool, args):
                if "max_lines" not in args or "verbosity" not in args:
                    return self.replay.call(tool, args)
                self.asked.append(args["max_lines"])
                rest = {k: v for k, v in args.items() if k != "lines"}
                ok, body = self.replay.call(tool, {**rest, "max_lines": ca.NOTE_LINES})
                if args["max_lines"] > self.size:
                    return ok, {**body, "text": "", "lines": [], "cut": True}
                rows = body["text"].splitlines(keepends=True)
                first = args.get("lines", [1])[0]
                last = first + args["max_lines"] - 1
                if last < len(rows):
                    body.update(truncated=True, next=[last + 1, len(rows)])
                body.update(text="".join(rows[first - 1:last]), lines=[
                    x for x in body["lines"] if first <= x["loc"]["lines"][0] <= last])
                body["loc"] = {**body["loc"], "lines": [first, min(last, len(rows))]}
                if "superseded" in body:   # of the lines in the span (contract 3)
                    body["superseded"] = [x for x in body["superseded"] if first <= x["line"] <= last]
                return ok, body
        case = CASES["line-written-twice"]
        self.assertEqual(ask(case, Paged(12)), ask(case))
        self.assertEqual(ask(case, Paged(400)), ask(case))
        self.assert_incomplete(ask(case, Paged(0)))
        self.assert_incomplete(ask(case, Paged(1)))   # more pages than the limit

    def test_a_quote_that_is_not_the_line_is_refused(self):
        def change(tool, args, body):
            if tool == "read":
                body["text"] = body["text"].replace("Thursday", "Friday")
        with self.assertRaises(ca.Moved):
            ask(self.case, Changed(change), waits=())

    def test_a_read_that_is_not_the_whole_line_is_refused(self):
        def truncated(tool, args, body):
            if tool == "read":
                body["truncated"] = True

        def without_its_marker(tool, args, body):
            if tool == "read":
                body["text"] = body["text"].removeprefix("- ")
        self.assert_refused("changed-wording", truncated)
        self.assert_refused("changed-wording", without_its_marker)

    def test_replacement_metadata_that_disagrees_is_refused(self):
        def change(tool, args, body):
            if tool == "read":
                for line in body.get("lines", []):
                    line.pop("superseded_by", None)
        self.assert_refused("replaced-inside-its-range", change)

    def test_a_replacement_seen_only_by_the_search_is_refused(self):
        def change(tool, args, body):   # the other note was edited after the search
            if tool == "read":
                for line in body.get("lines", []):
                    line.pop("superseded_by", None)
            elif tool == "links":
                body["edges"] = [e for e in body["edges"] if e["name"] != "supersedes"]
        self.assert_refused("replaced-inside-its-range", change)

    def test_a_source_the_links_do_not_confirm_is_marked(self):
        def change(tool, args, body):
            if tool == "links":
                body["edges"] = [e for e in body["edges"] if e["to"]["note"] != "sources/house-vote-2026-12-03.md"]
        answer = ask(CASES["two-sources"], Changed(change))
        self.assertEqual([bool(x["file"]) for x in answer["current"][0]["sources"]], [True, False])
        self.assertIn("SOURCE FILE NOT IDENTIFIED: [[House vote 2026-12-03]] at m2", "\n".join(ca.show(answer)))

    def test_one_missing_edge_of_two_equal_lines(self):
        def change(tool, args, body):
            if tool == "links":
                body["edges"] = [e for e in body["edges"] if e["to"]["note"] != "policies/south-desk.md"
                                 or args["note"] == "policies/south-desk.md"]
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(change, lenient=True)))

    def test_a_note_that_changed_before_its_name_was_checked_is_refused(self):
        def change(tool, args, body):
            if tool == "read" and args["note"] == "House vote 2026-12-03":
                body["loc"]["checksum"] = "sha256:" + "0" * 64
        self.assert_refused("two-sources", change)

    def test_a_candidate_that_changed_before_its_name_was_checked_is_refused(self):
        loc = {"vault": "org", "note": "a.md", "checksum": "old"}

        class Ambiguous:
            def call(self, tool, args):
                return False, {"error": {"code": "ambiguous", "message": "", "candidates": [
                    {**loc, "note": "b.md"}, {**loc, "checksum": now}]}}
        now = "old"
        self.assertEqual(ca.Reader(Ambiguous()).knows("org", "a", [loc]), {"org:a.md", "org:b.md"})
        now = "new"
        with self.assertRaises(ca.Moved):
            ca.Reader(Ambiguous()).knows("org", "a", [loc])

    def test_a_citation_names_a_file_only_if_no_other_has_the_name(self):
        class Two:
            def call(self, tool, args):
                if args["note"][0] in "./":   # no path or title
                    return False, {"error": {"code": "not_found", "message": ""}}
                note = next((x for x in (args["note"], args["note"] + ".md") if x in titles), first)
                return True, {"loc": {**at(note), "lines": [1, 1]}, "truncated": False, "text": "# %s\n" % titles[note]}

        def at(note):
            return {"vault": "org", "note": note, "checksum": "x"}
        for titles, first, cited in (
                ({"Radio.md": "Dispatch", "sources/calls.md": "Radio"}, "Radio.md", {"Radio": None, "Radio.md": "Radio.md"}),
                ({"sources/a.md": "Original", "sources/b.md": "./sources/a.md"}, "sources/a.md",
                 {"./sources/a.md": None, "sources/b": "sources/b.md", "a": "sources/a.md", "Original": "sources/a.md",
                  "Original#x": "sources/a.md", "original": None}),
                # the server still knows the other by the name
                ({"sources/a.md": "New", "sources/b.md": "Old"}, "sources/a.md", {"Old": None}),
                # a title that cannot be read could be any
                ({"sources/a.md": "New\u00a0", "sources/b.md": "Old"}, "sources/b.md", {"Old": None})):
            for name, want in cited.items():
                found = ca.Reader(Two()).named(name, [at(note) for note in titles])
                self.assertEqual(found and found["note"], want, name)

    def test_a_citation_of_a_line_that_its_file_does_not_hold_names_no_file(self):
        """The links leave it out, and what they lead to is the file of another citation."""
        line = {**self.any_line(), "sources": [{"target": x, "resolved": True} for x in ("Radio", "sources/Radio.md")]}
        quote = "- [fact] x src:[[Radio#^0123456789ab]] src:[[sources/Radio.md]]"
        edge = {"name": "src", "from": line["loc"], "to": {"vault": "org", "note": "sources/Radio.md", "checksum": "x"}}

        class One:
            def call(self, tool, args):
                return True, {"loc": {**edge["to"], "lines": [1, 1]}, "truncated": False, "text": "# Dispatch\n"}
        answer = ca.Answer.__new__(ca.Answer)
        answer.reader = ca.Reader(One())
        self.assertEqual([x["file"] and x["file"]["note"] for x in answer.sources(ca.Line(line, quote, [edge]))],
                         [None, None])

    def test_a_name_with_a_control_character_names_no_file(self):
        loc = {"vault": "org", "note": "sources/b.md", "checksum": "x"}
        self.assertIsNone(ca.Reader(None).named("b\x1c", [loc]))

    def test_every_vault_is_asked_for_a_project_that_one_vault_has_twice(self):
        """The server stops at the first vault that has two notes of the name."""
        class Three:
            def call(self, tool, args):
                if tool == "search":
                    return True, {"hits": [], "more": False, "vaults": ["org", "team"]}
                two = [at("org", "a/Launch.md"), at("org", "b/Launch.md")]
                if args["note"] == "Launch" and args.get("vault") != "team":
                    return False, {"error": {"code": "ambiguous", "message": "", "candidates": two}, **more}
                loc = at("team", "c/Launch.md") if args["note"] == "Launch" else at(args["vault"], args["note"], live)
                return True, {"loc": {**loc, "lines": [1, 1]}, "truncated": False, "text": "# Launch\n"}

        def at(vault, note, checksum="x"):
            return {"vault": vault, "note": note, "checksum": checksum}
        more, live = {}, "x"
        answer = ca.current_answer(Three(), "launch", "2026-12-10", "Launch", waits=(), settle=0)
        self.assertEqual([x["note"] for x in answer["projects"]], ["a/Launch.md", "b/Launch.md", "c/Launch.md"])
        more = {"cut": True}
        self.assert_incomplete(ca.current_answer(Three(), "launch", "2026-12-10", "Launch", waits=(), settle=0))
        more, live = {}, "y"   # the candidates are given as they were indexed
        with self.assertRaises(ca.Moved):
            ca.current_answer(Three(), "launch", "2026-12-10", "Launch", waits=(), settle=0)

    def test_the_places_of_an_ambiguous_answer_are_compared_with_what_is_read(self):
        """They have the checksums of the index, and a read by path or title those of the files."""
        class Two:
            def call(self, tool, args):
                if tool == "search":
                    return True, {"hits": [], "more": False, "vaults": ["org", "team"]}
                if "vault" not in args:
                    return False, {"error": {"code": "ambiguous", "message": "", "candidates": [at("org", "x"), at("team", "x")]}}
                if short and args["note"] == "Launch":
                    return False, {"error": {"code": "ambiguous", "message": "", "candidates": [at(args["vault"], "x")]}, "cut": True}
                return True, {"loc": {**at(args["vault"], live), "lines": [1, 1]}, "truncated": False, "text": "# Launch\n"}

        def at(vault, checksum):
            return {"vault": vault, "note": "Launch.md", "checksum": checksum}
        live, short = "x", False
        answer = ca.current_answer(Two(), "launch", "2026-12-10", "Launch", waits=(), settle=0)
        self.assertEqual(len(answer["projects"]), 2)
        short = True
        self.assert_incomplete(ca.current_answer(Two(), "launch", "2026-12-10", "Launch", waits=(), settle=0))
        live, short = "y", False
        with self.assertRaises(ca.Moved):
            ca.current_answer(Two(), "launch", "2026-12-10", "Launch", waits=(), settle=0)

    def test_only_a_file_in_sources_counts_as_a_source(self):
        case = CASES["two-sources"]
        for note, want in (("sources/a.md", True), ("policies/a.md", False)):
            named = ca.Reader.named
            ca.Reader.named = lambda *_: {"vault": "org", "note": note, "checksum": "x"}
            try:
                receipt = ask(case)["current"][0]
            finally:
                ca.Reader.named = named
            self.assertEqual((receipt["has_source"], receipt["sources"][0]["file"]["note"]), (want, note))

    def test_the_title_of_another_note_than_asked_for_is_not_taken(self):
        class Trims:
            def call(self, tool, args):
                note = {"Radio": "b.md"}.get(args["note"], args["note"].strip())
                return True, {"loc": {"vault": "org", "note": note, "checksum": note, "lines": [1, 1]}, "truncated": False,
                              "text": "# %s\n" % {"a.md": "Dispatch", "b.md": "Radio"}[note]}
        locs = [{"vault": "org", "note": note, "checksum": note} for note in (" a.md", "b.md")]
        self.assertIsNone(ca.Reader(Trims()).named("Radio", locs))

    def test_more_notes_of_a_name_than_the_limit_are_not_read(self):
        class Many:
            def call(self, tool, args):
                return False, {"error": {"code": "ambiguous", "message": "", "candidates": [
                    {"vault": "org", "note": "%d/Launch.md" % n, "checksum": "x"} for n in range(ca.MAX_SAME + 1)]}}
        answer = ca.current_answer(Many(), "launch", "2026-12-10", "Launch", "org", waits=(), settle=0)
        self.assert_incomplete(answer)
        self.assertEqual(len(answer["leads"]), ca.MAX_SAME + 1)

    def test_only_a_time_one_can_wait_is_taken(self):
        self.assertEqual([ca.seconds("0"), ca.seconds("2.5")], [0, 2.5])
        for text in ("inf", "nan", "-1", "x"):
            with self.assertRaises(ValueError):
                ca.seconds(text)

    def test_a_line_that_cites_only_a_line_its_file_does_not_hold_is_given(self):
        """The citation is resolved, and the links do not have it."""
        line = {**self.any_line(), "sources": [{"target": "Radio", "resolved": True}]}
        for quote, fits in (("- [fact] x src:[[Radio#^0123456789ab]]", True), ("- [fact] x src:[[Radio#^dock#^0123456789ab]]", True),
                            ("- [fact] x src:[[Radio]]", False), ("- [fact] nosrc:[[A#^0123456789ab]] src:[[Radio]]", False),
                            ("- [fact] x src:[[Radio|#^0123456789ab]]", False),
                            ("- [fact] x src:[[draft#^unfinished src:[[Radio]]", False), ("- [fact] x src:[[A#^0123456789ab|b]]", True),
                            ("- [fact] x src:[[draft#^0123456789ab|unfinished src:[[Radio]] @m1", False),
                            ("- [fact] x src:[[A#^0123456789ab|b] src:[[Radio]]", False),
                            ("- [fact] x src:[[#^0123456789ab]] src:[[Radio]]", False),
                            ("- [fact] x src:[[ #^0123456789ab |y]] src:[[Radio]]", False),
                            ("- [fact] x src:[[A#^0123456789ab|code://a.b/c/d@abcdef0]] src:[[Radio]]", False),
                            ("- [fact] x src:[[A#^0123456789ab|code://a//b@abcdef0]] src:[[Radio]]", True),
                            ("- [fact] x src:[[\x1c#^0123456789ab]] src:[[Radio]]", True)):
            made = ca.Line({**line, "pointers": [], "superseded_by": []}, quote, [])
            self.assertEqual((made.edges_agree, made.cites_line), (fits, fits))

    def test_the_command_waits_for_the_index_unless_told_not_to(self):
        slept, real = [], (ca.Session, ca.time.sleep, sys.argv, sys.stdout)

        class Session(Replay):
            def __init__(self, *_):
                super().__init__(RESPONSES)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass
        ca.Session, ca.time.sleep = Session, slept.append
        try:
            for more in ([], ["--settle", "0"]):
                sys.argv = ["current_answer.py", self.case["query"], "--on", self.case["on"], "--root", "x", "--binary", "x", *more]
                sys.stdout = io.StringIO()
                ca.main()
                self.assertIn("CURRENT", sys.stdout.getvalue())
        finally:
            ca.Session, ca.time.sleep, sys.argv, sys.stdout = real
        self.assertEqual(slept, [7, 0])

    def test_a_server_that_ended_is_named_as_that(self):
        for early in (True, False):   # before it is asked, or when it is
            with self.subTest(early=early):
                session = Session.__new__(Session)
                session.proc, session.last_id = subprocess.Popen(
                    [sys.executable, "-c", "import sys; %s; sys.exit(3)" % ("0" if early else "sys.stdin.readline()")],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE), 0
                if early:
                    session.proc.wait()
                with session, self.assertRaisesRegex(RuntimeError, r"exograph serve ended \(exit code 3\)"):
                    session.call("read", {"note": "x"})

    def test_a_session_that_does_not_begin_leaves_nothing_open(self):
        made, real = [], subprocess.Popen

        def popen(command, **pipes):
            made.append(real([sys.executable, "-c", command[0]], **pipes))
            return made[-1]
        refusal = json.dumps({"id": 1, "error": "no"})
        for program, why in (("raise SystemExit(3)", "ended"), ("import sys; sys.stdin.readline(); print(%r, flush=True); sys.stdin.readline()" % refusal, "initialize: no")):
            with self.subTest(why), unittest.mock.patch("subprocess.Popen", popen), self.assertRaisesRegex(RuntimeError, why):
                Session(program, "root", [])
            self.assertTrue(made[-1].stdin.closed and made[-1].stdout.closed)
            self.assertIsNotNone(made[-1].returncode)

    def test_a_line_listed_twice_is_a_wrong_answer(self):
        document, case = load_cases(), CASES["line-written-twice"]
        answer = ask(case)
        self.assertEqual(wrong(answer, case, document), [])
        for name in ("current", "previous"):   # in its own list, and in another
            again = {**answer, name: answer[name] + answer["current"][:1]}
            self.assertTrue([x for x in wrong(again, case, document) if x.endswith("is listed more than once")])
        case = CASES["same-name-projects"]
        answer = ask(case)
        self.assertEqual(wrong(answer, case, document), [])
        for part in answer["projects"]:
            again = {**answer, "projects": answer["projects"] + [part]}
            self.assertEqual(wrong(again, case, document), ["the project %(vault)s:%(note)s is listed more than once" % part])

    def test_recorded_responses_take_no_identity(self):
        real = sys.argv, sys.stderr
        try:
            for more in (["--as", ""], ["--as", "person:nobody"], ["--for", "org"], ["--root", ""]):
                sys.argv, sys.stderr = ["current_answer.py", self.case["query"], "--replay", *more], io.StringIO()
                with self.subTest(more), self.assertRaises(SystemExit):
                    ca.main()
                self.assertIn("--replay asks the recorded responses", sys.stderr.getvalue())
        finally:
            sys.argv, sys.stderr = real

    def test_the_command_says_why_there_is_no_server(self):
        """And it gives the server every identity it was given, also an empty one, which the server refuses."""
        given, real = [], (ca.Session, sys.argv)

        def session(binary, root, who):
            given.append(who)
            raise error
        ca.Session = session
        try:
            for error in (RuntimeError("exograph serve ended (exit code 1)"), FileNotFoundError(2, "No such file", "x"), OSError("\x1b[2J")):
                for who in ([], ["--as", ""], ["--as", "person:a", "--for", "", "--for", "org"]):
                    sys.argv = ["current_answer.py", self.case["query"], "--root", "x", "--binary", "x", *who]
                    with self.subTest(error=error, who=who), self.assertRaises(SystemExit) as caught:
                        ca.main()
                    self.assertEqual((given.pop(), caught.exception.code), (who, "current_answer: %s" % str(error).replace("\x1b", "\\u001b")))
        finally:
            ca.Session, sys.argv = real

    def any_line(self):
        found = Replay(RESPONSES).call("search", {
            "query": self.case["query"], "scope": ["notes"], "limit": ca.PAGE, "verbosity": "detailed"})[1]["hits"]
        return next(x for x in found if "line" in x)["line"]

    def test_a_note_cut_short_is_cut_short_for_each_reader(self):
        class Cut:
            def call(self, tool, args):
                return True, {"loc": {**loc, "lines": [1, 1]}, "cut": True, "truncated": True, "text": "", "next": [1, 1]}
        loc = {"vault": "org", "note": "a.md", "checksum": "x"}
        first = ca.Reader(Cut())
        second = ca.Reader(Cut(), first)
        for reader in (first, second):
            self.assertIsNone(reader.whole(loc))
            self.assertTrue(reader.full)

    def test_an_empty_source_is_still_named_by_its_path(self):
        class Empty:
            def call(self, tool, args):
                if "lines" in args:   # it has none
                    return False, {"error": {"code": "invalid_argument", "message": "lines"}}
                return True, {"loc": loc, "truncated": False, "text": ""}
        loc = {"vault": "org", "note": "sources/minutes.md", "checksum": "x"}
        self.assertEqual(ca.Reader(Empty()).named("sources/minutes.md", [loc]), loc)

    def test_titles_that_cannot_be_read_do_not_split_an_answer(self):
        def change(tool, args, body):
            if tool == "read" and args.get("max_lines") == 100 and not args["note"].startswith("sources/"):
                body.update(text="---\ntitle: >\n  North\n---\n", superseded=[])
        answer = ask(CASES["same-name-projects"] if not CASES["same-name-projects"].get("project")
                     else CASES["same-line-in-two-notes"], Changed(change))
        self.assert_incomplete(answer)
        self.assertNotIn("projects", answer)

    def test_a_note_that_got_shorter_is_asked_for_again(self):
        class Shorter(Changed):   # so many reads of lines are refused
            def call(self, tool, args):
                if tool == "read" and args.get("lines", [1])[0] > 1 and self.left:
                    self.left -= 1
                    return False, {"error": {"code": "invalid_argument", "field": "lines", "message": "lines"}}
                return super().call(tool, args)
        client = Shorter(lambda *_: None)
        for client.left in (1, 2):
            self.assertEqual(ask(self.case, client, waits=(0, 0)), ask(self.case))
            self.assertEqual(client.left, 0)
        client.left = 3   # at the last try too: the tool's error, and not that the notes keep changing
        with self.assertRaises(ca.ToolError) as caught:
            ask(self.case, client, waits=(0, 0))
        self.assertEqual((caught.exception.code, client.left), ("invalid_argument", 0))

    def test_a_refused_read_is_asked_for_again(self):
        class Refused:   # as both builds answer for a line that a note does not have
            def call(self, tool, args):
                if "lines" not in args:
                    return False, {"error": {"code": "invalid_argument", "field": "max_lines", "message": "max_lines: must be at least 1"}}
                return False, {"error": {"code": "invalid_argument", "field": "lines",
                                         "message": 'lines: note "a.md" has 0 lines; line 1 is past its end'}}
        for name in (" a.md", "old.md", "\x1cold.md"):
            with self.subTest(name=name), self.assertRaises(ca.Moved) as caught:
                ca.Reader(Refused()).known("read", {"vault": "org", "note": name, "lines": [1, 1]})
            self.assertEqual(caught.exception.why.code, "invalid_argument")
        with self.assertRaises(ca.ToolError):   # no lines were named, so none can have gone
            ca.Reader(Refused()).known("read", {"vault": "org", "note": " a.md", "max_lines": 0})

        class Other:   # the note that the server reads instead has the lines
            def call(self, tool, args):
                return True, {"loc": {"vault": "org", "note": "a.md", "checksum": "sha256:2", "lines": [1, 1]}, "text": "\n", "truncated": False}
        for name, why in ((" a.md", "the server reads the name ' a.md' as the note 'a.md'"), ("old.md", None)):
            loc = {"vault": "org", "note": name, "checksum": "sha256:1", "lines": [1, 1], "line_id": "0" * 12}
            for read in ("line", "whole"):
                with self.subTest(name=name, read=read), self.assertRaises(ca.Moved) as caught:
                    getattr(ca.Reader(Other()), read)(loc)
                self.assertEqual(caught.exception.why and str(caught.exception.why), why)

    def test_a_path_that_no_note_has_any_more_is_gone(self):
        """As both builds answer for a path that no note has: `not_found`, or `ambiguous` if two notes
        have it as their title. For a name that they do not read as it is written, nothing need have
        changed: the question is asked again, and then ends with the tool's error."""
        for code in ("not_found", "ambiguous"):
            class Not:
                def call(self, tool, args):
                    return False, {"error": {"code": code, "message": "", "candidates": []}}
            for name in ("old.md", "\x1cold.md", "a b.md"):   # U+001C is no space to the server
                with self.subTest(code=code, name=name), self.assertRaises(ca.Moved) as caught:
                    ca.Reader(Not()).known("read", {"vault": "org", "note": name, "lines": [1, 1]})
                self.assertIsNone(caught.exception.why)
            for name in (" old.md", "\told.md", "\x85old.md", "\u3000old.md", "old.md\n", "old\\copy.md"):
                with self.subTest(code=code, name=name), self.assertRaises(ca.Moved) as caught:
                    ca.Reader(Not()).known("read", {"vault": "org", "note": name, "lines": [1, 1]})
                self.assertEqual(caught.exception.why.code, code)

    def test_a_title_in_letters_too_new_is_not_compared(self):
        def change(tool, args, body):
            if tool == "read" and args.get("max_lines") == 100:
                body["text"] = body["text"].replace("title: ", "title: \u0378")
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(change)))
        project = {**CASES["same-name-chosen"], "project": "Launch\u0378"}

        class Renamed:
            def call(self, tool, args):
                note = args.get("note")
                return Changed(change).call(tool, {**args, "note": "Launch"} if note == project["project"] else args)
        self.assert_incomplete(ask(project, Renamed()))

    def test_a_place_without_a_marker_is_refused(self):
        def change(tool, args, body):   # the note, its checksum and all that names it agree
            text = json.dumps(body)
            if tool == "read" and "max_lines" in args and args["note"] == place["note"]:
                rows = body["text"].split("\n")
                rows[at - 1] = rows[at - 1].replace("- [", "[", 1)
                body["text"] = "\n".join(rows)
                text = json.dumps(body)
            body.clear()
            body.update(json.loads(text.replace(place["checksum"], changed)))
        case = CASES["line-written-twice"]
        place = next(x for x in receipts(ask(case)) if x["copies"])
        at = place["copies"][0]["line"]
        with open(os.path.join(FIXTURE, "vaults", place["vault"], place["note"]), encoding="utf-8") as f:
            rows = f.read().split("\n")
        rows[at - 1] = rows[at - 1].replace("- [", "[", 1)
        changed = "sha256:" + hashlib.sha256("\n".join(rows).encode()).hexdigest()
        self.assert_refused("line-written-twice", change)

    def test_a_missing_edge_is_refused(self):
        def without(name):
            def change(tool, args, body):
                if tool == "links":
                    body["edges"] = [e for e in body["edges"] if e["name"] != name]
            return change
        self.assert_refused("two-replacements", without("supersedes"))
        self.assert_refused("contradiction-found-first", without("contradicts"))
        self.assert_refused("found-by-its-endorsement", without("endorses"))
        self.assert_refused("changed-wording", without("src"))

    def test_a_title_that_was_not_read_whole_is_not_trusted(self):
        def cut(tool, args, body):
            if tool == "read" and args.get("max_lines") == 100:
                body.update(text="---\n", truncated=True, superseded=[])

        def mistaken(tool, args, body):
            if tool == "read" and args.get("max_lines") == 100:
                body["text"] = body["text"].replace("title: North desk", "title: North")
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(cut)))
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(mistaken, lenient=True)))

    def test_the_server_says_which_words_a_title_holds(self):
        def without(tool, args, body):
            if tool == "search" and "path" in args:
                body["hits"] = [x for x in body["hits"] if "line_id" in x["loc"]]

        def cut(tool, args, body):
            if tool == "search" and "path" in args:
                body["cut"] = True
        case = CASES["words-in-the-title"]
        self.assertEqual(ask(case)["state"], "current")
        self.assert_incomplete(ask(case, Changed(without)))   # though the title itself holds it

        def renamed(tool, args, body):
            without(tool, args, body)
            if tool == "read" and args.get("max_lines") == 100:
                body["text"] = body["text"].replace("title: Office", "title: House")
        self.assertEqual(ask(case, Changed(renamed))["reason"], "leads_only")
        self.assert_incomplete(ask(case, Changed(cut)))

    def test_the_title_is_read_as_the_server_reads_it(self):
        def front(yaml):
            return "---\n%s\n---\n# Heading\n" % yaml
        for text, want in (
                (front("title: Ports"), "Ports"), (front("type: x\ntitle:  Ports  of call "), "Ports of call"),
                (front("title: ports.md\n  ferry\ntype: x"), "ports.md ferry"), (front("title: a\n\n\tb"), "a b"),
                (front('title: "Ports: two\n  ferries" # why'), "Ports: two ferries"), (front("title: 'Sam''s'"), "Sam's"),
                (front("title: Sam''s"), "Sam''s"), (front('title: "Sam\'\'s"'), "Sam''s"),
                (front("title: C#"), "C#"), (front("subtitle: x\n  title: y"), "Heading"),
                (front("title:"), None), (front("title:\n  ferry"), None), (front("title: >\n  ferry"), None),
                (front("title: ports # ferry"), None), (front("title: ports\n  # why"), None),
                (front("title: ~"), None), (front("title: null"), None), (front("title: [a, b]"), None),
                (front("title: a\ntitle: b"), None), (front("x:\n\ttitle: a"), "Heading"),
                ("\ufeff# a\n# b", "b"), ("---\x1c\ntitle: a\n---\n# b", None), ("\ufeff\ufeff---\ntitle: a\n---\n", "a"), (front('"title": a'), None), (front("title : a"), None),
                (front('title: "a\\x41"'), None), (front("title: 'a"), None), (front("title: 'Sam''s"), None), (front("title:\u00a0a"), None), (front("title: a\u00a0b"), None), (front("title: a\x01b"), None),
                (front("title: a\r\r"), None), (front("title: 'North\\\n  desk'"), None), (front("title: ' '"), None),
                ("\ufeff---\r\ntitle: a\r\n---\r\n", "a"), ("---\ntitle: a\n...\n", "a"),
                ("---\ntitle: a\n# b\n", "b"), ("text\n   ## Two  words\n# b", "Two  words"),
                ("#tag\n#\n# #\n    # code\n# Real", "Real"), ("```\n# in a fence\n```\n# Real", None),
                ("# Ports ##", "Ports"), ("# C#", "C#"), ("# Ports\t##", "Ports\t##"), ("# ##\n# b", "b"), ("#\u00a0a\n# b", None),
                ("a\u00a0b\n# c", "c"), ("text", "file"), ("", "file")):
            self.assertEqual(ca.title_in(text, True, "file"), want, text)
        self.assertIsNone(ca.title_in("text", False, "file"))   # a heading may come later
        for text, first in (("---\n# a\ntitle: b", None), ("---\n# a\n---\n# b", "b"), ("# a", "a")):
            self.assertEqual(ca.title_in(text, False, "file"), first)   # as may the end of the frontmatter
        self.assertEqual(ca.title_in("---\n# a\ntitle: b", True, "file"), "a")   # which never ends

    def test_case_is_compared_as_the_server_does(self):
        for one, other in (("\u00c9A", "\u00e9a"), ("\u1e9e", "\u00df"), ("\u03a3\u03c2", "\u03c3\u03c3"), ("\u017f", "S"),
                           ("\u212a", "k"), ("\u1f88", "\u1f80"), ("\u1fd3", "\u0390"), ("\ufb05", "\ufb06")):
            self.assertEqual(ca.fold(one), ca.fold(other))
        for one, other in (("\u00df", "ss"), ("\u0131", "i"), ("\ufb01", "fi")):
            self.assertNotEqual(ca.fold(one), ca.fold(other))

    def test_a_partial_match_is_never_an_answer(self):
        def change(tool, args, body):
            if tool == "search":
                body.update(match="partial", words=2)
                for hit in body["hits"]:
                    hit["matched"] = 1
        answer = ask(self.case, Changed(change))
        self.assertEqual((answer["state"], answer["reason"]), ("unknown", "leads_only"))

    def test_a_search_that_tells_otherwise_of_a_line_is_refused(self):
        def change(tool, args, body):
            if tool == "read":
                for line in body.get("lines") or []:
                    if line["provenance"] == "inferred":
                        line["provenance"] = "stated"
        self.assert_refused("inference-only", change)

        def dated(tool, args, body):   # the two searches tell different things
            if "as_of" in args:
                for hit in body["hits"]:
                    if "line" in hit:
                        hit["line"]["provenance"] = "inferred"
        self.assert_refused("owner-fiat", dated)

        def by_another(tool, args, body):
            if "as_of" in args:
                for hit in body["hits"]:
                    if "by" in hit:
                        hit["by"] = {"actor": "agent:scout", "kind": "ai"}
        self.assert_refused("owner-fiat", by_another)

    def test_links_that_name_another_author_are_refused(self):
        def change(tool, args, body):
            if tool == "links":
                for edge in body["edges"]:
                    if edge["name"] == "endorses":
                        edge["by"] = {"actor": "agent:scout", "kind": "ai"}
        self.assert_refused("endorsed-inference", change)

    def test_a_later_search_that_tells_otherwise_is_refused(self):
        def change(tool, args, body):
            if tool == "search" and "path" in args:
                hit = Replay(RESPONSES).call("search", {
                    "query": case["query"], "scope": ["notes"], "limit": ca.PAGE, "verbosity": "detailed"})[1]["hits"]
                hit = next(x for x in hit if "line" in x)
                hit["line"]["provenance"] = "hunch"
                hit.pop("matched", None)
                body["hits"].append(hit)
        case = CASES["words-in-the-title"]
        self.assert_refused("words-in-the-title", change)

    def test_a_source_is_not_named_by_a_title_in_another_case(self):
        def other_case(tool, args, body):   # `read` finds it by a title in another case
            if tool == "read" and args.get("max_lines") == 100 and args["note"].startswith("sources/"):
                body["text"] = body["text"].replace("title: House vote", "title: HOUSE vote")
        answer = ask(CASES["two-sources"], Changed(other_case))
        self.assertEqual([bool(x["file"]) for x in answer["current"][0]["sources"]], [True, False])

    def test_the_punctuation_of_a_sentence_is_not_part_of_a_word(self):
        with open(os.path.join(FIXTURE, "../../../fixtures/note-words.json"), encoding="utf-8") as f:
            table = json.load(f)   # which the server is held to as well
        self.assertGreater(len(table), 10)
        for query, words in table:
            self.assertEqual(ca.words_of(query), words, query)

    def test_control_characters_separate_words(self):
        self.assertEqual(ca.words_of(" Ferry\x01leaves\x00\x85at\u2003NINE\x7f"), ["Ferry", "leaves", "at", "NINE"])

        class Renamed:   # the server is asked as before, and answers for the words
            def call(self, tool, args):
                asked = {"query": case["query"]} if "query" in args and "mode" not in args else {}
                return Replay(RESPONSES).call(tool, {**args, **asked})
        case = CASES["conflicting-lines"]
        query = case["query"].replace(" ", "\x01")
        self.assertNotEqual(query, case["query"])
        self.assertEqual(ask({**case, "query": query}, Renamed()), ask(case))

    def test_a_note_known_by_its_path_does_not_prove_its_title(self):
        def wrapped(tool, args, body):   # the real title holds more words
            if tool == "read" and args.get("max_lines") == 100:
                body["text"] = body["text"].replace("title: North desk\ntype: project\n", "title: >\n  North desk\n")   # as many rows
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(wrapped)))

        def elsewhere(tool, args, body):   # the server knows the note by the name, and not as its title
            if tool == "search" and args["query"] == "North desk":
                body["hits"] = []
        self.assert_incomplete(ask(CASES["same-line-in-two-notes"], Changed(elsewhere)))

    def test_names_are_compared_as_the_server_does(self):
        class Titled:
            def call(self, tool, args):
                if tool == "search":
                    return True, {"hits": [{"loc": loc}] * (args["query"] != "\ufffd"), "more": False, "vaults": ["org"]}
                return True, {"loc": {**loc, "lines": [1, 1]}, "truncated": False, "text": "# %s\n" % title}
        loc = {"vault": "org", "note": "sources/b.md", "checksum": "x"}
        for title, name, want in (("A", "A", loc), ("A", "a", None), ("A", "sources/b", loc), ("A", "b", loc), ("./a.md", "./a.md", None)):
            self.assertEqual(ca.Reader(Titled()).named(name, [loc]), want)
        for title, want in (("\u0130ris", "i\u0307ris"), ("\u017fa", "\u017fa")):
            self.assertEqual(ca.Reader(Titled()).title(loc), want)

    def test_a_title_may_come_after_the_lines_read(self):
        class Long:
            def call(self, tool, args):
                if tool == "search":
                    return True, {"hits": [{"loc": loc}] * (args["query"] != "\ufffd"), "more": False, "vaults": ["org"]}
                return True, {"loc": {**loc, "lines": [1, last]}, "truncated": full, "text": "text\n" * last}
        loc = {"vault": "org", "note": "a/ports.md", "checksum": "x"}
        for last, full in ((99, False), (100, True)):
            reader = ca.Reader(Long())
            self.assertEqual((reader.title(loc), reader.full), ("ports", full))

    def test_a_line_given_otherwise_with_its_whole_note_is_refused(self):
        inferred = DOCUMENT["lines"][CASES["inference-only"]["expect"]["unconfirmed"][0]].split("^")[1]
        for field, value in (("provenance", "stated"), ("category", "status"), ("written", "2026-01-01"),
                             ("unsourced", "house")):
            def change(tool, args, body):
                if tool == "read" and "max_lines" not in args:
                    for line in body.get("lines") or []:
                        if line["loc"]["line_id"] == inferred:
                            line[field] = value
            self.assert_refused("inference-only", change)

    def test_a_search_whose_pages_expired_is_asked_again(self):
        class Expired:
            """The first search has a second page, which is gone when it is asked for."""
            replay, asked = Replay(RESPONSES), 0

            def call(self, tool, args):
                if "cursor" in args:
                    return False, {"error": {"code": "cursor_expired", "message": ""}}
                ok, body = self.replay.call(tool, args)
                if tool == "search" and not self.asked:
                    self.asked += 1
                    body.update(more=True, cursor="2")
                return ok, body
        self.assertEqual(ask(self.case, Expired(), waits=(0,)), ask(self.case))
        with self.assertRaises(ca.Moved):
            ask(self.case, Expired(), waits=())

    def test_links_that_name_no_vault_and_are_cut_short(self):
        def change(tool, args, body):
            if tool == "links":
                body.update(partial=True, vaults=[])
        self.assert_incomplete(ask(CASES["explicit-contradiction"], Changed(change)))

        def no_vaults(tool, args, body):
            if tool == "links":
                body["vaults"] = []
        self.assertEqual(ask(self.case, Changed(no_vaults)), ask(self.case))

    def test_a_shortened_hit_is_read_before_it_is_judged(self):
        def change(tool, args, body):
            if tool == "search":
                for hit in body["hits"]:
                    if "line_id" in hit["loc"]:
                        hit["text"] = ["- [decision] The"]
        for name in ("same-name-projects", "changed-wording"):
            self.assertEqual(ask(CASES[name], Changed(change)), ask(CASES[name]))

    def test_a_project_whose_title_is_another_by_now_is_refused(self):
        def change(tool, args, body):   # the server knows titles as they were indexed
            if tool == "read" and args.get("max_lines") == 100:
                body["text"] = body["text"].replace("title: Launch", "title: Maintenance")
        self.assert_refused("same-name-chosen", change)

    def test_a_project_that_changes_after_it_was_found_is_refused(self):
        def change(tool, args, body):
            if tool == "read" and args["note"] == "Launch":
                body["loc"]["checksum"] = "sha256:" + "0" * 64
        self.assert_refused("same-name-chosen", change)

    def test_a_recording_refuses_two_responses_to_one_call(self):
        answers = iter(({"n": 1}, {"n": 2}))

        class Shifting:
            def call(self, tool, args):
                return True, next(answers)
        recorder = Recorder(Shifting())
        recorder.call("read", {})
        with self.assertRaises(RuntimeError):
            recorder.call("read", {})

    def test_a_dated_search_that_disagrees_is_refused(self):
        def change(tool, args, body):
            if tool == "search" and "as_of" in args:
                body["hits"] = []
        with self.assertRaises(ca.Moved):
            ask(CASES["conflicting-lines"], Changed(change), waits=())

    def test_a_named_project_takes_no_line_of_another_note(self):
        case = CASES["same-name-chosen"]
        ok, other = Replay(RESPONSES).call("search", {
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
