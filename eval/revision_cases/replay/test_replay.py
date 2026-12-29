#!/usr/bin/env python3
"""Unit and live-service integration tests for privacy-scoped replay export and benchmarking."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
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
    exported_at: str = "2026-06-15T00:00:00Z",
    expires_at: str = "2026-06-16T00:00:00Z",
    project_hex: str | None = None,
    lineage_hex: str | None = None,
    complete: bool = True,
    verdicts: tuple[str, str] = ("verified_revise", "verified_retain"),
) -> dict:
    p = export.Pseudonymizer(b"unit-test-salt-0123456789abcdef", f"proj-{tag}", "org")
    project_id = f"proj_{project_hex}" if project_hex else p.project_id()
    lineage_id = f"src_{lineage_hex}" if lineage_hex else p.source_lineage_id("source.md")
    prior_node_id = p.node_id(f"prior-{tag}")
    prior_doc_id = p.doc_id("source.md")
    c0_id = p.candidate_id(f"c0-{tag}")
    c0_node = p.node_id(f"c0-{tag}")
    c0_doc = p.doc_id(f"d0-{tag}.md")
    c1_id = p.candidate_id(f"c1-{tag}")
    c1_node = p.node_id(f"c1-{tag}")
    c1_doc = p.doc_id(f"d1-{tag}.md")
    rev_a = p.reviewer_id("person:alex", "credential")
    rev_b = p.reviewer_id("person:bea", "credential")

    def mk_outcome(status: str) -> dict:
        rev_time = recorded_at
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

    cands = [
        {
            "candidate_id": c0_id,
            "node_id": c0_node,
            "doc_id": c0_doc,
            "reason": "decision",
            "observed": "2026-06-01",
            "valid": ["2026-06-01", None],
            "paths_truncated": False,
            "paths": [
                [
                    {
                        "from_id": c0_node,
                        "from_doc_id": c0_doc,
                        "from_kind": "line",
                        "edge_kind": "src",
                        "to_id": prior_node_id,
                        "to_doc_id": prior_doc_id,
                        "to_kind": "line",
                    }
                ]
            ],
        },
        {
            "candidate_id": c1_id,
            "node_id": c1_node,
            "doc_id": c1_doc,
            "reason": "decision",
            "observed": "2026-06-01",
            "valid": ["2026-06-01", None],
            "paths_truncated": False,
            "paths": [],
        },
    ]
    cands.sort(key=lambda c: c["candidate_id"])
    raw_out = {c0_id: mk_outcome(verdicts[0]), c1_id: mk_outcome(verdicts[1])}
    outcomes_cands = {k: raw_out[k] for k in sorted(raw_out)}
    missing = sum(1 for o in outcomes_cands.values() if o["status"] == "missing")
    vr = sum(1 for o in outcomes_cands.values() if o["status"] == "verified_revise")
    vt = sum(1 for o in outcomes_cands.values() if o["status"] == "verified_retain")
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
            "case_count": 1,
            "projects": [project_id],
            "store_complete": complete,
            "store_incomplete_reasons": [] if complete else ["store_gap"],
        },
        "cases": [
            {
                "case_id": p.case_id(f"ev-{tag}"),
                "project_id": project_id,
                "scope_id": p.scope_id(),
                "source_lineage_id": lineage_id,
                "timeline": {
                    "recorded_at": recorded_at,
                    "commit_order": 5,
                    "before_through": 4,
                },
                "pre_correction": {
                    "complete": complete,
                    "page_status": "complete" if complete else "incomplete",
                    "incomplete_reasons": [] if complete else ["incomplete_capture"],
                    "prior_node": {
                        "node_id": prior_node_id,
                        "doc_id": prior_doc_id,
                        "kind": "line",
                    },
                    "correction_meta": {
                        "observed": "2026-06-03",
                        "valid": ["2026-06-02", None],
                    },
                    "candidates": cands,
                },
                "outcomes": {
                    "review_count": sum(o["history_length"] for o in outcomes_cands.values()),
                    "candidates": outcomes_cands,
                    "coverage": cov,
                },
            }
        ],
    }


class ReplayOfflineGuardsTest(unittest.TestCase):
    def test_split_rejects_project_lineage_and_temporal_leakage(self):
        b_early = _make_synthetic_bundle(tag="early", recorded_at="2026-06-04T09:00:00Z")
        b_late = _make_synthetic_bundle(tag="late", recorded_at="2026-06-05T09:00:00Z")

        # Valid forward disjoint split succeeds.
        report = benchmark.run_benchmark([b_early, b_late], budget=3, synthetic_fixture=True)
        self.assertTrue(report["split"]["forward_in_time"])
        self.assertTrue(report["split"]["disjoint_projects"])
        self.assertTrue(report["split"]["disjoint_source_lineage"])
        self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")

        # Explicit reverse-time split is rejected.
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, b_late],
                explicit_split={
                    "train": [b_late["cases"][0]["case_id"]],
                    "eval": [b_early["cases"][0]["case_id"]],
                },
            )

        # Shared project_id across train/eval boundary is rejected.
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
            )

        # Shared source_lineage_id across DISTINCT projects is also rejected.
        shared_lin_late = _make_synthetic_bundle(
            tag="late-same-lineage",
            recorded_at="2026-06-05T09:00:00Z",
            lineage_hex=b_early["cases"][0]["source_lineage_id"].split("_", 1)[1],
        )
        with self.assertRaises(benchmark.LeakageError):
            benchmark.run_benchmark(
                [b_early, shared_lin_late],
                explicit_split={
                    "train": [b_early["cases"][0]["case_id"]],
                    "eval": [shared_lin_late["cases"][0]["case_id"]],
                },
            )
        # Auto-splitter groups shared lineage into one component and refuses to train with leakage.
        auto_shared = benchmark.run_benchmark([b_early, shared_lin_late], budget=3)
        self.assertEqual(auto_shared["strategies"]["non_neural_ranker"]["status"], "untrained_insufficient_split")
        self.assertEqual(auto_shared["sample_sufficiency"]["label"], "insufficient")

    def test_bundle_validation_rejects_forged_coverage_self_verify_and_privacy_leaks(self):
        base = _make_synthetic_bundle(tag="val", recorded_at="2026-06-04T09:00:00Z")

        # 1. Review timestamp earlier than correction recorded_at.
        m_early_rev = deepcopy(base)
        first_cand = next(iter(m_early_rev["cases"][0]["outcomes"]["candidates"].values()))
        first_cand["current_verdicts"][0]["recorded_at"] = "2026-06-04T08:59:59Z"
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_early_rev)

        # 2. Forged self-verification (verifies_reviewer_id == reviewer_id).
        m_self = deepcopy(base)
        first_cand = next(iter(m_self["cases"][0]["outcomes"]["candidates"].values()))
        v_entry = next(e for e in first_cand["current_verdicts"] if e["provenance"] == "independently_verified")
        v_entry["verifies_reviewer_id"] = v_entry["reviewer_id"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_self)

        # 3. Forged coverage claiming exhaustive on a missing-review case.
        m_missing = _make_synthetic_bundle(
            tag="miss", recorded_at="2026-06-04T09:00:00Z", verdicts=("verified_revise", "missing")
        )
        m_missing["cases"][0]["outcomes"]["coverage"]["exhaustive_independent_review"] = True
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_missing)

        # 4. Path hop not originating at candidate node.
        m_hop = deepcopy(base)
        linked = next(c for c in m_hop["cases"][0]["pre_correction"]["candidates"] if c["paths"])
        linked["paths"][0][0]["from_id"] = "node_" + "0" * 16
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_hop)

        # 5. Privacy violation (personal ID or note path injected into export metadata).
        m_pii = deepcopy(base)
        m_pii["export_metadata"]["store_incomplete_reasons"] = ["person:bea leaked"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_pii)

        # 6. Expired export metadata (expires_at <= exported_at).
        m_exp = deepcopy(base)
        m_exp["export_metadata"]["expires_at"] = m_exp["export_metadata"]["exported_at"]
        with self.assertRaises(benchmark.LeakageError):
            benchmark.validate_replay_bundle(m_exp)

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

            # Symlink rejected.
            link = work / "auth-link.json"
            link.symlink_to(real)
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(link, now)

            # Expired grant rejected.
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(real, now + timedelta(hours=2))

            # Duplicate key rejected.
            dup = work / "dup.json"
            dup.write_text(
                '{"version":1,"allow_export":false,"allow_export":true,"project":"fair",'
                '"scope":"org","authorized_exporters":["person:bea"],"retention_seconds":3600,'
                '"expires_at":"2026-06-04T13:00:00Z"}',
                encoding="utf-8",
            )
            with self.assertRaises(export.ExportAuthorizationError):
                export.load_export_authorization(dup, now)

            # World-readable token file rejected.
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
            self.assertTrue(report["split"]["disjoint_projects"])
            self.assertTrue(report["split"]["disjoint_source_lineage"])
            self.assertEqual(report["split"]["train_cases"], 4)
            self.assertEqual(report["split"]["eval_cases"], 3)
            self.assertEqual(report["sample_sufficiency"]["label"], "insufficient")
            self.assertIn("constructed_synthetic_data", report["sample_sufficiency"]["reasons"])

            # Incomplete-review case is preserved in exclusions and coverage (never treated as negative).
            self.assertGreaterEqual(report["dataset"]["excluded_cases"], 1)
            exclusion_reasons = {r for ex in report["exclusions"] for r in ex["reasons"]}
            self.assertTrue({"missing_reviews", "uncertain_reviews", "disputed_reviews"} <= exclusion_reasons)
            self.assertGreaterEqual(report["review_coverage"]["disputed"], 1)
            self.assertGreaterEqual(report["review_coverage"]["uncertain"], 1)
            self.assertGreaterEqual(report["review_coverage"]["missing"], 1)

            # All three strategies evaluated under budget K=3.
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

            # Verify exported files are 0600 and pass benchmark CLI + external GNN plugin contract.
            exported_files = sorted(export_dir.glob("*.replay.json"))
            self.assertEqual(len(exported_files), 4)
            for path in exported_files:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

            # Write a reference external scorer script that asserts eval input has ZERO outcomes.
            plugin = Path(tmp) / "mock_gnn_scorer.py"
            plugin.write_text(
                "import json, sys\n"
                "inp = json.load(sys.stdin)\n"
                "assert inp['format'] == 'exograph-scorer-input-v1'\n"
                "scores = []\n"
                "for item in inp['eval']:\n"
                "    assert set(item.keys()) == {'case_index', 'pre_correction'}\n"
                "    cand_scores = {}\n"
                "    for c in item['pre_correction']['candidates']:\n"
                "        has_src = any(any(h['edge_kind'] == 'src' for h in p) for p in c['paths'])\n"
                "        has_line = any(any(h['to_kind'] == 'line' for h in p) for p in c['paths'])\n"
                "        cand_scores[c['candidate_id']] = (2.0 if has_src else 0.0) + (1.5 if has_line else 0.0) + (0.5 if c['paths'] else 0.0)\n"
                "    scores.append({'case_index': item['case_index'], 'candidates': cand_scores})\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'scores': scores}))\n",
                encoding="utf-8",
            )

            cli_cmd = [sys.executable, str(HERE / "benchmark.py"), "--budget", "3", "--synthetic"]
            for path in exported_files:
                cli_cmd.extend(["--input", str(path)])
            cli_cmd.extend(["--external-scorer", f"mock_gnn={sys.executable} {plugin}"])
            proc = subprocess.run(cli_cmd, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cli_report = json.loads(proc.stdout)
            self.assertIn("mock_gnn", cli_report["strategies"])
            self.assertEqual(cli_report["strategies"]["mock_gnn"]["status"], "evaluated")
            self.assertEqual(cli_report["strategies"]["mock_gnn"]["total_verified_revisions"], 8)

            # Malformed external scorer (missing candidate key) is rejected cleanly.
            bad_plugin = Path(tmp) / "bad_gnn_scorer.py"
            bad_plugin.write_text(
                "import json, sys\n"
                "inp = json.load(sys.stdin)\n"
                "scores = [{'case_index': i['case_index'], 'candidates': {}} for i in inp['eval']]\n"
                "print(json.dumps({'format': 'exograph-scorer-output-v1', 'version': 1, 'scores': scores}))\n",
                encoding="utf-8",
            )
            bad_cmd = [sys.executable, str(HERE / "benchmark.py"), "--budget", "3"]
            for path in exported_files:
                bad_cmd.extend(["--input", str(path)])
            bad_cmd.extend(["--external-scorer", f"bad_gnn={sys.executable} {bad_plugin}"])
            bad_proc = subprocess.run(bad_cmd, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(bad_proc.returncode, 1)
            self.assertIn("candidate keys mismatch", bad_proc.stderr)

    def test_cli_confirmation_vault_revocation_incomplete_capture_and_unverified_review(self):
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

            # Create a second event with a torn write log so before.complete = False.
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
                # Submit ONE single-reviewer human verdict on event 1 (unverified, not independently verified).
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
                ]
                # 1. --out without --confirm-export is refused (exit 2) and writes nothing.
                p_refuse = subprocess.run(
                    base_cmd + ["--out", str(out_file)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(p_refuse.returncode, 2)
                self.assertFalse(out_file.exists())

                # 2. Preview without --out succeeds and writes nothing.
                p_preview = subprocess.run(base_cmd, capture_output=True, text=True, timeout=30, check=False)
                self.assertEqual(p_preview.returncode, 0, p_preview.stderr)
                self.assertIn("PREVIEW ONLY", p_preview.stdout)
                self.assertFalse(out_file.exists())

                # 3. Confirmed export succeeds and writes 0600 file preserving both unverified & incomplete cases.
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
                report = benchmark.run_benchmark([bundle], budget=3, synthetic_fixture=True)
                self.assertEqual(report["dataset"]["total_exported_cases"], 2)
                self.assertEqual(report["dataset"]["scorable_cases"], 0)
                self.assertEqual(report["review_coverage"]["unverified_single_reviewer"], 1)
                self.assertEqual(report["review_coverage"]["missing"], 1)
                all_reasons = {r for ex in report["exclusions"] for r in ex["reasons"]}
                self.assertIn("unverified_reviews", all_reasons)
                self.assertIn("incomplete_capture", all_reasons)
                self.assertIn("missing_reviews", all_reasons)

                # 4. Revoke bea's team/ops vault membership in exograph.toml (bea STILL in readers and export auth!).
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
