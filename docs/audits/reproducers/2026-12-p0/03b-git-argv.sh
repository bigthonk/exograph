#!/bin/bash
# Audit P0, check 0.3 run B: evidence, not a defect.
#
# Records the argument list of every git process the server starts, by putting a
# recording `git` first on the PATH, while it syncs (clone, fetch, no fetch), answers
# every tool, writes notes in local mode, and runs hosted and stdio for a few seconds.
#
#   docs/audits/reproducers/2026-12-p0/03b-git-argv.sh <path to the exograph binary>
#
# Prints the record with the temporary directory written as <tmp>.
# Exit 0: no read tool started git. Exit 1: one did.
set -u
BIN="${1:?usage: 03b-git-argv.sh <exograph binary>}"
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
REAL_GIT=$(command -v git)
mkdir -p "$W/fakebin" "$W/home"
cat > "$W/fakebin/git" <<SH
#!/bin/sh
{ printf 'argv:'; for a in "\$@"; do printf ' [%s]' "\$a"; done; printf '\n'; } >> "$W/argv.log"
exec "$REAL_GIT" "\$@"
SH
chmod +x "$W/fakebin/git"
G() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 "$REAL_GIT" -c core.hooksPath=/dev/null \
    -c core.fsmonitor=false -c user.name=fixture -c user.email=fixture@example.test \
    -c commit.gpgsign=false "$@"
}
SRC="$W/up"
G init -q --initial-branch=main "$SRC"
mkdir -p "$SRC/src"
printf 'pub fn price() -> u32 { 1 }\n' > "$SRC/src/lib.rs"
G -C "$SRC" add -A
G -C "$SRC" commit -q -m first
G -C "$SRC" update-ref refs/changes/1/1 HEAD
R="$W/root"
mkdir -p "$R/vaults/org"
cat > "$R/exograph.toml" <<CFG
schema = 2
organisation = "acme"

[people.alex]
teams = ["platform"]

[hosted]
commit_seconds = 1

[[repo]]
url = "$SRC"
id = "example.test/acme/up"
refs = ["HEAD", "refs/changes/1/1"]
CFG
E=(env -i PATH="$W/fakebin:$PATH" HOME="$W/home" GIT_CONFIG_NOSYSTEM=1 TMPDIR="${TMPDIR:-/tmp}")
mark() { echo "## $*" >> "$W/argv.log"; }
ID=example.test/acme/up

mark "sync (clone)"
"${E[@]}" "$BIN" sync --root "$R" > /dev/null 2>&1
printf 'pub fn price() -> u32 { 2 }\n' > "$SRC/src/lib.rs"
G -C "$SRC" commit -q -am second
G -C "$SRC" branch other
G -C "$SRC" symbolic-ref HEAD refs/heads/other
mark "sync (fetch; the remote's HEAD now names another branch)"
"${E[@]}" "$BIN" sync --root "$R" > /dev/null 2>&1
mark "sync --no-fetch"
"${E[@]}" "$BIN" sync --root "$R" --no-fetch > /dev/null 2>&1

echo "## read tools" >> "$W/argv.log"
BEFORE=$(wc -l < "$W/argv.log")
HOSTILE="--output=$W/sentinel-output"
for call in \
  'status|{}' \
  "history|{\"op\":\"log\",\"repo\":[\"$ID\"]}" \
  "history|{\"op\":\"log\",\"repo\":[\"$ID\"],\"ref\":\"$HOSTILE\",\"path\":\"$HOSTILE\"}" \
  "history|{\"op\":\"blame\",\"repo\":[\"$ID\"],\"path\":\"src/lib.rs\"}" \
  "history|{\"op\":\"pickaxe\",\"repo\":[\"$ID\"],\"query\":\"price\"}" \
  "history|{\"op\":\"activity\",\"repo\":[\"$ID\"],\"group_by\":\"author\"}" \
  "read|{\"repo\":\"$ID\",\"path\":\"src/lib.rs\"}" \
  "read|{\"repo\":\"$ID\",\"commit\":\"HEAD\"}" \
  "read|{\"repo\":\"$ID\",\"commit\":\"$HOSTILE\"}" \
  'symbol|{"op":"definitions","name":"price"}' \
  'search|{"query":"price","scope":["code","notes","commits","diffs"]}' \
  "map|{\"node\":\"$ID\"}" \
  "links|{\"repo\":\"$ID\"}"; do
  tool=${call%%|*}
  args=${call#*|}
  "${E[@]}" "$BIN" call --root "$R" --as person:alex "$tool" "$args" > /dev/null 2>&1
done
AFTER=$(wc -l < "$W/argv.log")

NOTE='{"note":"new.md","title":"New","observations":[{"category":"fact","text":"hello","provenance":"stated","unsourced":"agent"}]}'
mark "note_append that creates vault person/alex (local mode)"
"${E[@]}" "$BIN" call --root "$R" --as person:alex note_append "$NOTE" > "$W/first.json" 2>&1
CHECKSUM=$(sed -n 's/.*"checksum": "\(sha256:[0-9a-f]*\)".*/\1/p' "$W/first.json" | head -1)
mark "note_append to the existing vault (local mode)"
"${E[@]}" "$BIN" call --root "$R" --as person:alex note_append \
  "{\"note\":\"new.md\",\"expected_checksum\":\"$CHECKSUM\",\"observations\":[{\"category\":\"fact\",\"text\":\"again\",\"provenance\":\"stated\",\"unsourced\":\"agent\"}]}" > /dev/null 2>&1
LOCAL_COMMITS=$(G -C "$R/vaults/person/alex" rev-list --all 2> /dev/null | wc -l | tr -d ' ')
mark "serve --http for 4 seconds (the hosted commit tick and the indexer)"
"${E[@]}" "$BIN" serve --root "$R" --http 127.0.0.1:0 > /dev/null 2>&1 &
PID=$!
sleep 4
kill "$PID"
wait "$PID" 2> /dev/null
HOSTED_LOG=$(G -C "$R/vaults/person/alex" log --format='%an <%ae>: %s' 2> /dev/null | head -1)
mark "serve over stdio for 3 seconds, no request (the indexer)"
(sleep 3) | "${E[@]}" "$BIN" serve --root "$R" --as person:alex > /dev/null 2>&1

sed "s|$W|<tmp>|g; s|\.cloning-[0-9]*|.cloning-<pid>|" "$W/argv.log"
echo "## observed"
echo "commits in vault person/alex after two local writes: $LOCAL_COMMITS"
echo "last commit in vault person/alex after the hosted server ran: $HOSTED_LOG"
echo "git processes started by the 13 read-tool calls: $((AFTER - BEFORE))"
[ -e "$W/sentinel-output" ] && echo "sentinel-output EXISTS" || echo "sentinel-output does not exist"
if [ "$AFTER" -ne "$BEFORE" ] || [ -e "$W/sentinel-output" ]; then
  exit 1
fi
exit 0
