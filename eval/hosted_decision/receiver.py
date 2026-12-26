"""One scripted worker. Its only inputs are a task and one MCP connection on stdin."""

import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/hosted-smoke"))
from mcp_http import Client, Endpoint  # noqa: E402


def decide(task, note):
    """Use only a unique live observation. Interpolate between the two probe sizes."""
    abstain = {"action": "abstain"}
    if not task["jobs"] or not note:
        return abstain
    live = [line for line in note["lines"] if not line.get("superseded_by")]
    if len(live) != 1:
        return abstain
    loc = live[0]["loc"]
    text = note["text"].splitlines()[loc["lines"][0] - 1]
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


if __name__ == "__main__":
    request = json.load(sys.stdin)
    worker = Client("B", Endpoint(**request["endpoint"], tls=None), request["token"], 40)
    worker.initialize()
    try:
        print(json.dumps(receive(worker, request["task"])))
    finally:
        worker.close()
