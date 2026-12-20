#!/usr/bin/env python3
"""Checks of setup_root.py that need no network and no exograph: python3 eval/setup_root_test.py

Each case runs the script against a stand-in binary that answers `sync` with a fixed
report and exit code, and makes no mirror: as the Rattle build of rattle/ does, which
cannot clone (issue #7), or as the reference does when a clone fails.
"""
import json, os, subprocess, sys, tempfile, unittest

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

    def test_a_sync_that_never_tried_to_clone_says_to_pass_mirrors(self):
        out = report(False, [(MEMCHR, no_mirror(MEMCHR)), (AHO, no_mirror(AHO))])
        done = self.run_script("--binary", self.stand_in(out, 1))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync made no mirror of %s, %s." % (MEMCHR, AHO), done.stderr)
        self.assertIn("--mirrors <that root>", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_failed_clone_is_reported_as_a_failed_sync_with_its_error(self):
        out = report(False, [(MEMCHR, "git clone failed: Could not resolve host: github.com")])
        done = self.run_script("--binary", self.stand_in(out, 1))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 1):", done.stderr)
        self.assertIn("Could not resolve host", done.stderr)
        self.assertNotIn("--mirrors <that root>", done.stderr)

    def test_output_that_is_not_a_report_is_a_failed_sync(self):
        done = self.run_script("--binary", self.stand_in("not json\n", 2))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 2): not json", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_sync_that_reports_ok_without_cloning_stops_before_the_notes(self):
        done = self.run_script("--binary", self.stand_in(report(True, []), 0))
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync made no mirror of %s," % MEMCHR, done.stderr)
        self.assertIn("--mirrors <that root>", done.stderr)
        notes = os.path.join(self.root, "vaults", "team", "tooling", "projects", "search-stack.md")
        self.assertFalse(os.path.exists(notes))

    def test_with_mirrors_a_failed_sync_is_reported_as_a_failed_sync(self):
        other = os.path.join(self.dir.name, "other")
        os.makedirs(os.path.join(other, "mirrors"))
        out = report(False, [(MEMCHR, no_mirror(MEMCHR))])
        done = self.run_script("--binary", self.stand_in(out, 1), "--mirrors", other)
        self.assertEqual(done.returncode, 1)
        self.assertIn("sync failed (exit 1):", done.stderr)
        self.assertNotIn("--mirrors <that root>", done.stderr)


if __name__ == "__main__":
    unittest.main()
