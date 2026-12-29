"""Measure literal, strict words, the finder and its first answer. Print aggregates only."""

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
import tomllib

from recall import HERE, Incomplete, Search, decide, find, session

READER = ["--as", "agent:quill", "--for", "person:ira"]
# `finder` is `find`, one scan, as before. `decide` is the same scan and the first answer.
METHODS = ("literal", "words", "finder", "decide")
SECOND = HERE / "development"  # The second public set, on which `decide` was developed.


def read_cases(path):
    """Class, question, directory and pinned place of each row. `note` and `vault` are optional."""
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            project = None if row["project"] == "-" else row["project"]
            pin = None
            if row["line"] != "-":
                note = row.get("note") or project + "/rules.md"
                pin = (row.get("vault") or "org", note, int(row["line"]))
            yield row["class"], row["query"], project, pin


def development():
    return read_cases(HERE / "cases.tsv")


def reader_of(root):
    """The one agent of a set and its owner, as identity flags."""
    with (root / "exograph.toml").open("rb") as f:
        agents = tomllib.load(f).get("agents", {})
    if len(agents) != 1:
        raise RuntimeError("the set needs exactly one agent, or pass --as and --for")
    (name, agent), = agents.items()
    return ["--as", f"agent:{name}", "--for", agent["owner"]]


@contextmanager
def corpus(binary, holdout=False, where=None, reader=None):
    """A synced copy of one set: the first public one, #393's holdout, or a directory
    laid out as `development/` (`cases.tsv`, `exograph.toml`, `vaults/`)."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if holdout:
            from paraphrase import run  # #393's independent pins and checksum checks

            (root / "exograph.toml").write_text(run.CONFIG, encoding="utf-8")
            shutil.copytree(run.HERE / "vaults", root / "vaults")
            cases = [(q["class"], q["query"], None, pin) for q, pin in run.cases()]
            flags = ["--as", "agent:scout", "--for", "person:lee"]
        elif where:
            shutil.copy2(where / "exograph.toml", root / "exograph.toml")
            shutil.copytree(where / "vaults", root / "vaults")
            cases = list(read_cases(where / "cases.tsv"))
            flags = reader or reader_of(root)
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
    """Locations in order, bytes, calls, milliseconds, and what the method puts first.

    The last member tells an unfinished reading and a doubted first answer apart from
    a plain one. Only `decide` names a first answer of its own and can doubt it. For the
    other methods an unfinished reading raises `Incomplete`, as it leaves nothing to score.
    """
    if method == "#874":
        # The unmodified module exported from git, see README.
        import finder874

    start = perf_counter()
    search = (finder874.Search if method == "#874" else Search)(server, project)
    state = {"incomplete": False, "doubtful": False}
    if method == "decide":
        answer = decide(search, question)
        hits = answer["candidates"]
        first = answer["first"]
        state["incomplete"] = answer["outcome"] == "incomplete"
        state["doubtful"] = bool(first) and answer["first_choice"]["doubtful"]
    else:
        if method == "finder":
            answer = find(search, question)
            if answer.get("incomplete"):
                raise Incomplete
            hits = answer["candidates"]
        elif method == "#874":
            hits = finder874.find(search, question)["candidates"]
        else:
            hits = search.hits(question, method)
        first = hits[0] if hits else None
    elapsed = 1000 * (perf_counter() - start)
    return ([hit["loc"] for hit in hits], search.size, search.calls, elapsed,
            first and first["loc"], state)


def compare(binary, holdout=False, with_874=False, where=None, reader=None):
    groups = defaultdict(list)
    methods = (*METHODS, "#874") if with_874 else METHODS
    with (corpus(binary, holdout, where, reader) as (root, flags, cases),
          session(binary, root, flags) as server):
        if holdout:
            from paraphrase import run
            place = run.location
        else:
            def place(loc):
                return loc["vault"], loc["note"], loc.get("lines", [None])[0]
        for kind, question, project, pin in cases:
            for method in methods:
                try:
                    locs, size, calls, ms, first, state = measure(server, question, project, method)
                except Incomplete:
                    # No list to score. It is counted as an unfinished reading, with no
                    # bytes or calls, so that one question cannot void a set scored once.
                    locs, size, calls, ms, first = [], 0, 0, 0.0, None
                    state = {"incomplete": True, "doubtful": False}
                if any(loc["vault"] != "org" for loc in [*locs, *([first] if first else [])]):
                    raise RuntimeError("unexpected private result")
                places = [place(loc) for loc in locs]
                first = place(first) if first else None
                right = pin is not None and first == pin
                wrong = pin is not None and first is not None and first != pin
                groups[kind, method].append((
                    right, pin is not None and pin in places[:5], wrong,
                    bool(places) and pin is None, first is None, size, calls, ms,
                    state["incomplete"], state["doubtful"] and right,
                    state["doubtful"] and wrong))
    return groups


def report(groups):
    """Print one row for each class and method, then the gates. True if all of them pass."""
    print("class\tmethod\tR@1\tR@5\twrong1\tFP\tabstain\tincomplete\tdoubted right\t"
          "doubted wrong\tmean bytes\tcalls\tms")
    for (kind, method), rows in groups.items():
        one, five, wrong, fp, abstain, sizes, calls, ms, unread, doubt_right, doubt_wrong = zip(*rows)
        recall = ["-", "-"] if kind == "unavailable" else [
            f"{sum(r)}/{len(rows)}" for r in (one, five)]
        doubts = [sum(doubt_right), sum(doubt_wrong)] if method == "decide" else ["-", "-"]
        print(kind, method, *recall, sum(wrong), sum(fp), sum(abstain), sum(unread), *doubts,
              f"{mean(sizes):.0f}", f"{mean(calls):.1f}", f"{mean(ms):.2f}", sep="\t")

    results = [("Recall gate", passes(groups))]
    if ("rename", "#874") in groups:
        results.append(("Rename gate", rename_passes(groups)))
    results.append(("Nothing lost gate", nothing_lost(groups)))
    before, after = (sum(row[k] for (_, name), rows in groups.items() if name == method
                         for row in rows for k in (2, 3)) for method in ("finder", "decide"))
    results.append((f"Fewer wrong gate ({after} wrong first or false positive, finder {before})",
                    after < before))
    for name, ok in results:
        print(name, "PASS" if ok else "FAIL")
    return all(ok for _, ok in results)


def nothing_lost(groups):
    """Question by question against `finder`: no right first answer is lost in any class,
    no line leaves the first five, and no wrong first answer or false positive is new."""
    for (kind, method), rows in groups.items():
        if method != "decide":
            continue
        for old, new in zip(groups[kind, "finder"], rows, strict=True):
            if any(old[k] and not new[k] for k in (0, 1)) or any(
                    new[k] and not old[k] for k in (2, 3)):
                return False
    return True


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--holdout", action="store_true",
                       help="#393's holdout, on which the finder of #911 was scored")
    which.add_argument("--second", action="store_true",
                       help="the second public set, in development/")
    which.add_argument("--set", type=Path, metavar="DIRECTORY",
                       help="a set laid out as development/, scored once after a freeze")
    parser.add_argument("--as", dest="caller",
                        help="the reader of --set, when its config has more than one agent")
    parser.add_argument("--for", dest="principal", action="append", default=[])
    parser.add_argument("--with-874", action="store_true", help="compare with finder874 on PYTHONPATH")
    parser.add_argument("--enforce-gates", action="store_true",
                        help="exit with 1 if a printed gate fails")
    args = parser.parse_args(argv)
    where = SECOND if args.second else args.set
    reader = args.caller and ["--as", args.caller] + [
        x for who in args.principal for x in ("--for", who)]
    ok = report(compare(args.binary, args.holdout, args.with_874, where, reader))
    return 1 if args.enforce_gates and not ok else 0


if __name__ == "__main__":
    sys.exit(main())
