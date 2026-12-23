#!/usr/bin/env python3
"""What a team would see if one line of a private note were shared with it.

    python3 design/sharing/preview.py --as alice --note projects/peregrine.md
    python3 design/sharing/preview.py --as alice --note projects/peregrine.md \\
        --line ab17905c6c29 --to team/platform --into projects/peregrine.md \\
        --where "platform planning 2026-12-09" --client "share-preview 1"

A design prototype for issue 421 (PROPOSAL.md). It reads the files of an Exograph root
and writes nothing under it: no server, no index, no network. It answers with the one
`note_append` request that would make the share, and the line that request writes, or
with the reasons the share is blocked. Sending the request is not this program's work.

The team line is built, not copied. It holds the category, the validity dates, the words
and the observation date of the selected line, as the preview shows them, and what the
sharer adds: where it was decided. Its author is the sharer. Nothing else of the private
note is read into the request: not the stamp, the provenance tag, the sources, the
unsourced marker, the other lines, the title or the path.

It is deliberately narrower than the server. It blocks what it cannot be sure of: a link
that is not the exact path of a team note, a code anchor, a date in brackets, a note
with a fenced code block, a destination that does not exist yet, a character that is
hard to see. The server stays the judge, and can still refuse a previewed request.
PROPOSAL.md lists the limits.

Python 3.11 or later, standard library only, with the evaluation's reach model
(eval/compare/reach.py) and author id (eval/session.py).
"""

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tomllib
import unicodedata

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval"))
from compare import reach  # noqa: E402  contract 7.3, written again in Python
from session import author_id  # noqa: E402  contract 7.5

FIXTURE = HERE / "fixture"
MAX_TEXT_CHARS = 2000
MAX_WHERE_CHARS = 500
MAX_NOTE_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_PATH_BYTES = 1024
MAX_SOURCES = 20
DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"
# Unicode White_Space, which is what the server trims.
SPACE = (" \t\n\x0b\x0c\r\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
         "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")

# The line `note_append` writes (contract 4.2): category, @effective, text, provenance,
# stamp, sources or the unsourced marker, observation date. `taken_apart` reads a line
# with it, and checks what a pattern cannot.
CATEGORY = r"[a-z][a-z0-9_-]*"
CANONICAL = re.compile(
    rf"- \[(?P<category>{CATEGORY})\] "
    rf"(?:@effective(?::(?P<at>{DATE})|\[(?P<from>{DATE}),(?P<to>{DATE})\)) )?"
    r"(?P<text>.+?)"
    r" #(?P<provenance>stated|inferred|hunch)"
    rf" \(by:(?P<by>[a-z0-9][A-Za-z0-9-]*@[0-9a-f]{{8}} {DATE})\)"
    rf"(?P<sources>(?: src:\[\[[^\[\]]+\]\](?: @m[0-9]+| @{DATE}| p\.[0-9]+)?)*)"
    r"(?: \(unsourced - owner fiat, (?P<where>[^)]*)\))?"
    rf" \((?P<date>{DATE})\)"
)
SOURCE = re.compile(r" src:\[\[(?P<title>[^\[\]|]+)\]\]"
                    rf"(?: @(?P<minute>m[0-9]+)| @(?P<day>{DATE})| (?P<page>p\.[0-9]+))?")
WIKI = re.compile(r"\[\[([^\[\]]+)\]\]")
# Categories whose pointer is a review of the line pointed at (contract 4.4).
REVIEWS = ("endorsed", "supersedes", "contradiction")
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]*")
# What the server writes itself, or reads as evidence, and so what the words and the
# "where" of a share may not hold. The list is wider than the server's own.
SERVER_TOKENS = [
    (re.compile(r"#(?:stated|inferred|hunch)"), "a provenance tag"),
    (re.compile(r"\(by:"), "a (by:...) stamp"),
    (re.compile(r"src:"), "a src: citation"),
    (re.compile(r"@effective"), "an @effective qualifier"),
    (re.compile(r"\(unsourced"), "an unsourced marker"),
    # The next two are words the server may write, and the preview does not carry.
    (re.compile(rf"\({DATE}\)"), "a date in brackets"),
    (re.compile(r"code://"), "a code anchor, which is evidence (PROPOSAL.md, decision 9)"),
]
NOT_FOUND = "no such note or line in your private notes"
SOURCE_NOTE = ("a note under sources/ is an immutable source: only an observation line of "
               "a derived note is shared this way")
UNREADABLE = ("this prototype does not read that note as the server would (a fenced code "
              "block, or bytes that are not UTF-8)")
SCHEMA = "this prototype reads a root whose exograph.toml says schema = 2"

RECALL = [
    "The line stays in the note. Exograph never edits or removes a line (contract 4).",
    "The vault's write log keeps the line, and so does its git history once the vault "
    "is committed (contract 5.2, 7.7).",
    "Everyone who reads the vault may already have it in an answer, a transcript, a note "
    "of their own, a clone or a backup.",
    "You can replace it with a new line that supersedes it. Readers then see both.",
]


def afterwards(vault):
    """What happens after a share into a team's vault, or into the organisation's."""
    if vault == "org":
        leaving = ("Everyone in the organisation reads this vault. Someone who leaves a "
                   "team still reads the line. Someone who leaves the organisation no "
                   "longer finds it in new sessions.")
        members = "Anyone in the organisation"
    else:
        leaving = "If a reader leaves the team, new sessions of theirs no longer find the line."
        members = "Any member of the team"
    return [
        "A correction in your private note does not reach the shared line. Correct the "
        "shared line with a second share that supersedes it.",
        leaving + " What they were served before stays with them.",
        "If you leave the organisation, the line stays, with you as its author. New "
        f"sessions of yours are refused. {members} can supersede the line. Nobody reaches "
        "your private note.",
        "A local server that was already running, a reader's or yours, goes on reading and "
        "writing until it is closed.",
    ]


@dataclasses.dataclass(frozen=True)
class Draft:
    """What the sharer asks for. `text` and `category` default to those of a selected
    line in the form the server writes; of any other line they must be given."""
    sharer: str
    note: str
    line: str
    to_vault: str
    to_note: str
    today: str
    where: str | None = None
    text: str | None = None
    category: str | None = None
    client: str | None = None


@dataclasses.dataclass
class Preview:
    blocks: list
    # For the sharer's eyes only.
    selected: dict | None = None
    stays_private: list = dataclasses.field(default_factory=list)
    # What crosses into the team vault, and who reads it there.
    request: dict | None = None
    line: str | None = None
    line_id: str | None = None
    author: dict | None = None
    destination: dict | None = None
    readers: dict | None = None
    links: list = dataclasses.field(default_factory=list)
    warnings: list = dataclasses.field(default_factory=list)
    # What the sharer is told with it.
    assumptions: list = dataclasses.field(default_factory=list)
    cannot_be_recalled: list = dataclasses.field(default_factory=list)
    afterwards: list = dataclasses.field(default_factory=list)

    @property
    def ok(self):
        return not self.blocks


def organisation(root):
    """People and agents of a root, as its config names them. The config is taken to be
    one the server starts on: of its rules only the schema is checked here."""
    config = tomllib.loads((Path(root) / "exograph.toml").read_text(encoding="utf-8"))
    return {"people": config.get("people", {}), "agents": config.get("agents", {}),
            "schema": config.get("schema")}


def line_id(line):
    """Contract 4.4: the first 12 hex digits of the SHA-256 of the line without its
    leading whitespace, its `- ` marker and its trailing whitespace."""
    body = line.lstrip(SPACE)
    body = body[2:] if body.startswith("- ") else body
    return hashlib.sha256(body.rstrip(SPACE).encode()).hexdigest()[:12]


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def listed(directory, name):
    """The entry of a directory with exactly this name, or None. The name is looked for
    in the listing and never opened as given, so that on a file system that folds names
    `aLice` is not taken for `alice` (contract 7.2, row 90)."""
    try:
        with os.scandir(directory) as entries:
            return next((entry for entry in entries if entry.name == name), None)
    except OSError:
        return None


def directory_of(root, *names):
    """The directory `names` lead to from the root, or None: each a real directory of
    exactly that name, none a symbolic link."""
    directory = Path(root)
    for name in names:
        entry = listed(directory, name)
        if entry is None or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            return None
        directory = Path(entry.path)
    return directory


def read_file(entry):
    with os.fdopen(os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
        return file.read()


def notes_of(root, vault):
    """{path: bytes} of a vault's notes, walked as the server walks it (`walk_from` in
    src/vault/index.rs): no symbolic link is followed, here or on the way down from the
    root, and directories whose name starts with a dot are left out. Notes over 8 MiB,
    which the server does not index, are left out too, and so is what cannot be read."""
    start = directory_of(root, "vaults", *vault.split("/"))
    found, pending = {}, [] if start is None else [(start, "")]
    while pending:
        directory, prefix = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if not entry.name.startswith("."):
                            pending.append((Path(entry.path), prefix + entry.name + "/"))
                    elif (entry.is_file(follow_symlinks=False) and entry.name.endswith(".md")
                          and entry.stat(follow_symlinks=False).st_size <= MAX_NOTE_BYTES):
                        try:
                            found[prefix + entry.name] = read_file(entry)
                        except OSError:
                            pass
        except OSError:
            pass
    return found


def category_of(line):
    """The category of an observation line, or None for any other line, as
    `observation_head` in src/vault/parse.rs reads it. `[ ]`, `[x]` and `[-]` are
    checkboxes (contract 4.2)."""
    rest = line.lstrip(SPACE)
    close = rest.find("]")
    if not rest.startswith("- [") or close < 0:
        return None
    category, after = rest[3:close], rest[close + 1:]
    if (not category.strip(SPACE) or category in ("x", "X", "-")
            or not after.startswith(" ") or not after.strip(SPACE)):
        return None
    return category


def observations(data):
    """(line number, line) of the observation lines of a derived note, or None when this
    prototype does not read the note as the server would. Frontmatter is the server's
    (`frontmatter::parse`). The server's rules for fenced code are not written again:
    a note with a line that starts a fence is not read at all."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = [line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")]
    start = 0
    if lines and lines[0].lstrip("\ufeff").rstrip(SPACE) == "---":
        end = next((i for i in range(1, len(lines))
                    if lines[i].rstrip(SPACE) in ("---", "...")), None)
        start = 0 if end is None else end + 1
    if any(line.lstrip(SPACE).startswith(("```", "~~~")) for line in lines[start:]):
        return None
    return [(number, line) for number, line in enumerate(lines[start:], start + 1)
            if category_of(line)]


def hard_to_see(char):
    """A character a person reading the preview may not see, or may take for a space.
    Everything the server refuses in a line (`unsafe_in_a_line`: controls, line
    separators, text-direction marks, U+200B, U+2060, U+FEFF) and more, which the server
    writes: every other format character, such as the joiners and the tag characters,
    spaces other than U+0020, variation selectors, blank letters, and code points that
    are unassigned or for private use. No such list is complete, so `render` also spells
    out every character outside ASCII."""
    code = ord(char)
    return (unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
            or (unicodedata.category(char) == "Zs" and char != " ")
            or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF
            or 0x180B <= code <= 0x180F
            or code in (0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0))


def unseen(what, value):
    codes = sorted({f"U+{ord(char):04X}" for char in value if hard_to_see(char)})
    return [f"{what} hold a line break, a control character or a character that is hard "
            f"to see ({', '.join(codes)})"] if codes else []


def taken_apart(line):
    """The parts of a line in the form `note_append` writes, or None for any other
    line, of which nothing is carried. The form is the writer's, whole: a line and
    words within its limits, a category it writes, a stamp with an author id and a real
    day, real dates, a validity that ends after it starts, and either the unsourced
    marker or one to twenty sources, each written as the writer writes it and none
    twice, not both and not neither.

    The form cannot say who wrote a line: a person can type one that passes. What the
    preview then carries is what it shows."""
    match = CANONICAL.fullmatch(line)
    if not match or len(line.encode()) > MAX_LINE_BYTES:
        return None
    parts = match.groupdict()
    stamp_day = parts["by"].rsplit(" ", 1)[1]
    dates = [parts[key] for key in ("at", "from", "to", "date") if parts[key]]
    cited = list(SOURCE.finditer(parts["sources"]))
    places = [(source["title"], source["minute"] or source["day"] or source["page"])
              for source in cited]
    where, text = parts["where"], parts["text"]
    sound = (parts["category"] not in ("x", "superseded")
             and len(stamp_day) == 10 and first_day(stamp_day) is not None
             and all(first_day(date) is not None for date in dates)
             and (not parts["to"] or first_day(parts["to"]) > first_day(parts["from"]))
             # Sources: every one read whole, a full real day where a day is cited.
             and "".join(source[0] for source in cited) == parts["sources"]
             and len(cited) <= MAX_SOURCES and len(set(places)) == len(places)
             and all(title == title.strip(SPACE) and len(title) <= MAX_WHERE_CHARS
                     and not unseen("", title) for title, _ in places)
             and all(len(source["day"]) == 10 and first_day(source["day"]) is not None
                     for source in cited if source["day"])
             and bool(cited) != (where is not None)
             and (where is None or (where == where.strip(SPACE) and not check_where(where)))
             # The words: within the writer's limits, and holding no token of its own.
             and text == text.strip(SPACE) and len(text) <= MAX_TEXT_CHARS
             and not unseen("", text)
             and not any(token.search(text) for token, _ in SERVER_TOKENS[:5]))
    return parts if sound else None


def corrected_by(notes, selected):
    """(note, line id) of the lines of a vault that supersede the line `selected`: the
    validity such a line gives the older one (contract 4.4) is written on neither."""
    points = re.compile(rf"#\^{selected}\s*(?:\||\]\])")
    return [(path, line_id(line)) for path, data in sorted(notes.items())
            for _, line in observations(data) or []
            if category_of(line) in ("supersedes", "superseded") and points.search(line)]


def first_day(value):
    """The first day of a YYYY, YYYY-MM or YYYY-MM-DD date, or None if it is no date."""
    if not re.fullmatch(DATE, value):
        return None
    try:
        return datetime.date(int(value[:4]), int(value[5:7] or 1), int(value[8:10] or 1))
    except ValueError:
        return None


def links_in(text, notes):
    """Every [[link]] in the words, with the team note it opens, if this prototype is
    sure of it: the target is the exact path of a note, with or without `.md`, which is
    what the server tries first. A pointer to a line opens only if that note is a derived
    note that holds a line of that id. Titles, file names alone, headings and `./` are
    not tried: the server may resolve them, and the prototype blocks them."""
    found = []
    for match in WIKI.finditer(text):
        target, pointed = match[1].split("|")[0].strip(SPACE), None
        head, mark, tail = target.rpartition("#^")
        if mark and re.fullmatch("[0-9a-f]{12}", tail):
            target, pointed = head.strip(SPACE), tail
        opens = None
        if target and "#" not in target and not target.startswith(("/", "./")):
            opens = next((path for path in (target, target + ".md") if path in notes), None)
        if opens is not None and pointed is not None:
            held = None if opens.split("/")[0] == "sources" else observations(notes[opens])
            if pointed not in [line_id(line) for _, line in held or []]:
                opens = None
        found.append({"link": match[0], "opens": opens})
    return found


def readers_of(org, vault):
    """Who reads a vault now, by contract 7.3: people and agents as themselves, and each
    agent that reads it when acting for one of them. Every caller that reads the vault
    is one of these, alone or in a chain: a chain's reach is fixed by its first identity
    and only narrowed by each later agent."""
    people = sorted(p for p in org["people"] if reach.can_read(org, [p], vault))
    agents = sorted(a for a in org["agents"] if reach.can_read(org, [a], vault))
    acting = {a: [first for first in people + agents
                  if first != a and reach.can_read(org, [first, a], vault)]
              for a in sorted(org["agents"])}
    return {"people": people, "agents": agents,
            "acting": {a: firsts for a, firsts in acting.items() if firsts}}


def one_line(value):
    """What the server keeps of a client's name (`one_line` in src/vault/authors.rs):
    controls become spaces, runs of whitespace collapse, and nothing is None."""
    cleaned = "".join(" " if unicodedata.category(char) == "Cc" else char for char in value)
    return " ".join(cleaned.split()) or None


def author_of(sharer, client):
    """The author record of a person writing directly over stdio (contract 7.5)."""
    record = {"actor": "person:" + sharer, "chain": ["person:" + sharer], "owners": {},
              "identity_trust": "local", "kind": "human", "origin": "record"}
    client = one_line(client or "")
    if client:
        record.update(harness=client, harness_trust="client-reported")
    return dict(record, id=author_id(record))


def record_of(author):
    """The record file the server writes for this author, up to its `created` day, when
    no value needs quoting as YAML. A record with a quoted value is not matched, and
    blocks the share."""
    lines = ["---", "type: author", f"id: {author['id']}", f"kind: {author['kind']}",
             f"actor: {author['actor']}", f"chain: {' > '.join(author['chain'])}",
             f"identity_trust: {author['identity_trust']}"]
    if "harness" in author:
        lines += [f"harness: {author['harness']}", f"harness_trust: {author['harness_trust']}"]
    return "\n".join(lines) + "\n"


def fold(name):
    """A name as a file system that folds names may compare it."""
    kept = "".join(char for char in name if not hard_to_see(char))
    return unicodedata.normalize("NFKC", kept).casefold()


def spelled(directory, name):
    """The entry of exactly this name, and whether the directory holds another that a
    folding file system would open by it. The server opens its own files by name."""
    try:
        with os.scandir(directory) as entries:
            same = [entry for entry in entries if fold(entry.name) == fold(name)]
    except OSError:
        return None, True
    exact = next((entry for entry in same if entry.name == name), None)
    return exact, len(same) > (exact is not None)


def check_record(root, vault, author):
    """An author record of this id that the vault already holds must be this author's,
    byte for byte. Any other is one the server would refuse, or answer with another id:
    a record of other bytes, a link, a file in place of a directory, or a name that
    differs from the expected one only in case or in characters hard to see."""
    refusal = [f"{vault} already holds an author record {author['id']} that is not exactly "
               "the one this share would be written under: the server would refuse the "
               "write, or give the line another author id"]
    held = directory_of(root, "vaults", *vault.split("/"))
    if held is None:
        return []  # No vault: the destination is blocked for that.
    for name in (".exograph", "authors", author["id"] + ".md"):
        entry, clash = spelled(held, name)
        if clash:
            return refusal
        if entry is None:
            return []  # No record yet.
        if name.endswith(".md"):
            break
        held = directory_of(held, name)
        if held is None:
            return refusal  # A link, or a file, where the server keeps a directory.
    try:
        mine = (not entry.is_symlink() and entry.is_file(follow_symlinks=False)
                and re.fullmatch(re.escape(record_of(author).encode())
                                 + rb"created: [0-9]{4}-[0-9]{2}-[0-9]{2}\n---\n",
                                 read_file(entry)) is not None)
    except OSError:
        mine = False
    return [] if mine else refusal


def tokens_in(what, value):
    return [f"{what} hold {token}: say it in plain words, or leave it out"
            for pattern, token in SERVER_TOKENS if pattern.search(value)]


def check_text(text):
    if not text:
        return ["the words to share are empty"]
    if len(text) > MAX_TEXT_CHARS:
        return [f"the words are longer than {MAX_TEXT_CHARS} characters"]
    return unseen("the words", text) or tokens_in("the words", text)


def check_where(where):
    if where is None:
        return ["say where this was decided (--where): the team line carries your own "
                "words for it, and nothing of the private line's evidence"]
    if not where or len(where) > MAX_WHERE_CHARS or any(char in "()[]" for char in where):
        return [f"--where is one line of at most {MAX_WHERE_CHARS} characters, without "
                "brackets"]
    return unseen("the words of --where", where) or tokens_in("the words of --where", where)


def plain_path(note):
    """A note path this prototype is sure the server writes: plain ASCII names, not
    under sources/. The server allows more, and checks look-alikes of `sources`."""
    parts = note.split("/")
    return (len(note) <= MAX_PATH_BYTES and note.endswith(".md")
            and all(SEGMENT.fullmatch(part) for part in parts)
            and not (len(parts) > 1 and parts[0].casefold() == "sources"))


def left_behind(parts, note, others):
    """What stays in the private note, in the sharer's own terms."""
    if parts is None:
        stays = ["everything on the selected line: it is not in the form Exograph writes, "
                 "so only the words and the category you typed are sent"]
    else:
        stays = [f"who wrote the line and when: (by:{parts['by']})",
                 f"its provenance tag #{parts['provenance']}: the team line is stated by you"]
        for source in re.findall(r"src:\[\[[^\[\]]+\]\](?: @\S+| p\.[0-9]+)?", parts["sources"]):
            stays.append(f"its source {source}: the team cannot open it, so the team line "
                         "does not cite it")
        if parts["where"] is not None:
            stays.append(f"where it was said: {parts['where']}")
    stays.append(f"the rest of the note ({others} other observation "
                 f"line{'' if others == 1 else 's'}), its title and its path {note}")
    stays.append("what your sessions were served before: the request goes in a session "
                 "of its own, which has been served nothing")
    return stays


def preview(root, draft):
    """The preview of one share. Reads files under `root` and changes none."""
    org = organisation(root)
    sharer = draft.sharer
    if org["schema"] != 2:
        return Preview([SCHEMA])
    if sharer not in org["people"]:
        return Preview([f"{sharer!r} is not a person of this organisation: a share is "
                        "confirmed by a person, acting directly"])
    mine = reach.default_vault(org, [sharer])
    result = Preview([])

    # The selection: one observation line of a derived note in the sharer's own vault.
    if draft.note.split("/")[0] == "sources":
        return Preview([SOURCE_NOTE])
    private = notes_of(root, mine)
    data = private.get(draft.note)
    if data is None:
        return Preview([NOT_FOUND])
    lines = observations(data)
    if lines is None:
        return Preview([UNREADABLE])
    chosen = [(number, line) for number, line in lines if line_id(line) == draft.line]
    if not chosen:
        return Preview([NOT_FOUND])
    number, line = chosen[0]
    result.selected = {"vault": mine, "note": draft.note, "line": number,
                       "line_id": draft.line, "text": line.strip(SPACE)}
    parts = taken_apart(line.strip(SPACE))
    result.stays_private = left_behind(parts, draft.note, len(lines) - len(chosen))
    result.warnings = [
        f"Your own notes correct this line: {path} · {later} supersedes it. The shared "
        "line would be the decision as it was, with no end to its validity."
        for path, later in corrected_by(private, draft.line)]

    # The destination: a note that exists in a vault the sharer writes, other than the
    # private one. Its bytes are read once, for the checksum and for what links open.
    vault = draft.to_vault
    if vault == mine or vault.split("/")[0] not in ("team", "org") or not reach.can_write(
            org, [sharer], vault):
        # The same words whether or not the vault exists (7.8 row 36).
        result.blocks.append(f"you cannot share into {vault}: it is not a team or "
                             "organisation vault that you write")
        return result
    team_notes = notes_of(root, vault)
    result.readers = readers_of(org, vault)
    if not plain_path(draft.to_note):
        result.blocks.append(f"{draft.to_note!r} is not a note path this prototype shares "
                             "into: plain names, ending in .md, not under sources/")
    elif draft.to_note not in team_notes:
        result.blocks.append(f"{draft.to_note} is not a note of {vault}: this prototype "
                             "shares into a note the team already has")
    elif observations(team_notes[draft.to_note]) is None:
        # The server writes the line where the note's own lines are, and refuses when
        # that is inside a fence.
        result.blocks.append(f"{draft.to_note}: {UNREADABLE}")
    else:
        result.destination = {"vault": vault, "note": draft.to_note}

    # The words, and what they would open for the team.
    text = draft.text if draft.text is not None else parts["text"] if parts else None
    category = draft.category or (parts["category"] if parts else None)
    if text is None or category is None:
        result.blocks.append("the selected line is not in the form Exograph writes: type "
                             "the words and the category to share (--text, --category)")
        return result
    text = text.strip(SPACE)
    result.blocks += check_text(text)
    result.links = links_in(text, team_notes)
    for link in result.links:
        if link["opens"] is None:
            result.blocks.append(
                f"{link['link']} is not the path of a note, or a line, that {vault} holds: "
                "say it in plain words, leave it out, or link by the note's path")
    if not re.fullmatch(CATEGORY, category) or category == "x":
        result.blocks.append(f"category {category!r} is not one the server writes")
    category = "supersedes" if category == "superseded" else category
    if category in REVIEWS and not any("#^" in link["link"] and link["opens"]
                                       for link in result.links):
        result.blocks.append(
            f"a line of category {category} is about the line it points at, and these "
            f"words point at no line of {vault}: point at the team's line "
            "([[path of the note#^line id]]), or choose another category")
    where = draft.where.strip(SPACE) if draft.where is not None else None
    result.blocks += check_where(where)
    carried = {"date": parts["date"]} if parts else {}
    if parts and (parts["at"] or parts["from"]):
        carried["effective_from"] = parts["at"] or parts["from"]
        if parts["to"]:
            carried["effective_to"] = parts["to"]
    if first_day(draft.today) is None or len(draft.today) != 10:
        result.blocks.append(f"today {draft.today!r} is not a day")
    author = author_of(sharer, draft.client)
    result.blocks += unseen("the client's name", author.get("harness", ""))
    result.blocks += check_record(root, vault, author)
    if result.blocks:
        return result

    # The request, and the line it writes (contract 4.2, in the server's order).
    observation = {"category": category, "text": text, "provenance": "stated",
                   "unsourced": where, **carried}
    request = {"vault": vault, "note": draft.to_note,
               "expected_checksum": checksum(team_notes[draft.to_note]),
               "observations": [observation]}
    effective = ""
    if "effective_to" in carried:
        effective = f"@effective[{carried['effective_from']},{carried['effective_to']}) "
    elif "effective_from" in carried:
        effective = f"@effective:{carried['effective_from']} "
    written = (f"- [{category}] {effective}{text} #stated (by:{sharer}@{author['id']} "
               f"{draft.today}) (unsourced - owner fiat, {where}) "
               f"({carried.get('date', draft.today)})")
    size = len(written.encode())
    if size > MAX_LINE_BYTES:
        result.blocks.append(f"the line would be {size} bytes long: a line is at most "
                             f"{MAX_LINE_BYTES}")
    elif len(team_notes[draft.to_note]) + size + 64 > MAX_NOTE_BYTES:
        # The line, its line end and a heading the server may add (insert_block).
        result.blocks.append(f"{draft.to_note} would grow past {MAX_NOTE_BYTES} bytes")
    if result.blocks:
        return result
    result.request, result.line, result.line_id, result.author = (
        request, written, line_id(written), author)
    client = author.get("harness", "a client that reports no name")
    result.assumptions = [
        "The server sets both ids and the day. They are as shown only if "
        f"{client} sends the request on {draft.today}, over stdio.",
        "The server is the judge. A request it refuses for what it says writes nothing. "
        "A write that fails part-way can leave the line in the vault's write log, which "
        "is written first (contract 5.2)."]
    result.cannot_be_recalled = RECALL
    result.afterwards = afterwards(vault)
    return result


def team_view(result):
    """What a reader of the team vault is shown. Built from what crosses, and from
    nothing else of the preview."""
    author = result.author
    client = author.get("harness", "a client that reports no name")
    return "\n".join([
        f"{result.request['vault']} · {result.request['note']}",
        result.line,
        f"written by {author['actor']} ({author['kind']}), acting directly, "
        f"{author['identity_trust']} identity, sent with {client}",
        f"line id {result.line_id}, author id {author['id']}"])


def render(result):
    """The preview as the sharer reads it."""
    out = ["SHARE PREVIEW. Nothing has been written.", ""]
    if result.selected:
        chosen = result.selected
        out += [f"From your private note  {chosen['vault']} · {chosen['note']} · "
                f"line {chosen['line']} ({chosen['line_id']})",
                "  " + chosen["text"]]
        out += ["  NOTE. " + warning for warning in result.warnings] + [""]
    if result.blocks:
        out += ["BLOCKED. Nothing can be sent until each of these is settled:"]
        out += ["  - " + block for block in result.blocks]
        if result.stays_private:
            out += ["", "Stays in your private notes, whatever you decide:"]
            out += ["  - " + item for item in result.stays_private]
        return "\n".join(out)
    readers = result.readers
    acting = [f"{agent} (for {', '.join(firsts)})" for agent, firsts in readers["acting"].items()]
    out += ["What the team will see"]
    out += ["  " + line for line in team_view(result).split("\n")]
    for link in result.links:
        out.append(f"  {link['link']} opens {result.request['vault']} · {link['opens']}"
                   " for them, whatever it opens in your own notes")
    if not result.line.isascii():
        out.append("  with every character outside ASCII spelled out:")
        out.append("  " + result.line.encode("ascii", "backslashreplace").decode())
    out += ["  " + line for line in result.assumptions]
    out += ["", "Who can read it once written",
            "  people                 " + ", ".join(readers["people"]),
            "  agents, as themselves  " + (", ".join(readers["agents"]) or "none"),
            "  agents, for another    " + (", ".join(acting) or "none"),
            "  and whoever is given access to this vault later.",
            "", "Stays in your private notes (not sent)"]
    out += ["  - " + item for item in result.stays_private]
    out += ["", "Cannot be recalled once written"]
    out += ["  - " + item for item in result.cannot_be_recalled]
    out += ["", "Afterwards"] + ["  - " + item for item in result.afterwards]
    out += ["", "To share, a person sends exactly this as note_append, in a new session:",
            json.dumps(result.request, indent=2, ensure_ascii=False)]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", default=FIXTURE, help="an Exograph root (default: the fixture)")
    parser.add_argument("--as", dest="sharer", required=True, help="the person who shares")
    parser.add_argument("--note", required=True, help="path of the private note")
    parser.add_argument("--line", help="id of the line to share; without it, the lines are listed")
    parser.add_argument("--to", dest="to_vault", help="the vault to share into: team/platform")
    parser.add_argument("--into", dest="to_note", help="path of a note that exists there")
    parser.add_argument("--text", help="the words to share, instead of the line's own")
    parser.add_argument("--category", help="category of the team line (default: the line's own)")
    parser.add_argument("--where", help="where it was decided, in your words")
    parser.add_argument("--today", default=datetime.date.today().isoformat())
    parser.add_argument("--client", help="name and version of the client that will send the write")
    parser.add_argument("--json", action="store_true", help="print the preview as JSON")
    args = parser.parse_args()
    if args.line is None:
        org = organisation(args.root)
        data = (notes_of(args.root, "person/" + args.sharer).get(args.note)
                if args.sharer in org["people"] else None)
        lines = observations(data) if data is not None else None
        if lines is None or org["schema"] != 2:
            print(SCHEMA if org["schema"] != 2 else NOT_FOUND if data is None else UNREADABLE)
            return 2
        for number, line in lines:
            print(f"{line_id(line)}  line {number}: {line.strip(SPACE)}")
        return 0
    if not args.to_vault or not args.to_note:
        parser.error("--line needs --to and --into")
    result = preview(args.root, Draft(
        sharer=args.sharer, note=args.note, line=args.line, to_vault=args.to_vault,
        to_note=args.to_note, today=args.today, where=args.where, text=args.text,
        category=args.category, client=args.client))
    print(json.dumps({"ok": result.ok, **dataclasses.asdict(result)}, indent=2,
                     ensure_ascii=False) if args.json else render(result))
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
