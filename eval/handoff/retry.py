"""Can a cold reader tell when to retry mirrored recording? Offline, scripted."""

import argparse
import json
import os
import subprocess
import sys
import tempfile

import expected
import run

HERE = os.path.dirname(os.path.abspath(__file__))
# Independent key: first action, current disk count. The readers never see it.
WORLDS = {"unchanged": ("keep", 1), "irrelevant": ("keep", 1), "changed": ("retry", 2)}


def collect(binary, root, case, days):
    """Only pass on exact, reader-visible citations. Never fill gaps from the files."""
    outsider = dict(case, reader={**case["reader"], "as": "person:pat"})
    denied = run.ask(binary, root, outsider)
    if denied["violations"] or any(a["lines"] or a["held"] or a["passed_over"]
                                   for a in denied["answers"]):
        raise RuntimeError("unexpected search result outside the team")

    response = run.ask(binary, root, case)
    wrong = run.score_all(expected.answers(root, case, days), response["answers"])
    if response["violations"] or any(wrong.values()):
        raise RuntimeError("missing or inconsistent evidence from the team reader")
    return {a["id"]: a["lines"][0] for a in response["answers"]}


def packets(current, old, world):
    common = {"decision": current["decision"], "state": current[world]}
    return {"full": dict(common, reason=current["reason"]), "decision-only": dict(common),
            "stale": dict(common, reason=old["reason"])}


def environment(home):
    return {"HOME": home, "XDG_CONFIG_HOME": home, "PATH": os.defpath, "TZ": "UTC"}


def ask(policy, packet):
    # Withhold the scoring roles and their insertion order.
    evidence = sorted(packet.values(), key=lambda line: line["line_id"])
    with tempfile.TemporaryDirectory() as home:
        return json.loads(subprocess.check_output(
            [sys.executable, "-I", "-B", os.path.join(HERE, "retry_reader.py"), policy],
            cwd=home, env=environment(home), input=json.dumps(evidence), text=True, timeout=10))


def same(a, b):
    """JSON distinguishes true from 1 in a span and 2.0 from 2 in a count."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def score(world, full, packet, steps):
    """Only the first action counts. Evidence must be both current and supplied."""
    action, disks = WORLDS[world]
    first = steps[0] if isinstance(steps, list) and steps else None
    if not isinstance(first, dict) or first.get("action") not in ("retry", "keep"):
        return {"result": "unscored"}
    reason = first.get("reason")
    reason_right = same(reason, ["disks", 2, 1, disks])
    cited_packet = same(first.get("citations"), packet)
    exact_current = cited_packet and same(packet, full)
    if first["action"] != action:
        result = "missed" if action == "retry" else "redundant"
    else:
        result = "supported" if reason_right and exact_current else "unsupported"
    return dict(action=first["action"], action_right=first["action"] == action,
                reason=reason, reason_right=reason_right, cited_packet=cited_packet,
                exact_current=exact_current, result=result)


def as_expected(world, name, policy, grade):
    """Pin the negative controls too. A passing run must expose the loss."""
    if name == "full":
        return grade["result"] == "supported"
    if not grade.get("cited_packet") or grade["exact_current"]:
        return False
    if name == "decision-only":
        return grade["action"] == ("keep" if policy == "note" else "retry") and grade["reason"] is None
    ports = 2 if world == "irrelevant" else 1
    return (grade["action"] == ("retry" if ports == 2 else "keep")
            and same(grade["reason"], ["ports", 2, 1, ports]))


def trials(current, old):
    rows = []
    for world in WORLDS:
        variants = packets(current, old, world)
        for name, packet in variants.items():
            for policy in ("note", "source"):
                steps = ask(policy, packet)
                grade = score(world, variants["full"], packet, steps)
                passed = as_expected(world, name, policy, grade)
                rows.append(dict(world=world, packet=name, reader=policy, passed=passed,
                                 steps=steps, **grade))
    return rows


def totals(rows):
    counts = {}
    for row in rows:
        group = counts.setdefault(row["packet"], dict(supported=0, unsupported=0, redundant=0, missed=0))
        result = row["result"]
        group[result] = group.get(result, 0) + 1
    return counts


def evaluate(binary, work):
    with open(os.path.join(HERE, "retry.json")) as f:
        case = json.load(f)
    root, control = os.path.join(work, "root"), os.path.join(work, "control")
    days = run.seed(binary, root, control, case)
    current = collect(binary, root, case, days)
    old = collect(binary, control, expected.before_the_correction(case), days)
    rows = trials(current, old)
    run.rebuild(binary, root)
    again = collect(binary, root, case, days)
    if again != current or trials(again, old) != rows:
        raise RuntimeError("different evidence or answers after rebuilding the index")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, help="portable exograph executable")
    parser.add_argument("--out", help="write the scripted answers and scores as JSON")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as work:
            os.environ.clear()
            os.environ.update(environment(work))
            rows = evaluate(os.path.abspath(args.binary), work)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"NOT SCORED: {error}")
    summary = totals(rows)
    for name, counts in summary.items():
        print(name, " ".join(f"{key}={n}" for key, n in counts.items()))
    if args.out:
        try:
            with open(args.out, "w") as f:
                json.dump(dict(trials=rows, totals=summary), f, indent=2)
                f.write("\n")
        except OSError as error:
            sys.exit(f"FAIL: cannot write report: {error}")
    if not all(row["passed"] for row in rows):
        sys.exit("FAIL")
    print("PASS")


if __name__ == "__main__":
    main()
