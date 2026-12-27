"""Run with python3 scripts/example-compatibility/test_check.py -v."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "incomplete.py"


class Matrix(unittest.TestCase):
    def matrix(self, *binaries, code=1, **env):
        args = [arg for binary in binaries for arg in ("--binary", binary)]
        result = subprocess.run(
            [sys.executable, "-B", HERE / "check.py", *args],
            env={**os.environ, **env}, capture_output=True, timeout=180,
        )
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_missing_binary_and_incomplete_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "python3").symlink_to(sys.executable)
            missing, partial = self.matrix(Path(tmp) / "missing", FIXTURE, PATH=tmp)
        self.assertIsNone(missing["version"])
        self.assertEqual(len(missing["results"]), 4)
        for row in missing["results"]:
            self.assertEqual(row["status"], "missing_prerequisite")
        self.assertEqual(partial["version"], "0.0.0-fixture")
        rows = {row["workflow"]: row for row in partial["results"]}
        self.assertEqual(rows["verify-citations"]["status"], "incompatible_response")
        self.assertEqual(rows["installed-handoff"]["status"], "missing_prerequisite")
        self.assertEqual(rows["installed-handoff"]["step"], "git")
        for name in ("recorded-history", "client-freshness"):
            self.assertEqual(rows[name]["status"], "unavailable_command")
            self.assertEqual(rows[name]["step"], "serve")

    def test_skipped_check_is_not_a_pass(self):
        case = check.CASES[-1]
        with patch.object(check, "run", return_value=(0, "Ran 1 test in 0.01s\n\nOK (skipped=1)")):
            with self.assertRaises(check.Stop) as caught:
                check.smoke(case, FIXTURE, case.commands)
        self.assertEqual(caught.exception.status, "inconclusive")

    def test_handoff_needs_explicit_pass(self):
        case = check.CASES[1]
        with patch.object(check.shutil, "which", return_value="present"), \
                patch.object(check, "run", return_value=(0, "  ok  setup\n")):
            with self.assertRaises(check.Stop) as caught:
                check.smoke(case, FIXTURE, case.commands)
        self.assertEqual(caught.exception.status, "inconclusive")

    def test_group_cleanup_does_not_mask_the_result_of_an_exited_child(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                check.os, "killpg", side_effect=PermissionError):
            self.assertEqual(check.run([sys.executable, "-c", "pass"], Path(tmp),
                                       FIXTURE, "probe", 5), (0, ""))

    def test_timeout_and_output_limit(self):
        for program, reason in (("import time; time.sleep(10)", "timeout"),
                                ("print('x' * 70000)", "output limit")):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(check.Stop) as caught:
                    check.run([sys.executable, "-c", program], Path(tmp), FIXTURE, "probe", 1)
                self.assertEqual(caught.exception.status, "inconclusive")
                self.assertEqual(caught.exception.step, "probe " + reason)

    def test_missing_input_does_not_run_a_partial_case(self):
        case = check.CASES[0]
        with tempfile.TemporaryDirectory() as tmp, patch.object(check, "REPO", Path(tmp)):
            with self.assertRaises(check.Stop) as caught:
                check.smoke(case, FIXTURE, case.commands)
        self.assertEqual(caught.exception.status, "missing_prerequisite")
        self.assertEqual(caught.exception.step, case.driver)

    def test_temporary_home_and_redacted_bad_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "bad response"
            marker = Path(tmp) / "marker"
            binary.write_text(f"""#!{sys.executable}
import os
from pathlib import Path
home = Path.home()
assert home == Path.cwd()
assert "EXOGRAPH_ROOT" not in os.environ and "TOKEN" not in os.environ
Path({str(marker)!r}).write_text(str(home))
print("unexpected private output")
""")
            binary.chmod(0o700)
            alias = Path(tmp) / "link"
            alias.symlink_to(tmp, target_is_directory=True)
            report, = self.matrix(binary, HOME=tmp, EXOGRAPH_ROOT=tmp, TOKEN="test", TMPDIR=str(alias))
            self.assertFalse(Path(marker.read_text()).exists())
            self.assertNotIn("private", json.dumps(report))
            self.assertNotIn(tmp, json.dumps(report))
            for row in report["results"]:
                self.assertEqual(row["status"], "incompatible_response")
                self.assertEqual(row["step"], "--version")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH and install both clients")
    def test_portable(self):
        report, = self.matrix(os.environ["EXOGRAPH"], code=0)
        self.assertTrue(report["version"])
        self.assertEqual([row["status"] for row in report["results"]], ["pass"] * 4)


if __name__ == "__main__":
    unittest.main()
