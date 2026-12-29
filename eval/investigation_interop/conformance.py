"""Core conformance verifier for v1 investigation requests, results, and receipts.

Verifies that a returned result actually answers the original request:
- Identifiers match across request, result envelope, attempt chain, and supporting receipt.
- Every receipt binds back to the exact original request (including ordered hypotheses and rules).
- Permitted evidence decoders are selected by test_id and independently verified provenance,
  with mutually exclusive evidence payloads so contradictory evidence cannot be ignored.
- Original receipt bytes are decoded again and checked for type-sensitive equality.
  Only the newly decoded evidence is evaluated. Factory envelopes must match the seal.
- Exograph trusted-ledger provenance is independently verified against raw ledger bytes and
  producer invariants inside check_exchange (cannot be spoofed via format string alone).
- Experimental preconditions (including checksum freshness for standalone retry_after_ack_loss)
  must be affirmatively recorded; missing/inconclusive evidence is never treated as refuted.
- All supplied evidence (including trace event and saved-record shapes) is validated even on
  failed executions.
- Rejected prerequisite attempts invalidate all dependent retry attempts.
- Access scope boundaries fire before any result-derived diagnostics and redact disallowed data.
"""

from __future__ import annotations

from dataclasses import dataclass, fields as dataclass_fields
import re
from typing import Any

from .schema import (
    EXECUTIONS,
    FACTORY_MAX_REFS,
    KNOWN_TEST_OBSERVATIONS,
    MAX_REF_LEN,
    canonical_json,
    extract_sha256_ref,
    is_attempt_id,
    is_exograph_ref,
    is_id,
    is_opaque_ref,
    is_result_ref,
    is_sha256_hex,
    is_text,
    parse_attempt_number,
    parse_json_bytes,
    sha256_bytes,
    sha256_canonical,
    validate_request,
    validate_result,
)

# Fixed producer invariants of examples/investigations/investigate.py (#915).
EXOGRAPH_915_VAULT = "team/dock"
EXOGRAPH_915_DECISION = "d1"
EXOGRAPH_915_PLAN = {
    "version": 1,
    "question": "Does retrying on a fresh checksum after a lost reply duplicate the decision?",
    "hypotheses": ["The retry saves a second copy.", "The retry leaves one copy."],
    "test_id": "retry_after_ack_loss",
    "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
    "max_attempts": 2,
}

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

FACTORY_EVIDENCE_FIELDS = frozenset({
    "version",
    "project",
    "queue_item",
    "request",
    "test",
    "approval",
    "attempt",
    "previous",
    "sources",
    "execution",
    "trace",
    "saved",
    "observation",
    "outcome",
    "limitations",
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
FACTORY_DELIVERED_STATUSES = frozenset({"verified", "review", "unknown", "saved"})


class ReceiptDigestError(ValueError):
    """Original bytes are missing or disagree with their content address."""


class ScopeDeniedError(Exception):
    """Internal signal to abort receipt/chain traversal immediately upon scope rejection."""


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


def _strict_equal(a: Any, b: Any) -> bool:
    """Recursive type-sensitive equality so True != 1, False != 0, and 1.0 != 1."""
    if type(a) is not type(b):
        return False
    if type(a) is dict:
        return a.keys() == b.keys() and all(_strict_equal(a[k], b[k]) for k in a)
    if type(a) is list:
        return len(a) == len(b) and all(_strict_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, Receipt):
        return all(
            _strict_equal(getattr(a, f.name), getattr(b, f.name))
            for f in dataclass_fields(Receipt)
        )
    return a == b


def exograph_attempt_to_result(request: dict[str, Any], attempt: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the exact v1 result envelope emitted by examples/investigations/investigate.py."""
    counts = attempt["counts"]
    error = attempt["error"]
    limitations = ["Synthetic local note and discarded reply only."]
    if error:
        outcome = "failed"
        limitations.append(error)
    else:
        if _strict_equal(counts, [1, 2, 2]):
            seen = "duplicate_save"
        elif _strict_equal(counts, [1, 1, 1]):
            seen = "single_save"
        else:
            seen = None
        outcome = request["outcome_rules"].get(seen, "inconclusive") if seen else "inconclusive"
        if seen is None:
            limitations.append("Missing or inconsistent counts.")
    return {
        "version": 1,
        "request_id": request["id"],
        "attempt_id": attempt["id"],
        "outcome": outcome,
        "result_refs": [attempt["ref"]],
        "limitations": limitations,
    }


def factory_evidence_to_result(ev: dict[str, Any], ref: str) -> dict[str, Any]:
    req_id = ev["request"]["id"]
    return {
        "version": 1,
        "request_id": req_id,
        "attempt_id": f"{req_id}:{ev['attempt']}",
        "outcome": ev["outcome"],
        "result_refs": [ref],
        "limitations": ev["limitations"],
    }


def check_exograph_producer_invariants(ledger_req: dict[str, Any]) -> str | None:
    """Verify invariants guaranteed by examples/investigations/investigate.py."""
    if not is_sha256_hex(ledger_req["id"]):
        return "Exograph #915 request id must be a 64-character lowercase hex sha256 digest."
    if ledger_req["decision_refs"] != [EXOGRAPH_915_DECISION]:
        return f"Exograph #915 only investigates decision_refs=[{EXOGRAPH_915_DECISION!r}]."
    for key, expected in EXOGRAPH_915_PLAN.items():
        if not _strict_equal(ledger_req[key], expected):
            return f"Exograph #915 ledger request field {key!r} does not match the producer's fixed plan."
    ev_refs = ledger_req["evidence_refs"]
    if len(ev_refs) < 2:
        return "Exograph #915 requires at least two competing claim references in evidence_refs."
    if ev_refs != sorted(ev_refs):
        return "Exograph #915 always emits evidence_refs in sorted lexicographical order."
    if EXOGRAPH_915_DECISION in ev_refs:
        return f"Exograph #915 evidence_refs cannot contain the decision id {EXOGRAPH_915_DECISION!r}."
    return None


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
    return _standalone_fields(parse_json_bytes(raw), raw, expected_ref, allowed_scopes)


def _standalone_fields(
    data: Any, raw: bytes | None, expected_ref: str | None, allowed_scopes: set[str] | None,
) -> Receipt:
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


def parse_factory_evidence(
    raw: bytes,
    expected_ref: str,
    *,
    allowed_scopes: set[str] | None = None,
) -> tuple[dict[str, Any], Receipt]:
    """Validate Factory #110 evidence file structure, content digest, and approval digest.

    Checks allowed_scopes immediately after verifying the content hash and parsing JSON,
    before validating any other fields or following previous links.
    """
    expected_sha = extract_sha256_ref(expected_ref)
    if expected_sha is None:
        raise ValueError("Factory result_ref must use sha256:<64-hex>.")
    actual_sha = sha256_bytes(raw)
    if actual_sha != expected_sha:
        raise ReceiptDigestError("Factory evidence bytes do not match sha256 result_ref.")

    data = parse_json_bytes(raw)
    if type(data) is not dict:
        raise ValueError("Factory evidence must be a JSON object.")

    if allowed_scopes is not None:
        project = data.get("project")
        if type(project) is not str or project not in allowed_scopes:
            raise ScopeDeniedError()

    if set(data) != FACTORY_EVIDENCE_FIELDS:
        raise ValueError("Factory evidence object does not match the documented field set.")
    if not (type(data["version"]) is int and data["version"] == 1):
        raise ValueError("Factory evidence version must be integer 1.")
    if not is_opaque_ref(data["project"], 128) or not is_text(data["queue_item"], 256):
        raise ValueError("Factory evidence has invalid project or queue_item.")

    req = data["request"]
    if validate_request(req, max_refs=FACTORY_MAX_REFS, max_ref_len=MAX_REF_LEN):
        raise ValueError("Factory evidence embeds an invalid v1 request.")

    test = data["test"]
    if type(test) is not dict or set(test) != {"id", "subject", "timeout_seconds"}:
        raise ValueError("Factory evidence test block is malformed.")
    if not is_id(test["id"]) or not is_id(test["subject"]):
        raise ValueError("Factory evidence test id or subject is invalid.")
    if not (type(test["timeout_seconds"]) is int and 1 <= test["timeout_seconds"] <= 600):
        raise ValueError("Factory evidence timeout_seconds is out of range.")

    approval = data["approval"]
    if type(approval) is not dict or set(approval) != {"id", "digest"}:
        raise ValueError("Factory evidence approval block is malformed.")
    if not is_id(approval["id"]) or not is_sha256_hex(approval["digest"]):
        raise ValueError("Factory evidence approval id or digest is invalid.")
    approved_content = {
        "project": data["project"],
        "queue_item": data["queue_item"],
        "request": req,
        "test": test,
    }
    if approval["digest"] != sha256_canonical(approved_content):
        raise ValueError("Factory approval digest does not cover the exported content.")

    attempt_num = data["attempt"]
    if not (type(attempt_num) is int and 1 <= attempt_num <= req["max_attempts"]):
        raise ValueError("Factory evidence attempt number is out of range.")

    prev = data["previous"]
    if (prev is None) != (attempt_num == 1):
        raise ValueError("Factory evidence previous link disagrees with attempt number.")
    if prev is not None and extract_sha256_ref(prev) is None:
        raise ValueError("Factory evidence previous link must be sha256:<64-hex>.")

    sources = data["sources"]
    if (
        type(sources) is not dict
        or not sources
        or not all(is_text(k, 256) and is_sha256_hex(v) for k, v in sources.items())
    ):
        raise ValueError("Factory evidence sources must map file paths to sha256 hex digests.")

    execution = data["execution"]
    if execution not in EXECUTIONS:
        raise ValueError("Factory evidence execution status is invalid.")

    trace = data["trace"]
    saved = data["saved"]
    if trace is not None and (type(trace) is not list or not all(type(r) is dict for r in trace)):
        raise ValueError("Factory evidence trace must be null or an array of objects.")
    if saved is not None and (type(saved) is not list or not all(type(r) is dict for r in saved)):
        raise ValueError("Factory evidence saved records must be null or an array of objects.")

    obs = data["observation"]
    if obs is not None and not is_id(obs):
        raise ValueError("Factory evidence observation must be null or an identifier.")

    if raw != canonical_json(data).encode("ascii"):
        raise ValueError("Factory evidence bytes are not in canonical sealed form.")

    receipt = Receipt(
        format="factory_evidence_v1",
        receipt_ref=expected_ref,
        request_id=req["id"],
        attempt_id=f"{req['id']}:{attempt_num}",
        attempt_number=attempt_num,
        previous_ref=prev,
        test_id=test["id"],
        execution=execution,
        evidence_kind="factory_trace",
        raw_bytes=raw,
        request=req,
        source_digests=sources,
        subject=test["subject"],
        scope=data["project"],
        claimed_observation=obs,
        trace=trace,
        saved=saved,
    )
    return data, receipt


def exograph_records(ledger: Any, ledger_raw: bytes) -> list[AttemptRecord]:
    """Reconstruct all envelopes and receipts from one #915 snapshot."""
    if type(ledger) is not dict or set(ledger) != {"request", "attempts"}:
        raise ValueError("Exograph ledger must be a JSON object with 'request' and 'attempts'.")
    ledger_req = ledger["request"]
    raw_attempts = ledger["attempts"]
    if type(raw_attempts) is not list or not raw_attempts:
        raise ValueError("Exograph ledger must contain at least one recorded attempt.")

    if validate_request(ledger_req, exograph_ledger=True):
        raise ValueError("Exograph ledger embeds an invalid v1 request.")

    producer_err = check_exograph_producer_invariants(ledger_req)
    if producer_err is not None:
        raise ValueError(producer_err)

    if len(raw_attempts) > ledger_req["max_attempts"]:
        raise ValueError("Exograph ledger exceeds the attempt limit.")
    records: list[AttemptRecord] = []
    prev_ref: str | None = None
    for row in raw_attempts:
        if type(row) is not dict or set(row) != {"id", "ref", "accepted", "counts", "error"}:
            raise ValueError("Exograph ledger contains a malformed attempt row.")
        if type(row["accepted"]) is not bool:
            raise ValueError("Exograph ledger attempt 'accepted' must be a boolean.")
        if not is_exograph_ref(row["ref"]) or not is_attempt_id(row["id"]):
            raise ValueError("Exograph ledger attempt must use a 32-hex lowercase ref and valid attempt_id.")

        execution = "error" if row["error"] is not None else "completed"
        att_num = parse_attempt_number(ledger_req["id"], row["id"])
        receipt = Receipt(
            format="exograph_ledger_v1",
            receipt_ref=row["ref"],
            request_id=ledger_req["id"],
            attempt_id=row["id"],
            attempt_number=att_num,
            previous_ref=prev_ref,
            test_id=ledger_req["test_id"],
            execution=execution,
            evidence_kind="counts",
            raw_bytes=ledger_raw,
            request=ledger_req,
            scope=EXOGRAPH_915_VAULT,
            counts=row["counts"],
        )
        envelope = exograph_attempt_to_result(ledger_req, row)
        records.append(AttemptRecord(result=envelope, receipt=receipt))
        prev_ref = row["ref"]

    return records


def _decode_standalone(rcpt: Receipt, allowed_scopes: set[str] | None) -> Receipt:
    raw = rcpt.raw_bytes
    digest = extract_sha256_ref(rcpt.receipt_ref)
    if raw is not None:
        decoded = parse_standalone_receipt(raw, rcpt.receipt_ref, allowed_scopes=allowed_scopes)
        if decoded.scope_rejected:
            raise ScopeDeniedError()
        if digest is not None and sha256_bytes(raw) != digest:
            raise ReceiptDigestError("Receipt bytes do not match the sha256 reference.")
        return decoded
    if digest is not None:
        raise ReceiptDigestError("Content-addressed receipts require original bytes.")

    # Direct opaque objects have no wire representation. Apply the same field
    # checks as on the wire, including exact integer types for attempt numbers.
    fields = STANDALONE_RECEIPT_FIELDS | STANDALONE_OPTIONAL_FIELDS
    data = {name: getattr(rcpt, name) for name in fields if name != "version"}
    return _standalone_fields(dict(data, version=1), None, None, allowed_scopes)


def _verify_history(
    attempts: list[AttemptRecord],
    allowed_scopes: set[str] | None,
    findings: list[dict[str, Any]],
) -> list[AttemptRecord]:
    """Check provenance for the whole history before emitting any observations."""
    ledger_records: list[AttemptRecord] = []
    ledger_bytes = None
    approval = None
    history = []
    first_format = None
    for idx, entry in enumerate(attempts, 1):
        rcpt = entry.receipt
        if rcpt is None:
            history.append(entry)
            continue
        if rcpt.scope_rejected or (allowed_scopes is not None and (
            type(rcpt.scope) is not str or rcpt.scope not in allowed_scopes
            or (rcpt.format == "exograph_ledger_v1" and EXOGRAPH_915_VAULT not in allowed_scopes)
        )):
            raise ScopeDeniedError()
        if first_format is None:
            first_format = rcpt.format
        elif first_format != rcpt.format:
            _add(findings, "invalid_attempt_chain", "Receipt format changed across retries.", idx)
            return []

        expected_result = None
        raw = rcpt.raw_bytes
        addressed = extract_sha256_ref(rcpt.receipt_ref) is not None
        code = "receipt_digest_mismatch" if addressed else "invalid_receipt"
        try:
            if raw is not None and type(raw) is not bytes:
                raise ValueError("Expected raw bytes.")
            if rcpt.format == "exograph_ledger_v1":
                if raw is None:
                    raise ValueError("Missing ledger bytes.")
                if not ledger_records:
                    ledger_bytes = raw
                    ledger = parse_json_bytes(raw)
                    ledger_records = exograph_records(ledger, raw)
                    if len(ledger_records) != len(attempts):
                        _add(findings, "invalid_attempt_chain", "History must end at the latest ledger row.", idx)
                        return []
                    for number, row in enumerate(ledger["attempts"], 1):
                        if row["error"] not in (None, "Attempt interrupted.", "Local test failed or timed out."):
                            _add(findings, "invalid_receipt", "Unrecognized Exograph failure.", number)
                            return []
                        if number < len(attempts) and not row["accepted"]:
                            _add(findings, "invalid_attempt_chain", "A prior ledger attempt was not accepted.", number)
                            return []
                elif raw != ledger_bytes:
                    _add(findings, "invalid_attempt_chain", "Attempts must share one Exograph ledger.", idx)
                    return []
                decoded = ledger_records[idx - 1].receipt
                expected_result = ledger_records[idx - 1].result
            elif rcpt.format == "factory_evidence_v1":
                if raw is None:
                    raise ValueError("Missing Factory evidence.")
                doc, decoded = parse_factory_evidence(raw, rcpt.receipt_ref, allowed_scopes=allowed_scopes)
                # The parser recomputes the digest over project, queue item, full
                # request and test settings (including subject and timeout).
                if approval is not None and doc["approval"] != approval:
                    _add(findings, "inconsistent_retry_approval", "Factory retry changed approval or approved content.", idx)
                    return []
                approval = doc["approval"]
                expected_result = factory_evidence_to_result(doc, rcpt.receipt_ref)
            elif rcpt.format == "standalone_v1":
                if rcpt.request is None and raw is None:
                    _add(findings, "missing_request_binding", "Receipt must bind the approved request.", idx)
                    return []
                decoded = _decode_standalone(rcpt, allowed_scopes)
            else:
                raise ValueError("Unsupported receipt format.")
            if not _strict_equal(decoded, rcpt):
                _add(findings, code, "Receipt fields differ from the original bytes.", idx)
                return []
        except ReceiptDigestError:
            _add(findings, code, "Missing original bytes or incorrect receipt digest.", idx)
            return []
        except (ValueError, RecursionError):
            _add(findings, code, "Cannot decode receipt under the declared producer format.", idx)
            return []

        # Invalid result shapes get their normal schema findings below.
        if (expected_result is not None and not validate_result(entry.result)
                and not _strict_equal(entry.result, expected_result)):
            _add(findings, "result_evidence_mismatch", "Result does not match the producer envelope.", idx)
            if entry.result["outcome"] != expected_result["outcome"]:
                _add(findings, "outcome_rule_mismatch", "Outcome differs from the producer envelope.", idx)
            return []
        history.append(AttemptRecord(entry.result, decoded))
    return history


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


def _is_valid_counts_array(counts: Any) -> bool:
    return (
        type(counts) is list
        and len(counts) == 3
        and all(n is None or (type(n) is int and n >= 0) for n in counts)
    )


def _is_valid_saved_record(row: Any) -> bool:
    return type(row) is dict and is_text(row.get("attempt"), 256)


def _is_valid_factory_trace_event(row: Any) -> bool:
    """Validate an individual Factory retry_after_ack_loss trace event shape."""
    if type(row) is not dict:
        return False
    event = row.get("event")
    if event == "deliver":
        return (
            set(row) == {"event", "number", "record"}
            and type(row["number"]) is int
            and row["number"] in (1, 2)
            and _is_valid_saved_record(row["record"])
        )
    if event == "read":
        return (
            set(row) == {"event", "records"}
            and type(row["records"]) is int
            and row["records"] >= 0
        )
    if event == "saved":
        return (
            set(row) == {"event", "record"}
            and is_text(row["record"], 256)
        )
    if event == "ack":
        return (
            set(row) == {"event", "state"}
            and row["state"] in ("lost", "received")
        )
    if event == "delivered":
        return (
            set(row) == {"event", "number", "status"}
            and type(row["number"]) is int
            and row["number"] in (1, 2)
            and type(row["status"]) is str
            and row["status"] in FACTORY_DELIVERED_STATUSES
        )
    return False


def _validate_evidence_structure(receipt: Receipt) -> str | None:
    """Validate structure of all supplied evidence fields regardless of execution status."""
    if receipt.evidence_kind == "counts":
        if receipt.format == "exograph_ledger_v1":
            if receipt.conditions is not None:
                return "Exograph ledger receipts do not carry standalone conditions."
            if receipt.execution != "completed":
                if receipt.counts is not None:
                    return "Failed Exograph ledger attempt must record null counts."
            elif not _is_valid_counts_array(receipt.counts):
                return "Counts evidence must be a 3-element array of non-negative integers or null."
        else:
            # Standalone counts receipt.
            if receipt.counts is not None and not _is_valid_counts_array(receipt.counts):
                return "Counts evidence must be null or a 3-element array of non-negative integers or null."
            if receipt.conditions is not None:
                if type(receipt.conditions) is not dict:
                    return "Conditions must be an object or null."
                extra_keys = set(receipt.conditions) - COUNTS_CONDITIONS_KEYS
                if extra_keys:
                    return f"Unknown condition keys: {', '.join(sorted(extra_keys))}."
                for key, val in receipt.conditions.items():
                    if type(val) is not bool:
                        return f"Condition flag {key!r} must be a boolean."
            if receipt.execution == "completed":
                if not _is_valid_counts_array(receipt.counts):
                    return "Completed counts receipt must provide a 3-element counts array."
                if (
                    type(receipt.conditions) is not dict
                    or set(receipt.conditions) != COUNTS_CONDITIONS_KEYS
                ):
                    return (
                        "Completed standalone counts receipt must affirmatively record boolean "
                        "ack_lost, retry_performed, and same_checksum_retry."
                    )

    elif receipt.evidence_kind == "factory_trace":
        if receipt.trace is not None:
            if type(receipt.trace) is not list or not all(
                _is_valid_factory_trace_event(r) for r in receipt.trace
            ):
                return "Trace contains a malformed or invalid event object."
        if receipt.saved is not None:
            if type(receipt.saved) is not list or not all(
                _is_valid_saved_record(r) for r in receipt.saved
            ):
                return "Saved records contain a malformed or invalid decision record."
        if (
            receipt.execution in ("not_started", "interrupted")
            and (receipt.trace is not None or receipt.saved is not None)
        ):
            return "Attempt that recorded nothing must not carry trace or saved records."

    elif receipt.evidence_kind == "conditions":
        if receipt.conditions is not None:
            if type(receipt.conditions) is not dict or set(receipt.conditions) != GENERIC_CONDITIONS_KEYS:
                return (
                    "Generic conditions receipt must provide exactly preconditions_met, "
                    "evidence_complete, and observed_condition."
                )
            if (
                type(receipt.conditions["preconditions_met"]) is not bool
                or type(receipt.conditions["evidence_complete"]) is not bool
            ):
                return "preconditions_met and evidence_complete must be booleans."
            obs = receipt.conditions["observed_condition"]
            if obs is not None and not is_id(obs):
                return "observed_condition must be an identifier or null."
        elif receipt.execution == "completed":
            return "Completed conditions receipt must provide a conditions object."

    return None


def _tokenize_factory_trace(trace: list[dict[str, Any]]) -> tuple[list[str], dict[str, Any] | None]:
    """Tokenize a Factory retry_after_ack_loss trace strictly (True != 1)."""
    decision: dict[str, Any] | None = None
    for row in trace:
        if row.get("event") == "deliver" and type(row.get("number")) is int and row["number"] == 1:
            rec = row.get("record")
            if _is_valid_saved_record(rec):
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

    # Validate structure of all supplied evidence BEFORE returning early on failed execution.
    struct_err = _validate_evidence_structure(receipt)
    if struct_err is not None:
        return None, "invalid_receipt", struct_err

    if receipt.execution != "completed":
        return None, "execution_failed", f"Execution ended with status {receipt.execution!r}."

    if receipt.evidence_kind == "counts":
        counts = receipt.counts
        assert counts is not None
        conds = receipt.conditions or {}
        if conds.get("ack_lost") is False:
            return None, "wrong_condition", "Acknowledgement was not lost; fault precondition was not met."
        if conds.get("retry_performed") is False:
            return None, "wrong_condition", "Retry was not performed; test precondition was not met."
        if conds.get("same_checksum_retry") is True:
            return None, "wrong_condition", "Retry reused the original checksum instead of testing a fresh checksum."

        if test_id != "retry_after_ack_loss":
            return None, "invalid_receipt", f"No count-based observation decoder for test {test_id!r}."

        if _strict_equal(counts, [1, 2, 2]):
            return "duplicate_save", None, None
        if _strict_equal(counts, [1, 1, 1]):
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
        assert conds is not None
        if not conds["preconditions_met"]:
            return None, "wrong_condition", "Required experimental preconditions were not met."
        if not conds["evidence_complete"]:
            return None, "inconclusive_evidence", "Supporting evidence is incomplete."
        obs = conds["observed_condition"]
        if obs is None:
            return None, "inconclusive_evidence", "No decisive condition was observed."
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
        snap_errors = validate_request(snap, exograph_ledger=receipt.format == "exograph_ledger_v1")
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


def _withheld_report(
    request: Any, findings: list[dict[str, Any]], count: int, *, redacted: bool = False,
) -> dict[str, Any]:
    """Never copy observations, classifications or results from a rejected history."""
    return {
        "conformant": False,
        "request_id": request.get("id") if type(request) is dict else None,
        "test_id": request.get("test_id") if type(request) is dict else None,
        "attempt_count": count,
        "findings": findings,
        "attempts": [{
            "index": idx,
            "attempt_id": None,
            "outcome": None,
            "recomputed_observation": None,
            "evidence_class": "redacted" if redacted else "rejected",
            "is_negative_result": False,
            "receipt_present": None,
            "redacted": redacted,
        } for idx in range(1, count + 1)],
        "hypothesis_mapping": None,
    }


def redacted_scope_report(request: Any) -> dict[str, Any]:
    """Expose one placeholder regardless of how far a reader followed the chain."""
    findings = []
    _add(findings, "scope_boundary_violation", "Receipt outside the allowed access boundary.", 1)
    return _withheld_report(request, findings, 1, redacted=True)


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

    is_ledger = bool(attempts) and all(
        entry.receipt is not None and entry.receipt.format == "exograph_ledger_v1" for entry in attempts
    )
    req_errors = validate_request(request, exograph_ledger=is_ledger)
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

    try:
        history = _verify_history(attempts, allowed_scopes, findings)
    except ScopeDeniedError:
        return redacted_scope_report(request)
    if findings:
        return _withheld_report(request, findings, len(attempts))

    if len(attempts) > request["max_attempts"]:
        _add(
            findings,
            "max_attempts_exceeded",
            f"Received {len(attempts)} attempts, exceeding request max_attempts={request['max_attempts']}.",
        )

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

    for idx, entry in enumerate(history, 1):
        res = entry.result
        rcpt = entry.receipt

        res_errors = validate_result(res)
        if res_errors:
            for err in res_errors:
                _add(findings, err["code"], f"{err['field']}: {err['message']}", idx)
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

        if prev_conclusive:
            _add(
                findings,
                "retry_after_conclusive",
                "A retry attempt was recorded after an earlier attempt already reached a decisive outcome.",
                idx,
            )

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
            prev_receipt_ref = primary_ref
            if res["outcome"] in ("supported", "refuted"):
                prev_conclusive = True
            continue

        # 3. Receipt reference and chain integrity.
        if rcpt.receipt_ref != primary_ref:
            _add(
                findings,
                "receipt_ref_mismatch",
                "Supporting receipt ref does not match result.result_refs[0].",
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
        else:
            if rcpt.previous_ref != prev_receipt_ref:
                _add(
                    findings,
                    "invalid_attempt_chain",
                    "Retry receipt previous_ref does not link to the preceding attempt receipt.",
                    idx,
                )

        # 4. Request snapshot, hypothesis mapping, and test identity/continuity checks.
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

        if findings:
            # No observation may be inferred from a broken chain or a failed pin.
            prev_receipt_ref = primary_ref
            continue

        # 5. Recompute observation and verify outcome rules + missing-data distinction.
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
                    "Observed condition is invalid for this test.",
                    idx,
                )
            if rcpt.claimed_observation is not None and rcpt.claimed_observation != recomputed_obs:
                _add(
                    findings,
                    "observation_mismatch",
                    "Claimed observation disagrees with the evidence.",
                    idx,
                )
            expected_outcome = request["outcome_rules"].get(recomputed_obs, "inconclusive")
            verified_outcome = expected_outcome
            if res["outcome"] != expected_outcome:
                _add(
                    findings,
                    "outcome_rule_mismatch",
                    "Result outcome does not follow from the approved observation rules.",
                    idx,
                )
            if expected_outcome == "inconclusive" and not res["limitations"]:
                _add(
                    findings,
                    "missing_limitations",
                    "An inconclusive result must include limitations explaining why no conclusion was reached.",
                    idx,
                )

        if not findings and verified_outcome is not None:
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

    if findings:
        return _withheld_report(request, findings, len(attempts))

    return {
        "conformant": True,
        "request_id": request["id"],
        "test_id": request["test_id"],
        "attempt_count": len(attempts),
        "findings": findings,
        "attempts": attempt_summaries,
        "hypothesis_mapping": last_mapping,
    }
