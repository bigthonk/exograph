"""Replay the quota hold and simultaneous refusal in a disposable home."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SOURCE = ("org", "sources/ops.md")


def sample():
    hold = dict(kind="blocked", cause="quota", component="runner", start=10,
                origin="meter-7", decision="build", text="Request refused")
    polls = [dict(hold, at=tick) for tick in range(10, 30)]
    workers = [dict(hold, at=30, decision=action, text=f"{worker} cites meter-7")
               for worker, action in [("reed", "build"), ("ivy", "test"), ("wren", "scan")]]
    refusal = dict(hold, at=15, cause="policy", origin="denial-4", decision="publish")
    return polls + workers + [refusal]


def write(root, source, rows):
    vault, note = source
    path = root / "vaults" / vault / note
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Incident evidence\n\n" + "".join(json.dumps(r) + "\n" for r in rows))
    return path


def seed(home):
    root = Path(home) / "root"
    root.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "orchard"\n[people.alex]\n[people.bob]\n'
        '[agents.scout]\nowner = "person:alex"\n')
    write(root, SOURCE, sample())
    return root, dict(HOME=home, XDG_CONFIG_HOME=home, PATH=os.environ["PATH"])


def sync(binary, root, env):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   env=env, stdout=subprocess.DEVNULL, timeout=30)


def command(binary, root, *sources, actor="person:alex"):
    return [sys.executable, "-B", HERE / "incidents.py", "--root", root,
            "--binary", binary, "--as", actor,
            *(arg for pair in sources for arg in ("--source", *pair))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        root, env = seed(home)
        sync(args.binary, root, env)
        sys.exit(subprocess.run(command(args.binary, root, SOURCE), env=env).returncode)
