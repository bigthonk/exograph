#!/usr/bin/env bash
# Audit P0, check 0.12, finding P0-12b-2, as a stdio MCP session (commit 82c8c3f).
#
# A lease-holding `exograph serve` writes a note while the catalog is read-only. The
# write lands and is answered as a success, which is true. The failed index pass leaves
# the catalog's SQLite side file (-wal or -shm) read-only. The owner restores the
# catalog's mode; for the rest of the session the indexer fails on every pass, search
# answers "no hits" for the new line without an error, and status reports a healthy
# vault with the old line count. Only the server's standard error says anything.
#
# Usage: 12b-2.sh <path to the exograph binary>
# Exit 1 when the defect reproduces (the landed line is still not found after the fault
# is gone), 0 when it does not.
set -u
BIN=${1:?usage: 12b-2.sh <exograph binary>}
WORK=$(mktemp -d)
trap 'chmod -R u+w "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT
R=$WORK/root
mkdir -p "$R"
cat > "$R/exograph.toml" <<'TOML'
schema = 2
organisation = "acme"

[people.alex]

[agents.bot]
owner = "person:alex"
TOML
export GIT_CONFIG_GLOBAL=/dev/null
# A first note and a first index; the catalog is closed afterwards, with no side files.
"$BIN" call --root "$R" --as agent:bot --for person:alex note_append \
  '{"note":"p.md","title":"P","observations":[{"category":"fact","text":"alpha zebra","provenance":"stated","unsourced":"agent"}]}' >/dev/null
"$BIN" sync --root "$R" --no-fetch >/dev/null
echo "index files before: $(ls "$R/index" | tr '\n' ' ')"
chmod 444 "$R/index/catalog-v1.sqlite"

python3 -I - "$BIN" "$R" <<'PY'
import hashlib, json, os, subprocess, sys, threading, time
binary, root = sys.argv[1], sys.argv[2]
p = subprocess.Popen([binary, "serve", "--root", root, "--as", "agent:bot", "--for", "person:alex"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
err = []
threading.Thread(target=lambda: [err.append(l) for l in p.stderr], daemon=True).start()
n = [0]
def rpc(method, params):
    n[0] += 1
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n[0], "method": method, "params": params}) + "\n"); p.stdin.flush()
    while True:
        d = json.loads(p.stdout.readline())
        if d.get("id") == n[0]:
            return d
def call(tool, args):
    res = rpc("tools/call", {"name": tool, "arguments": args})["result"]
    return res.get("isError", False), res.get("structuredContent") or json.loads(res["content"][0]["text"])
rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}})
p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"); p.stdin.flush()
note = os.path.join(root, "vaults/person/alex/p.md")
checksum = "sha256:" + hashlib.sha256(open(note, "rb").read()).hexdigest()
bad, answer = call("note_append", {"note": "p.md", "expected_checksum": checksum,
    "observations": [{"category": "fact", "text": "bravo yak", "provenance": "stated", "unsourced": "agent"}]})
print("note_append under the fault: isError=%s write_id=%s" % (bad, answer.get("write_id")))
print("line on disk:", "bravo yak" in open(note).read())
os.chmod(os.path.join(root, "index/catalog-v1.sqlite"), 0o600)
print("catalog mode restored; side files:", {f: oct(os.stat(os.path.join(root, "index", f)).st_mode & 0o777) for f in sorted(os.listdir(os.path.join(root, "index"))) if "sqlite-" in f})
time.sleep(20)
bad, found = call("search", {"query": "yak"})
print("search 20 s after the fault is gone: isError=%s hits=%d" % (bad, len(found.get("hits", []))))
bad, status = call("status", {})
print("status: isError=%s vault=%s" % (bad, json.dumps(status.get("vault"))))
p.stdin.close()
try:
    p.wait(timeout=30)
except subprocess.TimeoutExpired:
    p.kill()
failures = [l.strip() for l in err if "could not" in l]
print("server stderr: %d 'could not ...' lines, last: %s" % (len(failures), failures[-1] if failures else None))
sys.exit(1 if len(found.get("hits", [])) == 0 else 0)
PY
status=$?
if [ $status -eq 1 ]; then echo "REPRODUCED: the landed line is not searchable after the fault is gone, and no answer says so"; exit 1; fi
if [ $status -ne 0 ]; then echo "the reproducer itself failed (status $status)"; exit 2; fi
echo "not reproduced"; exit 0
