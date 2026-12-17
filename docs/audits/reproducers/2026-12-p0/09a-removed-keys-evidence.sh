#!/usr/bin/env bash
# Audit P0, check 0.9, run A: evidence for a PASS (commit 82c8c3f), not a finding.
#
# The spec warns that older deny.toml examples carry keys that cargo-deny has removed,
# such as vulnerability = "deny". This script shows, with the installed cargo-deny, that
#   1. each such key makes `cargo deny check` fail with error[deprecated] or
#      error[unexpected-value], so a removed key cannot sit unnoticed in deny.toml, and
#   2. the repository's deny.toml, unchanged, loads and passes `cargo deny check
#      licenses` (exit 0), so it holds none of them.
# It copies Cargo.toml, Cargo.lock and deny.toml into a temporary directory and adds
# one key at a time. `check licenses` is used because cargo-deny validates the whole
# file whatever check is run, and that check needs no advisory database; --offline
# uses the local cargo registry cache.
#
# usage: 09a-removed-keys-evidence.sh [path to the exograph binary]   ($1 not used)
# exit 0: every removed key is rejected and the repository's file is clean
# exit 1: otherwise
set -u
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cargo deny --version
status=0

# run <name> <section anchor line> <key line or "">
run() {
  local d="$WORK/$1"
  mkdir -p "$d/src"
  cp "$REPO/Cargo.toml" "$REPO/Cargo.lock" "$REPO/deny.toml" "$d/"
  : >"$d/src/lib.rs"
  echo 'fn main() {}' >"$d/src/main.rs"
  if [ -n "$3" ]; then
    ANCHOR="$2" KEY="$3" python3 -I -c 'import os, sys; p=sys.argv[1]; s=open(p).read(); a=os.environ["ANCHOR"] + "\n"; n=s.replace(a, a + os.environ["KEY"] + "\n", 1); assert n != s; open(p, "w").write(n)' "$d/deny.toml" || exit 2
  fi
  (cd "$d" && cargo deny --offline check licenses >out.txt 2>&1)
  local rc=$?
  local why
  why=$(grep -oE '^error\[[a-z-]+\]: [^,]*' "$d/out.txt" | head -1)
  printf '%-40s exit=%s %s\n' "${3:-(repository file unchanged)}" "$rc" "$why"
  return $rc
}

run unchanged "" "" || { echo "the repository's deny.toml does not pass"; status=1; }
while IFS='|' read -r anchor key; do
  if run "k$RANDOM" "$anchor" "$key"; then
    echo "  ^ accepted: expected a rejection"
    status=1
  fi
done <<'LIST'
ignore = []|vulnerability = "deny"
ignore = []|unmaintained = "deny"
ignore = []|unsound = "deny"
ignore = []|notice = "warn"
ignore = []|severity-threshold = "low"
exceptions = []|copyleft = "deny"
exceptions = []|default = "deny"
exceptions = []|unlicensed = "deny"
exceptions = []|allow-osi-fsf-free = "neither"
exceptions = []|deny = ["GPL-3.0"]
LIST
[ "$status" -eq 0 ] && echo "PASS: removed keys are rejected; the repository's deny.toml holds none"
exit "$status"
