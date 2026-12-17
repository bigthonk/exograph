#!/usr/bin/env bash
# Audit P1 finding P1-11-2 (other, test quality), on commit b0ae803.
#
#   bash docs/audits/reproducers/2026-12-p1/11-2.sh <unit-test binary of the library> [runs]
#
# The binary is the one `cargo test --locked --lib --no-run` prints for src/lib.rs. The
# script runs the whole library suite `runs` times (default 5) with the default number
# of test threads, as `cargo test` does, from a fresh `mktemp -d`. Unit tests that assert
# a wall-clock budget (5, 5 and 10 seconds), and were seen failing on this commit:
#   git::mirror::tests::blame_stops_at_its_limit_on_work_and_marks_what_it_could_not_place
#   history::diff::tests::a_pathological_line_diff_is_one_replaced_stretch
#   history::trailers::tests::a_huge_trailer_block_is_capped_and_linear
# On a loaded machine (and with 633 tests on all cores, the suite loads it by itself)
# they fail although the code under test is unchanged, so the suite's verdict differs
# from run to run. Exit 1 when either fails in any run (the defect), 0 when not.
set -u
BIN=${1:?usage: 11-2.sh <library unit-test binary> [runs]}
RUNS=${2:-5}
case "$BIN" in /*) ;; *) BIN="$PWD/$BIN" ;; esac
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../../.." && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fails=0
for r in $(seq 1 "$RUNS"); do
  # Cargo sets CARGO_MANIFEST_DIR for every test, and one unit test checks it is set.
  (cd "$T" && CARGO_MANIFEST_DIR="$REPO" "$BIN" > "$T/run-$r.log" 2>&1)
  load=$(uptime | sed -E 's/.*load averages?: //')
  bad=$(grep -E '^test (git::mirror::tests::blame_stops_at_its_limit_on_work_and_marks_what_it_could_not_place|history::diff::tests::a_pathological_line_diff_is_one_replaced_stretch|history::trailers::tests::a_huge_trailer_block_is_capped_and_linear) \.\.\. FAILED' "$T/run-$r.log" | sed -E 's/^test (.*) \.\.\. FAILED/\1/')
  other=$(grep -E '^test .* \.\.\. FAILED' "$T/run-$r.log" | grep -vE 'blame_stops_at_its_limit|a_pathological_line_diff|a_huge_trailer_block' | sed -E 's/^test (.*) \.\.\. FAILED/\1/' | tr '\n' ' ')
  echo "run $r (load $load): $(grep -E '^test result' "$T/run-$r.log")"
  if [ -n "$bad" ]; then
    fails=$((fails + 1))
    for t in $bad; do
      echo "  FAILED $t: $(grep -A1 "'$t' .* panicked" "$T/run-$r.log" | tail -1)"
    done
  fi
  [ -z "$other" ] || echo "  also failed (not counted here): $other"
done
if [ "$fails" -gt 0 ]; then
  echo "DEFECT: a wall-clock assertion failed in $fails of $RUNS runs of the unchanged suite"
  exit 1
fi
echo "not reproduced: the timed tests passed in $RUNS runs"
exit 0
