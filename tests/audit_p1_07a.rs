//! Audit P1, check 1.7 run A (limits on tool arguments, tag 07a), on commit b0ae803.
//!
//! The check: for every tool, are unknown fields refused, and are oversized strings and
//! lists, huge integers, regular expressions from agents, path globs, cursors, `limit`
//! and `verbosity` values bounded on the server side; and does every answer stay under
//! the 256 KiB cap of contract 3.2. Each case goes through a surface a client reaches:
//! `exograph::mcp::call_tool` (the one entry point every transport uses), the
//! `exograph call` command line, a stdio session (`exograph serve`) and the HTTP
//! endpoint (`exograph serve --http`). Deep JSON nesting is not repeated here: audit P0
//! covered it (tests/audit_p0_07r.rs, `deep_json_arguments_and_regex_groups_do_not_crash_the_process`
//! and `a_deep_json_rpc_frame_does_not_crash_the_stdio_server`), and so did the bounds
//! of a `search` regex (tests/audit_p0_09a.rs).
//!
//! A test marked `#[ignore = "audit P1 finding P1-07a-<n>: ..."]` asserts the correct
//! behaviour and FAILS on this commit: it is the reproducer of that finding. A test
//! marked `#[ignore = "audit P1 evidence, slow: ..."]` is passing evidence that takes
//! more than a couple of seconds. Every other test is passing evidence: a hostile or
//! oversized argument the server handles correctly.
//!
//! Run the ordinary tests:   cargo test --locked --test audit_p1_07a
//! Run the ignored ones:     cargo test --locked --test audit_p1_07a -- --ignored

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Output, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::Error;
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, PRINCIPAL, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";

/// The answer cap of contract 3.2: at most 256 KiB of compact JSON.
const ANSWER_CAP: usize = 256 * 1024;

/// How long a server process may take to answer one request on a loaded machine.
const ANSWER: Duration = Duration::from_secs(120);

/// The longest command-line argument Linux takes is 128 KiB; arguments stay below it.
const ARG_MAX: usize = 128 * 1024;

/// A source note under `sources/`, and a derived note with one observation line.
const SOURCE_NOTE: &str = "---\ntitle: Src\n---\n# Src\n\nsource text\n";
const PLAIN_NOTE: &str = "# N1\n\n## Observations\n\n- [fact] widget pricing (unsourced - owner fiat, chat) (2026-01-01)\n";

// ---------------------------------------------------------------------------
// Fixture
// ---------------------------------------------------------------------------

/// A root that mirrors one repository of `files` small Rust files (each calls
/// `widget`), with a source note and one derived note in `person/alex`, indexed.
fn fixture(tmp: &Path, files: usize) -> TestRoot {
    let mut repo = TestRepo::init(tmp.join("upstream/payments"));
    for i in 0..files {
        repo.write(
            &format!("src/m{}/f{i}.rs", i % 10),
            format!(
                "pub fn price{i}(x: u32) -> u32 {{\n    widget(x) + {i}\n}}\n\nfn helper() {{}}\n"
            ),
        );
    }
    repo.commit("Add the price functions; each calls widget");
    let t = TestRoot::new(tmp.join("root"), &[(REPO, &repo)]);
    t.write_note("sources/src.md", SOURCE_NOTE);
    t.write_note("n1.md", PLAIN_NOTE);
    sync(&t);
    t
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session of the person of the root, as `exograph call --as person:alex` opens it.
fn session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap()
}

/// A call through the tool surface. It may fail; it may not panic.
fn call(ctx: &mut Ctx, tool: &str, args: &Value) -> Result<Value, Error> {
    let outcome = call_tool(ctx, tool, args);
    if let Err(e) = &outcome {
        assert!(!e.to_string().contains("panicked"), "{tool}: {e}");
    }
    outcome
}

/// The error a call must fail with: its code and its field.
fn refused(ctx: &mut Ctx, tool: &str, args: &Value) -> (String, String) {
    match call(ctx, tool, args) {
        Ok(answer) => panic!(
            "{tool} {} was answered: {}",
            clip(&args.to_string()),
            clip(&answer.to_string())
        ),
        Err(e) => {
            let body = e.to_json();
            (
                e.code().to_string(),
                body["error"]["field"].as_str().unwrap_or("").to_string(),
            )
        }
    }
}

fn clip(text: &str) -> String {
    if text.len() <= 300 {
        return text.to_string();
    }
    let mut end = 300;
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    format!("{}... ({} bytes)", &text[..end], text.len())
}

fn compact_len(value: &Value) -> usize {
    serde_json::to_vec(value).unwrap().len()
}

/// `exograph call --root <root> --as person:alex <tool> <args>`.
fn cli(root: &Path, tool: &str, args: &Value) -> Output {
    let text = args.to_string();
    assert!(
        text.len() < ARG_MAX,
        "a {} byte argument would not pass on Linux",
        text.len()
    );
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("call")
        .arg("--root")
        .arg(root)
        .args(["--as", "person:alex", tool])
        .arg(text)
        .output()
        .expect("run exograph call")
}

/// What `exograph call` printed on standard output, as JSON.
fn cli_json(root: &Path, tool: &str, args: &Value) -> Value {
    let out = cli(root, tool, args);
    assert!(
        out.status.code().is_some(),
        "{tool}: ended by a signal: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap_or_else(|e| {
        panic!(
            "{tool}: stdout is not JSON ({e}): {}",
            clip(&String::from_utf8_lossy(&out.stdout))
        )
    })
}

/// An observation with an owner-fiat marker, so that it needs no source note.
fn fiat(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "chat"})
}

// ---------------------------------------------------------------------------
// Unknown fields
// ---------------------------------------------------------------------------

/// One valid call per tool, with an unknown key added where each tool takes an
/// object: the arguments, `author`, an observation, a source and a relation.
fn calls_with_an_unknown_key() -> Vec<(&'static str, Value, &'static str)> {
    vec![
        ("search", json!({"query": "widget", "bogus": 1}), "bogus"),
        (
            "search",
            json!({"query": "widget", "author": {"id": "0123abcd", "bogus": 1}}),
            "author.bogus",
        ),
        ("read", json!({"note": "n1.md", "bogus": 1}), "bogus"),
        (
            "symbol",
            json!({"op": "definitions", "name": "price1", "bogus": 1}),
            "bogus",
        ),
        ("map", json!({"bogus": 1}), "bogus"),
        ("history", json!({"op": "log", "bogus": 1}), "bogus"),
        (
            "history",
            json!({"op": "log", "author": {"person": "x", "bogus": 1}}),
            "author.bogus",
        ),
        ("links", json!({"note": "n1.md", "bogus": 1}), "bogus"),
        ("status", json!({"bogus": 1}), "bogus"),
        (
            "note_append",
            json!({"note": "u.md", "title": "U", "bogus": 1, "observations": [fiat("x")]}),
            "bogus",
        ),
        (
            "note_append",
            json!({"note": "u.md", "title": "U", "observations": [
                {"category": "fact", "text": "x", "provenance": "stated", "unsourced": "chat", "bogus": 1}
            ]}),
            "observations[0].bogus",
        ),
        (
            "note_append",
            json!({"note": "u.md", "title": "U", "observations": [
                {"category": "fact", "text": "x", "provenance": "stated", "sources": [{"title": "src", "bogus": 1}]}
            ]}),
            "observations[0].sources[0].bogus",
        ),
        (
            "note_append",
            json!({"note": "u.md", "title": "U", "relations": [{"type": "rel", "target": "N1", "bogus": 1}]}),
            "relations[0].bogus",
        ),
    ]
}

/// Contract 3.1: the server refuses an unknown argument and names it. Every tool,
/// every object level, through `call_tool`; nothing is written.
#[test]
fn unknown_fields_are_refused_by_every_tool_at_every_level() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let mut tools = std::collections::BTreeSet::new();
    for (tool, args, field) in calls_with_an_unknown_key() {
        let (code, got) = refused(&mut ctx, tool, &args);
        assert_eq!(
            (code.as_str(), got.as_str()),
            ("invalid_argument", field),
            "{tool} {args}"
        );
        tools.insert(tool);
    }
    assert_eq!(tools.len(), 8, "every tool is covered");
    assert!(
        !t.vault().vault_dir().join("u.md").exists(),
        "a refused write wrote"
    );
}

/// The same refusals through the command line, and the key may not ride on a valid
/// call: the call with the key removed is answered.
#[test]
fn unknown_fields_are_refused_over_the_command_line() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    for (tool, args, field) in calls_with_an_unknown_key() {
        let answer = cli_json(t.root.dir(), tool, &args);
        assert_eq!(
            answer["error"]["code"], "invalid_argument",
            "{tool} {args}: {answer}"
        );
        assert_eq!(answer["error"]["field"], field, "{tool} {args}: {answer}");
    }
    let plain = cli_json(t.root.dir(), "search", &json!({"query": "widget"}));
    assert!(plain.get("error").is_none(), "{plain}");
}

// ---------------------------------------------------------------------------
// Integers, enums and types
// ---------------------------------------------------------------------------

/// Every integer parameter of the contract has both bounds, and the validator holds
/// them for numbers a double cannot hold exactly, numbers past `u64`, fractions,
/// strings and negative values. `lines` is held to 32 bits by the rules.
#[test]
fn integers_out_of_range_and_wrong_types_are_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let cases: Vec<(&str, Value, &str)> = vec![
        ("search", json!({"query": "w", "limit": 1e300}), "limit"),
        ("search", json!({"query": "w", "limit": u64::MAX}), "limit"),
        (
            "search",
            json!({"query": "w", "limit": 9_007_199_254_740_993u64}),
            "limit",
        ),
        ("search", json!({"query": "w", "limit": -1}), "limit"),
        ("search", json!({"query": "w", "limit": 0}), "limit"),
        ("search", json!({"query": "w", "limit": 201}), "limit"),
        ("search", json!({"query": "w", "limit": 20.5}), "limit"),
        ("search", json!({"query": "w", "limit": "20"}), "limit"),
        (
            "search",
            json!({"query": "w", "verbosity": "loud"}),
            "verbosity",
        ),
        (
            "search",
            json!({"query": "w", "verbosity": null}),
            "verbosity",
        ),
        (
            "search",
            json!({"query": "w", "case_sensitive": "yes"}),
            "case_sensitive",
        ),
        (
            "search",
            json!({"query": "w", "scope": ["code", "code"]}),
            "scope",
        ),
        (
            "symbol",
            json!({"op": "callers", "name": "price1", "depth": 6}),
            "depth",
        ),
        ("links", json!({"note": "n1.md", "depth": 0}), "depth"),
        (
            "read",
            json!({"note": "n1.md", "max_lines": 2001}),
            "max_lines",
        ),
        (
            "read",
            json!({"note": "n1.md", "max_lines": 0}),
            "max_lines",
        ),
        ("map", json!({"budget_tokens": 199}), "budget_tokens"),
        ("map", json!({"budget_tokens": 20001}), "budget_tokens"),
        (
            "read",
            json!({"note": "n1.md", "lines": [0, 1]}),
            "lines[0]",
        ),
        (
            "read",
            json!({"note": "n1.md", "lines": [1, 4_294_967_296u64]}),
            "lines",
        ),
        ("read", json!({"note": "n1.md", "lines": [5, 1]}), "lines"),
        (
            "read",
            json!({"note": "n1.md", "lines": [1, 2, 3]}),
            "lines",
        ),
        ("history", json!({"op": "log", "limit": 1e20}), "limit"),
    ];
    for (tool, args, field) in cases {
        let (code, got) = refused(&mut ctx, tool, &args);
        assert_eq!(
            (code.as_str(), got.as_str()),
            ("invalid_argument", field),
            "{tool} {args}"
        );
    }
    // The largest values in range are answered, and a whole float counts as an integer.
    for (tool, args) in [
        ("search", json!({"query": "widget", "limit": 200.0})),
        (
            "read",
            json!({"note": "n1.md", "lines": [1, 4_294_967_295u64]}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/m1/f1.rs", "lines": [1, 4_294_967_295u64]}),
        ),
    ] {
        call(&mut ctx, tool, &args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"));
    }
}

// ---------------------------------------------------------------------------
// Long lists and long strings
// ---------------------------------------------------------------------------

/// Lists the contract leaves unbounded (`repo`, `vault`, `lang`, `kind`) with 20,000
/// distinct items each: answered or refused, never an internal error. (Measured with
/// 150,000 items, 1.4 to 2.6 MB of arguments, over stdio with the release build: each
/// call took 0.1 to 0.4 s; see docs/audits/2026-12-p1-evidence/07a-commands.tsv.)
#[test]
#[ignore = "audit P1 evidence, slow: eight calls with 20,000-item lists in a debug build"]
fn long_lists_are_answered_without_an_internal_error() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let n = 20_000;
    let many = |f: &dyn Fn(usize) -> String| (0..n).map(f).collect::<Vec<String>>();
    let cases = vec![
        (
            "search",
            json!({"query": "widget", "scope": ["code"], "lang": many(&|i| format!("l{i}"))}),
        ),
        (
            "search",
            json!({"query": "widget", "scope": ["code"], "kind": many(&|i| format!("k{i}"))}),
        ),
        (
            "search",
            json!({"query": "widget", "scope": ["notes"], "kind": many(&|i| format!("k{i}"))}),
        ),
        (
            "search",
            json!({"query": "widget", "repo": many(&|i| format!("*/*/p{i}*"))}),
        ),
        (
            "search",
            json!({"query": "widget", "scope": ["notes"], "vault": many(&|i| format!("person/a{i}*"))}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "price1", "repo": many(&|i| format!("*/*/p{i}*"))}),
        ),
        (
            "history",
            json!({"op": "log", "repo": many(&|i| format!("*/*/p{i}*"))}),
        ),
        ("status", json!({"repo": many(&|i| format!("*/*/p{i}*"))})),
    ];
    for (tool, args) in cases {
        if let Err(e) = call(&mut ctx, tool, &args) {
            assert_ne!(e.code(), "internal", "{tool}: {e}");
        }
    }
}

/// A 100,000-character value in each string parameter that has no `maxLength`: each
/// call is answered or refused, never with an internal error. (`query` is capped at
/// 4,096 bytes by `src/text/mod.rs:221`; the `note_append` fields at 500 characters
/// by `src/vault/append.rs`.)
#[test]
#[ignore = "audit P1 evidence, slow: 29 calls with 100,000-character values in a debug build"]
fn long_strings_are_answered_without_an_internal_error() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let a = "a".repeat(100_000);
    let cases = vec![
        ("search", json!({"query": "widget", "ref": a})),
        ("search", json!({"query": "widget", "since": a})),
        ("search", json!({"query": "widget", "as_of": a})),
        ("search", json!({"query": "widget", "repo": [a]})),
        ("search", json!({"query": "widget", "vault": [a]})),
        (
            "search",
            json!({"query": "widget", "author": {"principal": a}}),
        ),
        (
            "search",
            json!({"query": "widget", "author": {"model": format!("{a}*")}}),
        ),
        (
            "search",
            json!({"query": "widget", "scope": ["commits"], "author": {"person": a}}),
        ),
        ("search", json!({"query": "widget", "cursor": a})),
        ("search", json!({"query": a})),
        ("read", json!({"anchor": format!("code://{a}")})),
        ("read", json!({"repo": REPO, "path": a})),
        (
            "read",
            json!({"repo": REPO, "path": "src/m1/f1.rs", "symbol": a}),
        ),
        ("read", json!({"repo": REPO, "commit": a})),
        ("read", json!({"note": a})),
        (
            "read",
            json!({"note": format!("{a}.md"), "vault": "person/alex"}),
        ),
        ("symbol", json!({"op": "definitions", "name": a})),
        ("symbol", json!({"op": "callers", "name": a, "depth": 5})),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": a}),
        ),
        ("map", json!({"node": a})),
        ("map", json!({"ref": a})),
        ("history", json!({"op": "log", "until": a})),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "path": "src", "symbol": a}),
        ),
        ("history", json!({"op": "pickaxe", "query": a})),
        ("history", json!({"op": "blame", "repo": [REPO], "path": a})),
        ("links", json!({"repo": REPO, "path": a})),
        ("links", json!({"repo": REPO, "symbol": a})),
        ("links", json!({"note": a})),
        ("status", json!({"repo": [a]})),
    ];
    for (tool, args) in cases {
        if let Err(e) = call(&mut ctx, tool, &args) {
            assert_ne!(e.code(), "internal", "{tool}: {e}");
        }
    }
}

/// The caps `note_append` sets in code where the schema sets none: 500 characters for
/// a title, a type, an unsourced marker, a source title and a relation target; 2,000
/// for a text; 1,024 bytes for a note path; 50 observations and 50 relations. Each is
/// refused (`invalid_argument`; `invalid_line` for a line; `refused` for the path), and
/// nothing is written.
#[test]
fn note_append_holds_its_caps() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let long = "a".repeat(501);
    let obs = |o: Value| json!({"note": "c.md", "title": "C", "observations": [o]});
    let cases = vec![
        json!({"note": "c.md", "title": long, "observations": [fiat("x")]}),
        json!({"note": "c.md", "title": "C", "type": long, "observations": [fiat("x")]}),
        obs(json!({"category": "fact", "text": "x", "provenance": "stated", "unsourced": long})),
        obs(
            json!({"category": "fact", "text": "x", "provenance": "stated", "sources": [{"title": long}]}),
        ),
        obs(
            json!({"category": "fact", "text": "a".repeat(2001), "provenance": "stated", "unsourced": "chat"}),
        ),
        json!({"note": "c.md", "title": "C", "relations": [{"type": "rel", "target": long}]}),
        json!({"note": format!("{}.md", "d/".repeat(512)), "title": "C", "observations": [fiat("x")]}),
        json!({"note": "c.md", "title": "C", "observations": vec![fiat("x"); 51]}),
        json!({"note": "c.md", "title": "C", "relations": vec![json!({"type": "rel", "target": "N1"}); 51]}),
    ];
    for args in cases {
        let (code, _) = refused(&mut ctx, "note_append", &args);
        // `invalid_line` is the code for a line that breaks the grammar, and `refused`
        // the one for a note path the server will not write (contract 3.3,
        // `src/vault/append.rs:258`).
        assert!(
            ["invalid_argument", "invalid_line", "refused"].contains(&code.as_str()),
            "{code}: {}",
            clip(&args.to_string())
        );
    }
    assert!(!t.vault().vault_dir().join("c.md").exists());
}

// ---------------------------------------------------------------------------
// Regular expressions and cursors
// ---------------------------------------------------------------------------

/// `history` `pickaxe` in `regex` mode goes through the same `Pattern::regexes` as
/// `search` (audit P0 09a tested `search`): the regex crate, linear in the text, with
/// its default 10 MiB program limit and nest limit of 250, and a 4,096-byte cap on
/// the query. Patterns that backtrack exponentially in other engines are answered at
/// once; a pattern too long, too deep or too large to compile is refused on `query`.
#[test]
#[ignore = "audit P1 evidence, slow: compiles regexes up to the regex crate's size limit in a debug build"]
fn pickaxe_regexes_are_bounded() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let pickaxe = |q: &str| json!({"op": "pickaxe", "mode": "regex", "query": q});
    for q in ["(a*)*$", "(x+x+)+y", "^(a|a)*$", "(.*a){12}"] {
        let started = Instant::now();
        call(&mut ctx, "history", &pickaxe(q)).unwrap_or_else(|e| panic!("{q}: {e}"));
        assert!(
            started.elapsed() < Duration::from_secs(30),
            "{q}: {:?}",
            started.elapsed()
        );
    }
    let deep = format!("{}a{}", "(".repeat(300), ")".repeat(300));
    for q in [
        "a".repeat(4097),
        deep,
        r"(\w{100}){100}".to_string(),
        r"\p{L}{1000}{1000}".to_string(),
    ] {
        let (code, field) = refused(&mut ctx, "history", &pickaxe(&q));
        assert_eq!(
            (code.as_str(), field.as_str()),
            ("invalid_argument", "query"),
            "{}",
            clip(&q)
        );
    }
}

fn b64_alphabet() -> &'static [u8] {
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
}

fn b64_encode(bytes: &[u8]) -> String {
    let mut out = String::new();
    let (mut bits, mut held) = (0u32, 0u32);
    for byte in bytes {
        bits = (bits << 8) | u32::from(*byte);
        held += 8;
        while held >= 6 {
            held -= 6;
            out.push(char::from(b64_alphabet()[((bits >> held) & 0x3f) as usize]));
        }
    }
    if held > 0 {
        out.push(char::from(
            b64_alphabet()[((bits << (6 - held)) & 0x3f) as usize],
        ));
    }
    out
}

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut bits, mut held) = (0u32, 0u32);
    for c in text.bytes() {
        let value = b64_alphabet().iter().position(|a| *a == c).unwrap() as u32;
        bits = (bits << 6) | value;
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push(((bits >> held) & 0xff) as u8);
        }
    }
    out
}

/// Cursors are not signed, so a client can set the offset. A forged offset of
/// `u64::MAX` on `search`, `symbol` and `links`, and cursors of 100,000 characters or
/// of broken JSON, are answered (an empty page) or refused on `cursor`.
/// (The `history` cursor overflow is audit P0 finding X-1 / P0-07r-1 and is not
/// repeated.)
#[test]
#[ignore = "audit P1 evidence, slow: indexes 60 files and decodes 100,000-character cursors in a debug build"]
fn forged_and_oversized_cursors_are_answered_or_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 60);
    let mut ctx = session(&t);
    for (tool, args) in [
        (
            "search",
            json!({"query": "widget", "scope": ["code"], "limit": 1}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "helper", "limit": 1}),
        ),
    ] {
        let first = call(&mut ctx, tool, &args).unwrap();
        let cursor = first["cursor"]
            .as_str()
            .unwrap_or_else(|| panic!("{tool}: {first}"));
        let mut wire: Value = serde_json::from_slice(&b64_decode(cursor)).unwrap();
        wire["o"] = json!(u64::MAX);
        let mut forged = args.clone();
        forged["cursor"] = json!(b64_encode(wire.to_string().as_bytes()));
        match call(&mut ctx, tool, &forged) {
            Ok(page) => assert_eq!(page["more"], false, "{tool}: {page}"),
            Err(e) => assert_eq!(e.code(), "invalid_argument", "{tool}: {e}"),
        }
        for bad in [
            "x".repeat(100_000),
            b64_encode(b"{\"v\":1,"),
            b64_encode(&vec![b'['; 100_000]),
        ] {
            let mut args = args.clone();
            args["cursor"] = json!(bad);
            let (code, field) = refused(&mut ctx, tool, &args);
            assert_eq!(
                (code.as_str(), field.as_str()),
                ("invalid_argument", "cursor"),
                "{tool}"
            );
        }
    }
}

// ---------------------------------------------------------------------------
// The answer cap
// ---------------------------------------------------------------------------

/// Control for P1-07a-3: content strings are cut. A code file of 2,000 lines of 1,000
/// characters read whole (about 2 MB of text), and a note of 2,000 long observation
/// lines read at `detailed`, come back under 256 KiB and say `cut`.
#[test]
#[ignore = "audit P1 evidence, slow: indexes a 2 MB file and a 1.9 MB note in a debug build"]
fn long_reads_are_cut_to_the_answer_cap() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    let line = format!("// {}\n", "x".repeat(997));
    repo.write("big.rs", line.repeat(2000));
    repo.commit("A big file");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let mut note = String::from("# Long\n\n## Observations\n\n");
    for i in 0..2000 {
        note.push_str(&format!(
            "- [fact] {i} {} (unsourced - owner fiat, chat) (2026-01-01)\n",
            "y".repeat(900)
        ));
    }
    t.write_note("long.md", &note);
    sync(&t);
    let mut ctx = session(&t);
    for (tool, args) in [
        (
            "read",
            json!({"repo": REPO, "path": "big.rs", "max_lines": 2000}),
        ),
        (
            "read",
            json!({"note": "long.md", "max_lines": 2000, "verbosity": "detailed"}),
        ),
    ] {
        let answer = call(&mut ctx, tool, &args).unwrap();
        assert!(
            compact_len(&answer) <= ANSWER_CAP,
            "{args}: {} bytes",
            compact_len(&answer)
        );
        assert_eq!(answer["cut"], true, "{args}");
    }
}

// ---------------------------------------------------------------------------
// Transports: stdio and HTTP
// ---------------------------------------------------------------------------

/// One `exograph serve` over stdio.
struct StdioServer {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    next_id: u64,
}

impl StdioServer {
    fn start(root: &Path) -> StdioServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", "person:alex"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let out = child.stdout.take().unwrap();
        let (tx, stdout) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut server = StdioServer {
            child,
            stdin,
            stdout,
            next_id: 1,
        };
        let init = server.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-07a", "version": "1"}}),
        );
        assert!(init["result"].is_object(), "{init}");
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = self
                .stdout
                .recv_timeout(ANSWER)
                .expect("the server answers");
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    /// `tools/call`: the tool's answer or error body, from `structuredContent`.
    fn call(&mut self, tool: &str, arguments: &Value) -> Value {
        let frame = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert!(frame.get("error").is_none(), "a protocol error: {frame}");
        frame["result"]["structuredContent"].clone()
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        drop(self.stdin.take());
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Over a stdio session: an unknown key at each level and an out-of-range integer are
/// refused with the field named, and the session goes on serving.
#[test]
fn unknown_fields_and_bounds_are_refused_over_stdio() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut server = StdioServer::start(t.root.dir());
    for (tool, args, field) in calls_with_an_unknown_key() {
        let answer = server.call(tool, &args);
        assert_eq!(
            answer["error"]["code"], "invalid_argument",
            "{tool}: {answer}"
        );
        assert_eq!(answer["error"]["field"], field, "{tool}: {answer}");
    }
    let answer = server.call("search", &json!({"query": "widget", "limit": 201}));
    assert_eq!(answer["error"]["field"], "limit", "{answer}");
    let answer = server.call("search", &json!({"query": "widget"}));
    assert!(answer.get("error").is_none(), "{answer}");
}

/// One `exograph serve --http` on a port the system picks.
struct HttpServer {
    child: Child,
    addr: String,
    _stderr: Receiver<String>,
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
        HttpServer {
            child,
            addr,
            _stderr: rx,
        }
    }

    /// One POST to `/mcp` on its own connection: the status and the JSON-RPC message
    /// with `id` (from a JSON body or an event stream), and the session header.
    fn post(
        &self,
        headers: &[(&str, &str)],
        body: &[u8],
        id: Option<u64>,
    ) -> (u16, Option<Value>, Option<String>) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        // The server may answer and close before it has read a body it refuses.
        let _ = stream.write_all(body);
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap_or("0").parse().unwrap_or(0);
        let mut session = None;
        let mut chunked = false;
        let mut length = None;
        loop {
            line.clear();
            if reader.read_line(&mut line).unwrap_or(0) == 0 {
                break;
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((name, value)) = l.split_once(':') {
                let (name, value) = (name.to_ascii_lowercase(), value.trim().to_string());
                match name.as_str() {
                    "mcp-session-id" => session = Some(value),
                    "transfer-encoding" => chunked = value.eq_ignore_ascii_case("chunked"),
                    "content-length" => length = value.parse::<usize>().ok(),
                    _ => {}
                }
            }
        }
        let mut text = String::new();
        let found = |text: &str| -> Option<Value> {
            let id = id?;
            if let Ok(v) = serde_json::from_str::<Value>(text.trim())
                && v["id"] == json!(id)
            {
                return Some(v);
            }
            text.lines()
                .filter_map(|l| l.strip_prefix("data:"))
                .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
                .find(|m| m["id"] == json!(id))
        };
        if chunked {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap_or(0) == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).unwrap_or(0);
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).unwrap();
                text.push_str(&String::from_utf8_lossy(&chunk[..size]));
                if found(&text).is_some() {
                    break;
                }
            }
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            let _ = reader.read_exact(&mut bytes);
            text = String::from_utf8_lossy(&bytes).into_owned();
        } else {
            let mut bytes = Vec::new();
            let _ = reader.read_to_end(&mut bytes);
            text = String::from_utf8_lossy(&bytes).into_owned();
        }
        (status, found(&text), session)
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn issue_token(root: &Path) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", "person:alex"])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// Over HTTP: unknown keys at each level are refused with the field named, and a
/// request body over rmcp's 4 MiB limit is refused without a tool running.
#[test]
#[ignore = "audit P1 evidence, slow: starts the built binary over HTTP and sends a 5 MiB body"]
fn unknown_fields_are_refused_over_http_and_a_body_over_4_mib_is_not_read() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let token = issue_token(t.root.dir());
    let server = HttpServer::start(t.root.dir());
    let auth = format!("Bearer {token}");
    let base = [
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
        ("Accept", "application/json, text/event-stream"),
    ];
    let init = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params":
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit-07a", "version": "1"}}});
    let (status, _, session) = server.post(&base, init.to_string().as_bytes(), Some(1));
    assert_eq!(status, 200);
    let session = session.expect("a session id");
    let mut headers = base.to_vec();
    headers.push(("Mcp-Session-Id", &session));
    headers.push(("MCP-Protocol-Version", "2025-06-18"));
    let (status, _, _) = server.post(
        &headers,
        json!({"jsonrpc": "2.0", "method": "notifications/initialized"})
            .to_string()
            .as_bytes(),
        None,
    );
    assert_eq!(status, 202);
    let mut id = 2;
    for (tool, args, field) in calls_with_an_unknown_key() {
        let message = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                             "params": {"name": tool, "arguments": args}});
        let (status, answer, _) = server.post(&headers, message.to_string().as_bytes(), Some(id));
        assert_eq!(status, 200, "{tool}");
        let answer = answer.expect("an answer");
        let body = &answer["result"]["structuredContent"];
        assert_eq!(
            body["error"]["code"], "invalid_argument",
            "{tool}: {answer}"
        );
        assert_eq!(body["error"]["field"], field, "{tool}: {answer}");
        id += 1;
    }
    let message = json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
        "params": {"name": "search", "arguments": {"query": "widget", "path": "a".repeat(5 << 20)}}});
    let (status, answer, _) = server.post(&headers, message.to_string().as_bytes(), Some(id));
    assert_eq!(status, 413, "{answer:?}");
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

/// P1-07a-1. A `path` glob is matched against every file of the tree, and its cost is
/// the glob's segments times each path's segments: `src/util.rs:815` splits the whole
/// pattern again for every path. The contract gives `PathGlob` no `maxLength` and the
/// server sets none. A 120,001-byte glob (60,000 `*` segments, under Linux's 128 KiB
/// argument limit) through `exograph call` over a 300-file repository takes seconds
/// to minutes of CPU for an answer with no hit; a 3.8 MB glob over stdio over 3,000
/// files took 301 s of wall time against 0.07 s for an ordinary glob, and `history`
/// `log` with it 1,290 s (release build; docs/audits/2026-12-p1-evidence/07a-commands.tsv).
/// docs/audits/reproducers/2026-12-p1/07a-1.sh measures the command-line case over
/// 3,000 files: 9.9 s of CPU against 0.26 s. No path is longer than a few kilobytes,
/// so the correct behaviour is a refusal on `path`, at once.
#[test]
fn p1_07a_1_a_path_glob_longer_than_any_path_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 300);
    let glob = format!("{}x", "*/".repeat(60_000));
    let started = Instant::now();
    let answer = cli_json(
        t.root.dir(),
        "search",
        &json!({"query": "widget", "scope": ["code"], "path": glob}),
    );
    let took = started.elapsed();
    eprintln!(
        "P1-07a-1: a {}-byte glob was answered in {took:?}: {}",
        glob.len(),
        clip(&answer.to_string())
    );
    assert_eq!(
        answer["error"]["code"], "invalid_argument",
        "after {took:?}: {answer}"
    );
    assert_eq!(answer["error"]["field"], "path", "{answer}");
}

/// The control of P1-07a-1: the same search with an ordinary glob is answered with hits.
#[test]
fn an_ordinary_path_glob_is_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let answer = cli_json(
        t.root.dir(),
        "search",
        &json!({"query": "widget", "scope": ["code"], "path": "src/**/*.rs"}),
    );
    assert!(!answer["hits"].as_array().unwrap().is_empty(), "{answer}");
}

/// The arguments of a `note_append` that cites the one source note `count` times in
/// one observation.
fn cites(note: &str, count: usize) -> Value {
    json!({"note": note, "title": "W", "observations": [{
        "category": "fact", "text": "x", "provenance": "stated",
        "sources": vec![json!({"title": "src"}); count]}]})
}

/// P1-07a-2. `sources` of an observation has no `maxItems` in the contract and no cap
/// in `src/vault/append.rs` (the loop at line 659 checks each title, not the count),
/// and the same source may be repeated. One observation citing `sources/src.md` 8,000
/// times is accepted through `exograph call` (a 128,109-byte argument) and written as
/// one 96 KB line of 8,000 identical `src:[[src]]` citations. The 2,000-character cap
/// on `text` and the 500-character cap on each field (whose comment says it exists
/// because "one argument could make a note too large for the reader") do not bound a
/// line: over HTTP (4 MiB body) or stdio (no frame limit) one line can be megabytes.
/// Correct: refused, or each source cited once.
#[test]
fn p1_07a_2_an_observation_citing_one_source_8000_times_is_refused_or_cites_it_once() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let answer = cli_json(t.root.dir(), "note_append", &cites("w.md", 8000));
    let written = std::fs::read_to_string(t.vault().vault_dir().join("w.md")).unwrap_or_default();
    let citations = written.matches("src:[[src]]").count();
    let longest = written.lines().map(str::len).max().unwrap_or(0);
    eprintln!(
        "P1-07a-2: answer {}; the note holds {citations} citations; its longest line is {longest} bytes",
        clip(&answer.to_string())
    );
    assert!(
        answer["error"]["code"] == "invalid_argument" || citations <= 1,
        "accepted and written {citations} times in a line of {longest} bytes"
    );
}

/// P1-07a-3. Contract 3.2 (and rule 76): every answer is at most 256 KiB of compact
/// JSON. `fit_answer` (`src/mcp/support.rs:619`) shortens only strings under `text`,
/// `body`, `signature` and `subject`, then drops items of the longest top-level list
/// but always keeps one. An observation line's `sources`, `unsourced`, `pointers` and
/// `category` are none of these, so `read` at `detailed` of a note whose one line is
/// long returns more than the cap while it says `cut: true`.
///
/// Two ways in: (a) the line written by P1-07a-2 through `call_tool` and read through
/// `call_tool` (264,969 bytes on this commit); (b) a note written into the vault by
/// hand with a 300,000-character unsourced marker, read through `exograph call`.
///
/// Since the fix of P1-07a-2 `note_append` refuses that line, so (a) writes the same
/// line, 8,000 `src:[[src]]` citations, into the vault by hand; anyone who edits a note
/// can still make it.
#[test]
fn p1_07a_3_read_detailed_stays_under_the_answer_cap() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let citations = vec!["src:[[src]]"; 8000].join(" ");
    t.write_note(
        "w.md",
        &format!(
            "---\ntitle: W\n---\n# W\n\n## Observations\n\n- [fact] x #stated {citations} (2026-01-01)\n"
        ),
    );
    let marker = "m".repeat(300_000);
    t.write_note(
        "u.md",
        &format!(
            "# U\n\n## Observations\n\n- [fact] x (unsourced - owner fiat, {marker}) (2026-01-01)\n"
        ),
    );
    sync(&t);
    let mut ctx = session(&t);
    let a = call(
        &mut ctx,
        "read",
        &json!({"note": "w.md", "verbosity": "detailed"}),
    )
    .unwrap();
    let b = cli_json(
        t.root.dir(),
        "read",
        &json!({"note": "u.md", "verbosity": "detailed"}),
    );
    let (a_len, b_len) = (compact_len(&a), compact_len(&b));
    eprintln!(
        "P1-07a-3: (a) {a_len} bytes, cut {}; (b) {b_len} bytes, cut {}",
        a["cut"], b["cut"]
    );
    assert!(
        a_len <= ANSWER_CAP,
        "(a) call_tool read of w.md: {a_len} bytes"
    );
    assert!(
        b_len <= ANSWER_CAP,
        "(b) exograph call read of u.md: {b_len} bytes"
    );
}

/// P1-07a-4. A NUL character in a `words` query over notes reaches SQLite inside an
/// FTS5 phrase (`src/vault/query.rs:777`), where it ends the string, and the call fails
/// as `internal` ("sqlite: unterminated string"), the code for a server fault. The same
/// query over code and commits, and in `literal` and `regex` mode, is answered. Audit
/// P0 left this as hypothesis 54 ([07vb]) for this check. Correct: answered, or
/// refused as `invalid_argument` on `query`.
#[test]
fn p1_07a_4_a_nul_in_a_words_query_over_notes_is_not_an_internal_error() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    let args = json!({"query": "wid\u{0}get", "scope": ["notes"]});
    let in_process = call(&mut ctx, "search", &args)
        .err()
        .map(|e| e.code().to_string());
    let over_cli = cli_json(t.root.dir(), "search", &args);
    eprintln!("P1-07a-4: call_tool {in_process:?}; exograph call {over_cli}");
    assert_ne!(in_process.as_deref(), Some("internal"), "call_tool");
    assert_ne!(
        over_cli["error"]["code"], "internal",
        "exograph call: {over_cli}"
    );
}

/// The control of P1-07a-4: the same NUL in the other modes and scopes is answered.
#[test]
fn a_nul_in_other_modes_and_scopes_is_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fixture(tmp.path(), 20);
    let mut ctx = session(&t);
    for (mode, scope) in [
        ("words", "code"),
        ("words", "commits"),
        ("literal", "notes"),
        ("regex", "notes"),
        ("literal", "code"),
    ] {
        let args = json!({"query": "wid\u{0}get", "mode": mode, "scope": [scope]});
        call(&mut ctx, "search", &args).unwrap_or_else(|e| panic!("{mode} {scope}: {e}"));
    }
}
