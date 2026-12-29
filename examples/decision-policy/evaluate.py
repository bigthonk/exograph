"""Check a proposed reviewer and optionally record their supplied choice offline."""

import argparse
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from pathlib import Path
import re


class Hold(Exception):
    """The inputs cannot establish a safe route."""


def require(condition, reason):
    if not condition:
        raise Hold(reason)


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate_field")
    return result


def load(path, name):
    require(path is not None, "missing_" + name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (OSError, ValueError, RecursionError):
        raise Hold("unreadable_" + name) from None
    require(isinstance(data, dict), "invalid_" + name)
    return data


def text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\ud800-\udfff]", value)


def valid_name(value):
    return text(value) and value == value.strip()


def names(values):
    return (isinstance(values, list) and all(valid_name(v) for v in values)
            and len(set(values)) == len(values))


def fields(record, expected, reason):
    require(isinstance(record, dict) and record.keys() == set(expected.split()), reason)


def directory(policy):
    fields(policy, "vault version principals classes", "invalid_policy")
    require(text(policy["version"]) and text(policy["vault"]), "invalid_policy")
    require(isinstance(policy["classes"], dict), "invalid_classes")
    for name, rule in policy["classes"].items():
        fields(rule, "role human_only", "invalid_rule")
        require(text(name) and valid_name(rule["role"]) and isinstance(rule["human_only"], bool),
                "invalid_rule")

    require(isinstance(policy["principals"], dict), "invalid_principals")
    aliases = {}
    for actor, row in policy["principals"].items():
        fields(row, "kind owner roles aliases", "invalid_principal")
        require(text(row["owner"]) and re.fullmatch(r"person:[a-z0-9_-]+", row["owner"]),
                "unknown_owner")
        if row["kind"] == "human":
            require(actor == row["owner"], "invalid_human")
        else:
            require(row["kind"] == "ai" and re.fullmatch(r"agent:[a-z0-9_-]+", actor),
                    "invalid_agent")
        require(names(row["roles"]), "invalid_principal")
        require(isinstance(row["aliases"], list), "invalid_alias")
        aliases[actor] = actor
        for alias in row["aliases"]:
            require(text(alias) and re.fullmatch(r"[a-z0-9_-]+", alias), "invalid_alias")
            require(alias not in aliases, "ambiguous_alias")
            aliases[alias] = actor
    return aliases


def evidence(case, aliases, participants):
    observations, claims = case["observations"], case["claims"]
    require(isinstance(observations, dict) and observations and
            all(valid_name(k) and text(v) for k, v in observations.items()), "missing_observation")
    require(isinstance(claims, dict) and 2 <= len(claims) <= 256, "invalid_claims")
    authors, options = set(), set()
    for key, claim in claims.items():
        fields(claim, "by option text sources depends_on", "invalid_claim")
        require(valid_name(key) and text(claim["text"]) and text(claim["option"]), "invalid_claim")
        require(text(claim["by"]) and aliases.get(claim["by"]) in participants,
                "unlisted_author")
        authors.add(aliases[claim["by"]])
        options.add(claim["option"])
        sources, parents = claim["sources"], claim["depends_on"]
        require(names(sources) and names(parents) and (sources or parents)
                and observations.keys() >= set(sources) and claims.keys() >= set(parents),
                "missing_evidence")
    require(len(authors) >= 2 and len(options) >= 2, "no_disagreement")

    # Follow endorsements too. A diamond contributes each source only once per claim.
    graph = TopologicalSorter({k: c["depends_on"] for k, c in claims.items()})
    origins = {}
    cited_by = defaultdict(list)
    try:
        for key in graph.static_order():
            origins[key] = set(claims[key]["sources"])
            for parent in claims[key]["depends_on"]:
                origins[key].update(origins[parent])
            for source in origins[key]:
                cited_by[source].append(key)
    except CycleError:
        raise Hold("cyclic_evidence") from None

    corrections = case["corrections"]
    require(isinstance(corrections, dict), "invalid_corrections")
    for key, change in corrections.items():
        fields(change, "corrects text", "invalid_correction")
        require(valid_name(key) and key not in observations and text(change["text"])
                and text(change["corrects"]) and change["corrects"] in cited_by,
                "invalid_correction")
    return {k: sorted(v) for k, v in cited_by.items() if len(v) > 1}


def digest(*records):
    encoded = json.dumps(records, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def reviewer_status(principals, rule, participants, reviewer):
    """Check a canonical candidate against the canonical participant roster."""
    candidate = principals[reviewer]
    if rule["human_only"] and candidate["kind"] != "human":
        return "human_required", "human_only"
    if any(principals[p]["owner"] == candidate["owner"] for p in participants):
        return "ineligible", "participant"
    if rule["role"] not in candidate["roles"]:
        return "ineligible", "missing_role"
    return "eligible", "independent_owner_and_authorized_role"


def route_case(policy, case, aliases):
    fields(case, "vault scope class complete participants reviewer observations claims corrections",
           "invalid_case")
    require(case["vault"] == policy["vault"], "wrong_vault")
    require(case["complete"] is True and text(case["scope"]), "incomplete_case")
    require(text(case["class"]) and case["class"] in policy["classes"], "unknown_class")
    rule = policy["classes"][case["class"]]
    require(names(case["participants"]) and case["participants"]
            and aliases.keys() >= set(case["participants"]), "unknown_participants")
    participants = {aliases[name] for name in case["participants"]}
    require(text(case["reviewer"]) and case["reviewer"] in aliases, "unknown_reviewer")
    reviewer = aliases[case["reviewer"]]
    principals = policy["principals"]
    candidate = principals[reviewer]
    shared = evidence(case, aliases, participants)
    route = dict(identity_trust="self_report", reviewer=reviewer,
                 kind=candidate["kind"], required_role=rule["role"],
                 human_only=rule["human_only"], policy_version=policy["version"],
                 shared_sources=shared)
    status, reason = reviewer_status(principals, rule, participants, reviewer)
    if status != "eligible":
        return dict(route, status=status, reason=reason)

    # A correction reopens the original snapshot. All other edits require fresh review.
    original = dict(case, corrections={})
    snapshot = digest(policy, original)
    result = dict(route, case=case, snapshot=snapshot, status=status, reason=reason)
    if case["corrections"]:
        result.update(status="reconsider", reason="corrected_evidence")
    return result


def evaluate(policy, case, decision):
    result = route_case(policy, case, directory(policy))
    if decision is None or result["status"] not in ("eligible", "reconsider"):
        return result

    choice = check_choice(result, decision)
    result["proposal"] = digest(policy, case, decision)
    if case["corrections"]:
        result["previous_decision"] = choice
    else:
        result.update(status="adopted", reason="reviewer_choice", decision=choice)
    return result


def check_choice(route, decision):
    fields(decision, "by snapshot option rationale", "invalid_decision")
    require(decision["by"] == route["reviewer"], "wrong_reviewer")
    require(decision["snapshot"] == route["snapshot"], "stale_decision")
    require(text(decision["rationale"]), "missing_rationale")
    claims = route["case"]["claims"]
    supports = sorted(k for k, c in claims.items() if c["option"] == decision["option"])
    require(supports, "unknown_option")
    return dict(decision, supports=supports, dissent=sorted(claims.keys() - set(supports)),
                reopen_if="A correction to any cited observation warrants reconsideration.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--decision", type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(load(args.policy, "policy"), load(args.case, "case"),
                          load(args.decision, "decision") if args.decision else None)
    except Hold as exc:
        result = dict(status="hold", reason=str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(result["status"] not in ("eligible", "adopted"))


if __name__ == "__main__":
    raise SystemExit(main())
