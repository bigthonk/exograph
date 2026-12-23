#!/usr/bin/env python3
"""Counts for the team pilot, read from the vaults of a root. MEASURES.md says what each
count means and how it is reported.

    measure.py use    --root <dir> --start <YYYY-MM-DD> [--weeks 8] [--codes <csv>]
                      [--session-day <YYYY-MM-DD>]...
    measure.py census --root <dir> [--vault <id>]... [--list]
    measure.py sample --root <dir> --start <YYYY-MM-DD> --week <n> --seed <series>
                      [--n 15] [--vault <id>]... [--session-day <YYYY-MM-DD>]...
    measure.py strip  --series <series> <filled sample sheet>
    measure.py rate   [--weeks 4] <sheet>...

Python standard library only. It reads files and changes none. Run it on the host, on
a root whose server is stopped, or on a copy. `use` with `--codes`, `census` without
`--list`, `strip` and `rate` print no name, no note path and no note text; `sample`
prints all three, for the team's eyes only.

What is read is the truth a root keeps on disk (docs/CONTRACT.md 4.2, 5.1, 5.2, 7.5):
the author records and the write log of each vault, and the notes themselves. No index
and no server is needed, and `index/`, with its live-activity file, is never opened.
"""

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import random
import re
import stat
import sys

SHARED_KINDS = ("org", "team")
VAULT_KINDS = SHARED_KINDS + ("person", "agent")
NAME = r"[a-z0-9][A-Za-z0-9-]*"
IDENTITY = re.compile(rf"(person|agent):{NAME}")
MEMBER_CODE = re.compile(r"[A-Z][0-9]{2,3}")      # M01, A01: never a name
LEFT_OUT = "-"                                      # for someone who asked to be left out
SERIES = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
STAMP = re.compile(rf"\(by:({NAME})(?:@([0-9a-f]{{8}}))? \d{{4}}(?:-\d{{2}}(?:-\d{{2}})?)?\)")
OBSERVATION = re.compile(r"^\s*- \[([^\]]+)\] ")
CHECKSUM = re.compile(r"sha256:[0-9a-f]{64}")
WRITE_ID = re.compile(r"([0-9a-f]{12})\.[1-9][0-9]*")   # <session>.<n>, n from 1 (5.2)
AUTHOR_ID = re.compile(r"[0-9a-f]{8}")
TIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z")
PROVENANCE = re.compile(r"(?<!\S)#(stated|inferred|hunch)\b")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
CHECKBOXES = {" ", "x", "-"}
TAGS = ("stated", "inferred", "hunch")
TRUSTS = ("credential", "local")
ERRORS = ("wrong_actor", "wrong_for", "wrong_owner", "wrong_kind", "wrong_source")
CODES = ("ok",) + ERRORS + ("cannot_tell",)
CAUSES = ("shared_token", "client_setup", "hand_edit", "assistant", "exograph", "unknown")
JUDGES = ("self", "other")
DEFECTS = ("unstamped", "no_author_id", "unknown_author", "stamp_mismatch", "unlogged",
           "log_mismatch", "local_identity", "no_provenance")
TEAM_SHEET = ["series", "week", "week_lines", "week_drawn", "row", "vault", "note", "line_id",
              "write_id",
              "written", "actor", "chain", "owners", "identity_trust", "kind", "provenance",
              "text", "judged_by", "code", "cause", "notes"]
SHEET = ["series", "week", "week_lines", "week_drawn", "row", "vault_kind", "actor_kind",
         "chain_length",
         "identity_trust", "provenance", "judged_by", "code", "cause"]
MAX_ORDER = 2 ** 53


class Problem(Exception):
    """Something the person running the script has to put right."""


# ---- reading a root ----

def walk(top):
    """os.walk, except that a folder that cannot be read stops the count: left to
    itself os.walk passes over it, and the count would be of what was left."""
    def stop(error):
        raise Problem(f"cannot read {error.filename}: {error.strerror}")
    return os.walk(top, onerror=stop)


def there(path, kind=None):
    """Whether the path exists; with `kind`, whether it is a "folder" or a "file". One
    that cannot be looked at raises, and stops the count: os.path's own tests answer
    "no" for it, and the count would go on without it."""
    try:
        mode = os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False
    return {None: True, "folder": stat.S_ISDIR(mode), "file": stat.S_ISREG(mode)}[kind]


def folder_or_nothing(path):
    """Whether the path is a folder. One that exists and is something else is a root
    this script does not know how to count, and it says so."""
    if there(path) and not there(path, "folder"):
        raise Problem(f"{path} is not a folder")
    return there(path)


def vault_ids(root):
    """The vaults a root holds, by id (contract 7.2), in order."""
    base = os.path.join(root, "vaults")
    if not there(base, "folder"):
        raise Problem(f"{root} has no vaults/ directory: is it a schema-2 root?")
    found = []
    if folder_or_nothing(os.path.join(base, "org")):
        found.append("org")
    for kind in ("team", "person", "agent"):
        parent = os.path.join(base, kind)
        if folder_or_nothing(parent):
            # A stray file beside the vaults is no vault; a vault is a folder.
            found += [f"{kind}/{name}" for name in sorted(os.listdir(parent))
                      if there(os.path.join(parent, name), "folder")]
    return found


def is_shared(vault):
    return vault.split("/")[0] in SHARED_KINDS


def chosen(root, wanted):
    """The vaults to look at: those named, which the root must hold, else the shared ones."""
    held = vault_ids(root)
    for ident in wanted or ():
        if ident not in held:
            raise Problem(f"{root} has no vault {ident}")
    return [ident for ident in held if (ident in wanted if wanted else is_shared(ident))]


def author_id(fields):
    """The id an author record's fields hash to (contract 5.1 and 7.5), absent values
    empty. A record with a `chain` is version 2; one with `salt` hashes that line too."""
    if "chain" in fields:
        keys = ("kind", "chain", "owners", "identity_trust", "model", "model_trust", "harness",
                "harness_trust")
        block = ["exograph-author/2"]
    else:
        keys = ("kind", "principal", "agent", "model", "model_trust", "harness", "harness_trust")
        block = ["exograph-author/1"]
    block += [f"{key}={fields.get(key, '')}" for key in keys]
    if "salt" in fields:
        block.append(f"salt={fields['salt']}")
    return hashlib.sha256("".join(line + "\n" for line in block).encode()).hexdigest()[:8]


def read_authors(vault_dir):
    """Author records by id, from the frontmatter of `.exograph/authors/<id>.md`, and how
    many files were rejected: a record whose id is not that of its fields is no record."""
    authors, rejected = {}, 0
    folder = os.path.join(vault_dir, ".exograph", "authors")
    if not there(folder):
        return authors, rejected
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".md"):
            continue
        fields = {}
        with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as file:
            for line in file.read().split("\n")[1:]:
                if line.strip() == "---":
                    break
                key, colon, value = line.partition(":")
                if colon:
                    fields[key.strip()] = value.strip()
        if "chain" in fields:
            chain = [part.strip() for part in fields["chain"].split(">")]
        elif "agent" in fields:           # a version 1 record: a chain of one
            chain = ["agent:" + fields["agent"]]
        else:
            chain = []
        if (fields.get("type") != "author" or fields.get("id") != name[:-3] or not chain
                or author_id(fields) != fields["id"]):
            rejected += 1
            continue
        # A version 1 record does not hash a trust label, and is read as `local` (7.5).
        trust = fields.get("identity_trust", "local") if "chain" in fields else "local"
        authors[fields["id"]] = {
            "chain": chain, "actor": chain[-1], "owners": fields.get("owners", ""),
            "kind": fields.get("kind", "unknown"), "identity_trust": trust,
        }
    return authors, rejected


def note_bytes(vault_dir, note):
    path = os.path.join(vault_dir, *note.split("/"))
    if not there(path, "file"):      # a folder, or a pipe that would never answer
        return None
    with open(path, "rb") as file:
        return file.read()


def is_write(entry):
    """Whether a line of the log is a write entry with every field this script reads, of
    the type and range contract 5.2 gives it. Anything else that is no read line counts
    as damaged."""
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def shaped(value, shape):
        return isinstance(value, str) and bool(shape.fullmatch(value))

    def path(value):        # a note's path in its vault: relative, and nothing to resolve
        return (text(value) and value == value.strip()
                and not any(ord(character) < 32 or ord(character) == 127 for character in value)
                and all(part not in ("", ".", "..") for part in value.split("/")))

    def whole(value):
        return isinstance(value, int) and not isinstance(value, bool)

    def checksum(value):
        return isinstance(value, str) and bool(CHECKSUM.fullmatch(value))

    return (isinstance(entry, dict) and shaped(entry.get("id"), WRITE_ID)
            and entry.get("session") == entry["id"].split(".")[0]
            and path(entry.get("note")) and shaped(entry.get("author"), AUTHOR_ID)
            and parse_time(entry.get("time")) is not None
            and isinstance(entry.get("lines"), list) and len(entry["lines"]) > 0
            and all(text(line) and "\n" not in line and "\r" not in line
                    for line in entry["lines"])
            and (entry.get("order") is None
                 or whole(entry["order"]) and 0 <= entry["order"] <= MAX_ORDER)
            and checksum(entry.get("after"))
            and (entry.get("before") is None or checksum(entry["before"])))


def is_read_line(entry):
    """A read line (contract 5.2): notes of this vault that a write to `vault` was served."""
    return (isinstance(entry, dict) and "id" not in entry
            and isinstance(entry.get("write"), str) and bool(WRITE_ID.fullmatch(entry["write"]))
            and isinstance(entry.get("vault"), str) and isinstance(entry.get("notes"), list))


class Vault:
    """One vault: its author records, and the write log read as contract 5.2 says."""

    def __init__(self, root, ident):
        self.id = ident
        self.dir = os.path.join(root, "vaults", *ident.split("/"))
        self.authors, self.rejected_authors = read_authors(self.dir)
        self.damaged = 0
        self.reads = []        # read lines: the notes of this vault a write elsewhere was served
        entries = []
        log = os.path.join(self.dir, ".exograph", "writes")
        # A vault nobody wrote to yet has no log.
        for folder, _, files in sorted(walk(log)) if there(log) else ():
            for name in sorted(files):
                if name.endswith(".jsonl"):
                    self._read_log(os.path.join(folder, name), entries)
        # Entries follow one another in `order`; those without it come first, by time,
        # then session (5.2). The time is compared as a time: as text, `.5Z` sorts before `Z`.
        entries.sort(key=lambda e: (e.get("order") is not None, e.get("order") or 0,
                                    instant(e["time"]), str(e.get("session")), e["id"]))
        self.abandoned = 0
        self.landed = self._landed(entries)

    def _read_log(self, path, entries):
        with open(path, encoding="utf-8", errors="replace") as file:
            for line in file:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    self.damaged += 1
                    continue
                if is_write(entry):
                    entries.append(entry)
                elif is_read_line(entry):
                    self.reads.append(entry)
                else:
                    self.damaged += 1

    def _landed(self, entries):
        """The entries that landed, by the three rules of contract 5.2. An entry is
        abandoned when the note does not hold its lines; when an identical entry (same
        note, checksums and lines) follows it, which found the note unchanged; and when
        the note was never found in its `after` while another entry with the same note
        and `before` has an `after` the note was found in: that one landed instead."""
        by_note = {}
        for entry in entries:
            by_note.setdefault(entry["note"], []).append(entry)
        abandoned = set()
        for note, group in by_note.items():
            data = note_bytes(self.dir, note)
            held = set(data.decode("utf-8", "replace").split("\n")) if data is not None else set()
            # The checksums the note was found in: what it holds now, and what any write
            # found before it wrote.
            found = {entry.get("before") for entry in group}
            if data is not None:
                found.add("sha256:" + hashlib.sha256(data).hexdigest())
            last = {}
            for place, entry in enumerate(group):
                last[(entry.get("before"), entry.get("after"), tuple(entry["lines"]))] = place
            for place, entry in enumerate(group):
                key = (entry.get("before"), entry.get("after"), tuple(entry["lines"]))
                rival = any(other.get("before") == entry.get("before")
                            and other.get("after") in found
                            for other in group if other is not entry)
                if (not all(line in held for line in entry["lines"]) or last[key] != place
                        or entry.get("after") not in found and rival):
                    abandoned.add(id(entry))
        self.abandoned = len(abandoned)
        return [entry for entry in entries if id(entry) not in abandoned]

    def first_identity(self, entry):
        author = self.authors.get(entry["author"])
        return author["chain"][0] if author else None


def parse_time(text):
    """A log time (RFC 3339, UTC, with or without a fraction of a second) as a datetime
    to the second, or None."""
    match = TIME.fullmatch(text) if isinstance(text, str) else None
    try:
        return datetime.datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S") if match else None
    except ValueError:
        return None


def instant(text):
    """A log time as something that sorts in time, fractions of a second included, to
    every digit: as text, once the zeros at their end are gone, `.1` < `.15` < `.2`."""
    match = TIME.fullmatch(text)
    return (parse_time(text), (match.group(2) or ".").rstrip("0"))


def parse_day(text):
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise Problem(f"{text!r} is not a day written YYYY-MM-DD") from None


def week_of(entry, start, weeks):
    """The pilot week (from 1) the entry's UTC day falls in, or None outside the pilot."""
    days = (parse_time(entry["time"]).date() - start).days
    return days // 7 + 1 if 0 <= days < 7 * weeks else None


def read_codes(path):
    """`identity,code` rows: the pilot's code for each person, and for an agent that acts
    alone (`person:mina,M01`). A code is a capital letter and two or three digits, so
    that no name can be given as one, or `-` for someone who asked to be left out:
    nothing of theirs is counted, and no count says how much that was."""
    codes = {}
    with open(path, encoding="utf-8", newline="") as file:
        for row in csv.reader(file):
            identity, code = (cell.strip() for cell in row) if len(row) == 2 else ("", "")
            if not IDENTITY.fullmatch(identity) or not (MEMBER_CODE.fullmatch(code)
                                                         or code == LEFT_OUT):
                raise Problem(f"{path}: every row is `identity,code`, such as person:mina,M01; "
                              "a code is a capital letter and two or three digits, or -")
            if identity in codes or code != LEFT_OUT and code in codes.values():
                raise Problem(f"{path}: {identity} or {code} is there twice")
            codes[identity] = code
    return codes


def coded(identity, codes):
    if codes is None:
        return identity
    if identity not in codes:
        raise Problem(f"the codes file has no row for {identity}")
    return codes[identity]


# ---- repeat use ----

def served_notes(entry, vault, reads):
    """Every note the write's session had been served something from: those its own
    entry names, and those named by read lines in the logs of other vaults, which say
    which vault and write they complete (contract 5.2 and 7.5)."""
    served = entry.get("served") or entry.get("read_set")
    named = served.get("notes") if isinstance(served, dict) else None
    notes = []
    for note in named if isinstance(named, list) else []:
        if isinstance(note, dict):
            notes.append((note.get("vault", vault.id), note.get("path"), note.get("checksum")))
    for read_vault, read in reads.get((vault.id, entry["id"]), []):
        for note in read["notes"]:
            if isinstance(note, dict):
                notes.append((read_vault, note.get("path"), note.get("checksum")))
    return [note for note in notes if all(isinstance(part, str) for part in note)]


def colleagues_served(entry, vault, vaults, reads):
    """The other identities with a line in a shared note that this write's session was
    served something from. The log names the note and its checksum, not the lines that
    were returned, so this is the note as it stood: the checksum is the `after` of one
    landed write to it, and the lines counted are those written up to then."""
    me = vault.first_identity(entry)
    others = set()
    for note_vault, path, checksum in served_notes(entry, vault, reads):
        shared = vaults.get(note_vault)
        if shared is None or not is_shared(note_vault):
            continue
        writes = [e for e in shared.landed if e["note"] == path]
        upto = max((i for i, e in enumerate(writes) if e.get("after") == checksum), default=None)
        if upto is None:
            continue
        others |= {shared.first_identity(e) for e in writes[:upto + 1]}
    return others - {me, None}


def use(root, start, weeks, codes=None, session_days=()):
    """Writes by pilot week and by the identity each was made for. A write on a day with
    a supervised session is left out: what people did because they were asked is not use."""
    vaults = {ident: Vault(root, ident) for ident in vault_ids(root)}
    reads = {}
    for vault in vaults.values():
        for read in vault.reads:
            reads.setdefault((read["vault"], read["write"]), []).append((vault.id, read))
    left_out = {identity for identity, code in (codes or {}).items() if code == LEFT_OUT}
    rows, pairs = {}, {}
    skipped = dict.fromkeys(("abandoned", "damaged", "rejected_authors", "unknown_author",
                             "outside", "session_day"), 0)
    for vault in vaults.values():
        skipped["abandoned"] += vault.abandoned
        skipped["damaged"] += vault.damaged
        skipped["rejected_authors"] += vault.rejected_authors
        for entry in vault.landed:
            who, week = vault.first_identity(entry), week_of(entry, start, weeks)
            if who is not None:
                coded(who, codes)       # everyone who ever wrote has a code, counted or not
            if who in left_out:
                continue                # not counted, and not counted as skipped either
            if who is None:
                skipped["unknown_author"] += 1
            elif week is None:
                skipped["outside"] += 1
            elif parse_time(entry["time"]).date() in session_days:
                skipped["session_day"] += 1
            else:
                row = rows.setdefault((who, week), {"days": set(), "writes": 0,
                                                    "shared_writes": 0, "colleague_notes": 0})
                row["days"].add(parse_time(entry["time"]).date())
                row["writes"] += 1
                row["shared_writes"] += is_shared(vault.id)
                others = colleagues_served(entry, vault, vaults, reads) - left_out
                # A colleague is a person: a note only an agent acting alone wrote in
                # is no colleague's, though the host's list of pairs names it.
                row["colleague_notes"] += any(other.startswith("person:") for other in others)
                for other in others:
                    pairs[(week, who, other)] = pairs.get((week, who, other), 0) + 1
    listed = {who for who, _ in rows} | (set(codes or ()) - left_out)
    out = []
    for who in sorted(listed):
        for week in range(1, weeks + 1):
            row = rows.get((who, week))
            if row is None and codes is None:
                continue
            row = row or {"days": (), "writes": 0, "shared_writes": 0, "colleague_notes": 0}
            out.append({"who": coded(who, codes), "week": week, "write_days": len(row["days"]),
                        "writes": row["writes"], "shared_writes": row["shared_writes"],
                        "colleague_notes": row["colleague_notes"]})
    # Pairs of people, from week 2 on: week 1 holds the kick-off, when everyone was asked.
    first = 2 if weeks > 1 else 1
    seen = listed | {who for (_, reader, author) in pairs for who in (reader, author)}
    people = {who for who in seen if who.startswith("person:")}
    distinct = {(reader, author) for (week, reader, author) in pairs
                if week >= first and reader in people and author in people}
    result = {
        "start": start.isoformat(), "weeks": weeks,
        "session_days": sorted(day.isoformat() for day in session_days),
        "rows": sorted(out, key=lambda r: (r["who"], r["week"])),
        "pair_counts": {"from_week": first, "people": len(people), "distinct": len(distinct),
                        "possible": len(people) * (len(people) - 1)},
        "skipped": skipped,
    }
    if codes is None:       # who was served whose notes: for the host, never for the sheets
        result["pairs"] = [{"week": week, "reader": reader, "author": author, "writes": count}
                           for (week, reader, author), count in sorted(pairs.items())]
    return result


# ---- what the files alone show about attribution ----

def line_id(line):
    """Contract 4.4: the line without its leading whitespace, `- ` and trailing whitespace."""
    return hashlib.sha256(line.strip()[2:].strip().encode()).hexdigest()[:12]


def body_lines(lines):
    """The lines of a note that are parsed: after the frontmatter, outside fenced code. A
    fence closes on a line of the same character, at least as long, with nothing after."""
    body = 0
    if lines and lines[0].strip() == "---":
        body = next((i + 1 for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), 0)
    fence = None
    for line in lines[body:]:
        mark = FENCE.match(line)
        if fence is None and mark:
            fence = mark.group(1)
        elif fence is None:
            yield line
        elif (mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence)
              and not mark.group(2).strip()):
            fence = None


def is_observation(line):
    """An observation line (contract 4.2): `- [category] ...`, a checkbox apart."""
    match = OBSERVATION.match(line)
    return bool(match) and match.group(1) not in CHECKBOXES


def observations(vault_dir):
    """Every observation line of the vault's derived notes: (note, line)."""
    found = []
    for folder, folders, files in walk(vault_dir):
        relative = os.path.relpath(folder, vault_dir)
        folders[:] = sorted(name for name in folders if not name.startswith(".")
                            and not (relative == "." and name == "sources"))
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            note = name if relative == "." else "/".join(relative.split(os.sep) + [name])
            data = note_bytes(vault_dir, note) or b""
            found += [(note, line)
                      for line in body_lines(data.decode("utf-8", "replace").split("\n"))
                      if is_observation(line)]
    return found


def defects_of(vault, note, line, logged):
    """What the files show to be wrong with the line's attribution, by name. `logged`
    is the author id of a landed log entry that holds this occurrence of the line, or
    None when no entry is left for it."""
    found = []
    stamps = STAMP.findall(line)
    name, ident = stamps[-1] if stamps else ("", "")
    if not stamps:
        found.append("unstamped")
    elif not ident:
        found.append("no_author_id")
    elif ident not in vault.authors:
        found.append("unknown_author")
    else:
        author = vault.authors[ident]
        if author["actor"].split(":", 1)[-1] != name:
            found.append("stamp_mismatch")
        if author["identity_trust"] != "credential":
            found.append("local_identity")
    if logged is None:
        found.append("unlogged")
    elif ident and ident != logged:
        found.append("log_mismatch")
    if not PROVENANCE.search(line):
        found.append("no_provenance")
    return found


def census(root, wanted=None, listed=False):
    """Every observation line of the shared vaults, and what its stamp, author record and
    write log show to be missing or inconsistent. It cannot show a record that is wrong
    but well formed: that is what the sample is for."""
    counts = dict.fromkeys(("lines", "clean") + DEFECTS + ("rejected_authors",), 0)
    places = []
    for ident in chosen(root, wanted):
        vault = Vault(root, ident)
        counts["rejected_authors"] += vault.rejected_authors
        # Each landed entry answers for one occurrence of each of its lines: a line
        # copied by hand, stamp and all, has no entry left for its second occurrence.
        logged = {}
        for entry in vault.landed:
            for text in entry["lines"]:
                logged.setdefault((entry["note"], text), []).append(entry["author"])
        for note, line in observations(vault.dir):
            entries = logged.get((note, line), [])
            stamped = (STAMP.findall(line) or [("", "")])[-1][1]
            took = stamped if stamped in entries else (entries[0] if entries else None)
            if took is not None:
                entries.remove(took)
            found = defects_of(vault, note, line, took)
            counts["lines"] += 1
            counts["clean"] += not found
            for defect in found:
                counts[defect] += 1
            if found and listed:
                places.append({"vault": ident, "line_id": line_id(line), "defects": found})
    out = {"vaults": wanted or "shared", "counts": counts}
    if listed:
        out["places"] = places
    return out


# ---- the sample the team judges ----

def sample(root, start, week, seed, count, wanted=None, session_days=(), codes=None):
    """`count` lines written to the shared vaults in pilot week `week`, on days with no
    supervised session, drawn at random from every such line with the given seed, as
    rows of the team's sheet. A line is one the census would count: an observation of
    the note as it stands, outside frontmatter and fences, once for each time it is
    there. Each row carries the number of lines it was drawn from, and how many were
    drawn. With the codes file, the lines of someone it leaves out (`-`) are not drawn,
    and neither is a line whose author record cannot be read, while anyone is left out:
    it may be theirs. Nothing returned says how many were kept back, or whether any."""
    left_out = {identity for identity, code in (codes or {}).items() if code == LEFT_OUT}
    if not SERIES.fullmatch(seed):
        raise Problem("the seed is the series' name: lowercase letters, digits and -")
    universe = []
    for ident in chosen(root, wanted):
        vault = Vault(root, ident)
        held = {}
        for place in observations(vault.dir):
            held[place] = held.get(place, 0) + 1
        for entry in vault.landed:
            who = vault.first_identity(entry)
            for line in entry["lines"]:
                # Every landed entry takes its occurrence, whatever its week, so that an
                # earlier week's line is not counted for a later entry with the same text.
                if not held.get((entry["note"], line)):
                    continue
                held[(entry["note"], line)] -= 1
                if (week_of(entry, start, week) != week
                        or parse_time(entry["time"]).date() in session_days):
                    continue
                if codes is not None and who is not None:
                    coded(who, codes)       # everyone with a line has a code, as for `use`
                if who in left_out or who is None and left_out:
                    continue
                universe.append((ident, entry, vault.authors.get(entry["author"]), line))
    universe.sort(key=lambda item: (item[0], item[1]["id"], item[3]))
    drawn = random.Random(f"{seed}/{week}").sample(universe, min(count, len(universe)))
    rows = []
    for number, (ident, entry, author, line) in enumerate(drawn, 1):
        author = author or {"chain": [], "actor": "", "owners": "", "kind": "unknown",
                            "identity_trust": ""}
        tag = PROVENANCE.findall(line)
        rows.append({
            "series": seed, "week": week, "week_lines": len(universe),
            "week_drawn": len(drawn), "row": number,
            "vault": ident, "note": entry["note"], "line_id": line_id(line),
            "write_id": entry["id"], "written": entry["time"][:10], "actor": author["actor"],
            "chain": " > ".join(author["chain"]), "owners": author["owners"],
            "identity_trust": author["identity_trust"], "kind": author["kind"],
            "provenance": tag[-1] if tag else "", "text": line,
            "judged_by": "", "code": "", "cause": "", "notes": "",
        })
    return rows, len(universe)


def write_sheet(rows, columns, out):
    writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)


def read_sheet(path):
    """The rows of a sample sheet, the team's or the stripped one. Every column that goes
    on to the supervisor is checked against the words and numbers it may hold, so that a
    name typed into one of them stops the script instead of leaving the team."""
    with open(path, encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
    for number, row in enumerate(rows, 2):
        # A row cut short reads as empty cells, and an error in it as a line not judged.
        if None in row or None in row.values():
            raise Problem(f"{path}, line {number}: the row has not the cells of the header")
    for column in ("series", "week", "week_lines", "week_drawn", "row", "identity_trust",
                   "provenance", "judged_by", "code", "cause"):
        if column not in (reader.fieldnames or ()):
            raise Problem(f"{path} is not a sample sheet: it has no column {column}")
    seen = set()
    for row in rows:
        where = f"{path}, row {row['row']}"
        for column in ("week", "week_lines", "week_drawn", "row"):
            if not (row[column] or "").strip().isdigit():
                raise Problem(f"{where}: {column} is a number")
            row[column] = int(row[column])
        for column, allowed in (("identity_trust", TRUSTS), ("provenance", TAGS),
                                ("judged_by", JUDGES), ("code", CODES), ("cause", CAUSES)):
            row[column] = (row[column] or "").strip()
            if row[column] and row[column] not in allowed:
                raise Problem(f"{where}: {column} is {', '.join(allowed)} or empty, "
                              f"not {row[column]!r}")
        if not SERIES.fullmatch(row["series"] or ""):
            raise Problem(f"{where}: the series is lowercase letters, digits and -")
        if row["cause"] and row["code"] not in ERRORS:
            raise Problem(f"{where}: a cause belongs only to an error")
        key = (row["series"], row["week"], row["row"])
        if key in seen:
            raise Problem(f"{where}: week {row['week']} has this row twice")
        seen.add(key)
    return rows


def whole_draws(rows):
    """The rows by week, once each week is seen to hold its whole draw: rows 1 to
    `week_drawn`, no more than `week_lines`. A sheet that lost a row in editing would
    otherwise pass for a smaller draw."""
    weeks = {}
    for row in rows:
        weeks.setdefault(row["week"], []).append(row)
    for number, found in weeks.items():
        lines, drawn = found[0]["week_lines"], found[0]["week_drawn"]
        if any((row["week_lines"], row["week_drawn"]) != (lines, drawn) for row in found):
            raise Problem(f"week {number} gives two numbers of lines it was drawn from")
        if drawn > lines:
            raise Problem(f"week {number} has more rows than lines it was drawn from")
        if sorted(row["row"] for row in found) != list(range(1, drawn + 1)):
            raise Problem(f"week {number} does not hold rows 1 to {drawn}: its whole draw")
    return weeks


def strip(path, series):
    """The supervisor's sheet from the team's filled one: the codes, and of each line only
    what kind of vault and author it had. No name, path, id, text or free-text note. The
    series is given by the caller, and every row must carry it: a cell of that column
    is free text like any other, and is not what goes out. The rows of each week come
    out in a new order of the system's choosing and are numbered again, so that a row
    of this sheet cannot be matched to a row of the team's by its number."""
    if not SERIES.fullmatch(series):
        raise Problem("the series is lowercase letters, digits and -")
    rows = []
    for row in read_sheet(path):
        missing = [column for column in TEAM_SHEET if row.get(column) is None]
        if missing:
            raise Problem(f"{path} is not a team sheet: it has no column {missing[0]}")
        where = f"{path}, row {row['row']}"
        if row["series"] != series:
            raise Problem(f"{where}: the series is not {series}")
        chain = [part for part in row["chain"].split(" > ") if part]
        kind, actor = row["vault"].split("/")[0], row["actor"].split(":")[0]
        if kind not in VAULT_KINDS or actor not in ("person", "agent", ""):
            raise Problem(f"{where}: the vault or the actor is not one the script wrote")
        rows.append({
            "series": series, "week": row["week"], "week_lines": row["week_lines"],
            "week_drawn": row["week_drawn"], "row": row["row"], "vault_kind": kind,
            "actor_kind": actor, "chain_length": len(chain),
            "identity_trust": row["identity_trust"], "provenance": row["provenance"],
            "judged_by": row["judged_by"], "code": row["code"], "cause": row["cause"],
        })
    out = []
    for _, found in sorted(whole_draws(rows).items()):
        random.SystemRandom().shuffle(found)
        out += [dict(row, row=number) for number, row in enumerate(found, 1)]
    return out


def interval(errors, judged, level=0.95):
    """The exact (Clopper-Pearson) interval for `errors` of `judged`, as fractions."""
    if judged == 0:
        return None

    def tail(p, most):          # P(X <= most) for X ~ Binomial(judged, p)
        return sum(math.comb(judged, k) * p ** k * (1 - p) ** (judged - k)
                   for k in range(most + 1))

    def solve(target, most):    # the p at which P(X <= most) falls to `target`
        low, high = 0.0, 1.0
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if tail(middle, most) > target else (low, middle)
        return (low + high) / 2

    alpha = (1 - level) / 2
    lower = 0.0 if errors == 0 else solve(1 - alpha, errors - 1)
    upper = 1.0 if errors == judged else solve(alpha, errors)
    return [round(lower, 4), round(upper, 4)]


def rate(paths, expected_weeks=4):
    """Errors of lines judged, week by week, for the sheets of one series. Each week's
    draw is a random sample of that week's lines, so each week has an interval of its
    own, under a binomial model and for the lines that were judged; a week whose every
    line was drawn is `whole`. Weeks differ in how many lines they had: the rate over
    the pilot weighs each week by its lines, covers only the weeks with a line judged
    (`weighted_covers` says how many lines of how many), and has no interval here."""
    if expected_weeks < 1:
        raise Problem("--weeks is at least 1")
    rows = [row for path in paths for row in read_sheet(path)]
    if len({row["series"] for row in rows}) > 1:
        raise Problem("the sheets are of more than one series: counts of two are never added")
    if len({(row["week"], row["row"]) for row in rows}) != len(rows):
        raise Problem("a row of one week is in more than one sheet")
    beyond = sorted({row["week"] for row in rows} - set(range(1, expected_weeks + 1)))
    if beyond:
        raise Problem(f"week {beyond[0]} is not one of weeks 1 to {expected_weeks}")
    whole_draws(rows)
    weeks = {}
    counts, causes = dict.fromkeys(CODES, 0), dict.fromkeys(CAUSES, 0)
    blank = 0
    for row in rows:
        week = weeks.setdefault(row["week"], {"week_lines": row["week_lines"],
                                              "drawn": row["week_drawn"], "judged": 0,
                                              "errors": 0})
        if not row["code"]:
            blank += 1
            continue
        counts[row["code"]] += 1
        if row["code"] in ERRORS:
            causes[row["cause"] or "unknown"] += 1
            week["errors"] += 1
        week["judged"] += row["code"] != "cannot_tell"
    by_week = [dict(week=number, **week, whole=week["drawn"] == week["week_lines"],
                    interval_95=interval(week["errors"], week["judged"]))
               for number, week in sorted(weeks.items())]
    weighed = [week for week in by_week if week["judged"]]
    lines = sum(week["week_lines"] for week in weighed)
    return {
        "series": rows[0]["series"] if rows else None,
        "judged": sum(week["judged"] for week in by_week),
        "errors": sum(week["errors"] for week in by_week),
        "weeks": by_week,
        "weighted_rate": round(sum(week["week_lines"] * week["errors"] / week["judged"]
                                   for week in weighed) / lines, 4) if lines else None,
        "weighted_covers": {"lines": lines,
                            "of_lines": sum(week["week_lines"] for week in by_week)},
        "weeks_with_nothing_judged": [week["week"] for week in by_week if not week["judged"]],
        # No row for a week: nothing was written in it, or its sheet was not given. The
        # host's `sample` said which, on standard error, when it drew.
        "weeks_without_rows": [week for week in range(1, expected_weeks + 1)
                               if week not in weeks],
        "cannot_tell": counts["cannot_tell"], "not_judged": blank,
        "codes": counts, "causes": causes,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("use", "census", "sample"):
        command = commands.add_parser(name)
        command.add_argument("--root", required=True)
        if name != "use":
            command.add_argument("--vault", action="append")
        if name != "census":
            command.add_argument("--start", required=True)
            command.add_argument("--session-day", action="append", default=[])
    commands.choices["use"].add_argument("--weeks", type=int, default=8)
    for name in ("use", "sample"):
        commands.choices[name].add_argument("--codes")
    commands.choices["census"].add_argument("--list", action="store_true")
    commands.choices["sample"].add_argument("--week", type=int, required=True)
    commands.choices["sample"].add_argument("--seed", required=True)
    commands.choices["sample"].add_argument("--n", type=int, default=15)
    commands.add_parser("strip").add_argument("sheet")
    commands.choices["strip"].add_argument("--series", required=True)
    commands.add_parser("rate").add_argument("sheets", nargs="+")
    commands.choices["rate"].add_argument("--weeks", type=int, default=4)
    args = parser.parse_args(argv)
    try:
        codes = read_codes(args.codes) if getattr(args, "codes", None) else None
        start = parse_day(args.start) if hasattr(args, "start") else None
        days = {parse_day(day) for day in getattr(args, "session_day", [])}
        if args.command == "use":
            if args.weeks < 1:
                raise Problem("--weeks is at least 1")
            result = use(args.root, start, args.weeks, codes, days)
        elif args.command == "census":
            result = census(args.root, args.vault, args.list)
        elif args.command == "sample":
            if args.week < 1 or args.n < 1:
                raise Problem("--week and --n are at least 1")
            rows, total = sample(args.root, start, args.week, args.seed, args.n,
                                 args.vault, days, codes)
            write_sheet(rows, TEAM_SHEET, sys.stdout)
            # Not how many were kept back for someone left out, nor whether any was.
            print(f"{len(rows)} of the {total} lines of week {args.week} that can be drawn",
                  file=sys.stderr)
            return 0
        elif args.command == "strip":
            write_sheet(strip(args.sheet, args.series), SHEET, sys.stdout)
            return 0
        else:
            result = rate(args.sheets, args.weeks)
    except Problem as problem:
        print(f"measure.py: {problem}", file=sys.stderr)
        return 2
    except OSError as error:        # a file that cannot be read: no count, not a smaller one
        print(f"measure.py: cannot read {error.filename}: {error.strerror}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
