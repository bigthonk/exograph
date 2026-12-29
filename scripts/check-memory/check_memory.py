#!/usr/bin/env python3
"""Check whether a stopped local root has lost records of who wrote its notes and from what.

Reads files and changes none. The findings are those of eval/integrity/check.py. This
command tells apart a root that is damaged and one that cannot be judged. It never prints
the text of a note, and the name of one only with --paths.

exit status:
  0  no loss found
  1  damaged: a record or a write that the files name is not there
  2  the command was not used as below, and nothing was checked
  3  unverifiable: a file could not be read, the root changed meanwhile, there is
     nothing to check, or the files cannot tell whether something was lost
"""

import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import textwrap

CHECKER = Path(__file__).resolve().parents[2] / "eval/integrity/check.py"
CLEAN, DAMAGED, UNVERIFIABLE = 0, 1, 3
NAMES = {CLEAN: "CLEAN", DAMAGED: "DAMAGED", UNVERIFIABLE: "UNVERIFIABLE"}
SHOWN = 10  # findings of one kind, and ids in one finding, before "and N more"

# Places whose path is a vault and names that every root has, so nothing is given away.
FIXED = ("kind", "vault", "record folder")
LINK = "a link, which Exograph does not follow"

# What the files alone never show (eval/integrity/README.md, "What can be detected"), each
# with what must also be gone for it to leave no trace.
WITHOUT_BASELINE = [
    "the last writes in a vault's order together with the notes they wrote, when no read "
    "record names them and no later write of their sessions is left. A write of any session "
    "that is left after them in that order leaves a gap, and the gap is reported",
    "a whole vault, when no read record elsewhere names its writes and no later write of its "
    "sessions is left. If a write that is left had read a note there and left it out, that "
    "write is reported with fewer read records than the notes it left out. That shows that "
    "something is gone, and not which vault",
    "an author record that no log entry or signed line names",
    "a deleted note, or a line deleted from one: its write record looks like that of a write "
    "that was interrupted",
    "a lost read record of a write whose lines were edited out of the note since",
    "the last writes in a vault's order, once new writes have used their numbers again, if "
    "no read record, signed line or later write of their sessions is left",
]
# The files are checked in the same way with an inventory, so only the comparison is blind.
WITH_BASELINE = [
    "by comparing with the inventory: anything that was already gone when the inventory was "
    "saved. The files themselves are still checked, so such a loss is reported if they show "
    "it. What they never show is listed when this is run without --previous",
]
# For the places that could not be checked, under "unchecked" in `next_steps`.
UNCHECKED = ("Run this as the account that runs Exograph. Where a link stands, put the file or "
             "folder itself, and move what is no vault out of vaults/. Then check again.")

TITLES = {
    "author_record": "Author records",
    "unfamiliar_record": "Author records in a form no server writes",
    "write_entry": "Write records",
    "unlogged_lines": "Signed lines without a write record",
    "unclear_stamp": "Lines whose author is unclear",
    "unfamiliar_log_lines": "Log lines in a form no server writes",
    "session_number": "Numbers missing from a session",
    "log_limit": "More log than Exograph reads",
    "read_line": "Read records",
    "read_line_twice": "Read records that contradict each other",
    "inventory_record": "Record and log files of the inventory",
    "inventory_change": "Record and log files that differ from the inventory",
    "inventory_file": "Other files that differ from the inventory",
}


class Unverifiable(Exception):
    """Why there is no verdict, in words that are safe to print, and the places."""

    def __init__(self, reason, places=()):
        super().__init__(reason)
        self.reason, self.places = reason, list(places)


def load_checker():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("exograph_integrity_check", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# What stands in the way of a check
# ---------------------------------------------------------------------------

def survey(check, root, read=False):
    """The state of everything under `vaults/`, to notice a change; the places that cannot
    be checked, each with the reason; and the links among the notes, by vault. The checker
    passes over a link and stops at the first file it cannot read, so this looks first. With
    `read`, every file is read to its end, since a disk can fail anywhere in it."""
    base = root / "vaults"
    state, blocked, links = {}, [], Counter()
    pending = [()]
    try:
        os.lstat(base)
    except FileNotFoundError:
        pending = []    # told apart from a folder that may not be looked into
    except OSError as error:
        return state, [((), "kind", os.strerror(error.errno or 0))], links
    while pending:
        folder = pending.pop()
        try:
            names = sorted(os.listdir(base.joinpath(*folder)))
        except OSError as error:
            what = expected(check, folder)[0] if folder else "kind"
            blocked.append((folder, what if what in FIXED or what == "month" else "folder",
                            os.strerror(error.errno or 0)))
            continue
        for name in names:
            parts = (*folder, name)
            path = base.joinpath(*parts)
            try:
                info = os.lstat(path)
            except OSError as error:
                blocked.append((parts, "entry", os.strerror(error.errno or 0)))
                continue
            state[parts] = (info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns,
                            info.st_ctime_ns)
            what, wanted = expected(check, parts)
            is_link = stat.S_ISLNK(info.st_mode)
            is_folder = stat.S_ISDIR(info.st_mode)
            if what == "kind":
                pending.append(parts)   # may be a link, which the server follows
            elif what == "stray":
                if is_link or is_folder:
                    blocked.append((parts, "folder in vaults/", "not the name of a vault"))
            elif wanted == "folder" and not is_folder and (is_link or what != "month"):
                # A plain file among the months of a log is not a log, and harmless.
                blocked.append((parts, what, LINK if is_link else "not a folder"))
            elif wanted == "file" and not stat.S_ISREG(info.st_mode):
                blocked.append((parts, what, LINK if is_link else "not a file"))
            elif is_folder:
                if name != ".git":
                    pending.append(parts)
            elif is_link:
                if what in ("note", "other"):
                    links[vault_of(check, parts)[0]] += 1
            elif read and what != "hidden" and stat.S_ISREG(info.st_mode):
                # The checker reads only notes, records and logs. An inventory and a backup
                # need every file, so one that cannot be read is told about here.
                try:
                    with open(path, "rb") as file:
                        while file.read(1 << 20):
                            pass
                except OSError as error:
                    blocked.append((parts, what, os.strerror(error.errno or 0)))
    return state, sorted(blocked), links


def vault_of(check, parts):
    """The vault that a place under `vaults/` is in, or None, and the place within it."""
    size = 1 if parts[0] == "org" else 2
    name = "/".join(parts[:size])
    return (name, parts[size:]) if check.VAULT.fullmatch(name) else (None, ())


def expected(check, parts):
    """What a place under `vaults/` is for, and whether it must be a folder or a file."""
    if len(parts) == 1 and parts[0] in ("team", "person", "agent"):
        return "kind", None
    vault, inside = vault_of(check, parts)
    if vault is None:
        return ("hidden" if parts[-1].startswith(".") else "stray"), None
    if not inside:
        return "vault", "folder"
    if inside[0] == ".exograph":
        if len(inside) == 1 or (len(inside) == 2 and inside[1] in ("authors", "writes")):
            return "record folder", "folder"
        if inside[1] == "authors" and len(inside) == 3 and inside[2].endswith(".md"):
            return "author record", "file"
        if inside[1] == "writes" and len(inside) == 3:
            return "month", "folder"
        if inside[1] == "writes" and len(inside) == 4 and inside[3].endswith(".jsonl"):
            return "log", "file"
        return "internal", None
    if any(part.startswith(".") for part in inside[:-1]):
        return "internal", None
    return ("note" if inside[-1].endswith(".md") and inside[0] != "sources" else "other"), None


# ---------------------------------------------------------------------------
# What may be printed
# ---------------------------------------------------------------------------

def quoted(text):
    """A name out of a file or a folder, safe for a terminal."""
    return json.dumps(text)


def known_file(check, name):
    """Whether a path is made only of a vault, an author id, a month and a session id."""
    return bool(re.fullmatch(
        rf"vaults/(?:{check.VAULT.pattern})/\.exograph/"
        r"(?:authors/[0-9a-f]{8}\.md|writes/[0-9]{4}-[0-9]{2}(?:/[0-9a-f]{12}\.jsonl)?)", name))


def shown_file(check, name, paths):
    """The vault and the path of a file, or None for the path if it is withheld. A note's
    path often says what the note is about."""
    parts = name.split("/")[1:] if name.startswith("vaults/") else []
    vault = vault_of(check, parts)[0] if parts else None
    return vault, name if paths or known_file(check, name) else None


def safe(check, item, paths):
    """A finding without note paths, unless `paths`, and without its instructions."""
    item = {key: value for key, value in item.items() if key != "recover"}
    if "file" in item:
        vault, file = shown_file(check, item["file"], paths)
        item.update(vault=item["vault"] or vault, file=file)
        if "author" in item and not check.AUTHOR.fullmatch(item["author"]):
            item["author"] = None   # the name of a file, which can be anything
    if "notes" in item:
        item["note_count"] = len(item["notes"])
    if not paths:
        item.pop("note", None)
        item.pop("notes", None)
    return item


def count(n, one, more=None):
    return f"{n} {one if n == 1 else more or one + 's'}"


def some(values):
    values = [str(value) for value in values]
    more = len(values) - SHOWN
    return ", ".join(values[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def describe(item):
    """One finding on one line."""
    kind = item["kind"]
    file = quoted(item["file"]) if item.get("file") else "a file, name withheld"
    if kind in ("author_record", "unfamiliar_record"):
        text = (f"{item['author'] or file}, named by {count(item['entries'], 'write')} and "
                f"{count(item['lines'], 'line')}")
    elif kind == "write_entry":
        orders = [f"{first}" if first == last else f"{first}-{last}"
                  for first, last in item["orders"]]
        text = f"at least {item['at_least']}" + "".join(
            f", {label} {some(values)}" for label, values in
            (("ids", item["writes"]), ("places in the vault's order", orders)) if values)
    elif kind == "read_line":
        text = (f"write {item['write']} left out {count(item['expected'], 'note')} that it "
                f"read, and read records name {item['named']}")
    elif kind == "read_line_twice":
        text = f"write {item['write']}, in the logs of {some(item['holders'])}"
    elif kind in ("unlogged_lines", "unclear_stamp"):
        text = f"{count(item['lines'], 'line')} in {count(item['note_count'], 'note')}"
    elif kind == "unfamiliar_log_lines":
        text = count(item["lines"], "line")
    elif kind == "session_number":
        text = f"session {item['session']}, {count(item['writes'], 'number')}"
    elif kind == "log_limit":
        text = item["over"]
    else:
        text = (f"{file}, {item['state']}" if item["state"] == "absent" else
                f"{file}, {item['state']}, {count(item['lines_before'], 'line')} before and "
                f"{item['lines_now']} now")
    if "note" in item:
        text += f", in {quoted(item['note'])}"
    if "notes" in item:
        text += f": {some(quoted(note) for note in item['notes'])}"
    return f"{item['vault']}: {text}" if item["vault"] else text


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------

def place(check, found, paths):
    """A place that could not be checked, as it may be printed."""
    parts, what, why = found
    vault, path = shown_file(check, "/".join(("vaults", *parts)), paths or what in FIXED)
    what = {"month": "log folder", "other": "file", "internal": "file"}.get(what, what)
    return dict(vault=vault, what=what, why=why, file=path)


def examine(check, root, previous, paths):
    """The report on `root`, with its exit status. Raises Unverifiable."""
    if not root.is_dir():
        raise Unverifiable("There is no folder at this path that can be read.")
    before = None
    if previous:
        try:
            before = check.read_inventory(previous)
        except (OSError, ValueError, RecursionError):
            raise Unverifiable("The inventory cannot be read, or is not one that "
                               "eval/integrity/check.py --save wrote.") from None
    state, blocked, links = survey(check, root, read=True)
    if blocked:
        raise Unverifiable(
            "Part of the root cannot be read, or is not what Exograph keeps there. The rest "
            "was not judged: a record that cannot be read would look like a lost one.",
            [place(check, found, paths) for found in blocked])
    if not check.vaults(root) and before is None:
        raise Unverifiable("The folder holds no vault. Give the folder that has exograph.toml "
                           "and vaults/ in it.")
    found = check.check(root)
    missing, unexplained = found["missing"], found["unexplained"]
    if before is not None:
        try:
            gone, differs = check.compare(root, before)
        except ValueError:
            raise Unverifiable("The inventory contradicts itself.") from None
        missing, unexplained = missing + gone, unexplained + differs
    if survey(check, root) != (state, [], links):
        raise Unverifiable("The root changed while it was checked. Stop every server, sync and "
                           "editor, then check again.")

    vaults = {name: dict(counts, links_not_followed=links[name])
              for name, counts in found["vaults"].items()}
    anything = any(counts[key] for counts in vaults.values()
                   for key in ("lines", "author_records", "write_entries", "read_lines"))
    if missing:
        status, reason = DAMAGED, "Records that the logs or the inventory name are not there."
    elif unexplained:
        status, reason = UNVERIFIABLE, ("Records may have been lost. The files alone cannot "
                                        "tell a loss from something harmless.")
    elif not anything and before is None:
        status, reason = UNVERIFIABLE, (
            "There is nothing to check: no line, author record or log. That is right for a new "
            "root, and not for one that held notes.")
    elif before is None:
        status, reason = CLEAN, "No loss found. Some losses leave no trace, as listed below."
    else:
        status, reason = CLEAN, "No loss found, and every file of the inventory is there."
    kinds = dict.fromkeys(item["kind"] for item in missing + unexplained)
    return dict(
        verdict=NAMES[status], exit_status=status, reason=reason, compared=before is not None,
        missing=[safe(check, item, paths) for item in missing],
        unexplained=[safe(check, item, paths) for item in unexplained], unchecked=[],
        next_steps={kind: check.RECOVER[kind] for kind in kinds}, vaults=vaults,
        cannot_detect=WITHOUT_BASELINE if before is None else WITH_BASELINE)


def no_verdict(reason, places=()):
    return dict(verdict=NAMES[UNVERIFIABLE], exit_status=UNVERIFIABLE, reason=reason,
                compared=False, missing=[], unexplained=[], unchecked=list(places),
                next_steps={"unchecked": UNCHECKED} if places else {}, vaults={},
                cannot_detect=[])


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def listed(lines):
    """Lines to print, equal ones once, no more than `SHOWN`."""
    lines = [text if n == 1 else f"{text} (x{n})" for text, n in Counter(lines).items()]
    more = len(lines) - SHOWN
    return [f"  {line}" for line in lines[:SHOWN]] + (
        [f"  and {more} more, all listed by --json"] if more > 0 else [])


def wrapped(text, first="  "):
    return textwrap.fill(text, 92, initial_indent=first, subsequent_indent=" " * 4,
                         break_long_words=False, break_on_hyphens=False)


def written(report, paths):
    out = [f"{report['verdict']}  {report['reason']}"]
    if report["unchecked"]:
        out += ["", "NOT CHECKED"] + listed(
            (f"{item['vault']}: " if item["vault"] else "")
            + (quoted(item["file"]) if item["file"] else f"{item['what']}, name withheld")
            + f": {item['why']}" for item in report["unchecked"])
        out += [wrapped(f"Next: {report['next_steps']['unchecked']}")]
    for level, heading in (("missing", "MISSING"), ("unexplained", "CANNOT TELL")):
        for kind in dict.fromkeys(item["kind"] for item in report[level]):
            out += ["", f"{heading}  {TITLES[kind]}"]
            out += listed(describe(item) for item in report[level] if item["kind"] == kind)
            out += [wrapped(f"Next: {report['next_steps'][kind]}")]
    if not paths and any(item.get("note_count") or item["kind"] == "read_line"
                         or ("file" in item and not item["file"])
                         for item in report["missing"] + report["unexplained"]):
        out += ["", "Names of notes are withheld. Add --paths to print them."]
    if report["vaults"]:
        out += ["", "CHECKED"]
    for name, counts in report["vaults"].items():
        old = counts["never_recorded"]
        out += [f"  {name}: " + ", ".join((
            count(counts["lines"], "line"), count(counts["author_records"], "author record"),
            count(counts["write_entries"], "write record"),
            count(counts["read_lines"], "read record")))]
        early = [f"{n} {key.replace('_', ' ')}" for key, n in old.items() if n]
        if early:
            out += [f"    never recorded, so not a loss: {', '.join(early)}"]
        skipped = [text for n, text in (
            (counts["oversize_notes"], count(counts["oversize_notes"], "note") + " over 8 MiB"),
            (counts["links_not_followed"], count(counts["links_not_followed"], "link"))) if n]
        if skipped:
            out += [f"    not looked at, nor indexed by Exograph: {', '.join(skipped)}"]
    if report["cannot_detect"]:
        out += ["", "NOT DETECTABLE" + ("" if report["compared"] else " without an earlier "
                                        "inventory (--previous) or a backup")]
        out += [wrapped(text, "  - ") for text in report["cannot_detect"]]
    return "\n".join(out) + "\n"


def given(text):
    """A path. An empty one is a variable that is not set, and not the current folder."""
    if not text:
        raise argparse.ArgumentTypeError("the path is empty")
    return Path(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=given, help="the folder that holds exograph.toml and vaults/")
    parser.add_argument("--previous", type=given, metavar="FILE",
                        help="compare with an inventory that eval/integrity/check.py --save wrote")
    parser.add_argument("--paths", action="store_true",
                        help="print the paths of notes, which can be private")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    def shown(report):
        return json.dumps(report, indent=1) + "\n" if args.json else written(report, args.paths)

    # Python ends with status 1 after an error, and 1 says that the root is damaged. So any
    # error ends here. Its text can hold a path, so only its kind is told.
    try:
        report = examine(load_checker(), args.root, args.previous, args.paths)
        text = shown(report)
    except Unverifiable as stop:
        report = no_verdict(stop.reason, stop.places)
        text = shown(report)
    except Exception as error:
        report = no_verdict(f"The check did not finish ({type(error).__name__}).")
        text = shown(report)
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except (OSError, AttributeError):
        # Nobody reads the output, or there is none. The status still holds, and Python
        # must not try to write again as it ends.
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    return report["exit_status"]


if __name__ == "__main__":
    sys.exit(main())
