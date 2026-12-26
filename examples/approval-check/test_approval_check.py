#!/usr/bin/env python3
"""Tests for examples/approval-check against the real portable Exograph binary."""

import hashlib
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
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "eval"))
import approval_check as ac  # noqa: E402
import mcp  # noqa: E402

BINARY = os.environ.get("EXOGRAPH_BINARY") or os.environ.get("EXOGRAPH") or "exograph"
VAULT = "team/ops"
CALLER = ["--as", "agent:reader", "--for", "person:omar"]


def sha256_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class ApprovalCheckTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.dict(os.environ, HOME=home.name, XDG_CONFIG_HOME=home.name))
        self.root = Path(home.name) / "root"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "harbor"\n'
            '[people.nora]\n'
            'teams = ["ops"]\n'
            '[people.omar]\n'
            'teams = ["ops"]\n'
            '[people.ada]\n'
            '[agents.reader]\n'
            'kind = "ai"\n'
            'owner = "person:omar"\n'
            '[agents.helper]\n'
            'kind = "ai"\n'
            'owner = "person:nora"\n'
            '[agents.sub]\n'
            'kind = "ai"\n'
            'owner = "team:ops"\n',
            encoding="utf-8",
        )
        self.vault = self.root / "vaults" / VAULT
        (self.vault / "sources").mkdir(parents=True)
        self.write_source(
            "sources/release-sync-2026-06-02.md",
            "---\n"
            "title: Release sync 2026-06-02\n"
            "type: meeting\n"
            "---\n"
            "# Release sync 2026-06-02\n\n"
            "m1 Omar: We finished staging verification.\n"
            "m2 Nora: Let us check rollback readiness.\n"
            "m3 Omar: Rollback runbook is updated.\n"
            "m4 Nora: CI passed yesterday, so I approve shipping v2 on June 15.\n",
        )
        self.decision = self.append(
            note="decisions/release.md",
            title="Release",
            category="decision",
            text="Ship v2 on June 15 with rollback runbook",
            date="2026-06-01",
            effective_from="2026-06-01",
            unsourced="architecture review 2026-06-01",
            caller=["--as", "person:nora"],
        )
        self.approval = self.append(
            note="reviews/release-approval.md",
            title="Release approval",
            category="endorsed",
            text=f"Approved for June 15 rollout [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )

    def write_source(self, rel_path, content):
        path = self.vault / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def append(self, *, note, category, text, caller, provenance="stated", title=None,
               expected_checksum=None, read_first=None, **obs_fields):
        server = mcp.Server(BINARY, str(self.root), caller)
        try:
            server.handshake("test-writer", "1")
            if read_first:
                for src_note in read_first:
                    ok_r, body_r, _ = server.call("read", {
                        "vault": VAULT, "note": src_note, "max_lines": 500,
                    })
                    self.assertTrue(ok_r, body_r)
            obs = {"category": category, "text": text, "provenance": provenance, **obs_fields}
            req = {"vault": VAULT, "note": note, "observations": [obs]}
            if expected_checksum is not None:
                req["expected_checksum"] = expected_checksum
            elif title is not None:
                req["title"] = title
            ok, body, _ = server.call("note_append", req)
            self.assertTrue(ok, body)
            return {
                "vault": VAULT,
                "note": body["note"],
                "checksum": body["checksum"],
                "line_id": body["written"][0]["line_id"],
                "line": body["written"][0]["line"],
            }
        finally:
            server.close()
            server.proc.stdout.close()

    def run_cli(self, *, decision=None, approval=None, expected_actor="person:nora",
                effective_date="2026-06-15", vault=VAULT, caller=None,
                approval_checksum=None, fmt="json", extra_args=()):
        dec = decision or self.decision
        app = approval or self.approval
        cmd = [
            sys.executable, str(HERE / "approval_check.py"),
            "--root", str(self.root),
            "--binary", BINARY,
            *(caller if caller is not None else CALLER),
            "--vault", vault,
            "--decision-note", dec["note"],
            "--decision-line-id", dec["line_id"],
            "--decision-checksum", dec["checksum"],
            "--approval-note", app["note"],
            "--approval-line-id", app["line_id"],
            "--expected-actor", expected_actor,
            "--effective-date", effective_date,
            "--format", fmt,
            *extra_args,
        ]
        if approval_checksum is not None:
            cmd.extend(["--approval-checksum", approval_checksum])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.stderr, "", proc.stderr)
        output = json.loads(proc.stdout) if fmt == "json" else proc.stdout
        return proc.returncode, output

    def snapshot_vault_bytes(self):
        return {
            str(p.relative_to(self.vault)): p.read_bytes()
            for p in sorted(self.vault.rglob("*"))
            if p.is_file()
        }

    # --- Authentic stated approval & read-only/rebuild invariants ---

    def test_authentic_stated_approval_and_rebuild_and_read_only(self):
        before = self.snapshot_vault_bytes()
        code, res = self.run_cli()
        self.assertEqual(code, 0, res)
        self.assertTrue(res["approved"])
        self.assertEqual(res["status"], "approved")
        self.assertFalse(res["grants_permission"])
        self.assertEqual(res["reasons"], [])
        self.assertTrue(res["decision"]["revision_matches"])
        self.assertTrue(res["approval"]["covers_decision_revision"])
        self.assertEqual(res["approval"]["authorship"]["actor"], "person:nora")
        self.assertIsNone(res["approval"]["authorship"]["acted_for"])
        self.assertFalse(res["approval"]["authorship"]["delegated"])
        self.assertEqual(res["approval"]["evidence"]["sources"][0]["classification"], "human")
        self.assertTrue(res["approval"]["evidence"]["sources"][0]["complete"])

        # Delete index and rebuild: identical result, zero vault mutations.
        shutil.rmtree(self.root / "index")
        code2, res2 = self.run_cli()
        self.assertEqual(code2, 0, res2)
        self.assertEqual(res2, res)
        self.assertEqual(self.snapshot_vault_bytes(), before)

        # Text rendering also succeeds and states no permissions are granted.
        code_t, text_out = self.run_cli(fmt="text")
        self.assertEqual(code_t, 0, text_out)
        self.assertIn("Status: approved", text_out)
        self.assertIn("grants no permissions", text_out)
        self.assertIn("person:nora", text_out)

    def test_authentic_unsourced_and_approval_category_and_inferred_decision(self):
        # Agent drafts an inferred decision; Nora endorses it directly via unsourced owner fiat.
        inferred_dec = self.append(
            note="decisions/cache.md",
            title="Cache",
            category="decision",
            text="Keep 30s TTL for order cache",
            provenance="inferred",
            sources=[{"title": "Release sync 2026-06-02", "at": "m1"}],
            date="2026-06-01",
            effective_from="2026-06-01",
            caller=["--as", "agent:helper", "--for", "person:nora"],
        )
        direct_approval = self.append(
            note="reviews/cache-approval.md",
            title="Cache approval",
            category="approval",
            text=f"Approve cache TTL [[Cache#^{inferred_dec['line_id']}]]",
            unsourced="direct owner sign-off 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(
            decision=inferred_dec,
            approval=direct_approval,
            approval_checksum=direct_approval["checksum"],
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "approved")
        self.assertEqual(res["decision"]["authorship"]["actor"], "agent:helper")
        self.assertEqual(res["decision"]["authorship"]["acted_for"], "person:nora")
        self.assertTrue(res["decision"]["authorship"]["delegated"])
        self.assertEqual(res["approval"]["authorship"]["actor"], "person:nora")
        self.assertIsNone(res["approval"]["authorship"]["acted_for"])
        self.assertEqual(res["approval"]["evidence"]["kind"], "unsourced")

    def test_authentic_human_source_past_line_2000(self):
        lines = [
            "---\n",
            "title: Long human sync\n",
            "type: meeting\n",
            "---\n",
            "# Long human sync\n\n",
        ]
        for i in range(1, 2060):
            lines.append(f"m{i} Omar: Review agenda item {i}.\n")
        lines.append("m2060 Nora: I approve shipping v2 on June 15.\n")
        self.write_source("sources/long-human-sync.md", "".join(lines))

        app = self.append(
            note="reviews/long-human.md",
            title="Long human approval",
            category="endorsed",
            text=f"Approved after full review [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Long human sync", "at": "m2060"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "approved")
        src = res["approval"]["evidence"]["sources"][0]
        self.assertGreater(src["lines_read"], 2000)
        self.assertTrue(src["complete"])
        self.assertEqual(src["classification"], "human")

    # --- Verification 1: CI marker beyond line 2000 (#918 finding 1 & 4) ---

    def test_ci_marker_beyond_line_2000_without_message_number(self):
        lines = [
            "---\n",
            "title: Release thread 2026-06-02\n",
            "type: chat\n",
            "---\n",
            "# Release thread 2026-06-02\n\n",
        ]
        for i in range(1, 2045):
            lines.append(f"m{i} Nora: Checking deployment detail {i}.\n")
        lines.append("m2045 github-actions[bot]: All 214 checks passed for release v2.\n")
        self.write_source("sources/release-thread-2026-06-02.md", "".join(lines))

        # Cited without @mN, just like #918 finding 1.
        app = self.append(
            note="reviews/ci-tail.md",
            title="CI tail approval",
            category="endorsed",
            text=f"Release looks green [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release thread 2026-06-02"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "automated_evidence")
        self.assertIn("automated_source_marker", res["reasons"])
        src = res["approval"]["evidence"]["sources"][0]
        self.assertGreater(src["lines_read"], 2000)
        self.assertGreater(src["automated_marker_line"], 2000)
        self.assertEqual(src["classification"], "automated")

    def test_ci_marker_beyond_line_2000_cited_by_message_number(self):
        lines = [
            "---\n",
            "title: Extended log 2026-06-02\n",
            "type: chat\n",
            "---\n",
            "# Extended log 2026-06-02\n\n",
        ]
        for i in range(1, 2050):
            lines.append(f"m{i} Omar: Note {i}.\n")
        lines.append("m2050 ci-bot: Pipeline passed.\n")
        self.write_source("sources/extended-log-2026-06-02.md", "".join(lines))

        app = self.append(
            note="reviews/ci-m2050.md",
            title="CI m2050",
            category="endorsed",
            text=f"Checks green [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Extended log 2026-06-02", "at": "m2050"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "automated_evidence")
        self.assertGreater(res["approval"]["evidence"]["sources"][0]["automated_marker_line"], 2000)

    def test_multiline_yaml_github_actions_and_test_category(self):
        # #918 finding 4: `type: GitHub` continued as `Actions` on the next line.
        self.write_source(
            "sources/gh-actions.md",
            "---\n"
            "title: Nightly build\n"
            "type: GitHub\n"
            "  Actions\n"
            "---\n"
            "# Nightly build\n\n"
            "m1 Nora: Job finished cleanly.\n",
        )
        app = self.append(
            note="reviews/gh-approval.md",
            title="GH approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Nightly build", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "automated_evidence")
        self.assertIn("automated_source_metadata", res["reasons"])

        # Automated category [test] offered as approval.
        test_line = self.append(
            note="reviews/test-result.md",
            title="Test result",
            category="test",
            text=f"All 214 checks passed [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            caller=["--as", "person:nora"],
        )
        code2, res2 = self.run_cli(approval=test_line)
        self.assertEqual(code2, 1, res2)
        self.assertEqual(res2["status"], "automated_evidence")
        self.assertIn("automated_category", res2["reasons"])

    # --- Verification 2: Endorsement of another revision ---

    def test_endorsement_of_another_revision_and_checksum_mismatch(self):
        # Decision rev 2 supersedes rev 1.
        rev2 = self.append(
            note="decisions/release-v2.md",
            title="Release v2",
            category="supersedes",
            text=f"Ship v2 on June 22 instead [[Release#^{self.decision['line_id']}]]",
            unsourced="schedule change 2026-06-05",
            date="2026-06-05",
            effective_from="2026-06-05",
            caller=["--as", "person:nora"],
        )
        # Nora's original endorsement covers rev 1, NOT rev 2!
        code, res = self.run_cli(decision=rev2, approval=self.approval)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "wrong_revision")
        self.assertIn("endorsement_covers_other_revision", res["reasons"])
        self.assertFalse(res["approval"]["covers_decision_revision"])

        # Checking rev 1 on 2026-06-15 also fails because rev 1 was superseded on 2026-06-05!
        code_sup, res_sup = self.run_cli(decision=self.decision, effective_date="2026-06-15")
        self.assertEqual(code_sup, 1, res_sup)
        self.assertEqual(res_sup["status"], "wrong_revision")
        self.assertIn("decision_superseded", res_sup["reasons"])

        # Decision note modified (checksum mismatch).
        with (self.vault / "decisions/release-v2.md").open("a", encoding="utf-8") as f:
            f.write("\nExtra note text\n")
        code_cs, res_cs = self.run_cli(decision=rev2, approval=self.approval)
        self.assertEqual(code_cs, 1, res_cs)
        self.assertEqual(res_cs["status"], "wrong_revision")
        self.assertIn("decision_revision_mismatch", res_cs["reasons"])
        self.assertFalse(res_cs["decision"]["revision_matches"])

    # --- Verification 3: Agent for a person ("who acted for whom") ---

    def test_agent_for_person_rejected_and_identified(self):
        agent_app = self.append(
            note="reviews/agent-approval.md",
            title="Agent approval",
            category="endorsed",
            text=f"Approved on Nora's behalf [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "agent:helper", "--for", "person:nora"],
        )
        code, res = self.run_cli(approval=agent_app, expected_actor="person:nora")
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "delegated_actor")
        self.assertIn("delegated_actor", res["reasons"])
        auth = res["approval"]["authorship"]
        self.assertEqual(auth["actor"], "agent:helper")
        self.assertEqual(auth["acted_for"], "person:nora")
        self.assertEqual(auth["chain"], ["person:nora", "agent:helper"])
        self.assertEqual(auth["owners"], {"agent:helper": "person:nora"})
        self.assertTrue(auth["delegated"])
        self.assertEqual(auth["kind"], "ai")

    def test_wrong_human_actor_and_implicit_author(self):
        omar_app = self.append(
            note="reviews/omar-approval.md",
            title="Omar approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:omar"],
        )
        code, res = self.run_cli(approval=omar_app, expected_actor="person:nora")
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "not_approved")
        self.assertIn("actor_mismatch", res["reasons"])

        # Hand-written note with implicit author (no author record id in stamp).
        raw_line = (
            f"- [endorsed] @effective[2026-06-02,2026-07-01) Approved "
            f"[[Release#^{self.decision['line_id']}]] #stated (by:nora 2026-06-02) "
            f"(unsourced - owner fiat, review) (2026-06-02)"
        )
        implicit_path = self.vault / "reviews/implicit.md"
        implicit_path.write_text(
            "---\ntitle: Implicit\ntype: note\n---\n# Implicit\n\n## Observations\n\n"
            + raw_line + "\n",
            encoding="utf-8",
        )
        implicit_app = {
            "note": "reviews/implicit.md",
            "line_id": ac.compute_line_id(raw_line),
            "checksum": sha256_bytes(implicit_path.read_bytes()),
        }
        code_imp, res_imp = self.run_cli(approval=implicit_app)
        self.assertEqual(code_imp, 1, res_imp)
        self.assertEqual(res_imp["status"], "not_approved")
        self.assertIn("implicit_author", res_imp["reasons"])

    # --- Verification 4: Inferred endorsement (#977 finding 2) ---

    def test_inferred_and_hunch_and_duplicate_provenance_endorsement(self):
        inferred_app = self.append(
            note="reviews/inferred.md",
            title="Inferred endorsement",
            category="endorsed",
            text=f"Sounds approved [[Release#^{self.decision['line_id']}]]",
            provenance="inferred",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=inferred_app)
        self.assertEqual(code, 1, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "inferred_approval")
        self.assertIn("inferred_approval", res["reasons"])

        hunch_app = self.append(
            note="reviews/hunch.md",
            title="Hunch endorsement",
            category="endorsed",
            text=f"Probably approved [[Release#^{self.decision['line_id']}]]",
            provenance="hunch",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code_h, res_h = self.run_cli(approval=hunch_app)
        self.assertEqual(code_h, 1, res_h)
        self.assertEqual(res_h["status"], "inferred_approval")
        self.assertIn("hunch_approval", res_h["reasons"])

        # Hand-edited line with both #inferred and #stated.
        app_path = self.vault / self.approval["note"]
        edited = app_path.read_text(encoding="utf-8").replace("#stated", "#inferred #stated")
        app_path.write_text(edited, encoding="utf-8")
        edited_line = next(ln for ln in edited.splitlines() if ln.startswith("- [endorsed]"))
        dup_app = {
            "note": self.approval["note"],
            "line_id": ac.compute_line_id(edited_line),
            "checksum": sha256_bytes(app_path.read_bytes()),
        }
        code_d, res_d = self.run_cli(approval=dup_app)
        self.assertEqual(code_d, 1, res_d)
        self.assertEqual(res_d["status"], "inferred_approval")
        self.assertIn("duplicate_provenance_token", res_d["reasons"])

    # --- Expired, upcoming, superseded, and rejected endorsements ---

    def test_expired_upcoming_superseded_and_rejected_endorsement(self):
        # Valid [2026-06-02, 2026-07-01): 2026-06-30 passes, 2026-07-01 expires, 2026-06-01 upcoming.
        code_ok, res_ok = self.run_cli(effective_date="2026-06-30")
        self.assertEqual(code_ok, 0, res_ok)

        code_exp, res_exp = self.run_cli(effective_date="2026-07-01")
        self.assertEqual(code_exp, 1, res_exp)
        self.assertEqual(res_exp["status"], "expired_endorsement")
        self.assertIn("expired_endorsement", res_exp["reasons"])

        code_early, res_early = self.run_cli(effective_date="2026-06-01")
        self.assertEqual(code_early, 1, res_early)
        self.assertEqual(res_early["status"], "not_approved")
        self.assertIn("approval_not_yet_effective", res_early["reasons"])

        # Explicit rejection statement.
        rej = self.append(
            note="reviews/reject.md",
            title="Reject",
            category="approval",
            text=f"Reject release v2 [[Release#^{self.decision['line_id']}]]",
            unsourced="review 2026-06-02",
            date="2026-06-02",
            effective_from="2026-06-02",
            caller=["--as", "person:nora"],
        )
        code_rej, res_rej = self.run_cli(approval=rej)
        self.assertEqual(code_rej, 1, res_rej)
        self.assertEqual(res_rej["status"], "rejected")
        self.assertIn("rejection_statement", res_rej["reasons"])

        # Superseding the approval revokes it from 2026-06-10 onward.
        self.append(
            note="reviews/revoke.md",
            title="Revoke",
            category="supersedes",
            text=f"Hold June 15 release [[Release approval#^{self.approval['line_id']}]]",
            unsourced="incident review 2026-06-10",
            date="2026-06-10",
            effective_from="2026-06-10",
            caller=["--as", "person:nora"],
        )
        code_rev, res_rev = self.run_cli(effective_date="2026-06-15")
        self.assertEqual(code_rev, 1, res_rev)
        self.assertEqual(res_rev["status"], "expired_endorsement")
        self.assertIn("approval_superseded", res_rev["reasons"])

    # --- Missing pointer & unresolved pointer ---

    def test_missing_and_unresolved_pointer(self):
        no_ptr = self.append(
            note="reviews/no-pointer.md",
            title="No pointer",
            category="endorsed",
            text="Approved release v2",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code, res = self.run_cli(approval=no_ptr)
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "missing_pointer")
        self.assertIn("missing_pointer", res["reasons"])

        bad_ptr = self.append(
            note="reviews/bad-pointer.md",
            title="Bad pointer",
            category="endorsed",
            text="Approved [[Release#^000000000000]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code2, res2 = self.run_cli(approval=bad_ptr)
        self.assertEqual(code2, 1, res2)
        self.assertEqual(res2["status"], "missing_pointer")
        self.assertIn("unresolved_pointer", res2["reasons"])

        # Self-reference (decision line offered as its own approval).
        code3, res3 = self.run_cli(approval=self.decision)
        self.assertEqual(code3, 1, res3)
        self.assertEqual(res3["status"], "missing_pointer")
        self.assertIn("self_reference", res3["reasons"])

    # --- Truncation & unknown source coverage ---

    def test_truncation_and_unknown_source_coverage(self):
        # 1. Source exceeds max_read_pages -> refused as unknown_source_coverage (exit 2).
        lines = ["---\ntitle: Huge sync\ntype: meeting\n---\n# Huge sync\n\n"]
        for i in range(1, 2100):
            lines.append(f"m{i} Nora: Line {i}.\n")
        self.write_source("sources/huge-sync.md", "".join(lines))
        huge_app = self.append(
            note="reviews/huge.md",
            title="Huge approval",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Huge sync", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            res, code = ac.check_approval(
                client,
                vault=VAULT,
                decision_note=self.decision["note"],
                decision_line_id=self.decision["line_id"],
                decision_checksum=self.decision["checksum"],
                approval_note=huge_app["note"],
                approval_line_id=huge_app["line_id"],
                expected_actor="person:nora",
                effective_date="2026-06-15",
                caller_chain=["person:omar", "agent:reader"],
                max_read_pages=2,
            )
            self.assertEqual(code, 2, res)
            self.assertFalse(res["approved"])
            self.assertEqual(res["status"], "unknown_source_coverage")
            self.assertIn("source_truncated", res["reasons"])

        # 2. Cut flag inside source response -> refused as unknown_source_coverage (exit 2).
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            real_call = client.call

            def cut_source(tool, args):
                ok, body = real_call(tool, args)
                if tool == "read" and args.get("note") == "sources/release-sync-2026-06-02.md":
                    body = dict(body, cut=True)
                return ok, body

            with patch.object(client, "call", side_effect=cut_source):
                res_cut, code_cut = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=self.approval["line_id"],
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code_cut, 2, res_cut)
            self.assertFalse(res_cut["approved"])
            self.assertEqual(res_cut["status"], "unknown_source_coverage")
            self.assertIn("source_truncated", res_cut["reasons"])

        # 3. Missing cited message number @m999 -> unknown_source_coverage (exit 2).
        missing_msg = self.append(
            note="reviews/missing-msg.md",
            title="Missing msg",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m999"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code_m, res_m = self.run_cli(approval=missing_msg)
        self.assertEqual(code_m, 2, res_m)
        self.assertEqual(res_m["status"], "unknown_source_coverage")
        self.assertIn("cited_message_missing", res_m["reasons"])

        # 4. Source deleted after approval -> unresolved_source (exit 2).
        (self.vault / "sources/release-sync-2026-06-02.md").unlink()
        code_u, res_u = self.run_cli()
        self.assertEqual(code_u, 2, res_u)
        self.assertEqual(res_u["status"], "unknown_source_coverage")
        self.assertIn("unresolved_source", res_u["reasons"])

    def test_cited_source_changed_since_write(self):
        # Writer reads the source in the writing session so served evidence records its checksum.
        app = self.append(
            note="reviews/served-check.md",
            title="Served check",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
            read_first=["sources/release-sync-2026-06-02.md"],
        )
        self.assertEqual(self.run_cli(approval=app)[0], 0)
        # Mutate the source afterwards: served checksum now disagrees with current source.
        src_path = self.vault / "sources/release-sync-2026-06-02.md"
        src_path.write_text(src_path.read_text(encoding="utf-8") + "m5 Omar: Added later.\n",
                            encoding="utf-8")
        code, res = self.run_cli(approval=app)
        self.assertEqual(code, 2, res)
        self.assertFalse(res["approved"])
        self.assertEqual(res["status"], "unknown_source_coverage")
        self.assertIn("cited_source_changed_since_write", res["reasons"])

    # --- Access boundaries & missing data vs negative result ---

    def test_access_boundaries_hidden_matches_absent(self):
        # person:ada is not in team/ops.
        code_hidden, res_hidden = self.run_cli(vault="team/ops", caller=["--as", "person:ada"])
        code_absent, res_absent = self.run_cli(vault="team/absent", caller=["--as", "person:ada"])
        self.assertEqual(code_hidden, 2, res_hidden)
        self.assertEqual(code_absent, 2, res_absent)
        self.assertEqual(res_hidden["status"], "missing_data")
        self.assertEqual(res_hidden["reasons"], ["vault_unavailable"])
        self.assertNotIn("decision", res_hidden)
        self.assertNotIn("approval", res_hidden)
        # Compare ignoring the caller's own `--vault` argument echoed in scope.
        res_hidden_norm = {**res_hidden, "scope": {**res_hidden["scope"], "vault": "X"}}
        res_absent_norm = {**res_absent, "scope": {**res_absent["scope"], "vault": "X"}}
        self.assertEqual(res_hidden_norm, res_absent_norm)

        # Revoking omar's team/ops access yields the exact same missing_data result.
        cfg = self.root / "exograph.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace('[people.omar]\nteams = ["ops"]',
                                                               '[people.omar]'),
                       encoding="utf-8")
        code_revoked, res_revoked = self.run_cli()
        self.assertEqual(code_revoked, 2, res_revoked)
        self.assertEqual(res_revoked["status"], "missing_data")
        self.assertEqual(res_revoked["reasons"], ["vault_unavailable"])

    def test_missing_data_distinct_from_negative_and_invalid_input(self):
        # Missing note in readable vault -> missing_data (exit 2).
        missing_dec = dict(self.decision, note="decisions/nonexistent.md")
        code_m, res_m = self.run_cli(decision=missing_dec)
        self.assertEqual(code_m, 2, res_m)
        self.assertEqual(res_m["status"], "missing_data")
        self.assertIn("decision_note_missing", res_m["reasons"])

        # Missing line_id in matching revision -> missing_data (exit 2).
        missing_line = dict(self.approval, line_id="ffffffffffff")
        code_l, res_l = self.run_cli(approval=missing_line)
        self.assertEqual(code_l, 2, res_l)
        self.assertEqual(res_l["status"], "missing_data")
        self.assertIn("approval_line_missing", res_l["reasons"])

        # Invalid expected actor (agent instead of person) -> invalid_input (exit 2).
        code_bad, res_bad = self.run_cli(expected_actor="agent:helper")
        self.assertEqual(code_bad, 2, res_bad)
        self.assertEqual(res_bad["status"], "invalid_input")

        # Invalid note path (sources/ as decision note, path traversal) -> invalid_input (exit 2).
        code_src, res_src = self.run_cli(decision=dict(self.decision, note="sources/release-sync-2026-06-02.md"))
        self.assertEqual(code_src, 2, res_src)
        self.assertEqual(res_src["status"], "invalid_input")

        code_trav, res_trav = self.run_cli(decision=dict(self.decision, note="../escape.md"))
        self.assertEqual(code_trav, 2, res_trav)
        self.assertEqual(res_trav["status"], "invalid_input")

    # --- Read-only guard & snapshot mutation detection ---

    def test_read_only_guard_and_mid_check_mutation(self):
        with ac.connect(BINARY, self.root, ["person:omar", "agent:reader"]) as client:
            with self.assertRaises(RuntimeError):
                client.call("note_append", {"vault": VAULT, "note": "x.md", "observations": []})

            # Simulate a superseding correction landing in another note mid-check.
            real_call = client.call
            injected = {"done": False}

            def mutate_mid_check(tool, args):
                ok, body = real_call(tool, args)
                if (tool == "read" and args.get("note") == "sources/release-sync-2026-06-02.md"
                        and not injected["done"]):
                    injected["done"] = True
                    self.append(
                        note="reviews/mid-race.md",
                        title="Mid race",
                        category="supersedes",
                        text=f"Revoke [[Release approval#^{self.approval['line_id']}]]",
                        unsourced="emergency hold",
                        date="2026-06-15",
                        effective_from="2026-06-15",
                        caller=["--as", "person:nora"],
                    )
                return ok, body

            with patch.object(client, "call", side_effect=mutate_mid_check):
                res, code = ac.check_approval(
                    client,
                    vault=VAULT,
                    decision_note=self.decision["note"],
                    decision_line_id=self.decision["line_id"],
                    decision_checksum=self.decision["checksum"],
                    approval_note=self.approval["note"],
                    approval_line_id=self.approval["line_id"],
                    expected_actor="person:nora",
                    effective_date="2026-06-15",
                    caller_chain=["person:omar", "agent:reader"],
                )
            self.assertEqual(code, 2, res)
            self.assertFalse(res["approved"])
            self.assertEqual(res["status"], "unknown_source_coverage")
            self.assertIn("snapshot_changed", res["reasons"])

    def test_contradicted_approval_and_multihop_agent_and_duplicate_lines(self):
        # 1. Human stated contradiction targeting the approval blocks it as `rejected`.
        self.append(
            note="reviews/objection.md",
            title="Objection",
            category="contradiction",
            text=f"Rollback drill failed [[Release approval#^{self.approval['line_id']}]]",
            unsourced="ops review 2026-06-03",
            date="2026-06-03",
            effective_from="2026-06-03",
            caller=["--as", "person:omar"],
        )
        code, res = self.run_cli()
        self.assertEqual(code, 1, res)
        self.assertEqual(res["status"], "rejected")
        self.assertIn("approval_contradicted", res["reasons"])

        # 2. Multi-hop agent chain identifies both actor and principal acted for.
        hop_app = self.append(
            note="reviews/multihop.md",
            title="Multihop",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Release sync 2026-06-02", "at": "m4"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "agent:sub", "--for", "person:nora", "--for", "agent:helper"],
        )
        code_h, res_h = self.run_cli(approval=hop_app)
        self.assertEqual(code_h, 1, res_h)
        self.assertEqual(res_h["status"], "delegated_actor")
        auth = res_h["approval"]["authorship"]
        self.assertEqual(auth["actor"], "agent:sub")
        self.assertEqual(auth["acted_for"], "person:nora")
        self.assertEqual(auth["chain"], ["person:nora", "agent:helper", "agent:sub"])

        # 3. Document-level CI trailer beyond line 2000 caught even when citing @m1.
        lines = ["---\ntitle: Trailer check\ntype: document\n---\n# Trailer check\n\n"]
        lines.append("m1 Abbot: Looks ready to ship.\n")
        for i in range(2, 2045):
            lines.append(f"m{i} Cindi: Checked item {i}.\n")
        lines.append("Workflow run: release-check.yml\n")
        self.write_source("sources/trailer-check.md", "".join(lines))
        trailer_app = self.append(
            note="reviews/trailer.md",
            title="Trailer",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Trailer check", "at": "m1"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code_t, res_t = self.run_cli(approval=trailer_app)
        self.assertEqual(code_t, 1, res_t)
        self.assertEqual(res_t["status"], "automated_evidence")
        self.assertGreater(res_t["approval"]["evidence"]["sources"][0]["automated_marker_line"], 2000)

        # 4. Human speakers named Abbot and Cindi are not falsely flagged as bots/CI.
        self.write_source(
            "sources/human-names.md",
            "---\ntitle: Human names\ntype: meeting\n---\n# Human names\n\n"
            "m1 Abbot: Ready from my side.\n"
            "m2 Cindi: I confirm the rollout plan.\n",
        )
        names_app = self.append(
            note="reviews/names.md",
            title="Names",
            category="endorsed",
            text=f"Approved [[Release#^{self.decision['line_id']}]]",
            sources=[{"title": "Human names", "at": "m2"}],
            date="2026-06-02",
            effective_from="2026-06-02",
            effective_to="2026-07-01",
            caller=["--as", "person:nora"],
        )
        code_n, res_n = self.run_cli(approval=names_app)
        self.assertEqual(code_n, 0, res_n)
        self.assertEqual(res_n["status"], "approved")

        # 5. Duplicate identical decision lines sharing a line_id -> unknown_source_coverage (exit 2).
        dec_path = self.vault / self.decision["note"]
        dec_text = dec_path.read_text(encoding="utf-8")
        obs_line = next(ln for ln in dec_text.splitlines() if ln.startswith("- [decision]"))
        dec_path.write_text(dec_text + obs_line + "\n", encoding="utf-8")
        dup_dec = dict(self.decision, checksum=sha256_bytes(dec_path.read_bytes()))
        code_dup, res_dup = self.run_cli(decision=dup_dec, approval=names_app)
        self.assertEqual(code_dup, 2, res_dup)
        self.assertEqual(res_dup["status"], "unknown_source_coverage")
        self.assertIn("ambiguous_decision_line_id", res_dup["reasons"])


if __name__ == "__main__":
    unittest.main()
