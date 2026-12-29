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

from recall import HERE, Incomplete, Search, decide, find, mcp, session

READER = ["--as", "agent:quill", "--for", "person:ira"]
# `finder` is `find`, one scan, as before. `decide` is the same scan and the first answer.
METHODS = ("literal", "words", "finder", "decide")
SECOND = HERE / "development"  # The second public set, on which `decide` was developed.


def read_cases(path):
    """Class, question, directory and pinned place of each row. The column `note` is
    optional. Every pin is a line of the vault `org`, the only vault that is scored."""
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if "vault" in row:
                raise RuntimeError("a set pins lines of the vault `org` and has no column `vault`")
            project = None if row["project"] == "-" else row["project"]
            pin = None
            if row["line"] != "-":
                note = row.get("note") or project + "/rules.md"
                pin = ("org", note, int(row["line"]))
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
    laid out as `development/` (`cases.tsv`, `exograph.toml`, `vaults/`) or as this
    directory (`cases.tsv`, `fixture/exograph.toml`, `fixture/vaults/`)."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if holdout:
            from paraphrase import run  # #393's independent pins and checksum checks

            (root / "exograph.toml").write_text(run.CONFIG, encoding="utf-8")
            shutil.copytree(run.HERE / "vaults", root / "vaults")
            cases = [(q["class"], q["query"], None, pin) for q, pin in run.cases()]
            flags = ["--as", "agent:scout", "--for", "person:lee"]
        elif where:
            notes = where / "fixture" if (where / "fixture").is_dir() else where
            shutil.copy2(notes / "exograph.toml", root / "exograph.toml")
            shutil.copytree(notes / "vaults", root / "vaults")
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


def public(answer):
    """Stop the run if any place in an answer lies outside `org`, the one vault that the
    reader of a set shares with everyone. This looks at all of it, scored or not."""
    if any(loc["vault"] != "org" for loc in mcp.note_locs(answer)):
        raise RuntimeError("unexpected private result")
    return answer


def measure(server, question, project, method):
    """Locations in order, bytes, calls, milliseconds, and what the method puts first.

    The last member tells an unfinished reading and a doubted first answer apart from
    a plain one. Only `decide` names a first answer of its own and can doubt it. An
    unfinished reading leaves nothing to score: `decide` gives no location then, and the
    other methods raise `Incomplete`. The exception carries what the question cost so far
    in `cost`, as bytes, calls and milliseconds.
    """
    if method == "#874":
        # The unmodified module exported from git, see README.
        import finder874

    start = perf_counter()
    search = (finder874.Search if method == "#874" else Search)(server, project)
    state = {"incomplete": False, "doubtful": False}
    try:
        if method == "decide":
            answer = public(decide(search, question))
            first = answer["first"]
            state["incomplete"] = answer["outcome"] == "incomplete"
            state["doubtful"] = bool(first) and answer["first_choice"]["doubtful"]
            # The candidates of an unfinished reading are unchecked and are not scored.
            hits = [] if state["incomplete"] else answer["candidates"]
        else:
            if method == "finder":
                answer = public(find(search, question))
                if answer.get("incomplete"):
                    # No score, but keep independent matches for the preservation gate.
                    unfinished = Incomplete()
                    unfinished.returned = [hit["loc"] for hit in answer["candidates"]]
                    raise unfinished
                hits = answer["candidates"]
            elif method == "#874":
                hits = public(finder874.find(search, question))["candidates"]
            else:
                hits = public(search.hits(question, method))
            first = hits[0] if hits else None
    except Incomplete as unfinished:
        unfinished.cost = search.size, search.calls, 1000 * (perf_counter() - start)
        raise
    elapsed = 1000 * (perf_counter() - start)
    return ([hit["loc"] for hit in hits], search.size, search.calls, elapsed,
            first and first["loc"], state)


def methods_of(holdout=False, with_874=False):
    """The methods that a set is scored with. #393's holdout is used up: `decide` was not
    developed on it, is not run on it, and no gate of `decide` is printed for it."""
    methods = tuple(name for name in METHODS if not (holdout and name == "decide"))
    return (*methods, "#874") if with_874 else methods


def compare(binary, holdout=False, with_874=False, where=None, reader=None):
    groups = defaultdict(list)
    methods = methods_of(holdout, with_874)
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
                returned = []
                try:
                    locs, size, calls, ms, first, state = measure(server, question, project, method)
                except Incomplete as unfinished:
                    # No list to score. It is counted as an unfinished reading with what
                    # it cost, so that one question cannot void a set scored once.
                    size, calls, ms = unfinished.cost
                    returned = [place(loc) for loc in getattr(unfinished, "returned", ())]
                    locs, first = [], None
                    state = {"incomplete": True, "doubtful": False}
                places = [place(loc) for loc in locs]
                first = place(first) if first else None
                right = pin is not None and first == pin
                wrong = pin is not None and first is not None and first != pin
                groups[kind, method].append((
                    right, pin is not None and pin in places[:5], wrong,
                    bool(places) and pin is None, first is None, size, calls, ms,
                    state["incomplete"], state["doubtful"] and right,
                    state["doubtful"] and wrong,
                    pin in returned[:1], pin in returned[:5]))
    return groups


def report(groups):
    """Print one row for each class and method, then the gates. True if all of them pass."""
    print("class\tmethod\tR@1\tR@5\twrong1\tFP\tabstain\tincomplete\tdoubted right\t"
          "doubted wrong\tmean bytes\tcalls\tms")
    for (kind, method), rows in groups.items():
        one, five, wrong, fp, abstain, sizes, calls, ms, unread, doubt_right, doubt_wrong, *_ = zip(*rows)
        recall = ["-", "-"] if kind == "unavailable" else [
            f"{sum(r)}/{len(rows)}" for r in (one, five)]
        doubts = [sum(doubt_right), sum(doubt_wrong)] if method == "decide" else ["-", "-"]
        print(kind, method, *recall, sum(wrong), sum(fp), sum(abstain), sum(unread), *doubts,
              f"{mean(sizes):.0f}", f"{mean(calls):.1f}", f"{mean(ms):.2f}", sep="\t")

    results = [("Recall gate", passes(groups))]
    if ("rename", "#874") in groups:
        results.append(("Rename gate", rename_passes(groups)))
    if any(method == "decide" for _, method in groups):
        results.append(("Nothing lost gate", nothing_lost(groups)))
        # Both classes must be there: a set without one of them shows nothing of it.
        plain = [groups.get((kind, "decide"), ()) for kind in ("exact", "acronym")]
        got = ", ".join(f"{kind} {sum(row[0] for row in rows)}/{len(rows)}"
                        for kind, rows in zip(("exact", "acronym"), plain))
        results.append((f"Exact and acronym gate ({got} right first)",
                        all(rows and all(row[0] for row in rows) for rows in plain)))
        before, after = still_wrong(groups)
        results.append((f"Fewer wrong gate ({after} wrong first or false positive, "
                        f"finder {before})", after < before))
    for name, ok in results:
        print(name, "PASS" if ok else "FAIL")
    return all(ok for _, ok in results)


def still_wrong(groups):
    """Wrong first answers and false positives of `finder` and of `decide`. A question
    that `decide` did not finish reading keeps what `finder` made of it, so an unfinished
    reading never counts as one wrong answer fewer."""
    before = after = 0
    for (kind, method), rows in groups.items():
        if method != "decide":
            continue
        for old, new in zip(groups[kind, "finder"], rows, strict=True):
            before += old[2] + old[3]
            after += old[2] + old[3] if new[8] else new[2] + new[3]
    return before, after


def nothing_lost(groups):
    """Question by question against `finder`: no right first answer is lost in any class,
    no line leaves the first five, and no wrong first answer or false positive is new.
    An unfinished reading of `decide` scores no line, so it loses what `finder` found."""
    for (kind, method), rows in groups.items():
        if method != "decide":
            continue
        for old, new in zip(groups[kind, "finder"], rows, strict=True):
            # The last two fields record pins returned beside a broken path. They
            # protect the original answer here without inflating either recall score.
            if any(kept and not new[k] for k, kept in enumerate(old[11:13])):
                return False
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
