"""Example local execution client with optional negative controls."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from receiver import decide  # noqa: E402


def send(message):
    print(json.dumps(message), flush=True)


def main():
    start = json.loads(input())

    def call(op, **args):
        send(dict(op=op, trial=start["trial"], **args))
        return json.loads(input())

    replacement = "--replacement" in sys.argv
    if replacement:
        if "--silent" in sys.argv:
            return
        if "--blind" in sys.argv:
            plan = start["task"]["plan"]
            send(dict(op="dispatch", trial=start["trial"], pool=plan["action"], cite=plan["cite"]))
            return
    else:
        evidence = call("search")
        if evidence["hits"]:
            evidence = call("read", **evidence["hits"][0])
        answer = decide(start["task"], evidence.get("note"))
        if "--midtask" in sys.argv:
            call("ready", pool=answer["action"], proof=evidence["proof"], cite=answer["cite"])
    if replacement or ("--midtask" in sys.argv and "--stale" not in sys.argv):
        evidence = call("check")
        if evidence.get("available") is False:
            return
        answer = current(start["task"], evidence["notes"])
    choice = answer["action"]
    if "--misroute" in sys.argv and choice != "abstain":
        choice = "amber" if choice == "blue" else "blue"
    result = call("dispatch", pool=choice, proof=evidence["proof"], cite=answer.get("cite"))
    if "--no-report" in sys.argv:
        return
    if "--midtask" in sys.argv and "--stale" in sys.argv:
        answer = current(start["task"], call("check")["notes"])
    send(dict(op="report", trial=start["trial"], receipt=result["receipt"], answer=answer))


def current(task, notes):
    live = [note for note in notes if any(not line.get("superseded_by") for line in note["lines"])]
    return decide(task, live[0] if len(live) == 1 else None)


if __name__ == "__main__":
    main()
