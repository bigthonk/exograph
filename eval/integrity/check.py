#!/usr/bin/env python3
"""Say which provenance records a local root has lost, as far as its files can tell.

Reads the files of a stopped schema-2 root and changes nothing in it. A finding is
"missing" when a surviving log names a record or a write that is not there, or an inventory
a record or log file that is not at its path. It is "unexplained" when a loss would look
like this but so would something harmless.
What older versions never recorded is counted apart and is not a finding. The command
names lost records by id and leaves them lost. The drill calls approval_review for
one attribution, decision_review to combine sign-offs and authority_review to check
permission on the day of an action.

Records and log lines are taken only in the form and the place in which a server writes
them (docs/CONTRACT.md 5.1, 5.2 and 7.5). Anything else is reported as unfamiliar, and
nothing it names is called missing. A log line in the right form is taken at its word:
whether a server would have accepted its text is not checked.
"""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import datetime
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import sys

MAX_NOTE = 8 << 20          # a larger note is not indexed; `status` counts it as oversize
MAX_LOG_LINE = 2 * MAX_NOTE
MAX_PIECES = 1 << 18        # of a log line: quotes, commas and opening brackets
MAX_RECORD = 64 << 10
MAX_ENTRIES = 512 << 20     # what the entries of a vault may take (`entry_size`)
MAX_READS = 128 << 20       # what the read lines of all vaults may take (`read_size`)
MAX_INVENTORY = 256 << 20

# White space as Rust has it. Python counts four control characters too.
SPACE = "".join(c for c in map(chr, range(0x3001)) if c.isspace() and c not in "\x1c\x1d\x1e\x1f")
NAME = "[a-z0-9][A-Za-z0-9-]*"
STAMP = re.compile(rf"\(by:{NAME}(?:@([0-9a-f]{{8}}))? "
                   r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?\)")
OBSERVATION = re.compile(rf"[{SPACE}]*- \[(?!(?:[{SPACE}]*|[xX-])\])[^\]]+\]( .*[^{SPACE}].*)")
LINK = re.compile(r"\[\[([^\[\]]+)\]\]")
# A title of 1 to 500 characters with no space at its ends, and not the id of a line.
RELATION = re.compile(rf"- [a-z][a-z0-9_]* \[\[(?![{SPACE}])(?!.*#\^[0-9a-f]{{12}}\]\])"
                      rf"[^\[\]|\n]{{1,500}}(?<![{SPACE}])\]\]")
TOKEN = re.compile(f"code://[^{SPACE}]*")
FENCE = re.compile(rf"[{SPACE}]*(`{{3,}}(?!.*`)|~{{3,}})(.*)")
AUTHOR = re.compile("[0-9a-f]{8}")
WRITE = re.compile(r"([0-9a-f]{12})\.([1-9][0-9]{0,18})")
SHA256 = re.compile("[0-9a-f]{64}")
VAULT = re.compile(f"org|(?:team|person|agent)/{NAME}")
CHAIN = re.compile(f"(?:person|agent):{NAME}(?: > agent:{NAME}){{0,7}}")
OWNER = re.compile(f"(agent:{NAME})=(?:person|team):{NAME}")
# What YAML would read as something other than text, so a server quotes it.
NOT_TEXT = re.compile(r"null|true|false|yes|no|on|off|"
                      r"[+-]?(?:inf|infinity|nan|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?)",
                      re.ASCII | re.IGNORECASE)
CONTROL = re.compile("[\0-\x1f\x7f-\x9f]")
RECORD_FILE = re.compile(rf"vaults/(?:{VAULT.pattern})/\.exograph/authors/[^/]+\.md")
LOG_FILE = re.compile(rf"vaults/(?:{VAULT.pattern})/\.exograph/writes/[^/]+/[^/]+\.jsonl")

# The fields a server writes, in order; "?" marks one it may leave out.
CLIENT = ["model?", "model_trust?", "harness?", "harness_trust?"]
RECORD_1 = ["type", "id", "kind", "principal", "agent", *CLIENT, "created"]
RECORD_2 = ["type", "id", "kind", "actor", "chain", "owners?", "identity_trust", *CLIENT, "salt?",
            "created"]
ENTRY = ["v", "id", "order?", "time", "session", "author", "credential?", "vault?", "note",
         "before", "after", "lines"]
READ_SET = ["code", "commits", "notes", "redacted?", "tools"]
READ_LINE = ["v", "write", "time", "vault", "notes"]

COPY_LOG = ("copy back any that is absent here or holds no line that the backup's lacks. If each "
            "has lines of its own, keep both and replace neither. ")
RECOVER = {
    "author_record":
        "Stop every writer. Copy the record back from a backup of this root, or from the "
        "vault's own git if it was ever committed (in the vault's folder: git log --all -- "
        ".exograph/authors/ID.md). If no copy exists, leave it missing. Do not write one from "
        "the name on the stamp: that does not say who the writer acted for, or with which "
        "client.",
    "write_entry":
        "Stop every writer: a new write can reuse a lost number at the end of a log and "
        "close the gap. Compare the files of this vault's .exograph/writes/ with a backup and "
        + COPY_LOG + "If no copy exists, the write ids and evidence stay lost.",
    "attribution":
        "Keep the choice on hold. Compare the note and attribution with the original receipt, "
        "rebuild offline and read again. If still uncertain, ask for fresh approval.",
    "read_line":
        "Look in the backup for this session's file (*/SESSION.jsonl) in the logs of the "
        "other vaults, and " + COPY_LOG + "The entry does not say "
        "which vault held the note, so do not infer it. The line may never have been "
        "written: the write may have been interrupted, or the note's vault gone by then.",
    "read_line_twice":
        "The logs of all these vaults name the same places of one write, and a place is one "
        "note in one vault. A line may have been copied or edited, and a copied file may have "
        "replaced another. Compare this session's file in each of these vaults with a backup, "
        "and keep them all until you know.",
    "unlogged_lines":
        "Compare the logs with a backup and " + COPY_LOG + "If the lines were copied or edited "
        "by hand, there is nothing to recover.",
    "unclear_stamp":
        "No write entry holds this line, and a code anchor in it touches a stamp or a link with "
        "a stamp. Compare the note and the logs with a backup to see who wrote it.",
    "unfamiliar_record":
        "Compare with a backup, and copy the record back if the backup's is another. `status` "
        "counts it under rejected_authors if Exograph does not take it.",
    "unfamiliar_log_lines":
        "Compare with a backup. An append cut short by a crash or a full disk leaves such a "
        "line and lost no write. If the backup's file has whole lines there, " + COPY_LOG.strip(),
    "log_limit":
        "No file is lost. The log is larger than Exograph reads, so the index leaves out the "
        "write ids or evidence past the limit, and this checker does not say which.",
    "session_number":
        "Compare with a backup or an earlier inventory: the numbers belong to the session, "
        "so the missing write may be in any vault. A server may also have skipped a number.",
    "inventory_record":
        "Stop every writer and copy the file back from the backup the inventory describes.",
    "inventory_change":
        "No server rewrites this file. Compare it with the backup the inventory describes. If "
        "an author record differs in more than its form, copy it back. For logs, "
        + COPY_LOG.strip(),
    "inventory_file":
        "Compare with the backup the inventory describes. It may have been lost, or edited, "
        "moved or deleted on purpose since: do not replace a newer file unread.",
}


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def fail(error):
    raise error


def walk(top):
    """Every regular file below `top`, outside `.git`, in path order. An unreadable
    directory is an error, since skipping it would hide a loss. Links are not followed."""
    found = []
    for directory, names, files in os.walk(top, onerror=fail):
        names[:] = [name for name in names if name != ".git"]
        for name in files:
            path = Path(directory, name)
            if path.is_file() and not path.is_symlink():
                found.append(path)
    return sorted(found)


def vaults(root):
    """The vaults on disk, by id."""
    base = Path(root) / "vaults"
    found = {}
    for top in sorted(base.iterdir()) if base.is_dir() else ():
        inside = [top] if top.name == "org" else (
            sorted(top.iterdir()) if top.name in ("team", "person", "agent") else [])
        for path in inside:
            name = path.relative_to(base).as_posix()
            if VAULT.fullmatch(name) and path.is_dir() and not path.is_symlink():
                found[name] = path
    return found


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def is_date(year, month, day):
    try:
        # The calendar repeats every 400 years, and Python has no year 0.
        datetime.date(2000 + int(year) % 400, int(month or 1), int(day or 1))
        return True
    except ValueError:
        return False


def blank(link):
    """Spaces for a link, in which no stamp is read. One with no target is not a link."""
    target = re.sub(r"#\^[0-9a-f]{12}$", "", link[1].split("|")[0].strip(SPACE)).strip(SPACE)
    return " " * len(link[0]) if target else link[0]


def stamp_ids(text):
    return [stamp[1] or "" for stamp in STAMP.finditer(text) if is_date(*stamp.group(2, 3, 4))]


def read_line(line):
    """None when the line is no observation. Else the author id of its last stamp, "" when
    that has none, None when there is no stamp; and whether that is unclear. It is when a
    code anchor may touch a stamp or a link with one: the anchor's form then decides what is
    read. In a line that a server wrote its own stamp is the last outside links."""
    found = OBSERVATION.fullmatch(line)
    if not found:
        return None
    text = found[1]
    tokens = [token.span() for token in TOKEN.finditer(text)]
    ends = [end for _, end in tokens]

    def shown(link):
        next_one = bisect_right(ends, link.start())
        near = next_one < len(tokens) and tokens[next_one][0] < link.end()
        return link[0] if near else blank(link)

    ids = stamp_ids(LINK.sub(blank, text))
    unclear = (ids != stamp_ids(LINK.sub(shown, text))
               or any("(by:" in text[start:end] for start, end in tokens))
    return ids[-1] if ids else None, unclear


def text_lines(lines):
    """The (number, line) pairs outside the frontmatter and fenced code."""
    start = 0
    if lines[0].lstrip("\ufeff").rstrip(SPACE) == "---":
        start = next((i + 1 for i, line in enumerate(lines)
                      if i and line.rstrip(SPACE) in ("---", "...")), 0)
    fence = None
    for number, line in enumerate(lines[start:], start):
        mark = FENCE.fullmatch(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip(SPACE):
                fence = None
        elif mark:
            fence = mark[1]
        else:
            yield number, line


def read_note(data):
    """Where each line of a note is, the author id of each observation's stamp as in
    `read_line`, and the lines where that is unclear."""
    lines = [line.removesuffix("\r") for line in data.decode("utf-8", "replace").split("\n")]
    places, stamps, unclear = defaultdict(list), {}, set()
    for number, line in enumerate(lines):
        places[line.rstrip(SPACE)].append(number)
    for number, line in text_lines(lines):
        found = read_line(line)
        if found:
            stamps[number] = found[0]
            if found[1]:
                unclear.add(number)
    return dict(checksum="sha256:" + hashlib.sha256(data).hexdigest(), places=places,
                stamps=stamps, unclear=unclear)


def need(ok):
    if not ok:
        raise ValueError("not as a server writes it")


def need_fields(value, fields):
    """`value` is an object with these fields, in this order."""
    need(isinstance(value, dict))
    need(list(value) == [name.rstrip("?") for name in fields
                         if name.rstrip("?") in value or not name.endswith("?")])


# ---------------------------------------------------------------------------
# Author records
# ---------------------------------------------------------------------------

def scalar(value):
    """`value` as a server writes it: plain when any YAML reader takes that as this text."""
    if not (value[0] in "\"'[]{}#&*!|>%@`-?:,~" or value != value.strip() or ": " in value
            or " #" in value or value.endswith(":") or CONTROL.search(value)
            or NOT_TEXT.fullmatch(value)):
        return value
    short = {"\n": "\\n", "\t": "\\t", "\r": "\\r"}
    return '"' + CONTROL.sub(lambda c: short.get(c[0]) or f"\\u{ord(c[0]):04x}",
                             value.replace("\\", "\\\\").replace('"', '\\"')) + '"'


def record_fields(stem, data):
    """Fields of a record as a server writes it, whose id is the hash of its fields
    (contract 5.1 and 7.5); else None."""
    try:
        need(len(data) <= MAX_RECORD)
        lines = data.decode().split("\n")
        need(lines[0] == "---" and lines[-2:] == ["---", ""])
        fields = {}
        for line in lines[1:-2]:
            key, colon, written = line.partition(": ")
            value = json.loads(written) if written.startswith('"') else written
            need(colon and value and key not in fields and written == scalar(value))
            fields[key] = value
        version = 2 if "chain" in fields else 1
        need_fields(fields, RECORD_2 if version == 2 else RECORD_1)
        need(fields["type"] == "author" and fields["id"] == stem)
        need(re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["created"])
             and is_date(*fields["created"].split("-")))
        need(fields["kind"] in ("human", "ai", "mixed", "unknown"))
        for trust in ("model_trust", "harness_trust"):
            need(fields.get(trust, "configured") in ("configured", "client-reported"))
            need((trust in fields) == (trust.removesuffix("_trust") in fields))
        hashed = ["kind", "principal", "agent"]
        if version == 2:
            hashed = ["kind", "chain", "owners", "identity_trust"]
            need(CHAIN.fullmatch(fields["chain"]))
            chain = fields["chain"].split(" > ")
            need(fields["actor"] == chain[-1] and len(set(chain)) == len(chain))
            owners = fields["owners"].split("; ") if "owners" in fields else []
            need([OWNER.fullmatch(pair)[1] for pair in owners]
                 == [name for name in chain if name.startswith("agent:")])
            need(fields["identity_trust"] in ("credential", "local"))
            need(re.fullmatch("[0-9a-f]{16}", fields.get("salt", "0" * 16)))
        hashed += [name.rstrip("?") for name in CLIENT] + ["salt"] * ("salt" in fields)
        block = f"exograph-author/{version}\n" + "".join(
            f"{name}={fields.get(name, '')}\n" for name in hashed)
        need(hashlib.sha256(block.encode()).hexdigest()[:8] == stem)
        return fields
    except (ValueError, TypeError):
        return None


def record_version(stem, data):
    fields = record_fields(stem, data)
    return (2 if "chain" in fields else 1) if fields else None


# ---------------------------------------------------------------------------
# Log lines
# ---------------------------------------------------------------------------

def write_id(value):
    found = WRITE.fullmatch(value)
    need(found)
    return found[1], int(found[2])


def texts(values):
    need(isinstance(values, list) and all(isinstance(value, str) for value in values))


def heap(values):
    return sum(len(value.encode()) + 16 for value in values if value)


def grown(values, size):
    """What a list takes that doubles from room for four."""
    return max(4, 1 << (len(values) - 1).bit_length()) * size + 16 if values else 0


def entry_size(line, served):
    """What the server counts an entry as (`entry_charge` in logline.rs)."""
    lists = line["lines"], served["code"], served["commits"]
    notes = [value for note in served["notes"] for value in note.values()]
    return (3 * 296 + 128 + 64 * len(line["lines"]) + sum(grown(values, 24) for values in lists)
            + heap([line["id"], line["session"], line["author"], line["note"], line["before"],
                    line["after"], *notes, *served["tools"], *(v for vs in lists for v in vs)])
            + grown(served["notes"], 72)
            + (512 * (1 + len(served["tools"]) // 5) if served["tools"] else 0))


def read_size(line):
    """What the server counts a read line as (`read_charge`)."""
    return (2 * 72 + 2 * 80 + 56 * len(line["notes"]) + 16
            + heap([line["write"], line["vault"]])
            + heap(note[key] for note in line["notes"] for key in ("path", "checksum")))


def numbers(values, least=1):
    need(all(type(value) is int and least <= value <= 2**53 for value in values))


def checksum(value):
    need(value.startswith("sha256:") and SHA256.fullmatch(value[7:]))


def parse(data, vault, log):
    """A line of the log of the session `log` in `vault` as ("entry" | "read", fields), or
    None when it is not as a server writes it there: one compact object, its fields in
    order, equal to what it is read as."""
    try:
        need(len(data) <= MAX_LOG_LINE and sum(map(data.count, (b'"', b",", b"[", b"{")))
             <= MAX_PIECES)
        line = json.loads(data.decode())
        need(json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode() == data)
        need(isinstance(line, dict) and type(line.get("v")) is int and line["v"] == 1)
        need(re.fullmatch("[0-9-]{10}T[0-9:]{8}Z", line["time"]))
        datetime.datetime.strptime(line["time"], "%Y-%m-%dT%H:%M:%SZ")
        need(VAULT.fullmatch(line.get("vault", "org")))
        if "write" in line:
            need_fields(line, READ_LINE)
            # Everyone reads `org`, so its notes are never left out of an entry.
            need(write_id(line["write"])[0] == log and vault not in ("org", line["vault"]))
            need(line["notes"] and isinstance(line["notes"], list))
            for note in line["notes"]:
                need_fields(note, ["path", "checksum", "at"])
                texts([note["path"]])
                need(note["path"])
                checksum(note["checksum"])
                numbers([note["at"]], least=0)
            at = [note["at"] for note in line["notes"]]
            need(at == sorted(set(at)))
            return "read", dict(write=line["write"], vault=line["vault"], size=read_size(line),
                                places=set(at))
        # Lines from before the freeze name the read-set `read_set`.
        name = "read_set" if "read_set" in line else "served"
        need_fields(line, [*ENTRY, name])
        served = line[name]
        need_fields(served, READ_SET)
        session, n = write_id(line["id"])
        need(session == line["session"] == log and line.get("vault", vault) == vault)
        need(AUTHOR.fullmatch(line["author"]) and line["note"])
        need(re.fullmatch("[0-9a-f]{16}", line.get("credential", "0" * 16)))
        texts([line["note"]])
        checksum(line["after"])
        if line["before"] is not None:
            checksum(line["before"])
        need(line["lines"] and isinstance(served["notes"], list))
        for values in (line["lines"], served["code"], served["commits"]):
            texts(values)
        # A server writes relations, and observations stamped with the author of the entry.
        need(all(RELATION.fullmatch(text) or (read_line(text) or [None])[0] == line["author"]
                 for text in line["lines"]))
        for note in served["notes"]:
            need_fields(note, ["vault?", "path", "checksum"])
            texts(list(note.values()))
            need(all(note.values()))
            checksum(note["checksum"])
        need(list(served["tools"]) == sorted(served["tools"]))
        redacted = served.get("redacted", 0)
        numbers([line.get("order", 1), served.get("redacted", 1), *served["tools"].values()])
        return "entry", dict(
            id=line["id"], n=(session, n), order=line.get("order"), time=line["time"],
            placed="vault" in line,
            author=line["author"], note=line["note"], before=line["before"], after=line["after"],
            lines=line["lines"], redacted=redacted,
            served=len(served["notes"]) + redacted, size=entry_size(line, served))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def other_size(data):
    """What the server may count a line as that `parse` does not take: ("entry" | "read",
    size). It reads forms that it never writes, and those take room too."""
    try:
        line = json.loads(data.decode().strip(SPACE))
        if "write" in line:
            return "read", read_size(line)
        return "entry", entry_size(line, line["served"] if "served" in line else line["read_set"])
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return "entry", 0


def log_lines(path):
    """The lines of a log that are not blank, never holding more than one of the longest."""
    with open(path, "rb") as log:
        while line := log.readline(MAX_LOG_LINE + 2):
            rest = line
            while rest and not rest.endswith(b"\n"):
                rest = log.readline(MAX_LOG_LINE)
            line = line.removesuffix(b"\n")
            if line.strip() or len(line) > MAX_LOG_LINE:
                yield line


def write_order(entries):
    """By `order`; entries from before it was recorded, by time (contract 5.2)."""
    old = sorted((e for e in entries if e["order"] is None),
                 key=lambda e: (e["time"], e["n"], e["note"]))
    new = sorted((e for e in entries if e["order"] is not None),
                 key=lambda e: (e["order"], e["n"], e["note"]))
    return list(heapq.merge(old, new, key=lambda e: e["time"]))


# ---------------------------------------------------------------------------
# One vault
# ---------------------------------------------------------------------------

def read_vault(name, path, *, parse_record=record_version):
    """Read a vault's notes and log. Keep only record versions unless checking attribution."""
    vault = dict(notes={}, records={}, entries=[], reads=[], size=dict(entry=0, read=0),
                 unfamiliar=0, oversize=0)
    ids = set()  # of writes; with the vault for a read line, which has one for each write
    for file in walk(path):
        parts = file.relative_to(path).parts
        if parts[:2] == (".exograph", "authors") and len(parts) == 3 and file.suffix == ".md":
            small = file.stat().st_size <= MAX_RECORD
            vault["records"][file.stem] = small and parse_record(file.stem, file.read_bytes())
        elif parts[:2] == (".exograph", "writes") and len(parts) == 4 and file.suffix == ".jsonl":
            for line in log_lines(file):
                kind, fields = parse(line, name, file.stem) or (None, None)
                counted, size = (kind, fields["size"]) if kind else other_size(line)
                vault["size"][counted] += size
                if kind == "entry":
                    # No server writes an id twice. Which one counts is for `credited`.
                    vault["unfamiliar"] += fields["id"] in ids
                    ids.add(fields["id"])
                    vault["entries"].append(fields)
                elif kind == "read" and (fields["vault"], fields["write"]) not in ids:
                    ids.add((fields["vault"], fields["write"]))
                    vault["reads"].append(fields)
                else:
                    vault["unfamiliar"] += 1
        elif (file.suffix == ".md" and parts[0] != "sources"
              and not any(part.startswith(".") for part in parts[:-1])):
            if file.stat().st_size > MAX_NOTE:
                vault["oversize"] += 1
            else:
                vault["notes"]["/".join(parts)] = read_note(file.read_bytes())
    vault["entries"] = write_order(vault["entries"])
    return vault


def credited(vault):
    """The entries whose write is taken to have reached its note.

    The log line is written first, so an interrupted write leaves an entry with nothing
    behind it (contract 5.2). As the index does, this takes any entry with a line in its
    note, but for those the checksums rule out and those retried later. That is a choice,
    not a proof: the line may be older than the write. Of two entries with one id it takes
    the first of these. It gives nothing to an entry whose author record is gone, so here
    such an entry comes after the others: its lines are logged, by a lost author."""
    entries, notes = vault["entries"], vault["notes"]
    befores = {(e["note"], e["before"]) for e in entries if e["before"]}
    groups = defaultdict(list)
    for entry in entries:
        if entry["note"] in notes:
            groups[entry["note"], entry["before"]].append(entry)
    landed = set()
    for (note, _), group in groups.items():
        seen = [e for e in group if e["after"] and (e["after"] == notes[note]["checksum"]
                                                    or (note, e["after"]) in befores)]
        rest = seen or group
        for i, entry in enumerate(rest):
            retried = any(e["after"] == entry["after"] and e["lines"] == entry["lines"]
                          for e in rest[i + 1:])
            if not retried and any(line.rstrip(SPACE) in notes[note]["places"]
                                   for line in entry["lines"]):
                landed.add(id(entry))
    found = {}
    for entry in sorted((entry for entry in entries if id(entry) in landed),
                        key=lambda entry: not vault["records"].get(entry["author"])):
        found.setdefault(entry["id"], entry)
    return list(found.values())


def claims(vault, entries):
    """Map (note, line number) to its write. A write claims the first copy
    of a line that no earlier one has."""
    claimed = {}
    for entry in entries:
        for line in entry["lines"]:
            for place in vault["notes"][entry["note"]]["places"].get(line.rstrip(SPACE), ()):
                if (entry["note"], place) not in claimed:
                    claimed[entry["note"], place] = entry
                    break
    return claimed


# ---------------------------------------------------------------------------
# What is missing
# ---------------------------------------------------------------------------

def finding(kind, vault, **facts):
    return dict(kind=kind, vault=vault, **facts, recover=RECOVER[kind])


def _visible(read, note):
    return (isinstance(read, dict) and not read.get("truncated", True)
            and read["loc"]["vault"] == "org" and read["loc"]["note"] == note)


def approval_review(root, read, receipt, approver, *, as_of=None):
    """Check one stated decision in org against its original single-line append receipt.

    Only [] verifies the vote. None means unavailable to this reader or by the
    requested UTC day. Never use a receipt to discover a note the caller wasn't
    served, or consult private vaults.
    """
    if as_of is not None and type(as_of) is not datetime.date:
        raise ValueError("expected a calendar date")
    note = receipt["note"]
    if receipt["vault"] != "org" or not _visible(read, note):
        return None
    line_id = receipt["written"][0]["line_id"]
    matches = [line for line in read.get("lines", []) if line["loc"].get("line_id") == line_id]
    if not matches:
        return None

    def hold(kind, **details):
        return [finding(kind, "org", note=note, line_id=line_id, **details)]

    if len(matches) != 1:
        return hold("attribution")
    line = matches[0]
    loc = line["loc"]
    at = loc["lines"][0] - 1
    org = Path(root) / "vaults/org"
    if org.parent.is_symlink() or org.is_symlink():
        return None
    vault = read_vault("org", org, parse_record=record_fields)
    saved = vault["notes"].get(note)
    text, = receipt["text"]
    author = receipt["author"]["id"]
    checksum = "sha256:" + hashlib.sha256(read["text"].encode()).hexdigest()
    if (not saved or saved["checksum"] != checksum or read["loc"]["checksum"] != checksum
            or loc != dict(vault="org", note=note, checksum=saved["checksum"],
                           line_id=line_id, lines=[at + 1, at + 1])
            or saved["places"].get(text) != [at] or saved["stamps"].get(at) != author
            or at in saved["unclear"] or line["category"] != "decision"
            or line["provenance"] != "stated" or line.get("superseded_by")):
        return hold("attribution")

    if author not in vault["records"]:
        return hold("author_record", author=author)
    record = vault["records"][author]
    if not record:
        return hold("unfamiliar_record", author=author)
    if (record["kind"] != "human" or record.get("actor") != approver
            or record.get("chain") != approver or not approver.startswith("person:")):
        return hold("attribution")
    write = receipt["write_id"]
    entry = claims(vault, credited(vault)).get((note, at))
    if (not entry or not entry["placed"] or entry["id"] != write or entry["author"] != author
            or entry["after"] != receipt["checksum"] or entry["lines"] != receipt["text"]
            or sum(e["id"] == write for e in vault["entries"]) != 1):
        return hold("write_entry", write=write)
    if (line.get("write_id") != write or line["author"] != receipt["author"]
            or line["author"]["origin"] != "record" or line["author"]["actor"] != approver):
        return hold("attribution")
    if as_of is not None and datetime.date.fromisoformat(entry["time"][:10]) > as_of:
        return None
    return []


def _votes(root, read, action, rule, reviewers, receipts, as_of=None):
    """Keep approvers internal so only their own votes can confer authority.

    The policy names the reviewers independently of which receipts survived.
    Only count a vote after verifying its exact occurrence for this reader.
    """
    if rule not in ("any", "all") or not reviewers or len(set(reviewers)) != len(reviewers):
        raise ValueError("expected any or all and distinct reviewers")
    votes = {}
    for person in reviewers:
        receipt = receipts.get(person)
        if not receipt or receipt["note"] != f"{action}.md":
            continue
        if approval_review(root, read, receipt, person, as_of=as_of) != []:
            continue
        statement = receipt["text"][0].rpartition(" #stated ")[0]
        if statement == f"- [decision] Approve the {action}.":
            votes[person] = "approved"
        elif statement == f"- [decision] Deny the {action}.":
            votes[person] = "denied"
    return votes


def _tally(rule, reviewers, votes):
    counts = Counter(votes.values())
    needed = 1 if rule == "any" else len(reviewers)
    outcome = "hold"
    if counts["approved"] >= needed:
        outcome = "approved"
    elif len(reviewers) - counts["denied"] < needed:
        outcome = "denied"
    elif len(reviewers) - counts["denied"] - counts["revoked"] < needed:
        outcome = "revoked"
    return outcome, counts["approved"], counts["denied"]


def decision_review(root, read, action, rule, reviewers, receipts):
    """Count only exact votes verified for this reader and return the outcome and counts."""
    return _tally(rule, reviewers, _votes(root, read, action, rule, reviewers, receipts))


def authority_review(root, read, action, rule, reviewers, receipts, *,
                     policy, action_date, membership):
    """Score recorded votes and permission separately for one UTC day.

    Membership is a reader-visible snapshot of the kitchen role, keyed by
    (person, day). Only explicit revocation can disqualify a verified approval.
    """
    if policy not in ("fixed-at-adoption", "current-member"):
        raise ValueError("expected fixed-at-adoption or current-member")
    if type(action_date) is not datetime.date:
        raise ValueError("expected a calendar date")
    votes = _votes(root, read, action, rule, reviewers, receipts, action_date)
    history = _tally(rule, reviewers, votes)
    outcome = history[0]
    if policy == "current-member" and _visible(read, f"{action}.md"):
        # Revocation closes even a path with no receipt. Count each path once.
        for person in reviewers:
            if votes.get(person) == "denied":
                continue
            role = membership.get((person, action_date))
            if role == "revoked":
                votes[person] = "revoked"
            elif role != "member":
                votes.pop(person, None)
        outcome, _, _ = _tally(rule, reviewers, votes)
    return history, "permitted" if outcome == "approved" else outcome


def check(root):
    """What the files of `root` say about their own provenance records."""
    held = {name: read_vault(name, path) for name, path in vaults(root).items()}
    counts, missing, unexplained = {}, [], []
    places, holders = defaultdict(set), defaultdict(set)
    for name, vault in held.items():
        for read in vault["reads"]:
            write = read["vault"], read["write"]
            places[write] |= read["places"]
            for at in read["places"]:
                holders[write, at].add(name)
    twice = defaultdict(list)
    for (write, at), names in sorted(holders.items()):
        if len(names) > 1:
            twice[write, tuple(sorted(names))].append(at)
    for ((name, write), names), shared in sorted(twice.items()):
        unexplained.append(finding("read_line_twice", name, write=write, holders=list(names),
                                   places=shared))

    for name, vault in held.items():
        stamps = Counter(author for note in vault["notes"].values()
                         for author in note["stamps"].values())
        logged = Counter(entry["author"] for entry in vault["entries"])
        # An entry from before the vault was recorded may be a copy from another vault.
        named = {entry["author"] for entry in vault["entries"] if entry["placed"]}
        for author in sorted({*filter(None, stamps), *logged, *vault["records"]}):
            facts = dict(author=author, entries=logged[author], lines=stamps[author],
                         file=f"vaults/{name}/.exograph/authors/{author}.md")
            if author not in vault["records"]:
                # The server writes the record before the entry that names it. A stamp alone
                # may have been typed or pasted.
                (missing if author in named else unexplained).append(
                    finding("author_record", name, **facts))
            elif not vault["records"][author]:
                unexplained.append(finding("unfamiliar_record", name, **facts))

        writes = credited(vault)
        for entry in writes:
            found = {at for at in places.get((name, entry["id"]), ()) if at < entry["served"]}
            if len(found) < entry["redacted"]:
                unexplained.append(finding(
                    "read_line", name, write=entry["id"], note=entry["note"], named=len(found),
                    expected=entry["redacted"]))
        claimed = claims(vault, writes)
        for kind, lines in (
                ("unlogged_lines", lambda note: {at for at, id in note["stamps"].items() if id}),
                ("unclear_stamp", lambda note: note["unclear"])):
            extra = Counter(path for path, note in sorted(vault["notes"].items())
                            for at in lines(note) if (path, at) not in claimed)
            if extra:
                unexplained.append(finding(kind, name, lines=sum(extra.values()),
                                           notes=dict(extra)))
        if vault["unfamiliar"]:
            unexplained.append(finding("unfamiliar_log_lines", name, lines=vault["unfamiliar"]))
        if vault["size"]["entry"] > MAX_ENTRIES:
            unexplained.append(finding("log_limit", name, over="entries"))

        counts[name] = dict(
            lines=sum(stamps.values()), author_records=len(vault["records"]),
            write_entries=len(vault["entries"]), read_lines=len(vault["reads"]),
            oversize_notes=vault["oversize"], never_recorded=dict(
                lines_without_a_stamp=stamps[None], stamps_without_an_author_id=stamps[""],
                entries_without_an_order=sum(e["order"] is None for e in vault["entries"]),
                records_without_a_chain=sum(v == 1 for v in vault["records"].values())))

    for name in sorted({*held, *(vault for vault, _ in places)}):
        entries = held[name]["entries"] if name in held else []
        gaps, last = [], 0
        for order in sorted({entry["order"] for entry in entries} - {None}):
            if order > last + 1:
                gaps.append([last + 1, order - 1])
            last = order
        ids = {entry["id"] for entry in entries}
        orphans = sorted(write for vault, write in places if vault == name and write not in ids)
        # A line that is not understood may be the one that seems to be missing.
        whole = name not in held or not held[name]["unfamiliar"]
        sure = whole and all(entry["placed"] for entry in entries if entry["order"])
        for level, orders, writes in (
                (missing, gaps if sure else [], orphans if whole else []),
                (unexplained, [] if sure else gaps, [] if whole else orphans)):
            if orders or writes:
                lost = sum(end - start + 1 for start, end in orders)
                level.append(finding("write_entry", name, at_least=max(lost, len(writes)),
                                     orders=orders, writes=writes))

    if sum(vault["size"]["read"] for vault in held.values()) > MAX_READS:
        unexplained.append(finding("log_limit", None, over="read lines of all vaults"))

    sessions = defaultdict(set)
    known = {entry["id"] for vault in held.values() for entry in vault["entries"]}
    for session, n in map(write_id, known | {write for _, write in places}):
        sessions[session].add(n)
    for session, numbers in sorted(sessions.items()):
        lost = max(numbers) - len(numbers)
        if lost:
            unexplained.append(finding("session_number", None, session=session, writes=lost))
    return dict(vaults=counts, missing=missing, unexplained=unexplained, compared=False)


# ---------------------------------------------------------------------------
# An inventory taken earlier
# ---------------------------------------------------------------------------

def listed(root):
    return {file.relative_to(root).as_posix(): file
            for path in vaults(root).values() for file in walk(path)}


def describe(path, first=None):
    """Size, checksum and line count of a file, or of its first bytes. A last line counts
    without its line end."""
    size, lines, digest, end = 0, 0, hashlib.sha256(), b"\n"
    with open(path, "rb") as file:
        while block := file.read(1 << 20 if first is None else min(1 << 20, first - size)):
            size += len(block)
            lines += block.count(b"\n")
            digest.update(block)
            end = block[-1:]
    return dict(bytes=size, sha256=digest.hexdigest(), lines=lines + (end != b"\n"))


def inventory(root):
    """What every file of every vault is, outside `.git`."""
    return {name: describe(path) for name, path in listed(root).items()}


def read_inventory(path):
    with open(path, "rb") as file:
        data = file.read(MAX_INVENTORY + 1)
    if len(data) > MAX_INVENTORY:
        raise ValueError(f"{path} is too large for an inventory")
    before = json.loads(data)
    if not (isinstance(before, dict) and before and all(
            isinstance(was, dict) and set(was) == {"bytes", "sha256", "lines"}
            and all(type(was[key]) is int and was[key] >= 0 for key in ("bytes", "lines"))
            and was["lines"] <= was["bytes"]
            and isinstance(was["sha256"], str) and SHA256.fullmatch(was["sha256"])
            and (was["bytes"] or was["sha256"] == hashlib.sha256().hexdigest())
            for was in before.values())):
        raise ValueError(f"{path} is not an inventory")
    return before


def compare(root, before):
    """What `before`, an inventory, lists and `root` no longer holds as it was: first the
    records and logs that are gone, then other differences, which may have lost nothing. A
    log may have grown: it is only ever appended to."""
    now = listed(root)
    missing, unexplained = [], []
    for name, was in sorted(before.items()):
        state, lines = "absent", 0
        if name in now:
            same = describe(now[name], was["bytes"] if LOG_FILE.fullmatch(name) else None)
            if was == same:
                continue
            if was["sha256"] == same["sha256"]:
                raise ValueError(f"the inventory contradicts itself on {name}")
            state, lines = "changed", describe(now[name])["lines"]
        kind = "inventory_file"
        if RECORD_FILE.fullmatch(name) or LOG_FILE.fullmatch(name):
            kind = "inventory_change" if name in now else "inventory_record"
        (missing if kind == "inventory_record" else unexplained).append(finding(
            kind, None, file=name, state=state, lines_before=was["lines"], lines_now=lines))
    return missing, unexplained


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def verdict(report):
    if report["missing"]:
        return "INCOMPLETE  A record, a write or a file of them is named and is not there."
    if report["unexplained"]:
        return "REVIEW  Provenance may be missing. The files alone cannot tell."
    if report["compared"]:
        return "NO LOSS FOUND  Every file of the inventory is there."
    return "NO LOSS FOUND  A loss that leaves no trace needs an earlier inventory."


def show(report):
    def summary(counts):
        return ", ".join(f"{n} {key.replace('_', ' ')}" for key, n in counts.items() if n)

    for name, counts in report["vaults"].items():
        counts = dict(counts)
        old = summary(counts.pop("never_recorded"))
        print(f"{name}: {summary(counts) or 'no provenance records'}")
        if old:
            print(f"  older form, not a loss: {old}")
    for level in ("missing", "unexplained"):
        for item in report[level]:
            facts = ", ".join(f"{key} {value}" for key, value in item.items()
                              if key not in ("kind", "recover") and value is not None)
            print(f"\n{level.upper()} {item['kind'].replace('_', ' ')}: {facts}")
            print(f"  {item['recover']}")
    print("\n" + verdict(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--save", type=Path, metavar="FILE",
                        help="write an inventory to a new file outside the root")
    parser.add_argument("--previous", type=Path, metavar="FILE", help="compare with an inventory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if not args.root.is_dir() or not (vaults(args.root) or args.previous):
            raise ValueError(f"{args.root} holds no vault")
        report = check(args.root)
        if args.previous:
            missing, unexplained = compare(args.root, read_inventory(args.previous))
            report.update(compared=True, missing=report["missing"] + missing,
                          unexplained=report["unexplained"] + unexplained)
        if args.save:
            if args.save.resolve().is_relative_to(args.root.resolve()):
                raise ValueError("save the inventory outside the root")
            files = inventory(args.root)
            saved = json.dumps(files, indent=1) + "\n"
            if not files or len(saved) > MAX_INVENTORY:
                raise ValueError(f"cannot make an inventory of {len(files)} files")
            # Note paths are private, so the inventory is too.
            with open(os.open(args.save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                out.write(saved)
    except (OSError, ValueError, RecursionError) as error:
        print(f"cannot check this root: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(dict(report, verdict=verdict(report).split("  ")[0]), indent=1))
    else:
        show(report)
    return 1 if report["missing"] or report["unexplained"] else 0


if __name__ == "__main__":
    sys.exit(main())
