"""A local inspection can distinguish depth readings, never grant clearance."""

import io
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


class Proposal(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        d.inspection(self.root)
        self.review = json.loads((d.HERE / "eval/review.json").read_text())
        self.source = self.root / "vaults/org/sources/inspection.md"

    def read(self, budget=2, choices=d.INSPECTION, data=None, code=0):
        d.sync(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = files()
        result = d.run(BINARY, self.root, choices, "person:reader", "--budget", str(budget),
                       review=json.dumps(self.review) if data is None else data)
        self.assertEqual(files(), before)
        self.assertEqual(result.returncode, code, result.stderr)
        if code == 2:
            self.assertFalse(result.stdout)
            return
        self.assertFalse(result.stderr)
        report = json.loads(result.stdout)
        if report["proposal"]["status"] != "proposed":
            self.assertIsNone(report["proposal"]["candidate"])
        return report

    def test_blocking_inspection_and_exact_actions(self):
        report = self.read()
        depth, safety, ink = report["ranked"]
        self.assertEqual([q["priority"] for q in (depth, safety, ink)], [10, 9, 0])
        design = report["proposal"]
        self.assertEqual(design["status"], "proposed")
        self.assertEqual(design["excluded"], {"swap for same model": "identical predictions"})
        candidate = design["candidate"]
        self.assertEqual(candidate["question_ref"], depth["ref"])
        self.assertEqual(candidate["decision_refs"], [d.INSPECTION[2]])
        self.assertEqual(candidate["effects"], [dict(decision=d.INSPECTION[2], priority=10,
                         path=[d.INSPECTION[2], depth["ref"]], if_yes=["South"], if_no=["divert"])])
        protocol = candidate["protocol"]
        self.assertEqual((protocol["name"], protocol["cost"]), ("independent survey", 2))
        self.assertEqual(protocol["distinguish_on"], ["east", "west"])
        self.assertEqual(protocol["predict"], {
            "yes": {"east": "pass", "west": "pass", "tank": "pass"},
            "no": {"east": "fail", "west": "fail", "tank": "pass"}})
        self.assertEqual(protocol["controls"]["tank"]["lines"], [5, 5])
        for cause in ("yes", "no"):
            paths = candidate["causes"][cause]["paths"]
            self.assertEqual(paths["east"][0]["loc"]["checksum"], self.review["checksum"])
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.read(), report)

    def test_shared_decisions_and_remaining_unknown(self):
        shared = d.observation("decision", "Schedule " + d.pointer("Choices", d.BERTH)
                               + " " + d.pointer("Checks", d.SOUTH))
        d.note(self.root, "Choices", d.BERTH, shared)
        schedule = d.choice(8, shared, "book", "hold")
        choices = schedule + d.INSPECTION[:5]
        self.assertEqual(self.read(choices=choices, code=1)["proposal"]["status"], "incomplete")
        self.review["decision_refs"].append(schedule[2])
        report = self.read(choices=choices)
        top = report["ranked"][0]
        self.assertEqual(top["affected"], 2)
        candidate = report["proposal"]["candidate"]
        self.assertEqual(candidate["decision_refs"], sorted([schedule[2], d.INSPECTION[2]]))
        self.assertEqual(candidate["effects"], top["effects"])
        booking, = [e for e in candidate["effects"] if e["decision"] == schedule[2]]
        self.assertEqual(booking["path"], [schedule[2], d.INSPECTION[2], top["ref"]])
        self.assertEqual((booking["if_yes"], booking["if_no"]), (["book", "hold"], ["hold"]))

    def test_clearance_and_values_never_fall_through_to_a_lower_question(self):
        for words in ("Did Safety clear South berth?", "Is the view worth the delay?"):
            question = d.observation("question", words)
            decision = d.observation("decision", "Sail Birch " + d.pointer("Checks", question))
            d.note(self.root, "Checks", question, d.DEPTH)
            d.note(self.root, "Choices", decision, d.BERTH)
            choices = d.choice(11, decision, "Birch", "neither") + d.INSPECTION[:5]
            # Even a matching review cannot promote an unmarked question.
            self.review.update(question_ref="org:checks.md#^" + d.line_id(question),
                               decision_refs=[choices[2]])
            result = self.read(choices=choices)
            self.assertEqual(result["ranked"][0]["state"], "missing")
            self.assertEqual(result["proposal"]["status"], "human review")

    def test_new_answer_and_stale_mapping(self):
        for value, action in (("yes", "South"), ("no", "divert")):
            d.note(self.root, "Checks", d.SOUTH, d.INK, d.DEPTH, d.answer(d.DEPTH, value))
            report = self.read()
            self.assertEqual(report["choices"][d.INSPECTION[2]]["possible"], [action])
            self.assertEqual(report["ranked"][0]["priority"], 9)
            self.assertEqual(report["proposal"]["status"], "human review")
            only = self.read(choices=d.INSPECTION[:5])
            self.assertEqual(only["ranked"], [])
            self.assertEqual(only["proposal"]["status"], "no impact")

    def test_policy_and_two_indistinguishable_tests(self):
        self.assertEqual(self.read(budget=1)["proposal"]["status"], "unresolved")
        second = self.review["allowed"]["independent survey"]
        second["predict"]["yes"] = second["predict"]["no"]
        design = self.read()["proposal"]
        self.assertEqual(design["status"], "unresolved")
        self.assertEqual(list(design["excluded"].values()), ["identical predictions"] * 2)
        del second["predict"]["yes"]["east"]
        self.assertEqual(self.read(code=1)["proposal"]["status"], "incomplete")

    def test_review_and_evidence_must_match(self):
        for change in (dict(reviewed=False), dict(question_ref="org:other.md#^684169b59f91"),
                       dict(decision_refs=[]), dict(checksum="stale")):
            result = self.read(data=json.dumps(dict(self.review, **change)), code=1)
            self.assertEqual(result["proposal"]["status"], "incomplete")
        self.source.unlink()
        absent = self.read(code=1)
        private = self.root / "vaults/person/pilot/sources"
        private.mkdir(parents=True)
        shutil.copyfile(d.HERE / "eval/inspection.md", private / "inspection.md")
        self.assertEqual(self.read(code=1), absent)
        self.assertNotIn("shallow channel", json.dumps(absent))

    def test_missing_control_and_failed_control_prediction(self):
        option = self.review["allowed"]["independent survey"]
        option["predict"]["yes"]["tank"] = "fail"
        design = self.read()["proposal"]
        self.assertEqual(design["status"], "unresolved")
        self.assertEqual(design["excluded"]["independent survey"], "a control could fail")
        self.review["controls"] = []
        for option in self.review["allowed"].values():
            for prediction in option["predict"].values():
                del prediction["tank"]
        self.assertEqual(self.read(code=1)["proposal"]["gaps"], ["no controls"])

    def test_receipt_cut_between_passes_withholds_the_whole_answer(self):
        d.sync(BINARY, self.root)
        args = ["priority.py", "--binary", str(BINARY), "--root", str(self.root),
                "--as", "person:reader", *d.INSPECTION, "--budget", "2"]
        original = priority.Reader.must
        reads = []

        def call(reader, tool, **params):
            self.assertIn(tool, ("status", "read", "links"))
            body = original(reader, tool, **params)
            if params.get("note") == self.review["source"]:
                reads.append(reader.chain)
                if len(reads) == 2:
                    body["loc"]["cut"] = True
            return body

        data = io.BytesIO(json.dumps(self.review).encode())
        with patch.object(priority.Reader, "must", call), patch.object(sys, "argv", args), \
                patch.dict(os.environ, d.environment(self.root), clear=True), \
                patch.object(sys, "stdin", buffer=data), patch("builtins.print") as output:
            self.assertEqual(priority.main(), 1)
            self.assertEqual(json.loads(output.call_args.args[0]),
                             {"coverage": "incomplete", "ranked": None})
        self.assertEqual(reads, [["person:reader"]] * 2)

    def test_malformed_policy(self):
        self.read(budget=-1, code=2)
        self.read(data='{"reviewed":false,"reviewed":true}', code=2)
        self.read(data=json.dumps(self.review) + " " * 65536, code=2)
        self.review["allowed"]["independent survey"]["cost"] = True
        self.read(code=2)
