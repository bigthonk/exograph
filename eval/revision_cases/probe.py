#!/usr/bin/env python3
"""Try today's v2 reads against a correction and a backdated later edit."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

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
    if not ok or body.get("cut") or body.get("truncated") or body.get("more"):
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


def check_paths(reader, vault, revisions):
    for kind, expected in [
        ("relation", [("seats-1", "hall-1"), ("tickets-1", "seats-1")]),
        ("evidence", [("lunch-1", "hall-1")]),
    ]:
        result = call(reader, "links", vault=vault, note="capacity.md", direction="in",
                      kind=[kind], depth=2)
        edges = [(edge["kind"], edge["from"]["vault"], edge["from"]["line_id"], edge["from"]["checksum"],
                  edge.get("name"), edge["to"]["vault"], edge["to"]["checksum"], edge["depth"])
                 for edge in result["edges"]]
        name = "mentions" if kind == "relation" else None
        if edges != [(kind, vault, *revisions[src], name, vault, revisions[dst][1], depth)
                     for depth, (src, dst) in enumerate(expected, 1)]:
            raise RuntimeError("unexpected pre-change " + kind)


def probe(binary, root):
    case = json.loads((HERE / "hall.json").read_text(encoding="utf-8"))
    vault = case["scope"]
    seed(root, case)
    sync(binary, root)
    revisions = {}
    # A new session for each write keeps served evidence local to that decision.
    for row in case["before"]:
        with client(binary, root, case["writer"]) as writer:
            append(writer, vault, row, revisions)
    with client(binary, root, case["writer"]) as writer:
        for row in case["before"]:
            note = call(writer, "read", vault=vault, note=row["note"])
            line, = note["lines"]
            if (line["loc"]["line_id"], note["loc"]["checksum"]) != revisions[row["id"]]:
                raise RuntimeError("unexpected pre-change revision")
            if line["category"] != row["category"] or line["valid"] != {"from": "2026-06-01"}:
                raise RuntimeError("unexpected category or validity")
        check_paths(writer, vault, revisions)
    with client(binary, root, case["writer"]) as writer:
        append(writer, vault, case["correction"], revisions)

    with client(binary, root, case["reader"]) as reader:
        if mcp.tools_problems(reader.tools()):
            raise RuntimeError("unexpected v2 tool list")
        ok, denial, _ = reader.call("read", dict(vault="team/garage", note="capacity.md"))
        if ok or denial["error"]["code"] != "not_found":
            raise RuntimeError("denied twin")
        ticket = next(r for r in case["before"] if r["id"] == case["inspect"])
        call(reader, "read", vault=vault, note=ticket["note"])
        print("Opened Tickets. No v2 operation records the two explicit verdicts.")

    with client(binary, root, case["writer"]) as writer:
        append(writer, vault, case["later"], revisions)
    shutil.rmtree(root / "index")
    sync(binary, root)

    with client(binary, root, case["reader"]) as reader:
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
