#!/usr/bin/env python3
"""Replays one task as two identities, against a real `exograph serve`.

    python3 examples/memory-workflow/replay.py [--binary <exograph>] [--json]
    python3 examples/memory-workflow/replay.py --seed <new folder>   # only make the team's root

The client here is SIMULATED: it follows WORKFLOW.md by fixed rules, with no model. It
shows what the server does with those calls, not how well an assistant follows the text.

The same script (`ask` and `remember` in script.json) runs four times: as Alice's and as
Bob's assistant on a team's memory, then as two of Alice's assistants on the empty root
that `exograph init` makes. Each run is its own server process, given only its identity.
Then the answers, and every line in the vaults' files, are compared with `memory` and
`expect` in script.json. Exits 1 if anything differs.

Python 3.9 or later, standard library only. Temporary roots, removed at the end; no
network, no account, no client settings touched.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "eval"))
import mcp  # noqa: E402

LIMIT = 5       # hits asked for: a page to read, not a dump of the memory
FOLLOW = 5      # superseding lines followed from one hit
START_WAIT = 10  # seconds a new root may answer `not_indexed`
SESSION = 60    # seconds before a server that does not answer is killed


class Stop(Exception):
    """The client may not go on, and has written nothing since."""


def words(text):
    return set(re.findall(r"[^\W_]+", text.lower()))


def own_words(line):
    """The words of a line itself: not of its links, its stamp or the notes it cites."""
    return words(re.sub(r"\[\[.*?\]\]|\(by:[^)]*\)|\(unsourced[^)]*\)", " ", line))


class Client:
    """One simulated assistant session, following WORKFLOW.md."""

    def __init__(self, binary, root, chain):
        self.chain = chain
        flags = ["--as", chain[-1]] + [x for who in chain[:-1] for x in ("--for", who)]
        self.server = mcp.Server(binary, root, flags)
        self.timer = threading.Timer(SESSION, self.server.proc.kill)
        self.timer.start()
        self.log = []

    def __enter__(self):
        self.server.handshake("simulated-client", "1")
        return self

    def __exit__(self, *_):
        self.server.close()
        self.server.proc.stdout.close()
        self.timer.cancel()

    def call(self, tool, **args):
        ok, body, _ = self.server.call(tool, args)
        self.log.append({"tool": tool, "args": args, "ok": ok, "bytes": len(json.dumps(body))})
        return ok, body

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok:
            raise Stop("%s: %s" % (tool, body["error"]["message"]))
        return body

    # ---- when a task starts

    def identify(self, expected):
        me = self.must("status")["server"]
        if me["chain"] != expected:
            raise Stop("connected as %s, not %s" % (" > ".join(me["chain"]), " > ".join(expected)))
        self.write_vaults = me["write_vaults"]

    def search(self, query):
        deadline = time.monotonic() + START_WAIT
        while True:
            ok, body = self.call("search", query=query, scope=["notes"], limit=LIMIT, verbosity="detailed")
            if ok:
                return [h for h in body["hits"] if "line_id" in h["loc"]]
            if body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                raise Stop("search: %s" % body["error"]["message"])
            time.sleep(0.2)

    def read_line(self, loc):
        body = self.must("read", vault=loc["vault"], note=loc["note"], lines=loc["lines"], verbosity="detailed")
        for line in body["lines"]:
            if line["loc"]["line_id"] == loc["line_id"]:
                return dict(line, text=body["text"].strip())
        raise Stop("the line %s is no longer there" % loc["line_id"])

    def holds_now(self, loc):
        """The lines that hold in place of the one at `loc`."""
        todo, now = [(loc, 0)], []
        while todo:
            loc, depth = todo.pop(0)
            line = self.read_line(loc)
            later = line.get("superseded_by") or []
            if depth == FOLLOW and later:
                raise Stop("more than %d corrections in a row" % FOLLOW)
            todo += [(l, depth + 1) for l in later]
            if not later:
                now.append(line)
        return now

    def answer(self, query):
        """The current lines that answer, or none. A hit that only shares some words, or
        has them from the title of a source, does not answer."""
        found = {}
        for hit in self.search(query):
            if words(query) <= own_words("\n".join(hit["text"])):
                for line in self.holds_now(hit["loc"]):
                    found[line["loc"]["vault"], line["loc"]["note"], line["loc"]["line_id"]] = line
        return [dict(line, evidence=self.evidence(line)) for line in found.values()]

    def evidence(self, line):
        """What each cited source says at the place cited."""
        out = []
        for source in line["sources"]:
            text = self.must("read", vault=line["loc"]["vault"], note=source["target"])["text"]
            said = [l for l in text.splitlines() if l.startswith("%s " % source.get("at"))]
            out.append({"title": source["target"], "at": source.get("at"), "says": said})
        return out

    # ---- when a task ends

    def remember(self, item):
        """What became of one line the session might leave behind."""
        line, vault = item["line"], item.get("vault", self.write_vaults[0])
        if not item["asked"]:
            return "proposed"
        owners_word = line["provenance"] == "stated" and line["category"] in ("decision", "rule")
        if not (line.get("sources") or "code://" in line["text"] or (line.get("unsourced") and owners_word)):
            return "no evidence"
        if vault not in self.write_vaults:
            return "cannot write to %s" % vault
        for hit in self.search(line["text"]):
            if hit["loc"]["vault"] == vault and not hit.get("superseded_by") and " %s #" % line["text"] in hit["text"][0]:
                return "already in %s" % vault
        args = {"note": item["note"], "observations": [line], "verbosity": "detailed"}
        if "vault" in item:
            args["vault"] = vault
        ok, body = self.append(args, vault, item["title"])
        if not ok and body["error"]["code"] == "stale_checksum":
            ok, body = self.append(args, vault, item["title"])
        if not ok:
            return "refused: %s" % body["error"]["message"]
        written = body["written"][0]
        loc = {"vault": body["vault"], "note": body["note"], "lines": [written["line"]] * 2, "line_id": written["line_id"]}
        back = self.read_line(loc)
        if back["provenance"] != line["provenance"] or back["author"]["chain"] != self.chain:
            raise Stop("the line did not read back as it was sent: %s" % back["text"])
        return "written to %s" % body["vault"]

    def append(self, args, vault, title):
        ok, note = self.call("read", vault=vault, note=args["note"])
        if ok:
            return self.call("note_append", expected_checksum=note["loc"]["checksum"], **args)
        if note["error"]["code"] != "not_found":
            return ok, note
        return self.call("note_append", title=title, **args)


def run_task(binary, root, chain, script):
    """One session: the whole script, as one identity."""
    with Client(binary, root, chain) as c:
        c.identify(chain)
        answers = {q["id"]: c.answer(q["words"]) for q in script["ask"]}
        start = len(c.log)
        remember = {r["id"]: c.remember(r) for r in script["remember"]}
        return {"chain": chain, "answers": answers, "remember": remember,
                "calls": {"start": start, "end": len(c.log) - start},
                "bytes": sum(x["bytes"] for x in c.log)}


# ---- the memory the team already has, and what must be true afterwards


def source_text(source):
    return "# %s\n\n%s" % (source["title"], "".join("m%d %s\n" % (n, m) for n, m in enumerate(source["messages"], 1)))


def seed(binary, root, memory):
    """Writes the team's memory: the sources as files, each line through its own server."""
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(memory["config"])
    for s in memory["sources"]:
        path = os.path.join(root, "vaults", s["vault"], s["path"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(source_text(s))
    ids = {}
    for item in memory["lines"]:
        with Client(binary, root, item["by"]) as c:
            line = dict(item["line"])
            if "supersedes" in item:
                line["text"] = line["text"].replace("{old}", "[[Juniper launch#^%s]]" % ids[item["supersedes"]])
            ok, body = c.append({"vault": item["vault"], "note": item["note"], "observations": [line]},
                                item["vault"], item.get("title"))
            if not ok:
                raise Stop("seeding %s: %s" % (item["id"], body["error"]["message"]))
            ids[item["id"]] = body["written"][0]["line_id"]
    return ids


def rendered(by, line, ids):
    """A line as contract 4.2 writes it, without the stamp's author id and day."""
    text = re.sub(r"\{old\}", lambda _: "[[Juniper launch#^%s]]" % ids["decision"], line["text"])
    proof = "".join(" src:[[%s]] @%s" % (s["title"], s["at"]) for s in line.get("sources", []))
    proof = proof or " (unsourced - owner fiat, %s)" % line["unsourced"]
    return "- [%s] %s #%s (by:%s)%s (%s)" % (
        line["category"], text, line["provenance"], by[-1].split(":")[1], proof, line["date"])


def on_disk(root):
    """Every line of every note outside sources/, read from the files, no server."""
    out, vaults = [], os.path.join(root, "vaults")
    for folder, dirs, files in os.walk(vaults):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "sources"]
        for name in files:
            path = os.path.join(folder, name)
            with open(path) as f:
                for line in f:
                    if line.startswith("- "):
                        line = re.sub(r"\(by:([a-z0-9-]+)@[0-9a-f]{8} \d{4}-\d\d-\d\d\)", r"(by:\1)", line.rstrip("\n"))
                        out.append((os.path.relpath(path, vaults), line))
    return sorted(out)


def problems_of(run, expect, script, memory, ids):
    """How a run's answers and outcomes differ from what script.json says they are."""
    out = []
    items = {i["id"]: i for i in memory["lines"]}
    messages = {s["title"]: source_text(s).splitlines() for s in memory["sources"]}
    for q in script["ask"]:
        got = sorted((l["loc"]["vault"], re.sub(r"@[0-9a-f]{8} \d{4}-\d\d-\d\d\)", ")", l["text"]),
                      l["provenance"], l["author"]["chain"], l["evidence"]) for l in run["answers"][q["id"]])
        want = sorted((items[k]["vault"], rendered(items[k]["by"], items[k]["line"], ids),
                       items[k]["line"]["provenance"], items[k]["by"],
                       [{"title": s["title"], "at": s["at"],
                         "says": [m for m in messages[s["title"]] if m.startswith(s["at"] + " ")]}
                        for s in items[k]["line"]["sources"]]) for k in expect["answers"][q["id"]])
        if got != want:
            out.append("%s: answered %s, expected %s" % (q["id"], json.dumps(got), json.dumps(want)))
    if run["remember"] != expect["remember"]:
        out.append("remember: %s, expected %s" % (run["remember"], expect["remember"]))
    return out


def lines_expected(expects, script, memory, ids):
    """What the files must hold: the memory, and only the lines a run may write."""
    out = [(os.path.join(i["vault"], i["note"]), rendered(i["by"], i["line"], ids)) for i in memory["lines"]]
    for expect in expects:
        for item in script["remember"]:
            outcome = expect["remember"][item["id"]]
            if outcome.startswith("written to "):
                out.append((os.path.join(outcome[len("written to "):], item["note"]),
                            rendered(expect["chain"], item["line"], ids)))
    return sorted(out)


def replay(binary, full):
    """Both roots, two identities each. The client's runs get the script without `expect`
    and `memory`."""
    script = {k: full[k] for k in ("ask", "remember")}
    results, problems = {}, []
    tmp = tempfile.mkdtemp(prefix="exograph-workflow-")
    try:
        for name, expects in full["expect"].items():
            root = os.path.join(tmp, name)
            memory, ids = {"sources": [], "lines": []}, {}
            if name == "empty":
                subprocess.run([binary, "init", "--root", root, "--name", "alice", "--no-clients"],
                               check=True, capture_output=True)
            else:
                memory = full["memory"]
                ids = seed(binary, root, memory)
            results[name] = []
            for expect in expects:
                run = run_task(binary, root, expect["chain"], script)
                results[name].append(run)
                problems += ["%s, %s: %s" % (name, expect["chain"][-1], p)
                             for p in problems_of(run, expect, script, memory, ids)]
            disk, want = on_disk(root), lines_expected(expects, script, memory, ids)
            problems += ["%s: on disk and not expected: %s" % (name, x) for x in disk if x not in want]
            problems += ["%s: expected on disk: %s" % (name, x) for x in want if x not in disk]
            if len(disk) != len(want):
                problems.append("%s: %d lines on disk, expected %d" % (name, len(disk), len(want)))
    finally:
        shutil.rmtree(tmp)
    return results, problems


def show(results, full):
    print("Simulated client, no model. One script, two identities on each root.")
    for name, runs in results.items():
        for run in runs:
            print("\n%s root, as %s   (calls: %d to start, %d to end; %d bytes)" % (
                name, " > ".join(run["chain"]), run["calls"]["start"], run["calls"]["end"], run["bytes"]))
            for q in full["ask"]:
                print("  %s" % q["question"])
                for l in run["answers"][q["id"]]:
                    text = re.sub(r"^- \[[^]]*\] | #(stated|inferred|hunch) .*$|; replaces \[\[.*?\]\]", "", l["text"])
                    old = "; replaces an earlier line" if l["pointers"] else ""
                    print("    %s: %s  [%s, by %s, %s]%s" % (l["provenance"], text, l["loc"]["vault"], l["author"]["actor"],
                          ", ".join("%s %s" % (e["title"], e["at"]) for e in l["evidence"]), old))
                if not run["answers"][q["id"]]:
                    print("    not recorded in what I can read")
            for item in full["remember"]:
                print("  %-28s %s" % (run["remember"][item["id"]], item["line"]["text"]))


def find_binary(given):
    for candidate in ([given] if given else [os.path.join(REPO, "target", "release", "exograph"), shutil.which("exograph")]):
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    sys.exit("no exograph binary: run `cargo build --release`, or give --binary <path>")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", help="default: target/release/exograph, else the one on PATH")
    parser.add_argument("--json", action="store_true", help="print the runs as JSON")
    parser.add_argument("--seed", metavar="DIR", help="make the team's root in a new folder, to try a real client on, and stop")
    args = parser.parse_args()
    with open(os.path.join(HERE, "script.json")) as f:
        full = json.load(f)
    binary = find_binary(args.binary)
    if args.seed:
        if os.path.exists(args.seed):
            sys.exit("%s exists already: give a new folder" % args.seed)
        seed(binary, os.path.abspath(args.seed), full["memory"])
        print("made %s, for person:alice > agent:alice-assistant and person:bob > agent:bob-assistant" % args.seed)
        return 0
    try:
        results, problems = replay(binary, full)
    except Stop as why:
        print("FAIL: %s" % why)
        return 1
    if args.json:
        print(json.dumps({"client": "simulated", "runs": results, "problems": problems}, indent=1))
    else:
        show(results, full)
        for p in problems:
            print("PROBLEM %s" % p)
        print("\n%s" % ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
