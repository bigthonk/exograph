#!/usr/bin/env bash
# Audit P0, check 0.7, group "s" (src/syntax/), run A: what a panic inside the syntax
# module does to each kind of process, on commit 82c8c3f.
#
# No input was found that makes the released syntax code panic (07sa-hits.tsv), so this
# experiment uses FAULT INJECTION. It exports the tree of commit 82c8c3f into a
# temporary directory (git archive; the checkout is not touched), adds one line at the
# top of syntax::extract that panics when the environment variable AUDIT_07SA_PANIC is
# set AND the file content holds the word AUDIT07SA_PANIC, builds that copy, and runs
# the copy the way a client does. The released binary has no such switch.
#
# syntax::extract is the function every syntax hit sits under: the indexer calls it for
# every new file content (through syntax::index_blob) and for both sides of every change
# (history stage), and the read tool calls it for a file at a commit that is not an
# indexed head (src/mcp/tools/read.rs, file_symbols).
#
#   A  stdio server: a panic inside a tool call (read of a file at an older commit)
#   B  stdio server: a panic inside the indexer's pass over a repository, while a note
#      is added to a vault and another repository moves
#   C  exograph call: a panic inside the one tool call
#   D  HTTP server: a panic inside one request
#
# usage: 07sa-panic-effect.sh <repository checkout> [cargo target directory]
#   The target directory defaults to a new one in the work directory (a cold build).
#   Give a copy of a warm target directory to make it quick; it is written to.
# Exits 0 when every observation matches the summary printed at the end, 1 otherwise.
set -euo pipefail

REPO=${1:?usage: 07sa-panic-effect.sh <repository checkout> [cargo target directory]}
COMMIT=82c8c3f
WORK=$(mktemp -d)
TARGET=${2:-$WORK/target}
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/tree"
git -C "$REPO" archive "$COMMIT" | tar -x -C "$WORK/tree"
python3 -I - "$WORK/tree/src/syntax/mod.rs" <<'PY'
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
anchor = "pub fn extract(path: &str, bytes: &[u8]) -> Extracted {\n"
assert text.count(anchor) == 1, "the anchor line is not in src/syntax/mod.rs"
inject = (
    '    if std::env::var_os("AUDIT_07SA_PANIC").is_some()\n'
    '        && bytes.windows(15).any(|w| w == b"AUDIT07SA_PANIC")\n'
    '    {\n'
    '        panic!("audit 07sa injected panic in syntax::extract");\n'
    '    }\n'
)
open(path, "w", encoding="utf-8").write(text.replace(anchor, anchor + inject))
PY
echo "building the marked copy (target $TARGET)"
(cd "$WORK/tree" && CARGO_TARGET_DIR="$TARGET" cargo build --locked --quiet --bin exograph)
BIN="$TARGET/debug/exograph"

python3 -I - "$BIN" "$WORK" <<'PY'
import http.client, json, os, queue, re, subprocess, sys, threading, time

BIN, WORK = sys.argv[1], sys.argv[2]
WAIT = 120
failures = []

def check(what, ok, seen=""):
    print(f"  [{'ok' if ok else 'UNEXPECTED'}] {what}" + (f": {seen}" if seen else ""))
    if not ok:
        failures.append(what)

def git(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.test",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.test")
    return subprocess.run(["git", "-c", "init.defaultBranch=main", *args], cwd=cwd, env=env,
                          check=True, capture_output=True, text=True).stdout.strip()

def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)

def commit(repo, files, message):
    for rel, text in files.items():
        write(os.path.join(repo, rel), text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")

# Two upstream repositories. "service" holds a file with the trigger word at its first
# commit, so a read at that commit parses it on the spot; "other" never holds it.
up_service = os.path.join(WORK, "up", "service")
up_other = os.path.join(WORK, "up", "other")
up_zeta = os.path.join(WORK, "up", "zeta")
for up in (up_service, up_other, up_zeta):
    os.makedirs(up)
    git(up, "init", "-q")
old = commit(up_service, {"src/lib.rs": "pub fn price() -> u32 { 1 }\n",
                          "src/boom.rs": "// AUDIT07SA_PANIC\npub fn boom() {}\n"}, "one")
commit(up_service, {"src/boom.rs": "// AUDIT07SA_PANIC\npub fn boom() {}\npub fn two() {}\n"}, "two")
commit(up_other, {"src/lib.rs": "pub fn other() {}\n"}, "one")
commit(up_zeta, {"src/lib.rs": "pub fn zeta() {}\n"}, "one")

ROOT = os.path.join(WORK, "root")
# The org vault: every caller of this root reads it.
VAULT = os.path.join(ROOT, "vaults", "org")
os.makedirs(VAULT)
os.makedirs(os.path.join(ROOT, "vaults", "person", "alex"))
write(os.path.join(ROOT, "exograph.toml"),
      'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.test-agent]\n'
      'owner = "person:alex"\n\n[fetch]\npoll_seconds = 1\n\n'
      f'[[repo]]\nurl = {json.dumps(up_service)}\nid = "example.test/acme/service"\nrefs = ["HEAD"]\n\n'
      f'[[repo]]\nurl = {json.dumps(up_other)}\nid = "example.test/acme/other"\nrefs = ["HEAD"]\n\n'
      f'[[repo]]\nurl = {json.dumps(up_zeta)}\nid = "example.test/acme/zeta"\nrefs = ["HEAD"]\n')
NOTE = "# {t}\n\n## Observations\n\n- [fact] the word {w} is here #stated (by:alex 2024-01-01)\n"
write(os.path.join(VAULT, "pricing.md"), NOTE.format(t="Pricing", w="forty"))

SERVICE, OTHER, ZETA = "example.test/acme/service", "example.test/acme/other", "example.test/acme/zeta"
# A file at an older commit, in detailed verbosity: read parses it on the spot.
READ_OLD = {"repo": SERVICE, "path": "src/boom.rs", "as_of": old, "verbosity": "detailed"}
CLEAN = dict(os.environ)
CLEAN.pop("AUDIT_07SA_PANIC", None)
MARKED = dict(CLEAN, AUDIT_07SA_PANIC="1")

print("setup: exograph sync without the switch")
done = subprocess.run([BIN, "sync", "--root", ROOT], env=CLEAN, capture_output=True, text=True, timeout=600)
check("the first sync succeeds without the switch", done.returncode == 0, done.stdout[-300:] + done.stderr[-300:])

def reader(stream, q):
    for line in iter(stream.readline, ""):
        q.put(line)
    q.put(None)

class Stdio:
    def __init__(self):
        self.p = subprocess.Popen([BIN, "serve", "--root", ROOT, "--agent", "test-agent"], env=MARKED,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1)
        self.out, self.err, self.errlines = queue.Queue(), queue.Queue(), []
        threading.Thread(target=reader, args=(self.p.stdout, self.out), daemon=True).start()
        threading.Thread(target=reader, args=(self.p.stderr, self.err), daemon=True).start()
        self.id = 0
    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
    def request(self, method, params):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        deadline = time.time() + WAIT
        while time.time() < deadline:
            try:
                line = self.out.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                return None
            msg = json.loads(line)
            if msg.get("id") == self.id:
                return msg
        return None
    def call(self, tool, args):
        return self.request("tools/call", {"name": tool, "arguments": args})
    def stderr_text(self):
        while True:
            try:
                line = self.err.get_nowait()
            except queue.Empty:
                break
            if line is not None:
                self.errlines.append(line)
        return "".join(self.errlines)

def failed_with(msg, code_word):
    if not msg or "result" not in msg:
        return False
    r = msg["result"]
    return r.get("isError") is True and code_word in json.dumps(r)

def answered(msg):
    return bool(msg) and "result" in msg and not msg["result"].get("isError")

print("A  stdio server: a panic inside a tool call")
s = Stdio()
init = s.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "audit-07sa", "version": "0"}})
check("the server initialises", bool(init) and "result" in init)
s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
first = s.call("read", READ_OLD)
check("the read that panics is answered as an internal error naming the panic",
      failed_with(first, "panicked") and failed_with(first, "internal"), json.dumps(first)[:300] if first else "no answer")
check("the process is still running", s.p.poll() is None)
again = s.call("read", READ_OLD)
check("the same call again gives the same internal error", failed_with(again, "panicked"))
ok = s.call("read", {"repo": SERVICE, "path": "src/lib.rs"})
check("a different read in the same session answers", answered(ok), json.dumps(ok)[:200] if ok else "")
status = s.call("status", {})
check("status answers in the same session", answered(status))

print("B  stdio server: a panic inside the indexer's pass over one repository")
# Config order is service, other, zeta. The panicking content lands in service first;
# zeta moves once the indexer has failed on it, so every later poll sees both behind.
# (When zeta moves first, a poll may see it alone and index it: that happened in an
# earlier run of this script.)
commit(up_service, {"src/boom2.rs": "// AUDIT07SA_PANIC\npub fn later() {}\n"}, "three")
deadline = time.time() + WAIT
while time.time() < deadline and "an index pass panicked" not in s.stderr_text():
    time.sleep(1)
commit(up_zeta, {"src/more.rs": "pub fn zmore() {}\n"}, "two")
write(os.path.join(VAULT, "fresh.md"), NOTE.format(t="Fresh", w="zanzibarite"))
deadline = time.time() + WAIT
logged = found = False
while time.time() < deadline and not (logged and found):
    time.sleep(2)
    logged = "an index pass panicked" in s.stderr_text()
    hit = s.call("search", {"query": "zanzibarite", "scope": ["notes"]})
    found = answered(hit) and "fresh.md" in json.dumps(hit)
check("the indexer logs the panic on standard error", logged,
      next((l.strip() for l in s.errlines if "panicked" in l), "")[:200])
check("a note added to the vault meanwhile is indexed and found", found)
time.sleep(10)
st = s.call("status", {})
check("the server still answers after the failed passes", answered(st))
more = s.call("symbol", {"op": "definitions", "name": "zmore", "repo": [ZETA]})
seen = json.dumps(more)
# The pass syncs the repositories that moved one after another in config order
# (src/mcp/server.rs, Indexer::sync; src/store/indexer.rs, poll_remotes_except), and
# "service" is listed before "zeta".
check("the new commit of the repository listed after the panicking one is NOT indexed",
      "src/more.rs" not in seen, seen[:200])
check("the process is still running", s.p.poll() is None)
log = s.stderr_text().splitlines()
passes = sum("an index pass panicked" in line for line in log)
print(f"  the server logged 'an index pass panicked' {passes} times; its other indexing lines:")
for line in log:
    if re.search(r"indexed|could not|lease", line):
        print("    | " + line[:200])
s.p.stdin.close()
try:
    s.p.wait(timeout=60)
except subprocess.TimeoutExpired:
    s.p.kill()
    s.p.wait()
check("the server exits when its input closes", s.p.returncode is not None, f"exit {s.p.returncode}")

print("C  exograph call: a panic inside the one tool call")
c = subprocess.run([BIN, "call", "--root", ROOT, "--agent", "test-agent", "read", json.dumps(READ_OLD)],
                   env=MARKED, capture_output=True, text=True, timeout=300)
both = c.stdout + c.stderr
check("exograph call ends with a non-zero status and an internal error, not a crash",
      c.returncode not in (0, 101, -6) and "panicked" in both and "internal" in both,
      f"exit {c.returncode}; {both.strip()[:300]}")

print("D  HTTP server: a panic inside one request")
issued = subprocess.run([BIN, "credential", "issue", "--root", ROOT, "--as", "agent:test-agent",
                         "--for", "person:alex"], env=CLEAN, capture_output=True, text=True, timeout=120)
try:
    token = json.loads(issued.stdout).get("token", "")
except ValueError:
    token = ""
check("a credential is issued", issued.returncode == 0 and token != "")
h = subprocess.Popen([BIN, "serve", "--root", ROOT, "--http", "127.0.0.1:0"], env=MARKED,
                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
herr = queue.Queue()
threading.Thread(target=reader, args=(h.stderr, herr), daemon=True).start()
port = None
deadline = time.time() + WAIT
while time.time() < deadline and port is None:
    try:
        line = herr.get(timeout=1)
    except queue.Empty:
        continue
    if line is None:
        break
    m = re.search(r"over HTTP at http://127\.0\.0\.1:(\d+)/mcp", line)
    if m:
        port = int(m.group(1))
check("the HTTP server listens on a port the system picked", port is not None)
session = None
def post(msg):
    global session
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if session:
        headers["Mcp-Session-Id"] = session
        headers["MCP-Protocol-Version"] = "2025-06-18"
    conn.request("POST", "/mcp", body=json.dumps(msg), headers=headers)
    resp = conn.getresponse()
    session = session or resp.getheader("mcp-session-id")
    found = None
    if "id" in msg:
        while True:
            line = resp.fp.readline()
            if not line:
                break
            line = line.decode("utf-8", "replace").strip()
            payload = line[5:].strip() if line.startswith("data:") else line
            try:
                m = json.loads(payload)
            except ValueError:
                continue
            if isinstance(m, dict) and m.get("id") == msg["id"]:
                found = m
                break
    conn.close()
    return resp.status, found
if port is not None:
    st, _ = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit-07sa", "version": "0"}}})
    check("the HTTP session initialises", st == 200 and session is not None, f"status {st}")
    post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    _, bad = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "read", "arguments": READ_OLD}})
    check("the request that panics is answered as an internal error", failed_with(bad, "panicked"),
          json.dumps(bad)[:300] if bad else "no answer")
    _, good = post({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {}}})
    check("the next request on the same session answers", answered(good))
    check("the HTTP server is still running", h.poll() is None)
h.terminate()
try:
    h.wait(timeout=60)
except subprocess.TimeoutExpired:
    h.kill()
    h.wait()

print()
print("summary: a panic inside syntax code during a tool call is caught (src/mcp/mod.rs:421) and")
print("answered as an 'internal' error; the stdio server, the HTTP server and the session go on.")
print("A panic inside an index pass is caught and logged (src/mcp/server.rs:489, 645); vault notes")
print("go on being indexed, but the repositories after the panicking one in config order are not")
print("synced, and the pass is tried again at every poll. By reading src/mcp/server.rs")
print("(Indexer::sync): the catalog is not updated and the repository is not marked failing.")
sys.exit(1 if failures else 0)
PY
