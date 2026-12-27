"""Replay a relay investigation on a disposable, offline Exograph root."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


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


def command(binary, root, actor, tip):
    note = "sources/choices.md" if tip == "shutdown" else "sources/reports.md"
    return [sys.executable, "-B", HERE / "audit.py", "--binary", binary, "--root", root,
            "--as", actor, "--tip", "org", note, tip,
            "--claims", "org", "sources/reports.md", "--claims", "person/alex", "sources/bridge.md",
            "--decisions", "org", "sources/choices.md", "--runs", "org", "sources/runs.md"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", choices=["person:alex", "person:bob"],
                        default="person:alex")
    parser.add_argument("--tip", default="bulletin")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(directory), env)
        sys.exit(subprocess.call(command(args.binary, directory, args.actor, args.tip), env=env))
