"""Review a proposed retest against the same reader's discovery."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import demo
import discover
from test_discover import CONTROLS, FAILED, HERE, rows, run


def proposal(name):
    return json.loads((HERE / "eval" / name).read_text())


class Retest(unittest.TestCase):
    def setUp(self):
        self.runs = rows("runs.md") + rows("bridge.md")
        self.spec = proposal("swap.json")
        source = (HERE / "eval/runs.md").read_bytes()
        self.runs[0]["loc"].update(vault="org", note="sources/runs.md",
                                   checksum="sha256:" + hashlib.sha256(source).hexdigest())

    def review(self, limit=32, spec=None):
        result = discover.discover(self.runs, [], FAILED, CONTROLS, limit)
        original = deepcopy(result)
        answer = discover.review(result, self.spec if spec is None else spec, self.runs)
        self.assertEqual(result, original)
        return answer

    def test_same_cost_different_information(self):
        worker = self.review(spec=proposal("worker.json"))
        swap = self.review()
        self.assertEqual(worker["cost"], swap["cost"])
        self.assertEqual(worker["unchanged_controls"], CONTROLS)
        self.assertEqual(worker["distinguish_on"], [])
        self.assertIn("unchanged premise", worker["flags"])
        self.assertEqual(swap["distinguish_on"], FAILED)
        self.assertEqual(swap["support"]["run"], "pay-ok")
        self.assertEqual(swap["support"]["path"][-1]["name"], "day-v2")
        self.assertEqual(swap["predictions"]["garden"],
                         {"premise": "pass", "alternative": "fail"})
        self.assertEqual(swap["premise"]["name"], "day-v1")
        self.assertEqual(swap["change"], {"replace": "day-v2"})

    def test_contrast_must_be_on_an_affected_failure_with_a_real_change(self):
        self.spec["predict"]["premise"]["garden"] = "fail"
        self.assertEqual(self.review()["distinguish_on"], ["pay"])
        self.spec["predict"]["premise"]["pay"] = "fail"
        self.runs.append(run("unrelated"))
        self.spec["predict"]["premise"]["unrelated"] = "pass"
        self.spec["predict"]["alternative"]["unrelated"] = "fail"
        result = discover.discover(self.runs, [], FAILED + ["unrelated"], CONTROLS)
        answer = discover.review(result, self.spec, self.runs)
        self.assertEqual(answer["affected"], FAILED)
        self.assertEqual(answer["distinguish_on"], [])

    def test_optimistic_predictions_cannot_rescue_an_unchanged_input(self):
        del self.spec["support"]
        for change in ({"worker": "other"}, {"replace": "day-v1"}):
            self.spec["change"] = change
            self.assertEqual(self.review()["distinguish_on"], [])

    def test_missing_evidence_is_not_a_negative(self):
        for field in ("cost", "premise", "change", "predict", "support"):
            spec = deepcopy(self.spec)
            del spec[field]
            self.assertIsNone(self.review(spec=spec)["distinguish_on"], field)
        for citation in (None, self.runs[1]["loc"], {"note": "hidden"},
                         dict(self.runs[0]["loc"], checksum="old")):
            self.spec["premise"]["citation"] = citation
            answer = self.review()
            self.assertEqual(answer["status"], "incomplete")
            self.assertNotIn("hidden", json.dumps(answer))
        del self.spec["premise"]["citation"]
        self.assertIsNone(self.review()["distinguish_on"])

    def test_unknown_coverage_and_controls(self):
        for limit in (17, 22, 23):
            answer = self.review(limit)
            self.assertIsNone(answer["distinguish_on"])
            self.assertIn("unknown dependency coverage", answer["gaps"])
        self.assertEqual(self.review(26)["support_edges"], 3)
        # Keep support independent so that only the moving control disqualifies the swap.
        self.spec["support"] = "garden-ok"
        self.runs[3]["record"]["fixtures"].append("day-v1")
        answer = self.review()
        self.assertIn("a control uses the premise", answer["flags"])
        self.assertEqual(answer["distinguish_on"], [])
        self.runs[3]["record"]["fixtures"].pop()
        self.spec["predict"]["alternative"]["pay-ok"] = "fail"
        self.assertEqual(self.review()["distinguish_on"], [])
        del self.spec["predict"]["alternative"]["pay-ok"]
        self.assertIsNone(self.review()["distinguish_on"])

    def test_support_must_be_a_separate_passing_use(self):
        self.runs += [run("derived", ["day-v2", "output:calendar"], "pass"),
                      run("cycle", ["day-v2", "output:cycle"], "pass"),
                      run("unknown", ["day-v2", "output:lost"], "pass"),
                      run("failed", ["day-v2"]),
                      run("wrong-kind", [], "pass", ["day-v2"]),
                      run("unrelated", ["unrelated"], "pass")]
        for support in ("pay", "calendar", "derived", "cycle"):
            self.spec["support"] = support
            answer = self.review()
            self.assertIn("circular support", answer["gaps"])
            self.assertIsNone(answer["distinguish_on"])
        for support in ("unknown", "unrelated", "digest", "hidden", "failed", "wrong-kind"):
            self.spec["support"] = support
            answer = self.review()
            self.assertIsNone(answer["distinguish_on"])
            self.assertNotIn("hidden", json.dumps(answer))

    def test_an_output_cannot_supply_its_own_support(self):
        # Both failures consume the stub. The stub itself uses a reference
        # output, so naming it as evidence for the reference is circular.
        self.runs[1]["record"]["fixtures"].append("output:stub")
        self.runs[5]["record"]["fixtures"].append("output:reference")
        self.runs += [run("reference", result="pass"),
                      run("check", ["output:reference"], "pass")]
        self.spec["premise"].update(kind="output", name="stub")
        self.spec["change"] = {"replace": "reference"}
        self.spec["support"] = "stub"
        self.assertIn("circular support", self.review(64)["gaps"])
        self.spec["support"] = "check"
        self.assertEqual(self.review(64)["distinguish_on"], FAILED)

    def test_ambiguous_changes_and_bad_predictions_are_invalid(self):
        for fields in (dict(change={"worker": "new", "replace": "day-v2"}),
                       dict(change={"replace": "output:stub"}), dict(cost=True),
                       dict(predict={"premise": {"pay": "maybe"}}),
                       dict(predict={"alternative": {"unselected": "pass"}})):
            with self.assertRaises(ValueError):
                self.review(spec=dict(self.spec, **fields))


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class PortableRetest(unittest.TestCase):
    def test_demo_reads_proposal_from_stdin(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        cmd = [sys.executable, "-B", HERE / "demo.py", "--binary", binary, "--review-retest"]
        with tempfile.TemporaryDirectory() as directory:
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            for name, expected in (("worker.json", []), ("swap.json", FAILED)):
                data = (HERE / "eval" / name).read_bytes()
                process = subprocess.run(cmd, input=data, capture_output=True, env=env)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(json.loads(process.stdout)["retest"]["distinguish_on"], expected)
            oversized = data.ljust(64 * 1024 + 1)
            process = subprocess.run(cmd, input=oversized, capture_output=True, env=env)
            self.assertEqual(process.returncode, 2)
            self.assertIn(b"64 KiB", process.stderr)
            self.assertNotIn(b"nonnegative budget", process.stderr)

    def test_review_rebuild_and_hidden_bridge(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            demo.seed(binary, root, env)

            def read(spec=None, actor="person:alex", expected=0):
                cmd = demo.command(binary, root, actor)
                if spec is not None:
                    cmd.append("--review-retest")
                process = subprocess.run(cmd, input=json.dumps(spec), env=env,
                                         capture_output=True, text=True)
                self.assertEqual(process.returncode, expected, process.stderr)
                return json.loads(process.stdout)

            original = read()
            swap = proposal("swap.json")
            reviewed = read(swap)
            self.assertEqual(reviewed["retest"]["distinguish_on"], FAILED)
            self.assertEqual(read(proposal("worker.json"))["retest"]["distinguish_on"], [])
            self.assertEqual({k: v for k, v in reviewed.items() if k != "retest"}, original)
            uncited = deepcopy(swap)
            del uncited["premise"]["citation"]
            self.assertIsNone(read(uncited, expected=1)["retest"]["distinguish_on"])
            private = original["candidates"][1]
            swap_clock = dict(swap, premise=dict(kind=private["kind"], name=private["name"],
                                                citation=private["paths"]["pay"][-1]["loc"]))
            hidden = read(swap_clock, "person:bob", 1)
            for secret in ("clocks agree", "person/alex", "bridge.md"):
                self.assertNotIn(secret, json.dumps(hidden))
            for remove in (False, True):
                if remove:
                    (root / "vaults/person/alex/sources/bridge.md").unlink()
                shutil.rmtree(root / "index")
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               check=True, env=env, stdout=subprocess.DEVNULL)
                self.assertEqual(read(swap_clock, "person:bob", 1), hidden)
                if not remove:
                    self.assertEqual(read(swap), reviewed)
