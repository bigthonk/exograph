//! Audit P1, check 1.8 (tests that assert nothing), shard "the write path"
//! (`src/vault/append.rs`, `src/vault/writelog.rs`, `src/vault/index.rs`), tag 08b, on
//! commit b0ae803.
//!
//! **The tests have moved.** This file no longer holds tests: they are now in the
//! crate's own tests, next to the code they pin, as the comment at the end of the
//! file says. The rest of this header describes them as the audit wrote them, and
//! the commands below now run no test.
//!
//! The check runs cargo-mutants on the write path and asks, for every mutant the tests
//! did not catch, whether a behaviour that matters is left unpinned. Each ordinary test
//! below pins one such behaviour through the tool call path (`exograph::mcp::call_tool`)
//! and passes on b0ae803. The audit applied each mutant that the existing tests missed
//! by hand in a copy of the tree and ran this file against it: the doc comment of each
//! test says which mutants make it fail. The mutants' outcomes are in
//! `docs/audits/2026-12-p1-evidence/08b-mutants/` and every mutant of the shard, with
//! its class, in `docs/audits/2026-12-p1-evidence/08b-hits.tsv`.
//!
//! An ignored test whose reason starts "audit P1 finding" would assert the CORRECT
//! behaviour and FAIL on b0ae803. This file has none: a missed mutant is a gap in the
//! tests, not a wrong answer of the server, and its reproducer is the cargo-mutants
//! command in the summary.
//!
//! Run:
//!   cargo test --locked --test audit_p1_08b
//!   cargo test --locked --test audit_p1_08b -- --ignored    (none at present)

// The tests of this file were moved into the crate's own tests, next to the code they
// pin (audit P1 finding T-4): a_note_path_one_byte_over_the_bound_is_refused_and_nothing_is_written
// and a_note_path_of_exactly_the_bound_passes_the_path_check are in the unit tests of
// src/vault/append.rs (module path_length).
