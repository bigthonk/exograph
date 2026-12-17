#!/usr/bin/env bash
# Audit P1 finding P1-10a-1 (check 1.10, run A), commit b0ae803.
#
# The note parser checks each wiki link of a line against every link found before it
# on the same line (src/vault/parse.rs:304; anchors likewise at :273), so a line with n
# links costs n squared. The indexer reads a vault file whole up to 8 MiB
# (MAX_NOTE_BYTES, src/vault/index.rs:23) and every vault pass parses every note again:
# `exograph sync`, the server's indexer, and the pass after each `note_append` in a
# session that holds the lease.
#
# The script makes three roots whose vault holds one note of links: n links all on one
# line, 2n links all on one line, and 2n links one per line (the same bytes as the
# second). It times `exograph sync` on each. Correct behaviour: doubling the links
# about doubles the time, and one line costs about what many lines cost.
#
# Usage: 10a-1.sh <path to the exograph binary> [n, default 200000]
# Exit 1 when the defect reproduces (2n links on one line take more than 3 s, more than
# 3 times n links on one line, and more than 5 times 2n links one per line), 0 when it
# does not, 2 on a setup error.
set -u
BIN=${1:?usage: 10a-1.sh <exograph binary> [n]}
N=${2:-200000}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# make_root <name> <links> <separator>
make_root() {
  local name=$1 links=$2 sep=$3
  mkdir -p "$WORK/$name/vaults/person/alex"
  printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n' > "$WORK/$name/exograph.toml"
  {
    printf '# Links\n\n'
    awk -v n="$links" -v sep="$sep" 'BEGIN { for (i = 0; i < n; i++) printf "[[a]]%s", sep }'
    printf '\n'
  } > "$WORK/$name/vaults/person/alex/big.md"
}
make_root one_n "$N" ' '
make_root one_2n "$((2 * N))" ' '
make_root spread_2n "$((2 * N))" '\n'
for r in one_n one_2n spread_2n; do
  echo "$r: $(wc -c < "$WORK/$r/vaults/person/alex/big.md" | tr -d ' ') bytes, $(wc -l < "$WORK/$r/vaults/person/alex/big.md" | tr -d ' ') lines"
done

# Prints the wall seconds of one `sync` of root $1; its output goes to $1.json.
timed_sync() {
  local TIMEFORMAT='%R'
  { time "$BIN" sync --root "$WORK/$1" > "$WORK/$1.json" 2>&1; } 2>&1
}

for r in one_n one_2n spread_2n; do
  t=$(timed_sync "$r") || true
  grep -q '"notes"' "$WORK/$r.json" || { echo "sync of $r failed:"; head -c 400 "$WORK/$r.json"; exit 2; }
  printf -v "t_$r" '%s' "$t"
  echo "sync $r: ${t}s; vault: $(tr -d ' \n' < "$WORK/$r.json" | grep -o '"vault":{[^}]*}' | head -1)"
done

if awk -v a="$t_one_n" -v b="$t_one_2n" -v c="$t_spread_2n" \
  'BEGIN { exit !(b > 3.0 && b > 3 * a && b > 5 * (c > 0.05 ? c : 0.05)) }'; then
  echo "REPRODUCED: $((2 * N)) links on one line took ${t_one_2n}s, against ${t_one_n}s for $N on one line and ${t_spread_2n}s for $((2 * N)) one per line"
  exit 1
fi
echo "not reproduced"
exit 0
