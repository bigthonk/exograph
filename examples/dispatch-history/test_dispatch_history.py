"""Integration and unit tests for dispatch-history against the portable server and eval/time_axes."""

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
AXES = REPO / "eval/time_axes"
CASE = json.loads((AXES / "case.json").read_text(encoding="utf-8"))
LATE = CASE["correction"]["line"]
FIRST_ID = CASE["lines"]["first"]["line_id"]
LATE_ID = CASE["lines"]["late"]["line_id"]
DAY = "2026-02-20"
BINARY = Path(os.environ.get("EXOGRAPH", REPO / "rattle/rust/target/debug/exograph")).resolve()
SCRIPT = HERE / "dispatch_history.py"

sys.path.insert(0, str(HERE))
import dispatch_history as dh  # noqa: E402
import packet as pkt  # noqa: E402


def tree_snapshot(root: Path):
    """Capture entries, file bytes, and metadata ctimes (catches transient index/event writes)."""
    return {
        p.relative_to(root): (p.lstat().st_ctime_ns, p.read_bytes() if p.is_file() else None)
        for p in [root, *sorted(root.rglob("*"))]
    }


def _rehash(packet_dict):
    body = {k: v for k, v in packet_dict.items() if k != "digest"}
    digest = pkt.compute_digest(body)
    return {**body, "digest": digest}, digest


class DispatchHistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.dispatch_root = shutil.copytree(AXES / "root", self.home / "dispatch-root")
        self.current_root = shutil.copytree(AXES / "root", self.home / "current-root")
        self.dispatch_note = self.dispatch_root / "vaults" / CASE["vault"] / CASE["note"]
        self.current_note = self.current_root / "vaults" / CASE["vault"] / CASE["note"]

    def add_line(self, note_path: Path, line=LATE):
        with note_path.open("a", encoding="utf-8") as handle:
            print(line, file=handle)

    def run_cli(self, subcmd, root: Path, *, actor="person:alice", chain=(), vault=CASE["vault"],
                note=CASE["note"], effective=DAY, query="refund limit", extra=(), expect_code=0,
                tmpdir_root=None):
        before_dispatch = tree_snapshot(self.dispatch_root)
        before_current = tree_snapshot(self.current_root)
        argv = [
            sys.executable, "-B", str(SCRIPT), subcmd,
            "--binary", str(BINARY),
            "--root", str(root),
            "--as", actor,
            "--vault", vault,
            "--note", note,
            "--effective", effective,
        ]
        for ident in chain:
            argv.extend(["--for", ident])
        argv.extend(extra)
        argv.append(query)
        env = {
            "HOME": str(self.home),
            "PATH": os.defpath,
            # Point TMPDIR at a source root to verify scratch files never land in either root.
            "TMPDIR": str(tmpdir_root or root),
        }
        done = subprocess.run(
            argv, env=env, cwd=self.home, capture_output=True, text=True, timeout=60
        )
        self.assertEqual(tree_snapshot(self.dispatch_root), before_dispatch, "dispatch root mutated")
        self.assertEqual(tree_snapshot(self.current_root), before_current, "current root mutated")
        self.assertEqual(done.returncode, expect_code, f"stderr={done.stderr}\nstdout={done.stdout}")
        if expect_code != 0:
            return done.stderr
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)

    def capture(self, root=None, out_name="dispatch.json", **kwargs):
        root = root or self.dispatch_root
        out = self.home / out_name
        meta = self.run_cli("capture", root, extra=["--out", str(out)], **kwargs)
        self.assertEqual(Path(meta["written"]), out)
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        return out, meta["digest"]

    def compare_with(self, root, packet_path, digest, **kwargs):
        extra = list(kwargs.pop("extra", ()))
        extra.extend(["--packet", str(packet_path), "--expected-digest", digest])
        return self.run_cli("compare", root, extra=extra, **kwargs)

    def test_harbor_late_correction_and_roots_unchanged(self):
        # Capture before correction; append Harbor's March 10 backdated correction to current root.
        packet_path, digest = self.capture(self.dispatch_root, tmpdir_root=self.dispatch_root)
        self.add_line(self.current_note, LATE)

        report = self.compare_with(
            self.current_root, packet_path, digest, tmpdir_root=self.current_root
        )
        self.assertEqual(report["status"], "changed")
        self.assertEqual(report["dispatch"]["state"], "current")
        self.assertEqual(report["current"]["state"], "current")

        orig, = report["dispatch"]["choices"]
        curr, = report["current"]["choices"]
        self.assertTrue(orig["id"].endswith(FIRST_ID))
        self.assertIn("50 euros", orig["quote"])
        self.assertEqual(orig["from"], "2026-02-02")
        self.assertIsNone(orig["to"])
        self.assertEqual(orig["written"], "2026-02-02")
        self.assertEqual(orig["date"], "2026-02-02")
        self.assertEqual(orig["replaced_by"], [])
        self.assertEqual(orig["sources"][0]["current_status"], "unchanged")

        self.assertTrue(curr["id"].endswith(LATE_ID))
        self.assertIn("80 euros", curr["quote"])
        self.assertEqual(curr["from"], "2026-02-16")
        self.assertEqual(curr["date"], "2026-02-13")
        self.assertEqual(curr["written"], "2026-03-10")
        self.assertEqual(curr["replaces"], [orig["id"]])

        diff = report["difference"]
        self.assertEqual(diff["kind"], "superseded_after_dispatch")
        self.assertEqual(len(diff["changes"]), 1)
        change = diff["changes"][0]
        self.assertEqual(change["relation"], "superseded")
        self.assertEqual(change["original"]["id"], orig["id"])
        self.assertEqual(change["current"]["id"], curr["id"])
        self.assertEqual(change["effective_from"], "2026-02-16")
        self.assertEqual(change["observed"], "2026-02-13")
        self.assertEqual(change["written"], "2026-03-10")
        self.assertEqual(change["current"]["sources"][0]["at"], "m1")

        self.assertEqual(
            report["supportable_claims"],
            {
                "dispatch_evidence_known": True,
                "current_evidence_known": True,
                "comparison_supported": True,
                "dispatch_choice_supported": True,
                "current_choice_supported": True,
                "dispatch_differs_from_current": True,
                "can_infer_dispatch_from_timestamps": False,
            },
        )

    def test_harbor_late_correction_via_real_note_append(self):
        # Verify against the second Harbor root created by eval/time_axes/run.py via note_append.
        axes_work = self.home / "axes-run"
        subprocess.run(
            [sys.executable, "-B", str(AXES / "run.py"), "--binary", str(BINARY), "--keep", str(axes_work)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
            env={"HOME": str(self.home), "PATH": os.defpath, "TMPDIR": str(self.home)},
        )
        live_root = axes_work / "note_append"
        before_live = tree_snapshot(live_root)
        packet_path, digest = self.capture(self.dispatch_root)
        report = self.compare_with(live_root, packet_path, digest, tmpdir_root=live_root)
        self.assertEqual(tree_snapshot(live_root), before_live)
        self.assertEqual(report["status"], "changed")
        self.assertEqual(report["difference"]["kind"], "superseded_after_dispatch")
        self.assertIn("50 euros", report["dispatch"]["choices"][0]["quote"])
        self.assertIn("80 euros", report["current"]["choices"][0]["quote"])
        self.assertEqual(report["current"]["choices"][0]["by"]["kind"], "human")

    def test_no_change_control_and_same_choice_later_superseded(self):
        # Control 1: no change between dispatch and current on 2026-02-20.
        pkt_feb20, digest_feb20 = self.capture(self.dispatch_root, out_name="feb20.json")
        same = self.compare_with(self.current_root, pkt_feb20, digest_feb20)
        self.assertEqual(same["status"], "unchanged")
        self.assertEqual(same["difference"]["kind"], "unchanged")
        self.assertEqual(same["difference"]["changes"], [])
        self.assertEqual(same["dispatch"]["choices"][0]["id"], same["current"]["choices"][0]["id"])
        self.assertIn("50 euros", same["dispatch"]["choices"][0]["quote"])
        self.assertEqual(
            same["supportable_claims"],
            {
                "dispatch_evidence_known": True,
                "current_evidence_known": True,
                "comparison_supported": True,
                "dispatch_choice_supported": True,
                "current_choice_supported": True,
                "dispatch_differs_from_current": False,
                "can_infer_dispatch_from_timestamps": False,
            },
        )

        # Control 2: effective 2026-02-10 with an unconfirmed future inferred replacement
        # must remain unchanged (not falsely reported as same_choice_later_superseded).
        pkt_feb10, digest_feb10 = self.capture(self.dispatch_root, out_name="feb10.json", effective="2026-02-10")
        base_text = self.current_note.read_text(encoding="utf-8")
        self.add_line(self.current_note, LATE.replace("#stated", "#inferred"))
        feb10_inferred = self.compare_with(self.current_root, pkt_feb10, digest_feb10, effective="2026-02-10")
        self.assertEqual(feb10_inferred["status"], "unchanged")
        self.assertEqual(feb10_inferred["difference"]["kind"], "unchanged")
        self.assertEqual(feb10_inferred["difference"]["changes"], [])
        self.assertFalse(feb10_inferred["supportable_claims"]["dispatch_differs_from_current"])

        # Control 3: effective 2026-02-10 after the confirmed March 10 correction (starts Feb 16).
        self.current_note.write_text(base_text + LATE + "\n", encoding="utf-8")
        feb10 = self.compare_with(self.current_root, pkt_feb10, digest_feb10, effective="2026-02-10")
        self.assertEqual(feb10["status"], "unchanged")
        self.assertEqual(feb10["difference"]["kind"], "same_choice_later_superseded")
        self.assertFalse(feb10["supportable_claims"]["dispatch_differs_from_current"])
        self.assertEqual(feb10["difference"]["changes"][0]["new_to"], "2026-02-16")
        self.assertTrue(feb10["difference"]["changes"][0]["superseded_by"][0]["id"].endswith(LATE_ID))

        # Control 4: capture Feb 10 AFTER €80 already closes €50 on Feb 16, then append a
        # later confirmed replacement starting Feb 25. The end date stays Feb 16 -> unchanged.
        pkt_feb10_closed, digest_feb10_closed = self.capture(
            self.current_root, out_name="feb10-closed.json", effective="2026-02-10"
        )
        later_feb25 = (
            "- [supersedes] @effective:2026-02-25 The Harbor refund limit is 90 euros; "
            f"replaces [[Harbor refunds#^{FIRST_ID}]] #stated (by:alice 2026-03-11) "
            "src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        self.add_line(self.current_note, later_feb25)
        feb10_still_16 = self.compare_with(
            self.current_root, pkt_feb10_closed, digest_feb10_closed, effective="2026-02-10"
        )
        # Control 5: capture Feb 10 AFTER €80 closes €50 on Feb 16, then supersede €80 effective
        # Feb 15 (before €80 ever started, voiding €80 and reopening €50's interval).
        # Must report same_choice_validity_changed / validity_reopened (NOT later_superseded).
        self.current_note.write_text(base_text + LATE + "\n", encoding="utf-8")
        pkt_reopen, digest_reopen = self.capture(
            self.current_root, out_name="feb10-reopen.json", effective="2026-02-10"
        )
        void_late = (
            "- [supersedes] @effective:2026-02-15 The Harbor refund limit is 60 euros; "
            f"replaces [[Harbor refunds#^{LATE_ID}]] #stated (by:alice 2026-03-12) "
            "src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        self.add_line(self.current_note, void_late)
        reopened = self.compare_with(
            self.current_root, pkt_reopen, digest_reopen, effective="2026-02-10"
        )
        self.assertEqual(reopened["status"], "unchanged")
        self.assertEqual(reopened["difference"]["kind"], "same_choice_validity_changed")
        self.assertEqual(reopened["difference"]["changes"][0]["relation"], "validity_reopened")
        self.assertEqual(reopened["difference"]["changes"][0]["previous_to"], "2026-02-16")
        self.assertIsNone(reopened["difference"]["changes"][0]["new_to"])
        self.assertEqual(reopened["difference"]["changes"][0]["superseded_by"], [])

    def test_missing_and_unbound_capture_are_unknown_without_timestamp_inference(self):
        self.add_line(self.current_note, LATE)
        pkt_before, digest_before = self.capture(self.dispatch_root, out_name="before.json")
        pkt_after, _ = self.capture(self.current_root, out_name="after.json")

        # Case 1: --packet omitted entirely.
        omitted = self.run_cli("compare", self.current_root)
        # Case 2: --packet points to a nonexistent path (with a digest).
        missing_file = self.compare_with(self.current_root, self.home / "absent.json", digest_before)
        self.assertEqual(omitted, missing_file)

        self.assertEqual(omitted["status"], "unknown")
        self.assertEqual(omitted["dispatch"]["state"], "unknown")
        self.assertEqual(omitted["dispatch"]["reason"], "missing_packet")
        self.assertEqual(omitted["dispatch"]["choices"], [])
        self.assertNotIn("50 euros", json.dumps(omitted["dispatch"]))
        self.assertNotIn(FIRST_ID, json.dumps(omitted["dispatch"]))
        self.assertEqual(omitted["current"]["state"], "current")
        self.assertIn("80 euros", omitted["current"]["choices"][0]["quote"])
        self.assertEqual(
            omitted["supportable_claims"],
            {
                "dispatch_evidence_known": False,
                "current_evidence_known": True,
                "comparison_supported": False,
                "dispatch_choice_supported": False,
                "current_choice_supported": True,
                "dispatch_differs_from_current": None,
                "can_infer_dispatch_from_timestamps": False,
            },
        )

        # Case 3: same-scope packet supplied without --expected-digest stays unknown (unbound_packet).
        unbound = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_after)])
        self.assertEqual(unbound["status"], "unknown")
        self.assertEqual(unbound["dispatch"]["reason"], "unbound_packet")
        self.assertEqual(unbound["dispatch"]["choices"], [])
        self.assertFalse(unbound["supportable_claims"]["dispatch_evidence_known"])
        self.assertTrue(unbound["supportable_claims"]["current_choice_supported"])

        # Case 4: later same-scope packet supplied with the earlier dispatch's digest -> mismatched_packet.
        swapped = self.compare_with(self.current_root, pkt_after, digest_before)
        self.assertEqual(swapped["status"], "unknown")
        self.assertEqual(swapped["dispatch"]["reason"], "mismatched_packet")
        self.assertEqual(swapped["dispatch"]["choices"], [])
        self.assertFalse(swapped["supportable_claims"]["dispatch_evidence_known"])

        # Sanity: original packet with its own digest still succeeds.
        verified = self.compare_with(self.current_root, pkt_before, digest_before)
        self.assertEqual(verified["status"], "changed")

    def test_mismatched_invalid_and_incomplete_packets_preserve_current_reading(self):
        self.add_line(self.current_note, LATE)
        pkt_path, digest = self.capture(self.dispatch_root, out_name="feb20.json")
        pkt_feb10, digest_feb10 = self.capture(self.dispatch_root, out_name="feb10.json", effective="2026-02-10")
        pkt_courier, digest_courier = self.capture(self.dispatch_root, out_name="courier.json", query="courier")

        # Wrong effective day.
        wrong_day = self.compare_with(self.current_root, pkt_feb10, digest_feb10)
        self.assertEqual(wrong_day["dispatch"]["reason"], "mismatched_packet")
        self.assertEqual(wrong_day["dispatch"]["choices"], [])
        self.assertTrue(wrong_day["supportable_claims"]["current_choice_supported"])

        # Wrong query (must also not leak "Swift" courier text from the mismatched packet).
        wrong_query = self.compare_with(self.current_root, pkt_courier, digest_courier)
        self.assertEqual(wrong_query["dispatch"]["reason"], "mismatched_packet")
        self.assertNotIn("Swift", json.dumps(wrong_query))

        # Wrong expected digest.
        wrong_digest = self.compare_with(self.current_root, pkt_path, "sha256:" + "0" * 64)
        self.assertEqual(wrong_digest["dispatch"]["reason"], "mismatched_packet")

        # Directory passed as --packet must fail as invalid_packet while keeping current €80 reading.
        dir_packet = self.compare_with(self.current_root, self.home, digest)
        self.assertEqual(dir_packet["status"], "unknown")
        self.assertEqual(dir_packet["dispatch"]["reason"], "invalid_packet")
        self.assertEqual(dir_packet["current"]["state"], "current")
        self.assertIn("80 euros", dir_packet["current"]["choices"][0]["quote"])
        self.assertTrue(dir_packet["supportable_claims"]["current_choice_supported"])

        # Tampered payload without rehash.
        raw = json.loads(pkt_path.read_text(encoding="utf-8"))
        tampered_path = self.home / "tampered.json"
        tampered = copy.deepcopy(raw)
        tampered["caller"]["actor"] = "person:bob"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        res_tampered = self.compare_with(self.current_root, tampered_path, digest)
        self.assertEqual(res_tampered["dispatch"]["reason"], "invalid_packet")

        # Duplicate JSON key injected into an otherwise completely valid packet.
        valid_text = pkt_path.read_text(encoding="utf-8")
        dup_text = valid_text.replace('"version": 1,', '"version": 1,\n  "version": 1,', 1)
        self.assertNotEqual(dup_text, valid_text)
        dup_path = self.home / "dup.json"
        dup_path.write_text(dup_text, encoding="utf-8")
        res_dup = self.compare_with(self.current_root, dup_path, digest)
        self.assertEqual(res_dup["dispatch"]["reason"], "invalid_packet")

        # Symlink packet path.
        link_path = self.home / "link.json"
        link_path.symlink_to(pkt_path)
        res_link = self.compare_with(self.current_root, link_path, digest)
        self.assertEqual(res_link["dispatch"]["reason"], "invalid_packet")

        # Packet with a cut response (rehashed to reach semantic validator).
        cut_pkt, cut_digest = _rehash(copy.deepcopy(raw))
        cut_pkt["responses"][0]["body"]["cut"] = True
        cut_pkt, cut_digest = _rehash(cut_pkt)
        cut_path = self.home / "cut.json"
        cut_path.write_text(json.dumps(cut_pkt), encoding="utf-8")
        res_cut = self.compare_with(self.current_root, cut_path, cut_digest)
        self.assertEqual(res_cut["dispatch"]["reason"], "incomplete_packet")

        # Packet missing a required links response.
        no_links = copy.deepcopy(raw)
        no_links["responses"] = [r for r in no_links["responses"] if r["tool"] != "links"]
        no_links, no_links_digest = _rehash(no_links)
        no_links_path = self.home / "no-links.json"
        no_links_path.write_text(json.dumps(no_links), encoding="utf-8")
        res_no_links = self.compare_with(self.current_root, no_links_path, no_links_digest)
        self.assertEqual(res_no_links["dispatch"]["reason"], "incomplete_packet")

        # Packet missing a required search response.
        no_search = copy.deepcopy(raw)
        no_search["responses"] = [
            r for r in no_search["responses"]
            if not (r["tool"] == "search" and r["args"].get("as_of") == DAY)
        ]
        no_search, no_search_digest = _rehash(no_search)
        no_search_path = self.home / "no-search.json"
        no_search_path.write_text(json.dumps(no_search), encoding="utf-8")
        res_no_search = self.compare_with(self.current_root, no_search_path, no_search_digest)
        self.assertEqual(res_no_search["dispatch"]["reason"], "incomplete_packet")

        # Unrelated extra response from another query appended to a genuine packet -> invalid_packet.
        courier_raw = json.loads(pkt_courier.read_text(encoding="utf-8"))
        extra_search = next(
            r for r in courier_raw["responses"]
            if r["tool"] == "search" and r["args"].get("query") == "courier"
        )
        padded = copy.deepcopy(raw)
        padded["responses"].append(extra_search)
        padded, padded_digest = _rehash(padded)
        padded_path = self.home / "padded.json"
        padded_path.write_text(json.dumps(padded), encoding="utf-8")
        res_padded = self.compare_with(self.current_root, padded_path, padded_digest)
        self.assertEqual(res_padded["dispatch"]["reason"], "invalid_packet")
        self.assertNotIn("Swift", json.dumps(res_padded))

        # Cross-vault hit smuggled into packet.
        smuggled = copy.deepcopy(raw)
        for row in smuggled["responses"]:
            if row["tool"] == "search" and row["body"]["hits"]:
                row["body"]["hits"][0]["loc"]["vault"] = "person/alice"
                break
        smuggled, smuggled_digest = _rehash(smuggled)
        smuggled_path = self.home / "smuggled.json"
        smuggled_path.write_text(json.dumps(smuggled), encoding="utf-8")
        res_smuggled = self.compare_with(self.current_root, smuggled_path, smuggled_digest)
        self.assertEqual(res_smuggled["dispatch"]["reason"], "invalid_packet")

        # Contradictory observation date in individual line read vs full-note read -> invalid_packet.
        bad_date = copy.deepcopy(raw)
        for row in bad_date["responses"]:
            if row["tool"] == "read" and row["args"].get("lines") == [12, 12]:
                row["body"]["lines"][0]["date"] = "2026-02-12"
                break
        bad_date, bad_date_digest = _rehash(bad_date)
        bad_date_path = self.home / "bad-date.json"
        bad_date_path.write_text(json.dumps(bad_date), encoding="utf-8")
        res_bad_date = self.compare_with(self.current_root, bad_date_path, bad_date_digest)
        self.assertEqual(res_bad_date["dispatch"]["reason"], "invalid_packet")
        self.assertNotIn("2026-02-12", json.dumps(res_bad_date))

        # Forged empty searches alongside complete Harbor note containing €50 -> invalid_packet
        # (must NOT become none/no_matching_observation or added_after_dispatch).
        empty_search = copy.deepcopy(raw)
        kept = []
        for row in empty_search["responses"]:
            if row["tool"] == "read" and row["args"].get("note") == CASE["note"] and "max_lines" in row["args"]:
                kept.append(row)
            elif row["tool"] == "search" and row["args"].get("query") == "refund limit":
                cloned = copy.deepcopy(row)
                cloned["body"]["hits"] = []
                kept.append(cloned)
        empty_search["responses"] = kept
        empty_search, empty_search_digest = _rehash(empty_search)
        empty_search_path = self.home / "empty-search.json"
        empty_search_path.write_text(json.dumps(empty_search), encoding="utf-8")
        res_empty = self.compare_with(self.dispatch_root, empty_search_path, empty_search_digest)
        self.assertEqual(res_empty["dispatch"]["state"], "unknown")
        self.assertEqual(res_empty["dispatch"]["reason"], "invalid_packet")
        self.assertEqual(res_empty["current"]["state"], "current")

        # Same forged empty search with the €50 observation ALSO stripped from full-note read.lines
        # while preserving raw note text and checksum -> still rejected as invalid_packet.
        stripped_meta = copy.deepcopy(empty_search)
        for row in stripped_meta["responses"]:
            if row["tool"] == "read":
                row["body"]["lines"] = [
                    obs for obs in row["body"]["lines"] if obs["loc"]["line_id"] != FIRST_ID
                ]
        stripped_meta, stripped_digest = _rehash(stripped_meta)
        stripped_path = self.home / "stripped-meta.json"
        stripped_path.write_text(json.dumps(stripped_meta), encoding="utf-8")
        res_stripped = self.compare_with(self.dispatch_root, stripped_path, stripped_digest)
        self.assertEqual(res_stripped["dispatch"]["state"], "unknown")
        self.assertEqual(res_stripped["dispatch"]["reason"], "invalid_packet")

        # Consistently altered valid.from (2026-03-01) across EVERY structured response + dropped
        # dated search hit while preserving raw note text/checksum -> rejected by authoritative
        # server cross-check as invalid_packet (must NOT become none/not_yet or added_after_dispatch).
        altered_valid = copy.deepcopy(raw)
        for row in altered_valid["responses"]:
            if row["tool"] == "read":
                for obs in row["body"].get("lines") or []:
                    if obs["loc"]["line_id"] == FIRST_ID:
                        obs["valid"] = {"from": "2026-03-01"}
            elif row["tool"] == "search":
                if row["args"].get("as_of") == DAY:
                    row["body"]["hits"] = []
                else:
                    for hit in row["body"].get("hits") or []:
                        if hit.get("line", {}).get("loc", {}).get("line_id") == FIRST_ID:
                            hit["line"]["valid"] = {"from": "2026-03-01"}
        altered_valid, altered_valid_digest = _rehash(altered_valid)
        altered_valid_path = self.home / "altered-valid.json"
        altered_valid_path.write_text(json.dumps(altered_valid), encoding="utf-8")
        res_altered_valid = self.compare_with(
            self.dispatch_root, altered_valid_path, altered_valid_digest
        )
        self.assertEqual(res_altered_valid["dispatch"]["state"], "unknown")
        self.assertEqual(res_altered_valid["dispatch"]["reason"], "invalid_packet")

        # Consistently altered written date across every response -> invalid_packet.
        altered_written = copy.deepcopy(raw)
        for row in altered_written["responses"]:
            if row["tool"] == "read":
                for obs in row["body"].get("lines") or []:
                    if obs["loc"]["line_id"] == FIRST_ID:
                        obs["written"] = "2026-02-09"
            elif row["tool"] == "search":
                for hit in row["body"].get("hits") or []:
                    if hit.get("line", {}).get("loc", {}).get("line_id") == FIRST_ID:
                        hit["line"]["written"] = "2026-02-09"
        altered_written, altered_written_digest = _rehash(altered_written)
        altered_written_path = self.home / "altered-written.json"
        altered_written_path.write_text(json.dumps(altered_written), encoding="utf-8")
        res_altered_written = self.compare_with(
            self.dispatch_root, altered_written_path, altered_written_digest
        )
        self.assertEqual(res_altered_written["dispatch"]["reason"], "invalid_packet")

        # Unicode U+00A0 nonbreaking space before `- [decision]`: stripping metadata and search
        # hits while keeping raw note text/checksum is still rejected by the authoritative server.
        nbsp_root = shutil.copytree(AXES / "root", self.home / "nbsp-root")
        nbsp_note = nbsp_root / "vaults" / CASE["vault"] / CASE["note"]
        nbsp_note.write_text(
            nbsp_note.read_text(encoding="utf-8").replace("- [decision] The Harbor refund", "\u00a0- [decision] The Harbor refund", 1),
            encoding="utf-8",
        )
        nbsp_pkt_path, _ = self.capture(nbsp_root, out_name="nbsp.json")
        nbsp_raw = json.loads(nbsp_pkt_path.read_text(encoding="utf-8"))
        nbsp_forged = copy.deepcopy(nbsp_raw)
        nbsp_kept = []
        for row in nbsp_forged["responses"]:
            if row["tool"] == "read" and row["args"].get("note") == CASE["note"] and "max_lines" in row["args"]:
                cloned = copy.deepcopy(row)
                cloned["body"]["lines"] = [
                    obs for obs in cloned["body"]["lines"] if "refund" not in cloned["body"]["text"].splitlines()[obs["loc"]["lines"][0] - 1]
                ]
                nbsp_kept.append(cloned)
            elif row["tool"] == "search" and row["args"].get("query") == "refund limit":
                cloned = copy.deepcopy(row)
                cloned["body"]["hits"] = []
                nbsp_kept.append(cloned)
        nbsp_forged["responses"] = nbsp_kept
        nbsp_forged, nbsp_forged_digest = _rehash(nbsp_forged)
        nbsp_forged_path = self.home / "nbsp-forged.json"
        nbsp_forged_path.write_text(json.dumps(nbsp_forged), encoding="utf-8")
        res_nbsp = self.compare_with(nbsp_root, nbsp_forged_path, nbsp_forged_digest)
        self.assertEqual(res_nbsp["dispatch"]["reason"], "invalid_packet")

        # Substring/plural matching consistency: note says "refund limits", query is "refund limit".
        # Stripping search hits while keeping observation metadata must still fail as invalid_packet.
        plural_root = shutil.copytree(AXES / "root", self.home / "plural-root")
        plural_note = plural_root / "vaults" / CASE["vault"] / CASE["note"]
        plural_note.write_text(
            plural_note.read_text(encoding="utf-8").replace("refund limit", "refund limits"),
            encoding="utf-8",
        )
        plural_pkt_path, _ = self.capture(plural_root, out_name="plural.json")
        plural_raw = json.loads(plural_pkt_path.read_text(encoding="utf-8"))
        plural_empty = copy.deepcopy(plural_raw)
        plural_kept = []
        for row in plural_empty["responses"]:
            if row["tool"] == "read" and row["args"].get("note") == CASE["note"] and "max_lines" in row["args"]:
                plural_kept.append(row)
            elif row["tool"] == "search" and row["args"].get("query") == "refund limit":
                cloned = copy.deepcopy(row)
                cloned["body"]["hits"] = []
                plural_kept.append(cloned)
        plural_empty["responses"] = plural_kept
        plural_empty, plural_empty_digest = _rehash(plural_empty)
        plural_empty_path = self.home / "plural-empty.json"
        plural_empty_path.write_text(json.dumps(plural_empty), encoding="utf-8")
        res_plural = self.compare_with(plural_root, plural_empty_path, plural_empty_digest)
        self.assertEqual(res_plural["dispatch"]["state"], "unknown")
        self.assertEqual(res_plural["dispatch"]["reason"], "invalid_packet")

        # Deeply nested JSON (~600 nested arrays, validly rehashed) must fail as invalid_packet
        # without erasing the valid current €80 choice via RecursionError.
        deep_body_str = (
            '{"caller":' + pkt.canonical_json(raw["caller"])
            + ',"kind":"' + pkt.PACKET_KIND
            + '","responses":[{"args":{},"body":{"extra":' + "[" * 600 + "]" * 600
            + '},"ok":true,"tool":"search"}],"scope":' + pkt.canonical_json(raw["scope"])
            + ',"version":1}'
        )
        deep_digest = "sha256:" + hashlib.sha256(deep_body_str.encode("utf-8")).hexdigest()
        deep_path = self.home / "deep.json"
        deep_path.write_text(deep_body_str[:-1] + ',"digest":"' + deep_digest + '"}', encoding="utf-8")
        res_deep = self.compare_with(self.current_root, deep_path, deep_digest)
        self.assertEqual(res_deep["status"], "unknown")
        self.assertEqual(res_deep["dispatch"]["reason"], "invalid_packet")
        self.assertEqual(res_deep["current"]["state"], "current")
        self.assertIn("80 euros", res_deep["current"]["choices"][0]["quote"])
        self.assertTrue(res_deep["supportable_claims"]["current_choice_supported"])

    def test_access_boundaries_and_newly_restricted_content_withheld(self):
        pkt_path, digest = self.capture(self.dispatch_root)
        self.add_line(self.current_note, LATE)

        # Add bob (no team), narrow agent (ceiling org), and team-helper agent (ceiling team).
        config = self.current_root / "exograph.toml"
        with config.open("a", encoding="utf-8") as handle:
            handle.write(
                '\n[people.bob]\n'
                '[agents.narrow]\nowner = "person:alice"\nceiling = ["org"]\n'
                '[agents.team-helper]\nowner = "person:alice"\nceiling = ["team"]\n'
            )

        # Authorized team agent gets the same comparison as alice.
        team_agent = self.compare_with(
            self.current_root, pkt_path, digest, actor="agent:team-helper", chain=["person:alice"]
        )
        self.assertEqual(team_agent["status"], "changed")
        self.assertIn("50 euros", team_agent["dispatch"]["choices"][0]["quote"])

        # Unauthorized person:bob and narrow agent must see no packet content.
        denied_bob = self.compare_with(self.current_root, pkt_path, digest, actor="person:bob")
        denied_agent = self.compare_with(
            self.current_root, pkt_path, digest, actor="agent:narrow", chain=["person:alice"]
        )
        self.assertEqual(denied_bob, denied_agent)
        self.assertEqual(denied_bob["status"], "unknown")
        self.assertEqual(denied_bob["dispatch"]["reason"], "not_found")
        self.assertEqual(denied_bob["current"]["reason"], "not_found")
        for forbidden in ("50 euros", "80 euros", FIRST_ID, LATE_ID, "Harbor sync", "Harbor call"):
            self.assertNotIn(forbidden, json.dumps(denied_bob))

        # Revoking alice's team access gives the exact same output as deleting the note.
        original_config = config.read_text(encoding="utf-8")
        config.write_text(original_config.replace('teams = ["harbor"]', "teams = []"), encoding="utf-8")
        revoked_alice = self.compare_with(self.current_root, pkt_path, digest, actor="person:alice")
        self.assertEqual(revoked_alice, denied_bob)

        config.write_text(original_config, encoding="utf-8")
        self.current_note.unlink()
        deleted_note = self.compare_with(self.current_root, pkt_path, digest, actor="person:alice")
        self.assertEqual(deleted_note, revoked_alice)

    def test_redacted_observation_line_is_not_displayed_from_packet(self):
        # At dispatch, the 50-euro line existed. Later it is redacted/removed from the note
        # while the note itself remains readable. The tool must NOT echo the redacted line.
        pkt_path, digest = self.capture(self.dispatch_root)
        text = self.current_note.read_text(encoding="utf-8")
        redacted = "\n".join(line for line in text.splitlines() if "50 euros" not in line) + "\n"
        self.current_note.write_text(redacted, encoding="utf-8")

        report = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["dispatch"]["state"], "unknown")
        self.assertEqual(report["dispatch"]["reason"], "restricted_or_unavailable")
        self.assertEqual(report["dispatch"]["choices"], [])
        self.assertNotIn("50 euros", json.dumps(report))
        self.assertNotIn(FIRST_ID, json.dumps(report))
        self.assertEqual(report["current"]["state"], "unknown")
        self.assertEqual(report["current"]["reason"], "leads_only")
        self.assertFalse(report["supportable_claims"]["dispatch_evidence_known"])

        # Redacting a line whose words are not in the title yields a clean negative current result
        # while still withholding the redacted dispatch line.
        pkt_courier, digest_courier = self.capture(
            self.dispatch_root, out_name="courier-redact.json", query="courier"
        )
        no_courier = "\n".join(line for line in text.splitlines() if "courier" not in line) + "\n"
        self.current_note.write_text(no_courier, encoding="utf-8")
        courier_report = self.compare_with(
            self.current_root, pkt_courier, digest_courier, query="courier"
        )
        self.assertEqual(courier_report["dispatch"]["reason"], "restricted_or_unavailable")
        self.assertNotIn("Swift", json.dumps(courier_report))
        self.assertEqual(courier_report["current"]["state"], "none")
        self.assertEqual(courier_report["current"]["reason"], "no_matching_observation")
        self.assertFalse(courier_report["supportable_claims"]["dispatch_evidence_known"])
        self.assertTrue(courier_report["supportable_claims"]["current_evidence_known"])

    def test_removed_and_modified_source_files_are_withheld(self):
        pkt_path, digest = self.capture(self.dispatch_root)
        src_file = self.current_root / "vaults" / CASE["vault"] / "sources/meetings/harbor-sync-2026-02-02.md"
        original_src = src_file.read_text(encoding="utf-8")

        # 1. Source file replaced in place with different contents: must NOT acquire the new checksum.
        src_file.write_text("# Harbor sync 2026-02-02\n\nm1 Unrelated replacement minutes.\n", encoding="utf-8")
        changed_report = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(changed_report["status"], "unchanged")
        changed_src = changed_report["dispatch"]["choices"][0]["sources"][0]
        self.assertIsNone(changed_src["file"])
        self.assertFalse(changed_src["resolved"])
        self.assertEqual(changed_src["current_status"], "changed")
        self.assertIn("incomplete_evidence", changed_report["dispatch"]["warnings"])

        # 2. Source file removed: withheld with current_status unavailable and no filename leaked.
        src_file.unlink()
        removed_report = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(removed_report["status"], "unchanged")
        removed_src = removed_report["dispatch"]["choices"][0]["sources"][0]
        self.assertIsNone(removed_src["file"])
        self.assertFalse(removed_src["resolved"])
        self.assertEqual(removed_src["current_status"], "unavailable")
        self.assertIn("incomplete_evidence", removed_report["dispatch"]["warnings"])
        self.assertNotIn("harbor-sync-2026-02-02.md", json.dumps(removed_report))
        src_file.write_text(original_src, encoding="utf-8")

    def test_negative_result_distinguished_from_missing_data(self):
        # 1. Harbor 2026-01-20 (before 2026-02-02 start): genuine negative result (none / not_yet).
        pkt_jan, digest_jan = self.capture(self.dispatch_root, out_name="jan20.json", effective="2026-01-20")
        jan = self.compare_with(self.current_root, pkt_jan, digest_jan, effective="2026-01-20")
        self.assertEqual(jan["status"], "unchanged")
        self.assertEqual(jan["dispatch"]["state"], "none")
        self.assertEqual(jan["dispatch"]["reason"], "not_yet")
        self.assertEqual(jan["current"]["state"], "none")
        self.assertEqual(jan["current"]["reason"], "not_yet")
        self.assertTrue(jan["supportable_claims"]["dispatch_evidence_known"])
        self.assertTrue(jan["supportable_claims"]["current_evidence_known"])
        self.assertTrue(jan["supportable_claims"]["comparison_supported"])
        self.assertFalse(jan["supportable_claims"]["dispatch_choice_supported"])
        self.assertFalse(jan["supportable_claims"]["dispatch_differs_from_current"])

        # 2. Harbor box supplier on 2026-02-20: undated line -> missing date data (unknown / undated).
        pkt_box, digest_box = self.capture(self.dispatch_root, out_name="box.json", query="box supplier")
        box = self.compare_with(self.current_root, pkt_box, digest_box, query="box supplier")
        self.assertEqual(box["status"], "unknown")
        self.assertEqual(box["dispatch"]["state"], "unknown")
        self.assertEqual(box["dispatch"]["reason"], "undated")
        self.assertEqual(box["current"]["state"], "unknown")
        self.assertEqual(box["current"]["reason"], "undated")
        self.assertFalse(box["supportable_claims"]["dispatch_evidence_known"])
        self.assertFalse(box["supportable_claims"]["current_evidence_known"])
        self.assertFalse(box["supportable_claims"]["comparison_supported"])

        # 3. Unmatched query on a complete readable note -> negative result (none / no_matching_observation).
        pkt_none, digest_none = self.capture(self.dispatch_root, out_name="none.json", query="customs tariff")
        none_res = self.compare_with(self.current_root, pkt_none, digest_none, query="customs tariff")
        self.assertEqual(none_res["status"], "unchanged")
        self.assertEqual(none_res["dispatch"]["state"], "none")
        self.assertEqual(none_res["dispatch"]["reason"], "no_matching_observation")
        self.assertTrue(none_res["supportable_claims"]["dispatch_evidence_known"])

        # 4. Backdated decision added after a negative-result dispatch -> added_after_dispatch.
        backdated = (
            "- [decision] @effective:2026-01-10 The Harbor customs tariff is 5 percent "
            "#stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        self.add_line(self.current_note, backdated)
        added = self.compare_with(self.current_root, pkt_none, digest_none, query="customs tariff")
        self.assertEqual(added["status"], "changed")
        self.assertEqual(added["dispatch"]["state"], "none")
        self.assertEqual(added["current"]["state"], "current")
        self.assertEqual(added["difference"]["kind"], "added_after_dispatch")
        self.assertIn("5 percent", added["difference"]["changes"][0]["current"]["quote"])

    def test_later_contradiction_unconfirmed_replacement_cross_note_and_withdrawal(self):
        pkt_path, digest = self.capture(self.dispatch_root)

        # 1. Later contradiction opens a dispute.
        self.add_line(self.current_note, LATE.replace("[supersedes]", "[contradiction]"))
        disputed = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(disputed["status"], "changed")
        self.assertEqual(disputed["current"]["state"], "disputed")
        self.assertEqual(disputed["difference"]["kind"], "disputed_after_dispatch")
        self.assertTrue(disputed["supportable_claims"]["dispatch_differs_from_current"])

        # 2. Unconfirmed inferred replacement leaves current unknown while dispatch remains known.
        base_text = self.dispatch_note.read_text(encoding="utf-8")
        self.current_note.write_text(base_text + LATE.replace("#stated", "#inferred") + "\n", encoding="utf-8")
        unconf = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(unconf["status"], "unknown")
        self.assertEqual(unconf["dispatch"]["state"], "current")
        self.assertEqual(unconf["current"]["state"], "unknown")
        self.assertEqual(unconf["current"]["reason"], "unconfirmed_replacement")
        self.assertTrue(unconf["supportable_claims"]["dispatch_choice_supported"])
        self.assertFalse(unconf["supportable_claims"]["current_choice_supported"])
        self.assertFalse(unconf["supportable_claims"]["comparison_supported"])

        # 3. Cross-note reworded superseder within the same vault.
        self.current_note.write_text(base_text, encoding="utf-8")
        cross = self.current_root / "vaults" / CASE["vault"] / "decisions/exception.md"
        cross_line = LATE.replace("The Harbor refund limit is", "Make that")
        cross.write_text("# Exception\n\n" + cross_line + "\n", encoding="utf-8")
        cross_res = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(cross_res["status"], "changed")
        self.assertEqual(cross_res["difference"]["kind"], "superseded_after_dispatch")
        self.assertEqual(cross_res["current"]["choices"][0]["note"], "decisions/exception.md")
        cross.unlink()

        # 4. Backdated superseder ending before 2026-02-20 withdraws the choice on 2026-02-20.
        # Add an unrelated future inferred replacement starting March 1; closed_by must include
        # ONLY the confirmed Feb 16-18 replacement, NOT the future inferred March 1 line.
        short_lived = (
            "- [supersedes] @effective[2026-02-16,2026-02-18) The Harbor refund limit is 80 euros; "
            f"replaces [[Harbor refunds#^{FIRST_ID}]] #stated (by:alice 2026-03-10) "
            "src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        future_inferred = (
            "- [supersedes] @effective:2026-03-01 The Harbor refund limit is 95 euros; "
            f"replaces [[Harbor refunds#^{FIRST_ID}]] #inferred (by:alice 2026-03-12) "
            "src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        self.add_line(self.current_note, short_lived)
        self.add_line(self.current_note, future_inferred)
        withdrawn = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(withdrawn["status"], "changed")
        self.assertEqual(withdrawn["current"]["state"], "none")
        self.assertEqual(withdrawn["current"]["reason"], "ended")
        self.assertEqual(withdrawn["difference"]["kind"], "withdrawn_after_dispatch")
        change = withdrawn["difference"]["changes"][0]
        self.assertEqual(change["ended"]["on"], "2026-02-16")
        self.assertEqual(len(change["closed_by"]), 1)
        self.assertIn("80 euros", change["closed_by"][0]["quote"])
        self.assertNotIn("95 euros", json.dumps(change["closed_by"]))

    def test_cross_note_human_endorsement_captures_and_compares_cleanly(self):
        # Put an inferred Harbor decision in harbor-refunds.md and its human endorsement in a
        # separate note decisions/reviews.md; capture must materialize the endorsement's note so
        # compare succeeds cleanly instead of failing with incomplete_packet.
        for root in (self.dispatch_root, self.current_root):
            with (root / "exograph.toml").open("a", encoding="utf-8") as handle:
                handle.write('\n[legacy]\nalice = "human"\n')
            note = root / "vaults" / CASE["vault"] / CASE["note"]
            updated = note.read_text(encoding="utf-8").replace("#stated", "#inferred", 1)
            note.write_text(updated, encoding="utf-8")
            inferred_line = next(row for row in updated.splitlines() if "50 euros" in row)
            inferred_id = hashlib.sha256(inferred_line[2:].encode("utf-8")).hexdigest()[:12]
            reviews = root / "vaults" / CASE["vault"] / "decisions/reviews.md"
            reviews.write_text(
                "# Reviews\n\n"
                f"- [endorsed] Confirmed [[Harbor refunds#^{inferred_id}]] #stated "
                "(by:alice 2026-02-02) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)\n",
                encoding="utf-8",
            )
        pkt_path, digest = self.capture(self.dispatch_root, out_name="endorsed.json")
        report = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(report["status"], "unchanged")
        self.assertEqual(report["dispatch"]["state"], "current")
        self.assertEqual(report["current"]["state"], "current")
        self.assertIn("50 euros", report["dispatch"]["choices"][0]["quote"])

        # Stripping the endorsement from whole-note read.lines of decisions/reviews.md while
        # keeping its raw text and checksum intact must fail as invalid_packet.
        endorsed_raw = json.loads(pkt_path.read_text(encoding="utf-8"))
        forged_reviews = copy.deepcopy(endorsed_raw)
        for row in forged_reviews["responses"]:
            if (
                row["tool"] == "read"
                and row["args"].get("note") == "decisions/reviews.md"
                and "max_lines" in row["args"]
            ):
                row["body"]["lines"] = []
        forged_reviews, forged_reviews_digest = _rehash(forged_reviews)
        forged_reviews_path = self.home / "forged-reviews.json"
        forged_reviews_path.write_text(json.dumps(forged_reviews), encoding="utf-8")
        res_forged = self.compare_with(self.current_root, forged_reviews_path, forged_reviews_digest)
        self.assertEqual(res_forged["dispatch"]["state"], "unknown")
        self.assertEqual(res_forged["dispatch"]["reason"], "invalid_packet")

    def test_title_only_match_captures_and_compares_as_leads_only(self):
        # A note titled "Mariner" containing only an observation about "Swift courier" (no "Mariner"
        # anywhere in the observation text or source link) must capture and compare cleanly as
        # leads_only, NOT be rejected.
        title_root = shutil.copytree(AXES / "root", self.home / "title-root")
        note = title_root / "vaults" / CASE["vault"] / "decisions/mariner-title.md"
        note.write_text(
            "---\ntitle: Mariner\ntype: decision\nderived: true\nauthor: alice\ncreated: 2026-02-02\n---\n"
            "# Mariner\n\n## Observations\n\n"
            "- [decision] The courier is Swift #stated (by:alice 2026-02-02) src:[[Harbor sync 2026-02-02]] @m2 (2026-02-02)\n",
            encoding="utf-8",
        )
        pkt_path, digest = self.capture(
            title_root, out_name="title-only.json", note="decisions/mariner-title.md", query="Mariner"
        )
        report = self.compare_with(
            title_root, pkt_path, digest, note="decisions/mariner-title.md", query="Mariner"
        )
        self.assertEqual(report["dispatch"]["state"], "unknown")
        self.assertEqual(report["dispatch"]["reason"], "leads_only")
        self.assertEqual(report["current"]["state"], "unknown")
        self.assertEqual(report["current"]["reason"], "leads_only")

    def test_live_skipped_or_contradictory_empty_search_raises_incomplete(self):
        # Live searches returning `skipped`, OR returning empty hits despite the full note
        # containing a matching observation, must raise Incomplete rather than a false negative.
        note_text = self.dispatch_note.read_text(encoding="utf-8")
        checksum = "sha256:" + hashlib.sha256(note_text.encode("utf-8")).hexdigest()
        first_row_num = next(
            idx for idx, row in enumerate(note_text.splitlines(), 1) if "50 euros" in row
        )
        obs_entry = {
            "loc": {
                "vault": CASE["vault"], "note": CASE["note"], "checksum": checksum,
                "lines": [first_row_num, first_row_num], "line_id": FIRST_ID,
            },
            "category": "decision", "provenance": "stated",
            "author": {
                "id": "01234567", "kind": "unknown", "actor": "person:alice",
                "chain": ["person:alice"], "owners": {}, "identity_trust": "local",
                "origin": "implicit",
            },
            "written": "2026-02-02", "date": "2026-02-02",
            "valid": {"from": "2026-02-02"},
            "sources": [], "pointers": [], "anchors": [],
        }

        class MockClient:
            def __init__(self, search_body):
                self.search_body = search_body

            def call(self, tool, args):
                if tool == "read":
                    return True, {
                        "loc": {"vault": CASE["vault"], "note": CASE["note"], "checksum": checksum,
                                "lines": [1, len(note_text.splitlines())]},
                        "text": note_text,
                        "truncated": False,
                        "vaults": [CASE["vault"]],
                        "lines": [obs_entry],
                    }
                if tool == "search":
                    return True, copy.deepcopy(self.search_body)
                raise AssertionError(f"unexpected tool {tool}")

        with self.assertRaises(dh.Incomplete):
            dh._resolve_scoped(
                MockClient({"hits": [], "more": False, "skipped": [{"scope": "notes", "filter": "as_of"}], "vaults": [CASE["vault"]]}),
                CASE["vault"], CASE["note"], DAY, "refund limit",
            )
        with self.assertRaises(dh.Incomplete):
            dh._resolve_scoped(
                MockClient({"hits": [], "more": False, "vaults": [CASE["vault"]]}),
                CASE["vault"], CASE["note"], DAY, "refund limit",
            )

    def test_capture_refuses_out_inside_root_including_via_symlink_and_enforces_size_limit(self):
        # Direct path inside dispatch_root is refused (exit 2) and leaves dispatch_root unchanged.
        inside = self.dispatch_root / "vaults" / CASE["vault"] / "decisions/dispatch.md"
        err = self.run_cli("capture", self.dispatch_root, extra=["--out", str(inside)], expect_code=2)
        self.assertIn("outside --root", err)
        self.assertFalse(inside.exists())

        # Path inside dispatch_root reached via an external directory symlink is also refused.
        alias = self.home / "vault-alias"
        alias.symlink_to(self.dispatch_root / "vaults" / CASE["vault"] / "decisions")
        via_link = alias / "dispatch.json"
        err_link = self.run_cli("capture", self.dispatch_root, extra=["--out", str(via_link)], expect_code=2)
        self.assertIn("outside --root", err_link)
        self.assertFalse((self.dispatch_root / "vaults" / CASE["vault"] / "decisions/dispatch.json").exists())

        # Capture refuses to overwrite an existing output file (exit 2).
        pkt_path, _ = self.capture(self.dispatch_root, out_name="existing.json")
        self.run_cli("capture", self.dispatch_root, extra=["--out", str(pkt_path)], expect_code=2)

        # Capture fails cleanly (exit 1) and creates no file when the note is absent.
        missing_out = self.home / "never-created.json"
        err_missing = self.run_cli(
            "capture",
            self.dispatch_root,
            note="decisions/absent.md",
            extra=["--out", str(missing_out)],
            expect_code=1,
        )
        self.assertIn("not_found", err_missing)
        self.assertFalse(missing_out.exists())

        # Filesystem identity aliases for BOTH root and a descendant directory (e.g. a Linux
        # bind mount of ROOT/vaults/team/harbor/decisions) are rejected even when lexical paths differ.
        descendant = self.dispatch_root / "vaults" / CASE["vault"] / "decisions"
        for label, target_dir in (("root-alias", self.dispatch_root), ("descendant-bind", descendant)):
            other_dir = self.home / label
            other_dir.mkdir()
            target_stat = os.stat(target_dir)
            real_stat = os.stat

            def fake_stat(path, *args, _other=other_dir, _stat=target_stat, **kwargs):
                if Path(path) == _other:
                    return _stat
                return real_stat(path, *args, **kwargs)

            with patch("packet.os.stat", side_effect=fake_stat):
                with self.assertRaisesRegex(ValueError, "outside --root"):
                    pkt.validate_out_path(other_dir / "dispatch.json", self.dispatch_root)

        # Output containment must fail closed when root directory enumeration cannot complete:
        # 1) depth > 64, 2) directory count > limit, 3) unreadable subdirectory inside root.
        deep_root = shutil.copytree(AXES / "root", self.home / "deep-root")
        cursor = deep_root / "extra"
        for idx in range(66):
            cursor = cursor / f"d{idx}"
        cursor.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "depth limit"):
            pkt.validate_out_path(self.home / "out-deep.json", deep_root)

        with patch.object(pkt, "_MAX_ROOT_DIRS", 2):
            with self.assertRaisesRegex(ValueError, "count limit"):
                pkt.validate_out_path(self.home / "out-count.json", self.dispatch_root)

        unreadable_root = shutil.copytree(AXES / "root", self.home / "unreadable-root")
        locked = unreadable_root / "locked"
        locked.mkdir()
        locked.chmod(0o000)
        self.addCleanup(lambda: locked.chmod(0o700))
        with self.assertRaisesRegex(ValueError, "cannot open|cannot enumerate"):
            pkt.validate_out_path(self.home / "out-locked.json", unreadable_root)

        # Capture-to-replay parity exercised through capture_packet itself: a live server returning
        # a hit-level cut=True causes capture_packet to fail cleanly (incomplete_packet).
        real_serve = dh.serve_scratch
        from contextlib import contextmanager

        @contextmanager
        def cut_hit_serve(*args, **kwargs):
            with real_serve(*args, **kwargs) as (client, status, server):
                class CutHitClient:
                    def call(self, tool, call_args):
                        ok, body = client.call(tool, call_args)
                        if ok and tool == "search" and body.get("hits"):
                            body = copy.deepcopy(body)
                            body["hits"][0]["cut"] = True
                        return ok, body
                yield CutHitClient(), status, server

        with patch.object(dh, "serve_scratch", side_effect=cut_hit_serve):
            with self.assertRaises(pkt.PacketError) as cut_ctx:
                dh.capture_packet(
                    str(BINARY), self.dispatch_root, "person:alice", [],
                    CASE["vault"], CASE["note"], DAY, "refund limit"
                )
        self.assertEqual(cut_ctx.exception.reason, "incomplete_packet")

        # Serialized packet size limit exercised through main() CLI: exits 1 and creates no file.
        oversized_out = self.home / "oversized-never-created.json"
        cli_argv = [
            "dispatch_history.py", "capture",
            "--binary", str(BINARY), "--root", str(self.dispatch_root), "--as", "person:alice",
            "--vault", CASE["vault"], "--note", CASE["note"], "--effective", DAY,
            "--out", str(oversized_out), "refund limit",
        ]
        from contextlib import redirect_stderr
        err_buf = io.StringIO()
        with patch.object(pkt, "MAX_PACKET_BYTES", 64), patch.object(sys, "argv", cli_argv), redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as exit_ctx:
                dh.main()
        self.assertEqual(exit_ctx.exception.code, 1)
        self.assertIn("packet_too_large", err_buf.getvalue())
        self.assertFalse(oversized_out.exists())

        # Both capture and compare write raw UTF-8 bytes to stdout regardless of PYTHONIOENCODING=latin-1.
        utf8_root = shutil.copytree(AXES / "root", self.home / "utf8-root")
        utf8_note = utf8_root / "vaults" / CASE["vault"] / CASE["note"]
        utf8_note.write_text(
            utf8_note.read_text(encoding="utf-8").replace("Harbor refund", "Café € refund"),
            encoding="utf-8",
        )
        env = {"HOME": str(self.home), "PATH": os.defpath, "PYTHONIOENCODING": "latin-1"}
        done_cap = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "capture",
             "--binary", str(BINARY), "--root", str(utf8_root), "--as", "person:alice",
             "--vault", CASE["vault"], "--note", CASE["note"], "--effective", DAY, "refund limit"],
            env=env, cwd=self.home, capture_output=True, timeout=60,
        )
        self.assertEqual(done_cap.returncode, 0, done_cap.stderr)
        stdout_pkt = self.home / "from-stdout.json"
        stdout_pkt.write_bytes(done_cap.stdout)
        parsed = json.loads(pkt.read_packet_file(stdout_pkt))
        self.assertIn("Café €", json.dumps(parsed, ensure_ascii=False))

        done_cmp = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "compare",
             "--binary", str(BINARY), "--root", str(utf8_root), "--as", "person:alice",
             "--vault", CASE["vault"], "--note", CASE["note"], "--effective", DAY,
             "--packet", str(stdout_pkt), "--expected-digest", parsed["digest"], "refund limit"],
            env=env, cwd=self.home, capture_output=True, timeout=60,
        )
        self.assertEqual(done_cmp.returncode, 0, done_cmp.stderr)
        cmp_parsed = json.loads(done_cmp.stdout.decode("utf-8"))
        self.assertEqual(cmp_parsed["status"], "unchanged")
        self.assertIn("Café €", cmp_parsed["dispatch"]["choices"][0]["quote"])

    def test_known_feb_20_gap_and_preserved_capture_contrast(self):
        # Derive effective day, query, and expected line IDs directly from eval/time_axes/case.json.
        self.add_line(self.current_note, LATE)
        known_q = next(q for q in CASE["questions"] if q["id"] == "known-feb-20")
        effective_day = known_q["on"]
        query = known_q["query"]
        expected_dispatch_id = CASE["lines"][known_q["after"][0]]["line_id"]
        nearest_as_of = next(n for n in known_q["nearest"] if "as_of" in n["call"])
        expected_current_id = CASE["lines"][nearest_as_of["after"][0]]["line_id"]
        self.assertNotEqual(expected_dispatch_id, expected_current_id)

        pkt_path, digest = self.capture(
            self.dispatch_root, out_name="known-feb-20.json", effective=effective_day, query=query
        )

        # Without a preserved capture, current reading alone returns the post-correction choice
        # (matching nearest as_of) and leaves historical dispatch evidence unknown.
        without_capture = self.run_cli(
            "compare", self.current_root, effective=effective_day, query=query
        )
        self.assertTrue(without_capture["current"]["choices"][0]["id"].endswith(expected_current_id))
        self.assertEqual(without_capture["dispatch"]["state"], "unknown")
        self.assertFalse(without_capture["supportable_claims"]["dispatch_evidence_known"])

        # With the preserved dispatch capture, originally evidenced dispatch choice is recovered
        # alongside the current choice and cited superseding difference.
        with_capture = self.compare_with(
            self.current_root, pkt_path, digest, effective=effective_day, query=query
        )
        self.assertTrue(with_capture["dispatch"]["choices"][0]["id"].endswith(expected_dispatch_id))
        self.assertTrue(with_capture["current"]["choices"][0]["id"].endswith(expected_current_id))
        self.assertEqual(with_capture["difference"]["kind"], "superseded_after_dispatch")
        self.assertTrue(with_capture["supportable_claims"]["comparison_supported"])

    def test_configured_repos_attempt_no_network_fetch(self):
        # Raw TCP listener catches every incoming connection regardless of HTTP verb.
        connections = []
        stop = threading.Event()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(5)
        sock.settimeout(0.1)
        port = sock.getsockname()[1]

        def accept_loop():
            while not stop.is_set():
                try:
                    conn, peer = sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                connections.append(peer)
                conn.close()

        thread = threading.Thread(target=accept_loop, daemon=True)
        thread.start()

        def cleanup():
            stop.set()
            sock.close()
            thread.join(timeout=2)

        self.addCleanup(cleanup)

        for cfg_path in (self.dispatch_root / "exograph.toml", self.current_root / "exograph.toml"):
            with cfg_path.open("a", encoding="utf-8") as handle:
                handle.write(f'\n[[repo]]\nid = "demo"\nurl = "http://127.0.0.1:{port}/demo.git"\n')

        pkt_path, digest = self.capture(self.dispatch_root, out_name="offline.json")
        res = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(res["status"], "unchanged")
        self.assertEqual(connections, [], f"unexpected network connections: {connections}")

    def test_reordered_disputed_choices_are_unchanged(self):
        def receipt(ident, quote):
            return {
                "id": ident, "vault": CASE["vault"], "note": CASE["note"], "line": 12,
                "quote": quote, "from": "2026-02-02", "to": None, "date": "2026-02-02",
                "written": "2026-02-02", "by": {"actor": "person:alice", "kind": "human", "chain": ["person:alice"]},
                "sources": [], "anchors": [], "replaces": [], "replaced_by": [],
            }

        a = receipt("team/harbor:decisions/harbor-refunds.md#^aaaaaaaaaaaa", "A")
        b = receipt("team/harbor:decisions/harbor-refunds.md#^bbbbbbbbbbbb", "B")
        d_reading = {**dh.empty_reading("disputed", "contradiction"), "choices": [a, b]}
        c_reading = {**dh.empty_reading("disputed", "contradiction"), "choices": [b, a]}

        status, diff, claims = dh._describe_difference(d_reading, c_reading, None)
        self.assertEqual(status, "unchanged")
        self.assertEqual(diff["kind"], "unchanged")
        self.assertEqual(diff["changes"], [])
        self.assertFalse(claims["dispatch_differs_from_current"])

    def test_code_anchor_sets_code_not_checked_warning(self):
        anchor = "code://github.com/acme/harbor/src/refunds.rs#LIMIT@" + "a" * 40
        for note_path in (self.dispatch_note, self.current_note):
            text = note_path.read_text(encoding="utf-8")
            note_path.write_text(
                text.replace("src:[[Harbor sync 2026-02-02]] @m1", anchor), encoding="utf-8"
            )
        pkt_path, digest = self.capture(self.dispatch_root, out_name="anchor.json")
        res = self.compare_with(self.current_root, pkt_path, digest)
        self.assertEqual(res["status"], "unchanged")
        for side in (res["dispatch"], res["current"]):
            self.assertIn("code_not_checked", side["warnings"])
            self.assertNotIn("drift", side["choices"][0]["anchors"][0])


if __name__ == "__main__":
    unittest.main()
