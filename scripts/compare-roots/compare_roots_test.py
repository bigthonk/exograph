"""Tests of snapshot.py and compare.py.

    python3 scripts/compare-roots/compare_roots_test.py
    EXOGRAPH=<binary> python3 scripts/compare-roots/compare_roots_test.py

Without EXOGRAPH the tests that ask a real root are skipped. All roots are invented and
live in temporary folders. No model and no network.
"""

import contextlib
import copy
import hashlib
import io
import itertools
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compare  # noqa: E402
import example_roots  # noqa: E402
import snapshot  # noqa: E402

BINARY = os.environ.get("EXOGRAPH")
EXAMPLE = os.path.join(HERE, "example")
VAULT = "team/depot"
OTHER = {"left": "right", "right": "left"}


def example(name):
    with open(os.path.join(EXAMPLE, name + ".json"), encoding="utf-8") as file:
        return json.load(file)


def sha(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def line(number, text, write=None, tail="", **more):
    """A line as snapshot.py keeps it. `tail` stands for its stamp and other marks."""
    return {"line": number, "digest": sha(text + "|" + tail), "words": sha(text),
            "category": "decision", "provenance": "stated", "effective": [], "said": "2026-11-01",
            "write": write, "documents": [], "code": [], "unopened": 0,
            "replaced_by": [], "disputed_by": [], "endorsed_by": [],
            "hidden": {"replaced_by": 0, "disputed_by": 0, "endorsed_by": 0}, "lost": 0, **more}


def note(path, *lines, checksum=None):
    return {"note": path, "lines": list(lines),
            "checksum": checksum or sha(path + json.dumps(lines, sort_keys=True))}


def snap(name, *notes, skipped=0, vault=VAULT):
    return {"format": compare.SNAPSHOT, "root": name, "reader": ["person:mira"], "under": [],
            "skipped": skipped, "vaults": [{"vault": vault, "open": True, "notes": list(notes)}]}


def mapping(*notes, vaults=((VAULT, VAULT),)):
    return {"format": compare.MAP, "left": "a", "right": "b",
            "vaults": [{"left": left, "right": right} for left, right in vaults],
            "notes": [{"left": {"vault": vaults[0][0], "note": left},
                       "right": {"vault": vaults[0][1], "note": right}} for left, right in notes]}


def run(left, right, pairs=None, **options):
    pairs = pairs or mapping()
    for value, test in ((left, compare.is_snapshot), (right, compare.is_snapshot),
                        (pairs, compare.IS_MAP)):
        assert test(value), value
    compare.check_map(pairs, left, right)
    return compare.compare(left, right, pairs, **options)


def classes(rows):
    return [(row["class"], row["why"]) for row in rows]


def swapped(report):
    """The report with left and right exchanged, rows in the order that then holds."""
    if isinstance(report, list):
        return [swapped(v) for v in report]
    if isinstance(report, str):
        for side, other in OTHER.items():
            if report == side:
                return other
            if report.endswith("_" + side):
                return report[:-len(side)] + other
        return report
    if not isinstance(report, dict):
        return report
    names = {"left": "right", "right": "left", "left_only": "right_only",
             "right_only": "left_only", "unopened_left": "unopened_right",
             "unopened_right": "unopened_left"}
    return {names.get(k, k): swapped(v) for k, v in report.items()}


def unordered(value):
    if isinstance(value, dict):
        return {k: unordered(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((unordered(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    return value


class Example(unittest.TestCase):
    """The committed snapshots: a copied root, then two of everything."""

    def setUp(self):
        self.left, self.right, self.map = example("office"), example("van"), example("map")
        self.report = compare.compare(self.left, self.right, self.map)

    def rows(self, part, report=None):
        return {(row["left"][0] if part != "notes" else row["left"])["note"]
                + (":%d" % row["left"][0]["lines"][0] if part == "lines" else ""): row
                for row in (report or self.report)["vaults"][0][part]}

    def test_each_class_is_found(self):
        lines = self.rows("lines")
        self.assertEqual({k: (v["class"], v["why"]) for k, v in lines.items()}, {
            "projects/cold-store.md:8": ("divergent", ["one_write"]),
            "projects/cold-store.md:9": ("shared", ["one_write"]),
            "projects/cold-store.md:11": ("lookalike", ["separate_writes"]),
            "projects/routes.md:8": ("unresolved", ["no_write_right"])})
        self.assertEqual({k: v["class"] for k, v in self.rows("notes").items()}, {
            "projects/cold-store.md": "divergent", "projects/radio.md": "lookalike",
            "projects/routes.md": "unresolved"})
        self.assertEqual({k: v["class"] for k, v in self.rows("documents").items()}, {
            "sources/kickoff.md": "shared", "sources/survey.md": "shared"})

    def test_independent_corrections_are_both_cited(self):
        differs, = self.rows("lines")["projects/cold-store.md:8"]["differs"]
        self.assertEqual(differs["what"], "replaced_by")
        self.assertEqual([x["lines"] for x in differs["left"] + differs["right"]], [[10, 10]] * 2)
        self.assertNotEqual(differs["left"][0]["line_id"], differs["right"][0]["line_id"])

    def test_a_renamed_note_is_shared_once_the_map_pairs_it(self):
        self.map["notes"] = [{"left": {"vault": VAULT, "note": "projects/routes.md"},
                              "right": {"vault": VAULT, "note": "projects/winter-routes.md"}}]
        report = compare.compare(self.left, self.right, self.map)
        self.assertEqual(classes([self.rows("lines", report)["projects/routes.md:8"]]),
                         [("shared", ["mapped"])])
        renamed = self.rows("notes", report)["projects/routes.md"]
        self.assertEqual((renamed["class"], renamed["same_path"], renamed["same_bytes"]),
                         ("shared", False, True))

    def test_a_closed_vault_is_a_gap_and_not_an_absence(self):
        self.assertEqual(self.report["gaps"], [
            {"side": "right", "what": "vault_not_open", "vault": "team/night"}])
        self.assertFalse(self.report["complete"])
        self.assertEqual(self.report["vaults"][1],
                         {"left": "team/night", "right": "team/night", "compared": False})
        # What the left reader sees there stays out of the report.
        self.assertNotIn("keys.md", json.dumps(self.report))

    def test_the_readme_shows_this_report(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as file:
            self.assertIn("```\n" + compare.render(self.report) + "```\n", file.read())

    def test_no_words_of_a_note_leave_the_root(self):
        text = json.dumps([self.left, self.right])
        text += json.dumps(self.report) + compare.render(self.report)
        for word in ("Fridays", "Mondays", "batteries", "crate", "handsets", "Channel", "coast",
                     "Kickoff", "standup"):
            self.assertNotIn(word, text)


class Rules(unittest.TestCase):
    def one(self, left, right, pairs=None):
        self.report = run(left, right, pairs)
        rows = self.report["vaults"][0]["lines"]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_equal_local_names_with_other_content_share_nothing(self):
        # The same path, line number and write id, and line ids that collide in 12 digits.
        ours, theirs = line(8, "north", "a" * 12 + ".1"), line(8, "south", "a" * 12 + ".1")
        theirs["digest"] = ours["digest"][:19] + theirs["digest"][19:]
        vault = run(snap("a", note("p.md", ours)), snap("b", note("p.md", theirs)))["vaults"][0]
        self.assertEqual(vault["lines"], [])
        self.assertEqual(classes(vault["notes"]), [("unresolved", ["one_write_two_lines"])])
        self.assertEqual(vault["only_in"]["left"], {"lines": 1, "notes": 0})

        theirs["write"] = "b" * 12 + ".1"
        vault = run(snap("a", note("p.md", ours)), snap("b", note("p.md", theirs)))["vaults"][0]
        self.assertEqual(vault["lines"], [])
        self.assertEqual(classes(vault["notes"]), [("lookalike", ["separate_writes"])])

    def test_equal_vault_ids_are_not_paired_without_the_map(self):
        ours, theirs = snap("a", note("p.md", line(8, "x"))), snap("b", note("p.md", line(8, "x")))
        theirs["vaults"].append({**copy.deepcopy(theirs["vaults"][0]), "vault": "team/van"})
        report = run(ours, theirs, mapping(vaults=((VAULT, "team/van"),)))
        self.assertEqual([(v["left"], v["right"]) for v in report["vaults"]],
                         [(VAULT, "team/van")])
        self.assertEqual(report["gaps"], [
            {"side": "right", "what": "vaults_not_mapped", "count": 1}])

    def test_what_says_that_equal_lines_are_one_record(self):
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        paired = mapping(("p.md", "p.md"))
        for ours, theirs, pairs, expected in [
            (one, one, None, ("shared", ["one_write"])),
            (one, two, None, ("lookalike", ["separate_writes"])),
            (one, None, None, ("unresolved", ["no_write_right"])),
            (None, None, None, ("unresolved", ["no_write_left", "no_write_right"])),
            (one, None, paired, ("shared", ["mapped"])),
            (None, None, paired, ("shared", ["mapped"])),
            # A map cannot make one record of two writes.
            (one, two, paired, ("lookalike", ["separate_writes"])),
        ]:
            with self.subTest(ours=ours, theirs=theirs, mapped=pairs is paired):
                row = self.one(snap("a", note("p.md", line(8, "x", ours))),
                               snap("b", note("p.md", line(8, "x", theirs))), pairs)
                self.assertEqual((row["class"], row["why"]), expected)

    def test_what_says_that_notes_are_one(self):
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        paired, other = mapping(("p.md", "p.md")), "other"
        for ours, theirs, pairs, expected in [
            (one, one, None, ("divergent", ["one_write"])),
            (one, two, None, ("lookalike", ["separate_writes"])),
            (None, None, None, ("unresolved", ["no_write_left", "no_write_right"])),
            (None, None, paired, ("divergent", ["mapped"])),
            (one, None, paired, ("divergent", ["mapped"])),
            (one, two, paired, ("lookalike", ["separate_writes", "map_disagrees"])),
        ]:
            with self.subTest(ours=ours, theirs=theirs, mapped=pairs is paired):
                rows = run(snap("a", note("p.md", line(8, "x", ours))),
                           snap("b", note("p.md", line(8, "x", theirs), line(9, other, theirs))),
                           pairs)["vaults"][0]["notes"]
                self.assertEqual(classes(rows), [expected])
                self.assertEqual(rows[0]["lines"], {"both": 1, "left_only": 0, "right_only": 1})

    def test_equal_words_with_other_marks_are_never_shared(self):
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        for ours, theirs, expected in [
            (one, two, ("lookalike", ["separate_writes"])),
            (one, None, ("unresolved", ["no_write_right"])),
            (one, one, ("unresolved", ["one_write_two_lines"])),
        ]:
            with self.subTest(theirs=theirs):
                row = self.one(
                    snap("a", note("p.md", line(8, "x", ours, "2026"))),
                    snap("b", note("q.md", line(9, "x", theirs, "2025", provenance="hunch",
                                                said="2025"))),
                    mapping(("p.md", "q.md")))
                self.assertEqual((row["class"], row["why"]), expected)
                self.assertEqual([d["what"] for d in row["differs"]], ["provenance", "dates"])

    def test_a_second_record_of_a_shared_line_is_a_row_of_its_own(self):
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        report = run(snap("a", note("p.md", line(8, "x", one))),
                     snap("b", note("p.md", line(8, "x", one), line(9, "x", two, "later"))))
        self.assertEqual(classes(report["vaults"][0]["lines"]),
                         [("shared", ["one_write"]), ("lookalike", ["separate_writes"])])
        self.assertEqual(report["vaults"][0]["only_in"]["right"]["lines"], 0)

    def test_equal_bytes_of_another_write_stay_out_of_a_shared_record(self):
        one, two, three = ("%s.1" % (c * 12) for c in "abc")
        for extra, verdict in ((two, "lookalike"), (None, "unresolved")):
            rows = run(snap("a", note("p.md", line(8, "x", one))),
                       snap("b", note("p.md", line(8, "x", one)), note("q.md", line(8, "x", extra)))
                       )["vaults"][0]["lines"]
            self.assertEqual([(r["class"], [p["note"] for p in r["right"]]) for r in rows],
                             [("shared", ["p.md"]), (verdict, ["q.md"])])
        # Two writes that both roots hold, replaced differently, are two records.
        new = line(20, "n", two)
        rows = run(snap("a", note("p.md", line(8, "x", one)), note(
            "q.md", line(8, "x", three, replaced_by=[{"note": "q.md", "line": 20}]), new)),
                   snap("b", note("p.md", line(8, "x", one)), note("q.md", line(8, "x", three))))
        self.assertEqual([(r["class"], r["left"][0]["note"]) for r in rows["vaults"][0]["lines"]],
                         [("shared", "p.md"), ("divergent", "q.md")])

    def test_a_map_does_not_choose_between_equal_lines(self):
        """The right root was copied after the first of two writes, and its note renamed."""
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        rows = run(snap("a", note("p.md", line(8, "x", one), line(9, "x", two))),
                   snap("b", note("q.md", line(8, "x"))), mapping(("p.md", "q.md")))
        self.assertEqual(classes(rows["vaults"][0]["lines"]),
                         [("unresolved", ["no_write_right"])])

    def test_the_same_correction_made_twice_is_two_corrections(self):
        """Later lines count as one only when they are one record."""
        first, one, two = ("%s.1" % (c * 12) for c in "abc")

        def side(name, path, write, own):
            by = [{"note": path, "line": 9}]
            return snap(name, note(path, line(8, "x", first if path == "p.md" else None,
                                              replaced_by=by), line(9, "new", own)))
        for left, right, pairs, expected in [
            (("p.md", first, one), ("p.md", first, one), None, ("shared", ["one_write"])),
            (("p.md", first, one), ("p.md", first, two), None, ("divergent", ["one_write"])),
            (("p.md", first, one), ("p.md", first, None), None,
             ("unresolved", ["one_write", "alike_later"])),
            (("p.md", first, one), ("q.md", None, None), mapping(("p.md", "q.md")),
             ("shared", ["mapped"])),
            (("p.md", first, one), ("q.md", None, two), mapping(("p.md", "q.md")),
             ("divergent", ["mapped"])),
        ]:
            with self.subTest(left=left, right=right):
                rows = run(side("a", *left), side("b", *right), pairs)["vaults"][0]["lines"]
                row, = [r for r in rows if r["left"][0]["lines"] == [8, 8]]
                self.assertEqual((row["class"], row["why"]), expected)

    def test_a_note_is_one_only_when_one_line_has_one_write_in_both(self):
        w, a, b = ("%s.1" % (c * 12) for c in "cab")
        report = run(snap("a", note("p.md", line(8, "x", w), line(9, "y", a), checksum=sha("n"))),
                     snap("b", note("p.md", line(8, "x", b), line(9, "y", w), checksum=sha("n"))))
        self.assertEqual(classes(report["vaults"][0]["notes"]),
                         [("unresolved", ["one_write_two_lines"])])

    def test_a_correction_with_a_counterpart_does_not_hide_another(self):
        first, one, two = ("%s.1" % (c * 12) for c in "abc")
        held = [{"note": "review.md", "line": 8}]
        left = snap("a", note("p.md", line(8, "x", first, replaced_by=[
            {"note": "more.md", "line": 8}, *held])),
            note("review.md", line(8, "new", one)), note("more.md", line(8, "new", two)))
        right = snap("b", note("p.md", line(8, "x", first, replaced_by=[
            {"note": "moved.md", "line": 8}])), note("moved.md", line(8, "new")))
        report = run(left, right, mapping(("review.md", "moved.md")))
        row, = [r for r in report["vaults"][0]["lines"] if r["left"][0]["note"] == "p.md"]
        self.assertEqual((row["class"], row["why"]), ("divergent", ["one_write"]))
        self.assertEqual([p["note"] for p in row["differs"][0]["left"]], ["more.md"])

    def test_one_unknown_correction_stands_for_one(self):
        """Two corrections of known writes on the left. On the right, one or two unknown ones."""
        first, one, two = ("%s.1" % (c * 12) for c in "abc")

        def side(name, *writes):
            return snap(name, note("p.md", line(8, "x", first, replaced_by=[
                {"note": "r%d.md" % i, "line": 8} for i in range(len(writes))])),
                *(note("r%d.md" % i, line(8, "new", w)) for i, w in enumerate(writes)))
        for right, verdict, shown in (((None,), "divergent", 2), ((None, None), "unresolved", 0)):
            report = run(side("a", one, two), side("b", *right))
            row, = [r for r in report["vaults"][0]["lines"] if r["left"][0]["note"] == "p.md"]
            # One of the two can be the one on the right: that is "some" of the later lines.
            self.assertEqual((row["class"], row["why"]), (
                verdict, ["one_write", "some_alike_later" if shown else "alike_later"]))
            self.assertEqual(sum(len(d["left"]) for d in row["differs"]), shown)
            self.assertEqual("more than the other, the left" in compare.render(report), shown > 0)

    def test_a_map_needs_a_line_that_each_note_holds_once(self):
        one = "a" * 12 + ".1"
        lines = line(8, "x", one), line(9, "x")
        rows = run(snap("a", note("p.md", *lines)), snap("b", note("p.md", *lines)),
                   mapping(("p.md", "p.md")))["vaults"][0]["lines"]
        # The map makes nothing one here. The line without a write id meets both lines of the
        # other note, and the line that has its record meets the one that has none.
        self.assertEqual(sorted((r["class"], r["why"], r["left"][0]["lines"][0],
                                 r["right"][0]["lines"][0]) for r in rows), [
            ("shared", ["one_write"], 8, 8),
            ("unresolved", ["no_write_left"], 9, 8),
            ("unresolved", ["no_write_left", "no_write_right"], 9, 9),
            ("unresolved", ["no_write_right"], 8, 9)])
        self.assertEqual([len(r["left"] + r["right"]) for r in rows], [2] * 4)

    def explained(self, report, place):
        """All that the text says under the row of the line at `place` on the left."""
        text = compare.render(report).split("\n")
        at, = [i for i, x in enumerate(text)
               if x.startswith("    ") and x.split()[1:2] == [place]]
        rest = list(itertools.takewhile(lambda x: x.startswith(" " * 15), text[at + 1:]))
        return [x.strip() for x in rest]

    def met(self, left, right):
        """Every row as (class, why, notes on the left, notes on the right)."""
        return sorted((r["class"], r["why"], [p["note"] for p in r["left"]],
                       [p["note"] for p in r["right"]])
                      for r in run(snap("a", *left), snap("b", *right))["vaults"][0]["lines"])

    def test_a_further_line_takes_no_row_away(self):
        """A is one write in both roots. One root also has B, a write of its own, and the other
        gets C, a copy without a write id. B is still a lookalike of A then."""
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        # The stamps of B and C: the bytes of A, or other bytes with the same words.
        for b, c in (("", ""), ("b", ""), ("b", "b"), ("b", "c")):
            with self.subTest(b=b, c=c):
                held = note("p.md", line(8, "x", one))
                ours = [held, note("q.md", line(8, "x", two, b))]
                copy_of = note("r.md", line(8, "x", None, c))
                shared = ("shared", ["one_write"], ["p.md"], ["p.md"])
                self.assertEqual(self.met(ours, [held]), [
                    ("lookalike", ["separate_writes"], ["q.md"], ["p.md"]), shared])
                self.assertEqual(self.met(ours, [held, copy_of]), [
                    ("lookalike", ["separate_writes"], ["q.md"], ["p.md"]), shared,
                    ("unresolved", ["no_write_right"], ["p.md"], ["r.md"]),
                    ("unresolved", ["no_write_right"], ["q.md"], ["r.md"])])
                # The other way round.
                self.assertEqual(self.met([held], ours), [
                    ("lookalike", ["separate_writes"], ["p.md"], ["q.md"]), shared])
                self.assertEqual(self.met([held, copy_of], ours), [
                    ("lookalike", ["separate_writes"], ["p.md"], ["q.md"]), shared,
                    ("unresolved", ["no_write_left"], ["r.md"], ["p.md"]),
                    ("unresolved", ["no_write_left"], ["r.md"], ["q.md"])])

    def test_a_copy_without_a_write_id_takes_no_row_away_either(self):
        """The same with a second copy without a write id instead of B."""
        one = "a" * 12 + ".1"
        for b, c in (("", ""), ("b", ""), ("b", "b"), ("b", "c")):
            with self.subTest(b=b, c=c):
                held = note("p.md", line(8, "x", one))
                ours = [held, note("q.md", line(8, "x", None, b))]
                theirs = [held, note("r.md", line(8, "x", None, c))]
                self.assertEqual(self.met(ours, theirs), [
                    ("shared", ["one_write"], ["p.md"], ["p.md"]),
                    ("unresolved", ["no_write_left"], ["q.md"], ["p.md"]),
                    ("unresolved", ["no_write_left", "no_write_right"], ["q.md"], ["r.md"]),
                    ("unresolved", ["no_write_right"], ["p.md"], ["r.md"])])

    def test_lines_of_two_writes_that_both_roots_changed(self):
        """Each root has two writes of the same words, and all four lines have other stamps.
        The lines of one write are unresolved, and those of two writes are lookalikes."""
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        self.assertEqual(self.met(
            [note("p.md", line(8, "x", one, "1")), note("q.md", line(8, "x", two, "2"))],
            [note("p.md", line(8, "x", one, "3")), note("q.md", line(8, "x", two, "4"))]), [
            ("lookalike", ["separate_writes"], ["p.md"], ["q.md"]),
            ("lookalike", ["separate_writes"], ["q.md"], ["p.md"]),
            ("unresolved", ["one_write_two_lines"], ["p.md"], ["p.md"]),
            ("unresolved", ["one_write_two_lines"], ["q.md"], ["q.md"])])
        # A write that only one root has is a lookalike of each line of the other.
        self.assertEqual(self.met(
            [note("p.md", line(8, "x", one, "1")), note("q.md", line(8, "x", two, "2"))],
            [note("p.md", line(8, "x", one, "3")), note("r.md", line(8, "x", "c" * 12 + ".1"))]), [
            ("lookalike", ["separate_writes"], ["p.md"], ["r.md"]),
            ("lookalike", ["separate_writes"], ["q.md"], ["p.md"]),
            ("lookalike", ["separate_writes"], ["q.md"], ["r.md"]),
            ("unresolved", ["one_write_two_lines"], ["p.md"], ["p.md"])])

    def test_lines_that_stand_alike_to_the_other_side_are_one_row(self):
        """Rows do not multiply with the lines that say one thing: 30 lines with a date each,
        copied and renamed, are 900 pairs in one row. The line ids show which are equal."""
        ours = [line(8 + i, "x", "a" * 12 + ".1", "2026-11-%02d" % i) for i in range(30)]
        theirs = [{**x, "write": None} for x in ours]
        row = self.one(snap("a", note("p.md", *ours)), snap("b", note("q.md", *theirs)))
        self.assertEqual((row["class"], row["why"]), ("unresolved", ["no_write_right"]))
        self.assertEqual([[p["line_id"] for p in row[side]] for side in compare.SIDES],
                         [[x["digest"][7:19] for x in ours]] * 2)
        # Equal bytes and other bytes of one text, each a write of its own.
        one, two, three = ("%s.1" % (c * 12) for c in "abc")
        self.assertEqual(self.met(
            [note("p.md", line(8, "x", one))],
            [note("q.md", line(8, "x", two)), note("r.md", line(8, "x", three, "later"))]), [
            ("lookalike", ["separate_writes"], ["p.md"], ["q.md", "r.md"])])

    def test_a_doubt_about_one_correction_is_not_about_the_others(self):
        """Both roots replaced a line by X, and neither has a write id for that. Each replaced it
        once more, by Y here and by Z there."""
        first, one, two = ("%s.1" % (c * 12) for c in "abc")

        def side(name, *later):
            return snap(name, note("p.md", line(8, "x", first, replaced_by=[
                {"note": "r%d.md" % i, "line": 8} for i in range(len(later))])),
                *(note("r%d.md" % i, line(8, *x)) for i, x in enumerate(later)))

        def held(report):
            row, = [r for r in report["vaults"][0]["lines"] if r["left"][0]["note"] == "p.md"]
            return ((row["class"], row["why"]),
                    [(d["alike"], [p["note"] for p in d["left"]], [p["note"] for p in d["right"]])
                     for d in row["differs"]],
                    self.explained(report, "p.md:8"))

        def says(how, side, *notes):
            return "%s the %s snapshot shows it replaced by %s" % (how, side, ", ".join(
                "%s:8 ^%s" % (n, sha(words + "|")[7:19]) for n, words in notes))

        one_write, evidence = "one write, held by both roots; ", "neither cites a document or code"
        all_alike = one_write + ("later lines are the same on both sides, and may not be the same "
                                 "records")
        some_alike = one_write + ("some later lines are the same on both sides, and may not be the "
                                  "same records")
        # X is the same on both sides. Y and Z are not, so that is said of some later lines.
        report = run(side("a", ("X",), ("Y", one)), side("b", ("X",), ("Z", two)))
        self.assertEqual(held(report), (
            ("divergent", ["one_write", "some_alike_later"]), [(False, ["r1.md"], ["r1.md"])],
            [some_alike, says("only", "left", ("r1.md", "Y")),
             says("only", "right", ("r1.md", "Z")), evidence]))
        # Counted where the doubt is: two of X here and one there. Y and Z are no part of that.
        report = run(side("a", ("X",), ("Y", one), ("X", two)), side("b", ("X",), ("Z", two)))
        self.assertEqual(held(report), (
            ("divergent", ["one_write", "some_alike_later"]),
            [(False, ["r1.md"], ["r1.md"]), (True, ["r0.md", "r2.md"], [])],
            [some_alike, says("only", "left", ("r1.md", "Y")),
             says("only", "right", ("r1.md", "Z")),
             says("more than the other,", "left", ("r0.md", "X"), ("r2.md", "X")), evidence]))
        # One correction that only one side has is enough for "some", on either side.
        for ours, theirs, name in (((("X",), ("Y", one)), (("X",),), "left"),
                                   ((("X",),), (("X",), ("Y", one)), "right")):
            report = run(side("a", *ours), side("b", *theirs))
            self.assertEqual(held(report), (
                ("divergent", ["one_write", "some_alike_later"]),
                [(False, *(["r1.md"] if name == s else [] for s in compare.SIDES))],
                [some_alike, says("only", name, ("r1.md", "Y")), evidence]))
        # Without Y and Z nothing is said to differ, whichever side has no write id for X. Only
        # then are the later lines said to be the same on both sides.
        for ours, theirs in ((("X",), ("X",)), (("X",), ("X", one)), (("X", one), ("X",))):
            report = run(side("a", ours), side("b", theirs))
            self.assertEqual(held(report), (
                ("unresolved", ["one_write", "alike_later"]), [], [all_alike, evidence]))
        # So it is with Y on both sides as one record: every later line has its like.
        report = run(side("a", ("X",), ("Y", one)), side("b", ("X",), ("Y", one)))
        self.assertEqual(held(report), (
            ("unresolved", ["one_write", "alike_later"]), [], [all_alike, evidence]))

    def test_later_lines_are_the_same_only_when_those_of_every_kind_are(self):
        """Both roots replaced a line by X, and neither has a write id for that. One root also
        has a line that disputes or endorses it, or another that replaces it."""
        first, one = "a" * 12 + ".1", "b" * 12 + ".1"
        said = {"replaced_by": "replaced by", "disputed_by": "disputed by",
                "endorsed_by": "endorsed by"}
        self.assertEqual(tuple(said), compare.LINEAGE)

        def side(name, kind=None):
            held = line(8, "x", first, replaced_by=[{"note": "r.md", "line": 8}])
            more = []
            if kind:
                held[kind] = held[kind] + [{"note": "s.md", "line": 8}]
                more = [note("s.md", line(8, "Y", one))]
            return snap(name, note("p.md", held), note("r.md", line(8, "X")), *more)

        start = "one write, held by both roots; "
        end = "later lines are the same on both sides, and may not be the same records"
        evidence = "neither cites a document or code"
        report = run(side("a"), side("b"))
        self.assertEqual(self.explained(report, "p.md:8"), [start + end, evidence])
        for kind, ours in itertools.product(compare.LINEAGE, (True, False)):
            with self.subTest(kind=kind, ours=ours):
                report = run(side("a", kind if ours else None), side("b", None if ours else kind))
                row, = [r for r in report["vaults"][0]["lines"] if r["left"][0]["note"] == "p.md"]
                self.assertEqual((row["class"], row["why"]),
                                 ("divergent", ["one_write", "some_alike_later"]))
                self.assertEqual(self.explained(report, "p.md:8"), [
                    start + "some " + end,
                    "only the %s snapshot shows it %s s.md:8 ^%s" % (
                        "left" if ours else "right", said[kind], sha("Y|")[7:19]),
                    evidence])
                # With the same line on both sides, as one record, nothing differs again.
                report = run(side("a", kind), side("b", kind))
                self.assertEqual(self.explained(report, "p.md:8"), [start + end, evidence])

    def test_both_sides_can_have_a_correction_that_the_other_cannot_match(self):
        """Equal corrections, three on each side: two writes of its own and one without a write
        id. Each side can match two of the other's, and neither has more."""
        first = "f" * 12 + ".1"
        writes = iter("%s.1" % (c * 12) for c in "abcd")

        def side(name):
            later = [next(writes), next(writes), None]
            return snap(name, note("p.md", line(8, "x", first, replaced_by=[
                {"note": "r%d.md" % i, "line": 8} for i in range(3)])),
                *(note("r%d.md" % i, line(8, "new", w)) for i, w in enumerate(later)))
        report = run(side("a"), side("b"))
        row, = [r for r in report["vaults"][0]["lines"] if r["left"][0]["note"] == "p.md"]
        self.assertEqual((row["class"], row["why"]),
                         ("divergent", ["one_write", "some_alike_later"]))
        self.assertEqual([(d["alike"], len(d["left"]), len(d["right"])) for d in row["differs"]],
                         [(True, 3, 3)])
        text = compare.render(report)
        for claim in ("more than the other,", "only the left", "only the right"):
            self.assertNotIn(claim, text)
        for name in compare.SIDES:
            self.assertIn("more than the other can match, the %s snapshot shows it replaced by "
                          "r0.md:8" % name, text)
        cited = ", ".join("r%d.md:8 ^%s" % (i, sha("new|")[7:19]) for i in range(3))
        self.assertEqual(self.explained(report, "p.md:8"), [
            "one write, held by both roots; some later lines are the same on both sides, and may "
            "not be the same records",
            *("more than the other can match, the %s snapshot shows it replaced by %s"
              % (name, cited) for name in compare.SIDES),
            "neither cites a document or code"])

    def test_a_write_id_goes_before_a_map(self):
        one = "a" * 12 + ".1"
        rows = run(snap("a", note("p.md", line(8, "x", one))),
                   snap("b", note("q.md", line(8, "x")), note("r.md", line(8, "x", one))),
                   mapping(("p.md", "q.md")))["vaults"][0]["lines"]
        self.assertEqual([(r["class"], r["why"], r["right"][0]["note"]) for r in rows],
                         [("shared", ["one_write"], "r.md"),
                          ("unresolved", ["no_write_right"], "q.md")])

    def test_a_pointer_to_a_line_that_is_gone(self):
        for ours, theirs, why in ((0, 1, ["lost_right"]), (1, 0, ["lost_left"]),
                                  (1, 1, ["lost_left", "lost_right"])):
            row = self.one(snap("a", note("p.md", line(8, "x", "a" * 12 + ".1", lost=ours))),
                           snap("b", note("p.md", line(8, "x", "a" * 12 + ".1", lost=theirs))))
            self.assertEqual((row["class"], row["why"]), ("unresolved", ["one_write", *why]))
            self.assertEqual([g["what"] for g in self.report["gaps"]], ["pointers_lost"] * len(why))

    def test_known_and_unknown_lines_are_not_in_one_row(self):
        one, two = "a" * 12 + ".1", "b" * 12 + ".1"
        for tail in ("", "other"):
            rows = run(snap("a", note("p.md", line(8, "x", one)), note("q.md", line(8, "x"))),
                       snap("b", note("r.md", line(8, "x", two, tail))))["vaults"][0]["lines"]
            self.assertEqual([(r["class"], r["left"][0]["note"], len(r["left"])) for r in rows],
                             [("lookalike", "p.md", 1), ("unresolved", "q.md", 1)])

    def test_every_copy_of_a_line_counts(self):
        one = "a" * 12 + ".1"
        report = run(snap("a", note("p.md", line(7, "x"), line(8, "x", one), line(9, "x"))),
                     snap("b", note("p.md", line(8, "x", one), line(9, "x"))))
        self.assertEqual(report["vaults"][0]["notes"][0]["lines"],
                         {"both": 2, "left_only": 1, "right_only": 0})

    def lineage(self, kind, left, right):
        """Each side: the later lines it shows, how many it hides, and its skipped files."""
        def side(name, says, hidden=0, skipped=0):
            held = line(8, "x", "a" * 12 + ".1")
            held["hidden"][kind] = hidden
            held[kind] = [{"note": "p.md", "line": 9 + "mn".index(s)} for s in says]
            later = [line(9 + "mn".index(s), s, sha(s)[7:19] + ".1") for s in says]
            return snap(name, note("p.md", held, *later), skipped=skipped)
        self.report = run(side("a", *left), side("b", *right))
        row, = [r for r in self.report["vaults"][0]["lines"] if r["left"][0]["lines"] == [8, 8]]
        return row

    def test_later_lines_on_one_side_make_it_divergent(self):
        for kind in compare.LINEAGE:
            with self.subTest(kind=kind):
                self.assertEqual(self.lineage(kind, (["n"],), (["n"],))["class"], "shared")
                row = self.lineage(kind, (["n"],), (["m"],))
                self.assertEqual((row["class"], row["why"]), ("divergent", ["one_write"]))
                row = self.lineage(kind, (["n"],), ([],))
                self.assertEqual(row["class"], "divergent")
                self.assertEqual(row["differs"], [{
                    "what": kind, "alike": False, "right": [], "left": [{
                        "vault": VAULT, "note": "p.md", "lines": [10, 10],
                        "line_id": sha("n|")[7:19], "checksum": row["left"][0]["checksum"]}]}])

    def test_missing_data_is_not_taken_for_a_difference(self):
        """Every pair of what the sides show, with what each may be missing. A difference is
        certain only when a side that misses nothing lacks what the other shows."""
        lines = ([], ["n"], ["m"], ["m", "n"])
        gaps = ((0, 0), (1, 0), (0, 1))
        for left, right, ours, theirs in itertools.product(lines, lines, gaps, gaps):
            with self.subTest(left=left, right=right, ours=ours, theirs=theirs):
                row = self.lineage("replaced_by", (left, *ours), (right, *theirs))
                left_only, right_only = set(left) - set(right), set(right) - set(left)
                if (left_only and theirs == (0, 0)) or (right_only and ours == (0, 0)):
                    expected = "divergent"
                elif left_only or right_only or ours[0] or theirs[0]:
                    expected = "unresolved"
                else:
                    expected = "shared"
                self.assertEqual(row["class"], expected)
                self.assertEqual([(g["side"], g["count"]) for g in self.report["gaps"]
                                  if g["what"] == "later_lines_not_shown"],
                                 [(s, 1) for s, g in zip(compare.SIDES, (ours, theirs)) if g[0]])
                self.assertEqual(expected == "unresolved", bool(
                    set(row["why"]) - {"one_write"}) and expected != "divergent")

    def test_evidence(self):
        def cites(name, *documents, unopened=0, code=()):
            return snap(name, note("p.md", line(8, "x", "a" * 12 + ".1", unopened=unopened,
                                                code=list(code), documents=[
                {"vault": VAULT, "note": "sources/" + d, "checksum": sha(d + v)}
                for d, v in documents])))
        for left, right, line_class, verdict in [
            ([("k", "1")], [("k", "1")], "shared", "same"),
            ([("k", "1")], [("k", "2")], "divergent", "different"),
            ([("k", "1"), ("m", "1")], [("k", "2"), ("m", "1")], "divergent", "partly"),
            ([], [], "shared", "none"),
        ]:
            with self.subTest(left=left, right=right):
                row = self.one(cites("a", *left), cites("b", *right))
                self.assertEqual((row["class"], row["evidence"]["verdict"]), (line_class, verdict))
        # What does not open is unknown, also when it opens to neither.
        for ours, theirs, why in (
                (cites("a", ("k", "1")), cites("b", unopened=1), ["not_open_right"]),
                (cites("a", unopened=1), cites("b", unopened=1),
                 ["not_open_left", "not_open_right"])):
            row = self.one(ours, theirs)
            self.assertEqual((row["class"], row["why"], row["evidence"]["verdict"]),
                             ("unresolved", ["one_write", *why], "unknown"))
            report = run(ours, theirs)
            self.assertEqual(report["gaps"], [
                {"side": w[9:], "what": "citations_not_open", "vault": VAULT, "count": 1}
                for w in why])
        row = self.one(cites("a", code=["code://h/o/r/f@" + "1" * 40]),
                       cites("b", code=["code://h/o/r/f@" + "1" * 40]))
        self.assertEqual(row["evidence"]["verdict"], "same")

        documents = run(cites("a", ("k", "1")), cites("b", ("k", "2")))["vaults"][0]["documents"]
        self.assertEqual(classes(documents), [("unresolved", ["same_path_only"])])

    def test_documents_that_changed_places(self):
        def cites(name, first, second):
            return snap(name, note("p.md", line(8, "x", "a" * 12 + ".1", documents=[
                {"vault": VAULT, "note": "sources/k.md", "checksum": sha(first)},
                {"vault": VAULT, "note": "sources/m.md", "checksum": sha(second)}])))
        row = self.one(cites("a", "1", "2"), cites("b", "2", "1"))
        self.assertEqual((row["class"], row["evidence"]["verdict"]), ("divergent", "partly"))

    def test_records_of_one_side_are_not_added_up(self):
        def cites(number, write, *documents, **more):
            return line(number, "x", write + ".1", write, documents=[
                {"vault": VAULT, "note": "sources/" + d, "checksum": sha(d)} for d in documents],
                **more)
        ours = snap("a", note("p.md", cites(8, "a" * 12, "k", "m")))
        row = self.one(ours, snap("b", note("p.md", cites(8, "b" * 12, "k"),
                                            cites(9, "c" * 12, "m", said="2025"))))
        self.assertEqual((row["class"], row["evidence"]["verdict"], row["differs"]),
                         ("lookalike", "mixed", [{"what": "dates"}]))

    def test_a_renamed_document_is_the_same_document(self):
        def cites(name, path):
            return snap(name, note("p.md", line(8, name, documents=[
                {"vault": VAULT, "note": path, "checksum": sha("k")}])))
        documents = run(cites("a", "sources/k.md"), cites("b", "sources/n.md"))["vaults"][0]
        self.assertEqual(classes(documents["documents"]), [("shared", ["same_bytes"])])

    def test_one_sided_lines_are_counted_and_listed_only_when_asked(self):
        left, right = snap("a", note("secret.md", line(8, "x"))), snap("b")
        report = run(left, right)
        self.assertEqual(report["vaults"][0]["only_in"], {
            "left": {"lines": 1, "notes": 1}, "right": {"lines": 0, "notes": 0}})
        self.assertNotIn("secret", json.dumps(report) + compare.render(report))
        self.assertTrue(report["complete"])
        self.assertIn("does not say it was deleted", compare.render(report))
        listed = run(left, right, one_sided=True)["vaults"][0]["only_in"]["left"]
        self.assertEqual([listed["line_list"][0]["note"], listed["note_list"][0]["note"]],
                         ["secret.md"] * 2)

    def test_what_under_names_stays_out_of_the_report(self):
        ours = snap("a", note("p.md", line(8, "x")))
        ours["under"], ours["vaults"][0]["open"] = ["secret/deal.md"], False
        ours["vaults"][0]["notes"] = []
        report = run(ours, snap("b"))
        self.assertTrue(report["left"]["part"])
        self.assertNotIn("secret", json.dumps(report) + compare.render(report))

    def test_a_mapped_note_that_is_not_there_is_a_gap(self):
        report = run(snap("a", note("p.md", line(8, "x"))), snap("b"), mapping(("p.md", "q.md")))
        self.assertEqual(report["gaps"], [{"side": "right", "vault": VAULT, "note": "q.md",
                                           "what": "mapped_note_not_in_snapshot"}])

    def test_a_note_without_observations_stays_unresolved(self):
        report = run(snap("a", note("p.md", checksum=sha("n"))),
                     snap("b", note("p.md", checksum=sha("n"))))
        self.assertEqual(classes(report["vaults"][0]["notes"]),
                         [("unresolved", ["no_write_left", "no_write_right"])])

    def test_equal_bytes_pair_notes_that_share_no_observation(self):
        report = run(snap("a", note("p.md", checksum=sha("n"))),
                     snap("b", note("q.md", checksum=sha("n"))))
        row, = report["vaults"][0]["notes"]
        self.assertEqual((row["class"], row["same_bytes"], row["same_path"]),
                         ("unresolved", True, False))

    def test_skipped_files_make_the_comparison_incomplete(self):
        report = run(snap("a"), snap("b", skipped=2))
        self.assertEqual(report["gaps"], [{"side": "right", "what": "skipped_files", "count": 2}])
        self.assertFalse(report["complete"])
        self.assertIn("skipped 2 files", compare.render(report))

    def test_names_cannot_steer_a_terminal(self):
        path = "p\x1b[2J\u202e.md"
        text = compare.render(run(snap("a", note(path, line(8, "x"))),
                                  snap("b", note(path, line(8, "x")))))
        self.assertIn("p\\x1b[2J\\u202e.md", text)
        self.assertTrue(text.replace("\n", "").isprintable())


class Histories(unittest.TestCase):
    """Random histories of a copied root, compared with what really happened."""

    def side(self, rng, name, notes):
        """Goes on from a copy: writes, corrects, renames, deletes and types again. A note keeps
        its title, by which a correction in any note finds the line it is about."""
        notes = copy.deepcopy(notes)
        titles = {path: path for path in notes}
        for step in range(rng.randrange(9)):
            path = rng.choice(sorted(notes))
            lines, write = notes[path], "%s.%d" % (sha(name)[7:19], step + 1)
            number, what = max([7, *(x["line"] for x in lines)]) + 1, rng.randrange(7)
            made = {"truth": (name, step), "about": None}
            about = rng.choice(sorted(notes))
            if what == 0:
                lines.append({**line(number, rng.choice("tuvw"), write, name + str(step)), **made})
            elif what in (1, 2, 3) and notes[about]:
                # Of few wordings, so that both sides at times correct a line alike to the byte.
                old = rng.choice(notes[about])["digest"]
                lines.append({**line(number, "%s not %s" % (rng.choice("tu"), old), write), **made,
                              "about": (titles[about], old)})
            elif what == 4:
                new = "renamed-%s-%d.md" % (name, step)
                notes[new] = [{**x, "write": None} for x in notes.pop(path)]
                titles[new] = titles.pop(path)
            elif what == 5 and lines:
                # Typed again to the byte, in a write of its own.
                lines.append({**rng.choice(lines), "truth": made["truth"],
                              "line": number, "write": write})
            elif what == 6 and lines:
                lines.remove(rng.choice(lines))
        placed = [(path, x) for path in sorted(notes) for x in notes[path]]
        for path, x in placed:
            x["replaced_by"] = [{"note": other, "line": y["line"]} for other, y in placed
                                if y["about"] == (titles[path], x["digest"])]
            x["lost"] = int(x["about"] is not None and all(
                x["about"] != (titles[other], y["digest"]) for other, y in placed))
        return notes, {title: path for path, title in titles.items()}

    def expected(self, lines, paths):
        """The class of each pair of places that holds one record, from the rules in the README.
        `paths` are the notes that the map pairs."""
        def alone(side, place):
            return sum(p[0] == place[0] and x["digest"] == lines[side][place]["digest"]
                       for p, x in lines[side].items()) == 1

        def writes(a, b):
            return lines[0][a]["write"], lines[1][b]["write"]

        alike = {(a, b) for a, b in itertools.product(*lines)
                 if lines[0][a]["digest"] == lines[1][b]["digest"]}
        one = {(a, b) for a, b in alike if writes(a, b)[0] and writes(a, b)[0] == writes(a, b)[1]}
        one |= {(a, b) for a, b in alike if (a[0], b[0]) in paths and None in writes(a, b)
                and alone(0, a) and alone(1, b)}
        taken = [{pair[side] for pair in one} for side in (0, 1)]
        may_be_one = one | {(a, b) for a, b in alike if None in writes(a, b)
                            and a not in taken[0] and b not in taken[1]}

        def could_be_the_same(left, right, allowed):
            """Whether the later lines can be paired off one to one, tried in every way."""
            return len(left) == len(right) and any(
                all(pair in allowed for pair in zip(left, order))
                for order in itertools.permutations(right))

        classes = {}
        for a, b in one:
            later = [[(by["note"], by["line"]) for by in lines[side][place]["replaced_by"]]
                     for side, place in ((0, a), (1, b))]
            if not could_be_the_same(*later, may_be_one):
                classes[a, b] = "divergent"
            elif could_be_the_same(*later, one) and not lines[0][a]["lost"] + lines[1][b]["lost"]:
                classes[a, b] = "shared"
            else:
                classes[a, b] = "unresolved"
        return classes

    def check(self, seeds, mapped):
        seen = {c: 0 for c in compare.CLASSES}
        # Pairs that are no record of both, by class, equal bytes, and a record on one side.
        met = {key: 0 for key in itertools.product(("lookalike", "unresolved"), (True, False),
                                                   (True, False))}
        # How often a row says that all or some later lines are the same, and whether each side
        # has the same later lines to the byte.
        said = {key: 0 for key in itertools.product(("alike_later", "some_alike_later"),
                                                    (True, False))}
        for seed in seeds:
            rng = random.Random(seed)
            base = {"n%d.md" % i: [
                {**line(8 + k, rng.choice("stuv"), "%s.%d" % ("c" * 12, i + 1), "%d %d" % (i, k)),
                 "truth": ("base", i, k), "about": None} for k in range(rng.randrange(4))]
                for i in range(3)}
            sides, truth, names = [], [], []
            for name in "ab":
                notes, renamed = self.side(rng, name, base)
                names.append(renamed)
                truth.append({(path, x["line"]): x["truth"]
                              for path, lines in notes.items() for x in lines})
                sides.append(snap(name, *(note(path, *(
                    {k: v for k, v in x.items() if k not in ("truth", "about")}
                    for x in lines)) for path, lines in notes.items())))
            pairs = mapping(*((names[0][n], names[1][n]) for n in base) if mapped else ())
            report = run(*sides, pairs)
            back = {**pairs, "left": "b", "right": "a",
                    "notes": [{"left": p["right"], "right": p["left"]} for p in pairs["notes"]]}
            self.assertEqual(unordered(swapped(report)),
                             unordered(run(sides[1], sides[0], back)), seed)
            by_place = [{(n["note"], x["line"]): x for n in s["vaults"][0]["notes"]
                         for x in n["lines"]} for s in sides]
            paths = {(names[0][n], names[1][n]) for n in base} if mapped else set()
            expect = self.expected(by_place, paths)
            if not mapped:
                # Without a map, one record is exactly what came from one write that both know.
                self.assertEqual(expect.keys(), {
                    (a, b) for a, b in itertools.product(*by_place)
                    if truth[0][a] == truth[1][b]
                    and by_place[0][a]["write"] and by_place[1][b]["write"]}, seed)
            listed, rows = [set(), set()], {}
            for row in report["vaults"][0]["lines"]:
                seen[row["class"]] += 1
                places = [{(p["note"], p["lines"][0]) for p in row[s]} for s in compare.SIDES]
                for i in (0, 1):
                    listed[i] |= places[i]
                for pair in itertools.product(*places):
                    rows.setdefault(pair, []).append(row["class"])
                # What a row says of the later lines, held to the lines themselves. "The same on
                # both sides" needs each later line to have its like on the other side.
                later = [sorted(by_place[i][at]["digest"] for at in {
                    (by["note"], by["line"]) for place in places[i]
                    for by in by_place[i][place]["replaced_by"]}) for i in (0, 1)]
                listed_later = any(d["what"] in compare.LINEAGE for d in row["differs"])
                doubt = [w for w in row["why"] if w in ("alike_later", "some_alike_later")]
                if doubt == ["alike_later"]:
                    self.assertEqual((later[0], listed_later), (later[1], False), (seed, row))
                elif doubt:
                    self.assertEqual(doubt, ["some_alike_later"], (seed, row))
                    self.assertTrue(set(later[0]) & set(later[1]) and listed_later, (seed, row))
                    self.assertEqual(row["class"], "divergent", (seed, row))
                for w in doubt:
                    said[w, later[0] == later[1]] += 1
            # Which pairs must have a row is worked out here, before any row is looked at: every
            # pair of lines with the same words, unless both lines are part of a record that
            # both roots hold and the two are not that record together.
            in_a_record = [{pair[side] for pair in expect} for side in (0, 1)]
            needed = {}
            for pair in itertools.product(*by_place):
                one, two = by_place[0][pair[0]], by_place[1][pair[1]]
                if one["words"] != two["words"]:
                    continue
                if pair in expect:
                    needed[pair] = expect[pair]
                elif pair[0] not in in_a_record[0] or pair[1] not in in_a_record[1]:
                    # Not one record that both hold: apart when both writes are known.
                    apart = one["write"] and two["write"] and one["write"] != two["write"]
                    needed[pair] = "lookalike" if apart else "unresolved"
                    with_record = pair[0] in in_a_record[0] or pair[1] in in_a_record[1]
                    met[needed[pair], one["digest"] == two["digest"], with_record] += 1
                    if apart:
                        self.assertNotEqual(truth[0][pair[0]], truth[1][pair[1]], (seed, pair))
            self.assertEqual(needed.keys() - rows.keys(), set(), seed)
            self.assertEqual(rows.keys() - needed.keys(), set(), seed)
            for pair, verdict in needed.items():
                self.assertEqual(rows[pair], [verdict], (seed, pair))
            # Every line is in a row, or alone in its words.
            words = [{x["words"] for x in p.values()} for p in by_place]
            for i in (0, 1):
                alone = {p for p, x in by_place[i].items() if x["words"] not in words[1 - i]}
                self.assertEqual(alone, by_place[i].keys() - listed[i], seed)
                self.assertEqual(len(alone), report["vaults"][0]["only_in"][
                    compare.SIDES[i]]["lines"], seed)
        self.assertGreater(min(seen.values()), 100, seen)
        # Seldom: both sides must correct a line alike to the byte, and a rename must then cost
        # one of the two corrections its write id. Rules has each case by hand.
        self.assertEqual(said["alike_later", False], 0, said)
        self.assertGreater(min(said["alike_later", True], said["some_alike_later", False]), 5, said)
        # Equal bytes without a write id beside a record need a copy in another note, which
        # these histories hardly make. Rules has that case.
        self.assertGreater(min(n for key, n in met.items() if key != ("unresolved", True, True)),
                           100, met)

    def test_every_verdict_agrees_with_what_happened(self):
        self.check(range(2000), mapped=False)

    def test_every_verdict_agrees_when_a_map_follows_the_renames(self):
        self.check(range(2000), mapped=True)


class Input(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        for name in ("office.json", "van.json", "map.json"):
            shutil.copy(os.path.join(EXAMPLE, name), self.folder)

    def run_cli(self, *more, seed="0"):
        return subprocess.run(
            [sys.executable, os.path.join(HERE, "compare.py"), "office.json", "van.json",
             "--map", "map.json", *more],
            cwd=self.folder, capture_output=True, env={**os.environ, "PYTHONHASHSEED": seed})

    def edit(self, name, change):
        path = os.path.join(self.folder, name + ".json")
        with open(path, encoding="utf-8") as file:
            value = json.load(file)
        change(value)
        with open(path, "w", encoding="utf-8") as file:
            json.dump(value, file)

    def refused(self, says):
        done = self.run_cli()
        self.assertEqual((done.returncode, done.stdout), (2, b""))
        self.assertIn(says, done.stderr.decode())

    def test_the_same_bytes_every_time(self):
        for more in ((), ("--json",), ("--json", "--one-sided")):
            runs = [self.run_cli(*more, seed=str(seed)) for seed in range(5)]
            self.assertEqual({r.returncode for r in runs}, {1})
            self.assertEqual(len({r.stdout for r in runs}), 1)
        self.assertEqual(sorted(os.listdir(self.folder)), ["map.json", "office.json", "van.json"])

    def test_a_whole_comparison_exits_0(self):
        self.edit("map", lambda m: m["vaults"].pop())
        for name in ("office", "van"):
            self.edit(name, lambda s: s["vaults"].pop())
        done = self.run_cli()
        self.assertEqual(done.returncode, 0)
        self.assertIn(b"No known gaps", done.stdout)

    def test_two_snapshots_need_two_names(self):
        self.edit("van", lambda s: s.update(root="office"))
        self.refused("both snapshots call their root office")

    def test_a_map_the_wrong_way_round_is_refused(self):
        self.edit("map", lambda m: m.update(left="van", right="office"))
        self.refused("the map's left root is van")

    def test_a_map_pairs_a_vault_once_and_notes_only_in_paired_vaults(self):
        extra = {"left": "team/depot", "right": "org"}
        self.edit("map", lambda m: m["vaults"].append(extra))
        self.refused("pairs a left vault twice")
        self.edit("map", lambda m: (m["vaults"].pop(), m["notes"].append({
            "left": {"vault": "team/depot", "note": "a.md"},
            "right": {"vault": "team/night", "note": "a.md"}})))
        self.refused("vaults it does not pair")

    def test_a_map_pairs_a_note_once(self):
        def pair(left, right):
            return {"left": {"vault": VAULT, "note": left},
                    "right": {"vault": VAULT, "note": right}}
        for second, side in ((pair("a.md", "c.md"), "left"), (pair("c.md", "b.md"), "right")):
            self.setUp()
            self.edit("map", lambda m: m["notes"].extend([pair("a.md", "b.md"), second]))
            self.refused("pairs a %s note twice" % side)

    def test_malformed_files_are_refused(self):
        for change in (lambda s: s.update(more=1), lambda s: s.pop("skipped"),
                       lambda s: s.update(skipped=True),
                       lambda s: s["vaults"].append(s["vaults"][0]),
                       lambda s: s["vaults"][0]["notes"][0].update(checksum="sha256:0"),
                       lambda s: s["vaults"][0]["notes"][0]["lines"][0].update(line=0),
                       lambda s: s["vaults"][0]["notes"][0]["lines"][0].update(
                           replaced_by=[{"note": "gone.md", "line": 1}])):
            self.setUp()
            self.edit("van", change)
            self.refused("van.json is not a snapshot")
        path = os.path.join(self.folder, "van.json")
        for raw in (b"", b"{", b"\xff", b'{"a": 1, "a": 2}', b"[" * 100000):
            with open(path, "wb") as file:
                file.write(raw)
            self.refused("cannot read van.json")


def fingerprint(folder):
    found = {}
    for where, folders, files in os.walk(folder):
        for name in folders + files + ["."]:
            path = os.path.join(where, name)
            stat = os.lstat(path)
            data = b""
            if name in files and not os.path.islink(path):
                with open(path, "rb") as file:
                    data = file.read()
            found[path] = (stat.st_mode, stat.st_mtime_ns, stat.st_size, data)
    return found


@unittest.skipUnless(BINARY, "EXOGRAPH names no binary")
class Live(unittest.TestCase):
    """Real roots, asked through the binary."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        home = unittest.mock.patch.dict(os.environ, {"HOME": self.folder})
        home.start()
        self.addCleanup(home.stop)
        self.count = 0

    def snapshot(self, root, name, *more, person="mira", vaults=(VAULT,), binary=BINARY, code=0):
        self.count += 1
        out = os.path.join(self.folder, "%d.json" % self.count)
        args = ["--binary", binary, "--root", root, "--as", "person:" + person, "--name", name,
                *(x for v in vaults for x in ("--vault", v)), *more]
        said, wrong = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(wrong):
            self.assertEqual(snapshot.main([*args, "--out", out]), code, wrong.getvalue())
        self.said, self.wrong = said.getvalue(), wrong.getvalue()
        if code:
            self.assertFalse(os.path.exists(out))
            return None
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)
        with open(out, encoding="utf-8") as file:
            value = json.load(file)
        self.assertTrue(compare.is_snapshot(value))
        return value

    def tool(self, root, name, args, person="mira"):
        return json.loads(subprocess.check_output(
            [BINARY, "call", "--root", root, "--as", "person:" + person, name, json.dumps(args)]))

    def append(self, root, path, *observations, title=None, person="mira"):
        args = {"vault": VAULT, "note": path, "observations": [
            {"category": c, "text": t, "provenance": "stated", "sources": [{"title": "Kickoff"}]}
            for c, t in observations]}
        if title:
            args["title"] = title
        else:
            args["expected_checksum"] = self.tool(root, "read", {
                "vault": VAULT, "note": path}, person)["loc"]["checksum"]
        return [w["line_id"] for w in self.tool(root, "note_append", args, person)["written"]]

    def root(self, config=example_roots.CONFIG):
        root = os.path.join(self.folder, "one")
        example_roots.put(os.path.join(root, "exograph.toml"), config)
        example_roots.put(os.path.join(root, "vaults", VAULT, "sources", "kickoff.md"),
                          "---\ntitle: Kickoff\n---\nMira: twelve crates.\n")
        return root

    def test_the_example_is_what_the_binary_says_and_the_roots_do_not_change(self):
        office, van = example_roots.make(self.folder)
        before = fingerprint(office), fingerprint(van)
        vaults = (VAULT, "team/night")
        self.assertEqual(self.snapshot(office, "office", vaults=vaults), example("office"))
        self.assertEqual(self.snapshot(van, "van", person="jonas", vaults=vaults), example("van"))
        self.assertEqual((fingerprint(office), fingerprint(van)), before)

    def test_a_copied_root_that_went_its_own_way(self):
        one = self.root()
        ids = self.append(one, "stock.md", ("decision", "Count on Mondays"),
                          ("rule", "Label the crates"), title="Stock")
        self.append(one, "roads.md", ("decision", "Take the coast road"), title="Roads")
        two = os.path.join(self.folder, "two")
        shutil.copytree(one, two)
        for root, text in ((one, "Count on Fridays"), (two, "Count twice a week")):
            self.append(root, "stock.md", ("supersedes", "%s [[Stock#^%s]]" % (text, ids[0])),
                        ("rule", "Close the gate"))
            self.append(root, "radio.md", ("fact", text), title="Radio")
        os.rename(os.path.join(two, "vaults", VAULT, "roads.md"),
                  os.path.join(two, "vaults", VAULT, "ways.md"))
        # With an index in one of them, which must stay as it is too.
        subprocess.run([BINARY, "sync", "--root", two, "--no-fetch"], check=True,
                       stdout=subprocess.DEVNULL)
        self.assertTrue(os.path.isdir(os.path.join(two, "index")))
        before = fingerprint(one), fingerprint(two)
        left, right = self.snapshot(one, "a"), self.snapshot(two, "b")
        self.assertEqual((fingerprint(one), fingerprint(two)), before)
        report = run(left, right)["vaults"][0]
        self.assertEqual(sorted((r["class"], r["left"][0]["note"], r["left"][0]["lines"][0])
                                for r in report["lines"]), [
            ("divergent", "stock.md", 12), ("lookalike", "stock.md", 15),
            ("shared", "stock.md", 13), ("unresolved", "roads.md", 8 + 4)])
        self.assertEqual({r["left"]["note"]: r["class"] for r in report["notes"]}, {
            "stock.md": "divergent", "radio.md": "lookalike", "roads.md": "unresolved"})
        report = run(left, right, mapping(("roads.md", "ways.md")))["vaults"][0]
        self.assertEqual({r["left"]["note"]: r["class"] for r in report["notes"]}["roads.md"],
                         "shared")

    def test_a_closed_vault_gives_what_a_missing_one_gives(self):
        office, _ = example_roots.make(self.folder)
        closed = self.snapshot(office, "x", person="jonas", vaults=("team/night",))
        self.assertIn("team/night: not open to this reader, or no such vault", self.said)
        missing = self.snapshot(office, "x", person="jonas", vaults=("team/nowhere",))
        self.assertEqual(json.dumps(closed).replace("team/night", "team/nowhere"),
                         json.dumps(missing))

    def test_only_what_is_asked_for_is_kept(self):
        office, _ = example_roots.make(self.folder)
        kept = self.snapshot(office, "x", "--under", "projects/cold-store.md")
        self.assertEqual([n["note"] for n in kept["vaults"][0]["notes"]],
                         ["projects/cold-store.md"])
        self.assertEqual(self.snapshot(office, "x", "--under", "proj")["vaults"][0]["notes"], [])
        self.assertEqual(self.snapshot(office, "x", "--under", "projects/cold-store.md/")["vaults"],
                         kept["vaults"])
        self.assertEqual(self.snapshot(office, "x", "--under", "./projects"),
                         self.snapshot(office, "x", "--under", "projects"))
        for under in ("", ".", "..", "../projects", "projects/../..", "/projects"):
            self.snapshot(office, "x", "--under", under, code=2)
            self.assertIn("--under takes", self.wrong)

    def test_a_long_note_is_read_whole(self):
        root = self.root()
        lines = ["- [fact] %d %s #stated (2026-11-01)" % (i, "\u00e9" * (i % 7) * 40)
                 for i in range(1500)] + ["- [fact] %s #hunch (2026)" % ("w" * 60000)] * 3
        example_roots.put(os.path.join(root, "vaults", VAULT, "long.md"),
                          "# Long\n\n" + "\n".join(lines) + "\n")
        kept = self.snapshot(root, "x")["vaults"][0]["notes"][0]["lines"]
        self.assertEqual([x["line"] for x in kept], list(range(3, 1506)))
        self.assertEqual([x["digest"] for x in kept], [sha(x[2:]) for x in lines])

    def test_marks_are_told_from_words(self):
        root = self.root()
        example_roots.put(os.path.join(root, "vaults", VAULT, "marks.md"), "\n".join([
            "- [rule] Close the gate",
            "  - [rule] @effective[2026-01,2027) Close  the gate #stated (by:mira 2026-01)"
            " src:[[Kickoff]] @m4 src:[[Lost]] p.3 (2026-01-05)  ",
            "- [rule] @effective:2026 Close the gate (unsourced - owner fiat, call) #hunch\r",
            "- [fact] Close the gate",
            "- [rule] Close the gate at [[Kickoff]]", ""]))
        kept = self.snapshot(root, "x")["vaults"][0]["notes"][0]["lines"]
        self.assertEqual([x["words"] == kept[0]["words"] for x in kept], [True] * 3 + [False] * 2)
        self.assertEqual([(x["effective"], x["said"], x["provenance"]) for x in kept[:3]], [
            ([], None, None), (["@effective[2026-01,2027)"], "2026-01-05", "stated"),
            (["@effective:2026"], None, "hunch")])
        self.assertEqual((kept[1]["unopened"], [d["note"] for d in kept[1]["documents"]]),
                         (1, ["sources/kickoff.md"]))

    def test_a_correction_that_finds_nothing_is_a_doubt(self):
        root = self.root()
        gate, held = "- [rule] Close the gate #stated (2026)", "hidden"
        example_roots.put(os.path.join(root, "vaults", VAULT, "p.md"), "\n".join([
            gate, "- [rule] Another #stated (2026)",
            "- [supersedes] No [[Gone#^%s]] #stated (2026)" % example_roots.line_id(gate), ""]))
        first, second, _ = self.snapshot(root, "x")["vaults"][0]["notes"][0]["lines"]
        self.assertEqual((first["replaced_by"], first[held]["replaced_by"]), ([], 1))
        self.assertEqual(second[held]["replaced_by"], 0)

    def test_a_correction_that_names_no_line(self):
        root = self.root()
        example_roots.put(os.path.join(root, "vaults", VAULT, "p.md"), "\n".join([
            "- [%s] Count daily #stated (2026)" % c
            for c in ("supersedes", "superseded", "contradiction", "endorsed", "rule")]) + "\n")
        kept = self.snapshot(root, "x")["vaults"][0]["notes"][0]["lines"]
        self.assertEqual([x["lost"] for x in kept], [1, 1, 1, 1, 0])

    def test_every_folder_of_the_root_is_known(self):
        office, _ = example_roots.make(self.folder)
        linked = os.path.join(self.folder, "linked")
        os.makedirs(os.path.join(linked, "deep"))
        os.symlink(linked, os.path.join(office, "vaults", "team", "linked"))
        known = snapshot.folders_of(office)
        for folder in (os.path.join(office, "vaults", VAULT, "projects"),
                       os.path.join(office, "vaults", VAULT, ".exograph", "writes"),
                       os.path.join(linked, "deep")):
            self.assertIn(snapshot.identity(folder), known)
        self.assertNotIn(snapshot.identity(self.folder), known)

    def test_a_correction_whose_line_was_edited_in_one_root(self):
        one = self.root()
        ids = self.append(one, "stock.md", ("decision", "Count on Mondays"), title="Stock")
        self.append(one, "review.md", ("supersedes", "Count daily [[Stock#^%s]]" % ids[0]),
                    title="Review")
        two = os.path.join(self.folder, "two")
        shutil.copytree(one, two)
        stock = os.path.join(two, "vaults", VAULT, "stock.md")
        with open(stock, encoding="utf-8") as file:
            text = file.read()
        example_roots.put(stock, text.replace("Mondays", "Tuesdays"))
        report = run(self.snapshot(one, "a"), self.snapshot(two, "b"))
        self.assertEqual([(r["left"][0]["note"], r["class"], r["why"])
                          for r in report["vaults"][0]["lines"]],
                         [("review.md", "unresolved", ["one_write", "lost_right"])])
        self.assertFalse(report["complete"])

    def test_under_says_nothing_of_the_notes_it_leaves_out(self):
        root = self.root()
        gate = "- [rule] Close the gate #stated (2026) src:[[Kickoff]]"
        example_roots.put(os.path.join(root, "vaults", VAULT, "open", "p.md"),
                          "# P\n" + gate + "\n")
        secret = ["- [%s] No [[P#^%s]] #stated (2026)" % (c, example_roots.line_id(gate))
                  for c in ("supersedes", "contradiction", "endorsed")]
        secret.append("- [supersedes] No [[Gone#^0123456789ab]] #stated (2026)")
        example_roots.put(os.path.join(root, "vaults", VAULT, "secret", "deal.md"),
                          "\n".join(secret) + "\n")
        kept = self.snapshot(root, "x", "--under", "open")
        held, = kept["vaults"][0]["notes"][0]["lines"]
        self.assertEqual(held["hidden"], {"replaced_by": 1, "disputed_by": 1, "endorsed_by": 1})
        text = json.dumps(kept)
        for word in ("secret", "deal", "0123456789ab", *(sha(x[2:])[7:19] for x in secret)):
            self.assertNotIn(word, text)
        # The same root read whole names them, and then nothing is hidden.
        whole = self.snapshot(root, "y")["vaults"][0]["notes"][0]["lines"][0]
        self.assertEqual([len(whole[k]) for k in compare.LINEAGE], [1, 1, 1])
        self.assertEqual(set(whole["hidden"].values()), {0})

    def test_skipped_files_are_a_gap(self):
        root = self.root()
        os.symlink("sources/kickoff.md", os.path.join(root, "vaults", VAULT, "link.md"))
        self.assertEqual(self.snapshot(root, "a")["skipped"], 1)

    def test_a_root_that_changes_meanwhile_gives_no_snapshot(self):
        office, _ = example_roots.make(self.folder)
        target = os.path.join(office, "vaults", VAULT, "projects/routes.md")
        calls, wrapper = os.path.join(self.folder, "calls"), os.path.join(self.folder, "wrapper")
        with open(target, "rb") as file:
            original = file.read()
        still = [self.snapshot(office, "x")]
        with open(target, "a") as file:
            file.write("- [fact] New\n")
        still.append(self.snapshot(office, "x"))
        codes = []
        # One call at a time, so that "the call number n" is one moment.
        jobs = unittest.mock.patch.object(snapshot, "JOBS", 1)
        jobs.start()
        self.addCleanup(jobs.stop)
        for at in range(1, 100):
            with open(target, "wb") as file:
                file.write(original)
            with contextlib.suppress(FileNotFoundError):
                os.remove(calls)
            # The binary, and somebody who adds a line just before the call number `at`.
            example_roots.put(wrapper, "#!/bin/sh\necho x >> '%s'\nif [ $(wc -l < '%s') -eq %d ]; "
                              "then echo '- [fact] New' >> '%s'; fi\nexec '%s' \"$@\"\n"
                              % (calls, calls, at, target, os.path.abspath(BINARY)))
            os.chmod(wrapper, 0o755)
            out = os.path.join(self.folder, "changed-%d.json" % at)
            with contextlib.redirect_stderr(io.StringIO()) as wrong, \
                    contextlib.redirect_stdout(io.StringIO()):
                codes.append(snapshot.main([
                    "--binary", wrapper, "--root", office, "--as", "person:mira",
                    "--name", "x", "--vault", VAULT, "--out", out]))
            if codes[-1] == 0:
                with open(out, encoding="utf-8") as file:
                    self.assertIn(json.load(file), still, at)
            else:
                self.assertIn("changed while it was read", wrong.getvalue())
            with open(calls) as file:
                if len(file.readlines()) < at:
                    break
        self.assertEqual(set(codes), {0, 2})
        self.assertGreater(codes.count(2), 5)

    def test_nothing_is_written_over_or_into_the_root(self):
        office, _ = example_roots.make(self.folder)
        before = fingerprint(office)
        base = ["--binary", BINARY, "--root", office, "--as", "person:mira", "--name", "x",
                "--vault", VAULT, "--out"]
        there = os.path.join(self.folder, "there.json")
        example_roots.put(there, "mine")
        # The vaults may be elsewhere, behind a link.
        moved = os.path.join(self.folder, "moved")
        os.mkdir(moved)
        shutil.copy(os.path.join(office, "exograph.toml"), moved)
        os.symlink(os.path.join(office, "vaults"), os.path.join(moved, "vaults"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(snapshot.main([
                *base[:3], moved, *base[4:], os.path.join(office, "vaults", VAULT, "x.json")]), 2)
        os.symlink(office, os.path.join(self.folder, "Office"))
        # A vault nobody asked for, which is a link to a folder elsewhere.
        linked = os.path.join(self.folder, "linked")
        os.mkdir(linked)
        os.symlink(linked, os.path.join(office, "vaults", "team", "linked"))
        before = fingerprint(office)
        for out, says in ((os.path.join(office, "x.json"), "inside the root"),
                          (os.path.join(self.folder, "Office", "vaults", "x.json"),
                           "inside the root"),
                          (os.path.join(linked, "x.json"), "inside the root"),
                          (os.path.join(self.folder, "none", "x.json"), "No such file"),
                          (there, "File exists")):
            wrong = io.StringIO()
            with contextlib.redirect_stderr(wrong):
                self.assertEqual(snapshot.main([*base, out]), 2)
            self.assertIn(says, wrong.getvalue())
        self.assertEqual(fingerprint(office), before)
        with open(there) as file:
            self.assertEqual(file.read(), "mine")

    def test_a_checkout_inside_the_root_stays_as_it_was(self):
        """Python keeps the bytecode of what a script imports beside it, unless it is told not
        to. Here that would be in the root."""
        office, _ = example_roots.make(self.folder)
        checkout = os.path.join(office, "checkout")
        for part in ("scripts/compare-roots/snapshot.py", "eval/mcp.py"):
            os.makedirs(os.path.dirname(os.path.join(checkout, part)), exist_ok=True)
            shutil.copy(os.path.join(HERE, "..", "..", part), os.path.join(checkout, part))
        before = fingerprint(office)
        out = os.path.join(self.folder, "out.json")
        # Python as it is when nobody has set anything, whatever this test was started with.
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        done = subprocess.run(
            [sys.executable, os.path.join(checkout, "scripts", "compare-roots", "snapshot.py"),
             "--binary", os.path.abspath(BINARY), "--root", office, "--as", "person:mira",
             "--name", "office", "--vault", VAULT, "--out", out],
            env=env, cwd=self.folder, capture_output=True)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertEqual(fingerprint(office), before)
        self.assertEqual([path for path in before if "__pycache__" in path], [])
        with open(out, encoding="utf-8") as file:
            self.assertEqual(json.load(file)["vaults"], example("office")["vaults"][:1])

    def test_a_caller_the_root_does_not_know_gets_nothing(self):
        office, _ = example_roots.make(self.folder)
        self.snapshot(office, "x", person="nobody", code=2)

    @unittest.skipUnless(shutil.which("strace"), "strace is not installed")
    def test_no_connection_is_opened(self):
        config = example_roots.CONFIG + '\n[[repo]]\nurl = "https://example.invalid/o/r.git"\n'
        root = self.root(config)
        anchor = "code://example.invalid/o/r/f.rs@" + "1" * 40
        self.append(root, "p.md", ("fact", "See " + anchor), title="P")
        before = fingerprint(root)
        out, log = os.path.join(self.folder, "s.json"), os.path.join(self.folder, "trace")
        trace = ["strace", "-f", "-e", "trace=socket,connect,sendto,sendmsg", "-o", log]
        subprocess.run([*trace, sys.executable, os.path.join(HERE, "snapshot.py"),
                        "--binary", BINARY, "--root", root, "--as", "person:mira", "--name", "x",
                        "--vault", VAULT, "--out", out], check=True, stdout=subprocess.DEVNULL)
        with open(log) as file:
            snapshot_calls = [x for x in file if "(" in x and "+++" not in x and "---" not in x]
        subprocess.run([*trace, sys.executable, os.path.join(HERE, "compare.py"),
                        *(os.path.join(EXAMPLE, n + ".json") for n in ("office", "van")),
                        "--map", os.path.join(EXAMPLE, "map.json")], stdout=subprocess.DEVNULL)
        with open(log) as file:
            compare_calls = [x for x in file if "(" in x and "+++" not in x and "---" not in x]
        self.assertEqual((snapshot_calls, compare_calls), ([], []))
        self.assertEqual(fingerprint(root), before)
        with open(out, encoding="utf-8") as file:
            kept = json.load(file)["vaults"][0]["notes"][0]["lines"][0]
        self.assertEqual(kept["code"], [anchor])


if __name__ == "__main__":
    unittest.main()
