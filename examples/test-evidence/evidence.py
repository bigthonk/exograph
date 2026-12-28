"""Check one review citation against test receipts visible to this reader."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "claim-audit"))
import audit  # noqa: E402
import why  # noqa: E402

PINS = ("revision", "platform", "run_id")
OUTCOMES = ("passed", "failed", "skipped", "ignored", "cancelled", "filtered", "absent")


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:-]+", value):
        raise ValueError("invalid identifier")
    return value


def check_access(value):
    """Honor Factory's denial marker even inside an otherwise unused field."""
    if isinstance(value, dict):
        if value.get("authorized", True) is not True:
            raise ValueError("unavailable")
        for child in value.values():
            check_access(child)
    elif isinstance(value, list):
        for child in value:
            check_access(child)


def citation(event, loc):
    check_access(event)
    ref, = event["test_refs"]
    revision = identifier(event["revision"])
    if (event["kind"] != "review" or ref.get("revision", revision) != revision
            or ref["outcome"] not in OUTCOMES):
        raise ValueError("invalid citation")
    fields = {k: identifier(ref[k]) for k in ("platform", "run_id", "suite", "case")}
    return dict(fields, review_id=identifier(event["id"]), revision=revision,
                outcome=ref["outcome"], loc=loc)


def observations(run, loc, claim, names):
    """Only checks in the cited suite can describe this case."""
    check_access(run)
    pins = {k: identifier(run[k]) for k in PINS}
    different = [k for k in PINS if pins[k] != claim[k]]
    base = dict(pins, different=different, loc=loc)
    if run.get("suite_status") in ("passed", "failed"):
        base["suite_status"] = run["suite_status"]
    suite = run.get("suites", {}).get(claim["suite"])
    if suite is None:
        return [dict(base, case=None, outcome=None, reason="missing suite")]
    checks = suite.get("checks", {})
    if not isinstance(checks, dict):
        raise ValueError("invalid checks")
    matches = sorted(names.intersection(checks))
    if not matches:
        return [dict(base, case=None, outcome=None, reason="missing case")]

    state, selection = suite["state"], suite["selection"]
    if state not in ("finished", "failed", "cancelled", "absent"):
        raise ValueError("invalid state")
    if selection == "all":
        selected = checks.keys()
    elif state == "absent" and selection is None:
        selected = set()
    elif isinstance(selection, list):
        selected = set(map(identifier, selection))
        if len(selected) != len(selection) or not selected <= checks.keys():
            raise ValueError("invalid selection")
    else:
        raise ValueError("invalid selection")

    rows = []
    for case in matches:
        outcome = checks[case]
        if outcome not in OUTCOMES:
            raise ValueError("invalid outcome")
        row = dict(base, case=case, state=state, outcome=outcome)
        if len(matches) > 1:
            row["conflict"] = "ambiguous alias"
        elif state == "absent":
            if selection is not None or outcome != "absent":
                row["conflict"] = "inconsistent absent suite"
        elif (case not in selected) != (outcome == "filtered"):
            row["conflict"] = "selection disagrees with check"
        if not different and "conflict" not in row and outcome != "absent":
            row["agrees"] = outcome == claim["outcome"]
        rows.append(row)
    return rows


def summarize(claim, rows, head):
    if claim["revision"] != head:
        return "unknown", "review is for another revision"
    exact = [r for r in rows if not r["different"]]
    current = [r for r in rows if r["revision"] == head and r["platform"] == claim["platform"]]
    if any("conflict" in r for r in current):
        return "conflict", "ambiguous or inconsistent receipt"
    if {"passed", "failed"} <= {r["outcome"] for r in current}:
        return "conflict", "current runs disagree"
    if not exact:
        return "unknown", "no receipt for the cited run, revision and platform"
    # Each matched name already resolves to the cited case. Keep its spelling for display.
    if len({(r.get("state"), r["outcome"]) for r in exact}) > 1:
        return "conflict", "receipts disagree for the cited run"

    row = exact[0]
    outcome = row["outcome"]
    if outcome in (None, "absent"):
        return "unknown", row.get("reason", "no case result recorded")
    if outcome == "failed":
        return "failed", "the cited case failed"
    if outcome in ("skipped", "filtered", "ignored"):
        return "not run", "the cited case was " + outcome
    if outcome != "passed" or row["state"] != "finished":
        return "unknown", "case or suite did not finish normally"
    if claim["outcome"] != "passed":
        return "mismatch", "the case passed but the review cited another result"
    return "supported", "the cited case passed on this revision and platform"


def inspect(server, review, receipts, head, aliases=()):
    try:
        (event, loc), = audit.source(server, *review, "# Review")
        claim = citation(event, loc)
        names = {claim["case"], *map(identifier, aliases)}
        rows = []
        for target in sorted(set(map(tuple, receipts))):
            for run, loc in audit.source(server, *target, "# Test receipts"):
                rows.extend(observations(run, loc, claim, names))
        status, reason = summarize(claim, rows, identifier(head))
        return dict(status=status, reason=reason, head=head, claim=claim, receipts=rows)
    except (why.CannotInspect, ValueError, TypeError, KeyError, AttributeError,
            RecursionError):
        return {"status": "unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--head", required=True)
    parser.add_argument("--review", nargs=2, metavar=("VAULT", "NOTE"), required=True)
    parser.add_argument("--receipts", nargs=2, metavar=("VAULT", "NOTE"),
                        action="append", default=[])
    parser.add_argument("--alias", action="append", default=[], metavar="RECEIPT_CASE",
                        help="map this name in the cited suite to the cited case")
    args = parser.parse_args()
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with why.connect(args.binary, args.root, caller) as server:
            result = inspect(server, args.review, args.receipts, args.head, args.alias)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        print("Cannot inspect evidence.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "supported" else 1


if __name__ == "__main__":
    sys.exit(main())
