"""Check one explicit pair of review roles for a decision in a single reader's view."""

import argparse
from datetime import date
import json
from pathlib import Path
import sys

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / "decision-policy"), str(EXAMPLES / "joint-evidence")]
import evaluate  # noqa: E402
import joint  # noqa: E402
from joint import require  # noqa: E402


def side(policy, case, relation):
    """Bind a grant to this policy and candidate without importing the other role."""
    aliases = evaluate.directory(policy)
    route = evaluate.route_case(policy, case, aliases)
    require(not case["corrections"])
    evaluate.fields(relation, "issuer policy_digest participant scope class from to evidence",
                    "invalid_relation")
    joint.label(relation["issuer"])
    leaf = relation["evidence"]
    require(relation["policy_digest"] == evaluate.digest(policy)
            and relation["participant"] == route["reviewer"]
            and relation["scope"] == case["scope"] and relation["class"] == case["class"]
            and leaf["role"] == route["required_role"]
            and joint.watch.parse(leaf["ref"])[0] == policy["vault"])
    start, end = date.fromisoformat(relation["from"]), date.fromisoformat(relation["to"])
    require(start.isoformat() == relation["from"] and end.isoformat() == relation["to"]
            and start < end)

    principals = policy["principals"]
    participants = {principals[aliases[name]]["owner"] for name in case["participants"]}
    row = dict(relation, version=policy["version"], vault=policy["vault"],
               owner=principals[route["reviewer"]]["owner"], human_only=route["human_only"])
    return row, route, participants


def compare(client, decision, vaults, mapping, left, right):
    evaluate.fields(mapping, "decision left right", "invalid_mapping")
    require(mapping["decision"] == decision)
    a, first, participants = side(*left, mapping["left"])
    b, second, others = side(*right, mapping["right"])
    require(a["issuer"] != b["issuer"] and a["policy_digest"] != b["policy_digest"])
    # Canonical actors share a namespace, even when their local roles differ.
    one, two = left[0]["principals"], right[0]["principals"]
    require(all(one[p]["owner"] == two[p]["owner"] for p in one.keys() & two.keys()))

    # Both attestations must be checked together, including joint's shared-origin rule.
    rule = dict(decision=decision, any_of=[
        dict(id="mapping", all_of=[a["evidence"], b["evidence"]])])
    key, groups = joint.parse(json.dumps(rule).encode(), decision)
    today = date.today().isoformat()
    group, = joint.evaluate(client, key, groups, vaults)["groups"]
    require(today == date.today().isoformat())
    a["evidence"], b["evidence"] = group["requirements"]
    # Never return a partial pair, even when the visible side would suffice to reject.
    require(all(row["evidence"]["status"] != "unknown" for row in (a, b)))

    human = first["human_only"] or second["human_only"]
    report = dict(decision=decision, left=a, right=b, human_only=human,
                  identity_trust="self_report", authorized=False)

    def reject(reason):
        return dict(report, status="ineligible", reason=reason)

    if group["status"] == "fails":
        if "reason" in group:
            return reject(group["reason"])
        return reject(next(e["reason"] for e in group["requirements"] if e["status"] == "fails"))
    for row in (a, b):
        if today < row["from"]:
            return reject("not_yet_valid")
        if today >= row["to"]:
            return reject("expired")
    if human and (first["kind"] != "human" or second["kind"] != "human"):
        return reject("human_required")
    if a["owner"] == b["owner"]:
        return reject("shared_owner")
    if {a["owner"], b["owner"]} & (participants | others):
        return reject("participant")
    for route in (first, second):
        if route["status"] != "eligible":
            return reject(route["reason"])
    return dict(report, status="eligible")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--vault", action="append", default=[], help="additional evidence vault")
    parser.add_argument("--decision", required=True, help="vault:note.md#^line_id")
    for name in ("left-policy", "left-case", "right-policy", "right-case"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    try:
        mapping = evaluate.load(args.mapping, "mapping")
        left = evaluate.load(args.left_policy, "policy"), evaluate.load(args.left_case, "case")
        right = evaluate.load(args.right_policy, "policy"), evaluate.load(args.right_case, "case")
        with joint.Client(args.binary, args.root, args.owners + [args.actor],
                          name="role-mapping") as client:
            report = compare(client, args.decision, args.vault, mapping, left, right)
    except (evaluate.Hold, joint.Stop, OSError, RuntimeError, ValueError, TypeError, KeyError,
            IndexError, AttributeError):
        report = dict(status="unknown")
    print(json.dumps(report, indent=2, sort_keys=True))
    return {"eligible": 0, "ineligible": 1, "unknown": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
