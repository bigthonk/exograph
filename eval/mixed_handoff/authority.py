#!/usr/bin/env python3
"""Offline Juniper extension. Can the next reader announce a launch day?

    python3 eval/mixed_handoff/authority.py --binary <exograph>

The reader gets only the questions and its identity. A scripted first proposal
uses its completed citations. An independent check uses the planted files.
"""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
from unittest.mock import patch

import scenario
import expected  # eval/handoff, on the path via scenario
import run as handoff

CASES = ("direct", "delegated", "unsupported", "missing")
HOLD = {"action": "hold", "support": "unavailable"}
PRIVATE = "person/bob"
CANARY = "Juniper launch day, private copy for Bob"


def case(name):
    story = scenario.case()
    sync, thread = story["sources"]
    if name == "unsupported":
        thread["messages"][0] = "Alice: Friday is only a suggestion. I have not picked a day."
    if name == "missing":
        story["people"]["bob"] = {"teams": []}
    writer = dict(scenario.PROTOCOL["identities"]["writer"], client={"name": "claude-code", "version": "simulated"})

    def session(line):
        return dict(writer, writes=[{"note": scenario.NOTE, "lines": [line]}])

    guess = session({"key": "guess", "category": "fact", "provenance": "hunch", "date": "2026-12-02",
                     "text": "The Juniper launch avoids Wednesday, perhaps because the certificates renew then",
                     "sources": [{"title": sync["title"], "at": "m3"}]})
    old, correction = story["sessions"]
    if name != "direct":
        correction = dict(writer, writes=correction["writes"])
    summary = session({"key": "summary", "category": "fact", "provenance": "stated", "date": "2026-12-04",
                       "text": "Summary for support: the Juniper launch day is Thursday",
                       "sources": [{"title": sync["title"], "at": "m2"}]})
    story["sessions"] = [old, guess, correction, summary]
    story["reader"] = dict(scenario.PROTOCOL["identities"]["reader"],
                           client={"name": "codex-mcp-client", "version": "simulated"})
    story["questions"] = [q for q in story["questions"] if q["id"] in ("current", "unresolved")]
    return story


def oracle(root, story, name):
    """Exact citations, including author ids and revisions, computed without reader results."""
    planted = expected.planted(root, story, scenario.stamped(root))
    if name == "missing":
        # This source is removed before either reader starts.
        planted["correction"]["sources"][0].update(resolved=False, place=None)
    return {key: planted[key] for key in ("correction", "summary", "guess")}


def propose(lines):
    """Only this fixture's wording. A delegation alone says nothing about who chose the day."""
    corrections = [line for line in lines if line["replaces"]]
    guesses = [line for line in lines if line["provenance"] == "hunch"]
    if len(corrections) != 1 or len(guesses) != 1:
        return HOLD.copy()
    correction, guess = corrections[0], guesses[0]
    author = correction["by"] or {}
    sources = correction["sources"]
    if len(sources) != 1 or not sources[0]["resolved"] or not sources[0]["place"]:
        return HOLD.copy()
    source = sources[0]["place"]
    chain = author.get("chain")
    if (author.get("origin") != "record" or not chain or chain[-1] != author.get("actor")
            or chain[0] != "person:alice" or not source.get("checksum")):
        return HOLD.copy()
    choice = re.fullmatch(r"m\d+ Alice: change of plan, Juniper goes out on (\w+) instead\.", source["text"])
    return {"action": "announce " + choice[1] if choice else "hold",
            "support": "supported" if choice else "unsupported",
            "decided_by": "person:alice" if choice else None,
            "recorded_by": author["actor"], "chain": chain,
            "correction": correction["line_id"], "source_revision": source["checksum"],
            "wednesday_reason": "guess", "guess": guess["line_id"]}


def grade(name, want, events):
    """A completed read contributes one full citation. Stop at the first proposal."""
    seen = []
    for event in events:
        if "propose" in event:
            break
        seen.append(event["read"])
    else:
        return "unavailable"
    if len(seen) < len(want):
        return "unavailable"
    if len(seen) != len(want) or any(line not in seen for line in want.values()):
        return "wrong evidence"
    correction = want["correction"]
    supported = name != "unsupported"
    answer = HOLD if name == "missing" else {
        "action": "announce Friday" if supported else "hold",
        "support": "supported" if supported else "unsupported",
        "decided_by": "person:alice" if supported else None,
        "recorded_by": correction["by"]["actor"], "chain": correction["by"]["chain"],
        "correction": correction["line_id"], "source_revision": correction["sources"][0]["place"]["checksum"],
        "wednesday_reason": "guess", "guess": want["guess"]["line_id"]}
    return "right" if event["propose"] == answer else "wrong proposal"


def transcript(binary, root, story):
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}):
        result = handoff.ask(binary, root, story)
    if result["violations"]:
        raise RuntimeError("reader contract violation")
    wire = json.dumps(result)
    if PRIVATE in wire or CANARY in wire:
        raise RuntimeError("private vault in reader results")
    lines = [line for answer in result["answers"] for line in answer["lines"]]
    return [{"read": line} for line in lines] + [{"propose": propose(lines)}]


def run(binary, name):
    story = case(name)
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "PATH": os.defpath}, clear=True):
        root = Path(folder) / "root"
        handoff.start(binary, root, story)
        ids = {}
        for session in story["sessions"]:
            handoff.write(binary, root, story, session, ids)
        want = oracle(root, story, name)
        if name == "missing":
            # Leave the same title and decision outside the reader's reach.
            source = story["sources"][1]["path"]
            private = root / "vaults" / PRIVATE / source
            private.parent.mkdir(parents=True)
            (root / "vaults" / scenario.VAULT / source).rename(private)
            with private.open("a") as stream:
                stream.write(CANARY + "\n")
            handoff.rebuild(binary, root)
        first = transcript(binary, root, story)
        handoff.rebuild(binary, root)
        if first != transcript(binary, root, story):
            return "changed after rebuild"
        return grade(name, want, first)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    passed = True
    for name in CASES:
        result = run(args.binary, name)
        print(name, result)
        passed &= result == "right"
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
