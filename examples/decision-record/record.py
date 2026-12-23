"""Reads decision records out of an Exograph memory, with the reading tools only.

A decision record is not a new kind of thing. It is ordinary observation lines tied by
ordinary pointers, as CONVENTION.md says: a `[decision]` line, the `[question]`,
`[alternative]`, `[rejected]`, `[reason]` and `[next]` lines it is tied to, and the
`[supersedes]` lines that later replaced any of them. This module finds those lines with
`read` and `links`, and says of each who wrote it, how it is labelled, which place of
which source it cites and what that place says, and, apart from that, what else the
writer's session had been served.

Python 3.9 or later, standard library only.
"""
import json
import os
import re
import shutil
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "eval"))
import mcp  # noqa: E402

SESSION = 120    # seconds before a server that does not answer is killed
START_WAIT = 10  # seconds a server that has just started may answer `not_indexed`

# The convention's categories, and where a line of each goes in a record.
ROLES = {"question": "question", "alternative": "options", "rejected": "rejected",
         "next": "next", "reason": "reason"}
LABELS = ("stated", "inferred", "hunch")

POINTER = re.compile(r"\[\[([^\]\[#]+)#\^([0-9a-f]{12})\]\]")
ANCHOR = re.compile(r"code://\S*@[0-9a-f]{7,64}")
STAMP = re.compile(r" #(?:stated|inferred|hunch) \(by:[a-z0-9][a-z0-9-]*(?:@[0-9a-f]{8})? \d{4}(?:-\d\d){0,2}\)")
PLACE = re.compile(r"^(m[0-9]+) (.*)$")


class Stop(Exception):
    """The client may not go on. It has written nothing since."""


class Client:
    """One stdio session with `exograph serve`, under one identity.

    A session that was not opened to write refuses `note_append` itself, so a preview
    cannot write whatever the code that runs in it does."""

    def __init__(self, binary, root, chain, name="decision-record-example", version="1", may_write=False):
        self.chain, self.may_write, self.log = list(chain), may_write, []
        flags = ["--as", chain[-1]] + [x for who in chain[:-1] for x in ("--for", who)]
        self.server = mcp.Server(binary, root, flags)
        self.timer = threading.Timer(SESSION, self.server.proc.kill)
        self.timer.start()
        self.hello = (name, version)

    def __enter__(self):
        try:
            self.server.handshake(*self.hello)
        except Exception:
            self.__exit__()
            raise Stop("exograph serve did not start as %s: the root's exograph.toml must hold that chain"
                       % " > ".join(self.chain)) from None
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()
        self.timer.cancel()

    def call(self, tool, **args):
        if tool == "note_append" and not self.may_write:
            raise Stop("this session only reads: note_append was not sent")
        deadline = time.monotonic() + START_WAIT
        while True:
            ok, body, _ = self.server.call(tool, args)
            self.log.append({"tool": tool, "args": args, "ok": ok})
            if ok or body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                return ok, body
            time.sleep(0.2)

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        if body.get("cut"):
            raise Stop("%s: the answer came shortened" % tool)
        return body


# ---- one line


def body_of(text):
    """What a line says, as it was sent to `note_append`: without the category, the label,
    the stamp, the citations and the closing date."""
    text = re.sub(r"^\s*- \[[^\]]*\] ", "", text.strip())
    text = re.sub(r"^@effective(?::\S+|\[[^)]*\)) ", "", text)
    stamps = list(STAMP.finditer(text))
    if stamps:      # the canonical order of contract 4.2: everything before the label is text
        return text[:stamps[-1].start()].strip()
    for token in (r"#(?:stated|inferred|hunch)\b", r"\(by:[^)]*\)", r"\(unsourced - owner fiat, [^)]*\)",
                  r"src:\[\[[^\]]*\]\](?: @m\d+| @\d{4}(?:-\d\d){0,2}| p\.\d+)?", r"\(\d{4}(?:-\d\d){0,2}\)\s*$"):
        text = re.sub(token, " ", text)
    return " ".join(text.split())


def unpointed(text):
    """A line's text without the pointers that tie it to other lines."""
    return " ".join(POINTER.sub(" ", text).split())


def words_of(text):
    """The words of a line alone: its text without pointers and without code anchors."""
    return " ".join(ANCHOR.sub(" ", unpointed(body_of(text))).split())


def key_of(loc):
    return loc["vault"], loc["note"], loc["line_id"]


def where(loc):
    """A location as one string: a note by vault and path, code as the anchor of 4.3, at
    the granularity it was served or pinned."""
    if "note" in loc:
        return "%s %s" % (loc["vault"], loc["note"])
    if "path" not in loc:
        return "code://%s@%s" % (loc["repo"], loc["commit"])
    part = "#%s" % loc["symbol"] if "symbol" in loc else "#L%d-L%d" % tuple(loc["lines"]) if "lines" in loc else ""
    return "code://%s/%s%s@%s" % (loc["repo"], loc["path"], part, loc["commit"])


def title_of(text):
    """A note's title: the frontmatter's, else its first heading."""
    if text[:1] == ["---"] and "---" in text[1:]:
        for line in text[1:text.index("---", 1)]:
            found = re.match(r"title:\s*(.*?)\s*$", line)
            if found:
                return found.group(1).strip("\"'")
    return next((line[2:].strip() for line in text if line.startswith("# ")), None)


# ---- what one session has read


class Memory:
    """Notes as one session read them: their lines, typed, and the edges that touch them.
    Nothing is read twice, so every part of a record comes from one state of each note."""

    def __init__(self, client):
        self.client, self.notes, self.sources = client, {}, {}

    def _read(self, **args):
        ok, body = self.client.call("read", **args)
        if not ok and body["error"]["code"] == "not_found":
            return None
        if not ok:
            raise Stop("read: %s" % body["error"]["message"])
        if body.get("cut"):
            raise Stop("read: the text came shortened")
        return body

    def _whole(self, **args):
        """A whole note: its location, its text by line and its typed lines."""
        body = self._read(verbosity="detailed", **args)
        if body is None:
            return None
        loc, text, typed = body["loc"], body["text"].splitlines(), list(body.get("lines") or [])
        while body["truncated"]:
            body = self._read(vault=loc["vault"], note=loc["note"], verbosity="detailed", lines=body["next"])
            if body is None or body["loc"]["checksum"] != loc["checksum"]:
                raise Stop("%s changed while it was read" % loc["note"])
            text, typed = text + body["text"].splitlines(), typed + list(body.get("lines") or [])
        return loc, text, typed

    def _edges(self, vault, path, kind, direction):
        out, args = [], {"vault": vault, "note": path, "kind": [kind], "direction": direction, "limit": 200}
        while True:
            body = self.client.must("links", **args)
            out += body.get("edges") or []
            if not body.get("more"):
                return out
            if not body.get("cursor"):
                raise Stop("links: there are more edges and no cursor to ask for them")
            args["cursor"] = body["cursor"]

    def note(self, vault, path):
        """A derived note, or None when the caller reads no such note."""
        if (vault, path) not in self.notes:
            self.notes[vault, path] = self._load(vault, path)
        return self.notes[vault, path]

    def _load(self, vault, path):
        whole = self._whole(vault=vault, note=path)
        if whole is None:
            return None
        loc, text, typed = whole
        note = {"vault": loc["vault"], "note": loc["note"], "checksum": loc["checksum"], "text": text,
                "title": title_of(text), "lines": [], "by_id": {}, "ties": {}, "replaces": {},
                "named": {}, "cited": {}, "context": {}}
        for t in typed:
            number = t["loc"]["lines"][0]
            author = t["author"]
            line = {"vault": loc["vault"], "note": loc["note"], "line": number, "line_id": t["loc"]["line_id"],
                    "text": text[number - 1].strip(), "category": t["category"], "label": t["provenance"],
                    "by": author.get("chain") or [author["actor"]], "kind": author["kind"],
                    "written": t.get("written"), "date": t.get("date"), "valid": t.get("valid") or {},
                    "cites": [{k: s[k] for k in ("target", "at", "resolved") if k in s} for s in t["sources"]],
                    "unsourced": t.get("unsourced"),
                    "pins": [{"anchor": a["anchor"], "drift": a["drift"]} for a in t["anchors"]],
                    "replaced_by": [key_of(by) for by in t.get("superseded_by") or []]}
            line["words"] = words_of(line["text"])
            note["lines"].append(line)
            note["by_id"].setdefault(line["line_id"], line)    # identical lines share an id (4.4)
        here = loc["vault"], loc["note"]
        for edge in self._edges(loc["vault"], loc["note"], "relation", "both"):
            a, b = edge["from"], edge["to"]
            if "line_id" not in a:
                continue
            if edge.get("name") == "src" and (a["vault"], a["note"]) == here:
                note["cited"].setdefault(a["line_id"], set()).add(where(b))
            if "line_id" not in b:
                continue
            note["named"].setdefault(key_of(a), set()).add(b["line_id"])
            if edge.get("name") == "supersedes":
                note["replaces"].setdefault(key_of(a), []).append(key_of(b))
            else:       # a pointer of a plain line (`mentions`), an endorsement or a contradiction
                note["ties"].setdefault(key_of(a), set()).add(key_of(b))
                note["ties"].setdefault(key_of(b), set()).add(key_of(a))
        for edge in self._edges(loc["vault"], loc["note"], "anchor", "out"):
            if "line_id" in edge["from"]:      # a pin is evidence the line gives, like a source
                note["cited"].setdefault(edge["from"]["line_id"], set()).add(where(edge["to"]))
        for edge in self._edges(loc["vault"], loc["note"], "evidence", "out"):
            if "line_id" in edge["from"]:
                note["context"].setdefault(edge["from"]["line_id"], set()).add(where(edge["to"]))
        return note

    def line(self, key):
        note = self.note(key[0], key[1])
        return note["by_id"].get(key[2]) if note else None

    def tied(self, line):
        """The lines a pointer ties to this one, either way, in file order."""
        note = self.note(line["vault"], line["note"])
        found = [self.line(k) for k in note["ties"].get(key_of(line), ())]
        return sorted((l for l in found if l), key=lambda l: (l["vault"], l["note"], l["line"]))

    def start(self, line):
        """The line a correction stands for: what it replaced, back to a line that is none."""
        seen = set()
        while line["category"] == "supersedes" and key_of(line) not in seen:
            seen.add(key_of(line))
            note = self.note(line["vault"], line["note"])
            older = [self.line(k) for k in note["replaces"].get(key_of(line), ())]
            older = [l for l in older if l]
            if not older:
                break
            line = older[0]
        return line

    def chain(self, line):
        """A line and every line that replaced it, oldest first."""
        out, todo, seen = [], [key_of(line)], set()
        while todo:
            key = todo.pop(0)
            if key in seen:
                continue
            seen.add(key)
            line = self.line(key)
            if line:
                out.append(line)
                todo += line["replaced_by"]
        return out

    def source(self, vault, title):
        """A note by title or path, as a source is cited: where it is and what each
        numbered message of it says. None when the vault has no such note."""
        if (vault, title) not in self.sources:
            whole = self._whole(vault=vault, note=title)
            if whole:
                loc, text, typed = whole
                places = dict(m.groups() for m in map(PLACE.match, text) if m)
                whole = {"vault": loc["vault"], "note": loc["note"], "title": title_of(text),
                         "places": places, "lines": typed}
            self.sources[vault, title] = whole
        return self.sources[vault, title]

    # ---- a record

    def entry(self, line, claimed, reasons=True):
        """A line of a record with its evidence, and, apart from it, its session context."""
        claimed.add(key_of(line))
        note = self.note(line["vault"], line["note"])
        out = dict(line, cites=[])
        for cite in line["cites"]:
            source = self.source(line["vault"], cite["target"])
            says = source["places"].get(cite.get("at")) if source else None
            out["cites"].append(dict(cite, says=says))
        # What the server logged as served to the writer's session before this line (5.2),
        # without what the line cites: having been shown a note is not citing it.
        out["context"] = sorted(note["context"].get(line["line_id"], set())
                                - note["cited"].get(line["line_id"], set()))
        if reasons:
            given = [self.part(self.chain(l), claimed, reasons=False)
                     for l in self.tied(line) if l["category"] == "reason"]
            # A reason is one that is stated. Anything else about a motive is a guess, and
            # stays one however it is worded.
            out["reasons"] = [p for p in given if p["now"] and all(e["label"] == "stated" for e in p["now"])]
            out["guesses"] = [p for p in given if p not in out["reasons"]]
        return out

    def part(self, versions, claimed, reasons=True):
        entries = [self.entry(v, claimed, reasons) for v in versions]
        return {"now": [e for e in entries if not e["replaced_by"]],
                "was": [e for e in entries if e["replaced_by"]]}

    def record(self, decision, claimed):
        """The record of one `[decision]` line: the line, what replaced it, and every line
        a pointer ties to any of those."""
        versions = self.chain(decision)
        record = {"decision": self.part(versions, claimed), "question": [], "options": [],
                  "rejected": [], "next": [], "other": []}
        seen = {key_of(v) for v in versions}
        for version in versions:
            for other in self.tied(version):
                first = self.start(other)
                role = ROLES.get(first["category"], "other")
                if key_of(first) in seen or role == "reason":
                    continue    # a reason belongs to the version it points at: see entry()
                chain = self.chain(first)
                seen |= {key_of(l) for l in chain}
                record[role].append(self.part(chain, claimed))
        for role in ("question", "options", "rejected", "next", "other"):
            record[role].sort(key=lambda p: [(e["vault"], e["note"], e["line"]) for e in p["was"] + p["now"]])
        return record


def read_note(client, vault, path):
    """Every decision record whose `[decision]` line is in the note, the note's lines that
    are tied to none of them, and its pointers that name no line."""
    memory = Memory(client)
    note = memory.note(vault, path)
    if note is None:
        raise Stop("no note %s in %s that %s reads" % (path, vault or "a vault", " > ".join(client.chain)))
    claimed, records = set(), []
    for line in note["lines"]:
        if line["category"] == "decision":
            records.append(memory.record(line, claimed))
    untied = [memory.entry(l, set(), reasons=False) for l in note["lines"] if key_of(l) not in claimed]
    broken = []
    for line in note["lines"]:
        named = note["named"].get(key_of(line), ())
        broken += [{"line": line["line"], "line_id": line["line_id"], "pointer": m.group(0)}
                   for m in POINTER.finditer(line["text"]) if m.group(2) not in named]
    return {"vault": note["vault"], "note": note["note"], "title": note["title"], "checksum": note["checksum"],
            "records": records, "untied": untied, "broken": broken}


def find(client, query):
    """The notes whose `[decision]` lines hold the words, best first: (vault, path)."""
    out, args = [], {"query": query, "scope": ["notes"], "kind": ["decision"], "limit": 20}
    while True:
        body = client.must("search", **args)
        if body.get("partial") or body.get("unindexed"):
            raise Stop("search: the memory was not searched whole")
        out += [(h["loc"]["vault"], h["loc"]["note"]) for h in body.get("hits") or [] if "line_id" in h["loc"]]
        if not body.get("more"):
            return list(dict.fromkeys(out))
        if not body.get("cursor"):
            raise Stop("search: there are more hits and no cursor to ask for them")
        args["cursor"] = body["cursor"]


# ---- a record without what changes from day to day


def brief(entry):
    """An entry as it can be written down beforehand: no line number, id, checksum or
    stamp date."""
    out = {"says": entry["words"], "as": "[%s] %s" % (entry["category"], entry["label"] or "no label"),
           "by": " > ".join(entry["by"]), "on": entry["date"]}
    if "to" in entry["valid"]:
        out["until"] = entry["valid"]["to"]
    if entry["cites"]:
        out["cites"] = ["%s%s%s" % (c["target"], " %s" % c["at"] if c.get("at") else "",
                                    ": %s" % c["says"] if c.get("says") else "") for c in entry["cites"]]
    if entry["unsourced"]:
        out["unsourced"] = entry["unsourced"]
    if entry["pins"]:
        out["pins"] = ["%s %s" % (p["drift"], p["anchor"]) for p in entry["pins"]]
    if entry["context"]:
        out["context"] = entry["context"]
    for name in ("reasons", "guesses"):
        if entry.get(name):
            out[name] = [outline_part(p) for p in entry[name]]
    return out


def outline_part(part):
    out = {"now": [brief(e) for e in part["now"]]}
    if part["was"]:
        out["was"] = [brief(e) for e in part["was"]]
    return out


def outline(found):
    """What `read_note` found, as it can be written down beforehand and compared."""
    out = {"records": []}
    for record in found["records"]:
        short = {"decision": outline_part(record["decision"])}
        for role in ("question", "options", "rejected", "next", "other"):
            if record[role]:
                short[role] = [outline_part(p) for p in record[role]]
        out["records"].append(short)
    for name, things in (("untied", [brief(e) for e in found["untied"]]),
                         ("broken", [b["pointer"] for b in found["broken"]])):
        if things:
            out[name] = things
    return out


# ---- a record as an editable draft


def as_draft(found, number=1):
    """One record as a draft (draft.py): every part that holds now, each with the id of
    its line. Change a part's words and the preview plans a line that replaces it."""
    if not 1 <= number <= len(found["records"]):
        raise Stop("%s holds %d decision records" % (found["note"], len(found["records"])))
    record = found["records"][number - 1]
    draft = {"vault": found["vault"], "note": found["note"], "title": found["title"]}

    def one(part, what):
        if len(part["now"]) != 1:
            raise Stop("%s: %d lines hold at once. Settle that first, with one line that replaces them all"
                       % (what, len(part["now"])))
        return part["now"][0]

    def item(entry, **more):
        out = dict(more, line="^" + entry["line_id"], text=unpointed(body_of(entry["text"])))
        if entry["label"] != "stated":
            out["provenance"] = entry["label"]
        if entry["cites"]:
            out["sources"] = [{"title": c["target"], **({"at": c["at"]} if "at" in c else {})} for c in entry["cites"]]
        if entry["unsourced"]:
            out["unsourced"] = entry["unsourced"]
        if entry["date"]:
            out["date"] = entry["date"]
        return out

    def motives(entry, about):
        for name in ("reasons", "guesses"):
            for part in entry[name]:
                draft.setdefault(name, []).append(item(one(part, "a %s" % name[:-1]), about=about))

    if len(record["question"]) > 1:
        raise Stop("the decision is tied to %d questions; a draft holds one" % len(record["question"]))
    for part in record["question"]:
        draft["question"] = item(one(part, "the question"))
    options = sorted([(one(p, "an option"), False) for p in record["options"]]
                     + [(one(p, "a rejected option"), True) for p in record["rejected"]],
                     key=lambda pair: (pair[0]["vault"], pair[0]["note"], pair[0]["line"]))
    decision = one(record["decision"], "the decision")
    draft["decision"] = item(decision)
    motives(decision, "decision")
    for n, (entry, rejected) in enumerate(options, 1):
        key = "option-%d" % n
        draft.setdefault("options", []).append(item(entry, key=key, **({"rejected": True} if rejected else {})))
        motives(entry, key)
    for part in record["next"]:
        draft.setdefault("next", []).append(item(one(part, "a follow-up")))
    return draft


# ---- a record as text


DRIFT = {"none": "the code is as it was", "changed": "the code changed: review it. Drift alone replaces nothing",
         "gone": "the code is no longer there: review it. Drift alone replaces nothing",
         "unresolved": "could not be compared: no mirror here, or the commit is not in it"}


def _lines(name, entry, held=""):
    who = " > ".join(entry["by"])
    out = ["%-10s%s" % (name, entry["words"]),
           "%10s%s by %s, said %s%s; %s line %d ^%s" % ("", entry["label"] or "no label", who, entry["date"] or "?", held,
                                                       entry["note"], entry["line"], entry["line_id"])]
    for cite in entry["cites"]:
        at = " %s" % cite["at"] if cite.get("at") else ""
        says = ": %s" % cite["says"] if cite.get("says") else "" if cite["resolved"] else ": NO SUCH SOURCE"
        out.append("%10scites %s%s%s" % ("", cite["target"], at, says))
    if entry["unsourced"]:
        out.append("%10sno source: said directly (%s)" % ("", entry["unsourced"]))
    out += ["%10spinned to %s: %s" % ("", p["anchor"], DRIFT[p["drift"]]) for p in entry["pins"]]
    if entry["context"]:
        out.append("%10salso served to the writer's session before this line, and not cited: %s"
                   % ("", "; ".join(entry["context"])))
    return out


def _part(name, part, motive=None):
    """A part as text. `motive` is what to say when no reason is recorded: None for a part
    that takes no reason, and "" to list the reasons there are and say nothing of none."""
    out = []
    for entry in part["now"]:
        out += _lines(name, entry)
        if motive is not None:
            for reason in entry["reasons"]:
                out += ["  " + l for l in _part("reason", reason)]
            if motive and not entry["reasons"]:
                out.append("  %-8s%s" % ("reason", motive))
            for guess in entry["guesses"]:
                out += ["  " + l for l in _part("guess", guess)]
    for entry in part["was"]:
        out += ["  " + l for l in _lines("before", entry, ", held until %s" % entry["valid"].get("to", "?"))]
        for name, parts in (("reason", entry.get("reasons") or []), ("guess", entry.get("guesses") or [])):
            for inner in parts:
                out += ["    " + l for l in _part(name, inner)]
    return out


def render(found):
    out = ["%s %s" % (found["vault"], found["note"])]
    for n, record in enumerate(found["records"], 1):
        out += ["", "Decision record %d of %d" % (n, len(found["records"]))]
        for part in record["question"]:
            out += _part("Question", part)
        if not record["question"]:
            out.append("%-10snone tied to the decision" % "Question")
        out += _part("Decision", record["decision"], "not recorded as a line of its own")
        for part in record["options"]:
            out += _part("Option", part, "")
        for part in record["rejected"]:
            out += _part("Rejected", part, "not recorded")
        for part in record["next"]:
            out += _part("Next", part)
        for part in record["other"]:
            out += _part("Also tied", part)
    if not found["records"]:
        out += ["", "No [decision] line here."]
    if found["untied"]:
        out += ["", "Lines of this note that no pointer ties to a decision of it:"]
        out += ["  line %d [%s] %s" % (e["line"], e["category"], e["words"]) for e in found["untied"]]
    if found["broken"]:
        out += ["", "Pointers that name no line (a line edited by hand gets a new id):"]
        out += ["  line %d: %s" % (b["line"], b["pointer"]) for b in found["broken"]]
    return "\n".join(out)


def find_binary(given=None):
    given = given or os.environ.get("EXOGRAPH_BINARY")
    for candidate in ([given] if given else [os.path.join(REPO, "target", "release", "exograph"), shutil.which("exograph")]):
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    sys.exit("no exograph binary: run `cargo build --release`, or give --binary <path>")


def dump(thing):
    return json.dumps(thing, indent=1, sort_keys=True)
