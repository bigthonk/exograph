"""Propose bounded, cross-project experiments from one reader's offline snapshot."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import sys


@dataclass(frozen=True)
class Test:
    topic: str
    minutes: int
    symptom: str
    alternative: str
    question: str
    hypotheses: tuple


TESTS = {
    "retry_after_ack_loss": Test(
        "writes", 6, "duplicate_save", "single_save",
        "Save one decision, drop its acknowledgement and retry the same write once. "
        "Are there two durable copies?",
        ("The retry saves the same decision twice.",
         "Only the display duplicates it. Storage contains one decision.")),
    "restart": Test(
        "writes", 7, "missing_save", "present_save",
        "Save a decision, wait for confirmation and restart. "
        "Is its ID absent from storage before opening the client?",
        ("Restart loses an acknowledged write.",
         "The client has a stale view. The ID survives restart.")),
    "rename": Test(
        "search", 4, "stale_hit", "no_hit",
        "Rename a document with a unique title, sync and query the index directly. "
        "Does the old title still return the document?",
        ("Rename leaves a stale index entry.",
         "Only the client caches the hit. The index has dropped the old title.")),
}


def require(condition):
    if not condition:
        raise ValueError("incomplete snapshot")


def text(value):
    require(isinstance(value, str) and value.strip())
    return value


def strings(values):
    require(isinstance(values, list))
    return {text(value) for value in values}


def count(value):
    require(type(value) is int and value >= 0)
    return value


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def origins(records):
    """Follow explicit copies once, even when they cross several reports."""
    roots = {}
    for ref in records:
        path = set()
        while ref not in roots:
            require(ref not in path and ref in records)
            path.add(ref)
            if "repeats" not in records[ref]:
                break
            ref = text(records[ref]["repeats"])
        root = roots.get(ref, ref)
        for alias in path:
            roots[alias] = root
    return roots


def observations(snapshot):
    readable = strings(snapshot["readable_refs"])
    records = {}
    require(isinstance(snapshot["records"], list))
    for row in snapshot["records"]:
        ref = text(row["ref"])
        if ref in readable:
            require(ref not in records and len(ref) <= 256)
            records[ref] = row
    require(records.keys() == readable)
    roots = origins(records)
    groups = defaultdict(list)
    for ref in sorted(set(roots.values())):
        row = records[ref]
        trigger = text(row["trigger"])
        symptom = text(row["symptom"])
        text(row["project"])
        count(row["seq"])
        if trigger in TESTS and TESTS[trigger].symptom == symptom:
            groups[trigger].append(row)
    return roots, groups


def history(snapshot, roots, groups):
    """Match canonical evidence to its test, independent of wording and request ID."""
    context = strings(snapshot.get("readable_context_refs", []))
    patterns = {row["ref"]: key for key, rows in groups.items() for row in rows}
    sequence = {row["ref"]: row["seq"] for rows in groups.values() for row in rows}
    prior = defaultdict(list)
    require(isinstance(snapshot["history"], list))
    seen = set()
    for entry in snapshot["history"]:
        request = entry["request"]
        request_id = text(request["id"])
        require(request_id not in seen and count(request["version"]) == 1)
        seen.add(request_id)
        require(strings(request["decision_refs"]) <= context)
        refs = {roots[ref] for ref in strings(request["evidence_refs"])}
        keys = {patterns[ref] for ref in refs}
        require(len(keys) == 1)
        key = keys.pop()
        require(request["test_id"] == key)
        item = {"test_id": key, "evidence_refs": sorted(refs), "outcome": "pending"}
        if "result" in entry:
            result = entry["result"]
            require(count(result["version"]) == 1 and result["request_id"] == request_id)
            text(result["attempt_id"])
            evidence = strings(result["result_refs"])
            require(evidence <= context)
            outcome = result["outcome"]
            require(outcome in ("supported", "refuted", "failed", "inconclusive"))
            if outcome in ("supported", "refuted"):
                require(evidence)
            closed = count(entry["closed_seq"])
            require(all(sequence[ref] <= closed for ref in refs))
            item.update(outcome=outcome, closed_seq=closed, result_refs=sorted(evidence))
        else:
            require("closed_seq" not in entry)
        prior[key].append(item)
    return prior


def candidate(key, rows, previous):
    test = TESTS[key]
    refs = [row["ref"] for row in rows]
    citations = ", ".join(f'{row["project"]} [{row["ref"]}]' for row in rows)
    reason = (f"{citations} report {test.symptom} after {key}. "
              "The pattern spans projects. A direct check can separate a storage "
              "or index error from what the client shows.")
    if previous:
        if any(item["outcome"] == "pending" for item in previous):
            return None
        latest = max(previous, key=lambda item: item["closed_seq"])
        later = [row["ref"] for row in rows if row["seq"] > latest["closed_seq"]]
        if not later:
            return None
        reason += f' New evidence after the {latest["outcome"]} result includes {", ".join(later)}.'
        earlier = sorted({item["outcome"] for item in previous} - {latest["outcome"]})
        if earlier:
            reason += f' Other recorded outcomes include {", ".join(earlier)}.'
    require(len(refs) <= 32)
    identity = json.dumps([key, refs]).encode()
    return {
        "request": {
            "version": 1,
            "id": "explore-" + hashlib.sha256(identity).hexdigest(),
            "question": test.question,
            "decision_refs": [],
            "evidence_refs": refs,
            "hypotheses": list(test.hypotheses),
            "test_id": key,
            "outcome_rules": {test.symptom: "supported", test.alternative: "refuted"},
            "max_attempts": 1,
        },
        "novelty_reason": reason,
        "estimated_resources": {"minutes": test.minutes},
        "stop_condition": f"Stop after one trial or {test.minutes} minutes, whichever comes first. "
                          "An unmeasured outcome cannot refute the hypothesis.",
    }


def select(snapshot):
    require(snapshot["complete"] is True)
    policy = snapshot["policy"]
    projects = strings(policy["projects"])
    topics = strings(policy["topics"])
    require(topics <= {test.topic for test in TESTS.values()})
    limit = count(policy["limit"])
    per_topic = count(policy["per_topic"])
    minutes = count(policy["minutes"])
    roots, groups = observations(snapshot)
    prior = history(snapshot, roots, groups)
    ranked = []
    visible_prior = []
    for key, test in TESTS.items():
        if test.topic not in topics:
            continue
        rows = [row for row in groups[key] if row["project"] in projects]
        scoped = {row["ref"] for row in rows}
        # Dropping even a wholly disjoint request could repeat an exhausted test.
        for item in prior[key]:
            require(scoped.issuperset(item["evidence_refs"]))
            visible_prior.append(item)
        breadth = len({row["project"] for row in rows})
        if breadth >= 2:
            ranked.append((-breadth, test.minutes, key, rows))

    candidates = []
    used = Counter()
    for _, cost, key, rows in sorted(ranked):
        topic = TESTS[key].topic
        if len(candidates) >= limit or used[topic] >= per_topic or cost > minutes:
            continue
        proposal = candidate(key, rows, prior[key])
        if proposal:
            candidates.append(proposal)
            minutes -= cost
            used[topic] += 1
    return {"coverage": "complete", "candidates": candidates, "prior": visible_prior}


def propose(snapshot):
    try:
        return select(snapshot)
    except (IndexError, KeyError, TypeError, ValueError):
        return {"coverage": "incomplete", "candidates": [], "prior": []}


if __name__ == "__main__":
    try:
        snapshot = json.load(sys.stdin, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        sys.exit("Invalid snapshot JSON")
    report = propose(snapshot)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["coverage"] == "complete" else 1)
