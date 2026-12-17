//! Audit P1, check 1.10 run B (fuzzing tool-argument deserialisation and search
//! patterns, tag 10b), on commit b0ae803.
//!
//! The fuzzing itself lives in the harness package docs/audits/harness/2026-12-p1-fuzz/
//! (targets `tool_args` and `search_patterns`), which is not part of the exograph
//! workspace. This file holds what the fuzzing turned into ordinary tests: hostile tool
//! arguments and search patterns, sent through `exograph::mcp::call_tool` (the entry
//! point stdio, HTTP and `exograph call` all use) over a real root, that the server
//! handles correctly. Each asserts the correct behaviour and passes on this commit.
//!
//! A test marked `#[ignore = "audit P1 finding P1-10b-<n>: ..."]` asserts the correct
//! behaviour and FAILS on this commit: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P1 evidence, slow: ..."]` is passing evidence that takes more than
//! a couple of seconds.
//!
//! Run the ordinary tests:   cargo test --locked --test audit_p1_10b
//! Run the ignored ones:     cargo test --locked --test audit_p1_10b -- --ignored

use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";
/// Text in `person/sam`, a vault no session of these tests may read.
const MARKER: &str = "zqxsamsecret";

const PRICE_RS: &str = "\
pub struct PricingClient {
    base: u32,
}

impl PricingClient {
    /// The price of one unit, in KELVIN units.
    pub fn price(&self) -> u32 {
        round_to_cents(self.base)
    }
}

pub fn round_to_cents(amount: u32) -> u32 {
    amount / 100 * 100
}
";

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
}

/// One repository of two commits, mirrored and indexed; the vault `person/alex` with a
/// note; the vault `person/sam`, which holds [`MARKER`].
fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/price.rs", PRICE_RS);
    repo.write("README.md", "# Payments\n\nThe price service.\n");
    repo.commit("Add the price function");
    repo.write(
        "docs/rounding.md",
        "# Rounding\n\nAmounts are rounded down.\n",
    );
    repo.commit("Document rounding");
    let config = format!(
        "{CONFIG_HEAD}\n[people.sam]\n\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config).in_vault("person/alex");
    t.write_note(
        "projects/pricing.md",
        "# Pricing\n\n## Observations\n\n- [fact] The price is kept in cents #stated (by:alex 2026-10-05) (unsourced - owner fiat, review 2026-10-05) (2026-10-05)\n",
    );
    let sam = t.root.dir().join("vaults/person/sam/projects");
    std::fs::create_dir_all(&sam).unwrap();
    std::fs::write(
        sam.join("pricing.md"),
        format!(
            "# Pricing {MARKER}\n\n## Observations\n\n- [fact] The price {MARKER} is secret #stated (by:sam 2026-09-12) (unsourced - owner fiat, chat) (2026-09-12)\n"
        ),
    )
    .unwrap();
    {
        let lease = wait_for_lease(&t.root);
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:#?}");
    }
    Fixture { _tmp: tmp, t }
}

fn session(f: &Fixture) -> Ctx {
    testkit::open(f.t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

/// Calls a tool and checks what every answer must satisfy, whatever the arguments: no
/// panic, a contract error code (never `internal`), and nothing of `person/sam`.
fn call(ctx: &mut Ctx, tool: &str, args: &Value) -> Result<Value, exograph::Error> {
    let answer = call_tool(ctx, tool, args);
    match &answer {
        Ok(value) => assert!(
            !value.to_string().contains(MARKER),
            "{tool} {args} served person/sam"
        ),
        Err(e) => {
            assert_ne!(e.code(), "internal", "{tool} {args}: {e:?}");
            assert!(!e.to_json().to_string().contains(MARKER), "{tool} {args}");
        }
    }
    answer
}

fn code_hits(answer: &Value) -> Vec<String> {
    answer["hits"]
        .as_array()
        .map(|hits| {
            hits.iter()
                .filter_map(|h| h["loc"]["path"].as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

/// The checks of the fuzz target `tool_args`, on values its corpus reached: control
/// characters, NUL, huge and fractional numbers, wrong types, unknown fields and
/// cross-vault names in every tool. Every answer is a contract code.
#[test]
fn hostile_arguments_to_every_tool_get_a_contract_answer() {
    let f = fixture();
    let mut ctx = session(&f);
    let strings = [
        "",
        "\u{0}",
        "a\u{0}b",
        "\u{212A}",
        "..",
        "../../etc/passwd",
        "/",
        "-",
        "--output=/tmp/x",
        "\u{202E}",
        "person/sam",
        "projects/pricing.md",
        "code://",
        "code://example.test/acme/payments/src/price.rs#x@HEAD",
        "*",
        "**",
        "HEAD~999999",
        "9999-99-99",
    ];
    let numbers = [
        json!(0),
        json!(-1),
        json!(1e308),
        json!(2.5),
        json!(u64::MAX),
        json!(i64::MIN),
    ];
    let fields: [(&str, &[&str]); 8] = [
        (
            "search",
            &["query", "path", "ref", "since", "until", "as_of", "cursor"],
        ),
        (
            "read",
            &[
                "anchor", "repo", "path", "symbol", "commit", "note", "ref", "as_of",
            ],
        ),
        ("symbol", &["name", "path", "ref", "cursor"]),
        ("map", &["node", "ref"]),
        (
            "history",
            &["path", "symbol", "query", "since", "until", "cursor"],
        ),
        ("links", &["repo", "path", "symbol", "note", "cursor"]),
        ("note_append", &["note", "title", "type"]),
        ("status", &[]),
    ];
    let base = |tool: &str| match tool {
        "search" => json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"]}),
        "read" => json!({"repo": REPO, "path": "src/price.rs"}),
        "symbol" => json!({"op": "definitions", "name": "price"}),
        "history" => json!({"op": "log"}),
        "links" => json!({"repo": REPO}),
        "note_append" => json!({"note": "projects/pricing.md"}),
        _ => json!({}),
    };
    for (tool, names) in fields {
        for name in names {
            for s in strings {
                if tool == "search" && *name == "query" && s.contains('\u{0}') {
                    // Finding P1-10b-1: see `a_nul_byte_in_a_words_query_is_not_an_internal_error`.
                    continue;
                }
                let mut args = base(tool);
                args[name] = json!(s);
                let _ = call(&mut ctx, tool, &args);
            }
            for n in &numbers {
                let mut args = base(tool);
                args[name] = n.clone();
                let _ = call(&mut ctx, tool, &args);
            }
        }
        for extra in [
            json!({"limit": 0}),
            json!({"limit": 1e300}),
            json!({"verbosity": "loud"}),
            json!({"unknown": [[[[[]]]]]}),
            json!({"repo": ["*/*/*"]}),
            json!({"vault": ["person/sam"]}),
            json!({"vault": "person/sam"}),
        ] {
            let mut args = base(tool);
            for (k, v) in extra.as_object().unwrap() {
                args[k] = v.clone();
            }
            let _ = call(&mut ctx, tool, &args);
        }
        let _ = call(&mut ctx, tool, &json!(null));
        let _ = call(&mut ctx, tool, &json!([1, 2]));
        let _ = call(&mut ctx, tool, &json!("search"));
    }
}

/// The trigram plan must never hide a hit. Patterns the plan cannot read (escapes, the
/// `x` flag, POSIX classes, Unicode word boundaries) fall back to a full scan and still
/// find the line; a case-insensitive query with the Kelvin sign (U+212A), which the
/// regex engine equates with `k`, finds `KELVIN`.
#[test]
fn search_patterns_the_plan_cannot_read_still_find_their_hits() {
    let f = fixture();
    let mut ctx = session(&f);
    let cases = [
        (r"pri\x63e", "regex"),
        (r"pri\u{63}e", "regex"),
        ("(?x) round _to _cents", "regex"),
        (r"[[:alpha:]]+_to_cents", "regex"),
        (r"\b{start}round_to_cents\b{end}", "regex"),
        (r"(?i)ROUND_TO_CENTS", "regex"),
        (r"(?:round|square)_to_(?P<unit>cents)", "regex"),
        ("round_to_c(?-u:\\x65)nts", "regex"),
        ("\u{212A}ELVIN", "regex"),
        ("\u{212A}ELVIN", "literal"),
        ("\u{212A}elvin units", "words"),
    ];
    for (query, mode) in cases {
        let answer = call(
            &mut ctx,
            "search",
            &json!({"query": query, "mode": mode, "scope": ["code"]}),
        )
        .unwrap_or_else(|e| panic!("{query:?} ({mode}): {e:?}"));
        assert!(
            code_hits(&answer).iter().any(|p| p == "src/price.rs"),
            "{query:?} ({mode}) found {answer}"
        );
    }
}

/// Patterns a fuzzer favours: deep groups, huge counted repetitions, a class that never
/// closes, a lone backslash, NUL. Each is refused as `invalid_argument` on `query` or
/// answered, quickly, and never as `internal`.
#[test]
fn malformed_and_extreme_regexes_are_refused_or_answered_quickly() {
    let f = fixture();
    let mut ctx = session(&f);
    let deep = "(".repeat(300) + &")".repeat(300);
    let cases = [
        deep.as_str(),
        "a{4294967296}",
        "a{2,1}",
        "[a-",
        "\\",
        "(?P<>a)",
        "(?<n>a)(?<n>b)",
        "\u{0}",
        "a\u{0}b",
        "*",
        "+?",
        "{",
        "(?z)",
        "\\p{NoSuchClass}",
        "x{0}",
        "^$",
        "(|)",
    ];
    for query in cases {
        for scope in ["code", "notes", "commits", "diffs"] {
            let started = Instant::now();
            let answer = call(
                &mut ctx,
                "search",
                &json!({"query": query, "mode": "regex", "scope": [scope]}),
            );
            assert!(
                started.elapsed() < Duration::from_secs(5),
                "{query:?} in {scope} took {:?}",
                started.elapsed()
            );
            if let Err(e) = answer {
                assert_eq!(e.code(), "invalid_argument", "{query:?} in {scope}: {e:?}");
            }
        }
        let _ = call(
            &mut ctx,
            "history",
            &json!({"op": "pickaxe", "query": query, "mode": "regex"}),
        );
    }
}

/// Globs with many `**` or `*` segments cost pattern segments times path segments, not
/// an exponential search, in every tool that takes `path` or `repo`.
#[test]
fn pathological_globs_are_answered_quickly() {
    let f = fixture();
    let mut ctx = session(&f);
    let stars = "**/".repeat(2000) + "nomatch.rs";
    let segment_stars = "*a".repeat(2000) + "b";
    let repo_stars = ["*"; 3].join("/");
    for path in [
        stars.as_str(),
        segment_stars.as_str(),
        "src/**/**/**/**/price.rs",
    ] {
        for (tool, args) in [
            (
                "search",
                json!({"query": "price", "scope": ["code", "notes"], "path": path}),
            ),
            (
                "symbol",
                json!({"op": "definitions", "name": "price", "path": path}),
            ),
            ("history", json!({"op": "log", "path": path})),
        ] {
            let started = Instant::now();
            let _ = call(&mut ctx, tool, &args);
            assert!(
                started.elapsed() < Duration::from_secs(5),
                "{tool} with path of {} bytes took {:?}",
                path.len(),
                started.elapsed()
            );
        }
    }
    let answer = call(
        &mut ctx,
        "search",
        &json!({"query": "price", "scope": ["code"], "repo": [repo_stars]}),
    )
    .unwrap();
    assert!(
        !code_hits(&answer).is_empty(),
        "*/*/* names the repository: {answer}"
    );
}

/// Finding P1-10b-1. A `words` search over notes whose query holds a NUL byte after a
/// letter (`"a\u0000b"`, valid JSON) is answered `internal` with SQLite's message
/// "unterminated string", and the whole call fails, the code scope included: the word
/// is pasted into an FTS5 phrase (`src/vault/query.rs:777`), and SQLite's FTS5 query
/// parser stops at the NUL. The correct answer is a contract one: the search answered
/// (a NUL matches nothing in a note), or `invalid_argument` on `query`.
#[test]
fn a_nul_byte_in_a_words_query_is_not_an_internal_error() {
    let f = fixture();
    let mut ctx = session(&f);
    for query in ["a\u{0}b", "price\u{0}", "cents pr\u{0}ice"] {
        for scope in [json!(["notes"]), json!(["code", "notes"])] {
            let args = json!({"query": query, "mode": "words", "scope": scope});
            if let Err(e) = call_tool(&mut ctx, "search", &args) {
                assert_ne!(e.code(), "internal", "search {args}: {e:?}");
            }
        }
    }
}
