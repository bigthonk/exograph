"""Refer the remaining policy choice after a recorded replay matches one prediction."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evaluate import Hold, digest, directory, fields, load, names, require, reviewer_status, valid_name


def check_location(loc):
    fields(loc, "vault note checksum lines", "missing_citation")
    lines = loc["lines"]
    require(valid_name(loc["vault"]) and valid_name(loc["note"])
            and valid_name(loc["checksum"]) and re.fullmatch("sha256:[0-9a-f]{64}", loc["checksum"])
            and isinstance(lines, list) and len(lines) == 2
            and all(type(n) is int for n in lines) and 0 < lines[0] <= lines[1],
            "missing_citation")


def compare(plan, receipt):
    """Compare the whole vector, including controls, against the pinned proposal."""
    fields(receipt, "source plan_digest observed", "incomplete_receipt")
    require(valid_name(receipt["source"]), "missing_citation")
    protocol = plan["protocol"]
    predictions = protocol["predict"]
    controls = protocol["controls"]
    changes = protocol["replace"]
    require(valid_name(protocol["name"]) and isinstance(predictions, dict)
            and len(predictions) == 2 and names(list(predictions))
            and predictions.keys() == plan["causes"].keys()
            and isinstance(changes, dict) and changes and changes.keys() <= predictions.keys()
            and all(valid_name(v) for v in changes.values()), "invalid_protocol")
    require(isinstance(controls, dict) and names(list(controls)), "invalid_controls")
    for loc in controls.values():
        check_location(loc)

    observed = receipt["observed"]
    require(isinstance(observed, dict) and names(list(observed))
            and all(v in ("pass", "fail") for v in observed.values()), "invalid_observation")
    require(controls.keys() < observed.keys(), "incomplete_receipt")
    for vector in predictions.values():
        require(isinstance(vector, dict) and vector.keys() == observed.keys()
                and all(v in ("pass", "fail") for v in vector.values())
                and all(vector[k] == "pass" for k in controls), "incomplete_comparison")
    left, right = predictions.values()
    differences = {k for k in observed if left[k] != right[k]}
    require(differences and names(protocol["distinguish_on"])
            and differences == set(protocol["distinguish_on"]), "ambiguous_predictions")
    if any(observed[k] != "pass" for k in controls):
        return dict(status="unresolved", reason="failed_control")
    for key, vector in predictions.items():
        if vector == observed:
            return dict(confirmed=key, replay=protocol["name"], substitution=changes,
                        predictions=predictions, controls=sorted(controls), receipt=receipt)
    return dict(status="unresolved", reason="no_matching_prediction")


def positions(disagreement, credits, predictions, participants, aliases):
    """Attach the operator's attributions without dropping the losing prediction."""
    require(disagreement.get("status") == "open" and disagreement.get("gaps") == [],
            "incomplete_disagreement")
    rows = disagreement["propositions"]
    require(isinstance(rows, list) and isinstance(credits, list) and len(rows) == len(credits),
            "missing_attribution")
    expected = {
        "observable prediction": "claim loc kind prediction",
        "policy condition": "claim loc kind question",
        "unresolved mixture": "claim loc kind prediction question",
    }
    result = []
    for row, credit in zip(rows, credits):
        require(row["kind"] in expected, "invalid_proposition")
        check_location(row.get("loc"))
        fields(row, expected[row["kind"]], "invalid_proposition")
        fields(credit, "by option" if "question" in row else "by", "invalid_attribution")
        require(valid_name(row["claim"]), "invalid_proposition")
        require(valid_name(credit["by"]) and aliases.get(credit["by"]) in participants,
                "unlisted_author")
        if "prediction" in row:
            require(valid_name(row["prediction"]) and row["prediction"] in predictions,
                    "unknown_prediction")
        if "question" in row:
            require(valid_name(row["question"]) and valid_name(credit["option"]),
                    "invalid_position")
        result.append(dict(row, **credit))
    choices = [row for row in result if "question" in row]
    require(2 <= len(choices) <= 256 and len({row["option"] for row in choices}) >= 2
            and len({aliases[row["by"]] for row in choices}) >= 2, "no_disagreement")
    return result


def destination_for(principals, rule, participants, candidates):
    """Select in preference order, explaining an empty route without naming rejects."""
    rejections = set()
    for candidate in candidates:
        status, reason = reviewer_status(principals, rule, participants, candidate)
        if status == "eligible":
            return dict(status="referred", destination=candidate, reason="independent_reviewer")
        rejections.add("human_required" if status == "human_required" else reason)

    # When humans were considered, explain what kept those humans out.
    reasons = rejections - {"human_required"} or rejections
    reason = "no_candidates"
    if reasons:
        reason = next(iter(reasons)) if len(reasons) == 1 else "no_eligible_reviewer"
    return dict(status="pending", destination=None, reason=reason, rejections=sorted(rejections))


def refer(policy, case, plan, reviewers):
    fields(case, "vault class scope complete participants attributions receipt", "invalid_case")
    aliases = directory(policy)
    require(case["vault"] == policy["vault"], "wrong_vault")
    require(case["complete"] is True and valid_name(case["scope"]), "incomplete_case")
    require(valid_name(case["class"]) and case["class"] in policy["classes"], "unknown_class")
    rule = policy["classes"][case["class"]]
    require(names(case["participants"]) and aliases.keys() >= set(case["participants"]),
            "unknown_participants")
    participants = {aliases[p] for p in case["participants"]}
    require(names(reviewers) and aliases.keys() >= set(reviewers), "unknown_reviewers")
    require(plan.get("status") == "proposed", "missing_proposal")
    require(case["receipt"]["plan_digest"] == digest(plan), "changed_plan")
    rows = positions(plan["disagreement"], case["attributions"], plan["causes"],
                     participants, aliases)
    facts = compare(plan, case["receipt"])
    if "status" in facts:
        return facts

    # Even someone who made only a prediction counts for independence.
    route = destination_for(policy["principals"], rule, participants,
                            [aliases[name] for name in reviewers])
    return dict(route, required_role=rule["role"],
                human_only=rule["human_only"], identity_trust="self_report",
                policy_version=policy["version"], vault=case["vault"],
                decision_class=case["class"], question=case["scope"],
                evidence=dict(facts, positions=rows), choice="pending",
                authorized=False, new_trials=[])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("--policy", "--case", "--plan"):
        parser.add_argument(flag, type=Path, required=True)
    parser.add_argument("--reviewer", action="append", default=[],
                        help="available candidate in preference order (repeatable)")
    args = parser.parse_args()
    try:
        result = refer(load(args.policy, "policy"), load(args.case, "case"),
                       load(args.plan, "plan"), args.reviewer)
    except Hold as exc:
        result = dict(status="hold", reason=str(exc))
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        result = dict(status="hold", reason="invalid_input")
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(result["status"] != "referred")


if __name__ == "__main__":
    raise SystemExit(main())
