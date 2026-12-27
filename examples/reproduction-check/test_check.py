"""The Cedar and lift evaluations and a synthetic routing benchmark."""

import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import runpy
import shutil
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
    def test_cedar_departure(self):
        # Adapt Cedar's statements to readings of one timetable. The
        # endorsement points to a reading and supplies no new measurement.
        data = runpy.run_path(str(HERE.parents[1] / "eval/disagreement/fixtures.py"))
        runs, reports = {}, []
        for key, _, _, kind, text, _, target in data["ROWS"]:
            if "Cedar" not in text:
                continue
            loc = dict(note=key)
            if kind == "endorsed":
                result = runs[target]["record"]["result"]
                reports.append(dict(loc=loc, record=dict(
                    claim="Cedar", report=key, run=target, result=result)))
            else:
                runs[key] = dict(loc=loc, record=dict(
                    claim="Cedar", run=key, test="departure-v1", fixtures=["2026-11-04"],
                    assumptions=[], result=text.split()[-1].rstrip(".")))
        expected, current, reviews, _ = data["QUESTIONS"]["Cedar"]
        group = check.group(runs.values(), reports)["Cedar"]
        comparison, = group["comparisons"]
        self.assertEqual(comparison["status"], expected)
        self.assertEqual(group["executions"], current)
        self.assertEqual([r["record"]["report"] for r in group["reports"]], reviews)
        self.assertEqual(comparison["outcomes"], {
            "13:00": {"c1": [{"note": "c1"}]}, "14:00": {"c2": [{"note": "c2"}]}})

    def test_conflict_survives_copies_and_input_order(self):
        # Keep just the first pass, changed revision and contrary rerun.
        runs = fixture("runs.md")[::2] + fixture("rerun.md")
        reports = fixture("reports.md")
        reports = reports[:2] + reports[-1:] + fixture("copies.md")
        expected = check.group(runs, reports)[CLAIM]
        disputed, revised = expected["comparisons"]
        self.assertEqual(disputed, dict(
            test="routes-v1", unit=None, conditions=None, fixtures=["map-v4", "ramps-v2"],
            assumptions=["daylight", "kerb survey current"], status="disputed",
            outcomes={"pass": {"job-17": [runs[0]["loc"]]},
                      "fail": {"job-20": [runs[2]["loc"]]}}))
        self.assertEqual(revised["status"], "single")
        self.assertEqual(revised["outcomes"], {"fail": {"job-19": [runs[1]["loc"]]}})
        self.assertEqual(expected["repeated_reports"]["job-17"],
                         ["bench", "brief", "digest", "recap"])
        self.assertEqual(expected["shared_fixtures"]["map-v4"], expected["executions"])
        rumour = next(r for r in expected["reports"] if r["record"]["report"] == "rumour")
        self.assertIsNone(rumour["execution"])
        self.assertEqual(expected["comparisons"], check.group(runs, [])[CLAIM]["comparisons"])
        for ordered_runs in permutations(runs):
            for ordered_reports in permutations(reports):
                self.assertEqual(expected, check.group(ordered_runs, ordered_reports)[CLAIM])

    def test_comparison_boundaries_and_duplicate_receipts(self):
        first, other, _ = fixture("runs.md")
        first["record"].update(unit="ms", conditions=["cold", "offline"], result="20")
        self.assertTrue(check.valid(first["record"], True))
        other["record"].update(unit="ms", conditions=["offline", "cold", "cold"], result="30")
        for change in (dict(unit="s"), dict(conditions=["warm"]), dict(test="routes-v2"),
                       dict(fixtures=["map-v5"]), dict(assumptions=[])):
            with self.subTest(change=change):
                row = dict(other["record"], **change)
                group = check.group([first, dict(other, record=row)], [])[CLAIM]
                self.assertEqual([c["status"] for c in group["comparisons"]], ["single"] * 2)
                row.update(run="job-17", result="20")
                group = check.group([first, dict(other, record=row)], [])[CLAIM]
                self.assertEqual(group["conflicting_runs"], ["job-17"])
                self.assertEqual(group["comparisons"], [])
        duplicate = dict(record=dict(first["record"], conditions=["offline", "cold"]),
                         loc={"note": "mirror.md"})
        comparison, = check.group([first, other, duplicate], [])[CLAIM]["comparisons"]
        self.assertEqual(comparison["status"], "disputed")
        self.assertEqual(comparison["unit"], "ms")
        self.assertEqual(comparison["conditions"], ["cold", "offline"])
        self.assertCountEqual(comparison["outcomes"]["20"]["job-17"],
                              [first["loc"], duplicate["loc"]])

    def test_omitted_fields_match_only_omissions(self):
        first, other, _ = fixture("runs.md")
        for change in (dict(unit="ms"), dict(conditions=[])):
            row = dict(other["record"], **change)
            group = check.group([first, dict(other, record=row)], [])[CLAIM]
            self.assertEqual([c["status"] for c in group["comparisons"]], ["single"] * 2)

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
        self.assertEqual([c["status"] for c in group["comparisons"]], ["consistent", "single"])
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
        self.assertEqual(group["comparisons"][0]["status"], "single")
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
                         reply(runs.replace('"run":', '"unit":null,"run":')),
                         reply(runs.replace('"run":', '"conditions":"cold","run":')),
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
        result = check.inspect(server, runs + [("org", "sources/rerun.md")],
                               [("org", "sources/reports.md")])
        self.assertTrue(result["complete"])
        self.assertEqual(result["claims"][CLAIM]["comparisons"][0]["status"], "disputed")


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for portable server checks")
class Portable(unittest.TestCase):
    def test_dispute_requires_visible_receipts(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            routes.seed(binary, root, env)

            def read(actor):
                cmd = routes.command(binary, root, actor, conflict=True)
                result = subprocess.run(cmd, capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr, "")
                return result.stdout

            full, hidden = read("person:alex"), read("person:bob")
            group = json.loads(full)["claims"][CLAIM]
            disputed, revised = group["comparisons"]
            self.assertEqual(disputed["status"], "disputed")
            self.assertEqual(revised["status"], "single")
            for outcome, run, vault, name, line in [
                    ("pass", "job-17", "org", "runs.md", 3),
                    ("pass", "job-18", "org", "runs.md", 4),
                    ("fail", "job-20", "person/alex", "rerun.md", 3)]:
                note = "sources/" + name
                data = (root / "vaults" / vault / note).read_bytes()
                checksum = "sha256:" + hashlib.sha256(data).hexdigest()
                self.assertEqual(disputed["outcomes"][outcome][run], [
                    dict(vault=vault, note=note, checksum=checksum, lines=[line, line])])
            limited = json.loads(hidden)["claims"][CLAIM]
            comparison, = limited["comparisons"]
            self.assertEqual(comparison["status"], "consistent")
            self.assertEqual(list(comparison["outcomes"]), ["pass"])
            self.assertNotIn("rerun.md", hidden)
            retry = next(r for r in limited["reports"] if r["record"]["report"] == "retry")
            self.assertIsNone(retry["execution"])

            def rebuild():
                shutil.rmtree(root / "index")
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               env=env, check=True, stdout=subprocess.DEVNULL)

            rebuild()
            self.assertEqual(full, read("person:alex"))
            self.assertEqual(hidden, read("person:bob"))
            (root / "vaults/person/alex/sources/rerun.md").unlink()
            rebuild()
            self.assertEqual(hidden, read("person:bob"))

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
