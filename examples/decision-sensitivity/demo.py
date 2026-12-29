"""Run the Quay Street what-if on synthetic notes in a disposable home."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def line_id(line):
    return hashlib.sha256(line.removeprefix("- ").encode()).hexdigest()[:12]


def report(*sources):
    refs = " ".join(f"src:[[{name}]]" for name in sources)
    return f"- [status] Lift closed. #stated {refs} (2026-03-20)"


NOTICE = report("Bulletin")
VISIT = report("Field visit")
CHOICE = "- [decision] Use the ramp. #stated src:[[Dispatch]] src:[[Digest]] " \
         "src:[[Scout]] src:[[Paper]] src:[[Visit]] (2026-03-20)"
OBJECTION = f"- [contradiction] Use the lift. [[Route#^{line_id(CHOICE)}]] #stated (2026-03-20)"
NOTES = {
    "sources/bulletin": ("Bulletin", "City Lifts announced the closure."),
    "sources/visit": ("Field visit", "Priya saw the doors taped over."),
    "dispatch": ("Dispatch", NOTICE),
    "digest": ("Digest", report("Dispatch")),
    "scout": ("Scout", report("Digest")),
    "paper": ("Paper", report("Dispatch")),
    "visit": ("Visit", VISIT),
    "route": ("Route", CHOICE),
    "objection": ("Objection", OBJECTION),
}


def seed(binary, root, env, notes=NOTES):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "city"\n[people.alex]\n[people.bob]\n')
    for name, (title, body) in notes.items():
        path = root / "vaults" / (name + ".md" if name.startswith("person/") else f"org/{name}.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"# {title}\n\n{body}\n".encode())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                   check=True, env=env, stdout=subprocess.DEVNULL)


def command(binary, root, decision=("route", CHOICE), exclude=("dispatch", NOTICE),
            actor="person:alex", vault="org", extra_excludes=(), discover=False):
    args = [sys.executable, "-B", HERE / "what_if.py", "--binary", binary, "--root", root,
            "--as", actor, "--vault", vault,
            "--decision", decision[0] + ".md", line_id(decision[1])]
    if discover:
        return args + ["--discover"]
    for name, line in (exclude, *extra_excludes):
        args.extend(["--exclude", name + ".md", line_id(line)])
    return args


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--joint", action="store_true", help="also exclude the field visit")
    mode.add_argument("--discover", action="store_true", help="find minimal exclusions")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        env = {"HOME": home, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(home), env)
        extra = [("visit", VISIT)] if args.joint else []
        args = command(args.binary, home, extra_excludes=extra, discover=args.discover)
        sys.exit(subprocess.call(args, env=env))
