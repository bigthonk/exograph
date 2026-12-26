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

from memory import RELATED, RESULT, Session, Stop, category, claim, kind, load, parted, place, shown

CODE_LINES = 8
WIDE = 400      # characters of one line of a source or of code


def short(text):
    return text[:WIDE] + ("..." if len(text) > WIDE else "")


def cited_source(memory, line, source, served):
    """What a citation says now, and whether that is the version the line was saved with."""
    name = source["target"] + (" @" + source["at"] if "at" in source else "")
    try:
        note = memory.note(line["loc"]["vault"], source["target"]) if source["resolved"] else None
    except Stop as why:
        return None, ["source    " + name], ["the source %s: it cannot be read whole here (%s)" % (name, why)]
    if note is None:
        return None, ["source    " + name], ["the source %s: nothing here has that name now" % name]
    seen = served.get(note["path"], [])
    out = ["source    %s, %s now at %s" % (name, note["path"], note["checksum"][:19])]
    if not seen:
        state, gap = "says now", ["which version of %s was cited: no save kept one" % name]
    elif len(seen) > 1:
        state, gap = "says now", ["which version of %s was cited: the save was shown %d" % (name, len(seen))]
    elif seen[0] != note["checksum"]:
        state = "says now"
        gap = ["the words of %s as cited: it was at %s then and has changed" % (name, seen[0][:19])]
    else:
        state, gap = "says", []
        out[0] += ", the version the save was shown"
    said = [t for t in note["text"] if "at" in source and t.startswith(source["at"] + " ")]
    if len(said) == 1:
        out.append("%-9s \u201c%s\u201d" % (state, short(said[0])))
    elif "at" in source:
        gap.append("the place %s: the source has no one message of that number" % name)
    else:
        gap.append("the place in %s: the line cites the whole source" % name)
    return note["path"], out, gap


def cited_code(memory, anchor):
    """The code as it was pinned, and how it stands to the code indexed now."""
    state = {"none": "unchanged since", "changed": "has changed since", "gone": "is gone since",
             "unresolved": "cannot be compared here"}[anchor["drift"]]
    out = ["code      %s (%s)" % (anchor["anchor"], state)]
    ok, body = memory.call("read", anchor=anchor["anchor"], max_lines=CODE_LINES)
    if not ok:
        return out, ["the code at %s: that revision cannot be opened here" % anchor["anchor"]]
    out += ["          | " + short(t) for t in body["text"].splitlines()]
    return out + ["          | ..."] * bool(body["truncated"] or body.get("cut")), []


def recalled(memory, line, today):
    """One line with all it rests on, as rows to print."""
    loc, sort, label = line["loc"], category(line), line["provenance"]
    statement, because = parted(claim(line["text"]))
    edges, _ = memory.pages("links", "edges", vault=loc["vault"], note=loc["note"], line_id=loc["line_id"],
                            direction="out", kind=["evidence"])
    served = {}
    for to in (edge["to"] for edge in edges):
        if to.get("vault") == loc["vault"]:
            served.setdefault(to["note"], []).append(to["checksum"])
    cites, gaps, cited = [], [], set()
    for source in line["sources"]:
        path, out, gap = cited_source(memory, line, source, served)
        cites, gaps = cites + out, gaps + gap
        cited.add(path)
    for anchor in line["anchors"]:
        out, gap = cited_code(memory, anchor)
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
    if valid.get("from", "") > today:
        rows.append("  from      %s, so not yet" % valid["from"])
    by = ", by " + " and ".join(place(b) for b in line.get("superseded_by") or []) if line.get("superseded_by") else ""
    if by or valid.get("to"):
        rows.append("  %s  %s%s" % ("replaced" if by else "until   ", valid.get("to", "on a day not recorded"), by))
    others = sorted({(to["note"], to["vault"]) if "note" in to else (to.get("path", to.get("commit", "")), to["repo"])
                     for to in (e["to"] for e in edges)
                     if not (to.get("vault") == loc["vault"] and to.get("note") in cited)})
    rows += ["  shown     %s (%s) to the session that saved this. The line does not cite it: no support" % o for o in others]
    return rows + ["  missing   " + g for g in gaps]


def over(line, today):
    """Whether a line has stopped holding. One replaced from a later day still holds."""
    to = (line.get("valid") or {}).get("to")
    return to <= today if to else bool(line.get("superseded_by"))


def recall(memory, vault, path, today):
    note = memory.note(vault, path)
    if note is None:
        raise Stop("%s has no note %s that this session may read." % (vault, path))
    out = ["%s / %s, read by %s" % (vault, note["path"], " > ".join(memory.chain))]
    for title, wanted in (("Holds now", False), ("Replaced or over, and kept", True)):
        lines = [line for line in note["lines"] if over(line, today) == wanted]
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
