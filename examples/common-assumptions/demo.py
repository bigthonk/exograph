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
    for name in ("runs.md", "reports.md", "bridge.md", "positions.md", "publication.md"):
        vault = "person/alex" if name in ("bridge.md", "publication.md") else "org"
        folder = root / "vaults" / vault / "sources"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes((HERE / "eval" / name).read_bytes())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def command(binary, root, actor):
    return [sys.executable, "-B", HERE / "discover.py", "--binary", binary, "--root", root,
            "--as", actor, "--failed", "pay", "--failed", "garden", "--limit", "32",
            "--control", "pay-ok", "--control", "garden-ok",
            "--reports", "org", "sources/reports.md", "--runs", "org", "sources/runs.md",
            "--runs", "person/alex", "sources/bridge.md"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--budget", type=int, help="compare the sample replay predictions")
    mode.add_argument("--review-retest", action="store_true", help="review JSON from stdin")
    parser.add_argument("--publication", action="store_true",
                        help="include the competing claims and publication rule")
    parser.add_argument("--as", dest="actor", choices=["person:alex", "person:bob"],
                        default="person:alex")
    args = parser.parse_args()
    if args.publication and args.budget is None:
        parser.error("--publication requires --budget")
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.environ["PATH"]}
        seed(args.binary, Path(directory), env)
        cmd = command(args.binary, directory, args.actor)
        data = None
        if args.review_retest:
            cmd.append("--review-retest")
        if args.budget is not None:
            cmd.extend(["--budget", str(args.budget)])
            data = (HERE / "eval/replays.json").read_bytes()
        if args.publication:
            cmd.extend(["--propositions", "org", "sources/positions.md",
                        "--propositions", "person/alex", "sources/publication.md"])
        sys.exit(subprocess.run(cmd, env=env, input=data).returncode)
