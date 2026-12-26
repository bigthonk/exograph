"""Small vaults and hand-derived direct edges, independent of either binary."""

from dataclasses import dataclass
from hashlib import sha256

CONFIG = """schema = 2
organisation = "garden"
[people.ali]
teams = ["shed"]
[people.bo]
[legacy]
ali = "human"
"""
TEAM = "team/shed"


@dataclass(frozen=True)
class Line:
    name: str
    claim: str
    day: str = "2026-01-01"
    target: str = ""
    pin: str = ""
    source: str = ""

    @property
    def text(self):
        kind = "supersedes" if self.target else "rule"
        link = f" [[{self.target}#^{self.pin}]]" if self.target else ""
        cite = f" src:[[{self.source}]]" if self.source else ""
        return f"[{kind}] {self.claim}{link} #stated (by:ali {self.day}){cite} ({self.day})"

    @property
    def id(self):
        return sha256(self.text.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Note:
    path: str
    title: str
    lines: tuple = ()
    vault: str = "org"

    @property
    def text(self):
        header = f"---\ntitle: {self.title}\n---\n## Observations\n"
        return header + "".join(f"- {line.text}\n" for line in self.lines)

    def loc(self, line=None):
        loc = dict(vault=self.vault, note=self.path,
                   checksum="sha256:" + sha256(self.text.encode()).hexdigest())
        if line:
            number = 5 + self.lines.index(line)
            loc.update(lines=[number, number], line_id=line.id)
        return loc


@dataclass(frozen=True)
class Case:
    name: str
    notes: tuple
    # Each supersedes edge names the pointing line first. Absence means no edge.
    edges: tuple = ()
    # Each citation names the pointing line and the source path.
    citations: tuple = ()


OLD = Line("old", "Open at eight")
OTHER = Line("other", "Open at ten")
BASE = Note("rules/hours.md", "Hours", (OLD,))
EDIT = Note("changes.md", "Changes", (
    Line("edit", "Open at nine", "2026-03-01", "Hours", OLD.id),
))
BEFORE = Case("before", (BASE,))
LATE = Case("late", (BASE, EDIT), (("edit", "old"),))
CHAIN = Case("chain", LATE.notes + (Note("last.md", "Last", (
    Line("last", "Open at noon", "2026-04-01", "Changes", EDIT.lines[0].id),
)),), LATE.edges + (("last", "edit"),))
PENDING = Case("pending", (EDIT,))
ARRIVED = Case("arrived", (EDIT, BASE), LATE.edges)
CHANGED = Case("changed", (EDIT, Note(BASE.path, "Hours", (OTHER,))))


def cases():
    wrong = Note("wrong.md", "Wrong", (
        Line("missing", "No such title", "2026-02-01", "Missing", OLD.id),
        Line("typo", "No such line", "2026-02-01", "Hours", "000000000000"),
        Line("empty", "Only a heading", "2026-02-01", "#day", OLD.id),
    ))
    yield Case("unresolved", (BASE, wrong))

    # Make a lower-priority match hold the requested id, and the winner lack it.
    shadow = Note("decoy.md", "rules/hours", (OTHER,))
    stem = Note("other/Hours.md", "Backup", (Line("backup", OTHER.claim),))
    forms = Note("changes.md", "Changes", (
        Line("path", "First", "2026-05-01", ".//rules/hours.md", OLD.id),
        Line("suffix", "Second", "2026-04-01", "/rules/hours", OLD.id),
        Line("heading", "Third", "2026-03-01", "Hours #day#time", OLD.id),
        Line("stem", "Fourth", "2026-02-01", "hours", OLD.id),
        Line("path-wins", "Fifth", "2026-02-01", "rules/hours", OTHER.id),
        Line("title-wins", "Sixth", "2026-02-01", "Hours", OTHER.id),
    ))
    yield Case("precedence", (BASE, shadow, stem, forms),
               (("path", "old"), ("suffix", "old"), ("heading", "old"), ("stem", "old")))

    # Exact title including the # wins even though the shorter one has the line.
    literal = Note("special.md", "Hours#day", (OTHER,))
    lookup = Note("changes.md", "Changes", (
        Line("literal", "Keep heading", "2026-02-01", "Hours#day", OTHER.id),
        Line("exact", "No retry", "2026-02-01", "Hours#day", OLD.id),
    ))
    yield Case("literal", (BASE, literal, lookup), (("literal", "other"),))

    # Reverse insertion order. Only the second and third candidates hold OLD.
    twin = Note("z.md", "Hours", (Line("copy", OLD.claim),))
    first = Note("a.md", "Hours", (OTHER,))
    yield Case("holder", (twin, BASE, first, EDIT), (("edit", "old"),))

    # Both stems match. Stripping only the first directory would skip the winner.
    nested = Note("a/b/hours.md", "Schedule", (Line("nested", OLD.claim),))
    by_stem = Note("changes.md", "Changes", (
        Line("stem-edit", "New schedule", "2026-03-01", "  hours  ", OLD.id),
    ))
    yield Case("stems", (BASE, nested, by_stem), (("stem-edit", "nested"),))

    # The second correction points back into the first note.
    east = Line("east", "Change west", "2026-02-01", "West", OTHER.id)
    west = Line("west", "Change east", "2026-02-02", "East", east.id)
    yield Case("cycle", (Note("east.md", "East", (east,)),
                         Note("west.md", "West", (OTHER, west))),
               (("east", "other"), ("west", "east")))

    cited = Note("memo.md", "Memo", (
        Line("cite", "Check hours", source="Hours#day"),
        Line("fallback", "Check path", source="rules/hours.md"),
        Line("absent", "Missing source", source="Absent"),
    ))
    yield Case("source", (BASE, Note("sources/log.md", "Hours"), cited),
               citations=(("cite", "sources/log.md"), ("fallback", BASE.path)))


# Both readers see the same two arrows in org. The second id exists only in
# team/shed. Even someone who can read both vaults must not resolve across them.
PUBLIC = Case("public", (BASE, EDIT, Note("query.md", "Query", (
    Line("away", "Check earlier hours", "2026-02-01", "Hours", OTHER.id),
))), LATE.edges)
BOTH = Case("vaults", PUBLIC.notes + (
    Note(BASE.path, "Hours", (OTHER,), TEAM),
    Note("private.md", "Staff", (
        Line("private", "Staff start at noon", "2026-04-01", "Hours", OTHER.id),
    ), TEAM),
), PUBLIC.edges + (("private", "other"),))
