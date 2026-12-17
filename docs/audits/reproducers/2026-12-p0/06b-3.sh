#!/usr/bin/env bash
# Audit P0 finding P0-06b-3, on commit 82c8c3f: the write log of one session grows with
# the square of its writes. Each write-log line repeats everything the session was ever
# served (contract 5.2, `served`), and a careful client re-reads a note before each
# append, so line n names n versions of that note. The log is truth, kept in the
# vault's git and never rewritten.
#
#   06b-3.sh <path to the exograph binary> [rounds]
#
# One `exograph serve` stdio session does `rounds` times (default 300): read the note,
# append one line with the checksum it read. The script prints the size of the first
# and the last write-log line, the size of the log, and the size of the note, and the
# size the log would have if each line named only what was read since the last write.
#
# Exits 1 when the last log line is more than 20 times the size of the first (the log
# grows with the square of the writes: the defect reproduces), 0 when it is not. Works
# in a mktemp -d directory and stops the server it started.
set -u
BIN=${1:?usage: 06b-3.sh <path to the exograph binary> [rounds]}
ROUNDS=${2:-300}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/driver.py" <<'PY'
import glob, json, os, subprocess, sys

BIN, WORK, ROUNDS = sys.argv[1], sys.argv[2], int(sys.argv[3])
root = os.path.join(WORK, "root")
os.makedirs(root)
with open(os.path.join(root, "exograph.toml"), "w") as config:
    config.write('schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n')
server = subprocess.Popen([BIN, "serve", "--root", root, "--as", "agent:bot-a", "--for", "person:alex"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=open(os.path.join(WORK, "serve.log"), "w"), text=True, bufsize=1)
ident = [0]


def request(method, params):
    ident[0] += 1
    server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": ident[0], "method": method, "params": params}) + "\n")
    server.stdin.flush()
    while True:
        frame = json.loads(server.stdout.readline())
        if frame.get("id") == ident[0]:
            return frame


def tool(name, args):
    return request("tools/call", {"name": name, "arguments": args})["result"]["structuredContent"]


def observation(n):
    return [{"category": "fact", "text": "line %06d of the loop" % n, "provenance": "stated", "unsourced": "agent"}]


try:
    request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "audit-06b", "version": "1"}})
    server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    server.stdin.flush()
    first = tool("note_append", {"note": "loop.md", "title": "Loop", "observations": observation(0)})
    if "error" in first:
        raise SystemExit("the first write failed: %s" % first)
    refused = 0
    for n in range(1, ROUNDS):
        seen = tool("read", {"note": "loop.md"})
        made = tool("note_append", {"note": "loop.md", "expected_checksum": seen["loc"]["checksum"],
                                    "observations": observation(n)})
        if "error" in made:
            refused += 1
finally:
    server.stdin.close()
    server.wait(timeout=60)

vault = os.path.join(root, "vaults/person/alex")
logs = glob.glob(os.path.join(vault, ".exograph/writes/*/*.jsonl"))
lines = [l for path in logs for l in open(path, "rb").read().split(b"\n") if l]
total = sum(len(l) + 1 for l in lines)
note = os.path.getsize(os.path.join(vault, "loop.md"))
# What the log would be if each line named only the notes read since the last write:
# each line with its `served.notes` cut to its last entry, written compactly.
flat = 0
for l in lines:
    entry = json.loads(l)
    entry["served"]["notes"] = entry["served"]["notes"][-1:]
    flat += len(json.dumps(entry, separators=(",", ":"))) + 1
print("06b-3: %d writes in one session (%d refused); write-log lines: %d" % (ROUNDS, refused, len(lines)))
print("06b-3: first log line %d bytes, last log line %d bytes; notes named by the last line: %d"
      % (len(lines[0]), len(lines[-1]), len(json.loads(lines[-1])["served"]["notes"])))
print("06b-3: the write log is %d bytes for a note of %d bytes; naming only what was read since the last write it would be about %d bytes"
      % (total, note, flat))
ratio = len(lines[-1]) / float(len(lines[0]))
if ratio > 20:
    print("06b-3: the last line is %.0f times the first: the log grows with the square of the writes; the defect reproduces" % ratio)
    sys.exit(1)
print("06b-3: the last line is %.1f times the first; the defect does not reproduce" % ratio)
sys.exit(0)
PY

python3 -u "$WORK/driver.py" "$BIN" "$WORK" "$ROUNDS"
