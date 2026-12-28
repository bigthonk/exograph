#!/usr/bin/env python3
"""Measure and verify request-local shared-evidence batching on portable MCP sessions.

    python3 eval/shared_evidence_cost/run.py [--binary PATH] [--sizes 1 10 100]
        [--out report.json] [--revision COMMIT]

Runs real portable `exograph serve` MCP stdio sessions on isolated synthetic
roots with no model, no network, and no private data. Verifies:
  1. Fan-in workload at 1, 10, and 100 decisions sharing common evidence
     (separate reads vs request-local batch reads in snapshot & status modes).
  2. Mid-batch correction via an independent `note_append` writer session.
  3. Two distinct readers (`person:alice` in `team/alpha`, `person:bob` in
     `team/beta`) preserving access boundaries and distinguishing `missing_data`
     from `negative` outcomes.
  4. Live invalidation on identity, scope, effective_date, and revision changes,
     plus absence of any global cache.

Exits 1 and writes no report if any check fails. Python standard library only.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.shared_evidence_cost.batch_reader import (  # noqa: E402
    DecisionOutcome,
    DirectEvidenceReader,
    EvidenceRef,
    InstrumentedMcpSession,
    RequestBatchReader,
    ScopeSpec,
    compare_outcomes,
    evaluate_batch,
    evaluate_decision,
    evaluate_separate,
)
from eval.shared_evidence_cost.fixture import (  # noqa: E402
    ALPHA_GATE_NOTE,
    BuiltFixture,
    DEFAULT_EFFECTIVE_DATE,
    EXOGRAPH_TOML_ALICE_REVOKED,
    EXPIRED_EFFECTIVE_DATE,
    PRE_CORRECTION_EFFECTIVE_DATE,
    READER_ALPHA,
    READER_BETA,
    SHARED_POOL_NOTE,
    WRITER_ALPHA,
    build_fixture,
    expected_fixture_outcomes,
    file_checksum,
    pool_correction_observation,
)


class CheckFailed(Exception):
    pass


def default_binary() -> Path:
    env = os.environ.get("EXOGRAPH_BINARY")
    if env:
        return Path(env)
    for rel in (
        "rattle/rust/target/release/exograph",
        "rattle/rust/target/debug/exograph",
    ):
        candidate = REPO_ROOT / rel
        if candidate.is_file():
            return candidate
    return REPO_ROOT / "rattle/rust/target/release/exograph"


def binary_info(binary: Path) -> Dict[str, str]:
    done = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if done.returncode != 0:
        raise CheckFailed(f"{binary} --version failed: {done.stderr}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    return {
        "version": done.stdout.strip(),
        "sha256": digest,
    }


def _summarize_outcomes(outcomes: Sequence[DecisionOutcome]) -> Dict[str, Dict[str, int]]:
    return {
        "outcome": dict(sorted(Counter(o.outcome for o in outcomes).items())),
        "confidence": dict(sorted(Counter(o.confidence for o in outcomes).items())),
    }


def _reduction_pct(separate_val: int, batch_val: int) -> float:
    if separate_val <= 0:
        return 0.0
    return round((separate_val - batch_val) * 100.0 / separate_val, 2)


def _assert_zero_defects(session: InstrumentedMcpSession) -> None:
    ok, status_body, _ = session.call("status", {"verbosity": "detailed"})
    if not ok:
        raise CheckFailed(f"status failed: {status_body}")
    defects = status_body["vault"]["defects"]
    if defects != 0:
        raise CheckFailed(f"fixture has {defects} vault defects")


def _assert_matches_oracle(
    fx: BuiltFixture,
    outcomes: Sequence[DecisionOutcome],
    *,
    can_read_alpha: bool,
    label: str,
) -> None:
    """Verify every decision against the independent fixture oracle (not the evaluator)."""
    oracle = expected_fixture_outcomes(fx, can_read_alpha=can_read_alpha)
    expected_ids = [spec.decision_id for spec in fx.specs]
    got_ids = [out.decision_id for out in outcomes]
    if got_ids != expected_ids:
        raise CheckFailed(
            f"{label}: decision ID sequence mismatch: got={got_ids[:10]} expected={expected_ids[:10]}"
        )
    for out in outcomes:
        want = oracle[out.decision_id]
        got_cites = sorted(
            [(c["vault"], c["note"], c.get("line_id"), c["checksum"]) for c in out.citations],
            key=lambda t: (t[0], t[1], t[2] or "", t[3]),
        )
        got_sup = sorted(
            [(c["vault"], c["note"], c.get("line_id"), c["checksum"]) for c in out.superseded_by],
            key=lambda t: (t[0], t[1], t[2] or "", t[3]),
        )
        got_missing = list(out.missing_refs)
        if (
            out.outcome != want["outcome"]
            or out.confidence != want["confidence"]
            or out.reasons != want["reasons"]
            or got_cites != want["citation_keys"]
            or got_sup != want["superseded_keys"]
            or got_missing != want["missing_refs"]
        ):
            raise CheckFailed(
                f"{label} {out.decision_id} diverged from independent oracle: "
                f"got={(out.outcome, out.confidence, out.reasons, got_cites, got_sup, got_missing)} "
                f"want={want}"
            )


def _expected_visible_read_budget(size: int, *, can_read_alpha: bool = True) -> Tuple[int, int, int]:
    """Return exact (expected_visible_misses, expected_uncached_misses, expected_hits)."""
    total_requests = size * 5
    if size < 10:
        # 1..9 decisions with include_mixed_cases: all cite the same 4 visible org refs.
        unique_visible = size + 4
        uncached = 0
    else:
        missing_slots = sum(1 for i in range(1, size + 1) if i % 10 == 8)
        alpha_slots = sum(1 for i in range(1, size + 1) if i % 10 == 9)
        if can_read_alpha:
            unique_visible = size + 5  # N unique decisions + 4 org + 1 team/alpha
            uncached = missing_slots
        else:
            unique_visible = size + 4  # N unique decisions + 4 org
            uncached = missing_slots + alpha_slots
    expected_misses = unique_visible + uncached
    expected_hits = total_requests - expected_misses
    return unique_visible, uncached, expected_hits


def run_fan_in_scale(
    binary: Path,
    size: int,
) -> Dict[str, Any]:
    """Run separate vs request-local batch reads for `size` decisions sharing evidence."""
    with tempfile.TemporaryDirectory(prefix=f"exo-shared-n{size}-") as tmp:
        root = Path(tmp) / "root"
        fx = build_fixture(
            root,
            decision_count=size,
            effective_date=DEFAULT_EFFECTIVE_DATE,
            include_mixed_cases=True,
            binary=binary,
        )

        # Sanity-check fixture defects once in a throwaway session.
        with InstrumentedMcpSession(binary, root, READER_ALPHA, verify_tools=True) as probe:
            _assert_zero_defects(probe)
            tools_list_bytes = probe.tools_list_bytes

        # 1. Separate reads baseline.
        with InstrumentedMcpSession(binary, root, READER_ALPHA) as sep_session:
            sep_outcomes = evaluate_separate(
                sep_session,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
            sep_metrics = sep_session.metrics()

        # 2. Request-local batch reader (snapshot mode).
        with InstrumentedMcpSession(binary, root, READER_ALPHA) as snap_session:
            snap_outcomes, snap_stats = evaluate_batch(
                snap_session,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                verify_revision="snapshot",
                expected_chain=["person:alice"],
            )
            snap_metrics = snap_session.metrics()

        # 3. Request-local batch reader (status-verified mode).
        with InstrumentedMcpSession(binary, root, READER_ALPHA) as status_session:
            status_outcomes, status_stats = evaluate_batch(
                status_session,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                verify_revision="status",
                expected_chain=["person:alice"],
            )
            status_metrics = status_session.metrics()

        snap_diff = compare_outcomes(sep_outcomes, snap_outcomes)
        status_diff = compare_outcomes(sep_outcomes, status_outcomes)
        if snap_diff:
            raise CheckFailed(f"N={size} snapshot semantic mismatch: {snap_diff[:3]}")
        if status_diff:
            raise CheckFailed(f"N={size} status-verified semantic mismatch: {status_diff[:3]}")

        # Verify against independent fixture oracle (catches shared evaluator bugs).
        _assert_matches_oracle(fx, sep_outcomes, can_read_alpha=True, label=f"N={size} separate")
        _assert_matches_oracle(fx, snap_outcomes, can_read_alpha=True, label=f"N={size} snapshot")
        _assert_matches_oracle(fx, status_outcomes, can_read_alpha=True, label=f"N={size} status")

        # Assert exact O(U) visible-read bound on BOTH telemetry AND independent
        # instrumented MCP `read` call counts in BOTH modes.
        exp_visible, exp_uncached, exp_hits = _expected_visible_read_budget(size, can_read_alpha=True)
        expected_reads = exp_visible + exp_uncached
        if sep_metrics.calls_by_tool.get("read", 0) != size * 5:
            raise CheckFailed(
                f"N={size} separate read count mismatch: "
                f"got {sep_metrics.calls_by_tool.get('read', 0)}, expected {size * 5}"
            )
        for mode_name, metrics, stats in (
            ("snapshot", snap_metrics, snap_stats),
            ("status_verified", status_metrics, status_stats),
        ):
            actual_reads = metrics.calls_by_tool.get("read", 0)
            if (
                actual_reads != expected_reads
                or stats.cache_misses != expected_reads
                or stats.uncacheable_reads != exp_uncached
                or stats.cache_hits != exp_hits
            ):
                raise CheckFailed(
                    f"N={size} {mode_name} missed exact shared-read bound: "
                    f"actual_reads={actual_reads} misses={stats.cache_misses} "
                    f"uncacheable={stats.uncacheable_reads} hits={stats.cache_hits}, "
                    f"expected reads={expected_reads} uncacheable={exp_uncached} hits={exp_hits}"
                )

        if size >= 10:
            if not (snap_metrics.calls_total < sep_metrics.calls_total):
                raise CheckFailed(
                    f"N={size} snapshot calls did not decrease: "
                    f"batch={snap_metrics.calls_total} separate={sep_metrics.calls_total}"
                )
            if not (snap_metrics.total_payload_bytes < sep_metrics.total_payload_bytes):
                raise CheckFailed(
                    f"N={size} snapshot bytes did not decrease: "
                    f"batch={snap_metrics.total_payload_bytes} separate={sep_metrics.total_payload_bytes}"
                )
            if not (status_metrics.calls_total < sep_metrics.calls_total):
                raise CheckFailed(
                    f"N={size} status-verified calls did not decrease: "
                    f"batch={status_metrics.calls_total} separate={sep_metrics.calls_total}"
                )
            if not (status_metrics.total_payload_bytes < sep_metrics.total_payload_bytes):
                raise CheckFailed(
                    f"N={size} status-verified bytes did not decrease: "
                    f"batch={status_metrics.total_payload_bytes} separate={sep_metrics.total_payload_bytes}"
                )

        sep_reads = sep_metrics.calls_by_tool.get("read", 0)
        snap_reads = snap_metrics.calls_by_tool.get("read", 0)
        status_reads = status_metrics.calls_by_tool.get("read", 0)

        return {
            "decisions": size,
            "tools_list_bytes": tools_list_bytes,
            "semantic_equivalence": True,
            "outcomes": _summarize_outcomes(sep_outcomes),
            "separate": sep_metrics.to_dict(),
            "batch_snapshot": {
                **snap_metrics.to_dict(),
                "stats": snap_stats.to_dict(),
                "call_reduction_pct": _reduction_pct(
                    sep_metrics.calls_total, snap_metrics.calls_total
                ),
                "read_call_reduction_pct": _reduction_pct(sep_reads, snap_reads),
                "payload_byte_reduction_pct": _reduction_pct(
                    sep_metrics.total_payload_bytes, snap_metrics.total_payload_bytes
                ),
            },
            "batch_status_verified": {
                **status_metrics.to_dict(),
                "stats": status_stats.to_dict(),
                "call_reduction_pct": _reduction_pct(
                    sep_metrics.calls_total, status_metrics.calls_total
                ),
                "read_call_reduction_pct": _reduction_pct(sep_reads, status_reads),
                "payload_byte_reduction_pct": _reduction_pct(
                    sep_metrics.total_payload_bytes, status_metrics.total_payload_bytes
                ),
            },
        }


def run_mid_batch_correction(binary: Path, *, decision_count: int = 20) -> Dict[str, Any]:
    """Run 20 decisions with a live `note_append` `[supersedes]` correction after decision 10."""
    if decision_count < 4 or decision_count % 2 != 0:
        raise ValueError("decision_count must be an even integer >= 4")
    midpoint = decision_count // 2

    with tempfile.TemporaryDirectory(prefix="exo-shared-correction-") as tmp:
        root = Path(tmp) / "root"
        fx = build_fixture(
            root,
            decision_count=decision_count,
            effective_date=DEFAULT_EFFECTIVE_DATE,
            include_mixed_cases=False,
            binary=binary,
        )

        before_pool_cs = file_checksum(root, "org", SHARED_POOL_NOTE)

        # Interleave separate and batch sessions on the exact same root around
        # one live `note_append` correction so checksums and line_ids match exactly.
        with (
            InstrumentedMcpSession(binary, root, READER_ALPHA) as sep_session,
            InstrumentedMcpSession(binary, root, READER_ALPHA) as batch_session,
        ):
            direct = DirectEvidenceReader(
                sep_session,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
            with RequestBatchReader(
                batch_session,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                verify_revision="status",
                expected_chain=["person:alice"],
            ) as batch:
                sep_outcomes: List[DecisionOutcome] = []
                batch_outcomes: List[DecisionOutcome] = []

                for spec in fx.specs[:midpoint]:
                    sep_outcomes.append(evaluate_decision(direct, spec))
                    batch_outcomes.append(evaluate_decision(batch, spec))

                # Independent writer session appends a superseding correction mid-batch.
                with InstrumentedMcpSession(
                    binary, root, WRITER_ALPHA, check_shapes=False
                ) as writer:
                    ok_r, pool_body, _ = writer.call(
                        "read", {"vault": "org", "note": SHARED_POOL_NOTE}
                    )
                    if not ok_r:
                        raise CheckFailed(f"writer read failed: {pool_body}")
                    ok_w, write_body, _ = writer.call(
                        "note_append",
                        {
                            "vault": "org",
                            "note": SHARED_POOL_NOTE,
                            "expected_checksum": pool_body["loc"]["checksum"],
                            "observations": [
                                pool_correction_observation(fx.pool_stated_id)
                            ],
                        },
                    )
                    if not ok_w:
                        raise CheckFailed(f"writer note_append failed: {write_body}")
                    correction_line_id = write_body["written"][0]["line_id"]
                after_pool_cs = file_checksum(root, "org", SHARED_POOL_NOTE)

                for spec in fx.specs[midpoint:]:
                    sep_outcomes.append(evaluate_decision(direct, spec))
                    batch_outcomes.append(evaluate_decision(batch, spec))

                batch_stats = batch.stats.to_dict()

            sep_metrics = sep_session.metrics()
            batch_metrics = batch_session.metrics()

        diff = compare_outcomes(sep_outcomes, batch_outcomes)
        if diff:
            raise CheckFailed(f"mid-batch correction semantic mismatch: {diff[:3]}")
        if before_pool_cs == after_pool_cs:
            raise CheckFailed("expected pool note checksum to change after correction")

        before = batch_outcomes[:midpoint]
        after = batch_outcomes[midpoint:]
        if not all(
            o.outcome == "supported"
            and o.confidence == "high"
            and o.reasons == ()
            and any(
                c.get("note") == SHARED_POOL_NOTE
                and c.get("line_id") == fx.pool_stated_id
                and c.get("checksum") == before_pool_cs
                for c in o.citations
            )
            for o in before
        ):
            raise CheckFailed(
                "expected all pre-correction decisions to be supported/high with pre-correction checksum"
            )
        if not all(
            o.outcome == "negative"
            and o.confidence == "high"
            and o.reasons == ("evidence_superseded",)
            and any(
                c.get("note") == SHARED_POOL_NOTE
                and c.get("line_id") == fx.pool_stated_id
                and c.get("checksum") == after_pool_cs
                for c in o.citations
            )
            and any(
                s.get("vault") == "org"
                and s.get("note") == SHARED_POOL_NOTE
                and s.get("line_id") == correction_line_id
                and s.get("checksum") == after_pool_cs
                for s in o.superseded_by
            )
            for o in after
        ):
            raise CheckFailed(
                "expected all post-correction decisions to flip to negative/high with post-correction checksum and superseding citation"
            )
        if batch_stats["invalidations_by_reason"]["revision"] != 1:
            raise CheckFailed(
                f"expected exactly 1 revision invalidation, got {batch_stats['invalidations_by_reason']}"
            )
        if not (batch_metrics.calls_total < sep_metrics.calls_total):
            raise CheckFailed(
                f"mid-batch calls did not decrease: batch={batch_metrics.calls_total} "
                f"separate={sep_metrics.calls_total}"
            )
        if not (batch_metrics.total_payload_bytes < sep_metrics.total_payload_bytes):
            raise CheckFailed(
                f"mid-batch payload bytes did not decrease: "
                f"batch={batch_metrics.total_payload_bytes} "
                f"separate={sep_metrics.total_payload_bytes}"
            )

        # Verify temporal consistency on the post-correction root: checking at
        # PRE_CORRECTION_EFFECTIVE_DATE (2026-02-15, before 2026-03-10) must
        # still report the original baseline as `supported`!
        pre_spec = fx.specs[0]
        pre_date_spec = type(pre_spec)(
            decision_id=pre_spec.decision_id,
            decision_ref=pre_spec.decision_ref,
            evidence_refs=pre_spec.evidence_refs,
            effective_date=PRE_CORRECTION_EFFECTIVE_DATE,
        )
        with InstrumentedMcpSession(binary, root, READER_ALPHA) as temporal_session:
            t_sep = evaluate_separate(
                temporal_session,
                [pre_date_spec, fx.specs[0]],
                effective_date=PRE_CORRECTION_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
            t_bat, t_stats = evaluate_batch(
                temporal_session,
                [pre_date_spec, fx.specs[0]],
                effective_date=PRE_CORRECTION_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
        if compare_outcomes(t_sep, t_bat):
            raise CheckFailed("effective_date transition mismatch around correction")
        if t_bat[0].outcome != "supported" or t_bat[1].outcome != "negative":
            raise CheckFailed(
                f"expected supported before correction effective date and negative after, "
                f"got {(t_bat[0].outcome, t_bat[1].outcome)}"
            )
        if t_stats.invalidations_by_reason["effective_date"] != 1:
            raise CheckFailed(
                f"expected 1 effective_date invalidation, got {t_stats.invalidations_by_reason}"
            )

        return {
            "decisions": decision_count,
            "correction_after": midpoint,
            "correction_line_id": correction_line_id,
            "semantic_equivalence": True,
            "before_outcomes": _summarize_outcomes(before),
            "after_outcomes": _summarize_outcomes(after),
            "separate": sep_metrics.to_dict(),
            "batch_status_verified": {
                **batch_metrics.to_dict(),
                "stats": batch_stats,
                "call_reduction_pct": _reduction_pct(
                    sep_metrics.calls_total, batch_metrics.calls_total
                ),
                "payload_byte_reduction_pct": _reduction_pct(
                    sep_metrics.total_payload_bytes, batch_metrics.total_payload_bytes
                ),
            },
            "effective_date_transition_verified": True,
        }


def run_two_distinct_readers(binary: Path, *, decision_count: int = 10) -> Dict[str, Any]:
    """Run Alice (`team/alpha`) then Bob (`team/beta`) on one root and verify boundaries."""
    with tempfile.TemporaryDirectory(prefix="exo-shared-two-readers-") as tmp:
        root = Path(tmp) / "root"
        fx = build_fixture(
            root,
            decision_count=decision_count,
            effective_date=DEFAULT_EFFECTIVE_DATE,
            include_mixed_cases=True,
            binary=binary,
        )

        # Reader 1: Alice (`team/alpha`).
        with InstrumentedMcpSession(binary, root, READER_ALPHA) as a_sep_s:
            a_sep = evaluate_separate(
                a_sep_s,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
            a_sep_m = a_sep_s.metrics()

        with InstrumentedMcpSession(binary, root, READER_ALPHA) as a_bat_s:
            a_bat, a_stats = evaluate_batch(
                a_bat_s,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:alice"],
            )
            a_bat_m = a_bat_s.metrics()

        # Reader 2: Bob (`team/beta`, NOT in `team/alpha`), running right after Alice.
        with InstrumentedMcpSession(binary, root, READER_BETA) as b_sep_s:
            b_sep = evaluate_separate(
                b_sep_s,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:bob"],
            )
            b_sep_m = b_sep_s.metrics()

        with InstrumentedMcpSession(binary, root, READER_BETA) as b_bat_s:
            b_bat, b_stats = evaluate_batch(
                b_bat_s,
                fx.specs,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                expected_chain=["person:bob"],
            )
            b_bat_m = b_bat_s.metrics()

        if compare_outcomes(a_sep, a_bat):
            raise CheckFailed("Alice separate vs batch semantic mismatch")
        if compare_outcomes(b_sep, b_bat):
            raise CheckFailed("Bob separate vs batch semantic mismatch")
        _assert_matches_oracle(fx, a_bat, can_read_alpha=True, label="two_readers Alice")
        _assert_matches_oracle(fx, b_bat, can_read_alpha=False, label="two_readers Bob")

        # Decision 9 cites `team/alpha/policies/alpha-gate-controls.md`.
        # Decision 8 cites nonexistent `org/sources/missing-audit-log.md`.
        # Decision 5 cites visible contradicted `org/policies/shared-safety-baseline.md`.
        a_by_id = {o.decision_id: o for o in a_bat}
        b_by_id = {o.decision_id: o for o in b_bat}

        if a_by_id["D-009"].outcome != "supported" or a_by_id["D-009"].confidence != "high":
            raise CheckFailed(f"Alice expected supported/high for D-009, got {a_by_id['D-009']}")
        if b_by_id["D-009"].outcome != "missing_data" or b_by_id["D-009"].confidence != "none":
            raise CheckFailed(f"Bob expected missing_data/none for D-009, got {b_by_id['D-009']}")

        # Access boundary: no team/alpha citation or restricted checksum may appear anywhere in Bob's outcomes.
        alpha_cs = file_checksum(root, "team/alpha", ALPHA_GATE_NOTE)
        bob_serialized = json.dumps([o.to_dict() for o in b_bat])
        if alpha_cs in bob_serialized:
            raise CheckFailed("access boundary leak: team/alpha checksum appeared in Bob's outcomes")
        for outcome in b_bat:
            for cite in outcome.citations + outcome.superseded_by:
                if cite.get("vault") == "team/alpha":
                    raise CheckFailed(f"access boundary leak to Bob: {cite}")

        # Missing data must be strictly distinguished from negative result.
        if b_by_id["D-005"].outcome != "negative":
            raise CheckFailed(f"Bob expected negative for D-005, got {b_by_id['D-005']}")
        if b_by_id["D-008"].outcome != "missing_data":
            raise CheckFailed(f"Bob expected missing_data for D-008, got {b_by_id['D-008']}")
        if (b_by_id["D-009"].outcome, b_by_id["D-009"].confidence, b_by_id["D-009"].reasons) != (
            b_by_id["D-008"].outcome,
            b_by_id["D-008"].confidence,
            b_by_id["D-008"].reasons,
        ):
            raise CheckFailed(
                "restricted vault outcome differed from nonexistent source outcome for Bob"
            )

        if not (a_bat_m.calls_total < a_sep_m.calls_total):
            raise CheckFailed("Alice batch calls did not decrease")
        if not (b_bat_m.calls_total < b_sep_m.calls_total):
            raise CheckFailed("Bob batch calls did not decrease")

        return {
            "decisions": decision_count,
            "semantic_equivalence": True,
            "no_cross_user_leak": True,
            "missing_data_distinct_from_negative": True,
            "alice": {
                "outcomes": _summarize_outcomes(a_bat),
                "d009_restricted": {
                    "outcome": a_by_id["D-009"].outcome,
                    "confidence": a_by_id["D-009"].confidence,
                },
                "separate": a_sep_m.to_dict(),
                "batch_snapshot": {
                    **a_bat_m.to_dict(),
                    "stats": a_stats.to_dict(),
                    "call_reduction_pct": _reduction_pct(
                        a_sep_m.calls_total, a_bat_m.calls_total
                    ),
                    "payload_byte_reduction_pct": _reduction_pct(
                        a_sep_m.total_payload_bytes, a_bat_m.total_payload_bytes
                    ),
                },
            },
            "bob": {
                "outcomes": _summarize_outcomes(b_bat),
                "d009_restricted": {
                    "outcome": b_by_id["D-009"].outcome,
                    "confidence": b_by_id["D-009"].confidence,
                },
                "d008_missing": {
                    "outcome": b_by_id["D-008"].outcome,
                    "confidence": b_by_id["D-008"].confidence,
                },
                "d005_negative": {
                    "outcome": b_by_id["D-005"].outcome,
                    "confidence": b_by_id["D-005"].confidence,
                },
                "separate": b_sep_m.to_dict(),
                "batch_snapshot": {
                    **b_bat_m.to_dict(),
                    "stats": b_stats.to_dict(),
                    "call_reduction_pct": _reduction_pct(
                        b_sep_m.calls_total, b_bat_m.calls_total
                    ),
                    "payload_byte_reduction_pct": _reduction_pct(
                        b_sep_m.total_payload_bytes, b_bat_m.total_payload_bytes
                    ),
                },
            },
        }


class _SwitchableTransport:
    """Thin public transport adapter for testing identity changes on reconnect."""

    def __init__(self, target: Any) -> None:
        self.target = target

    @property
    def session_token(self) -> Optional[str]:
        return getattr(self.target, "session_token", None)

    def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
        return self.target.call(tool, args)


def run_invalidation_matrix(binary: Path) -> Dict[str, Any]:
    """Verify all four invalidation axes plus no-global-cache on live portable MCP."""
    with tempfile.TemporaryDirectory(prefix="exo-shared-invalidations-") as tmp:
        root = Path(tmp) / "root"
        fx = build_fixture(
            root,
            decision_count=10,
            effective_date=DEFAULT_EFFECTIVE_DATE,
            include_mixed_cases=True,
            binary=binary,
        )
        alpha_ref = EvidenceRef(
            vault="team/alpha",
            note=ALPHA_GATE_NOTE,
            line_id=fx.alpha_gate_id,
        )
        pool_ref = EvidenceRef(
            vault="org",
            note=SHARED_POOL_NOTE,
            line_id=fx.pool_stated_id,
        )
        d001 = fx.specs[0]

        with InstrumentedMcpSession(binary, root, READER_ALPHA) as session:
            # 1. No global cache: two separate RequestBatchReader instances on the same session.
            with RequestBatchReader(session, effective_date=DEFAULT_EFFECTIVE_DATE) as r1:
                o1 = r1.read_ref(pool_ref)
                o2 = r1.read_ref(pool_ref)
                if not o1.visible or o1.from_cache or not o2.from_cache:
                    raise CheckFailed("expected miss then hit inside first batch reader")
            with RequestBatchReader(session, effective_date=DEFAULT_EFFECTIVE_DATE) as r2:
                o3 = r2.read_ref(pool_ref)
                if not o3.visible or o3.from_cache:
                    raise CheckFailed("fresh RequestBatchReader reused global cache")

            # 2. Scope, effective_date, revision, and live identity invalidation.
            transport = _SwitchableTransport(session)
            with RequestBatchReader(
                transport,
                effective_date=DEFAULT_EFFECTIVE_DATE,
                revision="rev-1",
            ) as reader:
                # Populate cache with org + team/alpha reads.
                if not reader.read_ref(pool_ref).visible:
                    raise CheckFailed("expected pool_ref visible")
                if not reader.read_ref(alpha_ref).visible:
                    raise CheckFailed("expected alpha_ref visible before narrowing")

                # Scope narrowing -> invalidates cache and blocks team/alpha.
                scope_reasons = reader.update_context(scope=ScopeSpec(vaults=("org",)))
                if scope_reasons != ("scope",) or reader.cached_count != 0:
                    raise CheckFailed(f"scope invalidation failed: {scope_reasons}")
                if reader.read_ref(alpha_ref).visible:
                    raise CheckFailed("team/alpha leaked after narrowing scope to org")
                if reader.read_ref(pool_ref).from_cache:
                    raise CheckFailed("pool_ref reused across scope change")

                # Widen back and test effective_date invalidation (active -> expired).
                reader.update_context(scope=ScopeSpec())
                active_out = evaluate_decision(reader, d001)
                expired_spec = type(d001)(
                    decision_id=d001.decision_id,
                    decision_ref=d001.decision_ref,
                    evidence_refs=d001.evidence_refs,
                    effective_date=EXPIRED_EFFECTIVE_DATE,
                )
                expired_out = evaluate_decision(reader, expired_spec)
                if active_out.outcome != "supported" or expired_out.outcome != "negative":
                    raise CheckFailed(
                        f"effective_date did not flip supported->negative: "
                        f"{active_out.outcome} -> {expired_out.outcome}"
                    )
                if "evidence_expired" not in expired_out.reasons:
                    raise CheckFailed(f"expected evidence_expired, got {expired_out.reasons}")
                if reader.stats.invalidations_by_reason["effective_date"] < 1:
                    raise CheckFailed("effective_date invalidation not recorded")

                # Explicit caller revision invalidation.
                reader.update_context(effective_date=DEFAULT_EFFECTIVE_DATE)
                if not reader.read_ref(pool_ref).visible:
                    raise CheckFailed("expected pool_ref visible before revision bump")
                rev_reasons = reader.update_context(revision="rev-2")
                if rev_reasons != ("revision",) or reader.cached_count != 0:
                    raise CheckFailed(f"revision invalidation failed: {rev_reasons}")
                if reader.read_ref(pool_ref).from_cache:
                    raise CheckFailed("pool_ref reused across revision change")

                # Live identity invalidation: revoke Alice's team/alpha membership in
                # exograph.toml and reconnect (stdio `exograph serve` pins identity at
                # process startup; HTTP sessions reload org membership per request).
                if not reader.read_ref(alpha_ref).visible:
                    raise CheckFailed("expected alpha_ref visible before revocation")
                (root / "exograph.toml").write_text(
                    EXOGRAPH_TOML_ALICE_REVOKED, encoding="utf-8"
                )
                with InstrumentedMcpSession(binary, root, READER_ALPHA) as revoked_session:
                    transport.target = revoked_session
                    id_reasons = reader.refresh_snapshot()
                    if "identity" not in id_reasons or reader.cached_count != 0:
                        raise CheckFailed(f"identity invalidation failed: {id_reasons}")
                    after_revoke = reader.read_ref(alpha_ref)
                    if after_revoke.visible:
                        raise CheckFailed("team/alpha still visible after live revocation")

                # Also verify cross-user identity switch invalidates immediately.
                with InstrumentedMcpSession(binary, root, READER_BETA) as bob_session:
                    transport.target = bob_session
                    cross_reasons = reader.refresh_snapshot()
                    if "identity" not in cross_reasons or reader.cached_count != 0:
                        raise CheckFailed(f"cross-user identity invalidation failed: {cross_reasons}")
                    if reader.read_ref(alpha_ref).visible:
                        raise CheckFailed("Bob saw team/alpha after identity switch")

                    # Verify expected_chain fails closed on wrong session.
                    try:
                        RequestBatchReader(
                            bob_session,
                            effective_date=DEFAULT_EFFECTIVE_DATE,
                            expected_chain=["person:alice"],
                        )
                        raise CheckFailed("expected_chain mismatch did not raise PermissionError")
                    except PermissionError:
                        pass

                stats = reader.stats.to_dict()

        return {
            "no_global_cache": True,
            "identity_invalidation": True,
            "scope_invalidation": True,
            "effective_date_invalidation": True,
            "revision_invalidation": True,
            "stats": stats,
        }


def run_all(
    binary: Path,
    sizes: Sequence[int],
    *,
    revision: Optional[str] = None,
) -> Dict[str, Any]:
    if not binary.is_file():
        raise CheckFailed(
            f"portable exograph binary not found at {binary}. "
            "Build it with: cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph"
        )
    scales = [run_fan_in_scale(binary, size) for size in sizes]
    correction = run_mid_batch_correction(binary, decision_count=20)
    two_readers = run_two_distinct_readers(binary, decision_count=10)
    invalidations = run_invalidation_matrix(binary)
    return {
        "binary": binary_info(binary),
        "revision": revision,
        "fan_in_scales": scales,
        "mid_batch_correction": correction,
        "two_distinct_readers": two_readers,
        "invalidation_matrix": invalidations,
        "all_checks_passed": True,
    }


def _print_summary(report: Dict[str, Any]) -> None:
    print("Shared-evidence fan-in benchmark (portable MCP stdio)")
    print(f"Binary: {report['binary']['version']} (sha256:{report['binary']['sha256'][:12]})")
    print()
    print("Fan-in scales (separate vs batch_snapshot vs batch_status_verified):")
    header = (
        f"{'N':>4} | {'Sep Calls':>9} | {'Snap Calls':>10} | {'Stat Calls':>10} | "
        f"{'Sep Bytes':>10} | {'Snap Bytes':>10} | {'Stat Bytes':>10} | {'Equiv':>5}"
    )
    print(header)
    print("-" * len(header))
    for row in report["fan_in_scales"]:
        sep = row["separate"]
        snap = row["batch_snapshot"]
        stat = row["batch_status_verified"]
        print(
            f"{row['decisions']:>4} | {sep['calls_total']:>9} | "
            f"{snap['calls_total']:>10} | {stat['calls_total']:>10} | "
            f"{sep['total_payload_bytes']:>10} | {snap['total_payload_bytes']:>10} | "
            f"{stat['total_payload_bytes']:>10} | {'PASS' if row['semantic_equivalence'] else 'FAIL':>5}"
        )
    print()
    corr = report["mid_batch_correction"]
    print(
        f"Mid-batch correction (N={corr['decisions']}, after {corr['correction_after']}): "
        f"separate={corr['separate']['calls_total']} calls / {corr['separate']['total_payload_bytes']} B, "
        f"batch={corr['batch_status_verified']['calls_total']} calls / "
        f"{corr['batch_status_verified']['total_payload_bytes']} B "
        f"(-{corr['batch_status_verified']['call_reduction_pct']}% calls, "
        f"-{corr['batch_status_verified']['payload_byte_reduction_pct']}% bytes), "
        f"revision_invalidations={corr['batch_status_verified']['stats']['invalidations_by_reason']['revision']}, "
        f"equiv={'PASS' if corr['semantic_equivalence'] else 'FAIL'}"
    )
    tr = report["two_distinct_readers"]
    print(
        f"Two distinct readers (N={tr['decisions']}): "
        f"Alice D-009={tr['alice']['d009_restricted']['outcome']}/{tr['alice']['d009_restricted']['confidence']} "
        f"({tr['alice']['separate']['calls_total']}->{tr['alice']['batch_snapshot']['calls_total']} calls), "
        f"Bob D-009={tr['bob']['d009_restricted']['outcome']}/{tr['bob']['d009_restricted']['confidence']}, "
        f"Bob D-008(missing)={tr['bob']['d008_missing']['outcome']}, "
        f"Bob D-005(negative)={tr['bob']['d005_negative']['outcome']} "
        f"({tr['bob']['separate']['calls_total']}->{tr['bob']['batch_snapshot']['calls_total']} calls), "
        f"no_leak={'PASS' if tr['no_cross_user_leak'] else 'FAIL'}"
    )
    inv = report["invalidation_matrix"]
    print(
        "Invalidation matrix: "
        f"no_global_cache={inv['no_global_cache']}, "
        f"identity={inv['identity_invalidation']}, "
        f"scope={inv['scope_invalidation']}, "
        f"effective_date={inv['effective_date_invalidation']}, "
        f"revision={inv['revision_invalidation']}"
    )
    print("PASS")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=default_binary())
    parser.add_argument("--sizes", type=int, nargs="+", default=[1, 10, 100])
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--revision", default=None)
    args = parser.parse_args(argv)

    try:
        report = run_all(args.binary, args.sizes, revision=args.revision)
    except (CheckFailed, RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=args.out.parent,
                prefix=f".{args.out.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, args.out)
        except BaseException:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
    _print_summary(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
