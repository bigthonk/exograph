"""Compare strict words, decision-recall and the vocabulary lookup on one set of questions.

The first two search a copy without the vocabulary notes: the project before anyone
recorded a term. Only a question and its directory reach a search.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from statistics import mean
import subprocess
import tempfile
from time import perf_counter

from vocabulary import HERE, Search, TERM, claim, find, lookup, session, size

READER = ["--as", "agent:deck", "--for", "person:noor"]
METHODS = ("words", "finder", "assisted")
CHANGED = ("synonym", "acronym", "rename")


def own_cases(name):
    with (HERE / name / "cases.tsv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pin = None if row["note"] == "-" else ("org", row["note"], int(row["line"]))
            yield row["id"], row["class"], row["project"], row["query"], pin


def declares(line):
    return line.startswith("- [") and TERM.fullmatch(claim({"text": [line], "line": {}}))


def leaks(folder, cases):
    """What a recorded term must not hold: case ids, answers and their line ids."""
    found = []
    for note in sorted(folder.glob("vaults/**/*.md")):
        text = "\n".join(filter(declares, note.read_text(encoding="utf-8").splitlines()))
        for ident, _, _, _, pin in cases:
            secrets = {"id": ident}
            if pin:
                line = (folder / "vaults" / pin[0] / pin[1]).read_text(
                    encoding="utf-8").splitlines()[pin[2] - 1].removeprefix("- ")
                secrets["answer"] = claim({"text": ["- " + line], "line": {}})
                secrets["line id"] = sha256(line.encode()).hexdigest()[:12]
            found += [f"{ident}: {what} in {note.relative_to(folder)}"
                      for what, secret in secrets.items()
                      if re.search(rf"(?<!\w){re.escape(secret)}(?!\w)", text, re.I)]
    return found


def forget(root):
    """Take out every term. Other lines keep their numbers, and a note of terms alone goes."""
    for note in list(root.glob("vaults/**/*.md")):
        old = note.read_text(encoding="utf-8").splitlines()
        new = ["" if declares(line) else line for line in old]
        if new == old:
            continue
        if any(line.startswith("- [") for line in new):
            note.write_text("\n".join(new) + "\n", encoding="utf-8")
        else:
            note.unlink()


@contextmanager
def roots(binary, name):
    """The root as recorded, the same without vocabulary notes, the reader and the cases."""
    with tempfile.TemporaryDirectory() as directory:
        full, bare = Path(directory, "full"), Path(directory, "bare")
        if name == "paraphrase":
            from paraphrase import run  # #393: its own pins and checksum checks

            shutil.copytree(run.HERE / "vaults", full / "vaults")
            (full / "exograph.toml").write_text(run.CONFIG, encoding="utf-8")
            cases = [("-", q["class"], None, q["query"], pin) for q, pin in run.cases()]
            reader = ["--as", "agent:scout", "--for", "person:lee"]
        else:
            shutil.copytree(HERE / name, full)
            cases, reader = list(own_cases(name)), READER
            if found := leaks(full, cases):
                raise RuntimeError("; ".join(found))
        shutil.copytree(full, bare)
        forget(bare)
        for root in (full, bare):
            report = json.loads(subprocess.check_output(
                [binary, "sync", "--root", root, "--no-fetch"]))
            if not report["ok"] or report["vault"]["notes"] != len(
                    list(root.glob("vaults/**/*.md"))):
                raise RuntimeError("incomplete fixture sync")
        yield full, bare, reader, cases


def vaults(value):
    """Every vault that any part of an answer names."""
    if isinstance(value, dict):
        own = {value["vault"]} if "vault" in value else set()
        return own.union(*map(vaults, value.values()))
    return set().union(*map(vaults, value)) if isinstance(value, list) else set()


def contents(value):
    """Without checksums: taking a term out of a note changes those of its other lines."""
    if isinstance(value, dict):
        return {key: contents(v) for key, v in value.items() if key != "checksum"}
    return [contents(v) for v in value] if isinstance(value, list) else value


def ask(server, method, question, project):
    start = perf_counter()
    search = Search(server, project)
    answer, printed = None, 0
    if method == "words":
        found = search.hits(question, "words")
    elif method == "finder":
        # Use vocabulary.find so the baseline skips same-note context just like the lookup.
        answer = find(search, question)
        found = answer["candidates"]
        # Format this context-free result the way recall.py prints its answer.
        printed = len(json.dumps(answer, indent=2, ensure_ascii=False).encode()) + 1
    else:
        answer = lookup(search, question)
        found = answer["candidates"] + answer["assisted"]
        printed = size(answer)
    row = {"locs": [hit["loc"] for hit in found], "answer": answer, "read": search.size,
           "calls": search.calls, "ms": 1000 * (perf_counter() - start),
           "printed": printed}
    if not vaults([found, answer]) <= {"org"}:
        raise RuntimeError("private result")
    return row


def judge(row, pin):
    places = [(loc["vault"], loc["note"], loc.get("lines", [None])[0]) for loc in row["locs"]]
    rank = places.index(pin) + 1 if pin in places else 99
    row.update(top=rank == 1, five=rank <= 5, wrong=bool(places and pin and rank != 1),
               false=bool(places and not pin), empty=not places)
    answer = row["answer"]
    if answer and "terms" in answer:
        # A hit in the first five that the question's own words did not bring.
        row["helped"] = row["five"] and rank > len(answer["candidates"])
        if not answer["terms"]:
            row["cause"] = "no recorded term"
        elif answer["withheld"]:
            row["cause"] = "rewrites withheld"
        elif any(term["status"] == "usable" for term in answer["terms"]):
            row["cause"] = "a term was used, the line was not found"
        else:
            row["cause"] = "every term was set aside"
    return row


def measure(binary, name):
    rows = []
    with roots(binary, name) as (full, bare, reader, cases), \
            session(binary, full, reader) as assisted, session(binary, bare, reader) as plain:
        for ident, kind, project, question, pin in cases:
            row = {"id": ident, "class": kind, "pin": pin}
            for method in METHODS:
                server = assisted if method == "assisted" else plain
                row[method] = judge(ask(server, method, question, project), pin)
            # The first candidates of the lookup are those of the finder, whole and in order.
            kept, found = (contents(row[m]["answer"]["candidates"]) for m in ("assisted", "finder"))
            if kept != found:
                raise RuntimeError(f"{ident}: the question's own candidates changed")
            rows.append(row)
    return rows


def gate(rows):
    """Gain on changed words, every exact hit kept, no more wrong or false first hits."""
    def count(method, key, kinds=None):
        return sum(row[method][key] for row in rows if kinds is None or row["class"] in kinds)

    return {
        "gain": count("assisted", "five", CHANGED) > max(
            count(m, "five", CHANGED) for m in ("words", "finder")),
        "exact kept": all(row["assisted"][key] >= row[m][key] for row in rows
                          if row["class"] == "exact" for m in ("words", "finder")
                          for key in ("top", "five")),
        "wrong first": count("assisted", "wrong") <= count("finder", "wrong"),
        "false positives": count("assisted", "false") <= count("finder", "false")}


def report(rows, name):
    print("class\tmethod\tR@1\tR@5\tby term\twrong 1st\tFP\tempty\tread\tcalls\tprinted\tms")
    groups = defaultdict(list)
    for row in rows:
        groups[row["class"]].append(row)
    for kind, group in groups.items():
        for method in METHODS:
            got = [row[method] for row in group]

            def total(key):
                return sum(row.get(key, False) for row in got)

            recall = [f"{total(key)}/{len(got)}" if kind != "unavailable" else "-"
                      for key in ("top", "five")]
            print(kind, method, *recall, total("helped"), total("wrong"), total("false"),
                  total("empty"), f"{mean(r['read'] for r in got):.0f}",
                  f"{mean(r['calls'] for r in got):.1f}",
                  f"{mean(r['printed'] for r in got):.0f}",
                  f"{mean(r['ms'] for r in got):.1f}", sep="\t")
    print("\nNot in the first five of the assisted answer")
    missed = [row for row in rows if row["pin"] and not row["assisted"]["five"]]
    if name == "paraphrase":  # A public holdout: totals only.
        for (kind, cause), n in Counter(
                (row["class"], row["assisted"]["cause"]) for row in missed).items():
            print(kind, n, cause, sep="\t")
        same = all(row["finder"]["locs"] == row["assisted"]["locs"] for row in rows)
        print("\nRecorded terms that matched", sum(
            len(row["assisted"]["answer"]["terms"]) for row in rows))
        print("Same answers as the finder", "yes" if same else "NO")
        return same
    for row in missed:
        print(row["id"], row["class"], row["assisted"]["cause"], sep="\t")
    for title, key in (("Wrong first hit", "wrong"), ("False positive", "false")):
        print(title, *[row["id"] for row in rows if row["assisted"][key]] or ["none"])
    result = gate(rows)
    print("\nGate", *[f"{key}: {'pass' if ok else 'FAIL'}" for key, ok in result.items()],
          sep="\t")
    return all(result.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--set", choices=("development", "heldout", "paraphrase"),
                        default="development")
    args = parser.parse_args()
    raise SystemExit(not report(measure(args.binary, args.set), args.set))
