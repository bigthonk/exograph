#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: partial evidence for a
# HYPOTHESIS, not a finding.
#
# The write log is appended in place (src/vault/writelog.rs, append_json: write_all,
# then sync_all), not through a temporary file. If an append ever stops part-way (a
# short write on a full disk, or a power cut), the session's file ends in a partial
# line with no newline. This script shows what follows from that state, by planting it:
# the next entry of the same session is appended to the partial line, the joined line
# is not valid JSON, and the reader is no longer shown a write id for the lines of that
# next write, which did land in the note.
#
# What it does not show: that an append can stop part-way. 3,000 SIGKILLs (05b-1.sh)
# and a full HFS+ volume (05b-2.sh, cases 16 and 17) never left a partial line.
#
# usage:  05b-partial-log-line.sh <path to the exograph binary>
# Exits 1 when the next write's line has no write id (the consequence holds), 0 when it has.
set -u
BIN="${1:?usage: $0 <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

python3 - "$BIN" "$WORK" <<'PY'
import hashlib
import json
import os
import select
import subprocess
import sys
import time

BIN, WORK = sys.argv[1], sys.argv[2]
WHO = ["--as", "agent:claude-code", "--for", "person:alex"]
root = os.path.join(WORK, "root")
os.makedirs(root)
with open(os.path.join(root, "exograph.toml"), "w") as f:
    f.write('schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.claude-code]\nowner = "person:alex"\n')
vault = os.path.join(root, "vaults/person/alex")


def obs(text):
    return {"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"}


proc = subprocess.Popen([BIN, "serve", "--root", root] + WHO, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
buffer = b""
next_id = 0


def request(method, params):
    global buffer, next_id
    next_id += 1
    proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": next_id, "method": method, "params": params}) + "\n").encode())
    proc.stdin.flush()
    while True:
        while b"\n" not in buffer:
            if not select.select([proc.stdout], [], [], 60)[0]:
                raise RuntimeError("no answer")
            buffer += os.read(proc.stdout.fileno(), 65536)
        line, buffer = buffer.split(b"\n", 1)
        frame = json.loads(line)
        if frame.get("id") == next_id:
            return frame


def tool(name, arguments):
    return request("tools/call", {"name": name, "arguments": arguments})["result"]["structuredContent"]


request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "audit-05b", "version": "1"}})
proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
proc.stdin.flush()

first = tool("note_append", {"note": "projects/p.md", "title": "P", "observations": [obs("first line")]})
print("write 1:", first.get("write_id"))
logs = []
for here, _, files in os.walk(os.path.join(vault, ".exograph", "writes")):
    logs += [os.path.join(here, name) for name in files]
assert len(logs) == 1
with open(logs[0], "ab") as f:
    f.write(b'{"v":1,"id":"')            # the start of an entry, cut off: no newline
print("planted a partial line at the end of the session's log file")

note = os.path.join(vault, "projects/p.md")
current = open(note, "rb").read()
second = tool("note_append", {"note": "projects/p.md",
                              "expected_checksum": "sha256:" + hashlib.sha256(current).hexdigest(),
                              "observations": [obs("second line")]})
print("write 2:", second.get("write_id"), "(answered success)" if "write_id" in second else second)
time.sleep(0.2)
shown = {}
for wanted in ("first line", "second line"):
    lines = open(note).read().split("\n")
    number = next(i + 1 for i, line in enumerate(lines) if wanted in line)
    read = tool("read", {"note": "projects/p.md", "lines": [number, number], "verbosity": "detailed"})
    shown[wanted] = (read.get("lines") or [{}])[0].get("write_id")
    print("read shows %r with write id: %s" % (wanted, shown[wanted]))
tail = open(logs[0], "rb").read().split(b"\n")
print("the log file now has %d lines; the last one starts: %s" % (len(tail) - 1, tail[-2][:40].decode()))
proc.stdin.close()
proc.wait()
if shown["second line"] is None:
    print("consequence holds: the second write is in the note, and its log entry cannot be read")
    sys.exit(1)
print("consequence does not hold")
PY
