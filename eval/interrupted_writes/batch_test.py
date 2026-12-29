#!/usr/bin/env python3
"""Check the batch reader with synthetic detailed reads and incoming relations."""

import json
import unittest
from unittest.mock import Mock

import batch
import durable
import run
from run_test import HEAD, line


class Batch(unittest.TestCase):
    def setUp(self):
        self.notes = {}
        self.rows = self.note(run.LOG, ["again", "ferry", "again"])
        self.match = {"status": "matched", "write_id": self.rows[0]["write_id"],
                      "written": [{"line": r["loc"]["lines"][0], "line_id": r["loc"]["line_id"]}
                                  for r in self.rows]}
        self.reader = batch.Batch(self.match)
        self.read = Mock(side_effect=self.notes.get)
        self.edges = []

    def note(self, path, words):
        text = HEAD + "".join(line(word) + "\n" for word in words)
        loc = dict(vault=run.VAULT, note=path, checksum=durable.checksum(text.encode()))
        ident = "aaaaaaaaaaaa.1" if path == run.LOG else "bbbbbbbbbbbb.1"
        rows = [dict(loc=dict(loc, lines=[n, n], line_id=durable.line_id(row)),
                     write_id=ident, category="decision", valid={"from": "2026-12-01"})
                for n, row in enumerate(text.splitlines(), 1) if row.startswith("- [")]
        self.notes[path] = dict(loc=loc, vaults=[run.VAULT], text=text, truncated=False, lines=rows)
        return rows

    def replace(self, old, new, day="2026-12-02"):
        loc = old["loc"]
        pointer = dict(type="supersedes", target=batch.TITLES[loc["note"]], line_id=loc["line_id"], resolved=True)
        new.update(category="supersedes", pointers=[pointer], valid={"from": day})
        old["valid"]["to"] = day
        by = old.setdefault("superseded_by", [])
        if not by:
            self.notes[loc["note"]].setdefault("superseded", []).append(dict(line=loc["lines"][0], by=by))
        by.append(new["loc"])
        self.edges.append({"kind": "relation", "name": "supersedes", "from": new["loc"], "to": loc})

    def incoming(self, note, ident):
        edges = [e for e in self.edges if (e["to"]["note"], e["to"]["line_id"]) == (note, ident)]
        return dict(edges=edges, more=False, vaults=[run.VAULT])

    def check(self, states):
        report = self.reader.report(self.read, self.incoming)
        self.assertEqual(report["delivery"], "delivered")
        members = report["members"]
        self.assertEqual([m["state"] for m in members], states.split())
        for m in members:
            self.assertEqual("current" in m, m["state"] in ("current", "replaced"))
        return members

    def test_equal_lines_keep_both_occurrences(self):
        members = self.check("current current current")
        self.assertEqual([m["current"]["lines"] for m in members], [[5, 5], [6, 6], [7, 7]])
        self.assertEqual(members[0]["current"]["line_id"], members[2]["current"]["line_id"])

    def test_a_pointer_addresses_both_equal_occurrences(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[0], new)
        self.replace(self.rows[2], new)
        self.edges.pop()  # links names only the first occurrence of the ID
        first, _, last = self.check("replaced current replaced")
        self.assertEqual(first["current"], last["current"])
        self.assertNotEqual(first["original"], last["original"])

    def test_line_id_alone_cannot_identify_an_occurrence(self):
        self.match["written"].reverse()
        self.check("unavailable unavailable unavailable")

    def test_only_a_match_establishes_delivery(self):
        for status in ("unresolved", "unchanged"):
            self.assertEqual(batch.Batch({"status": status}).report(self.read, self.incoming),
                             {"delivery": "unknown", "members": []})
        self.read.assert_not_called()

    def test_incomplete_or_mismatched_original(self):
        body = self.notes[run.LOG]
        for bad in (None, dict(body, next=[8, 9]), dict(body, lines=self.rows[:2]),
                    dict(body, truncated=True), dict(body, vaults=[])):
            self.notes[run.LOG] = bad
            self.assertEqual(self.check("unavailable unavailable unavailable"), [{"state": "unavailable"}] * 3)
        self.notes[run.LOG] = body
        self.rows[1]["write_id"] = "aaaaaaaaaaaa.2"
        self.check("unavailable unavailable unavailable")

    def test_chain_then_hidden_tail_does_not_revive_either_predecessor(self):
        first, last = self.note(run.NEW, ["next", "final"])
        self.replace(self.rows[1], first)
        self.replace(first, last, "2026-12-03")
        middle = self.check("current replaced current")[1]
        self.assertEqual(middle["current"], dict(last["loc"], write_id=last["write_id"]))
        self.assertEqual(self.read.call_count, 2)
        del first["superseded_by"], first["valid"]["to"], self.notes[run.NEW]["superseded"]
        self.edges.pop()
        self.check("current unavailable current")

    def test_stale_partial_or_denied_replacement(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        body = self.notes[run.NEW]
        for bad in (None, dict(body, cut=True), dict(body, lines=[]), dict(body, text="wrong")):
            self.notes[run.NEW] = bad
            self.assertNotIn(run.NEW, json.dumps(self.check("current unavailable current")))
        self.notes[run.NEW] = body
        new["pointers"][0]["resolved"] = False
        self.check("current unavailable current")
        new["pointers"][0]["resolved"] = True
        self.incoming = Mock(return_value=dict(edges=[], more=True, vaults=[run.VAULT]))
        self.check("unavailable unavailable unavailable")

    def test_competing_corrections_withhold_a_winner(self):
        for new in self.note(run.NEW, ["one", "two"]):
            self.replace(self.rows[1], new)
        self.check("current contested current")

    def test_contradiction_then_missing_evidence(self):
        challenge, = self.note(run.NEW, ["challenge"])
        self.edges.append({"kind": "relation", "name": "contradicts",
                           "from": challenge["loc"], "to": self.rows[1]["loc"]})
        self.check("current contested current")
        self.edges.clear()
        self.check("current unavailable current")

    def test_index_unavailable_at_either_read(self):
        self.read.side_effect = run.NotIndexed()
        self.check("unavailable unavailable unavailable")
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        self.read.side_effect = [self.notes[run.LOG], run.NotIndexed()]
        self.check("current unavailable current")

    def test_missing_links_do_not_erase_an_observed_correction(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        self.edges.clear()
        self.check("current unavailable current")
        del self.rows[1]["superseded_by"], self.rows[1]["valid"]["to"], self.notes[run.LOG]["superseded"]
        self.check("current unavailable current")

    def test_no_action_on_an_unconfirmed_date_or_back_pointer(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        new["valid"]["from"] = "2026-12-03"
        self.check("current unavailable current")
        new["valid"]["from"] = "2026-12-02"
        new["pointers"][0]["target"] = "Another"
        self.check("current unavailable current")

    def test_only_effective_lines_are_current(self):
        for validity in ({"from": "2026-12-01", "to": "2026-12-02"},
                         {"from": "12/02"}, {"from": "2026-12-20"}):
            self.rows[1]["valid"] = validity
            self.check("current unavailable current")

    def test_future_and_backdated_corrections(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        for day in ("2026-12-20", "2026-11-30"):
            new["valid"]["from"] = self.rows[1]["valid"]["to"] = day
            self.check("current unavailable current")

    def test_replacement_needs_its_category_and_write_id(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        for changes in (dict(category="decision"), dict(write_id="bad")):
            self.notes[run.NEW]["lines"] = [dict(new, **changes)]
            self.check("current unavailable current")

    def test_missing_summary_or_duplicate_edge(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        self.edges *= 2
        self.check("current unavailable current")
        self.edges.pop()
        del self.notes[run.LOG]["superseded"]
        self.check("current unavailable current")

    def test_incomplete_or_unrelated_links(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        edge, = self.edges
        for changes in (dict(cut=True), dict(kind="evidence"), dict(to=dict(edge["to"], checksum="stale"))):
            self.edges = [dict(edge, **changes)]
            self.check("current unavailable current")
        self.incoming = Mock(return_value=dict(edges=[], more=False, vaults=[]))
        self.check("unavailable unavailable unavailable")

    def test_does_not_follow_another_vault(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        new["loc"]["vault"] = run.PRIVATE
        self.assertNotIn(run.PRIVATE, json.dumps(self.check("current unavailable current")))
        self.read.assert_called_once_with(run.LOG)

    def test_bound_applies_even_inside_one_note(self):
        old = self.rows[1]
        rows = self.note(run.NEW, list("abcde"))
        for day, new in enumerate(rows[:4], 2):
            self.replace(old, new, "2026-12-%02d" % day)
            old = new
        middle = self.check("current replaced current")[1]
        self.assertEqual(middle["current"], batch.citation(rows[3]))
        self.replace(old, rows[4], "2026-12-06")
        self.check("current unavailable current")

    def test_cycle_stops_without_a_winner(self):
        new, = self.note(run.NEW, ["next"])
        self.replace(self.rows[1], new)
        self.replace(new, self.rows[1])
        self.rows[1]["valid"]["to"] = "2026-12-02"
        self.check("current unavailable current")
        self.assertEqual(self.read.call_count, 2)


if __name__ == "__main__":
    unittest.main()
