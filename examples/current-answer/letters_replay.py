#!/usr/bin/env python3
"""Checks on a real server that no spelling of a letter hides a line from the client.

    python3 examples/current-answer/letters_replay.py --binary target/release/exograph

The server's comparison takes more letters for one than its word index does, and which ones
depends on the build. First the client's groups of such letters are checked against the
server's comparison. Two letters of different groups differ in a bit of their group's number,
so for each bit the letters that have it are sought, whatever the case, among those that do
not: none may be found. And no letter may be left that is not one with the first of its group.
Then words of several letters are asked for in every spelling.
"""

import argparse
import itertools
import re
import shutil
import sys
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from current_answer import Reader, fold, kept_apart, spellings
from fixture_root import FIXTURE, fixture_root
from tool_client import Session

TOGETHER, DAY, SESSIONS = 12, "2026-12-10", 4
CASELESS = ((0x2e80, 0xa4d0), (0xac00, 0xfb00), (0x12000, 0x16e00), (0x17000, 0x1d400))   # Chinese, Hangul and such


def letters():
    """Every character that could have case, those too new for this Python included."""
    return [c for c in map(chr, range(0x21, 0x20000))
            if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
            and not any(first <= ord(c) < end for first, end in CASELESS)]


def parts(items, size):
    return [items[at:at + size] for at in range(0, len(items), size)]


def halves():
    """For each bit, a name, the letters whose group has it (or has not), and the others."""
    known = [(c, ord(fold(c))) for c in letters()]
    for bit in range(17):
        for has in (0, 1):
            yield "bit%d-%d" % (bit, has), *([c for c, group in known if (group >> bit & 1) == want] for want in (has, 1 - has))


def groups():
    return parts([same for same in spellings().values() if len(same) > 1], 300)


def words():
    """Lists of words that are one to the server: a word in every spelling, and with just one
    letter of another. Where a letter has more than two spellings each pair is a list, for one
    spelling must not make up for another that is missed."""
    out, batches = [], {}
    for same in spellings().values():
        if len(same) == 2 and all(unicodedata.category(c).startswith("L") for c in same):
            batches.setdefault(tuple(len(kept_apart(c)) for c in same), []).append(same)
        elif len(same) > 1:
            for pair in itertools.combinations(same, 2):
                out += [pair, ["q%sq" % c for c in pair]]
    for pairs in batches.values():
        for some in parts(pairs, TOGETHER):
            one, other = map("".join, zip(*some))
            out.append([one, other] + [one[:n] + other[n] + one[n + 1:] for n in range(len(one)) if len(one) > 1])
    return list(enumerate(out))


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def fill(notes):
    """In a source every line is searched, and in another note only the observations are."""
    for name, _, others in halves():
        write(notes / "sources" / (name + ".md"), map("".join, parts(others, 50)))
    for n, some in enumerate(groups()):
        write(notes / "sources" / ("group%d.md" % n), [c for same in some for c in same])
    for n, same in words():
        for at, word in enumerate(same):
            write(notes / "words" / str(n) / ("%d.md" % at), ["# T", "- [fact] %s #stated (2026-12-01)" % word])


def check_groups(live):
    def lines(some, name, but=""):
        """The lines of a source with one of these letters, whatever the case, or with any `but` them."""
        query = "[%s%s]" % (but, "".join(re.escape(c) if c.isascii() else c for c in some))
        ok, body = live.call("search", {"query": query, "mode": "regex", "case_sensitive": False,
                                        "scope": ["notes"], "path": "sources/%s.md" % name, "verbosity": "detailed"})
        if not ok or any(body.get(short) for short in ("cut", "partial", "unindexed")):
            sys.exit("letters_replay: %s" % body)
        return ["".join(hit["text"]) for hit in body["hits"] if "lines" in hit["loc"]]

    def none(found, problem):
        if found:
            sys.exit("letters_replay: %s: %s" % (problem, ascii(found)[:300]))
    for name, asked, others in halves():
        none([c for c in (others[0], others[-1]) if not lines(c, name)], "not searched in " + name)
        for some in parts([c for c in asked if unicodedata.category(c) != "Cn"], 1000):   # the client refuses the others
            none(lines(some, name), "one to the server and not to the client")
    for n, some in enumerate(groups()):
        name, firsts = "group%d" % n, [same[0] for same in some]
        none([c for c in (some[0][0], some[-1][-1]) if not lines(c, name)], "not searched in " + name)
        none(lines(firsts, name, "^"), "one to the client and not to the server")


def check_words(live, some):
    asked = 0
    for n, same in some:
        for word in same:
            for hits in Reader(live).find(word, {"path": "words/%d" % n}, DAY):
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
        fill(Path(directory, "vaults", "org"))
        with fixture_root(binary, directory) as root:
            def ask(check, *some):
                with Session(binary, root, ["--as", "person:alice"]) as live:
                    return check(live, *some)
            with ThreadPoolExecutor(SESSIONS + 1) as pool:
                same = pool.submit(ask, check_groups)
                asked = [pool.submit(ask, check_words, words()[n::SESSIONS]) for n in range(SESSIONS)]
                same.result()
                print("%d words found in every spelling" % sum(part.result() for part in asked))


if __name__ == "__main__":
    main()
