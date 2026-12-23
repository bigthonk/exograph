#!/usr/bin/env python3
"""Which pasted lines can a fresh session find, and who gets credit?"""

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

FIXTURE = HERE / "fixture"
SOURCE = "sources/stall.md"
NOTE = "stall.md"
REVIEW = "review.md"
ORIGINAL = (FIXTURE / NOTE).read_bytes()
EDITED = ORIGINAL.replace(b"[fact] The marigold stall opens at dawn.",
                          b"[fact] The marigold stall opens at noon.")
REVIEW_BYTES = (FIXTURE / REVIEW).read_bytes()


def check(label, got, want):
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, expected {want!r}")


@contextmanager
def session(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)
    server = mcp.Server(binary, root, ["--as", "person:alex"])
    try:
        server.handshake()
        yield server
    finally:
        result = server.close()
    check("server exit", result, 0)


def call(server, tool, **args):
    args["verbosity"] = "detailed"
    ok, body, _ = server.call(tool, args)
    if not ok or any(body.get(k) for k in ("cut", "truncated", "more", "partial",
                                           "unindexed", "skipped", "match")):
        raise RuntimeError(f"{tool} failed or incomplete: {body}")
    # As in eval/session.py, AppendResult has one extra field. Check it separately.
    if tool == "note_append":
        check("write vault", body.pop("vault"), "org")
    check(tool + " shape", mcp.check(tool, args, ok, body), [])
    return body


def checksum(raw):
    return "sha256:" + sha256(raw).hexdigest()


def line_id(raw, number):
    return sha256(raw.splitlines()[number - 1].strip().removeprefix(b"- ")).hexdigest()[:12]


def evaluate(server, derived, write=None):
    edited = line_id(derived, 10) != line_id(ORIGINAL, 10)
    files = {SOURCE: ORIGINAL, NOTE: derived, REVIEW: REVIEW_BYTES}
    expected = {SOURCE: [], NOTE: [10, 11] + ([12] if write else []), REVIEW: [1]}
    observations = {}
    for path, raw in files.items():
        read = call(server, "read", vault="org", note=path)
        check(path + " bytes", read["text"].encode(), raw)
        loc = dict(vault="org", note=path, checksum=checksum(raw))
        check(path + " location", read["loc"], loc)
        lines = read.get("lines", [])
        check(path + " observations", [row["loc"]["lines"][0] for row in lines], expected[path])
        for row, number in zip(lines, expected[path]):
            check(path + " observation", row["loc"],
                  dict(loc, lines=[number, number], line_id=line_id(raw, number)))
            observations[path, number] = row

    for key, actor, kind in [((NOTE, 10), "agent:scout", "ai"),
                             ((NOTE, 11), "agent:scout", "ai"),
                             ((REVIEW, 1), "agent:unknown", "unknown")]:
        row = observations[key]
        author = row["author"]
        check(key, (author["actor"], author["kind"], author["origin"]), (actor, kind, "implicit"))
        check(key, ("written" in row, "write_id" in row), (False, False))
    pasted = observations[NOTE, 10]
    check("missing provenance and evidence", (pasted["provenance"], pasted["sources"],
                                             pasted["anchors"], pasted.get("unsourced")),
          (None, [], [], None))
    check("review pointers", observations[REVIEW, 1]["pointers"], [
        dict(type="endorses", target=NOTE, line_id=line_id(ORIGINAL, n), resolved=resolved)
        for n, resolved in [(10, not edited), (11, True)]
    ])
    if write:
        row = observations[NOTE, 12]
        check("new attribution", row["author"], write["author"])
        check("new write", row["write_id"], write["write_id"])
        check("new line", write["written"], [dict(line=12, line_id=line_id(derived, 12))])
        stamp = f"(by:alex@{row['author']['id']} {row['written']})"
        check("stamped text", write["text"], [
            f"- [fact] The marigold stall opens at dawn. #stated {stamp} src:[[{SOURCE}]] ({row['date']})"
        ])
        check("new evidence", (row["provenance"], row["sources"]),
              ("stated", [dict(target=SOURCE, resolved=True)]))

    counts = call(server, "status")["vault"]
    check("notes, observations, defects", (counts["notes"], counts["lines"], counts["defects"]),
          (3, 4 if write else 3, 1))

    # (NOTE, 6) must never appear, even though read returned the paragraph.
    dawn = [(SOURCE, 6), (SOURCE, 10)]
    if not edited:
        dawn.append((NOTE, 10))
    if write:
        dawn.append((NOTE, 12))
    queries = {
        "marigold": [(SOURCE, 6), (SOURCE, 10), (SOURCE, 11), *observations],
        "kiosk": [(SOURCE, 0), (NOTE, 0), (SOURCE, 2)],
        "dawn": dawn,
        "noon": [(NOTE, 10)] if edited else [],
    }
    return observations, {q: search(server, q, wanted, files, observations)
                          for q, wanted in queries.items()}


def search(server, query, wanted, files, observations):
    hits = call(server, "search", scope=["notes"], query=query)["hits"]
    # Use 0 for whole-note title hits, which have no line span.
    found = [(hit["loc"]["note"], hit["loc"].get("lines", [0])[0]) for hit in hits]
    check(query + " hits", sorted(found), sorted(wanted))
    for hit, (path, n) in zip(hits, found):
        loc = hit["loc"]
        if n == 0:
            check("title location", loc, dict(vault="org", note=path, checksum=checksum(files[path])))
            check("title metadata", set(hit) & {"text", "line", "by"}, set())
            continue
        check("matching text", hit["text"], [files[path].splitlines()[n - 1].decode()])
        if path == SOURCE:
            check("source location", loc, dict(vault="org", note=SOURCE,
                                               checksum=checksum(ORIGINAL), lines=[n, n]))
            check("source attribution", ("by" in hit, "line" in hit), (False, False))
        else:
            row = observations[path, n]
            check("search location", loc, row["loc"])
            check("search observation", hit["line"], row)
    return hits


def run(binary, root):
    vault = root / "vaults/org"
    (vault / "sources").mkdir(parents=True)
    shutil.copyfile(FIXTURE / "exograph.toml", root / "exograph.toml")
    for path in (SOURCE, NOTE, REVIEW):
        shutil.copyfile(FIXTURE / Path(path).name, vault / path)

    with session(binary, root) as server:
        evaluate(server, ORIGINAL)
    check("original derived bytes", (vault / NOTE).read_bytes(), ORIGINAL)
    print("6 hits for marigold. Only the source paragraph matches. "
          "The derived facts inherit agent:scout. The review gets agent:unknown.")

    check("changed target", line_id(EDITED, 10) != line_id(ORIGINAL, 10), True)
    (vault / NOTE).write_bytes(EDITED)
    with session(binary, root) as server:
        rows, _ = evaluate(server, EDITED)
        print("The opening pointer broke. The closing pointer still resolves.")
        write = call(server, "note_append", vault="org", note=NOTE,
                     expected_checksum=rows[NOTE, 10]["loc"]["checksum"],
                     observations=[dict(category="fact", text="The marigold stall opens at dawn.",
                                        provenance="stated", sources=[dict(title=SOURCE)])])
        author = write["author"]
        check("writer", (author["actor"], author["kind"], author["origin"]),
              ("person:alex", "human", "record"))
        text, = write["text"]
        repaired = EDITED + text.encode() + b"\n"
        check("append checksum", write["checksum"], checksum(repaired))
        result = evaluate(server, repaired, write)

    shutil.rmtree(root / "index")
    with session(binary, root) as server:
        check("rebuild", evaluate(server, repaired, write), result)
    for path, raw in [(SOURCE, ORIGINAL), (NOTE, repaired), (REVIEW, REVIEW_BYTES)]:
        check(path + " on disk", (vault / path).read_bytes(), raw)
    print("PASS. 7 hits after the append and rebuild. The new fact has a person:alex record. "
          "The old defect and broken pointer remain.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    with tempfile.TemporaryDirectory() as tmp:
        run(parser.parse_args().binary, Path(tmp))
