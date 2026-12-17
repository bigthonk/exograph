#!/usr/bin/env bash
# Audit P0, check 0.2, run A, finding P0-02a-5 (commit 82c8c3f).
#
# An author record is a small file, <vault>/.exograph/authors/<8 hex digits>.md. The
# indexer refuses one larger than 64 KiB. Two other readers of the same file have no
# size limit and read it whole into memory:
#   - a query that shows the author of a note line whose stamp names the id
#     (src/vault/query.rs:287), and
#   - a write by the author whose id the file carries (src/vault/authors.rs:582, :638).
# This script puts a 512 MiB file of zeros at such a name (sparse on disk; a file of
# zeros compresses to a small git object) and measures the peak memory of one `read`
# call and one `note_append` call against the same calls with a 10-byte file there.
#
# usage: 02a-1.sh <path to the exograph binary>
# exit 1: the defect reproduces (peak memory grows by more than half the file's size)
# exit 0: it does not
set -u
BIN=${1:?usage: 02a-1.sh <path to the exograph binary>}
BIG_BYTES=$((512 * 1024 * 1024))
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# Peak resident memory of a command, in bytes. macOS: `time -l` prints bytes; Linux:
# `time -v` prints kilobytes.
peak() {
  local log="$WORK/time.log"
  if /usr/bin/time -l true >/dev/null 2>&1; then
    /usr/bin/time -l "$@" >"$WORK/out.json" 2>"$log"
    awk '/maximum resident set size/ {print $1}' "$log"
  else
    /usr/bin/time -v "$@" >"$WORK/out.json" 2>"$log"
    awk -F: '/Maximum resident set size/ {print $2 * 1024}' "$log"
  fi
}

new_root() {
  local root="$1"
  mkdir -p "$root/vaults/person/alex/.exograph/authors" "$root/vaults/org"
  printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n' >"$root/exograph.toml"
}

status=0

# ---- 1. read: a note line stamped with the id of the large record -------------------
for size in small big; do
  root="$WORK/read-$size"
  new_root "$root"
  printf '# N\n\n## Observations\n\n- [fact] a stamped line #stated (by:x@deadbeef 2026-12-01)\n' \
    >"$root/vaults/person/alex/n.md"
  record="$root/vaults/person/alex/.exograph/authors/deadbeef.md"
  if [ "$size" = big ]; then
    dd if=/dev/zero of="$record" bs=1 count=0 seek="$BIG_BYTES" 2>/dev/null
  else
    printf 'not a rec\n' >"$record"
  fi
  "$BIN" sync --root "$root" --no-fetch >/dev/null 2>&1
  eval "read_$size=\$(peak \"\$BIN\" call --root \"\$root\" --as person:alex read '{\"note\":\"n.md\",\"verbosity\":\"detailed\"}')"
  head -c 200 "$WORK/out.json"; echo
done
echo "read, 10-byte record:   peak memory $read_small bytes"
echo "read, 512 MiB record:   peak memory $read_big bytes"
if [ $((read_big - read_small)) -gt $((BIG_BYTES / 2)) ]; then
  echo "DEFECT: read loaded the whole record file (query.rs:287 has no size limit)"
  status=1
fi

# ---- 2. note_append: the writer's own record replaced by a large file ---------------
for size in small big; do
  root="$WORK/write-$size"
  new_root "$root"
  "$BIN" call --root "$root" --as person:alex note_append \
    '{"note":"a.md","title":"A","observations":[{"category":"fact","text":"one","provenance":"stated","unsourced":"audit"}]}' \
    >"$WORK/first.json" 2>/dev/null
  record=$(ls "$root"/vaults/person/alex/.exograph/authors/*.md 2>/dev/null | head -1)
  if [ -z "$record" ] || [ ! -f "$record" ]; then
    echo "could not find the author record of the first write"; exit 2
  fi
  if [ "$size" = big ]; then
    rm "$record"
    dd if=/dev/zero of="$record" bs=1 count=0 seek="$BIG_BYTES" 2>/dev/null
  else
    printf 'not a rec\n' >"$record"
  fi
  eval "write_$size=\$(peak \"\$BIN\" call --root \"\$root\" --as person:alex note_append '{\"note\":\"b.md\",\"title\":\"B\",\"observations\":[{\"category\":\"fact\",\"text\":\"two\",\"provenance\":\"stated\",\"unsourced\":\"audit\"}]}')"
  head -c 200 "$WORK/out.json"; echo
done
echo "note_append, 10-byte record: peak memory $write_small bytes"
echo "note_append, 512 MiB record: peak memory $write_big bytes"
if [ $((write_big - write_small)) -gt $((BIG_BYTES / 2)) ]; then
  echo "DEFECT: note_append loaded the whole record file (authors.rs:582 and :638 have no size limit)"
  status=1
fi

[ "$status" = 0 ] && echo "not reproduced: peak memory did not follow the size of the record file"
exit "$status"
