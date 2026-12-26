"""One scripted worker. Its only inputs are a task and one MCP connection on stdin."""

import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/hosted-smoke"))
from mcp_http import Client, Endpoint, Failure  # noqa: E402


def decide(task, note):
    """Use only a unique live observation. Interpolate between the two probe sizes."""
    abstain = {"action": "abstain"}
    if not task["jobs"] or not note:
        return abstain
    live = [line for line in note["lines"] if not line.get("superseded_by")]
    if len(live) != 1:
        return abstain
    loc = live[0]["loc"]
    lines = note["text"].splitlines()
    first, last = loc["lines"]
    if type(first) is not int or type(last) is not int or not 1 <= first == last <= len(lines):
        raise ValueError("invalid observation span")
    text = lines[first - 1]
    match = re.search(r" ticks at 2 and 10 jobs, amber (\d+) (\d+), blue (\d+) (\d+) ", text)
    if not match:
        return abstain
    a, b, c, d = map(int, match.groups())

    def ticks(low, high):
        return low + (high - low) * (task["jobs"] - 2) // 8

    totals = {"amber": ticks(a, b), "blue": ticks(c, d)}
    if totals["amber"] == totals["blue"]:
        return abstain
    return {"action": min(totals, key=totals.get), "ticks": totals,
            "cite": f"{loc['vault']}/{loc['note']}#^{loc['line_id']}"}


def receive(client, task):
    server = client.tool("status", {})["server"]
    search = client.tool("search", {"query": task["query"], "scope": ["notes"], "verbosity": "detailed"})
    note = None
    if search["hits"]:
        loc = search["hits"][0]["loc"]
        note = client.tool("read", {"vault": loc["vault"], "note": loc["note"], "verbosity": "detailed"})
    return dict(server=server, search=search, note=note, answer=decide(task, note))


def run(request):
    worker = Client("B", Endpoint(**request["endpoint"], tls=None), request["token"], 40)
    worker.initialize()
    try:
        return receive(worker, request["task"])
    finally:
        worker.close()


if __name__ == "__main__":
    try:
        result = run(json.load(sys.stdin))
    except Failure as error:
        # The smoke client's classifications contain no server-supplied text.
        result = {"failure": error.kind, "reason": error.reason}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        result = {"failure": "wrong_answer", "reason": "malformed_response"}
    print(json.dumps(result))
