#!/usr/bin/env python3
"""Run every test file of examples/ and eval/ against one portable build.

    python3 scripts/example-tests/run.py --binary rattle/rust/target/debug/exograph

Exit 0: every file ran and passed. Exit 1: a file failed twice. Exit 2: nothing was judged.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import html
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
# Starts one test file and records the result of its unittest runs.
ONE = Path(__file__).with_name("one.py")
# What the record counts in each run. "done" are the tests that were not skipped whole.
# The last four fail the file. "unfinished" is a run that began and left no counts.
COUNTS = ("ran", "done", "skipped", "failures", "errors", "unexpected", "unfinished")
# The line that one.py writes when a run begins.
BEGUN = {"begun": True}
SHOWN = 60000
# Set when the run is interrupted. Each running file is then ended and none starts.
HALTED = threading.Event()


class Refused(Exception):
    """The run cannot start. Nothing was tested."""


def unread(error):
    raise Refused(f"{error.filename}: {error.strerror}. Its test files would go unseen")


def test_files(repo):
    found = []
    for root in ROOTS:
        for folder, _, names in os.walk(repo / root, onerror=unread):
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


def command(name, entry, binary, record):
    """One file by its own tests, with the build put into the arguments it takes."""
    return [sys.executable, "-B", str(ONE), str(record), name,
            *(binary if arg == "{binary}" else arg for arg in entry.get("args", []))]


def results(record):
    """What one.py wrote: the counts of each unittest run of the file. None if unreadable.

    A run that began and did not end is added as one that failed.
    """
    try:
        found = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
        ended = [run for run in found if run != BEGUN]
        runs = [{key: int(run[key]) for key in COUNTS[:-1]} | {"unfinished": 0, "ok": run["ok"] is True}
                for run in ended]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, KeyError):
        return None
    unfinished = len(found) - 2 * len(ended)
    if unfinished < 0:
        return None
    if unfinished:
        runs.append(dict.fromkeys(COUNTS, 0) | {"unfinished": unfinished, "ok": False})
    return runs


def judge(code, runs, listed):
    """Why this file did not pass, or None. What it printed is never asked."""
    if not runs:
        return f"exit {code} without a unittest result" if runs == [] else "an unreadable result"
    ran, done, skipped, *faults = (sum(run[key] for run in runs) for key in COUNTS)
    if code != 0 or not all(run["ok"] for run in runs):
        detail = "".join(f" {key}={count}" for key, count in zip(COUNTS[3:], faults) if count)
        return f"exit {code}: ran={ran}{detail}"
    if done <= 0:
        return "no test ran" if ran == 0 else f"no test ran: all {ran} were skipped"
    if skipped != listed:
        return f"skips: {skipped} in {ran} tests, {listed} listed in {EXCEPTIONS.name}"
    return None


def exited(pid, until):
    """Wait for the file to end without collecting it. False: out of time, or halted."""
    while os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
        if time.monotonic() >= until or HALTED.is_set():
            return False
        time.sleep(0.02)
    return True


def end_group(pid):
    """Kill what is left of the process group that a started test file leads.

    Only a real process number above 1 names such a group. To killpg, 0 is the runner's
    own group and 1 is every process the user may signal, and a stand-in for a process
    can convert to either. Anything else is refused before a signal is sent.
    """
    if type(pid) is not int or pid <= 1:
        raise ValueError(f"not the process group of a test file: {pid!r}")
    os.killpg(pid, signal.SIGKILL)


def run(repo, name, entry, binary, limit):
    """Give the file an empty home and the build, and nothing else of the caller's."""
    started = time.monotonic()
    with (tempfile.TemporaryDirectory(prefix="example-tests-", ignore_cleanup_errors=True) as home,
          tempfile.TemporaryDirectory(prefix="example-tests-") as kept,
          tempfile.TemporaryFile() as output):
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "LANG": "C.UTF-8",
               **dict.fromkeys(BINARY, binary)}
        if "TMPDIR" in os.environ:
            env["TMPDIR"] = os.environ["TMPDIR"]
        if HALTED.is_set():
            raise Refused("interrupted")
        record = Path(kept, "result")
        process = subprocess.Popen(command(name, entry, binary, record), cwd=repo, env=env,
                                   stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            ended = exited(process.pid, started + limit)
        finally:
            # Its exit is not collected yet, so the process group of its number is still
            # its own. What the file started in that group and left running ends here.
            end_group(process.pid)
            code = process.wait()
        output.seek(0)
        report = output.read().decode("utf-8", "replace")
        if HALTED.is_set():
            raise Refused("interrupted")
        problem = judge(code, results(record), entry.get("skipped", 0)) if ended else (
            f"no result within {limit:g} seconds")
    return name, problem, report, time.monotonic() - started


def in_threads(work, names, jobs):
    """Run each file on a worker thread, `jobs` at a time. Their results as they come.

    An interrupt reaches the main thread only, and that thread waits here: it halts the
    files that are running and starts no other. No file is started on the main thread,
    where an interrupt could come between the start of a process and the wait for it.
    """
    found = []
    with ThreadPoolExecutor(jobs) as pool:
        try:
            pending = [pool.submit(work, name) for name in names]
            for done in as_completed(pending):
                found.append(done.result())
        except BaseException:
            # Interrupted. Each running file sees this and ends its process group.
            HALTED.set()
            pool.shutdown(cancel_futures=True)
            raise
    return found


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

    first = [result for result in in_threads(one, tests, args.jobs) if result[1]]
    # Some tests depend on timing and fail on busy processors. A file that failed
    # gets one more run with nothing beside it, and both runs are shown.
    failed, alone = [], []
    for name, problem, report in sorted(first):
        show(name, problem, report)
        (_, second, report), = in_threads(one, [name], 1)
        if second:
            show(name, second, report)
        (failed if second else alone).append((name, second or problem))
    for name in waived:
        print(f"not run: {name}: {entries[name]['why']}")
    lines = [f"{len(tests) - len(failed)} of {len(tests)} test files passed, "
             f"{len(alone)} of them only on a second run alone, "
             f"{len(waived)} not run by {listed.name}."]
    lines.extend(f"ok only alone: {name}: first {problem}" for name, problem in alone)
    lines.extend(f"FAIL {name}: {problem}" for name, problem in failed)
    result = "\n".join(lines)
    print("\n" + result)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        try:
            with open(summary, "a", encoding="utf-8", errors="backslashreplace") as step:
                print(f"\n### Examples and evaluations\n\n<pre>{html.escape(result)}\n</pre>", file=step)
        except OSError as error:
            print(f"example-tests: could not write job summary: {error}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
