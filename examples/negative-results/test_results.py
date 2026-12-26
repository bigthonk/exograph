"""Fresh local processes and a disposable schema-2 root for every test."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import results

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
SOURCE = "sources/bench.md"
PROPOSAL = {
    "hypothesis": "Caching tiles cuts median latency by 20%",
    "model": "Finch 1.0",
    "conditions": {"cache": "cold", "dataset": "quay-v1"},
    "sample": 50,
    "minimum": 40,
    "sources": [SOURCE],
}
RUN = dict(PROPOSAL, outcome="refuted", result="98 ms versus 100 ms baseline")


class Convention(unittest.TestCase):
    def test_duplicate_fields_never_choose_an_outcome(self):
        with self.assertRaises(results.Stop):
            json.loads('{"outcome":"failed","outcome":"refuted"}',
                       object_pairs_hook=results.unique)

    def test_superseded_experiments_are_history(self):
        old = dict(category=results.CATEGORY, superseded_by=[{"line_id": "a" * 12}])
        answer = results.lookup(None, "org", {"lines": [old]}, PROPOSAL)
        self.assertEqual(answer["status"], "unknown")

    def test_unavailable_evidence_cannot_be_saved(self):
        with self.assertRaises(results.Stop):
            results.validate(dict(RUN, sources=["other.md"]), capture=True)
        with self.assertRaises(results.Stop):
            results.validate(dict(RUN, sources=[SOURCE, SOURCE]), capture=True)


class Handoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "root"
        self.vault = self.root / "vaults/team/maps"
        self.source = self.vault / SOURCE
        self.source.parent.mkdir(parents=True)
        self.source.write_text("# Bench\n\n50 trials. Median 98 ms versus 100 ms.\n")
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "fernway"\n'
            '[people.jonas]\nteams = ["maps"]\n'
            '[people.tomas]\nteams = ["maps"]\n[people.lee]\n'
        )
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home),
                    "EXOGRAPH_BINARY": BINARY}
        self.sync()

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL)

    def call(self, action, data, *extra, person="jonas", vault="team/maps", error=False):
        cmd = [sys.executable, HERE / "results.py", action, "--root", self.root,
               "--as", "person:" + person, "--vault", vault, *extra]
        result = subprocess.run(cmd, input=json.dumps(data), text=True, env=self.env,
                                capture_output=True, timeout=30)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def save(self, data):
        preview = self.call("preview", data)
        return self.call("save", data, "--confirm", preview["confirmation"])

    def lookup(self, **changes):
        return self.call("lookup", dict(PROPOSAL, **changes), person="tomas")

    def test_continuity_crash(self):
        # eval/continuity, targeted question 3, after the second week.
        story = json.loads((HERE.parents[1] / "eval/continuity/timeline-v1.json").read_text())
        refs = []
        for item in story["windows"][1]["sources"]:
            if item["title"].startswith("Crash "):
                path = self.vault / item["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# " + item["title"] + "\n\n" + "\n".join(item["messages"]))
                refs.append(item["path"])
        self.sync()
        question = dict(hypothesis="The tile store causes the crash", model="old phone",
                        conditions={"tile store": "off"}, sources=refs, sample=1, minimum=2)
        self.assertEqual(self.lookup(**question)["status"], "unknown")
        self.save(dict(question, outcome="inconclusive",
                       result="One phone still crashed. Cause disputed."))
        answer = self.lookup(**question)["runs"][0]
        self.assertEqual(answer["assessment"], "open")
        self.assertEqual(answer["run"]["outcome"], "inconclusive")
        self.assertIn("disputed", answer["run"]["result"])
        self.assertEqual(set(answer["run"]["sources"]), set(refs))
        self.assertEqual(len(refs), 2)

    def test_repeat_and_changed_premises(self):
        self.assertEqual(self.lookup()["status"], "unknown")
        saved = self.save(RUN)
        before = self.lookup()
        exact = before["runs"][0]
        self.assertEqual(exact["assessment"], "previously refuted under these premises")
        self.assertEqual(exact["line_id"], saved["line_id"])
        self.assertEqual(exact["actor"], "person:jonas")
        self.assertEqual(exact["run"]["result"], RUN["result"])
        self.assertFalse(exact["changed"])
        self.assertEqual(self.lookup(hypothesis="Caching cuts cost")["status"], "unknown")
        for change, field in [
            ({"model": "Finch 1.1"}, "model"),
            ({"sample": 5}, "sample"),
            ({"minimum": 60}, "minimum"),
            ({"conditions": {"cache": "warm", "dataset": "quay-v1"}}, "conditions.cache"),
            ({"conditions": {"dataset": "quay-v1"}}, "conditions.cache"),
        ]:
            answer = self.lookup(**change)["runs"][0]
            self.assertEqual(answer["assessment"], "new question")
            self.assertEqual(list(answer["changed"]), [field])
            self.assertIn("conditions.dataset", answer["matched"])
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(before, self.lookup())

    def test_changed_source_list_and_quoted_tokens(self):
        result = "Run #1 (cold) recorded [[a]], #hunch, @effective and code:// as data"
        self.save(dict(RUN, result=result))
        extra = "sources/second.md"
        (self.vault / extra).write_text("# Second\n\nRepeat on a different set.\n")
        self.sync()
        row = self.lookup(sources=[extra, SOURCE])["runs"][0]
        self.assertEqual(row["run"]["result"], result)
        self.assertEqual(row["assessment"], "new question")
        self.assertEqual(list(row["changed"]), [extra])
        self.assertIn(SOURCE, row["matched"])
        self.save(dict(RUN, sources=[SOURCE, extra]))
        reordered = self.lookup(sources=[extra, SOURCE])["runs"][-1]
        self.assertFalse(reordered["changed"])
        self.assertEqual(reordered["assessment"], "previously refuted under these premises")

    def test_missing_executable(self):
        self.env["EXOGRAPH_BINARY"] = str(self.home / "missing")
        message = self.call("lookup", PROPOSAL, error=True)
        self.assertIn("EXOGRAPH_BINARY", message)
        self.assertNotIn(".exograph-dev.json", message)

    def test_failed_and_small_sample(self):
        self.save(dict(RUN, outcome="failed", sample=0, result="Harness timed out"))
        self.save(dict(RUN, outcome="inconclusive", sample=4, result="Four trials only"))
        self.save(dict(RUN, outcome="failed", result="Final validation failed"))
        self.assertEqual(self.lookup()["runs"][-1]["assessment"], "open")
        for sample, outcome in [(0, "failed"), (4, "inconclusive")]:
            answer = self.lookup(sample=sample)
            self.assertFalse(answer["sufficient_sample"])
            row = next(r for r in answer["runs"]
                       if r["run"]["outcome"] == outcome)
            self.assertEqual(row["assessment"], "open")
            self.assertFalse(row["changed"])
        self.call("preview", dict(RUN, sample=4), error=True)

    def test_confirmation_and_visibility(self):
        token = self.call("preview", RUN)["confirmation"]
        self.call("save", RUN, error=True)
        for data, who, key in [(RUN, "jonas", "yes"), (RUN, "tomas", token),
                               (dict(RUN, result="Edited"), "jonas", token)]:
            self.call("save", data, "--confirm", key, person=who, error=True)
        self.assertEqual(list(self.vault.rglob("*.md")), [self.source])
        self.call("save", RUN, "--confirm", token)
        self.call("save", RUN, "--confirm", token, error=True)
        self.assertEqual(len(self.lookup()["runs"]), 1)
        hidden = self.call("lookup", PROPOSAL, person="lee")
        missing = self.call("lookup", PROPOSAL, person="lee", vault="team/absent")
        self.assertEqual(hidden, missing)
        self.assertEqual(hidden["status"], "unknown")
        self.assertNotIn(RUN["result"], json.dumps(hidden))
        self.call("preview", RUN, person="lee", error=True)

    def test_source_revision_and_absence(self):
        self.save(RUN)
        token = self.call("preview", RUN)["confirmation"]
        self.source.write_text("# Bench\n\nCorrected calibration.\n")
        self.sync()
        self.call("save", RUN, "--confirm", token, error=True)
        revised = self.lookup()["runs"][0]
        self.assertEqual(revised["assessment"], "new question")
        self.assertIn(SOURCE, revised["changed"])
        self.save(dict(RUN, outcome="inconclusive", result="Calibration uncertain"))
        self.assertEqual([r["assessment"] for r in self.lookup()["runs"]],
                         ["new question", "open"])
        self.source.unlink()
        self.sync()
        for row in self.lookup()["runs"]:
            self.assertEqual(row["assessment"], "unknown")
        self.call("preview", RUN, error=True)

    def test_invalid_input(self):
        for bad in [dict(sources=[]), dict(sources=["sources/../other.md"]),
                    dict(conditions={}), dict(result=" "), dict(outcome="negative"),
                    dict(minimum=0), dict(sample=True), dict(version="unexpected")]:
            self.call("preview", dict(RUN, **bad), error=True)


if __name__ == "__main__":
    unittest.main()
