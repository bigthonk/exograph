"""Every call that every session made, held against the write log and the notes.

A `Recorded` session keeps what it asked and what it was told. From that follows all that the
log must say (contract 5.2): which entries there are, which call each is of, and what its session
had been served before. And from the files follows what every answer must have said. So an entry
nobody asked for, evidence that is made up or missing, and an answer that is not true are found
wherever they are.

A call without an answer may have been done or not. A relay knows more than its client: `learn`
fills in what the server really said. The rest is left open, and only that.
"""

import http.client
import io
import json
import re
import time
from types import SimpleNamespace

from client import Over, Session
from judge import durable, line_of
from mcp_http import Failure

REFUSED = (401, 403, 404, 429)      # the server says so before it does anything


class Recorded(Session):
    """`by` is the author its credential stands for, `ref` the credential's reference."""
    by = ref = None

    def __init__(self, *args):
        super().__init__(*args)
        self.calls = []

    def call(self, tool, arguments):
        it = {"key": (self.session, self.last_id + 1), "sent": time.monotonic(), "tool": tool, "arguments": arguments,
              "ok": None, "body": None, "answered": None}
        self.calls.append(it)
        try:
            it["ok"], it["body"] = super().call(tool, arguments)
            it["answered"] = time.monotonic()
        except Over:
            self.calls.remove(it)       # it was never sent
            raise
        except Failure as e:
            if e.numbers.get("http_status") in REFUSED:
                it.update(ok=False, body={"error": {"code": e.reason}})
            raise
        return it["ok"], it["body"]


def told(answer):
    """(ok, body) from the bytes of an HTTP answer. None when it is not whole."""
    wire = SimpleNamespace(makefile=lambda *_: io.BytesIO(answer))
    try:
        with http.client.HTTPResponse(wire) as reply:
            reply.begin()
            data = reply.read()
            if reply.status != 200:
                return False, {"error": {"code": "http_%d" % reply.status}}
        events = [x[len(b"data: "):] for x in data.split(b"\n") if x.startswith(b"data: {")]
        result = json.loads(events[-1])["result"]
        return not result.get("isError"), result["structuredContent"]
    except (http.client.HTTPException, ValueError, KeyError, IndexError):
        return None


def learn(sessions, relays):
    """Fills in the calls whose answer came to a relay and not to the client, and puts the calls of
    a session in the order in which the server got them: a relay may have held one back."""
    calls = {c["key"]: c for s in sessions for c in s.calls}
    for request, answer, when in [x for relay in relays for x in relay.kept]:
        head, _, body = request.partition(b"\r\n\r\n")
        session = re.search(rb"(?i)\r\nmcp-session-id: *(\S+)", head)
        call = session and body and calls.get((session[1].decode(), json.loads(body).get("id")))
        said = told(answer)
        if call:
            call["sent"] = when
            if call["ok"] is None and said:
                call["ok"], call["body"] = said
    for s in sessions:
        s.calls.sort(key=lambda c: c["sent"])


def served(body):
    """The notes an answer shows: (vault, path, checksum), in text order."""
    out, todo = set(), [body]
    while todo:
        x = todo.pop()
        if isinstance(x, list):
            todo += x
        elif isinstance(x, dict):
            if {"note", "checksum"} <= set(x) <= {"vault", "note", "checksum", "lines", "line_id"}:
                out.add((x["vault"], x["note"], x["checksum"]))
            else:
                todo += x.values()
    return sorted(out)


def whole_evidence(entry, reads):
    """All notes of an entry's read-set: those it names, and at their places those that only the
    read lines of other vaults name."""
    elsewhere = {n["at"]: (of, n["path"], n["checksum"]) for of, r in reads
                 if (r["write"], r["vault"]) == (entry["id"], entry["vault"]) for n in r["notes"]}
    named = [(n["vault"], n["path"], n["checksum"]) for n in entry["served"]["notes"]]
    for at in sorted(elsewhere):
        named.insert(at, elsewhere[at])
    return named


def evidence(entry, reads, before, cut=False):
    """What is wrong with an entry's read-set, given the calls its session made before it. When it
    was `cut` short, its read lines may be missing, and then only their number can be right."""
    seen, sure, open_ = [], {}, {}
    for c in before:
        if c["ok"]:
            seen += [x for x in served(c["body"]) if x not in seen]
            sure[c["tool"]] = sure.get(c["tool"], 0) + 1
        elif c["ok"] is None:
            open_[c["tool"]] = open_.get(c["tool"], 0) + 1
    got, tools = whole_evidence(entry, reads), entry["served"]["tools"]
    if entry["served"]["code"] or entry["served"]["commits"]:
        return "it names code"
    if cut and tools == sure and set(got) <= set(seen) and \
            len(entry["served"]["notes"]) + entry["served"].get("redacted", 0) == len(seen):
        return None
    if not open_:
        return None if (got, tools) == (seen, sure) else "it was served %r by %r, not %r by %r" % (seen, sure, got, tools)
    asked = {(c["arguments"]["vault"], c["arguments"]["note"]) for c in before if c["ok"] is None and c["tool"] == "read"}
    if set(seen) - set(got) or [x for x in got if x not in seen and x[:2] not in asked] or len(set(got)) != len(got):
        return "it was served %r and perhaps more of %r, not %r" % (seen, sorted(map(str, asked)), got)
    if any(not sure.get(t, 0) <= tools.get(t, 0) <= sure.get(t, 0) + open_.get(t, 0) for t in {*sure, *open_, *tools}):
        return "it counts %r, and its calls were %r and perhaps %r" % (tools, sure, open_)
    return None


def is_of(entry, session, call):
    """Whether an entry is what this call must leave when it lands."""
    a = call["arguments"]
    [x] = a["observations"]
    line = line_of(SimpleNamespace(category=x["category"], words=x["text"], unsourced=x["unsourced"], date=x["date"]),
                   session.by, entry["time"][:10])
    return (entry["vault"], entry["note"], entry["before"], entry["author"], entry.get("credential"), entry["lines"]) == (
        a["vault"], a["note"], a.get("expected_checksum"), session.by["id"], session.ref, [line])


def begun(e, session, call):
    """The first version of a note that this call created, up to its first line (4.1)."""
    who, a = session.by["actor"].partition(":")[2], call["arguments"]
    return "---\ntitle: %s\ntype: %s\nderived: true\nauthor: %s\ncreated: %s\n---\n# %s\n\n## Observations\n\n" % (
        a["title"], a["type"], who, e["time"][:10], a["title"])


def check_calls(held, sessions, undone=()):
    """`undone` has the ids of the writes that the evaluation itself took apart after they were
    answered. Of all others, the log has those that landed and no more."""
    problems, chains = [], {}
    entries, reads = durable.log(held)
    for key in sorted({(e["vault"], e["note"]) for e in entries}):
        try:
            chains[key] = durable.landed([e for e in entries if (e["vault"], e["note"]) == key], held.get("%s/%s" % key))
        except ValueError as e:
            return ["%s in %s: %s" % (key[1], key[0], e)]
    landed = {e["id"]: e for chain in chains.values() for e in chain}
    lines = {}      # write -> [(line number, line)]; the lines of a note are those of its writes, in order
    for key, chain in chains.items():
        text = held.get("%s/%s" % key, b"").decode().split("\n")
        rows = iter([(n, x) for n, x in enumerate(text, 1) if x.startswith("- [")])
        for e in chain:     # a write only adds its lines at the end, so each version begins the next
            lines[e["id"]] = [next(rows, (0, "")) for _ in e["lines"]]
            if durable.checksum(("\n".join(text[:lines[e["id"]][-1][0]]) + "\n").encode()) != e["after"]:
                problems.append("the write %s did more to %s than add its line" % (e["id"], key[1]))
    more = sorted(e["id"] for e in entries if e["id"] not in landed and e["id"] not in undone)
    if more:
        problems.append("the log has the writes %r, which never landed" % more)

    # Each entry is of one call. An answer names its entry; a call without one can have any that fits.
    writes = [(s, i, c) for s in sessions for i, c in enumerate(s.calls) if c["tool"] == "note_append"]
    answered, silent, sessions_of = {}, [], {}
    for s, i, c in writes:
        if c["ok"]:
            if c["body"].get("write_id") in answered:
                problems.append("two calls were given the write %s" % c["body"].get("write_id"))
            answered[c["body"].get("write_id")] = (s, i, c)
        elif c["ok"] is None or c["body"]["error"]["code"] == "internal":
            silent.append((s, i, c))
    for e in sorted(entries, key=lambda e: e["id"] not in answered):
        fits = [answered[e["id"]]] if e["id"] in answered else [
            x for x in silent if is_of(e, *x[::2]) and not evidence(e, reads, x[0].calls[:x[1]])]
        if not fits or not is_of(e, *fits[0][::2]):
            problems.append("the write %s in %s is not what any call asked for" % (e["id"], e["note"]))
            continue
        s, i, _ = fits[0]
        if e["id"] not in answered:
            silent.remove(fits[0])
        if e["before"] is None and e["id"] in landed and \
                not held["%s/%s" % (e["vault"], e["note"])].decode().startswith(begun(e, s, fits[0][2])):
            problems.append("the write %s did not begin %s as it was asked to" % (e["id"], e["note"]))
        wrong = evidence(e, reads, s.calls[:i], e["id"] in undone)
        if wrong:
            problems.append("the write %s: %s" % (e["id"], wrong))
        if sessions_of.setdefault(e["id"].partition(".")[0], s) is not s or list(sessions_of.values()).count(s) > 1:
            problems.append("the write %s is logged for another session than its call's" % e["id"])
    for name in sessions_of:
        numbers = sorted(int(x.partition(".")[2]) for x in {e["id"] for e in entries} | set(undone) if x.startswith(name + "."))
        if numbers != list(range(1, len(numbers) + 1)):
            problems.append("the session %s numbers its writes %r" % (name, numbers))

    # What the sessions were told, against the files.
    for s, _, c in answered.values():
        body, e = dict(c["body"]), landed.get(c["body"].get("write_id"))
        if body.get("write_id") in undone:
            continue
        if not e:
            problems.append("a worker was given the write %s, which is not in the note" % body.get("write_id"))
            continue
        want = {"note": e["note"], "write_id": e["id"], "checksum": e["after"], "author": s.by,
                "written": [{"line": n, "line_id": durable.line_id(x)} for n, x in lines[e["id"]]]}
        # `vault` is a known difference from the contract (eval/session.py), so it may be left out.
        if body.pop("vault", e["vault"]) != e["vault"] or body != want:
            problems.append("the write %s was answered %r, not %r" % (e["id"], c["body"], want))
    places = {key: {e["after"]: n for n, e in enumerate(chain, 1)} for key, chain in chains.items()}
    done = [(c["answered"], (c["arguments"]["vault"], c["arguments"]["note"]), c["body"].get("checksum"))
            for _, _, c in answered.values() if c["answered"] and c["body"].get("write_id") not in undone]
    for s in sessions:
        problems += check_versions(s, chains, places, lines, {x.by["id"]: x.by for x in sessions}, undone, done)
    return problems


def check_versions(session, chains, places, lines, authors, undone, done):
    """A session is told of versions that the note had, and of none before one it knows, or before a
    write that anybody was given an answer to (`done`) when the session asked. A write
    is refused as stale only for a version after the one it names. A detailed read gives the text
    of its version, and for every line its place, its write and its whole author."""
    problems, known = [], {}
    for c in session.calls:
        for vault, note, version in served(c["body"]):
            if (vault, note) in places and version not in places[vault, note]:
                problems.append("%s was served %s at %s, which is no version it had" % (session.by["actor"], note, version))
        key = c["tool"] in ("read", "note_append") and (c["arguments"]["vault"], c["arguments"]["note"])
        if key not in chains or c["ok"] is None or c["ok"] and c["body"].get("write_id") in undone:
            continue
        place, error = places[key], c["body"].get("error", {})
        least = max([known.get(key, 0)] + [place.get(v, 0) for at, of, v in done if of == key and at < c["sent"]])
        if c["tool"] == "read" and c["ok"]:
            told_of = c["body"]["loc"]["checksum"]
            if c["arguments"].get("verbosity") == "detailed":
                got = [(x["loc"]["lines"][0], x["loc"]["line_id"], x.get("write_id"), x["author"]) for x in c["body"]["lines"]]
                want = [(n, durable.line_id(x), e["id"], authors.get(e["author"]))
                        for e in chains[key][:place.get(told_of, 0)] for n, x in lines[e["id"]]]
                if durable.checksum(c["body"]["text"].encode()) != told_of or got != want:
                    problems.append("a read of %s at %s does not give that version, line for line" % (key[1], told_of))
        elif c["tool"] == "note_append" and c["ok"]:
            told_of = c["body"].get("checksum")
        elif error.get("code") == "stale_checksum":
            told_of, least = error.get("checksum"), max(least, place.get(c["arguments"].get("expected_checksum"), 0) + 1)
        elif c["tool"] == "read" and error.get("code") == "not_found" and known.get(key):
            problems.append("a read does not find %s, which the session had been served" % key[1])
            continue
        else:
            continue
        at = place.get(told_of)
        if at is None or at < least:
            problems.append("%s of %s speaks of the version %s, which is %s" % (
                c["tool"], key[1], told_of, "none the note had" if at is None else "older than one that was known"))
        else:
            known[key] = at
    return problems
