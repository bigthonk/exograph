"""Review a report's certainty or compare two explicitly linked handoffs."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reproduction-check"))
import check  # noqa: E402

LEVELS = ("hunch", "inferred", "confirmed")
MAX_RECORDS = 128


def valid(row, decision):
    if not isinstance(row, dict):
        return False
    fields = {"id", "claim", "text"}
    if decision:
        fields.add("decided_by")
        if not check.label(row.get("decided_by")) or not row["decided_by"].startswith("person:"):
            return False
        if not check.label(row["decided_by"][7:]):
            return False
    else:
        fields.add("certainty")
        if row.get("certainty") not in LEVELS:
            return False
        if "run" in row:
            fields.add("run")
        if "change" in row:
            if "derived_from" not in row or row["change"] not in ("inference", "correction"):
                return False
            fields.add("change")
    if not all(check.label(row.get(k)) for k in fields):
        return False
    if decision or "derived_from" in row:
        fields.add("derived_from")
        ref = row.get("derived_from")
        if not isinstance(ref, list) or len(ref) != 3 or not all(map(check.label, ref)):
            return False
    return set(row) == fields


def read(server, vault, note, decision):
    """Check a complete source note before exposing even one of its records."""
    if (not note.startswith("sources/") or "\\" in note
            or any(part in ("", ".", "..") for part in note.split("/"))):
        raise ValueError("expected source note")
    target = dict(vault=vault, note=note)
    body = check.why.page(server, "read", dict(target, max_lines=2000))
    text = body["text"]
    loc = dict(target, checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
    if body["truncated"] or any(body["loc"].get(k) != v for k, v in loc.items()):
        raise ValueError("incomplete source")
    lines = text.split("\n")
    if lines[0].rstrip("\r") != ("# Decisions" if decision else "# Claims"):
        raise ValueError("unexpected note")
    rows = {}
    for number, line in enumerate(lines[1:], 2):
        if line.strip():
            row = json.loads(line, object_pairs_hook=check.unique_object)
            if not valid(row, decision) or row["id"] in rows:
                raise ValueError("invalid or duplicate record")
            rows[row["id"]] = dict(row, loc=dict(loc, lines=[number, number]))
    return rows


def chain(server, tip, claims, decisions, notes):
    """Only open named sources on the walk, under the original identity."""
    seen = set()
    path = []
    while True:
        vault, note, key = tip
        target = vault, note
        if tip in seen:
            return path, "cycle"
        if len(path) == MAX_RECORDS:
            return path, "record limit"
        seen.add(tip)
        if (target in claims) == (target in decisions):
            return path, "source outside selection or ambiguous role"
        if target not in notes:
            try:
                notes[target] = read(server, vault, note, target in decisions)
            except (check.why.CannotInspect, ValueError, RecursionError):
                notes[target] = {}
        row = notes[target].get(key)
        if not row or (path and row["claim"] != path[-1]["claim"]):
            return path, "unavailable record"
        path.append({k: v for k, v in row.items() if k != "derived_from"})
        if "derived_from" not in row:
            return path, None
        tip = tuple(row["derived_from"])


def measurement(step, entries, used, gap, complete):
    if not entries:
        return "unresolved measurement"
    first = entries[0]["record"]
    if any(check.measurement(e["record"]) != check.measurement(first) for e in entries[1:]):
        return "unresolved measurement"
    step["receipt"] = entries[0]
    if step["run"] in used:
        return "repeated measurement"
    if first["result"] != "pass":
        return "non-passing measurement"
    if not complete:
        return "unresolved measurement"
    return "unknown prior use" if gap else "new passing measurement"


def inspect(server, tip, claims, decisions, runs):
    path, gap = chain(server, tuple(tip), set(map(tuple, claims)), set(map(tuple, decisions)), {})
    return review(path, gap, *check.collect(server, runs, True))


def review(path, gap, receipts, complete):
    path.reverse()
    gaps = [gap] if gap else []
    if not complete:
        gaps.append("incomplete execution notes")
    matching = [r for r in receipts if path and r["record"]["claim"] == path[0]["claim"]]
    by_run = check.index(matching, "run")
    candidates = []
    used = set()
    previous = None
    for step in path:
        if "decided_by" in step:
            step["kind"] = "operational choice"
            continue  # A choice leaves the certainty of its premise alone.

        step["kind"] = step.get("change", "copy" if previous or gap else "origin")
        if "run" in step:
            run = step["run"]
            step["kind"] = measurement(step, by_run.get(run), used, gap, complete)
            if step["kind"] == "unresolved measurement":
                gaps.append("verification unresolved")
            used.add(run)

        if (previous and LEVELS.index(step["certainty"]) > LEVELS.index(previous["certainty"])
                and step["kind"] != "new passing measurement"):
            candidates.append(dict(
                before=previous, after=step,
                question="What new observation supports this increase in certainty, "
                         "and where can the reviewer check it?"))
        previous = step
    status = "partial" if gaps else "review" if candidates else "no candidates"
    return dict(status=status, path=path, gaps=gaps, candidates=candidates)


def reference(step):
    return step["loc"]["vault"], step["loc"]["note"], step["id"]


def first_difference(path, common, shared_runs):
    """Skip choices and copied assertions. Keep the actual edge for review."""
    previous = None
    used = set(shared_runs)
    for step in path:
        if "decided_by" in step:
            continue
        if common:
            if "run" in step:
                used.add(step["run"])
            if reference(step) == reference(common):
                common = None
            previous = step
            continue

        reasons = []
        if previous and step["certainty"] != previous["certainty"]:
            reasons.append("certainty")
        if "change" in step:
            reasons.append(step["change"])
        if "run" in step and step["run"] not in used:
            unresolved = step["kind"] == "unresolved measurement"
            reasons.append("unresolved measurement" if unresolved else "measurement")
        if reasons:
            return dict(before=previous, after=step, reasons=reasons)
        previous = step
    return None


def compare(server, tip, other, claims, decisions, runs):
    notes = {}
    claims, decisions = set(map(tuple, claims)), set(map(tuple, decisions))
    receipts, complete = check.collect(server, runs, True)

    def review_tip(start):
        path, gap = chain(server, tuple(start), claims, decisions, notes)
        return dict(review(path, gap, receipts, complete), first_difference=None)

    left, right = review_tip(tip), review_tip(other)
    result = dict(status="partial", left=left, right=right, last_common=None, shared_runs=[])
    a, b = left["path"], right["path"]
    if not a or not b or any("cycle" in side["gaps"] for side in (left, right)):
        return result
    partial = left["gaps"] or right["gaps"]
    if a[-1]["claim"] != b[-1]["claim"]:
        if not partial:
            result["status"] = "different claims"
        return result

    # A shared ancestor may be visible even if an older link is unavailable
    # or the two walks hit the record limit at different places.
    ancestors = {reference(step) for step in a if "certainty" in step}
    common = next((step for step in reversed(b) if reference(step) in ancestors), None)
    shared = {s["run"] for s in a if "run" in s} & {s["run"] for s in b if "run" in s}
    result.update(last_common=common, shared_runs=sorted(shared))
    if not partial:
        result["status"] = ("shared premise" if common else
                            "shared measurement" if shared else "no common origin")
    if common or not partial:
        for report in (left, right):
            report["first_difference"] = first_difference(report["path"], common, shared)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--tip", nargs=3, metavar=("VAULT", "NOTE", "ID"), required=True)
    parser.add_argument("--compare", nargs=3, metavar=("VAULT", "NOTE", "ID"),
                        help="compare the tip with this second report")
    for flag, help_text in [("--claims", "report log in scope"),
                            ("--decisions", "trusted human decision log"),
                            ("--runs", "trusted execution receipts")]:
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"), action="append",
                            default=[], help=help_text)
    args = parser.parse_args()
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with check.why.connect(args.binary, args.root, caller) as server:
            if args.compare:
                result = compare(server, args.tip, args.compare, args.claims, args.decisions, args.runs)
            else:
                result = inspect(server, args.tip, args.claims, args.decisions, args.runs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, RecursionError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(result["status"] == "partial")


if __name__ == "__main__":
    sys.exit(main())
