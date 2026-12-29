"""Unit and live Exograph integration tests for examples/executor-mapping."""

import copy
from datetime import date, datetime, timezone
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
            verify.decode_json_bytes(b"[]" )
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
        # Access rights are reported separately from mapping evidence.
        self.assertEqual(peak["access_rights"]["caller_chain"], ["person:carol"])
        self.assertIn("team/peak", peak["access_rights"]["readable_vaults"])
        self.assertEqual(peak["mapping_evidence"]["issuer"], "person:carol")
        self.assertEqual(peak["mapping_evidence"]["allowed_operation"], replay.OPERATION)

        # Standing test: delete index, rebuild, and get identical answers.
        shutil.rmtree(self.fx.root / "index")
        self.fx.sync()
        code1_re, peak_re, _ = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        code2_re, ash_re, _ = self.fx.run_verify(self.fx.ash_handoff, self.fx.ash_mapping)
        self.assertEqual((code1_re, peak_re), (code1, peak))
        self.assertEqual((code2_re, ash_re), (code2, ash))

    def test_similar_names_and_matching_measurements_cannot_prove_identity(self):
        # A third register uses the exact same project names and finding counts as the executor,
        # but has no explicit approved mapping for city:team/twin:*.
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
        self.assertEqual(err, "")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["coverage"], "complete")
        self.assertIn("endpoint_mismatch", report["reasons"])
        self.assertIn("destination_mismatch", report["reasons"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])
        self.assert_never_grants(report)

    def test_exchanged_destination_same_register_and_cross_register(self):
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

        # 3. Tamper with mapping.json destination to claim c1/Delta even though Exograph
        #    only approved a1/Peak "as destination".
        forged_mapping = copy.deepcopy(self.fx.peak_mapping)
        forged_mapping["destination"] = {
            "alias": "c1",
            "executor_project": copy.deepcopy(forged_mapping["aliases"][2]["executor_project"]),
            "receiving_project": copy.deepcopy(forged_mapping["aliases"][2]["receiving_project"]),
        }
        code, report, err = self.fx.run_verify(swapped, forged_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["destination_mismatch"])

    def test_revoked_mapping_shows_remaining_supported_aliases(self):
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

    def test_rejects_ambiguous_many_to_one_and_one_to_many_aliases(self):
        # Many-to-one: both a1 (Quill) and b1 (Atlas) map to Peak.
        many_to_one_map = copy.deepcopy(self.fx.peak_mapping)
        many_to_one_map["aliases"][1]["receiving_project"]["project"] = "Peak"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, many_to_one_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["c1"])
        self.assertEqual(report["mapping_evidence"]["rejected_aliases"], ["a1", "b1"])

        # One-to-many: Quill mapped to both Peak and River in mapping.
        one_to_many_map = copy.deepcopy(self.fx.peak_mapping)
        one_to_many_map["aliases"][1]["executor_project"]["project"] = "Quill"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, one_to_many_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["c1"])

        # Extra unreferenced colliding alias in mapping.aliases also rejected.
        extra_collision = copy.deepcopy(self.fx.peak_mapping)
        extra_entry = copy.deepcopy(extra_collision["aliases"][0])
        extra_entry["alias"] = "d1"
        extra_entry["executor_project"]["project"] = "Extra"
        extra_collision["aliases"].append(extra_entry)
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, extra_collision)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["ambiguous_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])

    def test_rejects_expired_not_yet_valid_and_interval_mismatch(self):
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
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])

        # Claiming extended dates in mapping JSON does not bypass the Exograph @effective interval.
        forged_dates = copy.deepcopy(expired_mapping)
        forged_dates["valid_to"] = "2099-01-01"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, forged_dates)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["interval_mismatch"])

        # Future-dated register statements are rejected when checked before their date.
        report = verify.verify(
            BINARY, self.fx.root, "person:carol", self.fx.peak_handoff, self.fx.peak_mapping,
            today=date(2025, 4, 1),
        )
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["reasons"], ["register_mismatch"])

        # Future-dated approval observation is rejected as evidence_mismatch.
        future_obs_mapping = self.fx.approve_mapping(
            mapping_id="map-future-obs",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/future-obs.md",
            ev_title="Future Dated Approval",
            source_rel="sources/future-obs-review.md",
            source_title="Future Obs Review",
            source_text="Future dated statement.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2098-01-01",
            operation=replay.OPERATION,
            pairs=self.fx.peak_pairs,
            dest_alias="a1",
        )
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, future_obs_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["evidence_mismatch"])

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
        # Operation mismatch between handoff and mapping.
        other_op = copy.deepcopy(self.fx.peak_handoff)
        other_op["operation"] = "note_append"
        code, report, err = self.fx.run_verify(other_op, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["operation_mismatch"])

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

    def test_access_boundaries_never_disclose_inaccessible_metadata(self):
        # 1. person:alex can read executor + peak, NOT ash.
        code, report, err = self.fx.run_verify(
            self.fx.ash_handoff, self.fx.ash_mapping, actor="person:alex"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        dumped = json.dumps(report)
        for hidden in (
            "team/ash", "Ash", "Elm", "Pine", "map-register-2",
            self.fx.ash_request_ref, *self.fx.ash_findings.values(),
            self.fx.ash_mapping["aliases"][0]["evidence"]["line_id"],
        ):
            self.assertNotIn(hidden, dumped)
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], [])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["a1", "b1", "c1"])
        self.assert_never_grants(report)

        # 2. person:dana can read ash, NOT executor or peak.
        code, report, err = self.fx.run_verify(
            self.fx.ash_handoff, self.fx.ash_mapping, actor="person:dana"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        dumped = json.dumps(report)
        for hidden in (
            "team/executor", "Quill", "Atlas", "Loft", "team/peak", "Peak",
            *self.fx.exec_findings.values(),
        ):
            self.assertNotIn(hidden, dumped)

        # 3. Partial visibility: a1 and b1 in team/peak are supported, while c1's evidence
        #    lives in team/ash (inaccessible to person:alex).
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
        c1_out = report["mapping_evidence"]["aliases"][2]
        self.assertEqual(c1_out, {"alias": "c1", "status": "unknown", "reason": "unavailable"})
        dumped = json.dumps(report)
        for hidden in ("team/ash", "Ash", "Elm", "Pine", "ash-register"):
            self.assertNotIn(hidden, dumped)

        # 4. Hidden ambiguity across an inaccessible vault must yield unknown, not reveal Ash.
        hidden_ambig = copy.deepcopy(self.fx.peak_mapping)
        hidden_ambig["aliases"].append(copy.deepcopy(self.fx.ash_mapping["aliases"][0]))
        code, report, err = self.fx.run_verify(
            self.fx.peak_handoff, hidden_ambig, actor="person:alex"
        )
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["b1", "c1"])
        self.assertEqual(report["mapping_evidence"]["unknown_aliases"], ["a1"])
        self.assertNotIn("team/ash", json.dumps(report))
        self.assertNotIn("Ash", json.dumps(report))

    def test_distinguishes_missing_data_from_negative_results(self):
        # Unmapped alias (complete visible data) -> negative (rejected, exit 1).
        short_mapping = copy.deepcopy(self.fx.peak_mapping)
        short_mapping["aliases"] = short_mapping["aliases"][:2]
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, short_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 1, "rejected", "complete"))
        self.assertEqual(report["reasons"], ["unmapped_alias"])
        self.assertEqual(report["mapping_evidence"]["supported_aliases"], ["a1", "b1"])

        # Edited source document -> negative (source_mismatch, exit 1).
        src_path = self.fx.root / "vaults/team/peak/sources/peak-mapping-review.md"
        orig_src = src_path.read_text(encoding="utf-8")
        src_path.write_text(orig_src + "m2 Edited after approval.\n", encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["source_mismatch"])

        # Deleted source document -> missing data (unknown/unavailable, exit 2).
        src_path.unlink()
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        src_path.write_text(orig_src, encoding="utf-8")

        # Deleted register history -> missing data (unknown/unavailable, exit 2).
        hist_path = self.fx.root / "vaults/team/peak/exploration/history.md"
        orig_hist = hist_path.read_text(encoding="utf-8")
        hist_path.unlink()
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))
        self.assertEqual(report["reasons"], ["unavailable"])
        hist_path.write_text(orig_hist, encoding="utf-8")

        # Modified mapping note checksum -> negative (checksum_mismatch, exit 1).
        map_path = self.fx.root / "vaults/team/peak/mappings/peak-register.md"
        map_path.write_text(map_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.fx.sync()
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["checksum_mismatch"])

    def test_two_pass_instability_and_incomplete_mcp_replies_yield_unknown(self):
        # Capture real server replies and mutate pass 2 to simulate concurrent change or cuts.
        check_today = datetime.now(timezone.utc).date()
        real_server = verify.mcp.Server(BINARY, str(self.fx.root), ["--as", "person:carol"])
        recorded = []
        try:
            real_server.handshake("recorder", "1")
            orig_call = real_server.call

            def recording_call(tool, args):
                reply = orig_call(tool, args)
                recorded.append((tool, copy.deepcopy(args), copy.deepcopy(reply)))
                return reply

            real_server.call = recording_call
            handoff = verify.validate_handoff(self.fx.peak_handoff)
            mapping = verify.validate_mapping(self.fx.peak_mapping)
            r1, s1 = verify.run_pass(real_server, ["person:carol"], handoff, mapping, check_today)
            r2, s2 = verify.run_pass(real_server, ["person:carol"], handoff, mapping, check_today)
            self.assertEqual((r1, s1), (r2, s2))
        finally:
            real_server.close()
            if real_server.proc.stdout is not None:
                real_server.proc.stdout.close()

        half = len(recorded) // 2
        self.assertEqual(len(recorded), half * 2)

        def run_with_replies(replies):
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
                return verify.verify(
                    BINARY, self.fx.root, "person:carol",
                    self.fx.peak_handoff, self.fx.peak_mapping,
                    today=check_today,
                )

        # Baseline replay succeeds.
        ok_rep = run_with_replies(recorded)
        self.assertEqual(ok_rep["status"], "verified")

        # 1. Skipped file reported on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        mutated[half][2][1]["vault"]["skipped"]["unreadable"] = 1
        self.assertEqual(run_with_replies(mutated)["status"], "unknown")

        # 2. Truncated read on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        for idx in range(half, len(mutated)):
            if mutated[idx][0] == "read" and mutated[idx][1].get("verbosity") == "detailed":
                mutated[idx][2][1]["truncated"] = True
                break
        self.assertEqual(run_with_replies(mutated)["status"], "unknown")

        # 3. Cut flag inside links reply on pass 2 -> unknown/incomplete.
        mutated = copy.deepcopy(recorded)
        for idx in range(half, len(mutated)):
            if mutated[idx][0] == "links":
                mutated[idx][2][1]["cut"] = True
                break
        self.assertEqual(run_with_replies(mutated)["status"], "unknown")

    def test_register_and_principal_mismatches(self):
        # 1. Handoff names a different principal than the connected root -> unknown/unavailable.
        other_org_handoff = copy.deepcopy(self.fx.peak_handoff)
        other_org_handoff["receiving"]["principal"] = "other-org"
        code, report, err = self.fx.run_verify(other_org_handoff, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"], report["coverage"]), ("", 2, "unknown", "incomplete"))

        # 2. Mapping names a different principal for a visible vault -> rejected/endpoint_mismatch.
        other_org_map = copy.deepcopy(self.fx.peak_mapping)
        other_org_map["aliases"][0]["receiving_project"]["principal"] = "other-org"
        other_org_map["destination"]["receiving_project"]["principal"] = "other-org"
        code, report, err = self.fx.run_verify(self.fx.peak_handoff, other_org_map)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertIn("endpoint_mismatch", report["reasons"])

        # 3. Wrong request_id in handoff vs scheduled [request] line -> rejected/register_mismatch.
        bad_req = copy.deepcopy(self.fx.peak_handoff)
        bad_req["request_id"] = "explore-different-request"
        code, report, err = self.fx.run_verify(bad_req, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])

        # 4. Wrong finding trigger (citing a non-matching finding line) -> rejected/register_mismatch.
        other_finding = self.fx.add_register_line(
            "team/peak", "Peak", "finding", "25 rename stale_hit", "2025-05-07"
        )
        self.fx.sync()
        bad_finding = copy.deepcopy(self.fx.peak_handoff)
        bad_finding["aliases"][0]["receiving_finding_ref"] = other_finding
        code, report, err = self.fx.run_verify(bad_finding, self.fx.peak_mapping)
        self.assertEqual((err, code, report["status"]), ("", 1, "rejected"))
        self.assertEqual(report["reasons"], ["register_mismatch"])

    def test_replay_script_cli_passes(self):
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(HERE / "replay.py"), "--binary", BINARY],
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
