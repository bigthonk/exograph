//! Audit P1, check 1.8 (tests that assert nothing), shard "access and auth": the
//! mutation run of cargo-mutants over `src/access/**/*.rs` and `src/mcp/http.rs` on
//! commit b0ae803.
//!
//! **The tests have moved.** This file no longer holds tests: they are now in the
//! crate's own tests, next to the code they pin, as the comment at the end of the
//! file says. The rest of this header describes them as the audit wrote them, and
//! the commands below now run no test.
//!
//! Each test here pins a behaviour that the existing suite left unpinned: a mutant of
//! the named function survived the existing tests and is caught by this test. The
//! pairing is recorded in `docs/audits/2026-12-p1-evidence/08d-hits.tsv` and in
//! `docs/audits/2026-12-p1-evidence/08d-mutants/stage3-no-fail-fast/failing-tests-per-mutant.tsv`.
//! Every test passes on the unmutated code. An ignored test would mark a finding (a
//! correct-behaviour test that fails now) or slow evidence; this file has none.
//!
//! Run with:
//!
//! ```text
//! cargo test --locked --test audit_p1_08d
//! cargo test --locked --test audit_p1_08d -- --ignored
//! ```

// The tests of this file were moved into the crate's own tests, next to the code they
// pin (audit P1 findings T-1, T-5, T-6 and T-7): the unit tests of
// src/access/credential.rs.
