"""Find current decisions linked to files before editing, using local Git and development memory."""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/dev-memory"))
from memory import REVIEWS, Session, Stop, category, claim, later, load, over, parted, shown

MAX_PATHS, MAX_RENAMES, MAX_LINES = 32, 8, 256
MAX_BYTES = 65536


def git(*args):
    # Only names and object IDs. In particular, never ask for a patch or fetch missing objects.
    try:
        return subprocess.check_output(
            ["git", "--literal-pathspecs", *args], env=dict(os.environ, GIT_ALLOW_PROTOCOL=""),
            stderr=subprocess.DEVNULL, timeout=30,
        ).decode()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise Stop("Could not read local Git metadata. Check the checkout, revision and UTF-8 paths.") from None


def proposal(args):
    if git("rev-parse", "--show-prefix", "--is-inside-work-tree") != "\ntrue\n":
        raise Stop("Run in the top directory of the proposed checkout.")
    base = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").strip()
    paths = args.path
    if args.diff:
        names = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", base, "--")
        paths = names.rstrip("\0").split("\0") if names else []
    paths = sorted(set(paths))
    if len(paths) > MAX_PATHS:
        raise Stop(f"Give at most {MAX_PATHS} distinct paths at once.")
    if any(set(p.split("/")) & {"", ".", ".."} for p in paths):
        raise Stop("Use exact repository-relative paths without . or .. components.")
    return base, paths


def former_names(path, base, gaps):
    """Git's rename guesses are leads. Stop at an addition, including a reused name."""
    try:
        history = git("log", "--follow", "--no-ext-diff", "--no-textconv", "--find-renames",
                      "--format=", "--name-status", "-z", "--diff-filter=AR", f"-{MAX_RENAMES + 1}",
                      base, "--", path)
    except Stop:
        gaps.add("Git rename history unavailable")
        return
    parts = iter(history.rstrip("\0").split("\0"))
    for i, status in enumerate(parts):
        if status in ("", "A"):
            return
        old, new = next(parts, None), next(parts, None)
        if not status.startswith("R") or not old or new != path or i == MAX_RENAMES:
            gaps.add("Incomplete rename chain")
            return
        yield old
        path = old


def key(loc):
    return loc["vault"], loc["note"], loc["lines"][0], loc["line_id"]


def citation(loc):
    return {k: loc[k] for k in ("vault", "note", "lines", "line_id")}


class Lookup:
    def __init__(self, memory, today):
        self.memory, self.today = memory, today
        self.gaps = set()
        self.lines, self.relations, self.matches, self.alternatives = {}, {}, {}, {}

    def line(self, loc):
        """Read just the cited line. Refuse to join different versions of a note."""
        if "line_id" not in loc or "lines" not in loc:
            self.gaps.add("Link without an observation location")
            return None
        k = key(loc)
        if k not in self.lines:
            if len(self.lines) >= MAX_LINES:
                self.gaps.add("Observation budget exhausted")
                return None
            self.lines[k] = None
            body = self.memory.found("read", vault=loc["vault"], note=loc["note"],
                                     lines=loc["lines"], verbosity="detailed")
            if body and not body.get("cut") and not body["truncated"]:
                for item in body.get("lines") or []:
                    if item["loc"] == loc:
                        self.lines[k] = dict(item, text=body["text"].rstrip("\n"))
        line = self.lines[k]
        if not line or line["loc"] != loc:
            self.gaps.add("Observation missing, shortened or changed during lookup")
            return None
        return line

    def current(self, start):
        """Follow dated replacements, keeping all live branches, with a cycle and work bound."""
        pending, visited, live = [start], set(), []
        while pending:
            loc = pending.pop()
            line = self.line(loc)
            if not line or key(loc) in visited:
                continue
            visited.add(key(loc))
            if later(line, self.today):
                continue
            pending.extend(line.get("superseded_by", []))
            if not over(line, self.today):
                live.append(line)
        if len(live) > 1:
            for line in live:
                k = key(line["loc"])
                self.alternatives.setdefault(k, {}).update(
                    (key(other["loc"]), other) for other in live if other != line
                )
        return live

    def edges(self, loc):
        note = loc["vault"], loc["note"]
        if note not in self.relations:
            edges, _ = self.memory.pages("links", "edges", vault=note[0], note=note[1],
                                         direction="both", kind=["relation"])
            self.relations[note] = edges
        for edge in self.relations[note]:
            src, dst = edge["from"], edge["to"]
            if src["vault"] != loc["vault"] or dst["vault"] != loc["vault"]:
                continue
            if any(end["note"] == loc["note"] and end["checksum"] != loc["checksum"]
                   for end in (src, dst)):
                self.gaps.add("Note changed during link lookup")
                continue
            if dst["note"] == loc["note"] and ("line_id" not in dst or dst["line_id"] == loc["line_id"]):
                yield "in", edge["name"], src
            if src == loc and "line_id" in dst:
                yield "out", edge["name"], dst

    def record(self, line, via):
        if line["provenance"] != "stated":
            return
        if category(line) not in ("decision", "rule"):
            if line["category"] == "supersedes" and category(line) is None:
                self.gaps.add("Replacement without a decision category")
            return
        loc = line["loc"]
        rank = (via["pin"]["drift"] != "none" or "renamed_from" in via,
                ("direct", "replacement", "indirect").index(via["kind"]), key(loc))
        if key(loc) not in self.matches or rank < self.matches[key(loc)][0]:
            self.matches[key(loc)] = rank, line, via

    def consider(self, edge, path):
        pin = edge["drift"]
        via = {"kind": "direct", "path": path, "pin": pin}
        if edge["to"]["path"] != path:
            via["renamed_from"] = edge["to"]["path"]
        if pin["drift"] == "unresolved":
            self.gaps.add("Unresolved code pin")
        start = edge["from"]
        for line in self.current(start):
            loc = line["loc"]
            route = via if loc == start else dict(via, kind="replacement", origin=citation(start))
            self.record(line, route)
            reviewed = loc["note"] == REVIEWS and line["category"] == "linked"
            found = False
            for direction, name, other in self.edges(loc):
                if name not in ("mentions", "src"):
                    continue
                if reviewed and direction == "out":
                    found = True
                for related in self.current(other):
                    indirect = dict(route, kind="indirect", through=citation(loc),
                                    direction=direction, relation=name)
                    if related["loc"] != other:
                        indirect["related_origin"] = citation(other)
                    self.record(related, indirect)
            if reviewed and not found:
                self.gaps.add("Reviewed link has no resolved target")

    def describe(self, line, via):
        loc = line["loc"]
        statement, reason = parted(claim(line["text"]))
        conflicts = [{"kind": "competing replacement", "loc": citation(other["loc"]),
                      "provenance": other["provenance"], "statement": claim(other["text"])}
                     for other in self.alternatives.get(key(loc), {}).values()]
        for direction, name, other in self.edges(loc):
            if direction == "in" and name == "contradicts":
                dispute = self.line(other)
                if dispute and not later(dispute, self.today) and not over(dispute, self.today):
                    conflicts.append({"kind": name, "loc": citation(other), "statement": claim(dispute["text"]),
                                      "provenance": dispute["provenance"]})
        if any(not s["resolved"] for s in line["sources"]):
            self.gaps.add("Unresolved source citation")
        return {"loc": citation(loc), "category": category(line), "provenance": line["provenance"],
                "statement": statement, "reason": reason,
                "sources": line["sources"], "via": via, "conflicts": conflicts,
                "inspect": [{"tool": "read", "arguments": {"vault": loc["vault"], "note": loc["note"],
                                                           "lines": loc["lines"], "verbosity": "detailed"}},
                            {"tool": "read", "arguments": {"anchor": via["pin"]["anchor"]}}]}

    def run(self, base, paths, limit):
        repo = self.memory.repo
        status = self.memory.must("status", repo=[repo], verbosity="detailed")
        project = next((r for r in status["repos"] if r["repo"] == repo), None)
        if not project or not project.get("indexed"):
            raise Stop("The configured project has no visible index.")
        if project["indexed"] != base:
            self.gaps.add("Drift compares against the indexed head, which differs from base")
        if (status.get("cut") or status["server"].get("config_error")
                or project.get("sync_error") or project.get("lag_seconds") != 0):
            self.gaps.add("Index status incomplete or behind")
        skipped = project.get("skipped", {})
        if any(status["vault"]["skipped"].values()) or any(skipped.get(k) for k in ("oversize", "not_utf8", "commits")):
            self.gaps.add("Index skipped some inputs")
        if git("rev-parse", "--is-shallow-repository").strip() == "true":
            self.gaps.add("Shallow Git history")
        missing = []
        for path in paths:
            pinned = False
            for name in [path, *former_names(path, base, self.gaps)]:
                edges, _ = self.memory.pages("links", "edges", repo=repo, path=name,
                                             direction="in", kind=["anchor"])
                for edge in edges:
                    if edge["to"].get("repo") == repo and edge["to"].get("path") == name:
                        pinned = True
                        self.consider(edge, path)
            if not pinned:
                missing.append(path)
        rows = sorted(self.matches.values())
        decisions = [self.describe(line, via) for _, line, via in rows[:limit]]
        return {"repo": repo, "base": base, "indexed": project["indexed"], "as_of": self.today,
                "paths": paths, "decisions": decisions, "omitted": len(rows) - len(decisions),
                "no_visible_pin": missing, "gaps": sorted(self.gaps)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="trusted development memory configuration")
    parser.add_argument("--repo", required=True, help="exact configured project ID")
    parser.add_argument("--base", required=True, help="local Git revision")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5, metavar="1..20")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--path", action="append", help="proposed repository-relative file (repeatable)")
    group.add_argument("--diff", action="store_true", help="tracked local changes since base")
    args = parser.parse_args()
    try:
        config = load(args.config)
        if config["project"] != args.repo:
            raise Stop("Repository does not match the configured project.")
        base, paths = proposal(args)
        with Session(config, [config["person"], config["agent"]]) as memory:
            result = Lookup(memory, datetime.date.today().isoformat()).run(base, paths, args.limit)
        while True:
            answer = json.dumps(result, separators=(",", ":"))
            if len(answer) + 1 <= MAX_BYTES:
                print(answer)
                return
            if not result["decisions"]:
                raise Stop("Brief metadata exceeds 64 KiB. Narrow the path list.")
            result["decisions"].pop()
            result["omitted"] += 1
    except (Stop, OSError) as why:
        sys.exit(shown(str(why)))


if __name__ == "__main__":
    main()
