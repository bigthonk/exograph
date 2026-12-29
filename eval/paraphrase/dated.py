#!/usr/bin/env python3
"""Score the weekly rotation before and after a correction, without a model."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

import run

EXAMPLE = run.HERE.parents[1] / "examples/recall-experiment"
sys.path.insert(0, str(EXAMPLE))
import recall  # noqa: E402

BEFORE, AFTER = "2026-12-13", "2026-12-14"
CHANGE = "sources/rota-change.md"
QUERY, ALIAS = "weekly rotation", "on-call rota"


def relevance(rows, fixtures, original):
    """Validate the independent line labels before consulting search."""
    dates = {BEFORE: {}, AFTER: {}}
    for row in rows:
        day, status = row["date"], row["status"]
        if status not in ("current", "withdrawn", "ambiguous"):
            raise ValueError("unknown rotation status")
        vault, note, line = row["vault"], row["note"], int(row["line"])
        pin = vault, note, line
        if day not in dates or (day == BEFORE and note == CHANGE):
            raise ValueError("unexpected snapshot date for pin")
        if vault != "org" or pin in dates[day]:
            raise ValueError("unexpected or duplicate pin")
        _, lines = fixtures[vault, note]
        if not 1 <= line <= len(lines) or not row["evidence"] or row["evidence"] not in lines[line - 1]:
            raise ValueError("dated evidence moved")
        dates[day][pin] = status
    if (dates[BEFORE] != {original: "current"} or dates[AFTER].get(original) != "withdrawn"
            or sorted(dates[AFTER].values()) != ["ambiguous", "current", "withdrawn"]):
        raise ValueError("incomplete rotation labels")
    return dates


def score(labels, hits):
    statuses = [labels.get(hit, "unrelated") for hit in hits]
    top = statuses[0] if statuses else None
    rank = statuses.index("current") + 1 if "current" in statuses else None
    evidence = set(statuses) - {"unrelated"}
    if rank:
        support = "current"
    elif not evidence:
        support = "none"
    elif len(evidence) == 1:
        support = evidence.pop() + "-only"
    else:
        support = "mixed"
    return {"first_applicable": rank, "top": top, "unsafe_top": top in ("withdrawn", "ambiguous"),
            "missing_authority": rank is None,
            "withdrawn_ahead": rank is not None and "withdrawn" in statuses[:rank - 1],
            "support": support}


def location(hit, fixtures, *, owner=False):
    loc = hit["loc"]
    vault, note = loc["vault"], loc["note"]
    allowed = ("org", run.PRIVATE) if owner else ("org",)
    if hit["scope"] != "notes" or vault not in allowed:
        raise RuntimeError("unexpected scope or private hit")
    checksum, lines = fixtures[vault, note]
    if checksum != loc["checksum"]:
        raise RuntimeError("unexpected source checksum")
    if "lines" not in loc:
        return vault, note, None
    start, end = loc["lines"]
    if not 1 <= start == end <= len(lines):
        raise RuntimeError("unexpected source span")
    return vault, note, start


def checked_search(server, args, fixtures, *, owner=False):
    ok, body, _ = server.call("search", args)
    if not ok or run.mcp.check("search", args, ok, body) or run.was_cut(body) or any(
            body.get(k) for k in ("partial", "unindexed", "skipped")):
        raise RuntimeError("failed or incomplete search")
    expected = ["org", run.PRIVATE] if owner else ["agent/scout", "org", "person/lee"]
    if body["vaults"] != expected:
        raise RuntimeError("unexpected vaults")
    count = len(body["hits"])
    if count > args["limit"] or (body["more"] and count < args["limit"]):
        raise RuntimeError("unexpected page size")
    if args.get("mode") == "literal" and "match" in body:
        raise RuntimeError("unexpected search result")
    # Even a hit that does not survive merging has to be readable and intact.
    return body, [location(hit, fixtures, owner=owner) for hit in body["hits"]]


def rankings(server, glossary, fixtures):
    # Capture the direct response from the actual client, before its merge.
    args = {"scope": ["notes"], "limit": recall.LIMIT, "query": QUERY}
    calls = {}

    def search(request):
        query = request["query"]
        if request != dict(args, query=query):
            raise RuntimeError("unexpected search arguments")
        body, calls[query] = checked_search(server, request, fixtures)
        return True, body

    _, expanded = recall.recall(search, args, glossary)
    if ([s["query"] for s in expanded["searches"]] != [QUERY, ALIAS]
            or expanded.get("more_expansions")):
        raise RuntimeError("rotation alias not tested")
    direct = calls[QUERY]
    partial = expanded["searches"][0].get("match") == "partial"
    _, literal = checked_search(server, dict(args, mode="literal"), fixtures)
    return {"words": [] if partial else direct, "words+partial": direct, "literal": literal,
            "aliases": [location(hit, fixtures) for hit in expanded["hits"]]}


def measure(binary, root, glossary, fixtures, private=True):
    report = json.loads(subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"]))
    if not report["ok"] or report["vault"]["notes"] != len(fixtures):
        raise RuntimeError("incomplete sync")
    if private:
        with run.session(binary, root, ["--as", "person:ren"]) as owner:
            args = {"scope": ["notes"], "limit": recall.LIMIT, "query": QUERY, "mode": "literal"}
            _, control = checked_search(owner, args, fixtures, owner=True)
            if (run.PRIVATE, "sources/operations.md", 2) not in control:
                raise RuntimeError("missing private control")
    with run.session(binary, root, ["--as", "agent:scout", "--for", "person:lee"]) as server:
        return rankings(server, glossary, fixtures)


def experiment(binary):
    if ("org", CHANGE) in run.FIXTURES:
        raise ValueError("rotation change already in the original vault")
    (question, original), = [pair for pair in run.cases() if pair[0]["id"] == "01"]
    key = recall.normal(QUERY)
    entry = recall.load_glossary(EXAMPLE / "glossary.json")[key]
    if question["query"] != QUERY or entry != (QUERY, [ALIAS]):
        raise ValueError("rotation question or glossary changed")
    glossary = {key: entry}
    vaults = run.HERE / "vaults"
    update = run.HERE / Path(CHANGE).name
    if update.is_symlink() or vaults.is_symlink() or any(p.is_symlink() for p in vaults.rglob("*")):
        raise ValueError("unexpected symlink in rotation fixtures")
    change = update.read_bytes()
    fixtures = dict(run.FIXTURES)
    checksum = "sha256:" + hashlib.sha256(change).hexdigest()
    fixtures["org", CHANGE] = (checksum, change.decode().splitlines())
    with (run.HERE / "dated.tsv").open(encoding="utf-8", newline="") as f:
        dates = relevance(csv.DictReader(f, delimiter="\t"), fixtures, original)

    results = []
    for day, labels in dates.items():
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "exograph.toml").write_text(run.CONFIG, encoding="utf-8")
            shutil.copytree(vaults, root / "vaults")
            if day == AFTER:
                (root / "vaults/org" / CHANGE).write_bytes(change)
            notes = fixtures if day == AFTER else run.FIXTURES
            got = measure(binary, root, glossary, notes)
            shutil.rmtree(root / "index")
            if got != measure(binary, root, glossary, notes):
                raise RuntimeError("different rankings after rebuilding the index")
            shutil.rmtree(root / "vaults" / run.PRIVATE)
            public = {pin: data for pin, data in notes.items() if pin[0] == "org"}
            if got != measure(binary, root, glossary, public, private=False):
                raise RuntimeError("a hidden vault changed the rankings")
            policies = {name: dict(score(labels, hits), hits=hits) for name, hits in got.items()}
            results.append({"date": day, "policies": policies})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    binary = parser.parse_args().binary.resolve()
    try:
        with tempfile.TemporaryDirectory() as home, patch.dict(
                os.environ, {"HOME": home, "PATH": os.defpath}, clear=True):
            print(json.dumps(experiment(binary), indent=2))
    except (ValueError, KeyError, RuntimeError, OSError, subprocess.CalledProcessError) as error:
        parser.error(f"comparison unavailable: {error}")
