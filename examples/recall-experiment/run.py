#!/usr/bin/env python3
"""Compare searching for the words asked with searching a glossary's words too.

    python3 examples/recall-experiment/run.py --binary <exograph> [--set DIR]
        [--glossary FILE] [--repeat N] [--each]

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

CALLER = ["--as", "agent:reader", "--for", "person:alex"]
WAYS = ["words", "literal", "aliases"]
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


def questions(folder):
    """[{id, class, query, pin}]: the pin is (vault, note, line), or None."""
    asked, expected = table(folder, "questions.tsv"), table(folder, "expected.tsv")
    if asked.keys() != expected.keys():
        raise ValueError("questions.tsv and expected.tsv have different ids")
    out = []
    for ident, row in asked.items():
        want = expected[ident]
        pin = None
        if want["vault"] != "-":
            pin = (want["vault"], want["note"], int(want["line"]))
            with open(os.path.join(folder, "vaults", pin[0], pin[1]), encoding="utf-8") as f:
                line = f.read().splitlines()[pin[2] - 1]
            if not want["evidence"] or want["evidence"] not in line:
                raise ValueError("%s: line %d of %s does not say so" % (ident, pin[2], pin[1]))
        if (pin is None) != (row["class"] == NOWHERE):
            raise ValueError("%s: a pin, or the class %s, not both" % (ident, NOWHERE))
        out.append(dict(row, pin=pin))
    return out


class Session:
    """A server for one caller, and what its calls cost."""

    def __init__(self, binary, root, caller, check_shapes):
        self.server = mcp.Server(binary, root, caller, check_shapes)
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
        return ok, body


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
    return {"body": body, "calls": len(session.log), "seconds": took,
            "served": sum(size(b) for _, b in session.log), "bytes": size(body)}


def judge(pin, body):
    """(outcome, rank of the pinned line among the hits or None)"""
    places = [(v, n, lines[0] if lines else None) for v, n, lines in map(recall.place, body["hits"])]
    if not places:
        return "abstained", None
    if pin is None:
        return "false answer", None
    rank = places.index(pin) + 1 if pin in places else None
    return "right" if rank == 1 else "wrong first", rank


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
    seen = {h["loc"]["vault"] for h in aliases["hits"]}
    if aliases["vaults"] != words["vaults"] or not seen <= set(words["vaults"]):
        raise Broken("%r: a hit from outside the caller's vaults" % query)


def evaluate(binary, root, asked, glossary, caller, timed=0):
    """[{question fields, way: {outcome, rank, calls, bytes, served, ms}}], every body.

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
                    if kept["body"] != one["body"]:
                        raise Broken("%r: two answers to one question" % question["query"])
                    kept["ms"].append(one["seconds"] * 1000)
            check_guarantees(session, question["query"], got["words"]["body"],
                             got["aliases"]["body"], glossary)
            row = dict(question)
            for way, one in got.items():
                outcome, rank = judge(question["pin"], one["body"])
                row[way] = {"outcome": outcome, "rank": rank, "calls": one["calls"],
                            "bytes": one["bytes"], "served": one["served"],
                            "ms": statistics.median(one["ms"])}
            rows.append(row)
            bodies.append({way: one["body"] for way, one in got.items()})
        if session.server.violations:
            raise Broken("not the contract's shapes: %s" % session.server.violations[:3])
    return rows, bodies


def unreadable(root, vaults):
    """The vaults on disk that the caller may not read."""
    out = []
    for kind in ("team", "person", "agent"):
        folder = os.path.join(root, "vaults", kind)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if "%s/%s" % (kind, name) not in vaults:
                out.append(os.path.join(folder, name))
    return out


def report(rows, each):
    if each:
        print("id\tquery\t" + "\t".join(WAYS))
        for row in rows:
            print(row["id"], row["query"],
                  *("%s%s" % (row[w]["outcome"], " (#%d)" % row[w]["rank"]
                              if (row[w]["rank"] or 1) > 1 else "") for w in WAYS), sep="\t")
        print()
    print("class\tway\tfirst\ttop five\twrong first\tfalse answer\tabstained\tcalls\tbytes"
          "\tserved\tms")
    classes = list(dict.fromkeys(row["class"] for row in rows))
    for kind in classes + ["all"]:
        some = [row for row in rows if kind in ("all", row["class"])]
        pinned = [row for row in some if row["pin"]]
        for way in WAYS:
            got = [row[way] for row in some]
            ranks = [row[way]["rank"] for row in pinned if row[way]["rank"]]
            outcomes = [g["outcome"] for g in got]
            of = "/%d" % len(pinned)
            print(kind, way, "%d%s" % (ranks.count(1), of) if pinned else "-",
                  "%d%s" % (len(ranks), of) if pinned else "-",
                  *(outcomes.count(o) for o in ("wrong first", "false answer", "abstained")),
                  *("%.0f" % statistics.mean(g[k] for g in got) if k != "calls"
                    else "%.1f" % statistics.mean(g[k] for g in got)
                    for k in ("calls", "bytes", "served")),
                  "%.2f" % statistics.median(g["ms"] for g in got), sep="\t")


def run(binary, folder, glossary, caller=CALLER, config=None, repeat=1):
    """The rows of a set, after the checks on copies of its root."""
    asked = questions(folder)
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "root")
        os.mkdir(root)
        shutil.copytree(os.path.join(folder, "vaults"), os.path.join(root, "vaults"))
        shutil.copy(config or os.path.join(folder, "exograph.toml"),
                    os.path.join(root, "exograph.toml"))
        rows, bodies = evaluate(binary, root, asked, glossary, caller, timed=repeat)
        shutil.rmtree(os.path.join(root, "index"))
        if evaluate(binary, root, asked, glossary, caller)[1] != bodies:
            raise Broken("other answers after the index was rebuilt")
        hidden = unreadable(root, bodies[0]["words"]["vaults"])
        if not hidden:
            raise Broken("the set has no vault that the caller may not read")
        for vault in hidden:
            shutil.rmtree(vault)
        if evaluate(binary, root, asked, glossary, caller)[1] != bodies:
            raise Broken("a vault the caller may not read changed an answer")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(HERE, "../../target/release/exograph"))
    parser.add_argument("--set", default=os.path.join(HERE, "practice"),
                        help="a folder of questions.tsv, expected.tsv and vaults/")
    parser.add_argument("--glossary", default=os.path.join(HERE, "glossary.json"))
    parser.add_argument("--repeat", type=int, default=20, help="askings the median time is of")
    parser.add_argument("--each", action="store_true", help="print every question too")
    given = parser.parse_args()
    try:
        rows = run(os.path.abspath(given.binary), given.set, recall.load_glossary(given.glossary),
                   repeat=given.repeat)
    except Broken as e:
        print("FAIL: %s" % e)
        return 1
    report(rows, given.each)
    return 0


if __name__ == "__main__":
    sys.exit(main())
