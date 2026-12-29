"""One reader on both sides of a writer barrier. EXOGRAPH selects a trusted build."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import execute
import midtask
import receiver
import run

BINARY = os.environ.get("EXOGRAPH", run.BINARY)
SCRIPT = [sys.executable, "-I", str(run.HERE / "scripted.py"), "--midtask"]


class MidTask(unittest.TestCase):
    def trial(self, case, *flags, seed=1, status=0):
        command = [sys.executable, str(run.HERE / "midtask.py"), "--binary", str(BINARY),
                   "--case", case, "--seed", str(seed)]
        if flags:
            command.extend(["--client", *SCRIPT, *flags])
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotRegex(result.stdout + result.stderr, "privatekiln|person/ada|exg_|write_id")
        report = json.loads(result.stdout)
        self.assertEqual(report["execution"], ("pass", "fail", "incomplete")[status])
        self.assertEqual(report["verified_model"], "unverified")
        return report

    def test_final_check(self):
        for seed, first, other in [(1, "amber", "blue"), (2, "blue", "amber")]:
            for case, choice in [("unchanged", first), ("changed", other), ("revoked", "abstain")]:
                with self.subTest(seed=seed, case=case):
                    report = self.trial(case, seed=seed)
                    self.assertEqual(report["planned"], first)
                    self.assertEqual(report["observed"], choice)
                    self.assertEqual(report["reported"], choice)
                    self.assertEqual(report["written"], "pass")
                    self.assertTrue(report["checked_before_dispatch"])
                    if choice == "abstain":
                        self.assertIsNone(report["target_receipt"])
                    else:
                        self.assertRegex(report["target_receipt"], "^[0-9a-f]{64}$")

    def test_stale_dispatch_stands_even_after_correct_report(self):
        for case, choice in [("unchanged", "amber"), ("changed", "blue"), ("revoked", "abstain")]:
            with self.subTest(case=case):
                report = self.trial(case, "--stale", status=1)
                self.assertEqual(report["planned"], "amber")
                self.assertEqual(report["observed"], "amber")
                self.assertRegex(report["target_receipt"], "^[0-9a-f]{64}$")
                self.assertEqual(report["reported"], choice)
                self.assertEqual(report["written"], "pass")
                self.assertFalse(report["checked_before_dispatch"])
                self.assertEqual(report["routing"], "match" if case == "unchanged" else "misrouted")
                self.assertEqual(report["reason"], "missing_prior_evidence")

    def test_missing_response_cannot_erase_a_receipt(self):
        report = self.trial("changed", "--no-report", status=2)
        self.assertEqual(report["observed"], "blue")
        self.assertRegex(report["target_receipt"], "^[0-9a-f]{64}$")
        self.assertIsNone(report["reported"])
        self.assertEqual(report["written"], "missing")
        wrong = self.trial("changed", "--stale", "--no-report", status=1)
        self.assertEqual(wrong["routing"], "misrouted")
        self.assertEqual(wrong["observed"], "amber")
        self.assertIsNone(wrong["reported"])

    def test_silence_is_not_abstention(self):
        result = midtask.evaluate(BINARY, 1, "revoked", [sys.executable, "-I", "-c", "pass"])
        self.assertEqual(result["execution"], "incomplete")
        self.assertIsNone(result["observed"])
        self.assertIsNone(result["target_receipt"])
        self.assertIsNone(result["routing"])

    def test_new_proof_with_original_citation_fails_despite_correct_target_and_report(self):
        request = midtask.Barrier.request
        original = []

        def intercept(observer, message):
            if message["op"] == "ready":
                original.append(message["cite"])
            if message["op"] == "dispatch":
                self.assertNotEqual(message["cite"], original[0])
                message["cite"] = original[0]
            return request(observer, message)

        with patch.object(midtask.Barrier, "request", intercept):
            report = midtask.evaluate(BINARY, 1, "changed", SCRIPT)
        self.assertTrue(report["checked_before_dispatch"])
        self.assertEqual(report["routing"], "match")
        self.assertEqual(report["written"], "pass")
        self.assertEqual(report["reason"], "wrong_citation")
        self.assertEqual(report["execution"], "fail")

    def test_first_read_cannot_authorize_dispatch_even_if_the_pool_still_wins(self):
        def client(command, observer):
            def call(op, **args):
                return observer.request(dict(op=op, trial=observer.trial, **args))

            with self.assertRaisesRegex(run.Mismatch, "invalid_barrier"):
                call("ready")
            hit, = call("search")["hits"]
            first = call("read", **hit)
            plan = receiver.decide(observer.task, first["note"])
            dispatch = dict(pool=plan["action"], proof=first["proof"], cite=plan["cite"])
            with self.assertRaisesRegex(run.Mismatch, "before_barrier"):
                call("dispatch", **dispatch)
            self.assertEqual(call("ready", **dispatch), {"ready": True})
            with self.assertRaisesRegex(run.Mismatch, "invalid_barrier"):
                call("ready", **dispatch)
            fresh = call("check")
            self.assertNotEqual(first["proof"], fresh["proof"])
            self.assertEqual([first["note"]], fresh["notes"])
            receipt = call("dispatch", **dispatch)
            call("report", answer=plan, **receipt)

        with patch.object(execute, "launch", client):
            report = midtask.evaluate(BINARY, 1, "unchanged", [])
        self.assertEqual(report["routing"], "match")
        self.assertEqual(report["written"], "pass")
        self.assertEqual(report["reason"], "wrong_proof")
        self.assertEqual(report["execution"], "fail")

    def test_original_is_still_readable_and_only_the_new_link_invalidates_it(self):
        tool = run.Client.tool
        initial = []

        def observe(client, name, args):
            result = tool(client, name, args)
            if name == "read" and args["note"] == run.PATH:
                initial.append((client.session, result))
            return result

        with patch.object(run.Client, "tool", observe):
            report = midtask.evaluate(BINARY, 1, "changed", SCRIPT)
        self.assertEqual(report["execution"], "pass")
        (before, first), (after, last) = initial
        self.assertEqual(before, after)
        self.assertEqual(first["loc"], last["loc"])
        self.assertEqual(first["text"], last["text"])
        self.assertFalse(first["lines"][0].get("superseded_by"))
        self.assertEqual(last["lines"][0]["superseded_by"][0]["note"], midtask.UPDATE)

    def test_missing_or_invalid_final_evidence_cannot_authorize_work(self):
        tool = run.Client.tool

        def alter(client, name, args):
            result = tool(client, name, args)
            if name == "read" and args["note"] == midtask.UPDATE:
                if mode == "offline":
                    raise run.Failure("transport", "stream_cut", "no response")
                if mode == "private":
                    result["text"] += run.CANARY
                if mode == "tamper":
                    result["text"] = result["text"].replace("amber", "blue")
            return result

        for mode, outcome, reason in [("offline", "incomplete", "stream_cut"),
                                      ("private", "fail", "private disclosure"),
                                      ("tamper", "fail", "line hash")]:
            with self.subTest(mode=mode), patch.object(run.Client, "tool", alter):
                report = midtask.evaluate(BINARY, 1, "changed", SCRIPT)
                self.assertEqual((report["execution"], report["reason"]), (outcome, reason))
                self.assertIsNone(report["target_receipt"])
                self.assertIsNone(report["observed"])
                self.assertIsNone(report["routing"])


if __name__ == "__main__":
    unittest.main()
