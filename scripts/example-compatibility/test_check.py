"""Run with python3 scripts/example-compatibility/test_check.py -v."""
import ast
import hashlib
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
import imports

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "incomplete.py"


class Matrix(unittest.TestCase):
    def matrix(self, *binaries, code=1, codex=False, **env):
        args = [arg for binary in binaries for arg in ("--binary", binary)]
        if codex:
            args.append("--codex-workflow")
        budget = 2 * check.PROBE_SECONDS + sum(case.seconds for case in check.CASES)
        result = subprocess.run(
            [sys.executable, "-B", HERE / "check.py", *args],
            env={**os.environ, **env}, capture_output=True, timeout=(budget + 30) * len(binaries),
        )
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_codex_missing_command_and_identity(self):
        missing, partial = self.matrix(HERE / "missing", FIXTURE, codex=True)
        self.assertIsNone(missing["binary_sha256"])
        self.assertEqual(missing["results"][0]["status"], "missing_prerequisite")
        self.assertEqual(partial["binary_sha256"], hashlib.sha256(FIXTURE.read_bytes()).hexdigest())
        if (check.REPO / ".git").exists() and shutil.which("git"):
            head = subprocess.check_output(["git", "-C", check.REPO, "rev-parse", "HEAD"])
            self.assertEqual(partial["checkout_head"], head.decode().strip())
        self.assertEqual(partial["results"], [
            dict(workflow="codex-workflow", status="unavailable_command", step="codex-workflow")
        ])

    def test_codex_bad_help_and_registration_without_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "exograph"
            binary.write_text(f"""#!{sys.executable}
from pathlib import Path
import os, sys
assert "TOKEN" not in os.environ
assert Path(os.environ["CODEX_HOME"]) == Path.home() / ".codex"
if sys.argv[1:] == ["--version"]:
    print("exograph 0.2.0")
elif sys.argv[1:] == ["codex-workflow", "--help"] and Path({tmp!r}, "ready").exists():
    print("  exograph codex-workflow check ROOT PERSON PROJECT")
elif sys.argv[1] == "init" and Path({tmp!r}, "oversize").exists():
    print("x" * 70000)
else:
    print("private diagnostic canary")
""")
            binary.chmod(0o700)
            bad, = self.matrix(binary, codex=True, TOKEN="test")
            self.assertEqual(bad["results"][0]["step"], "codex-workflow --help")
            self.assertEqual(bad["results"][0]["status"], "incompatible_response")
            (Path(tmp) / "ready").touch()
            missing, = self.matrix(binary, codex=True, PATH=tmp)
            self.assertIsNone(missing["checkout_head"])
            self.assertEqual(missing["results"][0]["step"], "git")
            self.assertEqual(missing["results"][0]["status"], "missing_prerequisite")
            if shutil.which("git"):
                report, = self.matrix(binary, codex=True, TOKEN="test", TMPDIR=tmp)
                self.assertEqual(report["results"], [
                    dict(workflow="codex-workflow", status="incompatible_response", step="registration")
                ])
                self.assertNotIn("canary", json.dumps([bad, report]))
                self.assertEqual(sorted(os.listdir(tmp)), ["exograph", "ready"])
                (Path(tmp) / "oversize").touch()
                large, = self.matrix(binary, codex=True)
                self.assertEqual(large["results"][0]["status"], "inconclusive")
                self.assertTrue(large["results"][0]["step"].endswith("output limit"))

    def test_codex_requires_explicit_confirmation(self):
        with patch.object(check.shutil, "which", return_value="present"):
            for result in [(0, ""), (1, "PASS"), (0, "recall"), (1, "recall")]:
                with self.subTest(result=result), patch.object(check, "run", return_value=result):
                    with self.assertRaises(check.Stop) as caught:
                        check.smoke(check.CODEX, FIXTURE, ())
                    self.assertEqual(caught.exception.status, "inconclusive")
                    if result == (1, "recall"):
                        self.assertEqual(caught.exception.step, "scripted recall unknown")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live comparison")
    @unittest.skipUnless(shutil.which("git"), "requires Git for the disposable project")
    def test_codex_portable_uses_only_double_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "codex"
            fake.write_text("#!/bin/sh\n: > \"$0.called\"\nexit 1\n")
            fake.chmod(0o700)
            report, = self.matrix(os.environ["EXOGRAPH"], code=0, codex=True,
                                  HOME=tmp, CODEX_HOME=tmp, TMPDIR=tmp,
                                  PATH=tmp + os.pathsep + os.environ["PATH"])
            self.assertEqual(list(Path(tmp).iterdir()), [fake])
            self.assertNotIn(tmp, json.dumps(report))
            self.assertEqual(report["results"], [dict(workflow="codex-workflow", status="pass")])

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live comparison")
    @unittest.skipUnless(shutil.which("git"), "requires Git for the disposable project")
    def test_codex_unavailable_recall_is_unknown(self):
        # Keep real init, profile, server probes and policy verification. Refuse
        # only the scripted client's calls, which use the supplied executable.
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "refuse"
            binary.write_text(f"""#!{sys.executable}
import json, os, sys
if sys.argv[1] != "serve":
    os.execv({str(Path(os.environ["EXOGRAPH"]).resolve())!r}, sys.argv)
for line in sys.stdin:
    request = json.loads(line)
    if "id" in request:
        print(json.dumps(dict(jsonrpc="2.0", id=request["id"], result={{}})), flush=True)
""")
            binary.chmod(0o700)
            report, = self.matrix(binary, codex=True, TMPDIR=tmp)
            self.assertEqual(report["results"], [
                dict(workflow="codex-workflow", status="inconclusive", step="scripted recall unknown")
            ])
            self.assertEqual(list(Path(tmp).iterdir()), [binary])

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

    def test_handoff_copies_every_module_of_its_folder_that_it_imports(self):
        case = check.CASES[1]
        folder = Path(case.driver).parent
        copied = {case.driver, *case.files}
        for name in sorted(copied):
            if Path(name).parent != folder:
                continue
            for node in ast.walk(ast.parse((check.REPO / name).read_text(encoding="utf-8"))):
                modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else (
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
                for module in modules:
                    local = (folder / f"{module.split('.')[0]}.py").as_posix()
                    if (check.REPO / local).is_file():
                        self.assertIn(local, copied, f"{name} imports {module}")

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


def cases():
    """Every case check.py defines, including the ones outside CASES."""
    return {*check.CASES, *(value for value in vars(check).values() if isinstance(value, check.Case))}


class Imports(unittest.TestCase):
    """What a case copies, held against what its files import. None of this needs a binary."""

    # Started as programs. No file of their case imports them.
    PROGRAMS = {
        "packaging/resolve/install.py", "examples/resolve-mcp/server.py",
        "examples/dev-memory/save.py", "examples/client-freshness/check.py",
        "eval/codex_workflow/codex.py",
    }

    def faults(self, files, *left_out, folders=()):
        """Lay out a small checkout and name every file of it but the ones left out."""
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            return imports.faults(Path(tmp), [name for name in files if name not in left_out], folders)

    def test_every_case_copies_the_modules_its_files_import(self):
        self.assertGreater(len(cases()), len(check.CASES))
        for case in cases():
            with self.subTest(case=case.name):
                self.assertEqual(list(imports.faults(check.REPO, (case.driver, *case.files), case.folders)), [])

    def test_leaving_out_any_imported_file_of_any_case_is_noticed(self):
        programs = set()
        for case in cases():
            names = (case.driver, *case.files)
            for name in case.files:
                if not name.endswith(".py"):
                    continue
                with self.subTest(case=case.name, left_out=name):
                    found = [path for path, _ in imports.faults(
                        check.REPO, [other for other in names if other != name], case.folders)]
                    if name in self.PROGRAMS:
                        programs.add(name)
                        self.assertEqual(found, [])
                    else:
                        self.assertEqual(set(found), {name})
        self.assertEqual(programs, self.PROGRAMS)

    def test_each_way_to_import_is_followed_to_its_file(self):
        files = {
            "app/main.py": "import json, os.path, second\nfrom pathlib import Path\nimport near\n\n\n"
                           "def later():\n    from far import thing\n    import pkg.inner as inner\n"
                           "    from pkg import other\n    from . import beside\n"
                           "    from .pkg.deep import leaf\n",
            "app/__init__.py": "", "app/near.py": "", "app/far.py": "thing = 1\n", "app/pkg/__init__.py": "",
            "app/pkg/inner.py": "", "app/pkg/other.py": "", "app/beside.py": "",
            "app/pkg/deep/__init__.py": "", "app/pkg/deep/leaf.py": "", "app/second.py": "",
            "app/notes.md": "import nothing\n",
        }
        self.assertEqual(self.faults(files), [])
        said = {
            "app/second.py": ["line 1 imports second"],
            "app/near.py": ["line 3 imports near"], "app/far.py": ["line 7 imports far"],
            "app/pkg/inner.py": ["line 8 imports pkg.inner"], "app/pkg/other.py": ["line 9 imports pkg"],
            "app/beside.py": ["line 10 imports ."], "app/pkg/deep/leaf.py": ["line 11 imports .pkg.deep"],
            "app/pkg/deep/__init__.py": ["line 11 imports .pkg.deep"],
            "app/pkg/__init__.py": ["line 8 imports pkg.inner", "line 9 imports pkg",
                                    "line 11 imports .pkg.deep"],
        }
        for name, lines in said.items():
            with self.subTest(left_out=name):
                self.assertEqual(sorted(self.faults(files, name)),
                                 sorted((name, "app/main.py " + line) for line in lines))
        # Two dots name the folder above, and a name that a package defines is not a file.
        files = {"p/__init__.py": "NAME = 1\n", "p/tool.py": "", "p/q/__init__.py": "",
                 "p/q/a.py": "from .. import tool, NAME\nfrom p import NAME, tool\nfrom p import *\n"}
        self.assertEqual(self.faults(files, folders=(".",)), [])
        self.assertEqual(self.faults(files, "p/tool.py", folders=(".",)), [
            ("p/tool.py", "p/q/a.py line 1 imports .."), ("p/tool.py", "p/q/a.py line 2 imports p")])
        # One fault is said once, however many names of a statement lead to it.
        self.assertEqual(self.faults(files, "p/__init__.py", folders=(".",)), [
            ("p/__init__.py", "p/q/a.py line 2 imports p"), ("p/__init__.py", "p/q/a.py line 3 imports p")])

    def test_the_folders_of_a_case_are_searched_and_no_others(self):
        files = {"tools/run.py": "import helper\n", "lib/deep/helper.py": "", "lib/helper.py": "", "helper.py": ""}
        others = ("lib/helper.py", "helper.py")
        self.assertEqual(self.faults(files, *others, folders=("lib/deep",)), [])
        self.assertEqual(self.faults(files, *others, "lib/deep/helper.py", folders=("lib/deep",)),
                         [("lib/deep/helper.py", "tools/run.py line 1 imports helper")])
        # The order of the folders is not modelled, so every match has to be copied.
        self.assertEqual(self.faults(files, *others, folders=("lib/deep", "lib")),
                         [("lib/helper.py", "tools/run.py line 1 imports helper")])
        # A module that no folder of the case has is a fault of its own: a folder may be missing from the list.
        self.assertEqual(self.faults(files, *others), [
            ("tools/run.py", "line 1 imports helper, which is in no folder of the case and not standard")])
        # The folder of another named file is not searched for it.
        self.assertEqual(self.faults({"a/main.py": "import helper\n", "b/helper.py": ""}), [
            ("a/main.py", "line 1 imports helper, which is in no folder of the case and not standard")])

    def test_a_standard_module_needs_no_lookup(self):
        # Python finds venv.scripts, a folder without __init__.py inside a standard package.
        with patch.dict(sys.modules):
            sys.modules.pop("venv", None)
            self.assertEqual(self.faults({"a.py": "import venv.scripts\n"}), [])
            self.assertNotIn("venv", sys.modules)
        text = ("import json, sys, time, os.path, http.client, xml.etree.ElementTree\nfrom os.path import join\n"
                "from concurrent.futures import ThreadPoolExecutor\nfrom __future__ import annotations\n")
        self.assertEqual(self.faults({"a.py": text}), [])
        # A module of the case comes first, whatever the standard library has under its name.
        for own in ("lib/colorsys.py", "lib/colorsys/__init__.py"):
            files = {"app/main.py": "from colorsys import custom_helper\n", own: ""}
            with self.subTest(own=own):
                self.assertEqual(self.faults(files, folders=("lib",)), [])
                self.assertEqual(self.faults(files, own, folders=("lib",)),
                                 [(own, "app/main.py line 1 imports colorsys")])

    def test_a_file_that_cannot_be_read_as_python_is_a_fault(self):
        self.assertEqual(self.faults({"a.py": "def broken(:\n", "b.py": "import json\n", "c.py": "\0"}),
                         [("a.py", "this Python cannot parse it"), ("c.py", "this Python cannot parse it")])

    def stale(self, workflow="recorded-history", helper="examples/recorded-history/handoffs.py"):
        whole = next(case for case in check.CASES if case.name == workflow)
        self.assertIn(helper, whole.files)
        return whole, helper, check.Case(**{
            **vars(whole), "files": tuple(name for name in whole.files if name != helper)})

    def test_an_uncopied_helper_is_the_fault_of_the_check_and_not_of_the_binary(self):
        history, helper, stale = self.stale()
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "exograph"
            binary.write_text(f"""#!{sys.executable}
from pathlib import Path
import sys
if sys.argv[1:] == ["--version"]:
    print("exograph 0.2.0")
elif sys.argv[1:] == ["--help"]:
    print("Usage:\\n  exograph serve")
else:
    Path({tmp!r}, "asked").touch()
    sys.exit(2)
""")
            binary.chmod(0o700)
            with patch.object(check, "CASES", (stale,)):
                report = check.check(binary)
            self.assertEqual(report["results"], [
                dict(workflow="recorded-history", status="check_fault", step=helper)])
            self.assertFalse(Path(tmp, "asked").exists())
            # The same executable with the whole case: now the answer is about the binary.
            with patch.object(check, "CASES", (history,)):
                report = check.check(binary)
            self.assertEqual(report["results"][0]["status"], "incompatible_response")
            self.assertTrue(Path(tmp, "asked").exists())

    def test_the_driver_of_a_stale_case_is_not_started(self):
        # The first helper is imported by a copied file, the second by the driver itself.
        for _, helper, stale in (self.stale(),
                                 self.stale("verify-citations", "scripts/verify-citations/verify.py")):
            with self.subTest(helper=helper), patch.object(check, "run") as run:
                with self.assertRaises(check.Stop) as caught:
                    check.smoke(stale, FIXTURE, stale.commands)
                self.assertEqual((caught.exception.status, caught.exception.step), ("check_fault", helper))
                run.assert_not_called()

    def test_check_finds_its_own_module_in_isolated_mode(self):
        result = subprocess.run([sys.executable, "-I", HERE / "check.py", "--binary", HERE / "missing"],
                                capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (1, b""))
        self.assertEqual({row["status"] for row in json.loads(result.stdout)[0]["results"]},
                         {"missing_prerequisite"})


if __name__ == "__main__":
    unittest.main()
