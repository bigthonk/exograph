//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "u": `src/util.rs`, `src/error.rs`, `src/main.rs`,
//! `src/access/`, `src/store/`, `src/git/`. Run A: from each lint hit outward.
//!
//! Audited commit: 82c8c3f. The 101 hits and their classes are in
//! `docs/audits/2026-12-p0-evidence/07ua-hits.tsv`.
//!
//! Every test here sends hostile input through a surface that input really arrives by:
//! a tool call (`exograph::mcp::call_tool`, which is what `exograph call`, the stdio
//! server and the HTTP server all run), the built binary's command line, a file placed
//! in a root or a vault, the content of a git repository that is then cloned and
//! indexed, or the state of the index on disk.
//!
//! A panic inside a tool does not unwind into the test: `call_tool` catches it and
//! answers `internal: tool <name> panicked: ...`. So "did not panic" is asserted as
//! "the answer is not an `internal` error that says `panicked`", and where the binary
//! is run, as "the exit status is not 101 and standard error does not say `panicked`".
//!
//! - An ordinary `#[test]` is a hostile case the code handles correctly. It passes.
//! - `#[ignore = "audit P0 finding <id>: ..."]` would mark a test that asserts the
//!   correct behaviour and fails on the audited commit. This file has none: run A found
//!   no input-reachable panic in its 101 hits.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` marks a passing test that is too slow
//!   for the ordinary suite.
//!
//! Run it:
//!
//! ```sh
//! cargo test --locked --test audit_p0_07ua
//! cargo test --locked --test audit_p0_07ua -- --ignored
//! ```

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, Command, Output, Stdio};
use std::sync::mpsc::channel;
use std::time::{Duration, Instant};

use exograph::Error;
use exograph::access::{Chain, caller_from_flags, credential};
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, TestRoot};
use exograph::store::{Root, Shard, SyncOptions, sync_all};
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";

/// How long a process may take to answer. Generous: the machine is shared.
const ANSWER: Duration = Duration::from_secs(120);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session that reads the index, for the test root's agent acting for its person.
fn reader(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

/// Runs a tool and fails the test when the tool panicked. Returns the outcome.
fn call(ctx: &mut Ctx, tool: &str, args: Value) -> Result<Value, Error> {
    let outcome = call_tool(ctx, tool, &args);
    if let Err(e) = &outcome {
        let text = e.to_string();
        assert!(!text.contains("panicked"), "{tool} {args} panicked: {text}");
        // The body the server would send is built without a panic too.
        let body = e.to_json();
        assert_eq!(body["error"]["code"], e.code(), "{tool} {args}");
    }
    outcome
}

/// Like [`call`], for input that is wrong: the answer must be an error with one of the
/// contract's codes, never `internal`.
fn refused(ctx: &mut Ctx, tool: &str, args: Value) -> Error {
    match call(ctx, tool, args.clone()) {
        Ok(value) => panic!("{tool} {args} should fail, and answered {value}"),
        Err(e) => {
            assert_ne!(e.code(), "internal", "{tool} {args}: {e}");
            e
        }
    }
}

fn exograph(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .stdin(Stdio::null())
        .output()
        .expect("run exograph")
}

/// Fails the test when the process died of a panic: exit status 101, or a panic
/// message on standard error.
fn assert_no_panic(what: &str, out: &Output) {
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_ne!(out.status.code(), Some(101), "{what}: {stderr}");
    assert!(out.status.code().is_some(), "{what}: killed by a signal");
    assert!(!stderr.contains("panicked"), "{what}: {stderr}");
}

/// A repository with one source file and one commit, a root that tracks it, synced.
fn small_root(tmp: &Path) -> (TestRepo, TestRoot) {
    let mut repo = TestRepo::init(tmp.join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.write("docs/naïve/überblick.md", "# Überblick\n\nprice\n");
    repo.commit("Add price");
    let t = TestRoot::new(tmp.join("root"), &[(REPO, &repo)]);
    t.write_note(
        "projects/pricing.md",
        "---\ntitle: Pricing\ntype: note\n---\n\n# Pricing\n\n- [fact] The price is one #stated (by:alex 2026-11-30)\n",
    );
    sync(&t);
    (repo, t)
}

// ---------------------------------------------------------------------------
// The effect of a panic
// ---------------------------------------------------------------------------

/// What a panic inside a tool does to a session, shown without a panic to hand: none
/// of the 101 hits of this run is reachable, and the step that runs a tool
/// (`mcp::call_with`) is private to the crate, so a test here cannot put a panicking
/// tool behind it. The crate's own unit tests do exactly that, and they are the
/// evidence for the panic itself:
///
/// ```sh
/// cargo test --locked --lib -- mcp::tests::a_panic_inside_a_tool_is_an_internal_error \
///     mcp::server::tests::tool_calls_run_against_the_shared_session
/// ```
///
/// What this test adds, through the public surface: a call that fails with `internal`
/// or any other error leaves the same session answering, with its read-set as it was.
#[test]
fn a_failed_call_leaves_the_session_answering() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let mut ctx = reader(&t);
    let before = call(&mut ctx, "status", json!({})).unwrap();
    for (tool, args) in [
        ("frobnicate", json!({})),
        ("search", json!({})),
        ("search", json!("not an object")),
        ("read", json!({"repo": REPO, "path": "no/such/file.rs"})),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs", "lines": [9, 2]}),
        ),
    ] {
        refused(&mut ctx, tool, args);
    }
    let after = call(&mut ctx, "status", json!({})).unwrap();
    assert_eq!(before["server"], after["server"]);
    let found = call(&mut ctx, "search", json!({"query": "price"})).unwrap();
    assert!(found.to_string().contains("src/lib.rs"), "{found}");
}

// ---------------------------------------------------------------------------
// src/util.rs: dates and times (lines 250 to 338)
// ---------------------------------------------------------------------------

/// Strings built to put a multi-byte character at each byte offset the date and time
/// parsers slice or index at (4, 5, 7, 8, 10, 11, 13, 14, 16, 17, 19 and after), and
/// to have each length the parsers branch on (4, 7, 10, 20 and more).
fn hostile_whens() -> Vec<String> {
    let mut all: Vec<String> = [
        // Exactly 20 bytes with `T` at byte 10 and five two-byte characters before it.
        "éééééT00:00:00Z",
        // A two-byte character across byte 4.
        "202é-01-1T00:00:00Z",
        // A two-byte character at bytes 4 and 5, `T` at byte 10.
        "2026é-011T00:00:00Z",
        // Byte 10 is the second byte of a character.
        "2026-01-0éT00:00:00Z",
        // Multi-byte characters where the hour, minute and second are read.
        "2026-01-01Té0:00:00Z",
        "2026-01-01T00:é:00Z",
        "2026-01-01T00:00:éZ",
        "2026-01-01T00é00é00Z",
        // The fraction: empty, not digits, and nothing after it.
        "2026-01-01T00:00:00.",
        "2026-01-01T00:00:00.é",
        "2026-01-01T00:00:00.123",
        "2026-01-01T00:00:00.123é",
        // Offsets.
        "2026-01-01T00:00:00+é9:00",
        "2026-01-01T00:00:00+24:00",
        "2026-01-01T00:00:00-00:60",
        "2026-01-01T00:00:00+0000",
        "2026-01-01T00:00:00ZZ",
        // Out of range, and the leap second the parser allows.
        "2026-01-01T24:00:00Z",
        "2026-01-01T23:60:00Z",
        "2026-01-01T23:59:61Z",
        "2026-02-30T00:00:00Z",
        "0000-00-00T00:00:00Z",
        "9999-12-31T23:59:60+23:59",
        // Lengths 4, 7 and 10 in bytes that are not dates.
        "éé",
        "2026€",
        "2026-é",
        "2026-01€",
        "2026-01-é",
        "2026-13-01",
        "2026-00-10",
        "2026-02-29",
        "٢٠٢٦-٠١-٠١",
        "２０２６",
        // One byte short of a time, and a lone `T`.
        "2026-01-01T00:00:00",
        "T",
        "\u{0}",
        "-",
        "--",
        "-2026-01-01",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    all.push("9".repeat(4096));
    all.push(format!("2026-01-01T00:00:00.{}Z", "9".repeat(4096)));
    all
}

#[test]
fn hostile_dates_and_times_in_tool_arguments_are_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let mut ctx = reader(&t);
    for when in hostile_whens() {
        for field in ["since", "until", "as_of"] {
            let mut args = json!({"query": "price", "scope": ["code", "notes", "commits"]});
            args[field] = json!(when);
            let _ = call(&mut ctx, "search", args);
        }
        for field in ["since", "until"] {
            let mut args = json!({"op": "log", "repo": [REPO]});
            args[field] = json!(when);
            let _ = call(&mut ctx, "history", args);
        }
        let _ = call(
            &mut ctx,
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "as_of": when}),
        );
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs", "until": when}),
        );
    }
    // A time that is a time is taken as one.
    let all = call(
        &mut ctx,
        "history",
        json!({"op": "log", "repo": [REPO], "until": "2099-01-01T00:00:00.5+01:00"}),
    )
    .unwrap();
    assert_eq!(all["commits"].as_array().unwrap().len(), 1, "{all}");
    let none = call(
        &mut ctx,
        "history",
        json!({"op": "log", "repo": [REPO], "since": "2099-01-01"}),
    )
    .unwrap();
    assert_eq!(none["commits"].as_array().unwrap().len(), 0, "{none}");
}

/// Dates on note lines, in frontmatter and in the write log are file content. The
/// note-line patterns pass only ASCII digits on to the date parser; this places the
/// near misses in a vault and has them indexed and served.
#[test]
fn hostile_dates_in_vault_files_are_indexed_and_served() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    let mut note = String::from(
        "---\ntitle: Dates\ntype: note\ncreated: 2026-02-30T25:61:61Z\n---\n\n# Dates\n\n",
    );
    for (i, when) in hostile_whens().iter().enumerate() {
        if when.len() > 200 || when.contains('\u{0}') {
            continue;
        }
        note.push_str(&format!(
            "- [fact] Line {i} @effective:{when} #stated (by:alex {when})\n"
        ));
        note.push_str(&format!(
            "- [fact] Range {i} @effective[{when}, {when}) #stated (by:alex@0123abcd {when}) ({when})\n"
        ));
    }
    note.push_str(
        "- [fact] Good @effective[2026-01, 2026-02) #stated (by:alex 2026-11-30) (2026-11)\n",
    );
    t.write_note("dates.md", &note);

    // A write, so that the vault has a write log; then lines like its own with times
    // and checksums the log's reader must refuse.
    drop(testkit::wait_for_lease(&t.root));
    let mut writer = testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap();
    call(
        &mut writer,
        "note_append",
        json!({"note": "log.md", "title": "Log",
               "observations": [{"category": "fact", "text": "naïve café", "provenance": "stated",
                                 "unsourced": "the audit", "date": "2026-02"}]}),
    )
    .unwrap();
    drop(writer);
    let writes = t.vault().writes_dir();
    let month = std::fs::read_dir(&writes)
        .unwrap()
        .map(|e| e.unwrap().path())
        .find(|p| p.is_dir())
        .expect("the write log has a month");
    let log = std::fs::read_dir(&month)
        .unwrap()
        .map(|e| e.unwrap().path())
        .find(|p| p.extension().is_some_and(|e| e == "jsonl"))
        .expect("the write log has a file");
    let line: Value = serde_json::from_str(
        std::fs::read_to_string(&log)
            .unwrap()
            .lines()
            .next()
            .unwrap(),
    )
    .unwrap();
    let session = "0123456789ab";
    let mut forged = String::new();
    for (n, when) in hostile_whens().iter().enumerate() {
        let mut entry = line.clone();
        entry["session"] = json!(session);
        entry["id"] = json!(format!("{session}.{}", n + 1));
        entry["time"] = json!(when);
        entry["before"] = json!(format!("sha256:{}", "é".repeat(32)));
        forged.push_str(&entry.to_string());
        forged.push('\n');
    }
    forged.push_str("{\"v\":1,\"write\":\"0123456789ab.1\",\"vault\":\"org\",\"notes\":[{\"path\":\"a.md\",\"checksum\":\"sha256:éééééééééééééééééééééééééééééééé\",\"at\":1}]}\n");
    std::fs::write(month.join(format!("{session}.jsonl")), forged).unwrap();

    sync(&t);
    let mut ctx = reader(&t);
    let read = call(&mut ctx, "read", json!({"note": "dates.md"})).unwrap();
    assert!(read.to_string().contains("Good"), "{read}");
    let found = call(
        &mut ctx,
        "search",
        json!({"query": "Line", "scope": ["notes"], "limit": 200}),
    )
    .unwrap();
    assert!(found.to_string().contains("dates.md"), "{found}");
    for when in ["2026-01-15", "2026-01-15T00:00:00Z", "2025-12-31"] {
        let _ = call(
            &mut ctx,
            "search",
            json!({"query": "Good", "scope": ["notes"], "as_of": when}),
        );
    }
    let _ = call(&mut ctx, "links", json!({"note": "dates.md"}));
    let _ = call(&mut ctx, "links", json!({"note": "log.md"}));
    call(&mut ctx, "status", json!({"verbosity": "detailed"})).unwrap();
}

/// The pure parsers of `src/util.rs`, called directly with every single-character
/// change of inputs they accept. This is not a surface, so a panic here would be a
/// hypothesis and not a finding; it is here because the tests above show that tool
/// arguments and file contents reach these functions unchanged, and this covers far
/// more strings than a tool call per string could.
#[test]
fn the_pure_parsers_take_every_single_character_change() {
    use exograph::util::{
        NoteDate, Oid, WhenDate, format_rfc3339, hex_decode, parse_checksum, parse_rfc3339,
    };
    let replacements = [
        "", "0", "9", "-", ":", ".", "T", "Z", "+", " ", "\u{0}", "é", "€", "𝄞", "٣", "\u{301}",
        "\u{feff}", "éé",
    ];
    let seeds = [
        "2026",
        "2026-02",
        "2026-02-28",
        "2024-02-29",
        "2026-11-30T22:14:05Z",
        "2026-11-30t22:14:05z",
        "2026-11-30T22:14:05.5Z",
        "2026-11-30T22:14:05.123456789+01:00",
        "2026-11-30T22:14:60-23:59",
        "0000-01-01T00:00:00Z",
        "9999-12-31T23:59:59Z",
        "da39a3ee5e6b4b0d3255bfef95601890afd80709",
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    ];
    let mut tried = 0u32;
    let mut check = |text: &str| {
        tried += 1;
        if let Some(unix) = parse_rfc3339(text) {
            assert_eq!(parse_rfc3339(&format_rfc3339(unix)), Some(unix), "{text:?}");
        }
        if let Some(date) = NoteDate::parse(text) {
            assert_eq!(date.to_string(), text, "{text:?}");
            assert!(date.start_unix() < date.end_unix(), "{text:?}");
        }
        let _ = WhenDate::parse(text).map(|w| (w.lower_unix(), w.upper_unix()));
        if let Some(oid) = Oid::from_hex(text) {
            assert_eq!(oid.to_hex(), text, "{text:?}");
            assert_eq!(Oid::from_bytes(oid.as_bytes()), Some(oid));
        }
        let _ = text.parse::<Oid>();
        let _ = hex_decode(text);
        if let Some(sum) = parse_checksum(text) {
            assert_eq!(exograph::util::checksum_to_string(&sum), text);
        }
    };
    for seed in seeds {
        check(seed);
        let chars: Vec<char> = seed.chars().collect();
        for at in 0..=chars.len() {
            for with in replacements {
                // Put `with` in before position `at`.
                let mut inserted: String = chars[..at].iter().collect();
                inserted.push_str(with);
                inserted.extend(&chars[at..]);
                check(&inserted);
                // Put `with` in place of the character at `at`.
                if at < chars.len() {
                    let mut replaced: String = chars[..at].iter().collect();
                    replaced.push_str(with);
                    replaced.extend(&chars[at + 1..]);
                    check(&replaced);
                }
            }
            // Cut the text short at `at`.
            check(&chars[..at].iter().collect::<String>());
        }
    }
    assert!(tried > 13_000, "{tried}");
    // Times at the ends of the range print and read back.
    for unix in [i64::MIN / 2, -1, 0, 1, 253_402_300_799, i64::MAX / 2] {
        let _ = parse_rfc3339(&format_rfc3339(unix));
        let _ = NoteDate::from_unix(unix).to_string();
    }
}

/// The two glob matchers of `src/util.rs`, called directly with every pattern and
/// every path of up to four characters over `a`, `é`, `*`, `/` and `.`. As above, this
/// is not a surface. It checks two things the code promises besides not panicking: a
/// pattern without a star matches the path that is its own text, and `**` matches
/// every path.
#[test]
fn the_glob_matchers_take_every_short_pattern_and_path() {
    use exograph::util::{path_glob_match, path_glob_prefix, repo_glob_match};
    let alphabet = ['a', 'é', '*', '/', '.'];
    let mut words = vec![String::new()];
    let mut from = 0;
    for _ in 0..4 {
        let until = words.len();
        for i in from..until {
            for c in alphabet {
                let mut next = words[i].clone();
                next.push(c);
                words.push(next);
            }
        }
        from = until;
    }
    assert_eq!(words.len(), 781);
    let mut matched = 0u32;
    for pattern in &words {
        let _ = path_glob_prefix(pattern);
        for path in &words {
            if path_glob_match(pattern, path) {
                matched += 1;
            }
            let _ = repo_glob_match(pattern, path);
        }
        if !pattern.contains('*') {
            assert!(path_glob_match(pattern, pattern), "{pattern:?}");
            assert!(repo_glob_match(pattern, pattern), "{pattern:?}");
        }
        assert!(path_glob_match("**", pattern), "{pattern:?}");
        assert!(path_glob_match("**/**", pattern), "{pattern:?}");
    }
    assert!(matched > 0);
}

// ---------------------------------------------------------------------------
// src/util.rs: object ids and hex (lines 22, 23, 78, 96), src/git/mirror.rs:72
// ---------------------------------------------------------------------------

#[test]
fn hostile_commit_ids_in_tool_arguments_are_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, t) = small_root(tmp.path());
    let head = repo.head().to_hex();
    let mut ctx = reader(&t);
    let hostile: Vec<String> = vec![
        "é".repeat(20),              // 40 bytes, 20 characters
        "é".repeat(32),              // 64 bytes
        "€".repeat(13) + "a",        // 40 bytes
        head.to_uppercase(),         // not lowercase
        head[..39].to_string(),      // one short
        format!("{head}0"),          // one long
        format!("{}é", &head[..38]), // 40 bytes, the last two one character
        "0".repeat(40),              // no such commit
        "0".repeat(64),              // a SHA-256 id in a SHA-1 repository
        "f".repeat(64),
        "g".repeat(40),
        " ".repeat(40),
        format!("{head}\n"),
        format!("{head}^{{tree}}"),
        "HEAD~999999999".to_string(),
        "@{-1}".to_string(),
        "-".to_string(),
        "--output=x".to_string(),
    ];
    for id in &hostile {
        let _ = call(&mut ctx, "read", json!({"repo": REPO, "commit": id}));
        let _ = call(
            &mut ctx,
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "ref": id}),
        );
        let _ = call(
            &mut ctx,
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "as_of": id}),
        );
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "log", "repo": [REPO], "since": id, "until": id}),
        );
        let _ = call(
            &mut ctx,
            "read",
            json!({"anchor": format!("code://{REPO}@{id}")}),
        );
        let _ = call(
            &mut ctx,
            "read",
            json!({"anchor": format!("code://{REPO}/src/lib.rs#L1-L1@{id}")}),
        );
    }
    // The real id is served, in full and as the diff of its commit.
    let diff = call(&mut ctx, "read", json!({"repo": REPO, "commit": head})).unwrap();
    assert!(diff.to_string().contains(&head), "{diff}");
}

/// A note may pin an anchor to any text where a commit id belongs; the drift check and
/// the links tool read it.
#[test]
fn hostile_commit_ids_in_note_anchors_are_indexed_and_served() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    let head = repo.commit("Add price").to_hex();
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let mut note = String::from("---\ntitle: Anchors\ntype: note\n---\n\n# Anchors\n\n");
    let ids = [
        head.clone(),
        head[..7].to_string(),
        head.to_uppercase(),
        "é".repeat(20),
        "é".repeat(32),
        "0".repeat(40),
        "0".repeat(64),
        format!("{}é", &head[..38]),
        "g".repeat(40),
        String::new(),
    ];
    for (i, id) in ids.iter().enumerate() {
        note.push_str(&format!(
            "- [fact] Anchor {i} code://{REPO}/src/lib.rs@{id} #stated (by:alex 2026-11-30)\n"
        ));
        note.push_str(&format!(
            "- [fact] Lines {i} code://{REPO}/src/lib.rs#L1-L1@{id} #stated (by:alex 2026-11-30)\n"
        ));
        note.push_str(&format!(
            "- [fact] Symbol {i} code://{REPO}/src/lib.rs#price@{id} #stated (by:alex 2026-11-30)\n"
        ));
    }
    t.write_note("anchors.md", &note);
    sync(&t);
    let mut ctx = reader(&t);
    let links = call(
        &mut ctx,
        "links",
        json!({"note": "anchors.md", "limit": 200, "verbosity": "detailed"}),
    )
    .unwrap();
    assert!(links.to_string().contains("src/lib.rs"), "{links}");
    let _ = call(
        &mut ctx,
        "links",
        json!({"repo": REPO, "path": "src/lib.rs", "limit": 200}),
    );
    let _ = call(
        &mut ctx,
        "links",
        json!({"note": "anchors.md", "group_by": "drift"}),
    );
    call(&mut ctx, "read", json!({"note": "anchors.md"})).unwrap();
}

// ---------------------------------------------------------------------------
// src/util.rs: globs (lines 655 to 669 and 823 to 854)
// ---------------------------------------------------------------------------

#[test]
fn hostile_globs_in_tool_arguments_are_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let mut ctx = reader(&t);
    let stars = "*".repeat(2000);
    let deep = "**/".repeat(500);
    let many = "a*".repeat(500);
    let globs: Vec<&str> = vec![
        "*",
        "**",
        "**/**",
        "**/**/**/*",
        "/",
        "//",
        "///",
        ".",
        "./.",
        "./",
        "../..",
        "*/",
        "/*",
        "**/",
        "/**",
        "*.rs",
        "**/*.rs",
        "src",
        "src/",
        "src/*",
        "src/**",
        "src/lib.rs",
        "src/lib.rs/",
        "src/lib.rs/**",
        "src/lib.rs/x",
        "s*c/l*b.r*",
        "***",
        "**a",
        "a**",
        "é",
        "é*",
        "*é",
        "**/é/**",
        "docs/naïve/*",
        "docs/na*ve/überblick.md",
        "docs/*/ü*",
        "\u{0}",
        " ",
        "*\u{0}*",
        &stars,
        &deep,
        &many,
    ];
    for glob in &globs {
        let _ = call(
            &mut ctx,
            "search",
            json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"], "path": glob}),
        );
        let _ = call(
            &mut ctx,
            "search",
            json!({"query": "pri.e", "mode": "regex", "path": glob}),
        );
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "log", "repo": [REPO], "path": glob}),
        );
        let _ = call(
            &mut ctx,
            "symbol",
            json!({"op": "definitions", "name": "price", "path": glob}),
        );
        for tool in ["search", "status"] {
            let mut args = json!({"repo": [glob]});
            if tool == "search" {
                args["query"] = json!("price");
            }
            let _ = call(&mut ctx, tool, args);
        }
        let _ = call(
            &mut ctx,
            "search",
            json!({"query": "price", "scope": ["notes"], "vault": [glob]}),
        );
    }
    // The globs that name the file find it; the ones that do not, do not.
    for (glob, finds) in [
        ("**/*.rs", true),
        ("src", true),
        ("s*c/l*b.r*", true),
        ("**/**/**/*", true),
        ("*.rs", false),
        ("src/lib.rs/x", false),
    ] {
        let found = call(
            &mut ctx,
            "search",
            json!({"query": "price", "scope": ["code"], "path": glob}),
        )
        .unwrap();
        assert_eq!(
            found.to_string().contains("src/lib.rs"),
            finds,
            "{glob}: {found}"
        );
    }
    let found = call(
        &mut ctx,
        "search",
        json!({"query": "price", "scope": ["code"], "path": "docs/na*ve/ü*"}),
    )
    .unwrap();
    assert!(found.to_string().contains("überblick.md"), "{found}");
}

// ---------------------------------------------------------------------------
// src/git/mirror.rs: trees, binary test, line diff (149, 191, 215, 1112, 1134, 1137)
// ---------------------------------------------------------------------------

/// A repository whose content walks every flagged line of the mirror: the same subtree
/// under several names, a directory added and deleted whole, the same pair of changed
/// directories under two paths, empty files, a NUL at byte 7999 and at byte 8000, and
/// line changes whose common start and common end overlap.
#[test]
fn hostile_repository_content_is_indexed_and_served() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let mut commits = Vec::new();
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.write("empty.txt", "");
    repo.write("bin/nul-first.bin", b"\0");
    repo.write("bin/nul-7999.bin", [vec![b'a'; 7999], vec![0u8]].concat());
    repo.write(
        "bin/nul-8000.txt",
        [vec![b'a'; 8000], vec![0u8], b"\ntail\n".to_vec()].concat(),
    );
    repo.write("bin/exactly-8000.txt", "a".repeat(8000));
    repo.write("bin/not-utf8.txt", b"caf\xe9 \xff\xfe\n");
    for dir in ["dup/x", "dup/y", "dup/z/deep/x"] {
        repo.write(&format!("{dir}/one.rs"), "pub fn one() {}\n");
        repo.write(&format!("{dir}/sub/two.rs"), "pub fn two() {}\n");
    }
    repo.write("lines.txt", "a\n");
    commits.push(repo.commit("Start"));
    for (content, message) in [
        ("a\na\n", "Common start and end overlap, growing"),
        ("a\nb\na\n", "A line in the middle"),
        ("a\n", "Common start and end overlap, shrinking"),
        ("a", "No final line feed"),
        ("", "Emptied"),
        ("é\né\né\n", "Not ASCII"),
        ("é\r\né\ré\n\n\n", "Carriage returns and blank lines"),
        ("\n", "One blank line"),
    ] {
        repo.write("lines.txt", content);
        commits.push(repo.commit(message));
    }
    // The same pair of old and new directory under three paths, in one commit.
    for dir in ["dup/x", "dup/y", "dup/z/deep/x"] {
        repo.write(&format!("{dir}/sub/two.rs"), "pub fn two() -> u8 { 2 }\n");
    }
    commits.push(repo.commit("Change every copy the same way"));
    // A file becomes a directory, a directory a file, and a directory goes whole.
    repo.remove("empty.txt");
    repo.write("empty.txt/now-a-dir.txt", "x\n");
    repo.remove("dup/x/one.rs");
    repo.remove("dup/x/sub/two.rs");
    repo.write("dup/x", "now a file\n");
    repo.remove("dup/z/deep/x/one.rs");
    repo.remove("dup/z/deep/x/sub/two.rs");
    repo.write("bin/nul-7999.bin", "text now\n");
    repo.write("bin/nul-8000.txt", b"\0binary now");
    commits.push(repo.commit("Swap files and directories"));
    repo.add_note("refs/notes/ai", &commits[1], "model: example/model-1\n");
    commits.push(repo.commit("Empty commit"));

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    sync(&t);
    let mut ctx = reader(&t);

    for commit in &commits {
        let hex = commit.to_hex();
        for verbosity in ["concise", "detailed"] {
            call(
                &mut ctx,
                "read",
                json!({"repo": REPO, "commit": hex, "verbosity": verbosity}),
            )
            .unwrap();
        }
        let _ = call(
            &mut ctx,
            "read",
            json!({"repo": REPO, "commit": hex, "path": "lines.txt"}),
        );
        for path in [
            "lines.txt",
            "empty.txt",
            "bin/nul-8000.txt",
            "dup/x",
            "dup/x/one.rs",
        ] {
            let _ = call(
                &mut ctx,
                "read",
                json!({"repo": REPO, "path": path, "as_of": hex}),
            );
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "blame", "repo": [REPO], "path": path, "until": hex}),
            );
        }
    }
    for path in [
        "empty.txt/now-a-dir.txt",
        "bin/nul-first.bin",
        "bin/nul-7999.bin",
        "bin/nul-8000.txt",
        "bin/exactly-8000.txt",
        "bin/not-utf8.txt",
        "lines.txt",
        "dup/x",
        "dup/y/sub/two.rs",
    ] {
        let _ = call(&mut ctx, "read", json!({"repo": REPO, "path": path}));
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "blame", "repo": [REPO], "path": path}),
        );
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "log", "repo": [REPO], "path": path, "verbosity": "detailed"}),
        );
    }
    let log = call(
        &mut ctx,
        "history",
        json!({"op": "log", "repo": [REPO], "limit": 200, "verbosity": "detailed"}),
    )
    .unwrap();
    assert_eq!(
        log["commits"].as_array().unwrap().len(),
        commits.len(),
        "{log}"
    );
    for query in ["a", "é", "two", "\r"] {
        let _ = call(
            &mut ctx,
            "history",
            json!({"op": "pickaxe", "repo": [REPO], "query": query}),
        );
        let _ = call(
            &mut ctx,
            "search",
            json!({"query": query, "mode": "literal", "scope": ["diffs", "commits", "code"]}),
        );
    }
    for group in ["repo", "path", "author", "month", "kind"] {
        call(
            &mut ctx,
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": group}),
        )
        .unwrap();
    }
    call(
        &mut ctx,
        "map",
        json!({"node": REPO, "verbosity": "detailed"}),
    )
    .unwrap();
    let lines = call(&mut ctx, "read", json!({"repo": REPO, "path": "lines.txt"})).unwrap();
    assert!(lines.to_string().contains("lines.txt"), "{lines}");
}

/// A tree object as raw bytes: `(mode, name, object id)` for each entry, in the order
/// given, written without git's own checks.
fn raw_tree(repo: &TestRepo, entries: &[(&str, &[u8], &str)]) -> String {
    let mut bytes = Vec::new();
    for (mode, name, id) in entries {
        bytes.extend_from_slice(mode.as_bytes());
        bytes.push(b' ');
        bytes.extend_from_slice(name);
        bytes.push(0);
        bytes.extend_from_slice(&exograph::util::hex_decode(id).expect("an object id"));
    }
    repo.git_stdin(
        &["hash-object", "-t", "tree", "-w", "--stdin", "--literally"],
        &bytes,
    )
    .trim()
    .to_string()
}

/// Trees git itself never writes: names that are `.`, `..` or hold a `/`, a name
/// twice, names that are not UTF-8, a submodule entry, entries out of order, and the
/// same subtree under sound and unsound names. They are committed with plumbing,
/// cloned into a mirror, indexed, and read through the tools.
#[test]
fn malformed_trees_are_indexed_and_served() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    let base = repo.commit("Add price").to_hex();
    let blob = |text: &str| {
        repo.git_stdin(&["hash-object", "-w", "--stdin"], text.as_bytes())
            .trim()
            .to_string()
    };
    let one = blob("pub fn one() {}\n");
    let two = blob("pub fn two() {}\n");
    let inner = raw_tree(&repo, &[("100644", b"in.rs", &one)]);
    let inner2 = raw_tree(
        &repo,
        &[("100644", b"in.rs", &two), ("100644", b"..", &one)],
    );
    let absent = "1".repeat(40);
    let first = raw_tree(
        &repo,
        &[
            ("100644", b"zz.rs", &one),
            ("100644", b".", &one),
            ("100644", b"..", &one),
            ("100644", b"a/b.rs", &one),
            ("40000", b".", &inner),
            ("40000", b"x/y", &inner),
            ("40000", b"sub", &inner),
            ("40000", b"sub", &inner2),
            ("100644", b"sub", &one),
            ("40000", b"other", &inner),
            ("100644", b"\xff\xfe.rs", &one),
            ("40000", b"\xff", &inner),
            ("160000", b"module", &absent),
            ("100644", b"ok.rs", &two),
            ("100644", b"ok.rs", &one),
        ],
    );
    let second = raw_tree(
        &repo,
        &[
            ("40000", b"x/y", &inner2),
            ("40000", b"sub", &inner2),
            ("40000", b"other", &inner2),
            ("40000", b"\xff", &inner2),
            ("100644", b"ok.rs", &one),
            ("40000", b"ok.rs", &inner),
            ("100644", b"../escape.rs", &one),
        ],
    );
    let c1 = repo
        .git(&["commit-tree", &first, "-p", &base, "-m", "Malformed tree"])
        .trim()
        .to_string();
    let c2 = repo
        .git(&[
            "commit-tree",
            &second,
            "-p",
            &c1,
            "-m",
            "Another malformed tree",
        ])
        .trim()
        .to_string();
    repo.git(&["update-ref", "refs/heads/main", &c2]);

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let lease = t.lease();
    // A panic in the indexer would unwind into this test. The report may name an
    // error: git itself may refuse to transfer such trees.
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    let indexed = report.ok();
    let mut ctx = reader(&t);
    for commit in [&base, &c1, &c2] {
        let _ = call(&mut ctx, "read", json!({"repo": REPO, "commit": commit}));
        let _ = call(
            &mut ctx,
            "read",
            json!({"repo": REPO, "commit": commit, "verbosity": "detailed"}),
        );
        for path in [
            "ok.rs",
            "sub",
            "sub/in.rs",
            "x/y/in.rs",
            ".",
            "..",
            "a/b.rs",
            "../escape.rs",
        ] {
            let _ = call(
                &mut ctx,
                "read",
                json!({"repo": REPO, "path": path, "as_of": commit}),
            );
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "blame", "repo": [REPO], "path": path, "until": commit}),
            );
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "log", "repo": [REPO], "path": path, "until": commit}),
            );
        }
    }
    let _ = call(
        &mut ctx,
        "map",
        json!({"node": REPO, "verbosity": "detailed"}),
    );
    let _ = call(
        &mut ctx,
        "search",
        json!({"query": "one", "scope": ["code", "diffs"]}),
    );
    let _ = call(
        &mut ctx,
        "history",
        json!({"op": "log", "repo": [REPO], "verbosity": "detailed"}),
    );
    let _ = call(
        &mut ctx,
        "symbol",
        json!({"op": "definitions", "name": "one"}),
    );
    if indexed {
        // Nothing is served under a name that climbs out of the repository.
        let found = call(
            &mut ctx,
            "search",
            json!({"query": "one", "scope": ["code"]}),
        )
        .unwrap();
        assert!(!found.to_string().contains("escape.rs"), "{found}");
        let log = call(&mut ctx, "history", json!({"op": "log", "repo": [REPO]})).unwrap();
        assert_eq!(log["commits"].as_array().unwrap().len(), 3, "{log}");
    }
}

/// Commit objects git itself never writes but does transfer: author and committer
/// lines without an address, without a time, with times past 64 bits and time zones
/// past any, names that are not UTF-8, headers that repeat, and messages with NUL
/// bytes or none at all. Each is the child of the one before, so a walk meets all of
/// them. They are cloned into a mirror, indexed, and read through the tools.
#[test]
fn malformed_commits_are_indexed_and_served() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    let base = repo.commit("Add price").to_hex();
    let tree = repo
        .git(&["rev-parse", &format!("{base}^{{tree}}")])
        .trim()
        .to_string();
    let good = "Ada Fixture <ada@example.test> 1700003600 +0000";
    // (author, committer, what follows the committer line)
    let cases: Vec<(&[u8], &[u8], &[u8])> = vec![
        (b"Ada Fixture 1700003600 +0000", good.as_bytes(), b"\nNo address\n"),
        (b"Ada Fixture <ada@example.test>", good.as_bytes(), b"\nNo time\n"),
        (b"", b"", b"\nEmpty people\n"),
        (b" <> 0 +0000", b" <> 0 +0000", b"\nEmpty names\n"),
        (b"<<>> <<>> <> > 1 +0000", good.as_bytes(), b"\nBrackets\n"),
        (
            b"A <a@example.test> 99999999999999999999999999 +0000",
            b"A <a@example.test> 99999999999999999999999999 +0000",
            b"\nTimes past 64 bits\n",
        ),
        (
            b"A <a@example.test> 9223372036854775807 +0000",
            b"A <a@example.test> 9223372036854775807 +0000",
            b"\nThe last second of 64 bits\n",
        ),
        (
            b"A <a@example.test> -9223372036854775808 -0000",
            b"A <a@example.test> -9223372036854775808 -0000",
            b"\nThe first second of 64 bits\n",
        ),
        (
            b"A <a@example.test> 1700003600 +99999999999",
            b"A <a@example.test> 1700003600 -99999999",
            b"\nTime zones past any\n",
        ),
        (
            b"A <a@example.test> 1700003600 +2460",
            b"A <a@example.test> 1700003600 0",
            b"\nOdd time zones\n",
        ),
        (
            b"A <a@example.test> 1.5e9 UTC",
            b"A <a@example.test> yesterday",
            b"\nTimes that are not numbers\n",
        ),
        (
            b"\xff\xfe \xc3 <\xff@\xfe> 1700003600 +0000",
            b"\xc3\xa9 <\xc3\xa9@example.test> 1700003600 +0000",
            b"\n\xff\xfe not UTF-8 \xc3\n",
        ),
        (good.as_bytes(), good.as_bytes(), b""),
        (good.as_bytes(), good.as_bytes(), b"\n"),
        (good.as_bytes(), good.as_bytes(), b"\n\0\0\0\n\0"),
        (good.as_bytes(), good.as_bytes(), b"no blank line before the message"),
        (
            good.as_bytes(),
            good.as_bytes(),
            b"encoding ISO-8859-1\nencoding \xff\ngpgsig -----BEGIN\n \n x\nmergetag object 0\n\nHeaders\n",
        ),
        (
            good.as_bytes(),
            good.as_bytes(),
            b"\nTrailers\n\nCo-authored-by: \nCo-authored-by: <>\nCo-authored-by: \xff <\xfe>\nSigned-off-by\n: :\n",
        ),
    ];
    let mut indexed = 0;
    for (n, (author, committer, rest)) in cases.iter().enumerate() {
        let mut object = format!("tree {tree}\nparent {base}\n").into_bytes();
        object.extend_from_slice(b"author ");
        object.extend_from_slice(author);
        object.extend_from_slice(b"\ncommitter ");
        object.extend_from_slice(committer);
        object.push(b'\n');
        object.extend_from_slice(rest);
        let commit = repo
            .git_stdin(
                &[
                    "hash-object",
                    "-t",
                    "commit",
                    "-w",
                    "--stdin",
                    "--literally",
                ],
                &object,
            )
            .trim()
            .to_string();
        repo.git(&["update-ref", "refs/heads/main", &commit]);

        // A root of its own for each commit: one that cannot be read stops the
        // indexing of its repository, and the others must still be tried.
        let t = TestRoot::new(tmp.path().join(format!("root-{n}")), &[(REPO, &repo)]);
        let lease = t.lease();
        // A panic in the indexer would unwind into this test. The report may name an
        // error: failing to read such a commit is an answer.
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        drop(lease);
        let mut ctx = reader(&t);
        for at in [&commit, &base] {
            for verbosity in ["concise", "detailed"] {
                let _ = call(
                    &mut ctx,
                    "read",
                    json!({"repo": REPO, "commit": at, "verbosity": verbosity}),
                );
            }
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "log", "repo": [REPO], "until": at, "verbosity": "detailed"}),
            );
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs", "until": at}),
            );
        }
        for group in ["repo", "path", "author", "month", "kind"] {
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "activity", "repo": [REPO], "group_by": group}),
            );
        }
        for when in ["1970-01-01", "2023-11-14T22:13:20Z", "9999-12-31"] {
            for field in ["since", "until"] {
                let mut args = json!({"op": "log", "repo": [REPO]});
                args[field] = json!(when);
                let _ = call(&mut ctx, "history", args);
            }
            let _ = call(
                &mut ctx,
                "search",
                json!({"query": "price", "scope": ["code", "commits"], "as_of": when}),
            );
        }
        for query in ["Trailers", "Headers", "address", "\u{fffd}"] {
            let _ = call(
                &mut ctx,
                "search",
                json!({"query": query, "scope": ["commits"]}),
            );
        }
        for kind in ["human", "ai", "mixed", "unknown"] {
            let _ = call(
                &mut ctx,
                "history",
                json!({"op": "log", "repo": [REPO], "author": {"kind": kind}}),
            );
        }
        let _ = call(&mut ctx, "status", json!({"verbosity": "detailed"}));
        if report.ok() {
            // Whatever the indexer made of the commit, the file is still the file.
            indexed += 1;
            let read = call(
                &mut ctx,
                "read",
                json!({"repo": REPO, "path": "src/lib.rs"}),
            )
            .unwrap();
            assert!(read.to_string().contains("pub fn price"), "{read}");
        }
        if let Some(error) = &report.repos[0].error {
            // A commit that cannot be read is refused as git data, by name.
            assert!(error.contains("decode commit"), "case {n}: {error}");
        }
    }
    // On the audited commit thirteen of the eighteen are read. The five whose author
    // or committer line has no address or no time, or whose headers do not parse, are
    // refused with `git: decode commit ...`, and their repository is not indexed.
    assert!(indexed > 0, "none of the commits was indexed");
}

/// Runs system git in `dir`, apart from the user's configuration and from any
/// repository a calling hook may have named.
fn plain_git(dir: &Path, args: &[&str]) {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args([
            "-c",
            "user.name=Ada Fixture",
            "-c",
            "user.email=ada@example.test",
        ])
        .args([
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
        ])
        .args(["-c", "maintenance.auto=false", "-c", "gc.auto=0"])
        .args(args)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_SYSTEM", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_INDEX_FILE")
        .env_remove("GIT_DEFAULT_HASH")
        .stdin(Stdio::null())
        .output()
        .expect("run system git");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// The binary reads SHA-1 repositories. A remote whose object ids are SHA-256, 32
/// bytes each, is a repository's configuration, not a tool argument: syncing it and
/// asking about it must answer.
#[test]
fn a_sha256_repository_is_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let up = tmp.path().join("up");
    std::fs::create_dir_all(up.join("src")).unwrap();
    plain_git(
        &up,
        &[
            "init",
            "--quiet",
            "--initial-branch=main",
            "--object-format=sha256",
        ],
    );
    std::fs::write(up.join("src/lib.rs"), "pub fn price() -> u32 { 1 }\n").unwrap();
    plain_git(&up, &["add", "--all"]);
    plain_git(
        &up,
        &["commit", "--quiet", "--no-verify", "-m", "Add price"],
    );
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = \"file://{}\"\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        up.display()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config).in_vault("person/alex");
    let lease = t.lease();
    // A panic in the indexer would unwind into this test.
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    let mut ctx = reader(&t);
    for (tool, args) in [
        ("read", json!({"repo": REPO, "path": "src/lib.rs"})),
        ("read", json!({"repo": REPO, "commit": "HEAD"})),
        ("map", json!({"node": REPO})),
        ("history", json!({"op": "log", "repo": [REPO]})),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        ("search", json!({"query": "price"})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("status", json!({"verbosity": "detailed"})),
    ] {
        let _ = call(&mut ctx, tool, args);
    }
    // This build refuses the repository when it opens the mirror, and serves nothing
    // of it.
    let error = report.repos[0].error.clone().unwrap_or_default();
    assert!(error.contains("SHA-256"), "{report:#?}");
    let found = call(&mut ctx, "search", json!({"query": "price"}));
    assert!(
        !found.is_ok_and(|f| f.to_string().contains("src/lib.rs")),
        "{report:#?}"
    );
}

// ---------------------------------------------------------------------------
// src/store/mod.rs:376: the default head of a repository
// ---------------------------------------------------------------------------

/// A repository's view is opened only when its index holds a head. Three states of the
/// disk in which it holds none: never fetched, the tracked ref missing at the remote,
/// and the head rows deleted from the index file.
#[test]
fn a_repository_with_no_indexed_head_is_not_served() {
    let every_tool = |ctx: &mut Ctx, what: &str| {
        for (tool, args) in [
            ("read", json!({"repo": REPO, "path": "src/lib.rs"})),
            ("read", json!({"repo": REPO, "commit": "HEAD"})),
            ("map", json!({"node": REPO})),
            ("map", json!({})),
            (
                "symbol",
                json!({"op": "definitions", "name": "price", "repo": [REPO]}),
            ),
            (
                "symbol",
                json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs"}),
            ),
            ("history", json!({"op": "log", "repo": [REPO]})),
            (
                "history",
                json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
            ),
            (
                "history",
                json!({"op": "activity", "repo": [REPO], "group_by": "month"}),
            ),
            ("search", json!({"query": "price", "repo": [REPO]})),
            (
                "search",
                json!({"query": "price", "scope": ["commits", "diffs"]}),
            ),
            ("links", json!({"repo": REPO, "path": "src/lib.rs"})),
            ("status", json!({"repo": [REPO], "verbosity": "detailed"})),
        ] {
            if let Ok(answer) = call(ctx, tool, args.clone()) {
                assert!(
                    !answer.to_string().contains("pub fn price"),
                    "{what}: {tool} {args} served code: {answer}"
                );
            }
        }
    };

    // Never fetched.
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("Add price");
    let t = TestRoot::new(tmp.path().join("never"), &[(REPO, &repo)]);
    let mut ctx = reader(&t);
    every_tool(&mut ctx, "never fetched");
    let e = refused(
        &mut ctx,
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
    );
    assert_eq!(e.code(), "not_indexed", "{e}");

    // The one tracked ref is not at the remote.
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"refs/heads/absent\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("absent"), &config).in_vault("person/alex");
    let lease = t.lease();
    let _ = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    let mut ctx = reader(&t);
    every_tool(&mut ctx, "tracked ref absent");
    let e = refused(
        &mut ctx,
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
    );
    assert_eq!(e.code(), "not_indexed", "{e}");

    // Indexed, then the head rows deleted from the shard file.
    let t = TestRoot::new(tmp.path().join("emptied"), &[(REPO, &repo)]);
    sync(&t);
    let mut ctx = reader(&t);
    call(
        &mut ctx,
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
    )
    .unwrap();
    drop(ctx);
    let format = Shard::open_ro(&t.root, REPO)
        .unwrap()
        .object_format()
        .unwrap();
    let shard = Shard::open_rw(&t.root, REPO, format).unwrap();
    shard
        .conn
        .execute_batch("PRAGMA foreign_keys = OFF;")
        .unwrap();
    let deleted = shard.conn.execute("DELETE FROM head", ()).unwrap();
    assert_eq!(deleted, 1);
    drop(shard);
    let mut ctx = reader(&t);
    every_tool(&mut ctx, "head rows deleted");
    let e = refused(
        &mut ctx,
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
    );
    assert_eq!(e.code(), "not_indexed", "{e}");
}

// ---------------------------------------------------------------------------
// src/error.rs:196 to 203: the error body
// ---------------------------------------------------------------------------

/// The four errors whose body carries more than a code and a message, each raised by a
/// real call, and the body the binary prints for one of them.
#[test]
fn every_error_with_extra_fields_has_a_body() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write(
        "src/lib.rs",
        "pub struct A;\nimpl A {\n    pub fn new() -> A { A }\n}\npub struct B;\nimpl B {\n    pub fn new() -> B { B }\n}\n",
    );
    repo.commit("Two news");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    sync(&t);
    drop(testkit::wait_for_lease(&t.root));
    let mut ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap();
    let fact = json!([{"category": "fact", "text": "naïve", "provenance": "stated",
                       "unsourced": "the audit"}]);

    let e = refused(&mut ctx, "search", json!({}));
    assert_eq!(e.code(), "invalid_argument");
    assert_eq!(e.to_json()["error"]["field"], "query");

    let e = refused(
        &mut ctx,
        "read",
        json!({"repo": REPO, "path": "src/lib.rs", "symbol": "new"}),
    );
    assert_eq!(e.code(), "ambiguous");
    assert_eq!(
        e.to_json()["error"]["candidates"].as_array().unwrap().len(),
        2
    );

    call(
        &mut ctx,
        "note_append",
        json!({"note": "n.md", "title": "N", "observations": fact}),
    )
    .unwrap();
    let e = refused(
        &mut ctx,
        "note_append",
        json!({"note": "n.md", "expected_checksum": format!("sha256:{}", "0".repeat(64)),
               "observations": fact}),
    );
    assert_eq!(e.code(), "stale_checksum");
    let current = e.to_json()["error"]["checksum"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(
        current.starts_with("sha256:") && current.len() == 71,
        "{current}"
    );

    let e = refused(
        &mut ctx,
        "note_append",
        json!({"note": "n.md", "expected_checksum": current,
               "observations": [fact[0], {"category": "fact", "text": "two\nlines",
                                          "provenance": "stated", "unsourced": "the audit"}]}),
    );
    assert_eq!(e.code(), "invalid_line");
    let body = e.to_json();
    assert_eq!(body["error"]["index"], 1);
    assert!(body["error"]["reason"].is_string(), "{body}");
    drop(ctx);

    // The same body, printed by `exograph call`.
    let root = t.root.dir().to_str().unwrap();
    let out = exograph(&[
        "call",
        "--root",
        root,
        "--as",
        "agent:test-agent",
        "--for",
        "person:alex",
        "read",
        &json!({"repo": REPO, "path": "src/lib.rs", "symbol": "new"}).to_string(),
    ]);
    assert_no_panic("call read", &out);
    assert_eq!(out.status.code(), Some(1));
    let printed: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(printed["error"]["code"], "ambiguous");
    assert_eq!(printed["error"]["candidates"].as_array().unwrap().len(), 2);
}

// ---------------------------------------------------------------------------
// src/access/identity.rs:182 to 228, src/access/reach.rs:167: chains
// ---------------------------------------------------------------------------

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]

[agents.orphan]
owner = "person:gone"

[agents.adopted]
owner = "person:gone"
teams = ["platform"]
"#;

/// Chains that are not chains, and chains the config refuses, each as `--as` and
/// `--for` of the binary and as the same text given to the library.
#[test]
fn hostile_chains_on_the_command_line_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let root = t.root.dir().to_str().unwrap();
    let nine =
        "person:alice > agent:a1 > agent:a2 > agent:a3 > agent:a4 > agent:a5 > agent:a6 > agent:a7";
    let long = "agent:review-bot > ".repeat(5000);
    // (--as, --for)
    let refused: Vec<(&str, Option<&str>)> = vec![
        ("", None),
        (" ", None),
        (">", None),
        (":", None),
        ("person:", None),
        (":alice", None),
        ("team:platform", None),
        ("person:alice > agent:alice-assistant", None),
        ("person:ghost", None),
        ("agent:ghost", None),
        ("agent:orphan", None),
        ("pérson:alice", None),
        ("person:alicé", None),
        ("person:alice\u{0}", None),
        ("agent:alice-assistant", Some("")),
        ("agent:alice-assistant", Some(">")),
        ("agent:alice-assistant", Some("> person:alice")),
        ("agent:alice-assistant", Some("person:alice >")),
        (
            "agent:alice-assistant",
            Some("person:alice > > agent:review-bot"),
        ),
        ("agent:alice-assistant", Some("team:platform")),
        ("agent:alice-assistant", Some("person:bob")),
        ("agent:alice-assistant", Some("person:ghost")),
        (
            "agent:alice-assistant",
            Some("person:alice > agent:alice-assistant"),
        ),
        ("agent:alice-assistant", Some("person:alice > person:bob")),
        ("agent:alice-assistant", Some("agent:review-bot")),
        ("agent:ghost", Some("person:alice")),
        ("agent:orphan", Some("person:alice")),
        ("agent:review-bot", Some("person:bob")),
        ("agent:review-bot", Some("person:alice > agent:ghost")),
        ("agent:review-bot", Some("person:alice > agent:orphan")),
        ("person:alice", Some("person:alice")),
        ("person:alice", Some("agent:review-bot")),
        ("agent:review-bot", Some(nine)),
        ("agent:review-bot", Some(&long)),
    ];
    for (as_, for_) in &refused {
        let e = caller_from_flags(&t.root.config, as_, *for_).unwrap_err();
        assert!(
            matches!(e.code(), "refused" | "invalid_argument"),
            "--as {as_:?} --for {for_:?}: {e}"
        );
        // A NUL cannot be passed to a process, and the long chain is past what one
        // argument may hold on some systems: the library call above covers those.
        if as_.contains('\u{0}') || for_.is_some_and(|f| f.len() > 10_000) {
            continue;
        }
        let mut args = vec!["call", "--root", root, "--as", as_];
        if let Some(for_) = for_ {
            args.extend(["--for", for_]);
        }
        args.extend(["status", "{}"]);
        let out = exograph(&args);
        assert_no_panic(&format!("--as {as_:?} --for {for_:?}"), &out);
        assert!(!out.status.success(), "--as {as_:?} --for {for_:?}");
    }
    // Chains that may act: the last line of `reach` runs for each delegate.
    for (as_, for_) in [
        ("person:alice", None),
        ("agent:review-bot", None),
        ("agent:alice-assistant", Some("person:alice")),
        ("agent:review-bot", Some("person:alice")),
        ("agent:adopted", Some("person:alice")),
        (
            "agent:review-bot",
            Some("person:alice > agent:alice-assistant"),
        ),
        (
            "agent:alice-assistant",
            Some("person:alice > agent:review-bot > agent:adopted"),
        ),
    ] {
        let caller = caller_from_flags(&t.root.config, as_, for_)
            .unwrap_or_else(|e| panic!("--as {as_} --for {for_:?}: {e}"));
        assert_eq!(caller.chain.actor().to_string(), as_);
        assert_eq!(caller.chain.delegates().len(), caller.chain.len() - 1);
        let mut args = vec!["call", "--root", root, "--as", as_];
        if let Some(for_) = for_ {
            args.extend(["--for", for_]);
        }
        args.extend(["status", "{}"]);
        let out = exograph(&args);
        assert_no_panic(&format!("--as {as_} --for {for_:?}"), &out);
        assert!(out.status.success(), "--as {as_} --for {for_:?}");
    }
    assert!(Chain::parse("").is_err());
    assert!(Chain::new(Vec::new()).is_err());
}

// ---------------------------------------------------------------------------
// src/store/config.rs:195 and 269: lists in exograph.toml
// ---------------------------------------------------------------------------

#[test]
fn hostile_config_files_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path().join("root");
    std::fs::create_dir_all(dir.join("vaults/org")).unwrap();
    let head = "schema = 2\norganisation = \"acme\"\n";
    let repo = "[[repo]]\nurl = \"https://example.test/acme/payments.git\"\n";
    let many: String = (0..2000).map(|i| format!("\"t{i}\", ")).collect();
    let bad: Vec<String> = vec![
        String::new(),
        "schema = 2".to_string(),
        "schema = 1\n".to_string(),
        "schema = 9223372036854775807\n".to_string(),
        "schema = 99999999999999999999\n".to_string(),
        "schema = -2\norganisation = \"acme\"\n".to_string(),
        "schema = \"2\"\norganisation = \"acme\"\n".to_string(),
        "schema = 2\norganisation = \"\"\n".to_string(),
        "schema = 2\norganisation = \"a\\nb\"\n".to_string(),
        format!("{head}[people.alex]\nteams = [\"a\", \"a\"]\n"),
        format!("{head}[people.alex]\nteams = [\"a\", \"b\", \"a\"]\n"),
        format!("{head}[people.alex]\nteams = [\"\"]\n"),
        format!("{head}[people.alex]\nteams = [\"é\"]\n"),
        format!("{head}[people.alex]\nteams = [\"A\"]\n"),
        format!("{head}[people.alex]\nteams = [{many}\"t0\"]\n"),
        format!("{head}[people.alex]\nteams = \"a\"\n"),
        format!("{head}[people.alex]\nteams = [1]\n"),
        format!("{head}[people.\"é\"]\n"),
        format!("{head}[people.\"\"]\n"),
        format!(
            "{head}[people.alex]\n[agents.bot]\nowner = \"person:alex\"\nteams = [\"a\", \"a\"]\n"
        ),
        format!("{head}[people.alex]\n[agents.bot]\nowner = \"\"\n"),
        format!("{head}[people.alex]\n[agents.bot]\nowner = \">\"\n"),
        format!("{head}[people.alex]\n[agents.bot]\nowner = \"agent:bot\"\n"),
        format!(
            "{head}[people.alex]\n[agents.bot]\nowner = \"person:alex\"\nceiling = [\"org\", \"org\", \"nowhere\"]\n"
        ),
        format!("{head}{repo}refs = []\n"),
        format!("{head}{repo}refs = [\"\"]\n"),
        format!("{head}{repo}refs = [\" \"]\n"),
        format!("{head}{repo}refs = [\"HEAD\", \"HEAD\"]\n"),
        format!("{head}{repo}refs = [\"a\", \"b\", \"c\", \"a\"]\n"),
        format!("{head}{repo}refs = [\"é\", \"é\"]\n"),
        format!("{head}{repo}{repo}"),
        format!("{head}[[repo]]\nurl = \"\"\n"),
        format!("{head}[[repo]]\nurl = \"https://example.test/a.git\"\nid = \"\"\n"),
        format!("{head}[[repo]]\nurl = \"https://example.test/a.git\"\nid = \"../..\"\n"),
        "\u{feff}schema = 2\n".to_string(),
        "schema = 2\norganisation = \"acme\"\nprincipal = \"x\"\n".to_string(),
        "\u{0}".to_string(),
    ];
    for (i, text) in bad.iter().enumerate() {
        std::fs::write(dir.join("exograph.toml"), text).unwrap();
        let shown: String = text.chars().take(120).collect();
        match Root::open(&dir) {
            Ok(_) => panic!("config {i} was accepted: {shown:?}"),
            Err(e) => assert!(
                matches!(e.code(), "internal" | "invalid_argument" | "refused"),
                "config {i} {shown:?}: {e}"
            ),
        }
        if i % 4 == 0 {
            let out = exograph(&["call", "--root", dir.to_str().unwrap(), "status", "{}"]);
            assert_no_panic(&format!("config {i} {shown:?}"), &out);
            assert_eq!(out.status.code(), Some(1), "config {i} {shown:?}");
        }
    }
    // Lists without a repeat are taken.
    let good = format!(
        "{head}[people.alex]\nteams = [\"a\", \"b\"]\n[agents.bot]\nowner = \"person:alex\"\nteams = [\"b\", \"a\"]\n{repo}refs = [\"HEAD\", \"refs/heads/é\"]\n"
    );
    std::fs::write(dir.join("exograph.toml"), good).unwrap();
    let root = Root::open(&dir).unwrap();
    assert_eq!(root.config.repos[0].refs.len(), 2);
}

// ---------------------------------------------------------------------------
// src/access/credential.rs:113 and 180, src/main.rs:353 and 421
// ---------------------------------------------------------------------------

/// Credential files with every field hostile, placed in `credentials/`. Listing them,
/// loading them and presenting a token for them answers without a panic, and none of
/// them authenticates.
#[test]
fn hostile_credential_files_authenticate_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let root = t.root.dir().to_path_buf();
    let root_str = root.to_str().unwrap();

    // A real credential, issued by the binary: its printed JSON carries the token.
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root_str,
        "--as",
        "person:alice",
    ]);
    assert_no_panic("credential issue", &out);
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    let token = issued["token"].as_str().unwrap().to_string();
    let id = issued["id"].as_str().unwrap().to_string();
    assert_eq!(issued["ref"].as_str().unwrap().len(), 16);
    let now = exograph::util::now_unix();
    assert!(credential::authenticate(&root, &token, now).is_some());
    let real: Value = serde_json::from_str(
        &std::fs::read_to_string(root.join("credentials").join(format!("{id}.json"))).unwrap(),
    )
    .unwrap();

    let hash_of_e = "é".repeat(32);
    let fields: Vec<(&str, Value)> = hostile_whens()
        .into_iter()
        .flat_map(|when| {
            [
                ("created", json!(when.clone())),
                ("expires", json!(when.clone())),
                ("revoked", json!(when)),
            ]
        })
        .chain([
            ("token_sha256", json!(hash_of_e)),
            ("token_sha256", json!("")),
            ("token_sha256", json!("0")),
            ("token_sha256", json!("0".repeat(63))),
            ("token_sha256", json!("0".repeat(66))),
            ("token_sha256", json!("A".repeat(64))),
            ("chain", json!("")),
            ("chain", json!(">")),
            ("chain", json!("team:platform")),
            ("chain", json!("person:alice > person:bob")),
            (
                "chain",
                json!("person:alice > agent:review-bot > agent:review-bot"),
            ),
            ("chain", json!("pérson:alice")),
            ("chain", json!(["person:alice"])),
            ("parent", json!("é".repeat(6))),
            ("parent", json!("zzzzzzzzzzzz")),
            ("parent", json!(id.clone())),
            ("id", json!("é".repeat(6))),
            ("id", json!("")),
            ("v", json!(2)),
            ("v", json!(-1)),
            ("v", json!("1")),
        ])
        .collect();
    let dir = root.join("credentials");
    let secret = "0".repeat(64);
    let mut ids = Vec::new();
    for (n, (field, value)) in fields.iter().enumerate() {
        let hostile_id = format!("{n:012x}");
        let mut stored = real.clone();
        if *field != "id" {
            stored["id"] = json!(hostile_id);
        }
        stored[*field] = value.clone();
        std::fs::write(dir.join(format!("{hostile_id}.json")), stored.to_string()).unwrap();
        ids.push(hostile_id);
    }
    // A file that names itself as its own parent, one that is not JSON, and names
    // that are not ids.
    let own = format!("{:012x}", fields.len());
    let mut stored = real.clone();
    stored["id"] = json!(own);
    stored["parent"] = json!(own);
    std::fs::write(dir.join(format!("{own}.json")), stored.to_string()).unwrap();
    ids.push(own);
    std::fs::write(dir.join("ffffffffffff.json"), b"\xff\xfe{").unwrap();
    std::fs::write(dir.join("é.json"), "{}").unwrap();
    std::fs::write(dir.join(".json"), "").unwrap();
    std::fs::create_dir_all(dir.join("aaaaaaaaaaaa.json")).unwrap();

    for hostile_id in &ids {
        let _ = credential::load(&root, hostile_id);
        // A token's hash covers its id, so the real secret under another id is one
        // more wrong token: no hostile file is taken for the real credential.
        let real_secret = token.rsplit('_').next().unwrap();
        for secret in [secret.as_str(), real_secret] {
            let presented = format!("exg_{hostile_id}_{secret}");
            assert!(
                credential::authenticate(&root, &presented, now).is_none(),
                "{hostile_id} authenticated"
            );
        }
    }
    for presented in [
        String::new(),
        "exg_".to_string(),
        "exg__".to_string(),
        format!("exg_{}_{}", "é".repeat(6), "é".repeat(32)),
        format!("exg_{id}_{}", "é".repeat(32)),
        format!("exg_{id}_{secret}"),
        format!("exg_{id}_{secret}_{secret}"),
        "é".repeat(100_000),
        token.to_uppercase(),
        format!("{token}\n"),
    ] {
        assert!(credential::authenticate(&root, &presented, now).is_none());
    }

    let out = exograph(&["credential", "list", "--root", root_str]);
    assert_no_panic("credential list", &out);
    assert!(out.status.success());
    let listed: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert!(
        listed
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["id"] == json!(id)),
        "the real credential is still listed"
    );
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(stderr.contains("skipped"), "{stderr}");
    let out = exograph(&["credential", "revoke", "--root", root_str, &ids[0]]);
    assert_no_panic("credential revoke", &out);
    let out = exograph(&["credential", "revoke", "--root", root_str, "éééééé"]);
    assert_no_panic("credential revoke", &out);
    assert!(!out.status.success());
    assert!(credential::authenticate(&root, &token, now).is_some());
}

/// `exograph sync` when the catalog cannot be written: the report says so, as JSON.
#[test]
fn a_sync_that_cannot_write_the_catalog_reports_it() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let catalog = t.root.catalog_path();
    exograph::store::db::remove_index_files(&catalog).unwrap();
    std::fs::create_dir_all(&catalog).unwrap();
    std::fs::write(catalog.join("in-the-way"), "x").unwrap();
    let out = exograph(&[
        "sync",
        "--root",
        t.root.dir().to_str().unwrap(),
        "--no-fetch",
    ]);
    assert_no_panic("sync", &out);
    let report: Value = serde_json::from_slice(&out.stdout)
        .unwrap_or_else(|e| panic!("{e}: {}", String::from_utf8_lossy(&out.stdout)));
    assert_eq!(report["ok"], false, "{report}");
    assert!(report["catalog_error"].is_string(), "{report}");
    assert_eq!(out.status.code(), Some(1));
}

// ---------------------------------------------------------------------------
// The hosted server beside files that change under it
// ---------------------------------------------------------------------------

/// One `exograph serve --http` process on a port the system picks.
struct HttpServer {
    child: Child,
    addr: String,
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, rx) = channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let deadline = Instant::now() + ANSWER;
        let addr = loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        // Keep draining standard error so the server never blocks on it.
        std::thread::spawn(move || for _ in rx {});
        HttpServer { child, addr }
    }

    /// The status of an `initialize` request with `token`.
    fn status(&self, token: &str) -> u16 {
        let body = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "audit", "version": "0"}}})
        .to_string();
        let mut stream = TcpStream::connect(&self.addr).expect("the server still listens");
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        // A token is sent as bytes: a header may carry any but CR and LF.
        let mut request = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: {}\r\nAuthorization: Bearer ",
            self.addr,
            body.len()
        )
        .into_bytes();
        request.extend_from_slice(token.as_bytes());
        request.extend_from_slice(b"\r\n\r\n");
        request.extend_from_slice(body.as_bytes());
        stream.write_all(&request).unwrap();
        let mut head = [0u8; 12];
        stream.read_exact(&mut head).expect("the server answers");
        std::str::from_utf8(&head[9..12]).unwrap().parse().unwrap()
    }

    fn is_running(&mut self) -> bool {
        self.child.try_wait().unwrap().is_none()
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// A running hosted server reads `exograph.toml` and the credential file on every
/// request. Both are changed under it: the config to hostile ones and to one that no
/// longer lists the chain's agent, the credential files to hostile ones. Every request
/// is answered, none is served that should not be, and the server goes on serving.
#[test]
#[ignore = "audit P0 evidence, slow: a hosted server beside hostile config and credential files"]
fn a_hosted_server_survives_hostile_config_and_credential_files() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), ORG);
    let root = t.root.dir().to_path_buf();
    let root_str = root.to_str().unwrap();
    let issue = |args: &[&str]| -> Value {
        let mut all = vec!["credential", "issue", "--root", root_str];
        all.extend(args);
        let out = exograph(&all);
        assert_no_panic("credential issue", &out);
        serde_json::from_slice(&out.stdout).unwrap()
    };
    let alice = issue(&["--as", "person:alice"]);
    let chained = issue(&[
        "--as",
        "agent:review-bot",
        "--for",
        "person:alice",
        "--for",
        "agent:alice-assistant",
    ]);
    let alice_token = alice["token"].as_str().unwrap();
    let chained_token = chained["token"].as_str().unwrap();
    let chained_id = chained["id"].as_str().unwrap();

    let mut server = HttpServer::start(&root);
    assert_eq!(server.status(alice_token), 200);
    assert_eq!(server.status(chained_token), 200);

    // The config stops listing an agent of the chain, then lists it as suspended, then
    // as one that may not act: `reach` refuses each, and the request is a 401.
    let config = root.join("exograph.toml");
    for changed in [
        ORG.replace("[agents.alice-assistant]\nowner = \"person:alice\"\n", ""),
        ORG.replace(
            "[agents.review-bot]\nowner = \"team:platform\"\nteams = [\"platform\"]\n",
            "",
        ),
        ORG.replace("owner = \"person:alice\"", "owner = \"person:gone\""),
        ORG.replace("owner = \"person:alice\"", "owner = \"person:bob\""),
        ORG.replace(
            "[people.alice]\nteams = [\"platform\"]\n",
            "[people.alice]\n",
        ),
    ] {
        std::fs::write(&config, &changed).unwrap();
        assert_eq!(server.status(chained_token), 401, "{changed}");
    }
    // Configs that do not parse: the server says it cannot read its config.
    for broken in [
        String::new(),
        "schema = 1\n".to_string(),
        ORG.replace(
            "teams = [\"platform\"]",
            "teams = [\"platform\", \"platform\"]",
        ),
        format!(
            "{ORG}\n[[repo]]\nurl = \"https://example.test/a/b.git\"\nrefs = [\"HEAD\", \"HEAD\"]\n"
        ),
        format!("{ORG}\n[[repo]]\nurl = \"https://example.test/a/b.git\"\nrefs = []\n"),
        "\u{0}".to_string(),
    ] {
        std::fs::write(&config, &broken).unwrap();
        assert_eq!(server.status(alice_token), 503, "{broken:?}");
    }
    std::fs::write(&config, ORG).unwrap();
    assert_eq!(server.status(chained_token), 200);

    // The chained credential's file, with each field hostile in turn.
    let file = root.join("credentials").join(format!("{chained_id}.json"));
    let real = std::fs::read_to_string(&file).unwrap();
    let stored: Value = serde_json::from_str(&real).unwrap();
    let hostile: Vec<(&str, Value)> = vec![
        ("created", json!("éééééT00:00:00Z")),
        ("created", json!("2026-01-0éT00:00:00Z")),
        ("expires", json!("2026é-011T00:00:00Z")),
        ("expires", json!("2026-01-01T00:00:00.")),
        ("revoked", json!("202é-01-1T00:00:00Z")),
        ("chain", json!("")),
        ("chain", json!(">")),
        ("chain", json!("team:platform")),
        ("chain", json!("person:alice > agent:ghost")),
        ("chain", json!("person:alice > agent:orphan")),
        ("chain", json!("person:bob > agent:alice-assistant")),
        ("token_sha256", json!("é".repeat(32))),
        ("token_sha256", json!("")),
        ("parent", json!(chained_id)),
        ("parent", json!("é".repeat(6))),
        ("id", json!("é".repeat(6))),
        ("v", json!(2)),
    ];
    for (field, value) in &hostile {
        let mut changed = stored.clone();
        changed[*field] = value.clone();
        std::fs::write(&file, changed.to_string()).unwrap();
        let status = server.status(chained_token);
        assert!(matches!(status, 401 | 429), "{field} = {value}: {status}");
        assert!(server.is_running(), "{field} = {value}");
    }
    std::fs::write(&file, b"\xff\xfe").unwrap();
    assert!(matches!(server.status(chained_token), 401 | 429));
    // Tokens that are not tokens.
    for token in ["", "exg_", "é", "exg_éééééé_é", &"é".repeat(5000)] {
        let status = server.status(token);
        assert!(
            matches!(status, 400 | 401 | 429 | 431),
            "{token:.20}: {status}"
        );
    }

    // The files put back: the same server serves both again.
    std::fs::write(&file, &real).unwrap();
    assert_eq!(server.status(alice_token), 200);
    assert_eq!(server.status(chained_token), 200);
    assert!(server.is_running());
}
