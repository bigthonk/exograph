#!/usr/bin/env bash
# Audit P0, check 0.9, run A, finding P0-09a-3 (commit 82c8c3f).
#
# Cargo.lock pins crates whose versions were yanked from crates.io: serde,
# serde_core and serde_derive 1.0.229 at commit 82c8c3f. `cargo audit` reports them as
# "yanked" warnings and exits 0. With the policy the spec asks for (yanked = "deny"),
# `cargo deny check` fails on this lock, so the Pass column's "all green" cannot hold
# until the lock moves to a version that is not yanked.
#
# The script runs `cargo audit` on a copy of Cargo.lock in a temporary directory and
# counts the yanked warnings. It never writes to the repository. It needs cargo-audit
# and network access to the advisory database and the crates.io index (yanked status
# lives in the index).
#
# usage: 09a-3.sh [path to the exograph binary]   ($1 is accepted and not used)
# exit 1: the defect reproduces (the lock holds at least one yanked crate)
# exit 0: it does not
set -u
REPO=$(cd "$(dirname "$0")/../../../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cp "$REPO/Cargo.lock" "$WORK/Cargo.lock"
cargo audit --file "$WORK/Cargo.lock" --json >"$WORK/audit.json" 2>"$WORK/audit.err"
echo "cargo audit exit=$?"
python3 -I - "$WORK/audit.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print("vulnerabilities:", d["vulnerabilities"]["count"])
y = [(w["package"]["name"], w["package"]["version"]) for w in d.get("warnings", {}).get("yanked", [])]
for name, version in y:
    print("yanked:", name, version)
other = {k: len(v) for k, v in d.get("warnings", {}).items() if k != "yanked"}
print("other warnings:", other or "none")
sys.exit(1 if y else 0)
PY
rc=$?
[ "$rc" -eq 1 ] && echo "REPRODUCED: Cargo.lock holds yanked crate versions" || echo "not reproduced"
exit "$rc"
