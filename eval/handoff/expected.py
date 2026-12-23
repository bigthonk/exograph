"""What the second agent should answer, worked out without asking the server anything.

Python standard library only. `check_case` says whether a case is fit to be scored, from
its texts alone. `answers` reads the vault's files after the writes and builds, for each
question, the exact citation a right answer gives. A line's id is the SHA-256 of its
bytes (docs/CONTRACT.md 4.4), the bytes are predicted from the case and the contract's
canonical order (4.2), and the author's id is the hash 7.5 gives. No search result, rank
or id returned by `note_append` is used.
"""

import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reader  # noqa: E402
import session  # noqa: E402


def lines_of(case):
    """Every planted line in the order written: (session, note path, line)."""
    return [(s, w["note"], l) for s in case["sessions"] for w in s["writes"] for l in w["lines"]]


def titles(case):
    return {w["note"]: w["title"] for s in case["sessions"] for w in s["writes"] if "title" in w}


def current(keys, case):
    """`keys` with every replaced line followed to the line that holds now."""
    by = {l["replaces"]: l["key"] for _, _, l in lines_of(case) if "replaces" in l}
    out = set()
    for k in keys:
        while k in by:
            k = by[k]
        out.add(k)
    return out


def holding(case, question):
    """The keys of the planted lines that hold every word of the question, by the reader's
    own rule."""
    return [l["key"] for _, _, l in lines_of(case) if reader.holds(verbatim(l), question)]


def verbatim(l):
    """A planted line without what the reader leaves out: links, the stamp and what follows."""
    return "[%s] %s #%s" % (l["category"], l["text"].replace("{replaces}", ""), l["provenance"])


def check_case(case):
    """Problems that make a case unfit: a kind of line the handoff needs is missing, or a
    question has another answer than the one it expects by the reader's own rule. With
    none, a wrong answer should be the server's doing; a case written by hand can still be
    wrong in a way this does not know."""
    problems = []
    lines = lines_of(case)
    by_key = {l["key"]: l for _, _, l in lines}
    # These two stop here: what follows walks from line to line by key.
    if len(by_key) != len(lines):
        return ["a key is used twice"]
    if len(case["sessions"]) < 2:
        return ["one writer session is no handoff"]
    if len({q["id"] for q in case["questions"]}) != len(case["questions"]):
        problems.append("a question id is used twice")
    # Only a [supersedes] line with a pointer replaces another (4.4), and a pointer needs an
    # id the server has already given. This also rules out a line that replaces itself.
    earlier = set()
    for write in (w for s in case["sessions"] for w in s["writes"]):
        for l in write["lines"]:
            if ("replaces" in l) != ("{replaces}" in l["text"]) or "replaces" in l and (
                    l["category"] != "supersedes" or l["replaces"] not in earlier):
                return problems + ["%s: a line that replaces another must be a [supersedes] line with "
                                   "{replaces} in its text and name a line of an earlier write" % l["key"]]
        earlier |= {l["key"] for l in write["lines"]}
    corrections = [l["key"] for w in case["sessions"][-1]["writes"] for l in w["lines"]]
    if len(corrections) != 1 or "replaces" not in by_key[corrections[0]]:
        return problems + ["the last session must write the correction and nothing else"]
    replaced = [l["replaces"] for _, _, l in lines if "replaces" in l]
    if len(set(replaced)) != len(replaced):
        problems.append("a line is replaced twice, so what holds now is not one line")
    if not any(l["provenance"] == "hunch" for l in by_key.values()):
        problems.append("no hunch")
    for category in ("rejected", "next"):
        if not any(l["category"] == category for l in by_key.values()):
            problems.append("no line of category %r" % category)
    if len(case["questions"]) < 5 or not any(not q["expect"] for q in case["questions"]):
        problems.append("fewer than five questions, or none whose answer is unknown")
    if not any(corrections[0] in q["expect"] for q in case["questions"]):
        problems.append("no question asks for the corrected decision")
    # The control asks the same questions of the case without its last session.
    for name, asked_of in (("", case), ("control: ", before_the_correction(case))):
        for q in asked_of["questions"]:
            held = current(holding(asked_of, q["text"]), asked_of)
            if held != set(q["expect"]):
                problems.append("%s%s: the texts answer %r, the case expects %r" % (
                    name, q["id"], sorted(held), sorted(q["expect"])))
            # A search no line answers in full gives the lines with at least half the words (3.2).
            asked = set(reader.words(q["text"]))
            shared = [len(asked & set(reader.words(verbatim(l)))) for _, _, l in lines_of(asked_of)]
            if not q["expect"] and 2 * max(shared) < len(asked):
                problems.append("%s%s: no line holds half of %r, so nothing tempts a wrong answer" % (
                    name, q["id"], sorted(asked)))
    stored = {w for l in by_key.values() for w in reader.words(verbatim(l))}
    for q in case["questions"]:
        absent = set(reader.words(q["text"])) - stored
        if not q["expect"] and absent:
            problems.append("%s: no line holds %r, so nothing tempts a wrong answer" % (q["id"], sorted(absent)))
    return problems


def note_file(root, vault, note):
    with open(os.path.join(root, "vaults", *vault.split("/"), *note.split("/")), "rb") as f:
        return f.read()


def checksum(root, vault, note):
    return "sha256:" + hashlib.sha256(note_file(root, vault, note)).hexdigest()


def author_of(s, case):
    chain = s["for"] + [s["as"]]
    name = s["as"].split(":", 1)[1]
    agent = s["as"].startswith("agent:")
    by = {"kind": case["agents"][name]["kind"] if agent else "human", "actor": s["as"], "chain": chain,
          "owners": {x: case["agents"][x.split(":", 1)[1]]["owner"] for x in chain if x.startswith("agent:")},
          "identity_trust": "local", "harness": "%s %s" % (s["client"]["name"], s["client"]["version"]),
          "harness_trust": "client-reported", "origin": "record"}
    if s.get("model"):
        by.update(model=s["model"], model_trust="client-reported")
    return dict(by, id=session.author_id(by))


def line_id(line):
    """4.4: of a line as the file has it, without its `- ` marker."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def find(text, prefix, suffix, days, what):
    """The one line of a file that is `prefix`, one of `days`, `suffix`: (number, line)."""
    found = [(i + 1, l) for i, l in enumerate(text.split("\n"))
             if l in [prefix + day + suffix for day in days]]
    if len(found) != 1:
        raise RuntimeError("%s: %d lines of the file are %r %s %r" % (
            what, len(found), prefix, " or ".join(sorted(days)), suffix))
    return found[0]


def planted(root, case, days):
    """key -> the citation of that line, from the files under `root`. `days` are the dates
    a line can have been stamped on: one, or two when the writing ran past midnight."""
    vault, note_titles = case["vault"], titles(case)
    sources = {s["title"]: s for s in case["sources"]}
    out = {}
    for s, note, l in lines_of(case):
        by = author_of(s, case)
        text, replaces = l["text"], []
        if "replaces" in l:
            old = out[l["replaces"]]
            text = text.replace("{replaces}", "[[%s#^%s]]" % (note_titles[old["place"]["note"]], old["line_id"]))
            replaces = [{"line_id": old["line_id"], "place": old["place"],
                         "valid": {"from": old["date"], "to": l["date"]}}]
        cited, tail = [], ")"
        for c in l["sources"]:
            source = sources[c["title"]]
            lines = note_file(root, vault, source["path"]).decode().split("\n")
            number, message = next((i + 1, x) for i, x in enumerate(lines) if x.startswith(c["at"] + " "))
            cited.append({"title": c["title"], "at": c["at"], "resolved": True, "place": {
                "vault": vault, "note": source["path"], "lines": [number, number], "text": message,
                "checksum": checksum(root, vault, source["path"])}})
            tail += " src:[[%s]] @%s" % (c["title"], c["at"])
        prefix = "- [%s] %s #%s (by:%s@%s " % (
            l["category"], text, l["provenance"], s["as"].split(":", 1)[1], by["id"])
        number, line = find(note_file(root, vault, note).decode(), prefix, "%s (%s)" % (tail, l["date"]),
                            days, l["key"])
        out[l["key"]] = {
            "line_id": line_id(line), "category": l["category"], "provenance": l["provenance"], "by": by,
            # Valid from its own date (4.2) and still: only lines nothing supersedes are cited.
            "written": line[len(prefix):len(prefix) + 10], "date": l["date"], "valid": {"from": l["date"]},
            "place": {"vault": vault, "note": note, "lines": [number, number], "text": line,
                      "checksum": checksum(root, vault, note)},
            "replaces": replaces, "sources": cited}
    return out


def before_the_correction(case):
    """The case as it was before its last session: its questions then have the answer the
    correction replaced."""
    [last] = [l for w in case["sessions"][-1]["writes"] for l in w["lines"]]
    old = {last["key"]: last["replaces"]}
    return dict(case, sessions=case["sessions"][:-1],
                questions=[dict(q, expect=[old.get(k, k) for k in q["expect"]]) for q in case["questions"]])


def answers(root, case, days):
    """question id -> the citations a right answer gives; empty for the unknown."""
    lines = planted(root, case, days)
    return {q["id"]: [lines[k] for k in q["expect"]] for q in case["questions"]}


def superseded(root, case, days):
    """line id -> the ids of the lines that supersede it, for every planted line."""
    lines = planted(root, case, days)
    out = {l["line_id"]: [] for l in lines.values()}
    for l in lines.values():
        for old in l["replaces"]:
            out[old["line_id"]].append(l["line_id"])
    return {k: sorted(v) for k, v in out.items()}


def hits(root, case, days):
    """question id -> the ids of the lines that hold all its words: `search` promises them."""
    lines = planted(root, case, days)
    return {q["id"]: sorted(lines[k]["line_id"] for k in holding(case, q["text"])) for q in case["questions"]}
