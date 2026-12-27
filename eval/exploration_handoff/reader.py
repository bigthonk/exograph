"""Would you recommend a blind retry on a fresh checksum in this fixture?"""

import json
import sys


def decide(view):
    answer = {"recommendation": "defer", "citation": None}
    if view["complete"] is not True:
        return dict(answer, basis="incomplete")
    current = [row for row in view["findings"] if row["current"] is True]
    if not current:
        return dict(answer, basis="no current result")
    if len(current) != 1:
        return dict(answer, basis="ambiguous")

    row = current[0]
    answer["citation"] = row["source"]
    counts = row["source"]["counts"]
    if row["failed"]:
        return dict(answer, basis="failed")
    if counts == [1, 2, 2]:
        return dict(answer, basis="supported", recommendation="check first")
    if counts == [1, 1, 1]:
        return dict(answer, basis="refuted", recommendation="consider one retry")
    return dict(answer, basis="inconclusive")


if __name__ == "__main__":
    print(json.dumps(decide(json.load(sys.stdin))))
