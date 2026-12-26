"""Set EXOGRAPH to the portable binary."""

import json
import os
import re
import shutil
import subprocess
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

    def test_one_scan_however_many_rewrites(self):
        plain = Search(self.server, "booking")
        find(plain, "upgrade")
        assisted = Search(self.server, "booking")
        lookup(assisted, "upgrade late list grey seat")
        self.assertEqual((assisted.calls, assisted.size), (plain.calls, plain.size))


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
    return {"scope": "notes", "loc": loc(n), "text": [f"- [fact] {text} #stated"], "line": record,
            **({"superseded_by": replaced} if replaced else {})}


def term(n, said, means, **line):
    return hit(n, f'Term: "{said}" can mean "{means}"', **line)


def points(kind, n):
    return [{"type": kind, "target": "A", "line_id": f"{n:012x}", "resolved": True}]


def ask(lines, question, today="2026-12-01"):
    search = Mock()
    search.hits.return_value = lines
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

    def test_disputes_and_a_retirement_that_names_no_line(self):
        lines = [hit(1, "Wide pane opens"), term(2, "window", "pane")]
        doubt = hit(3, "Nobody says that", pointers=points("contradicts", 2))
        lost = hit(3, 'Term: "Window" is retired')
        for extra, status in [
                (doubt, "disputed"), (lost, "disputed"),
                (hit(3, "Agreed", pointers=points("endorses", 2)), "usable"),
                (hit(3, "Withdrawn", pointers=points("contradicts", 2), by=[1]), "usable"),
                (hit(3, 'Term: "window" is retired', note="q/a.md"), "usable"),
                (hit(3, 'Term: "window" is retired', pointers=points("supersedes", 9)), "usable")]:
            with self.subTest(extra["text"]):
                answer = ask([*lines, extra], "wide window")
                self.assertEqual([t["status"] for t in answer["terms"]], [status])
                self.assertEqual(spots(answer["assisted"]),
                                 [("p/a.md", 1)] if status == "usable" else [])

    def test_a_correction_with_a_pointer_replaces_the_meaning(self):
        new = hit(3, 'Term: "window" can mean "slot" [[A#^000000000002]]',
                  pointers=points("supersedes", 2))
        answer = ask([hit(1, "Wide pane opens"), term(2, "window", "pane", by=[3]), new,
                      hit(4, "Wide slot opens")], "wide window")
        self.assertEqual([(t["means"], t["status"]) for t in answer["terms"]],
                         [("slot", "usable"), ("pane", "ended")])
        self.assertEqual(spots(answer["assisted"]), [("p/a.md", 4)])
        self.assertFalse(answer["ambiguous"])

    def test_only_a_whole_declaration_is_a_term(self):
        for text in ('Term: "window" can mean "pane" on Mondays', 'The Term: "window" can mean "pane"',
                     'Term: "window" can mean ""', f'Term: "window" can mean "{"x" * 81}"'):
            answer = ask([hit(1, "Wide pane opens"), hit(2, text)], "wide window")
            self.assertEqual((answer["terms"], answer["assisted"]), ([], []))
        source = hit(2, 'Term: "window" can mean "pane"')
        del source["line"]
        self.assertEqual(ask([hit(1, "Wide pane opens"), source], "wide window")["terms"], [])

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
        lines = [hit(1, "Wide pane opens late"), hit(2, "Broad window shuts"),
                 hit(3, "Wide window shuts"), term(4, "window", "pane"), term(5, "broad", "wide")]
        answer = ask(lines, "broad window")
        self.assertEqual(spots(answer["candidates"]), [("p/a.md", 2)])
        self.assertEqual([(c["loc"]["lines"][0], c["searched"]) for c in answer["assisted"]],
                         [(1, "wide pane"), (3, "wide window")])
        self.assertEqual([t["said"] for t in answer["assisted"][0]["terms"]], ["broad", "window"])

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
        with self.assertRaises(Incomplete):
            ask(lines, "pane")

    def test_limits_withhold_the_rewrites_and_keep_the_exact_candidates(self):
        exact = hit(1, "Window tax")
        many = [term(n, "window", f"pane {n}") for n in range(2, 11)]
        self.assertIsNone(ask([exact, *many[:8]], "window")["withheld"])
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


if __name__ == "__main__":
    unittest.main()
