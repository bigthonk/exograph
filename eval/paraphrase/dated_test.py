"""Run with EXOGRAPH set to include the real two-snapshot comparison."""

import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import dated
import run

OLD = ("org", "sources/operations.md", 2)
NEW = ("org", "sources/rota-change.md", 2)
DRAFT = ("org", "sources/rota-change.md", 3)
OTHER = ("org", "sources/planning.md", 10)
BEFORE = {OLD: "current"}
AFTER = {OLD: "withdrawn", NEW: "current", DRAFT: "ambiguous"}


class Dated(unittest.TestCase):
    def test_rewrite_cannot_leak_into_the_original_snapshot(self):
        with patch.dict(run.FIXTURES, {("org", dated.CHANGE): ("unused", [])}):
            with self.assertRaisesRegex(ValueError, "already in the original"):
                dated.experiment(None)

    def test_both_dates_need_readable_intact_pins(self):
        with (run.HERE / "dated.tsv").open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        fixtures = dict(run.FIXTURES)
        lines = (run.HERE / "rota-change.md").read_text(encoding="utf-8").splitlines()
        fixtures["org", dated.CHANGE] = ("unused", lines)
        self.assertEqual(dated.relevance(rows, fixtures, OLD),
                         {"2026-12-13": BEFORE, "2026-12-14": AFTER})
        bad = [rows[:-1], rows + [rows[0]]]
        for change in ({"vault": run.PRIVATE}, {"line": "1"}, {"status": "current"},
                       {"date": "2026-12-15"}, {"status": "unknown"}):
            bad.append(rows[:-1] + [dict(rows[-1], **change)])
        for broken in bad:
            with self.assertRaises(ValueError):
                dated.relevance(broken, fixtures, OLD)

    def test_invalid_expansion_is_not_a_negative_result(self):
        server = Mock()
        glossary = {("weekly", "rotation"): (dated.QUERY, [dated.ALIAS])}
        empty = {"vaults": ["agent/scout", "org", "person/lee"], "hits": [], "more": False}
        for changes in ({"vaults": ["org"]}, {"more": True, "cursor": "next"},
                        {"unindexed": {"notes": True}}, {"cut": True}):
            server.call.side_effect = [(True, empty, 0), (True, dict(empty, **changes), 0)]
            with self.assertRaises(RuntimeError):
                dated.rankings(server, glossary, run.FIXTURES)

    def test_a_full_page_is_enough_even_when_more_hits_exist(self):
        server = Mock()
        glossary = {("weekly", "rotation"): (dated.QUERY, [dated.ALIAS])}
        empty = {"vaults": ["agent/scout", "org", "person/lee"], "hits": [], "more": False}
        hits = []
        for line in range(2, 7):
            loc = {"vault": "org", "note": OLD[1], "lines": [line, line],
                   "checksum": run.FIXTURES["org", OLD[1]][0]}
            hits.append({"scope": "notes", "score": 1, "loc": loc, "matched": 1})
        page = dict(empty, hits=hits, more=True, cursor="next", words=2, match="partial")
        server.call.side_effect = [(True, page, 0), (True, empty, 0), (True, empty, 0)]
        got = dated.rankings(server, glossary, run.FIXTURES)
        self.assertEqual(got["words"], [])
        self.assertEqual(got["words+partial"], [("org", OLD[1], n) for n in range(2, 7)])
        self.assertEqual(got["aliases"], got["words+partial"])

    def test_title_hit_occupies_a_rank_and_private_hits_are_rejected(self):
        note = OLD[1]
        loc = {"vault": "org", "note": note, "checksum": run.FIXTURES["org", note][0]}
        hit = {"scope": "notes", "loc": loc}
        title = dated.location(hit, run.FIXTURES)
        self.assertEqual(dated.score(BEFORE, [title, OLD])["first_applicable"], 2)
        loc["checksum"] = run.FIXTURES[run.PRIVATE, note][0]
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            dated.location(hit, run.FIXTURES)
        loc["vault"] = run.PRIVATE
        with self.assertRaisesRegex(RuntimeError, "private"):
            dated.location(hit, run.FIXTURES)

    def test_stale_ranking_would_get_full_credit_from_the_original_pin(self):
        hits = [OLD, NEW]
        self.assertEqual(run.score(OLD, hits), ("correct", 1))
        self.assertEqual(dated.score(BEFORE, [OLD])["first_applicable"], 1)
        self.assertEqual(dated.score(AFTER, hits), {
            "first_applicable": 2, "top": "withdrawn", "unsafe_top": True,
            "missing_authority": False, "withdrawn_ahead": True, "support": "current",
        })
        fixed = dated.score(AFTER, [NEW, OLD])
        self.assertEqual(fixed["first_applicable"], 1)
        self.assertFalse(fixed["unsafe_top"])
        self.assertFalse(fixed["withdrawn_ahead"])

    def test_withdrawn_ahead_is_independent_of_the_first_hit(self):
        result = dated.score(AFTER, [OTHER, OLD, NEW])
        self.assertEqual(result["first_applicable"], 3)
        self.assertEqual(result["top"], "unrelated")
        self.assertFalse(result["unsafe_top"])
        self.assertTrue(result["withdrawn_ahead"])
        draft = dated.score(AFTER, [DRAFT, NEW])
        self.assertTrue(draft["unsafe_top"])
        self.assertFalse(draft["withdrawn_ahead"])
        self.assertFalse(draft["missing_authority"])

    def test_missing_authority_preserves_the_reason(self):
        for hits, support, unsafe in [
            ([], "none", False), ([OTHER], "none", False),
            ([OLD], "withdrawn-only", True), ([OLD, OTHER], "withdrawn-only", True),
            ([DRAFT], "ambiguous-only", True), ([OLD, DRAFT], "mixed", True),
        ]:
            with self.subTest(hits=hits):
                result = dated.score(AFTER, hits)
                self.assertIsNone(result["first_applicable"])
                self.assertTrue(result["missing_authority"])
                self.assertEqual(result["unsafe_top"], unsafe)
                self.assertEqual(result["support"], support)

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to a local binary")
    def test_rotation(self):
        output = subprocess.check_output([sys.executable, Path(dated.__file__),
                                          "--binary", os.environ["EXOGRAPH"]])
        before, after = json.loads(output)
        self.assertEqual(before["date"], "2026-12-13")
        self.assertEqual(after["date"], "2026-12-14")
        self.assertEqual(before["policies"]["aliases"]["first_applicable"], 1)
        self.assertEqual(before["policies"]["aliases"]["hits"],
                         [list(OLD), list(OTHER), ["org", "sources/operations.md", 9]])
        self.assertEqual(before["policies"]["words+partial"]["support"], "none")
        for day in (before, after):
            for name in ("literal", "words"):
                self.assertEqual(day["policies"][name]["hits"], [])
                self.assertTrue(day["policies"][name]["missing_authority"])
        partial = after["policies"]["words+partial"]
        self.assertEqual(partial["first_applicable"], 2)
        self.assertEqual(partial["hits"][0], ["org", "sources/operations.md", 9])
        self.assertEqual(partial["top"], "unrelated")
        self.assertFalse(partial["unsafe_top"])
        aliases = after["policies"]["aliases"]
        self.assertEqual(aliases["top"], "withdrawn")
        self.assertTrue(aliases["unsafe_top"])
        self.assertTrue(aliases["withdrawn_ahead"])
        self.assertFalse(aliases["missing_authority"])
        self.assertEqual(aliases["first_applicable"], 3)
        self.assertEqual(aliases["hits"], [list(OLD), ["org", "sources/operations.md", 9],
                                           list(NEW), list(DRAFT), list(OTHER)])


if __name__ == "__main__":
    unittest.main()
