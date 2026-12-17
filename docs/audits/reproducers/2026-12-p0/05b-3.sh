#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: the git state of a vault when
# the hosted server (exograph serve --http, [hosted] commit_seconds = 1) is killed with
# SIGKILL around its commit tick, and what the next server does about it.
#
# Part 1, the sweep. Per kill: a new root, one write through `exograph call` (which
# creates the vault with git init), a server on 127.0.0.1 on a port the system picks,
# one write over HTTP, SIGKILL at a delay that sweeps across the first commit tick.
# Then: is there a stale .git/index.lock, does git fsck pass, was the write committed;
# and after a second server has run for two ticks: is every write in a commit that
# names its write id, and is the working tree clean.
#
# Part 2, three states a kill of a writer leaves behind (see 05b-1.sh), each given to a
# hosted server:
#   a  a vault directory with no .git (the writer was killed before git init)
#   b  a temporary file beside a note (the writer was killed before the rename)
#   c  a stale .git/index.lock (git itself was killed, or the machine went down)
#
# usage:  05b-3.sh <path to the exograph binary> [kills, default 60]
# Exits 1 when a defect was seen, 0 when not.
set -u
BIN="${1:?usage: $0 <path to the exograph binary> [kills]}"
N="${2:-60}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
[ -x "$BIN" ] || { echo "not an executable: $BIN" >&2; exit 2; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

python3 - "$BIN" "$N" "$WORK" <<'PY'
import collections
import hashlib
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

BIN, N, WORK = sys.argv[1], int(sys.argv[2]), sys.argv[3]
WHO = ["--as", "agent:claude-code", "--for", "person:alex"]
CONFIG = (
    'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n'
    '[agents.claude-code]\nowner = "person:alex"\n\n[hosted]\ncommit_seconds = 1\n'
)
VAULT = "vaults/person/alex"
TEMP = re.compile(r"^\.[^/]+\.(?:[0-9a-f]{12}|author)-[0-9a-f]{16}\.tmp$")
defects = collections.Counter()


def cks(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def obs(text):
    return {"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"}


def exo(args):
    done = subprocess.run([BIN] + args, capture_output=True)
    try:
        return done.returncode, json.loads(done.stdout)
    except ValueError:
        return done.returncode, None


def call(root, tool, arguments):
    return exo(["call", "--root", root] + WHO + [tool, json.dumps(arguments)])


def new_root(name, seed=True):
    root = os.path.join(WORK, name)
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(CONFIG)
    if seed:
        rc, _ = call(root, "note_append", {"note": "projects/p.md", "title": "P", "observations": [obs("seed line")]})
        assert rc == 0, "the seed write failed"
    return root


def git(root, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    done = subprocess.run(["git", "-C", os.path.join(root, VAULT)] + list(args), capture_output=True, env=env)
    return done.returncode, done.stdout.decode(errors="replace")


class Hosted:
    """One `exograph serve --http 127.0.0.1:0` and an MCP session with it."""

    def __init__(self, root):
        self.proc = subprocess.Popen(
            [BIN, "serve", "--root", root, "--http", "127.0.0.1:0"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.lines = []
        self.addr = None
        self.listening = None
        ready = threading.Event()

        def pump():
            for raw in self.proc.stderr:
                line = raw.decode(errors="replace").rstrip()
                self.lines.append(line)
                if " over HTTP at http://" in line and self.addr is None:
                    self.addr = line.split(" over HTTP at http://")[1].split("/")[0]
                    self.listening = time.perf_counter()
                    ready.set()
        threading.Thread(target=pump, daemon=True).start()
        if not ready.wait(60):
            self.kill()
            raise RuntimeError("the server did not say where it listens")
        _, issued = exo(["credential", "issue", "--root", root] + WHO)
        self.token = issued["token"]
        self.session = None
        self.next_id = 0
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "audit-05b", "version": "1"}})
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, None)

    def post(self, message, wanted):
        host, port = self.addr.rsplit(":", 1)
        conn = http.client.HTTPConnection(host, int(port), timeout=60)
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
            headers["MCP-Protocol-Version"] = "2025-06-18"
        conn.request("POST", "/mcp", body=json.dumps(message), headers=headers)
        resp = conn.getresponse()
        if self.session is None and resp.getheader("mcp-session-id"):
            self.session = resp.getheader("mcp-session-id")
        found = None
        if wanted is not None:
            if "event-stream" in (resp.getheader("content-type") or ""):
                while found is None:
                    line = resp.readline()
                    if not line:
                        break
                    if line.startswith(b"data:"):
                        try:
                            frame = json.loads(line[5:])
                        except ValueError:
                            continue
                        if frame.get("id") == wanted:
                            found = frame
            else:
                try:
                    found = json.loads(resp.read())
                except ValueError:
                    found = None
        conn.close()
        return found

    def request(self, method, params):
        self.next_id += 1
        return self.post({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}, self.next_id)

    def tool(self, name, arguments):
        frame = self.request("tools/call", {"name": name, "arguments": arguments}) or {}
        return frame.get("result", {}).get("structuredContent")

    def kill(self):
        try:
            self.proc.send_signal(signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()


def commits(root):
    """The write ids the vault's commits name, and the number of commits."""
    rc, out = git(root, "log", "--format=%B")
    if rc != 0:
        return set(), 0
    rc2, count = git(root, "rev-list", "--count", "HEAD")
    return set(re.findall(r"^Exograph-Write: (\S+)$", out, re.M)), int(count.strip() or 0)


def logged_ids(root):
    ids = set()
    base = os.path.join(root, VAULT, ".exograph", "writes")
    for here, _, files in os.walk(base):
        for name in files:
            with open(os.path.join(here, name)) as f:
                for line in f:
                    try:
                        ids.add(json.loads(line)["id"])
                    except (ValueError, KeyError):
                        pass
    return ids


def sweep():
    table = collections.Counter()
    low, high = 0.90, 1.20
    print("part 1: %d kills of the hosted server between %.0f and %.0f ms after it says it listens (the commit tick is at about 1000 ms)"
          % (N, low * 1e3, high * 1e3), flush=True)
    for i in range(N):
        delay = low + (high - low) * i / max(N - 1, 1)
        root = new_root("sweep-%d" % i)
        server = Hosted(root)
        answer = server.tool("note_append", {"note": "projects/h.md", "title": "H", "observations": [obs("hosted line %d" % i)]})
        if not answer or "write_id" not in answer:
            defects["the write over HTTP failed"] += 1
            server.kill()
            continue
        wait = server.listening + delay - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        server.kill()
        # git is a child of the server and outlives it: give it time to finish.
        lock = os.path.join(root, VAULT, ".git", "index.lock")
        deadline = time.perf_counter() + 3.0
        while os.path.exists(lock) and time.perf_counter() < deadline:
            time.sleep(0.05)
        time.sleep(0.15)
        stale = os.path.exists(lock)
        fsck = git(root, "fsck", "--no-dangling")[0]
        named, count = commits(root)
        staged = git(root, "diff", "--cached", "--name-only")[1].strip()
        state = "committed" if count else ("staged, not committed" if staged else "not staged")
        table["after the kill: %s%s%s" % (state, ", stale index.lock" if stale else "",
                                          "" if fsck == 0 else ", git fsck fails")] += 1
        if stale:
            defects["a stale .git/index.lock after the kill"] += 1
        if fsck != 0:
            defects["git fsck fails after the kill"] += 1
        # The next server: two ticks.
        again = Hosted(root)
        time.sleep(2.4)
        told = again.tool("status", {})
        again.kill()
        time.sleep(0.2)
        named, count = commits(root)
        missing = logged_ids(root) - named
        dirty = git(root, "status", "--porcelain")[1].strip()
        if missing or dirty or told is None:
            table["after the next server ran two ticks: NOT all committed"] += 1
            defects["the next server did not commit every write"] += 1
            print("   delay %.0f ms: missing ids %s, status %r" % (delay * 1e3, sorted(missing), dirty[:120]))
        else:
            table["after the next server ran two ticks: every write id is in a commit, tree clean, %d commit%s"
                  % (count, "" if count == 1 else "s")] += 1
    for key, count in sorted(table.items()):
        print("   %5d  %s" % (count, key))


def run_two_ticks(root, note, title):
    server = Hosted(root)
    answer = server.tool("note_append", {"note": note, "title": title, "observations": [obs("written over HTTP")]})
    time.sleep(2.6)
    status = server.tool("status", {})
    server.kill()
    time.sleep(0.2)
    return answer, status, [line for line in server.lines if "commit" in line]


def state_a():
    print("part 2a: a vault directory with no .git, as a writer killed before git init leaves it")
    root = new_root("state-a", seed=False)
    os.makedirs(os.path.join(root, VAULT), mode=0o700)
    answer, status, said = run_two_ticks(root, "projects/h.md", "H")
    wrote = bool(answer and "write_id" in answer)
    has_git = os.path.exists(os.path.join(root, VAULT, ".git"))
    print("   the write over HTTP: %s" % ("answered success" if wrote else "failed: %s" % (answer,)))
    print("   .git in the vault after two commit ticks: %s" % ("yes" if has_git else "no"))
    print("   what the server said about commits on standard error: %s" % (said or "nothing"))
    print("   what status tells the caller about the vault: %s" % json.dumps((status or {}).get("vault")))
    if wrote and not has_git:
        defects["a vault left without .git is written to and never committed, and nobody is told"] += 1
        print("   DEFECT: the write is in no commit, and neither the answer, status nor the server's log says so")


def state_b():
    print("part 2b: a temporary file beside a note, as a writer killed before the rename leaves it")
    root = new_root("state-b")
    path = os.path.join(root, VAULT, "projects", "p.md")
    left = None
    for i in range(400):
        old = open(path, "rb").read()
        proc = subprocess.Popen(
            [BIN, "call", "--root", root] + WHO + ["note_append", json.dumps(
                {"note": "projects/p.md", "expected_checksum": cks(old), "observations": [obs("never landed %d" % i)]})],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.004 + 0.00005 * i)
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        names = [n for n in os.listdir(os.path.dirname(path)) if TEMP.match(n)]
        if names and open(path, "rb").read() == old:
            left = names[0]
            print("   kill %d left %s" % (i + 1, re.sub(r"[0-9a-f]{12}-[0-9a-f]{16}", "<session>-<random>", left)))
            break
    if left is None:
        print("   no kill left a temporary file in 400 tries: not tested")
        return
    server = Hosted(root)
    time.sleep(2.4)
    server.kill()
    time.sleep(0.2)
    tracked = git(root, "ls-files")[1].split("\n")
    in_tree = left in [os.path.basename(t) for t in tracked]
    print("   after two commit ticks, the temporary file is in the vault's git history: %s" % ("yes" if in_tree else "no"))
    old = open(path, "rb").read()
    rc, _ = call(root, "note_append", {"note": "projects/p.md", "expected_checksum": cks(old), "observations": [obs("the next write")]})
    print("   the next write to the note: exit %d; the temporary file is %s"
          % (rc, "gone" if not os.path.exists(os.path.join(os.path.dirname(path), left)) else "still there"))
    if in_tree:
        defects["a temporary file left by a killed writer is committed to the vault's history"] += 1
        print("   DEFECT: text of a write that never landed is committed as a file of the vault")


def state_c():
    print("part 2c: a stale .git/index.lock")
    root = new_root("state-c")
    lock = os.path.join(root, VAULT, ".git", "index.lock")
    open(lock, "w").close()
    answer, status, said = run_two_ticks(root, "projects/h.md", "H")
    named, count = commits(root)
    print("   the write over HTTP: %s" % ("answered success" if answer and "write_id" in answer else "failed"))
    print("   the lock after two ticks: %s; commits: %d" % ("still there (not deleted)" if os.path.exists(lock) else "DELETED by the server", count))
    print("   what the server said on standard error: %s" % ([s.replace(os.path.realpath(WORK), "<work>").replace(WORK, "<work>")[:200] for s in said[:1]] or "nothing"))
    if not os.path.exists(lock):
        defects["the server deleted a git lock it did not make"] += 1
    os.remove(lock)
    again = Hosted(root)
    time.sleep(2.4)
    again.kill()
    time.sleep(0.2)
    named, count = commits(root)
    missing = logged_ids(root) - named
    print("   once the lock is removed by hand, the next server commits: %d commit%s, write ids missing from commits: %d"
          % (count, "" if count == 1 else "s", len(missing)))
    if missing:
        defects["writes stay uncommitted after the lock is gone"] += 1


sweep()
state_a()
state_b()
state_c()
print()
if defects:
    for key, count in sorted(defects.items()):
        print("DEFECT x%d: %s" % (count, key))
else:
    print("no defect seen")
sys.exit(1 if defects else 0)
PY
