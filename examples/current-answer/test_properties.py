#!/usr/bin/env python3
"""Random small vaults against a model of the server: what must hold in every one of them.

    python3 examples/current-answer/test_properties.py [vaults]

The model answers search, read and links as docs/CONTRACT.md 3.2 and 4.4 say. The seed is
fixed, so a run repeats.
"""

import copy
import hashlib
import itertools
import json
import random
import re
import sys
import time
import unicodedata
import unittest

import current_answer as ca
from question_words import bare
from fixture_root import WHITE, id_of

VAULTS = 1500
ON = "2026-12-10"
ANCHORS = ["code://github.com/acme/app/lib@abcdef0",   # which begins the other
           "code://github.com/acme/app/lib@abcdef0/@effective:2026.rs@abcdef1"]
POINTS = {"supersedes": "supersedes", "contradiction": "contradicts", "endorsed": "endorses"}


class Line:
    """A line of one of the two notes. A dated line may hold an earlier @effective token, which does not
    count, and text, a link and an anchor that only look like a later one."""

    def __init__(self, category, words, provenance, kind, start, end, targets, dated=True, stale=False, note="n.md"):
        self.note = note
        self.category, self.provenance, self.kind, self.dated = category, provenance, kind, dated or stale or bool(end)
        self.start, self.end, self.targets, self.words = start, end, targets, words
        span = "@effective[%s,%s) " % (start, end) if end else ""
        if stale:
            span = "@effective[2026-12-01,2026-12-02) " + (span or "@effective:%s " % start)
            span += "not @effective: this, @effective:20261207 or @effective:2026-13 "
            span += "[[Plan @effective:2026]] %s,[[Plan @effective:2026]] %s " % tuple(ANCHORS)
        points = "".join(" [[%s#^%s]]" % (t.note[0], t.id) for t in targets)
        self.text = "- [%s] %s%s%s #%s (by:%s %s)%s" % (
            category, span, words, points, provenance, kind, start, " (%s)" % start if dated else "")
        self.id = id_of(self.text)

    def __eq__(self, other):   # to the server, a line is its id and its note
        return self.key == other.key

    def __hash__(self):
        return hash(self.key)

    @property
    def key(self):   # two notes can hold the same line
        return "org:%s#^%s" % (self.note, self.id)


def with_text(line, text):
    line.text, line.id = text, id_of(text)
    return line


def pointing(line, name, at):
    """The line with a pointer more in its text: by this name, at the id of the line `at`."""
    mark = " #%s (by:" % line.provenance
    return with_text(line, line.text.replace(mark, " [[%s#^%s]]%s" % (name, at.id, mark)))


def holds(word, text):
    """Without case as Python's own expressions have it, which is one letter for one, as on the server.
    But there `ı` and `İ` are letters by themselves."""
    letters = {"i": "(?-i:[iI])", "I": "(?-i:[iI])", "\u0131": "(?-i:\u0131)", "\u0130": "(?-i:\u0130)"}
    return bool(re.search("".join(letters.get(c) or re.escape(c) for c in word), text, re.IGNORECASE))


def words_in(query):
    """Contract 3.1: white space and control characters separate words, and a note is searched for
    them without the punctuation of a sentence."""
    words = re.findall(r"[^\s\x00-\x1f\x7f-\x9f]+", query)
    return [word for word in map(bare, words) if word] or words


def for_index(word):
    """Whether the server asks the full-text index for `word`, which it does if that has a letter or a
    digit. Letters in a circle and many marks are letters to it, and none to the index. Which marks is
    not known here. All but the accents are taken for such, so the model asks the index for a mark that
    the server may not ask it for. It then takes fewer notes for ones to look in, never more, and finds
    fewer whole matches. Where it finds none and the server has one, it gives the partial matches, which
    the server then does not: `apple` with U+20DD is such a question, if another note has `apple` alone."""
    return any(c.isalnum() or unicodedata.category(c)[0] == "M" and not "\u0300" <= c <= "\u036f" for c in word) or bool(
        re.search("[\u0345\u24b6-\u24e9\U0001f130-\U0001f149\U0001f150-\U0001f169\U0001f170-\U0001f189]", word))


def indexed(word, text):
    """Whether the full-text index has `word`: its parts in a row, the last of them a start. This comes near
    to the tokenizer of the original, unicode61 of SQLite, and is not the same: it takes the accents of every
    script away, and that one those of some only."""
    def tokens(text):   # without accents, unlike the comparison that follows, and with an old idea of case and letters
        text = "".join(c.lower() if unicodedata.ucd_3_2_0.category(c) == unicodedata.category(c) else c for c in text)
        text = unicodedata.normalize("NFD", text)
        return re.findall(r"[^\W_\u19b0-\u19c0\u19c8\u19c9\u1cf2\u1cf3]+", re.sub("[\u0300-\u036f]", "", text))
    has, parts = tokens(text), tokens(word)
    return bool(parts) and any(has[at:at + len(parts) - 1] == parts[:-1] and has[at + len(parts) - 1].startswith(parts[-1])
                               for at in range(len(has) - len(parts) + 1))


class NoSuchLine(Exception):
    """The note has no line with this id, as the server has it indexed."""


class Model:
    """The tools over the notes of `titles`, n.md and m.md, in the vault org. `again` are lines that are
    written a second time, at the end of their note."""
    ending, titles = "\n", {"n.md": "n", "m.md": "m"}

    def __init__(self, lines, again=()):
        self.lines = list({line.key: line for line in lines}.values())
        self.notes = {note: [x for x in self.lines + list(again) if x.note == note] for note in sorted(self.titles)}
        self.checksums = {note: "sha256:" + hashlib.sha256("".join(self.rows(note)).encode()).hexdigest()
                          for note in self.notes}

    def head(self, note):
        """The heading that gives a title other than the file name."""
        return ["# " + self.titles[note]] if self.titles[note] != note.removesuffix(".md") else []

    def title(self, note):
        """As the note has it now, which is what the words of a question are compared with."""
        return self.titles[note]

    def rows(self, note):
        return [row + self.ending for row in self.head(note) + [line.text for line in self.notes[note]]]

    def body(self, note):
        """What the word index has of a note: all after its frontmatter (index_one() in src/vault/index.rs),
        which a note has if its first row is `---` and a later one is `---` or `...`. A search compares
        the words with every row, those too."""
        rows = self.rows(note)
        ends = [at for at, row in enumerate(rows) if at and row.rstrip(WHITE) in ("---", "...")]
        return "".join(rows[ends[0] + 1 if ends and rows[0].lstrip("\ufeff").rstrip(WHITE) == "---" else 0:])

    def places(self, line):
        return [at for at, row in enumerate(self.notes[line.note], 1 + len(self.head(line.note))) if row == line]

    def loc(self, line, at=None):
        at = at or self.places(line)[0]
        return {"vault": "org", "note": line.note, "checksum": self.checksums[line.note],
                "lines": [at, at], "line_id": line.id}

    def into(self, line, category):
        return [x for x in self.lines if x.category == category and line in x.targets]

    def valid(self, line, at):
        """The dates the server gives for the line, written in this row; none for one without a date of its own."""
        if not line.dated:
            return None
        closes = [x.start for x in self.into(line, "supersedes")]
        end = line.end or min(closes, default=None)
        return {"from": line.start, **({"to": end} if end else {})}

    @staticmethod
    def on(valid, day):
        return bool(valid) and valid["from"] <= day and ("to" not in valid or day < valid["to"])

    def call(self, tool, args):
        found = self.named(args["note"]) if "note" in args else [""]
        if len(found) != 1:
            return False, {"error": {"code": "ambiguous" if found else "not_found", "message": "", "candidates": [
                {"vault": "org", "note": note, "checksum": self.checksums[note]} for note in found]}}
        if tool == "read" and "lines" in args and not 1 <= args["lines"][0] <= min(args["lines"][1], len(self.rows(found[0]))):
            return False, {"error": {"code": "invalid_argument", "field": "lines", "message": "past its end, or not a span"}}
        try:
            return True, getattr(self, tool)(args)
        except NoSuchLine:
            return False, {"error": {"code": "not_found", "message": "no observation line with this id"}}

    def search(self, args):
        """Every line that holds a word, of the notes that hold them all; if there is none, the
        lines that hold at least half the words, as partial matches. The hits are in the order of the
        notes: the model does not rank them as the server does (contract 3.2)."""
        if len(args["query"].encode()) > 4096:
            raise AssertionError("a query longer than the server takes")
        if args.get("mode") == "regex":
            return self.matching(re.compile(args["query"]), args)
        words = list({word.lower(): word for word in words_in(args["query"])}.values())   # a word counts once
        hits, partial = [], []
        for note, rows in self.notes.items():
            title = self.title(note)
            everywhere = all(any(holds(word, row) for row in [title, *self.rows(note)]) for word in words)
            held_by_index = [any(indexed(word, column) for column in (self.titles[note], self.body(note)))
                             for word in words if for_index(word)]
            everywhere &= all(held_by_index)
            some = any(held_by_index) or not held_by_index   # of the note, as the server does it
            if args.get("path", note) != note:
                continue
            itself = {"loc": {"vault": "org", "note": note, "checksum": self.checksums[note]}}
            named = sum(holds(word, title) for word in words)
            if "as_of" not in args and everywhere and named == len(words):
                hits.append(itself)
            if "as_of" not in args and 2 * named >= len(words) and some:
                partial.append({**itself, "matched": named})
            for at, line in enumerate(rows, 1 + len(self.head(note))):
                valid, held = self.valid(line, at), sum(holds(word, line.text) for word in words)
                if "as_of" in args and not (self.on(valid, args["as_of"])):
                    continue
                hit = {"loc": self.loc(line, at), "text": [line.text], "line": self.observation(at, line),
                       "by": {"actor": line.kind, "kind": line.kind}, **self.replaced(line)}
                if held and everywhere:
                    hits.append(hit)
                if 2 * held >= len(words) and some:
                    partial.append({**hit, "matched": held})
        if not hits and partial:
            return {"hits": partial, "more": False, "vaults": ["org"], "match": "partial", "words": len(words)}
        return {"hits": hits, "more": False, "vaults": ["org"]}

    def matching(self, pattern, args):
        """Every line and title that the expression matches: no index is asked."""
        hits = []
        for note, rows in self.notes.items():
            if "path" not in args or args["path"] == note:
                if "as_of" not in args and pattern.search(self.title(note)):
                    hits.append({"loc": {"vault": "org", "note": note, "checksum": self.checksums[note]}})
                for at, line in enumerate(rows, 1 + len(self.head(note))):
                    valid = self.valid(line, at)
                    if pattern.search(line.text) and ("as_of" not in args or (
                            valid and self.on(valid, args["as_of"]))):
                        hits.append({"loc": self.loc(line, at), "text": [line.text], "line": self.observation(at, line),
                                     "by": {"actor": line.kind, "kind": line.kind}, **self.replaced(line)})
        return {"hits": hits, "more": False, "vaults": ["org"]}

    def named(self, name):
        """The note with this path, or with `.md` after it. If there is neither, the notes with this
        title, with case ignored if none has it, in the order of their paths. The server trims the name
        first, and takes none with a backslash for a path (Env::named() in src/vault/query.rs)."""
        name = name.strip(WHITE)
        return ([x for x in (name, name + ".md") if x in self.notes and "\\" not in x][:1]
                or [x for x, title in sorted(self.titles.items()) if title == name]
                or [x for x, title in sorted(self.titles.items()) if title.lower() == name.lower()])

    def read(self, args):
        """At most `max_lines` of the `lines` asked for."""
        note = self.named(args["note"])[0]
        rows, head = self.rows(note), len(self.head(note))
        first, last = args.get("lines") or [1, len(rows)]
        last = min(last, len(rows))
        cut = min(last, first + args.get("max_lines", 400) - 1)
        return {"loc": {"vault": "org", "note": note, "checksum": self.checksums[note],
                        **({"lines": [first, cut]} if rows else {})},   # an empty note has no lines to name
                "text": "".join(rows[first - 1:cut]), "truncated": cut < last,
                "superseded": [{"line": at, "by": by} for at, line in enumerate(self.notes[note], 1 + head)
                               for by in self.replaced(line).values() if first <= at <= cut],
                **({"next": [cut + 1, last]} if cut < last else {}),
                **({"lines": [self.observation(at, line) for at, line in enumerate(self.notes[note], 1 + head)
                              if first <= at <= cut]} if args.get("verbosity") == "detailed" else {})}

    def observation(self, at, line):
        points = POINTS.get(line.category)
        return {"loc": self.loc(line, at), "category": line.category, "provenance": line.provenance,
                "author": {"actor": line.kind, "kind": line.kind, "chain": [line.kind]},
                "written": line.start, "valid": self.valid(line, at), "sources": [],
                "write_id": "w%d" % at, "anchors": [
                    {"anchor": x, "drift": "none", "basis": "blob", "line": at} for x in ANCHORS if x in line.text],
                "pointers": [{"type": points, "target": t.note[0], "line_id": t.id, "resolved": True}
                             for t in line.targets], **self.replaced(line)}

    def replaced(self, line):
        by = [self.loc(x, at) for x in sorted(self.into(line, "supersedes"), key=lambda x: x.note) for at in self.places(x)]
        by.sort(key=lambda loc: (loc["note"], loc["lines"]))
        return {"superseded_by": by} if by else {}   # left out if there is none

    def links(self, args):
        line = next((x for x in self.lines if (x.note, x.id) == (self.named(args["note"])[0], args["line_id"])), None)
        if not line:
            raise NoSuchLine(args["line_id"])
        pairs = [(line, t) for t in line.targets] + [
            (x, line) for x in self.lines if line in x.targets]
        edges = [{"name": POINTS[a.category], "from": self.loc(a, at), "to": self.loc(b),
                  "by": {"actor": a.kind, "kind": a.kind}} for a, b in pairs for at in self.places(a)]
        edges = [e for at, e in enumerate(edges) if e not in edges[:at]]   # a pointer written twice is one link
        edges.sort(key=lambda e: [(e[end]["note"], e[end]["lines"]) for end in ("from", "to")])   # link_key() in src/vault/query.rs
        return {"more": False, "vaults": ["org"], "edges": edges}


def day(rng):
    return "2026-12-%02d" % rng.randrange(1, 20)


def random_line(rng, earlier, provenance=None):
    category = rng.choice(["fact", "fact", "reason", "supersedes", "supersedes", "contradiction", "endorsed"])
    if not earlier:
        category = "fact"
    targets = [] if category in ("fact", "reason") else rng.sample(earlier, min(len(earlier), rng.choice([1, 1, 2])))
    start = day(rng)
    dated = rng.random() < 0.9
    end = max(day(rng), start) if dated and rng.random() < 0.4 else None
    return Line(category, "%s %d" % (rng.choice(["apple", "pear"]), rng.randrange(10 ** 6)),
                provenance or rng.choice(["stated", "stated", "inferred", "hunch"]),
                rng.choice(["human", "ai"]), start, end if end != start else None, targets, dated,
                dated and rng.random() < 0.2, rng.choice(["m.md", "n.md"]))


def random_vault(rng):
    lines = []
    for _ in range(rng.randrange(1, 8)):
        lines.append(random_line(rng, lines))
        if rng.random() < 0.03:   # the other note holds the same line
            lines.append(copy.copy(lines[-1]))
            lines[-1].note = "m.md" if lines[-1].note == "n.md" else "n.md"
    return lines


def ask(lines, query="apple", again=()):
    return ca.current_answer(Model(lines, again), query, ON, waits=(), settle=0)


class Linked(Model):
    """The original server just after an edit, for the pointers `[[name#^id]]` of a line that replaces, objects
    or endorses. It has the names, the words and the links from its last look at the files (`before`), with the
    places and checksums of then, and the lines as they are now: with the `late` ones, without the `gone` ones,
    and under the titles that `now` has. By these lines it says whether a pointer is resolved
    (Resolver::candidates() in src/vault/index.rs). A line that replaces another is listed as long as it stands
    in its row of then, and ends that other line only while this does (Env::superseded() and obs_line() in
    src/vault/query.rs). The tests with it show what the
    client notices in the seconds until the next look, and not that it notices everything: README, Limits."""
    def __init__(self, lines, titles, now=None, late=(), gone=()):
        self.titles, self.now = titles, {}
        super().__init__([copy.copy(line) for line in lines])
        for line in self.lines:   # the links
            found = [self.meant(name, line_id) for name, line_id in self.pointers(line)]
            line.targets = list(dict.fromkeys(filter(None, found)))
        self.replacing = {}   # by the note and id that a pointer names, whether or not the note has the line
        for line in self.lines:
            for name, line_id in self.pointers(line) if line.category == "supersedes" else ():
                by = self.replacing.setdefault((self.note_meant(name, line_id), line_id), [])
                by += [(line.note, at, line.id) for at in self.places(line) if (line.note, at, line.id) not in by]
        self.before = Linked(lines, titles) if now or late or gone else super()
        self.replacing = self.before.replacing if now or late or gone else self.replacing
        self.now = now or {}
        for note, rows in self.notes.items():
            rows[:] = [line for line in rows if line not in gone] + [line for line in late if line.note == note]
            self.checksums[note] = "sha256:" + hashlib.sha256("".join(self.rows(note)).encode()).hexdigest()

    def title(self, note):
        return self.now.get(note, self.titles[note])

    def head(self, note):
        return ["# " + self.title(note)] if self.title(note) else []

    def body(self, note):
        return self.before.body(note)

    def links(self, args):
        return self.before.links(args)

    def replaced(self, line):
        by = [self.loc(x, at) for note, at, line_id in sorted(self.replacing.get((line.note, line.id), []))
              for x in self.notes[note] if x.id == line_id and at in self.places(x)]
        return {"superseded_by": [x for at, x in enumerate(by) if x not in by[:at]]} if by else {}

    def valid(self, line, at):
        valid = self.before.valid(line, at)
        if valid and not line.end and at not in self.before.places(line):   # this row held another line, or none
            valid.pop("to", None)
        return valid

    def note_meant(self, name, line_id):
        """Of the notes found in the first way that finds any, the first that has the line, else the first of
        all, or None. If the name finds none, what stands before a `#` in it is looked for."""
        name = name.strip(WHITE).removeprefix("./").removeprefix("/")
        before = name.split("#")[0].strip(WHITE) if "#" in name else ""
        for name in (name, before) if before else (name,):
            found = ([x for x in (name, name + ".md") if x in self.notes][:1] or [x for x in self.notes if self.titles[x] == name]
                     or [x for x in self.notes if x.rsplit("/", 1)[-1] == name + ".md"])
            if found:
                break
        return next((note for note in found for line in self.notes[note] if line.id == line_id), found[0] if found else None)

    def meant(self, name, line_id):
        note = self.note_meant(name, line_id)
        return next((line for line in self.notes.get(note, []) if line.id == line_id), None)

    @staticmethod
    def pointers(line):
        """The name and line id of each. What stands after a bar in it is not of the name, and a citation is
        none. What the model does not know is refused: a link that an anchor may overlap, a letter before
        `src:` that this Python may not know for one, and `[superseded]`."""
        if (re.search(r"\[\[[^\[\]]*://|://[^%s]*\[\[" % WHITE, line.text) or re.search(r"[^\x00-\x7f]src:\[\[", line.text)
                or line.category == "superseded"):
            raise AssertionError("not in the model: " + line.text)
        links = [x[1] for x in re.finditer(r"\[\[([^\[\]]+)\]\]", line.text) if not re.search(r"(?<!\w)src:$", line.text[:x.start()])]
        found = [re.fullmatch(r"(.*)#\^([0-9a-f]{12})", link.split("|")[0].strip(WHITE), re.DOTALL)
                 for link in links if line.category in POINTS]
        return [(x[1].strip(WHITE), x[2]) for x in found if x and x[1].strip(WHITE)]

    def observation(self, at, line):
        return {**super().observation(at, line), "pointers": [
            {"type": POINTS[line.category], "target": name, "line_id": line_id, "resolved": bool(self.meant(name, line_id))}
            for name, line_id in self.pointers(line)]}


class Truth:
    """What counts on the day, worked out from the whole vault, apart from the client."""

    def __init__(self, lines):
        self.lines = lines

    def pointing(self, line, category):
        return [x for x in self.lines if x.category == category and line in x.targets]

    def confirmed(self, line):
        return line.provenance == "stated" or any(
            x.provenance == "stated" and x.kind == "human" and self.holds(x)
            for x in self.pointing(line, "endorsed"))

    def replacements(self, line):
        """Those that took effect: started, and not replaced earlier by a confirmed line."""
        return [x for x in self.pointing(line, "supersedes") if x.start <= ON and not any(
            y.start < x.start and self.confirmed(y) for y in self.replacements(x))]

    def history(self, line):
        """A line and all that it goes back to by replacements."""
        older = line.targets if line.category == "supersedes" else []
        return [line] + [x for target in older for x in self.history(target)]

    def may_answer(self, words):
        """What the words match, what that endorsed or replaced if it names one line only,
        and what replaced any of it."""
        out, todo = [], [x for x in self.lines if all(holds(word, x.text) for word in words_in(words))]
        for line in list(todo):
            if (line.category == "endorsed" and len({x.key for x in line.targets}) == 1
                    and self.confirmed(line) and self.holds(line)):
                todo += line.targets
        while todo:
            line = todo.pop()
            if line in out:
                continue
            out.append(line)
            if line.category == "supersedes" and self.confirmed(line) and len({x.key for x in line.targets}) == 1:
                todo += line.targets
        for line in out:   # grows as it goes
            out += [x for x in self.pointing(line, "supersedes") if x not in out]
        return out

    def holds(self, line):
        dated = line.dated or line.category == "supersedes"   # it starts when it was written
        return bool(dated and line.start <= ON and (line.end is None or ON < line.end)
                    and not self.replacements(line))


class Written:
    """The notes `before`, and after `at` calls, `after`."""

    def __init__(self, before, after, at):
        self.before, self.after, self.at, self.calls = before, after, at, 0

    def call(self, tool, args):
        self.calls += 1
        model = self.before if self.calls <= self.at else self.after
        return model.call(tool, args)


class Properties(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(381)

    def answers(self):
        """(vault, answer, the line that answers alone or None)"""
        for _ in range(VAULTS):
            lines = random_vault(self.rng)
            answer = ask(lines)
            alone = None
            if answer["state"] == "current":
                alone = next(x for x in lines if answer["current"][0]["id"] == x.key)
            self.vault = "\n".join([""] + [line.key + " " + line.text for line in lines])
            yield lines, answer, alone

    def only(self, line, lines):
        """True when no other line holds all the words of `line`."""
        return not any(all(holds(word, x.text) for word in words_in(line.words)) for x in lines if x is not line)

    def test_an_inference_can_keep_an_answer_back_and_never_give_one(self):
        kept = held_back = 0
        for lines, answer, alone in self.answers():
            added = random_line(self.rng, lines, self.rng.choice(["inferred", "hunch"]))
            after = ask(lines + [added])
            if after["state"] == "current":
                self.assertIsNotNone(alone, self.vault + "\nand then\n" + added.text)
                self.assertEqual(after["current"][0]["id"], answer["current"][0]["id"],
                                 self.vault + "\nand then\n" + added.text)
                kept += 1
            elif alone:
                held_back += 1
        self.assertGreater(kept, VAULTS // 10)
        self.assertGreater(held_back, VAULTS // 100)

    def test_a_line_that_answers_alone_holds_and_nothing_disputes_it(self):
        seen = beside = 0
        for lines, _, alone in self.answers():
            if not alone:
                continue
            seen += 1

            truth = Truth(lines)
            self.assertTrue(truth.confirmed(alone) and truth.holds(alone), self.vault)
            self.assertIn(alone, truth.may_answer("apple"), self.vault)
            for other in lines:
                if other is alone or other.category == "endorsed":
                    continue
                undated = not other.dated and other.category != "supersedes" and not truth.replacements(other)
                if truth.holds(other) or undated:
                    self.assertFalse(truth.confirmed(other) and "apple" in other.text,
                                     self.vault + "\nagainst\n" + other.text)
                    history = truth.history(alone)
                    self.assertNotIn(other, history, self.vault + "\nagainst\n" + other.text)
                    self.assertNotIn(alone, other.targets, self.vault + "\nagainst\n" + other.text)
                    self.assertFalse([x for x in history if x.category == "contradiction" and other in x.targets],
                                     self.vault + "\nagainst\n" + other.text)
                    if other.category == "contradiction":
                        self.assertFalse([x for x in other.targets if x in history],
                                         self.vault + "\nagainst\n" + other.text)
                    if "apple" in other.text:
                        self.assertNotIn(other.category, [x.category for x in history],
                                         self.vault + "\nagainst\n" + other.text)
                        beside += 1
        self.assertGreater(seen, VAULTS // 10)
        self.assertGreater(beside, VAULTS // 100)

    def test_a_line_written_twice_is_the_same_line(self):
        for lines, answer, _ in self.answers():
            again = self.rng.sample(lines, self.rng.randrange(1, len(lines) + 1))
            twice, model = ask(lines, again=again), Model(lines, again)
            for name in ("current", "previous", "upcoming", "unconfirmed", "undated"):
                for receipt in twice[name]:
                    self.assertEqual(receipt["copies"], [
                        {"line": at, "quote": x.text} for x in lines if receipt["id"] == x.key
                        for at in model.places(x)[1:]], self.vault)
                    receipt["copies"] = []
                for receipt in twice[name] + answer[name]:   # the note is another one
                    receipt["checksum"] = None
            self.assertEqual({**twice, "leads": None}, {**answer, "leads": None}, self.vault)

    def test_an_answer_stays_the_answer_when_asked_in_words_only_it_holds(self):
        seen = 0
        for lines, answer, alone in self.answers():
            if alone and self.only(alone, lines):
                seen += 1
                again = ask(lines, " ".join(reversed(words_in(alone.words.upper()))))
                self.assertEqual((again["state"], again["current"]), ("current", answer["current"]),
                                 self.vault + "\nasked for\n" + alone.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_no_line_in_effect_shows_a_dispute_that_the_answer_hides(self):
        seen = beside = 0
        for lines, _, alone in self.answers():
            truth, counted = Truth(lines), False
            for line in lines if alone else []:
                if line is not alone and line.start <= ON and line.category != "endorsed" and self.only(line, lines):
                    beside += truth.holds(line) and not counted   # vaults with another line in effect
                    counted |= truth.holds(line)
                    ids = [x["id"] for x in ask(lines, line.words)["current"]]
                    if alone.key in ids:
                        seen += 1
                        self.assertEqual(ids, [alone.key], self.vault + "\nasked for\n" + line.text)
        self.assertGreater(seen, VAULTS // 20)
        self.assertGreater(beside, VAULTS // 20)

    def test_a_write_between_two_calls_mixes_nothing(self):
        """The answer is that of the notes before the write or after it, or there is none.
        Two lines are added, before one call chosen at random. At times they go to different
        notes, which is harder than one write to one note."""
        given = refused = 0
        for lines, answer, _ in self.answers():
            more = lines + [random_line(self.rng, lines)]
            more.append(random_line(self.rng, more))
            if self.rng.random() < 0.5:
                more[-1].note = more[-2].note
            before, after = Model(lines), Model(more)
            count = Written(before, after, 10 ** 6)
            ca.current_answer(count, "apple", ON, waits=(), settle=0)
            try:
                got = ca.current_answer(Written(before, after, self.rng.randrange(count.calls)), "apple", ON, waits=(), settle=0)
            except ca.Moved:
                refused += 1
                continue
            given += 1
            self.assertIn(got, (answer, ca.current_answer(after, "apple", ON, waits=(), settle=0)), self.vault)
        self.assertGreater(given, VAULTS // 20)
        self.assertGreater(refused, VAULTS // 20)

    def test_one_write_to_one_note_before_every_call(self):
        def line(category, words, provenance, day, *targets, **more):
            return Line(category, words, provenance, "human", "2026-12-0%d" % day, more.pop("end", None), list(targets), **more)
        nine = line("fact", "apple", "stated", 1)
        doubt = line("contradiction", "pear", "stated", 1, nine, note="m.md")
        over = line("contradiction", "pear", "stated", 1, nine, note="m.md", end="2026-12-02")
        ten = line("fact", "apple ten", "stated", 2, note="m.md")
        guess = line("fact", "apple", "inferred", 1)
        yes = line("endorsed", "plum", "stated", 2, guess, note="m.md")
        no = line("supersedes", "fig", "stated", 3, yes)
        same = line("fact", "apple", "stated", 1, note="m.md")
        later = line("supersedes", "pear", "stated", 3, same)
        for before, after, states in (
                ([nine, doubt], [nine, over, ten], ("disputed", "disputed")),
                ([guess, yes], [guess, yes, no], ("current", "unknown")),
                ([nine, same], [nine, same, later], ("disputed", "disputed")),
                ([same], [same, later], ("current", "current"))):
            answers = [ask(before), ask(after)]
            self.assertEqual(tuple(x["state"] for x in answers), states)
            count = Written(Model(before), None, 10 ** 6)
            ca.current_answer(count, "apple", ON, waits=(), settle=0)
            for at in range(count.calls + 1):
                written = Written(Model(before), Model(after), at)
                try:
                    self.assertIn(ca.current_answer(written, "apple", ON, waits=(), settle=0), answers)
                except ca.Moved:
                    self.assertIn(at, range(1, count.calls))
                written.calls = 0   # and asked again, the answer is there
                self.assertIn(ca.current_answer(written, "apple", ON, waits=(0,), settle=0), answers)

    def test_a_note_emptied_or_removed_before_any_call_is_asked_for_again(self):
        """Both builds refuse a read of a line that a note no longer has. And when a note is gone, they
        look for its path with `.md` after it, and then among the titles, which two notes may have."""
        def without(titles, gone="n.md"):
            class Gone(Model):
                pass
            Gone.titles = {note: title for note, title in titles.items() if note != gone}
            return Gone

        def these(titles):
            class There(Model):
                pass
            There.titles = titles
            return There, without(titles, next(iter(titles)))
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])   # the first line of n.md
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-02", None, [], note="m.md")
        pear, plum = (Line("fact", word, "stated", "ai", "2026-12-01", None, []) for word in ("pear", "plum"))
        odd = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [], note="\x1cn.md")
        two, one = these({"n.md": "n", "m.md": "m", "o.md": "n.md", "p.md": "n.md"}), these({"n.md": "n", "m.md": "m", "o.md": "n.md"})
        spaced = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [], note=" n.md")
        titled = these({" n.md": "n.md", "m.md": "m"})   # the server finds it by its title
        path = these({"n.md": "n", "m.md": "m", "n.md.md": "n.md"})   # the other path has no heading, and is empty
        space = these({"\x1cn.md": "\x1cn", "m.md": "m", "o.md": "\x1cn.md", "p.md": "\x1cn.md"})   # no space to the server
        for before, after in ((Model([nine, ten]), Model([ten])),         # emptied
                              (two[0]([nine, ten]), two[1]([ten])),       # two notes have its path as their title
                              (one[0]([pear, plum, nine, ten]), one[1]([ten])),   # one has, and it is shorter
                              (one[0]([nine, ten]), one[1]([ten])),               # or as long
                              (path[0]([nine, ten]), path[1]([ten])),
                              (titled[0]([spaced, ten]), titled[1]([ten])),
                              (space[0]([odd, ten]), space[1]([ten]))):
            answers = [ca.current_answer(model, "apple", ON, waits=(), settle=0) for model in (before, after)]
            self.assertEqual([x["state"] for x in answers], ["disputed", "current"])
            count = Written(before, None, 10 ** 6)
            ca.current_answer(count, "apple", ON, waits=(), settle=0)
            moved = 0
            for at in range(count.calls + 1):
                written = Written(before, after, at)
                try:
                    self.assertIn(ca.current_answer(written, "apple", ON, waits=(), settle=0), answers)
                except (ca.Moved, ca.ToolError) as error:   # it was not asked again: the tool's error if it could be for good
                    self.assertTrue(isinstance(error, ca.Moved) or error.code == "invalid_argument"
                                    or any(" n.md" == x.note for x in before.lines), error)
                    moved += 1
                written.calls = 0   # and asked again, the answer is there
                self.assertIn(ca.current_answer(written, "apple", ON, waits=(0,), settle=0), answers)
            self.assertGreater(moved, 0)

    def test_an_empty_note_in_the_way_is_removed_before_any_call(self):
        """While n.md is there, ` n.md` is read as that note, and a read of its line is refused."""
        class InTheWay(Model):
            titles = {" n.md": "n.md", "n.md": "n"}

        class Removed(Model):
            titles = {" n.md": "n.md"}
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [], note=" n.md")
        want = ca.current_answer(Removed([nine]), "apple", ON, waits=(), settle=0)
        self.assertEqual(want["state"], "current")
        for at in range(12):
            written = Written(InTheWay([nine]), Removed([nine]), at)
            self.assertEqual(ca.current_answer(written, "apple", ON, waits=(0,) * 12, settle=0), want)

    def test_the_model_reads_a_name_as_the_server_does(self):
        class Both(Model):
            titles = {"n.md": "Launch", "n.md.md": "n.md", "m.md": "n.md", "\x1cn.md": "o", "o.md": "\x1cn.md",
                      "a\\b.md": "Dispatch"}
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        seal = Line("endorsed", "plum", "stated", "human", "2026-12-02", None, [nine])
        model = Both([nine, seal, Line("supersedes", "apple ten", "stated", "ai", "2026-12-02", None, [seal], note="m.md")])
        for name, notes in (("n.md", ["n.md"]), (" n ", ["n.md"]), ("n.md.md", ["n.md.md"]), ("\x1cn", ["\x1cn.md"]),
                            ("\x1cn.md", ["\x1cn.md"]), ("launch", ["n.md"]), ("N.MD", ["m.md", "n.md.md"]), ("x", []),
                            ("a\\b.md", []), ("a\\b", []), ("Dispatch", ["a\\b.md"])):
            with self.subTest(name=name):
                self.assertEqual(model.named(name), notes)
        for name in ("Launch", "n.md"):
            ok, body = model.call("links", {"note": name, "line_id": seal.id})
            self.assertEqual([(e["name"], e["from"]["note"], e["to"]["note"]) for e in body["edges"]],
                             [("supersedes", "m.md", "n.md"), ("endorses", "n.md", "n.md")])
        ok, body = model.call("links", {"note": "n.md", "line_id": "0" * 12})
        self.assertEqual((ok, body["error"]["code"]), (False, "not_found"))
        self.assertNotIn("lines", model.call("read", {"note": "n.md.md", "max_lines": 1})[1]["loc"])   # an empty note

    def test_a_read_refused_with_nothing_changed_is_no_move(self):
        """The server trims a name, so for a path with a space before it it reads another note, which
        may not have the line, or none. Asking again does not help, and the tool's error says what is wrong."""
        class Spaced(Model):
            titles = {" a.md": " a", "a.md": "a"}

        class Alone(Model):
            titles = {" a.md": " a", "m.md": "m"}
        for first in ([], [Line("fact", "pear", "stated", "ai", "2026-12-01", None, [], note=" a.md")]):   # line 1, and line 2
            nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [], note=" a.md")
            for model, code in ((Spaced, "invalid_argument"), (Alone, "not_found")):
                with self.assertRaises(ca.ToolError) as error:
                    ca.current_answer(model(first + [nine]), "apple", ON, waits=(0,), settle=0)
                self.assertEqual(error.exception.code, code)
            rows = [Line("fact", word, "stated", "ai", "2026-12-02", None, [], note="a.md") for word in ("plum", "apple ten")]
            with self.assertRaisesRegex(LookupError, "reads the name ' a.md' as the note 'a.md'"):   # the other note has the row
                ca.current_answer(Spaced(first + [nine] + rows), "apple", ON, waits=(0,), settle=0)

    def test_a_pointer_written_twice_says_no_more_than_one(self):
        old = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        for line, category in ((old, "supersedes"), (guess, "endorsed")):
            for start in ("2026-12-02", "2026-12-20"):   # it holds, or is planned
                once, twice = (ask([line, Line(category, "pear", "stated", "human", start, None, [line] * n)], "pear") for n in (1, 2))
                with self.subTest(category=category, start=start):
                    self.assertEqual((once["state"], once["reason"], [x["category"] for x in once["current"]]),
                                     (twice["state"], twice["reason"], [x["category"] for x in twice["current"]]))
                    twice_over = Line(category, "pear", "stated", "human", start, None, [line, line])
                    self.assertEqual(line in Truth([line, twice_over]).may_answer("pear"), category == "supersedes" or start < ON)
            if category == "supersedes":
                self.assertEqual(twice["state"], "current")   # what the plan is to replace holds until then

    def around_an_edit(self, query, lines, titles, now=None, late=(), gone=()):
        """The state, reason and current lines before an edit, right after it, and once it is indexed."""
        out = []
        for model in (Linked(lines, titles), Linked(lines, titles, now, late, gone),
                      Linked([x for x in lines if x not in gone] + list(late), {**titles, **(now or {})})):
            answer = ca.current_answer(model, query, ON, waits=(), settle=0)
            out.append((answer["state"], answer["reason"], {x["id"] for x in answer["current"]}))
        return out

    NOTHING_SURE = "unknown", "incomplete", set()

    def test_the_same_line_just_written_to_a_note_that_was_read_makes_a_pointer_unsure(self):
        """The original server finds the new copy for the pointer while its links still name the old one. A
        `read` can take the name, by a title in another case, and a line can point by one name alone."""
        for category, start in (("endorsed", "2026-12-02"), ("supersedes", "2026-12-20")):
            held = Line("fact", "ferry nine", "inferred" if category == "endorsed" else "stated", "ai", "2026-12-01", None, [], note="dir/n.md")
            for title, beside, names in (("North", "n.md", ("North", "./n")), ("N", "a/n.md", ("dir/n", "n")), ("N", "a/n.md", ("n",))):
                said = Line("fact", "pear ferry", "stated", "ai", "2026-12-01", "2026-12-05", [], note=beside)   # its note is read whole
                new = copy.copy(held)
                new.note = beside
                both = Line(category, "pear ferry", "stated", "human", start, None, [], note="m.md")
                for name in names:
                    both = pointing(both, name, held)
                before, after, indexed = self.around_an_edit(
                    "pear ferry", [said, held, both], {"dir/n.md": title, "m.md": "Review", beside: "South"}, late=[new])
                with self.subTest(category=category, names=names):
                    self.assertEqual(before, self.NOTHING_SURE if "./n" in names else ("current", None, {held.key}))
                    self.assertEqual(after, self.NOTHING_SURE)
                    self.assertEqual(indexed, ("current", None, {new.key}) if len(names) == 1 else ("disputed", "no_replacement", {held.key, new.key}))

    def test_an_edited_title_that_was_read_makes_a_pointer_unsure(self):
        """The edited note is read whole. In the same edit a line is taken away that disputed the answer."""
        nine = Line("fact", "apple nine", "inferred", "ai", "2026-12-01", None, [], note="dir/n.md")
        ten = Line("fact", "fig ten", "inferred", "ai", "2026-12-01", None, [], note="o.md")
        over = Line("fact", "apple eleven", "stated", "ai", "2026-12-01", "2026-12-05", [], note="o.md")
        gone = Line("fact", "apple twelve", "stated", "ai", "2026-12-01", None, [], note="o.md")
        for what, words, name, old, new, more, last in (
                ("a second line of an endorsement that matches", "apple check", "North", "new", "New", True, ("disputed", "no_replacement", {nine.key, ten.key})),
                ("one that its own objection leads back to", "fig check", "North", "new", "New", True, ("disputed", "no_replacement", {nine.key, ten.key})),
                ("a title before a file name", "apple check", "n", "N", "n", False, ("unknown", "unconfirmed", set()))):
            seal = pointing(Line("endorsed", words, "stated", "human", "2026-12-02", None, [], note="m.md"), name, nine)
            if more:
                seal = pointing(seal, "New", ten)
            objection = pointing(Line("contradiction", "fig", "stated", "human", "2026-12-02", "2026-12-05", [], note="m.md"), "m", seal)
            lines = [nine, ten, over, gone, seal] + [objection] * (words == "fig check")
            before, after, indexed = self.around_an_edit("apple", lines, {"dir/n.md": "North", "m.md": "Review", "o.md": old}, {"o.md": new}, gone=[gone])
            with self.subTest(what):
                self.assertEqual(before, ("disputed", "no_replacement", {nine.key, gone.key}))
                self.assertEqual(after, self.NOTHING_SURE)
                self.assertEqual(indexed, last)

    def misled(self, model, line, beside, followed=False, lines=()):
        """Whether the client takes a pointer of `line` for unsure when it has also read a note whole, and `lines`."""
        reader = ca.Reader(model)
        reader.read_all(map(model.loc, [line, *lines]))
        reader.whole(model.loc(beside))
        reader.followed.update([line.key] * followed)
        reader.check_ends()
        return reader.full

    def test_a_note_that_a_pointer_finds_first_is_the_one_it_means(self):
        """Another note with the same line has the name in a later way, or after it by its path."""
        for category, start in (("endorsed", "2026-12-02"), ("supersedes", "2026-12-20")):
            for note, title, beside, other in (("n.md", "North", "dir/n.md", "South"), ("n.md", "North", "a.md", "n"),
                                               ("z.md", "n", "dir/n.md", "South"), ("a.md", "n", "dir/n.md", "n")):
                held = Line("fact", "ferry nine", "inferred" if category == "endorsed" else "stated", "ai", "2026-12-01", None, [], note=note)
                twin = copy.copy(held)
                twin.note = beside
                said = Line("fact", "pear ferry", "stated", "ai", "2026-12-01", "2026-12-05", [], note=beside)
                seal = pointing(Line(category, "pear ferry", "stated", "human", start, None, [], note="m.md"), "n", held)
                lines, titles = [held, twin, said, seal], {note: title, beside: other, "m.md": "Review"}
                with self.subTest(category=category, note=note, beside=beside):
                    self.assertFalse(self.misled(Linked(lines, titles), seal, twin))
                    if beside != "a.md":   # a `read` takes the title of a.md for the path of n.md, so it is unsure for that
                        self.assertEqual(self.around_an_edit("pear ferry", lines, titles)[0], ("current", None, {held.key}))

    def test_a_further_pointer_by_a_title_too_new_for_the_server_is_unsure_if_that_was_read(self):
        """At a line that was read and is no match. A change or an objection ties the two lines. An
        endorsement does so only if the client goes on from it to all that it points at."""
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        other = Line("fact", "fig", "inferred", "ai", "2026-12-01", None, [], note="o.md")
        for category in POINTS:
            for target in ("New", "Newer"):
                both = pointing(pointing(Line(category, "pear", "stated", "human", "2026-12-02", None, [], note="m.md"), "n", guess), target, other)
                model = Linked([guess, other, both], {"n.md": "n", "m.md": "m", "o.md": "o"}, {"o.md": "New"})
                for followed in (False, True):
                    with self.subTest(category=category, target=target, followed=followed):
                        self.assertEqual(self.misled(model, both, other, followed), target == "New" and (followed or category != "endorsed"))

    def test_a_pointer_by_a_name_that_only_the_index_still_has_is_unsure(self):
        """And one that is not resolved means no line of a note that another hides: the path n.md."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "fig", "stated", "ai", "2026-12-01", None, [], note="dir/n.md")
        for name, now, unsure in (("Old", {}, False), ("Old", {"dir/n.md": "New"}, None), ("n", {}, False), ("n", {"dir/n.md": "New"}, False)):
            both = pointing(pointing(Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="m.md"), "n", nine), name, ten)
            model = Linked([nine, ten, both], {"n.md": "North", "m.md": "m", "dir/n.md": "Old"}, now)
            self.assertEqual(len(model.lines[2].targets), 2 if name == "Old" else 1)
            with self.subTest(name=name, now=now):
                if unsure is None:   # the link has the checksum of the note before the edit
                    self.assertRaises(ca.Moved, self.misled, model, both, ten)
                else:
                    self.assertEqual(self.misled(model, both, ten), unsure)
                    self.assertEqual(self.misled(model, both, ten, lines=[ten]), unsure)

    def test_a_title_shown_by_a_read_for_another_reason_counts(self):
        """A read of the name `o`, as of a cited source, gives the first line of o.md, which now has the
        title `n`. So the file name of dir/n.md does not count any more."""
        nine = Line("fact", "apple nine", "inferred", "ai", "2026-12-01", None, [], note="dir/n.md")
        seal = pointing(Line("endorsed", "pear", "stated", "human", "2026-12-02", None, [], note="m.md"), "n", nine)
        for title in ("n", "N"):
            reader = ca.Reader(Linked([nine, seal], {"dir/n.md": "North", "m.md": "Review", "o.md": "Old"}, {"o.md": title}))
            reader.line(reader.client.loc(seal))
            self.assertEqual(reader.knows("org", "o"), {"org:o.md"})
            reader.check_ends()
            self.assertEqual(reader.full, title == "n")
        # a part of a note does not show that it has no heading, nor does one from a later line
        for at, args, body, title in ((1, {"max_lines": 1}, {"text": "x\n", "truncated": True}, None), (1, {"max_lines": 1}, {"text": "# T\n", "truncated": True}, "T"),
                                      (1, {"lines": [1, 1]}, {"text": "x\n", "truncated": False}, None), (1, {}, {"text": "x\n", "truncated": False}, "o"),
                                      (5, {"lines": [5, 5]}, {"text": "# T\n", "truncated": False}, None)):
            loc = {"vault": "org", "note": "o.md", "checksum": "x", "lines": [at, at]}
            reader = ca.Reader(type("Once", (), {"call": lambda self, tool, args: (True, {"loc": loc, **body})})())
            reader.ask("read", {"note": "o.md", **args})
            self.assertEqual(reader.headings.get("org:o.md"), title)

    def test_a_pointer_with_no_name_finds_a_note_with_no_title(self):
        """Its name is empty without the `./`, and so is the title of a/.md, a file name with nothing before
        `.md`, and now that of b/.md."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [], note="b/.md")
        for name in ("./", "/", ".//"):
            for category in ("supersedes", "contradiction"):
                noon = pointing(Line(category, "pear", "stated", "ai", "2026-12-02", None, [], note="b/.md"), name, nine)
                before, after, indexed = self.around_an_edit("apple", [nine, noon], {"a/.md": "", "b/.md": "North"}, {"b/.md": ""})
                with self.subTest(name=name, category=category):
                    self.assertEqual(after, self.NOTHING_SURE)
                    self.assertEqual(indexed, ("current", None, {noon.key}) if category == "supersedes" else ("disputed", "contradiction", {nine.key, noon.key}))
            root = copy.copy(nine)
            root.note = ".md"
            noon = pointing(Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="m.md"), name, root)
            self.assertEqual(self.around_an_edit("apple", [root, noon], {".md": "North", "m.md": "m"})[0], ("current", None, {noon.key}))

    def test_the_model_around_an_edit(self):
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "ten", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="m.md")
        noon = pointing(pointing(noon, "New", nine), "North", nine)   # the first is not resolved
        late = Line("fact", "fig", "stated", "ai", "2026-12-01", None, [])
        titles = {"n.md": "North", "m.md": "m"}
        before = Linked([ten, nine, noon], titles)
        model = Linked([ten, nine, noon], titles, {"n.md": "South"}, [late], [ten, nine])
        self.assertEqual([p["resolved"] for p in before.observation(1, noon)["pointers"]], [False, True])
        self.assertEqual(before.lines[2].targets, [nine])
        edge = model.links({"note": "m.md", "line_id": noon.id})["edges"][0]["to"]   # of a line that is gone
        self.assertEqual((edge["lines"], edge["checksum"]), ([3, 3], before.checksums["n.md"]))
        self.assertNotEqual(edge["checksum"], model.checksums["n.md"])

        def found(model, words):
            out = model.search({"query": words})
            return [hit["loc"]["line_id"] for hit in out["hits"] if "line" in hit and "match" not in out]
        self.assertEqual([found(before, "apple north"), found(before, "nine south")], [[nine.id], []])
        model = Linked([ten, nine, noon], titles, {"n.md": "South"}, [late])
        self.assertEqual([found(model, x) for x in ("fig", "nine", "nine north")], [[], [nine.id], []])   # `fig` is in no index yet
        self.assertEqual(found(Linked([ten, nine, noon, late], {**titles, "n.md": "South"}), "fig"), [late.id])
        # What replaces a line is listed while it stands in its row, with the checksum of now, and the line has its
        # end from it while this does: both as they were indexed.
        last = Line("supersedes", "plum", "stated", "ai", "2026-12-03", None, [], note="m.md")
        lines = [ten, nine, last, noon]
        for late, gone, by, end in (([], [], [3], "2026-12-02"), ([Line("fact", "fig", "stated", "ai", "2026-12-01", None, [], note="m.md")], [], [3], "2026-12-02"),
                                    ([], [noon], [], "2026-12-02"), ([], [last], [], "2026-12-02"), ([], [ten], [3], None)):
            model = Linked(lines, titles, late=late, gone=gone)
            [at] = model.places(nine)
            told = model.observation(at, nine)
            with self.subTest(late=len(late), gone=[x.text for x in gone]):
                self.assertEqual([(x["lines"][0], x["checksum"]) for x in told.get("superseded_by", [])], [(row, model.checksums["m.md"]) for row in by])
                self.assertEqual(told["valid"].get("to"), end)

    def test_the_names_in_a_pointer_that_the_model_reads(self):
        """As the server does: with a heading, with another text to show, and a title that ends with `#`."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        for title, link, want in (("North", "North#dock#^%s", True), ("North", "North#^%s|the old one", True), ("C#", "C##^%s", True), ("C", "C##^%s", True),
                                  ("North", "n # x #^%s", True), ("North", "./ n#^%s", False), ("North", "./ n#dock#^%s", True), ("North", "#dock#^%s", False), ("North", "South#dock#^%s", False), ("North", "North|#^%s", False)):
            noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="m.md")
            noon = with_text(noon, noon.text.replace(" #stated", " [[%s]] #stated" % (link % nine.id)))
            model = Linked([nine, noon], {"n.md": title, "m.md": "m"})
            with self.subTest(title=title, link=link):
                self.assertEqual(model.lines[1].targets, [nine] * want)
                self.assertEqual([x["resolved"] for x in model.observation(1, noon)["pointers"]], [want] * ("|#" not in link))
                answer = ca.current_answer(model, "apple", ON, waits=(), settle=0)
                self.assertEqual([x["id"] for x in answer["current"]], [noon.key if want else nine.key])

    def test_a_line_that_is_replaced_as_soon_as_it_is_written(self):
        """The pointer was indexed with the note that its name finds, which did not have the line yet."""
        nine, ten = [Line("fact", "apple " + word, "stated", "ai", "2026-12-01", None, []) for word in ("nine", "ten")]
        noon = pointing(Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="m.md"), "n", nine)
        model = Linked([ten, noon], {"n.md": "North", "m.md": "m"}, late=[nine])
        told = model.observation(2 + 1, nine)
        self.assertEqual([x["line_id"] for x in told["superseded_by"]], [noon.id])
        self.assertNotIn("to", told["valid"])   # which only the index gives
        self.assertNotIn("superseded_by", model.observation(2, ten))
        def pear(link, category="supersedes"):
            return Line(category, "pear " + link % ten.id, "stated", "ai", "2026-12-02", None, [], note="m.md")
        self.assertEqual(Linked.pointers(pear("src:[[n#^%s]]")), [])
        for unknown in (pear("\u0345src:[[n#^%s]]"), pear("code://a.b/c/[[n#^%s]]@abcdef0"), pear("code://a.b/c/\x1c[[n#^%s]]@abcdef0"), pear("src:[[n#^%s|code://a.b/c/d@abcdef0]]"),
                        pear("[[n#^%s]]", "superseded")):
            with self.assertRaises(AssertionError):
                Linked.pointers(unknown)

    def test_a_plain_line_means_the_note_that_its_name_finds_first(self):
        """`- contradicts [[n#^id]]` finds n.md by its path, and not dir/n.md, which has the line."""
        for name, note, sure in (("contradicts", "n.md", True), ("supersedes", "n.md", True), ("contradicts", "a.md", False)):
            over = Line("fact", "apple nine", "stated", "ai", "2026-12-01", "2026-12-05", [], note=note)
            ten = Line("fact", "apple ten", "stated", "ai", "2026-12-06", None, [], note="dir/n.md")

            class Plain(Linked):
                def rows(self, note):
                    return super().rows(note) + ["- %s [[n#^%s]]%s" % (name, ten.id, self.ending)] * (note == "dir/n.md")
            answer = ca.current_answer(Plain([over, ten], {note: "North", "dir/n.md": "South"}), "apple", ON, waits=(), settle=0)
            with self.subTest(name=name, note=note):
                self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]), ("current", [ten.key]) if sure else ("unknown", []))

    def test_a_plain_line_means_the_first_of_the_notes_that_have_the_line(self):
        """`- contradicts [[n#^id]]` can mean the line in a/n.md or in b/n.md by the file name, or by one title. The
        first by its path that has the line is meant. The client reads a/n.md whole, for an objection that is over."""
        for rel in ("contradicts", "supersedes"):
            for first, twice, sure in (("a/n.md", True, True), ("a/n.md", False, False), ("c/n.md", True, False)):
                for titles in ({first: "North", "b/n.md": "South"}, {first: "n", "b/n.md": "n"}):
                    ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="b/n.md")
                    twin = copy.copy(ten)
                    twin.note = first
                    over = pointing(Line("contradiction", "apple", "stated", "ai", "2026-12-01", "2026-12-05", [], note=first), "b/n", ten)

                    class Plain(Linked):
                        def rows(self, note):
                            return super().rows(note) + ["- %s [[n#^%s]]%s" % (rel, ten.id, self.ending)] * (note == "b/n.md")
                    answer = ca.current_answer(Plain([ten, *[twin] * twice, over], titles), "apple", ON, project="b/n.md", waits=(), settle=0)
                    with self.subTest(rel=rel, first=first, twice=twice, titles=titles):
                        self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]), ("current", [ten.key]) if sure else ("unknown", []))
                    model = Plain([ten, *[twin] * twice], titles)   # and if a link is all that shows the line in the other note
                    reader = ca.Reader(model)
                    self.assertTrue(reader.line(model.loc(ten)) and reader.whole(model.loc(ten)))
                    if twice:
                        reader.same(model.loc(twin))
                    else:
                        reader.knows("org", first)
                    reader.check_ends()
                    self.assertEqual(reader.full, not sure)

    def test_a_plain_objection_to_one_copy_leaves_the_other_alone(self):
        """Of two projects of one name with the same line. The server links the plain line to the first by its path."""
        for rel in ("contradicts", "supersedes"):
            for name in ("n", "Launch"):
                ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="a/n.md")
                twin = copy.copy(ten)
                twin.note = "b/n.md"

                class Plain(Linked):
                    def rows(self, note):
                        return super().rows(note) + ["- %s [[%s#^%s]]%s" % (rel, name, ten.id, self.ending)] * (note == "b/n.md")

                    def links(self, args):
                        body = super().links(args)
                        if self.named(args["note"]) == ["a/n.md"]:
                            start = {k: v for k, v in {**self.loc(twin), "lines": [3, 3]}.items() if k != "line_id"}
                            body["edges"].append({"name": rel, "from": start, "to": self.loc(ten)})
                        return body
                answer = ca.current_answer(Plain([ten, twin], {"a/n.md": "Launch", "b/n.md": "Launch"}), "apple", ON, project="Launch", waits=(), settle=0)
                with self.subTest(rel=rel, name=name):
                    self.assertEqual([(x["note"], x["answer"]["state"]) for x in answer["projects"]], [("a/n.md", "unknown"), ("b/n.md", "current")])

    def test_more_notes_of_a_title_than_the_limit_are_not_each_asked_about(self):
        """The question is not asked of each, with `--project` or if a search finds them. Without a project their
        titles are looked up first. With one note less each is asked about."""
        for more in (0, 1):
            class Many(Model):
                titles = {"%02d.md" % n: "Launch" for n in range(ca.MAX_SAME + more)}
            model = Many([Line("fact", "apple", "stated", "ai", "2026-12-01", None, [], note=note) for note in Many.titles])
            for project in (None, "Launch"):
                asked = []

                class Counted:
                    def call(self, tool, args):
                        if tool == "search" and args["query"] == "apple" and "path" in args:
                            asked.append(args["path"])
                        return model.call(tool, args)
                answer = ca.current_answer(Counted(), "apple", ON, project=project, waits=(), settle=0)
                with self.subTest(more=more, project=project):
                    self.assertEqual(len(set(asked)), 0 if more else len(model.titles))   # each by itself
                    self.assertEqual((answer["reason"], len(answer.get("projects", [])), len(answer["leads"])),
                                     ("incomplete", 0, len(model.titles)) if more else ("same_name", len(model.titles), 0))

    def test_a_note_missing_from_one_call(self):
        """The rewrite can leave a note out of a call for which it changes just while the server reads it. The
        next call has it."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "apple noon", "stated", "ai", "2026-12-02", None, [nine], note="m.md")

        class Missing(Model):
            calls = 0

            def call(self, tool, args):
                self.calls += 1
                if self.calls != self.at:
                    return super().call(tool, args)
                if self.named(args.get("note", "")) == [self.gone]:
                    return False, {"error": {"code": "not_found", "message": ""}}
                ok, body = super().call(tool, args)
                if tool == "search":
                    body["hits"] = [hit for hit in body["hits"] if hit["loc"]["note"] != self.gone]
                return ok, body
        for project in (None, "n", "m"):
            for gone in ("n.md", "m.md"):
                model = Missing([nine, noon])
                model.at, model.gone = 0, gone
                want = ca.current_answer(model, "apple", ON, project=project, waits=(), settle=0)
                self.assertEqual([x["id"] for x in want["current"]], [noon.key])
                given = 0
                for at in range(1, model.calls + 1):
                    model.calls, model.at = 0, at
                    try:
                        self.assertEqual(ca.current_answer(model, "apple", ON, project=project, waits=(), settle=0), want)
                        given += 1
                    except ca.Moved:
                        pass
                self.assertLess(given, at)   # some call needs the note
                model.calls, model.at = 0, 1
                self.assertEqual(ca.current_answer(model, "apple", ON, project=project, waits=(0,), settle=0), want)

    def test_a_row_of_text_like_a_line_pointed_at_is_looked_up(self):
        """Only the first rows of m.md were read, for its title, and these have no observations. A row
        in a code fence is none, and only the server says so."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [], note="z.md")
        twin = copy.copy(nine)
        twin.note = "m.md"

        class Fenced(Linked):
            def head(self, note):
                return super().head(note) + ["```", twin.text, "```"] * (note == "m.md")
        for made, late, full in ((Linked, [twin], True), (Fenced, [], False), (Linked, [], False)):
            for name in ("z", "same"):
                by = pointing(Line("endorsed", "fig", "stated", "human", "2026-12-02", None, [], note="o.md"), name, nine)
                model = made([nine, by], {"z.md": "same", "m.md": "same", "o.md": "o"}, late=late)
                reader = ca.Reader(model)
                reader.line(model.loc(by))
                text = reader.known("read", {"vault": "org", "note": "m.md", "max_lines": 100})["text"]
                self.assertEqual(twin.text in text, made is Fenced or late != [])
                reader.check_ends()
                self.assertEqual(reader.full, full and name == "same")

    def test_a_plan_that_never_began_is_no_previous_answer(self):
        """An inferred line replaced it and is over by now, but nobody confirmed that one."""
        plan = Line("fact", "apple", "stated", "human", "2026-12-20", None, [])
        guess = Line("supersedes", "pear", "inferred", "ai", "2026-12-02", "2026-12-05", [plan, plan])
        answer = ask([plan, guess])
        self.assertEqual((answer["state"], answer["reason"], [x["id"] for x in answer["upcoming"]]), ("unknown", "not_yet", [plan.key]))
        self.assertEqual([x["id"] for x in answer["previous"]], [guess.key])
        begun = Line("fact", "apple", "stated", "human", "2026-12-01", "2026-12-08", [])
        self.assertEqual(ask([begun])["state"], "previous")
        ok, body = Model([plan, guess]).call("links", {"note": "n.md", "line_id": guess.id})
        self.assertEqual(len(body["edges"]), 1)

    def test_a_project_with_an_empty_name_or_space_around_it_is_refused(self):
        """The server would trim it, and read a.md for ` a.md`. Another control character is no space to it."""
        class Spaced(Model):
            titles = {" a.md": " a", "a.md": "a", "\x1cn.md": "Dispatch", "dir/\x1co.md": "\x1co"}

            def head(self, note):   # without a heading the file name is the title
                return [] if note.startswith("dir/") else super().head(note)
        lines = nine, ten, odd, late = [Line("fact", "apple " + word, "stated", "ai", "2026-12-01", None, [], note=note)
                                        for word, note in (("nine", " a.md"), ("ten", "a.md"), ("noon", "\x1cn.md"),
                                                           ("late", "dir/\x1co.md"))]
        for name in (" a.md", " a", "a.md ", "\u3000a.md", " "):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "space around its name"):
                ca.current_answer(Spaced(lines), "apple", ON, project=name, waits=(), settle=0)
        for wrong, why in (({"project": ""}, "is empty"), ({"vault": ""}, "is empty"), ({"vault": "team/*"}, "no pattern")):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, why):
                ca.current_answer(Spaced(lines), "apple", ON, **wrong, waits=(), settle=0)
        for name, line in (("a.md", ten), ("\x1cn.md", odd), ("\x1cn", odd), ("dispatch", odd), ("\x1co", late)):
            answer = ca.current_answer(Spaced(lines), "apple", ON, project=name, waits=(), settle=0)
            self.assertEqual([x["quote"] for x in answer["current"]], [line.text])

    def test_the_same_line_in_two_notes_is_two_lines(self):
        def line(category, words, day, *targets, **more):
            return Line(category, words, "stated", "ai", "2026-12-0%d" % day, None, list(targets), **more)
        here, there = line("fact", "apple", 1), line("fact", "apple", 1, note="m.md")
        self.assertEqual(here.id, there.id)
        self.assertEqual({x["id"] for x in ask([here, there])["current"]}, {here.key, there.key})
        later = line("supersedes", "pear", 3, there)   # replaces only one of them
        answer = ask([here, there, later])
        self.assertEqual((answer["state"], {x["id"] for x in answer["current"]}), ("disputed", {here.key, later.key}))

    def test_lines_that_do_not_tell_of_each_other_are_refused(self):
        """The links of one line name another, whose own links do not name the first."""
        def line(category, words, provenance, *targets):
            return Line(category, words, provenance, "human", "2026-12-01", None, list(targets))

        class Uneven(Model):
            """Wherever the links are of `about`, `more` is added and `less` left out."""
            def __init__(self, lines, about, more=(), less=()):
                super().__init__(lines)
                self.about, self.more, self.less = about, more, less

            def links(self, args):
                body = super().links(args)
                if args["line_id"] == self.about.id:
                    gone = [(self.loc(a), self.loc(b)) for a, b in self.less]
                    body["edges"] = [e for e in body["edges"] if (e["from"], e["to"]) not in gone] + [
                        {"name": POINTS[a.category], "from": self.loc(a), "to": self.loc(b)} for a, b in self.more]
                return body
        guess, other = line("fact", "apple", "inferred"), line("fact", "pear", "inferred")
        for category in ("endorsed", "contradiction"):
            about_other = line(category, "fig", "stated", other)
            about_guess = line(category, "apple", "stated", guess)
            for client in (Uneven([guess, other, about_other], guess, more=[(about_other, guess)]),
                           Uneven([guess, about_guess], guess, less=[(about_guess, guess)])):
                ca.current_answer(Model(client.lines), "apple", ON, waits=(), settle=0)
                with self.assertRaises(ca.Moved):
                    ca.current_answer(client, "apple", ON, waits=(), settle=0)

    def test_an_inference_that_the_answer_contradicts_disputes_it(self):
        def line(category, words, provenance, day, *targets):
            return Line(category, words, provenance, "ai", "2026-12-0%d" % day, None, list(targets))
        nine = line("fact", "apple", "inferred", 1)
        ten = line("contradiction", "apple", "stated", 2, nine)
        noon = line("supersedes", "apple", "stated", 3, ten)
        for lines, last in (([nine, ten], ten), ([nine, ten, noon], noon)):
            answer = ask(lines)
            self.assertEqual((answer["state"], {x["id"] for x in answer["current"]}), ("disputed", {nine.key, last.key}))

    def test_what_is_a_rival(self):
        def line(category, words, provenance, day, *targets, **more):
            return Line(category, words, provenance, "ai", "2026-12-0%d" % day, None, list(targets), **more)
        first = line("fact", "apple", "inferred", 1)
        planned = line("supersedes", "pear", "inferred", 7, first)
        withdrawn = line("supersedes", "fig", "stated", 5, planned)
        for words in ("apple", "pear", "fig"):   # the first line holds again, whatever the words
            answer = ask([first, planned, withdrawn], words)
            self.assertEqual((answer["state"], {x["id"].split("^")[1] for x in answer["current"]}),
                             ("disputed", {first.id, withdrawn.id}))
        nine = line("fact", "apple", "inferred", 1)   # objected to, then replaced; the objection is not
        doubt = line("contradiction", "pear", "inferred", 2, nine)
        noon = line("supersedes", "fig", "stated", 3, nine)
        for words, reason in (("apple", "open_objection"), ("fig", "open_objection"), ("pear", "indirect")):
            self.assertEqual(ask([nine, doubt, noon], words)["reason"], reason)
        seen = line("endorsed", "plum", "stated", 2, first)   # a line that the matches do not lead to
        other = line("fact", "pear", "stated", 2)
        joint = line("supersedes", "pear", "stated", 3, seen, other)
        answer = ask([first, seen, other, joint])
        self.assertEqual((answer["state"], answer["reason"], len(answer["current"])), ("unknown", "indirect", 1))

    def test_an_end_that_can_be_read_both_ways_gives_no_answer(self):
        """The server ends a line on its own last day or the first of its replacement. Which it
        was matters when that replacement never came to be, and only then."""
        def states(ends):
            planned = Line("supersedes", "apple", "stated", "human", "2026-12-07", None, [ends])
            withdrawal = Line("supersedes", "apple", "stated", "human", "2026-12-05", "2026-12-06", [planned])
            answers = ask([ends, planned, withdrawal]), ask([ends, planned])
            return [(x["state"], x["reason"]) for x in answers]

        def line(end, stale=False):
            return Line("fact", "apple", "stated", "human", "2026-12-01", end, [], stale=stale)
        replaced = ("current", None)   # by the planned line
        self.assertEqual(states(line("2026-12-07")), [("previous", None), replaced])
        self.assertEqual(states(line(None)), [("current", None), replaced])
        self.assertEqual(states(line(None, stale=True)), [("unknown", "incomplete"), replaced])
        self.assertEqual(states(line("2026-12-07", stale=True)), [("unknown", "incomplete"), replaced])

    def test_whether_an_end_is_written(self):
        for text, want in (
                ("- [fact] apple", False), ("- [fact] @effective:2026-12-07 apple", False),
                ("- [fact] @effective[2026-12-01,) apple (2026-12-07)", False),
                ("- [fact] @effective[2026-12-01,2026-12-07) apple", True),
                ("  - [open-item] @effective[2026-12, \t2027) apple", True),
                ("- [fact] @effective[2026-13,2026-12-07) apple", None),
                ("- [fact] @effective[2026-12-01,2026-13) apple", None),
                ("- [fact] @effective[2026-12-01,2026-12-07] apple", None),
                ("- [fact] @effective[2026-12-01,2026-12-07) apple @effective:2026\u0301", None),
                ("- [fact] @effective[2026-12-01,2026-12-07) apple [[Plan @effective:2026]]", None),
                ("- [fact] @effective[2026-12-01,[[Plan 2026-12-02)]]2026-12-07) apple", None),
                ("- [@effective[2026-12-01,2026-12-07)] apple", None),
                ("- [fact] apple @effective[2026-12-01,2026-12-07)", None),
                ("- [fact] apple code://x/y/@effective[2026-12-01,2026-12-07)", None)):
            self.assertIs(ca.writes_end(text), want, text)

    def test_a_quote_is_the_exact_line(self):
        """Of two CRs before a line feed one belongs to the line, as the server counts."""
        for ending, rest in (("\n", ""), ("\r\n", ""), ("\r\r\n", "\r"), (" \n", " ")):
            fact = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
            model = Model([])
            model.ending = ending
            model.__init__([fact], again=[fact])
            receipt = ca.current_answer(model, "apple", ON, waits=(), settle=0)["current"][0]
            self.assertEqual([receipt["quote"], receipt["copies"][0]["quote"]], [fact.text + rest] * 2)

    def test_a_word_of_the_title_counts_for_every_line(self):
        nine = Line("fact", "Apple", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple North", "inferred", "ai", "2026-12-01", None, [])

        class Named(Model):
            titles = {"n.md": "n of the North", "m.md": "m"}
        self.assertEqual(ca.current_answer(Named([nine, ten]), "north apple", ON, waits=(), settle=0)["state"], "disputed")
        self.assertEqual(ca.current_answer(Model([nine, ten]), "north apple", ON, waits=(), settle=0)["state"], "unknown")

    def test_case_does_not_hide_a_rival(self):
        for word in ("STOP", "\u017ftop", "\u017fTOP"):
            nine = Line("fact", "stop nine", "stated", "ai", "2026-12-01", None, [])
            ten = Line("fact", word + " ten", "inferred", "ai", "2026-12-01", None, [])
            for query in ("stop", word):
                self.assertEqual(ask([nine, ten], query)["state"], "disputed")

    def test_the_server_is_asked_without_the_punctuation_of_a_question(self):
        """The original server looks for `ferry?` as written, and would leave out the line without it."""
        class Asked(Model):
            asked = []

            def search(self, args):
                if args.get("mode") != "regex":
                    self.asked.append(args["query"])
                return super().search(args)
        lines = [Line("fact", text, "stated", "ai", "2026-12-01", None, []) for text in ("apple ferry? nine", "apple ferry ten")]
        self.assertEqual(ca.current_answer(Asked(lines), "(apple, ferry?)", ON, waits=(), settle=0)["state"], "disputed")
        self.assertEqual(set(Asked.asked), {"apple ferry"})

    def test_an_arabic_question_mark_is_left_out_of_the_search(self):
        asked = set()

        class Asked(Model):
            def search(self, args):
                if args.get("mode") == "regex":
                    return super().search(args)
                asked.add(args["query"])
                # A fixed answer, independent of the client's punctuation rules.
                return self.matching(re.compile("Kestrel"), args)

        line = Line("fact", "Kestrel launches", "stated", "ai", "2026-12-01", None, [])
        self.assertEqual(ca.current_answer(Asked([line]), "Kestrel؟", ON, waits=(), settle=0)["state"], "current")
        self.assertEqual(asked, {"Kestrel"})

    def test_the_server_is_asked_in_the_words_of_the_query(self):
        """Its index does not know every pair of letters that its own comparison takes as one."""
        class Named(Model):
            titles, asked, where = {"n.md": "\ufb05op", "m.md": "m"}, set(), set()

            def search(self, args):
                self.asked.add((args.get("mode"), args["query"]))
                if args["query"] != "\ufffd":   # which is about the titles of all notes
                    self.where.add((args.get("mode"), args.get("path"), args.get("as_of")))
                return super().search(args)
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        ca.current_answer(Named([nine]), "apple \ufb05op", ON, waits=(), settle=0)
        self.assertEqual(Named.asked, {(None, "apple \ufb05op"), (None, "\ufb05op"), ("regex", "\ufb06[Oo][Pp]"), ("regex", "\ufffd")})
        Named.where.clear()
        ca.current_answer(Named([nine]), "apple \ufb05op", ON, project="n.md", waits=(), settle=0)
        self.assertEqual(Named.where, {("regex", "n.md", None), (None, "n.md", None), (None, "n.md", ON)})
        Named.asked.clear()
        ten = Line("fact", "\ufb06op ten", "stated", "ai", "2026-12-01", None, [])   # so it is worth a wider search
        ca.current_answer(Named([nine, ten]), "apple \ufb05op", ON, project="n.md", waits=(), settle=0)
        self.assertIn(("regex", "[Aa][Pp][Pp][Ll][Ee]|[\ufb05\ufb06][Oo][Pp]"), Named.asked)
        self.assertNotIn((None, "apple \ufb05op"), Named.asked)
        self.assertIn(("regex", "n.md", ON), Named.where)

    def test_a_replacement_not_yet_among_the_links_is_not_missed(self):
        """The server reads files as they are, and links as they were indexed."""
        class Behind(Model):
            asked = 0

            def into(self, line, category):
                return []   # nor does the line replaced have an end

            def links(self, args):
                if args["line_id"] == noon.id:
                    self.asked += 1
                    raise NoSuchLine(args["line_id"])
                return {**super().links(args), "edges": []}
        for note, words, query in (("n.md", "pear", "apple"), ("m.md", "apple", "apple ferry")):
            nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
            noon = Line("supersedes", words, "stated", "ai", "2026-12-02", None, [nine], note=note)
            prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="m.md")
            model = Behind([nine, noon, prose])
            with self.assertRaises(ca.Moved):
                ca.current_answer(Written(model, None, 10 ** 6), query, ON, waits=(), settle=0)
            self.assertGreater(model.asked, 0)
            self.assertEqual(ask([nine, noon, prose], query)["current"][0]["id"], noon.key)

    def test_a_replacement_told_of_before_the_answer_is_split_by_project_is_not_forgotten(self):
        class Behind(Model):
            titles, asked = {"n.md": "same", "m.md": "same", "o.md": "o"}, 0

            def into(self, line, category):
                return []

            def links(self, args):
                if args["line_id"] == noon.id:
                    self.asked += 1
                    raise NoSuchLine(args["line_id"])
                return {**super().links(args), "edges": []}
        nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ferry ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        noon = Line("supersedes", "apple", "stated", "ai", "2026-12-02", None, [nine], note="o.md")
        prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="o.md")
        model = Behind([nine, ten])
        self.assertEqual(ca.current_answer(model, "apple ferry", ON, waits=(), settle=0)["reason"], "same_name")
        model = Behind([nine, ten, noon, prose])
        with self.assertRaises(ca.Moved):
            ca.current_answer(Written(model, None, 10 ** 6), "apple ferry", ON, waits=(), settle=0)
        self.assertGreater(model.asked, 0)

    def test_a_replacement_that_only_another_project_shows_is_not_missed(self):
        """Only the whole note of another project of the same name shows it."""
        class Behind(Model):
            def into(self, line, category):
                return []

            titles = {"n.md": "same", "m.md": "same"}

            def links(self, args):
                if args["line_id"] == noon.id:
                    raise NoSuchLine(args["line_id"])
                return {**super().links(args), "edges": []}
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        for note, lines in (("m.md", [nine, ten]), ("n.md", [ten, nine])):
            noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [lines[0]], note=note)
            self.assertEqual(ca.current_answer(Behind(lines), "apple", ON, waits=(), settle=0)["reason"], "same_name")
            with self.assertRaises(ca.Moved):
                ca.current_answer(Written(Behind([*lines, noon]), None, 10 ** 6), "apple", ON, waits=(), settle=0)

    def test_letters_the_index_keeps_apart_do_not_hide_a_rival(self):
        """The two notes hold the same word to the comparison, and not to the index."""
        for one, other in (("\ufb05op", "\ufb06op"), ("\u10d0", "\u1c90"), ("\u13ad\u13a0", "\uab7d\uab70"),
                           ("\u10d0b\u10d1", "\u10d0b\u1c91"), ("stop", "\u017ftop"), ("\u0432\u043e\u0434\u0430", "\u0432\u1c82\u0434\u0430"),
                           ("\u03c3\u03bf\u03c6\u03bf\u03c2", "\u03a3\u039f\u03a6\u039f\u03a3")):
            nine = Line("fact", one + " nine", "stated", "ai", "2026-12-01", None, [])
            ten = Line("fact", other + " ten", "stated", "ai", "2026-12-02", None, [], note="m.md")
            self.assertFalse(indexed(one, ten.text) and indexed(other, nine.text), one)
            for query in (one, other):
                self.assertEqual(ask([nine, ten], query)["state"], "disputed", ascii(query))

    def test_all_spellings_are_found_by_one_rule(self):
        """The index finds no part of a word but its start. A line spelled as the index does not
        know must not be found alone where one spelled as asked is not."""
        odd = Line("fact", "pit\u017ftop nine", "stated", "ai", "2026-12-01", None, [])
        even = Line("fact", "pitstop ten", "stated", "ai", "2026-12-02", None, [], note="m.md")
        for query in ("stop", "\u017ftop"):
            self.assertEqual(ask([odd, even], query)["state"], "disputed")
        self.assertEqual(ask([even], "stop")["reason"], "no_evidence")

    def test_a_word_inside_a_longer_one_can_come_to_light(self):
        """The README says so: with a line that has the word itself, whatever that line is worth."""
        nine = Line("fact", "pitstop nine", "stated", "ai", "2026-12-01", None, [])
        self.assertEqual(ask([nine], "stop")["reason"], "no_evidence")
        for words, note, found in (("stop ten", "n.md", True), ("\u017ftop ten", "m.md", True), ("stop ten", "m.md", False)):
            answer = ask([nine, Line("reason", words, "inferred", "ai", "2026-12-02", None, [], note=note)], "stop")
            self.assertEqual([x["id"] for x in answer["current"]], [nine.key] * found, (words, note))

    def test_the_title_of_a_note_not_asked_for_changes_nothing(self):
        """A path is a pattern, and finds it too."""
        class Wide(Model):
            titles = {"n.md": "n", "m.md": "\u017ftop"}

            def search(self, args):
                return super().search({k: v for k, v in args.items() if k != "path"})
        for words, state in (("apple stop nine", "current"), ("apple pitstop nine", "unknown")):   # by the index, not found
            nine = Line("fact", words, "stated", "ai", "2026-12-01", None, [])
            self.assertEqual(ca.current_answer(Wide([nine]), "apple stop", ON, project="n.md", waits=(), settle=0)["state"], state)

    def test_a_long_question_is_asked_in_parts_or_not_at_all(self):
        words = " ".join("\u10d0\u10d1\u10d2\u10d3\u10d4\u10d5\u10d6\u10d7%d" % n for n in range(12))
        self.assertGreater(len(ca.other_spellings(words.split())), 1)
        nine = Line("fact", words, "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", words[:-3] + "\u1c97" + words[-2:], "inferred", "ai", "2026-12-01", None, [], note="m.md")
        self.assertEqual(ask([nine], words)["state"], "current")
        self.assertEqual(ask([nine, ten], words)["state"], "disputed")
        for long in ("\u10d0" * 700, " ".join(["stop"] + ["%dabcdefgh" % n for n in range(120)]), "s" * 4097, "a" * 4097, "apple" + " " * 4092 + "pie", " " * 4096 + "stop"):
            self.assertEqual(ask([Line("fact", long, "stated", "ai", "2026-12-01", None, [])], long)["reason"], "incomplete")

            class Same(Model):
                titles = {"n.md": "same", "m.md": "same"}
            answer = ca.current_answer(Same([nine]), long, ON, project="same", waits=(), settle=0)
            parts = [part["answer"] for part in answer.get("projects", [])] or [answer]
            self.assertEqual({part["reason"] for part in parts}, {"incomplete"})

    def test_a_line_in_another_spelling_is_searched_for_by_date_too(self):
        nine = Line("fact", "\u10d0 nine", "stated", "ai", "2026-12-01", None, [])
        over = Line("fact", "\u1c90 ten", "stated", "ai", "2026-12-02", "2026-12-04", [], note="m.md")
        answer = ask([nine, over], "\u10d0")
        self.assertEqual((answer["state"], [x["id"] for x in answer["previous"]]), ("current", [over.key]))

    def test_a_letter_whose_other_case_came_late_is_not_judged(self):
        """Whether or not this Python knows it: the server can have another Unicode version."""
        for one, other in (("\u0264", "\ua7cb"), ("\u019b", "\ua7dc"), ("\ua7d3", "\ua7d2"), ("\U00016ea0", "\U00016ebb")):
            for query in (one, other):
                nine = Line("fact", "apple %s" % query, "stated", "ai", "2026-12-01", None, [])
                self.assertEqual(ask([nine], "apple " + query)["reason"], "incomplete", ascii(query))
                self.assertEqual(ask([nine], "apple")["state"], "current")

    def test_a_title_too_long_to_search_for_is_not_judged(self):
        class Long(Model):
            titles = {"n.md": "x" * 4097, "m.md": "m"}
        lines = [Line("fact", "apple", "stated", "ai", "2026-12-01", None, [], note=note) for note in ("n.md", "m.md")]
        self.assertEqual(ca.current_answer(Long(lines), "apple", ON, waits=(), settle=0)["reason"], "incomplete")

    def test_a_title_spelled_as_the_index_cannot_find_leaves_the_matter_open(self):
        nine = Line("fact", "apple \u10d0 nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-02", None, [], note="m.md")
        for title, state, reason in (("\u1c90", "unknown", "incomplete"), ("m", "current", None),
                                     ("\u10d0", "disputed", "no_replacement")):
            class Named(Model):
                titles = {"n.md": "n", "m.md": title}
            answer = ca.current_answer(Named([nine, ten]), "apple \u10d0", ON, waits=(), settle=0)
            self.assertEqual((answer["state"], answer["reason"]), (state, reason))
            self.assertEqual(ca.current_answer(Named([nine, ten]), "\u10d0", ON, waits=(), settle=0)["state"], "current")

    def test_a_replacement_by_a_title_too_new_for_the_server_counts_if_it_was_read(self):
        """The line that names it is read, and its pointer is not resolved. Nor is one that means
        another note, or a note there never was, and those do not matter. Neither build leaves the
        path `n` unresolved: that is assumed, to test that the client counts it whatever the reason."""
        nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
        for note, words in (("n.md", "pear"), ("m.md", "apple")):   # seen in the whole note, and in a search hit
            for target, state in (("New", "unknown"), ("Newer", "current"), ("n", "unknown"), (" New\x85", "unknown"), ("New\x1c", "current")):
                noon = pointing(Line("supersedes", words, "stated", "ai", "2026-12-02", None, [], note=note), target, nine)
                prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="m.md")

                class Behind(Model):
                    titles = {"n.md": "New", "m.md": "m"}

                    def named(self, name):
                        return super().named({"New": "nowhere"}.get(name, name))   # as it was indexed

                    def observation(self, at, line):
                        pointer = {"type": "supersedes", "target": target, "line_id": nine.id, "resolved": False}
                        return {**super().observation(at, line), **({"pointers": [pointer]} if line is noon else {})}
                self.assertEqual(ca.current_answer(Behind([nine, noon, prose]), "apple ferry", ON, waits=(), settle=0)["state"], state)

    def test_an_endorsement_by_a_title_too_new_for_the_server_counts_if_it_was_read(self):
        """Of two lines, and only the pointer at the first is resolved. Its note is not read whole. That the
        other is unresolved by the title `New` is an assumption, as no build answers: the client counts it
        whatever the reason."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        guess = Line("reason", "apple pie", "inferred", "ai", "2026-12-01", None, [])
        for target, state in (("New", "unknown"), ("Newer", "current")):
            both = pointing(Line("endorsed", "fig", "stated", "human", "2026-12-02", None, [nine], note="m.md"), target, guess)

            class Behind(Model):
                titles = {"n.md": "New", "m.md": "m"}

                def observation(self, at, line):
                    made = super().observation(at, line)
                    if line is both:
                        made["pointers"].append({"type": "endorses", "target": target, "line_id": guess.id, "resolved": False})
                    return made
            self.assertEqual(ca.current_answer(Behind([nine, guess, both]), "apple", ON, waits=(), settle=0)["state"], state)

    def test_an_endorsement_that_only_another_project_leads_to_counts_if_it_was_read(self):
        """Its pointer at `n` is unresolved by assumption, as no build answers: the client counts it
        whatever the reason."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        guess = Line("reason", "apple pie", "inferred", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        for target, states in (("n", ["current", "unknown"]), ("nowhere", ["current", "current"])):
            both = pointing(Line("endorsed", "fig", "stated", "human", "2026-12-02", None, [ten], note="o.md"), target, guess)

            class Launch(Model):
                titles = {"n.md": "Launch", "m.md": "Launch", "o.md": "o"}

                def observation(self, at, line):
                    made = super().observation(at, line)
                    if line is both:
                        made["pointers"].append({"type": "endorses", "target": target, "line_id": guess.id, "resolved": False})
                    return made
            answer = ca.current_answer(Launch([nine, guess, ten, both]), "apple", ON, project="Launch", waits=(), settle=0)
            self.assertEqual([x["answer"]["state"] for x in answer["projects"]], states)

    def test_a_line_that_ends_before_it_starts_is_no_history(self):
        for end, state in (("2026-12-01", "unknown"), ("2026-12-05", "unknown"), ("2026-12-06", "previous")):
            line = Line("fact", "apple", "stated", "ai", "2026-12-05", end, [])
            answer = ask([line])
            self.assertEqual((answer["state"], len(answer["previous"])), (state, state == "previous"))
            nine = Line("fact", "pear", "stated", "ai", "2026-12-01", None, [])
            noon = Line("supersedes", "apple", "stated", "ai", "2026-12-05", end, [nine])
            self.assertEqual(ask([nine, noon], "pear")["state"], state)

    def test_a_line_replaced_on_its_first_day_held_unless_it_ends_then_itself(self):
        """The server gives one end for both. The words around the date can leave open which it is."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        for end, stale, state in ((None, False, "current"), ("2026-12-05", False, "unknown"), ("2026-12-05", True, "unknown")):
            ten = Line("supersedes", "ten", "stated", "ai", "2026-12-05", end, [nine], stale=stale)
            noon = Line("supersedes", "noon", "stated", "ai", "2026-12-05", None, [ten])
            self.assertIs(ca.writes_end(ten.text), None if stale else bool(end))
            self.assertEqual(ask([nine, ten, noon])["state"], state)

    def test_a_line_is_withdrawn_only_if_it_was_replaced_before_its_first_day(self):
        ten = Line("fact", "apple", "stated", "ai", "2026-12-05", None, [])
        for day, how in (("2026-12-04", "withdrawn"), ("2026-12-05", "replaced"), ("2026-12-06", "replaced")):
            noon = Line("supersedes", "apple", "stated", "ai", day, None, [ten])
            for on in sorted({day, max(day, ten.start), ON}):   # when it is replaced, when both have started, and later
                with self.subTest(day=day, on=on):
                    answer = ca.current_answer(Model([ten, noon]), "apple", on, waits=(), settle=0)
                    self.assertEqual((answer["state"], [x["id"] for x in answer["current"]]), ("current", [noon.key]))
                    self.assertEqual([(x["id"], x["to"], x["ended"]) for x in answer["previous"]],
                                     [(ten.key, None if how == "withdrawn" else day, {"how": how, "on": day})])

    def test_a_far_year_is_a_date_like_another(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        self.assertEqual(ask([nine, Line("supersedes", "noon", "stated", "ai", "9000-01-01", None, [nine])])["state"], "current")
        self.assertEqual(ca.current_answer(Model([nine]), "apple", "9000-01-01", waits=(), settle=0)["state"], "current")

    def test_a_plain_objection_counts_for_the_line_it_names(self):
        """It is not indexed yet, so only the note read whole has it."""
        here = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        there = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [], note="m.md")
        other = "0" * 12
        for row, state in (("[[n#^%s]]", "unknown"), ("[[n#^%s|see #^" + other + "]]", "unknown"), ("[[ n #^%s |x]]", "unknown"),
                           ("[[n.md#dock#^%s]]", "unknown"), ("[[ |x]] [[n#^%s]]", "unknown"),
                           ("[[code://a.b/c/d@abcdef0]] [[n#^%s]]", "unknown"),
                           ("[[n#^" + other + "|#^%s]]", "current"), ("[[m#^%s]]", "current"), ("[[n#^%s0]]", "current"),
                           ("[[n#^%s", "current"), ("[[n#^%s] ]", "current"), ("[[#^%s]]", "current"), ("[[#^" + other + "]] [[n#^%s]]", "unknown"),
                           ("[[#^x]] [[n#^%s]]", "current"), ("[[" + other + "]] [[n#^%s]]", "current"),
                           ("[[m]] [[n#^%s]] code://broken", "current"), ("[[ |x]] src:[[n#^%s]]", "current"),
                           ("[[ |x]] src:[[m]] [[n#^%s]]", "current"),
                           ("[[ |x]] src:[[code://a.b/c/d@abcdef0]] [[n#^%s]]", "unknown"), ("[[ |x]] xsrc:[[n#^%s]]", "unknown"),
                           ("[[ |x]] a\u0345src:[[n#^%s]]", "unknown"), ("[[ |x]] a\u0345src:[[m]] [[n#^%s]]", "unknown"),
                           ("[[code://a.b/c/d@abcdef0]] [[m]] [[n#^%s]]", "current"), ("[[m|code://broken]] [[n#^%s]]", "current"),
                           ("[[m|@abcdef0code://broken]] [[n#^%s]]", "current"), ("[[ |x]] \u00e9src:[[n#^%s]]", "unknown"),
                           ("[[m|code://a//b@abcdef0]] [[n#^%s]]", "unknown"), ("[[m]]code://a.b/c/d@abcdef0 [[n#^%s]]", "current"),
                           ("[[ |x]] code://a.b/c/[[m]]@abcdef0 [[n#^%s]]", "unknown"),
                           ("[[ |x]] code://a.b/c/\x1c[[m]]@abcdef0 [[n#^%s]]", "unknown"),
                           ("[[n#^%s|code://a.b/c/d@" + "a" * 65 + "]]", "unknown"), ("[[n#^%s|code://a.b/c/d@" + "a" * 64 + "]]", "current"),
                           ("[[n#^%s|code://a.b/c/d@abcdef0]]x@" + "a" * 65, "unknown"),
                           ("[[n#^%s|xcode://a.b/c/d@abcdef0]]", "unknown"), ("[[n#^%s|\u0345code://a.b/c/d@abcdef0]]", "unknown"), ("see [[n#^%s]]", "current"),
                           ("[[n]] [[n#^%s]]", "current")):
            plain = Line("fact", "", "stated", "ai", "2026-12-01", None, [])
            plain.text = "- contradicts " + row % here.id

            class Behind(Model):
                def observation(self, at, line):
                    return None if line is plain else super().observation(at, line)

                def read(self, args):
                    body = super().read(args)
                    return {**body, **({"lines": [x for x in body["lines"] if x]} if "lines" in body else {})}
            for lines in ([here, plain], [here, there, plain]):
                answer = ca.current_answer(Behind(lines), "apple", ON, project="n.md", waits=(), settle=0)
                self.assertEqual(answer["state"], state, row)

    def test_an_answer_that_was_never_right_until_an_edit_is_indexed(self):
        """The limit that the README names, on the original server only. The edit gives o.md the title `n`, which
        takes the endorsement away, and removes the line that disputed the answer. The client never reads o.md."""
        nine = Line("fact", "apple nine", "inferred", "ai", "2026-12-01", None, [], note="dir/n.md")
        gone = Line("fact", "apple twelve", "stated", "ai", "2026-12-01", None, [], note="o.md")
        seal = pointing(Line("endorsed", "apple check", "stated", "human", "2026-12-02", None, [], note="m.md"), "n", nine)
        self.assertEqual(self.around_an_edit("apple", [nine, gone, seal], {"dir/n.md": "North", "m.md": "Review", "o.md": "N"}, {"o.md": "n"}, gone=[gone]),
                         [("disputed", "no_replacement", {nine.key, gone.key}), ("current", None, {nine.key}), self.NOTHING_SURE])

    def test_an_edit_not_yet_indexed_can_be_missed(self):
        """A limit that the README names, for no tool says that the links are older than the text.
        A plain objection in a note that is read whole is seen all the same."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        for note, takes, state in (("n.md", 5, "unknown"), ("n.md", 9, "unknown"), ("m.md", 5, "unknown"), ("m.md", 9, "current")):
            plain = Line("fact", "", "stated", "ai", "2026-12-01", None, [], note=note)
            plain.text = "- contradicts [[n#^%s]]" % nine.id

            class Behind(Model):
                indexed = False

                def observation(self, at, line):
                    return None if line is plain else super().observation(at, line)

                def read(self, args):
                    body = super().read(args)
                    return {**body, **({"lines": [x for x in body["lines"] if x]} if "lines" in body else {})}

                def links(self, args):
                    body = super().links(args)
                    if self.indexed:
                        end = {k: v for k, v in self.loc(plain).items() if k != "line_id"}
                        body["edges"].append({"name": "contradicts", "from": end, "to": self.loc(nine)})
                    return body

                def sleep(self, seconds):
                    self.indexed = self.indexed or seconds >= takes
            sleep, model = ca.time.sleep, Behind([nine, plain])
            ca.time.sleep = model.sleep
            try:
                self.assertEqual(ca.current_answer(model, "apple", ON, waits=(0,))["state"], state)
            finally:
                ca.time.sleep = sleep

    def test_an_edit_before_the_question_is_in_the_answer_once_it_has_settled(self):
        """Whatever the server tells wrongly until then, both parts of the first time included."""
        class Indexing:
            def __init__(self, stale, now):
                self.model, self.now = stale, now

            def call(self, tool, args):
                return self.model.call(tool, args)

            def sleep(self, seconds):
                slept.append(seconds)
                if seconds == 7:
                    self.model = self.now
        wrong, sleep = 0, ca.time.sleep
        for _ in range(VAULTS // 10):
            lines = random_vault(self.rng)
            stale, now, slept = lines[:-1], Model(lines), []
            client = Indexing(Model(stale), now)
            ca.time.sleep = client.sleep
            try:
                answer = ca.current_answer(client, "apple", ON, waits=(0,), settle=7)
            finally:
                ca.time.sleep = sleep
            self.assertEqual(answer, ask(lines))
            wrong += answer != ask(stale)
            self.assertEqual(slept[0], 7)
        self.assertGreater(wrong, VAULTS // 100)

    def test_a_relation_of_a_plain_line_leaves_the_matter_open(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])

        class Plain(Model):
            def links(self, args):
                body = super().links(args)
                loc = {k: v for k, v in self.loc(nine).items() if k != "line_id"}
                body["edges"].append({"name": name, "from": {**loc, "lines": [9, 9]}, "to": self.loc(nine)})
                return body
        for name, state in (("supersedes", "unknown"), ("contradicts", "unknown"), ("endorses", "current")):
            self.assertEqual(ca.current_answer(Plain([nine]), "apple", ON, waits=(), settle=0)["state"], state)

    def test_the_index_can_miss_a_word_of_a_title(self):
        nine = Line("fact", "c\u00f3op nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "c\u00f3op MyCo-op ten", "stated", "ai", "2026-12-02", None, [])

        class Shop(Model):
            titles = {"n.md": "MyCo-op", "m.md": "m"}

            def search(self, args):
                if args["query"] == "co-op":
                    return {"hits": [], "more": False, "vaults": ["org"]}
                return {**super().search({**args, "query": "c\u00f3op"}), "more": False}
        self.assertEqual(ca.current_answer(Shop([nine, ten]), "c\u00f3op co-op", ON, waits=(), settle=0)["reason"], "incomplete")

    def test_a_later_search_must_tell_the_same_of_a_line_read_before(self):
        old = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "noon", "stated", "ai", "2026-12-02", None, [old])
        beside = Line("reason", "apple", "inferred", "ai", "2026-12-01", None, [], note="m.md")

        class Other(Model):
            """The search for the title of n.md finds the replacement too, and calls it a guess."""
            def search(self, args):
                body = super().search(args)
                for hit in body["hits"] if args["query"] == "n" else []:
                    if hit["loc"].get("line_id") == noon.id:
                        change(self, hit)
                return body

        def guess(model, hit):
            hit["line"]["provenance"] = "inferred"

        def replaced(model, hit):
            hit["superseded_by"] = [model.loc(old)]
        lines = [old, noon, beside]
        self.assertEqual(ask(lines)["state"], "current")
        for change in (guess, replaced):
            with self.assertRaises(ca.Moved):
                ca.current_answer(Other(lines), "apple", ON, waits=(), settle=0)

    def test_the_order_of_a_receipt_does_not_depend_on_copies(self):
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        seen = [Line("endorsed", word, "stated", "human", "2026-12-02", None, [guess]) for word in ("fig", "plum")]
        want = [{"id": x.key, "actor": "human"} for x in seen]
        for again in ((), seen[:1], seen):
            self.assertEqual(ask([guess] + seen, again=again)["current"][0]["endorsed_by"], want)

    def test_the_path_of_a_search_is_within_its_limits(self):
        for note, want in (("a/b.md", "a/b.md"), ("d/" * 64 + "a.md", "/".join("d" * 64)),
                           (("e" * 200 + "/") * 6 + "a.md", "/".join(["e" * 200] * 5))):
            self.assertEqual(ca.within({"note": note}), want)

    def test_the_title_of_another_note_does_not_count(self):
        loc = {"vault": "org", "note": "a*.md", "checksum": "x"}   # which as a pattern matches both

        class Both:
            def call(self, tool, args):
                if tool == "read":
                    return True, {"loc": {**loc, "lines": [1, 1]}, "text": "# A\n", "truncated": False}
                return True, {"hits": [{"loc": {**loc, "note": name}} for name in names if args["query"] != "\ufffd"], "more": False, "vaults": ["org"]}
        for names, want in ((["ab.md"], False), (["ab.md", "a*.md"], True)):
            self.assertIs(ca.Reader(Both()).in_title(loc, "north"), want)

    def test_a_line_of_many_links_is_read_at_once(self):
        """Time grows with the length of the line, not with its square."""
        for part, count in (("[[t]]", 13000), ("[[t]] code://a/b@abcdef0 ", 2600), ("code://", 9000), ("code://a@abcdef0", 4000), ("src:[[t#^", 7000)):
            before = time.process_time()
            links = list(ca.links_of("- [fact] " + part * count))
            self.assertEqual(len(links), count if "[[t]]" in part else 0)
            self.assertLess(time.process_time() - before, 2, part)

    def test_a_name_is_trimmed_as_the_server_trims_it(self):
        links = [(name, at) for name, at, _, _ in ca.links_of("[[\x1cn#^0123456789ab]] [[\u2003n\x85|x]] [[ n #^0123456789ab ]] [[\x1c]] [[\u3000]]")]
        self.assertEqual(links, [("\x1cn", "0123456789ab"), ("n", None), ("n", "0123456789ab"), ("\x1c", None)])
        loc = {"vault": "org", "note": "dir/\x1cn.md", "checksum": "x"}

        class One:
            def call(self, tool, args):
                return True, {"loc": {**loc, "note": args["note"], "lines": [1, 1]}, "text": "# Dispatch\n", "truncated": False}
        self.assertEqual([ca.Reader(One()).may_mean(name, loc) for name in ("\x1cn", "n", " \x1cn ")], [True, False, True])

        self.assertEqual([ca.Reader(One()).may_mean(name, {**loc, "note": "n.md"}) for name in ("./ n", "./ n # x", "n#", " n ", "./#n")],
                         [False, True, True, True, False])
        for space, any_ in ((" ", True), ("\x85", True), ("\u3000", True), ("\x1c", False), ("\x1f", False)):
            self.assertEqual(bool(list(ca.plain_pointers(space + "- contradicts [[n#^0123456789ab]]"))), any_)
            self.assertEqual(ca.line_id("- a" + space) == ca.line_id("- a"), any_)

    def test_a_letter_that_only_another_unicode_version_has_leaves_a_citation_open(self):
        for before, sure in ((" ", True), ("a", True), ("\u00e9", False), ("\u0345", False), ("\U00016ea0", False)):
            [(_, _, cites, known)] = ca.links_of("- [fact] apple %ssrc:[[Radio#^0123456789ab]]" % before)
            self.assertEqual((cites, known), (before != "a", sure))

    def test_what_was_read_of_a_note_too_long_to_read_counts(self):
        """In the answer of another project of the same name. That the pointer at `same` is unresolved
        is an assumption, as no build answers: the client counts it whatever the reason."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        typed = pointing(Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, []), "same", ten)
        plain = with_text(Line("fact", "", "stated", "ai", "2026-12-01", None, []), "- contradicts [[same#^%s]]" % ten.id)
        rest = [Line("fact", "fig %d" % n, "stated", "ai", "2026-12-01", None, []) for n in range(60)]

        class Same(Model):
            titles = {"n.md": "same", "m.md": "same"}

            def observation(self, at, line):
                pointer = {"type": "supersedes", "target": "same", "line_id": ten.id, "resolved": False}
                return {**super().observation(at, line), **({"pointers": [pointer]} if line is typed else {})}
        size, ca.NOTE_LINES = ca.NOTE_LINES, 2
        try:
            for more, state in (([], "current"), ([typed], "unknown"), ([plain], "unknown")):
                answer = ca.current_answer(Same([nine, *more, ten, *rest]), "apple", ON, project="same", waits=(), settle=0)
                parts = {part["note"]: part["answer"] for part in answer["projects"]}
                self.assertEqual((parts["n.md"]["reason"], parts["m.md"]["state"]), ("incomplete", state))
        finally:
            ca.NOTE_LINES = size

    def test_a_line_counts_whatever_the_call_that_showed_it(self):
        """The line 120 is only in the last page that may be read, which is cut short, and the line 50
        only in what is read for the title."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        plain = with_text(Line("fact", "", "stated", "ai", "2026-12-01", None, []), "- contradicts [[same#^%s]]" % ten.id)
        rest = [Line("fact", "fig %d" % n, "stated", "ai", "2026-12-01", None, []) for n in range(150)]
        size, pages, ca.NOTE_LINES = ca.NOTE_LINES, ca.MAX_PAGES, 2
        try:
            for at, ca.MAX_PAGES, one in ((120, 60, [119, 120]), (50, 20, [1, 100])):
                shown = []

                class Cut(Model):
                    titles = {"n.md": "same", "m.md": "same"}

                    def read(self, args):
                        body = super().read(args)
                        if body["loc"]["note"] == "n.md" and plain.text in body["text"]:
                            shown.append(body["loc"]["lines"])
                            return {**body, "cut": True} if at == 120 else body
                        return body
                for lines, state in (([nine, *rest], "current"), ([nine, *rest[:at - 3], plain, *rest[at - 3:]], "unknown")):
                    answer = ca.current_answer(Cut([*lines, ten]), "apple", ON, project="same", waits=(), settle=0)
                    self.assertEqual([(part["note"], part["answer"]["state"]) for part in answer["projects"]],
                                     [("m.md", state), ("n.md", "unknown")])
                self.assertEqual(shown, [one, one])   # as all is worked out twice
        finally:
            ca.NOTE_LINES, ca.MAX_PAGES = size, pages

    def test_a_replacement_shown_without_its_details_counts(self):
        """The title of m.md is read, and it holds no match. The server is assumed not to find the line
        by `same`, which no build answers: the client counts it whatever the reason."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        for target, words, state in (("same", "", "unknown"), ("other", "", "current"), ("same", "`code` ", "unknown")):
            noon = with_text(Line("supersedes", "", "stated", "ai", "2026-12-02", None, [], note="m.md"),
                             "- [supersedes] %spear [[%s#^%s]] #stated (by:ai 2026-12-02) (2026-12-02)" % (words, target, nine.id))

            class Same(Model):
                titles = {"n.md": "same", "m.md": "same"}

                def observation(self, at, line):
                    pointer = {"type": "supersedes", "target": target, "line_id": nine.id, "resolved": False}
                    return {**super().observation(at, line), **({"pointers": [pointer]} if line is noon else {})}
            answer = ca.current_answer(Same([nine, noon]), "apple", ON, project="same", waits=(), settle=0)
            self.assertEqual({part["note"]: part["answer"]["state"] for part in answer["projects"]},
                             {"n.md": state, "m.md": "unknown"})

    def test_what_the_last_answer_reads_counts_in_the_first(self):
        """Three projects of one name. The third shows an endorsement of a line like that of the second,
        which then reads p.md to see which is meant, and there is an objection to that of the first."""
        a, b, c = (Line("fact", "apple " + note, "stated", "ai", "2026-12-01", None, [], note=note + ".md") for note in "abc")
        twin = copy.copy(b)
        twin.note = "p.md"
        seal = with_text(Line("endorsed", "", "stated", "human", "2026-12-02", None, [twin], note="c.md"),
                         "- [endorsed] fig [[paper#^%s]] [[p.md#^%s]] #stated (by:human 2026-12-02) (2026-12-02)" % (b.id, b.id))
        rest = [Line("fact", "fig %d" % n, "stated", "ai", "2026-12-01", None, [], note="c.md") for n in range(120)]
        for target, state in ((a.id, "unknown"), ("0" * 12, "current")):
            plain = with_text(Line("fact", "", "stated", "ai", "2026-12-01", None, [], note="p.md"), "- contradicts [[a#^%s]]" % target)

            class Three(Model):
                titles = {"a.md": "same", "b.md": "same", "c.md": "same", "p.md": "paper"}

                def observation(self, at, line):
                    names = [{"type": "endorses", "target": name, "line_id": b.id, "resolved": True} for name in ("paper", "p.md")]
                    return {**super().observation(at, line), **({"pointers": names} if line is seal else {})}
            answer = ca.current_answer(Three([a, b, c, twin, plain, *rest, seal]), "apple", ON, project="same", waits=(), settle=0)
            self.assertEqual([(part["note"], part["answer"]["state"]) for part in answer["projects"]],
                             [("a.md", state), ("b.md", "current"), ("c.md", "current")])

    def test_what_a_check_of_pointers_reads_is_checked_against_too(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        twin = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [], note="m.md")
        seal = Line("endorsed", "fig", "stated", "human", "2026-12-02", None, [twin])
        for target, full in ((seal.id, True), ("0" * 12, False)):
            plain = with_text(Line("fact", "", "stated", "ai", "2026-12-01", None, []), "- contradicts [[n#^%s]]" % target)
            model = Model([nine, twin, seal, plain])
            reader = ca.Reader(model)
            reader.line(model.loc(nine))
            reader.whole(model.loc(nine))
            reader.check_ends()
            self.assertEqual(reader.full, full)

    def test_a_pointer_that_a_check_of_pointers_shows_is_checked_too(self):
        """The endorsement is of the equal line in o.md. To see that it is read, and then the first row of
        o.md for the two names that it has for it. In that row there is a replacement, by a name that is not resolved."""
        nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
        twin = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [], note="o.md")
        lead = Line("endorsed", "apple", "stated", "ai", "2026-12-02", None, [twin], note="m.md")
        lead = pointing(lead, "o.md", twin)
        prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="m.md")
        for target, state in (("new", "unknown"), ("nowhere", "current")):
            noon = pointing(Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [], note="o.md"), target, nine)

            class Three(Model):
                titles = {"n.md": "new", "m.md": "m", "o.md": "o"}

                def search(self, args):   # a path is a pattern, and finds the others too
                    return super().search({k: v for k, v in args.items() if k != "path"})

                def observation(self, at, line):
                    pointer = {"type": "supersedes", "target": target, "line_id": nine.id, "resolved": False}
                    both = [{"type": "endorses", "target": name, "line_id": twin.id, "resolved": True} for name in ("o", "o.md")]
                    shown = [pointer] if line is noon else both if line is lead else None
                    return {**super().observation(at, line), **({"pointers": shown} if shown else {})}
            answer = ca.current_answer(Three([nine, noon, twin, lead, prose]), "apple ferry", ON, project="n.md", waits=(), settle=0)
            self.assertEqual(answer["state"], state)

    def test_all_that_is_read_counts_except_the_text_of_a_source(self):
        """Contract 4.4: no line of a source is a relation or an observation."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        for note, full in (("m.md", True), ("sources/m.md", False), ("sourcesm.md", True)):
            loc = {"vault": "org", "note": note, "checksum": "x"}

            class One(Model):
                def call(self, tool, args):
                    if args.get("note") != note:
                        return super().call(tool, args)
                    return True, {"loc": {**loc, "lines": [1, 1]}, "text": "# M\n- contradicts [[n#^%s]]\n" % nine.id, "truncated": False}
            model = One([nine])
            reader = ca.Reader(model)
            reader.line(model.loc(nine))
            self.assertEqual(reader.written_title(loc), "M")
            reader.check_ends()
            self.assertEqual(reader.full, full, note)

    def test_a_line_told_of_in_two_ways_counts_in_both(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        model = Model([nine])
        reader = ca.Reader(model)
        reader.line(model.loc(nine))
        for resolved in (False, True):   # and the index learns of the name in between
            pointer = {"type": "supersedes", "target": "n", "line_id": nine.id, "resolved": resolved}
            made = {**model.observation(1, nine), "pointers": [pointer]}
            reader.client = type("Once", (), {"call": lambda self, tool, args: (True, {"lines": [made]})})()
            reader.ask("read", {})
        reader.client = model
        reader.check_ends()
        self.assertTrue(reader.full)

    def test_what_any_answer_tells_of_a_line_must_be_what_was_read_of_it(self):
        """Even if only another reader was told, before or after the line was read."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        over = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [over], note="m.md")
        model = Model([nine, over, noon])
        seal, here, read = model.loc(noon), model.loc(nine), {"note": "n.md", "vault": "org"}
        plain, hit = model.read(read), next(h for h in model.search({"query": "nine"})["hits"] if "line" in h)
        full = model.read({**read, "verbosity": "detailed"})["lines"][0]
        edge = {"from": seal, "to": here, "by": {"actor": "ai", "kind": "ai"}}
        also = plain["superseded"] + [{"line": 1, "by": [seal]}]
        code = [{"anchor": "code://a/b/c@abcdef0", "drift": "none"}]
        for told in ({**plain, "superseded": also}, {**plain, "superseded": []}, {"lines": [{**full, "anchors": code}]},
                     {**plain, "lines": [{**full, "author": {**full["author"], "kind": "human"}}]},
                     {"hits": [{**hit, "superseded_by": [seal]}]}, {"hits": [{**hit, "line": {**hit["line"], "provenance": None}}]},
                     {**plain, "lines": [{**full, "category": "reason"}]}, {**plain, "lines": [{**full, "superseded_by": [seal]}]},
                     {"edges": [{**edge, "name": "supersedes"}]}, {"edges": [{**edge, "name": "contradicts"}]},
                     {"edges": [{**edge, "name": "endorses"}]},
                     {"edges": [{**edge, "name": "supersedes", "to": model.loc(over), "by": {"actor": "bob", "kind": "ai"}}]},
                     *(alike := (plain, {"hits": [hit]}, {**plain, "lines": [full]}))):
            fine = told in alike
            for first in (True, False):
                one = ca.Reader(model)
                other = ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), one)
                if first:
                    other.ask("read", {})
                one.read_all(map(model.loc, (nine, over, noon)))
                if not first:
                    other.ask("read", {})
                try:
                    one.check_ends()
                    self.assertTrue(fine, told)
                except ca.Moved:
                    self.assertFalse(fine, told)

    def test_what_is_told_of_a_replaced_line_must_fit_the_line_that_replaces_it(self):
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        other = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [])
        model = Model([nine, noon, other])
        plain = model.read({"note": "n.md"})
        two = [{"line": 1, "by": [model.loc(noon)]}, {"line": 2, "by": [model.loc(noon)]}]
        for told, fine in ((plain, True), ({**plain, "superseded": two}, False), ({**plain, "superseded": []}, False)):
            reader = ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})())
            reader.ask("read", {})
            reader.client = model
            reader.line(model.loc(noon))   # and not the others
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_an_objection_by_a_plain_line_counts_whoever_was_told(self):
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        model = Model([nine])
        for name, full in (("contradicts", True), ("supersedes", True), ("endorses", False)):
            edge = {"name": name, "from": {"vault": "org", "note": "m.md", "checksum": model.checksums["m.md"]}, "to": model.loc(nine)}
            one = ca.Reader(model)
            one.line(model.loc(nine))
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, {"edges": [edge]})})(), one).ask("links", {})
            one.check_ends()
            self.assertEqual(one.full, full)

    def test_the_replacements_of_a_line_are_told_of_one_by_one(self):
        """A replacement written twice is in the list twice, in the order of the notes."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        both = [Model([nine, noon], [noon]).loc(noon, at) for at in (1, 2)]
        model = Model([nine, noon], [noon])
        for by, fine in ((both, True), (both[1:], False), (both[:1], False), (both[::-1], False)):
            told = {**model.read({"note": "n.md"}), "superseded": [{"line": 1, "by": by}]}
            one = ca.Reader(model)
            one.line(model.loc(nine))
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), one).ask("read", {})
            if fine:
                one.check_ends()
            else:
                self.assertRaises(ca.Moved, one.check_ends)
        edges = model.links({"note": "n.md", "line_id": nine.id})["edges"]
        for told, fine in ((edges, True), ([{**edges[0], "from": {**both[0], "lines": [3, 3]}}], False)):
            one = ca.Reader(model)
            one.line(model.loc(nine))
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, {"edges": told})})(), one).ask("links", {})
            if fine:
                one.check_ends()
            else:
                self.assertRaises(ca.Moved, one.check_ends)
        # the links of either line leave one out, and what is told of a line that is not read
        for lines, less in (((nine,), nine), ((nine, noon), noon)):
            model.links = lambda args: {"more": False, "vaults": ["org"], "edges": edges[:1 if args["line_id"] == less.id else 2]}
            with self.assertRaises(ca.Moved):
                reader = ca.Reader(model)
                reader.read_all(map(model.loc, lines))
                reader.check_ends()
        del model.links
        third = {**both[0], "lines": [3, 3]}
        for by, fine in ((both, True), ([*both, third], False), (both[::-1], False), (both[:1], False)):
            reader = ca.Reader(model)
            reader.line(model.loc(noon))
            told = {**model.read({"note": "n.md"}), "superseded": [{"line": 1, "by": by}]}
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), reader).ask("read", {})
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_the_model_knows_lines_and_words_as_the_contract_has_them(self):
        nine = "- [fact] apple ferry #stated"
        for end, same in ((" ", True), ("\x85", True), ("\u3000", True), ("\x1c", False), ("\x1d", False), ("\x1e", False), ("\x1f", False)):
            self.assertEqual((id_of(nine + end) == id_of(nine), ca.line_id(nine + end) == ca.line_id(nine)), (same, same))
        line = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
        for query in ("apple\x01ferry", "\x7fferry\x9f apple", "apple\u3000ferry"):
            self.assertEqual(ask([line], query)["state"], "current")
            self.assertEqual(Truth([line]).may_answer(query), [line])

    def test_the_index_never_has_a_sign_that_it_is_asked_for(self):
        for sign, found in (("\u24d0", False), ("\U0001f170", False), ("\u0345", False), ("\u093e", False), ("\u0e4d", False), ("\u05b0", False),
                            *((chr(c), False) for c in [*range(0x19b0, 0x19c1), 0x19c8, 0x19c9, 0x1cf2, 0x1cf3]), ("\u1cf3\u093e", False), ("\u0301", True), ("\u2603", True), ("q\u24d0q", True), ("\u1980\u19b0", True),
                            ("\u19b0\u19b1", False), ("\u19b0\u19b0", False), ("\u19c8\u1cf2\u19c8", False)):
            line = Line("fact", sign, "stated", "ai", "2026-12-01", None, [])
            model = Model([line])
            self.assertEqual([hit["loc"] for hit in model.search({"query": sign})["hits"]], [model.loc(line)] * found, ascii(sign))
            self.assertEqual(ask([line], sign)["state"], "current")   # which is searched for another way

    def test_the_model_looks_for_a_part_of_the_words_in_whole_notes(self):
        lines = [Line("fact", words, "stated", "ai", "2026-12-01", None, []) for words in ("apple nine", "pitstop ten")]
        model = Model(lines)
        body = model.search({"query": "apple stop"})
        self.assertEqual((body["match"], [(hit["loc"], hit["matched"]) for hit in body["hits"]]), ("partial", [(model.loc(x), 1) for x in lines]))
        for query in ("apple apple stop", "stop Apple STOP"):   # a word counts once
            self.assertEqual([model.search({"query": query})["words"]] + [hit["matched"] for hit in model.search({"query": query})["hits"]], [2, 1, 1])
        snow = Line("fact", "\u2603 nine", "stated", "ai", "2026-12-01", None, [])
        for more, found in ((lines, 0), ([*lines, Line("reason", "fig", "stated", "ai", "2026-12-01", None, [])], 2)):
            hits = Model([snow, *more]).search({"query": "\u2603 fig"})["hits"]   # a sign makes no note one to look in
            self.assertEqual(len(hits), found)
        for query, found in (("n-fact fig", 0), ("xn-fact fig", 1)):   # nor do the title `n` and the text together
            hits = Model([Line("fact", "xn-fact nine", "stated", "ai", "2026-12-01", None, [])]).search({"query": query})["hits"]
            self.assertEqual(len(hits), found, query)
        class Prose(Model):
            def head(self, note):
                return super().head(note) + ["ferry", ""] * (note == "n.md")
        hits = Prose([lines[0]]).search({"query": "apple ferry"})["hits"]   # a word in the text of the note counts
        self.assertEqual([(hit["loc"]["lines"], "matched" in hit) for hit in hits], [([3, 3], False)])
        for front, prose, whole in ((["---", "topic: ferry", "---"], [], False), (["---", "topic: ferry", "..."], [], False),
                                    (["---", "topic: ferry", "---"], ["f\u00e9rry"], True), ([], ["f\u00e9rry"], False),
                                    (["---", "topic: ferry"], [], True), (["", "---", "topic: ferry", "---"], [], True)):
            class Front(Model):   # the index has no word of the frontmatter, and the comparison reads those rows too
                def head(self, note):
                    return (front + super().head(note) + prose) * (note == "n.md")
            hits = Front([lines[0]]).search({"query": "apple ferry"})["hits"]
            self.assertEqual([(hit["loc"]["lines"], "matched" in hit) for hit in hits], [([len(front + prose) + 1] * 2, not whole)], (front, prose))
        ring = [Line("fact", words, "stated", "ai", "2026-12-01", None, [], note=note) for words, note in (("apple \u20dd", "n.md"), ("apple", "m.md"))]
        body = Model(ring).search({"query": "apple \u20dd"})   # not as the servers: both find the first of them whole (see for_index)
        self.assertEqual((body.get("match"), sorted((hit["loc"]["note"], hit["matched"]) for hit in body["hits"])), ("partial", [("m.md", 1), ("n.md", 2)]))
        for title, found in (("pineapple", 0), ("apple", 1)):   # of a note without lines
            model = Model([])
            model.titles = {"n.md": title, "m.md": "m"}
            self.assertEqual(len(model.search({"query": "apple fig"})["hits"]), found, title)

    def test_only_the_relations_that_the_server_knows_count(self):
        """`superseded` is an older name of a category. As a plain relation it does nothing."""
        for name, any_ in (("supersedes", True), ("contradicts", True), ("superseded", False), ("mentions", False)):
            self.assertEqual(bool(list(ca.plain_pointers("- %s [[n#^0123456789ab]]" % name))), any_, name)

    def test_a_copy_known_only_from_a_link_points_at_the_same(self):
        """An endorsement is written twice, and only a link to the first of them shows that one, or
        a list of what is replaced."""
        nine = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        seal = Line("endorsed", "fine", "stated", "human", "2026-12-02", None, [nine], note="m.md")
        both = Model([nine, seal], [seal])

        class Less(Model):
            def links(self, args):
                body = super().links(args)
                return {**body, "edges": [e for e in body["edges"] if e["from"]["lines"] != [1, 1] or e["from"]["note"] != "m.md"]}
        for kind, fine in ((Model, True), (Less, False)):
            reader = ca.Reader(kind([nine, seal], [seal]))
            reader.read_all([both.loc(nine), both.loc(seal, 2)])
            mention = {"name": "mentions", "from": {**both.loc(nine), "lines": [1, 1]}, "to": both.loc(seal, 1)}
            for loc in ca.locations(mention):
                reader.same(loc)
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)
        later = Line("supersedes", "pear", "stated", "human", "2026-12-20", None, [seal])

        def second(kind):
            """Its links lead to the second copy, so that they do not show the first."""
            class Second(kind):
                def links(self, args):
                    body = super().links(args)
                    return {**body, "edges": [{**e, "to": self.loc(seal, 2)} if e["to"]["note"] == "m.md" else e for e in body["edges"]]}
            return Second
        for kind, fine in ((second(Model), True), (second(Less), False)):
            reader = ca.Reader(kind([nine, seal, later], [seal]))
            reader.read_all([reader.client.loc(nine), reader.client.loc(seal, 2)])
            reader.seen.pop((seal.key, 1), None)   # the links of a copy show each copy that has some
            reader.ask("read", {"note": "m.md"})
            self.assertNotIn((seal.key, 1), reader.seen)
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_an_anchor_ends_with_its_commit(self):
        for before, sure in (("", True), ("_", True), ("(", True), ("a", False), ("7", False), ("\u00e9", False)):   # glued to a letter
            self.assertEqual([ok for _, _, ok in ca.anchors_in("x %scode://a/b/c@abcdef0" % before)], [sure], before)
        for commit, sure in (("abcdef0", True), ("abcdef012345", True), ("a" * 64, True), ("a" * 65, False), ("1234567@abcdef0", False)):
            for after in (", y", "@x y", "@abcdef y"):
                row = "x code://a/b/c@%s%s" % (commit, after)
                self.assertEqual([(row[at:end], ok) for at, end, ok in ca.anchors_in(row)], [("code://a/b/c@" + commit, sure)])

    def test_nothing_told_of_a_row_is_passed_over(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine])
        model = Model([nine, noon])
        body = model.read({"note": "n.md"})
        body["text"] += "\n"   # and a row with nothing on it
        by = body["superseded"][0]["by"]
        for lists, fine in (([(1, by)], True), ([(1, by), (3, by)], False), ([(1, by), (9, by)], False), ([(0, by), (1, by)], False),
                            ([(1, []), (1, by)], False)):
            for text in (body["text"], body["text"].rstrip("\n")):   # which ends with a line or without
                told = {**body, "text": text, "superseded": [{"line": at, "by": one} for at, one in lists]}
                reader = ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})())
                if fine:
                    reader.ask("read", {})
                else:
                    self.assertRaises(ca.Moved, reader.ask, "read", {})
        for row, lines, fine in (("- [fact] a", [1, 1], True), ("  - [f x]  a", [1, 1], True), ("- a [fact] b", [1, 1], False), ("- [x] a", [1, 1], False),
                                 ("- [X] a", [1, 1], False), ("- [-] a", [1, 1], False), ("- [ ] a", [1, 1], False), ("- [] a", [1, 1], False),
                                 ("- [fact]a", [1, 1], False), ("- [fact] ", [1, 1], False), ("- [fact] a", [1, 0], False)):
            told = {"loc": {**body["loc"], "lines": lines}, "text": row + "\n", "superseded": [{"line": 1, "by": by}]}
            reader = ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})())
            if fine:
                reader.ask("read", {})
            else:
                self.assertRaises(ca.Moved, reader.ask, "read", {})
        told = {**body, "loc": {**body["loc"], "lines": [1, 9]}, "superseded": [{"line": 7, "by": by}]}   # fewer rows than it says
        self.assertRaises(ca.Moved, ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})()).ask, "read", {})
        texts = [{"loc": {**body["loc"], "lines": [1, 1]}, "text": text} for text in ("- [fact] a\n", "- [fact] b\n")]
        for told in (texts, texts[::-1]):   # nor two texts, whichever came last
            reader = ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told[args["n"]])})())
            reader.ask("read", {"n": 0})
            reader.ask("read", {"n": 0})
            self.assertRaises(ca.Moved, reader.ask, "read", {"n": 1})
        other = {**model.loc(noon), "line_id": "0" * 12}   # a place has one line
        fig = Line("fact", "fig", "stated", "ai", "2026-12-01", None, [])
        third = {**Model([nine, noon, fig]).loc(fig), "line_id": "0" * 12}
        for locs, read, fine in (([model.loc(noon)], True, True), ([model.loc(noon), other], False, False), ([third], True, False)):
            reader = ca.Reader(Model([nine, noon, fig]))
            for loc in locs:
                reader.same({**loc, "checksum": reader.client.checksums["n.md"]})
            if read:   # its text alone
                reader.ask("read", {"note": "n.md"})
            if fine:
                self.assertEqual(reader.known_places()["org:n.md", 2], noon.key)
            else:
                self.assertRaises(ca.Moved, reader.known_places)
        for told, fine in (([model.loc(noon)], True), ([model.loc(noon), other], False), ([other, model.loc(noon)], False), ([other], False)):
            reader = ca.Reader(model)
            for loc in told:
                reader.same(loc)
            reader.whole(model.loc(nine))
            if fine:
                reader.check_whole()
            else:
                self.assertRaises(ca.Moved, reader.check_whole)

    def test_a_whole_note_has_each_line_that_a_list_shows(self):
        """One copy is missing from the lines of the note, and not from its text or from the list."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")

        class Less(Model):
            def read(self, args):
                body = super().read(args)
                return {**body, "lines": [x for x in body.get("lines", []) if x["loc"]["lines"] != [2, 2]]}
        for kind, fine in ((Model, True), (Less, False)):
            model = kind([nine, noon], [nine])
            if fine:
                answer = ca.current_answer(model, "pear", ON, waits=(), settle=0)
                self.assertEqual([len(x["copies"]) for x in answer["previous"]], [1])
            else:
                self.assertRaises(ca.Moved, ca.current_answer, model, "pear", ON, waits=(), settle=0)

    def test_all_answers_list_the_same_replacements_of_a_line(self):
        """Also of one that is only shown."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        two = [Line("supersedes", words, "stated", "ai", "2026-12-02", None, [nine], note="m.md") for words in ("pear", "fig")]
        model = Model([nine, *two])
        by = [model.loc(each) for each in two]
        for other, fine in ((by, True), (by[:1], False)):
            reader = ca.Reader(model)
            reader.line(by[0])
            for each in (by, other):
                told = {**model.read({"note": "n.md"}), "superseded": [{"line": 1, "by": each}]}
                ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), reader).ask("read", {})
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_each_copy_of_a_line_points_at_what_it_points_at(self):
        """The second copy is missing from the links and the lists, and is shown only by itself."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        one, both = Model([nine, noon]), Model([nine, noon], [noon])
        one.rows = both.rows   # no server: a model that shows the second copy in the text and nowhere else
        for read in ((nine,), (nine, noon)):
            for model, fine in ((both, True), (one, False)):
                model.checksums = both.checksums
                reader = ca.Reader(model)
                reader.read_all(map(model.loc, read))
                ca.Reader(both, reader).ask("read", {"note": "m.md", "verbosity": "detailed"})
                if fine:
                    reader.check_ends()
                else:
                    self.assertRaises(ca.Moved, reader.check_ends)

    def test_a_list_names_each_copy_of_a_replacing_line_that_was_only_shown(self):
        """A note shows a second copy of a line that replaces another, and the list of what is replaced
        names only the first. Neither line is read by itself, only a third. The Rust build tells so of a
        copy that was written and is not indexed yet, with the new checksum in both answers."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        fig = Line("fact", "fig", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        one, both = Model([nine, fig, noon]), Model([nine, fig, noon], [noon])
        one.checksums = both.checksums
        for index, fine in ((both, True), (one, False)):
            reader = ca.Reader(index)
            reader.read_all([index.loc(fig)])
            reader.ask("read", {"note": "n.md"})   # the list, as the index has it
            ca.Reader(both, reader).ask("read", {"note": "m.md", "verbosity": "detailed"})   # the file
            self.assertEqual(list(reader.lines), [fig.key])
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_a_copy_of_a_replacing_line_that_is_not_indexed_yet_is_noticed(self):
        """The whole client, asked for other lines of the two notes, with a server that is behind as
        the Rust build is: the copy is in the text and among the lines of its note, and in no list
        and no link until it is indexed."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        figs = [Line("fact", "fig %d" % n, "stated", "ai", "2026-12-01", None, [], note=note) for n, note in enumerate(("n.md", "m.md"))]

        class Behind(Model):
            indexed = False

            def places(self, line):   # as the lists and the links have them
                return super().places(line)[:None if self.indexed else 1]

            def sleep(self, seconds):
                self.indexed = self.indexed or seconds >= 5
        sleep = ca.time.sleep
        for waits, fine in (((), False), ((0,), False), ((5,), True)):
            model = Behind([nine, noon, *figs], [noon])
            self.assertEqual(model.read({"note": "m.md", "verbosity": "detailed"})["lines"][2]["loc"]["lines"], [3, 3])
            self.assertEqual([[loc["lines"] for loc in x["by"]] for x in model.read({"note": "n.md"})["superseded"]], [[[1, 1]]])
            ca.time.sleep = model.sleep
            try:
                if fine:
                    answer = ca.current_answer(model, "fig", ON, waits=waits, settle=0)
                    self.assertEqual((answer["state"], len(answer["current"])), ("disputed", 2))
                else:
                    self.assertRaises(ca.Moved, ca.current_answer, model, "fig", ON, waits=waits, settle=0)
            finally:
                ca.time.sleep = sleep

        class Fenced(Model):   # the same row above the line, where it is no line
            def head(self, note):
                return super().head(note) + ["```", noon.text, "```"] * (note == "m.md")
        # The copy is known only as a row of text, from a read without details: then the note is read
        # whole, and the server says whether the row is a line.
        for model, indexed, reads, fine in ((Behind([nine, noon, figs[0]], [noon]), False, True, False), (Behind([nine, noon, figs[0]], [noon]), True, False, True),
                                            (Fenced([nine, noon, figs[0]]), True, True, True), (Model([nine, noon, figs[0]]), True, False, True)):
            model.indexed = indexed
            reader = ca.Reader(model)
            reader.read_all([model.loc(figs[0])])
            for note in ("n.md", "m.md"):
                reader.ask("read", {"note": note})
            self.assertEqual((list(reader.lines), list(reader.notes)), ([figs[0].key], []))
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)
            self.assertEqual(list(reader.notes), ["org:m.md"] * reads)
            self.assertFalse(reader.full)

    def test_two_replacements_are_listed_by_note_and_line(self):
        """Also of a line that is only shown, while the two are read."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        two = [Line("supersedes", words, "stated", "ai", "2026-12-02", None, [nine], note="m.md") for words in ("pear", "fig")]
        model = Model([nine, *two])
        by = [model.loc(each) for each in two]
        for each, fine in ((by, True), (by[::-1], False)):
            reader = ca.Reader(model)
            reader.read_all(by)
            told = {**model.read({"note": "n.md"}), "superseded": [{"line": 1, "by": each}]}
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), reader).ask("read", {})
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_a_copy_that_one_answer_leaves_out_of_the_replaced_lines(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        model = Model([nine, noon], [nine])
        body = model.read({"note": "n.md"})
        for lists, fine in (([body["superseded"]] * 2, True), ([body["superseded"], body["superseded"][:1]], False),
                            ([body["superseded"][:1], body["superseded"]], False)):
            reader = ca.Reader(model)
            reader.line(model.loc(noon))
            for one in lists:
                told = {**body, "superseded": one}
                ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), reader).ask("read", {})
            if fine:
                reader.check_ends()
            else:
                self.assertRaises(ca.Moved, reader.check_ends)

    def test_the_model_takes_the_letters_for_one_that_the_server_does(self):
        for one, other, same in (("i", "I", True), ("i", "\u0131", False), ("I", "\u0131", False), ("i", "\u0130", False),
                                 ("\u0131", "\u0131", True), ("\u0131", "\ue000", False), ("\u0130", "\ue001", False),
                                 ("\u03c3", "\u03c2", True), ("s", "\u017f", True), ("k", "\u212a", True), ("\ufb05", "\ufb06", True),
                                 ("\u0390", "\u1fd3", True), ("ss", "\u00df", False)):
            self.assertEqual([holds(one, "a%sb" % other), holds(other, "a%sb" % one)], [same, same], ascii((one, other)))

    def test_copies_in_the_model_are_told_by_their_id(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        copies = [with_text(copy.copy(each), "  " + each.text + "  ") for each in (nine, noon)]
        self.assertEqual([each.id for each in copies], [nine.id, noon.id])
        model = Model([nine, noon], copies)
        lines = model.read({"note": "n.md", "verbosity": "detailed"})["lines"]
        self.assertEqual([[loc["lines"] for loc in line["superseded_by"]] for line in lines], [[[1, 1], [2, 2]]] * 2)
        answer = ask([nine, noon], "apple", again=copies)
        self.assertEqual((answer["state"], [len(answer[x][0]["copies"]) for x in ("current", "previous")]), ("current", [1, 1]))

    def test_a_title_can_hold_a_letter_in_another_spelling(self):
        for title, letter in (("\u03c2", "\u03c3"), ("\u1c82", "\u043e"), ("\u10d0", "\u1c90")):
            class Titled(Model):
                titles = {"n.md": title, "m.md": "m"}
            lines = [Line("fact", words, "stated", "ai", "2026-12-01", None, []) for words in ("apple nine", "apple %s ten" % letter)]
            answer = ca.current_answer(Titled(lines), "apple " + letter, ON, waits=(), settle=0)
            self.assertEqual((answer["state"], len(answer["current"])), ("disputed", 2))

        for title, words in (("p\u0131n", ("apple nine", "apple pin ten")), ("P\u0130N", ("apple nine", "apple pin ten"))):
            class Dotless(Model):
                titles = {"n.md": title, "m.md": "m"}
            lines = [Line("fact", each, "stated", "ai", "2026-12-01", None, []) for each in words]
            answer = ca.current_answer(Dotless(lines), "apple pin", ON, waits=(), settle=0)
            self.assertEqual((answer["state"], len(answer["current"])), ("current", 1))

    def test_nothing_is_made_of_an_answer_cut_short(self):
        """Whatever was cut, and whoever asked: until the note is read whole."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        model = Model([nine, Line("fact", "pear", "stated", "ai", "2026-12-01", None, [], note="m.md")])
        note = model.read({"note": "m.md", "verbosity": "detailed"})
        hit = next(h for h in model.search({"query": "pear"})["hits"] if "line" in h)
        obs = note["lines"][0]
        for told, short in (
                (note, False), ({"hits": [hit]}, False), ({"hits": [{**hit, "text": ["- [f"], "cut": True}]}, False),
                ({**note, "cut": True}, True), ({**note, "superseded": [{"line": 1, "by": [model.loc(nine)], "cut": True}]}, True),
                ({**note, "superseded": [{"line": 1, "by": [], "cut": True}]}, True),
                ({**note, "lines": [{**obs, "cut": True}]}, True), ({**note, "lines": [{**obs, "pointers": [
                    {"type": "supersedes", "target": "x", "line_id": nine.id, "resolved": False, "cut": True}]}]}, True),
                ({"hits": [{**hit, "line": {**obs, "cut": True}}]}, True), ({"hits": [hit], "cut": True}, True),
                ({"edges": [], "cut": True}, True), ({"error": {"code": "ambiguous", "candidates": []}, "cut": True}, True)):
            one = ca.Reader(model)
            one.line(model.loc(nine))
            other = ca.Reader(type("Told", (), {"call": lambda self, tool, args: ("error" not in told, told)})(), one)
            other.ask("read", {})
            one.check_ends()
            self.assertEqual(one.full, short, told)
            again = ca.Reader(model, one)
            again.line(model.loc(nine))
            again.whole(note["loc"])   # which holds all that the cut could have hidden in this note
            again.check_ends()
            self.assertEqual(again.full, short and "loc" not in told, told)
            other.ask("read", {})   # what points at the note can have changed since then
            again.check_ends()
            self.assertEqual(again.full, short, told)

    def test_a_search_cut_short_gives_no_lines(self):
        """The dated search gives the line whole, which would otherwise look like a change."""
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])

        class Short(Model):
            def search(self, args):
                body = super().search(args)
                if "as_of" not in args and args.get("mode") != "regex":
                    for hit in body["hits"]:
                        hit["line"] = {**hit["line"], "provenance": "sta", "cut": True}
                return body
        self.assertEqual(ca.current_answer(Short([nine]), "apple", ON, waits=(), settle=0)["reason"], "incomplete")

    def test_the_title_of_a_note_read_whole_is_not_asked_for(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])

        class Titled(Model):
            titles = {"n.md": "Ferry", "m.md": "m"}
        model = Titled([nine])
        reader = ca.Reader(model)
        reader.whole(model.loc(nine))
        asked = len(reader.asked)
        self.assertEqual((reader.written_title(model.loc(nine)), len(reader.asked)), ("Ferry", asked))

    def test_a_title_is_read_in_smaller_parts_if_the_lines_are_long(self):
        rest = [Line("fact", "fig %d" % n, "stated", "ai", "2026-12-01", None, []) for n in range(120)]
        for parts, late, title in ((True, 0, "Ferry"), (True, 60, "Ferry"), (True, 120, None), (False, 0, None)):
            class Long(Model):
                titles = {"n.md": "Ferry", "m.md": "m"}

                def head(self, note):
                    return ["x"] * late + super().head(note)

                def read(self, args):
                    body = super().read(args)
                    first, last = body["loc"]["lines"]
                    return {**body, "text": body["text"][:9], "cut": True} if last - first >= 50 or not parts else body
            model = Long(rest)
            reader = ca.Reader(model)
            self.assertEqual((reader.written_title(model.loc(rest[0])), reader.full), (title, not parts))

    def test_a_line_with_too_much_text_for_an_answer_is_no_change(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])

        class Long(Model):
            def read(self, args):
                body = super().read(args)
                return {**body, "text": body["text"][:9], "cut": True} if args.get("lines") else body
        self.assertEqual(ca.current_answer(Long([nine]), "apple", ON, waits=(), settle=0)["reason"], "incomplete")

    def test_a_line_too_long_for_an_answer_is_asked_for_once(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        asked = []

        class Short(Model):
            def call(self, tool, args):
                asked.append(tool)
                self.assertLess(len(asked), 100)
                return super().call(tool, args)

            def observation(self, at, line):
                return {**super().observation(at, line), **({"cut": True} if line is noon else {})}
        Short.assertLess = self.assertLess
        self.assertEqual(ask([nine], "apple")["state"], "current")
        self.assertEqual(ca.current_answer(Short([nine, noon]), "apple", ON, waits=(), settle=0)["reason"], "incomplete")

    def test_what_is_told_of_a_copy_of_a_line_is_told_of_the_line(self):
        """But not what is told of a row in a code fence that looks like it."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        model, by = Model([nine], [nine]), Model([nine, noon]).loc(noon)
        body = model.read({"note": "n.md"})
        for told, fine in ((body, True), ({**body, "superseded": [{"line": 2, "by": [by]}]}, False),
                           ({**body, "superseded": [{"line": n, "by": [by]} for n in (1, 2)]}, False)):
            one = ca.Reader(model)
            one.line(model.loc(nine))
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, told)})(), one).ask("read", {})
            for whole in (False, True):   # which says that neither is replaced
                if whole:
                    one.whole(model.loc(nine))
                if fine:
                    one.check_ends()
                else:
                    self.assertRaises(ca.Moved, one.check_ends)
        model = Model([nine, noon])
        fence = {**model.read({"note": "n.md"}), "text": "%s\n```\n%s\n```\n" % (nine.text, nine.text)}
        one = ca.Reader(type("Fence", (), {"call": lambda self, tool, args: (True, fence)})())
        one.ask("read", {})
        one.client = model
        one.read_all([model.loc(nine), model.loc(noon)])
        one.check_ends()

    def test_a_citation_told_of_with_another_file_is_not_sure(self):
        model = Model([Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])])
        loc = model.loc(model.lines[0])
        edges = [{"name": "src", "from": loc, "to": {"vault": "org", "note": "sources/%s.md" % x, "checksum": "x"}} for x in "ab"]
        for edge, fine in zip(edges, (True, False)):
            one = ca.Reader(model)
            one.line(loc).source_notes, one.lines[ca.key_of(loc)].edges = [edges[0]["to"]], {ca.ends_of(edges[0])}
            ca.Reader(type("Told", (), {"call": lambda self, tool, args: (True, {"edges": [edge]})})(), one).ask("links", {})
            if fine:
                one.check_ends()
            else:
                self.assertRaises(ca.Moved, one.check_ends)

    def test_two_readers_can_begin_at_two_copies_of_a_line(self):
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        again = copy.copy(nine)
        again.text = "  " + nine.text

        model = Model([nine], [again])
        one = ca.Reader(model)
        other = ca.Reader(model, one)
        self.assertEqual([reader.line(model.loc(nine, at)).quote for at, reader in ((1, one), (2, other))], [nine.text, again.text])

    def test_two_readers_find_the_same_of_a_line(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        doubt = Line("contradiction", "pear", "stated", "ai", "2026-12-02", None, [nine], note="m.md")
        now = Model([nine, doubt])
        before = type("Before", (Model,), {"links": lambda self, args: {"more": False, "vaults": ["org"], "edges": []}})([nine, doubt])
        one = ca.Reader(before)
        one.line(before.loc(nine))
        ca.Reader(before, one).line(before.loc(nine))
        with self.assertRaises(ca.Moved):
            ca.Reader(now, one).line(now.loc(nine))

    def test_a_question_of_many_letters_takes_few_searches(self):
        nine = Line("fact", "s" * 681 + "\u017f", "stated", "ai", "2026-12-01", None, [])
        asked = []

        class Counted(Model):
            def call(self, tool, args):
                asked.append(tool)
                return super().call(tool, args)
        first = Line("fact", "\u017f" + "s" * 681, "stated", "ai", "2026-12-01", None, [])   # too many for a search for each spelling
        for line in (nine, first):
            asked.clear()
            self.assertEqual(ca.current_answer(Counted([line]), "s" * 682, ON, waits=(), settle=0)["state"], "current")
            self.assertLess(len(asked), 40)

    def test_a_part_of_the_list_of_damaged_titles_is_not_enough(self):
        """The line is found for the title of e.md alone. The search for such titles has other notes on each page,
        and this one on page `at` of `pages`, or it is cut short, leaves notes out, or is refused."""
        guess = Line("fact", "pear", "inferred", "ai", "2026-12-01", None, [])
        seal = pointing(Line("endorsed", "pineapple", "stated", "human", "2026-12-02", None, [], note="e.md"), "n", guess)
        last = ca.MAX_PAGES
        for at, pages, odd, reason in ((1, 3, {}, "damaged_text"), (2, 3, {}, "damaged_text"), (3, 3, {}, "damaged_text"), (last, last, {}, "damaged_text"),
                                       (1, last + 1, {}, "incomplete"), (last + 1, last + 1, {}, "incomplete"), (1, 1, {"cut": True}, "incomplete"),
                                       (2, 2, {"cut": True}, "incomplete"), (2, 3, {"partial": [{"vault": "org", "note": "big.md"}]}, "incomplete"),
                                       (2, 2, {"unindexed": {"notes": True}}, "incomplete"), (1, 1, None, "")):
            class Listed(Linked):
                def call(self, tool, args):
                    if args.get("query") != "\ufffd":
                        return super().call(tool, args)
                    if odd is None:
                        return False, {"error": {"code": "forbidden", "message": "no"}}
                    page = int(args.get("cursor", "page 1").split()[1])
                    body = super().call(tool, {k: v for k, v in args.items() if k != "cursor"})[1]
                    other = {"loc": {"vault": "org", "note": "other%d.md" % page, "checksum": "sha256:" + "0" * 64}}
                    return True, {**body, **(odd if page == at else {}), "hits": [other] + body["hits"] * (page == at), "more": page < pages,
                                  **({"cursor": "page %d" % (page + 1)} if page < pages else {})}
            for title, project in (("apple\ufffd", None), ("apple", None), ("apple", "e.md")):
                def answer():
                    return ca.current_answer(Listed([guess, seal], {"n.md": "North", "e.md": title}), "apple", ON, project=project, waits=(), settle=0)
                with self.subTest(at=at, pages=pages, odd=odd, title=title, project=project):
                    if odd is None:
                        with self.assertRaises(ca.ToolError):
                            answer()
                    else:   # a sound title takes nothing away if all of the list was read
                        self.assertEqual(answer()["reason"], None if title == "apple" and reason == "damaged_text" else reason)

    def test_no_search_uses_a_note_with_a_damaged_title(self):
        """Also one that finds other notes than the project asked for, as a path is a pattern."""
        guess = Line("fact", "apple nine", "inferred", "ai", "2026-12-01", None, [], note="a*.md")
        seal = pointing(Line("endorsed", "pineapple", "stated", "human", "2026-12-02", None, [], note="ab.md"), "a*", guess)

        class Pattern(Linked):
            cut = {}

            def search(self, args):
                body = super().search({k: v for k, v in args.items() if k != "path"})
                return body if args["query"] == "\ufffd" else {**body, **self.cut}
        for title, reason in (("apple\ufffd", "damaged_text"), ("apple", None)):
            titles = {"a*.md": "North", "ab.md": title}
            for cut in ({}, {"cut": True}):   # what is left of an answer cut short still names the note
                model = Pattern([guess, seal], titles)
                model.cut = cut
                self.assertEqual(ca.current_answer(model, "apple", ON, project="a*.md", waits=(), settle=0)["reason"],
                                 reason or ("incomplete" if cut else None))
            for call in (lambda x: x.search("apple", {}), lambda x: x.in_title(x.client.loc(seal), "apple")):
                reader = ca.Reader(Pattern([guess, seal], titles))
                if reason:
                    self.assertRaises(ca.DamagedText, call, reader)
                else:
                    self.assertTrue(call(reader))

    def test_the_model_dates_a_line_by_its_span(self):
        """Also if no date stands behind it (contract 4.2)."""
        for end, stale in (("2026-12-05", False), (None, True), ("2026-12-05", True), (None, False)):
            line = Line("fact", "apple", "stated", "ai", "2026-12-01", end, [], dated=False, stale=stale)
            want = {"from": "2026-12-01", **({"to": end} if end else {})} if end or stale else None
            self.assertEqual(Model([line]).valid(line, 1), want, line.text)

    def test_a_damaged_row_of_a_source_is_not_its_title(self):
        """A hit in the text of a source has no line id, and one for a title has no line."""
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        loc = {"vault": "org", "note": "sources/minutes.md", "checksum": "sha256:" + "0" * 64}
        for titled, reason in ((False, None), (True, "damaged_text")):
            class Sourced(Model):
                def search(self, args):
                    body = super().search(args)
                    odd = args["query"] == "\ufffd"
                    row = {"loc": {**loc, "lines": [4, 4] if odd else [2, 2]}, "text": ["fig \ufffd" if odd else "apple is there"]}
                    return {**body, "hits": body["hits"] + [row] + [{"loc": loc}] * (odd and titled)} if "as_of" not in args else body
            self.assertEqual(ca.current_answer(Sourced([nine]), "apple", ON, waits=(), settle=0)["reason"], reason)

    def test_a_title_that_changes_between_two_calls_is_no_ground_for_an_answer(self):
        """After each number of calls e.md gets another title. The line is found if that begins with `apple`, and only
        a sound title may have it found. An answer has to be that of one of the two moments."""
        guess = Line("fact", "pear", "inferred", "ai", "2026-12-01", None, [])
        seal = pointing(Line("endorsed", "pineapple", "stated", "human", "2026-12-02", None, [], note="e.md"), "n", guess)
        right = {"apple\ufffd": "damaged_text", "Other": "no_evidence", "Other\ufffd": "no_evidence", "apple": None}

        def vault(title):
            return Linked([guess, seal], {"n.md": "North", "e.md": title})
        for before, after in itertools.permutations(right, 2):
            class Edited:
                now, left = vault(before), 0

                def call(self, tool, args):
                    if self.left == 0:
                        self.now = vault(after)
                    self.left -= 1
                    return self.now.call(tool, args)
            reasons = []
            for calls in range(1, 60):
                client = Edited()
                client.left = calls
                reasons.append(ca.current_answer(client, "apple", ON, waits=(0, 0), settle=0)["reason"])
                if client.left > 0:   # it was answered before the edit
                    break
            with self.subTest(before=before, after=after):
                self.assertLess(calls, 59)
                self.assertEqual((reasons[-1], set(reasons) - {right[before], right[after]}), (right[before], set()))

    def test_nothing_is_answered_from_text_that_is_not_utf8(self):
        """The server gives U+FFFD for such bytes, and finds a note by what it gives. Each row has the character at one
        place where it reaches the client: typed, and for bytes in a note, which then has another checksum. (A file
        whose own name has such bytes is not indexed.) With a letter instead of it the same row has another answer."""
        def line(category, words, provenance="stated", kind="ai", day=1, note="n.md", at=(), end=None):
            made = Line(category, words, provenance, kind, "2026-12-0%d" % day, end, [], note=note)
            for name, target in at:
                made = pointing(made, name, target)
            return made

        def rows(x):
            odd, nine, guess = "Rad" + x, line("fact", "apple nine"), line("fact", "apple nine", "inferred")
            there, titled = [line("fact", "pear", note=note) for note in (odd + ".md", "e.md")]
            title, north, alone = {"n.md": "North", "e.md": odd}, {"n.md": "North", odd + ".md": "Path"}, {"n.md": "North"}
            seal = line("endorsed", "check", kind="human", day=2, note="e.md", at=[("n", guess)])
            yield "a path", north, [line("fact", "apple nine", note=odd + ".md")], {}
            for how in ({}, {"late": 120}, {"late": 450}, {"fence": True}):   # a title that a read shows, or only the whole note
                yield "the title of the note, %s" % how, title, [line("fact", "apple nine", note="e.md")], how
                yield "a word in a title, %s" % how, title, [guess, seal], {"query": "check rad", **how}
                # The title has another spelling of the word, so all is searched for in every one, also within `pitstop`.
                for note in ("e.md", "n.md"):
                    yield "a spelling in a title, %s" % how, {"n.md": "North", "e.md": "\u017ftop" + x}, [
                        line("fact", "pitstop nine", note=note)], {"query": "stop", **how}
            yield "a spelling after it", {"n.md": "North", "e.md": x + "\u017ftop"}, [line("fact", "pitstop nine")], {"query": "stop"}
            yield "a word in a title after long rows", title, [guess, seal], {"query": "check rad", "late": 90, "long": 3200}
            yield "a title too long for an answer", {"n.md": odd + "x" * (1 << 18)}, [nine], {}
            for escape in (["\\uFFFD"], ["\\U0000fffd"], ["\\uFF\\", "  FD"]):   # a value can go on in the next row
                yield "an escape in a title", title, [guess, seal], {"query": "check rad", "yaml": escape if x == "\ufffd" else ["\\x6f"]}
            # Only for the title has the index a word that starts with `apple`. The line holds it in `pineapple`.
            yield "a title that has the note found", {"n.md": "North", "e.md": "apple" + x}, [line("fact", "pear", "inferred"),
                   line("endorsed", "pineapple", kind="human", day=2, note="e.md", at=[("n", line("fact", "pear", "inferred"))])], {}
            yield "a spelling in a later search", {"n.md": "North", "e.md": "s" * 34 + "\u017f" + x}, [
                line("fact", "\u017f" + "s" * 34)], {"query": "s" * 35}
            yield "a project by its title", title, [nine, titled], {"project": odd}
            yield "a project by its path", north, [nine, there], {"project": odd + ".md"}
            yield "a project that is not there", alone, [nine], {"project": odd}
            for category in ("supersedes", "contradiction"):
                yield "a link from the answer, by a path", north, [there, line(category, "apple nine", day=2, at=[(odd, there)])], {}
                yield "a link from the answer, by a title", title, [titled, line(category, "apple nine", day=2, at=[(odd, titled)])], {}
                yield "a link to the answer", north, [nine, line(category, "pear", day=2, note=odd + ".md", at=[("n", nine)])], {}
                yield "a pointer that is not resolved", alone, [nine, line(category, "apple ten", day=2, end="2026-12-05", at=[(odd, titled)])], {}
                # Alice confirms the inference in e.md, or objects to it, and the last line bears on that by the title.
                other = line("endorsed" if category == "supersedes" else "contradiction", "check", kind="human", day=2, note="e.md", at=[("n", guess)])
                yield "a pointer from an answer to what confirms another", title, [guess, other, line(category, "apple ten", day=3, at=[(odd, other)])], {}
            for name in (odd, "n#" + x):   # the server takes it whole before it leaves out what follows the `#`
                yield "an endorsement by a title", {"n.md": "North", "e.md": name}, [line("fact", "apple nine", "inferred", note="e.md"),
                       line("endorsed", "check", kind="human", day=2, at=[(name, line("fact", "apple nine", "inferred", note="e.md"))])], {}
            for name in (odd, "sources/%s.md" % odd):
                cited = with_text(line("fact", "apple nine"), nine.text.replace(" #stated", " src:[[%s]] #stated" % name))
                yield "a citation", alone, [cited], {"more": {"sources": [{"target": name, "resolved": False}]}}
            # A stamp that the server cannot read is none. The line is then by the author of the note, who is a human, and
            # has no day of writing. With a letter it is by an agent, who confirms nothing.
            stamp = line("endorsed", "check", kind="human" if x == "\ufffd" else "ai", day=2, at=[("n", guess)])
            yield "an author", alone, [guess, with_text(stamp, re.sub(r"\(by:\w+", "(by:sc%sut" % x, stamp.text))], {
                "human": True, "unwritten": x == "\ufffd"}
            for rel in ("contradicts", "supersedes"):   # no name of a note, so the server has no link
                yield "a plain line", alone, [nine], {"rows": ["- %s [[Nor%sth#^%s]]" % (rel, x, nine.id)]}
            yield "the text of the line", alone, [line("fact", "apple nine " + x)], {}
            yield "what stands after a bar", alone, [nine], {"rows": ["- contradicts [[Other#^0123456789ab|old %s wording]]" % x]}

        def answered(titles, lines, asked, damaged):
            """The answer, or None if no note has the character in its text and `damaged` is asked for."""
            class Named(Linked):
                def head(self, note):
                    above = ["x" * asked.get("long", 1)] * asked.get("late", 0) + ["```", "```"] * asked.get("fence", False)
                    if note == "e.md" and "yaml" in asked:
                        return ["---", *('title: "Rad%s"' % "\n".join(asked["yaml"])).split("\n"), "---"]
                    return ["---", "author: alice", "---"] * asked.get("human", False) + above * (note == "e.md") + super().head(note)

                def rows(self, note):
                    return super().rows(note) + [row + self.ending for row in asked.get("rows", [])] * (note == "n.md")

                def read(self, args):   # an answer over the cap comes cut short, and the client reads fewer rows
                    body = super().read(args)
                    return body if len(body["text"]) < 1 << 18 else {**body, "text": body["text"][:1 << 18], "cut": True}

                def observation(self, at, line):
                    seen = {**super().observation(at, line), **asked.get("more", {})}
                    if asked.get("unwritten") and line.category == "endorsed":
                        del seen["written"]
                    return seen
            model = Named(lines, titles)
            broken = [note for note in titles if "\ufffd" in "".join(model.rows(note))]
            if damaged and not broken:
                return None
            model.checksums.update({note: "sha256:" + "0" * 64 for note in broken if damaged})
            answer = ca.current_answer(model, asked.get("query", "apple"), ON, project=asked.get("project"), waits=(), settle=0)
            return answer["state"], answer["reason"], answer["leads"]
        broken, sound = list(rows("\ufffd")), list(rows("o"))
        self.assertEqual((len(broken), len(sound)), (47, 47))
        bytes_too = 0
        for (where, titles, lines, asked), (_, *letter) in zip(broken, sound):
            with self.subTest(where=where):
                self.assertEqual(answered(titles, lines, asked, False), ("unknown", "damaged_text", []))
                bytes_too += (found := answered(titles, lines, asked, True)) is not None
                self.assertIn(found, [None, ("unknown", "damaged_text", [])])
                state, reason, _ = answered(*letter, False)
                self.assertNotEqual(reason, "damaged_text")
                if where in ("an author", "an escape in a title", "a title that has the note found"):
                    self.assertEqual((state, reason), ("unknown", "unconfirmed") if where == "an author" else ("current", None))
        self.assertEqual(bytes_too, 39)

    def test_text_that_is_not_utf8_in_an_answer_cut_short(self):
        """Or in the name asked for, when what comes back is cut short: a list of many notes with one title."""
        loc = {"vault": "org", "note": "n.md", "checksum": "sha256:" + "0" * 64}
        for name, note in (("Rad\ufffd", "n.md"), ("Rad", "Rad\ufffd.md")):
            client = type("Cut", (), {"call": lambda self, tool, args: (False, {"error": {
                "code": "ambiguous", "message": "", "candidates": [{**loc, "note": note}], "cut": True}})})()
            answer = ca.current_answer(client, "apple", ON, project=name, vault="org", waits=(), settle=0)
            self.assertEqual((answer["reason"], answer["leads"]), ("damaged_text", []))

    def test_text_that_is_not_utf8_in_a_note_that_no_answer_shows_changes_nothing(self):
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        fig = Line("fact", "fig \ufffd [[Rad]]", "stated", "ai", "2026-12-01", None, [], note="e.md")
        answer = ca.current_answer(Linked([nine, fig], {"n.md": "North", "e.md": "Rad\ufffd"}), "apple", ON, waits=(), settle=0)
        self.assertEqual([x["id"] for x in answer["current"]], [nine.key])
        # Nor in a line that is not read of a note that is found, if its title is sound: a read for the title has 100 rows.
        guess = Line("fact", "check nine", "inferred", "ai", "2026-12-01", None, [])
        seal = pointing(Line("endorsed", "check", "stated", "human", "2026-12-02", None, [], note="e.md"), "n", guess)
        rest = [Line("fact", "row %d" % n, "stated", "ai", "2026-12-01", None, [], note="e.md") for n in range(100)]
        answer = ca.current_answer(Linked([guess, seal, *rest, fig], {"n.md": "North", "e.md": "Review"}), "check", ON, waits=(), settle=0)
        self.assertEqual([x["id"] for x in answer["current"]], [guess.key])

    def test_a_title_that_is_not_settled_names_a_source_only_as_the_server_says(self):
        """A code fence stands above the heading. The server finds the note by the title, which has no U+FFFD."""
        text = "```\n```\n# Radio\n"
        loc = {"vault": "org", "note": "sources/a.md", "checksum": "sha256:" + hashlib.sha256(text.encode()).hexdigest()}

        class One:
            def call(self, tool, args):
                if args["note"] not in ("Radio", "sources/a.md"):
                    return False, {"error": {"code": "not_found", "message": ""}}
                last = min(3, args.get("max_lines", 400))
                return True, {"loc": {**loc, "lines": [1, last]}, "text": "".join(text.splitlines(True)[:last]), "truncated": last < 3,
                              **({"next": [last + 1, 3]} if last < 3 else {})}
        self.assertEqual([ca.Reader(One()).named(name, [loc]) for name in ("Radio", "sources/a.md", "Other")], [loc, loc, None])

    def test_an_objection_to_any_confirmed_line_opens_a_dispute(self):
        """Also to one that is over and about something else (README, Limits). An endorsement has to hold by now."""
        friday = Line("decision", "apple friday", "stated", "ai", "2026-12-01", None, [])
        for provenance, ends, state in (("stated", None, "disputed"), ("inferred", None, "disputed"), ("inferred", "2026-12-04", "current")):
            pear = Line("fact", "pear", provenance, "ai", "2026-12-01", "2026-12-05", [])
            seal = Line("endorsed", "check", "stated", "human", "2026-12-02", ends, [pear])
            thursday = Line("contradiction", "apple thursday", "inferred", "ai", "2026-12-06", None, [pear])
            answer = ask([friday, pear, thursday] + [seal] * (provenance == "inferred"))
            with self.subTest(provenance=provenance, ends=ends):
                self.assertEqual((answer["state"], friday.key in {x["id"] for x in answer["current"]}), (state, True))

    def test_an_endorsement_that_is_not_utf8_confirms_nothing(self):
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        fine = Line("endorsed", "fig \ufffd", "stated", "human", "2026-12-02", None, [guess], note="m.md")
        self.assertEqual(ask([guess, fine])["reason"], "damaged_text")

        class Broken(Model):
            def __init__(self, lines):
                super().__init__(lines)
                self.checksums["m.md"] = "sha256:" + "0" * 64   # of bytes that the text does not show
        self.assertEqual(ca.current_answer(Broken([guess, fine]), "apple", ON, waits=(), settle=0)["reason"], "damaged_text")

    def test_a_note_whose_title_is_not_settled_can_be_the_one_a_pointer_names(self):
        for text, want in (("# New\n", False), ("```\n# New\n", True)):
            class One:
                def call(self, tool, args):
                    return True, {"loc": {**loc, "lines": [1, 1]}, "text": text, "truncated": False}
            loc = {"vault": "org", "note": "n.md", "checksum": "x"}
            self.assertIs(ca.Reader(One()).may_mean("Newer", loc), want)

    def test_a_letter_this_python_does_not_know_is_not_judged(self):
        known = Line("fact", "apple \u0378", "stated", "ai", "2026-12-01", None, [])   # with a rival, perhaps
        for word, query in (("\u0379", "\u0378"), ("zz", "\u0378"), ("\u0378", "zz")):
            lines = [Line("fact", "apple " + x, "stated", "ai", "2026-12-01", None, []) for x in (query, word)]
            self.assertEqual(ask(lines, "apple " + query)["reason"], "incomplete")
        self.assertEqual(ask([known], "apple \u0378")["reason"], "incomplete")
        self.assertEqual(ask([known], "apple")["state"], "current")

    def test_only_a_replacement_starts_when_it_was_written(self):
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        fact = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        for target, category, want in ((guess, "endorsed", ("unknown", "unconfirmed")),
                                       (fact, "contradiction", ("unknown", "undated")), (fact, "supersedes", ("current", None))):
            about = Line(category, "fig", "stated", "human", "2026-12-02", None, [target], dated=False)
            answer = ask([target, about])
            self.assertEqual((answer["state"], answer["reason"]), want)

    def test_an_objection_in_another_vault_is_about_a_line_there(self):
        """Two vaults hold the same line in a note of the same name, and one an objection to it."""
        fact = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        doubt = Line("contradiction", "pear", "stated", "ai", "2026-12-02", None, [fact])

        def renamed(body):
            return json.loads(json.dumps(body).replace('"org"', '"team"'))

        class Two:
            one, other = Model([fact, doubt]), Model([fact])

            def call(self, tool, args):
                if tool == "search":
                    vaults = args.get("vault", ["org", "team"])
                    hits = [x for vault, model in (("org", self.one), ("team", self.other)) if vault in vaults
                            for x in (renamed if vault == "team" else dict)(model.search(args))["hits"]]
                    return True, {"hits": hits, "more": False, "vaults": vaults}
                if args["vault"] == "team":
                    return True, renamed(getattr(self.other, tool)(args))
                return self.one.call(tool, args)
        answer = ca.current_answer(Two(), "apple", ON, waits=(), settle=0)
        self.assertEqual([(x["vault"], x["answer"]["state"]) for x in answer["projects"]],
                         [("org", "disputed"), ("team", "current")])

        class Named(Model):
            titles = {"n.md": "North", "m.md": "m"}
        Two.one = Named([fact, doubt])   # so the two are not taken for one project
        answer = ca.current_answer(Two(), "apple", ON, waits=(), settle=0)
        self.assertEqual((answer["state"], len(answer["current"])), ("disputed", 3))

    def test_links_in_a_circle_are_refused(self):
        guess = Line("fact", "apple", "inferred", "ai", "2026-12-01", None, [])
        seen = Line("endorsed", "fig", "stated", "human", "2026-12-02", None, [guess])

        class Circle(Model):
            def links(self, args):
                body = super().links(args)
                if args["line_id"] == seen.id:
                    body["edges"].append({"name": "endorses", "from": self.loc(guess), "to": self.loc(seen)})
                return body
        with self.assertRaises(ca.Moved):
            ca.current_answer(Circle([guess, seen]), "apple", ON, waits=(), settle=0)

    def test_an_objection_only_the_whole_note_shows_is_not_missed(self):
        fact = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        doubt = Line("contradiction", "pear", "stated", "ai", "2026-12-02", None, [fact])

        class Silent(Model):
            def links(self, args):
                return {**super().links(args), "edges": []}
        with self.assertRaises(ca.Moved):
            ca.current_answer(Silent([fact, doubt]), "apple", ON, waits=(), settle=0)

    def test_a_long_history_is_answered(self):
        """Quickly, and without deep recursion: older Pythons stop at 1,000 calls."""
        def day(n):
            return "2026-%02d-%02d" % (2 + n // 28, 1 + n % 28)
        old = Line("fact", "apple", "stated", "human", "2026-01-01", None, [])
        revised, endorsed = [old], [old]
        for n in range(ca.MAX_LINES - 1):   # each revision replaces the two before it
            revised.append(Line("supersedes", "pear", "inferred", "ai", day(n), None, revised[-2:]))
        for n in range(ca.MAX_LINES // 2 - 1):   # each revision is endorsed, and replaces the endorsement too
            endorsed.append(Line("supersedes", "pear", "inferred", "ai", day(n), None, endorsed[-2:]))
            endorsed.append(Line("endorsed", "plum", "stated", "human", day(n), None, endorsed[-1:]))
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(250)
        try:
            self.assertEqual(ask(revised)["reason"], "unconfirmed_replacement")
            self.assertEqual(ask(endorsed)["state"], "current")
        finally:
            sys.setrecursionlimit(limit)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        VAULTS = int(sys.argv.pop(1))
    unittest.main()
