"""Read-only leads from the indexed changes between a pin and its drift head."""

from difflib import unified_diff
from functools import lru_cache

MAX_COMMITS = 50
MAX_FILES = 24
MAX_LINES = 2000
MAX_CANDIDATES = 5
MAX_DIFF_LINES = 20
MAX_WIDTH = 200
NO_NEWLINE = r"\ No newline at end of file"


def lines(text):
    # Git counts LF only. Keep terminators for comparison, including a missing final LF.
    parts = text.split("\n")
    return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def diff_lines(before, after):
    for line in unified_diff(lines(before), lines(after), "pinned", "candidate", n=2):
        yield line.removesuffix("\n")
        if not line.endswith("\n"):
            yield NO_NEWLINE


def difference(before, after):
    result = []
    shortened = False
    for line in diff_lines(before, after):
        if len(result) == MAX_DIFF_LINES:
            shortened = True
            break
        shortened |= len(line) > MAX_WIDTH
        result.append(line[:MAX_WIDTH])
    return result, shortened


def matches(old, file):
    """Compare like targets. A symbol name alone is only a lead for an edit."""
    loc, text = old["loc"], old["text"]
    if "lines" not in loc:
        if file["text"] == text:
            yield file["loc"], text, "identical file"
        return

    body = lines(file["text"])
    if "symbol" in loc:
        for entry in file["outline"]:
            target = entry["loc"]
            if target["symbol"] == loc["symbol"]:
                first, last = target["lines"]
                code = "".join(body[first - 1:last])
                reason = ("identical symbol text" if code == text
                          else "same symbol name, different text")
                yield target, code, reason
        return

    span = lines(text)
    for start in range(len(body) - len(span) + 1):
        if body[start:start + len(span)] == span:
            yield dict(file["loc"], lines=[start + 1, start + len(span)]), text, "identical lines"


def changed_paths(log, repo, pinned, head):
    """Check the entire first-parent interval before trusting even an empty list."""
    if "error" in log or log["more"] or log.get("cut") or "commits" not in log:
        return None
    expected = head
    latest = {}
    for commit in log["commits"]:
        if (commit.get("cut") or commit["loc"] != {"repo": repo, "commit": expected}
                or not commit.get("parents") or "files" not in commit):
            return None
        expected = commit["parents"][0]
        for change in commit["files"]:
            latest.setdefault(change["path"], change["status"])
    if expected != pinned:
        return None
    return sorted(path for path, status in latest.items() if status != "D")


def finder(call):
    """Share repeated reads only within this caller's page."""
    @lru_cache(maxsize=MAX_FILES)
    def paths(repo, pinned, head):
        log = call("history", repo=[repo], op="log", since=pinned, until=head,
                   first_parent=True, verbosity="detailed", limit=MAX_COMMITS)
        return changed_paths(log, repo, pinned, head)

    @lru_cache(maxsize=MAX_FILES)
    def read(repo, path, head, verbosity):
        return call("read", repo=repo, path=path, as_of=head,
                    verbosity=verbosity, max_lines=MAX_LINES)

    def find(row):
        pin, old = row["pin"], row["pinned"]
        head = pin.get("head")
        if pin["drift"] == "unresolved" or not head or "error" in old:
            return unavailable("pin or head unavailable")
        loc = old["loc"]
        if "path" not in loc:
            return unavailable("whole commit")
        if old.get("cut") or old["truncated"]:
            old = call("read", anchor=pin["anchor"], max_lines=MAX_LINES)
            if ("error" in old or old.get("cut") or old["truncated"]
                    or any(old["loc"].get(k) != loc[k] for k in ("repo", "path", "commit"))):
                return unavailable("incomplete pin")
            loc = old["loc"]
        if not old["text"].strip():
            return unavailable("empty or whitespace-only pin")

        repo = loc["repo"]
        files = paths(repo, loc["commit"], head)
        if files is None:
            return unavailable("incomplete first-parent history")
        if len(files) > MAX_FILES:
            return unavailable("changed file limit exceeded")
        verbosity = "detailed" if "symbol" in loc else "concise"
        candidates = []
        for path in files:
            file = read(repo, path, head, verbosity)
            if ("error" in file or file.get("cut") or file["truncated"]
                    or ("symbol" in loc and "outline" not in file)
                    or file["loc"] != {"repo": repo, "path": path, "commit": head}):
                return unavailable("incomplete candidate file")
            for target, code, reason in matches(old, file):
                if len(candidates) == MAX_CANDIDATES:
                    return {"status": "uncertain", "reason": "more matches omitted",
                            "candidates": candidates}
                diff, shortened = difference(old["text"], code)
                candidates.append({"loc": target, "reason": reason,
                                   "diff": diff, "shortened": shortened})

        if not candidates:
            status, reason = "no_match", "no match in changed files"
        elif len(candidates) > 1:
            status, reason = "uncertain", "multiple matches, possible copies"
        elif candidates[0]["diff"]:
            status, reason = "uncertain", "possible edit"
        else:
            status, reason = "candidate", "one exact match in changed files"
        return {"status": status, "reason": reason, "candidates": candidates}

    return find


def unavailable(reason):
    return {"status": "unavailable", "reason": reason, "candidates": []}
