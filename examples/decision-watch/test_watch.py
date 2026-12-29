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

    def sync(self, root=None, env=None):
        subprocess.run([BINARY, "sync", "--root", root or self.root, "--no-fetch"],
                       env=env or self.env, check=True, stdout=subprocess.DEVNULL)

    def run_cli(self, *args, caller="person:alice", owner=None, root=None, binary=BINARY, env=None, code=0):
        owners = ["--for", owner] if owner else []
        proc = subprocess.run([sys.executable, HERE / "watch.py", "--root", root or self.root,
                               "--binary", binary, "--as", caller, *owners, *args],
                              text=True, capture_output=True, env=env or self.env, timeout=30)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def make_client(self, organisation=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        env = dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        root = home / "root"
        shutil.copytree(self.root, root)
        if organisation is not None:
            config = root / "exograph.toml"
            config.write_text(config.read_text().replace('organisation = "harbor-works"',
                                                         f'organisation = "{organisation}"'))
            shutil.rmtree(root / "index", ignore_errors=True)
            self.sync(root=root, env=env)
        state = home / ".exograph-decision-watch" / "watches.json"
        return home, root, env, state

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
        cases = [
            {"principal": entry["principal"], "ref": entry["ref"]},
            {"principal": entry["principal"], "ref": entry["ref"], "seen": ""},
            {"principal": entry["principal"], "ref": entry["ref"], "seen": {}},
            {"principal": entry["principal"], "ref": entry["ref"], "seen": [None]},
            {"ref": entry["ref"], "seen": []},
        ]
        for broken in cases:
            with self.subTest(broken=broken):
                watches[damaged] = broken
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

    def test_bind_legacy_watches_preserves_divergent_acknowledgements(self):
        self.append(self.note, "- [supersedes]" + self.late.rstrip())
        _, root_b, env_b, state_b = self.make_client()
        dest = dict(root=root_b, env=env_b)
        source_id, dest_id = "0123456789abcdef", "abcdef0123456789"
        # Write the original two-field entries directly, including the fingerprints
        # a returning reader saved before and after the late correction.
        initial = watch.digest(["watch", REFUNDS, None])
        replacement = REFUNDS.split("#")[0] + "#^" + line_id("- [supersedes]" + self.late.rstrip())
        corrected = watch.digest(["replacement", replacement, REFUNDS])

        def legacy(root, state, ident, seen):
            info = root.stat()
            profile = watch.digest([str(root.resolve()), info.st_dev, info.st_ino, ["person:alice"]])
            state.parent.mkdir(mode=0o700)
            entry = {"ref": REFUNDS, "seen": sorted(seen)}
            state.write_text(json.dumps({profile: {ident: entry}}))
            return entry

        old = legacy(self.root, self.state, source_id, [initial])
        new = legacy(root_b, state_b, dest_id, [initial, corrected])
        for ident, state, entry, kwargs in ((source_id, self.state, old, {}),
                                            (dest_id, state_b, new, dest)):
            before = state.read_bytes()
            self.assertEqual(self.poll(code=1, **kwargs), {"id": ident, "status": "unavailable"})
            preview = self.run_cli("bind", ident, **kwargs)
            self.assertEqual(preview, {"status": "preview", "id": ident, "ref": REFUNDS,
                                       "principal": "harbor-works", "digest": preview["digest"]})
            self.assertEqual(self.run_cli("bind", ident, "--approve", "bad", code=1, **kwargs),
                             {"status": "stale"})
            self.assertEqual(state.read_bytes(), before)
            result = self.run_cli("bind", ident, "--approve", preview["digest"], **kwargs)
            self.assertEqual(result["status"], "bound")
            self.assertNotIn("ack", result)
            watches, = json.loads(state.read_bytes()).values()
            self.assertEqual(watches, {ident: dict(entry, principal="harbor-works")})
            self.assertEqual(self.run_cli("bind", ident, code=1, **kwargs), {"status": "unavailable"})

        self.assertEqual(self.poll()["status"], "changed")
        transfer = self.home / "refunds.json"
        token = self.run_cli("export", source_id)["digest"]
        self.run_cli("export", source_id, "--out", transfer, "--approve", token)
        before = state_b.read_bytes()
        for _ in range(2):
            result = self.run_cli("import", transfer, "--approve", token, **dest)
            self.assertEqual((result["status"], result["id"]), ("unchanged", dest_id))
            self.assertEqual(state_b.read_bytes(), before)
        self.assertEqual(self.poll(**dest)["status"], "quiet")

    def test_bind_requires_live_scope_and_review_of_the_exact_entry(self):
        ident = self.run_cli("add", REFUNDS)["id"]
        data = json.loads(self.state.read_bytes())
        watches, = data.values()
        del watches[ident]["principal"]
        self.state.write_text(json.dumps(data))
        token = self.run_cli("bind", ident)["digest"]
        before = self.state.read_bytes()
        config = self.root / "exograph.toml"
        original = config.read_text()
        config.write_text(original.replace('["harbor"]', '[]'))
        for extra in ((), ("--approve", token)):
            self.assertEqual(self.run_cli("bind", ident, *extra, code=1), {"status": "unavailable"})
        config.write_text(original.replace('"harbor-works"', '"other-works"'))
        self.assertEqual(self.run_cli("bind", ident, "--approve", token, code=1), {"status": "stale"})
        self.assertEqual(self.state.read_bytes(), before)
        config.write_text(original)
        watches[ident]["seen"] = [watch.digest(["watch", REFUNDS, None])]
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("bind", ident, "--approve", token, code=1), {"status": "stale"})
        other = "0123456789abcdef"
        watches[other] = dict(watches[ident], principal="harbor-works")
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("bind", ident, code=1), {"status": "unavailable"})
        self.assertEqual(json.loads(self.state.read_bytes()), data)
        del watches[other]
        watches[ident]["seen"] = ["missing"]
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("bind", ident, code=1), {"status": "unavailable"})
        self.assertEqual(json.loads(self.state.read_bytes()), data)

    def test_local_organisation_is_not_a_transfer_identifier(self):
        _, root, env, _ = self.make_client(organisation="Harbor: Europe")
        dest = dict(root=root, env=env)
        ident = self.run_cli("add", REFUNDS, **dest)["id"]
        item = self.poll(**dest)
        self.assertEqual(self.run_cli("ack", item["ack"], **dest)["status"], "acknowledged")
        self.assertEqual(self.poll(**dest)["status"], "quiet")
        self.assertEqual(self.run_cli("export", ident, code=1, **dest), {"status": "unavailable"})

    def test_export_preserves_empty_directory(self):
        ident = self.start(REFUNDS)
        preview = self.run_cli("export", ident)
        dest = self.home / "out"
        dest.mkdir()
        output = dest / "refunds.json"
        victim = self.home / "empty"
        victim.mkdir(mode=0o700)
        inode = victim.stat().st_ino
        real_mkdir = os.mkdir

        def replace_stage(name, mode=0o777, *, dir_fd=None):
            real_mkdir(name, mode, dir_fd=dir_fd)
            os.rmdir(name, dir_fd=dir_fd)
            victim.rename(dest / name)

        with patch.object(watch.os, "mkdir", side_effect=replace_stage):
            watch.write_transfer(str(output), preview["definition"], self.state.parent)
        self.assertEqual(victim.stat().st_ino, inode)
        self.assertEqual(list(victim.iterdir()), [])
        self.assertEqual(json.loads(output.read_text()), preview["definition"])

    def test_export_reports_success_even_if_unlink_is_forbidden(self):
        ident = self.start(REFUNDS)
        preview = self.run_cli("export", ident)
        dest = self.home / "out"
        dest.mkdir()
        output = dest / "refunds.json"
        args = Mock(root=self.root, actor="person:alice", owners=[], binary=BINARY,
                    command="export", id=ident, out=str(output), approve=preview["digest"])
        with patch.dict(os.environ, self.env), watch.local_state() as state:
            with patch.object(watch.os, "unlink", side_effect=PermissionError):
                result = watch.run(args, state)
        self.assertEqual(result["status"], "exported")
        self.assertEqual(list(dest.iterdir()), [output])
        self.assertEqual(json.loads(output.read_text()), preview["definition"])

        # An unsupported filesystem cannot leave a partial export.
        with patch.object(watch.os, "link", side_effect=OSError):
            with self.assertRaises(OSError):
                watch.write_transfer(str(dest / "other.json"), preview["definition"], self.state.parent)
        self.assertEqual(list(dest.iterdir()), [output])

    def test_transfer_export_import_twice_and_poll_after_correction(self):
        source_id = self.start(REFUNDS)
        source_state = self.state.read_bytes()
        preview = self.run_cli("export", source_id)
        self.assertEqual(preview["status"], "preview")
        self.assertEqual(preview["id"], source_id)
        self.assertEqual(preview["definition"], {
            "version": 1,
            "kind": "exograph-decision-watch-definition",
            "principal": "harbor-works",
            "vault": "team/harbor",
            "note": "decisions/harbor-refunds.md",
            "line_id": "0ca6a6b41913",
        })
        self.assertEqual(preview["excluded"],
                         ["acknowledgements", "local_id", "machine_paths", "note_bodies", "secrets"])
        preview_text = json.dumps(preview)
        for forbidden in (str(self.home), str(self.root), "50 euros", "80 euros", "seen"):
            self.assertNotIn(forbidden, preview_text)
        self.assertEqual(self.state.read_bytes(), source_state)

        transfer = self.home / "refunds.watch.json"
        self.assertEqual(
            self.run_cli("export", source_id, "--out", transfer, "--approve", "bad", code=1),
            {"status": "stale"},
        )
        self.assertFalse(transfer.exists())

        exported = self.run_cli("export", source_id, "--out", transfer, "--approve", preview["digest"])
        self.assertEqual(exported["status"], "exported")
        self.assertEqual(exported["digest"], preview["digest"])
        self.assertNotIn(str(self.home), json.dumps(exported))
        self.assertEqual(transfer.stat().st_mode & 0o777, 0o600)
        written = transfer.read_text()
        self.assertEqual(json.loads(written), preview["definition"])
        for forbidden in (str(self.home), str(self.root), source_id, "50 euros", "seen"):
            self.assertNotIn(forbidden, written)
        # Never overwrite an existing export file.
        self.assertEqual(
            self.run_cli("export", source_id, "--out", transfer, "--approve", preview["digest"], code=1),
            {"status": "unavailable"},
        )
        self.assertEqual(transfer.read_text(), written)

        home_b, root_b, env_b, state_b = self.make_client()
        imp_preview = self.run_cli("import", transfer, root=root_b, env=env_b)
        self.assertEqual(imp_preview["status"], "preview")
        self.assertEqual(imp_preview["action"], "add")
        self.assertEqual(imp_preview["digest"], preview["digest"])
        self.assertIsNone(imp_preview["existing_id"])
        self.assertFalse(imp_preview["transfers_ack"])
        self.assertTrue(imp_preview["requires_poll"])
        self.assertNotIn("ack", imp_preview)
        self.assertNotIn("50 euros", json.dumps(imp_preview))
        self.assertNotIn(str(home_b), json.dumps(imp_preview))
        self.assertNotIn(str(self.home), json.dumps(imp_preview))
        self.assertFalse(state_b.exists())

        self.assertEqual(
            self.run_cli("import", transfer, "--approve", "bad", root=root_b, env=env_b, code=1),
            {"status": "stale"},
        )
        self.assertFalse(state_b.exists())

        first = self.run_cli("import", transfer, "--approve", imp_preview["digest"], root=root_b, env=env_b)
        self.assertEqual(first["status"], "imported")
        self.assertEqual(first["ref"], REFUNDS)
        self.assertEqual(state_b.stat().st_mode & 0o777, 0o600)
        saved_after_first = state_b.read_bytes()
        entries_b, = json.loads(saved_after_first).values()
        self.assertEqual(entries_b[first["id"]],
                         {"principal": "harbor-works", "ref": REFUNDS, "seen": []})

        second = self.run_cli("import", transfer, "--approve", imp_preview["digest"], root=root_b, env=env_b)
        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(second["id"], first["id"])
        self.assertTrue(second["requires_poll"])
        self.assertEqual(state_b.read_bytes(), saved_after_first)

        # Even if destination acknowledged the initial state, a new correction makes re-import
        # report requires_poll: True while leaving local state untouched.
        first_poll = self.poll(root=root_b, env=env_b)
        self.assertEqual(first_poll["status"], "initial")
        self.assertEqual(self.run_cli("ack", first_poll["ack"], root=root_b, env=env_b)["status"],
                         "acknowledged")
        self.assertFalse(self.run_cli("import", transfer, root=root_b, env=env_b)["requires_poll"])

        note_b = root_b / "vaults/team/harbor/decisions/harbor-refunds.md"
        with note_b.open("a") as f:
            f.write("- [supersedes]" + self.late.rstrip() + "\n")
        self.sync(root=root_b, env=env_b)

        before_changed_import = state_b.read_bytes()
        changed_reimport = self.run_cli("import", transfer, "--approve", imp_preview["digest"],
                                        root=root_b, env=env_b)
        self.assertEqual(changed_reimport["status"], "unchanged")
        self.assertTrue(changed_reimport["requires_poll"])
        self.assertEqual(state_b.read_bytes(), before_changed_import)

        polled = self.poll(root=root_b, env=env_b)
        self.assertEqual(polled["id"], first["id"])
        self.assertEqual(polled["status"], "changed")
        self.assertEqual([item["kind"] for item in polled["changes"]], ["replacement"])
        self.assertEqual(self.run_cli("ack", polled["ack"], root=root_b, env=env_b)["status"], "acknowledged")
        self.assertEqual(self.poll(root=root_b, env=env_b)["status"], "quiet")

        # Re-importing after destination acknowledged a newer revision keeps local state intact
        # and reports requires_poll: False because destination is quiet.
        acked_state = state_b.read_bytes()
        keep_preview = self.run_cli("import", transfer, root=root_b, env=env_b)
        self.assertEqual(keep_preview["action"], "keep")
        self.assertEqual(keep_preview["existing_id"], first["id"])
        self.assertFalse(keep_preview["requires_poll"])
        third = self.run_cli("import", transfer, "--approve", imp_preview["digest"], root=root_b, env=env_b)
        self.assertEqual(third["status"], "unchanged")
        self.assertEqual(third["id"], first["id"])
        self.assertFalse(third["requires_poll"])
        self.assertEqual(state_b.read_bytes(), acked_state)
        self.assertEqual(self.poll(root=root_b, env=env_b)["status"], "quiet")

    def test_transfer_preserves_newer_local_ack_and_destination_caller_scope(self):
        source_id = self.start(REFUNDS)
        transfer = self.home / "refunds.watch.json"
        digest = self.run_cli("export", source_id)["digest"]
        self.run_cli("export", source_id, "--out", transfer, "--approve", digest)

        _, root_b, env_b, state_b = self.make_client()
        note_b = root_b / "vaults/team/harbor/decisions/harbor-refunds.md"
        with note_b.open("a") as f:
            f.write("- [supersedes]" + self.late.rstrip() + "\n")
        self.sync(root=root_b, env=env_b)
        local_id = self.run_cli("add", REFUNDS, root=root_b, env=env_b)["id"]
        initial = self.poll(root=root_b, env=env_b)
        self.run_cli("ack", initial["ack"], root=root_b, env=env_b)
        newer_state = state_b.read_bytes()

        # Importing from an older client must not overwrite destination's newer acknowledgement.
        out = self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b)
        self.assertEqual(out["status"], "unchanged")
        self.assertEqual(out["id"], local_id)
        self.assertEqual(state_b.read_bytes(), newer_state)
        self.assertEqual(self.poll(root=root_b, env=env_b)["status"], "quiet")

        # An authorized agent acting for Alice resolves the watch in its own scope with empty acks.
        scout_imp = self.run_cli("import", transfer, "--approve", digest,
                                 caller="agent:scout", owner="person:alice", root=root_b, env=env_b)
        self.assertEqual(scout_imp["status"], "imported")
        scout_poll = self.poll(caller="agent:scout", owner="person:alice", root=root_b, env=env_b)
        self.assertEqual(scout_poll["status"], "initial")

        # Acting as itself without --for, scout cannot read team/harbor and gets unavailable.
        before = state_b.read_bytes()
        for extra in ((), ("--approve", digest)):
            denied = self.run_cli("import", transfer, *extra, caller="agent:scout",
                                  root=root_b, env=env_b, code=1)
            self.assertEqual(denied, {"status": "unavailable"})
            self.assertEqual(state_b.read_bytes(), before)

    def test_transfer_colliding_vault_name_is_rejected(self):
        source_id = self.start(REFUNDS)
        transfer = self.home / "refunds.watch.json"
        digest = self.run_cli("export", source_id)["digest"]
        self.run_cli("export", source_id, "--out", transfer, "--approve", digest)

        # Different organisation with the exact same vault name, note path and line ID.
        _, other_root, other_env, other_state = self.make_client(organisation="other-works")
        for extra in ((), ("--approve", digest)):
            res = self.run_cli("import", transfer, *extra, root=other_root, env=other_env, code=1)
            self.assertEqual(res, {"status": "scope_mismatch"})
            self.assertFalse(other_state.exists())

        # Even if the colliding organisation already watches that ref locally, scope mismatch still wins.
        other_id = self.run_cli("add", REFUNDS, root=other_root, env=other_env)["id"]
        before = other_state.read_bytes()
        res = self.run_cli("import", transfer, "--approve", digest, root=other_root, env=other_env, code=1)
        self.assertEqual(res, {"status": "scope_mismatch"})
        self.assertEqual(other_state.read_bytes(), before)

        # Export an other-works definition, then change self.root's organisation in place to other-works.
        other_digest = self.run_cli("export", other_id, root=other_root, env=other_env)["digest"]
        other_transfer = self.home / "other.watch.json"
        self.run_cli("export", other_id, "--out", other_transfer, "--approve", other_digest,
                     root=other_root, env=other_env)
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('organisation = "harbor-works"',
                                                     'organisation = "other-works"'))
        shutil.rmtree(self.root / "index", ignore_errors=True)
        self.sync()

        # The old harbor-works watch cannot be exported under other-works or polled as quiet.
        self.assertEqual(self.run_cli("export", source_id, code=1), {"status": "unavailable"})
        self.assertEqual(self.poll(code=1), {"id": source_id, "status": "unavailable"})

        # Importing other-works adds a fresh unacked watch instead of reusing harbor-works's acks.
        in_place = self.run_cli("import", other_transfer, "--approve", other_digest)
        self.assertEqual(in_place["status"], "imported")
        self.assertNotEqual(in_place["id"], source_id)
        items = self.run_cli("poll", code=1)["watches"]
        by_id = {item["id"]: item for item in items}
        self.assertEqual(by_id[source_id], {"id": source_id, "status": "unavailable"})
        self.assertEqual(by_id[in_place["id"]]["status"], "initial")

        # Unbound legacy entries (missing principal) fail closed for their own ref, while allowing
        # recovery of a removed watch even when another unrelated legacy watch remains in the profile.
        courier_other = self.run_cli("add", COURIER)["id"]
        data = json.loads(self.state.read_bytes())
        watches, = data.values()
        watches[source_id].pop("principal")
        watches[courier_other].pop("principal")
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("export", source_id, code=1), {"status": "unavailable"})
        self.assertEqual(self.run_cli("import", other_transfer, "--approve", other_digest, code=1),
                         {"status": "unavailable"})
        # Removing source_id (and in_place) lets other-works REFUNDS be recovered even while
        # unrelated legacy courier_other still lacks principal.
        self.assertEqual(self.run_cli("remove", source_id), {"status": "removed"})
        self.assertEqual(self.run_cli("remove", in_place["id"]), {"status": "removed"})
        recovered = self.run_cli("import", other_transfer, "--approve", other_digest)
        self.assertEqual(recovered["status"], "imported")
        self.assertEqual(self.run_cli("remove", courier_other), {"status": "removed"})
        self.assertEqual(self.poll()["id"], recovered["id"])

    def test_transfer_source_ack_token_cannot_bypass_destination_poll(self):
        source_id = self.run_cli("add", REFUNDS)["id"]
        source_poll = self.poll()
        source_token = source_poll["ack"]
        source_hash = source_token.partition(".")[2]
        digest = self.run_cli("export", source_id)["digest"]
        transfer = self.home / "refunds.watch.json"
        self.run_cli("export", source_id, "--out", transfer, "--approve", digest)

        _, root_b, env_b, state_b = self.make_client()
        dest_id = self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b)["id"]
        before = state_b.read_bytes()

        # Replaying the source token verbatim or with the destination watch ID prefix must fail.
        self.assertEqual(self.run_cli("ack", source_token, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        forged = f"{dest_id}.{source_hash}"
        self.assertEqual(self.run_cli("ack", forged, root=root_b, env=env_b, code=1),
                         {"status": "stale"})
        self.assertEqual(state_b.read_bytes(), before)

        # Even when two different profiles share the exact same watch ID, principal, seen list
        # and snapshot, profile binding makes their ack tokens distinct and non-transferable.
        data_b = json.loads(state_b.read_bytes())
        profile_b, = data_b.keys()
        data_b[profile_b] = {source_id: data_b[profile_b][dest_id]}
        state_b.write_text(json.dumps(data_b))
        self.assertEqual(self.run_cli("ack", source_token, root=root_b, env=env_b, code=1),
                         {"status": "stale"})
        same_id_poll = self.poll(root=root_b, env=env_b)
        self.assertNotEqual(same_id_poll["ack"], source_token)

        # Independently isolate watch_id binding within the same profile: remove and re-import
        # with a new watch ID under identical profile, principal, seen list and snapshot.
        prev_hash = same_id_poll["ack"].partition(".")[2]
        self.assertEqual(self.run_cli("remove", source_id, root=root_b, env=env_b), {"status": "removed"})
        reimported_id = self.run_cli("import", transfer, "--approve", digest,
                                     root=root_b, env=env_b)["id"]
        self.assertNotEqual(reimported_id, source_id)
        forged_same_profile = f"{reimported_id}.{prev_hash}"
        self.assertEqual(self.run_cli("ack", forged_same_profile, root=root_b, env=env_b, code=1),
                         {"status": "stale"})
        reimported_poll = self.poll(root=root_b, env=env_b)
        self.assertNotEqual(reimported_poll["ack"], forged_same_profile)
        self.assertEqual(self.run_cli("ack", reimported_poll["ack"], root=root_b, env=env_b)["status"],
                         "acknowledged")
        self.assertEqual(self.poll(root=root_b, env=env_b)["status"], "quiet")

    def test_transfer_inaccessible_source_and_destination_fail_closed(self):
        source_id = self.start(REFUNDS)
        preview = self.run_cli("export", source_id)
        digest = preview["digest"]

        # Revoked source caller cannot preview or export, and gets no cached note or vault name.
        config = self.root / "exograph.toml"
        original_config = config.read_text()
        config.write_text(original_config.replace('["harbor"]', '[]'))
        denied_out = self.home / "denied.watch.json"
        for extra in ((), ("--out", denied_out, "--approve", digest)):
            out = self.run_cli("export", source_id, *extra, code=1)
            self.assertEqual(out, {"status": "unavailable"})
            self.assertNotIn("harbor", json.dumps(out))
            self.assertFalse(denied_out.exists())
        config.write_text(original_config)

        # Offline binary and missing source line also fail closed on export.
        self.assertEqual(self.run_cli("export", source_id, binary=self.home / "offline", code=1),
                         {"status": "unavailable"})
        original_note = self.note.read_text()
        self.note.write_text("# Other\n")
        self.sync()
        self.assertEqual(self.run_cli("export", source_id, code=1), {"status": "unavailable"})
        self.note.write_text(original_note)
        self.sync()

        # Unknown ID or another caller profile cannot export Alice's watch.
        self.assertEqual(self.run_cli("export", "0000000000000000", code=1), {"status": "unavailable"})
        self.assertEqual(self.run_cli("export", source_id, caller="agent:scout",
                                      owner="person:alice", code=1),
                         {"status": "unavailable"})

        transfer = self.home / "refunds.watch.json"
        self.run_cli("export", source_id, "--out", transfer, "--approve", digest)

        # Inaccessible destination: revoked vault, missing line, offline binary, missing transfer file.
        _, root_b, env_b, state_b = self.make_client()
        config_b = root_b / "exograph.toml"
        orig_cfg_b = config_b.read_text()
        config_b.write_text(orig_cfg_b.replace('["harbor"]', '[]'))
        self.assertEqual(self.run_cli("import", transfer, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        self.assertFalse(state_b.exists())
        config_b.write_text(orig_cfg_b)

        note_b = root_b / "vaults/team/harbor/decisions/harbor-refunds.md"
        orig_note_b = note_b.read_text()
        note_b.write_text("# Other\n")
        self.sync(root=root_b, env=env_b)
        self.assertEqual(self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        self.assertFalse(state_b.exists())
        note_b.write_text(orig_note_b)
        self.sync(root=root_b, env=env_b)

        self.assertEqual(self.run_cli("import", transfer, binary=self.home / "offline",
                                      root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        self.assertEqual(self.run_cli("import", self.home / "missing.json",
                                      root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})

        # Even if destination already has the watch, lost access never reports unchanged.
        self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b)
        before = state_b.read_bytes()
        config_b.write_text(orig_cfg_b.replace('["harbor"]', '[]'))
        self.assertEqual(self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        self.assertEqual(state_b.read_bytes(), before)

    def test_transfer_validation_symlinks_and_limits(self):
        source_id = self.start(REFUNDS)
        preview = self.run_cli("export", source_id)
        digest = preview["digest"]
        valid = preview["definition"]

        # Argparse rejects --out without --approve and --approve without --out.
        for bad_args in (("export", source_id, "--out", self.home / "x.json"),
                         ("export", source_id, "--approve", digest)):
            proc = subprocess.run([sys.executable, HERE / "watch.py", "--root", self.root,
                                   "--binary", BINARY, "--as", "person:alice", *bad_args],
                                  text=True, capture_output=True, env=self.env, timeout=30)
            self.assertEqual(proc.returncode, 2)

        # Export refuses file symlinks, parent symlinks and writing inside ~/.exograph-decision-watch/.
        link_out = self.home / "link.watch.json"
        link_out.symlink_to(self.home / "target.watch.json")
        self.assertEqual(
            self.run_cli("export", source_id, "--out", link_out, "--approve", digest, code=1),
            {"status": "unavailable"},
        )
        self.assertFalse((self.home / "target.watch.json").exists())
        real_dir = self.home / "real-drop"
        real_dir.mkdir()
        dir_link = self.home / "link-drop"
        dir_link.symlink_to(real_dir)
        self.assertEqual(
            self.run_cli("export", source_id, "--out", dir_link / "out.json", "--approve", digest, code=1),
            {"status": "unavailable"},
        )
        self.assertFalse((real_dir / "out.json").exists())
        inside_state = self.state.parent / "export.json"
        self.assertEqual(
            self.run_cli("export", source_id, "--out", inside_state, "--approve", digest, code=1),
            {"status": "unavailable"},
        )
        self.assertFalse(inside_state.exists())

        # Redirecting the export parent directory or replacing the target filename during an fsync
        # failure cannot unlink watches.json or an unrelated file at the destination filename.
        swap_dir = self.home / "swap-drop"
        swap_dir.mkdir()
        swap_path = swap_dir / "watches.json"
        saved_state = self.state.read_bytes()

        def fail_fsync(_fd):
            shutil.move(str(swap_dir), str(self.home / "swap-moved"))
            swap_dir.symlink_to(self.state.parent)
            raise OSError("disk full")

        with patch.object(watch.os, "fsync", side_effect=fail_fsync):
            with self.assertRaises(OSError):
                watch.write_transfer(str(swap_path), valid, self.state.parent)
        self.assertEqual(self.state.read_bytes(), saved_state)
        self.assertEqual(list((self.home / "swap-moved").iterdir()), [])

        race_dir = self.home / "race-drop"
        race_dir.mkdir()
        race_path = race_dir / "refunds.watch.json"

        def create_competitor(_fd):
            race_path.write_text("unrelated file")
            raise OSError("disk full")

        with patch.object(watch.os, "fsync", side_effect=create_competitor):
            with self.assertRaises(OSError):
                watch.write_transfer(str(race_path), valid, self.state.parent)
        self.assertEqual(race_path.read_text(), "unrelated file")
        self.assertEqual([p.name for p in race_dir.iterdir()], ["refunds.watch.json"])

        race_dir2 = self.home / "race-drop-2"
        race_dir2.mkdir()
        race_path2 = race_dir2 / "refunds.watch.json"
        real_fsync = os.fsync

        def race_before_link(fd):
            real_fsync(fd)
            race_path2.write_text("concurrently created")

        with patch.object(watch.os, "fsync", side_effect=race_before_link):
            with self.assertRaises(FileExistsError):
                watch.write_transfer(str(race_path2), valid, self.state.parent)
        self.assertEqual(race_path2.read_text(), "concurrently created")
        self.assertEqual([p.name for p in race_dir2.iterdir()], ["refunds.watch.json"])

        # Only the final name may appear. Unrelated files and directories
        # created during the sync must survive publication unchanged.
        stage_dir = self.home / "stage-drop"
        stage_dir.mkdir()
        stage_out = stage_dir / "refunds.watch.json"
        sibling = stage_dir / ".watch-export-sibling"
        directories = [stage_dir / f".watch-export-{mode}" for mode in (0o700, 0o755)]

        def add_siblings(fd):
            real_fsync(fd)
            self.assertEqual(os.fstat(fd).st_nlink, 0)
            self.assertEqual(list(stage_dir.iterdir()), [])
            sibling.write_text("unrelated file")
            for folder, mode in zip(directories, (0o700, 0o755)):
                folder.mkdir(mode=mode)
                (folder / "def").write_text("unrelated def")

        with patch.object(watch.os, "fsync", side_effect=add_siblings):
            watch.write_transfer(str(stage_out), valid, self.state.parent)
        self.assertEqual(json.loads(stage_out.read_text()), valid)
        self.assertCountEqual(stage_dir.iterdir(), [stage_out, sibling, *directories])
        self.assertEqual(sibling.read_text(), "unrelated file")
        for folder in directories:
            self.assertEqual((folder / "def").read_text(), "unrelated def")

        with patch.object(watch.os, "write", return_value=1):
            with self.assertRaises(watch.record.Stop):
                watch.write_transfer(str(stage_dir / "short"), valid, self.state.parent)
        self.assertCountEqual(stage_dir.iterdir(), [stage_out, sibling, *directories])

        transfer = self.home / "valid.watch.json"
        self.run_cli("export", source_id, "--out", transfer, "--approve", digest)

        # Import rejects file/parent symlinks, directories, FIFOs, oversized and malformed definitions.
        _, root_b, env_b, state_b = self.make_client()
        link_in = self.home / "in-link.json"
        link_in.symlink_to(transfer)
        shutil.copy2(transfer, real_dir / "inside.json")
        fifo = self.home / "pipe.json"
        os.mkfifo(fifo)
        for bad_path in (link_in, dir_link / "inside.json", self.home, fifo):
            self.assertEqual(self.run_cli("import", bad_path, root=root_b, env=env_b, code=1),
                             {"status": "unavailable"})

        # Exact MAX_TRANSFER size succeeds for valid JSON; MAX_TRANSFER + 1 fails even for valid JSON.
        base_valid = json.dumps(valid, sort_keys=True)
        exact_file = self.home / "exact-max.json"
        exact_file.write_text(base_valid + " " * (watch.MAX_TRANSFER - len(base_valid.encode())))
        self.assertEqual(len(exact_file.read_bytes()), watch.MAX_TRANSFER)
        self.assertEqual(self.run_cli("import", exact_file, root=root_b, env=env_b)["status"], "preview")
        over_valid = base_valid + " " * (watch.MAX_TRANSFER + 1 - len(base_valid.encode()))
        self.assertEqual(len(over_valid.encode()), watch.MAX_TRANSFER + 1)

        self.assertEqual(watch.validate_definition(valid), valid)
        for note in ("../outside.md", "/outside.md", "a//b.md", "a/./b.md",
                     "a/../b.md", "a\\b.md", "C:/example/private.md"):
            with self.subTest(note=note), self.assertRaises(watch.record.Stop):
                watch.validate_definition(dict(valid, note=note))
        for principal in ("a/b", "a\\b", "Harbor: Europe"):
            with self.subTest(principal=principal), self.assertRaises(watch.record.Stop):
                watch.validate_definition(dict(valid, principal=principal))

        bad_payloads = [
            json.dumps({**valid, "seen": []}),
            json.dumps({**valid, "root": "/tmp/root"}),
            json.dumps({k: v for k, v in valid.items() if k != "principal"}),
            json.dumps({**valid, "version": 2}),
            json.dumps({**valid, "version": True}),
            json.dumps({**valid, "kind": "other"}),
            json.dumps({**valid, "note": "../decisions/harbor-refunds.md"}),
            json.dumps({**valid, "note": "/decisions/harbor-refunds.md"}),
            json.dumps({**valid, "note": "decisions\\harbor-refunds.md"}),
            json.dumps({**valid, "note": "C:/Users/example/private.md"}),
            json.dumps({**valid, "principal": "harbor-works\n"}),
            json.dumps({**valid, "principal": "/home/example/private"}),
            json.dumps({**valid, "principal": "C:\\Users\\example"}),
            json.dumps({**valid, "principal": "C:/Users/example"}),
            '{"version":1,"version":1,"kind":"exograph-decision-watch-definition",'
            '"principal":"harbor-works","vault":"team/harbor",'
            '"note":"decisions/harbor-refunds.md","line_id":"0ca6a6b41913"}',
            over_valid,
        ]
        for idx, payload in enumerate(bad_payloads):
            bad_file = self.home / f"bad-{idx}.json"
            bad_file.write_text(payload)
            with self.subTest(idx=idx):
                self.assertEqual(self.run_cli("import", bad_file, root=root_b, env=env_b, code=1),
                                 {"status": "unavailable"})
        self.assertFalse(state_b.exists())

        # Watch limit blocks adding a new watch via import, but allows idempotent re-import.
        self.run_cli("import", transfer, "--approve", digest, root=root_b, env=env_b)
        before_b = state_b.read_bytes()
        courier_id = self.run_cli("add", COURIER)["id"]
        courier_digest = self.run_cli("export", courier_id)["digest"]
        courier_file = self.home / "courier.watch.json"
        self.run_cli("export", courier_id, "--out", courier_file, "--approve", courier_digest)
        with patch.object(watch, "MAX_WATCHES", 1), patch.dict(os.environ, env_b):
            args_new = Mock(root=root_b, actor="person:alice", owners=[], binary=BINARY,
                            command="import", file=str(courier_file), approve=courier_digest)
            with self.assertRaises(watch.record.Stop):
                with watch.local_state() as state:
                    watch.run(args_new, state)
            self.assertEqual(state_b.read_bytes(), before_b)
            args_same = Mock(root=root_b, actor="person:alice", owners=[], binary=BINARY,
                             command="import", file=str(transfer), approve=digest)
            with watch.local_state() as state:
                res = watch.run(args_same, state)
            self.assertEqual(res["status"], "unchanged")

        # Duplicate JSON keys in local watches.json fail closed without discarding newer state.
        profile_b, = json.loads(before_b).keys()
        dup_id = next(iter(json.loads(before_b)[profile_b]))
        dup_raw = (
            '{"' + profile_b + '":{"' + dup_id + '":{"principal":"harbor-works","ref":"'
            + REFUNDS + '","seen":["newer"]},'
            + '"' + dup_id + '":{"principal":"harbor-works","ref":"'
            + REFUNDS + '","seen":[]}}}'
        ).encode("utf-8")
        state_b.write_bytes(dup_raw)
        self.assertEqual(self.run_cli("import", courier_file, "--approve", courier_digest,
                                      root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        self.assertEqual(state_b.read_bytes(), dup_raw)
        state_b.write_bytes(before_b)

        # Damaged local entries (missing ref, malformed ref, or malformed watch ID like broken.id)
        # fail closed on import so duplicates or unacknowledgeable watches cannot slip through.
        for bad_id, bad_entry in (
            ("0123456789abcdef", {"seen": []}),
            ("0123456789abcdef", {"principal": "harbor-works", "ref": "not-a-ref", "seen": []}),
            ("broken.id", {"principal": "harbor-works", "ref": REFUNDS, "seen": []}),
        ):
            with self.subTest(bad_id=bad_id, bad_entry=bad_entry):
                data = json.loads(before_b)
                watches_b, = data.values()
                if bad_id == "broken.id":
                    watches_b.clear()
                watches_b[bad_id] = bad_entry
                state_b.write_text(json.dumps(data))
                target_file, target_digest = (
                    (transfer, digest) if bad_id == "broken.id" else (courier_file, courier_digest)
                )
                self.assertEqual(self.run_cli("import", target_file, "--approve", target_digest,
                                              root=root_b, env=env_b, code=1),
                                 {"status": "unavailable"})

        # Invalid watch IDs (including a leaked reference string) never echo back on poll.
        data = json.loads(before_b)
        watches_b, = data.values()
        watches_b[REFUNDS] = {"principal": "harbor-works", "ref": REFUNDS, "seen": []}
        state_b.write_text(json.dumps(data))
        config_b = root_b / "exograph.toml"
        orig_cfg_b = config_b.read_text()
        config_b.write_text(orig_cfg_b.replace('["harbor"]', '[]'))
        leaked_poll = self.run_cli("poll", root=root_b, env=env_b, code=1)
        self.assertEqual(leaked_poll["status"], "unavailable")
        self.assertNotIn("harbor", json.dumps(leaked_poll))
        self.assertNotIn("refund", json.dumps(leaked_poll))
        self.assertIn({"status": "unavailable"}, leaked_poll["watches"])
        config_b.write_text(orig_cfg_b)

        # Malformed profile containers (null, false, [], "") fail closed instead of returning empty.
        for bad_profile in (None, False, [], ""):
            with self.subTest(bad_profile=bad_profile):
                raw = json.dumps({profile_b: bad_profile}).encode("utf-8")
                state_b.write_bytes(raw)
                self.assertEqual(self.run_cli("poll", root=root_b, env=env_b, code=1),
                                 {"status": "unavailable"})
                self.assertEqual(state_b.read_bytes(), raw)

        # A symlink or FIFO at local watches.json fails closed immediately without hanging or following.
        state_b.unlink()
        os.mkfifo(state_b)
        self.assertEqual(self.run_cli("import", transfer, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})
        state_b.unlink()
        state_b.symlink_to(self.state)
        self.assertEqual(self.run_cli("import", transfer, root=root_b, env=env_b, code=1),
                         {"status": "unavailable"})


if __name__ == "__main__":
    unittest.main()
