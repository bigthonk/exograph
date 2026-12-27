"""Colocated unit and integration tests for eval/investigation_interop."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.investigation_interop.adapters import (
    adapt_exograph_export,
    adapt_factory_export,
    build_compatibility_report,
)
from eval.investigation_interop.conformance import (
    AttemptRecord,
    check_exchange,
    parse_standalone_receipt,
)
from eval.investigation_interop.run import main as cli_main
from eval.investigation_interop.schema import (
    canonical_json,
    parse_json_bytes,
    read_safe_file,
    sha256_bytes,
    sha256_canonical,
    validate_request,
    validate_result,
)
from eval.investigation_interop.vectors import (
    ACK_KEPT_TRACE,
    CHANGED_SOURCES,
    CHANGED_TEST_DIGEST,
    PINNED_SOURCES,
    PINNED_TEST_DIGEST,
    RECONCILE_SINGLE_TRACE,
    SAMPLE_DECISION,
    base_request,
    make_counts_attempt,
    run_fixture_suite,
)

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BIN")

APPEND_AGAIN_DUP_TRACE = [
    {"event": "deliver", "number": 1, "record": SAMPLE_DECISION},
    {"event": "read", "records": 0},
    {"event": "saved", "record": "decision-1"},
    {"event": "ack", "state": "lost"},
    {"event": "delivered", "number": 1, "status": "unknown"},
    {"event": "deliver", "number": 2, "record": SAMPLE_DECISION},
    {"event": "read", "records": 1},
    {"event": "saved", "record": "decision-1"},
    {"event": "ack", "state": "received"},
    {"event": "delivered", "number": 2, "status": "saved"},
]


def _write_factory_export(
    root: Path,
    request: dict,
    attempts_spec: list[dict],
    *,
    project: str = "sample/export",
    queue_item: str = "settle-retry-question",
    sources: dict[str, str] | None = None,
) -> Path:
    """Create a synthetic Factory #110 export directory (result.json + evidence/<sha256>.json)."""
    root.mkdir(parents=True, exist_ok=True)
    ev_dir = root / "evidence"
    ev_dir.mkdir(exist_ok=True)
    src_map = sources if sources is not None else dict(PINNED_SOURCES)

    prev_ref: str | None = None
    last_result: dict | None = None
    for idx, spec in enumerate(attempts_spec, 1):
        test_block = {
            "id": request["test_id"],
            "subject": spec["subject"],
            "timeout_seconds": 30,
        }
        content = {
            "project": project,
            "queue_item": queue_item,
            "request": request,
            "test": test_block,
        }
        approval = {"id": "approval-1", "digest": sha256_canonical(content)}
        ev = {
            "version": 1,
            "project": project,
            "queue_item": queue_item,
            "request": request,
            "test": test_block,
            "approval": approval,
            "attempt": idx,
            "previous": prev_ref,
            "sources": src_map,
            "execution": spec["execution"],
            "trace": spec["trace"],
            "saved": spec["saved"],
            "observation": spec["observation"],
            "outcome": spec["outcome"],
            "limitations": spec["limitations"],
        }
        raw = canonical_json(ev).encode("ascii")
        digest_hex = sha256_bytes(raw)
        ref = f"sha256:{digest_hex}"
        (ev_dir / f"{digest_hex}.json").write_bytes(raw)
        prev_ref = ref
        last_result = {
            "version": 1,
            "request_id": request["id"],
            "attempt_id": f"{request['id']}:{idx}",
            "outcome": spec["outcome"],
            "result_refs": [ref],
            "limitations": spec["limitations"],
        }

    assert last_result is not None
    (root / "result.json").write_text(canonical_json(last_result), encoding="utf-8")
    return root


class FixtureConformanceSuiteTests(unittest.TestCase):
    def test_all_self_contained_vectors_pass_without_executing_subprocesses(self):
        with (
            patch("subprocess.run", side_effect=AssertionError("must never run subprocess")),
            patch("subprocess.Popen", side_effect=AssertionError("must never spawn process")),
            patch("os.system", side_effect=AssertionError("must never invoke shell")),
        ):
            summary = run_fixture_suite()

        self.assertEqual(summary["mode"], "fixture_conformance")
        self.assertTrue(summary["passed"], json.dumps(summary, indent=2))
        self.assertGreaterEqual(summary["total_vectors"], 27)
        self.assertEqual(summary["passed_vectors"], summary["total_vectors"])

        categories = {row["category"] for row in summary["vectors"]}
        for required in (
            "swapped_request_id",
            "wrong_condition",
            "duplicate_attempt",
            "inconclusive_evidence",
            "changed_test",
            "valid_retry",
            "hypothesis_mapping",
            "receipt_presence",
            "security_boundary",
        ):
            self.assertIn(required, categories)


class SchemaAndSecurityTests(unittest.TestCase):
    def test_strict_json_rejects_duplicate_keys_and_non_standard_numbers(self):
        with self.assertRaises(ValueError):
            parse_json_bytes(b'{"a": 1, "a": 2}')
        for bad in (b'{"a": NaN}', b'{"a": Infinity}', b'{"a": -Infinity}'):
            with self.assertRaises(ValueError):
                parse_json_bytes(bad)

    def test_request_and_result_reject_type_confusion_and_path_traversal(self):
        req = base_request()
        self.assertEqual(validate_request(req), [])

        for mutation in (
            {"version": True},
            {"version": 1.0},
            {"max_attempts": True},
            {"max_attempts": 0},
            {"hypotheses": []},
            {"hypotheses": ["Same", "Same "]},
            {"test_id": "../evil.py"},
            {"test_id": "retry_after_ack_loss && id"},
            {"decision_refs": ["/etc/passwd"]},
            {"evidence_refs": ["team/../secret"]},
            {"outcome_rules": {"duplicate_save": "failed"}},
            {"outcome_rules": {"unregistered_obs": "supported"}},
            {"extra_field": 1},
        ):
            bad = dict(req, **mutation)
            self.assertTrue(validate_request(bad), f"expected failure for {mutation}")

        res = {
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "supported",
            "result_refs": ["rcpt-1"],
            "limitations": ["synthetic"],
        }
        self.assertEqual(validate_result(res), [])

        for mutation in (
            {"version": True},
            {"outcome": "unknown"},
            {"result_refs": []},
            {"result_refs": ["../secret.json"]},
            {"result_refs": ["a/b"]},
            {"result_refs": ["dup", "dup"]},
            {"limitations": [""]},
        ):
            bad = dict(res, **mutation)
            self.assertTrue(validate_result(bad), f"expected failure for {mutation}")

    def test_request_id_with_colons_parses_attempt_number_safely(self):
        req = base_request(request_id="exograph:inv:2026:1")
        att, _ = make_counts_attempt(req, attempt_number=1, outcome="supported", counts=[1, 2, 2])
        report = check_exchange(req, [att])
        self.assertTrue(report["conformant"], report)
        self.assertEqual(report["hypothesis_mapping"]["decision_change_authorized"], False)

    def test_incomplete_retry_history_starting_at_attempt_two_is_rejected(self):
        req = base_request(request_id="inv-skip-1", max_attempts=2)
        att2, _ = make_counts_attempt(
            req,
            attempt_number=2,
            outcome="supported",
            counts=[1, 2, 2],
            previous_ref="rcpt-hidden-1",
        )
        report = check_exchange(req, [att2])
        self.assertFalse(report["conformant"])
        codes = {f["code"] for f in report["findings"]}
        self.assertIn("incomplete_attempt_history", codes)

    def test_changed_test_digest_between_retry_attempts_is_rejected(self):
        req = base_request(request_id="inv-drift-retry", max_attempts=2)
        att1, ref1 = make_counts_attempt(
            req,
            attempt_number=1,
            outcome="failed",
            counts=None,
            execution="timeout",
            limitations=["timeout: attempt 1 timed out."],
            receipt_test_digest=PINNED_TEST_DIGEST,
        )
        att2, _ = make_counts_attempt(
            req,
            attempt_number=2,
            outcome="supported",
            counts=[1, 2, 2],
            previous_ref=ref1,
            receipt_test_digest=CHANGED_TEST_DIGEST,
        )
        report = check_exchange(req, [att1, att2])
        self.assertFalse(report["conformant"])
        self.assertIn("changed_test", {f["code"] for f in report["findings"]})

    def test_unmapped_observation_must_be_inconclusive(self):
        req = base_request(
            request_id="inv-partial-rules",
            outcome_rules={"duplicate_save": "supported"},
        )
        # single_save has no rule -> claiming refuted must fail
        bad_att, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 1, 1])
        bad_report = check_exchange(req, [bad_att])
        self.assertFalse(bad_report["conformant"])
        self.assertIn("outcome_rule_mismatch", {f["code"] for f in bad_report["findings"]})

        # single_save reported as inconclusive with limitations -> passes as missing_data
        ok_att, _ = make_counts_attempt(
            req,
            attempt_number=1,
            outcome="inconclusive",
            counts=[1, 1, 1],
            limitations=["no_rule: Request gives no meaning to single_save."],
        )
        ok_report = check_exchange(req, [ok_att])
        self.assertTrue(ok_report["conformant"], ok_report)
        self.assertEqual(ok_report["hypothesis_mapping"]["evidence_class"], "missing_data")
        self.assertFalse(ok_report["hypothesis_mapping"]["is_negative_result"])

    def test_read_safe_file_refuses_symlinks_parent_symlinks_fifos_and_oversized_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real = base / "real.json"
            real.write_text("{}", encoding="utf-8")
            link = base / "link.json"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                read_safe_file(link, base_dir=base)
            with self.assertRaises(ValueError):
                read_safe_file(link)

            # Symlinked parent directory is refused even when base_dir is None
            real_dir = base / "real_dir"
            real_dir.mkdir()
            (real_dir / "receipt.json").write_text("{}", encoding="utf-8")
            linked_dir = base / "linked_dir"
            linked_dir.symlink_to(real_dir)
            with self.assertRaises(ValueError):
                read_safe_file(linked_dir / "receipt.json")
            with self.assertRaises(ValueError):
                read_safe_file(linked_dir / "receipt.json", base_dir=base)

            # FIFO with no writer fails immediately instead of hanging
            if hasattr(os, "mkfifo"):
                fifo = base / "pipe.json"
                os.mkfifo(fifo)
                with self.assertRaises(ValueError):
                    read_safe_file(fifo, base_dir=base)
                with self.assertRaises(ValueError):
                    read_safe_file(fifo)

            big = base / "big.json"
            big.write_bytes(b" " * 128)
            with self.assertRaises(ValueError):
                read_safe_file(big, limit=64, base_dir=base)

    def test_scope_violation_redacts_evidence_and_disallowed_scope(self):
        req = base_request(request_id="inv-scope-redact")
        att, _ = make_counts_attempt(
            req,
            attempt_number=1,
            outcome="supported",
            counts=[1, 2, 2],
            receipt_scope="person/alice",
        )
        report = check_exchange(req, [att], allowed_scopes={"team/dock"})
        self.assertFalse(report["conformant"])
        self.assertIsNone(report["hypothesis_mapping"])
        dumped = json.dumps(report)
        self.assertNotIn("person/alice", dumped)
        self.assertNotIn("duplicate_save", dumped)
        self.assertNotIn("decisive_support", dumped)
        self.assertEqual(report["attempts"][0]["evidence_class"], "redacted")
        self.assertTrue(report["attempts"][0]["redacted"])
        self.assertIsNone(report["attempts"][0]["outcome"])
        self.assertIsNone(report["attempts"][0]["recomputed_observation"])

    def test_rejected_inconclusive_evidence_never_classified_as_negative(self):
        req = base_request(request_id="inv-inconc-reject-summary")
        att, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 2, 1])
        report = check_exchange(req, [att])
        self.assertFalse(report["conformant"])
        self.assertIsNone(report["hypothesis_mapping"])
        self.assertEqual(report["attempts"][0]["evidence_class"], "rejected")
        self.assertFalse(report["attempts"][0]["is_negative_result"])

    def test_parse_standalone_receipt_requires_embedded_request(self):
        req = base_request(request_id="inv-req-mandatory")
        body = {
            "version": 1,
            "receipt_ref": "rcpt-1",
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "attempt_number": 1,
            "previous_ref": None,
            "test_id": req["test_id"],
            "test_digest": PINNED_TEST_DIGEST,
            "execution": "completed",
            "evidence_kind": "counts",
            "counts": [1, 2, 2],
            "conditions": {"ack_lost": True, "retry_performed": True},
        }
        with self.assertRaises(ValueError):
            parse_standalone_receipt(canonical_json(body).encode("ascii"))


class LocalExportAdapterTests(unittest.TestCase):
    def test_exograph_adapter_verifies_valid_retry_and_catches_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            req = base_request(request_id="a" * 64, max_attempts=2)
            req_path = root / "request.json"
            res_path = root / "result.json"
            ledger_path = root / req["id"]

            ledger = {
                "request": req,
                "attempts": [
                    {
                        "id": f"{req['id']}:1",
                        "ref": "1" * 32,
                        "accepted": True,
                        "counts": [1, 2, 1],
                        "error": None,
                    },
                    {
                        "id": f"{req['id']}:2",
                        "ref": "2" * 32,
                        "accepted": False,
                        "counts": [1, 2, 2],
                        "error": None,
                    },
                ],
            }
            result = {
                "version": 1,
                "request_id": req["id"],
                "attempt_id": f"{req['id']}:2",
                "outcome": "supported",
                "result_refs": ["2" * 32],
                "limitations": ["Synthetic local note and discarded reply only."],
            }
            req_path.write_text(json.dumps(req), encoding="utf-8")
            res_path.write_text(json.dumps(result), encoding="utf-8")
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

            ok = adapt_exograph_export(
                req_path,
                res_path,
                ledger_path=ledger_path,
                allowed_scopes={"team/dock"},
                scope_label="team/dock",
            )
            self.assertEqual(ok["mode"], "local_export_adapter")
            self.assertTrue(ok["report"]["conformant"], ok)
            self.assertEqual(ok["report"]["attempt_count"], 2)
            self.assertEqual(ok["report"]["attempts"][0]["evidence_class"], "missing_data")
            self.assertEqual(ok["report"]["attempts"][1]["evidence_class"], "decisive_support")

            # Without ledger, opaque receipt cannot be verified -> fails cleanly
            no_ledger = adapt_exograph_export(req_path, res_path)
            self.assertFalse(no_ledger["report"]["conformant"])
            self.assertIn("missing_receipt", {f["code"] for f in no_ledger["report"]["findings"]})

            # Tampered outcome contradicts ledger counts -> fails
            bad_res = dict(result, outcome="refuted")
            res_path.write_text(json.dumps(bad_res), encoding="utf-8")
            tampered = adapt_exograph_export(req_path, res_path, ledger_path=ledger_path)
            self.assertFalse(tampered["report"]["conformant"])
            self.assertIn("outcome_rule_mismatch", {f["code"] for f in tampered["report"]["findings"]})

            # Fabricated limitations disagree with Exograph's canonical result -> fails
            fab_res = dict(result, limitations=["Fabricated limitation."])
            res_path.write_text(json.dumps(fab_res), encoding="utf-8")
            fabricated = adapt_exograph_export(req_path, res_path, ledger_path=ledger_path)
            self.assertFalse(fabricated["report"]["conformant"])
            self.assertIn("result_evidence_mismatch", {f["code"] for f in fabricated["report"]["findings"]})

            # Stale historical attempt 1 submitted when attempt 2 exists in ledger -> fails
            att1_res = {
                "version": 1,
                "request_id": req["id"],
                "attempt_id": f"{req['id']}:1",
                "outcome": "inconclusive",
                "result_refs": ["1" * 32],
                "limitations": [
                    "Synthetic local note and discarded reply only.",
                    "Missing or inconsistent counts.",
                ],
            }
            res_path.write_text(json.dumps(att1_res), encoding="utf-8")
            stale = adapt_exograph_export(req_path, res_path, ledger_path=ledger_path)
            self.assertFalse(stale["report"]["conformant"])
            self.assertIn("result_evidence_mismatch", {f["code"] for f in stale["report"]["findings"]})

            # Unaccepted prior attempt 1 with attempt 2 present -> impossible retry history fails
            res_path.write_text(json.dumps(result), encoding="utf-8")
            bad_ledger = json.loads(json.dumps(ledger))
            bad_ledger["attempts"][0]["accepted"] = False
            ledger_path.write_text(json.dumps(bad_ledger), encoding="utf-8")
            unaccepted = adapt_exograph_export(req_path, res_path, ledger_path=ledger_path)
            self.assertFalse(unaccepted["report"]["conformant"])
            self.assertIn("invalid_attempt_chain", {f["code"] for f in unaccepted["report"]["findings"]})

    def test_factory_adapter_verifies_reconcile_retry_and_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            req = base_request(request_id="investigation-1", max_attempts=2)
            req_path = root / "caller_request.json"
            req_path.write_text(json.dumps(req), encoding="utf-8")

            # 1. Valid reconcile -> refuted (true negative result)
            reconcile_dir = _write_factory_export(
                root / "reconcile",
                req,
                [
                    {
                        "subject": "reconcile",
                        "execution": "completed",
                        "trace": RECONCILE_SINGLE_TRACE,
                        "saved": [SAMPLE_DECISION],
                        "observation": "single_save",
                        "outcome": "refuted",
                        "limitations": [
                            "synthetic_fixture: Disposable local note.",
                            "subject: Only the reconcile variant was tested.",
                        ],
                    }
                ],
            )
            ok = adapt_factory_export(
                reconcile_dir,
                request_path=req_path,
                expected_source_digests=PINNED_SOURCES,
                allowed_scopes={"sample/export"},
            )
            self.assertTrue(ok["report"]["conformant"], ok)
            self.assertEqual(ok["report"]["hypothesis_mapping"]["evidence_class"], "decisive_refutation")
            self.assertTrue(ok["report"]["hypothesis_mapping"]["is_negative_result"])

            # 2. Valid 2-attempt retry: timeout -> append_again supported
            retry_dir = _write_factory_export(
                root / "retry",
                req,
                [
                    {
                        "subject": "append_again",
                        "execution": "timeout",
                        "trace": None,
                        "saved": None,
                        "observation": None,
                        "outcome": "failed",
                        "limitations": [
                            "synthetic_fixture: Disposable local note.",
                            "subject: Only the append_again variant was tested.",
                            "timeout: The test was stopped at its time limit.",
                            "no_observation: Treat this as missing data, not as a negative result.",
                        ],
                    },
                    {
                        "subject": "append_again",
                        "execution": "completed",
                        "trace": APPEND_AGAIN_DUP_TRACE,
                        "saved": [SAMPLE_DECISION, SAMPLE_DECISION],
                        "observation": "duplicate_save",
                        "outcome": "supported",
                        "limitations": [
                            "synthetic_fixture: Disposable local note.",
                            "subject: Only the append_again variant was tested.",
                        ],
                    },
                ],
            )
            ok_retry = adapt_factory_export(retry_dir, request_path=req_path)
            self.assertTrue(ok_retry["report"]["conformant"], ok_retry)
            self.assertEqual(ok_retry["report"]["attempt_count"], 2)
            self.assertEqual(ok_retry["report"]["attempts"][0]["evidence_class"], "missing_data")
            self.assertEqual(ok_retry["report"]["attempts"][1]["evidence_class"], "decisive_support")

            # 3. Valid ack_kept control -> inconclusive (missing_data, NOT negative)
            ack_dir = _write_factory_export(
                root / "ack_kept",
                req,
                [
                    {
                        "subject": "ack_kept",
                        "execution": "completed",
                        "trace": ACK_KEPT_TRACE,
                        "saved": [SAMPLE_DECISION],
                        "observation": None,
                        "outcome": "inconclusive",
                        "limitations": [
                            "synthetic_fixture: Disposable local note.",
                            "subject: Only the ack_kept variant was tested.",
                            "fault_not_observed: No acknowledgement was lost.",
                            "no_observation: Treat this as missing data, not as a negative result.",
                        ],
                    }
                ],
            )
            ok_ack = adapt_factory_export(ack_dir, request_path=req_path)
            self.assertTrue(ok_ack["report"]["conformant"], ok_ack)
            self.assertEqual(ok_ack["report"]["hypothesis_mapping"]["evidence_class"], "missing_data")
            self.assertFalse(ok_ack["report"]["hypothesis_mapping"]["is_negative_result"])

            # 4. Swapped caller request fails against the same export
            other_req = base_request(request_id="investigation-other")
            other_req_path = root / "other_request.json"
            other_req_path.write_text(json.dumps(other_req), encoding="utf-8")
            swapped = adapt_factory_export(reconcile_dir, request_path=other_req_path)
            self.assertFalse(swapped["report"]["conformant"])
            self.assertIn("request_id_mismatch", {f["code"] for f in swapped["report"]["findings"]})

            # 5. Changed source digests fail
            changed = adapt_factory_export(
                reconcile_dir,
                request_path=req_path,
                expected_source_digests=CHANGED_SOURCES,
            )
            self.assertFalse(changed["report"]["conformant"])
            self.assertIn("changed_test", {f["code"] for f in changed["report"]["findings"]})

            # 6. Tampered result.json (altered limitations) fails
            res_json = json.loads((reconcile_dir / "result.json").read_text(encoding="utf-8"))
            res_json["limitations"] = ["edited limitation"]
            (reconcile_dir / "result.json").write_text(json.dumps(res_json), encoding="utf-8")
            tampered_res = adapt_factory_export(reconcile_dir, request_path=req_path)
            self.assertFalse(tampered_res["report"]["conformant"])
            self.assertIn(
                "result_evidence_mismatch",
                {f["code"] for f in tampered_res["report"]["findings"]},
            )

            # 7. Disallowed project scope fails
            wrong_scope = adapt_factory_export(
                ack_dir,
                request_path=req_path,
                allowed_scopes={"team/dock"},
            )
            self.assertFalse(wrong_scope["report"]["conformant"])
            self.assertIn(
                "scope_boundary_violation",
                {f["code"] for f in wrong_scope["report"]["findings"]},
            )

            # 8. Inconsistent project/approval across Factory retry attempts fails even if both scopes allowed
            cross_dir = root / "cross_project"
            cross_dir.mkdir()
            (cross_dir / "evidence").mkdir()
            tb1 = {"id": req["test_id"], "subject": "append_again", "timeout_seconds": 30}
            c1 = {"project": "proj/a", "queue_item": "q1", "request": req, "test": tb1}
            ev1 = {
                "version": 1,
                "project": "proj/a",
                "queue_item": "q1",
                "request": req,
                "test": tb1,
                "approval": {"id": "app-1", "digest": sha256_canonical(c1)},
                "attempt": 1,
                "previous": None,
                "sources": dict(PINNED_SOURCES),
                "execution": "timeout",
                "trace": None,
                "saved": None,
                "observation": None,
                "outcome": "failed",
                "limitations": ["timeout: attempt 1 timed out."],
            }
            raw1 = canonical_json(ev1).encode("ascii")
            h1 = sha256_bytes(raw1)
            (cross_dir / "evidence" / f"{h1}.json").write_bytes(raw1)

            c2 = {"project": "proj/b", "queue_item": "q1", "request": req, "test": tb1}
            ev2 = {
                "version": 1,
                "project": "proj/b",
                "queue_item": "q1",
                "request": req,
                "test": tb1,
                "approval": {"id": "app-2", "digest": sha256_canonical(c2)},
                "attempt": 2,
                "previous": f"sha256:{h1}",
                "sources": dict(PINNED_SOURCES),
                "execution": "completed",
                "trace": APPEND_AGAIN_DUP_TRACE,
                "saved": [SAMPLE_DECISION, SAMPLE_DECISION],
                "observation": "duplicate_save",
                "outcome": "supported",
                "limitations": ["synthetic_fixture: Disposable."],
            }
            raw2 = canonical_json(ev2).encode("ascii")
            h2 = sha256_bytes(raw2)
            (cross_dir / "evidence" / f"{h2}.json").write_bytes(raw2)
            (cross_dir / "result.json").write_text(
                canonical_json({
                    "version": 1,
                    "request_id": req["id"],
                    "attempt_id": f"{req['id']}:2",
                    "outcome": "supported",
                    "result_refs": [f"sha256:{h2}"],
                    "limitations": ["synthetic_fixture: Disposable."],
                }),
                encoding="utf-8",
            )
            cross_res = adapt_factory_export(
                cross_dir,
                request_path=req_path,
                allowed_scopes={"proj/a", "proj/b"},
            )
            self.assertFalse(cross_res["report"]["conformant"])
            self.assertIn(
                "inconsistent_retry_approval",
                {f["code"] for f in cross_res["report"]["findings"]},
            )

            # 9. Symlink inside evidence/ is refused
            sym_dir = _write_factory_export(
                root / "sym",
                req,
                [
                    {
                        "subject": "reconcile",
                        "execution": "completed",
                        "trace": RECONCILE_SINGLE_TRACE,
                        "saved": [SAMPLE_DECISION],
                        "observation": "single_save",
                        "outcome": "refuted",
                        "limitations": ["synthetic_fixture: Disposable."],
                    }
                ],
            )
            ev_file = next((sym_dir / "evidence").glob("*.json"))
            outside = root / "outside.json"
            outside.write_bytes(ev_file.read_bytes())
            ev_file.unlink()
            ev_file.symlink_to(outside)
            with self.assertRaises(ValueError):
                adapt_factory_export(sym_dir, request_path=req_path)


class CLITests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "run.py"), *args],
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_cli_suite_and_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "suite.json"
            proc = self._run_cli("suite", "--with-compat", "--out", str(out_file))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "fixture_conformance")
            self.assertTrue(payload["passed"])
            self.assertIn("compatibility_report", payload)
            self.assertEqual(json.loads(out_file.read_text(encoding="utf-8")), payload)

        compat_proc = self._run_cli("compat")
        self.assertEqual(compat_proc.returncode, 0, compat_proc.stderr)
        compat_payload = json.loads(compat_proc.stdout)
        self.assertEqual(compat_payload["mode"], "compatibility_report")
        self.assertEqual(compat_payload["compatibility"], build_compatibility_report())

    def test_cli_check_on_committed_fixtures(self):
        valid_dir = HERE / "fixtures" / "valid_retry"
        ok = self._run_cli(
            "check",
            "--request", str(valid_dir / "request.json"),
            "--result", str(valid_dir / "attempt1_result.json"),
            "--receipt", str(valid_dir / "attempt1_receipt.json"),
            "--result", str(valid_dir / "attempt2_result.json"),
            "--receipt", str(valid_dir / "attempt2_receipt.json"),
            "--expected-test-digest", PINNED_TEST_DIGEST,
            "--allowed-scope", "team/dock",
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        ok_data = json.loads(ok.stdout)
        self.assertEqual(ok_data["mode"], "fixture_conformance")
        self.assertTrue(ok_data["report"]["conformant"])
        self.assertEqual(ok_data["report"]["hypothesis_mapping"]["evidence_class"], "decisive_support")

        bad_dir = HERE / "fixtures" / "invalid_swapped_id"
        bad = self._run_cli(
            "check",
            "--request", str(bad_dir / "request.json"),
            "--result", str(bad_dir / "result.json"),
            "--receipt", str(bad_dir / "receipt.json"),
        )
        self.assertEqual(bad.returncode, 1)
        bad_data = json.loads(bad.stdout)
        self.assertFalse(bad_data["report"]["conformant"])
        self.assertIn("request_id_mismatch", {f["code"] for f in bad_data["report"]["findings"]})

    def test_cli_check_with_sha256_receipt_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rcpt_dir = root / "receipts"
            rcpt_dir.mkdir()
            req = base_request(request_id="inv-dir-1")
            # Content-addressed standalone receipt omits receipt_ref so the filename
            # and result_refs[0] carry sha256:<digest of raw bytes>.
            rcpt_body = {
                "version": 1,
                "request_id": req["id"],
                "attempt_id": f"{req['id']}:1",
                "attempt_number": 1,
                "previous_ref": None,
                "test_id": req["test_id"],
                "test_digest": PINNED_TEST_DIGEST,
                "execution": "completed",
                "evidence_kind": "counts",
                "request": req,
                "scope": "team/dock",
                "counts": [1, 2, 2],
                "conditions": {"ack_lost": True, "retry_performed": True},
            }
            raw = canonical_json(rcpt_body).encode("ascii")
            digest_hex = sha256_bytes(raw)
            ref = f"sha256:{digest_hex}"
            rcpt_file = rcpt_dir / f"{digest_hex}.json"
            rcpt_file.write_bytes(raw)

            req_path = root / "request.json"
            res_path = root / "result.json"
            req_path.write_text(json.dumps(req), encoding="utf-8")
            res_path.write_text(json.dumps({
                "version": 1,
                "request_id": req["id"],
                "attempt_id": f"{req['id']}:1",
                "outcome": "supported",
                "result_refs": [ref],
                "limitations": ["synthetic"],
            }), encoding="utf-8")

            ok = self._run_cli(
                "check",
                "--request", str(req_path),
                "--result", str(res_path),
                "--receipt-dir", str(rcpt_dir),
                "--allowed-scope", "team/dock",
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            ok_data = json.loads(ok.stdout)
            self.assertTrue(ok_data["report"]["conformant"], ok_data)

            # Tampering with one byte inside the content-addressed file triggers receipt_digest_mismatch
            rcpt_file.write_bytes(raw + b"\n")
            bad = self._run_cli(
                "check",
                "--request", str(req_path),
                "--result", str(res_path),
                "--receipt-dir", str(rcpt_dir),
            )
            self.assertEqual(bad.returncode, 1)
            bad_data = json.loads(bad.stdout)
            self.assertIn("receipt_digest_mismatch", {f["code"] for f in bad_data["report"]["findings"]})

    def test_cli_adapt_rejects_unsupported_flags_and_missing_factory_request(self):
        valid_dir = HERE / "fixtures" / "valid_retry"
        bad_exo = self._run_cli(
            "adapt",
            "--format", "exograph",
            "--request", str(valid_dir / "request.json"),
            "--result", str(valid_dir / "attempt2_result.json"),
            "--expected-sources", str(valid_dir / "nonexistent.json"),
        )
        self.assertEqual(bad_exo.returncode, 1)
        self.assertIn("not supported", bad_exo.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            bad_fac = self._run_cli("adapt", "--format", "factory", "--export-dir", tmp)
            self.assertEqual(bad_fac.returncode, 1)
            self.assertIn("--request", bad_fac.stderr)

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN to run isolated end-to-end execution check")
    def test_e2e_exograph_labeled_separately_from_fixtures(self):
        proc = self._run_cli("e2e-exograph", "--binary", BINARY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "end_to_end_execution")
        self.assertEqual(payload["adapter"], "exograph_915")
        self.assertTrue(payload["report"]["conformant"], payload)
        self.assertEqual(payload["report"]["hypothesis_mapping"]["evidence_class"], "decisive_support")
        self.assertEqual(payload["example_status_before"], "needs approval")
        self.assertEqual(payload["example_status_after"], "human review")


if __name__ == "__main__":
    unittest.main()
