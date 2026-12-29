#!/usr/bin/env python3
"""A bounded Markdown copy of one project note, or of one decision in it, for a tool that
cannot reach the memory. It is shown first, and written only when you say so.

    python3 examples/context-export/context_export.py --replay Tern --on 2026-12-01
    python3 examples/context-export/context_export.py --root <root> --as person:<you> <note> --out context.md

A client of Exograph's `read`, and of nothing else: it writes nothing to a vault, opens no
connection and uploads nothing. README.md says what the copy holds. Python standard library
only.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata

from tool_client import Replay, Session

BUDGET = 4096                      # bytes of the whole copy, in UTF-8, unless --budget says otherwise
BUDGETS = (256, 65536)
PAGE = 2000                        # lines per read, the most the tool gives
MAX_READS = 2000                   # calls for one note, whatever the page
RESPONSES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "responses.json")

# In the order the copy lists them. When the budget is short, the first kinds are kept.
KINDS = ("Next action", "Corrected next action", "Decision", "Corrected decision", "Correction",
         "Open question", "Disputed", "Replacement unverified", "Needs review", "Affected file",
         "Rejected", "Unconfirmed")
UNRESOLVED = ("Open question", "Disputed", "Replacement unverified", "Needs review", "Unconfirmed")
# What a stated line is, by its category alone. A guess never becomes any of these.
ROLES = {"decision": "Decision", "question": "Open question", "rejected": "Rejected",
         "next": "Next action", "todo": "Next action", "follow-up": "Next action"}
# A stated correction of a stated action or decision says so. Of anything else it is a Correction.
CORRECTED = {"Next action": "Corrected next action", "Decision": "Corrected decision"}
OBJECTION = "Objection"
# What ends a line for some reader of text. A line that holds one cannot be quoted whole
# and inert, so it is left out and counted.
BREAKS = "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
# Code points that are drawn as nothing or as a blank though their category says letter, mark
# or symbol (Unicode's Default_Ignorable_Code_Point, and the Braille blank).
BLANKS = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
          (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800),
          (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
          (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
POINTS = {"supersedes": "replaces", "contradicts": "objects to", "endorses": "endorses"}
AUTHORS = {"human": "human", "ai": "AI", "mixed": "mixed", "unknown": "unknown author"}
# What Rust's `trim` takes off a line, which is what the server hashes (contract 4.4).
# Python's own idea of white space also holds U+001C to U+001F.
SPACE = "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
OWN_END = re.compile(r"@effective\[\d{4}(?:-\d\d){0,2},(\d{4}(?:-\d\d){0,2})\)")
MENTION = re.compile(r"\[\[([^\[\]]+)\]\]")

WARNING = ("**This copy does not follow the memory.** Later corrections, and changes to who may "
           "read %s, do not reach it. Check a line by its number and id before acting on it.")


class ExportError(Exception):
    """The copy cannot be made. Nothing was written."""


class Nothing(ExportError):
    """There is nothing to copy, or nothing fits."""


def line_id(text):
    """The id of a note line: a hash of it without its marker (contract 4.4)."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def quote(text):
    """`text` as inert inline code, whatever Markdown or backticks it holds."""
    fence = "`"
    for run in re.findall(r"`+", text):
        if len(run) >= len(fence):
            fence = run + "`"
    return "%s %s %s" % (fence, text, fence)


def name(text):
    """A path or an identity, on one line."""
    text = re.sub(r"\s+", " ", text)
    return quote(text) if "`" in text else "`%s`" % text


def unseen(ch):
    """Whether a terminal shows nothing for a character, or obeys it: control, format,
    private-use and unassigned code points, every space but the plain one, and the blanks."""
    return ch != " " and (unicodedata.category(ch)[0] in "CZ"
                          or any(low <= ord(ch) <= high for low, high in BLANKS))


def visible(text):
    """`text` for a terminal, and how many characters were spelled out as `\\u{202e}`, so that
    they can neither hide nor reorder what you are asked to approve. Line feeds stay: the
    copy's own lines. The copy itself keeps every character."""
    hidden = [ch for ch in text if ch != "\n" and unseen(ch)]
    for ch in set(hidden):
        text = text.replace(ch, "\\u{%x}" % ord(ch))
    return text, len(hidden)


def is_cut(value):
    """Whether the server shortened anything in an answer (contract 3.2, `cut`)."""
    if isinstance(value, dict):
        return value.get("cut") is True or any(is_cut(v) for v in value.values())
    return isinstance(value, list) and any(is_cut(v) for v in value)


class Line:
    """One observation line of the note: the server's fields, and the line's own words."""

    def __init__(self, obs, text):
        self.obs = obs
        self.text = text
        self.number = obs["loc"]["lines"][0]
        self.id = obs["loc"]["line_id"]
        valid = obs.get("valid") or {}
        self.dated = valid.get("from") is not None
        # A line about another line starts, without a date of its own, on the day it was
        # written. The contract does not say so; a server ends the line such a correction
        # replaces on that day, which access_change.py checks.
        self.start = valid.get("from") or (obs.get("written") if obs["pointers"] else None)
        self.end = valid.get("to")
        # `@effective[from,to)` on the line itself: it ends then whatever replaces it.
        ends = OWN_END.findall(text)
        self.own_end = bool(ends) and ends[-1] == self.end


class Note:
    """A whole note, read at one revision."""

    def __init__(self, loc, raw, observations):
        self.vault, self.path, self.checksum = loc["vault"], loc["note"], loc["checksum"]
        self.lines = []
        for obs in observations:
            at = obs["loc"]
            first, last = at.get("lines") or (0, -1)
            text = raw.get(first, "").lstrip(SPACE)
            text = (text[2:] if text.startswith("- ") else text).rstrip(SPACE)
            if (first != last or not self.holds(at) or line_id(text) != at.get("line_id")):
                raise ExportError("the server's id for line %s of %s is not the id of the words it "
                                  "gave; run `exograph sync` and try again. If it stays, the line "
                                  "starts or ends in white space this example trims differently"
                                  % (first, self.path))
            self.lines.append(Line(obs, text))
        self.at = {line.number: line for line in self.lines}
        self.by_id = {}
        for line in self.lines:
            self.by_id.setdefault(line.id, []).append(line)

    def holds(self, loc):
        return (loc.get("vault"), loc.get("note"), loc.get("checksum")) == (
            self.vault, self.path, self.checksum)


class Shortened(ExportError):
    """The server cut an answer to its byte cap (contract 3.2)."""


def read_note(client, note, vault=None, page=PAGE):
    """The whole note and every observation line in it, or an error. Never part of one.
    A note with many observations does not fit one answer: it is read again in smaller parts."""
    while True:
        try:
            return read_whole(client, note, vault, page)
        except Shortened as shortened:
            if page == 1:
                raise ExportError("%s; nothing was copied" % shortened) from None
            page = max(1, page // 4)


def read_whole(client, note, vault, page):
    args = {"note": note, "verbosity": "detailed", "max_lines": page}
    if vault:
        args["vault"] = vault
    first, raw, observations = None, {}, []
    for _ in range(MAX_READS):
        ok, body = client.call("read", args)
        if not ok:
            raise ExportError(refusal(body, note, vault, client.who))
        loc = body.get("loc", {})
        if "note" not in loc or "vault" not in loc:
            raise ExportError("%s is not a note of a schema-2 root" % note)
        if is_cut(body):
            raise Shortened("the server shortened its answer about %s, also for one line at a "
                            "time, so the copy would not be whole" % loc["note"])
        same = ("vault", "note", "checksum")
        if first is None:
            first = loc
        elif [loc.get(k) for k in same] != [first[k] for k in same]:
            raise ExportError("%s changed while it was being read; try again" % first["note"])
        start = (loc.get("lines") or [1])[0]
        for offset, text in enumerate(body["text"].split("\n")):
            raw[start + offset] = text
        observations += body.get("lines", [])
        if not body["truncated"]:
            return Note(first, raw, observations)
        args = {"note": first["note"], "vault": first["vault"], "verbosity": "detailed",
                "max_lines": page, "lines": body["next"]}
    raise ExportError("%s takes more than %d reads of %d lines; this example stops there"
                      % (note, MAX_READS, page))


def refusal(body, note, vault, who):
    error = body.get("error", {})
    where = " in vault %s" % vault if vault else ""
    if error.get("code") == "not_found":
        return ("%s can read no note %r%s. A note out of the caller's reach is answered like "
                "one that does not exist." % (who, note, where))
    if error.get("code") == "ambiguous":
        found = ", ".join("%s in vault %s" % (c.get("note"), c.get("vault"))
                          for c in error.get("candidates", []))
        return "several notes are named %r: %s. Give the path and --vault." % (note, found)
    return "read: %s: %s" % (error.get("code"), error.get("message"))


class Selection:
    """Which lines of a note hold on a day, what each is, and why the others are left out."""

    def __init__(self, note, day, decision=None):
        self.note, self.day = note, day
        thread = None if decision is None else self.thread(decision)
        self.outside = self.later = self.past = self.other = 0
        self.states = states = {line.number: self.state(line) for line in note.lines}
        kept = []
        for line in note.lines:
            state = states[line.number]
            if thread is not None and line.id not in thread:
                self.outside += 1
            elif state == "later":
                self.later += 1
            elif state in ("replaced", "ended"):
                self.past += 1
            else:
                kept.append(line)
        # One rule for disputes. A line's successors are the lines that replace it and the
        # lines that replace those. An objection is settled when a line succeeds both the
        # objection and the line objected to, each step of the way a stated line in force: a
        # correction replaced them together, at whatever remove. A guess or a change still to
        # come replaces nothing, so it joins nothing. Until then every line that holds and
        # is, or succeeds by any step, either of the two is disputed. Nothing here reads the
        # words, so a line that replaces the objection alone cannot be told from a sharper
        # wording of it. The whole note is looked at, also when the objection is outside the
        # thread or over the budget.
        newer = {}                             # line number -> the lines that replace it
        for line in note.lines:
            for old in self.replaces(line):
                newer.setdefault(old.number, []).append(line)

        def succeeding(lines, in_force=False):
            seen, todo = {line.number for line in lines}, list(lines)
            while todo:
                for line in newer.get(todo.pop().number, ()):
                    if line.number not in seen and (self.settles(line) or not in_force):
                        seen.add(line.number)
                        todo.append(line)
            return seen

        live = {number for number, state in states.items() if state in ("holds", "unverified")}
        self.objected = {}                     # line number -> lines that hold an objection to it
        self.inherited = {}                    # line number -> the same, to a line it succeeds
        self.stands = {}                       # line number -> ids objected to by an objection it succeeds
        self.endorsed = {}                     # line id -> stated lines that hold and endorse it
        for line in note.lines:
            if line.number in live:
                for p in line.obs["pointers"]:
                    if p["type"] == "endorses" and line.obs["provenance"] == "stated":
                        self.endorsed.setdefault(p["line_id"], set()).add(line.number)
            targets = sorted({p["line_id"] for p in line.obs["pointers"] if p["type"] == "contradicts"})
            if not targets and line.obs["category"] != "contradiction":
                continue
            voices = succeeding([line])
            held = voices & live
            for target in targets or [None]:
                aimed = note.by_id.get(target, [])
                if not held or succeeding([line], True) & succeeding(aimed, True):
                    continue
                heirs = succeeding(aimed)
                for number in held - {line.number}:
                    self.stands.setdefault(number, set()).add(target)
                for number in heirs & live:
                    where = self.objected if note.at[number].id == target else self.inherited
                    where.setdefault(number, set()).update(held - {number})
        self.roles = {}
        self.items, self.unsafe = [], []       # what can be copied, and the kinds of what cannot
        for line in kept:
            kind = self.kind(line)
            if kind is None:
                self.other += 1
            elif any(ch in line.text for ch in BREAKS):
                self.unsafe.append(kind)
            else:
                self.items.append((kind, line))
        self.items.sort(key=lambda item: (KINDS.index(item[0]), item[1].number))

    def thread(self, decision):
        """The chosen line and the lines of this note tied to it by a pointer, either way."""
        if decision not in self.note.by_id:
            raise ExportError("%s has no observation line with the id %s"
                              % (self.note.path, decision))
        ties = {}
        for line in self.note.lines:
            for p in line.obs["pointers"]:
                if p["line_id"] in self.note.by_id:
                    ties.setdefault(line.id, set()).add(p["line_id"])
                    ties.setdefault(p["line_id"], set()).add(line.id)
        seen, todo = {decision}, [decision]
        while todo:
            for other in ties.get(todo.pop(), ()):
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        return seen

    def replaces(self, line, pointer=None):
        """The lines of this note that `line` supersedes, by one pointer or by all: those the
        server lists as superseded by it. An identical line elsewhere has the same id, so the
        id alone does not tell."""
        ids = {p["line_id"] for p in line.obs["pointers"]
               if p["type"] == "supersedes" and p["resolved"] and pointer in (None, p)}
        return [old for line_id in sorted(ids) for old in self.note.by_id.get(line_id, [])
                if any(self.note.holds(loc) and (loc.get("lines") or [0])[0] == line.number
                       for loc in old.obs.get("superseded_by") or [])]

    def settles(self, line):
        """Whether a line replaces what it points at on the day: the test `state` applies."""
        return bool(line.obs["provenance"] == "stated" and line.start and line.start <= self.day)

    def state(self, line):
        """`later`, `replaced`, `ended`, `unverified` (a replacement nobody stated, or one this
        note does not hold) or `holds`, on the day. Dates compare as text: `2026-11` starts
        on its first day."""
        day = self.day
        if line.start is not None and line.start > day:
            return "later"
        unverified = False
        if not (line.own_end and line.end <= day):
            for loc in line.obs.get("superseded_by") or []:
                newer = self.note.at.get((loc.get("lines") or [0])[0]) if self.note.holds(loc) else None
                if newer is not None and newer.id != loc.get("line_id"):
                    newer = None
                start = newer.start if newer is not None and newer.start else (
                    None if line.own_end else line.end)
                if start is not None and start > day:
                    continue
                if newer is not None and newer.start and newer.obs["provenance"] == "stated":
                    return "replaced"
                unverified = True
        if unverified:
            return "unverified"
        if line.end is not None and line.end <= day:
            return "ended"
        return "holds"

    def kind(self, line):
        obs = line.obs
        if (obs["category"] == "contradiction" or any(p["type"] == "contradicts" for p in obs["pointers"])
                or line.number in self.stands
                or self.objected.get(line.number) or self.inherited.get(line.number)):
            return "Disputed"
        if self.states[line.number] == "unverified":
            return "Replacement unverified"
        if line.start is None or not obs["provenance"] or not all(p["resolved"] for p in obs["pointers"]):
            return "Needs review"
        if obs["provenance"] != "stated":
            return "Unconfirmed"
        if obs["category"] == "supersedes":
            if not obs["pointers"]:
                return "Needs review"
            return CORRECTED.get(self.corrects(line), "Correction")
        return ROLES.get(obs["category"]) or ("Affected file" if obs["anchors"] else None)

    def corrects(self, line):
        """What a stated line is or, for a correction, what the stated lines of this note it
        replaces all were, directly or as corrections; None when they differ, when one is a
        guess or when one is elsewhere. An objection replaced along with its target is
        settled by the correction and says nothing of what it is, and neither does a line
        that replaced nothing but objections."""
        todo = [line]                          # a long chain of corrections is deeper than Python's stack
        while todo:
            at = todo[-1]
            obs = at.obs
            if self.roles.get(at.number, ...) is not ...:
                todo.pop()
            elif obs["category"] == "contradiction":
                self.roles[at.number] = OBJECTION
            elif obs["provenance"] != "stated":
                self.roles[at.number] = None
            elif obs["category"] != "supersedes":
                self.roles[at.number] = ROLES.get(obs["category"])
            elif not all(p["resolved"] and self.replaces(at, p) for p in obs["pointers"]):
                self.roles[at.number] = None
            else:
                olds = self.replaces(at)
                unknown = [old for old in olds if old.number not in self.roles]
                if at.number not in self.roles and unknown:
                    self.roles[at.number] = ...            # being worked out: a circle ends here
                    todo += unknown
                else:
                    roles = {self.roles.get(old.number, ...) for old in olds}
                    told = roles - {OBJECTION}
                    self.roles[at.number] = (OBJECTION if roles == {OBJECTION} else
                                             told.pop() if len(told) == 1 and ... not in told else None)
        return self.roles[line.number]

    def cite(self, kind, line):
        """What the server says of a line that the line's own words do not."""
        obs, note = line.obs, self.note
        author = obs["author"]
        who = " > ".join(author.get("chain") or [author.get("actor", "unknown")])
        parts = ["L%d `#^%s`" % (line.number, line.id),
                 obs["provenance"] or "no provenance tag",
                 "%s %s%s" % (AUTHORS.get(author["kind"], author["kind"]), name(who),
                              "" if author.get("origin") == "record" else " (no author record)")]
        if line.dated:
            parts.append("holds from %s%s" % (line.start, " until %s" % line.end if line.end else ""))
        else:
            parts.append("no date of its own")
        if obs.get("written") and not (line.dated and obs["written"] == line.start):
            parts.append("written %s" % obs["written"])
        for p in obs["pointers"]:
            word = POINTS.get(p["type"], p["type"])
            targets = note.by_id.get(p["line_id"]) if p["resolved"] else None
            if targets and p["type"] == "supersedes":
                targets = self.replaces(line, p)
            if targets:
                parts.append("%s %s" % (word, ", ".join("L%d" % t.number for t in targets)))
            elif p["resolved"]:
                parts.append("%s %s of another note" % (word, name("#^" + p["line_id"])))
            else:
                parts.append("%s %s, which is not there" % (word, name("#^" + p["line_id"])))
        for said, where in (("objected to at", self.objected.get(line.number)),
                            ("endorsed at", self.endorsed.get(line.id)),
                            ("replaces a line objected to at", self.inherited.get(line.number))):
            if where:
                parts.append("%s %s" % (said, ", ".join("L%d" % number for number in sorted(where))))
        if line.number in self.stands:
            aims = [("L%d" % t.number for t in note.by_id[target]) if target in note.by_id
                    else [name("#^" + target)] for target in sorted(filter(None, self.stands[line.number]))]
            parts.append("replaces an objection" + (" to " if aims else "")
                         + ", ".join(aim for some in aims for aim in some))
        for source in obs["sources"]:
            if not source["resolved"]:
                parts.append("source not found: %s" % name(source["target"]))
        for anchor in obs["anchors"]:
            if anchor["drift"] != "none":
                parts.append("code %s" % anchor["drift"])
        if not obs["sources"] and not obs["anchors"] and obs.get("unsourced") is None:
            parts.append("no evidence")
        if self.states[line.number] == "unverified":
            parts.append("replaced only by a line nobody stated, or by one outside this note")
        return " · ".join(parts)

    def entry(self, kind, line):
        return "- **%s** · %s\n  %s\n" % (kind, self.cite(kind, line), quote(line.text))


class Export:
    """The copy: its exact text, and what went in and what did not."""

    def __init__(self, note, day, copied, who, budget=BUDGET, decision=None):
        if not BUDGETS[0] <= budget <= BUDGETS[1]:
            raise ExportError("the budget is %d to %d bytes" % BUDGETS)
        self.note, self.day, self.budget = note, day, budget
        self.selection = chosen = Selection(note, day, decision)
        scope = "this note only" if decision is None else (
            "line `#^%s` and the lines of this note tied to it by a pointer" % decision)
        head = ("# Context as of %s\n\n"
                "Lines of %s, vault %s, revision `%s`, copied word for word from an Exograph "
                "memory on %s by %s. Scope: %s.\n\n%s\n\n"
                % (day, name(note.path), name(note.vault), note.checksum, copied, name(who),
                   scope, WARNING % name(note.vault)))
        self.who = who
        items = chosen.items
        waiting = {}                           # kind -> items not copied, so far or for good
        for kind, _ in items:
            waiting[kind] = waiting.get(kind, 0) + 1
        self.included, entries = [], []
        size = len(head.encode())
        self.overhead = size + len(self.report(waiting).encode())
        for kind, line in items:
            # Sized as if nothing after this item fits. The last item to go in is then
            # sized with the very report the copy ends with.
            entry = chosen.entry(kind, line)
            self.included.append((kind, line))
            waiting[kind] -= 1
            if size + len(entry.encode()) + len(self.report(waiting).encode()) > budget:
                self.included.pop()
                waiting[kind] += 1
            else:
                entries.append(entry)
                size += len(entry.encode())
        self.dropped = waiting
        if not entries:
            least = min((len(chosen.entry(*item).encode()) for item in items), default=None)
            raise Nothing(
                "no line of %s that can be copied is a next action, a decision, a question or "
                "the like that holds on %s (%s)" % (note.path, day, self.left_out(waiting))
                if least is None else
                "nothing fits in %d bytes: the heading, the warning and the report take %d and "
                "the smallest item %d" % (budget, self.overhead, least))
        self.text = head + "".join(entries) + self.report(waiting)
        self.bytes = len(self.text.encode())
        self.digest = digest(self.text.encode())

    def left_out(self, waiting):
        chosen = self.selection
        parts = ["%d replaced or ended" % chosen.past, "%d not yet in force" % chosen.later]
        if chosen.outside:
            parts.append("%d not tied to the chosen line" % chosen.outside)
        parts.append("%d of another kind" % chosen.other)
        if chosen.unsafe:
            parts.append("%d holding a line break (%s)" % (
                len(chosen.unsafe), ", ".join(kind for kind in KINDS if kind in chosen.unsafe)))
        kinds = [kind for kind in KINDS if waiting.get(kind)]
        parts.append("%d over the byte budget%s" % (
            sum(waiting.values()), " (%s)" % ", ".join(kinds) if kinds else ""))
        return ", ".join(parts)

    def report(self, waiting):
        unresolved = sum(kind in UNRESOLVED for kind, _ in self.included)
        return ("\nLeft out: %s. Unresolved above: %d. Not copied: the note's other text, "
                "sources, linked notes.\n" % (self.left_out(waiting), unresolved))

    def describe(self, manifest=False):
        """What the copy shows the next client, in the exporter's words. Not part of the copy."""
        note, lines = self.note, [line for _, line in self.included]
        writers = sorted({" > ".join(line.obs["author"].get("chain") or
                                     [line.obs["author"].get("actor", "unknown")]) for line in lines})
        missing = {s["target"] for line in lines for s in line.obs["sources"] if not s["resolved"]}
        mentions = sorted({m.split("#^")[0].strip() for line in lines
                           for m in MENTION.findall(line.text)})
        anchors = sorted({a["anchor"] for line in lines for a in line.obs["anchors"]})
        left = len(note.lines) - len(lines)
        out = ["What the next client will see",
               ("  The text above and the revision manifest below. Anyone who receives them\n"
                "  can pass them on and use the hashes to test guesses about the words. The text includes"
                if manifest else "  Only the text above, and so will anyone it is passed on to. In it:"),
               "  - %d line%s of %s, word for word, with the tags written on %s"
               % (len(lines), "" if len(lines) == 1 else "s", note.path,
                  "it" if len(lines) == 1 else "them"),
               "  - who wrote them: %s" % ", ".join(writers)]
        if mentions:
            out.append("  - the names of sources and notes those lines mention, and no text from them: %s"
                       % ", ".join(m + (" (not found by this caller)" if m in missing else "")
                                   for m in mentions))
        if anchors:
            out.append("  - code locations, as repository, path and commit, and no code: %s"
                       % ", ".join(anchors))
        out += ["  - the vault %s, the note's path and checksum, and that %s made the copy"
                % (note.vault, self.who),
                "What it will not see",
                "  - %d other observation line%s of the note: %s"
                % (left, "" if left == 1 else "s", self.left_out(self.dropped)),
                "  - the note's other text, the text of sources, linked notes, any other note or "
                "vault, session logs",
                "  It cannot look anything up. A citation can be checked only by someone who can "
                "read %s." % note.vault,
                "Once it is copied",
                "  Exograph cannot change or take back a copy. If a line is corrected, or someone "
                "loses access",
                "  to %s, the copy still says this, and whoever holds it can still read it. Give it "
                "only to" % note.vault,
                "  people and tools that may read these lines today. Pasting it into a hosted "
                "assistant gives",
                "  it to that provider.",
                "  This command sends nothing anywhere. With --out it writes " +
                ("the copy and its revision manifest." if manifest else "one local file.")]
        return "\n".join(out)


def export(client, note, day, copied, budget=BUDGET, vault=None, decision=None):
    return Export(read_note(client, note, vault), day, copied, client.who, budget, decision)


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def location(note):
    return digest(json.dumps([note.vault, note.path]).encode())


def revisions(made):
    """Only the lines that fit. No names, caller, paths or text from the note."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", made.note.checksum):
        raise ExportError("missing or invalid note revision")
    return json.dumps({
        "version": 1, "copy": made.digest, "location": location(made.note),
        "revision": made.note.checksum,
        "items": [{"line": line.number, "hash": digest(line.text.encode()), "kind": kind}
                  for kind, line in made.included],
    }, indent=2) + "\n"


def write(path, text):
    """A new file that only its owner reads, or nothing: never over an existing one."""
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ExportError("%s exists; nothing was written. Choose another name." % path) from None
    try:
        try:
            f = os.fdopen(handle, "wb")
        except BaseException:
            os.close(handle)
            raise
        with f:
            f.write(text.encode())
    except BaseException:
        os.unlink(path)
        raise


def day_of(text):
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            raise ValueError
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not a day, YYYY-MM-DD" % text) from None


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("note", help="the project note: its title, or its path in the vault")
    parser.add_argument("--vault", help="the vault that holds it, when several do")
    parser.add_argument("--decision", metavar="LINE_ID",
                        help="copy one line by its id, with the lines of the note tied to it")
    parser.add_argument("--on", type=day_of, metavar="DAY", help="what holds on this day; default today")
    parser.add_argument("--budget", type=int, default=BUDGET,
                        help="the most bytes the copy may be, %d to %d; default %d" % (*BUDGETS, BUDGET))
    parser.add_argument("--out", metavar="FILE", help="write the copy here, once you confirm it")
    parser.add_argument("--manifest", action="store_true",
                        help="also preview and, with --out, write FILE.revisions.json for compare.py")
    parser.add_argument("--approve", metavar="DIGEST",
                        help="with --out and without a question: write only a copy with this digest")
    parser.add_argument("--copied", type=day_of, metavar="DAY", help=argparse.SUPPRESS)
    parser.add_argument("--root", help="the Exograph root to read")
    parser.add_argument("--as", dest="who", metavar="IDENTITY", help="who reads, as for `exograph serve`")
    parser.add_argument("--for", dest="principal", metavar="PERSON", help="whom an agent reads for")
    parser.add_argument("--binary", help="exograph; default the one on PATH")
    parser.add_argument("--replay", action="store_true",
                        help="answer from the responses recorded on the fixture, instead of a root")
    parser.add_argument("--recorded", default=RESPONSES, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if (args.root is None) != args.replay:
        parser.error("give --root with --as, or --replay")
    if args.root and not args.who:
        parser.error("--root needs --as person:<name> or --as agent:<name>")
    if args.approve and not args.out:
        parser.error("--approve needs --out")
    return args


def main(argv=None, stdin=None, stdout=None, today=None):
    """0: shown, or written. 1: not written, by your answer or because nothing fits. 2: an error."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    args = arguments(argv)
    today = today or datetime.date.today().isoformat()

    def say(*lines):
        print(*lines, sep="\n", file=stdout, flush=True)

    try:
        sidecar = args.out + ".revisions.json" if args.manifest and args.out else None
        for path in (args.out, sidecar):
            if path and os.path.lexists(path):
                raise ExportError("%s exists; nothing was written. Choose another name." % path)
        if args.replay:
            client, close = Replay(args.recorded), None
        else:
            binary = args.binary or shutil.which("exograph")
            if not binary:
                raise ExportError("no exograph on PATH; give --binary")
            who = ["--as", args.who] + (["--for", args.principal] if args.principal else [])
            client = Session(binary, args.root, who)
            close = client.close
        try:
            made = export(client, args.note, args.on or today, args.copied or today, args.budget,
                          args.vault, args.decision)
        finally:
            if close:
                close()
        manifest = revisions(made) if args.manifest else None
        # The manifest includes the digest of the exact Markdown bytes.
        approval = digest(manifest.encode()) if manifest else made.digest
        if args.approve and args.approve != approval:
            say("Not written. What would be copied now is not what you approved:",
                "  approved  %s" % args.approve, "  now       %s" % approval,
                "Run it without --approve to see the copy as it is now.")
            return 1
        shown, hidden = visible(made.text)
        told, _ = visible(made.describe(args.manifest))
        say("PREVIEW. Nothing has been written, and nothing is sent.",
            "---------- the copy: %d of at most %d bytes ----------" % (made.bytes, made.budget),
            shown + "---------- end of the copy ----------", "", told, "")
        if hidden:
            say("The copy holds %d character%s that a terminal does not show, or obeys. Above, each "
                "is spelled \\u{...};" % (hidden, "" if hidden == 1 else "s"),
                "the file will hold them as the note does.", "")
        if manifest:
            say("---------- revision manifest ----------", manifest,
                "Keep this digest separately for compare.py.", "Digest of the pair: %s" % approval)
        else:
            say("Digest of the copy: %s" % approval)
        if not args.out:
            say("Nothing was written. To write exactly this text, add --out <file> and answer the "
                "question, or add --out <file> --approve %s" % approval)
            return 0
        if not args.approve:
            target = "%d bytes to %s" % (made.bytes, visible(args.out)[0])
            if sidecar:
                target += " and the manifest to %s" % visible(sidecar)[0]
            print('Type "export" to write these %s. Anything else cancels: '
                  % target, end="", file=stdout, flush=True)
            try:
                answer = stdin.readline()
            except KeyboardInterrupt:
                answer = ""
            if answer.strip() != "export":
                say("", "Cancelled. Nothing was written.")
                return 1
        if sidecar:
            write(sidecar, manifest)
        try:
            write(args.out, made.text)
        except BaseException:
            if sidecar:
                os.unlink(sidecar)
            raise
        if sidecar:
            say("Wrote the revision manifest to %s." % visible(sidecar)[0])
        say("Wrote %d bytes to %s." % (made.bytes, visible(args.out)[0]))
        return 0
    except Nothing as nothing:
        print("Nothing was written: %s." % visible(str(nothing))[0], file=sys.stderr)
        return 1
    except (ExportError, OSError, RuntimeError, LookupError, ValueError, TypeError) as error:
        print("context_export: %s" % visible(str(error))[0], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
