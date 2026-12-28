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
from dataclasses import replace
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

from eval import mcp  # noqa: E402
from eval.shared_evidence_cost import (  # noqa: E402
    DecisionCheckSpec,
    DirectEvidenceReader,
    EvidenceRef,
    InstrumentedMcpSession,
    RequestBatchReader,
    ScopeSpec,
    compare_outcomes,
    evaluate_batch,
    evaluate_decision,
    evaluate_separate,
    isolated_subprocess_env,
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
            "identity_trust": "local",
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
        identity_trust: str = "local",
    ) -> None:
        self.chain = list(chain)
        self.readable_vaults = list(readable_vaults)
        self.writable_vaults = list(writable_vaults)
        self.identity_trust = identity_trust
        self.vault_lines = 10
        self.vault_notes = 4
        self.vault_drifted = 0
        self.repos: List[Dict[str, Any]] = [
            {
                "repo": "github.com/example/ferry",
                "ref": "main",
                "indexed": "a" * 40,
                "lag_seconds": 0,
            }
        ]
        self.notes: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.code_files: Dict[Tuple[str, str, Optional[str]], Dict[str, Any]] = {}
        self.anchors: Dict[str, Dict[str, Any]] = {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.next_append_error: Optional[str] = None
        self.next_append_exception: Optional[BaseException] = None
        self.next_status_error: bool = False
        self.next_status_cut: bool = False
        self.session_token: str = f"fake-session-{id(self)}"
        self.on_read_hook: Optional[Any] = None
        self.on_status_hook: Optional[Any] = None
        self.append_served_notes: Optional[List[Dict[str, Any]]] = None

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
            if self.on_status_hook is not None:
                self.on_status_hook(args)
            if self.next_status_error:
                self.next_status_error = False
                return False, {"error": {"code": "internal", "message": "status unavailable"}}, 0.001
            resp_status: Dict[str, Any] = {
                "server": {
                    "version": "0.2.0",
                    "schema": 1,
                    "role": "reader",
                    "principal": "harbor-ops",
                    "agent": self.chain[-1].split(":", 1)[1],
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
            }
            if self.next_status_cut:
                self.next_status_cut = False
                resp_status["cut"] = True
            return True, resp_status, 0.001
        if tool == "note_append":
            if self.next_append_exception is not None:
                exc = self.next_append_exception
                self.next_append_exception = None
                raise exc
            if self.next_append_error:
                err = self.next_append_error
                self.next_append_error = None
                error_obj: Dict[str, Any] = {"code": err, "message": "injected error"}
                if err == "stale_checksum":
                    error_obj["checksum"] = "sha256:" + "f" * 64
                return False, {"error": error_obj}, 0.001
            self.vault_lines += len(args.get("observations") or [])
            vault = args.get("vault") or (self.writable_vaults[0] if self.writable_vaults else "person/alice")
            note_name = args.get("note", "policies/p.md")
            new_cs = "sha256:" + "e" * 64
            resp: Dict[str, Any] = {
                "note": note_name,
                "checksum": new_cs,
                "written": [
                    {"line": 10 + i, "line_id": f"{i:012x}"}
                    for i in range(max(1, len(args.get("observations") or [])))
                ],
                "write_id": "abcdef123456.1",
                "author": {
                    "id": "aaaaaaaa",
                    "kind": "human",
                    "actor": self.chain[-1],
                    "chain": list(self.chain),
                    "owners": {},
                    "identity_trust": self.identity_trust,
                    "origin": "record",
                },
            }
            if args.get("verbosity") == "detailed":
                resp["served"] = {
                    "code": [],
                    "commits": [],
                    "notes": copy.deepcopy(self.append_served_notes or []),
                    "tools": {"read": 1},
                }
            return True, resp, 0.001
        if tool == "read":
            if self.on_read_hook is not None:
                self.on_read_hook(args)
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

    def test_explicit_invalidation_and_silent_checksum_drift_invalidate_cache(self) -> None:
        client = FakeMcpClient()
        text_v1 = "line 1\nline 2\n"
        client.put_note("org", "policies/p.md", text_v1)
        span_ref = EvidenceRef(vault="org", note="policies/p.md", lines=(1, 1))
        full_ref = EvidenceRef(vault="org", note="policies/p.md")

        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            self.assertFalse(hasattr(reader, "note_append"))
            self.assertTrue(reader.read_ref(span_ref).visible)
            self.assertTrue(reader.read_ref(span_ref).from_cache)

            # Silent same-line-count edit (vault_lines unchanged!) detected via checksum drift.
            client.put_note("org", "policies/p.md", "line 1 edited\nline 2\n")
            out = reader.read_ref(full_ref)
            self.assertTrue(out.visible)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 1)
            # Previous span entry must have been evicted on checksum drift.
            self.assertFalse(reader.read_ref(span_ref).from_cache)

            # External write on the session followed by explicit invalidation clears cache.
            ok, _, _ = client.call("note_append", {"vault": "org", "note": "policies/p.md", "observations": [{"text": "x"}]})
            self.assertTrue(ok)
            reader.invalidate(reason="revision")
            self.assertEqual(reader.cached_count, 0)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 2)
            self.assertFalse(reader.read_ref(full_ref).from_cache)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 2)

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

        for token in (client.session_token, None):
            client.session_token = token
            for mode in ("status", "snapshot"):
                with self.subTest(mode=mode, token=token):
                    checks = [replace(spec_narrow, revision="temporary"), spec_default]
                    actual, stats = evaluate_batch(client, checks, revision="default", verify_revision=mode)
                    self.assertEqual(compare_outcomes(sep, actual), [])
                    self.assertEqual(stats.invalidations_by_reason["revision"], 2)

    def test_failed_probe_preserves_defaults_and_redacts_status(self) -> None:
        scoped = ScopeSpec(vaults=("org",))
        for cls in (DirectEvidenceReader, RequestBatchReader):
            with self.subTest(reader=cls):
                client = FakeMcpClient()
                client.put_note("team/alpha", "p.md", "restricted")
                reader = cls(client, scope=scoped, effective_date="2026-03-15", revision="old")
                before = reader.snapshot
                client.next_status_cut = True
                with self.assertRaises(RuntimeError) as error:
                    reader.update_context(scope=None, effective_date="2026-07-01",
                                          revision="new", probe_status=True)
                self.assertNotIn("person:alice", str(error.exception))
                self.assertNotIn("team/alpha", str(error.exception))
                self.assertFalse(reader.is_verified)
                self.assertEqual((reader.caller_scope, reader.caller_revision), (scoped, "old"))
                reader.update_context(probe_status=True)
                self.assertEqual(reader.snapshot, before)
                self.assertFalse(reader.read_ref(EvidenceRef(vault="team/alpha", note="p.md")).visible)

    def test_standalone_date_restored_for_code_reads(self) -> None:
        decision = EvidenceRef(vault="org", note="d.md", line_id="aaaaaaaaaaaa")
        spec = DecisionCheckSpec("TEMP", decision, (decision,), "2026-07-01")
        for cls in (DirectEvidenceReader, RequestBatchReader):
            with self.subTest(reader=cls):
                client = FakeMcpClient()
                reader = cls(client, effective_date="2026-03-15", scope=ScopeSpec(kinds=("notes", "code")))
                evaluate_decision(reader, spec)
                reader.read_ref(EvidenceRef(kind="code", repo="github.com/example/ferry", path="p.rs"))
                self.assertEqual(client.calls[-1][1]["as_of"], "2026-03-15")

    def test_scoped_lookup_resolves_inside_one_vault_only(self) -> None:
        client = FakeMcpClient()
        client.put_note("org", "p.md", "public")
        client.put_note("team/alpha", "p.md", "restricted")
        for cls in (DirectEvidenceReader, RequestBatchReader):
            with self.subTest(reader=cls):
                reader = cls(client, scope=ScopeSpec(vaults=("org",)))
                result = reader.read_ref(EvidenceRef(note="p.md"))
                self.assertTrue(result.visible)
                self.assertEqual(result.body["text"], "public")
                self.assertEqual(client.calls[-1][1]["vault"], "org")
                reader.update_context(scope=ScopeSpec(vaults=("org", "person/alice")))
                before = len(client.calls)
                self.assertFalse(reader.read_ref(EvidenceRef(note="p.md")).visible)
                self.assertEqual(len(client.calls), before)

    def test_superseders_within_windows_and_unrelated_contradiction(self) -> None:
        client = FakeMcpClient()
        window = {"from": "2026-01-01", "to": "2026-06-01"}
        text = "# Policy"
        cs = _sha256(text)
        ref = EvidenceRef(vault="org", note="p.md", line_id="111111111111")
        decision = EvidenceRef(vault="org", note="d.md", line_id="aaaaaaaaaaaa")
        client.put_note("org", "d.md", "decision", lines=[
            _obs("org", "d.md", _sha256("decision"), 1, decision.line_id, valid=window)
        ])
        spec = DecisionCheckSpec("WINDOW", decision, (ref,), "2026-03-15")
        base = _obs("org", "p.md", cs, 1, ref.line_id, valid=window)
        replacement = _obs("org", "p.md", cs, 2, "222222222222", category="supersedes",
                           valid={"from": "2026-03-10"})
        target = {"type": "contradicts", "resolved": True, "target": "p.md", "line_id": ref.line_id}
        contradiction = _obs("org", "p.md", cs, 3, "333333333333", category="contradiction",
                             valid=window, pointers=[target], superseded_by=[replacement["loc"]])
        unrelated = dict(contradiction, valid={"from": "2026-01-01"}, pointers=[dict(target, line_id="444444444444")],
                         superseded_by=[dict(replacement["loc"], note="missing.md")])
        cases = [
            ([dict(base, superseded_by=[replacement["loc"]]), replacement], "negative", ("evidence_superseded",)),
            ([base, contradiction, replacement], "supported", ()),
            ([base, unrelated], "supported", ()),
        ]
        for lines, outcome, reasons in cases:
            with self.subTest(lines=len(lines), outcome=outcome):
                client.put_note("org", "p.md", text, lines=lines)
                sep = evaluate_separate(client, [spec])
                bat, _ = evaluate_batch(client, [spec])
                self.assertEqual(compare_outcomes(sep, bat), [])
                self.assertEqual((bat[0].outcome, bat[0].reasons), (outcome, reasons))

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
                    anchors=[
                        {
                            "anchor": "code://github.com/example/ferry/src/a.rs@aaaa",
                            "line": 2,
                            "drift": "changed",
                            "basis": "blob",
                        }
                    ],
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
            EvidenceRef(kind="code", repo="r", path="p", symbol="")
        with self.assertRaises(ValueError):
            EvidenceRef(kind="code", repo="r", path="p", ref="")
        with self.assertRaises(ValueError):
            EvidenceRef(kind="code", repo="r", path="p", as_of="")
        with self.assertRaises(ValueError):
            EvidenceRef(kind="anchor", anchor="code://")
        with self.assertRaises(ValueError):
            EvidenceRef(kind="anchor", anchor="code://repo/file with space")
        with self.assertRaises(ValueError):
            ScopeSpec(kinds=("bogus",))
        # S6: concise or line-sliced observation refs are rejected by DecisionCheckSpec.
        with self.assertRaises(ValueError):
            DecisionCheckSpec(
                "BAD-CONCISE",
                EvidenceRef(vault="org", note="decisions/d.md", line_id="111111111111", verbosity="concise"),
                (),
                "2026-03-15",
            )
        with self.assertRaises(ValueError):
            DecisionCheckSpec(
                "BAD-SPAN",
                EvidenceRef(vault="org", note="decisions/d.md", line_id="111111111111"),
                (EvidenceRef(vault="org", note="policies/p.md", line_id="222222222222", lines=(2, 2)),),
                "2026-03-15",
            )
        # S7: negative or non-int max_status_retries is rejected.
        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="111111111111")
        spec = DecisionCheckSpec("RETRY-VAL", d_ref, (), "2026-03-15")
        with RequestBatchReader(FakeMcpClient(), effective_date="2026-03-15", verify_revision="status") as r:
            with self.assertRaises(ValueError):
                evaluate_decision(r, spec, max_status_retries=-1)
            with self.assertRaises(ValueError):
                evaluate_decision(r, spec, max_status_retries=True)  # type: ignore[arg-type]

    def test_fake_client_responses_conform_to_mcp_contract(self) -> None:
        """N2: verify FakeMcpClient status and read fixtures pass eval/mcp.py shape checks."""
        client = FakeMcpClient()
        text = "# Policy\n- [decision] ok\n"
        cs = _sha256(text)
        client.put_note(
            "org",
            "policies/p.md",
            text,
            lines=[
                _obs(
                    "org",
                    "policies/p.md",
                    cs,
                    2,
                    "111111111111",
                    valid={"from": "2026-01-01"},
                    anchors=[
                        {
                            "anchor": "code://github.com/example/ferry/src/a.rs@aaaa",
                            "line": 2,
                            "drift": "changed",
                            "basis": "blob",
                        }
                    ],
                )
            ],
        )
        ok_s, status_body, _ = client.call("status", {})
        self.assertEqual(mcp.check("status", {}, ok_s, status_body), [])
        read_args = {"vault": "org", "note": "policies/p.md", "verbosity": "detailed", "max_lines": 400}
        ok_r, read_body, _ = client.call("read", read_args)
        self.assertEqual(mcp.check("read", read_args, ok_r, read_body), [])
        append_args = {
            "vault": "org",
            "note": "policies/p.md",
            "observations": [{"category": "fact", "text": "x", "provenance": "stated"}],
        }
        ok_a, append_body, _ = client.call("note_append", append_args)
        self.assertEqual(mcp.check("note_append", append_args, ok_a, append_body), [])
        client.next_append_error = "stale_checksum"
        ok_st, stale_body, _ = client.call("note_append", append_args)
        self.assertEqual(mcp.check("note_append", append_args, ok_st, stale_body), [])

    def test_drift_during_status_probe_discards_pre_refresh_response_v1_v2_v3(self) -> None:
        """B1 (R3): write V3 during drift-triggered status probe must not cache stale V2 under V3."""
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )
        p_v1 = "# P V1\n- [decision] A\n"
        p_v2 = "# P V2\n- [decision] A\n"
        p_v3 = "# P V3\n- [decision] A\n"
        cs1, cs2, cs3 = _sha256(p_v1), _sha256(p_v2), _sha256(p_v3)

        def put_p(text: str, cs: str) -> None:
            client.put_note(
                "org",
                "policies/p.md",
                text,
                lines=[_obs("org", "policies/p.md", cs, 2, "111111111111", valid={"from": "2026-01-01"})],
            )

        put_p(p_v1, cs1)
        span_ref = EvidenceRef(vault="org", note="policies/p.md", lines=(1, 1))
        full_ref = EvidenceRef(vault="org", note="policies/p.md", line_id="111111111111")
        spec = DecisionCheckSpec(
            "V1-V2-V3",
            EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa"),
            (full_ref,),
            "2026-03-15",
        )
        state = {"stage": 0}

        def advance_on_status(_args: Dict[str, Any]) -> None:
            # When drift triggers status probe (stage 1 -> 2), land V3 before status completes!
            if state["stage"] == 1:
                state["stage"] = 2
                client.vault_lines += 1
                put_p(p_v3, cs3)

        with RequestBatchReader(client, effective_date="2026-03-15", verify_revision="status") as reader:
            self.assertTrue(reader.read_ref(span_ref).visible)
            # Move policy from V1 -> V2 silently, then hook status probe to advance V2 -> V3.
            put_p(p_v2, cs2)
            state["stage"] = 1
            client.on_status_hook = advance_on_status
            out = evaluate_decision(reader, spec)
            client.on_status_hook = None
            p_cites = [c for c in out.citations if c["note"] == "policies/p.md"]
            self.assertEqual([c["checksum"] for c in p_cites], [cs3])
            # Subsequent read must also return V3, never V2.
            cached_after = reader.read_ref(full_ref)
            self.assertEqual((cached_after.body or {})["loc"]["checksum"], cs3)

    def test_tokenless_transport_replacement_blocks_cross_user_read_and_write(self) -> None:
        """B2 & S3 (R3): None->None tokenless swap blocks cross-user cache reuse & writes in both readers."""
        alice = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice", "team/alpha"))
        bob = FakeMcpClient(chain=("person:bob",), readable_vaults=("org", "person/bob"))
        alice.session_token = None  # type: ignore[assignment]
        bob.session_token = None  # type: ignore[assignment]
        alice.put_note("team/alpha", "policies/a.md", "alpha secret\n")
        alice.put_note("org", "policies/o.md", "alice org\n")
        bob.put_note("org", "policies/o.md", "bob org\n")

        class _TokenlessProxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a.md")
        org_ref = EvidenceRef(vault="org", note="policies/o.md")

        # B2 & B3 (R4): tokenless proxy NEVER caches (even with probe_status=False)
        # and verifies identity on every read.
        proxy = _TokenlessProxy(alice)
        with RequestBatchReader(proxy, effective_date="2026-03-15", expected_chain=["person:alice"]) as reader:
            r1 = reader.read_ref(alpha_ref, probe_status=False)
            self.assertTrue(r1.visible and not r1.from_cache)
            self.assertEqual(reader.cached_count, 0)
            proxy.target = bob
            with self.assertRaises(PermissionError):
                reader.read_ref(alpha_ref, probe_status=False)

        # B3 (R4): tokenless reconnect between two Alice sessions with identical fingerprints
        # must NEVER reuse root-1 data.
        alice_r1 = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice"))
        alice_r2 = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice"))
        alice_r1.session_token = None  # type: ignore[assignment]
        alice_r2.session_token = None  # type: ignore[assignment]
        alice_r1.put_note("org", "policies/p.md", "root-1-policy\n")
        alice_r2.put_note("org", "policies/p.md", "root-2-policy\n")
        proxy_same = _TokenlessProxy(alice_r1)
        p_ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(proxy_same, effective_date="2026-03-15") as reader_same:
            out1 = reader_same.read_ref(p_ref)
            self.assertEqual((out1.body or {})["text"], "root-1-policy\n")
            proxy_same.target = alice_r2
            out2 = reader_same.read_ref(p_ref)
            self.assertFalse(out2.from_cache)
            self.assertEqual((out2.body or {})["text"], "root-2-policy\n")

        # S3: DirectEvidenceReader enforces identical identity binding on transport swap.
        proxy3 = _TokenlessProxy(alice)
        direct = DirectEvidenceReader(proxy3, effective_date="2026-03-15", expected_chain=["person:alice"])
        self.assertTrue(direct.read_ref(org_ref).visible)
        proxy3.target = bob
        with self.assertRaises(PermissionError):
            direct.read_ref(org_ref)

        for cls in (DirectEvidenceReader, RequestBatchReader):
            for hook in ("on_status_hook", "on_read_hook"):
                with self.subTest(reader=cls, hook=hook):
                    proxy = _TokenlessProxy(alice)
                    bound = cls(proxy, expected_chain=["person:alice"])
                    setattr(alice, hook, lambda args: setattr(proxy, "target", bob))
                    try:
                        with self.assertRaises(PermissionError):
                            bound.read_ref(org_ref)
                        self.assertFalse(bound.is_verified)
                    finally:
                        setattr(alice, hook, None)

        # Swap after the last pre-read status. The response really is Bob's,
        # so only the post-read identity check can prevent disclosure.
        for cls in (DirectEvidenceReader, RequestBatchReader):
            proxy = _TokenlessProxy(alice)
            bound = cls(proxy, expected_chain=["person:alice"])
            probes = 0

            def switch_after_confirmation(args: Dict[str, Any]) -> None:
                nonlocal probes
                probes += 1
                if probes == 2:
                    proxy.target = bob

            alice.on_status_hook = switch_after_confirmation
            before = len(bob.calls)
            try:
                with self.assertRaises(PermissionError):
                    bound.read_ref(org_ref)
                self.assertFalse(bound.is_verified)
                self.assertEqual([tool for tool, _ in bob.calls[before:]], ["read", "status"])
            finally:
                alice.on_status_hook = None

    def test_transport_swap_during_status_or_read_and_cut_status_and_atomic_update_context(self) -> None:
        """B4, S6, S8 (R4): swap during status/read fails closed; cut status rejected; update_context is atomic."""
        alice = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice", "team/alpha"))
        bob = FakeMcpClient(chain=("person:bob",), readable_vaults=("org", "person/bob"))
        alice.put_note("org", "policies/p.md", "v1\n")
        alice.put_note("team/alpha", "policies/a.md", "alpha\n")
        bob.put_note("org", "policies/p.md", "v1\n")

        class _Proxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            @property
            def session_token(self) -> Optional[str]:
                return getattr(self.target, "session_token", None)

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        # B4a: swap transport mid-status call -> PermissionError and reader left unverified.
        proxy = _Proxy(alice)
        org_ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(proxy, effective_date="2026-03-15", expected_chain=["person:alice"]) as reader:
            self.assertTrue(reader.read_ref(org_ref).visible)
            alice.on_status_hook = lambda _args: setattr(proxy, "target", bob)
            with self.assertRaises(PermissionError):
                reader.refresh_snapshot()
            alice.on_status_hook = None
            self.assertFalse(reader.is_verified)
            self.assertEqual(reader.cached_count, 0)

        # B4b: swap transport mid-read call -> PermissionError and reader left unverified.
        proxy2 = _Proxy(alice)
        with RequestBatchReader(proxy2, effective_date="2026-03-15", expected_chain=["person:alice"]) as reader2:
            alice.on_read_hook = lambda _args: setattr(proxy2, "target", bob)
            with self.assertRaises(PermissionError):
                reader2.read_ref(org_ref)
            alice.on_read_hook = None
            self.assertFalse(reader2.is_verified)

        # S8: cut status response fails verification and clears cache.
        with RequestBatchReader(alice, effective_date="2026-03-15") as reader3:
            self.assertTrue(reader3.read_ref(org_ref).visible)
            alice.next_status_cut = True
            with self.assertRaises(RuntimeError):
                reader3.refresh_snapshot()
            self.assertEqual(reader3.cached_count, 0)
            with self.assertRaises(PermissionError):
                reader3.read_ref(org_ref)
            # Clean probe recovers.
            reader3.refresh_snapshot()
            self.assertTrue(reader3.read_ref(org_ref).visible)

        # S6: rejected update_context does not partially mutate caller_scope.
        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a.md")
        with RequestBatchReader(alice, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15") as reader4:
            with self.assertRaises(ValueError):
                reader4.update_context(scope=ScopeSpec(), effective_date="invalid")
            self.assertEqual(reader4.caller_scope, ScopeSpec(vaults=("org",)))
            self.assertEqual(reader4.snapshot.scope, ScopeSpec(vaults=("org",)))
            self.assertFalse(reader4.read_ref(alpha_ref).visible)

        direct4 = DirectEvidenceReader(alice, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15")
        with self.assertRaises(ValueError):
            direct4.update_context(scope=ScopeSpec(), effective_date="invalid")
        self.assertEqual(direct4.caller_scope, ScopeSpec(vaults=("org",)))
        self.assertFalse(direct4.read_ref(alpha_ref).visible)

    def test_cross_note_supersession_checksum_mismatch_and_undated_future_superseders(self) -> None:
        """B3 & B4 (R3): cross-note checksum mismatch rejected; undated/future superseders handled cleanly."""
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )

        # B3a: Nested observation checksum mismatch against enclosing note is rejected.
        bad_obs_text = "# Bad Obs CS\n"
        bad_obs_cs = _sha256(bad_obs_text)
        client.put_note(
            "org",
            "policies/bad_obs_cs.md",
            bad_obs_text,
            lines=[_obs("org", "policies/bad_obs_cs.md", "sha256:" + "0" * 64, 2, "111111111111", valid={"from": "2026-01-01"})],
        )
        with RequestBatchReader(client, effective_date="2026-03-15") as r:
            self.assertFalse(r.read_ref(EvidenceRef(vault="org", note="policies/bad_obs_cs.md")).visible)

        # B3b: Cross-note superseder pointer carries stale checksum != fetched note B's checksum.
        note_b_text = "# Note B\n"
        note_b_cs = _sha256(note_b_text)
        stale_b_cs = "sha256:" + "a" * 64
        client.put_note(
            "org",
            "policies/note_b.md",
            note_b_text,
            lines=[_obs("org", "policies/note_b.md", note_b_cs, 2, "bbbbbbbbbbbb", category="supersedes", valid={"from": "2026-03-10"})],
        )
        note_a_text = "# Note A\n"
        note_a_cs = _sha256(note_a_text)
        client.put_note(
            "org",
            "policies/note_a.md",
            note_a_text,
            lines=[
                _obs(
                    "org",
                    "policies/note_a.md",
                    note_a_cs,
                    2,
                    "222222222222",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[{"vault": "org", "note": "policies/note_b.md", "checksum": stale_b_cs, "line_id": "bbbbbbbbbbbb"}],
                )
            ],
        )
        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa")
        mismatch_spec = DecisionCheckSpec(
            "CROSS-CS-MISMATCH",
            d_ref,
            (
                EvidenceRef(vault="org", note="policies/note_a.md", line_id="222222222222"),
                EvidenceRef(vault="org", note="policies/note_b.md", line_id="bbbbbbbbbbbb"),
            ),
            "2026-03-15",
        )
        # S5 (R4): persistent cross-note checksum mismatch converges to identical `missing_data` in BOTH readers.
        with RequestBatchReader(client, effective_date="2026-03-15") as r:
            batch_out = evaluate_decision(r, mismatch_spec, max_status_retries=1)
        direct_out = evaluate_decision(DirectEvidenceReader(client, effective_date="2026-03-15"), mismatch_spec)
        self.assertEqual(direct_out.outcome, "missing_data")
        self.assertEqual(compare_outcomes([direct_out], [batch_out]), [])

        with RequestBatchReader(client) as reader:
            with self.assertRaisesRegex(RuntimeError, "snapshot changed"):
                evaluate_decision(reader, mismatch_spec, max_status_retries=0)

        # S1 (R4): expired superseder (valid [2026-03-10, 2026-03-12)) with unresolved source is excluded on 2026-03-15.
        pe_text = "# Expired Sup\n"
        pe_cs = _sha256(pe_text)
        client.put_note(
            "org",
            "policies/pe.md",
            pe_text,
            lines=[
                _obs(
                    "org",
                    "policies/pe.md",
                    pe_cs,
                    2,
                    "888888888888",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[{"vault": "org", "note": "policies/pe.md", "checksum": pe_cs, "line_id": "999999999999"}],
                ),
                _obs(
                    "org",
                    "policies/pe.md",
                    pe_cs,
                    3,
                    "999999999999",
                    category="supersedes",
                    provenance="stated",
                    valid={"from": "2026-03-10", "to": "2026-03-12"},
                    sources=[{"target": "Missing Src", "resolved": False}],
                ),
            ],
        )
        # S2 (R4): future superseder on an open-ended contradiction does NOT suppress it on 2026-03-15.
        pc_text = "---\ntitle: PC Note\n---\n# PC\n"
        pc_cs = _sha256(pc_text)
        client.put_note(
            "org",
            "policies/pc.md",
            pc_text,
            lines=[
                _obs("org", "policies/pc.md", pc_cs, 5, "121212121212", valid={"from": "2026-01-01"}),
                _obs(
                    "org",
                    "policies/pc.md",
                    pc_cs,
                    6,
                    "343434343434",
                    category="contradiction",
                    provenance="stated",
                    valid={"from": "2026-01-01"},
                    pointers=[{"type": "contradicts", "target": "PC Note", "line_id": "121212121212", "resolved": True}],
                    superseded_by=[{"vault": "org", "note": "policies/pc.md", "checksum": pc_cs, "line_id": "565656565656"}],
                ),
                _obs(
                    "org",
                    "policies/pc.md",
                    pc_cs,
                    7,
                    "565656565656",
                    category="supersedes",
                    provenance="stated",
                    valid={"from": "2026-06-01"},  # future superseder of contradiction
                ),
            ],
        )
        # S3 (R4): undated observation with unvalidated superseder returns missing_data with empty superseded_by.
        pud_text = "# Undated Obs\n"
        pud_cs = _sha256(pud_text)
        client.put_note(
            "org",
            "policies/pud.md",
            pud_text,
            lines=[
                _obs(
                    "org",
                    "policies/pud.md",
                    pud_cs,
                    2,
                    "787878787878",
                    valid=None,
                    superseded_by=[{"vault": "org", "note": "policies/note_b.md", "checksum": stale_b_cs, "line_id": "bbbbbbbbbbbb"}],
                )
            ],
        )
        extra_specs = [
            DecisionCheckSpec("EXPIRED-SUP", d_ref, (EvidenceRef(vault="org", note="policies/pe.md", line_id="888888888888"),), "2026-03-15"),
            DecisionCheckSpec("FUTURE-CONTRA-SUP", d_ref, (EvidenceRef(vault="org", note="policies/pc.md", line_id="121212121212"),), "2026-03-15"),
            DecisionCheckSpec("UNDATED-NO-LEAK", d_ref, (EvidenceRef(vault="org", note="policies/pud.md", line_id="787878787878"),), "2026-03-15"),
        ]
        ex_sep = evaluate_separate(client, extra_specs, effective_date="2026-03-15")
        ex_bat, _ = evaluate_batch(client, extra_specs, effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(ex_sep, ex_bat), [])
        self.assertEqual((ex_bat[0].outcome, ex_bat[0].reasons), ("negative", ("evidence_expired",)))
        self.assertEqual(ex_bat[0].superseded_by, ())
        self.assertEqual((ex_bat[1].outcome, ex_bat[1].reasons), ("negative", ("evidence_contradicted",)))
        self.assertEqual((ex_bat[2].outcome, ex_bat[2].superseded_by), ("missing_data", ()))

        # B4a: Undated superseder -> missing_data/none (NOT negative/high).
        pu_text = "# Undated Sup\n"
        pu_cs = _sha256(pu_text)
        client.put_note(
            "org",
            "policies/pu.md",
            pu_text,
            lines=[
                _obs(
                    "org",
                    "policies/pu.md",
                    pu_cs,
                    2,
                    "333333333333",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[{"vault": "org", "note": "policies/pu.md", "checksum": pu_cs, "line_id": "444444444444"}],
                ),
                _obs(
                    "org",
                    "policies/pu.md",
                    pu_cs,
                    3,
                    "444444444444",
                    category="supersedes",
                    provenance="stated",
                    valid=None,  # undated superseder
                ),
            ],
        )
        # B4b: Active stated superseder + future hunch/unresolved superseder -> only active applies on 2026-03-15!
        pf_text = "# Future Sup\n"
        pf_cs = _sha256(pf_text)
        client.put_note(
            "org",
            "policies/pf.md",
            pf_text,
            lines=[
                _obs(
                    "org",
                    "policies/pf.md",
                    pf_cs,
                    2,
                    "555555555555",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[
                        {"vault": "org", "note": "policies/pf.md", "checksum": pf_cs, "line_id": "666666666666"},
                        {"vault": "org", "note": "policies/pf.md", "checksum": pf_cs, "line_id": "777777777777"},
                    ],
                ),
                _obs(
                    "org",
                    "policies/pf.md",
                    pf_cs,
                    3,
                    "666666666666",
                    category="supersedes",
                    provenance="stated",
                    valid={"from": "2026-03-10"},
                ),
                _obs(
                    "org",
                    "policies/pf.md",
                    pf_cs,
                    4,
                    "777777777777",
                    category="supersedes",
                    provenance="hunch",
                    valid={"from": "2026-06-01"},  # future replacement
                    sources=[{"target": "Future Source", "resolved": False}],
                ),
            ],
        )
        specs = [
            DecisionCheckSpec("UNDATED-SUP", d_ref, (EvidenceRef(vault="org", note="policies/pu.md", line_id="333333333333"),), "2026-03-15"),
            DecisionCheckSpec("FUTURE-SUP", d_ref, (EvidenceRef(vault="org", note="policies/pf.md", line_id="555555555555"),), "2026-03-15"),
        ]
        sep = evaluate_separate(client, specs, effective_date="2026-03-15")
        bat, _ = evaluate_batch(client, specs, effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(sep, bat), [])
        self.assertEqual((bat[0].outcome, bat[0].confidence), ("missing_data", "none"))
        self.assertEqual((bat[1].outcome, bat[1].confidence), ("negative", "high"))
        self.assertEqual([s["line_id"] for s in bat[1].superseded_by], ["666666666666"])

    def test_excluded_truncated_uniformity_incomplete_drift_repeated_scope_and_write_scope(self) -> None:
        """S1, S2, S4, S5, S6, N3 (R3): excluded truncated uniformity, incomplete drift, batch scope, optional lines, write scope."""
        client = FakeMcpClient()
        # S1: Truncated note in excluded team/alpha must return uniform "unavailable", NOT "incomplete".
        client.put_note("team/alpha", "policies/big_secret.md", "alpha secret\n", truncated=True)
        with RequestBatchReader(client, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15") as reader:
            trunc_excl = reader.read_ref(EvidenceRef(vault=None, note="policies/big_secret.md"))
            nonexist = reader.read_ref(EvidenceRef(vault=None, note="policies/never_existed.md"))
            self.assertEqual(trunc_excl, nonexist)
            self.assertEqual(trunc_excl.reason, "unavailable")

        # S2: Incomplete (truncated) live response with new checksum invalidates stale V1 cache without caching V2.
        client.put_note("org", "policies/p.md", "v1\n")
        full_ref = EvidenceRef(vault="org", note="policies/p.md")
        trunc_ref = EvidenceRef(vault="org", note="policies/p.md", max_lines=1)
        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            self.assertEqual((reader.read_ref(full_ref).body or {})["text"], "v1\n")
            client.put_note("org", "policies/p.md", "v2\n", truncated=True)
            t_out = reader.read_ref(trunc_ref)
            self.assertFalse(t_out.visible)
            self.assertEqual(t_out.reason, "incomplete")
            self.assertEqual(reader.cached_count, 0)
            client.put_note("org", "policies/p.md", "v2\n", truncated=False)
            r_after = reader.read_ref(full_ref)
            self.assertFalse(r_after.from_cache)
            self.assertEqual((r_after.body or {})["text"], "v2\n")

        # S4: Repeated identical per-spec scope overrides preserve O(U) bound in evaluate_batch().
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note("org", "decisions/d.md", d_text, lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})])
        shared_text = "# Shared\n"
        shared_cs = _sha256(shared_text)
        client.put_note("org", "sources/shared.md", shared_text)
        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa")
        s_ref = EvidenceRef(vault="org", note="sources/shared.md")
        narrow_specs = [
            DecisionCheckSpec(f"D-{i:02d}", d_ref, (s_ref,), "2026-03-15", scope=ScopeSpec(vaults=("org",)))
            for i in range(10)
        ]
        _, batch_stats = evaluate_batch(client, narrow_specs, effective_date="2026-03-15")
        self.assertEqual(batch_stats.cache_misses, 2)
        self.assertEqual(batch_stats.cache_hits, 18)

        # S5: Valid observation location omitting optional `lines` does not crash.
        no_lines_text = "# NoLines\n"
        no_lines_cs = _sha256(no_lines_text)
        obs_no_lines = _obs("org", "policies/nolines.md", no_lines_cs, 2, "cccccccccccc", valid={"from": "2026-01-01"})
        del obs_no_lines["loc"]["lines"]
        client.put_note("org", "policies/nolines.md", no_lines_text, lines=[obs_no_lines])
        out_nl = evaluate_decision(
            DirectEvidenceReader(client, effective_date="2026-03-15"),
            DecisionCheckSpec("NO-LINES", d_ref, (EvidenceRef(vault="org", note="policies/nolines.md", line_id="cccccccccccc"),), "2026-03-15"),
        )
        self.assertEqual(out_nl.outcome, "supported")

        # N3: Contract-valid unqualified read with cross-vault superseder passes mcp.check before sanitization.
        uq_text = "# Unqual\n- [decision] ok\n"
        uq_cs = _sha256(uq_text)
        alpha_sup = {
            "vault": "team/alpha",
            "note": "policies/override.md",
            "checksum": "sha256:" + "d" * 64,
            "line_id": "999999999999",
        }
        client.put_note(
            "org",
            "policies/unqual.md",
            uq_text,
            lines=[_obs("org", "policies/unqual.md", uq_cs, 2, "dddddddddddd", valid={"from": "2026-01-01"}, superseded_by=[alpha_sup])],
            superseded=[{"line": 2, "by": [alpha_sup]}],
        )
        client.notes[("org", "policies/unqual.md")]["vaults"] = ["org", "team/alpha"]
        uq_args = {"note": "policies/unqual.md", "verbosity": "detailed", "max_lines": 400}
        ok_uq, raw_uq, _ = client.call("read", uq_args)
        self.assertEqual(mcp.check("read", uq_args, ok_uq, raw_uq), [])
        with RequestBatchReader(client, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15") as reader:
            clean_uq = reader.read_ref(EvidenceRef(vault=None, note="policies/unqual.md"))
            self.assertTrue(clean_uq.visible)
            self.assertNotIn("team/alpha", json.dumps(clean_uq.body))

    def test_checksum_drift_mid_decision_retries_without_mixed_checksums(self) -> None:
        """B1 (R2): same-count edit causing checksum drift mid-decision triggers retry."""
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )
        p_v1 = "# Heading V1\n- [decision] A\n- [decision] B\n"
        p_v1_cs = _sha256(p_v1)
        p_v2 = "# Heading V2\n- [decision] A\n- [decision] B\n"
        p_v2_cs = _sha256(p_v2)

        def put_pool(text: str, cs: str) -> None:
            client.put_note(
                "org",
                "policies/pool.md",
                text,
                lines=[
                    _obs("org", "policies/pool.md", cs, 2, "111111111111", valid={"from": "2026-01-01"}),
                    _obs("org", "policies/pool.md", cs, 3, "222222222222", valid={"from": "2026-01-01"}),
                ],
            )

        put_pool(p_v1, p_v1_cs)
        swapped = {"done": False}

        def swap_between_reads(args: Dict[str, Any]) -> None:
            if not swapped["done"] and args.get("note") == "policies/pool.md" and args.get("max_lines") == 401:
                swapped["done"] = True
                # Same-count edit (client.vault_lines unchanged!), checksum changes p_v1_cs -> p_v2_cs.
                put_pool(p_v2, p_v2_cs)

        spec = DecisionCheckSpec(
            "DRIFT-RETRY",
            EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa"),
            (
                EvidenceRef(vault="org", note="policies/pool.md", line_id="111111111111", max_lines=400),
                EvidenceRef(vault="org", note="policies/pool.md", line_id="222222222222", max_lines=401),
            ),
            "2026-03-15",
        )
        for mode in ("snapshot", "status"):
            put_pool(p_v1, p_v1_cs)
            swapped["done"] = False
            client.on_read_hook = swap_between_reads
            with RequestBatchReader(client, effective_date="2026-03-15", verify_revision=mode) as reader:
                out = evaluate_decision(reader, spec)
            client.on_read_hook = None
            pool_cites = [c for c in out.citations if c["note"] == "policies/pool.md"]
            self.assertEqual(len(pool_cites), 2, msg=mode)
            self.assertEqual({c["checksum"] for c in pool_cites}, {p_v2_cs}, msg=mode)

        missing = EvidenceRef(vault="org", note="missing.md")
        incomplete = replace(spec, evidence_refs=(*spec.evidence_refs, missing))
        for token in (client.session_token, None):
            client.session_token = token
            for mode in ("snapshot", "status"):
                for retries in (0, 1):
                    with self.subTest(token=token, mode=mode, retries=retries):
                        put_pool(p_v1, p_v1_cs)
                        swapped["done"] = False
                        client.on_read_hook = swap_between_reads
                        with RequestBatchReader(client, verify_revision=mode) as reader:
                            if not retries:
                                with self.assertRaisesRegex(RuntimeError, "snapshot changed"):
                                    evaluate_decision(reader, incomplete, max_status_retries=0)
                            else:
                                out = evaluate_decision(reader, incomplete, max_status_retries=1)
                                self.assertEqual(out.outcome, "missing_data")
                                self.assertEqual({c["checksum"] for c in out.citations
                                                  if c["note"] == "policies/pool.md"}, {p_v2_cs})

        put_pool(p_v1, p_v1_cs)
        swapped["done"] = False
        with self.assertRaisesRegex(RuntimeError, "snapshot changed"):
            evaluate_decision(DirectEvidenceReader(client), incomplete)

    def test_reauth_after_identity_switch_clears_cache(self) -> None:
        """Read-only batch reader rejects reads after transport swap to Bob."""
        alice = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice"))
        bob = FakeMcpClient(chain=("person:bob",), readable_vaults=("org", "person/bob"))
        alice.put_note("org", "policies/p.md", "v1\n")
        bob.put_note("org", "policies/p.md", "v1\n")

        class _Proxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            @property
            def session_token(self) -> Optional[str]:
                return getattr(self.target, "session_token", None)

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        proxy = _Proxy(alice)
        ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(proxy, effective_date="2026-03-15", expected_chain=["person:alice"]) as reader:
            self.assertTrue(reader.read_ref(ref).visible)
            proxy.target = bob
            with self.assertRaises(PermissionError):
                reader.read_ref(ref)
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.is_verified)

    def test_temporary_spec_scope_cannot_widen_or_escape_to_direct_reads(self) -> None:
        """B3 (R2): spec.scope cannot widen caller_scope and never escapes to subsequent read_ref."""
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "111111111111", valid={"from": "2026-01-01"})],
        )
        a_text = "# A\n- [rule] alpha\n"
        a_cs = _sha256(a_text)
        client.put_note(
            "team/alpha",
            "policies/a.md",
            a_text,
            lines=[_obs("team/alpha", "policies/a.md", a_cs, 2, "222222222222", valid={"from": "2026-01-01"})],
        )
        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a.md", line_id="222222222222")
        widening_spec = DecisionCheckSpec(
            "TRY-WIDEN",
            EvidenceRef(vault="org", note="decisions/d.md", line_id="111111111111"),
            (alpha_ref,),
            "2026-03-15",
            scope=ScopeSpec(),  # attempts to widen beyond caller's org-only scope
        )
        with RequestBatchReader(
            client, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15"
        ) as reader:
            out = evaluate_decision(reader, widening_spec)
            self.assertEqual(out.outcome, "missing_data")
            self.assertEqual(reader.snapshot.scope, ScopeSpec(vaults=("org",)))
            self.assertFalse(reader.read_ref(alpha_ref).visible)

        # Narrowing per-spec scope must also restore caller_scope after evaluate_decision.
        narrowing_spec = DecisionCheckSpec(
            "NARROW-TEMP",
            EvidenceRef(vault="org", note="decisions/d.md", line_id="111111111111"),
            (alpha_ref,),
            "2026-03-15",
            scope=ScopeSpec(vaults=("org",)),
        )
        with RequestBatchReader(client, scope=ScopeSpec(), effective_date="2026-03-15") as reader:
            out = evaluate_decision(reader, narrowing_spec)
            self.assertEqual(out.outcome, "missing_data")
            self.assertEqual(reader.snapshot.scope, ScopeSpec())
            self.assertTrue(reader.read_ref(alpha_ref).visible)

    def test_standalone_read_ref_enforces_status_freshness_and_token_to_none_transition(self) -> None:
        """B4 (R2): standalone read_ref in status mode detects revocation; token->None invalidates."""
        client = FakeMcpClient()
        client.put_note("team/alpha", "policies/a.md", "alpha secret\n")
        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a.md")

        with RequestBatchReader(client, effective_date="2026-03-15", verify_revision="status") as reader:
            r1 = reader.read_ref(alpha_ref)
            self.assertTrue(r1.visible and not r1.from_cache)
            # Revoke team/alpha with unchanged session_token -> standalone read_ref must detect it!
            client.readable_vaults = ["org", "person/alice"]
            r2 = reader.read_ref(alpha_ref)
            self.assertFalse(r2.visible)
            self.assertEqual(reader.cached_count, 0)

            client.readable_vaults.append("team/alpha")
            self.assertTrue(reader.read_ref(alpha_ref).visible)
            client.readable_vaults.remove("team/alpha")
            self.assertFalse(reader.read_ref(alpha_ref, probe_status=False).visible)
            self.assertEqual(reader.cached_count, 0)

        # Token-bearing -> tokenless transport replacement must also invalidate.
        tokened = FakeMcpClient()
        tokened.put_note("org", "policies/p.md", "from-tokened\n")
        tokenless = FakeMcpClient()
        tokenless.session_token = None  # type: ignore[assignment]
        tokenless.put_note("org", "policies/p.md", "from-tokenless\n")

        class _Proxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            @property
            def session_token(self) -> Optional[str]:
                return getattr(self.target, "session_token", None)

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        proxy = _Proxy(tokened)
        ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(proxy, effective_date="2026-03-15") as reader:
            self.assertEqual((reader.read_ref(ref).body or {})["text"], "from-tokened\n")
            proxy.target = tokenless
            r_after = reader.read_ref(ref)
            self.assertFalse(r_after.from_cache)
            self.assertEqual((r_after.body or {})["text"], "from-tokenless\n")

    def test_scope_sanitization_code_cited_by_and_unqualified_unavailable_uniformity(self) -> None:
        """S3 & S4 (R2): code cited_by stripped when notes excluded; mismatched obs loc rejected; uniform unavailable."""
        client = FakeMcpClient()
        client.put_note("team/alpha", "policies/secret.md", "alpha secret\n")
        client.code_files[("github.com/example/ferry", "src/pool.rs", "2026-03-15")] = {
            "loc": {"repo": "github.com/example/ferry", "path": "src/pool.rs", "commit": "a" * 40},
            "text": "const POOL: usize = 8;\n",
            "truncated": False,
            "cited_by": [
                {"vault": "org", "note": "private.md", "checksum": "sha256:" + "e" * 64}
            ],
            "vaults": ["org"],
        }
        # S3a: ScopeSpec(kinds=("code",)) must strip cited_by and vaults from code responses.
        code_ref = EvidenceRef(kind="code", repo="github.com/example/ferry", path="src/pool.rs")
        with RequestBatchReader(
            client,
            scope=ScopeSpec(kinds=("code",), repos=("github.com/example/ferry",)),
            effective_date="2026-03-15",
        ) as reader:
            r1 = reader.read_ref(code_ref)
            r2 = reader.read_ref(code_ref)
            self.assertTrue(r1.visible and r2.from_cache)
            self.assertEqual((r1.body or {}).get("cited_by"), [])
            self.assertEqual((r2.body or {}).get("cited_by"), [])
            self.assertNotIn("private.md", json.dumps(r1.body))

        # S3b: Mismatched lines[*].loc.vault must be rejected as incomplete.
        bad_text = "# Bad\n"
        bad_cs = _sha256(bad_text)
        client.put_note(
            "org",
            "policies/bad.md",
            bad_text,
            lines=[_obs("team/alpha", "policies/bad.md", bad_cs, 2, "111111111111", valid={"from": "2026-01-01"})],
        )
        with RequestBatchReader(client, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15") as reader:
            bad_out = reader.read_ref(EvidenceRef(vault="org", note="policies/bad.md"))
            self.assertFalse(bad_out.visible)
            self.assertEqual(bad_out.reason, "incomplete")

            # S4: Unqualified read of excluded alpha note must match nonexistent note's reason.
            excluded_out = reader.read_ref(EvidenceRef(vault=None, note="policies/secret.md"))
            nonexistent_out = reader.read_ref(EvidenceRef(vault=None, note="policies/does-not-exist.md"))
            self.assertEqual(excluded_out, nonexistent_out)
            self.assertEqual(excluded_out.reason, "unavailable")

    def test_superseding_observation_provenance_and_source_completeness(self) -> None:
        """S5 (R2): superseding observation contributes provenance and source resolution."""
        client = FakeMcpClient()
        d_text = "# D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )
        # Case A: #stated policy superseded by #hunch replacement -> negative / low.
        pa_text = "# PA\n"
        pa_cs = _sha256(pa_text)
        client.put_note(
            "org",
            "policies/pa.md",
            pa_text,
            lines=[
                _obs(
                    "org",
                    "policies/pa.md",
                    pa_cs,
                    2,
                    "111111111111",
                    provenance="stated",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[{"vault": "org", "note": "policies/pa.md", "checksum": pa_cs, "line_id": "222222222222"}],
                ),
                _obs(
                    "org",
                    "policies/pa.md",
                    pa_cs,
                    3,
                    "222222222222",
                    category="supersedes",
                    provenance="hunch",
                    valid={"from": "2026-03-10"},
                ),
            ],
        )
        # Case B: #stated policy superseded by line with unresolved source -> missing_data / none.
        pb_text = "# PB\n"
        pb_cs = _sha256(pb_text)
        client.put_note(
            "org",
            "policies/pb.md",
            pb_text,
            lines=[
                _obs(
                    "org",
                    "policies/pb.md",
                    pb_cs,
                    2,
                    "333333333333",
                    provenance="stated",
                    valid={"from": "2026-01-01", "to": "2026-03-10"},
                    superseded_by=[{"vault": "org", "note": "policies/pb.md", "checksum": pb_cs, "line_id": "444444444444"}],
                ),
                _obs(
                    "org",
                    "policies/pb.md",
                    pb_cs,
                    3,
                    "444444444444",
                    category="supersedes",
                    provenance="stated",
                    valid={"from": "2026-03-10"},
                    sources=[{"target": "Missing Evidence", "resolved": False}],
                ),
            ],
        )
        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa")
        specs = [
            DecisionCheckSpec("SUP-HUNCH", d_ref, (EvidenceRef(vault="org", note="policies/pa.md", line_id="111111111111"),), "2026-03-15"),
            DecisionCheckSpec("SUP-UNRES", d_ref, (EvidenceRef(vault="org", note="policies/pb.md", line_id="333333333333"),), "2026-03-15"),
        ]
        sep = evaluate_separate(client, specs, effective_date="2026-03-15")
        bat, _ = evaluate_batch(client, specs, effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(sep, bat), [])
        self.assertEqual((bat[0].outcome, bat[0].confidence), ("negative", "low"))
        self.assertEqual((bat[1].outcome, bat[1].confidence), ("missing_data", "none"))

    def test_isolated_subprocess_env_sets_temporary_home_and_xdg_dirs(self) -> None:
        """S10 (R2): isolated_subprocess_env overrides HOME and XDG directories."""
        with tempfile.TemporaryDirectory(prefix="exo-iso-home-") as tmp:
            home = Path(tmp) / "home"
            env = isolated_subprocess_env(home)
            self.assertEqual(env["HOME"], str(home))
            self.assertTrue(env["XDG_CONFIG_HOME"].startswith(str(home)))
            self.assertTrue(env["XDG_CACHE_HOME"].startswith(str(home)))
            self.assertTrue(env["XDG_DATA_HOME"].startswith(str(home)))
            self.assertTrue(env["XDG_STATE_HOME"].startswith(str(home)))
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertTrue(Path(env["XDG_CONFIG_HOME"]).is_dir())

    def test_failed_identity_or_status_verification_blocks_reads_until_reauth(self) -> None:
        """B1: failed expected_chain or failed status probe clears cache and blocks reads."""
        alice = FakeMcpClient(chain=("person:alice",), readable_vaults=("org", "person/alice", "team/alpha"))
        bob = FakeMcpClient(chain=("person:bob",), readable_vaults=("org", "person/bob"))
        alice.put_note("org", "sources/s.md", "org data\n")
        alice.put_note("team/alpha", "policies/a.md", "alpha secret\n")
        bob.put_note("org", "sources/s.md", "org data\n")
        org_ref = EvidenceRef(vault="org", note="sources/s.md")
        alpha_ref = EvidenceRef(vault="team/alpha", note="policies/a.md")

        class _Proxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            @property
            def session_token(self) -> str:
                return self.target.session_token

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        proxy = _Proxy(alice)
        with RequestBatchReader(proxy, effective_date="2026-03-15", expected_chain=["person:alice"]) as reader:
            self.assertTrue(reader.read_ref(alpha_ref).visible)
            self.assertEqual(reader.cached_count, 1)

            # Status failure clears cache and prohibits subsequent reads.
            alice.next_status_error = True
            with self.assertRaises(RuntimeError):
                reader.refresh_snapshot()
            self.assertEqual(reader.cached_count, 0)
            with self.assertRaises(PermissionError):
                reader.read_ref(alpha_ref)

            # Recover with successful Alice reauthentication.
            reader.refresh_snapshot()
            self.assertTrue(reader.read_ref(org_ref).visible)

            # Switch transport to Bob -> expected_chain mismatch raises and blocks reads.
            proxy.target = bob
            with self.assertRaises(PermissionError):
                reader.refresh_snapshot()
            self.assertEqual(reader.cached_count, 0)
            with self.assertRaises(PermissionError):
                reader.read_ref(org_ref)

            # Switch back to Alice -> refresh_snapshot re-verifies and allows reads again.
            proxy.target = alice
            reader.refresh_snapshot()
            self.assertTrue(reader.read_ref(org_ref).visible)

    def test_explicit_scope_and_revision_updates_persist_across_evaluate_decision(self) -> None:
        """B2: update_context(scope/revision) is not undone by spec.scope=None."""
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
        spec = DecisionCheckSpec(
            decision_id="D-009",
            decision_ref=EvidenceRef(vault="org", note="decisions/d1.md", line_id="111111111111"),
            evidence_refs=(EvidenceRef(vault="team/alpha", note="policies/a.md", line_id="222222222222"),),
            effective_date="2026-03-15",
            scope=None,
            revision=None,
        )
        with RequestBatchReader(client, effective_date="2026-03-15", revision="r1") as reader:
            reader.update_context(scope=ScopeSpec(vaults=("org",)), revision="r2")
            out = evaluate_decision(reader, spec)
            self.assertEqual(out.outcome, "missing_data")
            self.assertEqual(reader.snapshot.scope, ScopeSpec(vaults=("org",)))
            self.assertEqual(reader.snapshot.revision.caller_revision, "r2")

    def test_out_of_scope_nested_metadata_stripped_from_direct_read_and_cache(self) -> None:
        """B3: direct read_ref strips out-of-scope superseded/superseded_by before return & cache."""
        client = FakeMcpClient()
        text = "# Policy\n- [decision] rule\n"
        cs = _sha256(text)
        out_of_scope_loc = {
            "vault": "team/alpha",
            "note": "policies/secret-override.md",
            "checksum": "sha256:" + "d" * 64,
            "line_id": "999999999999",
        }
        client.put_note(
            "org",
            "policies/p.md",
            text,
            lines=[
                _obs(
                    "org",
                    "policies/p.md",
                    cs,
                    2,
                    "111111111111",
                    valid={"from": "2026-01-01"},
                    superseded_by=[out_of_scope_loc],
                )
            ],
            superseded=[{"line": 2, "by": [out_of_scope_loc]}],
        )
        ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(client, scope=ScopeSpec(vaults=("org",)), effective_date="2026-03-15") as reader:
            first = reader.read_ref(ref)
            second = reader.read_ref(ref)
            self.assertTrue(first.visible and not first.from_cache)
            self.assertTrue(second.visible and second.from_cache)
            self.assertNotIn("team/alpha", json.dumps(first.body))
            self.assertNotIn("team/alpha", json.dumps(second.body))
            self.assertNotIn("superseded", first.body or {})
            self.assertNotIn("superseded_by", (first.body or {})["lines"][0])

    def test_status_mode_retries_on_mid_decision_write(self) -> None:
        """B4: a write landing mid-decision after pre-check invalidates and retries cleanly."""
        client = FakeMcpClient()
        d1_text = "# D1\n- [decision] d1\n"
        d1_cs = _sha256(d1_text)
        d2_text = "# D2\n- [decision] d2\n"
        d2_cs = _sha256(d2_text)
        p_v1 = "# Pool\n- [decision] 8 pairs\n"
        p_v1_cs = _sha256(p_v1)
        p_v2 = "# Pool\n- [decision] 8 pairs\n- [supersedes] 16 pairs\n"
        p_v2_cs = _sha256(p_v2)

        client.put_note("org", "decisions/d1.md", d1_text, lines=[_obs("org", "decisions/d1.md", d1_cs, 2, "111111111111", valid={"from": "2026-01-01"})])
        client.put_note("org", "decisions/d2.md", d2_text, lines=[_obs("org", "decisions/d2.md", d2_cs, 2, "222222222222", valid={"from": "2026-01-01"})])
        client.put_note("org", "policies/pool.md", p_v1, lines=[_obs("org", "policies/pool.md", p_v1_cs, 2, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})])

        pool_ref = EvidenceRef(vault="org", note="policies/pool.md", line_id="aaaaaaaaaaaa")
        spec1 = DecisionCheckSpec("D-1", EvidenceRef(vault="org", note="decisions/d1.md", line_id="111111111111"), (pool_ref,), "2026-03-15")
        spec2 = DecisionCheckSpec("D-2", EvidenceRef(vault="org", note="decisions/d2.md", line_id="222222222222"), (pool_ref,), "2026-03-15")

        injected = {"done": False}

        def inject_mid_decision_write(args: Dict[str, Any]) -> None:
            if not injected["done"] and args.get("note") == "decisions/d2.md":
                injected["done"] = True
                client.vault_lines += 1
                client.put_note(
                    "org",
                    "policies/pool.md",
                    p_v2,
                    lines=[
                        _obs(
                            "org",
                            "policies/pool.md",
                            p_v2_cs,
                            2,
                            "aaaaaaaaaaaa",
                            valid={"from": "2026-01-01", "to": "2026-03-10"},
                            superseded_by=[
                                {
                                    "vault": "org",
                                    "note": "policies/pool.md",
                                    "checksum": p_v2_cs,
                                    "line_id": "bbbbbbbbbbbb",
                                }
                            ],
                        ),
                        _obs(
                            "org",
                            "policies/pool.md",
                            p_v2_cs,
                            3,
                            "bbbbbbbbbbbb",
                            category="supersedes",
                            provenance="stated",
                            valid={"from": "2026-03-10"},
                        ),
                    ],
                )

        with RequestBatchReader(client, effective_date="2026-03-15", verify_revision="status") as reader:
            out1 = evaluate_decision(reader, spec1)
            self.assertEqual(out1.outcome, "supported")
            client.on_read_hook = inject_mid_decision_write
            out2 = evaluate_decision(reader, spec2)
            client.on_read_hook = None
            self.assertEqual(out2.outcome, "negative")
            self.assertIn("evidence_superseded", out2.reasons)
            self.assertEqual(reader.stats.invalidations_by_reason["revision"], 1)

    def test_reconnect_with_identical_fingerprints_invalidates_via_session_token(self) -> None:
        """S1: reconnecting to a second Alice session with identical counts invalidates cache."""
        root1 = FakeMcpClient()
        root2 = FakeMcpClient()
        root1.put_note("org", "policies/p.md", "root-1-policy\n")
        root2.put_note("org", "policies/p.md", "root-2-policy\n")

        class _Proxy:
            def __init__(self, target: Any) -> None:
                self.target = target

            @property
            def session_token(self) -> str:
                return self.target.session_token

            def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
                return self.target.call(tool, args)

        proxy = _Proxy(root1)
        ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(proxy, effective_date="2026-03-15") as reader:
            r1 = reader.read_ref(ref)
            self.assertEqual((r1.body or {})["text"], "root-1-policy\n")
            proxy.target = root2
            r2 = reader.read_ref(ref)
            self.assertFalse(r2.from_cache)
            self.assertEqual((r2.body or {})["text"], "root-2-policy\n")
            self.assertGreaterEqual(reader.stats.invalidations_by_reason["identity"], 1)

    def test_explicit_invalidate_drops_cache_for_external_writes(self) -> None:
        """Read-only reader exposes invalidate() for callers performing external writes."""
        client = FakeMcpClient()
        client.put_note("org", "policies/p.md", "v1\n")
        ref = EvidenceRef(vault="org", note="policies/p.md")
        with RequestBatchReader(client, effective_date="2026-03-15") as reader:
            self.assertTrue(reader.read_ref(ref).visible)
            self.assertEqual(reader.cached_count, 1)
            reader.invalidate(reason="revision")
            self.assertEqual(reader.cached_count, 0)
            self.assertFalse(reader.read_ref(ref).from_cache)

    def test_undated_superseded_and_contradiction_provenance_and_target_matching(self) -> None:
        """S3, S4, S5: undated superseded -> missing_data; contradiction validates provenance/sources/target."""
        client = FakeMcpClient()
        d_text = "---\ntitle: Decision D\n---\n# Decision D\n- [decision] ok\n"
        d_cs = _sha256(d_text)
        client.put_note(
            "org",
            "decisions/d.md",
            d_text,
            lines=[_obs("org", "decisions/d.md", d_cs, 5, "aaaaaaaaaaaa", valid={"from": "2026-01-01"})],
        )

        # S3: Undated observation with superseded_by -> missing_data (not negative).
        s3_text = "---\ntitle: S3 Note\n---\n# S3\n"
        s3_cs = _sha256(s3_text)
        client.put_note(
            "org",
            "policies/s3.md",
            s3_text,
            lines=[
                _obs(
                    "org",
                    "policies/s3.md",
                    s3_cs,
                    5,
                    "111111111111",
                    valid=None,
                    superseded_by=[{"vault": "org", "note": "policies/s3.md", "checksum": s3_cs, "line_id": "222222222222"}],
                )
            ],
        )

        # S4a: #hunch contradiction -> negative / low (NOT high).
        s4a_text = "---\ntitle: S4A Note\n---\n# S4A\n"
        s4a_cs = _sha256(s4a_text)
        client.put_note(
            "org",
            "policies/s4a.md",
            s4a_text,
            lines=[
                _obs("org", "policies/s4a.md", s4a_cs, 5, "333333333333", provenance="stated", valid={"from": "2026-01-01"}),
                _obs(
                    "org",
                    "policies/s4a.md",
                    s4a_cs,
                    6,
                    "444444444444",
                    category="contradiction",
                    provenance="hunch",
                    valid={"from": "2026-01-01"},
                    pointers=[{"type": "contradicts", "target": "S4A Note", "line_id": "333333333333", "resolved": True}],
                ),
            ],
        )

        # S4b: Contradiction with unresolved source -> missing_data / none.
        s4b_text = "---\ntitle: S4B Note\n---\n# S4B\n"
        s4b_cs = _sha256(s4b_text)
        client.put_note(
            "org",
            "policies/s4b.md",
            s4b_text,
            lines=[
                _obs("org", "policies/s4b.md", s4b_cs, 5, "555555555555", provenance="stated", valid={"from": "2026-01-01"}),
                _obs(
                    "org",
                    "policies/s4b.md",
                    s4b_cs,
                    6,
                    "666666666666",
                    category="contradiction",
                    provenance="stated",
                    valid={"from": "2026-01-01"},
                    sources=[{"target": "Missing Evidence", "resolved": False}],
                    pointers=[{"type": "contradicts", "target": "S4B Note", "line_id": "555555555555", "resolved": True}],
                ),
            ],
        )

        # S4c + S5: Undated contradiction AND contradiction targeting a different note with same line_id -> ignored.
        s5_text = "---\ntitle: S5 Note\n---\n# S5\n"
        s5_cs = _sha256(s5_text)
        client.put_note(
            "org",
            "policies/s5.md",
            s5_text,
            lines=[
                _obs("org", "policies/s5.md", s5_cs, 5, "777777777777", provenance="stated", valid={"from": "2026-01-01"}),
                _obs(
                    "org",
                    "policies/s5.md",
                    s5_cs,
                    6,
                    "888888888888",
                    category="contradiction",
                    provenance="stated",
                    valid=None,  # undated
                    pointers=[{"type": "contradicts", "target": "S5 Note", "line_id": "777777777777", "resolved": True}],
                ),
                _obs(
                    "org",
                    "policies/s5.md",
                    s5_cs,
                    7,
                    "999999999999",
                    category="contradiction",
                    provenance="stated",
                    valid={"from": "2026-01-01"},
                    pointers=[{"type": "contradicts", "target": "Different Note", "line_id": "777777777777", "resolved": True}],
                ),
            ],
        )

        d_ref = EvidenceRef(vault="org", note="decisions/d.md", line_id="aaaaaaaaaaaa")
        specs = [
            DecisionCheckSpec("S3", d_ref, (EvidenceRef(vault="org", note="policies/s3.md", line_id="111111111111"),), "2026-03-15"),
            DecisionCheckSpec("S4A", d_ref, (EvidenceRef(vault="org", note="policies/s4a.md", line_id="333333333333"),), "2026-03-15"),
            DecisionCheckSpec("S4B", d_ref, (EvidenceRef(vault="org", note="policies/s4b.md", line_id="555555555555"),), "2026-03-15"),
            DecisionCheckSpec("S5", d_ref, (EvidenceRef(vault="org", note="policies/s5.md", line_id="777777777777"),), "2026-03-15"),
        ]
        sep = evaluate_separate(client, specs, effective_date="2026-03-15")
        bat, _ = evaluate_batch(client, specs, effective_date="2026-03-15")
        self.assertEqual(compare_outcomes(sep, bat), [])
        by_id = {o.decision_id: o for o in bat}
        self.assertEqual((by_id["S3"].outcome, by_id["S3"].confidence), ("missing_data", "none"))
        self.assertEqual((by_id["S4A"].outcome, by_id["S4A"].confidence), ("negative", "low"))
        self.assertEqual((by_id["S4B"].outcome, by_id["S4B"].confidence), ("missing_data", "none"))
        self.assertEqual((by_id["S5"].outcome, by_id["S5"].confidence), ("supported", "high"))

    def test_cli_preserves_existing_out_file_on_failure(self) -> None:
        """S9: run.py must not delete an existing --out file when verification fails."""
        with tempfile.TemporaryDirectory(prefix="exo-shared-out-") as tmp:
            out_path = Path(tmp) / "report.json"
            out_path.write_text('{"previous": true}\n', encoding="utf-8")
            done = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "run.py"),
                    "--binary",
                    str(Path(tmp) / "nonexistent-exograph"),
                    "--out",
                    str(out_path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(done.returncode, 0)
            self.assertTrue(out_path.is_file())
            self.assertEqual(out_path.read_text(encoding="utf-8"), '{"previous": true}\n')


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

    def test_temporal_oracle_with_live_sessions(self) -> None:
        from eval.shared_evidence_cost.fixture import READER_ALPHA, READER_BETA, build_fixture
        from eval.shared_evidence_cost.run import _assert_matches_oracle

        with tempfile.TemporaryDirectory() as tmp:
            fx = build_fixture(Path(tmp) / "root", decision_count=10, binary=self.binary)
            for args in (READER_ALPHA, READER_BETA):
                with InstrumentedMcpSession(self.binary, fx.root, args) as session:
                    for day in ("2025-12-31", "2026-01-02", "2026-01-04", "2026-06-01", "2026-07-01"):
                        with self.subTest(reader=args, day=day):
                            dated = replace(fx, specs=tuple(replace(s, effective_date=day) for s in fx.specs))
                            actual, _ = evaluate_batch(session, dated.specs)
                            _assert_matches_oracle(dated, actual, can_read_alpha=args == READER_ALPHA, label=day)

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
        # Shared visible evidence reads stay bounded as N scales 10x (10 -> 100)
        # in BOTH snapshot and status-verified modes on BOTH telemetry AND
        # independent instrumented MCP `read` counts.
        for mode in ("batch_snapshot", "batch_status_verified"):
            misses_10 = scales[10][mode]["stats"]["cache_misses"]
            misses_100 = scales[100][mode]["stats"]["cache_misses"]
            reads_10 = scales[10][mode]["calls_by_tool"]["read"]
            reads_100 = scales[100][mode]["calls_by_tool"]["read"]
            self.assertEqual(misses_100 - misses_10, 99, msg=mode)
            self.assertEqual(reads_100 - reads_10, 99, msg=mode)
            self.assertEqual(reads_100, 115, msg=mode)
            self.assertEqual(scales[100][mode]["stats"]["cache_hits"], 385, msg=mode)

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

    def test_reopening_instrumented_session_rotates_session_token_and_resets_metrics(self) -> None:
        """S2 & N1 (R2/R3): reopening InstrumentedMcpSession rotates token and resets call_log."""
        with tempfile.TemporaryDirectory(prefix="exo-reopen-") as tmp:
            root = Path(tmp) / "root"
            from eval.shared_evidence_cost.fixture import READER_ALPHA, build_fixture

            build_fixture(root, decision_count=1, binary=self.binary)
            wrapper = InstrumentedMcpSession(self.binary, root, READER_ALPHA)
            with wrapper as s1:
                tok1 = s1.session_token
                self.assertIsNotNone(tok1)
                s1.call("status", {})
                self.assertEqual(s1.metrics().calls_total, 1)
            self.assertIsNone(wrapper.session_token)
            with wrapper as s2:
                tok2 = s2.session_token
                self.assertIsNotNone(tok2)
                self.assertEqual(s2.metrics().calls_total, 0)
                s2.call("status", {})
                self.assertEqual(s2.metrics().calls_total, 1)
            self.assertNotEqual(tok1, tok2)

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
