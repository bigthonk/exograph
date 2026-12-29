"""Find decisions for proposed files or recheck them against a local Git diff."""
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
            ["git", "--literal-pathspecs", "--no-optional-locks", "--no-replace-objects", *args],
            env=dict(os.environ, GIT_ALLOW_PROTOCOL=""),
            stderr=subprocess.DEVNULL, timeout=30,
        ).decode()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise Stop("Could not read local Git metadata. Check the checkout, revision and UTF-8 paths.") from None


def check_paths(paths):
    if len(paths) > MAX_PATHS:
        raise Stop(f"Give at most {MAX_PATHS} distinct paths at once.")
    if any(not isinstance(p, str) or "\0" in p or set(p.split("/")) & {"", ".", ".."} for p in paths):
        raise Stop("Use exact repository-relative paths without . or .. components.")


def resolve(revision):
    return git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()


def proposal(args):
    if git("rev-parse", "--show-prefix", "--is-inside-work-tree") != "\ntrue\n":
        raise Stop("Run in the top directory of the proposed checkout.")
    base = resolve(args.base)
    paths = args.path
    if args.diff:
        names = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z", base, "--")
        paths = names.rstrip("\0").split("\0") if names else []
    paths = sorted(set(paths))
    check_paths(paths)
    return base, paths


def integration_check(base, revision, paths):
    """Keep the topic diff anchored at base. Only retain upstream changes touching this work."""
    head = resolve(revision)
    git_dir = Path(git("rev-parse", "--absolute-git-dir").removesuffix("\n"))
    pending = ("MERGE_HEAD", "SQUASH_MSG", "CHERRY_PICK_HEAD", "REVERT_HEAD",
               "rebase-apply", "rebase-merge", "sequencer")
    if any((git_dir / name).exists() for name in pending) or git("ls-files", "--unmerged", "-z"):
        raise Stop("Finish the Git operation in progress before checking the topic.")
    try:
        ancestors = git("merge-base", "--all", "HEAD", head).splitlines()
    except Stop:
        raise Stop("Could not establish a common ancestor of HEAD and integration.") from None
    if git("rev-parse", "--is-shallow-repository").strip() != "false" or ancestors != [base]:
        raise Stop("Need full history with the original base as the sole merge base of HEAD and integration.")
    names = git("diff", "--no-ext-diff", "--no-textconv", "--find-renames", "--name-status", "-z",
                base, head, "--")
    parts = iter(names.rstrip("\0").split("\0") if names else [])
    changes = {}
    for status in parts:
        path = next(parts, None)
        if not path or (status not in ("A", "D", "M", "T") and not status.startswith("R")):
            raise Stop("Incomplete upstream Git metadata.")
        if status.startswith("R"):
            target = next(parts, None)
            if not target:
                raise Stop("Incomplete upstream rename.")
            if path in paths:
                changes[path] = {"path": path, "status": "R", "renamed_to": target}
            if target in paths:
                changes[target] = {"path": target, "status": "R", "renamed_from": path}
        elif path in paths:
            changes[path] = {"path": path, "status": status}
    return {"base": head, "upstream_changes": [changes[p] for p in sorted(changes)]}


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
    def __init__(self, memory, today, integration=None):
        self.memory, self.today = memory, today
        self.gaps = set()
        self.lines, self.relations, self.matches, self.alternatives = {}, {}, {}, {}
        self.integration = integration
        self.applies = {}
        self.base_names = {}
        self.upstream = {}
        if integration:
            for change in integration["upstream_changes"]:
                self.upstream[change["path"]] = change
                if change["status"] == "D":
                    self.gaps.add("Upstream deletion or undetected rename")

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
            if src == loc:
                yield "out", edge["name"], dst

    def record(self, line, via):
        if line["provenance"] != "stated":
            return
        if category(line) not in ("decision", "rule"):
            if line["category"] == "supersedes" and category(line) is None:
                self.gaps.add("Replacement without a decision category")
            return
        loc = line["loc"]
        if self.integration:
            # Keep all paths, even when another pin wins the single best route.
            path = via["path"]
            name = via.get("renamed_from", via.get("renamed_to", path))
            matches = self.applies.setdefault(key(loc), {})
            matches[path] = matches.get(path, False) or name in self.base_names[path]
        rank = (via["pin"]["drift"] != "none" or "renamed_from" in via or "renamed_to" in via,
                ("direct", "replacement", "indirect").index(via["kind"]), key(loc))
        if key(loc) not in self.matches or rank < self.matches[key(loc)][0]:
            self.matches[key(loc)] = rank, line, via

    def consider(self, edge, path):
        pin = edge["drift"]
        via = {"kind": "direct", "path": path, "pin": pin}
        name = edge["to"]["path"]
        if name != path:
            forward = "renamed_to" in self.upstream.get(path, {}) and name not in self.base_names[path]
            via["renamed_to" if forward else "renamed_from"] = name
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
                if name not in ("mentions", "src") or "line_id" not in other:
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
        versions = []
        for direction, name, other in self.edges(loc):
            if direction == "out" and name == "src":
                versions.append(other)
            if direction == "in" and name == "contradicts":
                dispute = self.line(other)
                if dispute and not later(dispute, self.today) and not over(dispute, self.today):
                    conflicts.append({"kind": name, "loc": citation(other), "statement": claim(dispute["text"]),
                                      "provenance": dispute["provenance"]})
        if any(not s["resolved"] for s in line["sources"]) or (line["sources"] and not versions):
            self.gaps.add("Unresolved source citation")
        return {"loc": citation(loc), "category": category(line), "provenance": line["provenance"],
                "statement": statement, "reason": reason,
                "sources": line["sources"], "source_versions": versions, "via": via, "conflicts": conflicts,
                "inspect": [{"tool": "read", "arguments": {"vault": loc["vault"], "note": loc["note"],
                                                           "lines": loc["lines"], "verbosity": "detailed"}},
                            {"tool": "read", "arguments": {"anchor": via["pin"]["anchor"]}}]}

    def indexed_head(self):
        repo = self.memory.repo
        status = self.memory.must("status", repo=[repo], verbosity="detailed")
        project = next((r for r in status["repos"] if r["repo"] == repo), None)
        if not project or not project.get("indexed"):
            raise Stop("The configured project has no visible index.")
        if self.integration and project["indexed"] != self.integration["base"]:
            raise Stop("The current reader needs a visible index at the integration base.")
        if (status.get("cut") or status["server"].get("config_error")
                or project.get("sync_error") or project.get("lag_seconds") != 0):
            self.gaps.add("Index status incomplete or behind")
        skipped = project.get("skipped", {})
        if any(status["vault"]["skipped"].values()) or any(skipped.get(k) for k in ("oversize", "not_utf8", "commits")):
            self.gaps.add("Index skipped some inputs")
        return project["indexed"]

    def run(self, base, paths, limit):
        indexed = self.indexed_head()
        if not self.integration and indexed != base:
            self.gaps.add("Drift compares against the indexed head, which differs from base")
        if git("rev-parse", "--is-shallow-repository").strip() == "true":
            self.gaps.add("Shallow Git history")
        missing = self.visit(base, paths)
        rows = sorted(self.matches.values())
        decisions = [self.describe(line, via) for _, line, via in rows[:limit]]
        return {"repo": self.memory.repo, "base": base, "indexed": indexed, "as_of": self.today,
                "paths": paths, "decisions": decisions, "omitted": len(rows) - len(decisions),
                "no_visible_pin": missing, "gaps": sorted(self.gaps)}

    def visit(self, base, paths):
        repo = self.memory.repo
        missing = []
        for path in paths:
            pinned = False
            names = [path, *former_names(path, base, self.gaps)]
            if self.integration:
                self.base_names[path] = set(names)
                change = self.upstream.get(path, {})
                target = change.get("renamed_to", path)
                names.extend([target, change.get("renamed_from", path),
                              *former_names(target, self.integration["base"], self.gaps)])
            for name in dict.fromkeys(names):
                edges, _ = self.memory.pages("links", "edges", repo=repo, path=name,
                                             direction="in", kind=["anchor"])
                for edge in edges:
                    if edge["to"].get("repo") == repo and edge["to"].get("path") == name:
                        pinned = True
                        self.consider(edge, path)
            if not pinned:
                missing.append(path)
        return missing

    def applicability(self, row):
        if self.integration:
            matches = self.applies[key(row["loc"])]
            row["applies_to"] = sorted(matches)
            row["integration_only"] = sorted(path for path, at_base in matches.items() if not at_base)


def identity(loc):
    # A line can move. Its ID alone is not unique across notes or vaults.
    return loc["vault"], loc["note"], loc["line_id"]


def read_prior(path, repo, base):
    """Read a bounded local snapshot. Never replay a saved tool call."""
    try:
        with open(path, "rb") as saved:
            raw = saved.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        prior = json.loads(raw.decode("utf-8"))
        if prior["repo"] != repo or prior["base"] != base:
            raise Stop("Prior brief must match the configured repository and resolved base.")
        if (not isinstance(prior["paths"], list) or not isinstance(prior["gaps"], list)
                or not isinstance(prior.get("no_visible_pin", []), list)
                or type(prior["omitted"]) is not int or prior["omitted"] < 0
                or not isinstance(prior["decisions"], list) or len(prior["decisions"]) > 20):
            raise ValueError
        check_paths(prior["paths"])
        for row in prior["decisions"]:
            span = row["loc"]["lines"]
            if (not all(isinstance(s, str) and s for s in identity(row["loc"]))
                    or not isinstance(span, list) or len(span) != 2 or not all(type(n) is int and n > 0 for n in span)
                    or row["via"]["path"] not in prior["paths"]
                    or not isinstance(row["via"]["pin"]["anchor"], str)
                    or not row["via"]["pin"]["anchor"].startswith(f"code://{repo}/")
                    or not isinstance(row["sources"], list) or not isinstance(row["conflicts"], list)):
                raise ValueError
        return prior
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise Stop("Prior brief unavailable or invalid. Supply the saved JSON (at most 64 KiB).") from None


def pair_occurrences(rows, lookup):
    """Reserve exact occurrences before pairing moved copies of the same line (§4.4)."""
    available = {k: line for k, line in sorted(lookup.lines.items())
                 if line and (k in lookup.matches or over(line, lookup.today))}
    pairs, moved = {}, []
    for row in rows:
        k = key(row["loc"])
        if k in available:
            pairs[k] = row
            del available[k]
        else:
            moved.append(row)
    for row in moved:
        ref = identity(row["loc"])
        match = next((k for k, line in available.items() if identity(line["loc"]) == ref), None)
        if match is None:
            lookup.gaps.add("Prior reference unavailable in current lookup")
        else:
            pairs[match] = row
            del available[match]
    return pairs


def changed_fields(row, old, prior):
    fields = [k for k in ("loc", "via", "sources", "source_versions", "conflicts", "statement", "reason")
              if k in old and old[k] != row[k]]
    if "applies_to" in row:
        # A different indexed commit alone says nothing about this pin.
        def route(via):
            return dict(via, pin={k: v for k, v in via["pin"].items() if k != "head"})

        if "via" in fields and route(row["via"]) == route(old["via"]):
            fields.remove("via")
        if row["integration_only"] or any(path not in prior["paths"] or path in prior.get("no_visible_pin", [])
                                          for path in row["applies_to"]):
            fields.append("applies_to")
    return fields


def recheck(prior, result, lookup, limit):
    """Rank the patch first. Revisit every remaining proposal, even one with no previous pin."""
    patch = set(lookup.matches)
    untouched = sorted(set(prior["paths"]).difference(result["paths"]))
    lookup.visit(result["base"], untouched)
    previous = pair_occurrences(prior["decisions"], lookup)
    for row in result["decisions"]:
        lookup.applicability(row)
    extra = []
    for _, line, via in sorted(lookup.matches.values()):
        k = key(line["loc"])
        if k in patch:
            continue
        row = lookup.describe(line, via)
        lookup.applicability(row)
        if k in previous and not changed_fields(row, previous[k], prior):
            continue
        if len(extra) == limit:
            lookup.gaps.add("Untouched decisions omitted")
            break
        extra.append(row)
    return previous, extra


def compare(prior, result, lookup, previous, extra):
    """Only emit citations from this lookup."""
    proposed, touched = set(prior["paths"]), set(result["paths"])
    gaps = lookup.gaps
    if prior["omitted"] or prior["gaps"]:
        gaps.add("Prior brief incomplete")
    if lookup.integration and "no_visible_pin" not in prior:
        gaps.add("Prior pin coverage unavailable")
    if result["omitted"]:
        gaps.add("Current decisions omitted")
    if any(row["sources"] and "source_versions" not in row for row in prior["decisions"]):
        gaps.add("Prior source versions unavailable")

    superseded = []
    for k in sorted(previous):
        line = lookup.lines[k]
        if over(line, lookup.today):
            superseded.append(citation(line["loc"]))
        if any(not source["resolved"] for source in line["sources"]):
            gaps.add("Unresolved source citation")

    new, changed = [], []
    for row in result["decisions"] + extra:
        old = previous.get(key(row["loc"]))
        if not old:
            new.append(row["loc"])
            continue
        fields = changed_fields(row, old, prior)
        if fields:
            changed.append({"loc": row["loc"], "fields": fields})
    result["comparison"] = {"new_paths": sorted(touched - proposed),
                            "untouched_paths": sorted(proposed - touched),
                            "untouched_decisions": extra,
                            "new_decisions": new, "changed_evidence": changed, "superseded": superseded}
    result["gaps"] = sorted(gaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="trusted development memory configuration")
    parser.add_argument("--repo", required=True, help="exact configured project ID")
    parser.add_argument("--base", required=True, help="local Git revision")
    parser.add_argument("--compare", metavar="FILE", help="compare --diff with a saved brief at the same base")
    parser.add_argument("--integration-base", metavar="REV", help="recheck --compare against a local integration tip")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5, metavar="1..20")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--path", action="append", help="proposed repository-relative file (repeatable)")
    group.add_argument("--diff", action="store_true", help="tracked local changes since base")
    args = parser.parse_args()
    if args.compare is not None and not args.diff:
        parser.error("--compare requires --diff")
    if args.integration_base is not None and args.compare is None:
        parser.error("--integration-base requires --diff --compare")
    try:
        config = load(args.config)
        if config["project"] != args.repo:
            raise Stop("Repository does not match the configured project.")
        base, paths = proposal(args)
        prior = read_prior(args.compare, args.repo, base) if args.compare is not None else None
        integration = None
        if args.integration_base is not None:
            integration = integration_check(base, args.integration_base, set(paths).union(prior["paths"]))
        with Session(config, [config["person"], config["agent"]]) as memory:
            lookup = Lookup(memory, datetime.date.today().isoformat(), integration)
            result = lookup.run(base, paths, args.limit)
            if prior is not None:
                previous, extra = recheck(prior, result, lookup, args.limit)
            if integration:
                lookup.indexed_head()  # Recheck the reader's index after the last page.
                result["integration"] = integration
        while True:
            if prior is not None:
                compare(prior, result, lookup, previous, extra)
            answer = json.dumps(result, separators=(",", ":"))
            if len(answer) + 1 <= MAX_BYTES:
                print(answer)
                return
            if prior is not None and extra:
                extra.pop()
                lookup.gaps.add("Untouched decisions omitted")
                continue
            if not result["decisions"]:
                raise Stop("Brief metadata exceeds 64 KiB. Narrow the path list.")
            result["decisions"].pop()
            result["omitted"] += 1
    except (Stop, OSError) as why:
        prefix = "Comparison incomplete: " if args.compare is not None else ""
        sys.exit(prefix + shown(str(why)))


if __name__ == "__main__":
    main()
