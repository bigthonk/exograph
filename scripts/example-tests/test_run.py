"""Run with python3 scripts/example-tests/test_run.py. No build, network or packages."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import run

PASS = """
import unittest
class T(unittest.TestCase):
    def test_one(self):
        pass
"""
FAIL = PASS.replace("pass", "self.fail('planted')")
SKIP = PASS + """
    @unittest.skip("optional part")
    def test_two(self):
        pass
"""
MAIN = "\nif __name__ == '__main__':\n    unittest.main()\n"


class Tree(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, "repo")
        self.binary = Path(folder.name, "build", "exograph")
        self.binary.parent.mkdir()
        self.binary.write_text("#!/bin/sh\n")
        self.binary.chmod(0o755)
        self.listed = {}
        for root in run.ROOTS:
            (self.repo / root).mkdir(parents=True)

    def write(self, name, body):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body))
        return name

    def go(self, *argv, binary=None):
        """self.listed is the exceptions file: its entries, its raw text, or None for no file."""
        listed = self.repo / "exceptions.json"
        if self.listed is None:
            listed.unlink(missing_ok=True)
        elif isinstance(self.listed, bytes):
            listed.write_bytes(self.listed)
        else:
            listed.write_text(self.listed if isinstance(self.listed, str) else json.dumps(self.listed))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run.main(["--binary", str(binary or self.binary), *argv], self.repo, listed)
        return code, out.getvalue(), err.getvalue()

    def runs(self, out):
        """Each run of a file in the order it was reported: its name and whether it passed."""
        return [(name, mark == "ok  ")
                for mark, name in re.findall(r"^(ok  |FAIL) +[0-9.]+s  (\S+)$", out, re.M)]

    def passes(self, *names, alone=0, waived=0):
        """Exit 0 after exactly these runs, none of them a second one unless said."""
        code, out, err = self.go()
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(sorted(self.runs(out)), sorted((name, True) for name in names))
        self.assertIn(f"\n{len(names)} of {len(names)} test files passed, {alone} of them only on a "
                      f"second run alone, {waived} not run by exceptions.json.\n", out)
        return out

    def fails(self, name, reason, *argv, first=None):
        """Exit 1 for this file, after two runs of it and nothing printed as an error."""
        code, out, err = self.go(*argv)
        self.assertEqual((code, err), (1, ""), out)
        self.assertEqual([run for run in self.runs(out) if run[0] == name], [(name, False)] * 2)
        self.assertEqual(out.count(f"\n=== {name}: {first or reason}\n"), 1 if first else 2)
        self.assertIn(f"\nFAIL {name}: {reason}\n", out)
        return out


class Finding(Tree):
    def test_both_names_at_any_depth_and_nothing_else(self):
        wanted = [self.write(name, PASS) for name in (
            "eval/b/deep/down/case_test.py", "eval/test_top.py", "examples/a/test_ok.py")]
        # Not test files by name, whatever they hold. A failure here would be seen.
        for name in ("examples/a/helper.py", "examples/a/test.py", "examples/a/contest.py",
                     "examples/a/test_data.json", "examples/a/latest_tests.py",
                     "scripts/x/test_other.py", "test_root.py"):
            self.write(name, FAIL)
        self.assertEqual(run.test_files(self.repo), wanted)
        self.passes(*wanted)

    def test_only_the_chosen_folders_or_files(self):
        first = self.write("examples/a/test_ok.py", PASS)
        self.write("examples/ab/test_near.py", FAIL)
        other = self.write("eval/b/case_test.py", FAIL)
        for chosen in ("examples/a", "examples/a/", first):
            code, out, _ = self.go(chosen)
            self.assertEqual((code, self.runs(out)), (0, [(first, True)]))
        out = self.fails(other, "exit 1: FAILED failures=1", "examples/a", other)
        self.assertEqual(sorted(self.runs(out)), [(other, False), (other, False), (first, True)])
        for nowhere in ("examples/missing", "examples/a/test_o", "scripts", "examples/a/helper.py"):
            code, out, err = self.go("examples/a", nowhere)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(nowhere + ": no test file there", err)


class Judging(Tree):
    def test_a_failure_is_shown_and_the_other_files_still_run(self):
        good = [self.write("examples/a/test_ok.py", PASS), self.write("eval/z/last_test.py", PASS)]
        bad = self.write("examples/b/test_bad.py", FAIL)
        out = self.fails(bad, "exit 1: FAILED failures=1")
        self.assertEqual(sorted(self.runs(out)), [(good[1], True), (good[0], True),
                                                  (bad, False), (bad, False)])
        self.assertEqual(out.count("AssertionError: planted"), 2)
        self.assertIn("\n2 of 3 test files passed, 0 of them only on a second run alone, "
                      "0 not run by exceptions.json.\n", out)

    def test_a_file_that_cannot_be_loaded_or_holds_no_test(self):
        broken = self.write("examples/a/test_broken.py", "import no_such_module\n")
        self.fails(broken, "exit 1: FAILED errors=1")
        (self.repo / broken).unlink()
        empty = self.write("examples/a/test_empty.py", "import unittest\n")
        code, out, _ = self.go()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"\nFAIL examples/a/test_empty\.py: (no test ran|exit 5: NO TESTS RAN)\n")

    def test_every_skip_is_listed_with_its_exact_count(self):
        name = self.write("examples/a/test_skip.py", SKIP)
        out = self.fails(name, "1 of 2 tests skipped, 0 listed in exceptions.json")
        self.assertIn("skipped 'optional part'", out)
        self.listed = {name: dict(skipped=1, why="the optional part needs a second build")}
        self.passes(name)
        self.listed[name]["skipped"] = 2
        self.fails(name, "1 of 2 tests skipped, 2 listed in exceptions.json")
        # A listed count never excuses a file whose skips all went away.
        (self.repo / name).write_text(textwrap.dedent(PASS))
        self.fails(name, "0 of 1 tests skipped, 2 listed in exceptions.json")

    def test_arguments_run_the_file_itself_with_the_build(self):
        body = PASS + """
    def test_build(self):
        self.assertEqual(BUILD, WANTED)
BUILD = None
if __name__ == "__main__":
    import sys
    at = sys.argv.index("--binary")
    BUILD = sys.argv[at + 1]
    del sys.argv[at:at + 2]
    unittest.main()
"""
        name = self.write("eval/b/case_test.py", body.replace("WANTED", repr(str(self.binary))))
        self.fails(name, "exit 1: FAILED failures=1")
        self.listed = {name: dict(args=["--binary", "{binary}", "-v"], why="takes --binary")}
        self.passes(name)

    def test_only_a_whole_report_with_exit_zero_passes(self):
        args = dict(args=["-v"], why="run as a script")
        quiet = self.write("eval/a/quiet_test.py", "print('all good')\n")
        late = self.write("eval/b/late_test.py", PASS + """
if __name__ == "__main__":
    import sys
    unittest.main(exit=False)
    sys.exit(3)
""")
        inner = self.write("eval/c/inner_test.py", """
            import sys
            print("Ran 2 tests in 0.001s\\n\\nOK", file=sys.stderr)
            sys.exit(1)
        """)
        self.listed = {quiet: args, late: args, inner: args}
        out = self.fails(quiet, "exit 0 without a unittest summary")
        self.assertIn(f"\nFAIL {late}: exit 3: OK\n", out)
        self.assertIn(f"\nFAIL {inner}: exit 1: OK\n", out)
        self.assertIn("\n0 of 3 test files passed, ", out)

    def test_reports(self):
        ok = "....\n" + "-" * 70 + "\nRan 4 tests in 0.010s\n\nOK\n"
        self.assertIsNone(run.judge(0, ok, 0))
        self.assertIsNone(run.judge(0, ok.replace("4 tests", "1 test"), 0))
        self.assertIsNone(run.judge(0, ok.replace("OK", "OK (skipped=2, expected failures=1)"), 2))
        self.assertIsNone(run.judge(0, ok + "ResourceWarning: later noise\n", 0))
        self.assertEqual(run.judge(0, ok.replace("4 tests", "0 tests"), 0), "no test ran")
        self.assertEqual(run.judge(0, ok.replace("OK", "OK (skipped=2)"), 3),
                         "2 of 4 tests skipped, 3 listed in exceptions.json")
        # The last report is the file's own. An earlier one came from a test's child.
        bad = ok.replace("OK", "FAILED (errors=1, skipped=1)")
        self.assertEqual(run.judge(1, ok + bad, 1), "exit 1: FAILED errors=1, skipped=1")
        self.assertEqual(run.judge(0, ok + bad, 1), "exit 0: FAILED errors=1, skipped=1")
        self.assertIsNone(run.judge(0, bad + ok, 0))
        for cut in ("Ran 4 tests in 0.010s\nOK\n", "Ran 4 tests\n\nOK\n", "OK\n", "",
                    " Ran 4 tests in 0.010s\n\nOK\n", "Ran 4 tests in 0.010s\n\nOKAY\n"):
            self.assertEqual(run.judge(0, cut, 0), "exit 0 without a unittest summary", cut)

    def test_a_file_past_its_time_is_stopped_with_its_children(self):
        ok = self.write("examples/a/test_ok.py", PASS)
        name = self.write("examples/b/test_slow.py", """
            import pathlib, subprocess, sys, time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
                    with open("children.txt", "a") as log:
                        print(child.pid, file=log)
                    time.sleep(300)
        """)
        started = time.monotonic()
        out = self.fails(name, "no result within 3 seconds", "--timeout", "3")
        self.assertLess(time.monotonic() - started, 60)
        self.assertIn((ok, True), self.runs(out))
        children = [int(pid) for pid in (self.repo / "children.txt").read_text().split()]
        self.assertEqual(len(children), 2)
        for child in children:
            for _ in range(100):
                # Gone, or waiting for its new parent to collect it.
                stat = Path(f"/proc/{child}/stat")
                if not stat.exists() or stat.read_text().rpartition(")")[2].split()[0] == "Z":
                    break
                time.sleep(0.1)
            else:
                self.fail("the test's child is still running")


class Again(Tree):
    """A failed file is run once more, after all the others, with nothing beside it."""

    FLAKY = """
        import pathlib, time, unittest
        HERE = pathlib.Path(__file__).parent
        class T(unittest.TestCase):
            def test_one(self):
                with open(__file__ + ".runs", "a") as log:
                    log.write("x")
                runs = len(pathlib.Path(__file__ + ".runs").read_text())
                self.assertNotEqual(runs, 1, "first run")
                self.assertEqual(list(HERE.glob("*.busy")), [])
                busy = pathlib.Path(__file__ + ".busy")
                busy.write_text("x")
                time.sleep(0.5)
                busy.unlink()
                self.assertLess(runs, LIMIT, "later run")
    """

    def test_a_file_that_passes_alone_counts_and_is_named(self):
        slow = self.write("examples/a/test_slow.py", """
            import pathlib, time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    busy = pathlib.Path(__file__ + ".busy")
                    busy.write_text("x")
                    time.sleep(3)
                    busy.unlink()
        """)
        flaky = [self.write(f"examples/a/test_{n}.py", self.FLAKY.replace("LIMIT", "3")) for n in "ab"]
        code, out, err = self.go("--jobs", "3")
        self.assertEqual((code, err), (0, ""), out)
        a, b = flaky
        self.assertEqual(sorted(self.runs(out)[:2]), [(a, False), (b, False)])
        self.assertEqual(self.runs(out)[2:], [(slow, True), (a, True), (b, True)])
        self.assertEqual(out.count("AssertionError: 1 == 1 : first run"), 2)
        self.assertNotIn(".busy", out)
        self.assertTrue(out.endswith(
            "\n3 of 3 test files passed, 2 of them only on a second run alone, "
            "0 not run by exceptions.json.\n"
            f"ok only alone: {a}: first exit 1: FAILED failures=1\n"
            f"ok only alone: {b}: first exit 1: FAILED failures=1\n"), out)

    def test_a_file_that_fails_twice_fails_and_gets_no_third_run(self):
        ok = self.write("examples/a/test_ok.py", PASS)
        name = self.write("examples/a/test_bad.py", self.FLAKY.replace("LIMIT", "2"))
        out = self.fails(name, "exit 1: FAILED failures=1")
        self.assertEqual(sorted(self.runs(out)), [(name, False), (name, False), (ok, True)])
        self.assertEqual((self.repo / (name + ".runs")).read_text(), "xx")
        self.assertEqual(out.count("AssertionError: 1 == 1 : first run"), 1)
        self.assertEqual(out.count("AssertionError: 2 not less than 2 : later run"), 1)
        self.assertTrue(out.endswith(
            "\n1 of 2 test files passed, 0 of them only on a second run alone, "
            "0 not run by exceptions.json.\n"
            f"FAIL {name}: exit 1: FAILED failures=1\n"), out)

    def test_a_file_that_passed_is_not_run_again(self):
        names = [self.write(f"examples/a/test_{n}.py", """
            import unittest
            class T(unittest.TestCase):
                def test_one(self):
                    with open(__file__ + ".runs", "a") as log:
                        log.write("x")
        """) for n in "ab"]
        self.passes(*names)
        self.assertEqual([(self.repo / (name + ".runs")).read_text() for name in names], ["x", "x"])


class Interrupted(Tree):
    def test_nothing_is_left_running(self):
        for n in "abcd":
            self.write(f"examples/a/test_{n}.py", """
                import os, subprocess, sys, time, unittest
                class T(unittest.TestCase):
                    def test_one(self):
                        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
                        with open("started.txt", "a") as log:
                            print(os.getpid(), child.pid, file=log)
                        time.sleep(300)
            """)
        (self.repo / "exceptions.json").write_text("{}")
        code = ("import sys, pathlib, run; "
                "sys.exit(run.main(['--binary', sys.argv[1], '--jobs', '2'], "
                "pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[2], 'exceptions.json')))")
        runner = subprocess.Popen([sys.executable, "-B", "-c", code, str(self.binary), str(self.repo)],
                                  cwd=Path(run.__file__).parent, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        self.addCleanup(runner.kill)
        started = self.repo / "started.txt"
        until = time.monotonic() + 30
        while not (started.exists() and len(started.read_text().split()) == 4):
            self.assertLess(time.monotonic(), until, "two files never started")
            time.sleep(0.05)
        runner.send_signal(signal.SIGINT)
        out, err = runner.communicate(timeout=30)
        self.assertEqual(runner.returncode, -signal.SIGINT, err)
        self.assertIn("KeyboardInterrupt", err)
        self.assertNotIn("test files passed", out)
        time.sleep(0.5)
        # The two that had started, their children, and none that started afterwards.
        seen = [int(pid) for pid in started.read_text().split()]
        self.assertEqual(len(seen), 4)
        for pid in seen:
            stat = Path(f"/proc/{pid}/stat")
            self.assertTrue(not stat.exists() or stat.read_text().rpartition(")")[2].split()[0] == "Z")


    def test_halting_ends_what_runs_and_starts_nothing_more(self):
        slow = self.write("examples/a/test_slow.py", """
            import time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    open("slow.txt", "w").close()
                    time.sleep(300)
        """)
        later = self.write("examples/a/test_later.py", "open('later.txt', 'w').close()\n" + PASS)
        self.addCleanup(run.HALTED.clear)
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(run.run, self.repo, slow, {}, str(self.binary), 200)
            until = time.monotonic() + 30
            while not (self.repo / "slow.txt").exists():
                self.assertLess(time.monotonic(), until, "never started")
                time.sleep(0.05)
            run.halt()
            name, problem, _, seconds = first.result(30)
        self.assertEqual((name, problem), (slow, "exit -9 without a unittest summary"))
        self.assertLess(seconds, 60)
        with self.assertRaises(run.Refused):
            run.run(self.repo, later, {}, str(self.binary), 200)
        self.assertFalse((self.repo / "later.txt").exists())
        self.assertEqual(run.RUNNING, set())


class Surroundings(Tree):
    def test_an_empty_home_the_build_and_nothing_else_of_the_caller(self):
        name = self.write("examples/a/test_env.py", """
            import json, os, pathlib, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    home = pathlib.Path(os.environ["HOME"])
                    seen = dict(os.environ, cwd=os.getcwd(), held=sorted(os.listdir(home)))
                    (home / "left.txt").write_text("x")
                    pathlib.Path("seen.json").write_text(json.dumps(seen))
        """)
        mine = dict(HOME="/home/someone", PATH=os.environ["PATH"], TMPDIR=tempfile.gettempdir(),
                    EXOGRAPH="other", EXOGRAPH_ROOT="/real/root", EXOGRAPH_TOKEN="exg_secret",
                    ANTHROPIC_API_KEY="secret", FACTORY_ROOT="/factory", CI="true")
        with patch.dict(os.environ, mine, clear=True):
            self.passes(name)
        seen = json.loads((self.repo / "seen.json").read_text())
        home = seen.pop("HOME")
        self.assertNotEqual(home, mine["HOME"])
        self.assertFalse(Path(home).exists())
        binary = str(self.binary)
        self.assertEqual(seen, dict(PATH=mine["PATH"], TMPDIR=mine["TMPDIR"], LANG="C.UTF-8",
                                    EXOGRAPH=binary, EXOGRAPH_BIN=binary, EXOGRAPH_BINARY=binary,
                                    cwd=str(self.repo.resolve()), held=[]))

    def test_a_relative_build_is_given_whole(self):
        name = self.write("examples/a/test_env.py", """
            import os, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    self.assertTrue(os.path.isabs(os.environ["EXOGRAPH"]), os.environ["EXOGRAPH"])
                    self.assertTrue(os.access(os.environ["EXOGRAPH_BIN"], os.X_OK))
        """)
        relative = os.path.relpath(self.binary)
        code, out, _ = self.go(binary=relative)
        self.assertEqual((code, self.runs(out)), (0, [(name, True)]), out)

    def test_as_many_files_at_a_time_as_asked(self):
        together = """
            import pathlib, time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    pathlib.Path(__file__ + ".mark").write_text("x")
                    until = time.monotonic() + 20
                    while len(list(pathlib.Path(__file__).parent.glob("*.mark"))) < 3:
                        self.assertLess(time.monotonic(), until, "never three at once")
                        time.sleep(0.05)
        """
        names = [self.write(f"examples/a/test_{n}.py", together) for n in "abc"]
        code, out, _ = self.go("--jobs", "3")
        self.assertEqual((code, sorted(self.runs(out))), (0, [(name, True) for name in names]), out)
        in_turn = """
            import time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    for step in ("start", "end"):
                        with open("turns.txt", "a") as log:
                            print(step, file=log)
                        time.sleep(0.3)
        """
        names = [self.write(f"examples/a/test_{n}.py", in_turn) for n in "abc"]
        code, out, _ = self.go("--jobs", "1")
        self.assertEqual((code, self.runs(out)), (0, [(name, True) for name in names]), out)
        self.assertEqual((self.repo / "turns.txt").read_text().split(), ["start", "end"] * 3)


class Refusing(Tree):
    def refused(self, problem, *argv, **more):
        code, out, err = self.go(*argv, **more)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(problem, err)

    def test_nothing_runs_without_a_build_or_a_test_file(self):
        self.refused("no test file to run")
        name = self.write("examples/a/test_bad.py", FAIL)
        self.refused("no executable there", binary=self.binary.parent)
        self.refused("no executable there", binary=self.binary.with_name("missing"))
        self.binary.chmod(0o644)
        self.refused("no executable there")
        self.binary.chmod(0o755)
        self.refused("above zero", "--jobs", "0")
        self.refused("above zero", "--timeout", "0")
        self.refused("above zero", "--timeout", "nan")
        self.listed = {name: dict(run=False, why="needs a release")}
        self.refused("no test file to run")
        self.assertEqual(self.go(name)[0], 2)

    def test_a_listed_file_is_not_run_and_is_named(self):
        ok = self.write("examples/a/test_ok.py", PASS)
        bad = self.write("examples/a/test_bad.py", FAIL)
        self.listed = {bad: dict(run=False, why="needs a release")}
        out = self.passes(ok, waived=1)
        self.assertIn(f"\nnot run: {bad}: needs a release\n", out)

    def test_exceptions_name_test_files_and_say_why(self):
        name = self.write("examples/a/test_ok.py", PASS)
        self.write("examples/a/test_other.py", PASS)
        self.write("examples/a/helper.py", PASS)
        why = dict(why="reason")
        for entry in (dict(skipped=1, **why), dict(args=["-v"], **why), dict(run=False, **why),
                      dict(args=["--binary", "{binary}"], skipped=2, **why)):
            self.listed = {name: entry}
            self.assertEqual(self.go()[2], "", entry)
        for problem, text in [
                ("no such test file", {"examples/a/test_gone.py": dict(run=False, **why)}),
                ("no such test file", {"examples/a/helper.py": dict(args=["-v"], **why)}),
                ("no such test file", {"examples/a": dict(run=False, **why)}),
                ("no such test file", {"./" + name: dict(run=False, **why)}),
                ("not an object", {name: [1]}), ("not an object", [name]),
                ("needs a why", {name: dict(run=False)}),
                ("needs a why", {name: dict(run=False, why=" ")}),
                ("needs a why", {name: dict(run=False, why=3)}),
                ("needs args, skipped or run", {name: why}),
                ("needs args, skipped or run", {name: dict(skip=1, **why)}),
                ("needs args, skipped or run", {name: dict(skipped=1, timeout=5, **why)}),
                ("run can only be false", {name: dict(run=True, **why)}),
                ("run can only be false", {name: dict(run=None, **why)}),
                ("run can only be false", {name: dict(run=0, **why)}),
                ("run can only be false", {name: dict(run=False, skipped=1, **why)}),
                ("run can only be false", {name: dict(run=False, args=["-v"], **why)}),
                ("args is a list of strings", {name: dict(args="-v", **why)}),
                ("args is a list of strings", {name: dict(args=[], **why)}),
                ("args is a list of strings", {name: dict(args=["-v", 1], **why)}),
                ("skipped is a count above zero", {name: dict(skipped=0, **why)}),
                ("skipped is a count above zero", {name: dict(skipped=True, **why)}),
                ("skipped is a count above zero", {name: dict(skipped=1.0, **why)}),
                ("skipped is a count above zero", {name: dict(skipped="1", **why)}),
                ("given twice", '{"%s": {"run": false, "why": "a"}, "%s": {"skipped": 1, "why": "b"}}'
                 % (name, name)),
                ("given twice", '{"%s": {"skipped": 1, "skipped": 2, "why": "b"}}' % name),
                ("exceptions: ", "{"), ("exceptions: ", b"\xff")]:
            with self.subTest(problem=problem, text=text):
                self.listed = text
                self.refused(problem)
                # The mistake stops the run even when its file was not chosen.
                self.refused(problem, name)
        self.listed = None
        self.refused("exceptions: ")


class Checkout(unittest.TestCase):
    """This checkout's own list and the job that runs it."""

    def test_the_list_fits_the_tree(self):
        files = run.test_files(run.REPO)
        entries = run.exceptions(run.EXCEPTIONS, files)
        self.assertGreater(len(files), 150)
        self.assertLess(sum("run" in entry for entry in entries.values()), 5)
        for name, entry in entries.items():
            if "args" in entry:
                # A file run by itself must start its own tests.
                self.assertIn('if __name__ == "__main__":', (run.REPO / name).read_text(), name)

    def test_ci_runs_all_of_it_on_the_build_of_the_checkout(self):
        workflow = (run.REPO / ".github/workflows/ci.yml").read_text()
        jobs = re.split(r"^  ([\w-]+):\n", workflow.split("\njobs:\n", 1)[1], flags=re.M)
        job = dict(zip(jobs[1::2], jobs[2::2]))["examples"]
        # Every line of the job but its comments: no filter, shard, retry or ignored failure.
        lines = [line.strip() for line in job.splitlines()
                 if line.strip() and not line.strip().startswith("#")]
        self.assertEqual(lines, [
            "name: examples and evaluations (their own tests)",
            "needs: scope",
            "if: needs.scope.outputs.route == 'full'",
            "runs-on: ubuntu-24.04",
            "timeout-minutes: 60",
            "env:",
            'CARGO_INCREMENTAL: "0"',
            "CARGO_PROFILE_DEV_DEBUG: line-tables-only",
            "steps:",
            "- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
            "with:",
            "persist-credentials: false",
            "- run: rustup toolchain install --no-self-update",
            "- run: python3 scripts/example-tests/test_run.py",
            "- run: cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph",
            "- run: python3 scripts/example-tests/run.py --binary rattle/rust/target/debug/exograph",
        ])
        required = dict(zip(jobs[1::2], jobs[2::2]))["required"]
        self.assertRegex(required, r"\n    needs: \[.*\bexamples\b.*\]\n")

if __name__ == "__main__":
    unittest.main()
