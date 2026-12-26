"""Measure literal, strict words and decision recall. Print aggregates only."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
import csv
import json
from pathlib import Path
import shutil
from statistics import mean
import subprocess
import sys
import tempfile
from time import perf_counter

from recall import HERE, Incomplete, Search, find, session

READER = ["--as", "agent:quill", "--for", "person:ira"]
METHODS = ("literal", "words", "finder")


def development():
    with (HERE / "cases.tsv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            project = None if row["project"] == "-" else row["project"]
            pin = None
            if row["line"] != "-":
                note = row.get("note") or (project + "/rules.md")
                pin = ("org", note, int(row["line"]))
            yield row["class"], row["query"], project, pin


@contextmanager
def corpus(binary, holdout=False):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if holdout:
            from paraphrase import run  # #393's independent pins and checksum checks

            (root / "exograph.toml").write_text(run.CONFIG, encoding="utf-8")
            shutil.copytree(run.HERE / "vaults", root / "vaults")
            cases = [(q["class"], q["query"], None, pin) for q, pin in run.cases()]
            flags = ["--as", "agent:scout", "--for", "person:lee"]
        else:
            shutil.copytree(HERE / "fixture", root, dirs_exist_ok=True)
            cases = list(development())
            flags = READER
        sync = subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"])
        report = json.loads(sync)
        expected = len(list((root / "vaults").rglob("*.md")))
        if not report["ok"] or report["vault"]["notes"] != expected:
            raise RuntimeError("incomplete fixture sync")
        yield root, flags, cases


def measure(server, question, project, method):
    if method == "#874":
        # The unmodified module exported from git, see README.
        import finder874
    elif method == "#911":
        # The unmodified #911 module exported from git, see README.
        import finder911

    start = perf_counter()
    if method == "#874":
        search = finder874.Search(server, project)
        hits = finder874.find(search, question)["candidates"]
        first = hits[0]["loc"] if hits else None
        locs = [hit["loc"] for hit in hits]
    elif method == "#911":
        search = finder911.Search(server, project)
        answer = finder911.find(search, question)
        if answer.get("incomplete"):
            raise Incomplete
        hits = answer["candidates"]
        first = hits[0]["loc"] if hits else None
        locs = [hit["loc"] for hit in hits]
    elif method == "finder":
        search = Search(server, project)
        answer = find(search, question)
        if answer.get("incomplete"):
            raise Incomplete
        first = answer["first"]["loc"] if answer["first"] else None
        locs = [hit["loc"] for hit in answer["candidates"]]
    else:
        search = Search(server, project)
        hits = search.hits(question, method)
        first = hits[0]["loc"] if hits else None
        locs = [hit["loc"] for hit in hits]
    elapsed = 1000 * (perf_counter() - start)
    return locs, search.size, search.calls, elapsed, first


def compare(binary, holdout, with_874=False, with_911=False):
    groups = defaultdict(list)
    extra = []
    if with_874:
        extra.append("#874")
    if with_911:
        extra.append("#911")
    methods = (*METHODS, *extra)
    with corpus(binary, holdout) as (root, flags, cases), session(binary, root, flags) as server:
        if holdout:
            from paraphrase import run
        for kind, question, project, pin in cases:
            for method in methods:
                locs, size, calls, ms, first = measure(server, question, project, method)
                if any(loc["vault"] != "org" for loc in locs) or (first and first["vault"] != "org"):
                    raise RuntimeError("unexpected private result")
                if holdout:
                    places = [run.location(loc) for loc in locs]
                    first_place = run.location(first) if first else None
                else:
                    places = [(loc["vault"], loc["note"], loc.get("lines", [None])[0])
                              for loc in locs]
                    first_place = ((first["vault"], first["note"], first.get("lines", [None])[0])
                                   if first else None)
                in_top5 = pin is not None and pin in places[:5]
                correct_first = pin is not None and first_place == pin
                wrong_first = first_place is not None and pin is not None and first_place != pin
                fp = bool(places) and pin is None
                abstain = first_place is None
                groups[kind, method].append((
                    correct_first, in_top5, wrong_first, fp, abstain, size, calls, ms))
    return groups


def report(groups):
    print("class\tmethod\tR@1\tR@5\twrong1\tFP\tabstain\tmean bytes\tcalls\tms")
    for (kind, method), rows in groups.items():
        one, five, wrong, fp, abstain, sizes, calls, ms = zip(*rows)
        recall = ["-", "-"] if kind == "unavailable" else [
            f"{sum(r)}/{len(rows)}" for r in (one, five)]
        print(kind, method, *recall, sum(wrong), sum(fp), sum(abstain),
              f"{mean(sizes):.0f}", f"{mean(calls):.1f}", f"{mean(ms):.2f}", sep="\t")

    ok = passes(groups)
    print("Recall gate", "PASS" if ok else "FAIL")
    if ("rename", "#874") in groups:
        ren_ok = rename_passes(groups)
        print("Rename gate", "PASS" if ren_ok else "FAIL")
        ok = ok and ren_ok
    safe_ok = safety_passes(groups)
    if ("exact", "#911") in groups:
        print("First-decision safety gate", "PASS" if safe_ok else "FAIL")
    else:
        print("First-decision safety gate (words baseline only)",
              "PASS" if safe_ok else "FAIL")
    return ok and safe_ok


def rename_passes(groups):
    """A gain in another class cannot mask a lost rename or a new wrong first."""
    def count(kind, method, column):
        return sum(row[column] for row in groups[kind, method])

    for baseline in ("words", "#874"):
        for kind in ("exact", "acronym"):
            pairs = zip(groups[kind, baseline], groups[kind, "finder"], strict=True)
            if any(old[k] and not new[k] for old, new in pairs for k in (0, 1)):
                return False
        for kind, method in groups:
            if method == "finder" and any(
                    count(kind, method, k) > count(kind, baseline, k) for k in (2, 3)):
                return False
    found = count("rename", "finder", 1)
    return found >= count("rename", "words", 1) and found > count("rename", "#874", 1)


def safety_passes(groups):
    """Require fewer wrong first results without hiding correct first answers."""
    def count(kind, method, column):
        return sum(row[column] for row in groups[kind, method])

    def total(method, column):
        return sum(row[column] for (_, name), rows in groups.items()
                   if name == method for row in rows)

    baselines = ["words"]
    if ("exact", "#911") in groups:
        baselines.append("#911")

    for baseline in baselines:
        for kind in ("exact", "acronym"):
            pairs = zip(groups[kind, baseline], groups[kind, "finder"], strict=True)
            if any(old[k] and not new[k] for old, new in pairs for k in (0, 1)):
                return False
        for kind, method in groups:
            if method != "finder":
                continue
            pairs = zip(groups[kind, baseline], groups[kind, "finder"], strict=True)
            # Per-question preservation: never hide a correct first, add a new wrong first,
            # or add an unavailable FP.
            if kind != "unavailable":
                if any((old[0] and not new[0]) or (not old[2] and new[2]) for old, new in pairs):
                    return False
            else:
                if any(not old[3] and new[3] for old, new in pairs):
                    return False
        rename_pairs = zip(groups["rename", baseline], groups["rename", "finder"], strict=True)
        if any(old[1] and not new[1] for old, new in rename_pairs):
            return False
        if total("finder", 2) >= total(baseline, 2):
            return False
    if ("unavailable", "finder") in groups and count("unavailable", "finder", 3) > 0:
        return False
    return True


def passes(groups):
    """A distractor win cannot compensate for unchanged vocabulary recall."""
    def count(method, column, changed=False):
        return sum(row[column] for (kind, name), rows in groups.items() if name == method
                   and (not changed or kind in ("synonym", "acronym", "rename")) for row in rows)

    kept = all(not old[k] or new[k] for old, new in zip(
        groups["exact", "words"], groups["exact", "finder"], strict=True) for k in (0, 1))
    improved = count("finder", 1, True) > count("words", 1, True)
    safe = all(count("finder", k) <= count("words", k) for k in (2, 3))
    return kept and improved and safe


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--holdout", action="store_true", help="only after freezing the finder")
    parser.add_argument("--with-874", action="store_true", help="compare with finder874 on PYTHONPATH")
    parser.add_argument("--with-911", action="store_true", help="compare with finder911 on PYTHONPATH")
    parser.add_argument("--enforce-gates", action="store_true",
                        help="exit non-zero if any reported gate fails")
    args = parser.parse_args()
    all_ok = report(compare(args.binary, args.holdout, args.with_874, args.with_911))
    if args.enforce_gates and not all_ok:
        sys.exit(1)
