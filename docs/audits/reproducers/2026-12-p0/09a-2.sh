#!/usr/bin/env bash
# Audit P0, check 0.9, run A, finding P0-09a-2 (commit 82c8c3f).
#
# deny.toml does not set `wildcards` under [bans]. In cargo-deny 0.22 the default is
# "allow" (the `cargo deny init` template says: wildcards = "allow"), so a dependency
# written as `version = "*"` passes `cargo deny check`. The spec's Pass column asks for
# wildcards = "deny".
#
# The script copies Cargo.toml, Cargo.lock and deny.toml into a temporary directory
# (with stub sources), changes the requirement of the direct dependency `http` from
# "1.6.0" to "*" (Cargo.lock stays valid and unchanged), and runs
# `cargo deny --offline --locked check bans` with the repository's policy and then with
# `wildcards = "deny"` added. It never writes to the repository. The bans check needs
# no advisory database; --offline uses the local cargo registry cache, which must hold
# the locked crates (any machine that has built the project has them).
#
# usage: 09a-2.sh [path to the exograph binary]   ($1 is accepted and not used)
# exit 1: the defect reproduces (a wildcard requirement passes the repository's policy)
# exit 0: it does not
set -u
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

copy() {
  mkdir -p "$1/src"
  cp "$REPO/Cargo.toml" "$REPO/Cargo.lock" "$REPO/deny.toml" "$1/"
  : >"$1/src/lib.rs"
  echo 'fn main() {}' >"$1/src/main.rs"
  python3 -I -c 'import sys; p=sys.argv[1]; s=open(p).read(); n=s.replace("http = \"1.6.0\"", "http = \"*\"", 1); assert n != s, "http requirement not found"; open(p, "w").write(n)' "$1/Cargo.toml" || exit 2
}

echo "== deny.toml keys under [bans]:"
awk '/^\[/{s=$0} s=="[bans]" && /=/' "$REPO/deny.toml"

copy "$WORK/repo-policy"
grep -n '^http = ' "$WORK/repo-policy/Cargo.toml"
(cd "$WORK/repo-policy" && cargo deny --offline --locked check bans >out.txt 2>&1)
rc_repo=$?
echo "== repository policy, http = \"*\": cargo deny check bans exit=$rc_repo"
grep -E '^(warning|error)\[wildcard\]|^bans' "$WORK/repo-policy/out.txt"

copy "$WORK/with-deny"
python3 -I -c 'import sys; p=sys.argv[1]; s=open(p).read(); open(p, "w").write(s.replace("multiple-versions = \"warn\"\n", "multiple-versions = \"warn\"\nwildcards = \"deny\"\n", 1))' "$WORK/with-deny/deny.toml"
(cd "$WORK/with-deny" && cargo deny --offline --locked check bans >out.txt 2>&1)
rc_deny=$?
echo "== policy with wildcards = \"deny\", http = \"*\": exit=$rc_deny"
grep -E '^(warning|error)\[wildcard\]|^bans' "$WORK/with-deny/out.txt"

if [ "$rc_repo" -eq 0 ]; then
  echo "REPRODUCED: a wildcard requirement passes the repository's policy"
  exit 1
fi
echo "not reproduced: the repository's policy fails on a wildcard requirement"
exit 0
