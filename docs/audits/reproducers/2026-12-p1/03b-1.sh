#!/usr/bin/env bash
# Audit P1, finding P1-03b-1 (check 1.3, run B), commit b0ae803.
#
# A stdio client sends note_append and the server is stopped by SIGTERM or SIGINT
# while the write is under way. The server has no handler for either signal, so the
# process dies where it is; now and then that is after the write's log line and before
# the note is renamed into place, which leaves an abandoned log entry (contract 5.2
# allows that: "A log entry whose lines are not in the note is an abandoned write and
# is ignored"). The client then retries in a new session with the same lines and the
# checksum it had read, as the contract tells it to, and the retry lands.
#
# Contract 5.2: "a retry with identical lines gets the credit". The index orders log
# entries of one second by session id, which is random, and credits the line to
# whichever of the two twins sorts last. When the abandoned session's id sorts after
# the retry's in the same second, the index credits the line to the abandoned entry:
# `search` (and every read that serves the line's write) names a write id whose write
# never landed, with that write's read-set, and the retry's write id and read-set are
# not served.
#
# Usage: 03b-1.sh <path to the exograph binary>   (needs bash, python3 and git)
# ROUNDS=<n> sets the number of signalled writes (default 80); SEED=<n> the delays.
# Exits 1 when the defect reproduces (a retry's line credited to another write id),
# 0 when it does not. It prints each abandoned write it caused and how it was credited.
set -u
BIN=${1:?usage: 03b-1.sh <exograph binary>}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

python3 -I - "$BIN" "$WORK" "${ROUNDS:-80}" "${SEED:-1303}" <<'PY'
import glob, json, os, random, signal, subprocess, sys, time

BIN, WORK, ROUNDS, SEED = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
rng = random.Random(SEED)
ROOT = os.path.join(WORK, "root")
VAULT = os.path.join(ROOT, "vaults/person/alex")
NOTE = "c/ledger.md"
os.makedirs(ROOT)
with open(os.path.join(ROOT, "exograph.toml"), "w") as f:
    f.write('schema = 2\norganisation = "acme"\n\n[people.alex]\n\n'
            '[agents.bot-a]\nowner = "person:alex"\n')


def args(token, expected=None, title=None):
    a = {"note": NOTE, "observations": [{"category": "fact",
         "text": "probe %s lands whole" % token, "provenance": "stated", "unsourced": "agent"}]}
    if expected:
        a["expected_checksum"] = expected
    if title:
        a["title"] = title
    return a


class Session:
    def __init__(self):
        self.p = subprocess.Popen(
            [BIN, "serve", "--root", ROOT, "--as", "agent:bot-a", "--for", "person:alex"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self.id = 0
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "audit-03b-1", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.p.stdin.write((json.dumps(message) + "\n").encode())
        self.p.stdin.flush()

    def frame(self, tool, arguments):
        self.id += 1
        return {"jsonrpc": "2.0", "id": self.id, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments}}

    def request(self, method, params):
        self.id += 1
        self.send({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params})
        return self.wait(self.id)

    def wait(self, wanted):
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise SystemExit("the server closed its output")
            message = json.loads(line)
            if message.get("id") == wanted:
                return message

    def call(self, tool, arguments):
        message = self.frame(tool, arguments)
        self.send(message)
        return self.wait(message["id"])["result"]["structuredContent"]

    def close(self):
        self.p.stdin.close()
        self.p.stdout.read()
        self.p.wait(timeout=60)


def log_entries():
    entries = []
    for path in glob.glob(os.path.join(VAULT, ".exograph/writes/*/*.jsonl")):
        for line in open(path, encoding="utf-8"):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if "id" in entry:
                entries.append(entry)
    return entries


s = Session()
s.call("note_append", args("t00000a", title="Ledger"))
started = time.time()
before = s.call("read", {"note": NOTE})["loc"]["checksum"]
s.call("note_append", args("t00000b", before))
window = time.time() - started
s.close()

retried = {}  # token -> (write id of the retry, checksum both expected)
for i in range(1, ROUNDS + 1):
    token = "t%05ds" % i
    victim = Session()
    before = victim.call("read", {"note": NOTE})["loc"]["checksum"]
    victim.send(victim.frame("note_append", args(token, before)))
    time.sleep(rng.uniform(0, 1.5 * window))
    victim.p.send_signal(signal.SIGTERM if i % 2 else signal.SIGINT)
    victim.p.wait(timeout=60)
    retry = Session()
    answer = retry.call("note_append", args(token, before))
    retry.close()
    if "error" not in answer:
        retried[token] = (answer["write_id"], before)

done = subprocess.run([BIN, "sync", "--root", ROOT, "--no-fetch"], capture_output=True, text=True)
if done.returncode != 0:
    raise SystemExit("exograph sync failed: " + done.stderr)
entries = log_entries()
asker = Session()
abandoned = wrong = same_second = 0
for token, (retry_id, before) in sorted(retried.items()):
    twins = [e for e in entries if e.get("note") == NOTE and e.get("before") == before]
    if len(twins) < 2:
        continue  # the signal came before the log line: nothing was abandoned
    abandoned += 1
    found = asker.call("search", {"query": "probe %s lands" % token, "mode": "literal",
                                  "scope": ["notes"], "verbosity": "detailed"})
    hits = found.get("hits") or []
    credited = hits[0]["line"].get("write_id") if len(hits) == 1 else None
    other = [e for e in twins if e["id"] != retry_id]
    mine = [e for e in twins if e["id"] == retry_id]
    together = bool(mine and other and other[0]["time"] == mine[0]["time"])
    same_second += together
    verdict = "credited to the retry" if credited == retry_id else "WRONG"
    print("%s: abandoned %s, retry %s, same second %s, index credits %s: %s"
          % (token, other[0]["id"] if other else "?", retry_id, together, credited, verdict))
    wrong += credited != retry_id
asker.close()
print("%d signalled writes; %d left an abandoned log entry and were retried; %d of those "
      "retries fell in the same second as the abandoned entry; %d retries lost the credit"
      % (ROUNDS, abandoned, same_second, wrong))
if wrong:
    print("DEFECT REPRODUCED: the index credits a retried line to a write that never landed")
    sys.exit(1)
print("not reproduced in this run")
PY
