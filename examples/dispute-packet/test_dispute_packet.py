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
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        built = dp.build_bounded_packet(FakeClient(handler), hostile_note, vault="org", day="2026-12-03")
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
        with tempfile.TemporaryDirectory() as td:
            cases = [
                ("bad_json.json", "{not-json"),
                ("bad_digest_type.json", json.dumps({
                    "version": 1, "dispute_status": "unresolved",
                    "publication": {}, "target": {"vault": "org", "note": "a.md", "checksum": "sha256:" + "0" * 64, "as_of": "2026-12-03"},
                    "inputs": {"question": None, "choice": None, "options": []},
                    "access": {}, "coverage": {}, "factual_resolution": {"sides": [], "shared_sources": []},
                    "operational_choice": {}, "authority": {},
                    "budget": {"markdown_limit_bytes": 4096, "json_limit_bytes": 8192},
                    "freshness": {"generated_on": "2026-12-03", "markdown_digest": 42, "notes": [], "active_claims": []},
                })),
                ("bad_anchor_entry.json", json.dumps({
                    "version": 1, "dispute_status": "unresolved",
                    "publication": {}, "target": {"vault": "org", "note": "a.md", "checksum": "sha256:" + "0" * 64, "as_of": "2026-12-03"},
                    "inputs": {"question": None, "choice": None, "options": []},
                    "access": {}, "coverage": {}, "factual_resolution": {"sides": [], "shared_sources": []},
                    "operational_choice": {}, "authority": {},
                    "budget": {"markdown_limit_bytes": 4096, "json_limit_bytes": 8192},
                    "freshness": {
                        "generated_on": "2026-12-03",
                        "notes": [{"vault": "org", "note": "a.md", "kind": "derived", "checksum": "sha256:" + "0" * 64}],
                        "active_claims": [],
                        "code_anchors": [{}],
                    },
                })),
                ("missing_factual.json", json.dumps({
                    "version": 1, "dispute_status": "unresolved",
                    "publication": {}, "target": {"vault": "org", "note": "a.md", "checksum": "sha256:" + "0" * 64, "as_of": "2026-12-03"},
                    "inputs": {"question": None, "choice": None, "options": []},
                    "access": {}, "coverage": {}, "operational_choice": {}, "authority": {},
                    "budget": {"markdown_limit_bytes": 4096, "json_limit_bytes": 8192},
                    "freshness": {
                        "generated_on": "2026-12-03",
                        "notes": [{"vault": "org", "note": "a.md", "kind": "derived", "checksum": "sha256:" + "0" * 64}],
                        "active_claims": [],
                    },
                })),
                ("traversal.json", json.dumps({
                    "version": 1, "dispute_status": "unresolved",
                    "publication": {}, "target": {"vault": "org", "note": "../secret.md", "checksum": "sha256:" + "0" * 64, "as_of": "2026-12-03"},
                    "inputs": {"question": None, "choice": None, "options": []},
                    "access": {}, "coverage": {}, "factual_resolution": {"sides": [], "shared_sources": []},
                    "operational_choice": {}, "authority": {},
                    "budget": {"markdown_limit_bytes": 4096, "json_limit_bytes": 8192},
                    "freshness": {
                        "generated_on": "2026-12-03",
                        "notes": [{"vault": "org", "note": "../secret.md", "kind": "derived", "checksum": "sha256:" + "0" * 64}],
                        "active_claims": [],
                    },
                })),
            ]
            for name, content in cases:
                p = Path(td) / name
                p.write_text(content, encoding="utf-8")
                res = dp.check_freshness(FakeClient(lambda t, a: (False, {})), str(p), check_day="2026-12-03")
                self.assertEqual(res["status"], "unverifiable", f"expected unverifiable for {name}, got {res}")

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
        self.assertIn("No Visible Disagreement Found", neg["markdown"])
        self.assertNotIn("Unresolved Disagreement", neg["markdown"])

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
        json_cap = 4500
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
            client, sc["note"], vault=sc["vault"], day="2026-12-03", md_budget=1600, json_budget=4700
        )
        self.assertTrue(built_inf_compact["json_obj"]["truncated"])
        inf_compact_json = Path(self.tmp.name) / "inf_compact.json"
        inf_compact_json.write_text(built_inf_compact["json_text"], encoding="utf-8")
        self.assertEqual(dp.check_freshness(client, str(inf_compact_json), check_day="2026-12-03")["status"], "fresh")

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

        # Identical line in Notes A and B; endorsement targets A only -> B must NOT receive it (Finding #11)!
        shared_line = "- [decision] Shared identical text #inferred (by:scout 2026-12-01) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-01)"
        shared_id = fixtures._line_id(shared_line)
        (self.root / "vaults/team/platform/decisions/note-a.md").write_text(
            "---\ntitle: Note A\n---\n# Note A\n\n## Observations\n" + shared_line + "\n"
            f"- [endorsed] Checked A [[Note A#^{shared_id}]] #stated (by:maya 2026-12-02) (unsourced - owner fiat, review) (2026-12-02)\n",
            encoding="utf-8",
        )
        (self.root / "vaults/team/platform/decisions/note-b.md").write_text(
            "---\ntitle: Note B\n---\n# Note B\n\n## Observations\n" + shared_line + "\n"
            f"- [contradiction] Reject B [[Note B#^{shared_id}]] #stated (by:liam 2026-12-02) src:[[Cost Sheet 2026-12-01]] @m1 (2026-12-02)\n",
            encoding="utf-8",
        )
        built_b = dp.build_bounded_packet(client, "decisions/note-b.md", vault="team/platform", day="2026-12-03")
        for side in built_b["json_obj"]["factual_resolution"]["sides"]:
            for claim in [side["representative"]] + side["repetitions"]:
                if claim["note"] == "decisions/note-b.md" and claim["line_id"] == shared_id:
                    self.assertEqual(claim["endorsements"], [], "Note A endorsement must not bleed onto Note B")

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


if __name__ == "__main__":
    unittest.main()
