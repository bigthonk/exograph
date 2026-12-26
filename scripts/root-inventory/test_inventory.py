"""Offline upgrade question and safety checks, all in temporary homes."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/launch_upgrade"))
import clients  # noqa: E402

SECRET = "private-canary"
LOGS = Path("vaults/org/.exograph/writes/2026-12")
SESSION = "123456abcdef"


def write(root, number, before, after, note=SECRET + ".md"):
    folder = root / LOGS
    folder.mkdir(parents=True, exist_ok=True)
    entry = dict(v=1, vault="org", id=f"{SESSION}.{number}", session=SESSION,
                 author="fedcba98", time=f"2026-12-11T00:00:{number:02}Z",
                 note=note, before="sha256:" + before * 64 if before else None,
                 after="sha256:" + after * 64, lines=[SECRET], credential=SECRET)
    path = folder / (SESSION + ".jsonl")
    with path.open("a") as log:
        print(json.dumps(entry), file=log)
    return path


def launcher(root):
    return {"command": "exograph", "args": ["serve", "--root", str(root)],
            "env": {"TOKEN": SECRET}}


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix=SECRET)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.main = self.home / "current"
        self.main.mkdir()
        self.log = write(self.main, 1, None, "a")
        (self.main / "vaults/org" / (SECRET + ".md")).write_text(SECRET)

    def export(self, name, doc):
        path = self.home / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(doc))
        return path

    def run_cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-IB", HERE / "inventory.py", *args], capture_output=True,
            text=True, cwd=self.home, env={"HOME": str(self.home)}, timeout=8)
        self.assertEqual(result.returncode, code, result.stderr)
        for secret in (SECRET, SESSION, "fedcba98", "sha256:", "Traceback"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        if code == 2:
            self.assertFalse(result.stdout)
            return
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def inventory(self, roots, exports=(), **kwargs):
        return self.run_cli("--vault", "org",
                            *(arg for root in roots for arg in ("--root", root)),
                            *(arg for path in exports for arg in ("--client", path)), **kwargs)

    def test_upgrade_clients(self):
        """Do all exported registrations still point at the upgraded memory?"""
        alias = self.home / "alias"
        alias.symlink_to(self.main)
        legacy = self.home / "legacy"
        write(legacy, 4, None, "e", "elsewhere.md")
        clone = self.home / "clone"
        shutil.copytree(self.main, clone)
        write(clone, 3, "a", "c")
        offline = self.home / "disconnected"

        cursor = self.export(".cursor/mcp.json", {"mcpServers": {"exograph": launcher(legacy)}})
        claude = self.export(".claude.json", {"mcpServers": {"exograph": launcher(alias)}})
        codex = clients.files(self.home)["codex"]
        codex.parent.mkdir()
        codex.write_text('[mcp_servers.exograph]\ncommand = "exograph"\nargs = '
                         + json.dumps(["serve", "--root=" + str(self.main)]) + "\n")
        # The upgrade drill sees preserved settings even with a stale Cursor root.
        before = clients.registrations(self.home)
        self.assertEqual(clients.changed_clients(before, clients.registrations(self.home)), [])
        self.assertIn(str(legacy), clients.launch(self.home, "cursor")[0])
        ui = self.export("ui.json", {"command": "exograph", "args": ["ui"],
                                    "env": {"EXOGRAPH_ROOT": str(clone)}})
        other = self.export("other.json", launcher(offline))
        roots = [self.main, alias, legacy, clone, offline]
        exports = [cursor, claude, codex, ui, other]
        data = self.inventory(roots, exports, code=1)
        main, old, copy, missing = data["groups"]
        self.assertEqual(main["roots"], [1, 2])
        self.assertEqual(main["clients"], [2, 3])
        self.assertEqual(old["clients"], [1])
        self.assertEqual(copy["clients"], [4])
        self.assertEqual(missing["clients"], [5])
        self.assertEqual(missing["state"], "unavailable")
        self.assertIsNone(missing["writes"])
        self.assertEqual(copy["writes"], 2)
        self.assertEqual(copy["last_logged_utc"], "2026-12-11T00:00:03Z")
        separate, extension, unknown = data["comparisons"][:3]
        self.assertEqual(separate["shared_notes"], 0)
        self.assertEqual(separate["shared_writes"], 0)
        self.assertEqual(extension, dict(left=1, right=4, shared_notes=1, shared_writes=1,
                                         left_only=0, right_only=1, divergent_notes=0))
        self.assertIsNone(unknown["shared_writes"])
        self.assertEqual(before, clients.registrations(self.home))
        self.assertFalse(offline.exists())

    def test_fork_with_reused_id_and_same_second(self):
        clone = self.home / "copy"
        shutil.copytree(self.main, clone)
        write(self.main, 2, "a", "b")
        write(clone, 2, "a", "c")
        write(clone, 2, "a", "c")  # Duplicate log record.
        report = self.inventory([self.main, clone])
        self.assertEqual(report["comparisons"], [
            dict(left=1, right=2, shared_notes=1, shared_writes=1,
                 left_only=1, right_only=1, divergent_notes=1)])

    def test_no_history_is_different_from_missing_or_damaged(self):
        empty = self.home / "empty"
        (empty / LOGS).mkdir(parents=True)
        no_logs = self.home / "no-logs"
        no_logs.mkdir()
        read = dict(v=1, write=SESSION + ".7", vault="team/red",
                    notes=[dict(path=SECRET, checksum="sha256:" + "f" * 64, at=0)])
        (empty / LOGS / (SESSION + ".jsonl")).write_text(json.dumps(read) + "\n")
        with self.log.open("a") as log:
            log.write('{"note":"' + SECRET)
        data = self.inventory([empty, no_logs, self.main], code=1)
        self.assertEqual([g["writes"] for g in data["groups"]], [0, None, None])
        self.assertEqual([g["state"] for g in data["groups"]], ["observed", "unknown", "unknown"])
        self.assertIsNone(data["comparisons"][-1]["left_only"])

    def test_no_links_or_special_files_below_root(self):
        for part in [*LOGS.parents[:-1], LOGS, self.log.relative_to(self.main)]:
            with self.subTest(part=part):
                root = self.home / "linked"
                link = root / part
                link.parent.mkdir(parents=True)
                link.symlink_to(self.main / part)
                self.assertIsNone(self.inventory([root], code=1)["groups"][0]["writes"])
                shutil.rmtree(root)
        hard = self.home / "hard"
        os.link(self.log, hard)
        self.inventory([self.main], code=1)
        self.log.unlink()
        os.mkfifo(self.log)
        self.inventory([self.main], code=1)

    def test_unselected_vault_and_note_are_untouched(self):
        hidden = self.main / "vaults/person/alice"
        hidden.mkdir(parents=True)
        (hidden / ".exograph").symlink_to(self.main / "vaults/org/.exograph")
        note = self.main / "vaults/org" / (SECRET + ".md")
        note.unlink()
        os.mkfifo(note)
        before = self.log.stat()
        self.assertEqual(self.inventory([self.main])["groups"][0]["writes"], 1)
        self.assertEqual(self.log.stat().st_mtime_ns, before.st_mtime_ns)
        self.run_cli("--vault", "person/../org", "--root", self.main, code=2)
        self.run_cli("--vault", "org", "--vault", "person/alice", "--root", self.main, code=2)
        self.run_cli("--vault", "person/alice", "--root", self.main, code=1)
        self.run_cli("--" + SECRET, code=2)

    def test_targets_from_exports_are_not_resolved(self):
        alias = self.home / "not-selected"
        alias.symlink_to(self.main)
        offline = self.home / "missing"
        exports = [self.export("alias.json", launcher(alias)),
                   self.export("offline.json", launcher(offline))]
        data = self.inventory([self.main, offline, str(offline) + "/."], exports, code=1)
        self.assertEqual(data["unmatched"], [dict(client=1, state="unselected")])
        self.assertEqual(data["groups"][1]["roots"], [2, 3])
        self.assertEqual(data["groups"][1]["clients"], [2])

    def test_untrusted_exports(self):
        export = self.export("one.json", launcher(self.main))
        linked = self.home / "link"
        linked.symlink_to(export)
        broken = self.home / "broken.json"
        broken.write_text('{"args":[], "args":["' + SECRET + '"]}')
        exports = [linked, broken, self.home / "missing",
                   self.export("remote.json", {"url": "https://example.test/" + SECRET}),
                   self.export("relative.json", launcher("current")),
                   self.export("other.json", launcher(self.home)),
                   self.export("empty.json", {"mcpServers": {}})]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [])
        self.assertEqual(data["unmatched"], [
            dict(client=i, state=state) for i, state in enumerate(
                ["unknown"] * 5 + ["unselected", "no_named_entry"], 1)])

    def test_codex_transport_and_precedence(self):
        entry = launcher(self.main)
        entry["env"]["EXOGRAPH_ROOT"] = str(self.home)
        exports = [self.export("get.json", {"transport": entry}),
                   self.export("disabled.json", dict(entry, enabled=False)),
                   self.export("duplicate.json", dict(entry, args=entry["args"] * 2))]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [1])
        self.assertEqual([c["state"] for c in data["unmatched"]], ["unknown", "unknown"])

    def test_root_lookalikes_are_not_flags(self):
        entry = launcher(self.main)
        entry["env"]["EXOGRAPH_ROOT"] = str(self.main)
        exports = [
            self.export("end.json", dict(entry, args=["call", "--", "--root", str(self.home)])),
            self.export("value.json", dict(entry, args=["serve", "--allowed-host", "--root=/other"])),
            self.export("help.json", dict(entry, args=["serve", "--help"])),
            self.export("project.json", {"projects": {"test": {"mcpServers": {}}}}),
        ]
        data = self.inventory([self.main], exports, code=1)
        self.assertEqual(data["groups"][0]["clients"], [1, 2])
        self.assertEqual(data["unmatched"], [dict(client=n, state="unknown") for n in (3, 4)])

    def test_session_mismatch_and_invalid_read_number(self):
        self.log.rename(self.log.with_name("abcdefabcdef.jsonl"))
        self.inventory([self.main], code=1)
        self.log.with_name("abcdefabcdef.jsonl").unlink()
        self.log.write_text(json.dumps(dict(v=1, write=f"{SESSION}.{2**64}", notes=[])))
        self.inventory([self.main], code=1)

    def test_unusable_metadata(self):
        entry = json.loads(self.log.read_text())
        for change in (dict(vault="person/alice"), dict(order=0), dict(id="invalid"),
                       dict(note=[]), dict(time="2026-02-30T00:00:00Z"), dict(after=SECRET)):
            with self.subTest(change=change):
                self.log.write_text(json.dumps(entry | change))
                self.assertIsNone(self.inventory([self.main], code=1)["groups"][0]["writes"])

    @unittest.skipUnless(os.getenv("EXOGRAPH_TEST_BINARY"), "optional local binary")
    def test_real_write_log(self):
        binary = Path(os.environ["EXOGRAPH_TEST_BINARY"]).resolve()
        root = self.home / "real"
        env = {"HOME": str(self.home), "PATH": os.defpath, "USER": "alice"}
        subprocess.run([binary, "init", "--root", root, "--name", "alice", "--no-clients"],
                       env=env, cwd=self.home, capture_output=True, check=True)
        args = dict(vault="org", note="test.md", title="Test", observations=[
            dict(category="fact", text=SECRET, provenance="stated", unsourced="Test fixture")])
        subprocess.run([binary, "call", "--root", root, "--as", "person:alice",
                        "note_append", json.dumps(args)], env=env, cwd=self.home,
                       capture_output=True, check=True)
        group, = self.inventory([root])["groups"]
        self.assertEqual(group["writes"], 1)
        self.assertIsNotNone(group["last_logged_utc"])


if __name__ == "__main__":
    unittest.main()
