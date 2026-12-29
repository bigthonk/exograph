"""Trace the objections to one claim at a pull request's selected head."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "examples" / "test-evidence"))
sys.path.insert(0, str(ROOT / "eval"))
from evidence import audit, check_access, identifier, why  # noqa: E402
from forge_sources import render  # noqa: E402

STATES = {"objection": "CHANGES_REQUESTED", "reopen": "CHANGES_REQUESTED",
          "repair": "COMMENTED", "clear": "APPROVED", "dismiss": "APPROVED"}


def ids(values):
    if not isinstance(values, list):
        raise ValueError("missing inventory")
    unique = {render.number(value, "review") for value in values}
    if len(unique) != len(values):
        raise ValueError("duplicate review")
    return unique


def login(user):
    if not isinstance(user, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", user):
        raise ValueError("invalid login")
    return user.lower()


def validate_review(row):
    kind = row["kind"]
    fields = ("pull", "claim", "scope", "kind") + render.REVIEW
    if kind != "objection":
        fields += ("objection",)
        render.number(row["objection"], "objection")
    if kind == "clear":
        fields += ("repair",)
        render.number(row["repair"], "repair")
    render.take(row, "review", fields)
    render.number(row["id"], "review")
    identifier(row["claim"])
    identifier(row["scope"])
    login(row["user"])
    when = render.time(row["submitted_at"], "review")
    datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ")
    if (not when.isascii() or row["state"] != STATES[kind] or row["edited_at"] is not None
            or not render.text(row["body"], "review").strip()):
        raise ValueError("ambiguous review")


def trace(objection, reviews, author, revision, complete):
    history = [r for r in reviews if r.get("objection", r["id"]) == objection]
    original = next((r for r in history if r["kind"] == "objection"), None)
    result = dict(id=objection, history=history)
    if not complete or not original:
        return dict(result, status="unknown", reason="missing review history")
    if len({r["submitted_at"] for r in history}) != len(history):
        return dict(result, status="unknown", reason="ambiguous review order")

    status, reason = "outstanding", "no matching disposition"
    implementers = {author}
    repair = None
    for row in history:
        kind = row["kind"]
        if row is original:
            continue
        if row["submitted_at"] <= original["submitted_at"]:
            row["ignored"] = "before objection"
        elif row["claim"] != original["claim"] or row["scope"] != original["scope"]:
            row["ignored"] = "different claim or scope"
        elif row["commit_id"] != revision:
            row["ignored"] = "different revision"
        elif kind == "reopen":
            repair = None
            status, reason = "outstanding", "reopened"
        elif kind == "repair":
            implementers.add(login(row["user"]))
            repair = row
            status, reason = "outstanding", "repair awaits independent review"
        elif login(row["user"]) in implementers:
            row["ignored"] = "self review"
        elif kind == "dismiss":
            status, reason = "dismissed", "independent dismissal"
        elif not repair or row["repair"] != repair["id"]:
            row["ignored"] = "no matching current repair"
        else:
            status, reason = "repaired", "independent clearance of the current repair"
    return dict(result, scope=original["scope"], status=status, reason=reason)


def summarize(entries, pull, claim, revision):
    (header, loc), *events = entries
    if (header["pull"] != pull or header["claim"] != identifier(claim)
            or not re.fullmatch(r"https://[a-z0-9.-]+/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*", pull)
            or header["head"]["sha"] != render.sha(revision, "head")):
        return {"status": "unknown", "reason": "selection mismatch"}
    author = login(header["user"])
    merged, commit = header["merged"], header["merge_commit_sha"]
    if type(merged) is not bool or merged != (commit is not None):
        raise ValueError("inconsistent landing")
    if merged:
        render.sha(commit, "merge")
    cited = ids(header.get("objections", []))
    expected = ids(header.get("review_ids", []))
    reviews, releases, checks = [], [], []
    for row, at in events:
        if row["pull"] != pull:
            raise ValueError("mixed pulls")
        same = render.sha(row["commit_id"], "commit") == revision
        if row["kind"] == "release":
            releases.append(dict(tag=identifier(row["tag"]), revision=row["commit_id"],
                                 selected_revision=same, loc=at))
        elif row["kind"] == "check":
            if row["outcome"] not in ("passed", "failed", "skipped"):
                raise ValueError("unknown check")
            checks.append(dict(name=identifier(row["name"]), claim=identifier(row["claim"]),
                               revision=row["commit_id"], outcome=row["outcome"], loc=at,
                               matches=same and row["claim"] == claim))
        else:
            validate_review(row)
            reviews.append(dict(row, loc=at))

    reviews.sort(key=lambda r: r["submitted_at"])
    observed = ids([r["id"] for r in reviews])
    roots = {r["id"] for r in reviews if r["kind"] == "objection" and r["claim"] == claim}
    complete = (header.get("complete") is True and expected == observed and cited == roots
                and all(r.get("objection", r["id"]) in cited for r in reviews)
                and all(r["repair"] in observed for r in reviews if r["kind"] == "clear"))
    items = [trace(key, reviews, author, revision, complete) for key in sorted(cited | roots)]
    statuses = {item["status"] for item in items}
    if not items or "unknown" in statuses:
        status = "unknown"
    elif "outstanding" in statuses:
        status = "outstanding"
    elif "dismissed" in statuses:
        status = "dismissed" if len(statuses) == 1 else "mixed"
    else:
        status = "repaired"
    report = dict(status=status, claim=claim, revision=revision, objections=items,
                  pull=dict(url=pull, author=author, merged=merged, merge_commit_sha=commit,
                            body=render.text(header["body"], "description"), loc=loc),
                  releases=releases, checks=checks)
    if not items:
        report["reason"] = "no cited review history"
    return report


def inspect(server, source, pull, claim, revision):
    try:
        entries = audit.source(server, *source, "# Review evidence")
        for row, _ in entries:
            check_access(row)
        return summarize(entries, pull, claim, revision)
    except (why.CannotInspect, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return {"status": "unknown", "reason": "unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--source", nargs=2, metavar=("VAULT", "NOTE"), required=True)
    parser.add_argument("--pull", required=True)
    parser.add_argument("--claim", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with why.connect(args.binary, args.root, caller) as server:
            result = inspect(server, args.source, args.pull, args.claim, args.revision)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        print("Cannot inspect evidence.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "repaired" else 1


if __name__ == "__main__":
    sys.exit(main())
