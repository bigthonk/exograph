"""Review a report's certainty or compare two explicitly linked handoffs."""

import argparse
from datetime import date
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


def source(server, vault, note, heading):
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
    if lines[0].rstrip("\r") != heading:
        raise ValueError("unexpected note")
    entries = []
    for number, line in enumerate(lines[1:], 2):
        if line.strip():
            row = json.loads(line, object_pairs_hook=check.unique_object)
            if not isinstance(row, dict) or "loc" in row:
                raise ValueError("invalid record")
            entries.append((row, dict(loc, lines=[number, number])))
    return entries


def read(server, vault, note, decision):
    rows = {}
    for row, loc in source(server, vault, note, "# Decisions" if decision else "# Claims"):
        if not valid(row, decision) or row["id"] in rows:
            raise ValueError("invalid or duplicate record")
        rows[row["id"]] = dict(row, loc=loc)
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


def receipt_for(entries):
    if not entries:
        return None
    first = entries[0]["record"]
    if any(check.measurement(e["record"]) != check.measurement(first) for e in entries[1:]):
        return None
    return entries[0]


def measurement(step, entries, used, gap, complete):
    receipt = receipt_for(entries)
    if not receipt:
        return "unresolved measurement"
    step["receipt"] = receipt
    if step["run"] in used:
        return "repeated measurement"
    if receipt["record"]["result"] != "pass":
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


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


def history_events(entries, tips, common, baseline_runs):
    """Validate the whole declared interval, including rows beyond the cutoff."""
    if not entries:
        raise ValueError("missing coverage")
    (header, loc), *rows = entries
    if (set(header) != {"from", "through", "events", "tips", "premise"}
            or day(header["from"]) > day(header["through"])
            or type(header["events"]) is not int or header["events"] != len(rows)
            or tips[0] == tips[1] or header["tips"] not in (tips, tips[::-1])
            or header["premise"] not in common):
        raise ValueError("incomplete coverage")
    events = []
    for row, at in rows:
        if not header["from"] <= day(row.get("on")) <= header["through"]:
            raise ValueError("event outside coverage")
        if "withdraw" in row:
            if (set(row) != {"on", "withdraw", "reason"} or not check.label(row["reason"])
                    or not (row["withdraw"] == header["premise"] or check.label(row["withdraw"]))):
                raise ValueError("invalid withdrawal")
        elif (set(row) != {"on", "report", "run", "text"} or row["report"] not in tips
              or not check.label(row["run"]) or not check.label(row["text"])):
            raise ValueError("invalid observation")
        events.append(dict(row, loc=at))

    # Validate references throughout the log. A withdrawal wins a same-day
    # tie, so first collect all observations made that day.
    events.sort(key=lambda e: (e["on"], "withdraw" in e))
    cited = set(baseline_runs)
    for event in events:
        if "run" in event:
            cited.add(event["run"])
        elif event["withdraw"] != header["premise"] and event["withdraw"] not in cited:
            raise ValueError("unknown withdrawal target")
    return dict(header, loc=loc), events


def unknown(as_of, gap, **evidence):
    return dict(as_of=as_of, status="unknown", left=None, right=None, gap=gap, **evidence)


def support_as_of(as_of, entries, left, right, receipts):
    """Project later evidence onto two fixed reports without rewriting either path."""
    paths = (left, right)
    if any("certainty" not in path[-1] for path in paths):
        raise ValueError("expected two assertions")
    tips = [list(reference(path[-1])) for path in paths]
    other = {reference(s) for s in right if "certainty" in s}
    common = [list(reference(s)) for s in left if reference(s) in other]
    evidence = {s["run"]: s["receipt"] for path in paths for s in path if "run" in s}
    coverage, events = history_events(entries, tips, common, evidence)
    if not coverage["from"] <= as_of <= coverage["through"]:
        return unknown(as_of, "outside history coverage", coverage=coverage)
    premise = next(s for s in left if list(reference(s)) == coverage["premise"])
    matching = [r for r in receipts if r["record"]["claim"] == premise["claim"]]
    by_run = check.index(matching, "run")
    uses = [{s["run"] for s in path if "run" in s} for path in paths]
    observations, withdrawals = [], []
    withdrawn = set()
    premise_active = "run" not in premise or premise["receipt"]["record"]["result"] == "pass"
    for event in events:
        if event["on"] > as_of:
            break
        if "withdraw" in event:
            withdrawals.append(event)
            if event["withdraw"] == coverage["premise"]:
                premise_active = False
                if "run" in premise:
                    withdrawn.add(premise["run"])
            else:
                withdrawn.add(event["withdraw"])
        else:
            run = event["run"]
            receipt = receipt_for(by_run.get(run))
            observations.append(dict(event, receipt=receipt))
            uses[tips.index(event["report"])].add(run)
            evidence[run] = receipt

    if premise.get("run") in withdrawn:
        premise_active = False
    trace = dict(coverage=coverage, premise=premise, premise_active=premise_active,
                 withdrawals=withdrawals, withdrawn_runs=sorted(withdrawn), observations=observations)
    if None in evidence.values():
        return unknown(as_of, "unresolved observation", **trace)
    passing = {run for run, entry in evidence.items()
               if run not in withdrawn and entry["record"]["result"] == "pass"}
    shared = uses[0] & uses[1] & passing

    def side(runs):
        independent = sorted((runs & passing) - shared)
        status = ("independently supported" if independent else
                  "disputed" if premise_active or shared else "unsupported")
        return dict(status=status, independent_runs=independent)

    a, b = map(side, uses)
    remaining = [s["status"] for s in (a, b) if s["status"] != "unsupported"]
    status = ("unsupported" if not remaining else
              "disputed" if len(remaining) == 2 else remaining[0])
    return dict(as_of=as_of, status=status, shared_runs=sorted(shared), left=a, right=b, **trace)


def compare(server, tip, other, claims, decisions, runs, as_of=None, history=None):
    notes = {}
    claims, decisions = set(map(tuple, claims)), set(map(tuple, decisions))
    receipts, complete = check.collect(server, runs, True)

    def review_tip(start):
        path, gap = chain(server, tuple(start), claims, decisions, notes)
        return dict(review(path, gap, receipts, complete), first_difference=None)

    left, right = review_tip(tip), review_tip(other)
    result = dict(status="partial", left=left, right=right, last_common=None, shared_runs=[])
    if as_of is not None:
        result["support"] = unknown(as_of, "incomplete comparison")
    a, b = left["path"], right["path"]
    if not a or not b or any("cycle" in side["gaps"] for side in (left, right)):
        return result
    partial = left["gaps"] or right["gaps"]
    if a[-1]["claim"] != b[-1]["claim"]:
        if as_of is not None:
            result["support"]["gap"] = "different claims"
        elif not partial:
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
    if as_of is not None and not partial:
        try:
            if not history:
                raise ValueError("missing history")
            entries = source(server, *history, "# Evidence history")
            result["support"] = support_as_of(day(as_of), entries, a, b, receipts)
        except (check.why.CannotInspect, ValueError, RecursionError):
            result["support"]["gap"] = "incomplete evidence history"
        if result["support"]["status"] == "unknown":
            result["status"] = "partial"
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
    parser.add_argument("--as-of", type=day, metavar="YYYY-MM-DD",
                        help="check remaining support through this day")
    parser.add_argument("--history", nargs=2, metavar=("VAULT", "NOTE"),
                        help="trusted evidence history for the two reports")
    for flag, help_text in [("--claims", "report log in scope"),
                            ("--decisions", "trusted human decision log"),
                            ("--runs", "trusted execution receipts")]:
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"), action="append",
                            default=[], help=help_text)
    args = parser.parse_args()
    if (args.as_of or args.history) and not (args.as_of and args.history and args.compare):
        parser.error("--as-of and --history require each other and --compare")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with check.why.connect(args.binary, args.root, caller) as server:
            if args.compare:
                result = compare(server, args.tip, args.compare, args.claims, args.decisions,
                                 args.runs, args.as_of, args.history)
            else:
                result = inspect(server, args.tip, args.claims, args.decisions, args.runs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, RecursionError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(result["status"] == "partial")


if __name__ == "__main__":
    sys.exit(main())
