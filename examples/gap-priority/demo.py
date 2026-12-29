"""Compare two fresh readers before and after the South berth inspection."""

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
    return (f"- [{kind}] {text} #stated (unsourced - owner fiat, ferry log) "
            f"(2026-04-{day:02})")


def line_id(line):
    return sha256(line[2:].encode()).hexdigest()[:12]


def pointer(title, line):
    return f"[[{title}#^{line_id(line)}]]"


def choice(priority, line, yes, no):
    return ["--choice", str(priority), f"org:choices.md#^{line_id(line)}", yes, no]


SOUTH = observation("question", "Did Safety clear South berth?")
INK = observation("question", "Was the footer blue?")
SAIL = observation("decision", "Sail Birch " + pointer("Checks", SOUTH))
COPIES = [observation("report", f"Copy {i} " + pointer("Checks", INK)) for i in range(12)]
PRINT = observation("decision", "Print timetable " + " ".join(pointer("Reports", c) for c in COPIES))
CHOICES = choice(9, SAIL, "Birch", "neither") + choice(1, PRINT, "print", "print")
DEPTH = observation("question", "measurable: Does South meet the depth threshold?")
BERTH = observation("decision", "Choose berth " + pointer("Checks", DEPTH))
INSPECTION = choice(10, BERTH, "South", "divert") + CHOICES


def answer(question, value="yes", day=2):
    return observation("supersedes", value + " " + pointer("Checks", question), day)


def note(root, title, *lines, vault="org"):
    path = root / "vaults" / vault / (title.lower() + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(["# " + title, "", *lines, ""]), encoding="utf-8")


def seed(root):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "harbour"\n[people.reader]\n[people.pilot]\n')
    note(root, "Checks", SOUTH, INK)
    note(root, "Reports", *COPIES)
    note(root, "Choices", SAIL, PRINT)


def inspection(root):
    seed(root)
    note(root, "Checks", SOUTH, INK, DEPTH)
    note(root, "Choices", SAIL, PRINT, BERTH)
    sources = root / "vaults/org/sources"
    sources.mkdir()
    (sources / "inspection.md").write_bytes((HERE / "eval/inspection.md").read_bytes())


def environment(root):
    return {"HOME": str(root), "PATH": os.environ["PATH"]}


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=environment(root),
                   stdout=subprocess.DEVNULL, check=True)


def run(binary, root, choices=CHOICES, actor="person:reader", *extra, review=None):
    return subprocess.run(
        [sys.executable, "-IB", HERE / "priority.py", "--binary", binary, "--root", root,
         "--as", actor, *choices, *extra], env=environment(root), timeout=60,
        capture_output=True, text=True, input=review)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--budget", type=int, help="also review a depth inspection at this cost cap")
    args = parser.parse_args()
    if args.budget is not None and args.budget < 0:
        parser.error("budget must be nonnegative")
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        choices, extra, review = CHOICES, [], None
        checks = [SOUTH, INK, answer(SOUTH)]
        if args.budget is None:
            seed(home)
        else:
            inspection(home)
            choices, extra = INSPECTION, ["--budget", str(args.budget)]
            review = (HERE / "eval/review.json").read_text()
            checks = [SOUTH, INK, DEPTH, answer(DEPTH)]
        sync(args.binary, home)
        before = run(args.binary, home, choices, "person:reader", *extra, review=review)
        before.check_returncode()
        note(home, "Checks", *checks)
        sync(args.binary, home)
        after = run(args.binary, home, choices, "person:pilot", *extra, review=review)
        after.check_returncode()
        print(json.dumps(dict(before=json.loads(before.stdout), after=json.loads(after.stdout)),
                         indent=2))
