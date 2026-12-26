"""Integration and boundary tests. Set EXOGRAPH to the portable binary."""

import json
import os
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch

import compare
import recall

BINARY = os.environ.get("EXOGRAPH", "exograph")


class Portable(unittest.TestCase):
    def setUp(self):
        self.root, self.reader, self.cases = self.enterContext(compare.corpus(BINARY))
        self.server = self.enterContext(recall.session(BINARY, self.root, self.reader))

    def ask(self, query, project=None):
        return recall.find(recall.Search(self.server, project), query)

    def test_development(self):
        for kind, query, project, pin in self.cases:
            with self.subTest(query=query, project=project):
                answer = self.ask(query, project)
                self.assertIsNone(answer["current_answer"])
                self.assertFalse(answer["ambiguous"])
                if kind == "unavailable":
                    self.assertEqual(answer["candidates"], [])
                    continue
                candidate, = answer["candidates"]
                loc = candidate["loc"]
                self.assertEqual((loc["vault"], loc["note"], loc["lines"][0]), pin)
                self.assertRegex(loc["line_id"], "^[0-9a-f]{12}$")
                self.assertRegex(loc["checksum"], "^sha256:[0-9a-f]{64}$")
                if kind == "rename":
                    self.assertEqual([x["lines"][0] for x in candidate["replaces"]], [14, 15])
                    self.assertIn("only one", candidate["text"])
                elif kind == "synonym":
                    self.assertEqual(candidate["reason"]["source"]["note"], "cobalt/language.md")
                elif kind == "acronym":
                    self.assertEqual(candidate["reason"]["kind"], "initials")

    def test_baselines(self):
        for method in ("literal", "words"):
            for query in ("image receipt refunds", "BTA approval"):
                self.assertFalse(compare.measure(self.server, query, "cobalt", method)[0])
            locs, *_ = compare.measure(self.server, "Dune permits", "cobalt", method)
            self.assertEqual(locs[0]["lines"], [14, 14])

    def test_ambiguous_initials_and_project_local_alias(self):
        answer = self.ask("BTA approval")
        self.assertTrue(answer["ambiguous"])
        self.assertIsNone(answer["current_answer"])
        self.assertEqual({c["reason"]["to"] for c in answer["candidates"]},
                         {"baggage travel allowance", "biological transfer authorization"})
        candidate, = self.ask("image receipt refunds")["candidates"]
        self.assertEqual(candidate["loc"]["note"], "cobalt/rules.md")
        self.assertEqual(self.ask("stated")["candidates"], [])

    def test_source_without_line_id(self):
        candidate, = self.ask("north wharf crane deposit")["candidates"]
        self.assertEqual(candidate["reason"]["to"], "NWC")
        self.assertNotIn("line_id", candidate["loc"])
        self.assertEqual(candidate["loc"]["lines"], [2, 2])
        self.assertFalse(self.ask("north wharf crane waiver")["candidates"])

    def test_direct_match_wins_over_matching_ancestor(self):
        candidate, = self.ask("Pumice permits", "cobalt")["candidates"]
        self.assertEqual(candidate["reason"]["source"], candidate["loc"])
        self.assertNotIn("replaces", candidate)
        self.assertFalse(self.ask("Cobalt rules")["candidates"])

    def test_no_private_suggestions_or_cached_aliases(self):
        self.server.close()
        queries = ["BTA holiday approval", "ink voucher refunds", "photo proof"]
        with recall.session(BINARY, self.root, ["--as", "person:zoe"]) as owner:
            for query in queries[:2]:
                hit, = recall.find(recall.Search(owner), query)["candidates"]
                self.assertEqual(hit["loc"]["vault"], "person/zoe")

        def visible():
            with recall.session(BINARY, self.root, self.reader) as server:
                return [recall.find(recall.Search(server), q) for q in queries]

        before = visible()
        self.assertTrue(all(not a["candidates"] for a in before[:2]))
        shutil.rmtree(self.root / "vaults/person/zoe")
        subprocess.check_call([BINARY, "sync", "--root", self.root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)
        self.assertEqual(visible(), before)

    def test_paging_and_work_limit(self):
        expected = self.ask("image receipt refunds", "cobalt")
        with patch.object(recall, "PAGE", 2):
            search = recall.Search(self.server, "cobalt")
            self.assertEqual(recall.find(search, "image receipt refunds"), expected)
            self.assertGreater(search.calls, 1)
            with patch.object(recall, "MAX_CALLS", 1):
                with self.assertRaises(recall.Incomplete):
                    self.ask("image receipt refunds", "cobalt")

    def test_rebuild(self):
        expected = self.ask("Dune permits", "cobalt")
        self.server.close()
        shutil.rmtree(self.root / "index")
        subprocess.check_call([BINARY, "sync", "--root", self.root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)
        with recall.session(BINARY, self.root, self.reader) as server:
            self.assertEqual(recall.find(recall.Search(server, "cobalt"), "Dune permits"),
                             expected)


class Limits(unittest.TestCase):
    def test_observation_metadata_is_not_evidence(self):
        for tag in ("#hunch", "#stated", "#inferred", ""):
            text = (f'- [fact] @effective:2026-10-16 Alias: "a" = "b" {tag} '
                    '[[Decisions#^a01234567890]] (by:ira 2026-10-16) '
                    'src:[[Meeting]] @m5 (2026-10-16)')
            self.assertEqual(recall.claim({"text": [text], "line": {}}), 'Alias: "a" = "b"')
            self.assertEqual(recall.claim({"text": [text]}), text)
        text = "- [decision] Replaced [[Cobalt rules#^c0a6d3d154a3]] with Pumice"
        self.assertEqual(recall.claim({"text": [text], "line": {}}), "Replaced with Pumice")

    def test_project_names_are_case_sensitive_on_every_host(self):
        first = recall.project({"vault": "org", "note": "Cobalt/rules.md"})
        second = recall.project({"vault": "org", "note": "cobalt/rules.md"})
        self.assertNotEqual(first, second)

    def test_query_and_path_bounds(self):
        for query in ("", "é" * 129, "term " * 17):
            with self.assertRaises(ValueError):
                recall.find(Mock(), query)
        for project in ("..", "a/", "*", "/a", "a/../b"):
            with self.assertRaises(ValueError):
                recall.Search(Mock(), project)

    def test_alias_direction_history_and_budget(self):
        search = Mock()
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        alias = {"loc": loc, "text": ['Alias: "window" = "pane"']}
        line = {"loc": dict(loc, lines=[2, 2]), "text": ["window"]}
        search.hits.return_value = [alias, line]
        self.assertEqual(recall.find(search, "pane")["candidates"][0]["loc"], line["loc"])
        search.hits.return_value = [dict(alias, superseded_by=[line["loc"]]), line]
        self.assertFalse(recall.find(search, "pane")["candidates"])
        search.hits.return_value = [dict(alias, loc=dict(loc, lines=[i, i])) for i in range(1, 34)]
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "pane")
        search.hits.return_value = [dict(line, text=["x" * 4097])]
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "window")

    def test_gate_requires_vocabulary_gain_and_no_regressions(self):
        hit = (True, True, False, False)
        miss = (False, False, False, False)
        groups = {(kind, method): [hit if kind == "exact" else miss]
                  for kind in ("exact", "rename", "distractor", "unavailable")
                  for method in ("words", "finder")}
        groups["distractor", "finder"] = [hit]
        self.assertFalse(compare.passes(groups))
        groups["rename", "finder"] = [hit]
        self.assertTrue(compare.passes(groups))
        for kind, row in [("exact", miss), ("unavailable", (False, False, False, True)),
                          ("distractor", (False, True, True, False))]:
            self.assertFalse(compare.passes({**groups, (kind, "finder"): [row]}))

    def test_top_five_with_direct_evidence_first(self):
        search = Mock()
        search.hits.return_value = [
            {"loc": {"vault": "org", "note": "a.md", "lines": [i, i], "checksum": "a"},
             "text": ["BTA" if i == 6 else "Biological transfer authorization"]}
            for i in range(1, 7)]
        answer = recall.find(search, "BTA")
        self.assertTrue(answer["ambiguous"])
        self.assertEqual([c["loc"]["lines"][0] for c in answer["candidates"]], [6, 1, 2, 3, 4])

    def test_incomplete_or_changed_access(self):
        def frame(**fields):
            body = {"vaults": ["org"], "hits": [], "more": False, **fields}
            return {"result": {"structuredContent": body,
                               "content": [{"type": "text", "text": json.dumps(body)}]}}

        for last in [frame(vaults=[]), frame(cut=True), frame(unindexed={"notes": True}),
                     frame(match="partial", words=2),
                     frame(partial=[{}]),  # Portable notes scan stopped without a location.
                     frame(partial=[{"vault": "org", "note": "a.md"}])]:
            server = Mock()
            server.request.side_effect = [frame(more=True, cursor="next"), last]
            with self.assertRaises(recall.Incomplete):
                recall.find(recall.Search(server), "missing")

        def page(n, **fields):
            loc = {"vault": "org", "note": "a.md", "lines": [n, n],
                   "checksum": "sha256:" + str(n) * 64}
            return frame(hits=[{"scope": "notes", "loc": loc, "score": 1, "text": ["x"]}], **fields)

        server.request.side_effect = [page(1, more=True, cursor="next"), page(2)]
        search = recall.Search(server)
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "x")
        self.assertEqual(search.calls, 2)

    def test_unresolved_branch_or_cycle_is_not_a_decision(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        for targets in [[dict(loc, checksum="b")], [loc, loc], [loc]]:
            search = Mock()
            search.hits.return_value = [{"loc": loc, "text": ["first"], "superseded_by": targets}]
            with self.assertRaises(recall.Incomplete):
                recall.find(search, "first")


if __name__ == "__main__":
    unittest.main()
