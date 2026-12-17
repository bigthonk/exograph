#!/usr/bin/env bash
# Audit P1 finding P1-07b-4, on commit b0ae803: a note over 8 MiB vanishes without a
# word. Search leaves it out, `read` answers not_found, and no tool reports that a
# note was skipped.
#
#   07b-4.sh <path to the exograph binary>
#
# Needs bash and dd. Works in a mktemp -d directory and removes it. The note is
# sparse, so it takes no disk space.
#
# person/alex/big.md starts with one observation and is 8 MiB + 1 byte long. The script
# runs `exograph sync`, then `read` and `note_append` of that note and `status`, and
# prints each answer's error code or the vault counts.
#
# The defect: MAX_NOTE_BYTES (src/vault/index.rs:23) leaves the note out of the index
# and counts it in the catalog, but the count is in no answer, and `read` says the note
# does not exist (contract 3.3: not_found is "no such ... note"), while `note_append`
# to the same path says it exists and is too large.
#
# The owner decided on 2026-12-14 to keep not_found for such a note, with contract 3.3
# saying so plainly, and to count the note in `status`. So the script checks that
# decision: it exits 1 when read answers not_found without saying the note is over the
# size limit, or when status does not count it under vault.skipped.oversize; 0
# otherwise. (On b0ae803 it exits 1.)
set -u
BIN=${1:?usage: 07b-4.sh <path to the exograph binary>}
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
R=$W/root
mkdir -p "$R/vaults/org" "$R/vaults/person/alex"
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.test-agent]\nowner = "person:alex"\n' > "$R/exograph.toml"
printf '# Big\n\n## Observations\n- [fact] the okapi line (2026-01-01)\n' > "$R/vaults/person/alex/big.md"
dd if=/dev/zero of="$R/vaults/person/alex/big.md" bs=1 count=0 seek=$((8 * 1024 * 1024 + 1)) 2> /dev/null
"$BIN" sync --root "$R" > "$W/sync" 2>&1 || { echo "sync failed"; cat "$W/sync"; exit 2; }

code() { grep -o '"code": *"[a-z_]*"' "$W/out" | head -1 | sed 's/.*"\([a-z_]*\)"$/\1/'; }
"$BIN" call --root "$R" --as person:alex read '{"note":"big.md"}' > "$W/out" 2> /dev/null
read_code=$(code)
read_says_size=$(grep -c 'larger than 8 MiB' "$W/out")
"$BIN" call --root "$R" --as person:alex search '{"query":"okapi","scope":["notes"]}' > "$W/out" 2> /dev/null
hits=$(grep -c '"note":' "$W/out")
"$BIN" call --root "$R" --as agent:test-agent --for person:alex note_append \
  '{"note":"big.md","observations":[{"category":"fact","text":"more","provenance":"stated","unsourced":"agent"}]}' > "$W/out" 2> /dev/null
append_msg=$(grep -o '"message": *"\([^"\\]\|\\.\)*"' "$W/out" | head -1)
append_code=$(code)
"$BIN" call --root "$R" --as person:alex status '{}' > "$W/out" 2> /dev/null
vault=$(tr -d ' \n' < "$W/out" | grep -o '"vault":{[^}]*}[^}]*}*')
oversize=$(tr -d ' \n' < "$W/out" | grep -c '"skipped":{"oversize":1,')
echo "read big.md:        $read_code"
echo "search okapi:       $hits hits"
echo "note_append big.md: $append_code $append_msg"
echo "status vault:       $vault"
if [ "$read_code" = "not_found" ] && [ "$read_says_size" -eq 0 ]; then
  echo "DEFECT: read says a note that exists does not exist"
  exit 1
fi
if [ "$oversize" -eq 0 ]; then
  echo "DEFECT: status does not count the note it left out"
  exit 1
fi
echo "no defect"
exit 0
