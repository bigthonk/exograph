//! Audit P1, check 1.8 (tests that assert nothing), shard "paths and vault reads", on
//! commit b0ae803.
//!
//! **The tests have moved.** This file no longer holds tests: they are now in the
//! crate's own tests, next to the code they pin, as the comment at the end of the
//! file says. The rest of this header describes them as the audit wrote them, and
//! the commands below now run no test.
//!
//! cargo-mutants was run on part of `src/util.rs`; `src/vault/query.rs`,
//! `src/vault/authors.rs` and `src/vault/parse.rs` were not reached in the time box
//! (`docs/audits/2026-12-p1-evidence/08a-mutants/summary.txt` says exactly what was and
//! was not tested). Each test here asserts a behaviour that the crate's unit tests did
//! not pin: mutants of it survived them, and for the calendar and the separator check
//! of a time they survived the whole suite too. Every test passes on the unmutated
//! code, and each was run against the mutants it names, which it catches. The pairing
//! is recorded in the summary.
//!
//! A test that is not ignored here is evidence, not a reproducer: this check's
//! findings are test gaps, and their reproducers are the surviving mutants, not
//! failing tests. There are no ignored tests in this file. All tests run with:
//!
//! ```sh
//! cargo test --locked --test audit_p1_08a
//! ```
//!
//! and the (empty) ignored set with:
//!
//! ```sh
//! cargo test --locked --test audit_p1_08a -- --ignored
//! ```

// The tests of this file were moved into the crate's own tests, next to the code they
// pin (audit P1 findings T-8 and T-9, and the stamp date):
//
// - calendar_dates_from_1600_to_2500_are_each_the_day_after_the_one_before and
//   rfc3339_times_honour_offset_minutes_and_refuse_malformed_fields: the unit tests of
//   src/util.rs;
// - note_append_stamps_the_local_date_of_a_server_far_east_of_utc:
//   tests/tool_note_append.rs (it runs the built binary with its own time zone).
