#!/usr/bin/env python3
"""Records what a real server answers on the fixture, or checks that it still does.

    python3 examples/context-export/record.py --binary target/release/exograph          # writes responses.json and sample/tern.md
    python3 examples/context-export/record.py --binary target/release/exograph --check  # compares with them

The fixture is hand-dated notes and the sample names its own days, so neither file holds
anything of the day or the machine.
"""

import argparse
import os
import sys
import tempfile

import context_export as ce
from fixture_root import fixture_root
from tool_client import Recorder, Session

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "sample", "tern.md")
WHO = "person:mira"
DAY = "2026-12-01"                 # the day the sample asks about, and the day it says it was copied
SMALL_PAGE = 5                     # lines per read, to record a note that comes in parts


def exercise(client):
    """Every call the offline tests replay. Returns the sample."""
    sample = ce.export(client, "Tern", DAY, DAY)
    by_path = ce.read_note(client, "projects/tern.md")
    in_parts = ce.read_note(client, "Tern", page=SMALL_PAGE)
    if [(x.checksum, [line.obs for line in x.lines]) for x in (by_path, in_parts)] != [
            (sample.note.checksum, [line.obs for line in sample.note.lines])] * 2:
        sys.exit("record: the note read by path, or in parts, is not the note read by title")
    ce.read_note(client, "projects/gannet.md")
    for note, vault in (("projects/petrel.md", None), ("Tern", "org")):
        try:
            ce.read_note(client, note, vault)
        except ce.ExportError:
            continue
        sys.exit("record: %s in %s should not be there" % (note, vault))
    return sample


def record(binary, responses, sample):
    with fixture_root(binary) as root:
        with Session(binary, root, ["--as", WHO]) as session:
            client = Recorder(session)
            made = exercise(client)
            client.save(responses)
    with open(sample, "w", encoding="utf-8", newline="") as f:
        f.write(made.text)
    return len(client.responses)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.check:
        os.makedirs(os.path.dirname(SAMPLE), exist_ok=True)
        print("recorded %d responses" % record(args.binary, ce.RESPONSES, SAMPLE))
        return
    with tempfile.TemporaryDirectory() as directory:
        fresh = [os.path.join(directory, name) for name in ("responses.json", "tern.md")]
        count = record(args.binary, *fresh)
        for new, old in zip(fresh, (ce.RESPONSES, SAMPLE)):
            with open(new, encoding="utf-8", newline="") as a, open(old, encoding="utf-8", newline="") as b:
                if a.read() != b.read():
                    sys.exit("record: what this server gives differs from %s; if that is meant, "
                             "record again and review the diff" % os.path.relpath(old, HERE))
    print("%d responses and the sample are the same as recorded" % count)


if __name__ == "__main__":
    main()
