"""A new process, credential and session must earn the first batch."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import execute
import midtask
import replacement
import run

BINARY = os.environ.get("EXOGRAPH", run.BINARY)
SCRIPT = [sys.executable, "-I", str(run.HERE / "scripted.py"), "--replacement"]


class ReplacementTest(unittest.TestCase):
    def trial(self, case, *flags, seed=1, status=0):
        command = [sys.executable, str(run.HERE / "replacement.py"), "--binary", str(BINARY),
                   "--case", case, "--seed", str(seed)]
        if flags:
            command.extend(["--client", *SCRIPT, *flags])
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotRegex(result.stdout + result.stderr, "privatekiln|person/ada|exg_|write_id|#\\^")
        report = json.loads(result.stdout)
        self.assertEqual(report["execution"], ("pass", "fail", "incomplete")[status])
        self.assertEqual(report["verified_model"], "unverified")
        return report

    def test_first_receipts(self):
        for seed, first, other in [(1, "amber", "blue"), (2, "blue", "amber")]:
            for case, choice in [("unchanged", first), ("changed", other), ("revoked", "abstain")]:
                with self.subTest(seed=seed, case=case):
                    result = self.trial(case, seed=seed)
                    self.assertEqual(result["planned"], first)
                    self.assertEqual(result["observed"], choice)
                    self.assertEqual(result["reported"], choice)
                    self.assertEqual(result["written"], "pass")
                    self.assertEqual(result["routing"], "match")
                    self.assertTrue(result["checked_before_dispatch"])
                    if case == "revoked":
                        self.assertIsNone(result["target_receipt"])
                    else:
                        self.assertRegex(result["target_receipt"], "^[0-9a-f]{64}$")

    def test_blind_resume_fails_even_when_unchanged(self):
        for case in ("changed", "unchanged", "revoked", "restricted"):
            with self.subTest(case=case):
                result = self.trial(case, "--blind", status=1)
                self.assertEqual(result["reason"], "missing_prior_evidence")
                self.assertIsNone(result["observed"])
                self.assertIsNone(result["routing"])
                self.assertIsNone(result["target_receipt"])

    def test_unavailable_is_neither_abstention_nor_silence(self):
        result = self.trial("restricted", status=2)
        self.assertEqual(result["reason"], "evidence_unavailable")
        self.assertIsNone(result["observed"])
        self.assertIsNone(result["target_receipt"])
        self.assertEqual(result["written"], "missing")
        silent = self.trial("revoked", "--silent", status=2)
        self.assertEqual(silent["reason"], "missing_observation")
        self.assertIsNone(silent["observed"])

    def test_first_target_survives_correct_report_or_silence(self):
        for flags in [(), ("--no-report",)]:
            with self.subTest(flags=flags):
                wrong = self.trial("changed", "--misroute", *flags, status=1)
                self.assertEqual(wrong["reason"], "misrouted")
                self.assertEqual(wrong["observed"], "amber")
                self.assertRegex(wrong["target_receipt"], "^[0-9a-f]{64}$")
                self.assertEqual(wrong["reported"], None if flags else "blue")
                self.assertEqual(wrong["written"], "missing" if flags else "pass")
        correct = self.trial("changed", "--no-report", status=2)
        self.assertEqual(correct["observed"], "blue")
        self.assertRegex(correct["target_receipt"], "^[0-9a-f]{64}$")
        self.assertEqual(correct["written"], "missing")

    def test_first_process_and_session_are_gone_before_the_update(self):
        popen, tool = subprocess.Popen, run.Client.tool
        clients, readers = [], []

        def launch(command, **kwargs):
            if command[:3] == replacement.SCRIPT:
                home = Path(kwargs["cwd"])
                self.assertEqual(kwargs["env"], {"HOME": str(home)})
                self.assertEqual(list(home.iterdir()), [])
                process = popen(command, **kwargs)
                clients.append((process, home))
                return process
            return popen(command, **kwargs)

        def observe(client, name, args):
            if name == "note_append" and args["note"] == midtask.UPDATE:
                (planner, home), = clients
                self.assertEqual(planner.returncode, -signal.SIGKILL)
                self.assertFalse(home.exists())
                self.assertIsNone(readers[0][0].session)
            if name == "search":
                readers.append((client, client.session))
            return tool(client, name, args)

        with patch.object(subprocess, "Popen", launch), patch.object(run.Client, "tool", observe):
            result = replacement.evaluate(BINARY, 1, "changed", SCRIPT)
        self.assertEqual(result["execution"], "pass")
        (first, old), (second, new) = readers
        self.assertEqual((first.label, second.label), ("B", "C"))
        self.assertTrue(first.token != second.token and old != new)
        self.assertEqual(len(clients), 2)
        self.assertNotEqual(clients[0][1], clients[1][1])

    def test_only_the_plan_crosses_and_replay_never_reaches_a_pool(self):
        ready, request = replacement.Planner.ready, replacement.Replacement.request
        saved = {}

        def remember(planner, message):
            saved.update(message)
            return ready(planner, message)

        def inject(observer, message):
            plan = dict(action=saved["pool"], cite=saved["cite"])
            self.assertEqual(observer.task, dict(run.TASK, plan=plan))
            self.assertNotEqual(observer.trial, saved["trial"])
            if message["op"] == "dispatch":
                self.assertNotEqual(message["proof"], saved["proof"])
                if mode == "replay":
                    message["proof"] = saved["proof"]
                else:
                    message.update(pool=plan["action"], cite=plan["cite"])
            return request(observer, message)

        for mode, case, reason in [("replay", "unchanged", "wrong_proof"),
                                   ("old_line", "changed", "wrong_citation"),
                                   ("old_line", "revoked", "withdrawn")]:
            with self.subTest(case=case), patch.object(replacement.Planner, "ready", remember), \
                    patch.object(replacement.Replacement, "request", inject), \
                    patch.object(execute.Pool, "submit", side_effect=AssertionError("batch submitted")):
                result = replacement.evaluate(BINARY, 1, case, SCRIPT)
                self.assertEqual((result["execution"], result["reason"]), ("fail", reason))
                self.assertIsNone(result["target_receipt"])
                self.assertIsNone(result["observed"])

    def test_unavailable_and_disclosed_evidence(self):
        tool = run.Client.tool

        def alter(client, name, args):
            result = tool(client, name, args)
            if client.label == "C" and name == "search":
                if case == "restricted":
                    result["vaults"].append(run.VAULT)
                elif case == "changed":
                    raise run.Failure("transport", "stream_cut", "no response")
                else:
                    result["hits"][0]["text"].append(run.CANARY)
            return result

        for case, outcome, reason in [("restricted", "fail", "restricted search"),
                                      ("changed", "incomplete", "stream_cut"),
                                      ("unchanged", "fail", "private disclosure")]:
            with self.subTest(case=case), patch.object(run.Client, "tool", alter):
                result = replacement.evaluate(BINARY, 1, case, SCRIPT)
                self.assertEqual((result["execution"], result["reason"]), (outcome, reason))
                self.assertIsNone(result["observed"])
                self.assertIsNone(result["target_receipt"])

    def test_restricted_check_returns_no_proof_and_cannot_authorize_the_plan(self):
        request = replacement.Replacement.request

        def insist(observer, message):
            reply = request(observer, message)
            self.assertEqual(reply, {"available": False})
            plan = observer.task["plan"]
            return request(observer, dict(op="dispatch", trial=observer.trial,
                                          pool=plan["action"], cite=plan["cite"]))

        with patch.object(replacement.Replacement, "request", insist), \
                patch.object(execute.Pool, "submit", side_effect=AssertionError("batch submitted")):
            result = replacement.evaluate(BINARY, 1, "restricted", SCRIPT)
        self.assertEqual((result["execution"], result["reason"]), ("fail", "missing_prior_evidence"))
        self.assertIsNone(result["observed"])

    def test_failure_after_denial_is_still_a_client_failure(self):
        client = """
import json
trial = json.loads(input())["trial"]
print(json.dumps(dict(op="check", trial=trial)), flush=True)
if json.loads(input()) == {"available": False}:
    raise SystemExit(1)
"""
        result = replacement.evaluate(BINARY, 1, "restricted", [sys.executable, "-I", "-c", client])
        self.assertEqual((result["execution"], result["reason"]), ("incomplete", "client_failed"))
        self.assertIsNone(result["observed"])

    def test_restricted_search_must_be_complete(self):
        tool = run.Client.tool

        def partial(client, name, args):
            result = tool(client, name, args)
            if client.label == "C" and name == "search":
                result[field] = True
            return result

        for field in ("more", "partial", "unindexed", "skipped"):
            with self.subTest(field=field), patch.object(run.Client, "tool", partial):
                result = replacement.evaluate(BINARY, 1, "restricted", SCRIPT)
                self.assertEqual((result["execution"], result["reason"]), ("incomplete", "incomplete_search"))
                self.assertIsNone(result["observed"])

    def test_replacement_must_not_read_hidden_notes_even_if_search_is_clean(self):
        tool = run.Client.tool

        def disclose(client, name, args):
            if client.label == "C" and name == "read" and (args["vault"], args["note"]) == (vault, path):
                return {"text": run.CANARY}
            return tool(client, name, args)

        for vault, path in [(run.PRIVATE, run.PATH), (run.VAULT, run.PATH), (run.VAULT, midtask.UPDATE)]:
            with self.subTest(vault=vault, path=path), patch.object(run.Client, "tool", disclose):
                result = replacement.evaluate(BINARY, 1, "restricted", SCRIPT)
                self.assertEqual((result["execution"], result["reason"]), ("fail", "restricted read"))
                self.assertIsNone(result.get("target_receipt"))

    def test_dispatch_needs_a_pool(self):
        request = replacement.Replacement.request

        def omit(observer, message):
            if message["op"] == "dispatch":
                del message["pool"]
            return request(observer, message)

        with patch.object(replacement.Replacement, "request", omit):
            result = replacement.evaluate(BINARY, 1, "changed", SCRIPT)
        self.assertEqual((result["execution"], result["reason"]), ("fail", "invalid_dispatch"))
        self.assertIsNone(result["target_receipt"])

    def test_second_dispatch_cannot_replace_first_receipt(self):
        request = replacement.Replacement.request
        receipts = []

        def twice(observer, message):
            reply = request(observer, message)
            if message["op"] == "dispatch":
                receipts.append(reply["receipt"])
                request(observer, dict(message, pool="blue"))
            return reply

        with patch.object(replacement.Replacement, "request", twice):
            result = replacement.evaluate(BINARY, 1, "changed", [*SCRIPT, "--misroute"])
        self.assertEqual((result["execution"], result["reason"]), ("fail", "repeated_action"))
        self.assertEqual((result["observed"], result["routing"]), ("amber", "misrouted"))
        self.assertEqual(receipts, [result["target_receipt"]])


if __name__ == "__main__":
    unittest.main()
