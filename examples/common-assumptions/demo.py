"""Try the synthetic payroll and watering investigations in a disposable home."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def seed(binary, root, env):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "orchard"\n[people.alex]\n[people.bob]\n')
    for name in ("runs.md", "reports.md", "bridge.md"):
        vault = "person/alex" if name == "bridge.md" else "org"
        folder = root / "vaults" / vault / "sources"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes((HERE / "eval" / name).read_bytes())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   env=env, stdout=subprocess.DEVNULL)


def command(binary, root, actor):
    return [sys.executable, "-B", HERE / "discover.py", "--binary", binary, "--root", root,
            "--as", actor, "--failed", "pay", "--failed", "garden", "--limit", "32",
            "--control", "pay-ok", "--control", "garden-ok",
            "--reports", "org", "sources/reports.md", "--runs", "org", "sources/runs.md",
            "--runs", "person/alex", "sources/bridge.md"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--budget", type=int, help="compare the sample replay predictions")
    parser.add_argument("--as", dest="actor", choices=["person:alex", "person:bob"],
                        default="person:alex")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(directory), env)
        cmd = command(args.binary, directory, args.actor)
        data = None
        if args.budget is not None:
            cmd.extend(["--budget", str(args.budget)])
            data = (HERE / "eval/replays.json").read_bytes()
        sys.exit(subprocess.run(cmd, env=env, input=data).returncode)
