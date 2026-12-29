"""Self-contained synthetic conformance vectors for the v1 investigation exchange.

Every vector is independent of both bigthonk/exograph#915 and bigthonk/factory#110
implementations. All data is public, synthetic, and evaluated without executing tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .conformance import (
    EXOGRAPH_915_PLAN,
    AttemptRecord,
    Receipt,
    check_exchange,
    parse_factory_evidence,
    parse_standalone_receipt,
)
from .schema import canonical_json, sha256_bytes, sha256_canonical

PINNED_TEST_DIGEST = "a" * 64
CHANGED_TEST_DIGEST = "b" * 64
PINNED_SOURCES = {
    "append.py": "1" * 64,
    "evidence.py": "2" * 64,
    "retry_after_ack_loss.py": "3" * 64,
}
CHANGED_SOURCES = {
    "append.py": "1" * 64,
    "evidence.py": "2" * 64,
    "retry_after_ack_loss.py": "4" * 64,
}
SAMPLE_DECISION = {
    "attempt": "decision-1",
    "evidence": "proof-1",
    "author": "worker-a",
    "content": "Write JSON Lines.",
}


def base_request(
    *,
    request_id: str = "inv-retry-001",
    test_id: str = "retry_after_ack_loss",
    max_attempts: int = 2,
    hypotheses: list[str] | None = None,
    outcome_rules: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "version": 1,
        "id": request_id,
        "question": "Does retrying on a fresh checksum after a lost acknowledgement duplicate the decision?",
        "decision_refs": ["exograph:decision:d1"],
        "evidence_refs": ["exograph:claim:c1", "exograph:claim:c2", "exograph:observation:e1"],
        "hypotheses": hypotheses if hypotheses is not None else [
            "The retry saves the decision a second time.",
            "The retry leaves one saved decision.",
        ],
        "test_id": test_id,
        "outcome_rules": outcome_rules if outcome_rules is not None else {
            "duplicate_save": "supported",
            "single_save": "refuted",
        },
        "max_attempts": max_attempts,
    }


def make_counts_attempt(
    request: dict[str, Any],
    *,
    attempt_number: int,
    outcome: str,
    counts: list[Any] | None,
    execution: str = "completed",
    limitations: list[str] | None = None,
    conditions: dict[str, Any] | None = None,
    previous_ref: str | None = None,
    receipt_ref: str | None = None,
    receipt_request_id: str | None = None,
    receipt_request_snap: dict[str, Any] | None = None,
    receipt_test_id: str | None = None,
    receipt_test_digest: str | None = PINNED_TEST_DIGEST,
    receipt_hypotheses: list[str] | None = None,
    receipt_target_hypothesis: str | None = None,
    receipt_outcome_rules: dict[str, str] | None = None,
    receipt_scope: str | None = "team/dock",
    result_request_id: str | None = None,
    result_attempt_id: str | None = None,
    claimed_observation: str | None = None,
    include_receipt: bool = True,
) -> tuple[AttemptRecord, str]:
    req_id = result_request_id if result_request_id is not None else request["id"]
    att_id = result_attempt_id if result_attempt_id is not None else f"{req_id}:{attempt_number}"
    ref = receipt_ref if receipt_ref is not None else f"rcpt-{req_id}-{attempt_number}"
    lims = (
        limitations
        if limitations is not None
        else ["synthetic_fixture: Isolated disposable note only."]
    )
    result = {
        "version": 1,
        "request_id": req_id,
        "attempt_id": att_id,
        "outcome": outcome,
        "result_refs": [ref],
        "limitations": lims,
    }
    if not include_receipt:
        return AttemptRecord(result=result, receipt=None), ref

    receipt_payload: dict[str, Any] = {
        "version": 1,
        "receipt_ref": ref,
        "request_id": receipt_request_id if receipt_request_id is not None else request["id"],
        "attempt_id": att_id,
        "attempt_number": attempt_number,
        "previous_ref": previous_ref,
        "test_id": receipt_test_id if receipt_test_id is not None else request["test_id"],
        "test_digest": receipt_test_digest,
        "execution": execution,
        "evidence_kind": "counts",
        "request": receipt_request_snap if receipt_request_snap is not None else request,
        "scope": receipt_scope,
        "counts": counts,
        "conditions": (
            conditions
            if conditions is not None
            else {"ack_lost": True, "retry_performed": True, "same_checksum_retry": False}
        ),
    }
    if receipt_hypotheses is not None:
        receipt_payload["hypotheses"] = receipt_hypotheses
    if receipt_target_hypothesis is not None:
        receipt_payload["target_hypothesis"] = receipt_target_hypothesis
    if receipt_outcome_rules is not None:
        receipt_payload["outcome_rules"] = receipt_outcome_rules
    if claimed_observation is not None:
        receipt_payload["claimed_observation"] = claimed_observation

    raw = canonical_json(receipt_payload).encode("ascii")
    receipt = parse_standalone_receipt(raw, expected_ref=ref)
    return AttemptRecord(result=result, receipt=receipt), ref


def make_factory_trace_attempt(
    request: dict[str, Any],
    *,
    attempt_number: int,
    subject: str,
    outcome: str,
    trace: list[dict[str, Any]] | None,
    saved: list[dict[str, Any]] | None,
    execution: str = "completed",
    limitations: list[str] | None = None,
    previous_ref: str | None = None,
    sources: dict[str, str] | None = None,
    scope: str = "sample/export",
    claimed_observation: str | None = None,
    tamper_digest: bool = False,
) -> tuple[AttemptRecord, str]:
    req_id = request["id"]
    att_id = f"{req_id}:{attempt_number}"
    lims = (
        limitations
        if limitations is not None
        else [
            "synthetic_fixture: Disposable local note only.",
            f"subject: Only the {subject} variant was tested.",
        ]
    )
    test_block = {"id": request["test_id"], "subject": subject, "timeout_seconds": 30}
    approved_content = {
        "project": scope,
        "queue_item": "settle-retry-question",
        "request": request,
        "test": test_block,
    }
    ev_doc = {
        "version": 1,
        "project": scope,
        "queue_item": "settle-retry-question",
        "request": request,
        "test": test_block,
        "approval": {"id": "approval-1", "digest": sha256_canonical(approved_content)},
        "attempt": attempt_number,
        "previous": previous_ref,
        "sources": sources if sources is not None else dict(PINNED_SOURCES),
        "execution": execution,
        "trace": trace,
        "saved": saved,
        "observation": claimed_observation,
        "outcome": outcome,
        "limitations": lims,
    }
    raw = canonical_json(ev_doc).encode("ascii")
    ref = f"sha256:{sha256_bytes(raw)}"
    result = {
        "version": 1,
        "request_id": req_id,
        "attempt_id": att_id,
        "outcome": outcome,
        "result_refs": [ref],
        "limitations": lims,
    }
    _, parsed_receipt = parse_factory_evidence(raw, ref)
    if tamper_digest:
        receipt = Receipt(
            **{**parsed_receipt.__dict__, "raw_bytes": raw + b" "}
        )
    else:
        receipt = parsed_receipt
    return AttemptRecord(result=result, receipt=receipt), ref


RECONCILE_SINGLE_TRACE = [
    {"event": "deliver", "number": 1, "record": SAMPLE_DECISION},
    {"event": "read", "records": 0},
    {"event": "saved", "record": "decision-1"},
    {"event": "ack", "state": "lost"},
    {"event": "read", "records": 1},
    {"event": "delivered", "number": 1, "status": "verified"},
    {"event": "deliver", "number": 2, "record": SAMPLE_DECISION},
    {"event": "read", "records": 1},
    {"event": "delivered", "number": 2, "status": "verified"},
]

ACK_KEPT_TRACE = [
    {"event": "deliver", "number": 1, "record": SAMPLE_DECISION},
    {"event": "read", "records": 0},
    {"event": "saved", "record": "decision-1"},
    {"event": "ack", "state": "received"},
    {"event": "delivered", "number": 1, "status": "saved"},
    {"event": "deliver", "number": 2, "record": SAMPLE_DECISION},
    {"event": "read", "records": 1},
    {"event": "delivered", "number": 2, "status": "verified"},
]


@dataclass(frozen=True)
class ConformanceVector:
    name: str
    category: str
    description: str
    request: Any
    attempts: list[AttemptRecord]
    expect_conformant: bool
    expected_codes: tuple[str, ...] = ()
    expected_evidence_class: str | None = None
    expected_negative: bool | None = None
    expected_applied_rule: str | None = None
    expected_test_digest: str | None = None
    expected_source_digests: dict[str, str] | None = None
    allowed_scopes: set[str] | None = None


def build_vectors() -> list[ConformanceVector]:
    """Construct all self-contained fixture conformance vectors."""
    vectors: list[ConformanceVector] = []

    # 1. Valid single-attempt supported (duplicate_save)
    req = base_request(request_id="inv-valid-supported")
    att, _ = make_counts_attempt(req, attempt_number=1, outcome="supported", counts=[1, 2, 2])
    vectors.append(ConformanceVector(
        name="valid_single_attempt_supported",
        category="valid_exchange",
        description="Valid duplicate_save ([1, 2, 2]) supports primary hypothesis.",
        request=req,
        attempts=[att],
        expect_conformant=True,
        expected_evidence_class="decisive_support",
        expected_negative=False,
        expected_applied_rule="duplicate_save -> supported",
        expected_test_digest=PINNED_TEST_DIGEST,
        allowed_scopes={"team/dock"},
    ))

    # 2. Valid single-attempt refuted (single_save)
    req = base_request(request_id="inv-valid-refuted")
    att, _ = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 1, 1])
    vectors.append(ConformanceVector(
        name="valid_single_attempt_refuted",
        category="valid_exchange",
        description="Valid single_save ([1, 1, 1]) refutes primary hypothesis (true negative result).",
        request=req,
        attempts=[att],
        expect_conformant=True,
        expected_evidence_class="decisive_refutation",
        expected_negative=True,
        expected_applied_rule="single_save -> refuted",
        expected_test_digest=PINNED_TEST_DIGEST,
        allowed_scopes={"team/dock"},
    ))

    # 3. Valid retry experiment (failed attempt 1 -> decisive supported attempt 2)
    req = base_request(request_id="inv-valid-retry", max_attempts=2)
    att1, ref1 = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="failed",
        counts=None,
        execution="timeout",
        limitations=[
            "synthetic_fixture: Isolated disposable note only.",
            "timeout: Attempt 1 timed out before retry finished.",
            "no_observation: Treat as missing data, not a negative result.",
        ],
    )
    att2, _ = make_counts_attempt(
        req,
        attempt_number=2,
        outcome="supported",
        counts=[1, 2, 2],
        previous_ref=ref1,
    )
    vectors.append(ConformanceVector(
        name="valid_retry_experiment",
        category="valid_retry",
        description="Valid retry: attempt 1 times out (missing_data), attempt 2 chains and supports.",
        request=req,
        attempts=[att1, att2],
        expect_conformant=True,
        expected_evidence_class="decisive_support",
        expected_negative=False,
        expected_applied_rule="duplicate_save -> supported",
        expected_test_digest=PINNED_TEST_DIGEST,
        allowed_scopes={"team/dock"},
    ))

    # 4. Valid inconclusive evidence (missing data, NOT a negative result)
    req = base_request(request_id="inv-valid-inconclusive")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="inconclusive",
        counts=[1, 2, 1],
        limitations=[
            "synthetic_fixture: Isolated disposable note only.",
            "evidence_inconclusive: Fresh read and rebuilt index disagreed ([1, 2, 1]).",
            "no_observation: Missing decisive evidence; not a negative result.",
        ],
    )
    vectors.append(ConformanceVector(
        name="valid_inconclusive_evidence",
        category="inconclusive_evidence",
        description="Inconsistent counts reported as inconclusive with limitations (missing_data, not negative).",
        request=req,
        attempts=[att],
        expect_conformant=True,
        expected_evidence_class="missing_data",
        expected_negative=False,
        expected_test_digest=PINNED_TEST_DIGEST,
    ))

    # 5. Valid failed execution (missing data, NOT a negative result)
    req = base_request(request_id="inv-valid-failed")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="failed",
        counts=None,
        execution="interrupted",
        limitations=[
            "interrupted: Runner stopped before recording an observation.",
            "no_observation: Treat as missing data, not a negative result.",
        ],
    )
    vectors.append(ConformanceVector(
        name="valid_failed_execution",
        category="inconclusive_evidence",
        description="Interrupted attempt reported as failed with limitations (missing_data, not negative).",
        request=req,
        attempts=[att],
        expect_conformant=True,
        expected_evidence_class="missing_data",
        expected_negative=False,
    ))

    # 6. Swapped request ID on outer result envelope
    req = base_request(request_id="inv-orig-A")
    other_req = base_request(request_id="inv-other-B")
    att, _ = make_counts_attempt(
        other_req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
    )
    vectors.append(ConformanceVector(
        name="swapped_request_id_envelope",
        category="swapped_request_id",
        description="Result and receipt belong to inv-other-B instead of inv-orig-A.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("request_id_mismatch", "receipt_request_mismatch"),
    ))

    # 7. Swapped request ID hidden inside supporting receipt
    req = base_request(request_id="inv-orig-C")
    other_req = base_request(request_id="inv-other-D")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        receipt_request_id=other_req["id"],
        receipt_request_snap=other_req,
    )
    vectors.append(ConformanceVector(
        name="swapped_request_id_receipt",
        category="swapped_request_id",
        description="Outer result claims inv-orig-C, but supporting receipt belongs to inv-other-D.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("receipt_request_mismatch",),
    ))

    # 8. Wrong condition: acknowledgement never lost, yet claims refuted
    req = base_request(request_id="inv-wrong-cond-ack")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="refuted",
        counts=[1, 1, 1],
        conditions={"ack_lost": False, "retry_performed": True, "same_checksum_retry": False},
    )
    vectors.append(ConformanceVector(
        name="wrong_condition_fault_not_observed",
        category="wrong_condition",
        description="Ack was never lost (control condition), so single_save cannot claim refuted.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("wrong_condition",),
    ))

    # 9. Wrong condition: observed duplicate_save contradicts claimed refuted
    req = base_request(request_id="inv-wrong-cond-rule")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="refuted",
        counts=[1, 2, 2],
    )
    vectors.append(ConformanceVector(
        name="wrong_condition_outcome_rule_mismatch",
        category="wrong_condition",
        description="Counts [1, 2, 2] map to supported under outcome_rules, but result claims refuted.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("outcome_rule_mismatch",),
    ))

    # 10. Inverted hypothesis mapping
    req = base_request(request_id="inv-wrong-hyp")
    reversed_hyps = list(reversed(req["hypotheses"]))
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        receipt_hypotheses=reversed_hyps,
        receipt_target_hypothesis=reversed_hyps[0],
    )
    vectors.append(ConformanceVector(
        name="wrong_hypothesis_mapping",
        category="hypothesis_mapping",
        description="Receipt reverses hypothesis order, inverting the meaning of 'supported'.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("hypothesis_mapping_mismatch",),
    ))

    # 11. Duplicate attempt ID
    req = base_request(request_id="inv-dup-attempt", max_attempts=2)
    att1, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="inconclusive",
        counts=[1, None, None],
        limitations=["no_observation: Incomplete first run."],
        receipt_ref="rcpt-dup-1a",
    )
    att2, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        receipt_ref="rcpt-dup-1b",
        previous_ref="rcpt-dup-1a",
    )
    vectors.append(ConformanceVector(
        name="duplicate_attempt_id",
        category="duplicate_attempt",
        description="Two results reuse attempt_id inv-dup-attempt:1.",
        request=req,
        attempts=[att1, att2],
        expect_conformant=False,
        expected_codes=("duplicate_attempt",),
    ))

    # 12. Retry after an already conclusive attempt
    req = base_request(request_id="inv-retry-after-conclusive", max_attempts=2)
    att1, ref1 = make_counts_attempt(req, attempt_number=1, outcome="refuted", counts=[1, 1, 1])
    att2, _ = make_counts_attempt(
        req,
        attempt_number=2,
        outcome="supported",
        counts=[1, 2, 2],
        previous_ref=ref1,
    )
    vectors.append(ConformanceVector(
        name="retry_after_conclusive_attempt",
        category="duplicate_attempt",
        description="Attempt 2 retries after attempt 1 already produced a decisive 'refuted' result.",
        request=req,
        attempts=[att1, att2],
        expect_conformant=False,
        expected_codes=("retry_after_conclusive",),
    ))

    # 13. Inconclusive evidence misreported as a negative result (refuted)
    req = base_request(request_id="inv-inconc-as-neg")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="refuted",
        counts=[1, 2, 1],
    )
    vectors.append(ConformanceVector(
        name="inconclusive_claimed_as_negative",
        category="inconclusive_evidence",
        description="Inconsistent counts [1, 2, 1] are missing data, not a negative ('refuted') result.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("inconclusive_claimed_decisive",),
    ))

    # 14. Inconclusive result with empty limitations
    req = base_request(request_id="inv-inconc-no-lims")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="inconclusive",
        counts=[1, None, None],
        limitations=[],
    )
    vectors.append(ConformanceVector(
        name="inconclusive_without_limitations",
        category="inconclusive_evidence",
        description="Inconclusive result omits limitations explaining why data is missing.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("missing_limitations",),
    ))

    # 15. Missing supporting receipt
    req = base_request(request_id="inv-missing-receipt")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        include_receipt=False,
    )
    vectors.append(ConformanceVector(
        name="missing_supporting_receipt",
        category="receipt_presence",
        description="Result claims 'supported' with matching field names but no supporting receipt.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("missing_receipt",),
    ))

    # 16. Changed test_id in supporting receipt
    req = base_request(request_id="inv-changed-test-id")
    other_test_req = base_request(request_id="inv-changed-test-id", test_id="retry_same_checksum")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="refuted",
        counts=[1, 1, 1],
        receipt_test_id="retry_same_checksum",
        receipt_request_snap=other_test_req,
    )
    vectors.append(ConformanceVector(
        name="changed_test_id",
        category="changed_test",
        description="Receipt ran retry_same_checksum instead of requested retry_after_ack_loss.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("changed_test",),
    ))

    # 17. Changed test implementation digest
    req = base_request(request_id="inv-changed-test-digest")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        receipt_test_digest=CHANGED_TEST_DIGEST,
    )
    vectors.append(ConformanceVector(
        name="changed_test_digest",
        category="changed_test",
        description="Receipt ran retry_after_ack_loss with an unexpected test digest.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("changed_test",),
        expected_test_digest=PINNED_TEST_DIGEST,
    ))

    # 18. Untrusted shell-injection / path-traversal test_id rejected without execution
    evil_req = base_request(request_id="inv-evil-test", test_id="retry_after_ack_loss; echo pwn")
    vectors.append(ConformanceVector(
        name="untrusted_test_id_rejected",
        category="security_boundary",
        description="Untrusted shell metacharacters in test_id are rejected statically; nothing runs.",
        request=evil_req,
        attempts=[],
        expect_conformant=False,
        expected_codes=("invalid_request",),
    ))

    # 19. Scope boundary violation (private scope leaking into shared check)
    req = base_request(request_id="inv-scope-leak")
    att, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="supported",
        counts=[1, 2, 2],
        receipt_scope="person/alice",
    )
    vectors.append(ConformanceVector(
        name="scope_boundary_violation",
        category="security_boundary",
        description="Receipt from person/alice is rejected when only team/dock scope is permitted.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("scope_boundary_violation",),
        allowed_scopes={"team/dock"},
    ))

    # 20. Factory-shaped trace vector: valid reconcile -> refuted
    req = base_request(request_id="inv-factory-reconcile")
    att, _ = make_factory_trace_attempt(
        req,
        attempt_number=1,
        subject="reconcile",
        outcome="refuted",
        trace=RECONCILE_SINGLE_TRACE,
        saved=[SAMPLE_DECISION],
        claimed_observation="single_save",
    )
    vectors.append(ConformanceVector(
        name="factory_trace_valid_reconcile",
        category="factory_trace",
        description="Self-contained Factory-shaped trace for reconcile yields single_save -> refuted.",
        request=req,
        attempts=[att],
        expect_conformant=True,
        expected_evidence_class="decisive_refutation",
        expected_negative=True,
        expected_applied_rule="single_save -> refuted",
        expected_source_digests=PINNED_SOURCES,
        allowed_scopes={"sample/export"},
    ))

    # 21. Factory-shaped trace vector: ack_kept control claiming refuted -> FAIL
    req = base_request(request_id="inv-factory-ack-kept")
    att, _ = make_factory_trace_attempt(
        req,
        attempt_number=1,
        subject="ack_kept",
        outcome="refuted",
        trace=ACK_KEPT_TRACE,
        saved=[SAMPLE_DECISION],
    )
    vectors.append(ConformanceVector(
        name="factory_trace_wrong_condition_ack_kept",
        category="wrong_condition",
        description="Factory-shaped ack_kept control trace has no lost ack and cannot claim refuted.",
        request=req,
        attempts=[att],
        expect_conformant=False,
        expected_codes=("wrong_condition",),
        expected_source_digests=PINNED_SOURCES,
    ))

    # 22. Verify digest and source checks independently. A bad digest stops
    # verification before the checker can trust the source list.
    for name, sources, tamper, code in (
        ("factory_trace_tampered", PINNED_SOURCES, True, "receipt_digest_mismatch"),
        ("factory_trace_changed_sources", CHANGED_SOURCES, False, "changed_test"),
    ):
        req = base_request(request_id="inv-factory-tampered")
        att, _ = make_factory_trace_attempt(
            req,
            attempt_number=1,
            subject="reconcile",
            outcome="refuted",
            trace=RECONCILE_SINGLE_TRACE,
            saved=[SAMPLE_DECISION],
            sources=sources,
            tamper_digest=tamper,
        )
        vectors.append(ConformanceVector(
            name=name,
            category="changed_test",
            description="Catch tampered receipt bytes." if tamper else "Catch altered source digests.",
            request=req,
            attempts=[att],
            expect_conformant=False,
            expected_codes=(code,),
            expected_source_digests=PINNED_SOURCES,
        ))

    # 23. Receipt omitting original request binding cannot certify reversed hypotheses
    req = base_request(request_id="inv-no-req-binding")
    att_unbound = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "supported",
            "result_refs": ["rcpt-unbound-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-unbound-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=None,
            test_digest=PINNED_TEST_DIGEST,
            scope="team/dock",
            counts=[1, 2, 2],
            conditions={"ack_lost": True, "retry_performed": True, "same_checksum_retry": False},
        ),
    )
    vectors.append(ConformanceVector(
        name="standalone_missing_request_binding",
        category="hypothesis_mapping",
        description="Receipt omitting the approved request cannot certify hypothesis binding.",
        request=req,
        attempts=[att_unbound],
        expect_conformant=False,
        expected_codes=("missing_request_binding",),
    ))

    # 24. Known retry test cannot bypass count/trace decoders using generic conditions
    # Uses ONLY the three valid generic condition keys so removing decoder restriction breaks this vector.
    req = base_request(request_id="inv-bypass-decoder")
    att_bypass = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-bypass-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-bypass-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="conditions",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            scope="team/dock",
            conditions={
                "preconditions_met": True,
                "evidence_complete": True,
                "observed_condition": "single_save",
            },
        ),
    )
    vectors.append(ConformanceVector(
        name="retry_bypass_with_conditions_decoder",
        category="wrong_condition",
        description="retry_after_ack_loss rejects generic conditions decoder bypass.",
        request=req,
        attempts=[att_bypass],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 25. Standalone counts receipt without affirmative condition flags is structurally invalid
    req = base_request(request_id="inv-counts-no-conds")
    att_no_conds = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-no-conds-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-no-conds-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            scope="team/dock",
            counts=[1, 1, 1],
            conditions=None,
        ),
    )
    vectors.append(ConformanceVector(
        name="standalone_counts_missing_conditions",
        category="wrong_condition",
        description="Standalone counts receipt without affirmative ack_lost/retry_performed is rejected.",
        request=req,
        attempts=[att_no_conds],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 26. Missing checksum-freshness flag (same_checksum_retry omitted) cannot refute
    req = base_request(request_id="inv-missing-checksum-flag")
    att_no_cs = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-no-cs-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-no-cs-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            scope="team/dock",
            counts=[1, 1, 1],
            conditions={"ack_lost": True, "retry_performed": True},
        ),
    )
    vectors.append(ConformanceVector(
        name="standalone_counts_missing_checksum_freshness",
        category="wrong_condition",
        description="Standalone counts receipt omitting same_checksum_retry cannot establish fresh-checksum retry.",
        request=req,
        attempts=[att_no_cs],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 27. Contradictory trace on counts receipt (single variable: saved=None, subject=None)
    req = base_request(request_id="inv-mixed-trace")
    att_mixed_trace = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-mixed-trace-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-mixed-trace-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            subject=None,
            scope="team/dock",
            counts=[1, 1, 1],
            conditions={"ack_lost": True, "retry_performed": True, "same_checksum_retry": False},
            trace=ACK_KEPT_TRACE,
            saved=None,
        ),
    )
    vectors.append(ConformanceVector(
        name="contradictory_trace_on_counts",
        category="wrong_condition",
        description="Counts receipt carrying trace events is rejected independently of saved/subject.",
        request=req,
        attempts=[att_mixed_trace],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 28. Contradictory saved records on counts receipt (single variable: trace=None, subject=None)
    req = base_request(request_id="inv-mixed-saved")
    att_mixed_saved = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-mixed-saved-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-mixed-saved-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            subject=None,
            scope="team/dock",
            counts=[1, 1, 1],
            conditions={"ack_lost": True, "retry_performed": True, "same_checksum_retry": False},
            trace=None,
            saved=[SAMPLE_DECISION],
        ),
    )
    vectors.append(ConformanceVector(
        name="contradictory_saved_on_counts",
        category="wrong_condition",
        description="Counts receipt carrying saved records is rejected independently of trace/subject.",
        request=req,
        attempts=[att_mixed_saved],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 29. Control subject on counts receipt (single variable: trace=None, saved=None)
    req = base_request(request_id="inv-control-subject-counts")
    att_ctrl_subj = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["rcpt-ctrl-subj-1"],
            "limitations": ["synthetic_fixture: Disposable local note only."],
        },
        receipt=Receipt(
            format="standalone_v1",
            receipt_ref="rcpt-ctrl-subj-1",
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            request=req,
            test_digest=PINNED_TEST_DIGEST,
            subject="ack_kept",
            scope="team/dock",
            counts=[1, 1, 1],
            conditions={"ack_lost": True, "retry_performed": True, "same_checksum_retry": False},
            trace=None,
            saved=None,
        ),
    )
    vectors.append(ConformanceVector(
        name="contradictory_control_subject_on_counts",
        category="wrong_condition",
        description="Counts receipt carrying non-decisive control subject ack_kept is rejected.",
        request=req,
        attempts=[att_ctrl_subj],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 30. Spoofed exograph_ledger_v1 format string without verified ledger bytes is rejected
    req = dict(EXOGRAPH_915_PLAN, id="a" * 64, decision_refs=["d1"], evidence_refs=["c1", "c2"])
    att_spoof = AttemptRecord(
        result={
            "version": 1,
            "request_id": req["id"],
            "attempt_id": f"{req['id']}:1",
            "outcome": "refuted",
            "result_refs": ["1" * 32],
            "limitations": ["Synthetic local note and discarded reply only."],
        },
        receipt=Receipt(
            format="exograph_ledger_v1",
            receipt_ref="1" * 32,
            request_id=req["id"],
            attempt_id=f"{req['id']}:1",
            attempt_number=1,
            previous_ref=None,
            test_id=req["test_id"],
            execution="completed",
            evidence_kind="counts",
            raw_bytes=None,
            request=req,
            scope="team/dock",
            counts=[1, 1, 1],
            conditions=None,
        ),
    )
    vectors.append(ConformanceVector(
        name="spoofed_exograph_ledger_provenance",
        category="wrong_condition",
        description="Caller-selected exograph_ledger_v1 format cannot bypass standalone preconditions without ledger bytes.",
        request=req,
        attempts=[att_spoof],
        expect_conformant=False,
        expected_codes=("invalid_receipt",),
    ))

    # 29. Extra unverified receipt reference in result_refs is rejected
    req = base_request(request_id="inv-extra-refs")
    att_base, _ = make_counts_attempt(req, attempt_number=1, outcome="supported", counts=[1, 2, 2])
    att_extra = AttemptRecord(
        result=dict(att_base.result, result_refs=[att_base.result["result_refs"][0], "rcpt-nonexistent"]),
        receipt=att_base.receipt,
    )
    vectors.append(ConformanceVector(
        name="unverified_extra_result_ref",
        category="receipt_presence",
        description="Result carrying an extra unverified receipt reference fails conformance.",
        request=req,
        attempts=[att_extra],
        expect_conformant=False,
        expected_codes=("unverified_extra_receipt_refs",),
    ))

    # 30. Valid retry after unmapped observation (missing_data -> decisive_support)
    req = base_request(
        request_id="inv-retry-after-unmapped",
        max_attempts=2,
        outcome_rules={"duplicate_save": "supported"},
    )
    att1, ref1 = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="inconclusive",
        counts=[1, 1, 1],
        limitations=["no_rule: Request assigns no meaning to single_save."],
    )
    att2, _ = make_counts_attempt(
        req,
        attempt_number=2,
        outcome="supported",
        counts=[1, 2, 2],
        previous_ref=ref1,
    )
    vectors.append(ConformanceVector(
        name="valid_retry_after_unmapped_observation",
        category="valid_retry",
        description="Retry is allowed after attempt 1 produced an unmapped inconclusive outcome.",
        request=req,
        attempts=[att1, att2],
        expect_conformant=True,
        expected_evidence_class="decisive_support",
        expected_negative=False,
        expected_applied_rule="duplicate_save -> supported",
        expected_test_digest=PINNED_TEST_DIGEST,
        allowed_scopes={"team/dock"},
    ))

    # 31. Valid explicit inconclusive outcome rule preserves applied_rule
    req = base_request(
        request_id="inv-explicit-inconclusive-rule",
        outcome_rules={"duplicate_save": "supported", "single_save": "inconclusive"},
    )
    att_inc_rule, _ = make_counts_attempt(
        req,
        attempt_number=1,
        outcome="inconclusive",
        counts=[1, 1, 1],
        limitations=["rule_inconclusive: Request maps single_save to inconclusive."],
    )
    vectors.append(ConformanceVector(
        name="valid_explicit_inconclusive_rule",
        category="inconclusive_evidence",
        description="Observation explicitly mapped to inconclusive passes as missing_data with applied_rule.",
        request=req,
        attempts=[att_inc_rule],
        expect_conformant=True,
        expected_evidence_class="missing_data",
        expected_negative=False,
        expected_applied_rule="single_save -> inconclusive",
        expected_test_digest=PINNED_TEST_DIGEST,
        allowed_scopes={"team/dock"},
    ))

    return vectors


def run_fixture_suite() -> dict[str, Any]:
    """Execute all self-contained fixture conformance vectors and summarize results."""
    vectors = build_vectors()
    results: list[dict[str, Any]] = []
    all_passed = True

    for vec in vectors:
        report = check_exchange(
            vec.request,
            vec.attempts,
            expected_test_digest=vec.expected_test_digest,
            expected_source_digests=vec.expected_source_digests,
            allowed_scopes=vec.allowed_scopes,
        )
        got_codes = [f["code"] for f in report["findings"]]
        matched = report["conformant"] == vec.expect_conformant
        if matched and not vec.expect_conformant:
            if any(row.get("recomputed_observation") is not None for row in report["attempts"]):
                matched = False
            if report["hypothesis_mapping"] is not None:
                matched = False
            for code in vec.expected_codes:
                if code not in got_codes:
                    matched = False
                    break
            # Every rejected attempt AND every dependent retry after it must never be
            # classified as decisive or negative.
            failed_indices = [
                f["attempt_index"] for f in report["findings"] if "attempt_index" in f
            ]
            first_failed = min(failed_indices) if failed_indices else 1
            for att_row in report["attempts"]:
                if att_row["index"] >= first_failed:
                    if att_row.get("is_negative_result") is True:
                        matched = False
                    if att_row.get("evidence_class") in ("decisive_support", "decisive_refutation"):
                        matched = False
        if matched and vec.expect_conformant:
            hm = report["hypothesis_mapping"]
            if hm is None:
                matched = False
            else:
                if hm.get("primary_hypothesis") != vec.request["hypotheses"][0]:
                    matched = False
                if hm.get("competing_hypotheses") != vec.request["hypotheses"][1:]:
                    matched = False
                if vec.expected_applied_rule is not None:
                    if hm.get("applied_rule") != vec.expected_applied_rule:
                        matched = False
                elif vec.expected_evidence_class == "missing_data":
                    if hm.get("applied_rule") is not None:
                        matched = False
                if vec.expected_evidence_class is not None and hm["evidence_class"] != vec.expected_evidence_class:
                    matched = False
                if vec.expected_negative is not None and hm["is_negative_result"] != vec.expected_negative:
                    matched = False
                if hm.get("decision_change_authorized") is not False:
                    matched = False

        if not matched:
            all_passed = False

        results.append({
            "name": vec.name,
            "category": vec.category,
            "description": vec.description,
            "expected_conformant": vec.expect_conformant,
            "actual_conformant": report["conformant"],
            "expected_codes": list(vec.expected_codes),
            "actual_codes": got_codes,
            "evidence_class": (
                report["hypothesis_mapping"]["evidence_class"]
                if report["hypothesis_mapping"]
                else None
            ),
            "passed": matched,
        })

    return {
        "mode": "fixture_conformance",
        "passed": all_passed,
        "total_vectors": len(results),
        "passed_vectors": sum(1 for r in results if r["passed"]),
        "vectors": results,
    }
