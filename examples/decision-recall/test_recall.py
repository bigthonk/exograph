"""Integration and boundary tests. Set EXOGRAPH to the portable binary."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import compare
import recall

BINARY = os.environ.get("EXOGRAPH", "exograph")
FRONT = "---\ntitle: {title}\ntype: project\n{extra}derived: true\nauthor: noa\ncreated: 2026-11-02\n---\n"
STAMP = "#stated (by:noa 2026-11-03) (unsourced - owner fiat, session 2026-11-03) (2026-11-03)"
CHK = "sha256:" + "a" * 64


def line_id(line):
    return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]


def note(title, *lines, extra="", relations=(), front=None):
    text = (FRONT.format(title=title, extra=extra) if front is None else front)
    text += f"# {title}\n\n## Observations\n\n" + "".join(f"{line}\n" for line in lines)
    if relations:
        text += "\n## Relations\n\n" + "".join(f"- {r}\n" for r in relations)
    return text


def spot(candidate):
    return f"{candidate['loc']['note']}:{candidate['loc']['lines'][0]}"


def served(*bodies, project=None):
    """A search over a server that gives these answers, in this order, and no more."""
    server = Mock()
    server.request.side_effect = [
        {"result": {"structuredContent": body,
                    "content": [{"type": "text", "text": json.dumps(body)}]}}
        for body in bodies]
    return recall.Search(server, project)


def observation(path, number, mark, text, category="decision", pointers=(), **line):
    loc = {"vault": "org", "note": path, "lines": [number, number], "line_id": mark,
           "checksum": CHK}
    author = {"id": "12345678", "kind": "human", "actor": "person:noa", "chain": ["person:noa"],
              "owners": {}, "identity_trust": "local", "origin": "implicit"}
    return {"scope": "notes", "score": 0.5, "loc": loc, "by": {"actor": "person:noa", "kind": "human"},
            "text": [f"- [{category}] {text} #stated"],
            "line": {"loc": loc, "category": category, "provenance": "stated", "author": author,
                     "written": "2026-11-03", "sources": [], "unsourced": "s",
                     "pointers": list(pointers), "anchors": [], **line}}


def replaced(hit, *by):
    """The hit as the server gives a replaced line: both lists name what replaces it."""
    return dict(hit, superseded_by=list(by), line=dict(hit["line"], superseded_by=list(by)))


def scan(*hits):
    return {"vaults": ["org"], "more": False, "hits": list(hits)}


def edges(*found):
    return {"vaults": ["org"], "more": False, "edges": list(found)}


def page(path, text, lines=None, **fields):
    loc = {"vault": "org", "note": path, "checksum": CHK}
    if lines:
        loc["lines"] = lines
    return {"vaults": ["org"], "truncated": False, "loc": loc, "text": text, **fields}


def plain_page(path, last=3):
    """The read of a note with frontmatter that says nothing of its standing."""
    return page(path, "---\ntitle: T\n---\n" + "x\n" * (last - 3), [1, last])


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



class First(unittest.TestCase):
    """`decide` on the second public set and on copies of it with more notes."""

    # question, directory: first place, reason, doubts, places ruled out with why
    EXPECTED = {
        ("pallets are wrapped twice", "quince"): ("quince/rules.md:12", "kept", [], []),
        ("forklift charging overnight", "quince"): ("quince/rules.md:13", "kept", [], []),
        ("Plover prints labels", "medlar"): (
            "medlar/rules.md:12", "kept", ["replacement_scheduled"], []),
        ("returns desk hours", "medlar"): ("medlar/rules.md:14", "kept", ["tied"], []),
        ("night shift lanterns", "damson"): (
            "damson/rules.md:12", "kept", ["tied", "disputed"], []),
        ("tote dwell limit", "quince"): ("quince/rules.md:14", "kept", [], []),
        ("cold room door alarm", "damson"): ("damson/rules.md:14", "kept", [], []),
        ("parcel weight cap", "medlar"): (None, "nothing_found", [], []),
        ("DRP sign-off", "quince"): ("quince/rules.md:15", "kept", [], []),
        ("DRP sign-off", "tansy"): ("tansy/rules.md:12", "kept", [], []),
        ("late arrival notice fee", "medlar"): ("medlar/rules.md:17", "kept", [], []),
        ("Bittern scanner batteries", "sorrel"): ("sorrel/rules.md:14", "kept", [], []),
        ("Bittern handheld", "sorrel"): ("sorrel/rules.md:14", "kept", [], []),
        ("Teal trolley", "sorrel"): ("sorrel/rules.md:16", "kept", ["replacement_scheduled"], []),
        ("Smew ledger closes", "tansy"): ("tansy/rules.md:13", "kept", [], []),
        ("freezer aisle gloves", "damson"): (
            "damson/rules.md:15", "moved_up", [], ["damson/handbook.md:13 status"]),
        ("loading dock speed limit", "damson"): (
            "damson/rules.md:16", "moved_up", [], ["damson/plan.md:13 status"]),
        ("Pochard audit runs", "tansy"): (
            "tansy/ledger.md:12", "moved_up", [], ["tansy/ledger-2025.md:12 replacement"]),
        ("Sorrel badge colour", None): ("sorrel/rules.md:20", "moved_up", [], []),
        ("Damson pallet height", None): ("damson/rules.md:17", "kept", [], []),
        ("visitor vests reception", "quince"): ("quince/rules.md:16", "kept", ["tied"], []),
        ("ramp inspection weekly", "quince"): ("quince/rules.md:18", "kept", ["tied"], []),
        ("dock gate closes", "sorrel"): ("sorrel/early.md:12", "kept", ["tied"], []),
        ("harbour customs seal", None): ("sources/memo.md:2", "kept", [], []),
        ("conveyor belt speed", "medlar"): (
            "medlar/ideas.md:12", "kept", ["tied", "tentative"], []),
        ("scanner cradle cleaning", "sorrel"): (
            "sorrel/rules.md:21", "kept", [], ["sorrel/z-2025.md:13 status"]),
        ("petty cash float", "tansy"): (
            "tansy/rules.md:17", "moved_up", [], ["tansy/charter.md:13 status"]),
        ("stacking limit crates", "quince"): ("quince/rules.md:21", "kept", [], []),
        ("bonus payout schedule", "quince"): (None, "nothing_found", [], []),
        ("Plover prints invoices", "medlar"): (None, "nothing_found", [], []),
        ("Dunlin prints labels", "medlar"): (None, "nothing_found", [], []),
        ("hamper dwell limit", "quince"): (None, "nothing_found", [], []),
        ("freezer aisle gloves optional", "damson"): (
            None, "nothing_found", [], ["damson/handbook.md:13 status"]),
        ("loading dock speed limit ten", "damson"): (
            None, "nothing_found", [], ["damson/plan.md:13 status"]),
        ("Pochard audit runs monthly", "tansy"): (
            None, "nothing_found", [], ["tansy/ledger-2025.md:12 replacement"]),
    }

    def setUp(self):
        self.root, self.reader, self.cases = self.enterContext(
            compare.corpus(BINARY, where=compare.SECOND))
        self.server = self.enterContext(recall.session(BINARY, self.root, self.reader))

    def ask(self, query, project=None, server=None):
        return recall.decide(recall.Search(server or self.server, project), query)

    def grown(self, notes, vault="org", base=None):
        """A copy of the set, or of an earlier copy, with more notes in one vault, and a
        session of the same reader."""
        self.server.close()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree((base or self.root) / "vaults", root / "vaults")
        shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
        for path, text in notes.items():
            target = root / "vaults" / vault / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)
        self.grown_root = root
        return self.enterContext(recall.session(BINARY, root, self.reader))

    def test_a_line_the_reader_may_not_see_changes_nothing(self):
        decision = f"- [decision] Hoist chain is oiled monthly {STAMP}"
        without = self.ask("hoist chain oiled", server=self.grown(
            {"damson/hoist.md": note("Hoist", decision)}))
        # Teo writes against it in a private vault: a contradiction of the line, a note
        # that claims to replace its note, and a line of the same words.
        stamp = STAMP.replace("by:noa", "by:teo")
        private = note(
            "Hoist doubts",
            f"- [contradiction] Nobody agreed to that [[Hoist#^{line_id(decision)}]] {stamp}",
            f"- [decision] Hoist chain is oiled weekly {stamp}",
            relations=["supersedes [[Hoist]]"],
            front=FRONT.format(title="Hoist doubts", extra="").replace("author: noa", "author: teo"))
        server = self.grown({"damson/own.md": private}, vault="person/teo", base=self.grown_root)
        search = recall.Search(server, None)
        answer = recall.decide(search, "hoist chain oiled")
        self.assertEqual(answer, without)
        self.assertEqual((spot(answer["first"]), answer["first_choice"]["doubts"], answer["ruled_out"]),
                         ("damson/hoist.md:12", [], []))
        self.assertNotIn("person/teo", search.vaults)
        # Teo reads both lines. A relation does not cross from one vault into another, so
        # for Teo too the private note disputes nothing and replaces nothing in `org`.
        with recall.session(BINARY, self.grown_root, ["--as", "person:teo"]) as own:
            answer = recall.decide(recall.Search(own, None), "hoist chain oiled")
        self.assertEqual([(c["loc"]["vault"], spot(c)) for c in answer["candidates"]],
                         [("org", "damson/hoist.md:12"), ("person/teo", "damson/own.md:13")])
        self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], ["tied"])
        self.assertEqual(answer["ruled_out"], [])

    def test_every_case_of_the_second_set(self):
        self.assertEqual({(query, project) for _, query, project, _ in self.cases},
                         set(self.EXPECTED))
        for _, query, project, _ in self.cases:
            with self.subTest(query=query, project=project):
                first, reason, doubts, out = self.EXPECTED[query, project]
                answer = self.ask(query, project)
                choice = answer["first_choice"]
                self.assertIsNone(answer["current_answer"])
                self.assertNotIn("incomplete", answer)
                self.assertEqual(answer["outcome"], "found" if first else "nothing_found")
                self.assertEqual(answer["first"] and spot(answer["first"]), first)
                self.assertEqual(choice["reason"], reason)
                self.assertEqual([f"{spot(c)} {c['ruled_out']['by']}" for c in answer["ruled_out"]],
                                 out)
                if not first:
                    self.assertEqual((answer["candidates"], answer["competing"]), ([], []))
                    continue
                self.assertEqual([d["kind"] for d in choice["doubts"]], doubts)
                self.assertEqual(choice["doubtful"], bool(doubts))
                self.assertEqual(answer["candidates"], [answer["first"], *answer["competing"]])
                self.assertEqual(answer["ambiguous"], len(answer["candidates"]) > 1)
                for doubt in choice["doubts"]:
                    self.assertIn(doubt["why"], choice["explanation"])

    def test_the_first_of_the_scan_stays_first_unless_it_is_ruled_out(self):
        moved = 0
        for _, query, project, _ in self.cases:
            with self.subTest(query=query, project=project):
                plain = recall.find(recall.Search(self.server, project), query)["candidates"]
                answer = self.ask(query, project)
                out = {spot(c): c["ruled_out"] for c in answer["ruled_out"]}
                if not plain:
                    self.assertEqual((answer["outcome"], answer["ruled_out"]),
                                     ("nothing_found", []))
                    continue
                if not answer["first"]:
                    # Every line of the scan is listed with the reason that rules it out.
                    self.assertEqual(sorted(out), sorted(map(spot, plain)))
                    continue
                choice = answer["first_choice"]
                passed = choice["passed_over"]
                self.assertEqual(choice["reason"], "moved_up" if passed else "kept")
                # The lines that `find` lists ahead of the first answer, and no others.
                ahead = plain[:[c["loc"] for c in plain].index(answer["first"]["loc"])]
                self.assertEqual([x["loc"] for x in passed], [c["loc"] for c in ahead])
                moved += bool(passed)
                for line in passed:
                    if line["by"] == "project":
                        self.assertIn(line["loc"], [c["loc"] for c in answer["competing"]])
                        self.assertEqual(choice["named_project"], "sorrel")
                    else:
                        self.assertEqual(out[spot(line)]["by"], line["by"])
                # Nothing that is ruled out is still a candidate, and no line is listed twice.
                listed = [spot(c) for c in answer["candidates"]]
                self.assertFalse(set(listed) & set(out))
                self.assertEqual(len(listed), len(set(listed)))
                self.assertLessEqual(set(listed) | set(out), set(map(spot, plain)))
        self.assertEqual(moved, 5)

    def test_the_measured_result_of_the_second_set(self):
        groups = compare.compare(BINARY, where=compare.SECOND)
        counts = {key: [sum(row[k] for row in rows) for k in (0, 1, 2, 3, 4, 8, 9, 10)]
                  for key, rows in groups.items() if key[1] in ("finder", "decide")}
        #                                  right top5 wrong FP abstain unread doubted right, wrong
        self.assertEqual(counts, {
            ("exact", "finder"): [5, 5, 0, 0, 0, 0, 0, 0],
            ("exact", "decide"): [5, 5, 0, 0, 0, 0, 3, 0],
            ("synonym", "finder"): [2, 2, 0, 0, 1, 0, 0, 0],
            ("synonym", "decide"): [2, 2, 0, 0, 1, 0, 0, 0],
            ("acronym", "finder"): [3, 3, 0, 0, 0, 0, 0, 0],
            ("acronym", "decide"): [3, 3, 0, 0, 0, 0, 0, 0],
            ("rename", "finder"): [3, 4, 1, 0, 0, 0, 0, 0],
            ("rename", "decide"): [3, 4, 1, 0, 0, 0, 1, 0],
            ("distractor", "finder"): [4, 13, 9, 0, 0, 0, 0, 0],
            ("distractor", "decide"): [9, 13, 4, 0, 0, 0, 1, 3],
            ("unavailable", "finder"): [0, 0, 0, 3, 4, 0, 0, 0],
            ("unavailable", "decide"): [0, 0, 0, 0, 7, 0, 0, 0],
        })
        self.assertTrue(compare.nothing_lost(groups))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertTrue(compare.report(groups))
        self.assertIn("Fewer wrong gate (5 wrong first or false positive, finder 13) PASS",
                      printed.getvalue())
        self.assertIn("Exact and acronym gate (exact 5/5, acronym 3/3 right first) PASS",
                      printed.getvalue())

    def test_a_tie_is_doubt_and_names_the_projects(self):
        answer = self.ask("DRP sign-off")
        self.assertEqual(spot(answer["first"]), "quince/rules.md:15")
        self.assertEqual(answer["first_choice"]["reason"], "kept")
        tied, = answer["first_choice"]["doubts"]
        self.assertEqual((tied["kind"], [x["note"] for x in tied["with"]]),
                         ("tied", ["tansy/rules.md"]))
        self.assertIn("they lie in quince, tansy, and the question does not name one of these alone",
                      tied["why"])
        self.assertEqual([spot(c) for c in answer["competing"]], ["tansy/rules.md:12"])
        # A weaker kind of match is no tie: a phrase leads all words without doubt.
        answer = self.ask("harbour customs seal")
        self.assertEqual([c["reason"]["kind"] for c in answer["candidates"]],
                         ["phrase", "all words"])
        self.assertFalse(answer["first_choice"]["doubtful"])

    def test_a_dispute_is_doubt_and_its_evidence_is_no_candidate(self):
        both = self.ask("night shift lanterns", "damson")
        self.assertEqual([spot(c) for c in both["candidates"]],
                         ["damson/rules.md:12", "damson/rules.md:13"])
        self.assertEqual([d["kind"] for d in both["first_choice"]["doubts"]], ["tied", "disputed"])
        decision = f"- [decision] Hoist chain is oiled monthly {STAMP}"
        server = self.grown({"damson/hoist.md": note(
            "Hoist", decision,
            f"- [contradiction] Nobody agreed to that [[Hoist#^{line_id(decision)}]] {STAMP}")})
        # Line 13 holds no word of the question. It contradicts the only match, so it is
        # shown as evidence of the dispute and is no candidate that a top-five score counts.
        answer = self.ask("hoist chain oiled", "damson", server)
        self.assertEqual([spot(c) for c in answer["candidates"]], ["damson/hoist.md:12"])
        self.assertEqual((answer["competing"], answer["ruled_out"]), ([], []))
        self.assertEqual(answer["first_choice"]["reason"], "kept")
        doubt, = answer["first_choice"]["doubts"]
        self.assertEqual(doubt["kind"], "disputed")
        evidence, = doubt["dispute_evidence"]
        self.assertEqual((spot(evidence), evidence["text"]),
                         ("damson/hoist.md:13", "Nobody agreed to that"))
        self.assertEqual(doubt["disputed_by"], [evidence["loc"]])
        locs, _, _, _, first, state = compare.measure(server, "hoist chain oiled", "damson", "decide")
        self.assertEqual(([loc["lines"] for loc in locs], first["lines"]), ([[12, 12]], [12, 12]))
        self.assertEqual(state, {"incomplete": False, "doubtful": True})

    def test_a_named_project_moves_its_lines_ahead_and_rules_nothing_out(self):
        answer = self.ask("Sorrel badge colour")
        self.assertEqual(answer["first_choice"]["named_project"], "sorrel")
        self.assertEqual(answer["first_choice"]["passed_over"],
                         [{"loc": answer["competing"][0]["loc"], "by": "project"}])
        self.assertEqual(answer["ruled_out"], [])
        self.assertIn("(project)", answer["first_choice"]["explanation"])
        # Two directories that the question both names say nothing, and neither does a
        # name the question does not hold. The order of the scan stays, with its doubt.
        server = self.grown({
            "medlar/more.md": note(
                "More", f"- [decision] Sorrel and medlar badge colour is checked {STAMP}"),
            "sorrel/more.md": note(
                "More too", f"- [decision] Medlar and sorrel badge colour is compared {STAMP}")})
        for query in ("Sorrel medlar badge colour", "badge colour"):
            with self.subTest(query=query):
                answer = self.ask(query, server=server)
                self.assertNotIn("named_project", answer["first_choice"])
                self.assertEqual(answer["first_choice"]["reason"], "kept")
                self.assertEqual(spot(answer["first"]), "medlar/more.md:12")
                self.assertIn("sorrel/more.md", [c["loc"]["note"] for c in answer["competing"]])
                tied = answer["first_choice"]["doubts"][0]
                self.assertEqual(tied["kind"], "tied")
                # Whether the question names both or neither, it names no one of them alone.
                self.assertTrue(tied["why"].endswith(
                    "they lie in medlar, sorrel, and the question does not name one of these alone"))
        # A known limit: a word that is also the name of a directory is read as that
        # project, whatever the question meant by it.
        server = self.grown({
            "medlar/shelf.md": note("Shelf", f"- [decision] Tansy bundles go on the top shelf {STAMP}"),
            "tansy/talk.md": note("Talk", f"- [note] Top shelf room for tansy bundles came up {STAMP}"),
        })
        answer = self.ask("tansy bundles top shelf", server=server)
        self.assertEqual([spot(c) for c in answer["candidates"]],
                         ["tansy/talk.md:12", "medlar/shelf.md:12"])
        # A directory below the named one belongs to it. A source belongs to none.
        server = self.grown({
            "sorrel/gate/rules.md": note("Gate", f"- [decision] Sorrel badge colour at the gate is red {STAMP}"),
            "sources/badges.md": "# Badges\nSorrel badge colour was white once.\n",
        })
        answer = self.ask("Sorrel badge colour", server=server)
        self.assertEqual([spot(c) for c in answer["candidates"]],
                         ["sorrel/gate/rules.md:12", "sources/badges.md:2",
                          "sorrel/rules.md:20", "medlar/rules.md:18"])
        self.assertEqual([x["loc"]["note"] for x in answer["first_choice"]["passed_over"]], [])
        # Two lines of the named project that tie lie in it, and the doubt does not say
        # that the question names none of their directories.
        server = self.grown({
            "sorrel/gate/rules.md": note("Gate", f"- [decision] Sorrel hatch opens at nine {STAMP}"),
            "sorrel/hatch.md": note("Hatch", f"- [decision] Sorrel hatch opens at ten {STAMP}"),
            "medlar/hatch.md": note("Hatch too", f"- [decision] Sorrel hatch opens at eleven {STAMP}"),
        })
        answer = self.ask("Sorrel hatch opens", server=server)
        tied, = answer["first_choice"]["doubts"]
        self.assertEqual([x["note"] for x in tied["with"]], ["sorrel/hatch.md"])
        self.assertTrue(tied["why"].endswith("only vault, path and line order them"))
        # The one line of the named project is archived. Then nothing of that project
        # stands to be put first, and the first of the scan keeps its place, ahead of a
        # source that belongs to no project.
        server = self.grown({
            "medlar/vane.md": note("Vane", f"- [decision] Sorrel vane colour is green {STAMP}"),
            "sorrel/vane-old.md": note("Vane old", f"- [decision] Sorrel vane colour is blue {STAMP}",
                                       extra="status: archived\n"),
            "sources/vane.md": "# Vane\nVane colour at Sorrel was red.\n",
        })
        self.assertEqual(
            [spot(c) for c in recall.find(recall.Search(server), "Sorrel vane colour")["candidates"]],
            ["medlar/vane.md:12", "sorrel/vane-old.md:13", "sources/vane.md:2"])
        answer = self.ask("Sorrel vane colour", server=server)
        self.assertEqual([spot(c) for c in answer["candidates"]],
                         ["medlar/vane.md:12", "sources/vane.md:2"])
        self.assertEqual((answer["first_choice"]["reason"], answer["first_choice"]["passed_over"]),
                         ("kept", []))
        self.assertNotIn("named_project", answer["first_choice"])
        self.assertEqual([spot(c) for c in answer["ruled_out"]], ["sorrel/vane-old.md:13"])
        # Context of the named project fills a spare place behind every match, as in `find`,
        # and context of a note that is ruled out is not listed with it.
        server = self.grown({
            "sorrel/desk.md": note("Desk", f"- [decision] Sorrel badge colour at the desk is red {STAMP}",
                                   f"- [decision] Badge colour charts hang by the door {STAMP}"),
            "sorrel/past.md": note("Past", f"- [decision] Sorrel badge colour was once grey {STAMP}",
                                   f"- [decision] Badge colour was debated twice {STAMP}",
                                   extra="status: archived\n"),
        })
        answer = self.ask("Sorrel badge colour", server=server)
        self.assertEqual([(spot(c), c["reason"]["kind"]) for c in answer["candidates"]],
                         [("sorrel/desk.md:12", "phrase"), ("sorrel/rules.md:20", "all words"),
                          ("medlar/rules.md:18", "all words"), ("sorrel/desk.md:13", "same note")])
        self.assertEqual([spot(c) for c in answer["ruled_out"]], ["sorrel/past.md:13"])

    def test_the_fifth_match_can_rule_out_the_alias_that_cancelled_project_priority(self):
        alias = f'- [fact] Alias: "tote" = "crate" {STAMP}'
        for retired in ("archived", "replaced"):
            for successor in (False, True):
                with self.subTest(retired=retired, successor=successor):
                    # With blue in play, five matches precede red. The fifth reveals
                    # that the declaration behind blue (below the cutoff) is out.
                    notes = {
                        "p/a/base.md": note("One", f"- [decision] Red blue tote one {STAMP}",
                                            *(f"- [decision] Red tote blue {n} {STAMP}"
                                              for n in range(2, 5))),
                        "p/a/five.md": note("Five", f"- [decision] Red tote blue five {STAMP}",
                                            relations=["supersedes [[Words]]"]
                                            if retired == "replaced" else []),
                        "p/red/rules.md": note("Red", f"- [decision] Red tote blue six {STAMP}"),
                        "p/blue/rules.md": note("Blue", f"- [decision] Red blue crate {STAMP}"),
                        "p/blue/words.md": note(
                            "Words", alias, extra="status: archived\n" if retired == "archived" else "",
                            relations=["supersedes [[Five]]"] if retired == "archived" else []),
                    }
                    if successor:
                        notes["q/new.md"] = note(
                            "New", f"- [supersedes] @effective:2099-01-01 New vocabulary "
                                   f"[[Words#^{line_id(alias)}]] {STAMP}")
                    answer = self.ask("red blue tote", "p", self.grown(notes))
                    self.assertEqual(answer["outcome"], "found")
                    self.assertEqual(spot(answer["first"]), "p/red/rules.md:12")
                    self.assertEqual(answer["first_choice"]["named_project"], "p/red")

    def test_an_interruption_keeps_a_replacement_seen_from_the_other_end(self):
        server = self.grown({
            "p/a.md": note("A", f"- [decision] Thin firebrick one {STAMP}",
                           relations=["supersedes [[C]]"]),
            "p/b.md": note("B", f"- [decision] Thin firebrick two {STAMP}",
                           front="---\n{title: B, status: archived}\n---\n"),
            "p/c.md": note("C", f"- [decision] Thin firebrick three {STAMP}"),
        })
        search = recall.Search(server, "p")
        answer = recall.decide(search, "thin firebrick")
        self.assertEqual((answer["outcome"], search.looks), ("incomplete", 3))
        self.assertEqual([spot(c) for c in answer["competing"]], ["p/a.md:12", "p/b.md:8"])
        out, = answer["ruled_out"]
        self.assertEqual(out["ruled_out"], {
            "by": "replacement", "note": "p/c.md",
            "replaced_by": {"vault": "org", "note": "p/a.md"}})

    def test_archived_matches_need_no_pointer_placement_in_a_narrowed_scan(self):
        decision = f"- [decision] Thin firebrick stands {STAMP}"
        notes = {"p/a.md": note("Kiln", decision)}
        for n in range(8):
            notes[f"p/b{n}.md"] = note(
                f"Review {n}", f"- [contradiction] Thin firebrick doubt {n} "
                               f"[[Kiln#^{line_id(decision)}]] {STAMP}", extra="status: archived\n")
        server = self.grown(notes)
        first = recall.find(recall.Search(server, "p"), "thin firebrick")["candidates"][0]
        self.assertEqual(spot(first), "p/a.md:12")
        search = recall.Search(server, "p")
        answer = recall.decide(search, "thin firebrick")
        self.assertEqual(answer["outcome"], "found")
        self.assertEqual(answer["first"], first)
        self.assertEqual(answer["competing"], [])
        self.assertEqual(answer["first_choice"]["doubts"], [])
        self.assertEqual(search.looks, 10)

    def test_weak_signs_are_doubt_and_never_move_the_first(self):
        line = "Hoist chain is oiled monthly"
        server = self.grown({
            "damson/legacy/old.md": note("Old", f"- [idea] {line} {STAMP.replace('stated', 'hunch')}"),
            "damson/next.md": note("Next", f"- [decision] {line} and logged {STAMP}",
                                   extra="status: draft\n",
                                   relations=["supersedes [[Old]]"]),
        })
        answer = self.ask("hoist chain oiled", "damson", server)
        self.assertEqual(spot(answer["first"]), "damson/legacy/old.md:12")
        self.assertEqual(answer["first_choice"]["reason"], "kept")
        kinds = {d["kind"]: d for d in answer["first_choice"]["doubts"]}
        self.assertEqual(list(kinds), ["tentative", "path", "replacement_unclear"])
        self.assertEqual(kinds["tentative"]["marks"], ["[idea]", "#hunch"])
        self.assertEqual(kinds["path"]["words"], ["legacy", "old"])
        self.assertEqual((kinds["replacement_unclear"]["note"], kinds["replacement_unclear"]["says"]),
                         ("damson/next.md", "status: draft"))
        # The draft that would replace it is itself ruled out, by its own status.
        self.assertEqual([f"{spot(c)} {c['ruled_out']['says']}" for c in answer["ruled_out"]],
                         ["damson/next.md:13 status: draft"])
        self.assertEqual(answer["competing"], [])

    def test_a_replacement_between_notes_counts_in_either_direction(self):
        old = f"- [decision] Yard lamps go off at midnight {STAMP}"
        for name, relations in (("names its successor", {"a": ["superseded_by [[Lamps new]]"]}),
                                ("is named by its successor", {"b": ["replaces [[Lamps old]]"]}),
                                ("another word", {"b": ["see_also [[Lamps old]]"]}),
                                # A relation that names one line replaces no note. A line
                                # is replaced by a `[supersedes]` line, which the scan follows.
                                ("one line", {"b": [f"replaces [[Lamps old#^{line_id(old)}]]"]})):
            with self.subTest(case=name):
                server = self.grown({
                    "damson/lamps-a.md": note("Lamps old", old, relations=relations.get("a", ())),
                    "damson/lamps-b.md": note(
                        "Lamps new", f"- [decision] Yard lamps go off at one {STAMP}",
                        relations=relations.get("b", ())),
                })
                answer = self.ask("yard lamps go off", "damson", server)
                if name in ("another word", "one line"):
                    self.assertEqual(spot(answer["first"]), "damson/lamps-a.md:12")
                    self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], ["tied"])
                    continue
                self.assertEqual(spot(answer["first"]), "damson/lamps-b.md:12")
                out, = answer["ruled_out"]
                self.assertEqual(out["ruled_out"], {
                    "by": "replacement", "note": "damson/lamps-a.md",
                    "replaced_by": {"vault": "org", "note": "damson/lamps-b.md"}})
        # One line replaced by a line of another note does not replace the note it is in.
        gone = f"- [decision] Yard horn sounds at six {STAMP}"
        server = self.grown({
            "damson/yard-a.md": note("Yard old", gone, f"- [decision] Yard flag is raised at seven {STAMP}"),
            "damson/yard-b.md": note(
                "Yard new", f"- [supersedes] Yard horn sounds at five [[Yard old#^{line_id(gone)}]] {STAMP}"),
        })
        answer = self.ask("yard flag raised", "damson", server)
        self.assertEqual((spot(answer["first"]), answer["ruled_out"]), ("damson/yard-a.md:13", []))
        self.assertEqual([spot(c) for c in self.ask("yard horn sounds", "damson", server)["candidates"]],
                         ["damson/yard-b.md:12"])
        # The note that replaces it lies outside a scan of one directory. Whether the
        # line stands is then unknown, and that is said instead of a first answer.
        server = self.grown({
            "damson/lamps-a.md": note("Lamps old", old),
            "sorrel/lamps.md": note("Lamps new", f"- [decision] Lamps follow the yard {STAMP}",
                                    relations=["supersedes [[Lamps old]]"]),
        })
        scoped = self.ask("yard lamps go off", "damson", server)
        self.assertEqual((scoped["outcome"], scoped["first"]), ("incomplete", None))
        self.assertIn("sorrel/lamps.md is named as replacing damson/lamps-a.md and lies outside",
                      scoped["first_choice"]["missing"])
        self.assertEqual([spot(c) for c in scoped["candidates"]], ["damson/lamps-a.md:12"])
        whole = self.ask("yard lamps go off", server=server)
        self.assertEqual((whole["outcome"], [spot(c) for c in whole["ruled_out"]]),
                         ("nothing_found", ["damson/lamps-a.md:12"]))

    def test_frontmatter_that_is_not_plain_keys_is_an_unfinished_reading(self):
        line = f"- [decision] Basalt vents stay sealed {STAMP}"
        server = self.grown({
            "quince/b1/plain.md": note("Plain", f"{line} one", extra="status: archived\n"),
            "quince/b1/flow.md": note("Flow", f"{line} two",
                                      front="---\n{title: Flow, status: archived}\n---\n"),
            "quince/b1/tagged.md": note("Tagged", f"{line} three",
                                        front="---\ntitle: Tagged\n!!str status: archived\n---\n"),
            "quince/b1/open.md": note("Open", f"{line} four", front=""),
            "quince/b1/typed.md": note("Typed", f"{line} five",
                                       front="---\ntitle: Typed\ntype: Archive\n---\n"),
            "sources/vents.md": "---\nstatus: archived\n---\nBasalt vents stay sealed six.\n",
        })
        plain = self.ask("basalt vents sealed one", server=server)
        self.assertEqual((plain["outcome"], plain["ruled_out"][0]["ruled_out"]["says"]),
                         ("nothing_found", "status: archived"))
        for query in ("basalt vents sealed two", "basalt vents sealed three"):
            with self.subTest(query=query):
                # The server indexed the line. What its note says of itself cannot be read
                # here, and the line that `find` gives first is not passed on as an answer.
                answer = self.ask(query, server=server)
                self.assertEqual((answer["outcome"], answer["first"], answer["incomplete"]),
                                 ("incomplete", None, True))
                self.assertEqual(answer["first_choice"]["reason"], "incomplete")
                self.assertIn("not a plain mapping key", answer["first_choice"]["missing"])
                self.assertEqual(len(answer["candidates"]), 1)
                self.assertEqual(answer["candidates"], recall.find(
                    recall.Search(server), query)["candidates"])
        # A note without frontmatter says nothing against its lines.
        answer = self.ask("basalt vents sealed four", server=server)
        self.assertEqual((answer["outcome"], answer["first_choice"]["doubtful"]), ("found", False))
        typed = self.ask("basalt vents sealed five", server=server)
        self.assertEqual((typed["outcome"], typed["ruled_out"][0]["ruled_out"]["says"]),
                         ("nothing_found", "type: archive"))
        # A source is text and no more. What it starts with is not read as its status,
        # and it costs one call for its relations.
        search = recall.Search(server)
        source = recall.decide(search, "basalt vents sealed six")
        self.assertEqual((spot(source["first"]), source["first_choice"]["doubtful"], search.looks),
                         ("sources/vents.md:4", False, 1))

    def test_an_archived_alias_cannot_hide_the_same_alias_that_still_stands(self):
        alias = f'- [fact] Alias: "tote" = "crate" {STAMP}'
        for name in ("a", "z"):  # Scanned before and after quince/words.md.
            for project in ("quince", None):
                with self.subTest(archived=name, project=project):
                    server = self.grown({f"quince/{name}.md": note(
                        f"Retired words {name}", alias, extra="status: archived\n")})
                    answer = self.ask("tote dwell limit", project, server)
                    self.assertEqual(spot(answer["first"]), "quince/rules.md:14")
                    self.assertEqual(answer["first"]["reason"]["source"]["note"], "quince/words.md")
                    self.assertEqual((answer["competing"], answer["ruled_out"]), ([], []))
                    self.assertEqual(answer["first_choice"]["reason"], "kept")
        # A second ranking without the retired words keeps the setting of the first.
        server = self.grown({
            "quince/a.md": note("Retired words", f'- [fact] Alias: "bin" = "hopper" {STAMP}',
                                extra="status: archived\n"),
            "quince/bins.md": note("Bins", f"- [decision] Bin dwell limit is one day {STAMP}",
                                   f"- [decision] Dwell limit signs hang at each bay {STAMP}",
                                   f"- [decision] Hopper dwell limit is three days {STAMP}"),
        })
        for context, expected in ((True, ["phrase", "same note", "same note"]), (False, ["phrase"])):
            answer = recall.decide(recall.Search(server, "quince"), "bin dwell limit",
                                   include_context=context)
            self.assertEqual([c["reason"]["kind"] for c in answer["candidates"]], expected)
            self.assertEqual([f"{spot(c)} {c['ruled_out']['by']}" for c in answer["ruled_out"]],
                             [] if context else ["quince/bins.md:14 alias status"])
        # With no declaration left standing, the line is found through nothing that counts.
        server = self.grown({"quince/words.md": note(
            "Quince words", alias, extra="status: archived\n")})
        gone = self.ask("tote dwell limit", "quince", server)
        self.assertEqual((gone["outcome"], gone["candidates"]), ("nothing_found", []))
        out, = gone["ruled_out"]
        self.assertEqual((spot(out), out["ruled_out"]["by"], out["ruled_out"]["says"]),
                         ("quince/rules.md:14", "alias status", "status: archived"))

    def test_an_alias_note_replaced_outside_the_scan_is_an_unfinished_reading(self):
        moved = f"- [fact] Vocabulary moved to the handbook {STAMP}"
        for status, whole in (("archived", "found"), ("active", "nothing_found")):
            with self.subTest(replacer=status):
                server = self.grown({"review/new.md": note(
                    "New vocabulary", moved, extra=f"status: {status}\n",
                    relations=["supersedes [[Quince words]]"])})
                # Scoped to quince, the replacing note is not in the scan. Whether the
                # alias still stands is unknown, which is not a negative result.
                scoped = self.ask("tote dwell limit", "quince", server)
                self.assertEqual((scoped["outcome"], scoped["first"]), ("incomplete", None))
                self.assertEqual([spot(c) for c in scoped["candidates"]], ["quince/rules.md:14"])
                # The whole vault shows the replacing note, so its status decides.
                full = self.ask("tote dwell limit", server=server)
                self.assertEqual(full["outcome"], whole)
                if whole == "found":
                    self.assertEqual(spot(full["first"]), "quince/rules.md:14")
                    self.assertEqual(full["first_choice"]["reason"], "kept")
                else:
                    # Both declarations are gone: one by its status, one by its replacement.
                    out, = full["ruled_out"]
                    self.assertEqual((spot(out), out["ruled_out"]["by"][:6]),
                                     ("quince/rules.md:14", "alias "))

    def test_a_retired_contradiction_is_no_dispute(self):
        notes = {}
        for case in ("shelved", "replaced", "live"):
            first = f"- [decision] Glaze room {case} opens at seven {STAMP}"
            notes[f"s1/{case}.md"] = note(f"S1 {case}", first)
            notes[f"s1_review/{case}.md"] = note(
                f"S1 {case} review",
                f"- [contradiction] Hours were never agreed [[S1 {case}#^{line_id(first)}]] {STAMP}",
                extra="status: archived\n" if case == "shelved" else "")
        notes["s1_review/second.md"] = note(
            "S1 second review", f"- [fact] The first review was withdrawn {STAMP}",
            relations=["supersedes [[S1 replaced review]]"])
        inside = f"- [decision] Slip room opens at six {STAMP}"
        notes["s1_inside/rules.md"] = note("S1 inside", inside)
        notes["s1_inside/review.md"] = note(
            "S1 inside review",
            f"- [contradiction] Hours were never agreed [[S1 inside#^{line_id(inside)}]] {STAMP}")
        notes["s1_outside/review.md"] = note(
            "S1 outside review", f"- [fact] The inside review was withdrawn {STAMP}",
            relations=["supersedes [[S1 inside review]]"])
        server = self.grown(notes)
        for case in ("shelved", "replaced"):
            with self.subTest(case=case):
                answer = self.ask(f"glaze room {case} opens", server=server)
                self.assertEqual(spot(answer["first"]), f"s1/{case}.md:12")
                self.assertEqual(answer["first_choice"]["doubts"], [])
        # Control: the same contradiction in a note that stands is shown, and moves nothing.
        live = self.ask("glaze room live opens", server=server)
        self.assertEqual(spot(live["first"]), "s1/live.md:12")
        doubt, = live["first_choice"]["doubts"]
        self.assertEqual((doubt["kind"], [x["note"] for x in doubt["disputed_by"]]),
                         ("disputed", ["s1_review/live.md"]))
        self.assertNotIn("unchecked", doubt["dispute_evidence"][0])
        # The whole vault shows that the contradicting note was replaced. A scan of
        # s1_inside alone cannot judge the replacing note. The dispute is then kept and
        # marked as unchecked, and the first answer stays.
        whole = self.ask("slip room opens", server=server)
        self.assertEqual((spot(whole["first"]), whole["first_choice"]["doubts"]),
                         ("s1_inside/rules.md:12", []))
        part = self.ask("slip room opens", "s1_inside", server)
        self.assertEqual(spot(part["first"]), "s1_inside/rules.md:12")
        doubt, = part["first_choice"]["doubts"]
        self.assertEqual(doubt["kind"], "disputed")
        self.assertIn("s1_outside/review.md is named as replacing s1_inside/review.md",
                      doubt["dispute_evidence"][0]["unchecked"])

    def test_a_dropped_alias_candidate_leaves_no_trace_on_the_source_it_cited(self):
        notes = {}
        for case, cite, status in (("cited", True, "archived"), ("uncited", False, "archived"),
                                   ("standing", True, "active")):
            src = f" src:[[Ledger {case}]]" if cite else ""
            notes[f"sources/ledger_{case}.md"] = (
                f"# Ledger {case}\nQuay {case} pallet wrap is checked twice.\n")
            notes[f"s4_{case}/rules.md"] = note(
                f"S4 {case}",
                f"- [decision] Quay {case} skid wrap is checked once #stated "
                f"(by:noa 2026-11-04){src} (2026-11-04)")
            notes[f"s4_{case}/language.md"] = note(
                f"S4 {case} words", f'- [fact] Alias: "pallet" = "skid" {STAMP}',
                extra=f"status: {status}\n")
            # A second line that matches as well as the source, and sorts behind it.
            notes[f"sources/log_{case}.md"] = (
                f"# Log {case}\nQuay {case} pallet wrap is checked thrice.\n")
        server = self.grown(notes)
        answers = {case: self.ask(f"quay {case} pallet wrap", server=server)
                   for case in ("cited", "uncited", "standing")}

        def shown(answer):
            """Places, kinds of match, the tie and the explanation, without the case's name."""
            tied, = answer["first_choice"]["doubts"]
            said = [[spot(c), c["text"], c["reason"]["kind"]] for c in answer["candidates"]]
            return json.loads(json.dumps(
                [said, tied["kind"], [x["note"] for x in tied["with"]],
                 answer["first_choice"]["explanation"]]).replace("uncited", "cited"))

        for case in ("cited", "uncited"):
            with self.subTest(case=case):
                answer = answers[case]
                self.assertEqual([spot(c) for c in answer["candidates"]],
                                 [f"sources/ledger_{case}.md:2", f"sources/log_{case}.md:2"])
                self.assertEqual([c["reason"]["kind"] for c in answer["candidates"]], ["phrase"] * 2)
                self.assertEqual([f"{spot(c)} {c['ruled_out']['by']}" for c in answer["ruled_out"]],
                                 [f"s4_{case}/rules.md:12 alias status"])
        # With or without the citation of the dropped line, the source keeps its place
        # ahead of the line it ties with, and the same is said of it.
        self.assertEqual(shown(answers["uncited"]), shown(answers["cited"]))
        # Control: while the alias stands, all three are candidates, in the order of the scan.
        standing = answers["standing"]
        self.assertEqual([spot(c) for c in standing["candidates"]],
                         ["sources/ledger_standing.md:2", "sources/log_standing.md:2",
                          "s4_standing/rules.md:12"])
        self.assertEqual(standing["ruled_out"], [])

    def test_the_command_line_defaults_to_the_scan_alone(self):
        query = "freezer aisle gloves"
        expected = recall.find(recall.Search(self.server, "damson"), query)
        self.assertEqual(spot(expected["candidates"][0]), "damson/handbook.md:13")
        argv = ["recall.py", "--binary", BINARY, "--root", str(self.root), *self.reader,
                "--project", "damson", query]
        with (patch.object(sys, "argv", argv),
              patch.object(recall, "session", return_value=contextlib.nullcontext(self.server)),
              patch.object(self.server, "request", wraps=self.server.request) as request,
              contextlib.redirect_stdout(io.StringIO()) as output):
            recall.main()
        self.assertEqual([call.args[1]["name"] for call in request.call_args_list], ["search"])
        self.assertEqual(json.loads(output.getvalue()), expected)

    def test_the_command_line_says_which_kind_of_nothing(self):
        server = self.grown({"quince/flow.md": note(
            "Flow", f"- [decision] Basalt vents stay sealed {STAMP}",
            front="---\n{title: Flow}\n---\n")})
        server.close()

        def run(*args):
            return subprocess.run(
                [sys.executable, str(recall.HERE / "recall.py"), "--binary", BINARY, *self.reader,
                 "--decide", *args], capture_output=True, text=True, check=False)

        found = run("--root", str(self.grown_root), "--project", "damson", "freezer aisle gloves")
        self.assertEqual(found.returncode, 0, found.stderr)
        answer = json.loads(found.stdout)
        self.assertEqual(answer["first"]["loc"]["note"], "damson/rules.md")
        self.assertEqual(answer["first_choice"]["reason"], "moved_up")
        passed, = answer["first_choice"]["passed_over"]
        self.assertEqual((spot(passed), passed["by"]), ("damson/handbook.md:13", "status"))
        retired = run("--root", str(self.grown_root), "--project", "damson",
                      "freezer aisle gloves optional")
        self.assertEqual(retired.returncode, 0, retired.stderr)
        answer = json.loads(retired.stdout)
        self.assertEqual((answer["outcome"], answer["first"], answer["candidates"]),
                         ("nothing_found", None, []))
        self.assertEqual(answer["ruled_out"][0]["ruled_out"]["says"], "status: archived")
        nothing = run("--root", str(self.grown_root), "--project", "medlar", "parcel weight cap")
        self.assertEqual((nothing.returncode, json.loads(nothing.stdout)["outcome"]),
                         (0, "nothing_found"))
        unread = run("--root", str(self.grown_root), "basalt vents sealed")
        self.assertEqual(unread.returncode, 0, unread.stderr)
        answer = json.loads(unread.stdout)
        self.assertEqual((answer["outcome"], answer["first"], len(answer["candidates"])),
                         ("incomplete", None, 1))
        missing = run("--root", str(self.grown_root / "nowhere"), "basalt vents sealed")
        self.assertEqual((missing.returncode, missing.stdout), (2, ""))


class LineCases(unittest.TestCase):
    WHERE = recall.HERE / "line-cases"
    # The category passed over and the stated lines supporting each move.
    MOVES = {
        "mixing table": ("proposal", [(49, "decision")]),
        "clay sifting": ("question", [(51, "rule")]),
        "Cedar workshop": ("proposal", [(52, "rule"), (53, "supersedes"), (54, "supersedes")]),
    }

    def test_a_possible_dispute_blocks_promotion_without_another_call(self):
        path = "p/rules.md"
        first = observation(path, 4, "aaaaaaaaaaaa", "Night watch", "proposal")
        other = observation(path, 5, "bbbbbbbbbbbb", "Night watch is mandatory")
        objection = observation(
            "p/other.md", 4, "cccccccccccc", "Still undecided", "contradiction",
            pointers=[{"type": "contradicts", "target": "T", "line_id": "bbbbbbbbbbbb",
                       "resolved": True}])
        edge = {"kind": "relation", "name": "contradicts", "depth": 1,
                "by": {"actor": "person:noa", "kind": "human"},
                "from": objection["loc"], "to": other["loc"]}
        span = dict(other["loc"])
        del span["line_id"]
        for hits, links in ((scan(objection, first, other), edges()),
                            (scan(first, other), edges(edge)),
                            (scan(first, other), edges(dict(edge, to=span)))):
            search = served(hits, plain_page(path, 5), links, project="p")
            answer = recall.decide(search, "night watch")
            self.assertEqual((search.calls, answer["first"]["loc"]), (3, first["loc"]))
            self.assertTrue(answer["first_choice"]["doubtful"])

    def test_a_dispute_of_an_intermediate_replacement_blocks_the_move(self):
        with compare.corpus(BINARY, where=self.WHERE) as (root, reader, _):
            rules = root / "vaults/org/umber/rules.md"
            middle = line_id(rules.read_text(encoding="utf-8").splitlines()[52])
            with rules.open("a", encoding="utf-8") as note_file:
                note_file.write(f"- [contradiction] Name disputed [[Umber rules#^{middle}]] {STAMP}\n")
            subprocess.check_output([BINARY, "sync", "--root", root, "--no-fetch"])
            with recall.session(BINARY, root, reader) as server:
                search = recall.Search(server, "umber")
                answer = recall.decide(search, "Cedar workshop")
                self.assertEqual((spot(answer["first"]), search.calls), ("umber/rules.md:55", 3))
                self.assertEqual(spot(answer["competing"][0]), "umber/rules.md:54")
                self.assertTrue(answer["first_choice"]["doubtful"])

    def test_an_alias_matching_only_a_retired_note_cannot_change_the_move(self):
        old = observation("p/old.md", 4, "aaaaaaaaaaaa", "Crate storage is outside")
        weak = observation("p/rules.md", 4, "bbbbbbbbbbbb", "Tote storage upstairs", "proposal")
        rule = observation("p/rules.md", 5, "cccccccccccc", "Tote storage downstairs")
        alias = observation("p/words.md", 4, "dddddddddddd", 'Alias: "tote" = "crate"', "fact")
        away = dict(alias["loc"], note="q/new.md", line_id="eeeeeeeeeeee")
        for words in (alias, replaced(alias, away)):
            search = served(scan(old, weak, rule, words), plain_page("p/rules.md", 5), edges(),
                            plain_page("p/words.md", 4), edges(),
                            page("p/old.md", "---\nstatus: archived\n---\n\n", [1, 4]), project="p")
            answer = recall.decide(search, "tote storage")
            self.assertEqual((answer["outcome"], search.calls), ("found", 6))
            self.assertEqual(answer["first"]["loc"], rule["loc"])
            self.assertEqual(answer["first_choice"]["passed_over"][0]["by"], "settled")

    def test_a_status_move_does_not_also_move_a_settled_line(self):
        old = observation("p/old.md", 4, "aaaaaaaaaaaa", "Tote storage outside")
        weak = observation("p/rules.md", 4, "bbbbbbbbbbbb", "Tote storage upstairs", "proposal")
        rule = observation("p/rules.md", 5, "cccccccccccc", "Tote storage downstairs")
        search = served(scan(old, weak, rule),
                        page("p/old.md", "---\nstatus: archived\n---\n\n", [1, 4]),
                        plain_page("p/rules.md", 5), edges(), project="p")
        answer = recall.decide(search, "tote storage")
        self.assertEqual(answer["first"]["loc"], weak["loc"])
        choice = answer["first_choice"]
        self.assertEqual(choice["passed_over"], [{"loc": old["loc"], "by": "status"}])
        self.assertEqual([d["kind"] for d in choice["doubts"]], ["tied", "tentative"])

    def test_a_phrase_beats_scattered_words_with_doubt(self):
        path = "p/rules.md"
        first = observation(path, 4, "aaaaaaaaaaaa", "Night watch starts at eight")
        other = observation(path, 5, "bbbbbbbbbbbb", "Watch for deliveries at night")
        search = served(scan(first, other), plain_page(path, 5), edges())
        answer = recall.decide(search, "night watch")
        self.assertEqual(answer["first"]["loc"], first["loc"])
        doubt, = answer["first_choice"]["doubts"]
        self.assertEqual((doubt["kind"], doubt["with"]), ("same_note", [other["loc"]]))

    def test_which_lines_can_change_first_place(self):
        moved = set()
        with (compare.corpus(BINARY, where=self.WHERE) as (root, reader, cases),
              recall.session(BINARY, root, reader) as server):
            rows = {hit["loc"]["lines"][0]: hit
                    for hit in recall.Search(server, "umber").hits(".", "regex")
                    if "line" in hit}
            for kind, query, project, pin in cases:
                with self.subTest(query=query):
                    scan = recall.Search(server, project)
                    plain = recall.find(scan, query)["candidates"]
                    search = recall.Search(server, project)
                    answer = compare.public(recall.decide(search, query))
                    self.assertEqual((scan.calls, search.calls), (1, 3 if pin else 1))
                    self.assertEqual(answer["outcome"], "found" if pin else "nothing_found")
                    if not pin:
                        self.assertEqual(answer["candidates"], [])
                        continue
                    choice = answer["first_choice"]
                    self.assertEqual(spot(answer["first"]), f"{pin[1]}:{pin[2]}")
                    self.assertEqual(answer["candidates"], [answer["first"], *answer["competing"]])
                    if query not in self.MOVES:
                        self.assertEqual(answer["candidates"], plain)
                        self.assertEqual(choice["passed_over"], [])
                        if kind in ("distractor", "future"):
                            self.assertTrue(choice["doubtful"])
                        continue
                    moved.add(query)
                    self.assertEqual(answer["candidates"], [plain[1], plain[0], *plain[2:]])
                    self.assertEqual(answer["ruled_out"], [])
                    self.assertEqual((choice["reason"], choice["doubts"]), ("moved_up", []))
                    passed, = choice["passed_over"]
                    weak, evidence = self.MOVES[query]
                    self.assertEqual((passed["loc"], passed["category"], passed["by"]),
                                     (plain[0]["loc"], weak, "settled"))
                    self.assertEqual(passed["evidence"], [
                        {"loc": rows[n]["loc"], "category": category, "text": recall.claim(rows[n])}
                        for n, category in evidence])
                    self.assertEqual(passed["evidence"][-1]["loc"], answer["first"]["loc"])
                    self.assertIn(f"[{weak}]", choice["explanation"])
                    self.assertIn(f"[{evidence[0][1]}]", choice["explanation"])
        self.assertEqual(moved, set(self.MOVES))


class FirstSet(unittest.TestCase):
    def test_a_set_laid_out_as_the_first_one_is_read_from_its_fixture(self):
        with compare.corpus(BINARY, where=compare.HERE, reader=compare.READER) as (root, flags, cases):
            self.assertEqual((flags, cases), (compare.READER, list(compare.development())))
            self.assertTrue((root / "vaults/org").is_dir())

    def test_decide_gives_the_candidates_of_find_on_the_first_set(self):
        """No note of the first set says anything of its standing, so nothing may change."""
        with (compare.corpus(BINARY) as (root, reader, cases),
              recall.session(BINARY, root, reader) as server):
            for _, query, project, _ in [*cases, (None, "BTA approval", None, None),
                                         (None, "Lark badges", None, None),
                                         (None, "Swift badges", "slate", None)]:
                with self.subTest(query=query, project=project):
                    plain = recall.find(recall.Search(server, project), query)
                    answer = recall.decide(recall.Search(server, project), query)
                    self.assertEqual(answer["candidates"], plain["candidates"])
                    self.assertEqual(answer["ambiguous"], plain["ambiguous"])
                    self.assertEqual(answer["ruled_out"], [])
                    self.assertEqual(answer["first"], (plain["candidates"] or [None])[0])
                    if answer["first"]:
                        self.assertEqual(answer["first_choice"]["reason"], "kept")
            # Context fills a spare place and is never the first answer.
            swift = recall.decide(recall.Search(server, "slate"), "Swift badges")
            self.assertEqual([c["reason"]["kind"] for c in swift["candidates"]],
                             ["all words", "same note"])
            self.assertEqual(swift["first_choice"]["doubts"], [])
            without = recall.decide(recall.Search(server, "slate"), "Swift badges",
                                    include_context=False)
            self.assertEqual(without["candidates"], swift["candidates"][:1])
            oriole = recall.decide(recall.Search(server, "slate"), "Oriole sells")
            doubt, = oriole["first_choice"]["doubts"]
            self.assertEqual((doubt["kind"], doubt["from"]), ("replacement_scheduled", ["2099-01-01"]))
            groups = compare.compare(BINARY)
            self.assertTrue(compare.nothing_lost(groups))
            for (kind, method), rows in groups.items():
                if method == "decide":
                    self.assertEqual([row[:5] for row in rows],
                                     [row[:5] for row in groups[kind, "finder"]])


class Reading(unittest.TestCase):
    """What `decide` makes of answers that a real server gives only when something is off."""

    PATH = "p/rules.md"

    def setUp(self):
        self.line = observation(self.PATH, 13, "aaaaaaaaaaaa", "Kiln shelves use thin firebrick")
        self.front = "---\ntitle: Kiln\nstatus: archived\n---\n# Kiln\n"
        self.whole = self.front + "Filler.\n" * 7 + "- [decision] Kiln shelves use thin firebrick"

    def ask(self, *bodies, query="thin firebrick", project=None, **more):
        self.search = served(*bodies, project=project)
        return recall.decide(self.search, query, **more)

    def test_frontmatter(self):
        for text, expected in [
            ("", {}), ("# Title\nstatus: archived\n", {}), (" ---\nstatus: archived\n---\n", {}),
            ("---\n---\n", {}),
            ("---\ntitle: Kiln\nmeta_1: a\nx-y.z: b\ncreated: 2026-10-01\nstatus: archived\n---\n",
             {"status": "archived"}),
            ("---\nStatus:   Archived   # since May\nTYPE: 'Draft'\n---\nstatus: active\n",
             {"status": "archived", "type": "draft"}),
            ('---\n"status": "arch\\u0069ved"\n\'type\' : \'it\'\'s\'\n---\n',
             {"status": "archived", "type": "it's"}),
            ("---\n# status: archived\nnotes: |\n  status: archived\n  more\ntags:\n  - status: x\n"
             "meta:\n  status: archived\nstatus:\n---\n", {"status": ""}),
            ("---\nstatus: archived, see below\n---\n", {"status": "archived, see below"}),
        ]:
            with self.subTest(text=text):
                self.assertEqual(recall.parse_frontmatter(text), expected)
        for hidden in (
            "---\n{title: Kiln, status: archived}\n---\n",
            "---\ntitle: Kiln\n!!str status: archived\n---\n",
            "---\n&k status: archived\n---\n",
            "---\n<<: {status: archived}\n---\n",
            "---\n- status: archived\n---\n",
            "---\n[status, archived]: x\n---\n",
            "---\n*k : archived\n---\n",
            "---\n? status\n: archived\n---\n",
            "---\nstatus:archived\n---\n",
            "---\nstatus\n---\n",
            "---\nstatus: [archived]\n---\n",
            "---\nstatus: !!str archived\n---\n",
            "---\nstatus: &a archived\n---\n",
            "---\nstatus: >\n  archived\n---\n",
            "---\nstatus:\n  archived\n---\n",
            "---\nstatus: active\nstatus: archived\n---\n",
            "---\nstatus: active\nSTATUS: archived\n---\n",
            "---\n  status: archived\n---\n",
            '---\nstatus: "archived" x\n---\n',
            '---\nstatus: "archived\n---\n',
            '---\nstatus: "arch\\xived"\n---\n',
            "---\nstatus: 'archived\n---\n",
            '---\n"status" archived\n---\n',
            "---\nstatus: archived\n...\n",
            "---\nstatus: archived\n",
        ):
            with self.subTest(frontmatter=hidden):
                with self.assertRaisesRegex(recall.Incomplete, "frontmatter"):
                    recall.parse_frontmatter(hidden)
        # While more lines may follow, an end that is not there yet is no error.
        self.assertIsNone(recall.parse_frontmatter("---\nstatus: archived\n", more=True))

    def test_the_status_of_a_note_is_read_in_pieces_until_its_frontmatter_ends(self):
        long = "---\n" + "".join(f"k{n}: v\n" for n in range(30)) + "status: retired\n---\n"
        rows = long.splitlines(keepends=True)
        self.line["loc"]["lines"] = self.line["line"]["loc"]["lines"] = [40, 40]
        first = page(self.PATH, "".join(rows[:20]), [1, 20])
        second = page(self.PATH, "".join(rows[20:]) + "x\n" * 7, [21, 40])
        answer = self.ask(scan(self.line), first, second)
        self.assertEqual((answer["outcome"], answer["ruled_out"][0]["ruled_out"]["says"]),
                         ("nothing_found", "status: retired"))
        self.assertEqual([call.args[1]["arguments"].get("lines")
                          for call in self.search.server.request.call_args_list],
                         [None, [1, 20], [21, 40]])
        # A piece that the server cut short says where the next one starts.
        cut = page(self.PATH, "".join(rows[:8]), [1, 8], truncated=True, next=[9, 20])
        rest = page(self.PATH, "".join(rows[8:28]), [9, 28])
        more = page(self.PATH, "".join(rows[28:]) + "x\n" * 7, [29, 40])
        answer = self.ask(scan(self.line), cut, rest, more)
        self.assertEqual(answer["ruled_out"][0]["ruled_out"]["says"], "status: retired")
        for name, bad in (("no next", dict(cut, next=None)), ("a gap", dict(cut, next=[10, 20])),
                          ("nothing read", dict(page(self.PATH, ""), truncated=True, next=[1, 20]))):
            with self.subTest(read=name):
                answer = self.ask(scan(self.line), bad, rest, more)
                self.assertEqual(answer["outcome"], "incomplete")
                self.assertEqual(self.search.server.request.call_count, 2)
        # Frontmatter that does not end within the lines one question may read.
        endless = [page(self.PATH, "k: v\n" * 20, [n, n + 19]) for n in range(1, 100, 20)]
        endless[0]["text"] = "---\n" + "k: v\n" * 19
        self.line["loc"]["lines"] = self.line["line"]["loc"]["lines"] = [140, 140]
        answer = self.ask(scan(self.line), *endless)
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertIn("longer than", answer["first_choice"]["missing"])

    def test_a_read_cannot_end_before_a_line_the_scan_returned(self):
        self.assertEqual(len(self.whole.splitlines()), 13)
        # Control: the read that reaches line 13 shows the archived status.
        seen = self.ask(scan(self.line), page(self.PATH, self.whole, [1, 13]))
        self.assertEqual((seen["outcome"], seen["ruled_out"][0]["ruled_out"]["says"]),
                         ("nothing_found", "status: archived"))
        for name, body in (
            ("empty, no span", page(self.PATH, "")),
            ("stops at line 5 without frontmatter",
             page(self.PATH, "# Kiln" + "\nFiller." * 4, [1, 5])),
            ("stops at line 12", page(self.PATH, "\n".join(self.whole.splitlines()[:12]), [1, 12])),
        ):
            with self.subTest(read=name):
                self.assertEqual(recall.mcp.check(
                    "read", {"vault": "org", "note": self.PATH, "lines": [1, 20],
                             "verbosity": "concise"}, True, body), [])
                answer = self.ask(scan(self.line), body)
                self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
                self.assertIn("before a line that the scan returned",
                              answer["first_choice"]["missing"])
                self.assertEqual([c["loc"] for c in answer["candidates"]], [self.line["loc"]])

    def test_a_dispute_that_the_scan_resolved_survives_a_links_answer_without_it(self):
        target = observation(self.PATH, 4, "aaaaaaaaaaaa", "Overnight kiln watch")
        contra = observation(
            self.PATH, 5, "bbbbbbbbbbbb", "Daytime kiln watch", category="contradiction",
            pointers=[{"type": "contradicts", "target": "T", "line_id": "aaaaaaaaaaaa",
                       "resolved": True}])
        edge = {"kind": "relation", "name": "contradicts", "depth": 1,
                "by": {"actor": "person:noa", "kind": "human"},
                "from": contra["loc"], "to": target["loc"]}
        unnamed = {k: v for k, v in edge.items() if k != "name"}
        front = plain_page(self.PATH, 5)
        args = {"vault": "org", "note": self.PATH, "direction": "both", "kind": ["relation"],
                "verbosity": "concise", "limit": 50}
        self.assertEqual(recall.mcp.check("links", args, True, edges(unnamed)), [])
        for name, answer in (("named edge", edges(edge)), ("edge without a name", edges(unnamed)),
                             ("no edge", edges())):
            with self.subTest(links=name):
                found = self.ask(scan(target, contra), front, answer, query="overnight")
                self.assertEqual(found["first"]["loc"], target["loc"])
                doubt, = found["first_choice"]["doubts"]
                self.assertEqual((doubt["kind"], doubt["disputed_by"]), ("disputed", [contra["loc"]]))
                self.assertEqual(doubt["dispute_evidence"],
                                 [{"loc": contra["loc"], "text": "Daytime kiln watch"}])
                self.assertEqual(self.search.server.request.call_args_list[2].args[1]["arguments"],
                                 args)
        # A scan of one directory may not hold a twin of the line, and neither view is
        # then enough to drop the dispute. It is shown and marked.
        found = self.ask(scan(target, contra), front, edges(), query="overnight", project="p")
        doubt, = found["first_choice"]["doubts"]
        self.assertIn("another line may share this id", doubt["dispute_evidence"][0]["unchecked"])
        twin = observation("q/rules.md", 4, "aaaaaaaaaaaa", "Overnight kiln watch")
        found = self.ask(scan(target, contra, twin), front, edges(), plain_page("q/rules.md", 4),
                         edges(), query="overnight")
        self.assertEqual(found["first"]["loc"], target["loc"])
        self.assertIn("unchecked", found["first_choice"]["doubts"][1]["dispute_evidence"][0])
        # `links` shows the pointer of that line at the twin in the other note. Then it is
        # no dispute of this line, although the scan alone could not tell.
        # The links of the twin's note show the same relation from its other end.
        elsewhere = edges(dict(edge, to=twin["loc"]))
        found = self.ask(scan(target, contra, twin), front, elsewhere,
                         plain_page("q/rules.md", 4), elsewhere, query="overnight")
        self.assertEqual([d["kind"] for d in found["first_choice"]["doubts"]], ["tied"])
        # A second pointer of the same line that `links` does not place is still shown.
        # The one relation that is placed counts once, though it was read twice.
        twice = observation(self.PATH, 5, "bbbbbbbbbbbb", "Daytime kiln watch", category="contradiction",
                            pointers=contra["line"]["pointers"] * 2)
        found = self.ask(scan(target, twice, twin), front, elsewhere,
                         plain_page("q/rules.md", 4), elsewhere, query="overnight")
        self.assertEqual([d["kind"] for d in found["first_choice"]["doubts"]], ["tied", "disputed"])
        self.assertIn("unchecked", found["first_choice"]["doubts"][1]["dispute_evidence"][0])
        # A contradiction that has not started, has ended or was replaced is none, in
        # either view. One that `links` alone knows of, from outside the scan, is shown.
        for name, change in (("not started", {"valid": {"from": "2099-01-01"}}),
                             ("ended", {"valid": {"from": "2020", "to": "2021"}})):
            with self.subTest(contradiction=name):
                later = observation(self.PATH, 5, "bbbbbbbbbbbb", "Daytime kiln watch",
                                    category="contradiction",
                                    pointers=contra["line"]["pointers"], **change)
                quiet = self.ask(scan(target, later), front, edges(edge), query="overnight")
                self.assertEqual((quiet["outcome"], quiet["first_choice"]["doubts"]), ("found", []))
        # Replaced by a line of the scan that has started: no dispute any more.
        newer = observation(self.PATH, 6, "cccccccccccc", "Dusk kiln watch", category="supersedes")
        longer = plain_page(self.PATH, 6)
        quiet = self.ask(scan(target, replaced(contra, newer["loc"]), newer), longer, edges(edge),
                         query="overnight")
        self.assertEqual(quiet["first_choice"]["doubts"], [])
        # Replaced from a day that has not come: it still disputes, and nothing is unsure.
        coming = observation(self.PATH, 6, "cccccccccccc", "Dusk kiln watch", category="supersedes",
                             valid={"from": "2099-01-01"})
        for links in (edges(edge), edges()):
            found = self.ask(scan(target, replaced(contra, coming["loc"]), coming), longer, links,
                             query="overnight")
            doubt, = found["first_choice"]["doubts"]
            self.assertEqual(doubt["dispute_evidence"],
                             [{"loc": contra["loc"], "text": "Daytime kiln watch"}])
        # Replaced by a line without a date: nothing shows that it has started.
        undated = observation(self.PATH, 6, "cccccccccccc", "Dusk kiln watch", category="supersedes")
        del undated["line"]["written"]
        found = self.ask(scan(target, replaced(contra, undated["loc"]), undated), longer,
                         edges(edge), query="overnight")
        doubt, = found["first_choice"]["doubts"]
        self.assertEqual(doubt["dispute_evidence"][0]["unchecked"],
                         "whether a line that replaces it has started is not shown")
        # Replaced by a line that a scan of one directory does not hold: whether that
        # line has started is not known, so the dispute stays and says so.
        away = dict(newer["loc"], note="q/review.md")
        found = self.ask(scan(target, replaced(contra, away)), front, edges(edge),
                         query="overnight", project="p")
        doubt, = found["first_choice"]["doubts"]
        self.assertEqual(doubt["dispute_evidence"], [{
            "loc": contra["loc"], "text": "Daytime kiln watch",
            "unchecked": "whether a line that replaces it has started is not shown"}])
        outside = dict(edge, **{"from": dict(contra["loc"], note="elsewhere/x.md")})
        found = self.ask(scan(target), front, edges(outside), plain_page("elsewhere/x.md"),
                         edges(), query="overnight")
        doubt, = found["first_choice"]["doubts"]
        self.assertEqual(doubt["dispute_evidence"],
                         [{"loc": outside["from"], "unchecked": "the line lies outside this scan"}])

    def test_two_accounts_of_a_replacement_are_an_unfinished_reading(self):
        old = observation(self.PATH, 4, "aaaaaaaaaaaa", "Kiln temperature is 900")
        new = observation(self.PATH, 5, "bbbbbbbbbbbb", "Kiln temperature is 950", "supersedes")
        front = plain_page(self.PATH, 5)
        # Control: the server names the replacement in both places, and the new line leads.
        answer = self.ask(scan(replaced(old, new["loc"]), new), front, edges(), query="kiln temperature")
        self.assertEqual((answer["outcome"], [c["loc"] for c in answer["candidates"]]),
                         ("found", [new["loc"]]))
        inner = dict(old, line=dict(old["line"], superseded_by=[new["loc"]]))
        outer = dict(old, superseded_by=[new["loc"]])
        other = dict(replaced(old, new["loc"]), line=dict(old["line"], superseded_by=[
            new["loc"], dict(new["loc"], lines=[6, 6], line_id="cccccccccccc")]))
        for name, hit in (("only in the line", inner), ("only on the hit", outer), ("two lists", other)):
            with self.subTest(replacement=name):
                self.assertEqual(recall.mcp.check(
                    "search", {"scope": ["notes"], "query": ".", "mode": "regex", "limit": 50,
                               "verbosity": "detailed"}, True, scan(hit, new)), [])
                answer = self.ask(scan(hit, new), query="kiln temperature")
                self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
                self.assertIn("two different lists of what replaces it",
                              answer["first_choice"]["missing"])
                self.assertEqual(self.search.calls, 1)
        # With no candidate to list, it is the scan that is unfinished.
        with self.assertRaisesRegex(recall.Incomplete, "two different lists"):
            self.ask(scan(inner, new), query="basalt vents")

    def test_only_a_relation_from_a_line_to_a_whole_note_replaces_a_note(self):
        self.line["loc"]["lines"] = self.line["line"]["loc"]["lines"] = [3, 3]
        new = observation("p/new.md", 3, "bbbbbbbbbbbb", "Kiln shelves use thick firebrick")
        whole = {"vault": "org", "note": self.PATH, "checksum": CHK}
        relation = {"vault": "org", "note": "p/new.md", "lines": [9, 9], "checksum": CHK}
        edge = {"kind": "relation", "name": "supersedes", "depth": 1, "from": relation, "to": whole}
        by = {"actor": "person:noa", "kind": "human"}

        def ask(found):
            return self.ask(scan(new, self.line), plain_page("p/new.md"), edges(found),
                            plain_page(self.PATH), edges(found), query="kiln shelves firebrick")

        # Control: a line under Relations of the new note names the old note as a whole.
        answer = self.ask(scan(new, self.line), plain_page("p/new.md"), edges(edge),
                          plain_page(self.PATH), edges(edge), query="kiln shelves firebrick")
        self.assertEqual([spot(c) for c in answer["candidates"]], ["p/new.md:3"])
        self.assertEqual(answer["ruled_out"][0]["ruled_out"]["by"], "replacement")
        for name, found in (
            ("a span of the old note", dict(edge, to=dict(whole, lines=[15, 15]))),
            ("a line of the old note", dict(edge, to=self.line["loc"])),
            ("an id of a line of the old note", dict(edge, to=dict(whole, line_id="aaaaaaaaaaaa"))),
            ("no line in the new note", dict(edge, **{"from": {k: v for k, v in relation.items()
                                                                if k != "lines"}})),
            ("an observation of the new note", dict(edge, by=by, **{"from": new["loc"]})),
            ("the old note about itself", dict(edge, **{"from": dict(relation, note=self.PATH)})),
        ):
            with self.subTest(relation=name):
                answer = ask(found)
                self.assertEqual([spot(c) for c in answer["candidates"]],
                                 ["p/new.md:3", self.PATH + ":3"])
                self.assertEqual(answer["ruled_out"], [])

    def test_a_contradiction_is_a_candidate_only_where_find_lists_it(self):
        target = observation(self.PATH, 4, "aaaaaaaaaaaa", "Overnight kiln watch")
        contra = observation(
            self.PATH, 5, "bbbbbbbbbbbb", "Daytime kiln watch", category="contradiction",
            pointers=[{"type": "contradicts", "target": "T", "line_id": "aaaaaaaaaaaa",
                       "resolved": True}])
        bodies = scan(target, contra), plain_page(self.PATH, 5), edges()
        # It holds two of the three words, which `find` lists as context of the same note.
        # `decide` shows it as evidence of the dispute and adds no candidate of its own.
        for context, kinds in ((True, ["phrase", "same note"]), (False, ["phrase"])):
            with self.subTest(include_context=context):
                found = recall.find(served(bodies[0]), "overnight kiln watch", include_context=context)
                answer = self.ask(*bodies, query="overnight kiln watch", include_context=context)
                self.assertEqual(answer["candidates"], found["candidates"])
                self.assertEqual([c["reason"]["kind"] for c in answer["candidates"]], kinds)
                doubt, = answer["first_choice"]["doubts"]
                self.assertEqual(doubt["disputed_by"], [contra["loc"]])

    def test_a_pointer_placed_by_the_links_of_another_candidate_is_no_dispute_here(self):
        mark = "aaaaaaaaaaaa"
        first = observation(self.PATH, 4, mark, "Overnight kiln watch")
        twin = observation("q/rules.md", 4, mark, "Overnight kiln watch")
        contra = observation(
            "r/review.md", 5, "bbbbbbbbbbbb", "Daytime kiln watch", category="contradiction",
            pointers=[{"type": "contradicts", "target": "T", "line_id": mark, "resolved": True}])
        at_twin = {"kind": "relation", "name": "contradicts", "depth": 1,
                   "by": {"actor": "person:noa", "kind": "human"},
                   "from": contra["loc"], "to": twin["loc"]}
        hits = scan(first, twin, contra)
        pages = plain_page(self.PATH, 4), plain_page("q/rules.md", 4)
        # The links of the first say nothing. Two lines share the id, so the links of the
        # pointing note are read, and they show where its pointer goes. So do those of the
        # twin, read for the same question, and each of the two is enough.
        for name, of_twin, of_review in (("both", at_twin, at_twin), ("the twin", at_twin, None),
                                         ("the pointing note", None, at_twin)):
            with self.subTest(placed_by=name):
                answer = self.ask(hits, pages[0], edges(), pages[1],
                                  edges(*[of_twin] if of_twin else []),
                                  edges(*[of_review] if of_review else []), query="overnight")
                self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], ["tied"])
                self.assertEqual(self.search.calls, 6)
        # A twin that has not started is a line with this id all the same.
        coming = observation("q/rules.md", 4, mark, "Overnight kiln watch", valid={"from": "2099-01-01"})
        answer = self.ask(scan(first, coming, contra), pages[0], edges(), edges(at_twin),
                          query="overnight")
        self.assertEqual((answer["outcome"], answer["first_choice"]["doubts"]), ("found", []))
        # A scan of one directory holds neither the twin nor its note. The links of the
        # pointing note still say that its pointer goes there.
        near = observation("p/review.md", 5, "bbbbbbbbbbbb", "Daytime kiln watch",
                           category="contradiction", pointers=contra["line"]["pointers"])
        away = edges(dict(at_twin, **{"from": near["loc"]}))
        answer = self.ask(scan(near, first), pages[0], edges(), away, query="overnight", project="p")
        self.assertEqual((answer["outcome"], answer["first_choice"]["doubts"]), ("found", []))
        # Control: nothing places the pointer, so it may mean either line and is shown.
        answer = self.ask(hits, pages[0], edges(), pages[1], edges(), edges(),
                          plain_page("r/review.md", 5), query="overnight")
        self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], ["tied", "disputed"])
        self.assertIn("another line may share this id",
                      answer["first_choice"]["doubts"][1]["dispute_evidence"][0]["unchecked"])

    def test_a_dispute_is_unchecked_only_where_its_own_note_cannot_be_judged(self):
        target = observation(self.PATH, 4, "aaaaaaaaaaaa", "Overnight kiln watch")
        contra = observation(
            "r/review.md", 5, "bbbbbbbbbbbb", "Daytime kiln watch", category="contradiction",
            pointers=[{"type": "contradicts", "target": "T", "line_id": "aaaaaaaaaaaa",
                       "resolved": True}])
        edge = {"kind": "relation", "name": "contradicts", "depth": 1,
                "by": {"actor": "person:noa", "kind": "human"},
                "from": contra["loc"], "to": target["loc"]}
        before = scan(target, contra), plain_page(self.PATH, 4), edges(edge)
        review = plain_page("r/review.md", 5)
        # Control: the note of the contradiction stands, and the dispute is plain.
        answer = self.ask(*before, review, edges(edge), query="overnight")
        self.assertEqual(answer["first_choice"]["doubts"][0]["dispute_evidence"],
                         [{"loc": contra["loc"], "text": "Daytime kiln watch"}])
        # Its frontmatter is not plain keys: this one note cannot be judged. The dispute
        # stays, says so, and the first answer stays too.
        answer = self.ask(*before, page("r/review.md", "---\n{status: archived}\n---\n\n\n", [1, 5]),
                          query="overnight")
        self.assertEqual(answer["outcome"], "found")
        self.assertIn("not a plain mapping key",
                      answer["first_choice"]["doubts"][0]["dispute_evidence"][0]["unchecked"])
        # Three contradictions in that note are three unchecked disputes, and the note
        # is read once for all of them.
        more = [observation("r/review.md", n, f"{n:012x}", f"Daytime kiln watch {n}",
                            category="contradiction", pointers=contra["line"]["pointers"])
                for n in (5, 6, 7)]
        three = edges(*[dict(edge, **{"from": hit["loc"]}) for hit in more])
        with patch.object(recall, "MAX_LOOKS", 3):
            answer = self.ask(scan(target, *more), plain_page(self.PATH, 4), three,
                              page("r/review.md", "---\n{status: archived}\n---\n" + "\n" * 4, [1, 7]),
                              query="overnight")
        self.assertEqual(answer["outcome"], "found")
        self.assertEqual([("unchecked" in e, spot(e)) for e in
                          answer["first_choice"]["doubts"][0]["dispute_evidence"]],
                         [(True, f"r/review.md:{n}") for n in (5, 6, 7)])
        # Frontmatter that goes on past the lines one question may read is a limit, as
        # the limit of calls is.
        long = [page("r/review.md", "---\n" + "k: v\n" * 19 if n == 1 else "k: v\n" * 20, [n, n + 19])
                for n in (1, 21, 41, 61, 81)]
        answer = self.ask(*before, *long, query="overnight")
        self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
        self.assertIn("frontmatter longer than the lines", answer["first_choice"]["missing"])
        # The reading itself fails there: no calls left, or the note changed. That is an
        # unfinished reading of the question, and no doubt beside a first answer.
        with patch.object(recall, "MAX_LOOKS", 2):
            answer = self.ask(*before, review, edges(edge), query="overnight")
        self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
        self.assertIn("more notes to check", answer["first_choice"]["missing"])
        changed = dict(review, loc=dict(review["loc"], checksum="sha256:" + "b" * 64))
        answer = self.ask(*before, changed, query="overnight")
        self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
        self.assertIn("a note changed", answer["first_choice"]["missing"])

    def test_an_alias_with_a_replacement_that_is_not_shown_as_started_is_not_a_no(self):
        rule = observation(self.PATH, 4, "aaaaaaaaaaaa", "Crate dwell limit is two days")
        words = observation("p/words.md", 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        newer = observation("p/words.md", 6, "cccccccccccc", 'Alias: "bin" = "crate"', "supersedes")
        away = dict(newer["loc"], note="q/new.md")
        pages = plain_page("p/words.md", 6), edges(), plain_page(self.PATH, 4), edges()
        # Control: the alias stands, and the line is found through it.
        answer = self.ask(scan(rule, words), *pages, query="tote dwell limit", project="p")
        self.assertEqual((answer["outcome"], answer["first"]["reason"]["kind"]),
                         ("found", "recorded alias"))
        # Control: a line of the scan that has started replaced it. That is a no.
        answer = self.ask(scan(rule, replaced(words, newer["loc"]), newer),
                          query="tote dwell limit", project="p")
        self.assertEqual((answer["outcome"], answer["candidates"]), ("nothing_found", []))
        # The line that replaces it is outside this scan, or has no date. `find` reads the
        # alias as replaced. `decide` says that it does not know, and lists the line.
        undated = observation("p/words.md", 6, "cccccccccccc", 'Alias: "bin" = "crate"', "supersedes")
        del undated["line"]["written"]
        for name, hits in (("outside the scan", scan(rule, replaced(words, away))),
                           ("without a date", scan(rule, replaced(words, undated["loc"]), undated))):
            with self.subTest(replacement=name):
                self.assertEqual(recall.find(served(hits, project="p"), "tote dwell limit")["candidates"], [])
                answer = self.ask(hits, *pages, query="tote dwell limit", project="p")
                self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
                self.assertIn("an alias that this question may match through",
                              answer["first_choice"]["missing"])
                self.assertEqual([(spot(c), c["reason"]["kind"]) for c in answer["candidates"]],
                                 [(self.PATH + ":4", "recorded alias")])
                # A question that does not need the alias is answered as ever.
                answer = self.ask(hits, plain_page(self.PATH, 4), edges(),
                                  query="crate dwell limit", project="p")
                self.assertEqual((answer["outcome"], spot(answer["first"])), ("found", self.PATH + ":4"))

    def test_an_open_alias_counts_after_an_archived_twin_of_it_is_retired(self):
        rule = observation(self.PATH, 4, "aaaaaaaaaaaa", "Crate dwell limit is two days")
        shelved = observation("p/a.md", 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        open_ = observation("p/b.md", 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        away = dict(open_["loc"], note="q/new.md", lines=[6, 6], line_id="cccccccccccc")
        archived = page("p/a.md", "---\nstatus: archived\n---\n\n\n", [1, 5])
        hits = scan(shelved, replaced(open_, away), rule)
        # `find` matches through the archived declaration. Without it nothing matches,
        # unless the other declaration still holds, and that is not shown.
        answer = self.ask(hits, archived, plain_page("p/b.md", 5), edges(),
                          plain_page(self.PATH, 4), edges(), query="tote dwell limit", project="p")
        self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
        self.assertIn("an alias that this question may match through",
                      answer["first_choice"]["missing"])
        self.assertEqual([spot(c) for c in answer["candidates"]], [self.PATH + ":4"])
        # Control: with no second declaration the archived one is retired, and that is a no.
        answer = self.ask(scan(shelved, rule), archived, query="tote dwell limit", project="p")
        self.assertEqual((answer["outcome"], [spot(c) for c in answer["ruled_out"]]),
                         ("nothing_found", [self.PATH + ":4"]))

    def test_an_open_alias_that_leads_to_a_broken_chain_is_not_a_no(self):
        words = observation("p/words.md", 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        rule = observation(self.PATH, 4, "aaaaaaaaaaaa", "Crate storage is limited")
        away = {"vault": "org", "note": "q/new.md", "lines": [6, 6], "line_id": "cccccccccccc",
                "checksum": CHK}
        hits = scan(replaced(rule, dict(away, lines=[7, 7])), replaced(words, away))
        self.assertEqual(recall.find(served(hits, project="p"), "tote"),
                         {"current_answer": None, "ambiguous": False, "candidates": []})
        answer = self.ask(hits, query="tote", project="p")
        self.assertEqual((answer["outcome"], answer["candidates"]), ("incomplete", []))
        self.assertIn("a replacement chain", answer["first_choice"]["missing"])
        self.assertEqual(self.search.calls, 1)

    def test_an_open_alias_that_cannot_change_the_five_changes_nothing(self):
        five = [observation(self.PATH, n, f"{n:012x}", f"Tote dwell limit is {n} days") for n in range(4, 9)]
        sixth = observation("p/zone.md", 4, "aaaaaaaaaaaa", "Crate dwell limit is two days")
        words = observation("p/words.md", 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        away = dict(words["loc"], note="q/new.md", lines=[6, 6], line_id="cccccccccccc")
        answer = self.ask(scan(*five, replaced(words, away), sixth), plain_page(self.PATH, 8), edges(),
                          query="tote dwell limit", project="p")
        self.assertEqual((answer["outcome"], [spot(c) for c in answer["candidates"]]),
                         ("found", [f"{self.PATH}:{n}" for n in range(4, 9)]))
        self.assertEqual(self.search.calls, 3)

    def test_an_open_alias_in_a_note_out_of_force_opens_nothing(self):
        live = observation("p/a.md", 4, "aaaaaaaaaaaa", "Tote storage is permitted")
        gone = observation("p/b.md", 4, "bbbbbbbbbbbb", "Tote storage was forbidden")
        words = observation("p/b.md", 5, "cccccccccccc", 'Alias: "tote" = "crate"', "fact")
        limit = observation("p/c.md", 4, "dddddddddddd", "Crate storage is limited")
        away = {"vault": "org", "note": "q/new.md", "lines": [6, 6], "line_id": "eeeeeeeeeeee",
                "checksum": CHK}
        hits = scan(live, gone, replaced(words, away), replaced(limit, dict(away, lines=[7, 7])))
        # The alias is declared in an archived note, so it cannot lead anywhere, also not
        # to the line whose own replacement lies outside the scan.
        answer = self.ask(hits, plain_page("p/a.md", 4), edges(),
                          page("p/b.md", "---\nstatus: archived\n---\n\n\n", [1, 5]),
                          query="tote", project="p")
        self.assertEqual(answer["outcome"], "found")
        self.assertEqual((spot(answer["first"]), self.search.calls), ("p/a.md:4", 4))
        self.assertEqual([spot(c) for c in answer["ruled_out"]], ["p/b.md:4"])
        # Control: the same declaration in a note that stands is an unfinished reading.
        answer = self.ask(hits, plain_page("p/a.md", 4), edges(), plain_page("p/b.md", 5), edges(),
                          query="tote", project="p")
        self.assertEqual((answer["outcome"], [spot(c) for c in answer["candidates"]]),
                         ("incomplete", ["p/a.md:4", "p/b.md:4"]))

    def test_two_open_aliases_can_name_either_project_or_neither(self):
        five = [observation("p/a/rules.md", n, f"{n:012x}", f"Red blue tote limit {n}")
                for n in range(4, 9)]
        hits = list(five)
        for colour in ("red", "blue"):
            path = f"p/{colour}/rules.md"
            words = observation(path, 4, "aaaaaaaaaaaa", 'Alias: "tote" = "crate"', "fact")
            away = dict(words["loc"], note=f"q/{colour}.md", line_id="bbbbbbbbbbbb")
            hits.extend([replaced(words, away),
                         observation(path, 5, "cccccccccccc", "Red blue crate storage")])
        question = "red blue tote"
        first = plain_page("p/a/rules.md", 8), edges()
        # Both aliases together name two projects, just as inconclusive as neither.
        # Either alone can move its own match to the front.
        pages = [body for colour in ("blue", "red")
                 for body in (plain_page(f"p/{colour}/rules.md", 5), edges())]
        answer = self.ask(scan(*sorted(hits, key=spot)), *first, *pages, query=question, project="p")
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertIn("an alias", answer["first_choice"]["missing"])
        self.assertIsNone(answer["first"])
        self.assertEqual([spot(c) for c in answer["candidates"]], [spot(c) for c in five])

    def test_an_unfinished_reading_keeps_a_retired_alias_out(self):
        a = observation("p/a.md", 4, "aaaaaaaaaaaa", "Crate storage is permitted")
        b = observation("p/b.md", 4, "bbbbbbbbbbbb", "Bin storage is permitted")
        gone = observation("p/old.md", 4, "cccccccccccc", 'Alias: "tote" = "crate"', "fact")
        live = observation("p/words.md", 4, "dddddddddddd", 'Alias: "tote" = "bin"', "fact")
        archived = page("p/old.md", "---\nstatus: archived\n---\n\n", [1, 4])
        unreadable = page("p/b.md", "---\n{status: archived}\n---\n\n", [1, 4])
        answer = self.ask(scan(a, b, gone, live), archived, plain_page("p/words.md", 4),
                          edges(), unreadable, query="tote")
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertEqual([spot(c) for c in answer["candidates"]], ["p/b.md:4"])
        self.assertEqual([(spot(c), c["ruled_out"]["by"]) for c in answer["ruled_out"]],
                         [("p/a.md:4", "alias status")])
        # A surviving declaration supports the same match independently.
        twin = dict(gone, loc=dict(gone["loc"], note="p/words.md", lines=[5, 5]))
        twin["line"] = dict(twin["line"], loc=twin["loc"])
        answer = self.ask(scan(a, b, gone, live, twin), archived, plain_page("p/words.md", 5),
                          edges(), plain_page("p/a.md", 4), edges(), unreadable, query="tote")
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertEqual(answer["ruled_out"], [])
        self.assertEqual(answer["candidates"][0]["reason"]["source"], twin["loc"])

    def test_a_draft_seen_as_a_replacement_stays_out_when_reading_stops(self):
        hits = [observation(f"p/{name}.md", 4, name * 12, "Thin firebrick") for name in "abc"]
        edge = {"kind": "relation", "name": "supersedes", "depth": 1,
                "from": {"vault": "org", "note": "p/c.md", "checksum": CHK, "lines": [8, 8]},
                "to": {"vault": "org", "note": "p/a.md", "checksum": CHK}}
        answer = self.ask(scan(*hits), plain_page("p/a.md", 4), edges(edge),
                          page("p/c.md", "---\ntype: draft\n---\n\n", [1, 4]),
                          page("p/b.md", "---\n{status: archived}\n---\n\n", [1, 4]))
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertEqual([spot(c) for c in answer["candidates"]], ["p/a.md:4", "p/b.md:4"])
        self.assertEqual([(spot(c), c["ruled_out"]["says"]) for c in answer["ruled_out"]],
                         [("p/c.md:4", "type: draft")])

    def test_ended_pointers_need_no_links_even_in_a_narrowed_scan(self):
        pointers = [{"type": "contradicts", "target": "T", "line_id": "aaaaaaaaaaaa",
                     "resolved": True}]
        old = [observation(f"p/{n}.md", 4, f"{n:012x}", "Nobody agreed", "contradiction",
                           pointers, valid={"from": "2026-11-03", "to": "2026-11-04"}) for n in range(15)]
        new = observation("p/new.md", 5, "bbbbbbbbbbbb", "Agreed")
        gone = observation("p/old.md", 4, "cccccccccccc", "No", "contradiction", pointers)
        answer = self.ask(scan(*sorted(old, key=spot), new, replaced(gone, new["loc"]), self.line),
                          plain_page(self.PATH, 13), edges(), *([edges()] * 15), project="p")
        self.assertEqual(answer["outcome"], "found")
        self.assertEqual((answer["first_choice"]["doubts"], self.search.calls), ([], 3))

    def test_one_alias_budget_for_ordinary_and_open_declarations(self):
        ordinary = [observation("p/v.md", n, f"{n:012x}", f'Alias: "bag{n}" = "box{n}"', "fact")
                    for n in range(4, 36)]
        words = observation("p/words.md", 4, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"', "fact")
        away = dict(words["loc"], note="q/new.md", line_id="cccccccccccc")
        rule = observation(self.PATH, 4, "aaaaaaaaaaaa", "Crate storage")
        archived = page("p/words.md", "---\nstatus: archived\n---\n\n", [1, 4])
        # An empty result can still cost a read to rule out an open alias.
        answer = self.ask(scan(rule, *ordinary[:-1], replaced(words, away)), archived,
                          query="tote", project="p")
        self.assertEqual((answer["outcome"], self.search.calls), ("nothing_found", 2))
        answer = self.ask(scan(rule, *ordinary, replaced(words, away)), archived,
                          query="tote", project="p")
        self.assertEqual((answer["outcome"], self.search.calls), ("incomplete", 1))
        self.assertIn("more aliases", answer["first_choice"]["missing"])

    def test_an_unfinished_reading_keeps_what_was_ruled_out_before_it_stopped(self):
        old = observation("p/a.md", 4, "aaaaaaaaaaaa", "Kiln shelves use thin firebrick")
        beside = observation("p/a.md", 5, "cccccccccccc", "Thin slabs crack")
        new = observation("p/b.md", 4, "bbbbbbbbbbbb", "Kiln shelves use thin firebrick tiles")
        also = observation("p/b.md", 5, "dddddddddddd", "Thin tiles crack")
        hits = scan(old, beside, new, also)
        pages = (page("p/a.md", "---\nstatus: archived\n---\n\n\n", [1, 5]),
                 page("p/b.md", "---\n{status: archived}\n---\n\n\n", [1, 5]))
        self.assertEqual([spot(c) for c in recall.find(served(hits), "thin firebrick")["candidates"]],
                         ["p/a.md:4", "p/b.md:4", "p/a.md:5", "p/b.md:5"])
        # Context of the note that was ruled out is not listed, as in a finished reading.
        answer = self.ask(hits, *pages)
        self.assertEqual([spot(c) for c in answer["candidates"]], ["p/b.md:4", "p/b.md:5"])
        self.assertEqual([spot(c) for c in answer["ruled_out"]], ["p/a.md:4"])
        # Without context, an unfinished reading lists none either.
        answer = self.ask(hits, *pages, include_context=False)
        self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
        self.assertEqual([spot(c) for c in answer["candidates"]], ["p/b.md:4"])
        self.assertEqual(answer["competing"], answer["candidates"])
        self.assertFalse(answer["ambiguous"])
        self.assertEqual([(spot(c), c["ruled_out"]["says"]) for c in answer["ruled_out"]],
                         [("p/a.md:4", "status: archived")])

    def test_a_contradiction_that_reads_as_an_alias_ends_like_any_other(self):
        target = observation(self.PATH, 4, "aaaaaaaaaaaa", "Overnight kiln watch")
        pointers = [{"type": "contradicts", "target": "T", "line_id": "aaaaaaaaaaaa", "resolved": True}]
        for name, valid, doubts in (("ended", {"from": "2020", "to": "2021"}, []),
                                    ("in force", {"from": "2020"}, ["disputed"])):
            with self.subTest(contradiction=name):
                contra = observation(self.PATH, 5, "bbbbbbbbbbbb", 'Alias: "tote" = "crate"',
                                     category="contradiction", pointers=pointers, valid=valid)
                edge = {"kind": "relation", "name": "contradicts", "depth": 1,
                        "by": {"actor": "person:noa", "kind": "human"},
                        "from": contra["loc"], "to": target["loc"]}
                answer = self.ask(scan(target, contra), plain_page(self.PATH, 5), edges(edge),
                                  query="overnight")
                self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], doubts)
                for doubt in answer["first_choice"]["doubts"]:
                    self.assertEqual(doubt["dispute_evidence"],
                                     [{"loc": contra["loc"], "text": 'Alias: "tote" = "crate"'}])

    def test_a_replacement_that_names_no_line_is_no_scan(self):
        old = observation(self.PATH, 4, "aaaaaaaaaaaa", "Kiln temperature is 900")
        nowhere = {"vault": "org", "note": "p/new.md", "checksum": CHK}
        hits = scan(replaced(old, nowhere))
        self.assertEqual(recall.mcp.check(
            "search", {"scope": ["notes"], "query": ".", "mode": "regex", "limit": 50,
                       "verbosity": "detailed"}, True, hits), [])
        for ask in (recall.find, recall.decide):
            with self.subTest(ask=ask.__name__), self.assertRaisesRegex(
                    recall.Incomplete, "does not name its line"):
                ask(served(hits), "kiln temperature")
        # The comparison counts it as unfinished, with its cost, and goes on.
        with patch.object(compare, "Search", lambda server, project: served(hits)):
            for method in ("finder", "decide"):
                with self.assertRaises(recall.Incomplete) as raised:
                    compare.measure(None, "kiln temperature", None, method)
                self.assertEqual(raised.exception.cost[1], 1)

    def test_a_broken_chain_beside_a_candidate_is_an_unfinished_reading(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        exact = {"loc": loc, "text": ["Photo proof is mandatory"]}
        fork = {"loc": dict(loc, note="other/b.md"), "text": ["Kiln proof is free"],
                "superseded_by": [dict(loc, lines=[i, i]) for i in (2, 3)]}
        search = Mock()
        search.hits.return_value = [fork, exact]
        answer = recall.decide(search, "photo proof is mandatory")
        self.assertEqual((answer["outcome"], answer["first"], answer["incomplete"]),
                         ("incomplete", None, True))
        self.assertEqual([c["loc"] for c in answer["candidates"]], [loc])
        self.assertIn("replacement chain", answer["first_choice"]["explanation"])
        search.links.assert_not_called()
        # Even when a broken chain stops the reading before any note is checked,
        # the unchecked scan still respects the caller's choice of context.
        fragment = {"loc": dict(loc, lines=[4, 4]), "text": ["Photo proof expires"]}
        search.hits.return_value = [fork, exact, fragment]
        for context, expected in ((True, [loc, fragment["loc"]]), (False, [loc])):
            with self.subTest(include_context=context):
                answer = recall.decide(search, "photo proof is mandatory", include_context=context)
                self.assertEqual(answer["outcome"], "incomplete")
                self.assertEqual([c["loc"] for c in answer["candidates"]], expected)
        # Without any candidate there is nothing to list, as in `find`.
        search.hits.return_value = [dict(fork, text=["Photo proof is free"])]
        with self.assertRaises(recall.Incomplete):
            recall.decide(search, "photo proof free")
        for query in ("", "term " * 17):
            with self.assertRaises(ValueError):
                recall.decide(search, query)

    def test_what_changes_or_runs_out_during_a_question_is_an_unfinished_reading(self):
        self.line["loc"]["lines"] = self.line["line"]["loc"]["lines"] = [3, 3]
        hits, front = scan(self.line), plain_page(self.PATH)
        source = {"vault": "org", "note": "sources/s.md", "checksum": CHK}
        edge = {"kind": "relation", "name": "src", "depth": 1, "from": self.line["loc"], "to": source,
                "by": {"actor": "person:noa", "kind": "human"}}
        moved = dict(self.line["loc"], checksum="sha256:" + "b" * 64)
        # Control: each answer as it should be, and the pages of `links`.
        paged = [dict(edges(edge), more=True, cursor="next"), edges(edge)]
        answer = self.ask(hits, front, *paged)
        self.assertEqual((answer["outcome"], self.search.looks, self.search.calls), ("found", 3, 4))
        self.assertEqual(self.search.server.request.call_args.args[1]["arguments"]["cursor"], "next")
        for name, bodies in (
            ("a vault less in read", [dict(front, vaults=[])]),
            ("a vault more in links", [front, dict(edges(edge), vaults=["org", "person/x"])]),
            ("a note that changed", [front, edges(dict(edge, **{"from": moved}))]),
            ("a note outside the visible vaults", [front, edges(dict(edge, to=dict(source, vault="x")))]),
            ("an error", [front, {"error": {"code": "not_found", "message": "gone"}}]),
            ("a cut answer", [front, dict(edges(edge), cut=True)]),
            ("more links than a page", [front, edges(*[edge] * 51)]),
            ("the read of another note", [page("p/other.md", front["text"], [1, 3]), edges(edge)]),
            ("other lines than asked for", [page(self.PATH, front["text"], [2, 4]), edges(edge)]),
            ("text and span disagree", [page(self.PATH, front["text"], [1, 4]), edges(edge)]),
            ("more lines than asked for", [page(self.PATH, front["text"] + "x\n" * 18, [1, 21]),
                                           edges(edge)]),
            ("text without its lines", [page(self.PATH, front["text"]), edges(edge)]),
        ):
            with self.subTest(case=name):
                answer = self.ask(hits, *bodies)
                self.assertEqual((answer["outcome"], answer["first"]), ("incomplete", None))
                self.assertEqual([c["loc"] for c in answer["candidates"]], [self.line["loc"]])
                # The reading stops at the answer that is off: the read, or the links after it.
                self.assertEqual(self.search.server.request.call_count,
                                 3 if bodies[0] is front else 2)
        with patch.object(recall, "MAX_LOOKS", 2):
            answer = self.ask(hits, front, *paged)
        self.assertEqual(answer["outcome"], "incomplete")
        self.assertIn("more notes to check", answer["first_choice"]["missing"])
        self.assertEqual(self.search.calls, 3)
        with patch.object(recall, "MAX_BYTES", len(json.dumps(hits)) + 10):
            self.assertEqual(self.ask(hits, front, edges())["outcome"], "incomplete")
        # A `Search` is one question. A second one on it goes on counting, and when a
        # limit is reached that is an unfinished reading, or no scan at all.
        self.search = served(hits, front, edges(), hits, front, edges())
        with patch.object(recall, "MAX_LOOKS", 3):
            self.assertEqual(recall.decide(self.search, "thin firebrick")["outcome"], "found")
            again = recall.decide(self.search, "thin firebrick")
        self.assertEqual((again["outcome"], self.search.looks, self.search.calls), ("incomplete", 3, 5))
        self.search = served(hits, front, edges())
        with patch.object(recall, "MAX_CALLS", 3):
            self.assertEqual(recall.decide(self.search, "thin firebrick")["outcome"], "found")
            with self.assertRaisesRegex(recall.Incomplete, "more calls than one question"):
                recall.decide(self.search, "thin firebrick")
        self.assertEqual(self.search.server.request.call_count, 3)

    def test_a_line_that_still_matches_without_its_retired_alias_goes_behind(self):
        words = observation("p/words.md", 5, "111111111111", 'Alias: "BT" = "blue tin"', "fact")
        plain = observation(self.PATH, 4, "222222222222", "Big tub is stacked")
        both = observation(self.PATH, 5, "333333333333", "Blue tin is stacked")
        archived = page("p/words.md", "---\nstatus: archived\n---\n\n\n", [1, 5])
        # `find` puts the line with the alias first. Its initials match as well as the other's.
        search = served(scan(plain, both, words))
        self.assertEqual([c["reason"]["kind"] for c in recall.find(search, "BT stacked")["candidates"]],
                         ["recorded alias", "initials"])
        answer = self.ask(scan(plain, both, words), archived, plain_page(self.PATH, 5), edges(),
                          query="BT stacked")
        self.assertEqual([(c["loc"]["lines"], c["reason"]["kind"]) for c in answer["candidates"]],
                         [([4, 4], "initials"), ([5, 5], "initials")])
        self.assertEqual(answer["ruled_out"], [])
        self.assertEqual(answer["first_choice"]["reason"], "moved_up")
        self.assertEqual(answer["first_choice"]["passed_over"],
                         [{"loc": both["loc"], "by": "alias status"}])
        self.assertEqual([d["kind"] for d in answer["first_choice"]["doubts"]], ["tied"])

    def test_five_candidates_that_stand_and_the_rest_unread(self):
        hits = [observation(f"n{n}/rules.md", 3, f"{n:012x}", "Thin firebrick") for n in range(1, 9)]
        archived = page("n2/rules.md", "---\nstatus: archived\n---\n", [1, 3])
        bodies = [scan(*hits)]
        for n in range(1, 7):
            bodies += [archived] if n == 2 else [plain_page(f"n{n}/rules.md"), edges()]
        answer = self.ask(*bodies)
        self.assertEqual([c["loc"]["note"] for c in answer["candidates"]],
                         [f"n{n}/rules.md" for n in (1, 3, 4, 5, 6)])
        self.assertEqual([c["loc"]["note"] for c in answer["ruled_out"]], ["n2/rules.md"])
        self.assertEqual(self.search.calls, 12)
        tied, = answer["first_choice"]["doubts"]
        self.assertEqual(len(tied["with"]), 4)


class Gates(unittest.TestCase):
    def test_nothing_lost_is_checked_question_by_question(self):
        right = (True, True, False, False)
        wrong = (False, True, True, False)
        none = (False, False, False, False)
        groups = {(kind, method): [right, wrong, none] for kind in ("exact", "distractor")
                  for method in ("finder", "decide")}
        groups["unavailable", "finder"] = groups["unavailable", "decide"] = [none, (False,) * 3 + (True,)]
        self.assertTrue(compare.nothing_lost(groups))
        self.assertTrue(compare.nothing_lost({**groups, ("distractor", "decide"): [right, right, right]}))
        self.assertTrue(compare.nothing_lost({**groups, ("unavailable", "decide"): [none, none]}))
        for key, rows in [
            (("exact", "decide"), [none, right, none]),   # One gained, one lost.
            (("distractor", "decide"), [wrong, wrong, none]),
            (("distractor", "decide"), [right, (False, False, True, False), none]),
            (("distractor", "decide"), [right, wrong, wrong]),
            (("unavailable", "decide"), [(False,) * 3 + (True,), none]),
        ]:
            with self.subTest(key=key, rows=rows):
                self.assertFalse(compare.nothing_lost({**groups, key: rows}))

    def test_exit_codes(self):
        row = (True, True, False, False, False, 1, 1, 1.0, False, False, False)
        bad = (False, True, True, False, False, 1, 1, 1.0, False, False, False)
        miss = (False, False, False, False, True, 1, 1, 1.0, False, False, False)
        groups = {(kind, method): [row] for kind in ("exact", "acronym", "rename", "synonym")
                  for method in compare.METHODS}
        groups["rename", "words"], groups["synonym", "words"] = [bad], [miss]

        def run(*args, changed=()):
            with (patch.object(compare, "compare", return_value={**groups, **dict(changed)}) as called,
                  contextlib.redirect_stdout(io.StringIO()) as printed):
                code = compare.main(["--binary", "x", *args])
            return code, printed.getvalue(), called.call_args.args

        # `decide` did no better than `finder` here, which is no loss and no gain.
        code, printed, args = run("--enforce-gates")
        self.assertEqual(code, 1)
        self.assertIn("Nothing lost gate PASS", printed)
        self.assertIn("Fewer wrong gate (0 wrong first or false positive, finder 0) FAIL", printed)
        self.assertEqual(run()[0], 0)
        # A warning changes neither a wrong first answer nor a false positive on a tie.
        # Use synthetic rows here, never another run of the independent holdout.
        fp = (False, False, False, True, False, 1, 1, 1.0, False, False, False)
        unchanged = {("tied", method): [fp] for method in compare.METHODS}
        unchanged["rename", "finder"] = [bad]
        unchanged["rename", "decide"] = [bad[:-1] + (True,)]
        code, printed, _ = run("--enforce-gates", "--set", "d", changed=unchanged)
        self.assertEqual(code, 1)
        self.assertIn("Fewer wrong gate (2 wrong first or false positive, finder 2) FAIL", printed)
        fewer = {("rename", "finder"): [bad]}
        code, printed, args = run("--enforce-gates", "--second", changed=fewer)
        self.assertEqual((code, args), (0, ("x", False, False, compare.SECOND, None)))
        self.assertIn("finder 1) PASS", printed)
        code, printed, args = run("--enforce-gates", "--set", "d", "--as", "agent:a",
                                  "--for", "person:b", "--for", "team:c",
                                  changed={**fewer, ("exact", "decide"): [bad]})
        self.assertEqual((code, args), (1, ("x", False, False, Path("d"), [
            "--as", "agent:a", "--for", "person:b", "--for", "team:c"])))
        self.assertIn("Nothing lost gate FAIL", printed)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            compare.main(["--binary", "x", "--second", "--holdout"])

    def test_a_set_names_its_own_reader_and_an_unfinished_reading_is_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "exograph.toml").write_text(
                '[people.a]\n[agents.b]\nkind = "ai"\nowner = "person:a"\n', encoding="utf-8")
            self.assertEqual(compare.reader_of(root), ["--as", "agent:b", "--for", "person:a"])
            with (root / "exograph.toml").open("a", encoding="utf-8") as config:
                config.write('[agents.c]\nkind = "ai"\nowner = "person:a"\n')
            with self.assertRaisesRegex(RuntimeError, "--as and --for"):
                compare.reader_of(root)
            (root / "cases.tsv").write_text(
                "class\tproject\tquery\tline\nexact\tp\tq\t3\nexact\t-\tq\t-\n", encoding="utf-8")
            self.assertEqual(list(compare.read_cases(root / "cases.tsv")),
                             [("exact", "q", "p", ("org", "p/rules.md", 3)), ("exact", "q", None, None)])
            (root / "cases.tsv").write_text(
                "class\tproject\tnote\tquery\tline\nrename\t-\ta/b.md\tq r\t7\n", encoding="utf-8")
            self.assertEqual(list(compare.read_cases(root / "cases.tsv")),
                             [("rename", "q r", None, ("org", "a/b.md", 7))])
            # Only `org` is scored, so a set cannot pin a line of another vault.
            (root / "cases.tsv").write_text(
                "class\tvault\tproject\tnote\tquery\tline\nrename\tperson/a\t-\ta/b.md\tq r\t7\n",
                encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "no column `vault`"):
                list(compare.read_cases(root / "cases.tsv"))
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        fork = {"loc": dict(loc, note="other/b.md"), "text": ["Kiln proof is free"],
                "superseded_by": [dict(loc, lines=[i, i]) for i in (2, 3)]}
        search = Mock(size=7, calls=1)
        search.hits.return_value = [fork, {"loc": loc, "text": ["Photo proof"]}]
        with patch.object(compare, "Search", return_value=search):
            # The unchecked candidates of an unfinished reading are not scored.
            self.assertEqual(recall.decide(search, "photo proof")["candidates"][0]["loc"], loc)
            locs, size, calls, _, first, state = compare.measure(Mock(), "photo proof", None, "decide")
            self.assertEqual((locs, size, calls, first, state),
                             ([], 7, 1, None, {"incomplete": True, "doubtful": False}))
            # The other methods raise, and the exception says what the question cost.
            for method, failure in (("finder", None), ("words", recall.Incomplete("cut"))):
                search.hits.side_effect = failure
                with self.assertRaises(recall.Incomplete) as raised:
                    compare.measure(Mock(), "photo proof", None, method)
                self.assertEqual(raised.exception.cost[:2], (7, 1))
                self.assertGreater(raised.exception.cost[2], 0)

    def test_nothing_lost_protects_an_independent_match_beside_a_broken_path(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": CHK}
        fork = {"loc": dict(loc, note="b.md"), "text": ["Photo choice"],
                "superseded_by": [dict(loc, lines=[i, i]) for i in (3, 4)]}
        search = Mock(size=7, calls=1)
        search.hits.return_value = [fork, {"loc": loc, "text": ["Photo proof"]},
                                    {"loc": dict(loc, lines=[2, 2]), "text": ["Photo proof too"]}]
        for line in (1, 2, 3):
            cases = [("distractor", "photo proof", None, ("org", "a.md", line))]
            with (patch.object(compare, "corpus") as corpus, patch.object(compare, "session"),
                  patch.object(compare, "Search", return_value=search)):
                corpus.return_value.__enter__.return_value = (Path("."), [], cases)
                groups = compare.compare("x")
            for method in ("finder", "decide"):
                row, = groups["distractor", method]
                self.assertEqual((row[:2], row[8]), ((False, False), True))
            self.assertEqual(compare.nothing_lost(groups), line == 3)

    def test_an_unfinished_reading_is_no_gain_and_keeps_its_cost(self):
        right = (True, True, False, False, False, 5, 1, 1.0, False, False, False)
        wrong = (False, True, True, False, False, 5, 1, 1.0, False, False, False)
        unread = (False, False, False, False, True, 9, 3, 1.0, True, False, False)
        groups = {(kind, method): [right] for kind in ("exact", "acronym", "synonym", "distractor")
                  for method in compare.METHODS}
        groups["synonym", "words"] = [(False,) * 4 + (True, 5, 1, 1.0, False, False, False)]
        groups["distractor", "words"] = groups["distractor", "finder"] = [wrong]

        def gates(**changed):
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                ok = compare.report({**groups, **{("distractor", k): v for k, v in changed.items()}})
            return ok, [line for line in printed.getvalue().splitlines() if " gate" in line]

        self.assertEqual(gates(), (True, [
            "Recall gate PASS", "Nothing lost gate PASS",
            "Exact and acronym gate (exact 1/1, acronym 1/1 right first) PASS",
            "Fewer wrong gate (0 wrong first or false positive, finder 1) PASS"]))
        # A wrong first answer that became an unfinished reading is not one wrong answer
        # fewer, and the line that left the first five is lost.
        self.assertEqual(gates(decide=[unread]), (False, [
            "Recall gate PASS", "Nothing lost gate FAIL",
            "Exact and acronym gate (exact 1/1, acronym 1/1 right first) PASS",
            "Fewer wrong gate (1 wrong first or false positive, finder 1) FAIL"]))
        self.assertEqual(compare.still_wrong({**groups, ("distractor", "decide"): [unread]}), (1, 1))
        # An exact question that is not right first fails its gate, whatever `finder` did.
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            ok = compare.report({**groups, ("exact", "finder"): [wrong], ("exact", "decide"): [wrong]})
        self.assertFalse(ok)
        self.assertIn("Exact and acronym gate (exact 0/1, acronym 1/1 right first) FAIL",
                      printed.getvalue())
        # A set without acronym questions shows nothing of them, and fails too. (Without
        # exact ones the Recall gate has nothing to read.)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            ok = compare.report({key: rows for key, rows in groups.items() if key[0] != "acronym"})
        self.assertFalse(ok)
        self.assertIn("Exact and acronym gate (exact 1/1, acronym 0/0 right first) FAIL",
                      printed.getvalue())

    def test_the_used_up_holdout_is_not_scored_with_decide(self):
        self.assertEqual(compare.methods_of(), ("literal", "words", "finder", "decide"))
        self.assertEqual(compare.methods_of(with_874=True)[-2:], ("decide", "#874"))
        self.assertEqual(compare.methods_of(holdout=True), ("literal", "words", "finder"))
        self.assertEqual(compare.methods_of(True, True), ("literal", "words", "finder", "#874"))
        row = (True, True, False, False, False, 5, 1, 1.0, False, False, False)
        miss = (False, False, False, False, True, 5, 1, 1.0, False, False, False)
        groups = {(kind, method): [row] for kind in ("exact", "synonym")
                  for method in compare.methods_of(holdout=True)}
        groups["synonym", "words"] = [miss]
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertTrue(compare.report(groups))
        self.assertEqual([line for line in printed.getvalue().splitlines() if " gate" in line],
                         ["Recall gate PASS"])
        seen = []

        def measured(server, question, project, method):
            seen.append(method)
            unfinished = recall.Incomplete("cut")
            unfinished.cost = 9, 3, 2.0
            raise unfinished

        with (patch.object(compare, "corpus") as corpus, patch.object(compare, "session"),
              patch.object(compare, "measure", measured),
              patch.dict(sys.modules, {"paraphrase": Mock()})):
            corpus.return_value.__enter__.return_value = (Path("."), [], [("exact", "q", None, None)])
            groups = compare.compare("x", holdout=True)
        self.assertEqual(seen, ["literal", "words", "finder"])
        # A question that was not finished keeps the bytes, calls and time it took.
        self.assertEqual(groups["exact", "finder"],
                         [(False, False, False, False, True, 9, 3, 2.0, True, False, False, False, False)])

    def test_a_place_in_another_vault_stops_the_run(self):
        org = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": CHK}
        private = dict(org, vault="person/teo")
        line = {"loc": org, "text": "x", "reason": {"kind": "phrase", "source": org}}
        choice = {"reason": "kept", "doubtful": False, "doubts": [], "passed_over": []}
        found = {"outcome": "found", "first": line, "first_choice": choice, "candidates": [line],
                 "competing": [], "ruled_out": []}
        unfinished = dict(found, outcome="incomplete", first=None, incomplete=True)
        search = Mock(size=1, calls=1)

        def measured(method, answer=None, hits=()):
            search.hits.return_value = list(hits)
            with (patch.object(compare, "Search", return_value=search),
                  patch.object(compare, "decide", return_value=answer),
                  patch.object(compare, "find", return_value=answer)):
                return compare.measure(Mock(), "q", None, method)

        # Control: the same answers with places in `org` are measured.
        self.assertEqual(measured("decide", found)[0], [org])
        self.assertEqual(measured("decide", unfinished)[0], [])
        self.assertEqual(measured("finder", {"candidates": [line]})[0], [org])
        self.assertEqual(measured("words", hits=[{"loc": org}])[0], [org])
        other = dict(line, loc=private)
        for name, method, answer in (
            ("the first", "decide", dict(found, first=other)),
            ("a candidate", "decide", dict(found, candidates=[line, other])),
            # Also where no line is scored: an unfinished reading, and what only explains.
            ("an unchecked candidate", "decide", dict(unfinished, candidates=[other])),
            ("a line that is ruled out", "decide", dict(found, ruled_out=[other])),
            ("the place of a dispute", "decide", dict(found, first_choice=dict(
                choice, doubts=[{"kind": "disputed", "disputed_by": [private]}]))),
            ("a candidate of the finder", "finder", {"candidates": [other]}),
            ("one of its unfinished answer", "finder", {"candidates": [other], "incomplete": True}),
        ):
            with self.subTest(private=name), self.assertRaisesRegex(
                    RuntimeError, "unexpected private result"):
                measured(method, answer)
        with self.assertRaisesRegex(RuntimeError, "unexpected private result"):
            measured("words", hits=[{"loc": org}, {"loc": private}])

if __name__ == "__main__":
    unittest.main()
