#!/usr/bin/env bash
# Audit P0, check 0.2 run B, finding P0-02b-1 (write outside the vault), commit 82c8c3f.
#
#   docs/audits/reproducers/2026-12-p0/02b-1.sh <path to the exograph binary>
#
# A vault directory under vaults/ that is a symbolic link: here vaults/person/alex is a
# link to bea, the vault of a person alex cannot reach. One stdio session of
# `exograph serve` as person:alex reads a note (served through the link, finding
# P0-02b-3) and then writes a note to the vault org. The server logs what the session
# read into the vault the read note "belongs to", through the link: a file appears in
# bea's vault.
#
# Exit status: 1 when the defect reproduces (a file was created in bea's vault),
# 0 when it does not, 2 when the script could not run the session.
set -u
BIN="${1:?usage: 02b-1.sh <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac
W="$(mktemp -d)" || exit 2
SERVER=""
cleanup() {
  if [ -n "$SERVER" ]; then kill "$SERVER" 2>/dev/null; fi
  rm -rf "$W"
}
trap cleanup EXIT

mkdir -p "$W/root/vaults/org" "$W/root/vaults/person/bea"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[people.bea]\n' > "$W/root/exograph.toml"
printf '# Diary\n\n- [fact] bea-private-words #stated\n' > "$W/root/vaults/person/bea/diary.md"
ln -s bea "$W/root/vaults/person/alex"
before="$(cd "$W/root/vaults/person/bea" && find . | sort)"

mkfifo "$W/in" || exit 2
"$BIN" serve --root "$W/root" --as person:alex < "$W/in" > "$W/out.txt" 2> "$W/err.txt" &
SERVER=$!
exec 3> "$W/in"
answered() {  # waits up to 120 s for the answer to request $1
  for _ in $(seq 1 1200); do
    if grep -q "\"id\":$1[,}]" "$W/out.txt"; then return 0; fi
    sleep 0.1
  done
  echo "the server did not answer request $1" >&2
  cat "$W/err.txt" >&2
  exit 2
}
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"audit-p0-02b","version":"0"}}}' >&3
answered 1
printf '%s\n' '{"jsonrpc":"2.0","method":"notifications/initialized"}' >&3
printf '%s\n' '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"read","arguments":{"note":"diary.md"}}}' >&3
answered 2
printf '%s\n' '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"note_append","arguments":{"vault":"org","note":"made.md","title":"Made","observations":[{"category":"fact","text":"hello","provenance":"stated","unsourced":"agent"}]}}}' >&3
answered 3
exec 3>&-
for _ in $(seq 1 100); do
  if ! kill -0 "$SERVER" 2>/dev/null; then break; fi
  sleep 0.1
done
kill "$SERVER" 2>/dev/null
wait "$SERVER" 2>/dev/null
SERVER=""

after="$(cd "$W/root/vaults/person/bea" && find . | sort)"
echo "bea's vault before the session:"
echo "$before" | sed 's/^/  /'
echo "bea's vault after the session:"
echo "$after" | sed 's/^/  /'
if [ "$before" != "$after" ]; then
  echo "the log line written into bea's vault:"
  cat "$W"/root/vaults/person/bea/.exograph/writes/*/*.jsonl 2>/dev/null | sed 's/^/  /'
  echo "REPRODUCED: a session of person:alex created files in the vault person/bea"
  exit 1
fi
echo "not reproduced: bea's vault is unchanged"
exit 0
