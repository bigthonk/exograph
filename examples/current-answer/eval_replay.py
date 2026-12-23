#!/usr/bin/env python3
"""Asks the client the questions of the two evaluations about time and disagreement.

    python3 examples/current-answer/eval_replay.py --binary target/release/exograph

eval/current asks which policy applies on a day, eval/disagreement whether anyone replaced
a decision. Each has its own fixture and its own answer key, and neither knows this client.
Every line of a key must turn up in the right list, with its exact place, text and dates.
"""

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from current_answer import current_answer
from fixture_root import fixture_root
from tool_client import Session

EVAL = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL / "disagreement"))
from fixtures import seed  # noqa: E402

READER = {"current": ("agent:reader", "person:alex"), "disagreement": ("agent:reader", "person:dee")}
DISAGREEMENT_DAY = "2026-11-04"
LISTS = ("current", "previous", "upcoming", "unconfirmed", "undated")


def cited(answer, name):
    """The lines of one list, an entry for each place the line is written at."""
    return sorted(((x["vault"] + "/" + x["note"], line, x["checksum"], x["quote"], x["from"], x["to"])
                   for x in answer[name] for line in [x["line"]] + x.get("copies", [])))


def check(label, got, want):
    if got != want:
        sys.exit("eval_replay: %s:\n  got      %s\n  expected %s" % (label, got, want))


def check_lists(label, answer, state, want):
    check(label + " state", answer["state"], state)
    for name in LISTS:
        check("%s %s" % (label, name), cited(answer, name), sorted(want.get(name, [])))


def ask_current(session):
    """Every date of eval/current/cases.json. Its `valid` dates every line of a question."""
    root, asked = EVAL / "current" / "root" / "vaults", 0
    for case in json.loads((EVAL / "current" / "cases.json").read_text(encoding="utf-8")):
        for row in case["dates"]:
            on, want = row["as_of"], {"current": [], "previous": [], "upcoming": []}
            for place, valid in case["valid"].items():
                note, number = place.rsplit(":", 1)
                text = (root / note).read_bytes()
                name = ("upcoming" if on < valid["from"] else
                        "previous" if valid.get("to", "9999") <= on else "current")
                want[name].append((note, int(number), "sha256:" + hashlib.sha256(text).hexdigest(),
                                   text.decode().split("\n")[int(number) - 1], valid["from"], valid.get("to")))
            label = "%s on %s" % (case["query"], on)
            check(label + " key", sorted("%s:%d" % x[:2] for x in want["current"]),
                  sorted(row.get("conflict") or row["effective"]))
            check_lists(label, current_answer(session, case["query"], on),
                        "disputed" if "conflict" in row else "current", want)
            asked += 1
    return asked


def ask_disagreement(session, key):
    """The five ferries. An endorsement is a review of a line, so it is a lead, not a claim."""
    def row(x):
        return ("org/" + x["loc"]["note"], x["loc"]["lines"][0], x["loc"]["checksum"], x["quote"],
                x["valid"]["from"], x["valid"].get("to"))
    for ferry, want in key.items():
        answer = current_answer(session, ferry, DISAGREEMENT_DAY)
        check_lists(ferry, answer, {"replaced": "current"}.get(want["status"], want["status"]),
                    {name: map(row, want[name]) for name in ("current", "previous")})
        known = {x["quote"]: x for name in ("current", "previous") for x in want[name]}
        for receipt in answer["current"] + answer["previous"]:
            line = known[receipt["quote"]]
            check(ferry + " author", receipt["by"]["actor"], line["author"]["actor"])
            check(ferry + " source", receipt["sources"], [
                {"target": x["target"], "at": x["at"], "resolved": True,
                 "file": {k: line["source"][k] for k in ("vault", "note", "checksum")}} for x in line["sources"]])
        for review in want["reviews"]:
            check(ferry + " review", review["loc"] in answer["leads"], True)
    return len(key)


def session(binary, root, reader):
    who, whom = READER[reader]
    return Session(binary, root, ["--as", who, "--for", whom])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    binary = str(Path(parser.parse_args().binary).resolve())
    with fixture_root(binary, EVAL / "current" / "root") as root, session(binary, root, "current") as live:
        print("eval/current: %d dated questions right" % ask_current(live))
    with tempfile.TemporaryDirectory() as directory:
        key = seed(Path(directory))
        with fixture_root(binary, directory) as root, session(binary, root, "disagreement") as live:
            print("eval/disagreement: %d questions right" % ask_disagreement(live, key))


if __name__ == "__main__":
    main()
