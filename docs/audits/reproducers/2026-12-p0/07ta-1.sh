#!/usr/bin/env bash
# Audit P0, check 0.7 group "t" run A, finding P0-07ta-1 (supporting reproducer),
# commit 82c8c3f.
#
# `history` with op `log` (and `pickaxe`) adds the commits of a page to the offset its
# cursor carries with a plain `+=` (src/mcp/tools/history.rs, line 729). A cursor is
# base64url of a JSON object and is not signed, so a client can set that offset to
# 18446744073709551615. In a binary built with overflow checks (a debug build) the
# addition panics; the server catches the panic and answers
# "internal: tool history panicked: attempt to add with overflow". On commit 82c8c3f a
# release build wrapped the addition and answered as if nothing happened. Since the
# release profile sets overflow-checks = true (2026-12-13), a release build panics
# there too, and the tool-call guard turns the panic into the same `internal` answer.
# With the fix, both builds give a clean answer to the changed cursor.
#
# The script builds a root with one small repository, asks for the first page of the
# log, changes the offset in the cursor it was given, and asks for the next page.
# On commit 82c8c3f the two binaries differed:
#
#   cargo build --locked            && 07ta-1.sh target/debug/exograph     # exit 1
#   cargo build --locked --release  && 07ta-1.sh target/release/exograph   # exit 0
#
# With overflow-checks = true and before the fix, both exit 1; with the fix, both exit 0.
#
#   usage: 07ta-1.sh <path to the exograph binary>
#   exit 1: the defect reproduces (the tool call panicked)
#   exit 0: it does not
#   exit 2: the setup failed
set -u
bin=${1:?usage: 07ta-1.sh <path to the exograph binary>}
case "$bin" in /*) ;; *) bin="$PWD/$bin" ;; esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work" || exit 2

# 1. A repository with three commits, and a root that tracks it.
g() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null \
  GIT_AUTHOR_NAME="Ada Fixture" GIT_AUTHOR_EMAIL=ada@example.test \
  GIT_COMMITTER_NAME="Ada Fixture" GIT_COMMITTER_EMAIL=ada@example.test \
  git -C "$work/upstream" -c commit.gpgsign=false -c core.hooksPath=/dev/null "$@"
}
mkdir upstream root
g init --quiet --initial-branch=main --object-format=sha1 || exit 2
for i in 1 2 3; do
  echo "price $i" > upstream/price.txt
  g add --all && g commit --quiet --no-verify -m "Change the price to $i" || exit 2
done
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[[repo]]\nurl = "%s"\nid = "example.test/acme/payments"\nrefs = ["HEAD"]\n' \
  "$work/upstream" > root/exograph.toml
"$bin" sync --root "$work/root" > sync.json 2> sync.err || { echo "sync failed:"; cat sync.err; exit 2; }

# 2. The first page, and its cursor.
args='{"op":"log","repo":["example.test/acme/payments"],"limit":1}'
"$bin" call --root "$work/root" history "$args" > first.json 2> first.err \
  || { echo "the first page failed:"; cat first.err; exit 2; }
cursor=$(tr -d '\n ' < first.json | sed -n 's/.*"cursor":"\([A-Za-z0-9_-]*\)".*/\1/p')
[ -n "$cursor" ] || { echo "the first page has no cursor:"; cat first.json; exit 2; }

# 3. The cursor is not signed: decode it, change the offset, encode it again.
pad=$(( (4 - ${#cursor} % 4) % 4 ))
padded="$cursor$(printf '%*s' "$pad" '' | tr ' ' '=')"
wire=$(printf '%s' "$padded" | tr '_-' '/+' | base64 -d 2>/dev/null \
  || printf '%s' "$padded" | tr '_-' '/+' | base64 -D)
echo "the cursor carries: $wire"
changed=$(printf '%s' "$wire" | sed 's/"o":[0-9]*/"o":18446744073709551615/')
[ "$changed" != "$wire" ] || { echo "the cursor has no offset to change"; exit 2; }
forged=$(printf '%s' "$changed" | base64 | tr -d '\n=' | tr '/+' '_-')
echo "the changed cursor carries: $changed"

# 4. The next page, with the changed cursor.
"$bin" call --root "$work/root" history \
  "{\"op\":\"log\",\"repo\":[\"example.test/acme/payments\"],\"limit\":1,\"cursor\":\"$forged\"}" \
  > second.json 2> second.err
status=$?
echo "exit status of the call: $status"
echo "its answer: $(tr -d '\n' < second.json | tr -s ' ' | cut -c1-300)"
echo "its standard error: $(grep -v '^$' second.err | sed "s#$work#.#g" | sed 's/ ([0-9]*) panicked/ panicked/' | tr '\n' '|' | cut -c1-400)"
if grep -q 'panicked' second.json second.err; then
  echo "REPRODUCED: the tool call panicked on a cursor the client changed"
  exit 1
fi
echo "not reproduced: the call was answered without a panic"
exit 0
