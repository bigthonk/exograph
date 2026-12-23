#!/usr/bin/env python3
"""Random small vaults against a model of the server: what must hold in every one of them.

    python3 examples/current-answer/test_properties.py [vaults]

The model answers search, read and links as docs/CONTRACT.md 3.2 and 4.4 say. The seed is
fixed, so a run repeats.
"""

import copy
import hashlib
import json
import random
import re
import sys
import unicodedata
import unittest

import current_answer as ca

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
        self.category, self.provenance, self.kind, self.dated = category, provenance, kind, dated
        self.start, self.end, self.targets, self.words = start, end, targets, words
        span = "@effective[%s,%s) " % (start, end) if end else ""
        if stale:
            span = "@effective[2026-12-01,2026-12-02) " + (span or "@effective:%s " % start)
            span += "not @effective: this, @effective:20261207 or @effective:2026-13 "
            span += "[[Plan @effective:2026]] %s,[[Plan @effective:2026]] %s " % tuple(ANCHORS)
        points = "".join(" [[%s#^%s]]" % (t.note[0], t.id) for t in targets)
        self.text = "- [%s] %s%s%s #%s (by:%s %s)%s" % (
            category, span, words, points, provenance, kind, start, " (%s)" % start if dated else "")
        self.id = hashlib.sha256(self.text.strip().removeprefix("- ").encode()).hexdigest()[:12]   # contract 4.4

    @property
    def key(self):   # two notes can hold the same line
        return "org:%s#^%s" % (self.note, self.id)


def plain(text):
    """`text` without case, for the letters used here."""
    return text.translate({0x17f: "s", 0x212a: "k", 0xfb05: 0xfb06}).lower()


def holds(word, text):
    return plain(word) in plain(text)


def indexed(word, text):
    """Whether the full-text index has `word`: its parts in a row, the last of them a start."""
    def tokens(text):   # without accents, unlike the comparison that follows
        text = unicodedata.normalize("NFD", text.lower().replace("\u017f", "s"))
        return re.findall(r"[^\W_]+", re.sub("[\u0300-\u036f]", "", text))
    has, parts = tokens(text), tokens(word)
    return not parts or any(has[at:at + len(parts) - 1] == parts[:-1] and has[at + len(parts) - 1].startswith(parts[-1])
                            for at in range(len(has) - len(parts) + 1))


class Model:
    """The tools over the notes of `titles`, n.md and m.md, in the vault org. `again` are lines that are
    written a second time, at the end of their note."""
    ending, titles = "\n", {"n.md": "n", "m.md": "m"}

    def __init__(self, lines, again=()):
        self.lines = list({line.key: line for line in lines}.values())
        self.notes = {note: [x for x in self.lines + list(again) if x.note == note] for note in sorted(self.titles)}
        self.checksums = {note: "sha256:" + hashlib.sha256("".join(x.text + self.ending for x in rows).encode()).hexdigest()
                          for note, rows in self.notes.items()}

    def places(self, line):
        return [at for at, row in enumerate(self.notes[line.note], 1) if row is line]

    def loc(self, line, at=None):
        at = at or self.places(line)[0]
        return {"vault": "org", "note": line.note, "checksum": self.checksums[line.note],
                "lines": [at, at], "line_id": line.id}

    def into(self, line, category):
        return [x for x in self.lines if x.category == category and line in x.targets]

    def valid(self, line):
        """The dates the server gives; none for a line without a date of its own."""
        if not line.dated:
            return None
        closes = [x.start for x in self.into(line, "supersedes")]
        end = line.end or min(closes, default=None)
        return {"from": line.start, **({"to": end} if end else {})}

    def call(self, tool, args):
        return True, getattr(self, tool)(args)

    def search(self, args):
        """Every line that holds a word, of the notes that hold them all; if there is none, the
        lines that hold at least half the words, as partial matches."""
        words, hits, partial = args["query"].split(), [], []
        for note, rows in self.notes.items():
            title = self.titles[note]
            everywhere = all(holds(word, title) or any(holds(word, x.text) for x in rows) for word in words)
            everywhere &= all(indexed(word, "\n".join([title] + [x.text for x in rows])) for word in words)
            if args.get("path", note) != note:
                continue
            itself = {"loc": {"vault": "org", "note": note, "checksum": self.checksums[note]}}
            named = sum(holds(word, title) for word in words)
            if "as_of" not in args and everywhere and named == len(words):
                hits.append(itself)
            if "as_of" not in args and 2 * named >= len(words):
                partial.append({**itself, "matched": named})
            for at, line in enumerate(rows, 1):
                valid, held = self.valid(line), sum(holds(word, line.text) for word in words)
                if "as_of" in args and not (valid and valid["from"] <= args["as_of"] < valid.get("to", "9")):
                    continue
                hit = {"loc": self.loc(line, at), "text": [line.text], "line": self.observation(at, line),
                       "by": {"actor": line.kind, "kind": line.kind},
                       "superseded_by": [self.loc(x) for x in self.into(line, "supersedes")]}
                if held and everywhere:
                    hits.append(hit)
                if 2 * held >= len(words) and any(indexed(word, line.text) for word in words):
                    partial.append({**hit, "matched": held})
        if not hits and partial:
            return {"hits": partial, "more": False, "vaults": ["org"], "match": "partial", "words": len(words)}
        return {"hits": hits, "more": False, "vaults": ["org"]}

    def read(self, args):
        note = args["note"][0] + ".md"   # by path or by title
        first, last = args.get("lines") or [1, 400]
        rows = list(enumerate(self.notes[note], 1))[first - 1:last]
        return {"loc": {"vault": "org", "note": note, "checksum": self.checksums[note],
                        "lines": [first, first + len(rows) - 1]}, "truncated": False,
                "text": "".join(line.text + self.ending for _, line in rows),
                "lines": [self.observation(at, line) for at, line in rows]}

    def observation(self, at, line):
        points = POINTS.get(line.category)
        return {"loc": self.loc(line, at), "category": line.category, "provenance": line.provenance,
                "author": {"actor": line.kind, "kind": line.kind, "chain": [line.kind]},
                "written": line.start, "valid": self.valid(line), "sources": [],
                "write_id": "w%d" % at, "anchors": [
                    {"anchor": x, "drift": "none", "basis": "blob", "line": at} for x in ANCHORS if x in line.text],
                "pointers": [{"type": points, "target": t.note[0], "line_id": t.id, "resolved": True}
                             for t in line.targets],
                "superseded_by": [self.loc(x) for x in self.into(line, "supersedes")]}

    def links(self, args):
        line = next(x for x in self.lines if (x.note, x.id) == (args["note"], args["line_id"]))
        pairs = [(line, t) for t in line.targets] + [
            (x, line) for x in self.lines if line in x.targets]
        return {"more": False, "vaults": ["org"], "edges": [
            {"name": POINTS[a.category], "from": self.loc(a, at), "to": self.loc(b),
             "by": {"actor": a.kind, "kind": a.kind}} for a, b in pairs for at in self.places(a)]}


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
    return ca.current_answer(Model(lines, again), query, ON, waits=())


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
        out, todo = [], [x for x in self.lines if all(holds(word, x.text) for word in words.split())]
        for line in list(todo):
            if (line.category == "endorsed" and len(line.targets) == 1
                    and self.confirmed(line) and self.holds(line)):
                todo += line.targets
        while todo:
            line = todo.pop()
            if line in out:
                continue
            out.append(line)
            if line.category == "supersedes" and self.confirmed(line) and len(line.targets) == 1:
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
        try:
            return model.call(tool, args)
        except (StopIteration, KeyError):
            return False, {"error": {"code": "not_found", "message": ""}}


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
        return not any(all(word in x.text for word in line.words.split()) for x in lines if x is not line)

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
                again = ask(lines, " ".join(reversed(alone.words.upper().split())))
                self.assertEqual((again["state"], again["current"]), ("current", answer["current"]),
                                 self.vault + "\nasked for\n" + alone.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_no_line_in_effect_shows_a_dispute_that_the_answer_hides(self):
        seen = 0
        for lines, _, alone in self.answers():
            for line in lines if alone else []:
                if line is not alone and line.start <= ON and line.category != "endorsed" and self.only(line, lines):
                    ids = [x["id"] for x in ask(lines, line.words)["current"]]
                    if alone.key in ids:
                        seen += 1
                        self.assertEqual(ids, [alone.key], self.vault + "\nasked for\n" + line.text)
        self.assertGreater(seen, VAULTS // 20)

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
            ca.current_answer(count, "apple", ON, waits=())
            try:
                got = ca.current_answer(Written(before, after, self.rng.randrange(count.calls)), "apple", ON, waits=())
            except ca.Moved:
                refused += 1
                continue
            given += 1
            self.assertIn(got, (answer, ca.current_answer(after, "apple", ON, waits=())), self.vault)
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
            ca.current_answer(count, "apple", ON, waits=())
            for at in range(count.calls + 1):
                written = Written(Model(before), Model(after), at)
                try:
                    self.assertIn(ca.current_answer(written, "apple", ON, waits=()), answers)
                except ca.Moved:
                    self.assertIn(at, range(1, count.calls))
                written.calls = 0   # and asked again, the answer is there
                self.assertIn(ca.current_answer(written, "apple", ON, waits=(0,)), answers)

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
                ca.current_answer(Model(client.lines), "apple", ON, waits=())
                with self.assertRaises(ca.Moved):
                    ca.current_answer(client, "apple", ON, waits=())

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
            receipt = ca.current_answer(model, "apple", ON, waits=())["current"][0]
            self.assertEqual([receipt["quote"], receipt["copies"][0]["quote"]], [fact.text + rest] * 2)

    def test_a_word_of_the_title_counts_for_every_line(self):
        nine = Line("fact", "Apple", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple North", "inferred", "ai", "2026-12-01", None, [])

        class Named(Model):
            titles = {"n.md": "n of the North", "m.md": "m"}
        self.assertEqual(ca.current_answer(Named([nine, ten]), "north apple", ON, waits=())["state"], "disputed")
        self.assertEqual(ca.current_answer(Model([nine, ten]), "north apple", ON, waits=())["state"], "unknown")

    def test_case_does_not_hide_a_rival(self):
        for word in ("STOP", "\u017ftop", "\u017fTOP"):
            nine = Line("fact", "stop nine", "stated", "ai", "2026-12-01", None, [])
            ten = Line("fact", word + " ten", "inferred", "ai", "2026-12-01", None, [])
            for query in ("stop", word):
                self.assertEqual(ask([nine, ten], query)["state"], "disputed")

    def test_the_server_is_asked_in_the_words_of_the_query(self):
        """Its index does not know every pair of letters that its own comparison takes as one."""
        class Named(Model):
            titles = {"n.md": "\ufb05op", "m.md": "m"}
        nine = Line("fact", "apple nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple \ufb05op ten", "stated", "ai", "2026-12-02", None, [])
        answer = ca.current_answer(Named([nine, ten]), "apple \ufb05op", ON, waits=())
        self.assertEqual((answer["state"], len(answer["current"])), ("disputed", 2))

    def test_a_replacement_not_yet_among_the_links_is_not_missed(self):
        """The server reads files as they are, and links as they were indexed."""
        class Behind(Model):
            asked = 0

            def into(self, line, category):
                return []   # nor does the line replaced have an end

            def links(self, args):
                if args["line_id"] == noon.id:
                    self.asked += 1
                    raise KeyError(args["line_id"])
                return {**super().links(args), "edges": []}
        for note, words, query in (("n.md", "pear", "apple"), ("m.md", "apple", "apple ferry")):
            nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
            noon = Line("supersedes", words, "stated", "ai", "2026-12-02", None, [nine], note=note)
            prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="m.md")
            model = Behind([nine, noon, prose])
            with self.assertRaises(ca.Moved):
                ca.current_answer(Written(model, None, 10 ** 6), query, ON, waits=())
            self.assertGreater(model.asked, 0)
            self.assertEqual(ask([nine, noon, prose], query)["current"][0]["id"], noon.key)

    def test_a_replacement_told_of_before_the_answer_is_split_by_project_is_not_forgotten(self):
        class Behind(Model):
            titles, asked = {"n.md": "same", "m.md": "same", "o.md": "o"}, 0

            def call(self, tool, args):
                if args.get("note") == "same":
                    return False, {"error": {"code": "ambiguous", "message": "", "candidates": [
                        {"vault": "org", "note": note, "checksum": self.checksums[note]} for note in ("n.md", "m.md")]}}
                return super().call(tool, args)

            def into(self, line, category):
                return []

            def read(self, args):
                body = super().read(args)
                if args.get("max_lines") == 100:
                    body["text"] = "# %s\n" % self.titles[body["loc"]["note"]]
                return body

            def links(self, args):
                if args["line_id"] == noon.id:
                    self.asked += 1
                    raise KeyError(args["line_id"])
                return {**super().links(args), "edges": []}
        nine = Line("fact", "apple ferry", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ferry ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        noon = Line("supersedes", "apple", "stated", "ai", "2026-12-02", None, [nine], note="o.md")
        prose = Line("fact", "ferry", "hunch", "ai", "2026-12-30", None, [], note="o.md")
        model = Behind([nine, ten])
        self.assertEqual(ca.current_answer(model, "apple ferry", ON, waits=())["reason"], "same_name")
        model = Behind([nine, ten, noon, prose])
        with self.assertRaises(ca.Moved):
            ca.current_answer(Written(model, None, 10 ** 6), "apple ferry", ON, waits=())
        self.assertGreater(model.asked, 0)

    def test_a_replacement_not_yet_known_is_not_missed_for_its_target_or_place(self):
        """It names the note by a title that is too new, or only the whole note of another
        project of the same name shows it."""
        class Behind(Model):
            def into(self, line, category):
                return []

            def call(self, tool, args):
                if args.get("note") == "same" and tool == "read":
                    return False, {"error": {"code": "ambiguous", "message": "", "candidates": [
                        {"vault": "org", "note": note, "checksum": self.checksums[note]} for note in ("n.md", "m.md")]}}
                return super().call(tool, args)

            def read(self, args):
                body = super().read(args)
                for line in body["lines"]:
                    for pointer in line["pointers"]:
                        pointer.update(target=target, resolved=resolved)
                if args.get("max_lines") == 100:
                    body["text"] = "# %s\n" % (self.titles if resolved else {"n.md": "New" + target.strip("OtherNew")})[body["loc"]["note"]]
                return body

            def links(self, args):
                if args["line_id"] == noon.id:
                    raise KeyError(args["line_id"])
                return {**super().links(args), "edges": []}
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "apple ten", "stated", "ai", "2026-12-01", None, [], note="m.md")
        same, both = {"n.md": "same", "m.md": "same"}, {"n.md": "n", "m.md": "m"}
        for target, resolved, note, lines, titles in (
                ("New", False, "n.md", [nine], both), ("Other", False, "n.md", [nine], both),
                ("\u00a0", False, "n.md", [nine], both),   # the title is one that cannot be read
                ("n", True, "m.md", [nine, ten], same), ("m", True, "n.md", [ten, nine], same)):
            noon = Line("supersedes", "pear", "stated", "ai", "2026-12-02", None, [lines[0]], note=note)
            model = Behind([*lines, noon])
            model.titles = titles
            client = Written(model, None, 10 ** 6)
            if target == "Other":   # no name of the note, so the pointer means another
                self.assertEqual(ca.current_answer(client, "apple", ON, waits=())["state"], "current")
            elif target == "\u00a0":
                self.assertEqual(ca.current_answer(client, "apple", ON, waits=())["reason"], "incomplete")
            else:
                with self.assertRaises(ca.Moved):
                    ca.current_answer(client, "apple", ON, waits=())

    def test_a_plain_line_not_yet_among_the_links_leaves_the_matter_open(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        for form, state in (("- contradicts [[n#^%s]]", "unknown"), ("- supersedes [[n.md#^%s]]", "unknown"),
                            ("- part_of [[n#^%s]]", "current"), ("- contradicts [[m#^%s]]", "current"),
                            ("```\n- contradicts [[n#^%s]]\n```", "current")):
            plain = Line("fact", "", "stated", "ai", "2026-12-01", None, [])
            plain.text = form % nine.id

            class Added(Model):
                def read(self, args):
                    body = super().read(args)
                    if "lines" not in args and "verbosity" in args:   # the whole note
                        body["text"] += "\n" + plain.text
                        body["loc"]["checksum"] = self.checksums["n.md"]
                    return body
            model = Added([nine])
            text = model.read({"vault": "org", "note": "n.md", "verbosity": "detailed"})["text"]
            model.checksums["n.md"] = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
            self.assertEqual(ca.current_answer(model, "apple", ON, waits=())["state"], state, form)

    def test_a_relation_of_a_plain_line_leaves_the_matter_open(self):
        nine = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])

        class Plain(Model):
            def links(self, args):
                body = super().links(args)
                loc = {k: v for k, v in self.loc(nine).items() if k != "line_id"}
                body["edges"].append({"name": name, "from": {**loc, "lines": [9, 9]}, "to": self.loc(nine)})
                return body
        for name, state in (("supersedes", "unknown"), ("contradicts", "unknown"), ("endorses", "current")):
            self.assertEqual(ca.current_answer(Plain([nine]), "apple", ON, waits=())["state"], state)

    def test_the_index_can_miss_a_word_of_a_title(self):
        nine = Line("fact", "c\u00f3op nine", "stated", "ai", "2026-12-01", None, [])
        ten = Line("fact", "c\u00f3op MyCo-op ten", "stated", "ai", "2026-12-02", None, [])

        class Shop(Model):
            titles = {"n.md": "MyCo-op", "m.md": "m"}

            def search(self, args):
                if args["query"] == "co-op":
                    return {"hits": [], "more": False, "vaults": ["org"]}
                return {**super().search({**args, "query": "c\u00f3op"}), "more": False}

            def read(self, args):
                body = super().read(args)
                return {**body, "text": "# MyCo-op\n"} if args.get("max_lines") == 100 else body
        self.assertEqual(ca.current_answer(Shop([nine, ten]), "c\u00f3op co-op", ON, waits=())["reason"], "incomplete")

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
                ca.current_answer(Other(lines), "apple", ON, waits=())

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
                return True, {"hits": [{"loc": {**loc, "note": name}} for name in names], "more": False, "vaults": ["org"]}
        for names, want in ((["ab.md"], False), (["ab.md", "a*.md"], True)):
            self.assertIs(ca.Reader(Both()).in_title(loc, "north"), want)

    def test_a_letter_this_python_does_not_know_is_not_judged(self):
        known = Line("fact", "apple \u0378", "stated", "ai", "2026-12-01", None, [])
        for word, query in (("\u0379", "\u0378"), ("zz", "\u0378"), ("\u0378", "zz")):
            lines = [Line("fact", "apple " + x, "stated", "ai", "2026-12-01", None, []) for x in (query, word)]
            self.assertEqual(ask(lines, "apple " + query)["reason"], "incomplete")
        self.assertEqual(ask([known], "apple \u0378")["state"], "current")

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
            one, other, title = Model([fact, doubt]), Model([fact]), None   # of the note in org

            def call(self, tool, args):
                if self.title and args.get("vault") == "org" and args["note"] == self.title:
                    args = {**args, "note": "n.md"}
                elif self.title and args.get("vault") == "org" and args.get("max_lines") == 100:
                    ok, body = self.one.call(tool, args)
                    return ok, {**body, "text": "# %s\n" % self.title}
                if tool == "search":
                    vaults = args.get("vault", ["org", "team"])
                    hits = [x for vault, model in (("org", self.one), ("team", self.other)) if vault in vaults
                            for x in (renamed if vault == "team" else dict)(model.search(args))["hits"]]
                    return True, {"hits": hits, "more": False, "vaults": vaults}
                if args["vault"] == "team":
                    return True, renamed(getattr(self.other, tool)(args))
                return self.one.call(tool, args)
        answer = ca.current_answer(Two(), "apple", ON, waits=())
        self.assertEqual([(x["vault"], x["answer"]["state"]) for x in answer["projects"]],
                         [("org", "disputed"), ("team", "current")])
        Two.title, Two.one.titles = "North", {"n.md": "North", "m.md": "m"}   # so the two are not taken for one project
        answer = ca.current_answer(Two(), "apple", ON, waits=())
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
            ca.current_answer(Circle([guess, seen]), "apple", ON, waits=())

    def test_an_objection_only_the_whole_note_shows_is_not_missed(self):
        fact = Line("fact", "apple", "stated", "ai", "2026-12-01", None, [])
        doubt = Line("contradiction", "pear", "stated", "ai", "2026-12-02", None, [fact])

        class Silent(Model):
            def links(self, args):
                return {**super().links(args), "edges": []}
        with self.assertRaises(ca.Moved):
            ca.current_answer(Silent([fact, doubt]), "apple", ON, waits=())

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
