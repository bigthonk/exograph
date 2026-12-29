"""Check the relay disagreement before and after a withdrawal and a new run."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import audit
import relay
from test_audit import HERE, PUBLIC, RUNS, Reader

HISTORY = ("org", "sources/history.md")
CASES = json.loads((HERE / "eval/withdrawals.json").read_text())
LEFT, RIGHT = CASES["tips"]


class Support(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.history = (HERE / "eval/history.md").read_text()
        self.reader.notes[HISTORY] = self.history

    def compare(self, day="2026-03-04", left=LEFT, right=RIGHT):
        return audit.compare(self.reader, (*PUBLIC, left), (*PUBLIC, right),
                             [PUBLIC], [], [RUNS], day, HISTORY)

    def assert_unknown(self, result):
        self.assertEqual(result["status"], "partial")
        support = result["support"]
        self.assertEqual(support["status"], "unknown")
        self.assertTrue(support["gap"])
        for side in ("left", "right"):
            self.assertIsNone(support[side])

    def assert_source(self, entry):
        loc = entry["loc"]
        text = self.reader.notes[loc["vault"], loc["note"]]
        self.assertEqual(loc["checksum"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
        start, end = loc["lines"]
        self.assertEqual(start, end)
        self.assertEqual(json.loads(text.splitlines()[start - 1]),
                         {k: v for k, v in entry.items() if k not in ("loc", "receipt")})

    def test_both_boundaries(self):
        for index, case in enumerate(CASES["cases"]):
            with self.subTest(day=case["day"]):
                result = self.compare(case["day"])
                self.assertEqual(result["last_common"]["id"], "cautious")
                support = result["support"]
                self.assertEqual(support["status"], case["status"])
                self.assertEqual(support["as_of"], case["day"])
                self.assertEqual(support["premise"], result["left"]["path"][1])
                self.assertEqual(support["premise"]["id"], "bench")
                self.assertEqual(support["premise_active"], index == 0)
                self.assertEqual(support["withdrawn_runs"], ["job-8"] if index else [])
                self.assertEqual(support["shared_runs"], [] if index else ["job-8"])
                self.assertEqual(len(support["observations"]), max(0, index - 1))
                self.assertEqual(len(support["withdrawals"]), int(index > 0))
                self.assert_source(support["coverage"])
                for event in support["withdrawals"] + support["observations"]:
                    self.assert_source(event)
                    if "receipt" in event:
                        receipt = event["receipt"]
                        self.assertEqual(event["run"], receipt["record"]["run"])
                        self.assert_source(dict(receipt["record"], loc=receipt["loc"]))
                for side in ("left", "right"):
                    self.assertEqual(support[side]["independent_runs"], case[side])
        self.assertEqual(support["right"]["status"], "unsupported")
        self.assertEqual(self.compare(left=RIGHT, right=LEFT)["support"]["right"], support["left"])

    def test_branch_measurement_survives_and_copies_do_not_multiply_it(self):
        lines = self.reader.notes[PUBLIC].splitlines()
        for i, line in enumerate(lines):
            if line.startswith("{") and json.loads(line)["id"] == LEFT:
                lines[i] = json.dumps(dict(json.loads(line), run="job-11",
                                           text="The lab probe confirmed the trip."))
        self.reader.notes[PUBLIC] = "\n".join(lines)
        for day in ("2026-03-02", "2026-03-04"):
            support = self.compare(day)["support"]
            self.assertEqual(support["left"]["independent_runs"], ["job-11"])
            self.assertEqual(support["right"]["status"], "unsupported")

    def test_revoke_fresh_run_and_contested_support(self):
        def append(event):
            self.reader.notes[HISTORY] = (self.history.replace('"events":3', '"events":4')
                                          + json.dumps(event) + "\n")

        append(dict(on="2026-03-04", withdraw="job-11", reason="Probe disconnected."))
        self.assertEqual(self.compare()["support"]["status"], "unsupported")
        append(dict(on="2026-03-04", report=[*PUBLIC, RIGHT], run="job-11", text="Copied."))
        support = self.compare()["support"]
        self.assertEqual(support["status"], "disputed")
        self.assertEqual(support["shared_runs"], ["job-11"])
        for side in ("left", "right"):
            self.assertEqual(support[side]["independent_runs"], [])
        self.reader.notes[RUNS] += self.reader.notes[RUNS].splitlines()[-1].replace(
            "job-11", "job-12") + "\n"
        append(dict(on="2026-03-05", report=[*PUBLIC, RIGHT], run="job-12", text="Second rig."))
        support = self.compare("2026-03-05")["support"]
        self.assertEqual(support["status"], "disputed")
        self.assertEqual(support["right"]["independent_runs"], ["job-12"])

    def test_unresolved_is_not_a_negative(self):
        for name in ("missing", "loop-a", "notice", "brief"):
            self.assert_unknown(self.compare(right=name))
        runs = self.reader.notes[RUNS]
        for text in (runs.replace("job-11", "unknown"), runs.replace("job-9", "job-11")):
            self.reader.notes[RUNS] = text
            self.assertEqual(self.compare("2026-03-03")["support"]["status"], "unsupported")
            result = self.compare()
            self.assert_unknown(result)
            self.assert_source(result["support"]["withdrawals"][0])
        self.reader.notes[RUNS] = runs.replace('"result":"pass"', '"result":"fail"')
        self.assertEqual(self.compare()["support"]["status"], "unsupported")
        self.assertEqual(self.compare("2026-03-01")["support"]["status"], "unsupported")

    def test_unmeasured_premise_and_correction(self):
        history = self.history.replace('"lab"', '"bulletin"').replace('"alarm"', '"dissent"')
        history = history.replace('"bench"', '"guess"')
        self.reader.notes[HISTORY] = history
        for day, expected in [("01", "disputed"), ("02", "unsupported")]:
            result = self.compare("2026-03-" + day, "bulletin", "dissent")
            self.assertEqual(result["support"]["status"], expected)
            self.assertEqual(result["right"]["path"][-2]["change"], "correction")

    def test_run_withdrawal_applies_to_every_copy(self):
        self.reader.notes[HISTORY] = self.history.replace(
            '"withdraw":["org","sources/reports.md","bench"]', '"withdraw":"job-8"')
        support = self.compare("2026-03-03")["support"]
        self.assertFalse(support["premise_active"])
        self.assertEqual(support["status"], "unsupported")
        self.assertEqual(support["withdrawn_runs"], ["job-8"])

    def test_history_coverage(self):
        last = self.compare("2026-03-05")["support"]
        self.assertEqual(last["left"]["independent_runs"], ["job-11"])
        for day in ("2026-02-28", "2026-03-06"):
            self.assert_unknown(self.compare(day))
        for text in (self.history.replace("03-02", "02-30"), self.history.replace("03-02", "03-06"),
                     self.history.replace('"bench"', '"alarm"'), self.history.replace("org", "team"),
                     self.history.replace('"report":["org"', '"report":["other"'),
                     self.history.replace('"reason":', '"reason":"x","reason":'),
                     self.history.replace('"events":3', '"events":2'),
                     self.history.replace('"job-8"', '"unknown"'), self.history + "bad"):
            self.reader.notes[HISTORY] = text
            self.assert_unknown(self.compare())
        self.reader.notes[HISTORY] = self.history
        for damage in (dict(cut=True), dict(truncated=True, next=[3, 4]), dict(loc={})):
            self.reader.changes[HISTORY] = damage
            self.assert_unknown(self.compare())
        del self.reader.notes[HISTORY]
        result = self.compare()
        self.assert_unknown(result)
        self.assertNotIn("private diagnostic", json.dumps(result))

    def test_withdrawals_must_name_a_run_already_cited_in_the_log(self):
        for day, run in (("05", "missing"), ("03", "job-11")):
            withdrawal = dict(on="2026-03-" + day, withdraw=run, reason="Calibration error.")
            self.reader.notes[HISTORY] = (self.history.replace('"events":3', '"events":4')
                                          + json.dumps(withdrawal) + "\n")
            self.assert_unknown(self.compare("2026-03-01"))
            self.assert_unknown(self.compare())

    def test_demo_requires_a_pair_before_sync(self):
        proc = subprocess.run([sys.executable, "-B", HERE / "relay.py", "--binary", "unused",
                               "--as-of", "2026-03-01"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--as-of requires --compare", proc.stderr)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class PortableHistory(unittest.TestCase):
    def test_replay_and_hidden_history(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            relay.seed(binary, root, env)

            def run(actor, day, expected, private=False):
                cmd = relay.command(binary, root, actor, LEFT, RIGHT, day)
                if private:
                    cmd[cmd.index("--history") + 1] = "person/alex"
                proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                return proc.stdout

            def rebuild():
                shutil.rmtree(root / "index")
                relay.sync(binary, root, env)

            for case in CASES["cases"]:
                data = json.loads(run("person:alex", case["day"], 0))
                self.assertEqual(data["support"]["status"], case["status"])
            run("person:alex", "2026-02-30", 2)
            hidden = root / "vaults/person/alex/sources/history.md"
            (root / "vaults/org/sources/history.md").rename(hidden)
            rebuild()
            day = "2026-03-04"
            allowed = run("person:alex", day, 0, True)
            denied = run("person:bob", day, 1, True)
            self.assertIn("The chamber logged", allowed)
            self.assertNotIn("The chamber logged", denied)
            self.assertEqual(json.loads(denied)["support"]["status"], "unknown")
            rebuild()
            self.assertEqual(allowed, run("person:alex", day, 0, True))
            self.assertEqual(denied, run("person:bob", day, 1, True))
            hidden.unlink()
            rebuild()
            self.assertEqual(denied, run("person:bob", day, 1, True))
