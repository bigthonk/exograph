#!/usr/bin/env python3
"""Measure one alias across callers and propose where to use it, without applying it."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import recall
import run

HERE = Path(run.HERE)
TEAMS = HERE / "scopes"
TERM = "weekly rotation"
WORDING = "on-call rota"


def rotation_pair(path):
    """Freeze the pair under test, even if other terms or readings are added."""
    key = recall.normal(TERM)
    entry = recall.load_glossary(path).get(key)
    if not entry or entry[0] != TERM or WORDING not in entry[1]:
        raise run.Broken("missing rotation pair in the glossary")
    return {key: (TERM, [WORDING])}


def was_cut(value):
    """Any object of an answer may report truncation (contract 3.2)."""
    if isinstance(value, dict):
        return value.get("cut") or any(was_cut(v) for v in value.values())
    return isinstance(value, list) and any(was_cut(v) for v in value)


def check_searches(log, filters=None):
    for args, body in log:
        expected = dict(filters or {}, scope=["notes"], limit=recall.LIMIT, query=args["query"])
        if args != expected:
            raise run.Broken("inconsistent scope or limit")
        # match: partial describes word overlap. partial describes an unfinished scan.
        if was_cut(body) or any(body.get(k) for k in ("partial", "unindexed", "skipped")):
            raise run.Broken("incomplete notes search")


def score(row, way, answer):
    body, log = answer
    check_searches(log)
    hits = body["hits"]
    rank = row[way]["rank"]
    first = None
    if hits:
        vault, note, lines = recall.place(hits[0])
        first = (vault, note, lines[0] if lines else None)
    return {"rank": rank, "first": first, "hits": len(hits),
            "precision": int(rank is not None) / len(hits) if hits else None,
            "missed_correction": rank is None if row["outdated"] else None}


def effect(before, after):
    if before == after:
        return "unchanged"
    if before is None or (after is not None and after < before):
        return "improved"
    return "displaced"


def compare(project, result):
    rows, bodies = result
    cases = []
    for row, answers in zip(rows, bodies):
        if not row["pin"] or row["pin"] == row["outdated"]:
            raise run.Broken("need a distinct current target for %s" % row["id"])
        expanded, log = answers["aliases"]
        direct_log = answers["words"][1]
        if direct_log != log[:1]:
            raise run.Broken("inconsistent baseline")
        # A full direct page can leave the alias untested.
        if (expanded.get("more_expansions") or
                [s["via"] for s in expanded["searches"][1:]] != [{TERM: WORDING}]):
            raise run.Broken("expected exactly the selected alias for %s" % row["id"])
        direct = score(row, "words", answers["words"])
        other = score(row, "aliases", answers["aliases"])
        cases.append({"project": project, "id": row["id"], "query": row["query"],
                      "target": row["pin"], "replaced": row["outdated"],
                      "direct": direct, "expanded": other,
                      "effect": effect(direct["rank"], other["rank"])})
    return cases


def propose(cases):
    """A project needs a gain and no displacement. Other projects stay direct."""
    gains = [c for c in cases if c["effect"] == "improved"]
    losses = [c for c in cases if c["effect"] == "displaced"]
    helped = {c["project"] for c in gains}
    harmed = {c["project"] for c in losses}

    def references(rows):
        return [c["project"] + "/" + c["id"] for c in rows]

    return {"cross_project_conflict": any(a != b for a in helped for b in harmed),
            "expand_only_in": sorted(helped - harmed), "otherwise": "direct",
            "improved": references(gains), "displaced": references(losses)}


def experiment(binary):
    glossary = rotation_pair(HERE / "glossary.json")
    cases = []
    for team in ("support", "keys"):
        result = run.run(binary, TEAMS, glossary, cases=TEAMS / team)
        cases.extend(compare(team, result))
    proposal = propose(cases)

    # Freeze the decision before seeing the third project.
    result = run.run(binary, HERE / "../../eval/paraphrase", glossary, HERE / "holdout", only="01")
    withheld = compare("paraphrase", result)
    for case in cases + withheld:
        case["proposed"] = ("expanded" if case["project"] in proposal["expand_only_in"]
                            else "direct")
    return {"alias": {TERM: WORDING}, "limit": recall.LIMIT, "cases": cases,
            "proposal": proposal, "withheld": withheld}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    binary = os.path.abspath(parser.parse_args().binary)
    try:
        with tempfile.TemporaryDirectory() as home, patch.dict(
                os.environ, {"HOME": home, "PATH": os.defpath}, clear=True):
            report = experiment(binary)
    except (OSError, ValueError, KeyError, RuntimeError, run.Broken, subprocess.CalledProcessError) as e:
        parser.error("comparison unavailable: %s" % e)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
