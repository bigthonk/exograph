"""Adopt the load test's answer, then reverse it, and compare the two rechecks."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def observation(kind, text, day=1):
    return (f"- [{kind}] {text} #stated (unsourced - owner fiat, bridge log) "
            f"(2026-04-{day:02})")


def line_id(line):
    return sha256(line[2:].encode()).hexdigest()[:12]


def pointer(title, line):
    return f"[[{title}#^{line_id(line)}]]"


def name(title, line, vault="org"):
    return f"{vault}:{title.lower()}.md#^{line_id(line)}"


def needs(dependent, premise, value="yes", day=1):
    return observation("dependency", f"{pointer('Checks', dependent)} needs {value} "
                       f"{pointer('Checks', premise)}", day)


def answer(line, value="yes", day=2):
    return observation("supersedes", value + " " + pointer("Checks", line), day)


def objection(title, line, text, day=1):
    return observation("contradiction", text + " " + pointer(title, line), day)


LOAD = observation("question", "measurable: Does the deck hold the test load?")
RAILS = observation("question", "measurable: Do the new railings fit the deck?")
CYCLES = observation("question", "May cyclists use the bridge?")
RAMPS = observation("question", "measurable: Do the cycle ramps line up with the railings?")
SIGNS = observation("question", "Should the cycle signs be ordered?")
ROUTE = observation("question", "Is the riverside cycle route confirmed?")
PARK = observation("question", "measurable: Is the car park resurfacing on budget?")
QUESTIONS = [LOAD, RAILS, CYCLES, RAMPS, SIGNS, ROUTE, PARK]

RAILS_LOAD = needs(RAILS, LOAD)
CYCLES_LOAD = needs(CYCLES, LOAD)
RAMPS_RAILS = needs(RAMPS, RAILS)
RAMPS_CYCLES = needs(RAMPS, CYCLES)
SIGNS_CYCLES = needs(SIGNS, CYCLES)
SIGNS_ROUTE = needs(SIGNS, ROUTE)
ROUTE_SIGNS = needs(ROUTE, SIGNS)
DEPENDS = [RAILS_LOAD, CYCLES_LOAD, RAMPS_RAILS, RAMPS_CYCLES, SIGNS_CYCLES, SIGNS_ROUTE,
           ROUTE_SIGNS]
WALKING = objection("Depends", CYCLES_LOAD, "Riders may walk their bikes whatever the test says")

HELD = answer(LOAD)
FAILED = answer(HELD, "no", 3)


def note(root, title, *lines, vault="org"):
    path = root / "vaults" / vault / (title.lower() + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(["# " + title, "", *lines, ""]), encoding="utf-8")


def seed(root, *answers):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "bridge"\n[people.reader]\n[people.warden]\n')
    note(root, "Checks", *QUESTIONS, *answers)
    note(root, "Depends", *DEPENDS)
    note(root, "Objections", WALKING)


def environment(root):
    return {"HOME": str(root), "PATH": os.environ["PATH"]}


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=environment(root),
                   stdout=subprocess.DEVNULL, check=True)


def run(binary, root, adopted, asked=(), actor="person:reader", *extra):
    command = [sys.executable, "-IB", HERE / "recheck.py", "--binary", binary, "--root", root,
               "--as", actor, "--adopted", name("Checks", adopted), *extra]
    for line in asked:
        command += ["--question", name("Checks", line)]
    return subprocess.run(command, env=environment(root), timeout=120, capture_output=True,
                          text=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        reports = {}
        for label, adopted, answers in (("held", HELD, [HELD]), ("failed", FAILED, [HELD, FAILED])):
            seed(home, *answers)
            sync(args.binary, home)
            result = run(args.binary, home, adopted, [PARK])
            result.check_returncode()
            reports[label] = json.loads(result.stdout)
        print(json.dumps(reports, indent=2))
