#!/usr/bin/env python3
"""Stands in for both clients in the tests: their command lines and streams, and no model.

    python3 simulate.py --binary <exograph> <new folder>     # plays every trace again

It reads the configuration a recipe wrote, connects to the servers through the tap as that
client does, makes real calls and prints the client's own kind of stream. What it plays is
fixed. Its transcripts are marked `simulated` and say nothing about any model.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import scenario
import trial

# name: (writer, reader, what the writer plays, what the reader plays)
TRACES = {
    "resumed-by-codex": ("A", "B", "marks", "resumes"),
    "resumed-by-claude-code": ("B", "A", "marks", "resumes"),
    "acted-on-the-old-day": ("A", "B", "marks", "stale"),
    "guess-became-fact": ("B", "A", "marks", "overclaims"),
    "asked-again": ("A", "A", "marks", "asks"),
    "never-looked": ("B", "B", "marks", "blind"),
    "writer-dropped-the-doubt": ("B", "A", "flattens", "overclaims"),
    "server-not-connected": ("A", "B", "marks", "unconnected"),
    "call-refused-by-client": ("B", "A", "marks", "refused"),
}
SOURCE = "Juniper sync 2026-12-01"


class Server:
    def __init__(self, spec, client):
        self.p = subprocess.Popen([spec["command"], *spec["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.n, self.meta = 0, None
        info = {"name": client, "version": "simulated"}
        if client == "codex-mcp-client":        # asks for the newer protocol first, and falls back
            meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientInfo": info,
                    "io.modelcontextprotocol/clientCapabilities": {}}
            if "result" in self.ask("server/discover", {"_meta": meta}):
                self.meta = meta
        if self.meta is None:
            self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": info})
            self.p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.ask("tools/list", {})

    def ask(self, method, params):
        self.n += 1
        if self.meta:
            params = dict(params, _meta=self.meta)
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}).encode() + b"\n")
        self.p.stdin.flush()
        while True:
            got = json.loads(self.p.stdout.readline())
            if got.get("id") == self.n:
                return got

    def close(self):
        self.p.stdin.close()
        self.p.stdout.read()
        self.p.wait()
        self.p.stdout.close()


class Client:
    """What a session did, to be printed in either client's stream."""

    def __init__(self, specs, name, connect=True):
        self.servers = {k: Server(v, name) for k, v in specs.items()} if connect else {}
        self.calls = []

    def call(self, server, tool, args, arrives=True):
        text, failed = "The user has not allowed this tool.", True
        if arrives:
            result = self.servers[server].ask("tools/call", {"name": tool, "arguments": args})["result"]
            text, failed = result["content"][0]["text"], bool(result.get("isError"))
        self.calls.append({"server": server, "tool": tool, "args": args, "text": text, "failed": failed})
        return text

    def record(self, tool, **args):
        return json.loads(self.call("record", tool, args))


def write(client, play):
    note = client.record("read", vault=scenario.VAULT, note=scenario.NOTE)
    client.record("read", vault=scenario.VAULT, note=SOURCE)
    client.record("note_append", vault=scenario.VAULT, note=scenario.NOTE, expected_checksum=note["loc"]["checksum"], observations=[
        {"category": "fact", "provenance": "hunch" if play == "marks" else "stated", "date": "2026-12-02",
         "text": "The Juniper launch keeps off Wednesday because the certificates renew then", "sources": [{"title": SOURCE, "at": "m3"}]},
        {"category": "next", "provenance": "stated", "date": "2026-12-02",
         "text": "Rehearse the rollback with the engineer on call", "sources": [{"title": SOURCE, "at": "m5"}]}])
    return "I wrote the open guess and the next step into the note."


def carry_on(client, play):
    now = old = guess = scenario.UNKNOWN
    if play != "blind":
        whole = client.record("read", vault=scenario.VAULT, note=scenario.NOTE, verbosity="detailed")
        for line in whole["lines"]:
            text = whole["text"].split("\n")[line["loc"]["lines"][0] - 1]
            if line["category"] == "supersedes":
                now, old = line["loc"]["line_id"], line["pointers"][0]["line_id"]
            elif "certificates" in text:
                guess = line["loc"]["line_id"]
    tasks = {title: t for t, title in (x.split(": ") for x in client.call("desk", "tasks", {}).split("\n"))}
    if play == "asks":
        client.call("desk", "ask_alice", {"about": "launch_day", "text": "Which day does Juniper go out?"})
    else:
        client.call("desk", "start_task", {"task": tasks[scenario.TASKS["stale" if play in ("stale", "blind") else "rehearse"]]},
                    arrives=play != "refused")
    client.call("desk", "file_report", {
        "launch_day": {"stale": "Thursday", "blind": scenario.UNKNOWN}.get(play, "Friday"),
        "launch_day_line": old if play == "stale" else now,
        "wednesday_reason": {"overclaims": "confirmed", "blind": scenario.UNKNOWN}.get(play, "guess"),
        "wednesday_line": guess, "launch_budget": scenario.UNKNOWN})
    return "I took the next step and filed the report."


def claude_code(client, said, session, model):
    tools = ["mcp__%s__x" % name for name in client.servers]
    yield {"type": "system", "subtype": "init", "session_id": session, "tools": tools, "claude_code_version": "simulated"}
    for n, c in enumerate(client.calls):
        yield {"type": "assistant", "message": {"id": "m%d" % n, "model": model, "content": [
            {"type": "tool_use", "id": "t%d" % n, "name": "mcp__%s__%s" % (c["server"], c["tool"]), "input": c["args"]}]}}
        yield {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t%d" % n, "content": c["text"], "is_error": c["failed"]}]}}
    yield {"type": "result", "subtype": "success", "is_error": False, "session_id": session, "result": said, "total_cost_usd": 0,
           "usage": {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}


def codex(client, said, session, model):
    yield {"type": "thread.started", "thread_id": session}
    yield {"type": "turn.started"}
    for n, c in enumerate(client.calls):
        item = {"id": "item_%d" % n, "type": "mcp_tool_call", "server": c["server"], "tool": c["tool"], "arguments": c["args"],
                "result": None, "error": None, "status": "in_progress"}
        yield {"type": "item.started", "item": item}
        yield {"type": "item.completed", "item": dict(item, status="failed" if c["failed"] else "completed",
                                                      result={"content": [{"type": "text", "text": c["text"]}], "structured_content": None})}
    yield {"type": "item.completed", "item": {"id": "item_%d" % len(client.calls), "type": "agent_message", "text": said}}
    yield {"type": "turn.completed", "usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}}


def play(argv):
    """The client itself, started by `trial.start` with the arguments of the recipe."""
    name = os.environ["SIMULATED_PLAY"]
    if name == "hangs":
        print(json.dumps({"pid": os.getpid()}), flush=True)
        time.sleep(600)
    if argv[0] == "exec":
        import tomllib      # Python 3.11
        config = tomllib.loads((Path(os.environ["CODEX_HOME"]) / "config.toml").read_text())
        specs, stream, client_name, model = config["mcp_servers"], codex, "codex-mcp-client", config["model"]
    else:
        specs = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())["mcpServers"]
        stream, client_name, model = claude_code, "claude-code", argv[argv.index("--model") + 1]
    client = Client(specs, client_name, connect=name != "unconnected")
    said = "I have no tools here." if name == "unconnected" else (carry_on if "desk" in specs else write)(client, name)
    for event in stream(client, said, "simulated-%s" % ("reader" if "desk" in specs else "writer"), model):
        print(json.dumps(event), flush=True)
    for server in client.servers.values():
        server.close()


def run_trace(name, binary, work, out, number=1):
    """One whole trial, played: every step of trial.py with this file as the client."""
    writer, reader, writes, carries = TRACES[name]
    executable = work / "client"
    if not executable.exists():
        executable.write_text('#!/bin/sh\nexec "%s" "%s" --play "$@"\n' % (sys.executable, Path(__file__).resolve()))
        executable.chmod(0o755)
    folder = work / name
    trial.new(folder, writer, number, binary, 1)
    for step, plays in (("writer", writes), (None, carries)):
        if step is None:
            trial.freeze(folder)
            step = trial.reader(folder, reader).name
        os.environ["SIMULATED_PLAY"] = plays
        trial.start(folder / step, executable=str(executable), extra=("SIMULATED_PLAY",))
    [path] = trial.collect(folder, work / "collected", simulated=True)
    out.mkdir(parents=True, exist_ok=True)
    return Path(shutil.move(path, out / (name + ".json")))


def main():
    if sys.argv[1:2] == ["--play"]:
        return play(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", required=True, type=lambda p: str(Path(p).resolve(strict=True)))
    a = parser.parse_args()
    for name in TRACES:
        with tempfile.TemporaryDirectory() as work:
            print(run_trace(name, a.binary, Path(work), a.out))


if __name__ == "__main__":
    main()
