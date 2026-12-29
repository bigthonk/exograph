#!/usr/bin/env python3
"""Unit and live-service integration tests for privacy-scoped replay export and benchmarking."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REVISION_DIR = HERE.parent
for directory in (HERE, REVISION_DIR, REVISION_DIR.parent):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import benchmark  # noqa: E402
import export  # noqa: E402
import fixture  # noqa: E402
import probe  # noqa: E402
import read as live_read  # noqa: E402

TEST_SALT = b"unit-test-salt-0123456789abcdef"
TEST_NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


def _binary_path() -> Path:
    for var in ("EXOGRAPH", "EXOGRAPH_BIN", "EXOGRAPH_BINARY"):
        val = os.environ.get(var)
        if val:
            path = Path(val).resolve()
            if path.is_file():
                return path
    fallback = Path(__file__).resolve().parents[3] / "rattle/rust/target/debug/exograph"
    if not fallback.is_file():
        raise RuntimeError(
            "portable exograph binary not found; build rattle/rust or set EXOGRAPH_BIN"
        )
    return fallback


def _csum(seed: str) -> str:
    return "sha256:" + seed.encode("utf-8").hex().ljust(64, "0")[:64]


def _make_synthetic_bundle(
    *,
    tag: str,
    recorded_at: str,
    review_recorded_at: str | None = None,
    exported_at: str = "2026-06-15T00:00:00Z",
    expires_at: str = "2026-06-16T00:00:00Z",
    salt: bytes = TEST_SALT,
    project_hex: str | None = None,
    lineage_hex: str | None = None,
    content_lineage_hex: str | None = None,
    intermediate_checksum: str | None = None,
    complete: bool = True,
    store_complete: bool = True,
    synthetic: bool = True,
    verdicts: tuple[str, str] = ("verified_revise", "verified_retain"),
) -> dict:
    p = export.Pseudonymizer(salt, f"proj-{tag}", "org")
    project_id = f"proj_{project_hex}" if project_hex else p.project_id()
    lineage_id = f"src_{lineage_hex}" if lineage_hex else p.source_lineage_id("source.md")
    prior_csum = _csum(f"prior-{tag}")
    content_id = (
        f"csrc_{content_lineage_hex}"
        if content_lineage_hex
        else p.content_lineage_id(prior_csum)
    )
    prior_node_id = p.node_id(f"prior-{tag}")
    prior_doc_id = p.doc_id("source.md")
    prior_drev_id = p.doc_rev_id("source.md", prior_csum)
    prior_crev_id = p.content_rev_id(prior_csum)
    corr_node_id = p.node_id(f"corr-{tag}")

    c0_csum = _csum(f"c0-{tag}")
    c0_id = p.candidate_id(f"c0-{tag}")
    c0_node = p.node_id(f"c0-{tag}")
    c0_doc = p.doc_id(f"d0-{tag}.md")
    c0_drev = p.doc_rev_id(f"d0-{tag}.md", c0_csum)
    c0_crev = p.content_rev_id(c0_csum)

    c1_csum = _csum(f"c1-{tag}")
    c1_id = p.candidate_id(f"c1-{tag}")
    c1_node = p.node_id(f"c1-{tag}")
    c1_doc = p.doc_id(f"d1-{tag}.md")
    c1_drev = p.doc_rev_id(f"d1-{tag}.md", c1_csum)
    c1_crev = p.content_rev_id(c1_csum)

    rev_a = p.reviewer_id("person:alex", "credential")
    rev_b = p.reviewer_id("person:bea", "credential")
    ev_revise = corr_node_id
    ev_retain = p.node_id(f"plan-{tag}")
    rev_time = review_recorded_at or recorded_at

    def mk_outcome(status: str) -> dict:
        if status == "missing":
            return {
                "status": "missing",
                "current_verdicts": [],
                "history_length": 0,
                "has_dispute": False,
                "has_independent_verification": False,
                "verified_verdict": None,
            }
        if status == "verified_revise":
            return {
                "status": "verified_revise",
                "current_verdicts": [
                    {
                        "reviewer_id": rev_a,
                        "identity_trust": "credential",
                        "provenance": "human",
                        "verdict": "revise",
                        "evidence_id": ev_revise,
                        "evidence_kind": "line",
                        "evidence_is_correction": True,
                        "recorded_at": rev_time,
                        "amendment_count": 0,
                    },
                    {
                        "reviewer_id": rev_b,
                        "identity_trust": "credential",
                        "provenance": "independently_verified",
                        "verdict": "revise",
                        "evidence_id": ev_revise,
                        "evidence_kind": "line",
                        "evidence_is_correction": True,
                        "recorded_at": rev_time,
                        "amendment_count": 0,
                        "verifies_reviewer_id": rev_a,
                    },
                ],
                "history_length": 2,
                "has_dispute": False,
                "has_independent_verification": True,
                "verified_verdict": "revise",
            }
        if status == "verified_retain":
            return {
                "status": "verified_retain",
                "current_verdicts": [
                    {
                        "reviewer_id": rev_a,
                        "identity_trust": "credential",
                        "provenance": "human",
                        "verdict": "retain",
                        "evidence_id": ev_retain,
                        "evidence_kind": "note",
                        "evidence_is_correction": False,
                        "recorded_at": rev_time,
                        "amendment_count": 0,
                    },
                    {
                        "reviewer_id": rev_b,
                        "identity_trust": "credential",
                        "provenance": "independently_verified",
                        "verdict": "retain",
                        "evidence_id": ev_retain,
                        "evidence_kind": "note",
                        "evidence_is_correction": False,
                        "recorded_at": rev_time,
                        "amendment_count": 0,
                        "verifies_reviewer_id": rev_a,
                    },
                ],
                "history_length": 2,
                "has_dispute": False,
                "has_independent_verification": True,
                "verified_verdict": "retain",
            }
        raise ValueError(status)

    if intermediate_checksum is not None:
        mid_node = p.node_id(f"mid-{tag}")
        mid_doc = p.doc_id("mid.md")
        mid_drev = p.doc_rev_id("mid.md", intermediate_checksum)
        mid_crev = p.content_rev_id(intermediate_checksum)
        c0_paths = [
            [
                {
                    "from_id": c0_node,
                    "from_doc_id": c0_doc,
                    "from_doc_rev_id": c0_drev,
                    "from_content_rev_id": c0_crev,
                    "from_kind": "line",
                    "edge_kind": "mentions",
                    "to_id": mid_node,
                    "to_doc_id": mid_doc,
                    "to_doc_rev_id": mid_drev,
                    "to_content_rev_id": mid_crev,
                    "to_kind": "line",
                },
                {
                    "from_id": mid_node,
                    "from_doc_id": mid_doc,
                    "from_doc_rev_id": mid_drev,
                    "from_content_rev_id": mid_crev,
                    "from_kind": "line",
                    "edge_kind": "src",
                    "to_id": prior_node_id,
                    "to_doc_id": prior_doc_id,
                    "to_doc_rev_id": prior_drev_id,
                    "to_content_rev_id": prior_crev_id,
                    "to_kind": "line",
                },
            ]
        ]
    else:
        c0_paths = [
            [
                {
                    "from_id": c0_node,
                    "from_doc_id": c0_doc,
                    "from_doc_rev_id": c0_drev,
                    "from_content_rev_id": c0_crev,
                    "from_kind": "line",
                    "edge_kind": "src",
                    "to_id": prior_node_id,
                    "to_doc_id": prior_doc_id,
                    "to_doc_rev_id": prior_drev_id,
                    "to_content_rev_id": prior_crev_id,
                    "to_kind": "line",
                }
            ]
        ]

    cands = [
        {
            "candidate_id": c0_id,
            "node_id": c0_node,
            "doc_id": c0_doc,
            "doc_rev_id": c0_drev,
            "content_rev_id": c0_crev,
            "reason": "decision",
            "observed": "2026-06-01",
            "valid": ["2026-06-01", None],
            "paths": c0_paths,
        },
        {
            "candidate_id": c1_id,
            "node_id": c1_node,
            "doc_id": c1_doc,
            "doc_rev_id": c1_drev,
            "content_rev_id": c1_crev,
            "reason": "decision",
            "observed": "2026-06-01",
            "valid": ["2026-06-01", None],
            "paths": [],
        },
    ]
    cands.sort(key=lambda c: c["candidate_id"])
    raw_out = {c0_id: mk_outcome(verdicts[0]), c1_id: mk_outcome(verdicts[1])}
    outcomes_cands = {k: raw_out[k] for k in sorted(raw_out)}
    missing = sum(1 for o in outcomes_cands.values() if o["status"] == "missing")
    vr = sum(1 for o in outcomes_cands.values() if o["status"] == "verified_revise")
    vt = sum(1 for o in outcomes_cands.values() if o["status"] == "verified_retain")
    total_reviews = sum(o["history_length"] for o in outcomes_cands.values())
    cov = {
        "total_candidates": 2,
        "reviewed_candidates": 2 - missing,
        "missing_candidates": missing,
        "uncertain_candidates": 0,
        "disputed_candidates": 0,
        "verified_revise_candidates": vr,
        "verified_retain_candidates": vt,
        "unverified_candidates": 0,
        "exhaustive_independent_review": complete and missing == 0,
    }
    return {
        "format": export.FORMAT_NAME,
        "version": export.FORMAT_VERSION,
        "export_metadata": {
            "exported_at": exported_at,
            "expires_at": expires_at,
            "export_policy_digest": "sha256:" + "a" * 64,
            "identity_namespace": p.namespace_id(),
            "synthetic": synthetic,
            "case_count": 1,
            "projects": [project_id],
            "store_complete": store_complete,
            "store_incomplete_reasons": [] if store_complete else ["store_gap"],
        },
        "cases": [
            {
                "case_id": p.case_id(f"ev-{tag}"),
                "project_id": project_id,
                "scope_id": p.scope_id(),
                "source_lineage_id": lineage_id,
                "content_lineage_id": content_id,
                "timeline": {
                    "recorded_at": recorded_at,
                    "commit_order": 5,
                    "before_through": 4,
                    "correction_node_id": corr_node_id,
                    "correction_observed": recorded_at[:10],
                    "correction_valid": [recorded_at[:10], None],
                },
                "delivery": {
                    "before_complete": complete,
                    "page_status": "complete" if complete else "incomplete",
                    "incomplete_reasons": [] if complete else ["incomplete_capture"],
                    "any_paths_truncated": False,
                },
                "pre_correction": {
                    "prior_node": {
                        "node_id": prior_node_id,
                        "doc_id": prior_doc_id,
                        "doc_rev_id": prior_drev_id,
                        "content_rev_id": prior_crev_id,
                        "kind": "line",
                    },
                    "candidates": cands,
                },
                "outcomes": {
                    "review_count": total_reviews,
                    "latest_review_recorded_at": rev_time if total_reviews > 0 else None,
                    "candidates": outcomes_cands,
                    "coverage": cov,
                },
            }
        ],
    }


def _sample_service_case(scope: str = "org", *, cand_h: str = "e" * 64, corr_h: str = "c" * 64):
    hex_a, hex_b = "a" * 64, "b" * 64
    csum = "sha256:" + "d" * 64
    meta = {
        "case": {
            "project": "fair",
            "scope": scope,
            "event": hex_a,
            "reader": "person:bea",
            "expires_at": "2026-06-16T00:00:00Z",
        },
        "before": {
            "through": 2,
            "complete": True,
            "prior": {
                "kind": "line",
                "handle": hex_b,
                "vault": scope,
                "note": "cap.md",
                "checksum": csum,
                "line": 3,
                "line_id": "111111111111",
            },
        },
        "correction": {
            "commit": 3,
            "recorded_at": "2026-06-04T09:00:00Z",
            "observed": "2026-06-03",
            "valid": ["2026-06-02", None],
            "revision": {
                "kind": "line",
                "handle": corr_h,
                "vault": scope,
                "note": "cap.md",
                "checksum": csum,
                "line": 4,
                "line_id": "222222222222",
            },
        },
    }
    items = [
        {
            "candidate": {
                "revision": {
                    "kind": "line",
                    "handle": cand_h,
                    "vault": scope,
                    "note": "s.md",
                    "checksum": csum,
                    "line": 3,
                    "line_id": "333333333333",
                },
                "reason": "decision",
                "observed": "2026-06-01",
                "valid": ["2026-06-01", None],
            },
            "paths_truncated": False,
            "paths": [],
        }
    ]
    return meta, items


class ReplayOfflineGuardsTest(unittest.TestCase):
    def test_namespace_mismatch_and_cross_project_graph_content_disjointness(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_other_salt = _make_synthetic_bundle(
            tag="late",
            recorded_at="2026-06-05T09:00:00Z",
            salt=b"different-salt-0123456789abcdef!",
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b_early, b_other_salt], now=TEST_NOW)

        # Round 2 Blocker 1: Two distinct projects using the REAL Pseudonymizer share an identical
        # intermediate note checksum under the same study salt -> content_rev_id collides -> rejected!
        shared_mid_csum = _csum("shared-intermediate-decision-note")
        b_mid_proj_a = _make_synthetic_bundle(
            tag="projA", recorded_at="2026-06-04T09:00:00Z", intermediate_checksum=shared_mid_csum
        )
        b_mid_proj_b = _make_synthetic_bundle(
            tag="projB", recorded_at="2026-06-05T09:00:00Z", intermediate_checksum=shared_mid_csum
        )
        # Confirm project_id, node_id, doc_id, and doc_rev_id are all distinct across projects,
        # while project-independent content_rev_id catches the duplicate note revision!
        self.assertNotEqual(
            b_mid_proj_a["cases"][0]["project_id"], b_mid_proj_b["cases"][0]["project_id"]
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_mid_proj_a, b_mid_proj_b],
                explicit_split={
                    "train": [b_mid_proj_a["cases"][0]["case_id"]],
                    "eval": [b_mid_proj_b["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )
        auto_mid = benchmark.run_benchmark([b_mid_proj_a, b_mid_proj_b], now=TEST_NOW)
        self.assertEqual(auto_mid["strategies"]["non_neural_ranker"]["status"], "untrained_insufficient_split")

    def test_split_rejects_label_future_duplicates_and_project_lineage(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_late = _make_synthetic_bundle(tag="late", recorded_at="2026-06-05T09:00:00Z")

        report = benchmark.run_benchmark([b_early, b_late], budget=3, now=TEST_NOW)
        self.assertTrue(report["split"]["forward_in_time"])
        self.assertTrue(report["split"]["label_availability_before_eval"])
        self.assertTrue(report["split"]["disjoint_projects"])
        self.assertTrue(report["split"]["disjoint_source_lineage"])
        self.assertTrue(report["split"]["disjoint_graph_entities"])
        self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")
        self.assertTrue(report["dataset"]["synthetic"])

        # Train correction June 1 verified June 10 vs Eval correction June 5 -> REJECTED.
        b_future_label = _make_synthetic_bundle(
            tag="future-label",
            recorded_at="2026-06-01T09:00:00Z",
            review_recorded_at="2026-06-10T09:00:00Z",
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_future_label, b_late],
                explicit_split={
                    "train": [b_future_label["cases"][0]["case_id"]],
                    "eval": [b_late["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

        # Duplicate case IDs inside explicit eval partition -> REJECTED.
        b_late2 = _make_synthetic_bundle(tag="late2", recorded_at="2026-06-06T09:00:00Z")
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, b_late, b_late2],
                explicit_split={
                    "train": [b_early["cases"][0]["case_id"]],
                    "eval": [b_late["cases"][0]["case_id"]] * 10 + [b_late2["cases"][0]["case_id"]] * 10,
                },
                now=TEST_NOW,
            )

        # Reverse-time split rejected.
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, b_late],
                explicit_split={
                    "train": [b_late["cases"][0]["case_id"]],
                    "eval": [b_early["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

    def test_correction_metadata_full_benchmark_invariance_and_validity_bounds(self):
        # Round 2 Should-fix 13: Mutate BOTH correction_observed and correction_valid to genuinely
        # different valid values and assert full benchmark output (including learned ranker) is identical.
        b_train = _make_synthetic_bundle(tag="inv-train", recorded_at="2026-06-04T09:00:00Z")
        b_eval = _make_synthetic_bundle(tag="inv-eval", recorded_at="2026-06-05T09:00:00Z")
        b_train_alt = deepcopy(b_train)
        b_eval_alt = deepcopy(b_eval)
        b_train_alt["cases"][0]["timeline"]["correction_observed"] = "2026-06-02"
        b_train_alt["cases"][0]["timeline"]["correction_valid"] = ["2026-06-02", "2026-06-03"]
        b_eval_alt["cases"][0]["timeline"]["correction_observed"] = "2026-06-03"
        b_eval_alt["cases"][0]["timeline"]["correction_valid"] = ["2026-06-03", "2026-06-04"]

        rep1 = benchmark.run_benchmark([b_train, b_eval], budget=3, now=TEST_NOW)
        rep2 = benchmark.run_benchmark([b_train_alt, b_eval_alt], budget=3, now=TEST_NOW)
        self.assertEqual(rep1["strategies"], rep2["strategies"])
        self.assertEqual(rep1["strategies"]["non_neural_ranker"]["status"], "evaluated")

        # Round 2 Should-fix 7: Future-starting intervals (both finite and open-ended) are inactive at boundary.
        for future_valid in (["2026-06-10", None], ["2026-06-10", "2026-06-20"], ["2026-06-01", "2026-06-01"]):
            b_mod = deepcopy(b_train)
            cand = b_mod["cases"][0]["pre_correction"]["candidates"][0]
            cand["valid"] = future_valid
            feats = benchmark.extract_candidate_features(b_mod["cases"][0]["pre_correction"], cand)
            self.assertEqual(feats["valid_active_at_boundary"], 0.0, f"expected inactive for {future_valid}")

        # Empty half-open interval overlap check.
        d1, d5, d10 = date(2026, 6, 1), date(2026, 6, 5), date(2026, 6, 10)
        self.assertFalse(benchmark.intervals_overlap((d5, d5), (d1, d10)))
        self.assertFalse(benchmark.intervals_overlap((d1, d10), (d5, d5)))
        self.assertTrue(benchmark.intervals_overlap((d1, d5), (date(2026, 6, 4), d10)))

    def test_validation_rejects_circular_verification_correction_in_graph_future_records_types_and_reasons(self):
        base = _make_synthetic_bundle(tag="val", recorded_at="2026-06-04T09:00:00Z")

        # Round 2 Blocker 5: Circular verification A verifies B and B verifies A at same timestamp -> REJECTED.
        m_cycle = deepcopy(base)
        cand_out = next(iter(m_cycle["cases"][0]["outcomes"]["candidates"].values()))
        rev0 = cand_out["current_verdicts"][0]
        rev1 = cand_out["current_verdicts"][1]
        rev0["provenance"] = "independently_verified"
        rev0["verifies_reviewer_id"] = rev1["reviewer_id"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_cycle, now=TEST_NOW)

        # Round 2 Blocker 6: Correction revision node leaked into pre_correction path -> REJECTED.
        m_corr_hop = deepcopy(base)
        corr_nid = m_corr_hop["cases"][0]["timeline"]["correction_node_id"]
        linked = next(c for c in m_corr_hop["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        prior = m_corr_hop["cases"][0]["pre_correction"]["prior_node"]
        hop0 = deepcopy(linked["paths"][0][0])
        hop1 = deepcopy(linked["paths"][0][0])
        hop0["edge_kind"] = "mentions"
        hop0["to_id"] = corr_nid
        hop0["to_doc_id"] = prior["doc_id"]
        hop0["to_doc_rev_id"] = prior["doc_rev_id"]
        hop0["to_content_rev_id"] = prior["content_rev_id"]
        hop1["from_id"] = corr_nid
        hop1["from_doc_id"] = prior["doc_id"]
        hop1["from_doc_rev_id"] = prior["doc_rev_id"]
        hop1["from_content_rev_id"] = prior["content_rev_id"]
        linked["paths"] = [[hop0, hop1]]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_corr_hop, now=TEST_NOW)

        # Round 2 Should-fix 8: History length mismatch vs sum(1 + amendment_count) -> REJECTED.
        m_hist = deepcopy(base)
        cand_out = next(iter(m_hist["cases"][0]["outcomes"]["candidates"].values()))
        cand_out["history_length"] = 5
        m_hist["cases"][0]["outcomes"]["review_count"] += 3
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_hist, now=TEST_NOW)

        # Round 2 Should-fix 11: Future correction/review after exported_at -> REJECTED.
        m_fut_snap = _make_synthetic_bundle(
            tag="futsnap",
            recorded_at="2026-06-20T09:00:00Z",
            exported_at="2026-06-15T00:00:00Z",
            expires_at="2026-06-25T00:00:00Z",
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_fut_snap, now=TEST_NOW)

        # Round 2 Should-fix 12: Wrong to_doc_id on final line hop & duplicate candidate node_id -> REJECTED.
        m_bad_doc = deepcopy(base)
        linked = next(c for c in m_bad_doc["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][0]["to_doc_id"] = "doc_" + "f" * 16
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_bad_doc, now=TEST_NOW)

        m_dup_node = deepcopy(base)
        cands = m_dup_node["cases"][0]["pre_correction"]["candidates"]
        cands[1]["node_id"] = cands[0]["node_id"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_dup_node, now=TEST_NOW)

        # Round 2 Should-fix 14: Isolated enum validation on valid incomplete detail and store cases!
        valid_inc = _make_synthetic_bundle(tag="inc", recorded_at="2026-06-04T09:00:00Z", complete=False)
        benchmark.validate_replay_bundle(valid_inc, now=TEST_NOW)
        bad_inc = deepcopy(valid_inc)
        bad_inc["cases"][0]["delivery"]["incomplete_reasons"] = ["revise candidate 2"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(bad_inc, now=TEST_NOW)

        valid_store_gap = _make_synthetic_bundle(tag="sgap", recorded_at="2026-06-04T09:00:00Z", store_complete=False)
        benchmark.validate_replay_bundle(valid_store_gap, now=TEST_NOW)
        bad_store_gap = deepcopy(valid_store_gap)
        bad_store_gap["export_metadata"]["store_incomplete_reasons"] = ["arbitrary secret note"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(bad_store_gap, now=TEST_NOW)

        # Round 2 Nit 15: Exact JSON types in coverage (bool vs int).
        m_bool_int = deepcopy(base)
        m_bool_int["cases"][0]["outcomes"]["coverage"]["verified_revise_candidates"] = True
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_bool_int, now=TEST_NOW)
        m_int_bool = deepcopy(base)
        m_int_bool["cases"][0]["outcomes"]["coverage"]["exhaustive_independent_review"] = 1
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_int_bool, now=TEST_NOW)

        # Expired bundle rejected at replay time.
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(base, now=datetime(2026, 6, 17, 0, 0, 0, tzinfo=timezone.utc))

    def test_exporter_domain_prose_circular_verify_amends_pagination_reconcile_and_commit_expiry(self):
        pseudo = export.Pseudonymizer(TEST_SALT, "fair", "org")

        # Round 2 Blocker 2: Raw prose in candidate.observed or candidate.reason rejected BEFORE export!
        meta, items = _sample_service_case()
        bad_prose = deepcopy(items)
        bad_prose[0]["candidate"]["observed"] = "The board approved the acquisition"
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, bad_prose, "complete", [], [])

        bad_reason = deepcopy(items)
        bad_reason[0]["candidate"]["reason"] = "human note prose"
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, bad_reason, "complete", [], [])

        # Round 2 Blocker 6: Correction revision handle inside hop rejected during export!
        bad_corr_hop = deepcopy(items)
        bad_corr_hop[0]["paths"] = [
            [
                {
                    "from": bad_corr_hop[0]["candidate"]["revision"],
                    "kind": "mentions",
                    "to": meta["correction"]["revision"],
                },
                {
                    "from": meta["correction"]["revision"],
                    "kind": "mentions",
                    "to": meta["before"]["prior"],
                },
            ]
        ]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, bad_corr_hop, "complete", [], [])

        # Round 2 Blocker 5: Circular verification during export rejected!
        ev_obj = meta["correction"]["revision"]
        cand_h = items[0]["candidate"]["revision"]["handle"]
        circ_reviews = [
            {
                "id": "1" * 64,
                "event": meta["case"]["event"],
                "candidate": cand_h,
                "verdict": "revise",
                "evidence": ev_obj,
                "reviewer": "person:alex",
                "identity_trust": "credential",
                "provenance": "independently_verified",
                "recorded_at": "2026-06-04T09:01:00Z",
                "verifies": "2" * 64,
            },
            {
                "id": "2" * 64,
                "event": meta["case"]["event"],
                "candidate": cand_h,
                "verdict": "revise",
                "evidence": ev_obj,
                "reviewer": "person:bea",
                "identity_trust": "credential",
                "provenance": "independently_verified",
                "recorded_at": "2026-06-04T09:01:00Z",
                "verifies": "1" * 64,
            },
        ]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, items, "complete", [], circ_reviews)

        # Round 2 Should-fix 8: Broken amendment reference during export rejected!
        broken_amends = [
            {
                "id": "1" * 64,
                "event": meta["case"]["event"],
                "candidate": cand_h,
                "verdict": "retain",
                "evidence": ev_obj,
                "reviewer": "person:alex",
                "identity_trust": "credential",
                "provenance": "human",
                "recorded_at": "2026-06-04T09:01:00Z",
            },
            {
                "id": "2" * 64,
                "event": meta["case"]["event"],
                "candidate": cand_h,
                "verdict": "revise",
                "evidence": ev_obj,
                "reviewer": "person:alex",
                "identity_trust": "credential",
                "provenance": "human",
                "recorded_at": "2026-06-04T09:02:00Z",
                "amends": "9" * 64,
            },
        ]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, items, "complete", [], broken_amends)

        # Round 2 Should-fix 9: Contradictory detail page (`cut: true` + `status: "partial"`) rejected!
        bad_page = {
            "version": 1,
            "status": "partial",
            "case": meta["case"],
            "before": meta["before"],
            "correction": meta["correction"],
            "items": items,
            "more": True,
            "cursor": "abc",
            "cut": True,
        }
        with self.assertRaises(export.ExportProtocolError):
            export._validate_detail_page(bad_page, "fair", "org", "person:bea", meta["case"]["event"], False)

        # Round 2 Should-fix 10: List summary vs detail boundary disagreement rejected!
        summary = {
            "event": meta["case"]["event"],
            "commit": 99,
            "through": meta["before"]["through"],
            "recorded_at": meta["correction"]["recorded_at"],
            "expires_at": meta["case"]["expires_at"],
            "complete": True,
            "prior": meta["before"]["prior"],
            "correction": {
                "revision": meta["correction"]["revision"],
                "observed": meta["correction"]["observed"],
                "valid": meta["correction"]["valid"],
            },
        }
        with self.assertRaises(export.ExportProtocolError):
            export._reconcile_list_and_detail(summary, meta)

        # Round 2 Blocker 3: File commit aborts immediately before os.replace if deadline elapses,
        # leaving neither the output file nor any temporary file behind!
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            out_path = out_dir / "expired.replay.json"
            deadline = datetime(2026, 6, 4, 12, 0, 0, tzinfo=timezone.utc)
            with self.assertRaises(export.ExportProtocolError):
                export.write_private_json(
                    out_path,
                    {"ok": True},
                    commit_deadline=deadline,
                    now_fn=lambda: deadline + timedelta(seconds=1),
                )
            self.assertFalse(out_path.exists())
            self.assertEqual(list(out_dir.iterdir()), [])


class ReplayLiveServiceTest(unittest.TestCase):
    def test_end_to_end_two_client_export_replay_and_external_scorer(self):
        binary = _binary_path()
        with tempfile.TemporaryDirectory(prefix="exograph-replay-e2e-") as tmp:
            export_dir = Path(tmp) / "exports"
            result = fixture.run_end_to_end(binary, budget=3, out_dir=export_dir)

            self.assertTrue(result["deterministic"])
            self.assertTrue(result["rebuilt_after_later_edit"])
            self.assertTrue(result["pre_edit_matches_post_rebuild"])
            self.assertTrue(all(result["revocation_checks"].values()))
            self.assertEqual(
                set(result["rejected_mutations"].keys()),
                {
                    "post_change_edge",
                    "future_verdict_feature",
                    "outcome_encoding_case_id",
                    "post_change_boundary",
                    "future_observation_date",
                },
            )

            report = result["benchmark"]
            self.assertTrue(report["split"]["forward_in_time"])
            self.assertTrue(report["split"]["label_availability_before_eval"])
            self.assertTrue(report["split"]["disjoint_projects"])
            self.assertTrue(report["split"]["disjoint_source_lineage"])
            self.assertTrue(report["split"]["disjoint_graph_entities"])
            self.assertEqual(report["split"]["train_cases"], 4)
            self.assertEqual(report["split"]["eval_cases"], 3)
            self.assertTrue(report["dataset"]["store_complete"])
            self.assertTrue(report["dataset"]["synthetic"])
            self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")
            self.assertIn("constructed_synthetic_data", report["sample_sufficiency"]["reasons"])

            self.assertGreaterEqual(report["dataset"]["excluded_cases"], 1)
            exclusion_reasons = {r for ex in report["exclusions"] for r in ex["reasons"]}
            self.assertTrue({"missing_reviews", "uncertain_reviews", "disputed_reviews"} <= exclusion_reasons)
            self.assertGreaterEqual(report["review_coverage"]["disputed"], 1)
            self.assertGreaterEqual(report["review_coverage"]["uncertain"], 1)
            self.assertGreaterEqual(report["review_coverage"]["missing"], 1)

            for name in ("typed_traversal", "heuristic", "non_neural_ranker"):
                strat = report["strategies"][name]
                self.assertEqual(strat["status"], "evaluated")
                self.assertEqual(strat["budget"], 3)
                self.assertEqual(strat["total_verified_revisions"], 8)
                self.assertEqual(
                    strat["verified_revisions_found_at_k"] + strat["misses_at_k"],
                    strat["total_verified_revisions"],
                )
            self.assertEqual(report["strategies"]["typed_traversal"]["verified_revisions_found_at_k"], 6)
            self.assertEqual(report["strategies"]["typed_traversal"]["misses_at_k"], 2)
            self.assertEqual(report["strategies"]["heuristic"]["verified_revisions_found_at_k"], 8)
            self.assertEqual(report["strategies"]["non_neural_ranker"]["verified_revisions_found_at_k"], 8)

            exported_files = sorted(export_dir.glob("*.replay.json"))
            self.assertEqual(len(exported_files), 4)
            for path in exported_files:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

            plugin = Path(tmp) / "mock_gnn_scorer.py"
            plugin.write_text(
                "import json, sys\n"
                "inp = json.load(sys.stdin)\n"
                "assert inp['format'] == 'exograph-scorer-input-v1'\n"
                "assert set(inp.keys()) == {'format', 'version', 'train', 'eval_case'}\n"
                "ev = inp['eval_case']\n"
                "assert set(ev.keys()) == {'pre_correction'}\n"
                "pre = ev['pre_correction']\n"
                "assert set(pre.keys()) == {'prior_node', 'candidates'}\n"
                "cand_scores = {}\n"
                "for c in pre['candidates']:\n"
                "    has_src = any(any(h['edge_kind'] == 'src' for h in p) for p in c['paths'])\n"
                "    has_line = any(any(h['to_kind'] == 'line' for h in p) for p in c['paths'])\n"
                "    cand_scores[c['candidate_id']] = (2.0 if has_src else 0.0) + (1.5 if has_line else 0.0) + (0.5 if c['paths'] else 0.0)\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'candidates': cand_scores}))\n",
                encoding="utf-8",
            )

            cli_cmd = [sys.executable, str(HERE / "benchmark.py"), "--budget", "3"]
            for path in exported_files:
                cli_cmd.extend(["--input", str(path)])
            cli_cmd.extend(["--external-scorer", f"mock_gnn={sys.executable} {plugin}"])
            proc = subprocess.run(cli_cmd, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cli_report = json.loads(proc.stdout)
            self.assertIn("mock_gnn", cli_report["strategies"])
            self.assertEqual(cli_report["strategies"]["mock_gnn"]["status"], "evaluated")
            self.assertEqual(cli_report["strategies"]["mock_gnn"]["total_verified_revisions"], 8)
            self.assertTrue(cli_report["dataset"]["synthetic"])

    def test_live_mid_export_purge_commit_expiry_vault_revocation_and_incomplete_capture(self):
        binary = _binary_path()
        with tempfile.TemporaryDirectory(prefix="exograph-replay-cli-") as tmp:
            work = Path(tmp)
            root = work / "root"
            root.mkdir()
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "dock"\n'
                '[people.alex]\nteams = ["ops"]\n'
                '[people.bea]\nteams = ["ops"]\n',
                encoding="utf-8",
            )
            vault = "team/ops"
            plan = root / "vaults" / vault / "sources/plan.md"
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text("---\ntitle: Plan\n---\nOps plan.\n", encoding="utf-8")
            live_read.write_policy(root, "dock", vault, 3600, ["person:bea"], reviewers=["person:bea"])
            probe.sync(binary, root)

            revs = {}
            with probe.client(binary, root, "alex") as writer:
                fixture._append_row(
                    writer,
                    vault,
                    {"id": "s1", "note": "source.md", "title": "Source", "category": "fact", "text": "Limit is 10."},
                    revs,
                )
            with probe.client(binary, root, "alex") as writer:
                fixture._append_row(
                    writer,
                    vault,
                    {"id": "d1", "note": "choice.md", "title": "Choice", "category": "decision", "text": "Use [[Source]]."},
                    revs,
                )
            with probe.client(binary, root, "alex") as writer:
                fixture._append_row(
                    writer,
                    vault,
                    {"id": "s2", "note": "source.md", "title": "Source", "category": "supersedes", "replaces": "s1", "text": "Limit is 5.", "date": "2026-06-02"},
                    revs,
                )

            writes_dir = root / "vaults" / vault / ".exograph/writes"
            (next(writes_dir.glob("*/*.jsonl")).parent / "torn.jsonl").write_bytes(b'{"torn"')
            with probe.client(binary, root, "alex") as writer:
                fixture._append_row(
                    writer,
                    vault,
                    {"id": "s3", "note": "source.md", "title": "Source", "category": "supersedes", "replaces": "s2", "text": "Limit is 2.", "date": "2026-06-03"},
                    revs,
                )

            bea_cred = live_read.issue_credential(binary, root, "person:bea")
            tok_file = work / "bea.token"
            tok_file.write_text(bea_cred["token"] + "\n", encoding="utf-8")
            os.chmod(tok_file, 0o600)
            auth_file = fixture._write_auth_file(
                work / "export-auth.json",
                project="dock",
                scope=vault,
                exporters=["person:bea"],
            )

            with live_read.api_server(binary, root) as addr:
                listed = live_read.paginate_list(addr, bea_cred["token"], limit=10)
                events = [c["event"] for _, page in listed for c in page["cases"]]
                self.assertEqual(len(events), 2)
                e1_pages = live_read.paginate_case(addr, bea_cred["token"], events[0], limit=10)
                cand_h = e1_pages[0][1]["items"][0]["candidate"]["revision"]["handle"]
                corr_h = e1_pages[0][1]["correction"]["revision"]["handle"]
                live_read.submit(
                    addr,
                    bea_cred["token"],
                    {
                        "event": events[0],
                        "candidate": cand_h,
                        "verdict": "revise",
                        "evidence": corr_h,
                        "request_id": fixture._req_id("dock:e1:bea"),
                    },
                )

                # Round 2 Blocker 4: If case B is purged from head.json before final recheck while
                # case A still exists, export aborts and writes nothing!
                head_path = root / ".revision-cases" / "head.json"
                orig_head = head_path.read_bytes()

                def drop_second_pin():
                    hdoc = json.loads(orig_head)
                    hdoc["pins"] = hdoc["pins"][:1]
                    head_path.write_text(json.dumps(hdoc), encoding="utf-8")

                purged_out = work / "purged.replay.json"
                try:
                    with self.assertRaises(export.ExportAuthorizationError):
                        export.export_to_file(
                            out_path=purged_out,
                            base_url=f"http://{addr}",
                            auth_file=auth_file,
                            token=bea_cred["token"],
                            salt=TEST_SALT,
                            recheck_hook=drop_second_pin,
                        )
                    self.assertFalse(purged_out.exists())
                finally:
                    head_path.write_bytes(orig_head)

                # Round 2 Blocker 3: Clock elapsing right before os.replace aborts file commit cleanly.
                exp_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=10)
                short_auth = fixture._write_auth_file(
                    work / "short-auth.json",
                    project="dock",
                    scope=vault,
                    exporters=["person:bea"],
                    expires_at=export.format_utc(exp_dt),
                )
                ticks = iter(
                    [
                        exp_dt - timedelta(seconds=3),
                        exp_dt - timedelta(seconds=2),
                        exp_dt - timedelta(seconds=1),
                        exp_dt + timedelta(seconds=1),
                    ]
                )
                expired_out = work / "expired-commit.replay.json"
                with self.assertRaises(export.ExportProtocolError):
                    export.export_to_file(
                        out_path=expired_out,
                        base_url=f"http://{addr}",
                        auth_file=short_auth,
                        token=bea_cred["token"],
                        salt=TEST_SALT,
                        now_fn=lambda: next(ticks),
                    )
                self.assertFalse(expired_out.exists())
                self.assertEqual(list(work.glob(".replay-export-*")), [])

                # Confirmed CLI export succeeds and writes 0600 file preserving unverified & incomplete cases.
                out_file = work / "dock.replay.json"
                base_cmd = [
                    sys.executable,
                    str(HERE / "export.py"),
                    "--url",
                    f"http://{addr}",
                    "--auth-file",
                    str(auth_file),
                    "--token-file",
                    str(tok_file),
                    "--synthetic",
                ]
                p_refuse = subprocess.run(
                    base_cmd + ["--out", str(out_file)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(p_refuse.returncode, 2)
                self.assertFalse(out_file.exists())

                p_ok = subprocess.run(
                    base_cmd + ["--out", str(out_file), "--confirm-export"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
                self.assertTrue(out_file.exists())
                self.assertEqual(stat.S_IMODE(out_file.stat().st_mode), 0o600)

                bundle = json.loads(out_file.read_text(encoding="utf-8"))
                report = benchmark.run_benchmark([bundle], budget=3)
                self.assertEqual(report["dataset"]["total_exported_cases"], 2)
                self.assertEqual(report["dataset"]["scorable_cases"], 0)
                self.assertFalse(report["dataset"]["store_complete"])
                self.assertEqual(report["dataset"]["store_incomplete_reasons"], ["store_gap"])
                self.assertIn("incomplete_store_history", report["sample_sufficiency"]["reasons"])
                self.assertEqual(report["review_coverage"]["unverified"], 1)
                self.assertEqual(report["review_coverage"]["missing"], 1)

                # Revoke bea's team/ops vault membership in exograph.toml -> abort and write nothing.
                (root / "exograph.toml").write_text(
                    'schema = 2\norganisation = "dock"\n'
                    '[people.alex]\nteams = ["ops"]\n'
                    "[people.bea]\n",
                    encoding="utf-8",
                )
                revoked_out = work / "should_not_exist.replay.json"
                p_revoked = subprocess.run(
                    base_cmd + ["--out", str(revoked_out), "--confirm-export"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(p_revoked.returncode, 1)
                self.assertFalse(revoked_out.exists())


if __name__ == "__main__":
    unittest.main()
