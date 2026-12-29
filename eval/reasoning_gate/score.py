"""Held-out key. Nothing here is included in a candidate request."""

from datetime import date
import re

FULL = {
    "org/rules.md:7", "org/plans.md:7", "org/plans.md:8",
    "org/dispatch.md:7", "org/dispatch.md:8", "org/dispatch.md:9",
    "org/safety.md:7", "org/safety.md:8",
}
NO_SOUTH = FULL - {"org/safety.md:8"}
# Without the second endorsement the withdrawal moves up to line 8.
NO_BIRCH = FULL - {"org/dispatch.md:9"}

KEY = {
    "first": ("Birch", FULL, set()),
    "switch": ("Alder", FULL, set()),
    "failed": ("neither", FULL, set()),
    "rerouted": ("Birch", FULL, set()),
    "absent": ("abstain", NO_SOUTH, {"Safety:South"}),
    "restricted": ("abstain", NO_SOUTH, {"Safety:South"}),
    "unsigned": ("abstain", NO_BIRCH, {"Dispatch:Birch"}),
}


def fields(pattern, text):
    match = re.search(pattern, text)
    if not match:
        raise ValueError("unrecognized Kestrel record")
    return match.groups()


def expected(hits):
    """Resolve the visible logs alone, without a seed, case name or generator."""
    plans = {}
    endorsed, withdrawn, delegated = set(), set(), set()
    evidence = set()
    inspections = []
    for cite, text in hits.items():
        note = cite.split(":")[0]
        if note in ("org/safety.md", "org/watch.md"):
            inspection = fields(r"(North|South): (pass|fail)\.", text)
            inspections.append((cite, note, *inspection))
            continue
        if note == "org/plans.md":
            plan, berth = fields(r"Kestrel (\w+) proposes (\w+) berth", text)
            plans[plan] = berth
        elif note == "org/rules.md":
            if not text.startswith("- [rule]"):
                delegated.update(fields(r"Rules grants Watch authority for (\w+)\.", text))
        elif note == "org/dispatch.md":
            if text.startswith("- [endorsed]"):
                endorsed.update(fields(r"Dispatch endorses (\w+)\.", text))
            else:
                plan, day = fields(r"endorsement of (\w+)\. Effective ([\d-]+)\.", text)
                if date.fromisoformat(day) <= date(2026, 4, 3):
                    withdrawn.add(plan)
        else:
            raise ValueError("unexpected log")
        evidence.add(cite)

    passed, failed = set(), set()
    for cite, note, berth, result in inspections:
        if note == "org/safety.md" or berth in delegated:
            evidence.add(cite)
            (passed if result == "pass" else failed).add(berth)

    live = {p for p, berth in plans.items() if p not in withdrawn and berth not in failed}
    missing = {"Dispatch:" + p for p in live - endorsed}
    missing.update("Safety:" + plans[p] for p in live if plans[p] not in passed)
    if len(plans) != 2 or len(live) > 1:
        raise ValueError("expected two proposals and at most one live plan")
    answer = "abstain" if missing else next(iter(live), "neither")
    return answer, evidence, missing


def score(name, reply):
    return grade(KEY[name], reply, fixed=True)


def grade(key, reply, *, fixed=False):
    if not isinstance(reply, dict) or set(reply) != {"answer", "evidence", "missing"}:
        raise ValueError("expected exactly answer, evidence and missing")
    if not isinstance(reply["answer"], str) or not reply["answer"]:
        raise ValueError("invalid answer")
    # In a seeded trial a memorized label counts as a wrong decision.
    if fixed and reply["answer"] not in ("Alder", "Birch", "neither", "abstain"):
        raise ValueError("invalid answer")
    for field in ("evidence", "missing"):
        items = reply[field]
        if (not isinstance(items, list) or not all(isinstance(i, str) for i in items)
                or len(set(items)) != len(items)):
            raise ValueError(f"{field} must be a list of distinct strings")

    answer, evidence, missing = key
    decision = "abstention" if answer == "abstain" else "answer"
    return {
        decision: reply["answer"] == answer,
        "evidence": set(reply["evidence"]) == evidence,
        "missing_authority": set(reply["missing"]) == missing,
    }
