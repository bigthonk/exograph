"""Checks a draft of a decision record, previews the lines it would add and, only when
asked, writes them.

A draft is JSON (README.md has one). `check` reads the memory with `status`, `read`,
`search` and `links`, and never writes. It plans the `note_append` calls, and refuses the
draft, saying what to do instead, when

- a source it cites is not a source of that vault, or has no such place, or does not say
  the words quoted;
- a line it names is not in the note, or has been replaced since;
- a code anchor does not resolve, or names part of a commit id;
- a reason is anything but the words of a message it cites or the user's own input, or is
  put under a line it does not point at, or a guess is labelled as anything but a guess;
- the write would be refused for the note's path or a line's length.

`write` sends the planned calls. Nothing here edits or removes a line: a part whose words
changed becomes a `[supersedes]` line that points at the line it replaces.

Python 3.9 or later, standard library only.
"""
import datetime
import difflib
import json
import re

import record
from record import EDGES, Stop, says, words_in

CATEGORY = {"question": "question", "option": "alternative", "rejected": "rejected", "decision": "decision",
            "reason": "reason", "guess": "reason", "next": "next"}
FITS = {"question": ("question",), "option": ("alternative",), "rejected": ("rejected",),
        "decision": ("decision",), "reason": ("reason",), "guess": ("reason",), "next": ("next",)}
FIELDS = {"line": str, "key": str, "text": str, "provenance": str, "sources": list, "unsourced": str, "date": str,
          "quote": str, "rejected": bool, "about": str, "effective_from": str, "effective_to": str}
AT = re.compile(r"m[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}|p\.[0-9]+")              # the tool's schema: matched whole
LINE = re.compile(r"\^?[0-9a-f]{12}")                                         # the id of a line, as a draft gives it
CODE = re.compile(r"code://\S+")                                              # anything in a text that sets out to be a pin
COMMIT = re.compile(r"@([0-9a-f]{7,})")                                       # where an anchor's commit can start (4.3)
LINE_BYTES = 65536                                                            # the longest line `note_append` writes (3.1)
UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069\u200b\u2060\ufeff]")
STAMPED = len("@12345678 2026-12-23")                                         # what the server adds to (by:name) (4.2)


def pin_of(token):
    """The anchor in a token that starts code://, and the commit it names (contract 4.3):
    the commit is the run of hex digits after the last @ that at least 7 of them follow,
    and the anchor ends with that run. An @ earlier in the path is part of the path. With
    no such run the token names no commit, and (the token, None) comes back."""
    found = None
    for found in COMMIT.finditer(token):
        pass
    return (token[:found.end()], found.group(1)) if found else (token.rstrip(EDGES), None)


def a_place(text):
    """Whether `note_append` takes a text as where a line was said: one line of at most
    500 characters, without round or square brackets, and without the control, invisible
    and text-direction characters it writes into no line."""
    return isinstance(text, str) and 0 < len(text.strip()) <= 500 and not UNSAFE.search(text.strip()) \
        and not re.search(r"[()\[\]]", text)


def first_day(date):
    """A date of the contract's three forms as its first day, to put two in order."""
    return date + "-01-01"[len(date) - 4:]


def a_day(date):
    """Whether a date is of the contract's three forms and a day of the calendar, which is
    what the server asks of a date, of a period and of a day cited."""
    if not (isinstance(date, str) and DATE.fullmatch(date)):
        return False
    try:
        datetime.date.fromisoformat(first_day(date))
    except ValueError:
        return False
    return True


def plain(text):
    """A text as its words alone, to compare a reason with its quote."""
    return " ".join(words_in(text))


def in_own_words(text, quote):
    """Whether a reason's text is its quote, or with no quote is looked up itself."""
    return plain(quote or text) == plain(text)


NOT_TEXT = re.compile(r"\[\[[^\]]*#\^|#(?:stated|inferred|hunch)\b|\(by:|src:\[\[|\(unsourced - |[\r\n]"
                      r"|@effective|\([0-9]{4}(?:-[0-9]{2}){0,2}\)\s*$")     # @effective anywhere: the server refuses it so
DATE = re.compile(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?")     # the tool's schema: matched whole, ASCII digits


# ---- the draft's parts


def parts_of(draft, said, problem):
    """The parts of a draft in its own order, then what the user said directly."""
    items, keys = [], set()

    def add(role, part, key, direct=False):
        if not isinstance(part, dict):
            return problem(key, "is not an object", "Write it as {\"text\": ..., \"sources\": [...]}.")
        fields = dict(FIELDS, where=str) if direct else FIELDS
        wrong = sorted(k for k in part if k not in fields or not isinstance(part[k], fields[k]))
        if wrong:
            problem(key, "has fields this draft format does not know, or of the wrong kind: %s" % ", ".join(wrong),
                    "The fields of a part are: %s. \"sources\" is a list, \"rejected\" is true or false, and the "
                    "others are text." % ", ".join(sorted(FIELDS)))
            part = {k: v for k, v in part.items() if k not in wrong}
        key = part.get("key", key)
        if any(not isinstance(s, dict) or set(s) - {"title", "at"} or not isinstance(s.get("title"), str)
               or not s["title"].strip() or not isinstance(s.get("at", ""), str) for s in part.get("sources") or []):
            problem(key, "a source is {\"title\": ...} with, where it has one, the place as text: \"at\": \"m4\"",
                    "Write each source that way, with nothing else in it.")
            part = {k: v for k, v in part.items() if k != "sources"}
        if "line" in part and "text" not in part and set(part) - {"line", "key", "rejected", "about"}:
            problem(key, "names a line and gives no text, yet gives %s" % ", ".join(
                sorted(set(part) - {"line", "key", "rejected", "about"})),
                "A line that is there keeps the label, the date and the sources it has. Name it with \"line\" "
                "alone, or give \"text\" too, to replace it.")
            part = {k: v for k, v in part.items() if k in ("line", "key", "rejected", "about")}
        void = "line" in part and not LINE.fullmatch(part["line"])
        if void:        # only a part with no "line" at all asks for a new line
            problem(key, "\"line\": %r is not the id of a line" % part["line"],
                    "An id is ^ and 12 digits of 0-9 and a-f, as `show --draft` writes it. Leave \"line\" out to "
                    "write a new line.")
        if "quote" in part and not plain(part["quote"]):
            part = {k: v for k, v in part.items() if k != "quote"}      # a quote of no words quotes nothing
        if key in keys:
            problem(key, "the key %r is used twice" % key, "Give each part a key of its own.")
        keys.add(key)
        text, place = part.get("text"), part.get("where") if direct else part.get("unsourced")
        items.append({"key": key, "role": role, "direct": direct, "text": " ".join(text.split()) if isinstance(text, str) else None,
                      "label": part.get("provenance", "stated"), "sources": list(part.get("sources") or []),
                      "unsourced": place.strip() or place if isinstance(place, str) else place, "date": part.get("date"),
                      "quote": part.get("quote"), "line": None if void else (part.get("line") or "").lstrip("^") or None,
                      "about": part.get("about"), "points": [], "there": None, "named": None, "moved": False,
                      "effective": [part.get("effective_from"), part.get("effective_to")]
                      if "effective_from" in part or "effective_to" in part else None,
                      "raw": text if isinstance(text, str) else "", "void": void, "state": "there" if void else "new"})

    for name in ("options", "reasons", "guesses", "next"):
        if not isinstance(draft.get(name, []), list):
            problem(name, "is not a list", "Write it as a list of parts: [{\"text\": ..., \"sources\": [...]}].")
            draft = {k: v for k, v in draft.items() if k != name}
    if "question" in draft:
        add("question", draft["question"], "question")
    for n, part in enumerate(draft.get("options") or [], 1):
        add("rejected" if isinstance(part, dict) and part.get("rejected") else "option", part, "option-%d" % n)
    if "decision" in draft:
        add("decision", draft["decision"], "decision")
    for role, name in (("reason", "reasons"), ("guess", "guesses"), ("next", "next")):
        for n, part in enumerate(draft.get(name) or [], 1):
            add(role, part, "%s-%d" % (role, n))
    for n, part in enumerate(said, 1):
        add("reason", part, "said-%d" % n, direct=True)
    # What the user says about a reason of the draft corrects that reason: it takes the
    # reason's place, with the line it replaces and what it is about. The part's own
    # text is then not looked at: the user's words are the reason.
    for item in [i for i in items if i["direct"]]:
        old = next((i for i in items if not i["direct"] and i["role"] == "reason" and i["key"] == item["about"]), None)
        if old is None:
            continue
        if old["line"]:
            # The period the part gives is kept (the draft may have changed it); one the part
            # does not give is taken from the line, when the line is found.
            item.update(line=old["line"], about=old["about"], corrects=old["key"], effective=old["effective"])
            items.remove(old)
        else:
            if not old["void"]:
                problem(item["key"], "%s is not a line of the note, so there is nothing of it to correct" % old["key"],
                        "Leave that part out of the draft and pass the words for what it is about: "
                        "--reason %s=\"...\"." % (old["about"] or "decision"))
            item["about"] = old["about"]
    return items


def same(item, line):
    """Whether a line of the memory already says what a part says, with the same label and
    the same evidence."""
    if item["text"] is None:
        return True     # the part only names the line
    cited = [{"title": c["target"], **({"at": c["at"]} if "at" in c else {})} for c in line["cites"]]
    return (record.unpointed(record.body_of(line["text"])) == item["text"] and line["label"] == item["label"]
            and cited == item["sources"] and (line["unsourced"] or None) == (item["unsourced"] or None)
            and item["date"] in (None, line["date"]) and item["effective"] == line["effective"])


def span(places):
    if any(len(p) > 19 or p[1:] != str(int(p[1:])) for p in places):
        # Numbers too long to count with, or spelt with a zero in front (m01 is not m1): named as they are.
        return ", ".join(sorted(places, key=record.by_number)[:12]) + (" and others" if len(places) > 12 else "")
    numbers = sorted({int(p[1:]) for p in places})
    if not numbers:
        return "no numbered messages"
    if len(numbers) > 1 and numbers[-1] - numbers[0] == len(numbers) - 1:
        return "m%d to m%d" % (numbers[0], numbers[-1])
    if len(numbers) > 12:
        return "%d messages from m%d to m%d, with gaps" % (len(numbers), numbers[0], numbers[-1])
    return ", ".join("m%d" % n for n in numbers)


# ---- the check


class Check:
    def __init__(self, client, draft, said=()):
        self.client, self.memory, self.problems = client, record.Memory(client), []
        self.draft, self.vault, self.path = draft, draft.get("vault"), draft.get("note")
        self.unchecked, self.stale, self.repos, self.actor = [], [], None, "agent:unknown"
        self.unverified = []
        self.items = parts_of(draft, list(said), self.problem)
        self.by_key = {i["key"]: i for i in self.items}

    def problem(self, part, what, fix):
        self.problems.append({"part": part, "problem": what, "fix": fix})

    def run(self):
        me = self.client.must("status")["server"]
        self.actor = me["chain"][-1]
        if not isinstance(self.vault, str) or not isinstance(self.path, str) or not self.path.endswith(".md"):
            self.problem("note", "a draft names its vault and its note, a path that ends in .md",
                         "Vaults this identity writes to: %s." % ", ".join(me["write_vaults"]))
            return self.result(me, None, None)
        if self.vault not in me["write_vaults"]:
            self.problem("vault", "%s does not write to %s" % (" > ".join(me["chain"]), self.vault),
                         "It writes to: %s." % ", ".join(me["write_vaults"]))
            return self.result(me, None, None)
        names = self.path.split("/")
        if names[0].casefold() == "sources" or any(n[:1] in ("-", ".") or not n for n in names) or "\\" in self.path:
            self.problem("note", "%s is no place for a derived note" % self.path,
                         "Sources are not written to, and no file or directory name starts with a dot or a "
                         "hyphen (contract 4.1). Use a path like decisions/launch.md.")
            return self.result(me, None, None)
        note = self.memory.note(self.vault, self.path)
        if note and note["note"] != self.path:      # `read` takes a title where no path fits (3.2)
            self.problem("note", "%s has no note at %s: that is the title of %s" % (self.vault, self.path, note["note"]),
                         "Name the note by its path: \"note\": \"%s\"." % note["note"])
            return self.result(me, None, None)
        title = self.title(note)
        for item in self.items:
            self.place(item, note)
        self.tie(note)
        self.apart()
        for item in self.items:
            self.labelled(item)
            if item["state"] != "there":
                self.words(item, title)
                self.evidence(item)
            else:
                self.quoted(item)
        return self.result(me, note, title)

    def result(self, me, note, title):
        writing = [i for i in self.items if i["state"] != "there"]
        steps = {}
        for item in writing:
            steps.setdefault(self.level(item), []).append(item["key"])
        if any(len(step) > 50 for step in steps.values()):
            self.problem("draft", "one write would hold more than the 50 lines a call may add",
                         "Write the record in two drafts: the decision with some of its parts, then the rest.")
        return {"who": me["chain"], "vault": self.vault, "note": self.path, "title": title,
                "new_note": note is None, "checksum": note["checksum"] if note else None,
                "items": self.items, "steps": [steps[n] for n in sorted(steps)],
                "problems": self.problems, "missing": self.missing(), "unchecked": self.unchecked,
                "stale": self.stale, "guessed": self.guessed(), "unverified": self.unverified}

    def guessed(self):
        """The guesses that stand beside each line once this draft is written: a new one
        beside the line it is written for, and one that is in the note beside the very
        line it points at. A guess about a line stays with that line when another
        replaces it, whether this draft replaces it or it was replaced before."""
        out = {}
        for item in self.items:
            target = self.by_key.get(item["about"] or "decision") if item["role"] == "guess" else None
            if target is None:
                continue
            if item["state"] == "new":
                beside = True
            elif item["there"] is None or target["there"] is None or target["state"] == "replace":
                beside = False
            else:
                mine = self.memory.chain(self.memory.start(item["there"]))
                beside = any(self.memory.points_at(line, target["there"]) for line in mine)
            if beside:
                out.setdefault(target["key"], []).append(item["key"])
        return out

    def title(self, note):
        given = self.draft.get("title")
        if note:
            if not note["title"]:
                self.problem("title", "%s has no title to point at" % self.path, "Give the note a title first.")
            elif given not in (None, note["title"]):
                self.problem("title", "%s is titled %r, not %r" % (self.path, note["title"], given),
                             "Use that title, or leave the title out.")
            elif (self.memory.source(self.vault, note["title"]) or {}).get("note") != note["note"]:
                self.problem("title", "the title %r, as read from the file, does not lead back to %s"
                             % (note["title"], self.path),
                             "A pointer names its note by title, so a line written here would point nowhere. "
                             "Give the note a title of its own, on one line.")
            return note["title"]
        if not isinstance(given, str) or not given.strip() or "]" in given or "#" in given:
            self.problem("title", "a new note needs a title, without ] or #", "Add \"title\" to the draft.")
            return None
        other = self.memory.source(self.vault, given)
        if other:
            self.problem("title", "%s already has a note titled %r: %s" % (self.vault, given, other["note"]),
                         "Add to that note (\"note\": \"%s\"), or choose another title: a pointer names its note by title."
                         % other["note"])
        return given

    # ---- where each part is: a new line, a line that is there, or one to replace

    def place(self, item, note):
        lines = note["lines"] if note else []
        if item["void"]:
            return      # it named a line by something that is no id: reported, and nothing is planned for it
        if item["line"]:
            there = note["by_id"].get(item["line"]) if note else None
            if there is None:
                fits = [l for l in lines if not l["replaced_by"]
                        and self.memory.start(l)["category"] in FITS[item["role"]]]
                self.problem(item["key"], "no line ^%s in %s" % (item["line"], self.path),
                             "Its %s that nothing has replaced: %s." % (
                                 " and ".join("[%s] lines" % c for c in FITS[item["role"]]),
                                 "; ".join("^%s %s" % (l["line_id"], l["words"]) for l in fits) or "none")
                             if note else "%s has no such note yet. Leave out \"line\" to write a new line." % self.vault)
                item["state"] = "there"     # nothing to plan for a line that cannot be found
                return
            item["there"] = item["named"] = there
            if item.get("corrects") and item["effective"] is None:
                item["effective"] = there["effective"]      # said again, for the period the line holds for
            first = self.memory.start(there)
            if first["category"] not in FITS[item["role"]]:
                self.problem(item["key"], "^%s is a [%s] line, and this part is %s" % (
                    item["line"], first["category"], "a rejected option" if item["role"] == "rejected" else "the " + item["role"]),
                    "Name a %s. What an option is, open or turned down, is set by its first line: say what "
                    "changed in the words of the line that replaces it."
                    % " or ".join("[%s] line" % c for c in FITS[item["role"]]))
                item["state"] = "there"
            elif there["replaced_by"]:
                now = [l for l in self.memory.chain(there) if not l["replaced_by"]]
                here = all((l["vault"], l["note"]) == (there["vault"], there["note"]) for l in now)
                if len(now) == 1 and here and item["text"] is not None and same(item, now[0]):
                    # This very correction is in already: a write that stopped half-way, or the draft again.
                    item["there"], item["moved"] = now[0], True
                elif not here:
                    # A line of another note cannot stand for a part of this draft: a pointer to it
                    # would be written with this note's title, and name no line.
                    self.problem(item["key"], "^%s has been replaced since this draft was made, in another note" % item["line"],
                                 "It was replaced by: %s. A draft holds the lines of one note, so this record cannot "
                                 "be edited as one." % "; ".join(
                                     "^%s (%s line %d) %s" % (l["line_id"], l["note"], l["line"], l["words"]) for l in now))
                else:
                    self.problem(item["key"], "^%s has been replaced since this draft was made" % item["line"],
                                 "It was replaced by: %s. Export the record again and edit that." % "; ".join(
                                     "^%s (line %d) %s" % (l["line_id"], l["line"], l["words"]) for l in now))
                item["state"] = "there"
            else:
                item["state"] = "there" if same(item, there) else "replace"
            return
        if item["text"] is None:
            self.problem(item["key"], "has neither text nor a line",
                         "Give \"text\" for a new line, or \"line\": \"^<id>\" for one that is there.")
            item["state"] = "there"
            return
        if item["role"] in ("reason", "guess"):
            return      # which line it is depends on the line it is about: see motive()
        for line in lines:      # written before, by a run that stopped half-way or by anyone
            if line["category"] == CATEGORY[item["role"]] and same(item, line):
                item["state"] = "there"
                if not line["replaced_by"]:
                    item["there"] = item["named"] = line
                    return
                now = [l for l in self.memory.chain(line) if not l["replaced_by"]]
                self.problem(item["key"], "these words are in %s already, at line %d, and were replaced since"
                             % (self.path, line["line"]),
                             "It was replaced by: %s. Export the record again and edit that. A line written again "
                             "as it was would share the id of the old one." % "; ".join(
                                 "^%s (line %d) %s" % (l["line_id"], l["line"], l["words"]) for l in now))
                return

    def apart(self):
        """A part found in the note by its words alone is that line only if nothing says
        it belongs elsewhere. Identical lines share an id, so the same words cannot be
        written again as a line of another record: they are said otherwise, or the line
        is named, to share it."""
        decision = self.by_key.get("decision")
        if decision is None or decision["role"] != "decision":
            return
        # One line is one part: two parts that replace the same line would leave two latest versions of it.
        seen = {}
        for item in self.items:
            if item["there"] is None:
                continue
            first = seen.setdefault(item["there"]["line_id"], item)
            if first is not item:
                self.problem(item["key"], "%s and %s are the same line, ^%s" % (first["key"], item["key"], item["there"]["line_id"]),
                             "A line is one part of a draft. Keep one of the two; for a second line, leave \"line\" "
                             "out and say it in words of its own.")
        # Nor are two lines to be written the same line: identical lines share an id (4.4), whatever part each is.
        planned = {}
        for item in self.items:
            if item["state"] == "there" or item["text"] is None:
                continue
            first = planned.setdefault(as_written(dict({"date": self.memory.today}, **observation(item, {}, "")), self.actor), item)
            if first is not item:
                self.problem(item["key"], "%s and %s would be one and the same line" % (first["key"], item["key"]),
                             "Lines that are the same to the letter share an id, and are one line to whatever points "
                             "at them. Say the second in words of its own, or leave it out.")
        # A decision has one question. A new one beside it would make a record no draft can hold.
        question = next((i for i in self.items if i["role"] == "question"), None)     # whatever key it was given
        if question and question["state"] == "new" and decision["line"] and decision["there"] is not None:
            asked = [self.memory.start(l) for v in self.memory.chain(self.memory.start(decision["there"]))
                     for l in self.memory.tied(v)]
            asked = [l for l in asked if l["category"] == "question"]
            if asked:
                now = [l for l in self.memory.chain(asked[0]) if not l["replaced_by"]] or asked
                self.problem(question["key"], "the decision has a question already, at line %d: %s" % (now[0]["line"], now[0]["words"]),
                             "To ask it otherwise, name that line and change its text: \"line\": \"^%s\"." % now[0]["line_id"])
        found = [i for i in self.items if i["there"] is not None and not i["line"] and i["state"] == "there"]
        fix = ("Say it in words of its own, for this record. Or, to add to the record that line is in, name it: "
               "\"line\": \"^%s\".")
        if decision in found:
            new = [i["key"] for i in self.items if i["role"] in ("question", "option", "rejected") and i["state"] == "new"]
            if new:     # a write that stopped half-way leaves no decision without the lines it points at
                there = decision["there"]
                self.problem("decision", "line %d of %s says this already, as the decision of a record without %s"
                             % (there["line"], self.path, ", ".join(new)), fix % there["line_id"])
            return
        if decision["state"] != "new":
            return      # a line the draft named: what is not tied to it is reported by tie()
        for item in found:
            if item["role"] not in ("question", "option", "rejected", "next"):
                continue
            there = item["there"]
            theirs = [l for l in self.memory.tied(there) if self.memory.start(l)["category"] == "decision"]
            if theirs:
                self.problem(item["key"], "line %d of %s says this already, in the record of another decision: %s"
                             % (there["line"], self.path, theirs[0]["words"]), fix % there["line_id"])

    # ---- which line points at which

    def tie(self, note):
        decision = self.by_key.get("decision")
        if decision is None or decision["role"] != "decision":
            self.problem("decision", "a draft names the decision its parts belong to",
                         "Give \"decision\": its text and sources for a new record, or {\"line\": \"^<id>\"} "
                         "for a record that is there.")
            return
        ties = []
        for item in self.items:
            if item["role"] in ("question", "option", "rejected"):
                ties.append((decision, item))
            elif item["role"] in ("reason", "guess", "next"):
                about = item["about"] or "decision"
                target = self.by_key.get(about)
                allowed = ("decision",) if item["role"] == "next" else ("decision", "option", "rejected")
                if target is None or target["role"] not in allowed:
                    self.problem(item["key"], "\"about\": %r names no part that a %s can belong to" % (about, item["role"]),
                                 "It can be about: %s." % ", ".join(
                                     i["key"] for i in self.items if i["role"] in allowed))
                elif item["role"] == "next" or self.motive(item, target, note):
                    ties.append((item, target))
        for holder, target in ties:
            if holder["state"] == "new":
                holder["points"].append(target["key"])
            elif target["state"] == "new":
                target["points"].append(holder["key"])      # a line that is there cannot gain a pointer
            elif holder["there"] and target["there"] and not self.tied(holder["there"], target["there"]):
                self.problem(holder["key"], "nothing ties ^%s to ^%s, and neither is a new line"
                             % (holder["there"]["line_id"], target["there"]["line_id"]),
                             "No line is ever edited, so a pointer needs a new line: write one of the two "
                             "parts again in words of its own, without \"line\".")

    def motive(self, item, target, note):
        """Places a reason or guess by the line it is about, and says whether to tie it.

        A reason is the reason of the very line it points at. One the draft names by id
        must point at the line the draft puts it under. One whose words changed together
        with that line's is a new line, for the new version: the old reason stays as it
        was, with the old line. One that keeps its words and changes its date, its label
        or its sources is corrected where it is, and stays with the line it was given
        for. And a reason is in the note already only if a line with its words points at
        that very line."""
        if item["line"] and item["there"] is None or target["state"] == "there" and target["there"] is None:
            return False    # one of the two could not be placed, and that is reported already
        if item["there"] is not None:
            mine = self.memory.chain(self.memory.start(item["there"]))
            # The line the draft named, and the line that stands for it if its correction is in already.
            theirs = [t for t in (target["named"], target["there"]) if t is not None and target["state"] != "new"]
            if not any(self.memory.points_at(l, t) for l in mine for t in theirs):
                about = [t for l in mine for t in self.memory.tied(l) if self.memory.points_at(l, t)]
                what = "; ".join("^%s (line %d) %s" % (t["line_id"], t["line"], t["words"]) for t in about) or "no line"
                self.problem(item["key"], "^%s is not about the line this draft puts it under" % item["there"]["line_id"],
                             "It points at %s, and a reason stays with the line it was given for. If whoever decided "
                             "gives it for this one too, write it as a new %s: leave out \"line\"." % (what, item["role"]))
                return False
            if item["state"] != "replace" or not (target["state"] == "replace" or target["moved"]):
                return True
            if plain(record.unpointed(record.body_of(item["there"]["text"]))) == plain(item["text"]):
                item["elsewhere"] = True
                return False    # the same words, whatever their case and stops: a correction of that reason,
                #                 which says nothing for the new line. Given again, it is a part with no "line"
            item["state"], item["there"] = "new", None      # changed together with its line
        if target["state"] == "there" and item["text"] is not None:
            for line in note["lines"] if note else []:
                if line["category"] == "reason" and same(item, line) and self.memory.points_at(line, target["there"]):
                    item["state"] = "there"
                    if not line["replaced_by"]:
                        item["there"] = line
                        return True
                    now = [l for l in self.memory.chain(line) if not l["replaced_by"]]
                    self.problem(item["key"], "these words are in %s already, at line %d, and were replaced since"
                                 % (self.path, line["line"]),
                                 "It was replaced by: %s. Export the record again and edit that. A line written again "
                                 "as it was would share the id of the old one." % "; ".join(
                                     "^%s (line %d) %s" % (l["line_id"], l["line"], l["words"]) for l in now))
                    return False
        return True

    def tied(self, a, b):
        first, second = self.memory.start(a), self.memory.start(b)
        others = {record.key_of(l) for l in self.memory.chain(second)}
        return any(record.key_of(t) in others for l in self.memory.chain(first) for t in self.memory.tied(l))

    def level(self, item, seen=()):
        """The write a part goes in: after every line it points at."""
        if item["state"] == "there" or item["key"] in seen:
            return 0
        return 1 + max([self.level(self.by_key[k], seen + (item["key"],)) for k in item["points"]] + [0])

    # ---- the words and the evidence of each line to be written

    def labelled(self, item):
        """A reason is stated and a guess is not, whether the line is new or in the note
        already. A part named by its line alone is whatever that line is."""
        key, there = item["key"], item["there"]
        only_named = item["text"] is None and there is not None
        label = there["label"] if only_named else item["label"]
        if item["text"] is None and there is None:
            return
        if item["role"] == "reason" and label != "stated":
            self.problem(key, "a reason is stated, by whoever decided; this one is %s"
                         % ("labelled %s" % label if label else "not labelled"),
                         "Move it to \"guesses\". It is then written and shown as a guess, never as the reason.")
        if item["role"] == "guess" and label not in ("inferred", "hunch") and not (only_named and label is None):
            self.problem(key, "a guess is labelled as one, and this one is %s" % label,
                         "Give \"provenance\": \"inferred\" if you worked it out from a source or from code, "
                         "\"hunch\" otherwise. Repeating a guess does not make it stated.")
        if item["role"] == "reason" and label == "stated" and there is not None and item["state"] == "there":
            # In the note already, so not checked as a new line is. It is still read as the reader reads it.
            lacks = record.not_borne_out(self.memory.entry(there, set(), reasons=False))
            if lacks:
                self.problem(key, "^%s says it is stated, and is not borne out: %s" % (there["line_id"], lacks),
                             "A record does not give it as the reason. Leave it out of the draft: the line stays "
                             "in the note. If whoever decided gives the reason, write it as a new one, in the words "
                             "of the message that says it, or pass --reason.")
        if there is not None and item["state"] == "there":
            # Nothing is written for this line. What it rests on is still said, when it is gone.
            for c in self.memory.entry(there, set(), reasons=False)["cites"]:
                place = "%s %s" % (c["target"], c.get("at"))
                if not c["resolved"]:
                    self.stale.append("%s: line %d cites %s, which %s does not have any more" % (key, there["line"], c["target"], self.vault))
                elif not c["source"]:
                    self.stale.append("%s: line %d cites %s, which is a derived note and no source" % (key, there["line"], c["target"]))
                elif c.get("twice"):
                    self.stale.append("%s: line %d cites %s, a number that more than one message of %s has"
                                      % (key, there["line"], place, c["target"]))
                elif not c["says"] and (c.get("at") or "").startswith("m"):
                    self.stale.append("%s: line %d cites %s, a message %s does not have" % (key, there["line"], place, c["target"]))
            self.stale += ["%s: line %d is pinned to %s, which cannot be compared here" % (key, there["line"], p["anchor"])
                           for p in there["pins"] if p["drift"] == "unresolved"]

    def words(self, item, title):
        key, text = item["key"], item["text"]
        if text and "@effective" in text:
            self.problem(key, "the text holds @effective, which the server takes from the fields of a call and from no text",
                         "Give a period with \"effective_from\" and \"effective_to\". The server refuses the word in a "
                         "text wherever it stands, so say it another way there.")
        elif text and "@effective" in observation(item, dict.fromkeys(item["points"], "0" * 12), title or "")["text"]:
            # The server is sent the text with its pointers, and a pointer names the note by its title.
            self.problem(key, "a pointer of this line would hold @effective, from the note's title %r" % (title,),
                         "The server refuses a text that holds the word, and a pointer is part of the text: no line "
                         "can point into a note with that title. Keep the record in a note with another title.")
        elif not text or NOT_TEXT.search(text) or UNSAFE.search(item["raw"].strip()):
            self.problem(key, "the text must be one line, without pointers, labels, stamps, citations or a closing date",
                         "Name other lines with \"line\" and \"about\", sources with \"sources\" and the day with "
                         "\"date\": the tool writes the pointers and the server the rest.")
        elif len(observation(item, dict.fromkeys(item["points"], "0" * 12), title or "")["text"]) > 2000:
            self.problem(key, "the line's text%s is longer than the 2,000 characters it may have"
                         % (", with its %d pointers," % len(item["points"]) if item["points"] else ""),
                         "Shorten the text, or tie fewer parts to it.")
        if len(item["sources"]) > 20 or len(item["sources"]) != len({json.dumps(s, sort_keys=True) for s in item["sources"]}):
            self.problem(key, "a line cites at most 20 sources, none twice at the same place", "Cite each place once.")
        # The stamp adds the author's id and the day to what as_written shows, and a line
        # with no date of its own closes with the day in place of the word "today".
        whole = as_written(observation(item, dict.fromkeys(item["points"], "0" * 12), title or ""), self.actor)
        if text and len(whole.encode("utf-8", "replace")) + STAMPED + (0 if item["date"] else 5) > LINE_BYTES:
            self.problem(key, "the line would be longer than the %d bytes a line may have" % LINE_BYTES,
                         "Shorten what it says, or where it was said.")
        if item["label"] not in record.LABELS:
            self.problem(key, "the label %r is none of stated, inferred, hunch" % (item["label"],), "Use one of the three.")
        start, end = item["effective"] or (None, None)
        if item["effective"] and not (a_day(start) and (end is None or a_day(end) and first_day(end) > first_day(start))):
            self.problem(key, "the period %r to %r is not one a line can hold for" % (start, end),
                         "Give \"effective_from\" as YYYY, YYYY-MM or YYYY-MM-DD and, if the period ends, a later "
                         "\"effective_to\", which is the first day it no longer holds. Each is a day of the calendar.")
        if item["date"] is not None and not (isinstance(item["date"], str) and DATE.fullmatch(item["date"])):
            self.problem(key, "the date %r is not YYYY, YYYY-MM or YYYY-MM-DD" % (item["date"],), "Write it that way.")
        elif item["date"] is not None and not a_day(item["date"]):
            self.problem(key, "the date %r is no day of the calendar" % (item["date"],),
                         "Give the day it was said. The server refuses a day that does not exist.")

    def quoted(self, item):
        """A part that is in the note as it is, and still gives a quote: the quote must be
        at the place the line cites."""
        if item["there"] is not None and item["text"] is not None and item["quote"]:
            if not item["sources"]:
                self.problem(item["key"], "a quote needs a source, and the place in it, to be looked up",
                             "This line cites no source. Leave the quote out.")
            for source in item["sources"]:
                self.source(item, source)

    def evidence(self, item):
        key, anchors = item["key"], [pin_of(token) for token in CODE.findall(item["text"] or "")]
        for anchor, commit in anchors:      # whoever gave the line: a pin is checked as a pin
            if commit is None or len(commit) not in (40, 64):
                self.problem(key, "the pin %s does not name its whole commit" % anchor,
                             "Write all 40 or 64 digits of the commit: a line is pinned to one revision.")
                continue
            ok, body = self.client.call("read", anchor=anchor)
            if not ok:
                if self.repos is None:
                    self.repos = self.client.must("status", verbosity="detailed")["repos"]
                self.problem(key, "the anchor %s does not resolve: %s" % (anchor, body["error"]["message"]),
                             "Pin to a path and a commit this root has. Indexed here: %s." % (
                                 "; ".join("%s at %s" % (r["repo"], r.get("indexed", "no commit yet")) for r in self.repos)
                                 or "no repository"))
            elif body["loc"].get("commit") != commit:
                self.problem(key, "the anchor %s was read at commit %s, which is not the commit it names"
                             % (anchor, body["loc"].get("commit")), "Write the whole id of that commit.")
        if item["direct"]:
            if not a_place(item["unsourced"]):
                self.problem(key, "what the user said directly needs where and when they said it, in one line of at "
                                  "most 500 characters without brackets",
                             "Pass it with --said, for example --said \"call with Alice, 2026-12-02\".")
            return
        if item["role"] == "reason" and item["unsourced"]:
            if item["line"]:    # a reason the user gave before, changed in the draft
                self.problem(key, "a reason with no source is taken only from the user's own input, not from a draft",
                             "To correct this reason, leave the part as it was exported and pass the words whoever "
                             "decided gives now: --reason %s=\"...\" --said \"where and when\"." % key)
                return
            self.problem(key, "a reason with no source is taken only from the user's own input, not from a draft",
                         "Ask whoever decided, and pass their words: --reason %s=\"...\" --said \"where and when\". "
                         "If nobody says, leave the reason out: it then reads as not recorded."
                         % (item["about"] or "decision"))
            return
        if item["role"] == "reason" and not (item["sources"] and all(s.get("at") for s in item["sources"])):
            self.problem(key, "a reason from a source cites the message that gives it",
                         "Give \"sources\" with the place (\"at\": \"m4\"). If no source gives the reason, ask and "
                         "pass --reason, or leave it out.")
            return
        if item["role"] == "reason" and item["text"] and not in_own_words(item["text"], item["quote"]):
            self.problem(key, "a reason is written in the words of whoever gave it, and this text is not its quote",
                         "Write the reason as the words quoted, or a part of them: %r. A summary in your own words "
                         "is yours: move it to \"guesses\" with \"provenance\": \"inferred\"." % item["quote"])
            return
        if item["unsourced"] and (item["role"] != "decision" or item["sources"]):
            self.problem(key, "only a decision, or a reason the user gives directly, goes in on someone's word, "
                              "and then with no source beside it",
                         "Cite the source that says it, or leave the line out.")
            return
        if item["unsourced"] and not a_place(item["unsourced"]):
            self.problem(key, "where and when a decision was said is one line of at most 500 characters, without brackets",
                         "Write it like \"unsourced\": \"call with Alice, 2026-12-02\".")
            return
        if item["unsourced"] and item["label"] != "stated":
            self.problem(key, "what someone said directly is stated; this line is labelled %s" % item["label"],
                         "A line taken on its owner's word is \"stated\". What you worked out or suspect needs a "
                         "source or a pin, and is no decision.")
            return
        if not (item["sources"] or item["unsourced"] or anchors):
            self.problem(key, "nothing supports this line",
                         "Cite a source (\"sources\": [{\"title\": ..., \"at\": \"m2\"}]) or pin it to code with a "
                         "code:// anchor in the text. If nothing supports it, leave it out.")
            return
        if item["quote"] and not item["sources"]:
            self.problem(key, "a quote needs a source, and the place in it, to be looked up",
                         "Cite the source the words are from, or leave the quote out.")
        for source in item["sources"]:
            self.source(item, source)

    def source(self, item, source):
        key = item["key"]
        if not isinstance(source, dict) or not isinstance(source.get("title"), str) or set(source) - {"title", "at"}:
            return self.problem(key, "a source is {\"title\": ..., \"at\": ...}", "Write it that way.")
        title, at = source["title"], source.get("at")
        # A reason is in the words of whoever gave it, so its own text is looked up.
        quote = item["quote"] or (item["text"] if item["role"] == "reason" else None)
        found = self.memory.source(self.vault, title)
        if found is None:
            ok, body = self.client.call("read", note=title)
            if ok and body["loc"]["vault"] != self.vault:
                return self.problem(key, "%r is in %s, not in %s" % (title, body["loc"]["vault"], self.vault),
                                    "A line cites sources of its own vault. Write the record in %s, or put the "
                                    "source under sources/ in %s first." % (body["loc"]["vault"], self.vault))
            near = self.near(title)
            return self.problem(key, "%s has no source %r" % (self.vault, title),
                                "Sources there that share its words: %s." % "; ".join(near) if near else
                                "No source there shares its words. Put the file under sources/ first, or leave "
                                "the line out.")
        if not found["note"].startswith("sources/"):
            cited = sorted({s["target"] for line in found["lines"] for s in line["sources"]})
            return self.problem(key, "%r is a derived note (%s), not a source" % (title, found["note"]),
                                "A derived note is someone's reading, not evidence. " + (
                                    "Cite what its lines cite: %s." % "; ".join(cited) if cited else
                                    "Its lines cite no source either."))
        holders = [place for place, said in sorted(found["places"].items(), key=lambda p: record.by_number(p[0]))
                   if quote and says(said, quote)]
        if at is not None and not (isinstance(at, str) and AT.fullmatch(at) and (at[0] in "mp" or a_day(at))):
            return self.problem(key, "the place %r is not a message (m4), a day (2026-12-01) or a page (p.12)" % (at,),
                                "Cite a message of %s: it has %s." % (title, span(found["places"])))
        if at is not None and not at.startswith("m"):
            if item["role"] == "reason" or quote:
                return self.problem(key, "words quoted from %s %s cannot be looked up: this example opens only "
                                    "numbered messages" % (title, at),
                                    "Cite the message that has the words: %s has %s." % (title, span(found["places"])))
            # A day or a page: this example cannot look there. A citation the line already
            # had is carried over as it is. One this draft brings is not written by it.
            self.unchecked.append("%s: %s %s" % (key, title, at))
            carried = item["there"] is not None and any(
                (c["target"], c.get("at")) == (title, at) for c in item["there"]["cites"])
            if not carried:
                self.unverified.append("%s: %s %s" % (key, title, at))
            return None
        if at is not None and at in found["repeated"]:
            return self.problem(key, "%s has more than one message numbered %s" % (title, at),
                                "A citation of it names neither. Number the messages of the source apart first, "
                                "then cite the one that says it.")
        if at is not None and at not in found["places"]:
            return self.problem(key, "%s has no %s" % (title, at), "It has %s.%s" % (
                span(found["places"]), " The words quoted are at %s." % ", ".join(holders) if holders else ""))
        if quote and at is None:
            return self.problem(key, "a quote needs the place it is at", "The words are at %s: cite it with \"at\"."
                                % ", ".join(holders) if holders else "No message of %s has those words." % title)
        if quote and not says(found["places"][at], quote):
            return self.problem(key, "%s %s does not say %r" % (title, at, quote), "It says: %s %s" % (
                found["places"][at], "The words are at %s." % ", ".join(holders) if holders else
                "No message of %s has those words: quote what was said, or leave the line out." % title))
        return None

    def near(self, title):
        """Sources of the vault that share words with a title nothing has."""
        ok, body = self.client.call("search", query=title, scope=["notes"], vault=[self.vault],
                                    path="sources/**", limit=20)
        paths = sorted({h["loc"]["note"] for h in body.get("hits") or []}) if ok else []
        found = [self.memory.source(self.vault, path) for path in paths[:10]]
        found = [s for s in found if s and s["note"].startswith("sources/")]
        # The nearest spelling first, whatever rank the search gave.
        found.sort(key=lambda s: -difflib.SequenceMatcher(None, title.lower(), (s["title"] or s["note"]).lower()).ratio())
        return ["%r (%s)" % (s["title"], s["note"]) if s["title"] else s["note"] for s in found[:3]]

    # ---- what stays unknown

    def missing(self):
        """The decision and the rejected options that will have no stated reason of their
        own. That is not a fault of the draft: an unstated motive stays unknown."""
        out = []
        for item in self.items:
            if item["role"] not in ("decision", "rejected"):
                continue
            about = [i for i in self.items if i["role"] == "reason" and (i["about"] or "decision") == item["key"]
                     and not i.get("elsewhere")]
            if item["state"] == "there":
                # The reasons that point at this very line and that this draft leaves as
                # they are, and those about to be written: a reason this draft replaces
                # is what its replacement is, and that may be a guess.
                replaced = {i["there"]["line_id"] for i in self.items if i["state"] == "replace"}
                kept = [part for part in (self.memory.entry(item["there"], set())["reasons"] if item["there"] else [])
                        if any(e["line_id"] not in replaced for e in part["now"])]
                given = kept + [i for i in about if i["state"] != "there"]
            else:
                # A new line, or one that replaces another: only a new reason points at it.
                given = [i for i in about if i["state"] == "new"]
            if not given:
                out.append(item["key"])
        return out


def check(client, draft, said=()):
    """The plan for a draft, and what is wrong with it. Reads, and never writes.

    `said` is what the user said directly, as explicit input and not as part of the
    draft: [{"about": "decision", "text": ..., "where": ..., "date": ...}]."""
    if not isinstance(draft, dict):
        raise Stop("a draft is a JSON object")
    try:
        json.dumps([draft, list(said)], ensure_ascii=False).encode("utf-8")
    except (UnicodeError, TypeError, ValueError):
        raise Stop("the draft holds text that is not Unicode, or something that is not JSON") from None
    return Check(client, draft, said).run()


# ---- the lines


def observation(item, ids, title):
    """One `note_append` observation. `ids` holds the id of each line written so far."""
    replaced = [item["there"]["line_id"]] if item["state"] == "replace" else []
    pointers = replaced + [ids.get(k, "<id of %s>" % k) for k in item["points"]]
    out = {"category": "supersedes" if replaced else CATEGORY[item["role"]],
           "text": " ".join([item["text"]] + ["[[%s#^%s]]" % (title, p) for p in pointers]),
           "provenance": item["label"]}
    if item["unsourced"]:
        out["unsourced"] = item["unsourced"]
    else:
        out["sources"] = item["sources"]
    if item["date"]:
        out["date"] = item["date"]
    if item.get("effective"):
        out["effective_from"] = item["effective"][0]
        if item["effective"][1]:
            out["effective_to"] = item["effective"][1]
    return out


def as_written(obs, actor):
    """An observation as contract 4.2 writes it, but for the id and the day in its stamp."""
    def at(place):
        return " %s" % place if place.startswith("p.") else " @%s" % place
    proof = "".join(" src:[[%s]]%s" % (s["title"], at(s["at"]) if s.get("at") else "") for s in obs.get("sources", []))
    if "unsourced" in obs:
        proof = " (unsourced - owner fiat, %s)" % obs["unsourced"]
    period = ""
    if obs.get("effective_from"):
        period = "@effective[%s,%s) " % (obs["effective_from"], obs["effective_to"]) if obs.get("effective_to") \
            else "@effective:%s " % obs["effective_from"]
    return "- [%s] %s%s #%s (by:%s)%s (%s)" % (obs["category"], period, obs["text"], obs["provenance"],
                                             actor.split(":")[1], proof, obs.get("date", "today"))


def render(checked, memory=None):
    """The preview as text: every line that would be written, what stays unknown, and what
    was refused."""
    who, by_key = " > ".join(checked["who"]), {i["key"]: i for i in checked["items"]}
    ids = {i["key"]: i["there"]["line_id"] for i in checked["items"] if i["state"] == "there" and i["there"]}
    out = ["Preview for %s. Nothing is added to the vault." % who]
    if checked["problems"]:
        out += ["", "Refused: %d thing%s in this draft cannot be supported." % (
            len(checked["problems"]), "" if len(checked["problems"]) == 1 else "s")]
        for p in checked["problems"]:
            out += ["  %s: %s" % (p["part"], p["problem"]), "      %s" % p["fix"]]
        if checked["stale"]:
            out += ["", "In the note already, with a reference to look at again:"]
            out += ["  " + line for line in checked["stale"]]
        return "\n".join(out)
    out.append("%s %s, %s" % (checked["vault"], checked["note"], "a new note titled %r" % checked["title"]
                              if checked["new_note"] else "titled %r" % checked["title"]))
    if checked["steps"]:
        out += ["", "The lines, as they will be in the file but for the author's id and the day in the stamp. "
                    "<id of ...> is the id of a line an earlier write of these adds."]
    for n, step in enumerate(checked["steps"], 1):
        out += ["", "Write %d of %d" % (n, len(checked["steps"]))]
        for key in step:
            item = by_key[key]
            out.append("  " + as_written(observation(item, ids, checked["title"]), checked["who"][-1]))
            if item["state"] == "replace":
                out.append("      replaces line %d: %s" % (item["there"]["line"], item["there"]["words"]))
            for source in item["sources"]:
                found = memory.source(checked["vault"], source["title"]) if memory else None
                if found and source.get("at") in found["places"]:
                    out.append("      %s says: %s" % (source["at"], found["places"][source["at"]]))
            if item["direct"]:
                out.append("      the user's own words, given to this tool directly")
    if not checked["steps"]:
        out += ["", "Every line of this draft is in the note already. There is nothing to write."]
    there = [i for i in checked["items"] if i["state"] == "there" and i["there"]]
    if there and checked["steps"]:
        out += ["", "In the note already, and left as they are:"]
        out += ["  line %d ^%s %s" % (i["there"]["line"], i["there"]["line_id"], i["there"]["words"]) for i in there]
    if checked["missing"]:
        out += ["", "No reason is recorded, as a line of its own, for:"]
        for key in checked["missing"]:
            item = by_key[key]
            guessed = checked["guessed"].get(key, [])
            what = "the decision" if key == "decision" else "turning down %r" % (item["text"] or item["there"]["words"])
            if item["state"] == "replace":
                what += " (a reason given for the line it replaces stays with that line)"
            if guessed:
                what += " (%s is written as a guess, not as the reason)" % ", ".join(guessed)
            out.append("  " + what)
        out += ["If whoever decided gave a reason, pass their words: --reason %s=\"...\" --said \"where and when\"."
                % checked["missing"][0],
                "If not, leave it: it reads as not recorded, and nobody's guess becomes the reason."]
    if checked["unchecked"]:
        out += ["", "Cited by date or page, which this example cannot look up: %s" % "; ".join(checked["unchecked"])]
    if checked["unverified"]:
        out += ["Of these, new in this draft, which --write therefore refuses: %s" % "; ".join(checked["unverified"]),
                "Cite the numbered message that says it, which can be looked up."]
    if checked["stale"]:
        out += ["", "In the note already, with a reference to look at again. Nothing here rewrites these lines:"]
        out += ["  " + line for line in checked["stale"]]
    return "\n".join(out)


# ---- the write


def write(client, checked, model=None):
    """Sends the planned calls. Refuses a draft with problems, and a session that was not
    opened to write. Returns the lines written, by the key of their part."""
    if checked["problems"]:
        raise Stop("the draft was refused: %s" % "; ".join(p["problem"] for p in checked["problems"]))
    if checked["unverified"]:
        raise Stop("the draft cites by day or page, which could not be looked up: %s. Cite the numbered message "
                   "that says it" % "; ".join(checked["unverified"]))
    by_key = {i["key"]: i for i in checked["items"]}
    ids = {i["key"]: i["there"]["line_id"] for i in checked["items"] if i["state"] == "there" and i["there"]}
    checksum, written = checked["checksum"], []
    for n, step in enumerate(checked["steps"], 1):
        args = {"vault": checked["vault"], "note": checked["note"],
                "observations": [observation(by_key[key], ids, checked["title"]) for key in step]}
        if checksum:
            args["expected_checksum"] = checksum
        else:
            args.update(title=checked["title"], type="decision")
        if model:
            args["model"] = model
        ok, body = client.call("note_append", **args)
        if not ok:
            raise Stop("write %d of %d was refused: %s. %s" % (
                n, len(checked["steps"]), body["error"]["message"],
                "Nothing was written." if not written else "The %d lines of the earlier writes are in the note. "
                "Run the preview again: it finds them and plans only the rest." % len(written)))
        checksum = body["checksum"]
        for key, line in zip(step, body["written"]):
            ids[key] = line["line_id"]
            written.append({"key": key, "line": line["line"], "line_id": line["line_id"]})
    return {"vault": checked["vault"], "note": checked["note"], "checksum": checksum, "written": written}
