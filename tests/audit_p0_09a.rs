//! Audit P0, check 0.9 run A (dependency identity and known advisories), on commit
//! 82c8c3f.
//!
//! Check 0.9 is about the dependency policy (deny.toml), advisories and the lock file.
//! Its findings are reproduced by exact `cargo deny` commands, listed in
//! docs/audits/2026-12-p0-evidence/09a-commands.tsv, not by tests. This file holds
//! the hostile cases of one side question of the check: the only regular expression
//! that the server builds from input is the `query` of a `search` call in `regex`
//! mode (src/text/mod.rs, `Pattern::regexes`). These tests show that such a pattern
//! is bounded: an over-long query, a pattern too large to compile and a pattern nested
//! too deep are each refused as `invalid_argument` on `query`, quickly, through the
//! public tool entry point. No test here is ignored, because no defect of this kind
//! was found; an ignored test would mark a finding that fails now.
//!
//! Run with:
//!   cargo test --locked --test audit_p0_09a
//!   cargo test --locked --test audit_p0_09a -- --ignored

use std::time::{Duration, Instant};

use exograph::mcp::call_tool;
use exograph::store::testkit::{self, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

/// A generous bound for a refusal on a shared, loaded machine. A refusal that happens
/// before compiling, or a compile that stops at the size limit, takes milliseconds.
const QUICK: Duration = Duration::from_secs(10);

/// Indexes a root with one note, then calls `search` in `regex` mode over the notes
/// with `query`, as the person of the root, timing the call.
fn regex_search(query: &str) -> (Result<Value, exograph::Error>, Duration) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    t.write_note("n.md", "# N\n\n- [fact] some text (by:alex 2026-01-01)\n");
    let lease = wait_for_lease(&t.root);
    let options = SyncOptions {
        fetch: false,
        repo: None,
    };
    assert!(sync_all(&t.root, &lease, &options).unwrap().ok());
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap();
    let started = Instant::now();
    let answer = call_tool(
        &mut ctx,
        "search",
        &json!({"query": query, "mode": "regex", "scope": ["notes"]}),
    );
    (answer, started.elapsed())
}

/// Asserts that `query` is refused as `invalid_argument` on `query`, within [`QUICK`],
/// with a message that contains `reason`.
fn assert_refused(query: &str, reason: &str, what: &str) {
    let (answer, took) = regex_search(query);
    let err = answer.expect_err(what);
    assert_eq!(err.code(), "invalid_argument", "{what}: {err}");
    let body = err.to_json();
    assert_eq!(body["error"]["field"], "query", "{what}: {body}");
    assert!(err.to_string().contains(reason), "{what}: {err}");
    assert!(took < QUICK, "{what}: the refusal took {took:?}");
}

/// Control: an ordinary regular expression is not refused, so the refusals below are
/// about the pattern and not about the call.
#[test]
fn an_ordinary_regex_query_is_accepted() {
    let (answer, _) = regex_search(r"some \w+");
    let answer = answer.unwrap_or_else(|err| panic!("an ordinary query: {}", err.to_json()));
    assert_eq!(answer["hits"][0]["loc"]["note"], "n.md", "{answer}");
}

/// The query is capped at 4096 bytes before anything is compiled.
#[test]
fn a_regex_query_over_the_byte_cap_is_refused() {
    assert_refused(&"a".repeat(4097), "4097 bytes long", "a 4097-byte query");
}

/// A short pattern whose compiled program is far larger than the regex crate's default
/// size limit fails to compile with an error instead of using unbounded memory.
#[test]
fn a_regex_that_compiles_too_large_is_refused() {
    assert_refused(
        r"(?:\w{1000}){1000}",
        "exceeds size limit",
        "a pattern that compiles too large",
    );
}

/// A pattern nested deeper than the parser's default nest limit is refused instead of
/// recursing without bound.
#[test]
fn a_regex_nested_too_deep_is_refused() {
    let deep = format!("{}a{}", "(".repeat(1000), ")".repeat(1000));
    assert!(deep.len() <= 4096);
    assert_refused(
        &deep,
        "maximum number of nested",
        "a pattern nested 1000 deep",
    );
}
