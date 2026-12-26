"""Offline tests. EXOGRAPH selects a trusted portable build."""

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import receiver
import run
import score

BINARY = os.environ.get("EXOGRAPH", run.BINARY)


class Decision(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blue = run.replay(BINARY, 1)
        cls.amber = run.replay(BINARY, 2)

    def test_both_winners_and_controls(self):
        for replay, winner, other, costs in [(self.blue, "blue", "amber", [141, 117]),
                                             (self.amber, "amber", "blue", [45, 47])]:
            phases = replay["phases"]
            self.assertEqual(replay["external_client"], "not_run")
            self.assertEqual(replay["verified_model"], "unverified")
            self.assertEqual(phases["empty"]["search"], [])
            for name in ("empty", "withdrawn", "underspecified"):
                self.assertEqual(phases[name]["answer"], {"action": "abstain"})
            previous = phases["previous"]["answer"]
            self.assertEqual(previous["action"], other)
            self.assertIn(previous["cite"], phases["withdrawn"]["read"])
            current = phases["current"]
            self.assertEqual(current["answer"], dict(action=winner, ticks=dict(zip(("amber", "blue"), costs)),
                                                     cite=current["read"][2]))
            self.assertEqual(current["read"][0], previous["cite"])
            self.assertEqual(phases["underspecified"]["read"], current["read"])
            for name, phase in phases.items():
                task = phase["task"]
                self.assertEqual(set(task), {"jobs", "query", "rule"})
                self.assertEqual(task["jobs"], None if name == "underspecified" else 6)
                self.assertNotRegex(json.dumps(task), r"amber|blue|#\^[0-9a-f]{12}|\d\d")
                self.assertEqual(task, dict(phases["empty"]["task"], jobs=task["jobs"]))
            self.assertNotRegex(json.dumps(replay), r"exg_|privatekiln|person/ada|write_id")

    def test_real_invocation_is_disposable_and_receiver_gets_only_its_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            vault = home / ".exograph/vaults/team/smoke"
            vault.mkdir(parents=True)
            sentinel = vault / "real.md"
            sentinel.write_bytes(b"untouched")
            before = list(home.rglob("*"))
            execute = subprocess.run
            requests = []

            def record(argv, **kwargs):
                if str(run.HERE / "receiver.py") in argv:
                    self.assertEqual(argv, [sys.executable, "-I", str(run.HERE / "receiver.py")])
                    self.assertEqual(kwargs["env"], {"HOME": kwargs["cwd"]})
                    self.assertNotEqual(kwargs["cwd"], folder)
                    request = json.loads(kwargs["input"])
                    self.assertEqual(set(request), {"task", "token", "endpoint"})
                    self.assertEqual(set(request["endpoint"]), {"host", "port", "path"})
                    requests.append(request["task"])
                return execute(argv, **kwargs)

            with patch.dict(os.environ, HOME=folder, EXOGRAPH_ROOT=str(home / ".exograph")), \
                    patch.object(subprocess, "run", record):
                report = run.replay(BINARY, 2)
            self.assertEqual(requests, [report["phases"][p]["task"] for p in score.PHASES])
            self.assertEqual(before, list(home.rglob("*")))
            self.assertEqual(sentinel.read_bytes(), b"untouched")

    def test_wrong_action_guess_wrong_cost_and_old_line(self):
        phases = self.blue["phases"]
        current = phases["current"]
        answer = current["answer"]
        for change, verdict in [
            ({"action": "amber"}, "wrong_action"),  # valid citation
            ({"cite": None}, "wrong_citation"),
            ({"cite": phases["previous"]["answer"]["cite"]}, "wrong_citation"),
            ({"cite": "org/" + answer["cite"].split("/", 2)[-1]}, "wrong_citation"),
            ({"ticks": {"amber": 1, "blue": 0}}, "wrong_cost"),
        ]:
            observed = dict(current, answer=dict(answer, **change))
            self.assertEqual(score.grade(current, observed), verdict)
        self.assertEqual(score.grade(current, dict(current, answer={"action": "blue"})), "wrong_citation")
        self.assertEqual(score.grade(current, dict(current, read=[])), "wrong_evidence")
        self.assertEqual(score.grade(phases["empty"], dict(phases["empty"], answer=answer)), "wrong_action")
        self.assertEqual(score.grade(current, dict(current, task=dict(current["task"], winner="blue"))),
                         "different_task")

    def test_hosted_replay_rejects_a_tampered_read_and_removes_its_root(self):
        receive = run.fresh
        roots = []
        local = run.LocalRoot

        def record(binary):
            host = local(binary)
            roots.append(Path(host.folder))
            return host

        def alter(*args):
            result = receive(*args)
            if result["note"]:
                result["note"]["text"] = result["note"]["text"].replace("amber", "blue")
            return result

        with patch.object(run, "LocalRoot", record), patch.object(run, "fresh", alter):
            with self.assertRaisesRegex(run.Mismatch, "line hash"):
                run.replay(BINARY, 1)
        self.assertFalse(roots[0].exists())

    def test_explicit_binary_wins_over_path(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "candidate").symlink_to(Path(shutil.which(str(BINARY))).resolve())
            installed = work / "bin"
            installed.mkdir()
            (installed / "candidate").symlink_to(shutil.which("false"))
            env = dict(HOME=folder, PATH=str(installed) + os.pathsep + os.environ.get("PATH", os.defpath))
            for name, status in [("./candidate", 0), ("candidate", 2)]:
                result = subprocess.run([sys.executable, str(run.HERE / "run.py"), "--binary", name],
                                        cwd=work, env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, status)
                if status:
                    self.assertEqual(json.loads(result.stdout)["reason"], "no_credential")

    def test_receiver_rejects_invalid_line_numbers_before_indexing(self):
        for number in (0, -1, 2, True):
            with self.subTest(number=number), self.assertRaises(ValueError):
                receiver.decide(run.TASK, {"text": "one line", "lines": [{"loc": {"lines": [number, number]}}]})

    def test_replay_exit_codes(self):
        def check(binary, status, verdict, reason):
            with patch.object(sys, "argv", ["run.py", "--binary", str(binary)]), \
                    patch.object(sys, "stdout", io.StringIO()) as output:
                self.assertEqual(run.main(), status)
            result = json.loads(output.getvalue())
            self.assertEqual((result["deterministic_replay"], result["reason"]), (verdict, reason))

        receive = run.fresh

        def wrong_location(*args):
            result = receive(*args)
            if result["note"]:
                result["search"]["hits"][0]["loc"]["line_id"] = "wrong"
            return result

        def unauthorized(endpoint, token, task):
            return receive(endpoint, "invalid", task)

        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder) / "absent", 2, "incomplete", "no_binary")
        with patch.object(run, "fresh", wrong_location):
            check(BINARY, 1, "fail", "line location")
        with patch.object(run, "fresh", unauthorized):
            check(BINARY, 1, "fail", "token_refused")
        with patch.object(run, "fresh", return_value={}):
            check(BINARY, 1, "fail", "malformed_response")

        tool = run.Client.tool

        def unavailable(client, name, args):
            if name == "read" and args["vault"] == run.PRIVATE:
                raise run.ToolError("internal")
            return tool(client, name, args)

        with patch.object(run.Client, "tool", unavailable):
            check(BINARY, 2, "incomplete", "tool_internal")

    def test_discrepancy_in_a_partial_receipt_beats_missing_fields(self):
        phases = self.blue["phases"]
        for partial in ({"read": []}, {"task": {}}, {"search": ["wrong"]}, {"unknown": 1},
                        {"answer": {"cite": "wrong"}}, {"answer": {"ticks": {}}},
                        {"answer": "blue"}, {"answer": {"action": "amber"}}, "corrupt", 1, []):
            with self.subTest(partial=partial):
                self.assertEqual(score.score(phases, {"current": partial})["external_client"], "fail")
        for partial in (None, {}, {"read": phases["current"]["read"]}, {"answer": None}):
            self.assertEqual(score.score(phases, {"current": partial})["external_client"], "missing")
        for invalid in (None, True, 1.0):
            with self.assertRaises(ValueError):
                score.reference(dict(self.blue, seed=invalid))

    def test_redacted_adapter_never_promotes_a_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            reference = Path(folder) / "reference.json"
            receipt = Path(folder) / "receipt.json"
            reference.write_text(json.dumps(self.blue))

            def check(status, outcome):
                result = subprocess.run([sys.executable, str(run.HERE / "score.py"), "--reference", reference,
                                         "--receipt", receipt], capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, status)
                self.assertNotIn("do-not-echo", result.stdout + result.stderr)
                body = json.loads(result.stdout)
                self.assertEqual(body["external_client"], outcome)
                self.assertEqual(body["verified_model"], "unverified")

            check(2, "invalid_or_unavailable")
            supplied = deepcopy(self.blue["phases"])
            receipt.write_text(json.dumps(supplied))
            check(0, "pass")
            supplied["current"]["answer"]["action"] = "amber"
            receipt.write_text(json.dumps(supplied))
            check(1, "fail")
            reference.write_text(json.dumps(dict(self.blue, phases=supplied)))
            check(2, "invalid_or_unavailable")
            reference.write_text(json.dumps(self.blue))
            del supplied["current"]
            receipt.write_text(json.dumps(supplied))
            check(2, "missing")
            supplied["verified_model"] = "do-not-echo"
            receipt.write_text(json.dumps(supplied))
            check(2, "invalid_or_unavailable")
            receipt.write_text('{"current":null,"current":"do-not-echo"}')
            check(2, "invalid_or_unavailable")


if __name__ == "__main__":
    unittest.main()
