#!/usr/bin/env python3
"""Stands in for `exograph` where a client starts `exograph serve --root ROOT --as WHO`.

ROOT is a JSON file that `run.py` names. A file of `recorded/` holds the calls of one case and
their responses, and a call that is not among them is an error. Only with EXOGRAPH_CASES_LIVE set,
as `run.py --binary` does, the file names a `binary` and a `root`: then that server is started, the
calls are passed on, and what it answered is written to `record`.

Either way the client sees `paging`. Its `size` cuts the answers of one `tool` into pages. With
`lost_after`, the page after that many is the last and stops short, with the first `kept` of the
items that are left (none, if it is not given): a search says `partial`, as one that stopped early
does, and links say `cut` (docs/CONTRACT.md 3.2). The recorded responses have this in them already,
and `uncut` keeps what the server said, to compare with. Python standard library only.
"""

import json
import os
import subprocess
import sys

LIVE = "EXOGRAPH_CASES_LIVE"
ITEMS = {"search": "hits", "links": "edges"}


def same(one, other):
    """As JSON: to Python `false` is 0 too."""
    return json.dumps(one, sort_keys=True) == json.dumps(other, sort_keys=True)


def key(tool, args):
    return tool + " " + json.dumps(args, sort_keys=True)


class Recorded:
    def __init__(self, source):
        self.rows = {key(r["tool"], r["args"]): r for r in source["responses"]}
        if len(self.rows) != len(source["responses"]):
            sys.exit("tool_server: the recording has two responses to one call")

    def call(self, tool, args):
        row = self.rows.get(key(tool, args))
        if row is None:
            raise LookupError("no recorded response for " + key(tool, args))
        return row["ok"], row["body"]

    def close(self):
        pass


class Live:
    def __init__(self, source):
        self.source, self.rows, self.said, self.last = source, {}, {}, 0
        self.proc = subprocess.Popen([source["binary"], "serve", "--root", source["root"], "--as", source["as"]],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "resolution-cases", "version": "1"}})
        self.send({"method": "notifications/initialized"})

    def send(self, message):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        self.proc.stdin.flush()

    def request(self, method, params):
        self.last += 1
        self.send({"id": self.last, "method": method, "params": params})
        for line in self.proc.stdout:
            answer = json.loads(line)
            if answer.get("id") == self.last and "method" not in answer:
                if "error" in answer:
                    raise RuntimeError(json.dumps(answer["error"]))
                return answer["result"]
        raise RuntimeError("the server ended")

    def ask(self, tool, args):
        result = self.request("tools/call", {"name": tool, "arguments": args})
        ok, body = not result.get("isError", False), result["structuredContent"]
        row = {"tool": tool, "args": args, "ok": ok, "body": body}
        if not same(self.said.setdefault(key(tool, args), row), row):   # a recording can hold only one of them
            raise RuntimeError("two different responses to " + key(tool, args))
        return ok, body

    def call(self, tool, args):
        paging = self.source.get("paging")
        ok, body = self.paged(paging, tool, args) if paging and paging["tool"] == tool else self.ask(tool, args)
        self.rows[key(tool, args)] = {"tool": tool, "args": args, "ok": ok, "body": body}
        return ok, body

    def paged(self, paging, tool, args):
        """One page of the whole answer, which is asked for each time."""
        first = {k: v for k, v in args.items() if k != "cursor"}
        ok, body = self.ask(tool, first)
        if not ok:
            return ok, body
        if body["more"]:
            raise RuntimeError("the whole answer has several pages already")
        field, page = ITEMS[tool], int(args.get("cursor", "page-1").split("-")[1])
        items, size = body[field], paging["size"]
        rest = items[(page - 1) * size:]
        body = dict(body, **{field: rest[:size]}, more=len(rest) > size)
        if body["more"]:
            body["cursor"] = "page-%d" % (page + 1)
        kept = paging.get("kept", 0)
        if page > paging.get("lost_after", page) and len(rest) > kept:   # else nothing is lost
            body = {k: v for k, v in dict(body, **{field: rest[:kept]}, more=False).items() if k != "cursor"}
            if tool == "search":
                body["partial"] = [{k: rest[kept]["loc"][k] for k in ("vault", "note")}]
            else:
                body["cut"] = True
        return ok, body

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)   # the client gives this process 30
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        with open(self.source["record"], "w", encoding="utf-8") as f:
            json.dump({"as": self.source["as"], "paging": self.source.get("paging"),
                       "responses": [self.rows[k] for k in sorted(self.rows)],
                       "uncut": [self.said[k] for k in sorted(self.said)] if self.source.get("paging") else []}, f)


def main():
    if len(sys.argv) != 6 or sys.argv[1] != "serve" or sys.argv[2] != "--root" or sys.argv[4] != "--as":
        sys.exit("tool_server: expected: serve --root FILE --as WHO")
    with open(sys.argv[3], encoding="utf-8") as f:
        source = json.load(f)
    if source["as"] != sys.argv[5]:   # what one caller was told is not for another
        sys.exit("tool_server: this is a session of %s, not of %s" % (source["as"], sys.argv[5]))
    server = Live(source) if os.environ.get(LIVE) else Recorded(source)
    try:
        for line in sys.stdin:
            message = json.loads(line)
            if "id" not in message:
                continue
            answer = {"jsonrpc": "2.0", "id": message["id"]}
            if message["method"] == "initialize":
                answer["result"] = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}},
                                    "serverInfo": {"name": "resolution-cases", "version": "1"}}
            else:
                try:
                    if message["method"] != "tools/call":
                        raise LookupError("no method " + message["method"])
                    ok, body = server.call(message["params"]["name"], message["params"]["arguments"])
                    answer["result"] = {"isError": not ok, "structuredContent": body,
                                        "content": [{"type": "text", "text": json.dumps(body)}]}
                except (LookupError, RuntimeError) as error:
                    answer["error"] = {"code": -32000, "message": str(error)}
            print(json.dumps(answer), flush=True)
    finally:
        server.close()


if __name__ == "__main__":
    main()
