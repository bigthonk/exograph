"""Read synthetic inspection reports as different people through local stdio."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

import absence

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
REPORT = ("team/maps", "sources/retry.md")
WINDOW = dict(scope="retry-17", finding="duplicate", start="2026-03-19T10:00:00Z",
              end="2026-03-19T11:00:00Z")
COVERAGE = dict(WINDOW, status="complete", pages=2, read=[1, 2])
NEGATIVE = dict(WINDOW, observation="absent")
EVENT = dict(scope="retry-17", finding="duplicate", at="2026-03-19T10:40:00Z")


def recommendation(counts):
    """Replay the existing blind-retry question with its synthetic controls."""
    reader = HERE.parents[1] / "eval/exploration_handoff/reader.py"
    findings = [] if counts is None else [
        dict(current=True, failed=False, source=dict(counts=counts))
    ]
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run(
            [sys.executable, "-IB", reader], env={"HOME": home}, text=True,
            input=json.dumps(dict(complete=True, findings=findings)),
            capture_output=True, check=True, timeout=10,
        )
    return json.loads(result.stdout)["recommendation"]


class Inspection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.root.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=temp.name, EXOGRAPH_BINARY=BINARY)
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "fernway"\n'
            '[people.jonas]\nteams = ["maps"]\n'
            '[people.tomas]\nteams = ["maps"]\n[people.lee]\n'
        )

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL)

    def report(self, *rows, source=REPORT):
        path = self.root.joinpath("vaults", *source)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(row) if isinstance(row, dict) else row for row in rows]
        path.write_text("# Inspection\n" + "".join(line + "\n" for line in lines))
        self.sync()
        return path

    def ask(self, *sources, actor="jonas", window=WINDOW, invalid=False):
        cmd = [sys.executable, HERE / "absence.py", "--root", self.root, "--as", "person:" + actor]
        for key, value in window.items():
            cmd.extend(["--" + key, value])
        for source in sources or [REPORT]:
            cmd.extend(["--source", *source])
        result = subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30)
        if invalid:
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(result.stdout)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_blind_retry_controls(self):
        # Translate the evaluation's copy counts into inspection reports.
        # Only a check after the rebuild can establish a durable duplicate.
        decisions = {"supported": "consider one retry", "unknown": "defer",
                     "contradicted": "check first"}
        for counts in (None, [1, 1, 1], [1, 2, 2]):
            with self.subTest(counts=counts):
                rows = [COVERAGE]
                if counts:
                    rows.append(NEGATIVE if counts[-1] == 1 else EVENT)
                self.report(*rows)
                self.assertEqual(decisions[self.ask()["status"]], recommendation(counts))

    def test_late_event_changes_a_new_readers_answer(self):
        path = self.report(COVERAGE, NEGATIVE)
        before = self.ask()
        self.assertEqual(before["status"], "supported")
        self.assertEqual(before["window"], WINDOW)
        checksum = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(before["citations"], [
            dict(kind=kind, vault=REPORT[0], note=REPORT[1], checksum=checksum, lines=[n, n])
            for n, kind in [(2, "coverage"), (3, "absent")]
        ])
        with path.open("a") as stream:
            stream.write(json.dumps(EVENT) + "\n")
        self.sync()
        after = self.ask(actor="tomas")
        self.assertEqual(after["status"], "contradicted")
        self.assertEqual(after["citations"][-1], dict(
            kind="event", vault=REPORT[0], note=REPORT[1], lines=[4, 4],
            checksum="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()))
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(after, self.ask(actor="tomas"))
        self.assertEqual(list((self.root / "vaults").rglob("*.md")), [path])

    def test_missing_or_incomplete_is_not_a_check(self):
        for rows, reason in [
            ([], "coverage"), ([COVERAGE], "observation"), ([NEGATIVE], "coverage"),
            ([dict(COVERAGE, status="timeout"), NEGATIVE], "timeout"),
            ([dict(COVERAGE, status="restricted"), NEGATIVE], "restricted"),
            ([dict(COVERAGE, read=[2]), NEGATIVE], "page"),
            ([dict(COVERAGE, read=[1, 1]), NEGATIVE], "page"),
            ([dict(COVERAGE, read=[True, 2]), NEGATIVE], "page"),
            ([dict(COVERAGE, pages=True, read=[1]), NEGATIVE], "page"),
            ([dict(COVERAGE, pages=0, read=[]), NEGATIVE], "page"),
            ([COVERAGE, NEGATIVE, dict(COVERAGE, status="timeout")], "coverage"),
            ([COVERAGE, NEGATIVE, '{"at":1,"at":2}'], "invalid"),
            ([COVERAGE, NEGATIVE, dict(EVENT, receipt="late")], "invalid"),
        ]:
            with self.subTest(rows=rows):
                self.report(*rows)
                answer = self.ask()
                self.assertEqual(answer["status"], "unknown")
                self.assertIn(reason, answer["reason"])
                if rows:
                    self.assertTrue(answer["citations"])

    def test_exact_check_and_coverage(self):
        for field, value in dict(scope="retry-18", finding="loss",
                                 start=EVENT["at"], end=EVENT["at"]).items():
            for index in (0, 1):
                with self.subTest(field=field, index=index):
                    rows = [COVERAGE, NEGATIVE]
                    rows[index] = dict(rows[index], **{field: value})
                    self.report(*rows)
                    self.assertEqual(self.ask()["status"], "unknown")

    def test_event_scope_and_half_open_window(self):
        self.report(COVERAGE, NEGATIVE, dict(EVENT, at=WINDOW["end"]),
                    dict(EVENT, at="2026-03-19T09:59:59Z"),
                    dict(EVENT, scope="retry-18"), dict(EVENT, finding="loss"))
        self.assertEqual(self.ask()["status"], "supported")
        self.report(dict(EVENT, at=WINDOW["start"]))
        self.assertEqual(self.ask()["status"], "contradicted")
        self.report(COVERAGE, NEGATIVE, dict(EVENT, at=WINDOW["start"]))
        self.assertEqual(self.ask()["status"], "contradicted")

    def test_each_required_source_needs_its_own_check(self):
        other = ("team/maps", "sources/second.md")
        self.report(COVERAGE)
        self.report(NEGATIVE, source=other)
        self.assertEqual(self.ask(REPORT, other)["status"], "unknown")
        self.report(COVERAGE, NEGATIVE)
        self.assertEqual(self.ask(REPORT, other)["status"], "unknown")
        self.report(dict(COVERAGE, pages=1, read=[1]), NEGATIVE, source=other)
        answer = self.ask(REPORT, other)
        self.assertEqual(answer["status"], "supported")
        self.assertEqual([c["note"] for c in answer["citations"]],
                         [REPORT[1], REPORT[1], other[1], other[1]])

    def test_no_fallback_for_a_restricted_source(self):
        private = ("person/jonas", "sources/extra.md")
        self.report(COVERAGE, NEGATIVE)
        self.report(EVENT, source=private)
        self.assertEqual(self.ask(REPORT, private)["status"], "contradicted")
        hidden = self.ask(REPORT, private, actor="tomas")
        missing = self.ask(REPORT, ("person/tomas", "sources/missing.md"), actor="tomas")
        self.assertEqual(hidden, missing)
        self.assertEqual(hidden["status"], "unknown")
        self.assertNotIn("extra.md", json.dumps(hidden))
        self.assertEqual(self.ask(actor="lee")["citations"], [])
        self.report(EVENT)
        self.assertEqual(self.ask(private, REPORT, actor="tomas")["status"], "contradicted")

    def test_unfinished_read_cannot_hide_an_event(self):
        for padding in ([""] * 2000, [" " * 300000]):
            for rows in ([*padding, EVENT], [EVENT, *padding]):
                self.report(COVERAGE, NEGATIVE, *rows)
                answer = self.ask()
                self.assertEqual(answer["status"], "unknown")
                self.assertFalse(answer["citations"])

    def test_timeout_and_wrong_revision(self):
        session = Mock()
        session.found.side_effect = absence.Stop("timed out")
        self.assertEqual(absence.explain(session, [REPORT], WINDOW)["status"], "unknown")
        session.found.side_effect = None
        text = "# Inspection\n" + json.dumps(COVERAGE) + "\n" + json.dumps(NEGATIVE)
        session.found.return_value = dict(
            loc=dict(vault=REPORT[0], note=REPORT[1], checksum="sha256:" + "0" * 64),
            text=text, truncated=False)
        self.assertEqual(absence.explain(session, [REPORT], WINDOW)["status"], "unknown")

    def test_missing_binary(self):
        self.env["EXOGRAPH_BINARY"] = str(self.root / "missing")
        error = self.ask(invalid=True)
        self.assertIn("EXOGRAPH_BINARY", error)
        self.assertNotIn(".exograph-dev.json", error)

    def test_invalid_request(self):
        self.report(COVERAGE, NEGATIVE)
        for start in (WINDOW["end"], "2026-02-30T00:00:00Z", "yesterday"):
            self.ask(window=dict(WINDOW, start=start), invalid=True)
        self.ask(("team/maps", "sources/../retry.md"), invalid=True)


if __name__ == "__main__":
    unittest.main()
