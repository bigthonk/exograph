#!/usr/bin/env bash
# Audit P0, check 0.9, run A, finding P0-09a-1 (commit 82c8c3f).
#
# deny.toml does not set `yanked` under [advisories]. In cargo-deny 0.22 the key exists
# and its default is "warn", so `cargo deny check` reports a yanked crate in Cargo.lock
# and still exits 0. The spec's Pass column asks for yanked = "deny".
#
# The script copies Cargo.toml, Cargo.lock and deny.toml into a temporary directory
# (with stub sources), runs `cargo deny --locked check advisories` there with the
# repository's policy, then again with `yanked = "deny"` added, and compares. It never
# writes to the repository. It needs cargo-deny and, unless CARGO_NET_OFFLINE is set,
# network access to fetch the advisory database (as `cargo deny check` always does).
#
# usage: 09a-1.sh [path to the exograph binary]
#   The check concerns the build inputs, not the binary: $1 is accepted for the common
#   interface of these scripts and not used.
# exit 1: the defect reproduces (the repository's policy does not fail on yanked crates)
# exit 0: it does not
set -u
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
OFFLINE=""
[ -n "${CARGO_NET_OFFLINE:-}" ] && OFFLINE="--offline"

copy() {
  mkdir -p "$1/src"
  cp "$REPO/Cargo.toml" "$REPO/Cargo.lock" "$REPO/deny.toml" "$1/"
  : >"$1/src/lib.rs"
  echo 'fn main() {}' >"$1/src/main.rs"
}

echo "== deny.toml keys under [advisories]:"
awk '/^\[/{s=$0} s=="[advisories]" && /=/' "$REPO/deny.toml"
if grep -qE '^[[:space:]]*yanked[[:space:]]*=[[:space:]]*"deny"' "$REPO/deny.toml"; then
  echo "deny.toml sets yanked = \"deny\": no defect"
  exit 0
fi
echo "deny.toml does not set yanked = \"deny\"; cargo-deny's default for yanked is \"warn\""

copy "$WORK/repo-policy"
(cd "$WORK/repo-policy" && cargo deny $OFFLINE --locked check advisories >out.txt 2>&1)
rc_repo=$?
yanked=$(grep -c '^warning\[yanked\]' "$WORK/repo-policy/out.txt" || true)
echo "== repository policy: cargo deny check advisories exit=$rc_repo, warning[yanked] lines=$yanked"
grep -E '^(warning|error)\[yanked\]|^advisories' "$WORK/repo-policy/out.txt"

copy "$WORK/with-deny"
python3 -I -c 'import sys; p=sys.argv[1]; s=open(p).read(); n=s.replace("ignore = []\n", "ignore = []\nyanked = \"deny\"\n", 1); assert n != s, "[advisories] ignore line not found"; open(p, "w").write(n)' "$WORK/with-deny/deny.toml" || exit 2
(cd "$WORK/with-deny" && cargo deny $OFFLINE --locked check advisories >out.txt 2>&1)
rc_deny=$?
echo "== same lock, policy with yanked = \"deny\": exit=$rc_deny"
grep -E '^(warning|error)\[yanked\]|^advisories' "$WORK/with-deny/out.txt"

if [ "$yanked" -gt 0 ] && [ "$rc_repo" -eq 0 ]; then
  echo "REPRODUCED: the lock holds $yanked yanked crate(s) and the repository's policy exits 0"
  exit 1
fi
echo "REPRODUCED (key missing): the lock holds no yanked crate today, so the effect cannot be shown, but the key is absent"
exit 1
