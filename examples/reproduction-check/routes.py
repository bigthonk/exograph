"""Run the routing example with a temporary home and local server."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def seed(binary, root, env):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "routes"\n[people.alex]\n[people.bob]\n')
    public = root / "vaults/org/sources"
    private = root / "vaults/person/alex/sources"
    for folder in [public, private]:
        folder.mkdir(parents=True)
    lines = (HERE / "runs.md").read_bytes().splitlines(keepends=True)
    (public / "runs.md").write_bytes(b"".join(lines[:-1]))
    (private / "more.md").write_bytes(lines[0] + lines[-1])
    (public / "reports.md").write_bytes((HERE / "reports.md").read_bytes())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=env,
                   check=True, stdout=subprocess.DEVNULL)


def command(binary, root, actor):
    return [sys.executable, HERE / "check.py", "--binary", binary, "--root", root,
            "--as", actor, "--reports", "org", "sources/reports.md",
            "--runs", "org", "sources/runs.md", "--runs", "person/alex", "sources/more.md"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", choices=["person:alex", "person:bob"],
                        default="person:alex")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(directory), env)
        sys.exit(subprocess.call(command(args.binary, directory, args.actor), env=env))
