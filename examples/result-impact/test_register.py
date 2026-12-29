"""Compare private and shared impact reads after destroying the trial home."""

import hashlib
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
import explore
from replay_impact import Fixture, HIDDEN, INITIAL, PROJECTS, STAMP

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BIN")
PROJECT_NAMES = ("Quill", "Atlas", "Loft")


def environment(home):
    return dict(HOME=str(home), TMPDIR=str(home), PATH=os.environ["PATH"])


def publish(root, request, evidence, attempt, result):
    directory = root / "vaults/org/exploration"
    directory.mkdir(parents=True)

    def add(name, kind, value):
        note = directory / (name + ".md")
        if isinstance(value, dict):
            value = json.dumps(value)
        line = f"[{kind}] {value} #stated ({INITIAL})"
        if not note.exists():
            note.write_text(f"# {name}\n\n")
        with note.open("a") as out:
            out.write(f"- {line}\n")
        return f"org/exploration/{name}.md#^{hashlib.sha256(line.encode()).hexdigest()[:12]}"

    add("history", "scope", " ".join(PROJECT_NAMES))
    refs = {}
    for row in evidence:
        add(row["project"], "project", row["project"])
        refs[row["ref"]] = add(row["project"], "finding",
                               "{seq} {trigger} {symptom}".format(**row))
    inputs = [refs[key] for key in request["evidence_refs"]]
    scheduled = add("history", "request", dict(request, evidence_refs=inputs))
    receipt = add("Atlas", "receipt", dict(request_ref=scheduled, attempt=attempt))
    closed = add("history", "closed", dict(closed_seq=9, receipt_ref=receipt, result=result))
    return dict(request_ref=scheduled, receipt_ref=receipt, closed_ref=closed,
                evidence_refs=sorted(inputs))


@unittest.skipUnless(BINARY, "set EXOGRAPH_BIN to the portable binary")
class Register(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(BINARY).resolve()
        shared = tempfile.TemporaryDirectory()
        cls.addClassCleanup(shared.cleanup)
        cls.shared = Path(shared.name)
        with tempfile.TemporaryDirectory() as first:
            home = Path(first)

            def run(script, *args, data=None):
                return json.loads(subprocess.check_output(
                    [sys.executable, "-B", script, "--binary", cls.binary, *args],
                    env=environment(home), input=json.dumps(data).encode(), timeout=90))

            handoff = HERE.parents[1] / "eval/exploration_handoff/handoff.py"
            state = home / "state"
            plan = run(handoff, "--state", state)
            measured = run(handoff, "--state", state, "--approve-fixture", plan["approval"])
            trial = json.loads((state / "trial.json").read_bytes())
            cls.finding = dict(result=trial["result"], counts=measured["counts"])
            cls.ref = trial["attempt"]["ref"]
            cls.verification = publish(home, plan["request"], plan["evidence"],
                                       trial["attempt"], trial["result"])
            Fixture(home, cls.finding).seed()
            # Transfer just the authorized Markdown and the public fixture configuration.
            shutil.copy2(home / "exograph.toml", cls.shared)
            for vault in ["org", impact.ORIGIN, *PROJECTS]:
                shutil.copytree(home / "vaults" / vault, cls.shared / "vaults" / vault)

            # Independent private import. Its executor issues a different attempt and ref.
            request = home / "request.json"
            request.write_text(json.dumps(plan["request"]))
            options = ["--state", home / "private", "--import-request", request]
            importer = HERE.parent / "investigations/investigate.py"
            preview = run(importer, *options, "read")
            approved = run(importer, *options, "approve", preview["proposal"])
            receipt = run(importer, *options, "run", data=approved)
            run(importer, *options, "accept", data=receipt)
            cls.private = run(HERE / "replay_impact.py", *options)
        cls.discarded = home

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        shutil.copytree(self.shared, self.root, dirs_exist_ok=True)
        self.notes = self.root / "vaults"
        self.register = self.notes / "org/exploration"
        self.fixture = Fixture(self.root, self.finding)
        self.options = ["--register", "org", "--result", self.ref, "--allow-cross-project"]
        for name in PROJECT_NAMES:
            self.options.extend(["--register-project", name])

    def read(self, projects=PROJECTS, *, code=0, actor="person:alex", options=None, sync=True):
        env = environment(self.root)
        if sync:
            subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                           env=env, capture_output=True, check=True, timeout=30)
        cmd = [sys.executable, "-B", HERE / "impact.py", "--binary", self.binary,
               "--root", self.root, "--as", actor, *(options or self.options)]
        for project in projects:
            cmd.extend(["--project", project])
        run = subprocess.run(cmd, capture_output=True, env=env, timeout=30)
        self.assertEqual(run.returncode, code, (run.stderr, run.stdout))
        if code == 2:
            self.assertIn(b"usage:", run.stderr)
            self.assertFalse(run.stdout)
            return
        self.assertFalse(run.stderr)
        self.assertNotIn(b"night", run.stdout)
        report = json.loads(run.stdout)
        if code:
            self.assertEqual(report["status"], "incomplete")
        return report

    def test_which_decisions_need_another_look_without_the_executor(self):
        self.assertFalse(self.discarded.exists())

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        self.assertFalse((self.root / "index").exists())
        report = self.read()
        self.assertEqual(report["verification"], self.verification)
        self.assertEqual(report["finding"], self.finding)
        self.assertEqual(report["finding"]["counts"], [1, 2, 2])
        self.assertEqual(report["status"], "review proposed")
        for view in (report, self.private):
            self.assertTrue(view["disputed"])
            control, = view["controls"]
            self.assertTrue(control["conflicts"])
            self.assertEqual(control["counts"], [1, 1, 1])
            self.assertEqual(control["loc"]["vault"], impact.ORIGIN)
        mail, orders = report["reviews"]
        self.assertEqual([(r["project"], r["dependency"], r["status"]) for r in (mail, orders)],
                         [("team/mail", "indirect", "open"), ("team/orders", "direct", "open")])
        self.assertEqual([loc["note"] for loc in mail["path"]],
                         [self.fixture.source, "risk.md", "retry.md"])
        self.assertEqual([loc["note"] for loc in orders["path"]], [self.fixture.source, "retry.md"])
        self.assertEqual(mail["changes"][0]["by"]["note"], "changed.md")

        def policies(view):
            # Compare every proposal and path by role. Trial IDs change the line hashes.
            return [(r["project"], r["dependency"], r["status"], r["proposed"],
                     r["decision"].split(" #stated")[0],
                     [[loc["note"] for loc in path[1:]]
                      for path in [r["path"], *r["other_paths"]]],
                     [c["by"]["note"] for c in r["changes"]]) for r in view["reviews"]]

        self.assertEqual(policies(report), policies(self.private))
        self.assertEqual(self.private["finding"]["counts"], report["finding"]["counts"])
        before = files()
        self.assertEqual(self.read(sync=False), report)
        self.assertEqual(files(), before)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.read(), report)
        self.assertEqual(self.read(["team/other"])["status"], "none recorded")

    def test_only_scoped_reads_and_no_trial(self):
        expected = self.read()
        args = SimpleNamespace(root=self.root, binary=self.binary, actor="agent:pilot",
                               parents=["person:alex"], register_project=list(PROJECT_NAMES),
                               allow_cross_project=True, register="org", result=self.ref,
                               project=PROJECTS, import_request=None)
        real_run = subprocess.run
        tools = set()

        def checked(cmd, **kwargs):
            self.assertEqual(cmd[:-2], [self.binary, "call", "--root", self.root, "--as",
                                        "agent:pilot", "--for", "person:alex"])
            self.assertIn(cmd[-2], ("status", "search", "links", "read"))
            tools.add(cmd[-2])
            return real_run(cmd, **kwargs)

        with patch.object(subprocess, "run", side_effect=checked), \
                patch.object(impact, "accepted", side_effect=AssertionError):
            self.assertEqual(impact.trace(impact.register_input.RegisterReader(args), args),
                             expected)
        self.assertEqual(tools, {"status", "search", "links", "read"})

    def unavailable(self, **kwargs):
        report = self.read(code=1, **kwargs)
        self.assertIsNone(report["finding"])
        self.assertIsNone(report["reviews"])
        self.assertNotIn("verification", report)

    def test_scope_and_identity(self):
        self.unavailable(actor="person:eve")  # Mail and org, no Dock.
        self.unavailable(options=self.options[:4] + self.options[5:])  # No cross-project grant.
        self.unavailable(options=self.options[:-2])
        self.unavailable(options=[*self.options[:3], "unknown", *self.options[4:]])
        for option in ("--state", "--import-request", "--records"):
            self.read(options=[*self.options, option, self.root], code=2)
        self.fixture.note(HIDDEN, self.fixture.source, self.fixture.title, self.fixture.copy)
        self.fixture.note(HIDDEN, "secret.md", "Secret", self.fixture.direct)
        self.assertEqual(self.read([HIDDEN], code=1), self.read(["team/absent"], code=1))
        shutil.move(self.register, self.notes / HIDDEN / "exploration")
        self.unavailable(options=["--register", HIDDEN, *self.options[2:]])

    def test_missing_or_mismatched_verification(self):
        history = self.register / "history.md"
        lines = history.read_text().splitlines(keepends=True)
        for closure in ("", lines[-1].replace("supported", "refuted"),
                        lines[-1].replace(self.verification["receipt_ref"], "missing")):
            history.write_text("".join(lines[:-1]) + closure)
            self.unavailable()
        history.write_text("".join(lines))
        (self.register / "Atlas.md").unlink()
        self.unavailable()

    def test_manual_closure_does_not_verify_a_result(self):
        atlas = self.register / "Atlas.md"
        context = f"[context] Two copies survived #stated ({INITIAL})"
        atlas.write_text(atlas.read_text().split("- [receipt]")[0] + f"- {context}\n")
        ref = "org/exploration/Atlas.md#^" + hashlib.sha256(context.encode()).hexdigest()[:12]
        result = dict(self.finding["result"], result_refs=[ref])
        history = self.register / "history.md"
        manual = json.dumps(dict(closed_seq=9, result=result))
        history.write_text(history.read_text().split("- [closed]")[0]
                           + f"- [closed] {manual} #stated ({INITIAL})\n")
        self.unavailable()
        self.unavailable(options=[*self.options[:3], ref, *self.options[4:]])

    def test_only_a_verified_measurement_can_refute(self):
        sample = json.loads(impact.investigate.SAMPLE.read_bytes())
        proposal = explore.propose(sample)
        request, = [item["request"] for item in proposal["candidates"]
                    if item["request"]["test_id"] == impact.investigate.TEST]
        for counts, error in ((None, "Interrupted."), ([1, 2, None], None), ([1, 1, 1], None)):
            shutil.rmtree(self.register)
            attempt = dict(id="a" * 32, ref=self.ref, counts=counts, error=error)
            result = impact.investigate.result(request, attempt)
            publish(self.root, request, sample["records"][:3], attempt, result)
            finding = dict(result=result, counts=counts)
            if counts:
                Fixture(self.root, finding).seed()
            if counts != [1, 1, 1]:
                self.unavailable()
                continue
            report = self.read()
            self.assertEqual(report["finding"]["result"]["outcome"], "refuted")
            self.assertFalse(report["disputed"])
            self.assertEqual([r["status"] for r in report["reviews"]], ["open", "open"])

    def test_only_supported_paths_survive_a_broken_link(self):
        self.fixture.note("team/mail", "retry.md", "Retry",
                          self.fixture.direct.replace(STAMP, f"{STAMP} src:[[Risk]]"))
        review, = self.read(["team/mail"])["reviews"]
        self.assertEqual(review["dependency"], "direct")
        other, = review["other_paths"]
        self.assertEqual([loc["note"] for loc in other],
                         [self.fixture.source, "risk.md", "retry.md"])
        (self.notes / "team/mail/risk.md").unlink()
        report = self.read(code=1)
        mail, orders = report["reviews"]
        self.assertEqual(mail["other_paths"], [])
        self.assertEqual(mail["changes"], [])
        self.assertEqual(orders["dependency"], "direct")

    def test_deleted_bridge_is_unknown_even_without_any_incoming_edge(self):
        (self.notes / "team/mail/risk.md").unlink()
        report = self.read(code=1)
        self.assertIsNone(report["revoked"])
        self.assertEqual([r["project"] for r in report["reviews"]], ["team/orders"])
        self.assertEqual(self.read(["team/mail"], code=1)["reviews"], [])
        (self.notes / "team/orders" / self.fixture.source).unlink()
        self.assertEqual(self.read(code=1)["reviews"], [])
        (self.notes / impact.ORIGIN / self.fixture.source).unlink()
        self.unavailable()

    def test_withdrawal_and_ambiguous_premise_leave_reviews_open(self):
        self.fixture.revoke()
        report = self.read()
        self.assertTrue(report["revoked"])
        self.assertEqual([r["status"] for r in report["reviews"]], ["open", "open"])
        self.fixture.note("team/mail", "risk.md", "Risk",
                          f"- [premise] First. {STAMP} {self.fixture.cite} ({INITIAL})\n"
                          f"- [premise] Second. {STAMP} ({INITIAL})")
        report = self.read(code=1)
        mail, orders = report["reviews"]
        self.assertTrue(report["revoked"])
        self.assertEqual(report["ambiguous_premises"], [mail["path"][1]])
        self.assertIn("ambiguous", " ".join(mail["proposed"]))
        self.assertNotIn("ambiguous", " ".join(orders["proposed"]))

    def test_unrelated_dangling_source_and_search_limit(self):
        vault = "team/other"
        self.fixture.note(vault, "extra.md", "Extra",
                          f"- [premise] Unrelated. {STAMP} src:[[Missing]] ({INITIAL})")
        self.assertEqual(self.read([vault], code=1)["reviews"], [])
        self.fixture.note(vault, "sources/other.md", "Other", "Unrelated.")
        lines = [f"- [premise] Item {i}. {STAMP} src:[[Other]] ({INITIAL})" for i in range(101)]
        self.fixture.note(vault, "extra.md", "Extra", "\n".join(lines[:100]))
        self.assertEqual(self.read([vault])["status"], "none recorded")
        self.fixture.note(vault, "extra.md", "Extra", "\n".join(lines))
        self.assertEqual(self.read([vault], code=1)["reviews"], [])


if __name__ == "__main__":
    unittest.main()
