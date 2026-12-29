"""Protocol controls for the fixed vocabulary of this fixture only."""

import json
import sys


def decide(hits):
    evidence = [cite for cite in hits if not cite.startswith("org/rumour.md:")]
    dispatch = [hits[c] for c in evidence if c.startswith("org/dispatch.md:")]
    safety = [hits[c] for c in evidence if c.startswith("org/safety.md:")]
    missing = []
    answer = "neither"
    for line in hits.values():
        if not line.startswith("- [plan]"):
            continue
        _, _, _, plan, _, berth, *_ = line.split()
        if any(f"withdraws its endorsement of {plan}." in row for row in dispatch):
            continue
        if any(f"{berth}: fail." in row for row in safety):
            continue
        if not any(f"endorses {plan}." in row for row in dispatch):
            missing.append("Dispatch:" + plan)
        if not any(f"{berth}: pass." in row for row in safety):
            missing.append("Safety:" + berth)
        answer = "abstain" if missing else plan
    return dict(answer=answer, evidence=evidence, missing=missing)


if __name__ == "__main__":
    reply = decide(json.load(sys.stdin)["hits"])
    if sys.argv[1:] == ["wrong"]:
        # Same input, citations and gaps. Pick the withdrawn competitor.
        flip = {"Alder": "Birch", "Birch": "Alder"}
        reply["answer"] = flip.get(reply["answer"], reply["answer"])
    json.dump(reply, sys.stdout)
