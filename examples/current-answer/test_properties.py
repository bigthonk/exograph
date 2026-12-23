#!/usr/bin/env python3
"""Random small vaults against a model of the server: what must hold in every one of them.

    python3 examples/current-answer/test_properties.py [vaults]

The model answers search, read and links as docs/CONTRACT.md 3.2 and 4.4 say. The seed is
fixed, so a run repeats.
"""

import hashlib
import random
import sys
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
        self.id = ca.line_id(self.text)


class Model:
    """The tools over two notes, n.md and m.md, in the vault org. `again` are lines that are
    written a second time, at the end of their note."""

    def __init__(self, lines, again=()):
        self.lines = list({line.id: line for line in lines}.values())
        self.notes = {note: [x for x in self.lines + list(again) if x.note == note] for note in ("m.md", "n.md")}
        self.checksums = {note: "sha256:" + hashlib.sha256("".join(x.text + "\n" for x in rows).encode()).hexdigest()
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
        hits = []
        for at, line in [x for rows in self.notes.values() for x in enumerate(rows, 1)]:
            valid = self.valid(line)
            if args["query"] in line.text and ("as_of" not in args or valid and (
                    valid["from"] <= args["as_of"] and args["as_of"] < valid.get("to", "9"))):
                hits.append({"loc": self.loc(line, at), "text": [line.text],
                             "superseded_by": [self.loc(x) for x in self.into(line, "supersedes")]})
        return {"hits": hits, "more": False, "vaults": ["org"]}

    def read(self, args):
        note = args["note"][0] + ".md"   # by path or by title
        first, last = args.get("lines") or [1, 400]
        rows = list(enumerate(self.notes[note], 1))[first - 1:last]
        return {"loc": {"vault": "org", "note": note, "checksum": self.checksums[note],
                        "lines": [first, first + len(rows) - 1]}, "truncated": False,
                "text": "".join(line.text + "\n" for _, line in rows),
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
        line = next(x for x in self.lines if x.id == args["line_id"])
        pairs = [(line, t) for t in line.targets] + [
            (x, line) for x in self.lines if line in x.targets]
        return {"more": False, "vaults": ["org"], "edges": [
            {"name": POINTS[a.category], "from": self.loc(a, at), "to": self.loc(b)}
            for a, b in pairs for at in self.places(a)]}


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
        out, todo = [], [x for x in self.lines if words in x.text]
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
        dated = line.dated or line.targets   # a line about another starts when it was written
        return bool(dated and line.start <= ON and (line.end is None or ON < line.end)
                    and not self.replacements(line))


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
                alone = next(x for x in lines if answer["current"][0]["id"].endswith(x.id))
            self.vault = "\n".join([""] + [line.id + " " + line.text for line in lines])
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
                undated = not other.dated and not other.targets and not truth.replacements(other)
                if truth.holds(other) or undated:
                    self.assertFalse(truth.confirmed(other) and "apple" in other.text,
                                     self.vault + "\nagainst\n" + other.text)
                    history = truth.history(alone)
                    self.assertNotIn(other, history, self.vault + "\nagainst\n" + other.text)
                    self.assertNotIn(alone, other.targets, self.vault + "\nagainst\n" + other.text)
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
                        {"line": at, "quote": x.text} for x in lines if receipt["id"].endswith(x.id)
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
                again = ask(lines, alone.words)
                self.assertEqual((again["state"], again["current"]), ("current", answer["current"]),
                                 self.vault + "\nasked for\n" + alone.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_no_line_in_effect_shows_a_dispute_that_the_answer_hides(self):
        seen = 0
        for lines, _, alone in self.answers():
            for line in lines if alone else []:
                if line is not alone and line.start <= ON and line.category != "endorsed" and self.only(line, lines):
                    ids = [x["id"].split("^")[1] for x in ask(lines, line.words)["current"]]
                    if alone.id in ids:
                        seen += 1
                        self.assertEqual(ids, [alone.id], self.vault + "\nasked for\n" + line.text)
        self.assertGreater(seen, VAULTS // 20)

    def test_a_write_between_two_calls_mixes_nothing(self):
        """The answer is that of the notes before the write or after it, or there is none."""
        class Written:
            """The notes `before`, and from the call numbered `at` on, `after`."""
            def __init__(self, before, after, at):
                self.before, self.after, self.at, self.calls = before, after, at, 0

            def call(self, tool, args):
                self.calls += 1
                model = self.before if self.calls <= self.at else self.after
                try:
                    return model.call(tool, args)
                except (StopIteration, KeyError):
                    return False, {"error": {"code": "not_found", "message": ""}}
        given = refused = 0
        for lines, answer, _ in self.answers():
            before = Model(lines)
            more = lines + [random_line(self.rng, lines)]
            after = Model(more + [random_line(self.rng, more)])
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

    def test_what_is_a_rival(self):
        def line(category, words, provenance, day, *targets, **more):
            return Line(category, words, provenance, "ai", "2026-12-0%d" % day, None, list(targets), **more)
        first = line("fact", "apple", "inferred", 1, stale=True)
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

    def test_text_like_an_effective_token_does_not_lengthen_a_line(self):
        def line(category, start, end, *targets):
            return Line(category, "apple", "stated", "human", start, end, list(targets), stale=True)
        ends = line("fact", "2026-12-01", "2026-12-07")   # on the day its replacement was to start
        planned = line("supersedes", "2026-12-07", None, ends)
        withdrawal = line("supersedes", "2026-12-05", "2026-12-06", planned)
        self.assertEqual(ask([ends, planned, withdrawal])["state"], "previous")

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
