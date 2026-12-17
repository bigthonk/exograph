#!/usr/bin/env bash
# Audit P1 finding P1-07b-1, on commit b0ae803: wiki-links on one note line cost the
# square of their number, in every vault pass and in every `read` of the note.
#
#   07b-1.sh <path to the exograph binary> [number of links, default 200000]
#
# Needs bash and awk. Works in a mktemp -d directory and removes it.
#
# Two roots hold the same note of N wiki-links `[[t]]` in person/alex: once all on one
# observation line, once one link per line. The note is far under the 8 MiB limit
# (1.2 MB for 200,000 links). For each root it times, as CPU seconds of the child,
# `exograph sync` (the vault pass, which rebuilds every vault at once) and
# `exograph call read` of the note.
#
# The defect: parse_line (src/vault/parse.rs:304-307) checks each link against every
# span found before it on the same line, so one line of N links costs N*N/2 checks.
# Exits 1 when the one-line sync takes more than 5 times the CPU of the separate-lines
# sync plus one second, 0 otherwise.
set -u
BIN=${1:?usage: 07b-1.sh <path to the exograph binary> [links]}
N=${2:-200000}
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT

make_root() { # <dir> <1: all links on one line, 0: one link per line>
  local r=$1 one=$2
  mkdir -p "$r/vaults/org" "$r/vaults/person/alex"
  printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n' > "$r/exograph.toml"
  printf '# Control\n\n## Observations\n- [fact] the zebra line (2026-01-01)\n' > "$r/vaults/org/control.md"
  awk -v n="$N" -v one="$one" 'BEGIN {
    sep = one ? " " : "\n"
    printf "# L\n\n## Observations\n- [fact] okapi "
    for (i = 0; i < n; i++) printf "[[t]]%s", sep
    printf " (2026-01-01)\n" }' > "$r/vaults/person/alex/links.md"
}

cpu() { # <label> <command...>: prints the child's user+system CPU seconds
  local label=$1; shift
  local t
  t=$( { TIMEFORMAT='%U %S'; time "$@" > "$W/out" 2> "$W/err"; } 2>&1 )
  local st=$?
  awk -v t="$t" -v l="$label" -v st="$st" 'BEGIN { split(t, a, " "); printf "%s %.2f\n", l, a[1] + a[2] > "/dev/stderr"; printf "%.2f", a[1] + a[2] }'
}

make_root "$W/many" 0
make_root "$W/one" 1
echo "note of $N links: $(wc -c < "$W/one/vaults/person/alex/links.md" | tr -d ' ') bytes"
many_sync=$(cpu "sync, one link per line (CPU s):" "$BIN" sync --root "$W/many")
one_sync=$(cpu "sync, all links on one line (CPU s):" "$BIN" sync --root "$W/one")
grep -q '"ok": true' "$W/out" || { echo "the one-line sync did not succeed:"; cat "$W/out" "$W/err"; }
cpu "read, one link per line (CPU s):" "$BIN" call --root "$W/many" --as person:alex read '{"note":"links.md"}' > /dev/null
cpu "read, all links on one line (CPU s):" "$BIN" call --root "$W/one" --as person:alex read '{"note":"links.md"}' > /dev/null

if awk -v one="$one_sync" -v many="$many_sync" 'BEGIN { exit !(one > 5 * many + 1) }'; then
  echo "DEFECT: the one-line sync took ${one_sync} s of CPU against ${many_sync} s for the same links on separate lines"
  exit 1
fi
echo "no defect: ${one_sync} s against ${many_sync} s"
exit 0
