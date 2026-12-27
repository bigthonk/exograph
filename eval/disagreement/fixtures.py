"""Five timetables, each with one departure. No tool output enters the answer key."""

import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from session import author_id  # noqa: E402

# What time does each ferry leave? Who says so, and did anyone replace a claim?
# Keys are physical occurrences in the notes, including both copies of Elm.
# Endorsements are visible reviews, never independent departure times.
# topic: (status, current claim keys, review keys, previous claim keys)
QUESTIONS = {
    "Alder": ("disputed", ["a1", "a2"], [], []),
    "Birch": ("disputed", ["b1", "b2"], [], []),
    "Cedar": ("disputed", ["c1", "c2"], ["c3"], []),
    "Drift": ("replaced", ["d2"], [], ["d1"]),
    "Elm": ("replaced", ["e2"], [], ["e1", "copy"]),
}

# key, agent, day in November, category, text, provenance, pointed-at key
ROWS = [
    ("a1", "reed", 1, "decision", "Alder leaves at 09:00.", "stated", None),
    ("a2", "wren", 2, "decision", "Alder leaves at 10:00.", "inferred", None),
    ("b1", "reed", 1, "decision", "Birch leaves at 11:00.", "stated", None),
    ("b2", "wren", 2, "contradiction", "Birch leaves at 12:00.", "stated", "b1"),
    ("c1", "reed", 1, "decision", "Cedar leaves at 13:00.", "stated", None),
    ("c2", "wren", 2, "decision", "Cedar leaves at 14:00.", "stated", None),
    ("c3", "lark", 3, "endorsed", "Checked the Cedar departure.", "stated", "c1"),
    ("d1", "reed", 1, "decision", "Drift leaves at 15:00.", "stated", None),
    ("d2", "wren", 2, "supersedes", "Drift leaves at 16:00.", "stated", "d1"),
    ("e1", "reed", 1, "decision", "Elm leaves at 17:00.", "stated", None),
    ("e2", "wren", 2, "supersedes", "Elm leaves at 18:00.", "stated", "e1"),
]

OWNERS = {"reed": "ana", "wren": "ben", "lark": "cy", "reader": "dee"}
RELATIONS = {"contradiction": "contradicts", "endorsed": "endorses", "supersedes": "supersedes"}
REPLACED_BY = {"d1": "d2", "e1": "e2", "copy": "e2"}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def author(vault, name, owner):
    actor, person = "agent:" + name, "person:" + owner
    record = dict(kind="ai", actor=actor, chain=[person, actor], owners={actor: person},
                  identity_trust="local", origin="record")
    record["id"] = author_id(record)
    path = vault / ".exograph/authors" / (record["id"] + ".md")
    path.write_text(f"""---
type: author
id: {record['id']}
kind: ai
actor: {actor}
chain: {person} > {actor}
owners: {actor}={person}
identity_trust: local
created: 2026-11-01
---
""")
    return record


def seed(root, names=None):
    """Write fixed Markdown and derive locations and IDs from its bytes (§§4.4, 7.5)."""
    names = names or {}
    owners = {names.get(name, name): person for name, person in OWNERS.items()}
    config = 'schema = 2\norganisation = "ferries"\n'
    for name, person in owners.items():
        config += f'[people.{person}]\n[agents.{name}]\nkind = "ai"\nowner = "person:{person}"\n'
    (root / "exograph.toml").write_text(config)
    vault = root / "vaults/org"
    (vault / ".exograph/authors").mkdir(parents=True)
    (vault / "sources").mkdir()
    authors = {name: author(vault, name, owner) for name, owner in owners.items()}
    files = {"sources/radio.md": "---\ntitle: Radio\ntype: source\n---\n"}
    records = {}
    for i, (key, name, day, category, text, provenance, target) in enumerate(ROWS, 1):
        name = names.get(name, name)
        path = name + ".md"
        files.setdefault(path, f"---\ntitle: {name}\ntype: project\n---\n## Observations\n")
        date = f"2026-11-{day:02}"
        message = f"m{i} {text}"
        files["sources/radio.md"] += message + "\n"
        pointers = []
        if target:
            old = records[target]["loc"]
            title = Path(old["note"]).stem
            text += f" [[{title}#^{old['line_id']}]]"
            pointers.append(dict(type=RELATIONS[category], target=title,
                                 line_id=old["line_id"], resolved=True))
        quote = (f"- [{category}] {text} #{provenance} (by:{name}@{authors[name]['id']} {date}) "
                 f"src:[[Radio]] @m{i} ({date})")
        for occurrence in ([key, "copy"] if key == "e1" else [key]):
            files[path] += quote + "\n"
            n = files[path].count("\n")
            loc = dict(vault="org", note=path, lines=[n, n], line_id=digest(quote[2:])[:12])
            records[occurrence] = dict(
                loc=loc, category=category, provenance=provenance, author=authors[name],
                date=date, written=date, valid={"from": date}, pointers=pointers, anchors=[],
                sources=[dict(target="Radio", at=f"m{i}", resolved=True)],
                quote=quote, message=message)
    for path, contents in files.items():
        (vault / path).write_bytes(contents.encode())
    for row in records.values():
        row["loc"]["checksum"] = "sha256:" + digest(files[row["loc"]["note"]])
        row["source"] = dict(vault="org", note="sources/radio.md",
                             checksum="sha256:" + digest(files["sources/radio.md"]))
    for key, successor in REPLACED_BY.items():
        records[key]["valid"]["to"] = records[successor]["date"]
        records[key]["superseded_by"] = [records[successor]["loc"]]
    return expected(records)


def expected(records):
    # A relation points at an ID. The tools show its first location for Elm.
    # Both occurrences must independently list e2 as their replacement.
    links = {"b2": ("contradicts", "b1"), "c3": ("endorses", "c1"),
             "d2": ("supersedes", "d1"), "e2": ("supersedes", "e1")}
    for key, row in records.items():
        targets = {"src": row["source"]}
        if key in links:
            relation, target = links[key]
            targets[relation] = records[target]["loc"]
        row["edges"] = [{"kind": "relation", "name": name, "depth": 1, "from": row["loc"],
                         "to": targets[name], "by": {"actor": row["author"]["actor"], "kind": "ai"}}
                        for name in sorted(targets)]

    def position(key):
        loc = records[key]["loc"]
        return loc["vault"], loc["note"], loc["lines"]

    answers = {}
    for topic, (status, current, reviews, previous) in QUESTIONS.items():
        history = [records[k]["loc"] for k in current + reviews + previous]
        ordered = sorted(current, key=position)
        answers[topic] = dict(status=status, current=[records[k] for k in ordered],
                              reviews=[records[k] for k in reviews], previous=[records[k] for k in previous],
                              history=sorted(history, key=lambda loc: (loc["note"], loc["lines"])))
    return answers
