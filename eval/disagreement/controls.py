"""Replay a scored report with one deliberate mistake at a time."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest

from reader import Reader
from run import check, seed


class Replay:
    def __init__(self, calls):
        self.calls = calls

    def call(self, tool, args):
        body, = [c["body"] for c in self.calls if (c["tool"], c["args"]) == (tool, args)]
        return True, body, 0


class Controls(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as directory:
            self.expected = seed(Path(directory))
        self.calls = json.loads(REPORT.read_text())["calls"]

    def score(self, topic):
        answer = Reader(Replay(self.calls)).answer(topic)
        check(self.expected[topic], answer, topic)

    def test_intact(self):
        for topic in self.expected:
            self.score(topic)

    def test_one_side_hidden(self):
        for call in self.calls:
            if call["args"].get("query") == "Alder" and "as_of" in call["args"]:
                hits = call["body"]["hits"]
                hits.remove(next(h for h in hits if "line" in h))
        with self.assertRaisesRegex(AssertionError, "Alder.status"):
            self.score("Alder")

    def wrong_relation(self, topic, original, wrong, group):
        for call in self.calls:
            for edge in call["body"].get("edges", []):
                if edge["name"] == original:
                    edge["name"] = wrong
        with self.assertRaisesRegex(AssertionError, rf"{topic}\.{group}.*edges"):
            self.score(topic)

    def test_contradiction_as_endorsement(self):
        self.wrong_relation("Birch", "contradicts", "endorses", "current")

    def test_endorsement_as_replacement(self):
        self.wrong_relation("Cedar", "endorses", "supersedes", "reviews")

    def test_replacement_as_endorsement(self):
        self.wrong_relation("Drift", "supersedes", "endorses", "current")

    def test_missing_copy(self):
        for call in self.calls:
            if call["args"].get("query") == "Elm" and "as_of" not in call["args"]:
                hits = call["body"]["hits"]
                hits.remove(next(h for h in hits if h.get("superseded_by")))
        with self.assertRaisesRegex(AssertionError, "Elm.previous"):
            self.score("Elm")

    def test_wrong_source(self):
        for call in self.calls:
            if call["args"].get("note") == "Radio":
                body = call["body"]
                body["text"] = body["text"].replace("13:00", "14:00")
        with self.assertRaisesRegex(AssertionError, "Cedar.current.*message"):
            self.score("Cedar")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON report from run.py --out")
    args, test_args = parser.parse_known_args()
    REPORT = args.report
    if not REPORT.is_file():
        parser.error(f"no report at {REPORT}")
    unittest.main(argv=[sys.argv[0], *test_args])
