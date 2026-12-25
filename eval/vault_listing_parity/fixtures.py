"""The synthetic roots, and what each caller may see of them.

This file is the oracle. A vault's `readers` are written out by hand from contract 7.3
(docs/CONTRACT.md), and its notes are the files the runner writes. Nothing here asks
Exograph, and nothing here imports the code under test. `parity_test.py` compares the
readers with a second reading of the contract, eval/compare/reach.py.

Python standard library only.
"""

from dataclasses import dataclass, field
import hashlib
import json

# One line of every note, and in no title. It is an observation, because `search` finds
# only those in a derived note; in a source it finds any line.
PHRASE = "Synthetic line."


@dataclass(frozen=True)
class Note:
    vault: str
    path: str
    title: str

    @property
    def source(self):
        """Contract 4.1: a source is a note under the top-level directory `sources`."""
        return self.path.startswith("sources/")

    @property
    def order(self):
        """Path order, by bytes."""
        return self.path.encode()

    @property
    def text(self):
        return f"# {self.title}\n\n- [fact] {PHRASE} #stated\n"

    @property
    def checksum(self):
        return "sha256:" + hashlib.sha256(self.text.encode()).hexdigest()


@dataclass(frozen=True)
class Vault:
    id: str
    readers: tuple
    notes: tuple = ()
    # Files in the vault that are not notes, so no listing may show them.
    others: tuple = ()
    # "folder": the vault has a directory. "none": nothing on disk.
    disk: str = "folder"


@dataclass(frozen=True)
class Root:
    name: str
    about: str
    org: dict
    # The caller's name in the report, and its chain, first identity first.
    callers: dict
    vaults: tuple
    # The least number of pages a listing needs, by vault, from the contract's limits.
    min_pages: dict = field(default_factory=dict)

    def vault(self, name):
        return next(v for v in self.vaults if v.id == name)

    def readable(self, caller):
        return sorted(v.id for v in self.vaults if caller in v.readers)

    def expected(self, caller, name):
        """The notes this caller must be given, in path order. None: the vault must read
        as one that does not exist."""
        vault = self.vault(name)
        if caller not in vault.readers:
            return None
        return sorted(vault.notes, key=lambda n: n.order)

    def all_expected(self, caller):
        return [n for name in self.readable(caller) for n in self.expected(caller, name)]

    def owner(self, path, title):
        """The note with this path and title, in whichever vault. Every title is unique."""
        for vault in self.vaults:
            for note in vault.notes:
                if (note.path, note.title) == (path, title):
                    return note
        return None


def notes(vault, paths, pad=""):
    """A title names its vault and path, so a note of another vault at the same path
    cannot pass for this one."""
    return tuple(Note(vault, p, f"{vault} {p}{pad}") for p in paths)


def config(org):
    lines = ["schema = 2", 'organisation = "example"']
    for group, members in org.items():
        for name, fields in members.items():
            lines.append(f"[{group}.{name}]")
            for key, value in fields.items():
                lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def write(root, directory):
    """Writes the root's files. Exograph has not run yet."""
    directory.mkdir(parents=True)
    (directory / "exograph.toml").write_text(config(root.org), encoding="utf-8")
    for vault in root.vaults:
        if vault.disk == "none":
            assert not vault.notes and not vault.others
            continue
        home = directory / "vaults" / vault.id
        home.mkdir(parents=True)
        files = [(n.path, n.text) for n in vault.notes] + list(vault.others)
        for path, text in files:
            target = home / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="")


# ---- Root 1: every kind of vault, seen by seven callers ----

NOT_NOTES = (("plan.txt", "# Not Markdown\n"), (".drafts/plan.md", "# In a dot folder\n"))

MIXED = Root(
    name="mixed",
    about="empty, shared and private vaults, seven callers, one path in five vaults",
    org={
        "people": {
            "alice": {"teams": ["platform", "quiet"]},
            "bob": {"teams": ["platform", "ops"]},
            "cara": {},
        },
        "agents": {
            "scout": {"owner": "person:alice", "ceiling": ["org", "person"]},
            "relay": {"owner": "team:platform", "teams": ["platform"]},
        },
    },
    callers={
        "alice": ("person:alice",),
        "bob": ("person:bob",),
        "cara": ("person:cara",),
        "scout": ("agent:scout",),
        "relay": ("agent:relay",),
        "alice > scout": ("person:alice", "agent:scout"),
        "bob > relay": ("person:bob", "agent:relay"),
    },
    vaults=(
        # Shared with everyone. The names sort differently by byte, by letter and by
        # folder, and one folder below the top is called `sources` too.
        Vault("org", ("alice", "bob", "cara", "scout", "relay", "alice > scout", "bob > relay"),
              notes("org", ("same.md", "a-b.md", "a.md", "a/b.md", "B.md", "é.md",
                            "z/deep/er.md", "z/sources/derived.md",
                            "sources/walk.md", "sources/2026/talk.md")),
              NOT_NOTES),
        # Shared by a team.
        Vault("team/platform", ("alice", "bob", "relay", "bob > relay"),
              notes("team/platform", ("same.md", "runbook.md", "sources/call.md"))),
        # A team Alice is not in.
        Vault("team/ops", ("bob", "bob > relay"),
              notes("team/ops", ("same.md", "pager.md", "sources/outage.md"))),
        # Empty: a folder without notes, and one with files that are not notes.
        Vault("team/quiet", ("alice",)),
        Vault("agent/relay", ("alice", "bob", "relay", "bob > relay"), (), NOT_NOTES),
        # Private. Scout may act for Alice, but only in org and person vaults.
        Vault("person/alice", ("alice", "alice > scout"),
              notes("person/alice", ("same.md", "diary.md"))),
        Vault("person/bob", ("bob", "bob > relay"),
              notes("person/bob", ("same.md", "diary.md"))),
        Vault("agent/scout", ("alice", "scout"), notes("agent/scout", ("scratch.md",))),
        # Empty: nobody has written to Cara's vault, so it has no folder.
        Vault("person/cara", ("cara",), disk="none"),
        # On disk, but its person is no longer in the config.
        Vault("person/zed", (), notes("person/zed", ("diary.md",))),
        # Never existed. A refusal must read like this one.
        Vault("team/nowhere", (), disk="none"),
    ),
)

# ---- Root 2: listings that need several pages ----

PAGE_NOTES = 200  # docs/decisions/2026-12-21-api-read-routes.md: 200 notes to a page,
ANSWER_BYTES = 256 * 1024  # and at most 256 KiB to an answer.
WIDE_TITLE = 9000
WIDE_NOTES = 40


def numbered(count, folder=150):
    """Page 1 ends inside a folder, not between two."""
    return tuple(f"f{i // folder}/n{i:03}.md" for i in range(count))


PAGED = Root(
    name="paged",
    about="listings of several pages, cut by count and by size, beside a private one",
    org={"people": {"alice": {"teams": ["even", "wide"]}, "bob": {}}, "agents": {}},
    callers={"alice": ("person:alice",), "bob": ("person:bob",)},
    vaults=(
        Vault("org", ("alice", "bob"),
              notes("org", numbered(401) + ("sources/a.md", "sources/b.md"))),
        # Two private vaults with the same paths.
        Vault("person/alice", ("alice",), notes("person/alice", numbered(201))),
        Vault("person/bob", ("bob",), notes("person/bob", numbered(201))),
        # Exactly one page by count.
        Vault("team/even", ("alice",), notes("team/even", numbered(200))),
        # Few notes, too long for one answer.
        Vault("team/wide", ("alice",),
              notes("team/wide", numbered(WIDE_NOTES), " " + "w" * WIDE_TITLE)),
        Vault("team/nowhere", (), disk="none"),
    ),
    min_pages={
        "org": -(-401 // PAGE_NOTES),
        "person/alice": -(-201 // PAGE_NOTES),
        "person/bob": -(-201 // PAGE_NOTES),
        "team/wide": -(-WIDE_NOTES * WIDE_TITLE // ANSWER_BYTES),
    },
)

# ---- Root 3: nothing written yet ----

BARE = Root(
    name="bare",
    about="a config and no vault on disk",
    org={"people": {"alice": {"teams": ["platform"]}, "bob": {}}, "agents": {}},
    callers={"alice": ("person:alice",), "bob": ("person:bob",)},
    vaults=(
        Vault("org", ("alice", "bob"), disk="none"),
        Vault("team/platform", ("alice",), disk="none"),
        Vault("person/alice", ("alice",), disk="none"),
        Vault("person/bob", ("bob",), disk="none"),
        Vault("team/nowhere", (), disk="none"),
    ),
)

ROOTS = (MIXED, PAGED, BARE)
NEVER = "team/nowhere"
