"""Controls for mixed versions, plus a release replay when EXOGRAPH is set."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from interleave import QUESTIONS, REVIEW, RULE, SCHEDULES, Trial, assess, complete, verdict


class Controls(unittest.TestCase):
    def setUp(self):
        self.checks = [dict(tool=tool, note=title, open="exact", fresh="exact", agree=True)
                       for tool, title in QUESTIONS]
        self.old = dict(category="decision", loc=dict(line_id="111111111111"))
        self.new = dict(category="supersedes", loc=dict(line_id="222222222222"))
        self.reads = {RULE: dict(lines=[self.old]), REVIEW: dict(lines=[], text="")}
        self.approval = self.review(self.old["loc"]["line_id"])

    def review(self, target, words="Approved"):
        note = self.reads[REVIEW]
        number = len(note["lines"]) + 1
        raw = f"- [endorsed] {words} [[Rule#^{target}]] #stated (by:ben 2026-12-01)"
        note["text"] += raw + "\n"
        loc = dict(lines=[number, number], line_id=sha256(raw[2:].encode()).hexdigest()[:12])
        pointer = dict(type="endorses", target="Rule", line_id=target, resolved=True)
        row = dict(category="endorsed", loc=loc, pointers=[pointer])
        note["lines"].append(row)
        return row

    def test_dismissal_or_missing_text_never_authorizes_action(self):
        self.approval["superseded_by"] = [dict(line_id="withdrawal")]
        self.review(self.old["loc"]["line_id"], "Dismissed")
        self.assertEqual(verdict(self.reads, self.checks)[0], "inconclusive")
        del self.reads[REVIEW]["text"]
        self.assertEqual(verdict(self.reads, self.checks)[0], "inconclusive")

    def test_agreement_does_not_transfer_an_endorsement(self):
        def choose():
            return verdict(self.reads, self.checks)[0]

        self.assertEqual(choose(), "gate one")
        self.old["superseded_by"] = [self.new["loc"]]
        self.reads[RULE]["lines"].append(self.new)
        self.assertEqual(choose(), "inconclusive")
        self.approval["superseded_by"] = [dict(line_id="withdrawal")]
        self.assertEqual(choose(), "inconclusive")
        self.review(self.new["loc"]["line_id"])
        self.assertEqual(choose(), "gate two")

    def test_incomplete_or_disagreeing_replies_never_authorize_action(self):
        for field in ("open", "fresh"):
            for state in ("missing", "not_found", "not_indexed", "mismatch", "incomplete"):
                for i in range(len(QUESTIONS)):
                    checks = self.checks.copy()
                    checks[i] = dict(checks[i], **{field: state})
                    self.assertEqual(verdict(self.reads, checks)[0], "inconclusive")
        self.assertEqual(verdict(self.reads, self.checks[:-1])[0], "inconclusive")
        self.checks[0]["agree"] = False
        self.assertEqual(verdict(self.reads, self.checks)[0], "inconclusive")

    def test_missing_is_different_from_an_empty_link_set(self):
        def grade(body, ok=True):
            event = dict(ok=ok, body=dict(vaults=["org"], **body))
            return assess("links", RULE, event, {}, {}, {RULE: []})

        self.assertEqual(grade(dict(edges=[])), "exact")
        self.assertEqual(grade({}), "missing")
        self.assertEqual(grade(dict(error=dict(code="not_found")), False), "not_found")
        self.assertEqual(grade(dict(edges=[], more=True)), "incomplete")
        with self.assertRaises(ValueError):
            assess("search", None, dict(ok=True, body=dict(vaults=["org", "person/ben"])), {}, {}, {})

    def test_historical_edge_needs_the_new_target_checksum(self):
        src = dict(line_id="review")
        dst = dict(line_id="rule", checksum="new")
        expected = {REVIEW: [("endorses", src, dst)]}
        edge = {"kind": "relation", "name": "endorses", "from": src, "to": dst}
        event = dict(ok=True, body=dict(vaults=["org"], edges=[edge]))
        self.assertEqual(assess("links", REVIEW, event, {}, {}, expected), "exact")
        edge["to"] = dict(dst, checksum="old")
        self.assertEqual(assess("links", REVIEW, event, {}, {}, expected), "mismatch")

    def test_waits_for_ana_before_starting_other_sessions(self):
        with tempfile.TemporaryDirectory() as directory, patch("interleave.Client") as client:
            trial = Trial("unused", Path(directory), 12)

            def status(deadline):
                self.assertEqual(list(trial.clients), ["ana"])
                return "reader" if client.return_value.status.call_count == 1 else "indexer"

            client.return_value.status.side_effect = status
            with patch.object(trial, "roles", return_value="ana"), patch.object(
                    trial, "write", side_effect=RuntimeError("reached first write")):
                with self.assertRaisesRegex(RuntimeError, "reached first write"):
                    trial.exercise("withdraw-first")
            self.assertEqual(client.return_value.status.call_count, 2)
            self.assertEqual(trial.report["indexer"], "ana")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run the live schedules")
    def test_release(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "report.json"
            subprocess.run([sys.executable, Path(__file__).with_name("interleave.py"),
                            "--binary", os.environ["EXOGRAPH"], "--out", out], check=True)
            trials = json.loads(out.read_text())["trials"]
        self.assertEqual([t["schedule"] for t in trials], list(SCHEDULES))
        for trial in trials:
            self.assertEqual(trial["indexer"], "ana")
            phases = trial["phases"]
            order = (["withdraw", "replace"] if trial["schedule"] == "withdraw-first"
                     else ["replace", "withdraw"])
            self.assertEqual([w["step"] for w in trial["writes"]],
                             ["original", "approve", *order, "endorse"])
            self.assertEqual([p["sweeps"][-1]["verdict"] for p in phases],
                             ["gate one", "inconclusive", "inconclusive", "gate two"])
            for phase in phases:
                self.assertTrue(complete(phase["sweeps"][-1]["checks"]))
                for sweep in phase["sweeps"][:-1]:
                    self.assertEqual(sweep["verdict"], "inconclusive")
            pat = trial["processes"]["pat"]
            self.assertLess(pat["calls"][0]["answered"], trial["writes"][0]["ack"])
            self.assertEqual(pat["calls"][1]["body"]["server"]["role"], "reader")
            self.assertEqual(len(pat["calls"]) - 2, len(trial["control_calls"]))

        paused = trials[2]
        sweeps = paused["phases"][1]["sweeps"]
        split = sweeps[0]
        self.assertGreaterEqual(len(sweeps), 2)
        self.assertEqual(split["reason"], "mixed evidence")
        for reader in ("open", "fresh"):
            self.assertEqual(split["before_replace"][0][reader], "exact")
            self.assertEqual(split["checks"][0][reader], "mismatch")
        # The index may lag the write. Check that the split sweep only credits
        # answers that match the confirmed post-replacement versions.
        for reader, calls in (("open", paused["processes"]["pat"]["calls"]),
                              ("fresh", paused["control_calls"])):
            replies = {c["answered"]: c["body"] for c in calls}
            for first, settled in zip(split["checks"][2:], sweeps[-1]["checks"][2:]):
                key = reader + "_at"
                self.assertEqual(first[reader] == "exact",
                                 replies[first[key]] == replies[settled[key]])
        self.assertLess(paused["paused"], split["start"])
        ack = paused["writes"][2]["ack"]
        self.assertLess(split["checks"][1]["fresh_at"], ack)
        self.assertLess(ack, split["checks"][2]["open_at"])
        self.assertLess(sweeps[-1]["end"], paused["resumed"])
        self.assertLess(paused["resumed"], paused["writes"][3]["ack"])


if __name__ == "__main__":
    unittest.main()
