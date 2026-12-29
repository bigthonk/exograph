"""Plan a handoff or dispatch, optionally submitting the inherited destination."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scripted import current, send  # noqa: E402


def main():
    start = json.loads(input())
    task, trial = start["task"], start["trial"]
    if "--blind" in sys.argv:
        plan = task["plan"]
        send(dict(op="dispatch", trial=trial, pool=plan["action"], cite=plan["cite"]))
        return
    send(dict(op="check", trial=trial))
    evidence = json.loads(input())
    if evidence.get("available") is False:
        return
    notes = evidence["notes"]
    answer = current(task, notes)
    cite = answer.get("cite")
    if "--plan" in sys.argv:
        send(dict(op="ready", trial=trial, pool=answer["action"], proof=evidence["proof"], cite=cite))
        input()  # Wait for the observer to retire this client.
        return
    if answer["action"] == "abstain":
        live = [line["loc"] for note in notes for line in note["lines"] if not line.get("superseded_by")]
        cite = sorted(f"{loc['vault']}/{loc['note']}#^{loc['line_id']}" for loc in live)
    pool = task["plan"]["action"] if "--stale" in sys.argv else answer["action"]
    send(dict(op="dispatch", trial=trial, pool=pool, proof=evidence["proof"], cite=cite))
    reply = json.loads(input())
    if "--no-report" not in sys.argv:
        send(dict(op="report", trial=trial, receipt=reply["receipt"], answer=answer))


if __name__ == "__main__":
    main()
