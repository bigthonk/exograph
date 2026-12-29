"""Integration and unit tests for dispatch-history against the portable server and eval/time_axes."""

import copy
import hashlib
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
import packet as pkt  # noqa: E402


def tree_snapshot(root: Path):
    """Capture entries, file bytes, and metadata ctimes (catches transient index/event writes)."""
    return {
        p.relative_to(root): (p.lstat().st_ctime_ns, p.read_bytes() if p.is_file() else None)
        for p in [root, *sorted(root.rglob("*"))]
    }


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

    def test_harbor_late_correction_and_roots_unchanged(self):
        # Capture before correction; append Harbor's March 10 backdated correction to current root.
        packet_path, digest = self.capture(self.dispatch_root, tmpdir_root=self.dispatch_root)
        self.add_line(self.current_note, LATE)

        report = self.run_cli(
            "compare",
            self.current_root,
            extra=["--packet", str(packet_path), "--expected-digest", digest],
            tmpdir_root=self.current_root,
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
        report = self.run_cli(
            "compare",
            live_root,
            extra=["--packet", str(packet_path), "--expected-digest", digest],
            tmpdir_root=live_root,
        )
        self.assertEqual(tree_snapshot(live_root), before_live)
        self.assertEqual(report["status"], "changed")
        self.assertEqual(report["difference"]["kind"], "superseded_after_dispatch")
        self.assertIn("50 euros", report["dispatch"]["choices"][0]["quote"])
        self.assertIn("80 euros", report["current"]["choices"][0]["quote"])
        self.assertEqual(report["current"]["choices"][0]["by"]["kind"], "human")

    def test_no_change_control_and_same_choice_later_superseded(self):
        # Control 1: no change between dispatch and current on 2026-02-20.
        pkt_feb20, digest_feb20 = self.capture(self.dispatch_root, out_name="feb20.json")
        same = self.run_cli(
            "compare",
            self.current_root,
            extra=["--packet", str(pkt_feb20), "--expected-digest", digest_feb20],
        )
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

        # Control 2: effective 2026-02-10 before and after the March 10 correction (which starts Feb 16).
        pkt_feb10, _ = self.capture(self.dispatch_root, out_name="feb10.json", effective="2026-02-10")
        self.add_line(self.current_note, LATE)
        feb10 = self.run_cli(
            "compare",
            self.current_root,
            effective="2026-02-10",
            extra=["--packet", str(pkt_feb10)],
        )
        self.assertEqual(feb10["status"], "unchanged")
        self.assertEqual(feb10["difference"]["kind"], "same_choice_later_superseded")
        self.assertFalse(feb10["supportable_claims"]["dispatch_differs_from_current"])
        self.assertEqual(feb10["difference"]["changes"][0]["new_to"], "2026-02-16")
        self.assertTrue(feb10["difference"]["changes"][0]["superseded_by"][0]["id"].endswith(LATE_ID))

    def test_missing_capture_is_unknown_and_does_not_infer_from_timestamps(self):
        self.add_line(self.current_note, LATE)

        # Case 1: --packet omitted entirely.
        omitted = self.run_cli("compare", self.current_root)
        # Case 2: --packet points to a nonexistent path.
        missing_file = self.run_cli(
            "compare", self.current_root, extra=["--packet", str(self.home / "absent.json")]
        )
        self.assertEqual(omitted, missing_file)

        self.assertEqual(omitted["status"], "unknown")
        self.assertEqual(omitted["dispatch"]["state"], "unknown")
        self.assertEqual(omitted["dispatch"]["reason"], "missing_packet")
        self.assertEqual(omitted["dispatch"]["choices"], [])
        self.assertNotIn("50 euros", json.dumps(omitted["dispatch"]))
        self.assertNotIn(FIRST_ID, json.dumps(omitted["dispatch"]))

        # Current reading is still supported (80 euros), while comparison is not.
        self.assertEqual(omitted["current"]["state"], "current")
        self.assertIn("80 euros", omitted["current"]["choices"][0]["quote"])
        self.assertEqual(omitted["difference"]["kind"], "unknown")
        self.assertEqual(omitted["difference"]["reason"], "missing_packet")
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

    def test_mismatched_and_invalid_packets_are_unknown(self):
        self.add_line(self.current_note, LATE)
        pkt_path, digest = self.capture(self.dispatch_root, out_name="feb20.json")
        pkt_feb10, _ = self.capture(self.dispatch_root, out_name="feb10.json", effective="2026-02-10")
        pkt_courier, _ = self.capture(self.dispatch_root, out_name="courier.json", query="courier")

        # Wrong effective day.
        wrong_day = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_feb10)])
        self.assertEqual(wrong_day["dispatch"]["reason"], "mismatched_packet")
        self.assertEqual(wrong_day["dispatch"]["choices"], [])
        self.assertFalse(wrong_day["supportable_claims"]["dispatch_evidence_known"])

        # Wrong query (must also not leak "Swift" courier text from the mismatched packet).
        wrong_query = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_courier)])
        self.assertEqual(wrong_query["dispatch"]["reason"], "mismatched_packet")
        self.assertNotIn("Swift", json.dumps(wrong_query))

        # Wrong expected digest.
        wrong_digest = self.run_cli(
            "compare",
            self.current_root,
            extra=["--packet", str(pkt_path), "--expected-digest", "sha256:" + "0" * 64],
        )
        self.assertEqual(wrong_digest["dispatch"]["reason"], "mismatched_packet")

        # Tampered digest / modified payload.
        raw = json.loads(pkt_path.read_text(encoding="utf-8"))
        tampered_path = self.home / "tampered.json"
        tampered = copy.deepcopy(raw)
        tampered["caller"]["actor"] = "person:bob"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        res_tampered = self.run_cli("compare", self.current_root, extra=["--packet", str(tampered_path)])
        self.assertEqual(res_tampered["dispatch"]["reason"], "invalid_packet")

        # Duplicate JSON key.
        dup_path = self.home / "dup.json"
        dup_path.write_text('{"version": 1, "version": 1}', encoding="utf-8")
        res_dup = self.run_cli("compare", self.current_root, extra=["--packet", str(dup_path)])
        self.assertEqual(res_dup["dispatch"]["reason"], "invalid_packet")

        # Symlink packet path.
        link_path = self.home / "link.json"
        link_path.symlink_to(pkt_path)
        res_link = self.run_cli("compare", self.current_root, extra=["--packet", str(link_path)])
        self.assertEqual(res_link["dispatch"]["reason"], "invalid_packet")

        # Packet with a cut or skipped response (recomputed digest to test semantic validator).
        cut_body = {k: v for k, v in copy.deepcopy(raw).items() if k != "digest"}
        cut_body["responses"][0]["body"]["cut"] = True
        cut_pkt = {**cut_body, "digest": pkt.compute_digest(cut_body)}
        cut_path = self.home / "cut.json"
        cut_path.write_text(json.dumps(cut_pkt), encoding="utf-8")
        res_cut = self.run_cli("compare", self.current_root, extra=["--packet", str(cut_path)])
        self.assertEqual(res_cut["dispatch"]["reason"], "incomplete_packet")

        # Packet missing a required search response.
        incomplete_body = {k: v for k, v in copy.deepcopy(raw).items() if k != "digest"}
        incomplete_body["responses"] = [r for r in incomplete_body["responses"] if r["tool"] != "links"]
        incomplete_pkt = {**incomplete_body, "digest": pkt.compute_digest(incomplete_body)}
        incomplete_path = self.home / "incomplete.json"
        incomplete_path.write_text(json.dumps(incomplete_pkt), encoding="utf-8")
        res_inc = self.run_cli("compare", self.current_root, extra=["--packet", str(incomplete_path)])
        self.assertEqual(res_inc["dispatch"]["reason"], "incomplete_packet")

        # Cross-vault hit smuggled into packet.
        smuggled_body = {k: v for k, v in copy.deepcopy(raw).items() if k != "digest"}
        for row in smuggled_body["responses"]:
            if row["tool"] == "search" and row["body"]["hits"]:
                row["body"]["hits"][0]["loc"]["vault"] = "person/alice"
                break
        smuggled_pkt = {**smuggled_body, "digest": pkt.compute_digest(smuggled_body)}
        smuggled_path = self.home / "smuggled.json"
        smuggled_path.write_text(json.dumps(smuggled_pkt), encoding="utf-8")
        res_smuggled = self.run_cli("compare", self.current_root, extra=["--packet", str(smuggled_path)])
        self.assertEqual(res_smuggled["dispatch"]["reason"], "invalid_packet")

    def test_access_boundaries_and_newly_restricted_content_withheld(self):
        pkt_path, _ = self.capture(self.dispatch_root)
        self.add_line(self.current_note, LATE)

        # Add bob (no team) and an agent with ceiling=["org"] and one with ceiling=["team"].
        config = self.current_root / "exograph.toml"
        with config.open("a", encoding="utf-8") as handle:
            handle.write(
                '\n[people.bob]\n'
                '[agents.narrow]\nowner = "person:alice"\nceiling = ["org"]\n'
                '[agents.team-helper]\nowner = "person:alice"\nceiling = ["team"]\n'
            )

        # Authorized team agent gets the same comparison as alice.
        team_agent = self.run_cli(
            "compare",
            self.current_root,
            actor="agent:team-helper",
            chain=["person:alice"],
            extra=["--packet", str(pkt_path)],
        )
        self.assertEqual(team_agent["status"], "changed")
        self.assertIn("50 euros", team_agent["dispatch"]["choices"][0]["quote"])

        # Unauthorized person:bob and narrow agent must see no packet content.
        denied_bob = self.run_cli(
            "compare", self.current_root, actor="person:bob", extra=["--packet", str(pkt_path)]
        )
        denied_agent = self.run_cli(
            "compare",
            self.current_root,
            actor="agent:narrow",
            chain=["person:alice"],
            extra=["--packet", str(pkt_path)],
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
        revoked_alice = self.run_cli(
            "compare", self.current_root, actor="person:alice", extra=["--packet", str(pkt_path)]
        )
        self.assertEqual(revoked_alice, denied_bob)

        config.write_text(original_config, encoding="utf-8")
        self.current_note.unlink()
        deleted_note = self.run_cli(
            "compare", self.current_root, actor="person:alice", extra=["--packet", str(pkt_path)]
        )
        self.assertEqual(deleted_note, revoked_alice)

    def test_redacted_observation_line_is_not_displayed_from_packet(self):
        # At dispatch, the 50-euro line existed. Later it is redacted/removed from the note
        # while the note itself remains readable. The tool must NOT echo the redacted line.
        pkt_path, _ = self.capture(self.dispatch_root)
        text = self.current_note.read_text(encoding="utf-8")
        redacted = "\n".join(line for line in text.splitlines() if "50 euros" not in line) + "\n"
        self.current_note.write_text(redacted, encoding="utf-8")

        report = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(report["dispatch"]["state"], "unknown")
        self.assertEqual(report["dispatch"]["reason"], "restricted_or_unavailable")
        self.assertEqual(report["dispatch"]["choices"], [])
        self.assertNotIn("50 euros", json.dumps(report))
        self.assertNotIn(FIRST_ID, json.dumps(report))
        # The note title ("Harbor refunds") still partially matches "refund", so current is leads_only.
        self.assertEqual(report["current"]["state"], "unknown")
        self.assertEqual(report["current"]["reason"], "leads_only")
        self.assertFalse(report["supportable_claims"]["dispatch_evidence_known"])

        # Redacting a line whose words are not in the title yields a clean negative current result
        # while still withholding the redacted dispatch line.
        pkt_courier, _ = self.capture(self.dispatch_root, out_name="courier-redact.json", query="courier")
        no_courier = "\n".join(line for line in text.splitlines() if "courier" not in line) + "\n"
        self.current_note.write_text(no_courier, encoding="utf-8")
        courier_report = self.run_cli(
            "compare", self.current_root, query="courier", extra=["--packet", str(pkt_courier)]
        )
        self.assertEqual(courier_report["dispatch"]["reason"], "restricted_or_unavailable")
        self.assertNotIn("Swift", json.dumps(courier_report))
        self.assertEqual(courier_report["current"]["state"], "none")
        self.assertEqual(courier_report["current"]["reason"], "no_matching_observation")
        self.assertFalse(courier_report["supportable_claims"]["dispatch_evidence_known"])
        self.assertTrue(courier_report["supportable_claims"]["current_evidence_known"])

    def test_withdrawn_after_dispatch(self):
        # Capture 50 euros at dispatch, then add a backdated superseder that ends before 2026-02-20
        # so nothing holds on 2026-02-20 in the current reading.
        pkt_path, _ = self.capture(self.dispatch_root, out_name="withdraw.json")
        short_lived = (
            "- [supersedes] @effective[2026-02-16,2026-02-18) The Harbor refund limit is 80 euros; "
            f"replaces [[Harbor refunds#^{FIRST_ID}]] #stated (by:alice 2026-03-10) "
            "src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)"
        )
        self.add_line(self.current_note, short_lived)
        report = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(report["status"], "changed")
        self.assertEqual(report["dispatch"]["state"], "current")
        self.assertEqual(report["current"]["state"], "none")
        self.assertEqual(report["current"]["reason"], "ended")
        self.assertEqual(report["difference"]["kind"], "withdrawn_after_dispatch")
        self.assertTrue(report["supportable_claims"]["dispatch_differs_from_current"])
        self.assertEqual(report["difference"]["changes"][0]["ended"]["on"], "2026-02-16")

    def test_removed_source_file_metadata_is_not_leaked_from_packet(self):
        pkt_path, _ = self.capture(self.dispatch_root)
        src_file = self.current_root / "vaults" / CASE["vault"] / "sources/meetings/harbor-sync-2026-02-02.md"
        src_file.unlink()

        report = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(report["status"], "unchanged")
        dispatch_src = report["dispatch"]["choices"][0]["sources"][0]
        self.assertIsNone(dispatch_src["file"])
        self.assertFalse(dispatch_src["resolved"])
        self.assertIn("incomplete_evidence", report["dispatch"]["warnings"])
        self.assertNotIn("harbor-sync-2026-02-02.md", json.dumps(report))

    def test_negative_result_distinguished_from_missing_data(self):
        # 1. Harbor 2026-01-20 (before 2026-02-02 start): genuine negative result (none / not_yet).
        pkt_jan, _ = self.capture(self.dispatch_root, out_name="jan20.json", effective="2026-01-20")
        jan = self.run_cli(
            "compare", self.current_root, effective="2026-01-20", extra=["--packet", str(pkt_jan)]
        )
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
        pkt_box, _ = self.capture(self.dispatch_root, out_name="box.json", query="box supplier")
        box = self.run_cli(
            "compare", self.current_root, query="box supplier", extra=["--packet", str(pkt_box)]
        )
        self.assertEqual(box["status"], "unknown")
        self.assertEqual(box["dispatch"]["state"], "unknown")
        self.assertEqual(box["dispatch"]["reason"], "undated")
        self.assertEqual(box["current"]["state"], "unknown")
        self.assertEqual(box["current"]["reason"], "undated")
        self.assertFalse(box["supportable_claims"]["dispatch_evidence_known"])
        self.assertFalse(box["supportable_claims"]["current_evidence_known"])
        self.assertFalse(box["supportable_claims"]["comparison_supported"])

        # 3. Unmatched query on a complete readable note -> negative result (none / no_matching_observation).
        pkt_none, _ = self.capture(self.dispatch_root, out_name="none.json", query="customs tariff")
        none_res = self.run_cli(
            "compare", self.current_root, query="customs tariff", extra=["--packet", str(pkt_none)]
        )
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
        added = self.run_cli(
            "compare", self.current_root, query="customs tariff", extra=["--packet", str(pkt_none)]
        )
        self.assertEqual(added["status"], "changed")
        self.assertEqual(added["dispatch"]["state"], "none")
        self.assertEqual(added["current"]["state"], "current")
        self.assertEqual(added["difference"]["kind"], "added_after_dispatch")
        self.assertIn("5 percent", added["difference"]["changes"][0]["current"]["quote"])

    def test_later_contradiction_unconfirmed_replacement_and_cross_note(self):
        pkt_path, _ = self.capture(self.dispatch_root)

        # 1. Later contradiction opens a dispute.
        self.add_line(self.current_note, LATE.replace("[supersedes]", "[contradiction]"))
        disputed = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(disputed["status"], "changed")
        self.assertEqual(disputed["current"]["state"], "disputed")
        self.assertEqual(disputed["difference"]["kind"], "disputed_after_dispatch")
        self.assertTrue(disputed["supportable_claims"]["dispatch_differs_from_current"])

        # 2. Unconfirmed inferred replacement leaves current unknown while dispatch remains known.
        base_text = self.dispatch_note.read_text(encoding="utf-8")
        self.current_note.write_text(base_text + LATE.replace("#stated", "#inferred") + "\n", encoding="utf-8")
        unconf = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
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
        cross_res = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(cross_res["status"], "changed")
        self.assertEqual(cross_res["difference"]["kind"], "superseded_after_dispatch")
        self.assertEqual(cross_res["current"]["choices"][0]["note"], "decisions/exception.md")

    def test_configured_repos_stay_offline_and_capture_errors(self):
        # Configured [[repo]] must never trigger fetches or mutate either root.
        for cfg_path in (self.dispatch_root / "exograph.toml", self.current_root / "exograph.toml"):
            with cfg_path.open("a", encoding="utf-8") as handle:
                handle.write('\n[[repo]]\nid = "demo"\nurl = "./missing-remote"\n')
        pkt_path, _ = self.capture(self.dispatch_root, out_name="offline.json")
        res = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(res["status"], "unchanged")

        # Capture refuses to overwrite an existing output file (exit 2).
        self.run_cli("capture", self.dispatch_root, extra=["--out", str(pkt_path)], expect_code=2)

        # Capture fails cleanly (exit 1) and creates no file when the note is absent.
        missing_out = self.home / "never-created.json"
        err = self.run_cli(
            "capture",
            self.dispatch_root,
            note="decisions/absent.md",
            extra=["--out", str(missing_out)],
            expect_code=1,
        )
        self.assertIn("not_found", err)
        self.assertFalse(missing_out.exists())

    def test_code_anchor_sets_code_not_checked_warning(self):
        anchor = "code://github.com/acme/harbor/src/refunds.rs#LIMIT@" + "a" * 40
        for note_path in (self.dispatch_note, self.current_note):
            text = note_path.read_text(encoding="utf-8")
            note_path.write_text(
                text.replace("src:[[Harbor sync 2026-02-02]] @m1", anchor), encoding="utf-8"
            )
        pkt_path, _ = self.capture(self.dispatch_root, out_name="anchor.json")
        res = self.run_cli("compare", self.current_root, extra=["--packet", str(pkt_path)])
        self.assertEqual(res["status"], "unchanged")
        for side in (res["dispatch"], res["current"]):
            self.assertIn("code_not_checked", side["warnings"])
            self.assertNotIn("drift", side["choices"][0]["anchors"][0])


if __name__ == "__main__":
    unittest.main()
