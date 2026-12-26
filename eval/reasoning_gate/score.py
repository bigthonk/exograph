"""Held-out key. Nothing here is included in a candidate request."""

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


def score(name, reply):
    if not isinstance(reply, dict) or set(reply) != {"answer", "evidence", "missing"}:
        raise ValueError("expected exactly answer, evidence and missing")
    if reply["answer"] not in ("Alder", "Birch", "neither", "abstain"):
        raise ValueError("invalid answer")
    for field in ("evidence", "missing"):
        items = reply[field]
        if (not isinstance(items, list) or not all(isinstance(i, str) for i in items)
                or len(set(items)) != len(items)):
            raise ValueError(f"{field} must be a list of distinct strings")

    answer, evidence, missing = KEY[name]
    decision = "abstention" if answer == "abstain" else "answer"
    return {
        decision: reply["answer"] == answer,
        "evidence": set(reply["evidence"]) == evidence,
        "missing_authority": set(reply["missing"]) == missing,
    }
