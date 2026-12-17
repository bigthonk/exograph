#!/usr/bin/env bash
# Audit P0, check 0.9, run A: evidence for a PASS (commit 82c8c3f), not a finding.
#
# deny.toml sets unknown-git = "deny" and unknown-registry = "deny" under [sources].
# This script shows that cargo-deny enforces both, and that without the keys cargo-deny's
# default would let the source through (its default for both is "warn").
#
# It copies Cargo.toml, Cargo.lock and deny.toml into a temporary directory (with stub
# sources) and adds one dependency on a stub crate, in turn:
#   1. from a git repository (a local repository, file:// URL);
#   2. from an alternative registry (a local git index, file:// URL, declared in the
#      temporary copy's .cargo/config.toml);
# and runs `cargo deny check sources` with the repository's policy and with the key
# removed. Nothing leaves the machine except what cargo itself needs to resolve the
# locked crates (none when the cargo registry cache is warm). Cargo caches the stub
# git repository under $CARGO_HOME/git; set CARGO_HOME to keep it elsewhere.
#
# usage: 09a-sources-evidence.sh [path to the exograph binary]   ($1 accepted, not used)
# exit 0: both keys hold (each foreign source fails the repository's policy)
# exit 1: a foreign source passes the repository's policy
set -u
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
G() { git -c user.name=audit -c user.email=audit@example.invalid "$@"; }

# A stub crate in a local git repository.
mkdir -p "$WORK/stub/src"
printf '[package]\nname = "gitstub"\nversion = "0.1.0"\nedition = "2021"\nlicense = "MIT"\n' >"$WORK/stub/Cargo.toml"
: >"$WORK/stub/src/lib.rs"
(cd "$WORK/stub" && git init -q && G add -A && G commit -qm stub) || exit 2

# The same crate published into a local alternative registry.
(cd "$WORK/stub" && cargo package -q --allow-dirty --no-verify --offline) || exit 2
mkdir -p "$WORK/dl" "$WORK/index/gi/ts"
cp "$WORK/stub/target/package/gitstub-0.1.0.crate" "$WORK/dl/"
sum=$(shasum -a 256 "$WORK/dl/gitstub-0.1.0.crate" | cut -d' ' -f1)
printf '{"dl":"file://%s/{crate}-{version}.crate"}\n' "$WORK/dl" >"$WORK/index/config.json"
printf '{"name":"gitstub","vers":"0.1.0","deps":[],"cksum":"%s","features":{},"yanked":false}\n' "$sum" >"$WORK/index/gi/ts/gitstub"
(cd "$WORK/index" && git init -q && G add -A && G commit -qm index) || exit 2

# variant <name> <dependency line> <key to remove or "">
variant() {
  local d="$WORK/$1"
  mkdir -p "$d/src" "$d/.cargo"
  cp "$REPO/Cargo.toml" "$REPO/Cargo.lock" "$REPO/deny.toml" "$d/"
  : >"$d/src/lib.rs"
  echo 'fn main() {}' >"$d/src/main.rs"
  printf '[registries.alt]\nindex = "file://%s/index"\n' "$WORK" >"$d/.cargo/config.toml"
  DEP="$2" KEY="$3" python3 -I - "$d" <<'PY' || exit 2
import os, sys
d = sys.argv[1]
p = d + "/Cargo.toml"; s = open(p).read()
n = s.replace("[dev-dependencies]", os.environ["DEP"] + "\n\n[dev-dependencies]", 1)
assert n != s; open(p, "w").write(n)
key = os.environ["KEY"]
if key:
    p = d + "/deny.toml"; s = open(p).read()
    n = s.replace(key + ' = "deny"\n', "", 1)
    assert n != s; open(p, "w").write(n)
PY
  (cd "$d" && cargo deny check sources >out.txt 2>&1)
  local rc=$?
  echo "== $1: exit=$rc"
  grep -E '^(warning|error)\[source-not-allowed\]|^sources' "$d/out.txt"
  grep -E 'source = "(git|registry)\+file' "$d/Cargo.lock" | sed 's#file://[^"#]*#file://<tmp>#'
  return $rc
}

GITDEP="gitstub = { git = \"file://$WORK/stub\" }"
REGDEP='gitstub = { version = "0.1.0", registry = "alt" }'
variant git-repo-policy "$GITDEP" ""; git_repo=$?
variant git-key-removed "$GITDEP" unknown-git; git_removed=$?
variant registry-repo-policy "$REGDEP" ""; reg_repo=$?
variant registry-key-removed "$REGDEP" unknown-registry; reg_removed=$?

echo "summary: git repo-policy=$git_repo key-removed=$git_removed; registry repo-policy=$reg_repo key-removed=$reg_removed"
if [ "$git_repo" -ne 0 ] && [ "$reg_repo" -ne 0 ]; then
  echo "PASS: the repository's policy fails on a git source and on an unknown registry"
  exit 0
fi
echo "FAIL: a foreign source passes the repository's policy"
exit 1
