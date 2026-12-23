#!/usr/bin/env python3
"""Checks on a real server that no spelling of a letter hides a line from the client.

    python3 examples/current-answer/letters_replay.py --binary target/release/exograph

The server's comparison takes more letters for one than its word index does, and which ones
depends on the build. First the client's groups of such letters are checked against the
server's comparison: any two letters of different groups differ in a bit of their group's
number, so for each bit the letters that have it are sought among those that do not, whatever
the case. Then words of several letters are asked for in every spelling.
"""

import argparse
import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

from current_answer import Reader, fold, kept_apart, spellings
from fixture_root import FIXTURE, fixture_root
from tool_client import Session

TOGETHER, DAY = 12, "2026-12-10"
CASELESS = ((0x2e80, 0xa4d0), (0xac00, 0xfb00), (0x12000, 0x16e00), (0x17000, 0x1d400))   # Chinese, Hangul and such


def letters():
    """Every character that could have case, those too new for this Python included."""
    return [c for c in map(chr, range(0x21, 0x20000))
            if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
            and not any(first <= ord(c) < end for first, end in CASELESS)]


def words():
    """Lists of words that are one to the server, and how many of each list to ask for: a word
    in every spelling, and words with just one letter of another."""
    out, batches = [], {}
    for same in spellings().values():
        if len(same) == 2 and all(unicodedata.category(c).startswith("L") for c in same):
            batches.setdefault(tuple(len(kept_apart(c)) for c in same), []).append(same)
        elif len(same) > 1:
            out += [(same, len(same)), (["q%sq" % c for c in same], len(same))]
    for pairs in batches.values():
        for at in range(0, len(pairs), TOGETHER):
            one, other = map("".join, zip(*pairs[at:at + TOGETHER]))
            out.append(([one, other] + [one[:n] + other[n] + one[n + 1:] for n in range(len(one)) if len(one) > 1], 2))
    return out


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def halves():
    """For each bit, a name, the letters whose group has it (or has not), and the others."""
    for bit in range(17):
        parts = [], []
        for c in letters():
            parts[ord(fold(c)) >> bit & 1].append(c)
        yield "bit%d" % bit, *parts
        yield "not%d" % bit, *parts[::-1]


def check_groups(live):
    for name, asked, _ in halves():
        known = [c for c in asked if unicodedata.category(c) != "Cn"]   # the client refuses the others
        for at in range(0, len(known), 1000):
            query = "[%s]" % "".join(re.escape(c) if c.isascii() else c for c in known[at:at + 1000])
            ok, body = live.call("search", {"query": query, "mode": "regex", "case_sensitive": False,
                                            "scope": ["notes"], "path": name + ".md"})
            found = [hit["text"] for hit in body["hits"] if "lines" in hit["loc"]] if ok else body
            if found:
                sys.exit("letters_replay: the server takes some of %s for others: %s" % (name, ascii(found)[:300]))


def check_words(live):
    asked = 0
    for n, (same, ask) in enumerate(words()):
        for word in same[:ask]:
            hits, _ = Reader(live).find(word, {"path": "words/%d" % n}, DAY)
            found = {hit["loc"]["note"] for hit in hits if "matched" not in hit}
            missed = [other for at, other in enumerate(same) if "words/%d/%d.md" % (n, at) not in found]
            if missed:
                sys.exit("letters_replay: %s does not find %s" % (ascii(word), ascii(missed)))
            asked += 1
    return asked


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    binary = str(Path(parser.parse_args().binary).resolve())
    with tempfile.TemporaryDirectory() as directory:
        shutil.copy(Path(FIXTURE, "exograph.toml"), directory)
        notes = Path(directory, "vaults", "org")
        for name, _, others in halves():
            write(notes / (name + ".md"), "".join("".join(others[at:at + 50]) + "\n" for at in range(0, len(others), 50)))
        for n, (same, _) in enumerate(words()):
            for at, word in enumerate(same):
                write(notes / "words" / str(n) / ("%d.md" % at), "# T\n- [fact] %s #stated (2026-12-01)\n" % word)
        with fixture_root(binary, directory) as root, Session(binary, root, ["--as", "person:alice"]) as live:
            check_groups(live)
            print("%d words found in every spelling" % check_words(live))


if __name__ == "__main__":
    main()
