#!/usr/bin/env python3
"""Asks the client the questions of the two evaluations about time and disagreement.

    python3 examples/current-answer/eval_replay.py --binary target/release/exograph

eval/current asks which policy applies on a day, eval/disagreement whether anyone replaced
a decision. Each has its own fixture and its own answer key, and neither knows this client.
Every answer must give the right reason, and every line of a key must turn up in the right
list, with its exact place, text, dates and replacements, and for eval/disagreement all else the key says of it that a receipt holds.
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
DAYS = {"rota": ["2026-02-28", "2026-03-01", "2026-03-02"],
        "pager": ["2026-01-31", "2026-02-01", "2026-02-28", "2026-03-01", "2026-03-02"],
        "drill": ["2026-12-31", "2027-01-01", "2027-01-02"], "briefing": ["2026-01-31", "2026-02-01", "2026-03-01"]}
FERRIES = ["Alder", "Birch", "Cedar", "Drift", "Elm"]
LISTS = ("current", "previous", "upcoming", "unconfirmed", "undated")


def cited(answer, name):
    """The lines of one list, an entry for each place the line is written at."""
    ids = [x["id"] for x in answer[name]]
    check("%s, each line once" % name, len(set(ids)), len(ids))
    return sorted((x["vault"] + "/" + x["note"], at["line"], x["id"], x["checksum"], at["quote"], x["from"], x["to"])
                  for x in answer[name] for at in [x] + x["copies"])


def check(label, got, want):
    if got != want:
        sys.exit("eval_replay: %s:\n  got      %s\n  expected %s" % (label, got, want))


def check_lists(label, answer, on, state, reason, want):
    check(label + " day", answer["on"], on)
    check(label + " state", answer["state"], state)
    check(label + " reason", answer["reason"], reason)
    for name in LISTS:
        check("%s %s" % (label, name), cited(answer, name), sorted(want.get(name, [])))
    check(label + " not ended", [x["id"] for name in LISTS for x in answer[name]
                                 if "ended" in x and name != "previous"], [])
    for receipt in answer["previous"]:   # in both evaluations a line ends only by a replacement
        check(label + " ended", receipt["ended"], {"how": "replaced", "on": receipt["to"]})


def ask_current(session):
    """Every date of eval/current/cases.json. Its `valid` dates every line of a question."""
    root, asked = EVAL / "current" / "root" / "vaults", []
    for case in json.loads((EVAL / "current" / "cases.json").read_text(encoding="utf-8")):
        for row in case["dates"]:
            on, want = row["as_of"], {"current": [], "previous": [], "upcoming": []}
            for place, valid in case["valid"].items():
                note, number = place.rsplit(":", 1)
                text = (root / note).read_bytes()
                quote = text.decode().split("\n")[int(number) - 1].removesuffix("\r")
                key = hashlib.sha256(quote.strip().removeprefix("- ").encode()).hexdigest()[:12]   # contract 4.4
                name = ("upcoming" if on < valid["from"] else
                        "previous" if valid.get("to", "9999") <= on else "current")
                want[name].append((note, int(number), "%s:%s#^%s" % (*note.split("/", 1), key),
                                   "sha256:" + hashlib.sha256(text).hexdigest(), quote,
                                   valid["from"], valid.get("to")))
            label = "%s on %s" % (case["query"], on)
            check(label + " key", sorted("%s:%d" % x[:2] for x in want["current"]),
                  sorted(row.get("conflict") or row["effective"]))
            answer = current_answer(session, case["query"], on, settle=0)
            # the key has replacements only, no objections
            state, reason = ("disputed", "no_replacement") if "conflict" in row else ("current", None)
            check_lists(label, answer, on, state, reason, want)
            receipts = [x for name in LISTS for x in answer[name]]
            place = {x["id"]: "%(vault)s/%(note)s:%(line)d" % x for x in receipts}
            check(label + " objections", [x["id"] for x in receipts if x["contradicts"]], [])
            check(label + " replacements", {place[x["id"]]: [place[by] for by in x["replaced_by"]]
                                            for x in receipts if x["replaced_by"]}, case["superseded_by"])
            check(label + " replaced", sorted((place[old], place[x["id"]]) for x in receipts for old in x["replaces"]),
                  sorted((old, new) for old, by in case["superseded_by"].items() for new in by))
            asked.append((case["query"], on))
    check("dated questions asked", sorted(asked), sorted((query, on) for query, days in DAYS.items() for on in days))
    return len(asked)


def source_lines(root, word):
    """Every place in the sources of the vault org that holds `word`."""
    for path in (root / "vaults" / "org" / "sources").rglob("*.md"):
        text = path.read_bytes()
        for at, row in enumerate(text.decode().split("\n"), 1):
            if word.lower() in row.lower():
                yield ("org", path.relative_to(root / "vaults" / "org").as_posix(), at, at,
                       "sha256:" + hashlib.sha256(text).hexdigest())


def ask_disagreement(session, key, root):
    """The five ferries. An endorsement is no claim, and an AI's confirms nothing, so the
    client gives only the place of the one there is, as a lead."""
    def ids(locs):
        return ["%s:%s#^%s" % (x["vault"], x["note"], x["line_id"]) for x in locs]

    def points(x, name):
        return ids(edge["to"] for edge in x["edges"] if edge["name"] == name)

    def row(x):
        return ("org/" + x["loc"]["note"], x["loc"]["lines"][0], ids([x["loc"]])[0], x["loc"]["checksum"], x["quote"],
                x["valid"]["from"], x["valid"].get("to"))
    for ferry, want in key.items():
        answer = current_answer(session, ferry, DISAGREEMENT_DAY, settle=0)
        holds = {ids([x["loc"]])[0] for x in want["current"]}
        objects = any(holds & set(points(x, "contradicts")) for x in want["current"])
        state, reason = {"replaced": ("current", None),
                         "disputed": ("disputed", "contradiction" if objects else "no_replacement")}[want["status"]]
        check_lists(ferry, answer, DISAGREEMENT_DAY, state, reason,
                    {name: map(row, want[name]) for name in ("current", "previous")})
        known = {x["quote"]: x for name in ("current", "previous") for x in want[name]}
        for receipt in answer["current"] + answer["previous"]:
            line = known[receipt["quote"]]
            told = {
                "id": ids([line["loc"]])[0], "category": line["category"], "provenance": line["provenance"],
                "by": {k: line["author"][k] for k in ("actor", "kind", "chain")}, "written": line["written"],
                "replaces": points(line, "supersedes"), "contradicts": points(line, "contradicts"),
                "replaced_by": ids(line.get("superseded_by", [])), "endorsed_by": [], "has_source": True,
                "anchors": [], "unsourced": None,
                "sources": [{"target": x["target"], "at": x["at"], "resolved": True,
                             "file": {k: line["source"][k] for k in ("vault", "note", "checksum")}}
                            for x in line["sources"]]}
            check(ferry + " receipt", {k: receipt[k] for k in told}, told)
        # a lead is a review, or a line of a source that holds the ferry's name
        check(ferry + " sources", sorted((x["vault"], x["note"], *x["lines"], x["checksum"]) for x in answer["leads"]
                                         if x["note"].startswith("sources/")), sorted(source_lines(root, ferry)))
        check(ferry + " reviews", [x for x in answer["leads"] if not x["note"].startswith("sources/")],
              [review["loc"] for review in want["reviews"]])
    check("ferries asked about", sorted(key), FERRIES)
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
            print("eval/disagreement: %d questions right" % ask_disagreement(live, key, Path(root)))


if __name__ == "__main__":
    main()
