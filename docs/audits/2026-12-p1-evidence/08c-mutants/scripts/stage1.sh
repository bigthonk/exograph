#!/bin/bash
# Stage 1 (subset A, chosen by the threat model when the full 364 did not fit the time box):
# the mutants of src/git/mod.rs and src/git/mirror.rs whose function matches subsetA.regex
# (process isolation, environment, timeouts, ssh, ls-remote parsing, mirror layout checks,
# config rewrite, ref pruning, HEAD following, plus two output-formatting functions).
# Built as the lib test binary only (-C --lib), debug info off to save build time, tested
# against the git:: unit tests minus the two slowest and the one with a 5 s wall-clock
# assertion (fails under load). Each miss or timeout is re-tested in stage 2.
S=<scratch>
cd $S/src-08c || exit 2
export CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=4 TMPDIR=$S/tmp-08c CARGO_PROFILE_TEST_DEBUG=0 CARGO_PROFILE_DEV_DEBUG=0
unset CARGO_TARGET_DIR
date
cargo mutants --test-tool=nextest --jobs 2 --timeout 150 --build-timeout 900 \
  -f src/git/mod.rs -f src/git/mirror.rs -F "$(cat $S/mutants-08c/subsetA.regex)" \
  -o $S/mutants-08c/stage1 --no-shuffle \
  -C --lib -C --locked \
  -- -E 'test(/^git::/) - test(=git::mirror::tests::a_mirror_with_many_refs_passes_the_layout_check) - test(=git::mirror::tests::a_mirror_with_a_link_inside_its_refs_or_objects_is_refused) - test(=git::mirror::tests::blame_stops_at_its_limit_on_work_and_marks_what_it_could_not_place)'
echo "exit $?"
date
