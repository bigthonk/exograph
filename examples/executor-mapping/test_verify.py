"""Unit and live Exograph integration tests for examples/executor-mapping."""

import copy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import replay  # noqa: E402
import verify  # noqa: E402

BINARY = replay.default_binary()
HAS_BINARY = bool(shutil.which(BINARY) or Path(BINARY).exists())


def snapshot_tree(root):
    entries = {}
    for path in sorted(Path(root).rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_file():
            entries[rel] = path.read_bytes()
        elif path.is_dir():
            entries[rel] = "<dir>"
    return entries


class OfflineValidationTests(unittest.TestCase):
    def test_rejects_malformed_and_duplicate_json(self):
        with self.assertRaises(verify.InputError):
            verify.decode_json_bytes(b'{"a": 1, "a": 2}')
        with self.assertRaises(verify.InputError):
            verify.decode_json_bytes(b'{"a": NaN}')
        with self.assertRaises(verify.InputError):
            verify.decode_json_bytes(b"[]")
        with self.assertRaises(verify.InputError):
            verify.decode_json_bytes(b"{" + b" " * (verify.MAX_JSON_BYTES + 1) + b"}")

    def test_scoped_project_and_ref_parsing(self):
        self.assertEqual(
            verify.parse_ref("team/peak/exploration/Peak.md#^0123456789ab"),
            ("team/peak", "exploration/Peak.md", "0123456789ab"),
        )
        self.assertEqual(
            verify.parse_ref("org/mappings/peak-register.md#^abcdef012345"),
            ("org", "mappings/peak-register.md", "abcdef012345"),
        )
        for bad in (
            "team/peak/../secret.md#^0123456789ab",
            "other/vault/exploration/Peak.md#^0123456789ab",
            "team/peak/exploration/Peak.md#^short",
            "team/peak/exploration/Peak.txt#^0123456789ab",
        ):
            with self.assertRaises(verify.InputError):
                verify.parse_ref(bad)
        with self.assertRaises(verify.InputError):
            verify.parse_scoped_project({"principal": "city", "vault": "org", "project": "history"})

    def test_inverted_interval_rejected_as_invalid_input(self):
        mapping = {
            "version": 1,
            "mapping_id": "m1",
            "issuer": "person:carol",
            "allowed_operation": "trial_closure",
            "valid_from": "2026-05-01",
            "valid_to": "2026-05-01",
            "destination": {
                "alias": "a1",
                "executor_project": {"principal": "city", "vault": "org", "project": "Quill"},
                "receiving_project": {"principal": "city", "vault": "org", "project": "Peak"},
            },
            "aliases": [{
                "alias": "a1",
                "executor_project": {"principal": "city", "vault": "org", "project": "Quill"},
                "receiving_project": {"principal": "city", "vault": "org", "project": "Peak"},
                "evidence": {
                    "vault": "org",
                    "note": "mappings/a.md",
                    "line_id": "0123456789ab",
                    "checksum": "sha256:" + "0" * 64,
                    "source_id": "sha256:" + "1" * 64,
                },
            }],
        }
        with self.assertRaises(verify.InputError):
            verify.validate_mapping(mapping)

    def test_missing_cli_files_return_unknown_without_leaking_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_dir = Path(tmp) / "private-dir-token"
            secret_dir.mkdir()
            proc = subprocess.run(
                [
                    sys.executable, "-I", "-B", str(HERE / "verify.py"),
                    "--root", str(secret_dir),
                    "--as", "person:carol",
                    "--handoff", str(secret_dir / "missing-handoff.json"),
                    "--mapping", str(secret_dir / "missing-mapping.json"),
                ],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stderr, "")
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(report["coverage"], "incomplete")
            self.assertFalse(report["access_rights"]["grants_access"])
            self.assertFalse(report["execution_permission"]["authorized"])
            self.assertFalse(report["execution_permission"]["grant_created"])
            self.assertIsNone(report["execution_permission"]["allowed_operation"])
            self.assertNotIn("private-dir-token", proc.stdout)


@unittest.skipUnless(HAS_BINARY, "build rattle/rust debug exograph or set EXOGRAPH")
class LiveExecutorMappingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = replay.SyntheticFixture(tmp.name, BINARY)
        self.fx.setup_two_registers()

    def assert_never_grants(self, report):
        self.assertIn("mapping_evidence", report)
        self.assertIn("access_rights", report)
        self.assertIn("execution_permission", report)
        self.assertIs(report["access_rights"]["grants_access"], False)
        self.assertIs(report["execution_permission"]["authorized"], False)
        self.assertIs(report["execution_permission"]["grant_created"], False)
        if report["status"] != "verified":
            self.assertIsNone(report["execution_permission"]["allowed_operation"])

    def record_calls(self, actor, handoff, mapping, *, check_today=None):
        """Capture every real MCP call across two passes for assertion and mutation."""
        day = check_today or datetime.now(timezone.utc).date()
        real_server = verify.mcp.Server(BINARY, str(self.fx.root), ["--as", actor])
        recorded = []
        try:
            real_server.handshake("recorder", "1")
            orig_call = real_server.call

            def recording_call(tool, args):
                reply = orig_call(tool, args)
                recorded.append((tool, copy.deepcopy(args), copy.deepcopy(reply)))
                return reply

            real_server.call = recording_call
            h_val = verify.validate_handoff(handoff)
            m_val = verify.validate_mapping(mapping)
            r1, s1 = verify.run_pass(real_server, [actor], h_val, m_val, day)
            r2, s2 = verify.run_pass(real_server, [actor], h_val, m_val, day)
            self.assertEqual((r1, s1), (r2, s2))
        finally:
            real_server.close()
            if real_server.proc.stdout is not None:
                real_server.proc.stdout.close()
        return recorded, r1

    def replay_recorded(self, replies, handoff, mapping, *, actor="person:carol", check_today=None):
        day = check_today or datetime.now(timezone.utc).date()
        queue = list(replies)

        class FakeServer:
            def __init__(self, *_a, **_kw):
                self.proc = type("P", (), {"stdout": None})()

            def handshake(self, *_a):
                return {}

            def call(self, _tool, _args):
                return queue.pop(0)[2]

            def close(self):
                return 0

        with patch.object(verify.mcp, "Server", FakeServer):
            return verify.verify(BINARY, self.fx.root, actor, handoff, mapping, today=day)

    def test_two_differently_named_registers_and_rebuild_invariance(self):
        before_vaults = snapshot_tree(self.fx.root / "vaults")
        before_config = (self.fx.root / "exograph.toml").read_bytes()
        code1, peak, err1 = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        code2, ash, err2 = self.fx.run_verify(self.fx.ash_handoff, self.fx.ash_mapping)
        after_vaults = snapshot_tree(self.fx.root / "vaults")
        after_config = (self.fx.root / "exograph.toml").read_bytes()

        self.assertEqual(before_vaults, after_vaults, "verifier must never modify vaults")
        self.assertEqual(before_config, after_config, "verifier must never modify config")
        self.assertEqual((err1, code1, peak["status"], peak["coverage"]), ("", 0, "verified", "complete"))
        self.assertEqual((err2, code2, ash["status"], ash["coverage"]), ("", 0, "verified", "complete"))
        self.assert_never_grants(peak)
        self.assert_never_grants(ash)

        self.assertEqual(peak["mapping_evidence"]["supported_aliases"], ["a1", "b1", "c1"])
        self.assertEqual(
            peak["mapping_evidence"]["destination"]["receiving_project"]["project"], "Peak"
        )
        self.assertEqual(ash["mapping_evidence"]["supported_aliases"], ["a1", "b1", "c1"])
        self.assertEqual(
            ash["mapping_evidence"]["destination"]["receiving_project"]["project"], "Ash"
        )
        self.assertEqual(peak["access_rights"]["caller_chain"], ["person:carol"])
        self.assertIn("team/peak", peak["access_rights"]["readable_vaults"])
        self.assertEqual(peak["mapping_evidence"]["issuer"], "person:carol")
        self.assertEqual(peak["mapping_evidence"]["allowed_operation"], replay.OPERATION)
        self.assertEqual(peak["execution_permission"]["allowed_operation"], replay.OPERATION)

        # Standing test: delete index, rebuild, and get identical answers.
        shutil.rmtree(self.fx.root / "index")
        self.fx.sync()
        code1_re, peak_re, _ = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        code2_re, ash_re, _ = self.fx.run_verify(self.fx.ash_handoff, self.fx.ash_mapping)
        self.assertEqual((code1_re, peak_re), (code1, peak))
        self.assertEqual((code2_re, ash_re), (code2, ash))

    def test_similar_names_and_matching_measurements_cannot_prove_identity(self):
        twin_findings, twin_req = self.fx.build_register(
            "team/twin", self.fx.exec_projects, start_seq=1, day="2025-05-07",
            include_request=True,
        )
        self.fx.sync()
        twin_pairs = [
            ("a1", ("team/executor", "Quill"), ("team/twin", "Quill")),
            ("b1", ("team/executor", "Atlas"), ("team/twin", "Atlas")),
            ("c1", ("team/executor", "Loft"), ("team/twin", "Loft")),
        ]
        twin_handoff = self.fx.build_handoff(
            exec_vault="team/executor",
            exec_projects=self.fx.exec_projects,
            exec_findings=self.fx.exec_findings,
            recv_vault="team/twin",
            recv_projects=self.fx.exec_projects,
            recv_findings=twin_findings,
            recv_request_ref=twin_req,
            pairs=twin_pairs,
            dest_project="Quill",
        )
        code, report, err = self.fx.run_verify(twin_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertIn("endpoint_mismatch", report["reasons"])
        self.assertIn("destination_mismatch", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])
        self.assert_never_grants(report)

    def test_unreferenced_mapping_alias_cannot_bypass_verification(self):
        extra = copy.deepcopy(self.fx.peak_mapping)
        ghost = copy.deepcopy(extra["aliases"][0])
        ghost["alias"] = "d1"
        ghost["executor_project"]["project"] = "Ghost"
        ghost["receiving_project"]["project"] = "Phantom"
        extra["aliases"].append(ghost)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, extra)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertEqual(report["reasons"], ["endpoint_mismatch"])
        self.assert_never_grants(report)

    def test_exchanged_destination_and_multiple_approved_destinations(self):
        # 1. Swap destination within the Peak register (Peak -> Delta).
        swapped = copy.deepcopy(self.fx.peak_handoff)
        swapped["receiving"]["destination"]["project"] = "Delta"
        code, report, err = self.fx.run_verify(swapped, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["a1", "b1", "c1"])
        dest = report["mapping_evidence"]["destination"]
        self.assertEqual(dest["status"], "rejected")
        self.assertEqual(dest["reason"], "destination_mismatch")
        self.assertEqual(dest["approved_receiving_project"]["project"], "Peak")
        self.assertEqual(dest["proposed_receiving_project"]["project"], "Delta")

        # 2. Swap destination to the other register (Peak -> Ash) for a reader who sees both.
        cross = copy.deepcopy(self.fx.peak_handoff)
        cross["receiving"]["destination"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Ash",
        }
        code, report, err = self.fx.run_verify(cross, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])

        # 3. Tamper with mapping.json destination to claim c1/Delta without "as destination" in Exograph.
        forged_mapping = copy.deepcopy(self.fx.peak_mapping)
        forged_mapping["destination"] = {
            "alias": "c1",
            "executor_project": copy.deepcopy(forged_mapping["aliases"][2]["executor_project"]),
            "receiving_project": copy.deepcopy(forged_mapping["aliases"][2]["receiving_project"]),
        }
        code, report, err = self.fx.run_verify(swapped, forged_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])

        # 4. Multiple simultaneously approved destinations in Exograph -> rejected.
        dual_dest = self.fx.approve_mapping(
            mapping_id="map-dual-dest",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/dual-dest.md",
            ev_title="Dual Dest Approvals",
            source_rel="sources/dual-dest.md",
            source_title="Dual Dest Review",
            source_text="Two destinations marked.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
            extra_dest_aliases=("c1",),
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, dual_dest)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])

    def test_revoked_and_simultaneously_disputed_mappings(self):
        a1_line_id = self.fx.peak_mapping["aliases"][0]["evidence"]["line_id"]
        rev = self.fx.append_note(
            "team/peak",
            "mappings/revocations.md",
            [{
                "category": "supersedes",
                "text": f"Withdrawn: revoke alias a1 [[Peak Mapping Approvals#^{a1_line_id}]]",
                "provenance": "stated",
                "date": "2026-03-21",
                "unsourced": "mapping revocation review",
            }],
            title="Peak Mapping Revocations",
            caller=("--as", "person:carol"),
        )
        self.fx.sync()
        rev_ref = f"team/peak/mappings/revocations.md#^{rev['written'][0]['line_id']}"

        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertEqual(report["reasons"], ["revoked"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1"])
        a1_out = report["mapping_evidence"]["aliases"][0]
        self.assertEqual(a1_out["reason"], "revoked")
        self.assertEqual(a1_out["evidence"]["revoked_by"], [rev_ref])
        self.assertEqual(report["mapping_evidence"]["destination"]["reason"], "revoked")
        self.assert_never_grants(report)

        # Adding a contradiction alongside supersession makes it disputed -> unknown/incomplete.
        self.fx.append_note(
            "team/peak",
            "mappings/disputes.md",
            [{
                "category": "contradiction",
                "text": f"Disputed alias a1 [[Peak Mapping Approvals#^{a1_line_id}]]",
                "provenance": "stated",
                "date": "2026-03-21",
                "unsourced": "mapping dispute review",
            }],
            title="Peak Mapping Disputes",
            caller=("--as", "person:carol"),
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["disputed"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["a1"])

    def test_disputed_mapping_is_unknown_not_negative(self):
        b1_line_id = self.fx.peak_mapping["aliases"][1]["evidence"]["line_id"]
        self.fx.append_note(
            "team/peak",
            "mappings/disputes.md",
            [{
                "category": "contradiction",
                "text": f"Disputed alias b1 [[Peak Mapping Approvals#^{b1_line_id}]]",
                "provenance": "stated",
                "date": "2026-03-21",
                "unsourced": "mapping review question",
            }],
            title="Peak Mapping Disputes",
            caller=("--as", "person:carol"),
        )
        self.fx.sync()

        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["disputed"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["a1", "c1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["b1"])

    def test_rejects_ambiguous_many_to_one_one_to_many_and_duplicates(self):
        # 1. Many-to-one: both a1 (Quill) and b1 (Atlas) map to Peak.
        many_to_one_map = copy.deepcopy(self.fx.peak_mapping)
        many_to_one_map["aliases"][1]["receiving_project"]["project"] = "Peak"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, many_to_one_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["c1"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1", "b1"])

        # 2. One-to-many: Quill mapped to both Peak and River in mapping.
        one_to_many_map = copy.deepcopy(self.fx.peak_mapping)
        one_to_many_map["aliases"][1]["executor_project"]["project"] = "Quill"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, one_to_many_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["c1"])

        # 3. Duplicate alias key in mapping independently.
        dup_map = copy.deepcopy(self.fx.peak_mapping)
        dup_entry = copy.deepcopy(dup_map["aliases"][0])
        dup_entry["executor_project"]["project"] = "Extra"
        dup_entry["receiving_project"]["project"] = "Other"
        dup_map["aliases"].append(dup_entry)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, dup_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

        # 4. Duplicate alias key in handoff independently.
        dup_handoff = copy.deepcopy(self.fx.peak_handoff)
        dup_handoff["aliases"].append(copy.deepcopy(dup_handoff["aliases"][1]))
        code, report, err = self.fx.run_verify(dup_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("ambiguous_alias", report["reasons"])

        # 5. Extra unreferenced colliding alias in mapping.aliases also rejected.
        extra_collision = copy.deepcopy(self.fx.peak_mapping)
        extra_entry = copy.deepcopy(extra_collision["aliases"][0])
        extra_entry["alias"] = "d1"
        extra_entry["executor_project"]["project"] = "Extra"
        extra_collision["aliases"].append(extra_entry)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, extra_collision)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

    def test_exact_validity_interval_and_written_date_boundaries(self):
        # Exact inclusive valid_from and exclusive valid_to boundaries.
        today = datetime.now(timezone.utc).date()
        bounded = self.fx.approve_mapping(
            mapping_id="map-bounded",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/bounded.md",
            ev_title="Bounded Mapping",
            source_rel="sources/bounded-review.md",
            source_title="Bounded Review",
            source_text="Exact boundary check.",
            valid_from="2026-12-29",
            valid_to="2027-01-05",
            obs_date="2026-12-29",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        # Written date is local today; test exact interval boundaries on or after written date.
        start_day = max(today, date(2026, 12, 29))
        # On valid_from (or today if later) -> verified.
        if start_day < date(2027, 1, 5):
            rep_in = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
                today=start_day,
            )
            self.assertEqual(rep_in["status"], "verified")
        # Exactly on valid_to -> expired (exclusive upper bound).
        rep_end = verify.verify(
            BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
            today=date(2027, 1, 5),
        )
        self.assertEqual(rep_end["status"], "rejected")
        self.assertEqual(rep_end["reasons"], ["expired"])

        # One day before written date -> strictly rejected (no +1 day grace period).
        rep_before_written = verify.verify(
            BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, self.fx.peak_mapping,
            today=today - timedelta(days=1),
        )
        self.assertEqual(rep_before_written["status"], "rejected")
        self.assertEqual(rep_before_written["reasons"], ["evidence_mismatch"])

        # Expired interval.
        expired_mapping = self.fx.approve_mapping(
            mapping_id="map-expired",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/expired.md",
            ev_title="Expired Mapping",
            source_rel="sources/expired-review.md",
            source_title="Expired Mapping Review",
            source_text="Historical approval.",
            valid_from="2020-01-01",
            valid_to="2025-01-01",
            obs_date="2020-01-01",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, expired_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["expired"])

        # Extending dates in mapping JSON does not bypass Exograph @effective interval.
        forged_dates = copy.deepcopy(expired_mapping)
        forged_dates["valid_to"] = "2099-01-01"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, forged_dates)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["interval_mismatch"])

        # Not-yet-valid interval (effective_from strictly in the future).
        future_mapping = self.fx.approve_mapping(
            mapping_id="map-future",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/future.md",
            ev_title="Future Mapping",
            source_rel="sources/future-review.md",
            source_title="Future Mapping Review",
            source_text="Scheduled future approval.",
            valid_from="2098-01-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, future_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["not_yet_valid"])

    def test_rejects_operation_mismatch_and_agent_or_wrong_issuer(self):
        # Operation mismatch: execution_permission.allowed_operation must NOT echo proposed op.
        other_op = copy.deepcopy(self.fx.peak_handoff)
        other_op["operation"] = "note_append"
        code, report, err = self.fx.run_verify(other_op, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["operation_mismatch"])
        self.assertIsNone(report["execution_permission"]["allowed_operation"])
        self.assertEqual(report["mapping_evidence"]["allowed_operation"], replay.OPERATION)
        self.assertEqual(report["mapping_evidence"]["proposed_operation"], "note_append")

        # Wrong issuer claimed in mapping JSON.
        wrong_issuer = copy.deepcopy(self.fx.peak_mapping)
        wrong_issuer["issuer"] = "person:alex"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, wrong_issuer)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["issuer_mismatch"])

        # An AI agent acting for person:carol cannot issue a mapping approval.
        agent_mapping = self.fx.approve_mapping(
            mapping_id="map-agent-issued",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/agent-attempt.md",
            ev_title="Agent Attempt",
            source_rel="sources/agent-review.md",
            source_title="Agent Review",
            source_text="Agent attempted approval.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
            caller=("--as", "agent:reviewer", "--for", "person:carol"),
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, agent_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["issuer_mismatch"])

        # Delegated agent CAN run the read-only verifier on Carol's human-issued mapping.
        code, report, err = self.fx.run_verify(
            self.fx.peak_handoff, self.fx.peak_mapping,
            actor="agent:reviewer", owners=("person:carol",),
        )
        self.assertEqual((err, code, report["status"]), ("", 0, "verified"))
        self.assertEqual(
            report["access_rights"]["caller_chain"], ["person:carol", "agent:reviewer"]
        )
        self.assert_never_grants(report)

    def test_access_boundaries_never_probe_or_disclose_inaccessible_metadata(self):
        # 1. person:alex (executor + peak, NOT ash) checking Ash with confidential request_id/test_id.
        secret_ash_handoff = copy.deepcopy(self.fx.ash_handoff)
        secret_ash_handoff["request_id"] = "explore-Ash-confidential-req"
        secret_ash_handoff["test_id"] = "ash_confidential_trigger"
        calls, report = self.record_calls("person:alex", secret_ash_handoff, self.fx.ash_mapping)
        self.assertEqual((report["status"], report["coverage"]), ("unknown", "incomplete"))
        # Zero MCP calls may target the inaccessible vault team/ash.
        for tool, args, _ in calls:
            if tool in ("read", "links", "search"):
                self.assertNotEqual(args.get("vault"), "team/ash")
        dumped = json.dumps(report)
        for hidden in (
            "team/ash", "Ash", "Elm", "Pine", "map-ash-v1",
            "explore-Ash-confidential-req", "ash_confidential_trigger",
            self.fx.ash_request_ref, *self.fx.ash_findings.values(),
            self.fx.ash_mapping["aliases"][0]["evidence"]["line_id"],
        ):
            self.assertNotIn(hidden, dumped)
        self.assert_never_grants(report)

        # 2. person:dana (ash only, NOT executor) never probes team/executor and leaks nothing.
        dana_calls, dana_rep = self.record_calls("person:dana", self.fx.ash_handoff, self.fx.ash_mapping)
        self.assertEqual((dana_rep["status"], dana_rep["coverage"]), ("unknown", "incomplete"))
        for tool, args, _ in dana_calls:
            if tool in ("read", "links", "search"):
                self.assertNotEqual(args.get("vault"), "team/executor")
        dumped_dana = json.dumps(dana_rep)
        for hidden in (
            "team/executor", "Quill", "Atlas", "Loft", "team/peak", "Peak",
            *self.fx.exec_findings.values(),
        ):
            self.assertNotIn(hidden, dumped_dana)

        # 3. Partial visibility: a1 and b1 in team/peak supported, c1 evidence in team/ash -> unknown.
        mixed_mapping = copy.deepcopy(self.fx.peak_mapping)
        mixed_mapping["aliases"][2]["evidence"] = copy.deepcopy(
            self.fx.ash_mapping["aliases"][2]["evidence"]
        )
        code, report, err = self.fx.run_verify(
            self.fx.peak_handoff, mixed_mapping, actor="person:alex"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["a1", "b1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["c1"])
        self.assertEqual(
            report["mapping_evidence"]["aliases"][2],
            {"alias": "c1", "status": "unknown", "reason": "unavailable"},
        )
        for hidden in ("team/ash", "Ash", "Elm", "Pine", "ash-register"):
            self.assertNotIn(hidden, json.dumps(report))

        # 4. No status/alias oracle between hidden entries with different executor projects.
        hidden_extra = copy.deepcopy(self.fx.peak_mapping)
        row_extra = copy.deepcopy(self.fx.ash_mapping["aliases"][0])
        row_extra["alias"] = "d1"
        row_extra["executor_project"]["project"] = "Extra"
        hidden_extra["aliases"].append(row_extra)

        hidden_quill = copy.deepcopy(self.fx.peak_mapping)
        row_quill = copy.deepcopy(self.fx.ash_mapping["aliases"][0])
        row_quill["alias"] = "d1"
        row_quill["executor_project"]["project"] = "Quill"
        hidden_quill["aliases"].append(row_quill)

        c_ex, rep_ex, _ = self.fx.run_verify(self.fx.peak_handoff, hidden_extra, actor="person:alex")
        c_qu, rep_qu, _ = self.fx.run_verify(self.fx.peak_handoff, hidden_quill, actor="person:alex")
        self.assertEqual((c_ex, rep_ex["status"]), (2, "unknown"))
        self.assertEqual((c_ex, rep_ex), (c_qu, rep_qu), "hidden entry must not create an oracle")
        self.assertNotIn("team/ash", json.dumps(rep_qu))
        self.assertNotIn("Ash", json.dumps(rep_qu))

        # 5. Foreign principal with locally readable vault name must NOT leak foreign project.
        foreign_dest = copy.deepcopy(self.fx.peak_handoff)
        foreign_dest["receiving"]["destination"] = {
            "principal": "other-org", "vault": "team/peak", "project": "PrivateAcquisition",
        }
        code, report, err = self.fx.run_verify(
            foreign_dest, self.fx.peak_mapping, actor="person:alex"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertNotIn("other-org", json.dumps(report))
        self.assertNotIn("PrivateAcquisition", json.dumps(report))

        # 6. Partial visibility must STILL enforce scheduled-request binding on every visible alias.
        extra_peak_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", f"99 {replay.TEST_ID} duplicate_save", "2025-05-07"
        )
        self.fx.sync()
        partial_bad = copy.deepcopy(self.fx.peak_handoff)
        partial_bad["aliases"][0]["receiving_finding_ref"] = extra_peak_finding  # uncited by request
        partial_bad["aliases"][2]["receiving_finding_ref"] = self.fx.ash_findings["Pine"]  # hidden
        partial_bad["aliases"][2]["receiving_project"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Pine",
        }
        code, report, err = self.fx.run_verify(
            partial_bad, self.fx.peak_mapping, actor="person:alex"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["c1"])
        self.assertEqual(report["mapping_evidence"]["destination"]["status"], "rejected")
        self.assertNotIn("team/ash", json.dumps(report))
        self.assertNotIn("Pine", json.dumps(report))

    def test_distinguishes_missing_data_from_negative_and_binds_source_digest(self):
        # 1. Unmapped alias (complete visible data) -> rejected.
        short_mapping = copy.deepcopy(self.fx.peak_mapping)
        short_mapping["aliases"] = short_mapping["aliases"][:2]
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, short_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertEqual(report["reasons"], ["unmapped_alias"])

        # 2. Edited source document -> source_mismatch; updating JSON source_id CANNOT conceal drift.
        src_path = self.fx.root / "vaults/team/peak/sources/peak-mapping-review.md"
        orig_src = src_path.read_text(encoding="utf-8")
        edited_src = orig_src + "m2 Edited after approval.\n"
        src_path.write_text(edited_src, encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["source_mismatch"])

        updated_pin = copy.deepcopy(self.fx.peak_mapping)
        new_digest = "sha256:" + replay.sha256_hex(edited_src)
        for row in updated_pin["aliases"]:
            row["evidence"]["source_id"] = new_digest
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, updated_pin)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["source_mismatch"])

        # 3. Deleted source document -> missing data (unknown/unavailable, exit 2).
        src_path.unlink()
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        src_path.write_text(orig_src, encoding="utf-8")

        # 4. Empty register note (heading present, no lines) -> missing data (unknown/unavailable).
        peak_note = self.fx.root / "vaults/team/peak/exploration/Peak.md"
        orig_peak_note = peak_note.read_text(encoding="utf-8")
        peak_note.write_text("# Peak\n", encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        peak_note.write_text(orig_peak_note, encoding="utf-8")

        # 5. Empty history note (heading present, no [scope] line) -> missing data (unknown/unavailable).
        hist_path = self.fx.root / "vaults/team/peak/exploration/history.md"
        orig_hist = hist_path.read_text(encoding="utf-8")
        hist_path.write_text("# history\n", encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        hist_path.write_text(orig_hist, encoding="utf-8")

        # 6. Modified mapping note checksum -> negative (checksum_mismatch, exit 1).
        map_path = self.fx.root / "vaults/team/peak/mappings/peak-register.md"
        map_path.write_text(map_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["checksum_mismatch"])

    def test_register_and_trigger_checks(self):
        # 1. Wrong request_id in handoff vs scheduled [request] line -> rejected/register_mismatch.
        bad_req = copy.deepcopy(self.fx.peak_handoff)
        bad_req["request_id"] = "explore-different-request"
        code, report, err = self.fx.run_verify(bad_req, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])

        # 2. Wrong trigger on executor finding directly exercises the trigger check.
        wrong_exec_finding = self.fx.add_register_line(
            "team/executor", "Quill", "finding", "99 rename stale_hit", "2025-05-07"
        )
        self.fx.sync()
        bad_exec_trigger = copy.deepcopy(self.fx.peak_handoff)
        bad_exec_trigger["aliases"][0]["executor_finding_ref"] = wrong_exec_finding
        code, report, err = self.fx.run_verify(bad_exec_trigger, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

        # 3. Wrong trigger on receiving finding STILL cited by scheduled request exercises receiving trigger check.
        wrong_recv_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", "99 rename stale_hit", "2025-05-07"
        )
        bad_req_payload = {
            "version": 1,
            "id": replay.REQUEST_ID,
            "question": "Trigger check.",
            "decision_refs": [],
            "evidence_refs": [
                wrong_recv_finding,
                self.fx.peak_findings["River"],
                self.fx.peak_findings["Delta"],
            ],
            "hypotheses": ["h1", "h2"],
            "test_id": replay.TEST_ID,
            "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
            "max_attempts": 1,
        }
        bad_req_ref = self.fx.add_register_line(
            "team/peak", "history", "request", bad_req_payload, "2025-05-07"
        )
        self.fx.sync()
        bad_recv_trigger = copy.deepcopy(self.fx.peak_handoff)
        bad_recv_trigger["receiving"]["request_ref"] = bad_req_ref
        bad_recv_trigger["aliases"][0]["receiving_finding_ref"] = wrong_recv_finding
        code, report, err = self.fx.run_verify(bad_recv_trigger, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

    def test_two_pass_instability_source_truncation_and_edge_checksum_mismatch(self):
        check_today = datetime.now(timezone.utc).date()
        recorded, _ = self.record_calls(
            "person:carol", self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        half = len(recorded) // 2
        self.assertEqual(len(recorded), half * 2)

        # Baseline replay succeeds.
        ok_rep = self.replay_recorded(
            recorded, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(ok_rep["status"], "verified")

        # 1. Skipped file reported on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        mutated[half][2][1]["vault"]["skipped"]["unreadable"] = 1
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

        # 2. Visibility change (readable vaults changed between passes) -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        mutated[half][2][1]["server"]["vaults"] = ["org", "person/carol", "team/executor", "team/peak"]
        mutated[half][2][1]["server"]["write_vaults"] = ["org", "person/carol", "team/executor", "team/peak"]
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

        # 3. Actual note checksum change (with valid text digest) between pass 1 and pass 2 -> unknown.
        mutated = copy.deepcopy(recorded)
        for idx in range(half, len(mutated)):
            if mutated[idx][0] == "read" and mutated[idx][1].get("note") == "exploration/Quill.md":
                body = mutated[idx][2][1]
                body["text"] = body["text"] + "\n"
                new_sum = "sha256:" + replay.sha256_hex(body["text"])
                body["loc"]["checksum"] = new_sum
                for line in body["lines"]:
                    line["loc"]["checksum"] = new_sum
                break
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

        # 4. Relation edge change between pass 1 and pass 2 -> unknown.
        mutated = copy.deepcopy(recorded)
        for idx in range(half, len(mutated)):
            if mutated[idx][0] == "links" and mutated[idx][1].get("note") == "exploration/Quill.md":
                mutated[idx][2][1]["edges"] = [{
                    "kind": "relation", "name": "mentions", "depth": 1,
                    "from": {"vault": "team/executor", "note": "exploration/Quill.md", "checksum": "sha256:" + "0" * 64},
                    "to": {"vault": "team/executor", "note": "exploration/Atlas.md", "checksum": "sha256:" + "0" * 64},
                }]
                break
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

        # 5. Truncated source read in both passes -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        for idx in range(len(mutated)):
            if mutated[idx][0] == "read" and mutated[idx][1].get("note") == "sources/peak-mapping-review.md":
                mutated[idx][2][1]["truncated"] = True
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

        # 6. Inconsistent source edge checksum on second approval (cache hit check) -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        for idx in range(len(mutated)):
            if mutated[idx][0] == "links" and mutated[idx][1].get("note") == "mappings/peak-register.md":
                src_edges = [e for e in mutated[idx][2][1]["edges"] if e.get("name") == "src"]
                self.assertGreaterEqual(len(src_edges), 2)
                src_edges[1]["to"]["checksum"] = "sha256:" + "f" * 64
        self.assertEqual(
            self.replay_recorded(mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today)["status"],
            "unknown",
        )

    def test_replay_script_cli_passes_even_under_python_optimization(self):
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.run(
                [sys.executable, "-O", "-I", "-B", str(HERE / "replay.py"), "--binary", BINARY],
                env={
                    "HOME": home,
                    "XDG_CONFIG_HOME": home,
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                },
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stderr, "")
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["peak_register"]["status"], "verified")
            self.assertEqual(summary["peak_register"]["destination"], "Peak")
            self.assertEqual(summary["ash_register"]["status"], "verified")
            self.assertEqual(summary["ash_register"]["destination"], "Ash")
            self.assertEqual(summary["exchanged_destination"]["status"], "rejected")
            self.assertEqual(summary["exchanged_destination"]["reasons"], ["destination_mismatch"])
            self.assertEqual(summary["restricted_reader_ash"]["status"], "unknown")
            self.assertFalse(summary["restricted_reader_ash"]["leaked_ash_metadata"])
            self.assertEqual(summary["revoked_mapping"]["status"], "rejected")
            self.assertEqual(summary["revoked_mapping"]["supported_aliases"], ["b1", "c1"])
            self.assertEqual(summary["revoked_mapping"]["rejected_aliases"], ["a1"])


if __name__ == "__main__":
    unittest.main()
