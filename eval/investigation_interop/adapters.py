"""Optional read-only local adapters for real Exograph (#915) and Factory (#110) exports.

These adapters read local JSON export files and normalize them into conformance
AttemptRecords without importing or executing either repository's runner code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .conformance import AttemptRecord, Receipt, check_exchange
from .schema import (
    FACTORY_MAX_REFS,
    MAX_ATTEMPTS,
    MAX_ENVELOPE_BYTES,
    MAX_RECEIPT_BYTES,
    canonical_json,
    extract_sha256_ref,
    is_attempt_id,
    is_exograph_ref,
    is_id,
    is_opaque_ref,
    is_sha256_hex,
    is_text,
    load_json_file,
    parse_attempt_number,
    parse_json_bytes,
    sha256_bytes,
    sha256_canonical,
    validate_request,
    validate_result,
)


def _exograph_attempt_to_result(request: dict[str, Any], attempt: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct the exact v1 result envelope emitted by examples/investigations/investigate.py."""
    counts = attempt["counts"]
    error = attempt["error"]
    limitations = ["Synthetic local note and discarded reply only."]
    if error:
        outcome = "failed"
        limitations.append(error)
    else:
        if counts == [1, 2, 2]:
            seen = "duplicate_save"
        elif counts == [1, 1, 1]:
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


def _fail_report(
    report: dict[str, Any],
    code: str,
    message: str,
    attempt_index: int | None = None,
    *,
    invalidate_following: bool = False,
) -> None:
    entry: dict[str, Any] = {"code": code, "message": message}
    if attempt_index is not None:
        entry["attempt_index"] = attempt_index
    report["findings"].append(entry)
    report["conformant"] = False
    report["hypothesis_mapping"] = None
    if attempt_index is not None and 1 <= attempt_index <= len(report["attempts"]):
        end = len(report["attempts"]) if invalidate_following else attempt_index
        for idx in range(attempt_index, end + 1):
            att = report["attempts"][idx - 1]
            if not att.get("redacted"):
                att["evidence_class"] = "rejected"
                att["is_negative_result"] = False


def _redacted_scope_report(
    request: Any,
    adapter_name: str,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    return {
        "mode": "local_export_adapter",
        "adapter": adapter_name,
        "report": {
            "conformant": False,
            "request_id": request.get("id") if type(request) is dict else None,
            "test_id": request.get("test_id") if type(request) is dict else None,
            "attempt_count": 1,
            "findings": [
                {
                    "code": "scope_boundary_violation",
                    "message": "Export scope is missing or outside the allowed access boundary; evidence redacted.",
                    "attempt_index": 1,
                }
            ],
            "attempts": [
                {
                    "index": 1,
                    "attempt_id": attempt_id,
                    "outcome": None,
                    "recomputed_observation": None,
                    "evidence_class": "redacted",
                    "is_negative_result": False,
                    "receipt_present": True,
                    "redacted": True,
                }
            ],
            "hypothesis_mapping": None,
        },
        "adapter_notes": [],
    }


def adapt_exograph_export(
    request_path: Path,
    result_path: Path,
    *,
    ledger_path: Path | None = None,
    allowed_scopes: set[str] | None = None,
    scope_label: str | None = None,
) -> dict[str, Any]:
    """Verify a local Exograph #915 export (request.json, result.json, optional state ledger).

    Reads local files only. Never executes examples/investigations/ or any test.
    Matches Exograph's own acceptance semantics:
    - Enforces allowed_scopes before opening the private state ledger.
    - Requires 32-lowercase-hex ledger refs matching secrets.token_hex(16).
    - The submitted result must canonically match the latest attempt in the ledger.
    - Every preceding attempt in a retry history must have `accepted: true`.
    """
    request, _ = load_json_file(request_path, limit=MAX_ENVELOPE_BYTES)
    result, _ = load_json_file(result_path, limit=MAX_ENVELOPE_BYTES)

    notes: list[str] = []
    if ledger_path is None:
        report = check_exchange(
            request,
            [AttemptRecord(result=result, receipt=None)],
            allowed_scopes=allowed_scopes,
        )
        notes.append(
            "No Exograph state ledger was supplied; opaque result_refs could not be resolved."
        )
        return {
            "mode": "local_export_adapter",
            "adapter": "exograph_915",
            "report": report,
            "adapter_notes": notes,
        }

    # Check scope authorization before opening or parsing the private state ledger.
    if allowed_scopes is not None and (scope_label is None or scope_label not in allowed_scopes):
        att_id = result.get("attempt_id") if type(result) is dict and type(result.get("attempt_id")) is str else None
        return _redacted_scope_report(request, "exograph_915", attempt_id=att_id)

    ledger, ledger_raw = load_json_file(ledger_path, limit=MAX_RECEIPT_BYTES)
    if type(ledger) is not dict or set(ledger) != {"request", "attempts"}:
        raise ValueError("Exograph ledger must be a JSON object with 'request' and 'attempts'.")
    ledger_req = ledger["request"]
    raw_attempts = ledger["attempts"]
    if type(raw_attempts) is not list or not raw_attempts:
        raise ValueError("Exograph ledger must contain at least one recorded attempt.")

    if validate_request(ledger_req):
        raise ValueError("Exograph ledger embeds an invalid v1 request.")

    if validate_result(result):
        report = check_exchange(
            request,
            [AttemptRecord(result=result, receipt=None)],
            allowed_scopes=allowed_scopes,
        )
        return {
            "mode": "local_export_adapter",
            "adapter": "exograph_915",
            "report": report,
            "adapter_notes": notes,
        }

    for row in raw_attempts:
        if type(row) is not dict or set(row) != {"id", "ref", "accepted", "counts", "error"}:
            raise ValueError("Exograph ledger contains a malformed attempt row.")
        if type(row["accepted"]) is not bool:
            raise ValueError("Exograph ledger attempt 'accepted' must be a boolean.")
        if not is_exograph_ref(row["ref"]) or not is_attempt_id(row["id"]):
            raise ValueError("Exograph ledger attempt must use a 32-hex lowercase ref and valid attempt_id.")
        if row["error"] is not None and not is_text(row["error"]):
            raise ValueError("Exograph ledger attempt error must be null or a non-empty string.")

    latest_idx = len(raw_attempts)
    records: list[AttemptRecord] = []
    prev_ref: str | None = None
    unaccepted_prior_indices: list[int] = []

    for idx, row in enumerate(raw_attempts, 1):
        if idx < latest_idx and not row["accepted"]:
            unaccepted_prior_indices.append(idx)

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
            scope=scope_label,
            counts=row["counts"],
        )
        envelope = result if idx == latest_idx else _exograph_attempt_to_result(ledger_req, row)
        records.append(AttemptRecord(result=envelope, receipt=receipt))
        prev_ref = row["ref"]

    report = check_exchange(
        request,
        records,
        allowed_scopes=allowed_scopes,
    )

    for prior_idx in unaccepted_prior_indices:
        # Invalidate both the unaccepted prior attempt and all dependent retries that follow it.
        _fail_report(
            report,
            "invalid_attempt_chain",
            "Exograph cannot authorize a retry before every preceding attempt is accepted.",
            prior_idx,
            invalidate_following=True,
        )

    expected_latest = _exograph_attempt_to_result(ledger_req, raw_attempts[-1])
    if canonical_json(result) != canonical_json(expected_latest):
        _fail_report(
            report,
            "result_evidence_mismatch",
            "Submitted result does not canonically match the latest Exograph ledger attempt.",
            latest_idx,
        )

    notes.append(
        "Exograph ledger proves 3-count consistency ([first, after_retry, rebuilt]) and request binding; "
        "unlike Factory exports, it does not embed an inspectable event trace of the dropped reply."
    )
    return {
        "mode": "local_export_adapter",
        "adapter": "exograph_915",
        "report": report,
        "adapter_notes": notes,
    }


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


class _ScopeDeniedError(Exception):
    """Internal signal to abort Factory chain traversal immediately upon scope rejection."""


def _parse_factory_evidence(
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
        raise ValueError("Factory evidence bytes do not match sha256 result_ref.")

    data = parse_json_bytes(raw)
    if type(data) is not dict:
        raise ValueError("Factory evidence must be a JSON object.")

    if allowed_scopes is not None:
        project = data.get("project")
        if type(project) is not str or project not in allowed_scopes:
            raise _ScopeDeniedError()

    if set(data) != FACTORY_EVIDENCE_FIELDS:
        raise ValueError("Factory evidence object does not match the documented field set.")
    if not (type(data["version"]) is int and data["version"] == 1):
        raise ValueError("Factory evidence version must be integer 1.")
    if not is_opaque_ref(data["project"], 128) or not is_text(data["queue_item"], 256):
        raise ValueError("Factory evidence has invalid project or queue_item.")

    req = data["request"]
    if validate_request(req, max_refs=FACTORY_MAX_REFS):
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
    if execution not in ("completed", "not_started", "timeout", "error", "interrupted"):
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

    # Verify canonical byte seal matches raw bytes (guards against non-canonical rewrites).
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


def _factory_evidence_to_result(ev: dict[str, Any], ref: str) -> dict[str, Any]:
    req_id = ev["request"]["id"]
    return {
        "version": 1,
        "request_id": req_id,
        "attempt_id": f"{req_id}:{ev['attempt']}",
        "outcome": ev["outcome"],
        "result_refs": [ref],
        "limitations": ev["limitations"],
    }


def _approved_identity(ev: dict[str, Any]) -> dict[str, Any]:
    return {
        "project": ev["project"],
        "queue_item": ev["queue_item"],
        "request": ev["request"],
        "test": ev["test"],
        "approval_digest": ev["approval"]["digest"],
    }


def adapt_factory_export(
    export_dir: Path,
    *,
    request_path: Path,
    expected_source_digests: dict[str, str] | None = None,
    allowed_scopes: set[str] | None = None,
) -> dict[str, Any]:
    """Verify a local Factory #110 export directory against the caller's original request.json.

    Reads local files only inside export_dir and request_path. Never executes tests.
    Requires request_path so an export cannot certify itself without the caller's request.
    Checks scope before following `previous` links to earlier evidence files.
    """
    if request_path is None:
        raise ValueError(
            "Factory adapter requires request_path (an export cannot certify itself without the original request)."
        )
    caller_request, _ = load_json_file(request_path, limit=MAX_ENVELOPE_BYTES)

    export_dir = Path(export_dir)
    latest_result, _ = load_json_file(export_dir / "result.json", limit=MAX_ENVELOPE_BYTES, base_dir=export_dir)
    if validate_result(latest_result):
        report = check_exchange(
            caller_request,
            [AttemptRecord(result=latest_result, receipt=None)],
            expected_source_digests=expected_source_digests,
            allowed_scopes=allowed_scopes,
        )
        return {
            "mode": "local_export_adapter",
            "adapter": "factory_110",
            "report": report,
            "adapter_notes": [],
        }

    evidence_dir = export_dir / "evidence"

    # Walk content-addressed evidence chain from latest attempt back to attempt 1.
    # Scope is verified on each file BEFORE traversing `previous`.
    chain: list[tuple[dict[str, Any], Receipt, str]] = []
    seen_refs: set[str] = set()
    wanted_ref: str | None = latest_result["result_refs"][0]
    expected_attempt: int | None = None

    while wanted_ref is not None:
        if len(chain) >= MAX_ATTEMPTS:
            raise ValueError("Factory evidence chain exceeds maximum allowed attempts.")
        if wanted_ref in seen_refs:
            raise ValueError("Cycle detected in Factory evidence previous links.")
        seen_refs.add(wanted_ref)

        digest_hex = extract_sha256_ref(wanted_ref)
        if digest_hex is None:
            raise ValueError("Factory result_ref must use sha256:<64-hex>.")
        ev_path = evidence_dir / f"{digest_hex}.json"
        _, raw = load_json_file(ev_path, limit=MAX_RECEIPT_BYTES, base_dir=export_dir)
        try:
            ev_data, receipt = _parse_factory_evidence(
                raw, wanted_ref, allowed_scopes=allowed_scopes
            )
        except _ScopeDeniedError:
            return _redacted_scope_report(
                caller_request,
                "factory_110",
                attempt_id=latest_result["attempt_id"],
            )

        if expected_attempt is not None and ev_data["attempt"] != expected_attempt:
            raise ValueError("Factory evidence attempt numbers are not contiguous.")
        chain.append((ev_data, receipt, wanted_ref))
        expected_attempt = ev_data["attempt"] - 1
        wanted_ref = ev_data["previous"]

    chain.reverse()
    if chain[0][0]["attempt"] != 1:
        raise ValueError("Factory evidence chain does not start at attempt 1.")

    latest_ev, _, latest_ref = chain[-1]
    expected_latest = _factory_evidence_to_result(latest_ev, latest_ref)
    envelope_diverged = canonical_json(latest_result) != canonical_json(expected_latest)

    # Check continuity of approved experiment identity across retries (project, queue_item,
    # test settings including timeout_seconds, approval digest, and request).
    first_identity = _approved_identity(chain[0][0])
    inconsistent_indices: list[int] = []
    for idx, (ev_data, _, _) in enumerate(chain[1:], 2):
        if _approved_identity(ev_data) != first_identity:
            inconsistent_indices.append(idx)

    records: list[AttemptRecord] = []
    for idx, (ev_data, receipt, ref) in enumerate(chain):
        envelope = latest_result if idx == len(chain) - 1 else _factory_evidence_to_result(ev_data, ref)
        records.append(AttemptRecord(result=envelope, receipt=receipt))

    report = check_exchange(
        caller_request,
        records,
        expected_source_digests=expected_source_digests,
        allowed_scopes=allowed_scopes,
    )
    for bad_idx in inconsistent_indices:
        _fail_report(
            report,
            "inconsistent_retry_approval",
            "Retry attempt changed project, queue_item, test settings, or approval digest.",
            bad_idx,
            invalidate_following=True,
        )
    if envelope_diverged:
        _fail_report(
            report,
            "result_evidence_mismatch",
            "Exported result.json does not match the sealed evidence file.",
            len(records),
        )
    return {
        "mode": "local_export_adapter",
        "adapter": "factory_110",
        "report": report,
        "adapter_notes": [],
    }


def build_compatibility_report() -> dict[str, Any]:
    """Summarize v1 exchange compatibility and known divergences between #915 and factory#110."""
    return {
        "exchange_version": 1,
        "references": {
            "exograph": "bigthonk/exograph#915 (examples/investigations/)",
            "factory": "bigthonk/factory#110 (integrations/exograph/investigations/)",
        },
        "shared_envelope_alignment": {
            "request_fields": [
                "version",
                "id",
                "question",
                "decision_refs",
                "evidence_refs",
                "hypotheses",
                "test_id",
                "outcome_rules",
                "max_attempts",
            ],
            "result_fields": [
                "version",
                "request_id",
                "attempt_id",
                "outcome",
                "result_refs",
                "limitations",
            ],
            "attempt_id_convention": "<request_id>:<1-indexed-attempt-number>",
            "shared_test_id": "retry_after_ack_loss",
            "shared_outcome_rules": {
                "duplicate_save": "supported",
                "single_save": "refuted",
            },
            "hypothesis_target_convention": "Primary hypothesis is hypotheses[0] by convention.",
        },
        "divergences_requiring_adapter": [
            {
                "area": "result_refs_resolution",
                "exograph_915": "Opaque 32-hex handle resolved only inside the private local state ledger.",
                "factory_110": "Content-addressed sha256:<64-hex> handle pointing to export/evidence/<hex>.json.",
                "impact": (
                    "Exograph's accept command rejects Factory results directly because it compares "
                    "canonical result bytes against its own random local attempt ref."
                ),
            },
            {
                "area": "supporting_evidence_schema",
                "exograph_915": "Ledger records 3 counts [first, after_retry, rebuilt] and an optional error string.",
                "factory_110": (
                    "Sealed evidence records event trace (including ack:lost), saved rows, approval digest, "
                    "previous attempt hash, and source file digests."
                ),
                "impact": (
                    "Only Factory exports allow independent verification of the dropped-reply trace from "
                    "exported bytes alone; Exograph's ledger relies on the trusted local executor."
                ),
            },
            {
                "area": "limitations_format",
                "exograph_915": "Plain prose sentences.",
                "factory_110": "Fixed 'code: sentence' prefixes (including 'no_observation:').",
                "impact": "Exact string equality on limitations fails across implementations.",
            },
            {
                "area": "variant_and_subject_selection",
                "exograph_915": "Always exercises blind retry on a fresh checksum against the supplied binary.",
                "factory_110": (
                    "Operator policy selects a registered subject variant (reconcile, append_again, "
                    "ack_kept, stalled) and records it in evidence and limitations."
                ),
                "impact": (
                    "Both implementations can return opposite outcomes ('supported' vs 'refuted') for the "
                    "same v1 request because the request does not specify which writer variant is under test."
                ),
            },
            {
                "area": "implicit_hypothesis_binding",
                "exograph_915": "Treats hypotheses[0] as the target of supported/refuted.",
                "factory_110": "Applies outcome_rules mechanically; README notes hypotheses[0] by convention.",
                "impact": (
                    "Reordering hypotheses in a copy of the request flips the meaning of 'supported' "
                    "without changing field names; receipts must bind the exact ordered request."
                ),
            },
            {
                "area": "reference_array_limits",
                "exograph_915": "No 32-item limit on evidence_refs collected from a scoped snapshot.",
                "factory_110": "Caps decision_refs, evidence_refs, hypotheses, and outcome_rules at 32 entries.",
                "impact": (
                    "An Exograph request with more than 32 evidence_refs is valid in Exograph but "
                    "rejected at Factory intake."
                ),
            },
        ],
        "missing_data_vs_negative_result": {
            "negative_result": "outcome == 'refuted' backed by a verified observation mapped to 'refuted'.",
            "missing_data": (
                "outcome in ('inconclusive', 'failed') with non-empty limitations; "
                "never interpreted as 'refuted' or 'no duplicate found'."
            ),
        },
    }
