#!/usr/bin/env python3
"""Checks the run: that it passes, and that it fails when a rule of CONVENTION.md is broken.

    python3 examples/decision-record/run_test.py        # needs target/release/exograph

`Texts` needs no binary. `Works` runs what must work: the run, the command line, a write
that stops half-way. `Broken` turns one rule off at a time, in the reader or in the check,
and expects the run to say so. EXOGRAPH_BINARY names another binary.
"""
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
        line = "- [next] @effective:2026-12-02 Rehearse it [[Launch#^0123456789ab]] #stated (by:codex@f41cbb52 2026-12-23) (unsourced - owner fiat, call (the long one)) (2026-12-01)"
        self.assertEqual(record.body_of(line), "Rehearse it [[Launch#^0123456789ab]]")
        self.assertEqual(record.words_of(line), "Rehearse it")
        # A line written by hand, in another order and without a stamp.
        self.assertEqual(record.body_of("- [status] src:[[Review]] @m9 Quotes came from the cache #stated (2026-07-27)"),
                         "Quotes came from the cache")

    def test_a_title(self):
        self.assertEqual(record.title_of(["---", "title: \"Juniper launch\"", "type: decision", "---", "# Other"]), "Juniper launch")
        self.assertEqual(record.title_of(["# Gateway limits", "", "text"]), "Gateway limits")
        self.assertIsNone(record.title_of(["text"]))

    def test_the_places_of_a_source(self):
        self.assertEqual(draft.span({"m1": "", "m2": "", "m3": ""}), "m1 to m3")
        self.assertEqual(draft.span({"m1": "", "m4": ""}), "m1, m4")
        self.assertEqual(draft.span({}), "no numbered messages")

    def test_a_line_as_it_will_be_written(self):
        item = {"role": "reason", "state": "new", "there": None, "points": ["decision"], "text": "Support is back",
                "label": "stated", "sources": [], "unsourced": "call, 2026-12-02", "date": "2026-12-02"}
        obs = draft.observation(item, {"decision": "0123456789ab"}, "Launch")
        self.assertEqual(obs, {"category": "reason", "text": "Support is back [[Launch#^0123456789ab]]",
                               "provenance": "stated", "unsourced": "call, 2026-12-02", "date": "2026-12-02"})
        self.assertEqual(draft.as_written(obs, "agent:codex"),
                         "- [reason] Support is back [[Launch#^0123456789ab]] #stated (by:codex) "
                         "(unsourced - owner fiat, call, 2026-12-02) (2026-12-02)")
        # A part whose words changed replaces its line, and points at nothing else.
        item.update(state="replace", there={"line_id": "ba9876543210"}, role="decision", points=[])
        self.assertEqual(draft.observation(item, {}, "Launch")["category"], "supersedes")
        self.assertEqual(draft.observation(item, {}, "Launch")["text"], "Support is back [[Launch#^ba9876543210]]")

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
            self.assertIn("Nothing is written.", out)
            self.assertIn("No reason is recorded, as a line of its own, for:\n  turning down", out)
            self.assertEqual(run.on_disk(where), before)
            code, out = cli("draft", file, "--reason", "decision=It suits support")
            self.assertEqual(code, 1, out)
            self.assertIn("said-1: what the user said directly needs where and when they said it", out)
            self.assertEqual(run.on_disk(where), before)
            # Only a root the seed made is written to.
            os.rename(os.path.join(where, run.MARKER), os.path.join(root, "marker"))
            code, out = cli("draft", file, "--write")
            self.assertEqual(code, 2, out)
            self.assertIn("--write was refused", out)
            self.assertEqual(run.on_disk(where), before)
            os.rename(os.path.join(root, "marker"), os.path.join(where, run.MARKER))
            code, out = cli("draft", file, "--write", "--reason", "decision=" + FIRST["said"][0]["text"],
                            "--said", FIRST["said"][0]["where"], "--on", FIRST["said"][0]["date"])
            self.assertEqual(code, 0, out)
            self.assertIn("Wrote 9 lines to team/juniper decisions/juniper-launch.md", out)
            expected = run.load("expected.json")["scenario"]["file"]
            self.assertEqual(run.note_file(where, expected, ["first"])[0], [])
            code, out = cli("show", "--find", SECOND["find"])
            self.assertEqual(code, 0, out)
            self.assertIn("Decision  Juniper goes out on Thursday", out)
            self.assertIn("Rejected  Juniper goes out on Wednesday", out)
            code, out = cli("show", "--note", NOTE[1], "--draft")
            self.assertEqual(code, 0, out)
            self.assertEqual(run.plain(json.loads(out)), run.plain(FIRST["draft"], FIRST["said"]))
            code, out = cli("show", "--find", "Hawthorn budget")
            self.assertEqual((code, out), (1, "No [decision] line that person:alice > agent:codex reads holds those words.\n"))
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
                ("decision", "with its 12 pointers the line is longer than the 2,000 characters a line may have")])

    def test_a_place_this_example_cannot_open(self):
        with written() as where, run.session(BINARY, where, FIRST) as client:
            a_draft = {"vault": "team/juniper", "note": "decisions/other.md", "title": "Other",
                       "decision": {"text": "Spruce may spend forty hours",
                                    "sources": [{"title": "Juniper sync 2026-12-01", "at": "2026-12-01"}]}}
            checked = draft.check(client, a_draft)
            self.assertEqual((checked["problems"], checked["unchecked"]), ([], ["decision: Juniper sync 2026-12-01 2026-12-01"]))
            self.assertIn("Cited by date or page, which this example cannot look up", draft.render(checked))
            a_draft["reasons"] = [{"text": "That is all there is", "quote": "that is all",
                                   "sources": [{"title": "Juniper sync 2026-12-01", "at": "p.1"}]}]
            problem, = draft.check(client, a_draft)["problems"]
            self.assertEqual((problem["part"], problem["fix"]), (
                "reason-1", "Cite the message that has the words: Juniper sync 2026-12-01 has m1 to m6."))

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
            client.must("note_append", vault=NOTE[0], note=NOTE[1], expected_checksum=found["checksum"], observations=lines)
            found = record.read_note(client, *NOTE)
            rec = found["records"][0]
            self.assertEqual([e["words"] for e in rec["decision"]["now"]], ["Juniper goes out on Friday", "Juniper goes out on Saturday"])
            self.assertEqual([e["words"] for e in rec["decision"]["was"]], ["Juniper goes out on Thursday"])
            self.assertEqual([(p["now"][0]["category"], p["now"][0]["words"]) for p in rec["other"]], [("endorsed", "Checked with support")])
            self.assertEqual([e["words"] for e in found["untied"]], ["Tell the regions"])
            self.assertEqual([b["pointer"] for b in found["broken"]], ["[[Juniper launch#^000000000000]]"])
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

    def test_a_reader_that_takes_what_the_session_saw_for_evidence(self):
        real = record.Memory.entry

        def entry(memory, line, claimed, reasons=True):
            out = real(memory, line, claimed, reasons)
            out["cites"] = out["cites"] + [{"target": c.split(" ", 1)[1], "resolved": True, "says": None}
                                           for c in out["context"]]
            out["context"] = []
            return out
        with mock.patch.object(record.Memory, "entry", entry):
            found = problems()
        self.assertIn("the record as the second assistant reads it", found)
        self.assertIn("+        \"sources/meetings/spruce-sync-2026-11-28.md\"", found)
        self.assertIn("the round trip", found)      # the draft it hands on would cite what was only seen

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
        with mock.patch.object(draft.Check, "words", lambda check, item, title: None):
            found = problems()
        for case in ("a hunch offered as the reason", "a guess labelled stated", "a pointer written into the text"):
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
