#!/usr/bin/env bash
# Audit P1, check 1.3 run A, commit b0ae803: evidence, not a finding.
#
# A hosted client opens a session, sends note_append while another writer holds the
# root's write lock, and hangs up after 1.5 s (curl --max-time). The script shows that
# the server closes its side of the connection at once (no TCP socket of the server is
# left but the listening one), so the HTTP side of the call is gone, and that the note
# still lands once the lock is freed: the write runs in rmcp's handler task and in
# spawn_blocking, not in the connection's future.
#
# Usage: 03a-http-hangup.sh <path to the exograph binary>   (needs bash, curl, perl, lsof)
# Exits 0 when the write lands after the hang-up, 1 when it does not.
set -u
BIN=${1:?usage: 03a-http-hangup.sh <exograph binary>}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
W=$(mktemp -d); R=$W/root; mkdir -p "$R"
S=; trap '[ -n "$S" ] && kill "$S" 2>/dev/null; rm -rf "$W"' EXIT
printf 'schema = 2\norganisation = "o"\n\n[people.alice]\n' >"$R/exograph.toml"
TOK=$("$BIN" credential issue --root "$R" --as person:alice 2>/dev/null | perl -ne 'print $1 if /"token":\s*"([^"]+)"/')
"$BIN" serve --root "$R" --http 127.0.0.1:0 2>"$W/err" >/dev/null & S=$!
for _ in $(seq 100); do grep -q 'over HTTP at' "$W/err" && break; sleep 0.1; done
ADDR=$(perl -ne 'print $1 if m{over HTTP at http://([^/]+)/mcp}' "$W/err")
H=(-H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream')
SID=$(curl -s -D - -o /dev/null "${H[@]}" "http://$ADDR/mcp" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"x","version":"1"}}}' | perl -ne 'print $1 if /^mcp-session-id:\s*(\S+)/i')
S2=(-H "Mcp-Session-Id: $SID" -H 'MCP-Protocol-Version: 2025-06-18')
curl -s -o /dev/null "${H[@]}" "${S2[@]}" "http://$ADDR/mcp" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
perl -e 'open(F, ">>", $ARGV[0]) or die; flock(F, 2) or die; $| = 1; print "locked\n"; sleep 6' "$R/.lock" >"$W/locker" & L=$!
while ! grep -q locked "$W/locker"; do sleep 0.05; done
curl -s -o /dev/null --max-time 1.5 "${H[@]}" "${S2[@]}" "http://$ADDR/mcp" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"note_append","arguments":{"note":"h.md","title":"H","observations":[{"category":"fact","text":"sent then hung up","provenance":"stated","unsourced":"t"}]}}}'
echo "curl exit status $? (28 = it gave up and hung up)"
sleep 0.5
OPEN=$(lsof -nP -a -p "$S" -iTCP 2>/dev/null | grep -vc LISTEN)
echo "server TCP connections 0.5 s after the hang-up, lock still held: $((OPEN > 0 ? OPEN - 1 : 0))"
wait "$L"
for _ in $(seq 100); do grep -q 'sent then hung up' "$R/vaults/person/alice/h.md" 2>/dev/null && break; sleep 0.1; done
if grep -q 'sent then hung up' "$R/vaults/person/alice/h.md" 2>/dev/null; then
  echo "PASS: the write of the client that hung up landed once the lock was free"
  exit 0
fi
echo "FAIL: the write of the client that hung up did not land"
exit 1
