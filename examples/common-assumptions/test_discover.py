"""Cross-claim discovery on invented receipts and a disposable local server."""

from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import demo
import discover

HERE = Path(__file__).resolve().parent
FAILED = ["garden", "pay"]
CONTROLS = ["garden-ok", "pay-ok"]


def rows(note):
    lines = (HERE / "eval" / note).read_text().splitlines()
    return [dict(record=json.loads(line), loc=dict(note=note, lines=[i, i]))
            for i, line in enumerate(lines, 1) if i > 2]


def run(name, fixtures=(), result="fail", assumptions=()):
    return dict(loc=dict(note=name), record=dict(
        claim=name, run=name, test=name, fixtures=list(fixtures),
        result=result, assumptions=list(assumptions)))


class Discovery(unittest.TestCase):
    def setUp(self):
        self.runs = rows("runs.md") + rows("bridge.md")
        self.reports = rows("reports.md")

    def evaluate(self, **changes):
        args = dict(runs=self.runs, reports=self.reports, failed=FAILED,
                    controls=CONTROLS, limit=32)
        return discover.discover(**{**args, **changes})

    def test_which_input_to_check_first(self):
        baseline = discover.check.group(self.runs, self.reports)
        self.assertFalse(any("day-v1" in g["shared_fixtures"] for g in baseline.values()))
        result = self.evaluate()
        self.assertEqual(result["status"], "shared inputs")
        self.assertEqual(result["visited_edges"], 23)
        self.assertEqual([c["name"] for c in result["candidates"]],
                         ["day-v1", "clocks agree", "runner-v2"])
        day, clock, runner = result["candidates"]
        self.assertEqual(day["controls"], [])
        self.assertEqual(day["unknown_controls"], [])
        self.assertEqual(day["failures"], FAILED)
        self.assertIn("independently validated fixture", day["evidence_needed"])
        self.assertEqual(runner["controls"], CONTROLS)
        self.assertEqual(set(runner["paths"]), set(FAILED + CONTROLS))
        self.assertEqual(clock["kind"], "assumption")
        self.assertEqual(clock["paths"]["pay"][-1]["loc"]["note"], "bridge.md")
        for name, expected in [
            ("pay", [("pay", "fixture", "day-v1", 3)]),
            ("garden", [("garden", "output", "calendar", 4),
                        ("calendar", "fixture", "day-v1", 5)]),
        ]:
            self.assertEqual([(e["run"], e["kind"], e["name"], e["loc"]["lines"][0])
                              for e in day["paths"][name]], expected)
        self.assertEqual([r["kind"] for r in result["attempts"]["pay"]["reports"]],
                         ["copy", "report"])
        self.assertEqual(result, self.evaluate(runs=self.runs[::-1] + self.runs,
                                               reports=self.reports[::-1], failed=FAILED * 2,
                                               controls=CONTROLS[::-1]))

        # Hold the two checks fixed and vary just the top-ranked fixture.
        # Only the test sees the hourly data. Discovery sees the receipts.
        days = json.loads((HERE / "eval/days.json").read_text())
        for version, expected in [(day["name"], False), ("day-v2", True)]:
            hours = days[version]
            self.assertEqual(sum(h < 8 for h in hours) == 8, expected)
            self.assertEqual(2 in hours, expected)

    def test_edge_limit_across_failures_and_controls(self):
        exact = self.evaluate(limit=23)
        self.assertEqual(exact["status"], "shared inputs")
        for limit in range(1, 23):
            result = self.evaluate(limit=limit)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["visited_edges"], limit)
            self.assertIn("edge limit", result["gaps"])
        partial = self.evaluate(limit=17)
        for item in partial["candidates"]:
            self.assertEqual(item["unknown_controls"], CONTROLS)
        with self.assertRaises(ValueError):
            self.evaluate(limit=discover.MAX_EDGES + 1)

    def test_reused_output_cycle_diamond_and_type_collision(self):
        runs = [run("a", ["output:left", "output:right", "token"]),
                run("b", ["output:build"], assumptions=["token"]),
                run("left", ["output:build"]), run("right", ["output:build"]),
                run("build", ["output:left", "rare"]), run("c", result="pass")]
        result = discover.discover(runs, [], ["a", "b"], ["c"])
        self.assertIn("cyclic provenance", result["gaps"])
        items = {(c["kind"], c["name"]): c for c in result["candidates"]}
        self.assertFalse(any(name == "token" for _, name in items))
        output = items["output", "build"]
        self.assertEqual(output["producer"], {"note": "build"})
        self.assertEqual([e["name"] for e in output["paths"]["a"]], ["left", "build"])
        self.assertEqual(len(items["fixture", "rare"]["paths"]["b"]), 2)

    def test_shortest_paths_on_every_three_run_graph(self):
        # Independently relax distances over all possible producer edges.
        nodes = "abc"
        pairs = list(product(nodes, repeat=2))
        for mask in range(1 << len(pairs)):
            edges = [(x, y) for i, (x, y) in enumerate(pairs) if mask & (1 << i)]
            ledger = {x: run(x, ["output:" + b for a, b in edges if a == x]) for x in nodes}
            distances = {"a": 0}
            for _ in nodes:
                for x, y in edges:
                    if x in distances:
                        distances[y] = min(distances.get(y, len(nodes)), distances[x] + 1)
            paths, visited, gaps = discover.walk("a", ledger, 32)
            self.assertNotIn("edge limit", gaps)
            self.assertEqual(visited, len(distances) + sum(x in distances for x, _ in edges))
            expected = {("test", x): d + 1 for x, d in distances.items()}
            expected.update({("output", x): d for x, d in distances.items() if d})
            self.assertEqual({key: len(path) for key, path in paths.items()}, expected, edges)

    def test_missing_is_not_a_negative(self):
        runs = [run("a", ["x"]), run("b", ["y"]), run("c", result="pass")]

        def compare(records, controls=("c",)):
            return discover.discover(records, [], ["a", "b"], controls)

        self.assertEqual(compare(runs)["status"], "none recorded")
        for result in (compare(runs, []), compare(runs[:-1]), compare(runs[1:]),
                       compare(runs + [run("a", ["y"])]),
                       compare(runs[:2] + [run("c")]),
                       compare(runs[:2] + [run("c", ["output:lost"], "pass")])):
            self.assertEqual(result["status"], "partial")
            self.assertFalse(result["candidates"])
        self.assertEqual(self.evaluate(failed=["pay", "pay"])["status"], "partial")
        self.assertEqual(self.evaluate(runs_ok=False)["status"], "partial")
        self.assertEqual(self.evaluate(reports_ok=False)["status"], "partial")
        with self.assertRaises(ValueError):
            self.evaluate(controls=["pay"])

    def test_report_is_never_an_attempt(self):
        self.reports[0]["record"]["result"] = "pass"
        self.reports[-1]["record"]["run"] = "unknown"
        result = self.evaluate()
        self.assertIn("unresolved report", result["gaps"])
        self.assertFalse(result["attempts"]["pay"]["reports"][1]["agrees"])
        self.assertEqual(result["candidates"][0]["failures"], FAILED)
        # A second claim using the same local ID makes that ID ambiguous.
        other = run("pay")
        other["record"].update(self.runs[0]["record"], claim="Elsewhere")
        collision = self.evaluate(runs=self.runs + [other])
        self.assertNotIn("pay", collision["attempts"])
        self.assertFalse(collision["candidates"])

    def test_continuity_lift_question(self):
        # Treat a closed lift as a failed service check. The timeline's
        # explicit repeats are copies, never new checks.
        timeline = json.loads((HERE.parents[1] / "eval/continuity/timeline-v1.json").read_text())
        runs, reports = [], []
        for window in timeline["windows"]:
            for source in window["sources"]:
                if "Quay Street" not in source["messages"][0]:
                    continue
                title = source["title"]
                report = dict(claim="lift", report=title, result="fail")
                if "repeats" in source:
                    report["copy_of"] = source["repeats"]
                else:
                    report["run"] = title
                    receipt = run(title)
                    receipt["record"]["claim"] = "lift"
                    runs.append(receipt)
                reports.append(dict(record=report, loc=dict(note=source["path"])))
            if reports:
                expected = timeline["expected"][window["cutoff"]]["lift"]
                ids = [r["record"]["run"] for r in runs]
                attempts = discover.discover(runs, reports, ids, [])["attempts"]
                self.assertEqual(sum(len(a["reports"]) for a in attempts.values()),
                                 expected["reports"])
                self.assertEqual({title + " m1" for title in attempts}, set(expected["origins"]))

    def test_rare_among_controls_beats_short_ubiquitous_tool(self):
        runs = [run(name, ["tool", "output:build"]) for name in ("a", "b", "c")]
        runs += [run("build", ["rare"]), run("d", ["tool"], "pass"),
                 run("e", ["tool", "output:lost"], "pass")]
        result = discover.discover(runs, [], ["a", "b", "c"], ["d", "e"])
        self.assertEqual(result["candidates"][-1]["name"], "tool")
        rare = next(item for item in result["candidates"] if item["name"] == "rare")
        self.assertEqual(rare["unknown_controls"], ["e"])
        self.assertEqual(rare["controls"], [])
        self.assertIn("Recover", rare["evidence_needed"])


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class Portable(unittest.TestCase):
    def test_private_bridge_and_rebuild(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            demo.seed(binary, root, env)

            def read(actor, expected):
                process = subprocess.run(demo.command(binary, root, actor),
                                         env=env, capture_output=True, text=True)
                self.assertEqual(process.stderr, "")
                self.assertEqual(process.returncode, expected)
                return process.stdout

            full = read("person:alex", 0)
            private = json.loads(full)["candidates"][1]["paths"]["pay"][-1]["loc"]
            self.assertEqual(private["vault"], "person/alex")
            self.assertEqual(private["lines"], [3, 3])
            hidden = read("person:bob", 1)
            partial = json.loads(hidden)
            self.assertEqual(partial["visited_edges"], 19)
            self.assertEqual([c["name"] for c in partial["candidates"]], ["day-v1", "runner-v2"])
            for secret in ("person/alex", "bridge.md", "clocks agree", "probe-a",
                           private["checksum"]):
                self.assertNotIn(secret, hidden)

            def rebuild():
                shutil.rmtree(root / "index")
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               check=True, env=env, stdout=subprocess.DEVNULL)

            rebuild()
            self.assertEqual(full, read("person:alex", 0))
            self.assertEqual(hidden, read("person:bob", 1))
            (root / "vaults/person/alex/sources/bridge.md").unlink()
            rebuild()
            self.assertEqual(hidden, read("person:bob", 1))
            self.assertEqual(hidden, read("person:alex", 1))
