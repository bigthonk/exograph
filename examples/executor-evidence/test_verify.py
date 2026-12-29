"""Replay public measurements offline. No Factory checkout or executor required."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verify import REQUEST, verify


HERE = Path(__file__).resolve().parent
READER = HERE.parents[1] / "eval/exploration_handoff/reader.py"
FIXTURES = HERE / "fixtures"
COMPARISON = (FIXTURES / "comparison.json").read_bytes()
RECEIPT = (FIXTURES / "receipt.json").read_bytes()
REF = json.loads(RECEIPT)["result"]["result_refs"][0]
BUNDLE = (FIXTURES / (REF + ".json")).read_bytes()
UNKNOWN = {"status": "unknown", "view": {"complete": False, "findings": []}}


def encode(value):
    return json.dumps(value).encode()


class Replay(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.path = self.home / "resolved.json"
        self.path.write_bytes(BUNDLE)
        self.path.chmod(0o600)

    def process(self, script, data, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-IB", str(script), *args], cwd=self.home,
            input=data, capture_output=True, timeout=10, env={"HOME": str(self.home)})
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.returncode, code)
        return json.loads(proc.stdout)

    def reader(self, report):
        return self.process(READER, encode(report["view"]))

    def test_fresh_processes_replay_without_work_or_adoption(self):
        for arm in ("retry", "read_first"):
            args = ("--trust-result", "--fixture", arm)
            report = self.process(HERE / "verify.py", COMPARISON, *args)
            self.assertEqual(report, self.process(HERE / "verify.py", COMPARISON, *args))
            source = report["source"]
            row = json.loads(COMPARISON)[arm]
            self.assertEqual(source["request_id"], row["request_id"])
            self.assertEqual(source["write_ids"], [w["write_id"] for w in row["evidence"]["writes"]])
            self.assertEqual(source["scope"], row["scope"])
            answer = self.reader(report)
            if arm == "retry":
                self.assertEqual(source["counts"], [1, 2, 2])
                self.assertEqual(answer, dict(basis="supported", recommendation="check first",
                                              citation=source))
            else:
                self.assertEqual(source["counts"], [1, 1, 1])
                self.assertEqual(report["status"], "control")
                self.assertIsNone(answer["citation"])
                self.assertEqual(answer["recommendation"], "defer")
        self.assertEqual(list(self.home.iterdir()), [self.path])

    def test_export_after_cleanup(self):
        args = ("--trust-result", "--fixture", "retry", "--evidence", str(self.path))
        report = self.process(HERE / "verify.py", RECEIPT, *args)
        self.assertEqual(report["result"], json.loads(RECEIPT)["result"])
        self.assertEqual(report["source"]["result_ref"], REF)
        self.assertEqual(report["source"]["attempt_id"], report["result"]["attempt_id"])
        self.assertEqual(self.reader(report)["citation"], report["source"])
        self.assertEqual(self.path.read_bytes(), BUNDLE)
        self.path.unlink()
        missing = self.process(HERE / "verify.py", RECEIPT, *args, code=1)
        self.assertEqual(missing, UNKNOWN)
        self.assertEqual(self.reader(missing)["basis"], "incomplete")

    def test_published_request_and_result_fit_the_existing_history(self):
        exploration = HERE.parent / "exploration"
        snapshot = json.loads((exploration / "sample.json").read_bytes())
        proposer = exploration / "explore.py"
        original = self.process(proposer, encode(snapshot))
        self.assertEqual(original["candidates"][0]["request"], REQUEST)
        result = verify(COMPARISON, fixture="retry", trusted=True)["result"]
        snapshot["readable_context_refs"] = result["result_refs"]
        snapshot["history"] = [dict(request=REQUEST, result=result, closed_seq=9)]
        checked = self.process(proposer, encode(snapshot))
        self.assertEqual(checked["coverage"], "complete")
        self.assertEqual(checked["prior"][0]["result_refs"], result["result_refs"])
        self.assertNotIn(REQUEST["test_id"], [p["request"]["test_id"] for p in checked["candidates"]])

    def test_explicit_trust_before_io(self):
        with patch("os.open", side_effect=AssertionError), patch("subprocess.run", side_effect=AssertionError):
            for trust in (False, 1, "true"):
                report = verify(RECEIPT, fixture="retry", evidence=self.path, trusted=trust)
                self.assertEqual(report, UNKNOWN)
            self.assertEqual(verify(COMPARISON, fixture="retry"), UNKNOWN)
            self.assertEqual(verify(COMPARISON, fixture="retry", trusted=True)["status"], "verified")

    def test_only_the_approved_note_operation(self):
        data = json.loads(COMPARISON)
        self.assertEqual(data["file"]["status"], "measured")
        for wrong in ("file", "read_first"):
            self.assertEqual(verify(encode(data[wrong]), fixture="retry", trusted=True), UNKNOWN)
            swapped = dict(data, retry=data[wrong])
            self.assertEqual(verify(encode(swapped), fixture="retry", trusted=True), UNKNOWN)
        self.assertEqual(verify(RECEIPT, fixture="read_first", evidence=self.path, trusted=True), UNKNOWN)

    def test_malformed_or_incomplete_report(self):
        row = json.loads(COMPARISON)["retry"]
        for path, wrong in [
                (["status"], "outage"), (["request_id"], "other"), (["max_attempts"], True),
                (["max_attempts"], 2), (["budget", "attempt_seconds"], 61),
                (["scope", "operation"], "exclusive_file_create"),
                (["scope", "retry_policy"], "read_before_retry"),
                (["scope", "implementation_revision"], "other"),
                (["scope", "durability_boundary"], "closed_file_readback"),
                (["sources", 1, "revision"], "stale"), (["copies"], 1),
                (["observation"], "single_save"), (["evidence", "vault"], "team/other"),
                (["evidence", "note"], "../retry.md"), (["evidence", "retry"], "already_present"),
                (["evidence", "writes"], row["evidence"]["writes"][:1]),
                (["evidence", "retry_line_id"], "a" * 12),
                (["evidence", "rebuilt_checksum"], None)]:
            with self.subTest(path=path):
                changed = deepcopy(row)
                part = changed
                for key in path[:-1]:
                    part = part[key]
                part[path[-1]] = wrong
                self.assertEqual(verify(encode(changed), fixture="retry", trusted=True), UNKNOWN)
        for bad in (COMPARISON[:-10], b'{"retry":null,' + COMPARISON[1:], b"[" * 2000,
                    b"\xff", b"null", b"NaN", COMPARISON + b" " * 33000):
            self.assertEqual(verify(bad, fixture="retry", trusted=True), UNKNOWN)

    def export(self, bundle, outcome="supported"):
        # Even a new trusted digest must not disguise a wrong measurement.
        data = encode(bundle)
        self.path.write_bytes(data)
        receipt = json.loads(RECEIPT)
        receipt["digest"] = "sha256:" + sha256(data).hexdigest()
        receipt["result"]["outcome"] = outcome
        return verify(encode(receipt), fixture="retry", evidence=self.path, trusted=True)

    def test_stages_and_journal_must_agree_even_with_matching_digest(self):
        original = json.loads(BUNDLE)
        for stage in ("before_retry", "retry", "rebuild"):
            changed = deepcopy(original)
            del changed[stage]
            self.assertEqual(self.export(changed), UNKNOWN)
        before = original["before_retry"]
        for key, value in [
                ("write_id", before["first"]["write_id"]), ("write_id", before["seed"]["write_id"]),
                ("number", 13), ("line", before["first"]["line"] + " extra"),
                ("before", before["seed"]["after"]), ("after", before["first"]["after"])]:
            changed = deepcopy(original)
            changed["retry"]["additional_writes"][0][key] = value
            self.assertEqual(self.export(changed), UNKNOWN)
        for key, value in [
                ("attempt_id", "a" * 32), ("result_ref", "b" * 32),
                ("request", dict(original["request"], max_attempts=2)),
                ("request", dict(original["request"], hypotheses=[])),
                ("target", dict(original["target"], note="other.md")),
                ("rebuild", dict(original["rebuild"], header="")),
                ("retry", dict(original["retry"], additional_writes=[]))]:
            self.assertEqual(self.export(dict(original, **{key: value})), UNKNOWN)
        self.assertEqual(self.export(original, "refuted"), UNKNOWN)

    def test_single_save_requires_a_submitted_retry(self):
        bundle = json.loads(BUNDLE)
        bundle["retry"]["additional_writes"] = []
        bundle["rebuild"]["checksum"] = bundle["before_retry"]["first"]["after"]
        report = self.export(bundle, "refuted")
        self.assertEqual(report["source"]["counts"], [1, 1, 1])
        self.assertEqual(self.reader(report)["basis"], "refuted")
        bundle["retry"]["action"] = "already_present"
        self.assertEqual(self.export(bundle, "refuted"), UNKNOWN)

    def test_private_local_resolution_only(self):
        def check():
            self.assertEqual(verify(RECEIPT, trusted=True, fixture="retry", evidence=self.path), UNKNOWN)

        self.path.write_bytes(BUNDLE + b" ")
        check()
        self.path.write_bytes(BUNDLE)
        self.path.chmod(0o644)
        check()
        self.path.chmod(0o600)
        saved = self.home / "saved"
        os.link(self.path, saved)
        check()
        self.path.unlink()
        self.path.symlink_to(saved)
        check()
        self.path.unlink()
        os.mkfifo(self.path)
        check()
