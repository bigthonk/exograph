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
import exchange


class Withheld(ce.ExportError):
    """The first read found no note in this scope. It might not exist."""


class LocalRead:
    """One-shot read. Starting a stdio server would also start its indexer and event log."""

    def __init__(self, args):
        self.replay = ce.Replay(ce.RESPONSES) if args.replay else None
        self.who = self.replay.who if self.replay else " > ".join([*args.chain, args.who])
        self.command = [args.binary, "call", "--root", args.root, "--as", args.who]
        for identity in args.chain:
            self.command += ["--for", identity]

    def call(self, tool, args):
        if tool != "read":
            raise ValueError("only read is supported")
        if self.replay:
            ok, body = self.replay.call(tool, args)
        else:
            result = subprocess.run(self.command + ["read", json.dumps(args)], capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=30)
            ok, body = result.returncode == 0, json.loads(result.stdout)
        if not ok:
            if "lines" not in args and body.get("error", {}).get("code") == "not_found":
                raise Withheld
            raise ValueError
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


def evidence(line, kind):
    """Check only the reference metadata in this caller's detailed read."""
    obs = line.obs
    if kind in ce.UNRESOLVED:
        return "missing_confirmation"
    drift = [anchor["drift"] for anchor in obs["anchors"]]
    if any(state in ("changed", "gone") for state in drift):
        return "outdated"
    if any(source["resolved"] is False for source in obs["sources"]):
        return "withheld"
    if (any(state != "none" for state in drift)
            or any(ref["resolved"] is not True for ref in obs["sources"] + obs["pointers"])
            or not (obs["sources"] or drift or obs.get("unsourced"))):
        return "missing_confirmation"
    return "verified"


def status(item, current, selection, same_revision, recipient):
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
        return evidence(line, item["kind"]) if recipient else "unchanged"
    return "unverifiable"


def compare(args, data, client):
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
    results = ["unverifiable" if original[item["hash"]] > 1 else
               status(item, current, selection, note.checksum == data["revision"], args.recipient)
               for item in data["items"]]
    return results, current, selection


def entry_ids(approved, count):
    # Bind positions to the approved pair. Neither current content nor raw
    # line numbers, names or hashes go into the report or refresh request.
    return [hashlib.sha256(f"context-export:item:{approved}:{i}".encode()).hexdigest()[:24]
            for i in range(count)]


def recipient_report(args, results, entries, key):
    states = {"verified": "verified", "withheld": "withheld", "outdated": "outdated",
              "replaced": "outdated", "withdrawn": "outdated"}
    rows = {entry: states.get(result, "missing_confirmation") for entry, result in zip(entries, results)}
    if args.refresh:
        requested = set(args.refresh)
        if len(requested) != len(args.refresh) or any(
                entry not in rows or rows[entry] == "verified" for entry in requested):
            print("Invalid refresh selection")
            return 2
        selected = [entry for entry in rows if entry in requested]
        text = exchange.request(key, args.approved, selected)
    else:
        text = "".join(f"{entry} {state}\n" for entry, state in rows.items())
    print("PREVIEW")
    print(text, end="")
    if args.out is not None:
        try:
            print('Type "export" to write this preview. Anything else cancels.', flush=True)
            if sys.stdin.readline().strip() != "export":
                print("Cancelled")
                return 1
            ce.write(args.out, text)
            print("Exported")
        except KeyboardInterrupt:
            return 1
        except (ce.ExportError, OSError, ValueError):
            print("Export failed")
            return 2
    if args.refresh:
        return 0
    if "withheld" in rows.values() or "missing_confirmation" in rows.values():
        return 2
    return int("outdated" in rows.values())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("note", help="local note title or vault-relative path to reopen")
    parser.add_argument("--vault")
    parser.add_argument("--copy", required=True, metavar="FILE")
    parser.add_argument("--manifest", required=True, metavar="FILE")
    parser.add_argument("--approved", required=True, help="digest of the pair kept from the preview")
    parser.add_argument("--recipient", action="store_true", help="preview an ID-only evidence report")
    parser.add_argument("--refresh", action="append", metavar="ID",
                        help="preview a request for this unverified item instead (repeatable)")
    parser.add_argument("--exchange", metavar="FILE", help="private invitation from exchange.py")
    parser.add_argument("--resolve", metavar="FILE", help="consume a return and preview repairs locally")
    parser.add_argument("--out", metavar="FILE", help="ask before writing the recipient preview")
    parser.add_argument("--on", type=ce.day_of, default=datetime.date.today().isoformat())
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--replay", action="store_true", help="use the Tern recording")
    source.add_argument("--root")
    parser.add_argument("--as", dest="who", metavar="IDENTITY")
    parser.add_argument("--for", dest="chain", action="append", default=[], metavar="IDENTITY",
                        help="earlier caller, in chain order (repeatable)")
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args(argv)
    if (args.refresh or args.out is not None) and not args.recipient:
        parser.error("--refresh and --out require --recipient")
    if args.resolve is not None and (args.recipient or not args.exchange):
        parser.error("--resolve needs --exchange and the sender's scope")
    if args.exchange is not None and not (args.refresh or args.resolve):
        parser.error("--exchange needs --refresh or --resolve")
    if args.replay and (args.who or args.chain):
        parser.error("the replay has a fixed caller")
    if not args.replay and not (args.root and args.who):
        parser.error("give --root and --as")
    try:
        data = packet(args)
    except (OSError, ValueError, LookupError, TypeError, RecursionError):
        print("Packet unverifiable")
        return 2
    entries = entry_ids(args.approved, len(data["items"]))
    key, indices = None, []
    if args.exchange is not None:
        try:
            token = read_file(args.exchange, exchange.INVITE_SIZE)
            key = exchange.invitation_key(token, args.approved)
            if args.resolve:
                raw = read_file(args.resolve, len(exchange.request(key, args.approved, entries)))
                indices = exchange.consume(key, args.approved, raw, entries)
        except (OSError, RuntimeError, ValueError):
            print("Invalid or spent request")
            return 2
    try:
        client = LocalRead(args)
        results, current, selection = compare(args, data, client)
        if args.resolve:
            print("Local only. Nothing sent. The recipient must check each new pair afresh.")
            complete = True
            for i in indices:
                item = data["items"][i]
                print(entries[i], "L%d" % item["line"], results[i])
                if not exchange.preview(item, results[i], current, selection, client.who):
                    print("No safe single-item preview. Review locally.")
                    complete = False
            return 0 if complete else 2
    except Withheld:
        results = ["withheld" if args.recipient else "unverifiable"] * len(data["items"])
    except (ce.ExportError, OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError,
            AttributeError, RecursionError):
        # Never include diagnostics from a scoped read in either report.
        results = ["unverifiable"] * len(data["items"])
    if args.resolve:
        print("Cannot verify locally")
        return 2
    if args.recipient:
        return recipient_report(args, results, entries, key)
    for item, result in zip(data["items"], results):
        print("L%d %s" % (item["line"], result))
    if "unverifiable" in results:
        return 2
    return 0 if all(result == "unchanged" for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
