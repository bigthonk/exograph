#!/usr/bin/env python3
"""Check a submitted endorsement against one exact decision revision, without writing."""

import argparse
import datetime
import json
import os
import re
import sys

import record
from endorsement import endorsement_in


def reference(value):
    path, _, line_id = value.rpartition("#^")
    if not path or not re.fullmatch("[0-9a-f]{12}", line_id):
        raise argparse.ArgumentTypeError("expected NOTE.md#^LINE_ID")
    return path, line_id


def day(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("expected YYYY-MM-DD")
    return datetime.date.fromisoformat(value)


def boundary(value):
    """Year and month bounds start on their first day (contract 4.2)."""
    if len(value) == 4:
        value += "-01-01"
    elif len(value) == 7:
        value += "-01"
    return day(value)


class Reader:
    """Keep the exact locations used by read and links, including file checksums."""

    def __init__(self, client, vault, on):
        self.client, self.vault, self.on = client, vault, on
        self.notes = {}
        self.relations = {}

    def read(self, path):
        body = self.client.must("read", vault=self.vault, note=path, verbosity="detailed")
        loc = body["loc"]
        if (body["truncated"] or body.get("next") or record.was_cut(body) or not loc["checksum"]
                or loc["vault"] != self.vault or loc["note"] != path):
            raise record.Stop("incomplete or different note")
        return body

    def line(self, path, line_id):
        if path not in self.notes:
            self.notes[path] = self.read(path)
        note = self.notes[path]
        line, = [row for row in note["lines"] if row["loc"]["line_id"] == line_id]
        number = line["loc"]["lines"][0]
        if (number < 1 or line["loc"] != dict(note["loc"], lines=[number, number], line_id=line_id)
                or record.line_id(record.lines_of(note["text"])[number - 1]) != line_id):
            raise record.Stop("line and location disagree")
        replacements = [loc for row in note.get("superseded", []) if row["line"] == number for loc in row["by"]]
        if replacements != line.get("superseded_by", []):
            raise record.Stop("inconsistent corrections")
        return line

    def follow(self, loc):
        if loc["vault"] != self.vault:
            raise record.Stop("outside the requested vault")
        line = self.line(loc["note"], loc["line_id"])
        if line["loc"] != loc:
            raise record.Stop("different revision")
        return line

    def links(self, line):
        loc = line["loc"]
        key = record.key_of(loc)
        if key not in self.relations:
            body = self.client.must("links", vault=self.vault, note=loc["note"], line_id=loc["line_id"],
                                    direction="both", kind=["relation"], limit=200)
            if body["more"] or body.get("cursor") or record.was_cut(body):
                raise record.Stop("incomplete links")
            edges = body["edges"]
            if any(loc not in (e["from"], e["to"]) for e in edges):
                raise record.Stop("links from a different revision")
            incoming = [e["from"] for e in edges if e["name"] == "supersedes" and e["to"] == loc]
            if incoming != line.get("superseded_by", []):
                raise record.Stop("corrections changed or missing")
            self.relations[key] = edges
        return self.relations[key]

    def target(self, line, relation):
        """A resolved pointer gives the ID. Its directed edge gives the actual path."""
        pointer, = line["pointers"]
        target, = [e["to"] for e in self.links(line)
                   if e["kind"] == "relation" and e["name"] == relation and e["from"] == line["loc"]]
        if (pointer["type"] != relation or pointer["resolved"] is not True
                or pointer["line_id"] != target["line_id"]):
            raise record.Stop("unconfirmed pointer")
        other = self.follow(target)
        if not any(e["name"] == relation and e["from"] == line["loc"] and e["to"] == target
                   for e in self.links(other)):
            raise record.Stop("missing reverse link")
        return other

    def current(self, line):
        # An explicit effective end can extend past a visible replacement. Check both.
        valid = line["valid"]
        active = boundary(valid["from"]) <= self.on and ("to" not in valid or self.on < boundary(valid["to"]))
        self.links(line)
        if not line.get("superseded_by"):
            return active
        # Only a direct successor closes this line (contract 4.2). A correction
        # of that successor can have an earlier start without replacing this one.
        successor, = line["superseded_by"]
        newer = self.follow(successor)
        if newer["category"] != "supersedes" or self.target(newer, "supersedes") != line:
            raise record.Stop("unconfirmed correction")
        # The index also closes a line from a correction's stamp when it has no
        # observation or effective date. A stamp alone never dates an approval.
        start = newer["valid"]["from"] if "valid" in newer else newer["written"]
        return self.on < boundary(start) and active

    def decision(self, line):
        """Trace a correction to a decision, never to a review or another record part."""
        seen = set()
        while line["category"] == "supersedes":
            key = record.key_of(line["loc"])
            if key in seen:
                raise record.Stop("cyclic corrections")
            seen.add(key)
            older = self.target(line, "supersedes")
            if older.get("superseded_by") != [line["loc"]]:
                raise record.Stop("ambiguous history")
            line = older
        if line["category"] != "decision":
            raise record.Stop("not a decision")

    def check(self, decision, endorsement):
        rule, review = self.line(*decision), self.line(*endorsement)
        self.decision(rule)
        if (review["category"] != "endorsed" or review["provenance"] != "stated"
                or not endorsement_in(self.notes[endorsement[0]], review)):
            raise record.Stop("no stated endorsement")
        target = self.target(review, "endorses")
        submitted = self.current(review)
        current = self.current(rule)
        # A correction can come from another note without changing this note's bytes.
        for path, before in self.notes.items():
            if self.read(path) != before:
                raise record.Stop("evidence changed")
        if not submitted:
            return "pending_reapproval"
        if not current or target["loc"] != rule["loc"]:
            return "orphaned_endorsement"
        return "usable"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="chain", action="append", default=[])
    parser.add_argument("--binary")
    parser.add_argument("--vault", required=True)
    parser.add_argument("--decision", required=True, type=reference, metavar="NOTE.md#^ID")
    parser.add_argument("--endorsement", required=True, type=reference, metavar="NOTE.md#^ID")
    parser.add_argument("--on", type=day, default=datetime.date.today(), metavar="YYYY-MM-DD")
    args = parser.parse_args()
    try:
        binary = record.find_binary(args.binary)
        with record.Client(binary, os.path.abspath(args.root), args.chain + [args.actor]) as client:
            try:
                status = Reader(client, args.vault, args.on).check(args.decision, args.endorsement)
            except (record.Stop, RuntimeError, OSError, KeyError, ValueError, TypeError, IndexError):
                # Do not expose server diagnostics or distinguish hidden from absent notes.
                status = "missing_evidence"
    except (SystemExit, OSError, record.Stop, RuntimeError):
        parser.error("cannot run the session, check --binary, --root, --as and --for")
    print(json.dumps(dict(status=status, usable=status == "usable", on=args.on.isoformat())))
    return {"usable": 0, "missing_evidence": 3}.get(status, 1)


if __name__ == "__main__":
    sys.exit(main())
