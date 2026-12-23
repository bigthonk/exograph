"""What the vault's files say about an interrupted write. Nothing here asks a server.

Python standard library only. A write leaves four things, in this order (contract 5.2, 7.5
and "How the note lands" in docs/ASSUMPTIONS.md): the author record, the entry in the write
log, a read line in the log of every other vault whose notes the entry may not name, and the
note. The entry comes before the note, so an entry alone says that a write was tried. Only
the note says that it landed.

`cuts` takes a finished write apart into the states an interruption can leave. `expected`
works out from the files alone what a reader must be told.
"""

import hashlib
import json
import os
import re

# The server's own names for files it has not yet renamed into place.
TEMPORARY = re.compile(r"^\..+\.(?:[0-9a-f]{12}|author)-[0-9a-f]{16}\.tmp$")
STEPS = ["author record", "log entry", "read line", "note"]


def checksum(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def line_id(line):
    """4.4: of a line without its `- ` marker."""
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def files(root):
    """path -> bytes, of everything under the vaults but their git data."""
    top, out = os.path.join(root, "vaults"), {}
    for base, folders, names in os.walk(top):
        folders[:] = [f for f in folders if f != ".git"]
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, top)] = f.read()
    return out


def lay(root, changed):
    """Puts files under the vaults, as a server that died would have left them."""
    for path, content in changed.items():
        path = os.path.join(root, "vaults", path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)


# ---- the states of one write ----

def step_of(path, vault, note):
    """Which of `STEPS` a file belongs to, or None."""
    if path == "%s/%s" % (vault, note):
        return "note"
    if path.startswith(vault + "/.exograph/authors/"):
        return "author record"
    if "/.exograph/writes/" in path:
        return "log entry" if path.startswith(vault + "/") else "read line"
    return None


def steps(before, after, vault, note):
    """step -> (path, content), of a write that changed `before` into `after`. It must have
    changed one file for each step and nothing else, and only added to what was there. The
    author record is left out when the vault already had it."""
    out = {}
    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path):
            continue
        step = step_of(path, vault, note)
        if step is None or step in out or not after.get(path, b"").startswith(before.get(path, b"")):
            raise ValueError("the write also changed %s" % path)
        out[step] = (path, after[path])
    if [s for s in STEPS if s not in out] not in ([], ["author record"]):
        raise ValueError("the write left only %s" % ", ".join(out))
    return out


def cuts(before, after, vault, note):
    """[(name, files that differ from `before`)]: every state the write can stop in, from
    nothing to landed. A file that is renamed into place is there whole or as a temporary
    file; one that is appended to can be cut anywhere in what was added."""
    done = steps(before, after, vault, note)

    def temporary(step, tag):
        path, content = done[step]
        folder, name = os.path.split(path)
        return {os.path.join(folder, ".%s.%s-%s.tmp" % (name, tag, "0123456789abcdef")): content}

    def short(step, ended):
        path, content = done[step]
        start = len(before.get(path, b""))
        return {path: content[:-1] if ended else content[:start + (len(content) - start) // 2]}

    session = os.path.basename(done["log entry"][0])[:-len(".jsonl")]
    upto = [dict([done[s] for s in STEPS[:n] if s in done]) for n in range(len(STEPS) + 1)]
    new_author = [
        ("author record not renamed", {**upto[0], **temporary("author record", "author")}),
        ("author record", upto[1]),
    ] if "author record" in done else []
    return [("nothing", upto[0])] + new_author + [
        ("half a log entry", {**upto[1], **short("log entry", False)}),
        ("log entry without its line end", {**upto[1], **short("log entry", True)}),
        ("log entry", upto[2]),
        ("half a read line", {**upto[2], **short("read line", False)}),
        ("read line", upto[3]),
        ("note not renamed", {**upto[3], **temporary("note", session)}),
        ("note", upto[4]),
    ]


def reached(before, now, vault, note):
    """The last step that a write stopped for real had finished, "nothing" for none. Raises
    `ValueError` when a step is there without the ones before it, or is not whole and yet is
    followed by another: the order that everything here rests on would then be wrong."""
    found = {}
    for path in sorted(set(before) | set(now)):
        if before.get(path) == now.get(path) or TEMPORARY.match(os.path.basename(path)):
            continue
        step = step_of(path, vault, note)
        old, new = before.get(path, b""), now.get(path, b"")
        if step is None or step in found or not new.startswith(old):
            raise ValueError("the write also changed %s" % path)
        found[step] = new.endswith(b"\n")       # whole, down to its line end
    present = [s for s in STEPS if s in found]
    if present != STEPS[:len(present)] or not all(found[s] for s in present[:-1] + ["note"] if s in found):
        raise ValueError("the steps are out of order: %r" % found)
    whole = [s for s in present if found[s]]
    return whole[-1] if whole else "nothing"


# ---- the log against the note ----

def log(held):
    """(entries in write order, read lines with the vault of their log), of the files `held`.
    A line that was cut short is neither."""
    entries, reads = [], []
    for path, content in sorted(held.items()):
        vault, inside, _ = path.partition("/.exograph/writes/")
        if not inside:
            continue
        for text in content.decode().split("\n"):
            try:
                line = json.loads(text)
            except ValueError:
                continue
            if "id" in line:
                entries.append(line)
            else:
                reads.append((vault, line))
    return sorted(entries, key=lambda e: e["order"]), reads


def landed(entries, content):
    """The entries of one note that landed, first to last: the chain of checksums followed
    back from the note as it is now. When two entries lead to the same content the later one
    wrote it, since it found the note as it was before both."""
    chain, version = [], content and checksum(content)
    for e in reversed(entries):
        if version is not None and e["after"] == version:
            chain.insert(0, e)
            version = e["before"]
    if version is not None:
        raise ValueError("no entry accounts for the note at %s" % version)
    return chain


def expected(root, vault, note, reach, words):
    """What a reader of the vaults `reach` must be told about the note, worked out from the
    files. `None` for the note itself when there is none."""
    held = files(root)
    content = held.get("%s/%s" % (vault, note))
    entries, reads = log(held)
    chain = landed([e for e in entries if e["vault"] == vault and e["note"] == note], content)
    lines = [(n, line) for n, line in enumerate((content or b"").decode().split("\n"), 1) if line.startswith("- [")]
    written = [(e, line) for e in chain for line in e["lines"]]
    if [line for _, line in written] != [line for _, line in lines]:
        raise ValueError("the note's lines are not those of the writes that landed")
    for e in chain:
        if "%s/.exograph/authors/%s.md" % (vault, e["author"]) not in held:
            raise ValueError("write %s landed and its author has no record" % e["id"])
    evidence = []
    for (n, _), (e, _) in zip(lines, written):
        served = [x for x in e["served"]["notes"]] + [
            dict(x, vault=of) for of, r in reads if r["write"] == e["id"] and r["vault"] == vault for x in r["notes"]]
        evidence += [(n, x["vault"], x["path"], x["checksum"]) for x in served if x["vault"] in reach]
    return {
        "checksum": content and checksum(content),
        "text": content and content.decode(),
        "lines": [(n, line_id(line), e["id"], e["author"]) for (n, line), (e, _) in zip(lines, written)],
        "found by search": {w: [n for n, line in lines if w in line.lower()] for w in words},
        "evidence": sorted(evidence),
        "lines counted by status": len(lines),
    }
