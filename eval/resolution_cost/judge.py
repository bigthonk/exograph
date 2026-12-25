"""Works out the answer from what the model was given, and nothing else, and compares it with
the key. A route that fails here has no savings.

Two readers: one of raw results, one of the current-answer JSON in its full or short form.
Both give the state, the lines that hold, and the lines between which the record is open, each
with what must be cited: place, line id, note checksum, exact text, writer, and the source with
its vault, file and message. What was given must also agree with itself.
"""
import hashlib
import json
import re

CITED = ("vault", "note", "line", "line_id", "checksum", "quote", "actor", "source", "at")
LINE = re.compile(r"- \[(?P<category>[\w-]+)\] .*#(?P<provenance>stated|inferred|hunch) "
                  r"\(by:(?P<by>[\w-]+)@[0-9a-f]{8} [0-9-]+\) src:\[\[[^\]]+\]\] @(?P<at>m\d+) "
                  r"\((?P<day>[0-9-]+)\)$")


LINES = ("holds", "replaced", "unconfirmed")


def finding(state, reason, holds=(), replaced=(), unconfirmed=(), problems=()):
    """`replaced` was stated and then replaced by a line of `unconfirmed`, which nobody confirmed."""
    def ordered(lines):
        return sorted(lines, key=lambda x: (str(x["vault"]), str(x["note"]), x["line"]))
    return {"state": state, "reason": reason, "holds": ordered(holds), "replaced": ordered(replaced),
            "unconfirmed": ordered(unconfirmed), "problems": list(problems)}


def from_raw(texts, day, words):
    """Reads the results of `search`, `read` and `links`, in any order."""
    rows, ids, replaced, contradicted, files, writers, checksums, problems = {}, {}, {}, {}, {}, {}, {}, []

    def note(facts, at, value):
        """Every answer must say the same of one thing."""
        if facts.setdefault(at, value) != value:
            problems.append("%s: told both %s and %s" % (at, facts[at], value))

    def whole(loc):
        note(checksums, (loc["vault"], loc["note"]), loc["checksum"])

    def seen(loc):
        at = loc["vault"], loc["note"], loc["lines"][0]
        whole(loc)
        note(ids, at, loc["line_id"])
        return at

    for text in texts:
        body = json.loads(text)
        for hit in body.get("hits", []):
            if "line_id" in hit["loc"]:
                at = seen(hit["loc"])
                if "text" in hit:
                    note(rows, at, "\n".join(hit["text"]))
                if "superseded_by" in hit:
                    note(replaced, at, [seen(x) for x in hit["superseded_by"]])
        if "text" in body:
            loc = body["loc"]
            whole(loc)
            for number, row in enumerate(body["text"].removesuffix("\n").split("\n"), loc.get("lines", [1])[0]):
                note(rows, (loc["vault"], loc["note"], number), row)
            for item in body.get("superseded", []):
                note(replaced, (loc["vault"], loc["note"], item["line"]), [seen(x) for x in item["by"]])
            for line in body.get("lines", []):
                seen(line["loc"])
        for edge in body.get("edges", []):
            at = seen(edge["from"])
            note(writers, at, edge["by"]["actor"])
            whole(edge["to"])
            if edge["name"] == "src":
                note(files, at, "%(vault)s:%(note)s" % edge["to"])
            elif edge["name"] == "contradicts":
                contradicted.setdefault(seen(edge["to"]), []).append(at)

    def parsed(at):
        found = LINE.match(rows.get(at, ""))
        return found if found and found["day"] <= day else None

    def cite(at):
        found, line_id = parsed(at), ids.get(at)
        if line_id != hashlib.sha256(rows.get(at, "")[2:].encode()).hexdigest()[:12]:   # contract 4.4
            problems.append("%s: its id %s is not that of its text" % (at, line_id))
        return dict(zip(CITED, (*at, line_id, checksums.get(at[:2]), rows.get(at), writers.get(at), files.get(at),
                                found and found["at"])))

    # every history that a line with the words belongs to, to its end
    ends, old, new, done = set(), set(), set(), set()
    todo = [at for at, row in rows.items() if parsed(at) and all(w in row.lower() for w in words)]
    while todo:
        at = todo.pop()
        if at in done:
            continue
        done.add(at)
        by = replaced.get(at, [])
        doubtful = [x for x in by if parsed(x) and parsed(x)["provenance"] != "stated"]
        todo += by
        if doubtful:
            old.add(at)
            new.update(doubtful)
        elif not by:
            ends.add(at)
            todo += contradicted.get(at, [])
    holds = ends - new
    if old:
        state = "unknown", "unconfirmed_replacement"
    elif len(holds) > 1:
        state = "disputed", "contradiction" if holds & set(contradicted) else "no_replacement"
    else:
        state = ("current", None) if holds else ("unknown", "no_evidence")
    cited = [[cite(at) for at in lines] for lines in (holds, old, new)]
    return finding(*state, *cited, problems)


def from_answer(text, claims_only=False):
    """Reads what the client printed, in its full form or a shorter one. `claims_only` is for the
    shortcut that gives claims and no state: its reader has only their number to go by."""
    answer = json.loads(text)

    def cite(x):
        where, line_id = x["id"].split("#^")
        vault, note = where.split(":", 1)
        source = x["sources"][0]
        file = source.get("file")
        return dict(zip(CITED, (vault, note, x["line"], line_id, x["checksum"], x["quote"], x["by"]["actor"],
                                "%(vault)s:%(note)s" % file if isinstance(file, dict) else file, source.get("at"))))
    holds = [cite(x) for x in answer.get("current", [])]
    replaced = [cite(x) for x in answer.get("previous", []) if x["ended"]["how"] == "unconfirmed replacement"]
    unconfirmed = [cite(x) for x in answer.get("unconfirmed", [])]
    if claims_only:
        state, reason = {0: "unknown", 1: "current"}.get(len(holds), "disputed"), None
    else:
        state, reason = answer.get("state", "not given"), answer.get("reason")
    return finding(state, reason, holds, replaced, unconfirmed)


def differences(key, found):
    """What is wrong, in words. Empty when the state, its reason and every cited line agree."""
    want, out = finding(**key), list(found["problems"])
    for name in ("state", "reason"):
        if found[name] != want[name]:
            out.append("%s is %s, not %s" % (name, found[name], want[name]))
    for name in LINES:
        lost = [x for x in want[name] if x not in found[name]]
        extra = [x for x in found[name] if x not in want[name]]
        out += ["%s: %s line %d %s" % (name, x["note"], x["line"], what)
                for what, lines in (("is missing or wrongly cited", lost), ("should not be there", extra))
                for x in lines]
    return out
