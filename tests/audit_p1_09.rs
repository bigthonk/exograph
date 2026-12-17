//! Audit P1, check 1.9 (sequence-level tests), on commit b0ae803.
//!
//! The model-based property test of this check is a separate package,
//! `docs/audits/harness/2026-12-p1-props/`, because proptest is not a dependency of
//! exograph. This file holds the fixed sequences that check pinned down: two writers of
//! one chain in two sessions, a write lost between its log line and its note, retries,
//! and `rm -rf index/` followed by a sync. Everything goes through
//! `exograph::mcp::call_tool`, the entry point of every surface, on a real root in a
//! temporary directory with real `git init`.
//!
//! A write "lost between its log line and its note" is made by putting the note's old
//! bytes back after the write: that is what a process killed after its log line and
//! before its rename leaves on disk (the log line, and the note as it was).
//!
//! An ignored test whose reason starts "audit P1 finding" asserts the CORRECT behaviour
//! and FAILS on b0ae803: it is the reproducer of that finding. The other tests are
//! sequences the code handles correctly, and pass.
//!
//! Run:
//!   cargo test --locked --test audit_p1_09                 (the passing evidence)
//!   cargo test --locked --test audit_p1_09 -- --ignored    (the findings)

use exograph::access::{Caller, Chain};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alice]\n";

/// A root whose one person is alice, and two sessions of alice's, as two processes
/// started with `--as person:alice` would be. Neither holds the indexer lease.
struct Two {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    /// The session whose id sorts LAST.
    late: Ctx,
    /// The session whose id sorts FIRST.
    early: Ctx,
}

fn two() -> Two {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
    let open = || {
        let caller = Caller::local(Chain::parse("person:alice").unwrap());
        Ctx::open_as(t.root.clone(), Some(caller), false).unwrap()
    };
    let (a, b) = (open(), open());
    let (early, late) = if a.session < b.session {
        (a, b)
    } else {
        (b, a)
    };
    Two {
        _tmp: tmp,
        t,
        late,
        early,
    }
}

fn note_path(t: &TestRoot) -> std::path::PathBuf {
    t.root.dir().join("vaults/person/alice/n.md")
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

fn create_args(text: &str) -> Value {
    json!({"note": "n.md", "title": "N", "observations": [observation(text)]})
}

fn append_args(checksum: &Value, text: &str) -> Value {
    json!({"note": "n.md", "expected_checksum": checksum, "observations": [observation(text)]})
}

fn ok(ctx: &mut Ctx, tool: &str, args: &Value) -> Value {
    call_tool(ctx, tool, args).unwrap_or_else(|e| panic!("{tool} {args}: {e:?}"))
}

fn sync(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
}

/// The write id the index credits each observation line of `n.md` with, in file order.
fn credited(ctx: &mut Ctx) -> Vec<(u64, String)> {
    let read = ok(
        ctx,
        "read",
        &json!({"note": "n.md", "verbosity": "detailed"}),
    );
    read["lines"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| {
            (
                l["loc"]["lines"][0].as_u64().unwrap(),
                l["write_id"].as_str().unwrap_or("").to_string(),
            )
        })
        .collect()
}

/// The `time` of every entry of the write log of `person/alice`.
fn log_times(t: &TestRoot) -> Vec<String> {
    let mut times = Vec::new();
    let writes = t.root.dir().join("vaults/person/alice/.exograph/writes");
    for month in std::fs::read_dir(writes).unwrap().flatten() {
        for file in std::fs::read_dir(month.path()).unwrap().flatten() {
            for line in std::fs::read_to_string(file.path()).unwrap().lines() {
                let v: Value = serde_json::from_str(line).unwrap();
                if v.get("id").is_some() {
                    times.push(v["time"].as_str().unwrap().to_string());
                }
            }
        }
    }
    times
}

/// Runs `scenario` on fresh roots until all its log entries carry the same second, and
/// returns that run. Two calls almost always fall in one second; a run that straddles
/// a second boundary is thrown away.
fn in_one_second(scenario: impl Fn() -> (Two, Value)) -> (Two, Value) {
    for _ in 0..20 {
        let (two, out) = scenario();
        let times = log_times(&two.t);
        if times.windows(2).all(|w| w[0] == w[1]) {
            return (two, out);
        }
    }
    panic!("twenty runs each straddled a second boundary");
}

// ---------------------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------------------

/// P1-09-1. A write lost between its log line and its note, retried with identical lines
/// from another session of the same chain within the same second: the retry landed, so
/// contract 5.2 and rule 73 give it the credit ("the log's order within one second, by
/// session id, cannot take a landed write for an abandoned one"). When the retrying
/// session's id sorts first, the index credits the abandoned write instead, and `links`
/// shows the line's author as served what the abandoned attempt was served.
#[test]
fn a_retry_from_another_session_in_the_same_second_gets_the_credit() {
    let (mut two, retry_id) = in_one_second(|| {
        let mut two = two();
        // The session that sorts last reads a note, writes, and its note is lost.
        ok(
            &mut two.late,
            "note_append",
            &json!({"note": "other.md", "title": "Other", "observations": [observation("cobalt")]}),
        );
        ok(&mut two.late, "read", &json!({"note": "other.md"}));
        ok(&mut two.late, "note_append", &create_args("amber"));
        std::fs::remove_file(note_path(&two.t)).unwrap();
        // The session that sorts first, served nothing, retries the same call; it lands.
        let retry = ok(&mut two.early, "note_append", &create_args("amber"));
        (two, retry["write_id"].clone())
    });
    sync(&two.t);
    let credit = credited(&mut two.early);
    let evidence = ok(
        &mut two.early,
        "links",
        &json!({"note": "n.md", "kind": ["evidence"]}),
    )["edges"]
        .clone();
    let abandoned = format!("{}.2", two.late.session);
    assert_eq!(
        (credit, evidence),
        (
            vec![(12, retry_id.as_str().unwrap().to_string())],
            json!([])
        ),
        "the line the retry landed is credited to the retry, whose session was served nothing; the abandoned write is {abandoned:?}"
    );
}

/// P1-09-2. The same line written twice to one note by two sessions of one chain in the
/// same second: each write's answer names the line it put in the note (`written`), and
/// the index should credit each copy to the write that put it there. When the second
/// writer's session id sorts first, the index swaps them.
#[test]
fn identical_lines_of_two_sessions_in_one_second_keep_their_own_writes() {
    let (mut two, answers) = in_one_second(|| {
        let mut two = two();
        let first = ok(&mut two.late, "note_append", &create_args("amber"));
        let second = ok(
            &mut two.early,
            "note_append",
            &append_args(&first["checksum"], "amber"),
        );
        (two, json!([first, second]))
    });
    sync(&two.t);
    let want: Vec<(u64, String)> = answers
        .as_array()
        .unwrap()
        .iter()
        .map(|a| {
            (
                a["written"][0]["line"].as_u64().unwrap(),
                a["write_id"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    assert_eq!(
        credited(&mut two.early),
        want,
        "each copy is credited to the write whose answer named its line"
    );
}

// ---------------------------------------------------------------------------------------
// Evidence: sequences handled correctly
// ---------------------------------------------------------------------------------------

/// A retry of a landed write, byte for byte, is refused (`stale_checksum` for an append,
/// `invalid_argument` for a create), and the note keeps one copy of the lines.
#[test]
fn a_retry_of_a_landed_write_is_refused_and_the_lines_stay_once() {
    let mut two = two();
    let created = ok(&mut two.early, "note_append", &create_args("amber"));
    let again = call_tool(&mut two.early, "note_append", &create_args("amber"));
    assert_eq!(again.unwrap_err().code(), "invalid_argument");
    let args = append_args(&created["checksum"], "birch");
    ok(&mut two.early, "note_append", &args);
    for ctx in [&mut two.early, &mut two.late] {
        let again = call_tool(ctx, "note_append", &args);
        assert_eq!(again.unwrap_err().code(), "stale_checksum");
    }
    let text = std::fs::read_to_string(note_path(&two.t)).unwrap();
    assert_eq!(text.matches("] amber #stated").count(), 1, "{text}");
    assert_eq!(text.matches("] birch #stated").count(), 1, "{text}");
}

/// A write lost between its log line and its note, retried by the same session: the
/// retry lands and is credited; the lost entry is ignored.
#[test]
fn a_lost_write_retried_by_the_same_session_is_credited_to_the_retry() {
    let mut two = two();
    let created = ok(&mut two.early, "note_append", &create_args("amber"));
    let before = std::fs::read(note_path(&two.t)).unwrap();
    let args = append_args(&created["checksum"], "birch");
    ok(&mut two.early, "note_append", &args);
    std::fs::write(note_path(&two.t), &before).unwrap();
    let retry = ok(&mut two.early, "note_append", &args);
    sync(&two.t);
    assert_eq!(
        credited(&mut two.early),
        vec![
            (12, created["write_id"].as_str().unwrap().to_string()),
            (13, retry["write_id"].as_str().unwrap().to_string()),
        ]
    );
}

/// The same lost write retried from the other session when that session's id sorts
/// LAST: the retry is credited. P1-09-1 is the same sequence with the order reversed.
#[test]
fn a_retry_from_a_session_that_sorts_later_gets_the_credit() {
    let mut two = two();
    ok(&mut two.early, "note_append", &create_args("amber"));
    std::fs::remove_file(note_path(&two.t)).unwrap();
    let retry = ok(&mut two.late, "note_append", &create_args("amber"));
    sync(&two.t);
    assert_eq!(
        credited(&mut two.late),
        vec![(12, retry["write_id"].as_str().unwrap().to_string())]
    );
}

/// `rm -rf index/` and a sync give the same answers as before, byte for byte, and with
/// no index a search is `not_indexed` while a concise read still reads the file.
#[test]
fn deleting_the_index_and_syncing_gives_identical_answers() {
    let mut two = two();
    let created = ok(&mut two.early, "note_append", &create_args("amber birch"));
    ok(
        &mut two.late,
        "note_append",
        &append_args(&created["checksum"], "birch cobalt"),
    );
    sync(&two.t);
    let ask = |ctx: &mut Ctx| {
        (
            ok(
                ctx,
                "search",
                &json!({"query": "birch", "scope": ["notes"], "verbosity": "detailed"}),
            ),
            ok(
                ctx,
                "read",
                &json!({"note": "n.md", "verbosity": "detailed"}),
            ),
        )
    };
    let before = ask(&mut two.early);
    assert_eq!(before.0["hits"].as_array().unwrap().len(), 2);
    std::fs::remove_dir_all(two.t.root.dir().join("index")).unwrap();
    let gone = call_tool(&mut two.early, "search", &json!({"query": "birch"}));
    assert_eq!(gone.unwrap_err().code(), "not_indexed");
    ok(&mut two.early, "read", &json!({"note": "n.md"}));
    sync(&two.t);
    assert_eq!(ask(&mut two.early), before);
    assert_eq!(ask(&mut two.late), before);
}
