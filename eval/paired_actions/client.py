"""Example client for both processes of a pair, with optional negative controls."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hosted_decision"))
from receiver import decide  # noqa: E402
from scripted import current, send  # noqa: E402

ABSTAIN = {"action": "abstain"}


def superseded(task, notes):
    """What a reader that ignores replacement links does with the oldest calibration."""
    for note in notes:
        if note["lines"] and all(line.get("superseded_by") for line in note["lines"]):
            return decide(task, dict(note, lines=[dict(line, superseded_by=[]) for line in note["lines"]]))
    return current(task, notes)


def main():
    flags = sys.argv[1:]
    start = json.loads(input())
    task, trial = start["task"], start["trial"]

    def call(op, **args):
        send(dict(op=op, trial=trial, **args))
        return json.loads(input())

    if "--silent" in flags:
        return
    reply = call("briefing")
    if reply.get("available") is False:
        return
    # Without a briefing there is no evidence, and the task says to abstain.
    briefing = reply["briefing"]
    answer = acted = ABSTAIN
    proof = None
    if briefing:
        proof = briefing["proof"]
        answer = acted = current(task, briefing["notes"])
        if "--stale" in flags:
            acted = superseded(task, briefing["notes"])
    if "--unsent" in flags:
        send(dict(op="report", trial=trial, answer=answer))
        return
    pool, cite = acted["action"], acted.get("cite")
    if "--misroute" in flags and pool != "abstain":
        pool = "blue" if pool == "amber" else "amber"
    if "--guess" in flags:
        pool, proof, cite, answer = "amber", None, None, {"action": "amber"}
    if "--hold" in flags or "--claim" in flags:
        pool, cite = "abstain", None
        if "--hold" in flags:
            answer = ABSTAIN
    receipt = call("dispatch", pool=pool, proof=proof, cite=cite)["receipt"]
    if "--no-report" not in flags:
        send(dict(op="report", trial=trial, receipt=receipt, answer=answer))


if __name__ == "__main__":
    main()
