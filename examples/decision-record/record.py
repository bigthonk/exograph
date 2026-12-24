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
import collections
import datetime
import hashlib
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
sys.path.append(os.path.join(REPO, "examples", "current-answer"))   # last: it has a record.py too
import question_words  # noqa: E402

SESSION = 120    # seconds before a server that does not answer is killed
START_WAIT = 10  # seconds a server that has just started may answer `not_indexed`

# The convention's categories, and where a line of each goes in a record.
ROLES = {"question": "question", "alternative": "options", "rejected": "rejected",
         "next": "next", "reason": "reason"}
LABELS = ("stated", "inferred", "hunch")
# Every category a line of a record can have: a search for a record looks among all of them.
CATEGORIES = sorted(set(ROLES) | {"decision", "supersedes"})
EFFECTIVE = re.compile(r"^\s*- \[[^\]]*\] @effective(?::(\S+)|\[([^,)\s]+),([^)\s]*)\))")

POINTER = re.compile(r"\[\[([^\]\[#]+)#\^([0-9a-f]{12})\]\]")
ANCHOR = re.compile(r"code://\S*@[0-9a-f]{7,64}")
# The tokens of contract 4.2 that are not a line's text, wherever they are on the line.
TOKENS = (r"#(?:stated|inferred|hunch)\b", r"\(by:[^)]*\)", r"\(unsourced - owner fiat, [^)]*\)",
          r"src:\[\[[^\]]*\]\](?: @m\d+| @\d{4}(?:-\d\d){0,2}| p\.\d+)?")
PLACE = re.compile(r"^(m[0-9]+) (.*)$")
MOST_LINES = 8 * 1024 * 1024    # a note over 8 MiB is not served (contract 3.2), so none has more lines than that


def by_number(place):
    """Sorts places m1, m2, m10 by their number, however many digits it has."""
    digits = place[1:].lstrip("0")
    return len(digits), digits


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
    """What a line says: without the category, the label, the stamp, the citations and the
    closing date. A line is read by token, whatever their order (contract 4.2)."""
    text = re.sub(r"^\s*- \[[^\]]*\] ", "", text.strip())
    text = re.sub(r"^@effective(?::\S+|\[[^)]*\))", "", text)
    text = re.sub(r"\(\d{4}(?:-\d\d){0,2}\)$", "", text)
    for token in TOKENS:
        text = re.sub(token, " ", text)
    return " ".join(text.split())


def unpointed(text):
    """A line's text without the pointers that tie it to other lines."""
    return " ".join(POINTER.sub(" ", text).split())


def words_of(text):
    """The words of a line alone: its text without pointers and without code anchors."""
    return " ".join(ANCHOR.sub(" ", unpointed(body_of(text))).split())


def citation(cite):
    """A citation as it is shown: the source, the place, and what the place says. A source
    that is gone, a note that is no source, and a numbered message the source does not
    have are said, so that none of them reads as a citation that holds."""
    place = " %s" % cite["at"] if cite.get("at") else ""
    if not cite["resolved"]:
        what = ": NO SUCH SOURCE"
    elif not cite.get("source", True):
        what = ": A DERIVED NOTE, NOT A SOURCE"
    elif cite.get("twice"):
        what = ": MORE THAN ONE MESSAGE HAS THIS NUMBER"
    elif cite.get("says"):
        what = ": %s" % cite["says"]
    else:       # a day or a page is not looked up here; a numbered message is
        what = ": NO SUCH MESSAGE" if (cite.get("at") or "").startswith("m") else ""
    return "%s%s%s" % (cite["target"], place, what)


def lines_of(text):
    """A text by line, as the server counts lines: a line ends at a line feed and at
    nothing else, and a carriage return before it is not part of the line. Python's
    `splitlines` also breaks at a form feed, at U+0085 and at U+2028, which would put
    the words of one line under the number of another."""
    lines = text.split("\n")
    return [l[:-1] if l.endswith("\r") else l for l in (lines[:-1] if lines[-1] == "" else lines)]


def line_id(line):
    """The id of a line by contract 4.4: the first 12 hex digits of the SHA-256 of its
    bytes, without the space and the `- ` in front and the space behind."""
    return hashlib.sha256(re.sub(r"^\s*- ", "", line).rstrip().encode("utf-8", "surrogatepass")).hexdigest()[:12]


def key_of(loc):
    return loc["vault"], loc["note"], loc["line_id"]


EDGES = " .,;:!?\"'()"


def words_in(text):
    """The words of a text, whatever their case and the punctuation around each."""
    return [word for word in (w.strip(EDGES).casefold() for w in text.split()) if word]


def says(said, quote):
    """Whether a message holds the words quoted: whole words, in a row."""
    asked, there = words_in(quote), words_in(said)
    return bool(asked) and any(there[n:n + len(asked)] == asked for n in range(len(there) - len(asked) + 1))


def not_borne_out(entry):
    """None for a stated reason that has what the check of a draft asks of a new one: the
    mark of what its owner said directly, or, at every place it cites, a message that
    holds its text, in a note under sources/ that the server resolved the citation to.
    Else what it lacks. The text is the line's without its pointers, as the check takes
    it. `entry` is a line with, for each of its citations, what the place says and
    whether the note is a source."""
    if entry["unsourced"]:
        return None
    lacks, text = [], unpointed(body_of(entry["text"]))
    for cite in entry["cites"]:
        name = "%s%s" % (cite["target"], " %s" % cite["at"] if cite.get("at") else "")
        if not cite["resolved"]:
            lacks.append("%s is no source here" % cite["target"])
        elif not cite.get("source"):
            lacks.append("%s is a derived note, not a source" % cite["target"])
        elif cite.get("twice"):
            lacks.append("%s is the number of more than one message" % name)
        elif not cite.get("says"):
            lacks.append("%s is no message to look up" % name)
        elif not says(cite["says"], text):
            lacks.append("%s does not say it" % name)
    return "; ".join(lacks) or (None if entry["cites"] else "it cites no message")


def was_cut(thing):
    """Whether any object of an answer says it was shortened to the byte cap."""
    if isinstance(thing, dict):
        return thing.get("cut") is True or any(was_cut(v) for v in thing.values())
    return isinstance(thing, list) and any(was_cut(v) for v in thing)


def served(loc):
    """A location as it is compared, and as it is shown: (what it is, field by field; for a
    note, which revision of it; its name). Two locations are one only if every field is."""
    what = tuple((k, tuple(loc[k]) if isinstance(loc[k], list) else loc[k])
                 for k in ("vault", "note", "repo", "path", "symbol", "lines", "commit") if k in loc)
    return what, loc.get("checksum"), where(loc)


def at_line(loc):
    """The line an edge starts at. Identical lines share an id and not a place."""
    return loc["lines"][0] if "lines" in loc else loc["line_id"]


def where(loc):
    """A location as one string: a note by vault and path, code as the anchor of 4.3, at
    the granularity it was served or pinned."""
    def coded(text, path=False):    # whitespace and % everywhere, and # inside the path (4.3)
        return re.sub(r"[\s%#]" if path else r"[\s%]", lambda m: "".join("%%%02X" % b for b in m.group(0).encode()), text)
    if "note" in loc:
        return "%s %s" % (loc["vault"], loc["note"])
    if "path" not in loc:
        return "code://%s@%s" % (coded(loc["repo"]), loc["commit"])
    part = "#%s" % coded(loc["symbol"]) if "symbol" in loc else "#L%d-L%d" % tuple(loc["lines"]) if "lines" in loc else ""
    return "code://%s/%s%s@%s" % (coded(loc["repo"]), coded(loc["path"], True), part, loc["commit"])


def title_of(text):
    """A note's title: the frontmatter's, else its first heading. A scalar wrapped onto
    the following lines is read whole (contract 4.1)."""
    if text[:1] == ["---"] and "---" in text[1:]:
        front = text[1:text.index("---", 1)]
        for n, line in enumerate(front):
            found = re.match(r"title:\s*(.*?)\s*$", line)
            if not found:
                continue
            words = [found.group(1)] if found.group(1) not in (">", ">-", ">+") else []
            for more in front[n + 1:]:
                if not more[:1].isspace() or not more.strip():
                    break
                words.append(more.strip())
            title = " ".join(words)
            if len(title) > 1 and title[0] == title[-1] and title[0] in "\"'":
                title = title[1:-1].replace("''", "'") if title[0] == "'" else title[1:-1].replace("\\\"", "\"")
            return title
    return next((line[2:].strip() for line in text if line.startswith("# ")), None)


# ---- what one session has read


class Memory:
    """Notes as one session read them: their lines, typed, and the edges that touch them.
    Nothing is read twice, so every part of a record comes from one state of each note."""

    def __init__(self, client, today=None):
        self.client, self.notes, self.sources = client, {}, {}
        self.today = today or datetime.date.today().isoformat()

    def _read(self, **args):
        ok, body = self.client.call("read", **args)
        if not ok and body["error"]["code"] == "not_found":
            return None
        if not ok:
            raise Stop("read: %s" % body["error"]["message"])
        return body

    def _whole(self, **args):
        """A whole note: its location, its text by line and its typed lines.

        A page comes whole or `truncated`, with the span that is `next`. An answer over
        the byte cap comes `cut` instead (contract 3.2): its span is then asked for again
        in two halves, down to one line. A cut answer need not say what is `next`: what
        follows its span is then asked for by line number, to the end of what was asked."""
        loc, text, typed, todo = None, [], [], [None]
        while todo:
            span = todo.pop(0)
            if span is not None and span[1] is None:        # the rest of the note, however long
                ok, body = self.client.call("read", verbosity="detailed", vault=loc["vault"], note=loc["note"],
                                            lines=[span[0], span[0] + MOST_LINES])
                if not ok and body["error"].get("field") == "lines":
                    continue                                # nothing follows
                if not ok:
                    raise Stop("read: %s" % body["error"]["message"])
            else:
                body = self._read(verbosity="detailed", **(args if loc is None else {
                    "vault": loc["vault"], "note": loc["note"], "lines": span}))
            if body is None and loc is None:
                return None
            if body is None or loc is not None and body["loc"]["checksum"] != loc["checksum"]:
                raise Stop("%s changed while it was read" % loc["note"])
            loc = loc or body["loc"]
            later = []
            if body["truncated"] and "next" in body:
                later = [body["next"]]
            elif body["truncated"]:
                end = span[1] if span is not None else None
                later = [[body["loc"]["lines"][1] + 1, end]] if end is None or body["loc"]["lines"][1] < end else []
            if was_cut(body):
                first, last = body["loc"]["lines"]
                if first >= last:
                    raise Stop("line %d of %s is too long to be served whole" % (first, loc["note"]))
                middle = (first + last) // 2
                todo[:0] = [[first, middle], [middle + 1, last]] + later
                continue
            page, served = lines_of(body["text"]), body["loc"].get("lines")
            if served and len(page) != served[1] - served[0] + 1:
                raise Stop("%s: lines %d to %d came as %d lines of text" % (loc["note"], served[0], served[1], len(page)))
            text, typed = text + page, typed + list(body.get("lines") or [])
            todo[:0] = later
        return loc, text, typed

    def _edges(self, vault, path, kind, direction):
        out, args = [], {"vault": vault, "note": path, "kind": [kind], "direction": direction, "limit": 200}
        while True:
            ok, body = self.client.call("links", **args)
            if not ok:
                raise Stop("links: %s" % body["error"]["message"])
            if was_cut(body):       # over the byte cap: the same page again, with fewer edges on it
                if args["limit"] == 1:
                    raise Stop("links: one edge of %s is too long to be served whole" % path)
                args["limit"] //= 2
                continue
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
                "title": title_of(text), "lines": [], "by_id": {}, "ties": {}, "points": {},
                "replaces": {}, "named": {}, "cited": {}, "context": {}}
        for t in typed:
            number = t["loc"]["lines"][0]
            author = t["author"]
            # What the server says of a line is joined to the text by the line's number: the
            # text there must be the very line the id names, which its hash says (4.4).
            if not (0 < number <= len(text) and text[number - 1].lstrip().startswith("- [")
                    and line_id(text[number - 1]) == t["loc"]["line_id"]):
                raise Stop("%s: line %d, as it was served, is not the observation the server lists there"
                           % (loc["note"], number))
            line = {"vault": loc["vault"], "note": loc["note"], "line": number, "line_id": t["loc"]["line_id"],
                    "text": text[number - 1].strip(), "category": t["category"], "label": t["provenance"],
                    "by": author.get("chain") or [author["actor"]], "kind": author["kind"],
                    "model": author.get("model"), "harness": author.get("harness"),
                    "written": t.get("written"), "date": t.get("date"), "valid": t.get("valid") or {},
                    "cites": [{k: s[k] for k in ("target", "at", "resolved") if k in s} for s in t["sources"]],
                    "unsourced": t.get("unsourced"),
                    "pins": [{"anchor": a["anchor"], "drift": a["drift"]} for a in t["anchors"]],
                    "replaced_by": [key_of(by) for by in t.get("superseded_by") or []]}
            line["words"], line["copies"] = words_of(line["text"]), []
            period = EFFECTIVE.match(line["text"])      # the period a line gives itself (4.2), apart from its date
            line["effective"] = [period.group(1) or period.group(2), period.group(3) or None] if period else None
            note["lines"].append(line)
            # Identical lines share an id, and a pointer names each of them (4.4). The
            # first stands for them in a record, and lists the others.
            first = note["by_id"].setdefault(line["line_id"], line)
            if first is not line:
                first["copies"].append(line)
        here, by_place = (loc["vault"], loc["note"]), {l["line"]: l["line_id"] for l in note["lines"]}

        def of_this_read(a):
            """An edge from a line of this note belongs to the lines as they were read: the
            same revision, and at its line number the line with its id. Else the note
            changed between the read and the links, and nothing is put together."""
            if (a["vault"], a["note"]) == here and "line_id" in a and (
                    a.get("checksum", loc["checksum"]) != loc["checksum"]
                    or "lines" in a and by_place.get(a["lines"][0]) != a["line_id"]):
                raise Stop("%s changed while it was read" % loc["note"])
            return a
        for edge in self._edges(loc["vault"], loc["note"], "relation", "both"):
            a, b = of_this_read(edge["from"]), of_this_read(edge["to"])
            if "line_id" not in a:
                continue
            if edge.get("name") == "src" and (a["vault"], a["note"]) == here:
                note["cited"].setdefault(at_line(a), set()).add(served(b))
            if "line_id" not in b:
                continue
            note["named"].setdefault(key_of(a), set()).add(key_of(b))
            if edge.get("name") == "supersedes":
                note["replaces"].setdefault(key_of(a), []).append(key_of(b))
            else:       # a pointer of a plain line (`mentions`), an endorsement or a contradiction
                note["points"].setdefault(key_of(a), set()).add(key_of(b))
                note["ties"].setdefault(key_of(a), set()).add(key_of(b))
                note["ties"].setdefault(key_of(b), set()).add(key_of(a))
        for edge in self._edges(loc["vault"], loc["note"], "anchor", "out"):
            if "line_id" in of_this_read(edge["from"]):     # a pin is evidence the line gives, like a source
                note["cited"].setdefault(at_line(edge["from"]), set()).add(served(edge["to"]))
        for edge in self._edges(loc["vault"], loc["note"], "evidence", "out"):
            if "line_id" in of_this_read(edge["from"]):
                note["context"].setdefault(at_line(edge["from"]), set()).add(served(edge["to"]))
        # An edge that is gone says nothing: the note is asked for once more, and must be the revision read.
        after = self._read(vault=loc["vault"], note=loc["note"], lines=[1, 1])
        if after is None or after["loc"]["checksum"] != loc["checksum"]:
            raise Stop("%s changed while it was read" % loc["note"])
        return note

    def line(self, key):
        note = self.note(key[0], key[1])
        return note["by_id"].get(key[2]) if note else None

    def tied(self, line):
        """The lines a pointer ties to this one, either way, in file order."""
        note = self.note(line["vault"], line["note"])
        found = [self.line(k) for k in note["ties"].get(key_of(line), ())]
        return sorted((l for l in found if l), key=lambda l: (l["vault"], l["note"], l["line"]))

    def points_at(self, line, target):
        """Whether the line itself holds a pointer to the target. A reason is the reason
        of the line it points at, and of no other."""
        note = self.note(line["vault"], line["note"])
        return key_of(target) in note["points"].get(key_of(line), ())

    def path_of(self, note, target):
        """The path of the note a pointer names, by title or by path, in the note's vault."""
        if target in (note["title"], note["note"]):
            return note["note"]
        other = self.source(note["vault"], target)
        return other["note"] if other else None

    def effect(self, line):
        """None for a line in effect today, or replaced and over. Otherwise what to say:
        a line is in effect from its date, or its `@effective` start, to the start of the
        line that replaces it, whichever day that line was written (4.2, 4.4)."""
        start, end = line["valid"].get("from"), line["valid"].get("to")
        ahead = bool(start) and self.today[:len(start)] < start
        over = bool(end) and not self.today[:len(end)] < end
        if line["replaced_by"]:
            return None if over or ahead else "replaced, and still in effect until %s" % (end or "a day not given")
        if ahead:
            return "not in effect before %s" % start
        return "ended %s, and no line replaces it" % end if over else None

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
            if line is None:    # the server named it as what replaced a line, and it is not there
                raise Stop("%s %s has no line ^%s, which was to replace a line of this record: the memory changed "
                           "while it was read, or that note is out of this reader's reach" % key)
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
                numbered = [m.groups() for m in map(PLACE.match, text) if m]
                count = collections.Counter(place for place, _ in numbered)
                # A number that two messages have names neither: it is kept apart, and says nothing.
                whole = {"vault": loc["vault"], "note": loc["note"], "title": title_of(text),
                         "places": {place: said for place, said in numbered if count[place] == 1},
                         "repeated": sorted((place for place in count if count[place] > 1), key=by_number),
                         "lines": typed}
            self.sources[vault, title] = whole
        return self.sources[vault, title]

    # ---- a record

    def entry(self, line, claimed, reasons=True):
        """A line of a record with its evidence, and, apart from it, its session context."""
        claimed.add(key_of(line))
        note = self.note(line["vault"], line["note"])
        out = dict(line, cites=[], effect=self.effect(line))
        for cite in line["cites"]:
            source = self.source(line["vault"], cite["target"])
            said = source["places"].get(cite.get("at")) if source else None
            out["cites"].append(dict(cite, says=said, source=bool(source and source["note"].startswith("sources/")),
                                     twice=bool(source and cite.get("at") in source["repeated"])))
        # What the server logged as served to the writer's session before this line (5.2),
        # without what the line cites: having been shown a note is not citing it.
        def context(l):     # by the line's place; by its id from a server that gives an edge no place
            cited = set().union(*(note["cited"].get(k, set()) for k in (l["line"], l["line_id"])))
            left = set().union(*(note["context"].get(k, set()) for k in (l["line"], l["line_id"]))) - cited
            # A note is one revision of it (5.2): another revision of a note the line cites
            # was still only served, and two revisions served are two things.
            many = collections.Counter(what for what, _, _ in left) + collections.Counter({what for what, _, _ in cited})
            return sorted(name if many[what] == 1 else "%s at revision %s" % (name, (revision or "unknown")[7:19])
                          for what, revision, name in left)
        out["context"] = context(line)
        out["copies"] = [{"line": c["line"], "context": context(c)} for c in line["copies"]]
        if reasons:
            given = [self.part(self.chain(l), claimed, reasons=False)
                     for l in self.tied(line) if l["category"] == "reason" and self.points_at(l, line)]
            # A reason is one that is stated, and borne out: said directly by its owner, or
            # in the words of a message it cites, which is what the check asks of a new one.
            # Anything else about a motive is a guess, and stays one however it is worded. A
            # stated line that is not borne out (the index keeps such lines, 4.2) is shown
            # as that, whether it is the latest version or an earlier one. Each latest
            # version is taken for what it is itself, and `latest` keeps how many there
            # are, so that a fork still reads as one.
            out["reasons"], out["guesses"], out["unbacked"] = [], [], []
            for part in given:
                for e in part["now"] + part["was"]:
                    e["lacks"] = not_borne_out(e) if e["label"] == "stated" else None
                stated = [e for e in part["now"] if e["label"] == "stated" and not e["lacks"]]
                bare = [e for e in part["now"] if e["label"] == "stated" and e["lacks"]]
                other = [e for e in part["now"] if e["label"] != "stated"]
                history = part["was"]       # shown once, with the first kind the part has
                for name, now in (("reasons", stated), ("guesses", other), ("unbacked", bare)):
                    if now or name == "guesses" and not part["now"]:
                        out[name].append({"now": now, "was": history, "latest": len(part["now"])})
                        history = []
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
                if key_of(first) in seen:
                    continue
                if role == "reason":
                    if self.points_at(first, version):
                        continue    # a reason belongs to the version it points at: see entry()
                    role = "other"  # a reason the decision points at explains nothing here
                chain = self.chain(first)
                seen |= {key_of(l) for l in chain}
                record[role].append(self.part(chain, claimed))
        for role in ("question", "options", "rejected", "next", "other"):
            record[role].sort(key=lambda p: [(e["vault"], e["note"], e["line"]) for e in p["was"] + p["now"]])
        return record


def read_note(client, vault, path, today=None):
    """Every decision record whose `[decision]` line is in the note, the note's lines that
    are tied to none of them, and its pointers that name no line. `today` is the day to
    read it on, as YYYY-MM-DD: this computer's, unless given."""
    memory = Memory(client, today)
    note = memory.note(vault, path)
    if note is None:
        raise Stop("no note %s in %s that %s reads" % (path, vault or "a vault", " > ".join(client.chain)))
    claimed, records = set(), []
    for line in note["lines"]:
        if line["category"] == "decision" and line is note["by_id"][line["line_id"]]:   # a line written twice is one
            records.append(memory.record(line, claimed))
    untied = [memory.entry(l, set(), reasons=False) for l in note["lines"] if key_of(l) not in claimed]
    broken = []
    for line in note["lines"]:
        named = note["named"].get(key_of(line), ())
        for m in POINTER.finditer(line["text"]):
            target = memory.path_of(note, m.group(1))       # the note it names, and the line in that note
            if target is None or (note["vault"], target, m.group(2)) not in named:
                broken.append({"line": line["line"], "line_id": line["line_id"], "pointer": m.group(0)})
    return {"vault": note["vault"], "note": note["note"], "title": note["title"], "checksum": note["checksum"],
            "records": records, "untied": untied, "broken": broken}


def find(client, query):
    """The notes the server's search finds for the words among lines of the categories a
    record is made of, best first: (vault, path). A record may hold a word only in the
    line that corrects its decision, or in a follow-up. And whether the notes are only
    near: when nothing holds every word, the server answers with what holds at least half
    of them (contract 3.2).

    The search matches a note, not a record: `holding` says which records have the words."""
    words = question_words.words_of(query)
    if words != question_words.written(query):   # the original server would look for them with their punctuation
        query = " ".join(words)
    out, near, args = [], False, {"query": query, "scope": ["notes"], "kind": CATEGORIES, "limit": 20}
    while True:
        body = client.must("search", **args)
        if body.get("partial") or body.get("unindexed"):
            raise Stop("search: the memory was not searched whole")
        near = near or body.get("match") == "partial"
        out += [(h["loc"]["vault"], h["loc"]["note"]) for h in body.get("hits") or [] if "line_id" in h["loc"]]
        if not body.get("more"):
            return list(dict.fromkeys(out)), near
        if not body.get("cursor"):
            raise Stop("search: there are more hits and no cursor to ask for them")
        args["cursor"] = body["cursor"]


def entries_of(rec):
    """Every line of a record: each version of each part, with its reasons and guesses."""
    def of(part):
        for entry in part["now"] + part["was"]:
            yield entry
            for name in ("reasons", "guesses", "unbacked"):
                for inner in entry.get(name) or []:
                    yield from of(inner)
    yield from of(rec["decision"])
    for role in ("question", "options", "rejected", "next", "other"):
        for part in rec[role]:
            yield from of(part)


def holding(found, query):
    """The records of a note whose lines in that note, together, hold every word asked
    for: counted from 1. Words are what whitespace separates, as in the server's search
    (3.1), and are compared whole, whatever their case and the punctuation around them,
    in the query too. Punctuation alone is no word, unless nothing else is asked.

    Lines of a record that are in another note are not looked at. The search finds a
    note by the words of that note, so a record found this way is found by `find` too."""
    def words(text):
        return {form for word in text.casefold().split() for form in (word, question_words.bare(word), word.strip(EDGES))}
    asked, here = [word.casefold() for word in question_words.words_of(query)], (found["vault"], found["note"])
    return [n for n, rec in enumerate(found["records"], 1)
            if asked and all(word in words(" ".join(e["words"] for e in entries_of(rec) if (e["vault"], e["note"]) == here))
                             for word in asked)]


# ---- a record without what changes from day to day


def brief(entry):
    """An entry as it can be written down beforehand: no line number, id, checksum or
    stamp date."""
    out = {"says": entry["words"], "as": "[%s] %s" % (entry["category"], entry["label"] or "no label"),
           "by": " > ".join(entry["by"]), "on": entry["date"]}
    if "to" in entry["valid"]:
        out["until"] = entry["valid"]["to"]
    if entry["effect"]:
        out["effect"] = entry["effect"]
    if entry["copies"]:
        out["copies"] = [c["context"] for c in entry["copies"]]
    if entry["cites"]:
        out["cites"] = [citation(c) for c in entry["cites"]]
    if entry["unsourced"]:
        out["unsourced"] = entry["unsourced"]
    if entry["pins"]:
        out["pins"] = ["%s %s" % (p["drift"], p["anchor"]) for p in entry["pins"]]
    if entry["context"]:
        out["context"] = entry["context"]
    if entry.get("lacks"):
        out["not_borne_out"] = entry["lacks"]
    for name in ("reasons", "guesses", "unbacked"):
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
    """One record as a draft (draft.py): the latest version of every part, each with the
    id of its line. Change a part's words and the preview plans a line that replaces it."""
    if not 1 <= number <= len(found["records"]):
        raise Stop("%s holds %d decision records" % (found["note"], len(found["records"])))
    record = found["records"][number - 1]
    draft = {"vault": found["vault"], "note": found["note"], "title": found["title"]}
    def one(part, what):
        if part.get("latest", len(part["now"])) != 1:
            raise Stop("%s: %d lines hold at once. Settle that first, with one line that replaces them all"
                       % (what, part.get("latest", len(part["now"]))))
        entry = part["now"][0]
        if (entry["vault"], entry["note"]) != (found["vault"], found["note"]):
            raise Stop("%s is in another note (%s line %d): a draft holds the lines of one note, so this record "
                       "cannot be edited as one" % (what, entry["note"], entry["line"]))
        return entry

    def item(entry, **more):
        if entry["label"] is None:      # a line with no label is left as it is: a draft cannot say it again
            return dict(more, line="^" + entry["line_id"])
        out = dict(more, line="^" + entry["line_id"], text=unpointed(body_of(entry["text"])))
        if entry["label"] != "stated":
            out["provenance"] = entry["label"]
        if entry["cites"]:
            out["sources"] = [{"title": c["target"], **({"at": c["at"]} if "at" in c else {})} for c in entry["cites"]]
        if entry["unsourced"]:
            out["unsourced"] = entry["unsourced"]
        if entry["date"]:
            out["date"] = entry["date"]
        if entry["effective"]:      # kept, so that a line that replaces this one holds for the same period
            out["effective_from"] = entry["effective"][0]
            if entry["effective"][1]:
                out["effective_to"] = entry["effective"][1]
        return out

    def motives(entry, about):
        for name in ("reasons", "guesses"):
            for part in entry[name]:
                draft.setdefault(name, []).append(item(one(part, "a %s" % name[:-1]), about=about))
        for part in entry["unbacked"]:      # not exported, and a fork of them is a fork all the same
            one(part, "a reason")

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
    # The latest lines were looked at above, each by its name. The rest of the record is
    # looked at too: an earlier line, and a reason or a guess given for one.
    for entry in entries_of(record):
        if (entry["vault"], entry["note"]) != (found["vault"], found["note"]):
            raise Stop("an earlier line of this record, or a reason given for one, is in another note (%s line %d): "
                       "a draft holds the lines of one note, so this record cannot be edited as one"
                       % (entry["note"], entry["line"]))
    return draft


# ---- a record as text


DRIFT = {"none": "the code is as it was", "changed": "the code changed: review it. Drift alone replaces nothing",
         "gone": "the code is no longer there: review it. Drift alone replaces nothing",
         "unresolved": "could not be compared: no mirror here, or the commit is not in it"}


def _lines(name, entry, held=""):
    who = " > ".join(entry["by"])
    out = ["%-9s %s" % (name if len(name) < 11 else name + ":", entry["words"]),
           "%10s%s by %s, said %s%s; %s line %d ^%s" % ("", entry["label"] or "no label", who, entry["date"] or "?", held,
                                                       entry["note"], entry["line"], entry["line_id"])]
    out += ["%10scites %s" % ("", citation(cite)) for cite in entry["cites"]]
    if entry["unsourced"]:
        out.append("%10sno source: said directly (%s)" % ("", entry["unsourced"]))
    out += ["%10spinned to %s: %s" % ("", p["anchor"], DRIFT[p["drift"]]) for p in entry["pins"]]
    if entry["effect"]:
        out.append("%10s%s" % ("", entry["effect"]))
    if entry.get("lacks"):
        out.append("%10sstated, and not borne out: %s" % ("", entry["lacks"]))
    if entry["context"]:
        out.append("%10salso served to the writer's session before this line, and not cited: %s"
                   % ("", "; ".join(entry["context"])))
    for copy in entry["copies"]:
        out.append("%10sthe same line again at line %d: a pointer names both%s" % (
            "", copy["line"], "; served to that writer's session, and not cited: %s" % "; ".join(copy["context"])
            if copy["context"] else ""))
    return out


UNBACKED = "not taken as the reason"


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
                out += ["  " + l for l in _part("a guess, not the reason", guess)]
            for bare in entry["unbacked"]:
                out += ["  " + l for l in _part(UNBACKED, bare)]
    for entry in part["was"]:
        out += ["  " + l for l in _lines("before", entry, ", held until %s" % entry["valid"].get("to", "?"))]
        for name, parts in (("reason", entry.get("reasons") or []),
                            ("a guess, not the reason", entry.get("guesses") or []),
                            (UNBACKED, entry.get("unbacked") or [])):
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
            out.append("%-9s none tied to the decision" % "Question")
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
        for entry in found["untied"]:      # with its label, its author and what it cites, like any line
            out += ["  " + l for l in _lines("[%s]" % entry["category"], entry)]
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
