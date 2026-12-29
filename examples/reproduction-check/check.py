"""Compare execution receipts with reports visible to one Exograph reader."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "why"))
import why  # noqa: E402

PROTOCOL = ("measurement_point", "retry_policy", "operation")
SETS = ("conditions", "fixtures", "assumptions")
CONTROLS = PROTOCOL + ("test", "unit") + SETS


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def label(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def valid(row, runs):
    if not isinstance(row, dict) or not label(row.get("claim")):
        return False
    if runs:
        required = {"claim", "run", "test", "result", "fixtures", "assumptions"}
        if set(row) - {"unit", "conditions", *PROTOCOL} != required:
            return False
        if any(k in row and not label(row[k]) for k in ("unit", *PROTOCOL)):
            return False
        for field in SETS:
            if field not in row:
                continue
            if not isinstance(row[field], list) or not all(map(label, row[field])):
                return False
        return all(label(row[k]) for k in ("run", "test", "result"))
    return (label(row.get("report")) and label(row.get("result"))
            and set(row) <= {"claim", "report", "result", "run", "copy_of", "model", "text"}
            and not ("run" in row and "copy_of" in row)
            and all(map(label, row.values())))


def read(server, vault, note, runs):
    """Accept a whole, checksum-matched source note or none of its records."""
    if (not note.startswith("sources/") or "\\" in note
            or any(part in ("", ".", "..") for part in note.split("/"))):
        raise why.CannotInspect("expected a source note")
    target = dict(vault=vault, note=note)
    body = why.page(server, "read", dict(target, max_lines=2000))
    text = body["text"]
    checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    loc = dict(target, checksum=checksum)
    if body["truncated"] or any(body["loc"].get(k) != v for k, v in loc.items()):
        raise why.CannotInspect("unavailable source")
    lines = text.split("\n")
    if lines[0].rstrip("\r") != ("# Executions" if runs else "# Reports"):
        raise ValueError("unexpected source")
    rows = []
    for number, line in enumerate(lines[1:], 2):
        if line.strip():
            row = json.loads(line, object_pairs_hook=unique_object)
            if not valid(row, runs):
                raise ValueError("invalid record")
            rows.append(dict(record=row, loc=dict(loc, lines=[number, number])))
    return rows


def index(rows, field):
    by_id = defaultdict(list)
    for row in sorted(rows, key=lambda r: json.dumps(r, sort_keys=True)):
        by_id[row["record"][field]].append(row)
    return dict(by_id)


def resolve(report, reports, executions, conflicts):
    """Only explicit links within this claim can lead to a receipt."""
    seen = set()
    while True:
        if report in seen:
            return None, "copy cycle"
        seen.add(report)
        entries = reports.get(report, [])
        if not entries:
            return None, "unknown source report"
        row = entries[0]["record"]
        if any(entry["record"] != row for entry in entries[1:]):
            return None, "conflicting reports"
        if "copy_of" not in row:
            if row.get("run") in conflicts:
                return None, "conflicting receipts"
            if row.get("run") not in executions:
                return None, "unknown execution"
            return row["run"], None
        report = row["copy_of"]


def shared(executions, field):
    uses = defaultdict(list)
    for run, row in executions.items():
        for item in sorted(set(row[field])):
            uses[item].append(run)
    return {item: ids for item, ids in uses.items() if len(ids) > 1}


def comparison_key(row):
    """Within one claim, compare only like tests and recorded inputs."""
    return tuple(tuple(sorted(set(row[k]))) if k in SETS and k in row else row.get(k)
                 for k in CONTROLS)


def controls(key):
    return {k: list(v) if isinstance(v, tuple) else v for k, v in zip(CONTROLS, key)
            if k not in PROTOCOL or v is not None}


def measurement(row):
    return comparison_key(row), row["result"]


def comparisons(executions, receipts):
    """Each unambiguous run contributes once, with every visible receipt location."""
    groups = {}
    for run, row in executions.items():
        outcomes = groups.setdefault(comparison_key(row), {})
        outcomes.setdefault(row["result"], {})[run] = [e["loc"] for e in receipts[run]]

    result = []
    for key, outcomes in groups.items():
        if len(outcomes) > 1:
            status = "disputed"
        elif sum(len(runs) for runs in outcomes.values()) > 1:
            status = "consistent"
        else:
            status = "single"
        result.append(dict(controls(key), outcomes=outcomes, status=status))
    return result


def matched_rerun(baseline, differences):
    """Vary one recorded factor, preferring the observation point."""
    field = next(field for field in CONTROLS if field in differences)
    change = differences[field]
    before, after = change["left"], change["right"]
    if field in SETS:
        # Even if many inputs differ, substitute at most one item.
        remove = sorted(set(before) - set(after))[:1]
        add = sorted(set(after) - set(before))[:1]
        after = sorted((set(before) - set(remove)) | set(add))
    return dict(baseline=baseline, change_only=field, before=before, after=after)


def explain(claims, claim, left, right):
    """Select only unambiguous receipts already visible within this claim."""
    group = claims.get(claim)
    if not group or any(run not in group["executions"] for run in (left, right)):
        return dict(status="unavailable", distinct_runs=None, rerun=None)

    def side(run):
        entries = group["receipts"][run]
        row = entries[0]["record"]
        source = dict(run=run, result=row["result"], locations=[e["loc"] for e in entries])
        return source, controls(comparison_key(row))

    first, a = side(left)
    second, b = side(right)
    differences, missing = {}, {}
    for field in CONTROLS:
        x, y = a.get(field), b.get(field)
        if field == "unit" and x is None and y is None:
            continue  # Unitless categorical results.
        if x is None or y is None:
            missing[field] = [name for name, value in (("left", x), ("right", y))
                              if value is None]
        elif x != y:
            differences[field] = dict(left=x, right=y)

    rerun = None
    if left == right:
        status = "same execution"
    elif differences:
        status = "incomparable"
        if not missing:
            rerun = matched_rerun(left, differences)
    elif missing:
        status = "unknown"
    elif first["result"] != second["result"]:
        status = "disputed"
    else:
        status = "consistent"
    return dict(claim=claim, left=first, right=second, distinct_runs=len({left, right}),
                status=status, differences=differences, missing=missing, rerun=rerun)


def retest(result, allowed, expected=None):
    """Offer at most one new run, with the left receipt as the control."""
    pair = result["pair"]
    if pair["status"] == "unavailable":
        return dict(status="unavailable", proposal=None, reason="need two unambiguous receipts")
    if pair["missing"]:
        return dict(status="unavailable", proposal=None, reason="need complete controls")
    if not result["complete"]:
        return dict(status="unavailable", proposal=None, reason="need complete inputs")

    def blocked(reason):
        return dict(status="blocked", proposal=None, reason=reason)

    if pair["distinct_runs"] != 2:
        return blocked("need a second execution beyond copies of this run")
    differences = pair["differences"]
    if not differences:
        return blocked("no factor differs")
    if len(differences) > 1:
        return blocked("match all but one of " + ", ".join(differences))
    factor, = differences
    if factor not in PROTOCOL:
        return blocked("keep " + factor + " fixed")
    left, right = pair["left"], pair["right"]
    if left["result"] == right["result"]:
        return blocked("need distinct predictions")
    before, after = differences[factor]["left"], differences[factor]["right"]
    if [factor, before, after] not in allowed:
        return blocked("transition absent from allowlist")

    row = result["claims"][pair["claim"]]["receipts"][left["run"]][0]["record"]
    fixed = controls(comparison_key(row))
    del fixed[factor]
    proposal = dict(claim=pair["claim"], max_runs=1, baseline=left, comparison=right,
                    fixed=fixed, change=dict(factor=factor, before=before, after=after),
                    predictions=dict(unchanged=left["result"], follows_change=right["result"]))
    # Both sets of locations include the checksums of the whole source notes.
    encoded = json.dumps(proposal, sort_keys=True).encode()
    fingerprint = "sha256:" + hashlib.sha256(encoded).hexdigest()
    if expected is not None and expected != fingerprint:
        return dict(status="stale", proposal=None, reason="proposal or source version changed")
    return dict(status="proposed", proposal=proposal, fingerprint=fingerprint)


def compare(runs, reports):
    receipts = index(runs, "run")
    executions = {}
    by_test = {}
    for run, entries in sorted(receipts.items()):
        first = entries[0]["record"]
        if all(measurement(entry["record"]) == measurement(first) for entry in entries[1:]):
            executions[run] = first
            results = by_test.setdefault(first["test"], {})
            results.setdefault(first["result"], []).append(run)

    conflicts = receipts.keys() - executions.keys()
    sources = index(reports, "report")
    rows = []
    mentions = defaultdict(list)
    for name, entries in sorted(sources.items()):
        execution, reason = resolve(name, sources, executions, conflicts)
        if execution:
            mentions[execution].append(name)
        for entry in entries:
            record = entry["record"]
            kind = "copy" if "copy_of" in record else "report"
            row = dict(entry, kind=kind, execution=execution)
            if reason:
                row["reason"] = reason
            else:
                row["agrees_with_run"] = record["result"] == executions[execution]["result"]
            rows.append(row)

    return dict(executions=list(executions), receipts=receipts, reports=rows, by_test=by_test,
                comparisons=comparisons(executions, receipts),
                conflicting_runs=sorted(conflicts),
                shared_fixtures=shared(executions, "fixtures"),
                shared_assumptions=shared(executions, "assumptions"),
                repeated_reports={k: v for k, v in mentions.items() if len(v) > 1})


def group(runs, reports):
    receipts = index(runs, "claim")
    sources = index(reports, "claim")
    return {claim: compare(receipts.get(claim, []), sources.get(claim, []))
            for claim in sorted(receipts.keys() | sources.keys())}


def collect(server, targets, runs):
    rows = []
    complete = True
    for vault, note in sorted(set(map(tuple, targets))):
        try:
            rows.extend(read(server, vault, note, runs))
        except (why.CannotInspect, ValueError, RecursionError):
            complete = False
    return rows, complete


def inspect(server, runs, reports):
    receipts, runs_ok = collect(server, runs, True)
    sources, reports_ok = collect(server, reports, False)
    claims = group(receipts, sources)
    resolved = all(not c["conflicting_runs"] and all(r["execution"] for r in c["reports"])
                   for c in claims.values())
    return dict(inputs_complete=runs_ok and reports_ok,
                complete=runs_ok and reports_ok and resolved, claims=claims)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--compare", nargs=3, metavar=("CLAIM", "LEFT_RUN", "RIGHT_RUN"),
                        help="explain a pair of executions in one claim")
    parser.add_argument("--allow-trial", nargs=3, action="append", default=[],
                        metavar=("FACTOR", "BEFORE", "AFTER"),
                        help="limit --compare to a matched retest (repeat for alternatives)")
    parser.add_argument("--verify-retest", metavar="FINGERPRINT",
                        help="require the same proposal from fresh reads")
    for flag in ("--runs", "--reports"):
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"),
                            action="append", required=flag == "--runs", default=[])
    args = parser.parse_args()
    if args.allow_trial and not args.compare:
        parser.error("--allow-trial requires --compare")
    if args.verify_retest is not None and not args.allow_trial:
        parser.error("--verify-retest requires --allow-trial")
    for factor, before, after in args.allow_trial:
        if factor not in PROTOCOL or not label(before) or not label(after) or before == after:
            parser.error("expected a protocol factor and two distinct settings")
    if not args.reports and not args.compare:
        parser.error("--reports is required unless comparing a pair")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with why.connect(args.binary, args.root, caller) as server:
            result = inspect(server, args.runs, args.reports)
        if args.compare:
            pair = explain(result["claims"], *args.compare)
            result["pair"] = pair
            if pair["status"] == "unavailable" or pair.get("missing"):
                result["complete"] = False
            if args.allow_trial:
                pair["rerun"] = None  # Never offer the unconstrained hint in this mode.
                result["retest"] = retest(result, args.allow_trial, args.verify_retest)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    if args.verify_retest is not None and result["retest"]["proposal"] is None:
        return 1
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
