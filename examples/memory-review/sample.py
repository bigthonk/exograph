"""Create the made-up print shop of fixture/ in a new directory, at one revision of its code."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from memory_review import BINARY, client

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture"
REPO = "example.test/copperplate/shop"
REVISIONS = {
    "pinned": "097a2112b055717843e1b4fec6d1eaafee91bca9",
    "busy": "84ea6507fa044bf2327b4ef85014af2328619ba1",
    "unrelated": "ee64de79bf440fab03f4f3dd8f194b2f862e59db",
    "reworded": "2c3ed84a98ea0b6dd71df22f633ee037d79bae3b",
}


def isolate_git(home):
    """Keeps the reader's Git settings and repository selection out of the sample."""
    for name in list(os.environ):
        if name.startswith("GIT_"):
            del os.environ[name]
    os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")


class Shop:
    """A copy of the notes, with a mirror that already holds all four commits."""

    def __init__(self, binary, path, revision="busy"):
        self.binary, self.path = str(binary), Path(path)
        shutil.copytree(FIXTURE / "root", self.path)
        self.mirror = self.path / "mirrors" / (REPO + ".git")
        self.mirror.mkdir(parents=True)
        self.git("init", "-q", "--bare", "-b", "main", "--object-format=sha1")
        with open(FIXTURE / "history.fi", "rb") as history:
            self.git("fast-import", "--quiet", "--done", stdin=history)
        self.move_to(revision)

    def git(self, *args, **more):
        subprocess.run(["git", "-C", self.mirror, *args], check=True, **more)

    def move_to(self, revision):
        """Puts the branch where a fetch would leave it, and indexes that."""
        self.git("update-ref", "refs/heads/main", REVISIONS[revision])
        self.index()

    def index(self):
        subprocess.run([self.binary, "sync", "--root", self.path, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)

    def call(self, person):
        return client(self.binary, str(self.path), ["--as", "person:" + person])

    def append(self, person, note, **observation):
        """A person writes one line. The review itself never does."""
        call = self.call(person)
        checksum = call("read", vault="org", note=note)["loc"]["checksum"]
        written = call("note_append", vault="org", note=note, expected_checksum=checksum,
                       observations=[{"provenance": "stated", "sources": [{"title": "Planning"}], **observation}])
        self.index()
        return written["written"][0]["line_id"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="a directory that does not exist yet")
    parser.add_argument("--binary", type=Path, default=BINARY)
    parser.add_argument("--revision", choices=REVISIONS, default="busy")
    args = parser.parse_args()
    if args.root.exists():
        parser.error("choose a new directory")
    with tempfile.TemporaryDirectory() as home:
        isolate_git(home)
        Shop(args.binary.resolve(), args.root.resolve(), args.revision)
