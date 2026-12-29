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
                if kind == "rename" and project == "slate":
                    self.assertEqual(candidate["reason"]["kind"], "replacement")
                    self.assertEqual(candidate["reason"]["source"], candidate["replaces"][0])
                    self.assertEqual([x["lines"][0] for x in candidate["replaces"]], [12, 13])
                    self.assertNotIn("Lark", candidate["text"])
                elif kind == "rename":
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
        locs, *_ = compare.measure(self.server, "Lark blue badges", "slate", "words")
        self.assertIn([14, 14], [loc["lines"] for loc in locs[:5]])

    def test_exact_before_chain_and_no_cross_project_join(self):
        direct, linked = self.ask("Lark badges")["candidates"]
        self.assertEqual(direct["loc"]["note"], "ivory/rules.md")
        self.assertEqual(linked["loc"]["note"], "slate/rules.md")
        self.assertFalse(self.ask("Lark sunset")["candidates"])
        self.assertFalse(self.ask("Lark ferry")["candidates"])

    def test_same_note_context_can_be_unrelated(self):
        answer = self.ask("Swift badges", "slate")
        self.assertTrue(answer["ambiguous"])
        match, context = answer["candidates"]
        self.assertEqual(match["loc"]["lines"], [14, 14])
        self.assertEqual(context["loc"]["lines"], [15, 15])
        self.assertEqual(context["reason"], {"kind": "same note", "source": match["loc"],
                                             "terms": ["badges"]})
        self.assertNotIn("replaces", context)
        search = recall.Search(self.server, "slate")
        matches = recall.find(search, "Swift badges", include_context=False)
        self.assertEqual(matches, dict(answer, candidates=[match], ambiguous=False))

    def test_future_replacement_and_paged_chain(self):
        old, = self.ask("Oriole", "slate")["candidates"]
        self.assertEqual(old["loc"]["lines"], [16, 16])
        self.assertNotIn("replaces", old)
        self.assertFalse(self.ask("Sable", "slate")["candidates"])
        expected = self.ask("Lark blue badges", "slate")
        search = recall.Search(self.server, "slate")
        self.assertEqual(recall.find(search, "Lark blue badges", include_context=False), expected)
        with patch.object(recall, "PAGE", 1):
            search = recall.Search(self.server, "slate")
            self.assertEqual(recall.find(search, "Lark blue badges"), expected)
            self.assertGreater(search.calls, 3)
        with patch.object(recall, "MAX_CHAIN", 1), self.assertRaises(recall.Incomplete):
            self.ask("Lark blue badges", "slate")
        with patch.object(recall, "MAX_BYTES", 100), self.assertRaises(recall.Incomplete):
            self.ask("Lark blue badges", "slate")

    def test_access_loss_after_a_matching_page(self):
        real = self.server.request

        def changed(*args):
            frame = real(*args)
            body = frame["result"]["structuredContent"]
            if "cursor" in args[1]["arguments"]:
                body.update(vaults=[], hits=[], more=False)
                body.pop("cursor", None)
                frame["result"]["content"][0]["text"] = json.dumps(body)
            return frame

        with patch.object(recall, "PAGE", 2), patch.object(self.server, "request", changed):
            with self.assertRaises(recall.Incomplete):
                self.ask("Lark blue badges", "slate")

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
        for valid in ({"from": "2099"}, {"from": "2020", "to": "2021"}):
            search.hits.return_value = [dict(alias, line={"valid": valid}), line]
            self.assertFalse(recall.find(search, "pane")["candidates"])
        search.hits.return_value = [dict(alias, loc=dict(loc, lines=[i, i])) for i in range(1, 34)]
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "pane")
        search.hits.return_value = [dict(line, text=["x" * 4097])]
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "window")

    def test_alias_stays_active_until_its_replacement_starts(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        new = dict(loc, lines=[2, 2])
        alias = {"loc": loc, "text": ['Alias: "image receipt" = "photo proof"'],
                 "line": {"valid": {"from": "2020", "to": "2099"}}, "superseded_by": [new]}
        future = {"loc": new, "text": ['Alias: "image receipt" = "scan slip"'],
                  "line": {"valid": {"from": "2099"}}}
        rule = {"loc": dict(loc, lines=[3, 3]), "text": ["photo proof for refunds"]}
        search = Mock()
        for hits in ([alias, future, rule], [rule, future, alias]):
            search.hits.return_value = hits
            candidate, = recall.find(search, "image receipt refunds")["candidates"]
            self.assertEqual(candidate["loc"], rule["loc"])
            self.assertEqual(candidate["reason"]["source"], loc)
        future["line"]["valid"]["from"] = "2021"
        self.assertFalse(recall.find(search, "image receipt refunds")["candidates"])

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

    def test_rename_gate_compares_both_baselines_by_class_and_pin(self):
        hit = (True, True, False, False)
        miss = (False, False, False, False)
        wrong = (False, True, True, False)
        groups = {(kind, method): [hit, miss]
                  for kind in ("exact", "acronym", "rename", "distractor")
                  for method in ("words", "#874", "finder")}
        groups["rename", "#874"] = [miss, miss]
        self.assertTrue(compare.rename_passes(groups))
        for key, rows in [
            (("rename", "finder"), [miss, miss]),
            (("rename", "words"), [hit, hit]),
            (("rename", "#874"), [hit, miss]),
            (("acronym", "#874"), [miss, hit]),
            (("exact", "finder"), [miss, hit]),
            (("distractor", "finder"), [wrong, miss]),
            (("distractor", "finder"), [hit, (False, False, False, True)]),
        ]:
            with self.subTest(key=key):
                self.assertFalse(compare.rename_passes({**groups, key: rows}))

    def test_context_needs_a_direct_match_in_that_note_and_cannot_lead(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        fragment = {"loc": loc, "text": ["Glass tolls"]}
        other = dict(fragment, loc=dict(loc, note="b.md"))
        exact = {"loc": dict(loc, lines=[2, 2]), "text": ["Kiln tolls"]}
        search = Mock()
        search.hits.return_value = [fragment, other]
        self.assertFalse(recall.find(search, "Kiln tolls")["candidates"])
        search.hits.return_value.append(exact)
        first, context = recall.find(search, "Kiln tolls")["candidates"]
        self.assertEqual(first["loc"], exact["loc"])
        self.assertEqual(context["loc"], loc)
        self.assertEqual(context["reason"], {"kind": "same note", "source": exact["loc"],
                                             "terms": ["tolls"]})
        self.assertNotIn("replaces", context)
        self.assertEqual(recall.find(search, "Kiln tolls", include_context=False)["candidates"],
                         [first])

        fragment["line"] = {"valid": {"from": "2020", "to": "2021"}}
        self.assertEqual(recall.find(search, "Kiln tolls")["candidates"], [first])

    def test_only_started_replacements_can_fork_or_leave_the_project(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        old = {"loc": loc, "text": ["Oriole sells passes"]}
        future = {"loc": dict(loc, lines=[2, 2]), "text": ["Sable sells tickets"],
                  "line": {"valid": {"from": "2099"}}}
        elsewhere = dict(future, loc=dict(loc, note="other/a.md"))
        current = dict(future, line={"written": "2020"})
        search = Mock()

        def ask(*targets):
            source = dict(old, superseded_by=[target["loc"] for target in targets])
            search.hits.return_value = [source, *targets]
            return recall.find(search, "Oriole sells")

        for targets, expected in [([elsewhere], old), ([future, elsewhere], old),
                                  ([current, elsewhere], current), ([elsewhere, current], current)]:
            answer = ask(*targets)
            self.assertNotIn("incomplete", answer)
            candidate, = answer["candidates"]
            self.assertEqual(candidate["loc"], expected["loc"])
        with self.assertRaises(recall.Incomplete):
            ask(current, dict(current, loc=dict(loc, lines=[3, 3])))
        with patch.object(recall, "MAX_SUCCESSORS", 1), self.assertRaises(recall.Incomplete):
            ask(future, elsewhere)

    def test_chain_cannot_cycle_leave_the_project_or_end_after_expiry(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        new = dict(loc, lines=[2, 2])
        old = {"loc": loc, "text": ["foundry"], "line": {"written": "2020"}}
        latest = {"loc": new, "text": ["ceramics"], "line": {"valid": {"from": "2021"}}}
        search = Mock()
        for successor in [dict(latest, superseded_by=[loc]),
                          dict(latest, loc=dict(new, note="other/a.md")),
                          dict(latest, line={})]:
            search.hits.return_value = [dict(old, superseded_by=[successor["loc"]]), successor]
            with self.assertRaises(recall.Incomplete):
                recall.find(search, "foundry ceramics")
        latest["line"]["valid"]["to"] = "2022"
        search.hits.return_value = [dict(old, superseded_by=[new]), latest]
        for query in ("foundry", "ceramics", "foundry ceramics"):
            self.assertFalse(recall.find(search, query)["candidates"])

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
            search.hits.return_value = [{"loc": loc, "text": ["first"], "superseded_by": targets,
                                         "line": {"written": "2020"}}]
            with self.assertRaises(recall.Incomplete):
                recall.find(search, "first")

    def test_a_broken_path_cannot_discard_an_independent_exact_hit(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        exact = {"loc": loc, "text": ["Photo proof is mandatory"]}
        fork = {"loc": dict(loc, note="other/b.md"), "text": ["Kiln access is free"],
                "superseded_by": [dict(loc, lines=[i, i]) for i in (2, 3)]}
        search = Mock()
        for hits in ([fork, exact], [exact, fork]):
            search.hits.return_value = hits
            answer = recall.find(search, "photo proof is mandatory")
            self.assertTrue(answer["incomplete"])
            self.assertIsNone(answer["current_answer"])
            candidate, = answer["candidates"]
            self.assertEqual(candidate["loc"], loc)
            with patch.object(compare, "Search", return_value=search):
                with self.assertRaises(recall.Incomplete):
                    compare.measure(Mock(), "photo proof is mandatory", None, "finder")


if __name__ == "__main__":
    unittest.main()
