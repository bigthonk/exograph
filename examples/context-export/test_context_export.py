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
HOLDS = [("Next action", "Rehearse a full day offline"),
         ("Open question", "Who signs off a count"),
         ("Disputed", "Counts sync when the tablet"),
         ("Disputed", "The boat's network drops"),
         ("Affected file", "Queued counts are written by"),
         ("Rejected", "Syncing over mobile data would drain"),
         ("Unconfirmed", "Raise the retry limit")]
# In the vault and not for the next client: the replaced action, the one that starts in
# January, a fact, the note's own prose and relation, the other project, the source's text.
ABSENT = ["Load test the sync", "Book the January boat days", "spare tablet is kept", "Gannet",
          "Ask Jonas", "depends_on", "ring pliers", "4471", "Skerry"]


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
                             ("2027-01-11", ["Rehearse a full day offline", "Book the January boat days"])):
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

    def test_a_correction_of_two_kinds_is_only_a_correction(self):
        def mixed(body):
            if body.get("lines"):
                obs = observation(body, "Rehearse a full day offline")
                obs["pointers"].append(dict(obs["pointers"][0], line_id=line("Who signs off a count")["line_id"]))
        made = copy(client=Changed(mixed))
        self.assertEqual([item["line"] for item in read(made, "Correction")["items"]],
                         [line("Rehearse a full day offline")["line"]])
        self.assertEqual(read(made)["items"], [])

    def test_a_line_that_settles_an_objection_is_what_it_settles(self):
        decision, objection = line("Counts sync when the tablet"), line("The boat's network drops")
        settled = line("spare tablet is kept")

        def settle(body):
            if not body.get("lines"):
                return
            by = observation(body, "spare tablet is kept")
            by.update(category="supersedes", pointers=[
                {"type": "supersedes", "target": "Tern", "line_id": old["line_id"], "resolved": True}
                for old in (decision, objection)])
            for words in ("Counts sync when the tablet", "The boat's network drops"):
                old = observation(body, words)
                old["superseded_by"] = [by["loc"]]
                old["valid"]["to"] = by["valid"]["from"]

        parsed = reader.parse(copy(client=Changed(settle)).text)
        self.assertEqual([item["line"] for item in reader.answer(parsed, "Decision")["items"]],
                         [settled["line"]])
        self.assertEqual(reader.answer(parsed, "Disputed")["items"], [])
        before = reader.parse(copy("2026-11-11", client=Changed(settle)).text)
        self.assertEqual([item["line"] for item in reader.answer(before, "Decision")["items"]],
                         [decision["line"]])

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
        self.assertIn("1 of another kind (`endorsed`)", made.text)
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
        self.assertIn("\nLeft out: 1 replaced or ended, 1 not yet in force, 1 of another kind (`fact`), "
                      "0 over the byte budget. Unresolved above: 4. Not copied: the note's other "
                      "text, sources, linked notes.\n", made.text)
        self.assertEqual(reader.parse(made.text)["unresolved"],
                         sum(kind in ce.UNRESOLVED for kind, _ in HOLDS))

    def test_every_observation_line_is_copied_or_counted(self):
        for day in ("2026-11-04", "2026-11-13", DAY, "2027-02-01"):
            for decision in (None, line("Counts sync when the tablet")["line_id"]):
                for budget in (1100, 1500, ce.BUDGET):
                    with self.subTest(day=day, decision=decision, budget=budget):
                        try:
                            made = copy(day, budget=budget, decision=decision)
                        except ce.Nothing:
                            continue
                        counts = [int(n) for n in re.findall(r"(\d+) (?:replaced|not|of|over)",
                                                             reader.parse(made.text)["left_out"])]
                        self.assertEqual(len(reader.parse(made.text)["items"]) + sum(counts),
                                         len(OBSERVATIONS))

    def test_the_preview_names_what_the_copy_names(self):
        made = copy()
        told = made.describe()
        for name in set(ce.MENTION.findall(made.text)):
            self.assertIn(name.split("#^")[0], told)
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

    def test_a_partial_answer_is_refused(self):
        def cut(body):
            if body.get("lines"):
                observation(body, "Raise the retry limit")["cut"] = True

        def moved(body):
            if body.get("loc", {}).get("lines", [1])[0] > 1:
                return json.loads(json.dumps(body).replace(CHECKSUM, "sha256:" + "0" * 64))

        def other_words(body):
            if body.get("lines"):
                observation(body, "Raise the retry limit")["loc"]["line_id"] = "0" * 12

        for change, page, why in ((cut, ce.PAGE, "shortened"), (moved, SMALL_PAGE, "changed while"),
                                  (other_words, ce.PAGE, "does not agree with itself")):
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
        odd = "[question] Is ``` `x` ``` \u2028 **done**?  [[A#^b]] #stated (by:jonas 2026-11-05) (2026-11-05)"

        def rewritten(body):
            if "text" not in body or not body.get("lines"):
                return None
            was = line("Who signs off a count")
            text = body["text"].split("\n")
            text[was["line"] - 1] = "- " + odd
            body["text"] = "\n".join(text)
            obs = observation(body, "Who signs off a count")
            obs["loc"]["line_id"] = hashlib.sha256(odd.encode()).hexdigest()[:12]
            return json.loads(json.dumps(body).replace('"projects/tern.md"', '"pro`j/te rn.md"'))

        made = ce.Export(ce.read_note(Changed(rewritten), "Tern"), DAY, DAY, "person:mira > agent:a`b")
        parsed = reader.parse(made.text)
        self.assertEqual((parsed["note"], parsed["by"]), ("pro`j/te rn.md", "person:mira > agent:a`b"))
        found = reader.answer(parsed, "Open question")["items"]
        self.assertEqual([(item["text"], item["intact"]) for item in found], [(odd, True)])
        self.assertEqual(len(parsed["items"]), len(HOLDS))


class Budget(unittest.TestCase):
    def test_no_copy_is_larger_than_its_budget(self):
        note = ce.read_note(Replay(ce.RESPONSES), "Tern")
        full = copy()
        action = line("Rehearse a full day offline")["line_id"]
        sizes = set()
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
            self.assertEqual(sorted(parsed["over_budget"]),
                             sorted({kind for kind, _ in made.selection.items} -
                                    {kind for kind, _ in made.included} |
                                    {kind for kind in made.dropped if made.dropped[kind]}))
            # The next tool is never handed a wrong action, or a silence that reads as none.
            found = reader.answer(parsed, "Next action")
            self.assertTrue([item["line_id"] for item in found["items"]] == [action] and found["complete"]
                            or not found["items"] and found["left_out_for_space"])
        self.assertEqual(max(sizes), full.bytes)
        self.assertGreater(len(sizes), len(HOLDS) - 1)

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
        odd = "[next] Wipe the tablets \x1b[8mnot\x1b[0m \u202etoday\u2028 #stated (by:mira 2026-11-20) (2026-11-20)"
        with open(ce.RESPONSES, encoding="utf-8") as f:
            recorded = json.load(f)
        was = line("Rehearse a full day offline")
        for row in recorded["responses"]:
            body = row["body"]
            if not body.get("lines"):
                continue
            text = body["text"].split("\n")
            if len(text) < was["line"] or was["text"] not in text[was["line"] - 1]:
                continue
            text[was["line"] - 1] = "- " + odd
            body["text"] = "\n".join(text)
            obs = observation(body, "Rehearse a full day offline")
            obs["loc"]["line_id"] = hashlib.sha256(odd.encode()).hexdigest()[:12]
        changed = os.path.join(self.directory, "responses.json")
        with open(changed, "w", encoding="utf-8") as f:
            json.dump(recorded, f)
        code, out, _ = run("--recorded", changed, "--out", self.out, answer="export\n")
        self.assertEqual(code, 0)
        self.assertIn("Wipe the tablets \\u001b[8mnot\\u001b[0m \\u202etoday\\u2028 #stated", out)
        self.assertIn("The copy holds 4 characters that a terminal does not show, or obeys.", out)
        for ch in "\x1b\u202e\u2028":
            self.assertNotIn(ch, out)
        with open(self.out, encoding="utf-8", newline="") as f:
            found = reader.answer(reader.parse(f.read()), "Next action")
        self.assertEqual([(item["text"], item["intact"]) for item in found["items"]], [(odd, True)])
        self.assertNotIn("a terminal does not show", run()[1])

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
                      "Give it only to\n  people and tools that may read these lines today.",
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

    def test_nothing_here_can_send_or_write_to_the_memory(self):
        allowed = {"argparse", "datetime", "hashlib", "os", "re", "shutil", "sys", "json", "subprocess",
                   "unicodedata", "tool_client"}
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
