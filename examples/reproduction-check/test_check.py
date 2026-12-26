"""The lift evaluation and a synthetic routing benchmark."""

import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

import check
import routes

HERE = Path(__file__).resolve().parent
CLAIM = "No steps on accessible routes"


def fixture(name):
    return [{"record": json.loads(line), "loc": {"note": name, "lines": [i, i]}}
            for i, line in enumerate((HERE / name).read_text().splitlines(), 1) if i > 2]


class Reproduction(unittest.TestCase):
    def test_lift(self):
        # Adapt the evaluation's explicit repeats into copy links. Neither
        # the "origin" labels nor the expected answers go into the grouping.
        path = HERE.parents[1] / "eval/continuity/timeline-v1.json"
        timeline = json.loads(path.read_text())
        runs, reports = [], []
        for window in timeline["windows"]:
            for source in window["sources"]:
                if "Quay Street" not in source["messages"][0]:
                    continue
                title = source["title"]
                loc = {"note": source["path"]}
                record = dict(claim="lift", report=title, result="closed")
                if "repeats" in source:
                    record["copy_of"] = source["repeats"]
                else:
                    record["run"] = title
                    runs.append(dict(loc=loc, record=dict(
                        claim="lift", run=title, test=title, fixtures=[], assumptions=[],
                        result="closed")))
                reports.append(dict(record=record, loc=loc))
            if reports:
                expected = timeline["expected"][window["cutoff"]]["lift"]
                self.assertEqual(len(reports), expected["reports"])
                self.assertNotEqual(len(reports), len(expected["origins"]))
                group = check.group(runs, reports)["lift"]
                self.assertEqual({r["execution"] + " m1" for r in group["reports"]},
                                 set(expected["origins"]))

    def test_distinct_runs_and_shared_evidence(self):
        runs, reports = fixture("runs.md"), fixture("reports.md")
        result = check.group(runs, reports)
        group = result[CLAIM]
        self.assertEqual(group["executions"], ["job-17", "job-18", "job-19"])
        self.assertEqual(group["by_test"], {"routes-v1": {"pass": ["job-17", "job-18"]},
                                            "routes-v2": {"fail": ["job-19"]}})
        self.assertEqual(group["shared_fixtures"],
                         {"map-v4": group["executions"], "ramps-v2": group["executions"]})
        self.assertEqual(group["shared_assumptions"],
                         {"kerb survey current": group["executions"],
                          "daylight": ["job-17", "job-18"]})
        self.assertEqual(group["repeated_reports"], {"job-17": ["bench", "digest"]})
        rows = {r["record"]["report"]: r for r in group["reports"]}
        self.assertEqual(rows["digest"]["execution"], "job-17")
        self.assertEqual(rows["digest"]["kind"], "copy")
        self.assertIsNone(rows["rumour"]["execution"])
        self.assertEqual(rows["rumour"]["reason"], "unknown execution")
        self.assertEqual(rows["dissent"]["record"], reports[3]["record"])
        self.assertEqual(rows["dissent"]["loc"], reports[3]["loc"])
        self.assertEqual(group["receipts"]["job-19"], [runs[2]])
        for visible in (runs, runs[:-1]):
            expected = check.group(visible, reports)
            for ordered_runs in permutations(visible):
                for ordered_reports in permutations(reports):
                    self.assertEqual(expected, check.group(ordered_runs, ordered_reports))

    def test_repeated_reporting_and_conflicts(self):
        runs, reports = fixture("runs.md"), fixture("reports.md")
        # Another model reports the same job directly and disagrees.
        reports[2]["record"].update(run="job-17", model="Wren", result="fail")
        duplicate = fixture("runs.md")[0]
        duplicate["record"]["fixtures"].reverse()
        group = check.group([runs[0], duplicate], reports[:3])[CLAIM]
        self.assertEqual(group["executions"], ["job-17"])
        self.assertEqual(group["repeated_reports"], {"job-17": ["bench", "digest", "rerun"]})
        self.assertEqual([r["agrees_with_run"] for r in group["reports"]], [True, True, False])
        self.assertEqual(group["reports"][2]["kind"], "report")

        runs[1]["record"].update(run="job-17", result="fail")
        group = check.group(runs, reports)[CLAIM]
        self.assertEqual(group["conflicting_runs"], ["job-17"])
        self.assertEqual(group["executions"], ["job-19"])
        self.assertEqual(len(group["receipts"]["job-17"]), 2)
        self.assertIsNone(group["reports"][0]["execution"])
        self.assertEqual(group["reports"][0]["reason"], "conflicting receipts")
        self.assertEqual(group["reports"][1]["reason"], "conflicting receipts")
        self.assertFalse(group["shared_fixtures"])

    def test_no_cross_claim_links_or_inferred_copies(self):
        runs, reports = fixture("runs.md"), fixture("reports.md")
        reports[0]["record"]["claim"] = "different"
        runs[1]["record"]["claim"] = "different"
        del reports[4]["record"]["run"]
        result = check.group(runs, reports)
        self.assertEqual(result["different"]["executions"], ["job-18"])
        self.assertIsNone(result["different"]["reports"][0]["execution"])
        rows = {r["record"]["report"]: r for r in result[CLAIM]["reports"]}
        self.assertEqual(rows["digest"]["reason"], "unknown source report")
        self.assertIsNone(rows["rerun"]["execution"])
        self.assertIsNone(rows["rumour"]["execution"])

    def test_cycle_and_ambiguous_copy(self):
        runs, reports = fixture("runs.md"), fixture("reports.md")
        del reports[0]["record"]["run"]
        reports[0]["record"]["copy_of"] = "digest"
        group = check.group(runs, reports[:2])[CLAIM]
        self.assertEqual([r["reason"] for r in group["reports"]], ["copy cycle"] * 2)
        reports[2]["record"]["report"] = "bench"
        group = check.group(runs, reports[:3])[CLAIM]
        self.assertEqual([r["reason"] for r in group["reports"]], ["conflicting reports"] * 3)

    def test_incomplete_or_malformed_inputs(self):
        server = Mock()
        invalid = ["derived.md", "sources/../derived.md", "sources//runs.md"]
        result = check.inspect(server, [("org", path) for path in invalid], [])
        server.call.assert_not_called()
        self.assertFalse(result["inputs_complete"])

        def reply(text, **changes):
            checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
            loc = dict(checksum=checksum, vault="org", note="sources/runs.md")
            body = dict(text=text, truncated=False, loc=loc)
            body.update(changes)
            return True, body, 0

        runs = (HERE / "runs.md").read_text()
        for response in [reply(runs, truncated=True, next=[4, 5]), reply(runs, cut=True),
                         reply(runs, loc={"vault": "private"}), reply(runs + "bad\n"),
                         reply(runs.replace('"run":', '"run":"other","run":')),
                         reply(runs.replace('"pass"', 'null'))]:
            server = Mock()
            server.call.return_value = response
            result = check.inspect(server, [("org", "sources/runs.md")], [])
            self.assertFalse(result["complete"])
            self.assertFalse(result["claims"])

        reports = (HERE / "reports.md").read_text()
        ambiguous = reports.replace('"copy_of":', '"run":"job-17","copy_of":')
        for text in [runs, ambiguous]:
            server = Mock()
            server.call.return_value = reply(text)
            result = check.inspect(server, [], [("org", "sources/runs.md")])
            self.assertFalse(result["inputs_complete"])
            self.assertFalse(result["claims"])

    def test_negative_measurement_is_complete(self):
        def call(tool, args):
            self.assertEqual(tool, "read")
            path = Path(args["note"])
            text = (HERE / path.name).read_text()
            if path.name == "reports.md":
                text = text[:text.rindex('{"claim"')]
            checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
            loc = dict(checksum=checksum, vault="org", note=args["note"])
            return True, dict(text=text, truncated=False, loc=loc), 0

        server = Mock()
        server.call.side_effect = call
        runs = [("org", "sources/runs.md")]
        result = check.inspect(server, runs * 2, [("org", "sources/reports.md")])
        self.assertEqual(server.call.call_count, 2)
        self.assertTrue(result["complete"])
        self.assertEqual(result["claims"][CLAIM]["by_test"]["routes-v2"], {"fail": ["job-19"]})


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for portable server checks")
class Portable(unittest.TestCase):
    def test_hidden_and_absent_give_identical_answers(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            routes.seed(binary, root, env)

            def run(actor, note, reverse=False):
                cmd = routes.command(binary, root, actor)
                cmd[-1] = note
                if reverse:
                    cmd[-6:] = cmd[-3:] + cmd[-6:-3]
                result = subprocess.run(cmd, capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 1, result.stderr)  # rumour has no receipt
                self.assertEqual(result.stderr, "")
                return result.stdout

            full = run("person:alex", "sources/more.md")
            self.assertEqual(full, run("person:alex", "sources/more.md", reverse=True))
            self.assertTrue(json.loads(full)["inputs_complete"])
            self.assertFalse(json.loads(full)["complete"])
            group = json.loads(full)["claims"][CLAIM]
            self.assertEqual(group["executions"], ["job-17", "job-18", "job-19"])
            loc = group["receipts"]["job-19"][0]["loc"]
            self.assertEqual(loc["vault"], "person/alex")
            self.assertEqual(loc["lines"], [2, 2])
            self.assertIn("routes-v2", full)
            hidden = run("person:bob", "sources/more.md")
            self.assertEqual(hidden, run("person:bob", "sources/missing.md", reverse=True))
            self.assertFalse(json.loads(hidden)["inputs_complete"])
            for token in ["person/alex", "more.md", "routes-v2", loc["checksum"]]:
                self.assertNotIn(token, hidden)
            group = json.loads(hidden)["claims"][CLAIM]
            self.assertEqual(group["executions"], ["job-17", "job-18"])
            dissent = next(r for r in group["reports"] if r["record"]["report"] == "dissent")
            self.assertIsNone(dissent["execution"])
            self.assertEqual(dissent["record"]["result"], "fail")
            self.assertEqual(dissent["loc"]["lines"], [6, 6])
