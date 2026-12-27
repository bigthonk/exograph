"""Preview the impact of withdrawing one execution across selected decisions."""

import argparse
import json
import re
import sys

import lineage
import receipts
from receipts import reproduction

# A whole-document citation can fan out to many reports with long copy chains.
MAX_PATH_STEPS = 16384


def original(entries):
    return dict(entries[0]["record"], locations=[entry["loc"] for entry in entries])


def trace_reports(group, paths, problems):
    """Retain every cited route and distinguish what each copy said from the receipt."""
    by_id = reproduction.index(group["reports"], "report")
    reached, unknown = {}, []
    remaining = MAX_PATH_STEPS
    for row in group["reports"]:
        routes = paths.get(lineage.key(row["loc"]))
        if not routes:
            continue
        record = row["record"]
        item = dict(report=record["report"], result=record["result"], paths=routes)
        run = row["execution"]
        suffix = list(receipts.chain(row, by_id, group["receipts"][run][0])) if run else []
        remaining -= sum(len(path) + len(suffix) for path in routes)
        if remaining < 0:
            problems.append("withdrawal path limit")
            break
        if run is None:
            unknown.append(dict(item, reason=row["reason"]))
            continue
        for step in suffix[:-1]:
            parent = by_id[step["report"]][0]
            step.update(result=parent["record"]["result"], agrees_with_run=parent["agrees_with_run"])
        item.update(agrees_with_run=row["agrees_with_run"], paths=[p + suffix for p in routes])
        reached.setdefault(run, []).append(item)
    return reached, unknown


def impact(server, decision, selected, runs, sources, complete):
    vault, note, line_id, expected = decision
    markers = {}
    walk = lineage.walk(server, vault, note, line_id, markers=markers)
    documents = [g for g in walk["origins"] if "note" in g["source"]]
    # A changed document cannot supply intermediate links on this walk.
    sources = sources.copy()
    paths, matched = receipts.cited_paths(documents, markers, sources, keep_all=True)
    rows = [row for source in sources.values() for row in source
            if row["record"]["claim"] == selected["claim"]]
    group = reproduction.compare(runs, rows)
    problems = sorted({gap["reason"] for gap in walk["gaps"]})
    reached, unknown = trace_reports(group, paths, problems)
    if not complete or not matched:
        problems.append("incomplete receipt or report inputs")
    if not reached and not unknown and not problems:
        problems.append("no matching report citations")
    # Only expose a decision location confirmed by the reader, never the query
    # coordinates of a missing or inaccessible observation.
    loc = next((path[0]["loc"] for doc in documents for path in doc["paths"]), None)
    removed = reached.pop(selected["run"], [])
    support, dissent, other = [], [], []
    for run, reports in sorted(reached.items()):
        receipt = original(group["receipts"][run])
        receipt["reports"] = reports
        if reproduction.comparison_key(receipt) != reproduction.comparison_key(selected):
            other.append(receipt)
        elif receipt["result"] == expected:
            support.append(receipt)
        else:
            dissent.append(receipt)

    affected = bool(removed)
    if problems or unknown:
        status = "partial access"
        if not removed:
            affected = None
    elif not removed:
        status = "unaffected"
    elif support:
        status = "surviving support"
    else:
        status = "no visible support"
    return dict(decision=loc, expected_result=expected, status=status, affected=affected,
                removed_reports=removed, support=support, dissent=dissent, other_controls=other,
                unknown=unknown, problems=problems)


def inspect(server, claim, run, decisions, reports, runs):
    records, sources, complete = receipts.catalog(server, reports, runs)
    records = [row for row in records if row["record"]["claim"] == claim]
    group = reproduction.compare(records, [])
    if run not in group["executions"]:
        return dict(complete=False, withdrawn=None, decisions=[], problem="receipt unavailable")
    selected = original(group["receipts"][run])
    answers = [impact(server, decision, selected, records, sources, complete)
               for decision in decisions]
    return dict(complete=all(d["status"] != "partial access" for d in answers),
                withdrawn=selected, decisions=answers,
                limits="Preview only. Decisions are unchanged. Only selected visible citations "
                       "and recorded controls are checked. Distinct runner IDs cannot prove "
                       "independence.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--withdraw", nargs=2, metavar=("CLAIM", "RUN"), required=True)
    parser.add_argument("--decision", nargs=4, metavar=("VAULT", "NOTE", "LINE_ID", "RESULT"),
                        action="append", required=True, help="decision and result it relies on")
    for flag in ("--reports", "--runs"):
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"),
                            action="append", required=True)
    args = parser.parse_args()
    for _, _, line_id, result in args.decision:
        if not re.fullmatch("[0-9a-f]{12}", line_id) or not reproduction.label(result):
            parser.error("expected a 12-digit lowercase hex line ID and an exact result label")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with lineage.why.connect(args.binary, args.root, caller) as server:
            report = inspect(server, *args.withdraw, args.decision, args.reports, args.runs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
