#!/usr/bin/env bash
# Audit P1 finding P1-07b-3, on commit b0ae803 (confirms P0 hypothesis H-02a-4): a
# write-log line is read into memory whole, however long, on every vault pass.
#
#   07b-3.sh <path to the exograph binary> [MiB, default 512]
#
# Needs bash, dd and ps. Works in a mktemp -d directory and removes it. The log file
# is sparse, so it takes no disk space.
#
# A vault holds one write-log file, .exograph/writes/2026-12/000000000000.jsonl, of
# M MiB of zero bytes with no newline: one line. It runs `exograph sync` with no such
# file and with it, sampling the child's resident set size with ps every 20 ms.
#
# The defect: read_log (src/vault/writelog.rs:389-395) reads each line with
# read_until and no limit. Notes are refused past 8 MiB and author records past
# 64 KiB; nothing limits the log. Exits 1 when the sync with the file peaks above
# 128 MiB, 0 otherwise.
set -u
BIN=${1:?usage: 07b-3.sh <path to the exograph binary> [MiB]}
M=${2:-512}
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT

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

make_root() { # <dir>
  mkdir -p "$1/vaults/org" "$1/vaults/person/alex/.exograph/writes/2026-12"
  printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n' > "$1/exograph.toml"
  printf '# Control\n\n## Observations\n- [fact] the zebra line (2026-01-01)\n' > "$1/vaults/org/control.md"
}
make_root "$W/plain"
make_root "$W/log"
dd if=/dev/zero of="$W/log/vaults/person/alex/.exograph/writes/2026-12/000000000000.jsonl" \
  bs=1048576 count=0 seek="$M" 2> /dev/null

plain=$(peak "$BIN" sync --root "$W/plain")
withlog=$(peak "$BIN" sync --root "$W/log")
ok=$(grep -c '"ok": true' "$W/out")
echo "sync without a log: peak ${plain} KiB"
echo "sync with one log line of ${M} MiB: peak ${withlog} KiB (sync ok: ${ok})"
if [ "$withlog" -gt $((128 * 1024)) ]; then
  echo "DEFECT: the vault pass read the ${M} MiB line whole"
  exit 1
fi
echo "no defect"
exit 0
