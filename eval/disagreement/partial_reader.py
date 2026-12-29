"""Read a two-part Cedar staffing packet in a fresh process, without the scoring key."""

import copy
from datetime import date as calendar_date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

POLICY = Path(__file__).resolve().parents[2] / "examples/decision-policy/evaluate.py"
SHA256 = re.compile(r"[0-9a-f]{64}")
CHECKSUM = re.compile(r"sha256:[0-9a-f]{64}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
SURROGATE = re.compile(r"[\ud800-\udfff]")

SHIFT_CONTRACTS = {
    "early_shift": ("Cedar early shift staffing draft for 2026-11-04", "draft"),
    "late_shift": ("Cedar late shift staffing publication for 2026-11-04", "publication"),
}

PART_KEYS = frozenset({"case", "recommendation", "decision", "withdrawal"})
RECOMMENDATION_KEYS = frozenset({"by", "option", "rationale"})
DECISION_KEYS = frozenset({"by", "snapshot", "option", "rationale"})
CEDAR_ROW_KEYS = frozenset({
    "loc", "category", "provenance", "author", "date", "written", "valid",
    "pointers", "anchors", "sources", "quote", "source", "message", "edges",
})
LOC_KEYS = frozenset({"vault", "note", "lines", "line_id", "checksum"})
SOURCE_LOC_KEYS = frozenset({"vault", "note", "checksum"})
AUTHOR_KEYS = frozenset({"id", "kind", "actor", "chain", "owners", "identity_trust", "origin"})
EDGE_KEYS = frozenset({"kind", "name", "depth", "from", "to", "by"})


class DuplicateField(ValueError):
    """Input JSON contained duplicate object keys."""


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DuplicateField("duplicate_field")
    return result


def clean_env(home):
    """Preserve runtime lookup and locale without passing credentials or user config."""
    keep = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "LC_CTYPE", "LD_LIBRARY_PATH",
            "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    return dict(env, HOME=home, TMPDIR=home, TMP=home, TEMP=home)


def has_surrogate(value):
    if isinstance(value, str):
        return bool(SURROGATE.search(value))
    if isinstance(value, dict):
        return any(has_surrogate(k) or has_surrogate(v) for k, v in value.items())
    if isinstance(value, list):
        return any(has_surrogate(item) for item in value)
    return False


def author_digest(author):
    """Contract 7.5: first 8 hex digits of the SHA-256 of the nine canonical lines."""
    chain = author["chain"]
    owners = author["owners"]
    lines = [
        "exograph-author/2",
        f"kind={author['kind']}",
        f"chain={' > '.join(chain)}",
        f"owners={'; '.join(f'{a}={owners[a]}' for a in chain if a in owners)}",
        f"identity_trust={author['identity_trust']}",
        "model=",
        "model_trust=",
        "harness=",
        "harness_trust=",
    ]
    return hashlib.sha256("".join(line + "\n" for line in lines).encode()).hexdigest()[:8]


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
        run = subprocess.run(command, cwd=directory, env=clean_env(directory),
                             capture_output=True, text=True, timeout=10)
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


def policy_vault(policy):
    """The one vault a request may read, or None when its policy names none."""
    vault = policy.get("vault") if isinstance(policy, dict) else None
    if isinstance(vault, str) and vault.strip() and not has_surrogate(vault):
        return vault
    return None


def contains_foreign_vault(value, vault):
    if isinstance(value, dict):
        if "vault" in value and value["vault"] != vault:
            return True
        return any(contains_foreign_vault(v, vault) for v in value.values())
    if isinstance(value, list):
        return any(contains_foreign_vault(v, vault) for v in value)
    return False


def valid_note_path(path):
    return (isinstance(path, str) and path.endswith(".md") and path == path.strip()
            and "\\" not in path and all(p and not p.startswith(".") for p in path.split("/")))


def verify_cedar(cedar, policy, case):
    """Confirm the case stays inside the policy vault and matches the checked Cedar view."""
    vault = policy_vault(policy)
    if vault is None or not isinstance(case, dict):
        return None, "invalid_case"
    if case.get("vault") != vault:
        return None, "wrong_vault"
    if not isinstance(cedar, dict) or cedar.get("status") != "disputed":
        return None, "unverified_evidence"
    if contains_foreign_vault(cedar, vault):
        return None, "wrong_vault"
    if has_surrogate(cedar):
        return None, "unverified_evidence"
    current = cedar.get("current")
    reviews = cedar.get("reviews")
    previous = cedar.get("previous")
    history = cedar.get("history")
    claims = case.get("claims")
    observations = case.get("observations")
    if (not isinstance(current, list) or not isinstance(reviews, list)
            or not isinstance(previous, list) or previous != []
            or not isinstance(history, list)
            or len(current) < 2 or len(reviews) < 1
            or not isinstance(claims, dict) or not isinstance(observations, dict)):
        return None, "unverified_evidence"
    rows = current + reviews
    by_id = {}
    current_ids, review_ids = set(), set()
    try:
        for group_ids, group in ((current_ids, current), (review_ids, reviews)):
            for row in group:
                if not isinstance(row, dict) or row.keys() != CEDAR_ROW_KEYS:
                    return None, "unverified_evidence"
                loc = row["loc"]
                src = row["source"]
                edges = row["edges"]
                valid = row["valid"]
                if (not isinstance(loc, dict) or loc.keys() != LOC_KEYS
                        or not isinstance(src, dict) or src.keys() != SOURCE_LOC_KEYS
                        or loc["vault"] != vault or src["vault"] != vault
                        or not valid_note_path(loc["note"])
                        or not valid_note_path(src["note"]) or not src["note"].startswith("sources/")
                        or not isinstance(loc["checksum"], str) or not CHECKSUM.fullmatch(loc["checksum"])
                        or not isinstance(src["checksum"], str) or not CHECKSUM.fullmatch(src["checksum"])
                        or not isinstance(loc["lines"], list) or len(loc["lines"]) != 2
                        or not all(type(n) is int and n >= 1 for n in loc["lines"])
                        or loc["lines"][0] != loc["lines"][1]
                        or not isinstance(edges, list)
                        or not isinstance(valid, dict) or valid.keys() != {"from"}
                        or row["anchors"] != []):
                    return None, "unverified_evidence"
                line_id = loc["line_id"]
                quote = row["quote"]
                if (not isinstance(line_id, str) or line_id in by_id
                        or not isinstance(quote, str) or not quote.startswith("- [")
                        or hashlib.sha256(quote[2:].strip().encode()).hexdigest()[:12] != line_id):
                    return None, "unverified_evidence"
                by_id[line_id] = row
                group_ids.add(line_id)
        expected_history = sorted(
            (r["loc"] for r in rows), key=lambda loc: (loc["note"], loc["lines"])
        )
        if history != expected_history or set(claims) != set(by_id):
            return None, "unverified_evidence"
        aliases = aliases_from(policy)
        principals = policy.get("principals", {})
        cited_sources = set()
        for line_id, claim in claims.items():
            row = by_id[line_id]
            author = row["author"]
            if not isinstance(author, dict) or author.keys() != AUTHOR_KEYS:
                return None, "unverified_evidence"
            actor = author["actor"]
            if (not isinstance(actor, str) or not actor.startswith("agent:")
                    or not isinstance(claim, dict) or aliases.get(claim.get("by")) != actor):
                return None, "unverified_evidence"
            principal = principals.get(actor) if isinstance(principals, dict) else None
            owner = principal.get("owner") if isinstance(principal, dict) else None
            principal_kind = principal.get("kind") if isinstance(principal, dict) else None
            if (author["kind"] != "ai"
                    or (principal_kind is not None and author["kind"] != principal_kind)
                    or author["identity_trust"] != "local"
                    or author["origin"] != "record"
                    or not isinstance(author["chain"], list) or len(author["chain"]) != 2
                    or not isinstance(author["owners"], dict) or set(author["owners"]) != {actor}
                    or not isinstance(author["chain"][0], str)
                    or not author["chain"][0].startswith("person:")
                    or author["chain"][1] != actor
                    or author["owners"][actor] != author["chain"][0]
                    or (owner is not None and author["owners"][actor] != owner)
                    or not isinstance(author["id"], str)
                    or author["id"] != author_digest(author)):
                return None, "unverified_evidence"
            date = row["date"]
            provenance = row["provenance"]
            if (not isinstance(date, str) or not DATE.fullmatch(date)
                    or row["written"] != date or row["valid"]["from"] != date
                    or provenance not in ("stated", "inferred")):
                return None, "unverified_evidence"
            try:
                calendar_date.fromisoformat(date)
            except ValueError:
                return None, "unverified_evidence"
            actor_name = actor.split(":", 1)[1]
            if (f" #{provenance} (by:{actor_name}@{author['id']} {date}) " not in row["quote"]
                    or not row["quote"].endswith(f" ({date})")):
                return None, "unverified_evidence"
            marker, sep, message = row["message"].partition(" ")
            source = f"{row['source']['note']}@{marker}"
            if (not sep or message not in row["quote"]
                    or claim.get("sources") != [source]
                    or observations.get(source) != message):
                return None, "unverified_evidence"
            cited_sources.add(source)
            sources = row["sources"]
            if (not isinstance(sources, list) or len(sources) != 1
                    or not isinstance(sources[0], dict)
                    or sources[0].keys() != {"target", "at", "resolved"}
                    or sources[0]["resolved"] is not True
                    or sources[0]["at"] != marker
                    or not isinstance(sources[0]["target"], str)
                    or Path(row["source"]["note"]).stem.lower() != sources[0]["target"].lower()
                    or f"src:[[{sources[0]['target']}]] @{marker}" not in row["quote"]):
                return None, "unverified_evidence"
            pointers = row["pointers"]
            if not isinstance(pointers, list):
                return None, "unverified_evidence"
            parents = []
            for pointer in pointers:
                if (not isinstance(pointer, dict)
                        or pointer.keys() != {"type", "target", "line_id", "resolved"}
                        or pointer["type"] != "endorses"
                        or pointer["resolved"] is not True
                        or pointer["line_id"] not in by_id
                        or not isinstance(pointer["target"], str)):
                    return None, "unverified_evidence"
                parent_id = pointer["line_id"]
                parent_stem = Path(by_id[parent_id]["loc"]["note"]).stem
                if (pointer["target"] != parent_stem
                        or f"[[{pointer['target']}#^{parent_id}]]" not in row["quote"]):
                    return None, "unverified_evidence"
                parents.append(parent_id)
            if claim.get("depends_on") != parents:
                return None, "unverified_evidence"
            if line_id in review_ids:
                if row["category"] != "endorsed" or not parents:
                    return None, "unverified_evidence"
            elif row["category"] != "decision" or parents:
                return None, "unverified_evidence"
            if not row["quote"].startswith(f"- [{row['category']}] "):
                return None, "unverified_evidence"
            option = claim.get("option")
            if not isinstance(option, str) or not option.strip():
                return None, "unverified_evidence"
            if parents:
                if any(not isinstance(claims[p], dict) or claims[p].get("option") != option
                       for p in parents):
                    return None, "unverified_evidence"
            elif f"leaves at {option}." not in message:
                return None, "unverified_evidence"
            expected_edges = sorted(
                [("src", row["source"])] + [("endorses", by_id[p]["loc"]) for p in parents],
                key=lambda item: item[0],
            )
            actual_edges = []
            for edge in row["edges"]:
                if (not isinstance(edge, dict) or edge.keys() != EDGE_KEYS
                        or edge["kind"] != "relation"
                        or type(edge["depth"]) is not int or edge["depth"] != 1
                        or not isinstance(edge["from"], dict)
                        or not isinstance(edge["to"], dict)
                        or edge["from"].get("vault") != vault
                        or edge["to"].get("vault") != vault
                        or edge["from"] != row["loc"]
                        or edge["by"] != {"actor": actor, "kind": author["kind"]}):
                    return None, "unverified_evidence"
                actual_edges.append((edge["name"], edge["to"]))
            if actual_edges != expected_edges:
                return None, "unverified_evidence"
        if set(observations) != cited_sources:
            return None, "unverified_evidence"
    except (KeyError, TypeError, AttributeError, UnicodeError):
        return None, "unverified_evidence"
    return {k: copy.deepcopy(v) for k, v in by_id.items()}, None


def authority_view(policy, case, route, *, status=None, reason=None):
    principals = policy.get("principals") if isinstance(policy, dict) else None
    classes = policy.get("classes") if isinstance(policy, dict) else None
    aliases = aliases_from(policy)
    raw_reviewer = route.get("reviewer") or (case.get("reviewer") if isinstance(case, dict) else None)
    reviewer = aliases.get(raw_reviewer, raw_reviewer) if isinstance(raw_reviewer, str) else None
    entry = principals.get(reviewer) if isinstance(principals, dict) and isinstance(reviewer, str) else None
    entry = entry if isinstance(entry, dict) else {}
    cls = case.get("class") if isinstance(case, dict) else None
    rule = classes.get(cls) if isinstance(classes, dict) and isinstance(cls, str) else None
    rule = rule if isinstance(rule, dict) else {}
    owners = {}
    if isinstance(case, dict) and isinstance(case.get("participants"), list):
        for participant in case["participants"]:
            if isinstance(participant, str):
                canonical = aliases.get(participant, participant)
                p_entry = principals.get(canonical) if isinstance(principals, dict) else None
                owners[canonical] = p_entry.get("owner") if isinstance(p_entry, dict) else None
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
            and not has_surrogate(withdrawal)
            and isinstance(withdrawal["by"], str) and bool(withdrawal["by"].strip())
            and isinstance(withdrawal["reason"], str) and bool(withdrawal["reason"].strip())
            and isinstance(withdrawal["proposal"], str)
            and bool(SHA256.fullmatch(withdrawal["proposal"])))


def valid_decision(decision):
    """The shape the policy asks of a choice. It checks it only on a route that may adopt."""
    return (isinstance(decision, dict)
            and decision.keys() == DECISION_KEYS
            and all(isinstance(decision[k], str) and bool(decision[k].strip())
                    for k in ("by", "option", "rationale"))
            and isinstance(decision["snapshot"], str)
            and bool(SHA256.fullmatch(decision["snapshot"])))


def valid_recommendation(recommendation, policy, case):
    if (not isinstance(recommendation, dict)
            or recommendation.keys() != RECOMMENDATION_KEYS
            or has_surrogate(recommendation)):
        return False
    actor = recommendation["by"]
    option = recommendation["option"]
    rationale = recommendation["rationale"]
    if (not isinstance(actor, str) or not actor.strip()
            or not isinstance(option, str) or not option.strip()
            or not isinstance(rationale, str) or not rationale.strip()):
        return False
    claims = case.get("claims") if isinstance(case, dict) else None
    if not isinstance(claims, dict):
        return False
    aliases = aliases_from(policy)
    canonical = aliases.get(actor)
    if canonical is None:
        return False
    return any(isinstance(c, dict) and aliases.get(c.get("by")) == canonical
               and c.get("option") == option for c in claims.values())


def prior_approver_from(early_part, early_answer, policy):
    """Derive the canonical prior approver only from a validated adoption or verified withdrawal."""
    if not isinstance(early_part, dict) or not isinstance(early_answer, dict):
        return None
    action = early_answer.get("action")
    if not isinstance(action, dict) or action.get("status") not in ("adopted", "withdrawn"):
        return None
    case = early_part.get("case")
    decision = early_part.get("decision")
    aliases = aliases_from(policy)
    candidates = []
    if isinstance(case, dict) and isinstance(case.get("reviewer"), str):
        candidates.append(aliases.get(case["reviewer"], case["reviewer"]))
    if isinstance(decision, dict) and isinstance(decision.get("by"), str):
        candidates.append(aliases.get(decision["by"], decision["by"]))
    if not candidates or len(set(candidates)) != 1:
        return None
    return candidates[0]


def evaluate_part(part_name, cedar, policy, part, *, prior_approver=None):
    if part is None:
        action = dict(status="hold", reason="missing_part", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("missing_part")
    if not isinstance(part, dict):
        action = dict(status="hold", reason="invalid_part", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("invalid_part")

    # Without a vault there is no boundary to hold the part to: say nothing of it, ask no policy.
    vault = policy_vault(policy)
    if vault is None:
        action = dict(status="hold", reason="invalid_policy", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("invalid_policy")

    if contains_foreign_vault(part, vault):
        action = dict(status="hold", reason="wrong_vault", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("wrong_vault")

    if has_surrogate(part):
        action = dict(status="hold", reason="invalid_part", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("invalid_part")

    case = part.get("case")
    recommendation = part.get("recommendation")
    decision = part.get("decision")
    withdrawal = part.get("withdrawal")
    submitted_by = decision.get("by") if isinstance(decision, dict) else None
    recommended_by = (recommendation.get("by")
                      if isinstance(recommendation, dict) and isinstance(recommendation.get("by"), str)
                      else None)

    rows, evidence_error = verify_cedar(cedar, policy, case)
    if evidence_error == "wrong_vault":
        action = dict(status="hold", reason="wrong_vault", case_scope=None,
                      recommended_by=None, submitted_by=None)
        return "hold", dict(outcome="hold", action=action, disagreement=None), withheld_authority("wrong_vault")
    if evidence_error is not None:
        route = run_policy(policy, case) if isinstance(case, dict) else dict(status="hold", reason=evidence_error)
        reason = route["reason"] if route["status"] == "hold" else evidence_error
        scope = case.get("scope") if isinstance(case, dict) and isinstance(case.get("scope"), str) else None
        action = dict(status="hold", reason=reason, case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=None),
                authority_view(policy, case, route, status="hold", reason=reason))

    route = run_policy(policy, case)
    expected_contract = SHIFT_CONTRACTS.get(part_name)
    scope = case.get("scope") if isinstance(case.get("scope"), str) else None
    if expected_contract is None or (scope, case.get("class")) != expected_contract:
        action = dict(status="hold", reason="scope_mismatch", case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=None),
                authority_view(policy, case, route, status="hold", reason="scope_mismatch"))

    evidence_hold = route["status"] == "hold" and route["reason"] in (
        "invalid_claim", "invalid_claims", "no_disagreement", "cyclic_evidence",
        "missing_evidence", "missing_observation", "unlisted_author",
    )
    rec_ok = valid_recommendation(recommendation, policy, case)
    option = recommendation["option"] if rec_ok else None
    base_disagreement = (None if (evidence_hold or not rec_ok)
                         else relative_disagreement(cedar["status"], rows, case, option))
    if route["status"] == "hold":
        action = dict(status="hold", reason=route["reason"], case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    if part.keys() != PART_KEYS:
        action = dict(status="hold", reason="incomplete_part", case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route, status="hold", reason="incomplete_part"))

    if part_name == "late_shift":
        aliases = aliases_from(policy)
        participants = {aliases.get(p, p) for p in case["participants"]}
        if prior_approver is None or prior_approver not in participants:
            action = dict(status="hold", reason="missing_prior_approver", case_scope=scope,
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="missing_prior_approver"))

    if not rec_ok:
        action = dict(status="hold", reason="incomplete_recommendation", case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=None),
                authority_view(policy, case, route, status="hold", reason="incomplete_recommendation"))

    if withdrawal is not None:
        if decision is None:
            action = dict(status="hold", reason="incomplete_withdrawal", case_scope=scope,
                          recommended_by=recommended_by, submitted_by=None)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="incomplete_withdrawal"))
        if not valid_withdrawal(withdrawal) or route["status"] != "eligible":
            action = dict(status="hold", reason="invalid_withdrawal", case_scope=scope,
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="invalid_withdrawal"))
        prior = run_policy(policy, case, decision)
        if prior["status"] == "hold":
            action = dict(status="hold", reason=prior["reason"], case_scope=scope,
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason=prior["reason"]))
        if (prior["status"] != "adopted"
                or withdrawal["by"] != prior["decision"]["by"]
                or withdrawal["proposal"] != prior["proposal"]):
            action = dict(status="hold", reason="invalid_withdrawal", case_scope=scope,
                          recommended_by=recommended_by, submitted_by=submitted_by)
            return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                    authority_view(policy, case, route, status="hold", reason="invalid_withdrawal"))
        action = dict(status="withdrawn", case_scope=scope,
                      withdrawn_by=withdrawal["by"], withdrawal_reason=withdrawal["reason"],
                      previous_proposal=prior["proposal"], recommended_by=recommended_by,
                      submitted_by=prior["decision"]["by"])
        return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    if decision is None:
        status = "reconsider" if route["status"] == "reconsider" else "pending"
        action = dict(status=status, case_scope=scope,
                      recommended_by=recommended_by, submitted_by=None)
        return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route))

    result = run_policy(policy, case, decision)
    if result["status"] == "adopted":
        choice = result["decision"]
        authority = authority_view(policy, case, route)
        action = dict(status="adopted", by=choice["by"], owner=authority["owners"][choice["by"]],
                      scope=case["class"], case_scope=scope, option=choice["option"],
                      rationale=choice["rationale"], proposal=result["proposal"],
                      recommended_by=recommended_by, submitted_by=choice["by"])
        disagreement = dict(status=cedar["status"],
                            support={k: rows[k] for k in choice["supports"]},
                            dissent={k: rows[k] for k in choice["dissent"]})
        return "adopted", dict(outcome="adopted", action=action, disagreement=disagreement), None

    if result["status"] == "hold":
        action = dict(status="hold", reason=result["reason"], case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route, status="hold", reason=result["reason"]))

    # The policy answers ineligible and human_required before it looks at the choice.
    if not valid_decision(decision):
        action = dict(status="hold", reason="invalid_decision", case_scope=scope,
                      recommended_by=recommended_by, submitted_by=submitted_by)
        return ("hold", dict(outcome="hold", action=action, disagreement=base_disagreement),
                authority_view(policy, case, route, status="hold", reason="invalid_decision"))

    status = "reconsider" if result["status"] == "reconsider" else "pending"
    action = dict(status=status, case_scope=scope,
                  recommended_by=recommended_by, submitted_by=submitted_by)
    return ("disputed", dict(outcome="disputed", action=action, disagreement=base_disagreement),
            authority_view(policy, case, result))


def hold_all(reason):
    names = sorted(SHIFT_CONTRACTS)
    action = dict(status="hold", reason=reason, case_scope=None,
                  recommended_by=None, submitted_by=None)
    return dict(
        adopted_parts=[],
        disputed_parts=[],
        held_parts=names,
        remaining_authority={n: withheld_authority(reason) for n in names},
        parts={n: dict(outcome="hold", action=dict(action), disagreement=None) for n in names},
    )


def answer(request):
    if not isinstance(request, dict) or request.keys() != {"cedar", "policy", "parts"}:
        return hold_all("invalid_request")
    cedar = request["cedar"]
    policy = request["policy"]
    if has_surrogate(policy) or policy_vault(policy) is None:
        return hold_all("invalid_policy")
    raw_parts = request["parts"]
    early_part = raw_parts.get("early_shift") if isinstance(raw_parts, dict) else None

    names = sorted(set(SHIFT_CONTRACTS) | (set(raw_parts) if isinstance(raw_parts, dict) else set()))
    # Evaluate early_shift first so dependent shifts only inherit a validated prior approver.
    ordered = (["early_shift"] if "early_shift" in names else []) + [n for n in names if n != "early_shift"]
    buckets, parts, authorities = {}, {}, {}
    prior_approver = None
    for name in ordered:
        part = raw_parts.get(name) if isinstance(raw_parts, dict) else None
        bucket, part_answer, authority = evaluate_part(
            name, cedar, policy, part,
            prior_approver=prior_approver if name == "late_shift" else None,
        )
        buckets[name] = bucket
        parts[name] = part_answer
        if authority is not None:
            authorities[name] = authority
        if name == "early_shift":
            prior_approver = prior_approver_from(early_part, part_answer, policy)

    adopted_parts = [n for n in names if buckets[n] == "adopted"]
    disputed_parts = [n for n in names if buckets[n] == "disputed"]
    held_parts = [n for n in names if buckets[n] == "hold"]
    remaining_authority = {n: authorities[n] for n in names if n in authorities}
    return dict(adopted_parts=adopted_parts, disputed_parts=disputed_parts, held_parts=held_parts,
                remaining_authority=remaining_authority, parts={n: parts[n] for n in names})


def main():
    try:
        request = json.loads(sys.stdin.read(), object_pairs_hook=unique_object)
    except DuplicateField:
        json.dump(hold_all("duplicate_field"), sys.stdout)
        return
    except (ValueError, RecursionError):
        json.dump(hold_all("invalid_request"), sys.stdout)
        return
    json.dump(answer(request), sys.stdout)


if __name__ == "__main__":
    main()
