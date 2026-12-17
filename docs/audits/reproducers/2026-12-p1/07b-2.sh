#!/usr/bin/env bash
# Audit P1 finding P1-07b-2, on commit b0ae803: one note search holds every matching
# line of every note in reach in memory before it cuts the answer to `limit`.
#
#   07b-2.sh <path to the exograph binary> [number of notes, default 1000]
#
# Needs bash, awk and ps. Works in a mktemp -d directory and removes it.
#
# The org vault gets N ordinary notes of 100 observation lines each (about 12 KB a
# note), every line holding the word "service". After `exograph sync`, it runs
# `exograph call search` for that word with limit 1, and for a word no note holds,
# and samples the child's resident set size with ps every 20 ms.
#
# The defect: search_found (src/vault/query.rs:926-1222) makes a hit for every
# matching line, with its own copies of vault, path and location, and ranks and pages
# only after the whole list is built. Exits 1 when the search for one hit peaks above
# four times the size of the notes plus 64 MiB, 0 otherwise.
set -u
BIN=${1:?usage: 07b-2.sh <path to the exograph binary> [notes]}
N=${2:-1000}
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
R=$W/root
mkdir -p "$R/vaults/org" "$R/vaults/person/alex"
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n' > "$R/exograph.toml"
awk -v n="$N" -v dir="$R/vaults/org" 'BEGIN {
  for (i = 0; i < n; i++) {
    f = sprintf("%s/n%05d.md", dir, i)
    printf "# Service %d\n\n## Observations\n", i > f
    for (j = 0; j < 100; j++)
      printf "- [fact] the service %d answers request %d within the agreed time (unsourced - owner fiat, review) (2026-01-01)\n", i, j > f
    close(f)
  } }'
bytes=$(cat "$R"/vaults/org/*.md | wc -c | tr -d ' ')
"$BIN" sync --root "$R" > "$W/sync" 2>&1 || { echo "sync failed"; cat "$W/sync"; exit 2; }

peak() { # <command...>: runs it, prints the peak RSS in KiB; output in $W/out
  "$@" > "$W/out" 2> "$W/err" &
  local pid=$! top=0 r
  while kill -0 "$pid" 2> /dev/null; do
    r=$(ps -o rss= -p "$pid" 2> /dev/null | tr -d ' ')
    if [ -n "$r" ] && [ "$r" -gt "$top" ]; then top=$r; fi
    sleep 0.02
  done
  wait "$pid"
  echo "$top"
}

rare=$(peak "$BIN" call --root "$R" --as person:alex search '{"query":"zzzqqq","mode":"literal"}')
common=$(peak "$BIN" call --root "$R" --as person:alex search '{"query":"service","mode":"literal","limit":1}')
answer=$(wc -c < "$W/out" | tr -d ' ')
budget=$(( (4 * bytes + 64 * 1024 * 1024) / 1024 ))
echo "$N notes, $bytes bytes, $((N * 100)) matching lines"
echo "search for a word no note holds: peak ${rare} KiB"
echo "search for 'service', limit 1:   peak ${common} KiB, answer ${answer} bytes (budget ${budget} KiB)"
if [ "$common" -gt "$budget" ]; then
  echo "DEFECT: one search for one hit peaked at ${common} KiB over ${bytes} bytes of notes"
  exit 1
fi
echo "no defect"
exit 0
