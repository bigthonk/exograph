"""Check one note_append receipt through an existing reader. Python 3.9+."""

from collections import Counter, defaultdict
from hashlib import sha256
import queue
import re
import threading
import time


def _valid(ack):
    try:
        note = ack["note"]
        return (re.fullmatch(r"org|(?:team|agent|person)/[a-z0-9][a-z0-9-]*", ack["vault"])
                and re.fullmatch(r"sha256:[0-9a-f]{64}", ack["checksum"])
                and re.fullmatch(r"[^*?\\\[\]\x00-\x1f]+\.md", note)
                and len(note) <= 1024 and len(note.split("/")) <= 64
                and not any(p.startswith((".", "-")) or not p for p in note.split("/"))
                and not ack.get("unresolved") and not ack.get("cut")
                and isinstance(ack["written"], list) and 0 < len(ack["written"]) <= 50
                and len({w["line"] for w in ack["written"]}) == len(ack["written"])
                and all(type(w["line"]) is int and w["line"] > 0
                        and re.fullmatch(r"[0-9a-f]{12}", w["line_id"]) for w in ack["written"]))
    except (KeyError, TypeError, AttributeError):
        return False


def _versions(value, subject):
    """Include nested locations, but never print checksums of other notes."""
    if isinstance(value, list):
        for item in value:
            yield from _versions(item, subject)
    elif isinstance(value, dict):
        if (value.get("vault"), value.get("note")) == subject:
            if re.fullmatch(r"sha256:[0-9a-f]{64}", value.get("checksum", "")):
                yield value["checksum"]
        for item in value.values():
            yield from _versions(item, subject)


def _relations(read, edges, lines, quotes, locations):
    """Match citations per origin and corrections by both endpoints."""
    if not edges:
        return False
    citations = defaultdict(list)
    replacements = defaultdict(list)
    for i, line in lines.items():
        if any(source["resolved"] is not True for source in line["sources"]):
            return False
        titles = re.findall(r"src:\[\[([^\]]+)\]\]", quotes[i])
        if titles != [source["target"] for source in line["sources"]]:
            return False
        if line["category"] == "supersedes":
            targets = re.findall(r"\[\[([^\]]+)#\^([a-f0-9]{12})\]\]", quotes[i])
            if not targets or targets != [(p["target"], p["line_id"]) for p in line["pointers"]]:
                return False
            for pointer in line["pointers"]:
                matches = [n for n, loc in locations.items()
                           if loc["line_id"] == pointer["line_id"]]
                if (not matches or pointer["type"] != "supersedes"
                        or pointer["resolved"] is not True):
                    return False
                for n in matches:
                    replacements[n].append(locations[i])
        elif (line["pointers"] or line["category"] in ("endorsed", "contradiction")
              or "#^" in quotes[i]):
            return False
    expected = [dict(line=i, by=replacements[i]) for i in sorted(replacements)]
    if read.get("superseded", []) != expected:
        return False
    if any(line.get("superseded_by", []) != replacements.get(i, []) for i, line in lines.items()):
        return False

    corrections = Counter((loc["lines"][0], i) for i, by in replacements.items() for loc in by)
    sources = {}
    for edge in edges:
        origin, dest = edge["from"], edge["to"]
        i = origin["lines"][0]
        if edge["kind"] != "relation" or origin != locations[i] or dest["vault"] != origin["vault"]:
            return False
        if edge["name"] == "src":
            if (not dest["note"].startswith("sources/")
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", dest["checksum"])
                    or sources.setdefault(dest["note"], dest["checksum"]) != dest["checksum"]):
                return False
            citations[i].append(dest["note"])
        elif edge["name"] == "supersedes":
            n = dest["lines"][0]
            if dest != locations[n]:
                return False
            corrections[i, n] -= 1
        else:
            return False
    # Titles need not be filenames. Identical citations must resolve alike.
    resolved = {}
    for i, line in lines.items():
        titles = tuple(sorted(source["target"] for source in line["sources"]))
        paths = sorted(citations[i])
        if len(titles) != len(paths) or resolved.setdefault(titles, paths) != paths:
            return False
    return not any(corrections.values())


def _consistent(ack, read, search, links):
    """Use the acknowledged bytes as the oracle for both indexed views."""
    note = {key: ack[key] for key in ("vault", "note", "checksum")}
    digest = "sha256:" + sha256(read["text"].encode()).hexdigest()
    if read["loc"] != note or digest != note["checksum"]:
        return False
    quotes = {i: s for i, s in enumerate(read["text"].split("\n"), 1) if s.startswith("- [")}
    lines = {line["loc"]["lines"][0]: line for line in read["lines"]}
    if lines.keys() != quotes.keys() or len(lines) != len(read["lines"]):
        return False
    locations = {}
    for i, s in quotes.items():
        line_id = sha256(s[2:].strip().encode()).hexdigest()[:12]
        locations[i] = dict(note, lines=[i, i], line_id=line_id)
        if lines[i]["loc"] != locations[i] or not s.startswith(f"- [{lines[i]['category']}] "):
            return False
    for written in ack["written"]:
        i = written["line"]
        if (locations[i]["line_id"] != written["line_id"]
                or not (lines[i]["sources"] or lines[i]["pointers"])):
            return False

    remaining = set(lines)
    for hit in search["hits"]:
        i = hit["loc"]["lines"][0]
        if (hit["scope"] != "notes" or hit["loc"] != locations[i] or hit["line"] != lines[i]
                or hit["text"] != [quotes[i]]
                or hit.get("superseded_by") != lines[i].get("superseded_by")):
            return False
        remaining.remove(i)
    return not remaining and _relations(read, links["edges"], lines, quotes, locations)


def _bounded(call, tool, args, deadline):
    # A synchronous transport can block even before receiving the first byte.
    reply = queue.Queue()

    def invoke():
        try:
            if time.monotonic() < deadline:
                reply.put(call(tool, args))
        except Exception:
            reply.put(None)  # Never echo a transport exception or tool payload.

    threading.Thread(target=invoke, daemon=True).start()
    return reply.get(timeout=max(0, deadline - time.monotonic()))


def check(call, ack, *, timeout=5, attempts=20):
    """call(tool, args) returns (ok, body) or (ok, body, seconds). Discard a timed-out session."""
    start = time.monotonic()
    observed = {}
    count = 0

    def result(status, reason):
        elapsed = time.monotonic() - start
        if status == "fresh" and elapsed >= timeout:
            status, reason = "unknown", "budget_exhausted"
        return dict(status=status, reason=reason, attempts=count,
                    observed=observed, elapsed_ms=round(elapsed * 1000, 3))

    if (type(timeout) not in (int, float) or not 0 < timeout <= 300
            or type(attempts) is not int or not 1 <= attempts <= 100):
        raise ValueError("timeout must be in (0, 300] and attempts in [1, 100]")
    if not _valid(ack):
        return result("unknown", "invalid_reference")
    deadline = start + timeout
    vault, note = ack["vault"], ack["note"]
    probes = {
        "read": dict(vault=vault, note=note, verbosity="detailed"),
        "search": dict(vault=[vault], path=note, scope=["notes"], mode="literal",
                       query="- [", verbosity="detailed", limit=200),
        "links": dict(vault=vault, note=note, direction="out", kind=["relation"], limit=200),
    }
    status, reason = "unknown", "budget_exhausted"
    while count < attempts and time.monotonic() < deadline:
        count += 1
        observed, responses = {}, {}
        status, reason = "unknown", "incomplete"
        for tool, args in probes.items():
            if time.monotonic() >= deadline:
                return result("unknown", "budget_exhausted")
            try:
                answer = _bounded(call, tool, args, deadline)
                if answer is None:
                    return result("unknown", "transport")
                ok, body = answer[:2]
                if ok is not True:
                    code = body["error"]["code"]
                    if code == "not_indexed":
                        status, reason = "stale", code
                    elif code == "not_found":
                        reason = code
                    else:
                        reason = code if code in ("refused", "internal") else "tool_error"
                        return result("unknown", reason)
                    break
                if not isinstance(body["vaults"], list) or vault not in body["vaults"]:
                    return result("unknown", "vault_unavailable")
                observed[tool] = sorted(set(_versions(body, (vault, note))))
                if any(body.get(k) for k in ("cut", "partial", "unindexed", "cursor")):
                    break
                if body["truncated" if tool == "read" else "more"] is not False:
                    break
                responses[tool] = body
            except queue.Empty:
                return result("unknown", "deadline")
            except (KeyError, TypeError, ValueError, RecursionError, AttributeError):
                return result("unknown", "invalid_reply")
        else:
            if any(v != ack["checksum"] for versions in observed.values() for v in versions):
                status, reason = "stale", "revision_mismatch"
            else:
                try:
                    if _consistent(ack, **responses):
                        return result("fresh", "consistent")
                except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                    pass  # Missing evidence cannot establish a negative.
        # An idle reader can serve the next receipt. Preserve the last
        # completed result when there isn't time to start another round.
        if count == attempts or deadline - time.monotonic() <= 0.1:
            break
        time.sleep(0.1)
    return result(status, reason)
