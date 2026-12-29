#!/usr/bin/env python3
"""Judge a normalized hall replay. No server, fixture generator or model required."""

import argparse
import json
from pathlib import Path
import sys


# Fixed by hand, independently of the write script and example response.
SEATING = ["seats-1", "mentions", "capacity-note-1"]
PAGES = [
    (None, "p2", "seats-1", [[SEATING]]),
    ("p2", "p3", "tickets-1", [[["tickets-1", "mentions", "seating-note-1"], SEATING]]),
    ("p3", "p4", "lunch-1", [[["lunch-1", "served", "capacity-note-1"]]]),
    ("p4", None, "music-1", []),
]
REVIEWS = [
    ("r1", "seats-1", "revise", "hall-2", "2026-06-04T09:01:00Z"),
    ("r2", "lunch-1", "retain", "plan-1", "2026-06-04T09:02:00Z"),
]


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def require(value, expected, where):
    """Exact JSON types and closed objects. Never print supplied data or keys."""
    if type(value) is not type(expected):
        raise ValueError(where)
    if isinstance(expected, dict):
        if value.keys() != expected.keys():
            raise ValueError(where + " fields")
        for key, item in expected.items():
            require(value[key], item, f"{where}.{key}")
    elif isinstance(expected, list):
        if len(value) != len(expected):
            raise ValueError(where + " length")
        for i, item in enumerate(expected):
            require(value[i], item, f"{where}[{i}]")
    elif value != expected:
        raise ValueError(where)


def check(answer):
    pages = [
        dict(cursor=cursor, next=following, paths=paths, candidate=dict(
            revision=revision, reason="decision", observed="2026-06-01",
            valid=["2026-06-01", None]))
        for cursor, following, revision, paths in PAGES
    ]
    reviews = [
        dict(id=key, candidate=revision, verdict=verdict, evidence=evidence,
             reviewer="bea", provenance="human", recorded_at=time)
        for key, revision, verdict, evidence, time in REVIEWS
    ]
    require(answer, dict(
        version=1,
        case=dict(project="fair", scope="org", event="e1", reader="bea"),
        before=dict(through=5, prior="hall-1", complete=True, pages=pages),
        correction=dict(commit=6, revision="hall-2", recorded_at="2026-06-04T09:00:00Z",
                        observed="2026-06-03", valid=["2026-06-02", None]),
        inspected=["tickets-1"],
        reviews=reviews,
    ), "replay")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    args = parser.parse_args()
    try:
        raw = args.artifact.read_text(encoding="utf-8")
        check(json.loads(raw, object_pairs_hook=unique))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        sys.exit("FAIL unreadable replay")
    except ValueError as error:
        sys.exit(f"FAIL {error}")
    print("PASS 4 decisions, 2 verdicts, 2 unknown")


if __name__ == "__main__":
    main()
