#!/usr/bin/env python3
"""Say which provenance records a local root has lost, as far as its files can tell.

Reads the files of a stopped schema-2 root and changes nothing in it. A finding is
"missing" when a surviving file proves that something else existed, and "unexplained"
when a loss would look like this but so would an edit by hand. What older versions
never recorded is counted apart and is not a finding. Nothing here works out who wrote
a line: a lost record is named by its id and left lost.

The rules are those of docs/CONTRACT.md 4.2, 5.1, 5.2 and 7.5.
"""

import argparse
from collections import Counter, defaultdict
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import sys

STAMP = re.compile(r"\(by:[a-z0-9][A-Za-z0-9-]*(?:@([0-9a-f]{8}))? "
                   r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)")
OBSERVATION = re.compile(r"\s*- \[(?!(?:\s*|[xX-])\])[^\]]+\] .*\S")
FENCE = re.compile(r"\s*(`{3,}(?!.*`)|~{3,})(.*)")
AUTHOR = re.compile(r"[0-9a-f]{8}")
WRITE = re.compile(r"([0-9a-f]{12})\.([1-9][0-9]*)")
VAULT = re.compile(r"org|(?:team|person|agent)/[a-z0-9][A-Za-z0-9-]*")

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
        "say which vault held the note, so do not infer it.",
    "unlogged_lines":
        "Compare with a backup or an earlier inventory. Copy the log back if it is there. If "
        "the lines were copied or edited by hand, there is nothing to recover.",
    "damaged_log_lines":
        "Compare with a backup. An append cut short by a crash or a full disk leaves such a "
        "line and lost no write. If the backup's file reads whole, copy it back.",
    "session_number":
        "Compare with a backup or an earlier inventory: the numbers belong to the session, "
        "so the missing write may be in any vault. A server may also have skipped a number.",
    "inventory":
        "Stop every writer and copy the file back from the backup the inventory describes.",
}


# ---------------------------------------------------------------------------
# Reading a root
# ---------------------------------------------------------------------------

def fail(error):
    raise error


def walk(top):
    """Every regular file below `top`, outside `.git`, in path order. An unreadable
    directory is an error, since skipping it would hide a loss."""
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


def text_lines(data):
    """The lines of a note outside its frontmatter and fenced code."""
    lines = [line.removesuffix("\r") for line in data.decode("utf-8", "replace").split("\n")]
    if lines[0].lstrip("\ufeff").rstrip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.rstrip() in ("---", "..."):
                lines = lines[i + 1:]
                break
    fence = None
    for line in lines:
        mark = FENCE.fullmatch(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
        elif mark:
            fence = mark[1]
        else:
            yield line.rstrip()


def parse(line):
    """A log line as ("entry" | "read", fields), or None when it is damaged."""
    try:
        raw = json.loads(line)
        if raw["v"] != 1:
            return None
        if raw.get("write") is not None:
            places = {note["at"] for note in raw["notes"]}
            if (not WRITE.fullmatch(raw["write"]) or not VAULT.fullmatch(raw["vault"])
                    or not places or not all(type(at) is int and at >= 0 for at in places)
                    or not all(note["path"] and note["checksum"] for note in raw["notes"])):
                return None
            return "read", dict(write=raw["write"], vault=raw["vault"], places=places)
        order = raw.get("order")
        lines = raw.get("lines", [])
        if (WRITE.fullmatch(raw["id"])[1] != raw["session"] or not AUTHOR.fullmatch(raw["author"])
                or not raw["note"]
                or not all(isinstance(text, str) for text in [raw["note"], raw["time"], *lines])
                or not all(isinstance(raw.get(key), (str, type(None)))
                           for key in ("before", "after"))
                or not (order is None or type(order) is int and 0 < order <= 2**53)):
            return None
        redacted = raw.get("served", {}).get("redacted", 0)
        return "entry", dict(
            id=raw["id"], order=order, time=raw["time"], author=raw["author"], note=raw["note"],
            before=raw.get("before"), after=raw.get("after"),
            lines=[text.rstrip() for text in lines],
            redacted=redacted if type(redacted) is int else 0)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def write_order(entries):
    """By `order`; entries from before it was recorded, by time (contract 5.2)."""
    def number(entry):
        session, n = entry["id"].split(".")
        return session, int(n)
    old = sorted((e for e in entries if e["order"] is None), key=lambda e: (e["time"], *number(e)))
    new = sorted((e for e in entries if e["order"] is not None),
                 key=lambda e: (e["order"], *number(e)))
    return list(heapq.merge(old, new, key=lambda e: e["time"]))


def landed(entries, notes):
    """The entries whose write reached its note. The log line is written first, so an
    interrupted write leaves an entry with nothing behind it, and its retry gets the
    credit (contract 5.2)."""
    befores = {(e["note"], e["before"]) for e in entries if e["before"]}
    groups = defaultdict(list)
    for entry in entries:
        groups[entry["note"], entry["before"]].append(entry)
    found = []
    for (note, _), group in groups.items():
        if note not in notes:
            continue
        seen = [e for e in group if e["after"]
                and (e["after"] == notes[note]["checksum"] or (note, e["after"]) in befores)]
        rest = seen or group
        for i, entry in enumerate(rest):
            retried = any(e["after"] == entry["after"] and e["lines"] == entry["lines"]
                          for e in rest[i + 1:])
            if not retried and any(text in notes[note]["lines"] for text in entry["lines"]):
                found.append(entry)
    return found


def read_vault(path):
    """The derived notes of a vault, and its records and log where the server reads them."""
    notes, records, entries, reads, damaged = {}, {}, [], [], 0
    for file in walk(path):
        parts = file.relative_to(path).parts
        if parts[:2] == (".exograph", "authors") and len(parts) == 3 and file.suffix == ".md":
            data = file.read_bytes()
            whole = re.search(rb"^id: [\"']?%s[\"']?\r?$" % re.escape(file.stem).encode(),
                              data, re.MULTILINE)
            if whole and data.rstrip().endswith(b"\n---"):
                records[file.stem] = data
        elif parts[:2] == (".exograph", "writes") and len(parts) == 4 and file.suffix == ".jsonl":
            for line in file.read_bytes().split(b"\n"):
                if line.strip():
                    kind, fields = parse(line) or (None, None)
                    if kind == "entry":
                        entries.append(fields)
                    elif kind == "read":
                        reads.append(fields)
                    else:
                        damaged += 1
        elif (file.suffix == ".md" and parts[0] != "sources"
              and not any(part.startswith(".") for part in parts[:-1])):
            data = file.read_bytes()
            notes["/".join(parts)] = dict(checksum="sha256:" + hashlib.sha256(data).hexdigest(),
                                          lines=Counter(text_lines(data)))
    return dict(notes=notes, records=records, entries=write_order(entries), reads=reads,
                damaged=damaged)


# ---------------------------------------------------------------------------
# What is missing
# ---------------------------------------------------------------------------

def finding(kind, vault, **facts):
    return dict(kind=kind, vault=vault, **facts, recover=RECOVER[kind])


def check(root):
    """What the files of `root` say about their own provenance records."""
    held = {name: read_vault(path) for name, path in vaults(root).items()}
    counts, missing, unexplained = {}, [], []
    places = defaultdict(set)
    for vault in held.values():
        for read in vault["reads"]:
            places[read["vault"], read["write"]] |= read["places"]

    for name in sorted({*held, *(vault for vault, _ in places)}):
        vault = held.get(name) or dict(notes={}, records={}, entries=[], reads=[], damaged=0)
        entries = vault["entries"]
        written = landed(entries, vault["notes"])
        logged = defaultdict(Counter)
        for entry in written:
            logged[entry["note"]].update(entry["lines"])

        stamped, unlogged, bare, unstamped, observations = Counter(), {}, 0, 0, 0
        for path, note in vault["notes"].items():
            for text, copies in note["lines"].items():
                if not OBSERVATION.fullmatch(text):
                    continue
                observations += copies
                stamps = STAMP.findall(text)
                if not stamps:
                    unstamped += copies
                elif not stamps[-1]:
                    bare += copies
                else:
                    stamped[stamps[-1]] += copies
                    extra = copies - logged[path][text]
                    if extra > 0:
                        unlogged[path] = unlogged.get(path, 0) + extra

        credited = Counter(entry["author"] for entry in entries)
        for author in sorted({*stamped, *credited} - set(vault["records"])):
            # The server writes the record before the entry that names it. A stamp alone
            # may have been typed or pasted.
            file = Path("vaults", name, ".exograph/authors", author + ".md")
            (missing if credited[author] else unexplained).append(finding(
                "author_record", name, author=author, entries=credited[author],
                lines=stamped[author], file=str(file),
                state="damaged" if (Path(root) / file).exists() else "absent"))

        orders = {entry["order"] for entry in entries} - {None}
        gaps, last = [], 0
        for order in sorted(orders):
            if order > last + 1:
                gaps.append([last + 1, order - 1])
            last = order
        ids = {entry["id"] for entry in entries}
        orphans = sorted(write for vault_id, write in places
                         if vault_id == name and write not in ids)
        if gaps or orphans:
            lost = sum(end - start + 1 for start, end in gaps)
            missing.append(finding("write_entry", name, at_least=max(lost, len(orphans)),
                                   orders=gaps, writes=orphans))
        for entry in written:
            named = len(places.get((name, entry["id"]), ()))
            if named < entry["redacted"]:
                missing.append(finding("read_line", name, write=entry["id"], note=entry["note"],
                                       named=named, expected=entry["redacted"]))
        if unlogged:
            unexplained.append(finding("unlogged_lines", name, lines=sum(unlogged.values()),
                                       notes=dict(sorted(unlogged.items()))))
        if vault["damaged"]:
            unexplained.append(finding("damaged_log_lines", name, lines=vault["damaged"]))
        if name not in held:
            continue

        counts[name] = dict(
            lines=observations, author_records=len(vault["records"]), write_entries=len(entries),
            read_lines=len(vault["reads"]),
            never_recorded=dict(
                lines_without_a_stamp=unstamped, stamps_without_an_author_id=bare,
                entries_without_an_order=sum(e["order"] is None for e in entries),
                records_without_a_chain=sum(b"\nchain:" not in r
                                            for r in vault["records"].values())))

    sessions = defaultdict(set)
    known = [entry["id"] for vault in held.values() for entry in vault["entries"]]
    for write in known + [write for _, write in places]:
        session, n = write.split(".")
        sessions[session].add(int(n))
    for session, numbers in sorted(sessions.items()):
        lost = max(numbers) - len(numbers)
        if lost:
            unexplained.append(finding("session_number", None, session=session, writes=lost))
    return dict(vaults=counts, missing=missing, unexplained=unexplained)


# ---------------------------------------------------------------------------
# An inventory taken earlier
# ---------------------------------------------------------------------------

def inventory(root):
    """Size, checksum and line count of every file of every vault, outside `.git`."""
    files = {}
    for path in vaults(root).values():
        for file in walk(path):
            data = file.read_bytes()
            files[file.relative_to(root).as_posix()] = dict(
                bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), lines=data.count(b"\n"))
    return files


def compare(root, before):
    """What `before`, an inventory, lists and `root` no longer holds as it was. A log
    may have grown since: it is only ever appended to."""
    found = []
    for name, was in sorted(before.items()):
        path = Path(root) / name
        data = path.read_bytes() if path.is_file() else None
        if data is not None:
            same = data[:was["bytes"]] if name.endswith(".jsonl") else data
            if hashlib.sha256(same).hexdigest() == was["sha256"]:
                continue
        found.append(finding(
            "inventory", None, file=name, state="absent" if data is None else "changed",
            lines_before=was["lines"], lines_now=0 if data is None else data.count(b"\n")))
    return found


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def verdict(report):
    if report["missing"]:
        return "INCOMPLETE  Records are missing."
    if report["unexplained"] and report["compared"]:
        return ("REVIEW  Every file of the inventory is there. "
                "What is unexplained was so then, or is newer.")
    if report["unexplained"]:
        return "REVIEW  Records may be missing. The files alone cannot tell."
    if report["compared"]:
        return "NO LOSS FOUND  Every file of the inventory is there."
    return "NO LOSS FOUND  A loss that leaves no trace needs an earlier inventory."


def show(report):
    for name, counts in report["vaults"].items():
        never = counts.pop("never_recorded")
        print(f"{name}: " + ", ".join(f"{n} {key.replace('_', ' ')}" for key, n in counts.items()))
        old = ", ".join(f"{n} {key.replace('_', ' ')}" for key, n in never.items() if n)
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
                        help="write an inventory to a new file")
    parser.add_argument("--previous", type=Path, metavar="FILE", help="compare with an inventory")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = check(args.root)
        report["compared"] = bool(args.previous)
        if args.previous:
            before = json.loads(args.previous.read_text())
            if not before:
                raise ValueError("the inventory lists nothing")
            report["missing"] += compare(args.root, before)
        if args.save:
            # Note paths are private, so the inventory is too.
            with open(os.open(args.save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                json.dump(inventory(args.root), out, indent=1)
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
