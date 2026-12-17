#!/bin/bash
# Pairing: the new tests of tests/audit_p1_08c.rs against the mutants they are meant to
# catch, in a scratch copy of b0ae803 plus that one test file, in place (in place, so one at a time),
# with the warm build directory of this auditor.
S=<scratch>
cd $S/src-08c-pair || exit 2
find src tests -type f -exec touch {} +
export CARGO_TARGET_DIR=$S/t-08c-p2 CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=4 TMPDIR=$S/tmp-08c
date
cargo mutants --test-tool=nextest --in-place --timeout 300 --build-timeout 1200 \
  -f src/git/mod.rs -F "$1" -o $S/mutants-08c/$2 --no-shuffle \
  -C --test=audit_p1_08c -C --locked
echo "exit $?"
date
