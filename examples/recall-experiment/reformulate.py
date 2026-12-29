#!/usr/bin/env python3
"""Compare direct search, a frozen second query and the support-only rotation glossary."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

import recall
import run
import scopes

HERE = Path(run.HERE)
MUSEUM = HERE / "museum"
UPDATE = ("org", "records/update.md", 9)


def load_alternates(path):
    def unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("duplicate alternate id")
        return values

    values = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(values, dict) or not all(recall.valid_alternate(v) for v in values.values()):
        raise ValueError("expected a JSON object from project/id to nonblank query text "
                         "of at most %d bytes" % recall.MAX_QUERY)
    return values


def score(question, correction, body, log, direct):
    hits = run.locations(body)
    original = run.locations(direct)
    raw = [recall.place(h) for _, response in log for h in response["hits"]]
    rank = run.judge(question, body)[1]
    return {"rank": rank, "effect": scopes.effect(run.judge(question, direct)[1], rank),
            "correction_found": correction in hits if correction else None,
            "hits": hits, "displaced": [loc for i, loc in enumerate(original)
                                       if loc not in hits or hits.index(loc) > i],
            "calls": len(log), "duplicates": len(raw) - len(set(raw)),
            "extra_served_bytes": sum(run.size(b) for _, b in log[1:]),
            "extra_answer_bytes": run.size(body) - run.size(direct)}


def compare(session, question, alternate, glossary, filters, correction):
    args = dict(filters, query=question["query"], scope=["notes"], limit=recall.LIMIT)
    results, traces = {}, {}
    for way, options in (("direct", {}), ("two_query", {"alternate": alternate}),
                         ("project_glossary", {"glossary": glossary})):
        session.log = []
        ok, body = recall.recall(session.search, args, **options)
        if not ok:
            raise run.Broken("search failed for %s" % way)
        session.check(args, body)
        scopes.check_searches(session.log, filters)
        traces[way] = body, session.log
        direct = traces["direct"][0]
        if session.log[:1] != [(args, direct)]:
            raise run.Broken("inconsistent direct search")
        if way == "two_query" and [a for a, _ in session.log] != [args, dict(args, query=alternate)]:
            raise run.Broken("expected exactly the frozen second query")
        if way == "project_glossary" and glossary and len(session.log) != 2:
            raise run.Broken("support did not exercise the selected alias")
        results[way] = score(question, correction, body, session.log, direct)
    return results, traces


def checked_cases(binary, alternates, *, detailed=False):
    """Pair each retrieval score with the final pages that passed all copy checks."""
    pair = scopes.rotation_pair(HERE / "glossary.json")
    used = set()
    cases = []

    def project(name, folder, *, stage=None, filters=None, **selection):
        # Freeze the proposal of scopes.py before looking at any of these answers.
        glossary = pair if name == "support" else None
        if detailed:
            filters = dict(filters or {}, verbosity="detailed")

        def measure(root, questions, caller, first):
            if stage == "withheld" and first:
                # Only on the checked temporary copy, before its first index.
                (Path(root) / "vaults" / UPDATE[0] / UPDATE[1]).unlink()
            sync = json.loads(subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"]))
            if not sync["ok"] or sync["vault"]["defects"] or any(sync["vault"]["skipped"].values()):
                raise run.Broken("incomplete fixture sync")
            rows, traces = [], []
            with run.Session(binary, root, caller, check_shapes=True) as session:
                for q in questions:
                    key = name + "/" + q["id"]
                    if not q["pin"] or q["pin"] == q["outdated"]:
                        raise run.Broken("need a distinct target for " + key)
                    if key not in alternates:
                        raise ValueError("missing alternate for " + key)
                    used.add(key)
                    correction = q["pin"] if q["outdated"] else None
                    if stage == "corrected":
                        correction = UPDATE
                        if "now goes to Val" not in run.line_at(root, caller["readable"], *UPDATE):
                            raise run.Broken("missing museum correction")
                    result, trace = compare(session, q, alternates[key], glossary,
                                            filters or {}, correction)
                    rows.append(dict(result, id=key, stage=stage, query=q["query"],
                                     alternate=alternates[key], filters=filters or {},
                                     target=q["pin"], correction=correction))
                    traces.append(trace)
                if session.server.violations:
                    raise run.Broken("invalid search response")
            return rows, traces

        rows, traces = run.checked_copies(folder, measure, **selection)
        for row, trace in zip(rows, traces):
            cases.append((row, {way: body["hits"] for way, (body, _) in trace.items()}))

    for team in ("support", "keys"):
        project(team, scopes.TEAMS, cases=scopes.TEAMS / team)
    project("paraphrase", HERE / "../../eval/paraphrase", caller_folder=HERE / "holdout", only="01")

    for stage, end in (("before", "2026-01-31"), ("corrected", "2026-02-28"),
                       ("withheld", "2026-02-28")):
        project("museum", MUSEUM, stage=stage,
                filters=dict(path="records/**", since="2026-01-01", until=end, as_of=end))
    if used != alternates.keys():
        raise ValueError("unknown alternate id")
    return cases


def experiment(binary, alternates):
    cases = [row for row, _ in checked_cases(binary, alternates)]
    return {"limit": recall.LIMIT, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--alternates", type=Path, default=HERE / "alternates.json")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as home, patch.dict(
                os.environ, {"HOME": home, "PATH": os.defpath}, clear=True):
            report = experiment(os.path.abspath(args.binary), load_alternates(args.alternates))
    except (OSError, ValueError, KeyError, RuntimeError, run.Broken, subprocess.CalledProcessError) as e:
        parser.error("comparison unavailable: %s" % e)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
