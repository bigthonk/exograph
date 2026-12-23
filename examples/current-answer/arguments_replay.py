#!/usr/bin/env python3
"""Checks on a real server what the command makes of an odd value for each of its options.

    python3 examples/current-answer/arguments_replay.py --binary target/release/exograph

A value that names nothing, such as one from a variable that is not set, must never be taken for
none: the command would then answer from more than it was asked about. Each value is refused, and
the last line of the output says why, or the answer is `unknown`. The fixture and a question that
has an answer are used, with one value changed.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fixture_root import fixture_root

ODD = ("", " ", "*", "/", "nowhere")
# How the last line starts, after "current_answer: ", if the command refuses the value, or why the answer is unknown.
NO_MATCH, NO_NAME = "Why: nothing matches", "Why: no readable note has this name"
NO_VAULT, NOT_ONE = "Why: this caller can read no such vault", "give the name of one vault, and no pattern"
EMPTY, SPACE = "the name of the project or vault is empty", "the server cannot be asked for a project with space around its name"
QUERY, READ, ENDED = "search: invalid_argument: query:", "read: invalid_argument: vault:", "exograph serve ended"
DAY, SECONDS, MISSING = "on must be a day", "error: argument --settle: invalid seconds value", "error: give --root and an exograph binary"
TABLE = {   # for each option, what is expected of the values in ODD
    "query": (QUERY, QUERY, NO_MATCH, NO_MATCH, NO_MATCH),
    "--project": (EMPTY, SPACE, NO_NAME, NO_NAME, NO_NAME),
    "--vault": (EMPTY, NO_VAULT, NOT_ONE, NO_VAULT, NO_VAULT),
    "--vault beside --project": (EMPTY, READ, NOT_ONE, READ, READ),
    "--on": (DAY,) * 5,
    "--settle": (SECONDS,) * 5,
    "--as": (ENDED,) * 5,
    "--for": (ENDED,) * 5,
    "--root": (MISSING, ENDED, ENDED, ENDED, ENDED),
    "--binary": (MISSING, "[Errno", "[Errno", "[Errno", "[Errno"),
}
MORE = [("--vault", "team/*", NOT_ONE), ("--vault beside --project", "team/*", NOT_ONE), ("--project", " Launch", SPACE),
        ("--project", "projects/*.md", NO_NAME), ("--as", "person:nobody", ENDED)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    binary = str(Path(parser.parse_args().binary).resolve())
    command = str(Path(__file__).resolve().parent / "current_answer.py")
    with fixture_root(binary) as root, tempfile.TemporaryDirectory() as empty:
        def ask(option, value):
            """The exit code, and what the command printed: also what the server did, if it failed."""
            name, *beside = option.split(" beside ")
            values = {"query": "launch date", "--vault": "team/harbor", "--on": "2026-12-10", "--settle": "0",
                      "--as": "person:alice", "--root": root, "--binary": binary}
            if name == "--project":
                del values["--vault"]
            values.update({"--project": "Launch"} if beside else {}, **{name: value})
            query = values.pop("query")
            path = {"PATH": "."} if name == "--binary" else {}   # the empty directory: else a program could have such a name
            done = subprocess.run([sys.executable, command, *("%s=%s" % pair for pair in values.items()), "--", query],
                                  cwd=empty, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", env={**os.environ, **path})
            if done.returncode:
                return done.returncode, done.stdout + done.stderr
            return 0, done.stdout

        def problem(row):
            option, value, want = row
            code, said = ask(option, value)
            if want.startswith("Why: "):
                fits = code == 0 and said.startswith("UNKNOWN on ") and want in said
            else:   # its last line, and nothing of an answer or of the program before it
                last = said.rstrip("\n").split("\n")[-1]
                fits = code != 0 and last.startswith(("current_answer: " + want, "current_answer.py: " + want))
                fits = fits and "Traceback" not in said and " on 2026-" not in said
            return None if fits else "%s=%r: %r was expected, and it ended with %d: %.600s" % (option, value, want, code, said)

        for option in ("--on", "--vault beside --project"):   # the question as it is has an answer
            code, said = ask(option, {"--on": "2026-12-10"}.get(option, "team/harbor"))
            if code or not said.startswith("CURRENT on "):
                sys.exit("arguments_replay: without an odd value it ended with %d: %.600s" % (code, said))
        rows = [(option, *pair) for option, wants in TABLE.items() for pair in zip(ODD, wants)] + MORE
        with ThreadPoolExecutor(8) as pool:
            problems = list(filter(None, pool.map(problem, rows)))
        if problems:
            sys.exit("arguments_replay: " + "\n".join(problems))
        print("%d odd values of %d options: each refused, or the answer is unknown" % (len(rows), len({row[0].split()[0] for row in rows})))


if __name__ == "__main__":
    main()
