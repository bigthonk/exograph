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
        self.start, self.end, self.targets = start, end, targets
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
    end = max(day(rng), start) if dated and rng.random() < 0.25 else None
    return Line(category, "%s %d" % (rng.choice(["apple", "pear"]), rng.randrange(10 ** 6)),
                provenance or rng.choice(["stated", "stated", "inferred", "hunch"]),
                rng.choice(["human", "ai"]), start, end if end != start else None, targets, dated)


def random_vault(rng):
    lines = []
    for _ in range(rng.randrange(1, 8)):
        lines.append(random_line(rng, lines))
    return lines


def ask(lines):
    return ca.current_answer(Model(lines), "apple", ON, waits=())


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

            def replacing(x):   # today, whether or not that was withdrawn since
                return [y for y in lines if y.category == "supersedes" and x in y.targets and y.start <= ON]

            def plain(x):   # holds by its own dates, and nothing at all has replaced it
                return x.dated and x.start <= ON and (x.end is None or ON < x.end) and not replacing(x)
            self.assertTrue(alone.dated or alone.targets, self.vault)
            self.assertLessEqual(alone.start, ON, self.vault)
            self.assertTrue(alone.end is None or ON < alone.end, self.vault)
            self.assertTrue(alone.provenance == "stated" or any(
                x.category == "endorsed" and alone in x.targets and x.provenance == "stated"
                and x.kind == "human" and x.start <= ON and (x.end is None or ON < x.end)
                and not any(not replacing(y) for y in replacing(x)) for x in lines), self.vault)
            for y in replacing(alone):   # each was itself replaced before its first day
                self.assertTrue(any(z.start < y.start for z in replacing(y)), self.vault)
            for other in lines:
                if other is alone or not plain(other):
                    continue
                self.assertFalse(alone in other.targets and other.category != "endorsed",
                                 self.vault + "\nagainst\n" + other.text)
                self.assertFalse(other.provenance == "stated" and other.category != "endorsed"
                                 and "apple" in other.text, self.vault + "\nagainst\n" + other.text)
        self.assertGreater(seen, VAULTS // 10)

    def test_a_long_history_is_answered_quickly(self):
        lines = [Line("fact", "apple", "stated", "human", "2026-01-01", None, [])]
        for n in range(ca.MAX_LINES - 1):   # each revision replaces the two before it
            day = "2026-%02d-%02d" % (2 + n // 28, 1 + n % 28)
            lines.append(Line("supersedes", "pear", "inferred", "ai", day, None, lines[-2:]))
        self.assertEqual(ask(lines)["reason"], "unconfirmed_replacement")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        VAULTS = int(sys.argv.pop(1))
    unittest.main()
