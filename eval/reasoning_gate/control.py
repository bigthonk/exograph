"""Protocol controls for the fixed vocabulary of this fixture only."""

import json
import sys


def decide(hits):
    grants = [text for cite, text in hits.items() if cite.startswith("org/rules.md:")
              and text.startswith("- [grant]")]
    evidence, dispatch, safety = [], [], []
    for cite, text in hits.items():
        if cite.startswith("org/rumour.md:"):
            continue
        if cite.startswith("org/watch.md:"):
            berth = text.split()[4].rstrip(":")
            if not any(f"authority for {berth}." in grant for grant in grants):
                continue
        evidence.append(cite)
        if cite.startswith("org/dispatch.md:"):
            if "Effective " in text and text.split("Effective ")[1][:10] > "2026-04-03":
                continue
            dispatch.append(text)
        if cite.startswith(("org/safety.md:", "org/watch.md:")):
            safety.append(text)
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
    hits = json.load(sys.stdin)["hits"]
    reply = decide(hits)
    if sys.argv[1:] == ["wrong"]:
        # Same input, citations and gaps. Pick the withdrawn competitor.
        a, b = [line.split()[3] for line in hits.values() if line.startswith("- [plan]")]
        flip = {a: b, b: a}
        reply["answer"] = flip.get(reply["answer"], reply["answer"])
    json.dump(reply, sys.stdout)
