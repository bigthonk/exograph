#!/usr/bin/env python3
"""Checks what an assistant proposes to remember, and shows it. It never writes to any vault or note.

    python3 examples/dev-memory/check.py <<< '{"note": ...}'
    python3 examples/dev-memory/check.py --bind <proposal.json> <<< '{"note": ...}'
    python3 examples/dev-memory/check.py --compare <proposal.json>

The proposal comes on standard input (or from --from), so nothing private lands in the
checkout. --bind writes a local bound proposal file outside the checkout and memory for later
saving or comparison. --compare is read-only on vaults and works even when capture is off;
otherwise exits 1 when capture is off or something does not hold."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import sys
import unicodedata

from memory import (OWN_WORD, RELATED, REPO, RESULT, REVIEWS, Session, Stop, WHOLE_COMMIT, category, claim, holds, kind,
                    linked, load, parted, pinned, place, private, same_dir, shown, spot, standing, which)

FIELDS = {"note", "title", "claims", "read_not_cited"}
CLAIM = {"category", "provenance", "text", "date", "sources", "code", "unsourced", "supersedes", "related", "because"}
RESERVED = ("supersedes", "superseded", "endorsed", "contradiction", "linked", "not_linked")
SPARE = re.compile(r"#(?:stated|inferred|hunch)\b|\(by:|src:|code://|@effective|\(unsourced|\(reason:|#\^|see " + RELATED + r"(?!\S)")
NEAR = 3
BUNDLE_VERSION = 1
BUNDLE_KEYS = {"version", "code", "vault", "project", "author", "directory", "proposal", "args", "revisions"}
UNSAVED_KEYS = {"version", "code", "vault", "project", "author", "proposal", "reason"}
CODE_HEX = re.compile(r"[0-9a-f]{16}")
SHA256_RE = re.compile(r"sha256:[0-9a-f]{64}")
LINE_ID_RE = re.compile(r"[0-9a-f]{12}")
APPEND = json.loads((REPO / "docs/contract/tools-v2.json").read_text(encoding="utf-8"))


def digest(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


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
        title, spot(at), quote), "\n".join(text), {"title": title, "path": note["path"], "checksum": note["checksum"]}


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
    return {"anchor": memory.anchor(target, commit), "target": target, "path": code["loc"]["path"], "passage": passage,
            "lines": code["loc"].get("lines"), "commit": commit, "cited_by": code["cited_by"], "sha256": digest(code["text"])}


def replaced(memory, vault, pointer, what):
    take(pointer, {"note", "line_id"}, what + ": supersedes")
    ref = words(pointer, "note", what)
    note = memory.note(vault, ref)
    old = [line for line in note["lines"] if line["loc"]["line_id"] == pointer.get("line_id")] if note else []
    if not old:
        raise Stop("%s: the line to supersede is not in %s" % (what, vault))
    if not standing(old[0]):
        raise Stop("%s: that line was superseded already, by %s" % (what, place(old[0]["superseded_by"][0])))
    return ref, note, old[0]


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
    """The note_append arguments, the preview and the supporting revisions reviewed, or a Stop that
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
    lines, observations, cited_paths, said, gone = [], [], set(), set(), set()
    source_bindings, source_paths, code_bindings, supersedes_bindings, superseded_paths = {}, {}, {}, {}, {}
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
        cited_paths |= {c["path"] for c in code} | {n for c, _, _, s in sources for n in (s["path"], c["title"])}
        sup_ref, sup_note, old = replaced(memory, vault, item["supersedes"], what) if "supersedes" in item else (None, None, None)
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
        for _, _, _, rev in sources:
            prev = source_paths.get(rev["path"])
            if prev is not None and prev != rev["checksum"]:
                raise Stop("%s changed while the proposal was checked. Try again." % rev["path"])
            source_paths[rev["path"]] = rev["checksum"]
            source_bindings[(rev["title"], rev["path"])] = rev["checksum"]
        for c in code:
            entry = {"target": c["target"], "commit": c["commit"], "path": c["path"],
                     "lines": c["lines"], "sha256": c["sha256"]}
            key = (c["target"], c["commit"])
            if key in code_bindings and code_bindings[key] != entry:
                raise Stop("%s changed while the proposal was checked. Try again." % c["target"])
            code_bindings[key] = entry
        if old:
            prev = superseded_paths.get(sup_note["path"])
            if prev is not None and prev != sup_note["checksum"]:
                raise Stop("%s changed while the proposal was checked. Try again." % sup_note["path"])
            superseded_paths[sup_note["path"]] = sup_note["checksum"]
            supersedes_bindings[(sup_ref, sup_note["path"], old["loc"]["line_id"])] = {
                "ref": sup_ref, "path": sup_note["path"], "checksum": sup_note["checksum"],
                "line_id": old["loc"]["line_id"], "line": old["loc"]["lines"][0], "text_sha256": digest(old["text"])}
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
    revisions = {
        "destination": {"note": path, "checksum": note["checksum"] if note else None},
        "sources": [{"title": t, "path": p, "checksum": c} for (t, p), c in sorted(source_bindings.items())],
        "code": {"head": head, "targets": [code_bindings[k] for k in sorted(code_bindings)]} if code_bindings else None,
        "supersedes": [supersedes_bindings[k] for k in sorted(supersedes_bindings)],
    }
    return args, lines, unused, revisions


def source_versions(revisions):
    """Map of cited source path -> checksum from a revisions binding."""
    return {s["path"]: s["checksum"] for s in revisions.get("sources", ())}


def root_directory(config):
    path = os.path.realpath(config["root"])
    try:
        return which(path, os.stat(path))
    except OSError:
        raise Stop("The memory at root cannot be read.") from None


def stored(sent, stamp, day):
    """The line that the server writes for one observation (contract 4.2)."""
    cites = "".join(" src:[[%s]]%s" % (s["title"], spot(s.get("at"))) for s in sent.get("sources", ()))
    own = " (unsourced - owner fiat, %s)" % sent["unsourced"] if "unsourced" in sent else ""
    return "- [%s] %s #%s %s%s%s (%s)" % (sent["category"], sent["text"], sent["provenance"], stamp, cites, own, sent.get("date", day))


def as_approved(line, sent, agent):
    """Whether a stored line is the one the preview showed, with the id and the day filled in."""
    stamp = re.search(r"\(by:%s@[0-9a-f]{8} (\d{4}-\d\d-\d\d)\)" % re.escape(agent.split(":")[1]), line)
    return stamp is not None and line == stored(sent, stamp.group(0), stamp.group(1))


def already_saved(memory, vault, bundle, agent):
    """When every approved observation in `bundle` is already recorded and standing word-for-word
    in its destination note (including replacements that superseded their targets), returns the
    matching recorded lines; otherwise None."""
    dest_path = bundle["args"]["note"]
    status, note = memory.note_lookup(vault, dest_path)
    if status != "ok" or note["path"] != dest_path:
        return None
    matched, used = [], set()
    for obs in bundle["args"].get("observations", ()):
        found = next((l for l in note["lines"]
                      if standing(l) and (l["loc"]["lines"][0], l["loc"]["line_id"]) not in used
                      and as_approved(l["text"], obs, agent)), None)
        if found is None:
            return None
        used.add((found["loc"]["lines"][0], found["loc"]["line_id"]))
        matched.append(found)
    if not matched:
        return None
    matched_locs = {(l["loc"]["vault"], l["loc"]["note"], l["loc"]["line_id"]) for l in matched}
    for sup in bundle["revisions"].get("supersedes", ()):
        s_status, s_note = memory.note_lookup(vault, sup["ref"])
        if s_status != "ok" or s_note["path"] != sup["path"]:
            return None
        if sup["path"] != dest_path and s_note["checksum"] != sup["checksum"]:
            return None
        old = [l for l in s_note["lines"] if l["loc"]["line_id"] == sup["line_id"]]
        if not old:
            return None
        by = {(b["vault"], b["note"], b["line_id"]) for b in old[0].get("superseded_by") or []}
        if not (by & matched_locs):
            return None
    return matched


def _exact_claim_matches(memory, line, item, because, head, agent):
    """Exact match for a standing recorded line against an already-applied claim (including code
    anchors, related links, exact source set, and agent)."""
    if not standing(line) or not repeats(line, item, because):
        return False
    expected_sources = {(s["title"].strip(), s.get("at", "").strip() or None) for s in item.get("sources", ())}
    actual_sources = {(s["target"], s.get("at")) for s in line["sources"]}
    if expected_sources != actual_sources:
        return False
    expected_related = list(item.get("related", ()))
    if linked(line["text"]) != expected_related:
        return False
    expected_anchors = []
    for c in item.get("code", ()):
        if not isinstance(c, dict) or not isinstance(c.get("target"), str):
            return False
        commit = c.get("commit", head)
        if not isinstance(commit, str) or not WHOLE_COMMIT.fullmatch(commit):
            return False
        expected_anchors.append(memory.anchor(c["target"].strip(), commit))
    if [a["anchor"] for a in line["anchors"]] != expected_anchors:
        return False
    return "(by:%s@" % agent.split(":")[1] in line["text"]


def already_saved_proposal(memory, vault, proposal, agent):
    """For stdin replacement retries: returns matching standing lines when every claim of
    `proposal` matches an exact standing line in `vault` (same words, kind, reason, sources,
    code anchors, related links, and agent) and every `supersedes` pointer was replaced by that
    standing line in `proposal['note']`."""
    try:
        take(proposal, FIELDS, "A proposal")
        dest_path = destination(words(proposal, "note", "A proposal"))
        claims = listed(proposal, "claims", "A proposal")
        head = memory.head()
    except Stop:
        return None
    if not claims or not any(isinstance(c, dict) and "supersedes" in c for c in claims):
        return None
    status, dest_note = memory.note_lookup(vault, dest_path)
    if status != "ok" or dest_note["path"] != dest_path:
        return None
    matched = []
    for item in claims:
        if not isinstance(item, dict):
            return None
        try:
            text, sort, label = (words(item, k, "Claim") for k in ("text", "category", "provenance"))
            because = words(item, "because", "Claim") if "because" in item else None
        except Stop:
            return None
        if "supersedes" in item:
            pointer = item["supersedes"]
            if not isinstance(pointer, dict) or set(pointer) != {"note", "line_id"}:
                return None
            try:
                sup_ref = words(pointer, "note", "Claim")
            except Stop:
                return None
            line_id = pointer.get("line_id")
            s_status, s_note = memory.note_lookup(vault, sup_ref)
            if s_status != "ok":
                return None
            old = [l for l in s_note["lines"] if l["loc"]["line_id"] == line_id]
            if not old or standing(old[0]):
                return None
            by_locs = {(b["vault"], b["note"], b["line_id"]) for b in old[0].get("superseded_by") or []}
            found = next((l for l in dest_note["lines"]
                          if (l["loc"]["vault"], l["loc"]["note"], l["loc"]["line_id"]) in by_locs
                          and parted(claim(l["text"]))[0] == claim(text)
                          and _exact_claim_matches(memory, l, item, because, head, agent)), None)
            if found is None:
                return None
            matched.append(found)
        else:
            same, _ = recorded(memory, vault, dest_note, text)
            alike = [s for s in same if _exact_claim_matches(memory, s, item, because, head, agent)]
            if not alike:
                return None
            matched.append(alike[0])
    return matched


def token_for(directory, project, person, agent, proposal, args, revisions):
    bound = directory + [project, person, agent, proposal, args, revisions]
    return hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()[:16]


def token(config, proposal, args, revisions, directory=None):
    """Names one approved write: this proposal and the lines it makes, resting on these supporting
    revisions, by this person's assistant, into this very memory."""
    if directory is None:
        directory = root_directory(config)
    return token_for(directory, config["project"], config["person"], config["agent"], proposal, args, revisions)


def verify_revisions(memory, vault, revisions, include=("sources", "code", "supersedes", "destination")):
    """Re-reads bound supporting revisions under `memory`'s identity.
    Each result is (status, kind, label, detail) where status is:
    - 'unchanged': verified equal to the reviewed revision
    - 'mismatch':  negative result (verified different state or ambiguous resolution)
    - 'missing':   missing data (absent, unindexed, cut, or not readable under this identity)"""
    results = []
    if "sources" in include:
        for item in revisions.get("sources", ()):
            title, path, expected = item["title"], item["path"], item["checksum"]
            label = "source %s (%s)" % (title, path) if title != path else "source %s" % path
            status, value = memory.note_lookup(vault, title)
            if status == "missing":
                results.append(("missing", "source", label,
                                "cannot verify (missing or not readable under this identity; reviewed %s)" % expected[:19]))
            elif status == "ambiguous":
                results.append(("mismatch", "source", label,
                                "title is now ambiguous (reviewed %s at %s)" % (path, expected[:19])))
            elif status == "error":
                results.append(("missing", "source", label,
                                "cannot verify (%s; reviewed %s)" % (value, expected[:19])))
            elif value["path"] != path:
                results.append(("mismatch", "source", label,
                                "now resolves to %s at %s (reviewed %s at %s)"
                                % (value["path"], value["checksum"][:19], path, expected[:19])))
            elif value["checksum"] != expected:
                results.append(("mismatch", "source", label,
                                "changed (reviewed %s, now %s)" % (expected[:19], value["checksum"][:19])))
            else:
                results.append(("unchanged", "source", label, "at %s" % expected[:19]))
    if "code" in include and revisions.get("code") is not None:
        code_rev = revisions["code"]
        expected_head = code_rev["head"]
        status, value = memory.head_lookup()
        if status in ("missing", "error"):
            results.append(("missing", "code_head", "code repo %s" % memory.repo,
                            "cannot verify indexed commit (%s; reviewed %s)" % (value, expected_head[:12])))
        elif value != expected_head:
            results.append(("mismatch", "code_head", "code repo %s" % memory.repo,
                            "indexed commit changed (reviewed %s, now %s)" % (expected_head[:12], value[:12])))
        else:
            results.append(("unchanged", "code_head", "code repo %s" % memory.repo, "indexed at %s" % expected_head[:12]))
        for item in code_rev.get("targets", ()):
            target, commit = item["target"], item["commit"]
            label = "code %s@%s" % (target, commit[:12])
            status, value = memory.code_lookup(target, commit)
            if status == "missing":
                results.append(("missing", "code", label,
                                "cannot verify (missing or not readable under this identity)"))
            elif status == "ambiguous":
                results.append(("mismatch", "code", label, "target is now ambiguous (%s)" % value))
            elif status == "error":
                results.append(("missing", "code", label, "cannot verify (%s)" % value))
            else:
                now_sha = digest(value["text"])
                if value["loc"]["path"] != item["path"] or value["loc"].get("lines") != item["lines"] or now_sha != item["sha256"]:
                    results.append(("mismatch", "code", label,
                                    "changed (reviewed %s, now %s)" % (item["sha256"][:19], now_sha[:19])))
                else:
                    results.append(("unchanged", "code", label, "at %s" % item["sha256"][:19]))
    if "supersedes" in include:
        for item in revisions.get("supersedes", ()):
            ref, path, expected = item["ref"], item["path"], item["checksum"]
            line_id, expected_sha = item["line_id"], item["text_sha256"]
            label = "superseded %s ^%s" % (path, line_id)
            status, value = memory.note_lookup(vault, ref)
            if status == "missing":
                results.append(("missing", "supersedes", label,
                                "cannot verify (missing or not readable under this identity; reviewed %s)" % expected[:19]))
            elif status == "ambiguous":
                results.append(("mismatch", "supersedes", label,
                                "note name %r is now ambiguous (reviewed %s at %s)" % (ref, path, expected[:19])))
            elif status == "error":
                results.append(("missing", "supersedes", label,
                                "cannot verify (%s; reviewed %s)" % (value, expected[:19])))
            elif value["path"] != path:
                results.append(("mismatch", "supersedes", label,
                                "note name %r now resolves to %s (reviewed %s at %s)" % (ref, value["path"], path, expected[:19])))
            else:
                found = [l for l in value["lines"] if l["loc"]["line_id"] == line_id]
                if not found:
                    results.append(("mismatch", "supersedes", label,
                                    "line no longer present in %s (reviewed %s, now %s)"
                                    % (path, expected[:19], value["checksum"][:19])))
                elif not standing(found[0]):
                    results.append(("mismatch", "supersedes", label,
                                    "already superseded by %s (reviewed %s, now %s)"
                                    % (place(found[0]["superseded_by"][0]), expected[:19], value["checksum"][:19])))
                elif digest(found[0]["text"]) != expected_sha:
                    results.append(("mismatch", "supersedes", label,
                                    "line text changed (reviewed %s, now %s)" % (expected[:19], value["checksum"][:19])))
                elif value["checksum"] != expected:
                    results.append(("mismatch", "supersedes", label,
                                    "note changed while line still resolves (reviewed %s, now %s)"
                                    % (expected[:19], value["checksum"][:19])))
                else:
                    results.append(("unchanged", "supersedes", label, "standing at %s" % expected[:19]))
    if "destination" in include and "destination" in revisions:
        dest = revisions["destination"]
        path, expected = dest["note"], dest["checksum"]
        label = "destination %s" % path
        status, value = memory.note_lookup(vault, path)
        if status == "missing":
            if expected is None:
                results.append(("unchanged", "destination", label, "new note (does not exist)"))
            else:
                results.append(("missing", "destination", label,
                                "cannot verify (missing or not readable under this identity; reviewed %s)" % expected[:19]))
        elif status == "ambiguous":
            results.append(("mismatch", "destination", label, "note name is now ambiguous"))
        elif status == "error":
            results.append(("missing", "destination", label, "cannot verify (%s)" % value))
        elif expected is None:
            results.append(("mismatch", "destination", label,
                            "reviewed as new note, now exists at %s" % value["checksum"][:19]))
        elif value["path"] != path:
            results.append(("mismatch", "destination", label,
                            "now resolves to %s (reviewed %s)" % (value["path"], path)))
        elif value["checksum"] != expected:
            results.append(("mismatch", "destination", label,
                            "changed (reviewed %s, now %s)" % (expected[:19], value["checksum"][:19])))
        else:
            results.append(("unchanged", "destination", label, "at %s" % expected[:19]))
    return results


def format_findings(findings, only_problems=True):
    rows = [f for f in findings if not only_problems or f[0] != "unchanged"]
    return ["  %-9s %s: %s" % (status, label, detail) for status, _, label, detail in rows]


def dir_identity(path):
    """(realpath, st_dev, st_ino) for a directory if readable, else None."""
    try:
        real = os.path.realpath(path)
        st = os.stat(real)
        return (real, st.st_dev, st.st_ino)
    except OSError:
        return None


def _has_protected_marker(dir_fd):
    """True (fail closed) if dir_fd holds a memory, vault, or git repository marker (including a
    bare git repository) or cannot be inspected."""
    for name in ("exograph.toml", ".exograph", ".git"):
        try:
            os.lstat(name, dir_fd=dir_fd)
            return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    bare = 0
    for name in ("HEAD", "objects", "refs"):
        try:
            os.lstat(name, dir_fd=dir_fd)
            bare += 1
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return bare == 3


def _check_ancestry(dir_fd, forbidden_inodes, target):
    """Walks every ancestor of `dir_fd` to `/` via openat('..'), failing closed on any OSError
    or if any ancestor matches a forbidden inode or holds a protected marker."""
    cur_fd = os.dup(dir_fd)
    seen = set()
    try:
        while True:
            st = os.fstat(cur_fd)
            key = (st.st_dev, st.st_ino)
            if key in forbidden_inodes or _has_protected_marker(cur_fd):
                raise Stop("Keep proposal files outside the memory directory and checkout.")
            if key in seen:
                break
            seen.add(key)
            parent_fd = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=cur_fd)
            p_st = os.fstat(parent_fd)
            os.close(cur_fd)
            cur_fd = parent_fd
            if (p_st.st_dev, p_st.st_ino) == key:
                break
    except OSError as why:
        raise Stop("Could not verify directory ancestry for proposal file %s: %s" % (target, why)) from None
    finally:
        os.close(cur_fd)


def write_json_file(target, payload, forbidden_roots, overwrite=True):
    """Writes a private JSON file atomically (0600) using descriptor-relative operations on a
    validated parent directory, failing closed if ancestry cannot be verified or if any ancestor
    matches a forbidden root or holds a memory, vault, or git repository marker (including bare
    git repositories). Note: this is a client-side guard and does not hold a kernel rename lock
    against a concurrent local process moving the validated output directory into a vault."""
    path = Path(target)
    if path.name in ("", ".", ".."):
        raise Stop("Refusing to write proposal file %s: invalid name." % target)
    if path.is_symlink() or path.is_dir():
        raise Stop("Refusing to write proposal file %s: symlink or directory." % target)
    if isinstance(forbidden_roots, (str, Path)):
        forbidden_roots = [forbidden_roots]
    forbidden_inodes = set()
    for item in forbidden_roots:
        if item is None:
            continue
        if isinstance(item, (list, tuple)) and len(item) == 3:
            forbidden_inodes.add((item[1], item[2]))
        else:
            try:
                st = os.stat(os.path.realpath(item))
                forbidden_inodes.add((st.st_dev, st.st_ino))
            except OSError:
                raise Stop("Could not verify excluded root %s for proposal file." % item) from None
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY)
    except OSError as why:
        raise Stop("Directory cannot be opened for proposal file %s: %s" % (target, why)) from None
    tmp_name = None
    try:
        _check_ancestry(dir_fd, forbidden_inodes, target)
        try:
            existing = os.lstat(path.name, dir_fd=dir_fd)
        except FileNotFoundError:
            existing = None
        except OSError as why:
            raise Stop("Could not inspect proposal file %s: %s" % (target, why)) from None
        if existing is not None:
            if not overwrite:
                raise Stop("Refusing to overwrite existing proposal file %s." % target)
            if not stat.S_ISREG(existing.st_mode):
                raise Stop("Refusing to write proposal file %s: symlink or directory." % target)
        tmp_name = ".exograph-proposal-" + secrets.token_hex(12)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
        except OSError as why:
            tmp_name = None
            raise Stop("Could not create proposal file %s: %s" % (target, why)) from None
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                json.dump(payload, tmp, indent=2, sort_keys=True, ensure_ascii=False)
                tmp.write("\n")
            _check_ancestry(dir_fd, forbidden_inodes, target)
            if overwrite:
                os.replace(tmp_name, path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            else:
                os.link(tmp_name, path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                os.unlink(tmp_name, dir_fd=dir_fd)
            tmp_name = None
        except FileExistsError:
            raise Stop("Refusing to overwrite existing proposal file %s." % target) from None
        except OSError as why:
            raise Stop("Could not write proposal file %s: %s" % (target, why)) from None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
        os.close(dir_fd)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate_revisions(revisions):
    if not isinstance(revisions, dict) or set(revisions) != {"destination", "sources", "code", "supersedes"}:
        raise Stop("Bound proposal has invalid revisions.")
    dest = revisions["destination"]
    if (not isinstance(dest, dict) or set(dest) != {"note", "checksum"}
            or not isinstance(dest["note"], str) or not dest["note"]
            or (dest["checksum"] is not None and not (isinstance(dest["checksum"], str) and SHA256_RE.fullmatch(dest["checksum"])))):
        raise Stop("Bound proposal has invalid destination revision.")
    if not isinstance(revisions["sources"], list):
        raise Stop("Bound proposal has invalid source revisions.")
    for item in revisions["sources"]:
        if (not isinstance(item, dict) or set(item) != {"title", "path", "checksum"}
                or not all(isinstance(item[k], str) and item[k] for k in ("title", "path"))
                or not (isinstance(item["checksum"], str) and SHA256_RE.fullmatch(item["checksum"]))):
            raise Stop("Bound proposal has invalid source revision entry.")
    code_rev = revisions["code"]
    if code_rev is not None:
        if (not isinstance(code_rev, dict) or set(code_rev) != {"head", "targets"}
                or not (isinstance(code_rev["head"], str) and WHOLE_COMMIT.fullmatch(code_rev["head"]))
                or not isinstance(code_rev["targets"], list) or not code_rev["targets"]):
            raise Stop("Bound proposal has invalid code revisions.")
        for item in code_rev["targets"]:
            lines = item.get("lines") if isinstance(item, dict) else None
            valid_lines = lines is None or (isinstance(lines, list) and len(lines) == 2 and all(_is_int(n) for n in lines))
            if (not isinstance(item, dict) or set(item) != {"target", "commit", "path", "lines", "sha256"}
                    or not all(isinstance(item[k], str) and item[k] for k in ("target", "path"))
                    or not (isinstance(item["commit"], str) and WHOLE_COMMIT.fullmatch(item["commit"]))
                    or not valid_lines
                    or not (isinstance(item["sha256"], str) and SHA256_RE.fullmatch(item["sha256"]))):
                raise Stop("Bound proposal has invalid code target revision.")
    if not isinstance(revisions["supersedes"], list):
        raise Stop("Bound proposal has invalid supersedes revisions.")
    for item in revisions["supersedes"]:
        if (not isinstance(item, dict) or set(item) != {"ref", "path", "checksum", "line_id", "line", "text_sha256"}
                or not all(isinstance(item[k], str) and item[k] for k in ("ref", "path"))
                or not (isinstance(item["checksum"], str) and SHA256_RE.fullmatch(item["checksum"]))
                or not (isinstance(item["line_id"], str) and LINE_ID_RE.fullmatch(item["line_id"]))
                or not _is_int(item["line"])
                or not (isinstance(item["text_sha256"], str) and SHA256_RE.fullmatch(item["text_sha256"]))):
            raise Stop("Bound proposal has invalid supersedes revision entry.")


def load_bundle(path):
    """Loads and validates a version-1 bound proposal written by check.py --bind."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as why:
        raise Stop("Could not read bound proposal %s: %s" % (path, why)) from None
    if not isinstance(data, dict) or set(data) != BUNDLE_KEYS or data.get("version") != BUNDLE_VERSION:
        raise Stop("%s is not a valid bound proposal file." % path)
    if (not isinstance(data["code"], str) or not CODE_HEX.fullmatch(data["code"])
            or not isinstance(data["vault"], str) or not data["vault"]
            or not isinstance(data["project"], str) or not data["project"]
            or not isinstance(data["author"], list) or len(data["author"]) != 2
            or not all(isinstance(a, str) and a for a in data["author"])
            or not isinstance(data["directory"], list) or len(data["directory"]) != 3
            or not isinstance(data["directory"][0], str) or not _is_int(data["directory"][1]) or not _is_int(data["directory"][2])
            or not isinstance(data["proposal"], dict) or not isinstance(data["args"], dict)):
        raise Stop("%s is not a valid bound proposal file." % path)
    validate_revisions(data["revisions"])
    if data["args"].get("vault") != data["vault"] or data["args"].get("note") != data["revisions"]["destination"]["note"]:
        raise Stop("Bound proposal %s has inconsistent vault or note metadata." % path)
    expected = token_for(data["directory"], data["project"], data["author"][0], data["author"][1],
                         data["proposal"], data["args"], data["revisions"])
    if data["code"] != expected:
        raise Stop("Bound proposal %s does not match its own approval code." % path)
    return data


def load_proposal_file(path):
    """Loads the proposal and vault from a validated bound proposal (--bind) or kept unsaved file (--keep-unsaved)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as why:
        raise Stop("Could not read proposal file %s: %s" % (path, why)) from None
    if not isinstance(data, dict) or data.get("version") != BUNDLE_VERSION:
        raise Stop("%s is not a valid bound or unsaved proposal file." % path)
    if set(data) == BUNDLE_KEYS:
        return load_bundle(path)
    if (set(data) == UNSAVED_KEYS
            and isinstance(data["vault"], str) and data["vault"]
            and isinstance(data["project"], str) and data["project"]
            and isinstance(data["author"], list) and len(data["author"]) == 2
            and all(isinstance(a, str) and a for a in data["author"])
            and isinstance(data["proposal"], dict)
            and isinstance(data["reason"], str)
            and (data["code"] is None or isinstance(data["code"], str))):
        return data
    raise Stop("%s is not a valid bound or unsaved proposal file." % path)


def make_bundle(config, vault, proposal, args, revisions, directory=None):
    if directory is None:
        directory = root_directory(config)
    code = token(config, proposal, args, revisions, directory)
    return {
        "version": BUNDLE_VERSION,
        "code": code,
        "vault": vault,
        "project": config["project"],
        "author": [config["person"], config["agent"]],
        "directory": directory,
        "proposal": proposal,
        "args": args,
        "revisions": revisions,
    }


def preview(config, vault, proposal, args, lines, unused, revisions, options="", bind_path=None, directory=None):
    if args is None:
        return "\n".join(["Nothing new to save."] + lines)
    versions = source_versions(revisions)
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
    code = token(config, proposal, args, revisions, directory=directory)
    if bind_path:
        out += ["", "Nothing else shown here is kept in the memory or write log: no quote, passage or comparison, and nothing of "
                "what was read and not cited.",
                "Bound proposal kept at %s (local JSON includes the full proposal, quotes, passages and read_not_cited; "
                "keep it private and outside the checkout)." % bind_path,
                "Reply save, say what to change, or dismiss. After save, the assistant runs:", "",
                "python3 examples/dev-memory/save.py %s --bound %s%s" % (code, shlex.quote(bind_path), options)]
    else:
        out += ["", "Nothing else shown here is kept: no quote, passage or comparison, and nothing of what was read and not cited.",
                "", "Reply save, say what to change, or dismiss. After save, the assistant runs, with this proposal:", "",
                "python3 examples/dev-memory/save.py %s%s <<< '{...}'" % (code, options)]
    return "\n".join(out)


def compare_bundle(memory, config, vault, bundle, path, options="", directory=None):
    """Compares an unsaved bound proposal against what `memory` reads now. Read-only."""
    if bundle["vault"] != vault:
        raise Stop("Bound proposal %s is for vault %s, not %s." % (path, bundle["vault"], vault))
    memory.writable(vault)
    wrong_target = False
    context_issues = []
    if bundle["project"] != config["project"]:
        wrong_target = True
        context_issues.append(("mismatch", "project", "project",
                               "reviewed %s, current opt-in is %s" % (bundle["project"], config["project"])))
    chain = [config["person"], config["agent"]]
    if bundle["author"] != chain:
        context_issues.append(("mismatch", "author", "author",
                               "reviewed %s, current identity is %s" % (" > ".join(bundle["author"]), " > ".join(chain))))
    current_dir = directory if directory is not None else root_directory(config)
    if bundle["directory"] != current_dir:
        wrong_target = True
        context_issues.append(("mismatch", "memory", "memory",
                               "reviewed directory differs from current opt-in root"))
    findings = context_issues if wrong_target else context_issues + verify_revisions(memory, vault, bundle["revisions"])
    check_error, nothing_new = None, False
    problems = [f for f in findings if f[0] != "unchanged"]
    only_write_effects = all(kind in ("destination", "supersedes") for _, kind, _, _ in problems)
    if not context_issues and problems and only_write_effects:
        if already_saved(memory, vault, bundle, config["agent"]) is not None:
            nothing_new = True
    if not context_issues and not nothing_new:
        try:
            args, _, _, current_revisions = check(memory, bundle["proposal"], vault)
            if args is None and only_write_effects:
                nothing_new = True
            elif args is not None and (args != bundle["args"] or current_revisions != bundle["revisions"]
                                       or token(config, bundle["proposal"], args, current_revisions, current_dir) != bundle["code"]):
                refreshed = verify_revisions(memory, vault, bundle["revisions"])
                if any(s != "unchanged" for s, *_ in refreshed):
                    findings = context_issues + refreshed
                elif all(s == "unchanged" for s, *_ in findings):
                    findings.append(("mismatch", "proposal", "proposal",
                                     "current check produces a different write set or approval code than reviewed"))
        except Stop as why:
            refreshed = verify_revisions(memory, vault, bundle["revisions"])
            if any(s != "unchanged" for s, *_ in refreshed):
                findings = context_issues + refreshed
            else:
                h_status, h_val = memory.head_lookup()
                if h_status != "ok":
                    findings.append(("missing", "code_head", "project %s" % memory.repo,
                                     "cannot verify repository (%s)" % h_val))
            check_error = str(why)
    mismatches = sum(1 for s, *_ in findings if s == "mismatch")
    missing_count = sum(1 for s, *_ in findings if s == "missing")
    out = ["Unsaved proposal comparison: %s" % path,
           "  Author    %s > %s" % (config["person"], config["agent"]),
           "  Vault     %s" % vault,
           "  Note      %s" % bundle["revisions"]["destination"]["note"],
           "  Code      %s" % bundle["code"],
           "  Claims    %d" % len(bundle["proposal"].get("claims", ())), ""]
    for n, item in enumerate(bundle["proposal"].get("claims", ()), 1):
        out.append("  %d. [%s] %s" % (n, item.get("category", "?"), item.get("text", "")))
    out += ["", "Supporting revisions (reviewed vs now):"]
    out += format_findings(findings, only_problems=False)
    out.append("")
    if mismatches == 0 and missing_count == 0 and check_error is None and not nothing_new:
        out.append("Result: all bound revisions match; proposal still validates.")
        ok = True
    else:
        ok = False
        if nothing_new:
            out.append("Result: nothing new to save (already recorded).")
        else:
            out.append("Result: renewed review required (%d mismatch, %d missing/unreadable)." % (mismatches, missing_count))
        if check_error:
            out.append("Current check: %s" % check_error)
        elif nothing_new:
            out.append("Current check: already recorded in %s." % vault)
        if config["capture"] == "ask" and not context_issues and not nothing_new:
            out.append("Re-preview with: python3 examples/dev-memory/check.py --from %s%s" % (shlex.quote(path), options))
    return ok, "\n".join(out)


def opened(description, *more, allow_off=False, read_stdin=True, extra_args=None):
    """The options, the opt-in, the vault and the proposal, or a Stop when nothing may be saved."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in more:
        parser.add_argument(name)
    parser.add_argument("--config", help="the opt-in file, if not in the checkout")
    parser.add_argument("--share", metavar="VAULT", help="a shared vault the person named for this save")
    if extra_args:
        extra_args(parser)
    options = parser.parse_args()
    config = load(options.config)
    if not allow_off and config["capture"] != "ask":
        raise Stop("Capture is off for this project.")
    vault = options.share or config["vault"]
    if not options.share and not private(vault):
        raise Stop("The opt-in names a shared vault. Pass --share %s when the person says to share." % vault)
    if not read_stdin:
        return options, config, vault, None
    try:
        return options, config, vault, json.load(sys.stdin)
    except ValueError as why:
        raise Stop("The proposal is not JSON: %s" % why) from None


def main():
    try:
        def add_flags(parser):
            parser.add_argument("--bind", metavar="FILE",
                                help="write the bound proposal and supporting revisions to FILE (outside the memory)")
            parser.add_argument("--from", dest="from_file", metavar="FILE",
                                help="read the proposal from an existing bound or unsaved proposal FILE")
            parser.add_argument("--compare", metavar="FILE",
                                help="compare an unsaved bound proposal FILE against current memory (read-only)")

        options, config, vault, _ = opened(__doc__, allow_off=True, read_stdin=False, extra_args=add_flags)
        if options.compare and (options.bind or options.from_file):
            raise Stop("--compare cannot be combined with --bind or --from.")
        same = "".join(" --%s %s" % (k, shlex.quote(v)) for k, v in (("config", options.config), ("share", options.share)) if v)
        if options.compare:
            bundle = load_bundle(options.compare)
            with pinned(config) as (pinned_config, directory):
                with Session(pinned_config, [config["person"], config["agent"]]) as memory:
                    ok, report = compare_bundle(memory, config, vault, bundle, options.compare, same, directory=directory)
                if not same_dir(pinned_config["root"], directory) or root_directory(config) != directory:
                    raise Stop("The directory at root changed while the proposal was compared. Try again.")
            print(shown(report))
            if not ok:
                sys.exit(1)
            return
        if config["capture"] != "ask":
            raise Stop("Capture is off for this project.")
        if options.from_file:
            loaded = load_proposal_file(options.from_file)
            if loaded["vault"] != vault:
                raise Stop("Proposal file %s is for vault %s, not %s." % (options.from_file, loaded["vault"], vault))
            proposal = loaded["proposal"]
        else:
            try:
                proposal = json.load(sys.stdin)
            except ValueError as why:
                raise Stop("The proposal is not JSON: %s" % why) from None
        with pinned(config) as (pinned_config, directory):
            with Session(pinned_config, [config["person"], config["agent"]]) as memory:
                args, lines, unused, revisions = check(memory, proposal, vault)
            if not same_dir(pinned_config["root"], directory) or root_directory(config) != directory:
                raise Stop("The directory at root changed while the proposal was checked. Try again.")
            if options.bind and args is not None:
                bundle = make_bundle(config, vault, proposal, args, revisions, directory=directory)
                write_json_file(options.bind, bundle, [directory, dir_identity(config["root"]), REPO], overwrite=True)
            print(shown(preview(config, vault, proposal, args, lines, unused, revisions, same,
                                bind_path=options.bind if args is not None else None, directory=directory)))
    except Stop as why:
        sys.exit("Not saved. %s" % shown(str(why)))


if __name__ == "__main__":
    main()
