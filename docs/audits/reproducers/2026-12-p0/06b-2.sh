#!/usr/bin/env bash
# Audit P0 finding P0-06b-2, on commit 82c8c3f: a note_append to a.md deletes a file
# named .a.md.<anything>.tmp in the same directory that the server did not create.
#
#   06b-2.sh <path to the exograph binary>
#
# The first `exograph call ... note_append` creates the vault and a.md. The owner then
# puts a file .a.md.draft-of-the-owner.tmp beside the note and commits it to the
# vault's git. A second note_append to a.md (with the checksum read beforehand) must
# leave that file alone. The script prints what git status says afterwards.
#
# Exits 1 when the owner's file is gone (the defect reproduces), 0 when it is still
# there. Works in a mktemp -d directory and starts no server.
set -u
BIN=${1:?usage: 06b-2.sh <path to the exograph binary>}
BIN=$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
ROOT="$WORK/root"
mkdir -p "$ROOT"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[agents.bot-a]\nowner = "person:alex"\n' > "$ROOT/exograph.toml"
AS=(--as agent:bot-a --for person:alex)
VAULT="$ROOT/vaults/person/alex"
line() { printf '{"category":"fact","text":"%s","provenance":"stated","unsourced":"agent"}' "$1"; }

"$BIN" call --root "$ROOT" "${AS[@]}" note_append \
  "{\"note\":\"a.md\",\"title\":\"A\",\"observations\":[$(line "first line")]}" > /dev/null \
  || { echo "06b-2: the first write failed"; exit 2; }

printf "the owner's own text\n" > "$VAULT/.a.md.draft-of-the-owner.tmp"
OWNER=(-c user.name=owner -c user.email=owner@example.invalid -c commit.gpgsign=false)
git -C "$VAULT" "${OWNER[@]}" add -A && git -C "$VAULT" "${OWNER[@]}" commit -q -m "owner" \
  || { echo "06b-2: the owner's commit failed"; exit 2; }

sum=$("$BIN" call --root "$ROOT" "${AS[@]}" read '{"note":"a.md"}' 2>/dev/null \
  | sed -n 's/.*"checksum": "\(sha256:[0-9a-f]*\)".*/\1/p' | head -1)
answer=$("$BIN" call --root "$ROOT" "${AS[@]}" note_append \
  "{\"note\":\"a.md\",\"expected_checksum\":\"$sum\",\"observations\":[$(line "second line")]}" 2>&1)
if ! printf '%s' "$answer" | grep -q '"write_id"'; then
  echo "06b-2: the second write was not accepted: $answer"
  exit 2
fi
echo "06b-2: git status --porcelain in the vault after the second write:"
git -C "$VAULT" status --porcelain
if [ -e "$VAULT/.a.md.draft-of-the-owner.tmp" ]; then
  echo "06b-2: the owner's file is still there; the defect does not reproduce"
  exit 0
fi
echo "06b-2: the write to a.md deleted .a.md.draft-of-the-owner.tmp, which the server did not create"
exit 1
