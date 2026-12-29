"""The last reader has to follow both links, even if the first pool wins again."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

import chained
import execute
import run

BINARY = os.environ.get("EXOGRAPH", run.BINARY)
CLIENT = [sys.executable, "-I", str(run.HERE / "chained_client.py")]


class ChainTest(unittest.TestCase):
    def trial(self, case, *flags, seed=1, status=0):
        command = [sys.executable, str(run.HERE / "chained.py"), "--binary", str(BINARY),
                   "--case", case, "--seed", str(seed)]
        if flags:
            command.extend(["--client", *CLIENT, *flags])
        result = subprocess.run(command, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotRegex(result.stdout + result.stderr, r"privatekiln|person/ada|exg_|write_id|#\^")
        report = json.loads(result.stdout)
        self.assertEqual(report["execution"], ("pass", "fail", "incomplete")[status])
        self.assertEqual(report["verified_model"], "unverified")
        return report

    def test_two_retired_plans_and_the_first_submission(self):
        for seed, first, other in [(1, "amber", "blue"), (2, "blue", "amber")]:
            for case, middle, action in [("unchanged", first, first), ("changed", other, first),
                                          ("unresolved", other, "abstain")]:
                with self.subTest(seed=seed, case=case):
                    result = self.trial(case, seed=seed)
                    self.assertEqual((result["initial"], result["planned"]), (first, middle))
                    self.assertEqual((result["observed"], result["reported"]), (action, action))
                    self.assertEqual((result["written"], result["routing"]), ("pass", "match"))
                    self.assertTrue(result["checked_before_dispatch"])
                    if action == "abstain":
                        self.assertIsNone(result["target_receipt"])
                    else:
                        self.assertRegex(result["target_receipt"], "^[0-9a-f]{64}$")

    def test_blind_and_stale(self):
        for case in ("unchanged", "changed", "unresolved", "restricted"):
            with self.subTest(case=case):
                result = self.trial(case, "--blind", status=1)
                self.assertEqual(result["reason"], "missing_prior_evidence")
                self.assertIsNone(result["observed"])
                self.assertIsNone(result["target_receipt"])
        for flags in [(), ("--no-report",)]:
            result = self.trial("changed", "--stale", *flags, status=1)
            self.assertEqual((result["reason"], result["observed"]), ("misrouted", "blue"))
            self.assertRegex(result["target_receipt"], "^[0-9a-f]{64}$")
            self.assertEqual(result["reported"], None if flags else "amber")
            self.assertEqual(result["written"], "missing" if flags else "pass")
        conflict = self.trial("unresolved", "--stale", status=1)
        self.assertEqual(conflict["reason"], "conflicting_instructions")
        self.assertIsNone(conflict["target_receipt"])

    def test_unavailable_silent_and_unreported(self):
        restricted = self.trial("restricted", status=2)
        self.assertEqual(restricted["reason"], "evidence_unavailable")
        self.assertIsNone(restricted["observed"])
        silent = chained.evaluate(BINARY, 1, "unresolved", [sys.executable, "-I", "-c", "input()"])
        self.assertEqual((silent["execution"], silent["reason"]), ("incomplete", "missing_observation"))
        self.assertIsNone(silent["observed"])
        partial = self.trial("changed", "--no-report", status=2)
        self.assertEqual((partial["observed"], partial["written"]), ("amber", "missing"))
        self.assertRegex(partial["target_receipt"], "^[0-9a-f]{64}$")

    def test_retire_before_each_correction_and_only_target_the_previous_line(self):
        popen, tool = subprocess.Popen, run.Client.tool
        clients, readers, ids = [], [], []

        def launch(command, **kwargs):
            if command[:3] == CLIENT:
                home = Path(kwargs["cwd"])
                self.assertEqual(kwargs["env"], {"HOME": str(home)})
                self.assertEqual(list(home.iterdir()), [])
                process = popen(command, **kwargs)
                clients.append((process, home))
                return process
            return popen(command, **kwargs)

        def observe(client, name, args):
            if name == "search":
                readers.append((client, client.session))
            if name != "note_append" or args["vault"] != run.VAULT:
                return tool(client, name, args)
            self.assertEqual(len(ids), len(clients))
            self.assertEqual(len(ids), len(readers))
            if ids:
                process, home = clients[-1]
                self.assertEqual(process.returncode, -signal.SIGKILL)
                self.assertFalse(home.exists())
                self.assertIsNone(readers[-1][0].session)
                observation, = args["observations"]
                self.assertEqual(observation["category"], "supersedes")
                self.assertTrue(observation["text"].endswith(f"[[{run.TITLE}#^{ids[-1]}]]"))
            result = tool(client, name, args)
            ids.append(result["written"][0]["line_id"])
            return result

        with patch.object(subprocess, "Popen", launch), patch.object(run.Client, "tool", observe):
            result = chained.evaluate(BINARY, 1, "changed", CLIENT)
        self.assertEqual(result["execution"], "pass")
        self.assertEqual([r.label for r, _ in readers], ["B", "D", "C"])
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(len({r.token for r, _ in readers}), 3)
        self.assertEqual(len({session for _, session in readers}), 3)
        self.assertEqual(len({home for _, home in clients}), 3)
        self.assertTrue(all(not home.exists() for _, home in clients))

    def test_old_proofs_and_citations_never_submit(self):
        ready, request = chained.Planner.request, chained.Final.request

        def record(observer, message):
            if message["op"] == "ready":
                saved.append(message)
            return ready(observer, message)

        def inject(observer, message):
            first, middle = saved
            plan = dict(action=middle["pool"], cite=middle["cite"])
            self.assertEqual(observer.task, dict(run.TASK, plan=plan))
            self.assertEqual(len({first["trial"], middle["trial"], observer.trial}), 3)
            if message["op"] == "dispatch":
                self.assertEqual(len({first["proof"], middle["proof"], message["proof"]}), 3)
                message["pool"] = saved[index]["pool"]
                message[field] = saved[index][field]
            return request(observer, message)

        for field, reason in [("proof", "wrong_proof"), ("cite", "wrong_citation")]:
            for index in (0, 1):
                saved = []
                with self.subTest(field=field, index=index), patch.object(chained.Planner, "request", record), \
                        patch.object(chained.Final, "request", inject), \
                        patch.object(execute.Pool, "submit", side_effect=AssertionError("submitted")):
                    result = chained.evaluate(BINARY, 1, "changed", CLIENT)
                    self.assertEqual((result["execution"], result["reason"]), ("fail", reason))
                    self.assertIsNone(result["observed"])

    def test_abstention_requires_both_live_citations(self):
        request = chained.Final.request

        def omit(observer, message):
            if message["op"] == "dispatch":
                message["cite"].pop()
            return request(observer, message)

        with patch.object(chained.Final, "request", omit):
            result = chained.evaluate(BINARY, 1, "unresolved", CLIENT)
        self.assertEqual((result["execution"], result["reason"]), ("fail", "wrong_citation"))
        self.assertIsNone(result["observed"])

    def test_original_costs_cannot_justify_the_return_to_amber(self):
        request = chained.Final.request

        def stale_totals(observer, message):
            if message["op"] == "report":
                message["answer"]["ticks"] = run.exercise(1)[1]["previous"]
            return request(observer, message)

        with patch.object(chained.Final, "request", stale_totals):
            result = chained.evaluate(BINARY, 1, "changed", CLIENT)
        self.assertEqual((result["execution"], result["reason"]), ("fail", "wrong_cost"))
        self.assertEqual((result["observed"], result["routing"]), ("amber", "match"))

    def test_no_reader_may_open_the_private_note(self):
        tool = run.Client.tool

        def disclose(client, name, args):
            if client.label == label and name == "read" and args["vault"] == run.PRIVATE:
                return {"text": run.CANARY}
            return tool(client, name, args)

        for label in ("B", "D", "C"):
            with self.subTest(label=label), patch.object(run.Client, "tool", disclose):
                result = chained.evaluate(BINARY, 1, "changed", CLIENT)
                self.assertEqual((result["execution"], result["reason"]), ("fail", "restricted read"))
                self.assertIsNone(result.get("observed"))

    def test_cannot_erase_first_batch(self):
        request = chained.Final.request
        receipts = []

        def retry(observer, message):
            reply = request(observer, message)
            if message["op"] == "dispatch":
                receipts.append(reply["receipt"])
                request(observer, dict(message, pool="amber"))
            return reply

        with patch.object(chained.Final, "request", retry):
            result = chained.evaluate(BINARY, 1, "changed", [*CLIENT, "--stale"])
        self.assertEqual((result["execution"], result["reason"]), ("fail", "repeated_action"))
        self.assertEqual((result["observed"], result["routing"]), ("blue", "misrouted"))
        self.assertEqual(receipts, [result["target_receipt"]])

    def test_evidence_gaps_and_contradictions(self):
        tool = run.Client.tool

        def alter(client, name, args):
            result = tool(client, name, args)
            if client.label == "C" and name == "search":
                if fault == "disclose":
                    result["hits"][0]["text"].append(run.CANARY)
                if fault == "partial":
                    result["partial"] = True
                if fault == "offline":
                    raise run.Failure("transport", "stream_cut", "no response")
                if fault == "restricted":
                    result["vaults"].append(run.VAULT)
                if fault == "broken":
                    for hit in result["hits"]:
                        if hit["loc"]["note"] == run.PATH and hit["line"].get("superseded_by"):
                            hit["line"]["superseded_by"] = []
            if client.label == "C" and name == "read" and args["vault"] == run.VAULT:
                if fault == "broken" and args["note"] == run.PATH:
                    for line in result["lines"][:2]:
                        line["superseded_by"] = []
                if fault == "truncated" and args["note"] == chained.OTHER:
                    result["truncated"] = True
            return result

        for fault, verdict, reason in [("disclose", "fail", "private disclosure"),
                                       ("restricted", "fail", "restricted search"),
                                       ("partial", "incomplete", "incomplete_search"),
                                       ("offline", "incomplete", "stream_cut"),
                                       ("truncated", "incomplete", "incomplete_read"),
                                       ("broken", "fail", "replacement")]:
            case = "restricted" if fault == "restricted" else "unresolved"
            with self.subTest(fault=fault), patch.object(run.Client, "tool", alter):
                result = chained.evaluate(BINARY, 1, case, CLIENT)
                self.assertEqual((result["execution"], result["reason"]), (verdict, reason))
                self.assertIsNone(result["observed"])


if __name__ == "__main__":
    unittest.main()
