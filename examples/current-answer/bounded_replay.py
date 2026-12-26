#!/usr/bin/env python3
"""Asks a real server about decisions corrected 1, 10 and 100 times, with and without a byte budget.

    python3 examples/current-answer/bounded_replay.py --binary rattle/rust/target/release/exograph

The notes are those of eval/resolution_cost, in plain and in Unicode words, with endings of their
own for a withdrawn change and a decision that is over. The expected lines come from the bytes
written, not from an answer. It runs the command as a user would, prints what each answer takes and
exits 1 if one is wrong. Everything is in temporary directories. No model, network or key.
"""

import argparse
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/resolution_cost"))
import histories  # noqa: E402
from bounded_answer import expanded  # noqa: E402

READER = histories.READER
STRANGER = ["--as", "agent:carol-bot", "--for", "person:carol"]   # who has another line, in a private vault
PLAIN = histories.WORDINGS
WORDS = {"plain": PLAIN, "Unicode": tuple("%s — срок, 保存期間 🗂️ e\u0301" % x for x in PLAIN)}
SHAPES = ("settled", "disputed", "withdrawn", "ended", "unconfirmed")
ROOM = 6000   # a budget with room for some of the history


def build(shape, corrections):
    """The files, and for each list of the answer the lines it must show in any budget."""
    if shape in histories.SHAPES:
        history, key = histories.build(shape, corrections)
        return history, key["state"], key["reason"], {
            "current": key["holds"], "previous": key["replaced"], "unconfirmed": key["unconfirmed"]}
    history, key = histories.build("settled", corrections)
    settled = {**key["holds"][0], "title": "Export service"}
    if shape == "ended":   # the last correction gives its own end
        last = history.line("scout", histories.NOTE, "supersedes", "@effective[2026-11-25,2026-12-10) " + histories.WORDINGS[1] % 200,
                            "2026-11-25", about=settled)
        return history, "previous", None, {"previous": [last]}
    # a planned change, and a line that takes it back before its first day and says what stays
    plan = history.line("wren", histories.NOTE, "supersedes", "@effective:2027-02-01 " + histories.WORDINGS[1] % 9,
                        "2026-12-01", about=settled)
    kept = history.line("scout", histories.NOTE, "supersedes", "The plan is off and %s stays [[%s#^%s]]" % (
        histories.WORDINGS[1] % (30 + corrections), settled["title"], settled["line_id"]), "2026-12-05", about=plan)
    return history, "current", None, {"current": [kept], "previous": [plan]}


def run(command, *args):
    done = subprocess.run([sys.executable, str(HERE / command), *args], capture_output=True)
    return done.returncode, done.stdout, done.stderr.decode()


class Case:
    def __init__(self, binary, root):
        self.binary, self.root = str(binary), root

    def ask(self, *more, who=READER):
        """The answer in full, or in a budget if `more` says so, with the exit code and the bytes."""
        code, out, err = run("bounded_answer.py" if more else "current_answer.py", "--binary", self.binary, "--root", str(self.root),
                             *who, "--on", histories.DAY, "--settle", "0", "--json", *more, histories.QUERY)
        assert code in (0, 3), err
        return json.loads(out), code, len(out)

    def within(self, limit, *more, who=READER):
        answer, code, size = self.ask("--max-bytes", str(limit), *more, who=who)
        assert size <= limit, "%d bytes in a budget of %d" % (size, limit)
        return answer, code

    def everything(self, full, omitted, name, limit):
        """All that is behind a reference, and on how many pages. The command gives the first and the
        last; as it asks the whole question again for each, those between are made from `full` here."""
        found, count = [], 0
        while omitted:
            reference = omitted["expand"]
            page = expanded(full, reference, limit)
            found, omitted, count = found + page[name], page.get("omitted", {}).get(name), count + 1
            if count == 1 or not omitted:
                assert self.within(limit, "--expand", reference) == (page, 0), "the command gives another page"
        return found, count


@contextlib.contextmanager
def case(binary, history):
    with tempfile.TemporaryDirectory(prefix="bounded-replay-") as directory:
        root = Path(directory).resolve() / "root"
        history.write(root)
        sync(binary, root)
        yield Case(binary, root)


def sync(binary, root):
    subprocess.run([str(binary), "sync", "--root", str(root), "--no-fetch"], check=True, stdout=subprocess.DEVNULL)


def cited(history, line):
    """What an answer must say of a line, from the bytes of its note."""
    line = history.cited(line)
    return ("%(vault)s:%(note)s#^%(line_id)s" % line, line["line"], line["checksum"], line["quote"], line["provenance"],
            line["actor"], line["chain"], line["sources"], line["contradicts"])


def told(line):
    return (line["id"], line["line"], line["checksum"], line["quote"], line["provenance"], line["by"]["actor"], line["by"]["chain"],
            ["%s, %s, %s:%s" % (x["target"], x["at"], x["file"]["vault"], x["file"]["note"]) for x in line["sources"]], line["contradicts"])


def verify(binary, words, shape, corrections):
    """Compares the answers to one question with the notes, and gives the bytes of each."""
    histories.WORDINGS = WORDS[words]
    history, state, reason, lines = build(shape, corrections)
    with case(binary, history) as this:
        full, _, indented = this.ask()
        whole, code = this.within(10 ** 7)
        assert (whole, code) == (full, 0), "with room for all, not all is shown"

        refusal, code = this.within(256)
        assert code == 3 and refusal["error"] == "budget_too_small" and "state" not in refusal, refusal
        needs = refusal["needs_bytes"]
        assert this.within(needs - 1) == ({**refusal, "max_bytes": needs - 1}, 3), "one byte less shows something"

        for limit in (needs, max(needs, ROOM)):
            short, code = this.within(limit)
            assert code == 0 and (short["state"], short["reason"], short["on"]) == (state, reason, histories.DAY), short
            for name in ("current", "upcoming", "unconfirmed", "undated"):
                assert short[name] == full[name], "%s differs from the answer in full" % name
                assert sorted(map(told, short[name])) == sorted(cited(history, x) for x in lines.get(name, [])), name
            shown = [told(x) for x in short["previous"]]
            assert all(cited(history, x) in shown for x in lines.get("previous", [])), "an earlier line that matters is not shown"
            assert limit > needs or len(shown) == len(lines.get("previous", []))
            for name in ("previous", "leads"):
                found, pages = this.everything(full, short.get("omitted", {}).get(name), name, 4000)
                assert sorted(map(json.dumps, found + short[name])) == sorted(map(json.dumps, full[name])), name
                if name == "previous" and limit == needs:
                    behind = pages
        compact = len(json.dumps(full, ensure_ascii=False, separators=(",", ":")).encode()) + 1
        return indented, compact, needs, len(full["previous"]), behind


def boundaries(binary):
    """What a reference and a count may tell: nothing to another reader, nothing after a change, and
    nothing of the record where that was not read whole."""
    history, *_ = build("settled", 10)
    with case(binary, history) as this:
        text = json.dumps([this.within(1500), this.within(10 ** 6)])
        assert histories.SECRET not in text and "person/carol" not in text, "the private vault shows"
        mine = this.within(1500)[0]["omitted"]["previous"]["expand"]
        theirs, _, _ = this.ask(who=STRANGER)
        assert histories.SECRET in json.dumps(theirs), "the private line would be missed by nobody"
        assert this.within(10 ** 6, "--expand", mine, who=STRANGER) == ({"error": "answer_changed"}, 3)
        reference = next(iter(this.within(3000, who=STRANGER)[0]["omitted"].values()))["expand"]
        assert this.within(10 ** 6, "--expand", reference) == ({"error": "answer_changed"}, 3)

        with open(this.root / "vaults/org" / histories.NOTE, "a", encoding="utf-8") as note:
            note.write("- [note] Something else #stated (2026-12-01)\n")
        sync(binary, this.root)
        assert this.within(10 ** 6, "--expand", mine) == ({"error": "answer_changed"}, 3)

        found = {}
        for name, more in (("no_evidence", ["--project", "Audit"]), ("no_such_project", ["--project", "Nowhere"]), ("no_vault", ["--vault", "person/carol"])):
            answer, code = this.within(1000, *more)
            found[name] = answer["state"], answer["reason"], code
        assert found == {name: ("unknown", name, 0) for name in found}, found

    history, *_ = build("settled", 250)   # more lines than the client reads for one answer
    with case(binary, history) as this:
        short, _ = this.within(3000)
        assert (short["state"], short["reason"], short["current"]) == ("unknown", "incomplete", []), short
        assert short["omitted"]["leads"]["count"] > 100


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4, help="histories checked at once; default %(default)s")
    args = parser.parse_args()
    binary = args.binary.resolve()
    for name in list(os.environ):
        if name.startswith(("GIT_", "EXOGRAPH_")):
            del os.environ[name]
    print("| Words | Outcome | Corrections | `--json` | the same, compact | least budget | earlier lines | pages of 4,000 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    with tempfile.TemporaryDirectory(prefix="bounded-home-") as home:
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, GIT_CONFIG_NOSYSTEM="1")
        with concurrent.futures.ProcessPoolExecutor(args.jobs) as pool:
            others = pool.submit(boundaries, binary)
            cases = [(words, shape, corrections) for words in WORDS for shape in SHAPES for corrections in histories.REVISIONS]
            for one, row in zip(cases, pool.map(verify, [binary] * len(cases), *zip(*cases))):
                print("| %s | %s | %d | %s |" % (*one, " | ".join("{:,}".format(x) for x in row)), flush=True)
            others.result()
    print("PASS")


if __name__ == "__main__":
    main()
