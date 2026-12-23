#!/usr/bin/env python3
"""Offline runner checks. Pass a real rewrite to also exercise the full evaluation."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run

HERE = Path(__file__).resolve().parent
BINARY = None
ORIGINAL = None


class Runner(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run([sys.executable, HERE / "run.py", "--revision", "test", *args],
                              capture_output=True, text=True)

    def test_no_default_or_path_lookup(self):
        self.assertIn("--binary", self.invoke().stderr)
        self.assertNotEqual(self.invoke("--binary", "python3").returncode, 0)

    def test_incomplete_suites(self):
        for name in ("current", "time_axes"):
            done = subprocess.CompletedProcess([], 0, "incomplete", "")
            self.assertEqual(run.suite_result(name, done)["status"], "error")

    def test_timeout_and_phase_attribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            script = work / "slow.py"
            script.write_text("import time\ntime.sleep(10)\n")
            done = run.checked(work, sys.executable, script, timeout=0.1)
            self.assertEqual(done.returncode, 124)
            phases = ["setup", "source_read", "write", "rebuild"]
            for i, name in enumerate(phases):
                rows = {key: run.skipped("pending") for key in phases}
                completed = {key: {"status": "pass"} for key in phases[:i]}
                (work / "session.json").write_text(json.dumps(completed))
                with patch.object(run, "checked", return_value=done):
                    run.local(work, sys.executable, rows)
                self.assertEqual(rows[name]["status"], "error")

    def test_no_launch_is_not_a_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "check.py"
            script.write_text('print("PASS")\n')
            done = subprocess.run([sys.executable, HERE / "checked.py", sys.executable, script],
                                  capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("did not launch", done.stderr)

    def test_fallback_never_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            marker = path / "ran"
            other = path / "exograph"
            other.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
            other.chmod(0o755)
            script = path / "check.py"
            script.write_text(f"""import subprocess, sys
subprocess.run([sys.executable, "--version"], check=True)
try:
    subprocess.run([{str(other)!r}, "sync"])
except RuntimeError:
    print("PASS")
""")
            done = run.checked(path, sys.executable, script)
            self.assertFalse(marker.exists())
            self.assertIn("PASS", done.stdout)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("unexpected executable", done.stderr)
            self.assertEqual(run.failure(done)["status"], "error")

    def test_replaced_executable_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            selected = path / "selected"
            selected.write_text("#!/bin/sh\nexit 0\n")
            selected.chmod(0o755)
            script = path / "check.py"
            script.write_text("""import subprocess, sys
with open(sys.argv[1], "a") as f:
    f.write("# changed\\n")
subprocess.run([sys.argv[1]])
""")
            done = run.checked(path, selected, script, selected)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("unexpected executable", done.stderr)

    def test_version_alone_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake"
            path.write_text("""#!/bin/sh
case "$1" in
    --version) echo "exograph 0.1.0"; echo '# changed' >> "$0" ;;
    sync) echo '{"ok":true}' ;;
esac
""")
            path.chmod(0o755)
            done = self.invoke("--binary", path)
            self.assertNotEqual(done.returncode, 0)
            setup = json.loads(done.stdout)["classes"]["setup"]
            self.assertEqual(setup["status"], "error")
            self.assertIn("did not build the rewrite index", setup["detail"])
            self.assertIn("changed during evaluation", json.loads(done.stdout)["classes"]["runner"]["detail"])

    def test_original_is_rejected(self):
        if ORIGINAL is None:
            self.skipTest("supply --original for the negative control")
        done = self.invoke("--binary", ORIGINAL)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("did not build the rewrite index", json.loads(done.stdout)["classes"]["setup"]["detail"])

    def test_partial_access_results_cannot_pass(self):
        output = "owner  8 ok  0 wrong\nchain  9 ok  0 wrong\naccess-person 11 ok 1 wrong\n"
        done = subprocess.CompletedProcess([], 1, output, "failure")
        rows = run.access_results(done, {"owner": 8, "chain": 10, "access-person": 12})
        self.assertEqual(rows["set2/owner"]["status"], "pass")
        self.assertEqual(rows["set2/access-person"]["wrong"], 1)
        for name in ("chain", "access-person", "access-delegated", "access2"):
            self.assertEqual(rows["set2/" + name]["status"], "error")

    def test_selected_rewrite(self):
        if BINARY is None:
            self.skipTest("supply --binary for integration")
        done = self.invoke("--binary", BINARY)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        report = json.loads(done.stdout)
        self.assertEqual(report["binary"]["path"], str(BINARY))
        self.assertEqual(report["binary"]["revision_as_given"], "test")
        self.assertTrue(report["platform"])
        self.assertIn("evaluation_revision", report)
        self.assertEqual(len(report["tools_sha256"]), 64)
        for fixture in ("current/cases.json", "time_axes/root/exograph.toml", "compare/sets/set2-org.json"):
            self.assertEqual(len(report["inputs"][fixture]), 64)
        rows = report["classes"]
        for name in ("source_read", "write", "rebuild", "current", "time_axes"):
            self.assertEqual(rows[name]["status"], "pass")
        self.assertEqual(rows["rebuild"]["identical"], 5)
        self.assertEqual(rows["write"]["known_shape_counts"], {"note_append: unknown field 'vault'": 1})
        self.assertEqual(rows["set2/seed"]["writes"], 529)
        self.assertEqual(sum(row["correct"] for row in rows.values() if "correct" in row), 54)
        self.assertEqual(rows["set2/code"]["status"], "skip")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--original", type=Path)
    options, tests = parser.parse_known_args()
    if options.binary:
        BINARY = options.binary.resolve()
    if options.original:
        ORIGINAL = options.original.resolve()
    unittest.main(argv=[sys.argv[0], *tests])
