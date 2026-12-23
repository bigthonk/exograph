#!/usr/bin/env python3
"""Measure note retrieval on the fixed paraphrase holdout, without a model."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import csv
import hashlib
import json
from pathlib import Path
import shutil
from statistics import mean
import subprocess
import sys
import tempfile
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

CONFIG = """schema = 2
organisation = "studio"
[people.ren]
[people.lee]
[agents.scout]
owner = "person:lee"
"""
PRIVATE = "person/ren"


def fixtures():
    notes = {}
    for vault in ("org", PRIVATE):
        root = HERE / "vaults" / vault
        for path in root.rglob("*.md"):
            data = path.read_bytes()
            checksum = "sha256:" + hashlib.sha256(data).hexdigest()
            notes[vault, path.relative_to(root).as_posix()] = (checksum, data.decode().splitlines())
    return notes


FIXTURES = fixtures()


def table(name):
    with (HERE / name).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    keyed = {row["id"]: row for row in rows}
    if not rows or len(rows) != len(keyed):
        raise ValueError(f"{name}: missing rows or duplicate IDs")
    return keyed


def cases():
    questions = table("questions.tsv")
    expected = table("expected.tsv")
    if questions.keys() != expected.keys():
        raise ValueError("questions and pins must have identical IDs")
    pairs = []
    for ident, question in questions.items():
        row = expected[ident]
        pin = None
        if row["vault"] != "-":
            vault, note, line = row["vault"], row["note"], int(row["line"])
            _, lines = FIXTURES[vault, note]
            if not 1 <= line <= len(lines) or not row["evidence"] or row["evidence"] not in lines[line - 1]:
                raise ValueError(f"{ident}: pinned evidence moved")
            pin = (vault, note, line)
        if (pin is None) != (question["class"] == "unavailable"):
            raise ValueError(f"{ident}: inconsistent availability")
        pairs.append((question, pin))
    return pairs


class Response(NamedTuple):
    locations: list
    size: int
    partial: bool


def location(loc):
    vault, note = loc["vault"], loc["note"]
    checksum, lines = FIXTURES[vault, note]
    if loc["checksum"] != checksum:
        raise RuntimeError(f"unexpected checksum for {vault}/{note}")
    if "lines" not in loc:
        return vault, note, None  # Title hits occupy a rank but cannot satisfy a line pin.
    start, end = loc["lines"]
    if not 1 <= start == end <= len(lines):
        raise RuntimeError(f"unexpected source span for {vault}/{note}")
    return vault, note, start


def was_cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(was_cut(v) for v in value.values())
    return isinstance(value, list) and any(was_cut(v) for v in value)


def search(server, query, mode, *, owner=False):
    # The whole corpus fits in a single page, so even ranks below five are observable.
    args = {"query": query, "mode": mode, "scope": ["notes"], "limit": 100}
    frame = server.request("tools/call", {"name": "search", "arguments": args})
    result = frame["result"]
    body = result["structuredContent"]
    text, = result["content"]
    if result.get("isError") or text["type"] != "text" or json.loads(text["text"]) != body:
        raise RuntimeError(f"{mode} search failed or inconsistent MCP content: {query}")
    errors = mcp.check("search", args, True, body)
    if errors or was_cut(body) or any(body.get(k) for k in ("more", "partial", "unindexed", "skipped")):
        raise RuntimeError(f"invalid or incomplete search for {query}: {errors}")
    expected_vaults = ["org", PRIVATE] if owner else ["agent/scout", "org", "person/lee"]
    if body["vaults"] != expected_vaults:
        raise RuntimeError(f"unexpected vaults for {query}")
    if mode != "words" and "match" in body:
        raise RuntimeError(f"unexpected fallback for {mode}")
    locations = []
    for hit in body["hits"]:
        if hit["scope"] != "notes":
            raise RuntimeError(f"unexpected hit for {query}")
        locations.append(location(hit["loc"]))
    return Response(locations, len(text["text"].encode("utf-8")), body.get("match") == "partial")


def score(pin, locations):
    if not locations:
        return "abstain", None
    if pin is None:
        return "false-positive", None
    rank = locations.index(pin) + 1 if pin in locations else None
    return ("correct" if rank == 1 else "wrong-current"), rank


def measure(pin, words, literal):
    # Partial is a fallback of words, never a third mode on the wire.
    for name, response in (("words", words), ("literal", literal), ("words+partial", words)):
        locations = [] if name == "words" and response.partial else response.locations
        yield name, *score(pin, locations), response.size, response.partial


def summary(rows, answerable):
    outcomes, ranks, sizes, partials = zip(*rows)
    found = [rank for rank in ranks if rank is not None]

    def recall(k):
        return f"{sum(rank <= k for rank in found)}/{len(rows)}" if answerable else "-"

    return (recall(1), recall(5), outcomes.count("wrong-current"), outcomes.count("false-positive"),
            outcomes.count("abstain"), sum(partials), f"{mean(found):.1f}" if found else "-",
            f"{mean(sizes):.1f}")


@contextmanager
def session(binary, root, caller):
    server = mcp.Server(binary, root, caller)
    try:
        server.handshake()
        yield server
    finally:
        server.close()


def evaluate(binary, root):
    pairs = cases()
    (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
    shutil.copytree(HERE / "vaults", root / "vaults")
    sync = subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"])
    report = json.loads(sync)
    if not report["ok"] or report["vault"]["notes"] != len(FIXTURES):
        raise RuntimeError("fixture sync incomplete")

    # Prove the private distractor is searchable before testing a different caller.
    with session(binary, root, ["--as", "person:ren"]) as owner:
        for query, line in [("weekly rotation", 2), ("mulberry stipend", 3)]:
            control = search(owner, query, "literal", owner=True)
            if (PRIVATE, "sources/operations.md", line) not in control.locations:
                raise RuntimeError("missing private control")

    groups = defaultdict(list)
    print("id\tclass\tpolicy\toutcome\trank\tbytes\tpartial")
    with session(binary, root, ["--as", "agent:scout", "--for", "person:lee"]) as server:
        for question, pin in pairs:
            words = search(server, question["query"], "words")
            literal = search(server, question["query"], "literal")
            if any(vault != "org" for vault, _, _ in words.locations + literal.locations):
                raise RuntimeError(f"{question['id']}: private hit")
            for policy, outcome, rank, size, partial in measure(pin, words, literal):
                groups[question["class"], policy].append((outcome, rank, size, partial))
                print(question["id"], question["class"], policy, outcome, rank or "-", size,
                      int(partial), sep="\t")

    print("\nclass\tpolicy\tR@1\tR@5\twrong-current\tfalse-positive\tabstain\tpartial\tmean-rank\tmean-bytes")
    for (kind, policy), rows in groups.items():
        print(kind, policy, *summary(rows, kind != "unavailable"), sep="\t")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        evaluate(args.binary.resolve(), Path(directory))
