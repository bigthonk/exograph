"""Synthetic scoped reads using the portable binary, with no remote or model."""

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
    def recorded(name):
        return questions[name]["state"] in ("yes", "no")

    def decided(name):
        return recorded(name) and not questions[name]["measurable"]

    def overtaken(route):
        *through, last = route
        return (all(decided(edge["premise"]) for edge in through)
                and recorded(last["premise"])
                and questions[last["premise"]]["day"] > questions[last["dependent"]]["day"])

    outdated = {name for name in questions
                if decided(name) and any(map(overtaken, routes(edges, name)))}

    def base(name):
        return questions[name]["state"] if recorded(name) and name not in outdated else "open"

    def refuted(route):
        return base(route[-1]["premise"]) == recheck.OPPOSITE[route[-1]["needs"]]

    shortest = {}
    for name in questions:
        found = [len(route) for route in routes(edges, name, lambda e: not e["contested"])
                 if refuted(route)]
        if found:
            shortest[name] = min(found)

    def value(name):
        return "void" if name in shortest else base(name)

    result = {}
    for name, question in questions.items():
        above = [edge for edge in edges if edge["dependent"] == name]
        unmet = {edge["ref"] for edge in above if value(edge["premise"]) != edge["needs"]}
        status = ("invalidated" if name in shortest else "answered" if base(name) != "open"
                  else "awaiting" if unmet else "answerable")
        needs = ("dispute review" if question["state"] == "disputed"
                 else "measurement" if question["measurable"] else "decision")
        result[name] = dict(status=status, unmet=unmet, above={edge["ref"] for edge in above},
                            needs=needs if status == "answerable" else None,
                            steps=shortest.get(name), outdated=name in outdated)
    return result, base


class Judgement(unittest.TestCase):
    def test_every_status_and_reason_against_the_written_rules(self):
        seen = set()
        for questions, edges in graphs(6000):
            original = copy.deepcopy((questions, edges))
            judged = recheck.evaluate(questions, edges)
            self.assertEqual((questions, edges), original)
            expected, base = by_definition(questions, edges)
            self.assertEqual(judged.keys(), questions.keys())
            named = {edge["ref"]: edge for edge in edges}
            for name, want in expected.items():
                got = judged[name]
                context = json.dumps([questions, edges, name])
                self.assertEqual(got["status"], want["status"], context)
                self.assertEqual(got.get("needs"), want["needs"], context)
                self.assertEqual("outdated_by" in got, want["outdated"], context)
                cited = [step["dependency"] for step in got["reasons"]]
                seen.add(got["status"])
                for step in got["reasons"] + got.get("unmet", []):
                    edge = named[step["dependency"]]
                    self.assertEqual((step["premise"], step["needs"]),
                                     (edge["premise"], edge["needs"]))
                    self.assertEqual(step.get("contested", []), edge["contested"])
                    premise = questions[edge["premise"]]
                    self.assertEqual(step.get("answer"),
                                     premise["answer"] if step["found"] in ("yes", "no", "outdated")
                                     else None)
                    self.assertEqual(step.get("disputes"),
                                     premise["disputes"] if step["found"] == "disputed" else None)
                if want["status"] == "invalidated":
                    self.assertEqual(len(cited), want["steps"], context)
                    self.assertEqual(named[cited[0]]["dependent"], name)
                    for near, far in zip(cited, cited[1:]):
                        self.assertEqual(named[near]["premise"], named[far]["dependent"])
                    self.assertFalse(any(named[ref]["contested"] for ref in cited))
                    *through, last = got["reasons"]
                    self.assertEqual({step["found"] for step in through} - {"invalidated"}, set())
                    self.assertEqual(last["found"], recheck.OPPOSITE[last["needs"]])
                    self.assertEqual(last["found"], base(last["premise"]))
                elif want["status"] == "awaiting":
                    self.assertEqual(cited, sorted(want["unmet"]), context)
                    self.assertFalse(any(s["found"] == s["needs"] for s in got["reasons"]))
                elif want["status"] == "answerable":
                    self.assertEqual(cited, sorted(want["above"]), context)
                    self.assertTrue(all(s["found"] == s["needs"] for s in got["reasons"]))
                else:
                    self.assertEqual(cited, [])
                    self.assertEqual(sorted(s["dependency"] for s in got.get("unmet", [])),
                                     sorted(want["unmet"]), context)
                if want["outdated"]:
                    self.assertTrue(set(got["outdated_by"]) <= want["above"] and got["outdated_by"])
        self.assertEqual(seen, {"answerable", "answered", "awaiting", "invalidated"})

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
                self.assertEqual(judged["permit"]["outdated_by"], ["e1"])
                # The later sailing decision rests on the permit that is no longer current.
                self.assertEqual(judged["sailing"]["outdated_by"], ["e2"])
                self.assertEqual(judged["sailing"]["reasons"][0]["found"], "outdated")
                # A measurement is no decision, and an earlier one stands.
                questions["permit"]["measurable"] = True
                self.assertEqual(recheck.evaluate(questions, edges)["permit"]["status"], "answered")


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
        first = self.entries(held)
        load, rails, cycles, ramps, signs, route, park = (
            first[d.name("Checks", line)] for line in d.QUESTIONS)
        self.assertEqual((rails["needs"], cycles["needs"]), ("measurement", "decision"))
        met = dict(dependency=d.name("Depends", d.RAILS_LOAD), premise=load["ref"], needs="yes",
                   found="yes", answer=d.name("Checks", d.HELD))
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
        refuted = dict(met, found="no", answer=d.name("Checks", d.FAILED))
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
        self.assertEqual(cycles["outdated_by"], [d.name("Depends", d.CYCLES_LOAD)])
        waiting = {step["premise"]: step for step in signs["reasons"]}[cycles["ref"]]
        self.assertEqual((waiting["found"], waiting["answer"]), ("outdated", cycles["answer"]))

        again = d.answer(allowed, "yes", 2)
        fits = d.answer(d.RAILS, "yes", 1)
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, allowed, again, fits)
        found = self.entries(self.read())
        cycles, rails = found[cycles["ref"]], found[d.name("Checks", d.RAILS)]
        self.assertEqual((cycles["status"], cycles["answer"]), ("answered", d.name("Checks", again)))
        self.assertNotIn("outdated_by", cycles)
        # The earlier railing measurement stands, so the ramps can now be measured.
        self.assertEqual((rails["status"], rails["was"]), ("answered", "answered"))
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
                         ("awaiting", "yes", [d.name("Depends", d.CYCLES_LOAD)]))
        self.assertEqual([(step["found"], step["answer"]) for step in cycles["reasons"]],
                         [("no", d.name("Checks", failed))])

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
            found="disputed", disputes=[d.name("Objections", doubt)])])

        # A withdrawn dependency no longer ties the railings to the load test.
        d.seed(self.root, d.HELD, d.FAILED)
        withdrawn = d.observation("supersedes", "Withdrawn " + d.pointer("Depends", d.RAILS_LOAD), 2)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn)
        report = self.read(d.FAILED, [d.PARK, d.RAILS])
        self.assertEqual(report["retired"], [dict(dependency=d.name("Depends", d.RAILS_LOAD),
                                                  by=d.name("Depends", withdrawn))])
        found = self.entries(report)
        self.assertEqual(found[rails["ref"]]["status"], "independent")
        ramps = found[d.name("Checks", d.RAMPS)]
        self.assertEqual(ramps["status"], "awaiting")
        self.assertEqual({step["found"] for step in ramps["reasons"]}, {"open"})

        # Withdrawing the disputed line settles it. The old objection has nothing left to doubt.
        dropped = d.observation("supersedes", "Withdrawn " + d.pointer("Depends", d.CYCLES_LOAD), 2)
        d.note(self.root, "Depends", *d.DEPENDS, withdrawn, dropped)
        report = self.read(d.FAILED, [d.CYCLES, d.SIGNS])
        self.assertEqual([item["dependency"] for item in report["retired"]],
                         sorted(d.name("Depends", line) for line in (d.RAILS_LOAD, d.CYCLES_LOAD)))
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

    def test_cycles_through_the_adopted_question_end(self):
        back = d.needs(d.LOAD, d.ROUTE)
        own = d.needs(d.PARK, d.PARK)
        d.note(self.root, "Depends", *d.DEPENDS, back, own)
        report = self.read()
        found = self.entries(report)
        load = found[d.name("Checks", d.LOAD)]
        self.assertEqual((load["status"], load["was"]), ("answered", "awaiting"))
        self.assertEqual([step["found"] for step in load["unmet"]], ["open"])
        self.assertEqual(found[d.name("Checks", d.PARK)]["status"], "independent")

        # A question that needs its own yes, then answered no.
        closed = d.answer(d.PARK, "no")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, closed)
        report = self.read(closed, ())
        park, = report["questions"]
        self.assertEqual((park["status"], park["state"], park["answer"]),
                         ("invalidated", "no", d.name("Checks", closed)))
        self.assertEqual(park["reasons"], [dict(
            dependency=d.name("Depends", own), premise=park["ref"], needs="yes", found="no",
            answer=d.name("Checks", closed))])

        # A no inside a cycle voids each member once, the answered ones included.
        refuted = d.answer(d.SIGNS, "no")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, refuted)
        report = self.read(refuted, ())
        found = self.entries(report)
        self.assertEqual({line: found[d.name("Checks", line)]["status"] for line in d.QUESTIONS[:-1]}, {
            d.SIGNS: "invalidated", d.ROUTE: "invalidated", d.LOAD: "invalidated",
            d.RAILS: "invalidated", d.RAMPS: "invalidated", d.CYCLES: "awaiting"})
        signs, route = (found[d.name("Checks", line)] for line in (d.SIGNS, d.ROUTE))
        direct = dict(dependency=d.name("Depends", d.ROUTE_SIGNS), premise=signs["ref"], needs="yes",
                      found="no", answer=d.name("Checks", refuted))
        self.assertEqual(route["reasons"], [direct])
        self.assertEqual(signs["reasons"], [
            dict(dependency=d.name("Depends", d.SIGNS_ROUTE), premise=route["ref"], needs="yes",
                 found="invalidated"), direct])
        self.assertEqual((signs["state"], signs["answer"]), ("no", d.name("Checks", refuted)))
        self.assertEqual(found[d.name("Checks", d.LOAD)]["answer"], d.name("Checks", d.HELD))

    def test_absent_private_and_unsupported_records_are_incomplete_alike(self):
        self.read(d.FAILED, code=1)
        secret = d.observation("question", "Is the private mooring leased?")
        leased = d.answer(secret)
        d.note(self.root, "Checks", secret, leased, vault="person/warden")
        command = ["--adopted", d.name("Checks", leased, "person/warden")]
        hidden = subprocess.run(
            [sys.executable, "-IB", d.HERE / "recheck.py", "--binary", BINARY, "--root", self.root,
             "--as", "person:reader", *command], env=d.environment(self.root), capture_output=True,
            text=True)
        d.sync(BINARY, self.root)
        shown = subprocess.run(
            [sys.executable, "-IB", d.HERE / "recheck.py", "--binary", BINARY, "--root", self.root,
             "--as", "person:warden", *command], env=d.environment(self.root), capture_output=True,
            text=True)
        self.assertEqual((shown.returncode, json.loads(shown.stdout)["coverage"]), (0, "complete"))
        shutil.rmtree(self.root / "vaults/person")
        d.sync(BINARY, self.root)
        absent = subprocess.run(
            [sys.executable, "-IB", d.HERE / "recheck.py", "--binary", BINARY, "--root", self.root,
             "--as", "person:reader", *command], env=d.environment(self.root), capture_output=True,
            text=True)
        self.assertEqual((hidden.returncode, hidden.stdout, hidden.stderr),
                         (absent.returncode, absent.stdout, absent.stderr))
        self.assertEqual(json.loads(absent.stdout),
                         {"coverage": "incomplete", "adopted": None, "questions": None})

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
        dangling = d.observation("question", "Is the towpath open? [[Checks#^" + "0" * 12 + "]]")
        d.note(self.root, "Checks", *d.QUESTIONS, d.HELD, dangling)
        self.read(asked=[dangling], code=1)
        d.seed(self.root, d.HELD)
        d.note(self.root, "Depends", *d.DEPENDS, d.RAILS_LOAD)
        self.read(code=1)
        d.note(self.root, "Depends", *d.DEPENDS)
        self.assertEqual(self.read()["coverage"], "complete")

    def test_ordinary_mentions_take_no_place_and_usage_errors(self):
        def mention(line, count):
            # Small notes, so that no single read is cut at the answer cap.
            for part in range(0, count, 150):
                d.note(self.root, f"Copies {d.line_id(line)} {part}", *(
                    d.observation("report", f"Copy {i} " + d.pointer("Checks", line))
                    for i in range(part, min(part + 150, count))))

        mention(d.LOAD, 120)
        self.assertEqual(self.read(d.HELD, (d.PARK,), "person:reader", "--limit", "16")["coverage"],
                         "complete")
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
        d.sync(BINARY, self.root)
        args = ["recheck.py", "--binary", str(BINARY), "--root", str(self.root),
                "--as", "person:reader", "--adopted", d.name("Checks", d.HELD)]
        original = recheck.Reader.must
        for problem in ("none", "cut", "revoked 1", "revoked 2", "revoked 3", "revoked 4", "moved"):
            calls = []

            def call(reader, tool, **params):
                calls.append(tool)
                body = original(reader, tool, **params)
                if problem == "cut" and tool == "links":
                    body["edges"][0]["cut"] = True
                if problem == f"revoked {calls.count('status')}" and tool == "status":
                    body["server"]["vaults"] = []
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
