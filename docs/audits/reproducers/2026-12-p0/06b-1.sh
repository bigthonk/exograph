#!/usr/bin/env bash
# Audit P0 finding P0-06b-1, on commit 82c8c3f: a read beside the process that creates
# the index fails with `internal` ("sqlite: no such table: meta").
#
#   06b-1.sh <path to the exograph binary> [trials]
#
# Each trial removes <root>/index (the contract, section 1: "rm -rf index/ is always
# safe"; on the first trial there is none yet), then starts `exograph sync --no-fetch`,
# which creates the index again, and at the same instant three loops of
# `exograph call ... read` of a note that exists. A read must answer with the note, or
# with a code of the contract. The script counts the reads that answer `internal`.
#
# Exits 1 when at least one read failed that way (the defect reproduces), 0 when none
# did. Works in a mktemp -d directory and starts no server.
set -u
BIN=${1:?usage: 06b-1.sh <path to the exograph binary> [trials]}
TRIALS=${2:-40}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
ROOT="$WORK/root"
mkdir -p "$ROOT"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n' > "$ROOT/exograph.toml"
AS=(--as agent:bot-a --for person:alex)

"$BIN" call --root "$ROOT" "${AS[@]}" note_append \
  '{"note":"seed.md","title":"Seed","observations":[{"category":"fact","text":"a line that exists","provenance":"stated","unsourced":"agent"}]}' \
  > /dev/null || { echo "the seed write failed"; exit 2; }

reads=0
failed=0
trials_hit=0
for trial in $(seq 1 "$TRIALS"); do
  rm -rf "$ROOT/index"
  out="$WORK/trial-$trial"
  mkdir -p "$out"
  "$BIN" sync --root "$ROOT" --no-fetch > "$out/sync" 2>&1 &
  sync_pid=$!
  for loop in 1 2 3; do
    (
      for n in $(seq 1 12); do
        "$BIN" call --root "$ROOT" "${AS[@]}" read '{"note":"seed.md"}' > "$out/read-$loop-$n" 2>&1
      done
    ) &
  done
  wait
  wait "$sync_pid" 2>/dev/null
  n_reads=$(ls "$out" | grep -c '^read-')
  n_failed=$(grep -l '"code": "internal"' "$out"/read-* 2>/dev/null | wc -l | tr -d ' ')
  reads=$((reads + n_reads))
  failed=$((failed + n_failed))
  if [ "$n_failed" -gt 0 ]; then
    trials_hit=$((trials_hit + 1))
    if [ "$trials_hit" -eq 1 ]; then
      echo "the first failed read (trial $trial):"
      sed "s#$ROOT#<root>#g" "$(grep -l '"code": "internal"' "$out"/read-* | head -1)"
    fi
  fi
done
other=$(grep -L -e '"checksum": "sha256:' -e '"code": "internal"' "$WORK"/trial-*/read-* 2>/dev/null | wc -l | tr -d ' ')
echo "06b-1: $failed of $reads reads answered internal, in $trials_hit of $TRIALS trials; reads that answered neither the note nor internal: $other"
if [ "$failed" -gt 0 ]; then
  echo "06b-1: the defect reproduces"
  exit 1
fi
echo "06b-1: the defect does not reproduce"
exit 0
