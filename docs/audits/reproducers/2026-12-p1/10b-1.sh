#!/usr/bin/env bash
# Audit P1 finding P1-10b-1 (check 1.10, run B), commit b0ae803.
#
# A `search` in `words` mode over notes whose query holds a NUL byte after a letter
# ("a\u0000b" is valid JSON) is answered with the code `internal` and SQLite's message
# "sqlite: unterminated string". The whole call fails, also with the default scope
# (code and notes). The word is pasted into an FTS5 phrase in src/vault/query.rs:777,
# and SQLite's FTS5 query parser stops reading at the NUL. Literal and regex modes, and
# the code, commits and diffs scopes, answer normally.
#
# Correct behaviour: a contract answer, either the search's hits (a NUL matches nothing
# in a note) or invalid_argument on `query`; never `internal`.
#
# The script builds a one-file repository and a vault with one note, indexes them, then
# runs the search through `exograph call` with and without the NUL.
#
# Usage: 10b-1.sh <path to the exograph binary>
# Exit 1 when the defect reproduces, 0 when it does not, 2 when the setup fails.
set -u
BIN=${1:?usage: 10b-1.sh <exograph binary>}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/repo" "$WORK/root/vaults/person/alex/projects"
(
  cd "$WORK/repo" || exit 1
  git init -q -b main
  printf 'pub fn price() -> u32 { 1 }\n' > lib.rs
  git add -A
  git -c user.name=Fixture -c user.email=fixture@example.test commit -qm "Add price"
) || exit 2
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[[repo]]\nurl = "file://%s/repo"\nid = "example.test/acme/payments"\nrefs = ["main"]\n' \
  "$WORK" > "$WORK/root/exograph.toml"
printf '# Pricing\n\n## Observations\n\n- [fact] The price is kept in cents #stated (by:alex 2026-10-05) (unsourced - owner fiat, review) (2026-10-05)\n' \
  > "$WORK/root/vaults/person/alex/projects/pricing.md"
"$BIN" sync --root "$WORK/root" > "$WORK/sync.json" 2>&1 || { echo "sync failed:"; cat "$WORK/sync.json"; exit 2; }

run() {
  "$BIN" call --root "$WORK/root" --as person:alex search "$1" 2>/dev/null | tr -d '\n' | tr -s ' '
}

plain=$(run '{"query":"price","scope":["code","notes"]}')
echo "query \"price\":           $(printf '%s' "$plain" | cut -c1-100)"
case $plain in *'"hits"'*) ;; *) echo "setup: the plain search did not answer"; exit 2 ;; esac

found=0
for args in \
  '{"query":"a\u0000b","scope":["notes"]}' \
  '{"query":"price\u0000"}' \
  '{"query":"cents pr\u0000ice","mode":"words","scope":["code","notes"]}'; do
  out=$(run "$args")
  printf '%s\n  => %s\n' "$args" "$(printf '%s' "$out" | cut -c1-120)"
  case $out in *'"internal"'*) found=1 ;; esac
done

if [ "$found" = 1 ]; then
  echo "reproduced: a NUL in a words query is answered as internal"
  exit 1
fi
echo "not reproduced: every NUL query got a contract answer"
exit 0
