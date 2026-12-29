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


def observations(snapshot, projects):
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
    scoped = set()
    groups = defaultdict(list)
    for ref in sorted(set(roots.values())):
        row = records[ref]
        trigger = text(row["trigger"])
        symptom = text(row["symptom"])
        # A trial record, e.g. a timeout, may have no recognized measurement.
        if text(row["project"]) in projects:
            scoped.add(ref)
        count(row["seq"])
        test = TESTS.get(trigger)
        if test and symptom in (test.symptom, test.alternative):
            groups[trigger].append(row)
    return roots, scoped, groups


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
        item = {"test_id": key, "request_id": request_id,
                "evidence_refs": sorted(refs), "outcome": "pending"}
        if "result" in entry:
            result = entry["result"]
            require(count(result["version"]) == 1 and result["request_id"] == request_id)
            attempt_id = text(result["attempt_id"])
            strings(result["limitations"])
            evidence = strings(result["result_refs"])
            require(evidence <= context)
            require(refs.isdisjoint(roots.get(ref) for ref in evidence))
            outcome = result["outcome"]
            require(outcome in ("supported", "refuted", "failed", "inconclusive"))
            if outcome in ("supported", "refuted"):
                require(evidence)
            closed = count(entry["closed_seq"])
            require(all(sequence[ref] <= closed for ref in refs))
            item.update(outcome=outcome, closed_seq=closed, result_refs=sorted(evidence),
                        attempt_id=attempt_id, limitations=list(result["limitations"]))
        else:
            require("closed_seq" not in entry)
        prior[key].append(item)
    return prior


def citations(rows, symptom):
    return ", ".join(f'{row["project"]} [{row["ref"]}]' for row in rows
                     if row["symptom"] == symptom)


def candidate(key, rows, previous):
    test = TESTS[key]
    refs = [row["ref"] for row in rows]
    reason = (f"{citations(rows, test.symptom)} report {test.symptom} after {key}. "
              "The pattern spans projects. A direct check can separate a storage "
              "or index error from what the client shows.")
    contrary = citations(rows, test.alternative)
    if contrary:
        reason += f" Reports of {test.alternative} include {contrary}."
    if previous:
        if any(item["outcome"] == "pending" for item in previous):
            return None
        closed = max(item["closed_seq"] for item in previous)
        later = [row["ref"] for row in rows
                 if row["seq"] > closed and row["symptom"] == test.symptom]
        if not later:
            return None
        outcomes = sorted({item["outcome"] for item in previous})
        reason += (f' Previous outcomes include {", ".join(outcomes)}.'
                   f' New evidence since the last trial includes {", ".join(later)}.')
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


def select(snapshot, *, reviews=None):
    require(snapshot["complete"] is True)
    policy = snapshot["policy"]
    projects = strings(policy["projects"])
    topics = strings(policy["topics"])
    require(topics <= {test.topic for test in TESTS.values()})
    limit = count(policy["limit"])
    per_topic = count(policy["per_topic"])
    minutes = count(policy["minutes"])
    roots, scoped, groups = observations(snapshot, projects)
    prior = history(snapshot, roots, groups)
    trial_outputs = {roots[ref] for items in prior.values() for item in items
                     for ref in item.get("result_refs", []) if ref in roots}
    independent = scoped - trial_outputs
    ranked = []
    visible_prior = []
    for key, test in TESTS.items():
        if test.topic not in topics:
            continue
        # Dropping even a wholly disjoint request could repeat an exhausted test.
        for item in sorted(prior[key], key=lambda item: item["request_id"]):
            require(scoped.issuperset(item["evidence_refs"]))
            for ref in item.get("result_refs", []):
                if ref in roots:
                    require(roots[ref] in scoped)
            visible_prior.append(item)
        rows = [row for row in groups[key] if row["ref"] in independent]
        breadth = len({row["project"] for row in rows if row["symptom"] == test.symptom})
        if breadth >= 2:
            ranked.append((-breadth, test.minutes, key, rows))

    candidates = []
    used = Counter()
    for _, cost, key, rows in sorted(ranked):
        topic = TESTS[key].topic
        if len(candidates) >= limit or used[topic] >= per_topic or cost > minutes:
            continue
        if reviews is not None and key in reviews:
            proposal = reviews[key]
        else:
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
