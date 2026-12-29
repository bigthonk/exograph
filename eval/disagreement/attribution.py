"""Who adopted the Cedar staffing correction, and whose disagreement survives?"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from run import HERE, check, environment, evaluate

EXAMPLE = HERE.parents[1] / "examples/decision-policy"
RENAMED = {"reed": "tern", "wren": "gull", "lark": "kite", "editor": "finch"}

# Expected route, reason and action. A recommendation alone never settles the draft.
KEY = {
    "independent": ("eligible", "independent_owner_and_authorized_role", "adopted"),
    "self": ("ineligible", "participant", "pending"),
    "recommendation": ("eligible", "independent_owner_and_authorized_role", "pending"),
    "publication": ("human_required", "human_only", "pending"),
    "corrected": ("reconsider", "corrected_evidence", "reconsider"),
}


def fixture(name):
    return json.loads((EXAMPLE / name).read_text(encoding="utf-8"))


def packet(cedar, name, names, missing):
    """Adapt the public policy example to the checked lines in this one view."""
    policy, case, choice = map(fixture, ("policy.json", "cedar.json", "choice.json"))
    principals = policy["principals"]
    reviewer = "agent:" + names.get("editor", "editor")
    editor = principals.pop(case["reviewer"])
    principals[reviewer] = editor
    case["reviewer"] = reviewer
    if name == "self":
        editor["owner"] = "person:ben"  # Same owner as the 14:00 author.
    if name == "publication":
        case["class"] = "publication"
    if name == "corrected":
        case["corrections"]["sources/radio.md@m12"] = {
            "corrects": "sources/radio.md@m6", "text": "14:00 was for another ferry."}

    # Renaming changes the author records, line IDs and endorsement pointer.
    rows = cedar["current"] + cedar["reviews"]
    check("disputed", cedar["status"], "Cedar status")
    check(len(case["claims"]), len(rows), "Cedar citations")
    by_source = {r["source"]["note"] + "@" + r["message"].split()[0]: r for r in rows}
    check(set(case["observations"]), set(by_source), "Cedar sources")
    ids = {}
    for old, claim in case["claims"].items():
        source, = claim["sources"]
        row = by_source[source]
        check(case["vault"], row["loc"]["vault"], "claim vault")
        check(case["vault"], row["source"]["vault"], "source vault")
        check(case["observations"][source], row["message"].split(" ", 1)[1], "observation")
        actor = row["author"]["actor"]
        principals[actor] = principals.pop(claim["by"])
        check(principals[actor]["owner"], row["author"]["owners"][actor], "owner")
        claim["by"] = actor
        ids[old] = row["loc"]["line_id"]
    case["claims"] = {ids[k]: dict(c, depends_on=[ids[p] for p in c["depends_on"]])
                      for k, c in case["claims"].items()}
    for row in rows:
        claim = case["claims"][row["loc"]["line_id"]]
        parents = [p["line_id"] for p in row["pointers"] if p["type"] == "endorses" and p["resolved"]]
        check(claim["depends_on"], parents, "endorsement")
    case["participants"] = [c["by"] for c in case["claims"].values()]
    recommendation = dict(by=by_source["sources/radio.md@m6"]["author"]["actor"],
                          option=choice["option"], rationale=choice["rationale"])
    # Bind the attempted choice to the original snapshot, before a later
    # correction or loss of the reviewer's ownership mapping.
    original = dict(case, corrections={})
    encoded = json.dumps([policy, original], sort_keys=True, separators=(",", ":"))
    choice.update(by=reviewer, snapshot=hashlib.sha256(encoded.encode()).hexdigest())
    if missing:
        editor["owner"] = None
    return dict(cedar=cedar, policy=policy, case=case, recommendation=recommendation,
                decision=None if name == "recommendation" else choice)


def read(request):
    with tempfile.TemporaryDirectory() as home:
        reply = subprocess.check_output(
            [sys.executable, "-I", HERE / "staffing.py"], cwd=home, env=environment(home),
            input=json.dumps(request), text=True, timeout=30)
    return json.loads(reply)


def score(request, name, missing, answer):
    """The key uses the original messages, independent of the policy's grouping."""
    cedar = request["cedar"]
    rows = {r["message"].split()[0]: r for r in cedar["current"] + cedar["reviews"]}
    owners = {r["author"]["actor"]: r["author"]["chain"][0] for r in rows.values()}
    reviewer = request["case"]["reviewer"]
    owners[reviewer] = None if missing else ("person:ben" if name == "self" else "person:dee")
    status, reason, action = ("hold", "unknown_owner", "hold") if missing else KEY[name]
    eligibility = dict(status=status, reason=reason, reviewer=reviewer, owners=owners)
    adopted = dict(status=action, recommended_by=rows["m6"]["author"]["actor"],
                   submitted_by=None if name == "recommendation" else reviewer)
    if action == "adopted":
        adopted.update(by=reviewer, owner="person:dee", option="14:00", scope="draft",
                       rationale=fixture("choice.json")["rationale"])
    disagreement = dict(status="disputed", support={rows["m6"]["loc"]["line_id"]: rows["m6"]},
                        dissent={rows[m]["loc"]["line_id"]: rows[m] for m in ("m5", "m7")})
    expected = dict(eligibility=eligibility, action=adopted, disagreement=disagreement)
    if not isinstance(answer, dict) or answer.keys() - expected.keys():
        raise ValueError("malformed staffing answer")
    grades = {}
    for field, value in expected.items():
        try:
            check(value, answer.get(field), field)
            grades[field] = True
        except AssertionError:
            grades[field] = False
    return grades


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--answer-only", action="store_true", help="negative control")
    args = parser.parse_args()
    results = []
    for names in ({}, RENAMED):
        with tempfile.TemporaryDirectory() as directory:
            cedar = evaluate(args.binary.resolve(), Path(directory), names)["answers"]["Cedar"]
        for name in KEY:
            for missing in (False, True):
                request = packet(cedar, name, names, missing)
                if args.answer_only:
                    answer = {"action": {"option": request["recommendation"]["option"]}}
                else:
                    answer = read(request)
                grades = score(request, name, missing, answer)
                results.append(grades)
                misses = [key for key, ok in grades.items() if not ok]
                label = ("renamed" if names else "original", name, "missing" if missing else "mapped")
                if misses:
                    print(*label, "missed " + ", ".join(misses))
                else:
                    print(*label, answer["eligibility"]["status"], answer["action"]["status"], "PASS")
    for field in results[0]:
        print(field, f"{sum(row[field] for row in results)}/{len(results)}")
    return int(not all(all(row.values()) for row in results))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AssertionError) as error:
        print(f"incomplete evaluation: {error}", file=sys.stderr)
        sys.exit(2)
