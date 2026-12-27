"""Compare upstream inputs of selected failed runs and successful controls."""

import argparse
from collections import defaultdict, deque
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from pathlib import Path
import sys

import protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reproduction-check"))
import check  # noqa: E402

MAX_EDGES = 128


def receipts(rows):
    # The reproduction checker scopes IDs by claim. Cross-claim references
    # need an unambiguous producer across the entire selected set of notes.
    result = {}
    for run, entries in check.index(rows, "run").items():
        first = entries[0]["record"]
        if all(e["record"]["claim"] == first["claim"]
               and check.measurement(e["record"]) == check.measurement(first)
               for e in entries[1:]):
            result[run] = entries[0]
    return result


def dependencies(record):
    yield "test", record["test"]
    for name in sorted(set(record["fixtures"])):
        if name.startswith("output:"):
            yield "output", name.removeprefix("output:")
        else:
            yield "fixture", name
    for name in sorted(set(record["assumptions"])):
        yield "assumption", name


def walk(root, ledger, budget):
    """Breadth first. Only materialized producer receipts extend a path."""
    paths = {}
    queue = deque([(root, [])])
    seen = {root}
    graph = TopologicalSorter()
    gaps = set()
    visited = 0
    while queue:
        run, prefix = queue.popleft()
        entry = ledger[run]
        for kind, name in dependencies(entry["record"]):
            if visited == budget:
                gaps.add("edge limit")
                return paths, visited, gaps
            visited += 1
            path = prefix + [dict(run=run, loc=entry["loc"], kind=kind, name=name)]
            if kind == "output":
                if name not in ledger:
                    gaps.add("unresolved producer")
                    continue
                graph.add(run, name)
                if name == root:
                    continue
                if name not in seen:
                    seen.add(name)
                    queue.append((name, path))
            paths.setdefault((kind, name), path)
    try:
        graph.prepare()
    except CycleError:
        gaps.add("cyclic provenance")
    return paths, visited, gaps


def discriminate(kind, name, hits, unknown):
    change = {
        "fixture": "substitute an independently validated fixture",
        "assumption": "measure the premise independently and vary it",
        "test": "cross-check the same inputs with an independent test",
        "output": "regenerate the output with an independent build",
    }[kind]
    if unknown:
        first = "Recover missing control evidence first. "
    elif hits:
        first = "Check what differs in the passing uses. "
    else:
        first = ""
    return (f"{first}For {name}, {change} while holding other inputs fixed. "
            "Compare whether the failures persist and whether the controls still pass.")


def discover(runs, reports, failed, controls, limit=MAX_EDGES,
             runs_ok=True, reports_ok=True):
    failed, controls = sorted(set(failed)), sorted(set(controls))
    if set(failed).intersection(controls) or not 1 <= limit <= MAX_EDGES:
        raise ValueError("invalid cohorts or edge limit")
    ledger = receipts(runs)
    gaps = set()
    if not runs_ok:
        gaps.add("incomplete receipts")
    if not reports_ok:
        gaps.add("incomplete reports")
    if len(failed) < 2:
        gaps.add("need two distinct failures")
    if not controls:
        gaps.add("no controls")

    # Reports annotate the selected executions. Even a direct report
    # without a receipt cannot introduce a new attempt.
    mentions = defaultdict(list)
    groups = check.group(runs, reports) if reports else {}
    for group in groups.values():
        for row in group["reports"]:
            execution = row["execution"]
            if execution not in ledger:
                gaps.add("unresolved report")
                continue
            mentions[execution].append(dict(report=row["record"]["report"], kind=row["kind"],
                                            agrees=row["agrees_with_run"], loc=row["loc"]))

    attempts = {}
    reached = defaultdict(dict)
    visited = 0
    for root in failed + controls:
        expected = "fail" if root in failed else "pass"
        entry = ledger.get(root)
        if entry is None or entry["record"]["result"] != expected:
            gaps.add("unresolved run or unexpected outcome")
            continue
        paths, count, missing = walk(root, ledger, limit - visited)
        visited += count
        gaps.update(missing)
        attempts[root] = dict(result=expected, claim=entry["record"]["claim"], loc=entry["loc"],
                              reports=mentions[root], gaps=sorted(missing))
        for key, path in paths.items():
            reached[key][root] = path

    candidates = []
    for (kind, name), paths in reached.items():
        support = [r for r in failed if r in paths]
        if len(support) < 2:
            continue
        hits = [r for r in controls if r in paths]
        unknown = [r for r in controls if r not in paths
                   and (not runs_ok or r not in attempts or attempts[r]["gaps"])]
        candidate = dict(kind=kind, name=name, failures=support, controls=hits,
                         unknown_controls=unknown, paths=paths,
                         evidence_needed=discriminate(kind, name, hits, unknown or not controls))
        if kind == "output":
            candidate["producer"] = ledger[name]["loc"]
        candidates.append(candidate)

    def rank(item):
        hits = len(item["controls"])
        return (hits + len(item["unknown_controls"]), hits, -len(item["failures"]),
                sum(map(len, item["paths"].values())),
                item["kind"], item["name"])

    candidates.sort(key=rank)
    status = "shared inputs" if candidates else "none recorded"
    return dict(status="partial" if gaps else status,
                interpretation="Overlap alone establishes neither independence nor cause.",
                gaps=sorted(gaps), failed=failed, controls=controls, attempts=attempts,
                visited_edges=visited, edge_limit=limit, candidates=candidates)


def propositions(server, vault, note, causes):
    """Classify explicit fields only, accepting each cited source as a whole."""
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
    if lines[0].rstrip("\r") != "# Propositions":
        raise ValueError("unexpected source")
    rows = []
    for number, line in enumerate(lines[1:], 2):
        if not line.strip():
            continue
        row = json.loads(line, object_pairs_hook=check.unique_object)
        if (not isinstance(row, dict) or "claim" not in row
                or not all(map(check.label, row.values()))
                or row.keys() - {"claim", "prediction", "question"}):
            raise ValueError("invalid proposition")
        if "prediction" in row:
            if row["prediction"] not in causes:
                raise ValueError("unknown prediction")
            kind = "unresolved mixture" if "question" in row else "observable prediction"
        elif "question" in row:
            kind = "policy condition"
        else:
            raise ValueError("expected a prediction or authority question")
        rows.append(dict(row, kind=kind, loc=dict(loc, lines=[number, number])))
    if not rows:
        raise ValueError("empty source")
    return rows


def disagreement(server, targets, causes):
    rows = []
    complete = True
    for vault, note in sorted(set(map(tuple, targets))):
        try:
            rows.extend(propositions(server, vault, note, causes))
        except (check.why.CannotInspect, ValueError, RecursionError):
            complete = False
    status = "open" if any("question" in row for row in rows) else "predictions only"
    return dict(status=status if complete else "incomplete", propositions=rows,
                gaps=[] if complete else ["incomplete proposition sources"],
                interpretation="A replay compares predictions only. It cannot authorize a "
                "change or decide who may adopt it. Keep authority questions open.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    for flag in ("--runs", "--reports"):
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"), action="append",
                            default=[], required=flag == "--runs")
    parser.add_argument("--failed", action="append", required=True)
    parser.add_argument("--control", action="append", default=[])
    parser.add_argument("--limit", type=int, default=MAX_EDGES)
    parser.add_argument("--budget", type=int,
                        help="propose a replay within this cost from JSON on stdin")
    parser.add_argument("--propositions", nargs=2, metavar=("VAULT", "NOTE"), action="append",
                        help="with --budget, separate predictions from authority questions")
    args = parser.parse_args()
    if args.propositions and args.budget is None:
        parser.error("--propositions requires --budget")
    if set(args.failed).intersection(args.control) or not 1 <= args.limit <= MAX_EDGES:
        parser.error(f"choose disjoint cohorts and a limit from 1 to {MAX_EDGES}")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        if args.budget is not None:
            data = sys.stdin.buffer.read(protocol.MAX_BYTES + 1)
            if len(data) > protocol.MAX_BYTES or args.budget < 0:
                parser.error("choose a nonnegative budget and at most 64 KiB of JSON")
            spec = json.loads(data, object_pairs_hook=check.unique_object)
        with check.why.connect(args.binary, args.root, caller) as server:
            runs, runs_ok = check.collect(server, args.runs, True)
            reports, reports_ok = check.collect(server, args.reports, False)
            result = discover(runs, reports, args.failed, args.control, args.limit,
                              runs_ok, reports_ok)
            if args.budget is not None:
                result = protocol.propose(result, spec, args.budget)
            if args.propositions:
                result["disagreement"] = disagreement(server, args.propositions, spec["causes"])
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(result["status"] in ("partial", "incomplete", "unresolved")
               or result.get("disagreement", {}).get("status") == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
