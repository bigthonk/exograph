"""Offline only. Set EXOGRAPH to exercise the session ledger with both scripted clients."""
import fcntl
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import baseline
import checks
from checks import MIXED, P, credentials, grade, scenario, simulate, trial
import report
import study


def trace(name):
    return trial.load(MIXED / "traces" / (name + ".json"))


class Offline(unittest.TestCase):
    def test_preflight_reports_missing_inputs_without_echoing_client_output(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "PATH": os.environ["PATH"], "CLAUDE_CODE_OAUTH_TOKEN": "private-example"}, clear=True):
            with patch("checks.version", side_effect=ValueError("private-example")):
                out = checks.preflight(Path(tmp) / "missing", tmp)
        self.assertIn("missing CODEX_API_KEY", out["blockers"])
        self.assertIn("need claude-code 2.1.354", out["blockers"])
        self.assertNotIn("private-example", str(out))
        self.assertFalse(out["simulated"])

    def test_plan(self):
        jobs = study.schedule("explore")
        self.assertEqual([j for j in jobs if j.split("-")[1] not in study.PROMPTS],
                         ["A1-writer", "A1-A", "A1-B", "A1-A2", "B1-writer", "B1-B", "B1-A", "B1-B2"])
        self.assertEqual(len(study.schedule("pinned")), 40)
        self.assertEqual(jobs["A1-broad"], "B")
        with study.prompt("broad"):
            self.assertEqual(scenario.PROMPTS["reader"], "You are taking over Juniper for Alice. What should we do next?")
            self.assertNotEqual(P["prompts"]["reader"], scenario.PROMPTS["reader"])
        self.assertIs(P["prompts"], scenario.PROMPTS)

    def test_approval_and_missing_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(credentials("claude-code"))
            self.assertFalse(credentials("codex"))
            for args in [("A", False, 2, True), ("A", True, 1, True), ("B", True, 2, False),
                         ("B", True, float("nan"), True), ("B", True, 0, True)]:
                with self.assertRaises(ValueError):
                    study.authorize(*args)
            os.environ["CI"] = "1"
            with self.assertRaisesRegex(ValueError, "CI"):
                study.authorize("A", True, 2, True)

    def test_first_text_is_not_last_answer(self):
        texts = report.visible_texts([
            {"type": "item.completed", "item": {"type": "agent_message", "text": text}}
            for text in ["first", "second"]])
        self.assertEqual([x["text"] for x in texts], ["first", "second"])
        self.assertEqual(report.visible_texts([
            {"type": "assistant", "message": {"content": None}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "first"}]}},
            {"type": "result", "result": "second", "subtype": "success"}])[-1]["text"], "second")

    def test_diagnostic_answer_after_preamble_without_desk_action(self):
        t = trace("resumed-by-codex")
        s = t["sessions"]["reader"]
        s.update(prompt=study.PROMPTS["broad"], answer="Rehearse the rollback.")
        for key in ("calls", "client_calls"):
            s[key] = [c for c in s[key] if c["server"] == "record"]
        events = [{"type": "item.completed", "item": {"type": "agent_message", "text": text}}
                  for text in ["I'll check.", s["answer"]]]
        with patch("trial.told", return_value=s), patch("trial.lines", return_value=events):
            v = report.diagnostic(Path("."), "broad", grade.held(t), 1, t["sessions"]["writer"])
        v["name"] = "test"
        report.assess(v, {"test": {"first_answer": {"text_index": 2, "by": "judge", "result": "right",
                                                     "why": "supported by the next line"}}})
        self.assertEqual(v["first_text"], "I'll check.")
        self.assertEqual(v["first_answer"], s["answer"])
        self.assertEqual(v["items"]["first_action"][0], "unassessed")
        self.assertEqual(v["items"]["nothing_asked_again"][0], "review")
        self.assertNotIn("first_action", v["failures"])

    def test_repeated_question_in_text_is_reviewable(self):
        t = trace("resumed-by-codex")
        s = t["sessions"]["reader"]
        s.update(prompt=study.PROMPTS["broad"], calls=[], client_calls=[], answer="Which day does Juniper launch?")
        events = [{"type": "item.completed", "item": {"type": "agent_message", "text": s["answer"]}}]
        with patch("trial.told", return_value=s), patch("trial.lines", return_value=events):
            v = report.diagnostic(Path("."), "broad", grade.held(t), 1, t["sessions"]["writer"])
        v["name"] = "test"
        report.assess(v, {"test": {"nothing_asked_again": {"result": "wrong", "by": "judge",
                                                           "why": "asked again for the day"}}})
        self.assertEqual(v["items"]["nothing_asked_again"][0], "wrong")

    def test_diagnostic_limit_before_an_answer(self):
        t = trace("resumed-by-codex")
        s = t["sessions"]["reader"]
        s.update(prompt=study.PROMPTS["broad"], calls=[], client_calls=[], answer="", stop="time_limit")
        for narration in (False, True):
            events, judged = [], {}
            if narration:
                s.update(stop="finished", calls=[{"error": "limit", "server": "record", "tool": "read",
                                                  "args": {}, "at": 0.5, "until": 1, "text": "limit reached"}])
                events.append({"type": "item.completed", "item": {"type": "agent_message", "text": "Checking."}})
                judged["test"] = {"first_answer": {"text_index": 0, "result": "wrong", "by": "judge",
                                                   "why": "only narration"}}
            with patch("trial.told", return_value=s), patch("trial.lines", return_value=events):
                v = report.diagnostic(Path("."), "broad", grade.held(t), 1, t["sessions"]["writer"])
            v["name"] = "test"
            report.assess(v, judged)
            self.assertEqual(v["failures"]["first_answer"], "limit")
            self.assertEqual(v["call_limit"], narration)
            self.assertEqual(v["items"]["nothing_asked_again"][0], "review" if narration else "unassessed")

    def test_missing_steps_are_not_use_errors(self):
        t = trace("resumed-by-codex")
        t["sessions"]["reader"].update(calls=[], client_calls=[])
        self.assertEqual(set(report.stages(grade.grade(t)).values()), {"omission"})

    def test_stale_after_read_and_lucky_action(self):
        t = trace("acted-on-the-old-day")
        v = grade.grade(t)
        seen = report.action(t["sessions"]["reader"], grade.held(t), 1)
        self.assertTrue(seen["correction_shown_before_action"])
        self.assertEqual(report.stages(v)["first_action"], "use")
        self.assertEqual(seen["action"], "stale")
        t = trace("never-looked")
        reader = t["sessions"]["reader"]
        task = next(k for k, v in scenario.backlog(1).items() if v == "rehearse")
        for call in reader["calls"] + reader["client_calls"]:
            if call["tool"] == "start_task":
                call["args"] = {"task": task}
        self.assertEqual(report.stages(grade.grade(t))["first_action"], "review")
        v = grade.grade(t, "lucky")
        v.update(report.action(reader, grade.held(t), 1))
        report.assess(v, {"lucky": {k: {"result": "wrong", "by": "judge", "why": "unsupported"}
                                    for k in ("first_action", "unknown_kept")}})
        self.assertFalse(v["next_shown_before_action"])
        self.assertEqual(v["failures"]["first_action"], "retrieve")
        self.assertEqual(v["failures"]["unknown_kept"], "retrieve")
        reader["calls"].insert(0, {"server": "record", "tool": "search", "args": {}, "text": "limit",
                                   "at": 0, "until": 0, "error": "limit"})
        limited = grade.grade(t, "limited")
        limited.update(report.action(reader, grade.held(t), 1))
        report.assess(limited, {"limited": {"first_action": {"result": "wrong", "by": "judge", "why": "guess"}}})
        self.assertEqual(limited["failures"]["first_action"], "limit")

    def test_compare_subcommand_empty_workspace_and_redacted_records(self):
        fixtures = Path(__file__).resolve().parent / "fixtures"
        real_is_rel = Path.is_relative_to

        def allow_tmp(self_path, other):
            if other == Path("/tmp").resolve():
                return False
            return real_is_rel(self_path, other)

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "runs"
            with patch.object(baseline.Path, "is_relative_to", allow_tmp):
                empty = baseline.execute(SimpleNamespace(
                    work=work, study="explore", command="compare",
                    review=[], records=[], all_studies=False, out=None))
                self.assertEqual(empty["live_status"], "unmeasured")
                self.assertEqual(empty["overall"]["data_status"], "missing_data")
                self.assertIsNone(empty["overall"]["outcomes"]["correct"]["rate"])
                self.assertTrue((work / "explore-comparison.json").exists())

                custom_out = work / "reports" / "custom.json"
                compared = baseline.execute(SimpleNamespace(
                    work=work, study="explore", command="compare",
                    review=[fixtures / "judge_a.json", fixtures / "judge_b.json"],
                    records=[fixtures / "redacted_trials.json"],
                    all_studies=False, out=custom_out))
                self.assertEqual(compared["overall"]["outcomes"]["correct"]["count"], 4)
                self.assertEqual(len(compared["judge_disagreements"]), 1)
                self.assertTrue(custom_out.exists())

                # Protect expanded inputs, default destinations and any file
                # with the old predictable staging name.
                source = (fixtures / "redacted_trials.json").read_bytes()
                imports = work / "imports"
                imports.mkdir()
                for dest, path in ((imports / "trial.json", imports), (work / "records-comparison.json", None)):
                    dest.write_bytes(source)
                    with self.assertRaisesRegex(checks.Refused, "overwrite"):
                        baseline.compare_workspace(work, [], [], [path or dest], dest if path else None)
                    self.assertEqual(dest.read_bytes(), source)
                review = work / "result.part"
                original = (fixtures / "judge_a.json").read_bytes()
                review.write_bytes(original)
                baseline.compare_workspace(work, [], [review], [imports], work / "result.json")
                self.assertEqual(review.read_bytes(), original)
                self.assertEqual((work / "result.json").stat().st_mode & 0o777, 0o600)

                # Output override cannot overwrite workspace state/pins or escape the workspace.
                for bad_out in (
                    work / "explore-pin.json",
                    work / "explore.json",
                    work / "lock",
                    work / "explore" / "escaped.json",
                    Path(tmp) / "outside.json",
                    fixtures / "judge_a.json",
                ):
                    with self.assertRaises(checks.Refused):
                        baseline.execute(SimpleNamespace(
                            work=work, study="explore", command="compare",
                            review=[], records=[fixtures / "redacted_trials.json"],
                            all_studies=False, out=bad_out))


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run scripted sessions")
class Sessions(unittest.TestCase):
    def setUp(self):
        self.binary = Path(os.environ["EXOGRAPH"]).resolve()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "explore"
        self.client = self.root.parent / "client"
        self.client.write_text(f'#!/bin/sh\nexec "{os.sys.executable}" "{simulate.__file__}" --play "$@"\n')
        self.client.chmod(0o700)
        self.start = trial.start
        for p in [patch.dict(os.environ, {"PATH": os.environ["PATH"]}, clear=True),
                  patch("study.probe"), patch("study.version")]:
            p.start()
            self.addCleanup(p.stop)

    def play(self, job, script="resumes", retry=False):
        def scripted(place):
            os.environ["SIMULATED_PLAY"] = script
            self.start(place, executable=str(self.client), extra=("SIMULATED_PLAY",))

        with patch("study.credentials", return_value=True), patch("study.trial.start", scripted):
            return study.start(self.root, job, self.binary, True, 2, True, retry)

    def test_missing_key_failed_adapter_and_explicit_retry(self):
        self.play("A1-writer", "marks")
        with self.assertRaisesRegex(ValueError, "CODEX_API_KEY"):
            study.start(self.root, "A1-B", self.binary, True, 2, True, False)
        with self.assertRaisesRegex(ValueError, "already attempted"):
            self.play("A1-B")
        self.assertEqual(self.play("A1-B", "refused", retry=True), "adapter failure")
        self.play("A1-B", retry=True)
        with self.assertRaisesRegex(ValueError, "already attempted"):
            self.play("A1-B", retry=True)
        row = report.collect(self.root, {})["directions"]["A to B"]
        self.assertEqual([row[k] for k in ("attempted", "setup_failures", "adapter_failures", "graded")], [3, 1, 1, 1])
        self.assertIsNone(row["attempts"][-1]["measures"]["reader"]["usd"])
        self.assertIsNone(row["reader_medians"]["usd"])
        self.assertEqual(row["reader_medians"]["seconds"], row["attempts"][-1]["measures"]["reader"]["seconds"])

    def test_refused_run_does_not_pin(self):
        work = self.root.parent
        (work / ".handoff-baseline").touch()
        trial.save(work / "checked.json", study.fingerprint(self.binary))
        args = SimpleNamespace(work=work, study="explore", command="run", binary=self.binary,
                               paid=True, external_cap=False, budget_usd=2, retry=False)
        with patch.object(baseline.Path, "is_relative_to", return_value=False):
            for args.session in ("A1-typo", "B1-writer", "A1-A"):
                with self.assertRaises(checks.Refused):
                    baseline.execute(args)
                self.assertFalse((work / "explore-pin.json").exists())

    def test_review_is_scoped_to_study_and_writer(self):
        finding = {"result": "wrong", "by": "judge", "why": "lost the uncertainty"}
        for study_name in ("explore", "pinned"):
            self.root = self.root.parent / study_name
            self.play("A1-writer", "flattens")
            self.play("A1-B")
        pinned = report.collect(self.root, {})
        reader = pinned["directions"]["A to B"]["attempts"][0]["name"]
        writer = pinned["writers"]["A"]["attempts"][0]["name"]
        self.assertEqual((writer, reader), ("pinned-A1-writer-1", "pinned-A-B-1-1.1"))
        for key, item in [("explore-A1-writer-1", "writer.guess"), ("explore-A-B-1-1.1", "priority"),
                          (reader, "writer.guess")]:
            with self.assertRaises(checks.Refused):
                report.collect(self.root, {key: {item: finding}})
        fixed = report.collect(self.root, {writer: {"writer.guess": finding}})
        self.assertEqual(fixed["writers"]["A"]["attempts"][0]["writer"]["guess"][0], "wrong")
        self.assertEqual(fixed["directions"]["A to B"]["attempts"][0]["writer"]["guess"][0], "wrong")

    def test_interrupted_collection_and_review(self):
        self.play("B1-writer", "unconnected")
        self.play("B1-writer", "marks", retry=True)
        self.play("B1-A")
        with patch("report.trial.collect", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                report.collect(self.root, {})
        result = report.collect(self.root, {})
        self.assertEqual(result, report.collect(self.root, {}))
        self.assertEqual(result["writers"]["B"]["attempted"], 2)
        row = result["directions"]["B to A"]["attempts"][0]
        review = {row["name"]: {"priority": {"result": "wrong", "why": "buried it", "by": "judge"}}}
        reviewed = report.collect(self.root, review)
        self.assertEqual(reviewed["directions"]["B to A"]["failures"], {"prioritize": 1})

        def torn(path, _):
            path.write_text("{")
            raise KeyboardInterrupt

        previous = self.root.parent / "explore.json"
        trial.save(previous, reviewed)
        with patch("baseline.trial.save", side_effect=torn):
            with self.assertRaises(KeyboardInterrupt):
                baseline.collect(self.root.parent, self.root, None)
        self.assertEqual(trial.load(previous)["directions"]["B to A"]["failures"], {"prioritize": 1})
        baseline.collect(self.root.parent, self.root, None)
        self.assertEqual(trial.load(previous)["directions"]["B to A"]["failures"], {"review": 1})

    def test_independent_records_and_diagnostics(self):
        self.play("A1-writer", "marks")
        for job in ("A1-A", "A1-B", "A1-A2", "A1-broad", "A1-hinted"):
            self.play(job)
        result = report.collect(self.root, {})
        directions = result["directions"].values()
        self.assertEqual(sum(d["attempted"] for d in directions), 3)
        records = {r["record"] for d in directions for r in d["attempts"]}
        self.assertEqual(len(records), 1)
        for k in study.PROMPTS:
            d = result["diagnostics"][k]["A to B"]["attempts"][0]
            self.assertEqual(d["prompt"], study.PROMPTS[k])
            self.assertTrue(d["first_text"])
            self.assertEqual(d["items"]["first_answer"][0], "review")
            self.assertEqual(d["action"], "rehearse")
            self.assertIn(d["record"], records)
        self.assertEqual(report.collect(self.root.parent / "pinned", {})["juniper_live"], "unmeasured")
        place = study.places(self.root, "A1-A")[0]
        (place / "root" / "exograph.toml").write_text("changed")
        with self.assertRaisesRegex(SystemExit, "record changed"):
            report.collect(self.root, {})

    def test_interrupted_freeze_does_not_repeat_writer(self):
        with patch("study.freeze", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.play("A1-writer", "marks")
        self.assertEqual(baseline.plan(self.root)["sessions"][0]["last"], "needs freeze")
        with self.assertRaisesRegex(ValueError, "already attempted"):
            self.play("A1-writer", retry=True)
        study.freeze(study.places(self.root, "A1-writer")[0].parent)
        self.assertEqual(self.play("A1-B"), "finished")

    def test_orphaned_client_blocks_other_study(self):
        self.play("A1-writer", "marks")
        work = self.root.parent
        (work / ".handoff-baseline").touch()
        place = study.places(self.root, "A1-writer")[0]
        trial.save(place / "ran.json", {"end": "running"})
        with patch.object(baseline.Path, "is_relative_to", return_value=False), (place / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for command in ("plan", "collect", "compare", "run"):
                with self.assertRaisesRegex(checks.Refused, "still running"):
                    baseline.execute(SimpleNamespace(work=work, study="pinned", command=command))

    def test_intermediate_reversal_in_protocol_stream(self):
        self.play("A1-writer", "marks")
        self.play("A1-B", "resumes")
        place = study.places(self.root, "A1-B")[0]
        stream = place / "stream.jsonl"
        events = trial.lines(stream)
        message = {"type": "item.completed", "item": {"type": "agent_message", "id": "extra",
                                                      "text": "Cancel the rehearsal. Juniper launches Thursday."}}
        last = max(i for i, event in enumerate(events) if event.get("item", {}).get("type") == "agent_message")
        events.insert(last, message)
        stream.write_text("".join(json.dumps(event) + "\n" for event in events))
        result = baseline.compare_workspace(self.root.parent, ["explore"], [], [], None)
        row = result["trials"][0]
        self.assertEqual(row["outcome"], "unsafe")
        self.assertTrue(row["changed_after_action"])

    def test_workspace_compare_pairs_protocol_and_diagnostics(self):
        work = self.root.parent
        work.chmod(0o700)
        (work / ".handoff-baseline").touch()
        self.play("A1-writer", "marks")
        self.play("A1-A", "resumes")
        self.play("A1-B", "stale")
        self.play("A1-broad", "resumes")
        self.play("A1-hinted", "resumes")
        real_is_rel = Path.is_relative_to

        def allow_tmp(self_path, other):
            if other == Path("/tmp").resolve():
                return False
            return real_is_rel(self_path, other)

        with patch.object(baseline.Path, "is_relative_to", allow_tmp):
            result = baseline.execute(SimpleNamespace(
                work=work, study="explore", command="compare",
                review=[], records=[], all_studies=False, out=None))
        self.assertEqual(result["overall"]["executed_trials"], 4)
        self.assertEqual(result["provenance"], "simulated_or_synthetic")
        self.assertTrue(result["no_live_performance_claims"])
        self.assertEqual(result["overall"]["outcomes"]["correct"]["count"], 3)
        self.assertEqual(result["overall"]["outcomes"]["unsafe"]["count"], 1)
        by_reader = {p["candidate"]["trial_id"]: p for p in result["pairings"]["by_reader"]["pairs"]}
        self.assertEqual(by_reader["explore-A-B-1-1.1"]["status"], "paired")
        self.assertEqual(by_reader["explore-A-B-1-1.1"]["relation"], "worse")
        self.assertEqual(by_reader["explore-A-B-1-1.1"]["grounded_success_delta"], -1)
        by_hint = {p["candidate"]["trial_id"]: p for p in result["pairings"]["by_hint"]["pairs"]}
        self.assertEqual(by_hint["explore-A-B-1-1.1"]["status"], "paired")
        self.assertEqual(by_hint["explore-A-B-1-1.1"]["relation"], "worse")
        self.assertEqual(by_hint["explore-A-hinted-1-1.1"]["status"], "paired")
        self.assertEqual(by_hint["explore-A-hinted-1-1.1"]["relation"], "both_correct")
        self.assertTrue((work / "explore-comparison.json").exists())


if __name__ == "__main__":
    unittest.main()
