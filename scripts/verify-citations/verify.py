#!/usr/bin/env python3
"""Verify observation locations or check explicit predicates at pinned code anchors."""

import argparse
from datetime import date, datetime, timezone
import json
import re
import subprocess
import sys
from urllib.parse import unquote

MAX_BYTES = 65536
MAX_CITATIONS = 16
MAX_NODES = 16


class Invalid(Exception):
    """A complete read disproved a citation."""


class Incomplete(Exception):
    """The available evidence cannot establish a verdict."""


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError
    return date.fromisoformat(value)


def location(loc):
    """Accept exactly one scoped observation. Never interpret a note as a local path."""
    if not isinstance(loc, dict) or loc.keys() != {"vault", "note", "lines", "line_id", "checksum"}:
        return False
    note, lines = loc["note"], loc["lines"]
    return (
        all(isinstance(loc[k], str) for k in ("vault", "note", "line_id", "checksum"))
        and re.fullmatch(r"org|(?:team|person|agent)/[a-z0-9][a-z0-9-]{0,254}", loc["vault"]) is not None
        and note.endswith(".md") and len(note) <= 1024 and note.isprintable()
        and "\\" not in note and ":" not in note
        and all(part and not part.startswith(".") for part in note.split("/"))
        and isinstance(lines, list) and len(lines) == 2
        and all(type(n) is int for n in lines) and 1 <= lines[0] == lines[1] <= 2**32 - 1
        and re.fullmatch(r"[a-f0-9]{12}", loc["line_id"]) is not None
        and re.fullmatch(r"sha256:[a-f0-9]{64}", loc["checksum"]) is not None
    )


def call(command, tool, args):
    """Only the caller's one-shot read tools. Never forward their diagnostics."""
    result = subprocess.run(
        [*command, tool, json.dumps(args)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=10,
    )
    body = decode(result.stdout)
    if not isinstance(body, dict):
        raise Incomplete
    if result.returncode or "error" in body:
        error = body.get("error")
        if (tool == "read" and isinstance(error, dict) and error.get("code") == "invalid_argument"
                and error.get("field") == "lines"):
            raise Invalid("line")
        raise Incomplete
    if any(body.get(k) for k in ("cut", "partial", "unindexed", "more", "next")):
        raise Incomplete
    return body


def read(command, loc):
    args = {k: loc[k] for k in ("vault", "note", "lines")}
    try:
        body = call(command, "read", dict(args, verbosity="detailed"))
    except Invalid:
        # A past-end error has no path. The tool may have matched a title
        # instead. Confirm the exact note and revision before rejecting a line.
        if args["lines"] == [1, 1]:
            raise Incomplete from None
        args["lines"] = [1, 1]
        try:
            body = call(command, "read", args)
        except Invalid:
            raise Incomplete from None
    span = body["loc"]
    if (body["truncated"] is not False or body["vaults"] != [loc["vault"]]
            or not isinstance(span, dict) or not location({"line_id": loc["line_id"], **span})
            or any(span[k] != v for k, v in args.items())):
        raise Incomplete
    if span["checksum"] != loc["checksum"]:
        raise Invalid("revision")
    if args["lines"] != loc["lines"] or body["lines"] == []:
        raise Invalid("line")
    line, = body["lines"]
    actual = line["loc"]
    if not location(actual) or any(actual[k] != v for k, v in span.items()):
        raise Incomplete
    if actual != loc:
        raise Invalid("line")
    if not isinstance(body["text"], str) or not body["text"].strip():
        raise Incomplete

    # Check both views of the incoming edges before trusting even an empty list.
    children = line.get("superseded_by", [])
    summary = [{"line": loc["lines"][0], "by": children}] if children else []
    if (not isinstance(children, list) or len(children) >= MAX_NODES
            or body.get("superseded", []) != summary):
        raise Incomplete
    for key in ("pointers", "sources"):
        if not isinstance(line[key], list) or any(p["resolved"] is not True for p in line[key]):
            raise Incomplete
    if line["category"] in ("supersedes", "endorsed", "contradiction") and not line["pointers"]:
        raise Incomplete
    return line


def trace(command, citation, on):
    """Visit a bounded graph per citation. A stale edge makes the trace incomplete."""
    visited = {}
    active = set()
    revisions = {}
    effective = []

    def visit(loc, parent=None):
        if not location(loc) or loc["vault"] != citation["vault"]:
            raise Incomplete
        key = (loc["note"], loc["lines"][0])
        if key in active or revisions.setdefault(loc["note"], loc["checksum"]) != loc["checksum"]:
            raise Incomplete
        if key not in visited:
            if len(visited) >= MAX_NODES:
                raise Incomplete
            try:
                line = read(command, loc)
            except Invalid:
                if parent is None:
                    raise
                raise Incomplete from None
            visited[key] = line
            valid = line["valid"]
            start = day(valid["from"])
            end = day(valid["to"]) if "to" in valid else None
            if start <= on and (end is None or on < end):
                effective.append(loc)
            active.add(key)
            for child in line.get("superseded_by", []):
                visit(child, loc)
            active.remove(key)
        line = visited[key]
        if line["loc"] != loc or (parent and not any(
            p["type"] == "supersedes" and p["line_id"] == parent["line_id"]
            for p in line["pointers"]
        )):
            raise Incomplete

    visit(citation)
    if effective == [citation]:
        return {"status": "verified"}
    if citation in effective:
        raise Incomplete  # Overlapping validity intervals along a replacement chain.
    return {"status": "invalid", "reason": "not_effective", "effective": effective}


# Missing, refused, malformed and failed reads all have the same public result.
UNAVAILABLE = (Incomplete, OSError, subprocess.TimeoutExpired, ValueError, KeyError,
               TypeError, RecursionError)


def verify(command, citations, on):
    try:
        status = call(command, "status", {})
        vaults = status["server"]["vaults"]
        if (not isinstance(vaults, list) or status["server"].get("config_error")
                or status["vault"]["skipped"] != {"oversize": 0, "unreadable": 0}):
            raise Incomplete
    except UNAVAILABLE:
        return [{"status": "incomplete"} for _ in citations]

    results = []
    for loc in citations:
        try:
            if loc["vault"] not in vaults:
                raise Incomplete
            results.append(trace(command, loc, on))
        except Invalid as error:
            results.append({"status": "invalid", "reason": str(error)})
        except UNAVAILABLE:
            results.append({"status": "incomplete"})
    return results


# Split at the first # and final @ before decoding any escapes (§4.3).
PIN = re.compile(r"code://([^#\s]+)(?:#(\S+))?@([0-9a-f]{40}|[0-9a-f]{64})")
SPAN = re.compile(r"L([0-9]+)(?:-L([0-9]+))?")


def predicate(entry):
    """The --support fields shared by both code checks."""
    return (isinstance(entry, dict) and entry.keys() == {"anchor", "symbol", "quote"}
            and isinstance(entry["symbol"], str) and entry["symbol"].strip() != ""
            and entry["symbol"].isprintable() and literal(entry["quote"])
            and pinned(entry["anchor"]))


def literal(text):
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        return False
    text.encode("utf-8")  # Reject lone surrogates even in escaped JSON.
    return True


def pinned(anchor):
    if not isinstance(anchor, str) or len(anchor) > 4096 or not anchor.isprintable():
        return False
    pin = PIN.fullmatch(anchor)
    if not pin:
        return False
    place = unquote(pin[1], errors="strict")
    if "/" not in place or any(p in ("", ".", "..") for p in place.split("/")):
        return False
    unquote(pin[2] or "", errors="strict")  # Validate escaped UTF-8 before any reads.
    span = SPAN.fullmatch(pin[2] or "")
    return not span or 1 <= int(span[1]) <= int(span[2] or span[1]) <= 2**32 - 1


def bounds(lines):
    if (not isinstance(lines, list) or len(lines) != 2 or not all(type(n) is int for n in lines)
            or not 1 <= lines[0] <= lines[1] <= 2**32 - 1):
        raise Incomplete
    return lines


def code_lines(text):
    # Exograph counts LF, including a final LF as part of the last line.
    return text.removesuffix("\n").split("\n") if text else []


def code_span(body, anchor):
    """Check what read actually served, including a line pin clipped at EOF."""
    place, fragment, commit = PIN.fullmatch(anchor).groups()
    loc = body["loc"]
    text = body["text"]
    if (body["truncated"] is not False or not isinstance(text, str)
            or loc["commit"] != commit
            or loc["repo"] + "/" + loc["path"] != unquote(place, errors="strict")):
        raise Incomplete
    lines = code_lines(text)
    if fragment is None:
        if "lines" in loc or "symbol" in loc:
            raise Incomplete
        return 1, lines
    first, last = bounds(loc["lines"])
    span = SPAN.fullmatch(fragment)
    if span:
        if "symbol" in loc or [first, last] != [int(span[1]), int(span[2] or span[1])]:
            raise Incomplete
    elif loc["symbol"] != unquote(fragment, errors="strict"):
        raise Incomplete
    if last - first + 1 != len(lines):
        raise Incomplete
    return first, lines


def symbol_spans(body, name, first, last):
    """Only the detailed outline at this pin supplies symbol context."""
    loc = body["loc"]
    if not isinstance(body["outline"], list) or not body["outline"]:
        raise Incomplete
    symbols = []
    found_anchor = "symbol" not in loc
    for item in body["outline"]:
        target = item["loc"]
        if (any(target[k] != loc[k] for k in ("repo", "path", "commit"))
                or not isinstance(target["symbol"], str) or not target["symbol"]):
            raise Incomplete
        start, end = bounds(target["lines"])
        if end < first or start > last or ("lines" not in loc and end > last):
            raise Incomplete
        if target == loc:
            found_anchor = True
        if target["symbol"] == name:
            symbols.append((start, end))
    if not found_anchor:
        raise Incomplete
    return symbols


def occurrences(text, first, lines):
    quote = code_lines(text)
    size = len(quote)
    return [(first + i, first + i + size - 1)
            for i in range(len(lines) - size + 1) if lines[i:i + size] == quote]


def evidence(body, entry, first, lines):
    """Only complete, verbatim lines inside the requested symbol can match."""
    symbols = symbol_spans(body, entry["symbol"], first, first + len(lines) - 1)
    if not symbols or body["loc"].get("symbol", entry["symbol"]) != entry["symbol"]:
        return dict(support="mismatch", reason="symbol")
    if len(symbols) > 1:
        return dict(support="ambiguous", reason="symbol")
    start, end = symbols[0]
    hits = occurrences(entry["quote"], first, lines)
    if not hits:
        return dict(support="mismatch", reason="quote")
    if len(hits) > 1:
        return dict(support="ambiguous", reason="quote")
    left, right = hits[0]
    if left < start or right > end:
        return dict(support="mismatch", reason="outside_symbol")
    return dict(support="matched", lines=[left, right])


def check_code(command, entry):
    address = "incomplete"
    try:
        body = call(command, "read", dict(anchor=entry["anchor"], verbosity="detailed"))
        first, lines = code_span(body, entry["anchor"])
        address = "verified"
        return dict(address=address, **evidence(body, entry, first, lines))
    except (Invalid, *UNAVAILABLE):
        return dict(address=address, support="incomplete")


def comparison(entry, candidate):
    """Apply one original predicate to both pins."""
    return (pinned(candidate) and isinstance(entry, dict) and literal(entry.get("condition"))
            and predicate({k: v for k, v in entry.items() if k != "condition"}))


def manifest(entries):
    """Validate the entire batch before issuing reads. One reviewed revision per repo."""
    revisions = {}
    for item in entries:
        if not isinstance(item, dict) or item.keys() != {"repo", "original", "reviewed_candidate"}:
            return False
        repo, original, candidate = item["repo"], item["original"], item["reviewed_candidate"]
        if not isinstance(repo, str) or not repo or not comparison(original, candidate):
            return False
        for anchor in (original["anchor"], candidate):
            place = unquote(PIN.fullmatch(anchor)[1], errors="strict")
            if not place.startswith(repo + "/"):
                return False
        commit = PIN.fullmatch(candidate)[3]
        if revisions.setdefault(repo, commit) != commit:
            return False
    return True


def was_cut(value):
    if isinstance(value, dict):
        return value.get("cut") is True or any(map(was_cut, value.values()))
    return isinstance(value, list) and any(map(was_cut, value))


def context(command, anchor, repo=None):
    """Check the exact pin first. A symbol pin alone can hide a second definition."""
    def fetch(pin):
        body = call(command, "read", dict(anchor=pin, verbosity="detailed", max_lines=2000))
        if was_cut(body):
            raise Incomplete
        first, lines = code_span(body, pin)
        # Only Exograph can resolve overlapping configured repository IDs.
        if repo is not None and body["loc"]["repo"] != repo:
            raise Incomplete
        return body, first, lines

    body, first, lines = fetch(anchor)
    place, fragment, commit = PIN.fullmatch(anchor).groups()
    if fragment is None:
        return body, lines, body["loc"], lines
    file, _, whole = fetch(f"code://{place}@{commit}")
    loc = body["loc"]
    if (any(file["loc"][key] != loc[key] for key in ("repo", "path", "commit"))
            or whole[first - 1:first - 1 + len(lines)] != lines):
        raise Incomplete
    if "symbol" in loc:
        for reply in (body, file):
            if not any(item["loc"] == loc for item in reply["outline"]):
                raise Incomplete
    return file, whole, loc, lines


def unique_span(spans):
    if not spans:
        return dict(status="mismatch")
    if len(spans) > 1:
        return dict(status="ambiguous")
    return dict(status="matched", lines=list(spans[0]))


def compare_at(command, anchor, entry, repo=None):
    unknown = dict(status="incomplete")
    try:
        file, whole, loc, lines = context(command, anchor, repo)
    except (Invalid, *UNAVAILABLE):
        return dict(address="incomplete", support="incomplete", symbol=unknown,
                    quote=unknown, condition=unknown)

    first, last = loc.get("lines", [1, len(lines)])
    quote = unique_span(occurrences(entry["quote"], first, lines))
    condition = unique_span(occurrences(entry["condition"], 1, whole))
    try:
        spans = symbol_spans(file, entry["symbol"], 1, len(whole))
        if (loc.get("symbol", entry["symbol"]) != entry["symbol"]
                or not any(start <= last and end >= first for start, end in spans)):
            spans = []
        symbol = unique_span(spans)
    except UNAVAILABLE:
        symbol = unknown
    result = dict(anchor=anchor, address="verified", symbol=symbol, quote=quote, condition=condition)
    statuses = {item["status"] for item in (symbol, quote, condition)}
    for status in ("incomplete", "ambiguous", "mismatch"):
        if status in statuses:
            return dict(result, support=status)
    start, end = quote["lines"]
    if start < symbol["lines"][0] or end > symbol["lines"][1]:
        return dict(result, support="mismatch", reason="outside_symbol")
    if condition["lines"][1] + 1 != start:
        return dict(result, support="mismatch", reason="not_adjacent")
    return dict(result, support="matched")


def compare(command, entry, candidate, repo=None):
    before = compare_at(command, entry["anchor"], entry, repo)
    after = compare_at(command, candidate, entry, repo)
    return dict(ok=before["support"] == after["support"] == "matched", before=before, after=after)


def compare_batch(command, entries):
    results = []
    for number, item in enumerate(entries, 1):
        result = compare(command, item["original"], item["reviewed_candidate"], item["repo"])
        results.append(dict(premise=number, **result))
    matched = sum(result["ok"] for result in results)
    return dict(ok=matched == len(results), matched=matched, partial=0 < matched < len(results),
                results=results)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--support", action="store_true",
                      help="check exact symbol and quoted lines at each code anchor")
    mode.add_argument("--reviewed-candidate", action="append", metavar="PIN",
                      help="compare one original predicate with a manually reviewed code pin")
    mode.add_argument("--reviewed-batch", action="store_true",
                      help="compare every original and reviewed pin in a trusted local manifest")
    mode.add_argument("--on", default=datetime.now(timezone.utc).date().isoformat(),
                      help="effective day YYYY-MM-DD (default today UTC)")
    check = "predicates" if "--support" in sys.argv[1:] else "structure"
    if any(arg.split("=", 1)[0] == "--reviewed-candidate" for arg in sys.argv[1:]):
        check = "comparison"
    if "--reviewed-batch" in sys.argv[1:]:
        check = "reviewed_batch"
    try:
        args = parser.parse_args()
        on = day(args.on)
        if sys.stdin is None:
            raise ValueError
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        citations = decode(raw)
        if not isinstance(citations, list) or not 1 <= len(citations) <= MAX_CITATIONS:
            raise ValueError
        if args.reviewed_batch:
            if not manifest(citations):
                raise ValueError
        elif args.reviewed_candidate:
            if (len(citations) != 1 or len(args.reviewed_candidate) != 1
                    or not comparison(citations[0], args.reviewed_candidate[0])):
                raise ValueError
        elif not all(map(predicate if args.support else location, citations)):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        print(json.dumps({"ok": False, "check": check, "error": "invalid_input"}))
        return 2

    command = [args.binary, "call", "--root", args.root, "--as", args.actor]
    for owner in args.owners:
        command.extend(["--for", owner])
    if args.reviewed_batch or args.reviewed_candidate:
        if args.reviewed_batch:
            report = compare_batch(command, citations)
        else:
            report = compare(command, citations[0], args.reviewed_candidate[0])
        ok = report.pop("ok")
        print(json.dumps(dict(ok=ok, check=check, semantic_support="not_checked", **report)))
        return 0 if ok else 1
    if args.support:
        results = [check_code(command, entry) for entry in citations]
        ok = all(result["support"] == "matched" for result in results)
        print(json.dumps(dict(ok=ok, check=check, semantic_support="not_checked", results=results)))
        return 0 if ok else 1
    results = verify(command, citations, on)
    ok = all(result["status"] == "verified" for result in results)
    print(json.dumps({"ok": ok, "check": "structure", "on": args.on, "results": results}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
