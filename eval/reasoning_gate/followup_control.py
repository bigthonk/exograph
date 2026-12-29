"""Two question policies sharing the same fixed-sentence Kestrel decision control."""

import argparse
import json
import sys

from control import decide


def choose(policy, hits):
    if policy == "first":
        plan = next(line for line in hits.values() if line.startswith("- [plan]"))
        return "Safety:" + plan.split()[5]
    missing = decide(hits)["missing"]
    return missing[0] if missing else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", choices=("first", "discriminate"))
    args = parser.parse_args()
    packet = json.load(sys.stdin)
    if packet["turn"] == "ask":
        reply = dict(request=choose(args.policy, packet["hits"]))
    else:
        reply = decide(packet["hits"] | packet["response"]["hits"])
    json.dump(reply, sys.stdout)
