#!/usr/bin/env python3
"""Colocated unit and live portable MCP tests for eval/shared_evidence_cost/.

    python3 eval/shared_evidence_cost/test_shared_evidence_cost.py
    python3 eval/shared_evidence_cost/test_shared_evidence_cost.py --unit-only
    EXOGRAPH_BINARY=rattle/rust/target/release/exograph python3 eval/shared_evidence_cost/test_shared_evidence_cost.py

Python standard library only. Uses isolated temporary directories and public
synthetic fixtures with no network or paid model calls.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.shared_evidence_cost import (  # noqa: E402
    DecisionCheckSpec,
    DirectEvidenceReader,
    EvidenceRef,
    RequestBatchReader,
    ScopeSpec,
    compare_outcomes,
    evaluate_batch,
    evaluate_decision,
    evaluate_separate,
)
from eval.shared_evidence_cost.run import (  # noqa: E402
    default_binary,
    run_all,
)


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _obs(
    vault: str,
    note: str,
    checksum: str,
    line_no: int,
    line_id: str,
    *,
    category: str = "decision",
    provenance: Optional[str] = "stated",
    valid: Optional[Dict[str, str]] = None,
    sources: Optional[List[Dict[str, Any]]] = None,
    pointers: Optional[List[Dict[str, Any]]] = None,
    anchors: Optional[List[Dict[str, Any]]] = None,
    superseded_by: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "loc": {
            "vault": vault,
            "note": note,
            "checksum": checksum,
            "lines": [line_no, line_no],
            "line_id": line_id,
        },
        "category": category,
        "provenance": provenance,
        "author": {
            "id": "aaaaaaaa",
            "kind": "human",
            "actor": "person:alice",
            "chain": ["person:alice"],
            "owners": {},
            "identity_trust": "self_asserted",
            "origin": "record",
        },
        "sources": sources if sources is not None else [{"target": "Source A", "resolved": True}],
        "pointers": pointers if pointers is not None else [],
        "anchors": anchors if anchors is not None else [],
    }
    if valid is not None:
        item["valid"] = valid
    if superseded_by:
        item["superseded_by"] = superseded_by
    return item


class FakeMcpClient:
    """In-memory deterministic MCP stub implementing `call(tool, args)`."""

    def __init__(
        self,
        *,
        chain: Tuple[str, ...] = ("person:alice",),
        readable_vaults: Tuple[str, ...] = ("org", "person/alice", "team/alpha"),
        writable_vaults: Tuple[str, ...] = ("person/alice", "org", "team/alpha"),
        identity_trust: str = "self_asserted",
    ) -> None:
        self.chain = list(chain)
        self.readable_vaults = list(readable_vaults)
        self.writable_vaults = list(writable_vaults)
        self.identity_trust = identity_trust
        self.vault_lines = 10
        self.vault_notes = 4
        self.vault_drifted = 0
        self.repos: List[Dict[str, Any]] = [
            {"repo": "github.com/example/ferry", "ref": "main", "indexed": "a" * 40}
        ]
        self.notes: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.code_files: Dict[Tuple[str, str, Optional[str]], Dict[str, Any]] = {}
        self.anchors: Dict[str, Dict[str, Any]] = {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.next_append_error: Optional[str] = None

    def put_note(
        self,
        vault: str,
        note: str,
        text: str,
        *,
        lines: Optional[List[Dict[str, Any]]] = None,
        superseded: Optional[List[Dict[str, Any]]] = None,
        truncated: bool = False,
        cut: bool = False,
        override_checksum: Optional[str] = None,
    ) -> str:
        checksum = override_checksum or _sha256(text)
        body: Dict[str, Any] = {
            "loc": {"vault": vault, "note": note, "checksum": checksum},
            "text": text,
            "truncated": truncated,
            "vaults": [vault],
        }
        if lines is not None:
            body["lines"] = lines
        if superseded:
            body["superseded"] = superseded
        if cut:
            body["cut"] = True
        self.notes[(vault, note)] = body
        return checksum

    def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
        self.calls.append((tool, copy.deepcopy(args)))
        if tool == "status":
            return (
                True,
                {
                    "server": {
                        "version": "0.2.0",
                        "schema": 1,
                        "role": "reader",
                        "principal": "harbor-ops",
                        "chain": list(self.chain),
                        "identity_trust": self.identity_trust,
                        "vaults": list(self.readable_vaults),
                        "write_vaults": list(self.writable_vaults),
                    },
                    "totals": {"repos": len(self.repos), "behind": 0, "max_lag_seconds": 0},
                    "repos": copy.deepcopy(self.repos),
                    "vault": {
                        "notes": self.vault_notes,
                        "lines": self.vault_lines,
                        "defects": 0,
                        "drifted": self.vault_drifted,
                        "rejected_authors": 0,
                        "skipped": {"oversize": 0, "unreadable": 0},
                    },
                },
                0.001,
            )
        if tool == "note_append":
            if self.next_append_error:
                err = self.next_append_error
                self.next_append_error = None
                return False, {"error": {"code": err, "message": "injected error"}}, 0.001
            self.vault_lines += len(args.get("observations") or [])
            return True, {"written": [{"line_id": "fedcba987654"}]}, 0.001
        if tool == "read":
            if "anchor" in args:
                body = self.anchors.get(args["anchor"])
                if body is None:
                    return False, {"error": {"code": "not_found", "message": "missing"}}, 0.001
                return True, copy.deepcopy(body), 0.001
            if "repo" in args:
                key = (args["repo"], args["path"], args.get("as_of"))
                body = self.code_files.get(key)
                if body is None:
                    return False, {"error": {"code": "not_found", "message": "missing"}}, 0.001
                return True, copy.deepcopy(body), 0.001
            vault = args.get("vault")
            note = args["note"]
            if vault is not None and vault not in self.readable_vaults:
                return False, {"error": {"code": "not_found", "message": "not found"}}, 0.001
            if vault is None:
                matches = [
                    b for (v, n), b in self.notes.items() if n == note and v in self.readable_vaults
                ]
                if len(matches) != 1:
                    return False, {"error": {"code": "not_found", "message": "not found"}}, 0.001
                body = copy.deepcopy(matches[0])
            else:
                stored = self.notes.get((vault, note))
                if stored is None:
                    return False, {"error": {"code": "not_found", "message": "not found"}}, 0.001
                body = copy.deepcopy(stored)
            if "lines" in args:
                body["loc"]["lines"] = list(args["lines"])
            return True, body, 0.001
        raise AssertionError(f"unexpected tool: {tool}")


class BatchReaderUnitTests(unittest.TestCase):
    def test_dedup_visible_references_and_share_across_line_ids(self) -> None:
        client = FakeMcpClient()
        text = "# Policy\n- [decision] A\n- [fact] B\n"
        cs = _sha256(text)
        client.put_note(
            "org",
            "policies/shared.md",
            text,
            lines=[
                _obs("org", "policies/shared.md", cs, 2, "111111111111", valid={"from": "2026-01-01"}),
                _obs("org", "policies/shared.md", cs, 3, "222222222222", provenance="inferred", valid={"from": "2026-01-01"}),
            ],
        )
        ref1 = EvidenceRef(vault="org", note="policies/shared.md", line_id="111111111111", role="policy")
        ref2 = EvidenceRef(vault="org", note="policies/shared.md", line_id="222222222222", role="evidence")

        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            r1 = reader.read_ref(ref1)
            r2 = reader.read_ref(ref2)
            self.assertTrue(r1.visible and not r1.from_cache)
            self.assertTrue(r2.visible and r2.from_cache)
            # Mutating returned payload must not corrupt cached entry.
            assert r1.body is not None
            r1.body["text"] = "TAMPERED"
            r3 = reader.read_ref(ref1)
            assert r3.body is not None
            self.assertEqual(r3.body["text"], text)
            self.assertEqual(reader.stats.cache_misses, 1)
            self.assertEqual(reader.stats.cache_hits, 2)

        # Closed reader must reject reads and have cleared cache.
        self.assertEqual(reader.cached_count, 0)
        with self.assertRaises(RuntimeError):
            reader.read_ref(ref1)

    def test_no_global_cache_across_reader_instances(self) -> None:
        client = FakeMcpClient()
        text = "# Source\nm1 hello\n"
        client.put_note("org", "sources/log.md", text)
        ref = EvidenceRef(vault="org", note="sources/log.md")

        with RequestBatchReader(client, effective_date="2026-03-15") as r1:
            self.assertFalse(r1.read_ref(ref).from_cache)
            self.assertTrue(r1.read_ref(ref).from_cache)
        with RequestBatchReader(client, effective_date="2026-03-15") as r2:
            out = r2.read_ref(ref)
            self.assertTrue(out.visible)
            self.assertFalse(out.from_cache)

        read_calls = [c for c in client.calls if c[0] == "read"]
        self.assertEqual(len(read_calls), 2)

    def test_never_caches_missing_truncated_cut_or_corrupt_checksum(self) -> None:
        client = FakeMcpClient()
        client.put_note("org", "sources/trunc.md", "hello\n", truncated=True)
        client.put_note("org", "sources/cut.md", "hello\n", cut=True)
        client.put_note(
            "org",
            "sources/badsum.md",
            "hello\n",
            override_checksum="sha256:" + "0" * 64,
        )
        missing_ref = EvidenceRef(vault="org", note="sources/nope.md")
        trunc_ref = EvidenceRef(vault="org", note="sources/trunc.md")
        cut_ref = EvidenceRef(vault="org", note="sources/cut.md")
        bad_ref = EvidenceRef(vault="org", note="sources/badsum.md")

        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            for ref in (missing_ref, trunc_ref, cut_ref, bad_ref):
                a = reader.read_ref(ref)
                b = reader.read_ref(ref)
                self.assertFalse(a.visible)
                self.assertFalse(b.visible)
                self.assertFalse(a.from_cache)
                self.assertFalse(b.from_cache)
            self.assertEqual(reader.cached_count, 0)
            self.assertEqual(reader.stats.uncacheable_reads, 8)
        self.assertEqual(sum(1 for t, _ in client.calls if t == "read"), 8)

    def test_invalidation_on_all_four_axes(self) -> None:
        client = FakeMcpClient()
        client.put_note("org", "sources/s1.md", "org data\n")
        client.put_note("team/alpha", "policies/a1.md", "alpha secret\n")
        org_ref = EvidenceRef(vault="org", note="sources/s1.md")
        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a1.md")

        with RequestBatchReader(
            client,
            effective_date="2026-03-15",
            revision="r1",
        ) as reader:
            self.assertTrue(reader.read_ref(org_ref).visible)
            self.assertTrue(reader.read_ref(alpha_ref).visible)
            self.assertEqual(reader.cached_count, 2)

            # 1. Scope change invalidates cache & enforces narrower scope.
            self.assertEqual(
                reader.update_context(scope=ScopeSpec(vaults=("org",))),
                ("scope",),
            )
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(alpha_ref).visible)
            self.assertFalse(reader.read_ref(org_ref).from_cache)

            # 2. Effective date change invalidates cache.
            self.assertEqual(
                reader.update_context(effective_date="2026-04-01"),
                ("effective_date",),
            )
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(org_ref).from_cache)

            # 3. Revision change (explicit caller token, status vault_lines, repo head).
            self.assertEqual(reader.update_context(revision="r2"), ("revision",))
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(org_ref).from_cache)

            client.vault_lines += 1
            self.assertEqual(reader.refresh_snapshot(), ("revision",))
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(org_ref).from_cache)

            client.repos[0]["indexed"] = "b" * 40
            self.assertEqual(reader.refresh_snapshot(), ("revision",))
            self.assertEqual(reader.cached_count, 0)

            # 4. Identity change (chain or readable vaults shrink).
            reader.update_context(scope=ScopeSpec())
            self.assertTrue(reader.read_ref(alpha_ref).visible)
            client.readable_vaults = ["org", "person/alice"]
            self.assertEqual(reader.refresh_snapshot(), ("identity",))
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(alpha_ref).visible)

            # Identity trust / chain change.
            self.assertTrue(reader.read_ref(org_ref).visible)
            client.chain = ["person:bob"]
            client.readable_vaults = ["org", "person/bob", "team/beta"]
            self.assertEqual(reader.refresh_snapshot(), ("identity",))
            self.assertEqual(reader.cached_count, 0)

    def test_expected_chain_fails_closed(self) -> None:
        client = FakeMcpClient(chain=("person:bob",), readable_vaults=("org", "person/bob"))
        with self.assertRaises(PermissionError):
            RequestBatchReader(client, expected_chain=["person:alice"])

    def test_note_append_and_silent_checksum_drift_invalidate_cache(self) -> None:
        client = FakeMcpClient()
        text_v1 = "line 1\nline 2\n"
        client.put_note("org", "policies/p.md", text_v1)
        span_ref = EvidenceRef(vault="org", note="policies/p.md", lines=(1, 1))
        full_ref = EvidenceRef(vault="org", note="policies/p.md")

        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            self.assertTrue(reader.read_ref(span_ref).visible)
            self.assertTrue(reader.read_ref(span_ref).from_cache)

            # Silent same-line-count edit (vault_lines unchanged!) detected via checksum drift.
            client.put_note("org", "policies/p.md", "line 1 edited\nline 2\n")
            out = reader.read_ref(full_ref)
            self.assertTrue(out.visible)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 1)
            # Previous span entry must have been evicted on checksum drift.
            self.assertFalse(reader.read_ref(span_ref).from_cache)

            # Local note_append invalidates immediately.
            ok, _ = reader.note_append(vault="org", note="policies/p.md", observations=[{"text": "x"}])
            self.assertTrue(ok)
            self.assertEqual(reader.cached_count, 0)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 2)

            # Internal error on note_append also invalidates conservatively.
            self.assertTrue(reader.read_ref(full_ref).visible)
            client.next_append_error = "internal"
            ok_err, _ = reader.note_append(vault="org", note="policies/p.md", observations=[{"text": "y"}])
            self.assertFalse(ok_err)
            self.assertEqual(reader.cached_count, 0)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 3)

    def test_per_spec_scope_override_does_not_leak_to_next_spec(self) -> None:
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d1.md",
            d_text,
            lines=[_obs("org", "decisions/d1.md", d_cs, 2, "111111111111", valid={"from": "2026-01-01"})],
        )
        a_text = "# A\n- [rule] alpha\n"
        a_cs = _sha256(a_text)
        client.put_note(
            "team/alpha",
            "policies/a.md",
            a_text,
            lines=[_obs("team/alpha", "policies/a.md", a_cs, 2, "222222222222", valid={"from": "2026-01-01"})],
        )
        d_ref = EvidenceRef(vault="org", note="decisions/d1.md", line_id="111111111111")
        a_ref = EvidenceRef(vault="team/alpha", note="policies/a.md", line_id="222222222222")

        spec_narrow = DecisionCheckSpec(
            decision_id="D-NARROW",
            decision_ref=d_ref,
            evidence_refs=(a_ref,),
            effective_date="2026-03-15",
            scope=ScopeSpec(vaults=("org",)),
        )
        spec_default = DecisionCheckSpec(
            decision_id="D-DEFAULT",
            decision_ref=d_ref,
            evidence_refs=(a_ref,),
            effective_date="2026-03-15",
            scope=None,
        )
        sep = evaluate_separate(client, [spec_narrow, spec_default], effective_date="2026-03-15")
        bat, stats = evaluate_batch(client, [spec_narrow, spec_default], effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(sep, bat), [])
        self.assertEqual(bat[0].outcome, "missing_data")
        self.assertEqual(bat[1].outcome, "supported")
        self.assertGreaterEqual(stats.invalidations_by_reason["scope"], 2)

    def test_outcomes_confidence_missing_vs_negative_and_scope_superseded_filtering(self) -> None:
        client = FakeMcpClient()
        d_text = "# D\n- [decision] check\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )

        # Evidence covering: drift (medium), unresolved source (missing_data),
        # withdrawn (negative), not_yet_effective (negative), superseded by out-of-scope vault.
        e_text = "# E\n"
        e_cs = _sha256(e_text)
        client.put_note(
            "org",
            "policies/e.md",
            e_text,
            lines=[
                _obs(
                    "org",
                    "policies/e.md",
                    e_cs,
                    2,
                    "111111111111",
                    valid={"from": "2026-01-01"},
                    anchors=[{"anchor": "code://r/f@abc", "drift": "moved"}],
                ),
                _obs(
                    "org",
                    "policies/e.md",
                    e_cs,
                    3,
                    "222222222222",
                    valid={"from": "2026-01-01"},
                    sources=[{"target": "Missing Src", "resolved": False}],
                ),
                _obs(
                    "org",
                    "policies/e.md",
                    e_cs,
                    4,
                    "333333333333",
                    valid={"from": "2026-04-01", "to": "2026-03-01"},
                ),
                _obs(
                    "org",
                    "policies/e.md",
                    e_cs,
                    5,
                    "444444444444",
                    valid={"from": "2026-05-01"},
                ),
                _obs(
                    "org",
                    "policies/e.md",
                    e_cs,
                    6,
                    "555555555555",
                    valid={"from": "2026-01-01"},
                    superseded_by=[
                        {
                            "vault": "team/alpha",
                            "note": "policies/override.md",
                            "checksum": "sha256:" + "c" * 64,
                            "line_id": "999999999999",
                        }
                    ],
                ),
            ],
        )
        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa")
        specs = [
            DecisionCheckSpec(
                decision_id="DRIFT",
                decision_ref=d_ref,
                evidence_refs=(EvidenceRef(vault="org", note="policies/e.md", line_id="111111111111"),),
                effective_date="2026-03-15",
            ),
            DecisionCheckSpec(
                decision_id="UNRESOLVED",
                decision_ref=d_ref,
                evidence_refs=(EvidenceRef(vault="org", note="policies/e.md", line_id="222222222222"),),
                effective_date="2026-03-15",
            ),
            DecisionCheckSpec(
                decision_id="WITHDRAWN",
                decision_ref=d_ref,
                evidence_refs=(EvidenceRef(vault="org", note="policies/e.md", line_id="333333333333"),),
                effective_date="2026-03-15",
            ),
            DecisionCheckSpec(
                decision_id="UPCOMING",
                decision_ref=d_ref,
                evidence_refs=(EvidenceRef(vault="org", note="policies/e.md", line_id="444444444444"),),
                effective_date="2026-03-15",
            ),
            DecisionCheckSpec(
                decision_id="SCOPED_SUP",
                decision_ref=d_ref,
                evidence_refs=(EvidenceRef(vault="org", note="policies/e.md", line_id="555555555555"),),
                effective_date="2026-03-15",
                scope=ScopeSpec(vaults=("org",)),
            ),
        ]

        sep = evaluate_separate(client, specs, effective_date="2026-03-15")
        bat, _ = evaluate_batch(client, specs, effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(sep, bat), [])

        by_id = {o.decision_id: o for o in bat}
        self.assertEqual((by_id["DRIFT"].outcome, by_id["DRIFT"].confidence), ("supported", "medium"))
        self.assertEqual((by_id["UNRESOLVED"].outcome, by_id["UNRESOLVED"].confidence), ("missing_data", "none"))
        self.assertEqual((by_id["WITHDRAWN"].outcome, by_id["WITHDRAWN"].reasons), ("negative", ("evidence_withdrawn",)))
        self.assertEqual((by_id["UPCOMING"].outcome, by_id["UPCOMING"].reasons), ("negative", ("evidence_not_yet_effective",)))
        # Out-of-scope team/alpha supersession must not leak into org-only scope.
        self.assertEqual(by_id["SCOPED_SUP"].outcome, "supported")
        self.assertEqual(by_id["SCOPED_SUP"].superseded_by, ())

    def test_code_ref_dedup_and_as_of_invalidation(self) -> None:
        client = FakeMcpClient()
        client.code_files[("github.com/example/ferry", "src/pool.rs", "2026-02-01")] = {
            "loc": {"repo": "github.com/example/ferry", "path": "src/pool.rs", "commit": "a" * 40},
            "text": "const POOL: usize = 8;\n",
            "truncated": False,
        }
        client.code_files[("github.com/example/ferry", "src/pool.rs", "2026-03-15")] = {
            "loc": {"repo": "github.com/example/ferry", "path": "src/pool.rs", "commit": "b" * 40},
            "text": "const POOL: usize = 16;\n",
            "truncated": False,
        }
        code_ref = EvidenceRef(kind="code", repo="github.com/example/ferry", path="src/pool.rs")
        with RequestBatchReader(
            client,
            scope=ScopeSpec(kinds=("notes", "code"), repos=("github.com/example/ferry",)),
            effective_date="2026-02-01",
        ) as reader:
            c1 = reader.read_ref(code_ref)
            c2 = reader.read_ref(code_ref)
            self.assertTrue(c1.visible and not c1.from_cache)
            self.assertTrue(c2.visible and c2.from_cache)
            assert c1.body is not None
            self.assertIn("8", c1.body["text"])

            reader.update_context(effective_date="2026-03-15")
            c3 = reader.read_ref(code_ref)
            self.assertTrue(c3.visible and not c3.from_cache)
            assert c3.body is not None
            self.assertIn("16", c3.body["text"])

            # Removing "code" from scope blocks code reads.
            reader.update_context(scope=ScopeSpec(kinds=("notes",)))
            self.assertFalse(reader.read_ref(code_ref).visible)

    def test_input_validation_rejects_malformed_inputs(self) -> None:
        with self.assertRaises(ValueError):
            EvidenceRef(vault="../evil", note="a.md")
        with self.assertRaises(ValueError):
            EvidenceRef(vault="org", note="../escape.md")
        with self.assertRaises(ValueError):
            EvidenceRef(vault="org", note=".hidden/a.md")
        with self.assertRaises(ValueError):
            EvidenceRef(vault="org", note="not-markdown.txt")
        with self.assertRaises(ValueError):
            EvidenceRef(vault="org", note="a.md", as_of="2026-03-15")
        with self.assertRaises(ValueError):
            EvidenceRef(vault="org", note="a.md", line_id="short")
        with self.assertRaises(ValueError):
            ScopeSpec(kinds=("bogus",))
        with self.assertRaises(ValueError):
            RequestBatchReader(FakeMcpClient(), effective_date="2026-03")
        with self.assertRaises(ValueError):
            RequestBatchReader(FakeMcpClient(), verify_revision="bogus")


class PortableMcpIntegrationTests(unittest.TestCase):
    """Live portable MCP integration tests against `rattle/rust` `exograph`."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.binary = default_binary()
        if not cls.binary.is_file():
            raise unittest.SkipTest(
                f"portable exograph binary not found at {cls.binary}; "
                "build with cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph"
            )

    def test_full_verification_suite_and_report_hygiene(self) -> None:
        report = run_all(self.binary, [1, 10, 100], revision="test")
        self.assertTrue(report["all_checks_passed"])

        # Verify bounded shared reads and call/byte reductions at 1, 10, 100.
        scales = {row["decisions"]: row for row in report["fan_in_scales"]}
        self.assertEqual(sorted(scales), [1, 10, 100])
        for n in (1, 10, 100):
            self.assertTrue(scales[n]["semantic_equivalence"])
        self.assertLess(
            scales[10]["batch_snapshot"]["calls_total"],
            scales[10]["separate"]["calls_total"],
        )
        self.assertLess(
            scales[100]["batch_snapshot"]["calls_total"],
            scales[100]["separate"]["calls_total"],
        )
        self.assertLess(
            scales[100]["batch_status_verified"]["calls_total"],
            scales[100]["separate"]["calls_total"],
        )
        # Shared visible evidence reads stay bounded as N scales 10x (10 -> 100):
        # cache misses grow only by unique decision notes (+90) plus uncached missing_data (+9),
        # NOT by repeated shared visible reads (+360).
        misses_10 = scales[10]["batch_snapshot"]["stats"]["cache_misses"]
        misses_100 = scales[100]["batch_snapshot"]["stats"]["cache_misses"]
        self.assertEqual(misses_100 - misses_10, 99)

        # Verify mid-batch correction and two distinct readers.
        self.assertTrue(report["mid_batch_correction"]["semantic_equivalence"])
        self.assertEqual(
            report["mid_batch_correction"]["batch_status_verified"]["stats"][
                "invalidations_by_reason"
            ]["revision"],
            1,
        )
        self.assertTrue(report["two_distinct_readers"]["no_cross_user_leak"])
        self.assertTrue(report["two_distinct_readers"]["missing_data_distinct_from_negative"])

        # Report must not contain home paths or temporary directory paths.
        serialized = json.dumps(report)
        self.assertNotIn("/home/", serialized)
        self.assertNotIn("/Users/", serialized)
        self.assertNotIn("/tmp/", serialized)

    def test_cli_runner_writes_report_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory(prefix="exo-shared-cli-") as tmp:
            out_path = Path(tmp) / "report.json"
            done = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "run.py"),
                    "--binary",
                    str(self.binary),
                    "--sizes",
                    "1",
                    "10",
                    "--out",
                    str(out_path),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(done.returncode, 0, msg=done.stdout + done.stderr)
            self.assertIn("PASS", done.stdout)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["all_checks_passed"])


if __name__ == "__main__":
    if "--unit-only" in sys.argv:
        sys.argv.remove("--unit-only")
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BatchReaderUnitTests)
        runner = unittest.TextTestRunner(verbosity=2)
        sys.exit(0 if runner.run(suite).wasSuccessful() else 1)
    unittest.main(verbosity=2)
