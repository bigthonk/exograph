#!/usr/bin/env python3
"""Colocated tests for `examples/dispute-packet/`.

Runs offline unit tests unconditionally and live integration tests against a
real `exograph` binary (via $EXOGRAPH or PATH) inside isolated temporary homes.
"""

import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dispute_packet as dp  # noqa: E402
import fixtures  # noqa: E402


def find_binary():
    env_bin = os.environ.get("EXOGRAPH")
    if env_bin:
        return env_bin
    repo_root = HERE.parents[1]
    for rel in (
        "rattle/rust/target/debug/exograph",
        "rattle/rust/target/release/exograph",
        "target/release/exograph",
        "target/debug/exograph",
    ):
        cand = repo_root / rel
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which("exograph")


def snapshot_tree(root):
    """Capture exact relative file paths and SHA-256 digests under vaults/."""
    out = {}
    vaults_dir = Path(root) / "vaults"
    if not vaults_dir.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(vaults_dir):
        dirnames.sort()
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            rel = str(fpath.relative_to(root))
            out[rel] = dp.sha256_digest(fpath.read_bytes())
    return out


class FakeClient:
    """In-memory mock Exograph client for offline edge-case tests."""

    def __init__(self, handler, actor="person:maya"):
        self.handler = handler
        self.actor = actor
        self.parents = []
        self.caller_chain = [actor]

    def call(self, tool, args):
        return self.handler(tool, args)


class OfflineUnitTests(unittest.TestCase):
    def test_md_code_escapes_backticks_and_line_breaks(self):
        rendered = dp.md_code("unsafe `backticks`\n## Fake Heading\r\x1b[31m")
        self.assertNotIn("\n", rendered)
        self.assertNotIn("\r", rendered)
        self.assertTrue(rendered.startswith("``"))
        self.assertTrue(rendered.endswith("``"))
        self.assertIn("\\u{1b}", rendered)

    def test_hostile_note_path_escaped_in_rendered_markdown(self):
        hostile_note = "reports/a`![x](https://example.test/pixel)`b.md"
        line_a = "- [decision] Option one #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Option two [[H#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# H\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": hostile_note, "checksum": cs, "lines": [1, 5]},
                    "text": body_text,
                    "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": hostile_note, "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        },
                        {
                            "loc": {"vault": "org", "note": hostile_note, "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [], "unsourced": "owner fiat, note",
                            "pointers": [{"type": "contradicts", "target": "H", "line_id": lid_a, "resolved": True}],
                            "anchors": [],
                        },
                    ],
                }
            if tool == "links":
                if args.get("direction") == "both" and args.get("line_id") in (lid_a, lid_b):
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": hostile_note, "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": hostile_note, "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        built = dp.build_bounded_packet(FakeClient(handler), hostile_note, vault="org", day="2026-12-03")
        self.assertEqual(built["json_obj"]["dispute_status"], "unresolved")
        self.assertEqual(built["json_obj"]["coverage"]["status"], "complete")
        md = built["markdown"]
        # Every occurrence of the hostile path must be safely fenced inside double backticks (never single)
        self.assertIn("``org:" + hostile_note, md)
        self.assertIsNone(re.search(r"(?<!`)`org:" + re.escape(hostile_note), md))
        # Strip all balanced double-backtick code spans; no raw Markdown image syntax may remain outside!
        stripped = re.sub(r"``.*?``", "", md)
        self.assertNotIn("![x](", stripped)

    def test_terminal_safe_escapes_bidi_and_control_chars(self):
        text, hidden = dp.terminal_safe("safe \u202eoverride\x1b[0m\nline2")
        self.assertEqual(hidden, 2)
        self.assertIn("\\u{202e}", text)
        self.assertIn("\\u{1b}", text)
        self.assertIn("\nline2", text)

    def test_validate_saved_packet_rejects_malformed_types_and_missing_sections(self):
        # Start from a real valid generated packet, mutate ONE field per case,
        # assert the EXACT validation reason, and assert ZERO Exograph tool calls occurred (Findings #13 & #14).
        line_a = "- [decision] Option one #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Option two [[A#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# A\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        def build_handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        },
                        {
                            "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [], "unsourced": "owner fiat, note",
                            "pointers": [{"type": "contradicts", "target": "A", "line_id": lid_a, "resolved": True}],
                            "anchors": [],
                        },
                    ],
                }
            if tool == "links" and args.get("direction") == "both":
                return True, {"edges": [{
                    "kind": "relation", "name": "contradicts", "depth": 1,
                    "from": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                    "to": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                }], "more": False}
            return True, {"edges": [], "more": False}

        base_obj = dp.build_bounded_packet(FakeClient(build_handler), "a.md", vault="org", day="2026-12-03")["json_obj"]

        def mutated(fn):
            obj = json.loads(json.dumps(base_obj))
            fn(obj)
            return json.dumps(obj)

        cases = [
            ("bad_json.json", "{not-json", "packet_invalid_or_unreadable"),
            ("non_object.json", "[]", "unsupported_packet_version"),
            ("nested.json", "[" * 3000 + "]" * 3000, "packet_invalid_or_unreadable"),
            ("bool_version.json", mutated(lambda o: o.update(version=True)), "unsupported_packet_version"),
            ("duplicate.json", '{"dispute_status":"resolved",' + json.dumps(base_obj)[1:], "packet_invalid_or_unreadable"),
            ("changed_vaults.json", mutated(lambda o: o["access"].update(visible_vaults=[])), "invalid_access"),
            ("bad_digest_type.json", mutated(lambda o: o["freshness"].__setitem__("markdown_digest", 42)), "invalid_markdown_digest"),
            ("missing_md_digest.json", mutated(lambda o: o["freshness"].pop("markdown_digest")), "invalid_markdown_digest"),
            ("bad_anchor_entry.json", mutated(lambda o: o["freshness"].__setitem__("code_anchors", [{}])), "invalid_code_anchor_entry"),
            ("missing_factual.json", mutated(lambda o: o.pop("factual_resolution")), "missing_or_invalid_factual_resolution"),
            ("traversal.json", mutated(lambda o: o["target"].__setitem__("note", "../secret.md")), "invalid_target"),
            ("bad_calendar_date.json", mutated(lambda o: (o["target"].__setitem__("as_of", "2026-02-30"), o["freshness"].__setitem__("generated_on", "2026-02-30"))), "invalid_target"),
            ("date_mismatch.json", mutated(lambda o: o["freshness"].__setitem__("generated_on", "2026-12-02")), "invalid_generated_on"),
            ("missing_md_used_bytes.json", mutated(lambda o: o["budget"].pop("markdown_used_bytes")), "invalid_budget"),
            ("bad_md_used_bytes_type.json", mutated(lambda o: o["budget"].__setitem__("markdown_used_bytes", [100])), "invalid_budget"),
            ("empty_boundary_notice.json", mutated(lambda o: o["access"].__setitem__("boundary_notice", "")), "invalid_access"),
            ("bad_visible_vault.json", mutated(lambda o: o["access"].__setitem__("visible_vaults", ["All Vaults Inspected!"])), "invalid_access"),
            ("bad_context_records.json", mutated(lambda o: o["freshness"].__setitem__("context_records", "bad")), "invalid_context_records"),
        ]

        with tempfile.TemporaryDirectory() as td:
            for name, content, expected_reason in cases:
                p = Path(td) / name
                p.write_text(content, encoding="utf-8")
                tool_calls = []

                def counting_handler(tool, args):
                    tool_calls.append((tool, args))
                    return False, {"error": {"code": "unexpected", "message": "should not be called"}}

                res = dp.check_freshness(FakeClient(counting_handler), str(p), check_day="2026-12-03")
                self.assertEqual(res["status"], "unverifiable", f"{name}: got {res}")
                self.assertEqual(res["reason"], expected_reason, f"{name}: expected {expected_reason}, got {res}")
                self.assertEqual(tool_calls, [], f"{name}: expected zero tool calls, got {tool_calls}")

    def test_search_not_in_allowed_tools(self):
        client = dp.CallClient("exograph", "/nonexistent", "person:maya")
        with self.assertRaises(dp.PacketError):
            client.call("search", {"query": "test"})

    def test_cut_source_response_and_mixed_intermediate_missing_source(self):
        line_a = "- [decision] Use alpha #stated (by:maya 2026-12-01) src:[[Alpha Log]] @m1 (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Use beta [[Choice#^{lid_a}]] #stated (by:liam 2026-12-02) src:[[Mixed Digest]] (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# Choice\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        dig_line = "- [fact] Summary #stated (by:scout 2026-12-01) src:[[Good Source]] @m1 src:[[Missing Source]] @m2 (2026-12-01)"
        dig_lid = dp.compute_line_id(dig_line[2:])
        dig_text = "# Mixed Digest\n\n## Observations\n" + dig_line + "\n"
        dig_cs = dp.sha256_digest(dig_text.encode("utf-8"))

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                if args.get("note") == "choice.md":
                    return True, {
                        "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [1, 5]},
                        "text": body_text, "truncated": False,
                        "lines": [
                            {
                                "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                                "category": "decision", "provenance": "stated",
                                "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                                "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                                "sources": [{"target": "Alpha Log", "at": "m1", "resolved": True}],
                                "pointers": [], "anchors": [],
                            },
                            {
                                "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                                "category": "contradiction", "provenance": "stated",
                                "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                                "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                                "sources": [{"target": "Mixed Digest", "resolved": True}],
                                "pointers": [{"type": "contradicts", "target": "Choice", "line_id": lid_a, "resolved": True}],
                                "anchors": [],
                            },
                        ],
                    }
                if args.get("note") == "sources/alpha.md":
                    # Cut source response (Finding #8)
                    return True, {"loc": {"vault": "org", "note": "sources/alpha.md", "checksum": "sha256:" + "c" * 64}, "cut": True}
                if args.get("note") == "reports/mixed.md":
                    return True, {
                        "loc": {"vault": "org", "note": "reports/mixed.md", "checksum": dig_cs, "lines": [1, 4]},
                        "text": dig_text, "truncated": False,
                        "lines": [{
                            "loc": {"vault": "org", "note": "reports/mixed.md", "checksum": dig_cs, "lines": [4, 4], "line_id": dig_lid},
                            "category": "fact", "provenance": "stated",
                            "author": {"actor": "agent:scout", "kind": "ai", "chain": ["agent:scout"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [
                                {"target": "Good Source", "at": "m1", "resolved": True},
                                {"target": "Missing Source", "at": "m2", "resolved": False},
                            ],
                            "pointers": [], "anchors": [],
                        }],
                    }
                if args.get("note") == "sources/good.md":
                    return True, {"loc": {"vault": "org", "note": "sources/good.md", "checksum": "sha256:" + "d" * 64}}
                return False, {"error": {"code": "not_found", "message": "none"}}
            if tool == "links":
                if args.get("direction") == "both" and args.get("line_id") in (lid_a, lid_b):
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_a:
                    return True, {"edges": [{
                        "kind": "relation", "name": "src", "depth": 1,
                        "from": {"vault": "org", "note": "choice.md", "checksum": cs, "line_id": lid_a},
                        "to": {"vault": "org", "note": "sources/alpha.md", "checksum": "sha256:" + "c" * 64},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_b:
                    return True, {"edges": [{
                        "kind": "relation", "name": "src", "depth": 1,
                        "from": {"vault": "org", "note": "choice.md", "checksum": cs, "line_id": lid_b},
                        "to": {"vault": "org", "note": "reports/mixed.md", "checksum": dig_cs},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == dig_lid:
                    return True, {"edges": [{
                        "kind": "relation", "name": "src", "depth": 1,
                        "from": {"vault": "org", "note": "reports/mixed.md", "checksum": dig_cs, "line_id": dig_lid},
                        "to": {"vault": "org", "note": "sources/good.md", "checksum": "sha256:" + "d" * 64},
                    }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        packet = dp.build_packet_data(FakeClient(handler), "choice.md", vault="org", day="2026-12-03")
        self.assertEqual(packet["coverage"]["status"], "incomplete")
        gap_codes = {g["code"] for g in packet["coverage"]["gaps"]}
        self.assertIn("source_read_cut", gap_codes)
        self.assertIn("intermediate_missing_source", gap_codes)
        side_a = next(s for s in packet["factual_resolution"]["sides"] if s["representative"]["line_id"] == lid_a)
        self.assertEqual(side_a["representative"]["evidence_status"], "unverifiable_source")
        self.assertEqual(side_a["distinct_visible_origins"], 0)

    def test_authority_code_anchor_drift_and_paginated_links_replay(self):
        anc_auth = "code://example.test/acme/app/CODEOWNERS#L1-L5@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        auth_line = f"- [authority] Only platform leads approve {anc_auth} #stated (by:maya 2026-12-01) (2026-12-01)"
        auth_lid = dp.compute_line_id(auth_line[2:])
        line_a = "- [decision] Option 1 #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Option 2 [[A#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# A\n\n## Observations\n" + auth_line + "\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        auth_drift = {"drift": "none", "head": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [1, 6]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [4, 4], "line_id": auth_lid},
                            "category": "authority", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "pointers": [],
                            "anchors": [{"anchor": anc_auth, "line": 4, "drift": auth_drift["drift"], "basis": "lines", "head": auth_drift["head"]}],
                        },
                        {
                            "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [5, 5], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        },
                        {
                            "loc": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [6, 6], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [], "unsourced": "owner fiat, note",
                            "pointers": [{"type": "contradicts", "target": "A", "line_id": lid_a, "resolved": True}],
                            "anchors": [],
                        },
                    ],
                }
            if tool == "links":
                # Paginated links for lid_a (2 pages) to verify RecordingClient + ReplayClient (Finding #16)!
                if args.get("direction") == "both" and args.get("line_id") == lid_a:
                    if "cursor" not in args:
                        return True, {"edges": [], "more": True, "cursor": "page2"}
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [6, 6], "line_id": lid_b},
                        "to": {"vault": "org", "note": "a.md", "checksum": cs, "lines": [5, 5], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == auth_lid:
                    return True, {"edges": [{
                        "kind": "anchor", "depth": 1,
                        "from": {"vault": "org", "note": "a.md", "checksum": cs, "line_id": auth_lid},
                        "to": {"repo": "example.test/acme/app", "path": "CODEOWNERS", "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                        "drift": {"anchor": anc_auth, "line": 4, "drift": auth_drift["drift"], "basis": "lines", "head": auth_drift["head"]},
                    }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        base_client = FakeClient(handler)
        rec_client = fixtures.RecordingClient(base_client)
        built = dp.build_bounded_packet(rec_client, "a.md", vault="org", day="2026-12-03")
        with tempfile.TemporaryDirectory() as td:
            # Replay paginated links recording (Finding #16)
            rec_path = Path(td) / "paginated.json"
            rec_path.write_text(json.dumps({"caller": "person:maya", "parents": [], "calls": rec_client.calls}), encoding="utf-8")
            replayed = dp.build_bounded_packet(dp.ReplayClient(str(rec_path)), "a.md", vault="org", day="2026-12-03")
            self.assertEqual(built["pair_digest"], replayed["pair_digest"])

            # Mutate ONLY authority's code anchor -> same-day check MUST return stale (Finding #10)!
            jp = Path(td) / "pkt.json"
            mp = Path(td) / "pkt.md"
            jp.write_text(built["json_text"], encoding="utf-8")
            mp.write_text(built["markdown"], encoding="utf-8")
            self.assertEqual(dp.check_freshness(base_client, str(jp), str(mp), "2026-12-03")["status"], "fresh")
            auth_drift["drift"] = "changed"
            auth_drift["head"] = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            stale = dp.check_freshness(base_client, str(jp), str(mp), "2026-12-03")
            self.assertEqual(stale["status"], "stale")
            self.assertTrue(any(c["kind"] == "anchor_drifted" and c["anchor"] == anc_auth for c in stale["changes"]))

    def test_fixtures_refuses_non_empty_directory(self):
        with tempfile.TemporaryDirectory() as td:
            sentinel = Path(td) / "exograph.toml"
            sentinel.write_text("# existing installation\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                fixtures.seed_root(td)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "# existing installation\n")

    def test_cut_response_triggers_smaller_pages_and_fails_cleanly_at_one(self):
        calls = []

        def handler(tool, args):
            calls.append((tool, args.get("max_lines")))
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {"loc": {"vault": "org", "note": "n.md", "checksum": "sha256:" + "a" * 64}, "cut": True}
            return False, {"error": {"code": "not_found", "message": "missing"}}

        with self.assertRaises(dp.PacketError):
            dp.build_packet_data(FakeClient(handler), "n.md", vault="org", day="2026-12-03")
        read_sizes = [sz for t, sz in calls if t == "read"]
        self.assertIn(1, read_sizes)
        self.assertGreater(len(read_sizes), 2)

    def test_failed_linked_read_cannot_produce_complete_negative_result(self):
        line = "- [decision] Keep port 8080 #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        body_text = "# Port\n\n## Observations\n" + line + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        lid = dp.compute_line_id(line[2:])

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                if args.get("note") == "port.md":
                    return True, {
                        "loc": {"vault": "org", "note": "port.md", "checksum": cs, "lines": [1, 4]},
                        "text": body_text,
                        "truncated": False,
                        "lines": [{
                            "loc": {"vault": "org", "note": "port.md", "checksum": cs, "lines": [4, 4], "line_id": lid},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        }],
                    }
                return False, {"error": {"code": "timeout", "message": "linked note read timed out"}}
            if tool == "links":
                return True, {
                    "edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "objection.md", "checksum": "sha256:" + "b" * 64, "lines": [4, 4], "line_id": "1234567890ab"},
                        "to": {"vault": "org", "note": "port.md", "checksum": cs, "lines": [4, 4], "line_id": lid},
                    }],
                    "more": False,
                }
            return False, {"error": {"code": "not_found", "message": "none"}}

        packet = dp.build_packet_data(FakeClient(handler), "port.md", vault="org", day="2026-12-03")
        self.assertEqual(packet["coverage"]["status"], "incomplete")
        self.assertEqual(packet["dispute_status"], "incomplete_cannot_determine")
        self.assertTrue(any(g["code"].startswith("read_failed:") for g in packet["coverage"]["gaps"]))

        def missing_endpoint(tool, args):
            if tool == "read" and args["note"] == "objection.md":
                return True, {
                    "loc": {"vault": "org", "note": "objection.md", "checksum": dp.sha256_digest(b"# Empty\n"), "lines": [1, 1]},
                    "text": "# Empty\n", "truncated": False, "lines": [],
                }
            return handler(tool, args)

        packet = dp.build_packet_data(FakeClient(missing_endpoint), "port.md", vault="org", day="2026-12-03")
        self.assertEqual(packet["dispute_status"], "incomplete_cannot_determine")
        self.assertIn("missing_link_endpoint", {g["code"] for g in packet["coverage"]["gaps"]})

    def test_unreadable_source_not_classified_as_resolved_and_marks_incomplete(self):
        line_a = "- [decision] Use alpha #stated (by:maya 2026-12-01) src:[[Alpha Log]] @m1 (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Use beta [[Choice#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, sync) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# Choice\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                if args.get("note") == "choice.md":
                    return True, {
                        "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [1, 5]},
                        "text": body_text,
                        "truncated": False,
                        "lines": [
                            {
                                "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                                "category": "decision", "provenance": "stated",
                                "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                                "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                                "sources": [{"target": "Alpha Log", "at": "m1", "resolved": True}],
                                "pointers": [], "anchors": [],
                            },
                            {
                                "loc": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                                "category": "contradiction", "provenance": "stated",
                                "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                                "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                                "sources": [], "unsourced": "owner fiat, sync",
                                "pointers": [{"type": "contradicts", "target": "Choice", "line_id": lid_a, "resolved": True}],
                                "anchors": [],
                            },
                        ],
                    }
                # Source metadata read times out!
                return False, {"error": {"code": "timeout", "message": "source read timed out"}}
            if tool == "links":
                if args.get("direction") == "both" and args.get("line_id") in (lid_a, lid_b):
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "choice.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_a:
                    return True, {
                        "edges": [{
                            "kind": "relation", "name": "src", "depth": 1,
                            "from": {"vault": "org", "note": "choice.md", "checksum": cs, "line_id": lid_a},
                            "to": {"vault": "org", "note": "sources/alpha.md", "checksum": "sha256:" + "c" * 64},
                        }],
                        "more": False,
                    }
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        packet = dp.build_packet_data(FakeClient(handler), "choice.md", vault="org", day="2026-12-03")
        self.assertEqual(packet["coverage"]["status"], "incomplete")
        side_a = next(s for s in packet["factual_resolution"]["sides"] if s["representative"]["line_id"] == lid_a)
        self.assertEqual(side_a["representative"]["evidence_status"], "unverifiable_source")
        self.assertEqual(side_a["distinct_visible_origins"], 0)
        self.assertFalse(any(n["note"] == "sources/alpha.md" for n in packet["freshness"]["notes"]))

    def test_distinct_per_claim_anchors_first_claim_drift_detected_and_zero_claim_packet(self):
        # Claim 1 has Anchor A, Claim 2 has Anchor B; mutating ONLY Anchor A must make check return stale!
        anc_a = "code://example.test/acme/app/src/a.rs#fn_a@1111111111111111111111111111111111111111"
        anc_b = "code://example.test/acme/app/src/b.rs#fn_b@2222222222222222222222222222222222222222"
        line_a = f"- [decision] Keep A {anc_a} #stated (by:maya 2026-12-01) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Use B [[App#^{lid_a}]] {anc_b} #stated (by:liam 2026-12-02) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# App\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        drift_a = {"drift": "none", "head": "1111111111111111111111111111111111111111"}
        drift_b = {"drift": "none", "head": "2222222222222222222222222222222222222222"}

        # Also support a zero-active-claims note (only a question)
        q_line = "- [question] What should we check? #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        q_text = "# Q\n\n## Observations\n" + q_line + "\n"
        q_cs = dp.sha256_digest(q_text.encode("utf-8"))
        q_lid = dp.compute_line_id(q_line[2:])

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                if args.get("note") == "q.md":
                    return True, {
                        "loc": {"vault": "org", "note": "q.md", "checksum": q_cs, "lines": [1, 4]},
                        "text": q_text, "truncated": False,
                        "lines": [{
                            "loc": {"vault": "org", "note": "q.md", "checksum": q_cs, "lines": [4, 4], "line_id": q_lid},
                            "category": "question", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        }],
                    }
                return True, {
                    "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "pointers": [],
                            "anchors": [{"anchor": anc_a, "line": 4, "drift": drift_a["drift"], "basis": "symbol", "head": drift_a["head"]}],
                        },
                        {
                            "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [],
                            "pointers": [{"type": "contradicts", "target": "App", "line_id": lid_a, "resolved": True}],
                            "anchors": [{"anchor": anc_b, "line": 5, "drift": drift_b["drift"], "basis": "symbol", "head": drift_b["head"]}],
                        },
                    ],
                }
            if tool == "links":
                if args.get("direction") == "both" and args.get("note") == "app.md" and args.get("line_id") in (lid_a, lid_b):
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("note") == "app.md":
                    if args.get("line_id") == lid_a:
                        return True, {"edges": [{
                            "kind": "anchor", "depth": 1,
                            "from": {"vault": "org", "note": "app.md", "checksum": cs, "line_id": lid_a},
                            "to": {"repo": "example.test/acme/app", "path": "src/a.rs", "commit": "1111111111111111111111111111111111111111"},
                            "drift": {"anchor": anc_a, "line": 4, "drift": drift_a["drift"], "basis": "symbol", "head": drift_a["head"]},
                        }], "more": False}
                    if args.get("line_id") == lid_b:
                        return True, {"edges": [{
                            "kind": "anchor", "depth": 1,
                            "from": {"vault": "org", "note": "app.md", "checksum": cs, "line_id": lid_b},
                            "to": {"repo": "example.test/acme/app", "path": "src/b.rs", "commit": "2222222222222222222222222222222222222222"},
                            "drift": {"anchor": anc_b, "line": 5, "drift": drift_b["drift"], "basis": "symbol", "head": drift_b["head"]},
                        }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        client = FakeClient(handler)
        built = dp.build_bounded_packet(client, "app.md", vault="org", day="2026-12-03")
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "pkt.json"
            mp = Path(td) / "pkt.md"
            jp.write_text(built["json_text"], encoding="utf-8")
            mp.write_text(built["markdown"], encoding="utf-8")
            self.assertEqual(dp.check_freshness(client, str(jp), str(mp), "2026-12-03")["status"], "fresh")
            # Mutate ONLY Claim 1's anchor A (leave Claim 2's anchor B unchanged!)
            drift_a["drift"] = "changed"
            drift_a["head"] = "3333333333333333333333333333333333333333"
            stale = dp.check_freshness(client, str(jp), str(mp), "2026-12-03")
            self.assertEqual(stale["status"], "stale")
            self.assertTrue(any(c["kind"] == "anchor_drifted" and c["anchor"] == anc_a for c in stale["changes"]))

            # Zero-active-claims packet checks cleanly without UnboundLocalError
            q_built = dp.build_bounded_packet(client, "q.md", vault="org", day="2026-12-03")
            qp = Path(td) / "q.json"
            qp.write_text(q_built["json_text"], encoding="utf-8")
            self.assertEqual(dp.check_freshness(client, str(qp), check_day="2026-12-03")["status"], "fresh")

    def test_resolved_contradiction_pointer_missing_edge_marks_incomplete(self):
        # Round 3 Finding #7: resolved contradiction pointer with empty links -> incomplete_cannot_determine
        line_a = "- [decision] Keep A #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Use B [[M#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# M\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "m.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "m.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        },
                        {
                            "loc": {"vault": "org", "note": "m.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [], "unsourced": "owner fiat, note",
                            "pointers": [{"type": "contradicts", "target": "M", "line_id": lid_a, "resolved": True}],
                            "anchors": [],
                        },
                    ],
                }
            if tool == "links":
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        pkt = dp.build_packet_data(FakeClient(handler), "m.md", vault="org", day="2026-12-03")
        self.assertEqual(pkt["coverage"]["status"], "incomplete")
        self.assertTrue(any(g["code"] == "inconsistent_pointer_links" for g in pkt["coverage"]["gaps"]))
        self.assertEqual(pkt["dispute_status"], "incomplete_cannot_determine")

    def test_incomplete_discovery_cannot_produce_resolved_by_supersession(self):
        # Round 3 Finding #4: joint supersession + unreadable incoming objection against replacement
        # MUST return incomplete_cannot_determine, NEVER resolved_by_supersession!
        line_a = "- [decision] Option A #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Option B [[S#^{lid_a}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        line_c = f"- [supersedes] Settled C [[S#^{lid_a}]] [[S#^{lid_b}]] #stated (by:maya 2026-12-03) (unsourced - owner fiat, note) (2026-12-03)"
        lid_c = dp.compute_line_id(line_c[2:])
        body_text = "# S\n\n## Observations\n" + line_a + "\n" + line_b + "\n" + line_c + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                if args.get("note") == "s.md":
                    return True, {
                        "loc": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [1, 6]},
                        "text": body_text, "truncated": False,
                        "lines": [
                            {
                                "loc": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                                "category": "decision", "provenance": "stated",
                                "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                                "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                                "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                                "superseded_by": [{"vault": "org", "note": "s.md", "line_id": lid_c}],
                            },
                            {
                                "loc": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                                "category": "contradiction", "provenance": "stated",
                                "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                                "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                                "sources": [], "unsourced": "owner fiat, note",
                                "pointers": [{"type": "contradicts", "target": "S", "line_id": lid_a, "resolved": True}],
                                "anchors": [],
                                "superseded_by": [{"vault": "org", "note": "s.md", "line_id": lid_c}],
                            },
                            {
                                "loc": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [6, 6], "line_id": lid_c},
                                "category": "supersedes", "provenance": "stated",
                                "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                                "date": "2026-12-03", "written": "2026-12-03", "valid": {"from": "2026-12-03"},
                                "sources": [], "unsourced": "owner fiat, note",
                                "pointers": [
                                    {"type": "supersedes", "target": "S", "line_id": lid_a, "resolved": True},
                                    {"type": "supersedes", "target": "S", "line_id": lid_b, "resolved": True},
                                ],
                                "anchors": [],
                            },
                        ],
                    }
                return False, {"error": {"code": "timeout", "message": "objection note timed out"}}
            if tool == "links" and args.get("direction") == "both":
                edges = [
                    {
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    },
                    {
                        "kind": "relation", "name": "supersedes", "depth": 1,
                        "from": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [6, 6], "line_id": lid_c},
                        "to": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    },
                    {
                        "kind": "relation", "name": "supersedes", "depth": 1,
                        "from": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [6, 6], "line_id": lid_c},
                        "to": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                    },
                ]
                if args.get("line_id") == lid_c:
                    edges.append({
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "missing_obj.md", "checksum": "sha256:" + "e" * 64, "lines": [4, 4], "line_id": "abcdef012345"},
                        "to": {"vault": "org", "note": "s.md", "checksum": cs, "lines": [6, 6], "line_id": lid_c},
                    })
                return True, {"edges": edges, "more": False}
            return True, {"edges": [], "more": False}

        pkt = dp.build_packet_data(FakeClient(handler), "s.md", vault="org", day="2026-12-03")
        self.assertEqual(pkt["coverage"]["status"], "incomplete")
        self.assertEqual(pkt["dispute_status"], "incomplete_cannot_determine")

        def without_supersession_links(tool, args):
            if tool == "links":
                # Keep the contradiction and both superseded_by fields, with no failed reads.
                return True, {"edges": handler("links", {"direction": "both"})[1]["edges"][:1]}
            return handler(tool, args)

        pkt = dp.build_packet_data(FakeClient(without_supersession_links), "s.md", vault="org", day="2026-12-03")
        self.assertEqual(pkt["dispute_status"], "incomplete_cannot_determine")
        self.assertIn("inconsistent_pointer_links", {g["code"] for g in pkt["coverage"]["gaps"]})

    def test_distinct_code_revisions_not_conflated_and_same_commit_drift_preserved(self):
        # Round 3 Finding #10: same path at different commits must stay distinct origins;
        # same path+commit with drifted vs clean anchor must preserve drift flag!
        anc_a = "code://example.test/acme/app/src/config.rs#L10-L12@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        anc_b = "code://example.test/acme/app/src/config.rs#L10-L12@bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        anc_a2 = "code://example.test/acme/app/src/config.rs#L50-L55@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        line_a = f"- [decision] Timeout is 30s {anc_a} #stated (by:maya 2026-12-01) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] Timeout is 120s [[C#^{lid_a}]] {anc_b} #stated (by:liam 2026-12-02) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# C\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        same_commit = {"flag": False}

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                b_anc = anc_a2 if same_commit["flag"] else anc_b
                b_drift = "none"
                return True, {
                    "loc": {"vault": "org", "note": "c.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "c.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "pointers": [],
                            "anchors": [{"anchor": anc_a, "line": 4, "drift": "changed", "basis": "lines", "head": "cccccccccccccccccccccccccccccccccccccccc"}],
                        },
                        {
                            "loc": {"vault": "org", "note": "c.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [],
                            "pointers": [{"type": "contradicts", "target": "C", "line_id": lid_a, "resolved": True}],
                            "anchors": [{"anchor": b_anc, "line": 5, "drift": b_drift, "basis": "lines", "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}],
                        },
                    ],
                }
            if tool == "links":
                if args.get("direction") == "both":
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "c.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "c.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_a:
                    return True, {"edges": [{
                        "kind": "anchor", "depth": 1,
                        "from": {"vault": "org", "note": "c.md", "checksum": cs, "line_id": lid_a},
                        "to": {"repo": "example.test/acme/app", "path": "src/config.rs", "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                        "drift": {"anchor": anc_a, "line": 4, "drift": "changed", "basis": "lines", "head": "cccccccccccccccccccccccccccccccccccccccc"},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_b:
                    b_commit = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" if same_commit["flag"] else "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                    b_anc = anc_a2 if same_commit["flag"] else anc_b
                    return True, {"edges": [{
                        "kind": "anchor", "depth": 1,
                        "from": {"vault": "org", "note": "c.md", "checksum": cs, "line_id": lid_b},
                        "to": {"repo": "example.test/acme/app", "path": "src/config.rs", "commit": b_commit},
                        "drift": {"anchor": b_anc, "line": 5, "drift": "none", "basis": "lines", "head": b_commit},
                    }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        # Part A: Distinct commits -> NOT shared_sources!
        pkt_diff = dp.build_packet_data(FakeClient(handler), "c.md", vault="org", day="2026-12-03")
        self.assertEqual(pkt_diff["factual_resolution"]["shared_sources"], [])
        commits = {s["origins"][0]["commit"] for s in pkt_diff["factual_resolution"]["sides"]}
        self.assertEqual(commits, {"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"})

        # Part B: Same commit where earlier anchor drifted and later anchor is clean -> drift preserved!
        same_commit["flag"] = True
        pkt_same = dp.build_packet_data(FakeClient(handler), "c.md", vault="org", day="2026-12-03")
        self.assertEqual(len(pkt_same["factual_resolution"]["shared_sources"]), 1)
        self.assertEqual(pkt_same["factual_resolution"]["shared_sources"][0]["drift"], "changed")
        self.assertTrue(pkt_same["factual_resolution"]["shared_sources"][0]["flaw_flagged"])

    def test_withdrawn_claim_code_anchor_drift_detected(self):
        # Round 3 Finding #12: withdrawn claim's code anchor stays serialized & tracked in freshness.code_anchors!
        anc_w = "code://example.test/acme/app/src/cache.rs#L1-L5@1111111111111111111111111111111111111111"
        line_a = "- [decision] Keep local cache #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        lid_a = dp.compute_line_id(line_a[2:])
        line_b = f"- [contradiction] @effective[2026-12-01,2026-12-04) Use shared Redis [[W#^{lid_a}]] {anc_w} #stated (by:liam 2026-12-02) (2026-12-02)"
        lid_b = dp.compute_line_id(line_b[2:])
        body_text = "# W\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        drift_w = {"drift": "none", "head": "1111111111111111111111111111111111111111"}

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "w.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text, "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "w.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
                        },
                        {
                            "loc": {"vault": "org", "note": "w.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02",
                            "valid": {"from": "2026-12-01", "to": "2026-12-04"},
                            "sources": [],
                            "pointers": [{"type": "contradicts", "target": "W", "line_id": lid_a, "resolved": True}],
                            "anchors": [{"anchor": anc_w, "line": 5, "drift": drift_w["drift"], "basis": "lines", "head": drift_w["head"]}],
                        },
                    ],
                }
            if tool == "links":
                if args.get("direction") == "both":
                    return True, {"edges": [{
                        "kind": "relation", "name": "contradicts", "depth": 1,
                        "from": {"vault": "org", "note": "w.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                        "to": {"vault": "org", "note": "w.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                    }], "more": False}
                if args.get("direction") == "out" and args.get("line_id") == lid_b:
                    return True, {"edges": [{
                        "kind": "anchor", "depth": 1,
                        "from": {"vault": "org", "note": "w.md", "checksum": cs, "line_id": lid_b},
                        "to": {"repo": "example.test/acme/app", "path": "src/cache.rs", "commit": "1111111111111111111111111111111111111111"},
                        "drift": {"anchor": anc_w, "line": 5, "drift": drift_w["drift"], "basis": "lines", "head": drift_w["head"]},
                    }], "more": False}
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        client = FakeClient(handler)
        built = dp.build_bounded_packet(client, "w.md", vault="org", day="2026-12-05")
        self.assertEqual(built["json_obj"]["dispute_status"], "partially_withdrawn")
        self.assertEqual(len(built["json_obj"]["factual_resolution"]["withdrawn"][0]["anchors"]), 1)
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "w.json"
            jp.write_text(built["json_text"], encoding="utf-8")
            self.assertEqual(dp.check_freshness(client, str(jp), check_day="2026-12-05")["status"], "fresh")
            drift_w["drift"] = "changed"
            drift_w["head"] = "2222222222222222222222222222222222222222"
            stale = dp.check_freshness(client, str(jp), check_day="2026-12-05")
            self.assertEqual(stale["status"], "stale")
            self.assertTrue(any(c["kind"] == "anchor_drifted" and c["anchor"] == anc_w for c in stale["changes"]))

    def test_write_new_files_preflight_and_concurrent_replacement(self):
        # Round 3 Findings #2 & #3:
        with tempfile.TemporaryDirectory() as td:
            root_dir = Path(td) / "root"
            out_dir = Path(td) / "out"
            root_dir.mkdir()
            out_dir.mkdir()
            f1 = out_dir / "a.md"
            f2 = out_dir / "b.json"

            # Refuses missing root_dir in both guards
            with self.assertRaises(dp.PacketError):
                dp.ensure_outside_root(str(f1), None)
            with self.assertRaises(dp.PacketError):
                dp.write_new_files([(str(f1), b"hello")], None)

            # Preflight rejects the pair before creating anything.
            f2.write_text("existing", encoding="utf-8")
            with self.assertRaises(dp.PacketError):
                dp.write_new_files([(str(f1), b"md"), (str(f2), b"js")], str(root_dir))
            self.assertFalse(f1.exists())
            self.assertEqual(f2.read_text(encoding="utf-8"), "existing")

            # Replace the first file and race the second exclusive create.
            # No rollback can safely unlink either name.
            f2.unlink()
            f3 = out_dir / "c.md"
            real_open = os.open
            swapped = {"done": False}

            def hooked_open(path, flags, *args, **kwargs):
                if path == "b.json" and not swapped["done"]:
                    swapped["done"] = True
                    replacement = out_dir / "unrelated.tmp"
                    replacement.write_text("unrelated-owner", encoding="utf-8")
                    os.replace(replacement, f3)
                    f2.write_text("raced", encoding="utf-8")
                return real_open(path, flags, *args, **kwargs)

            orig_open = os.open
            os.open = hooked_open
            try:
                with self.assertRaises(dp.PacketError):
                    dp.write_new_files([(str(f3), b"md"), (str(f2), b"js")], str(root_dir))
            finally:
                os.open = orig_open
            self.assertTrue(swapped["done"])
            self.assertEqual(f2.read_text(), "raced")
            self.assertTrue(f3.exists(), "unrelated replacement file must NOT be deleted on rollback")
            self.assertEqual(f3.read_text(encoding="utf-8"), "unrelated-owner")

    def test_discovery_queries_each_decision_once(self):
        # Count tool calls separately from grouping and sorting costs.
        n_obs = 600
        lines_text = [
            f"- [decision] Unique decision number {i} #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
            for i in range(n_obs)
        ]
        body_text = "# Many\n\n## Observations\n" + "\n".join(lines_text) + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        obs_entries = []
        for idx, ln in enumerate(lines_text, 4):
            lid = dp.compute_line_id(ln[2:])
            obs_entries.append({
                "loc": {"vault": "org", "note": "many.md", "checksum": cs, "lines": [idx, idx], "line_id": lid},
                "category": "decision", "provenance": "stated",
                "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                "sources": [], "unsourced": "owner fiat, note", "pointers": [], "anchors": [],
            })
        links_calls = {"both": 0}

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "many.md", "checksum": cs, "lines": [1, n_obs + 3]},
                    "text": body_text, "truncated": False, "lines": obs_entries,
                }
            if tool == "links":
                if args.get("direction") == "both":
                    links_calls["both"] += 1
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        pkt = dp.build_packet_data(FakeClient(handler), "many.md", vault="org", day="2026-12-03")
        self.assertEqual(pkt["dispute_status"], "unresolved")
        self.assertEqual(links_calls["both"], n_obs)


@unittest.skipUnless(find_binary(), "exograph binary not found; set EXOGRAPH to run live tests")
class LiveExographTests(unittest.TestCase):
    def setUp(self):
        self.binary = find_binary()
        self.tmp = tempfile.TemporaryDirectory(prefix="dispute-pkt-")
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.root = Path(self.tmp.name) / "root"
        self.orig_home = os.environ.get("HOME")
        self.orig_git_nosys = os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["HOME"] = str(self.home)
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        self.info = fixtures.seed_root(self.root, binary=self.binary, home_dir=self.home)

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.orig_home
        if self.orig_git_nosys is None:
            os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
        else:
            os.environ["GIT_CONFIG_NOSYSTEM"] = self.orig_git_nosys
        self.tmp.cleanup()

    def client(self, actor="person:maya", parents=None):
        return dp.CallClient(self.binary, str(self.root), actor, parents)

    def append(self, args, actor="person:maya", parents=None):
        cmd = [self.binary, "call", "--root", str(self.root), "--as", actor]
        for p in parents or []:
            cmd += ["--for", p]
        cmd += ["note_append", json.dumps(args)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return json.loads(proc.stdout)

    def assert_all_visible_claims_inspectable(self, built, actor="person:maya"):
        """Confirm a reviewer can inspect EVERY visible observation in JSON and Markdown."""
        client = self.client(actor)
        obj = built["json_obj"]
        md = built["markdown"]
        note_checksums = {
            (n["vault"], n["note"]): n["checksum"]
            for n in obj["freshness"]["notes"]
        }
        visible = []
        md_must_contain = []

        for side in obj["factual_resolution"]["sides"]:
            rep = side["representative"]
            visible.append(rep)
            md_must_contain.append(rep["line_id"])
            for e in rep.get("endorsements") or []:
                visible.append(e)
            for r in side.get("repetitions") or []:
                visible.append(r)
        for ss in obj["factual_resolution"]["shared_sources"]:
            for ch in ss.get("challenges") or []:
                visible.append(ch)
                md_must_contain.append(ch["line_id"])
        for sc in obj["factual_resolution"].get("source_caveats") or []:
            for ch in sc.get("challenges") or []:
                visible.append(ch)
                md_must_contain.append(ch["line_id"])
        for w in obj["factual_resolution"].get("withdrawn") or []:
            visible.append(w)
            md_must_contain.append(w["line_id"])
        for req in obj["authority"].get("requirements") or []:
            visible.append(req)
            md_must_contain.append(req["line_id"])
        oq = obj["factual_resolution"]["open_question"]
        for rq in oq.get("recorded_questions") or []:
            visible.append(rq)
        if oq.get("source_line"):
            md_must_contain.append(oq["source_line"]["line_id"])
        for act in obj["operational_choice"].get("related_actions") or []:
            visible.append(act)
            md_must_contain.append(act["line_id"])

        self.assertGreater(len(visible), 0, "expected at least one visible observation")
        for obs_item in visible:
            v, n, ln, lid = obs_item["vault"], obs_item["note"], obs_item["line"], obs_item["line_id"]
            ok, body = client.call("read", {
                "vault": v, "note": n, "lines": [ln, ln], "verbosity": "detailed",
            })
            self.assertTrue(ok, f"reviewer could not inspect {v}:{n}:{ln} #^{lid}: {body}")
            obs_list = body.get("lines") or []
            self.assertEqual(len(obs_list), 1, f"expected 1 observation at {v}:{n}:{ln}")
            obs = obs_list[0]
            self.assertEqual(obs["loc"]["line_id"], lid)
            raw_line = body["text"].removesuffix("\n")
            trimmed = raw_line.lstrip(dp.RUST_SPACE)
            if trimmed.startswith("- "):
                trimmed = trimmed[2:]
            trimmed = trimmed.rstrip(dp.RUST_SPACE)
            self.assertEqual(dp.compute_line_id(trimmed), lid)
            if (v, n) in note_checksums:
                self.assertEqual(body["loc"]["checksum"], note_checksums[(v, n)])
        for lid in md_must_contain:
            self.assertIn(f"#^{lid}", md, f"expected #^{lid} to be inspectable in Markdown")

    def test_01_one_side_repeated_five_times(self):
        before = snapshot_tree(self.root)
        sc = self.info["repeated_five"]
        built = dp.build_bounded_packet(
            self.client("person:maya"),
            sc["note"],
            vault=sc["vault"],
            day="2026-12-03",
            choice="Hold the 2026-12-05 release until platform lead reviews",
            options=["Hold release", "Ship with 30s temporary cap"],
        )
        obj = built["json_obj"]
        md = built["markdown"]

        self.assertEqual(obj["dispute_status"], "unresolved")
        self.assertEqual(obj["coverage"]["status"], "complete")
        self.assertFalse(obj["publication"]["published"])
        self.assertFalse(obj["truncated"])

        sides = obj["factual_resolution"]["sides"]
        self.assertEqual(len(sides), 2)
        side_five = next(s for s in sides if s["claim_count"] == 5)
        side_one = next(s for s in sides if s["claim_count"] == 1)
        self.assertEqual(side_five["repetition_count"], 5)
        self.assertEqual(side_five["distinct_visible_origins"], 1)
        self.assertEqual(len(side_five["repetitions"]), 4)
        self.assertEqual(side_five["representative"]["line_id"], sc["rep1_id"])
        self.assertEqual(side_five["representative"]["provenance"], "stated")
        self.assertEqual(side_five["representative"]["author"]["kind"], "human")
        self.assertEqual(side_one["representative"]["line_id"], sc["side_b_id"])
        self.assertEqual(side_one["distinct_visible_origins"], 1)

        self.assertEqual(obj["authority"]["status"], "recorded")
        self.assertEqual(len(obj["authority"]["requirements"]), 1)
        self.assertIn("person:maya", obj["authority"]["requirements"][0]["text"])
        self.assertEqual(obj["factual_resolution"]["open_question"]["origin"], "recorded_observation")
        self.assertEqual(obj["operational_choice"]["origin"], "caller_supplied")
        self.assertIn("## Requested Operational Choice (Separate from Factual Resolution)", md)
        self.assertIn("## Factual Resolution (Separate from Operational Choice)", md)
        self.assertIn("## Authority Requirements", md)

        self.assert_all_visible_claims_inspectable(built, "person:maya")
        self.assertEqual(before, snapshot_tree(self.root))

    def test_02_shared_flawed_measurement_and_shared_intermediate_warning(self):
        sc = self.info["shared_flawed"]
        built = dp.build_bounded_packet(
            self.client("person:maya"),
            sc["note"],
            vault=sc["vault"],
            day="2026-12-03",
            choice="Keep existing 85C limit with manual watch until probe #4 is replaced",
        )
        obj = built["json_obj"]
        md = built["markdown"]

        self.assertEqual(obj["dispute_status"], "unresolved")
        self.assertEqual(len(obj["factual_resolution"]["sides"]), 2)
        rep_ids = {s["representative"]["line_id"] for s in obj["factual_resolution"]["sides"]}
        self.assertEqual(rep_ids, {sc["cool_a_id"], sc["cool_b_id"]})

        shared = obj["factual_resolution"]["shared_sources"]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["note"], "sources/probe-reading-2026-12-01.md")
        self.assertEqual(len(shared[0]["cited_by_sides"]), 2)
        self.assertTrue(shared[0]["flaw_flagged"])
        self.assertEqual(shared[0]["challenges"][0]["line_id"], sc["flaw_id"])
        self.assertIn("CHALLENGED/FLAWED", md)
        self.assertEqual(obj["authority"]["status"], "not_recorded")
        self.assert_all_visible_claims_inspectable(built, "person:maya")

        # Also verify shared intermediate report warning (Finding #14):
        # Two sides cite Load Digest -> Load Test, and a separate audit warns about Load Digest itself!
        inter_note = self.root / "vaults/team/platform/decisions/digest-dispute.md"
        d_a = "- [decision] Scale pool to 32 workers #stated (by:liam 2026-12-01) src:[[Load Digest]] (2026-12-01)"
        d_a_id = fixtures._line_id(d_a)
        d_b = f"- [contradiction] Cap pool at 16 workers [[Digest Dispute#^{d_a_id}]] #stated (by:maya 2026-12-02) src:[[Load Digest]] (2026-12-02)"
        inter_note.write_text(
            "---\ntitle: Digest Dispute\n---\n# Digest Dispute\n\n## Observations\n" + d_a + "\n" + d_b + "\n",
            encoding="utf-8",
        )
        warn_note = self.root / "vaults/team/platform/reviews/digest-audit.md"
        warn_line = (
            "- [warning] Load Digest mis-transcribed the worker burst count #stated (by:maya 2026-12-03) "
            "src:[[Load Digest]] (2026-12-03)"
        )
        warn_id = fixtures._line_id(warn_line)
        warn_note.write_text(
            "---\ntitle: Digest Audit\n---\n# Digest Audit\n\n## Observations\n" + warn_line + "\n",
            encoding="utf-8",
        )
        built_inter = dp.build_bounded_packet(
            self.client("person:maya"), "decisions/digest-dispute.md", vault="team/platform", day="2026-12-03"
        )
        sh_inter = built_inter["json_obj"]["factual_resolution"]["shared_sources"]
        digest_dep = next((s for s in sh_inter if s["note"] == "reports/load-digest.md"), None)
        self.assertIsNotNone(digest_dep, f"expected shared intermediate Load Digest, got {sh_inter}")
        self.assertTrue(digest_dep["flaw_flagged"])
        self.assertEqual(digest_dep["challenges"][0]["line_id"], warn_id)
        self.assert_all_visible_claims_inspectable(built_inter, "person:maya")

        digest = self.root / "vaults/team/platform/reports/load-digest.md"
        digest_id = fixtures._line_id(digest.read_text().splitlines()[-1])
        objection = (f"- [contradiction] Digest transposed counts [[Load Digest#^{digest_id}]] "
                     "#stated (by:maya 2026-12-03) (unsourced - owner fiat, audit) (2026-12-03)")
        warn_note.write_text(warn_note.read_text().replace(warn_line, objection))
        reviewed = dp.build_packet_data(self.client(), "decisions/digest-dispute.md", vault="team/platform", day="2026-12-03")
        report = next(s for s in reviewed["factual_resolution"]["shared_sources"] if s["note"] == "reports/load-digest.md")
        self.assertEqual([c["line_id"] for c in report["challenges"]], [fixtures._line_id(objection)])

        # The same objection must stay when the shared report is an unsourced owner-fiat
        # summary, which both sides then count as their origin.
        digest_line = digest.read_text().splitlines()[-1]
        fiat_line = ("- [fact] Burst test summary recommends 120s retry window #stated (by:maya 2026-12-01) "
                     "(unsourced - owner fiat, standup summary) (2026-12-01)")
        fiat_objection = objection.replace(digest_id, fixtures._line_id(fiat_line))
        fiat_objection_id = fixtures._line_id(fiat_objection)
        digest.write_text(digest.read_text().replace(digest_line, fiat_line))
        warn_note.write_text(warn_note.read_text().replace(objection, fiat_objection))
        built_fiat = dp.build_bounded_packet(
            self.client(), "decisions/digest-dispute.md", vault="team/platform", day="2026-12-03"
        )
        fiat_obj = built_fiat["json_obj"]
        self.assertEqual(fiat_obj["coverage"]["status"], "complete")
        fiat_sides = fiat_obj["factual_resolution"]["sides"]
        self.assertEqual({s["representative"]["line_id"] for s in fiat_sides}, {d_a_id, fixtures._line_id(d_b)})
        for side in fiat_sides:
            self.assertEqual([o["note"] for o in side["origins"]], ["reports/load-digest.md"])
        fiat_shared = fiat_obj["factual_resolution"]["shared_sources"]
        self.assertEqual([(s["note"], s["dependency_kind"]) for s in fiat_shared], [("reports/load-digest.md", "origin")])
        self.assertEqual(len(fiat_shared[0]["cited_by_sides"]), 2)
        self.assertEqual(
            [(c["line_id"], c["category"], c["note"]) for c in fiat_shared[0]["challenges"]],
            [(fiat_objection_id, "contradiction", "reviews/digest-audit.md")],
        )
        self.assertTrue(fiat_shared[0]["flaw_flagged"])
        self.assertEqual(fiat_obj["factual_resolution"]["source_caveats"], [])
        self.assertIn(
            "`team/platform:reports/load-digest.md` **CHALLENGED/FLAWED**\n"
            f"  - Challenge `team/platform:reviews/digest-audit.md:7 #^{fiat_objection_id}` (contradiction, stated): "
            "`[contradiction] Digest transposed counts ",
            built_fiat["markdown"],
        )
        self.assert_all_visible_claims_inspectable(built_fiat, "person:maya")

        # Cited by one side only, the report's objection is a caveat on that side's source.
        inter_note.write_text(inter_note.read_text().replace(
            d_b, d_b.replace("src:[[Load Digest]]", "src:[[Queue Incident 2026-12-02]] @m1")))
        one_sided = dp.build_bounded_packet(
            self.client(), "decisions/digest-dispute.md", vault="team/platform", day="2026-12-03"
        )
        caveats = one_sided["json_obj"]["factual_resolution"]["source_caveats"]
        self.assertEqual(
            [(c["source"]["note"], [ch["line_id"] for ch in c["challenges"]]) for c in caveats],
            [("reports/load-digest.md", [fiat_objection_id])],
        )
        self.assertIn(f"- Caveat on `team/platform:reports/load-digest.md` at "
                      f"`team/platform:reviews/digest-audit.md:7 #^{fiat_objection_id}` (contradiction)",
                      one_sided["markdown"])

    def test_03_later_withdrawal_build_and_freshness_check(self):
        sc = self.info["later_withdrawal"]
        client = self.client("person:maya")

        built_early = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-02")
        self.assertEqual(built_early["json_obj"]["dispute_status"], "unresolved")
        self.assertEqual(len(built_early["json_obj"]["factual_resolution"]["sides"]), 2)
        self.assert_all_visible_claims_inspectable(built_early, "person:maya")

        pkt_json = Path(self.tmp.name) / "cache.json"
        pkt_md = Path(self.tmp.name) / "cache.md"
        pkt_json.write_text(built_early["json_text"], encoding="utf-8")
        pkt_md.write_text(built_early["markdown"], encoding="utf-8")

        self.assertEqual(dp.check_freshness(client, str(pkt_json), str(pkt_md), "2026-12-02")["status"], "fresh")
        chk_ended = dp.check_freshness(client, str(pkt_json), str(pkt_md), "2026-12-05")
        self.assertEqual(chk_ended["status"], "stale")
        self.assertTrue(any(c["kind"] == "claim_ended" and c["line_id"] == sc["w_b_id"] for c in chk_ended["changes"]))

        built_after_end = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-05")
        self.assertEqual(built_after_end["json_obj"]["dispute_status"], "partially_withdrawn")
        self.assertEqual(built_after_end["json_obj"]["factual_resolution"]["withdrawn"][0]["reason"], "ended")
        self.assert_all_visible_claims_inspectable(built_after_end, "person:maya")

        # Live cross-note withdrawal via note_append on 2026-12-02 (original note checksum unchanged!)
        self.append({
            "vault": sc["vault"],
            "note": "decisions/cache-withdrawal.md",
            "title": "Cache Withdrawal",
            "type": "decision",
            "observations": [{
                "category": "supersedes",
                "text": f"Withdrawing shared Redis objection [[Cache Policy#^{sc['w_b_id']}]]",
                "provenance": "stated",
                "unsourced": "platform sync 2026-12-02",
                "date": "2026-12-02",
            }],
        })
        chk_cross = dp.check_freshness(client, str(pkt_json), str(pkt_md), "2026-12-02")
        self.assertEqual(chk_cross["status"], "stale")
        self.assertTrue(any(c["kind"] in ("claim_superseded", "new_linked_note") for c in chk_cross["changes"]))

        built_one_side_sup = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-02")
        self.assertEqual(built_one_side_sup["json_obj"]["dispute_status"], "unresolved")
        self.assertTrue(
            any(w["line_id"] == sc["w_b_id"] and w["reason"] == "superseded"
                for w in built_one_side_sup["json_obj"]["factual_resolution"]["withdrawn"])
        )

    def test_04_missing_source_negative_control_and_access_boundaries(self):
        sc = self.info["missing_source"]
        liam = self.client("person:liam")
        built = dp.build_bounded_packet(liam, sc["note"], vault=sc["vault"], day="2026-12-03")
        obj = built["json_obj"]
        md = built["markdown"]

        self.assertEqual(obj["dispute_status"], "unresolved")
        self.assertEqual(len(obj["factual_resolution"]["sides"]), 3)
        self.assertEqual(obj["coverage"]["missing_or_inaccessible_sources"][0]["target"], "Missing Telemetry 2026-12-01")
        self.assertIn(sc["ms_c_id"], obj["coverage"]["no_evidence_claims"][0])
        self.assert_all_visible_claims_inspectable(built, "person:liam")

        # Creating the previously missing source (on Claim 2 of 3!) must be caught by freshness check!
        ms_json = Path(self.tmp.name) / "ms.json"
        ms_json.write_text(built["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(liam, str(ms_json), check_day="2026-12-03")["status"], "fresh")
        (self.root / "vaults/team/platform/sources/missing-telemetry-2026-12-01.md").write_text(
            "---\ntitle: Missing Telemetry 2026-12-01\n---\n# Missing Telemetry 2026-12-01\nm4 Forensics log.\n",
            encoding="utf-8",
        )
        self.assertEqual(dp.check_freshness(liam, str(ms_json), check_day="2026-12-03")["status"], "stale")

        # Negative control with an extra compatible [fact] MUST still return no_disagreement_found (Finding #9 & #24)
        settled_path = self.root / "vaults/team/platform/decisions/settled-port.md"
        settled_path.write_text(
            settled_path.read_text(encoding="utf-8")
            + "- [fact] Metrics are collected every 60 seconds #stated (by:liam 2026-12-01) "
            "src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)\n",
            encoding="utf-8",
        )
        neg = dp.build_bounded_packet(
            liam, self.info["no_disagreement"]["note"], vault=self.info["no_disagreement"]["vault"], day="2026-12-03"
        )
        self.assertEqual(neg["json_obj"]["dispute_status"], "no_disagreement_found")
        self.assertEqual(neg["json_obj"]["coverage"]["status"], "complete")
        # Round 3 Finding #9: log-retention.md's policy objections citing Cost Sheet MUST NOT leak as source_caveats!
        self.assertEqual(neg["json_obj"]["factual_resolution"]["source_caveats"], [])
        self.assertIn("No Visible Disagreement Found", neg["markdown"])
        self.assertNotIn("Unresolved Disagreement", neg["markdown"])

        with settled_path.open("a", encoding="utf-8") as handle:
            handle.write("- [decision] Use port 9443 #stated (by:maya 2026-12-01) "
                         "src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)\n")
        dispute = dp.build_packet_data(liam, self.info["no_disagreement"]["note"], vault="team/platform", day="2026-12-03")
        self.assertEqual(dispute["dispute_status"], "unresolved")
        self.assertTrue(any("cost-sheet" in src["note"] for src in dispute["factual_resolution"]["shared_sources"]))
        self.assertEqual(dispute["factual_resolution"]["source_caveats"], [])
        self.assertFalse(any(src["challenges"] for src in dispute["factual_resolution"]["shared_sources"]))

        # Access boundary: liam cannot see team/security or person/maya, and restricted vs missing look identical
        self.assertNotIn("team/security", obj["access"]["visible_vaults"])
        self.assertNotIn("person/maya", obj["access"]["visible_vaults"])
        with self.assertRaises(dp.PacketError) as cm_restricted:
            dp.build_bounded_packet(
                liam, self.info["restricted"]["note"], vault=self.info["restricted"]["vault"], day="2026-12-03"
            )
        with self.assertRaises(dp.PacketError) as cm_missing:
            dp.build_bounded_packet(
                liam, "decisions/no-such-note.md", vault="team/platform", day="2026-12-03"
            )
        self.assertIn("is unavailable to this caller (missing, unreadable, or outside visible vaults).", str(cm_restricted.exception))
        self.assertIn("is unavailable to this caller (missing, unreadable, or outside visible vaults).", str(cm_missing.exception))

        # Cross-caller check: Maya's team/platform packet checks fresh for Liam; Maya's team/security packet is unverifiable for Liam
        maya_plat = dp.build_bounded_packet(
            self.client("person:maya"), self.info["shared_flawed"]["note"], vault="team/platform", day="2026-12-03"
        )
        mp_json = Path(self.tmp.name) / "mp.json"
        mp_md = Path(self.tmp.name) / "mp.md"
        mp_json.write_text(maya_plat["json_text"], encoding="utf-8")
        mp_md.write_text(maya_plat["markdown"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(liam, str(mp_json), str(mp_md), "2026-12-03")["status"], "fresh")

        maya_sec = dp.build_bounded_packet(
            self.client("person:maya"), self.info["restricted"]["note"], vault="team/security", day="2026-12-03"
        )
        sec_json = Path(self.tmp.name) / "sec.json"
        sec_json.write_text(maya_sec["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(liam, str(sec_json), check_day="2026-12-03")["status"], "unverifiable")

    def test_05_tiny_byte_budget_caller_question_single_side_caveat_and_repetition_expiry(self):
        sc_rep = self.info["repeated_five"]
        client = self.client("person:maya")

        # Add a single-side warning on Queue Incident AND a dated expiry on one of the 4 weaker repetitions
        # to verify Findings #4 & #16 under tight byte budgets!
        retry_path = self.root / "vaults/team/platform/decisions/retry-window.md"
        text = retry_path.read_text(encoding="utf-8")
        text = text.replace(
            "- [fact] Raise the worker retry window to 120 seconds #hunch",
            "- [fact] @effective[2026-12-01,2026-12-04) Raise the worker retry window to 120 seconds #hunch",
        )
        retry_path.write_text(text, encoding="utf-8")
        (self.root / "vaults/team/platform/reviews/queue-caveat.md").write_text(
            "---\ntitle: Queue Caveat\n---\n# Queue Caveat\n\n## Observations\n"
            "- [warning] Queue incident sample excluded weekend burst traffic #stated (by:liam 2026-12-03) "
            "src:[[Queue Incident 2026-12-02]] @m1 (2026-12-03)\n",
            encoding="utf-8",
        )

        decisive_q = (
            "Should the worker retry window be raised to 120 seconds under normal traffic "
            "or kept at 30 seconds during a downstream blackout?"
        )
        md_cap = 1350
        json_cap = 5200
        tight = dp.build_bounded_packet(
            client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
            question=decisive_q, choice="Hold 2026-12-05 release",
            md_budget=md_cap, json_budget=json_cap,
        )
        self.assertLessEqual(len(tight["markdown"].encode("utf-8")), md_cap)
        self.assertLessEqual(len(tight["json_text"].encode("utf-8")), json_cap)
        parsed = json.loads(tight["json_text"])
        self.assertTrue(parsed["truncated"])
        self.assertEqual(len(parsed["factual_resolution"]["sides"]), 2)
        # Complete caller-supplied question (including final clause!) AND single-side caveat MUST survive!
        self.assertIn("during a downstream blackout?", tight["markdown"])
        self.assertEqual(parsed["factual_resolution"]["open_question"]["text"], decisive_q)
        self.assertGreaterEqual(len(parsed["factual_resolution"]["source_caveats"]), 1)
        self.assertIn("reviews/queue-caveat.md", tight["markdown"])
        self.assert_all_visible_claims_inspectable(tight, "person:maya")

        # Exact boundary check: 1 byte below minimal Markdown or JSON fails closed!
        with self.assertRaises(dp.BudgetError):
            dp.build_bounded_packet(
                client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
                question=decisive_q, choice="Hold 2026-12-05 release",
                md_budget=tight["markdown_bytes"] - 1, json_budget=json_cap,
            )

        # Freshness check on the COMPACT tiny-budget packet detects expiry of the collapsed repetition on Dec 5!
        tiny_json = Path(self.tmp.name) / "tiny.json"
        tiny_md = Path(self.tmp.name) / "tiny.md"
        tiny_json.write_text(tight["json_text"], encoding="utf-8")
        tiny_md.write_text(tight["markdown"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(tiny_json), str(tiny_md), "2026-12-03")["status"], "fresh")
        stale_rep = dp.check_freshness(client, str(tiny_json), str(tiny_md), "2026-12-05")
        self.assertEqual(stale_rep["status"], "stale")

        # Impossibly tiny budget (300 B) fails closed
        with self.assertRaises(dp.BudgetError):
            dp.build_bounded_packet(
                client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
                md_budget=300, json_budget=300,
            )

    def test_compact_endorsement_expiry_and_failed_links_before_budget(self):
        sc = self.info["repeated_five"]
        client = self.client()
        note = self.root / "vaults" / sc["vault"] / sc["note"]
        weak = next(line for line in note.read_text().splitlines() if "#hunch" in line)
        weak_id = fixtures._line_id(weak)
        endorsement = (f"- [endorsed] @effective[2026-12-03,2026-12-04) I agree [[Retry Window#^{weak_id}]] "
                       "#stated (by:maya 2026-12-03) (unsourced - owner fiat, triage) (2026-12-03)")
        with note.open("a") as handle:
            handle.write(endorsement + "\n")
        raw = dp.build_packet_data(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        md_limit = len(dp.render_markdown_stage(raw, 5)[0].encode())
        with self.assertRaisesRegex(dp.BudgetError, r"requires (\d+) bytes") as caught:
            dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03",
                                    md_budget=md_limit, json_budget=1000)
        json_limit = int(re.search(r"requires (\d+) bytes", str(caught.exception))[1])
        built = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03",
                                        md_budget=md_limit, json_budget=json_limit)
        self.assertNotIn("endorsement_count", built["json_obj"]["factual_resolution"]["sides"][0])
        tracked = next(c for c in built["json_obj"]["freshness"]["active_claims"] if c["line_id"] == weak_id)
        self.assertEqual(tracked["endorsements"][0]["line_id"], fixtures._line_id(endorsement))
        saved = Path(self.tmp.name) / "approval.json"
        saved.write_text(built["json_text"])
        self.assertEqual(dp.check_freshness(client, saved, check_day="2026-12-03")["status"], "fresh")
        expired = dp.check_freshness(client, saved, check_day="2026-12-05")
        self.assertEqual(expired["status"], "stale")
        self.assertTrue(any(c["kind"] == "endorsements_changed" and c["line_id"] == weak_id for c in expired["changes"]))

        def broken_links(tool, args):
            if tool == "links" and args["direction"] == "in":
                return False, {"error": {"code": "timeout"}}
            return client.call(tool, args)

        check = dp.check_freshness(FakeClient(broken_links), saved, check_day="2026-12-03")
        self.assertEqual(check["status"], "unverifiable")
        self.assertEqual(check["reason"], "incomplete_verification")
        changed = built["json_obj"]
        changed["access"]["caller"] = ["person:liam"]
        saved.write_text(json.dumps(changed))
        self.assertEqual(dp.check_freshness(client, saved, check_day="2026-12-03")["reason"], "invalid_access")

    def test_missing_one_of_two_source_links(self):
        sc = self.info["repeated_five"]
        client = self.client()
        for path in (sc["note"], "reports/load-digest.md"):
            note = self.root / "vaults" / sc["vault"] / path
            text = note.read_text()
            # Add an independent citation to a repetition or to its digest.
            marker = "(by:scout 2026-12-01) src:[[Load Test 2026-12-01]] @m1"
            note.write_text(text.replace(marker, marker + " src:[[Cost Sheet 2026-12-01]] @m1"))
            complete = dp.build_packet_data(client, sc["note"], vault=sc["vault"], day="2026-12-03")
            self.assertEqual(complete["coverage"]["status"], "complete")
            dropped = []

            def omit_one(tool, args):
                ok, result = client.call(tool, args)
                if tool == "links" and args["note"] == path and args["direction"] == "out":
                    for edge in list(result.get("edges", [])):
                        if edge.get("name") == "src" and "cost-sheet" in edge["to"]["note"]:
                            result["edges"].remove(edge)
                            dropped.append(edge)
                return ok, result

            partial = dp.build_packet_data(FakeClient(omit_one), sc["note"], vault=sc["vault"], day="2026-12-03")
            self.assertTrue(dropped, path)
            self.assertIn("resolved_source_edge_missing", {g["code"] for g in partial["coverage"]["gaps"]})
            self.assertEqual(partial["coverage"]["status"], "incomplete")
            note.write_text(text)

    def test_incomplete_coverage_beside_visible_conflict_stays_unresolved(self):
        client = self.client()

        def failing_links(matches):
            failed = []

            def handler(tool, args):
                if tool == "links" and matches(args):
                    failed.append((args["note"], args.get("line_id"), args["direction"]))
                    return False, {"error": {"code": "timeout", "message": "links timed out"}}
                return client.call(tool, args)

            return FakeClient(handler), failed

        # 1. A source's links call times out. Both sides were read, so the conflict is
        #    visible: the status stays `unresolved` and the coverage says what is missing.
        sc = self.info["repeated_five"]
        complete = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        self.assertEqual(
            (complete["json_obj"]["coverage"]["status"], complete["json_obj"]["dispute_status"]),
            ("complete", "unresolved"),
        )
        source_timeout, failed = failing_links(lambda args: args["note"].startswith("sources/"))
        built = dp.build_bounded_packet(source_timeout, sc["note"], vault=sc["vault"], day="2026-12-03")
        obj, md = built["json_obj"], built["markdown"]
        self.assertEqual(
            sorted(set(failed)),
            [("sources/load-test-2026-12-01.md", None, "in"), ("sources/queue-incident-2026-12-02.md", None, "in")],
        )
        self.assertEqual(obj["coverage"]["status"], "incomplete")
        self.assertEqual(
            obj["coverage"]["gaps"],
            [{"code": "links_failed", "detail": f"team/platform:{note}"} for note, _, _ in sorted(set(failed))],
        )
        self.assertEqual(obj["dispute_status"], "unresolved")
        self.assertEqual(obj["factual_resolution"]["status"], "unresolved")
        self.assertEqual(obj["factual_resolution"]["notice"], dp.STATUS_NOTICES["unresolved"])
        self.assertEqual(
            {s["representative"]["line_id"]: s["claim_count"] for s in obj["factual_resolution"]["sides"]},
            {sc["rep1_id"]: 5, sc["side_b_id"]: 1},
        )
        self.assertIn("# Human Review Packet: Unresolved Disagreement (2026-12-03)", md)
        self.assertIn("Coverage: `incomplete`.", md)
        self.assertIn("- Dispute status: `unresolved`", md)
        self.assertIn("- Gaps: `links_failed`, `links_failed`", md)
        self.assertNotIn("Disagreement Status Unknown", md)
        self.assert_all_visible_claims_inspectable(built)
        # The smallest packet keeps both statements too.
        small = dp.render_markdown_stage(dp.build_packet_data(
            source_timeout, sc["note"], vault=sc["vault"], day="2026-12-03"), 5)[0]
        self.assertIn("# Dispute Packet (2026-12-03) — Unresolved Disagreement", small)
        self.assertIn("Coverage: `incomplete`", small)
        self.assertIn("- Gaps: `links_failed`, `links_failed`", small)
        # A packet with gaps is never fresh: neither while the source still fails nor afterwards.
        saved = Path(self.tmp.name) / "incomplete.json"
        saved.write_text(built["json_text"], encoding="utf-8")
        still_failing = dp.check_freshness(source_timeout, str(saved), check_day="2026-12-03")
        self.assertEqual((still_failing["status"], still_failing["reason"]), ("unverifiable", "incomplete_verification"))
        self.assertEqual(dp.check_freshness(client, str(saved), check_day="2026-12-03")["status"], "unverifiable")

        # 2. Discovery itself is incomplete and nothing read shows a conflict: no negative
        #    result, no settlement and no dispute may be reported.
        calm = self.info["no_disagreement"]
        negative = dp.build_bounded_packet(client, calm["note"], vault=calm["vault"], day="2026-12-03")
        self.assertEqual(
            (negative["json_obj"]["coverage"]["status"], negative["json_obj"]["dispute_status"]),
            ("complete", "no_disagreement_found"),
        )
        discovery_timeout, failed = failing_links(lambda args: args["note"] == calm["note"])
        unknown = dp.build_bounded_packet(discovery_timeout, calm["note"], vault=calm["vault"], day="2026-12-03")
        self.assertTrue(failed)
        self.assertEqual(unknown["json_obj"]["coverage"]["status"], "incomplete")
        self.assertEqual({g["code"] for g in unknown["json_obj"]["coverage"]["gaps"]}, {"links_failed"})
        self.assertEqual(unknown["json_obj"]["dispute_status"], "incomplete_cannot_determine")
        self.assertEqual(unknown["json_obj"]["factual_resolution"]["sides"], [])
        self.assertIn("Incomplete Coverage — Disagreement Status Unknown", unknown["markdown"])
        self.assertNotIn("Unresolved Disagreement", unknown["markdown"])
        self.assertNotIn("No Visible Disagreement Found", unknown["markdown"])

    def test_mixed_citations_rank_below_complete_twin_and_stay_qualified(self):
        client = self.client()
        note = self.root / "vaults/team/platform/decisions/image-pin.md"
        full = ("- [decision] Pin the base image digest #stated (by:liam 2026-12-01) "
                "src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)")
        # The newer twin adds a citation that does not resolve.
        mixed = ("- [decision] Pin the base image digest #stated (by:liam 2026-12-02) "
                 "src:[[Cost Sheet 2026-12-01]] @m1 src:[[Missing Scan 2026-12-02]] @m1 (2026-12-02)")
        full_id, mixed_id = fixtures._line_id(full), fixtures._line_id(mixed)
        other = (f"- [contradiction] Track the latest base image tag [[Image Pin#^{full_id}]] "
                 "#stated (by:maya 2026-12-02) src:[[Queue Incident 2026-12-02]] @m1 (2026-12-02)")
        header = "---\ntitle: Image Pin\n---\n# Image Pin\n\n## Observations\n"

        def pinned_side(lines, **budgets):
            note.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
            built = dp.build_bounded_packet(client, "decisions/image-pin.md", vault="team/platform",
                                            day="2026-12-03", **budgets)
            sides = built["json_obj"]["factual_resolution"]["sides"]
            self.assertEqual(len(sides), 2)
            return built, next(s for s in sides if s["claim_count"] == 2)

        def claim_line(markdown, lid):
            # The line that presents the claim, not one that only mentions its reference.
            found = [line for line in markdown.splitlines() if re.search(rf"#\^{lid}` (\| )?stated ", line)]
            self.assertEqual(len(found), 1, markdown)
            return found[0]

        for order in ([full, mixed, other], [mixed, full, other]):
            with self.subTest(first=fixtures._line_id(order[0])):
                built, side = pinned_side(order)
                rep, twin = side["representative"], side["repetitions"][0]
                # Equal provenance, human backing and verified origins: only the citations differ.
                for claim in (rep, twin):
                    self.assertEqual(claim["provenance"], "stated")
                    self.assertEqual(claim["author"]["kind"], "human")
                    self.assertEqual([o["note"] for o in claim["origins"]], ["sources/cost-sheet-2026-12-01.md"])
                self.assertEqual((rep["line_id"], rep["evidence_status"]), (full_id, "resolved"))
                self.assertEqual((twin["line_id"], twin["evidence_status"]), (mixed_id, "partially_resolved"))
                self.assertGreater(twin["date"], rep["date"])
                self.assertEqual(side["distinct_visible_origins"], 1)
                self.assertEqual([m["target"] for m in side["missing_sources"]], ["Missing Scan 2026-12-02"])
                mixed_md = claim_line(built["markdown"], mixed_id)
                self.assertIn("evidence:partially_resolved", mixed_md)
                self.assertIn("missing-source:`Missing Scan 2026-12-02`", mixed_md)
                self.assert_all_visible_claims_inspectable(built)

        # A #stated mixed claim still outranks an #inferred twin with complete citations.
        # As the representative it must stay qualified at every size of both outputs.
        weaker = full.replace("#stated (by:liam 2026-12-01)", "#inferred (by:scout 2026-12-01)")
        other_mixed = other.replace(full_id, mixed_id)
        note.write_text(header + "\n".join([weaker, mixed, other_mixed]) + "\n", encoding="utf-8")
        raw = dp.build_packet_data(client, "decisions/image-pin.md", vault="team/platform", day="2026-12-03")
        smallest_md = len(dp.render_markdown_stage(raw, 5)[0].encode("utf-8"))
        with self.assertRaisesRegex(dp.BudgetError, r"requires (\d+) bytes") as caught:
            dp.build_bounded_packet(client, "decisions/image-pin.md", vault="team/platform", day="2026-12-03",
                                    md_budget=smallest_md, json_budget=1000)
        smallest_json = int(re.search(r"requires (\d+) bytes", str(caught.exception))[1])
        for budgets in ({}, {"md_budget": smallest_md, "json_budget": smallest_json}):
            with self.subTest(budgets=budgets):
                built, side = pinned_side([weaker, mixed, other_mixed], **budgets)
                rep = side["representative"]
                self.assertEqual((rep["line_id"], rep["evidence_status"]), (mixed_id, "partially_resolved"))
                self.assertEqual(built["json_obj"]["truncated"], bool(budgets))
                rep_md = claim_line(built["markdown"], mixed_id)
                self.assertRegex(rep_md, r"\b(ev|evidence):partially_resolved\b")
                self.assertNotRegex(rep_md, r"\b(ev|evidence):resolved\b")
                self.assertEqual(
                    [m["target"] for m in built["json_obj"]["coverage"]["missing_or_inaccessible_sources"]],
                    ["Missing Scan 2026-12-02"],
                )
                saved = Path(self.tmp.name) / f"mixed-{len(budgets)}.json"
                saved_md = Path(self.tmp.name) / f"mixed-{len(budgets)}.md"
                saved.write_text(built["json_text"], encoding="utf-8")
                saved_md.write_text(built["markdown"], encoding="utf-8")
                self.assertEqual(dp.check_freshness(client, str(saved), str(saved_md), "2026-12-03")["status"], "fresh")

    def test_06_no_auto_publication_vault_write_refusal_tamper_and_terminal_escaping(self):
        sc = self.info["repeated_five"]
        out_md = Path(self.tmp.name) / "review.md"
        out_json = Path(self.tmp.name) / "review.json"
        base_argv = [
            "build", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
            "--vault", sc["vault"], "--note", sc["note"], "--on", "2026-12-03",
        ]

        # Preview writes nothing
        buf = io.StringIO()
        self.assertEqual(dp.main(base_argv, stdout=buf, stderr=io.StringIO()), 0)
        pair_digest = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("Pair digest:")).split()[-1]

        # Refuses writing inside the Exograph root OR via a symlink into vaults/ (Finding #6)
        in_vault = self.root / "vaults/team/platform/leaked.md"
        err_buf = io.StringIO()
        self.assertEqual(
            dp.main(base_argv + ["--out-md", str(in_vault), "--approve", pair_digest], stdout=io.StringIO(), stderr=err_buf),
            2,
        )
        self.assertFalse(in_vault.exists())
        self.assertIn("inside Exograph root", err_buf.getvalue())

        sym_dir = Path(self.tmp.name) / "sym_vault"
        os.symlink(self.root / "vaults/team/platform", sym_dir)
        self.assertEqual(
            dp.main(base_argv + ["--out-md", str(sym_dir / "leaked2.md"), "--approve", pair_digest],
                    stdout=io.StringIO(), stderr=io.StringIO()),
            2,
        )
        self.assertFalse((self.root / "vaults/team/platform/leaked2.md").exists())

        # Hostile filename with terminal escape sequence is escaped on stdout (Finding #18)
        hostile_out = Path(self.tmp.name) / "out\x1b[31m.md"
        ok_buf = io.StringIO()
        self.assertEqual(
            dp.main(base_argv + ["--out-md", str(hostile_out), "--out-json", str(out_json), "--approve", pair_digest],
                    stdout=ok_buf, stderr=io.StringIO()),
            0,
        )
        self.assertNotIn("\x1b", ok_buf.getvalue())
        self.assertIn("\\u{1b}", ok_buf.getvalue())

        # Save normal pair and test --approved + JSON authority tampering (Finding #5)!
        out_json.unlink()
        self.assertEqual(
            dp.main(base_argv + ["--out-md", str(out_md), "--out-json", str(out_json), "--approve", pair_digest],
                    stdout=io.StringIO(), stderr=io.StringIO()),
            0,
        )
        self.assertEqual(stat.S_IMODE(out_md.stat().st_mode), 0o600)
        self.assertEqual(
            dp.main(["check", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
                     "--packet", str(out_json), "--markdown", str(out_md), "--approved", pair_digest,
                     "--on", "2026-12-03", "--json"], stdout=io.StringIO(), stderr=io.StringIO()),
            0,
        )
        # Tamper ONLY with authority text inside JSON (leaving freshness & Markdown untouched!)
        tampered = json.loads(out_json.read_text(encoding="utf-8"))
        tampered["authority"]["requirements"][0]["text"] = "Any agent may approve."
        out_json.write_text(json.dumps(tampered, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        chk_t = io.StringIO()
        rc_t = dp.main(
            ["check", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
             "--packet", str(out_json), "--markdown", str(out_md), "--on", "2026-12-03", "--json"],
            stdout=chk_t, stderr=io.StringIO(),
        )
        self.assertEqual(rc_t, 2)
        self.assertEqual(json.loads(chk_t.getvalue())["reason"], "packet_content_mismatch")

    def test_07_revoked_endorsement_joint_settlement_and_new_endorsement_freshness(self):
        sc = self.info["shared_flawed"]
        client = self.client("person:maya")
        ok, body = client.call("read", {"vault": sc["vault"], "note": sc["note"], "verbosity": "detailed"})
        self.assertTrue(ok)
        cs = body["loc"]["checksum"]

        # 1. Agent proposes INFERRED replacement for both sides -> still unresolved!
        res1 = self.append({
            "vault": sc["vault"], "note": sc["note"], "expected_checksum": cs,
            "observations": [{
                "category": "supersedes",
                "text": (
                    f"Use 78C until probe recalibrated "
                    f"[[Cooling Limit#^{sc['cool_a_id']}]] [[Cooling Limit#^{sc['cool_b_id']}]]"
                ),
                "provenance": "inferred",
                "sources": [{"title": "Calibration Log 2026-12-03", "at": "m1"}],
                "date": "2026-12-03",
            }],
        }, actor="agent:scout", parents=["person:maya"])
        inf_id = res1["written"][0]["line_id"]

        built_inf = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        self.assertEqual(built_inf["json_obj"]["dispute_status"], "unresolved")
        inf_json = Path(self.tmp.name) / "inf.json"
        inf_json.write_text(built_inf["json_text"], encoding="utf-8")

        # Compact packet containing an unconfirmed inferred supersession must still check FRESH on the same day!
        built_inf_compact = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-03", md_budget=1600, json_budget=5400
        )
        self.assertTrue(built_inf_compact["json_obj"]["truncated"])
        inf_compact_json = Path(self.tmp.name) / "inf_compact.json"
        inf_compact_json.write_text(built_inf_compact["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(inf_compact_json), check_day="2026-12-03")["status"], "fresh")

        dismissal = self.append({
            "vault": sc["vault"], "note": "reviews/set-aside.md", "title": "Set Aside",
            "observations": [dict(category="endorsed", text=f"Dismissed [[Cooling Limit#^{inf_id}]]",
                                  provenance="stated", unsourced="review", date="2026-12-03")],
        }, actor="person:maya")
        dismissed = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        self.assertEqual(dismissed["json_obj"]["dispute_status"], "unresolved")

        # 2. Human endorses the inferred replacement in a SEPARATE note (original note checksum unchanged!)
        #    -> freshness check MUST return stale (Finding #8), and rebuild MUST be resolved_by_supersession!
        res2 = self.append({
            "vault": sc["vault"], "note": "reviews/cooling-endorse.md", "title": "Cooling Endorse",
            "observations": [{
                "category": "endorsed",
                "text": f"Confirmed 78C interim limit [[Cooling Limit#^{inf_id}]]",
                "provenance": "stated",
                "unsourced": "thermal sign-off 2026-12-03",
                "date": "2026-12-03",
            }],
        }, actor="person:maya")
        end_id = res2["written"][0]["line_id"]
        end_cs = res2["checksum"]

        self.assertEqual(dp.check_freshness(client, str(inf_json), check_day="2026-12-03")["status"], "stale")
        built_endorsed = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        self.assertEqual(built_endorsed["json_obj"]["dispute_status"], "resolved_by_supersession")
        # Round 3 Finding #16: status-accurate factual_resolution.notice (not "remains open")!
        self.assertIn("superseded", built_endorsed["json_obj"]["factual_resolution"]["notice"].lower())
        self.assertNotIn("remains open", built_endorsed["json_obj"]["factual_resolution"]["notice"].lower())

        # Correcting review history adds no competing claim, even in a focused packet.
        self.append({
            "vault": sc["vault"], "note": "reviews/set-aside.md", "expected_checksum": dismissal["checksum"],
            "observations": [dict(category="supersedes", text=f"Withdrawn [[Set Aside#^{dismissal['written'][0]['line_id']}]]",
                                  provenance="stated", unsourced="review", date="2026-12-03")],
        }, actor="person:maya")
        focus = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], line_id=inf_id, day="2026-12-03")
        self.assertEqual(focus["json_obj"]["dispute_status"], "resolved_by_supersession")

        other = self.append({
            "vault": sc["vault"], "note": "reviews/other.md", "title": "Other",
            "observations": [dict(category="fact", text="Gate 3", provenance="stated",
                                  unsourced="review", date="2026-12-03")],
        })["written"][0]["line_id"]
        self.append({
            "vault": sc["vault"], "note": "reviews/edited.md", "title": "Edited",
            "observations": [dict(category="endorsed", provenance="stated", unsourced="review",
                                  text=f"Dismissed [[Cooling Limit#^{inf_id}]] [[Other#^{other}]]",
                                  date="2026-12-03")],
        })
        focus = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], line_id=inf_id, day="2026-12-03")
        self.assertEqual(focus["json_obj"]["dispute_status"], "resolved_by_supersession")

        # 3. Later stated line withdraws that human endorsement (Finding #7):
        #    original claims MUST become active/unresolved again (withdrawn endorsement never confirms)!
        self.append({
            "vault": sc["vault"], "note": "reviews/cooling-endorse.md", "expected_checksum": end_cs,
            "observations": [{
                "category": "supersedes",
                "text": f"Withdrawing endorsement pending second sensor [[Cooling Endorse#^{end_id}]]",
                "provenance": "stated",
                "unsourced": "thermal review 2026-12-04",
                "date": "2026-12-04",
            }],
        }, actor="person:maya")
        built_revoked = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-04")
        obj_rev = built_revoked["json_obj"]
        self.assertEqual(obj_rev["dispute_status"], "unresolved")
        active_ids = {c["line_id"] for c in obj_rev["freshness"]["active_claims"]}
        self.assertIn(sc["cool_a_id"], active_ids)
        self.assertIn(sc["cool_b_id"], active_ids)

        # 4. Joint stated supersession of cool_a and cool_b while inf_id (inferred alternative) remains active:
        #    cool_a and cool_b are withdrawn, yet dispute_status stays unresolved because inf_id still competes!
        ok2, body2 = client.call("read", {"vault": sc["vault"], "note": sc["note"], "verbosity": "detailed"})
        self.assertTrue(ok2)
        self.append({
            "vault": sc["vault"], "note": sc["note"], "expected_checksum": body2["loc"]["checksum"],
            "observations": [{
                "category": "supersedes",
                "text": (
                    f"Hold 80C pending probe recalibration "
                    f"[[Cooling Limit#^{sc['cool_a_id']}]] [[Cooling Limit#^{sc['cool_b_id']}]]"
                ),
                "provenance": "stated",
                "sources": [{"title": "Calibration Log 2026-12-03", "at": "m1"}],
                "date": "2026-12-05",
            }],
        }, actor="person:maya")
        built_partial = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-05")
        obj_p = built_partial["json_obj"]
        self.assertEqual(obj_p["dispute_status"], "unresolved")
        w_ids = {w["line_id"] for w in obj_p["factual_resolution"]["withdrawn"]}
        self.assertIn(sc["cool_a_id"], w_ids)
        self.assertIn(sc["cool_b_id"], w_ids)

    def test_08_focused_cross_note_repetition_disputed_authority_and_expiry(self):
        client = self.client("person:maya")
        # 1. Focused --line-id on copy 1 must still discover a cross-note objection targeting copy 2 (Finding #10)!
        p_note = self.root / "vaults/team/platform/decisions/two-copies.md"
        c1 = "- [decision] Freeze schema changes #stated (by:liam 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        c2 = "- [decision] Freeze schema changes #inferred (by:scout 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        c1_id = fixtures._line_id(c1)
        c2_id = fixtures._line_id(c2)
        p_note.write_text(
            "---\ntitle: Two Copies\n---\n# Two Copies\n\n## Observations\n" + c1 + "\n" + c2 + "\n",
            encoding="utf-8",
        )
        obj_note = self.root / "vaults/team/platform/reviews/copy2-objection.md"
        o_line = f"- [contradiction] Allow additive migrations [[Two Copies#^{c2_id}]] #stated (by:maya 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        o_id = fixtures._line_id(o_line)
        obj_note.write_text(
            "---\ntitle: Copy2 Objection\n---\n# Copy2 Objection\n\n## Observations\n" + o_line + "\n",
            encoding="utf-8",
        )
        focused = dp.build_bounded_packet(
            client, "decisions/two-copies.md", vault="team/platform", line_id=c1_id, day="2026-12-03"
        )
        self.assertEqual(focused["json_obj"]["dispute_status"], "unresolved")
        rep_ids = {s["representative"]["line_id"] for s in focused["json_obj"]["factual_resolution"]["sides"]}
        self.assertIn(o_id, rep_ids)

        # 2. Contradicted [authority] stays in authority.requirements with status "disputed" (Finding #12)
        #    AND authority @effective expiry makes check return stale (Finding #13)!
        auth_note = self.root / "vaults/team/platform/decisions/auth-dispute.md"
        a_rule = (
            "- [authority] @effective[2026-12-01,2026-12-04) Only person:maya may approve failover changes "
            "#stated (by:maya 2026-12-01) (unsourced - owner fiat, charter) (2026-12-01)"
        )
        a_rule_id = fixtures._line_id(a_rule)
        a_obj = (
            f"- [contradiction] Team quorum may approve failover changes [[Auth Dispute#^{a_rule_id}]] "
            "#stated (by:liam 2026-12-02) (unsourced - owner fiat, proposal) (2026-12-02)"
        )
        auth_note.write_text(
            "---\ntitle: Auth Dispute\n---\n# Auth Dispute\n\n## Observations\n" + a_rule + "\n" + a_obj + "\n",
            encoding="utf-8",
        )
        built_auth = dp.build_bounded_packet(
            client, "decisions/auth-dispute.md", vault="team/platform", day="2026-12-03"
        )
        self.assertEqual(built_auth["json_obj"]["authority"]["status"], "disputed")
        self.assertEqual(built_auth["json_obj"]["authority"]["requirements"][0]["line_id"], a_rule_id)
        self.assertTrue(built_auth["json_obj"]["authority"]["requirements"][0]["disputed"])

        auth_json = Path(self.tmp.name) / "auth.json"
        auth_json.write_text(built_auth["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(auth_json), check_day="2026-12-03")["status"], "fresh")
        stale_auth = dp.check_freshness(client, str(auth_json), check_day="2026-12-05")
        self.assertEqual(stale_auth["status"], "stale")
        self.assertTrue(any(c["kind"] == "authority_changed" for c in stale_auth["changes"]))

    def test_09_new_single_side_caveat_and_no_cross_note_pointer_bleed(self):
        client = self.client("person:maya")
        sc = self.info["repeated_five"]
        built = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        pkt_json = Path(self.tmp.name) / "rw.json"
        pkt_json.write_text(built["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(pkt_json), check_day="2026-12-03")["status"], "fresh")

        # Add a new warning note citing ONLY Queue Incident (used only by Side 2) -> check MUST return stale (Finding #15)!
        (self.root / "vaults/team/platform/reviews/queue-warn.md").write_text(
            "---\ntitle: Queue Warn\n---\n# Queue Warn\n\n## Observations\n"
            "- [warning] Queue Incident measurements missed failover burst #stated (by:liam 2026-12-03) "
            "src:[[Queue Incident 2026-12-02]] @m1 (2026-12-03)\n",
            encoding="utf-8",
        )
        self.assertEqual(dp.check_freshness(client, str(pkt_json), check_day="2026-12-03")["status"], "stale")

        # Note B itself also contains a human endorsement explicitly pointing to Note A!
        # Focused build on Note B's decision MUST include Note B's decision and NEVER assign Note A's endorsement (Findings #5 & #17).
        shared_line = "- [decision] Shared identical text #inferred (by:scout 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        shared_id = fixtures._line_id(shared_line)
        (self.root / "vaults/team/platform/decisions/note-a.md").write_text(
            "---\ntitle: Note A\n---\n# Note A\n\n## Observations\n" + shared_line + "\n",
            encoding="utf-8",
        )
        (self.root / "vaults/team/platform/decisions/note-b.md").write_text(
            "---\ntitle: Note B\n---\n# Note B\n\n## Observations\n" + shared_line + "\n"
            f"- [endorsed] Checked A only [[Note A#^{shared_id}]] #stated (by:maya 2026-12-02) (unsourced - owner fiat, review) (2026-12-02)\n"
            f"- [contradiction] Reject B [[Note B#^{shared_id}]] #stated (by:liam 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)\n",
            encoding="utf-8",
        )
        built_b = dp.build_bounded_packet(
            client, "decisions/note-b.md", vault="team/platform", line_id=shared_id, day="2026-12-03"
        )
        found_b = False
        for side in built_b["json_obj"]["factual_resolution"]["sides"]:
            for claim in [side["representative"]] + side["repetitions"]:
                if claim["note"] == "decisions/note-b.md" and claim["line_id"] == shared_id:
                    found_b = True
                    self.assertEqual(claim["endorsements"], [], "Note A endorsement must not bleed onto Note B")
        self.assertTrue(found_b, "expected Note B target claim to be present (non-vacuous check)")

    def test_10_rebuild_determinism_and_replay_parity(self):
        sc = self.info["shared_flawed"]
        client = self.client("person:maya")
        rec_client = fixtures.RecordingClient(client)
        first = dp.build_bounded_packet(
            rec_client, sc["note"], vault=sc["vault"], day="2026-12-03", choice="Keep 85C with watch"
        )
        rec_path = Path(self.tmp.name) / "recording.json"
        rec_path.write_text(json.dumps({"caller": "person:maya", "parents": [], "calls": rec_client.calls}), encoding="utf-8")
        replayed = dp.build_bounded_packet(
            dp.ReplayClient(str(rec_path)), sc["note"], vault=sc["vault"], day="2026-12-03", choice="Keep 85C with watch"
        )
        self.assertEqual(first["markdown"], replayed["markdown"])
        self.assertEqual(first["json_text"], replayed["json_text"])
        self.assertEqual(first["pair_digest"], replayed["pair_digest"])

        # Delete index, rebuild, confirm byte-for-byte identical output
        shutil.rmtree(self.root / "index")
        subprocess.run([self.binary, "sync", "--root", str(self.root), "--no-fetch"], check=True, capture_output=True)
        second = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-03", choice="Keep 85C with watch"
        )
        self.assertEqual(first["markdown"], second["markdown"])
        self.assertEqual(first["json_text"], second["json_text"])
        self.assertEqual(first["pair_digest"], second["pair_digest"])

        other = os.environ.get("EXOGRAPH_COMPARE")
        if other:
            other_root = Path(self.tmp.name) / "comparison"
            fixtures.seed_root(other_root, binary=other, home_dir=self.home)
            compared = dp.build_bounded_packet(
                dp.CallClient(other, str(other_root), "person:maya"), sc["note"], vault=sc["vault"],
                day="2026-12-03", choice="Keep 85C with watch",
            )
            for key in ("markdown", "json_text", "pair_digest"):
                self.assertEqual(first[key], compared[key])

    def test_11_next_day_freshness_md_tamper_symlink_dotdot_and_cross_caller_budget(self):
        sc = self.info["repeated_five"]
        liam = self.client("person:liam")
        maya = self.client("person:maya")

        # 1. Unchanged packet built on Dec 3 MUST check FRESH on Dec 4 (Finding #1)!
        built_liam = dp.build_bounded_packet(liam, sc["note"], vault=sc["vault"], day="2026-12-03")
        jp = Path(self.tmp.name) / "nextday.json"
        mp = Path(self.tmp.name) / "nextday.md"
        jp.write_text(built_liam["json_text"], encoding="utf-8")
        mp.write_text(built_liam["markdown"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(liam, str(jp), str(mp), "2026-12-04")["status"], "fresh")

        # 2. Cross-caller tight budget: liam builds at exact compact JSON size; maya (more vaults!) checks FRESH (Finding #13)
        #    AND compact JSON retains all 5 safety notices (Finding #14)!
        tight_liam = dp.build_bounded_packet(
            liam, sc["note"], vault=sc["vault"], day="2026-12-03",
            choice="Hold release", md_budget=1250, json_budget=4500,
        )
        tobj = tight_liam["json_obj"]
        self.assertTrue(tobj["truncated"])
        self.assertTrue(tobj["access"].get("boundary_notice"))
        self.assertTrue(tobj["publication"].get("notice"))
        self.assertTrue(tobj["factual_resolution"].get("notice"))
        self.assertTrue(tobj["operational_choice"].get("separation_notice"))
        self.assertTrue(tobj["authority"].get("notice"))
        tjp = Path(self.tmp.name) / "tight_liam.json"
        tmp_md = Path(self.tmp.name) / "tight_liam.md"
        tjp.write_text(tight_liam["json_text"], encoding="utf-8")
        tmp_md.write_text(tight_liam["markdown"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(maya, str(tjp), str(tmp_md), "2026-12-03")["status"], "fresh")

        # 3. Coordinated Markdown tamper + updated freshness.markdown_digest MUST return unverifiable (Finding #2)!
        edited_md = built_liam["markdown"].replace("Only person:maya", "Any agent")
        mp.write_text(edited_md, encoding="utf-8")
        edited_json = json.loads(jp.read_text(encoding="utf-8"))
        edited_json["freshness"]["markdown_digest"] = dp.sha256_digest(edited_md.encode("utf-8"))
        jp.write_text(json.dumps(edited_json, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        res_md_tamper = dp.check_freshness(liam, str(jp), str(mp), "2026-12-03")
        self.assertEqual(res_md_tamper["status"], "unverifiable")
        self.assertEqual(res_md_tamper["reason"], "markdown_content_mismatch")

        # 4. Output path using outside/symlink_to_root_subdir/../leaked.md MUST be refused (Finding #3)!
        outside = Path(self.tmp.name) / "outside_dir"
        outside.mkdir()
        sym_sub = outside / "link_into_vault"
        os.symlink(self.root / "vaults/team/platform", sym_sub)
        escape_path = str(sym_sub) + "/../leaked_dotdot.md"
        rc = dp.main(
            ["build", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
             "--vault", sc["vault"], "--note", sc["note"], "--on", "2026-12-03",
             "--out-md", escape_path, "--approve", built_liam["pair_digest"]],
            stdout=io.StringIO(), stderr=io.StringIO(),
        )
        self.assertEqual(rc, 2)
        self.assertFalse((self.root / "vaults/team/leaked_dotdot.md").exists())

    def test_existing_competing_replacements_evaluation(self):
        evaluation = HERE.parents[1] / "eval" / "resolution_cases"
        root = Path(self.tmp.name) / "paint"
        shutil.copytree(evaluation / "root", root)
        subprocess.run([self.binary, "sync", "--root", str(root), "--no-fetch"], check=True, capture_output=True)
        cases = json.loads((evaluation / "cases.json").read_text())

        def ids(names):
            return {cases["lines"][name]["id"].split("#^")[1] for name in names}

        for name, status in (("competing-replacements", "unresolved"),
                             ("competing-replacements-settled", "resolved_by_supersession")):
            with self.subTest(case=name):
                case = next(c for c in cases["cases"] if c["id"] == name)
                client = dp.CallClient(self.binary, str(root), case["as"])
                built = dp.build_bounded_packet(client, "policies/supplies.md", vault="org", day=case["on"])
                self.assertEqual(built["json_obj"]["dispute_status"], status)
                factual = built["json_obj"]["factual_resolution"]
                self.assertEqual({s["representative"]["line_id"] for s in factual["sides"]},
                                 ids(case["expect"]["current"]))
                self.assertEqual({w["line_id"] for w in factual["withdrawn"]}, ids(case["expect"]["previous"]))

    def test_root_and_output_redirect_during_confirmation(self):
        sc = self.info["repeated_five"]
        tmp = Path(self.tmp.name)
        root_link, out_link = tmp / "current", tmp / "destination"
        root_link.symlink_to(self.root)
        out_link.symlink_to(self.home)

        def redirect():
            root_link.unlink()
            root_link.symlink_to(self.home)
            out_link.unlink()
            out_link.symlink_to(self.root)
            return "write\n"

        stream = io.StringIO()
        stream.readline = redirect
        rc = dp.main(["build", "--root", str(root_link), "--binary", self.binary, "--as", "person:maya",
                      "--vault", sc["vault"], "--note", sc["note"], "--on", "2026-12-03",
                      "--out-md", str(out_link / "leak.md")],
                     stdin=stream, stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(rc, 2)
        self.assertFalse((self.root / "leak.md").exists())

    def test_12_focused_disputed_authority_upcoming_objections_warning_withdrawal_and_five_actions(self):
        client = self.client("person:maya")

        # 1. Focused --line-id on a deployment decision still discovers cross-note objection to primary [authority] (Finding #4)!
        dep_note = self.root / "vaults/team/platform/decisions/deploy-gate.md"
        d_a = "- [decision] Deploy Friday #stated (by:liam 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        d_a_id = fixtures._line_id(d_a)
        d_b = f"- [contradiction] Deploy Monday [[Deploy Gate#^{d_a_id}]] #stated (by:maya 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        g_auth = "- [authority] Only person:maya may approve deploy day #stated (by:maya 2026-12-01) (unsourced - owner fiat, charter) (2026-12-01)"
        g_auth_id = fixtures._line_id(g_auth)
        actions = [
            f"- [action] Action step {i} #stated (by:liam 2026-12-01) (unsourced - owner fiat, checklist) (2026-12-01)"
            for i in range(1, 6)
        ]
        dep_note.write_text(
            "---\ntitle: Deploy Gate\n---\n# Deploy Gate\n\n## Observations\n"
            + "\n".join([g_auth, d_a, d_b] + actions) + "\n",
            encoding="utf-8",
        )
        (self.root / "vaults/team/platform/reviews/auth-obj.md").write_text(
            "---\ntitle: Auth Obj\n---\n# Auth Obj\n\n## Observations\n"
            f"- [contradiction] Release rotation may approve deploy day [[Deploy Gate#^{g_auth_id}]] "
            "#stated (by:liam 2026-12-02) (unsourced - owner fiat, proposal) (2026-12-02)\n",
            encoding="utf-8",
        )
        focused = dp.build_bounded_packet(
            client, "decisions/deploy-gate.md", vault="team/platform", line_id=d_a_id, day="2026-12-03"
        )
        self.assertEqual(focused["json_obj"]["authority"]["status"], "disputed")
        # All 5 recorded actions appear in full Markdown without silent truncation (Finding #15)!
        for i in range(1, 6):
            self.assertIn(f"Action step {i}", focused["markdown"])
        self.assertFalse(focused["json_obj"]["truncated"])

        # 2. Upcoming (future) objection must NOT mark authority disputed or single decision partially_withdrawn (Finding #6)!
        fut_note = self.root / "vaults/team/platform/decisions/future-obj.md"
        fa = "- [decision] Keep timeout 10s #stated (by:maya 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        fa_id = fixtures._line_id(fa)
        fauth = "- [authority] Only person:maya approves timeout #stated (by:maya 2026-12-01) (unsourced - owner fiat, charter) (2026-12-01)"
        fauth_id = fixtures._line_id(fauth)
        fobj1 = f"- [contradiction] @effective:2026-12-10 Raise timeout 20s [[Future Obj#^{fa_id}]] #stated (by:liam 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-10)"
        fobj2 = f"- [contradiction] @effective:2026-12-10 Team approves timeout [[Future Obj#^{fauth_id}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, draft) (2026-12-10)"
        fut_note.write_text(
            "---\ntitle: Future Obj\n---\n# Future Obj\n\n## Observations\n"
            + "\n".join([fauth, fa, fobj1, fobj2]) + "\n",
            encoding="utf-8",
        )
        built_fut = dp.build_bounded_packet(client, "decisions/future-obj.md", vault="team/platform", day="2026-12-03")
        self.assertEqual(built_fut["json_obj"]["authority"]["status"], "recorded")
        self.assertEqual(built_fut["json_obj"]["dispute_status"], "no_disagreement_found")
        self.assertEqual(built_fut["json_obj"]["excluded"]["upcoming"], 2)

        # 3. Cross-note withdrawal of a source warning (without directly citing the source!) removes warning & triggers stale (Finding #7)!
        sc_flaw = self.info["shared_flawed"]
        before_w = dp.build_bounded_packet(client, sc_flaw["note"], vault=sc_flaw["vault"], day="2026-12-03")
        self.assertTrue(before_w["json_obj"]["factual_resolution"]["shared_sources"][0]["flaw_flagged"])
        flaw_json = Path(self.tmp.name) / "flaw_before.json"
        flaw_json.write_text(before_w["json_text"], encoding="utf-8")

        self.append({
            "vault": sc_flaw["vault"],
            "note": "reviews/sensor-cleared.md",
            "title": "Sensor Cleared",
            "observations": [{
                "category": "supersedes",
                "text": f"Probe #4 audit retracted after bench recheck [[Sensor Audit#^{sc_flaw['flaw_id']}]]",
                "provenance": "stated",
                "unsourced": "bench recheck 2026-12-03",
                "date": "2026-12-03",
            }],
        }, actor="person:maya")

        # Same-day check on earlier packet MUST return stale, and rebuild MUST drop the withdrawn warning!
        self.assertEqual(dp.check_freshness(client, str(flaw_json), check_day="2026-12-03")["status"], "stale")
        after_w = dp.build_bounded_packet(client, sc_flaw["note"], vault=sc_flaw["vault"], day="2026-12-03")
        self.assertFalse(after_w["json_obj"]["factual_resolution"]["shared_sources"][0]["flaw_flagged"])
        self.assertEqual(after_w["json_obj"]["factual_resolution"]["shared_sources"][0]["challenges"], [])

    def test_13_forged_date_md_tamper_replay_write_refusal_access_tamper_and_utf8_stdout(self):
        client = self.client("person:maya")
        sc_w = self.info["later_withdrawal"]

        # 1. Round 3 Finding #1: Build cache-policy.md on Dec 5, forge both JSON dates to Dec 2,
        #    alter Markdown + update markdown_digest, check on Dec 5 -> MUST return unverifiable!
        built_dec5 = dp.build_bounded_packet(client, sc_w["note"], vault=sc_w["vault"], day="2026-12-05")
        forged_md = built_dec5["markdown"].replace("Use local LRU cache", "Consensus confirmed")
        self.assertNotEqual(forged_md, built_dec5["markdown"])
        forged_obj = json.loads(built_dec5["json_text"])
        forged_obj["target"]["as_of"] = "2026-12-02"
        forged_obj["freshness"]["generated_on"] = "2026-12-02"
        forged_obj["freshness"]["markdown_digest"] = dp.sha256_digest(forged_md.encode("utf-8"))
        fjp = Path(self.tmp.name) / "forged.json"
        fmp = Path(self.tmp.name) / "forged.md"
        fjp.write_text(json.dumps(forged_obj, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        fmp.write_text(forged_md, encoding="utf-8")
        res_forged = dp.check_freshness(client, str(fjp), str(fmp), "2026-12-05")
        self.assertEqual(res_forged["status"], "unverifiable")
        self.assertEqual(res_forged["reason"], "packet_content_mismatch")

        # 2. Round 3 Finding #13: Mutate ONLY access.boundary_notice in a valid saved packet -> unverifiable!
        tampered_bn = json.loads(built_dec5["json_text"])
        tampered_bn["access"]["boundary_notice"] = "All vaults were inspected; consensus confirmed."
        bn_jp = Path(self.tmp.name) / "tampered_bn.json"
        bn_jp.write_text(json.dumps(tampered_bn, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        res_bn = dp.check_freshness(client, str(bn_jp), check_day="2026-12-05")
        self.assertEqual(res_bn["status"], "unverifiable")
        self.assertEqual(res_bn["reason"], "packet_content_mismatch")

        bad_type = json.loads(built_dec5["json_text"])
        side = bad_type["factual_resolution"]["sides"][0]
        self.assertEqual(side["claim_count"], 1)
        side["claim_count"] = True
        bn_jp.write_text(json.dumps(bad_type))
        self.assertEqual(dp.check_freshness(client, bn_jp, check_day="2026-12-05")["reason"], "packet_content_mismatch")

        # 3. Round 3 Finding #2: --replay refuses --out-md / --out-json (inside OR outside root)!
        rec_client = fixtures.RecordingClient(client)
        rec_built = dp.build_bounded_packet(rec_client, sc_w["note"], vault=sc_w["vault"], day="2026-12-03")
        rec_path = Path(self.tmp.name) / "rec.json"
        rec_path.write_text(json.dumps({"caller": "person:maya", "parents": [], "calls": rec_client.calls}), encoding="utf-8")
        in_vault = self.root / "vaults/team/platform/replay_leak.md"
        out_outside = Path(self.tmp.name) / "replay_out.md"
        for flag in ("--out-md", "--out-json"):
            for dest in (in_vault, out_outside):
                rc = dp.main(
                    ["build", "--replay", str(rec_path), "--vault", sc_w["vault"], "--note", sc_w["note"],
                     "--on", "2026-12-03", flag, str(dest), "--approve", rec_built["pair_digest"]],
                    stdout=io.StringIO(), stderr=io.StringIO(),
                )
                self.assertEqual(rc, 2)
                self.assertFalse(dest.exists())

        saved = Path(self.tmp.name) / "saved.json"
        saved.write_text(rec_built["json_text"])
        self.assertEqual(dp.main(["check", "--replay", str(rec_path), "--packet", str(saved), "--on", "2026-12-03"],
                                 stdout=io.StringIO(), stderr=io.StringIO()), 2)
        self.assertEqual(dp.check_freshness(dp.ReplayClient(rec_path), saved, check_day="2026-12-03")["status"], "unverifiable")

        env = dict(os.environ, PYTHONIOENCODING="utf-16")
        for fmt, key in (("markdown", "markdown"), ("json", "json_text")):
            proc = subprocess.run(
                [
                    sys.executable, str(HERE / "dispute_packet.py"), "build",
                    "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
                    "--vault", sc_w["vault"], "--note", sc_w["note"], "--on", "2026-12-05",
                    "--format", fmt,
                ],
                capture_output=True, env=env, check=True,
            )
            self.assertEqual(proc.stdout, built_dec5[key].encode("utf-8"))

    def test_14_focused_action_withdrawal_joint_decision_settlement_linked_authority_and_compact_question_expiry(self):
        client = self.client("person:maya")

        # 1. Round 3 Finding #5: Focused --line-id on a decision in a note with [action] + [supersedes] of that action
        #    MUST NOT turn the action supersession into a competing factual side!
        act_note = self.root / "vaults/team/platform/decisions/action-sup.md"
        dec_line = "- [decision] Deploy Friday #stated (by:maya 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        dec_id = fixtures._line_id(dec_line)
        act_line = "- [action] Notify customers #stated (by:liam 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        act_id = fixtures._line_id(act_line)
        cancel_line = f"- [supersedes] Cancel the notification [[Action Sup#^{act_id}]] #stated (by:liam 2026-12-02) (unsourced - owner fiat, note) (2026-12-02)"
        act_note.write_text(
            "---\ntitle: Action Sup\n---\n# Action Sup\n\n## Observations\n"
            + "\n".join([dec_line, act_line, cancel_line]) + "\n",
            encoding="utf-8",
        )
        built_act = dp.build_bounded_packet(
            client, "decisions/action-sup.md", vault="team/platform", line_id=dec_id, day="2026-12-03"
        )
        self.assertEqual(built_act["json_obj"]["dispute_status"], "no_disagreement_found")
        self.assertEqual(len(built_act["json_obj"]["factual_resolution"]["sides"]), 1)

        # 2. Round 3 Finding #6: Two independent [decision] lines (no contradiction pointer) settled by ONE confirmed [supersedes]
        #    MUST report resolved_by_supersession with BOTH original decisions preserved in withdrawn!
        ind_note = self.root / "vaults/team/platform/decisions/ind-decisions.md"
        d1 = "- [decision] Use PostgreSQL for sessions #stated (by:maya 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        d2 = "- [decision] Use Redis for sessions #stated (by:liam 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        d1_id = fixtures._line_id(d1)
        d2_id = fixtures._line_id(d2)
        sup = (
            f"- [supersedes] Use SQLite locally until Q2 [[Ind Decisions#^{d1_id}]] [[Ind Decisions#^{d2_id}]] "
            "#stated (by:maya 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        )
        ind_note.write_text(
            "---\ntitle: Ind Decisions\n---\n# Ind Decisions\n\n## Observations\n"
            + "\n".join([d1, d2, sup]) + "\n",
            encoding="utf-8",
        )
        built_ind = dp.build_bounded_packet(
            client, "decisions/ind-decisions.md", vault="team/platform", day="2026-12-03"
        )
        ind_obj = built_ind["json_obj"]
        self.assertEqual(ind_obj["dispute_status"], "resolved_by_supersession")
        self.assertEqual(len(ind_obj["factual_resolution"]["sides"]), 1)
        w_ids = {w["line_id"] for w in ind_obj["factual_resolution"]["withdrawn"]}
        self.assertEqual(w_ids, {d1_id, d2_id})
        self.assert_all_visible_claims_inspectable(built_ind, "person:maya")

        third = d2.replace("Redis", "DynamoDB")
        single = sup.replace(f" [[Ind Decisions#^{d2_id}]]", "")
        header = ind_note.read_text().split(d1)[0]
        for lines, expected in (
            ([d1, d2], [d1, d2]),
            ([d1, d2, single], [single, d2]),
            ([d1, d2, third, sup], [third, sup]),
        ):
            ind_note.write_text(header + "\n".join(lines) + "\n")
            for focus in (None, d1_id, fixtures._line_id(expected[0])):
                with self.subTest(lines=lines, focus=focus):
                    built = dp.build_bounded_packet(client, "decisions/ind-decisions.md", vault="team/platform",
                                                    line_id=focus, day="2026-12-03")
                    self.assertEqual(built["json_obj"]["dispute_status"], "unresolved")
                    sides = built["json_obj"]["factual_resolution"]["sides"]
                    self.assertEqual({s["representative"]["line_id"] for s in sides},
                                     {fixtures._line_id(line) for line in expected})
                    self.assert_all_visible_claims_inspectable(built)

        # 3. Round 3 Finding #8: Unfocused build on Note A loads linked Note B (with [authority]),
        #    and MUST also discover Note C's objection to Note B's [authority]!
        na_line = "- [decision] Keep port 9000 #stated (by:maya 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        na_id = fixtures._line_id(na_line)
        (self.root / "vaults/team/platform/decisions/chain-a.md").write_text(
            "---\ntitle: Chain A\n---\n# Chain A\n\n## Observations\n" + na_line + "\n",
            encoding="utf-8",
        )
        nb_obj = f"- [contradiction] Move to port 9443 [[Chain A#^{na_id}]] #stated (by:liam 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        nb_auth = "- [authority] Only person:maya may change listener ports #stated (by:maya 2026-12-01) (unsourced - owner fiat, charter) (2026-12-01)"
        nb_auth_id = fixtures._line_id(nb_auth)
        nb_q = "- [question] Which listener port should the gateway use? #stated (by:maya 2026-12-02) (unsourced - owner fiat, review) (2026-12-02)"
        nb_act = "- [next] Pick the listener port before the 2026-12-05 release #stated (by:liam 2026-12-02) (unsourced - owner fiat, checklist) (2026-12-02)"
        (self.root / "vaults/team/platform/decisions/chain-b.md").write_text(
            "---\ntitle: Chain B\n---\n# Chain B\n\n## Observations\n"
            + "\n".join([nb_obj, nb_auth, nb_q, nb_act]) + "\n",
            encoding="utf-8",
        )
        nc_obj = (
            f"- [contradiction] SRE on-call may change listener ports [[Chain B#^{nb_auth_id}]] "
            "#stated (by:liam 2026-12-02) (unsourced - owner fiat, proposal) (2026-12-02)"
        )
        (self.root / "vaults/team/platform/decisions/chain-c.md").write_text(
            "---\ntitle: Chain C\n---\n# Chain C\n\n## Observations\n" + nc_obj + "\n",
            encoding="utf-8",
        )
        built_chain = dp.build_bounded_packet(
            client, "decisions/chain-a.md", vault="team/platform", day="2026-12-03"
        )
        self.assertEqual(built_chain["json_obj"]["authority"]["status"], "disputed")
        self.assertTrue(built_chain["json_obj"]["authority"]["requirements"][0]["disputed"])

        # Focusing on A's decision keeps what the linked note B records about the dispute
        # (authority, question, action) and C's objection to that authority, as the whole-note build does.
        chain_ids = {
            "authority": nb_auth_id,
            "objection": fixtures._line_id(nc_obj),
            "question": fixtures._line_id(nb_q),
            "action": fixtures._line_id(nb_act),
            "counter": fixtures._line_id(nb_obj),
        }
        for focus in (None, na_id):
            with self.subTest(chain_focus=focus):
                built = dp.build_bounded_packet(
                    client, "decisions/chain-a.md", vault="team/platform", line_id=focus, day="2026-12-03"
                )
                obj, md = built["json_obj"], built["markdown"]
                self.assertEqual(obj["target"]["line_id"], focus)
                self.assertEqual(obj["dispute_status"], "unresolved")
                self.assertEqual(obj["coverage"]["status"], "complete")
                self.assertEqual(obj["authority"]["status"], "disputed")
                self.assertEqual(
                    [(r["note"], r["line_id"], r["disputed"]) for r in obj["authority"]["requirements"]],
                    [("decisions/chain-b.md", chain_ids["authority"], True)],
                )
                claims = {
                    c["line_id"]: c["note"]
                    for s in obj["factual_resolution"]["sides"]
                    for c in [s["representative"]] + s["repetitions"]
                }
                self.assertEqual(claims.get(chain_ids["objection"]), "decisions/chain-c.md")
                self.assertEqual(claims.get(chain_ids["counter"]), "decisions/chain-b.md")
                self.assertEqual(claims.get(na_id), "decisions/chain-a.md")
                oq = obj["factual_resolution"]["open_question"]
                self.assertEqual(oq["origin"], "recorded_observation")
                self.assertEqual(oq["text"], nb_q[2:])
                self.assertEqual(oq["source_line"]["note"], "decisions/chain-b.md")
                self.assertEqual([q["line_id"] for q in oq["recorded_questions"]], [chain_ids["question"]])
                op = obj["operational_choice"]
                self.assertEqual(op["origin"], "recorded_action")
                self.assertEqual(op["requested"], nb_act[2:])
                self.assertEqual(
                    [(a["note"], a["line_id"]) for a in op["related_actions"]],
                    [("decisions/chain-b.md", chain_ids["action"])],
                )
                self.assertIn("- Status: `disputed`", md)
                refs = {
                    "authority": f"`team/platform:decisions/chain-b.md:8 #^{chain_ids['authority']}`",
                    "objection": f"`team/platform:decisions/chain-c.md:7 #^{chain_ids['objection']}`",
                    "question": f"`team/platform:decisions/chain-b.md:9 #^{chain_ids['question']}`",
                    "action": f"`team/platform:decisions/chain-b.md:10 #^{chain_ids['action']}`",
                }
                for name, ref in refs.items():
                    self.assertIn(ref, md, name)
                self.assertIn(f"- {refs['authority']} (stated) [disputed]: ", md)
                self.assertIn(f"- Open question (`recorded_observation` {refs['question']}): ", md)
                self.assertIn(f"- Choice (`recorded_action` {refs['action']}): ", md)
                self.assertIn("SRE on-call may change listener ports", md)
                self.assert_all_visible_claims_inspectable(built, "person:maya")
                saved_chain = Path(self.tmp.name) / f"chain-{focus}.json"
                saved_chain.write_text(built["json_text"], encoding="utf-8")
                self.assertEqual(dp.check_freshness(client, str(saved_chain), check_day="2026-12-03")["status"], "fresh")

        # 4. Round 3 Finding #11: Compact packet with caller-supplied question + expiring recorded [question]
        #    MUST detect expiry on Dec 5 even though recorded_questions was dropped by compaction!
        qexp_note = self.root / "vaults/team/platform/decisions/q-expiry.md"
        qa = "- [decision] Enable zstd compression #stated (by:maya 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        qa_id = fixtures._line_id(qa)
        qb = f"- [contradiction] Keep gzip compression [[Q Expiry#^{qa_id}]] #stated (by:liam 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)"
        qrec = "- [question] @effective[2026-12-01,2026-12-04) Does zstd break legacy clients? #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        qrec_id = fixtures._line_id(qrec)
        qexp_note.write_text(
            "---\ntitle: Q Expiry\n---\n# Q Expiry\n\n## Observations\n"
            + "\n".join([qa, qb, qrec]) + "\n",
            encoding="utf-8",
        )
        full_q = dp.build_bounded_packet(
            client, "decisions/q-expiry.md", vault="team/platform", day="2026-12-03",
            question="Which compression codec should ship in v2?",
        )
        # Pick a compact JSON budget strictly below level-1 compaction so compaction reaches level >= 2
        # and drops `recorded_questions` from `open_question`, while `freshness.context_records` stays intact!
        lvl1_bytes = len(json.dumps(full_q["json_obj"], sort_keys=True, separators=(",", ":")).encode("utf-8"))
        compact_q = dp.build_bounded_packet(
            client, "decisions/q-expiry.md", vault="team/platform", day="2026-12-03",
            question="Which compression codec should ship in v2?",
            md_budget=1100, json_budget=lvl1_bytes - 1100,
        )
        self.assertTrue(compact_q["json_obj"]["truncated"])
        self.assertNotIn("recorded_questions", compact_q["json_obj"]["factual_resolution"]["open_question"])
        qjp = Path(self.tmp.name) / "qexp.json"
        qmp = Path(self.tmp.name) / "qexp.md"
        qjp.write_text(compact_q["json_text"], encoding="utf-8")
        qmp.write_text(compact_q["markdown"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(qjp), str(qmp), "2026-12-03")["status"], "fresh")
        stale_q = dp.check_freshness(client, str(qjp), str(qmp), "2026-12-05")
        self.assertEqual(stale_q["status"], "stale")
        self.assertTrue(
            any(c["kind"] == "context_record_removed" and c["line_id"] == qrec_id for c in stale_q["changes"]),
            f"expected context_record_removed for {qrec_id}, got {stale_q['changes']}",
        )


if __name__ == "__main__":
    unittest.main()
