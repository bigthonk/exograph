"""Integration and boundary tests. Set EXOGRAPH to the portable binary."""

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
                self.assertFalse(answer["missing_data"])
                if kind == "unavailable":
                    self.assertEqual(answer["decision"], "abstain")
                    self.assertEqual(answer["outcome"], "no_match")
                    self.assertIsNone(answer["first"])
                    self.assertEqual(answer["competing"], [])
                    self.assertEqual(answer["candidates"], [])
                    self.assertFalse(answer["ambiguous"])
                    continue
                if kind == "distractor" and query == "photo proof refunds":
                    self.assertEqual(answer["decision"], "abstain")
                    self.assertEqual(answer["outcome"], "abstained")
                    self.assertEqual(answer["first_choice"]["reason"], "tied_evidence")
                    self.assertIsNone(answer["first"])
                    self.assertTrue(answer["ambiguous"])
                    places = [(c["loc"]["vault"], c["loc"]["note"], c["loc"]["lines"][0])
                              for c in answer["competing"]]
                    self.assertIn(pin, places)
                    self.assertEqual(answer["competing"], answer["candidates"])
                    continue
                self.assertEqual(answer["decision"], "select")
                self.assertEqual(answer["outcome"], "selected")
                candidate = answer["first"]
                self.assertIsNotNone(candidate)
                loc = candidate["loc"]
                self.assertEqual((loc["vault"], loc["note"], loc["lines"][0]), pin)
                self.assertRegex(loc["line_id"], "^[0-9a-f]{12}$")
                self.assertRegex(loc["checksum"], "^sha256:[0-9a-f]{64}$")
                self.assertEqual(answer["candidates"][0], candidate)
                self.assertEqual(answer["candidates"][1:], answer["competing"])
                if kind == "distractor" or (kind == "rename" and project == "cedar"):
                    self.assertTrue(answer["ambiguous"])
                    self.assertTrue(answer["competing"])
                    self.assertTrue(answer["first_choice"]["beat_competing_on"])
                else:
                    self.assertFalse(answer["ambiguous"])
                    self.assertEqual(answer["competing"], [])
                if kind == "rename" and project == "slate":
                    self.assertEqual(candidate["reason"]["kind"], "replacement")
                    self.assertEqual(candidate["reason"]["source"], candidate["replaces"][0])
                    self.assertEqual([x["lines"][0] for x in candidate["replaces"]], [12, 13])
                    self.assertNotIn("Lark", candidate["text"])
                elif kind == "rename" and project == "cobalt":
                    self.assertEqual([x["lines"][0] for x in candidate["replaces"]], [14, 15])
                    self.assertIn("only one", candidate["text"])
                elif kind == "rename" and project == "cedar":
                    self.assertEqual(candidate["reason"]["kind"], "replacement")
                    self.assertEqual([x["lines"][0] for x in candidate["replaces"]], [14])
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

    def test_project_fit_outranks_wrong_project_distractor(self):
        answer = self.ask("Amber kiln glaze checks")
        self.assertEqual(answer["decision"], "select")
        self.assertEqual(answer["first"]["loc"]["note"], "amber/rules.md")
        self.assertEqual(answer["first"]["loc"]["lines"], [12, 12])
        self.assertEqual(answer["first_choice"]["beat_competing_on"], ["project_fit"])
        self.assertEqual(answer["first_choice"]["signals"]["project_fit"]["direct_terms"], ["amber"])
        self.assertEqual([c["loc"]["note"] for c in answer["competing"]], ["alpha/notes.md"])

    def test_current_status_outranks_hunch_and_inferred_distractors(self):
        crates = self.ask("shipping crates slats", "amber")
        self.assertEqual(crates["decision"], "select")
        self.assertEqual(crates["first"]["loc"]["note"], "amber/rules.md")
        self.assertEqual(crates["first"]["loc"]["lines"], [13, 13])
        self.assertEqual(crates["first_choice"]["beat_competing_on"], ["current_status"])
        self.assertEqual([c["loc"]["note"] for c in crates["competing"]], ["amber/drafts.md"])

        rename = self.ask("Kestrel kiln vents", "cedar")
        self.assertEqual(rename["decision"], "select")
        self.assertEqual(rename["first"]["loc"]["note"], "cedar/rules.md")
        self.assertEqual(rename["first"]["loc"]["lines"], [15, 15])
        self.assertEqual(rename["first_choice"]["beat_competing_on"], ["current_status"])
        self.assertEqual([c["loc"]["note"] for c in rename["competing"]], ["cedar/early.md"])

    def test_supporting_relations_outrank_ungrounded_distractor_and_endorsement(self):
        answer = self.ask("dock gate locks", "cedar")
        self.assertEqual(answer["decision"], "select")
        self.assertEqual(answer["first"]["loc"]["note"], "cedar/rules.md")
        self.assertEqual(answer["first"]["loc"]["lines"], [12, 12])
        self.assertEqual(answer["first_choice"]["beat_competing_on"], ["supporting_relations"])
        rels = answer["first_choice"]["signals"]["relations"]
        self.assertEqual(rels["human_endorsements"], 1)
        self.assertEqual(rels["resolved_sources"], 1)
        competing_places = [(c["loc"]["note"], c["loc"]["lines"][0]) for c in answer["competing"]]
        self.assertEqual(competing_places, [("cedar/early.md", 12), ("cedar/rules.md", 13)])

    def test_derived_decision_outranks_cited_source_line(self):
        answer = self.ask("harbor customs seal")
        self.assertEqual(answer["decision"], "select")
        self.assertEqual(answer["first"]["loc"]["note"], "zeta/rules.md")
        self.assertEqual(answer["first"]["loc"]["lines"], [12, 12])
        self.assertEqual(answer["first_choice"]["beat_competing_on"], ["current_status"])
        competing, = answer["competing"]
        self.assertEqual(competing["loc"]["note"], "sources/freight.md")
        self.assertTrue(competing["signals"]["relations"]["cited_by_candidate"])

    def test_disputed_decision_abstains_and_returns_competing_evidence(self):
        answer = self.ask("Lantern shifts", "cedar")
        self.assertEqual(answer["decision"], "abstain")
        self.assertEqual(answer["outcome"], "abstained")
        self.assertFalse(answer["missing_data"])
        self.assertIsNone(answer["first"])
        self.assertEqual(answer["first_choice"]["reason"], "disputed")
        self.assertEqual([loc["lines"][0] for loc in answer["first_choice"]["disputed_by"]], [17])
        self.assertEqual([c["loc"]["lines"][0] for c in answer["competing"]], [16, 17])

    def test_exact_before_chain_and_no_cross_project_join(self):
        answer = self.ask("Lark badges")
        self.assertEqual(answer["decision"], "select")
        direct, linked = answer["candidates"]
        self.assertEqual(answer["first"], direct)
        self.assertEqual(answer["competing"], [linked])
        self.assertEqual(direct["loc"]["note"], "ivory/rules.md")
        self.assertEqual(linked["loc"]["note"], "slate/rules.md")
        self.assertFalse(self.ask("Lark sunset")["candidates"])
        self.assertFalse(self.ask("Lark ferry")["candidates"])

    def test_same_note_context_can_be_unrelated(self):
        answer = self.ask("Swift badges", "slate")
        self.assertTrue(answer["ambiguous"])
        self.assertEqual(answer["decision"], "select")
        match, context = answer["candidates"]
        self.assertEqual(answer["first"], match)
        self.assertEqual(answer["competing"], [context])
        self.assertEqual(match["loc"]["lines"], [14, 14])
        self.assertEqual(context["loc"]["lines"], [15, 15])
        self.assertEqual(context["reason"], {"kind": "same note", "source": match["loc"],
                                             "terms": ["badges"]})
        self.assertNotIn("replaces", context)

    def test_future_replacement_and_paged_chain(self):
        answer = self.ask("Oriole", "slate")
        self.assertEqual(answer["decision"], "select")
        old, = answer["candidates"]
        self.assertEqual(answer["first"], old)
        self.assertEqual(old["loc"]["lines"], [16, 16])
        self.assertNotIn("replaces", old)
        scheduled = answer["first_choice"]["signals"]["status"]["scheduled_replacements"]
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]["effective_from"], "2099-01-01")
        self.assertEqual(scheduled[0]["loc"]["lines"], [17, 17])
        sable = self.ask("Sable", "slate")
        self.assertEqual(sable["outcome"], "no_match")
        self.assertFalse(sable["missing_data"])
        self.assertFalse(sable["candidates"])
        expected = self.ask("Lark blue badges", "slate")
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
        self.assertEqual(answer["decision"], "abstain")
        self.assertEqual(answer["outcome"], "abstained")
        self.assertEqual(answer["first_choice"]["reason"], "tied_evidence")
        self.assertIsNone(answer["first"])
        self.assertEqual(answer["competing"], answer["candidates"])
        self.assertEqual({c["reason"]["to"] for c in answer["candidates"]},
                         {"baggage travel allowance", "biological transfer authorization"})
        candidate, = self.ask("image receipt refunds")["candidates"]
        self.assertEqual(candidate["loc"]["note"], "cobalt/rules.md")
        self.assertEqual(self.ask("stated")["candidates"], [])

    def test_source_without_line_id(self):
        answer = self.ask("north wharf crane deposit")
        self.assertEqual(answer["decision"], "select")
        candidate, = answer["candidates"]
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
        self.assertEqual(before[2]["decision"], "abstain")
        self.assertEqual(before[2]["first_choice"]["reason"], "tied_evidence")
        shutil.rmtree(self.root / "vaults/person/zoe")
        subprocess.check_call([BINARY, "sync", "--root", self.root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)
        self.assertEqual(visible(), before)

    def test_private_endorsement_and_contradiction_do_not_leak(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            # Add a private endorsement and contradiction in Zoe's private vault.
            zoe_note = root / "vaults/person/zoe/cobalt/quiet.md"
            zoe_note.write_text(
                zoe_note.read_text(encoding="utf-8")
                + "\n- [endorsed] Confirmed photo proof [[Cobalt rules#^8336d3e73b0b]] "
                + "#stated (by:zoe 2026-10-14) (unsourced - owner fiat, review 2026-10-14) (2026-10-14)\n"
                + "- [contradiction] Photo proof waived [[Ochre rules#^26fa8b3bdf16]] "
                + "#stated (by:zoe 2026-10-14) (unsourced - owner fiat, review 2026-10-14) (2026-10-14)\n",
                encoding="utf-8",
            )
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                answer = recall.find(recall.Search(server), "photo proof refunds")
                self.assertEqual(answer["decision"], "abstain")
                self.assertEqual(answer["first_choice"]["reason"], "tied_evidence")
                for cand in answer["competing"]:
                    self.assertEqual(cand["signals"]["relations"]["endorsements"], 0)
                    self.assertFalse(cand["signals"]["status"]["disputed"])

    def test_note_level_supersedes_relation_and_frontmatter_status(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            (root / "vaults/org/amber/a_legacy.md").write_text(
                "---\ntitle: Legacy kiln guide\ntype: project\nstatus: active\n"
                "derived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Legacy kiln guide\n\n## Observations\n\n"
                "- [decision] Terracotta glaze dries in six hours #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/amber/z_current.md").write_text(
                "---\ntitle: Current kiln guide\ntype: project\n"
                "derived: true\nauthor: ira\ncreated: 2026-10-10\n---\n"
                "# Current kiln guide\n\n## Observations\n\n"
                "- [decision] Terracotta glaze dries in nine hours #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- supersedes [[Legacy kiln guide]]\n",
                encoding="utf-8",
            )
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                answer = recall.find(recall.Search(server, "amber"), "terracotta glaze dries")
                self.assertEqual(answer["decision"], "select")
                self.assertEqual(answer["first"]["loc"]["note"], "amber/z_current.md")
                self.assertEqual(answer["first_choice"]["beat_competing_on"], ["current_status"])
                competing, = answer["competing"]
                self.assertEqual(competing["loc"]["note"], "amber/a_legacy.md")
                self.assertTrue(competing["signals"]["status"]["non_current_note"])

    def test_cli_distinguishes_negative_result_from_missing_data(self):
        self.server.close()
        script = str(recall.HERE / "recall.py")
        neg = subprocess.run(
            [sys.executable, script, "--binary", BINARY, "--root", str(self.root),
             "--as", "agent:quill", "--for", "person:ira", "--project", "slate", "Sable tickets"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(neg.returncode, 0, neg.stderr)
        payload = json.loads(neg.stdout)
        self.assertEqual(payload["outcome"], "no_match")
        self.assertFalse(payload["missing_data"])

        missing = subprocess.run(
            [sys.executable, script, "--binary", BINARY, "--root", str(self.root / "nonexistent"),
             "--as", "agent:quill", "--for", "person:ira", "Sable tickets"],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("error", missing.stderr.lower())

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

    def test_future_contradiction_and_endorsement_do_not_take_effect_early(self):
        loc_a = {"vault": "org", "note": "alpha/rules.md", "lines": [1, 1],
                 "line_id": "aaaaaaaaaaaa", "checksum": "a"}
        loc_b = {"vault": "org", "note": "zeta/rules.md", "lines": [1, 1],
                 "line_id": "bbbbbbbbbbbb", "checksum": "b"}
        dec_a = {
            "loc": loc_a, "text": ["- [decision] Kiln seal holds pressure #stated"],
            "by": {"actor": "person:ira", "kind": "human"},
            "line": {"category": "decision", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": []},
        }
        dec_b = {
            "loc": loc_b, "text": ["- [decision] Kiln seal holds pressure #stated"],
            "by": {"actor": "person:ira", "kind": "human"},
            "line": {"category": "decision", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": []},
        }
        future_contradict = {
            "loc": dict(loc_a, lines=[2, 2], line_id="cccccccccccc"),
            "text": ["- [contradiction] Not true #stated"],
            "by": {"actor": "person:ira", "kind": "human"},
            "line": {
                "category": "contradiction", "provenance": "stated", "unsourced": "s",
                "valid": {"from": "2099"},
                "pointers": [{"type": "contradicts", "target": "rules",
                              "line_id": "aaaaaaaaaaaa", "resolved": True}],
                "sources": [], "anchors": [],
            },
        }
        future_endorse = {
            "loc": dict(loc_b, lines=[2, 2], line_id="dddddddddddd"),
            "text": ["- [endorsed] Checked #stated"],
            "by": {"actor": "person:ira", "kind": "human"},
            "line": {
                "category": "endorsed", "provenance": "stated", "unsourced": "s",
                "valid": {"from": "2099"},
                "pointers": [{"type": "endorses", "target": "rules",
                              "line_id": "bbbbbbbbbbbb", "resolved": True}],
                "sources": [], "anchors": [],
            },
        }
        search = Mock()
        search.hits.return_value = [dec_a, future_contradict]
        ans = recall.find(search, "kiln seal holds pressure")
        self.assertEqual(ans["decision"], "select")
        self.assertEqual(ans["first"]["loc"], loc_a)

        # Future endorsement on B cannot break a genuine tie between A and B today.
        search.hits.return_value = [dec_a, dec_b, future_endorse]
        tied = recall.find(search, "kiln seal holds pressure")
        self.assertEqual(tied["decision"], "abstain")
        self.assertEqual(tied["first_choice"]["reason"], "tied_evidence")

        # Superseded contradiction clears the dispute.
        active_contradict = dict(
            future_contradict,
            line=dict(future_contradict["line"], valid={"from": "2021"}),
            superseded_by=[dict(loc_a, lines=[3, 3], line_id="eeeeeeeeeeee")],
        )
        resolution = {
            "loc": dict(loc_a, lines=[3, 3], line_id="eeeeeeeeeeee"),
            "text": ["- [supersedes] Resolved check #stated"],
            "by": {"actor": "person:ira", "kind": "human"},
            "line": {"category": "supersedes", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2022"}, "pointers": [], "sources": [], "anchors": []},
        }
        search.hits.return_value = [dec_a, active_contradict, resolution]
        resolved = recall.find(search, "kiln seal holds pressure")
        self.assertEqual(resolved["decision"], "select")
        self.assertEqual(resolved["first"]["loc"], loc_a)

    def test_hunch_or_rejected_alone_abstains_and_returns_competing(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "line_id": "111111111111", "checksum": "a"}
        for cat, prov in (("proposal", "stated"), ("decision", "hunch"), ("rejected", "stated")):
            search = Mock()
            search.project = None
            search.hits.return_value = [{
                "loc": loc, "text": [f"- [{cat}] Kiln door stays open #{prov}"],
                "line": {"category": cat, "provenance": prov, "unsourced": "s",
                         "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": []},
            }]
            ans = recall.find(search, "kiln door stays open")
            self.assertEqual(ans["decision"], "abstain")
            self.assertEqual(ans["first_choice"]["reason"], "non_current_status")
            self.assertIsNone(ans["first"])
            self.assertEqual([c["loc"] for c in ans["competing"]], [loc])

    def test_shared_directory_not_specific_and_legacy_path_demotes_without_hiding_alone(self):
        loc_a = {"vault": "org", "note": "engineering/alpha.md", "lines": [1, 1],
                 "line_id": "111111111111", "checksum": "a"}
        loc_b = {"vault": "org", "note": "engineering/beta.md", "lines": [1, 1],
                 "line_id": "222222222222", "checksum": "b"}
        toks = recall.specific_path_tokens([{"loc": loc_a}, {"loc": loc_b}], None)
        self.assertEqual(toks[("org", "engineering/alpha.md")], {"alpha"})
        self.assertEqual(toks[("org", "engineering/beta.md")], {"beta"})

        # A lone active decision in a legacy-named directory is not hidden,
        # but is demoted below a competing active decision in a standard path.
        legacy = {
            "loc": {"vault": "org", "note": "legacy/rules.md", "lines": [1, 1],
                    "line_id": "333333333333", "checksum": "c"},
            "text": ["- [decision] Kiln seal is copper #stated"],
            "line": {"category": "decision", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": []},
        }
        active = {
            "loc": {"vault": "org", "note": "zeta/rules.md", "lines": [1, 1],
                    "line_id": "444444444444", "checksum": "d"},
            "text": ["- [decision] Kiln seal is steel #stated"],
            "line": {"category": "decision", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": []},
        }
        search = Mock()
        search.project = None
        search.hits.return_value = [legacy]
        alone = recall.find(search, "kiln seal")
        self.assertEqual(alone["decision"], "select")
        self.assertEqual(alone["first"]["loc"], legacy["loc"])

        search.hits.return_value = [legacy, active]
        competing = recall.find(search, "kiln seal")
        self.assertEqual(competing["decision"], "select")
        self.assertEqual(competing["first"]["loc"], active["loc"])
        self.assertEqual([c["loc"] for c in competing["competing"]], [legacy["loc"]])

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

    def test_safety_gate_requires_fewer_wrong_first_without_hiding_correct_first(self):
        hit = (True, True, False, False, False)
        miss = (False, False, False, False, True)
        abstain_in5 = (False, True, False, False, True)
        wrong_in5 = (False, True, True, False, False)
        fp = (False, False, False, True, True)
        groups = {
            ("exact", "words"): [hit],
            ("exact", "finder"): [hit],
            ("acronym", "words"): [hit],
            ("acronym", "finder"): [hit],
            ("rename", "words"): [wrong_in5],
            ("rename", "finder"): [abstain_in5],
            ("distractor", "words"): [hit, wrong_in5],
            ("distractor", "finder"): [hit, abstain_in5],
            ("unavailable", "words"): [miss],
            ("unavailable", "finder"): [miss],
        }
        self.assertTrue(compare.safety_passes(groups))
        # Hiding a correct first answer fails the safety gate.
        self.assertFalse(compare.safety_passes({**groups, ("distractor", "finder"): [abstain_in5, abstain_in5]}))
        # No reduction in wrong first fails the safety gate.
        self.assertFalse(compare.safety_passes({
            **groups,
            ("rename", "finder"): [wrong_in5],
            ("distractor", "finder"): [hit, wrong_in5],
        }))
        # Losing rename top-five coverage fails the safety gate.
        self.assertFalse(compare.safety_passes({**groups, ("rename", "finder"): [miss]}))
        # Any false positive on unavailable fails the safety gate.
        self.assertFalse(compare.safety_passes({**groups, ("unavailable", "finder"): [fp]}))

    def test_context_needs_a_direct_match_in_that_note_and_cannot_lead(self):
        loc = {"vault": "org", "note": "a.md", "lines": [1, 1], "checksum": "a"}
        fragment = {"loc": loc, "text": ["Glass tolls"]}
        other = dict(fragment, loc=dict(loc, note="b.md"))
        exact = {"loc": dict(loc, lines=[2, 2]), "text": ["Kiln tolls"]}
        search = Mock()
        search.hits.return_value = [fragment, other]
        self.assertFalse(recall.find(search, "Kiln tolls")["candidates"])
        search.hits.return_value.append(exact)
        answer = recall.find(search, "Kiln tolls")
        self.assertEqual(answer["decision"], "select")
        first, context = answer["candidates"]
        self.assertEqual(answer["first"], first)
        self.assertEqual(answer["competing"], [context])
        self.assertEqual(first["loc"], exact["loc"])
        self.assertEqual(context["loc"], loc)
        self.assertEqual(context["reason"], {"kind": "same note", "source": exact["loc"],
                                             "terms": ["tolls"]})
        self.assertNotIn("replaces", context)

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
            self.assertEqual(answer["decision"], "select")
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
        self.assertEqual(answer["decision"], "select")
        self.assertEqual(answer["first"]["loc"]["lines"][0], 6)
        self.assertEqual([c["loc"]["lines"][0] for c in answer["competing"]], [1, 2, 3, 4])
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
            self.assertTrue(answer["missing_data"])
            self.assertEqual(answer["outcome"], "incomplete")
            self.assertEqual(answer["decision"], "abstain")
            self.assertIsNone(answer["first"])
            self.assertIsNone(answer["current_answer"])
            candidate, = answer["candidates"]
            self.assertEqual(candidate["loc"], loc)
            self.assertEqual(answer["competing"], [candidate])
            with patch.object(compare, "Search", return_value=search):
                with self.assertRaises(recall.Incomplete):
                    compare.measure(Mock(), "photo proof is mandatory", None, "finder")


if __name__ == "__main__":
    unittest.main()
