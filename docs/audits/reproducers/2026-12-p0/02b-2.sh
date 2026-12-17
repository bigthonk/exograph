#!/usr/bin/env bash
# Audit P0, check 0.2 run B, finding P0-02b-2 (cross-scope read), commit 82c8c3f.
#
#   docs/audits/reproducers/2026-12-p0/02b-2.sh <path to the exograph binary>
#
# bea's agent writes in bea's private vault, which makes an author record there
# (who wrote, as which agent, with which model). Into the vault org, which alex reads,
# a colleague commits two things: a symbolic link at .exograph/authors/<id>.md that
# points at that record, and a note line stamped with that id. When person:alex reads
# the note with verbosity detailed, the server follows the link and returns bea's
# record, though alex cannot reach the vault person/bea.
#
# Exit status: 1 when the defect reproduces (the model name of bea's record is in the
# answer to alex), 0 when it does not, 2 when the script could not set the case up.
set -u
BIN="${1:?usage: 02b-2.sh <path to the exograph binary>}"
case "$BIN" in /*) ;; *) BIN="$(pwd)/$BIN" ;; esac
W="$(mktemp -d)" || exit 2
trap 'rm -rf "$W"' EXIT

mkdir -p "$W/root/vaults/org" "$W/root/vaults/person/bea"
printf 'schema = 2\norganisation = "acme"\n\n[people.alex]\n\n[people.bea]\n\n[agents.bea-bot]\nowner = "person:bea"\n' > "$W/root/exograph.toml"

made="$("$BIN" call --root "$W/root" --as agent:bea-bot --for person:bea note_append \
  '{"note":"plans.md","title":"Plans","model":"secretprov/bea-private-model","observations":[{"category":"fact","text":"hello","provenance":"stated","unsourced":"agent"}]}' 2>&1)"
id="$(ls "$W/root/vaults/person/bea/.exograph/authors" 2>/dev/null | sed -n 's/\.md$//p' | head -1)"
if [ -z "$id" ]; then
  echo "setup failed: bea's agent could not write" >&2
  echo "$made" >&2
  exit 2
fi
echo "the author record in bea's vault (person/bea/.exograph/authors/$id.md):"
sed 's/^/  /' "$W/root/vaults/person/bea/.exograph/authors/$id.md"

mkdir -p "$W/root/vaults/org/.exograph/authors"
ln -s "../../../person/bea/.exograph/authors/$id.md" "$W/root/vaults/org/.exograph/authors/$id.md"
printf '# Planted\n\n- [fact] planted #stated (by:bea-bot@%s 2026-12-01)\n' "$id" > "$W/root/vaults/org/planted.md"
"$BIN" sync --root "$W/root" --no-fetch > /dev/null 2>&1 || { echo "setup failed: sync" >&2; exit 2; }

answer="$("$BIN" call --root "$W/root" --as person:alex read '{"note":"planted.md","vault":"org","verbosity":"detailed"}' 2>&1)"
echo "what person:alex is told about the line's author:"
echo "$answer" | grep -E '"(actor|model|chain|id|origin)"|person:bea|agent:bea-bot' | sed 's/^/  /'
if echo "$answer" | grep -q 'secretprov/bea-private-model'; then
  echo "REPRODUCED: the author record of the vault person/bea was served to person:alex"
  exit 1
fi
echo "not reproduced: the record behind the link was not served"
exit 0
