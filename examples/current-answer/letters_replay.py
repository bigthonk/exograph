#!/usr/bin/env python3
"""Checks on a real server that no spelling of a letter hides a line from the client.

    python3 examples/current-answer/letters_replay.py --binary target/release/exograph

The server's comparison takes more letters for one than its word index does, and which ones
depends on the build. This writes a note for each spelling of every letter that has more than
one, and asks for each. Letters are asked about together, in words, where a letter that is
missed cannot be made up for by another one in the word.
"""

import argparse
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

from current_answer import Reader, kept_apart, spellings
from fixture_root import FIXTURE, fixture_root
from tool_client import Session

TOGETHER = 12


def words():
    """Lists of the spellings of one word: every letter of it in its first spelling, in its second, ..."""
    alone, batches = [], {}
    for same in spellings().values():
        if len(same) == 2 and all(unicodedata.category(c).startswith("L") for c in same):
            batches.setdefault(tuple(len(kept_apart(c)) for c in same), []).append(same)
        elif len(same) > 1:
            alone += [same, ["q%sq" % c for c in same]]
    for letters in batches.values():
        for at in range(0, len(letters), TOGETHER):
            alone.append(["".join(word) for word in zip(*letters[at:at + TOGETHER])])
    return alone


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    binary, asked = str(Path(parser.parse_args().binary).resolve()), 0
    with tempfile.TemporaryDirectory() as directory:
        shutil.copy(Path(FIXTURE, "exograph.toml"), directory)
        for n, spelled in enumerate(words()):
            place = Path(directory, "vaults", "org", str(n))
            place.mkdir(parents=True)
            for at, word in enumerate(spelled):
                (place / ("%d.md" % at)).write_text("# T\n- [fact] %s #stated (2026-12-01)\n" % word, encoding="utf-8")
        with fixture_root(binary, directory) as root, Session(binary, root, ["--as", "person:alice"]) as live:
            for n, spelled in enumerate(words()):
                for word in spelled:
                    found = {hit["loc"]["note"] for hit in Reader(live).find(word, {"path": str(n)}) if "matched" not in hit}
                    missed = [spelled[at] for at in range(len(spelled)) if "%d/%d.md" % (n, at) not in found]
                    if missed:
                        sys.exit("letters_replay: %s does not find %s" % (ascii(word), ascii(missed)))
                    asked += 1
    print("%d words found in every spelling" % asked)


if __name__ == "__main__":
    main()
