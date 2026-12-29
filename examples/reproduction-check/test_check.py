"""The Cedar and lift evaluations and a synthetic routing benchmark."""

import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

import check
import routes

HERE = Path(__file__).resolve().parent
CLAIM = "No steps on accessible routes"
RETRY = "Saved copies after retry"
GUARDED = "check for saved decision before retry"
BLIND = "refresh checksum then retry once"
TRIAL = ["retry_policy", GUARDED, BLIND]


def fixture(name):
    return [{"record": json.loads(line), "loc": {"note": name, "lines": [i, i]}}
            for i, line in enumerate((HERE / name).read_text().splitlines(), 1) if i > 2]


def selected(rows, left="guarded", right="append"):
    claims = check.group(rows, [])
    return dict(claims=claims, complete=True, pair=check.explain(claims, RETRY, left, right))


class Reproduction(unittest.TestCase):
    def test_invalid_retest_requests_are_usage_errors(self):
        cmd = [sys.executable, HERE / "check.py", "--root", ".", "--as", "person:alex",
               "--runs", "org", "sources/retry.md"]
        pair = ["--compare", RETRY, "guarded", "append"]
        for args in [["--allow-trial", *TRIAL], pair + ["--verify-retest", "old"],
                     pair + ["--allow-trial", "unit", "ms", "s"],
                     pair + ["--allow-trial", "retry_policy", BLIND, BLIND]]:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as home:
                result = subprocess.run(cmd + args, capture_output=True, cwd=home,
                                        env={"HOME": home, "PATH": os.environ["PATH"]})
                self.assertEqual(result.returncode, 2)
                self.assertIn(b"usage:", result.stderr)
                self.assertEqual(result.stdout, b"")

    def test_retest_blind_retry_after_ack_loss(self):
        # Adapt eval/exploration_handoff's two predictions for the count after rebuild.
        guarded, = fixture("guarded.md")
        append, create = fixture("retry.md")
        result = selected([guarded, append, create])
        allowed = [["retry_policy", BLIND, GUARDED], TRIAL]
        answer = check.retest(result, allowed)
        self.assertEqual(answer["status"], "proposed")
        proposal = answer["proposal"]
        self.assertEqual(proposal["max_runs"], 1)
        self.assertEqual(proposal["claim"], RETRY)
        self.assertEqual(proposal["baseline"], dict(run="guarded", result="1",
                                                    locations=[guarded["loc"]]))
        self.assertEqual(proposal["comparison"], dict(run="append", result="2",
                                                      locations=[append["loc"]]))
        self.assertEqual(proposal["change"], dict(factor="retry_policy", before=GUARDED,
                                                   after=BLIND))
        self.assertEqual(proposal["fixed"], dict(
            test="retry_after_ack_loss", unit="copies", measurement_point="after index rebuild",
            operation="note_append", fixtures=["disposable note v1"],
            conditions=["first acknowledgement lost"], assumptions=["single writer"]))
        self.assertEqual(proposal["predictions"], dict(unchanged="1", follows_change="2"))
        self.assertEqual(answer, check.retest(result, [TRIAL]))

        reader = HERE.parents[1] / "eval/exploration_handoff/reader.py"
        decide = runpy.run_path(str(reader))["decide"]
        for name, expected in [("unchanged", "consider one retry"),
                               ("follows_change", "check first")]:
            copies = int(proposal["predictions"][name])
            finding = dict(current=True, failed=False, source=dict(counts=[1, copies, copies]))
            self.assertEqual(decide(dict(complete=True, findings=[finding]))["recommendation"],
                             expected)

    def test_retest_requires_independent_matched_receipts_and_exact_transition(self):
        guarded, = fixture("guarded.md")
        append, _ = fixture("retry.md")
        mirror = dict(guarded, loc=dict(note="mirror.md"))

        def blocked(result, reason, allowed=None, status="blocked"):
            answer = check.retest(result, [TRIAL] if allowed is None else allowed)
            self.assertEqual(answer["status"], status)
            self.assertIsNone(answer["proposal"])
            self.assertIn(reason, answer["reason"])

        blocked(selected([guarded, mirror], "guarded", "guarded"), "second execution")
        blocked(selected([guarded, mirror]), "receipts", status="unavailable")
        conflict = dict(mirror, record=dict(guarded["record"], result="2"))
        blocked(selected([guarded, append, conflict]), "receipts", status="unavailable")
        matched = selected([guarded, append])
        blocked(dict(matched, complete=False), "inputs", status="unavailable")
        for allowed in [[], [["retry_policy", BLIND, GUARDED]], [["operation", GUARDED, BLIND]],
                        [["retry_policy", GUARDED, "other"]]]:
            blocked(matched, "allowlist", allowed)
        for field, value in [("test", "v2"), ("unit", "bytes"), ("fixtures", ["v2"]),
                             ("conditions", []), ("assumptions", [])]:
            changed = dict(append, record=dict(append["record"], **{field: value}))
            blocked(selected([guarded, changed]), field)
            changed["record"]["retry_policy"] = GUARDED
            blocked(selected([guarded, changed]), "keep " + field + " fixed")
        append["record"]["result"] = "1"
        blocked(selected([guarded, append]), "distinct predictions")
        append["record"]["retry_policy"] = GUARDED
        blocked(selected([guarded, append]), "no factor")
        del append["record"]["conditions"]
        blocked(selected([guarded, append]), "controls", status="unavailable")

    def test_retest_categorical_failure_and_set_order(self):
        first, second = fixture("retry.md")
        row = first["record"]
        del row["unit"]
        row.update(result="pass", conditions=["b", "a", "a"])
        second["record"] = dict(row, run="late", result="fail", conditions=["a", "b"],
                                measurement_point="later")
        result = selected([first, second], "append", "late")
        trial = ["measurement_point", row["measurement_point"], "later"]
        answer = check.retest(result, [trial])
        self.assertEqual(answer["status"], "proposed")
        plan = answer["proposal"]
        self.assertEqual(plan["predictions"], dict(unchanged="pass", follows_change="fail"))
        self.assertIsNone(plan["fixed"]["unit"])
        self.assertEqual(plan["fixed"]["conditions"], ["a", "b"])
        self.assertEqual(plan["fixed"]["retry_policy"], BLIND)

    def test_each_protocol_field_separates_groups_and_conflicts(self):
        first, _ = fixture("retry.md")
        for field in ("measurement_point", "retry_policy", "operation"):
            with self.subTest(field=field):
                row = first["record"]
                self.assertFalse(check.valid(dict(row, **{field: ""}), True))
                changed = dict(row, **{field: "other"})
                other = dict(record=changed, loc={"note": "other.md"})
                claims = check.group([first, other], [])
                self.assertEqual(claims[RETRY]["conflicting_runs"], ["append"])
                omitted = dict(row)
                del omitted[field]
                self.assertNotEqual(check.measurement(row), check.measurement(omitted))
                pair = check.explain(claims, RETRY, "append", "append")
                self.assertEqual(pair["status"], "unavailable")
                changed.update(run="second", result="1")
                claims = check.group([first, other], [])
                self.assertEqual([c["status"] for c in claims[RETRY]["comparisons"]],
                                 ["single", "single"])
                pair = check.explain(claims, RETRY, "append", "second")
                self.assertEqual(pair["differences"], {field: dict(left=row[field], right="other")})
                self.assertEqual(pair["rerun"], dict(baseline="append", change_only=field,
                                                     before=row[field], after="other"))
                self.assertEqual(pair["left"]["locations"], [first["loc"]])
                self.assertEqual(pair["right"]["locations"], [other["loc"]])

    def test_missing_controls_do_not_become_differences(self):
        first, second = fixture("retry.md")
        del first["record"]["operation"]
        del second["record"]["conditions"], second["record"]["unit"]
        claims = check.group([first, second], [])
        pair = check.explain(claims, RETRY, "append", "create")
        self.assertEqual(pair["status"], "incomparable")
        self.assertEqual(set(pair["differences"]), {"retry_policy", "measurement_point", "fixtures"})
        self.assertEqual(pair["missing"], dict(operation=["left"], conditions=["right"],
                                               unit=["right"]))
        self.assertIsNone(pair["rerun"])
        second["record"]["claim"] = "another claim"
        pair = check.explain(check.group([first, second], []), RETRY, "append", "create")
        self.assertEqual(pair["status"], "unavailable")

    def test_one_control_at_a_time(self):
        first, second = fixture("retry.md")
        second["record"] = dict(first["record"], run="other", fixtures=["b", "a", "a"])
        first["record"]["fixtures"] = ["a", "b"]
        pair = check.explain(check.group([first, second], []), RETRY, "append", "other")
        self.assertEqual(pair["status"], "consistent")
        second["record"]["fixtures"] = ["z", "y"]
        pair = check.explain(check.group([first, second], []), RETRY, "append", "other")
        self.assertEqual(pair["rerun"], dict(baseline="append", change_only="fixtures",
                                             before=["a", "b"], after=["b", "y"]))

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

        # Can the two selected readings be called a contradiction? The
        # legacy receipts alone leave the reading protocol unspecified.
        pair = check.explain({"Cedar": group}, "Cedar", *current)
        self.assertEqual(pair["status"], "unknown")
        missing = ("operation", "retry_policy", "measurement_point", "conditions")
        self.assertEqual(pair["missing"], {field: ["left", "right"] for field in missing})
        for row in runs.values():
            row["record"].update(operation="read timetable", retry_policy="none",
                                 measurement_point="published departure", conditions=[])
        pair = check.explain(check.group(runs.values(), reports), "Cedar", *current)
        self.assertEqual(pair["status"], expected)
        self.assertEqual(pair["distinct_runs"], 2)
        self.assertEqual(pair["differences"], {})
        self.assertEqual(pair["missing"], {})
        self.assertIsNone(pair["rerun"])
        self.assertEqual(pair["left"], dict(run="c1", result="13:00", locations=[{"note": "c1"}]))
        self.assertEqual(pair["right"], dict(run="c2", result="14:00", locations=[{"note": "c2"}]))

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
        duplicate["loc"]["note"] = "mirror.md"
        duplicate["record"]["fixtures"].reverse()
        group = check.group([runs[0], duplicate], reports[:3])[CLAIM]
        self.assertEqual(group["executions"], ["job-17"])
        self.assertEqual(group["comparisons"][0]["status"], "single")
        self.assertEqual(group["repeated_reports"], {"job-17": ["bench", "digest", "rerun"]})
        self.assertEqual([r["agrees_with_run"] for r in group["reports"]], [True, True, False])
        self.assertEqual(group["reports"][2]["kind"], "report")
        pair = check.explain({CLAIM: group}, CLAIM, *(r["execution"] for r in group["reports"][:2]))
        self.assertEqual(pair["status"], "same execution")
        self.assertEqual(pair["distinct_runs"], 1)
        self.assertCountEqual(pair["left"]["locations"], [runs[0]["loc"], duplicate["loc"]])
        self.assertIsNone(pair["rerun"])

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
    def test_retest_is_bound_to_both_visible_source_versions(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            routes.seed(binary, root, env)
            public = root / "vaults/org/sources/retry.md"
            private = root / "vaults/person/alex/sources/guarded.md"
            for path in (public, private):
                path.write_bytes((HERE / path.name).read_bytes())

            def sync():
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               env=env, check=True, stdout=subprocess.DEVNULL)

            def read(actor="alex", expected=None, code=0):
                cmd = [sys.executable, HERE / "check.py", "--binary", binary, "--root", root,
                       "--as", "person:" + actor, "--runs", "org", "sources/retry.md",
                       "--runs", "person/alex", "sources/guarded.md",
                       "--compare", RETRY, "guarded", "append", "--allow-trial", *TRIAL]
                if expected is not None:
                    cmd.extend(["--verify-retest", expected])
                result = subprocess.run(cmd, env=env, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(result.stderr, b"")
                answer = json.loads(result.stdout)
                self.assertIsNone(answer["pair"]["rerun"])
                return answer

            sync()
            original = read()
            self.assertEqual(original["retest"]["status"], "proposed")
            plan = original["retest"]["proposal"]
            self.assertEqual(plan["change"], dict(factor="retry_policy", before=GUARDED,
                                                  after=BLIND))
            self.assertEqual(plan["fixed"]["measurement_point"], "after index rebuild")
            self.assertEqual(plan["predictions"], dict(unchanged="1", follows_change="2"))
            for side, path, vault in [("baseline", private, "person/alex"),
                                      ("comparison", public, "org")]:
                checksum = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
                location = dict(vault=vault, note="sources/" + path.name, checksum=checksum,
                                lines=[3, 3])
                self.assertEqual(plan[side]["locations"], [location])
            fingerprint = original["retest"]["fingerprint"]
            hidden = read("bob", fingerprint, 1)
            self.assertEqual(hidden["retest"]["status"], "unavailable")
            self.assertIsNone(hidden["retest"]["proposal"])
            self.assertNotIn("guarded", json.dumps(hidden))
            shutil.rmtree(root / "index")
            sync()
            self.assertEqual(original, read(expected=fingerprint))
            for path in (public, private):
                # Even if the selected records are unchanged, the cited version has gone.
                data = path.read_bytes()
                path.write_bytes(data + b"\n")
                sync()
                stale = read(expected=fingerprint, code=1)
                self.assertEqual(stale["retest"]["status"], "stale")
                self.assertIsNone(stale["retest"]["proposal"])
                self.assertNotEqual(read()["retest"]["fingerprint"], fingerprint)
                path.write_bytes(data)
            private.unlink()
            sync()
            self.assertEqual(hidden, read("bob", fingerprint, 1))

    def test_retry_comparison_cites_each_side(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            routes.seed(binary, root, env)
            data = (HERE / "retry.md").read_bytes()
            (root / "vaults/org/sources/retry.md").write_bytes(data)
            subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            cmd = [sys.executable, HERE / "check.py", "--binary", binary, "--root", root,
                   "--as", "person:alex", "--runs", "org", "sources/retry.md",
                   "--compare", RETRY, "append", "create"]
            output = json.loads(subprocess.check_output(cmd, env=env))
            self.assertTrue(output["complete"])
            pair = output["pair"]
            self.assertEqual(pair["status"], "incomparable")
            self.assertEqual(pair["distinct_runs"], 2)
            self.assertEqual(pair["missing"], {})
            self.assertEqual(pair["differences"], {
                "operation": dict(left="note_append", right="exclusive file create"),
                "retry_policy": dict(left="refresh checksum then retry once",
                                     right="retry same create once"),
                "measurement_point": dict(left="after index rebuild",
                                          right="after closing and reopening the file"),
                "fixtures": dict(left=["disposable note v1"], right=["disposable file v1"])})
            self.assertEqual(pair["rerun"], dict(
                baseline="append", change_only="measurement_point", before="after index rebuild",
                after="after closing and reopening the file"))
            trial = ["--allow-trial", "retry_policy", BLIND, "retry same create once"]
            strict = json.loads(subprocess.check_output(cmd + trial, env=env))
            self.assertTrue(strict["complete"])
            self.assertIsNone(strict["pair"]["rerun"])
            self.assertEqual(strict["retest"]["status"], "blocked")
            self.assertIsNone(strict["retest"]["proposal"])
            for field in pair["differences"]:
                self.assertIn(field, strict["retest"]["reason"])
            for side, run, result, line in [("left", "append", "2", 3), ("right", "create", "1", 4)]:
                loc = dict(vault="org", note="sources/retry.md", lines=[line, line],
                           checksum="sha256:" + hashlib.sha256(data).hexdigest())
                self.assertEqual(pair[side], dict(run=run, result=result, locations=[loc]))
                receipt = json.loads(data.splitlines()[line - 1])
                for field, values in pair["differences"].items():
                    self.assertEqual(values[side], receipt[field])

            # A missing selection alone makes the answer partial.
            result = subprocess.run(cmd[:-1] + ["absent"], capture_output=True, env=env)
            self.assertEqual(result.returncode, 1, result.stderr)
            partial = json.loads(result.stdout)
            self.assertTrue(partial["inputs_complete"])
            self.assertFalse(partial["complete"])
            self.assertEqual(partial["pair"]["status"], "unavailable")

            # The notes can be readable and both IDs resolved but one control missing.
            incomplete = data.replace(b'"operation":"note_append",', b'')
            (root / "vaults/org/sources/retry.md").write_bytes(incomplete)
            subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            result = subprocess.run(cmd, capture_output=True, env=env)
            self.assertEqual(result.returncode, 1, result.stderr)
            partial = json.loads(result.stdout)
            self.assertTrue(partial["inputs_complete"])
            self.assertFalse(partial["complete"])
            self.assertEqual(partial["pair"]["missing"], {"operation": ["left"]})
            self.assertEqual(partial["pair"]["status"], "incomparable")
            self.assertIsNone(partial["pair"]["rerun"])

    def test_dispute_requires_visible_receipts(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            routes.seed(binary, root, env)

            def read(actor):
                cmd = routes.command(binary, root, actor, conflict=True)
                cmd.extend(["--compare", CLAIM, "job-17", "job-20"])
                result = subprocess.run(cmd, capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr, "")
                return result.stdout

            full, hidden = read("person:alex"), read("person:bob")
            self.assertEqual(json.loads(full)["pair"]["status"], "unknown")
            self.assertEqual(json.loads(hidden)["pair"]["status"], "unavailable")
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
