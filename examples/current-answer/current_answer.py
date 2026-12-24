#!/usr/bin/env python3
"""Which recorded decision holds on a date, and the exact lines that say so.

    python3 examples/current-answer/current_answer.py --replay "support rota" --on 2026-12-10
    python3 examples/current-answer/current_answer.py --root <root> --as person:<you> "support rota"

A client of Exograph's `search`, `read` and `links`; it writes nothing and changes no
default. README.md says what each state means. Python standard library only.
"""

import argparse
import datetime
import functools
import hashlib
import itertools
import json
import os
import re
import shutil
import sys
import time
import unicodedata

from tool_client import Replay, Session

PAGE = 50          # hits per page: detailed hits of long lines stay under the answer cap
MAX_PAGES = 20     # pages read of one search
NOTE_LINES = 400   # lines per page of a note read whole; fewer when they are long
MAX_LINES = 200    # observation lines read for one answer
MAX_SAME = 50      # notes of one name
MAX_PROBES = 8    # searches for other spellings of the words, before all is searched for in every one
MAX_QUERY = 4096   # bytes of a query that the server takes
RETRY_WAITS = (0.5, 1, 2, 4)   # the original's index follows a write within about 5 seconds
SETTLE = 7   # seconds; the original server looks for edited files 5 at most after it finished what it did last

STATES = {
    "current": "One recorded line that was stated, or endorsed by a human, holds.",
    "disputed": "More than one line holds. Each is shown; none is chosen.",
    "previous": "Nothing holds on this date but for endorsements. Earlier lines are below.",
    "unknown": "No answer can be given from the record.",
}
REASONS = {
    "contradiction": "a line explicitly contradicts another",
    "open_objection": "an objection to an earlier line was never settled",
    "no_replacement": "several lines hold and none replaces the others",
    "no_evidence": "nothing matches",
    "no_vault": "this caller can read no such vault; check --as and --vault",
    "leads_only": "what matches is no answer by itself; it is listed as leads",
    "unconfirmed": "but for endorsements, no line that was stated, or endorsed by a human, holds on that day",
    "unconfirmed_replacement": "a line that counts was replaced only by one that was not stated, or endorsed by a human",
    "indirect": "one line that was stated, or endorsed by a human, holds, but it does not match, "
                "and what ties it to a match is too little to answer by, "
                "such as an objection, an inference, a planned change or an endorsement that is over",
    "undated": "a line that bears on the answer does not say when it holds",
    "not_yet": "but for endorsements, no line that was found holds on that day, and at least one starts later",
    "same_name": "several notes have this name; choose one with --vault or its path",
    "no_such_project": "no readable note has this name",
    "damaged_text": "what was read or named has U+FFFD, which can stand for bytes that are not UTF-8",
    "incomplete": "not everything could be read and checked; a narrower question may do",
}

DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"


class Moved(Exception):
    """The notes or the index changed between two calls. Or perhaps not: then `why` is the error to
    end with, if it is still so when the question was asked again."""
    def __init__(self, what, why=None):
        super().__init__(what)
        self.why = why


class DamagedText(Exception):
    """The server gave U+FFFD. It does so for bytes that are not UTF-8, and finds notes by such names."""


class ToolError(Exception):
    def __init__(self, tool, body):
        self.code = body["error"]["code"]
        self.body = body
        super().__init__("%s: %s: %s" % (tool, self.code, body["error"]["message"]))


def first_day(date):
    """`2026` and `2026-12` start on their first day (contract 4.2)."""
    return (date + "-01-01")[:10] if len(date) == 4 else (date + "-01")[:10]


def writes_end(quote):
    """Whether a line gives its own end date: True or False, or None where only the server can
    tell. It looks for @effective tokens outside links and anchors, and the last one counts
    (contract 4.2). So only two cases are plain: no token with a range at all, and just one
    token, where `note_append` puts it, directly after the category."""
    if "@effective[" not in quote:
        return False
    token = re.match(r"\s*- \[[\w-]+\] @effective\[(%s),[ \t]*(%s)?\)" % (DATE, DATE), quote)
    if not token or quote.count("@effective") > 1:
        return None
    try:
        for date in filter(None, token.groups()):
            datetime.date.fromisoformat(first_day(date))
    except ValueError:
        return None
    return bool(token[2])


def odd(row):
    """True for a line with a space or control character that programs do not agree on."""
    return any(c not in " \t" and (c.isspace() or unicodedata.category(c) == "Cc") for c in row)


def title_in(text, whole, name):
    """A note's title as the server reads it (contract 4.1): `title` in the frontmatter, else
    the first heading, else the file `name`. None if `text`, its first lines, does not settle
    it, or holds YAML or Markdown that this does not read."""
    rows = [row.removesuffix("\r") for row in text.split("\n")]
    end = -1
    if rows[0].lstrip("\ufeff").rstrip() == "---":
        end = next((n for n, row in enumerate(rows) if n and row.rstrip() in ("---", "...")), -1)
        if end < 0 and not whole or any(map(odd, [rows[0].lstrip("\ufeff")] + rows[1:end + 1])):
            return None
    keys = [n for n in range(1, end) if re.match(r"(?![ \t])[\"']?\s*title\s*[\"']?\s*:", rows[n])]
    if keys:
        after = keys[0] + 1   # a value goes on over blank and indented lines
        while after < end and (not rows[after].strip() or rows[after][0] in " \t"):
            after += 1
        value = " ".join(" ".join(rows[keys[0]:after]).split())
        found = re.match(r"""title: (?:"([^"\\]+)"|'((?:[^'\\]|'')+)'(?!')|([^\s"'#&*!|>\[{~-](?:(?! #).)*)$)""", value)
        if len(keys) > 1 or not found or value.lower() == "title: null" or rows[keys[0]].strip() == "title:":
            return None
        return next(g for g in found.groups() if g).replace("''", "'" if found[2] else "''").strip() or None
    for row in rows[end + 1:]:
        if row.strip()[:1] in ("#", "`", "~") and odd(row) or re.match(r"\s*(?:```|~~~)", row):
            return None
        found = re.match(r"\s{0,3}#{1,6}[ \t]+(.*?)[ \t]*$", row)
        heading = found and re.sub(r"(?:^| )#+$", "", found[1]).rstrip(" \t")   # hashes may close it
        if heading:
            return heading
    return name if whole else None


def said(obs):
    """What the server says of a line, but for its place and write, and for all of an anchor
    but its text and drift. It is the same wherever in its note the line is written."""
    return (obs["category"], obs["provenance"], obs["author"], obs.get("written"), obs.get("unsourced"),
            obs.get("valid"), obs.get("superseded_by"), obs["pointers"], obs["sources"],
            [(a["anchor"], a["drift"]) for a in obs["anchors"]])


NOWAY = 9   # after every way to find a note by a name
SPACE = "".join(c for c in map(chr, range(0x3001)) if c.isspace() and c not in "\x1c\x1d\x1e\x1f")   # to the server
# The pairs that Python's case mappings do not join, and the letters that got another case in
# Unicode 16 or 17, which this Python or the server may not know yet.
FOLDED = {"\u1fd3": "\u0390", "\u1fe3": "\u03b0", "\ufb05": "\ufb06"}
LATE = "[\u019b\u0264\u1c89\u1c8a\ua7cb-\ua7cf\ua7d2-\ua7d5\ua7da-\ua7dc\U00010d50-\U00010d85\U00016ea0-\U00016ed3]"


MARKER = "[%s]*- " % SPACE   # of a list item, as an observation or a relation is
OBSERVED = MARKER + r"\[(?!(?:x|X|-)\])(?=[^\]]*[^\]%s])[^\]]*\] .*[^%s]" % (SPACE, SPACE)   # but not a checkbox


def fold(text):
    """`text` without case, one character for one as the server compares it: `ß` is not `ss`."""
    if text.isascii():
        return text.lower()
    return "".join(FOLDED.get(c) or next((x for x in (c.casefold(), c.lower()) if len(x) == 1), c) for c in text)


def uncased(text):
    """True if `text` holds a letter whose other case is not sure: this Python does not know it,
    or the server may not."""
    return bool(re.search(LATE, text)) or any(unicodedata.category(c) == "Cn" for c in text)


@functools.lru_cache(None)
def spellings():
    """The letters that the search takes for one, by what they fold to."""
    out = {}
    for c in map(chr, range(0x20000)):   # none beyond has another case
        out.setdefault(fold(c), []).append(c)
    return out


def one_of(letters):
    return "[%s]" % "".join(letters) if len(letters) > 1 else re.escape(letters[0])


def any_spelling(word):
    """A regular expression for each letter of the word, in all its spellings."""
    return [one_of(spellings().get(fold(c), [c])) for c in word]


def kept_apart(c):
    """The spellings of the letter `c` that a `words` search can miss when asked for `c`. Its
    index knows less of case than its comparison: two spellings surely share an entry only if
    they have one lower case, and were letters already in the old Unicode that such an index has.
    It finds each letter in the spelling asked for, but not a sign that has case, such as `ⓐ`."""
    def entry(x):
        old, new = unicodedata.ucd_3_2_0.category(x), unicodedata.category(x)
        return x.lower() if old == new and x.isalpha() else None
    same = spellings().get(fold(c), [c])
    return [x for x in same if len(same) > 1 and (entry(x) is None or entry(x) != entry(c))
            and (x != c or not c.isalpha())]


ONCE_MARKS = "\u19b0-\u19c0\u19c8\u19c9\u1cf2\u1cf3"   # letters that older versions of Unicode, as in the index, had as marks


def other_spellings(words):
    """Regular expressions, as few as the limit on a query allows, for the words with a letter in
    a spelling that a `words` search can miss."""
    found = {}   # in order, without repeats
    for word in words:
        letters = any_spelling(word)
        for at, c in enumerate(word):
            if kept_apart(c):
                found["".join(letters[:at] + [one_of(kept_apart(c))] + letters[at + 1:])] = True
        # The server may take a sign such as `🅰` or a mark for a letter, and ask its index, which does not.
        rest = re.sub("[%s]" % ONCE_MARKS, "\u0301", word)
        if not any(map(str.isalnum, rest)) and any(unicodedata.category(c)[0] == "M" or unicodedata.category(c) == "So" for c in rest):
            found["".join(letters)] = True
    out = []
    for one in found:
        if out and len(("%s|%s" % (out[-1], one)).encode()) <= MAX_QUERY:
            out[-1] += "|" + one
        else:
            out.append(one)
    return out


def anchors_in(row):
    """Where the server can read a code:// anchor, at most one span for each run of characters
    without a space, and whether it surely does. An anchor ends with the last commit after an `@`
    in the run, and is none if that is too long, after a letter, or if a part of its path is empty."""
    for run in re.finditer("[^%s]+" % SPACE, row):
        first = run[0].find("code://")
        commits = list(re.finditer("@([0-9a-f]{7,})", run[0][first:])) if first >= 0 else []
        if commits:
            place, commit = run[0][first:][:commits[-1].start()], commits[-1][1]
            sure = (re.fullmatch(r"code://[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", place)
                    and len(commit) <= 64 and re.fullmatch(r"|[^A-Za-z0-9\x80-\U0010ffff]", run[0][:first][-1:]))
            yield run.start() + first, run.start() + first + commits[-1].end(), bool(sure)


def links_of(row):
    """Each link of a line that the server reads as one: its name, its line id or None, whether it
    is a citation, and whether all this is sure. The text after a bar is no part of the target. A
    link without a name is none, nor is one that an anchor overlaps."""
    anchors, at = list(anchors_in(row)), 0
    for link in re.finditer(r"\[\[([^\[\]]+)\]\]", row):
        while at < len(anchors) and anchors[at][1] <= link.start():
            at += 1
        over = [sure for start, _, sure in itertools.takewhile(lambda x: x[0] < link.end(), anchors[at:at + len(link[0])])]
        target = re.fullmatch(r"(.*?)(?:#\^([0-9a-f]{12}))?", link[1].split("|")[0].strip(SPACE), re.DOTALL)
        before = row[max(0, link.start() - 5):link.start()]
        cites = bool(re.search("(?<![A-Za-z0-9_])src:$", before))
        # after a letter `src:` is none, and which characters are letters depends on the Unicode version
        doubtful = bool(over) or cites and not before[:-4].isascii()
        if target[1].strip(SPACE) and not any(over):
            yield target[1].strip(SPACE), target[2], cites, not doubtful


def plain_pointers(row):
    """The name and line id of what a line that is no observation replaces or contradicts: of its
    first link, unless that is a citation, and of the next too if it is not sure which is first."""
    if re.match(MARKER + r"(?:supersedes|contradicts) \[\[[^\[\]]+\]\]", row):
        for name, at, cites, sure in links_of(row):
            if not (cites and sure):
                yield name, at
            if sure:
                return


ENDS = ".,;:?!…–—。，、；：？！؟،؛"   # what ends a word of a sentence, or a part of the sentence
QUOTES = "\"'`“”„‘’‚«»‹›"
CLOSES = {"(": ")", "[": "]", "{": "}", "（": "）", "「": "」"}
OPENS = {close: open_ for open_, close in CLOSES.items()}


def pairs(word, open_, close):
    """The place of each opening bracket of one kind, and that of the one that closes it."""
    waiting, found = [], {}
    for at, c in enumerate(word):
        if c == open_:
            waiting.append(at)
        elif c == close and waiting:
            found[waiting.pop()] = at
    return found


def bare(word):
    """A word without the punctuation that a sentence puts around it, which is how the server
    looks for it in notes (contract 3.1). The dot of `.env` and the brackets of `f()` stay."""
    while word:
        first, last, end = word[0], word[-1], len(word) - 1
        if end not in pairs(word, OPENS[last], last).values() if last in OPENS else last in ENDS + QUOTES:
            word = word[:-1]
        elif pairs(word, first, CLOSES[first]).get(0, end) == end if first in CLOSES else first in QUOTES + "¿¡":
            word = word[1:]
        else:
            break
    return word


def written(query):
    """The words of a query as they are written: whitespace and control characters separate them."""
    return "".join(" " if unicodedata.category(c) == "Cc" else c for c in query).split()


def words_of(query):
    """The words of a query without the punctuation of a sentence, unless there is nothing else
    (contract 3.1)."""
    return [w for w in map(bare, written(query)) if w] or written(query)


def key_of(loc):
    return "%s:%s#^%s" % (loc["vault"], loc["note"], loc["line_id"])


def line_id(text):
    """The id of a note line: a hash of it without its marker (contract 4.4)."""
    return hashlib.sha256(re.sub("^" + MARKER, "", text).rstrip(SPACE).encode()).hexdigest()[:12]


def note_of(loc):
    return "%s:%s" % (loc["vault"], loc["note"])


def locations(body):
    """Every place in a note that an answer names, however deep."""
    if isinstance(body, dict):
        if "note" in body and "checksum" in body:
            yield body
        body = list(body.values())
    for part in body if isinstance(body, list) else []:
        yield from locations(part)


def ends_of(edge):
    """A link from one place to another: a line, or a note as a whole."""
    return edge["name"], *((key_of(x) if "line_id" in x else note_of(x), *x.get("lines", [])[:1]) for x in (edge["from"], edge["to"]))


def cut(part):
    """Whether anything in a part of an answer was cut short, however deep (contract 3.2)."""
    return '"cut": true' in json.dumps(part)


def cut_short(body):
    """Whether anything but the text of a hit was: `matches` sees when that is not whole."""
    hits = [{k: v for k, v in hit.items() if k not in ("text", "cut")} for hit in body.get("hits") or []]
    return cut([hits, {**body, "hits": None}])


def places(locs):
    """The lines, each with its place: two that are equal are two."""
    return tuple((key_of(loc), loc["lines"][0]) for loc in locs or [])


def each_once(locs):
    """`locs` without repeats: links name the ends of a line written twice more than once."""
    first = {}
    for loc in locs:
        first.setdefault(key_of(loc) if "line_id" in loc else note_of(loc), loc)
    return list(first.values())


def within(loc):
    """The note, or a directory above it, as the `path` of a search, which takes 64 segments
    and 1,024 characters (contract 3.1). Its hits can be of other notes too."""
    parts = loc["note"].split("/")[:64]
    while len("/".join(parts)) > 1024:
        parts.pop()
    return "/".join(parts)


def once(rule):
    """Works a rule out once per line, the newest lines first. What a line is depends on what
    replaced or endorsed it, along very many paths and deeper than Python's call stack."""
    known = rule.__name__

    @functools.wraps(rule)
    def remembered(self, line):
        todo, begun = [line], set()
        while todo:
            at = todo[-1]
            newer = [] if (known, at.key) in self.known else [
                x for x in self.reader.read_all(at.replaced_by + at.endorsed_by)
                if (known, x.key) not in self.known]
            begun.add(at.key)
            if any(x.key in begun for x in newer):   # no line can come after itself
                raise Moved(at.key)
            todo += newer
            if not newer:
                todo.pop()
                if (known, at.key) not in self.known:
                    self.known[known, at.key] = rule(self, at)
        return self.known[known, line.key]
    return remembered


class Line:
    """One observation line, read exactly, with the lines that point at it or it at."""

    def __init__(self, obs, quote, edges):
        self.obs = obs
        self.quote = quote
        self.key = key_of(obs["loc"])
        self.source_notes = []
        # The links leave out a citation of a line (`#^`) that its file does not hold.
        self.cites_line = any(at and cites for _, at, cites, _ in links_of(quote))
        out = {"supersedes": [], "contradicts": [], "endorses": []}
        into = {"supersedes": [], "contradicts": [], "endorses": []}
        self.edges = {ends_of(edge) for edge in edges if "line_id" in edge["from"]}
        self.about_by_text = False   # another line than an observation replaces or contradicts it
        for edge in edges:
            if "line_id" not in edge["from"]:
                self.about_by_text |= edge["name"] in ("supersedes", "contradicts")
            elif edge["name"] == "src":
                if key_of(edge["from"]) == self.key:
                    self.source_notes.append(edge["to"])
            elif edge["name"] in out and "lines" in edge["from"] and "lines" in edge["to"]:
                if key_of(edge["from"]) == self.key:
                    out[edge["name"]].append(edge["to"])
                else:
                    into[edge["name"]].append(edge["from"])
        self.source_notes = each_once(self.source_notes)
        self.replaces, self.contradicts = each_once(out["supersedes"]), each_once(out["contradicts"])
        self.endorses = each_once(out["endorses"])
        self.replaced_by = each_once(obs.get("superseded_by") or [])
        self.into = into
        self.contradicted_by, self.endorsed_by = each_once(into["contradicts"]), each_once(into["endorses"])
        valid = obs.get("valid") or {}
        self.start = valid.get("from")
        # A replacement without a date of its own starts when it was written, for the server
        # closes the replaced line on that day (contract 4.4). No other line does: an undated
        # endorsement confirms nothing, and an undated objection leaves the matter open.
        if self.start is None and self.replaces and obs.get("written"):
            self.start = first_day(obs["written"])
        self.end = valid.get("to")
        self.end_written = writes_end(quote)
        # The line and its links tell the same story twice; both must be whole. (Links name
        # each target once, however often the line does.)
        self.edges_agree = (
            set(places(obs.get("superseded_by"))) == set(places(into["supersedes"]))
            and {(p["type"], p["line_id"]) for p in obs["pointers"] if p["resolved"]}
            == {(name, x["line_id"]) for name, ends in out.items() for x in ends}
            and (self.cites_line or any(x["resolved"] for x in obs["sources"]) == bool(self.source_notes)))

    def started(self, on):
        return self.start is not None and self.start <= on


class Reader:
    """Reads lines once each, and notices when a note changes on the way."""

    def __init__(self, client, beside=None):
        self.client = client
        self.lines = {}
        self.too_long = set()
        self.titles = {}
        self.known_as = {}
        self.words_in_titles = {}
        self.full = False
        self.strict = True   # takes no answer with U+FFFD
        self.followed = set()   # the lines that led on to all they point at
        self.vaults = None
        # What one reader learns of a note can bear on the answer of another `beside` it.
        for shared in ("checksums", "notes", "seen", "replaced_in_search", "told", "observed", "texts", "written_titles", "headings", "asked",
                       "unread", "replaced", "links", "by_text", "ids", "read_as", "damaged"):
            setattr(self, shared, getattr(beside, shared) if beside else {})

    def ask(self, tool, args):
        """Asks the server, and keeps all lines it gives: what was read counts against an answer,
        whatever it was read for. Nothing is made of an answer that was cut short. It could have
        held anything, so until its note is read whole in smaller parts no answer is sure."""
        ok, body = self.client.call(tool, args)
        self.asked[len(self.asked)] = tool
        if self.strict and "\ufffd" in json.dumps([args.get("note"), body], ensure_ascii=False):
            raise DamagedText(tool)
        for loc in locations(body):
            self.same(loc)
        if cut_short(body):
            self.unread[note_of(body["loc"]) if "loc" in body else len(self.asked)] = True
            return ok, body
        for hit in body.get("hits") or []:
            if "line_id" in hit["loc"]:
                self.tell_replaced(hit["loc"], hit["loc"]["lines"][0], hit.get("superseded_by"))
        for obs in (body.get("lines") or []) + [hit["line"] for hit in body.get("hits") or [] if "line" in hit]:
            self.observed[id(obs)] = obs   # each, for the server can tell two things of a line
            self.tell_replaced(obs["loc"], obs["loc"]["lines"][0], obs.get("superseded_by"))
        for edge in body.get("edges") or []:
            if "line_id" in edge["from"]:
                self.links[json.dumps(edge, sort_keys=True)] = edge
            elif "line_id" in edge["to"] and edge["name"] in ("supersedes", "contradicts"):
                self.by_text[key_of(edge["to"])] = True   # another line than an observation does
        if "text" in body and (body["loc"].get("lines") or [1])[0] == 1:   # whatever it was read for
            stem = body["loc"]["note"].rsplit("/", 1)[-1].removesuffix(".md")
            title = title_in(body["text"], "lines" not in args and not body.get("truncated", True), stem)
            if title is not None:
                self.headings[note_of(body["loc"])] = title
        if "text" in body and not body["loc"]["note"].startswith("sources/"):   # where no line is a relation
            self.keep_text(body)
        return ok, body

    def keep_text(self, body):
        """The rows of a note with a pointer, and which of its lines the server says are replaced."""
        loc, rows = body["loc"], body["text"].split("\n")
        self.texts.setdefault(note_of(loc), {}).update((row, loc) for row in rows if "#^" in row)
        replaced = {line["line"]: line["by"] for line in body.get("superseded") or []}
        first, last = loc.get("lines") or [1, len(rows)]
        if (len(replaced) != len(body.get("superseded") or [])   # one list for a line, and no other row can have one
                or any(not first <= at <= min(last, first + len(rows) - 1) or not re.match(OBSERVED, rows[at - first]) for at in replaced)):
            raise Moved(note_of(loc))
        for at, row in enumerate(rows, first):
            if re.match(MARKER, row):
                key = key_of({**loc, "line_id": line_id(row)})
                if self.ids.setdefault((note_of(loc), at), key) != key:
                    raise Moved(key)
                self.tell_replaced(loc, at, replaced.get(at))

    def tell_replaced(self, loc, at, by):
        """The line `at` of a note is replaced by these, in this order, and by no other."""
        self.replaced[note_of(loc), at, places(by)] = True

    def call(self, tool, args):
        ok, body = self.ask(tool, args)
        if not ok:
            raise ToolError(tool, body)
        return body

    def known(self, tool, args):
        """A call that follows from an earlier answer: what that named must still be there."""
        name = args.get("note", "")
        try:
            return self.call(tool, args)
        except ToolError as error:
            if error.code in ("not_found", "ambiguous"):
                raise self.gone(name or tool, error) from error
            if error.code in ("not_indexed", "cursor_expired"):
                raise Moved(name or tool) from error
            if error.code == "invalid_argument" and "lines" in args:
                # The note no longer has the lines, or another note is read by its name. If the lines are
                # still refused when the question was asked again, the tool's error says why.
                raise Moved(name, error) from error
            raise

    def gone(self, name, error):
        """What to raise if the server does not read the note `name` by its path. It looks for a path
        first: the name, or else the name with `.md` after it. Only then for a title. So the note is
        gone. But it reads no name with a backslash as a path, and the original trims a name: such a
        name can fail with nothing changed, and then `error` says what is wrong."""
        return Moved(name, error if name != name.strip(SPACE) or "\\" in name else None)

    def read_of(self, loc, **args):
        """A read of the note at `loc`, and of no other that the server finds by its path."""
        body = self.known("read", {"vault": loc["vault"], "note": loc["note"], "verbosity": "detailed", **args})
        if body["loc"]["note"] != loc["note"]:
            raise self.gone(loc["note"], LookupError(
                "the server reads the name %r as the note %r" % (loc["note"], body["loc"]["note"])))
        return body

    def same(self, loc):
        if "line_id" in loc and "lines" in loc:
            self.seen[key_of(loc), loc["lines"][0]] = loc
        known = self.checksums.setdefault(note_of(loc), loc["checksum"])
        if known != loc["checksum"]:
            raise Moved(note_of(loc))

    def pages(self, tool, args, field):
        """Every item, and whether that is all of them."""
        items = []
        for _ in range(MAX_PAGES):
            body = (self.known if "note" in args or "cursor" in args else self.call)(tool, args)
            items += [] if cut_short(body) else body.get(field) or []
            if tool == "search":
                self.vaults = body.get("vaults")
                found = {note_of(loc) for hit in body.get("hits") or [] for loc in locations(hit.get("loc"))}
                if self.strict and found and found & self.damaged_titles(args.get("vault")):
                    raise DamagedText(args["query"])
            if cut_short(body) or body.get("partial") or body.get("unindexed"):
                return items, False
            if not body["more"]:
                return items, True
            args = {**args, "cursor": body["cursor"]}
        return items, False

    def search(self, query, where, on=None):
        if len(query.encode()) > MAX_QUERY:
            self.full = True
            return []
        args = {"query": query, "scope": ["notes"], "limit": PAGE, "verbosity": "detailed", **where}
        if on:
            args["as_of"] = on
        hits, whole = self.pages("search", args, "hits")
        self.full |= not whole
        for hit in hits:
            if "line_id" in hit["loc"]:
                key, line = key_of(hit["loc"]), hit["line"]
                by = {key_of(loc) for loc in hit.get("superseded_by") or []}
                if (self.replaced_in_search.setdefault(key, by) != by
                        or key in self.lines and (said(self.lines[key].obs) != said(line)
                                                  or by != set(map(key_of, self.lines[key].replaced_by)))
                        or said(self.told.setdefault(key, line)) != said(line)
                        or hit["by"] != {k: line["author"][k] for k in hit["by"]}):
                    raise Moved(key)
        return hits

    def find(self, query, where, on, note=None):
        """Every line that can match, and those the server says hold on the day `on`, of all notes
        or just of `note`, for a path is matched as a pattern and finds others too. A `words`
        search can miss a line for how a word is spelled in it. So if any text has such a
        spelling, all is searched for in `regex` mode, which looks into every note, without the
        index: then all lines are found by one rule, whatever their spelling."""
        def hits(*asked):
            return [h for h in self.search(*asked) if note in (None, note_of(h["loc"]))]
        words, regex = words_of(query), {**where, "mode": "regex", "case_sensitive": True}
        if words != written(query):   # the original server would look for them with their punctuation
            query = " ".join(words)
        if uncased(query):   # nor can its other spelling be looked for
            self.full = True
        every = "|".join("".join(any_spelling(word)) for word in words)
        if len(every.encode()) > MAX_QUERY:   # too long to ask
            self.full = True
            return [], []
        probes = other_spellings(words)
        if len(probes) > MAX_PROBES or any(hits(one, regex) for one in probes):
            query, where = every, regex
        return hits(query, where), hits(query, where, on)

    def damaged_titles(self, vaults):
        """The notes with U+FFFD in their title as the server has it. A hit can be there for its note's title and
        does not show it, and the text of the note can have the character as an escape. If the server does not
        give all of them, none is told and no answer is sure."""
        key = json.dumps(vaults)
        if key not in self.damaged:
            other = Reader(self.client)
            other.strict = False   # the lines with the character that it is shown too bear on nothing
            hits = other.search("\ufffd", {"mode": "regex", "case_sensitive": True, **({"vault": vaults} if vaults else {})})
            titled = [h["loc"] for h in hits if "lines" not in h["loc"]]
            self.damaged[key] = set() if other.full else set(map(note_of, titled)), other.full
            for loc in titled:   # as it was in the hits before
                self.same(loc)
        self.full |= self.damaged[key][1]
        return self.damaged[key][0]

    def line(self, loc):
        """The line at `loc`, or None past the limit on lines."""
        key = key_of(loc)
        if key in self.lines:
            return self.lines[key]
        if len(self.lines) >= MAX_LINES or key in self.too_long:
            self.full = True
            return None
        target = {"vault": loc["vault"], "note": loc["note"]}
        body = self.read_of(loc, lines=loc["lines"])
        edges, whole = self.pages("links", {
            **target, "line_id": loc["line_id"], "kind": ["relation"], "limit": PAGE}, "edges")
        self.full |= not whole
        quote = body["text"].removesuffix("\n").removesuffix("\r")
        found = [o for o in body.get("lines") or [] if key_of(o["loc"]) == key]
        if cut(body):   # more of it than fits in an answer
            self.too_long.add(key)
            self.full = True
            return None
        if (body["truncated"] or len(found) != 1
                or not body["loc"]["lines"] == found[0]["loc"]["lines"] == loc["lines"]
                or not re.match(MARKER, quote) or line_id(quote) != loc["line_id"]):
            raise Moved(key)
        if key in self.told and said(self.told[key]) != said(found[0]):
            raise Moved(key)
        line = Line(found[0], quote, edges)
        self.full |= line.about_by_text   # nobody can be said to have stated that
        if whole and not line.edges_agree:
            raise Moved(key)
        # it must be as another reader found it, and a copy of it can have other space at its ends
        for what, now in (((key, loc["lines"][0]), quote), (key, (said(found[0]), edges))):
            if whole and self.read_as.setdefault(what, now) != now:
                raise Moved(key)
        by = {key_of(x) for x in line.replaced_by}
        if self.replaced_in_search.get(key, by) != by:
            raise Moved(key)
        for ends in (line.replaces, line.contradicts, line.endorses):
            for pointer in line.obs["pointers"]:   # two notes can hold the same line
                same_id = [x for x in ends if x["line_id"] == pointer["line_id"]]
                names = {p["target"] for p in line.obs["pointers"] if p["line_id"] == pointer["line_id"]}
                if same_id and len(names) > len(same_id) and not self.named(pointer["target"], same_id):
                    self.full = True
        self.lines[key] = line
        return line

    def whole(self, loc):
        """The text and the observation lines of a note by line number, or None if cut short."""
        if note_of(loc) in self.notes:
            self.full |= self.notes[note_of(loc)] is None
            return self.notes[note_of(loc)]
        text, found, size, args = "", {}, NOTE_LINES, {}
        self.notes[note_of(loc)] = None
        for _ in range(MAX_PAGES):
            body = self.read_of(loc, **args, max_lines=size)
            if cut(body) and size > 1:   # too much for one answer
                size //= 2
                continue
            text += body["text"]
            found.update((o["loc"]["lines"][0], o) for o in body.get("lines") or [])
            if cut(body):
                break
            if not body["truncated"]:
                if "sha256:" + hashlib.sha256(text.encode()).hexdigest() != loc["checksum"]:
                    raise Moved(note_of(loc))
                rows = {at: row.removesuffix("\r") for at, row in enumerate(text.split("\n"), 1)}
                self.notes[note_of(loc)] = rows, found
                self.unread.pop(note_of(loc), None)
                return self.notes[note_of(loc)]
            args["lines"] = body["next"]
        self.full = True
        return None

    def places(self, line):
        """(line number, exact text) wherever the line is written. The lines of a note that
        are equal but for space at their ends share an id, and what is said of one is said
        of each (contract 4.4), but a link to the line names only the first of them."""
        rows, found = self.whole(line.obs["loc"]) or ({}, {})
        return [(at, rows.get(at, "")) for at, o in sorted(found.items()) if key_of(o["loc"]) == line.key]

    def check_whole(self):
        """What was read line by line must be in the notes read whole, just as it was."""
        for note in filter(None, self.notes.values()):
            rows, found = note
            for at, o in found.items():
                line, row = self.lines.get(key_of(o["loc"])), rows.get(at, "")
                if (not re.match(MARKER, row) or line_id(row) != o["loc"]["line_id"]
                        or line and said(o) != said(line.obs)):
                    raise Moved(key_of(o["loc"]))
        for key, line in self.lines.items():
            note = self.notes.get(note_of(line.obs["loc"]))
            if note and note[0].get(line.obs["loc"]["lines"][0]) != line.quote:
                raise Moved(key)
        for (name, at), key in self.known_places().items():
            note = self.notes.get(name)
            if note and (at not in note[1] or key_of(note[1][at]["loc"]) != key):
                raise Moved(key)

    def check_ends(self):
        """What one line is said to point at must say the same of that line, and what points
        at it in a search hit or a note read whole must be among what its links name."""
        while not self.full:   # else some links may be missing
            asked, by_id = len(self.asked), {}
            for line in self.lines.values():
                by_id.setdefault((line.obs["loc"]["vault"], line.obs["loc"]["line_id"]), []).append(line)
            rows = [(row, loc) for text in self.texts.values() for row, loc in text.items()]
            for o in list(self.observed.values()):
                for pointer in o["pointers"]:
                    for line in by_id.get((o["loc"]["vault"], pointer["line_id"]), []):
                        if not pointer["resolved"]:   # its name can be too new for the server to know
                            self.full |= self.misled(pointer, o["loc"]["vault"], [], {line.obs["loc"]["note"]: line.obs["loc"]})
                        elif places([o["loc"]])[0] not in places(line.into[pointer["type"]]):
                            self.line(o["loc"])   # its own links say whether another note's line is meant
            known = {key_of(o["loc"]) for o in self.observed.values()}
            holding = {}   # the notes that any answer showed to have such a line, also by a link or as one that replaces
            for loc in self.seen.values():
                holding.setdefault((loc["vault"], loc["line_id"]), {})[loc["note"]] = loc
            for row, loc in rows:   # a plain line can be too new to be among the links
                for target, at in plain_pointers(row) if by_id else ():
                    if (loc["vault"], at) in by_id:
                        about = {line.obs["loc"]["note"]: line.obs["loc"] for line in by_id[loc["vault"], at]}
                        self.full |= self.misled({"target": target, "resolved": False}, loc["vault"], [], {**holding.get((loc["vault"], at), {}), **about}, about)
                if (re.match(MARKER + r"\[", row) and key_of({**loc, "line_id": line_id(row)}) not in known
                        and any((loc["vault"], at) in by_id for _, at, _, _ in links_of(row))):
                    self.whole(loc)   # the server says if it is an observation, and what it points at
            # A pointer can mean another line than its links say, or none, by the notes as they are now.
            # This finds only what the notes that were read show (README, Limits).
            for line in list(self.lines.values()):
                vault, ends = line.obs["loc"]["vault"], line.replaces + line.contradicts + line.endorses
                for pointer in line.obs["pointers"]:
                    if pointer["type"] == "endorses" and not pointer["resolved"] and line.key not in self.followed:
                        continue   # of a further line, by a new name, which does not bear on the others
                    copies = {o["loc"]["note"]: o["loc"] for o in self.observed.values()
                              if (o["loc"]["vault"], o["loc"]["line_id"]) == (vault, pointer["line_id"])}
                    self.full |= self.misled(pointer, vault, [x for x in ends if x["line_id"] == pointer["line_id"]], copies)
                    for name, key in {(name, key) for (name, _), key in self.ids.items() if key not in known}:
                        loc = {"vault": vault, "note": name.removeprefix(vault + ":"), "checksum": self.checksums[name]}
                        if key == key_of({**loc, "line_id": pointer["line_id"]}) and self.may_mean(pointer["target"], loc):
                            self.whole(loc)   # of a row of text the server says if it is a line
            # A row of text with the id of a line that replaces another can be a copy of it that no list
            # has yet, or stand in a code fence. Its note is read whole: the server says which.
            replacing, written = {key: at for _, _, by in self.replaced for key, at in by}, self.known_places()
            for (note, at), key in list(self.ids.items()):
                if key in replacing and (note, at) not in written:
                    self.whole(self.seen[key, replacing[key]])
            self.full |= bool(self.unread)
            if len(self.asked) == asked:   # else there can be more to check, and more to check it against
                break
        if self.full:
            return
        self.check_told()

    def check_told(self):
        """All that any answer told of a line must be what was read of it."""
        self.full |= any(key in self.by_text for key in self.lines)
        for o in self.observed.values():
            line = self.lines.get(key_of(o["loc"]))
            if line and said(o) != said(line.obs):
                raise Moved(line.key)
        self.check_replaced()
        for (_, at), key in self.known_places().items():   # what a line points at, each copy of it does
            line = self.lines.get(key)
            if line and any((name, (key, at), other) not in line.edges for name, one, other in line.edges if one[0] == key):
                raise Moved(key)
        for edge in self.links.values():
            one, by = key_of(edge["from"]), edge.get("by") or {}
            if one in self.lines and by != {k: self.lines[one].obs["author"][k] for k in by}:
                raise Moved(one)
            if any(ends_of(edge) not in self.lines[end[0]].edges for end in ends_of(edge)[1:] if end[0] in self.lines):
                raise Moved(one)   # the links of either end have it

    def known_places(self):
        """The line at each place, note and row, that any answer showed to hold one."""
        known = {}
        for (key, at), loc in self.seen.items():
            if known.setdefault((note_of(loc), at), key) != key or self.ids.get((note_of(loc), at), key) != key:
                raise Moved(key)   # there is one line at a place, and its text gives its id
        for note, at, by in self.replaced:
            if by:   # what looks like a line can be in a code fence, but not if it is replaced
                known.setdefault((note, at), self.ids.get((note, at)))
        return known

    def check_replaced(self):
        """What replaces a line must be one thing in every answer: said of any place where the line
        is written, and of the lines that replace it."""
        told, known, rows = {}, self.known_places(), {}
        for (_, row), key in known.items():
            rows.setdefault(key, []).append(row)
        for note, at, by in self.replaced:
            key = known.get((note, at))
            if key:
                told.setdefault(key, []).append(by)
            if list(by) != sorted(by, key=lambda x: (x[0].rpartition("#^")[0], x[1])):   # by note and line
                raise Moved("%s line %d" % (note, at))
            # Each copy of a line that replaces is listed, also of a line that was only shown. A copy
            # that is not indexed yet is in its note and in no list.
            for other in dict(by):
                if any((other, row) not in by for row in rows.get(other, ())):
                    raise Moved(other)
            for line in filter(None, map(self.lines.get, dict(by))):   # from each of its places, in order
                if [x for x in by if x[0] == line.key] != sorted(
                        {one for name, one, other in line.edges if name == "supersedes" and (one[0], other[0]) == (line.key, key)}):
                    raise Moved(line.key)
        for key, lists in told.items():   # that of the line itself is among them
            if len(set(lists)) > 1:
                raise Moved(key)
        for edge in self.links.values():
            if edge["name"] == "supersedes" and "line_id" in edge["to"]:
                if any(not set(places([edge["from"]])) <= set(by) for by in told.get(key_of(edge["to"]), [])):
                    raise Moved(key_of(edge["from"]))

    def read_all(self, locs):
        return [line for line in map(self.line, locs) if line]

    def title(self, loc):
        """The note's title in lower case."""
        if note_of(loc) in self.titles:
            return self.titles[note_of(loc)]
        title = self.written_title(loc)
        # The server must know the note by it, and find it in the title: it also knows a note
        # by its path and its file name.
        if (not title or len(title.split()) > 64
                or uncased(title) or note_of(loc) not in self.knows(loc["vault"], title, [loc])
                or not self.in_title(loc, title)):
            self.full = True   # another note could have the same name
            title = title or loc["note"].rsplit("/", 1)[-1].removesuffix(".md")
        self.titles[note_of(loc)] = title.lower()   # as the server compares titles, unlike words
        return self.titles[note_of(loc)]

    def knows(self, vault, name, locs=()):
        """The notes that the server finds by this title or path."""
        if (vault, name) not in self.known_as:
            for loc in locs:   # a note may have changed since it was read
                self.same(loc)
            ok, body = self.ask("read", {"vault": vault, "note": name, "max_lines": 1})
            self.known_as[vault, name] = {
                note_of(x) for x in ([body["loc"]] if ok else body["error"].get("candidates", []))}
        return self.known_as[vault, name]

    def ways(self, loc, name, ask=True):
        """How a pointer finds this note by `name`, as a number, the lower the sooner: by its path, title or
        file name, and then by these without a heading at the end of `name`. NOWAY if it does not. Twice:
        as it can be at best and is at least, which differ if the title is not settled. Without `ask`, a
        title that no answer showed counts for none."""
        target = name.strip(SPACE).removeprefix("./").removeprefix("/")
        before = target.split("#")[0].strip(SPACE) if "#" in target else ""   # a link can go on to a heading
        path = loc["note"].removesuffix(".md")
        if ask or note_of(loc) in self.written_titles or self.notes.get(note_of(loc)):
            title = self.written_title(loc)
        else:
            title = self.headings.get(note_of(loc), False)
        least = min((4 * at + way for at, one in enumerate([target] + [before] * (before != ""))   # `./` is a name too
                     for way, x in enumerate((loc["note"], path, title, path.rsplit("/", 1)[-1])) if x == one), default=NOWAY)
        return min(least, 2) if title is None else least, least

    def misled(self, pointer, vault, ends, copies, about=None):
        """Whether the pointer may mean none of `ends`, the lines it is linked with that have its id, by the
        notes as they were read: `copies` have such a line, by note. Of one that is not resolved, or of a line
        of text: whether it may mean the line in one of the notes `about`, else in any of `copies`. The server
        takes the notes it finds the soonest way, and of these the first that has the line
        (Resolver::resolve_line())."""
        name, linked = pointer["target"], {x["note"] for x in ends}
        others = [(*self.ways({"vault": vault, "note": note, "checksum": checksum}, name, note in copies), note)
                  for (at, _, note), checksum in [(x.partition(":"), c) for x, c in self.checksums.items()]
                  if at == vault and note not in linked]
        others = [(best, least, note) for best, least, note in others if best != NOWAY]
        if not pointer["resolved"]:   # a copy may be meant if no other note, and no other copy, is surely found sooner
            return any(note in (copies if about is None else about) and not any(
                least < best or least == best and other in copies and other < note for _, least, other in others) for best, _, note in others)
        for end in ends:
            if not others:
                return False
            best, least = self.ways(end, name)
            if best != NOWAY and all(least < way or least == way and (note not in copies or end["note"] < note)
                                     for way, _, note in others):
                return False
        return True

    def has_name(self, loc, name):
        """Whether a link can mean this note by `name`: its path, title or file name. None if
        its title is not settled."""
        if self.ways(loc, name, ask=False)[1] != NOWAY:
            return True   # whatever its title
        best, least = self.ways(loc, name)
        return least != NOWAY or (None if best != NOWAY else False)

    def may_mean(self, name, loc):
        """Whether a pointer at a line of this note can mean it by `name`, as the note is now."""
        return self.has_name(loc, name) is not False

    def named(self, name, locs):
        """The one of the notes `locs` that a link means by `name`, or None if that is not sure.
        Which of path, title and file name goes first is not the same for a citation, a pointer
        and a `read`. So only a name that just one of the notes has, and that `read` finds it
        by, is sure."""
        if odd(name):   # the server may not trim it as this does
            return None
        having = [loc for loc in locs if self.has_name(loc, name) is not False]
        return having[0] if len(having) == 1 and note_of(having[0]) in self.knows(locs[0]["vault"], name, locs) else None

    def written_title(self, loc):
        """The title as the first lines of the note give it, or None if they do not settle it."""
        if note_of(loc) not in self.written_titles:
            target = {"vault": loc["vault"], "note": loc["note"]}
            body = None if self.notes.get(note_of(loc)) else self.known("read", {**target, "max_lines": 100})
            if body and note_of(body["loc"]) != note_of(loc):   # as for a path that starts with a space
                self.written_titles[note_of(loc)] = None
                return None
            if body and not cut(body):
                text, all_ = body["text"], not body["truncated"]
            else:   # it is read whole, or its lines are long and have to be read in smaller parts
                rows = list((self.whole(loc) or [{}])[0].values())
                text, all_ = "\n".join(rows[:100]), rows != [] and rows[100:] in ([], [""])
            stem = loc["note"].rsplit("/", 1)[-1].removesuffix(".md")
            self.written_titles[note_of(loc)] = title_in(text, all_, stem)
        return self.written_titles[note_of(loc)]

    def matches(self, hit, words):
        """True for an observation line that, with its note's title, holds every word. The
        search is looser: it also gives lines that hold one word of a note that holds all."""
        if "line_id" not in hit["loc"] or "matched" in hit:   # the server says it holds only some
            return False
        text = " ".join(hit["text"])
        if line_id(text) != hit["loc"]["line_id"]:   # shortened to fit the answer
            line = self.line(hit["loc"])
            text = line.quote if line else ""
        folded = fold(text)
        missing = [w for w in words if fold(w) not in folded]
        if missing and uncased(text + "".join(missing)):
            self.full = True
        return all(self.in_title(hit["loc"], w) for w in missing)

    def in_title(self, loc, word):
        """Whether the title of a note holds `word`, or each of several. The server says so: it then gives the
        note itself as a hit, beside those of its lines that hold the word."""
        key = note_of(loc), word
        if key not in self.words_in_titles:
            hits = self.search(word, {"vault": [loc["vault"]], "path": within(loc)})
            self.words_in_titles[key] = any(
                note_of(h["loc"]) == key[0] and "lines" not in h["loc"] and "matched" not in h for h in hits)
            if not self.words_in_titles[key]:   # the index can miss a part of a word
                title = self.written_title(loc)
                self.full |= title is None or all(fold(w) in fold(title) for w in words_of(word))
        return self.words_in_titles[key]


class Answer:
    """The lines of one answer, sorted by what each is on the date."""

    def __init__(self, reader, query, where, on, note=None):
        self.reader, self.on, self.known = reader, on, {}
        hits, dated = reader.find(query, where, on, note)
        words = words_of(query)
        self.leads = [h for h in hits if not reader.matches(h, words)]
        dated = [h for h in dated if reader.matches(h, words)]
        self.seeds = reader.read_all(each_once([h["loc"] for h in hits if h not in self.leads]
                                               + [h["loc"] for h in dated]))
        self._check_dates({key_of(h["loc"]) for h in dated})
        self._sort()

    def _check_dates(self, dated):
        """The server's dated search and the dates read must agree on every match."""
        for line in self.seeds:
            valid = line.obs.get("valid")
            holds = (bool(valid) and valid["from"] <= self.on
                     and (valid.get("to") is None or self.on < valid["to"]))
            if holds != (line.key in dated) and not self.reader.full:
                raise Moved(line.key)

    @once
    def void(self, line):
        """True for a change that a confirmed line replaces before its first day."""
        return line.start is not None and any(day < line.start for day in self.confirmed_days(line))

    def confirmed_days(self, line):
        """The first day of each confirmed replacement, those to come included."""
        return [other.start for other in self.reader.read_all(line.replaced_by)
                if other.start and self.confirmed(other) and not self.void(other)]

    @once
    def replacements(self, line):
        """The lines that point at this one to replace it, and have started."""
        return [other for other in self.reader.read_all(line.replaced_by)
                if other.started(self.on) and not self.void(other)]

    def replaced(self, line):
        """The first day of a replacement, or None: of a confirmed one if there is any."""
        started = self.replacements(line)
        sure = [other for other in started if self.confirmed(other)]
        return min((other.start for other in sure or started), default=None)

    def end(self, line):
        """The day the line itself says it stops, or None. The server also ends a line on
        the first day of any replacement; which of those count is for `replaced` to say."""
        if line.end not in [other.start for other in self.reader.read_all(line.replaced_by)]:
            return line.end
        if line.end_written is None and line.end not in self.confirmed_days(line):
            self.reader.full = True   # it matters which: that replacement does not count
        return line.end if line.end_written else None

    def never_held(self, line):
        """True for a line that ends by its own dates before it starts, or on that day, or that
        may do so. An end it does not write is that of a replacement: an ordinary change."""
        return None not in (line.start, line.end) and line.end <= line.start and line.end_written is not False

    def last(self, line):
        """The day the line stops or is to stop, by its own end or a confirmed replacement.
        None for a change withdrawn before its first day: it never holds."""
        if self.void(line):
            return None
        return min(self.confirmed_days(line) + ([self.end(line)] if self.end(line) else []), default=None)

    def ended(self, line):
        end = self.end(line)
        return end if end and end <= self.on else None

    def holds(self, line):
        return line.started(self.on) and self.ended(line) is None and self.replaced(line) is None

    @once
    def endorsers(self, line):
        return [e for e in self.reader.read_all(line.endorsed_by)
                if self.holds(e) and e.obs["provenance"] == "stated"
                and e.obs["author"]["kind"] == "human"]

    def confirmed(self, line):
        return line.obs["provenance"] == "stated" or bool(self.endorsers(line))

    @once
    def settled(self, line):
        """True when a confirmed line replaced this one, or replaced its replacement."""
        return any(self.confirmed(other) or self.settled(other) for other in self.replacements(line))

    def closure(self, lines, step):
        """`lines` and all that `step` leads to from them, by key."""
        out, todo = {}, list(lines)
        while todo:
            line = todo.pop(0)
            if line.key not in out:
                out[line.key] = line
                todo += self.reader.read_all(step(line))
        return out

    def related(self, seeds):
        """Every line that bears on `seeds`, wherever in its history the match was.

        From a match, a line goes on to all it points at and all that points at it. So does
        each line found, but these do not lead by themselves from one line they point at to the
        others: a replacement or an objection that has not started or has no start, and an
        endorsement. If one is found again from a line that it leads to, it does."""
        out, seen = {}, set()
        todo = [(line, True) for line in seeds]
        while todo:
            line, back = todo.pop()
            if (line.key, back) in seen:
                continue
            seen.add((line.key, back))
            out[line.key] = line
            if back:
                self.reader.followed.add(line.key)
                todo += [(x, True) for x in self.reader.read_all(
                    line.replaces + line.contradicts + line.endorses)]
            todo += [(x, x.started(self.on)) for x in self.reader.read_all(line.replaced_by + line.contradicted_by)]
            todo += [(x, False) for x in self.reader.read_all(line.endorsed_by)]
        return out

    def sole(self, line, targets):
        """`targets`, if a confirmed line was written about just one other line, however often it
        points at it. The lines that one change or one endorsement of several names are separate matters."""
        about = {key_of(x) for x in line.replaces + line.contradicts + line.endorses}
        return targets if len(about) == 1 and all(p["resolved"] for p in line.obs["pointers"]) and self.confirmed(line) else []

    def answerable(self, seeds):
        """The keys of the lines that can answer alone: the matches, the one line that a
        match endorses or that one of these replaced, and every replacement of any of them.
        Any other line can keep an answer back, and cannot be one."""
        endorsed = [x for line in seeds if self.holds(line)
                    for x in self.reader.read_all(self.sole(line, line.endorses))]
        back = self.closure(seeds + endorsed, lambda x: self.sole(x, x.replaces))
        return set(self.closure(back.values(), lambda x: x.replaced_by))

    def objects(self, line):
        """True for a line that objects to one that counts, or did, or that the answer replaced."""
        return any(self.confirmed(x) or x.key in self.history for x in self.reader.read_all(line.contradicts))

    def counts(self, line):
        """True for a line that bears on the answer until a confirmed line replaces it."""
        return (self.confirmed(line) or self.objects(line) or line.key in self.rival
                or line.start is None and bool(line.contradicts or line.replaces))

    def rivals(self):
        """The keys of the lines that, stated or not, dispute the confirmed lines that hold, if
        they hold too: those in `history`, those that any of it contradicts, and the matches of
        the same category as any of it."""
        kinds = {x.obs["category"] for x in self.history.values()}
        return (set(self.history) | {key_of(loc) for x in self.history.values() for loc in x.contradicts}
                | {x.key for x in self.seeds if x.obs["category"] in kinds})

    def _sort(self):
        self.leads += [{"loc": x.obs["loc"]} for x in self.seeds if x.obs["category"] == "endorsed"]
        related = self.related(self.seeds)
        if any(map(self.never_held, related.values())):
            self.reader.full = True   # it is no history either
        lines = {k: x for k, x in related.items()
                 if x.obs["category"] != "endorsed"}   # a review of a line, not an answer
        holding = {k: x for k, x in lines.items() if self.holds(x)}
        claims = {k for k, x in holding.items() if self.confirmed(x)}
        self.answers = self.answerable(self.seeds)
        # the confirmed lines that hold and that the matches lead to, and all these go back to
        self.history = self.closure([holding[k] for k in claims & self.answers], lambda x: x.replaces)
        self.rival = self.rivals()
        if claims:   # an objection or a rival nobody stated can open a dispute, and is no answer
            claims |= {k for k, x in holding.items() if self.objects(x) or k in self.rival}
        self.unsettled = [x for x in related.values() if (x.start is None or x.started(self.on))
                          and self.replaced(x) and not self.settled(x) and self.counts(x)]
        self.direct = claims <= self.answers
        self.current = [x for k, x in holding.items() if k in claims]
        self.unconfirmed = [x for k, x in holding.items() if k not in claims]
        self.undated = [x for x in lines.values() if x.start is None and self.replaced(x) is None]
        self.upcoming = [x for x in lines.values()
                         if x.start and x.start > self.on and not any(map(self.confirmed, self.replacements(x)))]
        shown = set(holding) | {x.key for x in self.undated + self.upcoming}
        self.previous = [x for k, x in lines.items() if k not in shown]

    def state(self):
        if self.reader.full:
            return "unknown", "incomplete"
        if not self.reader.vaults:
            return "unknown", "no_vault"
        if len(self.current) > 1:
            keys = {x.key for x in self.current}
            if any(key_of(t) in keys for x in self.current for t in x.contradicts):
                return "disputed", "contradiction"
            objects = any(x.contradicts for x in self.current)
            return "disputed", "open_objection" if objects else "no_replacement"
        if any(self.counts(x) for x in self.undated):
            return "unknown", "undated"
        if self.unsettled:
            return "unknown", "unconfirmed_replacement"
        if self.current:
            return ("current", None) if self.direct else ("unknown", "indirect")
        if self.unconfirmed:
            return "unknown", "unconfirmed"
        if any(self.confirmed(line) for line in self.previous):
            return "previous", None
        if self.upcoming:
            return "unknown", "not_yet"
        if self.previous or self.undated:
            return "unknown", "unconfirmed"
        return "unknown", "leads_only" if self.leads else "no_evidence"

    def sources(self, line):
        """Each citation, with the file it names when the links confirm it."""
        for source in line.obs["sources"]:
            resolved = source["resolved"] and line.source_notes and not line.cites_line
            note = self.reader.named(source["target"], line.source_notes) if resolved else None
            yield {"target": source["target"], "at": source.get("at"), "resolved": source["resolved"],
                   "file": note and {k: note[k] for k in ("vault", "note", "checksum")}}

    def receipt(self, line):
        obs, loc = line.obs, line.obs["loc"]
        sources = list(self.sources(line))
        places = self.reader.places(line) or [(loc["lines"][0], line.quote)]   # none when cut short
        anchors = [{"anchor": a["anchor"], "drift": a["drift"]} for a in obs["anchors"]]
        return {
            "id": line.key, "vault": loc["vault"], "note": loc["note"], "line": places[0][0],
            "copies": [{"line": at, "quote": text} for at, text in places[1:]],
            "checksum": loc["checksum"], "quote": places[0][1], "category": obs["category"],
            "provenance": obs["provenance"],
            "by": {k: obs["author"][k] for k in ("actor", "kind", "chain")},
            "written": obs.get("written"), "from": line.start, "to": self.last(line),
            "sources": sources,
            "anchors": anchors, "unsourced": obs.get("unsourced"),
            "has_source": (any(s["file"] and s["file"]["note"].startswith("sources/") for s in sources)
                           or any(a["drift"] in ("none", "changed") for a in anchors)),
            "replaces": [key_of(x) for x in line.replaces],
            "replaced_by": [key_of(x) for x in line.replaced_by],
            "contradicts": [key_of(x) for x in line.contradicts],
            "endorsed_by": [{"id": e.key, "actor": e.obs["author"]["actor"]} for e in self.endorsers(line)],
        }

    def how_ended(self, line):
        """How and when a previous line stopped holding."""
        replaced = self.replaced(line)
        sure = any(self.confirmed(other) for other in self.replacements(line))
        if sure and line.start and replaced <= line.start:   # it never held
            return {"how": "withdrawn", "on": replaced}
        ways = [(replaced, "replaced" if sure else "unconfirmed replacement"), (self.ended(line), "ended")]
        day, how = min((way for way in ways if way[0]), key=lambda way: way[0])
        return {"how": how, "on": day}

    def result(self):
        lists = {}
        for name in ("current", "previous", "upcoming", "unconfirmed", "undated"):
            lines = sorted(getattr(self, name), key=lambda x: (x.start or "", x.key))
            lists[name] = [self.receipt(line) for line in lines]
        for receipt in lists["previous"]:
            receipt["ended"] = self.how_ended(self.reader.lines[receipt["id"]])
        for receipt in lists["upcoming"]:
            line = self.reader.lines[receipt["id"]]
            if self.void(line):
                receipt["ended"] = {"how": "to be withdrawn", "on": min(self.confirmed_days(line))}
        self.reader.check_ends()   # which can read more
        self.reader.check_whole()
        leads = [h["loc"] for h in self.leads]
        state, reason = self.state()   # last: a receipt can read more, and find the reading cut short
        if reason in ("incomplete", "no_vault"):   # nothing is known to hold, so nothing is listed as if it did
            read = [x.obs["loc"] for x in self.reader.lines.values()]
            return unknown(reason, self.on, leads=read + [loc for loc in leads if loc not in read])
        return {"state": state, "reason": reason, "on": self.on, **lists, "leads": leads}


def unknown(reason, on, **more):
    return {"state": "unknown", "reason": reason, "on": on, "current": [], "previous": [],
            "upcoming": [], "unconfirmed": [], "undated": [], "leads": [], **more}


def _answer(client, query, on, project, vault):
    reader = Reader(client)
    if len(query.encode()) > MAX_QUERY:   # even if it could be asked in a shorter way
        return unknown("incomplete", on)

    def settled(answers):
        """The result of each. What one reads can bear on all, so they are worked out again until
        none of them reads more."""
        while True:
            asked = len(reader.asked)
            results = [answer.result() for answer in answers]
            if len(reader.asked) == asked:
                return results

    def one(loc):
        reader.same(loc)
        where = {"vault": [loc["vault"]], "path": within(loc)}
        return Answer(Reader(client, reader), query, where, on, note_of(loc))

    def each(locs):
        locs = sorted(locs, key=note_of)
        if len(locs) > MAX_SAME:
            return unknown("incomplete", on, leads=[{k: loc[k] for k in ("vault", "note", "checksum")} for loc in locs])
        return unknown("same_name", on, projects=[
            {"vault": loc["vault"], "note": loc["note"], "answer": result}
            for loc, result in zip(locs, settled([one(loc) for loc in locs]))])

    def still(locs):
        """Whether `project` is surely the path or title of each: the server knows titles as
        they were indexed."""
        for loc in locs:
            if project not in (loc["note"], loc["note"].removesuffix(".md")):
                title = reader.written_title(loc)
                if title is None or uncased(title + project):
                    return False
                if title.lower() != project.lower():
                    raise Moved(note_of(loc))
        return True

    def candidates(error):
        """Every note that `project` names, and whether those are surely all. Without a vault, an
        `ambiguous` answer stops at the first vault with two of them."""
        def told(error):
            for loc in error.body["error"]["candidates"]:   # as they were indexed
                reader.same(loc)
            # a long list comes shortened, which `cut` says of an answer
            return error.body["error"]["candidates"], not cut(error.body)
        locs, whole = told(error)
        if vault:
            return locs, whole
        reader.search(query, {}, on)
        locs, whole = [], whole and not reader.full
        for name in reader.vaults or []:
            try:
                locs.append(reader.call("read", {"note": project, "max_lines": 1, "vault": name})["loc"])
            except ToolError as each_error:
                if each_error.code == "ambiguous":
                    more, all_told = told(each_error)
                    locs, whole = locs + more, whole and all_told
                elif each_error.code != "not_found":
                    raise
        return locs, whole

    if project:
        target = {"note": project, "max_lines": 1, **({"vault": vault} if vault else {})}
        try:
            loc = reader.call("read", target)["loc"]
        except ToolError as error:
            if error.code == "ambiguous":
                locs, whole = candidates(error)
                if not whole or len(locs) > MAX_SAME or not still(locs):
                    return unknown("incomplete", on, leads=locs)
                return each(locs)
            if error.code == "not_found":
                return unknown("no_such_project", on)
            raise
        return settled([one(loc)])[0] if still([loc]) else unknown("incomplete", on, leads=[loc])
    answer = Answer(reader, query, {"vault": [vault]} if vault else {}, on)
    notes = {note_of(line.obs["loc"]): line.obs["loc"] for line in answer.seeds}
    if len(notes) > 1 and not reader.full:
        titles = [reader.title(loc) for loc in notes.values()]
        if len(set(titles)) < len(titles) and not reader.full:
            return each(notes.values())
    return settled([answer])[0]


def current_answer(client, query, on, project=None, vault=None, waits=RETRY_WAITS, settle=SETTLE):
    """The answer to `query` on the day `on` (YYYY-MM-DD), as a dict (README.md).

    `project` is a note's title or path, without space around it: the original server would trim that,
    and could read another note than the one whose path has it. None is for all notes, and an empty name,
    as from a variable that is not set, is refused. So is an empty `vault`.

    One answer takes many calls, and another writer can change a note between any two of them. So
    the answer is worked out twice from the start, and given only if both times agree. If not, or if
    two calls do not fit together, all is asked again after each of `waits` seconds; then `Moved` is
    raised, or the error that it has as `why`.

    The original server (src/) reads the notes as they are, and knows titles, words and links as it
    last indexed them. Until an edit is indexed the two differ, both times alike, and the answer can
    be old or wrong. So `settle` seconds pass between the two: if indexing takes less, an edit made
    before the question is in the index for the second. The tools do not say whether it is. The
    rewrite (rattle/rust/) looks for changed files at each call, and does not need that. But it
    does not read a file to see whether it changed: after an edit in place that keeps its length, its
    mode and the time of its last change, while its directory stays as it is, the answer can stay the
    old one, however long one waits (README.md, Limits).
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", on):
        raise ValueError("on must be a day, YYYY-MM-DD: %r" % on)
    datetime.date.fromisoformat(on)
    if "" in (project, vault):
        raise ValueError("the name of the project or vault is empty")
    if vault and "*" in vault:   # a search would take it for a pattern, and a read refuses it
        raise ValueError("give the name of one vault, and no pattern: %r" % vault)
    if project and project != project.strip(SPACE):
        raise ValueError("the server cannot be asked for a project with space around its name: %r" % project)
    for wait in (*waits, None):
        try:
            answer = _answer(client, query, on, project, vault)
            time.sleep(settle)
            if _answer(client, query, on, project, vault) == answer:
                return answer
            raise Moved("the answer")
        except DamagedText:   # a second time would not make an answer of it
            return unknown("damaged_text", on)
        except Moved as moved:
            if wait is None:
                raise moved.why or moved
            time.sleep(wait)


# ---- the answer as text ----

def evidence(receipt):
    """One line per piece of evidence, or a plain statement that there is none."""
    out = []
    for source in receipt["sources"]:
        name = "[[%s]]%s" % (source["target"], " at " + source["at"] if source["at"] else "")
        if source["file"]:
            unchecked = " (%s in it not checked)" % source["at"] if source["at"] else ""
            out.append("source: %s, file %s%s" % (name, note_of(source["file"]), unchecked))
        else:
            out.append(("SOURCE FILE NOT IDENTIFIED: %s" if source["resolved"] else "SOURCE NOT FOUND: %s") % name)
    for anchor in receipt["anchors"]:
        out.append("code: %(anchor)s (drift: %(drift)s)" % anchor)
    if receipt["unsourced"] is not None:
        out.append("NO SOURCE; the writer noted: %s" % receipt["unsourced"])
    elif not out:
        out.append("NO SOURCE")
    return out


def show_line(receipt, indent):
    span = "from %s" % receipt["from"] if receipt["from"] else "no date"
    if receipt["to"]:
        span += " to %s" % receipt["to"]
    if "ended" in receipt:
        span += "; %(how)s %(on)s" % receipt["ended"]
    said = receipt["provenance"] or "no provenance tag"
    for by in receipt["endorsed_by"]:
        said += ", endorsed by %s" % by["actor"]
    place = "%(vault)s:%(note)s line %(line)d" % receipt
    if receipt["copies"]:
        place += ", and the same again on line %s" % ", ".join(str(x["line"]) for x in receipt["copies"])
    rows = [receipt["quote"],
            "  at: " + place,
            "  by: %s (%s), %s; %s" % (receipt["by"]["actor"], receipt["by"]["kind"], said, span)]
    return [indent + row for row in rows + ["  " + e for e in evidence(receipt)]]


def printable(row):
    """Note text can hold terminal escapes and text-direction marks: show, never send, them."""
    return re.sub("[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]",
                  lambda found: "\\u%04x" % ord(found.group()), row)


def show(answer, indent=""):
    out = ["%s%s on %s: %s" % (indent, answer["state"].upper(), answer["on"], STATES[answer["state"]])]
    if answer["reason"]:
        out.append("%sWhy: %s." % (indent, REASONS[answer["reason"]]))
    for project in answer.get("projects", []):
        out += ["", "%s%s:%s" % (indent, project["vault"], project["note"])]
        out += show(project["answer"], indent + "  ")
    for name in ("current", "previous", "upcoming", "unconfirmed", "undated"):
        if answer[name]:
            title = name.capitalize()
            if name == "current" and answer["state"] == "unknown":
                title = "Holds on this date, but does not settle it"
            out += ["", indent + title]
            for receipt in answer[name]:
                out += show_line(receipt, indent + "  ")
    if answer["state"] == "unknown" and answer["leads"]:
        out += ["", indent + "Leads (matches that are not an answer)"]
        for loc in answer["leads"][:5]:
            place = " line %d" % loc["lines"][0] if "lines" in loc else ""
            out.append("%s  %s%s" % (indent, note_of(loc), place))
        if len(answer["leads"]) > 5:
            out.append("%s  and %d more" % (indent, len(answer["leads"]) - 5))
    return out


def seconds(text):
    """A number of seconds that one can wait."""
    if not 0 <= float(text) <= 3600:   # `nan` too
        raise ValueError(text)
    return float(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("query", help="words the recorded line holds, such as 'support rota'")
    parser.add_argument("--project", help="the title or path of the note to answer from")
    parser.add_argument("--vault", help="answer from this vault only, such as team/harbor")
    parser.add_argument("--on", default=datetime.date.today().isoformat(),
                        help="the day to answer for, YYYY-MM-DD; default today")
    parser.add_argument("--settle", type=seconds, default=SETTLE, metavar="SECONDS",
                        help="wait this long before checking the answer, so that edits made until now are "
                             "normally indexed; default %(default)s, 0 if no note was changed just now")
    parser.add_argument("--json", action="store_true", help="print the answer as JSON")
    parser.add_argument("--root", help="the Exograph root to ask")
    parser.add_argument("--as", dest="as_", metavar="IDENTITY", help="as `exograph serve --as`")
    parser.add_argument("--for", dest="for_", metavar="IDENTITY", action="append", default=[],
                        help="as `exograph serve --for`")
    parser.add_argument("--binary", default=shutil.which("exograph"), help="default: exograph on PATH")
    parser.add_argument("--replay", action="store_true",
                        help="ask the recorded example responses, made as person:alice, instead of a server")
    args = parser.parse_args()

    if args.replay and (args.root is not None or args.as_ is not None or args.for_):
        parser.error("--replay asks the recorded responses, as person:alice: it takes no --root, --as or --for")

    def ask(client, settle):
        return current_answer(client, args.query, args.on, args.project, args.vault, settle=settle)

    try:
        if args.replay:
            here = os.path.dirname(os.path.abspath(__file__))
            answer = ask(Replay(os.path.join(here, "responses.json")), 0)
        elif not args.root or not args.binary:
            parser.error("give --root and an exograph binary, or --replay")
        else:
            who = (["--as", args.as_] if args.as_ is not None else []) + [x for f in args.for_ for x in ("--for", f)]
            with Session(args.binary, args.root, who) as session:
                answer = ask(session, args.settle)
    except (LookupError, ToolError, ValueError, OSError, RuntimeError) as error:   # the last two: no server, or it ended
        sys.exit(printable("current_answer: %s" % error))
    except Moved as error:
        sys.exit(printable("current_answer: %s keeps changing; try again" % error))
    print(json.dumps(answer, indent=2) if args.json else "\n".join(map(printable, show(answer))))


if __name__ == "__main__":
    main()
