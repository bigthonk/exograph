"""Replay real local MCP calls in a disposable HOME. No model or network."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import watch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BINARY = os.environ.get("EXOGRAPH", REPO / "rattle/rust/target/debug/exograph")
REFUNDS = "team/harbor:decisions/harbor-refunds.md#^0ca6a6b41913"
COURIER = "team/harbor:decisions/harbor-refunds.md#^f746d9d115f5"


def line_id(row):
    return hashlib.sha256(row.removeprefix("- ").encode()).hexdigest()[:12]


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        self.root = self.home / "root"
        shutil.copytree(REPO / "eval/briefing/root", self.root)
        self.vault = self.root / "vaults/team/harbor"
        self.note = self.vault / "decisions/harbor-refunds.md"
        self.state = self.home / ".exograph-decision-watch" / "watches.json"
        # Stop the briefing fixture just before Alice records the February call.
        before, self.late = self.note.read_text().rsplit("- [supersedes]", 1)
        self.note.write_text(before)
        self.sync()

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL)

    def run_cli(self, *args, caller="person:alice", owner=None, root=None, binary=BINARY, code=0):
        owners = ["--for", owner] if owner else []
        proc = subprocess.run([sys.executable, HERE / "watch.py", "--root", root or self.root,
                               "--binary", binary, "--as", caller, *owners, *args],
                              text=True, capture_output=True, env=self.env, timeout=30)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def poll(self, **kwargs):
        item, = self.run_cli("poll", **kwargs)["watches"]
        return item

    def start(self, ref):
        watch = self.run_cli("add", ref)["id"]
        item = self.poll()
        self.assertEqual(item["id"], watch)
        self.assertEqual(item["status"], "initial")
        self.run_cli("ack", item["ack"])
        self.assertEqual(self.poll()["status"], "quiet")
        return watch

    def append(self, path, row):
        with path.open("a") as f:
            f.write(row + "\n")
        self.sync()

    def test_briefing_1_3_4_late_dependent_change_and_explicit_ack(self):
        row = "- [decision] Escalate above [[Harbor refunds#^0ca6a6b41913]] #stated (2026-02-03)"
        policy = self.vault / "desk.md"
        self.append(policy, "# Desk\n" + row)
        self.start("team/harbor:desk.md#^" + line_id(row))
        original = policy.read_bytes()
        # Even a correction in the same note is irrelevant if it touches only the supplier.
        self.append(self.note, "- [supersedes] New boxes [[Harbor refunds#^e30d5c67b961]] #stated")
        self.assertEqual(self.poll()["status"], "quiet")
        self.append(self.note, "- [supersedes]" + self.late.rstrip())
        self.assertEqual(policy.read_bytes(), original)
        result = self.poll()
        self.assertEqual(result["status"], "changed")
        diff, = result["changes"]
        self.assertEqual((diff["kind"], diff["target"]), ("replacement", REFUNDS))
        self.assertEqual((diff["written"], diff["from"]), ("2026-03-10", "2026-02-16"))
        self.assertIn("80 euros", diff["excerpt"])
        self.assertNotIn("boxes", json.dumps(result))
        self.assertEqual(self.poll(), result)
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.poll(), result)
        self.run_cli("ack", result["ack"])
        self.assertEqual(self.poll()["status"], "quiet")

    def test_cross_note_dispute_then_withdrawal_cannot_ack_unseen_change(self):
        self.start(REFUNDS)
        review = self.vault / "review.md"
        dispute = "- [contradiction] Wrong limit [[Harbor refunds#^0ca6a6b41913]] #inferred"
        self.append(review, "# Review\n" + dispute)
        pending = self.poll()
        self.assertEqual(pending["changes"][0]["kind"], "dispute")
        self.assertEqual(pending["changes"][0]["provenance"], "inferred")
        self.append(review, f"- [supersedes] Withdrawn: wrong currency [[Review#^{line_id(dispute)}]] #stated")
        before = self.state.read_bytes()
        self.run_cli("ack", pending["ack"], code=1)
        self.assertEqual(self.state.read_bytes(), before)
        changed = self.poll()
        self.assertCountEqual([d["kind"] for d in changed["changes"]], ["dispute", "withdrawal"])
        self.run_cli("ack", changed["ack"])
        self.assertEqual(self.poll()["status"], "quiet")
        self.assertNotIn(b"currency", self.state.read_bytes())

    def test_outage_revocation_and_missing_data_never_ack_or_leak(self):
        watch = self.start(REFUNDS)
        self.append(self.note, "- [supersedes]" + self.late.rstrip())
        pending = self.poll()
        before = self.state.read_bytes()

        def unavailable(**kwargs):
            for args in (("poll",), ("ack", pending["ack"])):
                out = self.run_cli(*args, code=1, **kwargs)
                self.assertIn("unavailable", json.dumps(out))
                self.assertNotIn("refund", json.dumps(out))
                self.assertNotIn("harbor", json.dumps(out))
                self.assertNotIn("euros", json.dumps(out))
                self.assertEqual(self.state.read_bytes(), before)

        unavailable(binary=self.home / "offline")
        config = self.root / "exograph.toml"
        original = config.read_text()
        config.write_text(original.replace('["harbor"]', '[]'))
        unavailable()
        self.assertEqual(self.run_cli("add", REFUNDS, code=1), {"status": "unavailable"})
        config.write_text(original)
        text = self.note.read_text()
        self.note.write_text("# Other\n")
        self.sync()
        unavailable()
        self.note.write_text(text)
        self.sync()
        self.assertEqual(self.poll(), pending)
        self.run_cli("ack", pending["ack"])
        self.run_cli("remove", watch)
        self.assertEqual(self.run_cli("poll")["status"], "empty")

    def test_cursors_are_per_root_and_caller_chain(self):
        self.start(COURIER)
        other = self.home / "other"
        shutil.copytree(self.root, other)
        for kwargs in (dict(root=other), dict(caller="agent:scout", owner="person:alice")):
            self.assertEqual(self.run_cli("poll", **kwargs)["status"], "empty")
            self.run_cli("add", COURIER, **kwargs)
            initial = self.poll(**kwargs)
            self.assertEqual(initial["status"], "initial")
            self.run_cli("ack", initial["ack"], code=1)
        self.assertEqual(self.run_cli("poll", caller="agent:scout")["status"], "empty")
        self.assertEqual(self.poll()["status"], "quiet")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_partial_access_returns_only_available_changes(self):
        team = self.start(REFUNDS)
        org = self.root / "vaults/org"
        org.mkdir(exist_ok=True)
        row = "- [decision] Print receipts #stated"
        self.append(org / "all.md", row)
        public = self.run_cli("add", "org:all.md#^" + line_id(row))["id"]
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('["harbor"]', '[]'))
        result = self.run_cli("poll", code=1)
        self.assertEqual(result["status"], "unavailable")
        by_id = {item["id"]: item for item in result["watches"]}
        self.assertEqual(by_id[team], {"id": team, "status": "unavailable"})
        self.run_cli("ack", by_id[public]["ack"])
        self.assertNotIn("harbor", json.dumps(result))

    def test_one_damaged_entry_does_not_silence_another_watch(self):
        healthy = self.start(REFUNDS)
        damaged = self.run_cli("add", COURIER)["id"]
        state = json.loads(self.state.read_bytes())
        watches, = state.values()
        entry = watches[damaged]
        for fields in ({}, {"seen": ""}, {"seen": {}}, {"seen": [None]}):
            with self.subTest(fields=fields):
                watches[damaged] = {"ref": entry["ref"], **fields}
                self.state.write_text(json.dumps(state))
                items = self.run_cli("poll", code=1)["watches"]
                self.assertEqual({i["id"]: i["status"] for i in items},
                                 {healthy: "quiet", damaged: "unavailable"})
                self.assertEqual(self.state.read_text(), json.dumps(state))

    def test_repeated_dependency_and_an_unresolved_copy(self):
        pointer = "[[Harbor refunds#^0ca6a6b41913]]"
        row = f"- [decision] Apply {pointer} unless {pointer} is waived #stated"
        path = self.vault / "two.md"
        self.append(path, row)
        self.start("team/harbor:two.md#^" + line_id(row))
        self.append(self.note, "- [supersedes]" + self.late.rstrip())
        self.assertEqual(len(self.poll()["changes"]), 1)
        broken = row.replace("unless [[Harbor refunds", "unless [[Missing")
        self.append(path, broken + "\n" + broken)
        self.run_cli("add", "team/harbor:two.md#^" + line_id(broken), code=1)

    def test_a_correction_disappearing_is_not_a_withdrawal(self):
        self.start(COURIER)
        shipping = self.vault / "decisions/harbor-shipping.md"
        shipping.unlink()
        self.sync()
        self.assertEqual(self.poll(code=1)["status"], "unavailable")

    def test_storage_limits_and_duplicate_add_keep_the_old_cursor(self):
        self.start(REFUNDS)
        before = self.state.read_bytes()
        self.run_cli("add", REFUNDS, code=1)
        with patch.dict(os.environ, self.env), patch.object(watch, "MAX_STATE", len(before)):
            with self.assertRaises(watch.record.Stop):
                with watch.local_state() as state:
                    state["extra"] = {}
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.poll()["status"], "quiet")

    def test_budget_and_partial_pages_fail_closed(self):
        for cut in (False, True):
            client = Mock()
            client.must.return_value = {"vaults": ["team/harbor"], "edges": [], "more": True,
                                        "cursor": "next", "cut": cut}
            with self.assertRaises(watch.record.Stop):
                list(watch.relations(client, watch.parse(REFUNDS)))
            self.assertEqual(client.must.call_count, 1 if cut else 8)

    def test_watch_and_graph_limits_keep_the_old_state(self):
        self.start(REFUNDS)
        before = self.state.read_bytes()
        args = Mock(root=self.root, actor="person:alice", owners=[], binary=BINARY, command="add", ref=COURIER)
        for limit, value in (("MAX_WATCHES", 1), ("MAX_LINES", 1), ("MAX_CHANGES", 0)):
            with self.subTest(limit=limit), patch.object(watch, limit, value), patch.dict(os.environ, self.env):
                with self.assertRaises(watch.record.Stop):
                    with watch.local_state() as state:
                        watch.run(args, state)
                self.assertEqual(self.state.read_bytes(), before)

    def test_skipped_files_and_bad_config_block_reads(self):
        client = Mock(chain=["person:alice"])
        for unreadable, oversize, error in ((1, 0, ""), (0, 1, ""), (0, 0, "config error")):
            client.must.return_value = {
                "server": {"chain": client.chain, "vaults": ["org"], "config_error": error},
                "vault": {"skipped": {"unreadable": unreadable, "oversize": oversize}},
            }
            with self.assertRaises(watch.record.Stop):
                watch.readable_vaults(client)

    def test_preempted_plan_and_reordered_lines(self):
        plan = "- [decision] @effective:2027-02-01 Deliver by boat #stated"
        path = self.vault / "route.md"
        self.append(path, "# Route\n" + plan)
        self.start("team/harbor:route.md#^" + line_id(plan))
        self.append(path, plan)  # identical copies are a single target
        path.write_text("\n" + path.read_text())
        self.sync()
        self.assertEqual(self.poll()["status"], "quiet")
        self.append(path, f"- [supersedes] @effective:2027-01-01 Walk [[Route#^{line_id(plan)}]] #stated")
        item, = self.poll()["changes"]
        self.assertEqual(item["kind"], "withdrawal")

    def test_truncated_and_unresolved_are_not_quiet(self):
        self.start(REFUNDS)
        before = self.state.read_bytes()
        self.append(self.note, "padding\n" * 2001)
        self.assertEqual(self.poll(code=1)["status"], "unavailable")
        self.assertEqual(before, self.state.read_bytes())
        row = "- [decision] Based on [[Absent#^000000000000]] #stated"
        self.append(self.vault / "lost.md", row)
        self.run_cli("add", "team/harbor:lost.md#^" + line_id(row), code=1)
        self.assertEqual(before, self.state.read_bytes())


if __name__ == "__main__":
    unittest.main()
