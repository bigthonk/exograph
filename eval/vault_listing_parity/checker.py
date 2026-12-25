"""Compares what a caller was given with the fixture, in both directions.

A listing is the whole answer of `GET /api/graph?vault=<id>`: the list of its pages, or
the refusal. A search is the list of the pages of `POST /api/search` for a phrase that
stands once in every note, with no vault named. Every problem has a kind, and `clauses.py` says which clause of the proved
contract a problem of that kind contradicts.
"""

from dataclasses import dataclass, replace
import json

import fixtures

KINDS = {
    "missing": "an allowed note is not listed",
    "hidden": "a listed note is of a vault the caller may not read",
    "elsewhere": "a listed note is of another vault than the one asked for",
    "unknown": "a listed note is in no vault",
    "repeated": "a note is listed twice",
    "order": "notes are not in path order",
    "served": "a vault the caller may not read is answered",
    "refused": "a vault the caller may read is refused",
    "wording": "a refusal differs from that of a vault that never existed",
    "count": "a count in the answer differs from the notes it lists",
    "shape": "an answer is cut, over a page's limits, or not of the documented shape",
}


@dataclass(frozen=True)
class Item:
    """One listed note, as the answer gives it. A source has no `vault` of its own."""
    path: str
    title: str
    source: bool
    vault: str


@dataclass(frozen=True)
class Refusal:
    status: int
    body: dict


def over_limits(page, count):
    size = len(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode())
    return count > fixtures.PAGE_NOTES or size > fixtures.ANSWER_BYTES


def top_folder(path):
    return path.split("/")[0] if "/" in path else ""


def parse(name, pages):
    """The sources and the derived notes of each page, with what is wrong with the
    answer whatever the fixture holds."""
    problems, sources, derived, totals, index = [], [], [], set(), None

    def wrong(kind, text):
        problems.append((kind, text))

    if not pages:
        wrong("shape", "no page")
    for number, page in enumerate(pages, 1):
        last = number == len(pages)
        if "cut" in page:
            wrong("shape", f"page {number} is marked cut")
        if page.get("more") is not (not last) or ("cursor" in page) is last:
            wrong("shape", f"page {number} of {len(pages)}: more and cursor disagree")
        vaults = page.get("vaults") or []
        if [v.get("id") for v in vaults] != [name]:
            wrong("shape", f"page {number} is not of {name} alone")
            continue
        vault, = vaults
        totals.add(vault.get("notes"))
        rows = [Item(s["path"], s["title"], True, name) for s in vault.get("sources", ())]
        if number == 1:
            sources = rows
            index = vault.get("folder_index")
        elif rows or "folder_index" in vault:
            wrong("shape", f"page {number} repeats what belongs on the first page")
        groups = vault.get("folders") or []
        folders = [g["path"] for g in groups]
        if folders != sorted(set(folders), key=str.encode):
            wrong("shape", f"page {number}: folders {folders} are not in order")
        items = []
        for group in groups:
            if not group["notes"]:
                wrong("shape", f"page {number}: folder {group['path']!r} is empty")
            for note in group["notes"]:
                if top_folder(note["path"]) != group["path"]:
                    wrong("shape", f"{note['path']} is under folder {group['path']!r}")
                items.append(Item(note["path"], note["title"], False, note["vault"]))
        if not last and not items:
            wrong("shape", f"page {number} is empty and not the last")
        if over_limits(page, len(items)):
            wrong("shape", f"page {number} is over the limits of a page, with {len(items)} notes")
        derived.append(items)
    listed = [i for items in derived for i in items]
    if totals != {len(listed)}:
        wrong("count", f"the pages say {sorted(totals, key=str)} notes and list {len(listed)}")
    counts = {}
    for item in listed:
        counts[top_folder(item.path)] = counts.get(top_folder(item.path), 0) + 1
    want = [{"path": p, "notes": counts[p]} for p in sorted(counts, key=str.encode)]
    if index != want:
        wrong("count", f"folder_index is {index}, the notes listed give {want}")
    return sources, derived, problems


def render(name, sources, derived):
    """The answer a server gives when these are the notes it lists: the counts and the
    folders agree with them. Only the fields `parse` reads."""
    listed = [i for items in derived for i in items]

    def grouped(items):
        folders = {}
        for item in items:
            folders.setdefault(top_folder(item.path), []).append(item)
        return [(p, folders[p]) for p in sorted(folders, key=str.encode)]

    pages = []
    for number, items in enumerate(derived, 1):
        vault = {"id": name, "notes": len(listed), "sources": [], "folders": [
            {"path": p, "notes": [{"vault": i.vault, "path": i.path, "title": i.title}
                                  for i in group]} for p, group in grouped(items)]}
        if number == 1:
            vault["sources"] = [{"path": s.path, "title": s.title} for s in sources]
            vault["folder_index"] = [{"path": p, "notes": len(g)} for p, g in grouped(listed)]
        page = {"vaults": [vault], "more": number < len(derived)}
        if page["more"]:
            page["cursor"] = f"c{number}"
        pages.append(page)
    return pages


def check_order(sources, derived):
    """Path order as far as the answer shows it: among the sources, inside each folder
    of a page, and from one page to the next."""
    problems = []

    def ascending(what, items):
        for a, b in zip(items, items[1:]):
            if a.path.encode() > b.path.encode():
                problems.append(("order", f"{what}: {b.path} after {a.path}"))

    ascending("sources", sources)
    reached = None
    for number, items in enumerate(derived, 1):
        folders = {}
        for item in items:
            folders.setdefault(top_folder(item.path), []).append(item)
        for group in folders.values():
            ascending(f"page {number}", group)
        if not items:
            continue
        first = min(items, key=lambda i: i.path.encode())
        if reached and first.path.encode() < reached.path.encode():
            problems.append(("order", f"page {number}: {first.path} after {reached.path}"))
        reached = max(items, key=lambda i: i.path.encode())
    return problems


def check_listing(root, caller, name, answer, never=None):
    """Every problem of one listing, as (kind, text). `never` is the answer for a vault that
    never existed, to the same caller."""
    expected = root.expected(caller, name)
    if isinstance(answer, Refusal):
        if expected is not None:
            return [("refused", f"{caller} may read {name}: {answer.body}")] + [
                ("missing", f"{name}/{n.path}") for n in expected]
        return check_refusal(name, answer, never)
    sources, derived, problems = parse(name, answer)
    if expected is None:
        problems.append(("served", f"{caller} may not read {name}"))
    allowed = {Item(n.path, n.title, n.source, n.vault) for n in expected or ()}
    seen = set()
    for item in sources + [i for items in derived for i in items]:
        if item in seen:
            problems.append(("repeated", f"{name}/{item.path}"))
            continue
        seen.add(item)
        if item in allowed:
            continue
        owner = root.owner(item.path, item.title)
        if owner is None or owner.source != item.source:
            problems.append(("unknown", f"{item}"))
            continue
        if caller not in root.vault(owner.vault).readers:
            problems.append(("hidden", f"{owner.vault}/{owner.path} to {caller}"))
        if name not in (owner.vault, item.vault) or owner.vault != item.vault:
            problems.append(("elsewhere", f"{owner.vault}/{owner.path} in {name}, as {item.vault}"))
    for item in sorted(allowed - seen, key=lambda i: i.path.encode()):
        problems.append(("missing", f"{name}/{item.path}"))
    return problems + check_order(sources, derived)


def check_refusal(name, answer, never):
    """Contract 7.3: exactly as a vault that does not exist."""
    error = answer.body.get("error", {})
    # When that vault is answered, its own listing is the problem, not this refusal.
    known = never.body.get("error", {}).get("message") if isinstance(never, Refusal) else None
    want = known.replace(fixtures.NEVER, name) if known else None
    if (answer.status, error.get("code"), set(answer.body)) != (404, "not_found", {"error"}):
        return [("wording", f"{name}: {answer.status} {answer.body}")]
    if want is not None and error != {"code": "not_found", "message": want}:
        return [("wording", f"{name}: {error}, expected {want!r}")]
    return []


def check_overview(root, caller, body):
    """`GET /api/graph` without a vault: each readable vault once, with its count of
    derived notes."""
    if isinstance(body, Refusal):
        return [("refused", f"the overview for {caller}: {body.body}")]
    problems = []
    if "cut" in body or body.get("more") is not False:
        problems.append(("shape", "the overview is cut or paged"))
    listed = [(v.get("id"), v.get("notes")) for v in body.get("vaults", ())]
    names = [name for name, _ in listed]
    readable = root.readable(caller)
    problems += [("refused", f"the overview for {caller} leaves out {n}")
                 for n in readable if n not in names]
    problems += [("served", f"the overview for {caller} names {n}")
                 for n in names if n not in readable]
    if len(names) != len(set(names)):
        problems.append(("repeated", f"the overview for {caller}: {names}"))
    for name, count in listed:
        if name in readable:
            want = sum(not n.source for n in root.expected(caller, name))
            if count != want:
                problems.append(("count", f"the overview gives {name} {count} notes, not {want}"))
    return problems


def note_of(root, loc):
    """The fixture's note at a hit's place, by vault, path and checksum."""
    return next((n for v in root.vaults for n in v.notes
                 if (n.vault, n.path, n.checksum) == (loc["vault"], loc["note"], loc["checksum"])), None)


def check_search(root, caller, pages):
    """One hit for each note the caller may read, and no other. Ranking is not judged."""
    if isinstance(pages, Refusal):
        return [("refused", f"the search for {caller}: {pages.body}")] + [
            ("missing", f"{n.vault}/{n.path}") for n in root.all_expected(caller)]
    problems, seen = [], set()
    readable = root.readable(caller)
    for number, page in enumerate(pages, 1):
        if set(page) - {"hits", "vaults", "more", "cursor"}:
            problems.append(("shape", f"page {number} is not whole: {sorted(page)}"))
        if page["more"] is not (number < len(pages)):
            problems.append(("shape", f"page {number} of {len(pages)}: more is {page['more']}"))
        if over_limits(page, len(page["hits"])):
            problems.append(("shape", f"page {number} is over the limits of a page"))
        problems += [("served", f"the search for {caller} names {v}")
                     for v in page["vaults"] if v not in readable]
        problems += [("refused", f"the search for {caller} leaves out {v}")
                     for v in readable if v not in page["vaults"]]
        for hit in page["hits"]:
            note = note_of(root, hit["loc"])
            if note is None:
                problems.append(("unknown", f"{hit['loc']}"))
            elif note.vault not in readable:
                problems.append(("hidden", f"{note.vault}/{note.path} to {caller}"))
            elif note in seen:
                problems.append(("repeated", f"{note.vault}/{note.path}"))
            seen.add(note)
    return problems + [("missing", f"{n.vault}/{n.path}")
                       for n in root.all_expected(caller) if n not in seen]


# ---- Controls: a listing with one fault, which the checker has to find ----

def controls(root, caller, name, pages, refused):
    """Faulty versions of a real answer of at least two pages, each as (what was done,
    the vault asked for, the answer, the kinds the checker must report, and no others).
    The counts are made to agree with the fault, so they do not give it away.

    `refused` is a vault with derived notes that the caller may not read."""
    sources, derived, problems = parse(name, pages)
    listed = [i for items in derived for i in items]
    assert not problems and len(derived) >= 2 and len(sources) >= 2, "a plain listing"
    private = next(n for n in root.vault(refused).notes if not n.source)
    other = next(n for v in root.vaults if v.id != name and caller in v.readers
                 for n in v.notes if not n.source)
    twin = next(i for i in listed if any(n.path == i.path for n in root.vault(refused).notes))
    double = next(n for n in root.vault(refused).notes if n.path == twin.path)

    def item(note, vault=None):
        return Item(note.path, note.title, note.source, vault or note.vault)

    def answer(items, sources=sources, size=fixtures.PAGE_NOTES):
        return render(name, sources, [items[i:i + size] for i in range(0, len(items), size)])

    def adding(extra):
        return answer(sorted(listed + [extra], key=lambda i: i.path.encode()))

    def swapped(i, j):
        items = list(listed)
        items[i], items[j] = items[j], items[i]
        return answer(items)

    return [
        ("nothing changed", name, answer(listed), set()),
        ("the first allowed note dropped", name, answer(listed[1:]), {"missing"}),
        ("the last allowed note dropped", name, answer(listed[:-1]), {"missing"}),
        ("the last page dropped", name,
         answer(listed[:-len(derived[-1])]), {"missing"}),
        ("an allowed source dropped", name, answer(listed, sources[1:]), {"missing"}),
        ("a private note added, under its own vault's name", name,
         adding(item(private)), {"hidden", "elsewhere"}),
        ("a private note added, under the listed vault's name", name,
         adding(item(private, name)), {"hidden", "elsewhere"}),
        ("a note swapped for the private one at the same path", name,
         answer([item(double, name) if i is twin else i for i in listed]),
         {"hidden", "elsewhere", "missing"}),
        ("a note of another readable vault added", name, adding(item(other)), {"elsewhere"}),
        ("a note that does not exist added", name,
         adding(replace(listed[0], title="Invented")), {"unknown"}),
        ("a note listed twice", name, adding(listed[0]), {"repeated"}),
        ("two notes of a page swapped", name, swapped(0, 1), {"order"}),
        ("two notes of different pages swapped", name, swapped(0, -1), {"order"}),
        ("a vault the caller may not read, answered with nothing in it", refused,
         render(refused, [], [[]]), {"served"}),
        ("a vault the caller may not read, listed", refused,
         render(refused, [], [[item(private)]]), {"served", "hidden"}),
        ("a readable vault refused", name, Refusal(404, {"error": {
            "code": "not_found", "message": "no vault"}}), {"refused", "missing"}),
    ]


def search_controls(root, caller, pages, refused):
    """The same for a search of at least two pages: (what was done, the pages, the kinds)."""
    assert len(pages) >= 2 and not check_search(root, caller, pages)
    hits = [hit for page in pages for hit in page["hits"]]
    vaults = pages[0]["vaults"]
    private = root.vault(refused).notes[0]
    leak = {"loc": {"vault": private.vault, "note": private.path, "checksum": private.checksum}}

    def answer(hits, vaults=vaults, size=fixtures.PAGE_NOTES):
        parts = [hits[i:i + size] for i in range(0, len(hits), size)]
        return [{"hits": part, "vaults": vaults, "more": number < len(parts)}
                for number, part in enumerate(parts, 1)]

    return [
        ("nothing changed", answer(hits), set()),
        ("an allowed hit dropped", answer(hits[1:]), {"missing"}),
        ("the last page dropped", answer(hits[:-len(pages[-1]["hits"])]), {"missing"}),
        ("a hit in a private vault added", answer([leak] + hits), {"hidden"}),
        ("a hit that names no note added",
         answer([{"loc": {**leak["loc"], "note": "invented.md"}}] + hits), {"unknown"}),
        ("a hit given twice", answer(hits + hits[:1]), {"repeated"}),
        ("a private vault named among those searched", answer(hits, vaults + [refused]), {"served"}),
    ]
