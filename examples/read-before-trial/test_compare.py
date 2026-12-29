"""An isolated reader rechecks a real exploration proposal and synthetic sources."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import compare

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "eval"
EXPLORE = HERE.parent / "exploration"
TEST = "retry_after_ack_loss"


class Reader(unittest.TestCase):
    def setUp(self):
        default = HERE.parents[1] / "rattle/rust/target/debug/exograph"
        self.binary = Path(os.environ.get("EXOGRAPH", default)).resolve()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"HOME": tmp.name, "PATH": os.environ["PATH"]}
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "lab"\n[people.alex]\n[people.bob]\n'
            '[agents.scout]\nowner = "person:bob"\n')
        self.sources = self.root / "vaults/org/sources"
        self.sources.mkdir(parents=True)
        for path in FIXTURES.glob("*.md"):
            shutil.copy(path, self.sources)
        self.sync()
        self.allowed = FIXTURES / "allowed.json"
        self.report = subprocess.check_output(
            [sys.executable, "-IB", EXPLORE / "explore.py"], env=self.env,
            input=(EXPLORE / "sample.json").read_bytes(), cwd=self.root)

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL)

    def compare(self, *names, extra=(), actor="person:bob", code=0, price=1, test=TEST):
        args = [sys.executable, "-IB", HERE / "compare.py", "--root", self.root,
                "--binary", self.binary, "--as", actor, "--since", "2026-03-01",
                "--test", test, "--option", "count", "--allowed", self.allowed,
                "--read-cost", str(price), *extra]
        for name in names:
            flag = "--reports" if name == "copies" else "--runs"
            args.extend([flag, "org", f"sources/{name}.md"])
        result = subprocess.run(args, input=self.report, env=self.env, cwd=self.root,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        if code == 2:
            self.assertFalse(result.stdout)
            return
        self.assertFalse(result.stderr)
        answer = json.loads(result.stdout)
        self.assertEqual(answer["launches"], 0)
        return answer

    def test_reuse_one_measurement_and_rebuild(self):
        answer = self.compare("current")
        self.assertEqual(answer["recommendation"], "reuse")
        self.assertEqual(answer["outcome"], "supported")
        self.assertFalse(answer["trial_eligible"])
        self.assertEqual(answer["reads"], 1)
        self.assertEqual(answer["cost"], dict(per_read=1, reads=1, trial=5, cheaper=True))
        checksum = hashlib.sha256((self.sources / "current.md").read_bytes()).hexdigest()
        self.assertEqual(answer["citation"], dict(vault="org", note="sources/current.md",
                                                  checksum="sha256:" + checksum, lines=[3, 3]))
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(answer, self.compare("current", actor="agent:scout",
                                              extra=("--for", "person:bob")))

    def test_open_cases(self):
        for names, reason in [(("stale", "copies"), "stale"),
                              (("other",), "different conditions"),
                              (("current", "control"), "conflicting measurements")]:
            with self.subTest(reason=reason):
                answer = self.compare(*names)
                self.assertEqual(answer["recommendation"], "keep trial eligible")
                self.assertEqual(answer["reason"], reason)
                self.assertEqual(answer["reads"], len(names))
                self.assertEqual(answer["cost"]["reads"], len(names))
                self.assertTrue(answer["trial_eligible"])
                self.assertIsNone(answer["outcome"])
                self.assertIsNone(answer["citation"])
                self.assertEqual(answer, self.compare(*reversed(names)))
                if reason == "stale":
                    self.assertEqual([m["reports"] for m in answer["measurements"]], [2])
                if reason == "different conditions":
                    self.assertEqual(answer["measurements"][0]["differences"], ["conditions"])
                if reason == "conflicting measurements":
                    self.assertEqual(len(answer["measurements"]), 2)

    def test_only_source_reads_cross_the_process_boundary(self):
        args = argparse.Namespace(binary=self.binary, root=self.root, actor="person:bob",
                                  parents=[], test=TEST, option="count", read_cost=1,
                                  since=compare.date(2026, 3, 1))
        selected = compare.proposal(json.loads(self.report), json.loads(self.allowed.read_text()),
                                    TEST, args.option)
        for runs, reports in [(["current"], []), (["stale"], ["copies"]), (["other"], []),
                              (["current", "control"], [])]:
            args.runs = [("org", f"sources/{name}.md") for name in runs]
            args.reports = [("org", f"sources/{name}.md") for name in reports]
            with patch.dict(os.environ, self.env, clear=True), \
                    patch.object(subprocess, "Popen", wraps=subprocess.Popen) as calls:
                answer = compare.compare(args, selected)
            targets = []
            for call in calls.call_args_list:
                command, = call.args
                self.assertEqual(command[:-1], [self.binary, "call", "--root", self.root,
                                                "--as", args.actor, "read"])
                target = json.loads(command[-1])
                targets.append((target["vault"], target["note"]))
            self.assertCountEqual(targets, args.runs + args.reports)
            self.assertEqual((answer["reads"], answer["launches"]), (len(targets), 0))

    def test_missing_or_denied_never_settles_even_beside_a_visible_answer(self):
        private = self.root / "vaults/person/alex/sources"
        private.mkdir(parents=True)
        target = private / "secret.md"
        shutil.copy(self.sources / "control.md", target)
        self.sync()
        extra = ("--runs", "person/alex", "sources/secret.md")
        self.assertEqual(self.compare("current", extra=extra, actor="person:alex")["reason"],
                         "conflicting measurements")
        denied = self.compare("current", extra=extra, code=1)
        self.assertTrue(denied["trial_eligible"])
        self.assertEqual(denied["reads"], 2)
        self.assertIsNone(denied["outcome"])
        self.assertNotIn("secret", json.dumps(denied))
        self.assertNotIn("job-19", json.dumps(denied))
        target.unlink()
        self.sync()
        self.assertEqual(denied, self.compare("current", extra=extra, code=1))

    def test_explicit_negative_only(self):
        self.assertEqual(self.compare("control")["outcome"], "refuted")
        self.assertIsNone(self.compare("missing", code=1)["outcome"])
        self.assertIsNone(self.compare("current", "copies", code=1)["outcome"])
        self.assertEqual(self.compare("stale", "current", "other", "copies")["outcome"],
                         "supported")

    def test_timeout_does_not_contradict_a_measurement(self):
        path = self.sources / "control.md"
        text = path.read_text()
        path.write_text(text.replace("single_save", "timeout"))
        self.sync()
        answer = self.compare("current", "control")
        self.assertEqual(answer["outcome"], "supported")
        self.assertEqual(answer["citation"]["note"], "sources/current.md")
        self.assertEqual(answer["reads"], 2)
        path.write_text(text.replace("single_save", "unknown label"))
        self.sync()
        self.assertIsNone(self.compare("current", "control", code=1)["outcome"])

    def test_open_reasons_and_disagreeing_report(self):
        self.assertEqual(self.compare("stale", "other")["reason"], "different conditions, stale")
        path = self.sources / "copies.md"
        path.write_text(path.read_text().replace("duplicate_save", "single_save", 1))
        self.sync()
        self.assertIsNone(self.compare("stale", "copies", "current", code=1)["outcome"])

    def test_other_registered_questions_without_retries(self):
        sample = json.loads((EXPLORE / "sample.json").read_text())
        sample["policy"].update(minutes=17, per_topic=2)
        self.report = subprocess.check_output(
            [sys.executable, "-IB", EXPLORE / "explore.py"], env=self.env,
            input=json.dumps(sample).encode(), cwd=self.root)
        option = next(iter(json.loads(self.allowed.read_text()).values()))["count"]
        self.allowed = self.root / "allowed.json"
        source = self.sources / "measurement.md"
        row = json.loads((self.sources / "current.md").read_text().splitlines()[2])
        for test, point, readings in [("restart", "after restart", ["missing_save", "present_save"]),
                                      ("rename", "after sync", ["stale_hit", "no_hit"])]:
            request = next(c["request"] for c in json.loads(self.report)["candidates"]
                           if c["request"]["test_id"] == test)
            option.update(operation=test, predict=dict(zip(request["hypotheses"], readings)))
            option["premises"].update(retry_policy="none", measurement_point=point)
            self.allowed.write_text(json.dumps({request["id"]: {"count": option}}))
            row.update(test=test, claim=request["question"], operation=test, retry_policy="none",
                       measurement_point=point, result=readings[0])
            source.write_text("# Executions\n\n" + json.dumps(row) + "\n")
            self.sync()
            self.assertEqual(self.compare("measurement", test=test)["outcome"], "supported")

    def test_all_reads_count_even_when_they_cost_more(self):
        answer = self.compare("current", "other", price=3)
        self.assertEqual(answer["outcome"], "supported")
        self.assertEqual(answer["cost"], dict(per_read=3, reads=6, trial=5, cheaper=False))
        self.assertNotEqual(answer["recommendation"], "reuse")
        self.assertFalse(self.compare("current", price=5)["cost"]["cheaper"])

    def test_no_majority_and_no_conflicting_copies(self):
        target = self.sources / "repeat.md"
        shutil.copy(self.sources / "current.md", target)
        self.sync()
        report = self.compare("repeat", "current", "control")
        self.assertEqual(report["reason"], "conflicting measurements")
        self.assertEqual([m["receipts"] for m in report["measurements"]], [2, 1])
        target.write_text(target.read_text().replace("duplicate_save", "single_save"))
        self.sync()
        self.assertIsNone(self.compare("repeat", "current", code=1)["outcome"])

    def test_unmeasured_and_unsupported_results(self):
        path = self.sources / "current.md"
        text = path.read_text()
        for replaced, code in [(text.replace("duplicate_save", "timeout"), 0),
                               (text.replace("2026-03-20", "9999-01-01"), 1),
                               (text.replace("2026-03-20/", ""), 1),
                               (text + "malformed\n", 1),
                               (text + "\n" * 2001, 1),
                               ("# Executions\n", 0)]:
            with self.subTest(code=code):
                path.write_text(replaced)
                self.sync()
                report = self.compare("current", code=code)
                self.assertTrue(report["trial_eligible"])
                self.assertIsNone(report["outcome"])

    def test_incomplete_scope_or_missing_pages_cannot_hide_a_conflict(self):
        path = self.sources / "control.md"
        text = path.read_text()
        for replaced in [text.replace(',"population=single writer"', ''),
                         text.replace('"client=v1",', ''),
                         text.replace('"client=v1"', '"population=other"'),
                         text + "\n" * 2001,
                         text + (text.splitlines()[2] + "\n") * 127]:
            path.write_text(replaced)
            self.sync()
            answer = self.compare("current", "control", code=1)
            self.assertIsNone(answer["outcome"])
            self.assertTrue(answer["trial_eligible"])

    def test_option_binds_every_control_and_both_predictions(self):
        self.allowed = self.root / "allowed.json"
        data = json.loads((FIXTURES / "allowed.json").read_text())
        option = next(iter(data.values()))["count"]
        for fields, keys in [(option["premises"], list(option["premises"])),
                             (option["replace"], list(option["replace"])),
                             (option, ["operation"])]:
            for key in keys:
                with self.subTest(key=key), patch.dict(fields, {key: "other"}):
                    self.allowed.write_text(json.dumps(data))
                    self.assertEqual(self.compare("current")["reason"], "different conditions")
        option["predict"] = dict.fromkeys(option["predict"], "duplicate_save")
        self.allowed.write_text(json.dumps(data))
        self.compare("current", code=2)

    def test_limits_and_incomplete_proposals(self):
        self.compare("current", price=-1, code=2)
        self.compare(*map(str, range(9)), code=2)
        data = json.loads(self.report)
        request = data["candidates"][0]["request"]
        request["evidence_refs"].append("extra")
        self.report = json.dumps(data).encode()
        self.compare("current", code=2)
        data["candidates"].pop(0)
        self.report = json.dumps(data).encode()
        self.assertEqual(self.compare("current", code=1)["reads"], 0)
        self.report = b'{"coverage":"incomplete"}'
        self.assertEqual(self.compare("current", code=1)["reads"], 0)
        self.report = b'{"coverage":"complete","coverage":"incomplete"}'
        self.compare("current", code=2)


if __name__ == "__main__":
    unittest.main()
