#!/usr/bin/env python3
"""Recheck the lines of an approved context copy against one locally selected note."""

import argparse
from collections import Counter
import datetime
import hashlib
import hmac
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
import reader


class Withheld(ce.ExportError):
    """The first read found no note in this scope. It might not exist."""


class RevisionChanged(ce.ExportError):
    """A continuation page belongs to another revision of the selected note."""


class UnrelatedReply(ValueError):
    """The scoped read contradicts the reply's claimed lineage."""


class LocalRead:
    """One-shot read. Starting a stdio server would also start its indexer and event log."""

    def __init__(self, args, *, record_pages=False):
        self.pages = [] if record_pages else None
        self.replay = ce.Replay(ce.RESPONSES) if args.replay else None
        self.who = self.replay.who if self.replay else " > ".join([*args.chain, args.who])
        self.command = [args.binary, "call", "--root", args.root, "--as", args.who]
        for identity in args.chain:
            self.command += ["--for", identity]

    def page(self, tool, args):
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
        return body

    def call(self, tool, args):
        body = self.page(tool, args)
        if ce.is_cut(body):
            return True, body  # read_note retries from the beginning with smaller pages.
        if not isinstance(body.get("lines"), list) or type(body["truncated"]) is not bool:
            raise ValueError
        # Detailed reads give the exact note bytes in contiguous pages. Lost
        # pages or a lossy UTF-8 decode could otherwise look like a withdrawal.
        loc = body["loc"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", loc["checksum"]):
            raise ValueError
        if "lines" not in args:
            self.checksum = hashlib.sha256()
            self.revision = loc["checksum"]
            if self.pages is not None:
                self.pages.clear()
        elif loc["note"] != args["note"] or loc["vault"] != args["vault"]:
            raise ValueError
        elif loc["checksum"] != self.revision:
            raise RevisionChanged
        self.checksum.update(body["text"].encode())
        if not body["truncated"] and self.revision != "sha256:" + self.checksum.hexdigest():
            raise ValueError
        # A single-page answer already rechecks every position at once.
        if self.pages is not None and (body["truncated"] or self.pages):
            self.pages.append((args, loc, body["truncated"], ce.digest(body["text"].encode())))
        return True, body

    def changed_lines(self, observed):
        """Reopen only pages supporting positive results after a paged walk."""
        changed = set()
        unseen = set(observed)
        for args, loc, truncated, digest in self.pages or ():
            start, end = loc["lines"]
            expected = {n: obs for n, obs in observed.items() if start <= n <= end}
            if not expected:
                continue
            unseen.difference_update(expected)
            page = self.page("read", args)
            if (ce.is_cut(page) or page["loc"] != loc or page["truncated"] is not truncated
                    or not isinstance(page["lines"], list)
                    or ce.digest(page["text"].encode()) != digest):
                raise ValueError
            for obs in page["lines"]:
                number = obs["loc"]["lines"][0]
                if number in observed and expected.pop(number, None) != observation_digest(obs):
                    changed.add(number)
            changed.update(expected)
        return changed | unseen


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


def packet(copy, manifest, approved):
    raw = read_file(manifest, 2 * ce.BUDGETS[1])
    if ce.digest(raw) != approved:
        raise ValueError
    data = json.loads(raw)
    markdown = read_file(copy, ce.BUDGETS[1])
    if (type(data["version"]) is not int or data["version"] != 1
            or not data["items"] or not isinstance(data["items"], list)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["location"])
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["revision"])
            or ce.digest(markdown) != data["copy"]):
        raise ValueError
    for item in data["items"]:
        if (type(item["line"]) is not int or item["line"] <= 0 or item["kind"] not in ce.KINDS
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["hash"])):
            raise ValueError
    return data, markdown


def checked_copy(data, markdown):
    """Cross-check the same approved bytes, without opening any names from the copy."""
    copy = reader.parse(markdown.decode())
    location = ce.digest(json.dumps([copy["vault"], copy["note"]]).encode())
    items = [{"line": row["line"], "hash": ce.digest(row["text"].encode()), "kind": row["kind"]}
             for row in copy["items"]]
    if (location != data["location"] or copy["checksum"] != data["revision"]
            or items != data["items"] or not all(row["intact"] for row in copy["items"])):
        raise ValueError
    return copy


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
    if args.retain:
        print("Also save a private local receipt for rechecking this request.")
    if args.out is not None:
        try:
            print('Type "export" to write this preview. Anything else cancels.', flush=True)
            if sys.stdin.readline().strip() != "export":
                print("Cancelled")
                return 1
            if args.retain:
                exchange.retain(args, key, text, rows)
            else:
                ce.write(args.out, text)
            print("Exported")
        except KeyboardInterrupt:
            return 1
        except (ce.ExportError, OSError, RuntimeError, ValueError):
            print("Export failed")
            return 2
    if args.refresh:
        return 0
    if "withheld" in rows.values() or "missing_confirmation" in rows.values():
        return 2
    return int("outdated" in rows.values())


def related(old, revised):
    """Check the claimed link even if the local note is missing. Only a
    fresh scoped read can establish that the correction actually holds."""
    if old["text"] == revised["text"]:
        return old["kind"] == revised["kind"]
    links = re.findall(r"(?<!src:)\[\[([^\[\]]+)\]\]", revised["text"])
    return ("stated" in revised["cite"]
            and any(re.fullmatch(r"replaces L[0-9]+", part) for part in revised["cite"])
            and any(link.partition("|")[0].strip().endswith("#^" + old["line_id"]) for link in links))


def replies(args, data, markdown, entries):
    """Check the local request and every reply before making a scoped read."""
    raw = read_file(args.recheck, len(exchange.request(b"", args.approved, entries)))
    path = exchange.receipt(args, raw)
    saved = read_file(path, exchange.RECEIPT_OVERHEAD + len(entries))
    secret, baseline = exchange.retained(path, saved, entries)
    original = checked_copy(data, markdown)
    requested = {entry: item for entry, item, state in zip(entries, original["items"], baseline)
                 if state == "r"}
    pairs = {}
    for copy, manifest, digest, tag in args.reply:
        new, text = packet(copy, manifest, digest)
        entry = tag.partition(".")[0]
        if (entry not in requested or entry in pairs or len(new["items"]) != 1
                or new["location"] != data["location"]
                or not hmac.compare_digest(tag, exchange.reply_tag(secret, entry, digest))):
            raise ValueError
        reply = checked_copy(new, text)
        if reply["by"] != original["by"] or not related(requested[entry], reply["items"][0]):
            raise ValueError
        pairs[entry] = new
    return baseline, pairs


def references(line):
    sources = {(ref["target"], ref.get("at")) for ref in line.obs["sources"]}
    anchors = {ref["anchor"] for ref in line.obs["anchors"]}
    return sources | anchors


def repair_status(item, pair, current, selection):
    """Require the exact claim or its direct correction in this recipient's read."""
    new, = pair["items"]
    state = status(new, current, selection, selection.note.checksum == pair["revision"], True)
    old = current.get(item["hash"], [])
    revised = current.get(new["hash"], [])
    # A different checksum does not tell whether this root ever saw the reply.
    if len(old) != 1 or len(revised) != 1:
        return "still_unknown"
    original, = old
    line, = revised
    if line is not original and (len(line.obs["pointers"]) != 1 or selection.replaces(line) != old):
        raise UnrelatedReply
    if state in ("replaced", "withdrawn", "outdated"):
        return "newly_changed"
    if state != "verified":
        return "still_unknown"
    # A different source or an owner assertion can verify independently.
    # Neither demonstrates that the original references are available.
    if line is not original and (selection.states[original.number] != "replaced"
                                 or exchange.corrections(original, selection) != revised
                                 or any(p["resolved"] is not True for p in original.obs["pointers"])
                                 or not references(original) <= references(line)):
        return "still_unknown"
    return "addressed"


def observation_digest(obs, note=None):
    """Compare exact page observations, or just support across whole-note revisions."""
    if note is None:
        fields = dict(obs)
    else:
        # The approved hash already pins the words. An unrelated edit may
        # move the line or its local successors and change the note checksum.
        fields = {"sources": obs["sources"], "pointers": obs["pointers"], "unsourced": obs.get("unsourced")}
        fields["superseded_by"] = [loc["line_id"] if note.holds(loc) else loc
                                   for loc in obs.get("superseded_by") or []]
        fields["anchors"] = [{k: v for k, v in anchor.items() if k != "line"}
                             for anchor in obs["anchors"]]
    for key in ("sources", "pointers", "anchors", "superseded_by"):
        if isinstance(fields.get(key), list):
            fields[key] = sorted(fields[key], key=lambda ref: json.dumps(ref, sort_keys=True))
    return ce.digest(json.dumps(fields, sort_keys=True).encode())


def repair_snapshot(args, data, entries, baseline, pairs, client):
    """Keep a verdict and at most two support digests per relevant packet position."""
    results, current, selection = compare(args, data, client)
    rows, observed, positions = {}, {}, {}
    for entry, before, item, now in zip(entries, baseline, data["items"], results):
        if before == "-":
            continue
        claims = [item]
        if before == "r":
            state = "still_unknown"
            if entry in pairs:
                state = repair_status(item, pairs[entry], current, selection)
                claims.extend(pairs[entry]["items"])
        elif now == "verified":
            state = "verified"
        else:
            state = "still_unknown" if now == "unverifiable" else "newly_changed"
        support = None
        if state in ("verified", "addressed"):
            lines = [current[claim["hash"]][0] for claim in claims]
            support = [observation_digest(line.obs, selection.note) for line in lines]
            if client.pages:
                observed.update((line.number, observation_digest(line.obs)) for line in lines)
                positions[entry] = {line.number for line in lines}
        rows[entry] = state, support
    changed = client.changed_lines(observed)
    for entry, numbers in positions.items():
        if changed & numbers:
            rows[entry] = "still_unknown", None
    return rows


def repair_report(args, data, entries, baseline, pairs, client):
    try:
        initial = repair_snapshot(args, data, entries, baseline, pairs, client)
    except RevisionChanged:
        # Never stitch revisions together. Allow one restart of the initial
        # walk only. A failed final check cannot fall back to earlier answers.
        initial = repair_snapshot(args, data, entries, baseline, pairs, client)
    final = repair_snapshot(args, data, entries, baseline, pairs, LocalRead(args, record_pages=True))
    rows = {}
    for entry, (state, support) in final.items():
        if support is not None and initial[entry] != (state, support):
            state = "still_unknown"
        if state != "verified":
            rows[entry] = state
    for entry, state in rows.items():
        print(entry, state)
    return 2 if "still_unknown" in rows.values() else int("newly_changed" in rows.values())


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
    parser.add_argument("--retain", action="store_true", help="save a private receipt with a request")
    parser.add_argument("--recheck", metavar="REQUEST", help="reopen your retained request")
    parser.add_argument("--reply", nargs=4, action="append", metavar=("COPY", "MANIFEST", "DIGEST", "TAG"),
                        help="one separately approved reply to recheck (repeatable)")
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
    if args.retain and not (args.refresh and args.exchange and args.out):
        parser.error("--retain needs --refresh, --exchange and --out")
    if args.reply or args.recheck is not None:
        if not (args.recheck and args.reply and args.recipient) or args.refresh or args.out is not None:
            parser.error("use --recipient --recheck with --reply and without --refresh or --out")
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
        data, markdown = packet(args.copy, args.manifest, args.approved)
        entries = entry_ids(args.approved, len(data["items"]))
        if args.recheck:
            baseline, pairs = replies(args, data, markdown, entries)
    except (OSError, ValueError, LookupError, TypeError, RuntimeError, reader.NotACopy):
        print("Packet unverifiable")
        return 2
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
        if args.recheck:
            return repair_report(args, data, entries, baseline, pairs, client)
        results, current, selection = compare(args, data, client)
        if args.resolve:
            print("Local only. Nothing sent. The recipient must check each new pair afresh.")
            complete = True
            for i in indices:
                item = data["items"][i]
                print(entries[i], "L%d" % item["line"], results[i])
                digest = exchange.preview(item, results[i], current, selection, client.who)
                if digest:
                    print("Reply tag:", exchange.reply_tag(exchange.reply_key(key, raw), entries[i], digest))
                else:
                    print("No safe single-item preview. Review locally.")
                    complete = False
            return 0 if complete else 2
    except UnrelatedReply:
        print("Packet unverifiable")
        return 2
    except Withheld:
        results = ["withheld" if args.recipient else "unverifiable"] * len(data["items"])
    except (ce.ExportError, OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError,
            AttributeError, RecursionError):
        # Never include diagnostics from a scoped read in either report.
        results = ["unverifiable"] * len(data["items"])
    if args.resolve:
        print("Cannot verify locally")
        return 2
    if args.recheck:
        for entry, before in zip(entries, baseline):
            if before != "-":
                print(entry, "still_unknown")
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
