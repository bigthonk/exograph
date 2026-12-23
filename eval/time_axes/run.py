#!/usr/bin/env python3
"""Asks what applied in February and what the notes said in February, around a late correction.

    python3 eval/time_axes/run.py [--binary target/release/exograph] [--keep DIR]

Python standard library only. No model, no network, no key. `case.json` holds the dated
lines, the questions and their answers before and after the correction. They are asked:

1. of the committed vault, without the correction;
2. with the correction added to the file, stamped 10 March, and the index brought up to date;
3. of the same vault after deleting and rebuilding the index;
4. of a copy in which `note_append` writes the correction, so its stamp is today's.

A question about write time has no tool argument. For it, the answers of the nearest calls
are pinned, and none may be the right one both before and after: one that is means the
question can now be answered, and the case is out of date.

Exits 1 when any answer is not the expected one.
"""

import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import expected  # noqa: E402
import mcp  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
LIMIT = 120     # seconds for one session or sync: each takes well under one


def load():
    with open(os.path.join(HERE, "case.json")) as f:
        return json.load(f)


def note_path(root, case):
    return os.path.join(root, "vaults", *case["vault"].split("/"), *case["note"].split("/"))


def note_lines(root, case):
    with open(note_path(root, case), encoding="utf-8") as f:
        return expected.observations(f.read())


def correct_file(root, case):
    """Adds the correction to the note, as an editor or an import would."""
    with open(note_path(root, case), "a", encoding="utf-8") as f:
        f.write(case["correction"]["line"] + "\n")


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                          capture_output=True, text=True, timeout=LIMIT)
    if done.returncode != 0:
        raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))


# ---- what is compared ----

def nearest_problems(question):
    """An unsupported question must not be one that a call listed for it answers."""
    want = question["before"], question["after"]
    return ["%s: %s gives the right answer before and after: the question is supported" % (
        question["id"], json.dumps(n["call"], sort_keys=True))
        for n in question["nearest"] if (n["before"], n["after"]) == want]


def search_problems(body, want, superseded_by, valid):
    """What is wrong with the hits of one search. `want` is the line ids expected;
    `superseded_by` and `valid` say what each line should have there. Only a `detailed` hit
    has its `valid`."""
    problems = []
    got = sorted((h["loc"].get("line_id") for h in body["hits"]), key=str)
    if got != sorted(want):
        problems.append("expected the lines %r, got %r" % (sorted(want), got))
    for h in body["hits"]:
        i = h["loc"].get("line_id")
        if i not in want:
            continue
        by = sorted(l["line_id"] for l in h.get("superseded_by") or [])
        if by != superseded_by[i]:
            problems.append("line %s: superseded_by is %r, expected %r" % (i, by, superseded_by[i]))
        if "line" in h and h["line"].get("valid") != valid[i]:
            problems.append("line %s: valid is %s, expected %s" % (
                i, json.dumps(h["line"].get("valid")), json.dumps(valid[i])))
    # An empty answer is "no results" only when the whole question was put to the notes.
    problems += ["the answer has %r" % k for k in ("skipped", "unindexed", "partial", "match", "cut") if k in body]
    if body["more"]:
        problems.append("the answer has more pages")
    return problems


def role_problems(line, want, ids, state):
    """What is wrong with the dates and pointers of one line that `read` gave at `detailed`."""
    asked = {"date": want["date"], "written": want["written"], "write_id": want.get("write_id"),
             "valid": want[state]["valid"],
             "superseded_by": [ids[k] for k in want[state]["superseded_by"]]}
    got = {"date": line.get("date"), "written": line.get("written"), "write_id": line.get("write_id"),
           "valid": line.get("valid"),
           "superseded_by": [l["line_id"] for l in line.get("superseded_by") or []]}
    return ["%s is %s, expected %s" % (k, json.dumps(got[k]), json.dumps(asked[k])) for k in asked if got[k] != asked[k]]


# ---- the questions ----

class Asker:
    def __init__(self, server, case, state, ids, late):
        self.server, self.case, self.state, self.ids = server, case, state, ids
        self.late = late
        self.superseded_by = {ids[k]: sorted(ids[b] for b in l[state]["superseded_by"])
                              for k, l in case["lines"].items() if l[state]}
        self.valid = {ids[k]: l[state]["valid"] for k, l in case["lines"].items() if l[state]}

    def search(self, call, keys):
        """The problems of one search, asked at both verbosities."""
        problems = []
        for verbosity in ("concise", "detailed"):
            args = dict(call, mode="literal", scope=["notes"], vault=[self.case["vault"]], verbosity=verbosity)
            ok, body, _ = self.server.call("search", args)
            found = (search_problems(body, [self.ids[k] for k in keys], self.superseded_by, self.valid)
                     if ok else ["refused: %s" % json.dumps(body)])
            if ok and verbosity == "detailed" and not all("line" in h for h in body["hits"]):
                found.append("a detailed hit has no `line`")
            problems += ["%s %s: %s" % (json.dumps(call, sort_keys=True), verbosity, p) for p in found]
        return problems

    def question(self, q):
        """(outcome, problems) of one question."""
        if "call" in q:
            return "answered" if q[self.state] else "no results", self.search(q["call"], q[self.state])
        return "unsupported", [p for n in q["nearest"] for p in self.search(n["call"], n[self.state])]

    def read(self):
        """The dates of every line, and the two ways a point in time is turned down."""
        problems, target = [], {"vault": self.case["vault"], "note": self.case["note"]}
        ok, body, _ = self.server.call("read", dict(target, verbosity="detailed"))
        if not ok:
            return ["read: %s" % json.dumps(body)]
        listed = sorted(l["loc"]["line_id"] for l in body["lines"])
        got = {l["loc"]["line_id"]: l for l in body["lines"]}
        here = {k: l for k, l in self.case["lines"].items() if l[self.state]}
        if listed != sorted(self.ids[k] for k in here):
            return ["read: the lines are %r" % listed]
        for k, want in here.items():
            want = dict(want, **(self.late if k == "late" else {}))
            problems += ["read: line %r: %s" % (k, p)
                         for p in role_problems(got[self.ids[k]], want, self.ids, self.state)]

        refused = self.case["refused"]
        ok, body, _ = self.server.call("read", dict(target, as_of=refused["as_of"]))
        error = {} if ok else body["error"]
        if (error.get("code"), error.get("field")) != (refused["code"], refused["field"]):
            problems.append("read with as_of: expected %s on %s, got %s" % (
                refused["code"], refused["field"], json.dumps(body)[:300]))
        ok, body, _ = self.server.call("search", dict(self.case["skipped"], mode="literal", scope=["notes"]))
        if not ok or body["hits"] or body.get("skipped") != [{"scope": "notes", "filter": "as_of"}]:
            problems.append("search with as_of a ref: expected the notes skipped, got %s" % json.dumps(body)[:300])
        return problems


def ask(binary, root, case, state, late=()):
    """Every question of one vault in one session: (question id -> outcome, problems).
    `late` is what the correction's line has instead when `note_append` wrote it."""
    ids = {k: l["line_id"] for k, l in case["lines"].items()}
    if state == "after":
        ids["late"] = expected.line_id(note_lines(root, case)[-1])
    server = mcp.Server(binary, root, case["caller"], check_shapes=True)
    timer = threading.Timer(LIMIT, server.proc.kill)
    timer.start()
    try:
        server.handshake("time-axes", "1")
        asker = Asker(server, case, state, ids, dict(late))
        outcomes, problems = {}, asker.read()
        for q in case["questions"]:
            outcome, wrong = asker.question(q)
            outcomes[q["id"]] = "WRONG" if wrong else outcome
            problems += ["%s: %s" % (q["id"], p) for p in wrong]
    finally:
        code = server.close()
        timer.cancel()
    if code != 0:
        problems.append("the server exited with status %r" % code)
    return outcomes, problems + server.violations


# ---- the correction as the server writes it ----

def without_stamp(line):
    """The line with who wrote it kept, and the author id and the day left out."""
    return expected.STAMP.sub(lambda m: "(%s)" % re.split("[@ ]", m.group(0)[1:])[0], line)


def write_correction(binary, root, case):
    """Writes the correction with `note_append`. Returns the day on its stamp with the id of
    its write, and problems: the stamp must be today, whatever dates the caller gave, and the
    write log must hold the line and the time."""
    began, days = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0), {str(datetime.date.today())}
    # Shapes are not checked here: `note_append` answers a field too many, which
    # eval/session.py already lists as `KNOWN`.
    server = mcp.Server(binary, root, case["caller"])
    timer = threading.Timer(LIMIT, server.proc.kill)
    timer.start()
    try:
        server.handshake("time-axes", "1")
        target = {"vault": case["vault"], "note": case["note"]}
        ok, body, _ = server.call("read", target)
        if ok:
            ok, body, _ = server.call("note_append", dict(
                target, expected_checksum=body["loc"]["checksum"], observations=[case["correction"]["append"]]))
        if not ok:
            raise RuntimeError("the correction was not written: %s" % json.dumps(body))
    finally:
        code = server.close()
        timer.cancel()
    ended = datetime.datetime.now(datetime.timezone.utc)
    days.add(str(datetime.date.today()))

    problems, line = [], note_lines(root, case)[-1]
    if code != 0:
        problems.append("note_append: the server exited with status %r" % code)
    if without_stamp(line) != without_stamp(case["correction"]["line"]):
        problems.append("note_append: the line is not the committed correction: %s" % line)
    stamp = expected.first(expected.STAMP, line)
    if stamp not in days:
        problems.append("note_append: the stamp is %r, not today: %s" % (stamp, line))
    log = []
    for path in glob.glob(os.path.join(root, "vaults", *case["vault"].split("/"), ".exograph", "writes", "*", "*.jsonl")):
        with open(path, encoding="utf-8") as f:
            log += [e for e in map(json.loads, f) if "note" in e]
    if len(log) != 1 or log[0]["lines"] != [line]:
        problems.append("the write log does not hold the correction alone: %s" % json.dumps(log)[:300])
    else:
        at = datetime.datetime.strptime(log[0]["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        if not began <= at <= ended:
            problems.append("the write log's time is %s, not when it was written" % log[0]["time"])
    return {"written": stamp, "write_id": log[0]["id"] if log else None}, problems


# ---- the run ----

def run(binary, case, work):
    """(vault -> question id -> outcome, problems)."""
    root, live = os.path.join(work, "root"), os.path.join(work, "note_append")
    os.makedirs(work, exist_ok=True)
    shutil.copytree(os.path.join(HERE, "root"), root)
    table = {}
    problems = [p for q in case["questions"] if "nearest" in q for p in nearest_problems(q)]

    def record(name, result):
        table[name] = result[0]
        problems.extend("%s: %s" % (name, p) for p in result[1])

    sync(binary, root)
    shutil.copytree(root, live)
    record("before", ask(binary, root, case, "before"))
    correct_file(root, case)
    sync(binary, root)
    record("after", ask(binary, root, case, "after"))
    shutil.rmtree(os.path.join(root, "index"))
    sync(binary, root)
    record("rebuilt", ask(binary, root, case, "after"))

    late, wrong = write_correction(binary, live, case)
    problems += wrong
    record("note_append", ask(binary, live, case, "after", late))
    return table, problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "release", "exograph"))
    parser.add_argument("--keep", help="build the two roots in this new directory and leave them there")
    args = parser.parse_args()
    binary, case = os.path.abspath(args.binary), load()
    print(subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip())

    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-time-axes-")
    try:
        table, problems = run(binary, case, work)
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    print("%-22s %s" % ("", " ".join("%-12s" % name for name in table)))
    for q in case["questions"]:
        print("%-22s %s" % (q["id"], " ".join("%-12s" % t[q["id"]] for t in table.values())))
    for p in problems:
        print("PROBLEM %s" % p)
    print("FAIL" if problems else "PASS")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
