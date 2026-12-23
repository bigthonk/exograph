#!/usr/bin/env python3
"""Which decisions might need review if the hall holds 40 people instead of 80?"""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp


HALL = ("org", "sources/capacity.md")
PLAN = ("org", "sources/plan.md")
TWIN = ("person/alex", "sources/capacity.md")
SEATS = ("org", "seats.md")
TICKETS = ("org", "tickets.md")
LUNCH = ("org", "lunch.md")
ORDER = ("org", "order.md")
BADGES = ("org", "badges.md")
PARKING = ("person/alex", "parking.md")

# Expected incoming paths, independent of the results of search, append and links.
# Each row is (hop, decision, destination, relation name or None for served).
EXPECTED = {
    "relation": [(1, SEATS, HALL, "src"), (2, TICKETS, SEATS, "mentions"),
                 (3, SEATS, TICKETS, "mentions")],
    "evidence": [(1, LUNCH, HALL, None), (1, SEATS, HALL, None), (2, ORDER, LUNCH, None)],
}


def check(label, got, expected):
    if got != expected:
        raise AssertionError(f"{label}: got {got!r}, expected {expected!r}")


@contextmanager
def session(binary, root):
    server = mcp.Server(binary, root, ["--as", "person:alex"])
    try:
        server.handshake()
        yield server
    finally:
        status = server.close()
    check("server exit status", status, 0)


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(cut(v) for v in value.values())
    return isinstance(value, list) and any(cut(v) for v in value)


def call(server, tool, **args):
    ok, body, _ = server.call(tool, args)
    if not ok or cut(body):
        raise RuntimeError(f"incomplete {tool} {args}: {body}")
    # eval/session.py KNOWN: AppendResult also names its vault. Check it separately.
    if tool == "note_append" and "vault" in body:
        check("append vault", body.pop("vault"), args["vault"])
    check(tool + " shape", mcp.check(tool, args, ok, body), [])
    if tool == "links":
        check("readable vaults", body["vaults"], ["org", "person/alex"])
    if tool == "search":
        check("searched vaults", body["vaults"], args["vault"])
    return body


def file(root, key):
    return root.joinpath("vaults", *key)


def location(root, key):
    raw = file(root, key).read_bytes()
    return dict(vault=key[0], note=key[1], checksum="sha256:" + sha256(raw).hexdigest())


def decision(root, key):
    """One decision per note. Compute its ID from disk (contract 4.4)."""
    lines = file(root, key).read_bytes().splitlines()
    (number, line), = [(i, s.strip()) for i, s in enumerate(lines, 1)
                       if s.lstrip().startswith(b"- [decision] ")]
    return dict(location(root, key), lines=[number, number], line_id=sha256(line[2:]).hexdigest()[:12])


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)


def snapshot(root):
    vaults = root / "vaults"
    return {p.relative_to(vaults): sha256(p.read_bytes()).hexdigest()
            for p in vaults.rglob("*.md")}


def seed(binary, root):
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "example"\n[people.alex]\nteams = []\n')
    for key, title, text in [
        (HALL, "Capacity", "The fair hall can seat 80 people."),
        (PLAN, "Plan", "The fair serves soup and issues one ticket per chair."),
        (TWIN, "Capacity", "The garage holds two cars."),
    ]:
        path = file(root, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\ntitle: {title}\ntype: source\n---\n{text}\n")
    sync(binary, root)

    def write(key, title, text, source, query=None, hits=()):
        vault, note = key
        with session(binary, root) as server:
            if query:
                page = call(server, "search", query=query, scope=["notes"], mode="literal",
                            vault=[vault], verbosity="concise")
                if any(page.get(k) for k in ("more", "partial", "skipped", "unindexed", "match")):
                    raise RuntimeError(f"incomplete search for {query}: {page}")
                expected = [dict(location(root, h), lines=[5, 5]) if h[1].startswith("sources/")
                            else decision(root, h) for h in hits]
                check(query + " hits", sorted((h["loc"] for h in page["hits"]), key=lambda n: n["note"]),
                      sorted(expected, key=lambda n: n["note"]))
            result = call(server, "note_append", vault=vault, note=note, title=title,
                          verbosity="detailed", observations=[dict(
                              category="decision", text=text, provenance="stated",
                              sources=[dict(title=source)], date="2026-12-01")])
            served = result["served"]
            check(title + " code", served["code"], [])
            check(title + " commits", served["commits"], [])
            check(title + " served", sorted((n["vault"], n["path"], n["checksum"])
                                            for n in served["notes"]),
                  sorted((*h, location(root, h)["checksum"]) for h in hits))
            check(title + " tools", served["tools"], {"search": 1} if query else {})
            loc = decision(root, key)
            check(title + " path", result["note"], note)
            check(title + " checksum", result["checksum"], loc["checksum"])
            check(title, result["written"], [dict(line=loc["lines"][0], line_id=loc["line_id"])])
            line = file(root, key).read_text().splitlines()[loc["lines"][0] - 1].strip()
            if not line.startswith(f"- [decision] {text} #stated ") or f" src:[[{source}]]" not in line:
                raise AssertionError(f"unexpected decision or citation: {line}")

    write(SEATS, "Seating", "Set out 80 chairs for [[Tickets]].", "Capacity", "hall", [HALL])
    write(TICKETS, "Tickets", "Sell one ticket per chair in [[Seating]].", "Plan")
    write(LUNCH, "Lunch", "Serve lentil soup.", "Plan", "fair", [HALL, PLAN])
    write(ORDER, "Order", "Order lentils.", "Plan", "lentil", [LUNCH])
    write(BADGES, "Badges", "Print meal badges for [[Lunch]].", "Plan", "Sell one", [TICKETS])
    write(PARKING, "Parking", "Reserve one space.", "Capacity", "garage", [TWIN])


def walk(server, start, kind, depth, pages, direction="in"):
    args = dict(vault=start[0], note=start[1], direction=direction, kind=[kind],
                depth=depth, limit=1)
    edges = []
    for _ in range(pages):
        page = call(server, "links", **args)
        if len(page["edges"]) > 1 or (not page["edges"] and (page["more"] or edges)):
            raise RuntimeError(f"invalid links page: {page}")
        for edge in page["edges"]:
            check("edge kind", edge["kind"], kind)
            check("edge author", edge["by"], {"actor": "person:alex", "kind": "human"})
            edges.append((edge["depth"], edge["from"], edge["to"], edge.get("name")))
        if not page["more"]:
            return edges, False
        args["cursor"] = page["cursor"]
    return edges, True


def expected_edges(root, rows):
    return [(hop, decision(root, key), location(root, dest), name)
            for hop, key, dest, name in rows]


def identifier(loc):
    return f"{loc['vault']}/{loc['note']}#^{loc['line_id']}"


def ids(edges):
    return {identifier(src) for _, src, _, _ in edges}


def path(edge):
    hop, src, dst, name = edge
    return f"hop {hop}  {identifier(src)} --{name or 'served'}--> {dst['vault']}/{dst['note']}"


def evaluate(server, root, verbose):
    results = []
    for kind, rows in EXPECTED.items():
        expected = expected_edges(root, rows)
        for depth, pages in [(1, 8), (2, 8), (5, 1), (5, 8)]:
            edges, more = walk(server, HALL, kind, depth, pages)
            within = [edge for edge in expected if edge[0] <= depth]
            label = f"{kind} depth={depth} pages<={pages}"
            missing = [path(e) for e in expected if e not in edges]
            check(label + " more", more, len(within) > pages)
            check(f"{label} reverse paths (missing {missing})", edges, within[:pages])
            if verbose:
                status = "incomplete (page budget)" if more else (
                    "incomplete (depth)" if missing else "all fixture paths")
                print(f"{label}  {status}  reached={sorted(ids(edges))}")
                if missing:
                    print(f"  Missing IDs: {sorted(ids(expected) - ids(edges))}")
                for edge in missing or map(path, edges):
                    print("  " + ("Missing " if missing else "") + edge)
            results.append(edges)

        # The homonym is readable and has its own incoming links in both classes.
        twin = expected_edges(root, [(1, PARKING, TWIN, "src" if kind == "relation" else None)])
        check("other vault " + kind, walk(server, TWIN, kind, 5, 8), (twin, False))
        # Cross-check each reverse edge against a one-hop outward lookup, including
        # the citation of Plan (and the hit on it) outside the hall's reverse walk.
        extra = ([(1, key, PLAN, "src") for key in (TICKETS, LUNCH, ORDER, BADGES)]
                 if kind == "relation" else [(1, LUNCH, PLAN, None)])
        # Badges is one hop from a note reached only through the opposite kind.
        # A walk that filters only after traversal would wrongly include it.
        target, name = (LUNCH, "mentions") if kind == "relation" else (TICKETS, None)
        mixed = expected_edges(root, [(1, BADGES, target, name)])
        check("mixed path " + kind, walk(server, target, kind, 1, 8), (mixed, False))
        all_edges = expected + twin + mixed + expected_edges(root, extra)
        for key in (SEATS, TICKETS, LUNCH, ORDER, BADGES, PARKING):
            line = decision(root, key)
            outgoing = [(1, src, dst, name) for _, src, dst, name in all_edges
                        if src == line]
            outgoing.sort(key=lambda row: row[2]["note"])
            check(f"{key} outgoing {kind}", walk(server, key, kind, 1, 8, "out"), (outgoing, False))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=HERE.parents[1] / "rattle/rust/target/debug/exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        seed(args.binary, root)
        original = snapshot(root)
        with session(args.binary, root) as server:
            first = evaluate(server, root, True)
        check("notes after first walk", snapshot(root), original)
        shutil.rmtree(root / "index")
        sync(args.binary, root)
        check("notes after rebuild", snapshot(root), original)
        with session(args.binary, root) as server:
            check("rebuild", evaluate(server, root, False), first)
        check("notes after second walk", snapshot(root), original)
    print("PASS: same paths after rebuild. Review candidates only. No decisions invalidated.")


if __name__ == "__main__":
    main()
