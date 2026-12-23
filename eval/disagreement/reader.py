"""Read a timetable using only MCP and the ferry names supplied on stdin."""

import json
from pathlib import Path
import re
import sys
import threading


def position(row):
    loc = row["loc"]
    return loc["vault"], loc["note"], loc["lines"]


def classify(claims, previous):
    # Each fixture ferry has one sailing. Compare only literal departure times.
    times = {re.search(r"leaves at (\d\d:\d\d)\.", row["quote"])[1] for row in claims}
    if len(times) > 1:
        return "disputed"
    if not times:
        return "unknown"
    return "replaced" if any(row.get("superseded_by") for row in previous) else "current"


class Reader:
    def __init__(self, server):
        self.server = server
        self.calls = []
        self.notes = {}
        self.links = {}

    def call(self, tool, **args):
        ok, body, _ = self.server.call(tool, args)
        if not ok or body.get("more") or body.get("truncated") or body.get("cut"):
            raise RuntimeError(f"incomplete {tool} {args}: {body}")
        self.calls.append(dict(tool=tool, args=args, body=body))
        return body

    def read(self, vault, note):
        if (vault, note) not in self.notes:
            self.notes[vault, note] = self.call("read", vault=vault, note=note, verbosity="detailed")
        return self.notes[vault, note]

    def cite(self, hit):
        loc = hit["loc"]
        vault, note = loc["vault"], loc["note"]
        body = self.read(vault, note)
        line, = [row for row in body["lines"] if row["loc"] == loc]
        number = loc["lines"][0]
        quote = body["text"].splitlines()[number - 1]
        replaced = [item["by"] for item in body.get("superseded", []) if item["line"] == number]
        if (line != hit["line"] or hit["text"] != [quote]
                or hit.get("superseded_by") != line.get("superseded_by")
                or replaced != ([line["superseded_by"]] if line.get("superseded_by") else [])):
            raise ValueError(f"search and read disagree at {loc}")
        source, = line["sources"]
        radio = self.read(vault, source["target"])
        message, = [s for s in radio["text"].splitlines() if s.startswith(source["at"] + " ")]
        if (vault, note) not in self.links:
            body = self.call("links", vault=vault, note=note, kind=["relation"], direction="out")
            self.links[vault, note] = body.get("edges", [])
        edges = [edge for edge in self.links[vault, note] if edge["from"] == loc]
        return dict(line, quote=quote, source=radio["loc"], message=message,
                    edges=sorted(edges, key=lambda edge: edge["name"]))

    def answer(self, topic):
        args = dict(scope=["notes"], query=topic, verbosity="detailed")
        history = self.call("search", **args)["hits"]
        dated = self.call("search", **args, as_of="2026-11-04")["hits"]
        rows = sorted((self.cite(h) for h in history if "line_id" in h["loc"]), key=position)
        visible = sorted((self.cite(h) for h in dated if "line_id" in h["loc"]), key=position)
        previous = [row for row in rows if row not in visible]
        current = [row for row in visible if row["category"] != "endorsed"]
        reviews = [row for row in visible if row["category"] == "endorsed"]
        return dict(status=classify(current, previous), current=current, reviews=reviews,
                    previous=previous, history=[row["loc"] for row in rows])


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import mcp

    binary, root = sys.argv[1:]
    server = mcp.Server(binary, root, ["--as", "agent:reader", "--for", "person:dee"], check_shapes=True)
    timer = threading.Timer(60, server.proc.kill)
    timer.start()
    try:
        server.handshake()
        reader = Reader(server)
        answers = {topic: reader.answer(topic) for topic in json.load(sys.stdin)}
    finally:
        code = server.close()
        timer.cancel()
    if code or server.violations:
        raise RuntimeError(f"server exit {code}, contract violations {server.violations}")
    json.dump(dict(answers=answers, calls=reader.calls), sys.stdout)


if __name__ == "__main__":
    main()
