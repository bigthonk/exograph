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


def was_cut(value):
    # The response cap can cut a nested list (even the anchors on one line).
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def changed_paths(log, repo, pinned, head, through=None):
    """Check the entire first-parent interval before trusting even an empty list."""
    if "error" in log or log.get("more", True) or was_cut(log) or "commits" not in log:
        return None
    expected = head
    seen = through is None
    latest = {}
    for commit in log["commits"]:
        if (commit.get("loc") != {"repo": repo, "commit": expected}
                or not commit.get("parents") or "files" not in commit):
            return None
        seen |= expected == through
        expected = commit["parents"][0]
        for change in commit["files"]:
            if not change.get("path") or change.get("status") not in ("A", "M", "D", "T"):
                return None
            latest.setdefault(change["path"], change["status"])
    if expected != pinned or not seen:
        return None
    return sorted(path for path, status in latest.items() if status != "D")


def indexed_ref(call, repo, head):
    # Drift uses the first indexed ref. Another branch can take its place on deletion.
    status = call("status", repo=[repo])
    refs = status.get("repos")
    if not refs or was_cut(status) or "error" in status:
        return None
    first = refs[0]
    if first.get("repo") == repo and first.get("indexed") == head and not first.get("sync_error"):
        return first.get("ref")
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
        if was_cut(old) or old["truncated"]:
            old = call("read", anchor=pin["anchor"], max_lines=MAX_LINES)
            if ("error" in old or was_cut(old) or old["truncated"]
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
            if ("error" in file or was_cut(file) or file.get("truncated", True) or "text" not in file
                    or ("symbol" in loc and "outline" not in file)
                    or file.get("loc") != {"repo": repo, "path": path, "commit": head}):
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


def valid_proposal(proposal):
    def has_strings(obj, *keys):
        return isinstance(obj, dict) and all(isinstance(obj.get(k), str) and obj[k] for k in keys)

    def valid_span(span):
        return (isinstance(span, list) and len(span) == 2
                and all(type(n) is int for n in span) and 1 <= span[0] <= span[1])

    if not has_strings(proposal, "head", "ref", "anchor"):
        return False
    decision = proposal.get("decision")
    pinned = proposal.get("pinned")
    candidate = proposal.get("candidate")
    if (not has_strings(decision, "vault", "note", "line_id", "checksum")
            or not valid_span(decision.get("lines"))
            or not has_strings(pinned, "repo", "path", "commit")
            or not has_strings(candidate, "repo", "path")
            or candidate.get("commit") != proposal["head"]):
        return False
    # A whole file has neither field. A symbol has both a name and a span.
    for loc in (pinned, candidate):
        if "lines" in loc and not valid_span(loc["lines"]):
            return False
        if "symbol" in loc and ("lines" not in loc or not has_strings(loc, "symbol")):
            return False
    return all((key in pinned) == (key in candidate) for key in ("lines", "symbol"))


def recheck(call, proposal):
    """Rebuild both comparisons from visible evidence. Never reuse proposed code."""
    def unknown(reason):
        return {"status": "unavailable", "reason": reason}

    def review(reason):
        return {"status": "review", "reason": reason}

    if not valid_proposal(proposal):
        raise ValueError("incomplete or inconsistent move proposal")
    decision = proposal["decision"]
    observed = proposal["head"]
    candidate = proposal["candidate"]

    def visible_pin():
        note = call("read", vault=decision["vault"], note=decision["note"],
                    lines=decision["lines"], verbosity="detailed")
        if "error" in note:
            return None, "decision unavailable"
        if was_cut(note) or note.get("truncated", True):
            return None, "incomplete decision read"
        if len(note.get("lines", [])) != 1:
            return None, "decision unavailable"
        line = note["lines"][0]
        if line.get("loc") == decision and line.get("category") == "decision":
            for pin in line.get("anchors", []):
                if pin.get("anchor") == proposal["anchor"]:
                    return pin, None
        return None, "decision unavailable"

    pin, reason = visible_pin()
    if not pin:
        return unknown(reason)
    if pin.get("drift") not in ("changed", "gone", "none") or not pin.get("head"):
        return unknown("pin or head unavailable")

    old = call("read", anchor=pin["anchor"], max_lines=MAX_LINES)
    if "error" in old:
        return unknown("original pin unavailable")
    if was_cut(old) or old.get("truncated", True) or "text" not in old:
        return unknown("incomplete pin read")
    if old.get("loc") != proposal["pinned"]:
        return unknown("original pin unavailable or changed")
    head = pin["head"]
    repo = old["loc"]["repo"]
    ref = indexed_ref(call, repo, head)
    if not ref or ref != proposal["ref"] or repo != candidate["repo"]:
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
    latest, reason = visible_pin()
    if not latest:
        return unknown(reason)
    if latest != pin or indexed_ref(call, repo, head) != ref:
        return unknown("decision or indexed branch changed or unavailable")
    return {"status": "confirmed", "reason": current["reason"], "observed_head": observed,
            "ref": ref, "head": head, "candidate": target}
