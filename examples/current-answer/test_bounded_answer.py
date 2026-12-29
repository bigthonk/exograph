#!/usr/bin/env python3
"""Tests of the byte budget, offline: on the recorded questions and on made-up long histories.

    python3 examples/current-answer/test_bounded_answer.py

bounded_replay.py asks a real server.
"""

import collections
import copy
import datetime
import io
import json
import os
import random
import subprocess
import sys
import unittest
import unittest.mock

import bounded_answer as ba
import current_answer as ca
from cases import LISTS
from test_current_answer import CASES, DOCUMENT, ask
from test_properties import ON, Line, Model, Truth, ask as ask_model, random_vault, with_text

COMMAND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bounded_answer.py")
VAULTS = 1500
KEPT = ("current", "upcoming", "unconfirmed", "undated")   # lists of which nothing may be left out
NAMES = {place: name for name, place in DOCUMENT["lines"].items()}
UNICODE = "Срок 保存期間 🗂️ e\u0301 \u202eabc\x7f \u2028 "

# The previous lines that the smallest budget still shows, worked out by hand from the notes.
LAST = {
    "changed-wording": [],                                  # replaced, and what replaced it holds
    "settled-objection": [],                                # the objection was replaced too
    "two-replacements": [],                                 # the dispute is between two lines that hold
    "objection-outlives-its-target": ["artefact-bucket"],   # what the open objection is about
    "objection-to-an-objection": ["gate-open"],
    "inferred-replacement": ["voicemail-ten"],              # over only if the inference is right
    "inference-cannot-withdraw-a-replacement": ["parcels-desk", "parcels-lockers"],
    "withdrawn-change": ["rail-first"],                     # why a replaced line holds again
    "written-end-beside-a-withdrawn-change": ["desks-permanent"],
    "planned-change-after-its-withdrawal": ["bridge-plan", "bridge-off"],   # the same, with what withdrew it
    "ended": ["garage-open"],                               # nothing holds: what held last
    "withdrawn-withdrawal": ["bikes-as-planned", "bikes-no-hall", "bikes-hall"],   # the hall held last, not the plan
    "inferred-withdrawal-of-an-old-plan": ["shuttle-stop"],
}


def ask_undated(lines, bare):
    return ca.current_answer(Undated(lines, bare), "apple", ON, waits=(), settle=0)


def least(answer):
    """The fewest bytes that `answer` can be shown in, as the refusal of a smaller budget says."""
    try:
        return ba.size(ba.bounded(answer, ba.LEAST))
    except ba.Refused as why:
        return why.body["needs_bytes"]


def pairs(full, short):
    yield full, short
    for whole, part in zip(full.get("projects", []), short.get("projects", [])):
        yield whole["answer"], part["answer"]


def pages(full, omitted, limit):
    """Everything behind a reference, page by page."""
    name = omitted["expand"].split("/")[0]
    found = []
    while omitted:
        page = ba.expanded(full, omitted["expand"], limit)
        assert ba.size(page) <= limit and page[name]
        assert [page[k] for k in ("state", "reason", "on")] == [full[k] for k in ("state", "reason", "on")]
        assert omitted["count"] == len(page[name]) + page.get("omitted", {}).get(name, {}).get("count", 0)
        found += page[name]
        omitted = page.get("omitted", {}).get(name)
    return found


def groups(full, omitted):
    """The earlier lines behind a reference that only come together: each page in the fewest bytes it takes."""
    found = []
    while omitted:
        try:
            page = ba.expanded(full, omitted["expand"], ba.LEAST)
        except ba.Refused as why:
            page = ba.expanded(full, omitted["expand"], why.body["needs_bytes"])
        found.append([x["id"] for x in page["previous"]])
        omitted = page.get("omitted", {}).get("previous")
    return found


class Undated(Model):
    """The server, with replacements that say neither when they start nor when they were written:
    those in `bare`. They end nothing."""

    def __init__(self, lines, bare):
        self.bare = bare
        super().__init__(lines)

    def valid(self, line, at):
        closes = [x.start for x in self.into(line, "supersedes") if x not in self.bare]
        end = line.end or min(closes, default=None)
        return {"from": line.start, **({"to": end} if end else {})} if line.dated else None

    def observation(self, at, line):
        out = super().observation(at, line)
        return {**out, "written": None} if line in self.bare else out


def with_undated(rng, lines):
    """The same lines, but for some replacements that lose their date and their stamp, and the ids
    in what points at them. Gives the lines and those without any date."""
    made, bare = {}, set()
    for x in lines:
        loses = x.category == "supersedes" and not x.end and rng.random() < 0.2
        new = Line(x.category, x.words, x.provenance, x.kind, x.start, x.end, [made[t.key] for t in x.targets],
                   x.dated and not loses, "not @effective" in x.text and not loses, x.note)
        made[x.key] = without_stamp(new) if loses else new
        bare |= {new} if loses else set()
    return list(made.values()), bare


def without_stamp(line):
    return with_text(line, line.text.replace(" (by:%s %s)" % (line.kind, line.start), ""))


class TruthOfUndated(Truth):
    """The same for the notes: these lines never took effect."""

    def __init__(self, lines, bare):
        super().__init__(lines)
        self.bare = bare

    def replacements(self, line):
        return [x for x in super().replacements(line) if x not in self.bare]

    def holds(self, line):
        return line not in self.bare and super().holds(line)


def settled(truth, line):
    """Whether somebody who counts replaced a line, or what replaced it."""
    return any(truth.confirmed(x) or settled(truth, x) for x in truth.replacements(line))


def partners(truth, line):
    """The lines that one may not be shown without, worked out from the notes."""
    out = truth.pointing(line, "contradiction") + (line.targets if line.category == "contradiction" else [])
    if truth.holds(line):   # all the same
        out += truth.pointing(line, "supersedes")
    if not settled(truth, line):
        out += truth.replacements(line)
    if line.dated or line.category == "supersedes" and line not in truth.bare:   # else it has no first day
        out += [x for x in truth.replacements(line) if truth.confirmed(x) and x.start < line.start]   # these withdrew it
    return {x.key for x in out}


def history(corrections, state="current", words=""):
    """An answer like those of the client, about a decision corrected so many times."""
    line = ask(CASES["changed-wording"])["current"][0]
    lines = []
    for n in range(corrections + 1):
        lines.append({**copy.deepcopy(line), "id": "org:a.md#^%012x" % n, "line": n + 7,
                      "quote": "- [supersedes] %sKeep for %d days #stated" % (words, n), "from": "2026-01-01",
                      "replaces": [x["id"] for x in lines[-1:]], "replaced_by": ["org:a.md#^%012x" % (n + 1)]})
    for x in lines:
        x["ended"] = {"how": "replaced", "on": "2026-01-01"}
    last = lines[-1]
    last["replaced_by"] = []
    answer = {**ask(CASES["changed-wording"]), "previous": lines[:-1], "current": [last], "state": state}
    if state == "previous":
        last["ended"]["how"] = "ended"
        answer.update(previous=lines, current=[])
    else:
        del last["ended"]
    if state == "disputed":
        answer["reason"] = "contradiction"
        answer["current"].append({**copy.deepcopy(last), "id": "org:b.md#^%012x" % 0, "contradicts": [last["id"]],
                                  "quote": "- [contradiction] %sThe auditors were promised more #stated" % words})
    return answer


class Budget(unittest.TestCase):
    def check(self, full, limit):
        """What must be true of an answer in any budget that it fits in."""
        short = ba.bounded(full, limit)
        text = ba.dumps(short)
        self.assertLessEqual(len(text.encode()), limit)
        self.assertEqual(json.loads(text), short)
        self.assertEqual(len(full.get("projects", [])), len(short.get("projects", [])))
        for whole, part in pairs(full, short):
            omitted = part.get("omitted", {})
            self.assertEqual({k: v for k, v in part.items() if k not in ("previous", "leads", "projects", "omitted")},
                             {k: v for k, v in whole.items() if k not in ("previous", "leads", "projects")})
            for name in ("previous", "leads"):
                left = iter(whole[name])
                self.assertTrue(all(x in left for x in part[name]), "not lines of the answer in its order")
                self.assertEqual(len(whole[name]) - len(part[name]), omitted.get(name, {}).get("count", 0))
            shown = [x for name in (*KEPT, "previous") for x in part[name]]
            ids = {x["id"] for x in shown}
            for left in [x for x in whole["previous"] if x["id"] not in ids]:
                self.assertFalse(ids & set(left["contradicts"]), "an objection to a shown line is left out")
                self.assertFalse([x for x in shown if left["id"] in x["contradicts"]], "what a shown line objects to is left out")
        return short

    def test_every_recorded_answer_in_every_kind_of_budget(self):
        states = set()
        for name, case in CASES.items():
            full = ask(case)
            states.add((full["state"], full["reason"]))
            low, high = least(full), ba.size(full)
            for limit in {low, high - 1, *range(low, high, max(1, (high - low) // 7))} if low < high else ():
                with self.subTest(name, limit=limit):
                    if limit >= low:
                        short = self.check(full, limit)
                        self.assertNotEqual(short, full)
                        for whole, part in pairs(full, short):
                            for kind, omitted in part.get("omitted", {}).items():
                                rest = pages(full, omitted, high)
                                self.assertCountEqual(map(ba.dumps, rest + part[kind]), map(ba.dumps, whole[kind]))
            with self.subTest(name):
                self.assertEqual(self.check(full, high), full)   # with room for all, all is there
                if low > ba.LEAST:
                    with self.assertRaises(ba.Refused):
                        ba.bounded(full, low - 1)
        self.assertGreater(len({reason for state, reason in states if state == "unknown"}), 6)   # missing data stays that

    def test_random_vaults(self):
        """The client's answers about small vaults of any lines, held to what the notes say."""
        rng, seen = random.Random(904), collections.Counter()
        for _ in range(VAULTS):
            lines, bare = with_undated(rng, random_vault(rng))
            full, truth = ask_undated(lines, bare), TruthOfUndated(lines, bare)
            by_key = {x.key: x for x in lines}
            told = {x["id"]: name for name in LISTS for x in full[name]}
            low, high = least(full), ba.size(full)
            for limit in {low, (low + high) // 2, high}:
                short = self.check(full, limit)
                shown = [[x["id"] for name in LISTS for x in short[name]]]
                if "previous" in short.get("omitted", {}):
                    rest, reference = [], short["omitted"]["previous"]
                    needs = max(map(ba.size, full["previous"])) * 3 + 400
                    while reference:
                        page = ba.expanded(full, reference["expand"], needs)
                        rest.append([x["id"] for x in page["previous"]])
                        reference = page.get("omitted", {}).get("previous")
                    shown += rest
                    self.assertCountEqual(sum(shown, []), told)
                with self.subTest("\n".join(x.key + " " + x.text for x in lines), limit=limit):
                    for place in shown:   # the answer, and each page
                        for key in place:
                            missing = {x for x in partners(truth, by_key[key]) if x in told} - set(place)
                            self.assertFalse(missing, "%s without its partner" % key)
                            seen["with a partner"] += bool(partners(truth, by_key[key]))
                    for key in {x["id"] for x in full["previous"]} - set(shown[0]):
                        line = by_key[key]
                        seen["left out"] += 1
                        self.assertFalse(truth.replacements(line) and not settled(truth, line), "an open question")
                        if full["state"] in ("previous", "unknown"):
                            self.assertTrue(truth.replacements(line), "nothing replaced %s" % key)
        self.assertGreater(min(seen["with a partner"], seen["left out"]), 100, seen)

    def test_an_expired_inference_does_not_hide_what_it_was_to_replace(self):
        stated = Line("fact", "apple 1", "stated", "human", "2026-12-01", "2026-12-03", [])
        inferred = Line("supersedes", "apple 2", "inferred", "ai", "2026-12-05", "2026-12-07", [stated])
        full = ask_model([stated, inferred])
        self.assertEqual((full["reason"], {x["ended"]["how"] for x in full["previous"]}), ("unconfirmed_replacement", {"ended"}))
        self.assertEqual(self.check(full, least(full))["previous"], full["previous"])
        # the same beside an open dispute, which is what the state then speaks of
        one = Line("fact", "apple 3", "stated", "human", "2026-12-01", None, [])
        other = Line("contradiction", "apple 4", "stated", "human", "2026-12-02", None, [one])
        full = ask_model([stated, inferred, one, other])
        self.assertEqual((full["state"], len(full["previous"])), ("disputed", 2))
        self.assertEqual(self.check(full, least(full))["previous"], full["previous"])

    def test_a_replacement_without_any_date_settles_nothing(self):
        stated = Line("fact", "apple 1", "stated", "human", "2026-12-01", "2026-12-03", [])
        inferred = Line("supersedes", "apple 2", "inferred", "ai", "2026-12-05", "2026-12-07", [stated])
        undated = without_stamp(Line("supersedes", "apple 3", "stated", "human", "2026-12-08", None, [inferred], dated=False))
        last = Line("supersedes", "apple 4", "stated", "human", "2026-12-09", None, [undated])
        full = ask_undated([stated, inferred, undated, last], {undated})
        self.assertEqual((full["reason"], len(full["previous"])), ("unconfirmed_replacement", 3))
        shown = {x["id"] for x in self.check(full, least(full))["previous"]}
        self.assertLessEqual({stated.key, inferred.key}, shown)

    def test_a_history_with_inferences_is_settled_once_a_human_says_so(self):
        """By an endorsement of each, or by a stated line after it."""
        first = Line("fact", "apple 0", "stated", "human", "2026-12-01", None, [])
        endorsed, stated = [first], [first]
        for n in range(1, 13):
            day = "2026-12-%02d" % (n // 2 + 2)
            endorsed.append(Line("supersedes", "apple %d" % n, "inferred", "ai", day, None, [endorsed[-1]]))
            stated.append(Line("supersedes", "apple %d" % n, "inferred" if n % 2 else "stated", "ai", day, None, [stated[-1]]))
        endorsed += [Line("endorsed", "yes", "stated", "human", "2026-12-08", None, [x]) for x in endorsed[1:]]
        for lines in (endorsed, stated):
            full = ask_model(lines)
            self.assertEqual((full["state"], len(full["previous"])), ("current", 12))
            self.assertEqual(self.check(full, least(full))["omitted"]["previous"]["count"], 12)
            self.assertEqual(len(pages(full, self.check(full, least(full))["omitted"]["previous"], 4000)), 12)

    def test_what_a_stated_line_settled_stays_so_beside_an_old_objection(self):
        lines = [Line("fact", "apple 0", "stated", "human", "2026-12-01", None, [])]
        for n in range(1, 11):
            lines.append(Line("supersedes", "apple %d" % n, "inferred", "ai", "2026-12-02", None, lines[-1:]))
        lines.append(Line("supersedes", "apple 11", "stated", "human", "2026-12-03", None, lines[-1:]))
        for more, state, kept in (([], "current", []), ([Line(
                "contradiction", "apple 12", "stated", "human", "2026-12-04", None, lines[:1])], "disputed", [lines[0].key])):
            full = ask_model(lines + more)
            short = self.check(full, least(full))
            self.assertEqual((full["state"], [x["id"] for x in short["previous"]]), (state, kept))
            self.assertEqual(len(pages(full, short["omitted"]["previous"], 1500)), 11 - len(kept))   # a few at a time

    def test_a_plan_and_its_withdrawal_come_together(self):
        """The plan has the latest first day, and would be shown first."""
        first = Line("fact", "apple 1", "stated", "human", "2026-12-01", None, [])
        second = Line("supersedes", "apple 2", "stated", "human", "2026-12-02", None, [first])
        plan = Line("supersedes", "apple 3", "stated", "human", "2026-12-09", None, [second])
        off = Line("supersedes", "apple 4", "stated", "human", "2026-12-04", None, [plan, second])
        last = Line("supersedes", "apple 5", "stated", "human", "2026-12-05", None, [off])
        full, seen = ask_model([first, second, plan, off, last]), set()
        self.assertEqual((full["state"], len(full["previous"])), ("current", 4))
        for limit in range(least(full), ba.size(full), 40):
            seen.add(len({plan.key, off.key} & {x["id"] for x in self.check(full, limit)["previous"]}))
        self.assertEqual(seen, {0, 2})

    def test_corrections_from_after_its_first_day_did_not_withdraw_a_plan(self):
        """A plan for 1 March, withdrawn on 15 February, and 100 corrections since that each still point at it."""
        first = Line("fact", "apple 0", "stated", "human", "2026-01-01", None, [])
        plan = Line("supersedes", "apple 1", "stated", "human", "2026-03-01", None, [first])
        off = Line("supersedes", "apple 2", "stated", "human", "2026-02-15", None, [plan, first])
        lines = [first, plan, off]
        for n in range(100):
            day = (datetime.date(2026, 3, 2) + datetime.timedelta(n)).isoformat()
            lines.append(Line("supersedes", "apple %d" % (n + 3), "stated", "human", day, None, [lines[-1], plan]))
        full = ask_model(lines)
        earlier = {x["id"]: x for x in full["previous"]}
        self.assertEqual((full["state"], [x["id"] for x in full["current"]], len(earlier)), ("current", [lines[-1].key], 102))
        self.assertEqual(earlier[plan.key]["ended"], {"how": "withdrawn", "on": "2026-02-15"})
        self.assertEqual(len(earlier[plan.key]["replaced_by"]), 101)   # its withdrawal, and every correction
        self.assertEqual(self.check(full, least(full))["previous"], [])
        short = self.check(full, 4000)
        self.assertEqual(short["current"], full["current"])
        self.assertEqual(len(short["previous"]), 4)   # the latest corrections, as there is room
        reference, places, larger = short["omitted"]["previous"], [short["previous"]], []
        while reference:   # as a caller with 4,000 bytes meets it
            try:
                page = ba.expanded(full, reference["expand"], 4000)
            except ba.Refused as why:
                page = ba.expanded(full, reference["expand"], why.body["needs_bytes"])
                larger.append(sorted(x["id"] for x in page["previous"]))
            places.append(page["previous"])
            reference = page.get("omitted", {}).get("previous")
        self.assertCountEqual([ba.dumps(x) for place in places for x in place], map(ba.dumps, full["previous"]))
        pair = sorted([plan.key, off.key])
        self.assertEqual([place for place in places if set(pair) & {x["id"] for x in place}], [[earlier[off.key], earlier[plan.key]]])
        # No line is shortened, and the plan names every line that points at it: its page is the one that needs more.
        self.assertEqual(larger, [pair])

    def test_a_plan_comes_with_all_that_withdrew_it_and_with_nothing_else_that_points_at_it(self):
        """Not with a withdrawal that was itself withdrawn, nor with an inference from before its first day,
        nor with a correction from that day or later."""
        first = Line("fact", "apple 0", "stated", "human", "2026-01-01", None, [])
        plan = Line("supersedes", "apple 1", "stated", "human", "2026-03-01", None, [first])
        never = Line("supersedes", "apple 2", "stated", "human", "2026-02-10", None, [plan])
        no = Line("supersedes", "apple 3", "stated", "human", "2026-02-05", None, [never])
        off = Line("supersedes", "apple 4", "stated", "human", "2026-02-15", None, [plan, first, no])
        again = Line("supersedes", "apple 5", "stated", "human", "2026-02-20", None, [plan, off])
        guess = Line("supersedes", "apple 6", "inferred", "ai", "2026-02-25", None, [plan, again])
        day = Line("supersedes", "apple 7", "stated", "human", "2026-03-01", None, [plan, guess])
        later = Line("supersedes", "apple 8", "stated", "human", "2026-03-02", None, [plan, day])
        lines = dict(first=first, plan=plan, never=never, no=no, off=off, again=again, guess=guess, day=day, later=later)
        names = {x.key: name for name, x in lines.items()}
        full = ask_model(list(lines.values()))
        told = {names[x["id"]]: x for x in full["current"] + full["previous"]}
        self.assertEqual((full["state"], [names[x["id"]] for x in full["current"]], len(told)), ("current", ["later"], 9))
        self.assertEqual((told["plan"]["ended"], told["never"]["ended"]),
                         ({"how": "withdrawn", "on": "2026-02-15"}, {"how": "withdrawn", "on": "2026-02-05"}))
        self.assertEqual([names[x] for x in told["plan"]["replaced_by"]], ["never", "off", "again", "guess", "day", "later"])
        short = self.check(full, least(full))
        self.assertEqual(short["previous"], [])
        self.assertEqual([[names[x] for x in group] for group in groups(full, short["omitted"]["previous"])],
                         [["day"], ["off", "again", "plan"], ["guess"], ["no", "never"], ["first"]])

    def test_what_the_smallest_budget_still_shows(self):
        for name, want in LAST.items():
            with self.subTest(name):
                full = ask(CASES[name])
                short = self.check(full, least(full))
                self.assertEqual(sorted(NAMES[x["id"]] for x in short["previous"]), sorted(want))

    def test_the_answer_does_not_grow_with_its_history(self):
        for state in ("current", "disputed", "previous"):
            for words in ("", UNICODE):
                sizes = []
                for corrections in (1, 10, 100):
                    with self.subTest(state, corrections=corrections, words=words):
                        full = history(corrections, state, words)
                        sizes.append(least(full))
                        short = self.check(full, sizes[-1])
                        self.assertEqual(short["omitted"]["previous"]["count"], corrections)
                        holding = full["previous"][-1:] if state == "previous" else full["current"]
                        self.assertEqual((short["previous"] + short["current"]), holding)
                        found = pages(full, short["omitted"]["previous"], sizes[-1] + 400)
                        self.assertEqual({x["id"] for x in found}, {x["id"] for x in full["previous"]} - {x["id"] for x in holding})
                self.assertLess(max(sizes) - min(sizes), 10)   # the digits of the numbers

    def test_more_room_shows_the_latest_corrections_first(self):
        full = history(100)
        shown = [x["line"] for x in self.check(full, 8000)["previous"]]
        self.assertGreater(len(shown), 2)
        self.assertEqual(shown, list(range(107 - len(shown), 107)))

    def test_bytes_are_counted_and_not_characters(self):
        full = history(3, words=UNICODE)
        text = ba.dumps(full)
        self.assertGreater(len(text.encode()), len(text))
        self.assertIn("保存期間 🗂️", text)
        self.assertFalse([c for c in "\u202e\x7f\u2028" if c in text])   # escaped, for a terminal
        self.assertEqual(json.loads(text), full)
        self.assertNotEqual(ba.bounded(full, len(text)), full)

    def test_a_budget_too_small_for_the_citations_shows_nothing_of_the_answer(self):
        for state in ("current", "disputed", "previous"):
            needs = least(history(10, state))
            with self.subTest(state), self.assertRaises(ba.Refused) as caught:
                ba.bounded(history(10, state), needs - 1)
            self.assertEqual(caught.exception.body, {"error": "budget_too_small", "max_bytes": needs - 1, "needs_bytes": needs})
        self.assertLess(ba.size({"error": "budget_too_small", "max_bytes": 10 ** 12, "needs_bytes": 10 ** 12}), ba.LEAST)

    def test_one_side_of_a_dispute_is_never_shown_alone(self):
        full = history(10, "disputed")
        needs, seen = least(full), 0
        for limit in range(ba.LEAST, needs + 1500, 97):
            try:
                self.assertEqual(ba.bounded(full, limit)["current"], full["current"])
                seen += 1
            except ba.Refused:
                self.assertLess(limit, needs)
        self.assertGreater(seen, 10)

    def test_a_settled_objection_is_left_out_only_with_a_word_about_it(self):
        full = ask(CASES["settled-objection"])
        self.assertEqual(self.check(full, least(full))["omitted"]["previous"]["contradictions"], 1)
        self.assertNotIn("contradictions", self.check(history(10), 3000)["omitted"]["previous"])

    def test_an_objection_to_a_line_that_is_shown_stays_even_if_it_is_over(self):
        full = history(10)
        full["previous"][4]["contradicts"] = [full["current"][0]["id"]]
        full["previous"][2]["contradicts"] = [full["previous"][4]["id"]]   # and what objects to that
        full["previous"][7]["contradicts"] = [full["previous"][6]["id"]]   # settled, among themselves
        short = self.check(full, least(full))
        self.assertEqual([x["line"] for x in short["previous"]], [9, 11])
        self.assertEqual(short["omitted"]["previous"]["contradictions"], 1)

    def test_no_budget_shows_one_side_of_a_settled_contradiction(self):
        """Neither an answer nor a page of its history."""
        full = history(12)
        pair = {full["previous"][8]["id"], full["previous"][2]["id"]}
        full["previous"][8]["contradicts"] = [full["previous"][2]["id"]]
        needs, seen = least(full), set()
        for limit in range(needs, ba.size(full) + 100, 53):
            short = self.check(full, limit)
            seen.add(len(pair & {x["id"] for x in short["previous"]}))
        self.assertEqual(seen, {0, 2})
        reference = self.check(full, needs)["omitted"]["previous"]
        for limit in range(3000, 9000, 211):
            page = ba.expanded(full, reference["expand"], limit)
            self.assertIn(len(pair & {x["id"] for x in page["previous"]}), (0, 2))
            self.assertCountEqual([x["id"] for x in pages(full, reference, limit)], [x["id"] for x in full["previous"]])

    def test_a_reference_is_good_only_for_the_answer_it_came_from(self):
        full = history(10)
        reference = self.check(full, least(full))["omitted"]["previous"]["expand"]
        changed = copy.deepcopy(full)
        changed["current"][0]["checksum"] = "sha256:" + "0" * 64
        beyond, other = reference.replace("/0/0/", "/0/10/"), reference.replace("/0/0/", "/1/0/")
        for answer, given in ((changed, reference), (history(11), reference), (full, beyond), (full, other), (ask(CASES["ended"]), reference)):
            with self.assertRaises(ba.Refused) as caught:
                ba.expanded(answer, given, 10 ** 6)
            self.assertEqual(caught.exception.body, {"error": "answer_changed"})
        with self.assertRaises(ba.Refused) as caught:
            ba.expanded(full, reference, ba.LEAST)
        needs = caught.exception.body["needs_bytes"]
        self.assertEqual(len(ba.expanded(full, reference, needs)["previous"]), 1)
        with self.assertRaises(ba.Refused):
            ba.expanded(full, reference, needs - 1)
        two = ba.size(ba.expanded(full, reference, 2 * needs))
        self.assertEqual([len(ba.expanded(full, reference, limit)["previous"]) for limit in (two - 1, two)], [1, 2])

    def test_each_project_of_one_name_has_references_of_its_own(self):
        full = {**ask(CASES["same-name-projects"]), "projects": [
            {"vault": "org", "note": "%s.md" % name, "answer": answer}
            for name, answer in (("a", history(10)), ("b", history(12, "disputed")))]}
        short = self.check(full, least(full))
        for project, count in zip(short["projects"], (10, 12)):
            page = ba.expanded(full, project["answer"]["omitted"]["previous"]["expand"], 10 ** 6)
            self.assertEqual((page["state"], page["reason"]), ("unknown", "same_name"))   # still to be chosen
            self.assertEqual(page["project"], {"vault": "org", "note": project["note"]})
            self.assertEqual(len(page["previous"]), count)

    def test_a_reference_names_its_project_and_the_whole_answer(self):
        same = history(10)   # one history that leads to both notes gives two equal answers
        full = {**ask(CASES["same-name-projects"]), "projects": [
            {"vault": "org", "note": name, "answer": copy.deepcopy(same)} for name in ("a.md", "b.md")]}
        first, second = (x["answer"]["omitted"]["previous"]["expand"] for x in self.check(full, least(full))["projects"])
        self.assertEqual([ba.expanded(full, x, 10 ** 6)["project"]["note"] for x in (first, second)], ["a.md", "b.md"])
        full["projects"][1]["answer"] = history(10, "disputed")
        with self.assertRaises(ba.Refused) as caught:   # the first project is as it was, and the answer is not
            ba.expanded(full, first, 10 ** 6)
        self.assertEqual(caught.exception.body, {"error": "answer_changed"})

    def test_leads_come_first_where_there_is_no_answer(self):
        full = {**history(10, "previous"), "state": "unknown", "reason": "unconfirmed"}
        full["leads"] = [{"vault": "org", "note": "%d.md" % n, "checksum": "sha256:" + "0" * 64} for n in range(30)]
        short = self.check(full, least(full) + 1000)
        self.assertGreater(len(short["leads"]), 5)
        self.assertEqual(len(short["previous"]), 1)
        self.assertEqual(pages(full, short["omitted"]["leads"], 500), full["leads"][len(short["leads"]):])


class Command(unittest.TestCase):
    def run_it(self, *args):
        done = subprocess.run([sys.executable, COMMAND, *args], capture_output=True)
        return done.returncode, done.stdout, done.stderr.decode()

    question = ("--replay", "--on", "2026-12-10", "support rota")

    def test_it_asks_what_the_client_asks(self):
        whole = json.loads(subprocess.check_output(
            [sys.executable, COMMAND.replace("bounded_answer", "current_answer"), "--json", *self.question]))
        code, out, _ = self.run_it("--max-bytes", "9000", *self.question)
        self.assertEqual((code, json.loads(out)), (0, whole))
        code, out, _ = self.run_it("--max-bytes", "1500", *self.question)
        self.assertEqual((code, json.loads(out)), (0, ba.bounded(whole, 1500)))
        self.assertLessEqual(len(out), 1500)
        code, page, _ = self.run_it(*self.question, "--max-bytes=1500", "--expand", json.loads(out)["omitted"]["previous"]["expand"])
        self.assertEqual((code, json.loads(page)["previous"]), (0, whole["previous"]))

    def test_a_refusal_has_an_exit_code_of_its_own(self):
        code, out, _ = self.run_it("--max-bytes", "256", *self.question)
        self.assertEqual((code, json.loads(out)["error"]), (ba.REFUSED, "budget_too_small"))
        self.assertLessEqual(len(out), 256)
        code, out, _ = self.run_it("--max-bytes", "9000", "--expand", "previous/0/0/" + "0" * 16, *self.question)
        self.assertEqual((code, json.loads(out)), (ba.REFUSED, {"error": "answer_changed"}))

    def test_an_error_of_the_client_is_no_answer(self):
        code, out, err = self.run_it("--max-bytes", "9000", "--replay", "--on", "2026-12-10", "never recorded")
        self.assertEqual((code, out), (1, b""))
        self.assertIn("no recorded response", err)

    def test_wrong_arguments(self):
        for args in (self.question, ("--max-bytes", "255", *self.question), ("--max-bytes", "many", *self.question),
                     ("--max-bytes", "9000", "--expand", "all", *self.question), ("--max-bytes", "9000"),
                     ("--max-bytes", "9000", "--unheard-of", *self.question)):
            with self.subTest(args):
                code, out, _ = self.run_it(*args)
                self.assertEqual((code, out), (2, b""))

    def test_words_that_look_like_options(self):
        code, _, err = self.run_it("--max-bytes", "9000", "--replay", "--on", "2026-12-10", "--", "--max-bytes")
        self.assertEqual(code, 1)
        self.assertIn("[Mm][Aa][Xx]", err)   # the client looked for the word

    def test_utf8_whatever_the_locale(self):
        full, out = history(3, words=UNICODE), io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        with unittest.mock.patch.object(ba, "ask", return_value=full), unittest.mock.patch.object(sys, "stdout", out), \
                unittest.mock.patch.object(sys, "argv", ["bounded_answer.py", "--max-bytes", "90000"]):
            ba.main()
        self.assertEqual(json.loads(out.buffer.getvalue().decode("utf-8")), full)


if __name__ == "__main__":
    unittest.main()
