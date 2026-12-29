"""Replay a relay investigation on a disposable, offline Exograph root."""

import argparse
from datetime import date
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DECISIONS = ("shutdown", "hold", "derate", "inspect", "resume")


def sync(binary, root, env):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   env=env, stdout=subprocess.DEVNULL)


def seed(binary, root, env):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "relay"\n[people.alex]\n[people.bob]\n')
    for source in (HERE / "eval").glob("*.md"):
        vault = "person/alex" if source.name == "bridge.md" else "org"
        folder = root / "vaults" / vault / "sources"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / source.name).write_bytes(source.read_bytes())
    sync(binary, root, env)


def command(binary, root, actor, tip, compare=None, as_of=None, incident=None):
    def report(name):
        note = "sources/choices.md" if name in DECISIONS else "sources/reports.md"
        return ["org", note, name]

    other = ["--compare", *report(compare)] if compare is not None else []
    if as_of is not None:
        # The incident log repeats the history and dates four decisions.
        log = "sources/history.md" if incident is None else "sources/incident.md"
        other.extend(["--as-of", as_of, "--history", "org", log])
    if incident is not None:
        other.extend(["--incident", *incident])
    return [sys.executable, "-B", HERE / "audit.py", "--binary", binary, "--root", root,
            "--as", actor, "--tip", *report(tip), *other,
            "--claims", "org", "sources/reports.md", "--claims", "person/alex", "sources/bridge.md",
            "--decisions", "org", "sources/choices.md", "--runs", "org", "sources/runs.md"]


def day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", choices=["person:alex", "person:bob"],
                        default="person:alex")
    parser.add_argument("--tip", default="bulletin")
    parser.add_argument("--compare")
    parser.add_argument("--as-of", type=day, metavar="YYYY-MM-DD")
    parser.add_argument("--incident", nargs=2, type=day, metavar=("FROM", "THROUGH"))
    args = parser.parse_args()
    if args.as_of is not None and args.compare is None:
        parser.error("--as-of requires --compare")
    if args.incident is not None and (args.as_of is None or args.incident[0] > args.incident[1]):
        parser.error("--incident requires --as-of and FROM no later than THROUGH")
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(directory), env)
        cmd = command(args.binary, directory, args.actor, args.tip, args.compare, args.as_of,
                      args.incident)
        sys.exit(subprocess.call(cmd, env=env))
