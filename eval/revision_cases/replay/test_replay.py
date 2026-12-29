#!/usr/bin/env python3
"""Unit and live-service integration tests for privacy-scoped replay export and benchmarking."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
    prior_checksum: str | None = None,
    intermediate_checksum: str | None = None,
    complete: bool = True,
    store_complete: bool = True,
    synthetic: bool = True,
    verdicts: tuple[str, str] = ("verified_revise", "verified_retain"),
) -> dict:
    p = export.Pseudonymizer(salt, f"proj-{tag}", "org")
    project_id = f"proj_{project_hex}" if project_hex else p.project_id()
    lineage_id = f"src_{lineage_hex}" if lineage_hex else p.source_lineage_id("source.md")
    prior_csum = prior_checksum or _csum(f"prior-{tag}")
    corr_csum = _csum(f"corr-{tag}")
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
    corr_drev_id = p.doc_rev_id("source.md", corr_csum)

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
                        "verification_active": True,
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
                        "verification_active": True,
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
                    "correction_doc_rev_id": corr_drev_id,
                    "correction_content_rev_id": p.content_rev_id(corr_csum),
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
    prior_csum = "sha256:" + "1" * 64
    corr_csum = "sha256:" + "2" * 64
    cand_csum = "sha256:" + "3" * 64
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
                "checksum": prior_csum,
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
                "checksum": corr_csum,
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
                    "checksum": cand_csum,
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
    def test_correction_content_is_keyed_like_prior_content(self):
        meta, items = _sample_service_case()
        key = export.Pseudonymizer(TEST_SALT, "fair", "org")
        case, _, _ = export._sanitize_case(key, "org", meta, items, "complete", [], [])
        checksum = meta["correction"]["revision"]["checksum"]
        expected = export.Pseudonymizer(TEST_SALT, "other", "team").content_rev_id(checksum)
        self.assertEqual(case["timeline"]["correction_content_rev_id"], expected)
        self.assertNotIn(expected, json.dumps(case["pre_correction"]))

    def test_delivery_limits_are_not_capture_failures(self):
        for reason in ("response_cut", "graph_limit", "path_limit"):
            with self.subTest(reason=reason):
                bundle = _make_synthetic_bundle(tag=reason, recorded_at="2026-06-04T09:00:00Z")
                case = bundle["cases"][0]
                case["delivery"].update(page_status="incomplete", incomplete_reasons=[reason])
                case["outcomes"]["coverage"]["exhaustive_independent_review"] = False
                report = benchmark.run_benchmark([bundle], now=TEST_NOW)
                self.assertEqual(report["exclusions"], [{"case_id": case["case_id"], "reasons": [reason]}])

    def test_correction_content_connects_to_another_projects_prior(self):
        early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        late = _make_synthetic_bundle(
            tag="late", recorded_at="2026-06-06T09:00:00Z", prior_checksum=_csum("corr-early"),
        )
        self.assert_lineage_conflict([early, late], early["cases"][0], late["cases"][0])

    def test_correction_reused_as_prior_binds_revision_and_content_in_either_order(self):
        early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        late = _make_synthetic_bundle(tag="late", recorded_at="2026-06-06T09:00:00Z")
        a, b = early["cases"][0], late["cases"][0]
        b["project_id"], b["scope_id"] = a["project_id"], a["scope_id"]
        late["export_metadata"]["projects"] = [a["project_id"]]
        b["timeline"].update(before_through=8, commit_order=9)
        prior = b["pre_correction"]["prior_node"]
        hop = next(c["paths"][0][-1] for c in b["pre_correction"]["candidates"] if c["paths"])
        for field in ("node_id", "doc_rev_id", "content_rev_id"):
            prior[field] = a["timeline"]["correction_" + field]
            hop["to_id" if field == "node_id" else "to_" + field] = prior[field]
        for bundles in ([early, late], [late, early]):
            benchmark.run_benchmark(bundles, now=TEST_NOW)
            for field in ("correction_doc_rev_id", "correction_content_rev_id"):
                with self.subTest(first=bundles[0]["cases"][0]["case_id"], conflict=field):
                    conflict = deepcopy(bundles)
                    original = conflict[bundles.index(early)]["cases"][0]
                    prefix = original["timeline"][field].split("_")[0]
                    original["timeline"][field] = prefix + "_" + "f" * 16
                    with self.assertRaises(benchmark.LeakageError):
                        benchmark.run_benchmark(conflict, now=TEST_NOW)

    def test_excluded_case_still_connects_projects(self):
        early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        bridge = _make_synthetic_bundle(
            tag="bridge", recorded_at="2026-06-05T09:00:00Z", verdicts=("missing", "missing"),
        )
        late = _make_synthetic_bundle(
            tag="late", recorded_at="2026-06-06T09:00:00Z", intermediate_checksum=_csum("prior-bridge"),
        )
        a, b, c = (bundle["cases"][0] for bundle in (early, bridge, late))
        b["project_id"] = a["project_id"]
        bridge["export_metadata"]["projects"] = [a["project_id"]]
        self.assert_lineage_conflict([early, bridge, late], a, c)
        report = benchmark.run_benchmark([early, bridge, late], now=TEST_NOW)
        self.assertEqual(report["exclusions"], [{"case_id": b["case_id"], "reasons": ["missing_reviews"]}])
        self.assertEqual(report["dataset"]["scorable_cases"], 2)
        self.assertEqual(report["split"]["eval_cases"], 2)

    def assert_lineage_conflict(self, bundles, early, late):
        with self.subTest(mode="automatic"):
            report = benchmark.run_benchmark(bundles, now=TEST_NOW)
            self.assertEqual(report["split"].get("reason"), "shared_lineage_collapses_projects")
        with self.subTest(mode="explicit"), self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                bundles, now=TEST_NOW,
                explicit_split={"train": [early["case_id"]], "eval": [late["case_id"]]},
            )

    def test_namespace_cross_project_content_and_shared_candidate_id_rejected(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_other_salt = _make_synthetic_bundle(
            tag="late",
            recorded_at="2026-06-05T09:00:00Z",
            salt=b"different-salt-0123456789abcdef!",
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b_early, b_other_salt], now=TEST_NOW)

        # Cross-project shared intermediate note checksum under real Pseudonymizer -> rejected.
        shared_mid_csum = _csum("shared-intermediate-decision-note")
        b_mid_a = _make_synthetic_bundle(
            tag="projA", recorded_at="2026-06-04T09:00:00Z", intermediate_checksum=shared_mid_csum
        )
        b_mid_b = _make_synthetic_bundle(
            tag="projB", recorded_at="2026-06-05T09:00:00Z", intermediate_checksum=shared_mid_csum
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_mid_a, b_mid_b],
                explicit_split={
                    "train": [b_mid_a["cases"][0]["case_id"]],
                    "eval": [b_mid_b["cases"][0]["case_id"]],
                },
                now=TEST_NOW,
            )

        # Round 3 Should-fix 5: Shared candidate_id across train/eval -> rejected!
        b_late = _make_synthetic_bundle(tag="late-cand", recorded_at="2026-06-05T09:00:00Z")
        b_shared_cid = deepcopy(b_late)
        train_cid = b_early["cases"][0]["pre_correction"]["candidates"][0]["candidate_id"]
        old_eval_cid = b_shared_cid["cases"][0]["pre_correction"]["candidates"][0]["candidate_id"]
        b_shared_cid["cases"][0]["pre_correction"]["candidates"][0]["candidate_id"] = train_cid
        oc = b_shared_cid["cases"][0]["outcomes"]["candidates"]
        oc[train_cid] = oc.pop(old_eval_cid)
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b_early, b_shared_cid], now=TEST_NOW)

    def test_sibling_write_line_kind_binding_evidence_reconcile_latest_ts_and_digest_rejected(self):
        base = _make_synthetic_bundle(tag="r3", recorded_at="2026-06-04T09:00:00Z")

        # Round 3 Blocker 3: Sibling line from correction write (distinct handle, same correction_doc_rev_id).
        m_sib = deepcopy(base)
        corr_drev = m_sib["cases"][0]["timeline"]["correction_doc_rev_id"]
        unlinked = next(c for c in m_sib["cases"][0]["pre_correction"]["candidates"] if not c["paths"])
        unlinked["doc_rev_id"] = corr_drev
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_sib, now=TEST_NOW)

        # Round 3 Should-fix 6: Same prior line node_id used with to_kind='note' -> rejected!
        m_kind = deepcopy(base)
        linked = next(c for c in m_kind["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][0]["to_kind"] = "note"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_kind, now=TEST_NOW)

        # Round 3 Should-fix 10: Contradictory evidence metadata on verifier -> rejected!
        m_ev = deepcopy(base)
        revise_out = next(
            o for o in m_ev["cases"][0]["outcomes"]["candidates"].values() if o["status"] == "verified_revise"
        )
        ver = next(e for e in revise_out["current_verdicts"] if e["provenance"] == "independently_verified")
        ver["evidence_kind"] = "note"
        ver["evidence_is_correction"] = False
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_ev, now=TEST_NOW)

        # Round 3 Should-fix 11: Fabricated later latest_review_recorded_at & non-null with 0 reviews -> rejected!
        m_fab = deepcopy(base)
        m_fab["cases"][0]["outcomes"]["latest_review_recorded_at"] = "2026-06-14T00:00:00Z"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_fab, now=TEST_NOW)

        m_empty_ts = _make_synthetic_bundle(
            tag="emptyts", recorded_at="2026-06-04T09:00:00Z", verdicts=("missing", "missing")
        )
        m_empty_ts["cases"][0]["outcomes"]["latest_review_recorded_at"] = "2026-06-04T09:01:00Z"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_empty_ts, now=TEST_NOW)

        # Round 3 Nit 16: Arbitrary suffix on export_policy_digest -> rejected!
        m_dig = deepcopy(base)
        m_dig["export_metadata"]["export_policy_digest"] = "sha256:confidential acquisition details"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_dig, now=TEST_NOW)

        # Round 3 Should-fix 12 + Round 4 Nit 1: CLI enforces live wall-clock expiry (no --now override),
        # constructed relative to current UTC clock so it stays expired on any date.
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        cli_expired = _make_synthetic_bundle(
            tag="cli-exp",
            recorded_at=(now_utc - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            exported_at=(now_utc - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires_at=(now_utc - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            expired_path = Path(tmp) / "expired.replay.json"
            expired_path.write_text(json.dumps(cli_expired), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(HERE / "benchmark.py"), "--input", str(expired_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("expired", proc.stderr)

    def test_round4_cross_case_future_correction_bindings_evidence_kind_expiry_and_report_mode(self):
        # Round 4 Blocker 3: Same-project two-event mutation: commit 9's correction revision
        # injected into commit 5's unlinked candidate must be rejected by both export and benchmark.
        b5 = _make_synthetic_bundle(tag="p-ev5", recorded_at="2026-06-04T09:00:00Z", project_hex="1" * 16)
        b9 = _make_synthetic_bundle(tag="p-ev9", recorded_at="2026-06-05T09:00:00Z", project_hex="1" * 16)
        b5["cases"][0]["timeline"]["commit_order"] = 5
        b5["cases"][0]["timeline"]["before_through"] = 4
        b9["cases"][0]["timeline"]["commit_order"] = 9
        b9["cases"][0]["timeline"]["before_through"] = 8
        b9["cases"][0]["scope_id"] = b5["cases"][0]["scope_id"]

        b5_mut = deepcopy(b5)
        unlinked = next(c for c in b5_mut["cases"][0]["pre_correction"]["candidates"] if not c["paths"])
        unlinked["node_id"] = b9["cases"][0]["timeline"]["correction_node_id"]
        unlinked["doc_rev_id"] = b9["cases"][0]["timeline"]["correction_doc_rev_id"]
        with self.assertRaises(export.ExportProtocolError):
            export._check_cross_case_future_corrections([b5_mut["cases"][0], b9["cases"][0]])
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b5_mut, b9], now=TEST_NOW)

        # Round 4 Should-fix 4: Verified retain pair pointing evidence_id to candidate's line node_id
        # with evidence_kind='note' conflicts with common node-kind registry -> rejected!
        m_evkind = deepcopy(b5)
        cand_line_nid = m_evkind["cases"][0]["pre_correction"]["candidates"][0]["node_id"]
        ret_out = next(
            o for o in m_evkind["cases"][0]["outcomes"]["candidates"].values() if o["status"] == "verified_retain"
        )
        for v in ret_out["current_verdicts"]:
            v["evidence_id"] = cand_line_nid
            v["evidence_kind"] = "note"
            v["evidence_is_correction"] = False
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_evkind, now=TEST_NOW)

        # Round 4 Should-fix 7: Two cases in same namespace binding same node_id to different
        # doc_id/doc_rev_id -> rejected across cases!
        b_other = _make_synthetic_bundle(tag="p-ev-other", recorded_at="2026-06-06T09:00:00Z")
        b_other_conflict = deepcopy(b_other)
        c_first = next(c for c in b5["cases"][0]["pre_correction"]["candidates"] if not c["paths"])
        c_second = next(c for c in b_other_conflict["cases"][0]["pre_correction"]["candidates"] if not c["paths"])
        c_second["node_id"] = c_first["node_id"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark([b5, b_other_conflict], now=TEST_NOW)

        # Round 4 Should-fix 8: External scorer mid-run expiry aborts BEFORE sending case 2!
        b_tr = _make_synthetic_bundle(tag="exp-tr", recorded_at="2026-06-04T09:00:00Z")
        b_e1 = _make_synthetic_bundle(tag="exp-e1", recorded_at="2026-06-05T09:00:00Z")
        b_e2 = _make_synthetic_bundle(tag="exp-e2", recorded_at="2026-06-06T09:00:00Z")
        # Clock starts before expiry (12:00Z < 2026-06-16T00:00:00Z), and advances past expiry
        # once the first external scorer subprocess has run!
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "calls.log"
            plugin = Path(tmp) / "tick_scorer.py"
            plugin.write_text(
                "import json, sys\n"
                f"open({str(log_path)!r}, 'a', encoding='utf-8').write('called\\n')\n"
                "inp = json.load(sys.stdin)\n"
                "pre = inp['eval_case']['pre_correction']\n"
                "scores = {c['candidate_id']: float(len(c['paths'])) for c in pre['candidates']}\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'candidates': scores}))\n",
                encoding="utf-8",
            )

            def ticking_clock() -> datetime:
                if log_path.exists() and len(log_path.read_text(encoding="utf-8").splitlines()) >= 1:
                    return datetime(2026, 6, 17, 0, 0, 0, tzinfo=timezone.utc)
                return TEST_NOW

            with self.assertRaises(benchmark.LeakageError):
                benchmark.run_benchmark(
                    [b_tr, b_e1, b_e2],
                    explicit_split={
                        "train": [b_tr["cases"][0]["case_id"]],
                        "eval": [b_e1["cases"][0]["case_id"], b_e2["cases"][0]["case_id"]],
                    },
                    external_scorers={"ticking": f"{sys.executable} {plugin}"},
                    now_fn=ticking_clock,
                )
            # Crucially, eval case 2 was never sent after expiry!
            self.assertEqual(len(log_path.read_text(encoding="utf-8").splitlines()), 1)

        # Round 4 Should-fix 9: benchmark.py --out writes owner-only 0600 report even under umask 022.
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        b_live = _make_synthetic_bundle(
            tag="mode-check",
            recorded_at=(now_utc - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            exported_at=(now_utc - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires_at=(now_utc + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            in_path = Path(tmp) / "in.replay.json"
            out_path = Path(tmp) / "report.json"
            in_path.write_text(json.dumps(b_live), encoding="utf-8")
            old_umask = os.umask(0o022)
            try:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(HERE / "benchmark.py"),
                        "--input",
                        str(in_path),
                        "--out",
                        str(out_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
            finally:
                os.umask(old_umask)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out_path.exists())
            self.assertEqual(stat.S_IMODE(out_path.stat().st_mode), 0o600)

    def test_correction_metadata_invariance_validity_bounds_and_chronological_external_scorer(self):
        b_train = _make_synthetic_bundle(tag="inv-train", recorded_at="2026-06-04T09:00:00Z")
        b_eval1 = _make_synthetic_bundle(tag="inv-eval1", recorded_at="2026-06-05T09:00:00Z")
        b_eval2 = _make_synthetic_bundle(tag="inv-eval2", recorded_at="2026-06-10T09:00:00Z")

        # Vary correction content and dates without changing scorer inputs.
        b_train_alt = deepcopy(b_train)
        b_eval1_alt = deepcopy(b_eval1)
        b_train_alt["cases"][0]["timeline"]["correction_content_rev_id"] = (
            export.Pseudonymizer(TEST_SALT, "other", "org").content_rev_id(_csum("other"))
        )
        b_train_alt["cases"][0]["timeline"]["correction_observed"] = "2026-06-02"
        b_train_alt["cases"][0]["timeline"]["correction_valid"] = ["2026-06-02", "2026-06-03"]
        b_eval1_alt["cases"][0]["timeline"]["correction_observed"] = "2026-06-03"
        b_eval1_alt["cases"][0]["timeline"]["correction_valid"] = ["2026-06-03", "2026-06-04"]
        b_eval1_alt["cases"][0]["timeline"]["correction_content_rev_id"] = (
            export.Pseudonymizer(TEST_SALT, "other", "org").content_rev_id(_csum("other-eval"))
        )

        rep1 = benchmark.run_benchmark([b_train, b_eval1], budget=3, now=TEST_NOW)
        rep2 = benchmark.run_benchmark([b_train_alt, b_eval1_alt], budget=3, now=TEST_NOW)
        self.assertEqual(rep1["strategies"], rep2["strategies"])

        # Future-starting and empty validity intervals are inactive at boundary.
        for bad_valid in (["2026-06-10", None], ["2026-06-10", "2026-06-20"], ["2026-06-01", "2026-06-01"]):
            b_mod = deepcopy(b_train)
            cand = b_mod["cases"][0]["pre_correction"]["candidates"][0]
            cand["valid"] = bad_valid
            feats = benchmark.extract_candidate_features(b_mod["cases"][0]["pre_correction"], cand)
            self.assertEqual(feats["valid_active_at_boundary"], 0.0)

        # Round 3 Should-fix 13: External scorer processes eval cases strictly chronologically even when
        # explicit_split lists the June 10 case before the June 5 case!
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "order.log"
            plugin = Path(tmp) / "order_scorer.py"
            plugin.write_text(
                "import json, sys\n"
                f"log = open({str(log_path)!r}, 'a', encoding='utf-8')\n"
                "inp = json.load(sys.stdin)\n"
                "pre = inp['eval_case']['pre_correction']\n"
                "log.write(pre['prior_node']['node_id'] + '\\n')\n"
                "log.close()\n"
                "scores = {c['candidate_id']: float(len(c['paths'])) for c in pre['candidates']}\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'candidates': scores}))\n",
                encoding="utf-8",
            )
            benchmark.run_benchmark(
                [b_train, b_eval1, b_eval2],
                explicit_split={
                    "train": [b_train["cases"][0]["case_id"]],
                    "eval": [b_eval2["cases"][0]["case_id"], b_eval1["cases"][0]["case_id"]],
                },
                external_scorers={"ordered": f"{sys.executable} {plugin}"},
                now=TEST_NOW,
            )
            seen_order = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                seen_order,
                [
                    b_eval1["cases"][0]["pre_correction"]["prior_node"]["node_id"],
                    b_eval2["cases"][0]["pre_correction"]["prior_node"]["node_id"],
                ],
            )

            with patch.object(subprocess, "run", wraps=subprocess.run) as calls:
                for train, ev in ((b_train, b_eval1), (b_train_alt, b_eval1_alt)):
                    benchmark.run_external_scorer(f"{sys.executable} {plugin}", train["cases"], ev["cases"])
                first, second = calls.call_args_list
                self.assertEqual(first.kwargs["input"], second.kwargs["input"])

    def test_exporter_sibling_write_disconnected_path_closed_schema_superseded_verify_and_redacted_errors(self):
        pseudo = export.Pseudonymizer(TEST_SALT, "fair", "org")
        meta, items = _sample_service_case()

        # Round 3 Blocker 3: Sibling line from correction write (distinct handle, same post-write checksum).
        sib_items = deepcopy(items)
        sib_items[0]["candidate"]["revision"]["handle"] = "7" * 64
        sib_items[0]["candidate"]["revision"]["note"] = meta["correction"]["revision"]["note"]
        sib_items[0]["candidate"]["revision"]["checksum"] = meta["correction"]["revision"]["checksum"]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, sib_items, "complete", [], [])

        # Round 3 Should-fix 7: Disconnected evidence path rejected during export.
        disconn = deepcopy(items)
        other_line = deepcopy(items[0]["candidate"]["revision"])
        other_line["handle"] = "8" * 64
        disconn[0]["paths"] = [[{"from": other_line, "kind": "mentions", "to": meta["before"]["prior"]}]]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, disconn, "complete", [], [])

        # Round 3 Should-fix 8: Closed cases-v1 schema checks (missing line_id, missing observed,
        # incomplete_reasons: null, extra property on ReviewHistory).
        no_lid = deepcopy(items)
        del no_lid[0]["candidate"]["revision"]["line_id"]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, no_lid, "complete", [], [])

        no_obs = deepcopy(items)
        del no_obs[0]["candidate"]["observed"]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, no_obs, "complete", [], [])

        null_reasons_page = {
            "version": 1,
            "status": "complete",
            "case": meta["case"],
            "before": meta["before"],
            "correction": meta["correction"],
            "items": items,
            "more": False,
            "incomplete_reasons": None,
        }
        with self.assertRaises(export.ExportProtocolError):
            export._validate_detail_page(null_reasons_page, "fair", "org", "person:bea", meta["case"]["event"], False)

        # Round 3 Should-fix 9: Invalid superseded historical review (independently_verified without verifies) rejected!
        ev_obj = meta["correction"]["revision"]
        cand_h = items[0]["candidate"]["revision"]["handle"]
        bad_hist_reviews = [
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
                "amends": "1" * 64,
            },
        ]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, items, "complete", [], bad_hist_reviews)

        # Round 3 Should-fix 14: Rejected service prose never echoed in diagnostics!
        bad_prose = deepcopy(items)
        bad_prose[0]["candidate"]["reason"] = "secret acquisition prose"
        with self.assertRaises(export.ExportProtocolError) as ctx:
            export._sanitize_case(pseudo, "org", meta, bad_prose, "complete", [], [])
        self.assertNotIn("secret acquisition prose", str(ctx.exception))

        bad_date = deepcopy(items)
        bad_date[0]["candidate"]["observed"] = "The board approved the acquisition"
        with self.assertRaises(export.ExportProtocolError) as ctx2:
            export._sanitize_case(pseudo, "org", meta, bad_date, "complete", [], [])
        self.assertNotIn("The board approved the acquisition", str(ctx2.exception))

        # Round 4 Should-fix 3: Same handle with conflicting line/line_id between candidate and path origin -> rejected!
        bad_occ = deepcopy(items)
        bad_from = deepcopy(items[0]["candidate"]["revision"])
        bad_from["line"] = 7
        bad_from["line_id"] = "999999999999"
        bad_occ[0]["paths"] = [[{"from": bad_from, "kind": "src", "to": meta["before"]["prior"]}]]
        with self.assertRaises(export.ExportProtocolError):
            export._sanitize_case(pseudo, "org", meta, bad_occ, "complete", [], [])

        # Round 4 Should-fix 5: Verifier must be a person: actor and have a disjoint identity chain!
        orig_rev = {
            "id": "1" * 64,
            "event": meta["case"]["event"],
            "candidate": cand_h,
            "verdict": "revise",
            "evidence": ev_obj,
            "reviewer": "person:alex",
            "identity_trust": "credential",
            "provenance": "human",
            "recorded_at": "2026-06-04T09:01:00Z",
        }
        for bad_verifier in ("agent:bot", "person:alex > agent:helper", "agent:helper > person:alex"):
            bad_ver_reviews = [
                orig_rev,
                {
                    "id": "2" * 64,
                    "event": meta["case"]["event"],
                    "candidate": cand_h,
                    "verdict": "revise",
                    "evidence": ev_obj,
                    "reviewer": bad_verifier,
                    "identity_trust": "credential",
                    "provenance": "independently_verified",
                    "recorded_at": "2026-06-04T09:02:00Z",
                    "verifies": "1" * 64,
                },
            ]
            with self.assertRaises(export.ExportProtocolError):
                export._sanitize_case(pseudo, "org", meta, items, "complete", [], bad_ver_reviews)

        # Round 4 Should-fix 6: Later detail page with before.through=True (vs 1) rejected by exact JSON type checks!
        p1 = {
            "version": 1,
            "status": "partial",
            "case": meta["case"],
            "before": {**meta["before"], "through": 1},
            "correction": meta["correction"],
            "items": items,
            "more": True,
            "cursor": "c1",
        }
        p2 = {
            "version": 1,
            "status": "complete",
            "case": meta["case"],
            "before": {**meta["before"], "through": True},
            "correction": meta["correction"],
            "items": [],
            "more": False,
        }
        export._validate_detail_page(p1, "fair", "org", "person:bea", meta["case"]["event"], False)
        with self.assertRaises(export.ExportProtocolError):
            export._validate_detail_page(p2, "fair", "org", "person:bea", meta["case"]["event"], False)
        self.assertFalse(export.exact_json_equal({"through": 1}, {"through": True}))


class ReplayLiveServiceTest(unittest.TestCase):
    def test_fixture_save_refuses_revoked_credential(self):
        binary = _binary_path()
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "exports"
            real_save = export.export_to_file

            def revoke_before_save(**kwargs):
                root, cred_id = credentials[kwargs["token"]]
                live_read.revoke_credential(binary, root, cred_id)
                return real_save(**kwargs)

            credentials = {}
            issue = live_read.issue_credential

            def remember_credential(binary, root, person):
                cred = issue(binary, root, person)
                credentials[cred["token"]] = (root, cred["id"])
                return cred

            with patch.object(live_read, "issue_credential", remember_credential), patch.object(
                export, "export_to_file", revoke_before_save
            ), self.assertRaises(export.ExportAuthorizationError):
                fixture.run_end_to_end(binary, out_dir=out_dir)
            self.assertFalse(list(out_dir.glob("*")))

    def test_end_to_end_two_client_export_replay_and_external_scorer(self):
        binary = _binary_path()
        with tempfile.TemporaryDirectory(prefix="exograph-replay-e2e-") as tmp:
            export_dir = Path(tmp) / "exports"
            result = fixture.run_end_to_end(binary, budget=3, out_dir=export_dir)

            self.assertTrue(result["deterministic"])
            self.assertTrue(result["rebuilt_after_later_edit"])
            self.assertTrue(result["pre_edit_matches_post_rebuild"])
            self.assertEqual(
                result["revocation_checks"],
                {
                    "unlisted_exporter_denied": True,
                    "outsider_service_denied": True,
                    "mid_export_grant_revocation_blocked": True,
                    "mid_export_reader_revocation_blocked": True,
                    "revoked_credential_blocked": True,
                },
            )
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

            # Round 3 Nit 17: Pin exact published fixture totals.
            report = result["benchmark"]
            self.assertEqual(report["dataset"]["total_exported_cases"], 9)
            self.assertEqual(report["dataset"]["scorable_cases"], 7)
            self.assertEqual(report["dataset"]["excluded_cases"], 2)
            self.assertEqual(report["dataset"]["distinct_projects"], 4)
            self.assertTrue(report["dataset"]["store_complete"])
            self.assertTrue(report["dataset"]["synthetic"])

            self.assertTrue(report["split"]["forward_in_time"])
            self.assertTrue(report["split"]["label_availability_before_eval"])
            self.assertTrue(report["split"]["disjoint_projects"])
            self.assertTrue(report["split"]["disjoint_source_lineage"])
            self.assertTrue(report["split"]["disjoint_graph_entities"])
            self.assertEqual(report["split"]["train_cases"], 4)
            self.assertEqual(report["split"]["eval_cases"], 3)
            self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")
            self.assertIn("constructed_synthetic_data", report["sample_sufficiency"]["reasons"])

            cov = report["review_coverage"]
            self.assertEqual(cov["total_candidates"], 81)
            self.assertEqual(cov["verified_revise"], 19)
            self.assertEqual(cov["verified_retain"], 43)
            self.assertEqual(cov["unverified"], 0)
            self.assertEqual(cov["disputed"], 1)
            self.assertEqual(cov["uncertain"], 1)
            self.assertEqual(cov["missing"], 17)

            exclusion_reasons = {r for ex in report["exclusions"] for r in ex["reasons"]}
            self.assertEqual(exclusion_reasons, {"missing_reviews", "uncertain_reviews", "disputed_reviews"})

            for name in ("typed_traversal", "heuristic", "non_neural_ranker"):
                strat = report["strategies"][name]
                self.assertEqual(strat["status"], "evaluated")
                self.assertEqual(strat["budget"], 3)
                self.assertEqual(strat["total_inspections_used"], 9)
                self.assertEqual(strat["total_verified_revisions"], 8)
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
            self.assertEqual(cli_report["strategies"]["mock_gnn"]["total_verified_revisions"], 8)
            self.assertTrue(cli_report["dataset"]["synthetic"])

    def check_commit_rechecks(self, binary, root, vault, auth_file, token):
        work = auth_file.parent
        out = work / "retention.json"
        readers = ["person:alex", "person:bea"]
        original_get = export.ServiceClient.get_json
        with live_read.api_server(binary, root) as addr:
            def save():
                export.export_to_file(
                    out_path=out, base_url=f"http://{addr}", auth_file=auth_file,
                    token=token, salt=TEST_SALT,
                )

            for scenario in ("shorter", "local_first", "access_revoked"):
                with self.subTest(scenario=scenario):
                    seconds = 120 if scenario == "local_first" else 7200
                    deadline = export.format_utc(datetime.now(timezone.utc) + timedelta(seconds=seconds))
                    fixture._write_auth_file(
                        auth_file, project="dock", scope=vault, exporters=["person:bea"], expires_at=deadline,
                    )
                    changed = []

                    def change_policy(client, path, params=None):
                        if path != "/api/cases/reviews" or not list(work.glob(".replay-export-*")):
                            return original_get(client, path, params)
                        changed.append(True)
                        if scenario == "access_revoked":
                            # Revoke just after the last review response.
                            response = original_get(client, path, params)
                            live_read.write_policy(root, "dock", vault, 3600, readers[:1], reviewers=readers[:1])
                            return response
                        # Shorten retention before serving the final review request.
                        live_read.write_policy(root, "dock", vault, 600, readers, reviewers=readers)
                        return original_get(client, path, params)

                    try:
                        with patch.object(export.ServiceClient, "get_json", change_policy):
                            if scenario == "local_first":
                                save()
                                self.assertEqual(json.loads(out.read_text())["export_metadata"]["expires_at"], deadline)
                            elif scenario == "access_revoked":
                                with self.assertRaises(export.ExportAuthorizationError):
                                    save()
                            else:
                                with self.assertRaisesRegex(export.ExportProtocolError, "expiry shortened"):
                                    save()
                        self.assertTrue(changed)
                        self.assertEqual(out.exists(), scenario == "local_first")
                        self.assertEqual(list(work.glob(".replay-export-*")), [])
                    finally:
                        out.unlink(missing_ok=True)
                        live_read.write_policy(root, "dock", vault, 3600, readers, reviewers=readers)
                        fixture._write_auth_file(auth_file, project="dock", scope=vault, exporters=["person:bea"])

    def test_live_mid_export_amendment_write_stage_revocation_purge_and_vault_revocation(self):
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
            live_read.write_policy(
                root, "dock", vault, 3600, ["person:alex", "person:bea"], reviewers=["person:alex", "person:bea"]
            )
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
            alex_cred = live_read.issue_credential(binary, root, "person:alex")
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

            self.check_commit_rechecks(binary, root, vault, auth_file, bea_cred["token"])

            # Round 4 Should-fix 1: Store starts complete; introducing a store gap during write_stage_hook
            # before os.replace aborts commit so a stale store_complete=true bundle is never written.
            with live_read.api_server(binary, root) as addr:
                gap_out = work / "gap-before-commit.replay.json"

                def introduce_store_gap():
                    (next(writes_dir.glob("*/*.jsonl")).parent / "torn.jsonl").write_bytes(b'{"torn"')
                    with probe.client(binary, root, "alex") as writer:
                        fixture._append_row(
                            writer,
                            vault,
                            {
                                "id": "s3",
                                "note": "source.md",
                                "title": "Source",
                                "category": "supersedes",
                                "replaces": "s2",
                                "text": "Limit is 2.",
                                "date": "2026-06-03",
                            },
                            revs,
                        )

                with self.assertRaises(export.ExportProtocolError) as gap_ctx:
                    export.export_to_file(
                        out_path=gap_out,
                        base_url=f"http://{addr}",
                        auth_file=auth_file,
                        token=bea_cred["token"],
                        salt=TEST_SALT,
                        write_stage_hook=introduce_store_gap,
                    )
                self.assertIn("store completeness changed", str(gap_ctx.exception))
                self.assertFalse(gap_out.exists())
                self.assertEqual(list(work.glob(".replay-export-*")), [])

            with live_read.api_server(binary, root) as addr:
                listed = live_read.paginate_list(addr, bea_cred["token"], limit=10)
                events = [c["event"] for _, page in listed for c in page["cases"]]
                self.assertEqual(len(events), 2)
                e1_pages = live_read.paginate_case(addr, bea_cred["token"], events[0], limit=10)
                cand_h = e1_pages[0][1]["items"][0]["candidate"]["revision"]["handle"]
                corr_h = e1_pages[0][1]["correction"]["revision"]["handle"]
                first_rev = live_read.submit(
                    addr,
                    alex_cred["token"],
                    {
                        "event": events[0],
                        "candidate": cand_h,
                        "verdict": "revise",
                        "evidence": corr_h,
                        "request_id": fixture._req_id("dock:e1:alex"),
                    },
                )
                live_read.submit(
                    addr,
                    bea_cred["token"],
                    {
                        "event": events[0],
                        "candidate": cand_h,
                        "verdict": "revise",
                        "evidence": corr_h,
                        "request_id": fixture._req_id("dock:e1:bea"),
                        "verifies": first_rev["id"],
                    },
                )

                # Round 3 Blocker 4: If a reviewer amends their judgment during export (via recheck_hook),
                # export aborts rather than committing obsolete verified outcomes!
                amended_out = work / "amended.replay.json"

                def amend_during_export():
                    live_read.submit(
                        addr,
                        alex_cred["token"],
                        {
                            "event": events[0],
                            "candidate": cand_h,
                            "verdict": "retain",
                            "evidence": corr_h,
                            "request_id": fixture._req_id("dock:e1:alex-amend"),
                            "amends": first_rev["id"],
                        },
                    )

                with self.assertRaises(export.ExportProtocolError):
                    export.export_to_file(
                        out_path=amended_out,
                        base_url=f"http://{addr}",
                        auth_file=auth_file,
                        token=bea_cred["token"],
                        salt=TEST_SALT,
                        recheck_hook=amend_during_export,
                    )
                self.assertFalse(amended_out.exists())

                # Round 4 Blocker 2: A fresh export AFTER Alex amended R1 to `retain` (and BEFORE Bea amends)
                # must succeed cleanly, preserving the disagreement as `disputed`, marking Bea's obsolete
                # verification `verification_active: False`, and excluding the affected case from scoring!
                post_amend_bundle = export.export_cases(
                    base_url=f"http://{addr}",
                    auth_file=auth_file,
                    token=bea_cred["token"],
                    salt=TEST_SALT,
                    synthetic=True,
                )
                self.assertEqual(len(post_amend_bundle["cases"]), 2)
                e1_case = next(
                    c for c in post_amend_bundle["cases"] if c["outcomes"]["review_count"] == 3
                )
                e1_cand_out = next(iter(e1_case["outcomes"]["candidates"].values()))
                self.assertEqual(e1_cand_out["status"], "disputed")
                self.assertFalse(e1_cand_out["has_independent_verification"])
                self.assertIsNone(e1_cand_out["verified_verdict"])
                bea_entry = next(
                    e for e in e1_cand_out["current_verdicts"] if e["provenance"] == "independently_verified"
                )
                self.assertIs(bea_entry["verification_active"], False)
                post_amend_report = benchmark.run_benchmark([post_amend_bundle], budget=3)
                self.assertEqual(post_amend_report["review_coverage"]["disputed"], 1)
                self.assertIn(
                    "disputed_reviews",
                    {r for ex in post_amend_report["exclusions"] for r in ex["reasons"]},
                )

                # No identifier or policy fingerprint survives a change of study salt.
                other_study = export.export_cases(
                    base_url=f"http://{addr}", auth_file=auth_file, token=bea_cred["token"],
                    salt=b"other-study-salt-0123456789abcdef", synthetic=True,
                )

                def identifiers(bundle):
                    return set(re.findall(r"[a-z]+_[a-f0-9]{16}|sha256:[a-f0-9]{64}", json.dumps(bundle)))

                with self.subTest(check="study isolation"):
                    self.assertTrue(identifiers(post_amend_bundle).isdisjoint(identifiers(other_study)))

                # Round 4 Blocker 1: Revoking local export authorization AFTER the final HTTP requests finish
                # (immediately before deadline check and os.replace) must still abort commit!
                after_net_out = work / "after-net-revoked.replay.json"

                for commit_stage in (False, True):
                    with self.subTest(commit_stage=commit_stage):
                        revoked = []

                        def revoke_after_network():
                            if bool(list(work.glob(".replay-export-*"))) != commit_stage:
                                return
                            revoked.append(True)
                            fixture._write_auth_file(
                                auth_file, project="dock", scope=vault, exporters=["person:bea"],
                                allow_export=False,
                            )

                        try:
                            with self.assertRaises(export.ExportAuthorizationError):
                                export.export_to_file(
                                    out_path=after_net_out,
                                    base_url=f"http://{addr}",
                                    auth_file=auth_file,
                                    token=bea_cred["token"],
                                    salt=TEST_SALT,
                                    after_network_recheck_hook=revoke_after_network,
                                )
                            self.assertEqual(revoked, [True])
                            self.assertFalse(after_net_out.exists())
                            self.assertEqual(list(work.glob(".replay-export-*")), [])
                        finally:
                            fixture._write_auth_file(
                                auth_file, project="dock", scope=vault, exporters=["person:bea"]
                            )

                # Now restore a clean current judgment by bea (amending her obsolete verification) so subsequent exports test unverified consensus.
                e1_hist = live_read.reviews(addr, bea_cred["token"], events[0])
                bea_prev = [r for r in e1_hist if r["reviewer"] == "person:bea"][-1]
                live_read.submit(
                    addr,
                    bea_cred["token"],
                    {
                        "event": events[0],
                        "candidate": cand_h,
                        "verdict": "retain",
                        "evidence": corr_h,
                        "request_id": fixture._req_id("dock:e1:bea-amend"),
                        "amends": bea_prev["id"],
                    },
                )

                # Round 3 Blocker 2: Revoking export authorization during the write stage (right before os.replace)
                # aborts commit and leaves neither output nor temp file!
                write_revoked_out = work / "write-revoked.replay.json"

                def revoke_at_write_stage():
                    fixture._write_auth_file(
                        auth_file,
                        project="dock",
                        scope=vault,
                        exporters=["person:bea"],
                        allow_export=False,
                    )

                try:
                    with self.assertRaises(export.ExportAuthorizationError):
                        export.export_to_file(
                            out_path=write_revoked_out,
                            base_url=f"http://{addr}",
                            auth_file=auth_file,
                            token=bea_cred["token"],
                            salt=TEST_SALT,
                            write_stage_hook=revoke_at_write_stage,
                        )
                    self.assertFalse(write_revoked_out.exists())
                    self.assertEqual(list(work.glob(".replay-export-*")), [])
                finally:
                    fixture._write_auth_file(
                        auth_file, project="dock", scope=vault, exporters=["person:bea"]
                    )

                # Mid-export purge of case B aborts export and writes nothing.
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
                # Two reviewers both hold unlinked human `retain` verdicts -> counted as `unverified` (not single-reviewer).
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
