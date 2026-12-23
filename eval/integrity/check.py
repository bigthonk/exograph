#!/usr/bin/env python3
"""Say which provenance records a local root has lost, as far as its files can tell.

Reads the files of a stopped schema-2 root and changes nothing in it. A finding is
"missing" when a surviving file proves that a record is not there, and "unexplained" when
a loss would look like this but so would an edit by hand or an interrupted write. What
older versions never recorded is counted apart and is not a finding. Nothing here works
out who wrote a line: a lost record is named by its id and left lost.

The rules are those of docs/CONTRACT.md 4.2, 5.1, 5.2 and 7.5, read as the server reads
them (exo_write::logjson and logline, exo_notes::build).
"""

import argparse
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
MAX_PIECES = 1 << 18
MAX_RECORD = 64 << 10

NAME = "[a-z0-9][A-Za-z0-9-]*"
STAMP = re.compile(rf"\(by:{NAME}(?:@([0-9a-f]{{8}}))? "
                   r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?\)")
OBSERVATION = re.compile(r"\s*- \[(?!(?:\s*|[xX-])\])[^\]]+\]( .*\S.*)")
# Tokens inside a link are not read.
LINK = re.compile(r"\[\[(?=\s*[^\s|])[^\[\]]+\]\]")
FENCE = re.compile(r"\s*(`{3,}(?!.*`)|~{3,})(.*)")
TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})"
                  r"(?:\.[0-9]+)?(?:[Zz]|([+-])([0-9]{2}):([0-9]{2}))")
AUTHOR = re.compile("[0-9a-f]{8}")
WRITE = re.compile(r"([0-9a-f]{12})\.([1-9][0-9]*)")
CHECKSUM = re.compile("sha256:[0-9a-f]{64}")
VAULT = re.compile(f"org|(?:team|person|agent)/{NAME}")
RECORD_FILE = re.compile(rf"vaults/(?:{VAULT.pattern})/\.exograph/authors/[^/]+\.md")
LOG_FILE = re.compile(rf"vaults/(?:{VAULT.pattern})/\.exograph/writes/[^/]+/[^/]+\.jsonl")

RECOVER = {
    "author_record":
        "Stop every writer. Copy the record back from a backup of this root, or from the "
        "vault's own git if it was ever committed (in the vault's folder: git log --all -- "
        ".exograph/authors/ID.md). If no copy exists, leave it missing. Do not write one from "
        "the name on the stamp: that does not say who the writer acted for, or with which "
        "client.",
    "write_entry":
        "Stop every writer: a new write can reuse a lost number at the end of a log and "
        "close the gap. Copy back from a backup each file of this vault's "
        ".exograph/writes/ that is absent or shorter here. If no copy exists, the write ids "
        "and evidence stay lost.",
    "read_line":
        "Look in the backup for this session's file (*/SESSION.jsonl) in the logs of the "
        "other vaults, and copy back any that is absent or shorter here. The entry does not "
        "say which vault held the note, so do not infer it. If the backup has no such line, "
        "none may ever have been written: the vault was gone, or the write was interrupted.",
    "unlogged_lines":
        "Compare with a backup or an earlier inventory. Copy the log back if it is there. If "
        "the lines were copied or edited by hand, there is nothing to recover.",
    "damaged_log_lines":
        "Compare with a backup. An append cut short by a crash or a full disk leaves such a "
        "line and lost no write. If the backup's file reads whole, copy it back.",
    "session_number":
        "Compare with a backup or an earlier inventory: the numbers belong to the session, "
        "so the missing write may be in any vault. A server may also have skipped a number.",
    "inventory_record":
        "Stop every writer and copy the file back from the backup the inventory describes.",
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
    for top in sorted(base.iterdir()):
        inside = [top] if top.name == "org" else (
            sorted(top.iterdir()) if top.name in ("team", "person", "agent") else [])
        for path in inside:
            name = path.relative_to(base).as_posix()
            if VAULT.fullmatch(name) and path.is_dir() and not path.is_symlink():
                found[name] = path
    if not found:
        raise ValueError(f"no vault under {base}")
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


def text_lines(lines):
    """The (number, line) pairs outside the frontmatter and fenced code."""
    start = 0
    if lines[0].lstrip("\ufeff").rstrip() == "---":
        start = next((i + 1 for i, line in enumerate(lines)
                      if i and line.rstrip() in ("---", "...")), 0)
    fence = None
    for number, line in enumerate(lines[start:], start):
        mark = FENCE.fullmatch(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
        elif mark:
            fence = mark[1]
        else:
            yield number, line


def read_note(data):
    """Where each line of a note is, and for each observation its stamp's author id: ""
    when the stamp has none, None when there is no stamp."""
    lines = [line.removesuffix("\r") for line in data.decode("utf-8", "replace").split("\n")]
    places, stamps = defaultdict(list), {}
    for number, line in enumerate(lines):
        places[line.rstrip()].append(number)
    for number, line in text_lines(lines):
        found = OBSERVATION.fullmatch(line)
        if found:
            ids = [stamp[1] or "" for stamp in STAMP.finditer(LINK.sub(" ", found[1]))
                   if is_date(*stamp.group(2, 3, 4))]
            stamps[number] = ids[-1] if ids else None
    return dict(checksum="sha256:" + hashlib.sha256(data).hexdigest(), places=places,
                stamps=stamps)


# ---------------------------------------------------------------------------
# Author records
# ---------------------------------------------------------------------------

def record_version(stem, data):
    """1 or 2 for a record whose id is the hash of its fields (contract 5.1 and 7.5), as
    the server requires; else None."""
    if len(data) > MAX_RECORD:
        return None
    lines = [line.rstrip() for line in data.decode("utf-8", "replace").split("\n")]
    if lines[0] != "---" or "---" not in lines[1:]:
        return None
    fields = {}
    for line in lines[1:lines.index("---", 1)]:
        key, _, value = line.partition(":")
        value = value.strip()
        try:
            fields[key] = json.loads(value) if value.startswith('"') else value.strip("'")
        except ValueError:
            return None

    def block(head, *names):
        return head + "\n" + "".join(f"{name}={fields.get(name, '')}\n" for name in names)

    client = ("model", "model_trust", "harness", "harness_trust")
    if fields.get("type") != "author" or fields.get("id") != stem:
        return None
    if fields.get("chain"):
        version = 2
        text = block("exograph-author/2", "kind", "chain", "owners", "identity_trust", *client)
        if fields.get("salt"):
            text += f"salt={fields['salt']}\n"
        whole = fields.get("identity_trust") in ("credential", "local")
    else:
        version = 1
        text = block("exograph-author/1", "kind", "principal", "agent", *client)
        whole = fields.get("principal") and fields.get("agent")
    whole = whole and fields.get("kind") in ("human", "ai", "mixed", "unknown")
    return version if whole and hashlib.sha256(text.encode()).hexdigest()[:8] == stem else None


# ---------------------------------------------------------------------------
# Log lines
# ---------------------------------------------------------------------------

DUPLICATES = object()


def pairs(items):
    out = dict(items)
    out[DUPLICATES] = {key for key, n in Counter(key for key, _ in items).items() if n > 1}
    return out


def need(ok):
    if not ok:
        raise ValueError


def no_constant(name):
    raise ValueError(f"{name} is not JSON")


def text(value):
    need(isinstance(value, str))
    value.encode()  # half a surrogate pair is refused
    return value


def number(value):
    need(type(value) is int and 0 <= value < 2**64)
    return value


def optional(kind):
    return lambda value: None if value is None else kind(value)


def many(kind):
    def read(value):
        need(isinstance(value, list))
        return [kind(item) for item in value]
    return read


def tools(value):
    need(isinstance(value, dict))
    return {key: number(n) for key, n in value.items() if key is not DUPLICATES}


def struct(*fields):
    """A struct of the log, as `serde` reads it: an object by name, in which a field comes
    once and any other key is skipped, or an array by position."""
    def read(value):
        if isinstance(value, list):
            need(len(value) <= len(fields))
            value = {names[0]: item for (names, _, _), item in zip(fields, value)}
        need(isinstance(value, dict))
        out = {}
        for names, kind, default in fields:
            given = [name for name in names if name in value]
            need(len(given) < 2 and not value.get(DUPLICATES, set()) & set(names))
            need(given or default is not need)
            out[names[0]] = kind(value[given[0]]) if given else default
        return out
    return read


READ_SET = struct(
    (("code",), many(text), []), (("commits",), many(text), []),
    (("notes",), many(struct((("vault",), text, ""), (("path",), text, need),
                             (("checksum",), text, need))), []),
    (("tools",), tools, {}))
LINE = struct(
    (("v",), number, 0), (("id",), text, ""), (("order",), optional(number), None),
    (("time",), text, ""), (("session",), text, ""), (("author",), text, ""),
    (("note",), text, ""), (("before",), optional(text), None),
    (("after",), optional(text), None), (("lines",), many(text), []),
    (("served", "read_set"), READ_SET, None), (("write",), optional(text), None),
    (("vault",), text, ""),
    (("notes",), many(struct((("path",), text, ""), (("checksum",), text, ""),
                             (("at",), optional(number), None))), []))


def unix(time):
    """Unix seconds of an RFC 3339 time."""
    found = TIME.fullmatch(time)
    need(found and is_date(*found.group(1, 2, 3)))
    year, month, day, hour, minute, second = map(int, found.group(1, 2, 3, 4, 5, 6))
    offset_hour, offset_minute = int(found[8] or 0), int(found[9] or 0)
    need(hour < 24 and minute < 60 and second <= 60 and offset_hour < 24 and offset_minute < 60)
    days = datetime.date(2000 + year % 400, month, day).toordinal() + (year // 400) * 146097
    offset = (offset_hour * 60 + offset_minute) * (-1 if found[7] == "-" else 1)
    return ((days * 24 + hour) * 60 + minute - offset) * 60 + second


def write_id(value):
    found = WRITE.fullmatch(value)
    need(found and int(found[2]) < 2**64)
    return found[1], int(found[2])


def parse(data):
    """A log line as ("entry" | "read", fields), or None when the server would not take it."""
    try:
        need(len(data) <= MAX_LOG_LINE and sum(map(data.count, (b'"', b",", b"[", b"{")))
             <= MAX_PIECES)
        value = json.loads(data.decode().strip(), object_pairs_hook=pairs,
                           parse_constant=no_constant)
        line = LINE(value)
        need(line["v"] == 1)
        if line["write"] is not None:
            write_id(line["write"])
            need(VAULT.fullmatch(line["vault"]) and line["notes"])
            for note in line["notes"]:
                need(note["path"] and CHECKSUM.fullmatch(note["checksum"])
                     and note["at"] is not None)
            return "read", dict(write=line["write"], vault=line["vault"],
                                places={note["at"] for note in line["notes"]})
        session, n = write_id(line["id"])
        need(session == line["session"] and AUTHOR.fullmatch(line["author"]) and line["note"])
        need(line["order"] is None or 0 < line["order"] <= 2**53)
        # The server does not read `redacted`, so a bad one does not damage the line.
        served = value.get("served", {}) if isinstance(value, dict) else {}
        redacted = served.get("redacted", 0) if isinstance(served, dict) else 0
        return "entry", dict(
            id=line["id"], n=(session, n), order=line["order"], time=unix(line["time"]),
            author=line["author"], note=line["note"], before=line["before"], after=line["after"],
            lines=[item.rstrip() for item in line["lines"]],
            redacted=redacted if type(redacted) is int else 0)
    except (ValueError, RecursionError):
        return None


def write_order(entries):
    """By `order`; entries from before it was recorded, by time (contract 5.2)."""
    old = sorted((e for e in entries if e["order"] is None), key=lambda e: (e["time"], e["n"]))
    new = sorted((e for e in entries if e["order"] is not None),
                 key=lambda e: (e["order"], e["n"]))
    return list(heapq.merge(old, new, key=lambda e: e["time"]))


# ---------------------------------------------------------------------------
# One vault
# ---------------------------------------------------------------------------

def read_vault(name, path):
    """The derived notes of a vault, and its records and log where the server reads them."""
    vault = dict(notes={}, records={}, entries=[], reads=[], damaged=0, oversize=0)
    for file in walk(path):
        parts = file.relative_to(path).parts
        if parts[:2] == (".exograph", "authors") and len(parts) == 3 and file.suffix == ".md":
            version = record_version(file.stem, file.read_bytes())
            if version:
                vault["records"][file.stem] = version
        elif parts[:2] == (".exograph", "writes") and len(parts) == 4 and file.suffix == ".jsonl":
            for line in file.read_bytes().split(b"\n"):
                if not line.strip():
                    continue
                kind, fields = parse(line) or (None, None)
                if kind == "entry":
                    vault["entries"].append(fields)
                elif kind is None:
                    vault["damaged"] += 1
                elif fields["vault"] != name:
                    # A read line about a write of its own vault adds nothing.
                    vault["reads"].append(fields)
        elif (file.suffix == ".md" and parts[0] != "sources"
              and not any(part.startswith(".") for part in parts[:-1])):
            if file.stat().st_size > MAX_NOTE:
                vault["oversize"] += 1
            else:
                vault["notes"]["/".join(parts)] = read_note(file.read_bytes())
    vault["entries"] = write_order(vault["entries"])
    return vault


def landed(vault):
    """The entries of the writes the server credits, by position, and whether each is
    proved to have reached its note.

    The log line is written first, so an interrupted write leaves an entry with nothing
    behind it (contract 5.2). The server credits any entry with a line in its note, and
    such a line may be older than the write. The proof is the checksum the write left: the
    note's own now, or the one another write found."""
    entries, notes = vault["entries"], vault["notes"]
    befores = {(e["note"], e["before"]) for e in entries if e["before"]}
    groups = defaultdict(list)
    for position, entry in enumerate(entries):
        if entry["note"] in notes:
            groups[entry["note"], entry["before"]].append((position, entry))
    found = {}
    for (note, _), group in groups.items():
        seen = [item for item in group if item[1]["after"]
                and (item[1]["after"] == notes[note]["checksum"]
                     or (note, item[1]["after"]) in befores)]
        rest = seen or group
        for i, (position, entry) in enumerate(rest):
            retried = any(e["after"] == entry["after"] and e["lines"] == entry["lines"]
                          for _, e in rest[i + 1:])
            if not retried and any(line in notes[note]["places"] for line in entry["lines"]):
                found[position] = bool(seen)
    return found


def unlogged(vault, credited):
    """How many lines of each note carry an author id and belong to no credited write. A
    write claims the first copy of a line that no earlier one has."""
    claimed = set()
    for position in sorted(credited):
        entry = vault["entries"][position]
        for line in entry["lines"]:
            for place in vault["notes"][entry["note"]]["places"].get(line, ()):
                if (entry["note"], place) not in claimed:
                    claimed.add((entry["note"], place))
                    break
    return Counter(path for path, note in sorted(vault["notes"].items())
                   for place, author in note["stamps"].items()
                   if author and (path, place) not in claimed)


# ---------------------------------------------------------------------------
# What is missing
# ---------------------------------------------------------------------------

def finding(kind, vault, **facts):
    return dict(kind=kind, vault=vault, **facts, recover=RECOVER[kind])


def check(root):
    """What the files of `root` say about their own provenance records."""
    held = {name: read_vault(name, path) for name, path in vaults(root).items()}
    counts, missing, unexplained = {}, [], []
    places = defaultdict(set)
    for vault in held.values():
        for read in vault["reads"]:
            places[read["vault"], read["write"]] |= read["places"]

    for name, vault in held.items():
        stamps = Counter(author for note in vault["notes"].values()
                         for author in note["stamps"].values())
        logged = Counter(entry["author"] for entry in vault["entries"])
        for author in sorted({*filter(None, stamps), *logged} - set(vault["records"])):
            # The server writes the record before the entry that names it. A stamp alone
            # may have been typed or pasted.
            file = Path("vaults", name, ".exograph/authors", author + ".md")
            (missing if logged[author] else unexplained).append(finding(
                "author_record", name, author=author, entries=logged[author],
                lines=stamps[author], file=str(file),
                state="damaged" if (Path(root) / file).exists() else "absent"))

        credited = landed(vault)
        for position, proved in sorted(credited.items()):
            entry = vault["entries"][position]
            found = len(places.get((name, entry["id"]), ()))
            if found < entry["redacted"]:
                (missing if proved else unexplained).append(finding(
                    "read_line", name, write=entry["id"], note=entry["note"], named=found,
                    expected=entry["redacted"]))
        extra = unlogged(vault, credited)
        if extra:
            unexplained.append(finding("unlogged_lines", name, lines=sum(extra.values()),
                                       notes=dict(extra)))
        if vault["damaged"]:
            unexplained.append(finding("damaged_log_lines", name, lines=vault["damaged"]))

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
        if gaps or orphans:
            lost = sum(end - start + 1 for start, end in gaps)
            missing.append(finding("write_entry", name, at_least=max(lost, len(orphans)),
                                   orders=gaps, writes=orphans))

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

def files(root):
    return {file.relative_to(root).as_posix(): file.read_bytes()
            for path in vaults(root).values() for file in walk(path)}


def describe(data):
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), lines=data.count(b"\n"))


def inventory(root):
    """Size, checksum and line count of every file of every vault, outside `.git`."""
    return {name: describe(data) for name, data in files(root).items()}


def compare(root, before):
    """What `before`, an inventory, lists and `root` no longer holds as it was: first the
    records and logs, which nothing rewrites, then other files, which people edit. A log
    may have grown: it is only ever appended to."""
    now = files(root)
    records, others = [], []
    for name, was in sorted(before.items()):
        data = now.get(name)
        kept = data[:was["bytes"]] if data and LOG_FILE.fullmatch(name) else data
        if data is not None and describe(kept) == was:
            continue
        fixed = RECORD_FILE.fullmatch(name) or LOG_FILE.fullmatch(name)
        (records if fixed else others).append(finding(
            "inventory_record" if fixed else "inventory_file", None, file=name,
            state="absent" if data is None else "changed", lines_before=was["lines"],
            lines_now=data.count(b"\n") if data else 0))
    return records, others


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def verdict(report):
    if report["missing"]:
        return "INCOMPLETE  Provenance is missing."
    if report["unexplained"]:
        return "REVIEW  Provenance may be missing. The files alone cannot tell."
    if report["compared"]:
        return "NO LOSS FOUND  Every file of the inventory is there."
    return "NO LOSS FOUND  A loss that leaves no trace needs an earlier inventory."


def show(report):
    def listed(counts):
        return ", ".join(f"{n} {key.replace('_', ' ')}" for key, n in counts.items() if n)

    for name, counts in report["vaults"].items():
        counts = dict(counts)
        old = listed(counts.pop("never_recorded"))
        print(f"{name}: {listed(counts) or 'no provenance records'}")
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
        report = check(args.root)
        if args.previous:
            before = json.loads(args.previous.read_text())
            if not before:
                raise ValueError("the inventory lists nothing")
            records, others = compare(args.root, before)
            report.update(compared=True, missing=report["missing"] + records,
                          unexplained=report["unexplained"] + others)
        if args.save:
            if args.save.resolve().is_relative_to(args.root.resolve()):
                raise ValueError("save the inventory outside the root")
            listed = json.dumps(inventory(args.root), indent=1)
            # Note paths are private, so the inventory is too.
            with open(os.open(args.save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                out.write(listed + "\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"cannot check this root: {error!r}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(dict(report, verdict=verdict(report).split("  ")[0]), indent=1))
    else:
        show(report)
    return 1 if report["missing"] or report["unexplained"] else 0


if __name__ == "__main__":
    sys.exit(main())
