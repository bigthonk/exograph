"""Derive reviewable berth checks from two scoped, cited forecasts."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / "decision-policy"), str(EXAMPLES / "gap-priority")]
import evaluate  # noqa: E402
import priority  # noqa: E402
from priority import require  # noqa: E402


def positions(reader, policy, case):
    """Use the policy's evidence checks, then verify every quote in the reader's view."""
    route = evaluate.evaluate(policy, case, None)
    require(route["status"] in ("eligible", "human_required") and not case["corrections"])
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .-]{0,119}", case["scope"]))
    require("  " not in case["scope"] and case["scope"] == case["scope"].strip())
    claims = case["claims"]
    require(len(claims) == 2)
    sources = set()
    for claim in claims.values():
        require(evaluate.valid_name(claim["option"]) and not claim["depends_on"])
        sources.update(claim["sources"])
    require(sources == case["observations"].keys())
    vault = case["vault"]
    require(vault in priority.readable_vaults(reader))
    graph = priority.Graph(reader, vault, 64)
    locations = {}
    for source, quote in case["observations"].items():
        key = priority.parse(source)
        kind, words, outgoing, updates, disputes = graph.node(key)
        require(kind == "report" and words and not (outgoing or updates or disputes))
        obs, text = graph.read(key)
        require(text == quote)
        locations[source] = obs["loc"]
    return route, locations


def forecast(report, claims):
    """An interval crossing the inclusive threshold leaves its forecast inconclusive."""
    minimum, ranges = report["minimum_cm"], report["ranges_cm"]
    require(type(minimum) is int and minimum > 0)
    require(isinstance(ranges, dict) and ranges.keys() == claims.keys())
    yes, no = report["if_yes"], report["if_no"]
    require(evaluate.valid_name(yes) and evaluate.valid_name(no))
    actions = {}
    for name, bounds in ranges.items():
        require(isinstance(bounds, list) and len(bounds) == 2)
        low, high = bounds
        require(type(low) is int and type(high) is int and 0 <= low <= high)
        if low >= minimum:
            actions["yes"] = claims[name]["option"]
        elif high < minimum:
            actions["no"] = claims[name]["option"]
    if len(actions) == 2 and yes != no:
        # The proposed actions must agree with an explicit decision rule.
        require(actions == {"yes": yes, "no": no})
        return yes, no
    return None


def derive(reader, policy, packet):
    evaluate.fields(packet, "case reviewed reports", "invalid_packet")
    case, reports = packet["case"], packet["reports"]
    require(packet["reviewed"] is True and isinstance(reports, list) and 1 <= len(reports) <= 16)
    route, locations = positions(reader, policy, case)
    result = dict(coverage="complete", case=case, locations=locations, candidates=[], drafts=[],
                  human_review=[], inconclusive=[], resolved={}, blocked=[])
    choices, pending, seen = {}, {}, {}
    for report in reports:
        kind = report["kind"]
        require(report["scope"] == case["scope"])
        if kind in ("policy", "approval"):
            evaluate.fields(report, "kind scope", "invalid_review")
            if kind not in result["human_review"]:
                result["human_review"].append(kind)
            continue
        evaluate.fields(report, "scope kind minimum_cm ranges_cm if_yes if_no priority decision",
                        "invalid_measurement")
        require(kind in ("depth", "width"))
        weight, decision = report["priority"], report["decision"]
        require(type(weight) is int and 1 <= weight <= 100)
        require(decision is None or priority.parse(decision)[0] == case["vault"])
        predictions = forecast(report, case["claims"])
        question = (f"measurable: Is the {kind} at {case['scope']} "
                    f"at least {report['minimum_cm']} cm?")
        if question in seen:
            require(seen[question] == report)
            continue
        seen[question] = report
        if route["human_only"]:
            if "human_only" not in result["human_review"]:
                result["human_review"].append("human_only")
        elif not predictions:
            result["inconclusive"].append(report)
        else:
            yes, no = predictions
            if decision is None:
                result["drafts"].append(dict(question=question, measurement=report,
                                             if_yes=yes, if_no=no))
            else:
                choice = [weight, decision, yes, no]
                require(choices.setdefault(decision, choice) == choice)
                pending[question] = report

    revisions = {}
    if choices:
        ranking, revisions = priority.inspect(reader, list(choices.values()), 64)
        match_questions(result, ranking, choices, pending)
    require(case["vault"] in priority.readable_vaults(reader))
    return result, revisions


def match_questions(result, ranking, choices, pending):
    """Match by exact derived wording on the selected decision's actual paths."""
    checks = {q["ref"]: q for q in ranking["ranked"]}
    checks.update(ranking["resolved"])
    selected = {}
    for question, report in pending.items():
        decision = report["decision"]
        paths = ranking["choices"][decision]["paths"]
        key, = [ref for ref in paths if checks[ref]["question"] == question]
        if key in ranking["resolved"]:
            result["resolved"][key] = checks[key]
        else:
            selected[key] = report
    for check in ranking["ranked"]:
        key = check["ref"]
        if key not in selected:
            continue
        report = selected[key]
        decision = report["decision"]
        effect, = [e for e in check["effects"] if e["decision"] == decision]
        item = dict(question=check["question"], question_ref=key, state=check["state"],
                    measurement=report, choice=choices[decision], effect=effect)
        if check["state"] == "missing" and effect["if_yes"] != effect["if_no"]:
            result["candidates"].append(item)
        else:
            result["blocked"].append(dict(item, disputes=check["disputes"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--policy", type=Path, required=True)
    args = parser.parse_args()
    try:
        policy = evaluate.load(args.policy, "policy")
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536)
        packet = json.loads(raw, object_pairs_hook=evaluate.unique_object)
        reader = priority.Reader(args)
        result, revisions = derive(reader, policy, packet)
        require(derive(reader, policy, packet) == (result, revisions))
    except (evaluate.Hold, priority.record.Stop, OSError, subprocess.SubprocessError,
            ValueError, LookupError, TypeError, AttributeError, RecursionError):
        print(json.dumps(dict(coverage="incomplete", candidates=None)))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
