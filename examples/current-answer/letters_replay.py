#!/usr/bin/env python3
"""Checks on a real server that no spelling of a letter hides a line from the client.

    python3 examples/current-answer/letters_replay.py --binary target/release/exograph

The server's comparison takes more letters for one than its word index does, and which ones
depends on the build. First the client's groups of such letters are checked against the
server's comparison, and its expressions for a letter against the groups. Two letters of different groups differ in a bit of their group's number,
so for each bit the letters that have it are sought, whatever the case, among those that do
not: none may be found. And no letter may be left that is not one with the first of its group.
Then words of several letters are asked for in every spelling, and where the index does not find
one spelling for another, also in a note that has only that one.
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

from current_answer import Reader, any_spelling, current_answer, fold, kept_apart, uncased
from fixture_root import FIXTURE, fixture_root
from tool_client import Session

TOGETHER, DAY, SESSIONS = 12, "2026-12-10", 4
OTHER = "\u2603"   # in no group
AROUND = ("q%sq", "Q%sQ")   # a letter between two others, in both cases: a search for it must not go by theirs
# Signs, marks of several scripts, and the letters that were marks: as the Rust build has them
LETTERS_BUT_IN_THE_INDEX = "\U0001f130\U0001f150\U0001f170\u0345\u05b0\u064b\u0903\u093e\u0e4d\u102b" + "".join(
    map(chr, [*range(0x19b0, 0x19c1), 0x19c8, 0x19c9, 0x1cf2, 0x1cf3]))
NOT_IN_THE_INDEX = [*LETTERS_BUT_IN_THE_INDEX, "\u19b0\u19b1", "\u19b0\u19b0", "\u19c8\u1cf2\u19c8", LETTERS_BUT_IN_THE_INDEX]
CASELESS = ((0x2e80, 0xa4d0), (0xac00, 0xfb00), (0x12000, 0x16e00), (0x17000, 0x1d400))   # Chinese, Hangul and such

NEW_CASE = ((0x19b, 0x19b), (0x264, 0x264), (0x1c89, 0x1c8a), (0xa7cb, 0xa7cf), (0xa7d2, 0xa7d5), (0xa7da, 0xa7dc),
            (0x10d50, 0x10d85), (0x16ea0, 0x16ed3))


def letters():
    """Every character that could have case, those too new for this Python included."""
    return [c for c in map(chr, range(0x21, 0x20000))
            if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co")
            and not any(first <= ord(c) < end for first, end in CASELESS)]


def refused(c):
    """Whether the client may refuse a question for this letter: this Python does not know it, or it got
    another case in Unicode 16 or 17. The list is not the client's, for that is to be checked."""
    return unicodedata.category(c) == "Cn" or any(first <= ord(c) <= last for first, last in NEW_CASE)


def parts(items, size):
    return [items[at:at + size] for at in range(0, len(items), size)]


def halves():
    """For each bit, a name, the letters whose group has it (or has not), and the others."""
    known = [(c, ord(fold(c))) for c in letters()]
    for bit in range(17):
        for has in (0, 1):
            yield "bit%d-%d" % (bit, has), *([c for c, group in known if (group >> bit & 1) == want] for want in (has, 1 - has))


def folded():
    """The letters that the client takes for one, worked out here from every letter, for the client's
    own list is to be checked."""
    out = {}
    for c in letters():
        out.setdefault(fold(c), []).append(c)
    return list(out.values())


def spelled():
    """Those of them that are more than one, where the client takes a question with any."""
    return [same for same in folded() if len(same) > 1 and not all(map(refused, same))]


def groups():
    return parts(spelled(), 300)


def words():
    """Lists of words that are one to the server. Where the client searches beyond the index, that
    must not be for another letter or a third spelling, so there each pair of spellings is a list
    by itself. The other pairs are put together, for a word is in the index only as a whole: a
    word in both spellings, and with just one letter of the other."""
    out, together = [], []
    for same in spelled():
        same = [c for c in same if not refused(c)]
        out += [[word] for c in same if not c.isalpha() for word in (c, "q%sq" % c)]   # a sign, with no other to find
        for pair in itertools.combinations(same, 2):
            if any(map(kept_apart, same)):
                out += [pair, [around % c for around in AROUND for c in pair]]
            else:
                together.append(pair)
    out += [[word] for word in NOT_IN_THE_INDEX]
    for some in parts(together, TOGETHER):
        one, other = map("".join, zip(*some))
        same = [one, other] + [one[:n] + other[n] + one[n + 1:] for n in range(len(one)) if len(one) > 1]
        out += [same, [one + "s"] + [word + "\u017f" for word in same]]   # and where that is searched for beyond the index
    return list(enumerate(out))


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def rows(word):
    """A line that holds, one that is over, and the first again with other space before it."""
    return ["- [fact] %s #stated (2026-12-01)" % word, "- [fact] %s, over @effective[2026-11-01,2026-11-02) #stated" % word,
            "  - [fact] %s #stated (2026-12-01)" % word]


def fill(notes):
    """In a source every line is searched, and in another note only the observations are."""
    for name, _, others in halves():
        write(notes / "sources" / (name + ".md"), map("".join, parts(others, 50)))
    for n, some in enumerate(groups()):
        write(notes / "sources" / ("group%d.md" % n), [c for same in some for c in same])
    for n, same in words():
        for at, word in enumerate(same):
            write(notes / "words" / str(n) / ("%d-%d.md" % (n, at)), rows(word))
        others = [rows(same[0][:at] + OTHER + same[0][at + 1:])[0] for at in range(len(same[0]))]
        write(notes / "words" / str(n) / ("%d-%d.md" % (n, len(same))),   # none may be found, but `s` is in `#stated`
              [row for row in others if fold(same[0]) not in fold(row)])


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
    none([c for c in letters() if uncased(c) != refused(c)], "refused by the client, or not, against the list")
    group = {c: same for same in folded() for c in same if len(same) > 1}
    for c in map(chr, range(0x21, sys.maxunicode + 1)):   # what the client asks for is the letter in its spellings alone
        asked, same = any_spelling(c)[0], group.get(c)
        if set(asked[1:-1]) != set(same) or asked[::len(asked) - 1] != "[]" if same else asked != re.escape(c):
            none([c], "the expression has more spellings, or fewer: " + ascii(asked))
    if len(spelled()) < 1300:   # 1,427 with Unicode 15, and fewer before
        sys.exit("letters_replay: only %d groups of letters" % len(spelled()))
    for name, asked, others in halves():
        none([c for c in (others[0], others[-1]) if not lines(c, name)], "not searched in " + name)
        for some in parts([c for c in asked if not refused(c)], 1000):   # the client refuses the others
            none(lines(some, name), "one to the server and not to the client")
    for n, some in enumerate(groups()):
        name, firsts = "group%d" % n, [same[0] for same in some]
        none([c for c in (some[0][0], some[-1][-1]) if not lines(c, name)], "not searched in " + name)
        none(lines(firsts, name, "^"), "one to the client and not to the server")


class Asked(Reader):
    """Notes what find() was asked for, and each search that it sent to the server."""

    def __init__(self, client):
        super().__init__(client)
        self.words, self.sent = [], []

    def find(self, query, *more):
        self.words.append(query)
        return super().find(query, *more)

    def ask(self, tool, args):
        self.sent.append(args)
        return super().ask(tool, args)


def by_index(live, word, where):
    """The notes in which a search of the index finds the word. The server is asked without the client."""
    found, args = set(), {"query": word, "scope": ["notes"], "path": where}
    while True:
        ok, body = live.call("search", args)
        if not ok or any(body.get(short) for short in ("cut", "partial", "unindexed")):
            sys.exit("letters_replay: %s" % body)
        found.update(hit["loc"]["note"] for hit in body["hits"] if "lines" in hit["loc"] and "matched" not in hit)
        if not body["more"]:
            return found
        args = {**args, "cursor": body["cursor"]}


def find(live, word, where, files):
    """Asks the client for a word in the notes `where`, which are `files`, each with the word that it
    holds. Checks what the server was sent for it, and that every row is found. Returns the word that
    Reader.find() got, for the caller to compare with the one it meant."""
    reader = Asked(live)
    ever, that_day = reader.find(word, {"path": where}, DAY)
    (got,), last = reader.words, reader.sent[-2:]
    # A search of the index is for the word as it is, and one of every note for an expression that the word fits.
    if [args.get("as_of") for args in last] != [None, DAY] or not all(
            re.fullmatch(args["query"], got) if args.get("mode") == "regex" else args["query"] == got for args in last):
        sys.exit("letters_replay: %s: sent %s" % (ascii(got), ascii(last)))
    for hits, ats in ((ever, [1, 2, 3]), (that_day, [1, 3])):   # one of them is over by then
        found = sorted((hit["loc"]["note"], *hit["loc"]["lines"], *hit["text"], *re.findall(r"\] (.*?)(?:, over| #stated)", *hit["text"]))
                       for hit in hits if "matched" not in hit)
        want = sorted((note, row, row, rows(other)[row - 1], other) for note, other in files for row in ats)
        if found != want or reader.full or not all(reader.matches(hit, [got]) for hit in hits):
            sys.exit("letters_replay: %s in %s: found %s" % (ascii(got), where, ascii(found)))
    return got


def check_words(live, some):
    """The words asked for, the pairs of letters of which one was asked for and the other found, and
    for each question about a single note the word asked for with the word written there."""
    asked, pairs, alone = [], set(), []
    for n, same in some:
        files = [("words/%d/%d-%d.md" % (n, n, at), other) for at, other in enumerate(same)]
        for word in same:
            # Where the index does not find another spelling for this one, the client has to look beyond
            # it, also if no note has the spelling asked for. So the word is asked for in the whole
            # directory, and then in the note of each such spelling by itself: in the directory, a probe
            # for the wrong letters still finds the word.
            direct = by_index(live, word, "words/%d" % n)
            lone = [(note, [(note, other)]) for note, other in files if other != word and note not in direct]
            for where, held in [("words/%d" % n, files), *lone]:
                got = find(live, word, where, held)
                if got != word:   # then nothing is known of the word that was meant
                    sys.exit("letters_replay: %s was meant, and find() got %s" % (ascii(word), ascii(got)))
            alone += [(word, other) for _, [(_, other)] in lone]
            asked.append(word)
            pairs.update(pair for other in same for pair in zip(word, other))
    return asked, pairs, alone


def check_answers(live):
    """For some groups of letters, the state and every line of the answer: all with any of them are
    in dispute, and all that are over are listed so."""
    for letter in "\u00b5\u017f\u03c2\u10d0\u13a0":
        same = {around % c for around in AROUND for c in next(same for same in spelled() if letter in same)}
        found = [("words/%d/%d-%d.md" % (n, n, at), word) for n, some in words() for at, word in enumerate(some) if word in same]
        want = {name: sorted((note, at, rows(word)[at - 1]) for note, word in found)
                for name, at in (("current", 1), ("previous", 2))}
        want["current"] = sorted(want["current"] + [(note, 3, rows(word)[2]) for note, word in found])
        for word in sorted(same):
            answer = current_answer(live, word, DAY, waits=(), settle=0)
            shown = {name: sorted((x["note"], at["line"], at["quote"]) for x in answer[name] for at in [x, *x["copies"]])
                     for name in ("current", "previous", "upcoming", "unconfirmed", "undated") if answer[name]}
            if answer["state"] != "disputed" or shown != want:
                sys.exit("letters_replay: %s: %.300s" % (ascii(word), answer))
    return 0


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
            with ThreadPoolExecutor(SESSIONS + 2) as pool:
                checks = [pool.submit(ask, check) for check in (check_groups, check_answers)]
                asked = [pool.submit(ask, check_words, words()[n::SESSIONS]) for n in range(SESSIONS)]
                for check in checks:
                    check.result()
                asked, pairs, alone = zip(*(part.result() for part in asked))
                asked = sum(asked, [])
                pairs = set().union(*pairs)
                missing = [pair for same in spelled() for pair in itertools.permutations(
                    [c for c in same if not refused(c)], 2) if pair not in pairs]
                missing += [word for word in NOT_IN_THE_INDEX if word not in asked]
                if missing:
                    sys.exit("letters_replay: not asked for: %.300s" % ascii(missing))
                others = sum(got != written for part in alone for got, written in part)   # counted from what was asked and found
                if not others:
                    sys.exit("letters_replay: no word was asked for where only another spelling is written")
                print("%d words found in every spelling, %d times where only one that the index does not find is written" % (len(asked), others))


if __name__ == "__main__":
    main()
