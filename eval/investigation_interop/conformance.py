"""Core conformance verifier for v1 investigation requests, results, and receipts.

Verifies that a returned result actually answers the original request:
- Identifiers match across request, result envelope, attempt chain, and supporting receipt.
- Every receipt binds back to the exact original request (including ordered hypotheses and rules).
- Permitted evidence decoders are selected by test_id and receipt provenance, with mutually
  exclusive evidence payloads so contradictory evidence cannot be ignored.
- Content-addressed sha256: references require raw receipt bytes for digest verification.
- Experimental preconditions were met (missing/inconclusive evidence is never treated as refuted).
- Test identity, digests, sources, and variant presence/values do not silently change.
- Access scope boundaries stop processing immediately and redact disallowed evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .schema import (
    EXECUTIONS,
    KNOWN_TEST_OBSERVATIONS,
    canonical_json,
    extract_sha256_ref,
    is_attempt_id,
    is_id,
    is_opaque_ref,
    is_result_ref,
    is_sha256_hex,
    is_text,
    parse_attempt_number,
    parse_json_bytes,
    sha256_bytes,
    validate_request,
    validate_result,
)

# Factory retry_after_ack_loss trace grammar, matching the documented exchange in
# bigthonk/factory#110. Used purely for read-only verification of exported traces.
FACTORY_RETRY_ANSWERS: dict[str, dict[str, str]] = {
    "reconcile": {
        "single_save": r"D1 (R0 )+S LOST (R1 )+E1:verified D2 (R1 )+E2:verified",
        "duplicate_save": (
            r"D1 (R0 )+S LOST (R1 )*E1:(verified|review) "
            r"D2 (R1 )+S OK (R2 )*E2:(verified|review)"
        ),
    },
    "append_again": {
        "duplicate_save": r"D1 (R0 )+S LOST E1:unknown D2 (R1 )+S OK E2:saved",
    },
}
FACTORY_RETRY_COPIES: dict[str, int] = {
    "single_save": 1,
    "duplicate_save": 2,
}

# Required fields for standalone receipts. `request` is mandatory so a receipt cannot
# bypass hypothesis-order and outcome-rule binding by omitting the original request.
STANDALONE_RECEIPT_FIELDS = frozenset({
    "version",
    "request_id",
    "request",
    "attempt_id",
    "attempt_number",
    "previous_ref",
    "test_id",
    "test_digest",
    "execution",
    "evidence_kind",
})
STANDALONE_OPTIONAL_FIELDS = frozenset({
    "receipt_ref",
    "hypotheses",
    "target_hypothesis",
    "outcome_rules",
    "source_digests",
    "subject",
    "scope",
    "claimed_observation",
    "counts",
    "conditions",
    "trace",
    "saved",
})

GENERIC_CONDITIONS_KEYS = frozenset({
    "preconditions_met",
    "evidence_complete",
    "observed_condition",
})
COUNTS_CONDITIONS_KEYS = frozenset({
    "ack_lost",
    "retry_performed",
    "same_checksum_retry",
})


@dataclass(frozen=True)
class Receipt:
    """Normalized supporting receipt checked independently of the runner."""

    format: str
    receipt_ref: str
    request_id: str
    attempt_id: str
    attempt_number: int | None
    previous_ref: str | None
    test_id: str
    execution: str
    evidence_kind: str  # "counts" | "factory_trace" | "conditions"
    raw_bytes: bytes | None = None
    request: dict[str, Any] | None = None
    hypotheses: list[str] | None = None
    target_hypothesis: str | None = None
    outcome_rules: dict[str, str] | None = None
    test_digest: str | None = None
    source_digests: dict[str, str] | None = None
    subject: str | None = None
    scope: str | None = None
    claimed_observation: str | None = None
    counts: list[Any] | None = None
    conditions: dict[str, Any] | None = None
    trace: list[dict[str, Any]] | None = None
    saved: list[dict[str, Any]] | None = None
    scope_rejected: bool = False


@dataclass(frozen=True)
class AttemptRecord:
    """One attempt in an investigation exchange: the v1 result plus its receipt (if present)."""

    result: Any
    receipt: Receipt | None = None


def parse_standalone_receipt(
    raw: bytes,
    expected_ref: str | None = None,
    *,
    allowed_scopes: set[str] | None = None,
) -> Receipt:
    """Parse and validate a self-contained v1 conformance receipt JSON document.

    When allowed_scopes is set, scope is checked immediately after JSON parsing before
    inspecting any other fields so disallowed receipts never leak field names or data.
    """
    data = parse_json_bytes(raw)
    if type(data) is not dict:
        raise ValueError("receipt must be a JSON object")

    if allowed_scopes is not None:
        raw_scope = data.get("scope")
        if type(raw_scope) is not str or raw_scope not in allowed_scopes:
            return Receipt(
                format="standalone_v1",
                receipt_ref=expected_ref or "redacted",
                request_id="redacted",
                attempt_id="redacted",
                attempt_number=None,
                previous_ref=None,
                test_id="redacted",
                execution="error",
                evidence_kind="counts",
                scope=None,
                scope_rejected=True,
            )

    keys = set(data)
    missing = sorted(STANDALONE_RECEIPT_FIELDS - keys)
    extra = sorted(keys - (STANDALONE_RECEIPT_FIELDS | STANDALONE_OPTIONAL_FIELDS))
    if missing:
        raise ValueError(f"receipt missing required fields: {', '.join(missing)}")
    if extra:
        # Never quote unknown field names to avoid leaking unexpected data.
        raise ValueError("receipt contains unknown fields")

    if not (type(data["version"]) is int and data["version"] == 1):
        raise ValueError("receipt version must be integer 1")
    if "receipt_ref" in data:
        if not is_result_ref(data["receipt_ref"]):
            raise ValueError("receipt_ref must be a valid opaque handle")
        receipt_ref = data["receipt_ref"]
    elif expected_ref is not None and extract_sha256_ref(expected_ref) is not None:
        # Content-addressed standalone receipt: ref is derived from the file's sha256.
        receipt_ref = expected_ref
    else:
        raise ValueError("receipt missing required fields: receipt_ref")

    if not is_id(data["request_id"]):
        raise ValueError("receipt request_id is invalid")
    if type(data["request"]) is not dict:
        raise ValueError("receipt request snapshot must be a JSON object")
    if not is_attempt_id(data["attempt_id"]):
        raise ValueError("receipt attempt_id is invalid")
    if not (type(data["attempt_number"]) is int and data["attempt_number"] >= 1):
        raise ValueError("receipt attempt_number must be a positive integer")
    prev = data["previous_ref"]
    if prev is not None and not is_result_ref(prev):
        raise ValueError("receipt previous_ref must be null or an opaque handle")
    if not is_id(data["test_id"]):
        raise ValueError("receipt test_id is invalid")
    td = data["test_digest"]
    if td is not None and not is_sha256_hex(td):
        raise ValueError("receipt test_digest must be null or 64-char hex sha256")
    if data["execution"] not in EXECUTIONS:
        raise ValueError("receipt execution is invalid")
    evidence_kind = data["evidence_kind"]
    if evidence_kind not in ("counts", "factory_trace", "conditions"):
        raise ValueError("receipt evidence_kind is invalid")

    source_digests = data.get("source_digests")
    if source_digests is not None:
        if (
            type(source_digests) is not dict
            or not source_digests
            or not all(is_text(k, 256) and is_sha256_hex(v) for k, v in source_digests.items())
        ):
            raise ValueError("receipt source_digests must map file names to sha256 hex digests")

    hypotheses = data.get("hypotheses")
    if hypotheses is not None:
        if type(hypotheses) is not list or not all(is_text(h) for h in hypotheses):
            raise ValueError("receipt hypotheses must be an array of non-empty strings")

    target_hypothesis = data.get("target_hypothesis")
    if target_hypothesis is not None and not is_text(target_hypothesis):
        raise ValueError("receipt target_hypothesis must be a non-empty string")

    outcome_rules = data.get("outcome_rules")
    if outcome_rules is not None:
        if type(outcome_rules) is not dict or not all(
            is_id(k) and type(v) is str for k, v in outcome_rules.items()
        ):
            raise ValueError("receipt outcome_rules must be a string-to-string object")

    subject = data.get("subject")
    if subject is not None and not is_id(subject):
        raise ValueError("receipt subject must be an identifier")

    scope = data.get("scope")
    if scope is not None and not is_opaque_ref(scope):
        raise ValueError("receipt scope must be an opaque scope identifier")

    claimed_obs = data.get("claimed_observation")
    if claimed_obs is not None and not is_id(claimed_obs):
        raise ValueError("receipt claimed_observation must be null or an identifier")

    counts = data.get("counts")
    if counts is not None and type(counts) is not list:
        raise ValueError("receipt counts must be an array or null")

    conditions = data.get("conditions")
    if conditions is not None and type(conditions) is not dict:
        raise ValueError("receipt conditions must be an object or null")

    trace = data.get("trace")
    if trace is not None and (type(trace) is not list or not all(type(row) is dict for row in trace)):
        raise ValueError("receipt trace must be an array of objects or null")

    saved = data.get("saved")
    if saved is not None and (type(saved) is not list or not all(type(row) is dict for row in saved)):
        raise ValueError("receipt saved must be an array of objects or null")

    return Receipt(
        format="standalone_v1",
        receipt_ref=receipt_ref,
        request_id=data["request_id"],
        attempt_id=data["attempt_id"],
        attempt_number=data["attempt_number"],
        previous_ref=prev,
        test_id=data["test_id"],
        execution=data["execution"],
        evidence_kind=evidence_kind,
        raw_bytes=raw,
        request=data["request"],
        hypotheses=hypotheses,
        target_hypothesis=target_hypothesis,
        outcome_rules=outcome_rules,
        test_digest=td,
        source_digests=source_digests,
        subject=subject,
        scope=scope,
        claimed_observation=claimed_obs,
        counts=counts,
        conditions=conditions,
        trace=trace,
        saved=saved,
    )


def _allowed_evidence_kinds(receipt_format: str, test_id: str) -> tuple[str, ...]:
    """Select permitted evidence decoders by test_id and receipt provenance."""
    if receipt_format == "exograph_ledger_v1":
        return ("counts",)
    if receipt_format == "factory_evidence_v1":
        return ("factory_trace",)
    if test_id == "retry_after_ack_loss":
        return ("counts", "factory_trace")
    return ("conditions",)


def _check_mutually_exclusive_payload(receipt: Receipt) -> str | None:
    """Reject receipts mixing evidence fields belonging to different decoders."""
    if receipt.evidence_kind == "counts":
        if receipt.trace is not None or receipt.saved is not None:
            return "Counts receipt must not also include trace or saved records."
        if receipt.subject is not None and receipt.subject in ("ack_kept", "stalled"):
            return "Counts receipt carries a non-decisive control subject."
    elif receipt.evidence_kind == "factory_trace":
        if receipt.counts is not None or receipt.conditions is not None:
            return "Factory trace receipt must not also include counts or conditions fields."
    elif receipt.evidence_kind == "conditions":
        if receipt.counts is not None or receipt.trace is not None or receipt.saved is not None:
            return "Conditions receipt must not also include counts, trace, or saved fields."
    return None


def _tokenize_factory_trace(trace: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any] | None]:
    """Tokenize a Factory retry_after_ack_loss trace strictly (True != 1)."""
    decision: dict[str, Any] | None = None
    for row in trace:
        if row.get("event") == "deliver" and type(row.get("number")) is int and row["number"] == 1:
            rec = row.get("record")
            if type(rec) is dict and is_text(rec.get("attempt"), 256):
                decision = rec
                break
    if decision is None:
        return ["?" for _ in trace], None

    decision_key = canonical_json(decision)
    attempt_name = decision["attempt"]
    token_map: dict[str, str] = {
        canonical_json({"event": "saved", "record": attempt_name}): "S",
        canonical_json({"event": "ack", "state": "lost"}): "LOST",
        canonical_json({"event": "ack", "state": "received"}): "OK",
    }
    for n in (1, 2):
        token_map[canonical_json({"event": "deliver", "number": n, "record": decision})] = f"D{n}"
        for status in ("verified", "review", "unknown", "saved"):
            token_map[canonical_json({"event": "delivered", "number": n, "status": status})] = f"E{n}:{status}"
    for n in (0, 1, 2):
        token_map[canonical_json({"event": "read", "records": n})] = f"R{n}"

    tokens = [token_map.get(canonical_json(row), "?") for row in trace]
    return tokens, {"decision_key": decision_key}


def recompute_observation(
    receipt: Receipt,
    test_id: str,
) -> tuple[str | None, str | None, str | None]:
    """Recompute (observation, gap_kind, detail) from raw receipt evidence.

    gap_kind is one of:
    - None: decisive observation was recomputed
    - "execution_failed": execution != "completed"
    - "wrong_condition": required experimental condition was explicitly not established
    - "inconclusive_evidence": evidence is missing or inconsistent
    - "invalid_receipt": structural corruption, mixed decoders, or missing mandatory fields
    """
    allowed_kinds = _allowed_evidence_kinds(receipt.format, test_id)
    if receipt.evidence_kind not in allowed_kinds:
        return (
            None,
            "invalid_receipt",
            f"evidence_kind {receipt.evidence_kind!r} is not permitted for test {test_id!r} "
            f"under format {receipt.format!r}.",
        )

    conflict = _check_mutually_exclusive_payload(receipt)
    if conflict is not None:
        return None, "invalid_receipt", conflict

    if receipt.execution != "completed":
        if (
            receipt.evidence_kind == "factory_trace"
            and receipt.execution in ("not_started", "interrupted")
            and (receipt.trace is not None or receipt.saved is not None)
        ):
            return (
                None,
                "invalid_receipt",
                "Attempt that recorded nothing must not carry trace or saved records.",
            )
        return None, "execution_failed", f"Execution ended with status {receipt.execution!r}."

    if receipt.evidence_kind == "counts":
        counts = receipt.counts
        if (
            type(counts) is not list
            or len(counts) != 3
            or any(n is not None and not (type(n) is int and n >= 0) for n in counts)
        ):
            return None, "invalid_receipt", "Counts evidence must be a 3-element array of non-negative integers or null."

        if receipt.format == "exograph_ledger_v1":
            # Documented exception: Exograph #915's local ledger stores only counts and relies
            # on the trusted local executor for the discarded-reply precondition.
            conds = receipt.conditions or {}
        else:
            # Standalone counts receipts must structurally provide affirmative boolean preconditions.
            conds = receipt.conditions
            if type(conds) is not dict:
                return (
                    None,
                    "invalid_receipt",
                    "Standalone counts receipt must affirmatively record experimental conditions.",
                )
            extra_keys = set(conds) - COUNTS_CONDITIONS_KEYS
            if extra_keys:
                return None, "invalid_receipt", f"Unknown condition keys: {', '.join(sorted(extra_keys))}."
            if "ack_lost" not in conds or "retry_performed" not in conds:
                return (
                    None,
                    "invalid_receipt",
                    "Standalone counts receipt must explicitly record boolean ack_lost and retry_performed.",
                )

        for key in COUNTS_CONDITIONS_KEYS:
            if key in conds and type(conds[key]) is not bool:
                return None, "invalid_receipt", f"Condition flag {key!r} must be a boolean."
        if conds.get("ack_lost") is False:
            return None, "wrong_condition", "Acknowledgement was not lost; fault precondition was not met."
        if conds.get("retry_performed") is False:
            return None, "wrong_condition", "Retry was not performed; test precondition was not met."
        if conds.get("same_checksum_retry") is True:
            return None, "wrong_condition", "Retry reused the original checksum instead of testing the requested condition."

        if test_id != "retry_after_ack_loss":
            return None, "invalid_receipt", f"No count-based observation decoder for test {test_id!r}."

        if counts == [1, 2, 2]:
            return "duplicate_save", None, None
        if counts == [1, 1, 1]:
            return "single_save", None, None
        if counts[0] is not None and counts[0] != 1:
            return None, "wrong_condition", "Initial write did not land once before the retry."
        return None, "inconclusive_evidence", "Counts are missing or disagree across retry and rebuild."

    if receipt.evidence_kind == "factory_trace":
        if test_id != "retry_after_ack_loss":
            return None, "invalid_receipt", f"No trace decoder for test {test_id!r}."
        if receipt.trace is None:
            return None, "inconclusive_evidence", "Trace is missing from the receipt."
        tokens, meta = _tokenize_factory_trace(receipt.trace)
        if not tokens or "LOST" not in tokens:
            return None, "wrong_condition", "No lost acknowledgement appears in the trace."
        if not tokens[-1].startswith("E2:"):
            return None, "inconclusive_evidence", "Second delivery did not complete in the trace."
        if not receipt.saved:
            return None, "inconclusive_evidence", "Saved records could not be read back."
        assert meta is not None
        decision_key = meta["decision_key"]
        if any(canonical_json(row) != decision_key for row in receipt.saved):
            return None, "wrong_condition", "Saved records do not match the delivered decision."
        subject = receipt.subject or ""
        patterns = FACTORY_RETRY_ANSWERS.get(subject, {})
        joined = " ".join(tokens)
        for obs, pattern in patterns.items():
            if re.fullmatch(pattern, joined) and len(receipt.saved) == FACTORY_RETRY_COPIES[obs]:
                return obs, None, None
        if subject == "ack_kept":
            return None, "wrong_condition", "Control variant ack_kept cannot establish ack loss."
        return None, "inconclusive_evidence", "Trace history does not establish what the retry did."

    if receipt.evidence_kind == "conditions":
        conds = receipt.conditions
        if type(conds) is not dict or set(conds) != GENERIC_CONDITIONS_KEYS:
            return (
                None,
                "invalid_receipt",
                "Generic conditions receipt must provide exactly preconditions_met, evidence_complete, and observed_condition.",
            )
        pre_met = conds["preconditions_met"]
        complete = conds["evidence_complete"]
        if type(pre_met) is not bool or type(complete) is not bool:
            return None, "invalid_receipt", "preconditions_met and evidence_complete must be booleans."
        if not pre_met:
            return None, "wrong_condition", "Required experimental preconditions were not met."
        if not complete:
            return None, "inconclusive_evidence", "Supporting evidence is incomplete."
        obs = conds["observed_condition"]
        if obs is None:
            return None, "inconclusive_evidence", "No decisive condition was observed."
        if not is_id(obs):
            return None, "invalid_receipt", "observed_condition must be an identifier or null."
        return obs, None, None

    return None, "invalid_receipt", f"Unsupported evidence_kind {receipt.evidence_kind!r}."


def _add(findings: list[dict[str, Any]], code: str, message: str, attempt_index: int | None = None) -> None:
    entry: dict[str, Any] = {"code": code, "message": message}
    if attempt_index is not None:
        entry["attempt_index"] = attempt_index
    findings.append(entry)


def _check_request_snapshot(
    request: dict[str, Any],
    receipt: Receipt,
    findings: list[dict[str, Any]],
    attempt_idx: int,
) -> None:
    """Require and verify exact binding between receipt and the original request."""
    snap = receipt.request
    if snap is None:
        _add(
            findings,
            "missing_request_binding",
            "Receipt must bind to the original approved request (hypotheses and outcome_rules).",
            attempt_idx,
        )
    else:
        snap_errors = validate_request(snap)
        if snap_errors:
            _add(findings, "invalid_receipt", "Receipt embeds an invalid request snapshot.", attempt_idx)
        else:
            if snap["id"] != request["id"]:
                _add(
                    findings,
                    "receipt_request_mismatch",
                    "Receipt embeds a different request id than the original request.",
                    attempt_idx,
                )
            if snap["test_id"] != request["test_id"]:
                _add(
                    findings,
                    "changed_test",
                    "Receipt ran a different test_id than the original request.",
                    attempt_idx,
                )
            if snap["hypotheses"] != request["hypotheses"]:
                _add(
                    findings,
                    "hypothesis_mapping_mismatch",
                    "Receipt hypotheses differ in content or order from the original request.",
                    attempt_idx,
                )
            if snap["outcome_rules"] != request["outcome_rules"]:
                _add(
                    findings,
                    "outcome_rule_mismatch",
                    "Receipt outcome_rules differ from the original request.",
                    attempt_idx,
                )
            if (
                snap["id"] == request["id"]
                and snap["test_id"] == request["test_id"]
                and snap["hypotheses"] == request["hypotheses"]
                and snap["outcome_rules"] == request["outcome_rules"]
                and canonical_json(snap) != canonical_json(request)
            ):
                _add(
                    findings,
                    "receipt_request_mismatch",
                    "Receipt request content (question, refs, or max_attempts) differs from the original request.",
                    attempt_idx,
                )

    if receipt.hypotheses is not None and receipt.hypotheses != request["hypotheses"]:
        _add(
            findings,
            "hypothesis_mapping_mismatch",
            "Receipt hypotheses do not match the original request's ordered hypotheses.",
            attempt_idx,
        )
    if receipt.target_hypothesis is not None and receipt.target_hypothesis != request["hypotheses"][0]:
        _add(
            findings,
            "hypothesis_mapping_mismatch",
            "Receipt target_hypothesis does not match the request's primary hypothesis.",
            attempt_idx,
        )
    if receipt.outcome_rules is not None and receipt.outcome_rules != request["outcome_rules"]:
        _add(
            findings,
            "outcome_rule_mismatch",
            "Receipt outcome_rules do not match the original request.",
            attempt_idx,
        )


def _classify_outcome(outcome: str, request: dict[str, Any], observation: str | None) -> dict[str, Any]:
    primary = request["hypotheses"][0]
    competing = request["hypotheses"][1:]
    applied_rule = (
        f"{observation} -> {request['outcome_rules'][observation]}"
        if observation is not None and observation in request["outcome_rules"]
        else None
    )
    if outcome == "supported":
        return {
            "primary_hypothesis": primary,
            "competing_hypotheses": competing,
            "applied_rule": applied_rule,
            "evidence_class": "decisive_support",
            "is_negative_result": False,
            "conclusion_status": "supports_primary_hypothesis",
            "decision_change_authorized": False,
        }
    if outcome == "refuted":
        return {
            "primary_hypothesis": primary,
            "competing_hypotheses": competing,
            "applied_rule": applied_rule,
            "evidence_class": "decisive_refutation",
            "is_negative_result": True,
            "conclusion_status": "refutes_primary_hypothesis",
            "decision_change_authorized": False,
        }
    return {
        "primary_hypothesis": primary,
        "competing_hypotheses": competing,
        "applied_rule": applied_rule,
        "evidence_class": "missing_data",
        "is_negative_result": False,
        "conclusion_status": "missing_data_no_conclusion",
        "decision_change_authorized": False,
    }


def check_exchange(
    request: Any,
    attempts: list[AttemptRecord],
    *,
    expected_test_digest: str | None = None,
    expected_source_digests: dict[str, str] | None = None,
    allowed_scopes: set[str] | None = None,
) -> dict[str, Any]:
    """Verify an exchange (one or more attempts) against the original v1 request.

    Returns a structured JSON-serializable report. Never executes any test.
    """
    findings: list[dict[str, Any]] = []

    req_errors = validate_request(request)
    if req_errors:
        for err in req_errors:
            _add(findings, err["code"], f"{err['field']}: {err['message']}")
        return {
            "conformant": False,
            "request_id": request.get("id") if type(request) is dict else None,
            "attempt_count": len(attempts),
            "findings": findings,
            "attempts": [],
            "hypothesis_mapping": None,
        }

    if not attempts:
        _add(findings, "missing_result", "At least one result attempt is required.")
        return {
            "conformant": False,
            "request_id": request["id"],
            "attempt_count": 0,
            "findings": findings,
            "attempts": [],
            "hypothesis_mapping": None,
        }

    chain_broken = False
    if len(attempts) > request["max_attempts"]:
        _add(
            findings,
            "max_attempts_exceeded",
            f"Received {len(attempts)} attempts, exceeding request max_attempts={request['max_attempts']}.",
        )
        chain_broken = True

    seen_attempt_ids: set[str] = set()
    seen_receipt_refs: set[str] = set()
    has_baseline = False
    baseline_test_digest: str | None = expected_test_digest
    baseline_sources: dict[str, str] | None = expected_source_digests
    baseline_subject: str | None = None
    prev_conclusive: bool = False
    prev_receipt_ref: str | None = None

    attempt_summaries: list[dict[str, Any]] = []
    last_mapping: dict[str, Any] | None = None

    for idx, entry in enumerate(attempts, 1):
        findings_before = len(findings)
        res = entry.result
        rcpt = entry.receipt
        res_errors = validate_result(res)
        if res_errors:
            for err in res_errors:
                _add(findings, err["code"], f"{err['field']}: {err['message']}", idx)
            attempt_summaries.append({
                "index": idx,
                "valid_envelope": False,
                "evidence_class": "rejected",
                "is_negative_result": False,
            })
            chain_broken = True
            continue

        # 1. Request and attempt identifier correlation.
        if res["request_id"] != request["id"]:
            _add(
                findings,
                "request_id_mismatch",
                f"Result request_id {res['request_id']!r} does not match request id {request['id']!r}.",
                idx,
            )

        attempt_id = res["attempt_id"]
        is_duplicate_attempt = attempt_id in seen_attempt_ids
        if is_duplicate_attempt:
            _add(
                findings,
                "duplicate_attempt",
                f"Duplicate attempt_id {attempt_id!r} in attempt history.",
                idx,
            )
            chain_broken = True
        seen_attempt_ids.add(attempt_id)

        parsed_num = parse_attempt_number(request["id"], attempt_id)
        if parsed_num is None:
            if res["request_id"] == request["id"]:
                _add(
                    findings,
                    "invalid_attempt_id",
                    f"attempt_id {attempt_id!r} must have canonical form '<request_id>:<attempt_number>'.",
                    idx,
                )
        else:
            if parsed_num > request["max_attempts"]:
                _add(
                    findings,
                    "max_attempts_exceeded",
                    f"Attempt number {parsed_num} exceeds max_attempts={request['max_attempts']}.",
                    idx,
                )
                chain_broken = True
            elif parsed_num != idx and not is_duplicate_attempt:
                if idx == 1 and parsed_num > 1:
                    _add(
                        findings,
                        "incomplete_attempt_history",
                        f"History starts at attempt {parsed_num}; earlier attempts are required to validate retries.",
                        idx,
                    )
                else:
                    _add(
                        findings,
                        "invalid_attempt_chain",
                        f"Expected sequential attempt {idx}, got {parsed_num}.",
                        idx,
                    )
                chain_broken = True

        if prev_conclusive:
            _add(
                findings,
                "retry_after_conclusive",
                "A retry attempt was recorded after an earlier attempt already reached a decisive outcome.",
                idx,
            )
            chain_broken = True

        # Reject extra unverified receipt references and track duplicates across all refs.
        if len(res["result_refs"]) != 1:
            _add(
                findings,
                "unverified_extra_receipt_refs",
                "Each attempt must reference exactly one verifiable supporting receipt.",
                idx,
            )
        for ref_item in res["result_refs"]:
            if ref_item in seen_receipt_refs:
                _add(
                    findings,
                    "duplicate_attempt",
                    f"Receipt reference {ref_item!r} is reused across multiple attempts.",
                    idx,
                )
                chain_broken = True
            seen_receipt_refs.add(ref_item)
        primary_ref = res["result_refs"][0]

        # 2. Supporting receipt presence.
        if rcpt is None:
            _add(
                findings,
                "missing_receipt",
                f"Supporting receipt for {primary_ref!r} is missing.",
                idx,
            )
            attempt_summaries.append({
                "index": idx,
                "attempt_id": attempt_id,
                "outcome": res["outcome"],
                "recomputed_observation": None,
                "evidence_class": "rejected",
                "is_negative_result": False,
                "receipt_present": False,
            })
            prev_receipt_ref = primary_ref
            chain_broken = True
            if res["outcome"] in ("supported", "refuted"):
                prev_conclusive = True
            continue

        # 3. Access scope boundary check BEFORE inspecting or reporting receipt evidence.
        if rcpt.scope_rejected or (
            allowed_scopes is not None
            and (rcpt.scope is None or rcpt.scope not in allowed_scopes)
        ):
            _add(
                findings,
                "scope_boundary_violation",
                "Receipt scope is missing or outside the allowed access boundary; evidence redacted.",
                idx,
            )
            attempt_summaries.append({
                "index": idx,
                "attempt_id": attempt_id,
                "outcome": None,
                "recomputed_observation": None,
                "evidence_class": "redacted",
                "is_negative_result": False,
                "receipt_present": True,
                "redacted": True,
            })
            prev_receipt_ref = primary_ref
            chain_broken = True
            continue

        # 4. Receipt reference, digest, and chain integrity.
        if rcpt.receipt_ref != primary_ref:
            _add(
                findings,
                "receipt_ref_mismatch",
                "Supporting receipt ref does not match result.result_refs[0].",
                idx,
            )

        expected_sha = extract_sha256_ref(primary_ref)
        if expected_sha is not None:
            if rcpt.raw_bytes is None:
                _add(
                    findings,
                    "receipt_digest_mismatch",
                    "Content-addressed sha256 receipt reference requires raw receipt bytes for digest verification.",
                    idx,
                )
            elif sha256_bytes(rcpt.raw_bytes) != expected_sha:
                _add(
                    findings,
                    "receipt_digest_mismatch",
                    "Receipt bytes do not match the sha256 digest in result_refs.",
                    idx,
                )

        if rcpt.request_id != request["id"]:
            _add(
                findings,
                "receipt_request_mismatch",
                "Supporting receipt belongs to a different request_id than the original request.",
                idx,
            )

        if rcpt.attempt_id != attempt_id:
            _add(
                findings,
                "receipt_attempt_mismatch",
                "Supporting receipt attempt_id does not match result attempt_id.",
                idx,
            )

        if rcpt.attempt_number is not None and parsed_num is not None and rcpt.attempt_number != parsed_num:
            _add(
                findings,
                "receipt_attempt_mismatch",
                "Supporting receipt attempt_number disagrees with result attempt_id.",
                idx,
            )

        if idx == 1:
            if rcpt.previous_ref is not None:
                _add(
                    findings,
                    "invalid_attempt_chain",
                    "First attempt receipt must not point to a previous attempt.",
                    idx,
                )
                chain_broken = True
        else:
            if rcpt.previous_ref != prev_receipt_ref:
                _add(
                    findings,
                    "invalid_attempt_chain",
                    "Retry receipt previous_ref does not link to the preceding attempt receipt.",
                    idx,
                )
                chain_broken = True

        # 5. Request snapshot, hypothesis mapping, and test identity/continuity checks.
        _check_request_snapshot(request, rcpt, findings, idx)

        if rcpt.test_id != request["test_id"]:
            _add(
                findings,
                "changed_test",
                f"Receipt executed test {rcpt.test_id!r}, not requested test {request['test_id']!r}.",
                idx,
            )

        if not has_baseline:
            if expected_test_digest is not None:
                if rcpt.test_digest != expected_test_digest:
                    _add(
                        findings,
                        "changed_test",
                        "Receipt test_digest does not match the expected test digest.",
                        idx,
                    )
            else:
                baseline_test_digest = rcpt.test_digest

            if expected_source_digests is not None:
                if rcpt.source_digests != expected_source_digests:
                    _add(
                        findings,
                        "changed_test",
                        "Receipt source digests differ from the expected test sources.",
                        idx,
                    )
            else:
                baseline_sources = rcpt.source_digests

            baseline_subject = rcpt.subject
            has_baseline = True
        else:
            # Enforce continuity of BOTH presence and value across retry attempts.
            if rcpt.test_digest != baseline_test_digest:
                _add(
                    findings,
                    "changed_test",
                    "Receipt test_digest changed or disappeared between retry attempts.",
                    idx,
                )
            if rcpt.source_digests != baseline_sources:
                _add(
                    findings,
                    "changed_test",
                    "Receipt source digests changed or disappeared between retry attempts.",
                    idx,
                )
            if rcpt.subject != baseline_subject:
                _add(
                    findings,
                    "changed_test",
                    "Test variant/subject changed or was omitted between retry attempts.",
                    idx,
                )

        # 6. Recompute observation and verify outcome rules + missing-data distinction.
        recomputed_obs, gap_kind, gap_detail = recompute_observation(rcpt, request["test_id"])
        verified_outcome: str | None = None

        if gap_kind == "invalid_receipt":
            _add(findings, "invalid_receipt", gap_detail or "Receipt payload is structurally invalid.", idx)
        elif gap_kind == "execution_failed":
            verified_outcome = "failed"
            if rcpt.claimed_observation is not None:
                _add(
                    findings,
                    "observation_mismatch",
                    "Failed attempt must not claim an affirmative observation.",
                    idx,
                )
            if res["outcome"] != "failed":
                _add(
                    findings,
                    "outcome_rule_mismatch",
                    f"Failed execution ({rcpt.execution}) cannot report outcome {res['outcome']!r}.",
                    idx,
                )
            if not res["limitations"]:
                _add(
                    findings,
                    "missing_limitations",
                    "A failed result must include limitations explaining that data is missing.",
                    idx,
                )
        elif recomputed_obs is None:
            verified_outcome = "inconclusive"
            if rcpt.claimed_observation is not None:
                _add(
                    findings,
                    "observation_mismatch",
                    "Receipt claims an observation when evidence could not establish one.",
                    idx,
                )
            if res["outcome"] in ("supported", "refuted"):
                code = "wrong_condition" if gap_kind == "wrong_condition" else "inconclusive_claimed_decisive"
                _add(
                    findings,
                    code,
                    gap_detail or "Missing or inconclusive evidence cannot support or refute a hypothesis.",
                    idx,
                )
            elif res["outcome"] != "inconclusive":
                _add(
                    findings,
                    "outcome_rule_mismatch",
                    f"Completed run with no decisive observation must report 'inconclusive', not {res['outcome']!r}.",
                    idx,
                )
            if not res["limitations"]:
                _add(
                    findings,
                    "missing_limitations",
                    "An inconclusive result must include limitations distinguishing missing data from a negative result.",
                    idx,
                )
        else:
            known_obs = KNOWN_TEST_OBSERVATIONS.get(request["test_id"])
            if known_obs is not None and recomputed_obs not in known_obs:
                _add(
                    findings,
                    "wrong_condition",
                    f"Observed condition {recomputed_obs!r} is not valid for test {request['test_id']!r}.",
                    idx,
                )
            if rcpt.claimed_observation is not None and rcpt.claimed_observation != recomputed_obs:
                _add(
                    findings,
                    "observation_mismatch",
                    f"Receipt claimed observation {rcpt.claimed_observation!r}, but evidence yields {recomputed_obs!r}.",
                    idx,
                )
            expected_outcome = request["outcome_rules"].get(recomputed_obs, "inconclusive")
            verified_outcome = expected_outcome
            if res["outcome"] != expected_outcome:
                _add(
                    findings,
                    "outcome_rule_mismatch",
                    f"Observation {recomputed_obs!r} maps to {expected_outcome!r}, not {res['outcome']!r}.",
                    idx,
                )
            if expected_outcome == "inconclusive" and not res["limitations"]:
                _add(
                    findings,
                    "missing_limitations",
                    "An inconclusive result must include limitations explaining why no conclusion was reached.",
                    idx,
                )

        attempt_failed = chain_broken or (len(findings) > findings_before)
        if attempt_failed or verified_outcome is None:
            attempt_summaries.append({
                "index": idx,
                "attempt_id": attempt_id,
                "outcome": res["outcome"],
                "recomputed_observation": recomputed_obs,
                "evidence_class": "rejected",
                "is_negative_result": False,
                "receipt_present": True,
                "receipt_format": rcpt.format,
            })
        else:
            mapping = _classify_outcome(verified_outcome, request, recomputed_obs)
            last_mapping = mapping
            attempt_summaries.append({
                "index": idx,
                "attempt_id": attempt_id,
                "outcome": verified_outcome,
                "recomputed_observation": recomputed_obs,
                "evidence_class": mapping["evidence_class"],
                "is_negative_result": mapping["is_negative_result"],
                "receipt_present": True,
                "receipt_format": rcpt.format,
            })

        prev_receipt_ref = primary_ref
        # Retry eligibility depends on the verified outcome: inconclusive/failed (including
        # unmapped observations classified as missing_data) remains eligible for retry.
        if verified_outcome in ("supported", "refuted"):
            prev_conclusive = True

    return {
        "conformant": len(findings) == 0,
        "request_id": request["id"],
        "test_id": request["test_id"],
        "attempt_count": len(attempts),
        "findings": findings,
        "attempts": attempt_summaries,
        "hypothesis_mapping": last_mapping if len(findings) == 0 else None,
    }
