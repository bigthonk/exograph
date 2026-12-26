"""Two-root offline correction exchange replay tests in isolated temporary homes.

Uses public synthetic fixtures, two disposable schema-2 Exograph roots, real
`exograph` MCP stdio sessions, no network, and no model calls.
"""

import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "eval"))
sys.path.insert(0, str(HERE))
import exchange  # noqa: E402
import mcp  # noqa: E402

BINARY = os.environ.get("EXOGRAPH_BINARY", os.environ.get("EXOGRAPH", "exograph"))
ORIGIN_ID = "origin:9f4c2a7e1b8d3056"
UNKNOWN_ORIGIN_ID = "origin:0011223344556677"
STABLE_REF = "cedar-thermal-2026"


def append_obs(root, caller, vault, note, obs, *, title=None, expected_checksum=None):
    """Write a fixture observation through the real MCP server (setup only)."""
    server = mcp.Server(BINARY, str(root), list(caller))
    try:
        server.handshake("correction-exchange-fixture", "1")
        args = {"vault": vault, "note": note, "observations": [obs]}
        if title is not None:
            args["title"] = title
        if expected_checksum is not None:
            args["expected_checksum"] = expected_checksum
        ok, body, _ = server.call("note_append", args)
        if not ok:
            raise AssertionError(f"fixture note_append failed: {body}")
        return body["written"][0]["line_id"], body["checksum"]
    finally:
        server.close()
        if server.proc.stdout:
            server.proc.stdout.close()


def vault_snapshot(root):
    vaults_dir = Path(root) / "vaults"
    if not vaults_dir.exists():
        return {}
    return {
        str(p.relative_to(vaults_dir)): p.read_bytes()
        for p in sorted(vaults_dir.rglob("*"))
        if p.is_file()
    }


class CorrectionExchangeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home),
            "EXOGRAPH_BINARY": str(BINARY),
        }
        # Apply isolated HOME and XDG_CONFIG_HOME before any fixture MCP server starts.
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=str(self.home),
                XDG_CONFIG_HOME=str(self.home),
                EXOGRAPH_BINARY=str(BINARY),
            )
        )
        self.assertEqual(os.environ["HOME"], str(self.home))
        self.assertEqual(os.environ["XDG_CONFIG_HOME"], str(self.home))

        # ---- Origin root (Cedar Lab) ----
        self.origin = self.home / "origin-cedar"
        self.origin.mkdir()
        (self.origin / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "cedar-lab"\n'
            '[people.clara]\n'
            'teams = ["pub"]\n'
            '[people.ben]\n'
            'teams = ["pub"]\n'
            '[people.outsider]\n'
            '[agents.helper]\n'
            'kind = "ai"\n'
            'owner = "person:clara"\n',
            encoding="utf-8",
        )
        origin_sources = self.origin / "vaults/team/pub/sources"
        origin_sources.mkdir(parents=True)
        (origin_sources / "audit.md").write_text(
            "# Calibration Audit\n\n"
            "m1 Drift observed above 35 C in batch four.\n"
            "m2 Secondary test lowered upper bound to 30 C.\n",
            encoding="utf-8",
        )
        self.l1_id, self.origin_cs = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "result",
                "text": "Safe thermal threshold is 50 C",
                "provenance": "stated",
                "effective_from": "2026-01-15",
                "date": "2026-01-15",
                "unsourced": "initial release",
            },
            title="Public Results",
        )
        self.l1_ref = f"team/pub:public/results.md#^{self.l1_id}"

        # ---- Recipient root (Kestrel Ops) ----
        self.recipient = self.home / "recipient-kestrel"
        self.recipient.mkdir()
        (self.recipient / "exograph.toml").write_text(
            'schema = 2\n'
            'organisation = "kestrel-ops"\n'
            '[people.dana]\n'
            'teams = ["ops"]\n'
            '[people.eli]\n'
            'teams = ["ops"]\n',
            encoding="utf-8",
        )
        self.r1_id, self.r1_cs = append_obs(
            self.recipient,
            ["--as", "person:dana"],
            "team/ops",
            "external/cedar.md",
            {
                "category": "decision",
                "text": "Adopt external thermal threshold 50 C for batch planning",
                "provenance": "stated",
                "effective_from": "2026-01-20",
                "date": "2026-01-20",
                "unsourced": "adoption review",
            },
            title="Cedar Threshold",
        )
        self.d1_id, _ = append_obs(
            self.recipient,
            ["--as", "person:dana"],
            "team/ops",
            "decisions/kiln.md",
            {
                "category": "decision",
                "text": f"Set kiln ceiling to 45 C under [[Cedar Threshold#^{self.r1_id}]]",
                "provenance": "stated",
                "effective_from": "2026-01-21",
                "date": "2026-01-21",
                "unsourced": "operations meeting",
            },
            title="Kiln Ceiling",
        )
        self.d2_id, _ = append_obs(
            self.recipient,
            ["--as", "person:eli"],
            "team/ops",
            "decisions/schedule.md",
            {
                "category": "decision",
                "text": f"Run Tuesday batch under [[Kiln Ceiling#^{self.d1_id}]]",
                "provenance": "stated",
                "effective_from": "2026-01-22",
                "date": "2026-01-22",
                "unsourced": "shift plan",
            },
            title="Batch Schedule",
        )
        # Hidden local decision in Dana's private vault (inaccessible to Eli and unknown to Cedar Lab).
        self.h1_id, _ = append_obs(
            self.recipient,
            ["--as", "person:dana"],
            "person/dana",
            "private/expansion.md",
            {
                "category": "decision",
                "text": "Approve secret site-B bid assuming 50 C thermal headroom",
                "provenance": "stated",
                "effective_from": "2026-01-25",
                "date": "2026-01-25",
                "unsourced": "private investment review",
            },
            title="Site-B Expansion",
        )
        self.r1_ref = f"team/ops:external/cedar.md#^{self.r1_id}"
        self.d1_ref = f"team/ops:decisions/kiln.md#^{self.d1_id}"
        self.d2_ref = f"team/ops:decisions/schedule.md#^{self.d2_id}"
        self.h1_ref = f"person/dana:private/expansion.md#^{self.h1_id}"

        self.sync(self.origin)
        self.sync(self.recipient)

        # Export baseline descriptor from origin and write explicit recipient mapping.
        self.base_ref = self.run_cli(
            "describe-ref",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", self.l1_ref,
        )
        self.mappings_path = self.home / "mappings.json"
        self.state_path = self.home / "recipient-state.json"
        self.write_mappings(
            [
                {
                    "origin_id": ORIGIN_ID,
                    "stable_ref": STABLE_REF,
                    "baseline_revision": self.base_ref["revision"],
                    "baseline_sequence": self.base_ref["sequence"],
                    "local_refs": [self.r1_ref, self.h1_ref],
                }
            ]
        )

    def sync(self, root):
        subprocess.run(
            [BINARY, "sync", "--root", str(root), "--no-fetch"],
            env=self.env,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def write_mappings(self, entries, path=None):
        target = Path(path) if path else self.mappings_path
        target.write_text(
            json.dumps({"schema": exchange.MAPPINGS_SCHEMA, "mappings": entries}, indent=2),
            encoding="utf-8",
        )
        return target

    def run_cli(self, *args, code=0, binary=BINARY, extra_env=None):
        cmd = [sys.executable, str(HERE / "exchange.py"), *args]
        if "--binary" not in args:
            cmd.extend(["--binary", str(binary)])
        env = dict(self.env, **(extra_env or {}))
        proc = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def add_correction_l2(self, *, endorse=True):
        l2_id, cs = append_obs(
            self.origin,
            ["--as", "agent:helper", "--for", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "supersedes",
                "text": f"Safe thermal threshold is 35 C [[Public Results#^{self.l1_id}]]",
                "provenance": "stated",
                "effective_from": "2026-02-20",
                "date": "2026-02-20",
                "sources": [{"title": "Calibration Audit", "at": "m1"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.origin_cs = cs
        if endorse:
            _, cs = append_obs(
                self.origin,
                ["--as", "person:ben"],
                "team/pub",
                "public/results.md",
                {
                    "category": "endorsed",
                    "text": f"Verified calibration logs [[Public Results#^{l2_id}]]",
                    "provenance": "stated",
                    "date": "2026-02-21",
                    "unsourced": "peer review",
                },
                expected_checksum=self.origin_cs,
            )
            self.origin_cs = cs
        self.sync(self.origin)
        return l2_id, f"team/pub:public/results.md#^{l2_id}"

    def add_correction_l3(self, l2_id):
        l3_id, cs = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "supersedes",
                "text": f"Safe thermal threshold is 30 C [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "effective_from": "2026-03-05",
                "date": "2026-03-05",
                "sources": [{"title": "Calibration Audit", "at": "m2"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.origin_cs = cs
        self.sync(self.origin)
        return l3_id, f"team/pub:public/results.md#^{l3_id}"

    def emit_notice(self, line_ref, explanation, out_path, *, actor="person:clara", salt_file=None):
        extra = ["--salt-file", str(salt_file)] if salt_file else []
        preview = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", actor,
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", line_ref,
            "--explanation", explanation,
            *extra,
        )
        self.assertEqual(preview["status"], "preview")
        self.assertIn("withheld_structured_fields", preview)
        self.assertIn("operator_review_required", preview)
        self.assertFalse(Path(out_path).exists())
        written = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", actor,
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", line_ref,
            "--explanation", explanation,
            "--out", str(out_path),
            "--confirm", preview["confirmation"],
            *extra,
        )
        self.assertEqual(written["status"], "written")
        self.assertEqual(Path(out_path).stat().st_mode & 0o777, 0o600)
        return preview, json.loads(Path(out_path).read_text(encoding="utf-8"))

    def test_two_root_offline_exchange_with_hidden_local_decision(self):
        # Unreviewed AI correction cannot be emitted.
        l2_id, l2_ref = self.add_correction_l2(endorse=False)
        unreviewed = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered from 50 C to 35 C after audit.",
            code=1,
        )
        self.assertEqual(unreviewed, {"status": "ineligible", "reason": "unreviewed"})

        # Human endorsement makes the correction eligible.
        _, self.origin_cs = append_obs(
            self.origin,
            ["--as", "person:ben"],
            "team/pub",
            "public/results.md",
            {
                "category": "endorsed",
                "text": f"Reviewed calibration logs [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "date": "2026-02-21",
                "unsourced": "peer review",
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)

        origin_before = vault_snapshot(self.origin)
        notice_path = self.home / "notice-2.json"
        preview_pub, notice = self.emit_notice(
            l2_ref,
            "Thermal limit lowered from 50 C to 35 C after laboratory review.",
            notice_path,
        )
        self.assertEqual(vault_snapshot(self.origin), origin_before)
        self.assertEqual(notice["origin_id"], ORIGIN_ID)
        self.assertEqual(notice["stable_ref"], STABLE_REF)
        self.assertEqual(notice["sequence"], 2)
        self.assertEqual(notice["superseded_sequence"], 1)
        self.assertEqual(notice["superseded_revision"], self.base_ref["revision"])
        self.assertEqual(notice["effective_date"], "2026-02-20")
        self.assertEqual(notice["review"]["basis"], "human-endorsed")
        self.assertIn("author_and_reviewer_identities", preview_pub["withheld_structured_fields"])

        # Notice contains no origin internal paths, org names, actors, line_ids, or recipient data.
        raw_notice_text = notice_path.read_text(encoding="utf-8")
        for forbidden in (
            "cedar-lab", "team/pub", "public/results.md", "clara", "ben", "helper",
            self.l1_id, l2_id, "kestrel", "site-B", "kiln", "dana", "eli", str(self.origin),
        ):
            self.assertNotIn(forbidden, raw_notice_text)

        # Delete the entire origin root before recipient runs: proves offline execution.
        shutil.rmtree(self.origin)
        self.assertFalse(self.origin.exists())

        # Block Python socket creation in the recipient subprocess via sitecustomize.py.
        no_net_dir = self.home / "no_net_py"
        no_net_dir.mkdir()
        (no_net_dir / "sitecustomize.py").write_text(
            "import socket\n"
            "def _blocked(*args, **kwargs):\n"
            "    raise RuntimeError('outbound sockets are disabled')\n"
            "socket.socket = _blocked\n"
            "socket.create_connection = _blocked\n",
            encoding="utf-8",
        )

        recipient_before = vault_snapshot(self.recipient)
        prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            "--state", str(self.state_path),
            extra_env={"PYTHONPATH": str(no_net_dir)},
        )
        self.assertEqual(prev["status"], "ok")
        self.assertEqual(prev["delivery"], "applicable")
        self.assertTrue(prev["complete"])
        self.assertTrue(prev["local_refs_checked"])
        self.assertEqual(prev["authority"], "advisory_only")
        self.assertIs(prev["remote_authority_claimed"], False)
        self.assertEqual(prev["vault_writes"], 0)
        self.assertFalse(self.state_path.exists())
        self.assertEqual(vault_snapshot(self.recipient), recipient_before)

        # When strace is installed, verify zero AF_INET/AF_INET6 connect() syscalls across
        # the recipient Python process and its descendant exograph subprocesses.
        if shutil.which("strace"):
            trace_file = self.home / "connect.trace"
            traced = subprocess.run(
                [
                    "strace", "-f", "-e", "trace=connect", "-o", str(trace_file),
                    sys.executable, str(HERE / "exchange.py"),
                    "preview",
                    "--binary", str(BINARY),
                    "--root", str(self.recipient),
                    "--as", "person:dana",
                    "--mappings", str(self.mappings_path),
                    "--notice", str(notice_path),
                    "--state", str(self.state_path),
                ],
                text=True,
                capture_output=True,
                env=self.env,
                timeout=30,
                check=True,
            )
            self.assertEqual(json.loads(traced.stdout), prev)
            trace_text = trace_file.read_text(encoding="utf-8")
            self.assertNotIn("AF_INET", trace_text)
            self.assertNotIn("AF_INET6", trace_text)

        by_ref = {item["ref"]: item for item in prev["affected_refs"]}
        self.assertEqual(set(by_ref), {self.r1_ref, self.h1_ref})
        self.assertEqual(by_ref[self.r1_ref]["status"], "ok")
        dep_refs = [dep["ref"] for dep in by_ref[self.r1_ref]["dependents"]]
        self.assertEqual(dep_refs, [self.d1_ref, self.d2_ref])
        self.assertEqual(by_ref[self.r1_ref]["dependents"][0]["depth"], 1)
        self.assertEqual(by_ref[self.r1_ref]["dependents"][1]["depth"], 2)
        self.assertEqual(by_ref[self.r1_ref]["dependents"][1]["via"], self.d1_ref)

        # Hidden local decision is surfaced to Dana with verified negative result (dependents == []).
        self.assertEqual(by_ref[self.h1_ref]["status"], "ok")
        self.assertEqual(by_ref[self.h1_ref]["dependents"], [])
        self.assertIn("site-B", by_ref[self.h1_ref]["excerpt"])

        # Delete recipient index, rebuild, and confirm identical preview output.
        shutil.rmtree(self.recipient / "index")
        self.sync(self.recipient)
        prev_rebuilt = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(prev_rebuilt, prev)

        # Explicit ack updates only local state file (0600), never the Exograph vault.
        acked = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            "--state", str(self.state_path),
            "--token", prev["ack_token"],
        )
        self.assertEqual(acked["status"], "acknowledged")
        self.assertEqual(acked["highest_sequence"], 2)
        self.assertEqual(acked["highest_revision"], notice["revision"])
        self.assertEqual(acked["missing_sequences"], [])
        self.assertEqual(acked["vault_writes"], 0)
        self.assertEqual(vault_snapshot(self.recipient), recipient_before)
        self.assertEqual(self.state_path.stat().st_mode & 0o777, 0o600)

        # State file contains no vault excerpts or note paths.
        state_text = self.state_path.read_text(encoding="utf-8")
        for secret in ("site-B", "kiln", "expansion", "50 C", "35 C", "external/cedar.md"):
            self.assertNotIn(secret, state_text)

    def test_access_boundaries_and_missing_data_vs_negative_result(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        notice_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal threshold lowered to 35 C.", notice_path)

        # Eli can read team/ops, but cannot read Dana's private vault person/dana.
        eli_prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:eli",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            "--state", str(self.state_path),
            code=2,
        )
        self.assertEqual(eli_prev["status"], "incomplete")
        self.assertIs(eli_prev["complete"], False)
        self.assertNotIn("ack_token", eli_prev)
        by_ref = {item["ref"]: item for item in eli_prev["affected_refs"]}
        self.assertEqual(by_ref[self.r1_ref]["status"], "ok")
        self.assertEqual([d["ref"] for d in by_ref[self.r1_ref]["dependents"]], [self.d1_ref, self.d2_ref])
        # Missing/inaccessible data has dependents=None (distinct from verified negative []).
        self.assertEqual(
            by_ref[self.h1_ref],
            {"ref": self.h1_ref, "status": "unavailable", "dependents": None},
        )
        raw_eli = json.dumps(eli_prev)
        for hidden in ("site-B", "bid", "headroom", "Approve secret"):
            self.assertNotIn(hidden, raw_eli)

        # Revoke Eli's team membership: team/ops also becomes unavailable with zero leak.
        cfg = self.recipient / "exograph.toml"
        cfg.write_text(
            cfg.read_text(encoding="utf-8").replace('[people.eli]\nteams = ["ops"]', "[people.eli]"),
            encoding="utf-8",
        )
        eli_revoked = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:eli",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            code=2,
        )
        self.assertEqual(eli_revoked["status"], "incomplete")
        self.assertIs(eli_revoked["complete"], False)
        for item in eli_revoked["affected_refs"]:
            self.assertEqual(item["status"], "unavailable")
            self.assertIsNone(item["dependents"])
        self.assertNotIn("kiln", json.dumps(eli_revoked))

        # Offline binary / missing server also reports unavailable, never unaffected.
        offline = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(notice_path),
            binary=str(self.home / "no-such-exograph"),
            code=2,
        )
        self.assertEqual(offline["status"], "unavailable")
        self.assertIs(offline["complete"], False)
        self.assertIsNone(offline["affected_refs"])

    def test_out_of_order_duplicate_stale_and_gap_access_checks(self):
        l2_id, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        _, n2 = self.emit_notice(l2_ref, "Thermal limit reduced to 35 C.", n2_path)

        _, l3_ref = self.add_correction_l3(l2_id)
        n3_path = self.home / "notice-3.json"
        _, n3 = self.emit_notice(l3_ref, "Thermal limit reduced to 30 C.", n3_path)
        self.assertEqual(n3["sequence"], 3)
        self.assertEqual(n3["superseded_revision"], n2["revision"])
        self.assertEqual(n3["review"]["basis"], "human-authored")

        # 1. Deliver notice-3 BEFORE notice-2 -> out_of_order, still previews affected refs!
        prev3 = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n3_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(prev3["delivery"], "out_of_order")
        self.assertEqual(prev3["missing_sequences"], [2])
        self.assertEqual(prev3["missing_prior_revision"], n2["revision"])
        self.assertTrue(prev3["complete"])
        self.assertEqual(len(prev3["affected_refs"]), 2)

        # Updating baseline_sequence/baseline_revision invalidates old ack_token (Fix #3).
        m_v2 = self.write_mappings(
            [
                {
                    "origin_id": ORIGIN_ID,
                    "stable_ref": STABLE_REF,
                    "baseline_revision": n2["revision"],
                    "baseline_sequence": 2,
                    "local_refs": [self.r1_ref, self.h1_ref],
                }
            ],
            path=self.home / "mappings-v2.json",
        )
        stale_base_tok = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(m_v2),
            "--notice", str(n3_path),
            "--state", str(self.state_path),
            "--token", prev3["ack_token"],
            code=1,
        )
        self.assertEqual(stale_base_tok["status"], "stale_token")
        self.assertEqual(stale_base_tok["delivery"], "applicable")

        # Ack notice-3 with original baseline-1 mapping.
        ack3 = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n3_path),
            "--state", str(self.state_path),
            "--token", prev3["ack_token"],
        )
        self.assertEqual(ack3["status"], "acknowledged")
        self.assertEqual(ack3["highest_sequence"], 3)
        self.assertEqual(ack3["missing_sequences"], [2])

        # 2. Replay notice-3 with unchanged mapping -> duplicate (idempotent).
        dup3 = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n3_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(dup3["delivery"], "duplicate")
        self.assertIs(dup3["mapping_changed"], False)
        self.assertIs(dup3["action_needed"], False)
        self.assertIs(dup3["local_refs_checked"], False)
        self.assertEqual(dup3["affected_refs"], [])
        self.assertNotIn("ack_token", dup3)

        ack_dup3 = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n3_path),
            "--state", str(self.state_path),
            "--token", prev3["ack_token"],
        )
        self.assertEqual(ack_dup3["status"], "duplicate")

        # 3. Stale gap-filler MUST verify recipient access and completeness (Fix #4).
        offline_gap = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            binary=str(self.home / "missing-exograph"),
            code=2,
        )
        self.assertEqual(offline_gap["status"], "unavailable")
        self.assertIs(offline_gap["complete"], False)
        self.assertNotIn("ack_token", offline_gap)

        cfg = self.recipient / "exograph.toml"
        orig_cfg = cfg.read_text(encoding="utf-8")
        cfg.write_text(
            orig_cfg.replace('[people.dana]\nteams = ["ops"]', "[people.dana]"),
            encoding="utf-8",
        )
        revoked_gap = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            code=2,
        )
        self.assertEqual(revoked_gap["status"], "incomplete")
        self.assertIs(revoked_gap["complete"], False)
        self.assertNotIn("ack_token", revoked_gap)
        cfg.write_text(orig_cfg, encoding="utf-8")

        # With valid access, stale gap-filler preview verifies refs and allows acking the gap.
        prev2 = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(prev2["delivery"], "stale")
        self.assertIs(prev2["fills_gap"], True)
        self.assertIs(prev2["action_needed"], False)
        self.assertIs(prev2["local_refs_checked"], True)
        self.assertTrue(prev2["complete"])
        self.assertEqual(prev2["superseded_by_recorded"], n3["revision"])
        self.assertEqual(prev2["missing_sequences"], [])
        self.assertIn("ack_token", prev2)

        ack2 = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            "--token", prev2["ack_token"],
        )
        self.assertEqual(ack2["status"], "acknowledged")
        self.assertEqual(ack2["highest_sequence"], 3)
        self.assertEqual(ack2["highest_revision"], n3["revision"])
        self.assertEqual(ack2["missing_sequences"], [])

        # 4. Replay notice-2 again -> duplicate.
        dup2 = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(dup2["delivery"], "duplicate")
        self.assertIs(dup2["mapping_changed"], False)

        # 5. Stale notice predating baseline (recipient adopted seq 3 directly).
        m_v3 = self.write_mappings(
            [
                {
                    "origin_id": ORIGIN_ID,
                    "stable_ref": STABLE_REF,
                    "baseline_revision": n3["revision"],
                    "baseline_sequence": 3,
                    "local_refs": [self.r1_ref],
                }
            ],
            path=self.home / "mappings-v3.json",
        )
        stale_base = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(m_v3),
            "--notice", str(n2_path),
            "--state", str(self.home / "state-v3.json"),
        )
        self.assertEqual(stale_base["delivery"], "stale")
        self.assertIs(stale_base["fills_gap"], False)
        self.assertIs(stale_base["local_refs_checked"], False)
        self.assertEqual(stale_base["stale_reason"], "at_or_before_baseline")
        self.assertNotIn("ack_token", stale_base)
        not_ackable = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(m_v3),
            "--notice", str(n2_path),
            "--state", str(self.home / "state-v3.json"),
            "--token", "sha256:" + "0" * 64,
            code=1,
        )
        self.assertEqual(not_ackable["status"], "not_ackable")

    def test_duplicate_repreviews_when_mapping_gains_new_decision(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal limit reduced to 35 C.", n2_path)

        # First map only team/ops adoption (without Dana's private decision).
        self.write_mappings(
            [
                {
                    "origin_id": ORIGIN_ID,
                    "stable_ref": STABLE_REF,
                    "baseline_revision": self.base_ref["revision"],
                    "baseline_sequence": 1,
                    "local_refs": [self.r1_ref],
                }
            ]
        )
        first = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            "--token", first["ack_token"],
        )

        # Dana now adds her hidden private decision to local_refs and replays notice 2.
        self.write_mappings(
            [
                {
                    "origin_id": ORIGIN_ID,
                    "stable_ref": STABLE_REF,
                    "baseline_revision": self.base_ref["revision"],
                    "baseline_sequence": 1,
                    "local_refs": [self.r1_ref, self.h1_ref],
                }
            ]
        )
        replayed = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(replayed["delivery"], "duplicate")
        self.assertIs(replayed["mapping_changed"], True)
        self.assertIs(replayed["action_needed"], True)
        self.assertIs(replayed["local_refs_checked"], True)
        self.assertTrue(replayed["complete"])
        self.assertEqual({item["ref"] for item in replayed["affected_refs"]}, {self.r1_ref, self.h1_ref})
        self.assertIn("ack_token", replayed)

        # Ack updates mapped_refs_digest; next replay is idempotent with mapping_changed=False.
        re_acked = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            "--token", replayed["ack_token"],
        )
        self.assertEqual(re_acked["status"], "acknowledged")
        settled = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(settled["delivery"], "duplicate")
        self.assertIs(settled["mapping_changed"], False)
        self.assertIs(settled["action_needed"], False)

    def test_unknown_publisher_unmapped_reference_conflict_and_sequence_bounds(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        _, n2 = self.emit_notice(l2_ref, "Thermal limit reduced to 35 C.", n2_path)

        # Unknown publisher: rejected WITHOUT touching Exograph binary or recipient vault!
        unknown = dict(n2, origin_id=UNKNOWN_ORIGIN_ID)
        unknown["notice_id"] = exchange.compute_notice_id(unknown)
        unknown_path = self.home / "unknown.json"
        unknown_path.write_text(json.dumps(unknown), encoding="utf-8")
        res_unknown = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(unknown_path),
            binary=str(self.home / "never-called"),
            code=1,
        )
        self.assertEqual(res_unknown["status"], "rejected")
        self.assertEqual(res_unknown["delivery"], "unknown_publisher")

        # Known publisher, unmapped stable_ref: rejected without touching vault!
        unmapped = dict(n2, stable_ref="other-unrelated-ref")
        unmapped["notice_id"] = exchange.compute_notice_id(unmapped)
        unmapped_path = self.home / "unmapped.json"
        unmapped_path.write_text(json.dumps(unmapped), encoding="utf-8")
        res_unmapped = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(unmapped_path),
            binary=str(self.home / "never-called"),
            code=1,
        )
        self.assertEqual(res_unmapped["status"], "rejected")
        self.assertEqual(res_unmapped["delivery"], "unmapped_reference")

        # Unbounded sequence (1e9) is rejected cleanly in validation without memory exhaustion (Fix #1).
        huge = dict(
            n2,
            sequence=1_000_000_000,
            superseded_sequence=999_999_999,
            revision="rev:" + "a" * 16,
            superseded_revision="rev:" + "b" * 16,
        )
        huge["notice_id"] = exchange.compute_notice_id(huge)
        huge_path = self.home / "huge-seq.json"
        huge_path.write_text(json.dumps(huge), encoding="utf-8")
        res_huge = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(huge_path),
            code=2,
        )
        self.assertEqual(res_huge["status"], "invalid_notice")

        # Sequence within MAX_SEQUENCE but beyond MAX_SEQUENCE_GAP from baseline is rejected cleanly.
        far = dict(
            n2,
            sequence=500,
            superseded_sequence=499,
            revision="rev:" + "c" * 16,
            superseded_revision="rev:" + "d" * 16,
        )
        far["notice_id"] = exchange.compute_notice_id(far)
        far_path = self.home / "far-seq.json"
        far_path.write_text(json.dumps(far), encoding="utf-8")
        res_far = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(far_path),
            code=1,
        )
        self.assertEqual(res_far["delivery"], "conflict")

        # Conflict: superseded_revision does not match pinned baseline_revision.
        bad_parent = dict(n2, superseded_revision="rev:" + "f" * 16)
        bad_parent["notice_id"] = exchange.compute_notice_id(bad_parent)
        bad_parent_path = self.home / "bad-parent.json"
        bad_parent_path.write_text(json.dumps(bad_parent), encoding="utf-8")
        res_bad_parent = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(bad_parent_path),
            code=1,
        )
        self.assertEqual(res_bad_parent["delivery"], "conflict")

        # Conflict: equivocation (different notice claiming same sequence after ack).
        prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            "--token", prev["ack_token"],
        )
        equiv = dict(n2, explanation="Altered explanation claiming same sequence 2.")
        equiv["notice_id"] = exchange.compute_notice_id(equiv)
        equiv_path = self.home / "equiv.json"
        equiv_path.write_text(json.dumps(equiv), encoding="utf-8")
        res_equiv = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(equiv_path),
            "--state", str(self.state_path),
            code=1,
        )
        self.assertEqual(res_equiv["delivery"], "conflict")

        # Tampered notice digest -> invalid_notice (exit 2).
        tampered = dict(n2, explanation="Tampered without updating digest.")
        tampered_path = self.home / "tampered.json"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        res_tampered = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(tampered_path),
            code=2,
        )
        self.assertEqual(res_tampered["status"], "invalid_notice")

        # Duplicate JSON key in notice -> invalid_notice (exit 2).
        dup_json_path = self.home / "dup-keys.json"
        dup_json_path.write_text('{"schema":"exograph-correction-notice/1","schema":"x"}', encoding="utf-8")
        res_dup_key = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(dup_json_path),
            code=2,
        )
        self.assertEqual(res_dup_key["status"], "invalid_notice")

    def test_publisher_guards_dispute_fork_salt_and_explanation_filters(self):
        l2_id, l2_ref = self.add_correction_l2(endorse=True)

        # Active dispute blocks emission.
        dispute_id, self.origin_cs = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "contradiction",
                "text": f"Sensor readout uncalibrated [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "date": "2026-02-22",
                "unsourced": "lab review",
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        disputed = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            code=1,
        )
        self.assertEqual(disputed, {"status": "ineligible", "reason": "disputed"})

        # Withdrawing the dispute (superseding the contradiction) allows emission.
        _, self.origin_cs = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "supersedes",
                "text": f"Withdrawn: sensor verified [[Public Results#^{dispute_id}]]",
                "provenance": "stated",
                "date": "2026-02-23",
                "unsourced": "lab review",
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)

        # URL, vault path, org name, actor names, or source/note titles in explanation are rejected (Fix #6).
        for bad_expl in (
            "See https://origin.example.test/callback for details",
            "Updated team/pub internal record",
            f"See public/results.md and {l2_id}",
            "Clara and Ben at cedar-lab reviewed Calibration Audit in person/clara",
            "Reviewed by Ben for Public Results",
            "Issued by cedar-lab after review",
            "See person/other for notes",
        ):
            res = self.run_cli(
                "publish",
                "--root", str(self.origin),
                "--as", "person:clara",
                "--origin-id", ORIGIN_ID,
                "--stable-ref", STABLE_REF,
                "--line", l2_ref,
                "--explanation", bad_expl,
                code=2,
            )
            self.assertEqual(res["status"], "invalid_input", bad_expl)

        # Refuses writing notice inside origin root.
        inside = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            "--out", str(self.origin / "notice.json"),
            "--confirm", "sha256:" + "0" * 64,
            code=2,
        )
        self.assertEqual(inside["status"], "invalid_input")

        # Confirmation mismatch writes nothing.
        mismatch_path = self.home / "mismatch.json"
        mismatch = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            "--out", str(mismatch_path),
            "--confirm", "sha256:" + "0" * 64,
            code=1,
        )
        self.assertEqual(mismatch["status"], "confirmation_mismatch")
        self.assertFalse(mismatch_path.exists())

        # Private 16-byte binary salt ending in 0x0a is accepted; world-readable salt is rejected (Fix #10).
        salt_path = self.home / "pub.salt"
        salt_path.write_bytes(b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x10\x11\x12\x13\x14\x15\x0a")
        salt_path.chmod(0o644)
        self.run_cli(
            "describe-ref",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", self.l1_ref,
            "--salt-file", str(salt_path),
            code=2,
        )
        salt_path.chmod(0o600)
        salted_ref = self.run_cli(
            "describe-ref",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", self.l1_ref,
            "--salt-file", str(salt_path),
        )
        self.assertNotEqual(salted_ref["revision"], self.base_ref["revision"])
        _, salted_notice = self.emit_notice(
            l2_ref, "Thermal limit lowered to 35 C.", self.home / "salted.json", salt_file=salt_path
        )
        self.assertEqual(salted_notice["superseded_revision"], salted_ref["revision"])

        # Outsider without access to team/pub gets unavailable (no leak of origin notes).
        outsider = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:outsider",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            code=2,
        )
        self.assertEqual(outsider, {"status": "unavailable"})

        # Forked supersession history (two reviewed corrections both superseding L1) is rejected (Fix #5).
        fork_id, self.origin_cs = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "supersedes",
                "text": f"Competing thermal threshold is 30 C [[Public Results#^{self.l1_id}]]",
                "provenance": "stated",
                "effective_from": "2026-02-25",
                "date": "2026-02-25",
                "sources": [{"title": "Calibration Audit", "at": "m2"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        for forked_ref in (l2_ref, f"team/pub:public/results.md#^{fork_id}"):
            forked = self.run_cli(
                "publish",
                "--root", str(self.origin),
                "--as", "person:clara",
                "--origin-id", ORIGIN_ID,
                "--stable-ref", STABLE_REF,
                "--line", forked_ref,
                "--explanation", "Thermal limit lowered after review.",
                code=1,
            )
            self.assertEqual(forked, {"status": "ineligible", "reason": "ambiguous_chain"})

    def test_already_superseded_correction_cannot_be_emitted(self):
        l2_id, l2_ref = self.add_correction_l2(endorse=True)
        self.add_correction_l3(l2_id)
        old_l2 = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            code=1,
        )
        self.assertEqual(old_l2, {"status": "ineligible", "reason": "already_superseded"})

    def test_stale_ack_token_local_supersession_and_state_hardening(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal limit lowered to 35 C.", n2_path)

        prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )

        # Locally supersede R1 and add a new dependent pointing at the local supersession.
        r1_v2_id, self.r1_cs = append_obs(
            self.recipient,
            ["--as", "person:dana"],
            "team/ops",
            "external/cedar.md",
            {
                "category": "supersedes",
                "text": f"Locally review external 50 C threshold [[Cedar Threshold#^{self.r1_id}]]",
                "provenance": "stated",
                "effective_from": "2026-02-01",
                "date": "2026-02-01",
                "unsourced": "local review",
            },
            expected_checksum=self.r1_cs,
        )
        qa_id, _ = append_obs(
            self.recipient,
            ["--as", "person:dana"],
            "team/ops",
            "decisions/qa.md",
            {
                "category": "decision",
                "text": f"Verify QA probe against [[Cedar Threshold#^{r1_v2_id}]]",
                "provenance": "stated",
                "effective_from": "2026-02-02",
                "date": "2026-02-02",
                "unsourced": "qa review",
            },
            title="QA Probe",
        )
        self.sync(self.recipient)

        # Old ack token is now stale because affected local references changed.
        stale = self.run_cli(
            "ack",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            "--token", prev["ack_token"],
            code=1,
        )
        self.assertEqual(stale["status"], "stale_token")
        self.assertFalse(self.state_path.exists())

        # Fresh preview shows local_supersessions and the new dependent via r1_v2.
        fresh = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        r1_entry = {item["ref"]: item for item in fresh["affected_refs"]}[self.r1_ref]
        self.assertTrue(r1_entry["locally_superseded"])
        self.assertEqual(
            [s["ref"] for s in r1_entry["local_supersessions"]],
            [f"team/ops:external/cedar.md#^{r1_v2_id}"],
        )
        dep_refs = {d["ref"] for d in r1_entry["dependents"]}
        self.assertIn(f"team/ops:decisions/qa.md#^{qa_id}", dep_refs)

        # State file inside recipient root is refused.
        bad_state_loc = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.recipient / "state.json"),
            code=2,
        )
        self.assertEqual(bad_state_loc["status"], "invalid_input")

        # Corrupt, oversized-sequence, or world-readable state file fails closed.
        self.state_path.write_text("{corrupt", encoding="utf-8")
        self.state_path.chmod(0o600)
        corrupt = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            code=2,
        )
        self.assertEqual(corrupt, {"status": "unavailable"})

        self.state_path.write_text(
            json.dumps(
                {
                    "schema": exchange.STATE_SCHEMA,
                    "profiles": {
                        "sha256:" + "0" * 64: {
                            f"{ORIGIN_ID}|{STABLE_REF}": {
                                "notices": {
                                    "sha256:" + "1" * 64: {
                                        "sequence": 1_000_000_000,
                                        "revision": "rev:" + "a" * 16,
                                        "superseded_sequence": 999_999_999,
                                        "superseded_revision": "rev:" + "b" * 16,
                                        "effective_date": "2026-02-20",
                                        "mapped_refs_digest": "sha256:" + "2" * 64,
                                    }
                                }
                            }
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        self.state_path.chmod(0o600)
        bad_seq_state = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            code=2,
        )
        self.assertEqual(bad_seq_state, {"status": "unavailable"})

        self.state_path.write_text(
            json.dumps({"schema": exchange.STATE_SCHEMA, "profiles": {}}), encoding="utf-8"
        )
        self.state_path.chmod(0o644)
        loose = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
            code=2,
        )
        self.assertEqual(loose, {"status": "unavailable"})

    def test_full_mapping_double_snapshot_catches_mid_pass_change(self):
        # Fix #7: if ref A changes between pass 1 and pass 2 (e.g. while ref B is inspected),
        # inspect_mapping_refs marks ref A unavailable instead of accepting stale data.
        ref_a = ("team/ops", "a.md", "a" * 12)
        ref_b = ("team/ops", "b.md", "b" * 12)
        ok_a1 = {"ref": exchange.format_ref(ref_a), "status": "ok", "dependents": []}
        ok_a2 = {"ref": exchange.format_ref(ref_a), "status": "ok", "dependents": [{"ref": "dep"}]}
        ok_b = {"ref": exchange.format_ref(ref_b), "status": "ok", "dependents": []}
        with patch.object(
            exchange,
            "single_mapping_pass",
            side_effect=[
                ([ok_a1, ok_b], [[(("team/ops", "a.md"), "sha256:1")], [(("team/ops", "b.md"), "sha256:2")]]),
                ([ok_a2, ok_b], [[(("team/ops", "a.md"), "sha256:3")], [(("team/ops", "b.md"), "sha256:2")]]),
            ],
        ):
            merged = exchange.inspect_mapping_refs(Mock(), [ref_a, ref_b])
        self.assertEqual(
            merged[0],
            {"ref": exchange.format_ref(ref_a), "status": "unavailable", "dependents": None},
        )
        self.assertEqual(merged[1], ok_b)

    def test_no_network_imports_and_read_only_client_blocks_writes(self):
        tree = ast.parse((HERE / "exchange.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden_network = {"socket", "http", "urllib", "ftplib", "smtplib", "ssl", "xmlrpc", "requests"}
        self.assertEqual(imported & forbidden_network, set())

        client = exchange.ReadOnlyClient.__new__(exchange.ReadOnlyClient)
        client.server = Mock()
        with self.assertRaises(exchange.Unavailable):
            client.call("note_append", vault="org", note="a.md", observations=[])
        client.server.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
