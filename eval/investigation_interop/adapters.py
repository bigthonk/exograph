"""Optional read-only local adapters for real Exograph (#915) and Factory (#110) exports.

These adapters read local JSON export files and normalize them into conformance
AttemptRecords without importing or executing either repository's runner code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .conformance import (
    EXOGRAPH_915_DECISION,
    EXOGRAPH_915_PLAN,
    EXOGRAPH_915_VAULT,
    AttemptRecord,
    Receipt,
    ScopeDeniedError,
    check_exchange,
    exograph_records,
    factory_evidence_to_result,
    parse_factory_evidence,
    redacted_scope_report,
)
from .schema import (
    MAX_ATTEMPTS,
    MAX_ENVELOPE_BYTES,
    MAX_RECEIPT_BYTES,
    extract_sha256_ref,
    load_json_file,
    validate_result,
)


def _redacted_scope_report(request: Any, adapter_name: str) -> dict[str, Any]:
    """Emit a redacted scope-denial report without copying unvalidated result strings."""
    return {
        "mode": "local_export_adapter",
        "adapter": adapter_name,
        "report": redacted_scope_report(request),
        "adapter_notes": [],
    }


def adapt_exograph_export(
    request_path: Path,
    result_path: Path,
    *,
    ledger_path: Path | None = None,
    allowed_scopes: set[str] | None = None,
) -> dict[str, Any]:
    """Verify a local Exograph #915 export (request.json, result.json, optional state ledger).

    Reads local files only. Never executes examples/investigations/ or any test.
    Enforces known producer invariants for examples/investigations/investigate.py:
    - Producer vault is fixed to `team/dock` and checked against allowed_scopes BEFORE
      taking the no-ledger fallback or opening the private state ledger.
    - Request matches the producer's fixed PLAN, decision `d1`, 64-hex request ID,
      and sorted competing evidence_refs invariants.
    - Ledger refs must be 32-lowercase-hex handles matching `secrets.token_hex(16)`.
    - Submitted result must canonically match the latest ledger attempt, and every prior
      attempt in a retry history must have `accepted: true`.
    """
    request, _ = load_json_file(request_path, limit=MAX_ENVELOPE_BYTES)

    # Check the fixed producer vault against allowed_scopes BEFORE reading result/ledger
    # or taking the no-ledger fallback.
    if allowed_scopes is not None and EXOGRAPH_915_VAULT not in allowed_scopes:
        return _redacted_scope_report(request, "exograph_915")

    result, _ = load_json_file(result_path, limit=MAX_ENVELOPE_BYTES)

    notes: list[str] = []
    if ledger_path is None or validate_result(result):
        report = check_exchange(
            request,
            [AttemptRecord(result=result, receipt=None)],
            allowed_scopes=allowed_scopes,
        )
        if ledger_path is None:
            notes.append(
                "No Exograph state ledger was supplied. Opaque result_refs could not be resolved."
            )
        return {
            "mode": "local_export_adapter",
            "adapter": "exograph_915",
            "report": report,
            "adapter_notes": notes,
        }

    ledger, ledger_raw = load_json_file(ledger_path, limit=MAX_RECEIPT_BYTES)
    records = exograph_records(ledger, ledger_raw)
    records[-1] = AttemptRecord(result=result, receipt=records[-1].receipt)
    report = check_exchange(
        request,
        records,
        allowed_scopes=allowed_scopes,
    )

    notes.append(
        "The local team/dock ledger records counts and the fixed plan. Exported JSON alone "
        "cannot verify the live snapshot, binary fingerprint or dropped-reply event."
    )
    return {
        "mode": "local_export_adapter",
        "adapter": "exograph_915",
        "report": report,
        "adapter_notes": notes,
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
            ev_data, receipt = parse_factory_evidence(
                raw, wanted_ref, allowed_scopes=allowed_scopes
            )
        except ScopeDeniedError:
            return _redacted_scope_report(caller_request, "factory_110")

        if expected_attempt is not None and ev_data["attempt"] != expected_attempt:
            raise ValueError("Factory evidence attempt numbers are not contiguous.")
        chain.append((ev_data, receipt, wanted_ref))
        expected_attempt = ev_data["attempt"] - 1
        wanted_ref = ev_data["previous"]

    chain.reverse()
    if chain[0][0]["attempt"] != 1:
        raise ValueError("Factory evidence chain does not start at attempt 1.")

    records: list[AttemptRecord] = []
    for idx, (ev_data, receipt, ref) in enumerate(chain):
        envelope = latest_result if idx == len(chain) - 1 else factory_evidence_to_result(ev_data, ref)
        records.append(AttemptRecord(result=envelope, receipt=receipt))

    report = check_exchange(
        caller_request,
        records,
        expected_source_digests=expected_source_digests,
        allowed_scopes=allowed_scopes,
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
                "area": "reference_array_and_length_limits",
                "exograph_915": (
                    "Local ledger evidence_refs are nonblank opaque IDs, including escaped NUL, "
                    "without an item-count or 256-character cap. They are never opened as paths."
                ),
                "factory_110": (
                    "Caps decision_refs, evidence_refs, hypotheses, and outcome_rules at 32 entries "
                    "and individual refs at 256 characters."
                ),
                "impact": (
                    "An Exograph request with more than 32 evidence_refs or an evidence ID longer than "
                    "256 chars is valid in Exograph (within the 64 KiB envelope bound) but rejected at Factory intake."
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
