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
    intermediate_id: tuple[str, str, str] | None = None,
    complete: bool = True,
    store_complete: bool = True,
    synthetic: bool = True,
    verdicts: tuple[str, str] = ("verified_revise", "verified_retain"),
) -> dict:
    p = export.Pseudonymizer(salt, f"proj-{tag}", "org")
    project_id = f"proj_{project_hex}" if project_hex else p.project_id()
    lineage_id = f"src_{lineage_hex}" if lineage_hex else p.source_lineage_id("source.md")
    content_id = (
        f"csrc_{content_lineage_hex}"
        if content_lineage_hex
        else p.content_lineage_id("sha256:" + tag.encode().hex().ljust(64, "0")[:64])
    )
    prior_node_id = p.node_id(f"prior-{tag}")
    prior_doc_id = p.doc_id("source.md")
    prior_drev_id = p.doc_rev_id("source.md", "sha256:" + "1" * 64)
    c0_id = p.candidate_id(f"c0-{tag}")
    c0_node = p.node_id(f"c0-{tag}")
    c0_doc = p.doc_id(f"d0-{tag}.md")
    c0_drev = p.doc_rev_id(f"d0-{tag}.md", "sha256:" + "2" * 64)
    c1_id = p.candidate_id(f"c1-{tag}")
    c1_node = p.node_id(f"c1-{tag}")
    c1_doc = p.doc_id(f"d1-{tag}.md")
    c1_drev = p.doc_rev_id(f"d1-{tag}.md", "sha256:" + "3" * 64)
    rev_a = p.reviewer_id("person:alex", "credential")
    rev_b = p.reviewer_id("person:bea", "credential")
    ev_revise = p.node_id(f"corr-{tag}")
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

    if intermediate_id is not None:
        mid_node, mid_doc, mid_drev = intermediate_id
        c0_paths = [
            [
                {
                    "from_id": c0_node,
                    "from_doc_id": c0_doc,
                    "from_doc_rev_id": c0_drev,
                    "from_kind": "line",
                    "edge_kind": "mentions",
                    "to_id": mid_node,
                    "to_doc_id": mid_doc,
                    "to_doc_rev_id": mid_drev,
                    "to_kind": "line",
                },
                {
                    "from_id": mid_node,
                    "from_doc_id": mid_doc,
                    "from_doc_rev_id": mid_drev,
                    "from_kind": "line",
                    "edge_kind": "src",
                    "to_id": prior_node_id,
                    "to_doc_id": prior_doc_id,
                    "to_doc_rev_id": prior_drev_id,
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
                    "from_kind": "line",
                    "edge_kind": "src",
                    "to_id": prior_node_id,
                    "to_doc_id": prior_doc_id,
                    "to_doc_rev_id": prior_drev_id,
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
        "unverified_single_reviewer_candidates": 0,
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


class ReplayOfflineGuardsTest(unittest.TestCase):
    def test_namespace_mismatch_and_cross_project_content_lineage_rejected(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_other_salt = _make_synthetic_bundle(
            tag="late",
            recorded_at="2026-06-05T09:00:00Z",
            salt=b"different-salt-0123456789abcdef!",
        )
        # Finding 1: Bundles from different salts/namespaces cannot establish project disjointness.
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b_early, b_other_salt], now=TEST_NOW)

        # Shared content_lineage_id across distinct projects cannot cross train/eval.
        shared_content = _make_synthetic_bundle(
            tag="late-same-content",
            recorded_at="2026-06-05T09:00:00Z",
            content_lineage_hex=b_early["cases"][0]["content_lineage_id"].split("_", 1)[1],
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, shared_content],
                explicit_split={
                    "train": [b_early["cases"][0]["case_id"]],
                    "eval": [shared_content["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

    def test_split_rejects_label_future_intermediate_nodes_duplicates_and_project_lineage(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_late = _make_synthetic_bundle(tag="late", recorded_at="2026-06-05T09:00:00Z")

        # Valid forward disjoint split succeeds.
        report = benchmark.run_benchmark([b_early, b_late], budget=3, now=TEST_NOW)
        self.assertTrue(report["split"]["forward_in_time"])
        self.assertTrue(report["split"]["label_availability_before_eval"])
        self.assertTrue(report["split"]["disjoint_projects"])
        self.assertTrue(report["split"]["disjoint_source_lineage"])
        self.assertTrue(report["split"]["disjoint_graph_entities"])
        self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")
        # Finding 15: Synthetic provenance propagated automatically from bundle metadata.
        self.assertTrue(report["dataset"]["synthetic"])
        self.assertIn("constructed_synthetic_data", report["sample_sufficiency"]["reasons"])

        # Finding 3: Train correction June 1, verified June 10 vs Eval correction June 5 -> REJECTED.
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
        # Auto-splitter also refuses to place b_future_label in train before b_late.
        auto_fl = benchmark.run_benchmark([b_future_label, b_late], now=TEST_NOW)
        self.assertEqual(auto_fl["strategies"]["non_neural_ranker"]["status"], "untrained_insufficient_split")

        # Finding 4: Shared intermediate hop node/doc X across distinct projects -> REJECTED.
        shared_mid = ("node_" + "a" * 16, "doc_" + "b" * 16, "drev_" + "c" * 16)
        b_mid_train = _make_synthetic_bundle(
            tag="mid-train", recorded_at="2026-06-04T09:00:00Z", intermediate_id=shared_mid
        )
        b_mid_eval = _make_synthetic_bundle(
            tag="mid-eval", recorded_at="2026-06-05T09:00:00Z", intermediate_id=shared_mid
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_mid_train, b_mid_eval],
                explicit_split={
                    "train": [b_mid_train["cases"][0]["case_id"]],
                    "eval": [b_mid_eval["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

        # Finding 10: Duplicate case IDs inside explicit eval partition -> REJECTED.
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

        # Shared project_id rejected.
        shared_proj_late = _make_synthetic_bundle(
            tag="late-same-proj",
            recorded_at="2026-06-05T09:00:00Z",
            project_hex=b_early["cases"][0]["project_id"].split("_", 1)[1],
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, shared_proj_late],
                explicit_split={
                    "train": [b_early["cases"][0]["case_id"]],
                    "eval": [shared_proj_late["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

    def test_correction_metadata_invariance_and_empty_interval_semantics(self):
        # Finding 2: Changing correction_valid or correction_observed does NOT affect predictors.
        b1 = _make_synthetic_bundle(tag="inv", recorded_at="2026-06-04T09:00:00Z")
        b2 = deepcopy(b1)
        b2["cases"][0]["timeline"]["correction_valid"] = ["2026-06-04", "2026-06-05"]
        b2["cases"][0]["timeline"]["correction_observed"] = "2026-06-04"
        self.assertEqual(
            benchmark.score_heuristic(b1["cases"][0]["pre_correction"]),
            benchmark.score_heuristic(b2["cases"][0]["pre_correction"]),
        )
        self.assertEqual(
            benchmark.score_typed_traversal(b1["cases"][0]["pre_correction"]),
            benchmark.score_typed_traversal(b2["cases"][0]["pre_correction"]),
        )

        # Future correction_observed (2099-01-01) is rejected during validation.
        b_future_corr = deepcopy(b1)
        b_future_corr["cases"][0]["timeline"]["correction_observed"] = "2099-01-01"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(b_future_corr, now=TEST_NOW)

        # Finding 16: Empty half-open interval [d5, d5) does NOT overlap [d1, d10).
        d1, d5, d10 = date(2026, 6, 1), date(2026, 6, 5), date(2026, 6, 10)
        self.assertFalse(benchmark.intervals_overlap((d5, d5), (d1, d10)))
        self.assertFalse(benchmark.intervals_overlap((d1, d10), (d5, d5)))
        self.assertTrue(benchmark.intervals_overlap((d1, d5), (date(2026, 6, 4), d10)))
        self.assertFalse(benchmark.intervals_overlap((d1, d5), (d5, d10)))

        # Empty valid interval on a candidate yields valid_active_at_boundary == 0.0.
        b_empty = deepcopy(b1)
        cand = b_empty["cases"][0]["pre_correction"]["candidates"][0]
        cand["valid"] = ["2026-06-01", "2026-06-01"]
        feats = benchmark.extract_candidate_features(b_empty["cases"][0]["pre_correction"], cand)
        self.assertEqual(feats["valid_active_at_boundary"], 0.0)

    def test_bundle_validation_rejects_missing_original_bad_paths_bad_reasons_expiry_and_store_gap(self):
        base = _make_synthetic_bundle(tag="val", recorded_at="2026-06-04T09:00:00Z")

        # Finding 5: Remove original human judgment leaving only verifier -> REJECTED.
        m_orphan_ver = deepcopy(base)
        first_cand = next(iter(m_orphan_ver["cases"][0]["outcomes"]["candidates"].values()))
        first_cand["current_verdicts"] = [
            e for e in first_cand["current_verdicts"] if e["provenance"] == "independently_verified"
        ]
        first_cand["history_length"] = 1
        m_orphan_ver["cases"][0]["outcomes"]["review_count"] -= 1
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_orphan_ver, now=TEST_NOW)

        # Finding 6: Arbitrary string in delivery.incomplete_reasons -> REJECTED.
        m_reason = deepcopy(base)
        m_reason["cases"][0]["delivery"]["incomplete_reasons"] = ["revise candidate 2"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_reason, now=TEST_NOW)

        # Finding 9: Disconnected hop, note-as-origin, and wrong-line target -> REJECTED.
        mid = ("node_" + "1" * 16, "doc_" + "2" * 16, "drev_" + "3" * 16)
        b_2hop = _make_synthetic_bundle(tag="twohop", recorded_at="2026-06-04T09:00:00Z", intermediate_id=mid)
        benchmark.validate_replay_bundle(b_2hop, now=TEST_NOW)

        m_disconn = deepcopy(b_2hop)
        linked = next(c for c in m_disconn["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][1]["from_id"] = "node_" + "9" * 16
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_disconn, now=TEST_NOW)

        m_note_from = deepcopy(base)
        linked = next(c for c in m_note_from["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][0]["from_kind"] = "note"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_note_from, now=TEST_NOW)

        m_wrong_line = deepcopy(base)
        linked = next(c for c in m_wrong_line["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][0]["to_id"] = "node_" + "e" * 16
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_wrong_line, now=TEST_NOW)

        # Finding 11: Expired bundle rejected when eval clock passes expires_at.
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(base, now=datetime(2026, 6, 17, 0, 0, 0, tzinfo=timezone.utc))

        # Finding 13: Store gap propagates into dataset and sample_sufficiency.
        b_gap_early = _make_synthetic_bundle(
            tag="gap-early", recorded_at="2026-06-04T09:00:00Z", store_complete=False, synthetic=False
        )
        b_gap_late = _make_synthetic_bundle(
            tag="gap-late", recorded_at="2026-06-05T09:00:00Z", store_complete=True, synthetic=False
        )
        gap_report = benchmark.run_benchmark([b_gap_early, b_gap_late], now=TEST_NOW)
        self.assertFalse(gap_report["dataset"]["store_complete"])
        self.assertEqual(gap_report["dataset"]["store_incomplete_reasons"], ["store_gap"])
        self.assertIn("incomplete_store_history", gap_report["sample_sufficiency"]["reasons"])

    def test_exporter_rejects_out_of_scope_hop_cross_candidate_verify_and_commit_expiry(self):
        # Finding 8: Out-of-scope vault in a hop is rejected before pseudonymization.
        pseudo = export.Pseudonymizer(TEST_SALT, "fair", "org")
        hex_a, hex_b, hex_c = "a" * 64, "b" * 64, "c" * 64
        csum = "sha256:" + "d" * 64
        meta = {
            "case": {"project": "fair", "scope": "org", "event": hex_a, "reader": "person:bea", "expires_at": "2026-06-16T00:00:00Z"},
            "before": {
                "through": 2,
                "complete": True,
                "prior": {"kind": "line", "handle": hex_b, "vault": "org", "note": "cap.md", "checksum": csum, "line": 3, "line_id": "111111111111"},
            },
            "correction": {
                "commit": 3,
                "recorded_at": "2026-06-04T09:00:00Z",
                "observed": "2026-06-03",
                "valid": ["2026-06-02", None],
                "revision": {"kind": "line", "handle": hex_c, "vault": "org", "note": "cap.md", "checksum": csum, "line": 4, "line_id": "222222222222"},
            },
        }
        cand_h = "e" * 64
        bad_items = [
            {
                "candidate": {
                    "revision": {"kind": "line", "handle": cand_h, "vault": "org", "note": "s.md", "checksum": csum, "line": 3, "line_id": "333333333333"},
                    "reason": "decision",
                    "observed": "2026-06-01",
                    "valid": ["2026-06-01", None],
                },
                "paths_truncated": False,
                "paths": [
                    [
                        {
                            "from": {"kind": "line", "handle": cand_h, "vault": "org", "note": "s.md", "checksum": csum, "line": 3, "line_id": "333333333333"},
                            "kind": "mentions",
                            "to": {"kind": "note", "handle": "f" * 64, "vault": "team/hidden", "note": "cap.md", "checksum": csum},
                        }
                    ]
                ],
            }
        ]
        with self.assertRaises(export.ExportAuthorizationError):
            export._sanitize_case(pseudo, "org", meta, bad_items, "complete", [], [])

        # Finding 5: Cross-candidate `verifies` reference in review history is rejected during export.
        cand_h2 = "9" * 64
        two_items = [
            {
                "candidate": {
                    "revision": {"kind": "line", "handle": cand_h, "vault": "org", "note": "s1.md", "checksum": csum, "line": 3, "line_id": "333333333333"},
                    "reason": "decision",
                    "observed": "2026-06-01",
                    "valid": ["2026-06-01", None],
                },
                "paths_truncated": False,
                "paths": [],
            },
            {
                "candidate": {
                    "revision": {"kind": "line", "handle": cand_h2, "vault": "org", "note": "s2.md", "checksum": csum, "line": 3, "line_id": "444444444444"},
                    "reason": "decision",
                    "observed": "2026-06-01",
                    "valid": ["2026-06-01", None],
                },
                "paths_truncated": False,
                "paths": [],
            },
        ]
        ev_obj = meta["correction"]["revision"]
        bad_reviews = [
            {
                "id": "1" * 64,
                "event": hex_a,
                "candidate": cand_h,
                "verdict": "revise",
                "evidence": ev_obj,
                "reviewer": "person:alex",
                "identity_trust": "credential",
                "provenance": "human",
                "recorded_at": "2026-06-04T09:01:00Z",
            },
            {
                "id": "2" * 64,
                "event": hex_a,
                "candidate": cand_h2,
                "verdict": "revise",
                "evidence": ev_obj,
                "reviewer": "person:bea",
                "identity_trust": "credential",
                "provenance": "independently_verified",
                "recorded_at": "2026-06-04T09:02:00Z",
                "verifies": "1" * 64,
            },
        ]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, two_items, "complete", [], bad_reviews)

    def test_auth_file_rejects_symlinks_expired_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            now = datetime(2026, 6, 4, 12, 0, 0, tzinfo=timezone.utc)
            real = work / "auth.json"
            real.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "allow_export": True,
                        "project": "fair",
                        "scope": "org",
                        "authorized_exporters": ["person:bea"],
                        "retention_seconds": 3600,
                        "expires_at": "2026-06-04T13:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            doc, _ = export.load_export_authorization(real, now)
            self.assertEqual(doc["project"], "fair")

            link = work / "auth-link.json"
            link.symlink_to(real)
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(link, now)

            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(real, now + timedelta(hours=2))

            dup = work / "dup.json"
            dup.write_text(
                '{"version":1,"allow_export":false,"allow_export":true,"project":"fair",'
                '"scope":"org","authorized_exporters":["person:bea"],"retention_seconds":3600,'
                '"expires_at":"2026-06-04T13:00:00Z"}',
                encoding="utf-8",
            )
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(dup, now)

            tok = work / "token.txt"
            tok.write_text("secret-token\n", encoding="utf-8")
            os.chmod(tok, 0o644)
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_token(tok, None)
            os.chmod(tok, 0o600)
            self.assertEqual(export.load_token(tok, None), "secret-token")


class ReplayLiveServiceTest(unittest.TestCase):
    def test_end_to_end_two_client_export_replay_and_external_scorer(self):
        binary = _binary_path()
        with tempfile.TemporaryDirectory(prefix="exograph-replay-e2e-") as tmp:
            export_dir = Path(tmp) / "exports"
            result = fixture.run_end_to_end(binary, budget=3, out_dir=export_dir)

            self.assertTrue(result["deterministic"])
            self.assertTrue(result["rebuilt_after_later_edit"])
            # Finding 14: Exact pre-edit vs post-rebuild immutability check.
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

            # Finding 6 & 7: Per-eval-case isolated external scorer asserts ONLY pre_correction
            # for ONE eval_case is received (no other eval graphs, no delivery/correction/outcomes).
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

            # Omit --synthetic on CLI to prove Finding 15: bundle synthetic provenance still propagates!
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
            self.assertIn("constructed_synthetic_data", cli_report["sample_sufficiency"]["reasons"])

            # Malformed external scorer (missing candidate key) fails closed.
            bad_plugin = Path(tmp) / "bad_gnn_scorer.py"
            bad_plugin.write_text(
                "import json, sys\n"
                "json.load(sys.stdin)\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'candidates': {}}))\n",
                encoding="utf-8",
            )
            bad_cmd = [sys.executable, str(HERE / "benchmark.py"), "--budget", "3"]
            for path in exported_files:
                bad_cmd.extend(["--input", str(path)])
            bad_cmd.extend(["--external-scorer", f"bad_gnn={sys.executable} {bad_plugin}"])
            bad_proc = subprocess.run(bad_cmd, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(bad_proc.returncode, 1)
            self.assertIn("candidate keys mismatch", bad_proc.stderr)

    def test_cli_confirmation_vault_revocation_commit_expiry_incomplete_capture_and_unverified(self):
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

                # Finding 12: Clock advancing past auth expiry between final recheck and commit aborts export.
                exp_dt = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=5)
                short_auth = fixture._write_auth_file(
                    work / "short-auth.json",
                    project="dock",
                    scope=vault,
                    exporters=["person:bea"],
                    expires_at=export.format_utc(exp_dt),
                )
                ticks = iter([exp_dt - timedelta(seconds=2), exp_dt - timedelta(seconds=1), exp_dt + timedelta(seconds=1)])
                with self.assertRaises(export.ExportProtocolError):
                    export.export_cases(
                        base_url=f"http://{addr}",
                        auth_file=short_auth,
                        token=bea_cred["token"],
                        salt=TEST_SALT,
                        now_fn=lambda: next(ticks),
                    )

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

                p_preview = subprocess.run(base_cmd, capture_output=True, text=True, timeout=30, check=False)
                self.assertEqual(p_preview.returncode, 0, p_preview.stderr)
                self.assertIn("PREVIEW ONLY", p_preview.stdout)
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
                self.assertEqual(report["review_coverage"]["unverified_single_reviewer"], 1)
                self.assertEqual(report["review_coverage"]["missing"], 1)
                all_reasons = {r for ex in report["exclusions"] for r in ex["reasons"]}
                self.assertIn("unverified_reviews", all_reasons)
                self.assertIn("incomplete_capture", all_reasons)
                self.assertIn("missing_reviews", all_reasons)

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
