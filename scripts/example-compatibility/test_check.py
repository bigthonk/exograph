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

    def read(self, files, *left_out, folders=()):
        """The same checkout, and with the faults the listed folders that no import needed."""
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            return imports.read(Path(tmp), [name for name in files if name not in left_out], folders)

    def stopped(self, case, repo=check.REPO):
        """Where smoke stops a case as a fault of the check. No driver may have been started."""
        with (patch.object(check, "REPO", repo), patch.object(check, "run") as run,
              patch.object(check.shutil, "which", return_value="present")):
            with self.assertRaises(check.Stop) as caught:
                check.smoke(case, FIXTURE, case.commands)
        run.assert_not_called()
        self.assertEqual(caught.exception.status, "check_fault")
        return caught.exception.step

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

    def test_a_folder_that_is_no_package_is_not_a_module(self):
        def said(module="mcp"):
            return [("app/main.py", f"line 1 imports {module}, which is in no folder of the case and not standard")]

        # The Rust folder src/mcp, a folder of Python files without __init__.py, and one of notes.
        for inside in ("mod.rs", "run.py", "tools/list.py", "README.md"):
            for text in ("import mcp\n", "from mcp import run\n", "import mcp.run\n", "from mcp.tools import list\n"):
                module = "mcp.tools" if "tools " in text else "mcp.run" if text == "import mcp.run\n" else "mcp"
                with self.subTest(inside=inside, text=text):
                    # In a listed folder, and beside the importing file.
                    files = {"app/main.py": text, f"src/mcp/{inside}": ""}
                    self.assertEqual(self.read(files, folders=("src",)), (said(module), ["src"]))
                    self.assertEqual(self.faults({"app/main.py": text, f"app/mcp/{inside}": ""}), said(module))
                    # Such a folder does not stand in for the module that another folder has.
                    files["eval/mcp.py"] = ""
                    self.assertEqual(self.read(files, folders=("src", "eval")), ([], ["src"]))
                    self.assertEqual(self.faults(files, "eval/mcp.py", folders=("src", "eval")),
                                     [("eval/mcp.py", f"app/main.py line 1 imports {module}")])
                    self.assertEqual(self.read(files, "eval/mcp.py", folders=("src",)), (said(module), ["src"]))
        # import json can use the standard library. src/json/mod.rs leaves src unused.
        self.assertEqual(self.read({"app/main.py": "import json\n", "src/json/mod.rs": ""}, folders=("src",)),
                         ([], ["src"]))
        # Below a package a plain folder still leads on to the files in it.
        files = {"a/main.py": "import pkg.plain.leaf\n", "a/pkg/__init__.py": "", "a/pkg/plain/leaf.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "a/pkg/plain/leaf.py"),
                         [("a/pkg/plain/leaf.py", "a/main.py line 1 imports pkg.plain.leaf")])

    def test_a_standard_name_that_the_checkout_has_in_an_unlisted_folder_has_to_be_copied(self):
        def said(line, module="statistics"):
            return (f"examples/a/main.py line {line} imports {module}, a standard name"
                    " that this file outside the folders of the case has too")

        text = "import json\nimport statistics\nfrom statistics import mean\n"
        for own in ("examples/b/statistics.py", "eval/deep/er/statistics/__init__.py", "examples/statistics.py"):
            files = {"examples/a/main.py": text, own: ""}
            with self.subTest(own=own):
                self.assertEqual(self.faults(files), [])
                self.assertEqual(self.faults(files, own), [(own, said(2)), (own, said(3))])
                # A folder elsewhere in the list changes nothing, and it is told as not needed.
                self.assertEqual(self.read(files, own, folders=("examples/c",)),
                                 ([(own, said(2)), (own, said(3))], ["examples/c"]))
        # Every file of that name counts, and only the first name of a module is looked for.
        files = {"examples/a/main.py": "import xml.dom, os.path\n", "examples/b/xml.py": "", "eval/xml/__init__.py": "",
                 "eval/dom.py": "", "eval/path.py": ""}
        self.assertEqual(self.faults(files, "examples/b/xml.py", "eval/xml/__init__.py"), [
            ("eval/xml/__init__.py", said(1, "xml.dom")), ("examples/b/xml.py", said(1, "xml.dom"))])
        # In a listed folder it is a module of the case like any other.
        files = {"examples/a/main.py": text, "examples/b/statistics.py": ""}
        self.assertEqual(self.faults(files, "examples/b/statistics.py", folders=("examples/b",)), [
            ("examples/b/statistics.py", "examples/a/main.py line 2 imports statistics"),
            ("examples/b/statistics.py", "examples/a/main.py line 3 imports statistics")])
        # A folder of that name is no module, and a relative import never reaches the standard library.
        self.assertEqual(self.faults({"examples/a/main.py": text, "examples/b/statistics/notes.py": ""}), [])
        self.assertEqual(self.faults({"examples/a/main.py": "from . import statistics\n", "eval/statistics.py": ""},
                                     "eval/statistics.py"), [])
        # Searched besides examples and eval: the top folders that the case takes a file or a folder from.
        said = ("tools/a/main.py line 1 imports statistics, a standard name"
                " that this file outside the folders of the case has too")
        files = {"tools/a/main.py": "import statistics\nimport helper\n", "tools/a/helper.py": "",
                 "lib/deep/helper.py": "", "tools/far/statistics.py": "", "lib/far/statistics.py": ""}
        both = ("tools/far/statistics.py", "lib/far/statistics.py")
        self.assertEqual(self.faults(files, *both),
                         [("lib/far/statistics.py", said), ("tools/far/statistics.py", said)])
        self.assertEqual(self.faults(files, *both, "lib/deep/helper.py", folders=("lib/deep",)), [
            ("lib/far/statistics.py", said), ("tools/far/statistics.py", said),
            ("lib/deep/helper.py", "tools/a/main.py line 2 imports helper")])
        self.assertEqual(self.faults({"tools/a/main.py": "import statistics, helper\n", "lib/helper.py": "",
                                      "lib/far/statistics.py": ""}, "lib/far/statistics.py", folders=("lib",)),
                         [("lib/far/statistics.py", said)])
        # Nothing outside the checkout is searched, whatever the list says.
        with patch.object(imports, "modules", return_value={}) as searched:
            self.assertEqual(self.read({"tools/a/main.py": "import statistics\n", "top.py": ""},
                                       folders=("/", "/etc", "..", "../far", ".", "lib/deep")),
                             ([], ["/", "/etc", "..", "../far", ".", "lib/deep"]))
        self.assertEqual(searched.call_args.args[1], {"examples", "eval", "tools", "lib"})
        # Known limit: a file of that name in a top folder that the case does not touch is not found.
        self.assertEqual(self.faults(files, *both, "lib/deep/helper.py"), [("tools/far/statistics.py", said)])

    def test_a_listed_folder_that_no_import_needs_is_told(self):
        files = {"a/main.py": "import helper, near, json\n", "a/near.py": "", "lib/helper.py": "",
                 "other/thing.py": "", "other/json/notes.py": ""}
        for folders, unused in ((("lib",), []), (("lib", "other"), ["other"]), (("lib", "missing"), ["missing"]),
                                (("other", "lib", "docs"), ["other", "docs"]),
                                # Python searches the folder of a started file anyway.
                                (("a", "lib"), ["a"])):
            with self.subTest(folders=folders):
                self.assertEqual(self.read(files, folders=folders), ([], unused))
                with tempfile.TemporaryDirectory() as tmp:
                    self.assertEqual(imports.unused(Path(tmp), [], folders), list(folders))
        # A file of another folder that takes a module from it does need it.
        files["b/tool.py"] = "import near\n"
        self.assertEqual(self.read(files, folders=("a", "lib")), ([], []))
        # A relative import does not go by sys.path, and an uncopied match is a use all the same.
        files = {"p/__init__.py": "", "p/tool.py": "", "p/q/__init__.py": "", "p/q/a.py": "from .. import tool\n"}
        self.assertEqual(self.read(files, folders=("p",)), ([], ["p"]))
        files = {"a/main.py": "import helper\n", "lib/helper.py": ""}
        self.assertEqual(self.read(files, "lib/helper.py", folders=("lib",)),
                         ([("lib/helper.py", "a/main.py line 1 imports helper")], []))

    OPEN = ", which is in no folder of the case and not standard"

    def test_every_case_lists_the_folders_its_imports_need_and_no_others(self):
        self.assertGreater(len(cases()), len(check.CASES))
        self.assertEqual(len(cases()), 5)
        for case in cases():
            with self.subTest(case=case.name):
                self.assertEqual(imports.read(check.REPO, (case.driver, *case.files), case.folders,
                                              require_added=True), ([], []))
                for folder in case.folders:
                    self.assertTrue((check.REPO / folder).is_dir(), folder)

    def test_a_folder_left_out_of_the_list_of_any_case_is_noticed(self):
        listed = 0
        for case in cases():
            names = (case.driver, *case.files)
            for folder in case.folders:
                listed += 1
                rest = tuple(other for other in case.folders if other != folder)
                with self.subTest(case=case.name, left_out=folder):
                    found, unused = imports.read(check.REPO, names, rest)
                    self.assertTrue(found)
                    for path, reason in found:
                        self.assertIn(path, names)
                        self.assertTrue(reason.endswith(self.OPEN), reason)
                    self.assertEqual(unused, [])
                    self.assertEqual(self.stopped(check.Case(**{**vars(case), "folders": rest})), found[0][0])
        # verify-citations lists none. test_a_folder_that_a_driver_adds... gives every case one more to forget.
        self.assertEqual(listed, 9)

    def test_a_wrong_folder_in_the_list_of_any_case_is_noticed(self):
        listed = 0
        for case in cases():
            for folder in case.folders:
                # The modules that are in the right folder itself, as the files of a case name them.
                inside = [name for name in case.files if Path(name).parent == Path(folder)]
                # `crates` has the Rust folder crates/exo_mcp where eval has mcp.py. The others are Python folders.
                listed += 1
                for wrong in ("crates", "scripts/ci-scope", "examples/no-such-folder"):
                    for files in {case.files, tuple(name for name in case.files if name not in inside)}:
                        stale = check.Case(**{**vars(case), "files": files, "folders": tuple(
                            wrong if other == folder else other for other in case.folders)})
                        names = (stale.driver, *stale.files)
                        with self.subTest(case=case.name, folder=folder, wrong=wrong, files=len(files)):
                            found, unused = imports.read(check.REPO, names, stale.folders)
                            self.assertTrue(found)
                            for path, reason in found:
                                self.assertIn(path, names)
                                self.assertTrue(reason.endswith(self.OPEN), reason)
                            # Without the files of the right folder, another folder can lose its only use.
                            self.assertIn(wrong, unused)
                            if files == case.files:
                                self.assertEqual(unused, [wrong])
                            self.assertEqual(self.stopped(stale), found[0][0])
        self.assertEqual(listed, 9)
        # The example of the review: recorded-history without eval/mcp.py and with crates for eval.
        history = next(case for case in check.CASES if case.name == "recorded-history")
        stale = check.Case(**{**vars(history), "files": tuple(name for name in history.files if name != "eval/mcp.py"),
                              "folders": ("examples/current-answer", "crates")})
        self.assertTrue((check.REPO / "crates/exo_mcp").is_dir())
        found, unused = imports.read(check.REPO, (stale.driver, *stale.files), stale.folders)
        self.assertEqual([path for path, _ in found], ["examples/recorded-history/snapshot.py"])
        self.assertTrue(found[0][1].endswith("imports mcp" + self.OPEN), found)
        self.assertEqual(self.stopped(stale), "examples/recorded-history/snapshot.py")

    def test_a_folder_too_many_in_the_list_of_any_case_is_noticed(self):
        for case in cases():
            names = (case.driver, *case.files)
            # Other folders, one that is not there, and the driver's own, which Python searches anyway.
            for extra in ("src", "scripts/ci-scope", "docs", "examples/no-such-folder",
                          Path(case.driver).parent.as_posix()):
                with self.subTest(case=case.name, extra=extra):
                    self.assertEqual(imports.read(check.REPO, names, (extra, *case.folders)), ([], [extra]))
                    longer = check.Case(**{**vars(case), "folders": (*case.folders, extra)})
                    self.assertEqual(self.stopped(longer), extra)
        # One that has a module of a name the case imports is not without use: its file has to be copied.
        workflow, clash = check.CODEX, "eval/time_axes/run.py"
        folders = (*workflow.folders, "eval/time_axes")
        self.assertEqual(imports.read(check.REPO, (workflow.driver, *workflow.files), folders),
                         ([(clash, f"{workflow.driver} line 12 imports run")], []))
        self.assertEqual(self.stopped(check.Case(**{**vars(workflow), "folders": folders})), clash)

    def test_a_folder_that_a_driver_adds_and_its_case_does_not_list_is_noticed(self):
        added = "examples/added-folder"
        for case in cases():
            names = (case.driver, *case.files)
            # A new module, one with a standard name, and one whose name is a plain folder where the case looks.
            for module in ("added_helper", "statistics", "shadowed"):
                with self.subTest(case=case.name, module=module), tempfile.TemporaryDirectory() as tmp:
                    repo, own = Path(tmp).resolve(), f"{added}/{module}.py"
                    for name in names:
                        (repo / name).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(check.REPO / name, repo / name)
                    self.assertEqual(imports.read(repo, names, case.folders), ([], []))
                    text = (repo / case.driver).read_text(encoding="utf-8")
                    self.assertTrue(text.endswith("\n"))
                    line = len(text.splitlines()) + 3
                    (repo / case.driver).write_text(
                        text + f"\nsys.path.insert(0, str(Path(__file__).resolve().parents[2] / {added!r}))\n"
                        f"from {module} import thing\n",
                        encoding="utf-8")
                    (repo / own).parent.mkdir(parents=True)
                    (repo / own).write_text("thing = 1\n")
                    for folder in (Path(case.driver).parent.as_posix(), *case.folders, "examples/wrong-folder"):
                        # As eval/freshness is for `freshness`: Python files, and no package.
                        (repo / folder / "shadowed").mkdir(parents=True)
                        (repo / folder / "shadowed" / "run.py").write_text("")

                    def grown(*files, folders=()):
                        return check.Case(**{**vars(case), "files": (*case.files, *files),
                                             "folders": (*case.folders, *folders)})

                    def read(case):
                        return imports.read(repo, (case.driver, *case.files), case.folders)

                    by_name = (own, f"{case.driver} line {line} imports {module}, a standard name"
                                    " that this file outside the folders of the case has too")
                    at_driver = (case.driver, f"line {line} imports {module}{self.OPEN}")
                    forgotten = by_name if module == "statistics" else at_driver
                    # Forgotten: neither the folder nor its file is in the lists.
                    self.assertEqual(read(case), ([forgotten], []))
                    self.assertEqual(self.stopped(case, repo), forgotten[0])
                    # Wrong: another folder is listed for it.
                    wrong = grown(folders=("examples/wrong-folder",))
                    self.assertEqual(read(wrong), ([forgotten], ["examples/wrong-folder"]))
                    self.assertEqual(self.stopped(wrong, repo), forgotten[0])
                    # Even a copied standard namesake cannot excuse a missing search folder.
                    unlisted = (added, f"{case.driver} line {line - 1} adds an unlisted folder to sys.path")
                    self.assertEqual(read(grown(own)), ([unlisted if module == "statistics" else at_driver], []))
                    # The folder is listed and the file is not copied.
                    listed = grown(folders=(added,))
                    self.assertEqual(read(listed), ([(own, f"{case.driver} line {line} imports {module}")], []))
                    self.assertEqual(self.stopped(listed, repo), own)
                    # Both lists are right: nothing is left, so the faults above came from the lists.
                    self.assertEqual(read(grown(own, folders=(added,))), ([], []))
                    # Too many: the right lists and one more folder.
                    extra = grown(own, folders=(added, "examples/wrong-folder"))
                    self.assertEqual(read(extra), ([], ["examples/wrong-folder"]))
                    self.assertEqual(self.stopped(extra, repo), "examples/wrong-folder")

    def test_a_copied_namesake_cannot_hide_a_folder_added_by_any_driver(self):
        for case in cases():
            with self.subTest(case=case.name), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp).resolve()
                for name in (case.driver, *case.files):
                    (repo / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(check.REPO / name, repo / name)
                added = "examples/other"
                (repo / added).mkdir(parents=True)
                (repo / added / "helper.py").write_text("thing = 1\n")
                beside = Path(case.driver).with_name("helper.py").as_posix()
                (repo / beside).write_text("other = 2\n")
                driver = repo / case.driver
                text = driver.read_text()
                driver.write_text("import sys\nfrom pathlib import Path\n"
                                  "ROOT = Path(__file__).resolve().parents[2]\n"
                                  "sys.path.insert(0, str(ROOT / 'examples' / 'other'))\n"
                                  "from helper import thing\n" + text)
                stale = check.Case(**{**vars(case), "files": (*case.files, beside)})
                names = (case.driver, *stale.files)
                self.assertEqual(imports.read(repo, names, case.folders),
                                 ([(added, f"{case.driver} line 4 adds an unlisted folder to sys.path")], []))
                self.assertEqual(self.stopped(stale, repo), added)
                listed = (*case.folders, added)
                self.assertEqual(imports.read(repo, names, listed),
                                 ([(f"{added}/helper.py", f"{case.driver} line 5 imports helper")], []))
                self.assertEqual(imports.read(repo, (*names, f"{added}/helper.py"), listed), ([], []))
                # Conversely a listed, copied namesake can make a folder look used even
                # after the driver has stopped adding it.
                driver.write_text("from helper import thing\n" + text)
                extra = check.Case(**{**vars(stale), "files": (*stale.files, f"{added}/helper.py"), "folders": listed})
                self.assertEqual(self.stopped(extra, repo), added)

    def test_path_additions_are_checked_even_without_an_import(self):
        prelude = "HERE = Path(__file__).resolve().parent\n"
        for line in ("sys.path[:0] = [str(HERE), str(HERE.parent / 'other')]",
                     "sys.path.append(str(HERE.parent / 'other'))",
                     "sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'other'))"):
            with self.subTest(line=line):
                self.assertEqual(self.faults({"examples/a/main.py": prelude + line}),
                                 [("examples/other", "examples/a/main.py line 2 adds an unlisted folder to sys.path")])
        for line in ("sys.path.insert(0, compute())", "sys.path.extend(paths)", "sys.path = paths"):
            with self.subTest(line=line):
                self.assertEqual(self.faults({"main.py": line}), [("main.py", "cannot check sys.path at line 1")])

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
