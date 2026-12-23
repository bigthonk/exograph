"""Create a new offline project from the seven commits in demo/decision."""

import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
BINARY = PROJECT / "rattle/rust/target/debug/exograph"

sys.path.insert(0, str(PROJECT / "demo/decision"))
from run import EXPECTED, Root

REVISIONS = {row["name"]: row for row in EXPECTED["revisions"]}


def seed(binary, path, revision):
    root = Root(binary, path)
    shutil.copyfile(HERE / "delivery.md", path / "vaults/org/delivery.md")
    root.move_to(REVISIONS[revision])
    return root


def isolate_git(home):
    # Keep the reader's Git settings and repository selection out of fast-import.
    for name in list(os.environ):
        if name.startswith("GIT_"):
            del os.environ[name]
    os.environ.update(HOME=home, XDG_CONFIG_HOME=home, GIT_CONFIG_NOSYSTEM="1")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="a directory that does not exist yet")
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--revision", choices=REVISIONS, default="doubled")
    args = parser.parse_args()
    if args.root.exists():
        parser.error("choose a new directory")
    with tempfile.TemporaryDirectory() as home:
        isolate_git(home)
        seed(args.binary.resolve(), args.root.resolve(), args.revision)
