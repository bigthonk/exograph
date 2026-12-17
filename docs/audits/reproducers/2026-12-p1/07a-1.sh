#!/usr/bin/env bash
# Audit P1 finding P1-07a-1 (check 1.7, run A), commit b0ae803.
#
# A `path` glob of any length is accepted, and `search` matches it against every file
# of the tree at a cost of (glob segments) x (path segments) per file; src/util.rs:815
# also splits the whole glob again for each path. One call with a long glob therefore
# costs CPU in proportion to glob length times repository size, for an answer with no
# hit.
#
# The script builds a repository of 3,000 small files, mirrors and indexes it, then
# runs the same `search` through `exograph call` twice: with an ordinary glob, and with
# a glob of 60,000 `*` segments (120,001 bytes, under Linux's 128 KiB argument limit).
# Correct behaviour: the long glob is refused at once as invalid_argument on `path`.
#
# Usage: 07a-1.sh <path to the exograph binary> [files, default 3000]
# Exit 1 when the defect reproduces (the long glob is not refused and costs more than
# 10 times the ordinary call and more than 1 s of CPU), 0 when it does not.
set -u
BIN=${1:?usage: 07a-1.sh <exograph binary> [files]}
FILES=${2:-3000}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/repo" "$WORK/root/vaults/person/alex"
(
  cd "$WORK/repo" || exit 1
  git init -q -b main
  for i in $(seq 1 "$FILES"); do
    d="src/m$((i % 10))"
    mkdir -p "$d"
    printf 'pub fn price%s(x: u32) -> u32 {\n    widget(x) + %s\n}\n' "$i" "$i" > "$d/f$i.rs"
  done
  git add -A
  git -c user.name=Fixture -c user.email=fixture@example.test commit -qm "Add the price functions"
) || exit 2
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[[repo]]\nurl = "file://%s/repo"\nid = "example.test/acme/payments"\nrefs = ["main"]\n' \
  "$WORK" > "$WORK/root/exograph.toml"
"$BIN" sync --root "$WORK/root" > "$WORK/sync.json" 2>&1 || { echo "sync failed:"; cat "$WORK/sync.json"; exit 2; }

GLOB=$(printf '*/%.0s' $(seq 1 60000))x
echo "files: $FILES; long glob: ${#GLOB} bytes"

# Prints "<wall seconds> <user+sys seconds>" of one call; its output goes to $2.
timed_call() {
  local args=$1 out=$2
  local TIMEFORMAT='%R %U %S'
  { time "$BIN" call --root "$WORK/root" --as person:alex search "$args" > "$out" 2>/dev/null; } 2>&1 |
    awk '{ printf "%s %.2f\n", $1, $2 + $3 }'
}

read -r base_wall base_cpu < <(timed_call '{"query":"widget","scope":["code"],"path":"src/**/*.rs"}' "$WORK/base.json")
read -r long_wall long_cpu < <(timed_call "{\"query\":\"widget\",\"scope\":[\"code\"],\"path\":\"$GLOB\"}" "$WORK/long.json")
echo "ordinary glob: ${base_wall}s wall, ${base_cpu}s CPU; answer: $(head -c 120 "$WORK/base.json" | tr -d '\n ')"
echo "long glob:     ${long_wall}s wall, ${long_cpu}s CPU; answer: $(head -c 200 "$WORK/long.json" | tr -d '\n ')"

if grep -q '"invalid_argument"' "$WORK/long.json"; then
  echo "not reproduced: the long glob was refused"
  exit 0
fi
if awk -v b="$base_cpu" -v l="$long_cpu" 'BEGIN { exit !(l > 1.0 && l > 10 * (b > 0.01 ? b : 0.01)) }'; then
  echo "REPRODUCED: a ${#GLOB}-byte glob was accepted and cost ${long_cpu}s of CPU against ${base_cpu}s for an ordinary glob"
  exit 1
fi
echo "not reproduced: the long glob was accepted but cheap"
exit 0
