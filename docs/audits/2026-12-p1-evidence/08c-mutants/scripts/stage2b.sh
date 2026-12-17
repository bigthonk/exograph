#!/bin/bash
# Stage 2: stage-1 misses re-tested against the tests that can observe the behaviour
# (named per group in SUMMARY.md), in a scratch copy of b0ae803 (no audit P1 test file),
# in place, with this auditor's warm build directory.
# Usage: stage2.sh <mutant regex> <output name> <nextest filterset> <cargo args...>
S=<scratch>
cd $S/src-08c-s3 || exit 2
# Same artifact names as other copies built into this target directory: touch the sources
# so that the unmutated baseline is rebuilt from this copy.
find src tests -type f -exec touch {} +
export CARGO_TARGET_DIR=$S/t-08c-s3 CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=4 TMPDIR=$S/tmp-08c
re="$1"; out="$2"; filter="$3"; shift 3
cargs=()
for a in "$@"; do cargs+=(-C "$a"); done
date
cargo mutants --test-tool=nextest --in-place --timeout 600 --build-timeout 1200 \
  -f src/git/mod.rs -f src/git/mirror.rs -F "$re" -o $S/mutants-08c/$out --no-shuffle \
  -C --locked "${cargs[@]}" -- -E "$filter"
echo "exit $?"
date
