#!/usr/bin/env python3
"""Verify a JSON list of observation locations from detailed Exograph reads."""

import argparse
from datetime import date, datetime, timezone
import json
import re
import subprocess
import sys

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


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--on", default=datetime.now(timezone.utc).date().isoformat(),
                        help="effective day YYYY-MM-DD (default today UTC)")
    try:
        args = parser.parse_args()
        on = day(args.on)
        if sys.stdin is None:
            raise ValueError
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        citations = decode(raw)
        if (not isinstance(citations, list) or not 1 <= len(citations) <= MAX_CITATIONS
                or not all(map(location, citations))):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        print(json.dumps({"ok": False, "check": "structure", "error": "invalid_input"}))
        return 2

    command = [args.binary, "call", "--root", args.root, "--as", args.actor]
    for owner in args.owners:
        command.extend(["--for", owner])
    results = verify(command, citations, on)
    ok = all(result["status"] == "verified" for result in results)
    print(json.dumps({"ok": ok, "check": "structure", "on": args.on, "results": results}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
