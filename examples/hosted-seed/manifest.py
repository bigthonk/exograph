"""The manifest: the exact lines that may go into the hosted vault, and nothing about the rest.

`plan.py` writes one and `apply.py` sends one. It has a single spelling, so that its digest
names its content. Its keys are hashes of what it holds itself: no id, checksum, path or
count of the private vault is in it, since each would let a holder test a guess at what
was left out.
"""
import datetime
import hashlib
import json
import re

VERSION = 1
MAX_TEXT = 2000         # characters of a line's text that the server takes (tools-v2.json)
MAX_SOURCES = 20
MAX_FIELD = 500         # and of a source's name, a title or the place in `unsourced`
DATE = r"\d{4}(?:-\d\d(?:-\d\d)?)?"
IDENTITY = r"(?:person|agent):[a-z0-9][A-Za-z0-9-]*"
ATTRIBUTION = re.compile(r"(?:written by %s(?: for %s)*(?: on %s)?(?:, by its stamp alone)?|writer not recorded)"
                         % (IDENTITY, IDENTITY, DATE))
VAULT = re.compile(r"org|(?:team|person|agent)/[A-Za-z0-9][A-Za-z0-9-]*")
CATEGORY = re.compile(r"[a-z][a-z0-9_-]*")
# Lines of these point at another line by its id. An imported line has another id.
REVIEWS = ("supersedes", "superseded", "endorsed", "contradiction")
NO_SOURCE = "imported, no shared source"
SAID_IN = "imported, said in: "
# What the server refuses in a line (exo_write's chars.rs): line breaks, control characters and
# characters that hide or reorder text.
UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069\u200b\u2060\ufeff]")

# What is a credential whatever stands around it. A list, and so not a proof that there is none.
CREDENTIAL = re.compile(r"""(?x)
    -----BEGIN\ [A-Z\ ]*PRIVATE\ KEY | \bexg_[0-9a-f]{12}_[0-9a-f]{8,}
  | \b(?:AKIA|ASIA)[0-9A-Z]{16}\b | \bgh[pousr]_[A-Za-z0-9]{20,} | \bgithub_pat_[A-Za-z0-9_]{20,}
  | \bglpat-[A-Za-z0-9_-]{16,} | \bxox[a-z]-[A-Za-z0-9-]{10,} | \bAIza[0-9A-Za-z_-]{30,}
  | \bsk[-_][A-Za-z0-9_-]{16,} | \bnpm_[A-Za-z0-9]{30,} | \beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}
  | ://[^\s/:@]*:[^\s/@]+@ | (?i:\b(?:bearer|basic)\s+[A-Za-z0-9+/_.=-]{16,})
  | (?i:(?:pass(?:word|wd|phrase|code)?|secret|token|credential|(?:api|access|private|signing)[\ _-]?key)
        ["'`]?\s*(?:=|:(?!//))\s*["'`]?[^\s"'`]{4,})
""")


class Refused(Exception):
    """The input cannot be used. Nothing was written because of it."""


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def spell(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def key(to, note, line):
    """Names a line by where it goes and all that it says, so a second run can find it."""
    about = [to, note, {name: value for name, value in line.items() if name != "key"}]
    return hashlib.sha256(spell(about)).hexdigest()[:12]


def mark(line):
    return "(imported %s, " % line["key"]


def sent_text(line):
    """The text of the hosted line. The server adds who imported it, and when."""
    return "%s %s%s)" % (line["text"], mark(line), line["attribution"])


def arguments(line):
    """The line as `note_append` takes it."""
    given = {"category": line["category"], "text": sent_text(line), "provenance": line["provenance"], "date": line["date"]}
    given.update({name: line[name] for name in ("sources", "unsourced", "effective_from", "effective_to") if name in line})
    return given


def halves(line):
    """The line as it stands in the hosted note (contract 4.2), before and after the stamp."""
    since, until = line.get("effective_from"), line.get("effective_to")
    period = "@effective[%s,%s) " % (since, until) if until else "@effective:%s " % since if since else ""
    cited = "".join(" src:[[%s]]%s" % (s["title"], "" if "at" not in s else (" %s" if s["at"][0] == "p" else " @%s") % s["at"])
                    for s in line.get("sources", ()))
    if "unsourced" in line:
        cited = " (unsourced - owner fiat, %s)" % line["unsourced"]
    return ("- [%s] %s%s #%s " % (line["category"], period, sent_text(line), line["provenance"]), "%s (%s)" % (cited, line["date"]))


def is_there(line, found):
    """Whether a line of the hosted note is this one, whoever imported it."""
    before, after = halves(line)
    return bool(re.fullmatch(re.escape(before) + r"\(by:[a-z0-9][A-Za-z0-9-]*@[0-9a-f]{8} \d{4}-\d\d-\d\d\)" + re.escape(after), found))


def note_path(path, source=False):
    """Whether a path is one a note, or a source, can have in the hosted vault (contract 4.1)."""
    parts = path.split("/")
    return (path.endswith(".md") and len(path.encode()) <= 1024 and "\\" not in path and not re.search(r"[\[\]|]", path)
            and not UNSAFE.search(path) and all(p and p[0] not in ".-" for p in parts)
            and (len(parts) > 1 and parts[0] == "sources" and len(path) <= MAX_FIELD if source
                 else len(parts) == 1 or parts[0].casefold() != "sources"))


def dated(line):
    """Whether its dates are real ones, and its period ends after it starts, as the server wants."""
    days = {}
    for name in ("date", "effective_from", "effective_to"):
        if name in line:
            try:
                days[name] = datetime.date.fromisoformat((line[name] + "-01-01")[:10]) if re.fullmatch(DATE, line[name]) else None
            except ValueError:
                days[name] = None
    return None not in days.values() and ("effective_to" not in days or (
        "effective_from" in days and days["effective_from"] < days["effective_to"]))


def placed(at):
    """Whether the server takes this as a place in a source: a message, a page or a whole day."""
    return bool(re.fullmatch(r"m\d+|p\.\d+", at)) or (len(at) == 10 and dated({"date": at}))


def one_line(text, most=MAX_FIELD):
    return isinstance(text, str) and 0 < len(text) <= most and text == text.strip() and not UNSAFE.search(text)


def check(value):
    """Refuses a manifest that plan.py could not have written."""
    def need(good, what):
        if not good:
            raise Refused("the manifest is not one that plan.py writes: %s" % what)

    def members(thing, needed, optional=()):
        need(isinstance(thing, dict) and set(needed) <= set(thing) <= set(needed) | set(optional), "its members")

    members(value, ("version", "to", "notes"))
    need(type(value["version"]) is int and value["version"] == VERSION, "its version")
    members(value["to"], ("organisation", "vault"))
    need(one_line(value["to"]["organisation"]), "the organisation")
    need(isinstance(value["to"]["vault"], str) and VAULT.fullmatch(value["to"]["vault"]), "the vault")
    need(isinstance(value["notes"], list) and value["notes"], "it has no notes")
    paths, titles = [], []
    for note in value["notes"]:
        members(note, ("note", "title", "lines"))
        need(isinstance(note["note"], str) and note_path(note["note"]), "the path of a note")
        need(one_line(note["title"]), "the title of a note")
        need(isinstance(note["lines"], list) and note["lines"], "a note without lines")
        paths.append(note["note"].casefold())
        titles.append(note["title"].casefold())
        need(len({line.get("key") for line in note["lines"] if isinstance(line, dict)}) == len(note["lines"]), "a line is in it twice")
        for line in note["lines"]:
            members(line, ("key", "category", "text", "attribution", "provenance", "date"),
                    ("sources", "unsourced", "effective_from", "effective_to"))
            for name, member in line.items():
                need(isinstance(member, list if name == "sources" else str), "a line's " + name)
            for source in line.get("sources", [{"title": ""}]):
                members(source, ("title",), ("at",))
                need(all(isinstance(member, str) for member in source.values()), "a source")
            need("sources" not in line or 0 < len(line["sources"]) <= MAX_SOURCES, "how many sources a line has")
            need(all(note_path(s["title"], True) and placed(s.get("at", "m1")) for s in line.get("sources", ())), "a source")
            need(not ("sources" in line and "unsourced" in line), "a line with sources that says it has none")
            need("sources" in line or "unsourced" in line or "code://" in line["text"], "a line with nothing behind it")
            need(CATEGORY.fullmatch(line["category"]) and line["category"] not in REVIEWS + ("x",), "a category")
            need(line["provenance"] in ("stated", "inferred", "hunch"), "a provenance")
            need(ATTRIBUTION.fullmatch(line["attribution"]), "an attribution")
            need(one_line(line["text"], MAX_TEXT) and one_line(sent_text(line), MAX_TEXT), "a text")
            need(one_line(line.get("unsourced", "x")) and not re.search(r"[()\[\]]", line.get("unsourced", "")), "an unsourced marker")
            need(dated(line), "a date")
            need(line["key"] == key(value["to"], note["note"], line), "a line was edited, its key no longer fits it")
    need(len(set(paths)) == len(paths), "a note is in it twice")
    need(len(set(titles)) == len(titles), "two notes of one title")
    for text in texts(value):
        if CREDENTIAL.search(text):
            raise Refused("the manifest holds what looks like a credential; it is not sent")
    return value


def texts(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for member in value:
            yield from texts(member)
    elif isinstance(value, str):
        yield value


def load(data):
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        raise Refused("the manifest is not JSON") from None
    check(value)
    if spell(value) != data:
        raise Refused("the manifest is not spelled as plan.py spells it; plan again instead of editing it")
    return value
