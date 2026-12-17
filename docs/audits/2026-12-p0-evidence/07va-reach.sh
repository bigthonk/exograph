#!/usr/bin/env bash
# Audit P0, check 0.7, group "v" (src/vault/), run A: do the tests of
# tests/audit_p0_07va.rs run every lint hit, and would they fail if a hit panicked?
#
# usage: 07va-reach.sh <clippy-non-test.json> <work directory> [oracle]
#
#   <clippy-non-test.json>  the raw output of the non-test clippy run of
#                           docs/audits/run-p0.sh (cargo clippy --lib --bins
#                           --message-format=json with the opt-in lints)
#   <work directory>        an empty or new directory outside the repository; the copy
#                           of the sources and its build directory go there
#   oracle                  also run the tests once per hit with a panic injected at
#                           that hit (103 runs, several minutes)
#
# Nothing in the repository is changed. The script takes `git archive HEAD` into the
# work directory, marks each hit there (07va-reach.py), builds that copy with
# CARGO_TARGET_DIR inside the work directory, and runs the audit tests against it.
# It prints one line per hit: number, lint, file, line, column, whether the tests ran
# it, and with `oracle` whether the tests failed when it panicked. It exits 1 when a hit
# was not run or a panic was not noticed.
#
# The binary it leaves at <work directory>/target/debug/exograph is the marked binary
# that 07va-panic-effect.py takes.
set -euo pipefail
json=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
mkdir -p "$2"
work=$(cd "$2" && pwd)
oracle=${3:-}
repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
lints='unwrap_used|expect_used|indexing_slicing|string_slice|panic|unwrap_in_result|panic_in_result_fn|todo|unimplemented'

python3 "$repo/docs/audits/tools/clippy_hits.py" < "$json" \
  | grep -E "^clippy::($lints)	src/vault/" > "$work/hits.tsv"
echo "hits in src/vault/: $(wc -l < "$work/hits.tsv" | tr -d ' ')" >&2

rm -rf "$work/copy" && mkdir -p "$work/copy"
git -C "$repo" archive HEAD | tar -x -C "$work/copy"
cp "$repo/tests/audit_p0_07va.rs" "$work/copy/tests/"
python3 "$repo/docs/audits/2026-12-p0-evidence/07va-reach.py" "$json" "$work/hits.tsv" "$work/copy" >&2

export CARGO_TARGET_DIR="$work/target"
cd "$work/copy"
cargo build --locked 2> "$work/build.log" || { tail -20 "$work/build.log" >&2; exit 2; }
cargo test --locked --test audit_p0_07va --no-run 2>> "$work/build.log" || { tail -20 "$work/build.log" >&2; exit 2; }
tests=$(cargo test --locked --test audit_p0_07va --no-run --message-format=json 2>/dev/null \
  | python3 -c 'import json,sys
for line in sys.stdin:
    try: m = json.loads(line)
    except ValueError: continue
    if m.get("reason") == "compiler-artifact" and m.get("executable") and m["target"]["name"] == "audit_p0_07va":
        print(m["executable"])')

rm -f "$work/reached.txt"
AUDIT_REACH_FILE="$work/reached.txt" "$tests" > "$work/tests.log" 2>&1 \
  || { echo "the tests fail on the marked copy without any panic injected" >&2; tail -20 "$work/tests.log" >&2; exit 2; }

if [ "$oracle" = oracle ]; then
  mkdir -p "$work/oracle" && rm -f "$work/oracle/"*
  total=$(wc -l < "$work/hits.tsv" | tr -d ' ')
  seq 1 "$total" | xargs -P 4 -n 1 sh -c '
    AUDIT_PANIC_AT=$3 "$1" > "$2/oracle/$3.log" 2>&1; status=$?
    echo "$3 $status" >> "$2/oracle/status.txt"' sh "$tests" "$work"
fi

python3 - "$work" "$oracle" <<'PY'
import sys
work, oracle = sys.argv[1], sys.argv[2]
reached = {int(l) for l in open(f"{work}/reached.txt") if l.strip()}
status = {}
if oracle == "oracle":
    for line in open(f"{work}/oracle/status.txt"):
        n, code = line.split()
        status[int(n)] = int(code)
bad = 0
print("n\tlint\tfile\tline\tcolumn\trun_by_the_tests\ttests_fail_when_it_panics")
for n, line in enumerate(open(f"{work}/hits.tsv"), 1):
    lint, path, row, col = line.rstrip("\n").split("\t")[:4]
    ran = "yes" if n in reached else "NO"
    if oracle == "oracle":
        noticed = "yes" if status.get(n, 0) != 0 else "NO"
    else:
        noticed = "not run"
    bad += ran == "NO" or noticed == "NO"
    print(f"{n}\t{lint}\t{path}\t{row}\t{col}\t{ran}\t{noticed}")
sys.exit(1 if bad else 0)
PY
