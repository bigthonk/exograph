#!/usr/bin/env python3
"""#377. Which files in an existing folder would become searchable under sources/?

Run after cargo build --bin exograph --example import. Python standard library only.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT = ROOT / "examples/import"
BINARY = ROOT / "target/debug/exograph"


def snapshot(root):
    """Include directories, link targets and metadata to catch even temporary writes."""
    result = {}
    for path in [root, *root.rglob("*")]:
        stat = path.lstat()
        if path.is_symlink():
            data = os.readlink(path)
        elif path.is_file():
            data = hashlib.sha256(path.read_bytes()).digest()
        else:
            data = None
        result[path] = (stat.st_ino, stat.st_mode, stat.st_mtime_ns, stat.st_ctime_ns, data)
    return result


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        fixture = self.base / "fixture"
        subprocess.run([sys.executable, IMPORT / "fixture.py", fixture], check=True)
        self.source = fixture / "collection"
        self.vault = fixture / "vault"

    def plan(self):
        cmd = [IMPORT / "plan", self.source, self.vault, "notes"]
        before = snapshot(self.base)
        run = subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        self.assertEqual(run.stderr, b"")
        self.assertEqual(run.stdout, subprocess.check_output(cmd, timeout=60))
        self.assertEqual(before, snapshot(self.base))
        for private in (b"canary", b"Field trip", b"New version", b"Old version"):
            self.assertNotIn(private, run.stdout)
        return json.loads(run.stdout)

    def test_inventory(self):
        plan = self.plan()
        self.assertEqual(plan["version"], 1)
        self.assertEqual(plan["subtree"], "sources/notes")
        self.assertEqual({f["source"]: f["status"] for f in plan["files"]}, {
            ".visible.md": "copy", "field/東京.md": "copy", "return.md": "copy",
            "new.md": "changed", "same.md": "identical", "route.md": "case_collision",
        })
        self.assertEqual({f["source"]: f["reason"] for f in plan["ignored"]}, {
            ".cache": "hidden_directory", "alias": "symlink", "shortcut.md": "symlink",
            "draft.MD": "not_markdown", "map.png": "not_markdown",
        })
        self.assertEqual(plan["ambiguous_titles"], [
            ["local.md", "sources/notes/field/東京.md", "sources/notes/return.md"],
            ["sources/notes/Route.md", "sources/notes/route.md"],
        ])
        self.assertEqual(plan, json.loads((IMPORT / "sample.json").read_bytes()))

    def test_against_loader(self):
        # Include both sides of the loader's size limit and a lossy UTF-8 note.
        self.vault = self.base / "empty"
        self.vault.mkdir()
        for size in (8388608, 8388609):
            (self.source / f"{size}.md").write_bytes(b"x" * size)
        (self.source / "bytes.md").write_bytes(b"\xff\n")
        (self.source / "one.md").write_bytes(b"# A\n")
        (self.source / "two.md").write_bytes(b"# a\n")
        plan = self.plan()
        self.assertTrue(all(f["status"] == "copy" for f in plan["files"]))
        self.assertIn({"source": "8388609.md", "reason": "oversize"}, plan["ignored"])
        self.assertIn(["sources/notes/one.md", "sources/notes/two.md"], plan["ambiguous_titles"])
        # Copy *everything*, independently of the planner, into a disposable root.
        root = self.base / "root"
        shutil.copytree(self.source, root / "vaults/person/alex/sources/notes", symlinks=True)
        (root / "exograph.toml").write_text(
            'schema = 2\norganisation = "alex"\n[people.alex]\n', encoding="utf-8"
        )
        expected = {}
        for f in plan["files"]:
            self.assertEqual(f["destination"], "sources/notes/" + f["source"])
            self.assertEqual(f["size"], (self.source / f["source"]).stat().st_size)
            expected[f["destination"]] = f["sha256"]
        for _ in range(2):
            subprocess.run([BINARY, "sync", "--root", root, "--no-fetch"],
                           check=True, stdout=subprocess.DEVNULL)
            db = sqlite3.connect(root / "index/catalog-v1.sqlite")
            try:
                rows = db.execute("SELECT path, lower(hex(checksum)) FROM note WHERE layer='source'")
                self.assertEqual(dict(rows), expected)
                hits = db.execute("SELECT path FROM note JOIN note_text ON note.id=note_text.rowid "
                                  "WHERE note_text MATCH 'orchard'")
                self.assertEqual(list(hits), [("sources/notes/field/東京.md",)])
            finally:
                db.close()
            read = [BINARY, "call", "--root", root, "--as", "person:alex", "read"]
            for title in ("Field trip", "field trip"):
                answer = subprocess.run([*read, json.dumps({"note": title})], capture_output=True)
                self.assertEqual(answer.returncode, 1)
                error = json.loads(answer.stdout)["error"]
                self.assertEqual(error["code"], "ambiguous")
                paths = [candidate["note"] for candidate in error["candidates"]]
                self.assertEqual(paths, ["sources/notes/field/東京.md", "sources/notes/return.md"])
                self.assertIn(paths, plan["ambiguous_titles"])
            # Case-only groups warn conservatively. Each exact spelling still wins.
            for title, path in (("A", "one.md"), ("a", "two.md")):
                answer = subprocess.check_output([*read, json.dumps({"note": title})])
                self.assertEqual(json.loads(answer)["loc"]["note"], "sources/notes/" + path)
            shutil.rmtree(root / "index")

    def test_collisions_and_obstructions(self):
        target = self.vault / "sources/notes"
        (target / "field").symlink_to(self.source, target_is_directory=True)
        (target / "return.md").mkdir()
        (self.source / "blocked").mkdir()
        (self.source / "blocked/one.md").touch()
        (target / "blocked").touch()
        (self.source / "straẞe.md").touch()
        (target / "STRASSE.md").touch()
        (self.source / "Guide").mkdir()
        (self.source / "Guide/a.md").touch()
        (target / "guide").mkdir()
        rows = {f["source"]: f for f in self.plan()["files"]}
        for path in ("field/東京.md", "return.md", "blocked/one.md"):
            self.assertEqual(rows[path]["status"], "blocked")
            self.assertIn("sources/notes/", rows[path]["reason"])
        for path in ("Guide/a.md", "straẞe.md"):
            self.assertEqual(rows[path]["status"], "case_collision")

    def test_collision_within_collection(self):
        (self.source / "Both.md").touch()
        if (self.source / "both.md").exists():
            self.skipTest("case-insensitive filesystem")
        (self.source / "both.md").touch()
        (self.vault / "sources/notes/both.md").write_bytes(b"Different\n")
        rows = {f["source"]: f for f in self.plan()["files"]}
        for path in ("Both.md", "both.md"):
            self.assertEqual(rows[path]["status"], "case_collision")
        self.assertEqual(rows["both.md"]["existing"], "changed")
        self.assertNotIn("existing", rows["Both.md"])
        (self.vault / "sources/notes").rename(self.vault / "elsewhere")
        (self.vault / "sources/notes").touch()
        rows = {f["source"]: f for f in self.plan()["files"]}
        for path in ("Both.md", "both.md"):
            self.assertEqual(rows[path]["status"], "case_collision")
            self.assertIn("incompatible entry", rows[path]["reason"])

    def test_unreadable_root(self):
        for root in (self.source, self.vault):
            mode = root.stat().st_mode
            root.chmod(0)
            try:
                if os.access(root, os.R_OK):
                    self.skipTest("user can list mode 000 directories")
                run = subprocess.run([IMPORT / "plan", self.source, self.vault, "notes"],
                                     capture_output=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(run.stdout, b"")
            finally:
                root.chmod(mode)

    def test_nested_permissions_against_loader(self):
        root = self.base / "root"
        target = root / "vaults/person/alex/sources/notes"
        source = self.base / "permissions"
        (source / "private").mkdir(parents=True)
        (source / "private/hidden.md").touch()
        (source / "locked.md").touch()
        (source / "ok.md").touch()
        shutil.copytree(source, target)
        (root / "exograph.toml").write_text(
            'schema = 2\norganisation = "alex"\n[people.alex]\n', encoding="utf-8"
        )
        for tree in (source, target):
            for name in ("private", "locked.md"):
                path = tree / name
                self.addCleanup(path.chmod, path.stat().st_mode)
                path.chmod(0)
                if os.access(path, os.R_OK):
                    self.skipTest("user can read mode 000 paths")
        plan = json.loads(subprocess.check_output([IMPORT / "plan", source, self.vault, "notes"]))
        self.assertEqual({i["source"]: i["reason"] for i in plan["ignored"]},
                         {"private": "unreadable", "locked.md": "unreadable"})
        subprocess.run([BINARY, "sync", "--root", root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)
        db = sqlite3.connect(root / "index/catalog-v1.sqlite")
        try:
            indexed = [row[0] for row in db.execute("SELECT path FROM note")]
            self.assertEqual(indexed, ["sources/notes/ok.md"])
            self.assertEqual(indexed, [f["destination"] for f in plan["files"]])
        finally:
            db.close()

    def test_invalid_roots_and_names(self):
        link = self.base / "linked"
        link.symlink_to(self.vault, target_is_directory=True)
        parent = self.base / "parent"
        parent.symlink_to(self.source, target_is_directory=True)
        before = snapshot(self.base)
        cases = [(self.source, self.vault, name)
                 for name in ["", ".", "..", ".secret", "/tmp", "a/b", "a\\b", "a\nb", "a" * 256]]
        cases += [(self.source, self.source, "notes"), (self.source, str(link) + "/", "notes"),
                  (parent / "field", self.vault, "notes"), (self.base, self.vault, "notes")]
        for args in cases:
            run = subprocess.run([IMPORT / "plan", *args], capture_output=True)
            self.assertNotEqual(run.returncode, 0, args)
            self.assertEqual(run.stdout, b"")
        self.assertEqual(before, snapshot(self.base))

    @unittest.skipUnless(sys.platform.startswith("linux"), "raw Unix names and FIFO")
    def test_non_notes(self):
        (self.source / os.fsdecode(b"\xff.md")).touch()
        os.mkfifo(self.source / "pipe.md")
        plan = self.plan()
        self.assertIn({"source": "pipe.md", "reason": "not_regular"}, plan["ignored"])
        self.assertIn({"source": "\ufffd.md", "reason": "non_utf8_name",
                       "source_hex": "ff2e6d64"}, plan["ignored"])


if __name__ == "__main__":
    unittest.main()
