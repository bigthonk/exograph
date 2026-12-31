#!/usr/bin/env python3
"""Checks of setup_root.py that need no network and no exograph: python3 eval/setup_root_test.py

Each NoClone case runs the script against a stand-in binary that answers `sync` with a fixed
report and exit code, and makes no mirror, as a binary does when a clone fails.
"""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

import measure
import mcp

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "setup_root.py")
MEMCHR, AHO = "github.com/BurntSushi/memchr", "github.com/BurntSushi/aho-corasick"

STAND_IN = """#!/usr/bin/env python3
import sys
sys.stdout.write(%r)
sys.exit(%d)
"""


def report(ok, errors):
    """A `sync` report: one repository per (id, error), as the binaries print it."""
    repos = [{"repo": repo, "cloned": False, "fetched": False, "error": error} for repo, error in errors]
    return json.dumps({"ok": ok, "repos": repos}, indent=2)


def no_mirror(repo):
    """The error of a repository that sync did not try to clone (exo_tools/src/sync.rs)."""
    return "repository %s has no mirror yet; sync it with fetching enabled" % repo


class NoClone(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.dir.name, "root")

    def tearDown(self):
        self.dir.cleanup()

    def stand_in(self, output, code):
        path = os.path.join(self.dir.name, "exograph")
        with open(path, "w") as f:
            f.write(STAND_IN % (output, code))
        os.chmod(path, 0o755)
        return path

    def run_script(self, *args):
        return subprocess.run([sys.executable, SCRIPT, self.root, *args],
                              capture_output=True, text=True, timeout=60)

    def test_a_sync_that_never_tried_to_clone_is_reported_as_a_failed_sync(self):
        out = report(False, [(MEMCHR, no_mirror(MEMCHR)), (AHO, no_mirror(AHO))])
        done = self.run_script("--binary", self.stand_in(out, 1))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 1):", done.stderr)
        self.assertIn(no_mirror(AHO), done.stderr)
        self.assertNotIn("--mirrors", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_failed_clone_is_reported_as_a_failed_sync_with_its_error(self):
        out = report(False, [(MEMCHR, "git clone failed: Could not resolve host: github.com")])
        done = self.run_script("--binary", self.stand_in(out, 1))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 1):", done.stderr)
        self.assertIn("Could not resolve host", done.stderr)
        self.assertNotIn("--mirrors", done.stderr)

    def test_output_that_is_not_a_report_is_a_failed_sync(self):
        done = self.run_script("--binary", self.stand_in("not json\n", 2))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 2): not json", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_sync_that_reports_ok_without_cloning_stops_before_the_notes(self):
        done = self.run_script("--binary", self.stand_in(report(True, []), 0))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync reported success but made no mirror of %s," % MEMCHR, done.stderr)
        notes = os.path.join(self.root, "vaults", "team", "tooling", "projects", "search-stack.md")
        self.assertFalse(os.path.exists(notes))

    def test_with_mirrors_a_failed_sync_is_reported_as_a_failed_sync(self):
        other = os.path.join(self.dir.name, "other")
        os.makedirs(os.path.join(other, "mirrors"))
        out = report(False, [(MEMCHR, no_mirror(MEMCHR))])
        done = self.run_script("--binary", self.stand_in(out, 1), "--mirrors", other)
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 1):", done.stderr)
        self.assertNotIn("made no mirror", done.stderr)


class PortableIndex(unittest.TestCase):
    def test_status_accepts_a_sync_error_and_checks_both_fields(self):
        repo = {"repo": MEMCHR, "ref": "HEAD", "lag_seconds": None}
        body = {
            "server": {"version": "1", "schema": 1, "role": "reader",
                       "principal": "alex", "vaults": [], "write_vaults": []},
            "totals": {"repos": 1, "behind": 0, "max_lag_seconds": 0},
            "repos": [repo],
            "vault": {"notes": 0, "lines": 0, "defects": 0, "drifted": 0,
                      "rejected_authors": 0, "skipped": {"oversize": 0, "unreadable": 0}},
        }
        self.assertEqual(mcp.check("status", {}, True, body), [])
        repo["sync_error"] = {"message": "offline", "since": "2026-12-31T08:00:00Z"}
        self.assertEqual(mcp.check("status", {}, True, body), [])
        for field in ("message", "since"):
            value = repo["sync_error"].pop(field)
            self.assertTrue(mcp.check("status", {}, True, body))
            repo["sync_error"][field] = value

    def test_sizes_count_only_the_portable_index(self):
        row = {"repo": MEMCHR, "indexed": "a" * 40, "blobs": 1, "text_bytes": 0,
               "symbols": 0, "commits": 1, "skipped": {}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(measure, "status", return_value={"repos": [row]}):
            index = Path(tmp) / "index"
            portable = index / "rattle-v1"
            repo = portable / "repos" / MEMCHR
            text = repo / "refs" / "a" / "text-head"
            text.mkdir(parents=True)
            (index / "legacy").write_bytes(b"unrelated")
            (portable / "vault").mkdir()
            (portable / "vault/index").write_bytes(b"abc")
            with self.assertRaisesRegex(ValueError, "missing portable repository index"):
                measure.sizes("exograph", tmp)
            (repo / "state").write_bytes(b"abcd")
            (text / "a.run").write_bytes(b"ef")
            total = measure.sizes("exograph", tmp)["total"]
            self.assertEqual(total["index_bytes"], 9)
            self.assertEqual(total["shard_bytes"], 6)
            self.assertEqual(total["text_index_bytes"], 2)
            self.assertEqual(total["vault_bytes"], 3)
            self.assertIsNone(total["ratio_index_to_text"])


if __name__ == "__main__":
    unittest.main()
