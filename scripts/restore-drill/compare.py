#!/usr/bin/env python3
"""Preview write lineage in two authorized, whole-note detailed read answers.

See COMPARE.md for collection instructions and exit codes.
"""

import argparse
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drill import checked_path, note_location, regular, require, span  # noqa: E402


@dataclass
class Observation:
    side: str
    number: int
    body: str
    write: str | None
    author: dict | None


def recorded(author):
    if not isinstance(author, dict) or author.get("origin") != "record" or author.get("cut"):
        return None
    for field in ("model", "harness"):
        trust = field + "_trust"
        if field in author or trust in author:
            if (not isinstance(author.get(field), str)
                    or author.get(trust) not in ("configured", "client-reported")):
                return None
    chain = author.get("chain")
    owners = author.get("owners")
    record_id = author.get("id")
    if (isinstance(chain, list) and chain and chain[-1] == author.get("actor")
            and all(isinstance(name, str) and name for name in chain)
            and isinstance(owners, dict)
            and all(isinstance(owner, str) and owner for owner in owners.values())
            and all(name in owners for name in chain if name.startswith("agent:"))
            and author.get("kind") in ("human", "ai", "mixed", "unknown")
            and author.get("identity_trust") in ("local", "credential")
            and isinstance(record_id, str) and re.fullmatch("[a-f0-9]{8}", record_id)):
        return author
    return None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def read_export(path, side):
    require(regular(path.lstat()))
    with path.open("rb") as source:
        data = source.read(1024 * 1024 + 1)
    require(len(data) <= 1024 * 1024)
    answer = json.loads(data, object_pairs_hook=unique_fields)
    require("error" not in answer and not answer.get("cut"))
    require(answer["truncated"] is False and "next" not in answer)
    loc = answer["loc"]
    note_location(loc)
    require(loc.keys() == {"vault", "note", "checksum"} and answer["vaults"] == [loc["vault"]])
    require("sha256:" + digest(answer["text"]) == loc["checksum"])
    raw = answer["text"].split("\n")
    rows = []
    previous = 0
    for line in answer["lines"]:
        require(not line.get("cut"))
        at = line["loc"]
        span(at["lines"])
        first, last = at["lines"]
        require(previous < first == last <= len(raw))
        previous = first
        # Check the binding to the note, but compare the full body even if
        # two different bodies happen to have the same short ID (§4.4).
        body = raw[first - 1].lstrip().removeprefix("- ").rstrip()
        require(body and at == dict(loc, lines=[first, first], line_id=digest(body)[:12]))
        write = line.get("write_id")
        if not isinstance(write, str) or not re.fullmatch(r"[a-f0-9]{12}\.[1-9][0-9]*", write):
            write = None
        rows.append(Observation(side, first, body, write, recorded(line.get("author"))))
    require(rows)
    return (loc["vault"], loc["note"]), rows


def positions(rows):
    return {side: [row.number for row in rows if row.side == side] for side in ("left", "right")}


def classify_write(rows, by_body):
    if any(not row.write or not row.author for row in rows):
        return "incomplete_lineage"
    author = rows[0].author
    if any(row.author != author for row in rows):
        return "conflicting_attribution"

    left = [row.body for row in rows if row.side == "left"]
    right = [row.body for row in rows if row.side == "right"]
    peers = [peer for body in set(left + right) for peer in by_body[body]]
    if any(peer.author and peer.author != author for peer in peers):
        return "conflicting_attribution"
    if left and right and left != right:
        # One append can contain several observations, including repeats.
        # A different surviving batch under that ID needs investigation.
        if any(not peer.write for peer in peers):
            return "incomplete_lineage"
        return "conflicting_attribution"
    return "shared_history" if left and right else "one_sided"


def classify_attempt(rows, by_body, writes):
    # Only two unmatched writes can establish separate attempts. A match
    # already present in both copies may predate either client's new work.
    opposite = {writes.get(peer.write, "incomplete_lineage")
                for body in {row.body for row in rows}
                for peer in by_body[body] if peer.side != rows[0].side}
    if "one_sided" in opposite:
        return "independent_attempt"
    if opposite - {"shared_history"}:
        return "incomplete_lineage"
    return "one_sided"


def compare(left, right):
    left, right = checked_path(left), checked_path(right)
    require(not left.samefile(right))
    subject, a = read_export(left, "left")
    other, b = read_export(right, "right")
    require(subject == other)
    by_write = defaultdict(list)
    by_body = defaultdict(list)
    for row in a + b:
        # A missing ID never groups two occurrences, even in the same note.
        by_write[row.write or (row.side, row.number)].append(row)
        by_body[row.body].append(row)
    writes = {key: classify_write(rows, by_body) for key, rows in by_write.items()}
    preview = []
    for key, rows in by_write.items():
        result = writes[key]
        if result == "one_sided":
            result = classify_attempt(rows, by_body, writes)
        preview.append(dict(positions(rows), classification=result))
    matches = [positions(rows) for rows in by_body.values() if len(rows) > 1]
    return {"preview": preview, "matching_lines": matches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    args = parser.parse_args()
    try:
        report = compare(args.left, args.right)
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError):
        print(json.dumps({"error": "incomplete_lineage"}))
        return 2
    print(json.dumps(report, indent=2))
    return int(any(row["classification"] != "shared_history" for row in report["preview"]))


if __name__ == "__main__":
    sys.exit(main())
