#!/usr/bin/env python3
"""Take a snapshot of one Exograph root as one reader, for compare.py.

It asks the root through `exograph call`, as the caller you name, and writes digests and
locations to one new file. No note text goes into the file. It writes nothing in the root,
fetches nothing and starts no server. Python 3.9 or later, standard library only.
"""

import argparse
import concurrent.futures
import glob
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The checkout may lie inside the root that is read, and Python would keep the bytecode of
# what is imported from it there.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(HERE, "..", "..", "eval"))
import mcp  # noqa: E402  the contract's answer checker, eval/mcp.py

FORMAT = "exograph-root-snapshot/1"
JOBS = min(8, os.cpu_count() or 1)  # calls at once
# Pointer types of contract 4.4, and what the line pointed at then is.
POINTERS = {"supersedes": "replaced_by", "contradicts": "disputed_by", "endorses": "endorsed_by"}
REVIEWS = ("supersedes", "contradiction", "endorsed")  # categories that must point at a line
# Unicode White_Space, which the server trims. Python's own strip() takes more.
SPACE = ("\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
         "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")

DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"
EFFECTIVE = re.compile(r"@effective(?::%s|\[%s,(?:%s)?\))" % (DATE, DATE, DATE))
SAID = re.compile(r"\((%s)\)$" % DATE)
# What contract 4.2 puts on a line beside its words. A token these miss stays among the words.
MARKS = [
    EFFECTIVE,
    re.compile(r"(?<!\S)#(?:stated|inferred|hunch)(?!\S)"),
    re.compile(r"\(by:[A-Za-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? %s\)" % DATE),
    re.compile(r"src:\[\[[^\]]*\]\](?: (?:@m[0-9]+|@%s|p\.[0-9]+)(?!\S))?" % DATE),
    re.compile(r"\(unsourced - owner fiat, [^()]*\)"),
]


class Stop(Exception):
    """No snapshot can be made. Nothing was written."""


def sha256(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def strip_marker(raw):
    """The bytes a line id is made of (contract 4.4)."""
    line = raw.strip(SPACE)
    return line[2:].lstrip(SPACE) if line[:1] == "-" else line


def words_of(line):
    """The text of an observation without its category and without the marks beside it."""
    text = line[line.index("]") + 1:].strip(SPACE)
    said = SAID.search(text)
    if said:
        text = text[:said.start()]
    for mark in MARKS:
        text = mark.sub(" ", text)
    return " ".join(text.split()), said.group(1) if said else None


def holds_cut(value):
    if isinstance(value, dict):
        return value.get("cut") is True or any(holds_cut(v) for v in value.values())
    return isinstance(value, list) and any(holds_cut(v) for v in value)


class Root:
    """One root as one caller. Every call is a process of its own that only reads."""

    def __init__(self, binary, root, who):
        self.command = [binary, "call", "--root", root, *who]

    def ask(self, tool, args):
        try:
            done = subprocess.run(
                [*self.command, tool, json.dumps(args)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as error:
            raise Stop("cannot run exograph: %s" % error)
        try:
            body = json.loads(done.stdout)
        except ValueError:
            raise Stop("exograph gave no answer: %s"
                       % done.stderr.decode("utf-8", "replace").strip())
        problems = mcp.check(tool, args, done.returncode == 0, body)
        if problems:
            raise Stop("an answer of %s is not as the contract says: %s" % (tool, problems[0]))
        if done.returncode:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        return body

    def whole(self, tool, args):
        body = self.ask(tool, args)
        if holds_cut(body) or body.get("partial"):
            raise Stop("an answer of %s was cut short" % tool)
        return body

    def pages(self, tool, args, key):
        args = dict(args, limit=200)
        while True:
            body = self.whole(tool, args)
            yield from body[key]
            if not body["more"]:
                return
            args["cursor"] = body["cursor"]

    def notes(self, vault):
        """The paths of the vault's notes, sources left out."""
        found = self.pages("search", {
            "query": "^", "mode": "regex", "scope": ["notes"], "vault": [vault],
            "group_by": "path"}, "groups")
        paths = [group["key"][len(vault) + 1:] for group in found]
        return sorted(p for p in paths if not p.startswith("sources/"))

    def lines(self, vault, note):
        """The note's checksum, and (line, digest, text, what the server says) per observation."""
        found, checksum, span, size = [], None, None, 400
        while True:
            args = {"vault": vault, "note": note, "max_lines": size, "verbosity": "detailed"}
            if span:
                args["lines"] = span
            body = self.ask("read", args)
            if holds_cut(body):
                if size == 1:
                    raise Stop("%s in %s holds a line too long to be served whole" % (note, vault))
                size = max(1, size // 8)
                continue
            loc = body["loc"]
            if ((loc["vault"], loc["note"]) != (vault, note)
                    or checksum not in (None, loc["checksum"])):
                raise Stop("the root changed while it was read. Run this again")
            checksum = loc["checksum"]
            text, first = body["text"].split("\n"), loc.get("lines", [1])[0]
            for said in body["lines"]:
                number = said["loc"]["lines"][0]
                line = strip_marker(text[number - first])
                digest = sha256(line)
                if digest[7:19] != said["loc"]["line_id"]:
                    raise Stop("line %d of %s in %s does not match its id" % (number, note, vault))
                found.append((number, digest, line, said))
            if not body["truncated"]:
                return checksum, found
            span = body["next"]


def is_under(path, under):
    return not under or any(path == u or path.startswith(u.rstrip("/") + "/") for u in under)


def read_vault(root, vault, under):
    """The notes to keep, with what later lines of the vault say about each of their lines.
    A later line in a note that is not kept is counted and not named."""
    paths = root.notes(vault)
    with concurrent.futures.ThreadPoolExecutor(JOBS) as pool:
        read = list(pool.map(lambda path: root.lines(vault, path), paths))
        linked = list(pool.map(lambda path: list(root.pages("links", {
            "vault": vault, "note": path, "direction": "out", "kind": ["relation"]}, "edges")),
            paths))

    notes, at, lost = {}, {}, []
    for path, (checksum, found) in zip(paths, read):
        lines = []
        for number, digest, text, said in found:
            words, date = words_of(text)
            line = {
                "line": number, "digest": digest,
                "words": sha256(said["category"] + "\n" + words),
                "category": said["category"], "provenance": said["provenance"],
                "effective": EFFECTIVE.findall(text)[-1:], "said": date,
                "write": said.get("write_id"), "documents": [],
                "code": sorted({a["anchor"] for a in said["anchors"]}),
                "unopened": sum(not s["resolved"] for s in said["sources"]),
                **{name: [] for name in POINTERS.values()},
                "hidden": {name: 0 for name in POINTERS.values()},
                "lost": sum(not p["resolved"] for p in said["pointers"]) + (
                    said["category"] in REVIEWS and not said["pointers"]),
            }
            for pointer in said["pointers"]:
                if not pointer["resolved"]:
                    lost.append((POINTERS[pointer["type"]], pointer["line_id"]))
            lines.append(line)
            at.setdefault((path, digest[7:19]), []).append(line)
        notes[path] = {"note": path, "checksum": checksum, "lines": lines}

    for path, edges in zip(paths, linked):
        note = notes[path]
        by_number = {line["line"]: line for line in note["lines"]}
        for edge in edges:
            here, there = edge["from"], edge["to"]
            if here["checksum"] != note["checksum"]:
                raise Stop("the root changed while it was read. Run this again")
            line = by_number.get((here.get("lines") or [0])[0])
            if line is None:
                continue  # a relation line, not an observation
            if edge["name"] == "src":
                document = {k: there[k] for k in ("vault", "note", "checksum")}
                if document not in line["documents"]:
                    line["documents"].append(document)
            elif edge["name"] in POINTERS and "line_id" in there:
                by = {"note": path, "line": line["line"]}
                for target in at.get((there["note"], there["line_id"]), []):
                    if not is_under(path, under):
                        target["hidden"][POINTERS[edge["name"]]] += 1
                    elif by not in target[POINTERS[edge["name"]]]:
                        target[POINTERS[edge["name"]]].append(by)
    # A pointer that resolves to nothing may still mean the line whose id it gives.
    for name, line_id in lost:
        for (_, held), lines in at.items():
            for line in lines if held == line_id else ():
                line["hidden"][name] += 1

    kept = [note for note in notes.values() if is_under(note["note"], under)]
    for note in kept:
        for line in note["lines"]:
            line["documents"].sort(key=lambda d: (d["vault"], d["note"]))
            for name in POINTERS.values():
                line[name].sort(key=lambda b: (b["note"], b["line"]))
    return kept


def out_folder(out, root):
    """The folder to write to, held open, once it is known to be outside the root. Folders are
    told apart by the file system, since names can differ in case or lead through links."""
    inside = folders_of(root)
    above = os.path.realpath(os.path.dirname(os.path.abspath(out)))
    try:
        folder = os.open(above, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise Stop("cannot write to %s: %s" % (ascii(above), error.strerror))
    found = os.fstat(folder)
    here = (found.st_dev, found.st_ino)
    while here not in inside:
        if os.path.dirname(above) == above:
            return folder
        above = os.path.dirname(above)
        here = identity(above)
    os.close(folder)
    raise Stop("--out is inside the root. A snapshot changes nothing there")


def folders_of(root):
    """The identity of every folder of the root, wherever else the file system shows it. The
    parts of a root may be links to folders elsewhere."""
    parts = [path for part in ("*", "vaults/*", "vaults/*/*")
             for path in glob.glob(os.path.join(glob.escape(root), part)) if os.path.islink(path)]
    return {identity(folder) for part in [root, *parts] for folder, _, _ in os.walk(part)}


def identity(path):
    found = os.stat(path)
    return found.st_dev, found.st_ino


def take(root, name, vaults, under):
    status = root.whole("status", {})
    server, skipped = status["server"], status["vault"]["skipped"]
    if server.get("config_error"):
        raise Stop("exograph.toml is not in force: %s" % server["config_error"])
    taken = []
    for vault in vaults:
        is_open = vault in server["vaults"]
        taken.append({"vault": vault, "open": is_open,
                      "notes": read_vault(root, vault, under) if is_open else []})
    return {
        "format": FORMAT, "root": name, "reader": server["chain"], "under": under,
        "skipped": skipped["oversize"] + skipped["unreadable"], "vaults": taken,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True, help="person:<name> or agent:<name>")
    parser.add_argument("--for", dest="owners", action="append", default=[],
                        help="as for exograph call, in chain order")
    parser.add_argument("--name", required=True,
                        help="what to call this root in the comparison; Exograph gives roots no id")
    parser.add_argument("--vault", action="append", required=True,
                        help="a vault to read; repeat it")
    parser.add_argument("--under", action="append", default=[],
                        help="keep only this folder or note of each vault; repeat it")
    parser.add_argument("--out", required=True, help="the file to write; it must not exist")
    args = parser.parse_args(argv)
    who = ["--as", args.actor] + [x for owner in args.owners for x in ("--for", owner)]
    vaults = sorted(set(args.vault))
    under = sorted({posixpath.normpath(u) for u in args.under})
    try:
        if not args.name.strip() or not args.name.isprintable():
            raise Stop("--name must be printable text")
        for vault in vaults:
            if not mcp.VAULT.match(vault):
                raise Stop("%s is not a vault id such as team/platform" % ascii(vault))
        for part in under:
            if part.startswith("/") or part.split("/")[0] in ("", ".", ".."):
                raise Stop("--under takes a folder or note of the vault, such as projects")
        folder = out_folder(args.out, args.root)
        root = Root(args.binary, args.root, who)
        snapshot = take(root, args.name, vaults, under)
        # Every call is a process of its own. A second reading shows an edit made meanwhile,
        # unless it was undone again in time.
        if take(root, args.name, vaults, under) != snapshot:
            raise Stop("the root changed while it was read. Run this again")
        text = json.dumps(snapshot, indent=1, sort_keys=True) + "\n"
        try:
            handle = os.open(os.path.basename(args.out), os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600, dir_fd=folder)
        except OSError as error:
            raise Stop("cannot make %s: %s" % (ascii(args.out), error.strerror))
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
    except Stop as stop:
        print("snapshot: %s" % stop, file=sys.stderr)
        return 2
    kept = [n for v in snapshot["vaults"] for n in v["notes"]]
    print("%d notes, %d lines, read as %s" % (
        len(kept), sum(len(n["lines"]) for n in kept), " > ".join(snapshot["reader"])))
    for vault in snapshot["vaults"]:
        if not vault["open"]:
            print("%s: not open to this reader, or no such vault. The answer is the same."
                  % vault["vault"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
