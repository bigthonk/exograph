//! Audit P1, check 1.8 (tests that assert nothing), shard "git": src/git/mod.rs and
//! src/git/mirror.rs under cargo-mutants, on commit b0ae803.
//!
//! **The tests have moved.** This file no longer holds tests: they are now in the
//! crate's own tests, next to the code they pin, as the comment at the end of the
//! file says. The rest of this header describes them as the audit wrote them, and
//! the commands below now run no test.
//!
//! Each test here pins a behaviour that no test of b0ae803 pinned: a mutant of that
//! behaviour was MISSED by the git unit tests and by the integration tests that reach
//! that code (stages 1 and 2: docs/audits/2026-12-p1-evidence/08c-mutants/missed.txt and
//! stage2-*/), and the test below was run against the same mutant with cargo-mutants and
//! CATCHES it (pair2/caught.txt there), while it passes on the unmutated code.
//!
//! There are no ignored tests: a test-quality finding's reproducer is the missed mutant
//! itself (an exact `cargo mutants` command), not a failing test.
//!
//! Some tests start this test binary again as a child process, with an environment of
//! their own (`HOME`, `PATH`, `GIT_SSH_COMMAND`), so that no test changes the
//! environment of the process the other tests run in. The child part of such a test is
//! the `child_*` test, which does nothing unless `EXOGRAPH_AUDIT_P1_08C_CHILD` is set.
//!
//! Run:
//!   cargo test --locked --test audit_p1_08c

// The tests of this file were moved into the crate's own tests, next to the code they
// pin (audit P1 findings T-3 and T-10): the unit tests of src/git/mod.rs, module
// child, which starts the library's test binary again with an environment of its own
// in the same way.
