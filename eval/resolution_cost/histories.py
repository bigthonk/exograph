"""Decisions corrected 1, 10 and 100 times, and what a reader must find at the end of each.

One question, one reader and one day for all of them. `write` makes the files of a root and
returns the answer key. The key comes from the bytes written here and from the contract
(docs/CONTRACT.md 4.2, 4.4 and 7.5), never from an answer of the program under test.
"""
import datetime
import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from session import author_id  # noqa: E402

QUESTION = "For how many days are finished exports kept, who says so, and is that settled?"
QUERY = "exports kept"
DAY = "2026-12-15"
READER = ["--as", "agent:relay", "--for", "person:dee"]

REVISIONS = (1, 10, 100)
SHAPES = ("settled", "disputed", "unconfirmed")

NOTE = "projects/export-service.md"
AUDIT = "reviews/audit.md"
LOG = "sources/retention-log.md"
SECRET = "Quillfeather"   # a word only in a vault that the reader may not read

# Only the first wording holds the words of QUERY. It returns every seventh time, so that a
# search finds some of a long history and never the line that holds at the end.
WORDINGS = ("Finished exports are kept for %d days.",
            "Keep each completed archive for %d days.",
            "Completed downloads expire after %d days.",
            "Delete a customer's bundle %d days after it is ready.",
            "Retention of the produced files is %d days.")

OWNERS = {"scout": "ana", "wren": "ben", "relay": "dee", "carol-bot": "carol"}

# Other decisions in the same note.
BESIDE = ("The export queue holds 500 jobs", "Exports are written as CSV and Parquet",
          "A failed job is retried twice", "The service runs in two regions",
          "Large files are split at 2 GB", "Column names follow the schema registry",
          "The nightly run starts at 02:00", "Download links are signed",
          "Alerts go to the data channel", "The old exporter was switched off in May")

# Notes about other things. In the first four, one line has one word of QUERY and one the other.
TOPICS = ("badges", "cabinet", "catering", "releases", "garden", "parking", "badminton", "library",
          "signage", "bicycles", "lighting", "printers", "travel", "heating", "windows", "canteen",
          "storage", "visitors", "uniforms", "recycling", "furniture", "keys", "music", "plants")
NEAR = ("Data exports show the %s page last", "Spare parts for %s are kept upstairs")
FAR = ("The %s budget is reviewed in spring", "Questions about %s go to the front desk")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wording(i):
    return 0 if i % 7 == 0 else 1 + i % 4


def author(files, vault, agent):
    """Adds the author record of an agent to a vault, and gives its id."""
    actor, person = "agent:" + agent, "person:" + OWNERS[agent]
    record = dict(kind="ai", chain=[person, actor], owners={actor: person}, identity_trust="local")
    ident = author_id(record)
    files["vaults/%s/.exograph/authors/%s.md" % (vault, ident)] = (
        "---\ntype: author\nid: %s\nkind: ai\nactor: %s\nchain: %s > %s\nowners: %s=%s\n"
        "identity_trust: local\ncreated: 2026-01-01\n---\n" % (ident, actor, person, actor, actor, person))
    return ident


class History:
    """The files of one case, built line by line."""

    def __init__(self):
        self.files, self.messages = {}, 0
        self.files["exograph.toml"] = 'schema = 2\norganisation = "depot"\n' + "".join(
            '[people.%s]\n[agents.%s]\nkind = "ai"\nowner = "person:%s"\n' % (person, agent, person)
            for agent, person in OWNERS.items())
        self.ids = {}

    def note(self, vault, path, title):
        kind = "source" if path.startswith("sources/") else "project"
        self.files["vaults/%s/%s" % (vault, path)] = (
            "---\ntitle: %s\ntype: %s\n---\n%s" % (title, kind, "" if kind == "source" else "## Observations\n"))

    def line(self, agent, path, category, text, day, provenance="stated", about=None, vault="org"):
        """Adds one observation and the message it cites. `about` is the line it points at."""
        if (vault, agent) not in self.ids:
            self.ids[vault, agent] = author(self.files, vault, agent)
        self.messages += 1
        log = "vaults/%s/%s" % (vault, LOG)
        self.files[log] += "m%d %s\n" % (self.messages, text)
        if about:
            text += " [[%s#^%s]]" % (about["title"], about["line_id"])
        quote = "- [%s] %s #%s (by:%s@%s %s) src:[[Retention log]] @m%d (%s)" % (
            category, text, provenance, agent, self.ids[vault, agent], day, self.messages, day)
        name = "vaults/%s/%s" % (vault, path)
        self.files[name] += quote + "\n"
        return {"vault": vault, "note": path, "line": self.files[name].count("\n"), "quote": quote,
                "line_id": sha(quote[2:].encode())[:12], "provenance": provenance, "from": day,
                "actor": "agent:" + agent, "chain": ["person:" + OWNERS[agent], "agent:" + agent],
                "title": self.files[name].split("\n")[1].removeprefix("title: "),
                "sources": ["Retention log, m%d, %s:%s" % (self.messages, vault, LOG)], "has_source": True,
                "to": None, "ended": None, "endorsed_by": [], "contradicts": [
                    "%(vault)s:%(note)s#^%(line_id)s" % about] if category == "contradiction" else []}

    def write(self, root):
        for name, text in self.files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())

    def cited(self, line):
        """What a reader must be able to say of a line: where it is, its exact text, whether it was
        stated, from when to when, by whom and on whose behalf, what it contradicts, who endorsed
        it, and each source with its message and file."""
        checksum = "sha256:" + sha(self.files["vaults/%s/%s" % (line["vault"], line["note"])].encode())
        return {**{k: v for k, v in line.items() if k != "title"}, "checksum": checksum}


def build(shape, revisions):
    """The files of one case and its answer key."""
    h = History()
    for vault in ("org", "person/carol"):
        h.note(vault, LOG, "Retention log")
    h.note("org", NOTE, "Export service")
    h.note("org", AUDIT, "Audit")
    for text in BESIDE:
        h.line("scout", NOTE, "decision", text + ".", "2026-01-02")
    for at, topic in enumerate(TOPICS):
        path = "notes/%s.md" % topic
        h.note("org", path, topic.capitalize())
        for text in NEAR if at < 4 else FAR:
            h.line("wren", path, "decision", text % topic + ".", "2026-01-03")
    h.note("person/carol", "exports.md", "Carol's exports")
    h.line("carol-bot", "exports.md", "decision", "%s: finished exports are kept for 3 days." % SECRET,
           "2026-01-04", vault="person/carol")

    last = None
    for i in range(revisions + 1):
        day = (datetime.date(2026, 1, 5) + datetime.timedelta(days=3 * i)).isoformat()
        last = h.line("scout", NOTE, "supersedes" if last else "decision",
                      WORDINGS[wording(i)] % (30 + i), day, about=last)
    key = {"on": DAY, "state": "current", "reason": None, "holds": [last], "replaced": [], "unconfirmed": []}
    if shape == "disputed":
        key.update(state="disputed", reason="contradiction", holds=[last, h.line(
            "wren", AUDIT, "contradiction", "The auditors were promised 400 days.", "2026-12-01", about=last)])
    elif shape == "unconfirmed":
        key.update(state="unknown", reason="unconfirmed_replacement", holds=[], replaced=[last], unconfirmed=[h.line(
            "wren", AUDIT, "supersedes", "The cleanup job looks set to 7 days.", "2026-12-01", "inferred", about=last)])
        last["ended"] = {"how": "unconfirmed replacement", "on": "2026-12-01"}
    return h, {k: [h.cited(x) for x in v] if isinstance(v, list) else v for k, v in key.items()}
