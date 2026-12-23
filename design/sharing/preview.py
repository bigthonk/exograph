#!/usr/bin/env python3
"""What a team would see if one line of a private note were shared with it.

    python3 design/sharing/preview.py --as alice --note projects/peregrine.md
    python3 design/sharing/preview.py --as alice --note projects/peregrine.md \\
        --line ab17905c6c29 --to team/platform --into projects/peregrine.md \\
        --where "platform planning 2026-12-09" --client "share-preview 1"

A design prototype for issue 421 (PROPOSAL.md). It reads the files of an Exograph root
and writes nothing: no server, no index, no network. It answers with the one
`note_append` request that would make the share, and the line that request writes, or
with the reasons the share is blocked. Sending the request is not this program's work.

The team line is built, not copied. It holds the category, the validity dates, the words
and the observation date of the selected line, as the preview shows them, and what the
sharer adds: where it was decided. Its author is the sharer. Nothing else of the private
note is read into the request: not the stamp, the provenance tag, the sources, the
unsourced marker, the other lines, the title or the path.

It is deliberately narrower than the server, so that what it lets through is written as
shown. It blocks what it cannot be sure of: a link that is not the exact path of a team
note, a code anchor, a date in brackets, a note with a fenced code block, a destination
that does not exist yet. README.md lists these limits.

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
MAX_PATH_BYTES = 1024
DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"
# Unicode White_Space, which is what the server trims.
SPACE = (" \t\n\x0b\x0c\r\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
         "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")

# The line `note_append` writes (contract 4.2): category, @effective, text, provenance,
# stamp, sources or the unsourced marker, observation date. Only a line of this form is
# taken apart. Of any other line nothing is carried.
CANONICAL = re.compile(
    r"- \[(?P<category>[^\]]+)\] "
    rf"(?:@effective(?::(?P<at>{DATE})|\[(?P<from>{DATE}),(?P<to>{DATE})?\)) )?"
    r"(?P<text>.+?)"
    r" #(?P<provenance>stated|inferred|hunch)"
    rf" \(by:(?P<by>[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{{8}})? {DATE})\)"
    rf"(?P<sources>(?: src:\[\[[^\[\]]+\]\](?: @m[0-9]+| @{DATE}| p\.[0-9]+)?)*)"
    r"(?: \(unsourced - owner fiat, (?P<where>[^)]*)\))?"
    rf" \((?P<date>{DATE})\)"
)
WIKI = re.compile(r"\[\[([^\[\]]+)\]\]")
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]*")
# What the server writes itself, or reads as evidence, and so what the words and the
# "where" of a share may not hold. The list is wider than the server's own.
SERVER_TOKENS = [
    (re.compile(r"#(?:stated|inferred|hunch)"), "a provenance tag"),
    (re.compile(r"\(by:"), "a (by:...) stamp"),
    (re.compile(r"src:"), "a src: citation"),
    (re.compile(r"@effective"), "an @effective qualifier"),
    (re.compile(r"\(unsourced"), "an unsourced marker"),
    (re.compile(rf"\({DATE}\)"), "a date in brackets"),
    (re.compile(r"code://"), "a code anchor, which is evidence (PROPOSAL.md, decision 9)"),
]
NOT_FOUND = "no such note or line in your private notes"
SOURCE_NOTE = ("a note under sources/ is an immutable source: only an observation line of "
               "a derived note is shared this way")
UNREADABLE = ("this prototype does not read that note as the server would (a fenced code "
              "block, or bytes that are not UTF-8)")

RECALL = [
    "The line stays in the team note. Exograph never edits or removes a line (contract 4).",
    "The team vault's write log keeps the line, and so does its git history once the "
    "vault is committed (contract 5.2, 7.7).",
    "Everyone who reads the vault may already have it in an answer, a transcript, a note "
    "of their own, a clone or a backup.",
    "You can replace it with a new line that supersedes it. Readers then see both.",
]
AFTER = [
    "A correction in your private note does not reach the team line. Correct the team "
    "line with a second share that supersedes it.",
    "If a reader leaves the team, new sessions of theirs no longer find the line. What "
    "they were served before stays with them.",
    "If you leave, the line stays, with you as its author. New sessions of yours are "
    "refused. Any member of the team can supersede the line. Nobody reaches your private "
    "note.",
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

    @property
    def ok(self):
        return not self.blocks


def organisation(root):
    config = tomllib.loads((Path(root) / "exograph.toml").read_text(encoding="utf-8"))
    return {"people": config.get("people", {}), "agents": config.get("agents", {})}


def line_id(line):
    """Contract 4.4: the first 12 hex digits of the SHA-256 of the line without its
    leading whitespace, its `- ` marker and its trailing whitespace."""
    body = line.lstrip(SPACE)
    body = body[2:] if body.startswith("- ") else body
    return hashlib.sha256(body.rstrip(SPACE).encode()).hexdigest()[:12]


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def notes_of(root, vault):
    """{path: bytes} of a vault's notes, walked as the server walks it (`walk_from` in
    src/vault/index.rs): no symbolic link is followed, here or on the way down from the
    root, and directories whose name starts with a dot are left out. Notes over 8 MiB,
    which the server does not index, are left out too."""
    directory = Path(root)
    for part in ("vaults", *vault.split("/")):
        directory = directory / part
        if directory.is_symlink() or not directory.is_dir():
            return {}
    found, pending = {}, [(directory, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not entry.name.startswith("."):
                        pending.append((Path(entry.path), prefix + entry.name + "/"))
                elif (entry.is_file(follow_symlinks=False) and entry.name.endswith(".md")
                      and entry.stat(follow_symlinks=False).st_size <= MAX_NOTE_BYTES):
                    with os.fdopen(os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW),
                                   "rb") as file:
                        found[prefix + entry.name] = file.read()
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


def unsafe(char):
    """A character the server refuses in a line: controls, line separators, text-direction
    marks and the invisible U+200B, U+2060 and U+FEFF."""
    return (unicodedata.category(char) == "Cc"
            or char in "\u2028\u2029\u200e\u200f\u200b\u2060\ufeff"
            or "\u202a" <= char <= "\u202e" or "\u2066" <= char <= "\u2069")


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


def author_of(sharer, client):
    """The author record of a person writing directly over stdio (contract 7.5)."""
    record = {"actor": "person:" + sharer, "chain": ["person:" + sharer], "owners": {},
              "identity_trust": "local", "kind": "human", "origin": "record"}
    if client:
        record.update(harness=client, harness_trust="client-reported")
    return dict(record, id=author_id(record))


def tokens_in(what, value):
    return [f"{what} hold {token}: say it in plain words, or leave it out"
            for pattern, token in SERVER_TOKENS if pattern.search(value)]


def check_text(text):
    if not text:
        return ["the words to share are empty"]
    if any(unsafe(char) for char in text):
        return ["the words hold a line break, a control character or an invisible or "
                "text-direction character"]
    if len(text) > MAX_TEXT_CHARS:
        return [f"the words are longer than {MAX_TEXT_CHARS} characters"]
    return tokens_in("the words", text)


def check_where(where):
    if where is None:
        return ["say where this was decided (--where): the team line carries your own "
                "words for it, and nothing of the private line's evidence"]
    if (not where or len(where) > MAX_WHERE_CHARS
            or any(unsafe(char) or char in "()[]" for char in where)):
        return [f"--where is one line of at most {MAX_WHERE_CHARS} characters, without "
                "brackets"]
    return tokens_in("the words of --where", where)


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
    if sharer not in org["people"]:
        return Preview([f"{sharer!r} is not a person of this organisation: a share is "
                        "confirmed by a person, acting directly"])
    mine = reach.default_vault(org, [sharer])
    result = Preview([])

    # The selection: one observation line of a derived note in the sharer's own vault.
    if draft.note.split("/")[0] == "sources":
        return Preview([SOURCE_NOTE])
    data = notes_of(root, mine).get(draft.note)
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
    match = CANONICAL.fullmatch(line.strip(SPACE))
    parts = match.groupdict() if match else None
    result.stays_private = left_behind(parts, draft.note, len(lines) - len(chosen))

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
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", category) or category == "x":
        result.blocks.append(f"category {category!r} is not one the server writes")
    category = "supersedes" if category == "superseded" else category
    where = draft.where.strip(SPACE) if draft.where is not None else None
    result.blocks += check_where(where)
    carried = {"date": parts["date"]} if parts else {}
    if parts and (parts["at"] or parts["from"]):
        carried["effective_from"] = parts["at"] or parts["from"]
        if parts["to"]:
            carried["effective_to"] = parts["to"]
    if first_day(draft.today) is None or len(draft.today) != 10:
        result.blocks.append(f"today {draft.today!r} is not a day")
    days = {field: first_day(value) for field, value in carried.items()}
    for field, value in carried.items():
        if days[field] is None:
            result.blocks.append(f"the selected line's {field} {value!r} is not a date")
    if (days.get("effective_to") and days.get("effective_from")
            and days["effective_to"] <= days["effective_from"]):
        result.blocks.append("the selected line's validity ends before it starts")
    if result.blocks:
        return result

    # The request, and the line it writes (contract 4.2, in the server's order).
    observation = {"category": category, "text": text, "provenance": "stated",
                   "unsourced": where, **carried}
    request = {"vault": vault, "note": draft.to_note,
               "expected_checksum": checksum(team_notes[draft.to_note]),
               "observations": [observation]}
    author = author_of(sharer, draft.client)
    effective = ""
    if "effective_to" in carried:
        effective = f"@effective[{carried['effective_from']},{carried['effective_to']}) "
    elif "effective_from" in carried:
        effective = f"@effective:{carried['effective_from']} "
    written = (f"- [{category}] {effective}{text} #stated (by:{sharer}@{author['id']} "
               f"{draft.today}) (unsourced - owner fiat, {where}) "
               f"({carried.get('date', draft.today)})")
    result.request, result.line, result.line_id, result.author = (
        request, written, line_id(written), author)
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


def render(result, today=None):
    """The preview as the sharer reads it."""
    out = ["SHARE PREVIEW. Nothing has been written.", ""]
    if result.selected:
        chosen = result.selected
        out += [f"From your private note  {chosen['vault']} · {chosen['note']} · "
                f"line {chosen['line']} ({chosen['line_id']})",
                "  " + chosen["text"], ""]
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
    out += ["  The server sets both ids and the day. They are as shown only if that "
            "client sends",
            f"  the request on {today or 'the day given'}, over stdio, and no other "
            "record of the vault holds the author id.",
            "", "Who can read it once written",
            "  people                 " + ", ".join(readers["people"]),
            "  agents, as themselves  " + (", ".join(readers["agents"]) or "none"),
            "  agents, for another    " + (", ".join(acting) or "none"),
            "  and whoever is given access to this vault later.",
            "", "Stays in your private notes (not sent)"]
    out += ["  - " + item for item in result.stays_private]
    out += ["", "Cannot be recalled once written"] + ["  - " + item for item in RECALL]
    out += ["", "Afterwards"] + ["  - " + item for item in AFTER]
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
        category=args.category, client=args.client))
    print(json.dumps({"ok": result.ok, **dataclasses.asdict(result)}, indent=2,
                     ensure_ascii=False) if args.json else render(result, args.today))
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
