"""Replay two explicitly shared decisions using only jointly permitted rows."""

from datetime import date
import json
import re
import sys


AXES = ("effective", "revision", "rule")
MAX_BYTES = 65536
REFERENCE = re.compile(r"(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):.+\.md#\^[a-f0-9]{12}")


def require(condition):
    if not condition:
        raise ValueError


def unique(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs))
    return fields


def label(value):
    require(isinstance(value, str) and 0 < len(value) <= 256
            and value.isprintable() and value == value.strip())


def day(value):
    require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value)


def load(path):
    with open(path, "rb") as source:
        data = source.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    packet = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(packet, dict) and set(packet) == {
        "share", "question", "checks", "effective", "revision", "rule", "answer", "permit"
    })
    require(packet["share"] is True)
    label(packet["question"])
    label(packet["revision"])
    day(packet["effective"])
    require(packet["rule"] in ("all", "any"))
    require(packet["answer"] in ("yes", "no", "unknown"))
    checks = packet["checks"]
    require(isinstance(checks, list) and 1 <= len(checks) <= 32)
    for check in checks:
        label(check)
    require(len(set(checks)) == len(checks))

    require(isinstance(packet["permit"], list))
    for row in packet["permit"]:
        require(isinstance(row, dict) and set(row) == {
            "check", "result", "revision", "valid", "cite"
        })
        require(row["check"] in checks and row["result"] in ("yes", "no"))
        label(row["revision"])
        label(row["cite"])
        require("\ufffd" not in row["cite"] and REFERENCE.fullmatch(row["cite"]))
        valid = row["valid"]
        require(isinstance(valid, dict) and set(valid) in ({"from"}, {"from", "to"}))
        day(valid["from"])
        if "to" in valid:
            day(valid["to"])
            require(valid["from"] < valid["to"])
    return packet


def replay(receipt, common):
    when = receipt["effective"]
    results = {check: set() for check in receipt["checks"]}
    evidence = []
    for row in common:
        valid = row["valid"]
        if (row["revision"] == receipt["revision"] and valid["from"] <= when
                and ("to" not in valid or when < valid["to"])):
            results[row["check"]].add(row["result"])
            evidence.append(row)

    # A missing or contested check has no vote in either direction.
    checks = {name: next(iter(votes)) if len(votes) == 1 else "unknown"
              for name, votes in results.items()}
    decisive, otherwise = ("no", "yes") if receipt["rule"] == "all" else ("yes", "no")
    if decisive in checks.values():
        answer = decisive
    elif all(value == otherwise for value in checks.values()):
        answer = otherwise
    else:
        answer = "unknown"
    return dict(effective=when, revision=receipt["revision"], rule=receipt["rule"],
                reported=receipt["answer"], replay=answer, checks=checks, evidence=evidence)


def compare(left, right):
    require(left["question"] == right["question"] and set(left["checks"]) == set(right["checks"]))
    # Intersect entire approvals before filtering by date or resolving conflicts.
    # The same line may have a different validity interval in another snapshot.
    def approvals(packet):
        return {json.dumps(row, sort_keys=True) for row in packet["permit"]}

    common = [json.loads(row) for row in sorted(approvals(left) & approvals(right))]
    a, b = replay(left, common), replay(right, common)
    differences = [key for key in AXES if a[key] != b[key]]
    if a["reported"] == b["reported"]:
        status = "same_answer"
    elif all(side["reported"] == side["replay"] != "unknown" for side in (a, b)):
        status = "explained"
    else:
        status = "unexplained"
    return dict(status=status, differences=differences, left=a, right=b)


def main():
    try:
        require(len(sys.argv) == 3)
        result = compare(load(sys.argv[1]), load(sys.argv[2]))
    except (OSError, ValueError, RecursionError):
        print("Cannot compare these receipts.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
