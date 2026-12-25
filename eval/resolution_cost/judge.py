"""Works out the answer from what the model was given, and nothing else, and compares it with
the key. A route that fails here has no savings.

Two readers: one of raw results, one of the current-answer JSON in its full or short form.
Both give the day, the state and its reason, the lines that hold, and the two sides of an open
replacement, each line with all of CITED. What was given must also agree with itself.
"""
import hashlib
import json
import re

CITED = ("vault", "note", "line", "line_id", "checksum", "quote", "provenance", "from", "actor", "chain",
         "sources", "has_source", "to", "ended", "endorsed_by", "contradicts")
UNTOLD = "not told"   # the chain of a writer: only detailed answers of the raw tools give it
LINES = ("holds", "replaced", "unconfirmed")
LINE = re.compile(r"- \[(?P<category>[\w-]+)\] .*#(?P<provenance>stated|inferred|hunch) "
                  r"\(by:(?P<by>[\w-]+)@(?P<author>[0-9a-f]{8}) (?P<written>[0-9-]+)\)"
                  r"(?P<sources>(?: src:\[\[[^\]]+\]\] @m\d+)+) \((?P<from>[0-9-]+)\)$")
SOURCE = re.compile(r"src:\[\[([^\]]+)\]\] @(m\d+)")
POINTER = re.compile(r"\[\[[^\]#]+#\^([0-9a-f]{12})\]\]")


def finding(on, state, reason, holds=(), replaced=(), unconfirmed=(), problems=()):
    """`replaced` was stated and then replaced by a line of `unconfirmed`, which nobody confirmed."""
    def ordered(lines):
        return sorted(lines, key=lambda x: (str(x["vault"]), str(x["note"]), x["line"]))
    return {"on": on, "state": state, "reason": reason, "holds": ordered(holds), "replaced": ordered(replaced),
            "unconfirmed": ordered(unconfirmed), "problems": list(problems)}


def said(row):
    """What the text of a line says of it, in the fields that the tools give it in too."""
    found = LINE.match(row)
    return found and {
        "category": found["category"], "provenance": found["provenance"], "author": found["author"],
        "actor": "agent:" + found["by"], "written": found["written"], "from": found["from"],
        "sources": SOURCE.findall(found["sources"]), "pointers": POINTER.findall(row)}


def told(line):
    """The same of an observation line in a detailed answer."""
    return {"category": line["category"], "provenance": line["provenance"], "author": line["author"]["id"],
            "actor": line["author"]["actor"], "written": line["written"], "from": line["valid"]["from"],
            "sources": [(x["target"], x["at"]) for x in line["sources"] if x["resolved"]],
            "pointers": [x["line_id"] for x in line["pointers"] if x["resolved"]]}


def from_raw(texts, day, words):
    """Reads the results of `search`, `read` and `links`, in any order."""
    rows, ids, replaced, files, writers, chains, checksums = {}, {}, {}, {}, {}, {}, {}
    contradicted, endorsed, observed, supersedes, problems = {}, {}, [], [], []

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

    def by_others(at, locs):
        note(replaced, at, [seen(x) for x in locs])

    def observe(line):
        at = seen(line["loc"])
        observed.append((at, told(line), line["valid"].get("to")))
        note(chains, at, line["author"]["chain"])
        by_others(at, line.get("superseded_by", []))

    for text in texts:
        body = json.loads(text)
        for hit in body.get("hits", []):
            if "line_id" in hit["loc"]:
                at = seen(hit["loc"])
                by_others(at, hit.get("superseded_by", []))
                if "text" in hit:
                    note(rows, at, "\n".join(hit["text"]))
                if "line" in hit:
                    observe(hit["line"])
        if "text" in body:
            loc = body["loc"]
            whole(loc)
            by = {item["line"]: item["by"] for item in body.get("superseded", [])}
            for number, row in enumerate(body["text"].removesuffix("\n").split("\n"), loc.get("lines", [1])[0]):
                at = loc["vault"], loc["note"], number
                note(rows, at, row)
                if said(row):
                    by_others(at, by.get(number, []))
            for line in body.get("lines", []):
                observe(line)
        for edge in body.get("edges", []):
            at = seen(edge["from"])
            note(writers, at, edge["by"]["actor"])
            if edge["name"] == "src":
                whole(edge["to"])
                note(files, at, "%(vault)s:%(note)s" % edge["to"])
            elif edge["name"] == "contradicts":
                contradicted.setdefault(seen(edge["to"]), []).append(at)
            elif edge["name"] == "endorses":
                endorsed.setdefault(seen(edge["to"]), []).append(edge["by"]["actor"])
            elif edge["name"] == "supersedes":
                supersedes.append((at, seen(edge["to"])))

    lines = {at: said(row) for at, row in rows.items() if said(row)}
    for at, line, to in observed:
        if line != lines.get(at):
            problems.append("%s: its text says %s and the answer %s" % (at, lines.get(at), line))
        by = replaced.get(at, [])
        if all(x in lines for x in by) and to != min((lines[x]["from"] for x in by), default=None):
            problems.append("%s: its end %s is not the first day of what replaced it" % (at, to))
    for new, old in supersedes:
        if new not in replaced.get(old, []):
            problems.append("%s: a link says that %s replaces it, and no list does" % (old, new))

    def cite(at):
        line, row = lines.get(at, {}), rows.get(at, "")
        if ids.get(at) != hashlib.sha256(row[2:].encode()).hexdigest()[:12]:   # contract 4.4
            problems.append("%s: its id %s is not that of its text" % (at, ids.get(at)))
        if writers.get(at) != line.get("actor"):
            problems.append("%s: its stamp names %s and its links %s" % (at, line.get("actor"), writers.get(at)))
        doubtful = [lines[x]["from"] for x in replaced.get(at, [])]   # of a cited line, none was stated
        return dict(zip(CITED, (*at, ids.get(at), checksums.get(at[:2]), row, line.get("provenance"), line.get("from"),
                                writers.get(at), chains.get(at, UNTOLD),
                                ["%s, %s, %s" % (*x, files.get(at)) for x in line.get("sources", [])], at in files, None,
                                {"how": "unconfirmed replacement", "on": min(doubtful)} if doubtful else None,
                                endorsed.get(at, []),
                                ["%s:%s#^%s" % (*x[:2], ids[x]) for x in contradicted if at in contradicted[x]])))

    # every history that a line with the words belongs to, to its end
    ends, old, new, done = set(), set(), set(), set()
    todo = [at for at in lines if all(w in rows[at].lower() for w in words)]
    while todo:
        at = todo.pop()
        if at in done or at not in lines or lines[at]["from"] > day:
            continue
        done.add(at)
        by = replaced.get(at, [])
        doubtful = [x for x in by if x in lines and lines[x]["provenance"] != "stated"]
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
    cited = [[cite(at) for at in group] for group in (holds, old, new)]
    return finding(day, *state, *cited, problems)


def from_answer(text, claims_only=False):
    """Reads what the client printed, in its full form or a shorter one. `claims_only` is for the
    shortcut that gives claims and no state: its reader has only their number to go by."""
    answer = json.loads(text)

    def name(file):
        return "%(vault)s:%(note)s" % file if isinstance(file, dict) else file

    def cite(x):
        where, line_id = x["id"].split("#^")
        vault, note = where.split(":", 1)
        return dict(zip(CITED, (
            vault, note, x["line"], line_id, x["checksum"], x["quote"], x.get("provenance"), x.get("from"),
            x["by"]["actor"], x["by"].get("chain"),
            ["%s, %s, %s" % (s["target"], s.get("at"), name(s.get("file"))) for s in x.get("sources", [])],
            x.get("has_source", True),   # the short form says it only where there is none
            x.get("to"), x.get("ended"), x.get("endorsed_by") or [], x.get("contradicts") or [])))
    holds = [cite(x) for x in answer.get("current", [])]
    replaced = [cite(x) for x in answer.get("previous", []) if x["ended"]["how"] == "unconfirmed replacement"]
    unconfirmed = [cite(x) for x in answer.get("unconfirmed", [])]
    ids = [x["id"] for name in ("current", "previous", "upcoming", "unconfirmed", "undated") for x in answer.get(name, [])]
    problems = ["%s is listed more than once" % x for x in sorted(set(ids)) if ids.count(x) > 1]
    # the histories have no such line, and one would leave the answer open
    problems += ["%s is said to be %s" % (x["id"], name) for name in ("upcoming", "undated") for x in answer.get(name, [])]
    if claims_only:
        state, reason = {0: "unknown", 1: "current"}.get(len(holds), "disputed"), None
    else:
        state, reason = answer.get("state", "not given"), answer.get("reason")
    return finding(answer.get("on"), state, reason, holds, replaced, unconfirmed, problems)


def differences(key, found, without_chain=False):
    """What is wrong, in words. Empty when the day, the state, its reason and every cited line agree.
    `without_chain` is for the route that is never told on whose behalf a line was written."""
    want, out = finding(**key), list(found["problems"])
    for name in ("on", "state", "reason"):
        if found[name] != want[name]:
            out.append("%s is %s, not %s" % (name, found[name], want[name]))
    for name in LINES:
        wanted = [{**x, "chain": UNTOLD} if without_chain else x for x in want[name]]
        lost = [x for x in wanted if x not in found[name]]
        extra = [x for x in found[name] if x not in wanted]
        out += ["%s: %s line %d %s" % (name, x["note"], x["line"], what)
                for what, lines in (("is missing or wrongly cited", lost), ("should not be there", extra))
                for x in lines]
    return out
