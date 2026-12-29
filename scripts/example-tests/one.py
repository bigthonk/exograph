#!/usr/bin/env python3
"""Run one test file and record what its own unittest runs found.

    python3 -B scripts/example-tests/one.py <record> <test file> [arguments...]

Without arguments the file is loaded as a module and the tests in it run, with its
folder first on the import path and the present folder second, as unittest discovery
has them. No other file's tests are looked for. With arguments the file runs as a
script that gets them.

The record gets one JSON line for each unittest run the file's process makes that is
not inside another. run.py judges by these lines, never by what the file printed.
"""

import importlib.util
import json
import os
import sys
import types
import unittest


def recording(record):
    """Make every text runner of this process write its result, unless a test started it."""
    inner = unittest.TextTestRunner.run
    depth = 0

    def run(self, test):
        nonlocal depth
        depth += 1
        try:
            result = inner(self, test)
        finally:
            depth -= 1
        if depth == 0:
            found = dict(ran=result.testsRun, skipped=len(result.skipped),
                         failures=len(result.failures), errors=len(result.errors),
                         unexpected=len(result.unexpectedSuccesses), ok=result.wasSuccessful())
            with open(record, "a", encoding="utf-8") as lines:
                lines.write(json.dumps(found) + "\n")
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
