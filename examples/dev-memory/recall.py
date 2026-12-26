#!/usr/bin/env python3
"""Shows why, for a session that has only the memory: whose word each line of a note is, the
reason, what it rests on at which version, and what is not recorded. It never writes.

    python3 examples/dev-memory/recall.py decisions/overview.md [--vault team/map]

It reads as the person and agent of the opt-in, so it shows only what they may read. Capture may
be off. What it shows is information: it approves nothing and permits no deployment."""
import argparse
import datetime
import re
import sys

from memory import RELATED, RESULT, Session, Stop, category, claim, kind, later, load, over, parted, place, shown, spot

CODE_LINES = 8
WIDE = 400      # characters of one line of a source or of code


def short(text):
    return text[:WIDE] + ("..." if len(text) > WIDE else "")


def cited_source(memory, line, source, served):
    """What a citation says now, and whether that is the version the line was saved with."""
    name = source["target"] + spot(source.get("at"))
    try:
        note = memory.note(line["loc"]["vault"], source["target"]) if source["resolved"] else None
    except Stop as why:
        return None, ["source    " + name], ["the source %s: it cannot be read whole here (%s)" % (name, why)]
    if note is None:
        return None, ["source    " + name], ["the source %s: nothing here has that name now" % name]
    seen = served.get(note["path"], [])
    out = ["source    %s, %s now at %s" % (name, note["path"], note["checksum"][:19])]
    if "write_id" not in line:
        state, gap = "says now", ["which version of %s this was: no save of this line is recorded" % name]
    elif not seen:
        state, gap = "says now", ["which version of %s this was: the session that saved this was shown none" % name]
    elif len(seen) > 1:
        state, gap = "says now", ["which version of %s this was: the session that saved this was shown %d" % (name, len(seen))]
    elif seen[0] != note["checksum"]:
        state = "says now"
        gap = ["the words of %s at %s, the version the session that saved this was shown" % (name, seen[0][:19])]
    else:
        state, gap = "says", []
        out[0] += ", the version the session that saved this was shown"
    said = [t for t in note["text"] if "at" in source and t.startswith(source["at"] + " ")]
    if len(said) == 1:
        out.append("%-9s \u201c%s\u201d" % (state, short(said[0])))
    elif "at" in source:
        gap.append("the place %s: the source has no one message of that number" % name)
    else:
        gap.append("the place in %s: the line cites the whole source" % name)
    return note["path"], out, gap


def cited_code(memory, anchor):
    """The code as it was pinned, how it stands to the code indexed now, and which lines it is."""
    state = {"none": "unchanged since", "changed": "has changed since", "gone": "is gone since",
             "unresolved": "cannot be compared here"}[anchor["drift"]]
    out = ["code      %s (%s)" % (anchor["anchor"], state)]
    ok, body = memory.call("read", anchor=anchor["anchor"], max_lines=CODE_LINES)
    if not ok:
        return out, ["the code at %s: that revision cannot be opened here" % anchor["anchor"]], None
    out += ["          | " + short(t) for t in body["text"].splitlines()]
    span, rest = body["loc"].get("lines"), body.get("next")
    return (out + ["          | ..."] * bool(body["truncated"] or body.get("cut")), [],
            dict(body["loc"], lines=[span[0], rest[1] if rest else span[1]]) if span else body["loc"])


def linked(memory, loc):
    """What a line cites in code, and what the session that saved it was shown. Two lines of a note
    with the same words have one id, so only the edges of this one's place are taken."""
    edges, _ = memory.pages("links", "edges", vault=loc["vault"], note=loc["note"], line_id=loc["line_id"],
                            direction="out", kind=["anchor", "evidence"])
    ends = {"anchor": [], "evidence": []}
    for edge in edges:
        if edge["from"]["lines"] == loc["lines"]:
            ends[edge["kind"]].append(edge["to"])
    return ends["anchor"], ends["evidence"]


def covers(cited, to):
    """Whether a place that was shown is in one that the line cites."""
    if any(cited.get(k) != to.get(k) for k in ("repo", "path", "commit")):
        return False
    mine, other = cited.get("lines"), to.get("lines")
    return "path" not in to or not (mine or "symbol" in cited) or bool(mine and other and mine[0] <= other[0] and other[1] <= mine[1])


def named(to):
    """How a place that was shown is printed."""
    if "note" in to:
        return "%s (%s)" % (to["note"], to["vault"])
    part = "#" + to["symbol"] if "symbol" in to else "#L%d-L%d" % tuple(to["lines"]) if "lines" in to else ""
    return "%s%s at %s (%s)" % (to.get("path", "the commit"), part, to["commit"][:12], to["repo"])


def recalled(memory, line, today):
    """One line with all it rests on, as rows to print."""
    loc, sort, label = line["loc"], category(line), line["provenance"]
    statement, because = parted(claim(line["text"]))
    code, shown_then = linked(memory, loc)
    served = {}
    for to in shown_then:
        if to.get("vault") == loc["vault"]:
            served.setdefault(to["note"], []).append(to["checksum"])
    cites, gaps, cited = [], [], set()
    for source in line["sources"]:
        path, out, gap = cited_source(memory, line, source, served)
        cites, gaps = cites + out, gaps + gap
        cited.add(path)
    for anchor in line["anchors"]:
        out, gap, span = cited_code(memory, anchor)
        code += [span] if span else []
        cites, gaps = cites + out, gaps + gap
    if label == "stated" and sort in ("decision", "rule") and not because:
        gaps.insert(0, "the reason")
    if "unsourced" in line:
        cites.append("said in   %s, on the word of whoever saved it" % line["unsourced"])
        gaps.append("a source, so no version of one either")
    elif not line["sources"] and not line["anchors"]:
        gaps.append("any evidence")
    if sort == RESULT and not line["anchors"]:
        gaps.append("the code revision this is the result for")
    rows = ["%s  %s" % (place(loc), "[%s]" % line["category"]), "  " + statement, "  is        " + kind(sort, label)]
    rows += ["  because   " + because] if because else []
    author = line["author"]
    rows += ["  " + c for c in cites] + ["  related   " + r for r in re.findall("see (" + RELATED + r")(?!\S)", line["text"])]
    rows.append("  saved by  %s%s" % (" > ".join(author.get("chain") or [author.get("actor", "unknown")]),
                                      ", " + line["written"] if line.get("written") else ", on a day not recorded"))
    rows += ["  replaces  ^%s in %s" % (p["line_id"], p["target"]) + ("" if p["resolved"] else ", which is not there now")
             for p in line["pointers"] if p["type"] == "supersedes"]
    valid = line.get("valid") or {}
    if later(line, today):
        rows.append("  from      %s, so not yet" % valid["from"])
    by = ", by " + " and ".join(place(b) for b in line.get("superseded_by") or []) if line.get("superseded_by") else ""
    if by or valid.get("to"):
        rows.append("  %s  %s%s" % ("replaced" if by else "until   ", valid.get("to", "on a day not recorded"), by))
    others = {named(to) for to in shown_then if not (to.get("vault") == loc["vault"] and to.get("note") in cited)
              and to not in code and not any(covers(c, to) for c in code)}
    rows += ["  shown     %s to the session that saved this. The line does not cite it: no support" % o for o in sorted(others)]
    return rows + ["  missing   " + g for g in gaps]


NOW, LATER, OVER = "Holds now", "From a later day", "Replaced or over, and kept"


def recall(memory, vault, path, today):
    note = memory.note(vault, path)
    if note is None:
        raise Stop("%s has no note %s that this session may read." % (vault, path))
    out = ["%s / %s, read by %s" % (vault, note["path"], " > ".join(memory.chain))]
    for title in (NOW, LATER, OVER):
        lines = [line for line in note["lines"] if title == (OVER if over(line, today) else LATER if later(line, today) else NOW)]
        out += ["", title + ("" if lines else ": nothing")]
        for line in lines:
            out += [""] + ["  " + row for row in recalled(memory, line, today)]
    return "\n".join(out + ["", "What an investigation read before a save is not recorded, unless a line cites it.",
                            "Nothing here approves a change or permits a deployment."])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("note")
    parser.add_argument("--config", help="the opt-in file, if not in the checkout")
    parser.add_argument("--vault", help="the vault of the note, if not the one of the opt-in")
    options = parser.parse_args()
    try:
        config = load(options.config)
        with Session(config, [config["person"], config["agent"]]) as memory:
            print(shown(recall(memory, options.vault or config["vault"], options.note, datetime.date.today().isoformat())))
    except Stop as why:
        sys.exit(shown(str(why)))


if __name__ == "__main__":
    main()
