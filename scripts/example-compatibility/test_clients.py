"""Run directly. Set EXOGRAPH to include the portable binary."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check

SCRIPT = Path(__file__).with_name("clients.py").resolve()


class Clients(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.profile = self.base / "profile"
        self.profile.mkdir()
        (self.profile / "AGENTS.md").write_text("private canary")
        self.calls = self.base / "calls"

    def binary(self, name, body, version="sys.exit(print('exograph 0.2.0'))"):
        path = self.base / name
        path.write_text(f"""#!{sys.executable}
from pathlib import Path
import os, sys
assert Path.home() == Path.cwd() != Path({str(self.profile)!r})
assert 'TOKEN' not in os.environ and 'EXOGRAPH_ROOT' not in os.environ
with open({str(self.calls)!r}, 'a') as log:
    print(*sys.argv[1:], file=log)
if sys.argv[1:] == ['--version']:
    {version}
{body}
""")
        path.chmod(0o700)
        return path

    def compare(self, *entries, code=1):
        args = [arg for entry in entries for arg in ("--client", *entry)]
        # Version, three help calls, all six drivers (including recovery)
        # and room for checkout identification, copying and hashing.
        budget = 4 * check.PROBE_SECONDS + sum(case.seconds for case in check.CASES)
        budget += check.CODEX.seconds + 60 + 30
        result = subprocess.run(
            [sys.executable, "-B", SCRIPT, *args], text=True, capture_output=True,
            timeout=budget * len(entries),
            env=dict(os.environ, HOME=str(self.profile), CODEX_HOME=str(self.profile),
                     CLAUDE_CONFIG_DIR=str(self.profile), TMPDIR=str(self.base),
                     TOKEN="private canary", EXOGRAPH_ROOT=str(self.profile)),
        )
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(list(self.profile.iterdir()), [self.profile / "AGENTS.md"])
        self.assertEqual((self.profile / "AGENTS.md").read_text(), "private canary")
        self.assertNotIn(str(self.base), result.stdout)
        self.assertNotIn("canary", result.stdout)
        if code == 2:
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)["clients"]

    def test_same_version_alias_copy_missing_and_distinct_requests(self):
        old = self.binary("old binary", """sys.exit(f'exograph: unknown command "{sys.argv[1]}"')""")
        bad = self.binary("broken", "sys.exit('private canary')")
        alias = self.base / "alias"
        alias.symlink_to(old)
        copy = shutil.copy(old, self.base / "copy")
        rows = self.compare(
            ("old", old, "codex-workflow"), ("bad", bad, "codex-workflow"),
            ("alias", alias, "reconcile-append, codex-workflow"),
            ("missing", self.base / "missing", "codex-workflow"),
            ("copy", copy, "reconcile-append"),
        )
        self.assertEqual([r["label"] for r in rows], ["old", "bad", "alias", "missing", "copy"])
        original, broken, linked, missing, copied = rows
        for row in (original, broken, linked, copied):
            self.assertEqual(row["version"], "0.2.0")
            self.assertEqual(row["connection"], "unverified")
            self.assertEqual(row["observed_client_behavior"], "unverified")
        digest = hashlib.sha256(old.read_bytes()).hexdigest()
        for row in (original, linked, copied):
            self.assertEqual(row["binary_sha256"], digest)
        self.assertNotEqual(broken["binary_sha256"], digest)
        self.assertIsNone(missing["binary_sha256"])
        self.assertEqual(missing["results"][0]["status"], "missing_prerequisite")
        self.assertEqual(broken["results"][0]["status"], "incompatible_response")
        result, = original["results"]
        self.assertEqual(result["status"], "unavailable_command")
        self.assertEqual(result["simulated_recall"], "unknown")
        self.assertIn("WORKFLOW.md", result["fallback"])
        self.assertEqual(linked["results"], [*copied["results"], result])
        self.assertCountEqual(self.calls.read_text().splitlines(), [
            "--version", "--version", "codex-workflow --help", "codex-workflow --help",
            "reconcile-append --help",
        ])

    def test_change_during_probe_discards_result_and_rechecks_aliases(self):
        alias = self.base / "alias"
        binary = self.binary("original", f"""
Path({str(alias)!r}).unlink()
sys.exit('exograph: unknown command "codex-workflow"')
""")
        alias.symlink_to(binary)
        stable, changed = self.compare(("stable", binary, "codex-workflow"),
                                       ("changed", alias, "codex-workflow"))
        self.assertEqual(stable["results"][0]["status"], "unavailable_command")
        self.assertChanged(changed)

    def test_first_copy_vanishes_before_its_group_runs(self):
        first = self.binary("first", """sys.exit('exograph: unknown command "codex-workflow"')""")
        sibling = shutil.copy(first, self.base / "sibling")
        earlier = self.binary("earlier", f"Path({str(first)!r}).unlink()")
        _, changed, stable = self.compare(("earlier", earlier, "codex-workflow"),
                                          ("changed", first, "codex-workflow"),
                                          ("stable", sibling, "codex-workflow"))
        self.assertChanged(changed)
        self.assertEqual(stable["results"][0]["status"], "unavailable_command")
        self.assertEqual(self.calls.read_text().splitlines(), ["--version", "codex-workflow --help"] * 2)

    def assertChanged(self, row):
        self.assertIsNone(row["binary_sha256"])
        self.assertIsNone(row["version"])
        result, = row["results"]
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["step"], "binary changed")
        self.assertEqual(result["simulated_recall"], "unknown")

    def test_replaced_binary_never_runs_and_cannot_claim_previous_result(self):
        path = self.base / "replace"
        marker = self.base / "unexpected"
        replacement = self.binary("replacement", f"Path({str(marker)!r}).touch()")
        binary = self.binary(
            "replace", """sys.exit('exograph: unknown command "codex-workflow"')""",
            f"Path({str(replacement)!r}).replace({str(path)!r}); sys.exit(print('exograph 0.2.0'))",
        )
        row, = self.compare(("changed", binary, "codex-workflow"))
        self.assertChanged(row)
        self.assertFalse(marker.exists())
        self.assertEqual(self.calls.read_text().splitlines(), ["--version", "codex-workflow --help"])

    def not_launchable(self, path):
        """Spellings of an executable that the system refuses to launch."""
        spellings = [f"{path}/", f"{path}/."]
        for spelling in spellings:
            with self.assertRaises(NotADirectoryError):
                subprocess.run([spelling, "--version"], capture_output=True, cwd=self.base,
                               env=dict(HOME=str(self.base)))
        return spellings

    def assertNotTheExecutable(self, row):
        self.assertIsNone(row["binary_sha256"])
        self.assertIsNone(row["version"])
        result, = row["results"]
        self.assertEqual(result["status"], "missing_prerequisite")
        self.assertEqual(result["step"], "binary")
        self.assertEqual(result["simulated_recall"], "unknown")

    def test_path_ending_in_slash_or_slash_dot_is_not_the_executable(self):
        binary = self.binary("valid", """sys.exit('exograph: unknown command "codex-workflow"')""")
        alias = self.base / "alias"
        alias.symlink_to(binary)
        slash, dot = self.not_launchable(binary)
        linked_slash, linked_dot = self.not_launchable(alias)
        self.assertFalse(self.calls.exists())
        # A refused spelling comes first, so it cannot borrow an earlier result.
        rows = self.compare(("slash", slash, "codex-workflow"), ("valid", binary, "codex-workflow"),
                            ("dot", dot, "codex-workflow"), ("linked-slash", linked_slash, "codex-workflow"),
                            ("linked-dot", linked_dot, "codex-workflow"))
        self.assertEqual([r["label"] for r in rows],
                         ["slash", "valid", "dot", "linked-slash", "linked-dot"])
        valid = rows.pop(1)
        self.assertEqual(valid["binary_sha256"], hashlib.sha256(binary.read_bytes()).hexdigest())
        self.assertEqual(valid["version"], "0.2.0")
        self.assertEqual(valid["results"][0]["status"], "unavailable_command")
        for row in rows:
            self.assertNotTheExecutable(row)
        self.assertEqual(self.calls.read_text().splitlines(), ["--version", "codex-workflow --help"])

    def test_only_refused_spellings_run_nothing(self):
        binary = self.binary("valid", "sys.exit(1)")
        for row in self.compare(*((f"refused-{n}", spelling, "codex-workflow,reconcile-append")
                                  for n, spelling in enumerate(self.not_launchable(binary)))):
            self.assertIsNone(row["binary_sha256"])
            self.assertEqual([(r["status"], r["step"]) for r in row["results"]],
                             [("missing_prerequisite", "binary")] * 2)
        self.assertFalse(self.calls.exists())

    def test_bad_help_does_not_hide_other_probes(self):
        binary = self.binary("bad-help", """
if sys.argv[1:] == ["--help"]:
    sys.exit("private canary")
sys.exit(f'exograph: unknown command "{sys.argv[1]}"')
""")
        row, = self.compare(("one", binary, "client-freshness,recorded-history,codex-workflow"))
        self.assertEqual([r["status"] for r in row["results"]],
                         ["incompatible_response", "incompatible_response", "unavailable_command"])
        self.assertEqual(self.calls.read_text().splitlines(),
                         ["--version", "--help", "codex-workflow --help"])

    def test_harness_allows_each_launch_the_full_six_workflows(self):
        done = subprocess.CompletedProcess([], 0, '{"clients":[]}', "")
        entry = ("one", SCRIPT, "verify-citations")
        with patch.object(subprocess, "run", return_value=done) as run:
            self.compare(entry, ("two", *entry[1:]), code=0)
        self.assertGreater(run.call_args.kwargs["timeout"], 2 * (4 * 5 + 120 + 5 * 60))

    def test_advertised_call_must_still_pass_the_citation_smoke_test(self):
        row, = self.compare(("partial", SCRIPT.with_name("incomplete.py"), "verify-citations"))
        result, = row["results"]
        self.assertEqual(result["status"], "incompatible_response")
        self.assertEqual(result["step"], "Citations.test_pager_two_hops")

    def test_recovery_does_not_require_version(self):
        binary = self.binary("bad-version", """sys.exit('exograph: unknown command "reconcile-append"')""",
                             "sys.exit('private canary')")
        row, = self.compare(("one", binary, "codex-workflow,reconcile-append"))
        self.assertIsNone(row["version"])
        self.assertEqual([r["status"] for r in row["results"]],
                         ["incompatible_response", "unavailable_command"])

    def test_reject_all_invalid_inputs_before_running_any_probe(self):
        binary = self.binary("trusted", "sys.exit(1)")
        good = ("one", binary, "codex-workflow")
        for invalid in (good, ("", binary, "codex-workflow"), ("two", "exograph", "codex-workflow"),
                        ("two", binary, "--help"), ("two", binary, "serve"),
                        ("two", binary, "codex-workflow", "serve")):
            with self.subTest(entry=invalid):
                self.compare(good, invalid, code=2)
                self.assertFalse(self.calls.exists())

    @unittest.skipUnless(os.environ.get("EXOGRAPH") and shutil.which("git"), "set EXOGRAPH and Git")
    def test_portable(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        good = ("checkout", binary, "codex-workflow,client-freshness,reconcile-append,"
                "verify-citations,recorded-history,installed-handoff")
        missing_client = next((p for p in ("claude", "codex") if not shutil.which(p)), None)
        before = set(self.base.iterdir())
        row, = self.compare(good, code=int(bool(missing_client)))
        self.assertEqual(set(self.base.iterdir()), before)
        self.assertEqual([r["status"] for r in row["results"][:-1]], ["pass"] * 5)
        handoff = row["results"][-1]
        if missing_client:
            self.assertEqual(handoff["status"], "missing_prerequisite")
            self.assertEqual(handoff["step"], missing_client)
            self.assertEqual(handoff["simulated_recall"], "unknown")
        else:
            self.assertEqual(handoff["status"], "pass")
            self.assertEqual(handoff["simulated_recall"], "pass")
        self.assertEqual(row["results"][0]["simulated_recall"], "pass")
        self.assertEqual(row["connection"], "unverified")
        self.assertEqual(row["observed_client_behavior"], "unverified")
        _, missing = self.compare(("checkout", binary, "codex-workflow"),
                                  ("old", SCRIPT.with_name("incomplete.py"), "codex-workflow"))
        self.assertEqual(missing["results"][0]["passing_binary_labels"], ["checkout"])

    @unittest.skipUnless(os.environ.get("EXOGRAPH") and shutil.which("git"), "set EXOGRAPH and Git")
    def test_portable_passes_only_under_its_exact_launch_path(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        slash, dot = self.not_launchable(binary)
        refused_first, valid, refused_last, old = self.compare(
            ("slash", slash, "codex-workflow"), ("checkout", binary, "codex-workflow"),
            ("dot", dot, "codex-workflow"),
            ("old", SCRIPT.with_name("incomplete.py"), "codex-workflow"))
        self.assertEqual(valid["binary_sha256"], hashlib.sha256(binary.read_bytes()).hexdigest())
        self.assertEqual(valid["results"], [dict(workflow="codex-workflow", status="pass",
                                                 simulated_recall="pass")])
        self.assertNotTheExecutable(refused_first)
        self.assertNotTheExecutable(refused_last)
        self.assertEqual(old["results"][0]["passing_binary_labels"], ["checkout"])


if __name__ == "__main__":
    unittest.main()
