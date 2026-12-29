"""Compare proposed measurements for one reader. No scheduling or execution."""

import argparse
import hashlib
from itertools import combinations
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "exploration"))
from explore import TESTS, count, require, unique_object  # noqa: E402

MAX_BYTES = 256 * 1024
MAX_OPTIONS = 32
IDENTITY = ("operation", "replace", "premises", "authorization")


def label(value):
    require(isinstance(value, str) and 0 < len(value) <= 256 and value.strip() == value)
    value.encode("utf-8")
    return value


def validate(option, hypotheses):
    require(isinstance(option, dict) and option.keys() == {*IDENTITY, "cost", "predict"})
    require(count(option["cost"]) > 0)
    label(option["operation"])
    label(option["authorization"])
    for field in ("premises", "replace"):
        values = option[field]
        require(isinstance(values, dict) and values)
        for name, value in values.items():
            label(name)
            label(value)
            require(field != "replace" or name != value)
    predictions = option["predict"]
    require(isinstance(predictions, dict) and predictions.keys() <= set(hypotheses))
    for reading in predictions.values():
        label(reading)
    if len(predictions) != 2:
        return "missing predictions"
    if len(set(predictions.values())) == 1:
        return "identical predictions"
    return None


def current(report):
    """The proposer returns at most one current request per registered test."""
    require(isinstance(report["candidates"], list))
    questions = {}
    for candidate in report["candidates"]:
        request = candidate["request"]
        test = request["test_id"]
        require(test not in questions and count(request["version"]) == 1)
        require(request["decision_refs"] == [] and request["question"] == TESTS[test].question)
        require(request["hypotheses"] == list(TESTS[test].hypotheses))
        # Bind the permission lookup to the exact v1 evidence, as in explore.candidate.
        refs = request["evidence_refs"]
        require(isinstance(refs, list) and 2 <= len(refs) <= 32)
        require(all(isinstance(ref, str) and ref.strip() and len(ref) <= 256 for ref in refs))
        require(refs == sorted(set(refs)))
        identity = json.dumps([test, refs]).encode()
        require(request["id"] == "explore-" + hashlib.sha256(identity).hexdigest())
        questions[test] = label(request["id"])
    require(len(set(questions.values())) == len(questions))
    return dict(sorted(questions.items()))


def run_id(option):
    return json.dumps([option[k] for k in IDENTITY], sort_keys=True)


def measurements(options, eligible):
    """Charge one price for a replay. A question can only interpret it one way."""
    groups = {}
    prices = {}
    for key, option in options.items():
        identity = run_id(option)
        require(prices.setdefault(identity, option["cost"]) == option["cost"])
        group = groups.setdefault(identity, {})
        alias = group.setdefault(key[0], key)
        require(options[alias]["predict"] == option["predict"])
    for group in groups.values():
        readings = [key for key in group.values() if key in eligible]
        if readings:
            yield readings


def rejected_overlaps(options):
    rejected = []
    for left, right in combinations(options, 2):
        if left[0] == right[0]:
            continue
        differences = [k for k in IDENTITY if options[left][k] != options[right][k]]
        if differences:
            rejected.append(dict(pair=[list(left), list(right)], differences=differences))
    return rejected


def choose(questions, options, groups, budget):
    # For each exact set of questions, retain the cheapest way to cover it
    # using the groups visited so far. A future group's cost is independent.
    best = {frozenset(): (0, 0, [])}
    for group in groups:
        price = options[group[0]]["cost"]
        covers = frozenset(test for test, _ in group)
        for previous, (cost, size, plan) in list(best.items()):
            if cost + price > budget:
                continue
            union = previous | covers
            candidate = (cost + price, size + 1, plan + [group])
            if union not in best or candidate < best[union]:
                best[union] = candidate

    covered = min(best, key=lambda tests: (-len(tests), best[tests]))
    cost, _, plan = best[covered]
    eligible = {test for test, _ in options}
    remaining = {test: "budget trade-off" if test in eligible else "no eligible experiment"
                 for test in questions if test not in covered}
    selected = []
    for group in plan:
        first = options[group[0]]
        selected.append(dict(operation=first["operation"], cost=first["cost"],
                             readings=[dict(test=test, option=name,
                                            predict=options[test, name]["predict"])
                                       for test, name in group]))
    return dict(cost=cost, measurements=selected, covered=sorted(covered), remaining=remaining)


def compare(report, allowed, budget):
    count(budget)
    if report["coverage"] == "incomplete":
        return dict(status="incomplete", reason="incomplete proposal coverage")
    require(report["coverage"] == "complete" and isinstance(allowed, dict))
    questions = current(report)
    options = {}
    eligible = {}
    excluded = []
    incomplete = False
    for test, request_id in questions.items():
        # Never enumerate alternatives for absent or superseded requests.
        if request_id not in allowed:
            incomplete = True
            excluded.append(dict(test=test, reason="missing permissions"))
            continue
        choices = allowed[request_id]
        require(isinstance(choices, dict))
        require(len(options) + len(choices) <= MAX_OPTIONS)
        for name, option in sorted(choices.items()):
            reason = validate(option, TESTS[test].hypotheses)
            key = (test, label(name))
            options[key] = option
            if reason:
                excluded.append(dict(test=test, option=name, reason=reason))
                if reason == "missing predictions":
                    incomplete = True
            else:
                eligible[key] = option

    groups = measurements(options, eligible)
    # Bind even details omitted from the plan, without including out-of-scope rows.
    snapshot = {key: allowed[key] for key in questions.values() if key in allowed}
    snapshot_id = hashlib.sha256(json.dumps([budget, snapshot], sort_keys=True).encode()).hexdigest()
    return dict(status="incomplete" if incomplete else "complete", budget=budget,
                snapshot_id=snapshot_id,
                interpretation="Proposals only. No result or decision is implied.",
                questions=questions, excluded=excluded,
                rejected_overlaps=rejected_overlaps(eligible),
                portfolio=choose(questions, eligible, groups, budget),
                per_question=choose(questions, eligible, [[key] for key in eligible], budget))


def selected(plan, questions, permissions):
    """Resolve a plan's local names against its own permission snapshot."""
    for measurement in plan["measurements"]:
        readings = [[r["test"], r["option"]] for r in measurement["readings"]]
        test, name = readings[0]
        identity = run_id(permissions[questions[test]][name])
        yield identity, dict(operation=measurement["operation"], cost=measurement["cost"],
                             readings=readings)


def explain(before, after, original, allowed):
    questions = after["questions"]
    previous = dict(selected(before["portfolio"], questions, original))
    retained = [run for identity, run in selected(after["portfolio"], questions, allowed)
                if identity in previous]
    lost = sorted(set(before["portfolio"]["covered"]) - set(after["portfolio"]["covered"]))
    removed = []
    affected = set(lost)
    for identity, run in previous.items():
        for test, name in run["readings"]:
            request = questions[test]
            # An alias still permits this reading. A grant to another test does not.
            if not any(run_id(option) == identity for option in allowed[request].values()):
                removed.append(dict(test=test, option=name,
                                    authorization=original[request][name]["authorization"]))
                affected.add(test)

    independent = {}
    for test in sorted(affected):
        independent[test] = [
            dict(option=name, authorization=option["authorization"], cost=option["cost"],
                 fits_alone=option["cost"] <= after["budget"])
            for name, option in sorted(allowed[questions[test]].items())
            if validate(option, TESTS[test].hypotheses) is None]
    return dict(saved_cost=before["portfolio"]["cost"], saved_covered=before["portfolio"]["covered"],
                snapshot_checked="snapshot_id" in before,
                retained=retained, removed_permissions=removed, lost=lost, independent=independent)


def replan(report, allowed, saved, original):
    """Only compare complete snapshots of the same current requests."""
    if report["coverage"] == "incomplete" or saved["status"] == "incomplete":
        return dict(status="incomplete", reason="incomplete proposals or saved plan")
    require(report["coverage"] == "complete" and saved["status"] == "complete")
    if current(report) != saved["questions"]:
        return dict(status="incomplete", reason="different request sets")
    budget = count(saved["budget"])
    before = compare(report, original, budget)
    if before["status"] == "incomplete":
        return dict(status="incomplete", reason="incomplete original permissions or predictions")
    if "snapshot_id" not in saved:  # Reports from before --saved only record the selection.
        del before["snapshot_id"]
    require(before == saved)
    after = compare(report, allowed, budget)
    if after["status"] == "complete":
        after["comparison"] = explain(before, after, original, allowed)
    return after


def read(stream):
    data = stream.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)


def load(path):
    with path.open("rb") as stream:
        return read(stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--budget", type=int)
    mode.add_argument("--saved", nargs=2, type=Path, metavar=("PLAN", "ORIGINAL_ALLOWED"),
                      help="compare with a saved report under its original budget")
    parser.add_argument("allowed", type=Path, help="permitted options by current request ID")
    args = parser.parse_args()
    try:
        report = read(sys.stdin.buffer)
        allowed = load(args.allowed)
        if args.saved:
            answer = replan(report, allowed, load(args.saved[0]), load(args.saved[1]))
        else:
            answer = compare(report, allowed, args.budget)
    except (OSError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        parser.error("invalid or unavailable proposals, permissions, budget or saved plan")
    print(json.dumps(answer, indent=2, sort_keys=True))
    return int(answer["status"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
