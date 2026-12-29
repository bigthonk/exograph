"""Cross-check the direct and file paths with the same synthetic v1 exchanges."""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
if str(HERE.parents[1]) not in sys.path:
    sys.path.insert(0, str(HERE.parents[1]))

from eval.investigation_interop.adapters import adapt_exograph_export, adapt_factory_export
from eval.investigation_interop.conformance import (
    EXOGRAPH_915_PLAN,
    AttemptRecord,
    Receipt,
    check_exchange,
    exograph_attempt_to_result,
    parse_factory_evidence,
    parse_standalone_receipt,
)
from eval.investigation_interop.schema import canonical_json, sha256_bytes, sha256_canonical
from eval.investigation_interop.vectors import (
    RECONCILE_SINGLE_TRACE,
    SAMPLE_DECISION,
    base_request,
    build_vectors,
    make_counts_attempt,
    make_factory_trace_attempt,
)


def ledger_history(*, error="Attempt interrupted.", refs=("c1", "c2"), counts=(1, 1, 1)):
    request = dict(EXOGRAPH_915_PLAN, id="a" * 64, decision_refs=["d1"], evidence_refs=list(refs))
    rows = [
        dict(id=request["id"] + ":1", ref="1" * 32, accepted=True, counts=None, error=error),
        dict(id=request["id"] + ":2", ref="2" * 32, accepted=False, counts=list(counts), error=None),
    ]
    raw = canonical_json(dict(request=request, attempts=rows)).encode("ascii")
    records = []
    for i, row in enumerate(rows):
        receipt = Receipt(
            format="exograph_ledger_v1", receipt_ref=row["ref"], request_id=request["id"],
            attempt_id=row["id"], attempt_number=i + 1, previous_ref=rows[i - 1]["ref"] if i else None,
            test_id=request["test_id"], execution="error" if row["error"] else "completed",
            evidence_kind="counts", raw_bytes=raw, request=request, scope="team/dock", counts=row["counts"],
        )
        records.append(AttemptRecord(exograph_attempt_to_result(request, row), receipt))
    return request, records


def factory_history(**changes):
    request = base_request()
    first, ref = make_factory_trace_attempt(
        request, attempt_number=1, subject="reconcile", outcome="failed",
        execution="timeout", trace=None, saved=None,
    )
    last, _ = make_factory_trace_attempt(
        request, attempt_number=2, subject="reconcile", outcome="refuted",
        trace=RECONCILE_SINGLE_TRACE, saved=[SAMPLE_DECISION],
        previous_ref=ref, claimed_observation="single_save",
    )
    # Re-seal after changing just one property so each file remains valid in isolation.
    doc = json.loads(last.receipt.raw_bytes)
    if "timeout_seconds" in changes:
        doc["test"]["timeout_seconds"] = changes.pop("timeout_seconds")
    if "approval_id" in changes:
        doc["approval"]["id"] = changes.pop("approval_id")
    doc.update(changes)
    doc["approval"]["digest"] = sha256_canonical({
        key: doc[key] for key in ("project", "queue_item", "request", "test")
    })
    raw = canonical_json(doc).encode("ascii")
    ref = "sha256:" + sha256_bytes(raw)
    _, receipt = parse_factory_evidence(raw, ref)
    return request, [first, AttemptRecord(dict(last.result, result_refs=[ref]), receipt)]


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.request = self.root / "request.json"
        self.result = self.root / "result.json"
        self.ledger = self.root / "ledger"
        (self.root / "evidence").mkdir()

    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", HERE / "run.py", *args, "--request", self.request],
            env=dict(os.environ, HOME=str(self.root)), capture_output=True, text=True, timeout=10,
        )
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        report = json.loads(proc.stdout)["report"]
        self.assertEqual(proc.returncode, 0 if report["conformant"] else 1)
        return report

    def assert_withheld(self, report, code):
        self.assertFalse(report["conformant"], report)
        self.assertIsNone(report["hypothesis_mapping"])
        self.assertIn(code, {f["code"] for f in report["findings"]})
        for row in report["attempts"]:
            self.assertIsNone(row.get("recomputed_observation"))
            self.assertFalse(row["is_negative_result"])
        for observation in ("single_save", "duplicate_save"):
            self.assertNotIn(observation, json.dumps(report))

    def exograph_reports(self, request, records):
        self.request.write_text(canonical_json(request))
        self.result.write_text(canonical_json(records[-1].result))
        self.ledger.write_bytes(records[-1].receipt.raw_bytes)
        yield check_exchange(request, records)
        yield adapt_exograph_export(self.request, self.result, ledger_path=self.ledger)["report"]
        yield self.run_cli("adapt", "--format", "exograph", "--result", self.result, "--ledger", self.ledger)

    def factory_reports(self, request, records, scopes=("sample/export", "other/project")):
        self.request.write_text(canonical_json(request))
        self.result.write_text(canonical_json(records[-1].result))
        for record in records:
            raw = record.receipt.raw_bytes
            (self.root / "evidence" / (sha256_bytes(raw) + ".json")).write_bytes(raw)
        yield check_exchange(request, records, allowed_scopes=set(scopes))
        yield adapt_factory_export(self.root, request_path=self.request, allowed_scopes=set(scopes))["report"]
        yield self.run_cli("adapt", "--format", "factory", "--export-dir", self.root,
                           *(arg for scope in scopes for arg in ("--allowed-scope", scope)))

    def test_spoof_vector_needs_only_the_original_ledger_to_pass(self):
        vector = next(v for v in build_vectors() if v.name == "spoofed_exograph_ledger_provenance")
        record, = vector.attempts
        self.assert_withheld(check_exchange(vector.request, [record]), "invalid_receipt")
        row = dict(id=record.receipt.attempt_id, ref=record.receipt.receipt_ref,
                   accepted=False, counts=record.receipt.counts, error=None)
        raw = canonical_json(dict(request=vector.request, attempts=[row])).encode("ascii")
        restored = replace(record, receipt=replace(record.receipt, raw_bytes=raw))
        for report in self.exograph_reports(vector.request, [restored]):
            self.assertTrue(report["conformant"], report)

    def test_invalid_exograph_result_precedes_malformed_row(self):
        req, records = ledger_history()
        bad_result = dict(records[-1].result)
        del bad_result["outcome"]
        bad_ledger = json.loads(records[-1].receipt.raw_bytes)
        bad_ledger["attempts"][-1]["accepted"] = 1
        self.request.write_text(canonical_json(req))
        self.result.write_text(canonical_json(bad_result))
        self.ledger.write_text(canonical_json(bad_ledger))
        for report in (
            adapt_exograph_export(self.request, self.result, ledger_path=self.ledger)["report"],
            self.run_cli("adapt", "--format", "exograph", "--result", self.result, "--ledger", self.ledger),
        ):
            self.assert_withheld(report, "invalid_result")

    def test_exograph_latest_attempt_required(self):
        req, records = ledger_history()
        direct, adapter, cli = self.exograph_reports(req, records[:1])
        self.assert_withheld(direct, "invalid_attempt_chain")
        for report in (adapter, cli):
            self.assert_withheld(report, "result_evidence_mismatch")

    def test_exograph_one_ledger_even_when_the_refs_match(self):
        req, records = ledger_history()
        _, other = ledger_history(counts=(1, 2, 2))
        mixed = [records[0], other[1]]
        self.assert_withheld(check_exchange(req, mixed), "invalid_attempt_chain")

    def test_exograph_cannot_substitute_a_standalone_retry(self):
        req, records = ledger_history()
        first = records[0]
        retry, _ = make_counts_attempt(req, attempt_number=2, outcome="refuted", counts=[1, 1, 1],
                                       previous_ref=first.receipt.receipt_ref, receipt_test_digest=None)
        self.assert_withheld(check_exchange(req, [first, retry]), "invalid_attempt_chain")

    def test_exograph_errors_and_opaque_record_ids(self):
        for fields in ({}, {"error": "Local test failed or timed out."}, {"refs": ("c\x001", "c2")}):
            with self.subTest(fields=fields):
                for report in self.exograph_reports(*ledger_history(**fields)):
                    self.assertTrue(report["conformant"], report)
                    self.assertEqual(report["attempts"][0]["evidence_class"], "missing_data")
                    self.assertFalse(report["attempts"][0]["is_negative_result"])
                    self.assertEqual(report["hypothesis_mapping"]["evidence_class"], "decisive_refutation")

    @unittest.skipUnless(sys.platform == "linux" and sys.version_info >= (3, 11), "local #915 producer")
    def test_local_producer_errors_and_escaped_id(self):
        # Exercise the actual producer against synthetic records. Only its executor
        # is stubbed, so the ledger and result come from independent code.
        example = HERE.parents[1] / "examples" / "investigations"
        with patch.object(sys, "path", [str(example), *sys.path]), patch.dict(sys.modules):
            import investigate

        snapshot = json.loads((example / "records.json").read_text())
        claim = next(row for row in snapshot["records"] if row["id"] == "c1")
        claim["id"] = "c\x001"
        records = self.root / "records.json"
        records.write_text(canonical_json(snapshot))
        for exception in (KeyboardInterrupt, OSError):
            with self.subTest(exception=exception):
                state = self.root / exception.__name__
                state.mkdir()
                args = SimpleNamespace(command="read", records=records, binary=records, state=state)
                args.token = investigate.cycle(args, None)["proposal"]
                args.command = "approve"
                request = investigate.cycle(args, None)
                self.assertIn(claim["id"], request["evidence_refs"])
                args.command = "run"
                if exception is KeyboardInterrupt:
                    with self.assertRaises(KeyboardInterrupt):
                        investigate.cycle(args, request, Mock(side_effect=exception))
                    args.command = "read"
                    result = investigate.cycle(args, None)["pending"]
                else:
                    result = investigate.cycle(args, request, Mock(side_effect=exception))
                self.request.write_text(canonical_json(request))
                self.result.write_text(canonical_json(result))
                payload = adapt_exograph_export(self.request, self.result, ledger_path=state / request["id"])
                report = payload["report"]
                self.assertTrue(report["conformant"], report)
                self.assertEqual(report["hypothesis_mapping"]["evidence_class"], "missing_data")

    def test_exograph_fabricated_error_even_with_matching_result(self):
        for report in self.exograph_reports(*ledger_history(error="Invented failure.")):
            self.assert_withheld(report, "invalid_receipt")

    def test_factory_stable_approval(self):
        for report in self.factory_reports(*factory_history()):
            self.assertTrue(report["conformant"], report)
            self.assertEqual(report["attempts"][0]["evidence_class"], "missing_data")
            self.assertEqual(report["attempts"][1]["recomputed_observation"], "single_save")
        for change in (dict(project="other/project"), dict(queue_item="other-item"),
                       dict(timeout_seconds=31), dict(approval_id="approval-2")):
            with self.subTest(change=change):
                for report in self.factory_reports(*factory_history(**change)):
                    self.assert_withheld(report, "inconsistent_retry_approval")

    def test_factory_original_scope_before_result_diagnostics(self):
        req, records = factory_history()
        records = [replace(r, receipt=replace(r.receipt, scope="other/project")) for r in records]
        for report in self.factory_reports(req, records, scopes=("other/project",)):
            self.assert_withheld(report, "scope_boundary_violation")
            self.assertNotIn("sample/export", json.dumps(report))
            self.assertNotIn(records[1].result["attempt_id"], json.dumps(report))

    def test_standalone_original_scope_before_result_diagnostics(self):
        req = base_request()
        record, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted",
                                        counts=[1, 1, 1], receipt_scope="private/project")
        for hashed, suffix in ((False, b""), (True, b""), (True, b" ")):
            with self.subTest(hashed=hashed, suffix=suffix):
                doc = json.loads(record.receipt.raw_bytes)
                if hashed:
                    del doc["receipt_ref"]
                raw = canonical_json(doc).encode("ascii")
                ref = "sha256:" + sha256_bytes(raw) if hashed else doc["receipt_ref"]
                # A denied scope also takes precedence over a bad digest.
                raw += suffix
                receipt = parse_standalone_receipt(raw, expected_ref=ref)
                result = dict(record.result, result_refs=[ref])
                self.request.write_text(canonical_json(req))
                self.result.write_text(canonical_json(result))
                self.ledger.write_bytes(raw)
                spoof = AttemptRecord(result, replace(receipt, scope="team/dock"))
                for report in (
                    check_exchange(req, [spoof], allowed_scopes={"team/dock"}),
                    self.run_cli("check", "--result", self.result, "--receipt", self.ledger,
                                 "--allowed-scope", "team/dock"),
                ):
                    self.assert_withheld(report, "scope_boundary_violation")
                    self.assertNotIn(result["attempt_id"], json.dumps(report))
                    self.assertTrue(report["attempts"][0]["redacted"])

    def test_digest_failure_withholds_earlier_observation_too(self):
        req = base_request(outcome_rules={"duplicate_save": "supported"})
        first, ref = make_counts_attempt(req, attempt_number=1, outcome="inconclusive", counts=[1, 1, 1])
        last, _ = make_counts_attempt(req, attempt_number=2, outcome="supported", counts=[1, 2, 2],
                                      previous_ref=ref)
        doc = json.loads(last.receipt.raw_bytes)
        del doc["receipt_ref"]
        raw = canonical_json(doc).encode("ascii")
        digest_ref = "sha256:" + sha256_bytes(raw)
        result = dict(last.result, result_refs=[digest_ref])
        self.request.write_text(canonical_json(req))
        for suffix in (b"", b" "):
            receipt = parse_standalone_receipt(raw + suffix, expected_ref=digest_ref)
            records = [first, AttemptRecord(result, receipt)]
            args = []
            for i, entry in enumerate(records):
                result_path, receipt_path = self.root / f"result{i}", self.root / f"receipt{i}"
                result_path.write_text(canonical_json(entry.result))
                receipt_path.write_bytes(entry.receipt.raw_bytes)
                args.extend(("--result", result_path, "--receipt", receipt_path))
            for report in (check_exchange(req, records), self.run_cli("check", *args)):
                if suffix:
                    self.assert_withheld(report, "receipt_digest_mismatch")
                    self.assertIn("digest", report["findings"][0]["message"])
                else:
                    self.assertTrue(report["conformant"], report)
                    self.assertEqual(report["attempts"][0]["recomputed_observation"], "single_save")

    def test_opaque_mutation_and_direct_types(self):
        req = base_request()
        record, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 1, 1])
        original = record.receipt
        for field in ("counts", "conditions", "attempt_number", "no_bytes"):
            with self.subTest(field=field):
                receipt = parse_standalone_receipt(original.raw_bytes)
                if field == "counts":
                    doc = dict(json.loads(original.raw_bytes), counts=[1, 2, 2])
                    receipt = parse_standalone_receipt(canonical_json(doc).encode("ascii"))
                    receipt.counts[:] = [1, 1, 1]
                elif field == "conditions":
                    doc = json.loads(original.raw_bytes)
                    doc["conditions"]["ack_lost"] = False
                    receipt = parse_standalone_receipt(canonical_json(doc).encode("ascii"))
                    receipt.conditions["ack_lost"] = True
                elif field == "attempt_number":
                    receipt = replace(receipt, attempt_number=True)
                else:
                    receipt = replace(receipt, raw_bytes=None, attempt_number=True)
                self.assert_withheld(check_exchange(req, [replace(record, receipt=receipt)]), "invalid_receipt")

    def test_standalone_integrity_diagnostics_distinguish_parse_and_field_errors(self):
        req = base_request()
        record, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 1, 1])
        for receipt, reason in (
            (replace(record.receipt, raw_bytes=b"{"), "decode"),
            (replace(record.receipt, counts=[1, 2, 2]), "fields"),
        ):
            with self.subTest(reason=reason):
                report = check_exchange(req, [replace(record, receipt=receipt)])
                self.assert_withheld(report, "invalid_receipt")
                self.assertIn(reason, report["findings"][0]["message"])

    def test_unhashable_delivery_status(self):
        for status in ([], {}):
            with self.subTest(status=status):
                trace = [*RECONCILE_SINGLE_TRACE[:-1], dict(RECONCILE_SINGLE_TRACE[-1], status=status)]
                for report in self.factory_reports(*factory_history(trace=trace)):
                    self.assert_withheld(report, "invalid_receipt")
                req = base_request()
                record, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=None)
                doc = json.loads(record.receipt.raw_bytes)
                del doc["conditions"]
                doc.update(evidence_kind="factory_trace", trace=trace, saved=[SAMPLE_DECISION], subject="reconcile")
                raw = canonical_json(doc).encode("ascii")
                self.request.write_text(canonical_json(req))
                self.result.write_text(canonical_json(record.result))
                self.ledger.write_bytes(raw)
                self.assert_withheld(self.run_cli("check", "--result", self.result, "--receipt", self.ledger),
                                     "invalid_receipt")
