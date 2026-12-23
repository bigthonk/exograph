#!/usr/bin/env python3
"""What a team would see if a decision in a private note were shared with it.

    python3 design/sharing/preview.py --as alice --note projects/peregrine.md
    python3 design/sharing/preview.py --as alice --note projects/peregrine.md \\
        --line ab17905c6c29 --text "Peregrine exports go through the blue queue" \\
        --category decision --date 2026-11-30 --where "platform planning 2026-12-09" \\
        --to team/platform --into projects/peregrine.md --client "share-preview 1"

A design prototype for issue 421 (PROPOSAL.md). It reads the files of an Exograph root
and writes nothing under it: no server, no index, no network. It answers with the one
`note_append` request that would make the share, and the line that request writes, or
with the reasons the share is blocked. Sending the request is not this program's work.

The team line is typed, not copied. It holds what the sharer gives and the preview
shows: the words (an excerpt of the selected line, or the sharer's own), the category,
the date if one is given, and where it was decided. Its author is the sharer. Of the
private note nothing is read into the request. The selected line is read to show it,
to say whether the words are an excerpt of it, and to warn when other notes point at it.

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
DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"
# Unicode White_Space, which is what the server trims.
# The largest number of a vault's write order (`MAX_ORDER` in src/vault/writelog.rs).
MAX_ORDER = 1 << 53
SPACE = (" \t\n\x0b\x0c\r\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
         "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")

# A client name the server keeps as typed, and writes into a record without quoting.
CLIENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{0,199}")
WIKI = re.compile(r"\[\[([^\[\]]+)\]\]")
# What a share may be. Its only evidence is the sharer's word for where it was decided,
# the unsourced marker, which the tool keeps "for a rule or decision the owner states
# directly" (docs/contract/tools-v2.json). The server writes it under any category.
SHARED = ("decision", "rule", "supersedes")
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
        f"sessions of yours are refused. {members} can supersede the line. No new "
        "session of anyone reaches your private note.",
        "A local server that was already running, a reader's or yours, goes on reading and "
        "writing until it is closed.",
    ]


@dataclasses.dataclass(frozen=True)
class Draft:
    """What the sharer asks for. The words and the category are theirs to give: the
    selected line supplies neither."""
    sharer: str
    note: str
    line: str
    to_vault: str
    to_note: str
    today: str
    where: str | None = None
    text: str | None = None
    category: str | None = None
    date: str | None = None
    client: str | None = None


@dataclasses.dataclass
class Preview:
    blocks: list
    # For the sharer's eyes only.
    selected: dict | None = None
    words: str | None = None
    stays_private: list = dataclasses.field(default_factory=list)
    # What crosses into the team vault, and who reads it there.
    request: dict | None = None
    line: str | None = None
    line_escaped: str | None = None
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


def well_named(name):
    """Whether a file name is UTF-8, as the names the server's walk keeps."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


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
                    if entry.is_symlink() or not well_named(entry.name):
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


def lines_of(data):
    """(line number, line) of the lines of a derived note after its frontmatter, or None
    when this prototype does not read the note as the server would. Frontmatter is the
    server's (`frontmatter::parse`). The server's rules for fenced code are not written
    again: a note with a line that starts a fence is not read at all."""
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
    return list(enumerate(lines[start:], start + 1))


def observations(data):
    """(line number, line) of the observation lines of a derived note, or None."""
    lines = lines_of(data)
    return lines and [(number, line) for number, line in lines if category_of(line)]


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


def pointing_at(notes, selected):
    """The notes of a vault that hold a pointer at a line id, read as bytes: in a derived
    note, a source or a fenced block, resolved or not. More than the server counts, so
    that no correction it knows of is missed."""
    mark = b"#^" + selected.encode()
    return sorted(path for path, data in notes.items() if mark in data)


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
    sure of it, and the lines the words point at, as (line id, category). A link opens when its
    target, the part before any `|`, is the exact path of a note, with or without `.md`,
    which is what the server tries first. A pointer to a line opens only if that note is
    a derived note that holds a line of that id. Titles, file names alone, headings and
    `./` are not tried: the server may resolve them, and the prototype blocks them."""
    found, pointed_at = [], []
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
            kinds = [category_of(line) for _, line in held or [] if line_id(line) == pointed]
            pointed_at += [(pointed, kind) for kind in kinds[:1]]
            opens = opens if kinds else None
        found.append({"link": match[0], "opens": opens})
    return found, pointed_at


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


def scalar(value):
    """A value as the server writes it in a record (`write_scalar` in
    src/vault/frontmatter.rs), for an id or a client name held to `CLIENT`: plain,
    or in double quotes when YAML would read the plain form as something else, a word
    such as `null` or a number such as `12345678` or `123e4567`."""
    number = re.fullmatch(r"[+-]?(?:inf|infinity|nan|(?:[0-9]+\.?[0-9]*|\.[0-9]+)"
                          r"(?:e[+-]?[0-9]+)?)", value, re.IGNORECASE | re.ASCII)
    plain = (value.lower() not in ("null", "true", "false", "yes", "no", "on", "off")
             and not number and ": " not in value and " #" not in value
             and not value.endswith(":"))
    return value if plain else f'"{value}"'


def record_of(author):
    """The record file the server writes for this author, up to its `created` day."""
    lines = ["---", "type: author", f"id: {scalar(author['id'])}", f"kind: {author['kind']}",
             f"actor: {author['actor']}", f"chain: {' > '.join(author['chain'])}",
             f"identity_trust: {author['identity_trust']}"]
    if "harness" in author:
        lines += [f"harness: {scalar(author['harness'])}",
                  f"harness_trust: {author['harness_trust']}"]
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


def check_record(root, vault, author, notes):
    """An author record of this id that the vault already holds must be this author's,
    byte for byte. Any other is one the server would refuse, or answer with another id:
    a record of other bytes, a link, a file in place of a directory, or a name that
    differs from the expected one only in case or in characters hard to see. And when
    the vault holds none, no note of it may name the id: the share would create the
    record, and a line stamped with the id would from then on be read as this author's."""
    named = [f"a note of {vault} already names the author id {author['id']}, which has no "
             "record yet: the share would create the record, and change who that line is "
             "read as written by"] if any(
                 b"@" + author["id"].encode() in data for data in notes.values()) else []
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
            return named  # No record yet.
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


def logged(root, vault):
    """Every line the vault's write log may say was written, without the space at its
    end, which the server leaves out when it gives a line of a note to a write
    (`index_one` in src/vault/index.rs). This reads more than the server does, never
    less: every regular file of every directory under `.exograph/writes`, whatever its
    name, and every string of every `lines` of every JSON object a line, whatever else
    the object holds. None when the share must not go on: something there is not what
    the server keeps (a link, a pipe, a file where it keeps a directory, a directory
    that cannot be entered, a name that differs only in case, bytes that are not
    UTF-8), so that it may read another log than this or refuse the write; a line that
    is a JSON list, which the server can read as an entry with its fields in order; a
    write order with no number left; or a line nested deeper than this reader follows.
    A line that is not JSON to its end is no write to the server either, and nothing
    in it counts. A line that is JSON and that the server rejects for what it holds is
    still looked into. A number too long to be a write order is read as the largest."""
    held = directory_of(root, "vaults", *vault.split("/"))
    for name in (".exograph", "writes"):
        if held is None or not os.access(held, os.R_OK | os.X_OK):
            return None
        entry, clash = spelled(held, name)
        if clash:
            return None
        if entry is None:
            return set()  # No log yet.
        held = directory_of(held, name)
    if held is None or not os.access(held, os.R_OK | os.X_OK):
        return None
    lines = set()

    class Pairs(list):
        """A JSON object, as its pairs: a name given twice is kept twice."""

    class NotJson(Exception):
        pass

    def constant(name):
        raise NotJson(name)  # NaN and Infinity, which Python reads and JSON has not.

    try:
        with os.scandir(held) as months:
            for month in list(months):
                if (month.is_symlink() or not month.is_dir(follow_symlinks=False)
                        or not os.access(month.path, os.R_OK | os.X_OK)):
                    return None
                with os.scandir(month.path) as files:
                    for file in list(files):
                        if file.is_symlink() or not file.is_file(follow_symlinks=False):
                            return None
                        for entry in read_file(file).decode("utf-8").split("\n"):
                            try:
                                value = json.loads(
                                    entry.strip(SPACE), object_pairs_hook=Pairs,
                                    parse_constant=constant,
                                    parse_int=lambda digits: (
                                        int(digits) if len(digits) < 18 else MAX_ORDER))
                            except (json.JSONDecodeError, NotJson):
                                continue  # The server takes no such line as a write.
                            if not isinstance(value, (Pairs, list)):
                                continue  # Nor a number, a string or null.
                            if not isinstance(value, Pairs):
                                return None
                            # Only a line that is JSON to its end is looked into.
                            parts = [value]
                            while parts:
                                part = parts.pop()
                                if not isinstance(part, Pairs):
                                    parts += part if isinstance(part, list) else []
                                    continue
                                for key, held in part:
                                    if key == "lines" and type(held) is list:
                                        lines.update(line.rstrip(SPACE) for line in held
                                                     if isinstance(line, str))
                                    if (key == "order" and isinstance(held, (int, float))
                                            and held >= MAX_ORDER):
                                        return None
                                    parts.append(held)
    except (OSError, ValueError, RecursionError):
        return None
    return lines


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


def left_behind(note, others):
    """What stays in the private note, in the sharer's own terms."""
    return ["the selected line: nothing of it is sent but what you typed, not who wrote "
            "it and when, its provenance tag, its sources or the place it names",
            f"the rest of the note ({others} other observation "
            f"line{'' if others == 1 else 's'}), its title and its path {note}",
            "what your sessions were served before: the request goes in a session of its "
            "own, which has been served nothing"]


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
    result.stays_private = left_behind(draft.note, len(lines) - len(chosen))
    result.warnings = [
        f"{path} in your notes points at this line: it may have been corrected, endorsed "
        "or contradicted since. The preview does not work out which, and none of it "
        "travels with the share." for path in pointing_at(private, draft.line)]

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
    elif "## Observations" not in [line for _, line in lines_of(team_notes[draft.to_note])]:
        # The server would add the heading, which can become the note's title and so
        # change what a link elsewhere in the vault opens.
        result.blocks.append(f"{draft.to_note} has no line `## Observations` for the "
                             "share to go under")
    else:
        result.destination = {"vault": vault, "note": draft.to_note}
    sources, clash = spelled(directory_of(root, "vaults", *vault.split("/")), "sources")
    if clash or (sources is not None and (sources.is_symlink()
                                          or not sources.is_dir(follow_symlinks=False))):
        result.blocks.append(f"what {vault} holds under the name sources is not one plain "
                             "directory: the server may refuse to write beside it")

    # The words, and what they would open for the team.
    text, category = draft.text, draft.category
    if text is None or not category:
        result.blocks.append("type the words and the category to share (--text, --category): "
                             "the preview takes neither from the selected line")
        return result
    text = text.strip(SPACE)
    result.words = ("an excerpt of the selected line" if text and text in line
                    else "your own: they are not in the selected line as typed")
    result.blocks += check_text(text)
    result.links, pointed_at = links_in(text, team_notes)
    for link in result.links:
        if link["opens"] is None:
            result.blocks.append(
                f"{link['link']} is not the path of a note, or a line, that {vault} holds: "
                "say it in plain words, leave it out, or link by the note's path")
    category = "supersedes" if category == "superseded" else category
    if category not in SHARED:
        result.blocks.append(
            f"category {category!r}: this prototype shares a decision, a rule, or a line "
            "that supersedes one. The share's only evidence is your word for where it was "
            "decided, which the tool keeps for a rule or decision you state yourself")
    if category == "supersedes" and not pointed_at:
        result.blocks.append(
            "a line of category supersedes replaces the line it points at, and these "
            f"words point at no line of {vault}: point at the team's line "
            "([[path of the note#^line id]]), or choose another category")
    for pointed, kind in pointed_at if category == "supersedes" else []:
        if kind not in (*SHARED, "superseded"):
            result.blocks.append(
                f"the line {pointed} these words would replace is of category {kind}: "
                "this prototype corrects a decision, a rule, or a correction of one")
    where = draft.where.strip(SPACE) if draft.where is not None else None
    result.blocks += check_where(where)
    dated = {} if draft.date is None else {"date": draft.date}
    if draft.date is not None and first_day(draft.date) is None:
        result.blocks.append(f"--date {draft.date!r} is not YYYY, YYYY-MM or YYYY-MM-DD")
    if first_day(draft.today) is None or len(draft.today) != 10:
        result.blocks.append(f"today {draft.today!r} is not a day")
    author = author_of(sharer, draft.client)
    if "harness" in author and not CLIENT.fullmatch(author["harness"]):
        result.blocks.append(
            "the client's name is not one this prototype is sure the server keeps as "
            "typed: letters, digits, spaces and . _ / - only, at most 200 characters")
    result.blocks += check_record(root, vault, author, team_notes)
    if result.blocks:
        return result

    # The request, and the line it writes (contract 4.2, in the server's order).
    observation = {"category": category, "text": text, "provenance": "stated",
                   "unsourced": where, **dated}
    request = {"vault": vault, "note": draft.to_note,
               "expected_checksum": checksum(team_notes[draft.to_note]),
               "observations": [observation]}
    written = (f"- [{category}] {text} #stated (by:{sharer}@{author['id']} "
               f"{draft.today}) (unsourced - owner fiat, {where}) "
               f"({dated.get('date', draft.today)})")
    size = len(written.encode())
    # A line the vault already holds, or already points at, would be the same line to
    # every pointer (contract 4.4): shared again, it has whatever was said about it.
    body, pointer = written[2:].encode(), b"#^" + line_id(written).encode()
    before = logged(root, vault)
    if before is None:
        result.blocks.append(
            f"what {vault} holds under .exograph/writes is not the write log the server "
            "keeps (a link, something that is no directory or file, a name in another "
            "case, bytes that are no text, an entry written as a list), or its write "
            "order is used up: the server may read another log than this prototype, or "
            "refuse the write")
    elif any(body in data or pointer in data for data in team_notes.values()) or written in before:
        result.blocks.append(
            f"{vault} already holds this exact line, in a note or in its write log, or a "
            "pointer at its id: written again it would be one line with the first, with "
            "whatever has been said about it, and the server may take it for the earlier "
            "write")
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
    if not written.isascii():
        result.line_escaped = written.encode("ascii", "backslashreplace").decode()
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
        out += ["  NOTE. " + warning for warning in result.warnings]
        out += ["  The words to share are " + result.words] if result.words else []
        out.append("")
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
    if result.line_escaped:
        out += ["  with every character outside ASCII spelled out:", "  " + result.line_escaped]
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
    parser.add_argument("--text", help="the words to share: an excerpt of the line, or your own")
    parser.add_argument("--category", help="category of the team line: decision, rule, ...")
    parser.add_argument("--date", help="when it was decided (default: the day of the write)")
    parser.add_argument("--where", help="where it was decided, in your words")
    parser.add_argument("--today", default=datetime.date.today().isoformat())
    parser.add_argument("--client", help="name and version of the client that will send the write")
    parser.add_argument("--json", action="store_true", help="print the preview as JSON")
    args = parser.parse_args()
    if args.line is None:
        org = organisation(args.root)
        if org["schema"] != 2:
            print(SCHEMA)  # Before any vault is read.
            return 2
        data = (notes_of(args.root, "person/" + args.sharer).get(args.note)
                if args.sharer in org["people"] else None)
        lines = observations(data) if data is not None else None
        if lines is None:
            print(NOT_FOUND if data is None else UNREADABLE)
            return 2
        for number, line in lines:
            print(f"{line_id(line)}  line {number}: {line.strip(SPACE)}")
        return 0
    if not args.to_vault or not args.to_note:
        parser.error("--line needs --to and --into")
    result = preview(args.root, Draft(
        sharer=args.sharer, note=args.note, line=args.line, to_vault=args.to_vault,
        to_note=args.to_note, today=args.today, where=args.where, text=args.text,
        category=args.category, date=args.date, client=args.client))
    print(json.dumps({"ok": result.ok, **dataclasses.asdict(result)}, indent=2,
                     ensure_ascii=False) if args.json else render(result))
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
