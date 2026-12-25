#!/usr/bin/env python3
"""Stands between a client and one MCP server over stdio and writes down what passed.

    python3 tap.py <log.jsonl> <server name> --calls 30 [--hide TOOL]... -- <command> [args...]

Whatever the client is, the log has the same form: who connected, which tools it was
given, and each call with its answer and times. The two rules that have to be equal for
every client are applied here and not by the clients: `--hide` takes a tool away, and
after `--calls` calls each further one is refused. All else passes unchanged.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time


class Tap:
    def __init__(self, log, server, child, out, calls, hide):
        # A client that starts the server again goes on with what is left.
        with open(log, "a+", encoding="utf-8") as before:
            before.seek(0)
            self.left = calls - sum(json.loads(line)["kind"] == "asked" for line in before)
        self.log, self.server, self.child, self.out, self.hide = open(log, "a", encoding="utf-8"), server, child, out, set(hide)
        self.asked, self.client = {}, None
        self.lock = threading.Lock()

    def note(self, kind, **what):
        self.log.write(json.dumps(dict(what, kind=kind, server=self.server, at=time.time(), run=os.getpid())) + "\n")
        self.log.flush()

    def send(self, frame):
        self.out.write(json.dumps(frame, ensure_ascii=False).encode() + b"\n")
        self.out.flush()

    def from_client(self, line):
        """One line of the client. True when the server should have it."""
        try:
            frame = json.loads(line)
            method, params = frame.get("method"), frame.get("params") or {}
        except (ValueError, AttributeError):
            return True
        with self.lock:
            # Up to protocol 2025-11-25 a client names itself in `initialize`, since 2026-07-28 in every request.
            meta = params.get("_meta") or {}
            who = params.get("clientInfo") or meta.get("io.modelcontextprotocol/clientInfo")
            if who and method != "server/discover":
                said = {"name": who.get("name"), "version": who.get("version"),
                        "protocol": params.get("protocolVersion") or meta.get("io.modelcontextprotocol/protocolVersion")}
                if said != self.client:
                    self.client = said
                    self.note("client", **said)
            if "id" not in frame or method not in ("tools/list", "tools/call"):
                return True
            key = json.dumps(frame["id"])
            name = params.get("name") if method == "tools/call" else None
            self.asked[key] = name
            if name is None:
                return True
            self.note("asked", id=key, tool=name, args=params.get("arguments") or {})
            refusal = None
            if name in self.hide:
                refusal = "There is no tool of that name."
            elif self.left <= 0:
                refusal = "The limit of tool calls for this session is reached."
            self.left -= 1
            if refusal is None:
                return True
            self.asked.pop(key)
            self.note("answered", id=key, text=refusal, error="hidden" if name in self.hide else "limit")
            self.send({"jsonrpc": "2.0", "id": frame["id"],
                       "result": {"content": [{"type": "text", "text": refusal}], "isError": True}})
            return False

    def from_server(self, line):
        """One line of the server, as the client should have it."""
        try:
            frame = json.loads(line)
            key = json.dumps(frame["id"])
        except (ValueError, TypeError, KeyError):
            return line
        with self.lock:
            if "method" in frame or key not in self.asked:
                return line
            tool, result = self.asked.pop(key), frame.get("result")
            if tool is None:
                if result is None:
                    return line
                result["tools"] = [t for t in result["tools"] if t["name"] not in self.hide]
                self.note("offered", tools=[t["name"] for t in result["tools"]])
                return json.dumps(frame, ensure_ascii=False).encode() + b"\n"
            if result is None:
                self.note("answered", id=key, text=json.dumps(frame.get("error")), error="protocol")
            else:
                said = "\n".join(c.get("text", "") for c in result.get("content") or [])
                self.note("answered", id=key, text=said, error="tool" if result.get("isError") else None)
            return line


def main():
    cut = sys.argv.index("--") if "--" in sys.argv else len(sys.argv)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("log")
    parser.add_argument("server")
    parser.add_argument("--calls", type=int, required=True)
    parser.add_argument("--hide", action="append", default=[])
    a = parser.parse_args(sys.argv[1:cut])
    child = subprocess.Popen(sys.argv[cut + 1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    tap = Tap(a.log, a.server, child, sys.stdout.buffer, a.calls, a.hide)

    def pump():
        for line in child.stdout:
            line = tap.from_server(line)
            with tap.lock:
                tap.out.write(line)
                tap.out.flush()
        os._exit(child.wait())      # a server that ends ends the connection, also while the client is silent

    back = threading.Thread(target=pump)
    back.start()
    for line in sys.stdin.buffer:
        if tap.from_client(line):
            child.stdin.write(line)
            child.stdin.flush()
    child.stdin.close()
    back.join()


if __name__ == "__main__":
    main()
