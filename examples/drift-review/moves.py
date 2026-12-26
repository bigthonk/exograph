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


def changed_paths(log, repo, pinned, head, through=None):
    """Check the entire first-parent interval before trusting even an empty list."""
    if "error" in log or log["more"] or log.get("cut") or "commits" not in log:
        return None
    expected = head
    seen = through is None
    latest = {}
    for commit in log["commits"]:
        if (commit.get("cut") or commit["loc"] != {"repo": repo, "commit": expected}
                or not commit.get("parents") or "files" not in commit):
            return None
        seen |= expected == through
        expected = commit["parents"][0]
        for change in commit["files"]:
            latest.setdefault(change["path"], change["status"])
    if expected != pinned or not seen:
        return None
    return sorted(path for path, status in latest.items() if status != "D")


def indexed_ref(call, repo, head):
    # Drift uses the first indexed ref. Another branch can take its place on deletion.
    status = call("status", repo=[repo])
    refs = status.get("repos")
    if not refs or status.get("cut") or "error" in status:
        return None
    first = refs[0]
    if first["repo"] == repo and first.get("indexed") == head and not first.get("sync_error"):
        return first["ref"]
    return None


def finder(call, *, propose=False, through=None):
    """Share repeated reads only within this caller's page."""
    @lru_cache(maxsize=MAX_FILES)
    def paths(repo, pinned, head):
        log = call("history", repo=[repo], op="log", since=pinned, until=head,
                   first_parent=True, verbosity="detailed", limit=MAX_COMMITS)
        return changed_paths(log, repo, pinned, head, through)

    @lru_cache(maxsize=MAX_FILES)
    def branch(repo, head):
        return indexed_ref(call, repo, head)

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
        result = {"status": status, "reason": reason, "candidates": candidates}
        if propose and status == "candidate":
            ref = branch(repo, head)
            if ref:
                result["proposal"] = {
                    "decision": row["decision"], "anchor": pin["anchor"], "pinned": loc,
                    "ref": ref, "head": head, "candidate": candidates[0]["loc"],
                }
        return result

    return find


def unavailable(reason):
    return {"status": "unavailable", "reason": reason, "candidates": []}


def recheck(call, proposal):
    """Rebuild both comparisons from visible evidence. Never reuse proposed code."""
    def unknown(reason):
        return {"status": "unavailable", "reason": reason}

    def review(reason):
        return {"status": "review", "reason": reason}

    if not isinstance(proposal, dict):
        raise ValueError("expected a move proposal")
    decision = proposal.get("decision")
    observed = proposal.get("head")
    candidate = proposal.get("candidate")

    def has_strings(obj, *keys):
        return isinstance(obj, dict) and all(isinstance(obj.get(k), str) and obj[k] for k in keys)

    if (not has_strings(proposal, "head", "ref", "anchor")
            or not has_strings(decision, "vault", "note", "line_id", "checksum")
            or not isinstance(decision.get("lines"), list)
            or not has_strings(proposal.get("pinned"), "repo", "path", "commit")
            or not has_strings(candidate, "repo", "path") or candidate.get("commit") != observed):
        raise ValueError("incomplete or inconsistent move proposal")

    def visible_pin():
        note = call("read", vault=decision["vault"], note=decision["note"],
                    lines=decision["lines"], verbosity="detailed")
        if ("error" in note or note.get("cut") or note.get("truncated")
                or len(note.get("lines", [])) != 1):
            return None
        line = note["lines"][0]
        if line.get("cut") or line["loc"] != decision or line["category"] != "decision":
            return None
        return next((p for p in line["anchors"] if p["anchor"] == proposal.get("anchor")), None)

    pin = visible_pin()
    if not pin:
        return unknown("decision unavailable")
    if pin["drift"] == "unresolved" or not pin.get("head"):
        return unknown("pin or head unavailable")

    old = call("read", anchor=pin["anchor"], max_lines=MAX_LINES)
    if ("error" in old or old.get("cut") or old["truncated"]
            or old["loc"] != proposal.get("pinned")):
        return unknown("original pin unavailable or changed")
    head = pin["head"]
    repo = old["loc"]["repo"]
    ref = indexed_ref(call, repo, head)
    if not ref or ref != proposal.get("ref") or repo != candidate.get("repo"):
        return unknown("repository or indexed branch changed or unavailable")
    if pin["drift"] == "none":
        return review("original pin no longer drifts")

    find = finder(call, through=observed)
    current = find({"pin": pin, "pinned": old})
    if current["status"] == "unavailable":
        return unknown(current["reason"])
    if current["status"] != "candidate":
        return review(current["reason"])
    target = current["candidates"][0]["loc"]
    if target != dict(candidate, commit=head):
        return review("different candidate location")
    if head != observed:
        original = find({"pin": dict(pin, head=observed), "pinned": old})
        if original["status"] == "unavailable":
            return unknown(original["reason"])
        if original["status"] != "candidate" or original["candidates"][0]["loc"] != candidate:
            return review("proposal did not match the observed head")

    # Each tool call is independent. Check visibility and the branch after the scans.
    if visible_pin() != pin or indexed_ref(call, repo, head) != ref:
        return unknown("decision or indexed branch changed or unavailable")
    return {"status": "confirmed", "reason": current["reason"], "observed_head": observed,
            "ref": ref, "head": head, "candidate": target}
