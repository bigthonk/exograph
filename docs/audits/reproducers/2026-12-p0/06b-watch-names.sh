#!/usr/bin/env bash
# Audit P0, check 0.6, run B: which lock, lease and temporary files exist under a root
# while writes are made. Written against commit 82c8c3f.
#
#   06b-watch-names.sh <path to the exograph binary> [writes]
#
# Two `exograph call` writers append to one note and create notes, `exograph sync` runs
# beside them, and `git add -A && git commit` runs in the vault as a hosted server's
# commit does. Meanwhile the root is listed over and over, and every file whose name
# holds "lock" or "lease", or ends in .tmp, -wal, -shm or -journal, is recorded, with
# runs of hex digits written as <hex> and the notes under own/ as <note>. Prints the names seen, and the ones still there
# at the end. Evidence only: always exits 0. Works in a mktemp -d directory.
set -u
BIN=${1:?usage: 06b-watch-names.sh <path to the exograph binary> [writes]}
WRITES=${2:-150}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
ROOT="$WORK/root"
mkdir -p "$ROOT"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n\n[agents.bot-b]\nowner = "person:alex"\n' > "$ROOT/exograph.toml"
VAULT="$ROOT/vaults/person/alex"
line() { printf '{"category":"fact","text":"%s","provenance":"stated","unsourced":"agent"}' "$1"; }

"$BIN" call --root "$ROOT" --as agent:bot-a --for person:alex note_append \
  "{\"note\":\"n.md\",\"title\":\"N\",\"observations\":[$(line seed)]}" > /dev/null || exit 2

names() {
  (cd "$ROOT" && find . -type f \( -name '*lock*' -o -name '*lease*' -o -name '*.tmp' -o -name '*-wal' -o -name '*-shm' -o -name '*-journal' \) \
     -not -path './vaults/*/.git/objects/*' -not -path './vaults/*/.git/hooks/*' 2>/dev/null) \
    | sed -E 's/[0-9a-f]{8,}/<hex>/g; s#own/\.[ab][0-9]+\.md#own/.<note>.md#'
}

touch "$WORK/running"
( while [ -e "$WORK/running" ]; do names >> "$WORK/seen"; done ) &
watcher=$!
( while [ -e "$WORK/running" ]; do "$BIN" sync --root "$ROOT" --no-fetch > /dev/null 2>&1; done ) &
( while [ -e "$WORK/running" ]; do
    git -C "$VAULT" -c user.name=o -c user.email=o@example.invalid add -A > /dev/null 2>&1 \
      && git -C "$VAULT" -c user.name=o -c user.email=o@example.invalid commit -q -m tick > /dev/null 2>&1
  done ) &
for who in a b; do
  (
    for n in $(seq 1 "$WRITES"); do
      sum=$("$BIN" call --root "$ROOT" --as agent:bot-$who --for person:alex read '{"note":"n.md"}' 2>/dev/null \
            | sed -n 's/.*"checksum": "\(sha256:[0-9a-f]*\)".*/\1/p' | head -1)
      "$BIN" call --root "$ROOT" --as agent:bot-$who --for person:alex note_append \
        "{\"note\":\"n.md\",\"expected_checksum\":\"$sum\",\"observations\":[$(line "w $who $n")]}" > /dev/null 2>&1
      "$BIN" call --root "$ROOT" --as agent:bot-$who --for person:alex note_append \
        "{\"note\":\"own/$who$n.md\",\"title\":\"Own $who $n\",\"observations\":[$(line "o $who $n")]}" > /dev/null 2>&1
    done
  ) &
  eval "writer_$who=$!"
done
wait "$writer_a" "$writer_b"
rm -f "$WORK/running"
wait

echo "names seen under the root while $((WRITES * 4)) writes were tried (times listed, name):"
sort "$WORK/seen" | uniq -c | sort -rn
echo "still there at the end:"
names | sort
exit 0
