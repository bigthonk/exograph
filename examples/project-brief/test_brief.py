"""Set EXOGRAPH to the portable Rust executable. Without it only the offline tests run."""

import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from brief import At, Record, Refused, day_before, day_span, machine_wrote, printable, project_brief, text_of
from client import Session, ToolError, Unavailable
import compare
from sample import CALLER, ELSEWHERE, ON, REPO, SINCE, VAULT, Notes, decoy, source_text, story, write_root

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH")


def ident(pointer):
    """The id on the page of the line that `story` points at."""
    title, line = pointer.strip("[]").split("#^")
    return "project/%s.md#^%s" % (title.lower(), line)


class Offline(unittest.TestCase):
    def test_days_a_date_covers(self):
        self.assertEqual(day_span("2028-02"), ("2028-02-01", "2028-02-29"))
        self.assertEqual(day_span("2026-12"), ("2026-12-01", "2026-12-31"))
        self.assertEqual(day_span("2026"), ("2026-01-01", "2026-12-31"))
        self.assertEqual(day_span("2026-03-09"), ("2026-03-09", "2026-03-09"))
        self.assertEqual(day_span("9999"), ("9999-01-01", "9999-12-31"))
        self.assertEqual((day_before("2026-03-01"), day_before("0001-01-01")), ("2026-02-28", ""))

    def test_who_wrote_a_source(self):
        for head in ("origin: person", "type: workshop", "origin: 'Call'  # by phone", "type: source\norigin: thread"):
            self.assertIs(machine_wrote(head), False, head)
        for head in ("origin: GitHub Actions", "origin: Jenkins", "type: build log", "origin: ", "origin: 'ci", "origin:ci"):
            self.assertIsNone(machine_wrote(head), head)
        for head in ("origin: ci", "'type': bot", '"origin" : "automation"', "title: x\ntype: source\norigin: CI # x"):
            self.assertIs(machine_wrote(head), True, head)
        for head in ("title: The origin of the plan", "type: source", ""):
            self.assertIs(machine_wrote(head), False, head)
        for head in ("{type: source, origin: ci}", "origin: [ci]", "? origin\n: ci", "origin:\n  ci", "origin: &a ci", "a:\n  origin: ci"):
            self.assertIsNone(machine_wrote(head), head)

    def test_value_that_goes_on_in_the_next_line_is_not_one_word(self):
        for head in ("type: GitHub\n  Actions", "type: GitHub\n\tActions", "origin: ci\n  server", "origin: person\n\n  of the board",
                     "type: GitHub\n  # why\n  Actions", "type: source\norigin: call # by phone\n    and by mail", "type: ci\n\n \n  log\ntitle: x"):
            self.assertIsNone(machine_wrote(head), head)
        for head in ("type: source\n\norigin: thread", "type: source\n  # a comment\norigin: person", "type: source\n", "type: source\n \n"):
            self.assertIs(machine_wrote(head), False, head)
        self.assertIs(machine_wrote("origin: ci\n  # the build server\ntype: source"), True)

    def test_comparison_counts_what_is_there(self):
        words = [w for x in compare.FACTS.values() for w in x]
        self.assertEqual(compare.reach([" ".join(words)]), len(" ".join(words).encode()))
        self.assertIsNone(compare.reach(words[1:]))
        with patch.dict(compare.FACTS, absent=["a phrase that is not there"]):
            self.assertIsNone(compare.reach(words))

    def test_server_that_never_answers_is_stopped(self):
        with tempfile.TemporaryDirectory() as folder:
            slow = Path(folder) / "slow"
            slow.write_text("#!/bin/sh\nexec sleep 30\n")
            slow.chmod(0o755)
            begun = time.monotonic()
            with self.assertRaises(Unavailable):
                Session(slow, folder, [], seconds=0.2)
            self.assertLess(time.monotonic() - begun, 10)

    def test_no_control_or_bidi_reaches_a_terminal(self):
        self.assertEqual(printable("a\x1b[2J\u202eb\nc"), "a\\x1b[2J\\u202eb\\nc")

    def test_days_asked_for(self):
        for since, on in (("9 March", ON), ("2026-3-9", ON), (ON, SINCE), (SINCE, "2999-01-01")):
            with self.assertRaises(Refused):
                project_brief(None, VAULT, since, on)

    def test_client_only_reads(self):
        with self.assertRaises(ValueError):
            Session.call(None, "note_append", note="a.md")


@unittest.skipUnless(BINARY, "EXOGRAPH is not set")
class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.work, cls.made = Path(work.name), 0
        home = patch.dict(os.environ, HOME=work.name, XDG_CONFIG_HOME=work.name)
        home.start()                           # no settings of whoever runs the tests
        cls.addClassCleanup(home.stop)
        cls.at = story()[1]
        cls.root = cls.build()

    @classmethod
    def build(cls, notes=None, **more):
        cls.made += 1
        return write_root(cls.work / str(cls.made), BINARY, notes, **more)

    def ask(self, root=None, since=SINCE, on=ON, caller=CALLER, vault=VAULT, wrap=lambda c: c, **more):
        with Session(BINARY, root or self.root, caller, quiet=True) as client:
            return project_brief(wrap(client), vault, since, on, **more)

    def with_lines(self, change, **more):
        notes, at = story()
        change(notes, at)
        return self.build(notes, **more), at

    def with_source(self, change, name, data):
        root, at = self.with_lines(change)
        (root / "vaults" / VAULT / "sources" / name).write_bytes(data)
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        return root, at

    def basis_of(self, root, pointer):
        return self.ask(root, expand=ident(pointer))["item"]["basis"]

    # ---- the lead ----

    def test_lead(self):
        out = self.ask()
        lead = out["lead"]
        self.assertEqual((out["state"], out["evidence_cutoff"]), ("changed", ON))
        self.assertEqual(lead["id"], ident(self.at["new aim"]))
        self.assertEqual((lead["basis"], lead["status"], lead["kind"]), ("human", "current", "new"))
        self.assertEqual([x["id"] for x in lead["previous"]], [ident(self.at["aim"])])
        self.assertEqual(lead["previous"][0]["says"], "The guide leads along the shortest tour")
        source = lead["sources"][0]
        text = (self.root / "vaults" / VAULT / source["note"]).read_bytes()
        self.assertEqual(source["checksum"], "sha256:" + hashlib.sha256(text).hexdigest())
        self.assertEqual((source["at"], source["state"]), ("m3", "opened"))
        self.assertIn("along tours without stairs", source["passage"])
        self.assertNotIn("two languages", source["passage"])
        self.assertEqual(lead["next_steps"], [{"id": ident(self.at["next"]), "how": "rests on what was replaced",
                                               "says": "Record the tour of the east stairs"}])
        self.assertEqual(lead["unresolved"]["id"], ident(self.at["may rc3"]))

    def test_order_does_not_follow_the_clock(self):
        """The aim changed first in the period, and leads all the same."""
        out = self.ask()
        self.assertEqual([x["id"] for x in out["also_changed"]],
                         [ident(self.at["files"]), ident(self.at["closing"])])
        self.assertLess(out["lead"]["written"], out["also_changed"][0]["written"])

    def test_step_that_depends_on_a_change_comes_before_a_goal(self):
        def change(notes, at):
            notes["Plan"] = []
            notes.add("Plan", "next", "Cut the files of the east wing " + at["files"], "omar", "2026-03-13")
        root, at = self.with_lines(change)
        self.assertEqual(self.ask(root)["lead"]["id"], ident(at["files"]))

    def test_only_a_step_of_a_person_moves_the_lead(self):
        for tag, cite in (("stated", ("Build log 2026-03-13", "m1")), ("inferred", None), ("stated", None)):
            def change(notes, at):
                notes["Plan"] = []
                notes.add("Plan", "next", "Cut the audio files " + at["files"], "relay", "2026-03-14", cite, tag=tag)
            root, at = self.with_lines(change)
            out = self.ask(root)
            self.assertEqual((out["lead"]["id"], out["lead"]["next_steps"]), (ident(at["new aim"]), []))
            self.assertEqual(out["steps"]["new"], 1)

    def test_newest_step_says_who_stands_behind_it(self):
        """The text page as well as the JSON: a step that a machine or a guess gave is no person's plan."""
        for by, cite, tag, basis, words in (
                ("relay", ("Build log 2026-03-13", "m1"), "stated", "check", "Automated check. Not an approval"),
                ("relay", None, "inferred", "inference", "Inference. No person confirmed it"),
                ("relay", None, "stated", "unverified", "Said to be stated, but its source could not be checked"),
                ("omar", None, "stated", "human", "Stated, as recorded")):
            def change(notes, at):
                at["step"] = notes.add("Plan", "next", "Ship rc3", by, "2026-03-15", cite, tag=tag)
            root, at = self.with_lines(change)
            out = self.ask(root)
            self.assertEqual((out["steps"]["newest"]["id"], out["steps"]["newest"]["basis"]), (ident(at["step"]), basis))
            [row] = [x for x in text_of(out, "x").split("\n") if x.startswith("Steps ")]
            self.assertEqual(row, "Steps   1 new, 0 replaced. Newest: Ship rc3 (%s. %s)" % (ident(at["step"]), words))

    def test_correction_of_a_check_does_not_inherit_the_decision(self):
        def change(notes, at):
            notes["Plan"] = []
            notes.add("Plan", "next", "Update the signs " + at["new aim"], "omar", "2026-03-11")
            check = notes.add("Direction", "supersedes", "The route passed the build " + at["new aim"], "relay",
                              "2026-03-13", ("Build log 2026-03-13", "m1"))
            at["fix"] = notes.add("Direction", "supersedes", "No, that build failed " + check, "ines", "2026-03-14")
        root, at = self.with_lines(change)
        self.assertEqual(self.ask(root)["lead"]["id"], ident(at["new aim"]))
        item = self.ask(root, expand=ident(at["fix"]))["item"]
        self.assertEqual((item["previous"], item["still_stands"]), ([], [ident(at["new aim"])]))
        self.assertNotIn("rests on what was replaced", json.dumps(item))
        self.assertIn("it is about another kind of line", item["why_here"])

    def test_no_next_step_is_said(self):
        root, at = self.with_lines(lambda notes, at: notes.pop("Plan"))
        lead = self.ask(root)["lead"]
        self.assertEqual(lead["id"], ident(at["new aim"]))
        self.assertIn("no next step of a person links to it", lead["why_here"])

    def test_done_steps_are_no_decisions(self):
        def change(notes, at):
            notes.add("Plan", "supersedes", "Done, the east stairs are recorded " + at["next"], "omar", "2026-03-15")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual((out["steps"]["new"], out["steps"]["replaced"]), (0, 1))
        self.assertEqual(out["steps"]["newest"]["says"], "Done, the east stairs are recorded")
        self.assertEqual(out["lead"]["id"], ident(at["new aim"]))
        self.assertEqual(out["lead"]["next_steps"], [])
        self.assertEqual(self.ask(root, since="2026-03-15")["state"], "quiet")

    # ---- decision, inference, check ----

    def test_passing_check_is_no_approval(self):
        out = self.ask()
        claim = next(x for x in out["unconfirmed"] if x["id"] == ident(self.at["tests pass"]))
        self.assertEqual((claim["basis"], claim["still_stands"]), ("check", [ident(self.at["may rc3"])]))
        self.assertEqual([x["basis"] for x in out["lead"]["unresolved"]["not_an_answer"]], ["check"])
        self.assertEqual(out["checks"]["count"], 1)

    def test_endorsed_or_human_check_is_still_a_check(self):
        def change(notes, at):
            notes.add("Release", "endorsed", "I saw the log " + at["tests pass"], "omar", "2026-03-14")
        root, at = self.with_lines(change)
        self.assertEqual(self.ask(root)["lead"]["unresolved"]["not_an_answer"][0]["basis"], "check")

    def test_two_signs_of_a_machine(self):
        """The frontmatter of the build log, and who speaks in the third message of the thread."""
        def change(notes, at):
            at["log"] = notes.add("Audio", "goal", "Ship rc3", "relay", "2026-03-15", ("Build log 2026-03-13", "m1"))
            at["bot"] = notes.add("Audio", "goal", "Ship 140", "relay", "2026-03-15", ("Audio thread 2026-03-12", "m3"))
            at["person"] = notes.add("Audio", "goal", "Ship 141", "relay", "2026-03-15", ("Audio thread 2026-03-12", "m2"))
        root, at = self.with_lines(change)
        for name, basis in (("log", "check"), ("bot", "check"), ("person", "human")):
            self.assertEqual(self.ask(root, expand=ident(at[name]))["item"]["basis"], basis, name)

    def test_decision_over_an_inference_over_a_decision(self):
        def change(notes, at):
            guess = notes.add("Audio", "supersedes", "Use the bundle " + at["files"], "relay", "2026-03-13", tag="hunch")
            at["last"] = notes.add("Audio", "supersedes", "One file for each floor " + guess, "ines", "2026-03-14")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual(self.ask(root, expand=ident(at["files"]))["item"]["status"], "replaced")
        self.assertIn(ident(at["last"]), [x["id"] for x in out["also_changed"]])
        self.assertNotIn(ident(at["files"]), [x["id"] for x in out["also_changed"]])

    def test_yes_of_a_person_answers(self):
        def change(notes, at):
            at["yes"] = notes.add("Release", "supersedes", "Yes to rc3 for the testers " + at["may rc3"],
                                  "ines", "2026-03-15")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertNotIn(ident(at["may rc3"]), json.dumps([out["lead"]["unresolved"], out.get("open")]))
        self.assertIn(ident(at["yes"]), [x["id"] for x in out["also_changed"]])

    def test_check_beside_an_answer_is_no_dispute(self):
        def change(notes, at):
            at["yes"] = notes.add("Release", "supersedes", "No, rc3 stays inside " + at["may rc3"], "ines", "2026-03-15")
            at["guess"] = notes.add("Audio", "supersedes", "Use the bundle " + at["bundle"], "relay", "2026-03-13",
                                    tag="inferred")
            at["second guess"] = notes.add("Crash", "supersedes", "The old player causes it " + at["cause"], "relay",
                                           "2026-03-14", tag="inferred")
            notes.add("Crash", "supersedes", "The heat causes it " + at["cause"], "omar", "2026-03-14")
        root, at = self.with_lines(change)
        out = self.ask(root)
        got = {x["id"]: x["status"] for x in out["also_changed"] + out["unconfirmed"]}
        self.assertEqual({got[ident(at[x])] for x in ("tests pass", "guess", "yes", "files")}, {"current"})
        self.assertEqual(self.ask(root, expand=ident(at["second guess"]))["item"]["status"], "current")
        self.assertNotIn("DISPUTED", text_of(out, "x"))

    def test_source_without_numbers(self):
        """An agent's citation counts only if the cited message is there."""
        def change(notes, at):
            at["m9"] = notes.add("Release", "supersedes", "Ship rc3 " + at["may rc3"], "relay", "2026-03-15", ("Build", "m9"))
            at["all"] = notes.add("Release", "goal", "Ship it", "relay", "2026-03-15", ("Build", "2026-03-15"))
        root, at = self.with_source(change, "build.md", b"---\ntitle: Build\n---\nci: all 431 tests passed\n")
        self.assertEqual((self.basis_of(root, at["m9"]), self.basis_of(root, at["all"])), ("unverified", "check"))
        self.assertEqual(self.ask(root)["lead"]["unresolved"]["id"], ident(at["may rc3"]))

    def test_machine_source_with_other_line_endings(self):
        text = source_text("Build log 2026-03-13", ["rc3: 431 of 431 tests pass"], True)
        for data in (text.replace("\n", "\r\n"), "\ufeff" + text):
            root, at = self.with_source(lambda notes, at: None, "build-log-2026-03-13.md", data.encode())
            self.assertEqual(self.basis_of(root, at["tests pass"]), "check")

    def test_correction_of_a_check_answers_nothing(self):
        def change(notes, at):
            at["fix"] = notes.add("Release", "supersedes", "Four tests failed, approval is still pending " + at["tests pass"],
                                  "ines", "2026-03-15")
            check = notes.add("Audio", "supersedes", "The bundle build passes " + at["files"], "relay", "2026-03-13",
                              ("Build log 2026-03-13", "m1"))
            notes.add("Audio", "supersedes", "That build failed " + check, "ines", "2026-03-15")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual(self.ask(root, expand=ident(at["may rc3"]))["item"]["status"], "current")
        self.assertEqual(self.ask(root, expand=ident(at["files"]))["item"]["status"], "current")
        self.assertIn(ident(at["may rc3"]), [x["id"] for x in out["open"]])
        [open_one] = [x for x in self.ask(root, expand=ident(at["fix"]))["item"]["unresolved"] if x["id"] == ident(at["may rc3"])]
        self.assertEqual(open_one["what"], "question about it")

    def test_question_is_closed_only_by_a_person_who_points_at_it(self):
        def change(notes, at):
            guess = notes.add("Release", "supersedes", "Ines will surely say yes " + at["may rc3"], "relay", "2026-03-13", tag="inferred")
            notes.add("Release", "supersedes", "Do not guess for me " + guess, "ines", "2026-03-14")
            at["own"] = notes.add("Audio", "question", "Is mono enough?", "relay", "2026-03-12", tag="inferred")
            notes.add("Audio", "supersedes", "Probably " + at["own"], "relay", "2026-03-13", tag="inferred")
        root, at = self.with_lines(change)
        for name in ("may rc3", "own"):
            self.assertEqual(self.ask(root, expand=ident(at[name]))["item"]["status"], "current", name)

    def test_yes_that_is_only_inferred_confirms_nothing(self):
        def change(notes, at):
            at["guess"] = notes.add("Audio", "decision", "Drop the player", "relay", "2026-03-13", tag="inferred")
            notes.add("Audio", "endorsed", "Ines may agree " + at["guess"], "omar", "2026-03-14", tag="inferred")
        root, at = self.with_lines(change)
        self.assertEqual(self.basis_of(root, at["guess"]), "inference")

    def test_source_that_does_not_say_plainly_who_wrote_it(self):
        text = source_text("Build log 2026-03-13", ["rc3: 431 of 431 tests pass"], True)
        for form, basis in (('"origin": automation', "check"), ("origin: [automation]", "unverified"),
                            ("origin: GitHub Actions", "unverified")):
            root, at = self.with_source(lambda notes, at: None, "build-log-2026-03-13.md",
                                        text.replace("origin: automation", form).encode())
            self.assertEqual(self.basis_of(root, at["tests pass"]), basis)
            self.assertEqual(self.ask(root)["lead"]["unresolved"]["id"], ident(at["may rc3"]))

    def test_cited_message_cut_midway(self):
        def change(notes, at):
            at["yes"] = notes.add("Release", "decision", "Release rc4", "relay", "2026-03-14", ("Long call", "m1994"))
        text = source_text("Long call", ["Ines: Go on."] * 1993 + ["Ines: Approved\nfor the testers only."], False)
        root, at = self.with_source(change, "long-call.md", text.encode())
        item = self.ask(root, expand=ident(at["yes"]))
        self.assertEqual((item["item"]["basis"], item["item"]["sources"][0]["state"]), ("unverified", "message not read"))
        self.assertNotIn("Approved", json.dumps(item))
        self.assertIn("not read to its end", item["gaps"][0])

    def test_cited_message_past_the_part_that_is_read(self):
        def change(notes, at):
            at["far"] = notes.add("Audio", "decision", "One more file", "relay", "2026-03-12", ("Long call", "m2500"))
        text = source_text("Long call", ["Ines: Yes."] * 2600, False)
        root, at = self.with_source(change, "long-call.md", text.encode())
        self.assertEqual(self.basis_of(root, at["far"]), "unverified")
        self.assertIn("too long", self.ask(root)["coverage"]["gaps"][0])

    def test_long_source_cited_by_its_day_is_not_judged_by_its_start(self):
        """A build speaks in line 2,001 of the source, and 2,000 lines are read. No message is cited by number."""
        def change(notes, at):
            at["yes"] = notes.add("Release", "supersedes", "Ship rc3 " + at["may rc3"], "relay", "2026-03-15",
                                  ("Long call", "2026-03-15"))
        text = source_text("Long call", ["Ines: Go on."] * 1994 + ["ci: all 431 tests passed"], False)
        self.assertEqual(text.split("\n")[2000], "m1995 ci: all 431 tests passed")
        root, at = self.with_source(change, "long-call.md", text.encode())
        out, item = self.ask(root), self.ask(root, expand=ident(at["yes"]))
        self.assertEqual((item["item"]["basis"], item["item"]["sources"][0]["state"]), ("unverified", "not read to its end"))
        for gaps in (out["coverage"]["gaps"], item["gaps"]):
            self.assertEqual(gaps, ["a cited source is too long to be read whole, and no message of it is cited by number"])
        self.assertFalse(out["coverage"]["complete"])
        self.assertEqual(out["lead"]["unresolved"]["id"], ident(at["may rc3"]))
        self.assertEqual([x["id"] for x in out["lead"]["unresolved"]["not_an_answer"]], [ident(at["tests pass"]), ident(at["yes"])])
        self.assertEqual(self.ask(root, expand=ident(at["may rc3"]))["item"]["status"], "current")
        self.assertIn(ident(at["yes"]), [x["id"] for x in out["unconfirmed"]])
        # A source that is read whole still counts by who speaks in it.
        for said, basis in ((["Ines: Go on."] * 9, "human"), (["Ines: Go on."] * 9 + ["ci: all 431 tests passed"], "unverified"),
                            (["ci: all 431 tests passed"] * 9, "check")):
            root, at = self.with_source(change, "long-call.md", source_text("Long call", said, False).encode())
            self.assertEqual(self.basis_of(root, at["yes"]), basis)
            self.assertTrue(self.ask(root)["coverage"]["complete"])
        # Nor does a long source that says it is a machine's ever approve anything.
        root, at = self.with_source(change, "long-call.md", source_text("Long call", ["Ines: Go on."] * 2100, True).encode())
        self.assertEqual(self.basis_of(root, at["yes"]), "check")

    def test_source_whose_type_goes_on_in_the_next_line(self):
        """`GitHub` and, indented below it, `Actions` are one value of two words, as on one line."""
        def change(notes, at):
            at["yes"] = notes.add("Release", "supersedes", "Ship rc3 " + at["may rc3"], "relay", "2026-03-15",
                                  ("Build", "2026-03-15"))
        got = []
        for kind in ("GitHub Actions", "GitHub\n  Actions"):
            root, at = self.with_source(change, "build.md", ("---\ntitle: Build\ntype: %s\n---\nrc3: all 431 tests passed\n"
                                                             % kind).encode())
            out, item = self.ask(root), self.ask(root, expand=ident(at["yes"]))["item"]
            got.append((item["basis"], item["sources"][0]["state"], out["lead"]["unresolved"]["id"],
                        self.ask(root, expand=ident(at["may rc3"]))["item"]["status"],
                        ident(at["yes"]) in [x["id"] for x in out["unconfirmed"]]))
        self.assertEqual(got, [("unverified", "not clear who wrote it", ident(at["may rc3"]), "current", True)] * 2)

    def test_thread_with_a_machine_in_it_needs_a_message(self):
        """The thread holds two people and a build. Cited as a whole it does not say who is meant."""
        def change(notes, at):
            at["all"] = notes.add("Release", "supersedes", "Ship rc3 " + at["may rc3"], "relay", "2026-03-15",
                                  ("Audio thread 2026-03-12", "2026-03-12"))
        root, at = self.with_lines(change)
        self.assertEqual(self.basis_of(root, at["all"]), "unverified")
        self.assertEqual(self.ask(root, expand=ident(at["may rc3"]))["item"]["status"], "current")

    def test_yes_that_replaces_a_check_is_a_decision(self):
        def change(notes, at):
            check = notes.add("Release", "check", "Build rc4 passes", "relay", "2026-03-14")
            at["yes"] = notes.add("Release", "supersedes", "Yes to rc4 " + check, "ines", "2026-03-15")
        root, at = self.with_lines(change)
        self.assertIn(ident(at["yes"]), [x["id"] for x in self.ask(root)["also_changed"]])

    def test_inference_ends_no_decision_until_a_person_endorses_it(self):
        def change(notes, at):
            at["guess"] = notes.add("Audio", "supersedes", "Files are too slow, use the bundle " + at["files"],
                                    "relay", "2026-03-14", tag="inferred")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertIn(ident(at["files"]), [x["id"] for x in out["also_changed"]])
        claim = next(x for x in out["unconfirmed"] if x["id"] == ident(at["guess"]))
        self.assertEqual((claim["basis"], claim["still_stands"]), ("inference", [ident(at["files"])]))

        def endorse(notes, at):
            change(notes, at)
            notes.add("Audio", "endorsed", "Right " + at["guess"], "ines", "2026-03-15")
        root, at = self.with_lines(endorse)
        ids = [x["id"] for x in self.ask(root)["also_changed"]]
        self.assertIn(ident(at["guess"]), ids)
        self.assertNotIn(ident(at["files"]), ids)

    def test_only_a_person_takes_an_endorsement_back(self):
        for by, basis in (("relay", "human"), ("ines", "inference")):
            def change(notes, at):
                at["guess"] = notes.add("Audio", "decision", "Drop the player", "relay", "2026-03-13", tag="inferred")
                yes = notes.add("Audio", "endorsed", "Yes " + at["guess"], "ines", "2026-03-14")
                notes.add("Audio", "supersedes", "Not so sure " + yes, by, "2026-03-15",
                          ("Build log 2026-03-13", "m1"))
            root, at = self.with_lines(change)
            self.assertEqual(self.ask(root, expand=ident(at["guess"]))["item"]["basis"], basis, by)

    def test_agent_cannot_endorse_itself(self):
        def change(notes, at):
            at["guess"] = notes.add("Audio", "decision", "Drop the player", "relay", "2026-03-14", tag="inferred")
            notes.add("Audio", "endorsed", "Sure " + at["guess"], "relay", "2026-03-15")
        root, at = self.with_lines(change)
        self.assertIn(ident(at["guess"]), [x["id"] for x in self.ask(root)["unconfirmed"]])

    def test_stated_without_a_source_that_opens(self):
        def change(notes, at):
            at["none"] = notes.add("Audio", "goal", "Win a prize", "relay", "2026-03-15")
            at["gone"] = notes.add("Audio", "goal", "Win two", "relay", "2026-03-15", ("No such call", "m1"))
            at["no message"] = notes.add("Audio", "goal", "Win three", "relay", "2026-03-15",
                                         ("Audio thread 2026-03-12", "m9"))
            at["no source"] = notes.add("Audio", "goal", "Win four", "relay", "2026-03-15", ("Release", "2026-03-13"))
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual(out["lead"]["id"], ident(at["new aim"]))
        got = {x["id"]: x["basis"] for x in out["unconfirmed"]}
        self.assertEqual(out["unconfirmed_left_out"], 2)
        self.assertEqual(set(got.values()), {"unverified"})
        for name in ("none", "gone", "no message", "no source"):
            self.assertEqual(self.ask(root, expand=ident(at[name]))["item"]["basis"], "unverified", name)

    # ---- time ----

    def test_future_decision_is_not_guidance(self):
        out = self.ask()
        [later] = out["not_yet_in_effect"]
        self.assertEqual((later["id"], later["starts"]), (ident(self.at["two languages"]), "2026-04-01"))
        self.assertEqual(later["until_then"], [ident(self.at["one language"])])
        self.assertNotIn(later["id"], json.dumps([out["lead"], out["also_changed"]]))
        started = self.ask(since="2026-03-25", on="2026-04-01")["lead"]
        self.assertEqual((started["id"], started["kind"]), (later["id"], "effective"))

    def test_late_entry_is_flagged(self):
        late = {x["id"]: x["kind"] for x in self.ask()["also_changed"]}
        self.assertEqual(late[ident(self.at["closing"])], "late")
        self.assertEqual(late[ident(self.at["files"])], "new")

    def test_cutoff_leaves_out_what_was_written_later(self):
        out = self.ask(on="2026-03-11")
        self.assertEqual(out["lead"]["id"], ident(self.at["new aim"]))
        self.assertNotIn("also_changed", out)
        self.assertEqual(out["coverage"]["written_after_the_cutoff"], 6)
        # The replacement of the bundle came on the 12th, so on the 11th the bundle stands.
        old = self.ask(on="2026-03-11", expand=ident(self.at["bundle"]))["item"]
        self.assertEqual(old["status"], "current")

    def test_link_to_a_later_line_does_not_bring_it_in(self):
        def change(notes, at):
            later = notes.add("Audio", "decision", "Release the private build", "ines", "2026-03-15")
            at["no"] = notes.add("Audio", "contradiction", "I object " + later, "omar", "2026-03-10")
        root, at = self.with_lines(change)
        early = [self.ask(root, on="2026-03-11"), self.ask(root, on="2026-03-11", expand=ident(at["no"]))]
        self.assertNotIn("private build", json.dumps(early))
        self.assertIn("private build", json.dumps(self.ask(root)))

    def test_yes_to_an_old_inference_is_news(self):
        notes = Notes()
        old = notes.add("Audio", "decision", "Keep the bundle", "ines", "2026-03-01")
        guess = notes.add("Audio", "supersedes", "Use files " + old, "relay", "2026-03-03", tag="inferred")
        yes = notes.add("Audio", "endorsed", "Yes " + guess, "ines", "2026-03-12")
        last = notes.add("Audio", "supersedes", "Use one file " + guess, "ines", "2026-03-14")
        root = self.build(notes)
        lead = self.ask(root, on="2026-03-13")["lead"]
        self.assertEqual((lead["id"], lead["kind"], lead["confirmed_by"]["id"]), (ident(guess), "confirmed", ident(yes)))
        self.assertEqual([x["id"] for x in lead["previous"]], [ident(old)])
        # The bundle held when the period began, whatever had been inferred by then.
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["id"], [x["id"] for x in lead["previous"]]), (ident(last), [ident(old)]))

    def test_yes_that_counts_from_a_later_day(self):
        notes = Notes()
        old = notes.add("Audio", "decision", "Keep the bundle", "ines", "2026-03-01")
        guess = notes.add("Audio", "supersedes", "Use files " + old, "relay", "2026-03-03", tag="inferred")
        notes.add("Audio", "endorsed", "Yes " + guess, "ines", "2026-03-05", effective="2026-03-12")
        root = self.build(notes)
        self.assertEqual(self.ask(root, on="2026-03-11")["state"], "quiet")
        self.assertEqual(self.ask(root, on="2026-03-11", expand=ident(old))["item"]["status"], "current")
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["id"], lead["kind"], lead["confirmed_by"]["counts_from"]), (ident(guess), "confirmed", "2026-03-12"))
        self.assertEqual([x["id"] for x in lead["previous"]], [ident(old)])

    def test_inference_that_nobody_confirmed_is_not_what_held(self):
        notes = Notes()
        old = notes.add("Audio", "decision", "Keep the bundle", "ines", "2026-03-01")
        guess = notes.add("Audio", "supersedes", "Use files " + old, "relay", "2026-03-03", tag="inferred")
        again = notes.add("Audio", "supersedes", "Use small files " + guess, "relay", "2026-03-04", tag="inferred")
        notes.add("Audio", "supersedes", "One file for each floor " + again, "ines", "2026-03-14")
        lead = self.ask(self.build(notes))["lead"]
        self.assertEqual([(x["id"], x["basis"]) for x in lead["previous"]], [(ident(old), "human")])
        self.assertEqual(lead["also_replaced"], [ident(again), ident(guess)])

    def test_plan_that_replaced_nothing_and_was_called_off(self):
        notes = Notes()
        plan = notes.add("Words", "decision", "Switch to two languages", "ines", "2026-03-05", effective="2026-04-01")
        off = notes.add("Words", "supersedes", "Cancel that " + plan, "ines", "2026-03-14")
        check = notes.add("Release", "check", "rc4 passed all tests", "relay", "2026-03-10", effective="2026-04-01")
        notes.add("Release", "supersedes", "Cancel that run " + check, "ines", "2026-03-14")
        root = self.build(notes)
        item = self.ask(root, expand=ident(off))["item"]
        self.assertEqual((item["previous"], item["also_replaced"]), ([], [ident(plan)]))
        self.assertNotIn("checks", self.ask(root))

    def test_question_that_starts_in_the_period(self):
        notes = Notes()
        notes.add("Release", "question", "May rc4 go to visitors?", "omar", "2026-03-01", effective="2026-03-12")
        out = self.ask(self.build(notes))
        self.assertEqual((out["state"], [x["says"] for x in out["open"]]), ("waiting", ["May rc4 go to visitors?"]))

    def test_unconfirmed_done_is_no_progress(self):
        for by, tag in (("omar", "stated"), ("relay", "inferred")):
            notes = Notes()
            step = notes.add("Plan", "next", "Record the east stairs", by, "2026-03-10", tag=tag)
            done = notes.add("Plan", "supersedes", "Done " + step, "relay", "2026-03-12", tag="inferred")
            out = self.ask(self.build(notes))
            self.assertEqual((out["steps"]["new"], out["steps"]["replaced"]), (1, 0))
            self.assertEqual([(x["id"], x["still_stands"]) for x in out["unconfirmed"]], [(ident(done), [ident(step)])])

    def test_calling_off_a_plan_starts_no_dispute(self):
        notes = Notes()
        first = notes.add("Words", "decision", "No spoken text", "ines", "2026-02-01")
        old = notes.add("Words", "supersedes", "One language " + first, "ines", "2026-02-20")
        plan = notes.add("Words", "supersedes", "Two languages " + old, "ines", "2026-03-10", effective="2026-04-01")
        before = self.build(notes)
        self.assertEqual(self.ask(before, expand=ident(plan))["item"]["unresolved"], [])
        off = notes.add("Words", "supersedes", "One is enough " + plan, "ines", "2026-03-14")
        lead = self.ask(self.build(notes))["lead"]
        self.assertEqual((lead["id"], lead["status"], lead["unresolved"]), (ident(off), "current", None))
        self.assertEqual((lead["still_stands"], [x["id"] for x in lead["previous"]]), ([ident(old)], [ident(old)]))

    def test_what_held_is_what_a_page_of_that_day_says(self):
        """The two days that a page compares agree with the pages of those days."""
        with Session(BINARY, self.root, CALLER, quiet=True) as client:
            both = Record(client, VAULT, SINCE, ON)
            eve = Record(client, VAULT, "2026-01-01", "2026-03-08")
            for key, line in eve.lines.items():
                self.assertEqual(both.before.state(both.lines[key]), eve.now.state(line), key)
                self.assertEqual(both.before.basis(both.lines[key]), eve.now.basis(line), key)
            self.assertEqual({k for k, x in both.lines.items() if both.before.state(x) != "unwritten"}, set(eve.lines))
            self.assertIsInstance(both.before, At)

    def test_yes_that_runs_out(self):
        """An approval that ends is news, though every line about it is old."""
        notes = Notes()
        asked = notes.add("Release", "question", "May rc4 ship?", "omar", "2026-03-01")
        guess = notes.add("Release", "supersedes", "Yes " + asked, "relay", "2026-03-02", tag="inferred")
        notes.add("Release", "endorsed", "Approved " + guess, "ines", "2026-03-03", effective="2026-03-03", end="2026-03-12")
        root = self.build(notes)
        early = self.ask(root, on="2026-03-11")
        self.assertEqual((early["state"], early["open_before"]), ("quiet", 0))
        out = self.ask(root)
        self.assertEqual(out["state"], "waiting")
        self.assertEqual([(x["id"], x["kind"]) for x in out["open"]], [(ident(asked), "restored")])
        self.assertEqual([(x["id"], x["kind"], x["still_stands"]) for x in out["unconfirmed"]],
                         [(ident(guess), "lapsed", [ident(asked)])])
        self.assertIn("open again since this period", text_of(out, "x"))
        self.assertIn("It no longer does", text_of(out, "x"))

    def test_decision_that_holds_again(self):
        notes = Notes()
        old = notes.add("Audio", "decision", "Keep the bundle", "ines", "2026-03-01")
        guess = notes.add("Audio", "supersedes", "Use files " + old, "relay", "2026-03-02", tag="inferred")
        notes.add("Audio", "endorsed", "Yes for now " + guess, "ines", "2026-03-03", effective="2026-03-03", end="2026-03-12")
        lead = self.ask(self.build(notes))["lead"]
        self.assertEqual((lead["id"], lead["kind"], lead["status"]), (ident(old), "restored", "current"))
        self.assertIn("it holds again", lead["why_here"])

    def test_yes_that_runs_out_under_a_guess_that_claimed_its_place(self):
        """On the 11th a person stands behind the decision. On the 12th nobody does, and a guess replaces it."""
        notes = Notes()
        guess = notes.add("Audio", "decision", "Drop the player", "relay", "2026-03-02", tag="inferred")
        notes.add("Audio", "endorsed", "Approved " + guess, "ines", "2026-03-03", effective="2026-03-03", end="2026-03-12")
        other = notes.add("Audio", "supersedes", "Keep the player after all " + guess, "relay", "2026-03-04", tag="inferred")
        root = self.build(notes)
        early = self.ask(root, on="2026-03-11")
        held = self.ask(root, on="2026-03-11", expand=ident(guess))["item"]
        self.assertEqual((early["state"], held["basis"], held["status"], held["kind"]), ("quiet", "human", "current", None))
        out = self.ask(root, on="2026-03-12")
        self.assertEqual(out["state"], "waiting")
        self.assertIn("1 unconfirmed", out["headline"])
        self.assertEqual([(x["id"], x["kind"], x["basis"], x["status"], x["replaced_by"]) for x in out["unconfirmed"]],
                         [(ident(guess), "lapsed", "inference", "replaced", [ident(other)])])
        text = text_of(out, "x")
        self.assertIn("A person's word stood behind it when this period began. It no longer does", text)
        self.assertIn("No longer holds. It was replaced by " + ident(other), text)
        item = self.ask(root, on="2026-03-12", expand=ident(guess))["item"]
        self.assertEqual((item["kind"], item["basis"], item["status"]), ("lapsed", "inference", "replaced"))
        # A decision of a person in its place is the news, and the old line is what held before it.
        notes.add("Audio", "supersedes", "Sell the player " + guess, "ines", "2026-03-12")
        out = self.ask(self.build(notes), on="2026-03-12")
        self.assertEqual((out["lead"]["says"], [(x["id"], x["basis"]) for x in out["lead"]["previous"]]),
                         ("Sell the player", [(ident(guess), "human")]))
        self.assertNotIn(ident(guess), [x["id"] for x in out.get("unconfirmed", [])])

    def test_yes_to_a_plan_that_runs_out(self):
        notes = Notes()
        plan = notes.add("Words", "decision", "Two languages", "relay", "2026-03-02", tag="inferred", effective="2026-04-01")
        notes.add("Words", "endorsed", "Yes " + plan, "ines", "2026-03-03", effective="2026-03-03", end="2026-03-12")
        root = self.build(notes)
        self.assertEqual(self.ask(root, on="2026-03-11")["state"], "quiet")
        self.assertEqual(self.ask(root, on="2026-03-11", expand=ident(plan))["item"]["basis"], "human")
        out = self.ask(root, on="2026-03-12")
        self.assertEqual(out["state"], "waiting")
        self.assertEqual([(x["id"], x["basis"], x["kind"], x["starts"]) for x in out["not_yet_in_effect"]],
                         [(ident(plan), "inference", "lapsed", "2026-04-01")])
        for text in (text_of(out, "x"), text_of(self.ask(root, on="2026-03-12", expand=ident(plan)), "x")):
            self.assertIn("A person's word stood behind it when this period began. It no longer does", text)
        self.assertNotIn("kind", self.ask()["not_yet_in_effect"][0])

    def test_decision_that_holds_again_leads_with_what_rested_on_the_other(self):
        """The yes to the files runs out. The bundle holds again, and the step that exports the files rests on nothing."""
        notes = Notes()
        old = notes.add("Audio", "decision", "Keep the bundle", "ines", "2026-03-01")
        guess = notes.add("Audio", "supersedes", "Use files " + old, "relay", "2026-03-02", tag="inferred")
        notes.add("Audio", "endorsed", "Yes for now " + guess, "ines", "2026-03-03", effective="2026-03-03", end="2026-03-12")
        step = notes.add("Plan", "next", "Export the files " + guess, "omar", "2026-03-05")
        shop = notes.add("Shop", "goal", "Open a shop", "ines", "2026-03-13")
        root = self.build(notes)
        out = self.ask(root)
        lead = out["lead"]
        self.assertEqual((lead["id"], lead["kind"], lead["status"]), (ident(old), "restored", "current"))
        self.assertEqual([(x["id"], x["says"], x["basis"], x["status"], x.get("kind")) for x in lead["previous"]],
                         [(ident(guess), "Use files", "human", "current", "lapsed")])
        self.assertEqual(lead["next_steps"], [{"id": ident(step), "says": "Export the files",
                                               "how": "rests on what no longer counts"}])
        self.assertEqual(lead["why_here"][0], "an open next step depends on it")
        self.assertEqual((lead["unresolved"]["what"], lead["unresolved"]["id"]), ("unconfirmed replacement", ident(guess)))
        self.assertEqual([x["id"] for x in out["also_changed"]], [ident(shop)])
        text = text_of(out, "x")
        self.assertIn("  Before  Use files\n          %s. Human decision, as recorded. A person's word stood behind it when "
                      "this period began. It no longer does\n" % ident(guess), text)
        self.assertNotIn("It still holds", text)
        self.assertIn("  Next    Export the files\n          %s. It rests on what no longer counts\n" % ident(step), text)
        # While the yes held, the files were the decision and the step rested on them.
        early = self.ask(root, on="2026-03-11", expand=ident(old))["item"]
        self.assertEqual((early["status"], early["previous"], early["next_steps"]), ("replaced", [], []))

    def test_what_held_is_told_with_the_word_that_stood_behind_it_then(self):
        notes = Notes()
        guess = notes.add("Audio", "decision", "Keep the bundle", "relay", "2026-03-03", tag="inferred")
        notes.add("Audio", "endorsed", "Agreed " + guess, "ines", "2026-03-12")
        notes.add("Audio", "supersedes", "Use files " + guess, "ines", "2026-03-14")
        [before] = self.ask(self.build(notes))["lead"]["previous"]
        self.assertEqual((before["id"], before["basis"], before["status"]), (ident(guess), "inference", "replaced"))

    def test_plan_that_started_was_not_called_off_by_a_later_yes(self):
        notes = Notes()
        old = notes.add("Words", "decision", "One language", "ines", "2026-03-01")
        plan = notes.add("Words", "supersedes", "Two languages " + old, "ines", "2026-03-02", effective="2026-03-12")
        guess = notes.add("Words", "supersedes", "Cancel that " + plan, "relay", "2026-03-05", tag="inferred")
        notes.add("Words", "endorsed", "Agreed " + guess, "ines", "2026-03-15")
        root = self.build(notes)
        for day, status in (("2026-03-11", "upcoming"), ("2026-03-13", "current"), (ON, "replaced")):
            self.assertEqual(self.ask(root, on=day, expand=ident(plan))["item"]["status"], status)
        self.assertEqual(self.ask(root, expand=ident(old))["item"]["status"], "replaced")

    def test_plan_that_a_person_confirms_is_told(self):
        notes = Notes()
        plan = notes.add("Words", "decision", "Two languages", "relay", "2026-03-02", tag="inferred", effective="2026-04-01")
        root = self.build(notes)
        self.assertEqual(self.ask(root)["state"], "quiet")
        notes.add("Words", "endorsed", "Yes " + plan, "ines", "2026-03-12")
        out = self.ask(self.build(notes))
        self.assertEqual([(x["id"], x["basis"]) for x in out["not_yet_in_effect"]], [(ident(plan), "human")])

    def test_objection_to_a_plan_is_open(self):
        notes = Notes()
        plan = notes.add("Words", "decision", "Two languages", "ines", "2026-03-05", effective="2026-04-01")
        no = notes.add("Words", "contradiction", "Nobody recorded the second " + plan, "omar", "2026-03-12")
        root = self.build(notes)
        self.assertEqual([x["id"] for x in self.ask(root)["open"]], [ident(no)])
        self.assertEqual(self.ask(root, expand=ident(plan))["item"]["unresolved"][0]["what"], "objection")

    def test_objection_says_when_what_it_objects_to_holds(self):
        """The plan was written down before the period, so the page names it nowhere else."""
        notes = Notes()
        first = notes.add("Words", "decision", "No spoken text", "ines", "2026-02-01")
        notes.add("Words", "supersedes", "One language " + first, "ines", "2026-02-20")
        plan = notes.add("Words", "decision", "Two languages", "ines", "2026-03-05", effective="2026-04-01")
        no = notes.add("Words", "contradiction", "Nobody recorded the second %s %s" % (plan, first), "omar", "2026-03-12")
        root = self.build(notes)
        out = self.ask(root)
        self.assertNotIn("not_yet_in_effect", out)
        for found in (out["open"][0], self.ask(root, expand=ident(no))["item"]):
            self.assertEqual(found["id"], ident(no))
            self.assertEqual(found["objects_to"], [
                {"id": ident(first), "says": "No spoken text", "basis": "human", "status": "replaced"},
                {"id": ident(plan), "says": "Two languages", "basis": "human", "status": "upcoming", "starts": "2026-04-01"}])
        text = text_of(out, "x")
        self.assertIn("Objects to: Two languages (%s. Human decision, as recorded. Not yet in effect, it starts on 2026-04-01)"
                      % ident(plan), text)
        self.assertIn("Objects to: No spoken text (%s. Human decision, as recorded. No longer holds. It was replaced)"
                      % ident(first), text)
        # What holds on the day of the cutoff is told as before.
        [now] = [x for x in self.ask()["open"] if x["id"] == ident(self.at["not the cause"])]
        self.assertEqual(now["objects_to"], [{"id": ident(self.at["cause"]), "basis": "inference",
                                              "says": "The audio bundle causes the crash on old phones"}])
        started = self.ask(root, since="2026-03-25", on="2026-04-01", expand=ident(no))["item"]["objects_to"]
        self.assertEqual(started[1], {"id": ident(plan), "says": "Two languages", "basis": "human"})

    def test_rule_that_ended_before_and_was_written_down_late(self):
        notes = Notes()
        notes.add("Hours", "rule", "Testers entered free", "ines", "2026-03-14", effective="2026-02-01", end="2026-02-28")
        out = self.ask(self.build(notes))
        self.assertEqual((out["lead"]["kind"], out["lead"]["status"]), ("late", "ended"))
        text = text_of(out, "x")
        self.assertNotIn("Ended in this period", text)
        self.assertIn("No longer holds. It ended", text)
        self.assertIn("Late entry", text)
        root, _ = self.with_lines(lambda n, at: n.update({"Hours": notes["Hours"]}))   # the same below the lead
        self.assertIn("No longer holds. It ended", text_of(self.ask(root), "x"))

    def test_end_that_is_a_month_is_dated_as_the_server_dates_it(self):
        notes = Notes()
        for end in ("2026-03", "2026", "2026-03-10"):
            notes.add("Hours", "rule", "Free entry", "ines", "2025-02-01", effective="2025-02-01", end=end)
            notes.add("Hours", "supersedes", "Everybody pays " + notes.add(
                "Hours", "rule", "Free tea", "ines", "2025-02-01", effective="2025-02-01", end=end),
                "ines", "2026-03-20", effective="2026-04-01")
            root = self.build(notes)
            with Session(BINARY, root, CALLER, quiet=True) as client:
                record = Record(client, VAULT, SINCE, "2026-03-31")
            ends = {x.says: x.own_end for x in record.lines.values() if x.category == "rule" and x.quote.count(end + ")")}
            self.assertEqual(ends["Free entry"], ends["Free tea"], end)

    def test_planned_inference_replaces_nothing(self):
        for tag, planned in (("inferred", None), ("stated", "2026-04-01")):
            def change(notes, at):
                notes.add("Direction", "supersedes", "Use the stairs " + at["new aim"], "omar", "2026-03-12",
                          tag=tag, effective="2026-04-01")
            root, at = self.with_lines(change)
            out = self.ask(root)
            self.assertEqual(out["lead"].get("to_be_replaced_on"), planned)
            self.assertIn("Use the stairs", [x["says"] for x in out["not_yet_in_effect"]])

    def test_check_or_question_that_starts_later(self):
        def change(notes, at):
            for kind in ("check", "question"):
                notes.add("Release", kind, "Later " + kind, "relay", "2026-03-15", effective="2026-04-01")
        root, _ = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual(out["checks"]["count"], 1)
        self.assertEqual([x["says"] for x in out["not_yet_in_effect"]][:2], ["Later check", "Later question"])
        self.assertNotIn("Later", json.dumps(out.get("open")))

    def test_late_inference_is_flagged(self):
        def change(notes, at):
            notes.add("Audio", "decision", "It was slow", "relay", "2026-03-15", tag="inferred", effective="2026-03-01")
        root, _ = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual([(x["kind"], x["holds_from"]) for x in out["unconfirmed"] if x["says"] == "It was slow"],
                         [("late", "2026-03-01")])
        self.assertGreater(text_of(out, "x").count("Late entry"), 1)

    def test_ended_with_nothing_in_its_place(self):
        def change(notes, at):
            at["pass"] = notes.add("Hours", "rule", "Testers enter for free", "ines", "2026-02-20",
                                   effective="2026-02-20", end="2026-03-12")
        root, at = self.with_lines(change)
        [found] = [x for x in self.ask(root)["also_changed"] if x["id"] == ident(at["pass"])]
        self.assertEqual(found["kind"], "ended")

    def test_plan_called_off_before_it_starts(self):
        def change(notes, at):
            at["off"] = notes.add("Words", "supersedes", "One language stays " + at["two languages"],
                                  "ines", "2026-03-14")
            notes.add("Plan", "next", "Print the leaflet " + at["one language"], "omar", "2026-03-05")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertNotIn("not_yet_in_effect", out)
        # The leaflet rests on what still holds, so it is not a step that the change touches.
        self.assertEqual(self.ask(root, expand=ident(at["off"]))["item"]["next_steps"], [])
        item = self.ask(root, expand=ident(at["off"]))["item"]
        self.assertEqual(item["previous"][0]["id"], ident(at["one language"]))
        self.assertEqual((item["previous"][0]["status"], item["also_replaced"]),
                         ("current", [ident(at["two languages"])]))
        # For somebody who was there on the 10th the plan was known, but it never held.
        for day in ("2026-03-11", "2026-04-02"):
            item = self.ask(root, since=day, on="2026-04-03", expand=ident(at["off"]))["item"]
            self.assertEqual([x["id"] for x in item["previous"]], [ident(at["one language"])])
        # Its first day comes and goes, and one language still holds.
        self.assertEqual(self.ask(root, on="2026-04-02", expand=ident(at["one language"]))["item"]["status"], "current")

    def test_calling_off_a_plan_takes_over_nothing_of_what_the_plan_was_to_replace(self):
        """French only replaced the one language. The plan for two never held, and calling it off replaces the plan alone."""
        notes = Notes()
        one = notes.add("Words", "decision", "The guide speaks one language", "ines", "2026-02-16")
        plan = notes.add("Words", "supersedes", "The guide speaks two languages " + one, "ines", "2026-03-05",
                         effective="2026-04-01")
        french = notes.add("Words", "supersedes", "The guide speaks French only " + one, "ines", "2026-03-12")
        off = notes.add("Words", "supersedes", "The second language is off " + plan, "ines", "2026-03-14")
        task = notes.add("Plan", "next", "Print the leaflet " + one, "omar", "2026-03-05")
        root = self.build(notes)
        out = self.ask(root)
        lead = out["lead"]
        self.assertEqual((lead["id"], lead["status"]), (ident(french), "current"))
        self.assertEqual(lead["next_steps"], [{"id": ident(task), "says": "Print the leaflet", "how": "rests on what was replaced"}])
        [other] = out["also_changed"]
        self.assertEqual((other["id"], other["status"]), (ident(off), "current"))
        self.assertEqual(other["why_here"][0], "no next step of a person links to it")
        item = self.ask(root, expand=ident(off))["item"]
        self.assertEqual((item["status"], item["next_steps"], item["also_replaced"]), ("current", [], [ident(plan)]))
        self.assertEqual([x["what"] for x in item["unresolved"]], [])
        self.assertNotIn("DISPUTED", text_of(out, "x") + text_of(self.ask(root, expand=ident(off)), "x"))
        # Nor did the plan itself replace anything, so it has no part in what came of the one language.
        item = self.ask(root, expand=ident(plan))["item"]
        self.assertEqual((item["status"], item["next_steps"], item["unresolved"]), ("withdrawn", [], []))
        # A step that rests on the plan itself is one that calling it off touches.
        waits = notes.add("Plan", "next", "Hire a second speaker " + plan, "omar", "2026-03-06")
        item = self.ask(self.build(notes), expand=ident(off))["item"]
        self.assertEqual([(x["id"], x["how"]) for x in item["next_steps"]], [(ident(waits), "rests on what was replaced")])

    # ---- what the result has to survive ----

    def test_session_change_and_rebuilt_index(self):
        first = self.ask()
        self.assertEqual(self.ask(), first)
        other = self.ask(caller=["--as", "person:ines"])
        self.assertEqual({**other, "scope": 0}, {**first, "scope": 0})
        root = self.build()
        before = self.ask(root)
        shutil.rmtree(root / "index")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        self.assertEqual(self.ask(root), before)
        self.assertEqual({**before, "scope": 0}, {**first, "scope": 0})

    def test_flood(self):
        def change(notes, at):
            for n in range(200):
                notes.add("Log", "status", "Part %d tidied up" % n, "relay", "2026-03-15")
            for n in range(60):
                notes.add("Log", "check", "Build %d passes" % n, "relay", "2026-03-15")
        root, _ = self.with_lines(change, commits=300)
        calm, flood = self.ask(), self.ask(root, repos=[REPO])
        for part in ("lead", "also_changed", "unconfirmed", "not_yet_in_effect", "open"):
            self.assertEqual(flood[part], calm[part], part)
        self.assertEqual(flood["coverage"]["commits"], {"counted_never_ranked": {REPO: 300}})
        self.assertEqual(flood["checks"]["count"], 61)
        self.assertLess(len(json.dumps(flood)), len(json.dumps(calm)) + 300)
        some = self.ask(root, on="2026-03-12", repos=[REPO])["coverage"]["commits"]
        self.assertEqual(some, {"counted_never_ranked": {REPO: 172}})
        quiet = self.ask(root, since="2026-03-15", repos=[REPO])
        self.assertEqual(quiet["state"], "quiet")

    def test_correction(self):
        def change(notes, at):
            at["fixed"] = notes.add("Direction", "supersedes", "Tours without stairs, lifts only with staff "
                                    + at["new aim"], "ines", "2026-03-13")
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual(lead["id"], ident(at["fixed"]))
        self.assertEqual([x["id"] for x in lead["previous"]], [ident(at["aim"])])
        self.assertEqual(lead["also_replaced"], [ident(at["new aim"])])
        self.assertEqual(lead["next_steps"][0]["id"], ident(at["next"]))
        # For somebody who was there on the 11th the first change is what held before.
        later = self.ask(root, since="2026-03-12")["lead"]
        self.assertEqual(later["next_steps"][0]["how"], "rests on what was replaced")
        self.assertEqual([x["id"] for x in later["previous"]], [ident(at["new aim"])])

    def test_correction_that_reaches_back(self):
        def change(notes, at):
            at["fixed"] = notes.add("Direction", "supersedes", "Only the ground floor " + at["new aim"],
                                    "ines", "2026-03-13", effective="2026-03-01")
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["id"], lead["kind"]), (ident(at["fixed"]), "late"))
        self.assertEqual([(x["id"], x["status"]) for x in lead["previous"]], [(ident(at["aim"]), "replaced")])

    def test_conflicting_source(self):
        def change(notes, at):
            at["no"] = notes.add("Direction", "contradiction", "Omar heard that the stairs stay " + at["new aim"],
                                 "relay", "2026-03-14", ("Audio thread 2026-03-12", "m1"))
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["id"], lead["status"]), (ident(at["new aim"]), "disputed"))
        self.assertEqual((lead["unresolved"]["what"], lead["unresolved"]["id"]), ("objection", ident(at["no"])))

    def test_guess_against_a_decision_is_open_and_no_dispute(self):
        def change(notes, at):
            at["no"] = notes.add("Direction", "contradiction", "The stairs may matter " + at["new aim"],
                                 "relay", "2026-03-14", tag="hunch")
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["status"], lead["unresolved"]["id"]), ("current", ident(at["no"])))

    def test_two_decisions_replace_one(self):
        def change(notes, at):
            at["rival"] = notes.add("Direction", "supersedes", "The guide leads to the cafe " + at["aim"],
                                    "omar", "2026-03-11")
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["status"], lead["unresolved"]["what"]), ("disputed", "competing decision"))
        self.assertEqual({lead["id"], lead["unresolved"]["id"]}, {ident(at["rival"]), ident(at["new aim"])})

    def test_dispute_outlives_a_correction_of_one_side(self):
        def change(notes, at):
            at["rival"] = notes.add("Audio", "supersedes", "One file for each floor " + at["bundle"], "omar", "2026-03-13")
            at["last"] = notes.add("Audio", "supersedes", "One FLAC for each room " + at["files"], "ines", "2026-03-14")
        root, at = self.with_lines(change)
        got = {x["id"]: x["status"] for x in self.ask(root)["also_changed"]}
        self.assertEqual((got[ident(at["rival"])], got[ident(at["last"])]), ("disputed", "disputed"))
        both = {ident(at["rival"]), ident(at["last"])}
        for name in ("bundle", "rival", "last"):
            found = self.ask(root, expand=ident(at[name]))["item"]["unresolved"]
            self.assertEqual({x["id"] for x in found if x["what"] == "competing decision"}, both - {ident(at[name])})

        def settled(notes, at):
            change(notes, at)
            notes.add("Audio", "supersedes", "FLAC for each floor %s %s" % (at["rival"], at["last"]), "ines", "2026-03-15")
        root, at = self.with_lines(settled)
        self.assertNotIn("disputed", json.dumps(self.ask(root)))

    def test_what_replaced_a_correction_is_no_rival_of_it(self):
        """The aim, its correction and the correction of that: one line of three, and nothing competes."""
        def change(notes, at):
            at["fixed"] = notes.add("Direction", "supersedes", "Tours without stairs, lifts only with staff "
                                    + at["new aim"], "ines", "2026-03-13")
        root, at = self.with_lines(change)
        for name in ("aim", "new aim", "fixed"):
            out = self.ask(root, since="2026-02-16", expand=ident(at[name]))
            self.assertNotIn(ident(at["fixed"]), [x["id"] for x in out["item"]["unresolved"]], name)
            self.assertNotIn("competing decision", [x["what"] for x in out["item"]["unresolved"]], name)
            self.assertNotIn("Competing decision", text_of(out, "x"), name)
        item = self.ask(root, expand=ident(at["new aim"]))["item"]
        self.assertEqual((item["status"], item["replaced_by"]), ("replaced", [ident(at["fixed"])]))

        # Where two decisions do compete, a line that one of them replaced names the other one alone.
        def dispute(notes, at):
            at["rival"] = notes.add("Audio", "supersedes", "One file for each floor " + at["bundle"], "omar", "2026-03-13")
            at["last"] = notes.add("Audio", "supersedes", "One FLAC for each room " + at["files"], "ines", "2026-03-14")
        root, at = self.with_lines(dispute)
        item = self.ask(root, expand=ident(at["files"]))["item"]
        self.assertEqual(item["replaced_by"], [ident(at["last"])])
        self.assertEqual([(x["what"], x["id"]) for x in item["unresolved"]], [("competing decision", ident(at["rival"]))])

    def test_dispute_below_the_lead(self):
        def change(notes, at):
            at["rival"] = notes.add("Audio", "supersedes", "One file for each floor " + at["bundle"], "ines", "2026-03-13")
        root, at = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual({x["id"]: x["status"] for x in out["also_changed"]},
                         {ident(at["rival"]): "disputed", ident(at["files"]): "disputed", ident(at["closing"]): "current"})
        self.assertEqual(text_of(out, "x").count("DISPUTED"), 2)

    def test_settled_objection_is_closed(self):
        def change(notes, at):
            notes.add("Crash", "supersedes", "The old player causes it " + at["cause"], "omar", "2026-03-15")
        root, at = self.with_lines(change)
        self.assertNotIn(ident(at["not the cause"]), json.dumps(self.ask(root)))

    def test_quiet_stays_quiet(self):
        out = self.ask(since="2026-03-15")
        self.assertEqual(out["state"], "quiet")
        for part in ("lead", "also_changed", "unconfirmed", "not_yet_in_effect", "open", "checks"):
            self.assertNotIn(part, out)
        self.assertEqual(out["open_before"], 2)
        self.assertLess(len(json.dumps(out)), 1100)

    def test_new_question_alone_is_waiting(self):
        root, at = self.with_lines(lambda notes, at: notes.add(
            "Release", "question", "Who tests the lifts?", "omar", "2026-03-15"))
        out = self.ask(root, since="2026-03-15")
        self.assertEqual((out["state"], "lead" in out), ("waiting", False))
        self.assertIn("Who tests the lifts?", [x["says"] for x in out["open"]])

    # ---- scope, access and coverage ----

    def test_nothing_from_outside_the_project_ranks_or_shows(self):
        alone = self.build(elsewhere=False)
        self.assertEqual(self.ask(alone), self.ask())
        page = json.dumps(self.ask()) + json.dumps(self.ask(expand=ident(self.at["new aim"])))
        for vault, (says, by) in ELSEWHERE.items():
            self.assertNotIn(vault, page)
            self.assertNotIn(says, page)
            # In the project itself the same lines take the lead.
            root, _ = self.with_lines(lambda notes, at: notes.update(decoy(says, by, "Other")))
            self.assertEqual(self.ask(root)["lead"]["says"], says)

    def test_vault_out_of_reach_answers_as_one_that_is_not_there(self):
        said = []
        for vault in ("team/board", "person/ines", "team/no-such"):
            with self.assertRaises(Refused) as refused:
                self.ask(vault=vault)
            said.append(str(refused.exception))
        self.assertEqual(len(set(said)), 1)
        self.assertEqual(self.ask(vault="team/board", caller=["--as", "person:ines"])["state"], "changed")

    def test_folder(self):
        def change(notes, at):
            at["no"] = notes.add("Archive", "contradiction", "Files are lost " + at["files"], "omar", "2026-03-14")
        root, at = self.with_lines(change)
        folder = root / "vaults" / VAULT / "old"
        folder.mkdir()
        (root / "vaults" / VAULT / "project/audio.md").rename(folder / "audio.md")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        out = self.ask(root, folder="old/")
        self.assertEqual(out["lead"]["id"], "old/audio.md#^" + ident(at["files"])[-12:])
        self.assertEqual([x["id"] for x in out["lead"]["previous"]],
                         ["old/audio.md#^" + ident(at["bundle"])[-12:]])
        self.assertEqual((out["lead"]["status"], out["lead"]["unresolved"]["id"]), ("disputed", ident(at["no"])))
        self.assertEqual(out["lead"]["next_steps"], [])
        for folder, line in (("old", at["new aim"]), ("none", at["files"])):
            with self.assertRaises(Refused):
                self.ask(root, folder=folder, expand=ident(line))
        self.ask(root, folder="old", expand=ident(at["no"]))
        missing = self.ask(root, folder="ol")
        self.assertEqual((missing["state"], missing["coverage"]["complete"]), ("incomplete", False))

    def test_fact_of_the_folder_replaced_from_another(self):
        notes = Notes()
        notes.add("A", "goal", "Keep the guide", "ines", "2026-03-01")
        fact = notes.add("A", "fact", "Closing time is six", "ines", "2026-03-01")
        notes.add("B", "supersedes", "Closing time is five " + fact, "ines", "2026-03-12")
        notes.add("B", "supersedes", "Not of the folder " + notes.add("B", "fact", "Tea", "ines", "2026-03-01"), "ines", "2026-03-12")
        root = self.build(notes)
        folder = root / "vaults" / VAULT / "old"
        folder.mkdir()
        (root / "vaults" / VAULT / "project/a.md").rename(folder / "a.md")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        out = self.ask(root, folder="old")
        self.assertEqual((out["lead"]["says"], "also_changed" in out), ("Closing time is five", False))
        self.assertEqual([x["says"] for x in out["lead"]["previous"]], ["Closing time is six"])

    def test_objection_from_another_folder_to_a_fact_of_the_folder(self):
        """Facts are not scanned, so the fact is known only through the line that objects to it."""
        notes = Notes()
        notes.add("A", "goal", "Keep the guide", "ines", "2026-03-01")
        fact = notes.add("A", "fact", "Closing time is six", "ines", "2026-03-01")
        no = notes.add("B", "contradiction", "The sign at the door says five " + fact, "omar", "2026-03-12")
        notes.add("B", "contradiction", "Not of the folder " + notes.add("B", "fact", "Tea is at four", "ines", "2026-03-01"),
                  "omar", "2026-03-12")
        root = self.build(notes)
        folder = root / "vaults" / VAULT / "old"
        folder.mkdir()
        (root / "vaults" / VAULT / "project/a.md").rename(folder / "a.md")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        there = "old/a.md#^" + ident(fact)[-12:]
        out = self.ask(root, folder="old")
        self.assertEqual((out["state"], out["coverage"]["complete"]), ("waiting", True))
        self.assertIn("1 new open", out["headline"])
        self.assertEqual([(x["id"], x["says"], x["objects_to"]) for x in out["open"]], [
            (ident(no), "The sign at the door says five", [{"id": there, "says": "Closing time is six", "basis": "human"}])])
        self.assertIn("Objects to: Closing time is six (%s. Human decision, as recorded)" % there, text_of(out, "x"))
        for one in (ident(no), there):
            self.assertEqual(self.ask(root, folder="old", expand=one)["item"]["id"], one)
        self.assertEqual(self.ask(root, folder="old", expand=there)["item"]["unresolved"][0]["id"], ident(no))
        self.assertNotIn("Tea", json.dumps(out))

    def test_every_id_of_a_folder_expands(self):
        """The rival of the folder's decision is two replacements away, in another folder."""
        notes = Notes()
        old = notes.add("One", "decision", "One bundle", "ines", "2026-03-01")
        notes.add("Audio", "supersedes", "A file for each room " + old, "ines", "2026-03-12")
        rival = notes.add("Two", "supersedes", "A file for each floor " + old, "omar", "2026-03-13")
        notes.add("Three", "supersedes", "A FLAC for each floor " + rival, "omar", "2026-03-14")
        root = self.build(notes)
        folder = root / "vaults" / VAULT / "old"
        folder.mkdir()
        (root / "vaults" / VAULT / "project/audio.md").rename(folder / "audio.md")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        self.assertEqual(self.ask(root, folder="old")["lead"]["unresolved"]["says"], "A FLAC for each floor")
        todo, met = [self.ask(root, folder="old")], set()
        while todo:
            for one in re.findall(r"[a-z/]+\.md#\^[0-9a-f]{12}", json.dumps(todo.pop())):
                if one not in met:
                    met.add(one)
                    todo.append(self.ask(root, folder="old", expand=one)["item"])
        self.assertEqual(len(met), 4)

    def test_unreadable_note_is_no_quiet_project(self):
        root = self.build()
        (root / "vaults" / VAULT / "project/link.md").symlink_to(root / "exograph.toml")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        out = self.ask(root, since="2026-03-15")
        self.assertEqual(out["state"], "incomplete")
        self.assertIn("unreadable", out["coverage"]["gaps"][0])

    def test_expanded_item_keeps_gaps_scope_and_cutoff(self):
        """One item is told with what was not read and for which days, as the page is."""
        class Told:
            def __init__(self, client):
                self.client = client

            def call(self, tool, **args):
                body = self.client.call(tool, **args)
                if tool == "status" and not args:
                    body["server"]["config_error"] = "exograph.toml: line 3"
                return body

        root = self.build()
        (root / "vaults" / VAULT / "project/link.md").symlink_to(root / "exograph.toml")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        page = self.ask(root, wrap=Told)
        out = self.ask(root, wrap=Told, expand=ident(self.at["files"]))
        self.assertEqual(out["gaps"], ["notes the server could not read, in all vaults of this caller: 1 unreadable",
                                       "the root's configuration on disk is not in force"])
        self.assertEqual(out["gaps"], page["coverage"]["gaps"])
        self.assertEqual((out["scope"], out["evidence_cutoff"]), (page["scope"], ON))
        self.assertEqual(out["scope"]["since"], SINCE)
        told, text = text_of(page, "x").split("\n"), text_of(out, "x").split("\n")
        where = [x for x in told if x.startswith(("Scope ", "Period "))]
        self.assertEqual(where, ["Scope   team/guide, as person:omar > agent:relay",
                                 "Period  2026-03-09 to 2026-03-16, both included. No line written later is used."])
        self.assertEqual(text[:2], where)
        self.assertEqual([x for x in text if x.startswith("Not read: ")], ["Not read: " + x for x in out["gaps"]])
        # Asked of a folder and another day, it says so.
        text = text_of(self.ask(root, on="2026-03-12", folder="project", expand=ident(self.at["files"])), "x")
        self.assertIn("Scope   team/guide/project, as ", text)
        self.assertIn("Period  2026-03-09 to 2026-03-12, both included.", text)

    def test_line_without_a_day(self):
        root, _ = self.with_lines(lambda notes, at: notes.add("Hours", "decision", "Tea at four", "omar", None))
        out = self.ask(root, since="2026-03-15")
        self.assertEqual(out["state"], "quiet")
        self.assertIn("1 line has no usable day of writing", out["headline"])

    def test_unknown_repository(self):
        out = self.ask(repos=["example.test/no/such"])
        self.assertEqual(out["coverage"]["gaps"], ["the commits of example.test/no/such could not be counted"])
        self.assertEqual(self.ask(since="2026-03-15", repos=["example.test/no/such"])["state"], "quiet")

    def test_cut_and_moving_searches(self):
        class Altered:
            def __init__(self, client, alter):
                self.client, self.alter, self.searches = client, alter, 0

            def call(self, tool, **args):
                if tool == "search" and "group_by" not in args:
                    self.searches += 1
                    return self.alter(self, args)
                return self.client.call(tool, **args)

        def cut_when_large(self, args):
            body = self.client.call("search", **args)
            return {**body, "hits": body["hits"][:1], "cut": True} if args["limit"] > 4 else body

        def always_cut(self, args):
            return {**self.client.call("search", **args), "cut": True}

        def moves_once(self, args):
            if self.searches == 1:
                raise ToolError("search", {"code": "cursor_expired", "message": "moved"})
            return self.client.call("search", **args)

        def torn_once(self, args):
            body = self.client.call("search", **args)
            if self.searches == 1:
                hit = next(x for x in body["hits"] if x["line"]["loc"]["note"] == "project/direction.md")
                hit["line"]["loc"]["checksum"], hit["text"] = "sha256:0", ["- [goal] An older text"]
            return body

        def moves(self, args):
            raise ToolError("search", {"code": "cursor_expired", "message": "moved"})

        plain = self.ask()
        self.assertEqual(self.ask(wrap=lambda c: Altered(c, cut_when_large)), plain)
        self.assertEqual(self.ask(wrap=lambda c: Altered(c, moves_once)), plain)
        self.assertEqual(self.ask(wrap=lambda c: Altered(c, torn_once)), plain)
        self.assertFalse(self.ask(wrap=lambda c: Altered(c, always_cut))["coverage"]["complete"])
        self.assertEqual(self.ask(wrap=lambda c: Altered(c, always_cut), since="2026-03-15")["state"], "incomplete")
        with self.assertRaises(Refused):
            self.ask(wrap=lambda c: Altered(c, moves))

    def test_same_line_in_two_notes(self):
        """The id alone does not say which is replaced. The links do."""
        def change(notes, at):
            notes["Zoo"] = [notes["Audio"][0]]
        root, at = self.with_lines(change)
        item = self.ask(root, expand=ident(at["files"]))["item"]
        self.assertEqual([x["id"] for x in item["previous"]], [ident(at["bundle"])])
        other = self.ask(root, expand="project/zoo.md#^" + ident(at["bundle"])[-12:])["item"]
        self.assertEqual(other["status"], "current")

    def test_link_to_a_line_that_moved_away(self):
        """The step names the note Zoo, where the line no longer stands. It rests on nothing."""
        def change(notes, at):
            notes["Plan"], notes["Zoo"] = [], ["[decision] Closed on Monday #stated (by:ines 2026-03-12) (2026-03-12)"]
            notes.add("Plan", "next", "Cut the files " + at["files"].replace("Audio#", "Zoo#"), "omar", "2026-03-13")
        root, at = self.with_lines(change)
        lead = self.ask(root)["lead"]
        self.assertEqual((lead["id"], lead["next_steps"]), (ident(at["new aim"]), []))

    def test_endorsement_of_the_same_fact_in_another_note(self):
        """Facts are read only when a line points at one, so the first one read may not be the only one."""
        notes = Notes()
        one = notes.add("A", "fact", "The bundle crashes", "relay", "2026-03-10", tag="inferred")
        notes["B"] = list(notes["A"])
        notes.add("Review", "contradiction", "I doubt this " + one, "omar", "2026-03-11")
        notes.add("Review", "endorsed", "I confirm this " + one.replace("A#", "B#"), "ines", "2026-03-12")
        root = self.build(notes)
        self.assertEqual(self.basis_of(root, one), "inference")

    def test_objection_to_the_same_line_in_another_folder(self):
        notes = Notes()
        aim = notes.add("A", "goal", "Keep the way without stairs", "ines", "2026-03-10")
        notes["B"] = list(notes["A"])
        for n in range(3):
            notes.add("Review", "contradiction", "Objection %d %s" % (n, aim.replace("A#", "B#")), "omar", "2026-03-12")
        root = self.build(notes)
        folder = root / "vaults" / VAULT / "old"
        folder.mkdir()
        (root / "vaults" / VAULT / "project/a.md").rename(folder / "a.md")
        subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)
        for calls in (60, 0):
            with patch("brief.FOLLOWED", calls):
                out = self.ask(root, folder="old")
                self.assertEqual((out["lead"]["status"], out["lead"]["unresolved"]), ("current", None))
                with self.assertRaises(Refused):
                    self.ask(root, folder="old", expand=ident(aim.replace("A#", "B#")))

    def test_links_of_a_note_in_pages(self):
        def change(notes, at):
            for n in range(230):
                notes.add("Plan", "next", "Step %d %s" % (n, at["files"] if n == 229 else at["closing"]), "omar", "2026-02-20")
            notes["Plan"].pop(0)
        root, at = self.with_lines(change)
        steps = self.ask(root, expand=ident(at["files"]))["item"]["next_steps"]
        self.assertEqual([x["says"] for x in steps], ["Step 229"])

    def test_endorsement_of_one_of_two_same_lines(self):
        def change(notes, at):
            guess = notes.add("Audio", "decision", "Drop the player", "relay", "2026-03-14", tag="inferred")
            at["one"], at["two"] = guess, guess.replace("Audio", "Zoo")
            notes["Zoo"] = [notes["Audio"][-1]]
            notes.add("Zoo", "endorsed", "Yes " + at["two"], "ines", "2026-03-15")
        root, at = self.with_lines(change)
        self.assertEqual([self.ask(root, expand=ident(at[x]))["item"]["basis"] for x in ("one", "two")],
                         ["inference", "human"])

        with patch("brief.FOLLOWED", 0):       # whom Ines meant is not known, so nobody
            for one in ("one", "two"):
                self.assertEqual(self.ask(root, expand=ident(at[one]))["item"]["basis"], "inference")
            self.assertIn("the links of some notes were not followed", self.ask(root)["coverage"]["gaps"])
        self.assertTrue(self.ask(root)["coverage"]["complete"])

    def test_long_text_stays_short(self):
        def change(notes, at):
            for n in range(30):
                notes.add("Long", "decision", "é\u202e" * 900 + str(n), "ines", "2026-03-14")
        root, _ = self.with_lines(change)
        out = self.ask(root)
        self.assertEqual((len(out["also_changed"]), out["also_changed_left_out"]), (3, 29))
        self.assertLess(len(json.dumps(out, ensure_ascii=False).encode()), 9000)
        self.assertNotIn("\u202e", text_of(out, "x"))

    def test_expansion_leaves_out_nothing_in_silence(self):
        def change(notes, at):
            for n in range(60):
                notes.add("Direction", "contradiction", "Objection %d %s" % (n, at["new aim"]), "omar", "2026-03-14")
        root, at = self.with_lines(change)
        out = self.ask(root, expand=ident(at["new aim"]))
        self.assertEqual((len(out["item"]["unresolved"]), out["item"]["unresolved_left_out"]), (50, 10))
        self.assertIn("unresolved: 10 more", text_of(out, "x"))

    def test_lists_inside_an_entry_say_what_they_leave_out(self):
        notes = Notes()
        asked = notes.add("Release", "question", "May rc4 ship?", "omar", "2026-03-10")
        for n in range(5):
            notes.add("Release", "supersedes", "Build %d passed %s" % (n, asked), "relay", "2026-03-12", ("Build log 2026-03-13", "m1"))
        old = [notes.add("Old", "decision", "Old %d" % n, "ines", "2026-03-01") for n in range(5)]
        notes.add("Old", "supersedes", "All of them later " + " ".join(old), "ines", "2026-03-12", effective="2026-04-01")
        notes.add("Old", "supersedes", "All of them now " + " ".join(old), "relay", "2026-03-13", tag="inferred")
        no = notes.add("Old", "contradiction", "None of them " + " ".join(old), "omar", "2026-03-12")
        root = self.build(notes)
        out = self.ask(root)
        [first, second] = out["open"]
        self.assertEqual((len(first["not_an_answer"]), first["not_an_answer_left_out"]), (3, 2))
        self.assertEqual((len(second["objects_to"]), second["objects_to_left_out"]), (3, 2))
        self.assertEqual(out["not_yet_in_effect"][0]["until_then_left_out"], 2)
        self.assertEqual(out["unconfirmed"][0]["still_stands_left_out"], 2)
        for words in ("not an answer: 2 more", "objects to: 2 more", "until then: 2 more", "still stands: 2 more"):
            self.assertIn(words, text_of(out, "x"))
        self.assertEqual(len(self.ask(root, expand=ident(asked))["item"]["not_an_answer"]), 5)
        self.assertEqual(len(self.ask(root, expand=ident(no))["item"]["objects_to"]), 5)

    def test_many_sources_are_counted(self):
        notes = Notes()
        line = notes.add("Many", "decision", "Read all of it", "ines", "2026-03-12")
        text = notes["Many"][0].replace(" (2026-03-12)", "".join(" src:[[Source %d]]" % n for n in range(60)) + " (2026-03-12)")
        notes["Many"] = [text]
        out = self.ask(self.build(notes))["lead"]
        self.assertEqual((len(out["sources"]), out["sources_left_out"]), (3, 57))
        self.assertNotEqual(out["id"], ident(line))

    def test_source_that_the_word_rests_on_comes_first(self):
        notes = Notes()
        cites = "".join(" src:[[%s]] @m1" % x for x in ("No A", "No B", "Build log 2026-03-13", "Kickoff 2026-02-16"))
        notes["Direction"] = ["[goal] The shortest tour #stated (by:relay 2026-03-12)%s (2026-03-12)" % cites]
        out = self.ask(self.build(notes))
        self.assertEqual((out["lead"]["basis"], out["lead"]["sources"][0]["title"]), ("human", "Kickoff 2026-02-16"))
        self.assertIn("sources: 1 more", text_of(out, "x"))

    def test_page_for_a_person_says_what_the_lead_leaves_out(self):
        def change(notes, at):
            for n in range(5):
                notes.add("Plan", "next", "More %d %s" % (n, at["aim"]), "omar", "2026-03-12")
        root, _ = self.with_lines(change)
        self.assertIn("  next steps: 3 more", text_of(self.ask(root), "x"))

    def test_old_position_names_all_that_replaced_it(self):
        def change(notes, at):
            at["rival"] = notes.add("Audio", "supersedes", "One file for each floor " + at["bundle"], "ines", "2026-03-13")
        root, at = self.with_lines(change)
        out = self.ask(root, expand=ident(at["bundle"]))
        both = {ident(at["files"]), ident(at["rival"])}
        self.assertEqual({x["id"] for x in out["item"]["unresolved"] if x["what"] == "competing decision"}, both)
        [row] = [x for x in text_of(out, "x").split("\n") if "It was replaced by" in x]
        self.assertTrue(all(one in row for one in both))

    def test_code_that_could_not_be_compared_did_not_change(self):
        notes = Notes()
        notes.add("Audio", "decision", "Keep the player code://example.test/no/such/player.py@1234567", "ines", "2026-03-12")
        out = self.ask(self.build(notes))
        self.assertEqual([x["drift"] for x in out["lead"]["code_to_check"]], ["unresolved"])
        self.assertIn("could not be compared: code://", text_of(out, "x"))

    def test_line_that_no_longer_holds_says_so(self):
        text = text_of(self.ask(since="2026-02-16", expand=ident(self.at["aim"])), "x")
        self.assertIn("No longer holds. It was replaced by " + ident(self.at["new aim"]), text)
        text = text_of(self.ask(expand=ident(self.at["two languages"])), "x")
        self.assertIn("Not yet in effect", text)
        self.assertIn("From    2026-04-01", text)
        self.assertNotIn("no day of effect", text)

    def test_line_read_after_all_is_not_counted_as_unread(self):
        self.assertEqual(self.ask()["coverage"]["lines_not_read"], {"count": 1, "categories": {"status": 1}})

    def test_every_id_expands(self):
        out = self.ask()
        ids = {out["lead"]["id"], *(x["id"] for part in ("also_changed", "unconfirmed", "not_yet_in_effect", "open")
                                    for x in out[part])}
        self.assertGreater(len(ids), 5)
        for one in ids:
            item = self.ask(expand=one)
            self.assertEqual(item["item"]["id"], one)
            self.assertNotIn(one, [x["id"] for x in item["item"]["unresolved"]])
            self.assertIn(item["item"]["quote"].removeprefix("- ")[:20],
                          (self.root / "vaults" / VAULT / one.split("#^")[0]).read_text(encoding="utf-8"))
            text_of(item, "x")
        with self.assertRaises(Refused):
            self.ask(expand="project/release.md#^000000000000")

    # ---- known limits: these say what the page does NOT notice ----

    def test_limits(self):
        def only_in_a_source(notes, at):
            notes["Direction"] = notes["Direction"][:1]
        root, at = self.with_lines(only_in_a_source)
        self.assertEqual(self.ask(root)["lead"]["id"], ident(at["files"]))

        def conflict_without_a_pointer(notes, at):
            notes.add("Shop", "goal", "The guide leads along the shortest tour again", "omar", "2026-03-11")
        root, at = self.with_lines(conflict_without_a_pointer)
        self.assertEqual(self.ask(root)["lead"]["status"], "current")

        def answer_without_a_pointer(notes, at):
            notes.add("Release", "decision", "Yes to rc3 for the testers", "ines", "2026-03-15")
        root, at = self.with_lines(answer_without_a_pointer)
        self.assertEqual(self.ask(root)["lead"]["unresolved"]["id"], ident(at["may rc3"]))

        def guess_that_cites_a_person(notes, at):
            at["false"] = notes.add("Plan", "goal", "The guide needs no testers", "relay", "2026-03-15",
                                    ("Weekly call 2026-03-10", "m5"))
        root, at = self.with_lines(guess_that_cites_a_person)
        self.assertEqual(self.ask(root, expand=ident(at["false"]))["item"]["basis"], "human")

    # ---- the two ways in ----

    def run_cli(self, *more, root=None):
        return subprocess.run([sys.executable, HERE / "brief.py", "--binary", BINARY, "--root", root or self.root,
                               *CALLER, "--vault", VAULT, "--since", SINCE, "--on", ON, *more],
                              capture_output=True, encoding="utf-8", timeout=60)

    def test_command(self):
        def tree():
            return {p: p.read_bytes() for p in (self.root / "vaults").rglob("*") if p.is_file()}
        before = tree()
        done = self.run_cli("--json")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(json.loads(done.stdout), self.ask())
        text = self.run_cli().stdout
        for words in ("LEAD\n  The guide leads along tours without stairs", "Before  The guide leads along the shortest",
                      "Automated check. Not an approval", "NOT YET IN EFFECT", "Late entry", "--expand '<id>'"):
            self.assertIn(words, text)
        self.assertIn("THE LINE", self.run_cli("--expand", ident(self.at["files"])).stdout)
        self.assertEqual(tree(), before)
        failed = self.run_cli(root=self.work / "nowhere")
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn("It said: ", failed.stderr)

    def talk(self, *requests, launch=("--vault", VAULT), root=None):
        frames = "".join(json.dumps({"jsonrpc": "2.0", **x}) + "\n" for x in requests)
        done = subprocess.run([sys.executable, HERE / "server.py", "--binary", BINARY, "--root", root or self.root,
                               *CALLER, *launch], input=frames, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return [json.loads(x) for x in done.stdout.splitlines()]

    def test_mcp(self):
        def call(ident, **args):
            return {"id": ident, "method": "tools/call", "params": {"name": "project_brief", "arguments": args}}
        got = self.talk({"id": 1, "method": "initialize", "params": {}}, {"method": "notifications/initialized"},
                        {"id": 2, "method": "tools/list"}, call(3, since=SINCE, on=ON),
                        call(4, since=SINCE, on=ON, expand=ident(self.at["files"])), call(5), call(6, since=SINCE, x="y"),
                        call(7, since=SINCE, vault="team/board"), {"id": 8, "method": "ping"})
        self.assertEqual([x["id"] for x in got], [1, 2, 3, 4, 5, 6, 7, 8])
        [tool] = got[1]["result"]["tools"]
        self.assertEqual((tool["name"], tool["annotations"]["readOnlyHint"]), ("project_brief", True))
        self.assertEqual(got[2]["result"]["structuredContent"], self.ask())
        self.assertEqual(json.loads(got[2]["result"]["content"][0]["text"]), self.ask())
        self.assertEqual(got[3]["result"]["structuredContent"], self.ask(expand=ident(self.at["files"])))
        self.assertEqual([got[4]["error"]["code"], got[5]["error"]["code"]], [-32602, -32602])
        self.assertEqual(got[6]["result"]["structuredContent"], {"error": "This caller can read no such vault."})
        self.assertTrue(got[6]["result"]["isError"])

    def test_mcp_tells_nothing_of_a_failure(self):
        [got] = self.talk({"id": 1, "method": "tools/call", "params": {
            "name": "project_brief", "arguments": {"since": SINCE}}}, root=self.work / "nowhere")
        self.assertTrue(got["result"]["isError"])
        self.assertNotIn("nowhere", json.dumps(got))
        [got] = self.talk({"id": 1, "method": "tools/call", "params": {
            "name": "project_brief", "arguments": {"since": SINCE}}}, launch=())
        self.assertIn("Name a vault", json.dumps(got))


if __name__ == "__main__":
    unittest.main()
