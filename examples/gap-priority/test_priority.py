"""Synthetic scoped reads using the portable binary, with no remote or model."""

from itertools import product
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo as d
import priority

BINARY = Path(os.environ.get("EXOGRAPH", d.HERE.parents[1] / "rattle/rust/target/debug/exograph")).resolve()


class Alternatives(unittest.TestCase):
    def test_against_all_completions_of_three_checks(self):
        keys = ("a", "b", "c")
        paths = {key: ["d", key] for key in keys}
        for states in product(("yes", "no", "missing", "disputed"), repeat=3):
            checks = {key: dict(state=state) for key, state in zip(keys, states)}
            report = priority.rank(checks, {"d": (7, "go", "wait", paths)})
            open_keys = {k for k, state in zip(keys, states) if state in ("missing", "disputed")}
            self.assertEqual({q["ref"] for q in report["ranked"]}, open_keys)
            outcomes = [(dict(zip(keys, answers)), "go" if all(answers) else "wait")
                        for answers in product((True, False), repeat=3)
                        if all(k in open_keys or answer == (checks[k]["state"] == "yes")
                               for k, answer in zip(keys, answers))]
            self.assertEqual(set(report["choices"]["d"]["possible"]), {a for _, a in outcomes})
            for item in report["ranked"]:
                effect, = item["effects"]
                yes = {a for answer, a in outcomes if answer[item["ref"]]}
                no = {a for answer, a in outcomes if not answer[item["ref"]]}
                self.assertEqual((set(effect["if_yes"]), set(effect["if_no"])), (yes, no))
                self.assertEqual(item["affected"], int(yes != no))


class Ranking(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        d.seed(self.root)

    def read(self, choices=d.CHOICES, actor="person:reader", *extra, incomplete=False, review=None):
        d.sync(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        original = files()
        result = d.run(BINARY, self.root, choices, actor, *extra, review=review)
        self.assertEqual(files(), original)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, int(incomplete), result.stdout)
        report = json.loads(result.stdout)
        if incomplete:
            self.assertEqual(report, {"coverage": "incomplete", "ranked": None})
        return report

    def test_clearance_then_new_reader_and_rebuild(self):
        before = self.read()
        south, ink = before["ranked"]
        self.assertEqual((south["question"], south["state"]), ("Did Safety clear South berth?", "missing"))
        self.assertEqual((south["priority"], south["affected"]), (9, 1))
        effect, = south["effects"]
        self.assertEqual((effect["if_yes"], effect["if_no"]), (["Birch"], ["neither"]))
        self.assertEqual(effect["path"], [d.CHOICES[2], south["ref"]])
        self.assertEqual(ink["affected"], 0)
        copy, = ink["effects"]
        self.assertEqual(copy["if_yes"], copy["if_no"])
        self.assertEqual(len(copy["path"]), 3)
        d.note(self.root, "Checks", d.SOUTH, d.INK, d.answer(d.SOUTH))
        after = self.read(actor="person:pilot")
        self.assertEqual(after["ranked"], [ink])
        self.assertEqual(after["choices"][d.CHOICES[2]]["possible"], ["Birch"])
        self.assertEqual(after["resolved"][south["ref"]]["state"], "yes")
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.read(actor="person:pilot"), after)

    def test_priority_and_distinct_choices_not_paths(self):
        shared = d.observation("decision", "Book crew " + d.pointer("Choices", d.SAIL)
                               + " " + d.pointer("Checks", d.SOUTH))
        d.note(self.root, "Choices", shared, d.SAIL, d.PRINT)
        roster = d.choice(5, shared, "book", "wait")
        print_it = d.choice(9, d.PRINT, "print", "correct")
        south, ink = self.read(roster + print_it + d.CHOICES[:5])["ranked"]
        self.assertEqual([q["affected"] for q in (south, ink)], [2, 1])
        self.assertEqual({e["decision"] for e in south["effects"]}, {roster[2], d.CHOICES[2]})
        self.assertEqual(self.read(d.CHOICES[:5] + roster + print_it)["ranked"], [south, ink])
        print_it[1] = "10"
        self.assertEqual(self.read(roster + print_it + d.CHOICES[:5])["ranked"][0]["ref"], ink["ref"])

    def test_other_unknown_and_negative_and_disputed_answer(self):
        both = d.observation("decision", "Special sailing " + d.pointer("Checks", d.SOUTH)
                             + " " + d.pointer("Checks", d.INK))
        d.note(self.root, "Choices", both)
        choice = d.choice(7, both, "sail", "wait")
        for item in self.read(choice)["ranked"]:
            self.assertEqual(item["affected"], 1)
            self.assertEqual(item["effects"][0]["if_yes"], ["sail", "wait"])
        no = d.answer(d.SOUTH, "no")
        d.note(self.root, "Checks", d.SOUTH, d.INK, no)
        report = self.read(choice)
        self.assertEqual(report["choices"][choice[2]]["possible"], ["wait"])
        self.assertEqual(report["ranked"][0]["affected"], 0)
        dispute = d.observation("contradiction", "Doubt " + d.pointer("Checks", no), 3)
        d.note(self.root, "Objections", dispute)
        report = self.read(choice)
        disputed, = [q for q in report["ranked"] if q["state"] == "disputed"]
        self.assertIn("objections.md", disputed["disputes"][0])
        self.assertEqual(report["choices"][choice[2]]["possible"], ["sail", "wait"])

    def test_corrected_answer_and_stale_choice(self):
        no = d.answer(d.SOUTH, "no")
        d.note(self.root, "Checks", d.SOUTH, d.INK, no, d.answer(no, "yes", 3))
        report = self.read()
        self.assertEqual(report["choices"][d.CHOICES[2]]["possible"], ["Birch"])
        d.note(self.root, "Revised", d.observation("supersedes", "Wait " + d.pointer("Choices", d.SAIL), 3))
        self.read(incomplete=True)

    def test_hidden_and_missing_and_out_of_budget_are_incomplete(self):
        private = d.observation("question", "Confidential pier?")
        gate = d.observation("decision", "Route " + d.pointer("Secret", private))
        d.note(self.root, "Choices", gate)
        choices = d.choice(7, gate, "go", "wait")
        absent = self.read(choices, incomplete=True)
        d.note(self.root, "Secret", private, vault="person/pilot")
        self.assertEqual(self.read(choices, incomplete=True), absent)
        choices[2] = choices[2].replace("org:", "person/pilot:")
        d.note(self.root, "Choices", gate, vault="person/pilot")
        self.assertEqual(self.read(choices, incomplete=True), absent)
        self.assertEqual(len(self.read(choices, "person:pilot")["ranked"]), 1)
        self.read(choices, "person:pilot", "--limit", "1", incomplete=True)

    def test_future_answer_and_competing_replacements(self):
        future = d.answer(d.SOUTH).replace("2026-", "2999-")
        d.note(self.root, "Checks", d.SOUTH, d.INK, future)
        self.assertEqual(self.read()["ranked"][0]["state"], "missing")
        d.note(self.root, "Checks", d.SOUTH, d.INK, d.answer(d.SOUTH), d.answer(d.SOUTH, "no"))
        self.read(incomplete=True)

    def test_duplicate_roots_and_ambiguous_or_untrusted_lines(self):
        self.read(d.CHOICES + d.CHOICES[:5], incomplete=True)
        d.note(self.root, "Checks", d.SOUTH, d.INK, d.SOUTH)
        self.read(incomplete=True)
        d.note(self.root, "Checks", d.SOUTH, d.INK, d.answer(d.SOUTH).replace("#stated", "#hunch"))
        self.read(incomplete=True)

    def test_many_incoming_mentions_and_edge_budget(self):
        mentions = [d.observation("report", f"More {i} " + d.pointer("Checks", d.SOUTH))
                    for i in range(260)]
        d.note(self.root, "Copies", *mentions[:103])
        self.assertEqual(self.read()["ranked"][0]["affected"], 1)
        d.note(self.root, "Copies", *mentions)
        self.read(incomplete=True)

    def test_cut_and_changed_scope_withhold_all_results(self):
        d.sync(BINARY, self.root)
        args = ["priority.py", "--binary", str(BINARY), "--root", str(self.root),
                "--as", "person:reader", *d.CHOICES]
        original = priority.Reader.must
        for problem in ("cut", "revoked"):
            calls = []

            def call(reader, tool, **params):
                calls.append(tool)
                body = original(reader, tool, **params)
                if problem == "cut" and tool == "links":
                    body["edges"][0]["cut"] = True
                if problem == "revoked" and calls.count("status") == 3:
                    body["server"]["vaults"] = []
                return body

            with patch.object(priority.Reader, "must", call), patch.object(sys, "argv", args), \
                    patch.dict(os.environ, d.environment(self.root), clear=True), \
                    patch("builtins.print") as output:
                self.assertEqual(priority.main(), 1)
                self.assertEqual(json.loads(output.call_args.args[0]),
                                 {"coverage": "incomplete", "ranked": None})
            self.assertEqual(set(calls), {"status", "read", "links"})

    def test_reasoning_gate_south_inspection(self):
        # Reuse the released evaluation's visible official log, never the rumour.
        sys.path.insert(0, str(d.HERE.parents[1] / "eval/reasoning_gate"))
        from fixtures import SNAPSHOTS, seed
        from run import search

        previous = None
        for case, expected in [("absent", ["Birch", "neither"]), ("restricted", ["Birch", "neither"]),
                               ("failed", ["neither"]), ("first", ["Birch"])]:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                public = seed(root, **SNAPSHOTS[case])
                hits = search(BINARY, root, public)["hits"]
            values = {"pass": "yes", "fail": "no"}
            answers = [d.answer(d.SOUTH, values[text.split("South: ")[1].split(".")[0]])
                       for key, text in hits.items()
                       if key.startswith("org/safety.md:") and "South:" in text]
            d.note(self.root, "Checks", d.SOUTH, d.INK, *answers)
            report = self.read()
            self.assertEqual(report["choices"][d.CHOICES[2]]["possible"], expected)
            review = (d.HERE / "eval/review.json").read_text()
            checked = self.read(d.CHOICES, "person:reader", "--budget", "2", review=review)
            proposal = checked.pop("proposal")
            self.assertEqual(checked, report)
            self.assertIsNone(proposal["candidate"])
            self.assertEqual(proposal["status"], "human review" if len(expected) == 2 else "no impact")
            exported = d.run(BINARY, self.root, d.CHOICES, "person:reader", "--budget", "2",
                             "--export-request", review=review)
            self.assertEqual((exported.returncode, exported.stdout), (1, ""))
            self.assertIn(proposal["status"], exported.stderr)
            if case == "restricted":
                self.assertEqual(report, previous)
            previous = report


if __name__ == "__main__":
    unittest.main()
