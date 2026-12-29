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
from importlib.util import find_spec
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

    def faults(self, files, *left_out):
        """Lay out a small checkout and name every file of it but the ones left out. A Path is a link."""
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(text) if isinstance(text, Path) else path.write_text(text)
            return list(imports.faults(Path(tmp), [name for name, text in files.items()
                                                   if name not in left_out and isinstance(text, str)]))

    def test_every_case_copies_the_modules_its_files_import(self):
        self.assertGreater(len(cases()), len(check.CASES))
        for case in cases():
            with self.subTest(case=case.name):
                self.assertEqual(list(imports.faults(check.REPO, (case.driver, *case.files))), [])

    def test_leaving_out_any_imported_file_of_any_case_is_noticed(self):
        programs = set()
        for case in cases():
            names = (case.driver, *case.files)
            for name in case.files:
                if not name.endswith(".py"):
                    continue
                with self.subTest(case=case.name, left_out=name):
                    found = [path for path, _ in imports.faults(
                        check.REPO, [other for other in names if other != name])]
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

    def test_folders_put_on_the_path_are_searched(self):
        for line, added in (
            ("sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib/deep'))", 5),
            ("HERE = Path(__file__).resolve().parent\nsys.path[:0] = [str(HERE.parent / 'lib' / 'deep')]", 6),
            ("TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))\n"
             "sys.path.append(os.path.join(TOP, 'lib', 'deep'))", 6),
        ):
            files = {
                "tools/run.py": f"import os\nimport sys\nfrom pathlib import Path\n{line}\nimport helper\n",
                "lib/deep/helper.py": "", "lib/helper.py": "", "tools/deep/helper.py": "",
            }
            with self.subTest(line=line):
                self.assertEqual(self.faults(files, "lib/helper.py", "tools/deep/helper.py"), [])
                self.assertEqual(
                    self.faults(files, "lib/helper.py", "tools/deep/helper.py", "lib/deep/helper.py"),
                    [("lib/deep/helper.py", f"tools/run.py line {added} imports helper")])

    PATH = ("import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'y'))\n")

    def test_a_module_of_the_same_name_elsewhere_does_not_count(self):
        files = {"x/main.py": self.PATH + "import util\n", "y/util.py": "", "other/util.py": ""}
        self.assertEqual(self.faults(files, "y/util.py"), [("y/util.py", "x/main.py line 4 imports util")])
        # What a plain module exports is not a file, and it has no submodules.
        files = {"a.py": "from far import thing\n", "far.py": "", "thing.py": ""}
        self.assertEqual(self.faults(files, "thing.py"), [])
        files["a.py"] = "import far.thing\n"
        self.assertEqual(self.faults(files, "thing.py"),
                         [("a.py", "line 1 imports far.thing, which no folder of the case has")])

    def test_a_package_without_init_is_followed_through_all_its_folders(self):
        files = {
            "app/main.py": "import pkg\nimport pkg.helper\nfrom pkg import other\nimport json\n",
            "app/pkg/helper.py": "", "app/pkg/other.py": "", "app/json/data.txt": "",
        }
        data = "app/json/data.txt"  # a folder named like a standard module never is that module
        self.assertEqual(self.faults(files, data), [])
        self.assertEqual(self.faults(files, data, "app/pkg/helper.py"),
                         [("app/pkg/helper.py", "app/main.py line 2 imports pkg.helper")])
        self.assertEqual(self.faults(files, data, "app/pkg/other.py"),
                         [("app/pkg/other.py", "app/main.py line 3 imports pkg")])
        # With no file below it, the copy does not have the folder either.
        self.assertEqual(sorted(self.faults(files, data, "app/pkg/helper.py", "app/pkg/other.py")), [
            ("app/pkg", "app/main.py line 1 imports pkg"),
            ("app/pkg/helper.py", "app/main.py line 2 imports pkg.helper"),
            ("app/pkg/other.py", "app/main.py line 3 imports pkg"),
        ])
        # Its modules can lie in several folders of the path, one name here and one there.
        files = {"x/main.py": self.PATH + "from pkg import left, right\nimport pkg.left, pkg.right\n",
                 "x/pkg/left.py": "", "y/pkg/right.py": ""}
        self.assertEqual(self.faults(files), [])
        for lost in ("x/pkg/left.py", "y/pkg/right.py"):
            with self.subTest(lost=lost):
                short = lost[2:-3].replace("/", ".")
                self.assertEqual(self.faults(files, lost), [
                    (lost, "x/main.py line 4 imports pkg"), (lost, f"x/main.py line 5 imports {short}")])
        # A module of the package's name elsewhere changes nothing: its folder need not be on the path.
        files.update({"x/jobs/__init__.py": "", "x/jobs/pkg.py": ""})
        files["x/main.py"] = self.PATH + "import jobs.pkg\nfrom pkg import left, right\n"
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "x/pkg/left.py"), [("x/pkg/left.py", "x/main.py line 5 imports pkg")])
        # Such a package has no names of its own, so a folder without the name does not have it.
        files = {"x/main.py": self.PATH + "from fresh import answer\n",
                 "z/fresh.py": "answer = 1\n", "z/other.py": "", "y/fresh/notes.txt": ""}
        self.assertEqual(self.faults(files, "y/fresh/notes.txt"), [])
        # Its star loads nothing, and like the package itself it needs the folder.
        files = {"a.py": "from pkg import *\n", "pkg/mod.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "pkg/mod.py"), [("pkg", "a.py line 1 imports pkg")])
        # One fault is said once, however many names of a statement lead to it.
        files = {"a.py": "from pkg import one, two\n", "pkg/__init__.py": "", "pkg/one.py": "", "pkg/two.py": ""}
        self.assertEqual(self.faults(files, "pkg/__init__.py"), [("pkg/__init__.py", "a.py line 1 imports pkg")])
        self.assertEqual(self.faults({"a.py": "from pkg import right, wrong\n", "pkg/right.py": ""}),
                         [("a.py", "line 1 imports wrong from pkg, which no folder of the case has")])
        # A package with __init__.py can define the name, so no file needs to have it.
        self.assertEqual(self.faults({"a.py": "from pkg import NAME\n", "pkg/__init__.py": "NAME = 1\n"}), [])
        self.assertEqual(self.faults({"p/__init__.py": "NAME = 1\n", "p/a.py": "from . import NAME\n"}), [])
        # The same name from the packages a file is in: the copy needs each of them as a package.
        files = {"p/__init__.py": "", "p/q/__init__.py": "NAME = 1\n",
                 "p/q/a.py": "from . import NAME\nfrom .. import q\n"}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "p/q/__init__.py"), [("p/q/__init__.py", "p/q/a.py line 1 imports ."),
                                                                 ("p/q/__init__.py", "p/q/a.py line 2 imports ..")])
        self.assertEqual(self.faults(files, "p/__init__.py"), [("p/__init__.py", "p/q/a.py line 2 imports ..")])
        files = {"a.py": "from pkg import sub\n", "pkg/__init__.py": "", "pkg/sub/mod.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "pkg/sub/mod.py"), [("pkg/sub", "a.py line 1 imports pkg")])
        files["pkg/sub/__init__.py"] = ""
        self.assertEqual(self.faults(files, "pkg/sub/__init__.py"),
                         [("pkg/sub/__init__.py", "a.py line 1 imports pkg")])
        # Below a package of the checkout, a folder named like a standard module is a package.
        for text, top in (("import json.sub.tool\n", ""), ("from .json.sub import tool\n", "p/")):
            files = {top + "a.py": text, top + "json/__init__.py": "", top + "json/sub/tool.py": ""}
            if top:
                files[top + "__init__.py"] = ""
            with self.subTest(text=text):
                self.assertEqual(self.faults(files), [])
                self.assertEqual([path for path, _ in self.faults(files, top + "json/sub/tool.py")],
                                 [top + "json/sub/tool.py"])
        files = {"p/__init__.py": "", "p/a.py": "from .json import tool\n", "p/json/tool.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual([path for path, _ in self.faults(files, "p/json/tool.py")], ["p/json/tool.py"])

    def test_a_standard_module_is_one_that_this_python_has(self):
        self.addCleanup(imports.shipped.cache_clear)
        for text in ("import json, sys, time, os.path, http.client, xml.etree.ElementTree\n",
                     "from json import tool, loads\nfrom os import path\nfrom os.path import join\n",
                     "from concurrent.futures import ThreadPoolExecutor\nimport collections.abc as abc\n"):
            with self.subTest(text=text):
                self.assertEqual(self.faults({"a.py": text}), [])
        # A standard module for another system is not there, and a package has only its own modules.
        self.assertIn("winreg", sys.stdlib_module_names)
        for text, shown in (("import winreg\n", "winreg"),
                            ("import json.nonexistent_helper\n", "json.nonexistent_helper"),
                            ("from json.nonexistent_helper import thing\n", "thing from json.nonexistent_helper"),
                            ("import os.path.join\n", "os.path.join"), ("import sys.path\n", "sys.path"),
                            ("import os.nonexistent_helper\n", "os.nonexistent_helper")):
            with self.subTest(text=text):
                self.assertEqual(self.faults({"a.py": text}),
                                 [("a.py", f"line 1 imports {shown}, which no folder of the case has")])
        # So a folder of that name is the module, and one named like a module that is there is not.
        files = {"app/main.py": "import winreg.helper\n", "app/winreg/helper.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "app/winreg/helper.py"),
                         [("app/winreg/helper.py", "app/main.py line 1 imports winreg.helper")])
        files = {"app/main.py": "import json.helper\n", "app/json/helper.py": ""}
        self.assertEqual(self.faults(files),
                         [("app/main.py", "line 1 imports json.helper, which no folder of the case has")])
        # Only the standard library is asked, never the path of this process.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "winreg.py").write_text("")
            Path(tmp, "nowhere_to_be_found.py").write_text("")
            Path(tmp, "json").mkdir()
            Path(tmp, "json/nonexistent_helper.py").write_text("")
            with patch.object(sys, "path", [tmp, *sys.path]):
                self.assertEqual(find_spec("winreg").origin, str(Path(tmp, "winreg.py")))
                imports.shipped.cache_clear()
                self.assertIsNone(imports.shipped("winreg"))
                self.assertIsNone(imports.shipped("nowhere_to_be_found"))
                self.assertIsNone(imports.shipped("json.nonexistent_helper"))
                self.assertTrue(imports.shipped("json").origin.startswith(tuple(imports.HOMES)))
            # A folder there under the name of a standard module is not that module.
            with patch.object(imports, "HOMES", [tmp]):
                imports.shipped.cache_clear()
                self.assertIsNone(imports.shipped("json"))
                self.assertIsNotNone(imports.shipped("sys"))
                files = {"app/main.py": "import json.helper\n", "app/json/helper.py": ""}
                self.assertEqual(self.faults(files, "app/json/helper.py"),
                                 [("app/json/helper.py", "app/main.py line 1 imports json.helper")])
                # And a file there counts only under the name of a standard module.
                self.assertEqual(self.faults({"a.py": "import winreg\n"}), [])
                self.assertEqual(self.faults({"a.py": "import nowhere_to_be_found\n"}),
                                 [("a.py", "line 1 imports nowhere_to_be_found, which no folder of the case has")])

    def test_a_path_through_a_link_is_not_followed(self):
        # resolve() takes the link away, so the folder above is another one than the text says.
        top = "import os\nimport sys\nfrom pathlib import Path\nHERE = Path(__file__).parent\n"
        after = "\nfrom colorsys import custom_helper\n"
        for line in ("sys.path.insert(0, str((HERE / 'link').resolve().parent))",
                     "sys.path.insert(0, os.path.dirname(os.path.realpath(os.path.join("
                     "os.path.dirname(__file__), 'link'))))",
                     "sys.path.insert(0, str((HERE / 'link' / 'deeper').resolve().parents[1]))",
                     "sys.path.insert(0, str(HERE / 'link'))"):
            with self.subTest(line=line):
                files = {"app/main.py": top + line + after, "app/link": Path("../lib/sub"),
                         "lib/sub/deeper/keep.txt": "", "lib/colorsys.py": ""}
                self.assertEqual(self.faults(files, "lib/sub/deeper/keep.txt", "lib/colorsys.py"),
                                 [("app/main.py", "line 5 uses sys or sys.path in a way that is not followed")])
                files["app/link"] = ""
                self.assertEqual(self.faults(files, "lib/sub/deeper/keep.txt", "lib/colorsys.py", "app/link"), [])
        # The file itself can lie below a link.
        files = {"real/main.py": "import sys\nfrom pathlib import Path\n"
                                 "sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'lib'))\n",
                 "app/sub": Path("../real"), "lib/keep.txt": ""}
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                Path(tmp, name).parent.mkdir(parents=True, exist_ok=True)
                Path(tmp, name).symlink_to(text) if isinstance(text, Path) else Path(tmp, name).write_text(text)
            self.assertEqual(list(imports.faults(Path(tmp), ["real/main.py"])), [])
            self.assertEqual(list(imports.faults(Path(tmp), ["app/sub/main.py"])),
                             [("app/sub/main.py", "line 3 uses sys or sys.path in a way that is not followed")])

    def test_a_folder_is_asked_for_even_where_a_module_has_its_name(self):
        # Python takes the module when both are on the path of the file. Whether the module
        # is there is not known, so a file below the folder has to be copied as well.
        for files in ({"x/main.py": self.PATH + "import fresh\n", "x/fresh.py": "", "y/fresh/notes.txt": ""},
                      {"x/main.py": self.PATH + "import fresh\n", "z/fresh.py": "", "y/fresh/notes.txt": ""}):
            with self.subTest(files=sorted(files)):
                self.assertEqual(self.faults(files), [])
                self.assertEqual(self.faults(files, "y/fresh/notes.txt"),
                                 [("y/fresh", "x/main.py line 4 imports fresh")])
        # Here the helper is in a package without __init__.py, and a module elsewhere has its name.
        files = {"app/main.py": "from jobs import pkg\nfrom pkg import helper\n",
                 "app/jobs/__init__.py": "", "app/jobs/pkg.py": "", "app/pkg/helper.py": ""}
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "app/pkg/helper.py"),
                         [("app/pkg/helper.py", "app/main.py line 2 imports pkg")])
        # A folder further down belongs to its package, whatever lies beside that package.
        files = {
            "x/main.py": self.PATH + "import pkg.sub.mod\n",
            "x/pkg/__init__.py": "", "x/pkg/sub/__init__.py": "", "x/pkg/sub/mod.py": "",
            "y/pkg/__init__.py": "", "y/pkg/sub/mod.py": "",
        }
        self.assertEqual(self.faults(files), [])
        self.assertEqual(self.faults(files, "y/pkg/sub/mod.py"),
                         [("y/pkg/sub/mod.py", "x/main.py line 4 imports pkg.sub.mod")])

    def test_what_is_not_followed_is_a_fault_too(self):
        unknown = "line 1 imports nowhere_to_be_found, which no folder of the case has"
        self.assertEqual(self.faults({"a.py": "import nowhere_to_be_found\n"}), [("a.py", unknown)])
        self.assertEqual(self.faults({"a.py": "def broken(:\n", "b.py": "import json\n"}),
                         [("a.py", "this Python cannot parse it")])
        for text, shown in (("from .absent import thing\n", "thing from .absent"),
                            ("from .json import loads\n", "loads from .json"), ("import pkg.absent\n", "pkg.absent"),
                            ("from pkg.absent import thing\n", "thing from pkg.absent")):
            with self.subTest(text=text):
                self.assertEqual(
                    self.faults({"p/__init__.py": "", "p/a.py": text, "p/pkg/__init__.py": "", "b/absent.py": ""}),
                    [("p/a.py", f"line 1 imports {shown}, which no folder of the case has")])
        # __all__ can name modules of a package, so its star is not followed. Other stars load no file.
        files = {"a.py": "from plain import *\nfrom os import *\nfrom pkg import *\n", "plain.py": "",
                 "pkg/__init__.py": "__all__ = ['helper']\n", "pkg/helper.py": ""}
        for left_out in ((), ("pkg/helper.py",)):
            self.assertEqual(self.faults(files, *left_out), [("a.py", "line 3 imports * from the package pkg")])
        # A package can also look for its modules in more folders.
        files = {"app/main.py": "from pkg import helper\n", "app/pkg/lib/helper.py": "",
                 "app/pkg/__init__.py": "from pathlib import Path\n"
                                        "__path__.append(str(Path(__file__).parent / 'lib'))\n"}
        for left_out in ((), ("app/pkg/lib/helper.py",)):
            self.assertEqual(self.faults(files, *left_out),
                             [("app/pkg/__init__.py", "line 2 uses __path__, which is not followed")])
        # The parts of a package without __init__.py can lie in several folders of the path.
        self.assertEqual(self.faults({"a.py": "from . import beside\n", "beside.py": ""}),
                         [("a.py", "line 1 imports . from a folder without __init__.py")])
        self.assertEqual(self.faults({"p/__init__.py": "", "p/a.py": "from .. import beside\n", "beside.py": ""}),
                         [("p/a.py", "line 1 imports .. from a folder without __init__.py")])
        files = {"app/main.py": "import sys\nfrom pathlib import Path\n"
                                "sys.path.insert(0, str(Path(__file__).parent / 'lib'))\nimport pkg.worker\n",
                 "app/pkg/worker.py": "from . import helper\n", "app/lib/pkg/helper.py": ""}
        for left_out in ((), ("app/lib/pkg/helper.py",)):
            self.assertEqual(self.faults(files, *left_out),
                             [("app/pkg/worker.py", "line 1 imports . from a folder without __init__.py")])
        for text in ("import importlib.util\n", "from importlib import import_module\n", "import runpy\n",
                     "import os, pkgutil as tools\n", "from builtins import __import__ as load\n",
                     "import builtins\n",
                     "from tools import __import__\n"):
            with self.subTest(text=text):
                (path, reason), = self.faults({"a.py": text, "tools.py": ""})
                self.assertEqual(path, "a.py")
                self.assertRegex(reason, r"^line 1 imports [\w.]+, which can load modules unseen$")
        for text, used in (("helper = __import__('helper')\n", "__import__"), ("exec('import helper')\n", "exec"),
                           ("helper = eval('__imp' + 'ort__')('helper')\n", "eval"),
                           ("import os\nhelper = os.__builtins__['__imp' + 'ort__']('helper')\n", "__builtins__"),
                           ("import os\nhelper = __builtins__.__import__('helper')\n", "__builtins__")):
            with self.subTest(text=text):
                line = text.count("\n")
                self.assertIn(("a.py", f"line {line} uses {used}, which is not followed"),
                              self.faults({"a.py": text, "helper.py": ""}, "helper.py"))

    def test_sys_path_is_followed_only_in_its_plain_spellings(self):
        top = "import os\nimport sys\nfrom pathlib import Path\nHERE = Path(__file__).parent\n"
        # The module below has the name of a standard one, so only the path can tell them apart.
        after = "\nfrom colorsys import custom_helper\n"
        lost = "app/lib/colorsys.py"
        for line in (
            "sys.path.insert(0, str(HERE / 'lib'))", "sys.path.append(str(HERE / 'lib'))",
            "sys.path[:0] = [str(HERE / 'lib')]", "sys.path[0:0] = (str(HERE / 'lib'), str(HERE))",
            "sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lib'))",
            "sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), 'lib'))",
            # The same imports once more, and other names for the same modules.
            "import os, os.path; from pathlib import Path; sys.path.insert(0, str(HERE.absolute() / 'lib'))",
            "import pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[0] / 'lib'))",
            "from os import path as at; sys.path.insert(0, at.join(at.dirname(__file__), 'lib'))",
            "import os.path as at; sys.path.insert(0, at.join(at.dirname(__file__), 'lib'))",
            # A keyword is no binding, and neither is a name that is only read.
            "sys.path.insert(0, str(HERE / 'lib')); print(dict(HERE=1, sys=2), HERE)",
        ):
            with self.subTest(line=line):
                files = {"app/a.py": top + line + after, lost: ""}
                self.assertEqual(self.faults(files), [])
                self.assertEqual(self.faults(files, lost), [(lost, "app/a.py line 6 imports colorsys")])
        for line in (
            "sys.path.insert(0, os.environ['SOMEWHERE'])", "sys.path.insert(0, 'lib')",
            "sys.path += [str(HERE / 'lib')]", "sys.path.extend([str(HERE / 'lib')])",
            "sys.path.insert(0, str(Path(__file__).resolve().parents[2]))",
            "sys.path.insert(0, str(HERE / '../app/lib'))", "sys.path.insert(0, str(HERE / '/opt/lib'))",
            "print(sys.path)",
            # os.path and pathlib read these parts differently.
            "sys.path.insert(0, os.path.dirname(os.path.join(os.path.dirname(__file__), 'lib/')))",
            "sys.path.insert(0, os.path.dirname(os.path.join(os.path.dirname(__file__), 'lib/.')))",
            "sys.path.insert(0, os.path.dirname(os.path.join(os.path.dirname(__file__), 'lib', '')))",
            "sys.path.insert(0, os.path.dirname(os.path.join(os.path.dirname(__file__), 'lib', '.')))",
            # A slice that is not empty can take the standard library off the path.
            "sys.path[:] = [str(HERE / 'lib')]", "sys.path[1:] = [str(HERE / 'lib')]",
            "sys.path[:1] = [str(HERE / 'lib')]", "sys.path[0:0:1] = [str(HERE / 'lib')]",
            "sys.path = [str(HERE / 'lib')]", "del sys.path[1:]",
            # A name with more than one binding has no one value.
            "sys.path.insert(0, str(HERE / 'lib'))\nHERE = HERE.parent",
            "sys.path.insert(0, str(HERE / 'lib'))\nfor HERE in ():\n    pass",
            "sys.path.insert(0, str(HERE / 'lib'))\n\n\ndef later():\n    global HERE\n    HERE = None",
            "sys.path.insert(0, str(HERE / 'lib'))\n\n\ndef later(HERE):\n    pass",
            "sys.path.insert(0, str(HERE / 'lib'))\n\n\ndef HERE():\n    pass",
            "sys.path.insert(0, str(HERE / 'lib'))\n\n\nclass HERE:\n    pass",
            "sys.path.insert(0, str(HERE / 'lib'))\nimport os as HERE",
            "sys.path.insert(0, str(HERE / 'lib'))\nfrom os import sep as HERE",
            "sys.path.insert(0, str(HERE / 'lib'))\ntry:\n    pass\nexcept OSError as HERE:\n    pass",
            # A star can bind any name, and the names a path is written with must be what they seem.
            "sys.path.insert(0, str(HERE / 'lib'))\nfrom os import *",
            "sys.path.insert(0, str(Path(__file__).parent / 'lib'))\nfrom os import *",
            "sys.path.insert(0, str(HERE / 'lib'))\nstr = repr",
            "sys.path.insert(0, str(HERE / 'lib'))\n__file__ = 'elsewhere'",
            "sys.path.insert(0, str(HERE / 'lib'))\nfor __file__ in ():\n    pass",
            "sys.path.insert(0, str(HERE / 'lib'))\nimport os as Path",
            "sys.path.insert(0, str(HERE / 'lib'))\nfrom pathlib import PurePath as Path",
            "sys.path.insert(0, str(HERE / 'lib'))\n\n\ndef Path(text):\n    pass",
            "sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'lib'))\nimport json as os",
            "sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'lib'))\nos = None",
            "sys.path.insert(0, os.fspath(HERE / 'lib'))",
            "import json as tool; sys.path.insert(0, tool.path.join(tool.path.dirname(__file__), 'lib'))",
            # sys or its path under another name.
            "from os import sys as runtime; runtime.path.insert(0, str(HERE / 'lib'))",
            "from os import sys; sys.path.insert(0, str(HERE / 'lib'))",
            "helper.object(sys, 'argv'); sys.path.insert(0, str(HERE / 'lib'))",
            "import json as patch; patch.object(sys, 'argv'); sys.path.insert(0, str(HERE / 'lib'))",
            "import sys as runtime; runtime.path.insert(0, str(HERE / 'lib'))",
            "from sys import path; path.insert(0, str(HERE / 'lib'))",
            "from sys import *; path.insert(0, str(HERE / 'lib'))",
            "from sys import modules; modules['sys'].path.insert(0, str(HERE / 'lib'))",
            "runtime = sys; runtime.path.insert(0, str(HERE / 'lib'))",
            "(runtime := sys).path.insert(0, str(HERE / 'lib'))",
            "getattr(sys, 'path').insert(0, str(HERE / 'lib'))",
            "setattr(sys, 'path', [str(HERE / 'lib'), *sys.path])",
            "vars(sys)['path'].insert(0, str(HERE / 'lib'))",
            "attribute = 'path'; getattr(sys, attribute).insert(0, str(HERE / 'lib'))",
            "attribute = 'path'; getattr(sys, attribute, '').insert(0, str(HERE / 'lib'))",
            "attribute = 'path'; getattr(sys, attribute, 'argv').insert(0, str(HERE / 'lib'))",
            "from unittest.mock import patch; patch.object(sys, 'path', [str(HERE / 'lib')]).start()",
            "from unittest.mock import patch; patch.object(sys, os.name, [str(HERE / 'lib')]).start()",
            "patch('sys.path', [str(HERE / 'lib')]).start()",
            "patch.dict('sys.modules', helper=None).start()",
            "sys.modules['sys'].path.insert(0, str(HERE / 'lib'))",
            "sys.__dict__['path'].insert(0, str(HERE / 'lib'))",
            "sys.meta_path.clear()", "sys.path_hooks.clear()",
            "def configure(sys): sys.path.insert(0, str(HERE / 'lib'))",
            "os.sys.path.insert(0, str(HERE / 'lib'))",
            "import os as sys", "from os import sep as sys", "sys = None", "del sys",
        ):
            with self.subTest(line=line):
                found = self.faults({"app/a.py": top + line + after, lost: ""}, lost)
                self.assertEqual({(path, reason) for path, reason in found if "colorsys" not in reason},
                                 {("app/a.py", "line 5 uses sys or sys.path in a way that is not followed")})
        # Ordinary uses of sys are no fault, and neither is a method that is called eval or exec.
        usual = ("from unittest.mock import patch\nimport sys\nimport sys as sys\n\n\ndef run(model):\n    import sys\n"
                 "    with patch.object(sys, 'argv', []), patch.object(sys, 'stdout', None), patch('sys.stdin'):\n"
                 "        print(sys.argv, file=sys.stderr)\n    model.eval()\n    model.exec\n"
                 "    sys.exit(len(sys.version) + len(sys.exc_info()))\n")
        self.assertEqual(self.faults({"a.py": usual}), [])
        for text in ("from unittest import mock\nimport sys\nmock.patch.object(sys, 'argv', [])\n",
                     "import unittest.mock\nimport sys\nunittest.mock.patch.object(sys, 'argv', [])\n"):
            self.assertEqual(self.faults({"a.py": text}), [])
        # The reviewed case: a star brings another value for a name that the path is written with.
        files = {"app/main.py": "import sys\nfrom pathlib import Path\n\nHERE = Path(__file__).parent\n"
                                "from settings import *\nsys.path.insert(0, str(HERE))\n"
                                "from colorsys import custom_helper\n",
                 "app/settings.py": "from pathlib import Path\n\n__all__ = ['HERE']\n"
                                    "HERE = Path(__file__).parent / 'lib'\n",
                 "app/lib/colorsys.py": "custom_helper = 1\n"}
        self.assertEqual(self.faults(files, "app/lib/colorsys.py"),
                         [("app/main.py", "line 6 uses sys or sys.path in a way that is not followed")])
        # A module of the checkout under the name of one that paths are written with is not that one.
        text = "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent))\n"
        for own, shown in (("app/pathlib.py", "pathlib"), ("app/pathlib/__init__.py", "pathlib")):
            with self.subTest(own=own):
                self.assertEqual(self.faults({"app/main.py": text, own: ""}),
                                 [("app/main.py", f"line 2 imports {shown} from the checkout, not the standard one")])
        self.assertEqual(self.faults({"app/main.py": text, "app/pathlib/keep.txt": "", "app/json.py": ""}), [])
        text = "import sys\nfrom unittest.mock import patch\npatch.object(sys, 'argv', [])\nimport os.path\n"
        self.assertEqual(self.faults({"a.py": text, "unittest/__init__.py": "", "unittest/mock.py": "", "os.py": ""}), [
            ("a.py", "line 2 imports unittest.mock from the checkout, not the standard one")])
        self.assertEqual(self.faults({"a.py": "import os\n", "os.py": ""}),
                         [("a.py", "line 1 imports os from the checkout, not the standard one")])
        self.assertLess({"argv", "executable", "exit", "stdin", "stdout", "stderr"}, imports.PLAIN)
        self.assertFalse(imports.PLAIN & {"path", "modules", "meta_path", "path_hooks", "__dict__"})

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
