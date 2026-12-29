"""Unit and live Exograph integration tests for examples/executor-mapping."""

import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import stat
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


def call_key(tool, args):
    return (tool, json.dumps(args, sort_keys=True, separators=(",", ":")))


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

    def test_inverted_and_invalid_calendar_dates_return_invalid_input(self):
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

        bad_calendar = copy.deepcopy(mapping)
        bad_calendar["valid_from"] = "2026-02-30"
        bad_calendar["valid_to"] = "2026-05-01"
        with self.assertRaises(verify.InputError):
            verify.validate_mapping(bad_calendar)

        dummy_handoff = {
            "version": 1,
            "operation": "trial_closure",
            "request_id": "req-1",
            "test_id": "retry_after_ack_loss",
            "executor": {"principal": "city", "vault": "org", "projects": ["Quill"]},
            "receiving": {
                "principal": "city", "vault": "org", "projects": ["Peak"],
                "request_ref": "org/exploration/history.md#^0123456789ab",
                "destination": {"principal": "city", "vault": "org", "project": "Peak"},
            },
            "aliases": [{
                "alias": "a1",
                "executor_project": {"principal": "city", "vault": "org", "project": "Quill"},
                "executor_finding_ref": "org/exploration/Quill.md#^0123456789ab",
                "receiving_project": {"principal": "city", "vault": "org", "project": "Peak"},
                "receiving_finding_ref": "org/exploration/Peak.md#^0123456789ab",
            }],
        }
        rep = verify.verify(BINARY, ".", "person:carol", dummy_handoff, bad_calendar)
        self.assertEqual(rep["status"], "unknown")
        self.assertEqual(rep["reasons"], ["invalid_input"])

    def test_mapping_spec_digest_fixed_vector_and_order_invariance(self):
        # Independently computed SHA-256 vector (N1) so canonical encoding cannot silently drift.
        canonical_json = (
            '{"aliases":['
            '{"alias":"a1","executor_project":{"principal":"city","project":"Quill","vault":"team/executor"},'
            '"receiving_project":{"principal":"city","project":"Peak","vault":"team/peak"}},'
            '{"alias":"b1","executor_project":{"principal":"city","project":"Atlas","vault":"team/executor"},'
            '"receiving_project":{"principal":"city","project":"River","vault":"team/peak"}}'
            '],'
            '"allowed_operation":"trial_closure",'
            '"destination":{"alias":"a1","executor_project":{"principal":"city","project":"Quill","vault":"team/executor"},'
            '"receiving_project":{"principal":"city","project":"Peak","vault":"team/peak"}},'
            '"issuer":"person:carol","mapping_id":"map-vec-1",'
            '"valid_from":"2025-05-01","valid_to":"2099-01-01"}'
        )
        expected = "sha256:9f10038d22b975d53d78008ae46432fc9fbd7b765aaca51b59c732b9c85b533a"
        import hashlib
        self.assertEqual("sha256:" + hashlib.sha256(canonical_json.encode("utf-8")).hexdigest(), expected)
        mapping = {
            "mapping_id": "map-vec-1",
            "issuer": "person:carol",
            "allowed_operation": "trial_closure",
            "valid_from": "2025-05-01",
            "valid_to": "2099-01-01",
            "destination": {
                "alias": "a1",
                "executor_project": ("city", "team/executor", "Quill"),
                "receiving_project": ("city", "team/peak", "Peak"),
            },
            "aliases": [
                {
                    "alias": "a1",
                    "executor_project": ("city", "team/executor", "Quill"),
                    "receiving_project": ("city", "team/peak", "Peak"),
                },
                {
                    "alias": "b1",
                    "executor_project": ("city", "team/executor", "Atlas"),
                    "receiving_project": ("city", "team/peak", "River"),
                },
            ],
        }
        self.assertEqual(verify.mapping_spec_digest(mapping), expected)
        permuted = copy.deepcopy(mapping)
        permuted["aliases"].reverse()
        self.assertEqual(verify.mapping_spec_digest(permuted), expected)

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
        pass_calls = [[], []]
        with replay.isolated_home(self.fx.workdir):
            real_server = verify.mcp.Server(BINARY, str(self.fx.root), ["--as", actor])
            try:
                real_server.handshake("recorder", "1")
                orig_call = real_server.call
                current_pass = [0]

                def recording_call(tool, args):
                    reply = orig_call(tool, args)
                    pass_calls[current_pass[0]].append((tool, copy.deepcopy(args), copy.deepcopy(reply)))
                    return reply

                real_server.call = recording_call
                h_val = verify.validate_handoff(handoff)
                m_val = verify.validate_mapping(mapping)
                r1, s1 = verify.run_pass(real_server, [actor], h_val, m_val, day)
                current_pass[0] = 1
                r2, s2 = verify.run_pass(real_server, [actor], h_val, m_val, day)
                self.assertEqual((r1, s1), (r2, s2))
            finally:
                real_server.close()
                if real_server.proc.stdout is not None:
                    real_server.proc.stdout.close()
        return pass_calls, r1

    def replay_recorded(self, pass_calls, handoff, mapping, *, actor="person:carol",
                        check_today=None, expect_both_passes=True, expect_all_consumed=False):
        """Match recorded MCP calls strictly by (pass, tool, args) so mismatches fail tests."""
        day = check_today or datetime.now(timezone.utc).date()
        tables = []
        for calls in pass_calls:
            table = {}
            for tool, args, reply in calls:
                table.setdefault(call_key(tool, args), []).append(copy.deepcopy(reply))
            tables.append(table)

        observed_passes = []
        test_case = self

        class StrictFakeServer:
            def __init__(self, *_a, **_kw):
                self.proc = type("P", (), {"stdout": None})()
                self.pass_idx = -1

            def handshake(self, *_a):
                return {}

            def call(self, tool, args):
                if tool == "status":
                    self.pass_idx += 1
                    observed_passes.append([])
                test_case.assertIn(self.pass_idx, (0, 1), "unexpected pass count")
                key = call_key(tool, args)
                observed_passes[self.pass_idx].append(key)
                bucket = tables[self.pass_idx].get(key)
                test_case.assertTrue(
                    bucket, f"unexpected call in pass {self.pass_idx}: {tool} {args}"
                )
                return bucket.pop(0)

            def close(self):
                return 0

        with patch.object(verify.mcp, "Server", StrictFakeServer):
            report = verify.verify(BINARY, self.fx.root, actor, handoff, mapping, today=day)
        if expect_both_passes:
            self.assertEqual(len(observed_passes), 2, "expected both verification passes to execute")
        if expect_all_consumed:
            leftover = [
                (p, k, len(v))
                for p, table in enumerate(tables)
                for k, v in table.items()
                if v
            ]
            self.assertEqual(leftover, [], f"unconsumed recorded calls: {leftover}")
        return report, observed_passes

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

    def test_unreferenced_alias_and_same_id_cross_mapping_mix_rejected(self):
        # 1. Extra unreferenced alias cannot bypass verification.
        extra = copy.deepcopy(self.fx.peak_mapping)
        ghost = copy.deepcopy(extra["aliases"][0])
        ghost["alias"] = "d1"
        ghost["executor_project"]["project"] = "Ghost"
        ghost["receiving_project"]["project"] = "Phantom"
        extra["aliases"].append(ghost)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, extra)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertIn("endpoint_mismatch", report["reasons"])
        self.assert_never_grants(report)

        # 2. Mixing approvals from two rejected mappings that share the SAME mapping_id="map-hybrid"
        #    cannot produce a verified hybrid mapping.
        map_a = self.fx.approve_mapping(
            mapping_id="map-hybrid",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/hybrid-a.md",
            ev_title="Hybrid A",
            source_rel="sources/hybrid-a.md",
            source_title="Hybrid A Review",
            source_text="Conflicting A destinations.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="c1",
            dest_override_by_alias={"a1": "a1"},
        )
        map_b = self.fx.approve_mapping(
            mapping_id="map-hybrid",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/hybrid-b.md",
            ev_title="Hybrid B",
            source_rel="sources/hybrid-b.md",
            source_title="Hybrid B Review",
            source_text="Conflicting B destinations.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="c1",
            dest_override_by_alias={"b1": "b1"},
        )
        self.fx.sync()
        swapped_delta = copy.deepcopy(self.fx.peak_handoff)
        swapped_delta["receiving"]["destination"]["project"] = "Delta"
        self.assertEqual(self.fx.run_verify(swapped_delta, map_a)[0], 1)
        self.assertEqual(self.fx.run_verify(swapped_delta, map_b)[0], 1)

        hybrid = copy.deepcopy(map_a)
        hybrid["aliases"][0] = copy.deepcopy(map_b["aliases"][0])
        code, report, err = self.fx.run_verify(swapped_delta, hybrid)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("evidence_mismatch", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])

        # 3. Unrelated mapping with a prefix-extending ID ("map-peak-v10") in the same vault
        #    must NOT interfere with "map-peak-v1".
        self.fx.approve_mapping(
            mapping_id="map-peak-v10",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/peak-v10.md",
            ev_title="Peak V10",
            source_rel="sources/peak-v10.md",
            source_title="Peak V10 Review",
            source_text="Separate mapping ID with shared prefix.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 0, "verified"))

        # 4. S3 + S6: Valid single-note mapping verifies; an EXPIRED approval with the exact
        #    same mapping_id in another note does NOT reject it; an ACTIVE conflicting approval
        #    with the exact same mapping_id in another note DOES reject it via the vault search.
        unique_map = self.fx.approve_mapping(
            mapping_id="map-unique-v1",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/unique-v1.md",
            ev_title="Unique V1",
            source_rel="sources/unique-v1.md",
            source_title="Unique V1 Review",
            source_text="Valid single-note mapping.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, unique_map)
        self.assertEqual((err, code, report["status"]), ("", 0, "verified"))

        # Add an expired approval with the same mapping_id="map-unique-v1" in another note (S3).
        self.fx.approve_mapping(
            mapping_id="map-unique-v1",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/unique-v1-expired.md",
            ev_title="Unique V1 Historical",
            source_rel="sources/unique-v1-expired.md",
            source_title="Unique V1 Historical Review",
            source_text="Historical expired approval for same ID.",
            valid_from="2020-01-01",
            valid_to="2025-01-01",
            obs_date="2020-01-01",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, unique_map)
        self.assertEqual((err, code, report["status"]), ("", 0, "verified"))

        # Now add an independently valid ACTIVE approval with the exact same mapping_id (S6).
        self.fx.approve_mapping(
            mapping_id="map-unique-v1",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/unique-v1-conflict.md",
            ev_title="Unique V1 Conflict",
            source_rel="sources/unique-v1-conflict.md",
            source_title="Unique V1 Conflict Review",
            source_text="Active conflicting approval for same ID.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="c1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, unique_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["evidence_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])

    def test_exchanged_forged_and_conflicting_destinations(self):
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
        self.assertNotIn("approved_receiving_project", dest)
        self.assertEqual(dest["claimed_receiving_project"]["project"], "Peak")
        self.assertEqual(dest["proposed_receiving_project"]["project"], "Delta")
        self.assertEqual(dest["evidenced_receiving_project"]["project"], "Peak")

        # 2. Forged mapping.destination.receiving_project must NOT be mislabeled as approved.
        forged_dest_field = copy.deepcopy(self.fx.peak_mapping)
        forged_dest_field["destination"]["receiving_project"]["project"] = "Delta"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, forged_dest_field)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("destination_mismatch", report["reasons"])
        dest = report["mapping_evidence"]["destination"]
        self.assertNotIn("approved_receiving_project", dest)
        self.assertEqual(dest["claimed_receiving_project"]["project"], "Delta")

        # 3. Swap destination to the other register (Peak -> Ash) for a reader who sees both.
        cross = copy.deepcopy(self.fx.peak_handoff)
        cross["receiving"]["destination"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Ash",
        }
        code, report, err = self.fx.run_verify(cross, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])

        # 4. Tamper with mapping.json destination to claim c1/Delta when Exograph approved a1/Peak.
        forged_mapping = copy.deepcopy(self.fx.peak_mapping)
        forged_mapping["destination"] = {
            "alias": "c1",
            "executor_project": copy.deepcopy(forged_mapping["aliases"][2]["executor_project"]),
            "receiving_project": copy.deepcopy(forged_mapping["aliases"][2]["receiving_project"]),
        }
        code, report, err = self.fx.run_verify(swapped, forged_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("evidence_mismatch", report["reasons"])

        # 5. Conflicting destination approvals within one mapping note -> rejected.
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
            dest_override_by_alias={"c1": "c1"},
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, dual_dest)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("evidence_mismatch", report["reasons"])

    def test_revoked_disputed_and_in_note_dispute_precedence(self):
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

        # Appending a contradiction directly to the original approval note (changing its checksum)
        # must still yield unknown/disputed rather than masking the dispute as checksum_mismatch.
        self.fx.append_note(
            "team/peak",
            "mappings/peak-register.md",
            [{
                "category": "contradiction",
                "text": f"Disputed alias a1 [[Peak Mapping Approvals#^{a1_line_id}]]",
                "provenance": "stated",
                "date": "2026-03-21",
                "unsourced": "mapping dispute review",
            }],
            expected_checksum=self.fx.peak_mapping["aliases"][0]["evidence"]["checksum"],
            caller=("--as", "person:carol"),
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["disputed"])
        self.assertEqual(report["mapping_evidence"]["aliases"][0]["reason"], "disputed")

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

        # S4: Disputed b1 must NOT be masked by an earlier operation_mismatch or endpoint_mismatch.
        other_op = copy.deepcopy(self.fx.peak_handoff)
        other_op["operation"] = "note_append"
        code, report, err = self.fx.run_verify(other_op, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["disputed"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["b1"])

        bad_ep = copy.deepcopy(self.fx.peak_handoff)
        bad_ep["aliases"][1]["receiving_project"]["project"] = "Delta"
        code, report, err = self.fx.run_verify(bad_ep, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["disputed"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["b1"])

    def test_rejects_ambiguous_many_to_one_one_to_many_and_duplicates(self):
        # 1. Many-to-one: both a1 (Quill) and b1 (Atlas) map to Peak.
        many_to_one_map = copy.deepcopy(self.fx.peak_mapping)
        many_to_one_map["aliases"][1]["receiving_project"]["project"] = "Peak"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, many_to_one_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("ambiguous_alias", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["aliases"][0]["reason"], "ambiguous_alias")
        self.assertEqual(report["mapping_evidence"]["aliases"][1]["reason"], "ambiguous_alias")

        # 2. One-to-many: Quill mapped to both Peak and River in mapping.
        one_to_many_map = copy.deepcopy(self.fx.peak_mapping)
        one_to_many_map["aliases"][1]["executor_project"]["project"] = "Quill"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, one_to_many_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("ambiguous_alias", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["aliases"][0]["reason"], "ambiguous_alias")
        self.assertEqual(report["mapping_evidence"]["aliases"][1]["reason"], "ambiguous_alias")

        # 3. Duplicate alias key in mapping independently.
        dup_map = copy.deepcopy(self.fx.peak_mapping)
        dup_entry = copy.deepcopy(dup_map["aliases"][0])
        dup_entry["executor_project"]["project"] = "Extra"
        dup_entry["receiving_project"]["project"] = "Other"
        dup_map["aliases"].append(dup_entry)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, dup_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("ambiguous_alias", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["aliases"][0]["reason"], "ambiguous_alias")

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
        self.assertIn("ambiguous_alias", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["aliases"][0]["reason"], "ambiguous_alias")

    def test_exact_validity_interval_and_written_date_boundaries(self):
        # isolated_home sets TZ=UTC so note_append written stamps match UTC today deterministically.
        today = datetime.now(timezone.utc).date()
        obs_day = today - timedelta(days=2)
        v_from = today + timedelta(days=2)
        v_to = today + timedelta(days=10)
        bounded = self.fx.approve_mapping(
            mapping_id="map-bounded",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/bounded.md",
            ev_title="Bounded Mapping",
            source_rel="sources/bounded-review.md",
            source_title="Bounded Review",
            source_text="Exact boundary check.",
            valid_from=v_from.isoformat(),
            valid_to=v_to.isoformat(),
            obs_date=obs_day.isoformat(),
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()

        with replay.isolated_home(self.fx.workdir):
            rep_pre = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
                today=v_from - timedelta(days=1),
            )
            self.assertEqual((rep_pre["status"], rep_pre["reasons"]), ("rejected", ["not_yet_valid"]))

            rep_start = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
                today=v_from,
            )
            self.assertEqual(rep_start["status"], "verified")

            rep_last = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
                today=v_to - timedelta(days=1),
            )
            self.assertEqual(rep_last["status"], "verified")

            rep_end = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, bounded,
                today=v_to,
            )
            self.assertEqual((rep_end["status"], rep_end["reasons"]), ("rejected", ["expired"]))

            rep_before_written = verify.verify(
                BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, self.fx.peak_mapping,
                today=today - timedelta(days=1),
            )
            self.assertEqual(
                (rep_before_written["status"], rep_before_written["reasons"]),
                ("rejected", ["evidence_mismatch"]),
            )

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

        forged_dates = copy.deepcopy(expired_mapping)
        forged_dates["valid_to"] = "2099-01-01"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, forged_dates)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["interval_mismatch"])

    def test_rejects_operation_mismatch_and_agent_or_wrong_issuer(self):
        other_op = copy.deepcopy(self.fx.peak_handoff)
        other_op["operation"] = "note_append"
        code, report, err = self.fx.run_verify(other_op, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["operation_mismatch"])
        self.assertIsNone(report["execution_permission"]["allowed_operation"])
        self.assertEqual(report["mapping_evidence"]["allowed_operation"], replay.OPERATION)
        self.assertEqual(report["mapping_evidence"]["proposed_operation"], "note_append")

        wrong_issuer = copy.deepcopy(self.fx.peak_mapping)
        wrong_issuer["issuer"] = "person:alex"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, wrong_issuer)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["issuer_mismatch"])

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
        pass_calls, report = self.record_calls("person:alex", secret_ash_handoff, self.fx.ash_mapping)
        self.assertEqual((report["status"], report["coverage"]), ("unknown", "incomplete"))
        for calls in pass_calls:
            for tool, args, _ in calls:
                if tool in ("read", "links"):
                    self.assertNotEqual(args.get("vault"), "team/ash")
                if tool == "search":
                    self.assertNotIn("team/ash", args.get("vault", []))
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
        for calls in dana_calls:
            for tool, args, _ in calls:
                if tool in ("read", "links"):
                    self.assertNotEqual(args.get("vault"), "team/executor")
                if tool == "search":
                    self.assertNotIn("team/executor", args.get("vault", []))
        dumped_dana = json.dumps(dana_rep)
        for hidden in (
            "team/executor", "Quill", "Atlas", "Loft", "team/peak", "Peak",
            *self.fx.exec_findings.values(),
        ):
            self.assertNotIn(hidden, dumped_dana)

        # 3. Partial visibility with shared-vault approval: a1, b1 in team/peak supported,
        #    c1 maps to inaccessible team/ash -> unknown without disclosing Ash metadata.
        shared_pairs = [
            ("a1", ("team/executor", "Quill"), ("team/peak", "Peak")),
            ("b1", ("team/executor", "Atlas"), ("team/peak", "River")),
            ("c1", ("team/executor", "Loft"), ("team/ash", "Pine")),
        ]
        shared_mapping = self.fx.approve_mapping(
            mapping_id="map-shared-v1",
            issuer="person:carol",
            ev_vault="org",
            ev_note="mappings/shared.md",
            ev_title="Shared Approvals",
            source_rel="sources/shared-review.md",
            source_title="Shared Review",
            source_text="Cross-register approval in org.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=shared_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        shared_handoff = copy.deepcopy(self.fx.peak_handoff)
        shared_handoff["aliases"][2]["receiving_project"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Pine",
        }
        shared_handoff["aliases"][2]["receiving_finding_ref"] = self.fx.ash_findings["Pine"]
        code, report, err = self.fx.run_verify(shared_handoff, shared_mapping, actor="person:alex")
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["a1", "b1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["c1"])
        self.assertEqual(
            report["mapping_evidence"]["aliases"][2],
            {"alias": "c1", "status": "unknown", "reason": "unavailable"},
        )
        for hidden in ("team/ash", "Ash", "Pine"):
            self.assertNotIn(hidden, json.dumps(report))

        # 3b. B1 regression: changing ONLY hidden c1's receiving_project from Pine to Elm
        #     in shared_mapping must NOT alter visible alias or destination results for Alex.
        shared_mapping_elm = copy.deepcopy(shared_mapping)
        shared_mapping_elm["aliases"][2]["receiving_project"]["project"] = "Elm"
        code_elm, report_elm, err_elm = self.fx.run_verify(
            shared_handoff, shared_mapping_elm, actor="person:alex"
        )
        self.assertEqual((err_elm, code_elm), ("", 2))
        self.assertEqual(report_elm, report, "hidden endpoint change must not alter visible results")
        self.assertEqual(report_elm["mapping_evidence"]["supported_aliases"], ["a1", "b1"])

        # 4. No oracle when c1 has inaccessible evidence in team/ash and c1.receiving_finding_ref
        #    changes from Delta to Peak (B3 regression).
        mixed_ev_mapping = copy.deepcopy(self.fx.peak_mapping)
        mixed_ev_mapping["aliases"][2]["evidence"] = copy.deepcopy(
            self.fx.ash_mapping["aliases"][2]["evidence"]
        )
        handoff_c1_peak = copy.deepcopy(self.fx.peak_handoff)
        handoff_c1_peak["aliases"][2]["receiving_finding_ref"] = self.fx.peak_findings["Peak"]
        c_d, rep_d, _ = self.fx.run_verify(self.fx.peak_handoff, mixed_ev_mapping, actor="person:alex")
        c_p, rep_p, _ = self.fx.run_verify(handoff_c1_peak, mixed_ev_mapping, actor="person:alex")
        self.assertEqual((c_d, rep_d["status"]), (2, "unknown"))
        self.assertEqual((c_d, rep_d), (c_p, rep_p), "hidden evidence must not affect visible rows")

        # 5. No oracle from a hidden mapping row with different executor projects.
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
        self.assertEqual((c_ex, rep_ex), (c_qu, rep_qu), "hidden mapping row must not create oracle")

        # 6. No oracle from a hidden handoff row whose executor is inaccessible.
        hidden_h_delta = copy.deepcopy(self.fx.peak_handoff)
        hidden_h_delta["aliases"][2]["executor_project"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Ash",
        }
        hidden_h_delta["aliases"][2]["executor_finding_ref"] = self.fx.ash_findings["Ash"]

        hidden_h_peak = copy.deepcopy(hidden_h_delta)
        hidden_h_peak["aliases"][2]["receiving_finding_ref"] = self.fx.peak_findings["Peak"]

        c_hd, rep_hd, _ = self.fx.run_verify(hidden_h_delta, self.fx.peak_mapping, actor="person:alex")
        c_hp, rep_hp, _ = self.fx.run_verify(hidden_h_peak, self.fx.peak_mapping, actor="person:alex")
        self.assertEqual((c_hd, rep_hd["status"]), (2, "unknown"))
        self.assertEqual((c_hd, rep_hd), (c_hp, rep_hp), "hidden handoff row must not create oracle")
        self.assertEqual(rep_hd["mapping_evidence"]["supported_aliases"], ["a1", "b1"])
        self.assertEqual(rep_hd["mapping_evidence"]["unknown_aliases"], ["c1"])

        # 7. Foreign principal with locally readable vault name must NOT leak foreign project.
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

        # 8. Partial visibility must STILL enforce scheduled-request binding on every visible alias.
        extra_peak_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", f"99 {replay.TEST_ID} duplicate_save", "2025-05-07"
        )
        self.fx.sync()
        partial_bad = copy.deepcopy(shared_handoff)
        partial_bad["aliases"][0]["receiving_finding_ref"] = extra_peak_finding
        code, report, err = self.fx.run_verify(partial_bad, shared_mapping, actor="person:alex")
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["c1"])
        self.assertEqual(report["mapping_evidence"]["destination"]["status"], "rejected")

    def test_distinguishes_missing_markers_from_negative_and_binds_source_digest(self):
        # 1. Unmapped alias (complete visible data) -> rejected.
        short_mapping = copy.deepcopy(self.fx.peak_mapping)
        short_mapping["aliases"] = short_mapping["aliases"][:2]
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, short_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertIn("unmapped_alias", report["reasons"])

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

        # 4. Deleting ONLY Peak's [project] marker (keeping finding intact) -> unknown/unavailable.
        peak_note = self.fx.root / "vaults/team/peak/exploration/Peak.md"
        orig_peak_note = peak_note.read_text(encoding="utf-8")
        no_marker = "\n".join(
            line for line in orig_peak_note.splitlines() if not line.startswith("- [project] ")
        ) + "\n"
        peak_note.write_text(no_marker, encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        peak_note.write_text(orig_peak_note, encoding="utf-8")

        # 5. Deleting ONLY history's [scope] marker (keeping [request] intact) -> unknown/unavailable.
        hist_path = self.fx.root / "vaults/team/peak/exploration/history.md"
        orig_hist = hist_path.read_text(encoding="utf-8")
        no_scope = "\n".join(
            line for line in orig_hist.splitlines() if not line.startswith("- [scope] ")
        ) + "\n"
        hist_path.write_text(no_scope, encoding="utf-8")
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

    def test_register_duplicate_request_id_and_trigger_checks(self):
        # 1. Wrong request_id in handoff vs scheduled [request] line -> rejected/register_mismatch.
        bad_req = copy.deepcopy(self.fx.peak_handoff)
        bad_req["request_id"] = "explore-different-request"
        code, report, err = self.fx.run_verify(bad_req, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])

        # 2. Duplicate scheduled [request] ID in history.md -> rejected/register_mismatch (S1).
        hist_path = self.fx.root / "vaults/team/peak/exploration/history.md"
        orig_hist = hist_path.read_text(encoding="utf-8")
        dup_req_payload = {
            "version": 1,
            "id": replay.REQUEST_ID,
            "question": "Different duplicate request.",
            "decision_refs": [],
            "evidence_refs": [self.fx.peak_findings["Peak"]],
            "hypotheses": ["h1", "h2"],
            "test_id": replay.TEST_ID,
            "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
            "max_attempts": 1,
        }
        self.fx.add_register_line("team/peak", "history", "request", dup_req_payload, "2025-05-08")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])
        hist_path.write_text(orig_hist, encoding="utf-8")
        self.fx.sync()

        # 2b. S1: Duplicate-JSON-key or malformed [request] line in history.md must fail closed.
        for bad_req_text in (
            f'{{"id":"{replay.REQUEST_ID}","question":"A","question":"B"}}',
            '{malformed-json',
        ):
            with self.subTest(malformed_history_request=bad_req_text):
                self.fx.add_register_line("team/peak", "history", "request", bad_req_text, "2025-05-08")
                self.fx.sync()
                code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
                self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
                self.assertEqual(report["reasons"], ["register_mismatch"])
                hist_path.write_text(orig_hist, encoding="utf-8")
                self.fx.sync()

        # 3. Wrong trigger on executor finding directly exercises the trigger check.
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

        # 4. Wrong trigger on receiving finding STILL cited by scheduled request.
        wrong_recv_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", "99 rename stale_hit", "2025-05-07"
        )
        bad_req_payload = {
            "version": 1,
            "id": "explore-trigger-check-request",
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
        bad_recv_trigger["request_id"] = "explore-trigger-check-request"
        bad_recv_trigger["receiving"]["request_ref"] = bad_req_ref
        bad_recv_trigger["aliases"][0]["receiving_finding_ref"] = wrong_recv_finding
        code, report, err = self.fx.run_verify(bad_recv_trigger, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

    def test_strict_replay_mutations_for_integrity_edges_and_two_pass_stability(self):
        check_today = datetime.now(timezone.utc).date()
        pass_calls, _ = self.record_calls(
            "person:carol", self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )

        # Baseline strict replay succeeds and consumes every recorded call in both passes.
        ok_rep, passes = self.replay_recorded(
            pass_calls, self.fx.peak_handoff, self.fx.peak_mapping,
            check_today=check_today, expect_all_consumed=True,
        )
        self.assertEqual(ok_rep["status"], "verified")
        self.assertEqual(passes[0], passes[1])

        # 1. Server status.vault.defects change on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        mutated[1][0][2][1]["vault"]["defects"] = 1
        rep, _ = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 2. Visibility change on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        mutated[1][0][2][1]["server"]["vaults"] = ["org", "person/carol", "team/executor", "team/peak"]
        mutated[1][0][2][1]["server"]["write_vaults"] = ["org", "person/carol", "team/executor", "team/peak"]
        rep, _ = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 3. Physical entry omitted from body["lines"] in history.md (S2) -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "read" and args.get("note") == "exploration/history.md":
                    body = reply[1]
                    body["text"] += "- [scope] Other #stated (2025-05-07)\n"
                    new_sum = "sha256:" + replay.sha256_hex(body["text"])
                    body["loc"]["checksum"] = new_sum
                    for line in body["lines"]:
                        line["loc"]["checksum"] = new_sum
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 3b. Inspected finding carrying an expired valid.to (S2) -> rejected/register_mismatch.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "read" and args.get("note") == "exploration/Peak.md":
                    for line in reply[1]["lines"]:
                        if line.get("category") == "finding":
                            line["valid"] = {"from": line["date"], "to": "2025-06-01"}
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("rejected", ["register_mismatch"]))
        self.assertEqual(rep["mapping_evidence"]["registers"]["receiving"]["status"], "rejected")

        # 3c. Unreferenced finding in Peak.md carrying expired valid.to (S2) -> register rejected.
        peak_path = self.fx.root / "vaults/team/peak/exploration/Peak.md"
        orig_peak_text = peak_path.read_text(encoding="utf-8")
        self.fx.add_register_line(
            "team/peak", "Peak", "finding", f"77 {replay.TEST_ID} duplicate_save", "2025-05-07"
        )
        self.fx.sync()
        unref_calls, _ = self.record_calls(
            "person:carol", self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        mutated = copy.deepcopy(unref_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "read" and args.get("note") == "exploration/Peak.md":
                    reply[1]["lines"][-1]["valid"] = {"from": "2025-05-07", "to": "2025-06-01"}
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("rejected", ["register_mismatch"]))
        self.assertEqual(rep["mapping_evidence"]["registers"]["receiving"]["status"], "rejected")
        peak_path.write_text(orig_peak_text, encoding="utf-8")
        self.fx.sync()

        # 4. Top-level read.superseded disagrees with per-line superseded_by -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "read" and args.get("note") == "mappings/peak-register.md":
                    a1_loc = copy.deepcopy(reply[1]["lines"][0]["loc"])
                    reply[1]["superseded"] = [{"line": a1_loc["lines"][0], "by": [a1_loc]}]
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 4b. S5: Author metadata (identity_trust) changes on pass 2 only -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for tool, args, reply in mutated[1]:
            if tool == "read" and args.get("note") == "mappings/peak-register.md":
                reply[1]["lines"][0]["author"]["identity_trust"] = "credential"
        rep, _ = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 4c. B3: Search returns empty hits, superseded mismatch, or missing text -> unknown/incomplete.
        for search_mode in ("empty_hits", "superseded_hit", "missing_text"):
            with self.subTest(search_mutation=search_mode):
                mutated = copy.deepcopy(pass_calls)
                for p in (0, 1):
                    for tool, args, reply in mutated[p]:
                        if tool == "search":
                            if search_mode == "empty_hits":
                                reply[1]["hits"] = []
                            elif search_mode == "superseded_hit":
                                fake_sup = [copy.deepcopy(reply[1]["hits"][0]["loc"])]
                                reply[1]["hits"][0]["superseded_by"] = fake_sup
                                reply[1]["hits"][0]["line"]["superseded_by"] = fake_sup
                            else:
                                reply[1]["hits"][0].pop("text", None)
                rep, passes = self.replay_recorded(
                    mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
                )
                self.assertEqual(passes[0], passes[1])
                self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 5. Contradictory `by` attribution on outgoing src edge (S3) -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "links" and args.get("note") == "mappings/peak-register.md":
                    for edge in reply[1]["edges"]:
                        if edge.get("name") == "src":
                            edge["by"] = {"actor": "agent:reviewer", "kind": "ai"}
                            break
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 6. Truncated source read in both passes -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "read" and args.get("note") == "sources/peak-mapping-review.md":
                    reply[1]["truncated"] = True
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 7. Inconsistent source edge checksum on second approval -> unknown/incomplete.
        mutated = copy.deepcopy(pass_calls)
        for p in (0, 1):
            for tool, args, reply in mutated[p]:
                if tool == "links" and args.get("note") == "mappings/peak-register.md":
                    src_edges = [e for e in reply[1]["edges"] if e.get("name") == "src"]
                    src_edges[1]["to"]["checksum"] = "sha256:" + "f" * 64
        rep, passes = self.replay_recorded(
            mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        self.assertEqual(passes[0], passes[1])
        self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

        # 8. Contradiction edge with missing/wrong line_id (with or without lines) or stale checksum -> unknown/incomplete.
        a1_line_id = self.fx.peak_mapping["aliases"][0]["evidence"]["line_id"]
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
        disputed_calls, _ = self.record_calls(
            "person:carol", self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
        )
        for mode in (
            "missing_line_id",
            "wrong_line_id",
            "wrong_line_id_no_lines",
            "missing_line_id_and_lines",
            "other_note",
            "missing_name",
            "stale_checksum",
        ):
            with self.subTest(contradiction_edge_mutation=mode):
                mutated = copy.deepcopy(disputed_calls)
                touched = 0
                for p in (0, 1):
                    for tool, args, reply in mutated[p]:
                        if tool == "links" and args.get("note") == "mappings/peak-register.md":
                            for edge in reply[1]["edges"]:
                                if edge.get("name") == "contradicts":
                                    if mode == "missing_line_id":
                                        edge["to"].pop("line_id", None)
                                    elif mode == "wrong_line_id":
                                        edge["to"]["line_id"] = "000000000000"
                                    elif mode == "wrong_line_id_no_lines":
                                        edge["to"]["line_id"] = "000000000000"
                                        edge["to"].pop("lines", None)
                                    elif mode == "missing_line_id_and_lines":
                                        edge["to"].pop("line_id", None)
                                        edge["to"].pop("lines", None)
                                    elif mode == "other_note":
                                        edge["to"]["note"] = "mappings/other.md"
                                    elif mode == "missing_name":
                                        edge.pop("name", None)
                                    else:
                                        edge["to"]["checksum"] = "sha256:" + "e" * 64
                                    touched += 1
                self.assertEqual(touched, 2)
                rep, passes = self.replay_recorded(
                    mutated, self.fx.peak_handoff, self.fx.peak_mapping, check_today=check_today
                )
                self.assertEqual(passes[0], passes[1])
                self.assertEqual((rep["status"], rep["reasons"]), ("unknown", ["incomplete"]))

    def test_partial_visibility_never_supports_a_destination_the_spec_cannot_confirm(self):
        # Approvals in a vault everyone reads commit to destination a1/Peak. c1 lies in
        # team/ash, which person:alex cannot read, so Alex cannot check the complete spec.
        shared_pairs = [
            ("a1", ("team/executor", "Quill"), ("team/peak", "Peak")),
            ("b1", ("team/executor", "Atlas"), ("team/peak", "River")),
            ("c1", ("team/executor", "Loft"), ("team/ash", "Pine")),
        ]
        shared_mapping = self.fx.approve_mapping(
            mapping_id="map-shared-dest-v1",
            issuer="person:carol",
            ev_vault="org",
            ev_note="mappings/shared-dest.md",
            ev_title="Shared Destination Approvals",
            source_rel="sources/shared-dest-review.md",
            source_title="Shared Destination Review",
            source_text="Cross-register approval in org with destination Peak.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=replay.OPERATION,
            pairs=shared_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        shared_handoff = copy.deepcopy(self.fx.peak_handoff)
        shared_handoff["aliases"][2]["receiving_project"] = {
            "principal": replay.PRINCIPAL, "vault": "team/ash", "project": "Pine",
        }
        shared_handoff["aliases"][2]["receiving_finding_ref"] = self.fx.ash_findings["Pine"]

        # Both submitted destinations switched from Peak to b1/River; approvals unchanged.
        river_handoff = copy.deepcopy(shared_handoff)
        river_handoff["receiving"]["destination"]["project"] = "River"
        river_mapping = copy.deepcopy(shared_mapping)
        river_mapping["destination"] = {
            "alias": "b1",
            "executor_project": copy.deepcopy(shared_mapping["aliases"][1]["executor_project"]),
            "receiving_project": copy.deepcopy(shared_mapping["aliases"][1]["receiving_project"]),
        }

        reports = {}
        for name, handoff, mapping in (
            ("approved_peak", shared_handoff, shared_mapping),
            ("unapproved_river", river_handoff, river_mapping),
        ):
            with self.subTest(destination=name):
                code, report, err = self.fx.run_verify(handoff, mapping, actor="person:alex")
                reports[name] = report
                self.assertEqual(
                    (err, code, report["status"], report["coverage"]),
                    ("", 2, "unknown", "incomplete"),
                )
                evidence = report["mapping_evidence"]
                self.assertEqual(
                    evidence["destination"], {"status": "unknown", "reason": "unavailable"}
                )
                self.assertEqual(evidence["supported_aliases"], ["a1", "b1"])
                self.assertEqual(evidence["rejected_aliases"], [])
                self.assertEqual(evidence["unknown_aliases"], ["c1"])
                self.assertEqual(
                    evidence["aliases"][2],
                    {"alias": "c1", "status": "unknown", "reason": "unavailable"},
                )
                for row in evidence["aliases"]:
                    self.assertNotIn("is_destination", row)
                for hidden in ("team/ash", "Ash", "Pine"):
                    self.assertNotIn(hidden, json.dumps(report))
                self.assert_never_grants(report)

        # The answer does not tell the approved destination from the unapproved one.
        self.assertEqual(reports["unapproved_river"], reports["approved_peak"])

        # Hidden-row isolation holds with the switched destination as well.
        river_mapping_elm = copy.deepcopy(river_mapping)
        river_mapping_elm["aliases"][2]["receiving_project"]["project"] = "Elm"
        code, report_elm, err = self.fx.run_verify(
            river_handoff, river_mapping_elm, actor="person:alex"
        )
        self.assertEqual((err, code), ("", 2))
        self.assertEqual(report_elm, reports["unapproved_river"])

        # A definite negative on visible input stays a negative: the two submitted
        # destinations disagree, whatever the hidden row holds.
        code, report, err = self.fx.run_verify(river_handoff, shared_mapping, actor="person:alex")
        self.assertEqual((err, code, report["status"]), ("", 2, "unknown"))
        dest = report["mapping_evidence"]["destination"]
        self.assertEqual((dest["status"], dest["reason"]), ("rejected", "destination_mismatch"))
        self.assertNotIn("evidenced_receiving_project", dest)

        # Control with the complete spec in view: the same switch is rejected by the spec
        # digest, and the approved destination is still affirmed.
        river_full_handoff = copy.deepcopy(self.fx.peak_handoff)
        river_full_handoff["receiving"]["destination"]["project"] = "River"
        river_full_mapping = copy.deepcopy(self.fx.peak_mapping)
        river_full_mapping["destination"] = {
            "alias": "b1",
            "executor_project": copy.deepcopy(self.fx.peak_mapping["aliases"][1]["executor_project"]),
            "receiving_project": copy.deepcopy(self.fx.peak_mapping["aliases"][1]["receiving_project"]),
        }
        code, report, err = self.fx.run_verify(river_full_handoff, river_full_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["evidence_mismatch"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])
        self.assertNotEqual(report["mapping_evidence"]["destination"]["status"], "supported")

        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 0, "verified"))
        self.assertEqual(report["mapping_evidence"]["destination"]["status"], "supported")
        self.assertEqual(
            [row["is_destination"] for row in report["mapping_evidence"]["aliases"]],
            [True, False, False],
        )

    def test_missing_cited_finding_is_unknown_whatever_else_would_reject(self):
        # Delete the executor finding cited by a1 and keep Quill's [project] marker.
        quill_note = self.fx.root / "vaults/team/executor/exploration/Quill.md"
        orig_quill = quill_note.read_text(encoding="utf-8")
        kept = [line for line in orig_quill.splitlines() if not line.startswith("- [finding] ")]
        self.assertTrue(any(line.startswith("- [project] Quill ") for line in kept))
        quill_note.write_text("\n".join(kept) + "\n", encoding="utf-8")
        self.fx.sync()

        handoff = self.fx.peak_handoff
        mapping = self.fx.peak_mapping

        other_operation = copy.deepcopy(handoff)
        other_operation["operation"] = "note_append"

        other_receiving_endpoint = copy.deepcopy(handoff)
        other_receiving_endpoint["aliases"][0]["receiving_project"]["project"] = "River"

        foreign_receiving_vault = copy.deepcopy(handoff)
        foreign_receiving_vault["aliases"][0]["receiving_project"]["vault"] = "team/ash"

        unmapped = copy.deepcopy(mapping)
        unmapped["aliases"] = unmapped["aliases"][1:]

        many_to_one = copy.deepcopy(handoff)
        many_to_one["aliases"][0]["receiving_project"] = copy.deepcopy(
            handoff["aliases"][1]["receiving_project"]
        )
        many_to_one["aliases"][0]["receiving_finding_ref"] = handoff["aliases"][1][
            "receiving_finding_ref"
        ]

        unscheduled_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", f"99 {replay.TEST_ID} duplicate_save", "2025-05-07"
        )
        self.fx.sync()
        not_in_request = copy.deepcopy(handoff)
        not_in_request["aliases"][0]["receiving_finding_ref"] = unscheduled_finding

        # (name, handoff, mapping, receiving register status). The last two cases cite a
        # receiving finding set that the scheduled request does not have, which rejects the
        # receiving register itself. The executor register, where the finding is missing,
        # is verified in every case.
        cases = (
            ("missing_only", handoff, mapping, "verified"),
            ("operation_mismatch", other_operation, mapping, "verified"),
            ("receiving_endpoint_mismatch", other_receiving_endpoint, mapping, "verified"),
            ("receiving_endpoint_other_vault", foreign_receiving_vault, mapping, "verified"),
            ("unmapped_alias", handoff, unmapped, "verified"),
            ("ambiguous_alias", many_to_one, mapping, "rejected"),
            ("finding_not_in_request", not_in_request, mapping, "rejected"),
        )
        for name, case_handoff, case_mapping, receiving_status in cases:
            with self.subTest(other_reason=name):
                code, report, err = self.fx.run_verify(case_handoff, case_mapping)
                self.assertEqual(
                    (err, code, report["status"], report["coverage"]),
                    ("", 2, "unknown", "incomplete"),
                )
                self.assertEqual(report["reasons"], ["unavailable"])
                evidence = report["mapping_evidence"]
                self.assertEqual(
                    evidence["aliases"][0],
                    {**case_handoff["aliases"][0], "status": "unknown", "reason": "unavailable"},
                )
                self.assertIn("a1", evidence["unknown_aliases"])
                self.assertNotIn("a1", evidence["rejected_aliases"])
                self.assertNotIn("a1", evidence["supported_aliases"])
                self.assertEqual(evidence["registers"]["executor"]["status"], "verified")
                self.assertEqual(evidence["registers"]["receiving"]["status"], receiving_status)
                self.assert_never_grants(report)

        # The same holds for a receiving finding that is gone while the request still cites it.
        quill_note.write_text(orig_quill, encoding="utf-8")
        river_note = self.fx.root / "vaults/team/peak/exploration/River.md"
        orig_river = river_note.read_text(encoding="utf-8")
        river_note.write_text(
            "\n".join(
                line for line in orig_river.splitlines() if not line.startswith("- [finding] ")
            ) + "\n",
            encoding="utf-8",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(other_operation, mapping)
        self.assertEqual(
            (err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete")
        )
        self.assertEqual(report["reasons"], ["unavailable"])
        evidence = report["mapping_evidence"]
        self.assertEqual(evidence["unknown_aliases"], ["b1"])
        self.assertEqual(evidence["rejected_aliases"], ["a1", "c1"])
        self.assertEqual(
            evidence["aliases"][1],
            {**other_operation["aliases"][1], "status": "unknown", "reason": "unavailable"},
        )

        # Control: with every cited finding back in place the other reason is a negative again.
        river_note.write_text(orig_river, encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(other_operation, mapping)
        self.assertEqual(
            (err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete")
        )
        self.assertEqual(report["reasons"], ["operation_mismatch"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1", "b1", "c1"])

    def test_request_and_test_ids_are_printed_only_when_the_records_confirm_them(self):
        secret_request_id = "explore-Ash-confidential-req"
        secret_test_id = "ash_confidential_trigger"

        # 1. Restricted Ash handoff with Peak's vault and request reference substituted, the
        #    Ash projects and the confidential ids kept. The register is rejected on its scope.
        substituted = copy.deepcopy(self.fx.ash_handoff)
        substituted["request_id"] = secret_request_id
        substituted["test_id"] = secret_test_id
        substituted["receiving"]["vault"] = "team/peak"
        substituted["receiving"]["request_ref"] = self.fx.peak_request_ref
        pass_calls, report = self.record_calls("person:alex", substituted, self.fx.ash_mapping)
        self.assertEqual((report["status"], report["coverage"]), ("unknown", "incomplete"))
        self.assertEqual(
            report["mapping_evidence"]["registers"]["receiving"],
            {"status": "rejected", "reason": "register_mismatch"},
        )
        queried = 0
        for calls in pass_calls:
            for tool, args, _ in calls:
                queried += 1
                if tool in ("read", "links"):
                    self.assertNotEqual(args.get("vault"), "team/ash")
                if tool == "search":
                    self.assertNotIn("team/ash", args.get("vault", []))
        self.assertGreater(queried, 0)
        dumped = json.dumps(report)
        for hidden in (
            secret_request_id, secret_test_id, "team/ash", "Ash", "Elm", "Pine", "map-ash-v1",
            self.fx.ash_request_ref, *self.fx.ash_findings.values(),
        ):
            self.assertNotIn(hidden, dumped)
        for field in ("request_id", "test_id", "proposed_operation"):
            self.assertNotIn(field, report["mapping_evidence"])
        self.assert_never_grants(report)

        # 2. The same through the command line, as the caller sees it.
        code, cli_report, err = self.fx.run_verify(
            substituted, self.fx.ash_mapping, actor="person:alex"
        )
        self.assertEqual((err, code, cli_report), ("", 2, report))

        # 3. Ids that the readable records contradict are not printed either.
        for field, value in (("request_id", "explore-not-the-scheduled-one"),
                             ("test_id", "not_the_scheduled_trigger")):
            with self.subTest(contradicted=field):
                wrong = copy.deepcopy(self.fx.peak_handoff)
                wrong[field] = value
                code, report, err = self.fx.run_verify(wrong, self.fx.peak_mapping)
                self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
                self.assertEqual(report["reasons"], ["register_mismatch"])
                self.assertNotIn(value, json.dumps(report))
                self.assertNotIn("request_id", report["mapping_evidence"])
                self.assertNotIn("test_id", report["mapping_evidence"])

        # 4. A rejected executor register leaves the test id unconfirmed on that side.
        wrong_exec_scope = copy.deepcopy(self.fx.peak_handoff)
        wrong_exec_scope["executor"]["projects"] = ["Quill", "Atlas"]
        code, report, err = self.fx.run_verify(wrong_exec_scope, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["mapping_evidence"]["registers"]["executor"]["status"], "rejected")
        self.assertEqual(report["mapping_evidence"]["request_id"], replay.REQUEST_ID)
        self.assertNotIn("test_id", report["mapping_evidence"])
        self.assertNotIn("proposed_operation", report["mapping_evidence"])

        # 5. Control: ids confirmed by the scheduled request are printed, also when the
        #    result is negative for another reason.
        swapped = copy.deepcopy(self.fx.peak_handoff)
        swapped["receiving"]["destination"]["project"] = "Delta"
        for name, handoff, status in (
            ("verified", self.fx.peak_handoff, "verified"),
            ("destination_mismatch", swapped, "rejected"),
        ):
            with self.subTest(confirmed=name):
                _, report, _ = self.fx.run_verify(handoff, self.fx.peak_mapping)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["mapping_evidence"]["request_id"], replay.REQUEST_ID)
                self.assertEqual(report["mapping_evidence"]["test_id"], replay.TEST_ID)
                self.assertEqual(report["mapping_evidence"]["proposed_operation"], replay.OPERATION)

    def test_replay_script_isolates_every_subprocess_env_under_optimization(self):
        # Instrument the exograph binary via a wrapper script that logs HOME and XDG_CONFIG_HOME
        # for EVERY spawned exograph process (sync, note_append serve, verify serve).
        resolved_binary = shutil.which(BINARY) or BINARY
        with tempfile.TemporaryDirectory() as outer:
            outer_path = Path(outer)
            sentinel_home = outer_path / "caller-sentinel-home"
            sentinel_home.mkdir()
            env_log = outer_path / "spawned-env.jsonl"
            shim = outer_path / "exograph-shim"
            shim.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                f"with open({str(env_log)!r}, 'a', encoding='utf-8') as f:\n"
                "    f.write(json.dumps({'home': os.environ.get('HOME'), "
                "'xdg': os.environ.get('XDG_CONFIG_HOME'), "
                "'tz': os.environ.get('TZ'), 'argv': sys.argv[1:]}) + '\\n')\n"
                f"os.execvp({resolved_binary!r}, [{resolved_binary!r}, *sys.argv[1:]])\n",
                encoding="utf-8",
            )
            shim.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)

            proc = subprocess.run(
                [sys.executable, "-O", "-I", "-B", str(HERE / "replay.py"), "--binary", str(shim)],
                env={
                    "HOME": str(sentinel_home),
                    "XDG_CONFIG_HOME": str(sentinel_home),
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                },
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stderr, "")
            records = [
                json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines()
            ]
            # Confirm sync, note_append (serve), and verify (serve) were all recorded and isolated.
            subcommands = {rec["argv"][0] for rec in records if rec["argv"]}
            self.assertTrue({"sync", "serve"}.issubset(subcommands), subcommands)
            self.assertGreaterEqual(len(records), 8)
            for rec in records:
                self.assertNotEqual(rec["home"], str(sentinel_home), rec)
                self.assertNotEqual(rec["xdg"], str(sentinel_home), rec)
                self.assertEqual(rec["tz"], "UTC", rec)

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
