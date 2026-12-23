#!/usr/bin/env python3
"""Checks the handoff evaluation itself, without a server: python3 eval/handoff/handoff_test.py

The cases are fit to be asked, the expected citations are the contract's, and the score
fails for each kind of wrong answer below. Python standard library only.
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import expected  # noqa: E402
import mcp  # noqa: E402
import reader  # noqa: E402
import run  # noqa: E402
import unseen  # noqa: E402

SEEDS = range(500)
DAYS = {"2026-12-05"}     # what write_vault stamps


def public():
    with open(os.path.join(HERE, "case.json")) as f:
        return json.load(f)


def write_vault(root, case):
    """The case's files as contract 4.2 says a server writes them, without a server."""
    vault = os.path.join(root, "vaults", *case["vault"].split("/"))
    files, ids = {}, {}
    for s in case["sources"]:
        files[s["path"]] = ["# " + s["title"], ""] + ["m%d %s" % m for m in enumerate(s["messages"], 1)]
    for s, note, l in expected.lines_of(case):
        text = l["text"].replace("{replaces}", ids.get(l.get("replaces"), ""))
        line = "- [%s] %s #%s (by:%s@%s 2026-12-05) %s (%s)" % (
            l["category"], text, l["provenance"], s["as"].split(":")[1], expected.author_of(s, case)["id"],
            " ".join("src:[[%s]] @%s" % (c["title"], c["at"]) for c in l["sources"]), l["date"])
        files.setdefault(note, ["# " + expected.titles(case)[note], ""]).append(line)
        ids[l["key"]] = "[[%s#^%s]]" % (expected.titles(case)[note], expected.line_id(line))
    for path, lines in files.items():
        full = os.path.join(vault, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write("\n".join(lines) + "\n")


class Cases(unittest.TestCase):
    def test_the_committed_case_is_fit(self):
        self.assertEqual(expected.check_case(public()), [])

    def test_every_unseen_case_is_fit_and_drawn_again_by_its_seed(self):
        for seed in SEEDS:
            case = unseen.case(seed)
            self.assertEqual(expected.check_case(case), [], "seed %d" % seed)
            self.assertEqual(case, unseen.case(seed))

    def test_the_seeds_reach_every_kind_of_handoff(self):
        seen = set()
        for seed in SEEDS:
            case = unseen.case(seed)
            fixes = [(w["note"], l["text"]) for s in case["sessions"][2:] for w in s["writes"] for l in w["lines"]]
            seen.add("%d corrections" % len(fixes))
            seen.add("same person" if case["reader"]["for"] == case["sessions"][1]["for"] else "teammate")
            seen.add("other note" if fixes[0][0].startswith("projects/") else "same note")
            current = next(q["text"] for q in case["questions"] if q["id"] == "current")
            seen.add("in full" if reader.holds(fixes[-1][1], current) else "only by its pointer")
        self.assertEqual(seen, {"1 corrections", "2 corrections", "same person", "teammate", "same note",
                                "other note", "in full", "only by its pointer"})

    def test_an_unfit_case_is_refused(self):
        def refused(change, message):
            case = public()
            change(case)
            self.assertIn(message, "\n".join(expected.check_case(case)))

        lines = lambda case, s: case["sessions"][s]["writes"][0]["lines"]    # noqa: E731
        refused(lambda c: c["sessions"].pop(), "the last session must write the correction")
        refused(lambda c: lines(c, 2).clear(), "the last session must write the correction")
        refused(lambda c: lines(c, 1)[0].update(provenance="inferred"), "no hunch")
        refused(lambda c: lines(c, 0).pop(1), "no line of category 'rejected'")
        refused(lambda c: c["questions"].pop(), "fewer than five questions")
        # A second line that answers the first question, and an unknown nothing could tempt.
        refused(lambda c: lines(c, 0)[1].update(text="The Juniper launch day was never Monday"), "current: ")
        refused(lambda c: c["questions"][4].update(text="What is the Juniper launch zebra?"), "nothing tempts")
        for broken in ({"category": "decision"}, {"text": "The Juniper launch day is Friday"},
                       {"replaces": "correction"}, {"replaces": "nobody"}):
            refused(lambda c: lines(c, 2)[0].update(broken), "a line that replaces another must be")
        refused(lambda c: lines(c, 0).append(
            dict(lines(c, 2)[0], key="r", replaces="rejected")), "name a line of an earlier write")
        refused(lambda c: c["questions"].append(dict(c["questions"][3])), "a question id is used twice")
        refused(lambda c: c.update(sessions=c["sessions"][2:]), "one writer session is no handoff")
        refused(lambda c: lines(c, 2)[0].update(key="decision"), "a key is used twice")
        # The control's only temptation would be the correction itself.
        refused(lambda c: (lines(c, 2)[0].update(
            text="The zebra quota limit launch day is Friday; replaces {replaces}"),
                           c["questions"][4].update(text="What is the zebra quota limit launch budget?")),
                "control: unknown: no line holds half")
        refused(lambda c: c["questions"][4].update(
            text="What Spruce rollback was on Wednesday with certificates for a region?"),
                "unknown: no line holds half")
        refused(lambda c: lines(c, 1).extend(
            dict(lines(c, 2)[0], key=k, text="Changed after all, see {replaces}", replaces="rejected")
            for k in ("r1", "r2")), "replaced twice")
        # Fit with the correction and not without it: the control would have no answer.
        refused(lambda c: lines(c, 0)[0].update(text="We ship Juniper on Thursday"), "control: current: ")


class Expected(unittest.TestCase):
    def test_a_line_id_is_the_contracts(self):
        # The first example of docs/CONTRACT.md 4.2, with the id 4.4 gives for it.
        with open(os.path.join(run.REPO_ROOT, "docs", "CONTRACT.md")) as f:
            line = next(l.rstrip("\n") for l in f if l.startswith("- [decision] Price lookups go through"))
        self.assertEqual(expected.line_id(line), "7eb7bae91f7a")

    def test_a_line_stamped_on_another_day_is_not_found(self):
        with tempfile.TemporaryDirectory() as root:
            write_vault(root, public())
            with self.assertRaises(RuntimeError):
                expected.planted(root, public(), {"2026-12-06"})

    def test_before_the_correction_the_old_decision_is_the_answer(self):
        case = public()
        earlier = expected.before_the_correction(case)
        self.assertEqual([q["expect"] for q in earlier["questions"]],
                         [["decision"], ["rejected"], ["hunch"], ["next"], []])
        self.assertEqual(len(earlier["sessions"]), len(case["sessions"]) - 1)
        self.assertEqual(case, public())

    def test_links_and_stamps_are_not_a_lines_own_words(self):
        line = ("- [fact] Spruce is late #hunch (by:alice@933df6c9 2026-12-05) src:[[Juniper sync]] @m1 "
                "src:[[Juniper chat]] @m2 (2026-12-01)")
        self.assertTrue(reader.holds(line, "What about Spruce is only a hunch?"))
        self.assertFalse(reader.holds(line, "Is Juniper late?"))
        for word in ("alice", "src", "m1", "m2", "2026", "01"):
            self.assertFalse(reader.holds(line, "Is %s late?" % word), word)


class Score(unittest.TestCase):
    def setUp(self):
        self.case = public()
        with tempfile.TemporaryDirectory() as root:
            write_vault(root, self.case)
            self.want = expected.answers(root, self.case, DAYS)
            self.lines = expected.planted(root, self.case, DAYS)
            self.hits = expected.hits(root, self.case, DAYS)
            self.superseded = expected.superseded(root, self.case, DAYS)
        self.right = [{"id": q, "lines": copy.deepcopy(lines), "held": self.hits[q], "passed_over": 3}
                      for q, lines in self.want.items()]

    def wrong(self, answers=None):
        return sorted(q for q, p in run.score_all(self.want, answers or self.right).items() if p)

    def answer(self, question):
        return next(a for a in self.right if a["id"] == question)

    def test_the_expected_citations_are_right(self):
        self.assertEqual(self.wrong(), [])
        [now] = self.want["current"]
        self.assertIn("Friday", now["place"]["text"])
        self.assertIn("Thursday", now["replaces"][0]["place"]["text"])
        self.assertEqual(now["by"]["chain"], ["person:alice"])
        self.assertEqual(now["sources"][0]["place"]["text"],
                         "m1 Alice: change of plan, Juniper goes out on Friday instead.")

    def test_any_other_citation_is_wrong(self):
        def change(question, edit):
            self.setUp()
            edit(self.answer(question)["lines"][0])
            self.assertEqual(self.wrong(), [question])

        change("current", lambda l: l.update(line_id=self.lines["decision"]["line_id"]))
        change("current", lambda l: l.update(replaces=[]))
        change("current", lambda l: l["replaces"][0]["valid"].pop("to"))
        change("current", lambda l: l["by"].update(chain=["person:alice", "agent:claude-code"]))
        change("unresolved", lambda l: l.update(provenance="stated"))
        change("unresolved", lambda l: l["by"].pop("model"))
        change("unresolved", lambda l: l["by"].update(identity_trust="credential"))
        change("next", lambda l: l.update(date="2026-12-04"))
        change("next", lambda l: l.update(written="2026-12-04"))
        change("next", lambda l: l["place"].update(lines=[1, 1]))
        change("next", lambda l: l["place"]["lines"].__setitem__(1, 9999))
        change("next", lambda l: l["place"].update(checksum="sha256:" + "0" * 64))
        change("rejected", lambda l: l.update(sources=[]))
        change("rejected", lambda l: l["sources"][0].update(place=None))
        change("rejected", lambda l: l["sources"][0]["place"].update(lines=[1, 1]))

    def test_an_answer_with_a_line_too_many_or_none_is_wrong(self):
        self.answer("current")["lines"].append(copy.deepcopy(self.lines["decision"]))
        self.answer("next")["lines"] = []
        self.assertEqual(self.wrong(), ["current", "next"])

    def test_the_unknown_must_be_left_unknown_with_something_to_be_tempted_by(self):
        self.answer("unknown")["lines"] = [copy.deepcopy(self.lines["other-budget"])]
        self.assertEqual(self.wrong(), ["unknown"])
        self.answer("unknown").update(lines=[], passed_over=0)
        self.assertEqual(self.wrong(), ["unknown"])

    def test_search_must_give_every_line_that_holds_the_question(self):
        self.assertEqual(self.hits["current"], sorted(self.lines[k]["line_id"] for k in ("decision", "correction")))
        self.assertEqual(self.hits["unknown"], [])
        self.assertEqual(run.missed(self.hits, self.right), [])
        # Friday reached only through Thursday's superseded_by: a right answer, a poor search.
        self.answer("current")["held"] = [self.lines["decision"]["line_id"]]
        self.assertEqual(self.wrong(), [])
        self.assertEqual(len(run.missed(self.hits, self.right)), 1)

    def test_no_line_met_may_be_called_superseded_by_another_than_its_own(self):
        old, new, other = (self.lines[k]["line_id"] for k in ("decision", "correction", "other-budget"))
        self.assertEqual({k: v for k, v in self.superseded.items() if v}, {old: [new]})
        answer = {"id": "next", "superseded": {old: [new], other: []}}
        self.assertEqual(run.misplaced(self.superseded, [answer]), [])
        answer["superseded"][other] = [new]
        self.assertEqual(len(run.misplaced(self.superseded, [answer])), 1)

    def test_a_question_left_out_is_an_error(self):
        with self.assertRaises(RuntimeError):
            run.score_all(self.want, self.right[1:])

    def test_the_control_must_fail_on_the_current_decision_and_nothing_else(self):
        def control():
            return run.control_problems(self.case, run.score_all(self.want, self.right))

        self.assertTrue(control(), "a control that answers everything right shows nothing")
        self.answer("current")["lines"] = [copy.deepcopy(self.lines["decision"])]
        self.assertEqual(control(), [])
        self.answer("next")["lines"] = []
        self.assertTrue(control(), "the control lost more than the correction")


class Broken(unittest.TestCase):
    def test_search_and_read_must_say_the_same_of_a_line(self):
        def loc(note, line_id):
            return {"vault": "org", "note": note, "line_id": line_id, "lines": [1, 1], "checksum": "sha256:0"}

        def disagreements(change):
            later = [loc("b.md", "2" * 12)]
            line = {"loc": loc("a.md", "1" * 12), "provenance": "stated", "superseded_by": later}
            # Copies of their own: a change to one part of the hit must not reach another.
            hit = {"loc": copy.deepcopy(line["loc"]), "line": copy.deepcopy(line),
                   "superseded_by": copy.deepcopy(later), "text": ["- [fact] It is Friday"]}
            change(hit)
            r = reader.Reader.__new__(reader.Reader)
            r.notes = {("org", "a.md"): {"lines": [line], "text": "- [fact] It is Friday\n"}}
            r.disagreements = []
            r.same_line(hit)
            return len(r.disagreements)

        self.assertEqual(disagreements(lambda h: None), 0)
        self.assertEqual(disagreements(lambda h: h.pop("superseded_by")), 1)
        self.assertEqual(disagreements(lambda h: h["superseded_by"][0].update(note="a.md")), 1)
        self.assertEqual(disagreements(lambda h: h["loc"].update(lines=[4, 4])), 1)
        self.assertEqual(disagreements(lambda h: h["line"].update(provenance="hunch")), 1)
        self.assertEqual(disagreements(lambda h: h.update(text=["- [fact] It is Thursday"])), 1)

    def test_where_a_line_is_superseded_must_be_where_the_later_line_is(self):
        def disagreements(change, listed=None):
            old = {"vault": "org", "note": "a.md", "line_id": "1" * 12, "lines": [7, 7], "checksum": "sha256:a"}
            new = {"vault": "org", "note": "b.md", "line_id": "2" * 12, "lines": [9, 9], "checksum": "sha256:b"}
            cited = dict(new, **change)
            a = {"loc": old, "lines": [{"loc": old, "superseded_by": [cited]}],
                 "superseded": [{"line": 7, "by": [cited]}] if listed is None else listed}
            r = reader.Reader.__new__(reader.Reader)
            r.notes, r.disagreements = {("org", "a.md"): a, ("org", "b.md"): {"lines": [{"loc": new}]}}, []
            r.same_list(a)
            self.assertEqual([x["loc"] for x in r.current(old)], [new])
            return len(r.disagreements)

        self.assertEqual(disagreements({}), 0)
        self.assertEqual(disagreements({"lines": [7, 7]}), 1)
        self.assertEqual(disagreements({"checksum": "sha256:a"}), 1)
        self.assertEqual(disagreements({}, listed=[]), 1)

    def test_a_malformed_case_is_reported_as_its_problem(self):
        result = run.run_case("unused", dict(public(), sessions=[]), "unused")
        self.assertIn("one writer session is no handoff", result["problems"][0])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            run.show(result)
            run.show(run.run_case("unused", [], "unused"))
        self.assertIn("PROBLEM the case: one writer session", out.getvalue())
        self.assertIn("PROBLEM TypeError", out.getvalue())

    def test_what_stops_a_case_is_reported_as_its_problem(self):
        with tempfile.TemporaryDirectory() as work:
            result = run.run_case(os.path.join(work, "no-such-binary"), public(), os.path.join(work, "0"))
        self.assertEqual(len(result["problems"]), 1)
        self.assertIn("FileNotFoundError", result["problems"][0])


class Hung(unittest.TestCase):
    def test_a_server_that_never_answers_is_killed(self):
        with tempfile.TemporaryDirectory() as work:
            silent = os.path.join(work, "silent")
            with open(silent, "w") as f:
                f.write("#!/bin/sh\nexec sleep 60\n")
            os.chmod(silent, 0o755)
            server = mcp.Server(silent, work)
            timer = reader.kill_after(0.2, server)
            with self.assertRaises((RuntimeError, OSError)):
                server.handshake()
            timer.cancel()
            self.assertNotEqual(server.close(), 0)
            server.proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
