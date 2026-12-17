#!/usr/bin/env bash
# Audit P0 finding P0-07r-2 (check 0.7, residual list), commit 82c8c3f.
#
# A mirrored repository whose head commit has the committer time -9223372036854775808
# (i64::MIN) makes `map` at verbosity detailed compute its churn window as
# head_time - 90 days with an unchecked subtraction (src/history/query.rs:1150).
#   debug build:   the subtraction panics; map answers {"error":{"code":"internal",...}}
#   release build: on commit 82c8c3f the subtraction wrapped; map answered churn
#                  {"commits":0,...} although the head commit lies inside its own
#                  90-day window (expected 1). Since the release profile sets
#                  overflow-checks = true (2026-12-13), a release build panics there
#                  too, and the tool-call guard turns it into the `internal` answer.
# With the fix, map gives a clean answer whose churn counts the head commit.
#
# Usage: 07r-1.sh <path to the exograph binary>
# Exits 1 when the defect reproduces (either form), 0 when it does not.
set -euo pipefail
bin="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"

git init -q -b main up
git -C up config user.name Fixture
git -C up config user.email fixture@example.test
printf 'fn main() {}\n' > up/main.rs
git -C up add main.rs
GIT_AUTHOR_DATE="1700000000 +0000" GIT_COMMITTER_DATE="1700000000 +0000" \
  git -C up commit -q -m one
tree="$(git -C up rev-parse 'HEAD^{tree}')"
parent="$(git -C up rev-parse HEAD)"
odd="$(printf 'tree %s\nparent %s\nauthor Odd <odd@example.test> -9223372036854775808 +0000\ncommitter Odd <odd@example.test> -9223372036854775808 +0000\n\nodd time\n' \
  "$tree" "$parent" | git -C up hash-object -t commit -w --stdin --literally)"
git -C up update-ref refs/heads/main "$odd"

mkdir -p root/vaults/org root/vaults/person/alex
printf 'schema = 2\norganisation = "alex"\n\n[people.alex]\n\n[[repo]]\nurl = "%s"\nid = "example.test/acme/payments"\nrefs = ["HEAD"]\n' \
  "$work/up" > root/exograph.toml
"$bin" sync --root root > sync.json 2> sync.err || { echo "sync failed:"; cat sync.err; exit 2; }

set +e
"$bin" call --root root --as person:alex map \
  '{"node":"example.test/acme/payments","verbosity":"detailed"}' > map.json 2> map.err
status=$?
set -e
echo "map exit status: $status"
python3 - map.json <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("error:", d.get("error"))
print("churn:", d.get("churn"))
if d.get("error", {}).get("code") == "internal":
    print("DEFECT: map panicked (debug build: overflow checks on)")
    sys.exit(1)
if (d.get("churn") or {}).get("commits") == 0:
    print("DEFECT: churn counts 0 commits; the head commit is inside its own window (release build: the subtraction wrapped)")
    sys.exit(1)
print("no defect: churn counts the head commit")
PY
