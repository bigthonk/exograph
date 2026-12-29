#!/usr/bin/env python3
"""Colocated tests for examples/expiry-review using public synthetic fixtures.

Runs against the real portable `exograph` binary in isolated temporary homes.
No network, private data, credentials, or model calls.
"""

import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import expiry_review

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BINARY = Path(os.environ.get("EXOGRAPH", REPO / "rattle/rust/target/debug/exograph"))


def lid(line):
    return expiry_review.line_id_of(line)


def tree_digest(root):
    """Map every regular file relative path under root to its SHA-256 digest."""
    out = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            rel = str(path.relative_to(root))
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class ParserUnitTests(unittest.TestCase):
    def test_effective_parsing_and_malformed_detection(self):
        good = "- [assumption] @effective[2026-01-01,2026-04-01) Rate holds #stated (2026-01-01)"
        eff = expiry_review.parse_effective_tokens(good)
        self.assertIsNone(eff["malformed"])
        self.assertEqual(eff["from_date"], datetime.date(2026, 1, 1))
        self.assertEqual(eff["to_date"], datetime.date(2026, 4, 1))
        self.assertEqual(eff["to_precision"], "day")

        month = "- [assumption] @effective[2026-01,2026-04) Quarterly cap #stated (2026-01-05)"
        eff_m = expiry_review.parse_effective_tokens(month)
        self.assertIsNone(eff_m["malformed"])
        self.assertEqual(eff_m["to_date"], datetime.date(2026, 4, 1))
        self.assertEqual(eff_m["to_precision"], "month")

        inverted = "- [assumption] @effective[2026-05-01,2026-04-01) Backwards #stated (2026-01-01)"
        self.assertEqual(
            expiry_review.parse_effective_tokens(inverted)["malformed"],
            "inverted_effective_range",
        )

        bad = "- [assumption] @effective[2026-01-01,TBD) Unclear end #stated (2026-01-01)"
        self.assertEqual(
            expiry_review.parse_effective_tokens(bad)["malformed"],
            "malformed_effective_token",
        )

        # Open-ended @effective:DATE has no end date and is not malformed.
        open_eff = "- [fact] @effective:2024-01-01 Permanent rule #stated (2024-01-01)"
        parsed_open = expiry_review.parse_effective_tokens(open_eff)
        self.assertIsNone(parsed_open["malformed"])
        self.assertIsNone(parsed_open["to_date"])

    def test_review_deadline_parsing_ignores_prose_and_metadata(self):
        cases = [
            ("- [assumption] Check rate; review-by: 2026-04-10 #stated (2026-01-01)",
             datetime.date(2026, 4, 10), None),
            ("- [assumption] Check rate; review_by: 2026-04-10 #stated (2026-01-01)",
             datetime.date(2026, 4, 10), None),
            ("- [assumption] Check rate, review by 2026-04-10 #stated (2026-01-01)",
             datetime.date(2026, 4, 10), None),
            ("- [assumption] Check rate; review-by:2026-04-10. #stated (2026-01-01)",
             datetime.date(2026, 4, 10), None),
            ("- [fact] Security review by Alice passed #stated (2026-01-10)",
             None, None),
            ("- [fact] Noted in src:[[Review by 2026-04-10]] @m1 #stated (2026-01-10)",
             None, None),
            ("- [assumption] Needs check; review-by: TBD #stated (2026-01-10)",
             None, "invalid_review_deadline"),
            ("- [assumption] Needs check; review-by: 2026-02-30 #stated (2026-01-10)",
             None, "invalid_review_deadline"),
            ("- [fact] Temporary cap; review by 2026-04-01-02 #stated (2026-01-01)",
             None, "invalid_review_deadline"),
            ("- [fact] Temporary cap; review by 2026-04-01x #stated (2026-01-01)",
             None, "invalid_review_deadline"),
            ("- [assumption] Needs check; review by 2026-04 #stated (2026-01-10)",
             None, "imprecise_review_deadline"),
            ("- [assumption] Needs check; review-by: #stated (2026-01-10)",
             None, "invalid_review_deadline"),
            ("- [assumption] review-by: 2026-04-01 and review-by: 2026-05-01 #stated (2026-01-10)",
             None, "conflicting_review_deadlines"),
        ]
        for raw, expected_date, expected_issue in cases:
            with self.subTest(raw=raw):
                parsed = expiry_review.parse_review_deadlines(raw)
                self.assertEqual(parsed["date"], expected_date)
                self.assertEqual(parsed["issue"], expected_issue)


class EndToEndExpiryReviewTests(unittest.TestCase):
    def setUp(self):
        if not BINARY.is_file():
            self.skipTest(f"exograph binary not built at {BINARY}")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home))
        self.root = self.home / "root"
        self._init_root()

    def _init_root(self):
        (self.root / "vaults/org/sources").mkdir(parents=True)
        (self.root / "vaults/team/shipping/sources").mkdir(parents=True)
        (self.root / "vaults/team/unrelated/sources").mkdir(parents=True)
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "harbor-example"\n\n'
            '[people.alice]\n'
            'teams = ["shipping", "unrelated"]\n\n'
            '[people.bob]\n'
            'teams = []\n\n'
            '[agents.scout]\n'
            'kind = "ai"\n'
            'owner = "person:alice"\n',
            encoding="utf-8",
        )

    def write_note(self, vault, rel_path, content):
        path = self.root / "vaults" / vault / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def sync(self):
        subprocess.run(
            [str(BINARY), "sync", "--root", str(self.root), "--no-fetch"],
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )

    def run_cli(self, *args, caller="person:alice", owners=(), expected_code=0, json_mode=True):
        cmd = [
            sys.executable,
            str(HERE / "expiry_review.py"),
            "--binary", str(BINARY),
            "--root", str(self.root),
            "--as", caller,
        ]
        for owner in owners:
            cmd.extend(["--for", owner])
        if json_mode:
            cmd.append("--json")
        cmd.extend(args)
        proc = subprocess.run(cmd, env=self.env, text=True, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, expected_code, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout) if json_mode else proc.stdout

    def test_fixed_dates_same_day_boundaries_and_window_edges(self):
        self.write_note(
            "team/shipping",
            "sources/rates.md",
            "# Rates memo\nm1 Temporary courier promo ends 2026-04-01.\n"
            "m2 Packaging quote review due 2026-04-01.\n"
            "m3 Warehouse lease ends 2026-05-01, review by 2026-04-15.\n"
            "m4 Port fee estimate ends 2026-04-02.\n",
        )
        eff_line = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Temporary courier promo holds at 4 EUR/kg "
            "#stated (by:alice 2026-01-01) src:[[Rates memo]] @m1 (2026-01-01)"
        )
        rev_line = (
            "- [assumption] Packaging box estimate stays at 0.80 EUR; review-by: 2026-04-01 "
            "#inferred (by:alice 2026-01-05) src:[[Rates memo]] @m2 (2026-01-05)"
        )
        both_line = (
            "- [assumption] @effective[2026-01-01,2026-05-01) Warehouse staging rate; review-by: 2026-04-15 "
            "#stated (by:alice 2026-01-02) src:[[Rates memo]] @m3 (2026-01-02)"
        )
        edge_line = (
            "- [assumption] @effective[2026-01-01,2026-04-02) Port surcharge waiver "
            "#stated (by:alice 2026-01-02) src:[[Rates memo]] @m4 (2026-01-02)"
        )
        self.write_note(
            "team/shipping",
            "shipping/boundaries.md",
            "# Boundaries\n\n## Observations\n"
            + "\n".join([eff_line, rev_line, both_line, edge_line])
            + "\n",
        )
        self.sync()

        eff_ref = f"team/shipping:shipping/boundaries.md#^{lid(eff_line)}"
        rev_ref = f"team/shipping:shipping/boundaries.md#^{lid(rev_line)}"
        both_ref = f"team/shipping:shipping/boundaries.md#^{lid(both_line)}"
        edge_ref = f"team/shipping:shipping/boundaries.md#^{lid(edge_line)}"

        # 1. Exact window boundary: on 2026-03-18 with window=14 (through 2026-04-01),
        # 2026-04-01 is approaching, while 2026-04-02 and 2026-04-15 are beyond_window.
        r1 = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-18", "--window-days", "14")
        self.assertTrue(r1["complete"])
        self.assertEqual(r1["already_expired"], [])
        self.assertEqual([i["ref"] for i in r1["approaching_review"]], sorted([eff_ref, rev_ref]))
        self.assertEqual(r1["summary"]["beyond_window"], 2)

        # 2. Same-day boundary on 2026-04-01 (window=14 -> through 2026-04-15):
        # - @effective[...,2026-04-01) is EXCLUSIVE -> already_expired (0 days overdue).
        # - review-by: 2026-04-01 is INCLUSIVE -> approaching_review (due_today=True, 0 days remaining).
        # - both_line (review-by: 2026-04-15) and edge_line (ends 2026-04-02) are approaching.
        r2 = self.run_cli("--vault", "team/shipping", "--as-of", "2026-04-01", "--window-days", "14")
        self.assertEqual([i["ref"] for i in r2["already_expired"]], [eff_ref])
        self.assertEqual(r2["already_expired"][0]["triggers"][0]["days_overdue"], 0)
        approaching_by_ref = {i["ref"]: i for i in r2["approaching_review"]}
        self.assertEqual(set(approaching_by_ref), {rev_ref, edge_ref, both_ref})
        self.assertTrue(approaching_by_ref[rev_ref]["triggers"][0]["due_today"])
        self.assertEqual(approaching_by_ref[rev_ref]["triggers"][0]["days_remaining"], 0)

        # 3. Day after (2026-04-02): eff_line (1d overdue), rev_line (1d overdue),
        # and edge_line (0d overdue) are ALL already_expired!
        r3 = self.run_cli("--vault", "team/shipping", "--as-of", "2026-04-02", "--window-days", "14")
        self.assertEqual(
            {i["ref"] for i in r3["already_expired"]},
            {eff_ref, rev_ref, edge_ref},
        )
        self.assertEqual([i["ref"] for i in r3["approaching_review"]], [both_ref])

        # 4. On 2026-04-16: both_line's review deadline (2026-04-15) passed -> already_expired,
        # while its effective_end (2026-05-01) is still recorded as approaching in triggers.
        r4 = self.run_cli("--vault", "team/shipping", "--as-of", "2026-04-16", "--window-days", "20")
        both_item = next(i for i in r4["already_expired"] if i["ref"] == both_ref)
        self.assertEqual(both_item["trigger_date"], "2026-04-15")
        kinds = {t["kind"]: t["status"] for t in both_item["triggers"]}
        self.assertEqual(kinds, {"review_deadline": "already_expired", "effective_end": "approaching_review"})

    def test_extension_supersedes_expiry_and_preserves_downstream_decision_links(self):
        self.write_note(
            "team/shipping",
            "sources/sla.md",
            "# Courier SLA\nm1 Initial temporary SLA runs through 2026-04-01.\n"
            "m2 Addendum extends SLA through 2026-07-01.\n"
            "m3 Delayed replacement starts 2026-05-01.\n",
        )
        a1 = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Temporary courier SLA guarantees 48h "
            "#stated (by:alice 2026-01-01) src:[[Courier SLA]] @m1 (2026-01-01)"
        )
        gap_a1 = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Temporary customs broker rate "
            "#stated (by:alice 2026-01-01) src:[[Courier SLA]] @m1 (2026-01-01)"
        )
        self.write_note(
            "team/shipping",
            "shipping/assumptions.md",
            "# Shipping Assumptions\n\n## Observations\n" + a1 + "\n" + gap_a1 + "\n",
        )
        d1 = (
            f"- [decision] Promise 2-day delivery using [[Shipping Assumptions#^{lid(a1)}]] "
            "#stated (by:alice 2026-01-10) (unsourced - owner fiat, ops meeting) (2026-01-10)"
        )
        self.write_note(
            "team/shipping",
            "shipping/decisions.md",
            "# Shipping Decisions\n\n## Observations\n" + d1 + "\n",
        )
        self.sync()

        # Before extension: on 2026-03-25, a1 is approaching and supports d1 at 1 hop.
        before = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        a1_ref = f"team/shipping:shipping/assumptions.md#^{lid(a1)}"
        d1_ref = f"team/shipping:shipping/decisions.md#^{lid(d1)}"
        self.assertEqual(before["approaching_review"][0]["ref"], a1_ref)
        self.assertEqual(before["approaching_review"][0]["decision_count"], 1)
        self.assertEqual(before["approaching_review"][0]["decisions"][0]["hops"], 1)

        # Now record a contiguous extension in a DIFFERENT path (shipping/updates.md),
        # AND a delayed replacement for gap_a1 that leaves an April gap!
        a2 = (
            f"- [supersedes] @effective[2026-04-01,2026-07-01) Courier SLA extended through June "
            f"[[Shipping Assumptions#^{lid(a1)}]] #stated (by:alice 2026-03-20) "
            "src:[[Courier SLA]] @m2 (2026-03-20)"
        )
        gap_a2 = (
            f"- [supersedes] @effective[2026-05-01,2026-09-01) New broker starts May "
            f"[[Shipping Assumptions#^{lid(gap_a1)}]] #stated (by:alice 2026-03-20) "
            "src:[[Courier SLA]] @m3 (2026-03-20)"
        )
        self.write_note(
            "team/shipping",
            "shipping/updates.md",
            "# Shipping Updates\n\n## Observations\n" + a2 + "\n" + gap_a2 + "\n",
        )
        self.sync()

        a2_ref = f"team/shipping:shipping/updates.md#^{lid(a2)}"
        gap_a1_ref = f"team/shipping:shipping/assumptions.md#^{lid(gap_a1)}"

        # On 2026-03-25 (even scoped to shipping/assumptions.md!):
        # - a1 is covered by a2 (beyond window), so a1 does NOT alert.
        # - gap_a1 has an uncovered April gap before gap_a2 starts 2026-05-01, so gap_a1 STILL alerts!
        after = self.run_cli(
            "--vault", "team/shipping", "--path", "shipping/assumptions.md",
            "--as-of", "2026-03-25", "--window-days", "14",
        )
        self.assertTrue(after["complete"])
        self.assertEqual([i["ref"] for i in after["approaching_review"]], [gap_a1_ref])
        self.assertEqual(after["summary"]["superseded_covered"], 1)
        self.assertEqual(after["summary"]["beyond_window"], 2)

        # On 2026-06-20 (window=14): a2 is approaching (ends 2026-07-01) AND still links
        # to d1 via a2 --(supersedes)--> a1 --(mentions)--> d1 (2 hops)!
        june = self.run_cli(
            "--vault", "team/shipping", "--path", "shipping/assumptions.md",
            "--as-of", "2026-06-20", "--window-days", "14",
        )
        self.assertEqual([i["ref"] for i in june["approaching_review"]], [a2_ref])
        entry = june["approaching_review"][0]
        self.assertEqual(entry["decision_count"], 1)
        self.assertEqual(entry["decisions"][0]["ref"], d1_ref)
        self.assertEqual(entry["decisions"][0]["hops"], 2)
        self.assertEqual(
            [hop.get("relation") for hop in entry["decisions"][0]["path"]],
            [None, "supersedes", "mentions"],
        )

        # On 2026-07-01: a2 itself is already_expired on its same-day exclusive boundary.
        july = self.run_cli("--vault", "team/shipping", "--as-of", "2026-07-01", "--window-days", "14")
        expired_refs = [i["ref"] for i in july["already_expired"]]
        self.assertIn(a2_ref, expired_refs)

    def test_widely_reused_source_prioritization_shortest_paths_and_unknown_validity(self):
        # One widely reused sources/ transcript cited by both expiring and unrelated lines.
        self.write_note(
            "team/shipping",
            "sources/ops-sync.md",
            "# Ops Sync 2026-01\nm1 Shared carrier rate expires 2026-04-05.\n"
            "m2 Single-region tax waiver expires 2026-04-02.\n"
            "m3 Unrelated office policy from 2022.\n",
        )

        # 1. Widely reused expiring assumption (expires 2026-04-05, supports 3 unique decisions:
        #    D1 via direct 1-hop AND indirect 2-hop diamond, D2 via 2-hop rule, D3 via [reason]).
        a_shared = (
            "- [assumption] @effective[2026-01-01,2026-04-05) ExpressCo hub rate holds at 3 EUR/kg "
            "#stated (by:alice 2026-01-05) src:[[Ops Sync 2026-01]] @m1 (2026-01-05)"
        )
        # 2. Earlier-expiring assumption supporting only 1 decision (expires 2026-04-02).
        a_single = (
            "- [assumption] @effective[2026-01-01,2026-04-02) Regional customs waiver applies "
            "#stated (by:alice 2026-01-05) src:[[Ops Sync 2026-01]] @m2 (2026-01-05)"
        )
        # 3. Unlinked expiring assumption (expires 2026-04-03, 0 decisions).
        a_unlinked = (
            "- [assumption] @effective[2026-01-01,2026-04-03) Trial courier label discount "
            "#stated (by:alice 2026-01-05) src:[[Ops Sync 2026-01]] @m1 (2026-01-05)"
        )
        # 4. Already expired assumption (expired 2026-03-20, supports D1).
        a_expired = (
            "- [assumption] @effective[2026-01-01,2026-03-20) Winter fuel surcharge cap "
            "#stated (by:alice 2026-01-05) src:[[Ops Sync 2026-01]] @m1 (2026-01-05)"
        )
        # 5. Old assumption from 2022 with NO end date and NO review deadline -> unknown_validity
        #    (NEVER inferred expired from age!).
        a_old_unknown = (
            "- [assumption] Depot conveyor handles 200 boxes/hour "
            "#inferred (by:alice 2022-03-01) src:[[Ops Sync 2026-01]] @m3 (2022-03-01)"
        )
        # 6. Completely undated estimate -> unknown_validity.
        a_undated = (
            "- [estimate] Annual packing tape spend stays under 1000 EUR "
            "#hunch (by:alice 2026-01-05) (unsourced - owner fiat, planning)"
        )
        # 7. Old [fact] from 2022 (no end date, no review-by, not assumption/estimate) ->
        #    NEVER inferred expired and not noise in unknown_validity.
        old_fact = (
            "- [fact] Warehouse doors open at 06:00 local time "
            "#stated (by:alice 2022-01-10) src:[[Ops Sync 2026-01]] @m3 (2022-01-10)"
        )
        # 8. Observation with invalid review deadline -> unknown_validity.
        bad_rev = (
            "- [fact] Cold-chain backup capacity; review-by: TBD "
            "#stated (by:alice 2026-01-05) src:[[Ops Sync 2026-01]] @m1 (2026-01-05)"
        )
        self.write_note(
            "team/shipping",
            "shipping/assumptions.md",
            "# Shipping Assumptions\n\n## Observations\n"
            + "\n".join([a_shared, a_single, a_unlinked, a_expired, a_old_unknown, a_undated, old_fact, bad_rev])
            + "\n",
        )

        # Intermediate rule & contradiction & unrelated sibling citing the SAME sources/ file.
        mid_rule = (
            f"- [rule] Consolidate north parcels via ExpressCo [[Shipping Assumptions#^{lid(a_shared)}]] "
            "#inferred (by:alice 2026-01-10) src:[[Ops Sync 2026-01]] @m1 (2026-01-10)"
        )
        contradiction = (
            f"- [contradiction] ExpressCo rate may already exclude island routes "
            f"[[Shipping Assumptions#^{lid(a_shared)}]] #hunch (by:alice 2026-02-01) "
            "(unsourced - owner fiat, note) (2026-02-01)"
        )
        self.write_note(
            "team/shipping",
            "shipping/rules.md",
            "# Shipping Rules\n\n## Observations\n" + mid_rule + "\n" + contradiction + "\n",
        )

        # Decisions:
        # D1: directly mentions a_shared (1 hop) AND mentions mid_rule (2 hops -> diamond!),
        #     AND mentions a_expired.
        d1 = (
            f"- [decision] Route priority parcels via ExpressCo [[Shipping Assumptions#^{lid(a_shared)}]] "
            f"under [[Shipping Rules#^{lid(mid_rule)}]] and [[Shipping Assumptions#^{lid(a_expired)}]] "
            "#stated (by:alice 2026-01-12) (unsourced - owner fiat, ops) (2026-01-12)"
        )
        # D2: depends on a_shared via mid_rule (2 hops), and on a_old_unknown (1 hop).
        d2 = (
            f"- [decision] Schedule north hub truck at 19:00 per [[Shipping Rules#^{lid(mid_rule)}]] "
            f"and [[Shipping Assumptions#^{lid(a_old_unknown)}]] "
            "#stated (by:alice 2026-01-12) (unsourced - owner fiat, ops) (2026-01-12)"
        )
        # D3: linked via a [reason] line (decision-record convention: reason points to BOTH a_shared and D3).
        d3 = (
            "- [decision] Offer flat 6 EUR regional checkout shipping "
            "#stated (by:alice 2026-01-12) (unsourced - owner fiat, pricing) (2026-01-12)"
        )
        # D4: depends only on a_single.
        d4 = (
            f"- [decision] Skip broker pre-clearance in zone B [[Shipping Assumptions#^{lid(a_single)}]] "
            "#stated (by:alice 2026-01-12) (unsourced - owner fiat, customs) (2026-01-12)"
        )
        # D_retired: old superseded & ended decision pointing to a_shared (must NOT count!).
        d_retired = (
            f"- [decision] Old night-shift route [[Shipping Assumptions#^{lid(a_shared)}]] "
            "#stated (by:alice 2026-01-12) (unsourced - owner fiat, ops) (2026-01-12)"
        )
        d_unrelated_same_src = (
            "- [decision] Paint depot signage blue "
            "#stated (by:alice 2026-01-12) src:[[Ops Sync 2026-01]] @m3 (2026-01-12)"
        )
        d_reason = (
            f"- [reason] Flat 6 EUR margin holds under [[Shipping Assumptions#^{lid(a_shared)}]] "
            f"for [[Shipping Decisions#^{lid(d3)}]] "
            "#stated (by:alice 2026-01-12) src:[[Ops Sync 2026-01]] @m1 (2026-01-12)"
        )
        d_retired_repl = (
            f"- [supersedes] @effective:2026-02-01 Replaced night shift with rail "
            f"[[Shipping Decisions#^{lid(d_retired)}]] #stated (by:alice 2026-02-01) "
            "(unsourced - owner fiat, ops) (2026-02-01)"
        )
        # D_from_contradiction depends ONLY on the contradiction (must NOT be counted!).
        d_from_contradiction = (
            f"- [decision] Audit island route surcharge per [[Shipping Rules#^{lid(contradiction)}]] "
            "#stated (by:alice 2026-02-05) (unsourced - owner fiat, ops) (2026-02-05)"
        )
        self.write_note(
            "team/shipping",
            "shipping/decisions.md",
            "# Shipping Decisions\n\n## Observations\n"
            + "\n".join([d1, d2, d3, d4, d_retired, d_unrelated_same_src, d_reason, d_retired_repl, d_from_contradiction])
            + "\n",
        )
        self.sync()

        # Run with check_shapes=True via run_review to validate all MCP contract shapes too!
        config = {
            "root": str(self.root),
            "chain": ["person:alice"],
            "binary": str(BINARY),
            "vaults": ["team/shipping"],
            "path": None,
            "as_of": datetime.date(2026, 3, 25),
            "window_days": 14,
            "assumption_kinds": ("assumption", "estimate"),
            "max_candidates": 200,
            "max_search_pages": 20,
            "max_depth": 5,
            "max_visits": 64,
            "max_total_visits": 500,
            "max_reads": 256,
            "max_link_pages": 4,
            "max_read_pages": 4,
        }
        with patch.dict(os.environ, self.env, clear=True):
            with expiry_review.ReadOnlyClient(BINARY, self.root, ["person:alice"], check_shapes=True) as client:
                inspector = expiry_review.Inspector(client, config)
                report = inspector.build_report()
                self.assertEqual(client.server.violations, [])

        self.assertTrue(report["complete"])
        self.assertEqual(report["status"], "complete")

        # Verify bucket separation:
        a_shared_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_shared)}"
        a_single_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_single)}"
        a_unlinked_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_unlinked)}"
        a_expired_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_expired)}"
        a_old_unknown_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_old_unknown)}"
        a_undated_ref = f"team/shipping:shipping/assumptions.md#^{lid(a_undated)}"
        bad_rev_ref = f"team/shipping:shipping/assumptions.md#^{lid(bad_rev)}"
        old_fact_ref = f"team/shipping:shipping/assumptions.md#^{lid(old_fact)}"

        # Already expired: ONLY a_expired (never a_old_unknown or old_fact!).
        self.assertEqual([i["ref"] for i in report["already_expired"]], [a_expired_ref])

        # Approaching review ORDERING:
        # a_shared (3 unique decisions, 2026-04-05) MUST outrank a_single (1 decision, 2026-04-02),
        # which outranks a_unlinked (0 decisions, 2026-04-03)!
        self.assertEqual(
            [i["ref"] for i in report["approaching_review"]],
            [a_shared_ref, a_single_ref, a_unlinked_ref],
        )

        # Check a_shared unique decisions & shortest paths:
        shared_entry = report["approaching_review"][0]
        d1_ref = f"team/shipping:shipping/decisions.md#^{lid(d1)}"
        d2_ref = f"team/shipping:shipping/decisions.md#^{lid(d2)}"
        d3_ref = f"team/shipping:shipping/decisions.md#^{lid(d3)}"
        d4_ref = f"team/shipping:shipping/decisions.md#^{lid(d4)}"
        d_retired_ref = f"team/shipping:shipping/decisions.md#^{lid(d_retired)}"
        d_unrelated_ref = f"team/shipping:shipping/decisions.md#^{lid(d_unrelated_same_src)}"
        d_contradiction_ref = f"team/shipping:shipping/decisions.md#^{lid(d_from_contradiction)}"

        self.assertEqual(shared_entry["decision_count"], 3)
        decs_by_ref = {d["ref"]: d for d in shared_entry["decisions"]}
        self.assertEqual(set(decs_by_ref), {d1_ref, d2_ref, d3_ref})
        self.assertNotIn(d_retired_ref, decs_by_ref)
        self.assertNotIn(d_unrelated_ref, decs_by_ref)
        self.assertNotIn(d_contradiction_ref, decs_by_ref)
        self.assertNotIn(d_contradiction_ref, [g["decision"]["ref"] for g in report["by_decision"]])
        # D1 had a 1-hop direct path AND a 2-hop diamond path -> shortest is 1 hop!
        self.assertEqual(decs_by_ref[d1_ref]["hops"], 1)
        self.assertTrue(decs_by_ref[d1_ref]["has_alternate_paths"])
        self.assertEqual(decs_by_ref[d2_ref]["hops"], 2)
        self.assertFalse(decs_by_ref[d2_ref]["has_alternate_paths"])
        self.assertEqual(decs_by_ref[d3_ref]["hops"], 2)
        self.assertEqual(
            [hop.get("relation") for hop in decs_by_ref[d3_ref]["path"]],
            [None, "mentions", "reason_for"],
        )

        # Unknown validity: a_old_unknown (1 decision -> ranks first!), a_undated, bad_rev.
        # Old [fact] is absent from ALL buckets.
        unknown_refs = [i["ref"] for i in report["unknown_validity"]]
        self.assertEqual(unknown_refs[0], a_old_unknown_ref)
        self.assertEqual(set(unknown_refs), {a_old_unknown_ref, a_undated_ref, bad_rev_ref})
        self.assertNotIn(old_fact_ref, json.dumps(report))

        # Grouped by unique downstream decision (`by_decision`):
        # D1 (1 expired, 1 approaching) ranks FIRST!
        # D4 (0 expired, 1 approaching at 2026-04-02) ranks ahead of D2/D3 (1 approaching at 2026-04-05)!
        # D2 (1 approaching at 2026-04-05, 1 unknown) ranks ahead of D3 (1 approaching at 2026-04-05, 0 unknown)!
        self.assertEqual(
            [g["decision"]["ref"] for g in report["by_decision"]],
            [d1_ref, d4_ref, d2_ref, d3_ref],
        )
        self.assertEqual(report["by_decision"][0]["counts"], {
            "already_expired": 1, "approaching_review": 1, "unknown_validity": 0, "conjectural": 0
        })

        # Verify text rendering works cleanly too (no crashes, contains key sections).
        text = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14", json_mode=False)
        self.assertIn("ALREADY EXPIRED (1)", text)
        self.assertIn("APPROACHING REVIEW (3)", text)
        self.assertIn("UNKNOWN VALIDITY (3)", text)
        self.assertIn("BY UNIQUE DOWNSTREAM DECISION (4)", text)
        self.assertIn("do not automatically invalidate", text)

    def test_high_volume_unrelated_project_scoping_and_budget_limits(self):
        # Target project: 1 expiring assumption supporting 1 decision.
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Temp rate.\n")
        target_a = (
            "- [assumption] @effective[2026-01-01,2026-04-05) Target courier promo "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note("team/shipping", "project-a/sla.md", "# Target SLA\n\n## Observations\n" + target_a + "\n")
        target_d = (
            f"- [decision] Use target courier [[Target SLA#^{lid(target_a)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note("team/shipping", "project-a/dec.md", "# Target Dec\n\n## Observations\n" + target_d + "\n")

        # High-volume unrelated project in BOTH another vault (team/unrelated) AND another path
        # of the same vault (unrelated/): 250 plain old facts + 25 expiring items.
        self.write_note("team/unrelated", "sources/u.md", "# U\nm1 Bulk log.\n")
        bulk_facts = [
            f"- [fact] Unrelated metric {i} was {i * 10} #stated (by:alice 2023-01-01) src:[[U]] @m1 (2023-01-01)"
            for i in range(220)
        ]
        bulk_expiring = [
            f"- [assumption] @effective[2026-01-01,2026-04-04) Unrelated temp quota {i} "
            f"#stated (by:alice 2026-01-01) src:[[U]] @m1 (2026-01-01)"
            for i in range(25)
        ]
        self.write_note(
            "team/unrelated",
            "bulk/notes.md",
            "# Bulk Unrelated\n\n## Observations\n" + "\n".join(bulk_facts + bulk_expiring) + "\n",
        )
        same_vault_bulk = [
            f"- [fact] Same-vault unrelated log {i} #stated (by:alice 2023-02-01) src:[[S]] @m1 (2023-02-01)"
            for i in range(120)
        ]
        same_vault_unrelated_exp = (
            "- [assumption] @effective[2026-01-01,2026-04-04) Unrelated same-vault temp quota "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note(
            "team/shipping",
            "unrelated/noise.md",
            "# Noise\n\n## Observations\n"
            + "\n".join(same_vault_bulk + [same_vault_unrelated_exp])
            + "\n",
        )
        self.sync()

        target_ref = f"team/shipping:project-a/sla.md#^{lid(target_a)}"
        same_vault_unrel_ref = f"team/shipping:unrelated/noise.md#^{lid(same_vault_unrelated_exp)}"

        # 1. Scoped to team/shipping: completely ignores team/unrelated's 245 lines AND ignores
        #    the 120 plain old [fact] lines in unrelated/noise.md, while finding the expiring
        #    same-vault unrelated item alongside project-a!
        scoped = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(scoped["complete"])
        self.assertEqual([i["ref"] for i in scoped["approaching_review"]], [target_ref, same_vault_unrel_ref])
        self.assertEqual(scoped["summary"]["candidates_inspected"], 2)

        # 2. Scoped by --path "project-a/**": excludes the expiring item under unrelated/!
        by_path = self.run_cli(
            "--vault", "team/shipping", "--path", "project-a/**",
            "--as-of", "2026-03-25", "--window-days", "14",
        )
        self.assertTrue(by_path["complete"])
        self.assertEqual([i["ref"] for i in by_path["approaching_review"]], [target_ref])
        self.assertEqual(by_path["summary"]["candidates_inspected"], 1)

        # 3. Unscoped with a tight candidate budget hits the high-volume unrelated vault cleanly
        #    and reports missing coverage visibly (incomplete, exit 1).
        capped = self.run_cli(
            "--as-of", "2026-03-25", "--window-days", "14", "--max-candidates", "5",
            expected_code=1,
        )
        self.assertFalse(capped["complete"])
        self.assertEqual(capped["status"], "incomplete")
        self.assertIn("candidate_limit_reached", [g["reason"] for g in capped["coverage"]["gaps"]])

    def test_traversal_limits_depth_and_visits_make_missing_coverage_visible(self):
        self.write_note("team/shipping", "sources/chain.md", "# Chain\nm1 Base.\n")
        n0 = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Chain root estimate "
            "#stated (by:alice 2026-01-01) src:[[Chain]] @m1 (2026-01-01)"
        )
        n1 = f"- [rule] Hop 1 depends on [[Chain Notes#^{lid(n0)}]] #inferred (by:alice 2026-01-02) src:[[Chain]] @m1 (2026-01-02)"
        n2 = f"- [rule] Hop 2 depends on [[Chain Notes#^{lid(n1)}]] #inferred (by:alice 2026-01-02) src:[[Chain]] @m1 (2026-01-02)"
        n3 = f"- [decision] Hop 3 decision [[Chain Notes#^{lid(n2)}]] #stated (by:alice 2026-01-03) (unsourced - owner fiat, ops) (2026-01-03)"
        self.write_note(
            "team/shipping",
            "chain.md",
            "# Chain Notes\n\n## Observations\n" + "\n".join([n0, n1, n2, n3]) + "\n",
        )
        self.sync()

        # Full depth (default 5): complete and finds Hop 3 decision at 3 hops.
        full = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(full["complete"])
        self.assertEqual(full["approaching_review"][0]["decision_count"], 1)
        self.assertEqual(full["approaching_review"][0]["decisions"][0]["hops"], 3)

        # Capped depth=2: stops before Hop 3, marks incomplete with max_depth_reached.
        shallow = self.run_cli(
            "--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14",
            "--max-depth", "2", expected_code=1,
        )
        self.assertFalse(shallow["complete"])
        self.assertEqual(shallow["approaching_review"][0]["decision_count"], 0)
        self.assertIn("max_depth_reached", [g["reason"] for g in shallow["coverage"]["gaps"]])

        # Capped visits=2: marks incomplete with max_visits_reached.
        tight_visits = self.run_cli(
            "--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14",
            "--max-visits", "2", expected_code=1,
        )
        self.assertFalse(tight_visits["complete"])
        self.assertIn("max_visits_reached", [g["reason"] for g in tight_visits["coverage"]["gaps"]])

    def test_access_boundaries_negative_result_vs_missing_data_and_agent_chain(self):
        self.write_note("org", "sources/public.md", "# Public\nm1 Shared notice.\n")
        pub_a = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Public lobby hours promo "
            "#stated (by:alice 2026-01-01) src:[[Public]] @m1 (2026-01-01)"
        )
        self.write_note("org", "public/hours.md", "# Public Hours\n\n## Observations\n" + pub_a + "\n")

        self.write_note("team/shipping", "sources/secret.md", "# Secret\nm1 Confidential freight margin.\n")
        priv_a = (
            "- [assumption] @effective[2026-01-01,2026-03-10) Confidential freight margin secret-token-99 "
            "#stated (by:alice 2026-01-01) src:[[Secret]] @m1 (2026-01-01)"
        )
        self.write_note("team/shipping", "private/margin.md", "# Secret Margin\n\n## Observations\n" + priv_a + "\n")
        self.sync()

        # 1. Bob (not in team/shipping) sees ONLY org, with zero leakage of team/shipping.
        bob = self.run_cli("--as-of", "2026-03-25", "--window-days", "14", caller="person:bob")
        self.assertTrue(bob["complete"])
        self.assertEqual(bob["scope"]["searched_vaults"], ["org", "person/bob"])
        self.assertEqual(len(bob["approaching_review"]), 1)
        self.assertEqual(bob["already_expired"], [])
        raw_bob = json.dumps(bob)
        self.assertNotIn("shipping", raw_bob)
        self.assertNotIn("secret-token-99", raw_bob)
        self.assertNotIn("margin", raw_bob)

        # 2. Bob explicitly requesting team/shipping gets unavailable (missing access),
        #    NOT a clean empty negative result, and no leak of vault contents.
        bob_denied = self.run_cli(
            "--vault", "team/shipping", "--as-of", "2026-03-25",
            caller="person:bob", expected_code=1,
        )
        self.assertEqual(bob_denied["status"], "unavailable")
        self.assertFalse(bob_denied["complete"])
        self.assertEqual(bob_denied["error"]["code"], "scope_not_readable")
        self.assertNotIn("secret-token-99", json.dumps(bob_denied))

        # 3. Genuine negative result: Bob scopes to org/empty/** -> complete=True, exit 0, 0 items.
        bob_empty = self.run_cli(
            "--vault", "org", "--path", "empty/**", "--as-of", "2026-03-25",
            caller="person:bob", expected_code=0,
        )
        self.assertEqual(bob_empty["status"], "complete")
        self.assertTrue(bob_empty["complete"])
        self.assertEqual(bob_empty["already_expired"], [])
        self.assertEqual(bob_empty["approaching_review"], [])
        self.assertEqual(bob_empty["unknown_validity"], [])

        # 4. Agent acting for Alice sees Alice's vaults cleanly.
        agent = self.run_cli(
            "--vault", "team/shipping", "--as-of", "2026-03-25",
            caller="agent:scout", owners=("person:alice",),
        )
        self.assertTrue(agent["complete"])
        self.assertEqual(len(agent["already_expired"]), 1)

        # 5. Missing binary -> unavailable, exit 1 (distinguished from negative result).
        offline = self.run_cli(
            "--binary", str(self.home / "no-such-exograph"),
            "--as-of", "2026-03-25", expected_code=1,
        )
        self.assertEqual(offline["status"], "unavailable")
        self.assertFalse(offline["complete"])

    def test_no_automatic_invalidation_and_index_rebuild_invariance(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Expired rate.\n")
        expired_a = (
            "- [assumption] @effective[2026-01-01,2026-03-01) Expired rate estimate "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note("team/shipping", "a.md", "# A\n\n## Observations\n" + expired_a + "\n")
        dec = (
            f"- [decision] Ship by van [[A#^{lid(expired_a)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note("team/shipping", "d.md", "# D\n\n## Observations\n" + dec + "\n")
        self.sync()

        before_vaults = tree_digest(self.root / "vaults")
        before_config = (self.root / "exograph.toml").read_bytes()
        first = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        after_vaults = tree_digest(self.root / "vaults")
        after_config = (self.root / "exograph.toml").read_bytes()

        # No automatic invalidation: zero bytes changed in any vault or config file!
        self.assertEqual(before_vaults, after_vaults)
        self.assertEqual(before_config, after_config)
        self.assertEqual(len(first["already_expired"]), 1)
        self.assertEqual(first["already_expired"][0]["decision_count"], 1)

        # Confirm via Exograph read that neither the assumption nor decision was superseded.
        for note_name in ("a.md", "d.md"):
            read_out = subprocess.run(
                [str(BINARY), "call", "--root", str(self.root), "--as", "person:alice",
                 "read", json.dumps({"vault": "team/shipping", "note": note_name, "verbosity": "detailed"})],
                env=self.env, check=True, text=True, capture_output=True,
            )
            read_body = json.loads(read_out.stdout)
            self.assertEqual(read_body["lines"][0].get("superseded_by"), None)

        # Standing Exograph invariant: delete index, rebuild, get identical answers.
        shutil.rmtree(self.root / "index")
        self.sync()
        second = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertEqual(first, second)

    def test_single_observation_note_level_link_and_multi_line_unattributed_notice(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Memo.\n")
        solo = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Solo vendor quote "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note(
            "team/shipping", "solo.md",
            "# Solo Quote\n\n- [x] Recorded\n~~~md\n- [fact] Example only\n~~~\n\n## Observations\n"
            + solo + "\n",
        )

        multi_1 = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Multi line one "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        multi_2 = (
            "- [fact] Unrelated second line in same note "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note(
            "team/shipping", "multi.md",
            "# Multi Note\n\n## Observations\n" + multi_1 + "\n" + multi_2 + "\n",
        )
        dec_solo = (
            "- [decision] Use solo vendor [[Solo Quote]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        dec_multi = (
            "- [decision] Reference whole [[Multi Note]] without line pointer "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note(
            "team/shipping", "decs.md",
            "# Decs\n\n## Observations\n" + dec_solo + "\n" + dec_multi + "\n",
        )
        self.sync()

        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        by_ref = {i["ref"]: i for i in report["approaching_review"]}
        solo_ref = f"team/shipping:solo.md#^{lid(solo)}"
        multi_ref = f"team/shipping:multi.md#^{lid(multi_1)}"
        # Single-observation note link is followed unambiguously (both approaching and after expiry):
        self.assertEqual(by_ref[solo_ref]["decision_count"], 1)
        self.assertEqual(by_ref[solo_ref]["decisions"][0]["path"][1]["relation"], "note_mentions")
        expired_report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-04-05", "--window-days", "14")
        exp_by_ref = {i["ref"]: i for i in expired_report["already_expired"]}
        self.assertEqual(exp_by_ref[solo_ref]["decision_count"], 1)
        self.assertEqual(exp_by_ref[solo_ref]["decisions"][0]["path"][1]["relation"], "note_mentions")
        # Multi-observation note link is NOT guessed, and IS reported visibly:
        self.assertEqual(by_ref[multi_ref]["decision_count"], 0)
        self.assertEqual(len(report["coverage"]["unattributed_note_links"]), 1)
        self.assertEqual(report["coverage"]["unattributed_note_links"][0]["to_note"], "team/shipping:multi.md")

    def test_expiring_decision_downstream_only_and_future_decision_replacement(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Temporary manual review.\n")
        expiring_dec = (
            "- [decision] @effective[2026-01-01,2026-04-01) Manually inspect oversized crates "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        independent_dec = (
            "- [decision] @effective[2026-01-01,2026-04-01) Independent temporary gate check "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        downstream_dec = (
            f"- [decision] Reserve extra dock bay for [[Manual#^{lid(expiring_dec)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        future_repl = (
            f"- [supersedes] @effective:2026-05-01 Automate dock bay assignment "
            f"[[Manual#^{lid(downstream_dec)}]] #stated (by:alice 2026-03-10) "
            "(unsourced - owner fiat, ops) (2026-03-10)"
        )
        self.write_note(
            "team/shipping",
            "manual.md",
            "# Manual\n\n## Observations\n"
            + "\n".join([expiring_dec, independent_dec, downstream_dec, future_repl])
            + "\n",
        )
        self.sync()

        exp_ref = f"team/shipping:manual.md#^{lid(expiring_dec)}"
        indep_ref = f"team/shipping:manual.md#^{lid(independent_dec)}"

        # On 2026-03-25: neither decision counts itself as a downstream dependency.
        # expiring_dec supports downstream_dec (1 hop, still active until 2026-05-01);
        # independent_dec has decision_count == 0 and is_decision == True.
        march = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertEqual([i["ref"] for i in march["approaching_review"]], [exp_ref, indep_ref])
        by_ref = {i["ref"]: i for i in march["approaching_review"]}
        self.assertTrue(by_ref[exp_ref]["is_decision"])
        self.assertEqual(by_ref[exp_ref]["decision_count"], 1)
        self.assertEqual([d["hops"] for d in by_ref[exp_ref]["decisions"]], [1])
        self.assertTrue(by_ref[indep_ref]["is_decision"])
        self.assertEqual(by_ref[indep_ref]["decision_count"], 0)
        self.assertEqual(len(march["by_decision"]), 1)

        # On 2026-05-01: downstream_dec has been replaced and ended; expiring_dec has 0
        # active downstream decisions and does not count itself.
        may = self.run_cli("--vault", "team/shipping", "--as-of", "2026-05-01", "--window-days", "14")
        may_by_ref = {i["ref"]: i for i in may["already_expired"]}
        self.assertEqual(may_by_ref[exp_ref]["decision_count"], 0)
        self.assertEqual(may["by_decision"], [])

    def test_expired_and_future_unsuperseded_decisions_and_intermediates_excluded(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Temp rate.\n")
        base_a = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Seasonal courier rate "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        expired_dec = (
            f"- [decision] @effective[2026-01-01,2026-03-01) Winter-only route [[Seasonal#^{lid(base_a)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        future_dec = (
            f"- [decision] @effective[2026-05-01,2026-06-01) Summer-only route [[Seasonal#^{lid(base_a)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        expired_rule = (
            f"- [rule] @effective[2026-01-01,2026-03-01) Expired bridge [[Seasonal#^{lid(base_a)}]] "
            "#inferred (by:alice 2026-01-02) src:[[S]] @m1 (2026-01-02)"
        )
        behind_expired_rule = (
            f"- [decision] Depends only on expired bridge [[Seasonal#^{lid(expired_rule)}]] "
            "#stated (by:alice 2026-01-03) (unsourced - owner fiat, ops) (2026-01-03)"
        )
        self.write_note(
            "team/shipping",
            "seasonal.md",
            "# Seasonal\n\n## Observations\n"
            + "\n".join([base_a, expired_dec, future_dec, expired_rule, behind_expired_rule])
            + "\n",
        )
        self.sync()

        base_ref = f"team/shipping:seasonal.md#^{lid(base_a)}"
        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        base_entry = next(i for i in report["approaching_review"] if i["ref"] == base_ref)
        self.assertEqual(base_entry["decision_count"], 0)
        self.assertEqual(base_entry["decisions"], [])

    def test_conflicting_superseders_vs_disjoint_sequential_superseders(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Rate.\nm2 Alt 1.\nm3 Alt 2.\n")
        orig = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Temporary courier rate 5 EUR/kg "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        repl_a = (
            f"- [supersedes] @effective:2026-03-20 Rate is now 4 EUR/kg [[Fork#^{lid(orig)}]] "
            "#stated (by:alice 2026-03-20) src:[[S]] @m2 (2026-03-20)"
        )
        repl_b = (
            f"- [supersedes] @effective:2026-03-20 Rate is now 9 EUR/kg [[Fork#^{lid(orig)}]] "
            "#stated (by:alice 2026-03-20) src:[[S]] @m3 (2026-03-20)"
        )
        self.write_note(
            "team/shipping",
            "fork.md",
            "# Fork\n\n## Observations\n" + "\n".join([orig, repl_a, repl_b]) + "\n",
        )

        # Disjoint sequential replacements: [Jan 1, Mar 1) and [Mar 1, May 1) do NOT overlap
        # and only the second covers April 1 -> no false conflict!
        seq_orig = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Phased fuel surcharge "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        seq_r1 = (
            f"- [supersedes] @effective[2026-01-01,2026-03-01) Phase 1 cap [[Phased#^{lid(seq_orig)}]] "
            "#stated (by:alice 2026-01-01) src:[[S]] @m2 (2026-01-01)"
        )
        seq_r2 = (
            f"- [supersedes] @effective[2026-03-01,2026-05-01) Phase 2 cap [[Phased#^{lid(seq_orig)}]] "
            "#stated (by:alice 2026-03-01) src:[[S]] @m3 (2026-03-01)"
        )
        self.write_note(
            "team/shipping",
            "phased.md",
            "# Phased\n\n## Observations\n" + "\n".join([seq_orig, seq_r1, seq_r2]) + "\n",
        )

        # Earlier-only overlap outside the cutoff: [Jan 1, Mar 15) and [Mar 1, May 1) overlap in
        # early March, but ONLY the second covers the April 1 cutoff -> no false conflict!
        ov_orig = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Transitional port fee "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        ov_r1 = (
            f"- [supersedes] @effective[2026-01-01,2026-03-15) Early bridge [[Transitional#^{lid(ov_orig)}]] "
            "#stated (by:alice 2026-01-01) src:[[S]] @m2 (2026-01-01)"
        )
        ov_r2 = (
            f"- [supersedes] @effective[2026-03-01,2026-05-01) Spring bridge [[Transitional#^{lid(ov_orig)}]] "
            "#stated (by:alice 2026-03-01) src:[[S]] @m3 (2026-03-01)"
        )
        self.write_note(
            "team/shipping",
            "transitional.md",
            "# Transitional\n\n## Observations\n" + "\n".join([ov_orig, ov_r1, ov_r2]) + "\n",
        )
        self.sync()

        orig_ref = f"team/shipping:fork.md#^{lid(orig)}"
        seq_orig_ref = f"team/shipping:phased.md#^{lid(seq_orig)}"
        ov_orig_ref = f"team/shipping:transitional.md#^{lid(ov_orig)}"
        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        self.assertEqual([i["ref"] for i in report["unknown_validity"]], [orig_ref])
        self.assertIn("conflicting_superseders", report["unknown_validity"][0]["unknown_reasons"])
        for covered_ref in (seq_orig_ref, ov_orig_ref):
            self.assertNotIn(covered_ref, [i["ref"] for i in report["unknown_validity"]])
            self.assertNotIn(covered_ref, [i["ref"] for i in report["approaching_review"]])

    def test_future_undated_and_chained_future_extensions_do_not_inherit_decisions(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Base.\nm2 Extension.\n")
        base_a = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Base carrier quota "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        future_ext = (
            f"- [supersedes] @effective[2026-04-01,2026-04-05) Short April extension "
            f"[[Future Ext#^{lid(base_a)}]] #stated (by:alice 2026-03-20) src:[[S]] @m2 (2026-03-20)"
        )
        dec = (
            f"- [decision] Cap daily bookings per [[Future Ext#^{lid(base_a)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note(
            "team/shipping",
            "future-ext.md",
            "# Future Ext\n\n## Observations\n" + "\n".join([base_a, future_ext, dec]) + "\n",
        )

        # Undated [supersedes] with review-by: must NOT inherit decisions (no valid.from <= as_of).
        u_base = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Undated base "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        u_ext = (
            f"- [supersedes] Undated extension; review-by: 2026-04-01 [[Undated Ext#^{lid(u_base)}]] "
            "#stated src:[[S]] @m2"
        )
        u_dec = (
            f"- [decision] Uses undated base [[Undated Ext#^{lid(u_base)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note(
            "team/shipping",
            "undated-ext.md",
            "# Undated Ext\n\n## Observations\n" + "\n".join([u_base, u_ext, u_dec]) + "\n",
        )

        # Multi-step chain with future intermediate B: C (Mar 1..Apr 1) -> B (May 1) -> A -> D.
        c_base = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Chained base "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        c_mid_future = (
            f"- [supersedes] @effective:2026-05-01 Future intermediate [[Chain Ext#^{lid(c_base)}]] "
            "#stated (by:alice 2026-03-01) src:[[S]] @m2 (2026-03-01)"
        )
        c_top = (
            f"- [supersedes] @effective[2026-03-01,2026-04-01) Top replacement [[Chain Ext#^{lid(c_mid_future)}]] "
            "#stated (by:alice 2026-03-01) src:[[S]] @m2 (2026-03-01)"
        )
        c_dec = (
            f"- [decision] Uses chained base [[Chain Ext#^{lid(c_base)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note(
            "team/shipping",
            "chain-ext.md",
            "# Chain Ext\n\n## Observations\n" + "\n".join([c_base, c_mid_future, c_top, c_dec]) + "\n",
        )
        self.sync()

        ext_ref = f"team/shipping:future-ext.md#^{lid(future_ext)}"
        dec_ref = f"team/shipping:future-ext.md#^{lid(dec)}"
        u_ext_ref = f"team/shipping:undated-ext.md#^{lid(u_ext)}"
        c_top_ref = f"team/shipping:chain-ext.md#^{lid(c_top)}"

        # On 2026-03-25 (window 14):
        # - future_ext (starts 2026-04-01) does NOT inherit dec yet.
        # - u_ext (undated) does NOT inherit u_dec.
        # - c_top does NOT traverse through future intermediate c_mid_future to inherit c_dec.
        march = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        by_ref = {i["ref"]: i for i in march["approaching_review"]}
        self.assertEqual(by_ref[ext_ref]["decision_count"], 0)
        self.assertEqual(by_ref[u_ext_ref]["decision_count"], 0)
        self.assertEqual(by_ref[c_top_ref]["decision_count"], 0)

        # On 2026-04-01: future_ext is now effective and DOES inherit dec via base_a.
        april = self.run_cli("--vault", "team/shipping", "--as-of", "2026-04-01", "--window-days", "14")
        ext_april = next(i for i in april["approaching_review"] if i["ref"] == ext_ref)
        self.assertEqual(ext_april["decision_count"], 1)
        self.assertEqual(ext_april["decisions"][0]["ref"], dec_ref)

    def test_replaced_assumption_in_single_unreplaced_note_does_not_emit_unattributed_link(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Old.\nm2 New.\n")
        old_a = (
            "- [assumption] @effective[2026-01-01,2026-03-01) Old courier promo "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        new_a = (
            f"- [supersedes] @effective[2026-03-01,2026-04-01) Extended courier promo "
            f"[[Replaced Solo#^{lid(old_a)}]] #stated (by:alice 2026-02-20) src:[[S]] @m2 (2026-02-20)"
        )
        self.write_note(
            "team/shipping",
            "replaced-solo.md",
            "# Replaced Solo\n\n## Observations\n" + old_a + "\n" + new_a + "\n",
        )
        dec = (
            "- [decision] Use courier promo [[Replaced Solo]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        self.write_note("team/shipping", "dec-solo.md", "# Dec Solo\n\n## Observations\n" + dec + "\n")
        self.sync()

        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["approaching_review"]), 1)
        self.assertEqual(report["approaching_review"][0]["decision_count"], 1)
        # Whole-note link was attributed to new_a, so must NOT also appear as unattributed!
        self.assertEqual(report["coverage"]["unattributed_note_links"], [])

    def test_discovery_finds_malformed_colon_effective_and_multispace_review_by(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Note.\n")
        malformed_tbd = (
            "- [fact] Temporary concession @effective:TBD "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        malformed_day_digits = (
            "- [fact] Excess day digits @effective:2026-04-011 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        malformed_month_digits = (
            "- [fact] Excess month digits @effective:2026-041 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        malformed_zero_year = (
            "- [fact] Zero year @effective:0000 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        malformed_space_review = (
            "- [fact] Trailing date suffix; review by 2026-04-01-02 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        malformed_nonleap_day = (
            "- [fact] Non-leap Feb 29 @effective:2026-02-29 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        multispace_rule = (
            "- [rule] Temporary concession; review   by 2026-04-01 "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        valid_open_fact = (
            "- [fact] @effective:2026-01-01 Permanent baseline rule "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        self.write_note(
            "team/shipping",
            "syntax.md",
            "# Syntax\n\n## Observations\n"
            + "\n".join([
                malformed_tbd,
                malformed_day_digits,
                malformed_month_digits,
                malformed_zero_year,
                malformed_space_review,
                malformed_nonleap_day,
                multispace_rule,
                valid_open_fact,
            ])
            + "\n",
        )
        # Valid leap-day open-ended facts must NOT consume candidate budget.
        leap_1 = "- [fact] @effective:2024-02-29 Leap fact one #stated (by:alice 2024-02-29) src:[[S]] @m1 (2024-02-29)"
        leap_2 = "- [fact] @effective:2024-02-29 Leap fact two #stated (by:alice 2024-02-29) src:[[S]] @m1 (2024-02-29)"
        self.write_note(
            "team/shipping",
            "leap-only.md",
            "# Leap Only\n\n## Observations\n" + leap_1 + "\n" + leap_2 + "\n",
        )
        self.sync()

        report = self.run_cli("--vault", "team/shipping", "--path", "syntax.md",
                              "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        self.assertEqual(
            [i["ref"] for i in report["approaching_review"]],
            [f"team/shipping:syntax.md#^{lid(multispace_rule)}"],
        )
        self.assertEqual(
            {i["ref"] for i in report["unknown_validity"]},
            {
                f"team/shipping:syntax.md#^{lid(malformed_tbd)}",
                f"team/shipping:syntax.md#^{lid(malformed_day_digits)}",
                f"team/shipping:syntax.md#^{lid(malformed_month_digits)}",
                f"team/shipping:syntax.md#^{lid(malformed_zero_year)}",
                f"team/shipping:syntax.md#^{lid(malformed_space_review)}",
                f"team/shipping:syntax.md#^{lid(malformed_nonleap_day)}",
            },
        )
        self.assertNotIn(lid(valid_open_fact), json.dumps(report))

        # Two valid leap-day facts under --max-candidates 1 must not hit candidate_limit_reached.
        leap_rep = self.run_cli(
            "--vault", "team/shipping", "--path", "leap-only.md",
            "--as-of", "2026-03-25", "--window-days", "14", "--max-candidates", "1",
        )
        self.assertTrue(leap_rep["complete"])
        self.assertEqual(leap_rep["summary"]["candidates_inspected"], 0)

    def test_review_discovery_includes_unicode_spaces_and_stripped_metadata(self):
        lines = [
            f"- [fact] Check rate; review{sep}by 2026-04-01 #stated (2026-01-01)"
            for sep in ("\u00a0", "\u2003", " [[Memo]] ")
        ]
        self.write_note("org", "rates.md", "# Rates\n" + "\n".join(lines) + "\n")
        self.sync()
        report = self.run_cli("--vault", "org", "--as-of", "2026-03-25")
        self.assertEqual({e["line_id"] for e in report["approaching_review"]}, set(map(lid, lines)))

    def test_review_discovery_finds_mixed_case_fact_deadlines(self):
        lines = [
            f"- [fact] Temporary cap; {marker} 2026-04-01 #stated (2026-01-01)"
            for marker in ("Review-by:", "review-By:", "REVIEW_BY:", "ReViEw\u00a0BY")
        ]
        self.write_note("org", "caps.md", "# Caps\n" + "\n".join(lines) + "\n")
        self.sync()
        report = self.run_cli("--vault", "org", "--as-of", "2026-03-25")
        self.assertTrue(report["complete"])
        self.assertEqual(
            {(e["line_id"], e["trigger_date"]) for e in report["approaching_review"]},
            {(lid(line), "2026-04-01") for line in lines},
        )
        # Also exercise the discovery regex without relying on the server's default case folding.
        query = {"scope": ["notes"], "vault": ["org"], "mode": "regex",
                 "query": expiry_review.REVIEW_SEARCH_RE, "case_sensitive": True}
        search = subprocess.run(
            [str(BINARY), "call", "--root", str(self.root), "--as", "person:alice",
             "search", json.dumps(query)],
            env=self.env, check=True, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual({hit["loc"]["line_id"] for hit in json.loads(search.stdout)["hits"]},
                         set(map(lid, lines)))

    def test_conjectural_start_cycle_and_shortest_hop_order(self):
        decision = "- [decision] Ship by van; review-by: 2026-04-01 #stated (2026-01-01)"
        base = "- [assumption] Temporary rate; review-by: 2026-04-01 #stated (2026-01-01)"
        reason = (
            f"- [reason] Perhaps [[A#^{lid(base)}]] explains [[D#^{lid(decision)}]] "
            "review-by: 2026-04-01 #hunch (2026-01-02)"
        )
        for title, line in (("D", decision), ("A", base), ("Z", reason)):
            self.write_note("org", title.lower() + ".md", f"# {title}\n{line}\n")
        self.sync()
        report = self.run_cli("--vault", "org", "--as-of", "2026-03-25")
        entries = report["approaching_review"]
        by_note = {e["note"]: e for e in entries}
        with self.subTest("no self-dependency via a hunch"):
            self.assertEqual(by_note["d.md"]["conjectural_decisions"], [])
            self.assertEqual(by_note["d.md"]["decisions"], [])
        with self.subTest("starting reason"):
            self.assertEqual(by_note["z.md"]["decision_count"], 0)
            self.assertEqual(by_note["z.md"]["conjectural_decisions"][0]["line_id"], lid(decision))
        with self.subTest("shortest conjectural paths first"):
            self.assertEqual([(e["note"], e["shortest_hops"]) for e in entries],
                             [("z.md", 1), ("a.md", 2), ("d.md", None)])

    def test_decision_provenance_affects_only_onward_support(self):
        base = "- [assumption] Rate; review-by: 2026-04-01 #stated (2026-01-01)"
        lines = [base]
        for tag in ("hunch", "inferred"):
            first = f"- [decision] Ship via {tag} [[Routes#^{lid(base)}]] #{tag} (2026-01-02)"
            second = f"- [decision] Reserve van [[Routes#^{lid(first)}]] #stated (2026-01-03)"
            lines.extend([first, second])
        self.write_note("org", "routes.md", "# Routes\n" + "\n".join(lines) + "\n")
        self.sync()
        entry = self.run_cli("--vault", "org", "--as-of", "2026-03-25")["approaching_review"][0]
        self.assertEqual({d["line_id"] for d in entry["decisions"]}, set(map(lid, lines[1::2])))
        self.assertEqual({d["line_id"] for d in entry["conjectural_decisions"]}, set(map(lid, lines[2::2])))

    def test_corrected_reason_keeps_original_decision_and_current_provenance(self):
        base = "- [assumption] Discount; review-by: 2026-04-01 #stated (2026-01-01)"
        self.write_note("org", "rate.md", f"# Rate\n{base}\n")
        lines = []
        for tag in ("stated", "inferred"):
            decision = f"- [decision] Route {tag} #stated (2026-01-01)"
            reason = f"- [reason] Original motive [[Routes#^{lid(decision)}]] #stated (2026-01-02)"
            correction = f"- [supersedes] Updated [[Routes#^{lid(reason)}]] #stated (2026-02-01)"
            latest = f"- [supersedes] Use [[Rate]] instead [[Routes#^{lid(correction)}]] #{tag} (2026-03-01)"
            lines.extend([decision, reason, correction, latest])
        self.write_note("org", "routes.md", "# Routes\n" + "\n".join(lines) + "\n")
        self.sync()
        entry = self.run_cli("--vault", "org", "--as-of", "2026-03-25")["approaching_review"][0]
        for offset, group in ((0, "decisions"), (4, "conjectural_decisions")):
            with self.subTest(group=group):
                self.assertEqual([d["line_id"] for d in entry[group]], [lid(lines[offset])])
                path = entry[group][0]["path"]
                self.assertEqual(path[1]["line_id"], lid(lines[offset + 3]))
                self.assertEqual(path[1]["original_reason"], f"org:routes.md#^{lid(lines[offset + 1])}")
                self.assertEqual(path[-1]["relation"], "reason_for")

    def test_corrected_decision_retains_decision_role_and_conjectural_reasons_stay_separate(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Rate A.\nm2 Rate B.\n")
        a_est = (
            "- [assumption] @effective[2026-01-01,2026-04-05) Established carrier rate "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        a_conj = (
            "- [assumption] @effective[2026-01-01,2026-04-02) Conjectural-link carrier rate "
            "#stated (by:alice 2026-01-01) src:[[S]] @m2 (2026-01-01)"
        )
        d_orig = (
            "- [decision] Original north parcel routing "
            "#stated (by:alice 2026-01-05) (unsourced - owner fiat, ops) (2026-01-05)"
        )
        d_corr = (
            f"- [supersedes] @effective:2026-03-01 Updated north parcel routing "
            f"[[Corrected#^{lid(d_orig)}]] #stated (by:alice 2026-03-01) "
            "(unsourced - owner fiat, ops) (2026-03-01)"
        )
        r_stated = (
            f"- [reason] Updated routing relies on [[Corrected#^{lid(a_est)}]] for "
            f"[[Corrected#^{lid(d_corr)}]] #stated (by:alice 2026-03-02) src:[[S]] @m1 (2026-03-02)"
        )
        d_guess = (
            "- [decision] Secondary south routing "
            "#stated (by:alice 2026-01-05) (unsourced - owner fiat, ops) (2026-01-05)"
        )
        r_hunch = (
            f"- [reason] South routing might rely on [[Corrected#^{lid(a_conj)}]] for "
            f"[[Corrected#^{lid(d_guess)}]] #hunch (by:alice 2026-03-02) src:[[S]] @m2 (2026-03-02)"
        )
        self.write_note(
            "team/shipping",
            "corrected.md",
            "# Corrected\n\n## Observations\n"
            + "\n".join([a_est, a_conj, d_orig, d_corr, r_stated, d_guess, r_hunch])
            + "\n",
        )
        self.sync()

        a_est_ref = f"team/shipping:corrected.md#^{lid(a_est)}"
        a_conj_ref = f"team/shipping:corrected.md#^{lid(a_conj)}"
        d_corr_ref = f"team/shipping:corrected.md#^{lid(d_corr)}"
        d_guess_ref = f"team/shipping:corrected.md#^{lid(d_guess)}"

        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        self.assertTrue(report["complete"])
        # Established support (a_est, 1 established corrected decision, Apr 5) MUST outrank
        # conjectural-only support (a_conj, 0 established / 1 conjectural, Apr 2)!
        self.assertEqual([i["ref"] for i in report["approaching_review"]], [a_est_ref, a_conj_ref])

        est_entry, conj_entry = report["approaching_review"]
        self.assertEqual(est_entry["decision_count"], 1)
        self.assertEqual(est_entry["decisions"][0]["ref"], d_corr_ref)
        self.assertEqual(est_entry["decisions"][0]["category"], "supersedes")
        self.assertEqual(est_entry["decisions"][0]["support_strength"], "established")
        self.assertEqual(est_entry["decisions"][0]["path"][1]["provenance"], "stated")
        self.assertEqual(est_entry["decisions"][0]["path"][1]["author"]["actor"], "person:alice")

        self.assertEqual(conj_entry["decision_count"], 0)
        self.assertEqual(conj_entry["conjectural_decision_count"], 1)
        self.assertEqual(conj_entry["conjectural_decisions"][0]["ref"], d_guess_ref)
        self.assertEqual(conj_entry["conjectural_decisions"][0]["support_strength"], "conjectural")
        self.assertEqual(conj_entry["conjectural_decisions"][0]["path"][1]["provenance"], "hunch")

        text = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14", json_mode=False)
        self.assertIn("[CONJECTURAL]", text)
        self.assertIn("#hunch", text)

    def test_alternate_paths_converging_cycle_and_depth_boundary(self):
        self.write_note("team/shipping", "sources/s.md", "# S\nm1 Base.\n")
        # Graph 1 (converging): A1 -> R1 -> R3 -> D1 and A1 -> R2 -> R3 -> D1
        a1 = (
            "- [assumption] @effective[2026-01-01,2026-04-01) Converging base "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        r1 = f"- [rule] Path one [[Paths#^{lid(a1)}]] #inferred (by:alice 2026-01-02) src:[[S]] @m1 (2026-01-02)"
        r2 = f"- [rule] Path two [[Paths#^{lid(a1)}]] #inferred (by:alice 2026-01-02) src:[[S]] @m1 (2026-01-02)"
        r3 = (
            f"- [rule] Converged [[Paths#^{lid(r1)}]] and [[Paths#^{lid(r2)}]] "
            "#inferred (by:alice 2026-01-02) src:[[S]] @m1 (2026-01-02)"
        )
        d1 = (
            f"- [decision] Converged decision [[Paths#^{lid(r3)}]] "
            "#stated (by:alice 2026-01-03) (unsourced - owner fiat, ops) (2026-01-03)"
        )
        self.write_note(
            "team/shipping",
            "paths.md",
            "# Paths\n\n## Observations\n" + "\n".join([a1, r1, r2, r3, d1]) + "\n",
        )

        # Graph 2 (cycle): A2 -> D2 -> R_cyc -> D2 (no second simple path to D2!)
        a2 = (
            "- [assumption] @effective[2026-01-01,2026-04-02) Cycle base "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        d2 = (
            f"- [decision] Cycle decision [[Cycle#^{lid(a2)}]] "
            "#stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)"
        )
        r_cyc = (
            f"- [reason] Notes on [[Cycle#^{lid(d2)}]] "
            "#stated (by:alice 2026-01-03) src:[[S]] @m1 (2026-01-03)"
        )
        self.write_note(
            "team/shipping",
            "cycle.md",
            "# Cycle\n\n## Observations\n" + "\n".join([a2, d2, r_cyc]) + "\n",
        )

        # Graph 3 (diamond at depth boundary): A3 -> D3 and A3 -> R_b -> D3, run with --max-depth 1
        a3 = (
            "- [assumption] @effective[2026-01-01,2026-04-03) Boundary diamond "
            "#stated (by:alice 2026-01-01) src:[[S]] @m1 (2026-01-01)"
        )
        r_b = f"- [rule] Boundary branch [[Boundary#^{lid(a3)}]] #inferred (by:alice 2026-01-02) src:[[S]] @m1 (2026-01-02)"
        d3 = (
            f"- [decision] Boundary decision [[Boundary#^{lid(a3)}]] and [[Boundary#^{lid(r_b)}]] "
            "#stated (by:alice 2026-01-03) (unsourced - owner fiat, ops) (2026-01-03)"
        )
        self.write_note(
            "team/shipping",
            "boundary.md",
            "# Boundary\n\n## Observations\n" + "\n".join([a3, r_b, d3]) + "\n",
        )
        self.sync()

        report = self.run_cli("--vault", "team/shipping", "--as-of", "2026-03-25", "--window-days", "14")
        by_ref = {i["ref"]: i for i in report["approaching_review"]}
        a1_ref = f"team/shipping:paths.md#^{lid(a1)}"
        a2_ref = f"team/shipping:cycle.md#^{lid(a2)}"
        self.assertEqual(by_ref[a1_ref]["decisions"][0]["hops"], 3)
        self.assertTrue(by_ref[a1_ref]["decisions"][0]["has_alternate_paths"])
        self.assertEqual(by_ref[a2_ref]["decisions"][0]["hops"], 1)
        self.assertFalse(by_ref[a2_ref]["decisions"][0]["has_alternate_paths"])

        # Depth-1 diamond check: R_b -> D3 at depth boundary still sets has_alternate_paths=True!
        depth1 = self.run_cli(
            "--vault", "team/shipping", "--path", "boundary.md",
            "--as-of", "2026-03-25", "--window-days", "14", "--max-depth", "1",
        )
        self.assertTrue(depth1["complete"])
        self.assertEqual(depth1["approaching_review"][0]["decisions"][0]["hops"], 1)
        self.assertTrue(depth1["approaching_review"][0]["decisions"][0]["has_alternate_paths"])

    def test_cli_rejects_invalid_as_of_and_empty_flags(self):
        for bad_args in (
            ("--as-of", "2026-02-30"),
            ("--as-of", "2026-04"),
            ("--as-of", "9999-12-31", "--window-days", "1"),
            ("--window-days", "-1"),
            ("--max-candidates", "0"),
            ("--max-reads", "0"),
            ("--vault", ""),
            ("--path", ""),
        ):
            with self.subTest(bad_args=bad_args):
                proc = subprocess.run(
                    [sys.executable, str(HERE / "expiry_review.py"),
                     "--binary", str(BINARY), "--root", str(self.root), "--as", "person:alice",
                     *bad_args],
                    env=self.env, text=True, capture_output=True, timeout=30,
                )
                self.assertEqual(proc.returncode, 2)


class IncompleteAndFailureModeUnitTests(unittest.TestCase):
    def _config(self):
        return {
            "root": ".",
            "chain": ["person:alice"],
            "binary": "exograph",
            "vaults": [],
            "path": None,
            "as_of": datetime.date(2026, 3, 25),
            "window_days": 14,
            "assumption_kinds": ("assumption", "estimate"),
            "max_candidates": 200,
            "max_search_pages": 2,
            "max_depth": 5,
            "max_visits": 64,
            "max_total_visits": 500,
            "max_reads": 256,
            "max_link_pages": 2,
            "max_read_pages": 2,
        }

    def test_skipped_files_and_cut_search_surface_incomplete_coverage(self):
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 2}},
                }
            if tool == "search":
                return True, {
                    "vaults": ["org"],
                    "hits": [],
                    "more": False,
                    "cut": True,
                }
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["complete"])
        reasons = {g["reason"] for g in report["coverage"]["gaps"]}
        self.assertIn("vault_skipped_files", reasons)
        self.assertIn("search_response_cut", reasons)

    def test_mid_run_access_revocation_fails_closed(self):
        client = Mock(chain=["person:alice"])
        status_calls = {"n": 0}

        def fake_call(tool, **args):
            if tool == "status":
                status_calls["n"] += 1
                vaults = ["org", "team/shipping"] if status_calls["n"] == 1 else ["org"]
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": vaults},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                return True, {"vaults": ["org", "team/shipping"], "hits": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(client, self._config()).build_report()
        self.assertEqual(ctx.exception.code, "access_revoked")

    def test_scoped_cross_vault_revocation_fails_closed(self):
        client = Mock(chain=["person:alice"])
        status_calls = {"n": 0}
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Org rate #stated (2026-01-01)"
        d_line = "- [decision] Shipping decision #stated (2026-01-02)"
        a_id, d_id = lid(a_line), lid(d_line)
        a_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        d_loc = {"vault": "team/shipping", "note": "d.md", "checksum": "sha256:" + "b" * 64, "lines": [1, 1], "line_id": d_id}

        def fake_call(tool, **args):
            if tool == "status":
                status_calls["n"] += 1
                vaults = ["org", "team/shipping"] if status_calls["n"] == 1 else ["org"]
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": vaults},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                if args["vault"] == "org":
                    return True, {
                        "vaults": ["org"], "loc": {"vault": "org", "note": "a.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                        "text": a_line + "\n", "truncated": False,
                        "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                                   "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                                   "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                                   "sources": [], "pointers": [], "anchors": []}],
                    }
                return True, {
                    "vaults": ["team/shipping"], "loc": {"vault": "team/shipping", "note": "d.md", "checksum": d_loc["checksum"], "lines": [1, 1]},
                    "text": d_line + "\n", "truncated": False,
                    "lines": [{"loc": d_loc, "category": "decision", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-02"}, "sources": [], "pointers": [], "anchors": []}],
                }
            if tool == "links":
                if args["vault"] == "org" and args.get("line_id") == a_id and args["direction"] == "in":
                    return True, {"vaults": ["org", "team/shipping"], "edges": [
                        {"kind": "relation", "name": "mentions", "from": d_loc, "to": a_loc, "depth": 1}
                    ], "more": False}
                return True, {"vaults": ["org", "team/shipping"], "edges": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        cfg = self._config()
        cfg["vaults"] = ["org"]
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(client, cfg).build_report()
        self.assertEqual(ctx.exception.code, "access_revoked")

    def test_final_status_skipped_files_marks_incomplete(self):
        client = Mock(chain=["person:alice"])
        status_calls = {"n": 0}

        def fake_call(tool, **args):
            if tool == "status":
                status_calls["n"] += 1
                unreadable = 0 if status_calls["n"] == 1 else 1
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": unreadable, "oversize": 0}},
                }
            if tool == "search":
                return True, {"vaults": ["org"], "hits": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["complete"])
        self.assertIn("vault_skipped_files", [g["reason"] for g in report["coverage"]["gaps"]])

    def test_missing_observation_in_successful_read_marks_incomplete(self):
        client = Mock(chain=["person:alice"])
        a_loc = {"vault": "org", "note": "rates.md", "checksum": "sha256:" + "a" * 64,
                 "lines": [1, 1], "line_id": "deadbeef1234"}

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "rates.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                    "text": "# Empty\n",
                    "truncated": False,
                    "lines": [],
                }
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["complete"])
        self.assertIn("observation_missing", [g["reason"] for g in report["coverage"]["gaps"]])

    def test_visit_and_depth_budgets_bound_dependent_note_reads(self):
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Widely reused #stated (2026-01-01)"
        a_id = lid(a_line)
        a_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        dep_edges = [
            {
                "kind": "relation",
                "name": "mentions",
                "from": {"vault": "org", "note": f"dep-{i:03d}.md",
                         "checksum": "sha256:" + "c" * 64, "lines": [1, 1], "line_id": f"{i:012x}"},
                "to": a_loc,
                "depth": 1,
            }
            for i in range(20)
        ]

        for label, overrides, expected_gap in (
            ("max_visits=1", {"max_visits": 1, "max_total_visits": 1}, "max_visits_reached"),
            ("max_depth=0", {"max_depth": 0}, "max_depth_reached"),
            ("max_reads=1", {"max_reads": 1}, "max_reads_reached"),
        ):
            with self.subTest(case=label):
                client = Mock(chain=["person:alice"])
                read_notes = []

                def fake_call(tool, **args):
                    if tool == "status":
                        return True, {
                            "server": {"chain": ["person:alice"], "vaults": ["org"]},
                            "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                        }
                    if tool == "search":
                        hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                        return True, {"vaults": ["org"], "hits": hits, "more": False}
                    if tool == "read":
                        read_notes.append(args["note"])
                        return True, {
                            "vaults": ["org"],
                            "loc": {"vault": "org", "note": "a.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                            "text": a_line + "\n",
                            "truncated": False,
                            "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                                       "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                                       "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                                       "sources": [], "pointers": [], "anchors": []}],
                        }
                    if tool == "links":
                        edges = dep_edges if args.get("line_id") == a_id and args["direction"] == "in" else []
                        return True, {"vaults": ["org"], "edges": edges, "more": False}
                    raise AssertionError(f"unexpected call {tool}")

                client.call.side_effect = fake_call
                cfg = self._config()
                cfg.update(overrides)
                report = expiry_review.Inspector(client, cfg).build_report()
                self.assertEqual(read_notes, ["a.md"])
                self.assertFalse(report["complete"])
                self.assertIn(expected_gap, [g["reason"] for g in report["coverage"]["gaps"]])

    def test_rejected_inactive_neighbors_still_bounded_by_visit_cap(self):
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Widely reused #stated (2026-01-01)"
        a_id = lid(a_line)
        a_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        exp_lines = [
            f"- [decision] @effective[2026-01-01,2026-02-01) Expired decision {i} #stated (2026-01-01)"
            for i in range(20)
        ]
        dep_edges = [
            {
                "kind": "relation",
                "name": "mentions",
                "from": {"vault": "org", "note": f"dep-{i:03d}.md",
                         "checksum": "sha256:" + "c" * 64, "lines": [1, 1], "line_id": lid(exp_lines[i])},
                "to": a_loc,
                "depth": 1,
            }
            for i in range(20)
        ]
        client = Mock(chain=["person:alice"])
        read_notes = []

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                read_notes.append(args["note"])
                if args["note"] == "a.md":
                    return True, {
                        "vaults": ["org"],
                        "loc": {"vault": "org", "note": "a.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                        "text": a_line + "\n", "truncated": False,
                        "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                                   "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                                   "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                                   "sources": [], "pointers": [], "anchors": []}],
                    }
                idx = int(args["note"].removeprefix("dep-").removesuffix(".md"))
                d_loc = dep_edges[idx]["from"]
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": args["note"], "checksum": d_loc["checksum"], "lines": [1, 1]},
                    "text": exp_lines[idx] + "\n", "truncated": False,
                    "lines": [{"loc": d_loc, "category": "decision", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-01", "to": "2026-02-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            if tool == "links":
                edges = dep_edges if args.get("line_id") == a_id and args["direction"] == "in" else []
                return True, {"vaults": ["org"], "edges": edges, "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        cfg = self._config()
        cfg.update(max_visits=2, max_total_visits=2)
        report = expiry_review.Inspector(client, cfg).build_report()
        # Only a.md + 1 expired dependent note read before visit cap=2 stops traversal!
        self.assertEqual(read_notes, ["a.md", "dep-000.md"])
        self.assertFalse(report["complete"])
        self.assertIn("max_visits_reached", [g["reason"] for g in report["coverage"]["gaps"]])

    def test_reduced_search_vaults_fails_closed(self):
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org", "team/shipping"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                # Temporary access reduction: requested team/shipping missing from search vaults.
                return True, {"vaults": [], "hits": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        cfg = self._config()
        cfg["vaults"] = ["team/shipping"]
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(client, cfg).build_report()
        self.assertEqual(ctx.exception.code, "search_scope_reduced")

    def test_invalid_observation_prevents_false_whole_note_attribution(self):
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Assumption A #stated (2026-01-01)"
        f_line = "- [fact] Unrelated fact F #stated (2026-01-01)"
        d_line = "- [decision] Mentions whole [[N]] #stated (2026-01-02)"
        a_id = lid(a_line)
        d_id = lid(d_line)
        a_loc = {"vault": "org", "note": "n.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        f_bad_loc = {"vault": "org", "note": "n.md", "checksum": "sha256:" + "a" * 64, "lines": [2, 2], "line_id": "000000000000"}
        d_loc = {"vault": "org", "note": "d.md", "checksum": "sha256:" + "b" * 64, "lines": [1, 1], "line_id": d_id}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                if args["note"] == "n.md":
                    return True, {
                        "vaults": ["org"],
                        "loc": {"vault": "org", "note": "n.md", "checksum": a_loc["checksum"], "lines": [1, 2]},
                        "text": a_line + "\n" + f_line + "\n", "truncated": False,
                        "lines": [
                            {"loc": a_loc, "category": "assumption", "provenance": "stated",
                             "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                             "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                             "sources": [], "pointers": [], "anchors": []},
                            {"loc": f_bad_loc, "category": "fact", "provenance": "stated",
                             "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                             "valid": {"from": "2026-01-01"},
                             "sources": [], "pointers": [], "anchors": []},
                        ],
                    }
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "d.md", "checksum": d_loc["checksum"], "lines": [1, 1]},
                    "text": d_line + "\n", "truncated": False,
                    "lines": [{"loc": d_loc, "category": "decision", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-02"}, "sources": [], "pointers": [], "anchors": []}],
                }
            if tool == "links":
                if args["note"] == "n.md" and "line_id" not in args and args["direction"] == "in":
                    return True, {
                        "vaults": ["org"],
                        "edges": [{
                            "kind": "relation", "name": "mentions", "from": d_loc,
                            "to": {"vault": "org", "note": "n.md", "checksum": a_loc["checksum"]},
                            "depth": 1,
                        }],
                        "more": False,
                    }
                return True, {"vaults": ["org"], "edges": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertFalse(report["complete"])
        self.assertIn("note_line_id_mismatch", [g["reason"] for g in report["coverage"]["gaps"]])
        self.assertEqual(report["approaching_review"][0]["decision_count"], 0)

        def omit_fact(tool, **args):
            ok, body = fake_call(tool, **args)
            if tool == "read" and args["note"] == "n.md":
                body["lines"].pop()
            return ok, body

        client.call.side_effect = omit_fact
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertFalse(report["complete"])
        self.assertIn("note_obs_missing", [g["reason"] for g in report["coverage"]["gaps"]])
        self.assertEqual(report["approaching_review"][0]["decision_count"], 0)

    def test_reduced_links_vaults_fails_closed(self):
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Org rate #stated (2026-01-01)"
        a_id = lid(a_line)
        a_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {
                    "server": {"chain": ["person:alice"], "vaults": ["org", "team/shipping"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}},
                }
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "a.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                    "text": a_line + "\n", "truncated": False,
                    "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            if tool == "links":
                # Temporary access drop during links: returns empty vaults list.
                return True, {"vaults": [], "edges": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        cfg = self._config()
        cfg["vaults"] = ["org"]
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(client, cfg).build_report()
        self.assertEqual(ctx.exception.code, "links_scope_reduced")

    def test_mismatched_obs_location_and_superseder_checksum_drift_mark_incomplete(self):
        # 1. Read of org:a.md returns an obs whose loc.note says "b.md".
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Rate A #stated (2026-01-01)"
        a_id = lid(a_line)
        bad_obs_loc = {"vault": "org", "note": "b.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        search_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": a_id}
        client1 = Mock(chain=["person:alice"])

        def fake_call1(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": search_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "a.md", "checksum": search_loc["checksum"], "lines": [1, 1]},
                    "text": a_line + "\n", "truncated": False,
                    "lines": [{"loc": bad_obs_loc, "category": "assumption", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            raise AssertionError(f"unexpected call {tool}")

        client1.call.side_effect = fake_call1
        rep1 = expiry_review.Inspector(client1, self._config()).build_report()
        self.assertFalse(rep1["complete"])
        self.assertIn("note_obs_location_mismatch", [g["reason"] for g in rep1["coverage"]["gaps"]])

        # 2. Superseder in updates.md changes checksum between a.md's superseded_by and reading updates.md.
        s_line = f"- [supersedes] @effective[2026-04-01,2026-09-01) Extended [[A#^{a_id}]] #stated (2026-03-20)"
        s_id = lid(s_line)
        s_loc_x = {"vault": "org", "note": "updates.md", "checksum": "sha256:" + "1" * 64, "lines": [1, 1], "line_id": s_id}
        s_loc_y = {"vault": "org", "note": "updates.md", "checksum": "sha256:" + "2" * 64, "lines": [1, 1], "line_id": s_id}
        client2 = Mock(chain=["person:alice"])

        def fake_call2(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": search_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                if args["note"] == "a.md":
                    return True, {
                        "vaults": ["org"],
                        "loc": {"vault": "org", "note": "a.md", "checksum": search_loc["checksum"], "lines": [1, 1]},
                        "text": a_line + "\n", "truncated": False,
                        "lines": [{"loc": search_loc, "category": "assumption", "provenance": "stated",
                                   "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                                   "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                                   "sources": [], "pointers": [], "anchors": [],
                                   "superseded_by": [s_loc_x]}],
                    }
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "updates.md", "checksum": s_loc_y["checksum"], "lines": [1, 1]},
                    "text": s_line + "\n", "truncated": False,
                    "lines": [{"loc": s_loc_y, "category": "supersedes", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-04-01", "to": "2026-09-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            raise AssertionError(f"unexpected call {tool}")

        client2.call.side_effect = fake_call2
        rep2 = expiry_review.Inspector(client2, self._config()).build_report()
        self.assertFalse(rep2["complete"])
        self.assertIn("note_changed_during_scan", [g["reason"] for g in rep2["coverage"]["gaps"]])

    def test_superseder_earlier_valid_to_overrides_explicit_end_date(self):
        # Replacement A has @effective[2026-01-01,2026-06-01) but was itself superseded on
        # 2026-02-01 (valid.to=2026-02-01); replacement B runs [2026-03-01,2026-05-01).
        # At cutoff 2026-04-01, only B holds -> no false conflict!
        orig_line = "- [assumption] @effective[2026-01-01,2026-04-01) Orig #stated (2026-01-01)"
        ra_line = f"- [supersedes] @effective[2026-01-01,2026-06-01) Repl A [[O#^{lid(orig_line)}]] #stated (2026-01-01)"
        rb_line = f"- [supersedes] @effective[2026-03-01,2026-05-01) Repl B [[O#^{lid(orig_line)}]] #stated (2026-03-01)"
        o_loc = {"vault": "org", "note": "o.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": lid(orig_line)}
        ra_loc = {"vault": "org", "note": "o.md", "checksum": "sha256:" + "a" * 64, "lines": [2, 2], "line_id": lid(ra_line)}
        rb_loc = {"vault": "org", "note": "o.md", "checksum": "sha256:" + "a" * 64, "lines": [3, 3], "line_id": lid(rb_line)}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": o_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "o.md", "checksum": o_loc["checksum"], "lines": [1, 3]},
                    "text": "\n".join([orig_line, ra_line, rb_line]) + "\n", "truncated": False,
                    "lines": [
                        {"loc": o_loc, "category": "assumption", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                         "sources": [], "pointers": [], "anchors": [], "superseded_by": [ra_loc, rb_loc]},
                        {"loc": ra_loc, "category": "supersedes", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-01-01", "to": "2026-02-01"},
                         "sources": [], "pointers": [], "anchors": []},
                        {"loc": rb_loc, "category": "supersedes", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-03-01", "to": "2026-05-01"},
                         "sources": [], "pointers": [], "anchors": []},
                    ],
                }
            if tool == "links":
                return True, {"vaults": ["org"], "edges": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertTrue(report["complete"])
        self.assertEqual(report["unknown_validity"], [])
        self.assertEqual(report["approaching_review"], [])

    def test_unreadable_superseder_fails_closed_without_leaking_vault_or_note(self):
        a1 = "- [assumption] @effective[2026-01-01,2026-04-01) One #stated (2026-01-01)"
        a2 = "- [assumption] @effective[2026-01-01,2026-04-02) Two #stated (2026-01-01)"
        l1 = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": lid(a1)}
        l2 = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [2, 2], "line_id": lid(a2)}
        priv1 = {"vault": "team/private", "note": "confidential.md", "checksum": "sha256:" + "1" * 64, "lines": [1, 1], "line_id": "111111111111"}
        priv2 = {"vault": "team/private", "note": "confidential.md", "checksum": "sha256:" + "2" * 64, "lines": [2, 2], "line_id": "222222222222"}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = ([{"loc": l1, "scope": "notes", "score": 1.0}, {"loc": l2, "scope": "notes", "score": 1.0}]
                        if args["query"] == r"@effective[\[(]" else [])
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "a.md", "checksum": l1["checksum"], "lines": [1, 2]},
                    "text": a1 + "\n" + a2 + "\n", "truncated": False,
                    "lines": [
                        {"loc": l1, "category": "assumption", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                         "sources": [], "pointers": [], "anchors": [], "superseded_by": [priv1]},
                        {"loc": l2, "category": "assumption", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-01-01", "to": "2026-04-02"},
                         "sources": [], "pointers": [], "anchors": [], "superseded_by": [priv2]},
                    ],
                }
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(client, self._config()).build_report()
        self.assertEqual(ctx.exception.code, "vault_scope_mismatch")
        serialized = json.dumps(expiry_review.unavailable_report(self._config(), ctx.exception.code, ctx.exception.message))
        self.assertNotIn("private", serialized)
        self.assertNotIn("confidential", serialized)

    def test_superseder_with_absent_valid_uses_explicit_effective_start(self):
        orig = "- [assumption] @effective[2026-01-01,2026-04-01) Temp rate #stated (2026-01-01)"
        repl = f"- [supersedes] @effective[2026-05-01,2026-07-01) Delayed [[O#^{lid(orig)}]] #stated (by:alice 2026-03-20)"
        o_loc = {"vault": "org", "note": "o.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": lid(orig)}
        r_loc = {"vault": "org", "note": "o.md", "checksum": "sha256:" + "a" * 64, "lines": [2, 2], "line_id": lid(repl)}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": o_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "o.md", "checksum": o_loc["checksum"], "lines": [1, 2]},
                    "text": orig + "\n" + repl + "\n", "truncated": False,
                    "lines": [
                        {"loc": o_loc, "category": "assumption", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                         "sources": [], "pointers": [], "anchors": [], "superseded_by": [r_loc]},
                        # Note: valid field is absent, written is 2026-03-20, explicit @effective starts 2026-05-01.
                        {"loc": r_loc, "category": "supersedes", "provenance": "stated",
                         "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                         "written": "2026-03-20", "sources": [], "pointers": [], "anchors": []},
                    ],
                }
            if tool == "links":
                return True, {"vaults": ["org"], "edges": [], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertTrue(report["complete"])
        # Uncovered April gap must NOT be suppressed by written=2026-03-20!
        self.assertEqual([i["ref"] for i in report["approaching_review"]], [f"org:o.md#^{lid(orig)}"])

    def test_noncontiguous_read_pages_rejected_and_prevent_whole_note_attribution(self):
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Line 1 #stated (2026-01-01)"
        a_loc = {"vault": "org", "note": "n.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": lid(a_line)}
        client = Mock(chain=["person:alice"])

        def fake_call(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                # Skips line 2: returns [1, 1] with noncontiguous next [3, 3].
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "n.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                    "text": a_line + "\n", "truncated": True, "next": [3, 3],
                    "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            raise AssertionError(f"unexpected call {tool}")

        client.call.side_effect = fake_call
        report = expiry_review.Inspector(client, self._config()).build_report()
        self.assertFalse(report["complete"])
        self.assertIn("note_span_mismatch", [g["reason"] for g in report["coverage"]["gaps"]])
        self.assertEqual(report["approaching_review"], [])

    def test_malformed_success_responses_fail_closed(self):
        # 1. Malformed status (missing vault.skipped)
        c_status = Mock(chain=["person:alice"])
        c_status.call.return_value = (True, {"server": {"chain": ["person:alice"], "vaults": ["org"]}})
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(c_status, self._config()).build_report()
        self.assertEqual(ctx.exception.code, "status_malformed")

        # 2. Malformed search (missing mandatory hits list)
        c_search = Mock(chain=["person:alice"])
        c_search.call.side_effect = lambda tool, **args: (
            (True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                    "vault": {"skipped": {"unreadable": 0, "oversize": 0}}})
            if tool == "status" else (True, {"vaults": ["org"], "more": False})
        )
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(c_search, self._config()).build_report()
        self.assertEqual(ctx.exception.code, "search_malformed")

        # 3. Malformed links (missing mandatory edges list)
        a_line = "- [assumption] @effective[2026-01-01,2026-04-01) Rate #stated (2026-01-01)"
        a_loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1], "line_id": lid(a_line)}
        c_links = Mock(chain=["person:alice"])

        def fake_links(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                hits = [{"loc": a_loc, "scope": "notes", "score": 1.0}] if args["query"] == r"@effective[\[(]" else []
                return True, {"vaults": ["org"], "hits": hits, "more": False}
            if tool == "read":
                return True, {
                    "vaults": ["org"],
                    "loc": {"vault": "org", "note": "a.md", "checksum": a_loc["checksum"], "lines": [1, 1]},
                    "text": a_line + "\n", "truncated": False,
                    "lines": [{"loc": a_loc, "category": "assumption", "provenance": "stated",
                               "author": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                               "valid": {"from": "2026-01-01", "to": "2026-04-01"},
                               "sources": [], "pointers": [], "anchors": []}],
                }
            if tool == "links":
                return True, {"vaults": ["org"], "more": False}
            raise AssertionError(f"unexpected call {tool}")

        c_links.call.side_effect = fake_links
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            expiry_review.Inspector(c_links, self._config()).build_report()
        self.assertEqual(ctx.exception.code, "links_malformed")

    def test_malformed_search_hits_fail_closed(self):
        for hit in ({}, None, {"loc": []}, {"loc": {"vault": "org", "note": 1}},
                    {"loc": {"vault": "org", "note": "n.md", "checksum": "abc", "line_id": []}}):
            with self.subTest(hit=hit):
                client = Mock(chain=["person:alice"])

                def fake_call(tool, **args):
                    if tool == "status":
                        return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                                      "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
                    self.assertEqual(tool, "search")
                    return True, {"vaults": ["org"], "more": False, "hits": [hit]}

                client.call.side_effect = fake_call
                with self.assertRaises(expiry_review.Unavailable) as ctx:
                    expiry_review.Inspector(client, self._config()).build_report()
                self.assertEqual(ctx.exception.code, "search_malformed")

    def test_source_metadata_cannot_leak_locations_in_serialized_report(self):
        line = "- [assumption] Rate; review-by: 2026-04-01 #stated (2026-01-01)"
        loc = {"vault": "org", "note": "a.md", "checksum": "sha256:" + "a" * 64, "lines": [1, 1]}
        obs_loc = dict(loc, line_id=lid(line))
        private = {"vault": "team/private", "note": "confidential.md"}

        def fake_call(tool, **args):
            if tool == "status":
                return True, {"server": {"chain": ["person:alice"], "vaults": ["org"]},
                              "vault": {"skipped": {"unreadable": 0, "oversize": 0}}}
            if tool == "search":
                return True, {"vaults": ["org"], "more": False, "hits": [{"loc": obs_loc}]}
            if tool == "links":
                return True, {"vaults": ["org"], "more": False, "edges": []}
            self.assertEqual(tool, "read")
            return True, {"vaults": ["org"], "loc": loc, "text": line, "truncated": False,
                          "lines": [{"loc": obs_loc, "category": "assumption", "sources": [source]}]}

        with patch.object(expiry_review, "ReadOnlyClient") as factory:
            client = factory.return_value.__enter__.return_value
            client.chain = ["person:alice"]
            client.call.side_effect = fake_call
            for source in ({"target": "S", "resolved": True, "loc": private},
                           {"target": "S", "resolved": True, "at": private}):
                with self.subTest(source=source):
                    report = expiry_review.run_review(self._config())
                    serialized = json.dumps(report)
                    self.assertNotIn("team/private", serialized)
                    self.assertNotIn("confidential.md", serialized)
                    self.assertEqual(report["status"], "unavailable")

    def test_edges_must_match_subject_direction_kind_and_depth(self):
        loc = {"vault": "org", "note": "a.md", "line_id": "a" * 12, "checksum": "sha256:" + "a" * 64}
        other = dict(loc, note="d.md", line_id="d" * 12)
        edge = {"kind": "relation", "name": "mentions", "from": other, "to": loc, "depth": 1}
        for direction, changes in (
            ("in", {"to": dict(loc, note="b.md")}), ("in", {"to": dict(loc, line_id="b" * 12)}),
            ("out", {}), ("in", {"kind": "evidence"}), ("in", {"depth": 2}),
            ("in", {"depth": True}), ("in", {"name": None}),
        ):
            with self.subTest(direction=direction, changes=changes):
                client = Mock()
                client.call.return_value = True, {"vaults": ["org"], "more": False, "edges": [edge | changes]}
                inspector = expiry_review.Inspector(client, self._config())
                inspector.readable_vaults = ["org"]
                with self.assertRaises(expiry_review.Unavailable) as ctx:
                    inspector.get_line_links(expiry_review.key_of(loc), direction)
                self.assertEqual(ctx.exception.code, "links_malformed")

    def test_read_only_client_refuses_note_append(self):
        client = expiry_review.ReadOnlyClient.__new__(expiry_review.ReadOnlyClient)
        with self.assertRaises(expiry_review.Unavailable) as ctx:
            client.call("note_append", note="x.md")
        self.assertEqual(ctx.exception.code, "read_only")


if __name__ == "__main__":
    unittest.main()
