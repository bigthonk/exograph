"""Can a decision rely on the absence of a finding in an inspection window?"""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from results import Session, SOURCE, Stop, unique


def timestamp(value):
    """True for canonical UTC seconds, which sort in time order."""
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return value == parsed.isoformat() + "Z"


def label(value):
    return isinstance(value, str) and value.isprintable() and value.strip() == value and bool(value)


def report(session, vault, note):
    """A prefix or a different note could hide a later event."""
    body = session.found("read", vault=vault, note=note, max_lines=2000)
    if not body or body.get("cut") or body["truncated"]:
        return None
    text = body["text"]
    checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    loc = dict(vault=vault, note=note, checksum=checksum)
    if any(body["loc"].get(k) != v for k, v in loc.items()):
        return None
    lines = text.split("\n")
    if lines[0].rstrip("\r") != "# Inspection":
        return None
    return loc, lines[1:]


def classify(row, window):
    """One inspection per source. Events stand on their own, even after a failed scan."""
    if not isinstance(row, dict):
        return "invalid"
    if row.keys() == {"scope", "finding", "at"}:
        if not (timestamp(row["at"]) and label(row["scope"]) and label(row["finding"])):
            return "invalid"
        if (row["scope"] == window["scope"] and row["finding"] == window["finding"]
                and window["start"] <= row["at"] < window["end"]):
            return "event"
        return None
    if not window.keys() <= row.keys():
        return "invalid"
    if any(row[k] != v for k, v in window.items()):
        return "mismatched window"
    fields = row.keys() - window.keys()
    if fields == {"observation"} and row["observation"] == "absent":
        return "absent"
    if fields != {"status", "pages", "read"}:
        return "invalid"
    if row["status"] != "complete":
        if row["status"] in ("timeout", "restricted"):
            return "coverage " + row["status"]
        return "incomplete coverage"
    pages, read = row["pages"], row["read"]
    if (type(pages) is not int or pages < 1 or not isinstance(read, list)
            or len(read) != pages or any(type(p) is not int for p in read)
            or sorted(read) != list(range(1, pages + 1))):
        return "page gap"
    return "coverage"


def inspect_source(session, vault, note, window):
    try:
        source = report(session, vault, note)
    except Stop:
        source = None
    if source is None:
        return [], ["unavailable or incomplete source"]
    loc, lines = source
    citations = []
    problems = []
    for number, line in enumerate(lines, 2):
        if not line.strip():
            continue
        try:
            kind = classify(json.loads(line, object_pairs_hook=unique), window)
        except (ValueError, RecursionError, Stop):
            kind = "invalid"
        if kind is None:
            continue
        citations.append(dict(loc, lines=[number, number], kind=kind))
        if kind not in ("coverage", "absent", "event"):
            problems.append(kind)

    kinds = [c["kind"] for c in citations]
    if kinds.count("coverage") != 1:
        problems.append("need one complete coverage record")
    if kinds.count("absent") != 1:
        problems.append("need one explicit negative observation")
    return citations, problems


def explain(session, sources, window):
    citations, gaps = [], []
    for vault, note in sources:
        rows, problems = inspect_source(session, vault, note, window)
        citations.extend(rows)
        gaps.extend(problems)
    if any(c["kind"] == "event" for c in citations):
        status = "contradicted"
        reason = "A source records an event in the window. Do not rely on its absence."
    elif gaps or not sources:
        status = "unknown"
        reason = ", ".join(dict.fromkeys(gaps)) or "no sources"
    else:
        status = "supported"
        reason = "Every selected source records complete coverage and an explicit absence."
    return dict(window=window, status=status, reason=reason, citations=citations)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--as", required=True, dest="actor")
    parser.add_argument("--source", nargs=2, metavar=("VAULT", "NOTE"), action="append", required=True)
    for field in ("scope", "finding", "start", "end"):
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    if not label(args.scope) or not label(args.finding):
        parser.error("Give a scope and finding without outer whitespace.")
    if not timestamp(args.start) or not timestamp(args.end) or args.start >= args.end:
        parser.error("Give an increasing UTC window in YYYY-MM-DDTHH:MM:SSZ format.")
    if any(not SOURCE.fullmatch(note) for _, note in args.source):
        parser.error("Choose Markdown paths under sources/.")
    window = dict(scope=args.scope, finding=args.finding, start=args.start, end=args.end)
    binary = shutil.which(os.environ.get("EXOGRAPH_BINARY", "exograph"))
    if not binary:
        raise Stop("Set EXOGRAPH_BINARY to the executable or put exograph on PATH.")
    config = dict(root=str(args.root.resolve()), project=None, binary=binary)
    with Session(config, [args.actor]) as session:
        return explain(session, args.source, window)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, sort_keys=True))
    except (Stop, OSError) as error:
        sys.exit(str(error))
