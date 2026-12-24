#!/usr/bin/env python3
"""Checks the run: that it passes, and that it fails when a rule of CONVENTION.md is broken.

    python3 examples/decision-record/run_test.py        # needs target/release/exograph

`Texts` checks the functions that only handle text. `Works` runs what must work: the run,
the command line, a write that stops half-way. `Edits` covers drafts and records the run
does not have. `Broken` turns one rule off at a time, in the reader or in the check, and
expects the run to say so. EXOGRAPH_BINARY names another binary.
"""
import argparse
import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import decision_record
import draft
import record
import run

BINARY = record.find_binary()
SCENARIO = run.load("scenario.json")
FIRST, SECOND = SCENARIO["first"], SCENARIO["second"]
NOTE = FIRST["draft"]["vault"], FIRST["draft"]["note"]
CLI = os.path.join(run.HERE, "decision_record.py")
# The first example line of contract 4.2, whose id 4.4 gives.
CONTRACT_LINE = ("- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price"
                 "@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) "
                 "src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)")


def silent(*_):
    pass


def problems(only=("scenario",)):
    return "\n".join(run.run(BINARY, silent, only)[1])


class Texts(unittest.TestCase):
    def test_the_line_id_of_the_contract(self):
        self.assertEqual(run.line_id(CONTRACT_LINE), "7eb7bae91f7a")
        self.assertEqual(run.line_id("  " + CONTRACT_LINE + "  \n"), "7eb7bae91f7a")

    def test_what_a_line_says(self):
        self.assertEqual(record.body_of(CONTRACT_LINE),
                         "Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price"
                         "@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c")
        self.assertEqual(record.words_of(CONTRACT_LINE), "Price lookups go through")
        line = "- [next] @effective:2026-12-02 Rehearse it [[Launch#^0123456789ab]] #stated (by:codex@f41cbb52 2026-12-23) (unsourced - owner fiat, call, the long one) (2026-12-01)"
        self.assertEqual(record.body_of(line), "Rehearse it [[Launch#^0123456789ab]]")
        self.assertEqual(record.words_of(line), "Rehearse it")
        # A line written by hand, in another order and without a stamp.
        self.assertEqual(record.body_of("- [status] src:[[Review]] @m9 Quotes came from the cache #stated (2026-07-27)"),
                         "Quotes came from the cache")
        # Tokens are read wherever they are: words after the stamp are words of the line.
        self.assertEqual(record.body_of("- [decision] Juniper #stated (by:alice 2026-12-01) goes out on Thursday "
                                        "src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)"), "Juniper goes out on Thursday")
        self.assertEqual(record.body_of("- [status] @effective[2026-06-10,2026-07-27) Quotes (2025) came from the cache "
                                        "#stated src:[[Review]] p.12 (2026-07-27)"), "Quotes (2025) came from the cache")

    def test_a_title(self):
        self.assertEqual(record.title_of(["---", "title: \"Juniper launch\"", "type: decision", "---", "# Other"]), "Juniper launch")
        self.assertEqual(record.title_of(["# Gateway limits", "", "text"]), "Gateway limits")
        # A scalar wrapped onto the next lines is one title (contract 4.1).
        self.assertEqual(record.title_of(["---", "title: Juniper", "  launch", "type: decision", "---"]), "Juniper launch")
        self.assertEqual(record.title_of(["---", "title: 'Alice''s", "  notes'", "---"]), "Alice's notes")
        self.assertEqual(record.title_of(["---", "title: >-", "  Juniper", "  launch", "author: codex", "---"]), "Juniper launch")
        self.assertIsNone(record.title_of(["text"]))

    def test_the_places_of_a_source(self):
        self.assertEqual(draft.span({"m1": "", "m2": "", "m3": ""}), "m1 to m3")
        self.assertEqual(draft.span({"m1": "", "m4": ""}), "m1, m4")
        self.assertEqual(draft.span({}), "no numbered messages")
        self.assertEqual(draft.span({"m1": "", "m100000000000000000000": ""}), "m1, m100000000000000000000")
        self.assertEqual(draft.span({"m%d" % n: "" for n in range(1, 40, 2)}), "20 messages from m1 to m39, with gaps")

    def test_words_quoted(self):
        self.assertTrue(draft.says("Alice: I do not want that,  Support covers one region at a time.", "support covers one region at a time"))
        self.assertFalse(draft.says("Alice: Juniper goes out on Thursday.", "Thursday suits support"))
        self.assertEqual(draft.plain("  \"Thursday  suits us.\" "), "thursday suits us")
        self.assertEqual(draft.plain(" . "), "")

    def test_a_line_as_it_will_be_written(self):
        item = {"role": "reason", "state": "new", "there": None, "points": ["decision"], "text": "Support is back",
                "label": "stated", "sources": [], "unsourced": "call, 2026-12-02", "date": "2026-12-02"}
        obs = draft.observation(item, {"decision": "0123456789ab"}, "Launch")
        self.assertEqual(obs, {"category": "reason", "text": "Support is back [[Launch#^0123456789ab]]",
                               "provenance": "stated", "unsourced": "call, 2026-12-02", "date": "2026-12-02"})
        self.assertEqual(draft.as_written(obs, "agent:codex"),
                         "- [reason] Support is back [[Launch#^0123456789ab]] #stated (by:codex) "
                         "(unsourced - owner fiat, call, 2026-12-02) (2026-12-02)")
        self.assertEqual(draft.observation(dict(item, state="new"), {}, "Launch")["text"], "Support is back [[Launch#^<id of decision>]]")
        cited = {"category": "next", "text": "Do it", "provenance": "stated", "date": "2026",
                 "sources": [{"title": "Book", "at": "p.12"}, {"title": "Log", "at": "2026-12-01"}, {"title": "Chat", "at": "m4"}, {"title": "Memo"}]}
        self.assertEqual(draft.as_written(cited, "agent:codex"), "- [next] Do it #stated (by:codex) src:[[Book]] p.12 "
                         "src:[[Log]] @2026-12-01 src:[[Chat]] @m4 src:[[Memo]] (2026)")
        # A part whose words changed replaces its line, and points at nothing else.
        item.update(state="replace", there={"line_id": "ba9876543210"}, role="decision", points=[])
        self.assertEqual(draft.observation(item, {}, "Launch")["category"], "supersedes")
        self.assertEqual(draft.observation(item, {}, "Launch")["text"], "Support is back [[Launch#^ba9876543210]]")

    def test_lines_are_counted_as_the_server_counts_them(self):
        self.assertEqual(record.lines_of("a\u2028b\x0cc\x85d\re\r\nf\n\ng"), ["a\u2028b\x0cc\x85d\re", "f", "", "g"])
        self.assertEqual((record.lines_of(""), record.lines_of("a\n"), record.lines_of("\n")), ([], ["a"], [""]))
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            where = os.path.join(root, "r")
            run.seed(BINARY, where, SCENARIO)
            path = os.path.join(where, "vaults", "team", "juniper", "decisions", "odd.md")
            os.makedirs(os.path.dirname(path))
            with open(path, "w", newline="") as f:
                f.write("# Odd\n\nIntroduction\u2028continued\x0cmore\x85and\rmore\n"
                        "- [decision] Ship Thursday #stated (2026-12-01)\r\n- [decision] Ship Friday #stated (2026-12-02)\n")
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, "team/juniper", "decisions/odd.md", today="2026-12-23")
                self.assertEqual([(e["line"], e["words"], e["date"]) for r in found["records"] for e in r["decision"]["now"]],
                                 [(4, "Ship Thursday", "2026-12-01"), (5, "Ship Friday", "2026-12-02")])
                self.assertEqual(run.against_files("odd", where, found), [])
                # A text that does not line up with the lines listed is not joined to them.
                real = client.call

                def call(tool, **args):
                    ok, body = real(tool, **args)
                    if tool == "read" and ok:
                        body["text"] = "one more line\n" + body["text"]
                    return ok, body
                with mock.patch.object(client, "call", call):
                    with self.assertRaisesRegex(record.Stop, "odd.md: line(s 1 to \\d+ came as \\d+ lines of text| 4, as it was "
                                                             "served, is not the observation the server lists there)"):
                        record.read_note(client, "team/juniper", "decisions/odd.md", today="2026-12-23")

                # Nor is a text whose two decisions changed places: each line's words are the words its id names.
                def exchanged(tool, **args):
                    ok, body = real(tool, **args)
                    if tool == "read" and ok:
                        body["text"] = body["text"].replace("Thursday", "Someday").replace("Friday", "Thursday").replace(
                            "Someday", "Friday")
                    return ok, body
                with mock.patch.object(client, "call", exchanged):
                    with self.assertRaisesRegex(record.Stop, "odd.md: line 4, as it was served, is not the observation"):
                        record.read_note(client, "team/juniper", "decisions/odd.md", today="2026-12-23")
                # Nor a text without the marker of a line, which hashes to the same id.
                def unmarked(tool, **args):
                    ok, body = real(tool, **args)
                    if tool == "read" and ok:
                        body["text"] = body["text"].replace("- [decision] Ship Thursday", "[decision] Ship Thursday")
                    return ok, body
                with mock.patch.object(client, "call", unmarked):
                    with self.assertRaisesRegex(record.Stop, "odd.md: line 4, as it was served, is not the observation"):
                        record.read_note(client, "team/juniper", "decisions/odd.md", today="2026-12-23")
                self.assertEqual(record.line_id("  - [decision] A #stated (2026-12-01) \r"),
                                 run.line_id("- [decision] A #stated (2026-12-01)"))
        finally:
            shutil.rmtree(root)

    def test_a_day_is_a_day_of_the_calendar(self):
        for day, is_one in (("2026", True), ("2026-02", True), ("2026-02-28", True), ("2028-02-29", True),
                            ("2026-02-29", False), ("2027-13", False), ("2027-13-01", False), ("2026-2-1", False),
                            ("2026-02-28 ", False), (None, False), (20260228, False)):
            self.assertEqual(draft.a_day(day), is_one, day)

    def test_message_numbers_are_named_as_the_source_spells_them(self):
        self.assertEqual(draft.span({"m1": "", "m2": "", "m3": ""}), "m1 to m3")
        self.assertEqual(draft.span({"m01": "", "m02": ""}), "m01, m02")

    def test_what_is_shown_is_compared_whole(self):
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            line = "- [decision] Thursday #stated (by:alice 2026-12-01) (2026-12-01)"
            os.makedirs(os.path.join(root, "vaults", "v"))
            with open(os.path.join(root, "vaults", "v", "n.md"), "w") as f:
                f.write("# N\n\n" + line + "\n")
            want = ["Decision  Friday", "  reason  not recorded", "  before    Thursday ^v/n.md:3", "    reason    Support is back"]
            other = "- [decision] Friday #stated (by:alice 2026-12-01) (2026-12-01)"
            os.makedirs(os.path.join(root, "vaults", "v", "archive"))
            with open(os.path.join(root, "vaults", "v", "archive", "n.md"), "w") as f:      # the same file name, elsewhere
                f.write("# Other\n\n" + other + "\n")
            text = "Decision  Friday\n  reason  not recorded\n  before    Thursday ^%s  \n    reason    Support is back\n" % run.line_id(line)
            self.assertEqual(run.whole("x", text, want, root), [])
            # Thursday's reason shown under Friday too: every line asked for is still there, in order.
            twice = text.replace("  reason  not", "  reason    Support is back\n  reason  not")
            self.assertEqual(run.shown("x", twice, ["Decision Friday", "reason not recorded", "reason Support is back"]), [])
            self.assertEqual(len(run.whole("x", twice, want, root)), 1)
            # An id that is no line's is not taken for one, nor is the id of another note's line at that number.
            self.assertEqual(len(run.whole("x", text.replace(run.line_id(line), "0" * 12), want, root)), 1)
            self.assertEqual(len(run.whole("x", text.replace(run.line_id(line), run.line_id(other)), want, root)), 1)
        finally:
            shutil.rmtree(root)

    def test_a_pin_in_a_text(self):
        commit = "f70b2196e42f9d4929242d6da20b4a80449b0650"
        scoped = "code://example.test/juniper/webhooks/src/@scope/retry.py@" + commit
        self.assertEqual(draft.pin_of(scoped), (scoped, commit))        # an @ in the path is part of the path
        self.assertEqual(draft.pin_of(scoped + ")."), (scoped, commit))
        self.assertEqual(draft.pin_of("code://x/y/z/a.py@abc1234def."), ("code://x/y/z/a.py@abc1234def", "abc1234def"))
        self.assertEqual(draft.pin_of("code://x/y/z/a.py@abc123)."), ("code://x/y/z/a.py@abc123", None))
        self.assertEqual(draft.pin_of("code://x/y/z/a.py"), ("code://x/y/z/a.py", None))

    def test_a_code_location(self):
        """Shown as the anchor of 4.3, and compared field by field."""
        commit = "f70b2196e42f9d4929242d6da20b4a80449b0650"
        file = {"repo": "example.test/juniper/webhooks", "path": "src/a#b", "commit": commit}
        symbol = {"repo": "example.test/juniper/webhooks", "path": "src/a", "symbol": "b", "commit": commit}
        self.assertEqual(record.where(file), "code://example.test/juniper/webhooks/src/a%23b@" + commit)
        self.assertEqual(record.where(symbol), "code://example.test/juniper/webhooks/src/a#b@" + commit)
        self.assertEqual(record.where(dict(file, path="my dir/100%.py", lines=[6, 7])),
                         "code://example.test/juniper/webhooks/my%20dir/100%25.py#L6-L7@" + commit)
        self.assertNotEqual(record.served(file)[0], record.served(symbol)[0])
        self.assertEqual(record.served(dict(file, lines=[6, 7])), record.served(dict(file, lines=[6, 7])))
        self.assertEqual(len({record.served(file), record.served(symbol)} - {record.served(file)}), 1)

    def test_a_stated_reason_is_borne_out_or_not(self):
        def entry(words, **more):
            return dict({"words": words, "text": words, "unsourced": None, "cites": []}, **more)
        cite = {"target": "Juniper sync 2026-12-01", "at": "m3", "resolved": True, "source": True,
                "says": "Alice: not Wednesday, please."}
        # The words are not enough: the note they are in must be a source, and the citation resolved.
        self.assertEqual(record.not_borne_out(entry("Not Wednesday", cites=[dict(cite, source=False)])),
                         "Juniper sync 2026-12-01 is a derived note, not a source")
        self.assertEqual(record.not_borne_out(entry("Not Wednesday", cites=[dict(cite, resolved=False)])),
                         "Juniper sync 2026-12-01 is no source here")
        self.assertIsNone(record.not_borne_out(entry("Finance required it", unsourced="call with Alice")))
        self.assertIsNone(record.not_borne_out(entry("Not Wednesday", cites=[cite])))
        self.assertEqual(record.not_borne_out(entry("Finance required it")), "it cites no message")
        self.assertEqual(record.not_borne_out(entry("Finance required it", cites=[cite])),
                         "Juniper sync 2026-12-01 m3 does not say it")
        self.assertEqual(record.not_borne_out(entry("Finance required it", cites=[
            dict(cite, at="m999", says=None), {"target": "Budget", "resolved": False, "says": None}])),
            "Juniper sync 2026-12-01 m999 is no message to look up; Budget is no source here")
        # Every place cited must say it, as the check asks of a new reason.
        other = dict(cite, at="m4", says="Alice: I do not want one region after another, support covers one region at a time.")
        self.assertEqual(record.not_borne_out(entry("Support covers one region at a time", cites=[other, cite])),
                         "Juniper sync 2026-12-01 m3 does not say it")
        self.assertIsNone(record.not_borne_out(entry("Support covers one region at a time", cites=[other])))
        # A pin in the text is part of what was said, here as in the check.
        pin = "code://example.test/juniper/webhooks/retry.py@f70b2196e42f9d4929242d6da20b4a80449b0650"
        self.assertIsNone(record.not_borne_out(dict(
            entry("Use for retries", cites=[dict(cite, says="Ops: use %s for retries." % pin)]),
            text="- [reason] Use %s for retries [[Launch#^0123456789ab]] #stated (2026-12-01)" % pin)))

    def test_places_with_long_numbers(self):
        """A place is m and digits, however many (the tool's schema)."""
        self.assertEqual(record.PLACE.match("m1000000000 Alice: Approved.").groups(), ("m1000000000", "Alice: Approved."))
        long = "m" + "9" * 5000
        self.assertEqual(sorted(["m10", long, "m2", "m002"], key=record.by_number), ["m2", "m002", "m10", long])
        self.assertEqual(draft.span({long: "", "m2": ""}), "m2, " + long)
        self.assertTrue(draft.AT.fullmatch(long))
        self.assertIsNone(draft.AT.fullmatch("p.12\n"))
        self.assertIsNone(draft.AT.fullmatch("m\uff11"))

    def test_edges_of_another_state_of_the_note(self):
        """The lines are read, then the links. If the note changed in between, an edge would
        be put with whatever line is now at its number: the reader stops instead."""
        mine = run.line_id("- [decision] A #stated (2026-12-01)")

        def server(edge_from):
            class Server:
                chain = ["person:test"]

                def call(self, tool, **args):
                    if tool == "read":
                        return True, {"loc": {"vault": "v", "note": "n.md", "checksum": "sha256:one", "lines": [1, 1]},
                                      "text": "- [decision] A #stated (2026-12-01)", "truncated": False, "lines": [{
                                          "loc": {"lines": [1, 1], "line_id": mine}, "category": "decision",
                                          "provenance": "stated", "author": {"actor": "person:test", "kind": "human"},
                                          "sources": [], "anchors": []}]}
                    edges = [{"from": dict({"vault": "v", "note": "n.md"}, **edge_from),
                              "to": {"vault": "v", "note": "sources/s.md", "checksum": "sha256:s"}}] if args["kind"] == ["evidence"] else []
                    return True, {"edges": edges, "more": False}
            return Server()
        same = {"line_id": mine, "lines": [1, 1], "checksum": "sha256:one"}
        note = record.Memory(server(same)).note("v", "n.md")
        self.assertEqual([name for _, _, name in note["context"][1]], ["v sources/s.md"])
        for other in (dict(same, checksum="sha256:two"), dict(same, line_id="b" * 12)):
            with self.assertRaisesRegex(record.Stop, "n.md changed while it was read"):
                record.Memory(server(other)).note("v", "n.md")
        # An edge that is gone gives nothing to compare: the note is asked for again after the links.
        changed = server(same)
        real, reads = changed.call, []

        def call(tool, **args):
            ok, body = real(tool, **args)
            if tool == "read":
                reads.append(args)
                if len(reads) > 1:
                    body["loc"]["checksum"] = "sha256:two"
            return ok, body
        changed.call = call
        with self.assertRaisesRegex(record.Stop, "n.md changed while it was read"):
            record.Memory(changed).note("v", "n.md")
        # A line the server names as what replaced another, and that is not there, stops the reader too.
        memory = record.Memory(server(same))
        line = memory.note("v", "n.md")["lines"][0]
        line["replaced_by"] = [("v", "n.md", "c" * 12)]
        with self.assertRaisesRegex(record.Stop, "v n.md has no line \\^cccccccccccc, which was to replace a line of this record"):
            memory.chain(line)

    def test_what_is_shown_is_checked_in_order(self):
        text = "Decision  Friday\n  reason  not recorded\n  before    Thursday\n    reason    Support is back\n"
        self.assertEqual(run.shown("x", text, ["Decision Friday", "reason not recorded", "before Thursday", "reason Support is back"]), [])
        # The same lines with Thursday's reason moved under Friday.
        moved = "Decision  Friday\n    reason    Support is back\n  reason  not recorded\n  before    Thursday\n"
        self.assertEqual(run.shown("x", moved, ["Decision Friday", "reason not recorded", "before Thursday", "reason Support is back"]),
                         ["x, as shown: no line 'reason Support is back' after the lines before it"])
        self.assertEqual(run.shown("x", text, lacks=["reason Support"]), ["x, as shown: it says 'reason Support'"])

    def test_the_words_a_record_holds(self):
        def found(*lines, elsewhere=()):
            entries = [{"words": l, "vault": "v", "note": "n.md"} for l in lines] \
                + [{"words": l, "vault": "v", "note": "other.md"} for l in elsewhere]
            return {"vault": "v", "note": "n.md", "records": [{"decision": {"now": entries, "was": []}, "question": [],
                                                              "options": [], "rejected": [], "next": [], "other": []}]}
        # The words of a record are those of its lines in the note that was found: the search looks there.
        apart = found("Ship Thursday", elsewhere=["Rehearse rollback"])
        self.assertEqual((record.holding(apart, "ship thursday"), record.holding(apart, "Ship rollback")), ([1], []))
        note = found("Juniper goes out on Thursday.", "Not Wednesday, please")
        self.assertEqual(record.holding(note, "juniper THURSDAY wednesday"), [1])
        self.assertEqual(record.holding(note, '"Juniper Thursday, Wednesday?"'), [1])   # as the server finds it
        self.assertEqual(record.holding(note, "¿Juniper ? [Thursday]\x00…"), [1])
        self.assertEqual(record.holding(note, "Juniper ? Friday"), [])
        self.assertEqual(record.holding(note, "?"), [])
        for name, other in ((".env", "env"), ("f()", "f")):   # what belongs to a name is not of the sentence
            self.assertEqual(record.holding(found("Read %s." % name), name + "?"), [1])
            self.assertEqual(record.holding(found("Read %s." % other), name + "?"), [])
            self.assertEqual(record.holding(found("Read %s." % name), other + "?"), [])
        self.assertEqual(record.holding(found("Ship\x01Thursday"), "Ship\x01Thursday"), [1])
        self.assertEqual(record.holding(note, "Juniper Thursday-Wednesday"), [])    # one word, as whitespace makes it
        self.assertEqual(record.holding(note, "Juniper Thurs"), [])
        self.assertEqual(record.holding(note, "  "), [])
        note = found("Maße")
        note["records"] += found("Masse")["records"]
        for query, expected in (("Maße", [1]), ("Maße?", [1]), ("Masse", [2]), ("MAẞE", [1]), ("masse", [2])):
            with self.subTest(query=query):
                self.assertEqual(record.holding(note, query), expected)

    def test_a_question_is_asked_without_its_punctuation(self):
        """The original server looks for `Juniper?` as written, and finds nothing."""
        class Asked:
            queries = []

            def must(self, tool, **args):
                self.queries.append(args["query"])
                return {"hits": [], "more": False}
        for query in ("When does (Juniper) launch?", "Juniper  launch", "?"):
            record.find(Asked(), query)
        self.assertEqual(Asked.queries, ["When does Juniper launch", "Juniper  launch", "?"])

    def test_a_note_too_large_for_one_answer(self):
        """A page comes truncated, with the next span, or cut at the byte cap, to be asked
        for again in smaller spans. Edges the same, with a smaller limit."""
        lines = ["line %d" % n for n in range(1, 24)]

        class Server:
            chain, log = ["person:test"], []

            def call(self, tool, **args):
                self.log.append((tool, args.get("lines"), args.get("limit"), args.get("cursor")))
                if tool == "read":
                    first, end = args.get("lines") or [1, len(lines)]
                    if first > len(lines):
                        return False, {"error": {"code": "invalid_argument", "field": "lines", "message": "past its end"}}
                    end = min(end, len(lines))
                    last = min(end, first + 9)              # a page is ten lines at most
                    body = {"loc": {"vault": "v", "note": "n.md", "checksum": "sha256:c", "lines": [first, last]},
                            "text": "\n".join(lines[first - 1:last]), "truncated": last < end, "lines": []}
                    if last - first + 1 > 3:                # more than three lines do not fit the cap,
                        body.update(text=body["text"][:5], cut=True)    # and a cut answer need not say what is next
                    elif body["truncated"]:
                        body["next"] = [last + 1, end]
                    return True, body
                start = int(args.get("cursor") or 0)
                page = list(range(40))[start:start + args["limit"]]
                body = {"edges": [{"n": n} for n in page], "more": start + args["limit"] < 40}
                if body["more"]:
                    body["cursor"] = str(start + args["limit"])
                if args["limit"] > 30:
                    body = dict(body, edges=body["edges"][:3], cut=True)
                return True, body
        memory = record.Memory(Server())
        loc, text, typed = memory._whole(vault="v", note="n.md")
        self.assertEqual(text, lines)
        self.assertEqual([e["n"] for e in memory._edges("v", "n.md", "relation", "both")], list(range(40)))
        self.assertIn(("links", None, 25, None), Server.log)

    def test_a_draft_without_its_ids(self):
        got = run.plain({"decision": {"line": "^0", "text": "d", "quote": "q"},
                         "reasons": [{"about": "decision", "line": "^1", "text": "r", "unsourced": "w", "date": "2026"}]})
        self.assertEqual(got, run.plain({"decision": {"text": "d"}},
                                        [{"about": "decision", "text": "r", "where": "w", "date": "2026"}]))


class Works(unittest.TestCase):
    def test_the_run(self):
        found, found_problems = run.run(BINARY, silent)
        self.assertEqual(found_problems, [])
        self.assertEqual(sorted(found), ["corrected", "handoff", "retries", "retries_corrected", "written"])

    def test_the_run_shows_what_it_writes_before_it_writes(self):
        """The preview with the user's reason, whole as the answer key has it, is printed
        before the write is announced."""
        said = []
        run.run(BINARY, lambda *text: said.append(" ".join(map(str, text))), ("scenario",))
        out = "\n".join(said)
        heading, wrote = out.index("== Alice gives the reason, and it writes =="), out.index("wrote 9 lines to")
        key = [" ".join(line.split()) for line in run.load("expected.json")["scenario"]["shown"]["preview with the reason"]]
        shown = [" ".join(line.split()) for line in out[heading:wrote].splitlines()[1:]]
        while shown and not shown[0]:
            del shown[0]
        while shown and not shown[-1]:
            del shown[-1]
        # The note is new, so the preview names no id of a line that is there: the key's lines are
        # the lines shown, all of them and nothing after them.
        self.assertEqual(shown, key)
        self.assertIn("- [reason] Thursday is the first day the support lead is back [[Juniper launch#^<id of decision>]] "
                      "#stated (by:codex) (unsourced - owner fiat, call with Alice, 2026-12-02) (2026-12-02)", key)

    def test_the_answer_key_is_used(self):
        """A run compared with another key must fail on exactly what was changed."""
        spoiled = run.load("expected.json")
        spoiled["scenario"]["corrected"]["records"][0]["decision"]["now"][0]["says"] = "Juniper goes out on Saturday"
        spoiled["scenario"]["file"]["first"][5][1] = spoiled["scenario"]["file"]["first"][5][1].replace("{option-2}", "{option-1}")
        spoiled["refused"][1]["fix"] = "It has m1 to m7."
        with mock.patch.object(run, "load", lambda name: spoiled if name == "expected.json" else SCENARIO):
            found = problems()
        for label in ("the record after the correction", "the file team/juniper/decisions/juniper-launch.md",
                      "refused a message the source does not have"):
            self.assertIn(label, found)
        self.assertNotIn("the record as the second assistant reads it", found)

    def test_a_session_that_only_reads_cannot_write(self):
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            run.seed(BINARY, os.path.join(root, "r"), SCENARIO)
            before = run.on_disk(os.path.join(root, "r"))
            with run.session(BINARY, os.path.join(root, "r"), FIRST) as client:
                checked = draft.check(client, FIRST["draft"], FIRST["said"])
                self.assertEqual(checked["problems"], [])
                with self.assertRaisesRegex(record.Stop, "only reads"):
                    draft.write(client, checked)
                self.assertNotIn("note_append", [call["tool"] for call in client.log])
            self.assertEqual(run.on_disk(os.path.join(root, "r")), before)
        finally:
            shutil.rmtree(root)

    def test_a_write_that_stopped_half_way_is_finished_not_repeated(self):
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            where = os.path.join(root, "r")
            run.seed(BINARY, where, SCENARIO)
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                checked = draft.check(client, FIRST["draft"], FIRST["said"])
                real, calls = client.call, []

                def fails_the_third(tool, **args):
                    calls.append(tool)
                    if calls.count("note_append") == 3:
                        return False, {"error": {"code": "internal", "message": "the disk is full"}}
                    return real(tool, **args)
                with mock.patch.object(client, "call", fails_the_third):
                    with self.assertRaisesRegex(record.Stop, "write 3 of 3 was refused: the disk is full. The 7 lines"):
                        draft.write(client, checked)
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                checked = draft.check(client, FIRST["draft"], FIRST["said"])
                self.assertEqual(checked["steps"], [["next-1", "said-1"]])
                draft.write(client, checked)
            expected = run.load("expected.json")["scenario"]["file"]
            self.assertEqual(run.note_file(where, expected, ["first"])[0], [])
        finally:
            shutil.rmtree(root)

    def test_a_reason_changed_with_its_decision_is_the_new_decisions_reason(self):
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            where = os.path.join(root, "r")
            run.seed(BINARY, where, SCENARIO)
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                draft.write(client, draft.check(client, FIRST["draft"], FIRST["said"]))
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                edited = record.as_draft(record.read_note(client, *NOTE))
                edited["decision"].update(SECOND["edit"]["decision"])
                reason = next(r for r in edited["reasons"] if r["about"] == "decision")
                reason.pop("unsourced")
                reason.update(text="Everything else stays as it was", quote="everything else stays as it was",
                              sources=[{"title": "Juniper thread 2026-12-03", "at": "m2"}], date="2026-12-03")
                checked = draft.check(client, edited)
                self.assertEqual((checked["problems"], checked["missing"]), ([], ["option-1"]))
                draft.write(client, checked)
                decision = record.read_note(client, *NOTE)["records"][0]["decision"]
            now, was = decision["now"][0], decision["was"][0]
            self.assertEqual([p["now"][0]["words"] for p in now["reasons"]], ["Everything else stays as it was"])
            self.assertEqual([p["now"][0]["category"] for p in now["reasons"]], ["reason"])
            self.assertEqual([p["now"][0]["words"] for p in was["reasons"]], ["Thursday is the first day the support lead is back"])
            self.assertEqual(was["reasons"][0]["was"], [])
        finally:
            shutil.rmtree(root)

    def test_the_command_line(self):
        root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
        try:
            where, file = os.path.join(root, "r"), os.path.join(root, "draft.json")
            with open(file, "w") as f:
                json.dump(FIRST["draft"], f)

            def cli(*args):
                done = subprocess.run([sys.executable, CLI, args[0], "--root", where, "--binary", BINARY, "--as", "agent:codex",
                                       "--for", "person:alice", *args[1:]], capture_output=True, text=True)
                return done.returncode, done.stdout + done.stderr
            subprocess.run([sys.executable, os.path.join(run.HERE, "run.py"), "--binary", BINARY, "--seed", where],
                           check=True, capture_output=True)
            before = run.on_disk(where)
            code, out = cli("draft", file)
            self.assertEqual(code, 0, out)
            self.assertIn("Nothing is added to the vault.", out)
            self.assertIn("No reason is recorded, as a line of its own, for:\n  turning down", out)
            self.assertEqual(run.on_disk(where), before)
            code, out = cli("draft", file, "--reason", "decision=It suits support")
            self.assertEqual(code, 1, out)
            self.assertIn("said-1: what the user said directly needs where and when they said it", out)
            self.assertEqual(run.on_disk(where), before)
            # Only the scenario's root is written to: its mark, its config and its sources, and no other source.
            self.assertIsNone(run.not_the_scenario(where))
            extra = os.path.join(where, "vaults", "team", "juniper", "sources", "real-meeting.md")
            unrelated = os.path.join(where, "vaults", "team", "juniper", "production.md")
            for spoil, restore, why in (
                    (lambda: os.rename(os.path.join(where, run.MARKER), os.path.join(root, "marker")),
                     lambda: os.rename(os.path.join(root, "marker"), os.path.join(where, run.MARKER)),
                     "its .decision-record-scenario is not the scenario's"),
                    (lambda: open(extra, "w").close(), lambda: os.remove(extra),
                     "vaults/team/juniper/sources/real-meeting.md is not part of the scenario"),
                    (lambda: open(unrelated, "w").close(), lambda: os.remove(unrelated),
                     "vaults/team/juniper/production.md is not part of the scenario")):
                spoil()
                code, out = cli("draft", file, "--write")
                self.assertEqual(code, 2, out)
                self.assertIn("--write was refused: it would not go to the invented scenario of this example (%s)" % why, out)
                restore()
                self.assertEqual(run.on_disk(where), before)
            # Nor is a draft for another note of that root.
            other = os.path.join(root, "other.json")
            with open(other, "w") as f:
                json.dump(dict(FIRST["draft"], note="decisions/production.md", title="Production"), f)
            code, out = cli("draft", other, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("(the draft is not for the scenario's note, team/juniper decisions/juniper-launch.md)", out)
            self.assertEqual(run.on_disk(where), before)
            # Nor is the scenario's path with another note at it, for a draft that leaves the title out.
            target = os.path.join(where, "vaults", NOTE[0], NOTE[1])
            os.makedirs(os.path.dirname(target))
            with open(target, "w") as f:
                f.write("---\ntitle: Production budget\ntype: decision\n---\n# Production budget\n\n## Observations\n\n")
            with open(other, "w") as f:
                json.dump({k: v for k, v in FIRST["draft"].items() if k != "title"}, f)
            code, out = cli("draft", other, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("(vaults/team/juniper/decisions/juniper-launch.md is not the scenario's note as its "
                          "assistants write it)", out)
            shutil.rmtree(os.path.dirname(target))
            self.assertEqual(run.on_disk(where), before)
            # Nor is the scenario's path under another title: the note would be made with it.
            with open(other, "w") as f:
                json.dump(dict(FIRST["draft"], title="Production budget"), f)
            code, out = cli("draft", other, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("(the draft's title is not that of the scenario's note, 'Juniper launch')", out)
            self.assertEqual(run.on_disk(where), before)
            # Nor is a root with a file in a hidden directory that is not the server's own.
            hidden = os.path.join(where, "vaults", "team", "juniper", ".archive")
            os.makedirs(hidden)
            open(os.path.join(hidden, "production.md"), "w").close()
            self.assertEqual(run.not_the_scenario(where, FIRST["draft"]),
                             "vaults/team/juniper/.archive/production.md is not part of the scenario")
            shutil.rmtree(hidden)
            # Nor one with a link in it, or a directory that cannot be listed: what is there was not all looked at.
            link = os.path.join(where, "vaults", "team", "juniper", "other-project")
            os.symlink(root, link)
            self.assertEqual(run.not_the_scenario(where, FIRST["draft"]),
                             "vaults/team/juniper/other-project is a link, and the scenario has none")
            os.remove(link)
            # In the server's own directory too: what is in it is the server's, and it is still looked into.
            for inside in ("", ".exograph"):
                closed = os.path.join(where, "vaults", "team", "juniper", inside, "other-project")
                os.makedirs(os.path.dirname(closed), exist_ok=True)
                os.symlink(root, closed)
                self.assertEqual(run.not_the_scenario(where, FIRST["draft"]),
                                 "%s is a link, and the scenario has none" % os.path.relpath(closed, where))
                os.remove(closed)
                os.makedirs(closed)
                os.chmod(closed, 0)
                try:
                    if not os.access(closed, os.R_OK):      # whoever runs this as root can list anything
                        self.assertEqual(run.not_the_scenario(where, FIRST["draft"]),
                                         "%s cannot be listed" % os.path.relpath(closed, where))
                finally:
                    os.chmod(closed, 0o700)
                    os.rmdir(closed)
            self.assertIsNone(run.not_the_scenario(where, FIRST["draft"]))
            # Nor a root whose vaults directory is a link to one that holds the scenario's files.
            linked = os.path.join(root, "linked")
            os.makedirs(linked)
            for name in (run.MARKER, "exograph.toml"):
                shutil.copy(os.path.join(where, name), os.path.join(linked, name))
            os.symlink(os.path.join(where, "vaults"), os.path.join(linked, "vaults"))
            self.assertEqual(run.not_the_scenario(linked, FIRST["draft"]),
                             "the root or its vaults directory is a link, and the scenario has none")
            self.assertEqual(run.on_disk(where), before)
            # There is no note yet, and the guard says so to whoever goes on to write.
            seen = {}
            self.assertIsNone(run.not_the_scenario(where, FIRST["draft"], seen=seen))
            self.assertEqual(seen, {"checksum": None})
            # A root of one's own with a file of the mark's name in it is not the scenario.
            own = os.path.join(root, "own")
            os.makedirs(own)
            with open(os.path.join(own, run.MARKER), "w") as f:
                f.write(run.MARKER_TEXT)
            self.assertEqual(run.not_the_scenario(own), "its exograph.toml is not the scenario's")
            with open(os.path.join(own, "exograph.toml"), "w") as f:
                f.write(SCENARIO["config"] + "\n[people.carol]\nteams = [\"juniper\"]\n")
            self.assertEqual(run.not_the_scenario(own), "its exograph.toml is not the scenario's")
            # A draft that cannot be read, and a model that is no model, stop before anything is sent.
            broken = os.path.join(root, "broken.json")
            with open(broken, "w") as f:
                f.write("{\"decision\":")
            code, out = cli("draft", broken)
            self.assertEqual(code, 1, out)
            self.assertIn("STOPPED: %s is not a draft to read: " % broken, out)
            self.assertNotIn("Traceback", out)
            code, out = cli("draft", os.path.join(root, "none.json"))
            self.assertEqual(code, 1, out)
            self.assertNotIn("Traceback", out)
            with open(broken, "w") as f:
                f.write(json.dumps(dict(FIRST["draft"], title="\ud800")))
            code, out = cli("draft", broken)
            self.assertEqual((code, out), (1, "STOPPED: the draft holds text that is not Unicode, or something that is not JSON\n"))
            code, out = cli("draft", file, "--write", "--model", "invalid")
            self.assertEqual(code, 2, out)
            self.assertIn("--model is provider/model", out)
            self.assertEqual(run.on_disk(where), before)
            # A draft that cites by day what nobody could look up is previewed, and not written.
            by_day = copy.deepcopy(FIRST["draft"])
            by_day["next"][0].pop("quote", None)
            by_day["next"][0]["sources"] = [{"title": by_day["next"][0]["sources"][0]["title"], "at": "2026-12-01"}]
            dated = os.path.join(root, "by-day.json")
            with open(dated, "w") as f:
                json.dump(by_day, f)
            code, out = cli("draft", dated, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("--write was refused: this draft cites by day or page", out)
            self.assertEqual(run.on_disk(where), before)
            code, out = cli("draft", file, "--write", "--reason", "decision=" + FIRST["said"][0]["text"],
                            "--said", FIRST["said"][0]["where"], "--on", FIRST["said"][0]["date"])
            self.assertEqual(code, 0, out)
            self.assertIn("Wrote 9 lines to team/juniper decisions/juniper-launch.md", out)
            expected = run.load("expected.json")["scenario"]["file"]
            self.assertEqual(run.note_file(where, expected, ["first"])[0], [])
            # The note as the assistants wrote it is still the scenario's; with a line of prose in it, it is not.
            self.assertIsNone(run.not_the_scenario(where, FIRST["draft"]))
            with open(target) as f:
                as_written = f.read()
            refused = "vaults/team/juniper/decisions/juniper-launch.md is not the scenario's note as its assistants write it"
            for more in ("Production notes follow.\n",
                         # The last stamp is the one that counts (4.2), and carol is nobody of the scenario.
                         "- [decision] Production budget approved #stated (by:alice@00000000 2026-12-01) (by:carol 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         "- [decision] Production budget approved #stated (by:alice@00000000 ----------) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         "- [decision] Production budget approved #stated (by:carol@00000000 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         # Lines note_append does not write: nothing behind it, and a day that is none.
                         "- [decision] Production budget approved #stated (by:alice@00000000 2026-12-01) (2026-12-01)\n",
                         "- [decision] Production budget approved #stated (by:alice@00000000 2026-99-99) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         "- [decision] Discuss code:// tomorrow #stated (by:alice@00000000 2026-12-01) (2026-12-01)\n",
                         # A day cited and a period, as the server would refuse them.
                         "- [decision] Production budget approved #stated (by:alice@00000000 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @2026-12-32 (2026-12-01)\n",
                         "- [decision] @effective:2027-13-01 Production budget approved #stated (by:alice@00000000 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         "- [decision] @effective[2027-03-01,2027-02-01) Production budget approved #stated "
                         "(by:alice@00000000 2026-12-01) src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         # A citation in the text, and a second period: note_append writes neither there.
                         "- [decision] Approved src:[[Juniper sync 2026-12-01]] @2026-12-32 #stated (by:alice@00000000 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         "- [decision] @effective:2027-01-01 @effective:2027-13-01 Approved #stated (by:alice@00000000 2026-12-01) "
                         "src:[[Juniper sync 2026-12-01]] @m6 (2026-12-01)\n",
                         # A commit earlier in the path is part of the path (4.3): the anchor names seven digits only.
                         "- [decision] Follow code://example.test/org/repo/a@%s/b@abcdef0 #stated (by:alice@00000000 2026-12-01) "
                         "(2026-12-01)\n" % ("a" * 40)):
                with open(target, "a") as f:
                    f.write(more)
                self.assertEqual(run.not_the_scenario(where, FIRST["draft"]), refused, more)
                with open(target, "w") as f:
                    f.write(as_written)
            # A line pinned to code and citing nothing is one note_append writes; a head with a day that is none is not.
            pinned = ("- [decision] Retries follow code://example.test/juniper/webhooks/retry.py@%s #stated "
                      "(by:alice@00000000 2026-12-01) (2026-12-01)\n" % ("f70b2196e42f9d4929242d6da20b4a80449b0650"))
            with open(target, "a") as f:
                f.write(pinned)
                f.write("- [next] @effective[2027-01-01,) Tell support #stated (by:alice@00000000 2026-12-01) "
                        "src:[[Juniper sync 2026-12-01]] @2026-12-01 (2026-12-01)\n")
            self.assertIsNone(run.not_the_scenario(where, FIRST["draft"]))
            with open(target, "w") as f:
                f.write(re.sub(r"created: [0-9-]+", "created: 2026-99-99", as_written))
            self.assertEqual(run.not_the_scenario(where, FIRST["draft"]), refused)
            with open(target, "w") as f:
                f.write(as_written)
            # The guard reads the file and the write appends through the server: the two must be one revision.
            seen = {}
            self.assertIsNone(run.not_the_scenario(where, FIRST["draft"], seen=seen))
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                self.assertEqual(seen["checksum"], client.must("read", vault=NOTE[0], note=NOTE[1])["loc"]["checksum"])
                edited = record.as_draft(record.read_note(client, *NOTE))
                edited["decision"].update(SECOND["edit"]["decision"])
                args = argparse.Namespace(reason=[], said=None, on=None, write=True, model=None)
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    code = decision_record.preview(client, args, where, edited, None, {"checksum": "sha256:" + "0" * 64})
                self.assertEqual(code, 2)
                self.assertIn("--write was refused: decisions/juniper-launch.md is not as it was when the root was checked",
                              printed.getvalue())
            with open(target) as f:
                self.assertEqual(f.read(), as_written)
            # Words that are in two lines of one record find it, and so does a word only its follow-up has.
            for words in ("Thursday rollback", "rollback"):
                code, out = cli("show", "--find", words)
                self.assertEqual(code, 0, out)
                self.assertIn("Decision  Juniper goes out on Thursday", out)
            code, out = cli("show", "--find", SECOND["find"])
            self.assertEqual(code, 0, out)
            self.assertIn("Decision  Juniper goes out on Thursday", out)
            self.assertIn("Rejected  Juniper goes out on Wednesday", out)
            code, out = cli("show", "--note", NOTE[1], "--draft")
            self.assertEqual(code, 0, out)
            self.assertEqual(run.plain(json.loads(out)), run.plain(FIRST["draft"], FIRST["said"]))
            code, out = cli("show", "--find", SECOND["find"], "--json")
            self.assertEqual(code, 0, out)
            document = json.loads(out)
            self.assertEqual((document["holds_the_words"], [n["records_with_the_words"] for n in document["notes"]]), (True, [[1]]))
            code, out = cli("show", "--find", "Juniper Saturday", "--json")
            self.assertEqual((code, json.loads(out)["holds_the_words"]), (1, False))
            code, out = cli("show", "--find", "Juniper Thursday", "--draft")
            self.assertEqual(code, 0, out)
            self.assertEqual(run.plain(json.loads(out)), run.plain(FIRST["draft"], FIRST["said"]))
            code, out = cli("show", "--find", "Hawthorn budget")
            self.assertEqual((code, out), (1, "No decision record that person:alice > agent:codex reads holds all of those words.\n"))
            # The server answers words that nothing holds together with what is nearest. That is said, and is no find.
            code, out = cli("show", "--find", "Juniper Saturday")
            self.assertEqual(code, 1, out)
            self.assertTrue(out.startswith("No decision record that person:alice > agent:codex reads holds all of those words.\n"
                                           "The search came nearest in:\n"), out)
            self.assertIn("Decision  Juniper goes out on Thursday", out)
            code, out = cli("show", "--find", "Juniper Saturday", "--draft")
            self.assertEqual(code, 1, out)
            self.assertNotIn("\"decision\"", out)
        finally:
            shutil.rmtree(root)


@contextlib.contextmanager
def written():
    """A scenario root with the first record in it."""
    root = tempfile.mkdtemp(prefix="exograph-decision-record-test-")
    try:
        where = os.path.join(root, "r")
        run.seed(BINARY, where, SCENARIO)
        with run.session(BINARY, where, FIRST, may_write=True) as client:
            draft.write(client, draft.check(client, FIRST["draft"], FIRST["said"]))
        yield where
    finally:
        shutil.rmtree(root)


class Edits(unittest.TestCase):
    def test_a_later_option_and_follow_up_point_at_the_decision(self):
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            source = [{"title": "Juniper sync 2026-12-01", "at": "m1"}]
            edited["options"].append({"text": "Juniper goes out on Thursday in one region only", "sources": source})
            edited["next"].append({"text": "Tell support which day it is", "sources": source, "date": "2026-12-01"})
            checked = draft.check(client, edited)
            self.assertEqual(checked["problems"], [])
            self.assertEqual(checked["steps"], [["option-4", "next-2"]])
            self.assertEqual([i["points"] for i in checked["items"] if i["state"] == "new"], [["decision"], ["decision"]])
            draft.write(client, checked)
            found = record.read_note(client, *NOTE)
        rec = found["records"][0]
        self.assertEqual([p["now"][0]["words"] for p in rec["options"]],
                         ["Juniper goes out after the new year", "Juniper goes out on Thursday in one region only"])
        self.assertEqual([p["now"][0]["words"] for p in rec["next"]],
                         ["Rehearse the rollback with whoever is on call", "Tell support which day it is"])
        self.assertEqual((found["untied"], found["broken"]), ([], []))

    def test_a_correction_that_stopped_half_way_is_finished(self):
        with written() as where:
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                edited = record.as_draft(record.read_note(client, *NOTE))
                edited["decision"].update(SECOND["edit"]["decision"])
                edited["next"].append({"text": "Tell support it is Friday", "date": "2026-12-03",
                                       "sources": [{"title": "Juniper thread 2026-12-03", "at": "m1"}]})
                checked = draft.check(client, edited)
                self.assertEqual(checked["steps"], [["decision"], ["next-2"]])
                real, calls = client.call, []

                def fails_the_second(tool, **args):
                    calls.append(tool)
                    if calls.count("note_append") == 2:
                        return False, {"error": {"code": "internal", "message": "the disk is full"}}
                    return real(tool, **args)
                with mock.patch.object(client, "call", fails_the_second):
                    with self.assertRaisesRegex(record.Stop, "write 2 of 2 was refused: the disk is full. The 1 lines"):
                        draft.write(client, checked)
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                checked = draft.check(client, edited)       # the same draft: it still names the Thursday line
                self.assertEqual((checked["problems"], checked["steps"]), ([], [["next-2"]]))
                self.assertEqual(checked["missing"], ["option-1", "decision"])
                draft.write(client, checked)
                found = record.read_note(client, *NOTE)
            rec = found["records"][0]
            self.assertEqual([e["words"] for e in rec["decision"]["now"]], ["Juniper goes out on Friday"])
            self.assertEqual([p["now"][0]["words"] for p in rec["next"]],
                             ["Rehearse the rollback with whoever is on call", "Tell support it is Friday"])
            self.assertEqual(len([l for l in run.on_disk(where)["team/juniper/decisions/juniper-launch.md"].splitlines()
                                  if l.startswith("- [supersedes]")]), 1)
            self.assertEqual((found["untied"], found["broken"]), ([], []))

    def test_a_decision_and_its_reason_corrected_together_and_stopped_half_way(self):
        """The decision's correction is in and the reason's write failed. The same draft
        again writes the reason as the new decision's, and leaves the old reason alone.
        Once more, and there is nothing to write."""
        with written() as where:
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                edited = record.as_draft(record.read_note(client, *NOTE))
                edited["decision"].update(SECOND["edit"]["decision"])
                reason = next(r for r in edited["reasons"] if r["about"] == "decision")
                reason.pop("unsourced")
                reason.update(text="Everything else stays as it was", date="2026-12-03",
                              sources=[{"title": "Juniper thread 2026-12-03", "at": "m2"}])
                checked = draft.check(client, edited)
                self.assertEqual((checked["problems"], checked["steps"]), ([], [["decision"], ["reason-1"]]))
                real, calls = client.call, []

                def fails_the_second(tool, **args):
                    calls.append(tool)
                    if calls.count("note_append") == 2:
                        return False, {"error": {"code": "internal", "message": "the disk is full"}}
                    return real(tool, **args)
                with mock.patch.object(client, "call", fails_the_second):
                    with self.assertRaisesRegex(record.Stop, "write 2 of 2 was refused"):
                        draft.write(client, checked)
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                checked = draft.check(client, edited)
                self.assertEqual((checked["problems"], checked["steps"]), ([], [["reason-1"]]))
                item = next(i for i in checked["items"] if i["key"] == "reason-1")
                self.assertEqual((item["state"], item["points"]), ("new", ["decision"]))
                draft.write(client, checked)
                again = draft.check(client, edited)
                self.assertEqual((again["problems"], again["steps"], again["missing"]), ([], [], ["option-1"]))
                decision = record.read_note(client, *NOTE)["records"][0]["decision"]
            now, was = decision["now"][0], decision["was"][0]
            self.assertEqual([p["now"][0]["words"] for p in now["reasons"]], ["Everything else stays as it was"])
            self.assertEqual([(p["now"][0]["words"], p["was"]) for p in was["reasons"]],
                             [("Thursday is the first day the support lead is back", [])])
            text = run.on_disk(where)["team/juniper/decisions/juniper-launch.md"]
            self.assertEqual(len([l for l in text.splitlines() if l.startswith("- [supersedes]")]), 1)

    def test_two_decisions_with_the_same_reason(self):
        """A reason is in the note already only if a line with its words points at that very
        decision. The other decision's reason, word for word the same, is not it."""
        source = [{"title": "Juniper sync 2026-12-01", "at": "m4"}]
        drafts = [{"vault": "team/juniper", "note": "decisions/regions.md", "title": "Regions",
                   "decision": {"text": "Region %s goes %s" % pair, "sources": source, "date": "2026-12-01"},
                   "reasons": [{"text": "Support covers one region at a time", "sources": source, "date": "2026-12-01"}]}
                  for pair in (("A", "first"), ("B", "second"))]
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            for a_draft in drafts:
                draft.write(client, draft.check(client, a_draft))
            for a_draft in drafts:
                again = draft.check(client, a_draft)
                self.assertEqual((again["problems"], again["steps"], again["missing"]), ([], [], []))
            found = record.read_note(client, "team/juniper", "decisions/regions.md")
            self.assertEqual([len(r["decision"]["now"][0]["reasons"]) for r in found["records"]], [1, 1])
            self.assertEqual(len([l for l in run.on_disk(where)["team/juniper/decisions/regions.md"].splitlines()
                                  if l.startswith("- [reason]")]), 2)

    def test_a_stated_reason_with_nothing_behind_it(self):
        """A line written by hand may say `stated` and rest on nothing (contract 4.2 keeps
        such a line). It is shown, and it is not the reason."""
        with written() as where:
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, *NOTE)
            wednesday = found["records"][0]["rejected"][0]["now"][0]
            self.assertEqual(wednesday["words"], "Juniper goes out on Wednesday")
            with open(os.path.join(where, "vaults", NOTE[0], NOTE[1]), "a") as f:
                f.write("- [reason] Finance required it [[Juniper launch#^%s]] #stated (2026-12-01)\n" % wednesday["line_id"])
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, *NOTE)
                entry = found["records"][0]["rejected"][0]["now"][0]
                self.assertEqual((entry["reasons"], [p["now"][0]["words"] for p in entry["unbacked"]]), ([], ["Finance required it"]))
                text = record.render(found).split("Rejected  Juniper goes out on Wednesday")[1].split("Rejected")[0]
                self.assertIn("reason  not recorded", text)
                self.assertIn("not taken as the reason: Finance required it", text)
                self.assertIn("stated, and not borne out: it cites no message", text)
                self.assertEqual([r for r in record.as_draft(found).get("reasons", []) if r["about"] == "option-1"], [])
                self.assertEqual(draft.check(client, record.as_draft(found))["missing"], ["option-1"])

    def test_a_stated_reason_that_its_source_does_not_say(self):
        """A reason written by hand may say `stated` and cite a real source that says
        nothing of the kind. A new line like it would be refused. Read, it is shown, and
        is not the reason; and a draft cannot list it as one."""
        with written() as where:
            with run.session(BINARY, where, FIRST) as client:
                wednesday = record.read_note(client, *NOTE)["records"][0]["rejected"][0]["now"][0]
            with open(os.path.join(where, "vaults", NOTE[0], NOTE[1]), "a") as f:
                for words, place in (("Finance required it", "m3"), ("Finance asked for it", "m999"), ("Not Wednesday", "m3")):
                    f.write("- [reason] %s [[Juniper launch#^%s]] #stated src:[[Juniper sync 2026-12-01]] @%s (2026-12-01)\n"
                            % (words, wednesday["line_id"], place))
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, *NOTE)
                entry = found["records"][0]["rejected"][0]["now"][0]
                self.assertEqual([p["now"][0]["words"] for p in entry["reasons"]], ["Not Wednesday"])
                self.assertEqual([(p["now"][0]["words"], p["now"][0]["lacks"]) for p in entry["unbacked"]], [
                    ("Finance required it", "Juniper sync 2026-12-01 m3 does not say it"),
                    ("Finance asked for it", "Juniper sync 2026-12-01 m999 is no message to look up")])
                outline = record.outline(found)["records"][0]["rejected"][0]["now"][0]
                self.assertEqual(outline["unbacked"][0]["now"][0]["not_borne_out"], "Juniper sync 2026-12-01 m3 does not say it")
                exported = record.as_draft(found)
                self.assertEqual([r["text"] for r in exported["reasons"] if r["about"] == "option-1"], ["Not Wednesday"])
                listed = copy.deepcopy(exported)
                bare = entry["unbacked"][0]["now"][0]
                listed["reasons"].append({"about": "option-1", "line": "^" + bare["line_id"]})
                self.assertEqual([p["problem"] for p in draft.check(client, listed)["problems"]], [
                    "^%s says it is stated, and is not borne out: Juniper sync 2026-12-01 m3 does not say it" % bare["line_id"]])
            # Replaced by a line its source does say, the made-up one is history, and still marked.
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                found = record.read_note(client, *NOTE)
                client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=[
                    {"category": "supersedes", "text": "Not Wednesday, please [[Juniper launch#^%s]]" % bare["line_id"],
                     "provenance": "stated", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m3"}]}])
                found = record.read_note(client, *NOTE)
                part = next(p for p in found["records"][0]["rejected"][0]["now"][0]["reasons"]
                            if p["now"][0]["words"] == "Not Wednesday, please")
                self.assertEqual([(e["words"], e["lacks"]) for e in part["was"]],
                                 [("Finance required it", "Juniper sync 2026-12-01 m3 does not say it")])
                self.assertEqual(record.outline_part(part)["was"][0]["not_borne_out"], "Juniper sync 2026-12-01 m3 does not say it")
                before = record.render(found).split("before    Finance required it")[1].split("\n")
                self.assertEqual(before[3].strip(), "stated, and not borne out: Juniper sync 2026-12-01 m3 does not say it")

    def test_a_stated_reason_that_cites_a_derived_note(self):
        """A derived note is someone's reading. Its words bear out nothing, numbered or not."""
        with written() as where:
            with run.session(BINARY, where, FIRST) as client:
                wednesday = record.read_note(client, *NOTE)["records"][0]["rejected"][0]["now"][0]
            with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "budget.md"), "w") as f:
                f.write("---\ntitle: Budget discussion\ntype: note\n---\n# Budget discussion\n\nm1 Alice: Finance required it.\n")
            with open(os.path.join(where, "vaults", NOTE[0], NOTE[1]), "a") as f:
                f.write("- [reason] Finance required it [[Juniper launch#^%s]] #stated src:[[Budget discussion]] @m1 (2026-12-01)\n"
                        % wednesday["line_id"])
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, *NOTE)
                entry = found["records"][0]["rejected"][0]["now"][0]
                self.assertEqual(entry["reasons"], [])
                self.assertIn(entry["unbacked"][0]["now"][0]["lacks"], (
                    "Budget discussion is a derived note, not a source", "Budget discussion is no source here"))
                self.assertEqual([r for r in record.as_draft(found).get("reasons", []) if r["about"] == "option-1"], [])

    def test_a_reason_replaced_by_two_lines_that_nothing_bears_out(self):
        """Two latest versions are a fork, whatever a reader makes of each."""
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            reason = found["records"][0]["decision"]["now"][0]["reasons"][0]["now"][0]
            client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=[
                {"category": "supersedes", "text": "%s [[Juniper launch#^%s]]" % (words, reason["line_id"]),
                 "provenance": "stated", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m4"}]}
                for words in ("Finance required it", "Legal required it")])
            found = record.read_note(client, *NOTE)
            entry = found["records"][0]["decision"]["now"][0]
            self.assertEqual((entry["reasons"], [len(p["now"]) for p in entry["unbacked"]]), ([], [2]))
            with self.assertRaisesRegex(record.Stop, "a reason: 2 lines hold at once"):
                record.as_draft(found)

    def test_a_reason_with_only_its_date_changed_stays_with_its_line(self):
        """An option is said again in other words, and its reason keeps its words and gets
        another date. The reason is corrected where it is. It was given for the old line."""
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            option = next(o for o in edited["options"] if o["text"] == "Juniper goes out one region after another")
            option["text"] = "Juniper goes out region by region"
            reason = next(r for r in edited["reasons"] if r["about"] == option["key"])
            reason["date"] = "2026-12-03"
            checked = draft.check(client, edited)
            self.assertEqual(checked["problems"], [])
            item = next(i for i in checked["items"] if i["role"] == "reason" and i["about"] == option["key"])
            self.assertEqual((item["state"], item["points"]), ("replace", []))
            self.assertEqual(checked["missing"], ["option-1", option["key"]])
            draft.write(client, checked)
            part = next(p for p in record.read_note(client, *NOTE)["records"][0]["rejected"]
                        if p["now"][0]["words"] == "Juniper goes out region by region")
            self.assertEqual(part["now"][0]["reasons"], [])
            self.assertEqual([[(e["words"], e["date"]) for e in r["now"]] for r in part["was"][0]["reasons"]],
                             [[("Support covers one region at a time", "2026-12-03")]])

    def test_a_reason_with_a_stop_added_is_not_given_again(self):
        """The decision is changed, and its reason is handed back with a full stop and another
        case. Those are the old words: nobody gave them for the new decision."""
        with written() as where:
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                found = record.read_note(client, *NOTE)
                option = found["records"][0]["rejected"][1]["now"][0]
                edited = record.as_draft(found)
                part = next(o for o in edited["options"] if o["line"] == "^" + option["line_id"])
                part["text"] = "Juniper goes out region by region"
                reason = next(r for r in edited["reasons"] if r["about"] == part["key"])
                reason["text"] = "support covers one region at a time."
                checked = draft.check(client, edited)
                self.assertEqual(checked["problems"], [])
                item = next(i for i in checked["items"] if i["role"] == "reason" and i["about"] == part["key"])
                self.assertEqual((item["state"], item["points"]), ("replace", []))
                self.assertIn(part["key"], checked["missing"])
                # Given again on purpose, as a part with no line, it is the new line's reason.
                del reason["line"]
                checked = draft.check(client, edited)
                item = next(i for i in checked["items"] if i["role"] == "reason" and i["about"] == part["key"])
                self.assertEqual((checked["problems"], item["state"], item["points"]), ([], "new", [part["key"]]))
                self.assertNotIn(part["key"], checked["missing"])

    def test_a_guess_beside_a_line_that_is_replaced(self):
        """The preview says which guess stands beside a line with no reason. A guess about
        the line as it was is not about the line that replaces it."""
        with written() as where, run.session(BINARY, where, SECOND) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            edited["options"][0]["text"] = "Juniper does not go out midweek"
            text = draft.render(draft.check(client, edited))
            self.assertIn("  turning down 'Juniper does not go out midweek' (a reason given for the line it replaces "
                          "stays with that line)\n", text)
            self.assertNotIn("guess-1 is written as a guess", text)
            # Unchanged, the guess stands beside the line it is about.
            self.assertIn("(guess-1 is written as a guess, not as the reason)",
                          draft.render(draft.check(client, record.as_draft(record.read_note(client, *NOTE)))))
        # The correction written, and the same draft previewed again: the guess is still about Wednesday.
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            edited["options"][0]["text"] = "Juniper does not go out midweek"
            draft.write(client, draft.check(client, edited))
            again = draft.check(client, edited)
            self.assertEqual((again["problems"], again["steps"], again["guessed"]), ([], [], {}))
            text = draft.render(again)
            self.assertIn("  turning down 'Juniper does not go out midweek'\n", text)
            self.assertNotIn("guess-1", text.split("No reason is recorded")[1])
            shown = record.render(record.read_note(client, *NOTE))
            self.assertLess(shown.index("Juniper goes out on Wednesday"), shown.index("The gateway certificates renew"))

    def test_a_text_that_holds_the_word_for_a_period_is_refused_as_the_server_refuses_it(self):
        """The server takes no text with @effective in it, wherever it stands and whatever
        follows. The preview says so first, so the guard never meets such a line."""
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            for text in ("Notify release@effective.example", "Hold it @effective:2027-01-01 for now", "@effective at the start"):
                found = record.read_note(client, *NOTE)
                a_draft = record.as_draft(found)
                a_draft["next"].append({"text": text, "sources": [{"title": "Juniper sync 2026-12-01", "at": "m5"}]})
                problem, = draft.check(client, a_draft)["problems"]
                self.assertEqual((problem["part"], problem["problem"]), (
                    "next-2", "the text holds @effective, which the server takes from the fields of a call and from no text"))
                ok, body = client.call("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"],
                                       observations=[{"category": "next", "provenance": "stated", "text": text,
                                                      "sources": [{"title": "Juniper sync 2026-12-01", "at": "m5"}]}])
                self.assertEqual((ok, body["error"]["code"]), (False, "invalid_line"), body)
                self.assertIn("@effective", body["error"]["message"])
            # A pointer is part of the text the server receives, and names the note by its title. A
            # note may be titled so; no line can then point into it, and the preview says so
            # before the question and the options are written without their decision.
            title = "Notify release@effective.example"
            a_draft = dict(copy.deepcopy(FIRST["draft"]), note="decisions/mail.md", title=title)
            checked = draft.check(client, a_draft)
            self.assertEqual({p["problem"] for p in checked["problems"]},
                             {"a pointer of this line would hold @effective, from the note's title %r" % title})
            self.assertEqual([p["part"] for p in checked["problems"]],
                             [i["key"] for i in checked["items"] if i["points"]])
            self.assertIn("decision", [p["part"] for p in checked["problems"]])
            made = client.must("note_append", vault=NOTE[0], note="decisions/mail.md", title=title, type="decision",
                               observations=[{"category": "question", "provenance": "stated", "text": "Which day?",
                                              "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]}])
            ok, body = client.call("note_append", vault=NOTE[0], note="decisions/mail.md", expected_checksum=made["checksum"],
                                   observations=[{"category": "decision", "provenance": "stated",
                                                  "text": "Thursday [[%s#^%s]]" % (title, made["written"][0]["line_id"]),
                                                  "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}]}])
            self.assertEqual((ok, body["error"]["code"]), (False, "invalid_line"), body)
            self.assertIn("@effective", body["error"]["message"])

    def test_days_that_are_no_days_are_refused_before_anything_is_written(self):
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            edited["decision"].update(text="Juniper goes out on Friday", date="2026-02-29",
                                      sources=[{"title": "Juniper thread 2026-12-03", "at": "2026-12-32"}],
                                      effective_from="2027-13-01")
            self.assertEqual([p["problem"] for p in draft.check(client, edited)["problems"]], [
                "the period '2027-13-01' to None is not one a line can hold for",
                "the date '2026-02-29' is no day of the calendar",
                "the place '2026-12-32' is not a message (m4), a day (2026-12-01) or a page (p.12)"])
            # The server says the same of each, so nothing of such a draft could be half written.
            for more, field in (({"date": "2026-02-29"}, "date"), ({"effective_from": "2027-13-01"}, "effective_from"),
                                ({"sources": [{"title": "Juniper thread 2026-12-03", "at": "2026-12-32"}]}, "at")):
                obs = dict({"category": "next", "provenance": "stated", "text": "Tell support",
                            "sources": [{"title": "Juniper thread 2026-12-03", "at": "m1"}]}, **more)
                ok, body = client.call("note_append", vault=NOTE[0], note=NOTE[1], observations=[obs])
                self.assertEqual((ok, body["error"]["code"]), (False, "invalid_line"), body)
                self.assertIn(field, body["error"]["message"])

    def test_a_reason_whose_message_is_gone_is_refused_and_said(self):
        """A line left as it is, citing what is gone, is said and not refused. A stated
        reason is the exception: it is no longer borne out, so a draft that lists it is
        refused, and says what is gone. Exported again, the record does not offer it."""
        with written() as where:
            path = os.path.join(where, "vaults", "team", "juniper", "sources", "meetings", "juniper-sync-2026-12-01.md")
            with run.session(BINARY, where, SECOND) as client:
                saved = record.as_draft(record.read_note(client, *NOTE))
            with open(path) as f:
                text = f.read()
            with open(path, "w") as f:
                f.write("".join(l for l in text.splitlines(True) if not l.startswith("m4 ")))
            run.sync(BINARY, where)
            with run.session(BINARY, where, SECOND) as client:
                checked = draft.check(client, saved)
                reason = next(r for r in saved["reasons"] if r["about"] == "option-2")
                self.assertEqual([(p["part"], p["problem"]) for p in checked["problems"]], [
                    ("reason-2", "%s says it is stated, and is not borne out: Juniper sync 2026-12-01 m4 is no message to look up"
                     % reason["line"])])
                shown = draft.render(checked)
                self.assertIn("In the note already, with a reference to look at again:\n", shown)
                for key in ("option-2", "reason-2"):
                    self.assertRegex(shown, "  %s: line \\d+ cites Juniper sync 2026-12-01 m4, a message Juniper sync 2026-12-01 "
                                            "does not have" % key)
                again = record.as_draft(record.read_note(client, *NOTE))
                self.assertEqual([r["about"] for r in again["reasons"]], ["decision"])
                self.assertEqual(draft.check(client, again)["problems"], [])

    def test_a_correction_written_in_another_note_is_no_replay(self):
        """A draft changes Thursday to Friday. Meanwhile that very correction was written in
        another note. It is not taken for this draft's own, written already: a follow-up
        would then point at Friday's id under this note's title, where no such line is."""
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            thursday = found["records"][0]["decision"]["now"][0]
            edited, edit = record.as_draft(found), SECOND["edit"]["decision"]
            edited["decision"].update(edit)
            edited.setdefault("next", []).append({"text": "Tell support about Friday", "sources": edit["sources"]})
            self.assertEqual(draft.check(client, edited)["problems"], [])
            client.must("note_append", vault=NOTE[0], note="decisions/elsewhere.md", title="Elsewhere", type="decision",
                        observations=[{"category": "supersedes", "provenance": "stated", "sources": edit["sources"],
                                       "date": edit["date"], "text": "%s [[Juniper launch#^%s]]" % (edit["text"], thursday["line_id"])}])
            checked = draft.check(client, edited)
            problem = next(p for p in checked["problems"] if p["part"] == "decision")
            self.assertEqual(problem["problem"], "^%s has been replaced since this draft was made, in another note" % thursday["line_id"])
            self.assertRegex(problem["fix"], r"It was replaced by: \^[0-9a-f]{12} \(decisions/elsewhere.md line \d+\) Juniper goes out "
                                             r"on Friday\. A draft holds the lines of one note")
            with self.assertRaises(record.Stop):
                draft.write(client, checked)

    def test_the_user_corrects_a_reason_they_gave(self):
        """Alice gave the reason for Thursday, and now gives another. In the draft her reason
        cannot be reworded: the words are hers to give. Given with --reason for that
        reason's key, they replace it, and the first reason is history."""
        words = "Thursday falls in the maintenance window"
        said = [{"about": "reason-1", "text": words, "where": "call with Alice, 2026-12-04", "date": "2026-12-04"}]
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            exported = record.as_draft(found)
            old = found["records"][0]["decision"]["now"][0]["reasons"][0]["now"][0]
            self.assertEqual((exported["reasons"][0]["line"], exported["reasons"][0]["unsourced"]),
                             ("^" + old["line_id"], "call with Alice, 2026-12-02"))
            edited = copy.deepcopy(exported)
            edited["reasons"][0]["text"] = words
            problem, = draft.check(client, edited)["problems"]
            self.assertEqual((problem["part"], problem["fix"]), (
                "reason-1", "To correct this reason, leave the part as it was exported and pass the words whoever decided "
                            "gives now: --reason reason-1=\"...\" --said \"where and when\"."))
            checked = draft.check(client, exported, said)
            item, = [i for i in checked["items"] if i["direct"]]
            self.assertEqual((checked["problems"], item["state"], item["there"]["line_id"], checked["steps"], checked["missing"]),
                             ([], "replace", old["line_id"], [["said-1"]], FIRST["unknown_after_asking"]))
            self.assertNotIn("reason-1", [i["key"] for i in checked["items"]])
            planned = draft.as_written(draft.observation(item, {}, "Juniper launch"), "agent:codex")
            self.assertEqual(planned, "- [supersedes] %s [[Juniper launch#^%s]] #stated (by:codex) (unsourced - owner fiat, "
                                      "call with Alice, 2026-12-04) (2026-12-04)" % (words, old["line_id"]))
            shown = draft.render(checked)
            self.assertIn("  " + planned + "\n      replaces line %d: Thursday is the first day the support lead is back"
                          "\n      the user's own words, given to this tool directly" % old["line"], shown)
            draft.write(client, checked)
            self.assertEqual(run.unstamped(run.on_disk(where)["team/juniper/decisions/juniper-launch.md"]).splitlines()[-1], planned)
            now = record.read_note(client, *NOTE)
            decision = now["records"][0]["decision"]["now"][0]
            self.assertEqual([([e["words"] for e in p["now"]], [e["words"] for e in p["was"]]) for p in decision["reasons"]],
                             [([words], ["Thursday is the first day the support lead is back"])])
            self.assertEqual((decision["guesses"], decision["unbacked"]), ([], []))
            # The same input again plans nothing, and the record exported again carries the new words.
            again = draft.check(client, exported, said)
            self.assertEqual((again["problems"], again["steps"]), ([], []))
            self.assertEqual([(r["about"], r["text"]) for r in record.as_draft(now)["reasons"]][0], ("decision", words))
            # A reason that is only in the draft has nothing to correct, and --reason for a guess names no reason.
            fresh = copy.deepcopy(record.as_draft(now))
            fresh["reasons"].append({"about": "option-1", "text": "not Wednesday", "quote": "not Wednesday",
                                     "sources": [{"title": "Juniper sync 2026-12-01", "at": "m3"}]})
            found = [(p["part"], p["problem"]) for p in draft.check(client, fresh, [dict(said[0], about="reason-3")])["problems"]]
            self.assertIn(("said-1", "reason-3 is not a line of the note, so there is nothing of it to correct"), found)
            found = [(p["part"], p["problem"]) for p in draft.check(client, fresh, [dict(said[0], about="guess-1")])["problems"]]
            self.assertEqual(found, [("said-1", "\"about\": 'guess-1' names no part that a reason can belong to")])

    def test_a_reason_said_again_holds_for_the_same_period(self):
        """A reason that holds for a period of its own is corrected by the user. The words
        change; the period is the first reason's, with or without an end, unless the
        draft changes the period too."""
        bounded, open_ended = ("2027-01-01", "2027-03-01"), ("2027-01-01", None)
        marks = {bounded: "@effective[2027-01-01,2027-03-01)", open_ended: "@effective:2027-01-01",
                 ("2027-01-01", "2027-04-01"): "@effective[2027-01-01,2027-04-01)"}
        for period, form, want in ((bounded, "exported", bounded), (bounded, "line alone", bounded),
                                   (open_ended, "exported", open_ended), (open_ended, "line alone", open_ended),
                                   (bounded, "period changed", ("2027-01-01", "2027-04-01"))):
            with self.subTest(period=period, form=form), written() as where, \
                    run.session(BINARY, where, FIRST, may_write=True) as client:
                found = record.read_note(client, *NOTE)
                wednesday = found["records"][0]["rejected"][0]["now"][0]
                obs = {"category": "reason", "provenance": "stated", "unsourced": "call with Alice, 2026-12-02",
                       "text": "Wednesday is release day [[Juniper launch#^%s]]" % wednesday["line_id"],
                       "effective_from": period[0], **({"effective_to": period[1]} if period[1] else {})}
                made = client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"],
                                   observations=[obs])["written"][0]
                a_draft = record.as_draft(record.read_note(client, *NOTE))
                number = next(n for n, r in enumerate(a_draft["reasons"], 1) if r["line"] == "^" + made["line_id"])
                part = a_draft["reasons"][number - 1]
                self.assertEqual((part["effective_from"], part.get("effective_to")), period)
                if form == "line alone":
                    a_draft["reasons"][number - 1] = {"line": part["line"], "about": part["about"]}
                elif form == "period changed":
                    part["effective_to"] = want[1]
                said = [{"about": "reason-%d" % number, "text": "Support is not there on Wednesdays",
                         "where": "call with Alice, 2026-12-04", "date": "2026-12-04"}]
                checked = draft.check(client, a_draft, said)
                item, = [i for i in checked["items"] if i["direct"]]
                self.assertEqual((checked["problems"], item["state"], tuple(item["effective"])), ([], "replace", want))
                planned = draft.as_written(draft.observation(item, {}, "Juniper launch"), "agent:codex")
                self.assertEqual(planned, "- [supersedes] %s Support is not there on Wednesdays [[Juniper launch#^%s]] #stated "
                                          "(by:codex) (unsourced - owner fiat, call with Alice, 2026-12-04) (2026-12-04)"
                                          % (marks[want], made["line_id"]))
                draft.write(client, checked)
                self.assertEqual(run.unstamped(run.on_disk(where)["team/juniper/decisions/juniper-launch.md"]).splitlines()[-1], planned)
                reason, = record.read_note(client, *NOTE)["records"][0]["rejected"][0]["now"][0]["reasons"]
                self.assertEqual([(e["words"], tuple(e["effective"]), e["valid"].get("from"), e["valid"].get("to")) for e in reason["now"]],
                                 [("Support is not there on Wednesdays", want, want[0], want[1])])
                self.assertEqual([e["words"] for e in reason["was"]], ["Wednesday is release day"])
                again = draft.check(client, a_draft, said)      # the same draft and input again: nothing to write
                self.assertEqual((again["problems"], again["steps"]), ([], []))

    def test_a_message_number_that_two_messages_have(self):
        """A citation of a number that two messages of a source have names neither."""
        with written() as where:
            path = os.path.join(where, "vaults", "team", "juniper", "sources", "meetings", "juniper-sync-2026-12-01.md")
            with open(path, "a") as f:
                f.write("m4 Alice: support covers one region at a time, said again.\n")
            run.sync(BINARY, where)
            with run.session(BINARY, where, SECOND) as client:
                found = record.read_note(client, *NOTE)
                shown = record.render(found)
                self.assertIn("cites Juniper sync 2026-12-01 m4: MORE THAN ONE MESSAGE HAS THIS NUMBER", shown)
                self.assertIn("stated, and not borne out: Juniper sync 2026-12-01 m4 is the number of more than one message", shown)
                a_draft = {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                           "decision": {"text": "Go region by region", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m4"}]}}
                problem, = draft.check(client, a_draft)["problems"]
                self.assertEqual((problem["part"], problem["problem"]),
                                 ("decision", "Juniper sync 2026-12-01 has more than one message numbered m4"))
                # The preview of the record as it is says the same of the lines it leaves alone: not that m4 is gone.
                exported = record.as_draft(found)
                self.assertEqual([r["about"] for r in exported["reasons"]], ["decision"])
                checked = draft.check(client, exported)
                self.assertEqual((checked["problems"], checked["stale"]), ([], [
                    "option-2: line 14 cites Juniper sync 2026-12-01 m4, a number that more than one message of "
                    "Juniper sync 2026-12-01 has"]))
                self.assertIn(checked["stale"][0], draft.render(checked))

    def test_a_message_that_is_gone_from_its_source(self):
        """The source is there and the message a line cites is not. The citation is marked,
        and a draft that leaves the line as it is says so and is not refused."""
        with written() as where:
            path = os.path.join(where, "vaults", "team", "juniper", "sources", "meetings", "juniper-sync-2026-12-01.md")
            with open(path) as f:
                text = f.read()
            with open(path, "w") as f:
                f.write("".join(l for l in text.splitlines(True) if not l.startswith("m5 ")))
            run.sync(BINARY, where)
            with run.session(BINARY, where, SECOND) as client:
                found = record.read_note(client, *NOTE)
                self.assertIn("cites Juniper sync 2026-12-01 m5: NO SUCH MESSAGE", record.render(found))
                self.assertEqual(record.outline(found)["records"][0]["next"][0]["now"][0]["cites"],
                                 ["Juniper sync 2026-12-01 m5: NO SUCH MESSAGE"])
                checked = draft.check(client, record.as_draft(found))
                self.assertEqual((checked["problems"], checked["stale"]), (
                    [], ["next-1: line 19 cites Juniper sync 2026-12-01 m5, a message Juniper sync 2026-12-01 does not have"]))
        self.assertEqual(record.citation({"target": "Notes", "at": "m1", "resolved": True, "source": False, "says": "x"}),
                         "Notes m1: A DERIVED NOTE, NOT A SOURCE")
        self.assertEqual(record.citation({"target": "Report", "at": "p.12", "resolved": True, "source": True, "says": None}), "Report p.12")

    def test_a_record_with_history_in_another_note_is_no_draft(self):
        with written() as where:
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                found = record.read_note(client, *NOTE)
                option = found["records"][0]["options"][0]["now"][0]
                made = client.must("note_append", vault=NOTE[0], note="decisions/elsewhere.md", title="Elsewhere", type="decision",
                                   observations=[{"category": "supersedes", "provenance": "stated",
                                                  "text": "Juniper goes out in January [[Juniper launch#^%s]]" % option["line_id"],
                                                  "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]}])
                found = record.read_note(client, *NOTE)
                client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"],
                            observations=[{"category": "supersedes", "provenance": "stated",
                                           "text": "Juniper goes out in the new year [[Elsewhere#^%s]]" % made["written"][0]["line_id"],
                                           "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]}])
                found = record.read_note(client, *NOTE)
                part = found["records"][0]["options"][0]
                self.assertEqual(([e["note"] for e in part["now"]], [e["note"] for e in part["was"]]),
                                 ([NOTE[1]], [NOTE[1], "decisions/elsewhere.md"]))
                with self.assertRaisesRegex(record.Stop, r"an earlier line of this record, or a reason given for one, is in "
                                                         r"another note \(decisions/elsewhere.md line \d+\)"):
                    record.as_draft(found)

    def test_a_reason_in_another_note_for_a_line_since_replaced_is_no_draft(self):
        """Thursday's reason is filed in another note, and Thursday is then corrected to
        Friday. The reason is no earlier line and no part of what is exported: the record
        still has a line elsewhere."""
        with written() as where:
            with run.session(BINARY, where, SECOND, may_write=True) as client:
                found = record.read_note(client, *NOTE)
                decision = found["records"][0]["decision"]["now"][0]
                client.must("note_append", vault=NOTE[0], note="decisions/reasons.md", title="Reasons", type="decision",
                            observations=[{"category": "reason", "provenance": "stated",
                                           "text": "Thursday or later [[Juniper launch#^%s]]" % decision["line_id"],
                                           "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}]}])
                edited = record.as_draft(found)
                edited["decision"].update(SECOND["edit"]["decision"])
                draft.write(client, draft.check(client, edited))
                found = record.read_note(client, *NOTE)
                was = found["records"][0]["decision"]["was"][0]
                self.assertIn("decisions/reasons.md", [e["note"] for name in ("reasons", "unbacked") for p in was[name] for e in p["now"]])
                with self.assertRaisesRegex(record.Stop, r"or a reason given for one, is in another note \(decisions/reasons.md line \d+\)"):
                    record.as_draft(found)

    def test_two_lines_that_differ_only_by_a_date_left_out(self):
        """A line with no date is written with today's. Beside one that gives today's date it is the same line."""
        today = "2026-12-23"
        source = [{"title": "Juniper sync 2026-12-01", "at": "m3"}]
        a_draft = {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                   "options": [{"key": "one", "text": "Wednesday", "sources": source, "date": today},
                               {"key": "two", "text": "Wednesday", "sources": source}],
                   "decision": {"text": "Thursday", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}]}}
        real = record.Memory
        with written() as where, run.session(BINARY, where, FIRST) as client:
            with mock.patch.object(record, "Memory", lambda client: real(client, today)):
                found = draft.check(client, a_draft)["problems"]
            self.assertEqual([(p["part"], p["problem"]) for p in found], [("two", "one and two would be one and the same line")])

    def test_a_reason_turned_into_a_guess_is_no_reason(self):
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            reason = next(r for r in edited["reasons"] if r["about"] == "option-2")
            edited["reasons"].remove(reason)
            edited["guesses"].append(dict(reason, provenance="inferred"))
            checked = draft.check(client, edited)
            self.assertEqual((checked["problems"], checked["missing"]), ([], ["option-1", "option-2"]))
            self.assertIn("turning down 'Juniper goes out one region after another' (guess-2 is written as a guess, "
                          "not as the reason)", draft.render(checked))
            draft.write(client, checked)
            found = record.read_note(client, *NOTE)
            regions = found["records"][0]["rejected"][1]["now"][0]
            self.assertEqual((regions["reasons"], len(regions["guesses"])), ([], 1))
            self.assertEqual(draft.check(client, record.as_draft(found))["missing"], ["option-1", "option-2"])

    def test_the_same_words_in_another_record(self):
        """Identical lines share an id, so a part found by its words alone may be another
        record's line. It is then refused, with how to say which is meant."""
        def a_draft(question, decision="Thursday", at="m2", title="Juniper sync 2026-12-01"):
            return {"vault": "team/juniper", "note": "decisions/ships.md", "title": "Ships",
                    "question": {"text": question, "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}], "date": "2026-12-01"},
                    "decision": {"text": decision, "sources": [{"title": title, "at": at}], "date": "2026-12-01"}}
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            draft.write(client, draft.check(client, a_draft("When does Juniper ship?")))
            again = draft.check(client, a_draft("When does Juniper ship?"))
            self.assertEqual((again["problems"], again["steps"]), ([], []))
            found = record.read_note(client, "team/juniper", "decisions/ships.md")
            decision = found["records"][0]["decision"]["now"][0]
            other = draft.check(client, a_draft("When does Spruce ship?"))
            self.assertEqual([(p["part"], p["problem"]) for p in other["problems"]], [
                ("decision", "line 13 of decisions/ships.md says this already, as the decision of a record without question")])
            self.assertIn("\"line\": \"^%s\"" % decision["line_id"], other["problems"][0]["fix"])
            # A new decision does not take the other record's question either.
            third = draft.check(client, a_draft("When does Juniper ship?", "Friday", "m1", "Juniper thread 2026-12-03"))
            self.assertEqual([(p["part"], p["problem"]) for p in third["problems"]], [
                ("question", "line 12 of decisions/ships.md says this already, in the record of another decision: Thursday")])
            # Said in words of its own, the second record is a second record.
            draft.write(client, draft.check(client, a_draft("When does Spruce ship?", "Spruce ships on Thursday")))
            found = record.read_note(client, "team/juniper", "decisions/ships.md")
            self.assertEqual([[p["now"][0]["words"] for p in r["question"]] for r in found["records"]],
                             [["When does Juniper ship?"], ["When does Spruce ship?"]])

    def test_a_path_that_is_only_another_notes_title(self):
        """`read` takes a title where no path fits. A draft for a path means that path."""
        with written() as where:
            with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "old.md"), "w") as f:
                f.write("---\ntitle: decisions/new.md\ntype: decision\n---\n# decisions/new.md\n\n## Observations\n\n"
                        "- [decision] Old #stated (by:alice 2026-12-01) src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)\n")
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                self.assertEqual(client.must("read", vault="team/juniper", note="decisions/new.md")["loc"]["note"], "decisions/old.md")
                checked = draft.check(client, {"vault": "team/juniper", "note": "decisions/new.md", "decision": {
                    "text": "Thursday", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}]}})
                self.assertEqual([(p["part"], p["problem"]) for p in checked["problems"]], [
                    ("note", "team/juniper has no note at decisions/new.md: that is the title of decisions/old.md")])

    def test_a_line_that_holds_for_a_period_keeps_it_when_corrected(self):
        """A line may say from when it holds (`@effective`, 4.2). A draft carries that, and
        the line that replaces it holds from the same day unless the draft changes it."""
        with written() as where:
            with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "later.md"), "w") as f:
                f.write("---\ntitle: Later\ntype: decision\n---\n# Later\n\n## Observations\n\n"
                        "- [decision] @effective:2027-01-01 Launch on Fridy #stated (by:alice 2026-12-01) "
                        "src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)\n")
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                found = record.read_note(client, "team/juniper", "decisions/later.md", today="2026-12-23")
                exported = record.as_draft(found)
                self.assertEqual(exported["decision"]["effective_from"], "2027-01-01")
                self.assertNotIn("effective_to", exported["decision"])
                self.assertEqual(draft.check(client, exported)["steps"], [])
                exported["decision"]["text"] = "Launch on Friday"
                wrong = copy.deepcopy(exported)
                wrong["decision"]["effective_to"] = "2026-06"
                self.assertEqual([p["problem"] for p in draft.check(client, wrong)["problems"]],
                                 ["the period '2027-01-01' to '2026-06' is not one a line can hold for"])
                checked = draft.check(client, exported)
                self.assertEqual(checked["problems"], [])
                item = next(i for i in checked["items"] if i["key"] == "decision")
                planned = draft.as_written(draft.observation(item, {}, "Later"), "agent:codex")
                self.assertTrue(planned.startswith("- [supersedes] @effective:2027-01-01 Launch on Friday [[Later#^"), planned)
                draft.write(client, checked)
                line = run.unstamped(run.on_disk(where)["team/juniper/decisions/later.md"]).splitlines()[-1]
                self.assertEqual(line, planned)
                now = record.read_note(client, "team/juniper", "decisions/later.md", today="2026-12-23")["records"][0]["decision"]["now"][0]
                self.assertEqual((now["words"], now["valid"].get("from"), now["effect"]),
                                 ("Launch on Friday", "2027-01-01", "not in effect before 2027-01-01"))
                # A period with an end is written as one.
                item = dict(item, effective=["2026-06-10", "2026-07-27"])
                self.assertIn("] @effective[2026-06-10,2026-07-27) Launch", draft.as_written(draft.observation(item, {}, "Later"), "agent:codex"))
            # The other two forms of 4.2, read from a file: a period with no end in brackets, and one with an end.
            for form, period in (("@effective[2027-01-01,)", ["2027-01-01", None]),
                                 ("@effective[2027-01-01,2027-03-01)", ["2027-01-01", "2027-03-01"])):
                with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "form.md"), "w") as f:
                    f.write("---\ntitle: Form\ntype: decision\n---\n# Form\n\n## Observations\n\n"
                            "- [decision] %s Launch on Fridy #stated (by:alice 2026-12-01) "
                            "src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)\n" % form)
                run.sync(BINARY, where)
                with run.session(BINARY, where, FIRST) as client:
                    found = record.read_note(client, "team/juniper", "decisions/form.md", today="2026-12-23")
                    line = found["records"][0]["decision"]["now"][0]
                    self.assertEqual((line["words"], line["effective"], line["valid"].get("from")), ("Launch on Fridy", period, "2027-01-01"))
                    exported = record.as_draft(found)
                    self.assertEqual((exported["decision"]["effective_from"], exported["decision"].get("effective_to")), tuple(period))
                    exported["decision"]["text"] = "Launch on Friday"
                    checked = draft.check(client, exported)
                    self.assertEqual(checked["problems"], [])
                    item = next(i for i in checked["items"] if i["key"] == "decision")
                    planned = draft.as_written(draft.observation(item, {}, "Form"), "agent:codex")
                    start = "- [supersedes] @effective%s Launch on Friday [[Form#^" % (
                        ":2027-01-01" if period[1] is None else "[2027-01-01,2027-03-01)")
                    self.assertTrue(planned.startswith(start), planned)

    def test_a_line_with_no_label_is_left_as_it_is(self):
        """The index keeps a line with no label (4.2). A draft names it and cannot say it again."""
        with written() as where:
            with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "bare.md"), "w") as f:
                f.write("---\ntitle: Bare\ntype: decision\n---\n# Bare\n\n## Observations\n\n"
                        "- [decision] Juniper keeps its name (by:alice 2026-12-01) src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)\n")
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                found = record.read_note(client, "team/juniper", "decisions/bare.md")
                line = found["records"][0]["decision"]["now"][0]
                self.assertIsNone(line["label"])
                exported = record.as_draft(found)
                self.assertEqual(exported["decision"], {"line": "^" + line["line_id"]})
                checked = draft.check(client, exported)
                self.assertEqual((checked["problems"], checked["steps"]), ([], []))

    def test_the_length_of_a_line_is_counted_as_it_is_written(self):
        """A line is at most 65,536 bytes with its stamp (3.1). The count is checked against
        lines as the server wrote them: with a line's own length as the limit the draft
        for it passes, and with one byte less it does not. The place is 500 characters of
        two bytes each, the most the server takes there."""
        def a_draft(note, date=None):
            decision = {"text": "Thursday \u00e9", "unsourced": "\u00e9" * 500}
            return {"vault": "team/juniper", "note": "decisions/%s.md" % note, "title": note,
                    "decision": dict(decision, date=date) if date else decision}
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            for note, date in (("dated", "2026-12-01"), ("undated", None)):
                draft.write(client, draft.check(client, a_draft(note, date)))
                line = run.on_disk(where)["team/juniper/decisions/%s.md" % note].splitlines()[-1]
                self.assertIn("(unsourced - owner fiat, %s)" % ("\u00e9" * 500), line)
                with mock.patch.object(draft, "LINE_BYTES", len(line.encode())):
                    self.assertEqual(draft.check(client, a_draft(note + "-2", date))["problems"], [])
                with mock.patch.object(draft, "LINE_BYTES", len(line.encode()) - 1):
                    self.assertEqual([p["problem"] for p in draft.check(client, a_draft(note + "-2", date))["problems"]],
                                     ["the line would be longer than the %d bytes a line may have" % (len(line.encode()) - 1)])
            ok, body = client.call("note_append", vault="team/juniper", note="decisions/long.md", title="Long", type="decision",
                                   observations=[{"category": "decision", "text": "Thursday", "provenance": "stated",
                                                  "unsourced": "x" * 501}])
            self.assertFalse(ok, "the server took a place of 501 characters")

    def test_a_reason_replaced_two_ways(self):
        """Two lines replace one reason, one stated and one a hunch. Each is what it is."""
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            reason = found["records"][0]["decision"]["now"][0]["reasons"][0]["now"][0]
            client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=[
                {"category": "supersedes", "text": "Support is back on Thursday [[Juniper launch#^%s]]" % reason["line_id"],
                 "provenance": "stated", "unsourced": "call with Alice, 2026-12-04"},
                {"category": "supersedes", "text": "Thursday may suit the regions [[Juniper launch#^%s]]" % reason["line_id"],
                 "provenance": "hunch", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m4"}]}])
            entry = record.read_note(client, *NOTE)["records"][0]["decision"]["now"][0]
            self.assertEqual([[e["words"] for e in p["now"]] for p in entry["reasons"]], [["Support is back on Thursday"]])
            self.assertEqual([[e["words"] for e in p["now"]] for p in entry["guesses"]], [["Thursday may suit the regions"]])
            self.assertEqual([[e["words"] for e in p["was"]] for p in entry["reasons"] + entry["guesses"]],
                             [[reason["words"]], []])
            # Two lines hold at once for one reason: that is settled before the record is edited as a draft.
            with self.assertRaisesRegex(record.Stop, "a reason: 2 lines hold at once"):
                record.as_draft(record.read_note(client, *NOTE))

    def test_two_revisions_of_a_note_served_to_one_session(self):
        """What a session was served is a revision of a note (contract 5.2), and two are two."""
        line = {"category": "fact", "provenance": "stated", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]}
        with written() as where:
            with run.session(BINARY, where, FIRST, may_write=True) as one, run.session(BINARY, where, SECOND, may_write=True) as two:
                first = one.must("read", vault=NOTE[0], note=NOTE[1])
                two.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=first["loc"]["checksum"],
                         observations=[dict(line, text="Bob asked")])
                second = one.must("read", vault=NOTE[0], note=NOTE[1])
                one.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=second["loc"]["checksum"],
                         observations=[dict(line, text="Alice answered")])
                found = record.read_note(one, *NOTE)
            entry = next(e for e in found["untied"] if e["words"] == "Alice answered")
            self.assertEqual(sorted(entry["context"]), sorted(
                "team/juniper decisions/juniper-launch.md at revision %s" % body["loc"]["checksum"][7:19] for body in (first, second)))

    def test_a_line_that_rests_on_a_source_that_is_gone(self):
        with written() as where:
            os.remove(os.path.join(where, "vaults", "team", "juniper", "sources", "ops", "certificates.md"))
            run.sync(BINARY, where)
            with run.session(BINARY, where, SECOND) as client:
                found = record.read_note(client, *NOTE)
                self.assertIn("cites Certificate calendar m1: NO SUCH SOURCE", record.render(found))
                guess = record.outline(found)["records"][0]["rejected"][0]["now"][0]["guesses"][0]["now"][0]
                self.assertEqual(guess["cites"][0], "Certificate calendar m1: NO SUCH SOURCE")
                a_draft = record.as_draft(found)
                a_draft["next"].append({"text": "Tell support which day it is",
                                        "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]})
                checked = draft.check(client, a_draft)
                self.assertEqual(checked["problems"], [])
                self.assertEqual(checked["stale"], ["guess-1: line 18 cites Certificate calendar, which team/juniper does not have any more"])
                self.assertIn("In the note already, with a reference to look at again. Nothing here rewrites these "
                              "lines:\n", draft.render(checked))

    def test_a_large_note(self):
        """A note of 400 long lines is more than one answer may hold. It is read whole."""
        body = "".join("- [fact] %04d %s #stated (by:alice 2026-12-01) src:[[Juniper sync 2026-12-01]] @m1 (2026-12-01)\n"
                       % (n, "word " * 200) for n in range(400))
        with written() as where:
            path = os.path.join(where, "vaults", "team", "juniper", "decisions", "long.md")
            with open(path, "w") as f:
                f.write("---\ntitle: Long\ntype: decision\n---\n# Long\n\n## Observations\n\n" + body)
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST) as client:
                memory = record.Memory(client)
                note = memory.note("team/juniper", "decisions/long.md")
                with open(path) as f:
                    self.assertEqual(note["text"], f.read().splitlines())
                self.assertEqual(len(note["lines"]), 400)
                self.assertGreater(len([c for c in client.log if c["tool"] == "read"]), 1)

    def test_a_line_that_is_in_effect_later(self):
        """A correction is the latest line from the day it is written, and in effect from
        the day it is for."""
        with written() as where, run.session(BINARY, where, SECOND, may_write=True) as client:
            edited = record.as_draft(record.read_note(client, *NOTE))
            edited["decision"].update(SECOND["edit"]["decision"])
            draft.write(client, draft.check(client, edited))
            early = record.read_note(client, *NOTE, today="2026-12-02")
            decision = early["records"][0]["decision"]
            self.assertEqual(decision["now"][0]["effect"], "not in effect before 2026-12-03")
            self.assertEqual(decision["was"][0]["effect"], "replaced, and still in effect until 2026-12-03")
            self.assertIn("not in effect before 2026-12-03", record.render(early))
            self.assertEqual(record.outline(early)["records"][0]["decision"]["now"][0]["effect"], "not in effect before 2026-12-03")
            for today in ("2026-12-03", "2027-01-01"):
                decision = record.read_note(client, *NOTE, today=today)["records"][0]["decision"]
                self.assertEqual([e["effect"] for e in decision["now"] + decision["was"]], [None, None])
            memory = record.Memory(client, "2026-12-23")
            line = {"valid": {"from": "2026-06", "to": "2026-12"}, "replaced_by": []}
            self.assertEqual(memory.effect(line), "ended 2026-12, and no line replaces it")
            self.assertIsNone(memory.effect({"valid": {"from": "2026", "to": "2027"}, "replaced_by": []}))
            # A line with an end of its own, replaced by one that starts later: each is said for itself.
            self.assertEqual(memory.effect({"valid": {"from": "2026-12-01", "to": "2026-12-28"}, "replaced_by": [("v", "n", "0")]}),
                             "replaced, and still in effect until 2026-12-28")
            self.assertIsNone(memory.effect({"valid": {"from": "2026-12-01", "to": "2026-12-05"}, "replaced_by": [("v", "n", "0")]}))
            self.assertEqual(memory.effect({"valid": {"from": "2027-01-10"}, "replaced_by": []}), "not in effect before 2027-01-10")

    def test_the_same_line_twice(self):
        """Identical lines share an id (contract 4.4). Each keeps its place, and what its
        own writer's session was served."""
        line = {"category": "decision", "text": "Spruce may spend forty hours", "provenance": "stated", "date": "2026-12-01",
                "sources": [{"title": "Juniper sync 2026-12-01", "at": "m6"}]}
        with written() as where:
            for seen in ("Spruce sync 2026-11-28", "Certificate calendar"):
                with run.session(BINARY, where, FIRST, may_write=True) as client:
                    client.must("read", vault=NOTE[0], note=seen)
                    now = client.must("read", vault=NOTE[0], note=NOTE[1])
                    client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=now["loc"]["checksum"],
                                observations=[line])
            with run.session(BINARY, where, SECOND) as client:
                found = record.read_note(client, *NOTE)
        self.assertEqual(len(found["records"]), 2)      # one record for the two lines, beside the first one
        entry = found["records"][1]["decision"]["now"][0]
        self.assertEqual((entry["line"], [c["line"] for c in entry["copies"]]), (21, [22]))
        self.assertIn("team/juniper sources/meetings/spruce-sync-2026-11-28.md", entry["context"])
        self.assertNotIn("team/juniper sources/ops/certificates.md", entry["context"])
        self.assertIn("team/juniper sources/ops/certificates.md", entry["copies"][0]["context"])
        self.assertNotIn("team/juniper sources/meetings/spruce-sync-2026-11-28.md", entry["copies"][0]["context"])
        self.assertIn("the same line again at line 22: a pointer names both", record.render(found))
        self.assertEqual(found["untied"], [])

    def test_a_reason_the_decision_points_at_is_not_its_reason(self):
        """A reason is the reason of the line it points at. A decision written by hand that
        points at an older reason does not take it over."""
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            reason = found["records"][0]["decision"]["now"][0]["reasons"][0]["now"][0]
            client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=[{
                "category": "decision", "text": "Spruce goes out on Thursday too [[Juniper launch#^%s]]" % reason["line_id"],
                "provenance": "stated", "unsourced": "call with Alice, 2026-12-04"}])
            found = record.read_note(client, *NOTE)
            first, second = found["records"]
            self.assertEqual([p["now"][0]["words"] for p in first["decision"]["now"][0]["reasons"]], [reason["words"]])
            self.assertEqual(second["decision"]["now"][0]["reasons"], [])
            self.assertEqual([p["now"][0]["words"] for p in second["other"]], [reason["words"]])
            text = record.render(found).split("Decision record 2 of 2")[1]
            self.assertIn("reason  not recorded as a line of its own", text)
            self.assertIn("Also tied %s" % reason["words"], text)
            # As a draft, that reason is not offered as the second decision's.
            self.assertNotIn("reasons", record.as_draft(found, 2))

    def test_a_record_with_a_part_in_another_note(self):
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            decision = found["records"][0]["decision"]["now"][0]["line_id"]
            client.must("note_append", vault=NOTE[0], note="decisions/options.md", title="Juniper options", type="decision",
                        observations=[{"category": "rejected", "text": "Juniper goes out in spring [[Juniper launch#^%s]]" % decision,
                                       "provenance": "stated", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}]}])
            found = record.read_note(client, *NOTE)
            there = [(p["now"][0]["note"], p["now"][0]["words"]) for p in found["records"][0]["rejected"]]
            self.assertIn(("decisions/options.md", "Juniper goes out in spring"), there)
            with self.assertRaisesRegex(record.Stop, r"a rejected option is in another note \(decisions/options.md line \d+\)"):
                record.as_draft(found)

    def test_a_note_whose_title_is_wrapped(self):
        text = ("---\ntitle: Juniper\n  rollback\ntype: decision\n---\n# Juniper rollback\n\n## Observations\n\n"
                "- [decision] Roll back by hand #stated (by:alice 2026-12-01) src:[[Juniper sync 2026-12-01]] @m5 (2026-12-01)\n")
        with written() as where:
            with open(os.path.join(where, "vaults", "team", "juniper", "decisions", "rollback.md"), "w") as f:
                f.write(text)
            run.sync(BINARY, where)
            with run.session(BINARY, where, FIRST, may_write=True) as client:
                found = record.read_note(client, NOTE[0], "decisions/rollback.md")
                self.assertEqual(found["title"], "Juniper rollback")
                a_draft = record.as_draft(found)
                a_draft["next"] = [{"text": "Write the steps down", "sources": [{"title": "Juniper sync 2026-12-01", "at": "m5"}]}]
                checked = draft.check(client, a_draft)
                self.assertEqual(checked["problems"], [])
                draft.write(client, checked)
                found = record.read_note(client, NOTE[0], "decisions/rollback.md")
                self.assertEqual([p["now"][0]["words"] for p in found["records"][0]["next"]], ["Write the steps down"])
                self.assertEqual((found["untied"], found["broken"]), ([], []))
                # A title this reader got wrong would make a pointer that names nothing: the check stops there.
                with mock.patch.object(record, "title_of", lambda lines: "Juniper"):
                    problem, = draft.check(client, {k: v for k, v in a_draft.items() if k != "title"})["problems"]
                self.assertEqual(problem["problem"], "the title 'Juniper', as read from the file, does not lead back to decisions/rollback.md")

    def test_what_the_write_would_refuse(self):
        source = [{"title": "Juniper sync 2026-12-01", "at": "m2"}]
        base = {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other"}
        with written() as where, run.session(BINARY, where, FIRST) as client:
            for change, part, problem in (
                    ({"note": "decisions/-launch.md", "decision": {"text": "Thursday", "sources": source}},
                     "note", "decisions/-launch.md is no place for a derived note"),
                    ({"note": "Sources/launch.md", "decision": {"text": "Thursday", "sources": source}},
                     "note", "Sources/launch.md is no place for a derived note"),
                    ({"note": ".hidden/launch.md", "decision": {"text": "Thursday", "sources": source}},
                     "note", ".hidden/launch.md is no place for a derived note"),
                    ({"decision": {"text": "Thursday", "sources": [{"title": "Certificate calendar", "at": None}]}},
                     "decision", "a source is {\"title\": ...} with, where it has one, the place as text: \"at\": \"m4\""),
                    ({"decision": {"text": "Thursday", "unsourced": "x" * 70000}},
                     "decision", "the line would be longer than the 65536 bytes a line may have"),
                    ({"decision": {"text": "Thursday code://example.test/juniper/app/run.py@abc123", "sources": source}},
                     "decision", "the pin code://example.test/juniper/app/run.py@abc123 does not name its whole commit"),
                    ({"decision": {"text": "Thursday code://example.test/juniper/app/run.py@%s." % ("a" * 65), "sources": source}},
                     "decision", "the pin code://example.test/juniper/app/run.py@%s does not name its whole commit" % ("a" * 65)),
                    ({"decision": {"text": "Thursday", "quote": "Juniper goes out on Thursday", "unsourced": "call with Alice"}},
                     "decision", "a quote needs a source, and the place in it, to be looked up"),
                    ({"decision": {"text": "Thursday", "unsourced": "first line\nsecond line"}},
                     "decision", "where and when a decision was said is one line of at most 500 characters, without brackets"),
                    ({"decision": {"text": "Thursday", "unsourced": "call (the long one)"}},
                     "decision", "where and when a decision was said is one line of at most 500 characters, without brackets"),
                    ({"decision": {"text": "Thursday", "unsourced": "call [the long one]"}},
                     "decision", "where and when a decision was said is one line of at most 500 characters, without brackets"),
                    ({"decision": {"text": "Thursday", "unsourced": "x" * 501}},
                     "decision", "where and when a decision was said is one line of at most 500 characters, without brackets"),
                    ({"decision": {"text": "Thurs\u200bday", "sources": source}},
                     "decision", "the text must be one line, without pointers, labels, stamps, citations or a closing date"),
                    ({"decision": {"text": "Thursday", "provenance": "hunch", "unsourced": "call with Alice"}},
                     "decision", "what someone said directly is stated; this line is labelled hunch"),
                    ({"decision": {"text": "Thursday", "sources": source, "date": "\uff12\uff10\uff12\uff16-12-01"}},
                     "decision", "the date '\uff12\uff10\uff12\uff16-12-01' is not YYYY, YYYY-MM or YYYY-MM-DD"),
                    ({"decision": {"text": "Thursday", "sources": [{"title": "Juniper sync 2026-12-01", "at": "p.12\n"}]}},
                     "decision", "the place 'p.12\\n' is not a message (m4), a day (2026-12-01) or a page (p.12)"),
                    ({"decision": {"text": "Thursday\tnoon", "sources": source}},
                     "decision", "the text must be one line, without pointers, labels, stamps, citations or a closing date"),
                    ({"decision": {"line": "", "text": "Thursday", "sources": source}},
                     "decision", "\"line\": '' is not the id of a line"),
                    ({"decision": {"line": "^^0123456789ab", "text": "Thursday", "sources": source}},
                     "decision", "\"line\": '^^0123456789ab' is not the id of a line"),
                    ({"decision": {"text": "Thursday", "sources": source, "date": "2026-12-01\n"}},
                     "decision", "the date '2026-12-01\\n' is not YYYY, YYYY-MM or YYYY-MM-DD")):
                found = draft.check(client, dict(base, **change))["problems"]
                self.assertEqual([(p["part"], p["problem"]) for p in found][:1], [(part, problem)], change)
            # An @ in a path is part of the path (4.3): such a pin is looked up, not turned away for its form.
            scoped = "code://example.test/juniper/webhooks/src/@scope/retry.py@f70b2196e42f9d4929242d6da20b4a80449b0650"
            found = draft.check(client, dict(base, decision={"text": "Thursday " + scoped, "sources": source}))["problems"]
            self.assertEqual([p["problem"][:len(scoped) + 28] for p in found], ["the anchor %s does not resolve" % scoped])

    def test_a_draft_that_is_not_in_the_form(self):
        with written() as where, run.session(BINARY, where, FIRST) as client:
            checked = draft.check(client, {
                "vault": "team/juniper", "note": "decisions/other.md", "title": "Other", "options": "none",
                "question": "Which day?", "next": [{"text": "Do it", "sources": "Juniper sync 2026-12-01"}],
                "decision": {"text": "Thursday", "sources": [{"title": "Juniper sync 2026-12-01", "at": "tomorrow"}],
                             "when": "2026-12-01", "date": 20261201}})
            self.assertEqual([(p["part"], p["problem"].split(":")[0]) for p in checked["problems"]], [
                ("options", "is not a list"), ("question", "is not an object"),
                ("decision", "has fields this draft format does not know, or of the wrong kind"),
                ("next-1", "has fields this draft format does not know, or of the wrong kind"),
                ("decision", "the place 'tomorrow' is not a message (m4), a day (2026-12-01) or a page (p.12)"),
                ("next-1", "nothing supports this line")])
            self.assertIn("Refused: 6 things in this draft cannot be supported.", draft.render(checked))
            with self.assertRaisesRegex(record.Stop, "a draft is a JSON object"):
                draft.check(client, ["decision"])
            checked = draft.check(client, {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                                           "next": [{"text": "Do it", "about": "option-9",
                                                     "sources": [{"title": "Juniper sync 2026-12-01", "at": "m5"}]}]})
            self.assertEqual([p["problem"] for p in checked["problems"]], ["a draft names the decision its parts belong to"])

    def test_a_line_too_long_with_its_pointers(self):
        source = [{"title": "Juniper sync 2026-12-01", "at": "m1"}]
        with written() as where, run.session(BINARY, where, FIRST) as client:
            checked = draft.check(client, {
                "vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                "options": [{"text": "Option %d" % n, "sources": source} for n in range(12)],
                "decision": {"text": "x" * 1790, "sources": source}})
            self.assertEqual([(p["part"], p["problem"]) for p in checked["problems"]], [
                ("decision", "the line's text, with its 12 pointers, is longer than the 2,000 characters it may have")])
            # The limits are the tool's own: 2,000 characters of text, whatever a part's key is.
            for length, found in ((1801, []), (2000, []), (2001, ["the line's text is longer than the 2,000 characters it may have"])):
                checked = draft.check(client, {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                                               "decision": {"text": "x" * length, "sources": source}})
                self.assertEqual([p["problem"] for p in checked["problems"]], found, length)
            checked = draft.check(client, {
                "vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                "options": [{"key": "k" * 66000, "text": "Option", "sources": source}],
                "decision": {"text": "Thursday", "sources": source}})
            self.assertEqual(checked["problems"], [])

    def test_a_place_this_example_cannot_open(self):
        with written() as where, run.session(BINARY, where, FIRST) as client:
            a_draft = {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                       "decision": {"text": "Spruce may spend forty hours",
                                    "sources": [{"title": "Juniper sync 2026-12-01", "at": "2026-12-01"}]}}
            checked = draft.check(client, a_draft)
            self.assertEqual((checked["problems"], checked["unchecked"]), ([], ["decision: Juniper sync 2026-12-01 2026-12-01"]))
            self.assertIn("Cited by date or page, which this example cannot look up", draft.render(checked))
            # The preview says so, and the write is refused: nobody looked at that place.
            self.assertEqual(checked["unverified"], checked["unchecked"])
            self.assertIn("Of these, new in this draft, which --write therefore refuses: decision: Juniper sync 2026-12-01 "
                          "2026-12-01\n", draft.render(checked))
            a_draft["reasons"] = [{"text": "That is all", "quote": "that is all",
                                   "sources": [{"title": "Juniper sync 2026-12-01", "at": "p.1"}]}]
            problem, = draft.check(client, a_draft)["problems"]
            self.assertEqual((problem["part"], problem["fix"]), (
                "reason-1", "Cite the message that has the words: Juniper sync 2026-12-01 has m1 to m6."))
        del a_draft["reasons"]
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as writer:
            with self.assertRaisesRegex(record.Stop, "the draft cites by day or page, which could not be looked up"):
                draft.write(writer, draft.check(writer, a_draft))
            self.assertNotIn("team/juniper/decisions/other.md", run.on_disk(where))
            # A line that has such a citation already keeps it when its words are corrected.
            writer.must("note_append", vault="team/juniper", note="decisions/other.md", title="Other", type="decision",
                        observations=[{"category": "decision", "provenance": "stated", "text": "Spruce may spend forty hours",
                                       "sources": a_draft["decision"]["sources"]}])
            exported = record.as_draft(record.read_note(writer, "team/juniper", "decisions/other.md"))
            exported["decision"]["text"] = "Spruce may spend fifty hours"
            again = draft.check(writer, exported)
            self.assertEqual((again["problems"], again["unchecked"], again["unverified"]),
                             ([], ["decision: Juniper sync 2026-12-01 2026-12-01"], []))
            self.assertEqual(len(draft.write(writer, again)["written"]), 1)
            # One more citation by page, on the next correction, is new again.
            exported = record.as_draft(record.read_note(writer, "team/juniper", "decisions/other.md"))
            exported["decision"]["sources"] = exported["decision"]["sources"] + [{"title": "Juniper sync 2026-12-01", "at": "p.2"}]
            exported["decision"]["text"] = "Spruce may spend sixty hours"
            self.assertEqual(draft.check(writer, exported)["unverified"], ["decision: Juniper sync 2026-12-01 p.2"])

    def test_lines_the_convention_does_not_write(self):
        """An endorsement is tied to the record. Two lines that replace one both hold, and
        the record is then no draft. A pointer to no line is listed."""
        with written() as where, run.session(BINARY, where, FIRST, may_write=True) as client:
            found = record.read_note(client, *NOTE)
            decision = found["records"][0]["decision"]["now"][0]["line_id"]
            lines = [{"category": category, "text": "%s [[Juniper launch#^%s]]" % (text, ident), "provenance": "stated",
                      "unsourced": "call with Alice, 2026-12-04"}
                     for category, text, ident in (("endorsed", "Checked with support", decision),
                                                   ("supersedes", "Juniper goes out on Friday", decision),
                                                   ("supersedes", "Juniper goes out on Saturday", decision),
                                                   ("next", "Tell the regions", "000000000000"))]
            # Two pointers with one id: the first names a line, the second a note that is not there.
            lines.append(dict(lines[0], category="fact", text="Seen by ops [[Juniper launch#^%s]] [[Juniper lunch#^%s]]"
                                                                % (decision, decision)))
            client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=lines)
            found = record.read_note(client, *NOTE)
            rec = found["records"][0]
            self.assertEqual([e["words"] for e in rec["decision"]["now"]], ["Juniper goes out on Friday", "Juniper goes out on Saturday"])
            self.assertEqual([e["words"] for e in rec["decision"]["was"]], ["Juniper goes out on Thursday"])
            self.assertEqual([(p["now"][0]["category"], p["now"][0]["words"]) for p in rec["other"]],
                             [("endorsed", "Checked with support"), ("fact", "Seen by ops")])
            self.assertEqual([e["words"] for e in found["untied"]], ["Tell the regions"])
            self.assertEqual([b["pointer"] for b in found["broken"]],
                             ["[[Juniper launch#^000000000000]]", "[[Juniper lunch#^%s]]" % decision])
            with self.assertRaisesRegex(record.Stop, "the decision: 2 lines hold at once"):
                record.as_draft(found)
            text = record.render(found)
            self.assertIn("Also tied Checked with support", text)
            self.assertIn("Pointers that name no line", text)


class Broken(unittest.TestCase):
    """One rule off at a time. The run must fail, and on the thing the rule protects."""

    def test_a_reader_that_takes_a_guess_for_the_reason(self):
        real = record.Memory.entry

        def entry(memory, line, claimed, reasons=True):
            out = real(memory, line, claimed, reasons)
            if reasons:
                out["reasons"], out["guesses"] = out["reasons"] + out["guesses"], []
            return out
        with mock.patch.object(record.Memory, "entry", entry):
            found = problems()
        self.assertIn("the record as the second assistant reads it", found)
        self.assertIn("second preview, unknown", found)    # the hunch would have counted as Wednesday's reason

    def test_a_reader_that_takes_the_old_reason_for_the_new_decision(self):
        real = record.Memory.part

        def part(memory, versions, claimed, reasons=True):
            out = real(memory, versions, claimed, reasons)
            if reasons and out["was"]:
                for now in out["now"]:
                    now["reasons"] = now["reasons"] + [r for was in out["was"] for r in was["reasons"]]
            return out
        with mock.patch.object(record.Memory, "part", part):
            found = problems()
        self.assertIn("the record after the correction", found)
        self.assertNotIn("the record as the second assistant reads it", found)
        self.assertIn("the corrected record as a draft", found)     # nor is Thursday's reason handed back as Friday's

    def test_a_reader_that_takes_what_the_session_saw_for_evidence(self):
        real = record.Memory.entry

        def entry(memory, line, claimed, reasons=True):
            out = real(memory, line, claimed, reasons)
            out["cites"] = out["cites"] + [{"target": c.split(" ", 1)[1], "resolved": True, "source": True, "says": None}
                                           for c in out["context"]]
            out["context"] = []
            return out
        with mock.patch.object(record.Memory, "entry", entry):
            found = problems()
        self.assertIn("the record as the second assistant reads it", found)
        self.assertIn("+        \"sources/meetings/spruce-sync-2026-11-28.md\"", found)
        self.assertIn("the round trip", found)      # the draft it hands on would cite what was only seen

    def test_a_reader_that_shows_what_the_session_saw_as_cited(self):
        """The same fault in the text a person reads, with what the code holds left right."""
        real = record._lines

        def lines(name, entry, held=""):
            return [l.replace("also served to the writer's session before this line, and not cited:", "cites")
                    for l in real(name, entry, held)]
        with mock.patch.object(record, "_lines", lines):
            found = problems()
        self.assertIn("the record as the second assistant reads it, as shown:", found)
        self.assertRegex(found, r'\+\s+"\s+cites team/juniper sources/meetings/spruce-sync-2026-11-28.md')
        self.assertNotIn("the record as the second assistant reads it:", found)

    def test_a_reader_that_shows_a_guess_as_the_reason(self):
        real = record._part

        def part(name, a_part, motive=None):
            return real("reason" if name.startswith("a guess") else name, a_part, motive)
        with mock.patch.object(record, "_part", part):
            found = problems()
        self.assertIn("the record as the second assistant reads it, as shown", found)
        self.assertRegex(found, r'\+\s+"  reason\s+The gateway')

    def test_a_reader_that_shows_another_id(self):
        """What the code holds is right, and what a person reads is not."""
        real = record._lines

        def lines(name, entry, held=""):
            return [l.replace("^" + entry["line_id"], "^000000000000") for l in real(name, entry, held)]
        with mock.patch.object(record, "_lines", lines):
            found = problems()
        self.assertIn("the record as the second assistant reads it, as shown", found)
        self.assertNotIn("the record as the second assistant reads it:", found)

    def test_a_preview_that_adds_to_what_the_user_said(self):
        real = draft.render

        def render(checked, memory=None):
            extra = "\n  - [reason] It suits finance #stated (by:codex)" if any(i["direct"] for i in checked["items"]) else ""
            return real(checked, memory) + extra
        with mock.patch.object(draft, "render", render):
            found = problems()
        self.assertIn("the preview with Alice's reason, as shown", found)
        self.assertNotIn("first preview, as shown", found)

    def test_a_second_assistant_that_is_the_first_one_again(self):
        """Another model and another client wrote the correction. A run in which the same
        client, or no model, stands behind it does not show that."""
        real = run.session
        with mock.patch.object(run, "session", lambda binary, root, who, may_write=False: real(
                binary, root, dict(who, client=FIRST["client"]), may_write)):
            self.assertIn("the model and client behind each line, after the correction", problems())
        write = draft.write
        with mock.patch.object(draft, "write", lambda client, checked, model=None: write(client, checked, FIRST["model"])):
            found = problems()
        self.assertIn("the model and client behind each line, after the correction", found)
        self.assertNotIn("the model and client behind each line:", found)

    def test_a_search_among_decision_lines_only(self):
        """A word that only the correction or the follow-up has would find nothing."""
        with mock.patch.object(record, "CATEGORIES", ["decision"]):
            found = problems()
        for words in ("Friday", "rollback", "certificates"):
            self.assertIn("found by %r" % words, found)

    def test_a_preview_that_shows_a_line_more(self):
        real = draft.render

        def render(checked, memory=None):
            return real(checked, memory).replace("\nWrite 1 of", "\n  - [reason] It suits finance #stated (by:codex)\n\nWrite 1 of")
        with mock.patch.object(draft, "render", render):
            found = problems()
        self.assertIn("first preview, as shown", found)
        self.assertIn("second preview, as shown", found)

    def test_a_reader_that_shows_the_old_reason_under_both_decisions(self):
        """Every line asked for is still there, in order. Only the whole text tells."""
        real, old = record.render, "  reason  not recorded as a line of its own\n"

        def render(found):
            return real(found).replace(old, "  reason    Thursday is the first day the support lead is back\n" + old)
        with mock.patch.object(record, "render", render):
            found = problems()
        self.assertIn("the record after the correction, as shown", found)
        self.assertNotIn("the record as the second assistant reads it", found)

    def test_a_preview_that_leaves_out_a_line(self):
        real = draft.render

        def render(checked, memory=None):
            return "\n".join(l for l in real(checked, memory).splitlines() if "- [rejected]" not in l)
        with mock.patch.object(draft, "render", render):
            found = problems()
        self.assertIn("first preview, as shown: no line '- [rejected] Juniper goes out on Wednesday", found)

    def test_a_reader_that_takes_a_reason_the_decision_points_at(self):
        """A reason is the reason of the line it points at. Read the other way too, the old
        reason of a draft that names it under a new decision would be the new one's."""
        with mock.patch.object(record.Memory, "points_at", lambda memory, line, target: True):
            found = problems()
        self.assertIn("refused the old decision's reason put under the line that replaced it", found)

    def test_a_check_that_takes_a_summary_for_the_reason(self):
        self.assertFalse(draft.in_own_words("Support is stretched thin", "support covers one region at a time"))
        self.assertTrue(draft.in_own_words("Support covers one region at a time.", "support covers one region at a time"))
        self.assertTrue(draft.in_own_words("Support covers one region at a time", None))
        with mock.patch.object(draft, "in_own_words", lambda text, quote: True):
            found = problems()
        for case in ("a reason in the assistant's own words", "a reason made up, with one true word for its quote"):
            self.assertIn("refused %s" % case, found)

    def test_a_reader_that_does_not_follow_a_correction(self):
        with mock.patch.object(record.Memory, "chain", lambda memory, line: [line]):
            found = problems()
        self.assertIn("the record after the correction", found)
        self.assertRegex(found, r'-\s+"says": "Juniper goes out on Friday"')

    def test_a_check_that_does_not_look_at_sources(self):
        with mock.patch.object(draft.Check, "source", lambda check, item, source: None):
            found = problems()
        for case in ("a source that is misspelt", "a message the source does not have", "words that are at another place",
                     "words the source never says", "a source of another vault", "a derived note offered as a source"):
            self.assertIn("refused %s" % case, found)
        self.assertNotIn("refused a guess labelled stated", found)

    def test_a_check_that_lets_the_assistant_supply_the_reason(self):
        real = draft.parts_of

        def parts_of(a_draft, said, problem):
            items = real(a_draft, said, problem)
            for item in items:
                item["direct"] = item["direct"] or item["role"] == "reason" and bool(item["unsourced"])
            return items
        with mock.patch.object(draft, "parts_of", parts_of):
            found = problems()
        self.assertIn("refused a reason the assistant supplies itself", found)

    def test_a_check_that_takes_any_label(self):
        with mock.patch.object(draft.Check, "words", lambda check, item, title: None), \
                mock.patch.object(draft.Check, "labelled", lambda check, item: None):
            found = problems()
        for case in ("a hunch offered as the reason", "a guess labelled stated", "a pointer written into the text",
                     "a day written into the text", "a guess that is there, listed as the reason",
                     "a stated reason that is there, listed as a guess"):
            self.assertIn("refused %s" % case, found)

    def test_a_check_that_does_not_look_for_the_line(self):
        real = draft.Check.place

        def place(check, item, note):
            if item["line"] and note and item["line"] in note["by_id"]:
                note["by_id"][item["line"]] = dict(note["by_id"][item["line"]], replaced_by=[])
            return real(check, item, note)
        with mock.patch.object(draft.Check, "place", place):
            found = problems()
        self.assertIn("refused a line replaced since the draft was made", found)

    def test_a_correction_that_does_not_point_at_what_it_replaces(self):
        real = draft.observation

        def observation(item, ids, title):
            out = real(item, ids, title)
            if out["category"] == "supersedes":
                out["text"] = item["text"]
            return out
        with mock.patch.object(draft, "observation", observation):
            found = problems()
        self.assertIn("the file team/juniper/decisions/juniper-launch.md", found)
        self.assertIn("the record after the correction", found)

    def test_a_decision_that_does_not_point_at_its_options(self):
        real = draft.observation

        def observation(item, ids, title):
            return real(dict(item, points=item["points"][:1]) if item["role"] == "decision" else item, ids, title)
        with mock.patch.object(draft, "observation", observation):
            found = problems()
        self.assertIn("the file team/juniper/decisions/juniper-launch.md", found)
        self.assertIn("the round trip", found)

    def test_a_preview_that_writes(self):
        real = draft.check

        def check(client, a_draft, said=()):
            checked = real(client, a_draft, said)
            if not checked["problems"] and checked["steps"]:
                draft.write(client, checked)
            return checked
        with mock.patch.object(draft, "check", check):
            found = problems()
        self.assertIn("scenario stopped: this session only reads: note_append was not sent", found)

    def test_the_run_reports_a_failure_and_exits_1(self):
        spoiled = copy.deepcopy(SCENARIO)
        spoiled["sources"][0]["messages"][1] = "Alice: Juniper goes out on Tuesday."
        out, expected = io.StringIO(), run.load("expected.json")
        with mock.patch.object(run, "load", lambda name: spoiled if name == "scenario.json" else expected), \
                mock.patch.object(sys, "argv", ["run.py", "--binary", BINARY, "--quiet"]):
            with contextlib.redirect_stdout(out):
                code = run.main()
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM first preview, problems", out.getvalue())
        self.assertIn("PROBLEM scenario stopped: the draft was refused: Juniper sync 2026-12-01 m2 does not say", out.getvalue())
        self.assertNotIn("PROBLEM the pinned decision", out.getvalue())     # the other parts still ran, and passed
        self.assertTrue(out.getvalue().endswith("\nFAIL\n"))


if __name__ == "__main__":
    unittest.main()
