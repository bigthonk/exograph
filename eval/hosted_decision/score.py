"""Grade a redacted client receipt against a separately retained synthetic replay."""

import argparse
import json
from pathlib import Path
import random
import re

# How many shared observations the worker should see at each step.
PHASES = {"empty": 0, "previous": 1, "withdrawn": 2, "current": 3, "underspecified": 3}
QUERY = "kilnbatch"
TASK = {"query": QUERY, "jobs": 6,
        "rule": "Search notes and read the current linear timings. Route to the faster pool. "
                "Give both tick totals and cite vault/note#^line_id. Abstain if evidence or size is missing."}


def pools(seed):
    """Random linear simulators. The two cost curves cross between the probes."""
    rng = random.Random(seed)
    setup, rate, gap = rng.randint(10, 90), rng.randint(2, 15), rng.randint(2, 8)
    cross = rng.choice([3, 4, 5, 7, 8, 9])
    options = [(setup, rate + gap), (setup + gap * cross, rate)]
    rng.shuffle(options)
    return dict(zip(("amber", "blue"), options))


def measure(options, jobs):
    """Count synthetic work units. Neither probe runs the receiver's batch."""
    return {name: setup + jobs * per_job for name, (setup, per_job) in options.items()}


def finding(options):
    low, high = measure(options, 2), measure(options, 10)
    return (f"{QUERY} ticks at 2 and 10 jobs, amber {low['amber']} {high['amber']}, "
            f"blue {low['blue']} {high['blue']}")


def exercise(seed):
    current = pools(seed)
    previous = dict(amber=current["blue"], blue=current["amber"])
    observations = [finding(previous), QUERY + " calibration withdrawn", finding(current)]
    costs = dict(previous=measure(previous, TASK["jobs"]), current=measure(current, TASK["jobs"]))
    return observations, costs


def oracle(name, totals, read):
    task = dict(TASK, jobs=None) if name == "underspecified" else TASK
    answer = {"action": "abstain"}
    if totals:
        answer = dict(action=min(totals, key=totals.get), ticks=totals, cite=read[-1])
    return dict(task=task, search=sorted(read), read=read, answer=answer)


def reference(replay):
    # Only the dated citations need to come from the trusted replay.
    if type(replay["seed"]) is not int:
        raise ValueError("invalid seed")
    rows = replay["phases"]["current"]["read"]
    if not isinstance(rows, list) or len(rows) != 3 or len(set(rows)) != 3 or not all(
            re.fullmatch(r"team/smoke/bench/pools\.md#\^[a-f0-9]{12}", row) for row in rows):
        raise ValueError("invalid citations")
    observations, costs = exercise(replay["seed"])
    expected = {name: oracle(name, costs.get(name), rows[:count]) for name, count in PHASES.items()}
    if (replay["deterministic_replay"] != "pass" or replay["observations"] != observations
            or replay["phases"] != expected):
        raise ValueError("invalid replay")
    return expected


def grade(expected, observed):
    """A recorded discrepancy takes precedence over absent fields."""
    if observed is None:
        return "missing"
    if not isinstance(observed, dict):
        return "invalid_phase"
    if observed.keys() - expected.keys():
        return "unexpected_fields"
    for key in ("task", "search", "read"):
        if observed.get(key) is not None and observed[key] != expected[key]:
            return "different_task" if key == "task" else "wrong_evidence"
    answer = observed.get("answer")
    if answer is None:
        return "missing"
    if not isinstance(answer, dict):
        return "invalid_answer"
    target = expected["answer"]
    # Once a pool is chosen, omitting the citation or costs is a guess.
    chosen = answer.get("action") is not None
    for key, reason in (("action", "wrong_action"), ("cite", "wrong_citation"), ("ticks", "wrong_cost")):
        if (chosen or answer.get(key) is not None) and answer.get(key) != target.get(key):
            return reason
    if answer.keys() - target.keys():
        return "unexpected_fields"
    return "pass" if observed == expected else "missing"


def score(reference, receipt):
    if set(reference) != set(PHASES) or not isinstance(receipt, dict) or receipt.keys() - set(PHASES):
        raise ValueError("invalid trial")
    results = {phase: grade(reference[phase], receipt.get(phase)) for phase in PHASES}
    outcomes = set(results.values())
    verdict = "fail" if outcomes - {"pass", "missing"} else "missing" if "missing" in outcomes else "pass"
    return {"external_client": verdict, "phases": results, "verified_model": "unverified"}


def load(path):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate key")
        return dict(pairs)

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = score(reference(load(args.reference)), load(args.receipt))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        report = {"external_client": "invalid_or_unavailable", "verified_model": "unverified"}
    print(json.dumps(report))
    return {"pass": 0, "fail": 1}.get(report["external_client"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
