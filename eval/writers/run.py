#!/usr/bin/env python3
"""Seven simultaneous writers on one note: does every observation survive, once?

    python3 eval/writers/run.py [--binary target/release/exograph] [--notes 3]
                                [--deadline 60] [--out report.json] [--keep DIR]

Python standard library only. No model, no network, no key. One new root and a temporary HOME:

1. `--notes` races, each on a note of its own. Seven processes, each with its own server
   and identity, read the note, meet at a barrier and write on the one checksum. One must
   land and six must be told `stale_checksum`; the six then reread and reapply (`writer.py`).
2. The same race with two of the writes made uncertain: one lands and its answer is lost,
   one times out without landing. Repeat on a fresh note with fresh processes.
3. Seven writers at once on seven notes: nobody shares a checksum, so all land first time.
4. Bob, a new participant, reads every note through a fresh server before and after the
   index rebuild. Check both the executions cited in step 2 and the number of independent
   measurements of the lost-reply write itself.
5. The control: the writer whose answer was lost reads the note again for its checksum, but
   sends without looking whether its line is there. The checks must find that line twice,
   and nothing else wrong.

Exits 1 when any of that does not hold. Retries, times and timeouts are measured.
"""

import argparse
import datetime
import json
import multiprocessing
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from multiprocessing import connection

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import checks  # noqa: E402
import origins  # noqa: E402
import recovery  # noqa: E402
import writer  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
VAULT = "team/floor"
STATIONS = ["cutting", "drilling", "welding", "painting", "assembly", "inspection", "packing"]
SOURCE = "Shift log 2026-12-01"
CLIENT = ("exograph-eval-writers", "1")
OWNER = "person:alice"
MEETINGS = 2        # of the writers at the barrier: before the first try, and after it


# ---- the root ----

def config():
    text = 'schema = 2\norganisation = "example"\n\n[people.alice]\nteams = ["floor"]\n'
    text += '\n[people.bob]\nteams = ["floor"]\n'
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
    origins.seed(root, sources)
    shutil.copyfile(os.path.join(HERE, "reused.md"), os.path.join(sources, "reused.md"))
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


def client(binary, root, deadline, name, actor=OWNER):
    """A client of the evaluation itself. Its calls have the deadline too."""
    return writer.Memory({"binary": binary, "root": root, "deadline": deadline,
                          "caller": ["--as", actor], "client": name})


def open_note(binary, root, deadline, path, title):
    """Makes the note, and returns its content: the one version all writers start from."""
    memory = client(binary, root, deadline, CLIENT)
    try:
        ok, body = memory.call("note_append", {
            "vault": VAULT, "note": path, "title": title, "type": "log",
            "observations": [foreman(title)["observation"]]})
        if not ok:
            raise RuntimeError("note_append: %r" % body)
    finally:
        memory.close()
    with open(os.path.join(root, "vaults", *VAULT.split("/"), path), "rb") as f:
        return f.read()


# ---- a round of writers ----

def together(binary, root, jobs, deadline):
    """Starts one process per job, a (writer, note path, extras), and returns their reports.
    They share nothing but the root. This process keeps their barrier: when all are there it
    tells each to go, and when one can no longer come it tells the others to stop."""
    uncertain = sum("fault" in e for _, _, e in jobs)
    # Far more than a round needs, at the barrier or as a whole: past it something hangs.
    patience = 4 * deadline + 60
    until = time.monotonic() + patience
    context = multiprocessing.get_context("spawn")
    running = []
    for w, path, extras in jobs:
        caller = ["--as", w["chain"][-1]] + [x for c in w["chain"][:-1] for x in ("--for", c)]
        task = dict(extras, name=w["name"], binary=binary, root=root, caller=caller, client=w["client"],
                    vault=VAULT, note=path, observation=w["observation"], deadline=deadline,
                    retries=len(jobs) - 1 + uncertain, patience=patience)
        mine, theirs = context.Pipe()
        process = context.Process(target=writer.main, args=(task, theirs), daemon=True)
        process.start()
        theirs.close()
        running.append((w["name"], process, mine))
    reports, names = {}, {pipe: name for name, _, pipe in running}     # `names`: who has yet to report
    here, meetings, broken = [], 0, False
    while names:
        ready = connection.wait(list(names), max(0, until - time.monotonic()))
        for pipe in ready or list(names):
            try:
                if not ready:
                    raise EOFError("no report in time")
                said = pipe.recv()
            except (EOFError, OSError) as e:
                said = {"name": names[pipe], "tries": [], "lost_reads": [], "end": "failed",
                        "why": str(e) or "the process died"}
            if said == "ready":
                here.append(pipe)
            else:
                reports[names.pop(pipe)] = said
                broken = broken or meetings < MEETINGS      # it will not come to the next one
        if broken or len(here) == len(jobs):
            for pipe in here:
                try:
                    pipe.send("stop" if broken else "go")
                except OSError:
                    pass        # it died waiting; its closed pipe says so next
            here, meetings = [], meetings + (not broken)
    for _, process, _ in running:
        process.join(5)
        if process.is_alive():
            try:
                os.killpg(process.pid, signal.SIGKILL)      # it and its server
            except ProcessLookupError:
                process.kill()      # it had not come as far as making the group
            process.join()
    return [reports[name] for name, _, _ in running]


def measure(reports):
    """Retries, timeouts and seconds, for each writer and together."""
    tried = [r for r in reports if r["tries"]]
    began = min((r["tries"][0]["sent"] for r in tried), default=0)
    first_answer = min((r["tries"][0]["answered"] for r in tried), default=0)
    rows = [{"name": r["name"], "end": r["end"], "outcomes": [t["outcome"] for t in r["tries"]],
             "retries": max(0, len(r["tries"]) - 1),
             "uncertain": sum(t["outcome"] == "uncertain" for t in r["tries"]),
             "timeouts": [t.get("why") for t in r["tries"]].count("timeout") + r["lost_reads"].count("timeout"),
             "lost_reads": len(r["lost_reads"]),
             "seconds": round(r["tries"][-1]["answered"] - began, 3) if r["tries"] else 0} for r in reports]
    return {"in_flight_together": sum(r["tries"][0]["sent"] < first_answer for r in tried),
            **{k: sum(r[k] for r in rows) for k in ("retries", "uncertain", "timeouts", "lost_reads")},
            "seconds": max(r["seconds"] for r in rows), "writers": rows}


# ---- the parts of the evaluation ----

class Evaluation:
    def __init__(self, binary, root, deadline):
        self.binary, self.root, self.deadline = binary, root, deadline
        self.directory = os.path.join(root, "vaults", *VAULT.split("/"))
        self.days = {str(datetime.date.today())}
        self.notes = []     # (path, everyone who wrote to it), to be read back at the end
        self.parts = []     # the report

    def step(self, name, act, *args):
        """Does one step. What stops it is a problem like any other, and the rest goes on."""
        try:
            act(*args)
        except Exception as e:
            self.part(name, [(None, "it stopped: %s: %s" % (type(e).__name__, e))])

    def judged(self, check):
        """The problems `check` returns, or what kept it from checking: files too damaged to
        be read must not take the writers' reports with them."""
        self.days.add(str(datetime.date.today()))
        try:
            return check(checks.Vault(self.directory))
        except Exception as e:
            return [(None, "the files could not be checked: %s: %s" % (type(e).__name__, e))]

    def race(self, title, first_round, extras=None, ws=None):
        """Seven on one note. `extras` maps a name to what is done to that writer. Returns
        (reports, problems)."""
        extras = extras or {}
        path = title.lower().replace(" ", "-") + ".md"
        start = open_note(self.binary, self.root, self.deadline, path, title)
        if ws is None:
            ws = workers(title)
        reports = together(self.binary, self.root, [(w, path, extras.get(w["name"], {})) for w in ws], self.deadline)
        self.notes.append((path, [foreman(title)] + ws))
        return reports, self.judged(lambda vault: (
            checks.check_reports(vault, path, start, ws, reports)
            + checks.check_note(vault, path, start, foreman(title), ws, self.days)
            + (checks.check_first_round(vault, path, reports) if first_round else [])))

    def races(self, title):
        reports, problems = self.race(title, True)
        self.part("race on %r" % title, problems, reports)
        self.parts[-1]["race"] = True

    def part(self, name, problems, reports=None, **details):
        """Reports one part as soon as it is over."""
        part = {"part": name, "problems": [t if n is None else "%s: %s" % (n, t) for n, t in problems], **details}
        if reports is not None:
            part.update(measure(reports), reports=reports)
        self.parts.append(part)
        show(part)

    def uncertain(self, title="Uncertain count"):
        """Two uncertain writes, one that landed and one that did not. The writer must have
        looked and not sent the first again, and sent the second again."""
        reports, problems = self.race(title, False, {
            "welding": {"fault": "reply lost"}, "packing": {"fault": "stalled"}},
            ws=origins.assign(workers(title)))
        by = {r["name"]: r for r in reports}
        if [t["outcome"] for t in by["welding"]["tries"]][-1:] != ["uncertain"] or by["welding"]["end"] != "found":
            problems.append(("welding", "it was to find its line after the lost answer, and %s" % by["welding"]["end"]))
        if [t["outcome"] for t in by["packing"]["tries"]][:1] != ["uncertain"] or by["packing"]["end"] != "landed":
            problems.append(("packing", "it was to land after the timeout, and %s" % by["packing"]["end"]))
        self.part("two uncertain writes" if title == "Uncertain count" else "independent repeat", problems, reports)

    def apart(self):
        """Seven at once, each on its own note."""
        jobs, starts = [], []
        for i, station in enumerate(STATIONS):
            title = "Own count %d" % (i + 1)
            path = title.lower().replace(" ", "-") + ".md"
            starts.append((path, title, open_note(self.binary, self.root, self.deadline, path, title)))
            jobs.append((workers(title)[i], path, {}))
        reports = together(self.binary, self.root, jobs, self.deadline)
        problems = []
        for (path, title, start), (w, _, _), r in zip(starts, jobs, reports):
            problems += self.judged(lambda vault: (
                checks.check_reports(vault, path, start, [w], [r])
                + checks.check_note(vault, path, start, foreman(title), [w], self.days)))
            if [t["outcome"] for t in r["tries"]] != ["landed"]:
                problems.append((w["name"], "alone on its note, it did not land on the first try"))
            self.notes.append((path, [foreman(title), w]))
        self.part("seven notes, one writer each", problems, reports)

    def read_back(self):
        """Every note through a new server; then once more on a rebuilt index."""
        problems = []
        vault = checks.Vault(self.directory)
        answers = []
        evidence = []
        recovered = []
        for when in ("after a restart", "after a rebuild"):
            if when == "after a rebuild":
                index = os.path.join(self.root, "index")
                if not os.listdir(index):
                    problems.append((None, "index/ is empty, so there was nothing to rebuild"))
                shutil.rmtree(index)
                sync(self.binary, self.root)
            memory = client(self.binary, self.root, self.deadline, ("exograph-eval-reader", "1"), "person:bob")
            try:
                bodies = {path: memory.call("read", {"vault": VAULT, "note": path, "verbosity": "detailed",
                                                     "max_lines": writer.MAX_LINES}) for path, _ in self.notes}
                self.step("independence " + when, self.independence, memory, bodies, when, evidence)
                self.step("recovery " + when, self.recovery, memory, bodies, when, recovered)
            finally:
                memory.close()
            for path, everyone in self.notes:
                ok, body = bodies[path]
                found = checks.check_read(vault, path, everyone, body) if ok else [(None, "%s: %r" % (path, body))]
                problems += [(n, "%s: %s" % (when, t)) for n, t in found]
            answers.append(bodies)
        if answers[0] != answers[1]:
            problems.append((None, "the answers changed when the index was rebuilt"))
        self.part("%d notes read after a restart and after a rebuild" % len(self.notes), problems)

    def independence(self, memory, bodies, when, evidence):
        answer = bodies[origins.NOTE]
        result = origins.observe(memory, VAULT, answer)
        problems = origins.grade(result, VAULT, answer[1]["text"])
        if evidence and result != evidence[0]:
            problems.append((None, "the evidence changed when the index was rebuilt"))
        evidence.append(result)
        self.part("independence " + when, problems, independence=result)

    def recovery(self, memory, bodies, when, recovered):
        result = recovery.observe(memory, VAULT, bodies)
        problems = recovery.grade(result)
        if recovered and result != recovered[0]:
            problems.append((None, "the recovered measurements changed on rebuild"))
        recovered.append(result)
        self.part("recovery " + when, problems, recovery=result)

    def control(self):
        """A writer that repeats an uncertain write without looking. This must go wrong."""
        reports, found = self.race("Blind count", False, {"welding": {"fault": "reply lost", "blind": True}})
        problems = []
        if sorted(found, key=str) != [("welding", "blind-count.md: its observation %s 2 times" % x)
                             for x in ("is in the note", "was written")]:
            problems.append((None, "the checks were to find welding's line twice and nothing else: %r" % found))
        self.part("control: a blind repeat", problems, reports)

    def finish(self):
        """What holds over all parts. A race whose writers did not overlap says little, so at
        least one must have had all seven writes under way before the first was answered."""
        problems = self.judged(checks.check_log)
        if not any(p.get("in_flight_together") == len(STATIONS) for p in self.parts if p.get("race")):
            problems.append((None, "in no race were all %d writes in flight together" % len(STATIONS)))
        self.part("the vault's write log, and the overlap of the races", problems)


def show(part):
    print("%-5s %s" % ("FAIL" if part["problems"] else "ok", part["part"]))
    if "recovery" in part:
        for case, result in part["recovery"].items():
            print("      %s: %d independent runs, %d unresolved reports" % (
                case, len(result["executions"]), sum(not r["execution"] for r in result["reports"])))
    if "independence" in part:
        result = part["independence"]
        print("      %d authors (%d with receipts), %d distinct executions, %d unresolved reports" % (
            result["authors"], result["known_authors"], len(result["origins"]), len(result["unknown"])))
        for group in result["comparisons"]:
            print("      %s %s: %s" % (group["test"], group["status"], ", ".join(
                "%s %s" % (job, outcome) for outcome, jobs in group["outcomes"].items() for job in jobs)))
    if part.get("writers"):
        print("      in flight together: %d; retries: %d; uncertain: %d; timeouts: %d; %.2f s" % (
            part["in_flight_together"], part["retries"], part["uncertain"], part["timeouts"], part["seconds"]))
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
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True,
                                 timeout=args.deadline).stdout.strip()
        out = open(args.out, "w") if args.out else None     # now, not after the work is done
    except (OSError, subprocess.SubprocessError) as e:
        print("%s\nFAIL" % e)
        sys.exit(1)
    print("%s; %d writers" % (version, len(STATIONS)))

    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-writers-")
    try:
        e = Evaluation(binary, os.path.join(work, "root"), args.deadline)
        e.step("a new root", make_root, binary, e.root)
        if not e.parts:
            for i in range(1, args.notes + 1):
                e.step("race %d" % i, e.races, "Parts count %d" % i)
            e.step("two uncertain writes", e.uncertain)
            e.step("independent repeat", e.uncertain, "Repeat count")
            e.step("seven notes, one writer each", e.apart)
            e.step("restart and rebuild", e.read_back)
            e.step("control: a blind repeat", e.control)
            e.step("the vault's write log, and the overlap of the races", e.finish)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    if out:
        with out:
            json.dump({"version": version, "deadline": args.deadline, "parts": e.parts}, out, indent=1)
            out.write("\n")
    failed = any(p["problems"] for p in e.parts)
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="writers-home-") as home:
        os.environ["HOME"] = home
        main()
