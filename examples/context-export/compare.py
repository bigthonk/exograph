#!/usr/bin/env python3
"""Recheck the lines of an approved context copy against one locally selected note."""

import argparse
from collections import Counter
import datetime
import hashlib
import json
import os
import re
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import context_export as ce


class LocalRead:
    """One-shot read. Starting a stdio server would also start its indexer and event log."""

    def __init__(self, args):
        self.who = args.who
        self.command = [args.binary, "call", "--root", args.root, "--as", args.who]
        if args.principal:
            self.command += ["--for", args.principal]

    def call(self, tool, args):
        if tool != "read":
            raise ValueError("only read is supported")
        result = subprocess.run(self.command + ["read", json.dumps(args)], capture_output=True,
                                stdin=subprocess.DEVNULL, check=True, timeout=30)
        body = json.loads(result.stdout)
        if ce.is_cut(body):
            return True, body  # read_note retries from the beginning with smaller pages.
        if not isinstance(body.get("lines"), list) or type(body["truncated"]) is not bool:
            raise ValueError
        # Detailed reads give the exact note bytes in contiguous pages. Lost
        # pages or a lossy UTF-8 decode could otherwise look like a withdrawal.
        if "lines" not in args:
            self.checksum = hashlib.sha256()
        self.checksum.update(body["text"].encode())
        if not body["truncated"] and body["loc"]["checksum"] != "sha256:" + self.checksum.hexdigest():
            raise ValueError
        return True, body


def read_file(path, limit):
    """A bounded regular file selected on the command line. Never derive a path from the packet."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data


def packet(args):
    raw = read_file(args.manifest, 2 * ce.BUDGETS[1])
    if ce.digest(raw) != args.approved:
        raise ValueError
    data = json.loads(raw)
    if (type(data["version"]) is not int or data["version"] != 1
            or not data["items"] or not isinstance(data["items"], list)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["location"])
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["revision"])
            or ce.digest(read_file(args.copy, ce.BUDGETS[1])) != data["copy"]):
        raise ValueError
    for item in data["items"]:
        if (type(item["line"]) is not int or item["line"] <= 0 or item["kind"] not in ce.KINDS
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["hash"])):
            raise ValueError
    return data


def status(item, current, selection, same_revision):
    matches = current.get(item["hash"], [])
    if not matches:
        # Only a complete new revision of this very note can establish removal.
        return "unverifiable" if same_revision else "withdrawn"
    if len(matches) != 1:
        return "unverifiable"
    line = matches[0]
    state = selection.states[line.number]
    if state == "replaced":
        return "replaced"
    if state == "ended" and line.own_end:
        return "withdrawn"
    if state == "holds" and selection.kind(line) == item["kind"]:
        return "unchanged"
    return "unverifiable"


def compare(args, data):
    client = ce.Replay(ce.RESPONSES) if args.replay else LocalRead(args)
    note = ce.read_note(client, args.note, args.vault)
    if (ce.location(note) != data["location"]
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", note.checksum)):
        raise ValueError
    current = {}
    for line in note.lines:
        # read expands partial dates to their first day. Recognize a written
        # end even when the note spells it as a month or a year.
        ends = ce.OWN_END.findall(line.text)
        if ends and line.end == ends[-1] + "-01" * (2 - ends[-1].count("-")):
            line.own_end = True
        current.setdefault(ce.digest(line.text.encode()), []).append(line)
    selection = ce.Selection(note, args.on)
    original = Counter(item["hash"] for item in data["items"])
    return ["unverifiable" if original[item["hash"]] > 1 else
            status(item, current, selection, note.checksum == data["revision"])
            for item in data["items"]]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("note", help="local note title or vault-relative path to reopen")
    parser.add_argument("--vault")
    parser.add_argument("--copy", required=True, metavar="FILE")
    parser.add_argument("--manifest", required=True, metavar="FILE")
    parser.add_argument("--approved", required=True, help="digest of the pair kept from the preview")
    parser.add_argument("--on", type=ce.day_of, default=datetime.date.today().isoformat())
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--replay", action="store_true", help="use the Tern recording")
    source.add_argument("--root")
    parser.add_argument("--as", dest="who", metavar="IDENTITY")
    parser.add_argument("--for", dest="principal", metavar="PERSON")
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args(argv)
    if args.replay and (args.who or args.principal):
        parser.error("the replay has a fixed caller")
    if not args.replay and not (args.root and args.who):
        parser.error("give --root and --as")
    try:
        data = packet(args)
    except (OSError, ValueError, LookupError, TypeError, RecursionError):
        print("Packet unverifiable")
        return 2
    try:
        results = compare(args, data)
    except (ce.ExportError, OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError,
            AttributeError, RecursionError):
        # A missing note and one outside this caller's reach must look the same.
        results = ["unverifiable"] * len(data["items"])
    for item, result in zip(data["items"], results):
        print("L%d %s" % (item["line"], result))
    if "unverifiable" in results:
        return 2
    return 0 if all(result == "unchanged" for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
