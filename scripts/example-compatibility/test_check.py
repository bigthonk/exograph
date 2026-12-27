"""Run with python3 scripts/example-compatibility/test_check.py -v."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import check

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "incomplete.py"


class Matrix(unittest.TestCase):
    def matrix(self, *binaries, code=1, **env):
        args = [arg for binary in binaries for arg in ("--binary", binary)]
        budget = 2 * check.PROBE_SECONDS + sum(case.seconds for case in check.CASES)
        result = subprocess.run(
            [sys.executable, "-B", HERE / "check.py", *args],
            env={**os.environ, **env}, capture_output=True, timeout=(budget + 30) * len(binaries),
        )
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_outer_timeout_allows_every_step_for_each_binary(self):
        done = subprocess.CompletedProcess([], 0, b"[]", b"")
        with patch.object(subprocess, "run", return_value=done) as run:
            self.matrix(FIXTURE, FIXTURE, code=0)
        self.assertGreater(run.call_args.kwargs["timeout"], 2 * (5 + 5 + 60 + 120 + 60 + 60))

    def test_confirmed_drivers_pass_the_matrix(self):
        replies = [
            "exograph 0.2.0", "Usage:\n  exograph call\n  exograph sync\n"
            "  exograph init\n  exograph serve",
            "Ran 2 tests in 0.5s\n\nOK\n", "  ok  conflict\nPASS\n",
            "Ran 2 tests in 0.1s\n\nOK\n", "Ran 1 test in 1.2s\n\nOK\n",
        ]
        with (patch.object(sys, "argv", ["check.py", "--binary", str(FIXTURE)]),
              patch.object(sys, "stdout", new_callable=io.StringIO) as output,
              patch.object(check.shutil, "which", return_value="present"),
              patch.object(check, "run", side_effect=[(0, text) for text in replies])):
            self.assertEqual(check.main(), 0)
        report, = json.loads(output.getvalue())
        self.assertEqual([row["status"] for row in report["results"]], ["pass"] * 4)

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

        with patch.object(check.shutil, "which", return_value="present"):
            handoff = check.check(FIXTURE)["results"][1]
        self.assertEqual(handoff["status"], "unavailable_command")
        self.assertEqual(handoff["step"], "sync")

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

    def test_group_is_never_signalled_after_reaping(self):
        def before_reap(pid, sig):
            # A reaped child has no waitable status and its PID can be reused.
            status = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
            self.assertEqual(status.si_pid, pid)

        with tempfile.TemporaryDirectory() as tmp, patch.object(
                check.os, "killpg", side_effect=before_reap) as signal_group:
            for code in (0, 1):
                result = check.run([sys.executable, "-c", f"raise SystemExit({code})"],
                                   Path(tmp), FIXTURE, "probe", 5)
                self.assertEqual(result, (code, ""))
            if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
                self.assertEqual(signal_group.call_count, 2)

    def test_no_group_signal_after_wait_without_wnowait(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(check, "os", wraps=os) as platform:
            del platform.WNOWAIT
            platform.killpg = Mock()
            result = check.run([sys.executable, "-c", "pass"], Path(tmp), FIXTURE, "probe", 5)
            self.assertEqual(result, (0, ""))
            platform.killpg.assert_not_called()

    def test_timeout_and_output_limit(self):
        for program, reason in (("import time; time.sleep(10)", "timeout"),
                                ("import os, time; os.close(1); os.close(2); time.sleep(10)", "timeout"),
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
assert home == Path.cwd().resolve()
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

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live comparison")
    def test_portable(self):
        missing = next((p for p in ("git", "claude", "codex") if not shutil.which(p)), None)
        report, = self.matrix(os.environ["EXOGRAPH"], code=int(bool(missing)))
        self.assertTrue(report["version"])
        expected = ["pass"] * 4
        if missing:
            expected[1] = "missing_prerequisite"
            self.assertEqual(report["results"][1]["step"], missing)
        self.assertEqual([row["status"] for row in report["results"]], expected)


if __name__ == "__main__":
    unittest.main()
