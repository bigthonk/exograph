#!/usr/bin/env python3
"""Checks of run.py that need no model: python3 eval/compare/run_test.py"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402
# CI runs this file by name; the checks of issue #570 come with it.
from expansion_test import *  # noqa: E402,F401,F403
from test_system_mem0 import Mem0Test  # noqa: E402,F401
from test_system_zep import ZepTest  # noqa: E402,F401


class RecordedPath(unittest.TestCase):
    """Security review SC-7: result files recorded the question file's absolute path."""

    def test_a_set_in_the_repository_is_named_from_its_root(self):
        q = os.path.join(run.REPO, "eval", "compare", "sets", "set3-org.json")
        self.assertEqual(run.recorded_path(q, "/elsewhere/run"), "eval/compare/sets/set3-org.json")

    def test_a_set_in_the_run_directory_is_named_from_it(self):
        home = os.path.join(os.sep, "Users", "someone", "runs", "r1")
        got = run.recorded_path(os.path.join(home, "questions.json"), home, repo="/nowhere/repo")
        self.assertEqual(got, "<run dir>/questions.json")

    def test_any_other_path_keeps_only_its_file_name(self):
        q = os.path.join(os.sep, "Users", "someone", "Documents", "q.json")
        got = run.recorded_path(q, "/elsewhere/run", repo="/nowhere/repo")
        self.assertEqual(got, "q.json")
        self.assertNotIn("someone", got)

    def test_main_records_no_absolute_path(self):
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")).read()
        self.assertNotIn('"questions": qfile', src)


if __name__ == "__main__":
    unittest.main()
