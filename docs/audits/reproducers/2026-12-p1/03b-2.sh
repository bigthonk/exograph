#!/usr/bin/env bash
# Audit P1, finding P1-03b-2 (check 1.3, run B), commit b0ae803.
#
# The hosted server (exograph serve --http, [hosted] commit_seconds = 1) is stopped
# with its whole process group, so the git it runs for a hosted commit gets the signal
# too: SIGINT as a terminal's Ctrl-C sends it, SIGTERM as a service manager does, or
# SIGKILL as a service manager does when the stop times out (also the kernel's
# out-of-memory killer, or a container stop). When git is stopped while it holds
# `.git/index.lock`, the lock can stay in the vault: SIGKILL always leaves it, SIGINT
# and SIGTERM sometimes do. From then on every hosted commit of that vault fails with
# "Unable to create .../.git/index.lock: File exists": the server logs "could not
# commit vault ..., will retry" every tick, forever, and commits nothing more. Writes
# keep landing and are answered as written, so no client is told. Contract 7.7: "Every
# commit_seconds the server commits each vault written since its last commit".
#
# Each round makes two writes, watches for the lock file of the hosted commit that
# follows, and signals the server's process group as soon as it appears (or at a random
# moment within two seconds). The signal cycles through SIGINT, SIGTERM and SIGKILL;
# SIGNALS="INT" (or another list of names) changes that. At the first round that leaves
# a lock (at most ROUNDS rounds, default 60), the server is started once more, one
# note is written, and after ten commit periods the vault's git log is searched for the
# write's id.
#
# Usage: 03b-2.sh <path to the exograph binary>   (needs bash, python3 and git)
# Exits 1 when the defect reproduces (a write never committed after the lock was left),
# 0 when it does not (no lock was left in ROUNDS rounds, or the write was committed).
set -u
BIN=${1:?usage: 03b-2.sh <exograph binary>}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
WORK=$(mktemp -d)
PIDS="$WORK/pids"
: >"$PIDS"
cleanup() {
  while read -r pid; do kill -KILL -- "-$pid" 2>/dev/null; done <"$PIDS"
  rm -rf "$WORK"
}
trap cleanup EXIT

python3 -I - "$BIN" "$WORK" "${ROUNDS:-60}" "${SEED:-1303}" "${SIGNALS:-INT TERM KILL}" <<'PY'
import http.client, json, os, random, signal, subprocess, sys, time

BIN, WORK, ROUNDS, SEED = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
SIGNALS = [getattr(signal, "SIG" + name) for name in sys.argv[5].split()]
rng = random.Random(SEED)
ROOT = os.path.join(WORK, "root")
VAULT = os.path.join(ROOT, "vaults/person/alex")
LOCK = os.path.join(VAULT, ".git/index.lock")
os.makedirs(ROOT)
with open(os.path.join(ROOT, "exograph.toml"), "w") as f:
    f.write('schema = 2\norganisation = "acme"\n\n[people.alex]\n\n'
            '[agents.bot-a]\nowner = "person:alex"\n\n[hosted]\ncommit_seconds = 1\n')
issued = subprocess.run([BIN, "credential", "issue", "--root", ROOT, "--as", "agent:bot-a",
                         "--for", "person:alex"], capture_output=True, text=True)
TOKEN = json.loads(issued.stdout)["token"]


def start(n):
    log = os.path.join(WORK, "server-%d.log" % n)
    p = subprocess.Popen([BIN, "serve", "--root", ROOT, "--http", "127.0.0.1:0"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=open(log, "w"), start_new_session=True)
    with open(os.path.join(WORK, "pids"), "a") as pids:
        pids.write("%d\n" % p.pid)
    deadline = time.time() + 60
    while time.time() < deadline:
        text = open(log).read()
        if "over HTTP at http://" in text:
            return p, text.split("over HTTP at http://")[1].split("/mcp")[0], log
        time.sleep(0.02)
    raise SystemExit("the server did not start: " + open(log).read())


class Session:
    def __init__(self, address):
        self.address, self.session, self.id = address, None, 0
        self.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "audit-03b-2", "version": "1"}})
        self.post("notifications/initialized", None)

    def body(self, method, params):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not method.startswith("notifications/"):
            self.id += 1
            message["id"] = self.id
        return json.dumps(message)

    def headers(self):
        h = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
            h["MCP-Protocol-Version"] = "2025-06-18"
        return h

    def post(self, method, params):
        host, port = self.address.rsplit(":", 1)
        c = http.client.HTTPConnection(host, int(port), timeout=60)
        c.request("POST", "/mcp", self.body(method, params), self.headers())
        r = c.getresponse()
        self.session = self.session or r.getheader("mcp-session-id")
        text = r.read().decode()
        c.close()
        for line in text.splitlines():
            line = line[5:] if line.startswith("data:") else line
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if frame.get("id") == self.id:
                return frame

    def append(self, n):
        args = {"note": "c/n%05d.md" % n, "title": "Note %d" % n, "observations": [
            {"category": "fact", "text": "probe %d" % n, "provenance": "stated",
             "unsourced": "agent"}]}
        return self.post("tools/call", {"name": "note_append",
                                        "arguments": args})["result"]["structuredContent"]


def git(*args):
    return subprocess.run(["git", "-C", VAULT] + list(args), capture_output=True, text=True).stdout


n = 0
left_in = None
p, address, log = start(0)
for i in range(1, ROUNDS + 1):
    s = Session(address)
    for _ in range(2):
        n += 1
        answer = s.append(n)
        if "error" in answer:
            raise SystemExit("an ordinary write failed: %s" % answer)
    # The next hosted commit runs within a second: signal the group while git holds
    # the vault's index lock, or at a random moment when it is not seen in time.
    deadline = time.time() + rng.uniform(0.3, 2.0)
    while time.time() < deadline and not os.path.exists(LOCK):
        time.sleep(0.0005)
    sent = SIGNALS[i % len(SIGNALS)]
    os.killpg(p.pid, sent)
    p.wait()
    time.sleep(0.1)
    if os.path.exists(LOCK):
        left_in = i
        print("round %d: %s to the server's process group left .git/index.lock in the vault"
              % (i, signal.Signals(sent).name))
        break
    p, address, log = start(i)
if left_in is None:
    print("no index.lock left in %d rounds: not reproduced in this run" % ROUNDS)
    sys.exit(0)

p, address, log = start(ROUNDS + 1)
n += 1
answer = Session(address).append(n)
print("a write after the restart:", "written, write id %s" % answer.get("write_id")
      if "error" not in answer else answer)
time.sleep(10)
committed = ("Exograph-Write: %s" % answer.get("write_id")) in git("log", "--all", "--format=%B")
failures = [l for l in open(log) if "could not commit" in l]
print("after 10 commit periods: the write is committed: %s; uncommitted paths: %d; "
      "'could not commit' log lines: %d"
      % (committed, len(git("status", "--porcelain").splitlines()), len(failures)))
if failures:
    print("the server's log says: " + failures[-1].strip()[:300]
          .replace(os.path.realpath(WORK), "<work>").replace(WORK, "<work>"))
os.killpg(p.pid, signal.SIGKILL)
if committed:
    print("not reproduced: the server recovered")
    sys.exit(0)
print("DEFECT REPRODUCED: one interrupted commit stops every later hosted commit of the vault")
sys.exit(1)
PY
