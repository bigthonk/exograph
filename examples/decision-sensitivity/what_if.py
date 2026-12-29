"""Show which visible support paths a decision would lose without selected observations."""

import argparse
from itertools import combinations
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source-lineage"))
import lineage  # noqa: E402
from lineage import why  # noqa: E402

MAX_EXCLUSIONS = 8
MAX_COMBINATIONS = 4096


class InvalidSelection(ValueError):
    """An invalid scenario can be rejected before any server calls."""


class Reader:
    """Use one-shot calls so a hypothetical never starts a background indexer."""

    def __init__(self, args):
        self.command = [args.binary, "call", "--root", args.root, "--as", args.actor]
        for parent in args.parents:
            self.command.extend(["--for", parent])

    def call(self, tool, args):
        if tool not in ("status", "read", "links"):
            raise ValueError("read-only")
        reply = subprocess.run([*self.command, tool, json.dumps(args)], capture_output=True)
        if reply.returncode:
            return False, {}, 0
        return True, json.loads(reply.stdout), 0


def origin_count(paths):
    def origin(path):
        loc = path[-1]["loc"]
        if "note" in loc:
            return ("source", loc["vault"], loc["note"])
        if "path" in loc:
            return ("file", loc["repo"], loc["path"])
        return ("commit", loc["repo"], loc["commit"])

    return len({origin(path) for path in paths})


def empty_report(joint=False, discover=False):
    report = dict(hypothetical=True, result="unknown", decision=None, origins_before=None,
                  reviews=[], unknowns=[],
                  limits="Visible explicit paths only. Counts establish neither independence, "
                         "causation nor truth. Reviews are preserved from the original record.")
    if discover:
        report["limits"] += " Losing support does not reverse the decision."
        report.update(paths=None, search=None,
                      walk=dict(complete=False, visits=None, max_visits=lineage.MAX_VISITS,
                                max_depth=lineage.MAX_DEPTH))
        return report
    report.update(excluded=None, lost=None, remaining=None, origins_remaining=None)
    if joint:
        report.update(single_omissions=None, joint_loss=None)
    return report


class Graph:
    """Collect explicit paths and reviews once under the same reader."""

    def __init__(self, server, vault):
        self.server = server
        self.vault = vault
        self.versions = {}
        self.children = {}
        self.reviews = {}
        self.gaps = []
        self.paths = []
        self.visits = 0

    def gap(self, reason, at=None):
        self.gaps.append(dict(reason=reason, at=at))

    def read(self, loc):
        if loc["vault"] != self.vault:
            raise why.CannotInspect("outside scope")
        obs = lineage.read(self.server, loc)
        place = obs["loc"] if obs else loc
        version = place["checksum"]
        if self.versions.setdefault(place["note"], version) != version:
            raise why.CannotInspect("note changed")
        return obs

    def select(self, pair, role):
        try:
            obs = self.read(dict(vault=self.vault, note=pair[0], line_id=pair[1]))
            if obs is not None:
                return obs
        except why.CannotInspect:
            pass
        self.gap(role + " unavailable or ambiguous")
        return None

    def review(self, edge):
        if edge["name"] in ("contradicts", "supersedes"):
            review = {k: edge[k] for k in ("name", "from", "to")}
            self.reviews[lineage.key(review)] = review

    def expand(self, obs, decision):
        loc = obs["loc"]
        links, gap = lineage.edges(self.server, loc, ["relation", "anchor"])
        if gap:
            self.gap(gap, loc)
        for edge in links:
            if edge["kind"] == "relation":
                if edge["to"]["vault"] != self.vault:
                    self.gap("relation outside scope", loc)
                    return []
                self.review(edge)
        children, problems = lineage.citations(obs, links)
        for problem in problems:
            self.gap(problem, loc)
        # Detailed read lists only review pointers. Links omit titles, so compare
        # counts per kind and line ID after deduplicating by title and by path.
        pointers = {(p["type"], p["target"], p["line_id"]) for p in obs["pointers"]}
        targets = {(e["name"], e["to"]["note"], e["to"]["line_id"]) for e in links
                   if e.get("name") in ("endorses", "contradicts", "supersedes")}
        expected = sorted((kind, ident) for kind, _, ident in pointers)
        actual = sorted((kind, ident) for kind, _, ident in targets)
        if expected != actual or any(not p["resolved"] for p in obs["pointers"]):
            self.gap("unresolved or missing pointer", loc)

        # A stated reason points TO the decision. Other mentions carry no support.
        replacements = []
        try:
            for edge in why.edges(self.server, obs, incoming=True):
                other = edge["from"]
                if other["vault"] != self.vault:
                    raise why.CannotInspect("outside scope")
                self.review(edge)
                if edge["name"] == "supersedes":
                    replacements.append(other)
                if decision and edge["name"] == "mentions" and "line_id" in other:
                    # Check the line inside the walk so even discarded mentions
                    # cost a visit and a cited reason is read only once.
                    children.append(("mentions", other))
        except why.CannotInspect:
            self.gap("incoming relations incomplete", loc)
        if any(rep not in replacements for rep in obs.get("superseded_by", [])):
            self.gap("missing replacement edge", loc)
        return children

    def walk(self, obs, path):
        loc = obs["loc"]
        if any(hop["loc"] == loc for hop in path[:-1]):
            self.gap("cycle", loc)
            return
        key = lineage.key(loc)
        if key not in self.children:
            self.children[key] = self.expand(obs, len(path) == 1)
        cited = False
        gaps_before = len(self.gaps)
        for via, target in self.children[key]:
            if len(path) > lineage.MAX_DEPTH or self.visits >= lineage.MAX_VISITS:
                self.gap("walk limit", loc)
                break
            self.visits += 1
            try:
                child = None if via == "anchor" else self.read(target)
            except why.CannotInspect:
                self.gap("possible reason unavailable" if via == "mentions"
                         else "citation unavailable or changed", loc)
                continue
            if via == "mentions":
                if not (child and child["category"] == "reason"
                        and child["provenance"] == "stated"
                        and (child["sources"] or child["anchors"])):
                    continue
                via = "stated reason"
            cited = True
            branch = path + [dict(via=via, loc=child["loc"] if child else target)]
            if child:
                self.walk(child, branch)
            elif via == "anchor" or (via == "src" and target["note"].startswith("sources/")):
                self.paths.append(branch)
            else:
                self.gap("expected observation", loc)
        if not cited and len(self.gaps) == gaps_before:
            self.gap("no explicit origin", loc)


def split_paths(paths, removed):
    lost, remaining = [], []
    for path in paths:
        affected = any(hop["loc"] in removed for hop in path)
        (lost if affected else remaining).append(path)
    return lost, remaining


def validate(pair):
    if not re.fullmatch("[0-9a-f]{12}", pair[1]):
        raise InvalidSelection("expected a 12-digit lowercase hex line ID")


def collect(server, vault, decision, report):
    validate(decision)
    graph = Graph(server, vault)
    # status has no vault filter. Its skip counts cover all readable vaults.
    ok, status, _ = server.call("status", {})
    report["unknowns"] = graph.gaps
    if (not ok or why.was_cut(status) or status["server"].get("config_error")
            or vault not in status["server"]["vaults"]):
        graph.gap("scope unavailable")
        return graph
    if any(status["vault"]["skipped"].values()):
        graph.gap("index skipped inputs")
    start = graph.select(decision, "decision")
    if not start:
        return graph
    report["decision"] = start["loc"]
    graph.walk(start, [dict(via="decision", loc=start["loc"])])
    report["reviews"] = [graph.reviews[k] for k in sorted(graph.reviews)]
    report["origins_before"] = origin_count(graph.paths)
    return graph


def search(paths):
    """Find inclusion-minimal observation sets hitting every resolved path."""
    # One vault, with a consistent checksum per note. Keep copies on separate
    # routes even when they end at the same origin.
    routes = []
    locations = {}
    for path in paths:
        route = set()
        for hop in path[1:-1]:
            loc = hop["loc"]
            key = (loc["note"], loc["line_id"])
            locations[key] = loc
            route.add(key)
        routes.append(route)
    keys = sorted(locations)
    result = dict(candidates=[locations[k] for k in keys], minimal_sets=[], visited=0,
                  max_combinations=MAX_COMBINATIONS, max_size=MAX_EXCLUSIONS, complete=True)
    if any(not route for route in routes):
        return result  # A direct source or anchor survives every observation loss.

    # Visit in size order. Every proper subset was already tried, including
    # non-minimal cuts. Only a subset leaving a path has a witness.
    survivors = {(): 0}
    for size in range(1, min(len(keys), MAX_EXCLUSIONS) + 1):
        for group in combinations(range(len(keys)), size):
            if result["visited"] >= MAX_COMBINATIONS:
                result["complete"] = False
                return result
            result["visited"] += 1
            removed = {keys[i] for i in group}
            witness = next((i for i, route in enumerate(routes) if route.isdisjoint(removed)), None)
            if witness is not None:
                survivors[group] = witness
            elif all(part in survivors for part in combinations(group, size - 1)):
                # A path surviving a subset also survives all its subsets.
                witnesses = [dict(excluded=list(part), path=survivors[part])
                             for n in range(size) for part in combinations(group, n)]
                result["minimal_sets"].append(dict(excluded=list(group), witnesses=witnesses))
    result["complete"] = len(keys) <= MAX_EXCLUSIONS
    return result


def discover(server, vault, decision):
    report = empty_report(discover=True)
    graph = collect(server, vault, decision, report)
    report["walk"].update(complete=not graph.gaps, visits=graph.visits)
    if report["decision"]:
        report["paths"] = graph.paths
    if graph.gaps:
        return report
    result = search(graph.paths)
    report["search"] = result
    if not result["complete"]:
        graph.gap("combination limit" if result["visited"] == MAX_COMBINATIONS
                  else "exclusion size limit")
    else:
        report["result"] = "minimal sets found" if result["minimal_sets"] else "no observation cut"
    return report


def compare(server, vault, decision, exclude, *others):
    if len(others) >= MAX_EXCLUSIONS:
        raise InvalidSelection(f"choose at most {MAX_EXCLUSIONS} observations")
    pairs = sorted(tuple(pair) for pair in (exclude, *others))
    for pair in pairs:
        validate(pair)
    if tuple(decision) in pairs:
        raise InvalidSelection("choose a different observation to exclude")
    if len(set(pairs)) != len(pairs):
        raise InvalidSelection("choose each observation only once")

    report = empty_report(bool(others))
    graph = collect(server, vault, decision, report)
    if not report["decision"]:
        return report
    removed = []
    for pair in pairs:
        obs = graph.select(pair, "observation")
        if not obs:
            return report
        removed.append(obs["loc"])
    report["excluded"] = removed if others else removed[0]
    lost, remaining = split_paths(graph.paths, removed)
    report.update(lost=lost, remaining=remaining, origins_remaining=origin_count(remaining))
    if others:
        # Compare every omission against the same original walk, even for shared paths.
        singles = []
        for loc in removed:
            _, survivors = split_paths(graph.paths, [loc])
            singles.append(dict(excluded=loc, paths_remaining=len(survivors),
                                origins_remaining=origin_count(survivors)))
        report["single_omissions"] = singles
        if not graph.gaps:
            report["joint_loss"] = not remaining and all(s["paths_remaining"] for s in singles)
    if not graph.gaps:
        report["result"] = ("unchanged" if not lost else
                            "support remains" if remaining else "no remaining paths")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--decision", required=True, nargs=2, metavar=("NOTE", "LINE_ID"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--exclude", nargs=2, metavar=("NOTE", "LINE_ID"), action="append",
                      help=f"repeat for up to {MAX_EXCLUSIONS} distinct observations")
    mode.add_argument("--discover", action="store_true",
                      help="find minimal sets of observations whose loss removes all visible paths")
    args = parser.parse_args()
    try:
        if args.discover:
            report = discover(Reader(args), args.vault, args.decision)
        else:
            report = compare(Reader(args), args.vault, args.decision, *args.exclude)
    except InvalidSelection as error:
        parser.error(str(error))
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
        report = empty_report(len(args.exclude or []) > 1, args.discover)
        report["unknowns"].append(dict(reason="server or response unavailable", at=None))
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(report["result"] == "unknown")


if __name__ == "__main__":
    sys.exit(main())
