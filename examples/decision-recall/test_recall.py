"""Integration and boundary tests. Set EXOGRAPH to the portable binary."""

import hashlib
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
FRONT = "---\ntitle: {title}\ntype: project\n{extra}derived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
STAMP = "#stated (by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"


def line_id(line):
    return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]


def note(title, *lines, extra="", relations=()):
    text = FRONT.format(title=title, extra=extra) + f"# {title}\n\n## Observations\n\n"
    text += "".join(f"{line}\n" for line in lines)
    if relations:
        text += "\n## Relations\n\n" + "".join(f"- {r}\n" for r in relations)
    return text


def frame(body):
    return {"result": {"structuredContent": body,
                       "content": [{"type": "text", "text": json.dumps(body)}]}}


def served(*bodies):
    """A search over a server that answers with these bodies, in this order."""
    server = Mock()
    server.request.side_effect = [frame(body) for body in bodies]
    return recall.Search(server)


CHK = "sha256:" + "a" * 64
BY = {"actor": "person:ira", "kind": "human"}
AUTHOR = {"id": "12345678", "kind": "human", "actor": "person:ira", "chain": ["person:ira"],
          "owners": {}, "identity_trust": "local", "origin": "implicit"}


def observation(path, line_no, lid, text, category="decision", pointers=()):
    loc = {"vault": "org", "note": path, "lines": [line_no, line_no],
           "line_id": lid, "checksum": CHK}
    return {"scope": "notes", "score": 0.5, "loc": loc, "by": BY, "text": [text],
            "line": {"loc": loc, "category": category, "provenance": "stated",
                     "author": AUTHOR, "written": "2026-10-10", "sources": [],
                     "unsourced": "s", "pointers": list(pointers), "anchors": []}}


def scan(*hits):
    return {"vaults": ["org"], "more": False, "hits": list(hits)}


def edges(*found):
    return {"vaults": ["org"], "more": False, "edges": list(found)}


def page(path, text, lines=None, **fields):
    loc = {"vault": "org", "note": path, "checksum": CHK}
    if lines:
        loc["lines"] = lines
    return {"vaults": ["org"], "truncated": False, "loc": loc, "text": text, **fields}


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

        shelves = self.ask("kiln shelves firebrick", "amber")
        self.assertEqual(shelves["decision"], "select")
        self.assertEqual(shelves["first"]["loc"]["note"], "amber/rules.md")
        self.assertEqual(shelves["first"]["loc"]["lines"], [14, 14])
        self.assertEqual(shelves["first_choice"]["beat_competing_on"], ["current_status"])
        self.assertEqual([c["loc"]["note"] for c in shelves["competing"]], ["amber/a_archive.md"])

        rename = self.ask("Kestrel kiln vents", "cedar")
        self.assertEqual(rename["decision"], "select")
        self.assertEqual(rename["first"]["loc"]["note"], "cedar/rules.md")
        self.assertEqual(rename["first"]["loc"]["lines"], [15, 15])
        self.assertEqual(rename["first_choice"]["beat_competing_on"], ["current_status"])
        self.assertEqual([c["loc"]["note"] for c in rename["competing"]], ["cedar/early.md"])

    def test_tied_evidence_abstains_and_returns_competing_separately(self):
        answer = self.ask("photo proof refunds")
        self.assertEqual(answer["decision"], "abstain")
        self.assertEqual(answer["outcome"], "abstained")
        self.assertFalse(answer["missing_data"])
        self.assertIsNone(answer["first"])
        self.assertTrue(answer["ambiguous"])
        self.assertEqual(answer["first_choice"]["reason"], "tied_evidence")
        self.assertEqual(answer["first_choice"]["tied_count"], 2)
        self.assertEqual(answer["competing"], answer["candidates"])
        self.assertEqual({c["loc"]["note"] for c in answer["competing"]},
                         {"cobalt/rules.md", "ochre/rules.md"})

    def test_supporting_relations_outrank_ungrounded_distractor_and_endorsement(self):
        answer = self.ask("dock gate locks", "cedar")
        self.assertEqual(answer["decision"], "select")
        self.assertEqual(answer["first"]["loc"]["note"], "cedar/rules.md")
        self.assertEqual(answer["first"]["loc"]["lines"], [12, 12])
        self.assertEqual(answer["first_choice"]["beat_competing_on"],
                         ["supporting_relations", "current_status"])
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
        self.assertEqual(answer["competing"], answer["candidates"])

        evidence, = answer["first_choice"]["dispute_evidence"]
        self.assertEqual(evidence["loc"]["lines"], [17, 17])

        # Line 17 does not hold "overnight". It contradicts the only match, so it is
        # dispute evidence and never a candidate that a top-five score could count.
        narrow = self.ask("overnight", "cedar")
        self.assertEqual(narrow["decision"], "abstain")
        self.assertEqual(narrow["first_choice"]["reason"], "disputed")
        self.assertEqual([c["loc"]["lines"][0] for c in narrow["candidates"]], [16])
        self.assertEqual(narrow["competing"], narrow["candidates"])
        self.assertEqual([loc["lines"][0] for loc in narrow["first_choice"]["disputed_by"]], [17])
        evidence, = narrow["first_choice"]["dispute_evidence"]
        self.assertEqual(evidence["loc"]["lines"], [17, 17])
        self.assertEqual(evidence["text"], "Lantern shifts stop at dusk")
        self.assertEqual(evidence["reason"], {"kind": "contradiction", "source": evidence["loc"]})
        locs, _, _, _, first = compare.measure(self.server, "overnight", "cedar", "finder")
        self.assertIsNone(first)
        self.assertEqual([loc["lines"][0] for loc in locs], [16])

    def grown(self, notes):
        """A copy of the fixture with more notes, and a session of the usual reader."""
        self.server.close()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree(self.root / "vaults", root / "vaults")
        shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
        for path, text in notes.items():
            target = root / "vaults/org" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)
        return self.enterContext(recall.session(BINARY, root, self.reader))

    def test_flow_mapping_or_tagged_key_cannot_hide_an_archived_note(self):
        basalt = f"- [decision] Basalt vents stay sealed {STAMP}"
        server = self.grown({
            "b1/plain.md": FRONT.format(title="Plain", extra="status: archived\n")
                           + f"# Plain\n\n## Observations\n\n{basalt} one\n",
            "b1/flow.md": "---\n{title: Flow, status: archived}\n---\n"
                          f"# Flow\n\n## Observations\n\n{basalt} two\n",
            "b1/tagged.md": "---\ntitle: Tagged\n!!str status: archived\n---\n"
                            f"# Tagged\n\n## Observations\n\n{basalt} three\n",
        })
        plain = recall.find(recall.Search(server), "basalt vents sealed one")
        self.assertEqual(plain["first_choice"]["reason"], "non_current_status")
        for query in ("basalt vents sealed two", "basalt vents sealed three"):
            with self.subTest(query=query):
                # The server indexed the line. Its note status cannot be read here.
                with self.assertRaisesRegex(recall.Incomplete, "mapping key"):
                    recall.find(recall.Search(server), query)

    def test_an_archived_alias_cannot_hide_the_same_alias_that_still_stands(self):
        alias = f'- [fact] Alias: "image receipt" = "photo proof" {STAMP}'
        for name in ("a", "z"):  # Scanned before and after cobalt/language.md.
            with self.subTest(archived=name):
                server = self.grown({f"cobalt/{name}.md": note(
                    f"Retired words {name}", alias, extra="status: archived\n")})
                for project in ("cobalt", None):
                    answer = recall.find(recall.Search(server, project), "image receipt refunds")
                    self.assertEqual(answer["decision"], "select")
                    self.assertEqual(answer["first"]["loc"]["note"], "cobalt/rules.md")
                    self.assertEqual(answer["first"]["loc"]["lines"], [12, 12])
                    self.assertEqual(answer["first"]["reason"]["source"]["note"],
                                     "cobalt/language.md")
                    self.assertEqual(answer["competing"], [])
        # With no declaration left standing the scan is complete and finds nothing.
        server = self.grown({
            "cobalt/a.md": note("Retired words", alias, extra="status: archived\n"),
            "cobalt/language.md": note("Cobalt vocabulary", alias, extra="status: archived\n"),
        })
        gone = recall.find(recall.Search(server, "cobalt"), "image receipt refunds")
        self.assertEqual(gone["outcome"], "no_match")

    def test_an_alias_note_replaced_outside_the_scan_is_missing_data(self):
        moved = f"- [fact] Vocabulary moved to the handbook {STAMP}"
        for status, unscoped in (("archived", "selected"), ("active", "no_match")):
            with self.subTest(replacer=status):
                server = self.grown({"review/new.md": note(
                    "New vocabulary", moved, extra=f"status: {status}\n",
                    relations=["supersedes [[Cobalt vocabulary]]"])})
                # Scoped to cobalt, the replacing note is not in the scan. Whether the
                # alias still stands is unknown, which is not a negative result.
                scoped = recall.find(recall.Search(server, "cobalt"), "image receipt refunds")
                self.assertEqual(scoped["outcome"], "incomplete")
                self.assertTrue(scoped["missing_data"])
                self.assertIsNone(scoped["first"])
                self.assertEqual(scoped["first_choice"]["reason"], "incomplete_coverage")
                kept, = scoped["competing"]
                self.assertEqual((kept["loc"]["note"], kept["loc"]["lines"]),
                                 ("cobalt/rules.md", [12, 12]))
                # The whole vault shows the replacing note, so its status decides.
                full = recall.find(recall.Search(server), "image receipt refunds")
                self.assertEqual(full["outcome"], unscoped)
                self.assertFalse(full["missing_data"])
                if unscoped == "selected":
                    self.assertEqual(full["first"]["loc"]["note"], "cobalt/rules.md")
                    self.assertEqual(full["first"]["loc"]["lines"], [12, 12])

    def test_a_retired_contradiction_cannot_break_a_tie(self):
        notes = {}
        for case in ("archived", "replaced", "live"):
            first = f"- [decision] Glaze room {case} opens at seven {STAMP}"
            notes[f"s1_{case}_a/rules.md"] = note(f"S1 {case} A", first)
            notes[f"s1_{case}_b/rules.md"] = note(
                f"S1 {case} B", f"- [decision] Glaze room {case} opens at eight {STAMP}")
            notes[f"s1_review/{case}.md"] = note(
                f"S1 {case} review",
                f"- [contradiction] Hours were never agreed [[S1 {case} A#^{line_id(first)}]] {STAMP}",
                extra="status: archived\n" if case == "archived" else "")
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
        # The whole vault shows that the contradicting note was replaced. A scan of
        # s1_inside alone cannot judge the replacing note, and says so.
        whole = recall.find(recall.Search(server), "slip room opens")
        self.assertEqual(whole["decision"], "select")
        self.assertEqual(whole["first"]["loc"]["note"], "s1_inside/rules.md")
        part = recall.find(recall.Search(server, "s1_inside"), "slip room opens")
        self.assertEqual(part["outcome"], "incomplete")
        self.assertTrue(part["missing_data"])
        self.assertIsNone(part["first"])
        for case in ("archived", "replaced"):
            with self.subTest(case=case):
                answer = recall.find(recall.Search(server), f"glaze room {case} opens")
                self.assertEqual(answer["decision"], "abstain")
                self.assertFalse(answer["missing_data"])
                self.assertEqual(answer["first_choice"]["reason"], "tied_evidence")
                self.assertEqual({c["loc"]["note"] for c in answer["competing"]},
                                 {f"s1_{case}_a/rules.md", f"s1_{case}_b/rules.md"})
                for candidate in answer["competing"]:
                    self.assertFalse(candidate["signals"]["status"]["disputed"])
        # Control: the same contradiction in a note that stands does break the tie.
        live = recall.find(recall.Search(server), "glaze room live opens")
        self.assertEqual(live["decision"], "select")
        self.assertEqual(live["first"]["loc"]["note"], "s1_live_b/rules.md")
        disputed, = live["competing"]
        self.assertEqual(disputed["loc"]["note"], "s1_live_a/rules.md")
        self.assertTrue(disputed["signals"]["status"]["disputed"])
        # Alone, the line with the retired contradiction is selected and the live one is not.
        alone = recall.find(recall.Search(server), "glaze room archived opens at seven")
        self.assertEqual(alone["decision"], "select")
        alone = recall.find(recall.Search(server), "glaze room live opens at seven")
        self.assertEqual(alone["first_choice"]["reason"], "disputed")

    def test_a_dropped_alias_candidate_cannot_demote_the_source_it_cited(self):
        notes = {}
        for case, cite, status in (("cited", True, "archived"), ("uncited", False, "archived"),
                                   ("standing", True, "active")):
            src = f" src:[[Ledger {case}]]" if cite else ""
            notes[f"sources/ledger_{case}.md"] = (
                f"# Ledger {case}\nQuay {case} pallet wrap is checked twice.\n")
            notes[f"s4_{case}/rules.md"] = note(
                f"S4 {case}",
                f"- [decision] Quay {case} skid wrap is checked once #stated "
                f"(by:ira 2026-10-11){src} (2026-10-11)")
            notes[f"s4_{case}/language.md"] = note(
                f"S4 {case} words", f'- [fact] Alias: "pallet" = "skid" {STAMP}',
                extra=f"status: {status}\n")
        server = self.grown(notes)
        for case in ("cited", "uncited"):
            with self.subTest(case=case):
                answer = recall.find(recall.Search(server), f"quay {case} pallet wrap")
                self.assertEqual(answer["decision"], "select")
                self.assertEqual(answer["first"]["loc"]["note"], f"sources/ledger_{case}.md")
                self.assertEqual(answer["first"]["loc"]["lines"], [2, 2])
                self.assertNotIn("cited_by_candidate", answer["first"]["signals"]["relations"])
                self.assertEqual(answer["competing"], [])
        # Control: while the alias stands, the decision leads and its source is demoted.
        standing = recall.find(recall.Search(server), "quay standing pallet wrap")
        self.assertEqual(standing["decision"], "select")
        self.assertEqual(standing["first"]["loc"]["note"], "s4_standing/rules.md")
        source, = standing["competing"]
        self.assertEqual(source["loc"]["note"], "sources/ledger_standing.md")
        self.assertTrue(source["signals"]["relations"]["cited_by_candidate"])

    def test_a_tighter_statement_is_not_hidden_by_scattered_words(self):
        # Both lines of ivory/rules.md hold every word and neither holds the phrase.
        # Line 13 holds "visitor lanyards" and "front desk" as written, line 14 holds
        # the words apart. Strict words and #911 put line 13 first, so abstaining hid it.
        for query in ("visitor lanyards front desk", "visitor lanyards desk", "lanyards front desk"):
            for project in ("ivory", None):
                with self.subTest(query=query, project=project):
                    answer = self.ask(query, project)
                    self.assertEqual(answer["decision"], "select")
                    self.assertEqual(answer["first"]["loc"]["note"], "ivory/rules.md")
                    self.assertEqual(answer["first"]["loc"]["lines"], [13, 13])
                    self.assertEqual(answer["first_choice"]["beat_competing_on"],
                                     ["match_evidence"])
                    self.assertEqual(answer["first"]["signals"]["match_run"], 2)
                    other, = answer["competing"]
                    self.assertEqual(other["loc"]["lines"], [14, 14])
                    self.assertEqual(other["signals"]["match_run"], 1)
                    words, *_ = compare.measure(self.server, query, project, "words")
                    self.assertEqual(words[0]["lines"], [13, 13])
        # Words that neither line holds side by side stay tied, however close they are.
        apart = self.ask("visitor desk", "ivory")
        self.assertEqual(apart["decision"], "abstain")
        self.assertEqual(apart["first_choice"]["reason"], "tied_evidence")
        self.assertEqual([c["loc"]["lines"][0] for c in apart["competing"]], [13, 14])

    def test_no_public_case_hides_a_first_that_strict_words_had(self):
        groups = compare.compare(BINARY, False)
        for (kind, method), rows in groups.items():
            if method != "finder" or kind == "unavailable":
                continue
            for number, (old, new) in enumerate(zip(groups[kind, "words"], rows, strict=True)):
                with self.subTest(kind=kind, case=number):
                    self.assertTrue(new[0] or not old[0], "a correct first was hidden")
                    self.assertFalse(new[2], "wrong first")
        self.assertTrue(compare.passes(groups))
        self.assertTrue(compare.safety_passes(groups))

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
        search = recall.Search(self.server, "slate")
        matches = recall.find(search, "Swift badges", include_context=False)
        self.assertEqual(matches, dict(answer, candidates=[match], ambiguous=False))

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
            # Build same-vault private notes in person/zoe with real resolved endorsement
            # and contradiction pointers, then verify positive control as person:zoe.
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            z_line_z = (
                "- [decision] Quartz kiln holds heat #stated "
                "(by:zoe 2026-10-11) (unsourced - owner fiat, session 2026-10-11) (2026-10-11)"
            )
            z_line_d = (
                "- [decision] Jasper kiln vents early #stated "
                "(by:zoe 2026-10-11) (unsourced - owner fiat, session 2026-10-11) (2026-10-11)"
            )
            (root / "vaults/person/zoe/alpha").mkdir(parents=True, exist_ok=True)
            (root / "vaults/person/zoe/zeta").mkdir(parents=True, exist_ok=True)
            (root / "vaults/person/zoe/alpha/rules.md").write_text(
                "---\ntitle: Zoe alpha\ntype: project\nderived: true\nauthor: zoe\ncreated: 2026-10-01\n---\n"
                "# Zoe alpha\n\n## Observations\n\n"
                "- [decision] Quartz kiln holds heat #stated "
                "(by:zoe 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )
            (root / "vaults/person/zoe/zeta/rules.md").write_text(
                "---\ntitle: Zoe zeta\ntype: project\nderived: true\nauthor: zoe\ncreated: 2026-10-01\n---\n"
                "# Zoe zeta\n\n## Observations\n\n"
                f"{z_line_z}\n"
                f"- [endorsed] Confirmed quartz kiln [[Zoe zeta#^{line_id(z_line_z)}]] #stated "
                "(by:zoe 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n"
                f"{z_line_d}\n"
                f"- [contradiction] Jasper kiln stays shut [[Zoe zeta#^{line_id(z_line_d)}]] #stated "
                "(by:zoe 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n",
                encoding="utf-8",
            )
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            # Positive control: Zoe sees both the private endorsement and private dispute.
            with recall.session(BINARY, root, ["--as", "person:zoe"]) as owner:
                endorsed = recall.find(recall.Search(owner), "quartz kiln holds heat")
                self.assertEqual(endorsed["decision"], "select")
                self.assertEqual(endorsed["first"]["loc"]["vault"], "person/zoe")
                self.assertEqual(endorsed["first"]["loc"]["note"], "zeta/rules.md")
                self.assertEqual(endorsed["first_choice"]["signals"]["relations"]["human_endorsements"], 1)
                disputed = recall.find(recall.Search(owner), "jasper kiln vents early")
                self.assertEqual(disputed["decision"], "abstain")
                self.assertEqual(disputed["first_choice"]["reason"], "disputed")
            # Restricted reader sees no private hits, relations, or disputes, and visible
            # candidate enrichment on "photo proof refunds" is unchanged before/after deletion.
            with recall.session(BINARY, root, self.reader) as server:
                for q in ("quartz kiln holds heat", "jasper kiln vents early"):
                    ans = recall.find(recall.Search(server), q)
                    self.assertEqual(ans["outcome"], "no_match")
                    self.assertFalse(ans["missing_data"])
                    self.assertEqual(ans["candidates"], [])
                with_private = recall.find(recall.Search(server), "photo proof refunds")
                self.assertEqual(with_private["decision"], "abstain")
                self.assertEqual(with_private["first_choice"]["reason"], "tied_evidence")

            shutil.rmtree(root / "vaults/person/zoe")
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                without_private = recall.find(recall.Search(server), "photo proof refunds")
                self.assertEqual(without_private, with_private)

    def test_lone_archived_note_and_scoped_external_dispute_or_supersession(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            # 1. Lone archived note with >20 lines of frontmatter (closing --- on line 22).
            extra_fm = "".join(f"meta_{i}: value_{i}\n" for i in range(1, 16))
            (root / "vaults/org/archived_only").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/archived_only/rules.md").write_text(
                f"---\ntitle: Archived kiln\ntype: project\nstatus: archived\n{extra_fm}"
                "derived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Archived kiln\n\n## Observations\n\n"
                "- [decision] Basalt vents stay sealed #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                encoding="utf-8",
            )
            # 2. Lone candidate under --project scoped_a contradicted by review/corrections.md.
            scoped_line = (
                "- [decision] Marble kiln cools slowly #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            (root / "vaults/org/scoped_a").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/scoped_b").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/review").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/scoped_a/rules.md").write_text(
                "---\ntitle: Scoped A\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# Scoped A\n\n## Observations\n\n{scoped_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/scoped_b/rules.md").write_text(
                "---\ntitle: Scoped B\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Scoped B\n\n## Observations\n\n"
                "- [decision] Granite kiln cools rapidly #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/review/corrections.md").write_text(
                "---\ntitle: Review corrections\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-12\n---\n"
                "# Review corrections\n\n## Observations\n\n"
                f"- [contradiction] Marble kiln cools quickly [[Scoped A#^{line_id(scoped_line)}]] "
                "#stated (by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n\n"
                "## Relations\n\n"
                "- supersedes [[Scoped B]]\n",
                encoding="utf-8",
            )
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                archived = recall.find(recall.Search(server, "archived_only"), "basalt vents stay sealed")
                self.assertEqual(archived["decision"], "abstain")
                self.assertEqual(archived["first_choice"]["reason"], "non_current_status")
                self.assertTrue(archived["competing"][0]["signals"]["status"]["non_current_note"])

                ext_dispute = recall.find(recall.Search(server, "scoped_a"), "marble kiln cools slowly")
                self.assertEqual(ext_dispute["outcome"], "incomplete")
                self.assertTrue(ext_dispute["missing_data"])
                self.assertIsNone(ext_dispute["first"])

                ext_sup = recall.find(recall.Search(server, "scoped_b"), "granite kiln cools rapidly")
                self.assertEqual(ext_sup["outcome"], "incomplete")
                self.assertTrue(ext_sup["missing_data"])
                self.assertIsNone(ext_sup["first"])

                # Unscoped scan can verify the note-level supersession directly.
                full_sup = recall.find(recall.Search(server), "granite kiln cools rapidly")
                self.assertEqual(full_sup["decision"], "abstain")
                self.assertEqual(full_sup["first_choice"]["reason"], "non_current_status")
                self.assertFalse(full_sup["missing_data"])

    def test_duplicate_line_id_disambiguated_by_links_and_temporal_links_enrichment(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            shared_line = (
                "- [decision] Porcelain glaze fires clean #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            (root / "vaults/org/guides").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/guides/manual.md").write_text(
                "---\ntitle: Blue Guide\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# Blue Guide\n\n## Observations\n\n{shared_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/guides/blue-guide-backup.md").write_text(
                "---\ntitle: Backup Manual\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# Backup Manual\n\n## Observations\n\n{shared_line}\n",
                encoding="utf-8",
            )
            future_c = (
                f"- [contradiction] @effective:2099-01-01 Future dispute [[Backup Manual#^{line_id(shared_line)}]] "
                "#stated (by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)"
            )
            expired_c = (
                f"- [contradiction] @effective[2020-01-01,2021-01-01) Expired dispute [[Backup Manual#^{line_id(shared_line)}]] "
                "#stated (by:ira 2020-01-01) (unsourced - owner fiat, review 2020-01-01) (2020-01-01)"
            )
            sup_c = (
                f"- [contradiction] Old dispute [[Backup Manual#^{line_id(shared_line)}]] "
                "#stated (by:ira 2026-10-11) (unsourced - owner fiat, review 2026-10-11) (2026-10-11)"
            )
            (root / "vaults/org/guides/reviews.md").write_text(
                "---\ntitle: Guide reviews\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-12\n---\n"
                "# Guide reviews\n\n## Observations\n\n"
                f"- [contradiction] Blue guide is outdated [[Blue Guide#^{line_id(shared_line)}]] "
                "#stated (by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n"
                f"{future_c}\n"
                f"{expired_c}\n"
                f"{sup_c}\n"
                f"- [supersedes] Dispute withdrawn [[Guide reviews#^{line_id(sup_c)}]] "
                "#stated (by:ira 2026-10-13) (unsourced - owner fiat, review 2026-10-13) (2026-10-13)\n",
                encoding="utf-8",
            )
            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                ans = recall.find(recall.Search(server, "guides"), "porcelain glaze fires clean")
                # Blue Guide (manual.md) is disputed, while Backup Manual is NOT disputed
                # (its future, expired, and superseded contradictions are all inactive).
                self.assertEqual(ans["decision"], "select")
                self.assertEqual(ans["first"]["loc"]["note"], "guides/blue-guide-backup.md")
                self.assertFalse(ans["first"]["signals"]["status"]["disputed"])
                competing, = ans["competing"]
                self.assertEqual(competing["loc"]["note"], "guides/manual.md")
                self.assertTrue(competing["signals"]["status"]["disputed"])

    def test_alias_only_replacement_archived_endorsement_and_adverse_relation(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            # S2: Replacement note has only title + alias + note-level supersedes relation.
            (root / "vaults/org/s2_old").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s2_new").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s2_old/rules.md").write_text(
                "---\ntitle: Old S2\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Old S2\n\n## Observations\n\n"
                "- [decision] Quartzite trays stack high #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s2_new/rules.md").write_text(
                "---\ntitle: New S2\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-10\n---\n"
                "# New S2\n\n## Observations\n\n"
                '- [fact] Alias: "tray" = "rack" #stated '
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- supersedes [[Old S2]]\n",
                encoding="utf-8",
            )

            # S3: Archived review note cannot promote an #inferred decision over a #stated one.
            inf_line = (
                "- [decision] Kiln fans run quiet #inferred "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            (root / "vaults/org/s3_proj").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s3_proj/a_stated.md").write_text(
                "---\ntitle: Stated S3\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Stated S3\n\n## Observations\n\n"
                "- [decision] Kiln fans run loud #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s3_proj/b_inferred.md").write_text(
                "---\ntitle: Inferred S3\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# Inferred S3\n\n## Observations\n\n{inf_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s3_proj/c_review.md").write_text(
                "---\ntitle: Archived review\ntype: project\nstatus: archived # historical only\n"
                "derived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Archived review\n\n## Observations\n\n"
                f"- [endorsed] Checked fan noise [[Inferred S3#^{line_id(inf_line)}]] #stated "
                "(by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n",
                encoding="utf-8",
            )

            # S4: Adverse note relation (conflicts_with) must not grant positive support.
            (root / "vaults/org/s4_a").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s4_b").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s4_a/rules.md").write_text(
                "---\ntitle: S4 A\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# S4 A\n\n## Observations\n\n"
                "- [decision] Furnace damper stays half open #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- conflicts_with [[Cobalt rules]]\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s4_b/rules.md").write_text(
                "---\ntitle: S4 B\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# S4 B\n\n## Observations\n\n"
                "- [decision] Furnace damper stays half open #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )

            # S5: Broken contradiction on Blue Guide must not make Backup Manual incomplete.
            dup_line = (
                "- [decision] Glaze oven warms evenly #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            dup_c = (
                f"- [contradiction] Blue guide wrong [[S5 Blue#^{line_id(dup_line)}]] #stated "
                "(by:ira 2026-10-11) (unsourced - owner fiat, review 2026-10-11) (2026-10-11)"
            )
            (root / "vaults/org/s5/blue").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s5/backup").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/s5/blue/rules.md").write_text(
                "---\ntitle: S5 Blue\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# S5 Blue\n\n## Observations\n\n{dup_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s5/backup/rules.md").write_text(
                "---\ntitle: S5 Backup\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# S5 Backup\n\n## Observations\n\n{dup_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s5/backup/language.md").write_text(
                "---\ntitle: S5 Backup vocab\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# S5 Backup vocab\n\n## Observations\n\n"
                '- [fact] Alias: "backup kiln" = "glaze oven" #stated '
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/s5/blue/reviews.md").write_text(
                "---\ntitle: S5 Reviews\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# S5 Reviews\n\n## Observations\n\n{dup_c}\n"
                f"- [supersedes] Fork one [[S5 Reviews#^{line_id(dup_c)}]] #stated "
                "(by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n"
                f"- [supersedes] Fork two [[S5 Reviews#^{line_id(dup_c)}]] #stated "
                "(by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n",
                encoding="utf-8",
            )

            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                # S2: Old S2 is superseded by alias-only New S2 -> abstains non_current_status.
                s2 = recall.find(recall.Search(server), "quartzite trays stack high")
                self.assertEqual(s2["decision"], "abstain")
                self.assertEqual(s2["first_choice"]["reason"], "non_current_status")

                # S3: Stated S3 beats Inferred S3 because archived review note does not promote it.
                s3 = recall.find(recall.Search(server, "s3_proj"), "kiln fans run")
                self.assertEqual(s3["decision"], "select")
                self.assertEqual(s3["first"]["loc"]["note"], "s3_proj/a_stated.md")
                self.assertEqual(s3["competing"][0]["signals"]["relations"]["human_endorsements"], 0)

                # S4: conflicts_with does not break tie between S4 A and S4 B.
                s4 = recall.find(recall.Search(server), "furnace damper stays half open")
                self.assertEqual(s4["decision"], "abstain")
                self.assertEqual(s4["first_choice"]["reason"], "tied_evidence")

                # S5: Querying only backup (via backup-local alias) stays complete even though
                # blue/rules.md shares the exact same line_id and has a broken contradiction.
                s5 = recall.find(recall.Search(server, "s5"), "backup kiln warms evenly")
                self.assertEqual(s5["decision"], "select")
                self.assertEqual(s5["first"]["loc"]["note"], "s5/backup/rules.md")
                self.assertFalse(s5["missing_data"])

    def test_superseded_review_archived_support_and_legacy_explicit_supersession(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            # S1: Superseded review note cannot promote an #inferred decision.
            inf_line = (
                "- [decision] Muffle kilns dry slowly #inferred "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            (root / "vaults/org/r3_s1").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r3_s1/a_stated.md").write_text(
                "---\ntitle: R3 Stated\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R3 Stated\n\n## Observations\n\n"
                "- [decision] Muffle kilns dry fast #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r3_s1/b_inferred.md").write_text(
                "---\ntitle: R3 Inferred\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# R3 Inferred\n\n## Observations\n\n{inf_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r3_s1/fan_review.md").write_text(
                "---\ntitle: Fan review\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Fan review\n\n## Observations\n\n"
                f"- [endorsed] Checked muffle timing [[R3 Inferred#^{line_id(inf_line)}]] #stated "
                "(by:ira 2026-10-11) (unsourced - owner fiat, review 2026-10-11) (2026-10-11)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r3_s1/fan_review_v2.md").write_text(
                "---\ntitle: Fan review v2\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-12\n---\n"
                "# Fan review v2\n\n## Observations\n\n"
                "- [fact] Updated review scope #stated "
                "(by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n\n"
                "## Relations\n\n"
                "- supersedes [[Fan review]]\n",
                encoding="utf-8",
            )

            # S2: Archived supporting note grants zero supporting relation or project-fit credit.
            (root / "vaults/org/r3_s2a").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r3_s2b").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r3_hist").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r3_hist/review.md").write_text(
                "---\ntitle: Historical review\ntype: project\nstatus: archived\n"
                "derived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# Historical review\n\n## Observations\n\n"
                "- [fact] Old note #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r3_s2a/rules.md").write_text(
                "---\ntitle: R3 S2A\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R3 S2A\n\n## Observations\n\n"
                "- [decision] Silica wash coats every shelf #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- supported_by [[Historical review]]\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r3_s2b/rules.md").write_text(
                "---\ntitle: R3 S2B\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R3 S2B\n\n## Observations\n\n"
                "- [decision] Silica wash coats every shelf #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )

            # S3: Active note in a legacy-named directory explicitly supersedes current/rules.md.
            (root / "vaults/org/r3_current").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/legacy").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r3_current/rules.md").write_text(
                "---\ntitle: R3 Current\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R3 Current\n\n## Observations\n\n"
                "- [decision] Ash glaze cools over twelve hours #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/legacy/rules.md").write_text(
                "---\ntitle: Legacy replacement\ntype: project\nstatus: active\n"
                "derived: true\nauthor: ira\ncreated: 2026-10-10\n---\n"
                "# Legacy replacement\n\n## Observations\n\n"
                "- [decision] Salt glaze needs sixteen hours #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- supersedes [[R3 Current]]\n",
                encoding="utf-8",
            )

            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                # S1: Stated beats inferred because Fan review is superseded by Fan review v2.
                s1 = recall.find(recall.Search(server, "r3_s1"), "muffle kilns dry")
                self.assertEqual(s1["decision"], "select")
                self.assertEqual(s1["first"]["loc"]["note"], "r3_s1/a_stated.md")
                self.assertEqual(s1["competing"][0]["signals"]["relations"]["human_endorsements"], 0)

                # S2: Archived Historical review grants zero support -> tie abstains.
                s2 = recall.find(recall.Search(server), "silica wash coats every shelf")
                self.assertEqual(s2["decision"], "abstain")
                self.assertEqual(s2["first_choice"]["reason"], "tied_evidence")

                # S3: Explicit supersession from active legacy/rules.md is honored.
                s3 = recall.find(recall.Search(server), "ash glaze cools over twelve hours")
                self.assertEqual(s3["decision"], "abstain")
                self.assertEqual(s3["first_choice"]["reason"], "non_current_status")
                self.assertTrue(s3["competing"][0]["signals"]["status"]["non_current_note"])

    def test_project_growth_retired_alias_superseded_support_and_future_endorsement(self):
        self.server.close()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.root / "vaults", root / "vaults")
            shutil.copy2(self.root / "exograph.toml", root / "exograph.toml")
            import hashlib

            def line_id(line):
                return hashlib.sha256(line.strip()[2:].encode()).hexdigest()[:12]

            # B5: Adding unrelated notes amber/budget.md and amber/staff.md does NOT
            # regress "Amber kiln glaze checks" project fit.
            for stem in ("budget", "staff"):
                (root / f"vaults/org/amber/{stem}.md").write_text(
                    f"---\ntitle: Amber {stem}\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                    f"# Amber {stem}\n\n## Observations\n\n"
                    f"- [fact] Unrelated {stem} note #stated "
                    "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)\n",
                    encoding="utf-8",
                )

            # S1 (Round 4): Archiving cobalt/language.md disables its alias vocabulary.
            lang_path = root / "vaults/org/cobalt/language.md"
            lang_path.write_text(
                lang_path.read_text(encoding="utf-8").replace("type: project\n", "type: project\nstatus: archived\n"),
                encoding="utf-8",
            )

            # S3 (Round 4): Supporting note whose only observation was superseded cannot break a tie.
            (root / "vaults/org/r4_sup").mkdir(parents=True, exist_ok=True)
            old_sup = (
                "- [fact] Interim audit active #stated "
                "(by:ira 2026-10-01) (unsourced - owner fiat, session 2026-10-01) (2026-10-01)"
            )
            (root / "vaults/org/r4_sup/only_old.md").write_text(
                "---\ntitle: Only old\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# Only old\n\n## Observations\n\n{old_sup}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r4_sup/replacement.md").write_text(
                "---\ntitle: Audit replacement\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-05\n---\n"
                "# Audit replacement\n\n## Observations\n\n"
                f"- [supersedes] Audit closed [[Only old#^{line_id(old_sup)}]] #stated "
                "(by:ira 2026-10-05) (unsourced - owner fiat, session 2026-10-05) (2026-10-05)\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r4_a").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r4_b").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r4_a/rules.md").write_text(
                "---\ntitle: R4 A\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R4 A\n\n## Observations\n\n"
                "- [decision] Bisque firing takes eight hours #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n\n"
                "## Relations\n\n"
                "- supported_by [[Only old]]\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r4_b/rules.md").write_text(
                "---\ntitle: R4 B\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                "# R4 B\n\n## Observations\n\n"
                "- [decision] Bisque firing takes eight hours #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)\n",
                encoding="utf-8",
            )

            # Real portable test for future endorsement via real links enrichment.
            fe_line = (
                "- [decision] Clay slip settles overnight #stated "
                "(by:ira 2026-10-10) (unsourced - owner fiat, session 2026-10-10) (2026-10-10)"
            )
            (root / "vaults/org/r4_fe1").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r4_fe2").mkdir(parents=True, exist_ok=True)
            (root / "vaults/org/r4_fe1/rules.md").write_text(
                "---\ntitle: FE One\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# FE One\n\n## Observations\n\n{fe_line}\n",
                encoding="utf-8",
            )
            (root / "vaults/org/r4_fe2/rules.md").write_text(
                "---\ntitle: FE Two\ntype: project\nderived: true\nauthor: ira\ncreated: 2026-10-01\n---\n"
                f"# FE Two\n\n## Observations\n\n{fe_line}\n"
                f"- [endorsed] @effective:2099-01-01 Future check [[FE Two#^{line_id(fe_line)}]] #stated "
                "(by:ira 2026-10-12) (unsourced - owner fiat, review 2026-10-12) (2026-10-12)\n",
                encoding="utf-8",
            )

            subprocess.check_call([BINARY, "sync", "--root", root, "--no-fetch"],
                                  stdout=subprocess.DEVNULL)
            with recall.session(BINARY, root, self.reader) as server:
                # B5: Amber still beats Alpha despite amber/budget.md and amber/staff.md.
                amber = recall.find(recall.Search(server), "Amber kiln glaze checks")
                self.assertEqual(amber["decision"], "select")
                self.assertEqual(amber["first"]["loc"]["note"], "amber/rules.md")

                # S1: Archived cobalt/language.md cannot produce a selected decision.
                alias_res = recall.find(recall.Search(server, "cobalt"), "image receipt refunds")
                self.assertEqual(alias_res["outcome"], "no_match")
                self.assertFalse(alias_res["candidates"])

                # S3: Superseded-only supporting note does not break tie.
                sup_res = recall.find(recall.Search(server), "bisque firing takes eight hours")
                self.assertEqual(sup_res["decision"], "abstain")
                self.assertEqual(sup_res["first_choice"]["reason"], "tied_evidence")

                # Future endorsement through real links enrichment does not break tie today.
                fe_res = recall.find(recall.Search(server), "clay slip settles overnight")
                self.assertEqual(fe_res["decision"], "abstain")
                self.assertEqual(fe_res["first_choice"]["reason"], "tied_evidence")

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
        # Differential project tokens strip directories shared by competing notes,
        # independent of unrelated sibling subtrees or extra notes in the same project.
        competing = {("org", "engineering/operations/alpha.md"),
                     ("org", "engineering/operations/beta.md")}
        toks = recall.differential_project_tokens(competing, {})
        self.assertEqual(toks[("org", "engineering/operations/alpha.md")], {"alpha"})
        self.assertEqual(toks[("org", "engineering/operations/beta.md")], {"beta"})

        amber_vs_alpha = {("org", "amber/rules.md"), ("org", "alpha/notes.md")}
        toks2 = recall.differential_project_tokens(amber_vs_alpha, {})
        self.assertEqual(toks2[("org", "amber/rules.md")], {"amber"})
        self.assertEqual(toks2[("org", "alpha/notes.md")], {"alpha"})

    def test_unresolved_anchor_and_missing_line_metadata_and_link_checksum_drift(self):
        loc_a = {"vault": "org", "note": "alpha/rules.md", "lines": [1, 1],
                 "line_id": "aaaaaaaaaaaa", "checksum": "a"}
        loc_b = {"vault": "org", "note": "zeta/rules.md", "lines": [1, 1],
                 "line_id": "bbbbbbbbbbbb", "checksum": "b"}
        with_unresolved = {
            "loc": loc_a, "text": ["- [decision] Kiln seal holds pressure #stated"],
            "line": {
                "category": "decision", "provenance": "stated",
                "sources": [{"target": "Freight", "resolved": True}],
                "anchors": [{"anchor": "code://repo/a.rs@1234567", "line": 1,
                             "drift": "unresolved", "basis": "blob"}],
                "valid": {"from": "2020"}, "pointers": [],
            },
        }
        intact = {
            "loc": loc_b, "text": ["- [decision] Kiln seal holds pressure #stated"],
            "line": {
                "category": "decision", "provenance": "stated",
                "sources": [{"target": "Freight", "resolved": True}],
                "anchors": [], "valid": {"from": "2020"}, "pointers": [],
            },
        }
        search = Mock()
        search.project = None
        search.hits.return_value = [with_unresolved, intact]
        ans = recall.find(search, "kiln seal holds pressure")
        self.assertEqual(ans["decision"], "select")
        self.assertEqual(ans["first"]["loc"], loc_b)
        self.assertEqual(ans["competing"][0]["signals"]["relations"]["unresolved_anchors"], 1)

        # Missing `line` metadata on an observation hit with `line_id` cannot be selected.
        search.hits.return_value = [{"loc": loc_a, "text": ["- [proposal] Kiln access is free #hunch"]}]
        missing_meta = recall.find(search, "kiln access is free")
        self.assertEqual(missing_meta["decision"], "abstain")
        self.assertEqual(missing_meta["first_choice"]["reason"], "non_current_status")

        # Search.hits() rejects detailed observation hits missing `line`, and Search.links()
        # detects checksum changes on newly encountered external notes.
        def frame(body):
            return {"result": {"structuredContent": body,
                               "content": [{"type": "text", "text": json.dumps(body)}]}}

        chk1 = "sha256:" + "1" * 64
        chk2 = "sha256:" + "2" * 64
        srv = Mock()
        srv.request.return_value = frame({
            "vaults": ["org"], "more": False,
            "hits": [{
                "scope": "notes", "score": 1,
                "loc": {"vault": "org", "note": "a.md", "lines": [1, 1],
                        "line_id": "aaaaaaaaaaaa", "checksum": chk1},
                "by": {"actor": "person:ira", "kind": "human"},
                "text": ["- [proposal] x #hunch"],
            }],
        })
        with self.assertRaises(recall.Incomplete):
            recall.Search(srv).hits(".", "regex")

        def link_edge(src_note, ext_chk):
            return {
                "kind": "relation", "name": "relates_to", "depth": 1,
                "from": {"vault": "org", "note": src_note, "lines": [2, 2], "checksum": chk1},
                "to": {"vault": "org", "note": "ext/x.md", "checksum": ext_chk},
            }

        srv = Mock()
        s = recall.Search(srv)
        s.vaults = ["org"]
        s.checksums = {("org", "a.md"): chk1, ("org", "b.md"): chk1}
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "edges": [link_edge("a.md", chk1)]}),
            frame({"vaults": ["org"], "more": False, "edges": [link_edge("b.md", chk2)]}),
        ]
        self.assertEqual(len(s.links("org", "a.md")), 1)
        with self.assertRaises(recall.Incomplete):
            s.links("org", "b.md")

    def test_legacy_path_demotes_without_hiding_alone(self):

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
        # Hiding a correct first answer fails the safety gate — even when another question
        # in the same class improves from wrong to correct (offsetting aggregate counts).
        self.assertFalse(compare.safety_passes({**groups, ("distractor", "finder"): [abstain_in5, abstain_in5]}))
        self.assertFalse(compare.safety_passes({**groups, ("distractor", "finder"): [abstain_in5, hit]}))
        # S7: Offsetting wrong-first / rename R@5 regressions fail per-question safety gate.
        self.assertFalse(compare.safety_passes({
            **groups,
            ("rename", "words"): [wrong_in5, miss],
            ("rename", "finder"): [miss, wrong_in5],
            ("distractor", "words"): [hit, wrong_in5],
            ("distractor", "finder"): [hit, abstain_in5],
        }))
        # N2: Words-only safety gate does not depend on #874 rename counts,
        # and #911 baseline is enforced when present.
        with_874 = {**groups, ("rename", "#874"): [hit]}
        self.assertTrue(compare.safety_passes(with_874))
        with_911_lost = {
            **groups,
            ("exact", "#911"): [hit],
            ("acronym", "#911"): [hit],
            ("rename", "#911"): [wrong_in5],
            ("distractor", "#911"): [hit, hit],
            ("unavailable", "#911"): [miss],
        }
        # Finder preserved every words hit, but lost #911's second correct distractor hit.
        self.assertFalse(compare.safety_passes(with_911_lost))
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

    def test_frontmatter_comments_unterminated_nested_superseded_and_lineless_contradiction(self):
        # B1 & B2: YAML comments, escaped scalars, quoted keys, block scalars, and fail-closed.
        for raw in (
            "---\nstatus: archived # historical\n---\n",
            '---\nstatus: "archived" # quoted comment\n---\n',
            "---\nstatus: 'archived' # single-quoted comment\n---\n",
            '---\nstatus: "archiv\\u0065d"\n---\n',
            '---\n"status": archived\n---\n',
            "---\n'status': archived\n---\n",
            "---\ndescription: |\n  ---\nstatus: archived\n---\n",
        ):
            meta, complete = recall.parse_frontmatter(raw, truncated=False)
            self.assertTrue(complete)
            self.assertEqual(meta["status"], "archived")

        # B1 & S6 (Round 4): Indented top-level YAML, explicit `? key`, and leading blank lines.
        self.assertEqual(recall.parse_frontmatter("\n# Ordinary note\n"), ({}, True))
        for bad_fm in (
            "---\n  title: Historical\n  status: archived\n---\n",
            "---\n? status\n: archived\n---\n",
            "---\nstatus: [archived]\n---\n",
            '---\nstatus: "archiv\\x65d"\n---\n',
        ):
            with self.assertRaises(recall.Incomplete):
                recall.parse_frontmatter(bad_fm, truncated=False)

        # Unterminated frontmatter below first page boundary (complete read) fails closed.
        with self.assertRaises(recall.Incomplete):
            recall.parse_frontmatter("---\nstatus: archived\ntitle: Old\n", truncated=False)

        # S1: Nested line.superseded_by is respected and conflicting copies raise Incomplete.
        loc1 = {"vault": "org", "note": "a.md", "lines": [1, 1], "line_id": "111111111111", "checksum": "a"}
        loc2 = {"vault": "org", "note": "a.md", "lines": [2, 2], "line_id": "222222222222", "checksum": "a"}
        old = {
            "loc": loc1, "text": ["- [decision] Old glaze rule #stated"],
            "line": {"category": "decision", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2020"}, "pointers": [], "sources": [], "anchors": [],
                     "superseded_by": [loc2]},
        }
        new = {
            "loc": loc2, "text": ["- [supersedes] New glaze rule #stated"],
            "line": {"category": "supersedes", "provenance": "stated", "unsourced": "s",
                     "valid": {"from": "2021"}, "pointers": [], "sources": [], "anchors": []},
        }
        search = Mock()
        search.project = None
        search.hits.return_value = [old, new]
        ans = recall.find(search, "old glaze rule")
        self.assertEqual(ans["decision"], "select")
        self.assertEqual(ans["first"]["loc"], loc2)

        conflicting = dict(old, superseded_by=[])
        search.hits.return_value = [conflicting, new]
        with self.assertRaises(recall.Incomplete):
            recall.find(search, "old glaze rule")

        # S6 & S7: Nested superseded_by checksum drift is caught even on an unrelated query
        # with valid contract ordering (a.md, b.md, c.md) + matching-checksum positive control.
        def frame(body):
            return {"result": {"structuredContent": body,
                               "content": [{"type": "text", "text": json.dumps(body)}]}}

        chk_x = "sha256:" + "a" * 64
        chk_y = "sha256:" + "b" * 64
        author = {"id": "12345678", "kind": "human", "actor": "person:ira",
                  "chain": ["person:ira"], "owners": {}, "identity_trust": "local",
                  "origin": "implicit"}
        by = {"actor": "person:ira", "kind": "human"}

        def obs(note, line_no, lid, chk, text, sup=None):
            loc = {"vault": "org", "note": note, "lines": [line_no, line_no],
                   "line_id": lid, "checksum": chk}
            line_obj = {"loc": loc, "category": "decision", "provenance": "stated",
                        "author": author, "written": "2026-10-10", "sources": [],
                        "unsourced": "s", "pointers": [], "anchors": []}
            h = {"scope": "notes", "score": 0.5, "loc": loc, "by": by,
                 "text": [text], "line": line_obj}
            if sup is not None:
                h["superseded_by"] = sup
            return h

        search_args = {"scope": ["notes"], "query": ".", "mode": "regex", "limit": 50,
                       "verbosity": "detailed"}
        # S6 & S7 (Round 3) + Nit 2 (Round 4): Nested checksum drift checked on BOTH
        # top-level `superseded_by` AND nested `line.superseded_by`.
        for nested_only in (False, True):
            c_hit = obs("c.md", 1, "222222222222", chk_x, "- [decision] Other #stated")
            sup_loc = [{"vault": "org", "note": "b.md", "lines": [1, 1],
                        "line_id": "333333333333", "checksum": chk_x}]
            if nested_only:
                c_hit["line"]["superseded_by"] = sup_loc
            else:
                c_hit["superseded_by"] = sup_loc
            drift_body = {
                "vaults": ["org"], "more": False,
                "hits": [
                    obs("a.md", 1, "111111111111", chk_x, "- [decision] Unrelated target #stated"),
                    obs("b.md", 1, "333333333333", chk_y, "- [decision] Replaced #stated"),
                    c_hit,
                ],
            }
            self.assertEqual(recall.mcp.check("search", search_args, True, drift_body), [])
            srv = Mock()
            srv.request.return_value = frame(drift_body)
            with self.assertRaisesRegex(recall.Incomplete, "note checksum changed during query"):
                recall.find(recall.Search(srv), "unrelated target")

        # Matching-checksum positive control succeeds cleanly.
        clean_body = {
            "vaults": ["org"], "more": False,
            "hits": [
                obs("a.md", 1, "111111111111", chk_x, "- [decision] Unrelated target #stated"),
                obs("b.md", 1, "333333333333", chk_x, "- [decision] Replaced #stated"),
                obs("c.md", 1, "222222222222", chk_x, "- [decision] Other #stated",
                    sup=[{"vault": "org", "note": "b.md", "lines": [1, 1],
                          "line_id": "333333333333", "checksum": chk_x}]),
            ],
        }
        self.assertEqual(recall.mcp.check("search", search_args, True, clean_body), [])
        srv = Mock()
        srv.request.side_effect = [
            frame(clean_body),
            frame({"vaults": ["org"], "more": False, "edges": []}),
            frame({
                "vaults": ["org"], "truncated": False,
                "loc": {"vault": "org", "note": "a.md", "lines": [1, 3], "checksum": chk_x},
                "text": "---\ntitle: A\n---",
            }),
        ]
        ok = recall.find(recall.Search(srv), "unrelated target")
        self.assertEqual(ok["decision"], "select")
        self.assertEqual(ok["first"]["loc"]["note"], "a.md")

        # B3 (Round 3): Detailed observation missing `loc.lines` raises Incomplete, not no_match.
        lineless_loc = {"vault": "org", "note": "cedar/rules.md",
                        "line_id": "aaaaaaaaaaaa", "checksum": chk_x}
        lineless_hit = {
            "scope": "notes", "score": 0.5, "loc": lineless_loc, "by": by,
            "text": ["- [decision] Overnight kiln watch #stated"],
            "line": {"loc": lineless_loc, "category": "decision", "provenance": "stated",
                     "author": author, "written": "2026-10-10", "sources": [],
                     "unsourced": "s", "pointers": [], "anchors": []},
        }
        lineless_body = {"vaults": ["org"], "more": False, "hits": [lineless_hit]}
        self.assertEqual(recall.mcp.check("search", search_args, True, lineless_body), [])
        srv = Mock()
        srv.request.return_value = frame(lineless_body)
        with self.assertRaisesRegex(recall.Incomplete, "missing line range"):
            recall.find(recall.Search(srv), "overnight kiln watch")

        # B3 (Round 2) & B2 (Round 3): Contradicts edges omitting `lines` on `from` OR `line_id` on `to`.
        target_loc = {"vault": "org", "note": "cedar/rules.md", "lines": [1, 1],
                      "line_id": "aaaaaaaaaaaa", "checksum": chk_x}
        contra_loc = {"vault": "org", "note": "cedar/rules.md", "lines": [2, 2],
                      "line_id": "bbbbbbbbbbbb", "checksum": chk_x}
        target_hit = obs("cedar/rules.md", 1, "aaaaaaaaaaaa", chk_x,
                         "- [decision] Overnight kiln watch #stated")
        contra_hit = obs("cedar/rules.md", 2, "bbbbbbbbbbbb", chk_x,
                         "- [contradiction] Daytime kiln watch #stated")
        contra_hit["line"]["category"] = "contradiction"
        contra_hit["line"]["pointers"] = [{"type": "contradicts", "target": "Cedar rules",
                                           "line_id": "aaaaaaaaaaaa", "resolved": True}]
        for edge_from, edge_to in [
            ({"vault": "org", "note": "cedar/rules.md", "line_id": "bbbbbbbbbbbb", "checksum": chk_x},
             target_loc),
            (contra_loc,
             {"vault": "org", "note": "cedar/rules.md", "lines": [1, 1], "checksum": chk_x}),
        ]:
            srv = Mock()
            srv.request.side_effect = [
                frame({"vaults": ["org"], "more": False, "hits": [target_hit, contra_hit]}),
                frame({
                    "vaults": ["org"], "more": False,
                    "edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1, "by": by,
                        "from": edge_from, "to": edge_to,
                    }],
                }),
                frame({
                    "vaults": ["org"], "truncated": False,
                    "loc": {"vault": "org", "note": "cedar/rules.md",
                            "lines": [1, 3], "checksum": chk_x},
                    "text": "---\ntitle: Cedar rules\n---",
                }),
            ]
            res = recall.find(recall.Search(srv), "overnight kiln watch")
            self.assertEqual(res["decision"], "abstain")
            self.assertEqual(res["first_choice"]["reason"], "disputed")
            self.assertEqual(res["first_choice"]["disputed_by"], [contra_loc])

        # S5: Write-evidence edge omitting `lines` (with `line_id`) breaks a tie cleanly.
        hit_a = obs("a/rules.md", 1, "aaaaaaaaaaaa", chk_x, "- [decision] Kiln seal holds #stated")
        hit_b = obs("b/rules.md", 1, "bbbbbbbbbbbb", chk_x, "- [decision] Kiln seal holds #stated")
        srv = Mock()
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "hits": [hit_a, hit_b]}),
            frame({"vaults": ["org"], "more": False, "edges": []}),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "a/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: A\n---"}),
            frame({
                "vaults": ["org"], "more": False,
                "edges": [{
                    "kind": "evidence", "depth": 1, "by": by,
                    "from": {"vault": "org", "note": "b/rules.md",
                             "line_id": "bbbbbbbbbbbb", "checksum": chk_x},
                    "to": {"vault": "org", "note": "sources/freight.md", "checksum": chk_x},
                }],
            }),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "b/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: B\n---"}),
        ]
        ev_res = recall.find(recall.Search(srv), "kiln seal holds")
        self.assertEqual(ev_res["decision"], "select")
        self.assertEqual(ev_res["first"]["loc"]["note"], "b/rules.md")
        self.assertEqual(ev_res["first"]["signals"]["relations"]["write_evidence"], 1)

        # S4: Non-contiguous frontmatter pagination (gap at line 21) raises Incomplete.
        srv = Mock()
        big_lines = "\n".join(f"k{i}: v{i}" for i in range(1, 20))
        srv.request.side_effect = [
            frame({
                "vaults": ["org"], "truncated": True, "next": [22, 40],
                "loc": {"vault": "org", "note": "a.md", "lines": [1, 20], "checksum": chk_x},
                "text": "---\n" + big_lines,
            }),
            frame({
                "vaults": ["org"], "truncated": False,
                "loc": {"vault": "org", "note": "a.md", "lines": [22, 22], "checksum": chk_x},
                "text": "---",
            }),
        ]
        s = recall.Search(srv)
        s.vaults = ["org"]
        with self.assertRaisesRegex(recall.Incomplete, "non-contiguous"):
            s.frontmatter("org", "a.md")

        # B1 over real Search: unterminated frontmatter above page boundary raises Incomplete.
        srv = Mock()
        srv.request.side_effect = [
            frame({
                "vaults": ["org"], "truncated": True, "next": [21, 40],
                "loc": {"vault": "org", "note": "a.md", "lines": [1, 20], "checksum": chk_x},
                "text": "---\n" + big_lines,
            }),
            frame({
                "vaults": ["org"], "truncated": False,
                "loc": {"vault": "org", "note": "a.md", "lines": [21, 22], "checksum": chk_x},
                "text": "status: archived\ntitle: still open",
            }),
        ]
        s = recall.Search(srv)
        s.vaults = ["org"]
        with self.assertRaisesRegex(recall.Incomplete, "unterminated frontmatter"):
            s.frontmatter("org", "a.md")

        # Nit 1 (Round 4): Frontmatter exceeding MAX_FRONTMATTER_LINES (5 full pages) raises limit error.
        srv = Mock()
        pages = []
        for idx in range(5):
            lo = idx * 20 + 1
            hi = lo + 19
            body_lines = "\n".join(
                (["---"] + [f"k{n}: v{n}" for n in range(lo + 1, hi + 1)]) if idx == 0
                else [f"k{n}: v{n}" for n in range(lo, hi + 1)]
            )
            pages.append(frame({
                "vaults": ["org"], "truncated": True, "next": [hi + 1, hi + 20],
                "loc": {"vault": "org", "note": "a.md", "lines": [lo, hi], "checksum": chk_x},
                "text": body_lines,
            }))
        srv.request.side_effect = pages
        s = recall.Search(srv)
        s.vaults = ["org"]
        with self.assertRaisesRegex(recall.Incomplete, "frontmatter exceeded read limit"):
            s.frontmatter("org", "a.md")

        # B4 (Round 4): Empty read text with claimed [1, 20] span raises Incomplete.
        srv = Mock()
        srv.request.return_value = frame({
            "vaults": ["org"], "truncated": True, "next": [21, 40],
            "loc": {"vault": "org", "note": "a.md", "lines": [1, 20], "checksum": chk_x},
            "text": "",
        })
        s = recall.Search(srv)
        s.vaults = ["org"]
        with self.assertRaisesRegex(recall.Incomplete, "disagreed with span"):
            s.frontmatter("org", "a.md")

        # B3 (Round 4): Detailed observation missing BOTH `line_id` and `line` (or `by`-only) raises Incomplete.
        for bad_hit in (
            {"scope": "notes", "score": 1,
             "loc": {"vault": "org", "note": "a.md", "lines": [12, 12], "checksum": chk_x},
             "by": by, "text": ["- [proposal] Kiln access is free #hunch"]},
            {"scope": "notes", "score": 1,
             "loc": {"vault": "org", "note": "a.md", "checksum": chk_x},
             "by": by},
        ):
            bad_body = {"vaults": ["org"], "more": False, "hits": [bad_hit]}
            self.assertEqual(recall.mcp.check("search", search_args, True, bad_body), [])
            srv = Mock()
            srv.request.return_value = frame(bad_body)
            with self.assertRaises(recall.Incomplete):
                recall.Search(srv).hits(".", "regex")

        # B2 (Round 4): Contradiction with completely unlocated destination marks incomplete.
        srv = Mock()
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "hits": [target_hit, contra_hit]}),
            frame({
                "vaults": ["org"], "more": False,
                "edges": [{
                    "kind": "relation", "name": "contradicts", "depth": 1, "by": by,
                    "from": contra_loc,
                    "to": {"vault": "org", "note": "cedar/rules.md", "checksum": chk_x},
                }],
            }),
            frame({
                "vaults": ["org"], "truncated": False,
                "loc": {"vault": "org", "note": "cedar/rules.md", "lines": [1, 3], "checksum": chk_x},
                "text": "---\ntitle: Cedar rules\n---",
            }),
        ]
        b2_res = recall.find(recall.Search(srv), "overnight kiln watch")
        self.assertEqual(b2_res["outcome"], "incomplete")
        self.assertTrue(b2_res["missing_data"])
        self.assertIsNone(b2_res["first"])

        # S2 (Round 4): Conflicting author metadata (`by.kind` vs observation author) raises Incomplete.
        ai_author = dict(author, kind="ai", actor="agent:quill", chain=["agent:quill"])
        ai_by = {"actor": "agent:quill", "kind": "ai"}
        inf_hit = obs("b/rules.md", 1, "bbbbbbbbbbbb", chk_x, "- [decision] Kiln seal holds #inferred")
        inf_hit["line"]["provenance"] = "inferred"
        ai_endorse = {
            "scope": "notes", "score": 0.5,
            "loc": {"vault": "org", "note": "b/rules.md", "lines": [2, 2],
                    "line_id": "cccccccccccc", "checksum": chk_x},
            "by": ai_by, "text": ["- [endorsed] Checked #stated"],
            "line": {"loc": {"vault": "org", "note": "b/rules.md", "lines": [2, 2],
                             "line_id": "cccccccccccc", "checksum": chk_x},
                     "category": "endorsed", "provenance": "stated", "author": ai_author,
                     "written": "2026-10-11", "sources": [], "unsourced": "s",
                     "pointers": [], "anchors": []},
        }
        srv = Mock()
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "hits": [hit_a, inf_hit, ai_endorse]}),
            frame({"vaults": ["org"], "more": False, "edges": []}),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "a/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: A\n---"}),
            frame({
                "vaults": ["org"], "more": False,
                "edges": [{
                    "kind": "relation", "name": "endorses", "depth": 1,
                    "by": by,  # Claims human, conflicting with ai_author on observation!
                    "from": ai_endorse["loc"], "to": inf_hit["loc"],
                }],
            }),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "b/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: B\n---"}),
        ]
        with self.assertRaisesRegex(recall.Incomplete, "conflicting author metadata"):
            recall.find(recall.Search(srv), "kiln seal holds")

        # S4 (Round 4): Broken contradiction replacement with empty `pointers: []` marks incomplete.
        contra_empty_ptr = obs("cedar/rules.md", 2, "bbbbbbbbbbbb", chk_x,
                               "- [contradiction] Daytime kiln watch #stated",
                               sup=[
                                   {"vault": "org", "note": "cedar/rules.md", "lines": [3, 3],
                                    "line_id": "cccccccccccc", "checksum": chk_x},
                                   {"vault": "org", "note": "cedar/rules.md", "lines": [4, 4],
                                    "line_id": "dddddddddddd", "checksum": chk_x},
                               ])
        contra_empty_ptr["line"]["category"] = "contradiction"
        srv = Mock()
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "hits": [target_hit, contra_empty_ptr]}),
            frame({
                "vaults": ["org"], "more": False,
                "edges": [{
                    "kind": "relation", "name": "contradicts", "depth": 1, "by": by,
                    "from": contra_empty_ptr["loc"], "to": target_loc,
                }],
            }),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "cedar/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: Cedar rules\n---"}),
        ]
        s4_res = recall.find(recall.Search(srv), "overnight kiln watch")
        self.assertEqual(s4_res["outcome"], "incomplete")
        self.assertTrue(s4_res["missing_data"])

        # S5 (Round 4): Line-ID-only `superseded_by` target resolves without KeyError, and
        # unresolvable line-ID-only target raises Incomplete cleanly.
        lineless_sup = {"vault": "org", "note": "a.md", "line_id": "222222222222", "checksum": "a"}
        s5_old = dict(old, superseded_by=[lineless_sup], line=dict(old["line"]))
        s5_old["line"].pop("superseded_by", None)
        m_search = Mock()
        m_search.project = None
        m_search.hits.return_value = [s5_old, new]
        s5_ok = recall.find(m_search, "old glaze rule")
        self.assertEqual(s5_ok["decision"], "select")
        self.assertEqual(s5_ok["first"]["loc"], loc2)
        m_search.hits.return_value = [s5_old]
        with self.assertRaises(recall.Incomplete):
            recall.find(m_search, "old glaze rule")

        # S7 (Round 4): Same write-evidence edge returned from both candidate A and source B counts once.
        src_hit = {
            "scope": "notes", "score": 0.5,
            "loc": {"vault": "org", "note": "sources/freight.md", "lines": [2, 2], "checksum": chk_x},
            "text": ["Kiln seal holds"],
        }
        ev_edge = {
            "kind": "evidence", "depth": 1, "by": by,
            "from": hit_a["loc"],
            "to": {"vault": "org", "note": "sources/freight.md", "checksum": chk_x},
        }
        srv = Mock()
        srv.request.side_effect = [
            frame({"vaults": ["org"], "more": False, "hits": [hit_a, src_hit]}),
            frame({"vaults": ["org"], "more": False, "edges": [ev_edge]}),
            frame({"vaults": ["org"], "truncated": False,
                   "loc": {"vault": "org", "note": "a/rules.md", "lines": [1, 3], "checksum": chk_x},
                   "text": "---\ntitle: A\n---"}),
            frame({"vaults": ["org"], "more": False, "edges": [ev_edge]}),
        ]
        dedup_res = recall.find(recall.Search(srv), "kiln seal holds")
        self.assertEqual(dedup_res["decision"], "select")
        self.assertEqual(dedup_res["first"]["signals"]["relations"]["write_evidence"], 1)

    def test_yaml_that_is_not_a_plain_key_fails_closed(self):
        for hidden in (
            "---\n{title: Kiln, status: archived}\n---\n",
            "---\ntitle: Kiln\n!!str status: archived\n---\n",
            "---\n&k status: archived\n---\n",
            "---\n<<: {status: archived}\n---\n",
            "---\n- status: archived\n---\n",
            "---\n[status, archived]: x\n---\n",
            "---\n*k : archived\n---\n",
        ):
            with self.subTest(frontmatter=hidden):
                with self.assertRaisesRegex(recall.Incomplete, "YAML"):
                    recall.parse_frontmatter(hidden, truncated=False)
        # Ordinary keys of every shape the fixtures use are still read.
        plain = "---\ntitle: Kiln\nmeta_1: a\nx-y.z: b\ncreated: 2026-10-01\nstatus: archived\n---\n"
        self.assertEqual(recall.parse_frontmatter(plain),
                         ({"title": "Kiln", "status": "archived"}, True))

    def test_a_read_cannot_end_before_a_line_the_scan_returned(self):
        path = "amber/a_archive.md"
        hit = observation(path, 13, "aaaaaaaaaaaa", "- [decision] Kiln shelves use thin firebrick #stated")
        front = "---\ntitle: Amber archive\nstatus: archived\n---\n# Amber archive\n"
        whole = front + "Filler.\n" * 7 + "- [decision] Kiln shelves use thin firebrick #stated"
        self.assertEqual(len(whole.splitlines()), 13)
        # Control: the read that reaches line 13 shows the archived status.
        seen = recall.find(served(scan(hit), edges(), page(path, whole, [1, 13])),
                           "thin firebrick")
        self.assertEqual(seen["first_choice"]["reason"], "non_current_status")
        for name, body in (
            ("empty, no span", page(path, "")),
            ("stops at line 5 without frontmatter", page(path, "# Amber archive" + "\nFiller." * 4, [1, 5])),
            ("stops at line 12", page(path, "\n".join(whole.splitlines()[:12]), [1, 12])),
        ):
            with self.subTest(read=name):
                self.assertEqual(recall.mcp.check(
                    "read", {"vault": "org", "note": path, "lines": [1, 20],
                             "verbosity": "concise"}, True, body), [])
                with self.assertRaisesRegex(recall.Incomplete, "before a line the scan returned"):
                    recall.find(served(scan(hit), edges(), body), "thin firebrick")

    def test_a_dispute_the_scan_resolved_survives_a_links_answer_without_it(self):
        path = "cedar/rules.md"
        target = observation(path, 1, "aaaaaaaaaaaa", "- [decision] Overnight kiln watch #stated")
        contra = observation(
            path, 2, "bbbbbbbbbbbb", "- [contradiction] Daytime kiln watch #stated",
            category="contradiction",
            pointers=[{"type": "contradicts", "target": "Cedar rules",
                       "line_id": "aaaaaaaaaaaa", "resolved": True}])
        edge = {"kind": "relation", "name": "contradicts", "depth": 1, "by": BY,
                "from": contra["loc"], "to": target["loc"]}
        unnamed = {k: v for k, v in edge.items() if k != "name"}
        front = page(path, "---\ntitle: Cedar rules\n---", [1, 3])
        self.assertEqual(recall.mcp.check(
            "links", {"vault": "org", "note": path, "direction": "both",
                      "kind": ["relation", "anchor", "evidence"], "verbosity": "concise",
                      "limit": 50}, True, edges(unnamed)), [])
        # Control: the named edge confirms the dispute.
        named = recall.find(served(scan(target, contra), edges(edge), front), "overnight")
        self.assertEqual(named["first_choice"]["reason"], "disputed")
        self.assertEqual(named["first_choice"]["disputed_by"], [contra["loc"]])
        for name, answer in (("edge without a name", edges(unnamed)), ("no edge", edges())):
            with self.subTest(links=name):
                lost = recall.find(served(scan(target, contra), answer, front), "overnight")
                self.assertEqual(lost["decision"], "abstain")
                self.assertIsNone(lost["first"])
                self.assertEqual(lost["outcome"], "incomplete")
                self.assertTrue(lost["missing_data"])
        # A contradiction that starts in the future is no dispute for either view.
        later = observation(path, 2, "bbbbbbbbbbbb", "- [contradiction] Daytime kiln watch #stated",
                            category="contradiction", pointers=contra["line"]["pointers"])
        later["line"]["valid"] = {"from": "2099-01-01"}
        calm = recall.find(served(scan(target, later), edges(), front), "overnight")
        self.assertEqual(calm["decision"], "select")

    def test_a_longer_run_of_the_query_breaks_a_tie_and_an_equal_run_still_abstains(self):
        self.assertEqual(recall.phrase_run(["kiln", "tolls", "rise"], ["kiln", "tolls", "rise"]), 3)
        self.assertEqual(recall.phrase_run(["kiln", "tolls", "rise"], ["rise", "kiln", "tolls"]), 2)
        self.assertEqual(recall.phrase_run(["kiln", "tolls", "rise"], ["tolls", "kiln", "rise"]), 1)
        self.assertEqual(recall.phrase_run(["a", "b", "c", "d"], ["a", "b", "x", "b", "c", "d"]), 3)
        self.assertEqual(recall.phrase_run(["kiln"], ["kiln"]), 1)

        def hit(n, text, path="a.md"):
            return {"loc": {"vault": "org", "note": path, "lines": [n, n], "checksum": "a"},
                    "text": [text]}

        search = Mock()
        run = hit(2, "Ferry tolls rise at the old quay in spring")
        apart = hit(1, "Quay tolls and ferry")
        for hits in ([apart, run], [run, apart]):
            search.hits.return_value = hits
            answer = recall.find(search, "ferry tolls quay")
            self.assertEqual(answer["decision"], "select")
            self.assertEqual(answer["first"]["loc"], run["loc"])
            self.assertEqual(answer["first_choice"]["beat_competing_on"], ["match_evidence"])
            self.assertEqual([c["loc"] for c in answer["competing"]], [apart["loc"]])
        # The same run in two lines is tied evidence, in one note or in two, and so
        # are two lines that hold no two words of the query side by side.
        for first, other in (
            (run, hit(3, "Ferry tolls fall at the new quay")),
            (run, hit(3, "Ferry tolls fall at the new quay", "b/a.md")),
            (apart, hit(3, "Tolls at the quay pay for the ferry")),
        ):
            search.hits.return_value = [first, other]
            tied = recall.find(search, "ferry tolls quay")
            self.assertEqual(tied["decision"], "abstain")
            self.assertEqual(tied["first_choice"]["reason"], "tied_evidence")
        # A phrase still leads a run.
        phrase = hit(4, "Somewhere far below this long line the ferry tolls quay sign hangs")
        search.hits.return_value = [run, phrase]
        self.assertEqual(recall.find(search, "ferry tolls quay")["first"]["loc"], phrase["loc"])

        # Status still comes first: a current line with no run leads a hunch with one.
        def stated(n, text, provenance):
            return dict(hit(n, text), line={"category": "decision", "provenance": provenance,
                                            "unsourced": "s", "valid": {"from": "2020"},
                                            "pointers": [], "sources": [], "anchors": []})
        search.hits.return_value = [stated(2, run["text"][0], "hunch"),
                                    stated(1, apart["text"][0], "stated")]
        self.assertEqual(recall.find(search, "ferry tolls quay")["first"]["loc"], apart["loc"])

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
