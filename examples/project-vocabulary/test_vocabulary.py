"""Set EXOGRAPH to the portable binary."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import evaluate
import vocabulary
from vocabulary import HERE, Incomplete, Search, find, lookup, session

BINARY = os.environ.get("EXOGRAPH", "exograph")


def spots(candidates):
    return [(c["loc"]["note"], c["loc"]["lines"][0]) for c in candidates]


class Portable(unittest.TestCase):
    def setUp(self):
        self.root, self.bare, self.reader, self.cases = self.enterContext(
            evaluate.roots(BINARY, "development"))
        self.server = self.enterContext(session(BINARY, self.root, self.reader))

    def ask(self, question, project=None, server=None):
        return lookup(Search(server or self.server, project), question)

    def status(self, question, project="booking"):
        return [(t["means"], t["status"]) for t in self.ask(question, project)["terms"]]

    def sync(self):
        subprocess.check_call([BINARY, "sync", "--root", self.root, "--no-fetch"],
                              stdout=subprocess.DEVNULL)

    def test_development(self):
        expected = {"D03": ["seat hold"], "D04": ["standby queue"], "D05": ["folding bench"],
                    "D06": ["void manifest entry"],
                    "D11": ["fare class change", "standby queue"]}
        with session(BINARY, self.bare, self.reader) as bare:
            for ident, kind, project, question, pin in self.cases:
                with self.subTest(ident):
                    answer = self.ask(question, project)
                    self.assertIsNone(answer["current_answer"])
                    self.assertIsNone(answer["withheld"])
                    self.assertEqual(answer["candidates"],
                                     find(Search(bare, project), question)["candidates"])
                    if ident in expected:
                        self.assertEqual(answer["candidates"], [])
                        hit, = answer["assisted"]
                        self.assertEqual(spots([hit]), [pin[1:]])
                        term, = hit["terms"]
                        self.assertIn(term["said"], question)
                        self.assertIn(term["means"], hit["searched"])
                        self.assertEqual([t["means"] for t in answer["terms"]], expected[ident])
                        self.assertEqual(answer["ambiguous"], ident == "D11")
                        for term in answer["terms"]:
                            source, = term["origin"]["sources"]
                            self.assertEqual(source["target"], "Support calls 2026-10-02")
                            self.assertEqual(term["origin"]["by"], ["person:noor"])
                            self.assertRegex(term["loc"]["line_id"], "^[0-9a-f]{12}$")
                    else:
                        self.assertEqual(answer["assisted"], [])
                        found = [] if kind == "unavailable" or ident == "D07" else [pin[1:]]
                        self.assertEqual(spots(answer["candidates"]), found)

    def test_an_ambiguous_term_shows_every_meaning(self):
        answer = self.ask("upgrade", "booking")
        self.assertTrue(answer["ambiguous"])
        self.assertEqual({h["terms"][0]["means"]: h["loc"]["lines"][0]
                          for h in answer["assisted"]},
                         {"fare class change": 19, "standby queue": 14})
        self.assertTrue(all(t["ambiguous"] for t in answer["terms"]))

    def test_set_aside_terms_are_shown_and_not_used(self):
        self.assertEqual(self.status("ghost ticket"), [("zero fare ticket", "ended")])
        self.assertEqual(self.status("crew pass"), [("zero fare ticket", "not stated")])
        self.assertEqual(self.status("purser note"), [("zero fare ticket", "no cited origin")])
        for question in ("ghost ticket", "crew pass", "purser note"):
            self.assertEqual(self.ask(question, "booking")["assisted"], [])
        retired, = self.ask("ghost ticket", "booking")["terms"]
        self.assertEqual(retired["replaced_by"][0]["lines"], [18, 18])

    def test_a_term_stays_in_its_own_directory(self):
        answer = self.ask("grey seat")
        found = {(h["loc"]["note"], h["terms"][0]["loc"]["note"]) for h in answer["assisted"]}
        # Harbour has a "seat hold" too, and booking's term must not lead there.
        self.assertEqual(found, {("booking/rules.md", "booking/vocabulary.md"),
                                 ("harbour/rules.md", "harbour/vocabulary.md")})
        self.assertEqual(self.status("late list closes", "harbour"), [])
        self.assertFalse(any(t["ambiguous"] for t in answer["terms"]))

    def test_private_terms_are_neither_used_nor_hinted_at(self):
        questions = ["captain gift signature", "captain gift", "grey seat refunds"]
        with session(BINARY, self.root, ["--as", "person:olek"]) as owner:
            term, = self.ask(questions[0], server=owner)["terms"]
            self.assertEqual(term["loc"]["vault"], "person/olek")
        before = [self.ask(q) for q in questions]
        self.assertEqual(before[0]["terms"] + before[1]["terms"], [])
        self.assertTrue(all(not a["candidates"] and not a["assisted"] for a in before))
        self.server.close()
        shutil.rmtree(self.root / "vaults/person/olek")
        self.sync()
        with session(BINARY, self.root, self.reader) as server:
            self.assertEqual([self.ask(q, server=server) for q in questions], before)

    def test_the_readme_records_once_and_another_client_reuses_it(self):
        text = (HERE / "README.md").read_text(encoding="utf-8")
        record, retire = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", text, re.S)]
        question = "parked seat expires"
        self.assertEqual(self.ask(question, "booking")["assisted"], [])
        ok, body, _ = self.server.call("note_append", record)
        self.assertTrue(ok, body)
        line_id = body["written"][0]["line_id"]
        with session(BINARY, self.root, ["--as", "person:olek"]) as other:
            answer = self.ask(question, "booking", other)
            self.assertEqual(spots(answer["assisted"]), [("booking/rules.md", 12)])
            term, = answer["terms"]
            self.assertEqual(term["origin"]["by"], ["person:noor", "agent:deck"])
            self.assertEqual(term["loc"]["line_id"], line_id)

            retire["expected_checksum"] = body["checksum"]
            line, = retire["observations"]
            line["text"] = line["text"].replace("<line id>", line_id)
            ok, body, _ = self.server.call("note_append", retire)
            self.assertTrue(ok, body)
            self.assertNotIn("unresolved", body)
            answer = self.ask(question, "booking", other)
            self.assertEqual(answer["assisted"], [])
            self.assertEqual([t["status"] for t in answer["terms"]], ["ended"])
        source = (self.root / "vaults/org/sources/support-calls.md").read_text(encoding="utf-8")
        self.assertIn("parked seat", source)

    def test_a_retirement_dated_ahead_and_disputes_among_identical_lines(self):
        """Two notes can hold the same line with the same id, as the server stamps them alike."""
        text = 'Term: "held chair" can mean "seat hold"'

        def append(note, lines, **more):
            ok, body, _ = self.server.call("note_append", {
                "vault": "org", "note": note, "observations": [
                    {"category": c, "text": t, "provenance": "stated",
                     "sources": [{"title": "Support calls 2026-10-02"}], **e}
                    for c, t, e in lines], **more})
            self.assertTrue(ok and "unresolved" not in body, body)
            return body

        first = append("booking/a.md", [("fact", text, {})], title="First")
        append("harbour/b.md", [("fact", text, {})], title="Second")
        line_id = first["written"][0]["line_id"]
        first = append("booking/a.md", [("supersedes", f'Term: "held chair" is retired [[First#^{line_id}]]',
                                         {"date": "2099-01-01"})], expected_checksum=first["checksum"])

        def statuses():
            return {t["loc"]["note"]: t["status"] for t in self.ask("held chair")["terms"]}

        both = {"booking/a.md": "usable", "harbour/b.md": "usable"}
        self.assertEqual(statuses(), both)
        self.assertEqual(lookup(Search(self.server, "booking"), "held chair", "2099-01-01")
                         ["terms"][0]["status"], "ended")
        # From another directory, by title, about one of two lines that share an id.
        doubt = append("booking/c.md", [("contradiction", f"Not here [[Second#^{line_id}]]", {})],
                       title="Doubts")
        self.assertEqual(statuses(), {**both, "harbour/b.md": "disputed"})
        self.assertEqual(self.ask("held chair")["terms"][-1]["disputed_by"]["note"], "booking/c.md")
        for project, status in [("booking", "usable"), ("harbour", "disputed")]:
            answer = self.ask("held chair", project)
            self.assertEqual([t["status"] for t in answer["terms"]], [status])
            self.assertEqual(len(answer["assisted"]), project == "booking")

        # Withdrawn again, and another that starts later.
        doubt_id = doubt["written"][0]["line_id"]
        append("booking/c.md", [("supersedes", f"All agree [[Doubts#^{doubt_id}]]", {}),
                                ("endorsed", f"Heard it too [[First#^{line_id}]]", {}),
                                ("contradiction", f"Later [[First#^{line_id}]]",
                                 {"date": "2098-01-01"})], expected_checksum=doubt["checksum"])
        self.assertEqual(statuses(), both)
        later = lookup(Search(self.server, "booking"), "held chair", "2098-01-01")
        self.assertEqual([t["status"] for t in later["terms"]], ["disputed"])

    def test_the_work_of_a_lookup(self):
        """One scan however many rewrites, and one more call for each usable term."""
        plain = Search(self.server, "booking")
        find(plain, "upgrade")
        for question, more in [("standby queue", 0), ("ghost ticket", 0), ("grey seat", 1),
                               ("upgrade late list grey seat", 4)]:
            search = Search(self.server, "booking")
            lookup(search, question)
            self.assertEqual(search.calls, plain.calls + more)
            self.assertEqual(search.size > plain.size, more > 0)


def hit(n, text, note="p/a.md", vault="org", **line):
    """One line as `search` gives it. `by=n` replaces it with line n of the same note."""
    def loc(n):
        return {"vault": vault, "note": note, "lines": [n, n], "checksum": "c",
                "line_id": f"{n:012x}"}

    replaced = [loc(n) for n in line.pop("by", ())]
    record = {"loc": loc(n), "author": {"chain": ["person:a"]}, "provenance": "stated",
              "sources": [{"target": "S", "resolved": True}], "date": "2026-10-01",
              "valid": {"from": "2026-10-01"}, "pointers": [], **line}
    if replaced:
        record["superseded_by"] = replaced
        if "valid" not in line:  # The server ends a line on the day its replacement starts.
            record["valid"] = {"from": "2026-10-01", "to": "2026-10-02"}
    return {"scope": "notes", "loc": loc(n), "line": record,
            "text": [f"- [{line.get('category', 'fact')}] {text} #stated"],
            **({"superseded_by": replaced} if replaced else {})}


def term(n, said, means, **line):
    return hit(n, f'Term: "{said}" can mean "{means}"', **line)


def points(kind, n):
    return [{"type": kind, "target": "A", "line_id": f"{n:012x}", "resolved": True}]


def ask(lines, question, today="2026-12-01", links={"edges": [], "more": False}):
    """`links` is the server's answer about each term, or None for an error."""
    def request(method, params):
        if params["name"] == "links":
            body = links or {"error": {"code": "not_found"}}
        else:  # The search for the contradicting lines finds none.
            body = {"vaults": ["org"], "hits": [], "more": False}
        return {"result": {"structuredContent": body, "isError": "error" in body,
                           "content": [{"type": "text", "text": json.dumps(body)}]}}

    search = Mock(calls=1, size=1)
    search.hits.return_value = lines
    search.server.request.side_effect = request
    answer = lookup(search, question, today)
    search.hits.assert_called_once_with(".", "regex")
    return answer


class Rules(unittest.TestCase):
    def test_dates(self):
        line = hit(1, "Wide pane opens")
        for valid, status in [({"from": "2027"}, "not yet in force"),
                              ({"from": "2026-10", "to": "2026-12-01"}, "ended"),
                              ({"from": "2026-10", "to": "2026-12"}, "ended"),
                              ({"from": "2026-10", "to": "2026-12-02"}, "usable"),
                              ({"from": "2026-12-01"}, "usable")]:
            with self.subTest(valid):
                answer = ask([line, term(2, "window", "pane", valid=valid)], "wide window")
                self.assertEqual([t["status"] for t in answer["terms"]], [status])
                self.assertEqual(len(answer["assisted"]), status == "usable")
        for valid, status in [({"from": "2026-10"}, "ended"),  # Its replacement has no date.
                              ({"from": "2026-10", "to": "2027"}, "usable")]:
            answer = ask([line, term(2, "window", "pane", valid=valid, by=[1])], "wide window")
            self.assertEqual([t["status"] for t in answer["terms"]], [status])

    def test_a_retirement_that_names_no_line(self):
        lines = [hit(1, "Wide pane opens"), term(2, "window", "pane")]
        lost = 'Term: "Window" is retired'
        for extra, status in [
                (hit(3, lost), "disputed"), (hit(3, lost, note="q/a.md"), "usable"),
                (hit(3, lost, by=[1]), "usable"),
                (hit(3, lost, pointers=points("supersedes", 9)), "usable"),
                (hit(3, lost, pointers=[{**points("supersedes", 9)[0], "resolved": False}]),
                 "disputed")]:
            answer = ask([*lines, extra], "wide window")
            self.assertEqual([t["status"] for t in answer["terms"]], [status])
            self.assertEqual(spots(answer["assisted"]),
                             [("p/a.md", 1)] if status == "usable" else [])
            if status == "disputed":
                self.assertEqual(answer["terms"][0]["disputed_by"], extra["loc"])

    def test_a_term_that_cannot_be_checked_is_not_used(self):
        lines = [hit(1, "Wide pane opens"), hit(2, "Window tax"), term(3, "window", "pane")]
        gone = {"kind": "relation", "name": "contradicts", "from": hit(9, "x")["loc"]}
        for body in ({"edges": [], "more": True}, {"edges": [], "more": False, "cut": True},
                     {"edges": [gone], "more": False}, None):
            answer = ask(lines, "window", links=body)
            self.assertEqual(spots(answer["candidates"]), [("p/a.md", 2)])
            self.assertEqual((answer["assisted"], answer["terms"][0]["status"]), ([], "not checked"))
            self.assertIn("contradictions", answer["withheld"])
        many = [term(n, "window", "pane") for n in range(3, 16)]
        answer = ask([*lines[:2], *many], "window", links=None)
        self.assertIn("more than 12 terms", answer["withheld"])
        self.assertEqual(answer["omitted"]["terms"], 1)

    def test_a_correction_with_a_pointer_replaces_the_meaning(self):
        new = hit(3, 'Term: "window" can mean "slot" [[A#^000000000002]]', category="supersedes",
                  pointers=points("supersedes", 2))
        # The line of the ended meaning is in a note of its own. In the note of the line
        # that is found, decision-recall would add it as a line of the same note.
        answer = ask([hit(1, "Wide pane opens", note="p/b.md"), term(2, "window", "pane", by=[3]),
                      new, hit(4, "Wide slot opens")], "wide window")
        self.assertEqual([(t["means"], t["status"]) for t in answer["terms"]],
                         [("slot", "usable"), ("pane", "ended")])
        self.assertEqual(spots(answer["assisted"]), [("p/a.md", 4)])
        self.assertFalse(answer["ambiguous"])

    def test_only_a_whole_declaration_is_a_term(self):
        for text in ('Term: "window" can mean "pane" on Mondays', 'The Term: "window" can mean "pane"',
                     'Term: "window" can mean "pane" (2nd floor only)',
                     'Term: "window" can mean ""', f'Term: "window" can mean "{"x" * 81}"'):
            answer = ask([hit(1, "Wide pane opens"), hit(2, text)], "wide window")
            self.assertEqual((answer["terms"], answer["assisted"]), ([], []))
        self.assertEqual(spots(ask([hit(2, 'Term: "window" can mean "pane" (2nd floor only)')],
                                   "2nd floor only")["candidates"]), [("p/a.md", 2)])
        source = hit(2, 'Term: "window" can mean "pane"')
        del source["line"]
        self.assertEqual(ask([hit(1, "Wide pane opens"), source], "wide window")["terms"], [])

    def test_metadata_in_any_order(self):
        for text in ('#stated Term: "window" can mean "pane"',
                     '@effective:2026-10-01 Term: "window" can mean "pane" (2026-10-01)',
                     '(by:a@00000000 2026-10-01) Term: "window" can mean "pane" src:[[S]] @m3'):
            line = hit(2, text)
            line["text"] = [f"- [fact] {text}"]
            answer = ask([hit(1, "Wide pane opens"), line], "window")
            self.assertEqual((answer["candidates"], spots(answer["assisted"])),
                             ([], [("p/a.md", 1)]))

    def test_initials_and_the_same_letters_small_are_two_meanings(self):
        rule = hit(1, "Berth allocation table is owned by staff")
        for order in (("bat", "BAT"), ("BAT", "bat")):
            lines = [rule, *(term(n, "roster", m) for n, m in enumerate(order, 2))]
            self.assertEqual(spots(ask(lines, "roster")["assisted"]), [("p/a.md", 1)])
        self.assertEqual(len(ask([rule, term(2, "bat", "BAT")], "bat")["assisted"]), 1)
        # What already stands there takes no credit.
        for question in ("BAT crew", "bat crew"):
            hits = ask([rule, term(2, "bat", question[:3]), term(3, "crew", "staff")],
                       question)["assisted"]
            self.assertEqual([[t["said"] for t in h["terms"]] for h in hits], [["crew"]])
        self.assertEqual(ask([rule, term(2, "roster", "berth table"),
                              term(3, "roster", "Berth Table")], "roster")["ambiguous"], False)

    def test_vocabulary_is_no_candidate_unless_it_replaced_an_ordinary_line(self):
        self.assertEqual(ask([term(1, "window", "pane")], "pane")["candidates"], [])
        lines = [hit(1, "Callers say window for the pane", by=[2]), term(2, "window", "pane")]
        self.assertEqual(spots(ask(lines, "callers say")["candidates"]), [("p/a.md", 2)])

    def test_whole_words_any_case_and_no_reverse(self):
        lines = [hit(1, "Wide pane opens"), hit(2, "Window tax"), term(3, "front  Window", "pane")]
        self.assertEqual(len(ask(lines, "wide FRONT-window")["assisted"]), 1)
        self.assertEqual(ask(lines, "wide front windows")["terms"], [])
        self.assertEqual(ask(lines, "wide window")["terms"], [])
        self.assertEqual(ask(lines, "front pane")["assisted"], [])

    def test_two_terms_together_and_the_question_first(self):
        # Line 3 shares a word with the question. In the note of line 2 it would be one of
        # the question's own candidates, as a line of the same note.
        lines = [hit(1, "Wide pane opens late"), hit(2, "Broad window shuts"),
                 hit(3, "Wide window shuts", note="p/b.md"), term(4, "window", "pane"),
                 term(5, "broad", "wide")]
        answer = ask(lines, "broad window")
        self.assertEqual(spots(answer["candidates"]), [("p/a.md", 2)])
        self.assertEqual([(c["loc"]["lines"][0], c["searched"]) for c in answer["assisted"]],
                         [(1, "wide pane"), (3, "wide window")])
        self.assertEqual([t["said"] for t in answer["assisted"][0]["terms"]], ["broad", "window"])

    def test_lines_of_the_same_note_come_as_the_finder_gives_them(self):
        # Beside a line that holds the whole question, decision-recall gives the lines of
        # its note that hold half of the words, last and with the reason "same note".
        lines = [hit(1, "Wide window shuts"), hit(2, "Wide pane opens"), hit(3, "Pane tax"),
                 hit(4, "Pane rota", note="p/b.md"), term(5, "window", "pane")]
        answer = ask(lines, "wide window")
        self.assertEqual([(c["loc"]["lines"][0], c["reason"]["kind"]) for c in answer["candidates"]],
                         [(1, "phrase"), (2, "same note")])
        # The term leads to line 2, which is listed already, and to no line of another note.
        self.assertEqual(
            [(c["loc"]["lines"][0], c["reason"]["kind"], c["searched"]) for c in answer["assisted"]],
            [(3, "same note", "wide pane")])
        self.assertTrue(answer["ambiguous"])

    def test_overlapping_terms_are_tried_one_at_a_time(self):
        lines = [hit(1, "Wide pane opens"), term(2, "front window", "pane"),
                 term(3, "window", "slot"), hit(4, "Front slot shuts")]
        answer = ask(lines, "front window")
        self.assertEqual([(c["loc"]["lines"][0], c["searched"], [t["said"] for t in c["terms"]])
                          for c in answer["assisted"]],
                         [(1, "pane", ["front window"]), (4, "front slot", ["window"])])

    def test_a_line_is_listed_once_and_two_lines_are_ambiguous(self):
        lines = [hit(1, "Wide window pane slot"), term(2, "window", "pane"),
                 term(3, "window", "slot", valid={"from": "2027"})]
        answer = ask(lines, "window")
        self.assertEqual((spots(answer["candidates"]), answer["assisted"]), ([("p/a.md", 1)], []))
        self.assertFalse(answer["ambiguous"])
        answer = ask([hit(1, "Wide pane slot"), term(2, "wide", "pane"), term(3, "slot", "pane")],
                     "wide slot pane")
        self.assertEqual((len(answer["candidates"]), len(answer["assisted"])), (1, 0))
        lines = [hit(1, "Pane one"), hit(2, "Pane two"), term(3, "window", "pane")]
        self.assertTrue(ask(lines, "window")["ambiguous"])

    def test_a_replacement_in_another_directory_is_followed(self):
        old = hit(1, "Wide pane opens")
        new = hit(1, "Wide pane is shut", note="q/b.md")
        old["superseded_by"] = [new["loc"]]
        answer = ask([old, new, term(2, "window", "pane"), hit(2, "Pane fee", note="q/b.md")],
                     "window")
        self.assertEqual(spots(answer["assisted"]), [("q/b.md", 1)])

    def test_a_broken_chain_in_a_rewrite_keeps_the_exact_candidates(self):
        lines = [hit(1, "Wide pane opens", by=[9]), hit(2, "Window tax"), term(3, "window", "pane")]
        answer = ask(lines, "window")
        self.assertEqual(spots(answer["candidates"]), [("p/a.md", 2)])
        self.assertEqual(answer["assisted"], [])
        self.assertIn("chain", answer["withheld"])
        self.assertFalse(answer["more_possible"])
        five = [hit(n, f"Slot {n}") for n in range(10, 15)]
        answer = ask([*lines[:1], *five, term(3, "window", "slot"), term(4, "window", "wide")],
                     "window")
        self.assertEqual((answer["assisted"], answer["more_possible"]), ([], True))
        self.assertIn("chain", answer["withheld"])
        with self.assertRaises(Incomplete):
            ask(lines, "pane")

    def test_limits_withhold_the_rewrites_and_keep_the_exact_candidates(self):
        exact = hit(1, "Window tax")
        many = [term(n, "window", f"pane {n}") for n in range(2, 11)]
        self.assertIsNone(ask([exact, *many[:8]], "window")["withheld"])
        with patch.object(vocabulary, "combinations", side_effect=AssertionError):  # No work.
            answer = ask([exact, *many], "window")
        self.assertIn("more than 8", answer["withheld"])
        self.assertEqual(spots(answer["candidates"]), [("p/a.md", 1)])
        self.assertEqual(answer["assisted"], [])
        # The same limit over directories and over combinations.
        apart = [term(n, "window", "pane", note=f"p{n}/a.md") for n in range(9)]
        self.assertIn("more than 8", ask(apart, "window")["withheld"])
        pairs = [term(n, word, f"other {word}") for n, word in enumerate("abcd")]
        self.assertIn("more than 8", ask(pairs, "a b c d")["withheld"])
        long = term(2, "window", " ".join("abcdefghijklmnopq"))
        self.assertIn("too long", ask([exact, long], "window")["withheld"])

    def test_nothing_is_left_out_uncounted(self):
        lines = [hit(n, f"Pane rule {n}") for n in range(1, 6)] + [
            hit(n, f"Slot rule {n}") for n in range(6, 11)]
        lines += [term(20, "window", "pane"), term(21, "window", "slot")]
        answer = ask(lines, "window")
        self.assertEqual([c["loc"]["lines"][0] for c in answer["assisted"]], [1, 6, 2, 7, 3])
        self.assertEqual(answer["omitted"], {"assisted": 5, "terms": 0, "candidates": 0})
        self.assertTrue(answer["more_possible"])
        self.assertTrue(ask(lines[:5], "pane")["more_possible"])
        self.assertFalse(ask(lines[:4] + [lines[-2]], "window")["more_possible"])

        ended = [term(n, "window", f"old {n}", valid={"from": "2026", "to": "2026-11"})
                 for n in range(30, 50)]
        answer = ask(lines + ended, "window")
        self.assertEqual((len(answer["terms"]), answer["omitted"]["terms"]), (12, 10))
        self.assertEqual([t["status"] for t in answer["terms"][:3]], ["usable", "usable", "ended"])

    def test_output_is_bounded_and_exact_candidates_go_last(self):
        wide = "é" * 1900
        lines = [hit(n, f"Window {wide}") for n in range(1, 6)] + [
            hit(n, f"Pane {wide}") for n in range(6, 11)] + [term(20, "window", "pane")]
        answer = ask(lines, "window")
        self.assertLessEqual(vocabulary.size(answer), vocabulary.MAX_BYTES)
        self.assertEqual(len(answer["candidates"]), 5)
        self.assertGreater(answer["omitted"]["assisted"], 0)
        with patch.object(vocabulary, "MAX_BYTES", 9000):
            answer = ask(lines, "window")
        self.assertLessEqual(vocabulary.size(answer), 9000)
        self.assertEqual(answer["assisted"], [])
        self.assertEqual(len(answer["candidates"]) + answer["omitted"]["candidates"], 5)


class Comparison(unittest.TestCase):
    def test_a_note_that_mixes_terms_and_decisions(self):
        """Its checksum differs in the copy without terms, and nothing else may."""
        with TemporaryDirectory() as directory:
            shutil.copytree(HERE / "development", Path(directory, "development"))
            with Path(directory, "development/vaults/org/booking/rules.md").open("a") as f:
                f.write('- [fact] Term: "held chair" can mean "seat hold" #stated '
                        "(by:noor 2026-10-05) src:[[Support calls 2026-10-02]] (2026-10-05)\n")
            with patch.object(evaluate, "HERE", Path(directory)):
                rows = evaluate.measure(BINARY, "development")
        first = rows[0]
        self.assertTrue(first["assisted"]["top"] and first["finder"]["top"])
        a, b = (first[m]["answer"]["candidates"][0] for m in ("assisted", "finder"))
        self.assertNotEqual(a["loc"]["checksum"], b["loc"]["checksum"])
        self.assertEqual(evaluate.contents(a), evaluate.contents(b))
        self.assertNotEqual(evaluate.contents(a), evaluate.contents({**b, "text": "x"}))

    def test_gate(self):
        def row(kind, **assisted):
            base = {"top": False, "five": False, "wrong": False, "false": False}
            if kind == "exact":
                base.update(top=True, five=True)
            return {"class": kind, "words": base, "finder": base, "assisted": {**base, **assisted}}

        good = [row("exact"), row("synonym", top=True, five=True), row("unavailable")]
        self.assertTrue(all(evaluate.gate(good).values()))
        for change, failed in [(row("exact", top=False), "exact kept"),
                               (row("unavailable", false=True), "false positives"),
                               (row("rename", wrong=True), "wrong first")]:
            result = evaluate.gate([*good, change])
            self.assertEqual([key for key, ok in result.items() if not ok], [failed])
        self.assertFalse(evaluate.gate([row("exact"), row("distractor", five=True)])["gain"])

    def test_leaks(self):
        folder = HERE / "development"
        cases = list(evaluate.own_cases("development"))
        self.assertEqual(evaluate.leaks(folder, cases), [])
        pin = ("org", "booking/rules.md", 12)
        found = evaluate.leaks(folder, [("grey", "synonym", "booking", "nothing", pin)])
        self.assertEqual({f.split(" in ")[0] for f in found}, {"grey: id"})
        # Its own line as the answer: the text and nothing else has to give it away.
        found = evaluate.leaks(folder, [
            ("X", "synonym", "booking", "nothing", ("org", "booking/vocabulary.md", 12))])
        self.assertEqual([f.split(" in ")[0] for f in found], ["X: answer"])

    def test_only_terms_are_taken_out_and_looked_at(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            note = folder / "vaults/org/mixed.md"
            note.parent.mkdir(parents=True)
            term_line = '- [fact] Term: "X1" can mean "All of the answer" #stated src:[[S]]'
            note.write_text(f"# M\n- [fact] X1 kept\n{term_line}\n- [fact] All of the answer #stated\n",
                            encoding="utf-8")
            (note.parent / "terms.md").write_text(f"# T\n{term_line}\n", encoding="utf-8")
            found = evaluate.leaks(folder, [("X1", "exact", "", "q", ("org", "mixed.md", 4))])
            self.assertEqual({f.split(" in ")[0] for f in found}, {"X1: id", "X1: answer"})
            self.assertEqual(len(found), 4)
            note.write_text(note.read_text(encoding="utf-8").replace(
                "- [fact] All", "- [fact] @effective:2026-10-01 All"), encoding="utf-8")
            self.assertEqual(len(evaluate.leaks(
                folder, [("X1", "exact", "", "q", ("org", "mixed.md", 4))])), 4)
            note.write_text(note.read_text(encoding="utf-8").replace(
                "@effective:2026-10-01 ", ""), encoding="utf-8")
            evaluate.forget(folder)
            self.assertEqual(note.read_text(encoding="utf-8"),
                             "# M\n- [fact] X1 kept\n\n- [fact] All of the answer #stated\n")
            self.assertFalse((note.parent / "terms.md").exists())

    def test_every_vault_named_in_an_answer(self):
        self.assertEqual(evaluate.vaults({"terms": [{"loc": {"vault": "person/a"}}],
                                          "candidates": [{"loc": {"vault": "org", "lines": [1]}}]}),
                         {"org", "person/a"})


if __name__ == "__main__":
    unittest.main()
