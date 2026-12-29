"""Make a synthetic decision and show its provenance with why.py."""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

from why import connect

HERE = Path(__file__).resolve().parent

FIRST = "# Garden walk\n\nm1 Water the beds before nine.\n"
SECOND = "# Garden walk\n\nm1 Water the beds before eight.\n"
PRIVATE = "# Summer party\n\nBring water balloons.\n"
SOURCE = "sources/walk.md"


def seed(binary, root):
    """Read two versions in one session, cite one source, then replace the decision."""
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "garden"\n[people.alice]\n[people.bob]\n'
        '[agents.scout]\nowner = "person:alice"\n', encoding="utf-8")
    source = root / "vaults/org" / SOURCE
    private = root / "vaults/person/alice" / SOURCE
    for path, text in [(source, FIRST), (private, PRIVATE)]:
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode())
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)

    def call(tool, **args):
        ok, body, _ = session.call(tool, args)
        if not ok:
            raise RuntimeError(body)
        return body

    writer = ["--as", "agent:scout", "--for", "person:alice"]
    with connect(binary, root, writer) as session:
        call("read", vault="org", note=SOURCE)
        source.write_bytes(SECOND.encode())
        call("read", vault="org", note=SOURCE)
        call("read", vault="org", note=SOURCE)
        call("read", vault="person/alice", note=SOURCE)
        result = call("note_append", vault="org", note="watering.md", title="Watering",
                      observations=[{
                          "category": "decision", "text": "Water the beds before eight.",
                          "provenance": "inferred", "date": "2026-02-04",
                          "sources": [{"title": "Garden walk", "at": "m1"}]}])
        line_id = result["written"][0]["line_id"]
    with connect(binary, root, ["--as", "person:bob"]) as session:
        replacement = call("note_append", vault="org", note="schedule.md", title="Schedule",
                           observations=[{
                               "category": "supersedes", "date": "2026-02-05",
                               "text": f"Use drip irrigation. [[Watering#^{line_id}]]",
                               "provenance": "stated", "unsourced": "garden meeting"}])
    return line_id, replacement["written"][0]["line_id"]


def command(binary, root, caller, line_id):
    return [sys.executable, str(HERE / "why.py"), "--binary", binary, "--root", root,
            "--as", caller, "--vault", "org", "--note", "watering.md", "--line-id", line_id]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--as", dest="caller", default="person:alice",
                        choices=["person:alice", "person:bob"])
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--then-and-now", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        line_id, _ = seed(args.binary, root)
        cmd = command(args.binary, root, args.caller, line_id)
        if args.then_and_now:
            # A byte-for-byte copy outside sources/ leaves the citation target alone.
            (root / "vaults/org/archive.md").write_bytes(FIRST.encode())
            cmd.extend(["--then-and-now", "--revision", "archive.md"])
        sys.exit(subprocess.call(cmd + (["--markdown"] if args.markdown else [])))
