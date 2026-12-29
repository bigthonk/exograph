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
import tempfile
from time import perf_counter

from recall import HERE, Incomplete, Search, find, session

READER = ["--as", "agent:quill", "--for", "person:ira"]
METHODS = ("literal", "words", "finder")


def development():
    with (HERE / "cases.tsv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            project = row["project"]
            pin = None
            if row["line"] != "-":
                pin = ("org", project + "/rules.md", int(row["line"]))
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

    start = perf_counter()
    search = (finder874.Search if method == "#874" else Search)(server, project)
    if method == "finder":
        answer = find(search, question)
        if answer.get("incomplete"):
            raise Incomplete
        hits = answer["candidates"]
    elif method == "#874":
        hits = finder874.find(search, question)["candidates"]
    else:
        hits = search.hits(question, method)
    elapsed = 1000 * (perf_counter() - start)
    return [hit["loc"] for hit in hits], search.size, search.calls, elapsed


def compare(binary, holdout, with_874=False):
    groups = defaultdict(list)
    methods = (*METHODS, "#874") if with_874 else METHODS
    with corpus(binary, holdout) as (root, flags, cases), session(binary, root, flags) as server:
        if holdout:
            from paraphrase import run
        for kind, question, project, pin in cases:
            for method in methods:
                locs, size, calls, ms = measure(server, question, project, method)
                if any(loc["vault"] != "org" for loc in locs):
                    raise RuntimeError("unexpected private result")
                if holdout:
                    places = [run.location(loc) for loc in locs]
                else:
                    places = [(loc["vault"], loc["note"], loc.get("lines", [None])[0])
                              for loc in locs]
                rank = places.index(pin) + 1 if pin in places else None
                groups[kind, method].append((
                    rank == 1, rank is not None and rank <= 5,
                    bool(places) and pin is not None and rank != 1,
                    bool(places) and pin is None, not places, size, calls, ms))
    return groups


def report(groups):
    print("class\tmethod\tR@1\tR@5\twrong1\tFP\tabstain\tmean bytes\tcalls\tms")
    for (kind, method), rows in groups.items():
        one, five, wrong, fp, abstain, sizes, calls, ms = zip(*rows)
        recall = ["-", "-"] if kind == "unavailable" else [
            f"{sum(r)}/{len(rows)}" for r in (one, five)]
        print(kind, method, *recall, sum(wrong), sum(fp), sum(abstain),
              f"{mean(sizes):.0f}", f"{mean(calls):.1f}", f"{mean(ms):.2f}", sep="\t")

    print("Recall gate", "PASS" if passes(groups) else "FAIL")
    if ("rename", "#874") in groups:
        print("Rename gate", "PASS" if rename_passes(groups) else "FAIL")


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
    args = parser.parse_args()
    report(compare(args.binary, args.holdout, args.with_874))
