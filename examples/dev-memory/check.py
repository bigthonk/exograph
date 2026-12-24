#!/usr/bin/env python3
"""Checks what an assistant proposes to remember, and shows it. It never writes.

    python3 examples/dev-memory/check.py <<< '{"note": ...}'

The proposal comes on standard input, so nothing private lands in the checkout. The preview
goes to standard output with the exact `note_append` call. The assistant sends that call
from its own session after the person said yes to the preview. Exits 1 when capture is off
or something does not hold."""
import argparse
import json
import re
import sys

from memory import (REVIEWS, Session, Stop, WHOLE_COMMIT, claim, load, place, private, shown, squeeze, standing)

FIELDS = {"note", "title", "claims", "read_not_cited"}
CLAIM = {"category", "provenance", "text", "date", "sources", "code", "unsourced", "supersedes", "related"}
OWN_WORD = ("decision", "rule", "reason")
RESERVED = ("supersedes", "superseded", "endorsed", "contradiction", "linked", "not_linked")
RELATED = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:(?:issues|pull)/\d+|commit/[0-9a-f]{40})")
SPARE = re.compile(r"#(?:stated|inferred|hunch)\b|\(by:|src:|code://|@effective|\(unsourced|#\^")
NEAR = 3


def take(item, allowed, what):
    if not isinstance(item, dict) or set(item) - allowed:
        raise Stop("%s takes only: %s" % (what, ", ".join(sorted(allowed))))
    return item


def words(item, key, what):
    value = item.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise Stop("%s needs %s, one line of text" % (what, key))
    return value.strip()


def listed(item, key, what):
    value = item.get(key, [])
    if not isinstance(value, list):
        raise Stop("%s: %s is a list" % (what, key))
    return value


def source(memory, vault, cited, what):
    """The place cited must hold the words taken from it."""
    take(cited, {"title", "at", "quote"}, what + ": a source")
    title, quote = words(cited, "title", what), squeeze(words(cited, "quote", what + ": a source"))
    note = memory.note(vault, title)
    if note is None or not note["path"].startswith("sources/"):
        raise Stop("%s: %s has no source %r" % (what, vault, title))
    text = note["text"]
    if "at" in cited:
        text = [line for line in text if line.startswith("%s " % cited["at"])]
        if len(text) != 1:
            raise Stop("%s: %r has no one message %s" % (what, title, cited["at"]))
    if quote not in squeeze(" ".join(text)):
        raise Stop("%s: %r does not say %r there" % (what, title, quote))
    return {k: cited[k] for k in ("title", "at") if k in cited}, "%s%s: \u201c%s\u201d" % (
        title, " @" + cited["at"] if "at" in cited else "", quote)


def evidence(memory, cited, head, what):
    """The pinned code must exist and hold the passage said to support the claim."""
    take(cited, {"target", "shows", "commit"}, what + ": code")
    target, passage = words(cited, "target", what), squeeze(words(cited, "shows", what + ": code"))
    commit = cited.get("commit", head)
    if not isinstance(commit, str) or not WHOLE_COMMIT.fullmatch(commit):
        raise Stop("%s: pin %s to a whole commit id" % (what, target))
    code = None if re.search(r"\s", target) else memory.code(target, commit)
    if code is None:
        raise Stop("%s: %s has no %s at %s" % (what, memory.repo, target, commit[:12]))
    if passage not in squeeze(code["text"]):
        raise Stop("%s: %s does not hold %r. Cite the code that shows it, or leave it out" % (what, target, passage))
    return {"anchor": memory.anchor(target, commit), "path": code["loc"]["path"], "passage": passage,
            "lines": code["loc"].get("lines"), "commit": commit, "cited_by": code["cited_by"]}


def replaced(memory, vault, pointer, what):
    take(pointer, {"note", "line_id"}, what + ": supersedes")
    note = memory.note(vault, words(pointer, "note", what))
    old = [line for line in note["lines"] if line["loc"]["line_id"] == pointer.get("line_id")] if note else []
    if not old:
        raise Stop("%s: the line to supersede is not in %s" % (what, vault))
    if not standing(old[0]):
        raise Stop("%s: that line was superseded already, by %s" % (what, place(old[0]["superseded_by"][0])))
    return old[0]


def recorded(memory, vault, note, item):
    """The line that already says this in the vault, and lines close enough to compare."""
    same, near = None, []
    mine = claim(item["said"]).casefold()
    hits = memory.must("search", query=item["said"], scope=["notes"], limit=50, verbosity="detailed")
    if any(hits.get(k) for k in ("partial", "unindexed", "cut")) or (hits["more"] and hits.get("match") != "partial"):
        raise Stop("Could not look at every line that might say this already. Nothing was checked.")
    # The search can lag behind a write. The destination itself cannot.
    lines = [dict(h["line"], text=h["text"][0]) for h in hits["hits"] if h.get("line")] + (note["lines"] if note else [])
    for line in lines:
        # A reviewer's link quotes no claim of its own.
        if not standing(line) or line["loc"]["note"] == REVIEWS:
            continue
        if line["loc"]["vault"] == vault and claim(line["text"]).casefold() == mine:
            same = same or line
        elif line["loc"] not in [n["loc"] for n in near]:
            near.append(line)
    return same, near[:NEAR]


def check(memory, proposal, vault):
    """The note_append arguments and the preview, or a Stop that names what does not hold."""
    take(proposal, FIELDS, "A proposal")
    path = words(proposal, "note", "A proposal")
    claims = listed(proposal, "claims", "A proposal")
    if not 1 <= len(claims) <= 10:
        raise Stop("Propose one to ten claims")
    memory.writable(vault)
    head, note = memory.head(), memory.note(vault, path)
    if note and note["path"] != path:
        raise Stop("%r is a title. Give the path %s" % (path, note["path"]))
    lines, observations, cited_paths = [], [], set()
    for number, item in enumerate(claims, 1):
        what = "Claim %d" % number
        take(item, CLAIM, what)
        text, category, label = (words(item, k, what) for k in ("text", "category", "provenance"))
        if SPARE.search(text):
            raise Stop("%s: leave labels, stamps, citations and anchors out of the text" % what)
        if category in RESERVED:
            raise Stop("%s: %r is for replacing or reviewing a line" % (what, category))
        sources = [source(memory, vault, s, what) for s in listed(item, "sources", what)]
        code = [evidence(memory, c, head, what) for c in listed(item, "code", what)]
        own = words(item, "unsourced", what) if "unsourced" in item else None
        if not (sources or code or own):
            raise Stop("%s has no evidence" % what)
        if own and (sources or label != "stated" or category not in OWN_WORD):
            raise Stop("%s: unsourced is for a decision, rule or reason the person stated, with no source" % what)
        if label == "stated" and not (sources or own):
            raise Stop("%s: code shows behavior and states nothing. Use inferred" % what)
        related = [r for r in listed(item, "related", what)]
        if not all(isinstance(r, str) and RELATED.fullmatch(r) for r in related):
            raise Stop("%s: related takes the full URL of a GitHub issue, pull request or commit" % what)
        cited_paths |= {c["path"] for c in code}
        old = replaced(memory, vault, item["supersedes"], what) if "supersedes" in item else None
        same, near = recorded(memory, vault, note, {"said": text})
        if same and not old:
            lines.append("  Already recorded at %s" % place(same["loc"]))
            continue
        full = " ".join([text] + [c["anchor"] for c in code] + ["see " + r for r in related]
                        + (["replaces [[%s#^%s]]" % (old["loc"]["note"], old["loc"]["line_id"])] if old else []))
        if len(full) > 2000:
            raise Stop("%s is over 2000 characters with its anchors" % what)
        sent = {"category": "supersedes" if old else category, "text": full, "provenance": label}
        cites = [s for n, (s, _) in enumerate(sources) if s not in [t for t, _ in sources[:n]]]   # two quotes, one source
        sent.update({"sources": cites} if cites else {})
        sent.update({"unsourced": own} if own else {})
        sent.update({"date": item["date"]} if "date" in item else {})
        observations.append(sent)
        lines.append("  [%s] %s  (%s)" % (sent["category"], text, label))
        lines += ["    says      " + s for _, s in sources]
        lines += ["    says      the person: %s" % own] if own else []
        for c in code:
            span = ":%d-%d" % tuple(c["lines"]) if c["lines"] else ""
            lines.append("    shows     %s%s at %s: %s" % (c["path"], span, c["commit"][:12], c["passage"]))
            lines += ["    also cited by " + place(loc) for loc in c["cited_by"][:NEAR]]
        lines += ["    related   " + r for r in related]
        lines += ["    replaces  %s: %s" % (place(old["loc"]), claim(old["text"]))] if old else []
        lines += ["    compare   %s: %s" % (place(n["loc"]), claim(n["text"])) for n in near]
    unused = listed(proposal, "read_not_cited", "A proposal")
    if not all(isinstance(p, str) for p in unused):
        raise Stop("read_not_cited is a list of paths")
    both = cited_paths & {p.split("#")[0] for p in unused}
    if both:
        raise Stop("%s is both cited and not cited" % ", ".join(sorted(both)))
    args = {"vault": vault, "note": path, "observations": observations}
    if note:
        args["expected_checksum"] = note["checksum"]
    else:
        args["title"] = words(proposal, "title", "A new note")
    return (args if observations else None), lines, unused


def preview(config, vault, proposal, args, lines, unused):
    out = ["Save this to development memory?",
           "  Author    %s > %s" % (config["person"], config["agent"]),
           "  Vault     %s (%s)" % (vault, "private" if private(vault) else "SHARED with everyone who reads it"),
           "  Note      %s" % proposal["note"], ""] + lines
    if unused:
        out += ["", "  Read, and not cited: " + ", ".join(unused)]
    if args is None:
        return "\n".join(["Nothing new to save."] + lines)
    return "\n".join(out + ["", "Reply save, say what to change, or dismiss. After save, the assistant sends:", "",
                            "note_append " + json.dumps(args, ensure_ascii=False)])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="the opt-in file, if not in the checkout")
    parser.add_argument("--share", metavar="VAULT", help="a shared vault the person named for this save")
    args = parser.parse_args()
    try:
        config = load(args.config)
        if config["capture"] != "ask":
            raise Stop("Capture is off for this project.")
        vault = args.share or config["vault"]
        if not args.share and not private(vault):
            raise Stop("The opt-in names a shared vault. Pass --share %s when the person says to share." % vault)
        try:
            proposal = json.load(sys.stdin)
        except ValueError as why:
            raise Stop("The proposal is not JSON: %s" % why) from None
        with Session(config, [config["person"], config["agent"]]) as memory:
            print(shown(preview(config, vault, proposal, *check(memory, proposal, vault))))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
