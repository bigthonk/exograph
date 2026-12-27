"""Run the command against synthetic local notes with the portable binary."""

import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from walkthrough import BERTH, DEPTH, HERE, demo, run, seed  # noqa: E402

BINARY = Path(os.environ.get("EXOGRAPH", HERE.parents[1] / "rattle/rust/target/debug/exograph")).resolve()
DEPTH_REF = "org:checks.md#^18362fe8219c"


class Disagreement(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.packet = seed(self.root)
        self.case = self.packet["case"]
        self.report = self.packet["reports"][0]

    def read(self, *identity, incomplete=False):
        demo.sync(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = files()
        result = run(BINARY, self.root, self.packet, *identity)
        self.assertEqual(result.returncode, int(incomplete), result.stderr)
        self.assertFalse(result.stderr)
        self.assertEqual(before, files())
        body = json.loads(result.stdout)
        if incomplete:
            self.assertEqual(body, {"coverage": "incomplete", "candidates": None})
        return body

    def test_inspection_dedup_and_rebuild(self):
        result = self.read()
        candidate, = result["candidates"]
        self.assertEqual(result["case"], self.case)
        self.assertEqual(set(result["locations"]), set(self.case["observations"]))
        self.assertEqual(candidate["measurement"], self.report)
        self.assertEqual(candidate["question_ref"], DEPTH_REF)
        self.assertEqual(candidate["question"],
                         "measurable: Is the depth at South berth on 2026-04-03 at least 300 cm?")
        self.assertEqual(candidate["choice"], [10, self.report["decision"], "South", "divert"])
        self.assertEqual(candidate["effect"]["path"], [self.report["decision"], DEPTH_REF])
        self.assertEqual(candidate["effect"]["if_yes"], ["South"])
        self.assertEqual(candidate["effect"]["if_no"], ["divert"])
        self.packet["reports"].append(self.report.copy())
        self.assertEqual(self.read(), result)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.read("--as", "person:pilot"), result)

    def test_draft_before_recording(self):
        demo.note(self.root, "Checks")
        demo.note(self.root, "Choices")
        self.report["decision"] = None
        result = self.read()
        draft, = result["drafts"]
        self.assertEqual(result["candidates"], [])
        self.assertIn(draft["question"], DEPTH)
        self.assertEqual(draft["if_yes"], "South")
        self.assertEqual(draft["if_no"], "divert")

    def test_gap_priority_can_review_the_candidate(self):
        source = self.root / "vaults/org/sources"
        source.mkdir()
        fixtures = demo.HERE / "eval"
        shutil.copyfile(fixtures / "inspection.md", source / "inspection.md")
        candidate, = self.read()["candidates"]
        review = json.loads((fixtures / "review.json").read_text())
        review.update(question_ref=candidate["question_ref"],
                      decision_refs=[candidate["effect"]["decision"]])
        choice = ["--choice", *map(str, candidate["choice"])]
        reply = demo.run(BINARY, self.root, choice, "person:reader", "--budget", "2",
                         review=json.dumps(review))
        reply.check_returncode()
        proposal = json.loads(reply.stdout)["proposal"]["candidate"]
        self.assertEqual(proposal["question_ref"], DEPTH_REF)
        self.assertEqual(proposal["effects"], [candidate["effect"]])
        self.assertEqual(proposal["protocol"]["name"], "independent survey")

    def test_policy_and_approval(self):
        self.case["claims"]["bias"]["text"] = "Avoid delays even at higher risk."
        self.case["claims"]["shallow"]["text"] = "Minimize risk even at higher cost."
        for kind in ("policy", "approval"):
            self.packet["reports"] = [dict(scope=self.case["scope"], kind=kind)]
            result = self.read()
            self.assertEqual(result["candidates"], [])
            self.assertEqual(result["human_review"], [kind])
            self.assertEqual(result["case"], self.case)
        self.packet["reports"] = [self.report]
        self.case["class"] = "publication"
        result = self.read()
        self.assertEqual(result["human_review"], ["human_only"])
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["drafts"], [])

    def test_same_or_uncertain_prediction_and_same_action(self):
        for bounds in ([310, 320], [290, 300]):
            self.report["ranges_cm"]["shallow"] = bounds
            result = self.read()
            self.assertEqual(result["candidates"], [])
            self.assertEqual(result["inconclusive"], [self.report])
        self.report["ranges_cm"]["shallow"] = [280, 299]
        self.report["if_yes"] = "divert"
        self.assertEqual(self.read()["inconclusive"], [self.report])
        self.report["if_yes"] = "South"
        self.case["claims"]["shallow"]["option"] = "South"
        self.read(incomplete=True)

    def test_only_answered_question_leaves(self):
        width = demo.observation("question", "measurable: Is the width at South berth on "
                                 "2026-04-03 at least 900 cm?")
        turn = demo.observation("decision", "Choose approach " + demo.pointer("Checks", width))
        self.packet["reports"].append(dict(self.report, kind="width", minimum_cm=900, priority=5,
            ranges_cm={"bias": [900, 920], "shallow": [840, 860]},
            decision=demo.choice(5, turn, "South", "divert")[2]))
        demo.note(self.root, "Choices", BERTH, turn)
        demo.note(self.root, "Checks", DEPTH, width)
        depth, other = self.read()["candidates"]
        self.assertEqual(depth["question_ref"], DEPTH_REF)
        for answer in ("yes", "no"):
            demo.note(self.root, "Checks", DEPTH, width, demo.answer(DEPTH, answer, day=3))
            result = self.read()
            self.assertEqual(result["candidates"], [other])
            self.assertEqual(result["resolved"][DEPTH_REF]["state"], answer)
            self.assertEqual(len(result["resolved"][DEPTH_REF]["history"]), 1)

    def test_bad_or_incomplete_mapping_and_free_text(self):
        for change in (dict(scope="North"), dict(kind="guess"), dict(minimum_cm=True),
                       dict(if_yes="divert", if_no="South"),
                       dict(ranges_cm="the old gauge is wrong"), dict(ranges_cm={"bias": [1, 2]}),
                       dict(minimum_cm=299), dict(decision="person/pilot:choices.md#^8b6d1f574f5a")):
            self.packet["reports"] = [dict(self.report, **change)]
            self.read(incomplete=True)
        self.packet["reports"] = [self.report, dict(self.report, decision=None)]
        self.read(incomplete=True)
        self.packet["reports"] = [self.report]
        self.packet["reviewed"] = False
        self.read(incomplete=True)

    def test_dispute_or_another_failed_check_blocks_a_candidate(self):
        doubt = demo.observation("contradiction", "Recheck " + demo.pointer("Checks", DEPTH))
        demo.note(self.root, "Challenge", doubt)
        result = self.read()
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["blocked"][0]["state"], "disputed")
        demo.note(self.root, "Challenge")
        decision = demo.observation("decision", "Choose berth " + demo.pointer("Checks", DEPTH)
                                    + " " + demo.pointer("Checks", demo.SOUTH))
        self.report["decision"] = demo.choice(10, decision, "South", "divert")[2]
        demo.note(self.root, "Choices", decision)
        demo.note(self.root, "Checks", DEPTH, demo.SOUTH, demo.answer(demo.SOUTH, "no"))
        result = self.read()
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["blocked"][0]["effect"]["if_yes"], ["divert"])

    def test_delegation_and_cut_on_second_read(self):
        import derive

        with (self.root / "exograph.toml").open("a") as config:
            config.write('\n[agents.scout]\nowner = "person:reader"\n')
        chain = ["--as", "agent:scout", "--for", "person:reader"]
        self.assertEqual(len(self.read(*chain)["candidates"]), 1)
        original = derive.priority.Reader.must
        reads = []

        def call(reader, tool, **args):
            self.assertEqual(reader.chain, ["person:reader", "agent:scout"])
            body = original(reader, tool, **args)
            if tool == "read" and args["note"] == "logs.md":
                reads.append(tool)
                if len(reads) == 2:
                    body["loc"]["cut"] = True
            return body

        args = ["derive.py", "--root", str(self.root), "--binary", str(BINARY),
                "--policy", str(HERE.parent / "decision-policy/policy.json"), *chain]
        data = io.BytesIO(json.dumps(self.packet).encode())
        with patch.object(derive.priority.Reader, "must", call), patch.object(sys, "argv", args), \
                patch.dict(os.environ, demo.environment(self.root), clear=True), \
                patch.object(sys, "stdin", buffer=data), patch("builtins.print") as output:
            self.assertEqual(derive.main(), 1)
            self.assertEqual(json.loads(output.call_args.args[0]),
                             {"coverage": "incomplete", "candidates": None})
        self.assertEqual(len(reads), 2)

    def test_hidden_absent_and_changed_sources(self):
        logs = self.root / "vaults/org/logs.md"
        private = self.root / "vaults/person/pilot/logs.md"
        private.parent.mkdir(parents=True)
        logs.rename(private)
        self.read(incomplete=True)
        key, = self.case["claims"]["shallow"]["sources"]
        quote = self.case["observations"][key]
        private_key = key.replace("org:", "person/pilot:")
        self.case["observations"][private_key] = self.case["observations"].pop(key)
        self.case["claims"]["shallow"]["sources"] = [private_key]
        self.read(incomplete=True)
        self.case["observations"][key] = self.case["observations"].pop(private_key)
        self.case["claims"]["shallow"]["sources"] = [key]
        private.unlink()
        self.read(incomplete=True)
        demo.note(self.root, "Logs", *self.case["observations"].values())
        self.case["observations"][key] = "not a quotation"
        self.read(incomplete=True)
        self.case["observations"][key] = quote
        self.case["corrections"] = {"new": {"corrects": key, "text": "Misread."}}
        self.read(incomplete=True)
        self.case["corrections"] = {}
        demo.note(self.root, "Logs", *self.case["observations"].values(), quote)
        self.read(incomplete=True)

    def test_kestrel_south(self):
        # Fix the berth and Dispatch history. Map the reviewed scope to the
        # official inspection and translate only that reply for this example.
        sys.path.insert(0, str(HERE.parents[1] / "eval/reasoning_gate"))
        from control import decide
        from followup import Case
        from run import retrieve

        question, = self.read()["candidates"]
        authorities = {"South berth on 2026-04-03": "Safety:South"}
        request = authorities[question["measurement"]["scope"]]
        for name, expected in (("absent", None), ("restricted", None),
                               ("first", "yes"), ("failed", "no")):
            trial = Case("inspection", name, retrieve(BINARY, name)["hits"])
            final = trial.respond({"request": request})
            hits = final["response"]["hits"]
            grades = trial.grade(final, decide(final["hits"] | hits))
            self.assertTrue(all(grades.values()), grades)
            values = {"pass": "yes", "fail": "no"}
            answers = [demo.answer(DEPTH, values[line.split("South: ")[1].split(".")[0]], day=3)
                       for line in hits.values()]
            demo.note(self.root, "Checks", DEPTH, *answers)
            result = self.read()
            if expected is None:
                self.assertEqual(result["candidates"][0]["question_ref"], DEPTH_REF)
                if name == "absent":
                    absent = result
                else:
                    self.assertEqual(result, absent)
            else:
                self.assertEqual(result["candidates"], [])
                self.assertEqual(result["resolved"][DEPTH_REF]["state"], expected)


if __name__ == "__main__":
    unittest.main()
