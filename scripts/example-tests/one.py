#!/usr/bin/env python3
"""Run one test file and record what its own unittest runs found.

    python3 -B scripts/example-tests/one.py <record> <test file> [arguments...]

Without arguments the file is loaded as a module and the tests in it run, with its
folder first on the import path and the present folder second, as unittest discovery
has them. No other file's tests are looked for. With arguments the file runs as a
script that gets them.

The record gets a line when a unittest run of the file's process begins and a line with
its counts when it ends, unless the run is inside another of the same thread. A process
that the file forks records nothing. run.py judges by these lines, never by what the
file printed.
"""

import importlib.util
import json
import os
import sys
import threading
import types
import unittest

# What unittest lists a subtest under. It is a TestCase too.
SUBTEST = unittest.case._SubTest


def recording(record):
    """Make every text runner of this process write its result, unless a test started it.

    A run that a test starts is inside that test's run on the same thread. Runs on two
    threads are apart, and each writes its own lines. A run that begins and is left
    without a result, by an exit for example, leaves its first line alone.
    """
    inner = unittest.TextTestRunner.run
    within = threading.local()
    owner = os.getpid()

    def note(found):
        with open(record, "a", encoding="utf-8") as lines:
            lines.write(json.dumps(found) + "\n")

    def run(self, test):
        if os.getpid() != owner:
            # A forked copy of the file's process. What it runs is not the file's result.
            return inner(self, test)
        within.depth = getattr(within, "depth", 0) + 1
        try:
            if within.depth == 1:
                note(dict(begun=True))
            result = inner(self, test)
        finally:
            within.depth -= 1
        # A copy that was forked during the run and came this far writes nothing either.
        if within.depth == 0 and os.getpid() == owner:
            # The tests that were skipped whole. A skip inside a subtest, or of a class by
            # its setUpClass, is in the same list under something that is no test itself.
            whole = sum(isinstance(test, unittest.TestCase) and not isinstance(test, SUBTEST)
                        for test, _ in result.skipped)
            note(dict(ran=result.testsRun, done=result.testsRun - whole,
                      skipped=len(result.skipped),
                      failures=len(result.failures), errors=len(result.errors),
                      unexpected=len(result.unexpectedSuccesses), ok=result.wasSuccessful()))
        return result

    unittest.TextTestRunner.run = run


def main():
    record, file, *arguments = sys.argv[1:]
    path = os.path.abspath(file)
    folder, name = os.path.split(path)
    recording(os.path.abspath(record))
    if arguments:
        # As `python3 <file> <arguments>` has them. The file becomes the main module.
        sys.argv = [file, *arguments]
        sys.path[0] = folder
        script = types.ModuleType("__main__")
        script.__file__ = path
        sys.modules["__main__"] = script
        with open(path, "rb") as source:
            code = compile(source.read(), path, "exec")
        exec(code, script.__dict__)
        return
    sys.argv = [file, "-v"]
    sys.path[0:1] = [folder, os.getcwd()]
    name = name.removesuffix(".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    unittest.main(module=module)


if __name__ == "__main__":
    main()
