#!/usr/bin/env python3
"""Try today's v2 reads against a correction and a backdated later edit."""

import argparse
from collections import Counter
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from run import load_case

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402


@contextmanager
def client(binary, root, person):
    server = mcp.Server(binary, root, ["--as", "person:" + person])
    try:
        server.handshake()
        yield server
    finally:
        status = server.close()
    if status:
        raise RuntimeError("server exit")


def call(server, tool, **args):
    ok, body, _ = server.call(tool, dict(args, verbosity="detailed"))
    incomplete = ("cut", "truncated", "more", "partial", "skipped", "unindexed")
    if not ok or any(body.get(key) for key in incomplete):
        raise RuntimeError(f"incomplete {tool}")
    return body


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                   stdout=subprocess.DEVNULL, check=True, timeout=60)


def seed(root, case):
    root.mkdir()
    (root / "exograph.toml").write_text(
        f'schema = 2\norganisation = "{case["project"]}"\n'
        f'[people.{case["writer"]}]\n[people.{case["reader"]}]\n'
        '[people.cora]\nteams = ["garage"]\n', encoding="utf-8")
    for note in case["seed"]:
        path = root / "vaults" / note["vault"] / note["note"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\ntitle: {note["title"]}\n---\n{note["text"]}\n', encoding="utf-8")


def append(server, vault, row, revisions):
    observation = dict(category=row["category"], provenance="stated", text=row["text"],
                       date=row.get("date", "2026-06-01"), sources=[{"title": "Plan"}])
    if "effective_from" in row:
        observation["effective_from"] = row["effective_from"]
    if "replaces" in row:
        line, checksum = revisions[row["replaces"]]
        observation["text"] += f' Replaces [[{row["title"]}#^{line}]]'
        options = dict(expected_checksum=checksum)
    else:
        options = dict(title=row["title"])
    served = []
    if "read_first" in row:
        note = row["read_first"]
        loc = call(server, "read", vault=vault, note=note)["loc"]
        served.append((vault, note, loc["checksum"]))
    result = call(server, "note_append", vault=vault, note=row["note"],
                  observations=[observation], **options)
    if [(n["vault"], n["path"], n["checksum"]) for n in result["served"]["notes"]] != served:
        raise RuntimeError("unexpected served evidence")
    written, = result["written"]
    revisions[row["id"]] = (written["line_id"], result["checksum"])


def check_twin(binary, root, case):
    target = dict(vault="team/garage", note="capacity.md")
    query = dict(query="Parking capacity", mode="literal", scope=["notes"])
    # The same not_found would result if the twin were missing.
    with client(binary, root, "cora") as owner:
        note = call(owner, "read", **target)
        hit, = call(owner, "search", vault=[target["vault"]], **query)["hits"]
        if ("title: Capacity" not in note["text"].splitlines()
                or hit["loc"] != note["lines"][0]["loc"]
                or any(hit["loc"][k] != v for k, v in target.items())):
            raise RuntimeError("missing indexed garage twin")
    for person in (case["writer"], case["reader"]):
        with client(binary, root, person) as server:
            ok, denial, _ = server.call("read", target)
            if ok or denial["error"]["code"] != "not_found":
                raise RuntimeError("expected denied twin to be absent")
            result = call(server, "search", **query)
            if result["hits"] or "team/garage" in result["vaults"]:
                raise RuntimeError("denied twin visible")


def check_paths(reader, vault, revisions, rebuilt=False):
    # Mentions remain on the old lines but resolve against the current notes.
    # Served evidence keeps its original checksum.
    hall, seats = ("hall-2", "seats-2") if rebuilt else ("hall-1", "seats-1")
    expected = [
        ("seats-1", seats, "mentions", hall, 1),
        ("tickets-1", "tickets-1", "mentions", seats, 2),
    ]
    if rebuilt:
        expected.extend([(hall, hall, "supersedes", hall, 1),
                         (seats, seats, "supersedes", seats, 2)])
    evidence = [("lunch-1", "lunch-1", None, "hall-1", 1)]
    for kind, paths in [("relation", expected), ("evidence", evidence)]:
        result = call(reader, "links", vault=vault, note="capacity.md", direction="in",
                      kind=[kind], depth=2)
        edges = []
        for edge in result["edges"]:
            src, dst = edge["from"], edge["to"]
            edges.append((edge["kind"], src["vault"], src["line_id"], src["checksum"],
                          edge.get("name"), dst["vault"], dst["checksum"],
                          dst.get("line_id"), edge["depth"]))
        wanted = []
        for line, note, name, dest, depth in paths:
            target = {"hall-2": "hall-1", "seats-2": "seats-1"}.get(dest)
            pointer = revisions[target][0] if name == "supersedes" else None
            wanted.append((kind, vault, revisions[line][0], revisions[note][1], name,
                           vault, revisions[dest][1], pointer, depth))
        if Counter(edges) != Counter(wanted):
            raise RuntimeError("unexpected " + kind)


def probe(binary, root):
    case = load_case()
    vault = case["scope"]
    seed(root, case)
    sync(binary, root)
    revisions = {}
    # A new session for each write keeps served evidence local to that decision.
    for row in case["before"]:
        with client(binary, root, case["writer"]) as writer:
            append(writer, vault, row, revisions)
    check_twin(binary, root, case)
    with client(binary, root, case["reader"]) as reader:
        for row in case["before"]:
            note = call(reader, "read", vault=vault, note=row["note"])
            line, = note["lines"]
            if (line["loc"]["line_id"], note["loc"]["checksum"]) != revisions[row["id"]]:
                raise RuntimeError("unexpected pre-change revision")
            if line["category"] != row["category"] or line["valid"] != {"from": "2026-06-01"}:
                raise RuntimeError("unexpected category or validity")
        check_paths(reader, vault, revisions)
    with client(binary, root, case["writer"]) as writer:
        append(writer, vault, case["correction"], revisions)

    with client(binary, root, case["reader"]) as reader:
        if mcp.tools_problems(reader.tools()):
            raise RuntimeError("unexpected v2 tool list")
        ticket = next(r for r in case["before"] if r["id"] == case["inspect"])
        call(reader, "read", vault=vault, note=ticket["note"])
        print("Opened Tickets. No v2 operation records the two explicit verdicts.")

    with client(binary, root, case["writer"]) as writer:
        append(writer, vault, case["later"], revisions)
    shutil.rmtree(root / "index")
    sync(binary, root)
    check_twin(binary, root, case)

    with client(binary, root, case["reader"]) as reader:
        check_paths(reader, vault, revisions, rebuilt=True)
        for row in (case["correction"], case["later"]):
            result = call(reader, "read", vault=vault, note=row["note"])
            prior, checksum = revisions[row["replaces"]]
            replacement, current = revisions[row["id"]]
            old = next(line for line in result["lines"] if line["loc"]["line_id"] == prior)
            if [loc["line_id"] for loc in old["superseded_by"]] != [replacement]:
                raise RuntimeError("unresolved correction")
            if old["valid"].get("to") != row.get("effective_from", row["date"]):
                raise RuntimeError("unexpected end of validity")
            if result["loc"]["checksum"] != current or current == checksum:
                raise RuntimeError("unexpected revision after rebuild")
        target = dict(vault=vault, note="seating.md")
        ok, answer, _ = reader.call("read", dict(target, as_of="2026-06-01"))
        if not ok:
            error = answer["error"]
            if (error["code"], error["field"]) != ("invalid_argument", "as_of"):
                raise RuntimeError("unexpected historical read error")
            print("Note read rejects as_of. Trying the current note.")
            answer = call(reader, "read", **target)
        if answer["loc"]["checksum"] == revisions["seats-2"][1]:
            sys.exit("FAIL Seating checksum after rebuild matches seats-2, expected seats-1")
        raise RuntimeError("historical read changed, revisit the v2 baseline")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        binary = args.binary.resolve()
        path = os.environ["PATH"]
        os.environ.clear()
        os.environ.update(PATH=path, HOME=work, XDG_CONFIG_HOME=work, XDG_CACHE_HOME=work,
                          GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                          GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.test",
                          GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.test")
        probe(binary, Path(work) / "root")


if __name__ == "__main__":
    main()
