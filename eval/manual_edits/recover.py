#!/usr/bin/env python3
"""Check one note for unindexed prose. Only --preview and --export reveal a passage."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp


class Stop(Exception):
    """Only fixed status codes may reach diagnostics."""


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(map(cut, value.values()))
    return isinstance(value, list) and any(map(cut, value))


def call(args, tool, **params):
    params["verbosity"] = "detailed"
    failure = "incomplete_search" if tool == "search" else "unavailable"
    try:
        result = subprocess.run(
            [args.binary, "call", "--root", args.root, "--as", args.actor, tool,
             json.dumps(params)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        if result.returncode:
            raise Stop(failure)
        body = json.loads(result.stdout)
        if cut(body) or body.get("truncated"):
            raise Stop("incomplete_" + tool)
        if tool == "search" and body.get("partial"):
            # The checker only knows the older repository-shaped partial.
            raise Stop("incomplete_search")
        if tool == "status":
            # The shared checker predates these diagnostics (7.8, rows 104
            # and 106). Both read and search still enforce access separately.
            if not isinstance(body["server"].pop("config_error", ""), str):
                raise Stop(failure)
            for repo in body["repos"]:
                if "sync_error" in repo:
                    error = repo.pop("sync_error")
                    if (not isinstance(error, dict) or not isinstance(error.get("message"), str)
                            or not mcp.TIME.fullmatch(error.get("since", ""))):
                        raise Stop(failure)
        if mcp.check(tool, params, True, body):
            raise Stop(failure)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError, TypeError,
            AttributeError, RecursionError):
        raise Stop(failure) from None
    return body


def read(args, path):
    note = call(args, "read", vault=args.vault, note=path, max_lines=2000)
    checksum = "sha256:" + sha256(note["text"].encode()).hexdigest()
    if (note["vaults"] != [args.vault] or
            note["loc"] != dict(vault=args.vault, note=path, checksum=checksum)):
        raise Stop("unavailable")
    return note


def skip_frontmatter(lines):
    """Keep line numbers even when the opening rule encloses ordinary prose."""
    if lines[0].lstrip("\ufeff").rstrip() != "---":
        return
    lines[0] = ""
    for end in range(1, len(lines)):
        if lines[end].rstrip() in ("---", "..."):
            lines[end] = ""
            # Only skip fields Exograph reads or generates. A prose label
            # such as "Note:" must not hide the rest of the block.
            for i in range(1, end):
                if re.match(r"""^(['"]?)(title|type|author|derived|created)\1\s*:(?:\s|$)""",
                            lines[i].strip()):
                    lines[i] = ""
            break


def paragraphs(text):
    """Contiguous plain lines, with 1-based inclusive spans."""
    lines = text.replace("\r\n", "\n").split("\n")
    skip_frontmatter(lines)
    fence = None
    start = None
    for number, raw in enumerate(lines + [""], 1):
        line = raw.strip()
        indented = raw.startswith(("    ", "\t"))
        if fence:
            if not indented and len(line) >= len(fence) and not line.strip(fence[0]):
                fence = None
            continue
        opener = re.fullmatch(r"(`{3,})[^`]*|(~{3,}).*", line)
        if opener and not indented:
            fence = opener[1] or opener[2]
        if (not line or fence or indented or
                re.match(r"^(?:[#>|]|[-+*]\s|\d+[.)]\s|[-=_*]{3,}$)", line)):
            if start is not None:
                yield [start, number - 1], "\n".join(lines[start - 1:number - 1])
                start = None
        elif start is None:
            start = number


def search(args):
    # A constant query keeps prose out of process listings. Look beyond the
    # selected path because another note may already cite the same passage.
    query = dict(query=".", mode="regex", scope=["notes"], vault=[args.vault], limit=100)
    seen = set()
    for _ in range(100):
        page = call(args, "search", **query)
        if (page.get("vaults") != [args.vault] or
                any(page.get(k) for k in ("skipped", "unindexed", "match"))):
            raise Stop("incomplete_search")
        for hit in page["hits"]:
            loc = hit["loc"]
            if hit["scope"] != "notes" or loc["vault"] != args.vault:
                raise Stop("incomplete_search")
            observation = "lines" in loc and not loc["note"].startswith("sources/")
            if (("lines" in loc and len(hit.get("text", [])) != 1) or
                    observation != ("line" in hit) or observation != ("line_id" in loc)):
                raise Stop("incomplete_search")
            yield hit
        if not page["more"]:
            return
        cursor = page.get("cursor")
        if not cursor or cursor in seen or not page["hits"]:
            break
        seen.add(cursor)
        query["cursor"] = cursor
    raise Stop("incomplete_search")


def normalize(text):
    return " ".join(text.split())


def statement(raw, row):
    """Peel off only trailing metadata in canonical order (contract 4.2).

    A token inside the prose of a hand-edited line must not end the statement.
    """
    text = re.sub(r"^- \[[^]]+\] (?:@effective[:\[]\S+ )?", "", normalize(raw))
    if row.get("date"):
        text = text.removesuffix(f" ({row['date']})")
    if row.get("unsourced"):
        text = text.removesuffix(f" (unsourced - owner fiat, {normalize(row['unsourced'])})")
    for source in reversed(row["sources"]):
        citation = f" src:[[{normalize(source['target'])}]]"
        if source.get("at"):
            at = source["at"]
            citation += " " + (at if at.startswith("p.") else "@" + at)
        text = text.removesuffix(citation)
    if row.get("written"):
        text = re.sub(r" \(by:[^()]+\)$", "", text)
    if row["provenance"]:
        text = text.removesuffix(" #" + row["provenance"])
    return text


def coverage(args, note, citation=None):
    indexed = set()
    evidence = {}
    found_source = False
    for hit in search(args):
        loc = hit["loc"]
        if citation and loc["note"] == citation["note"]:
            if loc["checksum"] != citation["checksum"]:
                raise Stop("stale")
            if loc.get("lines") == citation["lines"]:
                found_source = True
        if loc["note"] == args.note:
            if loc["checksum"] != note["loc"]["checksum"]:
                raise Stop("stale")
            if "lines" in loc:
                indexed.add(loc["lines"][0])
        row = hit.get("line")
        if not row or not (row["sources"] or row.get("write_id")):
            continue
        text = statement(hit["text"][0], row)
        supported = (any(s["resolved"] for s in row["sources"]) or row.get("unsourced")
                     or any(a["drift"] == "none" for a in row["anchors"]))
        if (row["author"]["origin"] == "record" and row.get("write_id") and
                row["provenance"] and supported):
            evidence[text] = "captured"
        else:
            evidence.setdefault(text, "unverified")
    if citation and not found_source:
        raise Stop("incomplete_search")
    if any(row["loc"].get("lines", [0])[0] not in indexed for row in note.get("lines", [])):
        raise Stop("incomplete_search")
    return indexed, evidence


def digest(*fields):
    return sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def message(args, server):
    """A unique message that capture can cite by its exact path in this vault."""
    if args.vault not in server["write_vaults"] or server.get("identity_trust") != "local":
        raise Stop("unavailable")
    if (not args.source or not args.source.startswith("sources/") or
            not args.source.endswith(".md") or len(args.source) > 500 or
            not args.source.isprintable() or re.search(r"[\[\]|\\#]", args.source) or
            any(part in ("", ".", "..") for part in args.source.split("/")) or
            not re.fullmatch(r"m[0-9]+", args.at or "")):
        raise Stop("invalid_source")
    source = read(args, args.source)
    marker = re.compile(args.at + r"\b")
    # replay splits on all Unicode line breaks, while read counts only LF.
    lines = source["text"].splitlines()
    if lines != source["text"].replace("\r\n", "\n").removesuffix("\n").split("\n"):
        raise Stop("invalid_source")
    matches = [(i, line) for i, line in enumerate(lines, 1) if marker.match(line)]
    if len(matches) != 1:
        raise Stop("invalid_source")
    number, line = matches[0]
    return dict(source["loc"], lines=[number, number], at=args.at), line


def proposal(args, paste, text, citation, line):
    # One plain observation. Never interpret metadata in a paste as additional
    # evidence, attribution or links. The server still validates the actual write.
    words = " ".join(part.strip(" ") for part in text.split("\n"))
    if (not words.isprintable() or len(words) > 2000 or
            re.search(r"#(?:stated|inferred|hunch)|\(by:|\(unsourced|@effective|"
                      r"src:|code://|\[\[|\(\d{4}(?:-\d\d){0,2}\)$", words)):
        raise Stop("unsupported_text")
    if line != args.at + " " + words:
        raise Stop("invalid_source")
    observation = dict(category="fact", text=words, provenance="stated",
                       sources=[dict(title=args.source, at=args.at)])
    # memory-workflow/replay.py Client.remember takes a draft, not a write.
    # No title to create a replacement if the original note disappears.
    return dict(vault=args.vault, note=args.note, title=None, asked=False, share=False,
                original_author="unknown", paste=paste, citation=citation,
                source_says=words, line=observation)


def recover(args):
    if not (mcp.VAULT.fullmatch(args.vault) and args.actor.startswith("person:")
            and mcp.CHAIN_IDENTITY.fullmatch(args.actor)):
        raise Stop("unavailable")
    note = read(args, args.note)
    status = call(args, "status")
    if status["server"].get("chain") != [args.actor] or args.vault not in status["server"]["vaults"]:
        raise Stop("unavailable")
    counts = status["vault"]
    if any(counts["skipped"].values()) or counts["rejected_authors"]:
        raise Stop("incomplete_search")
    citation = None
    if args.export is not None or args.source is not None or args.at is not None:
        if args.preview is None and args.export is None:
            raise Stop("invalid_source")
        citation, line = message(args, status["server"])
    indexed, evidence = coverage(args, note, citation)
    if read(args, args.note)["loc"] != note["loc"]:
        raise Stop("stale")
    if citation and read(args, args.source)["loc"]["checksum"] != citation["checksum"]:
        raise Stop("stale")

    root = os.path.realpath(args.root)
    items = []
    for span, text in paragraphs(note["text"]):
        found = all(i in indexed for i in range(span[0], span[1] + 1))
        if args.note.startswith("sources/") and not found:
            raise Stop("incomplete_search")
        state = evidence.get(normalize(text), "none")
        item = dict(lines=span, search="indexed" if found else "missing", evidence=state)
        if not found and state == "none":
            loc = dict(note["loc"], lines=span)
            token = digest(root, args.actor, loc)
            if citation:
                export = digest(token, citation)
                if args.export == export or args.preview == token:
                    draft = proposal(args, loc, text, citation, line)
                    if args.export is not None:
                        return dict(status="proposed", draft=draft)
                    preview = dict(text=draft["line"]["text"], original_author="unknown", source=loc)
                    return dict(status="review", draft=preview, citation=citation, export=export)
            if args.preview == token:
                return dict(status="review", draft=dict(text=text, original_author="unknown", source=loc))
            item["preview"] = token
        items.append(item)
    if args.preview is not None or args.export is not None:
        raise Stop("stale")
    return dict(status="complete", passages=items)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", required=True, dest="actor", metavar="person:NAME")
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True, help="Exact path within the vault")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--preview", metavar="TOKEN", help="Review one selection from a previous scan")
    action.add_argument("--export", metavar="TOKEN", help="Recheck a cited preview and emit its draft")
    parser.add_argument("--source", help="Exact sources/ path in the same vault for a cited preview or export")
    parser.add_argument("--at", help="Unique message number in that source, such as m2")
    try:
        answer = recover(parser.parse_args())
    except Stop as error:
        print(json.dumps(dict(status=str(error))))
        return 1
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
