#!/usr/bin/env bash
# Audit P0 finding P0-06b-4, on commit 82c8c3f: a hosted server's commit can hold half
# of a write made by another exograph process on the same root: the write-log entry
# (with its `Exograph-Write` trailer in the commit message) without the note's lines.
#
#   06b-4.sh <path to the exograph binary> [local writes]
#
# A hosted server (`exograph serve --http 127.0.0.1:0`, `[hosted] commit_seconds = 1`)
# and a local stdio server (`exograph serve`) run on one root. The local server appends
# `local writes` lines (default 600) to l.md, each with the checksum it read (and reads
# and tries again when told stale_checksum); meanwhile a client of the hosted server
# appends to the same note in the same way, as fast as it is answered, so that the
# hosted server keeps committing. A write writes its log line first and its note
# second, holding `<root>/.lock`; the hosted commit (`git add -A`, `git commit`) holds
# only a lock inside its own process, so it can run between the two.
#
# Afterwards every commit is checked: each write id its message names must have its
# lines in the note as that commit holds it. Exits 1 when a commit names a write whose
# lines it does not hold (the defect reproduces), 0 when none does. Also prints whether
# every write is in the last commit (it is not lost, only split). Works in a mktemp -d
# directory, binds 127.0.0.1 on a port the system picks, and stops what it started.
# The race is narrow: on a loaded machine it reproduced in 3 of 8 runs of this script
# (and in 2 of 3 runs of 06b-writers.sh mixed, 30 and 31 of 171 commits). Run it several times.
set -u
BIN=${1:?usage: 06b-4.sh <path to the exograph binary> [local writes]}
WRITES=${2:-600}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/driver.py" <<'PY'
import http.client, json, os, subprocess, sys, threading, time

BIN, WORK, WRITES = sys.argv[1], sys.argv[2], int(sys.argv[3])
root = os.path.join(WORK, "root")
os.makedirs(root)
with open(os.path.join(root, "exograph.toml"), "w") as config:
    config.write('schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n\n'
                 '[agents.bot-b]\nowner = "person:alex"\n\n[hosted]\ncommit_seconds = 1\n')
vault = os.path.join(root, "vaults/person/alex")
started = []


def observation(token):
    return [{"category": "fact", "text": "probe %s lands whole" % token, "provenance": "stated", "unsourced": "agent"}]


class Stdio:
    def __init__(self):
        self.id = 0
        self.process = subprocess.Popen([BIN, "serve", "--root", root, "--as", "agent:bot-a", "--for", "person:alex"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=open(os.path.join(WORK, "stdio.log"), "w"), text=True, bufsize=1)
        started.append(self.process)
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "audit-06b", "version": "1"}})
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.id += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        while True:
            frame = json.loads(self.process.stdout.readline())
            if frame.get("id") == self.id:
                return frame

    def tool(self, name, args):
        return self.request("tools/call", {"name": name, "arguments": args})["result"]["structuredContent"]


class Http:
    def __init__(self, address, token):
        self.address, self.token, self.session, self.id = address, token, None, 0
        self.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "audit-06b", "version": "1"}})
        self.post("notifications/initialized", None, notification=True)

    def post(self, method, params, notification=False):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        wanted = None
        if not notification:
            self.id += 1
            wanted = message["id"] = self.id
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "Connection": "close"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = "2025-06-18"
        host, port = self.address.rsplit(":", 1)
        connection = http.client.HTTPConnection(host, int(port), timeout=600)
        connection.request("POST", "/mcp", body=json.dumps(message), headers=headers)
        answer = connection.getresponse()
        if self.session is None and answer.getheader("mcp-session-id"):
            self.session = answer.getheader("mcp-session-id")
        found = None
        if wanted is not None and answer.status == 200:
            if "event-stream" in (answer.getheader("content-type") or ""):
                while found is None:
                    line = answer.readline()
                    if not line:
                        break
                    line = line.decode("utf-8", "replace")
                    if line.startswith("data:"):
                        try:
                            frame = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if frame.get("id") == wanted:
                            found = frame
            else:
                found = json.loads(answer.read())
        connection.close()
        return found

    def tool(self, name, args):
        return self.post("tools/call", {"name": name, "arguments": args})["result"]["structuredContent"]


def git(*args):
    return subprocess.run(["git", "-C", vault] + list(args), capture_output=True, text=True, errors="replace").stdout


try:
    log_path = os.path.join(WORK, "http.log")
    server = subprocess.Popen([BIN, "serve", "--root", root, "--http", "127.0.0.1:0"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=open(log_path, "w"))
    started.append(server)
    address = None
    deadline = time.time() + 120
    while address is None and time.time() < deadline:
        for line in open(log_path):
            if " over HTTP at http://" in line:
                address = line.split(" over HTTP at http://")[1].strip().replace("/mcp", "")
        time.sleep(0.05)
    token = json.loads(subprocess.run([BIN, "credential", "issue", "--root", root, "--as", "agent:bot-b",
                                       "--for", "person:alex"], capture_output=True, text=True).stdout)["token"]
    hosted = Http(address, token)
    first = hosted.tool("note_append", {"note": "h.md", "title": "H", "observations": observation("h000000x")})
    local = Stdio()
    local.tool("note_append", {"note": "l.md", "title": "L", "observations": observation("l000000x")})

    accepted = {}  # write id -> (note, line)
    stop = [False]

    def hosted_loop():
        n = 0
        while not stop[0]:
            n += 1
            seen = hosted.tool("read", {"note": "l.md"})
            made = hosted.tool("note_append", {"note": "l.md", "expected_checksum": seen["loc"]["checksum"],
                                               "verbosity": "detailed", "observations": observation("h%06dx" % n)})
            if "write_id" in made:
                accepted[made["write_id"]] = ("l.md", made["text"][0])
            time.sleep(0.02)

    thread = threading.Thread(target=hosted_loop)
    thread.start()
    local_ok = 0
    n = 0
    while local_ok < WRITES:
        n += 1
        seen = local.tool("read", {"note": "l.md"})
        made = local.tool("note_append", {"note": "l.md", "expected_checksum": seen["loc"]["checksum"],
                                          "verbosity": "detailed", "observations": observation("l%06dx" % n)})
        if "write_id" in made:
            accepted[made["write_id"]] = ("l.md", made["text"][0])
            local_ok += 1
        # A short pause, or the hosted client, slower to be answered, rarely gets a turn.
        time.sleep(0.05)
    stop[0] = True
    thread.join()
    # One more hosted write marks the vault, so the last local writes are committed too.
    seen = hosted.tool("read", {"note": "h.md"})
    hosted.tool("note_append", {"note": "h.md", "expected_checksum": seen["loc"]["checksum"],
                                "observations": observation("hflushx")})
    deadline = time.time() + 120
    while git("status", "--porcelain").strip() and time.time() < deadline:
        time.sleep(0.5)
finally:
    for process in started:
        if process.stdin:
            process.stdin.close()
        process.terminate()
    for process in started:
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()

commits = git("rev-list", "--reverse", "HEAD").split()
half, half_commits, example = 0, 0, None
for commit in commits:
    ids = [l.split(": ", 1)[1] for l in git("show", "-s", "--format=%B", commit).split("\n")
           if l.startswith("Exograph-Write: ")]
    missing = 0
    for write_id in ids:
        if write_id not in accepted:
            continue
        note, line = accepted[write_id]
        if line not in git("show", "%s:%s" % (commit, note)).split("\n"):
            missing += 1
            if example is None:
                example = (commit[:12], write_id, note)
    if missing:
        half += missing
        half_commits += 1
last = {note: git("show", "HEAD:" + note).split("\n") for note in ("h.md", "l.md")}
lost = sum(1 for note, line in accepted.values() if line not in last[note])
local_ids = sum(1 for _, line in accepted.values() if "probe l" in line)
print("06b-4: %d accepted writes (%d local, %d hosted), %d commits" % (len(accepted), local_ids, len(accepted) - local_ids, len(commits)))
print("06b-4: commits that name a write whose lines they do not hold: %d, naming %d such writes" % (half_commits, half))
if example:
    print("06b-4: for example commit %s names %s, and its %s does not hold that write's line" % example)
print("06b-4: accepted writes whose line is not in the last commit: %d" % lost)
if half:
    print("06b-4: the defect reproduces")
    sys.exit(1)
print("06b-4: the defect does not reproduce")
sys.exit(0)
PY

python3 -u "$WORK/driver.py" "$BIN" "$WORK" "$WRITES"
