"""Can a fresh reader distinguish landing from resolution of the receipt objection?"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review  # noqa: E402

FIXTURES = HERE / "eval"
PULL = "https://example.test/juniper/relay/pull/14"
CLAIM = "receipt-survives-restart"
REV = "b" * 40
CASES = [
    ("stale", REV, "outstanding", [4, 5]),
    ("cleared", REV, "repaired", [4, 5, 6]),
    ("superseded", "c" * 40, "outstanding", [4, 5, 6]),
    ("merge", REV, "unknown", []),
]


def records(name):
    text = (FIXTURES / (name + ".md")).read_text()
    return [json.loads(line) for line in text.splitlines()[2:]]


class Resolution(unittest.TestCase):
    def setUp(self):
        self.rows = records("cleared")
        self.pull, self.objection, self.repair, self.clear, self.check = self.rows
        self.changes = {}

    def call(self, tool, args):
        self.assertEqual(tool, "read")
        self.assertEqual(args, dict(vault="org", note="sources/pr.md", max_lines=2000))
        text = "# Review evidence\n\n" + "\n".join(map(json.dumps, self.rows))
        loc = dict(vault="org", note="sources/pr.md",
                   checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
        body = dict(loc=loc, text=text, truncated=False)
        body.update(self.changes)
        return True, body, 0

    def ask(self, pull=PULL, claim=CLAIM, revision=REV):
        return review.inspect(self, ("org", "sources/pr.md"), pull, claim, revision)

    def test_replay_without_binary(self):
        for name, revision, expected, lines in CASES:
            with self.subTest(name=name):
                self.rows = records(name)
                report = self.ask(revision=revision)
                self.assertEqual(report["status"], expected)
                self.assertEqual(report["complete"], name != "merge")
                if lines:
                    item, = report["objections"]
                    self.assertEqual([r["loc"]["lines"][0] for r in item["history"]], lines)
                if name == "superseded":
                    for event in item["history"][1:]:
                        self.assertEqual(event["ignored"], "different revision")
                if name == "stale":
                    self.assertEqual(item["reason"], "repair awaits independent review")

    def test_bad_selection_is_an_invocation_error_before_connecting(self):
        with tempfile.TemporaryDirectory() as home:
            for key, value in [("pull", "#14"), ("claim", ""), ("revision", "bbbbbbb"),
                               ("revision", REV.upper())]:
                selection = dict(pull=PULL, claim=CLAIM, revision=REV)
                selection[key] = value
                args = [s for k, v in selection.items() for s in ("--" + k, v)]
                proc = subprocess.run(
                    [sys.executable, "-IB", HERE / "review.py", "--binary", "missing",
                     "--root", home, "--as", "person:ines", "--source", "org",
                     "sources/pr.md", *args], env={"HOME": home}, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("--" + key, proc.stderr)
                self.assertEqual(proc.stdout, "")

    def add(self, template, number, **changes):
        row = dict(template, id=number, submitted_at=f"2026-03-04T11:{number-100:02d}:00Z")
        row.update(changes)
        self.rows.append(row)
        self.pull["review_ids"].append(number)
        return row

    def test_selection_and_record_scope(self):
        other = PULL.replace("relay", "fork")
        for args in [dict(pull=other), dict(claim="other"), dict(revision="d" * 40)]:
            self.assertEqual(self.ask(**args)["status"], "unknown")
        for index in (2, 3):
            saved = self.rows[index]
            for change in [dict(scope="exchange:send"), dict(claim="other"),
                           dict(commit_id="a" * 40)]:
                self.rows[index] = dict(saved, **change)
                self.assertEqual(self.ask()["status"], "outstanding")
            self.rows[index] = dict(saved, pull=other)
            self.assertEqual(self.ask()["status"], "unknown")
            self.rows[index] = saved
        self.clear["objection"] = 900
        self.assertEqual(self.ask()["status"], "unknown")

    def test_self_review_and_wrong_repair(self):
        self.repair["user"] = "ines"
        for actor in ["THEO", "Ines"]:
            self.clear["user"] = actor
            self.assertEqual(self.ask()["status"], "outstanding")
        self.clear.update(user="mara", repair=101)
        self.assertEqual(self.ask()["status"], "outstanding")
        self.clear.update(repair=999)
        self.assertEqual(self.ask()["status"], "unknown")

    def test_earlier_repair_author_cannot_clear_a_replacement(self):
        self.repair["user"] = "ines"
        self.add(self.repair, 104, user="theo")
        self.add(self.clear, 105, repair=104, user="ines")
        for revision in (REV, "a" * 40):
            self.repair["commit_id"] = revision
            item, = self.ask()["objections"]
            self.assertEqual(item["status"], "outstanding")
            self.assertEqual(item["history"][-1]["ignored"], "self review")

    def test_explicit_reopening_with_conflicting_pins_withdraws_clearance(self):
        row = self.add(self.objection, 104, kind="reopen", objection=101, commit_id=REV)
        for change in [dict(scope="other"), dict(claim="other"), dict(commit_id="a" * 40)]:
            self.rows[-1] = dict(row, **change)
            item, = self.ask()["objections"]
            self.assertEqual(item["status"], "outstanding")
            self.assertEqual(item["reason"], "reopened with conflicting pins")
            self.assertEqual(item["history"][-1]["id"], 104)

    def test_chronology_and_supersession(self):
        self.rows[1:] = reversed(self.rows[1:])
        self.assertEqual(self.ask()["status"], "repaired")
        self.add(self.repair, 104)
        self.add(self.clear, 105)
        self.assertEqual(self.ask()["status"], "outstanding")
        self.add(self.clear, 106, repair=104)
        self.assertEqual(self.ask()["status"], "repaired")
        self.add(self.objection, 107, kind="reopen", objection=101, commit_id=REV)
        self.add(self.clear, 108, repair=104)
        self.assertEqual(self.ask()["status"], "outstanding")

    def test_preemptive_approval_and_tied_times(self):
        self.clear["submitted_at"] = "2026-03-03T09:00:00Z"
        self.assertEqual(self.ask()["status"], "outstanding")
        self.repair["submitted_at"] = "2026-03-03T08:00:00Z"
        item, = self.ask()["objections"]
        self.assertEqual(item["status"], "outstanding")
        self.assertEqual(item["history"][0]["ignored"], "before objection")
        self.clear["submitted_at"] = self.repair["submitted_at"]
        self.assertEqual(self.ask()["status"], "unknown")

    def test_each_objection_needs_its_own_answer(self):
        self.add(self.objection, 104, scope="exchange:retry", body="Could retry duplicate it?")
        self.pull["objections"].append(104)
        self.assertEqual(self.ask()["status"], "outstanding")
        dismissal = self.add(self.clear, 105, scope="exchange:retry", kind="dismiss",
                             objection=104, body="Retries are outside this guarantee.")
        del dismissal["repair"]
        self.assertEqual(self.ask()["status"], "mixed")
        self.assertEqual([i["status"] for i in self.ask()["objections"]],
                         ["repaired", "dismissed"])
        dismissal["user"] = "theo"
        self.assertEqual(self.ask()["status"], "outstanding")

    def test_dismissal_is_not_a_repair(self):
        self.clear.update(kind="dismiss", body="Crash recovery is outside this guarantee.")
        del self.clear["repair"]
        self.assertEqual(self.ask()["status"], "dismissed")
        self.clear["commit_id"] = "a" * 40
        self.assertEqual(self.ask()["status"], "outstanding")

    def test_no_transfer_from_merge_checks_or_release(self):
        self.rows = records("superseded")
        result = self.ask(revision="c" * 40)
        self.assertFalse(result["releases"][0]["selected_revision"])
        self.assertEqual(result["releases"][0]["loc"]["lines"], [8, 8])
        self.assertFalse(result["checks"][0]["matches"])
        self.assertEqual(result["checks"][0]["loc"]["lines"], [7, 7])
        self.assertEqual(result["status"], "outstanding")
        self.rows[-1]["commit_id"] = "c" * 40
        self.rows[-2]["claim"] = CLAIM
        self.assertEqual(self.ask(revision="c" * 40)["status"], "outstanding")
        self.rows = records("cleared")
        self.rows[0].update(merged=False, merge_commit_sha=None)
        self.rows[-1].update(claim=CLAIM, outcome="failed")
        result = self.ask()
        self.assertEqual(result["status"], "repaired")
        self.assertTrue(result["checks"][0]["matches"])
        self.assertEqual(result["checks"][0]["outcome"], "failed")

    def test_gaps_withhold_resolution_but_keep_available_history(self):
        for key, value in [("complete", False), ("objections", [101, 999]),
                           ("review_ids", [101, 102, 103, 104])]:
            self.rows[0] = dict(self.pull, **{key: value})
            report = self.ask()
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(len(report["objections"][0]["history"]), 3)
        self.rows[0] = self.pull
        del self.rows[1]
        self.assertEqual(self.ask()["status"], "unknown")

    def test_wrong_claim_and_checked_empty_inventory(self):
        for row in self.rows[1:4]:
            row["claim"] = "other"
        self.assertEqual(self.ask()["status"], "unknown")
        self.rows = records("merge")
        self.rows[0]["complete"] = True
        result = self.ask()
        self.assertTrue(result["complete"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "no cited objections")
        del self.rows[0]["review_ids"]
        self.assertFalse(self.ask()["complete"])

    def test_unknown_fields_are_rejected_on_every_row(self):
        self.rows = records("superseded")
        for row in self.rows:
            row["unexpected"] = "ignored?"
            self.assertEqual(self.ask(revision="c" * 40)["reason"], "unavailable")
            del row["unexpected"]

    def test_refusals_are_opaque(self):
        opaque = {"status": "unknown", "reason": "unavailable"}
        for change in [dict(cut=True), dict(loc={}), dict(truncated=True, next=[5, 6]),
                       dict(text="different")]:
            self.changes = change
            self.assertEqual(self.ask(), opaque)
        self.changes = {}
        for change in [dict(edited_at="2026-03-03T10:04:00Z"), dict(id=True),
                       dict(extra=[dict(authorized=False)]), dict(state="DISMISSED")]:
            self.rows[3] = dict(self.clear, **change)
            self.assertEqual(self.ask(), opaque)
        self.rows[3] = self.clear
        self.rows.append(self.objection)
        self.assertEqual(self.ask(), opaque)


class Replay(unittest.TestCase):
    def test_merge_only_control(self):
        answers = []
        for name, _, expected, _ in CASES:
            pull = records(name)[0]
            answers.append(("repaired" if pull["merged"] else "unknown") == expected)
        self.assertEqual(answers, [False, True, False, False])

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to the portable binary")
    def test_fresh_process(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.environ["PATH"]}
            root = Path(home)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "juniper"\n[people.ines]\n[people.lee]\n')
            vault = "person/ines"
            shutil.copytree(FIXTURES, root / "vaults" / vault / "sources")

            def sync():
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                               check=True, env=env, capture_output=True)

            def ask(name, revision, actor="person:ines"):
                path = f"sources/{name}.md"
                proc = subprocess.run(
                    [sys.executable, "-IB", HERE / "review.py", "--binary", binary,
                     "--root", root, "--as", actor, "--source", vault, path,
                     "--pull", PULL, "--claim", CLAIM, "--revision", revision],
                    env=env, capture_output=True, text=True)
                self.assertEqual(proc.stderr, "")
                result = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 0 if result["status"] == "repaired" else 1)
                return result

            sync()
            before = {}
            for name, revision, expected, lines in CASES:
                report = before[name] = ask(name, revision)
                self.assertEqual(report["status"], expected)
                data = (FIXTURES / (name + ".md")).read_bytes()
                loc = dict(vault=vault, note=f"sources/{name}.md",
                           checksum="sha256:" + hashlib.sha256(data).hexdigest())
                self.assertEqual(report["pull"]["loc"], dict(loc, lines=[3, 3]))
                self.assertTrue(report["pull"]["merged"])
                history = [e for item in report["objections"] for e in item["history"]]
                self.assertEqual([e["loc"] for e in history],
                                 [dict(loc, lines=[n, n]) for n in lines])
                for event, line in zip(history, lines):
                    original = json.loads(data.splitlines()[line - 1])
                    self.assertEqual({k: event[k] for k in original}, original)
            hidden = ask("cleared", REV, "person:lee")
            self.assertEqual(hidden, {"status": "unknown", "reason": "unavailable"})
            self.assertEqual(ask("absent", REV), hidden)
            shutil.rmtree(root / "index")
            sync()
            for name, revision, _, _ in CASES:
                self.assertEqual(ask(name, revision), before[name])


if __name__ == "__main__":
    unittest.main()
