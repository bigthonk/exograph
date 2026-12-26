"""The cold handoff's 'current' question, with a writer still at work."""

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import action_check

HERE = Path(__file__).resolve().parent
CASE = HERE.parents[1] / "eval/handoff"
sys.path.insert(0, str(CASE))
import run as handoff  # noqa: E402

BINARY = Path(os.environ.get("EXOGRAPH", "rattle/rust/target/debug/exograph")).resolve()
SCOPE = "schedule Juniper launch"
VAULT = "team/juniper"
READER = ["--as", "agent:codex", "--for", "person:alice"]


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        env = patch.dict(os.environ, dict(HOME=tmp.name, PATH=os.environ["PATH"],
                                         GIT_CONFIG_NOSYSTEM="1", GIT_COMMITTER_NAME="Test",
                                         GIT_COMMITTER_EMAIL="test@example.test"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.root = home / "root"
        self.case = json.loads((CASE / "case.json").read_text())
        self.case["people"]["bob"] = {"teams": []}
        handoff.start(BINARY, self.root, self.case)
        self.writer = self.session(["--as", "person:alice"])
        self.reader = self.session(READER)
        first = self.case["sessions"][0]["writes"][0]
        self.correction = self.case["sessions"][-1]["writes"][0]
        self.note = first["note"]
        self.original = first["lines"][0]
        self.unrelated = first["lines"][2]
        self.append(self.note, first["title"], self.original)
        self.loc = self.read()["lines"][0]["loc"]
        self.packet = dict(scope=SCOPE, evidence=[self.loc])

    def session(self, flags):
        server = handoff.mcp.Server(BINARY, self.root, flags)
        self.addCleanup(server.proc.stdout.close)
        self.addCleanup(server.close)
        server.handshake()
        return server

    def call(self, server, tool, **args):
        ok, body, _ = server.call(tool, dict(vault=VAULT, **args))
        self.assertTrue(ok, body)
        return body

    def read(self):
        return self.call(self.reader, "read", note=self.note, verbosity="detailed")

    def append(self, path, title, line, **extra):
        obs = {k: line[k] for k in ("category", "text", "date", "provenance", "sources")}
        return self.call(self.writer, "note_append", note=path, title=title, type="decision",
                         observations=[dict(obs, **extra)])

    def check(self):
        return action_check.check(self.packet, binary=BINARY, root=self.root, actor="agent:codex",
                                  principals=["person:alice"], scope=SCOPE, vault=VAULT)

    def cli(self, flags, code):
        result = subprocess.run([sys.executable, HERE / "action_check.py", "--binary", BINARY,
                                 "--root", self.root, *flags, "--scope", SCOPE, "--vault", VAULT],
                                input=json.dumps(self.packet), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_current(self):
        self.assertEqual(self.cli(READER, 0)["status"], "proceed")
        self.append("spruce.md", "Spruce", self.unrelated)
        self.assertEqual(self.check()["status"], "proceed")

        correction = self.correction["lines"][0]
        text = correction["text"].replace("{replaces}", f"[[Juniper launch#^{self.loc['line_id']}]]")
        ack = self.append("changes.md", "Changes", correction, text=text)
        # A checksum-only gate would still send Thursday to the scheduler.
        self.assertEqual(self.read()["loc"]["checksum"], self.loc["checksum"])
        answer = self.check()
        self.assertEqual(answer["status"], "review")
        change, = answer["changes"]
        self.assertEqual(change["ref"], self.loc)
        later, = change["superseded_by"]
        self.assertEqual(later["note"], "changes.md")
        self.assertEqual(later["line_id"], ack["written"][0]["line_id"])
        self.assertEqual(answer, self.cli(READER, 1))
        self.assertNotIn("Friday", json.dumps(answer))

        for server in self.reader, self.writer:
            self.assertEqual(server.close(), 0)
        handoff.rebuild(BINARY, self.root)

        def files():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = files()
        self.assertEqual(answer, self.check())
        self.assertEqual(files(), before)

    def test_access_and_absence(self):
        missing = {"status": "unavailable", "changes": []}
        self.assertEqual(self.cli(["--as", "person:bob"], 2), missing)
        self.packet["evidence"].append(dict(self.loc, note="missing.md"))
        self.assertEqual(self.check(), missing)
        self.packet["evidence"].pop()
        self.assertEqual(self.check()["status"], "proceed")
        self.case["people"]["alice"]["teams"] = []
        (self.root / "exograph.toml").write_text(handoff.config(self.case))
        self.assertEqual(self.check(), missing)

    def test_future_correction_even_with_a_fixed_end(self):
        self.note = "trial.md"
        self.append(self.note, "Trial", self.original, effective_from="2000", effective_to="2099")
        loc = self.read()["lines"][0]["loc"]
        self.packet["evidence"] = [loc]
        self.assertEqual(self.check()["status"], "proceed")
        self.append("future.md", "Future", self.correction["lines"][0], effective_from="2098",
                    text=f"New trial [[Trial#^{loc['line_id']}]]")
        result = self.check()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["changes"][0]["reasons"], ["superseded"])

    def test_revisions(self):
        other = {k: v for k, v in self.unrelated.items() if k != "key"}
        self.call(self.writer, "note_append", note=self.note, expected_checksum=self.loc["checksum"],
                  observations=[other])
        first = self.read()["lines"][0]["loc"]
        self.assertEqual(first, dict(self.loc, checksum=first["checksum"]))
        change, = self.check()["changes"]
        self.assertEqual(change, dict(ref=self.loc, checksum=first["checksum"], reasons=["revision"]))
        self.packet["evidence"] = [first]

        source = self.case["sources"][0]["path"]
        pin = self.call(self.reader, "read", note=source)["loc"]
        self.packet["evidence"].append(pin)
        self.assertEqual(self.check()["status"], "proceed")
        vault = self.root / "vaults" / VAULT
        for path in source, self.note:
            file = vault / path
            file.write_text(file.read_text().replace("Thursday", "Sunday"))
        result = self.check()
        self.assertEqual(result["status"], "review")
        self.assertEqual([c["ref"] for c in result["changes"]], [first, pin])
        for change in result["changes"]:
            self.assertNotEqual(change["checksum"], change["ref"]["checksum"])

    def test_expiry_and_withdrawal(self):
        self.note = "temporary.md"
        self.append(self.note, "Temporary", self.original, effective_from="2000", effective_to="2001")
        self.packet["evidence"] = [self.read()["lines"][0]["loc"]]
        self.assertIn("expired", self.check()["changes"][0]["reasons"])
        self.note = "proposal.md"
        self.append(self.note, "Proposal", self.original, effective_from="2099")
        loc = self.read()["lines"][0]["loc"]
        self.packet["evidence"] = [loc]
        self.assertIn("not_yet_valid", self.check()["changes"][0]["reasons"])
        self.append("withdraw.md", "Withdrawal", self.correction["lines"][0],
                    text=f"Withdraw proposal [[Proposal#^{loc['line_id']}]]")
        self.assertIn("withdrawn", self.check()["changes"][0]["reasons"])


class Bounds(unittest.TestCase):
    def setUp(self):
        self.ref = dict(vault=VAULT, note="plan.md", lines=[4, 4],
                        checksum="sha256:" + "a" * 64, line_id="b" * 12)
        self.line = {"loc": self.ref, "valid": {"from": "2000-01"},
                     "sources": [], "anchors": [], "pointers": []}
        self.body = dict(vaults=[VAULT], truncated=False, lines=[self.line],
                         loc={k: v for k, v in self.ref.items() if k != "line_id"})

    def check(self, **fields):
        return action_check.check({"scope": SCOPE, "evidence": [self.ref], **fields},
                                  root="root", actor="person:alice", scope=SCOPE, vault=VAULT)

    @patch("subprocess.run")
    def test_bad_handoffs_do_not_read(self, run):
        for fields in (dict(scope="schedule Spruce"), dict(evidence=[]),
                       dict(expires="2026-02-30"),
                       dict(evidence=[self.ref] * (action_check.MAX_REFS + 1)),
                       dict(evidence=[dict(self.ref, vault="org")]),
                       dict(evidence=[dict(self.ref, lines=[4, 5])]),
                       dict(evidence=[dict(self.ref, note="../escape.md")]),
                       dict(actor="person:bob"), dict(binary="run me")):
            self.assertEqual(self.check(**fields)["status"], "unavailable")
        run.assert_not_called()

    @patch("subprocess.run")
    def test_only_bounded_reads_and_no_fallback(self, run):
        run.return_value.stdout = json.dumps(self.body)
        self.assertEqual(self.check(expires=date.today().isoformat())["status"], "review")
        self.assertEqual(self.check()["status"], "proceed")
        for call in run.call_args_list:
            command, = call.args
            self.assertEqual(command[:-1], ["exograph", "call", "--root", "root",
                                           "--as", "person:alice", "read"])
            self.assertEqual(json.loads(command[-1])["lines"], [4, 4])
            self.assertLessEqual(call.kwargs["timeout"], action_check.SECONDS)
        run.side_effect = subprocess.TimeoutExpired("read", 10)
        self.assertEqual(self.check()["status"], "unavailable")
        self.assertEqual(run.call_count, 3)

    @patch("subprocess.run")
    def test_incomplete_or_inconsistent_read(self, run):
        for change in (dict(cut=True), dict(truncated=True), dict(lines=[]),
                       dict(lines=[dict(self.line, cut=True)]),
                       dict(lines=[dict(self.line, loc=dict(self.ref, line_id="c" * 12))]),
                       dict(lines=[dict(self.line, valid={})]),
                       dict(lines=[dict(self.line, superseded_by=[self.ref])]),
                       dict(loc=dict(self.body["loc"], note="other.md")),
                       dict(vaults=["org"])):
            run.return_value.stdout = json.dumps(dict(self.body, **change))
            self.assertEqual(self.check()["status"], "unavailable")

    @patch("subprocess.run")
    def test_direct_replacements_stay_in_scope_and_within_budget(self, run):
        for by in ([dict(self.ref, vault="org")], [self.ref] * (action_check.MAX_REFS + 1)):
            self.line["superseded_by"] = by
            self.body["superseded"] = [dict(line=4, by=by)]
            run.return_value.stdout = json.dumps(self.body)
            self.assertEqual(self.check(), {"status": "unavailable", "changes": []})

    @patch("subprocess.run")
    def test_drift_and_unresolved_citation(self, run):
        self.line["anchors"] = [{"drift": "gone"}]
        self.line["sources"] = [{"resolved": False}]
        run.return_value.stdout = json.dumps(self.body)
        result = self.check()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["changes"][0]["reasons"], ["unresolved", "drift"])


if __name__ == "__main__":
    unittest.main()
