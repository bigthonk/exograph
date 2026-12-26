#!/usr/bin/env python3
"""Colocated tests for `examples/dispute-packet/`.

Runs offline unit tests unconditionally and live integration tests against a
real `exograph` binary (via $EXOGRAPH or PATH) inside isolated temporary homes.
"""

import io
import json
import os
from pathlib import Path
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

    def test_terminal_safe_escapes_bidi_and_control_chars(self):
        text, hidden = dp.terminal_safe("safe \u202eoverride\x1b[0m\nline2")
        self.assertEqual(hidden, 2)
        self.assertIn("\\u{202e}", text)
        self.assertIn("\\u{1b}", text)
        self.assertIn("\nline2", text)

    def test_validate_saved_packet_rejects_traversal_and_corrupt_json(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text("{not-json", encoding="utf-8")
            data, err = dp.validate_saved_packet(str(p))
            self.assertIsNone(data)
            self.assertEqual(err, "packet_invalid_or_unreadable")

            # Path traversal in note name must be rejected before any tool call
            p2 = Path(td) / "traversal.json"
            p2.write_text(json.dumps({
                "version": 1,
                "freshness": {
                    "generated_on": "2026-12-03",
                    "notes": [{
                        "vault": "team/platform",
                        "note": "../secret.md",
                        "kind": "derived",
                        "checksum": "sha256:" + "0" * 64,
                    }],
                    "active_claims": [],
                },
            }), encoding="utf-8")
            data, err = dp.validate_saved_packet(str(p2))
            self.assertIsNone(data)
            self.assertEqual(err, "invalid_note_entry")

    def test_cut_response_triggers_smaller_pages_and_fails_cleanly_at_one(self):
        calls = []

        def handler(tool, args):
            calls.append((tool, args.get("max_lines")))
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {"loc": {"vault": "org", "note": "n.md", "checksum": "sha256:" + "a" * 64}, "cut": True}
            return False, {"error": {"code": "not_found", "message": "missing"}}

        client = FakeClient(handler)
        with self.assertRaises(dp.PacketError):
            dp.build_packet_data(client, "n.md", vault="org", day="2026-12-03")
        # Should have shrunk page size down to 1 before giving up
        read_sizes = [sz for t, sz in calls if t == "read"]
        self.assertIn(1, read_sizes)
        self.assertGreater(len(read_sizes), 2)

    def test_incomplete_links_marked_incomplete_not_negative_result(self):
        line = "- [decision] Keep port 8080 #stated (by:maya 2026-12-01) (unsourced - owner fiat, note) (2026-12-01)"
        body_text = "# Port\n\n## Observations\n" + line + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        lid = dp.compute_line_id(line[2:])

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                return True, {
                    "loc": {"vault": "org", "note": "port.md", "checksum": cs, "lines": [1, 4]},
                    "text": body_text,
                    "truncated": False,
                    "lines": [{
                        "loc": {"vault": "org", "note": "port.md", "checksum": cs, "lines": [4, 4], "line_id": lid},
                        "category": "decision",
                        "provenance": "stated",
                        "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                        "date": "2026-12-01",
                        "written": "2026-12-01",
                        "valid": {"from": "2026-12-01"},
                        "sources": [],
                        "unsourced": "owner fiat, note",
                        "pointers": [],
                        "anchors": [],
                    }],
                }
            if tool == "links":
                return False, {"error": {"code": "timeout", "message": "links timed out"}}
            return False, {"error": {"code": "not_found", "message": "none"}}

        packet = dp.build_packet_data(FakeClient(handler), "port.md", vault="org", day="2026-12-03")
        self.assertEqual(packet["coverage"]["status"], "incomplete")
        self.assertTrue(any(g["code"] == "links_failed" for g in packet["coverage"]["gaps"]))
        self.assertEqual(packet["authority"]["status"], "not_recorded")
        self.assertEqual(packet["operational_choice"]["origin"], "not_specified")

    def test_code_anchor_drift_detected_by_freshness_check(self):
        line_a = "- [decision] Use helper code://example.test/acme/app/src/lib.rs#run@1111111111111111111111111111111111111111 #stated (by:maya 2026-12-01) (2026-12-01)"
        line_b = f"- [contradiction] Replace helper [[App#^{dp.compute_line_id(line_a[2:])}]] #stated (by:liam 2026-12-02) code://example.test/acme/app/src/lib.rs#run@1111111111111111111111111111111111111111 (2026-12-02)"
        body_text = "# App\n\n## Observations\n" + line_a + "\n" + line_b + "\n"
        cs = dp.sha256_digest(body_text.encode("utf-8"))
        lid_a = dp.compute_line_id(line_a[2:])
        lid_b = dp.compute_line_id(line_b[2:])
        anchor_str = "code://example.test/acme/app/src/lib.rs#run@1111111111111111111111111111111111111111"
        drift_state = {"drift": "none", "head": "1111111111111111111111111111111111111111"}

        def handler(tool, args):
            if tool == "status":
                return True, {"server": {"chain": ["person:maya"], "vaults": ["org"]}}
            if tool == "read":
                anc = {"anchor": anchor_str, "line": 4, "drift": drift_state["drift"], "basis": "symbol", "head": drift_state["head"]}
                return True, {
                    "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [1, 5]},
                    "text": body_text,
                    "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [4, 4], "line_id": lid_a},
                            "category": "decision", "provenance": "stated",
                            "author": {"actor": "person:maya", "kind": "human", "chain": ["person:maya"], "origin": "record"},
                            "date": "2026-12-01", "written": "2026-12-01", "valid": {"from": "2026-12-01"},
                            "sources": [], "pointers": [], "anchors": [anc],
                        },
                        {
                            "loc": {"vault": "org", "note": "app.md", "checksum": cs, "lines": [5, 5], "line_id": lid_b},
                            "category": "contradiction", "provenance": "stated",
                            "author": {"actor": "person:liam", "kind": "human", "chain": ["person:liam"], "origin": "record"},
                            "date": "2026-12-02", "written": "2026-12-02", "valid": {"from": "2026-12-02"},
                            "sources": [],
                            "pointers": [{"type": "contradicts", "target": "App", "line_id": lid_a, "resolved": True}],
                            "anchors": [dict(anc, line=5)],
                        },
                    ],
                }
            if tool == "links":
                if args.get("direction") == "out":
                    return True, {
                        "edges": [{
                            "kind": "anchor", "depth": 1,
                            "from": {"vault": "org", "note": "app.md", "checksum": cs, "line_id": args["line_id"]},
                            "to": {"repo": "example.test/acme/app", "path": "src/lib.rs", "commit": "1111111111111111111111111111111111111111"},
                            "drift": {"anchor": anchor_str, "line": 4, "drift": drift_state["drift"], "basis": "symbol", "head": drift_state["head"]},
                        }],
                        "more": False,
                    }
                return True, {"edges": [], "more": False}
            return False, {"error": {"code": "not_found", "message": "none"}}

        client = FakeClient(handler)
        built = dp.build_bounded_packet(client, "app.md", vault="org", day="2026-12-03")
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "pkt.json"
            mp = Path(td) / "pkt.md"
            jp.write_text(built["json_text"], encoding="utf-8")
            mp.write_text(built["markdown"], encoding="utf-8")
            fresh = dp.check_freshness(client, str(jp), str(mp), check_day="2026-12-03")
            self.assertEqual(fresh["status"], "fresh")
            # Now code drifts on head
            drift_state["drift"] = "changed"
            drift_state["head"] = "2222222222222222222222222222222222222222"
            stale = dp.check_freshness(client, str(jp), str(mp), check_day="2026-12-03")
            self.assertEqual(stale["status"], "stale")
            self.assertTrue(any(c["kind"] == "anchor_drifted" for c in stale["changes"]))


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

    def assert_all_visible_claims_inspectable(self, built, actor="person:maya"):
        """Confirm a reviewer can inspect EVERY visible claim in the packet directly via Exograph."""
        client = self.client(actor)
        obj = built["json_obj"]
        md = built["markdown"]
        note_checksums = {
            (n["vault"], n["note"]): n["checksum"]
            for n in obj["freshness"]["notes"]
        }
        visible_claims = []
        for side in obj["factual_resolution"]["sides"]:
            visible_claims.append(side["representative"])
            visible_claims.extend(side.get("repetitions") or [])
        for ss in obj["factual_resolution"]["shared_sources"]:
            visible_claims.extend(ss.get("challenges") or [])
        visible_claims.extend(obj["authority"].get("requirements") or [])
        oq = obj["factual_resolution"]["open_question"]
        visible_claims.extend(oq.get("recorded_questions") or [])

        self.assertGreater(len(visible_claims), 0, "expected at least one visible claim")
        for claim in visible_claims:
            v, n, ln, lid = claim["vault"], claim["note"], claim["line"], claim["line_id"]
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
        # Every side representative line_id must also be directly visible in Markdown for inspection
        for side in obj["factual_resolution"]["sides"]:
            rep_lid = side["representative"]["line_id"]
            self.assertIn(f"#^{rep_lid}", md)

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

        # Two competing sides: Side 1 has 5 repetitions backed by 1 distinct visible origin!
        sides = obj["factual_resolution"]["sides"]
        self.assertEqual(len(sides), 2)
        side_five = next(s for s in sides if s["claim_count"] == 5)
        side_one = next(s for s in sides if s["claim_count"] == 1)
        self.assertEqual(side_five["repetition_count"], 5)
        self.assertEqual(side_five["distinct_visible_origins"], 1)
        self.assertEqual(len(side_five["repetitions"]), 4)
        # Strongest representative on Side 1 must be the #stated human claim (rep1_id)
        self.assertEqual(side_five["representative"]["line_id"], sc["rep1_id"])
        self.assertEqual(side_five["representative"]["provenance"], "stated")
        self.assertEqual(side_five["representative"]["author"]["kind"], "human")
        # Side 2 must be preserved with its own distinct origin
        self.assertEqual(side_one["representative"]["line_id"], sc["side_b_id"])
        self.assertEqual(side_one["distinct_visible_origins"], 1)

        # Authority requirement & recorded question & operational choice separated
        self.assertEqual(obj["authority"]["status"], "recorded")
        self.assertEqual(len(obj["authority"]["requirements"]), 1)
        self.assertIn("person:maya", obj["authority"]["requirements"][0]["text"])
        self.assertEqual(obj["factual_resolution"]["open_question"]["origin"], "recorded_observation")
        self.assertEqual(obj["operational_choice"]["origin"], "caller_supplied")
        self.assertIn("Hold the 2026-12-05 release", obj["operational_choice"]["requested"])
        self.assertIn("## Requested Operational Choice (Separate from Factual Resolution)", md)
        self.assertIn("## Factual Resolution (Separate from Operational Choice)", md)
        self.assertIn("## Authority Requirements", md)

        # Reviewer can inspect every visible claim, and vault files were untouched
        self.assert_all_visible_claims_inspectable(built, "person:maya")
        self.assertEqual(before, snapshot_tree(self.root))

    def test_02_shared_flawed_measurement(self):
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
        # Both competing interpretations preserved verbatim
        rep_ids = {s["representative"]["line_id"] for s in obj["factual_resolution"]["sides"]}
        self.assertEqual(rep_ids, {sc["cool_a_id"], sc["cool_b_id"]})

        # Shared source preserved AND flagged as flawed from the separate audit note!
        shared = obj["factual_resolution"]["shared_sources"]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["note"], "sources/probe-reading-2026-12-01.md")
        self.assertEqual(len(shared[0]["cited_by_sides"]), 2)
        self.assertTrue(shared[0]["flaw_flagged"])
        self.assertEqual(len(shared[0]["challenges"]), 1)
        self.assertEqual(shared[0]["challenges"][0]["line_id"], sc["flaw_id"])
        self.assertEqual(shared[0]["challenges"][0]["note"], "reviews/sensor-audit.md")
        self.assertIn("CHALLENGED/FLAWED", md)
        self.assertIn("reviews/sensor-audit.md", md)

        # No authority recorded in cooling-limit.md -> explicitly not_recorded (not "none needed")
        self.assertEqual(obj["authority"]["status"], "not_recorded")
        self.assert_all_visible_claims_inspectable(built, "person:maya")

    def test_03_later_withdrawal_build_and_freshness_check(self):
        sc = self.info["later_withdrawal"]
        client = self.client("person:maya")

        # 1. On 2026-12-02 both sides are active -> unresolved
        built_early = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-02"
        )
        self.assertEqual(built_early["json_obj"]["dispute_status"], "unresolved")
        self.assertEqual(len(built_early["json_obj"]["factual_resolution"]["sides"]), 2)
        self.assertEqual(len(built_early["json_obj"]["factual_resolution"]["withdrawn"]), 0)
        self.assert_all_visible_claims_inspectable(built_early, "person:maya")

        # Save packet pair and verify freshness on 2026-12-02 (fresh) vs 2026-12-05 (stale: ended)
        pkt_json = Path(self.tmp.name) / "cache.json"
        pkt_md = Path(self.tmp.name) / "cache.md"
        pkt_json.write_text(built_early["json_text"], encoding="utf-8")
        pkt_md.write_text(built_early["markdown"], encoding="utf-8")

        chk_fresh = dp.check_freshness(client, str(pkt_json), str(pkt_md), check_day="2026-12-02")
        self.assertEqual(chk_fresh["status"], "fresh")

        chk_ended = dp.check_freshness(client, str(pkt_json), str(pkt_md), check_day="2026-12-05")
        self.assertEqual(chk_ended["status"], "stale")
        self.assertTrue(any(c["kind"] == "claim_ended" and c["line_id"] == sc["w_b_id"] for c in chk_ended["changes"]))

        # 2. Rebuild on 2026-12-05 -> Side B moved to withdrawn, status is partially_withdrawn (no invented consensus!)
        built_after_end = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-05"
        )
        obj_end = built_after_end["json_obj"]
        self.assertEqual(obj_end["dispute_status"], "partially_withdrawn")
        self.assertEqual(len(obj_end["factual_resolution"]["sides"]), 1)
        self.assertEqual(len(obj_end["factual_resolution"]["withdrawn"]), 1)
        self.assertEqual(obj_end["factual_resolution"]["withdrawn"][0]["line_id"], sc["w_b_id"])
        self.assertEqual(obj_end["factual_resolution"]["withdrawn"][0]["reason"], "ended")

        # 3. Now test live cross-note withdrawal via note_append on 2026-12-02 (original note checksum unchanged!)
        # Append a stated supersedes line in a SEPARATE note pointing at Side B (w_b_id)
        append_args = {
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
        }
        proc = subprocess.run(
            [self.binary, "call", "--root", str(self.root), "--as", "person:maya",
             "note_append", json.dumps(append_args)],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("written", json.loads(proc.stdout))

        # Freshness check on 2026-12-02 MUST catch the cross-note withdrawal even though cache-policy.md bytes didn't change!
        chk_cross = dp.check_freshness(client, str(pkt_json), str(pkt_md), check_day="2026-12-02")
        self.assertEqual(chk_cross["status"], "stale")
        self.assertTrue(
            any(c["kind"] in ("claim_superseded", "new_cross_note_supersedes") for c in chk_cross["changes"]),
            f"expected cross-note withdrawal detection, got: {chk_cross}",
        )

        # Rebuilding on 2026-12-02 after replacing ONLY the objection keeps dispute UNRESOLVED (does not invent consensus!)
        built_one_side_sup = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-02"
        )
        self.assertEqual(built_one_side_sup["json_obj"]["dispute_status"], "unresolved")
        self.assertTrue(
            any(w["line_id"] == sc["w_b_id"] and w["reason"] == "superseded"
                for w in built_one_side_sup["json_obj"]["factual_resolution"]["withdrawn"])
        )

    def test_04_missing_source_and_access_boundaries(self):
        sc = self.info["missing_source"]
        liam = self.client("person:liam")
        built = dp.build_bounded_packet(liam, sc["note"], vault=sc["vault"], day="2026-12-03")
        obj = built["json_obj"]
        md = built["markdown"]

        self.assertEqual(obj["dispute_status"], "unresolved")
        self.assertEqual(len(obj["factual_resolution"]["sides"]), 3)
        # Missing source is explicitly separated from negative results
        ms = obj["coverage"]["missing_or_inaccessible_sources"]
        self.assertEqual(len(ms), 1)
        self.assertEqual(ms[0]["target"], "Missing Telemetry 2026-12-01")
        # No-evidence claim is explicitly flagged
        self.assertEqual(len(obj["coverage"]["no_evidence_claims"]), 1)
        self.assertIn(sc["ms_c_id"], obj["coverage"]["no_evidence_claims"][0])
        self.assertIn("Missing/inaccessible sources", md)
        self.assert_all_visible_claims_inspectable(built, "person:liam")

        # Negative control: readable note with no disagreement -> no_disagreement_found (distinct from missing!)
        neg = dp.build_bounded_packet(
            liam, self.info["no_disagreement"]["note"], vault=self.info["no_disagreement"]["vault"], day="2026-12-03"
        )
        self.assertEqual(neg["json_obj"]["dispute_status"], "no_disagreement_found")
        self.assertEqual(neg["json_obj"]["coverage"]["status"], "complete")

        # Access boundary: liam CANNOT see team/security or person/maya anywhere
        self.assertNotIn("team/security", obj["access"]["visible_vaults"])
        self.assertNotIn("person/maya", obj["access"]["visible_vaults"])
        self.assertNotIn("key-rotation", md)
        self.assertNotIn("scratch", md)

        # Restricted vault vs nonexistent note MUST behave identically for liam (no existence leak!)
        with self.assertRaises(dp.PacketError) as cm_restricted:
            dp.build_bounded_packet(
                liam, self.info["restricted"]["note"], vault=self.info["restricted"]["vault"], day="2026-12-03"
            )
        with self.assertRaises(dp.PacketError) as cm_missing:
            dp.build_bounded_packet(
                liam, "decisions/no-such-note.md", vault="team/platform", day="2026-12-03"
            )
        # Both report unavailable with the exact same suffix
        self.assertIn("is unavailable to this caller (missing, unreadable, or outside visible vaults).", str(cm_restricted.exception))
        self.assertIn("is unavailable to this caller (missing, unreadable, or outside visible vaults).", str(cm_missing.exception))

        # Maya CAN build a packet on team/security; if liam checks maya's saved packet, check returns unverifiable (exit 2)
        maya_sec = dp.build_bounded_packet(
            self.client("person:maya"),
            self.info["restricted"]["note"],
            vault=self.info["restricted"]["vault"],
            day="2026-12-03",
        )
        sec_json = Path(self.tmp.name) / "sec.json"
        sec_md = Path(self.tmp.name) / "sec.md"
        sec_json.write_text(maya_sec["json_text"], encoding="utf-8")
        sec_md.write_text(maya_sec["markdown"], encoding="utf-8")

        self.assertEqual(
            dp.check_freshness(self.client("person:maya"), str(sec_json), str(sec_md), "2026-12-03")["status"],
            "fresh",
        )
        liam_chk = dp.check_freshness(liam, str(sec_json), str(sec_md), "2026-12-03")
        self.assertEqual(liam_chk["status"], "unverifiable")
        self.assertTrue(any("note_unavailable_or_inaccessible" in d for d in liam_chk["details"]))

    def test_05_tiny_byte_budget_preserves_both_sides_and_fails_closed_when_impossible(self):
        sc_rep = self.info["repeated_five"]
        client = self.client("person:maya")

        # Tight working budget for repeated_five: must fit strictly within budget, keep valid JSON,
        # keep BOTH sides (never letting 5 repetitions starve Side 2), keep authority + operational separation!
        md_cap = 1050
        json_cap = 3100
        tight = dp.build_bounded_packet(
            client,
            sc_rep["note"],
            vault=sc_rep["vault"],
            day="2026-12-03",
            choice="Hold 2026-12-05 release",
            md_budget=md_cap,
            json_budget=json_cap,
        )
        self.assertLessEqual(len(tight["markdown"].encode("utf-8")), md_cap)
        self.assertLessEqual(len(tight["json_text"].encode("utf-8")), json_cap)
        parsed = json.loads(tight["json_text"])
        self.assertTrue(parsed["truncated"])
        self.assertEqual(parsed["dispute_status"], "unresolved")
        self.assertEqual(len(parsed["factual_resolution"]["sides"]), 2)
        # Both competing sides survive and are inspectable!
        rep_ids = {s["representative"]["line_id"] for s in parsed["factual_resolution"]["sides"]}
        self.assertEqual(rep_ids, {sc_rep["rep1_id"], sc_rep["side_b_id"]})
        self.assertEqual(parsed["authority"]["status"], "recorded")
        self.assertEqual(parsed["operational_choice"]["origin"], "caller_supplied")
        self.assert_all_visible_claims_inspectable(tight, "person:maya")

        # Exact boundary check: 1 byte below minimal Markdown or JSON size must fail closed!
        with self.assertRaises(dp.BudgetError):
            dp.build_bounded_packet(
                client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
                choice="Hold 2026-12-05 release",
                md_budget=tight["markdown_bytes"] - 1, json_budget=json_cap,
            )
        with self.assertRaises(dp.BudgetError):
            dp.build_bounded_packet(
                client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
                choice="Hold 2026-12-05 release",
                md_budget=md_cap, json_budget=tight["json_bytes"] - 1,
            )

        # Even a tiny-budget packet pair remains freshness-checkable before reuse!
        tiny_json = Path(self.tmp.name) / "tiny.json"
        tiny_md = Path(self.tmp.name) / "tiny.md"
        tiny_json.write_text(tight["json_text"], encoding="utf-8")
        tiny_md.write_text(tight["markdown"], encoding="utf-8")
        self.assertEqual(
            dp.check_freshness(client, str(tiny_json), str(tiny_md), check_day="2026-12-03")["status"],
            "fresh",
        )

        # Also test tiny budget on shared_flawed: shared source + flaw notice MUST survive!
        sc_flaw = self.info["shared_flawed"]
        tight_flaw = dp.build_bounded_packet(
            client,
            sc_flaw["note"],
            vault=sc_flaw["vault"],
            day="2026-12-03",
            md_budget=1250,
            json_budget=3700,
        )
        self.assertLessEqual(len(tight_flaw["markdown"].encode("utf-8")), 1250)
        self.assertLessEqual(len(tight_flaw["json_text"].encode("utf-8")), 3700)
        self.assertTrue(tight_flaw["json_obj"]["factual_resolution"]["shared_sources"][0]["flaw_flagged"])
        self.assertIn("CHALLENGED/FLAWED", tight_flaw["markdown"])
        self.assert_all_visible_claims_inspectable(tight_flaw, "person:maya")

        # Impossibly tiny budget (300 bytes) must fail closed with BudgetError and minimum size info
        with self.assertRaises(dp.BudgetError) as cm:
            dp.build_bounded_packet(
                client, sc_rep["note"], vault=sc_rep["vault"], day="2026-12-03",
                md_budget=300, json_budget=300,
            )
        self.assertIn("too small", str(cm.exception))

    def test_06_no_automatic_publication_confirmation_and_tamper_detection(self):
        sc = self.info["repeated_five"]
        out_md = Path(self.tmp.name) / "review.md"
        out_json = Path(self.tmp.name) / "review.json"
        base_argv = [
            "build", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
            "--vault", sc["vault"], "--note", sc["note"], "--on", "2026-12-03",
        ]

        # Preview writes nothing
        buf = io.StringIO()
        rc = dp.main(base_argv, stdout=buf, stderr=io.StringIO())
        self.assertEqual(rc, 0)
        self.assertIn("PREVIEW. Nothing has been written", buf.getvalue())
        self.assertFalse(out_md.exists())
        self.assertFalse(out_json.exists())

        # Extract pair digest from preview
        digest_line = next(ln for ln in buf.getvalue().splitlines() if ln.startswith("Pair digest:"))
        pair_digest = digest_line.split()[-1]

        # Declining interactive prompt writes nothing
        rc_cancel = dp.main(
            base_argv + ["--out-md", str(out_md), "--out-json", str(out_json)],
            stdin=io.StringIO("no\n"), stdout=io.StringIO(), stderr=io.StringIO(),
        )
        self.assertEqual(rc_cancel, 1)
        self.assertFalse(out_md.exists())
        self.assertFalse(out_json.exists())

        # Wrong --approve digest writes nothing
        rc_wrong = dp.main(
            base_argv + ["--out-md", str(out_md), "--out-json", str(out_json),
                         "--approve", "sha256:" + "0" * 64],
            stdout=io.StringIO(), stderr=io.StringIO(),
        )
        self.assertEqual(rc_wrong, 1)
        self.assertFalse(out_md.exists())

        # Exact --approve digest writes 0600 files
        rc_ok = dp.main(
            base_argv + ["--out-md", str(out_md), "--out-json", str(out_json), "--approve", pair_digest],
            stdout=io.StringIO(), stderr=io.StringIO(),
        )
        self.assertEqual(rc_ok, 0)
        self.assertTrue(out_md.is_file())
        self.assertTrue(out_json.is_file())
        self.assertEqual(stat.S_IMODE(out_md.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(out_json.stat().st_mode), 0o600)

        # CLI check returns 0 (fresh)
        chk_out = io.StringIO()
        rc_chk = dp.main(
            ["check", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
             "--packet", str(out_json), "--markdown", str(out_md), "--on", "2026-12-03", "--json"],
            stdout=chk_out, stderr=io.StringIO(),
        )
        self.assertEqual(rc_chk, 0)
        self.assertEqual(json.loads(chk_out.getvalue())["status"], "fresh")

        # Tampering 1 byte in Markdown makes check return 2 (unverifiable)
        out_md.write_text(out_md.read_text(encoding="utf-8") + " ", encoding="utf-8")
        chk_tamper = io.StringIO()
        rc_tamper = dp.main(
            ["check", "--root", str(self.root), "--as", "person:maya", "--binary", self.binary,
             "--packet", str(out_json), "--markdown", str(out_md), "--on", "2026-12-03", "--json"],
            stdout=chk_tamper, stderr=io.StringIO(),
        )
        self.assertEqual(rc_tamper, 2)
        self.assertEqual(json.loads(chk_tamper.getvalue())["reason"], "markdown_digest_mismatch")

    def test_07_delete_index_rebuild_gives_identical_packets(self):
        sc = self.info["shared_flawed"]
        client = self.client("person:maya")
        first = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-03",
            choice="Keep 85C with watch",
        )
        # Standing Exograph rule: delete index, rebuild, get byte-for-byte identical answers!
        shutil.rmtree(self.root / "index")
        subprocess.run(
            [self.binary, "sync", "--root", str(self.root), "--no-fetch"],
            check=True, capture_output=True,
        )
        second = dp.build_bounded_packet(
            client, sc["note"], vault=sc["vault"], day="2026-12-03",
            choice="Keep 85C with watch",
        )
        self.assertEqual(first["markdown"], second["markdown"])
        self.assertEqual(first["json_text"], second["json_text"])
        self.assertEqual(first["pair_digest"], second["pair_digest"])

    def test_08_replay_recording_matches_live_output(self):
        sc = self.info["repeated_five"]
        rec_client = fixtures.RecordingClient(self.client("person:maya"))
        live = dp.build_bounded_packet(rec_client, sc["note"], vault=sc["vault"], day="2026-12-03")
        rec_path = Path(self.tmp.name) / "recording.json"
        rec_path.write_text(json.dumps({
            "caller": "person:maya",
            "parents": [],
            "calls": rec_client.calls,
        }), encoding="utf-8")
        replayed = dp.build_bounded_packet(
            dp.ReplayClient(str(rec_path)), sc["note"], vault=sc["vault"], day="2026-12-03"
        )
        self.assertEqual(live["markdown"], replayed["markdown"])
        self.assertEqual(live["json_text"], replayed["json_text"])
        self.assertEqual(live["pair_digest"], replayed["pair_digest"])

    def test_09_unconfirmed_supersession_and_joint_settlement(self):
        sc = self.info["shared_flawed"]
        client = self.client("person:maya")
        ok, body = client.call("read", {"vault": sc["vault"], "note": sc["note"], "verbosity": "detailed"})
        self.assertTrue(ok)
        cs = body["loc"]["checksum"]

        # Append an INFERRED supersession of Side A: must NOT withdraw Side A or invent consensus!
        r1 = subprocess.run(
            [self.binary, "call", "--root", str(self.root), "--as", "agent:scout", "--for", "person:maya",
             "note_append", json.dumps({
                 "vault": sc["vault"], "note": sc["note"], "expected_checksum": cs,
                 "observations": [{
                     "category": "supersedes",
                     "text": f"Maybe use 75C instead [[Cooling Limit#^{sc['cool_a_id']}]]",
                     "provenance": "inferred",
                     "sources": [{"title": "Probe Reading 2026-12-01", "at": "m2"}],
                     "date": "2026-12-03",
                 }],
             })],
            capture_output=True, text=True, check=True,
        )
        cs2 = json.loads(r1.stdout)["checksum"]

        built_unconf = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-03")
        obj_u = built_unconf["json_obj"]
        self.assertEqual(obj_u["dispute_status"], "unresolved")
        self.assertTrue(any(sc["cool_a_id"] in x for x in obj_u["coverage"]["unverified_replacements"]))

        # Now Maya appends a STATED joint supersession replacing BOTH Side A and Side B
        subprocess.run(
            [self.binary, "call", "--root", str(self.root), "--as", "person:maya",
             "note_append", json.dumps({
                 "vault": sc["vault"], "note": sc["note"], "expected_checksum": cs2,
                 "observations": [{
                     "category": "supersedes",
                     "text": (
                         f"Hold 80C pending recalibrated probe #4 "
                         f"[[Cooling Limit#^{sc['cool_a_id']}]] [[Cooling Limit#^{sc['cool_b_id']}]]"
                     ),
                     "provenance": "stated",
                     "sources": [{"title": "Calibration Log 2026-12-03", "at": "m1"}],
                     "date": "2026-12-04",
                 }],
             })],
            capture_output=True, text=True, check=True,
        )
        built_settled = dp.build_bounded_packet(client, sc["note"], vault=sc["vault"], day="2026-12-04")
        obj_s = built_settled["json_obj"]
        # Unconfirmed inferred replacement still active alongside settled line, so check withdrawn holds BOTH old sides
        withdrawn_ids = {w["line_id"] for w in obj_s["factual_resolution"]["withdrawn"]}
        self.assertIn(sc["cool_a_id"], withdrawn_ids)
        self.assertIn(sc["cool_b_id"], withdrawn_ids)

    def test_10_line_id_focus_isolates_single_dispute_thread(self):
        # Test --line-id on repeated_five (passing Side B's line_id still pulls in all 5 repetitions of Side A!)
        sc = self.info["repeated_five"]
        built = dp.build_bounded_packet(
            self.client("person:maya"),
            sc["note"],
            vault=sc["vault"],
            line_id=sc["side_b_id"],
            day="2026-12-03",
        )
        obj = built["json_obj"]
        self.assertEqual(obj["dispute_status"], "unresolved")
        sides = obj["factual_resolution"]["sides"]
        self.assertEqual(len(sides), 2)
        counts = sorted(s["claim_count"] for s in sides)
        self.assertEqual(counts, [1, 5])
        self.assertEqual(obj["authority"]["status"], "recorded")
        self.assert_all_visible_claims_inspectable(built, "person:maya")


if __name__ == "__main__":
    unittest.main()
