#!/usr/bin/env python3
"""What a team would see if one line of a private note were shared with it.

    python3 design/sharing/preview.py --as alice --note projects/peregrine.md
    python3 design/sharing/preview.py --as alice --note projects/peregrine.md \\
        --line ab17905c6c29 --to team/platform --into projects/peregrine.md \\
        --where "platform planning 2026-12-09"

A design prototype for issue 421 (PROPOSAL.md). It reads the files of an Exograph root
and writes nothing: no server, no index, no network. It answers with the one
`note_append` request that would make the share, and the line that request writes, or
with the reasons the share is blocked. Sending the request is not this program's work.

The team line is built, not copied. It holds the category, the validity dates, the words
and the observation date of the selected line, as the preview shows them, and what the
sharer adds: where it was decided. Its author is the sharer. Nothing else of the private
note is read into the request: not the stamp, the provenance tag, the sources, the
unsourced marker, the other lines, the title or the path.

Python 3.11 or later, standard library only, with the evaluation's reach model
(eval/compare/reach.py) and author id (eval/session.py).
"""

import argparse
import dataclasses
import datetime
import hashlib
import json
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
DATE = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?"

# The line `note_append` writes (contract 4.2): category, @effective, text, provenance,
# stamp, sources or the unsourced marker, observation date. Only a line of this form is
# taken apart. Any other line is shared only as words the sharer types.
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
# What the server writes itself and refuses inside the text of a call. This list is
# wider than the server's: a text the preview lets through must be written as shown.
SERVER_TOKENS = [
    (re.compile(r"#(?:stated|inferred|hunch)"), "a provenance tag"),
    (re.compile(r"\(by:"), "a (by:...) stamp"),
    (re.compile(r"src:"), "a src: citation"),
    (re.compile(r"@effective"), "an @effective qualifier"),
    (re.compile(r"\(unsourced"), "an unsourced marker"),
    (re.compile(rf"\({DATE}\)$"), "a closing (date)"),
]
NOT_FOUND = "no such note or line in your private notes"
SOURCE_NOTE = ("a note under sources/ is an immutable source: only an observation line of "
               "a derived note is shared this way")

RECALL = [
    "The line stays in the team note. Exograph never edits or removes a line (contract 4).",
    "The team vault's write log keeps the line, and in hosted mode its git history does "
    "(contract 5.2, 7.7).",
    "Everyone who reads the vault may already have it in an answer, a transcript, a note "
    "of their own, a clone or a backup.",
    "You can replace it with a new line that supersedes it. Readers then see both.",
]
AFTER = [
    "A correction in your private note does not reach the team line. Correct the team "
    "line with a second share that supersedes it.",
    "If a reader leaves the team, new sessions of theirs no longer find the line. What "
    "they were served before stays with them. A local server they left running reads on "
    "until it is closed.",
    "If you leave, the line stays, with you as its author. You can no longer correct it. "
    "Any member of the team can supersede it. Nobody reaches your private note.",
]


@dataclasses.dataclass(frozen=True)
class Draft:
    """What the sharer asks for. `text` and `category` default to the selected line's."""
    sharer: str
    note: str
    line: str
    to_vault: str
    to_note: str
    today: str
    where: str | None = None
    text: str | None = None
    category: str | None = None
    title: str | None = None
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
    body = line.lstrip()
    body = body[2:] if body.startswith("- ") else body
    return hashlib.sha256(body.rstrip().encode()).hexdigest()[:12]


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def note_lines(text):
    """(line number, line) for the lines outside frontmatter and fenced code."""
    lines = text.split("\n")
    start = 0
    if lines and lines[0].rstrip() == "---":
        close = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
        start = close + 1 if close is not None else 0
    fenced = False
    for number, line in enumerate(lines[start:], start + 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced:
            yield number, line.rstrip("\r")


def category_of(line):
    """The category of an observation line, or None for any other line. `[ ]`, `[x]`
    and `[-]` are checkboxes (contract 4.2)."""
    head = re.match(r"\s*- \[([^\]]+)\] \S", line)
    return head[1] if head and head[1].strip() not in ("", "x", "X", "-") else None


def observations(text):
    return [(number, line) for number, line in note_lines(text) if category_of(line)]


def title_of(path, text):
    """Contract 4.1: the frontmatter title, else the first heading, else the file name."""
    lines = text.split("\n")
    if lines and lines[0].rstrip() == "---":
        for line in lines[1:]:
            if line.rstrip() == "---":
                break
            if line.startswith("title:"):
                value = line[len("title:"):].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                if value:
                    return value
    for _, line in note_lines(text):
        heading = re.match(r" {0,3}#{1,6}[ \t]+(.*\S)", line)
        if heading:
            return heading[1]
    return Path(path).name.removesuffix(".md")


def notes_of(vault_dir):
    """{path: text} for the notes of a vault, dot directories left out."""
    found = {}
    if vault_dir.is_dir():
        for file in sorted(vault_dir.rglob("*.md")):
            path = file.relative_to(vault_dir).as_posix()
            if not any(part.startswith(".") for part in path.split("/")):
                found[path] = file.read_text(encoding="utf-8", errors="replace")
    return found


def resolve(notes, target):
    """The note a link target names inside one vault (7.8 row 39): by path, by path
    without `.md`, by title, then by file name; the first in path order."""
    if target in notes:
        return target
    if target + ".md" in notes:
        return target + ".md"
    for by in (lambda path: title_of(path, notes[path]),
               lambda path: Path(path).name.removesuffix(".md")):
        for path in sorted(notes):
            if by(path) == target:
                return path
    return None


def unsafe(char):
    """A character the server refuses in a line: controls, line separators, text-direction
    marks and the invisible U+200B, U+2060 and U+FEFF."""
    return (unicodedata.category(char) == "Cc"
            or char in "\u2028\u2029\u200e\u200f\u200b\u2060\ufeff"
            or "\u202a" <= char <= "\u202e" or "\u2066" <= char <= "\u2069")


def valid_date(value):
    if not re.fullmatch(DATE, value):
        return False
    try:
        datetime.date(int(value[:4]), int(value[5:7] or 1), int(value[8:10] or 1))
    except ValueError:
        return False
    return True


def links_in(text, team_notes):
    """Every [[link]] in the words, with the team note it would open, if any. A pointer
    to a line opens only if that note holds a line of that id."""
    found = []
    for match in WIKI.finditer(text):
        target = match[1].split("|")[0].strip()
        pointed = None
        if re.fullmatch(r".*#\^[0-9a-f]{12}", target):
            target, pointed = (part.strip() for part in target.rsplit("#^", 1))
        opens = resolve(team_notes, target)
        if opens is None and pointed is None and "#" in target:
            opens = resolve(team_notes, target.split("#")[0].strip())
        if opens is not None and pointed is not None and pointed not in (
                line_id(line) for _, line in observations(team_notes[opens])):
            opens = None
        found.append({"link": match[0], "opens": opens})
    return found


def readers_of(org, vault):
    """Who reads a vault now, by contract 7.3: people and agents as themselves, and
    agents acting for one of those people."""
    people = sorted(p for p in org["people"] if reach.can_read(org, [p], vault))
    agents = sorted(a for a in org["agents"] if reach.can_read(org, [a], vault))
    acting = {a: [p for p in people if reach.can_read(org, [p, a], vault)]
              for a in sorted(org["agents"])}
    return {"people": people, "agents": agents,
            "acting": {a: for_people for a, for_people in acting.items() if for_people}}


def author_of(sharer, client):
    """The author record of a person writing directly over stdio (contract 7.5)."""
    record = {"actor": "person:" + sharer, "chain": ["person:" + sharer], "owners": {},
              "identity_trust": "local", "kind": "human", "origin": "record"}
    if client:
        record.update(harness=client, harness_trust="client-reported")
    return dict(record, id=author_id(record))


def check_text(text):
    if not text:
        return ["the words to share are empty"]
    if any(unsafe(char) for char in text):
        return ["the words hold a line break, a control character or an invisible or "
                "text-direction character"]
    if len(text) > MAX_TEXT_CHARS:
        return [f"the words are longer than {MAX_TEXT_CHARS} characters"]
    return [f"the words hold {what}, which the server writes itself: say it in plain words"
            for pattern, what in SERVER_TOKENS if pattern.search(text)]


def check_where(where):
    if where is None:
        return ["say where this was decided (--where): the team line carries your own "
                "words for it, and nothing of the private line's evidence"]
    if (not where or len(where) > MAX_WHERE_CHARS
            or any(unsafe(char) or char in "()[]" for char in where)):
        return [f"--where is one line of at most {MAX_WHERE_CHARS} characters, without "
                "brackets"]
    # The server would read these back as tokens of the line and refuse the write.
    return [f"--where holds {what}: say it in plain words"
            for pattern, what in [*SERVER_TOKENS, (re.compile("code://"), "a code anchor")]
            if pattern.search(where)]


def check_destination(note):
    parts = note.split("/")
    if (not note.endswith(".md") or note.startswith("/") or "\\" in note
            or any(unsafe(char) for char in note)
            or any(part in ("", ".", "..", ".md") or part[0] in ".-" for part in parts)):
        return [f"{note!r} is not a note path the server writes"]
    if len(parts) > 1 and parts[0].casefold() == "sources":
        return ["notes under sources/ are immutable"]
    return []


def left_behind(parts, selected, others):
    """What stays in the private note, in the sharer's own terms."""
    if parts is None:
        stays = ["everything on the selected line: it is not in the form Exograph writes, "
                 "so only the words you typed are sent"]
    else:
        stays = [f"who wrote the line and when: (by:{parts['by']})",
                 f"its provenance tag #{parts['provenance']}: the team line is stated by you"]
        for source in re.findall(r"src:\[\[[^\[\]]+\]\](?: @\S+| p\.[0-9]+)?", parts["sources"]):
            stays.append(f"its source {source}: the team cannot open it, so the team line "
                         "does not cite it")
        if parts["where"] is not None:
            stays.append(f"where it was said: {parts['where']}")
    stays.append(f"the rest of the note ({others} other observation "
                 f"line{'' if others == 1 else 's'}), its path {selected['note']} and its "
                 f"title {selected['title']!r}")
    stays.append("what your sessions were served before: the request goes in a session "
                 "of its own, which has been served nothing")
    return stays


def preview(root, draft):
    """The preview of one share. Reads files under `root` and changes none."""
    root = Path(root)
    org = organisation(root)
    sharer = draft.sharer
    if sharer not in org["people"]:
        return Preview([f"{sharer!r} is not a person of this organisation: a share is "
                        "confirmed by a person, acting directly"])
    mine = reach.default_vault(org, [sharer])
    result = Preview([])

    # The selection: one observation line of a derived note in the sharer's own vault.
    file = root / "vaults" / mine / draft.note
    if draft.note.split("/")[0].casefold() == "sources":
        return Preview([SOURCE_NOTE])
    if check_destination(draft.note) or not file.is_file():
        return Preview([NOT_FOUND])
    source_text = file.read_text(encoding="utf-8", errors="replace")
    lines = observations(source_text)
    chosen = [(number, line) for number, line in lines if line_id(line) == draft.line]
    if not chosen:
        return Preview([NOT_FOUND])
    number, line = chosen[0]
    result.selected = {"vault": mine, "note": draft.note,
                       "title": title_of(draft.note, source_text), "line": number,
                       "line_id": draft.line, "text": line.strip()}
    match = CANONICAL.fullmatch(line.strip())
    parts = match.groupdict() if match else None
    result.stays_private = left_behind(parts, result.selected, len(lines) - len(chosen))

    # The destination: a vault the sharer writes, other than the private one.
    vault = draft.to_vault
    if vault == mine or vault.split("/")[0] not in ("team", "org") or not reach.can_write(
            org, [sharer], vault):
        # The same words whether or not the vault exists (7.8 row 36).
        result.blocks.append(f"you cannot share into {vault}: it is not a team or "
                             "organisation vault that you write")
        return result
    result.blocks += check_destination(draft.to_note)
    team_notes = notes_of(root / "vaults" / vault)
    exists = draft.to_note in team_notes
    result.destination = {"vault": vault, "note": draft.to_note, "exists": exists,
                          "title": title_of(draft.to_note, team_notes[draft.to_note])
                          if exists else draft.title}
    if exists and draft.title is not None:
        result.blocks.append(f"{draft.to_note} exists in {vault}: a title is given only "
                             "to create a note")
    if not exists and not (draft.title or "").strip():
        result.blocks.append(f"{draft.to_note} does not exist in {vault}: give its "
                             "title (--title) to create it")
    result.readers = readers_of(org, vault)

    # The words, and what they would open for the team.
    text = draft.text if draft.text is not None else parts["text"] if parts else None
    if text is None:
        result.blocks.append("the selected line is not in the form Exograph writes: type "
                             "the words to share (--text)")
        return result
    text = text.strip()
    result.blocks += check_text(text)
    result.links = links_in(text, team_notes)
    for link in result.links:
        if link["opens"] is None:
            result.blocks.append(f"{link['link']} names a note or a line the team cannot "
                                 "open: say it in plain words, or leave it out")
    category = draft.category or category_of(line)
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", category) or category == "x":
        result.blocks.append(f"category {category!r} is not one the server writes")
    category = "supersedes" if category == "superseded" else category
    where = draft.where.strip() if draft.where is not None else None
    result.blocks += check_where(where)
    carried = {"date": parts["date"]} if parts else {}
    if parts and (parts["at"] or parts["from"]):
        carried["effective_from"] = parts["at"] or parts["from"]
        if parts["to"]:
            carried["effective_to"] = parts["to"]
    if not valid_date(draft.today) or len(draft.today) != 10:
        result.blocks.append(f"today {draft.today!r} is not a day")
    for field, value in carried.items():
        if not valid_date(value):
            result.blocks.append(f"the selected line's {field} {value!r} is not a date")
    if result.blocks:
        return result

    # The request, and the line it writes (contract 4.2, in the server's order).
    observation = {"category": category, "text": text, "provenance": "stated",
                   "unsourced": where, **carried}
    request = {"vault": vault, "note": draft.to_note}
    if exists:
        request["expected_checksum"] = checksum((root / "vaults" / vault / draft.to_note)
                                                .read_bytes())
    else:
        request["title"] = draft.title.strip()
    request["observations"] = [observation]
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
    place = result.destination
    state = "existing note" if place["exists"] else "new note"
    return "\n".join([
        f"{place['vault']} · {place['note']} · {place['title']!r} ({state})",
        result.line,
        f"written by {result.author['actor']} ({result.author['kind']}), acting directly",
        f"line id {result.line_id}"])


def render(result):
    """The preview as the sharer reads it."""
    out = ["SHARE PREVIEW. Nothing has been written.", ""]
    if result.selected:
        chosen = result.selected
        out += [f"From your private note  {chosen['vault']} · {chosen['note']} · "
                f"{chosen['title']!r} · line {chosen['line']} ({chosen['line_id']})",
                "  " + chosen["text"], ""]
    if result.blocks:
        out += ["BLOCKED. Nothing can be sent until each of these is settled:"]
        out += ["  - " + block for block in result.blocks]
        if result.stays_private:
            out += ["", "Stays in your private notes, whatever you decide:"]
            out += ["  - " + item for item in result.stays_private]
        return "\n".join(out)
    readers = result.readers
    acting = [f"{agent} (for {', '.join(people)})" for agent, people in readers["acting"].items()]
    out += ["What the team will see"]
    out += ["  " + line for line in team_view(result).split("\n")]
    for link in result.links:
        out.append(f"  {link['link']} opens {result.destination['vault']} · {link['opens']}"
                   " for them, whatever it opens in your own notes")
    out += ["", "Who can read it once written",
            "  people                 " + ", ".join(readers["people"]),
            "  agents, as themselves  " + (", ".join(readers["agents"]) or "none"),
            "  agents, for a person   " + (", ".join(acting) or "none"),
            "  and an agent that one of these agents calls for the same person, and",
            "  whoever is given access to this vault later.",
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
    parser.add_argument("--to", dest="to_vault", help="the vault to share into, such as team/platform")
    parser.add_argument("--into", dest="to_note", help="path of the note there")
    parser.add_argument("--title", help="title, to create the note there")
    parser.add_argument("--text", help="the words to share, instead of the line's own")
    parser.add_argument("--category", help="category of the team line (default: the line's own)")
    parser.add_argument("--where", help="where it was decided, in your words")
    parser.add_argument("--today", default=datetime.date.today().isoformat())
    parser.add_argument("--client", help="name and version of the client that will send the write")
    parser.add_argument("--json", action="store_true", help="print the preview as JSON")
    args = parser.parse_args()
    if args.line is None:
        org = organisation(args.root)
        file = Path(args.root) / "vaults" / "person" / args.sharer / args.note
        if (args.sharer not in org["people"] or check_destination(args.note)
                or not file.is_file()):
            print(NOT_FOUND)
            return 2
        for number, line in observations(file.read_text(encoding="utf-8", errors="replace")):
            print(f"{line_id(line)}  line {number}: {line.strip()}")
        return 0
    if not args.to_vault or not args.to_note:
        parser.error("--line needs --to and --into")
    result = preview(args.root, Draft(
        sharer=args.sharer, note=args.note, line=args.line, to_vault=args.to_vault,
        to_note=args.to_note, today=args.today, where=args.where, text=args.text,
        category=args.category, title=args.title, client=args.client))
    print(json.dumps({"ok": result.ok, **dataclasses.asdict(result)}, indent=2,
                     ensure_ascii=False) if args.json else render(result))
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
