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
CALIBRATION = "sources/calibration.md"


class Convention(unittest.TestCase):
    def test_authority_requires_a_recorded_person_acting_alone(self):
        actor = "person:jonas"
        author = dict(actor=actor, chain=[actor], origin="record", kind="human")
        self.assertEqual(results.author_of_record(dict(author=author, write_id="recorded")), actor)
        self.assertIsNone(results.author_of_record(dict(author=author)))
        for edit in [dict(origin="implicit"), dict(kind="ai"), dict(chain=[actor, "agent:scout"]),
                     dict(actor="agent:scout", chain=["agent:scout"])]:
            line = dict(author=dict(author, **edit), write_id="recorded")
            self.assertIsNone(results.author_of_record(line))

    def test_duplicate_fields_never_choose_an_outcome(self):
        with self.assertRaises(results.Stop):
            json.loads('{"outcome":"failed","outcome":"refuted"}',
                       object_pairs_hook=results.unique)

    def test_superseded_experiments_are_history(self):
        old = dict(category=results.CATEGORY, superseded_by=[{"line_id": "a" * 12}])
        answer = results.lookup(None, "org", {"lines": [old]}, PROPOSAL)
        self.assertEqual(answer["status"], "unknown")

    def test_only_current_measurements_count_toward_target_uniqueness(self):
        current = dict(category=results.CATEGORY, loc={"line_id": "a" * 12})
        historical = dict(current, superseded_by=[{"line_id": "b" * 12}])
        self.assertIs(results.target([historical, current], "a" * 12), current)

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

    def save(self, data, person="jonas"):
        preview = self.call("preview", data, person=person)
        return self.call("save", data, "--confirm", preview["confirmation"], person=person)

    def withdrawal(self, saved):
        (self.vault / CALIBRATION).write_text("# Calibration\n\nClock stopped on rig A.\n")
        self.sync()
        return dict(line_id=saved["line_id"], verdict="withdraw",
                    reason="Rig A clock stopped", sources=[CALIBRATION])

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

        # A second investigator challenges the measurement, without settling it.
        objection = dict(line_id=answer["line_id"], verdict="withdraw",
                         reason="One phone cannot isolate the cause", sources=refs)
        self.save(objection, person="tomas")
        self.assertEqual(self.lookup(**question)["runs"][0]["assessment"], "disputed")

    def test_withdraw_one_measurement_and_retry(self):
        first = self.save(RUN)
        second = self.save(dict(RUN, result="Rig B measured 99 ms"))
        correction = self.withdrawal(first)
        before = self.lookup()
        preview = self.call("preview", correction)
        self.assertEqual(self.lookup(), before)
        self.assertEqual(preview["run"], RUN)
        observation, = preview["note_append"]["observations"]
        self.assertEqual(observation["category"], "contradiction")
        self.assertIn(f"[[{results.NOTE}#^{first['line_id']}]]", observation["text"])
        self.assertEqual(observation["sources"], [{"title": CALIBRATION}])
        token = preview["confirmation"]
        for edit in (dict(line_id=second["line_id"]), dict(reason="Other"), dict(verdict="uphold")):
            self.call("save", dict(correction, **edit), "--confirm", token, error=True)
        self.call("save", correction, "--confirm", token, person="tomas", error=True)
        receipt = self.call("save", correction, "--confirm", token)
        self.call("save", correction, "--confirm", token, error=True)
        self.assertIn(receipt["line_id"], self.call("preview", correction, error=True))
        after = self.lookup()
        a, b = after["runs"]
        self.assertEqual(a["assessment"], "invalidated")
        self.assertEqual(a["run"], RUN)
        self.assertEqual(a["line_id"], first["line_id"])
        review, = a["corrections"]
        self.assertEqual(review["line_id"], receipt["line_id"])
        self.assertEqual(review["actor"], "person:jonas")
        self.assertEqual(review["reason"], correction["reason"])
        self.assertEqual(review["sources"], [CALIBRATION])
        self.assertEqual(b, before["runs"][1])
        self.assertEqual(b["assessment"], "previously refuted under these premises")
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(after, self.lookup())

    def test_conflicting_corrections_never_choose_the_last_writer(self):
        for order in [("withdraw", "uphold"), ("uphold", "withdraw")]:
            saved = self.save(dict(RUN, result="Trial " + order[0]))
            correction = self.withdrawal(saved)
            for verdict in order:
                reason = "Clock checked out" if verdict == "uphold" else correction["reason"]
                self.save(dict(correction, verdict=verdict, reason=reason))
            row = self.lookup()["runs"][-1]
            self.assertEqual(row["assessment"], "disputed")
            self.assertEqual([r["verdict"] for r in row["corrections"]], list(order))

    def test_only_the_original_writer_can_withdraw_a_failure(self):
        failed = dict(RUN, outcome="failed", sample=0, result="Timeout on rig A")
        saved = self.save(failed)
        self.save(dict(failed, result="Timeout on rig B"))
        correction = self.withdrawal(saved)
        self.save(correction, person="tomas")
        a, b = self.lookup(sample=0)["runs"]
        self.assertEqual(a["assessment"], "disputed")
        self.assertFalse(a["corrections"][0]["by_original_writer"])
        self.assertEqual(b["assessment"], "open")
        self.save(correction)
        a, other = self.lookup(sample=0)["runs"]
        self.assertEqual(a["assessment"], "invalidated")
        self.assertTrue(a["corrections"][1]["by_original_writer"])
        self.assertEqual(other, b)

    def test_an_unlogged_copy_cannot_block_the_writers_correction(self):
        correction = self.withdrawal(self.save(RUN))
        observation, = self.call("preview", correction)["note_append"]["observations"]
        note = self.vault / results.NOTE
        text = note.read_text()
        # Copy the author's stamp without a corresponding write log entry.
        run, = [s for s in text.splitlines() if s.startswith("- [experiment-v1]")]
        stamp = run.split(" #stated ", 1)[1].replace(SOURCE, CALIBRATION)
        copy = f"- [contradiction] {observation['text']} #stated {stamp}"
        note.write_text(text.replace(run, run + "\n" + copy))
        self.sync()
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "disputed")
        self.save(correction)
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "invalidated")
        self.assertIn("already recorded", self.call("preview", correction, error=True))

    def test_superseded_correction_and_target(self):
        run = self.save(RUN)
        correction = self.withdrawal(run)
        review = self.save(correction)
        note = self.vault / results.NOTE

        def supersede(receipt):
            pointer = f"[[{results.NOTE}#^{receipt['line_id']}]]"
            with note.open("a") as f:
                f.write(f"- [supersedes] Recheck {pointer} #stated src:[[{SOURCE}]]\n")
            self.sync()

        supersede(review)
        row, = self.lookup()["runs"]
        self.assertEqual(row["assessment"], "previously refuted under these premises")
        self.assertFalse(row["corrections"][0]["verified"])
        self.assertTrue(row["corrections"][0]["superseded"])
        reissued = self.save(correction)
        self.assertNotEqual(reissued["line_id"], review["line_id"])
        row, = self.lookup()["runs"]
        self.assertEqual(row["assessment"], "invalidated")
        self.assertEqual([c["superseded"] for c in row["corrections"]], [True, False])
        self.assertIn(reissued["line_id"], self.call("preview", correction, error=True))
        supersede(reissued)
        self.save(correction, person="tomas")
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "disputed")
        self.save(dict(correction, reason="Clock still stopped on recheck"))
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "invalidated")
        supersede(run)
        self.assertEqual(self.lookup()["status"], "unknown")
        message = self.call("preview", dict(correction, reason="New evidence"), error=True)
        self.assertIn("one current measurement", message)

    def test_correction_evidence_and_visibility(self):
        correction = self.withdrawal(self.save(RUN))
        token = self.call("preview", correction)["confirmation"]
        report = self.vault / CALIBRATION
        evidence = "# Calibration\n\nClock stopped twice on rig A.\n"
        report.write_text(evidence)
        self.sync()
        self.call("save", correction, "--confirm", token, error=True)
        original = self.save(correction)
        hidden = self.call("lookup", PROPOSAL, person="lee")
        self.assertEqual(hidden, self.call("lookup", PROPOSAL, person="lee", vault="team/absent"))
        self.assertNotIn(correction["reason"], json.dumps(hidden))
        self.call("preview", correction, person="lee", error=True)
        report.write_text("# Calibration\n\nRevised.\n")
        self.sync()
        stale, = self.lookup()["runs"]
        self.assertEqual(stale["assessment"], "unknown")
        review, = stale["corrections"]
        self.assertEqual(review["line_id"], original["line_id"])
        self.assertEqual(review["actor"], "person:jonas")
        self.assertEqual(review["reason"], correction["reason"])
        self.assertFalse(review["verified"])
        preview = self.call("preview", correction)
        self.assertEqual(self.lookup()["runs"], [stale])
        refreshed = self.call("save", correction, "--confirm", preview["confirmation"])
        row, = self.lookup()["runs"]
        self.assertEqual(row["assessment"], "invalidated")
        old, new = row["corrections"]
        self.assertEqual(old, dict(review, superseded=True))
        self.assertEqual(new["line_id"], refreshed["line_id"])
        self.assertTrue(new["verified"])
        self.assertNotEqual(new["revisions"], old["revisions"])
        _, replacement = preview["note_append"]["observations"]
        self.assertEqual(replacement["category"], "supersedes")
        self.assertIn(f"[[{results.NOTE}#^{original['line_id']}]]", replacement["text"])
        self.assertIn(refreshed["line_id"], self.call("preview", correction, error=True))
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.lookup()["runs"], [row])
        private = self.root / "vaults/person/jonas" / CALIBRATION
        private.parent.mkdir(parents=True, exist_ok=True)
        report.rename(private)
        self.sync()
        self.call("preview", correction, error=True)
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "unknown")
        self.assertEqual(self.call("lookup", PROPOSAL)["runs"][0]["assessment"], "unknown")

    def test_refresh_cannot_replace_another_writer_or_opposing_verdict(self):
        correction = self.withdrawal(self.save(RUN))
        opposition = dict(correction, verdict="uphold", reason="Clock checked out")
        self.save(correction)
        self.save(opposition)
        (self.vault / CALIBRATION).write_text("# Calibration\n\nUpdated timing report.\n")
        self.sync()
        self.save(correction, person="tomas")
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "unknown")
        self.save(correction)
        row, = self.lookup()["runs"]
        self.assertEqual(row["assessment"], "unknown")
        self.assertEqual([c["superseded"] for c in row["corrections"]], [True, False, False, False])
        self.save(opposition)
        self.assertEqual(self.lookup()["runs"][0]["assessment"], "disputed")

    def test_correction_requires_one_exact_run(self):
        saved = self.save(RUN)
        correction = self.withdrawal(saved)
        for edit in [dict(line_id="a" * 12), dict(line_id=[]), dict(reason=" "),
                     dict(verdict="delete"), dict(sources=[]), dict(actor="person:jonas")]:
            self.call("preview", dict(correction, **edit), error=True)
        receipt = self.save(correction)
        self.call("preview", dict(correction, line_id=receipt["line_id"]), error=True)
        # Duplicate the exact bytes, even if the test crosses a day boundary.
        note = self.vault / results.NOTE
        text = note.read_text()
        original, = [s for s in text.splitlines(keepends=True) if s.startswith("- [experiment-v1]")]
        note.write_text(text.replace(original, original * 2))
        self.sync()
        self.call("preview", dict(correction, reason="Both?"), error=True)
        self.assertEqual([r["assessment"] for r in self.lookup()["runs"]], ["unknown"] * 2)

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
