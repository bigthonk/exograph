"""Works out the answer from what the model was given, and nothing else, and compares it with
the key. A route that fails here has no savings.

Two readers: one of raw results, one of the current-answer JSON in its full or short form.
Both give the state, the lines that hold, and the lines between which the record is open, each
with what must be cited: place, line id, note checksum, exact text, writer, and the source with
its file and message.
"""
import json
import re

CITED = ("vault", "note", "line", "line_id", "checksum", "quote", "actor", "source", "at")
LINE = re.compile(r"- \[(?P<category>[\w-]+)\] .*#(?P<provenance>stated|inferred|hunch) "
                  r"\(by:(?P<by>[\w-]+)@[0-9a-f]{8} [0-9-]+\) src:\[\[[^\]]+\]\] @(?P<at>m\d+) "
                  r"\((?P<day>[0-9-]+)\)$")


def finding(state, holds, open_=()):
    order = lambda lines: sorted(lines, key=lambda x: (str(x["vault"]), str(x["note"]), x["line"]))  # noqa: E731
    return {"state": state, "holds": order(holds), "open": order(open_)}


def from_raw(texts, day, words):
    """Reads the results of `search`, `read` and `links`, in any order."""
    rows, ids, replaced, contradicted, files, writers = {}, {}, {}, {}, {}, {}

    def seen(loc):
        ids[loc["vault"], loc["note"], loc["lines"][0]] = loc["line_id"], loc["checksum"]
        return loc["vault"], loc["note"], loc["lines"][0]

    for text in texts:
        body = json.loads(text)
        for hit in body.get("hits", []):
            if "line_id" in hit["loc"]:
                at = seen(hit["loc"])
                if "text" in hit:
                    rows[at], = hit["text"]
                if "superseded_by" in hit:
                    replaced[at] = [seen(x) for x in hit["superseded_by"]]
        if "text" in body:
            loc = body["loc"]
            for number, row in enumerate(body["text"].removesuffix("\n").split("\n"), loc.get("lines", [1])[0]):
                rows[loc["vault"], loc["note"], number] = row
            for item in body.get("superseded", []):
                replaced[loc["vault"], loc["note"], item["line"]] = [seen(x) for x in item["by"]]
            for line in body.get("lines", []):
                seen(line["loc"])
        for edge in body.get("edges", []):
            at = seen(edge["from"])
            writers[at] = edge["by"]["actor"]
            if edge["name"] == "src":
                files[at] = edge["to"]["note"]
            elif edge["name"] == "contradicts":
                contradicted.setdefault(seen(edge["to"]), []).append(at)

    def parsed(at):
        found = LINE.match(rows.get(at, ""))
        return found if found and found["day"] <= day else None

    def cite(at):
        found, (line_id, checksum) = parsed(at), ids.get(at, (None, None))
        return dict(zip(CITED, (*at, line_id, checksum, rows.get(at), writers.get(at), files.get(at),
                                found and found["at"])))

    # every history that a line with the words belongs to, to its end
    ends, todo, done = {}, [at for at, row in rows.items() if parsed(at) and all(w in row.lower() for w in words)], set()
    while todo:
        at = todo.pop()
        if at in done:
            continue
        done.add(at)
        by = replaced.get(at, [])
        todo += by
        for other in by:
            if parsed(other) and parsed(other)["provenance"] != "stated":
                ends.setdefault(at, []).append(other)   # replaced, and nobody confirmed it
        if not by:
            ends.setdefault(at, [])
            todo += contradicted.get(at, [])
    open_ = {at for old, new in ends.items() for at in ([old] + new if new else [])}
    holds = [at for at in ends if at not in open_]
    if open_:
        return finding("unknown", map(cite, holds), map(cite, open_))
    state = {0: "unknown", 1: "current"}.get(len(holds), "disputed")
    return finding(state, map(cite, holds))


def from_answer(text):
    """Reads what the client printed, in its full form or a shorter one. With no `state`, as in a
    form that gives only claims, a reader has only their number to go by."""
    answer = json.loads(text)

    def cite(x):
        where, line_id = x["id"].split("#^")
        vault, note = where.split(":", 1)
        source = x["sources"][0]
        file = source.get("file")
        return dict(zip(CITED, (vault, note, x["line"], line_id, x["checksum"], x["quote"], x["by"]["actor"],
                                file["note"] if isinstance(file, dict) else file and file.split(":", 1)[1],
                                source.get("at"))))
    holds = [cite(x) for x in answer.get("current", [])]
    open_ = [cite(x) for x in answer.get("unconfirmed", [])] + [
        cite(x) for x in answer.get("previous", []) if x["ended"]["how"] == "unconfirmed replacement"]
    state = answer.get("state") or {0: "unknown", 1: "current"}.get(len(holds), "disputed")
    if state == "disputed" and len(holds) < 2 or state == "current" and len(holds) != 1:
        state += ", with %d lines" % len(holds)
    return finding(state, holds, open_)


def differences(key, found):
    """What is wrong, in words. Empty when the state, every cited line and what is open agree."""
    want, out = finding(key["state"], key["holds"], key["open"]), []
    if found["state"] != want["state"]:
        out.append("state is %s, not %s" % (found["state"], want["state"]))
    for name in ("holds", "open"):
        lost = [x for x in want[name] if x not in found[name]]
        extra = [x for x in found[name] if x not in want[name]]
        out += ["%s: %s line %d %s" % (name, x["note"], x["line"], what)
                for what, lines in (("is missing or wrongly cited", lost), ("should not be there", extra))
                for x in lines]
    return out
