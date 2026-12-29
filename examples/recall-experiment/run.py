#!/usr/bin/env python3
"""Compare searching for the words asked with searching a glossary's words too.

    python3 examples/recall-experiment/run.py --binary <exograph> [--set DIR]
        [--caller DIR] [--glossary FILE] [--repeat N] [--each] [--against <exograph>]

Each question of the set (questions.tsv) is asked three ways: `words`, the server's
default search with its partial matches; `literal`, the query as one string; `aliases`,
recall.py with the glossary. The first five hits are held against the location pinned in
expected.tsv. No model and no network. Exits 1 if a guarantee in README.md is broken; a
question that finds nothing, or the wrong line, is a result and not a failure.
"""
import argparse
import csv
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

import recall

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "eval"))
import mcp  # noqa: E402

WAYS = ["words", "literal", "aliases"]
VAULT = r"org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*"
NOWHERE = "unavailable"   # the class of questions no note the caller may read answers


class Broken(Exception):
    """The client or the server did what README.md says it does not."""


def table(folder, name):
    with open(os.path.join(folder, name), encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    keyed = {row["id"]: row for row in rows}
    if not rows or len(keyed) != len(rows):
        raise ValueError("%s has no rows, or an id twice" % name)
    return keyed


def line_at(folder, readable, vault, note, number):
    if vault not in readable or {"", ".", ".."} & set(note.split("/")):
        raise ValueError("%s/%s is not a note that the caller may read" % (vault, note))
    with open(os.path.join(folder, "vaults", vault, note), encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not 1 <= number <= len(lines):
        raise ValueError("%s/%s has no line %d" % (vault, note, number))
    return lines[number - 1]


def refuse(error):
    raise error


def questions(folder, readable, cases=None):
    """[{id, class, query, pin, outdated}]: (vault, note, line) of the line that answers
    and of the line it replaced, or None. Not every set pins outdated lines. No note is
    opened outside the `readable` vaults."""
    for here, folders, files in os.walk(os.path.join(folder, "vaults"), onerror=refuse):
        # A copy of what a link points to could be in a vault where the original is not.
        if any(os.path.islink(os.path.join(here, name)) for name in folders + files):
            raise ValueError("a symbolic link in %s" % here)
    cases = cases or folder
    asked, expected = table(cases, "questions.tsv"), table(cases, "expected.tsv")
    if asked.keys() != expected.keys():
        raise ValueError("questions.tsv and expected.tsv have different ids")
    out = []
    for ident, row in asked.items():
        want = expected[ident]
        pin = None
        if want["vault"] != "-":
            pin = (want["vault"], want["note"], int(want["line"]))
            if not want["evidence"] or want["evidence"] not in line_at(folder, readable, *pin):
                raise ValueError("%s: line %d of %s does not say so" % (ident, pin[2], pin[1]))
        if (pin is None) != (row["class"] == NOWHERE):
            raise ValueError("%s: a pin, or the class %s, not both" % (ident, NOWHERE))
        outdated = None
        if (want.get("outdated") or "-") != "-":
            place = re.fullmatch("(%s)/(.+):([0-9]+)" % VAULT, want["outdated"])
            if not place:
                raise ValueError("%s: %r is not vault/note:line" % (ident, want["outdated"]))
            vault, note, number = place.groups()
            outdated = vault, note, int(number)
            line_at(folder, readable, *outdated)
        out.append(dict(row, pin=pin, outdated=outdated))
    return out


class Session:
    """A server for one caller, and what its calls cost.

    `caller` names the vaults the caller may read. That is written down with the set and
    not asked of the server, and every answer must have looked in exactly those.
    """

    def __init__(self, binary, root, caller, check_shapes):
        flags = ["--as", caller["as"]] + [x for who in caller["for"] for x in ("--for", who)]
        self.readable = caller["readable"]
        self.server = mcp.Server(binary, root, flags, check_shapes)
        self.server.handshake("recall-experiment", "0")
        self.log = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()

    def search(self, args):
        ok, body, _ = self.server.call("search", args)
        self.log.append((dict(args), body))
        if ok:
            self.check(args, body)
        return ok, body

    def check(self, args, body):
        if body["vaults"] != self.readable or not (
                {h["loc"]["vault"] for h in body["hits"]} <= set(self.readable)):
            raise Broken("%r: looked in %s, and the caller may read %s"
                         % (args["query"], body["vaults"], self.readable))
        if len(body["hits"]) > args["limit"]:
            raise Broken("%r: %d hits" % (args["query"], len(body["hits"])))


def size(body):
    return len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())


def ask(session, way, query, glossary):
    """One question one way: the hits, the calls, the bytes and the seconds it took."""
    args = {"query": query, "scope": ["notes"], "limit": recall.LIMIT}
    session.log = []
    start = time.perf_counter()
    if way == "aliases":
        ok, body = recall.recall(session.search, args, glossary)
    else:
        ok, body = session.search(dict(args, mode="literal") if way == "literal" else args)
    took = time.perf_counter() - start
    if not ok:
        raise Broken("%s %r: %s" % (way, query, body))
    session.check(args, body)
    return {"body": body, "log": session.log, "calls": len(session.log), "seconds": took,
            "served": sum(size(b) for _, b in session.log), "bytes": size(body)}


def locations(body):
    return [(v, n, lines[0] if lines else None) for v, n, lines in map(recall.place, body["hits"])]


def judge(question, body):
    """(outcome, rank of the pinned line among the hits or None)"""
    pin = question["pin"]
    places = locations(body)
    if not places:
        return "abstained", None
    if pin is None:
        return "false answer", None
    rank = places.index(pin) + 1 if pin in places else None
    if places[0] == question["outdated"]:
        return "outdated first", rank
    return "right" if rank == 1 else "wrong first", rank


def verdict(one):
    return one["outcome"] + (" #%d" % one["rank"] if (one["rank"] or 1) > 1 else "")


def check_guarantees(session, query, words, aliases, glossary):
    """What must hold for every question, whatever the scores are."""
    args = {"query": query, "scope": ["notes"], "limit": recall.LIMIT}
    session.log = []
    off = recall.recall(session.search, args)
    if session.log != [(args, words)] or off != (True, words):
        raise Broken("%r: without a glossary the search is not the plain one" % query)
    if words.get("match") != "partial":
        kept = [h for h in aliases["hits"] if "via" not in h]
        if kept != words["hits"] or aliases["hits"][:len(kept)] != kept:
            raise Broken("%r: a full match of the words asked was moved or lost" % query)
    if not recall.expansions(query, glossary)[0] and aliases["hits"] != words["hits"]:
        raise Broken("%r: no term of the glossary, and another answer" % query)


def evaluate(binary, root, asked, glossary, caller, timed=0):
    """[{question fields, way: {outcome, rank, calls, bytes, served, ms}}], and for every
    question and way the answer and the searches it was made of.

    The answers are held against the contract's shapes, except when they are timed.
    """
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)
    rows, bodies = [], []
    with Session(binary, root, caller, check_shapes=not timed) as session:
        for question in asked:
            got = {}
            for _ in range(timed or 1):
                for way in WAYS:   # in turn, so that a busy moment slows all three
                    one = ask(session, way, question["query"], glossary)
                    kept = got.setdefault(way, dict(one, ms=[]))
                    if (kept["body"], kept["log"]) != (one["body"], one["log"]):
                        raise Broken("%r: two answers to one question" % question["query"])
                    kept["ms"].append(one["seconds"] * 1000)
            check_guarantees(session, question["query"], got["words"]["body"],
                             got["aliases"]["body"], glossary)
            row = dict(question)
            for way, one in got.items():
                outcome, rank = judge(question, one["body"])
                row[way] = {"outcome": outcome, "rank": rank, "calls": one["calls"],
                            "bytes": one["bytes"], "served": one["served"],
                            "ms": statistics.median(one["ms"])}
            rows.append(row)
            bodies.append({way: (one["body"], one["log"]) for way, one in got.items()})
        if session.server.violations:
            raise Broken("not the contract's shapes: %s" % session.server.violations[:3])
    return rows, bodies


def report(rows, each):
    if each:
        print("id\tquery\t" + "\t".join(WAYS))
        for row in rows:
            print(row["id"], row["query"], *(verdict(row[w]) for w in WAYS), sep="\t")
        print()
    print("class\tway\tfirst\ttop five\toutdated first\twrong first\tfalse answer\tabstained"
          "\tcalls\tbytes\tserved\tms")
    classes = list(dict.fromkeys(row["class"] for row in rows))
    for kind in classes + ["all"]:
        some = [row for row in rows if kind in ("all", row["class"])]
        pinned = [row for row in some if row["pin"]]
        replaced = sum(1 for row in some if row["outdated"])
        for way in WAYS:
            got = [row[way] for row in some]
            ranks = [row[way]["rank"] for row in pinned if row[way]["rank"]]
            outcomes = [g["outcome"] for g in got]
            of = "/%d" % len(pinned)
            print(kind, way, "%d%s" % (ranks.count(1), of) if pinned else "-",
                  "%d%s" % (len(ranks), of) if pinned else "-",
                  "%d/%d" % (outcomes.count("outdated first"), replaced) if replaced else "-",
                  *(outcomes.count(o) for o in ("wrong first", "false answer", "abstained")),
                  *("%.0f" % statistics.mean(g[k] for g in got) if k != "calls"
                    else "%.1f" % statistics.mean(g[k] for g in got)
                    for k in ("calls", "bytes", "served")),
                  "%.2f" % statistics.median(g["ms"] for g in got), sep="\t")


def run(binary, folder, glossary, caller_folder=None, repeat=1, *, cases=None, only=None):
    """(rows, bodies) of a set, after the checks on copies of its root. `caller_folder` has
    the exograph.toml and the caller.json; the set's own folder unless given. For callers
    sharing one root, `cases` supplies caller.json and both tables together. `only`
    selects one question by id after checking the pins."""
    def measure(root, asked, caller, first):
        return evaluate(binary, root, asked, glossary, caller, timed=repeat if first else 0)

    return checked_copies(folder, measure, caller_folder, cases, only)


def checked_copies(folder, measure, caller_folder=None, cases=None, only=None):
    """Check pins, then compare complete search logs on fresh, rebuilt and reduced roots."""
    caller_folder = caller_folder or folder
    with open(os.path.join(cases or caller_folder, "caller.json"), encoding="utf-8") as f:
        caller = json.load(f)
    if not all(re.fullmatch(VAULT, v) for v in caller["readable"] + caller["hidden"]) or (
            set(caller["readable"]) & set(caller["hidden"])):
        raise ValueError("caller.json: readable and hidden are vault ids, and none is both")
    hidden = [os.path.join("vaults", *vault.split("/")) for vault in caller["hidden"]]
    if not hidden or not all(os.path.isdir(os.path.join(folder, v)) for v in hidden):
        raise ValueError("the set needs a vault that the caller may not read")
    asked = questions(folder, caller["readable"], cases)
    if only is not None:
        asked = [q for q in asked if q["id"] == only]
        if not asked:
            raise ValueError("missing question %s" % only)
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "root")
        os.mkdir(root)
        shutil.copytree(os.path.join(folder, "vaults"), os.path.join(root, "vaults"))
        shutil.copy(os.path.join(caller_folder, "exograph.toml"), root)
        rows, bodies = measure(root, asked, caller, True)
        shutil.rmtree(os.path.join(root, "index"))
        if measure(root, asked, caller, False)[1] != bodies:
            raise Broken("other answers after the index was rebuilt")
        for vault in hidden:
            shutil.rmtree(os.path.join(root, vault))
        if measure(root, asked, caller, False)[1] != bodies:
            raise Broken("a vault the caller may not read changed an answer")
    return rows, bodies


def count(text):
    if int(text) < 1:
        raise ValueError(text)
    return int(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(HERE, "../../target/release/exograph"))
    parser.add_argument("--set", default=os.path.join(HERE, "practice"),
                        help="a folder of questions.tsv, expected.tsv and vaults/")
    parser.add_argument("--caller", help="a folder of exograph.toml and caller.json, if not --set")
    parser.add_argument("--glossary", default=os.path.join(HERE, "glossary.json"))
    parser.add_argument("--repeat", type=count, default=20, help="askings the median time is of")
    parser.add_argument("--each", action="store_true", help="print every question too")
    parser.add_argument("--against", metavar="EXOGRAPH",
                        help="another build, which must give the same answers in full")
    given = parser.parse_args()
    glossary = recall.load_glossary(given.glossary)
    try:
        rows, bodies = run(os.path.abspath(given.binary), given.set, glossary, given.caller,
                           given.repeat)
        if given.against and run(os.path.abspath(given.against), given.set, glossary,
                                 given.caller)[1] != bodies:
            raise Broken("the two builds give different answers")
    except Broken as e:
        print("FAIL: %s" % e)
        return 1
    report(rows, given.each)
    return 0


if __name__ == "__main__":
    sys.exit(main())
