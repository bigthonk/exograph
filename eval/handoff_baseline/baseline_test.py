"""Offline only. Set EXOGRAPH to exercise the session ledger with both scripted clients."""
import os
from pathlib import Path
import tempfile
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
        self.assertEqual(report.first_text([
            {"type": "item.completed", "item": {"type": "agent_message", "text": text}}
            for text in ["first", "second"]]), "first")
        self.assertEqual(report.first_text([
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "first"}]}},
            {"type": "result", "result": "second", "subtype": "success"}]), "first")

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
        self.assertFalse(report.action(reader, grade.held(t), 1)["next_shown_before_action"])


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
            self.assertTrue(d["first_answer"])
            self.assertEqual(d["action"], "rehearse")
            self.assertIn(d["record"], records)
        self.assertEqual(report.collect(self.root.parent / "pinned", {})["live"], "unmeasured")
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


if __name__ == "__main__":
    unittest.main()
