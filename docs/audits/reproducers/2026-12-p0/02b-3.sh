#!/usr/bin/env bash
# Audit P0, check 0.2 run B, finding P0-02b-3 (cross-scope read), commit 82c8c3f.
#
#   docs/audits/reproducers/2026-12-p0/02b-3.sh <path to the exograph binary>
#
# A vault directory under vaults/ that is a symbolic link: vaults/person/alex is a link
# to bea, the vault of a person alex cannot reach. The indexer skips the link (search
# finds nothing) and note_append refuses it, but `exograph call read` with the path of
# a note serves the file behind the link.
#
# Exit status: 1 when the defect reproduces (bea's note is returned to person:alex),
# 0 when it does not, 2 when the script could not set the case up.
set -u
BIN="${1:?usage: 02b-3.sh <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac
W="$(mktemp -d)" || exit 2
trap 'rm -rf "$W"' EXIT

mkdir -p "$W/root/vaults/org" "$W/root/vaults/person/bea"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[people.bea]\n' > "$W/root/exograph.toml"
printf '# Diary\n\n- [fact] bea-private-words #stated\n' > "$W/root/vaults/person/bea/diary.md"
ln -s bea "$W/root/vaults/person/alex"
"$BIN" sync --root "$W/root" --no-fetch > /dev/null 2>&1 || { echo "setup failed: sync" >&2; exit 2; }

echo "search, as person:alex, for a word of bea's note:"
"$BIN" call --root "$W/root" --as person:alex search '{"query":"bea-private-words","mode":"literal","scope":["notes"]}' 2>&1 | grep -E '"hits"|"vaults"|person/' | sed 's/^/  /'
echo "note_append, as person:alex, to the linked vault:"
"$BIN" call --root "$W/root" --as person:alex note_append '{"note":"new.md","title":"New","observations":[{"category":"fact","text":"hello","provenance":"stated","unsourced":"agent"}]}' 2>&1 | grep -E '"code"|"message"' | sed 's/^/  /'
echo "read, as person:alex, of the path diary.md:"
answer="$("$BIN" call --root "$W/root" --as person:alex read '{"note":"diary.md"}' 2>&1)"
echo "$answer" | grep -E '"(note|vault|text|code|message)"' | sed 's/^/  /'
if echo "$answer" | grep -q 'bea-private-words'; then
  echo "REPRODUCED: a note of the vault person/bea was served to person:alex"
  exit 1
fi
echo "not reproduced: the note behind the link was not served"
exit 0
