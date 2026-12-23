#!/usr/bin/env python3
"""Seven simultaneous writers on one note: does every observation survive, once?

    python3 eval/writers/run.py [--binary target/release/exograph] [--notes 3]
                                [--deadline 60] [--out report.json] [--keep DIR]

Python standard library only. No model, no network, no key. In one new root:

1. `--notes` races, each on a note of its own. Seven processes, each with its own server
   and identity, read the note, meet at a barrier and write on the one checksum. One must
   land and six must be told `stale_checksum`; the six then reread and reapply (`writer.py`).
2. The same race with two of the writes made uncertain: one lands and its answer is lost,
   one times out without landing. Each line must still be there once.
3. Seven writers at once on seven notes: nobody shares a checksum, so all land first time.
4. All notes are read through a new server, and again after `index/` is deleted and rebuilt.
5. The control: as 2, but the writer whose answer was lost sends again without looking. The
   checks must find its line twice, and nothing else wrong.

Exits 1 when any of that does not hold. Retries, times and timeouts are measured.
"""

import argparse
import datetime
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import checks  # noqa: E402
import mcp  # noqa: E402
import writer  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
VAULT = "team/floor"
STATIONS = ["cutting", "drilling", "welding", "painting", "assembly", "inspection", "packing"]
SOURCE = "Shift log 2026-12-01"
CLIENT = ("exograph-eval-writers", "1")
OWNER = "person:alice"


# ---- the root ----

def config():
    text = 'schema = 2\norganisation = "example"\n\n[people.alice]\nteams = ["floor"]\n'
    return text + "".join('\n[agents.%s]\nkind = "ai"\nowner = "%s"\n' % (s, OWNER) for s in STATIONS)


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))


def make_root(binary, root):
    sources = os.path.join(root, "vaults", *VAULT.split("/"), "sources")
    os.makedirs(sources)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(config())
    with open(os.path.join(sources, "shift-log.md"), "w") as f:
        f.write("---\ntitle: %s\ntype: source\n---\n# %s\n\nm1 Alice: the shift starts.\n" % (SOURCE, SOURCE))
        f.writelines("m%d %s: my count is in.\n" % (i, s.capitalize()) for i, s in enumerate(STATIONS, 2))
    sync(binary, root)


def observation(text, message):
    return {"category": "fact", "text": text, "provenance": "stated", "date": "2026-12-01",
            "sources": [{"title": SOURCE, "at": "m%d" % message}]}


def foreman(title):
    """Who makes the note the race starts from."""
    return {"name": "alice", "chain": [OWNER], "client": CLIENT,
            "observation": observation("The count for %s is open" % title, 1)}


def workers(title):
    """The seven, each with an identity and an observation nobody else has."""
    return [{"name": s, "chain": [OWNER, "agent:" + s], "owner": OWNER, "client": CLIENT,
             "observation": observation("%s passed on %d parts for %s" % (s.capitalize(), 40 + i, title), i)}
            for i, s in enumerate(STATIONS, 2)]


def open_note(binary, root, path, title):
    """Makes the note, and returns its content: the one version all writers start from."""
    server = mcp.Server(binary, root, ["--as", OWNER])
    try:
        server.handshake(*CLIENT)
        ok, body, _ = server.call("note_append", {
            "vault": VAULT, "note": path, "title": title, "type": "log",
            "observations": [foreman(title)["observation"]]})
        if not ok:
            raise RuntimeError("note_append: %r" % body)
    finally:
        server.close()
    with open(os.path.join(root, "vaults", *VAULT.split("/"), path), "rb") as f:
        return f.read()


# ---- a round of writers ----

def together(binary, root, jobs, deadline):
    """Starts one process per job, a (writer, note path, extras), and returns their reports.
    They share a barrier and nothing else but the root."""
    uncertain = sum("fault" in e for _, _, e in jobs)
    # A first round takes at most one deadline and the ending of a server. The whole of it
    # may take four, far more than it needs: past that something hangs, and that is a failure.
    patience = deadline + 30
    until = time.monotonic() + 4 * deadline + 60
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(len(jobs))
    running = []
    for w, path, extras in jobs:
        caller = ["--as", w["chain"][-1]] + [x for c in w["chain"][:-1] for x in ("--for", c)]
        task = dict(extras, name=w["name"], binary=binary, root=root, caller=caller, client=w["client"],
                    vault=VAULT, note=path, observation=w["observation"], deadline=deadline,
                    retries=len(jobs) - 1 + uncertain, patience=patience)
        mine, theirs = context.Pipe(duplex=False)
        process = context.Process(target=writer.main, args=(task, barrier, theirs))
        process.start()
        theirs.close()
        running.append((w["name"], process, mine))
    reports = []
    for name, process, pipe in running:
        try:
            if not pipe.poll(max(0, until - time.monotonic())):
                raise EOFError("no report in time")
            reports.append(pipe.recv())
        except EOFError as e:
            reports.append({"name": name, "tries": [], "end": "failed", "why": str(e) or "the process died"})
        process.join(max(1, until - time.monotonic()) if reports[-1]["tries"] else 1)
        if process.is_alive():
            process.kill()      # its server ends when its input closes
            process.join()
    return reports


def measure(reports):
    """Retries, timeouts and seconds, for each writer and together."""
    tried = [r for r in reports if r["tries"]]
    if not tried:
        return {"writers": []}
    began = min(r["tries"][0]["sent"] for r in tried)
    first_answer = min(r["tries"][0]["answered"] for r in tried)
    rows = [{"name": r["name"], "end": r["end"], "outcomes": [t["outcome"] for t in r["tries"]],
             "retries": len(r["tries"]) - 1,
             "timeouts": sum(t.get("why") == "timeout" for t in r["tries"]),
             "seconds": round(r["tries"][-1]["answered"] - began, 3)} for r in tried]
    return {"in_flight_together": sum(r["tries"][0]["sent"] < first_answer for r in tried),
            "retries": sum(r["retries"] for r in rows), "timeouts": sum(r["timeouts"] for r in rows),
            "seconds": max(r["seconds"] for r in rows), "writers": rows}


# ---- the parts of the evaluation ----

class Evaluation:
    def __init__(self, binary, root, deadline):
        self.binary, self.root, self.deadline = binary, root, deadline
        self.directory = os.path.join(root, "vaults", *VAULT.split("/"))
        self.days = {str(datetime.date.today())}
        self.notes = []     # (path, everyone who wrote to it), to be read back at the end
        self.parts = []     # the report
        make_root(binary, root)

    def race(self, title, first_round, extras=None):
        """Seven on one note. `extras` maps a name to what is done to that writer. Returns
        (reports, problems)."""
        extras = extras or {}
        path = title.lower().replace(" ", "-") + ".md"
        start = open_note(self.binary, self.root, path, title)
        ws = workers(title)
        reports = together(self.binary, self.root, [(w, path, extras.get(w["name"], {})) for w in ws], self.deadline)
        self.days.add(str(datetime.date.today()))
        vault = checks.Vault(self.directory)
        problems = checks.check_reports(vault, path, start, reports)
        problems += checks.check_note(vault, path, start, foreman(title), ws, self.days)
        if first_round:
            problems += checks.check_first_round(vault, path, reports)
        self.notes.append((path, [foreman(title)] + ws))
        return reports, problems

    def part(self, name, problems, reports=None):
        """Reports one part as soon as it is over."""
        part = {"part": name, "problems": [t if n is None else "%s: %s" % (n, t) for n, t in problems]}
        if reports is not None:
            part.update(measure(reports), reports=reports)
        self.parts.append(part)
        show(part)

    def uncertain(self):
        """Two uncertain writes, one that landed and one that did not. The writer must have
        looked and not sent the first again, and sent the second again."""
        reports, problems = self.race("Uncertain count", False, {
            "welding": {"fault": "reply lost"}, "packing": {"fault": "stalled"}})
        by = {r["name"]: r for r in reports}
        if [t["outcome"] for t in by["welding"]["tries"]][-1:] != ["uncertain"] or by["welding"]["end"] != "found":
            problems.append(("welding", "it was to find its line after the lost answer, and %s" % by["welding"]["end"]))
        if [t["outcome"] for t in by["packing"]["tries"]][:1] != ["uncertain"] or by["packing"]["end"] != "landed":
            problems.append(("packing", "it was to land after the timeout, and %s" % by["packing"]["end"]))
        self.part("two uncertain writes", problems, reports)

    def apart(self):
        """Seven at once, each on its own note."""
        jobs, starts = [], []
        for i, station in enumerate(STATIONS):
            title = "Own count %d" % (i + 1)
            path = title.lower().replace(" ", "-") + ".md"
            starts.append((path, title, open_note(self.binary, self.root, path, title)))
            jobs.append((workers(title)[i], path, {}))
        reports = together(self.binary, self.root, jobs, self.deadline)
        self.days.add(str(datetime.date.today()))
        vault = checks.Vault(self.directory)
        problems = []
        for (path, title, start), (w, _, _), r in zip(starts, jobs, reports):
            problems += checks.check_reports(vault, path, start, [r])
            problems += checks.check_note(vault, path, start, foreman(title), [w], self.days)
            if [t["outcome"] for t in r["tries"]] != ["landed"]:
                problems.append((w["name"], "alone on its note, it did not land on the first try"))
            self.notes.append((path, [foreman(title), w]))
        self.part("seven notes, one writer each", problems, reports)

    def read_back(self):
        """Every note through a new server; then once more on a rebuilt index."""
        problems = []
        vault = checks.Vault(self.directory)
        answers = []
        for when in ("after a restart", "after a rebuild"):
            if when == "after a rebuild":
                index = os.path.join(self.root, "index")
                if not os.listdir(index):
                    problems.append((None, "index/ is empty, so there was nothing to rebuild"))
                shutil.rmtree(index)
                sync(self.binary, self.root)
            server = mcp.Server(self.binary, self.root, ["--as", OWNER])
            try:
                server.handshake("exograph-eval-reader", "1")
                bodies = [server.call("read", {"vault": VAULT, "note": path, "verbosity": "detailed",
                                               "max_lines": writer.MAX_LINES})[:2] for path, _ in self.notes]
            finally:
                server.close()
            for (path, everyone), (ok, body) in zip(self.notes, bodies):
                found = checks.check_read(vault, path, everyone, body) if ok else [(None, "%s: %r" % (path, body))]
                problems += [(n, "%s: %s" % (when, t)) for n, t in found]
            answers.append(bodies)
        if answers[0] != answers[1]:
            problems.append((None, "the answers changed when the index was rebuilt"))
        self.part("%d notes read after a restart and after a rebuild" % len(self.notes), problems)

    def control(self):
        """A writer that repeats an uncertain write without looking. This must go wrong."""
        reports, found = self.race("Blind count", False, {"welding": {"fault": "reply lost", "blind": True}})
        problems = []
        if {n for n, _ in found} != {"welding"} or not any("in the note 2 times" in t for _, t in found):
            problems.append((None, "the checks were to find welding's line twice and nothing else: %r" % found))
        self.part("control: a blind repeat", problems, reports)

    def finish(self, races):
        """What holds over all parts. A race whose writers did not overlap says little, so at
        least one must have had all seven writes under way before the first was answered."""
        problems = checks.check_log(checks.Vault(self.directory))
        if not any(p.get("in_flight_together") == len(STATIONS) for p in self.parts[:races]):
            problems.append((None, "in no race were all %d writes in flight together" % len(STATIONS)))
        self.part("the vault's write log, and the overlap of the races", problems)


def show(part):
    print("%-5s %s" % ("FAIL" if part["problems"] else "ok", part["part"]))
    if part.get("writers"):
        print("      in flight together: %d; retries: %d; timeouts: %d; %.2f s" % (
            part["in_flight_together"], part["retries"], part["timeouts"], part["seconds"]))
        for w in sorted(part["writers"], key=lambda w: w["seconds"]):
            print("      %-11s %6.0f ms  %s" % (
                w["name"], 1000 * w["seconds"], ", ".join(w["outcomes"] + ["found"] * (w["end"] == "found"))))
    for p in part["problems"]:
        print("      PROBLEM %s" % p)
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "release", "exograph"))
    parser.add_argument("--notes", type=int, default=3, help="races, each on a note of its own")
    parser.add_argument("--deadline", type=float, default=60,
                        help="seconds a writer waits for an answer (a server waits up to 30 for its turn)")
    parser.add_argument("--out", help="write the report, with every try, as JSON")
    parser.add_argument("--keep", help="build the root in this new directory and leave it there")
    args = parser.parse_args()
    if args.notes < 1:
        parser.error("--notes must be at least 1")
    binary = os.path.abspath(args.binary)
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    print("%s; %d writers" % (version, len(STATIONS)))

    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-writers-")
    try:
        e = Evaluation(binary, os.path.join(work, "root"), args.deadline)
        for i in range(args.notes):
            title = "Parts count %d" % (i + 1)
            reports, problems = e.race(title, True)
            e.part("race on %r" % title, problems, reports)
        e.uncertain()
        e.apart()
        e.read_back()
        e.control()
        e.finish(args.notes)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"version": version, "deadline": args.deadline, "parts": e.parts}, f, indent=1)
            f.write("\n")
    failed = any(p["problems"] for p in e.parts)
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
