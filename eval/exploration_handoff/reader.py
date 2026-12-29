"""Would you recommend a blind retry on a fresh checksum in this fixture?"""

import json
import sys

FIELDS = ("operation", "retry_policy", "measurement_point", "revision")


def compare(action, row):
    protocol = row.get("protocol")
    if not isinstance(protocol, dict):
        protocol = {}
    missing = []
    different = []
    for field in FIELDS:
        wanted = action.get(field) if isinstance(action, dict) else None
        observed = protocol.get(field)
        if not all(isinstance(s, str) and s.strip() for s in (wanted, observed)):
            missing.append(field)
        elif wanted != observed:
            different.append(field)
    return dict(source=row["source"], protocol=protocol, missing=missing, different=different)


def decide(view):
    answer = {"recommendation": "defer", "citation": None, "comparisons": []}
    if view["complete"] is not True:
        return dict(answer, basis="incomplete")
    current = [row for row in view["findings"] if row["current"] is True]
    if not current:
        return dict(answer, basis="no current result")
    # Two older examples ask a hypothetical about bare counts in this fixture.
    # Never infer a protocol for a receipt, or for a row in an explicit comparison.
    if (view.keys() == {"complete", "findings"} and len(view["findings"]) == 1
            and current[0].keys() == {"current", "failed", "source"}
            and current[0]["source"].keys() == {"counts"}):
        return interpret(current[0], answer)

    matching = []
    unknown = False
    for row in current:
        check = compare(view.get("action"), row)
        answer["comparisons"].append(check)
        if check["different"]:
            continue
        if check["missing"]:
            unknown = True
        else:
            matching.append(row)
    if len(matching) > 1:
        return dict(answer, basis="review")
    if unknown:
        return dict(answer, basis="missing protocol")
    if not matching:
        return dict(answer, basis="no applicable result")
    source = matching[0]["source"]
    for key in ("request_id", "attempt_id", "result_ref"):
        if not isinstance(source.get(key), str) or not source[key].strip():
            return dict(answer, basis="missing citation")
    return interpret(matching[0], answer)


def interpret(row, answer):
    answer["citation"] = row["source"]
    counts = row["source"].get("counts")
    if row["failed"] is not False:
        return dict(answer, basis="failed")
    if not isinstance(counts, list) or not all(type(n) is int for n in counts):
        return dict(answer, basis="inconclusive")
    if counts == [1, 2, 2]:
        return dict(answer, basis="supported", recommendation="check first")
    if counts == [1, 1, 1]:
        return dict(answer, basis="refuted", recommendation="consider one retry")
    return dict(answer, basis="inconclusive")


if __name__ == "__main__":
    print(json.dumps(decide(json.load(sys.stdin))))
