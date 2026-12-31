"""Run with python3 scripts/example-tests/test_run.py. No build, network or packages."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from enum import IntEnum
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
from unittest.mock import MagicMock, patch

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
        self.summary = Path(folder.name, "summary.md")
        summary = patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(self.summary))
        summary.start()
        self.addCleanup(summary.stop)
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

    def ended(self, *pids):
        """Each process is gone or waits to be collected, at the latest after ten seconds."""
        def running(pid):
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
            except (FileNotFoundError, ProcessLookupError):  # Gone, also between two looks.
                return False
            return state != "Z"

        until = time.monotonic() + 10
        for pid in pids:
            while running(pid):
                self.assertLess(time.monotonic(), until, f"process {pid} is still running")
                time.sleep(0.1)

    def gone(self, count):
        """So many children were started, and none of them still runs."""
        children = [int(pid) for pid in (self.repo / "children.txt").read_text().split()]
        self.assertEqual(len(children), count)
        self.ended(*children)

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

    def test_a_folder_that_cannot_be_read_stops_the_run(self):
        self.write("examples/a/test_ok.py", PASS)
        self.write("examples/closed/test_bad.py", FAIL)
        closed = str(self.repo / "examples/closed")
        scandir = os.scandir

        def refuse(path):
            if str(path) == closed:
                raise PermissionError(13, "Permission denied", closed)
            return scandir(path)

        with patch("os.scandir", refuse):
            code, out, err = self.go()
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f"example-tests: {closed}: Permission denied. "
                              "Its test files would go unseen\n")
        # Nor is a root that is missing an empty one.
        (self.repo / "eval").rmdir()
        code, out, err = self.go()
        self.assertEqual((code, out), (2, ""))
        self.assertIn(f"{self.repo / 'eval'}: No such file or directory", err)

    def test_only_the_chosen_folders_or_files(self):
        first = self.write("examples/a/test_ok.py", PASS)
        self.write("examples/ab/test_near.py", FAIL)
        other = self.write("eval/b/case_test.py", FAIL)
        for chosen in ("examples/a", "examples/a/", first):
            code, out, _ = self.go(chosen)
            self.assertEqual((code, self.runs(out)), (0, [(first, True)]))
        out = self.fails(other, "exit 1: ran=1 failures=1", "examples/a", other)
        self.assertEqual(sorted(self.runs(out)), [(other, False), (other, False), (first, True)])
        for nowhere in ("examples/missing", "examples/a/test_o", "scripts", "examples/a/helper.py"):
            code, out, err = self.go("examples/a", nowhere)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(nowhere + ": no test file there", err)


class Judging(Tree):
    def test_a_failure_is_shown_and_the_other_files_still_run(self):
        good = [self.write("examples/a/test_ok.py", PASS), self.write("eval/z/last_test.py", PASS)]
        bad = self.write("examples/b/test_bad.py", FAIL)
        out = self.fails(bad, "exit 1: ran=1 failures=1")
        self.assertEqual(sorted(self.runs(out)), [(good[1], True), (good[0], True),
                                                  (bad, False), (bad, False)])
        self.assertEqual(out.count("AssertionError: planted"), 2)
        self.assertIn("\n2 of 3 test files passed, 0 of them only on a second run alone, "
                      "0 not run by exceptions.json.\n", out)

    def test_a_file_that_cannot_be_loaded_or_holds_no_test(self):
        broken = self.write("examples/a/test_broken.py", "import no_such_module\n")
        out = self.fails(broken, "exit 1 without a unittest result")
        self.assertEqual(out.count("ModuleNotFoundError: No module named 'no_such_module'"), 2)
        (self.repo / broken).unlink()
        empty = self.write("examples/a/test_empty.py", "import unittest\n")
        code, out, _ = self.go()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"\nFAIL examples/a/test_empty\.py: (no test ran|exit 5: ran=0)\n")

    def test_only_the_tests_of_the_file_itself(self):
        # unittest discovery would look into the package below for the same name.
        outer = self.write("examples/a/test_case.py", "import unittest\n")
        self.write("examples/a/sub/__init__.py", "")
        inner = self.write("examples/a/sub/test_case.py", """
            import unittest
            class T(unittest.TestCase):
                def test_one(self):
                    with open(__file__ + ".runs", "a") as log:
                        log.write("x")
        """)
        code, out, _ = self.go()
        self.assertEqual(code, 1, out)
        self.assertEqual(sorted(self.runs(out)), [(inner, True), (outer, False), (outer, False)])
        self.assertEqual((self.repo / (inner + ".runs")).read_text(), "x")
        (self.repo / outer).write_text(textwrap.dedent(SKIP))
        out = self.fails(outer, "skips: 1 in 2 tests, 0 listed in exceptions.json")
        self.assertEqual((self.repo / (inner + ".runs")).read_text(), "xx")

    def test_a_file_is_loaded_as_discovery_loads_it(self):
        # Its folder comes first, before the runner's own, which also holds a run.py.
        self.write("examples/a/run.py", "MINE = 'the example'\n")
        self.write("examples/top.py", "")
        name = self.write("examples/a/test_place.py", """
            import os, sys, unittest
            import run
            class T(unittest.TestCase):
                def test_one(self):
                    here = os.path.dirname(os.path.abspath(__file__))
                    self.assertEqual(run.MINE, "the example")
                    self.assertEqual(sys.path[:2], [here, os.getcwd()])
                    self.assertFalse(any("example-tests" in path for path in sys.path), sys.path)
                    self.assertEqual((__name__, sys.modules[__name__].T), ("test_place", T))
                    self.assertEqual(__file__, os.path.join(here, "test_place.py"))
                    self.assertTrue(sys.dont_write_bytecode)
                    self.assertEqual(sys.argv[1:], ["-v"])
            def load_tests(loader, tests, pattern):
                assert pattern is None
                return tests
        """)
        out = self.passes(name)
        self.assertNotIn("__pycache__", [path.name for path in self.repo.rglob("*")])

    def test_every_skip_is_listed_with_its_exact_count(self):
        name = self.write("examples/a/test_skip.py", SKIP)
        out = self.fails(name, "skips: 1 in 2 tests, 0 listed in exceptions.json")
        self.assertIn("skipped 'optional part'", out)
        self.listed = {name: dict(skipped=1, why="the optional part needs a second build")}
        self.passes(name)
        self.listed[name]["skipped"] = 2
        self.fails(name, "skips: 1 in 2 tests, 2 listed in exceptions.json")
        # A listed count never excuses a file whose skips all went away.
        (self.repo / name).write_text(textwrap.dedent(PASS))
        self.fails(name, "skips: 0 in 1 tests, 2 listed in exceptions.json")

    def test_arguments_run_the_file_itself_with_the_build(self):
        body = PASS + """
    def test_build(self):
        import os, sys
        self.assertEqual(BUILD, WANTED)
        self.assertEqual(sys.path[0], os.path.dirname(os.path.abspath(__file__)))
        self.assertNotIn(os.getcwd(), sys.path)
        self.assertFalse(any("example-tests" in path for path in sys.path), sys.path)
        self.assertEqual(sys.argv, ["eval/b/case_test.py", "-v"])
        self.assertIs(sys.modules["__main__"].T, T)
        self.assertEqual(__file__, os.path.abspath("eval/b/case_test.py"))
BUILD = None
if __name__ == "__main__":
    import sys
    at = sys.argv.index("--binary")
    BUILD = sys.argv[at + 1]
    del sys.argv[at:at + 2]
    unittest.main()
"""
        name = self.write("eval/b/case_test.py", body.replace("WANTED", repr(str(self.binary))))
        self.fails(name, "exit 1: ran=2 failures=1")
        self.listed = {name: dict(args=["--binary", "{binary}", "-v"], why="takes --binary")}
        self.passes(name)

    def test_only_a_recorded_result_with_exit_zero_passes(self):
        args = dict(args=["-v"], why="run as a script")
        quiet = self.write("eval/a/quiet_test.py", "print('all good')\n")
        late = self.write("eval/b/late_test.py", PASS + """
if __name__ == "__main__":
    import sys
    unittest.main(exit=False)
    sys.exit(3)
""")
        printed = self.write("eval/c/printed_test.py", """
            import sys
            print("test_one (T.test_one) ... ok\\n\\n" + "-" * 70, file=sys.stderr)
            print("Ran 2 tests in 0.001s\\n\\nOK", file=sys.stderr)
        """)
        hidden = self.write("eval/d/hidden_test.py", FAIL + """
if __name__ == "__main__":
    unittest.main(exit=False)
""")
        self.listed = {quiet: args, late: args, printed: args, hidden: args}
        out = self.fails(quiet, "exit 0 without a unittest result")
        self.assertIn(f"\nFAIL {late}: exit 3: ran=1\n", out)
        self.assertIn(f"\nFAIL {printed}: exit 0 without a unittest result\n", out)
        self.assertIn(f"\nFAIL {hidden}: exit 0: ran=1 failures=1\n", out)
        self.assertIn("\n0 of 4 test files passed, ", out)

    def test_a_report_that_a_test_prints_is_not_the_result(self):
        # The reports of a child come out last here, after the file's own.
        child = "Ran 1 test in 0.001s\\n\\nOK\\n"
        name = self.write("examples/a/test_child.py", SKIP + f"""
    def test_child(self):
        import atexit, sys
        print("{child}", end="")
        atexit.register(sys.stderr.write, "{child}")
""")
        out = self.fails(name, "skips: 1 in 3 tests, 0 listed in exceptions.json")
        self.assertTrue(out.split("=== end of")[0].rstrip().endswith("Ran 1 test in 0.001s\n\nOK"), out)
        self.assertNotIn("result", "".join(path.name for path in self.repo.rglob("*")))

    def test_a_run_inside_a_test_is_not_counted_and_each_other_run_is(self):
        inside = """
    def test_inner(self):
        import io
        class Inner(unittest.TestCase):
            def test_bad(self):
                self.fail("meant to")
            @unittest.skip("inner")
            def test_skipped(self):
                pass
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Inner)
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
        self.assertEqual((result.testsRun, len(result.failures), len(result.skipped)), (2, 1, 1))
"""
        name = self.write("examples/a/test_nested.py", PASS + inside)
        self.passes(name)
        twice = self.write("eval/b/twice_test.py", SKIP + inside + """
if __name__ == "__main__":
    unittest.main(exit=False)
    unittest.main(exit=False)
""")
        self.listed = {twice: dict(args=["-v"], skipped=1, why="run as a script")}
        self.fails(twice, "skips: 2 in 6 tests, 1 listed in exceptions.json")
        self.listed[twice]["skipped"] = 2
        self.passes(name, twice)
        # A failure in the first of two runs is not forgotten at the second.
        first = self.write("eval/c/first_test.py", FAIL + """
class Good(unittest.TestCase):
    def test_one(self):
        pass
if __name__ == "__main__":
    unittest.main(exit=False, argv=["x", "T"])
    unittest.main(exit=False, argv=["x", "Good"])
""")
        self.listed[first] = dict(args=["-v"], why="run as a script")
        self.fails(first, "exit 0: ran=2 failures=1")

    def test_a_file_whose_tests_all_skip_does_not_pass(self):
        # The count of skips is as listed, and no test of the file did anything.
        name = self.write("examples/a/test_skips.py", """
            import unittest
            class T(unittest.TestCase):
                @unittest.skip("optional part")
                def test_one(self):
                    pass
                def test_two(self):
                    self.skipTest("another")
        """)
        self.listed = {name: dict(skipped=2, why="two optional parts")}
        self.fails(name, "no test ran: all 2 were skipped")
        whole = self.write("examples/b/test_class.py", """
            import unittest
            @unittest.skip("the whole class")
            class T(unittest.TestCase):
                def test_one(self):
                    pass
        """)
        self.listed[whole] = dict(skipped=1, why="an optional class")
        out = self.fails(whole, "no test ran: all 1 were skipped")
        self.assertIn(f"\nFAIL {name}: no test ran: all 2 were skipped\n", out)

    def test_a_skip_inside_a_test_that_ran_is_not_a_skipped_test(self):
        # One test with two skipping subtests, and one class that its setUpClass skips:
        # three skips are listed, and the first test still ran.
        name = self.write("examples/a/test_parts.py", """
            import unittest
            class T(unittest.TestCase):
                def test_case(self):
                    for part in range(3):
                        with self.subTest(part=part):
                            if part:
                                self.skipTest("optional part")
            class Later(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise unittest.SkipTest("optional class")
                def test_one(self):
                    pass
        """)
        self.fails(name, "skips: 3 in 1 tests, 0 listed in exceptions.json")
        self.listed = {name: dict(skipped=3, why="optional parts")}
        self.passes(name)

    def test_two_runs_at_a_time_are_both_counted(self):
        # The failing run ends while the other is still under way, and the file exits 0.
        name = self.write("eval/a/threads_test.py", """
            import io, threading, unittest
            started, ended = threading.Event(), threading.Event()
            class Bad(unittest.TestCase):
                def test_one(self):
                    self.fail("planted")
            class Slow(unittest.TestCase):
                def test_one(self):
                    started.set()
                    self.assertTrue(ended.wait(30))
            def go(case):
                tests = unittest.defaultTestLoader.loadTestsFromTestCase(case)
                unittest.TextTestRunner(stream=io.StringIO()).run(tests)
            if __name__ == "__main__":
                slow = threading.Thread(target=go, args=(Slow,))
                slow.start()
                assert started.wait(30)
                go(Bad)
                ended.set()
                slow.join()
        """)
        self.listed = {name: dict(args=["-v"], why="run as a script")}
        self.fails(name, "exit 0: ran=2 failures=1")

    def test_a_run_that_does_not_end_fails_the_file(self):
        # The first run passes. The second fails a test and is then left by an exit with 0.
        script = dict(args=["-v"], why="run as a script")
        left = self.write("eval/a/left_test.py", PASS + """
class Bad(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        raise SystemExit(0)
    def test_one(self):
        self.fail("planted")
if __name__ == "__main__":
    unittest.main(exit=False, argv=["x", "T"])
    unittest.main(exit=False, argv=["x", "Bad"])
""")
        gone = self.write("eval/b/gone_test.py", """
            import os, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    os._exit(0)
        """)
        self.listed = {left: script}
        out = self.fails(left, "exit 0: ran=1 unfinished=1")
        self.assertIn(f"\nFAIL {gone}: exit 0: ran=0 unfinished=1\n", out)

    def test_what_a_forked_copy_runs_is_not_the_files_result(self):
        name = self.write("eval/a/fork_test.py", PASS + """
if __name__ == "__main__":
    import os
    child = os.fork()
    if not child:
        unittest.main(exit=False)
        os._exit(0)
    assert os.waitpid(child, 0)[1] == 0
""")
        self.listed = {name: dict(args=["-v"], why="run as a script")}
        out = self.fails(name, "exit 0 without a unittest result")
        self.assertEqual(out.count("Ran 1 test in"), 2)
        # A copy forked inside a run that goes on to the end of that run, here with a
        # failure of its own, leaves the result to the file's process.
        on = self.write("eval/b/on_test.py", """
            import os, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    child = os.fork()
                    if child:
                        self.assertEqual(os.waitpid(child, 0)[1] >> 8, 1)
                    else:
                        self.fail("in the copy")
        """)
        del self.listed[name]
        (self.repo / name).unlink()
        self.passes(on)

    def test_results(self):
        ok = dict(ran=4, done=4, skipped=0, failures=0, errors=0, unexpected=0, unfinished=0, ok=True)
        self.assertIsNone(run.judge(0, [ok], 0))
        self.assertIsNone(run.judge(0, [dict(ok, skipped=2)], 2))
        self.assertIsNone(run.judge(0, [dict(ok, skipped=2), dict(ok, skipped=1)], 3))
        self.assertEqual(run.judge(0, [dict(ok, ran=0, done=0)], 0), "no test ran")
        # A listed skip does not stand for the tests that should have run beside it.
        skipped = dict(ok, done=0, skipped=4)
        self.assertEqual(run.judge(0, [skipped], 4), "no test ran: all 4 were skipped")
        self.assertEqual(run.judge(0, [skipped, skipped], 8), "no test ran: all 8 were skipped")
        self.assertIsNone(run.judge(0, [skipped, dict(ok, ran=1, done=1)], 4))
        self.assertIsNone(run.judge(0, [dict(ok, ran=1, done=1, skipped=3)], 3))
        self.assertEqual(run.judge(0, [dict(ok, skipped=2)], 3),
                         "skips: 2 in 4 tests, 3 listed in exceptions.json")
        self.assertEqual(run.judge(0, [dict(ok, skipped=2), ok], 1),
                         "skips: 2 in 8 tests, 1 listed in exceptions.json")
        bad = dict(ok, errors=1, skipped=1, ok=False)
        for runs in ([ok, bad], [bad, ok]):
            self.assertEqual(run.judge(1, runs, 1), "exit 1: ran=8 errors=1")
            self.assertEqual(run.judge(0, runs, 1), "exit 0: ran=8 errors=1")
        self.assertEqual(run.judge(0, [dict(ok, failures=2, unexpected=1, ok=False)], 0),
                         "exit 0: ran=4 failures=2 unexpected=1")
        self.assertEqual(run.judge(0, [dict(ok, ok=False)], 0), "exit 0: ran=4")
        left = dict(ok, ran=0, done=0, unfinished=1, ok=False)
        self.assertEqual(run.judge(0, [ok, left], 0), "exit 0: ran=4 unfinished=1")
        self.assertEqual(run.judge(2, [ok], 0), "exit 2: ran=4")
        self.assertEqual(run.judge(-9, [], 0), "exit -9 without a unittest result")
        self.assertEqual(run.judge(0, None, 0), "an unreadable result")

    def test_a_record_is_read_whole_or_not_at_all(self):
        record = self.repo / "record"
        self.assertEqual(run.results(record), [])
        line = dict(ran=4, done=3, skipped=1, failures=0, errors=0, unexpected=0, ok=True)
        begun, ended = json.dumps(run.BEGUN) + "\n", json.dumps(line) + "\n"
        read = dict(line, unfinished=0)
        # Two runs at a time write their lines in any order.
        for text in (begun + ended + begun + json.dumps(dict(line, ok=False)) + "\n",
                     begun + begun + ended + json.dumps(dict(line, ok=False)) + "\n"):
            record.write_text(text)
            self.assertEqual(run.results(record), [read, dict(read, ok=False)])
        for text in ("{", "[]\n", "4\n", json.dumps(dict(line, ran="many")), "\xff",
                     json.dumps({key: value for key, value in line.items() if key != "skipped"}),
                     json.dumps({key: value for key, value in line.items() if key != "done"}),
                     json.dumps({key: value for key, value in line.items() if key != "ok"})):
            record.write_text(begun + begun + ended + text, encoding="latin-1")
            self.assertIsNone(run.results(record), text)
        # More results than runs that began.
        for text in (ended, begun + ended + ended):
            record.write_text(text)
            self.assertIsNone(run.results(record), text)
        # A run that began and left no counts is one that failed.
        left = dict.fromkeys(read, 0) | dict(unfinished=1, ok=False)
        record.write_text(begun)
        self.assertEqual(run.results(record), [left])
        record.write_text(begun + ended + begun + begun)
        self.assertEqual(run.results(record), [read, dict(left, unfinished=2)])
        # Only true is a pass.
        record.write_text(begun + json.dumps(dict(line, ok="yes")))
        self.assertEqual(run.results(record), [dict(read, ok=False)])

    def test_what_a_file_leaves_running_ends_with_it(self):
        name = self.write("examples/a/test_leaves.py", """
            import subprocess, sys, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
                    with open("children.txt", "a") as log:
                        print(child.pid, file=log)
                    self.assertTrue(open("children.txt").read().count("\\n") > LIMIT)
        """.replace("LIMIT", "2"))
        self.fails(name, "exit 1: ran=1 failures=1")
        self.gone(2)
        (self.repo / "children.txt").unlink()
        (self.repo / name).write_text((self.repo / name).read_text().replace("> 2", "> 0"))
        self.passes(name)
        self.gone(1)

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
        self.gone(2)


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
        self.summary.write_text("Earlier result\n")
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
        result = (
            "3 of 3 test files passed, 2 of them only on a second run alone, "
            "0 not run by exceptions.json.\n"
            f"ok only alone: {a}: first exit 1: ran=1 failures=1\n"
            f"ok only alone: {b}: first exit 1: ran=1 failures=1\n")
        self.assertTrue(out.endswith("\n" + result), out)
        self.assertEqual(self.summary.read_text(), "Earlier result\n\n### Examples and evaluations\n\n<pre>"
                         + result + "</pre>\n")

    def test_summary_quotes_file_names_and_omits_test_output(self):
        name = self.write("examples/a/test_<tag>&.py", FAIL)
        self.fails(name, "exit 1: ran=1 failures=1")
        summary = self.summary.read_text()
        self.assertIn("0 of 1 test files passed", summary)
        self.assertIn("FAIL examples/a/test_&lt;tag&gt;&amp;.py: exit 1: ran=1 failures=1", summary)
        self.assertNotIn("planted", summary)

    def test_an_unwritable_summary_does_not_change_the_result(self):
        self.write("examples/test_ok.py", PASS)
        self.summary.mkdir()
        code, out, err = self.go()
        self.assertEqual(code, 0)
        self.assertIn("1 of 1 test files passed", out)
        self.assertIn("could not write job summary", err)

    def test_a_file_that_fails_twice_fails_and_gets_no_third_run(self):
        ok = self.write("examples/a/test_ok.py", PASS)
        name = self.write("examples/a/test_bad.py", self.FLAKY.replace("LIMIT", "2"))
        out = self.fails(name, "exit 1: ran=1 failures=1")
        self.assertEqual(sorted(self.runs(out)), [(name, False), (name, False), (ok, True)])
        self.assertEqual((self.repo / (name + ".runs")).read_text(), "xx")
        self.assertEqual(out.count("AssertionError: 1 == 1 : first run"), 1)
        self.assertEqual(out.count("AssertionError: 2 not less than 2 : later run"), 1)
        self.assertTrue(out.endswith(
            "\n1 of 2 test files passed, 0 of them only on a second run alone, "
            "0 not run by exceptions.json.\n"
            f"FAIL {name}: exit 1: ran=1 failures=1\n"), out)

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
        self.ended(*seen)


    def test_an_interrupt_as_a_second_run_starts_ends_it(self):
        # The file fails at once and would sleep through its second run. The interrupt
        # comes when that run's process exists and the runner does not hold it yet.
        self.write("examples/a/test_twice.py", """
            import time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    with open("runs.txt", "a") as log:
                        log.write("x")
                    self.assertGreater(len(open("runs.txt").read()), 1, "first run")
                    time.sleep(20)
        """)
        (self.repo / "exceptions.json").write_text("{}")
        code = """
import pathlib, signal, subprocess, sys, threading
import run

class Launch(subprocess.Popen):
    count = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Launch.count += 1
        if Launch.count == 2:
            pathlib.Path(sys.argv[2], "second.txt").write_text(f"{self.pid}\\n")
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)

subprocess.Popen = Launch
repo = pathlib.Path(sys.argv[2])
sys.exit(run.main(["--binary", sys.argv[1]], repo, repo / "exceptions.json"))
"""
        runner = subprocess.Popen([sys.executable, "-B", "-c", code, str(self.binary), str(self.repo)],
                                  cwd=Path(run.__file__).parent, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        self.addCleanup(runner.kill)
        out, err = runner.communicate(timeout=60)
        self.assertEqual(runner.returncode, -signal.SIGINT, err)
        self.assertIn("KeyboardInterrupt", err)
        self.assertEqual(self.runs(out), [("examples/a/test_twice.py", False)])
        self.assertIn("AssertionError: 1 not greater than 1 : first run", out)
        self.assertNotIn("test files passed", out)
        second = int((self.repo / "second.txt").read_text())
        self.ended(second)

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
            started = time.monotonic()
            run.HALTED.set()
            with self.assertRaises(run.Refused):
                first.result(30)
            self.assertLess(time.monotonic() - started, 20)
        # Nothing stands in for a process here: a file that is started fails the test at
        # once, before the runner has a process number to wait for or to signal.
        with (patch.object(run.subprocess, "Popen", side_effect=AssertionError("a file was started")),
              patch.object(run.os, "waitid", side_effect=AssertionError("waited for a process")),
              patch.object(run.os, "killpg", side_effect=AssertionError("sent a signal")),
              self.assertRaises(run.Refused)):
            run.run(self.repo, later, {}, str(self.binary), 200)
        self.assertFalse((self.repo / "later.txt").exists())

    def test_an_interrupt_while_files_are_handed_out_starts_none_of_the_rest(self):
        names = [self.write(f"examples/a/test_{n}.py", """
            import os, time, unittest
            class T(unittest.TestCase):
                def test_one(self):
                    with open("started.txt", "a") as log:
                        print(os.getpid(), file=log)
                    time.sleep(300)
        """) for n in "abc"]
        started = self.repo / "started.txt"
        test = self

        class Stopped(ThreadPoolExecutor):
            """The first file is running and the second waits when the third is handed out."""

            def submit(self, work, name):
                if name == names[2]:
                    until = time.monotonic() + 30
                    # Until its process number is written whole, with the end of its line.
                    while not (started.exists() and started.read_text().endswith("\n")):
                        test.assertLess(time.monotonic(), until, "the first file never started")
                        time.sleep(0.05)
                    raise KeyboardInterrupt
                return super().submit(work, name)

        self.addCleanup(run.HALTED.clear)
        begun = time.monotonic()
        with patch.object(run, "ThreadPoolExecutor", Stopped), self.assertRaises(KeyboardInterrupt):
            self.go("--jobs", "1", "--timeout", "40")
        # Not the 40 seconds after which the first file would have made way for the second.
        self.assertLess(time.monotonic() - begun, 35)
        first, = [int(pid) for pid in started.read_text().split()]
        self.ended(first)

    def test_only_a_real_process_number_above_one_is_signalled(self):
        # To killpg, 0 is the runner's own group and 1 is every process of the user. A
        # stand-in for a process converts to 1. os.killpg is replaced for all of this test.
        sent = []
        with patch.object(run.os, "killpg", lambda *args: sent.append(args)):
            self.assertEqual(int(MagicMock().pid), 1)
            for pid in (MagicMock().pid, MagicMock(), True, False, 1, 0, -1, -4321, 1.0, 4321.0,
                        "4321", b"4321", None, [4321], IntEnum("Pid", "one two").two):
                with self.subTest(pid=pid), self.assertRaises(ValueError):
                    run.end_group(pid)
            self.assertEqual(sent, [])
            run.end_group(4321)
            self.assertEqual(sent, [(4321, signal.SIGKILL)])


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

    def jobs(self):
        workflow = (run.REPO / ".github/workflows/ci.yml").read_text()
        jobs = re.split(r"^  ([\w-]+):\n", workflow.split("\njobs:\n", 1)[1], flags=re.M)
        return dict(zip(jobs[1::2], jobs[2::2]))

    def lines(self):
        """Every line of the job but its comments."""
        return [line.strip() for line in self.jobs()["examples"].splitlines()
                if line.strip() and not line.strip().startswith("#")]

    def test_ci_runs_all_of_it_on_the_build_of_the_checkout(self):
        # No filter, shard, retry or ignored failure.
        self.assertEqual(self.lines(), [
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
            "- run: cargo build --locked -p exograph",
            "- run: cargo build --locked --manifest-path examples/import/Cargo.toml --examples",
            "- run: cargo test --locked --manifest-path examples/import/Cargo.toml",
            "- run: python3 scripts/example-tests/run.py --binary target/debug/exograph",
        ])
        self.assertRegex(self.jobs()["required"], r"\n    needs: \[.*\bexamples\b.*\]\n")

    def test_the_readme_gives_the_builds_and_the_command_of_the_job(self):
        # Its first block is what a reader runs. Without the planner's build three tests
        # skip there as they would in the job, and the runner fails their file.
        steps = [line.removeprefix("- run: ") for line in self.lines() if line.startswith("- run: ")]
        commands = "".join(step + "\n" for step in steps
                           if step.startswith(("cargo build ", "cargo test ")) or "example-tests/run.py" in step)
        self.assertEqual(commands.count("\n"), 4)
        # Only this page. One that an editorial pull request may change alone, such as
        # CONTRIBUTING.md, would fail here on main after that pull request had passed.
        readme = Path(__file__).with_name("README.md").read_text()
        self.assertEqual(re.findall(r"^```sh\n(.*?)^```$", readme, flags=re.M | re.S)[0], commands)

if __name__ == "__main__":
    unittest.main()
