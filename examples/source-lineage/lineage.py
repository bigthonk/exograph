"""Trace the visible citations of a single observation through read and links."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

import receipts

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "why"))
import why  # noqa: E402

MAX_DEPTH = 8
MAX_VISITS = 128
MAX_PAGES = 4
LIMITS = ("Visible records cannot establish truth, independence or what a writer used. "
          "Note citations show current versions. Served records never count as citations.")


class Replay:
    """Only the public fixture. A missing call is unavailable, never a live fallback."""

    def __init__(self, garden=False):
        fixture = HERE / ("garden.jsonl" if garden else "lift.jsonl")
        self.rows = [json.loads(line) for line in fixture.read_text().splitlines()]

    def call(self, tool, args):
        for name, request, body in self.rows:
            if (name, request) == (tool, args):
                return True, body, 0
        return False, {}, 0


def key(value):
    return json.dumps(value, sort_keys=True)


def read(server, target):
    query = {k: target[k] for k in ("vault", "note")}
    if target["note"].startswith("sources/"):
        # Contract 3.2 can cut text, never the location. No observations in this layer.
        ok, body, _ = server.call("read", dict(query, max_lines=1))
        if not ok or any(body["loc"].get(k) != v for k, v in target.items()):
            raise why.CannotInspect("source unavailable or changed")
        return None
    body = why.page(server, "read", dict(query, verbosity="detailed", max_lines=2000))
    loc = body["loc"]
    if any(loc[k] != target[k] for k in target if k in ("vault", "note", "checksum")):
        raise why.CannotInspect("changed target")
    if body["truncated"]:
        raise why.CannotInspect("read limit")
    matches = [obs for obs in body["lines"]
               if "line_id" not in target or obs["loc"]["line_id"] == target["line_id"]]
    if len(matches) != 1:
        raise why.CannotInspect("missing or ambiguous observation")
    obs = matches[0]
    if any(obs["loc"][k] != v for k, v in {**loc, **target}.items()):
        raise why.CannotInspect("changed observation")
    return obs


def edges(server, loc, kinds, incoming=False):
    args = {k: loc[k] for k in ("vault", "note", "line_id") if k in loc}
    args.update(direction="in" if incoming else "out", depth=1, kind=kinds, limit=50)
    found = {}
    for _ in range(MAX_PAGES):
        try:
            page = why.page(server, "links", args)
        except why.CannotInspect:
            return list(found.values()), "unavailable or cut page"
        for edge in page["edges"]:
            if (edge["to" if incoming else "from"] != loc
                    or edge["depth"] != 1 or edge["kind"] not in kinds):
                return list(found.values()), "changed links"
            found[key(edge)] = edge
        if not page["more"]:
            return list(found.values()), None
        args["cursor"] = page["cursor"]
    return list(found.values()), "links page limit"


def citations(obs, links):
    """Reconcile explicit declarations with visible edges. Never guess a missing end."""
    refs = [("src", source) for source in obs["sources"]]
    refs += [("endorses", p) for p in obs["pointers"] if p["type"] == "endorses"]
    expected = {(kind, ref["target"], ref.get("line_id")) for kind, ref in refs
                if ref["resolved"]}
    problems = []
    if any(not ref["resolved"] for _, ref in refs):
        problems.append("unresolved citation")
    targets = {}
    anchors = {a["anchor"] for a in obs["anchors"]}
    seen = set()
    for edge in links:
        loc = edge["to"]
        if edge["kind"] == "anchor":
            drift = edge["drift"]
            seen.add(drift["anchor"])
            if drift["anchor"] not in anchors or drift["drift"] == "unresolved" or "commit" not in loc:
                problems.append("unresolved anchor")
            else:
                targets[key(loc)] = ("anchor", loc)
        elif edge["kind"] == "relation" and edge["name"] in ("src", "endorses"):
            name = edge["name"]
            if loc["vault"] != obs["loc"]["vault"]:
                raise why.CannotInspect("invalid relation")
            targets[key(loc)] = (name, loc)
    # A relation doesn't carry the title. Aliases can also cause a shortfall.
    for kind in ("src", "endorses"):
        ids = sorted(ref_id or "" for name, _, ref_id in expected if name == kind)
        actual = sorted(loc.get("line_id", "") for name, loc in targets.values() if name == kind)
        if actual != ids:
            problems.append("citation targets disagree")
    if seen != anchors:
        problems.append("anchor targets disagree")
    return [targets[k] for k in sorted(targets)], sorted(set(problems))


def expand(server, obs, served):
    links, citation_gap = edges(server, obs["loc"], ["relation", "anchor"])
    evidence, served_gap = edges(server, obs["loc"], ["evidence"])
    children, problems = citations(obs, links)
    if citation_gap:
        problems.append("citations " + citation_gap)
    if not children and not problems:
        problems.append("no explicit origin")
    if served_gap:
        problems.append("served " + served_gap)
    for edge in evidence:
        item = {"from": obs["loc"], "actor": obs["author"]["actor"], "to": edge["to"]}
        served[key(item)] = item
    return obs, children, problems


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


def current(obs, as_of):
    """Require both the write stamp and the start. A later correction can be backdated."""
    try:
        valid = obs.get("valid", {})
        return (day(obs.get("written")) <= as_of and day(valid.get("from")) <= as_of
                and ("to" not in valid or as_of < day(valid["to"])))
    except ValueError:
        raise why.CannotInspect("uncertain observation date") from None


def withdrawal(server, obs, target, as_of):
    """Only an explicit, stated withdrawal of this one whole document qualifies."""
    if obs["category"] != "withdrawal" or not current(obs, as_of):
        return None
    refs = obs["sources"]
    if (obs["provenance"] != "stated" or len(refs) != 1
            or not refs[0]["resolved"] or "at" in refs[0]):
        raise why.CannotInspect("uncertain withdrawal")
    outgoing, issue = edges(server, obs["loc"], ["relation", "anchor"])
    children, errors = citations(obs, outgoing)
    if issue or errors or children != [("src", target)]:
        raise why.CannotInspect("withdrawal target unconfirmed")
    return dict(loc=obs["loc"], written=obs["written"], valid=obs["valid"])


def assess(server, groups, as_of):
    """Check incoming citations once per primary document, across all its copies."""
    checked = {}
    for group in groups:
        problems, withdrawals = [], []
        group.update(status="unknown", problems=problems, withdrawals=withdrawals)
        source = group["source"]
        if "note" not in source or len(group["versions"]) != 1:
            problems.append("withdrawal check requires a single source document version")
            continue
        target = dict(source, checksum=group["versions"][0])
        links, problem = edges(server, target, ["relation"], incoming=True)
        if problem:
            problems.append("incoming citations " + problem)
        expected = {key(path[-2]["loc"]) for path in group["paths"]}
        for edge in sorted(links, key=key):
            if edge["name"] != "src":
                continue
            loc = edge["from"]
            if loc["vault"] != source["vault"] or "line_id" not in loc:
                problems.append("invalid incoming citation")
                continue
            identity = key(loc)
            expected.discard(identity)
            if identity not in checked:
                if len(checked) >= MAX_VISITS:
                    problems.append("withdrawal check limit")
                    break
                try:
                    checked[identity] = read(server, loc)
                except why.CannotInspect:
                    checked[identity] = None
            obs = checked[identity]
            if not obs:
                problems.append("citing observation unavailable or changed")
                continue
            try:
                event = withdrawal(server, obs, target, as_of)
                if event:
                    withdrawals.append(event)
            except why.CannotInspect as error:
                problems.append(str(error) + " at " + place(loc))
        if expected:
            problems.append("incoming citations disagree")
        if withdrawals:
            group["status"] = "withdrawn"
        elif not problems and any(all(h["provenance"] == "stated" for h in path[:-1])
                                  for path in group["paths"]):
            group["status"] = "supported"


def walk(server, vault, note, line_id, as_of=None, *, markers=None):
    """Return the walk and the starting location confirmed by read, if available."""
    start = dict(vault=vault, note=note, line_id=line_id)
    confirmed = None
    groups, served, gaps = {}, {}, []
    cache, failures = {}, {}
    visits = 0

    def gap(reason, path):
        gaps.append(dict(reason=reason, path=path))

    def origin(target, path):
        fields = ("vault", "note") if "note" in target else ("repo", "path")
        source = {k: target[k] for k in fields if k in target}
        if "repo" in source and "path" not in source:
            source["commit"] = target["commit"]
        group = groups.setdefault(key(source), dict(source=source, versions=[], paths=[]))
        version = target.get("checksum", target.get("commit"))
        if version not in group["versions"]:
            group["versions"].append(version)
        group["paths"].append(path)

    def visit(target, via, path):
        nonlocal visits, confirmed
        visits += 1
        hop = dict(via=via, loc=target)
        path = path + [hop]
        if len(path) > MAX_DEPTH + 1:
            gap("depth limit", path)
            return
        if via == "anchor":
            return origin(target, path)
        identity = key(target)
        if identity in failures:
            return gap(failures[identity], path)
        if identity not in cache:
            try:
                obs = read(server, target)
                if obs is None and via != "src":
                    raise why.CannotInspect("expected an observation")
                if as_of and obs and not current(obs, as_of):
                    raise why.CannotInspect("observation outside as-of date")
                if via == "claim":
                    confirmed = obs["loc"]
                cache[identity] = expand(server, obs, served) if obs else None
            except why.CannotInspect as error:
                failures[identity] = str(error)
                return gap(str(error), path)
        if cache[identity] is None:
            return origin(target, path)
        obs, children, problems = cache[identity]
        hop.update(loc=obs["loc"], actor=obs["author"]["actor"])
        if markers is not None:
            markers[key(obs["loc"])] = receipts.markers_for(obs["sources"], children)
        if as_of:
            hop.update(provenance=obs["provenance"], written=obs["written"])
            if obs["provenance"] != "stated":
                gap("uncertain provenance", path)
        if any(prev["loc"] == obs["loc"] for prev in path[:-1]):
            return gap("cycle", path)
        for problem in problems:
            gap(problem, path)
        for name, child in children:
            if visits >= MAX_VISITS:
                gap("visit limit", path)
                break
            visit(child, name, path)

    visit(start, "claim", [])
    origins = [groups[k] for k in sorted(groups)]
    report = dict(complete=not gaps, claim=start, origin_count=len(groups),
                  origins=origins, gaps=gaps, served=[served[k] for k in sorted(served)],
                  limits=LIMITS)
    if as_of:
        report["limits"] += (" Support checks only visible, dated [withdrawal] citations. "
                             "This is not a historical snapshot.")
        assess(server, origins, as_of)
        complete = not gaps and not any(g["problems"] for g in origins)
        count = sum(g["status"] == "supported" for g in origins)
        report.update(as_of=as_of, complete=complete,
                      supported_origin_count=count if complete else None)
    return report, confirmed


def trace(server, vault, note, line_id, as_of=None, *, reports=(), runs=()):
    markers = {} if reports else None
    report, _ = walk(server, vault, note, line_id, as_of, markers=markers)
    if reports:
        view = receipts.inspect(server, report["origins"], markers, reports, runs)
        report["receipts"] = view
        report["limits"] += (" Execution counts trust runner IDs and explicit report links."
                             " They cannot authenticate jobs, detect unrecorded copies"
                             " or decide which result to adopt.")
        report["complete"] &= view["inputs_complete"] and not view["unknown"]
    return report


def place(loc):
    if "note" in loc:
        name = key(loc["vault"]) + "/" + key(loc["note"])
        if "line_id" in loc:
            name += "#^" + loc["line_id"]
        return name
    return key(loc)


def describe(path):
    def step(hop):
        actor = " by " + key(hop["actor"]) if "actor" in hop else ""
        tag = " #" + (hop["provenance"] or "untagged") if "provenance" in hop else ""
        location = place(hop["loc"])
        if "report" in hop or hop["via"] == "run":
            location += ":" + str(hop["loc"]["lines"][0])
        if "report" in hop:
            location += " " + key(hop["report"])
        return hop["via"] + " " + location + actor + tag
    return " -> ".join(map(step, path))


def render(report):
    state = "complete" if report["complete"] else "incomplete"
    rows = [f'Visible cited origins ({state})  {report["origin_count"]}']
    if "receipts" in report:
        view = report["receipts"]
        rows.append(f'All cited source documents {view["document_count"]}  '
                    f'Visible executions (minimum) {view["execution_count"]}')
        if not view["inputs_complete"]:
            rows.append("Incomplete receipt inputs or no matching report citations.")
        for item in view["executions"]:
            rows.append(f'  {key(item["claim"])} {key(item["run"])} {key(item["result"])}'
                        f'  reports {key(item["reports"])}')
            if item["disagreements"]:
                rows.append("    Reports disagree with receipt  " + key(item["disagreements"]))
            rows.append("    " + describe(item["path"]))
        for item in view["comparisons"]:
            outcomes = {result: sorted(runs) for result, runs in item["outcomes"].items()}
            rows.append(f'  {key(item["claim"])} {key(item["test"])} {item["status"]}  {key(outcomes)}')
        for item in view["unknown"]:
            rows.append(f'  Unknown ({item["reason"]})  ' + describe(item["path"]))
    if "as_of" in report:
        supported = report["supported_origin_count"]
        total = "unknown" if supported is None else str(supported)
        rows.append(f'As of {report["as_of"]}  supported {total}')
    for group in report["origins"]:
        count = len(group["paths"])
        status = "  " + group["status"] if "status" in group else ""
        rows.append(f'{place(group["source"])}  ({count} {"path" if count == 1 else "paths"}){status}')
        if "status" in group:
            for event in group["withdrawals"]:
                rows.append(f'  Withdrawal {place(event["loc"])} written {event["written"]}')
            rows.extend("  Incomplete (" + issue + ")" for issue in group["problems"])
        rows.extend("  " + version for version in group["versions"])
        if "shortest_path" in group:
            rows.append("  Shortest  " + describe(group["shortest_path"]))
        else:
            rows.extend("  " + describe(path) for path in group["paths"])
    for gap in report["gaps"]:
        rows.append("Incomplete (" + gap["reason"] + ")  " + describe(gap["path"]))
    rows.append("Served to writers (visible records only)")
    for item in report["served"]:
        target = item["to"]
        version = target.get("checksum", "")
        rows.append(f'  {key(item["actor"])} at {place(item["from"])} <- {place(target)} {version}'.rstrip())
    if not report["served"]:
        rows.append("  No visible records shown.")
    return "\n".join(rows + [report["limits"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--root")
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--garden", action="store_true")
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor")
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True)
    parser.add_argument("--line-id", required=True)
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--as-of", type=day, metavar="YYYY-MM-DD",
                      help="check dated citations for visible withdrawals")
    view.add_argument("--reports", nargs=2, metavar=("VAULT", "NOTE"), action="append",
                      help="trace cited reports to executions (repeatable, requires --runs)")
    parser.add_argument("--runs", nargs=2, metavar=("VAULT", "NOTE"), action="append",
                        help="trusted execution receipts (repeatable, requires --reports)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{12}", args.line_id):
        parser.error("--line-id requires 12 lowercase hexadecimal digits")
    if bool(args.reports) != bool(args.runs):
        parser.error("supply both --reports and --runs")
    target = (args.vault, args.note, args.line_id, args.as_of)
    try:
        if args.replay or args.garden:
            if args.actor or args.parents:
                parser.error("replay has a fixed public view")
            report = trace(Replay(args.garden), *target, reports=args.reports, runs=args.runs)
        else:
            if not args.actor:
                parser.error("--root requires --as")
            caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
            with why.connect(args.binary, args.root, caller) as server:
                report = trace(server, *target, reports=args.reports, runs=args.runs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True, indent=2) if args.json else render(report))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
