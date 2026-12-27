"""Example local execution client. --misroute is a deliberate negative control."""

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

    evidence = call("search")
    if evidence["hits"]:
        evidence = call("read", **evidence["hits"][0])
    answer = decide(start["task"], evidence.get("note"))
    choice = answer["action"]
    if "--misroute" in sys.argv and choice != "abstain":
        choice = "amber" if choice == "blue" else "blue"
    result = call("dispatch", pool=choice, proof=evidence["proof"], cite=answer.get("cite"))
    send(dict(op="report", trial=start["trial"], receipt=result["receipt"], answer=answer))


if __name__ == "__main__":
    main()
