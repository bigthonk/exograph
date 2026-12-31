"""Two-root offline correction exchange replay tests in isolated temporary homes.

Uses public synthetic fixtures, two disposable schema-2 Exograph roots, real
`exograph` MCP stdio sessions, no network, and no model calls.
"""

import ast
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
        return body["written"][0]["line_id"], body["checksum"], body["author"]["id"]
    finally:
        server.close()
        if server.proc.stdout:
            server.proc.stdout.close()


def vault_snapshot(root):
    """Capture both file contents and permissions for every file under vaults/."""
    vaults_dir = Path(root) / "vaults"
    if not vaults_dir.exists():
        return {}
    return {
        str(p.relative_to(vaults_dir)): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
        for p in sorted(vaults_dir.rglob("*"))
        if p.is_file()
    }


def make_synthetic_notice(seq, rev, sup_rev, explanation="Synthetic revision update.", effective_date="2026-03-10"):
    notice = {
        "schema": exchange.NOTICE_SCHEMA,
        "origin_id": ORIGIN_ID,
        "stable_ref": STABLE_REF,
        "sequence": seq,
        "revision": rev,
        "superseded_sequence": seq - 1,
        "superseded_revision": sup_rev,
        "effective_date": effective_date,
        "review": {
            "reviewed": True,
            "basis": "human-authored",
            "reviewed_date": effective_date,
        },
        "explanation": explanation,
    }
    notice["notice_id"] = exchange.compute_notice_id(notice)
    return notice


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
        # Python 3.10-compatible environment isolation before any fixture MCP server starts.
        env_patcher = patch.dict(
            os.environ,
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home),
            EXOGRAPH_BINARY=str(BINARY),
        )
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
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
        (origin_sources / "bench-memo.md").write_text(
            "# Internal Bench Memo\n\n"
            "m1 Independent peer verification confirmed 35 C limit.\n",
            encoding="utf-8",
        )
        (origin_sources / "qa.md").write_text(
            "# QA\n\n"
            "m1 Short-title source verification.\n",
            encoding="utf-8",
        )
        self.l1_id, self.origin_cs, self.clara_author_id = append_obs(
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
        self.r1_id, self.r1_cs, _ = append_obs(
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
        self.d1_id, _, _ = append_obs(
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
        self.d2_id, _, _ = append_obs(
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
        self.h1_id, _, _ = append_obs(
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

    def run_cli(self, *args, code=0, binary=BINARY, extra_env=None, timeout=30):
        cmd = [sys.executable, str(HERE / "exchange.py"), *args]
        if "--binary" not in args:
            cmd.extend(["--binary", str(binary)])
        env = dict(self.env, **(extra_env or {}))
        proc = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            env=env,
            timeout=timeout,
        )
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def add_correction_l2(self, *, endorse=True, endorse_source=None):
        l2_id, cs, _ = append_obs(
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
            obs = {
                "category": "endorsed",
                "text": f"Verified calibration logs [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "date": "2026-02-21",
            }
            if endorse_source:
                obs["sources"] = [endorse_source]
            else:
                obs["unsourced"] = "peer review"
            _, cs, _ = append_obs(
                self.origin,
                ["--as", "person:ben"],
                "team/pub",
                "public/results.md",
                obs,
                expected_checksum=self.origin_cs,
            )
            self.origin_cs = cs
        self.sync(self.origin)
        return l2_id, f"team/pub:public/results.md#^{l2_id}"

    def add_correction_l3(self, l2_id):
        l3_id, cs, _ = append_obs(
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

    def emit_notice(self, line_ref, explanation, out_path, *, actor="person:clara", salt_file=None, historical=False):
        extra = []
        if salt_file:
            extra.extend(["--salt-file", str(salt_file)])
        if historical:
            extra.append("--historical")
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

        _, self.origin_cs, _ = append_obs(
            self.origin, ["--as", "person:ben"], "team/pub", "public/results.md",
            dict(category="endorsed", text=f"Dismissed [[Public Results#^{l2_id}]]",
                 provenance="stated", date="2026-02-21", unsourced="review by hand"),
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        self.assertEqual(self.run_cli(
            "publish", "--root", str(self.origin), "--as", "person:clara",
            "--origin-id", ORIGIN_ID, "--stable-ref", STABLE_REF, "--line", l2_ref,
            "--explanation", "Thermal limit lowered from 50 C to 35 C after audit.", code=1,
        ), unreviewed)

        # Human endorsement makes the correction eligible.
        _, self.origin_cs, _ = append_obs(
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
            self.l1_id, l2_id, self.clara_author_id,
            "kestrel", "site-B", "kiln", "dana", "eli", str(self.origin),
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

        # Explicit ack updates only local state file (0600), never the Exograph vault (bytes or modes).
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
        self.assertIs(offline["local_refs_checked"], False)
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

        # 2. Replay notice-3 with unchanged mapping -> duplicate (idempotent, local_refs_checked=False, complete=None).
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
        self.assertIsNone(dup3["complete"])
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

        # 3. Stale gap-filler MUST verify recipient access and completeness.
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
        self.assertIsNone(stale_base["complete"])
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

    def test_disconnected_and_partially_connected_multi_gap_histories(self):
        # 1) Baseline 1A -> ack 5E (supersedes 4D) -> ack 3C (supersedes 2B) -> receive 2B (supersedes 1A).
        #    Even though 2B connects to 3C, notice 4D is still missing so 2B is NOT connected to 5E!
        #    Must remain out_of_order, disconnected_from_highest: True, action_needed: True.
        # 2) Receiving 4D (parent 3C) connects 4D->5E (stale, superseded_by_recorded: 5E).
        # 3) Receiving a conflicting 4D_bad (parent 3X != 3C) is rejected as conflict.
        rev1 = self.base_ref["revision"]
        rev2b = "rev:" + "2" * 16
        rev3c = "rev:" + "3" * 16
        rev3x = "rev:" + "e" * 16
        rev4d = "rev:" + "4" * 16
        rev5e = "rev:" + "5" * 16

        n5_path = self.home / "n5.json"
        n3_path = self.home / "n3.json"
        n2_path = self.home / "n2.json"
        n4_bad_path = self.home / "n4-bad.json"
        n4_ok_path = self.home / "n4-ok.json"
        n5_path.write_text(json.dumps(make_synthetic_notice(5, rev5e, rev4d)), encoding="utf-8")
        n3_path.write_text(json.dumps(make_synthetic_notice(3, rev3c, rev2b)), encoding="utf-8")
        n2_path.write_text(json.dumps(make_synthetic_notice(2, rev2b, rev1)), encoding="utf-8")
        n4_bad_path.write_text(json.dumps(make_synthetic_notice(4, rev4d, rev3x)), encoding="utf-8")
        n4_ok_path.write_text(json.dumps(make_synthetic_notice(4, rev4d, rev3c)), encoding="utf-8")

        p5 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n5_path), "--state", str(self.state_path),
        )
        self.assertEqual(p5["delivery"], "out_of_order")
        self.assertEqual(p5["missing_sequences"], [2, 3, 4])
        self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n5_path),
            "--state", str(self.state_path), "--token", p5["ack_token"],
        )

        # 3C is disconnected from 5E (gap at 4) -> out_of_order, actionable.
        p3 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n3_path), "--state", str(self.state_path),
        )
        self.assertEqual(p3["delivery"], "out_of_order")
        self.assertIs(p3["disconnected_from_highest"], True)
        self.assertIs(p3["action_needed"], True)
        self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n3_path),
            "--state", str(self.state_path), "--token", p3["ack_token"],
        )

        # 2B connects to 3C, but NOT to 5E because 4 is missing -> MUST stay out_of_order & actionable!
        p2 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_path), "--state", str(self.state_path),
        )
        self.assertEqual(p2["delivery"], "out_of_order")
        self.assertIs(p2["fills_gap"], True)
        self.assertIs(p2["disconnected_from_highest"], True)
        self.assertIs(p2["action_needed"], True)
        self.assertNotIn("superseded_by_recorded", p2)
        self.assertEqual(p2["missing_sequences"], [4])
        self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_path),
            "--state", str(self.state_path), "--token", p2["ack_token"],
        )

        # Conflicting 4D claiming parent 3X != 3C is rejected as conflict.
        p4_bad = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n4_bad_path),
            "--state", str(self.state_path), code=1,
        )
        self.assertEqual(p4_bad["delivery"], "conflict")

        # Valid 4D connects 4D -> 5E (provably superseded by highest 5E) -> stale gap-filler!
        p4_ok = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n4_ok_path), "--state", str(self.state_path),
        )
        self.assertEqual(p4_ok["delivery"], "stale")
        self.assertIs(p4_ok["fills_gap"], True)
        self.assertIs(p4_ok["action_needed"], False)
        self.assertEqual(p4_ok["superseded_by_recorded"], rev5e)
        self.assertEqual(p4_ok["missing_sequences"], [])

    def test_ack_token_binds_baseline_even_when_classification_is_identical(self):
        l2_id, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        _, n2 = self.emit_notice(l2_ref, "Thermal limit reduced to 35 C.", n2_path)
        _, l3_ref = self.add_correction_l3(l2_id)
        n3_path = self.home / "notice-3.json"
        self.emit_notice(l3_ref, "Thermal limit reduced to 30 C.", n3_path)

        p2 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_path), "--state", str(self.state_path),
        )
        self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_path),
            "--state", str(self.state_path), "--token", p2["ack_token"],
        )

        p3_base1 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n3_path), "--state", str(self.state_path),
        )
        self.assertEqual(p3_base1["delivery"], "applicable")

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
        p3_base2 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(m_v2), "--notice", str(n3_path), "--state", str(self.state_path),
        )
        self.assertEqual(p3_base2["delivery"], p3_base1["delivery"])
        self.assertEqual(p3_base2["highest_sequence"], p3_base1["highest_sequence"])
        self.assertEqual(p3_base2["missing_sequences"], p3_base1["missing_sequences"])
        self.assertEqual(p3_base2["affected_refs"], p3_base1["affected_refs"])
        self.assertNotEqual(p3_base2["ack_token"], p3_base1["ack_token"])

        stale = self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(m_v2), "--notice", str(n3_path),
            "--state", str(self.state_path), "--token", p3_base1["ack_token"], code=1,
        )
        self.assertEqual(stale["status"], "stale_token")

    def test_duplicate_repreviews_when_mapping_gains_new_decision(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal limit reduced to 35 C.", n2_path)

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

        # unknown publisher rejected BEFORE resolving --root or opening --state!
        unknown = dict(n2, origin_id=UNKNOWN_ORIGIN_ID)
        unknown["notice_id"] = exchange.compute_notice_id(unknown)
        unknown_path = self.home / "unknown.json"
        unknown_path.write_text(json.dumps(unknown), encoding="utf-8")
        res_unknown = self.run_cli(
            "preview",
            "--root", str(self.home / "nonexistent-root"),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(unknown_path),
            "--state", str(self.state_path),
            binary=str(self.home / "never-called"),
            code=1,
        )
        self.assertEqual(res_unknown["status"], "rejected")
        self.assertEqual(res_unknown["delivery"], "unknown_publisher")
        self.assertIsNone(res_unknown["complete"])

        # Known publisher, unmapped stable_ref: rejected without touching root or state!
        unmapped = dict(n2, stable_ref="other-unrelated-ref")
        unmapped["notice_id"] = exchange.compute_notice_id(unmapped)
        unmapped_path = self.home / "unmapped.json"
        unmapped_path.write_text(json.dumps(unmapped), encoding="utf-8")
        res_unmapped = self.run_cli(
            "preview",
            "--root", str(self.home / "nonexistent-root"),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(unmapped_path),
            "--state", str(self.state_path),
            binary=str(self.home / "never-called"),
            code=1,
        )
        self.assertEqual(res_unmapped["status"], "rejected")
        self.assertEqual(res_unmapped["delivery"], "unmapped_reference")

        # Unbounded sequence (1e9) is rejected cleanly in validation without memory exhaustion.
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
        duplicate = '{"schema":"wrong",' + json.dumps(n2)[1:]
        self.assertEqual(json.loads(duplicate), n2)
        dup_json_path.write_text(duplicate, encoding="utf-8")
        res_dup_key = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(dup_json_path),
            code=2,
        )
        self.assertEqual(res_dup_key["status"], "invalid_notice")
        self.assertEqual(res_dup_key["error"], "duplicate JSON field")

    def test_publisher_guards_dispute_fork_salt_and_explanation_filters(self):
        # Endorse L2 using both a unique source and a 2-char source ("QA").
        l2_id, l2_ref = self.add_correction_l2(
            endorse=True,
            endorse_source={"title": "QA", "at": "m1"},
        )
        _, self.origin_cs, ben_author_id = append_obs(
            self.origin,
            ["--as", "person:ben"],
            "team/pub",
            "public/results.md",
            {
                "category": "endorsed",
                "text": f"Second check [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "date": "2026-02-21",
                "sources": [{"title": "Internal Bench Memo", "at": "m1"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)

        # Active dispute blocks emission.
        dispute_id, self.origin_cs, _ = append_obs(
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
        _, self.origin_cs, _ = append_obs(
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

        # Independently test every forbidden internal identifier and URI scheme.
        for bad_expl in (
            "See https://origin.example.test/callback for details",
            "See git://origin.example.test/results for details",
            "Updated team/pub internal record",
            "Updated public/results.md record",
            f"Updated {l2_id} record",
            f"Original {self.l1_id} was revised",
            f"Reviewed under {ben_author_id}",
            f"Authored under {self.clara_author_id}",
            "Confirmed by QA after testing",
            "Reviewed in Internal Bench Memo after testing",
            "Reviewed in Calibration Audit after testing",
            "Updated Public Results after testing",
            "Issued by cedar-lab after review",
            "Reviewed by Ben after testing",
            "Reviewed by Clara after testing",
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

        # --stable-ref equal to target raw line_id is rejected on both commands.
        for cmd in (
            ("describe-ref", "--line", self.l1_ref, "--stable-ref", self.l1_id),
            ("publish", "--line", l2_ref, "--stable-ref", l2_id, "--explanation", "Thermal limit lowered."),
        ):
            bad_ref = self.run_cli(
                *cmd,
                "--root", str(self.origin),
                "--as", "person:clara",
                "--origin-id", ORIGIN_ID,
                code=2,
            )
            self.assertEqual(bad_ref["status"], "invalid_input")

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

        # Private 16-byte binary salt ending in 0x0a is accepted; world-readable salt is rejected.
        salt_bytes = b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x10\x11\x12\x13\x14\x15\x0a"
        salt_path = self.home / "pub.salt"
        salt_path.write_bytes(salt_bytes)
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
        salted_prev, salted_notice = self.emit_notice(
            l2_ref, "Thermal limit lowered to 35 C.", self.home / "salted.json", salt_file=salt_path
        )
        self.assertEqual(salted_notice["superseded_revision"], salted_ref["revision"])

        # --out equal to --salt-file is rejected and original salt stays intact!
        overwrite_salt = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            "--salt-file", str(salt_path),
            "--out", str(salt_path),
            "--confirm", salted_prev["confirmation"],
            code=2,
        )
        self.assertEqual(overwrite_salt["status"], "invalid_input")
        self.assertEqual(salt_path.read_bytes(), salt_bytes)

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

        # Forked supersession history (two reviewed corrections both superseding L1) is rejected.
        fork_id, self.origin_cs, _ = append_obs(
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

    def test_historical_successor_identifiers_merges_and_combined_budget(self):
        l2_id, l2_ref = self.add_correction_l2()
        cfg = self.origin / "exograph.toml"
        cfg.write_text(
            cfg.read_text(encoding="utf-8") + '[people.iris]\nteams = ["pub"]\n',
            encoding="utf-8",
        )
        (self.origin / "vaults/team/pub/sources/review.md").write_text(
            "# C++\n\nm1 Successor review.\n", encoding="utf-8",
        )
        l3_id, self.origin_cs, iris_id = append_obs(
            self.origin, ["--as", "person:iris"], "team/pub", "public/results.md",
            {
                "category": "supersedes",
                "text": f"New threshold [[Public Results#^{l2_id}]]",
                "provenance": "stated", "date": "2026-03-05", "effective_from": "2026-03-05",
                "sources": [{"title": "C++", "at": "m1"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        historical = [
            "publish", "--historical", "--root", str(self.origin), "--as", "person:clara",
            "--origin-id", ORIGIN_ID, "--stable-ref", STABLE_REF, "--line", l2_ref,
        ]
        for token in (l3_id, iris_id, "C++", "Iris"):
            with self.subTest(token=token):
                blocked = self.run_cli(*historical, "--explanation", f"Reviewed by {token} yesterday.", code=2)
                self.assertEqual(blocked["status"], "invalid_input")

        for command, ref, extra in (
            ("describe-ref", self.l1_ref, []),
            ("publish", l2_ref, ["--historical", "--explanation", "Threshold lowered."]),
        ):
            blocked = self.run_cli(
                command, "--root", str(self.origin), "--as", "person:clara", "--line", ref,
                "--stable-ref", STABLE_REF, "--origin-id", f"origin:{self.l1_id}0000", *extra, code=2,
            )
            self.assertEqual(blocked["status"], "invalid_input")
        old_cfg = cfg.read_text(encoding="utf-8")
        cfg.write_text(old_cfg.replace("cedar-lab", "abc"), encoding="utf-8")
        short_principal = self.run_cli(
            "describe-ref", "--root", str(self.origin), "--as", "person:clara",
            "--line", self.l1_ref, "--stable-ref", "abc", "--origin-id", ORIGIN_ID, code=2,
        )
        self.assertEqual(short_principal["status"], "invalid_input")
        cfg.write_text(old_cfg, encoding="utf-8")

        historical.extend(["--explanation", "Threshold lowered."])
        args = exchange.build_parser().parse_args([*historical, "--binary", str(BINARY)])
        # Both halves fit separately at two, while their union needs three.
        with patch.object(exchange, "MAX_CHAIN", 3):
            self.assertEqual(exchange.run_publish(args)[1]["notice"]["sequence"], 2)
        with patch.object(exchange, "MAX_CHAIN", 2):
            with self.assertRaises(exchange.Unavailable):
                exchange.run_publish(args)

        other, self.origin_cs, _ = append_obs(
            self.origin, ["--as", "person:clara"], "team/pub", "public/results.md",
            {
                "category": "result", "text": "Unrelated test outcome",
                "provenance": "stated", "date": "2026-03-06", "unsourced": "review",
            },
            expected_checksum=self.origin_cs,
        )
        append_obs(
            self.origin, ["--as", "person:clara"], "team/pub", "public/results.md",
            {
                "category": "supersedes",
                "text": f"Combined [[Public Results#^{l3_id}]] and [[Public Results#^{other}]]",
                "provenance": "stated", "date": "2026-03-07", "effective_from": "2026-03-07",
                "unsourced": "review",
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        self.assertEqual(self.run_cli(*historical, code=1), {
            "status": "ineligible", "reason": "ambiguous_chain",
        })

    def test_unreviewed_ancestor_historical_reexport_and_historical_target_fork(self):
        l2_id, l2_ref = self.add_correction_l2(endorse=False)
        _, l3_ref = self.add_correction_l3(l2_id)
        blocked = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l3_ref,
            "--explanation", "Thermal limit lowered to 30 C.",
            code=1,
        )
        self.assertEqual(blocked, {"status": "ineligible", "reason": "unreviewed_ancestor"})

        _, self.origin_cs, _ = append_obs(
            self.origin,
            ["--as", "person:ben"],
            "team/pub",
            "public/results.md",
            {
                "category": "endorsed",
                "text": f"Verified intermediate revision [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "date": "2026-02-21",
                "unsourced": "peer review",
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)

        l1_leak = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l3_ref,
            "--explanation", f"Original observation {self.l1_id} was corrected.",
            code=2,
        )
        self.assertEqual(l1_leak["status"], "invalid_input")

        n3_path = self.home / "n3.json"
        _, n3 = self.emit_notice(l3_ref, "Thermal limit lowered to 30 C.", n3_path)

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

        n2_hist_path = self.home / "n2-historical.json"
        hist_prev, n2_hist = self.emit_notice(
            l2_ref, "Thermal limit lowered to 35 C.", n2_hist_path, historical=True
        )
        self.assertIs(hist_prev["historical"], True)
        self.assertEqual(n2_hist["revision"], n3["superseded_revision"])

        p3 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n3_path), "--state", str(self.state_path),
        )
        self.assertEqual(p3["missing_sequences"], [2])
        self.run_cli(
            "ack", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n3_path),
            "--state", str(self.state_path), "--token", p3["ack_token"],
        )
        p2 = self.run_cli(
            "preview", "--root", str(self.recipient), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_hist_path), "--state", str(self.state_path),
        )
        self.assertEqual(p2["delivery"], "stale")
        self.assertIs(p2["fills_gap"], True)
        self.assertEqual(p2["missing_sequences"], [])

        # adding a competing L3b superseding L2 creates a fork at L2 ->
        # `publish --historical` on L2 MUST be rejected as ambiguous_chain!
        _, self.origin_cs, _ = append_obs(
            self.origin,
            ["--as", "person:clara"],
            "team/pub",
            "public/results.md",
            {
                "category": "supersedes",
                "text": f"Competing thermal threshold is 28 C [[Public Results#^{l2_id}]]",
                "provenance": "stated",
                "effective_from": "2026-03-06",
                "date": "2026-03-06",
                "sources": [{"title": "Calibration Audit", "at": "m2"}],
            },
            expected_checksum=self.origin_cs,
        )
        self.sync(self.origin)
        forked_hist = self.run_cli(
            "publish",
            "--root", str(self.origin),
            "--as", "person:clara",
            "--origin-id", ORIGIN_ID,
            "--stable-ref", STABLE_REF,
            "--line", l2_ref,
            "--explanation", "Thermal limit lowered to 35 C.",
            "--historical",
            code=1,
        )
        self.assertEqual(forked_hist, {"status": "ineligible", "reason": "ambiguous_chain"})

    def test_real_server_prose_dependent_and_beyond_excerpt_edit_invalidates_ack(self):
        # real Exograph server prose-only Markdown note referencing R1
        # with safety instructions beyond the 160-char excerpt boundary.
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal limit lowered to 35 C.", n2_path)

        padding = "Maintain steady airflow and log pressure readings every ten minutes " * 3
        runbook = self.recipient / "vaults/team/ops/runbook.md"
        runbook.write_text(
            f"# Runbook\n\nSee [[Cedar Threshold#^{self.r1_id}]] before starting kiln. "
            f"{padding}Safety tail: shut down at 48 C.\n",
            encoding="utf-8",
        )
        self.sync(self.recipient)

        prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        r1_entry = {item["ref"]: item for item in prev["affected_refs"]}[self.r1_ref]
        prose_deps = [d for d in r1_entry["dependents"] if d["ref"] == "team/ops:runbook.md#L3"]
        self.assertEqual(len(prose_deps), 1)
        self.assertEqual(prose_deps[0]["relation"], "mentions")
        self.assertNotIn("shut down at 48 C", prose_deps[0]["excerpt"])

        # Edit safety-critical instruction BEYOND the 160-char excerpt boundary:
        # excerpt and line span stay identical, but note checksum changes -> old token MUST fail!
        runbook.write_text(
            f"# Runbook\n\nSee [[Cedar Threshold#^{self.r1_id}]] before starting kiln. "
            f"{padding}Safety tail: shut down at 32 C.\n",
            encoding="utf-8",
        )
        self.sync(self.recipient)

        prev_after = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(self.state_path),
        )
        self.assertEqual(prev_after["affected_refs"], prev["affected_refs"])
        self.assertNotEqual(prev_after["ack_token"], prev["ack_token"])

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

    def test_destination_walk_rejects_swapped_ancestor_and_never_creates_parents(self):
        outside = self.home / "outside"
        export = outside / "export"
        (export / "pub").mkdir(parents=True)
        vaults = self.origin / "vaults"
        target = export / "pub" / "notice.json"
        before = vault_snapshot(self.origin)
        real_open = os.open

        def swap_before_open(path, *args, **kwargs):
            if path == "export":
                export.rename(outside / "saved")
                export.symlink_to(vaults / "team")
            return real_open(path, *args, **kwargs)

        with patch.object(exchange.os, "open", side_effect=swap_before_open):
            with self.assertRaises(exchange.Unavailable):
                with exchange.pin_output_dir(target, self.origin):
                    self.fail("followed an intermediate symlink")
        self.assertTrue(export.is_symlink())
        missing = outside / "missing" / ".." / ".." / self.origin.name
        with self.assertRaises((OSError, exchange.ValidationError, exchange.Unavailable)):
            with exchange.pin_output_dir(missing / "vaults/team/pub/new/notice.json", self.origin):
                self.fail("accepted nonexistent parent")
        self.assertFalse((outside / "missing").exists())
        self.assertFalse((vaults / "team/pub/new").exists())
        self.assertEqual(vault_snapshot(self.origin), before)

    def test_pinned_destination_dir_prevents_symlink_swap_into_vaults(self):
        # swapping a directory symlink into vaults/ mid-command
        # MUST NOT redirect either `ack --state` or `publish --out` into a vault!
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        pub_prev, _ = self.emit_notice(l2_ref, "Thermal limit lowered to 35 C.", n2_path)

        # Part A: swap directory symlink during `ack --state`.
        outside_state_dir = self.home / "outside-state"
        outside_state_dir.mkdir(mode=0o700)
        state_dir_link = self.home / "state-dir-link"
        state_dir_link.symlink_to(outside_state_dir)
        state_via_link = state_dir_link / "receipts.json"

        prev = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(state_via_link),
        )
        before_recipient = vault_snapshot(self.recipient)
        real_eval = exchange._evaluate_mapped_recipient

        def eval_then_swap_state_link(*a, **kw):
            res = real_eval(*a, **kw)
            state_dir_link.unlink()
            state_dir_link.symlink_to(self.recipient / "vaults/team/ops")
            return res

        ack_args = Mock(
            root=str(self.recipient),
            actor="person:dana",
            owners=[],
            binary=str(BINARY),
            mappings=str(self.mappings_path),
            notice=str(n2_path),
            state=str(state_via_link),
            token=prev["ack_token"],
        )
        with patch.object(exchange, "_evaluate_mapped_recipient", side_effect=eval_then_swap_state_link):
            code, acked = exchange.run_ack(ack_args)
        self.assertEqual(code, 0)
        self.assertEqual(acked["status"], "acknowledged")
        self.assertTrue((outside_state_dir / "receipts.json").exists())
        self.assertFalse((self.recipient / "vaults/team/ops/receipts.json").exists())
        self.assertEqual(vault_snapshot(self.recipient), before_recipient)

        # Part B: swap directory symlink during `publish --out`.
        outside_pub_dir = self.home / "outside-pub"
        outside_pub_dir.mkdir(mode=0o700)
        pub_dir_link = self.home / "pub-dir-link"
        pub_dir_link.symlink_to(outside_pub_dir)
        out_via_link = pub_dir_link / "emitted.json"

        before_origin = vault_snapshot(self.origin)
        real_build = exchange._build_publish_payload

        def build_then_swap_pub_link(*a, **kw):
            res = real_build(*a, **kw)
            pub_dir_link.unlink()
            pub_dir_link.symlink_to(self.origin / "vaults/team/pub")
            return res

        pub_args = Mock(
            root=str(self.origin),
            actor="person:clara",
            owners=[],
            binary=str(BINARY),
            origin_id=ORIGIN_ID,
            stable_ref=STABLE_REF,
            line=l2_ref,
            explanation="Thermal limit lowered to 35 C.",
            salt_file=None,
            historical=False,
            out=str(out_via_link),
            confirm=pub_prev["confirmation"],
        )
        with patch.object(exchange, "_build_publish_payload", side_effect=build_then_swap_pub_link):
            code, written = exchange.run_publish(pub_args)
        self.assertEqual(code, 0)
        self.assertEqual(written["status"], "written")
        self.assertTrue((outside_pub_dir / "emitted.json").exists())
        self.assertFalse((self.origin / "vaults/team/pub/emitted.json").exists())
        self.assertEqual(vault_snapshot(self.origin), before_origin)

    def assert_recipient_unavailable(self, result):
        self.assertEqual(result, {
            "status": "unavailable",
            "authority": "advisory_only",
            "remote_authority_claimed": False,
            "vault_writes": 0,
            "complete": False,
            "local_refs_checked": False,
            "affected_refs": None,
        })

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

        # Hard-linked lock file pointing at a 0644 vault note MUST NOT chmod or touch it!
        vault_note = self.recipient / "vaults/team/ops/external/cedar.md"
        vault_note.chmod(0o644)
        before_vault = vault_snapshot(self.recipient)
        hardlink_state = self.home / "hardlink-state.json"
        hardlink_lock = self.home / "hardlink-state.json.lock"
        os.link(vault_note, hardlink_lock)
        try:
            hl_res = self.run_cli(
                "ack",
                "--root", str(self.recipient),
                "--as", "person:dana",
                "--mappings", str(self.mappings_path),
                "--notice", str(n2_path),
                "--state", str(hardlink_state),
                "--token", "sha256:" + "0" * 64,
                code=2,
            )
            self.assert_recipient_unavailable(hl_res)
            self.assertEqual(stat.S_IMODE(vault_note.stat().st_mode), 0o644)
            self.assertEqual(vault_snapshot(self.recipient), before_vault)
        finally:
            hardlink_lock.unlink(missing_ok=True)
            vault_note.chmod(0o600)

        # The private mode alone is insufficient. A second link must still block the lock.
        os.link(vault_note, hardlink_lock)
        try:
            self.assert_recipient_unavailable(self.run_cli(
                "ack", "--root", str(self.recipient), "--as", "person:dana",
                "--mappings", str(self.mappings_path), "--notice", str(n2_path),
                "--state", str(hardlink_state), "--token", prev["ack_token"], code=2,
            ))
            self.assertFalse(hardlink_state.exists())
        finally:
            hardlink_lock.unlink()

        # FIFO at --notice or state lock path fails fast without hanging!
        fifo_notice = self.home / "notice.fifo"
        os.mkfifo(fifo_notice)
        fifo_res = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(fifo_notice),
            code=2,
            timeout=5,
        )
        self.assert_recipient_unavailable(fifo_res)

        fifo_state = self.home / "fifo-state.json"
        fifo_state.write_text(json.dumps({"schema": exchange.STATE_SCHEMA, "profiles": {}}), encoding="utf-8")
        fifo_state.chmod(0o600)
        os.mkfifo(self.home / "fifo-state.json.lock")
        fifo_lock_res = self.run_cli(
            "preview",
            "--root", str(self.recipient),
            "--as", "person:dana",
            "--mappings", str(self.mappings_path),
            "--notice", str(n2_path),
            "--state", str(fifo_state),
            code=2,
            timeout=5,
        )
        self.assert_recipient_unavailable(fifo_lock_res)

        # Locally supersede R1 and add a new dependent pointing at the local supersession.
        r1_v2_id, self.r1_cs, _ = append_obs(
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
        qa_id, _, _ = append_obs(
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
        self.assert_recipient_unavailable(corrupt)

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
        self.assert_recipient_unavailable(bad_seq_state)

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
        self.assert_recipient_unavailable(loose)

    def test_ack_rechecks_mapping_after_lock_and_binds_recipient_principal(self):
        notice_path = self.home / "notice.json"
        notice = make_synthetic_notice(2, "rev:" + "1" * 16, self.base_ref["revision"])
        notice_path.write_text(json.dumps(notice), encoding="utf-8")
        common = [
            "--as", "person:dana", "--mappings", str(self.mappings_path),
            "--notice", str(notice_path), "--state", str(self.state_path),
        ]
        self.assert_recipient_unavailable(self.run_cli(
            "preview", "--root", str(self.home / "absent"), *common, code=2,
        ))
        common.extend(["--root", str(self.recipient)])
        full = self.mappings_path.read_bytes()
        entries = json.loads(full)["mappings"]
        entries[0]["local_refs"] = [self.r1_ref]
        self.write_mappings(entries)
        preview = self.run_cli("preview", *common)
        args = exchange.build_parser().parse_args([
            "ack", *common, "--binary", str(BINARY), "--token", preview["ack_token"],
        ])
        real_flock = exchange.fcntl.flock

        def acquire_after_edit(fd, operation):
            self.assertEqual(operation, exchange.fcntl.LOCK_EX)
            self.mappings_path.write_bytes(full)
            real_flock(fd, operation)

        with patch.object(exchange.fcntl, "flock", side_effect=acquire_after_edit):
            code, result = exchange.run_ack(args)
        self.assertEqual((code, result["status"]), (1, "stale_token"))
        self.assertFalse(self.state_path.exists())

        self.write_mappings(entries)
        real_inspect = exchange.inspect_mapping_refs

        def edit_during_verification(*a, **kw):
            result = real_inspect(*a, **kw)
            self.mappings_path.write_bytes(full)
            return result

        with patch.object(exchange, "inspect_mapping_refs", side_effect=edit_during_verification):
            code, result = exchange.run_ack(args)
        self.assertEqual((code, result["status"]), (1, "stale_token"))
        self.assertFalse(self.state_path.exists())

        with patch.object(exchange, "MAX_GRAPH_LINES", 1):
            code, limited = exchange.run_preview(args)
        self.assertEqual((code, limited["status"]), (2, "incomplete"))
        self.assertTrue(limited["local_refs_checked"])
        self.assertFalse(limited["complete"])
        self.assertNotIn("ack_token", limited)
        self.assertEqual(limited["affected_refs"][0], {
            "ref": self.r1_ref, "status": "unavailable", "dependents": None,
        })
        self.assertEqual(limited["affected_refs"][1]["dependents"], [])

        original = self.run_cli("preview", *common)
        cfg = self.recipient / "exograph.toml"
        saved = cfg.read_text(encoding="utf-8")
        cfg.write_text(saved.replace("kestrel-ops", "second-ops"), encoding="utf-8")
        stale = self.run_cli("ack", *common, "--token", original["ack_token"], code=1)
        self.assertEqual(stale["status"], "stale_token")
        self.assertFalse(self.state_path.exists())
        second = self.run_cli("preview", *common)
        self.assertEqual(second["affected_refs"], original["affected_refs"])
        self.assertNotEqual(second["ack_token"], original["ack_token"])
        self.run_cli("ack", *common, "--token", second["ack_token"])
        self.assertEqual(self.run_cli("preview", *common)["delivery"], "duplicate")
        cfg.write_text(saved, encoding="utf-8")
        self.assertEqual(self.run_cli("preview", *common), original)

        # A change during verification also invalidates the entire pass.
        with patch.object(exchange, "verify_status", side_effect=[
            (set(), "kestrel-ops"), (set(), "second-ops"),
        ]):
            with self.assertRaises(exchange.Unavailable):
                exchange.single_mapping_pass(Mock(), [], "kestrel-ops")

    def test_run_ack_resolves_root_identity_once(self):
        _, l2_ref = self.add_correction_l2(endorse=True)
        n2_path = self.home / "notice-2.json"
        self.emit_notice(l2_ref, "Thermal limit lowered to 35 C.", n2_path)

        other_root = self.home / "other-recipient"
        other_root.mkdir()
        root_link = self.home / "recipient-link"
        root_link.symlink_to(self.recipient)
        _, identity_a = exchange.resolve_root_identity(self.recipient, ["person:dana"])
        _, identity_b = exchange.resolve_root_identity(other_root, ["person:dana"])
        profile_a = exchange.receipt_profile(identity_a, "kestrel-ops")
        profile_b = exchange.receipt_profile(identity_b, "kestrel-ops")
        self.assertNotEqual(profile_a, profile_b)

        prev = self.run_cli(
            "preview", "--root", str(root_link), "--as", "person:dana",
            "--mappings", str(self.mappings_path), "--notice", str(n2_path), "--state", str(self.state_path),
        )
        real_eval = exchange._evaluate_mapped_recipient

        def eval_then_swap(*a, **kw):
            res = real_eval(*a, **kw)
            root_link.unlink()
            root_link.symlink_to(other_root)
            return res

        args = Mock(
            root=str(root_link),
            actor="person:dana",
            owners=[],
            binary=str(BINARY),
            mappings=str(self.mappings_path),
            notice=str(n2_path),
            state=str(self.state_path),
            token=prev["ack_token"],
        )
        with patch.object(exchange, "_evaluate_mapped_recipient", side_effect=eval_then_swap):
            code, acked = exchange.run_ack(args)
        self.assertEqual(code, 0)
        self.assertEqual(acked["status"], "acknowledged")
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIn(profile_a, saved["profiles"])
        self.assertNotIn(profile_b, saved["profiles"])

    def test_contract_checked_prose_omitted_lines_and_line_budget(self):
        # contract-valid mocked responses (checked via mcp.check)
        # where prose-only note omits `lines`, testing both 63 non-obs dependents (passes: 64 total)
        # and 64 non-obs dependents (exceeds MAX_GRAPH_LINES=64 -> Unavailable).
        obs_row = "- [decision] Adopt external thermal threshold 50 C #stated (2026-01-20)"
        lid = exchange.compute_line_id(obs_row)
        note_text = f"# Cedar Threshold\n\n{obs_row}\n"
        note_cs = "sha256:" + hashlib.sha256(note_text.encode("utf-8")).hexdigest()
        start_key = ("team/ops", "external/cedar.md", lid)
        author = {
            "id": "deadbeef",
            "kind": "human",
            "actor": "person:dana",
            "chain": ["person:dana"],
            "owners": {},
            "identity_trust": "local",
            "origin": "record",
        }

        def run_with_prose_count(count, *, single_span=False):
            prose_lines = [f"Line {i} references [[Cedar Threshold#^{lid}]]." for i in range(1, count + 1)]
            prose_text = "# Runbook\n\n" + "\n".join(prose_lines) + "\n"
            prose_cs = "sha256:" + hashlib.sha256(prose_text.encode("utf-8")).hexdigest()

            edges = [
                {
                    "kind": "relation",
                    "name": "mentions",
                    "depth": 1,
                    "from": {
                        "vault": "team/ops",
                        "note": "runbook.md",
                        "checksum": prose_cs,
                        "lines": [i + 2, i + 2],
                    },
                    "to": {
                        "vault": "team/ops",
                        "note": "external/cedar.md",
                        "checksum": note_cs,
                        "lines": [3, 3],
                        "line_id": lid,
                    },
                }
                for i in range(1, count + 1)
            ]

            if single_span:
                edges = edges[:1]
                edges[0]["from"]["lines"] = [3, count + 2]

            def checked_must(tool, **kwargs):
                if tool == "read" and kwargs["note"] == "external/cedar.md":
                    reply = {
                        "loc": {"vault": "team/ops", "note": "external/cedar.md", "checksum": note_cs},
                        "text": note_text,
                        "truncated": False,
                        "vaults": ["team/ops"],
                        "lines": [
                            {
                                "loc": {
                                    "vault": "team/ops",
                                    "note": "external/cedar.md",
                                    "checksum": note_cs,
                                    "lines": [3, 3],
                                    "line_id": lid,
                                },
                                "category": "decision",
                                "provenance": "stated",
                                "author": author,
                                "written": "2026-01-20",
                                "valid": {"from": "2026-01-20"},
                                "sources": [],
                                "anchors": [],
                                "pointers": [],
                            }
                        ],
                    }
                elif tool == "read" and kwargs["note"] == "runbook.md":
                    # Deliberately omit `lines` to verify contract-valid prose-only reads succeed.
                    reply = {
                        "loc": {"vault": "team/ops", "note": "runbook.md", "checksum": prose_cs},
                        "text": prose_text,
                        "truncated": False,
                        "vaults": ["team/ops"],
                    }
                elif tool == "links":
                    reply = {"vaults": ["team/ops"], "more": False, "edges": edges}
                else:
                    raise AssertionError(f"unexpected call: {tool} {kwargs}")
                problems = mcp.check(tool, kwargs, True, reply)
                self.assertEqual(problems, [], f"contract violation in fixture: {problems}")
                return reply

            client = Mock()
            client.must.side_effect = checked_must
            return exchange.recipient_ref_snapshot(client, start_key, {"team/ops"}, {})

        # 1 mapped obs + 63 prose lines = 64 == MAX_GRAPH_LINES -> succeeds!
        ok_res, _ = run_with_prose_count(exchange.MAX_GRAPH_LINES - 1)
        self.assertEqual(len(ok_res["dependents"]), exchange.MAX_GRAPH_LINES - 1)

        # 1 mapped obs + 64 prose lines = 65 > MAX_GRAPH_LINES -> fails closed!
        with self.assertRaises(exchange.Unavailable):
            run_with_prose_count(exchange.MAX_GRAPH_LINES)
        ok_span, _ = run_with_prose_count(exchange.MAX_GRAPH_LINES - 1, single_span=True)
        self.assertEqual(len(ok_span["dependents"]), 1)
        with self.assertRaises(exchange.Unavailable):
            run_with_prose_count(exchange.MAX_GRAPH_LINES, single_span=True)

    def test_full_mapping_double_snapshot_catches_mid_pass_change(self):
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
            merged, revs = exchange.inspect_mapping_refs(Mock(), [ref_a, ref_b], "kestrel-ops")
        self.assertEqual(
            merged[0],
            {"ref": exchange.format_ref(ref_a), "status": "unavailable", "dependents": None},
        )
        self.assertEqual(merged[1], ok_b)
        self.assertEqual(revs, [("team/ops", "b.md", "sha256:2")])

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
