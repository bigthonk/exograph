#!/usr/bin/env python3
"""Offline leakage-guarded replay benchmark for Exograph decision review yield.

Compares typed traversal, a simple heuristic, a deterministic non-neural
ranker, and optional external scorers (such as a future GNN scorer) under the
same inspection budget (default K=3) on exhaustively independently reviewed
cases split strictly forward in time without shared project or source lineage.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from export import (  # noqa: E402
    ALLOWED_EDGE_KINDS,
    ALLOWED_NODE_KINDS,
    ALLOWED_PROVENANCE,
    ALLOWED_TRUST,
    ALLOWED_VERDICTS,
    FORMAT_NAME,
    FORMAT_VERSION,
    PrivacyViolationError,
    parse_json_unique,
    parse_utc,
    verify_export_privacy,
)

SCORER_INPUT_FORMAT = "exograph-scorer-input-v1"
SCORER_OUTPUT_FORMAT = "exograph-scorer-output-v1"
MIN_SUFFICIENT_EVAL_CASES = 20
MIN_SUFFICIENT_EVAL_PROJECTS = 2
MIN_SUFFICIENT_VERIFIED_REVISIONS = 10

ID_PATTERNS = {
    "case_id": re.compile(r"^case_[0-9a-f]{16}$"),
    "project_id": re.compile(r"^proj_[0-9a-f]{16}$"),
    "scope_id": re.compile(r"^scope_[0-9a-f]{16}$"),
    "source_lineage_id": re.compile(r"^src_[0-9a-f]{16}$"),
    "candidate_id": re.compile(r"^cand_[0-9a-f]{16}$"),
    "node_id": re.compile(r"^node_[0-9a-f]{16}$"),
    "doc_id": re.compile(r"^doc_[0-9a-f]{16}$"),
    "reviewer_id": re.compile(r"^rev_[0-9a-f]{16}$"),
}
ISO_DATE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?$")
OUTCOME_STATUSES = frozenset(
    {
        "missing",
        "disputed",
        "uncertain",
        "unverified_revise",
        "unverified_retain",
        "verified_revise",
        "verified_retain",
    }
)
BUNDLE_KEYS = frozenset({"format", "version", "export_metadata", "cases"})
EXPORT_META_KEYS = frozenset(
    {
        "exported_at",
        "expires_at",
        "export_policy_digest",
        "case_count",
        "projects",
        "store_complete",
        "store_incomplete_reasons",
    }
)
CASE_KEYS = frozenset(
    {
        "case_id",
        "project_id",
        "scope_id",
        "source_lineage_id",
        "timeline",
        "pre_correction",
        "outcomes",
    }
)
TIMELINE_KEYS = frozenset({"recorded_at", "commit_order", "before_through"})
PRE_CORRECTION_KEYS = frozenset(
    {
        "complete",
        "page_status",
        "incomplete_reasons",
        "prior_node",
        "correction_meta",
        "candidates",
    }
)
PRIOR_NODE_KEYS = frozenset({"node_id", "doc_id", "kind"})
CORRECTION_META_KEYS = frozenset({"observed", "valid"})
CANDIDATE_KEYS = frozenset(
    {
        "candidate_id",
        "node_id",
        "doc_id",
        "reason",
        "observed",
        "valid",
        "paths_truncated",
        "paths",
    }
)
HOP_KEYS = frozenset(
    {
        "from_id",
        "from_doc_id",
        "from_kind",
        "edge_kind",
        "to_id",
        "to_doc_id",
        "to_kind",
    }
)
OUTCOMES_KEYS = frozenset({"review_count", "candidates", "coverage"})
CAND_OUTCOME_KEYS = frozenset(
    {
        "status",
        "current_verdicts",
        "history_length",
        "has_dispute",
        "has_independent_verification",
        "verified_verdict",
    }
)
COVERAGE_KEYS = frozenset(
    {
        "total_candidates",
        "reviewed_candidates",
        "missing_candidates",
        "uncertain_candidates",
        "disputed_candidates",
        "verified_revise_candidates",
        "verified_retain_candidates",
        "unverified_single_reviewer_candidates",
        "exhaustive_independent_review",
    }
)
FEATURE_NAMES = (
    "has_path",
    "inv_min_hops",
    "has_direct_hop",
    "log_path_count",
    "direct_src",
    "direct_mentions",
    "direct_served",
    "pure_explicit_path",
    "served_only",
    "line_target_hit",
    "src_path_ratio",
    "mentions_path_ratio",
    "served_path_ratio",
    "distinct_edge_kinds",
    "valid_overlaps_correction",
    "shared_doc_with_prior",
)


class BenchmarkError(Exception):
    """Base error for offline replay benchmark failures."""


class LeakageError(BenchmarkError):
    """Raised when future data, outcome encoding, or split leakage is detected."""


class ExternalScorerError(BenchmarkError):
    """Raised when an external scorer fails or violates the scorer protocol."""


def _require_keys(obj: object, expected: frozenset[str], where: str) -> dict:
    if not isinstance(obj, dict):
        raise LeakageError(f"{where} must be an object")
    actual = set(obj.keys())
    if actual != expected:
        extra = sorted(actual - expected)
        missing = sorted(expected - actual)
        raise LeakageError(f"{where} closed-schema violation (extra={extra}, missing={missing})")
    return obj


def _require_id(value: object, kind: str, where: str) -> str:
    if not isinstance(value, str) or not ID_PATTERNS[kind].fullmatch(value):
        raise LeakageError(f"{where} must be an opaque {kind} matching {ID_PATTERNS[kind].pattern}")
    return value


def _parse_optional_date(value: object, where: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str) or not ISO_DATE.fullmatch(value):
        raise LeakageError(f"{where} must be YYYY[-MM[-DD]] or null")
    parts = value.split("-")
    normalized = (
        value
        if len(parts) == 3
        else f"{parts[0]}-{parts[1]}-01"
        if len(parts) == 2
        else f"{parts[0]}-01-01"
    )
    try:
        return date.fromisoformat(normalized)
    except ValueError as exc:
        raise LeakageError(f"{where} invalid date: {exc}") from None


def _parse_valid_interval(value: object, where: str) -> tuple[date | None, date | None]:
    if not isinstance(value, list) or len(value) != 2:
        raise LeakageError(f"{where} must be a 2-element [from, to] interval")
    start = _parse_optional_date(value[0], f"{where}[0]")
    end = _parse_optional_date(value[1], f"{where}[1]")
    if start is not None and end is not None and end < start:
        raise LeakageError(f"{where} has end before start")
    return start, end


def validate_replay_bundle(bundle: object) -> dict:
    """Strictly validate bundle schema, privacy invariants, and absence of future leakage."""
    doc = _require_keys(bundle, BUNDLE_KEYS, "bundle")
    if doc["format"] != FORMAT_NAME or type(doc["version"]) is not int or doc["version"] != FORMAT_VERSION:
        raise LeakageError("unsupported replay bundle format or version")
    try:
        verify_export_privacy(doc)
    except PrivacyViolationError as exc:
        raise LeakageError(f"privacy violation in replay bundle: {exc}") from None

    meta = _require_keys(doc["export_metadata"], EXPORT_META_KEYS, "export_metadata")
    try:
        exported_dt = parse_utc(meta["exported_at"])
        expires_dt = parse_utc(meta["expires_at"])
    except ValueError as exc:
        raise LeakageError(f"export_metadata timestamp error: {exc}") from None
    if expires_dt <= exported_dt:
        raise LeakageError("export_metadata.expires_at must be strictly after exported_at")
    if not isinstance(meta["export_policy_digest"], str) or not meta["export_policy_digest"].startswith("sha256:"):
        raise LeakageError("export_metadata.export_policy_digest must be sha256:...")
    if type(meta["case_count"]) is not int or meta["case_count"] < 0:
        raise LeakageError("export_metadata.case_count must be a non-negative integer")
    if not isinstance(meta["projects"], list):
        raise LeakageError("export_metadata.projects must be a list")
    for idx, pid in enumerate(meta["projects"]):
        _require_id(pid, "project_id", f"export_metadata.projects[{idx}]")
    if not isinstance(meta["store_complete"], bool) or not isinstance(meta["store_incomplete_reasons"], list):
        raise LeakageError("invalid store completeness metadata")

    cases = doc["cases"]
    if not isinstance(cases, list) or len(cases) != meta["case_count"]:
        raise LeakageError("cases length does not match export_metadata.case_count")
    declared_projects = set(meta["projects"])

    seen_case_ids: set[str] = set()
    for idx, raw_case in enumerate(cases):
        prefix = f"cases[{idx}]"
        case = _require_keys(raw_case, CASE_KEYS, prefix)
        cid = _require_id(case["case_id"], "case_id", f"{prefix}.case_id")
        if cid in seen_case_ids:
            raise LeakageError(f"duplicate case_id: {cid}")
        seen_case_ids.add(cid)
        pid = _require_id(case["project_id"], "project_id", f"{prefix}.project_id")
        if pid not in declared_projects:
            raise LeakageError(f"{prefix}.project_id ({pid}) not listed in export_metadata.projects")
        _require_id(case["scope_id"], "scope_id", f"{prefix}.scope_id")
        _require_id(case["source_lineage_id"], "source_lineage_id", f"{prefix}.source_lineage_id")

        timeline = _require_keys(case["timeline"], TIMELINE_KEYS, f"{prefix}.timeline")
        try:
            recorded_dt = parse_utc(timeline["recorded_at"])
        except ValueError as exc:
            raise LeakageError(f"{prefix}.timeline.recorded_at: {exc}") from None
        commit_order = timeline["commit_order"]
        before_through = timeline["before_through"]
        if type(commit_order) is not int or type(before_through) is not int or commit_order < 1 or before_through < 0:
            raise LeakageError(f"{prefix}.timeline commit/through must be valid integers")
        if before_through >= commit_order:
            raise LeakageError(
                f"{prefix}.timeline leakage: before_through ({before_through}) >= commit_order ({commit_order})"
            )

        pre = _require_keys(case["pre_correction"], PRE_CORRECTION_KEYS, f"{prefix}.pre_correction")
        if not isinstance(pre["complete"], bool) or pre["page_status"] not in ("complete", "incomplete"):
            raise LeakageError(f"{prefix}.pre_correction invalid completeness fields")
        if not isinstance(pre["incomplete_reasons"], list) or not all(
            isinstance(r, str) for r in pre["incomplete_reasons"]
        ):
            raise LeakageError(f"{prefix}.pre_correction.incomplete_reasons must be strings")

        prior = _require_keys(pre["prior_node"], PRIOR_NODE_KEYS, f"{prefix}.pre_correction.prior_node")
        prior_node_id = _require_id(prior["node_id"], "node_id", f"{prefix}.prior_node.node_id")
        _require_id(prior["doc_id"], "doc_id", f"{prefix}.prior_node.doc_id")
        if prior["kind"] != "line":
            raise LeakageError(f"{prefix}.prior_node.kind must be 'line'")

        cmeta = _require_keys(pre["correction_meta"], CORRECTION_META_KEYS, f"{prefix}.pre_correction.correction_meta")
        _parse_optional_date(cmeta["observed"], f"{prefix}.correction_meta.observed")
        _parse_valid_interval(cmeta["valid"], f"{prefix}.correction_meta.valid")

        candidates = pre["candidates"]
        if not isinstance(candidates, list):
            raise LeakageError(f"{prefix}.pre_correction.candidates must be a list")

        recorded_day = recorded_dt.date()
        seen_cands: set[str] = set()
        for cidx, raw_cand in enumerate(candidates):
            cprefix = f"{prefix}.pre_correction.candidates[{cidx}]"
            cand = _require_keys(raw_cand, CANDIDATE_KEYS, cprefix)
            cand_id = _require_id(cand["candidate_id"], "candidate_id", f"{cprefix}.candidate_id")
            if cand_id in seen_cands:
                raise LeakageError(f"{cprefix} duplicate candidate_id")
            seen_cands.add(cand_id)
            cand_node_id = _require_id(cand["node_id"], "node_id", f"{cprefix}.node_id")
            if cand_node_id == prior_node_id:
                raise LeakageError(f"{cprefix} candidate cannot equal corrected prior_node")
            _require_id(cand["doc_id"], "doc_id", f"{cprefix}.doc_id")
            if cand["reason"] != "decision":
                raise LeakageError(f"{cprefix}.reason must be 'decision'")
            obs_day = _parse_optional_date(cand["observed"], f"{cprefix}.observed")
            if obs_day is not None and obs_day > recorded_day:
                raise LeakageError(
                    f"{cprefix}.observed ({obs_day}) is strictly after correction recorded_at ({recorded_day})"
                )
            _parse_valid_interval(cand["valid"], f"{cprefix}.valid")
            if not isinstance(cand["paths_truncated"], bool):
                raise LeakageError(f"{cprefix}.paths_truncated must be bool")
            paths = cand["paths"]
            if not isinstance(paths, list):
                raise LeakageError(f"{cprefix}.paths must be a list")
            for pidx, path in enumerate(paths):
                if not isinstance(path, list) or not path:
                    raise LeakageError(f"{cprefix}.paths[{pidx}] must be a non-empty list")
                for hidx, raw_hop in enumerate(path):
                    hprefix = f"{cprefix}.paths[{pidx}][{hidx}]"
                    hop = _require_keys(raw_hop, HOP_KEYS, hprefix)
                    _require_id(hop["from_id"], "node_id", f"{hprefix}.from_id")
                    _require_id(hop["from_doc_id"], "doc_id", f"{hprefix}.from_doc_id")
                    _require_id(hop["to_id"], "node_id", f"{hprefix}.to_id")
                    _require_id(hop["to_doc_id"], "doc_id", f"{hprefix}.to_doc_id")
                    if hop["from_kind"] not in ALLOWED_NODE_KINDS or hop["to_kind"] not in ALLOWED_NODE_KINDS:
                        raise LeakageError(f"{hprefix} invalid node kind")
                    if hop["edge_kind"] not in ALLOWED_EDGE_KINDS:
                        raise LeakageError(
                            f"{hprefix}.edge_kind {hop['edge_kind']!r} is forbidden in pre_correction features"
                        )
                if path[0]["from_id"] != cand_node_id or path[0]["from_doc_id"] != cand["doc_id"]:
                    raise LeakageError(f"{cprefix}.paths[{pidx}] must originate at candidate node")
                if path[-1]["to_doc_id"] != prior["doc_id"]:
                    raise LeakageError(f"{cprefix}.paths[{pidx}] must terminate at prior source document")

        outcomes = _require_keys(case["outcomes"], OUTCOMES_KEYS, f"{prefix}.outcomes")
        if type(outcomes["review_count"]) is not int or outcomes["review_count"] < 0:
            raise LeakageError(f"{prefix}.outcomes.review_count must be non-negative int")
        out_cands = outcomes["candidates"]
        if not isinstance(out_cands, dict) or set(out_cands.keys()) != seen_cands:
            raise LeakageError(f"{prefix}.outcomes.candidates keys must exactly match pre_correction candidates")

        recomputed = {
            "total_candidates": len(seen_cands),
            "reviewed_candidates": 0,
            "missing_candidates": 0,
            "uncertain_candidates": 0,
            "disputed_candidates": 0,
            "verified_revise_candidates": 0,
            "verified_retain_candidates": 0,
            "unverified_single_reviewer_candidates": 0,
        }
        for cand_id, raw_out in out_cands.items():
            oprefix = f"{prefix}.outcomes.candidates[{cand_id}]"
            cout = _require_keys(raw_out, CAND_OUTCOME_KEYS, oprefix)
            status = cout["status"]
            if status not in OUTCOME_STATUSES:
                raise LeakageError(f"{oprefix}.status invalid: {status!r}")
            current = cout["current_verdicts"]
            if not isinstance(current, list):
                raise LeakageError(f"{oprefix}.current_verdicts must be a list")
            if type(cout["history_length"]) is not int or cout["history_length"] < len(current):
                raise LeakageError(f"{oprefix}.history_length invalid")
            for vidx, entry in enumerate(current):
                vprefix = f"{oprefix}.current_verdicts[{vidx}]"
                if not isinstance(entry, dict):
                    raise LeakageError(f"{vprefix} must be an object")
                allowed_vkeys = {
                    "reviewer_id",
                    "identity_trust",
                    "provenance",
                    "verdict",
                    "evidence_kind",
                    "evidence_is_correction",
                    "recorded_at",
                    "amendment_count",
                    "verifies_reviewer_id",
                }
                req_vkeys = allowed_vkeys - {"verifies_reviewer_id"}
                if not (req_vkeys <= set(entry.keys()) <= allowed_vkeys):
                    raise LeakageError(f"{vprefix} invalid fields")
                _require_id(entry["reviewer_id"], "reviewer_id", f"{vprefix}.reviewer_id")
                if "verifies_reviewer_id" in entry:
                    vrev = _require_id(entry["verifies_reviewer_id"], "reviewer_id", f"{vprefix}.verifies_reviewer_id")
                    if vrev == entry["reviewer_id"]:
                        raise LeakageError(f"{vprefix} reviewer cannot independently verify themselves")
                if entry["provenance"] == "independently_verified":
                    if "verifies_reviewer_id" not in entry or entry["identity_trust"] != "credential":
                        raise LeakageError(
                            f"{vprefix} independently_verified requires credential trust and verifies_reviewer_id"
                        )
                elif "verifies_reviewer_id" in entry:
                    raise LeakageError(f"{vprefix} verifies_reviewer_id only allowed on independently_verified")
                if (
                    entry["identity_trust"] not in ALLOWED_TRUST
                    or entry["provenance"] not in ALLOWED_PROVENANCE
                    or entry["verdict"] not in ALLOWED_VERDICTS
                    or entry["evidence_kind"] not in ALLOWED_NODE_KINDS
                    or not isinstance(entry["evidence_is_correction"], bool)
                    or type(entry["amendment_count"]) is not int
                    or entry["amendment_count"] < 0
                ):
                    raise LeakageError(f"{vprefix} invalid field value")
                try:
                    rev_dt = parse_utc(entry["recorded_at"])
                except ValueError as exc:
                    raise LeakageError(f"{vprefix}.recorded_at: {exc}") from None
                if rev_dt < recorded_dt:
                    raise LeakageError(
                        f"{vprefix}.recorded_at ({entry['recorded_at']}) precedes correction recorded_at ({timeline['recorded_at']})"
                    )

            distinct_verdicts = {e["verdict"] for e in current}
            has_verified = any(e["provenance"] == "independently_verified" for e in current)
            has_dispute = len(distinct_verdicts) > 1
            if cout["has_dispute"] is not has_dispute or cout["has_independent_verification"] is not has_verified:
                raise LeakageError(f"{oprefix} flags disagree with current_verdicts")
            if not current:
                expected_status, expected_vv = "missing", None
                recomputed["missing_candidates"] += 1
            elif has_dispute:
                expected_status, expected_vv = "disputed", None
                recomputed["reviewed_candidates"] += 1
                recomputed["disputed_candidates"] += 1
            else:
                only = next(iter(distinct_verdicts))
                recomputed["reviewed_candidates"] += 1
                if only == "uncertain":
                    expected_status, expected_vv = "uncertain", None
                    recomputed["uncertain_candidates"] += 1
                elif has_verified:
                    expected_status, expected_vv = f"verified_{only}", only
                    recomputed[f"verified_{only}_candidates"] += 1
                else:
                    expected_status, expected_vv = f"unverified_{only}", None
                    recomputed["unverified_single_reviewer_candidates"] += 1
            if status != expected_status or cout["verified_verdict"] != expected_vv:
                raise LeakageError(
                    f"{oprefix} status/verified_verdict ({status}, {cout['verified_verdict']}) "
                    f"disagrees with current_verdicts ({expected_status}, {expected_vv})"
                )

        any_trunc = any(c["paths_truncated"] for c in candidates)
        recomputed["exhaustive_independent_review"] = (
            pre["complete"]
            and pre["page_status"] == "complete"
            and not any_trunc
            and recomputed["total_candidates"] > 0
            and recomputed["missing_candidates"] == 0
            and recomputed["uncertain_candidates"] == 0
            and recomputed["disputed_candidates"] == 0
            and recomputed["unverified_single_reviewer_candidates"] == 0
        )
        cov = _require_keys(outcomes["coverage"], COVERAGE_KEYS, f"{prefix}.outcomes.coverage")
        if cov != recomputed:
            raise LeakageError(f"{prefix}.outcomes.coverage does not match recomputed candidate outcomes")

    return doc


def case_exclusion_reasons(case: dict) -> list[str]:
    """Return exact reasons why a case is excluded from exhaustive yield scoring."""
    pre = case["pre_correction"]
    cov = case["outcomes"]["coverage"]
    reasons = []
    if not pre["complete"] or pre["page_status"] != "complete":
        reasons.append("incomplete_capture")
    if any(c["paths_truncated"] for c in pre["candidates"]):
        reasons.append("paths_truncated")
    if cov["total_candidates"] == 0:
        reasons.append("no_candidates")
    if cov["missing_candidates"] > 0:
        reasons.append("missing_reviews")
    if cov["uncertain_candidates"] > 0:
        reasons.append("uncertain_reviews")
    if cov["disputed_candidates"] > 0:
        reasons.append("disputed_reviews")
    if cov["unverified_single_reviewer_candidates"] > 0:
        reasons.append("unverified_reviews")
    return reasons


def validate_split(train_cases: list[dict], eval_cases: list[dict]) -> dict:
    """Enforce strict forward-in-time, project-disjoint, and source-lineage-disjoint boundaries."""
    if not train_cases or not eval_cases:
        raise LeakageError("both train and eval splits must be non-empty")

    train_case_ids = {c["case_id"] for c in train_cases}
    eval_case_ids = {c["case_id"] for c in eval_cases}
    if train_case_ids & eval_case_ids:
        raise LeakageError("duplicate case_id crosses train/eval boundary")

    train_projects = {c["project_id"] for c in train_cases}
    eval_projects = {c["project_id"] for c in eval_cases}
    if train_projects & eval_projects:
        raise LeakageError("shared project_id crosses train/eval boundary")

    train_lineages = {c["source_lineage_id"] for c in train_cases}
    eval_lineages = {c["source_lineage_id"] for c in eval_cases}
    if train_lineages & eval_lineages:
        raise LeakageError("shared source_lineage_id crosses train/eval boundary")

    train_nodes = {
        c["pre_correction"]["prior_node"]["node_id"] for c in train_cases
    } | {
        cand["node_id"] for c in train_cases for cand in c["pre_correction"]["candidates"]
    }
    eval_nodes = {
        c["pre_correction"]["prior_node"]["node_id"] for c in eval_cases
    } | {
        cand["node_id"] for c in eval_cases for cand in c["pre_correction"]["candidates"]
    }
    if train_nodes & eval_nodes:
        raise LeakageError("shared node_id crosses train/eval boundary")

    train_docs = {
        c["pre_correction"]["prior_node"]["doc_id"] for c in train_cases
    } | {
        cand["doc_id"] for c in train_cases for cand in c["pre_correction"]["candidates"]
    }
    eval_docs = {
        c["pre_correction"]["prior_node"]["doc_id"] for c in eval_cases
    } | {
        cand["doc_id"] for c in eval_cases for cand in c["pre_correction"]["candidates"]
    }
    if train_docs & eval_docs:
        raise LeakageError("shared doc_id crosses train/eval boundary")

    train_max = max(c["timeline"]["recorded_at"] for c in train_cases)
    eval_min = min(c["timeline"]["recorded_at"] for c in eval_cases)
    if parse_utc(train_max) >= parse_utc(eval_min):
        raise LeakageError(
            f"temporal leakage: max train recorded_at ({train_max}) >= min eval recorded_at ({eval_min})"
        )

    return {
        "forward_in_time": True,
        "disjoint_projects": True,
        "disjoint_source_lineage": True,
        "train_cases": len(train_cases),
        "eval_cases": len(eval_cases),
        "train_projects": len(train_projects),
        "eval_projects": len(eval_projects),
        "train_lineages": len(train_lineages),
        "eval_lineages": len(eval_lineages),
        "train_max_recorded_at": train_max,
        "eval_min_recorded_at": eval_min,
    }


def split_forward_disjoint(scorable_cases: list[dict]) -> tuple[list[dict], list[dict], dict | None, str | None]:
    """Partition scorable cases into strictly forward, project- and lineage-disjoint train/eval."""
    if not scorable_cases:
        return [], [], None, "no_scorable_cases"

    distinct_projects = {c["project_id"] for c in scorable_cases}
    if len(distinct_projects) < 2:
        return [], list(scorable_cases), None, "single_project"

    # Union-find groups cases sharing a project_id OR source_lineage_id into one atomic component.
    parent = list(range(len(scorable_cases)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_project: dict[str, int] = {}
    by_lineage: dict[str, int] = {}
    for idx, case in enumerate(scorable_cases):
        pid = case["project_id"]
        lid = case["source_lineage_id"]
        if pid in by_project:
            union(idx, by_project[pid])
        else:
            by_project[pid] = idx
        if lid in by_lineage:
            union(idx, by_lineage[lid])
        else:
            by_lineage[lid] = idx

    comp_map: dict[int, list[dict]] = {}
    for idx, case in enumerate(scorable_cases):
        comp_map.setdefault(find(idx), []).append(case)

    components = []
    for group in comp_map.values():
        group_sorted = sorted(
            group,
            key=lambda c: (c["timeline"]["recorded_at"], c["timeline"]["commit_order"], c["case_id"]),
        )
        min_ts = min(c["timeline"]["recorded_at"] for c in group_sorted)
        max_ts = max(c["timeline"]["recorded_at"] for c in group_sorted)
        components.append((max_ts, min_ts, group_sorted[0]["project_id"], group_sorted))
    components.sort(key=lambda item: (item[0], item[1], item[2]))

    if len(components) < 2:
        return [], list(scorable_cases), None, "shared_lineage_collapses_projects"

    best_cut: int | None = None
    best_score: tuple[float, int] | None = None
    total = len(scorable_cases)
    for cut in range(1, len(components)):
        left_max = max(comp[0] for comp in components[:cut])
        right_min = min(comp[1] for comp in components[cut:])
        if parse_utc(left_max) < parse_utc(right_min):
            train_n = sum(len(comp[3]) for comp in components[:cut])
            # Prefer a balanced forward cut near 50-60% train.
            distance = abs((train_n / total) - 0.55)
            candidate_score = (distance, -train_n)
            if best_score is None or candidate_score < best_score:
                best_score = candidate_score
                best_cut = cut

    if best_cut is None:
        return [], list(scorable_cases), None, "no_forward_temporal_boundary"

    train_cases = [c for comp in components[:best_cut] for c in comp[3]]
    eval_cases = [c for comp in components[best_cut:] for c in comp[3]]
    verification = validate_split(train_cases, eval_cases)
    return train_cases, eval_cases, verification, None


def _intervals_overlap(
    a: tuple[date | None, date | None], b: tuple[date | None, date | None]
) -> bool:
    """Half-open [from, to) overlap check matching Exograph CONTRACT.md §4.2."""
    a_start, a_end = a
    b_start, b_end = b
    if a_end is not None and b_start is not None and a_end <= b_start:
        return False
    if b_end is not None and a_start is not None and b_end <= a_start:
        return False
    return True


def extract_candidate_features(pre_correction: dict, candidate: dict) -> dict[str, float]:
    """Compute strictly pre-correction numeric graph features for one candidate."""
    paths = candidate["paths"]
    path_count = len(paths)
    has_path = 1.0 if path_count > 0 else 0.0
    min_hops = min((len(p) for p in paths), default=0)
    inv_min_hops = (1.0 / min_hops) if min_hops > 0 else 0.0
    has_direct_hop = 1.0 if min_hops == 1 else 0.0

    src_paths = 0
    mentions_paths = 0
    served_paths = 0
    direct_src = 0.0
    direct_mentions = 0.0
    direct_served = 0.0
    pure_explicit = 0.0
    line_target_hit = 0.0
    edge_kinds: set[str] = set()

    for path in paths:
        kinds = [hop["edge_kind"] for hop in path]
        edge_kinds.update(kinds)
        if "src" in kinds:
            src_paths += 1
        if "mentions" in kinds:
            mentions_paths += 1
        if "served" in kinds:
            served_paths += 1
        if all(k in ("src", "mentions") for k in kinds):
            pure_explicit = 1.0
        if len(path) == 1:
            k0 = kinds[0]
            if k0 == "src":
                direct_src = 1.0
            elif k0 == "mentions":
                direct_mentions = 1.0
            elif k0 == "served":
                direct_served = 1.0
        if any(hop["to_kind"] == "line" for hop in path):
            line_target_hit = 1.0

    served_only = 1.0 if (path_count > 0 and pure_explicit == 0.0 and served_paths == path_count) else 0.0
    denom = float(path_count) if path_count > 0 else 1.0

    cand_valid = _parse_valid_interval(candidate["valid"], "candidate.valid")
    corr_valid = _parse_valid_interval(pre_correction["correction_meta"]["valid"], "correction_meta.valid")
    overlaps = 1.0 if _intervals_overlap(cand_valid, corr_valid) else 0.0
    shared_doc = 1.0 if candidate["doc_id"] == pre_correction["prior_node"]["doc_id"] else 0.0

    return {
        "has_path": has_path,
        "inv_min_hops": inv_min_hops,
        "has_direct_hop": has_direct_hop,
        "log_path_count": math.log1p(path_count),
        "direct_src": direct_src,
        "direct_mentions": direct_mentions,
        "direct_served": direct_served,
        "pure_explicit_path": pure_explicit,
        "served_only": served_only,
        "line_target_hit": line_target_hit,
        "src_path_ratio": src_paths / denom if path_count else 0.0,
        "mentions_path_ratio": mentions_paths / denom if path_count else 0.0,
        "served_path_ratio": served_paths / denom if path_count else 0.0,
        "distinct_edge_kinds": float(len(edge_kinds)),
        "valid_overlaps_correction": overlaps,
        "shared_doc_with_prior": shared_doc,
    }


def _feature_vector(pre_correction: dict, candidate: dict) -> list[float]:
    feats = extract_candidate_features(pre_correction, candidate)
    return [feats[name] for name in FEATURE_NAMES]


def score_typed_traversal(pre_correction: dict) -> dict[str, float]:
    """Zero-training typed reachability strategy (explicit paths before served before unlinked)."""
    scores: dict[str, float] = {}
    for cand in pre_correction["candidates"]:
        f = extract_candidate_features(pre_correction, cand)
        # Lexicographic rank encoded into a deterministic float score:
        # explicit path > served-only > unlinked; shorter hops first; src > mentions > served.
        if f["pure_explicit_path"] > 0:
            tier = 200.0
        elif f["has_path"] > 0:
            tier = 100.0
        else:
            tier = 0.0
        score = (
            tier
            + 20.0 * f["inv_min_hops"]
            + 4.0 * f["direct_src"]
            + 2.0 * f["direct_mentions"]
            + 1.0 * f["direct_served"]
            + 0.5 * f["log_path_count"]
        )
        scores[cand["candidate_id"]] = round(score, 12)
    return scores


def score_heuristic(pre_correction: dict) -> dict[str, float]:
    """Zero-training hand-crafted heuristic combining typed links, line precision, and validity overlap."""
    scores: dict[str, float] = {}
    for cand in pre_correction["candidates"]:
        f = extract_candidate_features(pre_correction, cand)
        score = (
            3.5 * f["direct_src"]
            + 2.5 * f["direct_mentions"]
            + 2.0 * (f["pure_explicit_path"] * f["inv_min_hops"])
            + 1.5 * f["line_target_hit"]
            + 2.0 * f["valid_overlaps_correction"]
            - 2.5 * (1.0 - f["valid_overlaps_correction"])
            + 0.4 * f["log_path_count"]
            - 1.8 * f["served_only"]
            - 1.5 * (1.0 - f["has_path"])
        )
        scores[cand["candidate_id"]] = round(score, 12)
    return scores


def _sigmoid(z: float) -> float:
    if z >= 0:
        ez = math.exp(-min(z, 60.0))
        return 1.0 / (1.0 + ez)
    ez = math.exp(max(z, -60.0))
    return ez / (1.0 + ez)


class NonNeuralRanker:
    """Deterministic L2-regularized logistic regression trained strictly on train pre_correction."""

    def __init__(self, l2: float = 0.5, lr: float = 0.25, steps: int = 250):
        self.l2 = l2
        self.lr = lr
        self.steps = steps
        self.means: list[float] = []
        self.stds: list[float] = []
        self.weights: list[float] = []
        self.bias: float = 0.0
        self.trained = False
        self.untrained_reason: str | None = None

    def fit(self, train_cases: list[dict]) -> None:
        xs: list[list[float]] = []
        ys: list[float] = []
        for case in train_cases:
            pre = case["pre_correction"]
            out = case["outcomes"]["candidates"]
            for cand in pre["candidates"]:
                verdict = out[cand["candidate_id"]]["verified_verdict"]
                if verdict not in ("revise", "retain"):
                    raise LeakageError("non_neural_ranker training requires exhaustive verified cases")
                xs.append(_feature_vector(pre, cand))
                ys.append(1.0 if verdict == "revise" else 0.0)

        if not xs:
            self.trained = False
            self.untrained_reason = "empty_train_split"
            return
        if len(set(ys)) < 2:
            self.trained = False
            self.untrained_reason = "single_class_train_split"
            return

        n = len(xs)
        dim = len(xs[0])
        means = [sum(row[j] for row in xs) / n for j in range(dim)]
        stds = []
        for j in range(dim):
            var = sum((row[j] - means[j]) ** 2 for row in xs) / n
            s = math.sqrt(var)
            stds.append(s if s > 1e-12 else 1.0)
        x_std = [[(row[j] - means[j]) / stds[j] for j in range(dim)] for row in xs]

        weights = [0.0] * dim
        bias = 0.0
        for _ in range(self.steps):
            grad_w = [0.0] * dim
            grad_b = 0.0
            for row, y in zip(x_std, ys):
                z = bias + sum(w * x for w, x in zip(weights, row))
                err = _sigmoid(z) - y
                grad_b += err
                for j in range(dim):
                    grad_w[j] += err * row[j]
            bias -= self.lr * (grad_b / n)
            for j in range(dim):
                weights[j] -= self.lr * ((grad_w[j] / n) + (self.l2 / n) * weights[j])

        self.means = means
        self.stds = stds
        self.weights = weights
        self.bias = bias
        self.trained = True
        self.untrained_reason = None

    def score_case(self, pre_correction: dict) -> dict[str, float]:
        if not self.trained:
            raise BenchmarkError(f"non_neural_ranker is not trained ({self.untrained_reason})")
        scores: dict[str, float] = {}
        for cand in pre_correction["candidates"]:
            row = _feature_vector(pre_correction, cand)
            z = self.bias + sum(
                w * ((x - m) / s) for w, x, m, s in zip(self.weights, row, self.means, self.stds)
            )
            scores[cand["candidate_id"]] = round(_sigmoid(z), 12)
        return scores


def run_external_scorer(
    command: str, train_cases: list[dict], eval_cases: list[dict], timeout: float = 60.0
) -> list[dict[str, float]]:
    """Invoke an external scorer (e.g., future GNN) with a leak-proof stdin/stdout contract."""
    # Construct strictly sanitized input: eval cases receive ONLY pre_correction.
    payload = {
        "format": SCORER_INPUT_FORMAT,
        "version": 1,
        "train": [
            {
                "case_index": idx,
                "pre_correction": case["pre_correction"],
                "labels": {
                    cid: case["outcomes"]["candidates"][cid]["verified_verdict"]
                    for cid in sorted(case["outcomes"]["candidates"])
                },
            }
            for idx, case in enumerate(train_cases)
        ],
        "eval": [
            {
                "case_index": idx,
                "pre_correction": case["pre_correction"],
            }
            for idx, case in enumerate(eval_cases)
        ],
    }
    argv = shlex.split(command)
    if not argv:
        raise ExternalScorerError("empty external scorer command")
    try:
        proc = subprocess.run(
            argv,
            input=json.dumps(payload, sort_keys=True),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExternalScorerError(f"external scorer failed to launch: {exc}") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:400]
        raise ExternalScorerError(f"external scorer exited {proc.returncode}: {detail}")

    try:
        out = parse_json_unique(proc.stdout)
    except ValueError as exc:
        raise ExternalScorerError(f"external scorer output is not valid JSON: {exc}") from None
    if (
        not isinstance(out, dict)
        or set(out.keys()) != {"format", "version", "scores"}
        or out["format"] != SCORER_OUTPUT_FORMAT
        or type(out["version"]) is not int
        or out["version"] != 1
        or not isinstance(out["scores"], list)
        or len(out["scores"]) != len(eval_cases)
    ):
        raise ExternalScorerError("external scorer output violated exograph-scorer-output-v1 schema")

    by_index: dict[int, dict[str, float]] = {}
    for entry in out["scores"]:
        if not isinstance(entry, dict) or set(entry.keys()) != {"case_index", "candidates"}:
            raise ExternalScorerError("external scorer score entry must have case_index and candidates")
        cidx = entry["case_index"]
        if type(cidx) is not int or not (0 <= cidx < len(eval_cases)) or cidx in by_index:
            raise ExternalScorerError(f"invalid or duplicate external scorer case_index: {cidx!r}")
        expected_cands = {c["candidate_id"] for c in eval_cases[cidx]["pre_correction"]["candidates"]}
        raw_cands = entry["candidates"]
        if not isinstance(raw_cands, dict) or set(raw_cands.keys()) != expected_cands:
            raise ExternalScorerError(f"external scorer candidate keys mismatch for case_index={cidx}")
        parsed_scores: dict[str, float] = {}
        for cid, val in raw_cands.items():
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise ExternalScorerError(f"non-finite external score for {cid} in case_index={cidx}")
            parsed_scores[cid] = float(val)
        by_index[cidx] = parsed_scores
    return [by_index[i] for i in range(len(eval_cases))]


def evaluate_strategy(
    eval_cases: list[dict], per_case_scores: list[dict[str, float]], budget: int
) -> dict:
    """Measure verified revisions found within top-K inspections, misses, recall, and precision."""
    if budget < 1:
        raise BenchmarkError("inspection budget must be at least 1")
    total_revisions = 0
    found_revisions = 0
    total_inspections = 0
    per_case = []

    for case, scores in zip(eval_cases, per_case_scores):
        candidates = case["pre_correction"]["candidates"]
        outcomes = case["outcomes"]["candidates"]
        ranked = sorted(
            (c["candidate_id"] for c in candidates),
            key=lambda cid: (-scores[cid], cid),
        )
        inspected = ranked[:budget]
        inspected_set = set(inspected)
        true_revisions = sorted(
            cid for cid in ranked if outcomes[cid]["verified_verdict"] == "revise"
        )
        found = [cid for cid in true_revisions if cid in inspected_set]
        misses = [cid for cid in true_revisions if cid not in inspected_set]
        total_revisions += len(true_revisions)
        found_revisions += len(found)
        total_inspections += len(inspected)
        per_case.append(
            {
                "case_id": case["case_id"],
                "candidate_count": len(ranked),
                "inspected_top_k": inspected,
                "verified_revisions_total": len(true_revisions),
                "verified_revisions_found": len(found),
                "misses": len(misses),
            }
        )

    misses_total = total_revisions - found_revisions
    recall = round(found_revisions / total_revisions, 6) if total_revisions > 0 else None
    precision = round(found_revisions / total_inspections, 6) if total_inspections > 0 else None
    return {
        "status": "evaluated",
        "budget": budget,
        "scorable_eval_cases": len(eval_cases),
        "total_inspections_used": total_inspections,
        "total_verified_revisions": total_revisions,
        "verified_revisions_found_at_k": found_revisions,
        "misses_at_k": misses_total,
        "recall_at_k": recall,
        "precision_at_k": precision,
        "per_case": per_case,
    }


def summarize_coverage(all_cases: list[dict]) -> dict:
    """Summarize review coverage across ALL exported cases (preserving missing/uncertain/disputed)."""
    totals = {
        "total_candidates": 0,
        "verified_revise": 0,
        "verified_retain": 0,
        "unverified_single_reviewer": 0,
        "uncertain": 0,
        "disputed": 0,
        "missing": 0,
    }
    for case in all_cases:
        cov = case["outcomes"]["coverage"]
        totals["total_candidates"] += cov["total_candidates"]
        totals["verified_revise"] += cov["verified_revise_candidates"]
        totals["verified_retain"] += cov["verified_retain_candidates"]
        totals["unverified_single_reviewer"] += cov["unverified_single_reviewer_candidates"]
        totals["uncertain"] += cov["uncertain_candidates"]
        totals["disputed"] += cov["disputed_candidates"]
        totals["missing"] += cov["missing_candidates"]
    denom = totals["total_candidates"]
    reviewed = denom - totals["missing"]
    verified = totals["verified_revise"] + totals["verified_retain"]
    return {
        **totals,
        "reviewed_fraction": round(reviewed / denom, 6) if denom else None,
        "independently_verified_fraction": round(verified / denom, 6) if denom else None,
        "missing_fraction": round(totals["missing"] / denom, 6) if denom else None,
    }


def assess_sufficiency(
    all_cases: list[dict],
    eval_cases: list[dict],
    split_reason: str | None,
    *,
    synthetic_fixture: bool = False,
) -> dict:
    reasons = []
    all_projects = {c["project_id"] for c in all_cases}
    eval_projects = {c["project_id"] for c in eval_cases}
    eval_verified_revisions = sum(
        c["outcomes"]["coverage"]["verified_revise_candidates"] for c in eval_cases
    )
    if len(all_projects) < 2:
        reasons.append("single_project")
    elif len(eval_projects) < MIN_SUFFICIENT_EVAL_PROJECTS:
        reasons.append("single_eval_project")
    if split_reason is not None and split_reason not in reasons:
        reasons.append(split_reason)
    if len(eval_cases) < MIN_SUFFICIENT_EVAL_CASES:
        reasons.append("small_eval_case_count")
    if eval_verified_revisions < MIN_SUFFICIENT_VERIFIED_REVISIONS:
        reasons.append("small_verified_revision_count")
    if synthetic_fixture:
        reasons.append("constructed_synthetic_data")

    sufficient = len(reasons) == 0
    return {
        "sufficient": sufficient,
        "label": "sufficient" if sufficient else "insufficient",
        "reasons": reasons,
        "thresholds": {
            "min_eval_cases": MIN_SUFFICIENT_EVAL_CASES,
            "min_eval_projects": MIN_SUFFICIENT_EVAL_PROJECTS,
            "min_verified_revisions": MIN_SUFFICIENT_VERIFIED_REVISIONS,
        },
        "disclaimer": (
            "Constructed or small-sample replay results validate measurement and leakage controls "
            "and do not imply real-world decision-review gains."
        ),
    }


def run_benchmark(
    bundles: list[dict],
    *,
    budget: int = 3,
    explicit_split: dict[str, list[str]] | None = None,
    external_scorers: dict[str, str] | None = None,
    synthetic_fixture: bool = False,
) -> dict:
    """Validate bundles, split without leakage, and compare strategies under a fixed budget."""
    if not bundles:
        raise BenchmarkError("at least one replay bundle is required")
    all_cases: list[dict] = []
    seen_case_ids: set[str] = set()
    for bundle in bundles:
        validated = validate_replay_bundle(bundle)
        for case in validated["cases"]:
            if case["case_id"] in seen_case_ids:
                raise LeakageError(f"duplicate case_id across input bundles: {case['case_id']}")
            seen_case_ids.add(case["case_id"])
            all_cases.append(case)

    all_cases.sort(
        key=lambda c: (c["timeline"]["recorded_at"], c["timeline"]["commit_order"], c["case_id"])
    )

    scorable: list[dict] = []
    exclusions: list[dict] = []
    for case in all_cases:
        reasons = case_exclusion_reasons(case)
        if reasons:
            exclusions.append({"case_id": case["case_id"], "reasons": reasons})
        else:
            scorable.append(case)

    split_verification: dict | None
    split_reason: str | None
    if explicit_split is not None:
        by_id = {c["case_id"]: c for c in scorable}
        train_ids = explicit_split.get("train", [])
        eval_ids = explicit_split.get("eval", [])
        if any(cid not in by_id for cid in train_ids) or any(cid not in by_id for cid in eval_ids):
            raise LeakageError("explicit split references an excluded or unknown case_id")
        train_cases = [by_id[cid] for cid in train_ids]
        eval_cases = [by_id[cid] for cid in eval_ids]
        split_verification = validate_split(train_cases, eval_cases)
        split_reason = None
    else:
        train_cases, eval_cases, split_verification, split_reason = split_forward_disjoint(scorable)

    strategies: dict[str, dict] = {}
    if eval_cases:
        strategies["typed_traversal"] = evaluate_strategy(
            eval_cases,
            [score_typed_traversal(c["pre_correction"]) for c in eval_cases],
            budget,
        )
        strategies["heuristic"] = evaluate_strategy(
            eval_cases,
            [score_heuristic(c["pre_correction"]) for c in eval_cases],
            budget,
        )
    else:
        for name in ("typed_traversal", "heuristic"):
            strategies[name] = {
                "status": "not_evaluated",
                "reason": split_reason or "no_eval_cases",
                "budget": budget,
            }

    ranker = NonNeuralRanker()
    if split_verification is not None:
        ranker.fit(train_cases)
        if ranker.trained:
            strategies["non_neural_ranker"] = evaluate_strategy(
                eval_cases,
                [ranker.score_case(c["pre_correction"]) for c in eval_cases],
                budget,
            )
            strategies["non_neural_ranker"]["feature_weights"] = {
                name: round(w, 6) for name, w in zip(FEATURE_NAMES, ranker.weights)
            }
        else:
            strategies["non_neural_ranker"] = {
                "status": "untrained",
                "reason": ranker.untrained_reason,
                "budget": budget,
            }
    else:
        strategies["non_neural_ranker"] = {
            "status": "untrained_insufficient_split",
            "reason": split_reason or "no_valid_disjoint_split",
            "budget": budget,
        }

    for name, cmd in sorted((external_scorers or {}).items()):
        if not eval_cases:
            strategies[name] = {
                "status": "not_evaluated",
                "reason": split_reason or "no_eval_cases",
                "budget": budget,
            }
            continue
        if split_verification is None:
            strategies[name] = {
                "status": "untrained_insufficient_split",
                "reason": split_reason or "no_valid_disjoint_split",
                "budget": budget,
            }
            continue
        ext_scores = run_external_scorer(cmd, train_cases, eval_cases)
        strategies[name] = evaluate_strategy(eval_cases, ext_scores, budget)

    sufficiency = assess_sufficiency(
        all_cases,
        eval_cases,
        split_reason,
        synthetic_fixture=synthetic_fixture,
    )

    return {
        "format": "exograph-replay-benchmark-v1",
        "version": 1,
        "budget": budget,
        "dataset": {
            "total_exported_cases": len(all_cases),
            "scorable_cases": len(scorable),
            "excluded_cases": len(exclusions),
            "distinct_projects": len({c["project_id"] for c in all_cases}),
            "distinct_source_lineages": len({c["source_lineage_id"] for c in all_cases}),
        },
        "split": split_verification
        if split_verification is not None
        else {
            "forward_in_time": False,
            "disjoint_projects": False,
            "disjoint_source_lineage": False,
            "status": "insufficient_for_split",
            "reason": split_reason,
            "train_cases": 0,
            "eval_cases": len(eval_cases),
        },
        "review_coverage": summarize_coverage(all_cases),
        "exclusions": exclusions,
        "sample_sufficiency": sufficiency,
        "strategies": strategies,
    }


def _parse_external_arg(raw: str) -> tuple[str, str]:
    if "=" not in raw:
        raise BenchmarkError("--external-scorer must have form NAME=COMMAND")
    name, cmd = raw.split("=", 1)
    name = name.strip()
    cmd = cmd.strip()
    if not name or not cmd or name in ("typed_traversal", "heuristic", "non_neural_ranker"):
        raise BenchmarkError(f"invalid external scorer name or command: {raw!r}")
    return name, cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        required=True,
        help="Path to an exported exograph-replay-v1 JSON bundle (repeatable for multi-project studies)",
    )
    parser.add_argument("--budget", type=int, default=3, help="Inspection budget K per case (default: 3)")
    parser.add_argument(
        "--split-file",
        type=Path,
        help="Optional explicit JSON {'train': [...], 'eval': [...]} split to validate",
    )
    parser.add_argument(
        "--external-scorer",
        action="append",
        default=[],
        help="Pluggable scorer command in NAME=COMMAND form (receives exograph-scorer-input-v1 on stdin)",
    )
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="Mark input as constructed synthetic fixture data in sufficiency reporting",
    )
    parser.add_argument("--out", type=Path, help="Optional path to write canonical JSON report")
    args = parser.parse_args(argv)

    try:
        bundles = [
            parse_json_unique(path.read_text(encoding="utf-8"))
            for path in args.input
        ]
        explicit_split = None
        if args.split_file is not None:
            explicit_split = parse_json_unique(args.split_file.read_text(encoding="utf-8"))
        external = dict(_parse_external_arg(spec) for spec in args.external_scorer)
        report = run_benchmark(
            bundles,
            budget=args.budget,
            explicit_split=explicit_split,
            external_scorers=external,
            synthetic_fixture=args.synthetic,
        )
        rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
        return 0
    except (OSError, ValueError, BenchmarkError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
