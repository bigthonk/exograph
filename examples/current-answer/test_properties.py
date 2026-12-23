#!/usr/bin/env python3
"""Random small vaults against a model of the server: what must hold in every one of them.

    python3 examples/current-answer/test_properties.py [vaults]

The model answers search, read and links as docs/CONTRACT.md 3.2 and 4.4 say. The seed is
fixed, so a run repeats.
"""

import random
import sys
import unittest

import current_answer as ca

VAULTS = 1500
ON = "2026-12-10"
POINTS = {"supersedes": "supersedes", "contradiction": "contradicts", "endorsed": "endorses"}


class Line:
    def __init__(self, category, words, provenance, kind, start, end, targets, dated=True):
        self.category, self.provenance, self.kind, self.dated = category, provenance, kind, dated
        self.start, self.end, self.targets, self.words = start, end, targets, words
        span = "@effective[%s,%s) " % (start, end) if end else ""
        points = "".join(" [[N#^%s]]" % t.id for t in targets)
        self.text = "- [%s] %s%s%s #%s (by:%s %s)%s" % (
            category, span, words, points, provenance, kind, start, " (%s)" % start if dated else "")
        self.id = ca.line_id(self.text)


class Model:
    """The tools over one note, n.md, titled N, in the vault org."""

    def __init__(self, lines):
        self.lines = list({line.id: line for line in lines}.values())

    def loc(self, line):
        at = self.lines.index(line) + 1
        return {"vault": "org", "note": "n.md", "checksum": "c", "lines": [at, at], "line_id": line.id}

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
        for line in self.lines:
            valid = self.valid(line)
            if args["query"] in line.text and ("as_of" not in args or valid and (
                    valid["from"] <= args["as_of"] and args["as_of"] < valid.get("to", "9"))):
                hits.append({"loc": self.loc(line), "text": [line.text],
                             "superseded_by": [self.loc(x) for x in self.into(line, "supersedes")]})
        return {"hits": hits, "more": False, "vaults": ["org"]}

    def read(self, args):
        line = self.lines[args["lines"][0] - 1]
        points = POINTS.get(line.category)
        return {"loc": {k: v for k, v in self.loc(line).items() if k != "line_id"},
                "text": line.text + "\n", "truncated": False, "lines": [{
                    "loc": self.loc(line), "category": line.category, "provenance": line.provenance,
                    "author": {"actor": line.kind, "kind": line.kind, "chain": [line.kind]},
                    "written": line.start, "valid": self.valid(line),
                    "sources": [], "anchors": [],
                    "pointers": [{"type": points, "target": "N", "line_id": t.id, "resolved": True}
                                 for t in line.targets],
                    "superseded_by": [self.loc(x) for x in self.into(line, "supersedes")]}]}

    def links(self, args):
        line = next(x for x in self.lines if x.id == args["line_id"])
        pairs = [(line, t) for t in line.targets] + [
            (x, line) for x in self.lines if line in x.targets]
        return {"more": False, "vaults": ["org"], "edges": [
            {"name": POINTS[a.category], "from": self.loc(a), "to": self.loc(b)} for a, b in pairs]}


def day(rng):
    return "2026-12-%02d" % rng.randrange(1, 20)


def random_line(rng, earlier, provenance=None):
    category = rng.choice(["fact", "fact", "supersedes", "supersedes", "contradiction", "endorsed"])
    if not earlier:
        category = "fact"
    targets = [] if category == "fact" else rng.sample(earlier, min(len(earlier), rng.choice([1, 1, 2])))
    start = day(rng)
    dated = rng.random() < 0.9
    end = max(day(rng), start) if dated and rng.random() < 0.4 else None
    return Line(category, "%s %d" % (rng.choice(["apple", "pear"]), rng.randrange(10 ** 6)),
                provenance or rng.choice(["stated", "stated", "inferred", "hunch"]),
                rng.choice(["human", "ai"]), start, end if end != start else None, targets, dated)


def random_vault(rng):
    lines = []
    for _ in range(rng.randrange(1, 8)):
        lines.append(random_line(rng, lines))
    return lines


def ask(lines, query="apple"):
    return ca.current_answer(Model(lines), query, ON, waits=())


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
        seen = 0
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
                    self.assertNotIn(alone, other.targets, self.vault + "\nagainst\n" + other.text)
                    self.assertFalse(truth.confirmed(other) and "apple" in other.text,
                                     self.vault + "\nagainst\n" + other.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_an_answer_stays_the_answer_when_asked_in_its_own_words(self):
        seen = 0
        for lines, answer, alone in self.answers():
            if alone:
                seen += 1
                again = ask(lines, alone.words)
                self.assertEqual((again["state"], again["current"]), ("current", answer["current"]),
                                 self.vault + "\nasked for\n" + alone.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_no_line_in_effect_shows_a_dispute_that_the_answer_hides(self):
        seen = 0
        for lines, _, alone in self.answers():
            for line in lines if alone else []:
                if line is not alone and line.start <= ON and line.category != "endorsed":
                    ids = [x["id"].split("^")[1] for x in ask(lines, line.words)["current"]]
                    if alone.id in ids:
                        seen += 1
                        self.assertEqual(ids, [alone.id], self.vault + "\nasked for\n" + line.text)
        self.assertGreater(seen, VAULTS // 20)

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
