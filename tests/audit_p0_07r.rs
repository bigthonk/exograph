//! Audit P0, check 0.7, the residual list (tag 07r), on commit 82c8c3f.
//!
//! The residual list is the set of operations that can panic and that no Clippy panic
//! lint reports (`RefCell` borrows, `truncate`, `split_off`, `drain`, `chunks`,
//! `windows`, `split_at`, `copy_from_slice`, `step_by`, `abs`, `pow`, division, `Duration`
//! arithmetic, unchecked `+` and `-`, and so on), plus recursion whose depth follows the
//! input. The tests here do three things:
//!
//! - check what each listed standard-library operation does at its edge (the toolchain
//!   on the audit machine has neither the `rust-src` nor the `rust-docs` component, so
//!   the list is verified by running each operation, not by reading its documentation);
//! - reach the server through its real surfaces (a tool call through `exograph::mcp`,
//!   the `exograph` binary, a git repository it mirrors, a note in a vault) with hostile
//!   values, and assert the correct behaviour;
//! - feed nesting several hundred thousand levels deep to the binary in a child process,
//!   so that a stack overflow would show as an exit by signal instead of killing the
//!   test runner.
//!
//! A test marked `#[ignore = "audit P0 finding P0-07r-<n>: ..."]` asserts the correct
//! behaviour and FAILS on this commit: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P0 evidence, slow: ..."]` is passing evidence that takes more than a
//! couple of seconds. Every other test is passing evidence.
//!
//! Run the ordinary tests:   cargo test --locked --test audit_p0_07r
//! Run the ignored ones:     cargo test --locked --test audit_p0_07r -- --ignored

use std::cell::RefCell;
use std::collections::HashMap;
use std::hint::black_box;
use std::io::Write;
use std::os::unix::process::ExitStatusExt;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::process::{Command, ExitStatus, Output, Stdio};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use exograph::git::testkit::{BASE_TIME, TestRepo};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::Oid;
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";

/// Nesting depth of the deep-input tests: several hundred thousand levels.
const DEEP: usize = 300_000;
/// Nesting passed on a command line: two bytes a level stay under the 128 KiB Linux
/// allows one argument.
const CMDLINE_DEEP: usize = 60_000;

/// Nesting depth of the XML manifests: as deep as fits under the default
/// `max_text_bytes` of 2 MiB with seven bytes a level, so that the file is indexed.
const XML_DEEP: usize = 280_000;

const PRICE: &str = "pub struct Client {\n    base: u32,\n}\n\nimpl Client {\n    pub fn price(&self, units: u32) -> u32 {\n        round(self.base * units)\n    }\n}\n\nfn round(value: u32) -> u32 {\n    value / 10 * 10\n}\n";

// ---------------------------------------------------------------------------
// Part 1: the residual list itself, operation by operation
// ---------------------------------------------------------------------------

fn panics<R>(f: impl FnOnce() -> R) -> bool {
    catch_unwind(AssertUnwindSafe(f)).is_err()
}

/// Whether this build checks integer overflow, found by running an overflowing `u8`
/// addition. `cfg!(debug_assertions)` does not say: a profile sets `overflow-checks` on
/// its own, and this crate's release profile turns them on.
fn overflow_checks() -> bool {
    panics(|| black_box(u8::MAX) + black_box(1u8))
}

/// Each operation of the spec's residual list, at the edge where it panics and just
/// inside it. `set_len` (unsafe, no runtime check), `process::exit` and `abort` (they end
/// the process; a test cannot catch them) are not run.
#[test]
fn the_residual_list_panics_where_the_audit_says() {
    // RefCell: a second borrow while a mutable one (or a mutable while a shared one) is live.
    let cell = RefCell::new(1);
    let shared = cell.borrow();
    assert!(panics(|| *cell.borrow_mut() += 1));
    assert!(cell.try_borrow_mut().is_err());
    drop(shared);
    assert!(!panics(|| *cell.borrow_mut() += 1));

    // truncate: String panics inside a character; Vec never panics.
    assert!(panics(|| String::from("é").truncate(1)));
    assert!(!panics(|| String::from("é").truncate(9)));
    assert!(!panics(|| vec![1, 2].truncate(99)));

    // split_off: String inside a character or past the end; Vec past the end.
    assert!(panics(|| String::from("é").split_off(1)));
    assert!(panics(|| String::from("ab").split_off(3)));
    assert!(panics(|| vec![1].split_off(2)));
    assert!(!panics(|| vec![1].split_off(1)));

    // replace_range: a bound inside a character or past the end.
    assert!(panics(|| String::from("é").replace_range(..1, "")));
    assert!(panics(|| String::from("a").replace_range(..2, "")));

    // remove / swap_remove: Vec past the end; maps never panic.
    assert!(panics(|| vec![1].remove(1)));
    assert!(panics(|| vec![1].swap_remove(1)));
    assert!(panics(|| String::from("a").remove(1)));
    assert!(!panics(|| HashMap::<u8, u8>::new().remove(&1)));
    assert!(!panics(
        || std::collections::BTreeSet::<u8>::new().remove(&1)
    ));

    // drain: a range past the end, or (String) inside a character.
    assert!(panics(|| vec![1].drain(..2).count()));
    assert!(panics(|| String::from("é").drain(..1).count()));
    assert!(!panics(|| vec![1].drain(..).count()));

    // chunks / chunks_exact / windows: a size of zero.
    let zero: usize = black_box("0").parse().unwrap();
    assert!(panics(|| [1u8].chunks(zero).count()));
    assert!(panics(|| [1u8].chunks_exact(zero).count()));
    assert!(panics(|| [1u8].windows(zero).count()));
    assert!(!panics(|| [1u8].windows(5).count()));

    // duration_since: SystemTime returns an error, Instant saturates. Neither panics.
    let later = SystemTime::now() + Duration::from_secs(60);
    assert!(UNIX_EPOCH.duration_since(later).is_err());
    let now = Instant::now();
    let soon = now + Duration::from_secs(1);
    assert!(!panics(|| now.duration_since(soon)));
    assert_eq!(now.duration_since(soon), Duration::ZERO);
    assert!(!panics(|| now - soon));

    // split_at: past the end, or (str) inside a character.
    assert!(panics(|| [1u8].split_at(2)));
    assert!(panics(|| "é".split_at(1)));
    assert!(!panics(|| "é".split_at(2)));

    // copy_from_slice / clone_from_slice: lengths that differ.
    assert!(panics(|| [0u8; 2].copy_from_slice(&[1])));
    assert!(panics(|| [0u8; 2].clone_from_slice(&[1])));

    // rotate_left / rotate_right: more than the length.
    assert!(panics(|| [1u8].rotate_left(2)));
    assert!(panics(|| [1u8].rotate_right(2)));

    // unreachable!: always, when reached.
    assert!(panics(|| -> u8 { unreachable!("reached") }));

    // step_by: a step of zero.
    assert!(panics(|| (0..3).step_by(black_box(0)).count()));

    // insert_str: inside a character or past the end.
    assert!(panics(|| String::from("é").insert_str(1, "xy")));
    assert!(panics(|| String::from("a").insert_str(2, "xy")));

    // abs / pow: overflow panics when overflow checks are on (debug and test builds, and
    // this crate's release profile) and wraps when they are off.
    let checks = overflow_checks();
    assert_eq!(panics(|| black_box(i64::MIN).abs()), checks);
    assert_eq!(panics(|| black_box(10u32).pow(10)), checks);
    assert!(!panics(|| black_box(i64::MIN).checked_abs()));

    // `as` casts to an integer type never panic: they truncate, wrap or saturate.
    assert_eq!(black_box(300i32) as u8, 44);
    assert_eq!(black_box(-1i64) as u64, u64::MAX);
    assert_eq!(black_box(u64::MAX) as i64, -1);
    assert_eq!(black_box(f64::NAN) as i64, 0);
    assert_eq!(black_box(1e30f64) as i64, i64::MAX);
}

/// Operations the spec's list misses that this code base uses, and how each fails.
#[test]
fn operations_the_list_misses_panic_too() {
    let checks = overflow_checks();
    // Integer division and remainder by zero panic in every build; so does MIN / -1.
    assert!(panics(|| black_box(1u64) / black_box(0u64)));
    assert!(panics(|| black_box(1u64) % black_box(0u64)));
    assert!(panics(|| black_box(i64::MIN) / black_box(-1)));
    // Float division never panics.
    assert!(!panics(|| black_box(1.0f64) / black_box(0.0f64)));
    // Plain + and - overflow: panic with overflow checks, wrap without.
    assert_eq!(panics(|| black_box(u64::MAX) + black_box(1u64)), checks);
    assert_eq!(panics(|| black_box(i64::MIN) - black_box(1i64)), checks);
    // String::from_utf8(..).unwrap on bytes that are not UTF-8.
    assert!(panics(|| String::from_utf8(black_box(vec![0xff])).unwrap()));
    // char::from_u32 returns None for a surrogate; it never panics.
    assert_eq!(char::from_u32(black_box(0xD800)), None);
    // Duration and Instant arithmetic panic on overflow in every build.
    assert!(panics(|| Duration::MAX + black_box(Duration::from_nanos(1))));
    assert!(panics(|| Duration::ZERO - black_box(Duration::from_secs(1))));
    assert!(panics(|| Duration::from_secs_f64(black_box(-1.0))));
    assert!(panics(|| Instant::now() + black_box(Duration::MAX)));
    // try_into().unwrap() and iterator .nth().unwrap() on values out of range.
    assert!(panics(|| u32::try_from(black_box(u64::MAX)).unwrap()));
    assert!(panics(|| (0..1u8).nth(black_box(3)).unwrap()));
    // A size beyond isize::MAX panics with "capacity overflow"; a size the allocator
    // cannot meet aborts the process instead (not run here).
    assert!(panics(|| Vec::<u64>::with_capacity(black_box(usize::MAX))));
    assert!(panics(|| "ab".repeat(black_box(usize::MAX))));
    // sort_by with a comparator that is not a total order: since Rust 1.81 the sort may
    // panic, or leave the slice in an unspecified order. Recorded, not asserted: which
    // one happens depends on the input. Every comparator of this crate is a total order.
    let mut v: Vec<u32> = (0..64).rev().collect();
    let outcome = panics(|| v.sort_by(|_, _| std::cmp::Ordering::Less));
    eprintln!("sort_by with an inconsistent comparator panicked: {outcome}");
}

// ---------------------------------------------------------------------------
// Fixtures for the tool-call tests
// ---------------------------------------------------------------------------

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    c1: Oid,
}

/// A commit object written by hand, so its header can say what `git commit` refuses.
fn raw_commit(repo: &TestRepo, parent: &Oid, when: &str, message: &str) -> Oid {
    let tree = repo.git(&["rev-parse", "HEAD^{tree}"]);
    let text = format!(
        "tree {}\nparent {parent}\nauthor Odd <odd@example.test> {when}\ncommitter Odd <odd@example.test> {when}\n\n{message}\n",
        tree.trim()
    );
    let id = repo.git_stdin(
        &[
            "hash-object",
            "-t",
            "commit",
            "-w",
            "--stdin",
            "--literally",
        ],
        text.as_bytes(),
    );
    Oid::from_hex(id.trim()).expect("a commit id")
}

/// A repository of two ordinary commits followed by commits whose committer times are
/// the extremes git's header can hold, and a root that mirrors it and has one note.
/// With `min_time_head` the head commit's time is i64::MIN.
fn fixture(min_time_head: bool) -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.set_time(BASE_TIME);
    repo.write("src/price.rs", PRICE);
    repo.write("README.md", "# Payments\n\nThe payments service.\n");
    let c1 = repo.commit("Add the price client");
    repo.set_time(BASE_TIME + 86_400);
    repo.write("src/price.rs", PRICE.replace("units)", "units + 1)"));
    let mut head = repo.commit("Add one");
    let mut times = vec![
        "9223372036854775807 +0000",
        "1700000000 +9999",
        "253402300800 +0000",
        "-62167219201 +0000",
        "1700000000 -2359",
    ];
    if min_time_head {
        times.push("-9223372036854775808 +0000");
    }
    for (i, when) in times.iter().enumerate() {
        head = raw_commit(&repo, &head, when, &format!("Odd time {i}"));
    }
    repo.git(&["update-ref", "refs/heads/main", &head.to_string()]);
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note(
        "projects/pricing.md",
        &format!(
            "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n\
             - [decision] Prices go through code://{REPO}/src/price.rs#Client.price@{c1} (by:alex 2026-11-30)\n\
             - [fact] Huge span code://{REPO}/src/price.rs#L4294967295-L4294967295@{c1} (by:alex 2026-12-01)\n\
             - [fact] Wide span code://{REPO}/src/price.rs#L1-L4294967295@{c1} (by:alex 2026-12-01)\n\
             - [fact] Year zero (by:alex 0000-01-01) (0000-01-01)\n\
             - [fact] Year max (by:alex 9999-12-31) (9999-12-31)\n\
             \n## Relations\n\n- depends_on [[Claims Intake]]\n"
        ),
    );
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default());
    assert!(report.is_ok(), "sync: {report:?}");
    drop(lease);
    Fixture { _tmp: tmp, t, c1 }
}

fn session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap()
}

/// Calls a tool. A caught panic comes back as an error whose code is `internal` and
/// whose message says "panicked"; any such call is recorded in `bad`.
fn probe(ctx: &mut Ctx, tool: &str, args: &Value, bad: &mut Vec<String>) -> Option<Value> {
    match call_tool(ctx, tool, args) {
        Ok(v) => Some(v),
        Err(e) => {
            let text = e.to_string();
            if e.code() == "internal" && text.contains("panicked") {
                bad.push(format!("{tool} {args}: {text}"));
            }
            None
        }
    }
}

// ---------------------------------------------------------------------------
// Cursors: the server's own base64url JSON, not signed, so a caller can forge them
// ---------------------------------------------------------------------------

const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn b64_encode(bytes: &[u8]) -> String {
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for i in 0..=chunk.len() {
            out.push(char::from(B64[((n >> (18 - 6 * i)) & 63) as usize]));
        }
    }
    out
}

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0u32, 0u32);
    for c in text.bytes() {
        let v = B64
            .iter()
            .position(|b| *b == c)
            .expect("a base64url character");
        acc = (acc << 6) | u32::try_from(v).unwrap();
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(u8::try_from(acc >> bits).unwrap());
            acc &= (1 << bits) - 1;
        }
    }
    out
}

/// A cursor the server issued, with fields of its JSON replaced.
fn forge(cursor: &str, change: impl FnOnce(&mut Value)) -> String {
    let mut wire: Value = serde_json::from_slice(&b64_decode(cursor)).expect("a cursor is JSON");
    change(&mut wire);
    b64_encode(wire.to_string().as_bytes())
}

/// The first page of a call, and its cursor.
fn first_cursor(ctx: &mut Ctx, tool: &str, args: &Value) -> String {
    let page = call_tool(ctx, tool, args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"));
    page["cursor"]
        .as_str()
        .unwrap_or_else(|| panic!("{tool} {args} gave no cursor: {page}"))
        .to_string()
}

/// P0-07r-1. `history` `log` (and `pickaxe`) adds the commits of the page to the
/// cursor's `o` field with a plain `+=` (src/mcp/tools/history.rs:729). A caller who
/// sets `o` to u64::MAX makes it overflow: a debug build panics (the call fails with
/// `internal`), a release build wraps the counter to a small number.
#[test]
fn p0_07r_1_forged_history_cursor_offset_is_not_an_internal_error() {
    let f = fixture(false);
    let mut ctx = session(&f.t);
    let mut bad = Vec::new();
    for args in [
        json!({"op": "log", "repo": [REPO], "limit": 1}),
        json!({"op": "pickaxe", "repo": [REPO], "limit": 1, "query": "units"}),
    ] {
        let cursor = first_cursor(&mut ctx, "history", &args);
        let mut next = args.clone();
        next["cursor"] = json!(forge(&cursor, |w| w["o"] = json!(u64::MAX)));
        probe(&mut ctx, "history", &next, &mut bad);
    }
    assert!(bad.is_empty(), "calls that panicked: {bad:#?}");
}

/// Every other paged tool takes the forged offset and state without a panic: they
/// convert with `try_from(..).unwrap_or(MAX)` and add with `saturating_add`.
#[test]
fn forged_cursor_offsets_and_states_in_other_tools_do_not_panic() {
    let f = fixture(false);
    let mut ctx = session(&f.t);
    let mut bad = Vec::new();
    let calls = [
        (
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": "month", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": "author", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/price.rs", "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["code"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "Odd", "scope": ["commits"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "limit": 1, "group_by": "path"}),
        ),
        ("links", json!({"note": "projects/pricing.md", "limit": 1})),
        (
            "symbol",
            json!({"op": "references", "name": "round", "limit": 1}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "price", "limit": 1}),
        ),
    ];
    let mut cursors = 0;
    for (tool, args) in calls {
        let Some(page) = probe(&mut ctx, tool, &args, &mut bad) else {
            continue;
        };
        let Some(cursor) = page["cursor"].as_str() else {
            continue;
        };
        cursors += 1;
        for o in [u64::MAX, u64::MAX - 1, 1 << 63, 1 << 32, 0] {
            for limit in [1, 200] {
                let mut next = args.clone();
                next["cursor"] = json!(forge(cursor, |w| w["o"] = json!(o)));
                next["limit"] = json!(limit);
                probe(&mut ctx, tool, &next, &mut bad);
            }
        }
        for s in [
            json!(null),
            json!([]),
            json!({"r": REPO, "k": "after", "c": "0".repeat(40), "g": [u64::MAX, u64::MAX]}),
            json!({"r": REPO, "k": "from", "c": f.c1.to_string(), "g": [0, u64::MAX]}),
            json!({"r": REPO, "k": "after", "c": "é"}),
        ] {
            let mut next = args.clone();
            next["cursor"] = json!(forge(cursor, |w| w["s"] = s.clone()));
            probe(&mut ctx, tool, &next, &mut bad);
        }
    }
    assert!(cursors >= 5, "too few calls gave a cursor: {cursors}");
    assert!(bad.is_empty(), "calls that panicked: {bad:#?}");
}

// ---------------------------------------------------------------------------
// Git output: commit times at the extremes of i64
// ---------------------------------------------------------------------------

/// P0-07r-2. `map` at `detailed` computes the churn window as `head_time - 90 days`
/// with a plain `-` (src/history/query.rs:1150). A mirrored repository whose head
/// commit has the committer time -9223372036854775808 makes it overflow: a debug build
/// panics and `map` fails with `internal` for that repository until the head moves; a
/// release build wraps and reports a churn of 0 commits.
#[test]
fn p0_07r_2_a_minimum_head_commit_time_does_not_break_map() {
    let f = fixture(true);
    let mut ctx = session(&f.t);
    let mut bad = Vec::new();
    let got = probe(
        &mut ctx,
        "map",
        &json!({"node": REPO, "verbosity": "detailed"}),
        &mut bad,
    );
    assert!(bad.is_empty(), "calls that panicked: {bad:#?}");
    assert!(got.is_some_and(|v| v.get("churn").is_some()));
}

/// The same extreme times through every other tool that reads commit times: no panic.
#[test]
fn extreme_commit_times_elsewhere_do_not_panic() {
    let f = fixture(true);
    let mut ctx = session(&f.t);
    let mut bad = Vec::new();
    for op in ["log", "activity", "pickaxe"] {
        for g in [
            None,
            Some("month"),
            Some("author"),
            Some("path"),
            Some("repo"),
        ] {
            for v in ["concise", "detailed"] {
                let mut args = json!({"op": op, "repo": [REPO], "verbosity": v, "limit": 200});
                if op == "pickaxe" {
                    args["query"] = json!("units");
                }
                if let Some(g) = g {
                    args["group_by"] = json!(g);
                }
                probe(&mut ctx, "history", &args, &mut bad);
            }
        }
    }
    for when in ["0000-01-01", "9999-12-31", "1969-12-31T23:59:59Z", "HEAD~3"] {
        probe(
            &mut ctx,
            "history",
            &json!({"op": "log", "repo": [REPO], "since": when, "until": when}),
            &mut bad,
        );
        probe(
            &mut ctx,
            "search",
            &json!({"query": "Odd", "scope": ["commits"], "since": when, "as_of": when}),
            &mut bad,
        );
    }
    probe(
        &mut ctx,
        "history",
        &json!({"op": "blame", "repo": [REPO], "path": "src/price.rs", "verbosity": "detailed"}),
        &mut bad,
    );
    probe(&mut ctx, "map", &json!({"node": REPO}), &mut bad);
    probe(
        &mut ctx,
        "status",
        &json!({"verbosity": "detailed"}),
        &mut bad,
    );
    assert!(bad.is_empty(), "calls that panicked: {bad:#?}");
}

// ---------------------------------------------------------------------------
// Tool arguments: line numbers and offsets at the edges of u32 and u64
// ---------------------------------------------------------------------------

#[test]
fn line_spans_at_the_edges_of_u32_and_u64_do_not_panic() {
    let f = fixture(false);
    let mut ctx = session(&f.t);
    let mut bad = Vec::new();
    let c1 = f.c1.to_string();
    let m = u64::from(u32::MAX);
    let nums = [1u64, 13, 14, 15, m - 1, m, m + 1, u64::MAX];
    for a in nums {
        for b in nums {
            for target in [
                json!({"repo": REPO, "path": "src/price.rs"}),
                json!({"repo": REPO, "path": "src/price.rs", "commit": c1}),
                json!({"note": "projects/pricing.md"}),
            ] {
                let mut args = target.clone();
                args["lines"] = json!([a, b]);
                args["max_lines"] = json!(2000);
                probe(&mut ctx, "read", &args, &mut bad);
                args["max_lines"] = json!(1);
                probe(&mut ctx, "read", &args, &mut bad);
            }
            probe(
                &mut ctx,
                "history",
                &json!({"op": "blame", "repo": [REPO], "path": "src/price.rs", "lines": [a, b]}),
                &mut bad,
            );
        }
    }
    for anchor in [
        format!("code://{REPO}/src/price.rs#L4294967295-L4294967295@{c1}"),
        format!("code://{REPO}/src/price.rs#L1-L4294967295@{c1}"),
        format!("code://{REPO}/src/price.rs#L0-L1@{c1}"),
        format!("code://{REPO}/src/price.rs#L99999999999999999999@{c1}"),
        format!("code://{REPO}/src/price.rs#%ff%fe@{c1}"),
        "code://a/b/c/é#é@abcdef1é".to_string(),
    ] {
        probe(
            &mut ctx,
            "read",
            &json!({"anchor": anchor, "verbosity": "detailed"}),
            &mut bad,
        );
    }
    assert!(bad.is_empty(), "calls that panicked: {bad:#?}");
}

// ---------------------------------------------------------------------------
// The binary: command-line arguments, and nesting deep enough to overflow a stack
// ---------------------------------------------------------------------------

fn exograph() -> Command {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
}

fn describe(what: &str, out: &Output) -> String {
    format!(
        "{what}: {:?} (signal {:?})\nstdout: {}\nstderr: {}",
        out.status,
        out.status.signal(),
        String::from_utf8_lossy(&out.stdout)
            .chars()
            .take(600)
            .collect::<String>(),
        String::from_utf8_lossy(&out.stderr)
            .chars()
            .take(600)
            .collect::<String>(),
    )
}

/// The process ended by itself (not by a signal such as SIGSEGV or SIGABRT, which is
/// how a stack overflow or an abort ends it) and did not panic.
fn assert_clean_exit(what: &str, out: &Output) {
    assert!(out.status.code().is_some(), "{}", describe(what, out));
    assert_ne!(out.status.code(), Some(101), "{}", describe(what, out));
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(!stderr.contains("panicked"), "{}", describe(what, out));
    assert!(
        !stderr.contains("overflowed its stack"),
        "{}",
        describe(what, out)
    );
}

/// P0-07r-3. `exograph credential issue --expires` splits its argument one byte before
/// the end (src/access/credential.rs:531). When the last character takes more than one
/// byte, the split falls inside it and the command panics (exit 101) instead of saying
/// the duration is not valid (exit 1). Operator command line only.
#[test]
fn p0_07r_3_an_expiry_ending_in_a_multibyte_character_is_refused_not_a_panic() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    for expires in ["9é", "é", "30日"] {
        let out = exograph()
            .args(["credential", "issue", "--root"])
            .arg(t.root.dir())
            .args(["--as", "person:alex", "--expires", expires])
            .output()
            .unwrap();
        assert_clean_exit(&format!("--expires {expires}"), &out);
        assert_eq!(out.status.code(), Some(1), "{}", describe(expires, &out));
    }
}

/// The ASCII forms of the same argument are refused or accepted without a panic.
#[test]
fn ascii_expiry_arguments_are_refused_or_accepted_cleanly() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    for (expires, code) in [
        ("", 1),
        ("d", 1),
        ("x", 1),
        ("99999999999999999999d", 1),
        ("30d", 0),
    ] {
        let out = exograph()
            .args(["credential", "issue", "--root"])
            .arg(t.root.dir())
            .args(["--as", "person:alex", "--expires", expires])
            .output()
            .unwrap();
        assert_clean_exit(&format!("--expires {expires:?}"), &out);
        assert_eq!(out.status.code(), Some(code), "{}", describe(expires, &out));
    }
}

fn nested(open: &str, inner: &str, close: &str) -> String {
    nested_to(DEEP, open, inner, close)
}

fn nested_to(depth: usize, open: &str, inner: &str, close: &str) -> String {
    let mut s = String::with_capacity((open.len() + close.len()) * depth + inner.len());
    for _ in 0..depth {
        s.push_str(open);
    }
    s.push_str(inner);
    for _ in 0..depth {
        s.push_str(close);
    }
    s
}

fn call(root: &Path, tool: &str, args: &str) -> Output {
    exograph()
        .arg("call")
        .arg("--root")
        .arg(root)
        .args(["--as", "person:alex", tool, args])
        .output()
        .unwrap()
}

/// A repository whose source files, manifests, OpenAPI file, git note and commit
/// message nest 300,000 levels deep (200,000 for the Ruby `begin` chain and 280,000 for
/// the XML manifests, to stay under the 2 MiB default `max_text_bytes`), and a vault note
/// that does the same, indexed by `exograph sync` and then read through `exograph call`,
/// each in a child process. Every process must end by itself, without a panic.
#[test]
#[ignore = "audit P0 evidence, slow: 300,000-level nesting in repository files and a note, through sync and call"]
fn deep_nesting_in_repository_files_and_notes_does_not_crash_the_process() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.set_time(BASE_TIME);
    let parens = nested("(", "1", ")");
    let brackets = nested("[", "1", "]");
    let braces = nested("{", "", "}");
    repo.write(
        "src/deep.rs",
        format!("fn deep() -> i32 {{\n    {parens}\n}}\nfn blocks() {braces}\n"),
    );
    repo.write(
        "src/deep.js",
        format!("const x = {brackets};\nfunction f() {braces}\n"),
    );
    repo.write("src/deep.ts", format!("const x: number = {parens};\n"));
    repo.write("src/deep.py", format!("x = {parens}\ny = {brackets}\n"));
    repo.write("src/deep.go", format!("package p\n\nvar x = {parens}\n"));
    repo.write(
        "src/Deep.java",
        format!("class Deep {{ int x = {parens}; }}\n"),
    );
    repo.write(
        "src/deep.c",
        format!("int x = {parens};\nvoid f(void) {braces}\n"),
    );
    repo.write("src/deep.cpp", format!("int x = {parens};\n"));
    // Bracket nesting deeper than 5,000 is not parsed at all (src/syntax/walk.rs:50).
    // These nest 300,000 levels without a bracket, on short lines, so tree-sitter builds
    // the whole tree and the walker goes down it; `after` is only found past the chain.
    let minus = "-\n".repeat(DEEP);
    repo.write(
        "src/chain.js",
        format!(
            "function g() {{}}\nconst x = {}g();\nfunction after() {{}}\n",
            "!\n".repeat(DEEP)
        ),
    );
    repo.write(
        "src/chain.rs",
        format!("fn deep() -> i32 {{\n{minus}1\n}}\nfn after() {{}}\n"),
    );
    repo.write(
        "src/chain.py",
        format!("x = {}1\ndef after(): pass\n", "not \\\n".repeat(DEEP)),
    );
    repo.write(
        "src/chain.go",
        format!("package p\n\nvar x = {minus}1\n\nfunc after() {{}}\n"),
    );
    repo.write(
        "src/chain.c",
        format!("int x = {minus}1;\nvoid after(void) {{}}\n"),
    );
    repo.write(
        "src/Chain.java",
        format!("class Chain {{ int x = {minus}1; void after() {{}} }}\n"),
    );
    repo.write(
        "src/chain.rb",
        format!(
            "{}g\n{}def after; end\n",
            "begin\n".repeat(200_000),
            "end\n".repeat(200_000)
        ),
    );
    repo.write(
        "src/Deep.cs",
        format!("class Deep {{ int x = {parens}; }}\n"),
    );
    repo.write("src/deep.rb", format!("x = {brackets}\n"));
    repo.write(
        "Cargo.toml",
        format!("[package]\nname = \"p\"\nversion = \"0.1.0\"\n\n[dependencies]\nx = {brackets}\n"),
    );
    repo.write(
        "pyproject.toml",
        format!("[project]\nname = \"p\"\ndependencies = {brackets}\n"),
    );
    repo.write(
        "package.json",
        format!("{{\"name\": \"p\", \"main\": \"index.js\", \"dependencies\": {brackets}}}\n"),
    );
    repo.write(
        "openapi.json",
        format!("{{\"openapi\": \"3.0.0\", \"paths\": {brackets}}}\n"),
    );
    repo.write(
        "pom.xml",
        format!(
            "<project>{}</project>\n",
            nested_to(XML_DEEP, "<a>", "x", "</a>")
        ),
    );
    repo.write(
        "app.csproj",
        format!(
            "<Project>{}</Project>\n",
            nested_to(XML_DEEP, "<a>", "x", "</a>")
        ),
    );
    let first = repo.commit("Deep files");
    // Too long for a command line: the message and the note go in on standard input.
    let head = raw_commit(
        &repo,
        &first,
        "1700000000 +0000",
        &format!("Deep\n\n{brackets}\n\nCo-Authored-By: {parens}"),
    );
    repo.git(&["update-ref", "refs/heads/main", &head.to_string()]);
    repo.git_stdin(
        &[
            "notes",
            "--ref",
            "refs/notes/ai",
            "add",
            "-F",
            "-",
            &head.to_string(),
        ],
        format!("src/deep.rs\n  a 1-2\n---\n{brackets}\n").as_bytes(),
    );
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note(
        "deep.md",
        &format!(
            "---\ntitle: Deep\ntags: {brackets}\n---\n# Deep\n\n{}- [fact] deep\n\n- [fact] {} (by:alex 2026-12-01)\n\n{}\n",
            ">".repeat(DEEP),
            nested("[[", "x", "]]"),
            nested("- ", "x", ""),
        ),
    );
    let root = t.root.dir().to_path_buf();

    let out = exograph()
        .arg("sync")
        .arg("--root")
        .arg(&root)
        .output()
        .unwrap();
    assert_clean_exit("sync", &out);
    assert_eq!(out.status.code(), Some(0), "{}", describe("sync", &out));
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        report["repos"][0]["skipped"]["oversize"],
        json!(0),
        "{report}"
    );

    let mut calls = vec![
        ("map", json!({"node": REPO, "verbosity": "detailed"})),
        ("search", json!({"query": "deep"})),
        ("search", json!({"query": "fact", "scope": ["notes"]})),
        ("read", json!({"note": "deep.md", "verbosity": "detailed"})),
        ("links", json!({"note": "deep.md", "verbosity": "detailed"})),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "verbosity": "detailed"}),
        ),
    ];
    for path in [
        "src/deep.rs",
        "src/deep.js",
        "src/deep.ts",
        "src/deep.py",
        "src/deep.go",
        "src/Deep.java",
        "src/deep.c",
        "src/deep.cpp",
        "src/Deep.cs",
        "src/deep.rb",
    ] {
        calls.push((
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": path}),
        ));
    }
    for (tool, args) in calls {
        let out = call(&root, tool, &args.to_string());
        assert_clean_exit(&format!("call {tool} {args}"), &out);
        assert_eq!(out.status.code(), Some(0), "{}", describe(tool, &out));
    }
    for path in [
        "src/chain.js",
        "src/chain.rs",
        "src/chain.py",
        "src/chain.go",
        "src/chain.c",
        "src/Chain.java",
        "src/chain.rb",
    ] {
        let args = json!({"op": "outline", "repo": [REPO], "path": path});
        let out = call(&root, "symbol", &args.to_string());
        assert_clean_exit(&format!("outline {path}"), &out);
        let page: Value = serde_json::from_slice(&out.stdout).unwrap();
        let names: Vec<&str> = page["symbols"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|s| s["name"].as_str())
            .collect();
        assert!(names.contains(&"after"), "{path}: {names:?}");
    }
}

/// Tool arguments nested 60,000 levels deep, on the command line of `exograph call`:
/// serde_json's recursion limit (128) refuses them. (60,000 levels keep the argument
/// under Linux's 128 KiB limit on one command-line argument; 300,000 could not be
/// passed there at all.) A regular expression with 60,000 nested groups is refused by
/// the 4,096-byte query limit, and one with 2,045 nested
/// groups (as deep as fits in that limit) is answered or refused without a panic.
#[test]
fn deep_json_arguments_and_regex_groups_do_not_crash_the_process() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    t.write_note("a.md", "# A\n\nprice\n");
    let root = t.root.dir().to_path_buf();
    let out = exograph()
        .arg("sync")
        .arg("--root")
        .arg(&root)
        .output()
        .unwrap();
    assert_clean_exit("sync", &out);

    let deep_args = format!(
        "{{\"query\": \"price\", \"scope\": {}}}",
        nested_to(CMDLINE_DEEP, "[", "", "]")
    );
    let out = call(&root, "search", &deep_args);
    assert_clean_exit("deep JSON arguments", &out);
    assert_eq!(
        out.status.code(),
        Some(1),
        "{}",
        describe("deep JSON", &out)
    );

    let regex = nested_to(CMDLINE_DEEP, "(", "price", ")");
    let out = call(
        &root,
        "search",
        &json!({"query": regex, "mode": "regex"}).to_string(),
    );
    assert_clean_exit("deep regex groups", &out);
    assert_eq!(out.status.code(), Some(1), "{}", describe("regex", &out));

    let regex = nested_to(2_045, "(", "price", ")");
    assert!(regex.len() <= 4_096);
    let out = call(
        &root,
        "search",
        &json!({"query": regex, "mode": "regex"}).to_string(),
    );
    assert_clean_exit("2,045 nested regex groups", &out);
}

/// A JSON-RPC frame nested 300,000 levels deep on the standard input of `exograph serve`:
/// the server ends by itself, without a panic.
#[test]
fn a_deep_json_rpc_frame_does_not_crash_the_stdio_server() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    let mut child = exograph()
        .arg("serve")
        .arg("--root")
        .arg(t.root.dir())
        .args(["--as", "person:alex"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let frame = format!(
        "{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{}}}\n",
        nested("[", "", "]")
    );
    {
        let mut stdin = child.stdin.take().unwrap();
        // The server may close its end once it gives up on the frame.
        let _ = stdin.write_all(frame.as_bytes());
    }
    let status = wait_or_kill(&mut child, Duration::from_secs(120));
    let out = child.wait_with_output().unwrap();
    let out = Output { status, ..out };
    assert_clean_exit("serve with a deep frame", &out);
}

fn wait_or_kill(child: &mut std::process::Child, limit: Duration) -> ExitStatus {
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().unwrap() {
            return status;
        }
        if start.elapsed() > limit {
            child.kill().unwrap();
            panic!("the server did not exit within {limit:?} after its input closed");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}
