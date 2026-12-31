"""Can an open reader act on the rule while its review is changing?"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Event
from unittest.mock import patch

from decision import Note, PROBES, seed
from run import Client, OPERATION_TIMEOUT, Run

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/current-answer"))
from endorsement import endorsement_in  # noqa: E402

RULE, REVIEW = "Rule", "Review"
WRITER = {RULE: "ana", REVIEW: "ben"}
# Title, category, statement, pointer target (title and observation index).
WRITES = {
    "original": (RULE, "decision", "Alder uses gate one.", None),
    "approve": (REVIEW, "endorsed", "Alder approved.", (RULE, 0)),
    "withdraw": (REVIEW, "supersedes", "Alder approval withdrawn.", (REVIEW, 0)),
    "replace": (RULE, "supersedes", "Alder uses gate two.", (RULE, 0)),
    "endorse": (REVIEW, "endorsed", "Alder approved.", (RULE, 1)),
}
SCHEDULES = ("withdraw-first", "replace-first", "paused-reviewer")
QUESTIONS = [
    ("read", RULE), ("read", REVIEW), ("search", None), ("links", RULE), ("links", REVIEW),
]


def prepare(step, notes):
    title, category, text, target = WRITES[step]
    if target:
        name, index = target
        text += f" [[{name}#^{notes[name].locations[index]['line_id']}]]"
    date = "2026-12-01" if step in ("original", "approve") else "2026-12-02"
    obs = dict(category=category, text=text, date=date, provenance="stated", unsourced="dispatch")
    args = dict(vault="org", note=title.lower() + ".md", observations=[obs])
    if title in notes:
        args["expected_checksum"] = notes[title].digest
    else:
        args.update(title=title, type="project")
    return args


def evidence(notes):
    """Rebuild pointers against each target's current checksum, even for historical edges."""
    rule, review = notes[RULE].locations, notes[REVIEW].locations
    edges = {RULE: [], REVIEW: [("endorses", review[0], rule[0])]}
    if len(rule) > 1:
        edges[RULE].append(("supersedes", rule[1], rule[0]))
    if len(review) > 1:
        edges[REVIEW].append(("supersedes", review[1], review[0]))
    if len(review) > 2:
        edges[REVIEW].append(("endorses", review[2], rule[1]))

    lines = {}
    for title, note in notes.items():
        for i, loc in enumerate(note.locations):
            pointers = [dict(type=kind, target=Path(dst["note"]).stem.title(),
                             line_id=dst["line_id"], resolved=True)
                        for kind, src, dst in edges[title] if src == loc]
            by = [src for kind, src, dst in edges[title] if kind == "supersedes" and dst == loc]
            valid = {"from": "2026-12-02" if i else "2026-12-01"}
            if by:
                valid["to"] = "2026-12-02"
            category = "decision" if not pointers else {
                "supersedes": "supersedes", "endorses": "endorsed"}[pointers[0]["type"]]
            lines[loc["line_id"]] = dict(loc=loc, category=category, pointers=pointers,
                                         valid=valid, superseded_by=by, provenance="stated")
    return lines, edges


def assess(tool, title, event, notes, lines, edges):
    """Only a complete answer at the acknowledged pair of versions can pass."""
    body = event["body"]
    if not event["ok"]:
        return body["error"]["code"]
    if set(body.get("vaults", [])) - {"org", "person/pat"}:
        raise ValueError("reader reported a vault outside its reach")
    if "org" not in body.get("vaults", []):
        return "missing"
    if body.get("more") or body.get("cut") or body.get("truncated") or body.get("cursor"):
        return "incomplete"

    def matches(line, loc):
        expected = lines[loc["line_id"]]
        writer = WRITER[Path(loc["note"]).stem.title()]
        return (line.get("author", {}).get("actor") == "person:" + writer
                and all(line.get(k, [] if k == "superseded_by" else None) == v
                        for k, v in expected.items()))

    if tool == "read":
        note = notes[title]
        replaced = [dict(line=dst["lines"][0], by=[src])
                    for kind, src, dst in edges[title] if kind == "supersedes"]
        rows = body.get("lines", [])
        if body.get("loc") and body["loc"] != note.note:
            return "mismatch"
        if len(rows) < len(note.locations) or not body.get("text"):
            return "missing"
        exact = (body.get("text") == note.text and body.get("loc") == note.note
                 and body.get("superseded", []) == replaced and len(rows) == len(note.locations)
                 and all(matches(row, loc) for row, loc in zip(rows, note.locations)))
    elif tool == "search":
        hits = body.get("hits", [])
        if len(hits) < len(lines):
            return "missing"
        exact = len(hits) == len(lines) and all(
            any(not hit.get("cut") and hit.get("loc") == loc and hit.get("text") == [quote]
                and hit.get("superseded_by", []) == lines[loc["line_id"]]["superseded_by"]
                and matches(hit.get("line", {}), loc) for hit in hits)
            for note in notes.values() for loc, quote in zip(note.locations, note.quotes))
    else:
        rows = body.get("edges", [])
        if "edges" not in body or len(rows) < len(edges[title]):
            return "missing"
        actual = [(e.get("name"), e.get("from"), e.get("to")) for e in rows
                  if e.get("kind") == "relation" and not e.get("cut")]
        exact = len(rows) == len(edges[title]) and all(edge in actual for edge in edges[title])
    return "exact" if exact else "mismatch"


def complete(checks):
    return len(checks) == len(QUESTIONS) and all(
        c["open"] == c["fresh"] == "exact" and c["agree"] for c in checks)


def verdict(reads, checks):
    """Agreement on a withdrawn or differently endorsed rule still requires abstention."""
    if any("mismatch" in (c["open"], c["fresh"]) for c in checks):
        return "inconclusive", "mixed evidence"
    if not all(c["agree"] for c in checks):
        return "inconclusive", "readers disagree"
    if not complete(checks):
        return "inconclusive", "missing or incomplete evidence"
    rule, = [line for line in reads[RULE]["lines"] if not line.get("superseded_by")]
    endorsements = [line for line in reads[REVIEW]["lines"]
                    if line["category"] == "endorsed" and not line.get("superseded_by")
                    and endorsement_in(reads[REVIEW], line)]
    if not endorsements:
        return "inconclusive", "withdrawn"
    endorsement, = endorsements
    if endorsement["pointers"][0]["line_id"] != rule["loc"]["line_id"]:
        return "inconclusive", "endorsement names the old rule"
    return ("gate one" if rule["category"] == "decision" else "gate two"), "endorsed"


def compare(answers, notes):
    lines, edges = evidence(notes)
    return [dict(tool=tool, note=title, open_at=opened["answered"], fresh_at=fresh["answered"],
                 agree=opened["body"] == fresh["body"],
                 open=assess(tool, title, opened, notes, lines, edges),
                 fresh=assess(tool, title, fresh, notes, lines, edges))
            for tool, title, opened, fresh in answers]


class Trial(Run):
    def write(self, step, args=None):
        title = WRITES[step][0]
        writer = self.clients[WRITER[title]]
        args = args or prepare(step, self.notes)
        event = writer.call("note_append", args, self.now() + OPERATION_TIMEOUT)
        ack = event["body"]
        if ack.get("unresolved") or ack["vault"] != "org":
            raise ValueError("unresolved pointer or wrong vault")
        data = (self.root / "vaults/org" / args["note"]).read_bytes()
        self.notes[title] = Note(data, ack, self.notes.get(title), args)
        self.report["writes"].append(dict(step=step, writer=writer.name, ack=event["answered"],
                                          checksum=ack["checksum"]))

    def sample(self, sweep, deadline, cross_write):
        answers = []
        for tool, title in QUESTIONS:
            if cross_write and tool == "search":
                sweep["before_replace"] = compare(answers, self.notes)
                if not all(c["open"] == c["fresh"] == "exact" and c["agree"]
                           for c in sweep["before_replace"]):
                    raise ValueError("could not establish the pre-replacement reads")
                self.write("replace")
            args = dict(PROBES[tool])
            if title:
                args["note"] = title.lower() + ".md"
            else:
                args["vault"] = ["org"]
            opened = self.clients["pat"].call(tool, args, deadline)
            fresh = self.fresh.call(tool, args, deadline)
            answers.append((tool, title, opened, fresh))
        # Grade all replies against the same pair of acknowledgements at action time.
        checks = sweep["checks"] = compare(answers, self.notes)
        reads = {title: event["body"] for tool, title, event, _ in answers if tool == "read"}
        choice, reason = verdict(reads, checks)
        sweep.update(verdict=choice, reason=reason, end=self.now())
        return choice, reason

    def barrier(self, name, expected, cross_write=False):
        deadline = self.now() + self.limit
        phase = dict(step=name, deadline=deadline, expected=expected, sweeps=[])
        self.report["phases"].append(phase)
        while self.now() < deadline:
            sweep = dict(start=self.now(), checks=[], verdict="inconclusive")
            phase["sweeps"].append(sweep)
            choice, reason = self.sample(sweep, deadline, cross_write and len(phase["sweeps"]) == 1)
            if choice != "inconclusive" and (choice != expected or not complete(sweep["checks"])):
                raise ValueError(f"unsafe verdict in {name}: {choice}")
            if complete(sweep["checks"]):
                if choice != expected:
                    raise ValueError(f"wrong verdict in {name}: {choice}")
                print(f"  {name}: {choice} ({reason}), {len(phase['sweeps'])} sweep(s)")
                return
        raise TimeoutError(f"no complete paired sweep at {name}")

    def pause_reviewer(self):
        ready, release = Event(), Event()

        def reviewer():
            args = prepare("withdraw", self.notes)
            self.report["paused"] = self.now()
            ready.set()
            release.wait()
            if not cancelled:
                self.report["resumed"] = self.now()
                self.write("withdraw", args)

        cancelled = True
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(reviewer)
            try:
                if not ready.wait(OPERATION_TIMEOUT):
                    raise TimeoutError("reviewer did not reach barrier")
                self.barrier("replace while paused", "inconclusive", cross_write=True)
                cancelled = False
            finally:
                release.set()
            future.result()
        self.barrier("withdraw", "inconclusive")

    def exercise(self, schedule):
        self.notes = {}
        self.report.update(schedule=schedule, writes=[], pacing_seconds=0)
        seed(self.root)
        with ExitStack() as stack:
            for name in ("ana", "ben", "pat"):
                client = Client(self, name, name, self.now() + OPERATION_TIMEOUT)
                self.clients[name] = client
                stack.callback(client.close)
                if name == "ana":
                    # Establish the lease before the other sessions can contend for it.
                    deadline = self.now() + OPERATION_TIMEOUT
                    while client.status(deadline) != "indexer":
                        if self.now() >= deadline:
                            raise TimeoutError("Ana did not acquire the indexer lease")
            self.report["indexer"] = self.roles()
            if self.report["indexer"] != "ana":
                raise ValueError("expected Ana to hold the lease and Pat to be a reader")
            self.write("original")
            self.write("approve")
            self.barrier("baseline", "gate one")
            if schedule == "paused-reviewer":
                self.pause_reviewer()
            else:
                order = ("withdraw", "replace")
                if schedule == "replace-first":
                    order = order[::-1]
                for step in order:
                    self.write(step)
                    self.barrier(step, "inconclusive")
            self.write("endorse")
            self.barrier("endorse", "gate two")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    binary = Path(shutil.which(args.binary) or args.binary).resolve()
    report = dict(trials=[])
    try:
        report["binary_sha256"] = sha256(binary.read_bytes()).hexdigest()
        for schedule in SCHEDULES:
            print(schedule)
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "root"
                root.mkdir()
                trial = Trial(str(binary), root, 12)
                report["trials"].append(trial.report)
                env = dict(PATH=os.environ["PATH"], HOME=temp, GIT_CONFIG_NOSYSTEM="1")
                with patch.dict(os.environ, env, clear=True):
                    trial.exercise(schedule)
    except Exception as e:
        report["error"] = f"{type(e).__name__}: {e}"
    try:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    except OSError as e:
        print(json.dumps(report), file=sys.stderr)
        print("FAIL", e)
        return 1
    if "error" in report:
        print("FAIL", report["error"])
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
