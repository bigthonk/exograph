#!/usr/bin/env python3
"""Checks what an assistant proposes to remember, and shows it. It never writes.

    python3 examples/dev-memory/check.py <<< '{"note": ...}'

The proposal comes on standard input, so nothing private lands in the checkout. The preview
goes to standard output with the `save.py` command that writes it, for after the person said
yes to the preview. Exits 1 when capture is off or something does not hold."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import unicodedata

from memory import (OWN_WORD, RELATED, REPO, RESULT, REVIEWS, Session, Stop, WHOLE_COMMIT, category, claim, holds, kind,
                    linked, load, parted, place, private, shown, spot, standing)

FIELDS = {"note", "title", "claims", "read_not_cited"}
CLAIM = {"category", "provenance", "text", "date", "sources", "code", "unsourced", "supersedes", "related", "because"}
RESERVED = ("supersedes", "superseded", "endorsed", "contradiction", "linked", "not_linked")
SPARE = re.compile(r"#(?:stated|inferred|hunch)\b|\(by:|src:|code://|@effective|\(unsourced|\(reason:|#\^|see " + RELATED + r"(?!\S)")
NEAR = 3
APPEND = json.loads((REPO / "docs/contract/tools-v2.json").read_text(encoding="utf-8"))


def fits(schema, value, name="note_append"):
    """Stops on what the contract's schema of the call does not take, before anybody approves it."""
    if "$ref" in schema:
        schema = APPEND["$defs"][schema["$ref"].rsplit("/", 1)[1]]
    kind = {"object": dict, "array": list, "string": str}.get(schema.get("type"), object)
    good = isinstance(value, kind) and value in schema.get("enum", [value])
    if good and isinstance(value, str):
        good = (schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value))
                and re.search(schema.get("pattern", ""), value))
    if good and isinstance(value, list):
        good = len(value) <= schema.get("maxItems", len(value))
    if not good:
        raise Stop("%s cannot be %s" % (name, json.dumps(value, ensure_ascii=False)[:80]))
    if isinstance(value, dict):
        for key, part in value.items():
            fits(schema["properties"][key], part, key)
    for part in value if isinstance(value, list) else ():
        fits(schema["items"], part, name)


def destination(path):
    """A path note_append may write to. (The server also refuses look-alikes of `sources`.)"""
    parts = path.split("/")
    if (unicodedata.normalize("NFKC", parts[0]).casefold() == "sources" and len(parts) > 1
            or any(part in ("", ".", "..") or part[0] in ".-" for part in parts)):
        raise Stop("note cannot be %r: notes go in no sources/ or hidden folder" % path)
    if path.casefold() == REVIEWS:
        raise Stop("note cannot be %r: it is for the answers of links.py" % path)
    return path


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
    """The place cited must hold the words taken from it. Returns the citation, how the preview shows
    it, the text of that place, and which version of the source this was."""
    take(cited, {"title", "at", "quote"}, what + ": a source")
    title, quote = words(cited, "title", what), words(cited, "quote", what + ": a source")
    note = memory.note(vault, title)
    if note is None or not note["path"].startswith("sources/"):
        raise Stop("%s: %s has no source %r. One in another vault cannot be cited from here" % (what, vault, title))
    text, at = note["text"], words(cited, "at", what + ": a source") if "at" in cited else None
    if at:
        text = [line for line in text if line.startswith(at + " ")]
        if len(text) != 1:
            raise Stop("%s: %r has no one message %s" % (what, title, at))
    if not holds("\n".join(text), quote):
        raise Stop("%s: %r does not say %r there" % (what, title, quote))
    return dict({"title": title}, **({"at": at} if at else {})), "%s%s: \u201c%s\u201d" % (
        title, spot(at), quote), "\n".join(text), (note["path"], note["checksum"])


def evidence(memory, cited, head, what):
    """The pinned code must exist and hold the passage said to support the claim."""
    take(cited, {"target", "shows", "commit"}, what + ": code")
    target, passage = words(cited, "target", what), words(cited, "shows", what + ": code")
    commit = cited.get("commit", head)
    if not isinstance(commit, str) or not WHOLE_COMMIT.fullmatch(commit):
        raise Stop("%s: pin %s to a whole commit id" % (what, target))
    code = None if re.search(r"\s", target) else memory.code(target, commit)
    if code is None:
        raise Stop("%s: %s has no %s at %s" % (what, memory.repo, target, commit[:12]))
    if not any(holds(line, passage) for line in code["text"].splitlines()):
        raise Stop("%s: no line of %s holds %r. Copy it exactly from one line, or leave the code out"
                   % (what, target, passage))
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


def recorded(memory, vault, note, text):
    """The lines that already say this in the vault, and lines close enough to compare. For a
    shared vault only its own lines are looked at: the preview may be read by others."""
    same, near = [], []
    mine = claim(text)
    hits = memory.must("search", query=text, scope=["notes"], vault=None if private(vault) else [vault], limit=50,
                       verbosity="detailed")
    if any(hits.get(k) for k in ("partial", "unindexed", "cut")) or (hits["more"] and hits.get("match") != "partial"):
        raise Stop("Could not look at every line that might say this already. Nothing was checked.")
    # The search can lag behind a write. The destination itself cannot.
    lines = [dict(h["line"], text=h["text"][0]) for h in hits["hits"] if h.get("line")] + (note["lines"] if note else [])
    for line in lines:
        # A reviewer's link quotes no claim of its own. A reason is no part of what is compared.
        if not standing(line) or line["loc"]["note"] == REVIEWS:
            continue
        if line["loc"]["vault"] == vault and parted(claim(line["text"]))[0] == mine:
            same += [line] if line["loc"] not in [s["loc"] for s in same] else []
        elif line["loc"] not in [n["loc"] for n in near]:
            near.append(line)
    return same, near[:NEAR]


def repeats(line, item, because):
    """Whether a recorded line already keeps all that a claim of the same words would, so that
    nothing is lost when it is dropped. The preview names code and related links that it lacks."""
    valid = line.get("valid") or {}
    since = valid.get("from", "")
    # A claim has no end, and holds from its date. For one without a date, any day until today will do.
    holds_then = "to" not in valid and (since == line.get("date") == item["date"] if "date" in item else
                                        since <= datetime.date.today().isoformat())
    return (holds_then and category(line) == item["category"].strip() and line["provenance"] == item["provenance"].strip()
            and parted(claim(line["text"]))[1] == because and (line.get("unsourced") or "") == item.get("unsourced", "").strip()
            and {(s["title"].strip(), s.get("at", "").strip() or None) for s in item.get("sources", ())} <= {(s["target"], s.get("at")) for s in line["sources"]})


def missing(sort, label, because, sources, code):
    """What a later reader of this line will look for in vain."""
    if sort in ("decision", "rule") and label == "stated" and not because:
        yield "the reason. The line will not say why"
    if label == "stated" and not sources:
        yield "a source. No version of one can be named, and the line rests on the person's word"
    if sort == RESULT and not code:
        yield "the code revision this is the result for"


def check(memory, proposal, vault):
    """The note_append arguments, the preview and the version of each source cited, or a Stop that
    names what does not hold."""
    take(proposal, FIELDS, "A proposal")
    path = destination(words(proposal, "note", "A proposal"))
    claims = listed(proposal, "claims", "A proposal")
    if not 1 <= len(claims) <= 10:
        raise Stop("Propose one to ten claims")
    memory.writable(vault)
    head, note = memory.head(), memory.note(vault, path)
    if note and note["path"] != path:
        raise Stop("%r is a title. Give the path %s" % (path, note["path"]))
    lines, observations, cited_paths, said, gone, versions = [], [], set(), set(), set(), {}
    for number, item in enumerate(claims, 1):
        what = "Claim %d" % number
        take(item, CLAIM, what)
        text, sort, label = (words(item, k, what) for k in ("text", "category", "provenance"))
        because = words(item, "because", what) if "because" in item else None
        if SPARE.search(text) or SPARE.search(because or ""):
            raise Stop("%s: leave labels, stamps, citations, anchors, reasons and related links out of the text" % what)
        if sort in RESERVED:
            raise Stop("%s: %r is for replacing or reviewing a line" % (what, sort))
        sources = [source(memory, vault, s, what) for s in listed(item, "sources", what)]
        code = [evidence(memory, c, head, what) for c in listed(item, "code", what)]
        own = words(item, "unsourced", what) if "unsourced" in item else None
        if not (sources or code or own):
            raise Stop("%s has no evidence" % what)
        if own and (sources or label != "stated" or sort not in OWN_WORD):
            raise Stop("%s: unsourced is for a decision, rule or reason the person stated, with no source" % what)
        if own and re.search(r"[()\[\]]", own):
            raise Stop("%s: unsourced says where it was said, without brackets" % what)
        if label == "stated" and not (sources or own):
            raise Stop("%s: code shows behavior and states nothing. Use inferred" % what)
        if sort == RESULT and label != "stated":
            raise Stop("%s: a result is what a program printed: stated, with its saved output as the source. "
                       "What you conclude from it is a finding" % what)
        if because and (label != "stated" or sort not in ("decision", "rule")):
            raise Stop("%s: because is the reason a person gave for their decision or rule. A guess at it is a claim "
                       "of its own, inferred" % what)
        if because and sources and not any(holds(there, because) for _, _, there, _ in sources):
            raise Stop("%s: no place it cites gives the reason %r. Copy it exactly, or leave it out" % (what, because))
        related = [r for r in listed(item, "related", what)]
        if not all(isinstance(r, str) and re.fullmatch(RELATED, r) for r in related):
            raise Stop("%s: related takes the full URL of a GitHub issue, pull request or commit" % what)
        cited_paths |= {c["path"] for c in code} | {n for c, _, _, (path, _) in sources for n in (path, c["title"])}
        old = replaced(memory, vault, item["supersedes"], what) if "supersedes" in item else None
        if claim(text) in said or (old and old["loc"]["line_id"] in gone):
            raise Stop("%s says or replaces the same as an earlier claim of this proposal" % what)
        said.add(claim(text))
        gone |= {old["loc"]["line_id"]} if old else set()
        same, near = recorded(memory, vault, note, text)
        others = [s for s in same if old and s["loc"]["line_id"] != old["loc"]["line_id"]]
        if others:
            raise Stop("%s is recorded already at %s. Say instead why the older line no longer holds"
                       % (what, place(others[0]["loc"])))
        if same and not old:
            alike = [s for s in same if repeats(s, item, because)]
            if not alike:
                raise Stop("%s is recorded already at %s, as another kind of line or with another reason, source or day. "
                           "Replace that line if this one is right" % (what, place(same[0]["loc"])))
            lines.append("  Already recorded at %s" % place(alike[0]["loc"]))
            lines += ["    which does not cite " + c["anchor"] for c in code
                      if c["anchor"] not in [a["anchor"] for a in alike[0]["anchors"]]]
            lines += ["    which does not name " + r for r in related if r not in linked(alike[0]["text"])]
            continue
        if (old and old["provenance"] == "stated" and category(old) in OWN_WORD + (None,)
                and not (label == "stated" and sort in OWN_WORD)):
            raise Stop("%s: %s is a person's decision, rule or reason, or may be one, so only another replaces it. "
                       "Save what you found beside it" % (what, place(old["loc"])))
        full = " ".join([text] + (["(reason: %s)" % because] if because else [])
                        + [c["anchor"] for c in code] + ["see " + r for r in related]
                        + (["replaces [[%s#^%s]] as %s" % (old["loc"]["note"], old["loc"]["line_id"], sort)] if old else []))
        if len(full) > 2000:
            raise Stop("%s is over 2000 characters with its anchors" % what)
        sent = {"category": "supersedes" if old else sort, "text": full, "provenance": label}
        cites = [s[0] for n, s in enumerate(sources) if s[0] not in [t[0] for t in sources[:n]]]   # two quotes, one source
        versions.update(version for _, _, _, version in sources)
        sent.update({"sources": cites} if cites else {})
        sent.update({"unsourced": own} if own else {})
        sent.update({"date": item["date"]} if "date" in item else {})
        observations.append(sent)
        lines.append("  [%s] %s  (%s)" % (sent["category"], text, label))
        lines.append("    is        " + kind(sort, label))
        lines += ["    because   " + because] if because else []
        lines += ["    says      " + s for _, s, _, _ in sources]
        lines += ["    says      the person: %s" % own] if own else []
        for c in code:
            span = ":%d-%d" % tuple(c["lines"]) if c["lines"] else ""
            lines.append("    shows     %s%s at %s: %s" % (c["path"], span, c["commit"][:12], c["passage"]))
            citing = [loc for loc in c["cited_by"] if private(vault) or loc["vault"] == vault]
            lines += ["    also cited by " + place(loc) for loc in citing[:NEAR]]
        lines += ["    dated     %s" % item["date"]] if "date" in item else []
        lines += ["    related   " + r for r in related]
        lines += ["    replaces  %s: %s" % (place(old["loc"]), claim(old["text"]))] if old else []
        lines += ["    compare   %s: %s" % (place(n["loc"]), claim(n["text"])) for n in near]
        lines += ["    missing   " + m for m in missing(sort, label, because, sources, code)]
    unused = listed(proposal, "read_not_cited", "A proposal")
    if not all(isinstance(p, str) for p in unused):
        raise Stop("read_not_cited is a list of paths")
    both = cited_paths & {p.split("#")[0] for p in unused}
    if both:
        raise Stop("%s is both cited and not cited" % ", ".join(sorted(both)))
    if not private(vault):
        # What was read may be private. Others see only names of files of the project.
        named = [p for p in (p.split("#")[0] for p in unused) if memory.is_file(p, head)]
        unused = named + ["and %d not shown here" % (len(unused) - len(named))] * (len(named) < len(unused))
    args = {"vault": vault, "note": path, "observations": observations}
    if note:
        args["expected_checksum"] = note["checksum"]
    else:
        args["title"] = words(proposal, "title", "A new note")
    if not observations:
        return None, lines, unused, {}
    fits(APPEND["tools"]["note_append"]["inputSchema"], args)
    return args, lines, unused, versions


def which(path, there):
    """Which directory a memory is, from its real path and what the system says is there."""
    return [path, there.st_dev, there.st_ino]


def stored(sent, stamp, day):
    """The line that the server writes for one observation (contract 4.2)."""
    cites = "".join(" src:[[%s]]%s" % (s["title"], spot(s.get("at"))) for s in sent.get("sources", ()))
    own = " (unsourced - owner fiat, %s)" % sent["unsourced"] if "unsourced" in sent else ""
    return "- [%s] %s #%s %s%s%s (%s)" % (sent["category"], sent["text"], sent["provenance"], stamp, cites, own, sent.get("date", day))


def token(config, proposal, args, versions, directory=None):
    """Names one approved write: this proposal and the lines it makes, resting on these versions of
    its sources, by this person's assistant, into this very memory."""
    if directory is None:
        path = os.path.realpath(config["root"])
        try:
            directory = which(path, os.stat(path))
        except OSError:
            raise Stop("The memory at root cannot be read.") from None
    bound = directory + [config["project"], config["person"], config["agent"], proposal, args, versions]
    return hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()[:16]


def preview(config, vault, proposal, args, lines, unused, versions, options=""):
    if args is None:
        return "\n".join(["Nothing new to save."] + lines)
    out = ["Save this to development memory?",
           "  Author    %s > %s" % (config["person"], config["agent"]),
           "  Memory    %s" % (config["root"] if private(vault) else "the one of your opt-in"),
           "  Vault     %s (%s)" % (vault, "private" if private(vault) else "SHARED with everyone who reads it"),
           "  Note      %s%s" % (proposal["note"], ", new: " + args["title"] if "title" in args else ""), ""] + lines
    if unused:
        out += ["", "  Read, and not cited: " + ", ".join(unused)]
    stamp = "(by:%s@<id> <day>)" % config["agent"].split(":")[1]
    out += ["", "Written to the note, word for word. The server fills in <id>, and <day> with the day of the save:", ""]
    out += ["  " + stored(o, stamp, "<day>") for o in args["observations"]]
    out += ["", "The write log keeps when this was saved, how many calls that took, and which versions of the sources the "
            "save was shown:", ""]
    out += ["  %s at %s" % (path, checksum[:19]) for path, checksum in sorted(versions.items())] or ["  None. They cite no source."]
    out += ["", "Nothing else shown here is kept: no quote, passage or comparison, and nothing of what was read and not cited."]
    return "\n".join(out + ["", "Reply save, say what to change, or dismiss. After save, the assistant runs, with this proposal:", "",
                            "python3 examples/dev-memory/save.py %s%s <<< '{...}'" % (token(config, proposal, args, versions), options)])


def opened(description, *more):
    """The options, the opt-in, the vault and the proposal, or a Stop when nothing may be saved."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in more:
        parser.add_argument(name)
    parser.add_argument("--config", help="the opt-in file, if not in the checkout")
    parser.add_argument("--share", metavar="VAULT", help="a shared vault the person named for this save")
    options = parser.parse_args()
    config = load(options.config)
    if config["capture"] != "ask":
        raise Stop("Capture is off for this project.")
    vault = options.share or config["vault"]
    if not options.share and not private(vault):
        raise Stop("The opt-in names a shared vault. Pass --share %s when the person says to share." % vault)
    try:
        return options, config, vault, json.load(sys.stdin)
    except ValueError as why:
        raise Stop("The proposal is not JSON: %s" % why) from None


def main():
    try:
        options, config, vault, proposal = opened(__doc__)
        same = "".join(" --%s %s" % (k, shlex.quote(v)) for k, v in (("config", options.config), ("share", options.share)) if v)
        with Session(config, [config["person"], config["agent"]]) as memory:
            print(shown(preview(config, vault, proposal, *check(memory, proposal, vault), same)))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
