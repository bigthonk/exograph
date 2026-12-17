#!/usr/bin/env bash
# Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: finding P0-05b-3 through the
# binary and a vault's git.
#
# A file committed to the vault's git whose name happens to be .<note>.<word>.tmp (here
# projects/.p.md.draft.tmp beside projects/p.md) is deleted by the next note_append to
# that note. The call answers success and says nothing about it; git status then shows
# the tracked file deleted, which a hosted server's next commit (git add -A) records.
#
# usage:  05b-4.sh <path to the exograph binary>
# Exits 1 when the tracked file was deleted by the write (the defect), 0 when it was kept.
set -u
BIN="${1:?usage: $0 <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")" ;; esac
[ -x "$BIN" ] || { echo "not an executable: $BIN" >&2; exit 2; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

ROOT="$WORK/root"
mkdir -p "$ROOT"
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[agents.claude-code]\nowner = "person:alex"\n' > "$ROOT/exograph.toml"
WHO=(--as agent:claude-code --for person:alex)
OBS='{"category":"fact","text":"a line","provenance":"stated","unsourced":"agent"}'
VAULT="$ROOT/vaults/person/alex"

"$BIN" call --root "$ROOT" "${WHO[@]}" note_append \
  "{\"note\":\"projects/p.md\",\"title\":\"P\",\"observations\":[$OBS]}" > /dev/null || { echo "seed write failed"; exit 2; }

echo "the owner's draft, kept under version control" > "$VAULT/projects/.p.md.draft.tmp"
git -C "$VAULT" add -A
git -C "$VAULT" -c user.name=owner -c user.email=owner@example.invalid commit -q -m "owner's commit"
echo "tracked before the write: $(git -C "$VAULT" ls-files projects/.p.md.draft.tmp)"

SUM="sha256:$(shasum -a 256 "$VAULT/projects/p.md" | cut -d' ' -f1)"
ANSWER="$("$BIN" call --root "$ROOT" "${WHO[@]}" note_append \
  "{\"note\":\"projects/p.md\",\"expected_checksum\":\"$SUM\",\"observations\":[$OBS]}")"
RC=$?
echo "note_append exit status: $RC; answer names a write id: $(printf '%s' "$ANSWER" | grep -c '"write_id"')"
echo "answer mentions the deleted file: $(printf '%s' "$ANSWER" | grep -c 'draft')"
echo "git status after the write:"
git -C "$VAULT" status --porcelain | sed 's/^/  /'
if [ -e "$VAULT/projects/.p.md.draft.tmp" ]; then
  echo "kept: the write left the tracked file alone"
  exit 0
fi
echo "DEFECT: the write deleted a tracked file it did not make, and the answer did not say so"
exit 1
