"""Trace the visible citations of a single observation through read and links."""

import argparse
import json
from pathlib import Path
import re
import sys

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

    def __init__(self):
        self.rows = [json.loads(line) for line in (HERE / "lift.jsonl").read_text().splitlines()]

    def call(self, tool, args):
        for name, request, body in self.rows:
            if (name, request) == (tool, args):
                return True, body, 0
        return False, {}, 0


def key(value):
    return json.dumps(value, sort_keys=True)


def read(server, target):
    query = {k: target[k] for k in ("vault", "note")}
    body = why.page(server, "read", dict(query, verbosity="detailed", max_lines=2000))
    loc = body["loc"]
    if any(loc[k] != target[k] for k in target if k in ("vault", "note", "checksum")):
        raise why.CannotInspect("changed target")
    if target["note"].startswith("sources/"):
        # No observation metadata in this layer. Only the location is needed.
        return None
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


def edges(server, obs):
    args = {k: obs["loc"][k] for k in ("vault", "note", "line_id")}
    args.update(direction="out", depth=1, kind=["relation", "anchor", "evidence"], limit=50)
    found = {}
    for _ in range(MAX_PAGES):
        page = why.page(server, "links", args)
        for edge in page["edges"]:
            if edge["from"] != obs["loc"] or edge["depth"] != 1:
                raise why.CannotInspect("changed links")
            found[key(edge)] = edge
        if not page["more"]:
            return [found[k] for k in sorted(found)]
        args["cursor"] = page["cursor"]
    raise why.CannotInspect("links page limit")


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
            if drift["drift"] == "unresolved" or "commit" not in loc:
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
            targets = {k: v for k, v in targets.items() if v[0] != kind}
    if seen != anchors:
        raise why.CannotInspect("anchor targets disagree")
    if not targets and not problems:
        problems.append("no explicit origin")
    return [targets[k] for k in sorted(targets)], sorted(set(problems))


def trace(server, vault, note, line_id):
    start = dict(vault=vault, note=note, line_id=line_id)
    groups, served, gaps = {}, {}, []
    cache = {}
    visits = 0

    def gap(reason, path):
        gaps.append(dict(reason=reason, path=path))

    def origin(target, path):
        fields = ("vault", "note") if "note" in target else ("repo", "path")
        source = {k: target[k] for k in fields if k in target}
        group = groups.setdefault(key(source), dict(source=source, versions=[], paths=[]))
        version = target.get("checksum", target.get("commit"))
        if version not in group["versions"]:
            group["versions"].append(version)
        group["paths"].append(path)

    def visit(target, via, path):
        nonlocal visits
        visits += 1
        hop = dict(via=via, loc=target)
        path = path + [hop]
        if len(path) > MAX_DEPTH + 1:
            gap("depth limit", path)
            return
        if via == "anchor":
            return origin(target, path)
        try:
            identity = key(target)
            if identity not in cache:
                obs = read(server, target)
                if obs is None and via != "src":
                    raise why.CannotInspect("expected an observation")
                cache[identity] = (obs, edges(server, obs) if obs else [])
            obs, links = cache[identity]
            if obs is None:
                return origin(target, path)
            hop.update(loc=obs["loc"], actor=obs["author"]["actor"])
            if any(prev["loc"] == obs["loc"] for prev in path[:-1]):
                return gap("cycle", path)
            children, problems = citations(obs, links)
        except why.CannotInspect as error:
            return gap(str(error), path)
        for edge in links:
            if edge["kind"] == "evidence":
                item = {"from": obs["loc"], "to": edge["to"]}
                served[key(item)] = item
        for problem in problems:
            gap(problem, path)
        for name, child in children:
            if visits >= MAX_VISITS:
                gap("visit limit", path)
                break
            visit(child, name, path)

    visit(start, "claim", [])
    return dict(complete=not gaps, claim=start, origin_count=len(groups),
                origins=[groups[k] for k in sorted(groups)], gaps=gaps,
                served=[served[k] for k in sorted(served)], limits=LIMITS)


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
        return hop["via"] + " " + place(hop["loc"]) + actor
    return " -> ".join(map(step, path))


def render(report):
    state = "complete" if report["complete"] else "incomplete"
    rows = [f'Visible cited origins ({state})  {report["origin_count"]}']
    for group in report["origins"]:
        count = len(group["paths"])
        rows.append(f'{place(group["source"])}  ({count} {"path" if count == 1 else "paths"})')
        rows.extend("  " + version for version in group["versions"])
        rows.extend("  " + describe(path) for path in group["paths"])
    for gap in report["gaps"]:
        rows.append("Incomplete (" + gap["reason"] + ")  " + describe(gap["path"]))
    rows.append("Served to writers (visible records only)")
    for item in report["served"]:
        target = item["to"]
        version = target.get("checksum", "")
        rows.append(f'  {place(item["from"])} received {place(target)} {version}'.rstrip())
    if not report["served"]:
        rows.append("  None returned.")
    return "\n".join(rows + [report["limits"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--root")
    mode.add_argument("--replay", action="store_true")
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor")
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True)
    parser.add_argument("--line-id", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{12}", args.line_id):
        parser.error("--line-id requires 12 lowercase hexadecimal digits")
    target = (args.vault, args.note, args.line_id)
    try:
        if args.replay:
            if args.actor or args.parents:
                parser.error("replay has a fixed public view")
            report = trace(Replay(), *target)
        else:
            if not args.actor:
                parser.error("--root requires --as")
            caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
            with why.connect(args.binary, args.root, caller) as server:
                report = trace(server, *target)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True, indent=2) if args.json else render(report))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
