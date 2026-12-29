"""Find a smallest conflict or preview minimum permitted assignment changes."""

import argparse
from itertools import combinations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "joint-evidence"))
import joint  # noqa: E402
from joint import require  # noqa: E402

MAX_DECISIONS = 8
MAX_GROUPS = 24
MAX_PROPOSALS = 32


def parse(data, decisions):
    require(len(data) <= joint.MAX_BYTES)
    request = json.loads(data, object_pairs_hook=joint.unique_object)
    require(set(request) == {"rules", "exclusive"})
    rules, claims = request["rules"], request["exclusive"]
    require(isinstance(rules, list) and 1 <= len(rules) <= MAX_DECISIONS)
    require(len(rules) == len(decisions) == len(set(decisions)))
    parsed = []
    roles = set()
    for rule, decision in zip(rules, decisions):
        raw = json.dumps(rule, ensure_ascii=False, separators=(",", ":")).encode()
        key, groups = joint.parse(raw, decision)
        parsed.append((key, groups))
        for group in groups:
            for leaf in group["all_of"]:
                role = (decision, group["id"], leaf["role"])
                require(role not in roles)
                roles.add(role)
    require(sum(len(groups) for _, groups in parsed) <= MAX_GROUPS)
    require(len(roles) <= joint.MAX_LEAVES)
    require(isinstance(claims, list) and len(claims) <= len(roles))
    slots = {}
    for claim in claims:
        require(set(claim) == {"decision", "group", "role", "scope", "slot"})
        role = (claim["decision"], claim["group"], claim["role"])
        require(role in roles and role not in slots)
        joint.label(claim["scope"])
        joint.label(claim["slot"])
        slots[role] = dict(scope=claim["scope"], slot=claim["slot"])
    return parsed, slots


def options(report, slots):
    """Annotate verified allocations and collect whole routes for the search."""
    routes = []
    for group in report["groups"]:
        occupied = []
        for leaf in group["requirements"]:
            key = (report["decision"], group["id"], leaf["role"])
            if key in slots and leaf["status"] == "qualifies":
                slot = slots[key]
                leaf["exclusive"] = slot
                occupied.append((slot["scope"], slot["slot"]))
        if group["status"] != "fails" and len(set(occupied)) == len(occupied):
            routes.append((group["id"], group["status"], set(occupied)))
    return routes


def assignments(routes, decisions):
    """Check every selected decision and every occupied slot together."""
    for choice in product(*(routes[d] for d in decisions)):
        used = set()
        for _, _, slots in choice:
            if used & slots:
                break
            used.update(slots)
        else:
            plan = {d: name for d, (name, _, _) in zip(decisions, choice)}
            yield plan, all(status == "qualifies" for _, status, _ in choice)


def witness(routes, decisions):
    """Prefer a verified assignment. A possible one only prevents a negative."""
    possible = None
    for plan, verified in assignments(routes, decisions):
        if verified:
            return dict(status="compatible", for_review=plan)
        possible = dict(status="unresolved")
    return possible


def collisions(reports, subset):
    """Cite competing roles in the subset, excluding already failed routes."""
    by_slot = {}
    for report in reports:
        decision = report["decision"]
        if decision not in subset:
            continue
        for group in report["groups"]:
            if group["status"] == "fails":
                continue
            for leaf in group["requirements"]:
                if "exclusive" in leaf:
                    slot = leaf["exclusive"]
                    claims = by_slot.setdefault((slot["scope"], slot["slot"]), [])
                    claims.append(dict(decision=decision, group=group["id"], role=leaf["role"],
                                       ref=leaf["ref"], source_id=leaf["source_id"]))
    for (scope, slot), claims in by_slot.items():
        # Alternatives of a single decision never need to coexist.
        competing = [a for a in claims if any(
            a["decision"] != b["decision"] or (a["group"] == b["group"] and a != b)
            for b in claims)]
        if competing:
            yield dict(scope=scope, slot=slot, claims=competing)


def compare(reports, slots):
    routes = {r["decision"]: options(r, slots) for r in reports}
    solution = witness(routes, routes)
    if solution:
        return dict(solution, decisions=reports, conflict=[])
    # At most product(1 + group count per decision) <= 4**8 choices
    # across *all* subsets. Input order breaks ties between equal minima.
    for size in range(1, len(routes) + 1):
        for subset in combinations(routes, size):
            if witness(routes, subset) is None:
                omissions = {d: witness(routes, [other for other in subset if other != d])
                             for d in subset}
                return dict(status="impossible", decisions=reports, conflict=list(subset),
                            collisions=list(collisions(reports, subset)), without=omissions)


def permissions(paths, decisions):
    require(len(paths) == 1)
    with open(paths[0], "rb") as file:
        data = file.read(joint.MAX_BYTES + 1)
    require(len(data) <= joint.MAX_BYTES)
    policy = json.loads(data, object_pairs_hook=joint.unique_object)
    require(isinstance(policy, dict) and set(policy) == set(decisions))
    return policy


def authorized(report, slots, policy):
    """Return whole routes and the visible role changes for each permitted switch."""
    decision = report["decision"]
    routes = options(report, slots)
    groups = {g["id"]: {r["role"]: r for r in g["requirements"]} for g in report["groups"]}
    require(isinstance(policy, dict) and set(policy) == {"current", "allowed", "protected"})
    current = policy["current"]
    before = groups[current]
    for field, valid in (("allowed", groups), ("protected", before)):
        values = policy[field]
        require(isinstance(values, list) and len(set(values)) == len(values))
        require(set(values) <= valid.keys())
    require(current not in policy["allowed"])
    permitted, changes = [], {}
    for name, status, occupied in routes:
        if name == current:
            permitted.append((name, status, occupied))
            continue
        if name not in policy["allowed"]:
            continue
        after = groups[name]
        for role in policy["protected"]:
            if role not in after or (slots.get((decision, current, role))
                                     != slots.get((decision, name, role))):
                break
            old, new = before[role], after[role]
            if "ref" not in old or "ref" not in new:
                status = "unknown"
            elif any(old[k] != new[k] for k in ("ref", "source_id", "origin", "result")):
                break
            elif old != new:
                # Two reads of the same requirement can disagree, for
                # example if a dispute arrived between the reads.
                status = "unknown"
        else:
            permitted.append((name, status, occupied))
            roles = [dict(role=r, before=before.get(r), after=after.get(r))
                     for r in before | after if before.get(r) != after.get(r)]
            changes[name] = {"decision": decision, "from": current, "to": name, "roles": roles}
    return permitted, changes


def preview(reports, slots, policy):
    routes, changes, baseline = {}, {}, []
    for report in reports:
        d = report["decision"]
        routes[d], changes[d] = authorized(report, slots, policy[d])
        current = [g for g in report["groups"] if g["id"] == policy[d]["current"]]
        baseline.append(dict(decision=d, groups=current))
    result = dict(decisions=reports, collisions=list(collisions(baseline, routes)), proposals=[])
    # At most 3**8 complete assignments. Track possible minima too, so
    # unknown evidence cannot hide a cheaper repair or another tie.
    best = len(routes) + 1
    tied = []
    uncertain = False
    for plan, verified in assignments(routes, routes):
        moves = [changes[d][name] for d, name in plan.items() if name in changes[d]]
        if len(moves) < best:
            best, tied, uncertain = len(moves), [], False
        if len(moves) == best:
            uncertain |= not verified
            if len(tied) <= MAX_PROPOSALS:
                tied.append(dict(for_review=plan, changes=moves))
    if uncertain:
        return dict(result, status="unresolved", reason="incomplete_evidence")
    if len(tied) > MAX_PROPOSALS:
        return dict(result, status="unresolved", reason="too_many_ties")
    if not tied:
        return dict(result, status="no_repair")
    return dict(result, status="repairable" if best else "unchanged",
                minimum_changes=best, proposals=tied)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--decision", action="append", required=True, help="in rules order")
    parser.add_argument("--vault", action="append", default=[], help="additional evidence vault")
    parser.add_argument("--repair", action="append", metavar="FILE",
                        help="preview minimum changes under explicit assignment permissions")
    args = parser.parse_args()
    try:
        parsed, slots = parse(sys.stdin.buffer.read(joint.MAX_BYTES + 1), args.decision)
        if args.repair:
            policy = permissions(args.repair, args.decision)
        with joint.Client(args.binary, args.root, args.owners + [args.actor],
                          name="requirement-conflicts") as client:
            visible = set(joint.watch.readable_vaults(client))
            reports = [joint.evaluate(client, key, groups, args.vault) for key, groups in parsed]
            require(visible == set(joint.watch.readable_vaults(client)))
        result = preview(reports, slots, policy) if args.repair else compare(reports, slots)
    except (joint.Stop, OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError,
            AttributeError):
        result = dict(status="unresolved", decisions=[])
        result["proposals" if args.repair else "conflict"] = []
    print(json.dumps(result, indent=2))
    return {"compatible": 0, "impossible": 1, "unresolved": 2,
            "repairable": 0, "unchanged": 0, "no_repair": 1}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
