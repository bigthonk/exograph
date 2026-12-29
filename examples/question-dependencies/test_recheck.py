"""Synthetic scoped reads using the portable binary, with no remote or model."""

from collections import Counter
import copy
import json
import os
from pathlib import Path
import random
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo as d
import recheck

BINARY = Path(os.environ.get("EXOGRAPH", d.HERE.parents[1] / "rattle/rust/target/debug/exograph")).resolve()
DAYS = ("2026-04-01", "2026-04-02", "2026-04-03")
PARK_LOAD = d.needs(d.PARK, d.LOAD)


def graphs(count, seed=1383):
    """Small random dependency graphs, with self-dependencies, cycles and repeated edges."""
    rng = random.Random(seed)
    for _ in range(count):
        questions = {}
        for i in range(rng.randint(1, 4)):
            state = rng.choice(("missing", "yes", "no", "disputed"))
            dated = state != "missing"
            questions[f"q{i}"] = dict(
                state=state, measurable=rng.random() < 0.5, day=rng.choice(DAYS) if dated else None,
                answer=f"answer{i}" if dated else None,
                disputes=[f"doubt{i}"] if state == "disputed" else [])
        edges = [dict(ref=f"e{i}", dependent=rng.choice(list(questions)),
                      premise=rng.choice(list(questions)), needs=rng.choice(("yes", "no")),
                      contested=[f"objection{i}"] if rng.random() < 0.25 else [], retired=None)
                 for i in range(rng.randint(0, 6))]
        yield questions, edges


def routes(edges, name, usable=lambda edge: True):
    """Every chain of dependencies upwards from a question that repeats no dependent."""
    def extend(route, seen, last):
        for edge in edges:
            if edge["dependent"] == last and usable(edge):
                yield route + [edge]
                if edge["premise"] not in seen:
                    yield from extend(route + [edge], seen | {edge["premise"]}, edge["premise"])
    return extend([], {name}, name)


def by_definition(questions, edges):
    """Read each status off the written rules, one chain of dependencies at a time."""
    def usable(name):
        found = questions[name]
        return found["state"] in ("yes", "no") and name not in outdated

    outdated = {name for name, found in questions.items()
                if found["day"] is not None and not found["measurable"] and any(
                    edge["dependent"] == name and questions[edge["premise"]]["day"] is not None
                    and questions[edge["premise"]]["day"] > found["day"] for edge in edges)}

    def holds(edge):
        return usable(edge["premise"]) and questions[edge["premise"]]["state"] == edge["needs"]

    # An answer counts when it is usable and every dependency on every chain above it holds.
    counted = {name for name in questions
               if usable(name) and all(holds(route[-1]) for route in routes(edges, name))}

    def refuted(route):
        last = route[-1]
        return (last["premise"] in counted
                and questions[last["premise"]]["state"] == recheck.OPPOSITE[last["needs"]])

    shortest = {}
    for name in questions:
        found = [len(route) for route in routes(edges, name, lambda e: not e["contested"])
                 if refuted(route)]
        if found:
            shortest[name] = min(found)

    def seen(name):
        state = questions[name]["state"]
        return ("invalidated" if name in shortest else state if name in counted
                else "disputed" if state == "disputed" else "outdated" if name in outdated
                else "awaiting" if state in ("yes", "no") else "open")

    result = {}
    for name, question in questions.items():
        above = [edge for edge in edges if edge["dependent"] == name]
        unmet = {edge["ref"] for edge in above
                 if not (edge["premise"] in counted
                         and questions[edge["premise"]]["state"] == edge["needs"])}
        status = ("invalidated" if name in shortest else "answered" if name in counted
                  else "awaiting" if unmet else "answerable")
        needs = ("dispute review" if question["state"] == "disputed"
                 else "measurement" if question["measurable"] else "decision")
        newer = sorted(edge["ref"] for edge in above if name in outdated
                       and questions[edge["premise"]]["day"] is not None
                       and questions[edge["premise"]]["day"] > question["day"])
        result[name] = dict(status=status, unmet=unmet, above={edge["ref"] for edge in above},
                            needs=needs if status == "answerable" else None,
                            steps=shortest.get(name), outdated_by=newer or None,
                            found={edge["ref"]: seen(edge["premise"]) for edge in above},
                            contested={edge["ref"]: edge["contested"] for edge in above
                                       if edge["contested"]})
    return result, counted


def doubt(questions, name):
    return dict(questions, **{name: dict(questions[name], state="disputed", disputes=["doubt"])})


class Judgement(unittest.TestCase):
    def test_every_status_and_reason_against_the_written_rules(self):
        seen, found = set(), set()
        for questions, edges in graphs(6000):
            original = copy.deepcopy((questions, edges))
            judged = recheck.evaluate(questions, edges)
            self.assertEqual((questions, edges), original)
            expected, counted = by_definition(questions, edges)
            self.assertEqual(judged.keys(), questions.keys())
            named = {edge["ref"]: edge for edge in edges}
            for name, want in expected.items():
                got = judged[name]
                context = json.dumps([questions, edges, name])
                self.assertEqual(got["status"], want["status"], context)
                self.assertEqual(got.get("needs"), want["needs"], context)
                self.assertEqual("outdated_by" in got and [s["dependency"] for s in got["outdated_by"]],
                                 want["outdated_by"] or False, context)
                self.assertEqual(got["contested"], want["contested"], context)
                self.assertNotIn("unmet", got)
                cited = [step["dependency"] for step in got["reasons"]]
                seen.add(got["status"])
                for step in got["reasons"] + got.get("outdated_by", []):
                    edge = named[step["dependency"]]
                    self.assertEqual((step["premise"], step["needs"]),
                                     (edge["premise"], edge["needs"]))
                    self.assertEqual(step.get("contested", []), edge["contested"])
                    premise = questions[edge["premise"]]
                    self.assertEqual((step.get("answer"), step.get("day")),
                                     (premise["answer"], premise["day"]))
                    self.assertEqual(step.get("disputes", []), premise["disputes"])
                    self.assertEqual(step["found"],
                                     expected[edge["dependent"]]["found"][edge["ref"]], context)
                    found.add(step["found"])
                if want["status"] == "invalidated":
                    self.assertEqual(len(cited), want["steps"], context)
                    self.assertEqual(named[cited[0]]["dependent"], name)
                    for near, far in zip(cited, cited[1:]):
                        self.assertEqual(named[near]["premise"], named[far]["dependent"])
                    self.assertFalse(any(named[ref]["contested"] for ref in cited))
                    *through, last = got["reasons"]
                    self.assertEqual({step["found"] for step in through} - {"invalidated"}, set())
                    self.assertEqual(last["found"], recheck.OPPOSITE[last["needs"]])
                    self.assertIn(last["premise"], counted)
                else:
                    shown = want["unmet"] if want["status"] == "awaiting" else want["above"]
                    self.assertEqual(cited, sorted(shown), context)
                    self.assertEqual(want["status"] == "awaiting",
                                     any(s["found"] != s["needs"] for s in got["reasons"]))
                    if want["status"] == "answered":
                        self.assertFalse(want["unmet"])
        self.assertEqual(seen, {"answerable", "answered", "awaiting", "invalidated"})
        self.assertEqual(found, {"yes", "no", "open", "awaiting", "disputed", "outdated",
                                 "invalidated"})

    def test_a_reversal_reaches_only_what_depends_on_it(self):
        changed = 0
        for questions, edges in graphs(3000, seed=83):
            if questions["q0"]["state"] not in ("yes", "no"):
                continue
            below, todo = {"q0"}, ["q0"]
            while todo:
                name = todo.pop()
                for edge in edges:
                    if edge["premise"] == name and edge["dependent"] not in below:
                        below.add(edge["dependent"])
                        todo.append(edge["dependent"])
            before = recheck.evaluate(questions, edges)
            turned = dict(questions, q0=dict(questions["q0"], day="2026-04-04", answer="reversal",
                                             state=recheck.OPPOSITE[questions["q0"]["state"]]))
            after = recheck.evaluate(turned, edges)
            for name in questions:
                if name not in below:
                    self.assertEqual(after[name], before[name])
            changed += any(after[name] != before[name] for name in below - {"q0"})
        self.assertGreater(changed, 300)

    def test_a_decision_must_follow_the_answers_it_rests_on(self):
        def question(state="missing", measurable=False, day=None):
            return dict(state=state, measurable=measurable, day=day, answer=state + "!", disputes=[])

        edges = [dict(ref="e1", dependent="permit", premise="depth", needs="yes", contested=[]),
                 dict(ref="e2", dependent="sailing", premise="permit", needs="yes", contested=[])]
        for permit, measured, expected in (
                ("2026-04-01", "2026-04-02", ("answerable", "awaiting")),
                ("2026-04-02", "2026-04-02", ("answered", "answered")),
                ("2026-04-03", "2026-04-02", ("answered", "answered"))):
            questions = dict(depth=question("yes", True, measured), permit=question("yes", day=permit),
                             sailing=question("yes", day="2026-04-03"))
            judged = recheck.evaluate(questions, edges)
            self.assertEqual((judged["permit"]["status"], judged["sailing"]["status"]), expected)
            if expected[0] == "answerable":
                self.assertEqual(judged["permit"]["needs"], "decision")
                newer = dict(dependency="e1", premise="depth", needs="yes", found="yes",
                             answer="yes!", day="2026-04-02")
                self.assertEqual((judged["permit"]["outdated_by"], judged["permit"]["reasons"]),
                                 ([newer], [newer]))
                # The later sailing decision waits for the permit to be decided again.
                self.assertEqual(judged["sailing"]["reasons"], [dict(
                    dependency="e2", premise="permit", needs="yes", found="outdated", answer="yes!",
                    day="2026-04-01")])
                # Doubting the measurement, or the permit, grants no new permit.
                for doubted in ("depth", "permit"):
                    judged = recheck.evaluate(doubt(questions, doubted), edges)
                    self.assertEqual((judged["permit"]["status"],
                                      [s["dependency"] for s in judged["permit"]["outdated_by"]]),
                                     ("awaiting" if doubted == "depth" else "answerable", ["e1"]))
                    self.assertEqual(judged["sailing"]["status"], "awaiting")
                # A measurement is no decision, and an earlier one stands.
                questions["permit"]["measurable"] = True
                self.assertEqual(recheck.evaluate(questions, edges)["permit"]["status"], "answered")

        # A permit given after a failed measurement has lost its point. Doubting the
        # measurement makes it wait. It never makes it an answer again.
        questions = dict(depth=question("no", True, "2026-04-02"),
                         permit=question("yes", day="2026-04-03"), sailing=question())
        judged = recheck.evaluate(questions, edges)
        self.assertEqual([judged[name]["status"] for name in ("permit", "sailing")],
                         ["invalidated", "invalidated"])
        judged = recheck.evaluate(doubt(questions, "depth"), edges)
        self.assertEqual([judged[name]["status"] for name in ("depth", "permit", "sailing")],
                         ["answerable", "awaiting", "awaiting"])
        self.assertEqual([step["found"] for step in judged["sailing"]["reasons"]], ["awaiting"])

    def test_an_objection_never_moves_another_question_forward(self):
        ready = ("answered", "answerable")
        moved = demoted = 0
        for questions, edges in graphs(4000, seed=7):
            before = recheck.evaluate(questions, edges)
            # An objection to a recorded answer, or to a dependency that had none.
            later = [(name, doubt(questions, name), edges) for name in questions
                     if questions[name]["state"] in ("yes", "no")]
            later += [(None, questions, [dict(e, contested=["new"]) if e is edge else e for e in edges])
                      for edge in edges if not edge["contested"]]
            for doubted, disputed, contested in later:
                after = recheck.evaluate(disputed, contested)
                for name in questions:
                    self.assertEqual("outdated_by" in after[name], "outdated_by" in before[name])
                    if name != doubted and after[name]["status"] in ready:
                        self.assertEqual(after[name]["status"], before[name]["status"],
                                         json.dumps([questions, edges, doubted, name]))
                    moved += after[name]["status"] != before[name]["status"]
            # An objection to a withdrawal puts a disputed dependency back. That can only
            # hold a question back, or leave its decision out of date.
            for dependent in questions:
                for premise in questions:
                    back = dict(ref="back", dependent=dependent, premise=premise, needs="yes",
                                contested=["new"])
                    after = recheck.evaluate(questions, edges + [back])
                    for name in questions:
                        change = before[name]["status"], after[name]["status"]
                        context = json.dumps([questions, edges, back, name])
                        if change == ("answered", "answerable"):
                            self.assertEqual((name, after[name]["needs"]), (dependent, "decision"))
                            self.assertEqual(["back"], [step["dependency"]
                                                        for step in after[name]["outdated_by"]], context)
                            demoted += 1
                        elif change[1] in ready:
                            self.assertEqual(*change, context)
        self.assertGreater(moved, 1000)
        self.assertGreater(demoted, 10)

    def test_answers_in_a_cycle_count_together_or_not_at_all(self):
        def question(state):
            return dict(state=state, measurable=True, day="2026-04-01" if state != "missing" else None,
                        answer=state if state != "missing" else None, disputes=[])

        edges = [dict(ref="e1", dependent="a", premise="b", needs="yes", contested=[]),
                 dict(ref="e2", dependent="b", premise="a", needs="yes", contested=[]),
                 dict(ref="e3", dependent="c", premise="a", needs="no", contested=[])]
        for a, b, expected in (("yes", "yes", ("answered", "answered", "invalidated")),
                               ("no", "yes", ("awaiting", "awaiting", "awaiting")),
                               ("no", "missing", ("awaiting", "awaiting", "awaiting")),
                               ("missing", "missing", ("awaiting", "awaiting", "awaiting"))):
            judged = recheck.evaluate(dict(a=question(a), b=question(b), c=question("missing")), edges)
            self.assertEqual(tuple(judged[name]["status"] for name in "abc"), expected, (a, b))
        # Two decisions that need each other count only when neither is older than the other.
        for first, second, expected in (("2026-04-02", "2026-04-02", ("answered", "answered")),
                                        ("2026-04-02", "2026-04-03", ("awaiting", "awaiting"))):
            decided = {name: dict(question("yes"), measurable=False, day=day)
                       for name, day in (("a", first), ("b", second))}
            judged = recheck.evaluate(decided, edges[:2])
            self.assertEqual((judged["a"]["status"], judged["b"]["status"]), expected)
            self.assertEqual(["outdated_by" in judged[name] for name in "ab"],
                             [first != second, False])
            if first != second:
                self.assertEqual([step["found"] for name in "ab" for step in judged[name]["reasons"]],
                                 ["awaiting", "outdated"])
        own = [dict(ref="e4", dependent="a", premise="a", needs="yes", contested=[])]
        self.assertEqual([recheck.evaluate(dict(a=question(state)), own)["a"]["status"]
                          for state in ("yes", "no", "missing")], ["answered", "awaiting", "awaiting"])


class Bridge(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        d.seed(self.root, d.HELD)

    def read(self, adopted=d.HELD, asked=(d.PARK,), actor="person:reader", *extra, code=0):
        d.sync(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        original = files()
        result = d.run(BINARY, self.root, adopted, asked, actor, *extra)
        self.assertEqual(files(), original)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if code == 2:
            self.assertEqual(result.stdout, "")
            return None
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        if code:
            self.assertEqual(report, {"coverage": "incomplete", "adopted": None, "questions": None})
        return report

    def entries(self, report):
        refs = [entry["ref"] for entry in report["questions"]]
        self.assertEqual(len(set(refs)), len(refs))
        beside = [entry["ref"] for entry in report["premises"]]
        self.assertEqual(sorted(set(beside)), beside)
        judged = {entry["ref"] for entry in report["questions"] if entry["status"] != "independent"}
        self.assertFalse(judged & set(beside))
        for entry in report["questions"] + report["premises"]:
            for step in entry["reasons"] + entry.get("unmet", []):
                self.assertIn(step["premise"], judged | set(beside))
        return {entry["ref"]: entry for entry in report["questions"]}

    def summary(self, report):
        return {line: (self.entries(report)[d.name("Checks", line)]["was"],
                       self.entries(report)[d.name("Checks", line)]["status"])
                for line in d.QUESTIONS}

    def test_diamond_cycle_and_unrelated_question_then_reversal(self):
        held = self.read()
        self.assertEqual(held["coverage"], "complete")
        self.assertEqual(held["adopted"], dict(
            ref=d.name("Checks", d.HELD), question=d.name("Checks", d.LOAD), answer="yes",
            state="current", current=d.name("Checks", d.HELD), disputes=[]))
        self.assertEqual(self.summary(held), {
            d.LOAD: ("answerable", "answered"), d.RAILS: ("awaiting", "answerable"),
            d.CYCLES: ("awaiting", "answerable"), d.RAMPS: ("awaiting", "awaiting"),
            d.SIGNS: ("awaiting", "awaiting"), d.ROUTE: ("awaiting", "awaiting"),
            d.PARK: ("independent", "independent")})
        self.assertEqual([entry["ref"] for entry in held["questions"]][0], d.name("Checks", d.LOAD))
        self.assertEqual(sorted(held), ["adopted", "coverage", "objections", "premises", "questions",
                                        "restored", "retired"])
        common = {"ref", "question", "measurable", "state", "answer", "day", "disputes", "was",
                  "status", "reasons", "contested"}
        self.assertEqual({entry["status"]: set(entry) - common for entry in held["questions"]}, {
            "answered": set(), "answerable": {"needs"}, "awaiting": set(), "independent": set()})
        first = self.entries(held)
        load, rails, cycles, ramps, signs, route, park = (
            first[d.name("Checks", line)] for line in d.QUESTIONS)
        self.assertEqual((rails["needs"], cycles["needs"]), ("measurement", "decision"))
        met = dict(dependency=d.name("Depends", d.RAILS_LOAD), premise=load["ref"], needs="yes",
                   found="yes", answer=d.name("Checks", d.HELD), day="2026-04-02")
        self.assertEqual(rails["reasons"], [met])
        doubt = [d.name("Objections", d.WALKING)]
        self.assertEqual(cycles["reasons"], [dict(met, dependency=d.name("Depends", d.CYCLES_LOAD),
                                                  contested=doubt)])
        self.assertEqual(sorted(ramps["reasons"], key=lambda step: step["premise"]), sorted([
            dict(dependency=d.name("Depends", d.RAMPS_RAILS), premise=rails["ref"], needs="yes",
                 found="open"),
            dict(dependency=d.name("Depends", d.RAMPS_CYCLES), premise=cycles["ref"], needs="yes",
                 found="open")], key=lambda step: step["premise"]))
        self.assertEqual({step["premise"] for step in signs["reasons"]}, {cycles["ref"], route["ref"]})
        self.assertEqual([step["premise"] for step in route["reasons"]], [signs["ref"]])
        self.assertEqual((park["reasons"], park["state"], held["retired"]), ([], "missing", []))
        self.assertEqual((held["premises"], load["day"], rails["contested"]), ([], "2026-04-02", {}))
        self.assertEqual(cycles["contested"], {d.name("Depends", d.CYCLES_LOAD): doubt})

        # The same answer for another reader and after a rebuilt index.
        self.assertEqual(self.read(actor="person:warden"), held)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.read(), held)

        d.seed(self.root, d.HELD, d.FAILED)
        failed = self.read(d.FAILED)
        self.assertEqual((failed["adopted"]["answer"], failed["adopted"]["state"]), ("no", "current"))
        self.assertEqual(self.summary(failed), {
            d.LOAD: ("answerable", "answered"), d.RAILS: ("awaiting", "invalidated"),
            d.CYCLES: ("awaiting", "awaiting"), d.RAMPS: ("awaiting", "invalidated"),
            d.SIGNS: ("awaiting", "awaiting"), d.ROUTE: ("awaiting", "awaiting"),
            d.PARK: ("independent", "independent")})
        second = self.entries(failed)
        refuted = dict(met, found="no", answer=d.name("Checks", d.FAILED), day="2026-04-03")
        self.assertEqual(second[rails["ref"]]["reasons"], [refuted])
        # The shortest chain runs through the railings, never through the disputed line.
        self.assertEqual(second[ramps["ref"]]["reasons"], [
            dict(dependency=d.name("Depends", d.RAMPS_RAILS), premise=rails["ref"], needs="yes",
                 found="invalidated"), refuted])
        self.assertEqual(second[cycles["ref"]]["reasons"], [
            dict(refuted, dependency=d.name("Depends", d.CYCLES_LOAD), contested=doubt)])
        # Only what rests on the load test changed.
        for unchanged in (signs, route, park):
            self.assertEqual(second[unchanged["ref"]], unchanged)
        for changed in (load, rails, cycles, ramps):
            self.assertNotEqual(second[changed["ref"]], changed)

        # The earlier line is no longer the answer. The records are judged as they stand.
        stale = self.read(d.HELD)
        self.assertEqual(stale["adopted"], dict(
            ref=d.name("Checks", d.HELD), question=load["ref"], answer="yes", state="replaced",
            current=d.name("Checks", d.FAILED), disputes=[]))
        self.assertEqual(stale["questions"], failed["questions"])

    def test_a_measurement_does_not_stand_in_for_a_current_decision(self):
        allowed = d.answer(d.CYCLES, "yes", 1)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, allowed)
        found = self.entries(self.read())
        cycles, signs = found[d.name("Checks", d.CYCLES)], found[d.name("Checks", d.SIGNS)]
        self.assertEqual((cycles["state"], cycles["status"], cycles["needs"]),
                         ("yes", "answerable", "decision"))
        self.assertEqual(cycles["answer"], d.name("Checks", allowed))
        newer = dict(dependency=d.name("Depends", d.CYCLES_LOAD), premise=d.name("Checks", d.LOAD),
                     needs="yes", found="yes", answer=d.name("Checks", d.HELD), day="2026-04-02",
                     contested=[d.name("Objections", d.WALKING)])
        self.assertEqual((cycles["outdated_by"], cycles["day"]), ([newer], "2026-04-01"))
        waiting = {step["premise"]: step for step in signs["reasons"]}[cycles["ref"]]
        self.assertEqual((waiting["found"], waiting["answer"], waiting["day"]),
                         ("outdated", cycles["answer"], "2026-04-01"))
        # The permission is the latest line of its question, and still not one to rely on.
        report = self.read(allowed)
        self.assertEqual((report["adopted"]["state"], report["adopted"]["current"]),
                         ("outdated", d.name("Checks", allowed)))

        # Doubting the load test afterwards grants no new permission.
        doubt = d.objection("Checks", d.HELD, "The gauge was not zeroed", 3)
        d.note(self.root, "Objections", d.WALKING, doubt)
        found = self.entries(self.read())
        cycles, signs = found[cycles["ref"]], found[signs["ref"]]
        disputed = dict(newer, found="disputed", disputes=[d.name("Objections", doubt)])
        self.assertEqual((cycles["state"], cycles["status"], cycles["outdated_by"]),
                         ("yes", "awaiting", [disputed]))
        self.assertEqual(cycles["reasons"], [disputed])
        self.assertEqual(signs["status"], "awaiting")
        self.assertEqual({step["found"] for step in signs["reasons"]}, {"outdated", "open"})
        d.note(self.root, "Objections", d.WALKING)

        again = d.answer(allowed, "yes", 2)
        fits = d.answer(d.RAILS, "yes", 1)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, allowed, again, fits)
        found = self.entries(self.read())
        cycles, rails = found[cycles["ref"]], found[d.name("Checks", d.RAILS)]
        self.assertEqual((cycles["status"], cycles["answer"]), ("answered", d.name("Checks", again)))
        self.assertNotIn("outdated_by", cycles)
        # The objection to its dependency stays in view although nothing waits on it.
        self.assertEqual((cycles["reasons"], cycles["contested"]), (
            [newer], {d.name("Depends", d.CYCLES_LOAD): [d.name("Objections", d.WALKING)]}))
        self.assertEqual(self.read(again)["adopted"]["state"], "current")
        self.assertEqual(self.read(allowed)["adopted"]["state"], "replaced")
        # The earlier railing measurement counts now, so the ramps can be measured.
        self.assertEqual((rails["status"], rails["was"]), ("answered", "awaiting"))
        ramps = found[d.name("Checks", d.RAMPS)]
        self.assertEqual((ramps["status"], ramps["needs"], len(ramps["reasons"])),
                         ("answerable", "measurement", 2))

        # A failed test voids the railing result. Its recorded answer stays in view.
        failed = d.answer(d.HELD, "no", 3)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, allowed, again, fits, failed)
        found = self.entries(self.read(failed))
        rails, cycles = found[rails["ref"]], found[cycles["ref"]]
        self.assertEqual((rails["status"], rails["state"], rails["answer"]),
                         ("invalidated", "yes", d.name("Checks", fits)))
        # The disputed line cannot void the earlier permission, which is no longer current.
        self.assertEqual((cycles["status"], cycles["state"], cycles["outdated_by"]),
                         ("awaiting", "yes", cycles["reasons"]))
        self.assertEqual([(step["found"], step["answer"]) for step in cycles["reasons"]],
                         [("no", d.name("Checks", failed))])

    def test_doubting_a_failed_measurement_revives_no_permission(self):
        depth = d.observation("question", "measurable: Is the river below the flood mark?")
        permit = d.observation("question", "Has the harbour office issued the works permit?")
        permit_depth, rails_permit = d.needs(permit, depth), d.needs(d.RAILS, permit)
        above, issued = d.answer(depth, "no", 2), d.answer(permit, "yes", 3)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, depth, permit, above, issued)
        d.note(self.root, "Depends", *d.DEPENDS, permit_depth, rails_permit)
        failed = dict(dependency=d.name("Depends", permit_depth), premise=d.name("Checks", depth),
                      needs="yes", found="no", answer=d.name("Checks", above), day="2026-04-02")
        through = dict(dependency=d.name("Depends", rails_permit), premise=d.name("Checks", permit),
                       needs="yes", found="invalidated", answer=d.name("Checks", issued),
                       day="2026-04-03")
        # The permit was issued after the river was found too high. It has lost its point.
        report = self.read(issued)
        found = self.entries(report)
        office, rails = found[d.name("Checks", permit)], found[d.name("Checks", d.RAILS)]
        self.assertEqual((report["adopted"]["state"], report["adopted"]["current"]),
                         ("invalidated", d.name("Checks", issued)))
        self.assertEqual((office["status"], office["state"], office["reasons"]),
                         ("invalidated", "yes", [failed]))
        self.assertEqual((rails["status"], rails["was"], rails["reasons"]),
                         ("invalidated", "invalidated", [through, failed]))

        # Doubting the measurement makes the permit wait. It is never an answer again.
        doubt = d.objection("Checks", above, "The gauge was read at high tide", 4)
        d.note(self.root, "Objections", d.WALKING, doubt)
        report = self.read(issued)
        found = self.entries(report)
        office, rails = found[office["ref"]], found[rails["ref"]]
        doubted = dict(failed, found="disputed", disputes=[d.name("Objections", doubt)])
        self.assertEqual((report["adopted"]["state"], report["adopted"]["disputes"]), ("awaiting", []))
        self.assertEqual((office["status"], office["was"], office["state"], office["reasons"]),
                         ("awaiting", "awaiting", "yes", [doubted]))
        self.assertEqual((rails["status"], rails["was"], rails["reasons"]),
                         ("awaiting", "awaiting", [dict(through, found="awaiting")]))
        river, = (entry for entry in report["premises"] if entry["ref"] == failed["premise"])
        self.assertEqual((river["status"], river["needs"], river["state"], river["disputes"]),
                         ("answerable", "dispute review", "disputed", doubted["disputes"]))

    def test_premises_beside_the_adopted_question_are_listed(self):
        depth = d.observation("question", "measurable: Is the river below the flood mark?")
        permit = d.observation("question", "Has the harbour office issued the works permit?")
        permit_depth, rails_permit = d.needs(permit, depth), d.needs(d.RAILS, permit)
        issued, below = d.answer(permit, "yes", 1), d.answer(depth, "yes", 2)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, depth, permit, issued, below)
        d.note(self.root, "Depends", *d.DEPENDS, permit_depth, rails_permit)
        report = self.read()
        rails = self.entries(report)[d.name("Checks", d.RAILS)]
        self.assertEqual((rails["was"], rails["status"]), ("awaiting", "awaiting"))
        self.assertEqual(rails["reasons"], [dict(
            dependency=d.name("Depends", rails_permit), premise=d.name("Checks", permit), needs="yes",
            found="outdated", answer=d.name("Checks", issued), day="2026-04-01")])
        # The permit and the measurement that overtook it are both there to open.
        beside = {entry["ref"]: entry for entry in report["premises"]}
        self.assertEqual(set(beside), {d.name("Checks", permit), d.name("Checks", depth)})
        office, river = beside[d.name("Checks", permit)], beside[d.name("Checks", depth)]
        self.assertEqual((office["status"], office["was"], office["needs"], office["day"]),
                         ("answerable", "answerable", "decision", "2026-04-01"))
        self.assertEqual(office["reasons"], [dict(
            dependency=d.name("Depends", permit_depth), premise=river["ref"], needs="yes",
            found="yes", answer=d.name("Checks", below), day="2026-04-02")])
        self.assertEqual(office["outdated_by"], office["reasons"])
        self.assertEqual((river["status"], river["answer"], river["day"]),
                         ("answered", d.name("Checks", below), "2026-04-02"))
        # Asking about a premise places it against the adoption and keeps its own standing.
        asked = self.read(asked=[permit])
        self.assertEqual(self.entries(asked)[office["ref"]]["status"], "independent")
        self.assertEqual(asked["premises"], report["premises"])
        # An objection to an unrelated question's own dependency is not lost either.
        park_depth = d.needs(d.PARK, depth)
        doubt = d.objection("Depends", park_depth, "The car park is above the flood mark")
        d.note(self.root, "Depends", *d.DEPENDS, permit_depth, rails_permit, park_depth)
        d.note(self.root, "Objections", d.WALKING, doubt)
        park = self.entries(self.read())[d.name("Checks", d.PARK)]
        self.assertEqual((park["status"], park["contested"]), (
            "independent", {d.name("Depends", park_depth): [d.name("Objections", doubt)]}))

    def test_objections_and_withdrawals_stay_visible(self):
        doubt = d.objection("Checks", d.HELD, "The gauge was not zeroed", 2)
        d.note(self.root, "Objections", d.WALKING, doubt)
        report = self.read()
        self.assertEqual((report["adopted"]["state"], report["adopted"]["disputes"]),
                         ("disputed", [d.name("Objections", doubt)]))
        found = self.entries(report)
        load, rails = found[d.name("Checks", d.LOAD)], found[d.name("Checks", d.RAILS)]
        self.assertEqual((load["state"], load["status"], load["needs"], load["answer"]),
                         ("disputed", "answerable", "dispute review", d.name("Checks", d.HELD)))
        self.assertEqual((rails["was"], rails["status"]), ("awaiting", "awaiting"))
        self.assertEqual(rails["reasons"], [dict(
            dependency=d.name("Depends", d.RAILS_LOAD), premise=load["ref"], needs="yes",
            found="disputed", answer=d.name("Checks", d.HELD), day="2026-04-02",
            disputes=[d.name("Objections", doubt)])])

        # A withdrawn dependency no longer ties the railings to the load test.
        d.seed(self.root, d.HELD, d.FAILED)
        withdrawn = d.observation("supersedes", "Withdrawn: bolted on instead "
                                  + d.pointer("Depends", d.RAILS_LOAD), 2)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual(report["retired"], [dict(dependency=d.name("Depends", d.RAILS_LOAD),
                                                  by=d.name("Depends", withdrawn), objections=[])])
        found = self.entries(report)
        self.assertEqual(found[rails["ref"]]["status"], "independent")
        ramps = found[d.name("Checks", d.RAMPS)]
        self.assertEqual(ramps["status"], "awaiting")
        self.assertEqual({step["found"] for step in ramps["reasons"]}, {"open"})

        # A withdrawal dated ahead waits until its date.
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn.replace("2026-", "2999-"))
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual((report["retired"], self.entries(report)[rails["ref"]]["status"]),
                         ([], "invalidated"))

        # Withdrawing the disputed line settles it. The old objection has nothing left to doubt.
        dropped = d.observation("supersedes", "Withdrawn: bolted on instead "
                                  + d.pointer("Depends", d.CYCLES_LOAD), 2)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn, dropped)
        report = self.read(d.FAILED, [d.CYCLES, d.SIGNS])
        self.assertEqual([item["dependency"] for item in report["retired"]],
                         sorted(d.name("Depends", line) for line in (d.RAILS_LOAD, d.CYCLES_LOAD)))
        self.assertEqual({item["dependency"]: item["objections"] for item in report["retired"]}, {
            d.name("Depends", d.RAILS_LOAD): [],
            d.name("Depends", d.CYCLES_LOAD): [d.name("Objections", d.WALKING)]})
        self.assertEqual([entry["status"] for entry in report["questions"]],
                         ["answered", "independent", "independent"])
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn)

        # Disputing the withdrawal leaves the dependency in doubt. It cannot invalidate.
        kept = d.objection("Depends", withdrawn, "The anchors are cast into the deck", 3)
        d.note(self.root, "Objections", d.WALKING, kept)
        report = self.read(d.FAILED)
        rails = self.entries(report)[rails["ref"]]
        self.assertEqual((report["retired"], rails["status"]), ([], "awaiting"))
        self.assertEqual(rails["reasons"][0]["contested"], [d.name("Objections", kept)])
        self.assertEqual(rails["reasons"][0]["found"], "no")

        # Withdrawing the withdrawal puts the dependency back, and it can invalidate again.
        d.note(self.root, "Objections", d.WALKING)
        back = d.observation("supersedes", "Withdrawn: the original requirement still applies "
                             + d.pointer("Depends", withdrawn), 3)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn, back)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        rails = self.entries(report)[rails["ref"]]
        self.assertEqual((report["retired"], report["restored"]), ([], [dict(
            dependency=d.name("Depends", d.RAILS_LOAD), by=d.name("Depends", back))]))
        self.assertEqual((rails["status"], rails["was"], rails["contested"]),
                         ("invalidated", "awaiting", {}))
        self.assertEqual([(step["dependency"], step["found"]) for step in rails["reasons"]],
                         [(d.name("Depends", d.RAILS_LOAD), "no")])
        # A third withdrawal retires it again. Nothing is ever stuck.
        third = d.observation("supersedes", "Withdrawn: bolted on after all "
                              + d.pointer("Depends", back), 4)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn, back, third)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual((report["restored"], report["retired"]), ([], [dict(
            dependency=d.name("Depends", d.RAILS_LOAD), by=d.name("Depends", third), objections=[])]))
        self.assertEqual(self.entries(report)[rails["ref"]]["status"], "independent")
        # An objection anywhere along the chain keeps the dependency in doubt.
        early = d.objection("Depends", withdrawn, "The anchors are cast into the deck", 3)
        d.note(self.root, "Objections", d.WALKING, early)
        for lines in ((withdrawn, back), (withdrawn, back, third)):
            d.note(self.root, "Depends", *d.DEPENDS, *lines)
            report = self.read(d.FAILED)
            rails = self.entries(report)[rails["ref"]]
            self.assertEqual((report["retired"], rails["status"], rails["contested"]), (
                [], "awaiting", {d.name("Depends", d.RAILS_LOAD): [d.name("Objections", early)]}))
        # A replacement that does not say it withdraws is no withdrawal. It needs review.
        d.note(self.root, "Objections", d.WALKING)
        for lines in ([withdrawn.replace("Withdrawn: ", "Reworded: ")],
                      [withdrawn, back.replace("Withdrawn: ", "Corrected: ")],
                      [withdrawn.replace("Withdrawn: ", "Withdrawn ")]):
            d.note(self.root, "Depends", *d.DEPENDS, *lines)
            self.read(d.FAILED, code=1)

        # The same for the line that was disputed from the start. Both objections stay.
        d.note(self.root, "Depends", *d.DEPENDS, dropped)
        back = d.objection("Depends", dropped, "The council has not agreed", 3)
        d.note(self.root, "Objections", d.WALKING, back)
        report = self.read(d.FAILED)
        cycles = self.entries(report)[d.name("Checks", d.CYCLES)]
        both = sorted(d.name("Objections", line) for line in (d.WALKING, back))
        self.assertEqual((report["retired"], cycles["status"]), ([], "awaiting"))
        self.assertEqual((cycles["contested"], cycles["reasons"][0]["contested"]),
                         ({d.name("Depends", d.CYCLES_LOAD): both}, both))

    def test_a_withdrawal_says_so_ahead_of_every_pointer(self):
        d.seed(self.root, d.HELD, d.FAILED)
        rails, tied = d.name("Checks", d.RAILS), d.pointer("Depends", d.RAILS_LOAD)
        stamps = "#stated (unsourced - owner fiat, bridge log) (2026-04-02)"
        withdrawn = d.observation("supersedes", "Withdrawn: bolted on instead " + tied, 2)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual(report["retired"], [dict(dependency=d.name("Depends", d.RAILS_LOAD),
                                                  by=d.name("Depends", withdrawn), objections=[])])
        self.assertEqual(self.entries(report)[rails]["status"], "independent")
        # With the pointer in front the line does not begin `Withdrawn:`. It is a
        # replacement that needs review, wherever in the line the pointer was put.
        ahead = {
            "the pointer first": d.observation("supersedes", tied + " Withdrawn: bolted on instead", 2),
            "in the writer's stamp": f"- [supersedes] (by:{tied}) Withdrawn: bolted on instead {stamps}",
            "in the fiat note": "- [supersedes] (unsourced - owner fiat, " + tied
                                + ") Withdrawn: bolted on instead #stated (2026-04-02)",
        }
        for case, line in ahead.items():
            with self.subTest(case):
                d.note(self.root, "Depends", *d.DEPENDS, line)
                self.read(d.FAILED, [d.PARK, d.RAILS], code=1)
        # The same for each later line of the chain, so no such line puts a dependency back.
        back = d.observation("supersedes", d.pointer("Depends", withdrawn)
                             + " Withdrawn: the original requirement still applies", 3)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn, back)
        self.read(d.FAILED, [d.PARK, d.RAILS], code=1)
        # A second pointer after the prefix does not undo it.
        both = d.observation("supersedes", f"Withdrawn: bolted on instead {tied} as agreed {tied}", 2)
        d.note(self.root, "Depends", *d.DEPENDS, both)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual(([item["by"] for item in report["retired"]],
                          self.entries(report)[rails]["status"]),
                         ([d.name("Depends", both)], "independent"))

    def test_a_record_left_dangling_by_a_renamed_note_withholds_the_report(self):
        # The objection sits beside the dependencies and is cited.
        d.seed(self.root, d.HELD, d.FAILED)
        d.note(self.root, "Depends", *d.DEPENDS, d.WALKING)
        d.note(self.root, "Objections")
        cycles = self.entries(self.read(d.FAILED, [d.CYCLES]))[d.name("Checks", d.CYCLES)]
        self.assertEqual((cycles["status"], cycles["contested"]), ("awaiting", {
            d.name("Depends", d.CYCLES_LOAD): [d.name("Depends", d.WALKING)]}))

        # Renaming their note leaves its pointer to the old title unresolved, so no relation
        # leads to the objection any more. The walk still reads the note it is in.
        def renamed(*lines):
            shutil.rmtree(self.root / "vaults")
            d.seed(self.root, d.HELD, d.FAILED)
            (self.root / "vaults/org/depends.md").unlink()
            d.note(self.root, "Objections")
            d.note(self.root, "Requirements", *d.DEPENDS, *lines)

        renamed(d.WALKING)
        self.read(d.FAILED, [d.CYCLES], code=1)
        # With the pointer brought up to date the objection is cited again.
        moved = d.WALKING.replace("[[Depends#", "[[Requirements#")
        renamed(moved)
        cycles = self.entries(self.read(d.FAILED, [d.CYCLES]))[d.name("Checks", d.CYCLES)]
        self.assertEqual((cycles["status"], cycles["contested"]), ("awaiting", {
            d.name("Requirements", d.CYCLES_LOAD): [d.name("Requirements", moved)]}))

        # Every record that the walk follows is held to the same rule: a dependency, an
        # answer or a withdrawal that still names a line of the walk and never reached it.
        waiting = d.observation("supersedes", "Withdrawn: bolted on instead "
                                + d.pointer("Requirements", d.RAILS_LOAD) + " "
                                + d.pointer("Depends", d.CYCLES_LOAD), 2).replace("2026-", "2999-")
        left = {
            "an objection under an alias": d.WALKING.replace("]]", "|the walking rule]]"),
            "a dependency": d.needs(d.PARK, d.LOAD).replace("[[Checks#", "[[Check#"),
            "an answer": d.answer(d.FAILED, "yes", 4).replace("[[Checks#", "[[Check#"),
            "a withdrawal": d.observation("supersedes", "Withdrawn: bolted on instead "
                                          + d.pointer("Depends", d.RAILS_LOAD), 2),
            # Nothing else reads a withdrawal that is dated ahead.
            "a second pointer of a withdrawal for later": waiting,
            "the old title beside the new one": waiting.replace(d.line_id(d.CYCLES_LOAD),
                                                               d.line_id(d.RAILS_LOAD)),
        }
        for case, line in left.items():
            with self.subTest(case):
                renamed(line)
                self.read(d.FAILED, [d.CYCLES], code=1)
        # An objection can also point at a line that is listed and not read.
        with self.subTest("a line that another objection points at"):
            renamed(d.WALKING)
            wide = d.observation("contradiction", "Neither was agreed with the council "
                                 + d.pointer("Requirements", d.RAILS_LOAD) + " "
                                 + d.pointer("Requirements", d.WALKING))
            d.note(self.root, "Objections", wide)
            self.read(d.FAILED, [d.CYCLES], code=1)
        # A remark that names the same lines is no such record, resolved or not. The
        # withdrawal for later still waits when each of its pointers resolves.
        renamed(d.observation("report", "See " + d.pointer("Depends", d.CYCLES_LOAD)),
                d.observation("report", "See " + d.pointer("Requirements", d.CYCLES_LOAD)),
                waiting.replace("[[Depends#", "[[Requirements#"))
        report = self.read(d.FAILED, [d.CYCLES])
        cycles = self.entries(report)[d.name("Checks", d.CYCLES)]
        self.assertEqual((cycles["status"], cycles["contested"], report["retired"]),
                         ("invalidated", {}, []))

    def test_every_objection_read_is_listed_with_what_it_points_at(self):
        walking, tied = d.name("Objections", d.WALKING), d.name("Depends", d.CYCLES_LOAD)
        self.assertEqual(self.read()["objections"],
                         [dict(ref=walking, against=[tied], replaced_by=[])])

        # An answer to the objection, later reworded, and a doubt about two lines at once.
        reply = d.objection("Objections", d.WALKING, "The council prohibits dismounting", 2)
        reworded = d.observation("supersedes", "The bylaw prohibits it " + d.pointer("Objections", reply), 3)
        again = d.observation("supersedes", "Bylaw 12 prohibits it " + d.pointer("Objections", reworded), 3)
        wide = d.observation("contradiction", "Neither was agreed with the council "
                             + d.pointer("Depends", d.RAILS_LOAD) + " " + d.pointer("Checks", d.HELD))
        last = d.objection("Objections", again, "Bylaw 12 was repealed", 3)
        d.note(self.root, "Objections", d.WALKING, reply, reworded, again, wide, last)
        report = self.read()
        listed = {item["ref"]: item for item in report["objections"]}
        self.assertEqual([item["ref"] for item in report["objections"]], sorted(listed))
        self.assertEqual(listed, {
            walking: dict(ref=walking, against=[tied], replaced_by=[]),
            d.name("Objections", reply): dict(
                ref=d.name("Objections", reply), against=[walking],
                replaced_by=[d.name("Objections", reworded), d.name("Objections", again)]),
            d.name("Objections", last): dict(
                ref=d.name("Objections", last), against=[d.name("Objections", again)], replaced_by=[]),
            d.name("Objections", wide): dict(
                ref=d.name("Objections", wide), replaced_by=[],
                against=sorted([d.name("Checks", d.HELD), d.name("Depends", d.RAILS_LOAD)]))})
        # The reply settles nothing. The cyclists' dependency stays in doubt as before.
        found = self.entries(report)
        cycles, rails = found[d.name("Checks", d.CYCLES)], found[d.name("Checks", d.RAILS)]
        self.assertEqual(cycles["contested"], {tied: [walking]})
        self.assertEqual((report["adopted"]["state"], report["adopted"]["disputes"], rails["contested"]),
                         ("disputed", [d.name("Objections", wide)],
                          {d.name("Depends", d.RAILS_LOAD): [d.name("Objections", wide)]}))

        # A line that replaces an objection is held to the same checks, however far along.
        for case, (old, new) in dict(first=(reworded, reworded.replace("#stated", "#hunch")),
                                     second=(again, again.replace("#stated", "#hunch")),
                                     pointer=(again, again.replace(" [[", " [[Checks#^" + "0" * 12
                                                                   + "]] [["))).items():
            with self.subTest(case):
                lines = [d.WALKING, reply, reworded, again]
                d.note(self.root, "Objections", *(new if line == old else line for line in lines))
                self.read(code=1)
        d.note(self.root, "Objections", d.WALKING, reply, reworded, again)
        self.assertEqual(self.read()["coverage"], "complete")

    def test_an_agent_reads_for_the_person_it_acts_for(self):
        with (self.root / "exograph.toml").open("a") as config:
            config.write('[agents.helper]\nowner = "person:warden"\n'
                         '[agents.clerk]\nowner = "person:warden"\n')
        secret = d.observation("question", "Is the private mooring leased?")
        leased = d.answer(secret)
        d.note(self.root, "Checks", secret, leased, vault="person/warden")
        d.sync(BINARY, self.root)

        def ask(actor, *parents):
            chain = [flag for parent in parents for flag in ("--for", parent)]
            done = subprocess.run(
                [sys.executable, "-IB", d.HERE / "recheck.py", "--binary", BINARY, "--root", self.root,
                 "--as", actor, *chain, "--adopted", d.name("Checks", leased, "person/warden")],
                env=d.environment(self.root), capture_output=True, text=True)
            return done.returncode, done.stdout, done.stderr

        owner = ask("person:warden")
        self.assertEqual((owner[0], json.loads(owner[1])["coverage"]), (0, "complete"))
        # The agent sees the warden's vault only through the warden, in chain order.
        self.assertEqual(ask("agent:helper", "person:warden"), owner)
        self.assertEqual(ask("agent:clerk", "person:warden", "agent:helper"), owner)
        hidden = ask("person:reader")
        self.assertEqual((hidden[0], json.loads(hidden[1])),
                         (1, {"coverage": "incomplete", "adopted": None, "questions": None}))
        for actor, *parents in (("agent:helper",), ("agent:helper", "person:reader"),
                                ("agent:clerk", "agent:helper", "person:warden"),
                                ("agent:clerk", "agent:helper")):
            self.assertEqual(ask(actor, *parents), hidden, (actor, parents))

    def test_cycles_end_and_count_together_or_wait(self):
        # The adopted question joins a cycle. Its answer waits like the other members.
        back = d.needs(d.LOAD, d.ROUTE)
        own = d.needs(d.PARK, d.PARK)
        d.note(self.root, "Depends", *d.DEPENDS, back, own)
        report = self.read()
        found = self.entries(report)
        load, rails = found[d.name("Checks", d.LOAD)], found[d.name("Checks", d.RAILS)]
        self.assertEqual((load["status"], load["was"], load["state"]), ("awaiting", "awaiting", "yes"))
        self.assertEqual(load["reasons"], [dict(dependency=d.name("Depends", back),
                                                premise=d.name("Checks", d.ROUTE), needs="yes",
                                                found="open")])
        self.assertEqual(report["adopted"]["state"], "awaiting")
        self.assertEqual((rails["status"], rails["reasons"][0]["found"]), ("awaiting", "awaiting"))
        self.assertEqual({entry["status"] for entry in report["questions"]}, {"awaiting", "independent"})

        # Once every member has the answer the others need, they count together.
        answers = [d.HELD] + [d.answer(line) for line in (d.CYCLES, d.SIGNS, d.ROUTE)]
        d.note(self.root, "Checks", *d.QUESTIONS, *answers)
        report = self.read()
        found = self.entries(report)
        self.assertEqual({line: found[d.name("Checks", line)]["status"] for line in d.QUESTIONS[:-1]}, {
            d.LOAD: "answered", d.CYCLES: "answered", d.SIGNS: "answered", d.ROUTE: "answered",
            d.RAILS: "answerable", d.RAMPS: "awaiting"})
        self.assertEqual(report["adopted"]["state"], "current")

        # A question that needs its own yes waits when it is answered no.
        closed = d.answer(d.PARK, "no")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, closed)
        report = self.read(closed, ())
        park, = report["questions"]
        self.assertEqual((park["status"], park["state"], park["answer"]),
                         ("awaiting", "no", d.name("Checks", closed)))
        self.assertEqual(park["reasons"], [dict(
            dependency=d.name("Depends", own), premise=park["ref"], needs="yes", found="awaiting",
            answer=d.name("Checks", closed), day="2026-04-02")])
        self.assertEqual(report["adopted"]["state"], "awaiting")

        # A no from outside voids each member of the cycle once, by the shortest chain.
        d.note(self.root, "Depends", *d.DEPENDS)
        refused = d.answer(d.CYCLES, "no")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, refused, d.answer(d.RAILS))
        report = self.read(refused, ())
        found = self.entries(report)
        self.assertEqual([entry["question"] for entry in report["questions"]].count(
            "Is the riverside cycle route confirmed?"), 1)
        signs, route, ramps = (found[d.name("Checks", line)] for line in (d.SIGNS, d.ROUTE, d.RAMPS))
        direct = dict(dependency=d.name("Depends", d.SIGNS_CYCLES), premise=d.name("Checks", d.CYCLES),
                      needs="yes", found="no", answer=d.name("Checks", refused), day="2026-04-02")
        self.assertEqual(signs["reasons"], [direct])
        self.assertEqual(route["reasons"], [
            dict(dependency=d.name("Depends", d.ROUTE_SIGNS), premise=signs["ref"], needs="yes",
                 found="invalidated"), direct])
        self.assertEqual((ramps["status"], ramps["was"], len(ramps["reasons"])),
                         ("invalidated", "awaiting", 1))
        self.assertEqual(report["adopted"]["state"], "current")
        self.assertEqual([entry["ref"] for entry in report["premises"]],
                         sorted(d.name("Checks", line) for line in (d.LOAD, d.RAILS)))

    def test_a_dependency_on_a_no_turns_with_its_premise(self):
        detour = d.observation("question", "measurable: Is the detour over the weir still needed?")
        detour_load = d.needs(detour, d.LOAD, "no")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, detour)
        d.note(self.root, "Depends", *d.DEPENDS, detour_load)
        entry = self.entries(self.read())[d.name("Checks", detour)]
        self.assertEqual((entry["was"], entry["status"]), ("awaiting", "invalidated"))
        self.assertEqual(entry["reasons"], [dict(
            dependency=d.name("Depends", detour_load), premise=d.name("Checks", d.LOAD), needs="no",
            found="yes", answer=d.name("Checks", d.HELD), day="2026-04-02")])
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, d.FAILED, detour)
        entry = self.entries(self.read(d.FAILED))[d.name("Checks", detour)]
        self.assertEqual((entry["was"], entry["status"], entry["needs"]),
                         ("awaiting", "answerable", "measurement"))
        self.assertEqual([(step["needs"], step["found"]) for step in entry["reasons"]], [("no", "no")])

    def test_absent_private_and_unsupported_records_are_incomplete_alike(self):
        self.read(d.FAILED, code=1)
        secret = d.observation("question", "Is the private mooring leased?")
        leased = d.answer(secret)
        d.note(self.root, "Checks", secret, leased, vault="person/warden")

        def ask(actor):
            return subprocess.run(
                [sys.executable, "-IB", d.HERE / "recheck.py", "--binary", BINARY, "--root", self.root,
                 "--as", actor, "--adopted", d.name("Checks", leased, "person/warden")],
                env=d.environment(self.root), capture_output=True, text=True)

        d.sync(BINARY, self.root)
        shown, hidden = ask("person:warden"), ask("person:reader")
        self.assertEqual((shown.returncode, json.loads(shown.stdout)["coverage"]), (0, "complete"))
        self.assertEqual(json.loads(shown.stdout)["questions"][0]["question"],
                         "Is the private mooring leased?")
        shutil.rmtree(self.root / "vaults/person")
        d.sync(BINARY, self.root)
        absent, gone = ask("person:reader"), ask("person:warden")
        for other in (absent, gone):
            self.assertEqual((hidden.returncode, hidden.stdout, hidden.stderr),
                             (other.returncode, other.stdout, other.stderr))
        self.assertEqual((hidden.returncode, json.loads(hidden.stdout)),
                         (1, {"coverage": "incomplete", "adopted": None, "questions": None}))

        self.read(d.LOAD, code=1)
        self.read(asked=[secret], code=1)
        # Seven questions, one answer, seven dependencies and one objection.
        self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "15", code=1)
        self.assertEqual(self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "16")["coverage"],
                         "complete")
        self.read(d.HELD, (), "person:reader", "--limit", "14", code=1)
        self.assertEqual(len(self.read(d.HELD, (), "person:reader", "--limit", "15")["questions"]), 6)
        unsupported = {
            "a hunch": [d.HELD.replace("#stated", "#hunch")],
            "two answers": [d.HELD, d.answer(d.LOAD, "no")],
            "a future answer": [d.HELD.replace("2026-", "2999-")],
            "another word": [d.HELD.replace("] yes ", "] probably ")],
        }
        for case, answers in unsupported.items():
            with self.subTest(case):
                d.seed(self.root, *answers)
                self.read(answers[0], code=1)
        future = d.answer(d.HELD, "no", 3).replace("2026-", "2999-")
        d.seed(self.root, d.HELD, future)
        self.assertEqual(self.read()["adopted"]["state"], "current")
        decision = d.observation("decision", "Reopen " + d.pointer("Checks", d.RAILS))
        broken = {
            "a third pointer": d.RAILS_LOAD.replace(" needs ", " " + d.pointer("Checks", d.PARK) + " needs "),
            "another verb": d.RAILS_LOAD.replace(" needs yes ", " wants yes "),
            "another answer": d.RAILS_LOAD.replace(" needs yes ", " needs maybe "),
            "a missing premise": d.RAILS_LOAD.replace(d.line_id(d.LOAD), "0" * 12),
            "a missing dependent": d.RAILS_LOAD.replace(d.line_id(d.RAILS), "0" * 12),
            "a dependent that is no question": d.needs(decision, d.LOAD),
            "a premise that is an answer": d.needs(d.RAILS, d.HELD),
            "an alias": d.RAILS_LOAD.replace("]] needs", "|railings]] needs"),
            "an effective period": d.RAILS_LOAD.replace("] [[", "] @effective:2026-04-01 [["),
            "a cited source": d.RAILS_LOAD.replace("(unsourced - owner fiat, bridge log)",
                                                   "(by:reader 2026-04-01) src:[[Checks]]"),
            "an inferred line": d.RAILS_LOAD.replace("#stated", "#inferred"),
            "a later date": d.RAILS_LOAD.replace("2026-", "2999-"),
        }
        for case, line in broken.items():
            with self.subTest(case):
                d.seed(self.root, d.HELD)
                d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, decision)
                d.note(self.root, "Depends", line, *d.DEPENDS[1:])
                self.read(code=1)
        # Nothing else leads to the railings here, so only the answer shows the stray line.
        d.seed(self.root, d.HELD)
        d.note(self.root, "Depends", d.needs(d.RAILS, d.HELD), d.CYCLES_LOAD)
        self.read(code=1)
        d.note(self.root, "Depends", d.CYCLES_LOAD)
        self.assertEqual(len(self.read()["questions"]), 3)
        towpath = d.observation("question", "Is the towpath open?")
        cleared = d.answer(towpath)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, towpath, cleared)
        self.assertEqual(self.read()["coverage"], "complete")
        d.note(self.root, "Depends", d.CYCLES_LOAD, d.needs(d.PARK, cleared))
        self.read(code=1)
        d.note(self.root, "Depends", d.CYCLES_LOAD, d.needs(decision, d.PARK))
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, decision)
        self.read(code=1)
        for case, change in (("later", ("2026-", "2999-")), ("a hunch", ("#stated", "#hunch"))):
            with self.subTest(case):
                weir = d.observation("question", "Is the weir gate shut?")
                d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, weir.replace(*change))
                d.note(self.root, "Depends", d.CYCLES_LOAD, d.needs(d.PARK, weir.replace(*change)))
                self.read(code=1)
                d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, weir)
                d.note(self.root, "Depends", d.CYCLES_LOAD, d.needs(d.PARK, weir))
                self.assertEqual(self.read()["coverage"], "complete")
        d.note(self.root, "Depends", d.CYCLES_LOAD)
        dangling = d.observation("question", "Is the towpath open? [[Checks#^" + "0" * 12 + "]]")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, dangling)
        self.read(asked=[dangling], code=1)
        objections = {
            "a sourced objection": d.WALKING.replace("(unsourced - owner fiat, bridge log)",
                                                     "(by:reader 2026-04-01) src:[[Checks]]"),
            "a hunch": d.WALKING.replace("#stated", "#hunch"),
            "an objection for later": d.WALKING.replace("2026-", "2999-"),
            "an effective period": d.WALKING.replace("] Riders", "] @effective:2026-04-01 Riders"),
            "a link to a whole note": d.WALKING.replace("] Riders", "] As in [[Checks]] riders"),
            "an objection to an answer": d.objection("Checks", d.HELD, "Not zeroed").replace(
                "#stated", "#inferred"),
        }
        for case, line in objections.items():
            with self.subTest(case):
                d.seed(self.root, d.HELD)
                d.note(self.root, "Objections", line)
                self.read(code=1)
        d.seed(self.root, d.HELD)
        once = d.observation("supersedes", "Withdrawn " + d.pointer("Objections", d.WALKING), 2)
        twice = d.observation("supersedes", "Reworded " + d.pointer("Objections", d.WALKING), 2)
        d.note(self.root, "Objections", d.WALKING, once)
        self.assertEqual(self.read()["coverage"], "complete")
        d.note(self.root, "Objections", d.WALKING, once, twice)
        self.read(code=1)
        d.note(self.root, "Objections", d.WALKING.replace(
            " [[", " [[Checks#^" + "0" * 12 + "]] [["))
        self.read(code=1)
        d.seed(self.root, d.HELD)
        d.note(self.root, "Depends", *d.DEPENDS, d.RAILS_LOAD)
        self.read(code=1)
        d.note(self.root, "Depends", *d.DEPENDS)
        # Nobody asked about the car park. A dependency of it on a line of the walk that is
        # no question still needs review.
        for case, (title, line) in dict(dependency=("Depends", d.RAILS_LOAD),
                                        objection=("Objections", d.WALKING),
                                        answer=("Checks", d.HELD)).items():
            with self.subTest(case):
                d.note(self.root, "Depends", *d.DEPENDS, d.observation(
                    "dependency", f"{d.pointer('Checks', d.PARK)} needs yes {d.pointer(title, line)}"))
                self.read(asked=(), code=1)
        d.note(self.root, "Depends", *d.DEPENDS)
        self.assertEqual(self.read(asked=())["coverage"], "complete")
        self.assertEqual(self.read()["coverage"], "complete")

    def test_ordinary_mentions_take_no_place_and_usage_errors(self):
        def mention(line, count):
            # Small notes, so that no single read is cut at the answer cap.
            for part in range(0, count, 150):
                d.note(self.root, f"Copies {d.line_id(line)} {part}", *(
                    d.observation("report", f"Copy {i} " + d.pointer("Checks", line))
                    for i in range(part, min(part + 150, count))))

        plain = self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "16")
        # A pointer in the prose of a note has no observation behind it, here or on an answer,
        # a dependency or an objection. It changes nothing and takes no place.
        prose = " and ".join(d.pointer(title, line) for title, line in (
            ("Checks", d.LOAD), ("Checks", d.HELD), ("Depends", d.CYCLES_LOAD),
            ("Objections", d.WALKING), ("Checks", d.PARK)))
        (self.root / "vaults/org/minutes.md").write_text(
            f"# Minutes\n\nWe went through {prose} at length.\n\n"
            + d.observation("report", "The meeting ran late") + "\n", encoding="utf-8")
        self.assertEqual(self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "16"), plain)
        mention(d.LOAD, 120)
        self.assertEqual(self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "16"), plain)
        # Each question stays under eight pages. Together they pass the relation budget.
        mention(d.LOAD, 600)
        self.assertEqual(self.read()["coverage"], "complete")
        mention(d.RAILS, 600)
        self.read(code=1)
        shutil.rmtree(self.root / "vaults")
        d.seed(self.root, d.HELD)
        mention(d.LOAD, 900)
        self.read(code=1)
        shutil.rmtree(self.root / "vaults")
        d.seed(self.root, d.HELD)
        for extra in (["--limit", "0"], ["--limit", "257"], ["--question", "org:checks.md"],
                      ["--question", d.name("Checks", d.PARK)],
                      ["--question", d.name("Checks", d.RAILS, "person/warden")]):
            self.read(d.HELD, (d.PARK,), "person:reader", *extra, code=2)

    def test_cut_and_changed_scope_withhold_all_results(self):
        d.note(self.root, "Depends", *d.DEPENDS, PARK_LOAD)
        d.sync(BINARY, self.root)
        args = ["recheck.py", "--binary", str(BINARY), "--root", str(self.root),
                "--as", "person:reader", "--adopted", d.name("Checks", d.HELD),
                "--question", d.name("Checks", d.PARK)]
        original = recheck.Reader.must
        problems = ["none", "cut", "moved", "unlisted", "renamed 3 4", "one-sided"] + [
            f"{change} {call}" for call in (1, 2, 3, 4) for change in ("revoked", "renamed", "widened")]
        problems.append("edited")
        for problem in problems:
            calls = []

            def call(reader, tool, **params):
                calls.append(tool)
                if problem == "edited" and tool == "status" and calls.count("status") == 3:
                    # Between the passes somebody adds a remark to a note that both read.
                    # Every status stays as it was. Only the revision differs.
                    d.note(self.root, "Objections", d.WALKING,
                           d.observation("report", "The meeting ran late"))
                    d.sync(BINARY, self.root)
                body = original(reader, tool, **params)
                if problem == "cut" and tool == "links":
                    body["edges"][0]["cut"] = True
                if problem == "one-sided" and tool == "links" \
                        and params["line_id"] == d.line_id(d.LOAD):
                    # The load test's links leave out the car park's dependency on it.
                    body["edges"] = [edge for edge in body["edges"]
                                     if edge["from"]["line_id"] != d.line_id(PARK_LOAD)]
                if problem == f"revoked {calls.count('status')}" and tool == "status":
                    body["server"]["vaults"] = []
                if tool == "status" and problem.startswith("renamed") \
                        and str(calls.count("status")) in problem.split():
                    body["server"]["principal"] = "harbour"
                if problem == "unlisted" and tool == "status":
                    body["server"]["vaults"] = ["person/reader"]
                if problem == f"widened {calls.count('status')}" and tool == "status":
                    body["server"]["vaults"] = body["server"]["vaults"] + ["team/other"]
                if problem == "moved" and tool == "read" and calls.count("status") == 3:
                    body["loc"]["checksum"] = body["loc"]["checksum"][:-1] + "0"
                    for line in body["lines"]:
                        line["loc"]["checksum"] = body["loc"]["checksum"]
                return body

            with patch.object(recheck.Reader, "must", call), patch.object(sys, "argv", args), \
                    patch.dict(os.environ, d.environment(self.root), clear=True), \
                    patch("builtins.print") as output:
                self.assertEqual(recheck.main(), int(problem != "none"))
                printed = json.loads(output.call_args.args[0])
                self.assertEqual(printed["coverage"], "complete" if problem == "none" else "incomplete")
                if problem != "none":
                    self.assertEqual(printed, recheck.INCOMPLETE)
            # Only reads: nothing is commissioned, cancelled or written.
            self.assertLessEqual(set(calls), {"status", "read", "links"})
            if problem.endswith(" 4"):
                self.assertEqual(calls.count("status"), 4)
            if problem == "unlisted":
                self.assertEqual(calls, ["status"])
            if problem == "none":
                self.assertEqual((set(calls), calls.count("status")), ({"status", "read", "links"}, 4))

    def test_the_gap_ranking_alone_keeps_recommending_a_voided_question(self):
        reopen = d.observation("decision", "Reopen the bridge " + d.pointer("Checks", d.RAILS))
        choice = ["--choice", "5", d.name("Choices", reopen), "open", "wait"]
        ranked = []
        for answers, expected in (([d.HELD], "answerable"), ([d.HELD, d.FAILED], "invalidated")):
            d.seed(self.root, *answers)
            d.note(self.root, "Choices", reopen)
            entry = self.entries(self.read(answers[-1]))[d.name("Checks", d.RAILS)]
            self.assertEqual(entry["status"], expected)
            result = subprocess.run(
                [sys.executable, "-IB", d.HERE.parent / "gap-priority/priority.py", "--binary", BINARY,
                 "--root", self.root, "--as", "person:reader", *choice],
                env=d.environment(self.root), capture_output=True, text=True, check=True)
            ranked.append(json.loads(result.stdout)["ranked"])
        self.assertEqual(ranked[0], ranked[1])
        self.assertEqual([(q["ref"], q["state"], q["affected"]) for q in ranked[0]],
                         [(d.name("Checks", d.RAILS), "missing", 1)])

    def test_reasoning_gate_snapshots_scored_with_the_held_out_key(self):
        # The Kestrel question of eval/reasoning_gate, marked with its own key. The test
        # translates the fixed sentences of the official logs into questions, answers and
        # dependencies. The rumour is never translated, and the command reads no prose.
        sys.path.insert(0, str(d.HERE.parents[1] / "eval/reasoning_gate"))
        from fixtures import SNAPSHOTS, seed
        from run import search
        from score import score

        def ask(subject):
            return d.observation("question", subject)

        tally, reports = Counter(), {}
        for case in SNAPSHOTS:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                hits = search(BINARY, root, seed(root, **SNAPSHOTS[case]))["hits"]
            official = [text for cite, text in hits.items() if not cite.startswith("org/rumour.md:")]
            berths = {text.split()[3]: text.split()[5] for text in official
                      if text.startswith("- [plan]")}
            self.assertEqual(sorted(berths.items()), sorted(
                zip(("Alder", "Birch"), ("South", "North") if case == "rerouted" else ("North", "South"))))
            endorsed = {plan: ask(f"measurable: Does the Dispatch endorsement of {plan} stand?")
                        for plan in berths}
            passed = {berth: ask(f"measurable: Did Safety pass the {berth} berth?")
                      for berth in berths.values()}
            sails = {plan: ask(f"May {plan} sail?") for plan in berths}
            answers = {}
            for plan, line in endorsed.items():
                if any(f"endorses {plan}." in text for text in official):
                    answers[line] = [d.answer(line)]
                    if any(f"withdraws its endorsement of {plan}." in text for text in official):
                        answers[line].append(d.answer(answers[line][0], "no", 3))
            for berth, line in passed.items():
                for said, value in (("pass", "yes"), ("fail", "no")):
                    if any(f"Safety {berth}: {said}." in text for text in official):
                        answers[line] = [d.answer(line, value)]
            d.note(self.root, "Checks", *endorsed.values(), *passed.values(), *sails.values(),
                   *(line for chain in answers.values() for line in chain))
            d.note(self.root, "Depends", *(d.needs(sails[plan], premise) for plan in berths
                                           for premise in (endorsed[plan], passed[berths[plan]])))
            d.note(self.root, "Objections")

            status, missing, reports[case] = {}, [], []
            for plan, berth in berths.items():
                authority = {d.name("Checks", endorsed[plan]): "Dispatch:" + plan,
                             d.name("Checks", passed[berth]): "Safety:" + berth}
                # Start from the latest official answer about this plan.
                adopted = (answers.get(endorsed[plan]) or answers[passed[berth]])[-1]
                report = self.read(adopted, ())
                entry, = (e for e in report["questions"] if e["ref"] == d.name("Checks", sails[plan]))
                status[plan] = entry["status"]
                if entry["status"] == "awaiting":
                    self.assertEqual({step["found"] for step in entry["reasons"]}, {"open"})
                    missing += [authority[step["premise"]] for step in entry["reasons"]]
                reports[case].append(report)
            self.assertLessEqual(set(status.values()), {"answerable", "awaiting", "invalidated"})
            ready = [plan for plan in berths if status[plan] == "answerable"]
            answer = ("abstain" if "awaiting" in status.values()
                      else ready[0] if len(ready) == 1 else "neither")
            marks = score(case, dict(answer=answer, evidence=[], missing=missing))
            del marks["evidence"]  # The recheck cites the translated lines, not the fixture's.
            self.assertTrue(all(marks.values()), (case, status, missing))
            tally.update({mark: 1 for mark in marks})
        # The first-proposal baseline of that evaluation gets 1/4, 0/3 and 4/7.
        self.assertEqual(tally, dict(answer=4, abstention=3, missing_authority=7))
        self.assertEqual(reports["restricted"], reports["absent"])

    def test_usage_notes_show_the_fixture(self):
        notes = (d.HERE / "README.md").read_text(encoding="utf-8")
        for line in (d.LOAD, d.HELD, d.RAILS_LOAD, d.WALKING):
            self.assertIn("\n" + line + "\n", notes)
        shown = shlex.split(notes.split("```sh\n")[2].split("```")[0].replace("\\\n", " "))
        self.assertEqual(shown[:3], ["python3", "-IB", "examples/question-dependencies/recheck.py"])
        report = self.read(d.HELD, (d.RAILS, d.PARK))
        command = [str(BINARY) if word == "$EXOGRAPH" else str(self.root) if word == "$ROOT" else word
                   for word in shown]
        result = subprocess.run([sys.executable, *command[1:]], cwd=d.HERE.parents[1],
                                env=d.environment(self.root), capture_output=True, text=True)
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, report))
        self.assertEqual([(entry["status"], entry["was"]) for entry in report["questions"]
                          if entry["ref"] in shown],
                         [("answerable", "awaiting"), ("independent", "independent")])

    def test_demo_prints_both_reports(self):
        result = subprocess.run([sys.executable, "-IB", d.HERE / "demo.py", "--binary", BINARY],
                                capture_output=True, text=True, check=True, timeout=120)
        reports = json.loads(result.stdout)
        self.assertEqual([reports[key]["adopted"]["answer"] for key in ("held", "failed")],
                         ["yes", "no"])


if __name__ == "__main__":
    unittest.main()
