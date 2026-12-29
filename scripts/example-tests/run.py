#!/usr/bin/env python3
"""Run every test file of examples/ and eval/ against one portable build.

    python3 scripts/example-tests/run.py --binary rattle/rust/target/debug/exograph

Exit 0: every file ran and passed. Exit 1: a file failed twice. Exit 2: nothing was judged.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("examples", "eval")
EXCEPTIONS = Path(__file__).with_name("exceptions.json")
NAME = re.compile(r"test_.*\.py|.*_test\.py")
# The names by which the test files look for the build.
BINARY = ("EXOGRAPH", "EXOGRAPH_BIN", "EXOGRAPH_BINARY")
# The end of a unittest report: the count, an empty line and the verdict.
SUMMARY = re.compile(r"^Ran (\d+) tests? in [0-9.]+s\n\n(OK|FAILED|NO TESTS RAN)(?: \((.*)\))?$", re.M)
SHOWN = 60000
# The test files that have started and whose exit has not been taken yet.
RUNNING = set()
LOCK = threading.Lock()
HALTED = threading.Event()


class Refused(Exception):
    """The run cannot start. Nothing was tested."""


def test_files(repo):
    found = []
    for root in ROOTS:
        for folder, _, names in os.walk(repo / root):
            found.extend(Path(folder, name).relative_to(repo).as_posix()
                         for name in names if NAME.fullmatch(name))
    return sorted(found)


def unique(pairs):
    entry = dict(pairs)
    if len(entry) != len(pairs):
        raise Refused("exceptions: a name is given twice")
    return entry


def exceptions(path, files):
    """Each entry changes how one existing test file is run, and says why."""
    try:
        listed = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError) as error:
        raise Refused(f"exceptions: {error}") from None
    if not isinstance(listed, dict):
        raise Refused("exceptions: not an object")
    for name, entry in listed.items():
        def need(condition, problem):
            if not condition:
                raise Refused(f"exceptions: {name}: {problem}")

        need(name in files, "no such test file")
        need(isinstance(entry, dict), "not an object")
        why = entry.get("why")
        need(isinstance(why, str) and why.strip(), "needs a why")
        rest = entry.keys() - {"why"}
        if "run" in rest:
            need(rest == {"run"} and entry["run"] is False, "run can only be false, alone")
            continue
        need(rest and rest <= {"args", "skipped"}, "needs args, skipped or run")
        args = entry.get("args", [""])
        need(isinstance(args, list) and args and all(isinstance(arg, str) for arg in args),
             "args is a list of strings")
        skipped = entry.get("skipped", 1)
        need(type(skipped) is int and skipped > 0, "skipped is a count above zero")
    return listed


def command(name, entry, binary):
    """One file by its own tests. Every other file is found by unittest."""
    if "args" in entry:
        return [sys.executable, "-B", name,
                *(binary if arg == "{binary}" else arg for arg in entry["args"])]
    folder, _, file = name.rpartition("/")
    return [sys.executable, "-B", "-m", "unittest", "discover", "-v", "-s", folder, "-p", file]


def judge(code, report, listed):
    """Why this file did not pass, or None. Only a whole unittest report counts."""
    found = SUMMARY.findall(report)
    if not found:
        return f"exit {code} without a unittest summary"
    ran, verdict, detail = found[-1]
    if code != 0 or verdict != "OK":
        return f"exit {code}: {verdict} {detail}".rstrip()
    if int(ran) == 0:
        return "no test ran"
    skipped = sum(int(count) for count in re.findall(r"\bskipped=(\d+)", detail))
    if skipped != listed:
        return f"{skipped} of {ran} tests skipped, {listed} listed in {EXCEPTIONS.name}"
    return None


def run(repo, name, entry, binary, limit):
    """Give the file an empty home and the build, and nothing else of the caller's."""
    started = time.monotonic()
    with (tempfile.TemporaryDirectory(prefix="example-tests-", ignore_cleanup_errors=True) as home,
          tempfile.TemporaryFile() as output):
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "LANG": "C.UTF-8",
               **dict.fromkeys(BINARY, binary)}
        if "TMPDIR" in os.environ:
            env["TMPDIR"] = os.environ["TMPDIR"]
        with LOCK:
            if HALTED.is_set():
                raise Refused("interrupted")
            process = subprocess.Popen(command(name, entry, binary), cwd=repo, env=env,
                                       stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            RUNNING.add(process)
        try:
            code = process.wait(limit)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            stop([process])
            process.wait()
            with LOCK:
                RUNNING.discard(process)
        output.seek(0)
        report = output.read().decode("utf-8", "replace")
    if code is None:
        problem = f"no result within {limit:g} seconds"
    else:
        problem = judge(code, report, entry.get("skipped", 0))
    return name, problem, report, time.monotonic() - started


def stop(processes):
    """End each file that is still running, with what it started in its session."""
    with LOCK:
        for process in processes:
            # Its exit has not been taken, so the group of that number is still its own.
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)


def halt():
    """Start no further file and end those that run."""
    with LOCK:
        HALTED.set()
        running = list(RUNNING)
    stop(running)


def chosen(files, only):
    for path in only:
        if not any(name == path or name.startswith(path.rstrip("/") + "/") for name in files):
            raise Refused(f"{path}: no test file there")
    return [name for name in files
            if not only or any(name == path or name.startswith(path.rstrip("/") + "/") for path in only)]


def main(argv=None, repo=REPO, listed=EXCEPTIONS):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", type=Path, required=True, help="the portable exograph build")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1),
                        help="test files at a time (default: %(default)s)")
    parser.add_argument("--timeout", type=float, default=1200,
                        help="seconds for one test file (default: %(default)s)")
    parser.add_argument("paths", nargs="*", help="only these folders or test files")
    args = parser.parse_args(argv)
    try:
        if args.jobs < 1 or not args.timeout > 0:
            raise Refused("--jobs and --timeout are above zero")
        binary = args.binary.resolve()
        if not (binary.is_file() and os.access(binary, os.X_OK)):
            raise Refused(f"{args.binary}: no executable there")
        files = test_files(repo)
        entries = exceptions(listed, files)
        selected = chosen(files, args.paths)
        waived = [name for name in selected if "run" in entries.get(name, {})]
        tests = [name for name in selected if name not in waived]
        if not tests:
            raise Refused("no test file to run")
    except Refused as error:
        print(f"example-tests: {error}", file=sys.stderr)
        return 2

    def one(name):
        name, problem, report, seconds = run(repo, name, entries.get(name, {}), str(binary),
                                             args.timeout)
        print(f"{'FAIL' if problem else 'ok  '} {seconds:6.1f}s  {name}", flush=True)
        return name, problem, report

    def show(name, problem, report):
        print(f"\n=== {name}: {problem}\n{report[-SHOWN:].rstrip()}\n=== end of {name}\n", flush=True)

    first = []
    with ThreadPoolExecutor(args.jobs) as pool:
        pending = [pool.submit(one, name) for name in tests]
        try:
            for done in as_completed(pending):
                if done.result()[1]:
                    first.append(done.result())
        except BaseException:
            # Interrupted. Leave nothing running behind.
            pool.shutdown(wait=False, cancel_futures=True)
            halt()
            raise
    # Some tests depend on timing and fail on busy processors. A file that failed
    # gets one more run with nothing beside it, and both runs are shown.
    failed, alone = [], []
    for name, problem, report in sorted(first):
        show(name, problem, report)
        _, second, report = one(name)
        if second:
            show(name, second, report)
        (failed if second else alone).append((name, second or problem))
    for name in waived:
        print(f"not run: {name}: {entries[name]['why']}")
    print(f"\n{len(tests) - len(failed)} of {len(tests)} test files passed, "
          f"{len(alone)} of them only on a second run alone, "
          f"{len(waived)} not run by {listed.name}.")
    for name, problem in alone:
        print(f"ok only alone: {name}: first {problem}")
    for name, problem in failed:
        print(f"FAIL {name}: {problem}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
