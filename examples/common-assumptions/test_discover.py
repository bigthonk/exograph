"""Cross-claim discovery on invented receipts and a disposable local server."""

from copy import deepcopy
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

import demo
import discover
import protocol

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


class Protocol(unittest.TestCase):
    def setUp(self):
        runs = rows("runs.md") + rows("bridge.md")
        self.result = discover.discover(runs, rows("reports.md"), FAILED, CONTROLS)
        self.spec = json.loads((HERE / "eval/replays.json").read_text())
        self.allowed = self.spec["allowed"]
        self.swap = self.allowed["day only"]

    def propose(self, budget=2):
        return protocol.propose(self.result, self.spec, budget)

    def test_cheaper_bundle_cannot_separate_day_from_clock(self):
        self.assertNotIn("protocol", self.result)
        answer = self.propose()
        self.assertEqual(answer["status"], "proposed")
        replay = answer["protocol"]
        self.assertEqual(replay["name"], "day only")
        self.assertEqual(replay["replace"], {"day": "day-v2"})
        self.assertEqual(replay["distinguish_on"], FAILED)
        self.assertEqual(set(replay["controls"]), set(CONTROLS))
        for key, expected in [("day", [[4, 5], [3]]), ("clock", [[4, 4], [3, 3]])]:
            paths = answer["causes"][key]["paths"]
            self.assertEqual([[step["loc"]["lines"][0] for step in paths[run]]
                              for run in FAILED], expected)
        days = json.loads((HERE / "eval/days.json").read_text())
        for option in self.allowed.values():
            for prediction in option["predict"].values():
                self.assertTrue(all(prediction[run] == "pass" for run in CONTROLS))
            # Score the hypothetical replays independently. In the clock model
            # the old clock still drops hour 2 on a corrected day.
            hours = days[option["replace"]["day"]]
            for cause in ("day", "clock"):
                observed = set(hours)
                if cause == "clock" and "clock" not in option["replace"]:
                    observed.discard(2)
                predicted = option["predict"][cause]
                self.assertEqual(predicted["pay"] == "pass", len(observed & set(range(8))) == 8)
                self.assertEqual(predicted["garden"] == "pass", 2 in observed)

        limited = self.propose(1)
        self.assertEqual(limited["status"], "unresolved")
        self.assertNotIn("protocol", limited)
        self.assertEqual(limited["excluded"], {"clean environment": "identical predictions",
                                                "day only": "over budget"})
        self.assertEqual(set(self.propose(0)["excluded"].values()), {"over budget"})
        del self.allowed["day only"]
        self.assertEqual(self.propose(100)["status"], "unresolved")
        self.allowed.clear()
        self.assertEqual(self.propose()["reason"], "no interventions allowed")

    def test_all_binary_predictions_for_four_checks(self):
        self.spec["allowed"] = {"day only": self.swap}
        runs = FAILED + CONTROLS
        for values in product(("fail", "pass"), repeat=8):
            self.swap["predict"] = {"day": dict(zip(runs, values[:4])),
                                    "clock": dict(zip(runs, values[4:]))}
            stable = values[2:4] + values[6:] == ("pass",) * 4
            separates = values[:2] != values[4:6]
            self.assertEqual("protocol" in self.propose(), stable and separates, values)

    def test_minimum_cost_then_change_count_then_name(self):
        self.allowed["a bundle"] = dict(self.swap, replace={"clock": "UTC", "day": "day-v2"})
        self.allowed["a swap"] = deepcopy(self.swap)
        self.allowed["a swap"]["predict"]["clock"]["pay"] = "pass"
        chosen = self.propose()["protocol"]
        self.assertEqual(chosen["name"], "a swap")
        self.assertEqual(chosen["distinguish_on"], ["garden"])
        self.allowed["a bundle"]["cost"] = 1
        self.spec["allowed"] = dict(reversed(self.allowed.items()))
        self.assertEqual(self.propose()["protocol"]["name"], "a bundle")

    def test_do_not_move_controls_or_treat_missing_as_failure(self):
        self.swap["predict"]["clock"]["pay-ok"] = "fail"
        self.assertEqual(self.propose()["excluded"]["day only"], "a control could fail")
        del self.swap["predict"]["clock"]["pay-ok"]
        self.assertEqual(self.propose()["status"], "incomplete")
        self.swap["predict"]["clock"]["pay-ok"] = "pass"
        del self.allowed["clean environment"]["predict"]["day"]["pay"]
        self.assertNotIn("protocol", self.propose())
        self.assertEqual(self.propose()["status"], "incomplete")
        del self.allowed["clean environment"]
        self.spec["causes"]["day"]["name"] = "runner-v2"
        self.assertEqual(self.propose()["excluded"]["day only"], "a control uses a changed input")
        self.spec["causes"]["day"]["name"] = "unseen"
        answer = self.propose()
        self.assertEqual(answer["status"], "incomplete")
        self.assertNotIn("unseen", json.dumps(answer))

    def test_incomplete_traversal_with_visible_causes(self):
        self.result = discover.discover(rows("runs.md") + rows("bridge.md"), [], FAILED,
                                        CONTROLS, limit=22)
        self.assertEqual(len(self.result["candidates"]), 3)
        self.assertEqual(self.propose()["gaps"], ["edge limit"])
        self.assertNotIn("protocol", self.propose())

    def test_reject_ambiguous_or_unbounded_inputs(self):
        for cost in (-1, 0, True, 0.5):
            self.swap["cost"] = cost
            with self.assertRaises(ValueError):
                self.propose()
        self.swap["cost"] = 2
        for changes in ({}, {"day": "day-v1"}, {"unlisted": "x"}):
            self.swap["replace"] = changes
            with self.assertRaises(ValueError):
                self.propose()
        self.swap["replace"] = {"day": "day-v2"}
        self.spec["allowed"] = {str(i): self.swap for i in range(protocol.MAX_OPTIONS + 1)}
        with self.assertRaises(ValueError):
            self.propose()
        self.spec["allowed"] = self.allowed
        self.spec["causes"]["clock"] = self.spec["causes"]["day"]
        with self.assertRaises(ValueError):
            self.propose()


class Propositions(unittest.TestCase):
    def test_accept_only_whole_cited_notes(self):
        server = Mock()
        note = "sources/claims.md"
        first = '# Propositions\n{"claim":"The day is short.","prediction":"day"}\n'

        def read(text, **changes):
            loc = dict(vault="org", note=note,
                       checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
            body = dict(text=text, loc=loc, truncated=False)
            body.update(changes)
            server.call.return_value = True, body, None
            return discover.disagreement(server, [("org", note)], {"day", "clock"})

        self.assertEqual(read(first)["status"], "predictions only")
        server.call.assert_called_once_with("read", dict(vault="org", note=note, max_lines=2000))
        incomplete = read("# Propositions\n")
        self.assertEqual(incomplete["status"], "incomplete")
        self.assertEqual(incomplete["propositions"], [])
        self.assertEqual(read(first, truncated=True, next=[2, 3]), incomplete)
        self.assertEqual(read(first, loc=dict(vault="org", note=note, checksum="old")), incomplete)
        for malformed in ('{"claim":"alone"}', '{"claim":"x","prediction":"other"}',
                          '{"claim":"x","question":" "}', '{"question":"Who?"}',
                          '{"claim":"x","question":"Who?","question":"When?"}',
                          '{"claim":"x","question":"Who?","cost":0}'):
            self.assertEqual(read(first + malformed), incomplete, malformed)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class Publication(unittest.TestCase):
    sources = ["--propositions", "org", "sources/positions.md",
               "--propositions", "person/alex", "sources/publication.md"]

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.binary = Path(os.environ["EXOGRAPH"]).resolve()
        self.root = Path(home.name)
        self.env = {"HOME": home.name, "PATH": os.environ["PATH"]}
        demo.seed(self.binary, self.root, self.env)
        self.spec = json.loads((HERE / "eval/replays.json").read_text())

    def read(self, actor="person:alex", budget=2, sources=sources, expected=0):
        cmd = demo.command(self.binary, self.root, actor) + ["--budget", str(budget)] + sources
        process = subprocess.run(cmd, input=json.dumps(self.spec), env=self.env,
                                 capture_output=True, text=True)
        self.assertEqual(process.returncode, expected, process.stderr)
        return json.loads(process.stdout)

    def rebuild(self):
        shutil.rmtree(self.root / "index")
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       check=True, env=self.env, stdout=subprocess.DEVNULL)

    def test_who_may_publish_the_calendar(self):
        answer = self.read()
        self.assertEqual(answer["protocol"]["name"], "day only")
        self.assertEqual(answer["protocol"]["cost"], 2)
        dissent = answer["disagreement"]
        self.assertEqual(dissent["status"], "open")
        self.assertIn("cannot authorize", dissent["interpretation"])
        positions = dissent["propositions"]
        self.assertEqual([p["kind"] for p in positions],
                         ["observable prediction", "unresolved mixture", "policy condition"])
        self.assertEqual([p["prediction"] for p in positions[:2]], ["day", "clock"])
        for entry, (note, line) in zip(positions, [("positions.md", 3), ("positions.md", 4),
                                                   ("publication.md", 3)]):
            raw = (HERE / "eval" / note).read_bytes()
            self.assertEqual(entry["loc"], dict(
                vault="person/alex" if note == "publication.md" else "org",
                note="sources/" + note, lines=[line, line],
                checksum="sha256:" + hashlib.sha256(raw).hexdigest()))
            for key, value in json.loads(raw.splitlines()[line - 1]).items():
                self.assertEqual(entry[key], value)
        self.rebuild()
        self.assertEqual(self.read(), answer)
        self.assertEqual(self.read(sources=self.sources * 2), answer)
        for budget in (0, 1, 2):
            expected = int(budget < 2)
            proposal = self.read(budget=budget, expected=expected)
            self.assertEqual(proposal.pop("disagreement"), dissent)
            self.assertEqual(proposal, self.read(budget=budget, sources=[], expected=expected))

    def test_identical_predictions_keep_every_position(self):
        dissent = self.read()["disagreement"]
        predict = self.spec["allowed"]["day only"]["predict"]
        predict["clock"] = predict["day"].copy()
        same = self.read(expected=1)
        self.assertEqual(same["status"], "unresolved")
        self.assertEqual(set(same["excluded"].values()), {"identical predictions"})
        self.assertNotIn("protocol", same)
        self.assertEqual(same["disagreement"], dissent)
        del predict["day"]["pay"]
        incomplete = self.read(expected=1)
        self.assertEqual(incomplete["status"], "incomplete")
        self.assertEqual(incomplete["disagreement"], dissent)

    def test_missing_and_hidden_rule(self):
        answer = self.read()
        positions = answer["disagreement"]["propositions"]
        hidden = self.read("person:bob", expected=1)
        self.assertEqual(hidden["disagreement"]["status"], "incomplete")
        self.assertEqual(hidden["disagreement"]["propositions"], positions[:2])
        for secret in ("person/alex", "publication.md", "independent",
                       positions[-1]["loc"]["checksum"]):
            self.assertNotIn(secret, json.dumps(hidden))
        (self.root / "vaults/person/alex/sources/publication.md").unlink()
        self.rebuild()
        self.assertEqual(hidden, self.read("person:bob", expected=1))
        missing = self.read(expected=1)
        self.assertEqual(missing.pop("disagreement"), hidden["disagreement"])
        self.assertEqual(missing, self.read(sources=[]))


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class Portable(unittest.TestCase):
    def test_reject_malformed_or_oversized_replays(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            demo.seed(binary, Path(directory), env)
            cmd = demo.command(binary, directory, "person:alex") + ["--budget", "2"]
            data = json.dumps(json.loads((HERE / "eval/replays.json").read_text()))
            exact = data.ljust(64 * 1024)
            process = subprocess.run(cmd, input=exact, env=env, capture_output=True, text=True)
            self.assertEqual(process.returncode, 0)
            for invalid in (exact + " ", '{"causes": {}, ' + data[1:],
                            '{"extra": 2, ' + data[1:],
                            data.replace('"pass"', '"unknown"')):
                process = subprocess.run(cmd, input=invalid, env=env, capture_output=True, text=True)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(process.stdout, "")
                self.assertNotIn("Traceback", process.stderr)

    def test_private_bridge_and_rebuild(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            demo.seed(binary, root, env)

            def read(actor, expected, budget=None):
                cmd = demo.command(binary, root, actor)
                data = None
                if budget is not None:
                    cmd.extend(["--budget", str(budget)])
                    data = (HERE / "eval/replays.json").read_text()
                process = subprocess.run(cmd, input=data, env=env, capture_output=True, text=True)
                self.assertEqual(process.stderr, "")
                self.assertEqual(process.returncode, expected)
                return process.stdout

            full = read("person:alex", 0)
            private = json.loads(full)["candidates"][1]["paths"]["pay"][-1]["loc"]
            self.assertEqual(private["vault"], "person/alex")
            self.assertEqual(private["lines"], [3, 3])
            hidden = read("person:bob", 1)
            proposed = read("person:alex", 0, 2)
            self.assertEqual(json.loads(proposed)["protocol"]["name"], "day only")
            self.assertEqual(json.loads(proposed)["causes"]["clock"]["paths"]["pay"][-1]["loc"],
                             private)
            self.assertEqual(json.loads(read("person:alex", 1, 1))["status"], "unresolved")
            incomplete = read("person:bob", 1, 2)
            self.assertEqual(json.loads(incomplete)["status"], "incomplete")
            self.assertNotIn("protocol", json.loads(incomplete))
            self.assertEqual(json.loads(read("person:bob", 1, 1)),
                             dict(json.loads(incomplete), budget=1))
            partial = json.loads(hidden)
            self.assertEqual(partial["visited_edges"], 19)
            self.assertEqual([c["name"] for c in partial["candidates"]], ["day-v1", "runner-v2"])
            for secret in ("person/alex", "bridge.md", "clocks agree", "probe-a",
                           private["checksum"]):
                self.assertNotIn(secret, hidden)
                self.assertNotIn(secret, incomplete)

            def rebuild():
                shutil.rmtree(root / "index")
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               check=True, env=env, stdout=subprocess.DEVNULL)

            rebuild()
            self.assertEqual(full, read("person:alex", 0))
            self.assertEqual(hidden, read("person:bob", 1))
            self.assertEqual(proposed, read("person:alex", 0, 2))
            self.assertEqual(incomplete, read("person:bob", 1, 2))
            (root / "vaults/person/alex/sources/bridge.md").unlink()
            rebuild()
            self.assertEqual(hidden, read("person:bob", 1))
            self.assertEqual(hidden, read("person:alex", 1))
            self.assertEqual(incomplete, read("person:bob", 1, 2))
            self.assertEqual(incomplete, read("person:alex", 1, 2))
