#!/usr/bin/env python3
"""Counts for the team pilot, read from the vaults of a root. MEASURES.md says what each
count means and how it is reported.

    measure.py use    --root <dir> --start <YYYY-MM-DD> [--weeks 8] [--codes <csv>]
                      [--session-day <YYYY-MM-DD>]...
    measure.py census --root <dir> [--vault <id>]... [--list]
    measure.py sample --root <dir> --start <YYYY-MM-DD> --week <n> --seed <text>
                      [--n 15] [--vault <id>]... [--session-day <YYYY-MM-DD>]...
    measure.py strip  <filled sample sheet>
    measure.py rate   <sheet>...

Python standard library only. It reads files and changes none. Run it on the host, on
a root whose server is stopped, or on a copy. `use`, `census`, `strip` and `rate` print
no note text and no note path; `sample` prints both, for the team's eyes only.

What is read is the truth a root keeps on disk (docs/CONTRACT.md 4.2, 5.1, 5.2, 7.5):
the author records and the write log of each vault, and the notes themselves. No index
and no server is needed.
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
import sys

SHARED_KINDS = ("org", "team")
STAMP = re.compile(r"\(by:([a-z0-9][A-Za-z0-9-]*)(?:@([0-9a-f]{8}))? "
                   r"\d{4}(?:-\d{2}(?:-\d{2})?)?\)")
OBSERVATION = re.compile(r"^\s*- \[([^\]]+)\] ")
PROVENANCE = re.compile(r"(?<!\S)#(stated|inferred|hunch)\b")
CHECKBOXES = {" ", "x", "-"}
ERRORS = ("wrong_actor", "wrong_for", "wrong_owner", "wrong_kind", "wrong_source")
CODES = ("ok",) + ERRORS + ("cannot_tell",)
CAUSES = ("shared_token", "client_setup", "hand_edit", "assistant", "exograph", "unknown")
JUDGES = ("self", "other")
TEAM_SHEET = ["series", "week", "row", "vault", "note", "line_id", "write_id", "written",
              "actor", "chain", "owners", "identity_trust", "kind", "provenance", "text",
              "judged_by", "code", "cause", "notes"]
SHEET = ["series", "week", "row", "vault_kind", "actor_kind", "chain_length",
         "identity_trust", "provenance", "judged_by", "code", "cause", "notes"]


class Problem(Exception):
    """Something the person running the script has to put right."""


# ---- reading a root ----

def vault_ids(root):
    """The vaults a root holds, by id (contract 7.2), in order."""
    base = os.path.join(root, "vaults")
    if not os.path.isdir(base):
        raise Problem(f"{root} has no vaults/ directory: is it a schema-2 root?")
    found = []
    if os.path.isdir(os.path.join(base, "org")):
        found.append("org")
    for kind in ("team", "person", "agent"):
        parent = os.path.join(base, kind)
        if os.path.isdir(parent):
            found += [f"{kind}/{name}" for name in sorted(os.listdir(parent))
                      if os.path.isdir(os.path.join(parent, name))]
    return found


def is_shared(vault):
    return vault.split("/")[0] in SHARED_KINDS


def read_authors(vault_dir):
    """Author records by id: the frontmatter of `.exograph/authors/<id>.md`."""
    authors = {}
    folder = os.path.join(vault_dir, ".exograph", "authors")
    if not os.path.isdir(folder):
        return authors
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
        if fields.get("type") != "author" or fields.get("id") != name[:-3]:
            continue
        if "chain" in fields:
            chain = [part.strip() for part in fields["chain"].split(">")]
        elif "agent" in fields:           # a version 1 record: a chain of one
            chain = ["agent:" + fields["agent"]]
        else:
            continue
        authors[fields["id"]] = {
            "chain": chain, "actor": fields.get("actor", chain[-1]),
            "owners": fields.get("owners", ""), "kind": fields.get("kind", "unknown"),
            "identity_trust": fields.get("identity_trust", "local"),
        }
    return authors


def note_lines(vault_dir, note):
    """The lines of a note as the file holds them, or None when there is no such file."""
    path = os.path.join(vault_dir, *note.split("/"))
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8", errors="replace") as file:
        return file.read().split("\n")


class Vault:
    """One vault: its author records, and the write log read as contract 5.2 says."""

    def __init__(self, root, ident):
        self.id = ident
        self.dir = os.path.join(root, "vaults", *ident.split("/"))
        self.authors = read_authors(self.dir)
        self.damaged = 0
        self.reads = []        # read lines: the notes of this vault a write elsewhere was served
        entries = []
        log = os.path.join(self.dir, ".exograph", "writes")
        for folder, _, files in sorted(os.walk(log)):
            for name in sorted(files):
                if name.endswith(".jsonl"):
                    self._read_log(os.path.join(folder, name), entries)
        # Entries follow one another in `order`; those without it come first, by time.
        entries.sort(key=lambda e: (e.get("order") is not None, e.get("order") or 0,
                                    e["time"], e["id"]))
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
                elif (isinstance(entry, dict) and isinstance(entry.get("write"), str)
                      and isinstance(entry.get("notes"), list)):
                    self.reads.append(entry)
                else:
                    self.damaged += 1

    def _landed(self, entries):
        """The entries whose lines the note holds. An entry repeated with the same note,
        checksums and lines never landed the first time: the later one has the credit."""
        notes, last = {}, {}
        for place, entry in enumerate(entries):
            last[(entry["note"], entry.get("before"), entry.get("after"),
                  tuple(entry["lines"]))] = place
        landed = []
        for place, entry in enumerate(entries):
            key = (entry["note"], entry.get("before"), entry.get("after"), tuple(entry["lines"]))
            if entry["note"] not in notes:
                held = note_lines(self.dir, entry["note"])
                notes[entry["note"]] = set(held) if held is not None else None
            held = notes[entry["note"]]
            if last[key] != place or held is None or not all(l in held for l in entry["lines"]):
                self.abandoned += 1
                continue
            landed.append(entry)
        return landed

    def first_identity(self, entry):
        author = self.authors.get(entry["author"])
        return author["chain"][0] if author else None


def is_write(entry):
    """Whether a line of the log is a write entry with every field this script reads, of
    the type contract 5.2 gives it. Anything else that is no read line counts as damaged."""
    def text(value):
        return isinstance(value, str)

    def whole(value):
        return isinstance(value, int) and not isinstance(value, bool)

    return (isinstance(entry, dict) and text(entry.get("id")) and text(entry.get("note"))
            and text(entry.get("author")) and parse_time(entry.get("time")) is not None
            and isinstance(entry.get("lines"), list) and all(map(text, entry["lines"]))
            and (entry.get("order") is None or whole(entry["order"]))
            and all(entry.get(key) is None or text(entry[key]) for key in ("before", "after")))


def parse_time(text):
    """A log time (RFC 3339, UTC) as a datetime, or None."""
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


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
    """`identity,code` rows: the pilot's code for each person and agent (`person:mina,M01`)."""
    codes = {}
    with open(path, encoding="utf-8", newline="") as file:
        for row in csv.reader(file):
            if len(row) != 2 or ":" not in row[0] or not row[1].strip():
                raise Problem(f"{path}: every row is `identity,code`, such as person:mina,M01")
            if row[0].strip() in codes or row[1].strip() in codes.values():
                raise Problem(f"{path}: {row[0].strip()} or {row[1].strip()} is there twice")
            codes[row[0].strip()] = row[1].strip()
    return codes


def coded(identity, codes):
    if codes is None:
        return identity
    if identity not in codes:
        raise Problem(f"the codes file has no row for {identity}")
    return codes[identity]


# ---- repeat use ----

def served_notes(entry, vault, reads_by_write):
    """Every note the write's session had been served: those its own entry names, and
    those named by read lines in the logs of other vaults (contract 5.2 and 7.5)."""
    served = entry.get("served") or entry.get("read_set")
    named = served.get("notes") if isinstance(served, dict) else None
    notes = []
    for note in named if isinstance(named, list) else []:
        if isinstance(note, dict):
            notes.append((note.get("vault", vault.id), note.get("path"), note.get("checksum")))
    for read_vault, read in reads_by_write.get(entry["id"], []):
        for note in read["notes"]:
            if isinstance(note, dict):
                notes.append((read_vault, note.get("path"), note.get("checksum")))
    return [note for note in notes if all(isinstance(part, str) for part in note)]


def colleagues_read(entry, vault, vaults, reads_by_write):
    """The other identities whose lines were in a shared note this write's session was
    served. The note is taken as it was when served: the checksum served is the `after`
    of one landed write to it, and the lines counted are those written up to then,
    whatever day they were written on."""
    me = vault.first_identity(entry)
    others = set()
    for note_vault, path, checksum in served_notes(entry, vault, reads_by_write):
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
    reads_by_write = {}
    for vault in vaults.values():
        for read in vault.reads:
            reads_by_write.setdefault(read["write"], []).append((vault.id, read))
    rows, pairs = {}, {}
    skipped = {"abandoned": 0, "damaged": 0, "unknown_author": 0, "outside": 0,
               "session_day": 0}
    for vault in vaults.values():
        skipped["abandoned"] += vault.abandoned
        skipped["damaged"] += vault.damaged
        for entry in vault.landed:
            who, week = vault.first_identity(entry), week_of(entry, start, weeks)
            if who is None:
                skipped["unknown_author"] += 1
            elif week is None:
                skipped["outside"] += 1
            elif parse_time(entry["time"]).date() in session_days:
                skipped["session_day"] += 1
            else:
                row = rows.setdefault((who, week), {"days": set(), "writes": 0,
                                                    "shared_writes": 0, "colleague_reads": 0})
                row["days"].add(parse_time(entry["time"]).date())
                row["writes"] += 1
                row["shared_writes"] += is_shared(vault.id)
                others = colleagues_read(entry, vault, vaults, reads_by_write)
                row["colleague_reads"] += bool(others)
                for other in others:
                    pairs[(who, other)] = pairs.get((who, other), 0) + 1
    people = sorted({who for who, _ in rows} | set(codes or ()))
    out = []
    for who in people:
        for week in range(1, weeks + 1):
            row = rows.get((who, week))
            if row is None and codes is None:
                continue
            row = row or {"days": (), "writes": 0, "shared_writes": 0, "colleague_reads": 0}
            out.append({"who": coded(who, codes), "week": week, "write_days": len(row["days"]),
                        "writes": row["writes"], "shared_writes": row["shared_writes"],
                        "colleague_reads": row["colleague_reads"]})
    return {
        "start": start.isoformat(), "weeks": weeks,
        "session_days": sorted(day.isoformat() for day in session_days),
        "rows": sorted(out, key=lambda r: (r["who"], r["week"])),
        "pairs": sorted(({"reader": coded(reader, codes), "author": coded(author, codes),
                          "writes": count} for (reader, author), count in pairs.items()),
                        key=lambda p: (p["reader"], p["author"])),
        "skipped": skipped,
    }


# ---- what the files alone show about attribution ----

def line_id(line):
    """Contract 4.4: the line without its leading whitespace, `- ` and trailing whitespace."""
    return hashlib.sha256(line.strip()[2:].strip().encode()).hexdigest()[:12]


def observations(vault_dir):
    """Every observation line of the vault's derived notes: (note, line)."""
    found = []
    for folder, folders, files in os.walk(vault_dir):
        relative = os.path.relpath(folder, vault_dir)
        folders[:] = sorted(name for name in folders if not name.startswith(".")
                            and not (relative == "." and name == "sources"))
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            note = name if relative == "." else "/".join(relative.split(os.sep) + [name])
            lines = note_lines(vault_dir, note) or []
            body, fence = 0, None
            if lines and lines[0].strip() == "---":
                body = next((i + 1 for i, line in enumerate(lines[1:], 1)
                             if line.strip() == "---"), 0)
            for line in lines[body:]:
                mark = re.match(r"^\s*(`{3,}|~{3,})", line)
                if mark and fence is None:
                    fence = mark.group(1)[0]
                elif mark and mark.group(1)[0] == fence:
                    fence = None
                elif fence is None:
                    match = OBSERVATION.match(line)
                    if match and match.group(1) not in CHECKBOXES:
                        found.append((note, line))
    return found


DEFECTS = ("unstamped", "no_author_id", "unknown_author", "stamp_mismatch", "unlogged",
           "local_identity", "no_provenance")


def defects_of(vault, note, line, logged):
    """What the files show to be wrong with the line's attribution, by name."""
    found = []
    stamps = STAMP.findall(line)
    if not stamps:
        found.append("unstamped")
    else:
        name, ident = stamps[-1]
        author = vault.authors.get(ident)
        if not ident:
            found.append("no_author_id")
        elif author is None:
            found.append("unknown_author")
        else:
            if author["actor"].split(":", 1)[-1] != name:
                found.append("stamp_mismatch")
            if author["identity_trust"] != "credential":
                found.append("local_identity")
    if (note, line) not in logged:
        found.append("unlogged")
    if not PROVENANCE.search(line):
        found.append("no_provenance")
    return found


def chosen(root, wanted):
    """The vaults to look at: those named, which the root must hold, else the shared ones."""
    held = vault_ids(root)
    for ident in wanted or ():
        if ident not in held:
            raise Problem(f"{root} has no vault {ident}")
    return [ident for ident in held if (ident in wanted if wanted else is_shared(ident))]


def census(root, wanted=None, listed=False):
    """Every observation line of the shared vaults, and what its stamp, author record and
    write log show to be missing or inconsistent. It cannot show a record that is wrong
    but well formed: that is what the sample is for."""
    counts = dict.fromkeys(("lines", "clean") + DEFECTS, 0)
    places = []
    for ident in chosen(root, wanted):
        vault = Vault(root, ident)
        logged = {(e["note"], text) for e in vault.landed for text in e["lines"]}
        for note, line in observations(vault.dir):
            found = defects_of(vault, note, line, logged)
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

def sample(root, start, week, seed, count, wanted=None, session_days=()):
    """`count` lines written to the shared vaults in pilot week `week`, on days with no
    supervised session, drawn at random from every such line with the given seed, as
    rows of the team's sheet."""
    universe = []
    for ident in chosen(root, wanted):
        vault = Vault(root, ident)
        for entry in vault.landed:
            if (week_of(entry, start, week) != week
                    or parse_time(entry["time"]).date() in session_days):
                continue
            author = vault.authors.get(entry["author"])
            for line in entry["lines"]:
                if OBSERVATION.match(line):
                    universe.append((ident, entry, author, line))
    universe.sort(key=lambda item: (item[0], item[1]["id"], item[3]))
    drawn = random.Random(f"{seed}/{week}").sample(universe, min(count, len(universe)))
    rows = []
    for number, (ident, entry, author, line) in enumerate(drawn, 1):
        author = author or {"chain": [], "actor": "", "owners": "", "kind": "unknown",
                            "identity_trust": ""}
        tag = PROVENANCE.findall(line)
        rows.append({
            "series": seed, "week": week, "row": number, "vault": ident,
            "note": entry["note"], "line_id": line_id(line), "write_id": entry["id"],
            "written": entry["time"][:10], "actor": author["actor"],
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
    """The rows of a sample sheet, the team's or the stripped one, with the three columns
    the team fills in checked against the words MEASURES.md allows."""
    with open(path, encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
    for column in ("row", "judged_by", "code", "cause"):
        if column not in (reader.fieldnames or ()):
            raise Problem(f"{path} is not a sample sheet: it has no column {column}")
    for row in rows:
        judge, code, cause = ((row[column] or "").strip()
                              for column in ("judged_by", "code", "cause"))
        where = f"{path}, row {row['row']}"
        if code and code not in CODES:
            raise Problem(f"{where}: {code!r} is not one of {', '.join(CODES)}")
        if cause and cause not in CAUSES:
            raise Problem(f"{where}: {cause!r} is not one of {', '.join(CAUSES)}")
        if cause and code not in ERRORS:
            raise Problem(f"{where}: a cause belongs only to an error")
        if judge and judge not in JUDGES:
            raise Problem(f"{where}: judged_by is {' or '.join(JUDGES)}, never a name")
        row["judged_by"], row["code"], row["cause"] = judge, code, cause
    return rows


def strip(path):
    """The supervisor's sheet from the team's filled one: the codes, and of each line only
    what kind of vault and author it had. No name, path, id or text."""
    rows = []
    for row in read_sheet(path):
        missing = [column for column in TEAM_SHEET if row.get(column) is None]
        if missing:
            raise Problem(f"{path} is not a team sheet: it has no column {missing[0]}")
        chain = [part for part in row["chain"].split(" > ") if part]
        human = row["kind"] == "human"
        rows.append({
            "series": row["series"], "week": row["week"], "row": row["row"],
            "vault_kind": row["vault"].split("/")[0],
            "actor_kind": "person" if human else "agent" if row["actor"] else "",
            "chain_length": len(chain), "identity_trust": row["identity_trust"],
            "provenance": row["provenance"], "judged_by": row["judged_by"],
            "code": row["code"], "cause": row["cause"], "notes": "",
        })
    return rows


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


def rate(paths):
    counts, causes = dict.fromkeys(CODES, 0), dict.fromkeys(CAUSES, 0)
    blank = 0
    for path in paths:
        for row in read_sheet(path):
            if not row["code"]:
                blank += 1
                continue
            counts[row["code"]] += 1
            if row["code"] in ERRORS:
                causes[row["cause"] or "unknown"] += 1
    errors = sum(counts[code] for code in ERRORS)
    judged = errors + counts["ok"]
    return {"judged": judged, "errors": errors, "interval_95": interval(errors, judged),
            "cannot_tell": counts["cannot_tell"], "not_judged": blank,
            "codes": counts, "causes": causes}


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
    commands.choices["use"].add_argument("--codes")
    commands.choices["census"].add_argument("--list", action="store_true")
    commands.choices["sample"].add_argument("--week", type=int, required=True)
    commands.choices["sample"].add_argument("--seed", required=True)
    commands.choices["sample"].add_argument("--n", type=int, default=15)
    commands.add_parser("strip").add_argument("sheet")
    commands.add_parser("rate").add_argument("sheets", nargs="+")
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
                                 args.vault, days)
            write_sheet(rows, TEAM_SHEET, sys.stdout)
            print(f"{len(rows)} of the {total} lines written in week {args.week}, session "
                  "days left out", file=sys.stderr)
            return 0
        elif args.command == "strip":
            write_sheet(strip(args.sheet), SHEET, sys.stdout)
            return 0
        else:
            result = rate(args.sheets)
    except Problem as problem:
        print(f"measure.py: {problem}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
