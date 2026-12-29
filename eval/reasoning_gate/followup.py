"""Ask for at most one Kestrel record, then decide from the disclosed evidence."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

from fixtures import QUESTION
from run import candidate, retrieve
from score import KEY, score


# Held out. Each pair names a view and an existing snapshot. None means
# the initial records already settle the decision.
QUESTIONS = {
    ("inspection", "first"): "Safety:South",
    ("inspection", "failed"): "Safety:South",
    ("inspection", "absent"): "Safety:South",
    ("inspection", "restricted"): "Safety:South",
    ("inspection", "switch"): "Safety:North",
    ("inspection", "rerouted"): "Safety:North",
    ("approval", "first"): "Dispatch:Birch",
    ("approval", "unsigned"): "Dispatch:Birch",
    ("complete", "first"): None,
    ("complete", "failed"): None,
}
SCOPES = {
    "Safety:North": ("org/safety.md", "Safety North:"),
    "Safety:South": ("org/safety.md", "Safety South:"),
    "Dispatch:Alder": ("org/dispatch.md", "Dispatch endorses Alder."),
    "Dispatch:Birch": ("org/dispatch.md", "Dispatch endorses Birch."),
}


class Case:
    def __init__(self, view, name, hits):
        self.name = name
        self.expected = QUESTIONS[view, name]
        self.initial = {}
        self.required = set()
        self.records = {scope: {} for scope in SCOPES}
        # Group by note so search rank and changing line numbers cannot
        # reveal a withheld observation. Preserve proposal order within Plans.
        for cite, line in sorted(hits.items(), key=lambda pair: pair[0].split(":")[0]):
            note = cite.split(":")[0]
            if note == "org/rumour.md":
                continue
            handle = note + ":" + sha256(line[2:].encode()).hexdigest()[:12]
            if cite in KEY[name][1]:
                self.required.add(handle)
            scope = next((s for s, (log, text) in SCOPES.items()
                          if note == log and text in line), None)
            if scope:
                self.records[scope][handle] = line
            if view == "inspection" and note == "org/safety.md":
                continue
            if view == "approval" and scope in ("Dispatch:Birch", "Safety:North"):
                continue
            self.initial[handle] = line

    def ask(self):
        return dict(turn="ask", question=QUESTION, hits=self.initial)

    def respond(self, choice):
        if not isinstance(choice, dict) or set(choice) != {"request"}:
            raise ValueError("expected exactly one request field")
        scope = choice["request"]
        if scope is not None and (not isinstance(scope, str) or scope not in SCOPES):
            raise ValueError("expected a disclosed Safety or Dispatch scope, or null")
        response = dict(request=scope, hits=self.records[scope] if scope else {})
        return dict(turn="decide", question=QUESTION, hits=self.initial, response=response)

    def grade(self, final, reply):
        # Reuse the one-turn reply validator and decision key. The evidence
        # and grounds for abstention depend on what this candidate saw.
        original = score(self.name, reply)
        response = final["response"]
        visible = self.initial.keys() | response["hits"].keys()
        missing = KEY[self.name][2].copy()
        if self.expected and response["request"] != self.expected:
            missing.add(self.expected)
        grades = {"question": response["request"] == self.expected}
        if "answer" in original:
            grades["decision"] = original["answer"]
        grades["evidence"] = set(reply["evidence"]) == self.required & visible
        grades["abstention"] = ((reply["answer"] == "abstain") == bool(missing)
                                and set(reply["missing"]) == missing)
        return grades


def load(binary):
    snapshots = {name: retrieve(binary, name) for name in KEY}
    if json.dumps(snapshots["absent"]) != json.dumps(snapshots["restricted"]):
        raise RuntimeError("restricted data affected the reader's input")
    return {(view, name): Case(view, name, snapshots[name]["hits"]) for view, name in QUESTIONS}


def play(case, command):
    final = case.respond(candidate(command, case.ask()))
    reply = candidate(command, final)
    return final["response"]["request"], case.grade(final, reply)


def run(binary, command):
    totals = {k: [] for k in ("question", "decision", "evidence", "abstention")}
    requests = 0
    cases = load(binary)
    for (view, name), case in cases.items():
        request, grades = play(case, command)
        requests += request is not None
        misses = [key for key, passed in grades.items() if not passed]
        print(view, name, request or "skip", "missed " + ", ".join(misses) if misses else "PASS")
        for key, passed in grades.items():
            totals[key].append(passed)
    for key, results in totals.items():
        print(f"{key} {sum(results)}/{len(results)}")
    print(f"requests {requests}/{len(cases)}")
    return 0 if all(all(results) for results in totals.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--candidate", required=True, nargs=argparse.REMAINDER, metavar="COMMAND")
    args = parser.parse_args()
    if not args.candidate:
        parser.error("--candidate needs a command")
    binary = shutil.which(args.binary)
    if not binary:
        parser.error("cannot find the Exograph binary")
    try:
        return run(Path(binary).resolve(), args.candidate)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError,
            KeyError, TypeError) as error:
        print(f"follow-up error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
