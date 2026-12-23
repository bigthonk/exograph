#!/usr/bin/env python3
"""Tests of the context-export example, offline, on responses recorded from a real server.

    python3 examples/context-export/test_context_export.py

What a copy must hold is written here by hand and found in the fixture's files: line
numbers by counting, line ids and the note's checksum by hashing (contract 4.4). The copy
is read back by reader.py, which shares no code with the exporter. record.py --check
compares the recording with a binary, and access_change.py changes a live root.
"""

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import context_export as ce
import reader
from fixture_root import FIXTURE, NOTE
from record import DAY, SAMPLE, SMALL_PAGE
from tool_client import Replay

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(FIXTURE, NOTE), "rb") as _f:
    NOTE_BYTES = _f.read()
CHECKSUM = "sha256:" + hashlib.sha256(NOTE_BYTES).hexdigest()
# What the note holds, by line number: every observation line, without its marker.
OBSERVATIONS = {number: line[2:] for number, line in enumerate(NOTE_BYTES.decode().split("\n"), 1)
                if line.startswith("- [")}

# On 2026-12-01, in the order of the copy: the kind, and words only that line has.
HOLDS = [("Corrected next action", "Rehearse a full day offline"),
         ("Open question", "Who signs off a count"),
         ("Disputed", "Counts sync when the tablet"),
         ("Disputed", "The boat's network drops"),
         ("Affected file", "Queued counts are written by"),
         ("Rejected", "Syncing over mobile data would drain"),
         ("Unconfirmed", "Raise the retry limit")]
# In the vault and not for the next client: the replaced action, the one that starts in
# January, a fact and its category, the note's own prose and relation, the other project,
# the source's text.
ABSENT = ["Load test the sync", "Book the January boat days", "spare tablet is kept", "Gannet", "fact",
          "Ask Jonas", "depends_on", "ring pliers", "4471", "Skerry"]
WIKI = re.compile(r"\[\[([^\]#]+)")           # a name in double brackets, written here and not borrowed


def line(words):
    """The one observation line of the fixture note that holds `words`, found in the file."""
    found = [(number, text) for number, text in OBSERVATIONS.items() if words in text]
    assert len(found) == 1, words
    number, text = found[0]
    return {"line": number, "text": text, "line_id": hashlib.sha256(text.encode()).hexdigest()[:12]}


class Changed:
    """The recorded responses, each passed through `change(body)`."""

    def __init__(self, change):
        self.replay, self.change = Replay(ce.RESPONSES), change
        self.who = self.replay.who

    def call(self, tool, args):
        ok, body = self.replay.call(tool, args)
        return ok, (self.change(body) or body)


def observation(body, words):
    return next(obs for obs in body.get("lines", []) if words in OBSERVATIONS[obs["loc"]["lines"][0]])


def replace(body, by_words, *old_words):
    """Makes the line with `by_words` a stated correction of the lines with `old_words`, as
    the server would report it: pointers one way, `superseded_by` and the end date the other."""
    by = observation(body, by_words)
    by.update(category="supersedes", pointers=[
        {"type": "supersedes", "target": "Tern", "line_id": line(words)["line_id"], "resolved": True}
        for words in old_words])
    for words in old_words:
        old = observation(body, words)
        old.setdefault("superseded_by", []).append(by["loc"])
        old["valid"].setdefault("to", by["valid"]["from"])


def reword(body, words, text):
    """Gives the line with `words` another text, with the id that text has."""
    at = line(words)["line"]
    lines = body["text"].split("\n")
    lines[at - 1] = "- " + text
    body["text"] = "\n".join(lines)
    observation(body, words)["loc"]["line_id"] = hashlib.sha256(text.encode()).hexdigest()[:12]


class Paged:
    """A server over the one whole read of the recording, for any page size. It marks an
    answer `cut` when it holds more than `most` observation lines, as the byte cap does."""

    def __init__(self, most=None):
        self.who, self.most, self.pages = "person:mira", most, []
        _, self.whole = Replay(ce.RESPONSES).call(
            "read", {"note": "Tern", "verbosity": "detailed", "max_lines": ce.PAGE})

    def call(self, tool, args):
        text = self.whole["text"].split("\n")[:-1]
        first = args.get("lines", [1])[0]
        last = min(first + args["max_lines"] - 1, len(text))
        self.pages.append(args["max_lines"])
        body = json.loads(json.dumps(self.whole))
        body["text"] = "\n".join(text[first - 1:last]) + "\n"
        within = lambda number: first <= number <= last
        body["lines"] = [obs for obs in body["lines"] if within(obs["loc"]["lines"][0])]
        body["drift"] = [d for d in body["drift"] if within(d["line"])]
        body["superseded"] = [x for x in body["superseded"] if within(x["line"])]
        if not body["superseded"]:
            del body["superseded"]                   # the server leaves an empty one out
        if (first, last) != (1, len(text)):
            body["loc"]["lines"] = [first, last]
        body["truncated"] = last < len(text)
        if body["truncated"]:
            body["next"] = [last + 1, len(text)]
        if "vault" in args:
            body["vaults"] = [args["vault"]]         # the server lists the vaults it looked in
        if self.most is not None and len(body["lines"]) > self.most:
            body["cut"] = True
        return True, body


def copy(day=DAY, client=None, **more):
    return ce.export(client or Replay(ce.RESPONSES), "Tern", day, more.pop("copied", DAY), **more)


def read(made, kind="Next action"):
    """What the next tool gets: the text alone, through the reader."""
    return reader.answer(reader.parse(made.text), kind)


def run(*argv, answer="", stdin=None):
    """The command on the recorded fixture: its exit code, what it printed and its errors."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err):
        code = ce.main(["--replay", "Tern", "--on", DAY, "--copied", DAY, *argv],
                       stdin=stdin or io.StringIO(answer), stdout=out)
    return code, out.getvalue(), err.getvalue()


class TheNextAction(unittest.TestCase):
    def test_a_reader_with_only_the_sample_finds_the_next_action(self):
        with open(SAMPLE, encoding="utf-8", newline="") as f:
            found = reader.answer(reader.parse(f.read()), "Next action")
        want = line("Rehearse a full day offline")
        self.assertEqual([{k: item[k] for k in want} for item in found["items"]], [want])
        self.assertEqual(found["items"][0]["kind"], "Corrected next action")
        self.assertTrue(found["complete"] and found["items"][0]["intact"])
        self.assertEqual((found["note"], found["vault"], found["checksum"], found["as_of"]),
                         ("projects/tern.md", "team/survey", CHECKSUM, DAY))
        self.assertEqual(found["items"][0]["cite"],
                         ["stated", "human `person:mira` (no author record)", "holds from 2026-11-12",
                          "replaces L%d" % line("Load test the sync")["line"]])
        disputed = reader.answer(reader.parse(copy().text), "Disputed")["items"][0]
        self.assertEqual((disputed["line"], disputed["cite"][-1]),
                         (line("Counts sync when the tablet")["line"],
                          "objected to at L%d" % line("The boat's network drops")["line"]))

    def test_the_reader_runs_alone(self):
        done = subprocess.run([sys.executable, "-I", os.path.join(HERE, "reader.py"), SAMPLE, "--json"],
                              capture_output=True, text=True, cwd=tempfile.gettempdir())
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual([item["line_id"] for item in json.loads(done.stdout)["items"]],
                         [line("Rehearse a full day offline")["line_id"]])
        with open(os.path.join(HERE, "reader.py"), encoding="utf-8") as f:
            imports = {name.name for node in ast.walk(ast.parse(f.read()))
                       if isinstance(node, (ast.Import, ast.ImportFrom)) for name in node.names}
        self.assertEqual(imports, {"argparse", "hashlib", "json", "re", "sys"})

    def test_the_sample_is_what_the_fixture_gives(self):
        with open(SAMPLE, encoding="utf-8", newline="") as f:
            self.assertEqual(copy().text, f.read())

    def test_every_item_is_a_line_of_the_file(self):
        items = reader.parse(copy().text)["items"]
        self.assertEqual([(item["kind"], {k: item[k] for k in ("line", "text", "line_id")})
                          for item in items], [(kind, line(words)) for kind, words in HOLDS])
        self.assertTrue(all(item["intact"] for item in items))

    def test_the_day_decides(self):
        # Before the correction the first plan holds; in January a second action has started.
        for day, actions in (("2026-11-11", ["Load test the sync"]),
                             ("2026-11-12", ["Rehearse a full day offline"]),
                             ("2027-01-10", ["Rehearse a full day offline"]),
                             ("2027-01-11", ["Book the January boat days", "Rehearse a full day offline"])):
            with self.subTest(day):
                found = read(copy(day))
                self.assertEqual([item["line_id"] for item in found["items"]],
                                 [line(words)["line_id"] for words in actions])
                self.assertEqual((found["as_of"], found["copied"], found["complete"]), (day, DAY, True))
        with self.assertRaises(ce.Nothing):
            copy("2026-11-02")

    def test_a_guess_is_not_an_action(self):
        made = copy()
        guess = line("Raise the retry limit")
        self.assertEqual([item["line_id"] for item in read(made, "Unconfirmed")["items"]],
                         [guess["line_id"]])
        self.assertNotIn(guess["line_id"], [item["line_id"] for item in read(made)["items"]])

    def test_a_guessed_correction_replaces_nothing(self):
        def guessed(body):
            if body.get("lines"):
                observation(body, "Rehearse a full day offline")["provenance"] = "inferred"
        made = copy(client=Changed(guessed))
        kinds = {item["line"]: item["kind"] for item in reader.parse(made.text)["items"]}
        self.assertEqual(kinds[line("Load test the sync")["line"]], "Replacement unverified")
        self.assertEqual(kinds[line("Rehearse a full day offline")["line"]], "Unconfirmed")
        self.assertEqual(read(made)["items"], [])

    def test_a_correction_without_a_date_starts_when_it_was_written(self):
        def undated(body):
            if body.get("lines"):
                obs = observation(body, "Rehearse a full day offline")
                del obs["valid"], obs["date"]
        for day, words in (("2026-11-11", "Load test the sync"), (DAY, "Rehearse a full day offline")):
            found = read(copy(day, client=Changed(undated)))
            self.assertEqual([item["line"] for item in found["items"]], [line(words)["line"]])
        self.assertEqual(found["items"][0]["cite"][2:4], ["no date of its own", "written 2026-11-12"])

        def no_day_at_all(body):
            if body.get("lines"):
                obs = observation(body, "Who signs off a count")
                del obs["valid"], obs["date"]
        found = read(copy(client=Changed(no_day_at_all)), "Needs review")
        self.assertEqual([item["line"] for item in found["items"]], [line("Who signs off a count")["line"]])

    def test_a_correction_is_an_action_only_of_stated_actions(self):
        # Of a stated action and a question together, of a rejected alternative, of a
        # question, and of an action that was only ever guessed: a Correction, and no more.
        for old_words in (("Load test the sync", "Who signs off a count"),
                          ("Syncing over mobile data would drain",), ("Who signs off a count",),
                          ("Raise the retry limit",)):
            with self.subTest(old_words):
                made = copy(client=Changed(lambda body: body.get("lines") and replace(
                    body, "spare tablet is kept", *old_words)))
                found = read(made, "Correction")
                self.assertEqual([item["line"] for item in found["items"]], [line("spare tablet is kept")["line"]])
                for kind in ("Next action", "Decision", "Open question", "Rejected"):
                    self.assertNotIn(line("spare tablet is kept")["line"],
                                     [item["line"] for item in read(made, kind)["items"]])

    def test_a_correction_of_a_correction_is_still_of_an_action(self):
        made = copy(client=Changed(lambda body: body.get("lines") and replace(
            body, "spare tablet is kept", "Rehearse a full day offline")))
        found = read(made)
        self.assertEqual([(item["line"], item["kind"]) for item in found["items"]],
                         [(line("spare tablet is kept")["line"], "Corrected next action")])
        self.assertIn("2 replaced or ended", made.text)

        def circle(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "Rehearse a full day offline")
                first = observation(body, "Rehearse a full day offline")
                first["pointers"][0]["line_id"] = line("spare tablet is kept")["line_id"]
                observation(body, "spare tablet is kept")["superseded_by"] = [first["loc"]]
        made = copy(client=Changed(circle))
        self.assertEqual(read(made)["items"], [])
        for words in ("Rehearse a full day offline", "spare tablet is kept"):
            self.assertIsNone(made.selection.corrects(made.note.at[line(words)["line"]]))

    def test_a_chain_of_corrections_longer_than_the_call_stack(self):
        count = sys.getrecursionlimit() + 500
        texts = ["[%s] step %d #stated" % ("supersedes" if n else "next", n) for n in range(count)]
        locs = [{"vault": "v", "note": "n.md", "checksum": "c", "lines": [n + 1, n + 1],
                 "line_id": hashlib.sha256(text.encode()).hexdigest()[:12]} for n, text in enumerate(texts)]
        observations = [{
            "loc": locs[n], "category": "supersedes" if n else "next", "provenance": "stated",
            "author": {"kind": "human", "chain": ["person:a"], "origin": "record"},
            "valid": {"from": "2026-01-01"}, "written": "2026-01-01", "sources": [], "anchors": [],
            "unsourced": "x", "superseded_by": locs[n + 1:n + 2],
            "pointers": [{"type": "supersedes", "target": "N", "line_id": locs[n - 1]["line_id"],
                          "resolved": True}] if n else []} for n in range(count)]
        note = ce.Note(locs[0], {n + 1: "- " + text for n, text in enumerate(texts)}, observations)
        made = ce.Export(note, DAY, DAY, "person:a")
        self.assertEqual([(kind, at.number) for kind, at in made.included], [("Corrected next action", count)])
        self.assertIn("%d replaced or ended" % (count - 1), made.text)

    def test_an_identical_line_elsewhere_is_not_the_line_replaced(self):
        # The pointer resolves, but the server does not list this note's line as replaced by it.
        def elsewhere(body):
            if body.get("lines"):
                observation(body, "Load test the sync").pop("superseded_by")
                observation(body, "Load test the sync")["valid"].pop("to")
        made = copy(client=Changed(elsewhere))
        found = read(made, "Correction")["items"]
        self.assertEqual([item["line"] for item in found], [line("Rehearse a full day offline")["line"]])
        self.assertIn("replaces `#^%s` of another note" % line("Load test the sync")["line_id"], found[0]["cite"])
        self.assertEqual([item["line"] for item in read(made)["items"]], [line("Load test the sync")["line"]])

    def test_a_line_that_settles_an_objection_is_what_it_settles(self):
        decision, settled = line("Counts sync when the tablet"), line("spare tablet is kept")
        settle = Changed(lambda body: body.get("lines") and replace(
            body, "spare tablet is kept", "Counts sync when the tablet", "The boat's network drops"))
        parsed = reader.parse(copy(client=settle).text)
        self.assertEqual([(item["line"], item["kind"]) for item in reader.answer(parsed, "Decision")["items"]],
                         [(settled["line"], "Corrected decision")])
        self.assertEqual(reader.answer(parsed, "Disputed")["items"], [])
        before = reader.parse(copy("2026-11-11", client=settle).text)
        self.assertEqual([(item["line"], item["kind"]) for item in reader.answer(before, "Decision")["items"]],
                         [(decision["line"], "Decision")])

    def test_replacing_only_the_target_leaves_the_objection_open(self):
        decision, objection = line("Counts sync when the tablet"), line("The boat's network drops")
        again = line("spare tablet is kept")
        only_target = Changed(lambda body: body.get("lines") and replace(
            body, "spare tablet is kept", "Counts sync when the tablet"))
        seen = set()
        for budget in range(1000, copy(client=only_target).bytes + 1, 5):
            try:
                parsed = reader.parse(copy(budget=budget, client=only_target).text)
            except ce.Nothing:
                continue
            kinds = {item["line"]: item for item in parsed["items"]}
            self.assertNotIn(decision["line"], kinds)
            self.assertEqual(reader.answer(parsed, "Decision")["items"], [])
            if again["line"] in kinds:
                self.assertEqual(kinds[again["line"]]["kind"], "Disputed")
                self.assertIn("replaces a line objected to at L%d" % objection["line"],
                              kinds[again["line"]]["cite"])
                seen.add(objection["line"] in kinds)
        self.assertEqual(seen, {True, False})        # with the objection beside it, and without

    def test_replacing_only_the_objection_keeps_the_dispute(self):
        # A sharper wording of the objection, or its withdrawal: the words are not read, so
        # the line that replaces it stands for it.
        decision, objection, again = (line(words) for words in (
            "Counts sync when the tablet", "The boat's network drops", "spare tablet is kept"))

        def only_objection(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "The boat's network drops")
                observation(body, "spare tablet is kept")["valid"]["from"] = "2026-11-20"
                observation(body, "The boat's network drops")["valid"]["to"] = "2026-11-20"
        parsed = reader.parse(copy(client=Changed(only_objection)).text)
        found = reader.answer(parsed, "Disputed")["items"]
        self.assertEqual([item["line"] for item in found], [decision["line"], again["line"]])
        self.assertEqual(found[0]["cite"][-1], "objected to at L%d" % again["line"])
        self.assertEqual(found[1]["cite"][-2:], ["replaces L%d" % objection["line"],
                                                 "replaces an objection to L%d" % decision["line"]])
        self.assertEqual(reader.answer(parsed, "Decision")["items"], [])
        self.assertEqual(reader.answer(parsed, "Correction")["items"], [])

    def test_an_objection_follows_a_chain_of_replacements(self):
        # The decision is replaced, and its replacement again, by lines written above them
        # in the file; the objection is replaced twice as well. Neither chain touches the other.
        def chains(body):
            if not body.get("lines"):
                return
            replace(body, "Syncing over mobile data would drain", "Counts sync when the tablet")
            replace(body, "Who signs off a count", "Syncing over mobile data would drain")
            replace(body, "spare tablet is kept", "The boat's network drops")
            replace(body, "Raise the retry limit", "spare tablet is kept")
            observation(body, "Raise the retry limit")["provenance"] = "stated"
            for words in ("Syncing over mobile data would drain", "Who signs off a count",
                          "spare tablet is kept", "Raise the retry limit"):
                observation(body, words)["valid"]["from"] = "2026-11-20"
        parsed = reader.parse(copy(client=Changed(chains)).text)
        found = reader.answer(parsed, "Disputed")["items"]
        self.assertEqual([item["line"] for item in found],
                         [line("Who signs off a count")["line"], line("Raise the retry limit")["line"]])
        self.assertIn("replaces a line objected to at L%d" % line("Raise the retry limit")["line"],
                      found[0]["cite"])
        self.assertIn("replaces an objection to L%d" % line("Counts sync when the tablet")["line"],
                      found[1]["cite"])
        self.assertEqual(reader.answer(parsed, "Decision")["items"], [])

    def test_a_dropped_dispute_keeps_every_answer_open(self):
        # The only current decision is disputed; when it does not fit, "no decision" is not an answer.
        seen = set()
        for budget in range(1000, copy().bytes + 1, 3):
            try:
                parsed = reader.parse(copy(budget=budget).text)
            except ce.Nothing:
                continue
            found = reader.answer(parsed, "Decision")
            fits = line("Counts sync when the tablet")["line"] in [item["line"] for item in parsed["items"]]
            self.assertEqual(found["items"], [])
            if not fits:
                self.assertEqual((found["complete"], "Disputed" in found["of_any_kind_left_out"]), (False, True))
            seen.add(fits)
        self.assertEqual(seen, {True, False})
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(out):
            path = os.path.join(directory, "c.md")
            ce.write(path, copy(budget=1200).text)
            self.assertEqual(reader.main([path, "Decision"]), 1)
        self.assertIn("Left out of this copy under such a kind: Disputed, Unconfirmed. "
                      "One of them can be of this kind. This may not be all of them.", out.getvalue())

    def test_an_inherited_dispute_is_settled_by_replacing_both_ends(self):
        # The decision was replaced while objected to, so its replacement is disputed. One
        # stated line then replaces that replacement and the objection: nothing is left open.
        def replaced_first(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "Counts sync when the tablet")
                observation(body, "spare tablet is kept")["valid"]["from"] = "2026-11-20"

        def settled(body):
            if body.get("lines"):
                replaced_first(body)
                observation(body, "Raise the retry limit").update(
                    provenance="stated", valid={"from": "2026-11-21"})
                replace(body, "Raise the retry limit", "spare tablet is kept", "The boat's network drops")
        parsed = reader.parse(copy(client=Changed(replaced_first)).text)
        self.assertEqual([item["line"] for item in reader.answer(parsed, "Disputed")["items"]],
                         [line("spare tablet is kept")["line"], line("The boat's network drops")["line"]])
        parsed = reader.parse(copy(client=Changed(settled)).text)
        self.assertEqual(reader.answer(parsed, "Disputed")["items"], [])
        found = reader.answer(parsed, "Decision")
        self.assertEqual([(item["kind"], item["line"]) for item in found["items"]],
                         [("Corrected decision", line("Raise the retry limit")["line"])])
        self.assertTrue(found["complete"])
        self.assertNotIn("objected", " ".join(found["items"][0]["cite"]))

    def test_only_a_stated_line_in_force_settles_a_dispute(self):
        # A guess that replaces the decision and the objection settles nothing, and neither
        # does a stated line before its day.
        decision, objection, guess = (line(words)["line"] for words in (
            "Counts sync when the tablet", "The boat's network drops", "Raise the retry limit"))

        def by(provenance, start):
            def change(body):
                if body.get("lines"):
                    observation(body, "Raise the retry limit").update(provenance=provenance, valid={"from": start})
                    replace(body, "Raise the retry limit", "Counts sync when the tablet", "The boat's network drops")
            return Changed(change)
        for client, held in ((by("inferred", "2026-11-21"), [decision, guess, objection]),
                             (by("stated", "2026-12-02"), [decision, objection]),
                             (by("stated", "2026-12-01"), [])):
            parsed = reader.parse(copy(client=client).text)
            self.assertEqual([item["line"] for item in reader.answer(parsed, "Disputed")["items"]], held)
            self.assertEqual([item["line"] for item in reader.answer(parsed, "Decision")["items"]],
                             [] if held else [guess])

    def test_a_dispute_is_not_settled_through_a_line_that_replaces_nothing(self):
        # One stated line in force replaces the objection, and reaches the decision only
        # through a change still to come or a guess (or the other way round). On the day it
        # has replaced one side alone.
        decision, objection, last = (line(words)["line"] for words in (
            "Counts sync when the tablet", "The boat's network drops", "Raise the retry limit"))

        def through(side, other, provenance, start):
            def change(body):
                if body.get("lines"):
                    replace(body, "spare tablet is kept", side)
                    observation(body, "spare tablet is kept").update(provenance=provenance, valid={"from": start})
                    observation(body, side)["valid"]["to"] = start
                    observation(body, "Raise the retry limit").update(provenance="stated", valid={"from": "2026-11-21"})
                    replace(body, "Raise the retry limit", "spare tablet is kept", other)
            return Changed(change)
        sides = ("Counts sync when the tablet", "The boat's network drops")
        for side, other in (sides, sides[::-1]):
            for provenance, start in (("stated", "2027-01-11"), ("inferred", "2026-11-20")):
                with self.subTest(side=side, provenance=provenance):
                    parsed = reader.parse(copy(client=through(side, other, provenance, start)).text)
                    disputed = [item["line"] for item in reader.answer(parsed, "Disputed")["items"]]
                    # The side behind the link still holds, and the last line stands for the other.
                    self.assertIn(decision if side == sides[0] else objection, disputed)
                    self.assertIn(last, disputed)
                    self.assertEqual(reader.answer(parsed, "Decision")["items"], [])
                    self.assertEqual(reader.answer(parsed, "Correction")["items"], [])
        # The same chain with a stated link in force settles it.
        parsed = reader.parse(copy(client=through(sides[0], sides[1], "stated", "2026-11-20")).text)
        self.assertEqual(reader.answer(parsed, "Disputed")["items"], [])
        self.assertEqual([item["line"] for item in reader.answer(parsed, "Decision")["items"]], [last])

    def test_a_line_stands_for_an_objection_through_a_guess(self):
        # A guess replaces the objection, and a stated line replaces the guess and nothing
        # else. The guess replaced nothing, but the stated line still comes after the objection.
        def chain(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "The boat's network drops")
                observation(body, "spare tablet is kept").update(provenance="inferred", valid={"from": "2026-11-20"})
                observation(body, "Raise the retry limit").update(provenance="stated", valid={"from": "2026-11-21"})
                replace(body, "Raise the retry limit", "spare tablet is kept")
        parsed = reader.parse(copy(client=Changed(chain)).text)
        found = {item["line"]: item["cite"] for item in reader.answer(parsed, "Disputed")["items"]}
        decision, objection, last = (line(words)["line"] for words in (
            "Counts sync when the tablet", "The boat's network drops", "Raise the retry limit"))
        self.assertEqual(sorted(found), [decision, last, objection])
        self.assertEqual(found[last][-1], "replaces an objection to L%d" % decision)
        self.assertEqual(found[decision][-1], "objected to at L%d, L%d" % (last, objection))
        self.assertEqual(reader.answer(parsed, "Correction")["items"], [])

    def test_a_reworded_objection_is_settled_with_the_decision(self):
        # The objection is replaced alone, and its replacement then together with the decision.
        def both(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "The boat's network drops")
                observation(body, "spare tablet is kept")["valid"]["from"] = "2026-11-20"
                observation(body, "Raise the retry limit").update(
                    provenance="stated", valid={"from": "2026-11-21"})
                replace(body, "Raise the retry limit", "spare tablet is kept", "Counts sync when the tablet")
        parsed = reader.parse(copy(client=Changed(both)).text)
        self.assertEqual(reader.answer(parsed, "Disputed")["items"], [])
        self.assertEqual([(item["kind"], item["line"]) for item in reader.answer(parsed, "Decision")["items"]],
                         [("Corrected decision", line("Raise the retry limit")["line"])])

    def test_an_objection_to_a_line_elsewhere_is_named_by_its_id(self):
        def elsewhere(body):
            if body.get("lines"):
                gone = observation(body, "The boat's network drops")["pointers"][0]
                gone.update(line_id="0123456789ab")
                replace(body, "spare tablet is kept", "The boat's network drops")
                observation(body, "spare tablet is kept")["valid"]["from"] = "2026-11-20"
        parsed = reader.parse(copy(client=Changed(elsewhere)).text)
        found = reader.answer(parsed, "Disputed")["items"]
        self.assertEqual([item["line"] for item in found], [line("spare tablet is kept")["line"]])
        self.assertEqual(found[0]["cite"][-1], "replaces an objection to `#^0123456789ab`")

    def test_a_correction_of_mixed_lines_keeps_the_answer_open(self):
        # A stated line replaces the action and a question. The copy cannot call it an
        # action, and the reader does not call "no action" the whole answer.
        def mixed(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "Rehearse a full day offline", "Who signs off a count")
                observation(body, "spare tablet is kept")["valid"]["from"] = "2026-11-20"
        whole = copy(client=Changed(mixed))
        parsed = reader.parse(whole.text)
        found = reader.answer(parsed, "Next action")
        self.assertEqual((found["items"], found["of_any_kind_here"], found["complete"]),
                         ([], ["Correction", "Disputed", "Unconfirmed"], True))
        self.assertEqual(reader.answer(parsed, "Correction")["of_any_kind_here"], ["Disputed", "Unconfirmed"])
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(out):
            ce.write(os.path.join(directory, "c.md"), whole.text)
            self.assertEqual(reader.main([os.path.join(directory, "c.md")]), 1)
        self.assertIn("In this copy under a kind that does not say what a line is about: Correction, "
                      "Disputed, Unconfirmed. One of them can be of this kind.", out.getvalue())
        dropped = 0
        for budget in range(700, whole.bytes):
            try:
                parsed = reader.parse(copy(budget=budget, client=Changed(mixed)).text)
            except ce.Nothing:
                continue
            if "Correction" in parsed["over_budget"]:
                found = reader.answer(parsed, "Next action")
                self.assertEqual((found["complete"], "Correction" in found["of_any_kind_left_out"]), (False, True))
                dropped += 1
        self.assertGreater(dropped, 100)

    def test_a_dispute_is_not_hidden_by_a_guessed_replacement(self):
        def guessed(body):
            if body.get("lines"):
                replace(body, "spare tablet is kept", "Counts sync when the tablet")
                observation(body, "spare tablet is kept")["provenance"] = "inferred"
        found = read(copy(client=Changed(guessed)), "Disputed")["items"]
        self.assertEqual([item["line"] for item in found],
                         [line(words)["line"] for words in ("Counts sync when the tablet", "spare tablet is kept",
                                                            "The boat's network drops")])
        self.assertEqual(found[0]["cite"][-2:],
                         ["objected to at L%d" % line("The boat's network drops")["line"],
                          "replaced only by a line nobody stated, or by one outside this note"])

    def test_an_endorsement_is_shown_and_promotes_nothing(self):
        guess = line("Raise the retry limit")

        def endorse(body):
            if body.get("lines"):
                observation(body, "spare tablet is kept").update(category="endorsed", pointers=[
                    {"type": "endorses", "target": "Tern", "line_id": guess["line_id"], "resolved": True}])

        made = copy(client=Changed(endorse))
        found = read(made, "Unconfirmed")["items"]
        self.assertEqual([item["line"] for item in found], [guess["line"]])
        self.assertIn("endorsed at L%d" % line("spare tablet is kept")["line"], found[0]["cite"])
        self.assertIn("1 of another kind,", made.text)
        self.assertNotIn("endorsed`", made.text)

        def guessed(body):                               # nobody stated this endorsement
            if body.get("lines"):
                endorse(body)
                observation(body, "spare tablet is kept")["provenance"] = "inferred"
        found = read(copy(client=Changed(guessed)), "Unconfirmed")["items"]
        self.assertEqual([item["line"] for item in found][:1], [guess["line"]])
        self.assertNotIn("endorsed", " ".join(found[0]["cite"]))
        self.assertNotIn(guess["line_id"], [item["line_id"] for item in read(made)["items"]])

    def test_a_correction_that_points_nowhere_needs_review(self):
        def lost(body):
            if body.get("lines"):
                pointer = observation(body, "Rehearse a full day offline")["pointers"][0]
                pointer.update(line_id="0" * 12, resolved=False)
        made = copy(client=Changed(lost))
        found = read(made, "Needs review")
        self.assertEqual([item["line"] for item in found["items"]], [line("Rehearse a full day offline")["line"]])
        self.assertIn("replaces `#^000000000000`, which is not there", found["items"][0]["cite"])


class Omitted(unittest.TestCase):
    def test_what_is_left_out_is_counted_and_not_there(self):
        made = copy()
        for words in ABSENT:
            self.assertNotIn(words, made.text)
        self.assertIn("\nLeft out: 1 replaced or ended, 1 not yet in force, 1 of another kind, "
                      "0 over the byte budget. Unresolved above: 4. Not copied: the note's other "
                      "text, sources, linked notes.\n", made.text)
        self.assertEqual(reader.parse(made.text)["unresolved"],
                         sum(kind in ce.UNRESOLVED for kind, _ in HOLDS))

    def test_a_category_of_a_line_left_out_is_not_copied(self):
        def secret(body):
            if body.get("lines"):
                observation(body, "spare tablet is kept")["category"] = "ask priya, door code 4471"
        made = copy(client=Changed(secret))
        self.assertIn("1 of another kind,", made.text)
        for words in ("priya", "4471"):
            self.assertNotIn(words, made.text)
            self.assertNotIn(words, made.describe())

    def test_another_project_gives_only_its_own(self):
        made = ce.export(Replay(ce.RESPONSES), "projects/gannet.md", DAY, DAY)
        found = read(made)
        self.assertEqual([item["text"] for item in found["items"]],
                         ["[next] Order forty more ring pliers #stated (by:jonas 2026-11-09) "
                          "src:[[Gannet plan]] @m2 (2026-11-09)"])
        self.assertEqual((found["note"], found["complete"]), ("projects/gannet.md", True))
        for words in ("Tern", "tablet", "Rehearse"):
            self.assertNotIn(words, made.text)

    def test_every_observation_line_is_copied_or_counted(self):
        made_copies = 0
        for day in ("2026-11-04", "2026-11-13", DAY, "2027-02-01"):
            for decision in (None, line("Counts sync when the tablet")["line_id"]):
                for budget in (1100, 1500, ce.BUDGET):
                    with self.subTest(day=day, decision=decision, budget=budget):
                        try:
                            made = copy(day, budget=budget, decision=decision)
                        except ce.Nothing:
                            continue
                        made_copies += 1
                        counts = [int(n) for n in re.findall(r"(\d+) (?:replaced|not|of|holding|over)",
                                                             reader.parse(made.text)["left_out"])]
                        self.assertEqual(len(reader.parse(made.text)["items"]) + sum(counts),
                                         len(OBSERVATIONS))
        self.assertGreaterEqual(made_copies, 20)

    def test_the_preview_names_what_the_copy_names(self):
        made = copy()
        told = made.describe()
        names = set(WIKI.findall(made.text))
        self.assertEqual(names, {"Tern", "Tern kickoff"})
        for name in names:
            self.assertIn(name, told)
        for who in ("person:mira", "person:jonas", "agent:wren"):
            self.assertIn(who, told)
        self.assertIn("code://example.test/tidewater/tern/src/queue.rs", told)
        self.assertIn("7 lines of projects/tern.md", told)
        self.assertIn("3 other observation lines of the note", told)
        self.assertNotIn("Gannet", told)             # named only on a line that is left out

    def test_a_source_the_caller_cannot_open_is_named_as_such(self):
        def hidden(body):
            if body.get("lines"):
                observation(body, "Who signs off a count")["sources"][0]["resolved"] = False
        made = copy(client=Changed(hidden))
        self.assertIn("source not found: `Tern kickoff`", read(made, "Open question")["items"][0]["cite"])
        self.assertIn("Tern kickoff (not found by this caller)", made.describe())

    def test_an_objection_outlives_the_budget_and_the_thread(self):
        decision, objection = line("Counts sync when the tablet"), line("The boat's network drops")
        seen = 0
        for budget in range(1000, copy().bytes + 1, 7):
            try:
                items = reader.parse(copy(budget=budget).text)["items"]
            except ce.Nothing:
                continue
            kinds = {item["line"]: item["kind"] for item in items}
            if decision["line"] in kinds:
                self.assertEqual(kinds[decision["line"]], "Disputed")
                seen += objection["line"] not in kinds
        self.assertGreater(seen, 0)                  # some budget holds the decision and not the objection
        only = reader.parse(copy(decision=decision["line_id"]).text)
        self.assertEqual([(item["line"], item["kind"]) for item in only["items"]],
                         [(decision["line"], "Disputed"), (objection["line"], "Disputed")])
        self.assertEqual(only["outside_scope"], len(OBSERVATIONS) - 2)
        self.assertFalse(reader.answer(only, "Next action")["complete"])

    def test_one_line_through_the_command(self):
        action = line("Rehearse a full day offline")
        with tempfile.TemporaryDirectory() as directory:
            out = os.path.join(directory, "one.md")
            code, shown, _ = run("--decision", action["line_id"], "--out", out, answer="export\n")
            self.assertEqual(code, 0)
            with open(out, encoding="utf-8", newline="") as f:
                parsed = reader.parse(f.read())
        self.assertEqual([item["line"] for item in parsed["items"]], [action["line"]])
        self.assertIn("1 line of projects/tern.md, word for word, with the tags written on it", shown)
        self.assertIn("9 other observation lines of the note", shown)
        code, shown, err = run("--decision", "0" * 12)
        self.assertEqual((code, shown), (2, ""))
        self.assertIn("no observation line with the id 000000000000", err)

    def test_a_line_is_trimmed_as_the_server_trims_it(self):
        # U+001C is white space to Python and not to the server, which hashes it with the line.
        ending = "[todo] Raise the limit #inferred (by:wren 2026-11-06) (2026-11-06)\x1c"
        made = copy(client=Changed(lambda body: body.get("lines") and reword(body, "Raise the retry limit", ending)))
        self.assertIn("1 holding a line break (Unconfirmed)", made.text)

    def test_one_line_alone(self):
        action = line("Rehearse a full day offline")
        made = copy(decision=action["line_id"])
        self.assertIn("Scope: line `#^%s` and the lines of this note tied to it by a pointer."
                      % action["line_id"], made.text)
        self.assertEqual([item["line"] for item in reader.parse(made.text)["items"]], [action["line"]])
        self.assertIn("1 replaced or ended, 0 not yet in force, 8 not tied to the chosen line", made.text)
        with self.assertRaisesRegex(ce.ExportError, "no observation line with the id 000000000000"):
            copy(decision="0" * 12)

    def test_a_note_in_parts_is_the_same_note(self):
        whole = ce.read_note(Replay(ce.RESPONSES), "Tern")
        parts = ce.read_note(Replay(ce.RESPONSES), "Tern", page=SMALL_PAGE)
        by_path = ce.read_note(Replay(ce.RESPONSES), "projects/tern.md")
        for other in (parts, by_path):
            self.assertEqual(ce.Export(other, DAY, DAY, "person:mira").text, copy().text)
        self.assertEqual(len(whole.lines), len(OBSERVATIONS))

    def test_a_long_note_is_read_in_smaller_parts(self):
        # The fake pages as the server does: at five lines it gives what the recording holds.
        recorded, fake = Replay(ce.RESPONSES), Paged()
        args = {"note": "Tern", "verbosity": "detailed", "max_lines": SMALL_PAGE}
        while True:
            _, want = recorded.call("read", args)
            self.assertEqual(fake.call("read", args)[1], want)
            if not want["truncated"]:
                break
            args = dict(args, note="projects/tern.md", vault="team/survey", lines=want["next"])
        short = Paged(most=3)
        self.assertEqual(ce.Export(ce.read_note(short, "Tern"), DAY, DAY, "person:mira").text, copy().text)
        self.assertEqual(sorted(set(short.pages), reverse=True), [2000, 500, 125, 31, 7, 1])
        with self.assertRaisesRegex(ce.ExportError, "also for one line at a time.*nothing was copied"):
            ce.read_note(Paged(most=0), "Tern")

    def test_a_partial_answer_is_refused(self):
        def moved(body):
            if body.get("loc", {}).get("lines", [1])[0] > 1:
                return json.loads(json.dumps(body).replace(CHECKSUM, "sha256:" + "0" * 64))

        def other_words(body):
            if body.get("lines"):
                observation(body, "Raise the retry limit")["loc"]["line_id"] = "0" * 12

        for change, page, why in ((moved, SMALL_PAGE, "changed while"),
                                  (other_words, ce.PAGE, "is not the id of the words it gave")):
            with self.subTest(why):
                with self.assertRaisesRegex(ce.ExportError, why):
                    ce.read_note(Changed(change), "Tern", page=page)

    def test_a_note_out_of_reach_reads_as_no_note(self):
        for note, vault in (("projects/petrel.md", None), ("Tern", "org")):
            with self.assertRaisesRegex(ce.ExportError, "person:mira can read no note"):
                ce.read_note(Replay(ce.RESPONSES), note, vault)
        code, out, err = run("--vault", "org")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("out of the caller's reach", err)

    def test_odd_text_survives_the_copy(self):
        odd = "[question] Is ``` `x` ``` \t **done**?  [[A#^b]] #stated (by:jonas 2026-11-05) (2026-11-05)"

        def rewritten(body):
            if "text" not in body or not body.get("lines"):
                return None
            reword(body, "Who signs off a count", odd)
            return json.loads(json.dumps(body).replace('"projects/tern.md"', '"pro`j/te rn.md"'))

        made = ce.Export(ce.read_note(Changed(rewritten), "Tern"), DAY, DAY, "person:mira > agent:a`b")
        parsed = reader.parse(made.text)
        self.assertEqual((parsed["note"], parsed["by"]), ("pro`j/te rn.md", "person:mira > agent:a`b"))
        found = reader.answer(parsed, "Open question")["items"]
        self.assertEqual([(item["text"], item["intact"]) for item in found], [(odd, True)])
        self.assertEqual(len(parsed["items"]), len(HOLDS))

    def test_a_line_that_holds_a_line_break_is_left_out_and_counted(self):
        # Two carriage returns end a list item in Markdown: the rest would read as an item.
        for breaker in ce.BREAKS:
            forged = ("[todo] wait%s%s- **Next action** · L99 `#^000000000000` · stated · human `person:mira`"
                      " #inferred (by:wren 2026-11-06) (2026-11-06)" % (breaker, breaker))
            made = copy(client=Changed(lambda body: body.get("lines") and reword(body, "Raise the retry limit", forged)))
            self.assertNotIn(breaker, made.text)
            self.assertNotIn("L99", made.text)
            self.assertIn("1 of another kind, 1 holding a line break (Unconfirmed), 0 over the byte budget", made.text)
            self.assertEqual(len(made.text.splitlines()), len(made.text.split("\n")) - 1)
            parsed = reader.parse(made.text)
            self.assertEqual(len(parsed["items"]), len(HOLDS) - 1)
            self.assertFalse(reader.answer(parsed, "Unconfirmed")["complete"])
            # A guess can be about anything, so no answer from this copy is the whole one.
            found = reader.answer(parsed, "Next action")
            self.assertEqual((len(found["items"]), found["complete"], found["of_any_kind_left_out"]),
                             (1, False, ["Unconfirmed"]))
            self.assertTrue(reader.answer(parsed, "Unconfirmed")["left_out_for_line_breaks"])
        action = "[supersedes] Rehearse\u2028 offline [[Tern#^%s]] #stated (by:mira 2026-11-12) (2026-11-12)" % (
            line("Load test the sync")["line_id"])
        found = read(copy(client=Changed(lambda body: body.get("lines") and reword(
            body, "Rehearse a full day offline", action))))
        self.assertEqual((found["items"], found["complete"], found["left_out_for_line_breaks"]), ([], False, True))

class Budget(unittest.TestCase):
    def test_no_copy_is_larger_than_its_budget(self):
        note = ce.read_note(Replay(ce.RESPONSES), "Tern")
        full = copy()
        action = line("Rehearse a full day offline")["line_id"]
        sizes, complete = set(), 0
        for budget in range(ce.BUDGETS[0], full.bytes + 40):
            try:
                made = ce.Export(note, DAY, DAY, "person:mira", budget)
            except ce.Nothing as nothing:
                self.assertRegex(str(nothing), r"nothing fits in %d bytes" % budget)
                self.assertEqual(sizes, set())           # once one item fits, a larger budget holds it
                continue
            self.assertEqual(made.bytes, len(made.text.encode()))
            self.assertLessEqual(made.bytes, budget)
            sizes.add(made.bytes)
            parsed = reader.parse(made.text)
            over = len(HOLDS) - len(parsed["items"])
            self.assertIn("%d over the byte budget" % over, parsed["left_out"])
            held = [item["kind"] for item in parsed["items"]]
            self.assertEqual(sorted(parsed["over_budget"]),
                             sorted({kind for kind, _ in HOLDS if [k for k, _ in HOLDS].count(kind)
                                     > held.count(kind)}))
            # The next tool is never handed a wrong action, or a silence that reads as none,
            # and is told whenever something that could be an action did not fit.
            found = reader.answer(parsed, "Next action")
            self.assertIn([item["line_id"] for item in found["items"]], ([action], []))
            self.assertEqual(found["left_out_for_space"], not found["items"])
            self.assertEqual(found["of_any_kind_left_out"],
                             sorted(set(parsed["over_budget"]) & set(reader.ANY_CATEGORY)))
            self.assertEqual(found["complete"], bool(found["items"]) and not found["of_any_kind_left_out"])
            decisions = reader.answer(parsed, "Decision")
            self.assertEqual(decisions["items"], [])
            self.assertEqual(decisions["complete"], "Disputed" not in parsed["over_budget"]
                             and "Unconfirmed" not in parsed["over_budget"])
            complete += found["complete"]
        self.assertEqual(max(sizes), full.bytes)
        self.assertGreater(len(sizes), len(HOLDS) - 1)
        # Complete at the 40 budgets that hold everything, and where only a file or a
        # rejected alternative did not fit; not where a dispute or a guess did not.
        self.assertTrue(40 < complete < len(range(min(sizes), full.bytes + 40)))

    def test_the_budget_counts_bytes(self):
        full = copy()
        self.assertIn("Sørvágur", full.text)
        self.assertGreater(full.bytes, len(full.text))
        self.assertEqual(copy(budget=full.bytes).text, full.text)
        short = copy(budget=full.bytes - 1)
        self.assertLess(len(short.included), len(full.included))
        self.assertLessEqual(short.bytes, full.bytes - 1)

    def test_the_budget_has_bounds(self):
        for budget in (ce.BUDGETS[0] - 1, ce.BUDGETS[1] + 1, 0, -5):
            with self.assertRaisesRegex(ce.ExportError, "256 to 65536"):
                copy(budget=budget)
        code, out, err = run("--budget", "300")
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"Nothing was written: nothing fits in 300 bytes: the heading, the "
                              r"warning and the report take \d+ and the smallest item \d+\.")

    def test_the_default_is_4096_bytes(self):
        code, out, _ = run()
        self.assertEqual(code, 0)
        self.assertIn("the copy: %d of at most 4096 bytes" % copy().bytes, out)


class WrittenOnlyWhenConfirmed(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.out = os.path.join(self.directory, "context.md")

    def test_a_preview_writes_nothing(self):
        code, out, err = run()
        made = copy()
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("PREVIEW. Nothing has been written, and nothing is sent.\n"))
        self.assertIn("\n" + made.text + "---------- end of the copy", out)
        self.assertIn("Digest of the copy: %s\n" % made.digest, out)
        self.assertEqual(os.listdir(self.directory), [])

    def test_anything_but_export_cancels(self):
        for answer in ("", "\n", "no\n", "yes\n", "y\n", "Export\n", "export it\n", "exporting\n"):
            with self.subTest(answer):
                code, out, _ = run("--out", self.out, answer=answer)
                self.assertEqual(code, 1)
                self.assertTrue(out.endswith("Cancelled. Nothing was written.\n"))
                self.assertEqual(os.listdir(self.directory), [])

    def test_an_interrupt_cancels(self):
        stdin = mock.Mock()
        stdin.readline.side_effect = KeyboardInterrupt
        code, out, _ = run("--out", self.out, stdin=stdin)
        self.assertEqual(code, 1)
        self.assertTrue(out.endswith("Cancelled. Nothing was written.\n"))
        self.assertEqual(os.listdir(self.directory), [])

    def test_export_writes_what_was_shown(self):
        code, out, _ = run("--out", self.out, answer="export\n")
        made = copy()
        self.assertEqual(code, 0)
        with open(self.out, "rb") as f:
            written = f.read()
        self.assertEqual(written, made.text.encode())
        self.assertEqual("sha256:" + hashlib.sha256(written).hexdigest(), made.digest)
        self.assertIn('Type "export" to write these %d bytes to %s.' % (len(written), self.out), out)
        self.assertTrue(out.endswith("Wrote %d bytes to %s.\n" % (len(written), self.out)))
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o600)
        self.assertEqual(os.listdir(self.directory), ["context.md"])
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(reader.main([self.out]), 0)
        self.assertIn("Rehearse a full day offline", shown.getvalue())

    def test_an_existing_file_is_never_replaced(self):
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("mine")
        for more in ((), ("--approve", copy().digest)):
            code, out, err = run("--out", self.out, *more, answer="export\n")
            self.assertEqual((code, out), (2, ""))
            self.assertIn("exists; nothing was written", err)
        with open(self.out, encoding="utf-8") as f:
            self.assertEqual(f.read(), "mine")
        with self.assertRaisesRegex(ce.ExportError, "exists"):       # also when it appears meanwhile
            ce.write(self.out, "other")

    def test_the_preview_spells_out_what_a_terminal_would_obey(self):
        # An escape sequence that hides text, a direction override, and five ways to write
        # nothing: a variation selector, a Hangul filler, a no-break space, a Braille blank
        # and a tag character.
        odd = ("[next] Wipe the tablets \x1b[8mnot\x1b[0m \u202etoday \ufe0f\u3164\u00a0\u2800\U000e0041 "
               "#stated (by:mira 2026-11-20) (2026-11-20)")
        with open(ce.RESPONSES, encoding="utf-8") as f:
            recorded = json.load(f)
        for row in recorded["responses"]:
            if row["body"].get("lines") and row["args"]["max_lines"] == ce.PAGE and row["args"]["note"] == "Tern":
                reword(row["body"], "Book the January boat days", odd)
                observation(row["body"], "Book the January boat days")["valid"]["from"] = "2026-11-20"
        changed = os.path.join(self.directory, "responses.json")
        with open(changed, "w", encoding="utf-8") as f:
            json.dump(recorded, f)
        code, out, _ = run("--recorded", changed, "--out", self.out, answer="export\n")
        self.assertEqual(code, 0)
        self.assertIn("Wipe the tablets \\u{1b}[8mnot\\u{1b}[0m \\u{202e}today "
                      "\\u{fe0f}\\u{3164}\\u{a0}\\u{2800}\\u{e0041} #stated", out)
        self.assertIn("The copy holds 8 characters that a terminal does not show, or obeys.", out)
        for ch in set(out):
            self.assertTrue(ch in "\n " or not ce.unseen(ch), repr(ch))
        with open(self.out, encoding="utf-8", newline="") as f:
            found = reader.answer(reader.parse(f.read()), "Next action")
        self.assertEqual([(item["text"], item["intact"]) for item in found["items"] if item["kind"] == "Next action"],
                         [(odd, True)])
        self.assertNotIn("a terminal does not show", run()[1])

    def test_errors_and_the_reader_spell_out_the_same_characters(self):
        code, out, err = run("--decision", "ab\x1b[8m")
        self.assertEqual(code, 2)
        self.assertIn("no observation line with the id ab\\u{1b}[8m", err)
        self.assertNotIn("\x1b", err)
        hidden = "[next] Go \x1b[8mnowhere\x1b[0m #stated (by:mira 2026-11-20) (2026-11-20)"
        made = copy("2027-02-01", client=Changed(lambda body: body.get("lines") and reword(
            body, "Book the January boat days", hidden)))
        shown = io.StringIO()
        ce.write(self.out, made.text)
        with contextlib.redirect_stdout(shown):
            reader.main([self.out])
            reader.main([self.out, "--json"])
        self.assertIn("Go \\u{1b}[8mnowhere\\u{1b}[0m #stated", shown.getvalue())
        self.assertIn("Go \\u001b[8mnowhere", shown.getvalue())
        self.assertNotIn("\x1b", shown.getvalue())

    def test_a_name_with_the_cite_mark_in_it_stays_one_part(self):
        def named(body):
            if body.get("lines"):
                observation(body, "Who signs off a count").update(
                    sources=[{"target": "plan · v2 `draft`", "at": None, "resolved": False}], unsourced=None)
        parsed = reader.parse(copy(client=Changed(named)).text)
        cite = reader.answer(parsed, "Open question")["items"][0]["cite"]
        self.assertEqual(cite[-1], "source not found: `` plan · v2 `draft` ``")
        self.assertEqual(reader.cite_parts("a `x · y` · b ``c ` · d`` · e ` f"), ["a `x · y`", "b ``c ` · d``", "e ` f"])

    def test_a_copy_cut_inside_a_character_is_refused_in_words(self):
        with open(self.out, "wb") as f:
            f.write(copy().text.encode()[:-40] + "ø".encode()[:1])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(reader.main([self.out]), 2)
        self.assertEqual(err.getvalue(), "reader: the copy is not UTF-8 text, or was cut inside a character\n")

    def test_a_recording_that_is_not_one_is_an_error_and_no_traceback(self):
        broken = os.path.join(self.directory, "responses.json")
        with open(broken, "w", encoding="utf-8") as f:
            f.write("not json")
        code, out, err = run("--recorded", broken, "--out", self.out, answer="export\n")
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("context_export: "))
        self.assertEqual(os.listdir(self.directory), ["responses.json"])

    def test_approval_is_of_one_text(self):
        made = copy()
        other = copy("2026-11-11")
        code, out, _ = run("--out", self.out, "--approve", other.digest, answer="export\n")
        self.assertEqual(code, 1)
        self.assertIn("Not written. What would be copied now is not what you approved", out)
        self.assertNotIn("Rehearse", out)
        self.assertEqual(os.listdir(self.directory), [])
        code, out, _ = run("--out", self.out, "--approve", made.digest)
        self.assertEqual(code, 0)
        self.assertNotIn('Type "export"', out)
        with open(self.out, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), made.text)

    def test_a_failed_write_leaves_no_file(self):
        with mock.patch("os.fdopen", side_effect=OSError("disk full")):
            code, _, err = run("--out", self.out, answer="export\n")
        self.assertEqual(code, 2)
        self.assertIn("disk full", err)
        self.assertEqual(os.listdir(self.directory), [])

    def test_the_command_needs_a_root_or_the_recording(self):
        for argv in (["Tern"], ["--root", "r", "Tern"], ["--replay", "--root", "r", "--as", "person:mira", "Tern"],
                     ["--replay", "Tern", "--approve", "sha256:0"], ["--replay", "Tern", "--on", "2026-13-01"],
                     ["--replay", "Tern", "--on", "20261201"]):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ce.main(argv)


class TheCopyIsOnItsOwn(unittest.TestCase):
    def test_every_copy_says_it_does_not_follow_the_memory(self):
        warning = ("**This copy does not follow the memory.** Later corrections, and changes to who "
                   "may read `team/survey`, do not reach it. Check a line by its number and id "
                   "before acting on it.")
        note = ce.read_note(Replay(ce.RESPONSES), "Tern")
        for budget in (1000, 1300, ce.BUDGET):
            self.assertEqual(reader.parse(ce.Export(note, DAY, DAY, "person:mira", budget).text)["warning"],
                             warning)

    def test_the_preview_says_what_cannot_be_taken_back(self):
        _, out, _ = run()
        told = out[out.index("---------- end of the copy"):]
        for words in ("Exograph cannot change or take back a copy.",
                      "If a line is corrected, or someone loses access\n  to team/survey, the copy "
                      "still says this, and whoever holds it can still read it.",
                      "Give it only to\n  people and tools that may read these lines today. Pasting it "
                      "into a hosted assistant gives\n  it to that provider.",
                      "Only the text above, and so will anyone it is passed on to.",
                      "It cannot look anything up.",
                      "This command sends nothing anywhere."):
            self.assertIn(words, told)

    def test_a_changed_copy_is_noticed(self):
        made = copy()
        changed = made.text.replace("Rehearse a full day offline", "Skip the rehearsal")
        found = reader.answer(reader.parse(changed), "Next action")
        self.assertEqual((found["complete"], found["altered_lines"]),
                         (False, [line("Rehearse a full day offline")["line"]]))
        for broken in (made.text[10:], made.text.replace("\nLeft out:", "\nLeft:"),
                       made.text.replace("- **Rejected** · L", "- **Rejected** L"), ""):
            with self.assertRaises(reader.NotACopy):
                reader.parse(broken)

    def test_a_copy_cut_short_is_not_read(self):
        text = copy().text
        for length in range(len(text)):
            with self.assertRaises(reader.NotACopy):
                reader.parse(text[:length])

    def test_the_id_vouches_for_the_words_and_nothing_else(self):
        # Stated in the README: a label changed by hand is taken as written.
        relabelled = copy().text.replace("- **Unconfirmed** ·", "- **Next action** ·")
        found = reader.answer(reader.parse(relabelled), "Next action")
        self.assertEqual((len(found["items"]), found["altered_lines"]), (2, []))

    def test_no_network_module_and_no_tool_but_read(self):
        allowed = {"argparse", "contextlib", "datetime", "hashlib", "os", "re", "shutil", "sys", "json",
                   "subprocess", "unicodedata", "tool_client"}
        for name in ("context_export.py", "tool_client.py", "reader.py"):
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                       for alias in node.names}
            modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            self.assertLessEqual(modules, allowed, name)
        client = Replay(ce.RESPONSES)
        client.call = mock.Mock(wraps=client.call)
        ce.export(client, "Tern", DAY, DAY)
        self.assertEqual({call.args[0] for call in client.call.call_args_list}, {"read"})
        import tool_client
        with self.assertRaisesRegex(ValueError, "note_append is not one of read"):
            tool_client.Session.call(mock.Mock(), "note_append", {})


if __name__ == "__main__":
    unittest.main()
