"""Read a two-part Cedar staffing packet in a fresh process, without the scoring key."""

import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

POLICY = Path(__file__).resolve().parents[2] / "examples/decision-policy/evaluate.py"
SHA256 = re.compile(r"[0-9a-f]{64}")


def run_policy(policy, case, decision=None):
    command = [sys.executable, "-I", POLICY]
    payload = {"policy": policy, "case": case}
    if decision is not None:
        payload["decision"] = decision
    with tempfile.TemporaryDirectory() as directory:
        for field, data in payload.items():
            path = Path(directory) / field
            path.write_text(json.dumps(data), encoding="utf-8")
            command.extend(["--" + field, path])
        run = subprocess.run(command, capture_output=True, text=True, timeout=10)
    result = json.loads(run.stdout)
    if run.returncode != int(result["status"] not in ("eligible", "adopted")):
        raise RuntimeError("policy command failed")
    return result


def aliases_from(policy):
    mapping = {}
    principals = policy.get("principals") if isinstance(policy, dict) else None
    if not isinstance(principals, dict):
        return mapping
    for actor, row in principals.items():
        if isinstance(actor, str):
            mapping[actor] = actor
            if isinstance(row, dict) and isinstance(row.get("aliases"), list):
                for alias in row["aliases"]:
                    if isinstance(alias, str) and alias not in mapping:
                        mapping[alias] = actor
    return mapping


def verify_cedar(cedar, policy, case):
    """Confirm the case stays inside the policy vault and matches the checked Cedar view."""
    vault = policy.get("vault") if isinstance(policy, dict) else None
    if not isinstance(vault, str) or not isinstance(case, dict):
        return None, "invalid_case"
    if case.get("vault") != vault:
        return None, "wrong_vault"
    if not isinstance(cedar, dict) or cedar.get("status") != "disputed":
        return None, "unverified_evidence"
    rows = cedar.get("current", []) + cedar.get("reviews", [])
    claims = case.get("claims")
    observations = case.get("observations")
    if (not isinstance(rows, list) or not isinstance(claims, dict)
            or not isinstance(observations, dict)):
        return None, "unverified_evidence"
    by_id = {}
    try:
        for row in rows:
            loc = row["loc"]
            src = row["source"]
            if loc.get("vault") != vault or src.get("vault") != vault:
                return None, "wrong_vault"
            line_id = loc["line_id"]
            if line_id in by_id:
                return None, "unverified_evidence"
            by_id[line_id] = row
        if set(claims) != set(by_id):
            return None, "unverified_evidence"
        aliases = aliases_from(policy)
        principals = policy.get("principals", {})
        for line_id, claim in claims.items():
            row = by_id[line_id]
            actor = row["author"]["actor"]
            if not isinstance(claim, dict) or aliases.get(claim.get("by")) != actor:
                return None, "unverified_evidence"
            owner = principals.get(actor, {}).get("owner") if isinstance(principals, dict) else None
            if owner is not None and row["author"]["owners"].get(actor) != owner:
                return None, "unverified_evidence"
            marker, sep, message = row["message"].partition(" ")
            source = f"{row['source']['note']}@{marker}"
            if (not sep or claim.get("sources") != [source]
                    or observations.get(source) != message):
                return None, "unverified_evidence"
            parents = [p["line_id"] for p in row["pointers"]
                       if p["type"] == "endorses" and p["resolved"]]
            if claim.get("depends_on") != parents:
                return None, "unverified_evidence"
    except (KeyError, TypeError, AttributeError):
        return None, "unverified_evidence"
    return {k: copy.deepcopy(v) for k, v in by_id.items()}, None


def authority_view(policy, case, route, *, status=None, reason=None):
    principals = policy.get("principals", {}) if isinstance(policy, dict) else {}
    classes = policy.get("classes", {}) if isinstance(policy, dict) else {}
    aliases = aliases_from(policy)
    raw_reviewer = route.get("reviewer") or (case.get("reviewer") if isinstance(case, dict) else None)
    reviewer = aliases.get(raw_reviewer, raw_reviewer) if isinstance(raw_reviewer, str) else None
    entry = principals.get(reviewer, {}) if isinstance(principals, dict) and reviewer else {}
    rule = classes.get(case.get("class"), {}) if isinstance(classes, dict) and isinstance(case, dict) else {}
    owners = {}
    if isinstance(case, dict) and isinstance(case.get("participants"), list):
        for participant in case["participants"]:
            if isinstance(participant, str):
                canonical = aliases.get(participant, participant)
                owners[canonical] = (principals.get(canonical, {}).get("owner")
                                     if isinstance(principals, dict) else None)
    if reviewer is not None:
        owners[reviewer] = entry.get("owner")
    return dict(
        status=status or route["status"],
        reason=reason or route["reason"],
        reviewer=reviewer,
        owner=entry.get("owner"),
        kind=route.get("kind", entry.get("kind")),
        required_role=route.get("required_role", rule.get("role")),
        human_only=route.get("human_only", rule.get("human_only")),
        owners=owners,
    )


def withheld_authority(reason):
    return dict(status="hold", reason=reason, reviewer=None, owner=None, kind=None,
                required_role=None, human_only=None, owners={})


def relative_disagreement(cedar_status, rows, case, option):
    if not isinstance(option, str):
        return None
    support = [k for k, c in case["claims"].items() if c.get("option") == option]
    dissent = case["claims"].keys() - set(support)
    return dict(status=cedar_status, support={k: rows[k] for k in support},
                dissent={k: rows[k] for k in dissent})


def valid_withdrawal(withdrawal):
    return (isinstance(withdrawal, dict)
            and withdrawal.keys() == {"by", "proposal", "reason"}
            and isinstance(withdrawal["by"], str) and bool(withdrawal["by"].strip())
            and isinstance(withdrawal["reason"], str) and bool(withdrawal["reason"].strip())
            and isinstance(withdrawal["proposal"], str)
            and bool(SHA256.fullmatch(withdrawal["proposal"])))


def evaluate_part(cedar, policy, part):
    case = part["case"]
    recommendation = part["recommendation"]
    decision = part.get("decision")
    withdrawal = part.get("withdrawal")
    submitted_by = decision.get("by") if isinstance(decision, dict) else None
    recommended_by = recommendation["by"] if isinstance(recommendation, dict) else None

    rows, evidence_error = verify_cedar(cedar, policy, case)
    if evidence_error == "wrong_vault":
        action = dict(status="hold", reason="wrong_vault", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("wrong_vault")
    if evidence_error is not None:
        route = run_policy(policy, case)
        reason = route["reason"] if route["status"] == "hold" else evidence_error
        action = dict(status="hold", reason=reason, case_scope=case.get("scope"),
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=None),
                authority_view(policy, case, route, status="hold", reason=reason))

    route = run_policy(policy, case)
    evidence_hold = route["status"] == "hold" and route["reason"] in (
        "invalid_claim", "invalid_claims", "no_disagreement", "cyclic_evidence",
        "missing_evidence", "missing_observation", "unlisted_author",
    )
    option = recommendation.get("option") if isinstance(recommendation, dict) else None
    base_disagreement = None if evidence_hold else relative_disagreement(
        cedar["status"], rows, case, option
    )
    if route["status"] == "hold":
        action = dict(status="hold", reason=route["reason"], case_scope=case.get("scope"),
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    if withdrawal is not None:
        if decision is None:
            action = dict(status="hold", reason="incomplete_withdrawal", case_scope=case["scope"],
                          recommended_by=recommended_by, submitted_by=None)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="incomplete_withdrawal"))
        if not valid_withdrawal(withdrawal) or route["status"] != "eligible":
            action = dict(status="hold", reason="invalid_withdrawal", case_scope=case["scope"],
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="invalid_withdrawal"))
        prior = run_policy(policy, case, decision)
        if prior["status"] == "hold":
            action = dict(status="hold", reason=prior["reason"], case_scope=case["scope"],
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason=prior["reason"]))
        if (prior["status"] != "adopted"
                or withdrawal["by"] != prior["decision"]["by"]
                or withdrawal["proposal"] != prior["proposal"]):
            action = dict(status="hold", reason="invalid_withdrawal", case_scope=case["scope"],
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="invalid_withdrawal"))
        action = dict(status="withdrawn", case_scope=case["scope"],
                      withdrawn_by=withdrawal["by"], withdrawal_reason=withdrawal["reason"],
                      previous_proposal=prior["proposal"], recommended_by=recommended_by,
                      submitted_by=prior["decision"]["by"])
        return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    if decision is None:
        status = "reconsider" if route["status"] == "reconsider" else "pending"
        action = dict(status=status, case_scope=case["scope"],
                      recommended_by=recommended_by, submitted_by=None)
        return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    result = run_policy(policy, case, decision)
    if result["status"] == "adopted":
        choice = result["decision"]
        authority = authority_view(policy, case, route)
        action = dict(status="adopted", by=choice["by"], owner=authority["owners"][choice["by"]],
                      scope=case["class"], case_scope=case["scope"], option=choice["option"],
                      rationale=choice["rationale"], proposal=result["proposal"],
                      recommended_by=recommended_by, submitted_by=choice["by"])
        disagreement = dict(status=cedar["status"],
                            support={k: rows[k] for k in choice["supports"]},
                            dissent={k: rows[k] for k in choice["dissent"]})
        return "adopted", dict(outcome="adopted", action=action, disagreement=disagreement), None

    if result["status"] == "hold":
        action = dict(status="hold", reason=result["reason"], case_scope=case["scope"],
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route, status="hold", reason=result["reason"]))

    status = "reconsider" if result["status"] == "reconsider" else "pending"
    action = dict(status=status, case_scope=case["scope"],
                  recommended_by=recommended_by, submitted_by=submitted_by)
    return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
            authority_view(policy, case, result))


def answer(request):
    cedar = request["cedar"]
    policy = request["policy"]
    adopted_parts, disputed_parts, held_parts = [], [], []
    remaining_authority = {}
    parts = {}
    for name in sorted(request["parts"]):
        bucket, part_answer, authority = evaluate_part(cedar, policy, request["parts"][name])
        parts[name] = part_answer
        if bucket == "adopted":
            adopted_parts.append(name)
        elif bucket == "disputed":
            disputed_parts.append(name)
            remaining_authority[name] = authority
        else:
            held_parts.append(name)
            remaining_authority[name] = authority
    return dict(adopted_parts=adopted_parts, disputed_parts=disputed_parts, held_parts=held_parts,
                remaining_authority=remaining_authority, parts=parts)


if __name__ == "__main__":
    json.dump(answer(json.load(sys.stdin)), sys.stdout)
