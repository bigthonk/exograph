"""Offline counterexamples for the judge. No binary needed."""

from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from cases import (ARRIVED, BASE, BEFORE, BOTH, CHAIN, CHANGED, EDIT, LATE,
                   OLD, PENDING, PUBLIC, TEAM, cases)
from checker import Missing, check_links, check_read
from run import READERS, call, samples


def links():
    return {"edges": [{"kind": "relation", "name": "supersedes", "depth": 1,
                       "from": EDIT.loc(EDIT.lines[0]), "to": BASE.loc(OLD)}],
            "more": False, "vaults": READERS["ali"]}


def read():
    edit = EDIT.lines[0]
    return {"loc": EDIT.loc(), "text": EDIT.text, "truncated": False, "vaults": ["org"],
            "lines": [{"loc": EDIT.loc(edit), "category": "supersedes",
                       "pointers": [{"type": "supersedes", "line_id": OLD.id,
                                     "target": "Hours", "resolved": True}],
                       "valid": {"from": "2026-03-01"}, "sources": []}]}


class Judge(unittest.TestCase):
    def test_every_edge_has_two_visible_ends(self):
        for case in [*cases(), BEFORE, LATE, CHAIN, PENDING, ARRIVED, CHANGED, PUBLIC, BOTH]:
            rows = [(line.name, (note, line)) for note in case.notes for line in note.lines]
            lines = dict(rows)
            self.assertEqual(len(rows), len(lines))
            for src, dst in case.edges:
                note, edit = lines[src]
                target, old = lines[dst]
                self.assertEqual(note.vault, target.vault)
                self.assertEqual(edit.pin, old.id)

    def test_exact_edges(self):
        def check(reply):
            return check_links(LATE, EDIT, reply, READERS["ali"])

        self.assertEqual(check(links()), [])
        edge = links()["edges"][0]
        reverse = {**edge, "from": edge["to"], "to": edge["from"]}
        away = {**edge, "to": {**edge["to"], "vault": TEAM}}
        for edges in ([], [edge, edge], [reverse], [away]):
            self.assertTrue(check(dict(links(), edges=edges)))
        self.assertNotIn(TEAM, str(check(dict(links(), edges=[away]))))

    def test_wrong_holder_same_id(self):
        case = next(c for c in cases() if c.name == "holder")
        reply = links()
        twin = case.notes[0]
        reply["edges"][0]["to"] = twin.loc(twin.lines[0])
        errors = check_links(case, EDIT, reply, READERS["ali"])
        self.assertIn("edit supersedes copy", str(errors))
        self.assertIn("edit supersedes old", str(errors))

    def test_explicit_unresolved(self):
        reply = read()
        self.assertEqual(check_read(LATE, EDIT, reply), [])
        pointer = reply["lines"][0]["pointers"][0]
        pointer["resolved"] = False
        self.assertEqual(check_read(PENDING, EDIT, reply), [])
        self.assertTrue(check_read(LATE, EDIT, reply))
        for value in (0, None, "false"):
            pointer["resolved"] = value
            self.assertTrue(check_read(PENDING, EDIT, reply))
        del pointer["resolved"]
        self.assertTrue(check_read(PENDING, EDIT, reply))
        del reply["lines"][0]["pointers"]
        with self.assertRaises(Missing):
            check_read(PENDING, EDIT, reply)

    def test_reverse_and_dates(self):
        by = [EDIT.loc(EDIT.lines[0])]
        row = dict(loc=BASE.loc(OLD), category="rule", pointers=[], sources=[],
                   valid={"from": OLD.day, "to": "2026-03-01"}, superseded_by=by)
        reply = dict(loc=BASE.loc(), text=BASE.text, truncated=False, vaults=["org"],
                     lines=[row], superseded=[dict(line=5, by=by)])
        self.assertEqual(check_read(LATE, BASE, reply), [])
        del row["valid"]["to"]
        row["superseded_by"] = []
        reply["superseded"] = []
        self.assertEqual(check_read(LATE, BASE, reply),
                         ["old.superseded_by", "old.valid", "note.superseded"])

    def test_gaps_are_not_negatives(self):
        for reply in ({}, {"more": False}, dict(links(), more=True), dict(links(), cut=True),
                      dict(links(), cursor="next"), dict(links(), edges=[{"cut": True}])):
            with self.assertRaises(Missing):
                check_links(LATE, EDIT, reply, READERS["ali"])
        for reply in (dict(read(), truncated=True), dict(read(), lines=[]),
                      dict(read(), error={"code": "not_found"})):
            with self.assertRaises(Missing):
                check_read(LATE, EDIT, reply)

    @patch("run.subprocess.run")
    def test_denied_requires_explicit_not_found(self, invoke):
        for status, output in [(0, b"{}"), (1, b""), (1, b'{"error":{"code":"other"}}')]:
            invoke.return_value = subprocess.CompletedProcess([], status, output, b"")
            with self.assertRaises(Missing):
                call("binary", Path("."), "bo", BOTH.notes[-1], "read", denied=True)

    @patch("run.observe")
    def test_hidden_difference_is_reported_without_content(self, observe):
        def answers(binary, root, case, reader="ali"):
            if reader == "bo" and (root / "vaults" / TEAM).exists():
                return [], {"leak": "private data"}
            return [], {}

        observe.side_effect = answers
        issues, _ = dict(samples(None, False))["limited"]
        self.assertTrue(issues)
        self.assertNotIn("private data", str(issues))


if __name__ == "__main__":
    unittest.main()
