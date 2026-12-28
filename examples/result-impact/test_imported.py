"""From the public exploration proposal to reviews, across process restarts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import impact
from replay_impact import Fixture, HIDDEN, INITIAL, PROJECTS, STAMP

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BIN")


class Premise(unittest.TestCase):
    def test_optional_read_span_does_not_change_note_identity(self):
        note = dict(vault="team/mail", note="risk.md", checksum="sha256:test")
        obs = dict(loc=dict(note, lines=[3, 3], line_id="abc"), written=INITIAL,
                   valid={"from": INITIAL})
        body = dict(loc=dict(note, lines=[1, 3]), truncated=False, lines=[obs])
        with patch.object(impact.why, "page", return_value=body):
            self.assertEqual(impact.premise(None, obs, INITIAL, {}), (note, []))
            body["loc"]["checksum"] = "sha256:changed"
            with self.assertRaises(impact.why.CannotInspect):
                impact.premise(None, obs, INITIAL, {})


@unittest.skipUnless(BINARY, "set EXOGRAPH_BIN to the portable binary")
class Imported(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.home = Path(home.name)
        cls.env = {"HOME": home.name, "TMPDIR": home.name, "PATH": os.environ["PATH"]}
        cls.binary = Path(BINARY).resolve()
        exploration = HERE.parent / "exploration"
        report = json.loads(subprocess.check_output(
            [sys.executable, "-IB", exploration / "explore.py"], env=cls.env,
            input=(exploration / "sample.json").read_bytes(), timeout=10))
        cls.request, = [item["request"] for item in report["candidates"]
                        if item["request"]["test_id"] == "retry_after_ack_loss"]
        cls.file = cls.home / "request.json"
        cls.file.write_text(json.dumps(cls.request))
        cls.options = ["--binary", cls.binary, "--state", cls.home / "state",
                       "--import-request", cls.file]
        preview = cls.investigate("read")
        issued = cls.investigate("approve", preview["proposal"])
        cls.receipt = cls.investigate("run", data=issued)
        cls.accepted = cls.investigate("accept", data=cls.receipt)
        cls.ledger, = (cls.home / "state").glob("import-*")

    @classmethod
    def investigate(cls, *args, data=None):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", HERE.parent / "investigations/investigate.py",
             *cls.options, *args], input=json.dumps(data).encode(), env=cls.env, timeout=90))

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.home)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.finding, = self.accepted["observations"]
        self.fixture = Fixture(self.root, self.finding)
        self.fixture.seed()
        self.sync()

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, capture_output=True, timeout=30)

    def read(self, projects=PROJECTS, actor="person:alex", code=0, options=None):
        cmd = [sys.executable, "-B", HERE / "impact.py", *(options or self.options),
               "--root", self.root, "--as", actor]
        for project in projects:
            cmd.extend(["--project", project])
        done = subprocess.run(cmd, capture_output=True, env=self.env, timeout=30)
        self.assertEqual(done.returncode, code, (done.stderr, done.stdout))
        if code == 2:
            self.assertIn(b"usage:", done.stderr)
            self.assertFalse(done.stdout)
            return
        self.assertFalse(done.stderr)
        for private in (b"night", b"secret", b"substitute"):
            self.assertNotIn(private, done.stdout)
        return json.loads(done.stdout)

    def test_which_decisions_need_another_look_after_import(self):
        self.assertEqual(self.accepted["status"], "complete")
        self.assertEqual(self.accepted["request"], self.request)
        self.assertEqual(self.receipt["request_id"], self.request["id"])
        self.assertEqual(self.receipt["attempt_id"], self.request["id"] + ":1")
        self.assertEqual(self.finding, dict(result=self.receipt, counts=[1, 2, 2]))

        def policies():
            return {p: p.read_bytes() for p in self.root.rglob("*.md")}

        saved = policies()
        original = self.ledger.read_bytes()
        before = self.read([*PROJECTS, "team/mail"])
        self.assertEqual(before["finding"], self.finding)
        self.assertEqual(before["status"], "review proposed")
        self.assertTrue(before["disputed"])
        mail, orders = before["reviews"]
        self.assertEqual([(r["project"], r["dependency"], r["status"]) for r in (mail, orders)],
                         [("team/mail", "indirect", "open"), ("team/orders", "direct", "open")])
        self.assertEqual([loc["note"] for loc in mail["path"]],
                         [self.fixture.source, "risk.md", "retry.md"])
        self.assertEqual(mail["changes"][0]["by"]["note"], "changed.md")
        self.assertEqual([loc["note"] for loc in orders["path"]], [self.fixture.source, "retry.md"])
        self.assertEqual(self.investigate("run", data=self.request), self.receipt)
        self.assertEqual(self.ledger.read_bytes(), original)
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.read(), before)
        self.assertEqual(policies(), saved)
        command = [sys.executable, "-B", HERE / "replay_impact.py", *self.options]
        replay = subprocess.check_output(command, env=self.env, timeout=30)
        self.assertEqual(json.loads(replay), before)
        self.assertEqual(subprocess.check_output(command, env=self.env, timeout=30), replay)

    def test_access_and_source_identity(self):
        self.assertEqual(self.read(["team/other"])["status"], "none recorded")
        self.assertEqual(self.read([HIDDEN], code=1), self.read(["team/absent"], code=1))
        self.assertIsNone(self.read(["team/mail"], actor="person:eve", code=1)["finding"])
        self.fixture.note("team/orders", self.fixture.source, self.fixture.title,
                          self.fixture.copy.replace(":1 ", ":2 "))
        self.sync()
        self.assertEqual([r["project"] for r in self.read(code=1)["reviews"]], ["team/mail"])
        self.fixture.note(impact.ORIGIN, self.fixture.source, self.fixture.title,
                          self.fixture.copy.replace("1, 2, 2", "1, 1, 1"))
        self.sync()
        self.assertIsNone(self.read(code=1)["finding"])

    def test_ambiguous_premise_keeps_consumer_on_review(self):
        self.fixture.note("team/mail", "risk.md", "Risk",
                          f"- [premise] First. {STAMP} {self.fixture.cite} ({INITIAL})\n"
                          f"- [premise] Second. {STAMP} ({INITIAL})")
        self.sync()
        report = self.read(["team/mail", "team/orders"], code=1)
        self.assertEqual(report["status"], "incomplete")
        mail, orders = report["reviews"]
        self.assertEqual(report["ambiguous_premises"], [mail["path"][1]])
        self.assertEqual(mail["path"][1]["note"], "risk.md")
        self.assertEqual(mail["status"], "open")
        self.assertIn("ambiguous", " ".join(mail["proposed"]))
        self.assertNotIn("ambiguous", " ".join(orders["proposed"]))

    def unavailable(self, options):
        report = self.read(options=options, code=1)
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(report["finding"])
        self.assertIsNone(report["reviews"])

    def test_no_substitute_request_or_override(self):
        for option in ("--records", "--result"):
            self.read(options=[*self.options, option, self.file], code=2)
        other = self.root / "other.json"
        for edit in (dict(id="substitute"), dict(evidence_refs=["a1", "b1", "copy"]),
                     dict(max_attempts=2), dict(decision_refs=["d1"])):
            other.write_text(json.dumps(dict(self.request, **edit)))
            self.unavailable([*self.options[:-1], other])

    def test_stale_inputs(self):
        sample = self.root / "sample.json"
        snapshot = json.loads(impact.investigate.SAMPLE.read_bytes())
        snapshot["records"][0]["seq"] = 8  # Same refs and request ID, different premise.
        sample.write_text(json.dumps(snapshot))
        args = SimpleNamespace(command="read", import_request=self.file, binary=self.binary,
                               state=self.ledger.parent)
        with patch.object(impact.investigate, "SAMPLE", sample):
            with self.assertRaises(impact.why.CannotInspect):
                impact.accepted(args)
        binary = self.root / "other-build"
        shutil.copy2(self.binary, binary)
        with binary.open("ab") as out:
            out.write(b"changed")
        self.unavailable(["--binary", binary, *self.options[2:]])

    def test_verified_single_copy_is_a_result(self):
        # Control the measurement only. Approval and acceptance use the importer.
        state = self.root / "control"
        state.mkdir()
        (state / ".lock").touch()

        def cycle(command, token=None, data=None):
            args = SimpleNamespace(state=state, binary=self.binary, import_request=self.file,
                                   command=command, token=token)
            return impact.investigate.cycle(args, data, executor=lambda _: [1, 1, 1])

        issued = cycle("approve", cycle("read")["proposal"])
        receipt = cycle("run", data=issued)
        finding, = cycle("accept", data=receipt)["observations"]
        Fixture(self.root, finding).seed()
        self.sync()
        report = self.read(options=[*self.options[:3], state, *self.options[4:]])
        self.assertEqual(report["finding"]["result"]["outcome"], "refuted")
        self.assertFalse(report["disputed"])
        self.assertEqual([r["status"] for r in report["reviews"]], ["open", "open"])

    def test_only_one_verified_measurement_from_the_same_ledger(self):
        state = self.root / "state"
        state.mkdir()
        (state / ".lock").touch()
        options = [*self.options[:3], state, *self.options[4:]]
        self.unavailable(options)
        shutil.copy2(self.ledger, state)
        self.assertEqual(self.read(options=options)["finding"], self.finding)
        ledger = json.loads(self.ledger.read_bytes())
        attempt, = ledger["attempts"]
        changes = [dict(id=self.accepted["proposal"] + ":1"), dict(ref="0" * 32),
                   dict(ref="substitute"), dict(accepted=False), dict(accepted=1),
                   dict(error="interrupted"), dict(counts=[1, None, None]),
                   dict(counts=[1, 1, 1])]
        edits = [dict(approval="substitute"), dict(request=dict(self.request, id="other")),
                 dict(attempts=[]), dict(attempts=[attempt, attempt])]
        edits.extend(dict(attempts=[dict(attempt, **change)]) for change in changes)
        for edit in edits:
            with self.subTest(edit=edit):
                (state / self.ledger.name).write_text(json.dumps(dict(ledger, **edit)))
                self.unavailable(options)


if __name__ == "__main__":
    unittest.main()
