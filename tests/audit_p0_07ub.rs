//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "u" (`src/util.rs`, `src/error.rs`, `src/main.rs`,
//! `src/access/`, `src/store/`, `src/git/`), run B: attack first, classify second.
//! Written against commit 82c8c3f.
//!
//! Every test here feeds hostile input through a surface a caller or a file reaches (a
//! tool call through `exograph::mcp::call_tool`, the built binary, a file placed in a
//! vault, a root or a mirrored repository and then synced) and asserts that each call
//! gives an answer or an error and that nothing panics.
//!
//! - Tests that are not ignored pass on this commit: they are the hostile cases the
//!   code handles correctly, and they are evidence for a pass.
//! - `#[ignore = "audit P0 finding <id>: ..."]` marks a reproducer: it asserts the
//!   correct behaviour and therefore fails on this commit.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` marks a passing case that takes more
//!   than about two seconds.
//!
//! The one reproducer is P0-07ub-1: `exograph credential issue --expires` panics on a
//! duration whose last character is multi-byte (src/access/credential.rs:531).
//!
//! Run the passing cases with
//! `cargo test --locked --test audit_p0_07ub`
//! and the reproducers and the slow evidence with
//! `cargo test --locked --test audit_p0_07ub -- --ignored`.

use std::collections::BTreeMap;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::process::{Command, Output};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool, served, tool_defs};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{Root, SyncOptions, sync_all};
use serde_json::{Map, Value, json};

const REPO: &str = "example.test/acme/app";

// ---------------------------------------------------------------------------
// Recording what went wrong
// ---------------------------------------------------------------------------

/// The message of a caught panic.
fn panic_text(panic: &(dyn std::any::Any + Send)) -> String {
    if let Some(text) = panic.downcast_ref::<&'static str>() {
        (*text).to_string()
    } else if let Some(text) = panic.downcast_ref::<String>() {
        text.clone()
    } else {
        "a panic without a message".to_string()
    }
}

/// Shortens `text` to at most `max` characters for a failure message.
fn brief(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        text.to_string()
    } else {
        let head: String = text.chars().take(max).collect();
        format!("{head}... ({} bytes)", text.len())
    }
}

/// Collects every input that made the code panic, so that one test run lists them all.
#[derive(Default)]
struct Crashes {
    /// One line per panic: what was run and what the panic said.
    panics: Vec<String>,
    /// How many calls were made.
    calls: usize,
    /// How many calls answered with each error code (`ok` for an answer).
    codes: BTreeMap<String, usize>,
    /// The first few `internal` errors that were not panics, for the record.
    internal: Vec<String>,
}

impl Crashes {
    /// Runs `f` and records a panic that escapes it.
    fn guard<T>(&mut self, what: &dyn Fn() -> String, f: impl FnOnce() -> T) -> Option<T> {
        self.calls += 1;
        match catch_unwind(AssertUnwindSafe(f)) {
            Ok(value) => Some(value),
            Err(panic) => {
                self.panics.push(format!(
                    "{}: PANIC: {}",
                    brief(&what(), 300),
                    panic_text(panic.as_ref())
                ));
                None
            }
        }
    }

    /// One tool call. `call_tool` turns a panic inside a tool into an `internal` error
    /// whose message says `panicked`; that is recorded as a panic. Any other outcome,
    /// an answer or an error, is what the check asks for.
    fn call(&mut self, ctx: &mut Ctx, tool: &str, args: &Value) -> Option<Value> {
        let label = || format!("{tool} {args}");
        let outcome = self.guard(&label, || call_tool(ctx, tool, args))?;
        match outcome {
            Ok(value) => {
                *self.codes.entry("ok".to_string()).or_default() += 1;
                Some(value)
            }
            Err(e) => {
                *self.codes.entry(e.code().to_string()).or_default() += 1;
                let message = e.to_string();
                if message.contains("panicked") {
                    self.panics
                        .push(format!("{}: PANIC: {message}", brief(&label(), 300)));
                } else if e.code() == "internal" && self.internal.len() < 12 {
                    self.internal.push(format!(
                        "{}: {}",
                        brief(&label(), 200),
                        brief(&message, 200)
                    ));
                }
                None
            }
        }
    }

    /// Fails the test when anything panicked, listing the first inputs that did.
    fn finish(self, kind: &str) {
        eprintln!(
            "{kind}: {} calls, outcomes {:?}, {} panics",
            self.calls,
            self.codes,
            self.panics.len()
        );
        for line in &self.internal {
            eprintln!("{kind}: internal error (not a panic): {line}");
        }
        assert!(
            self.panics.is_empty(),
            "{kind}: {} of {} calls panicked; the first are:\n{}",
            self.panics.len(),
            self.calls,
            self.panics
                .iter()
                .take(25)
                .cloned()
                .collect::<Vec<_>>()
                .join("\n")
        );
    }
}

// ---------------------------------------------------------------------------
// Hostile text
// ---------------------------------------------------------------------------

/// Characters chosen for byte-offset and index mistakes.
const TRICKY: &[&str] = &[
    "\u{e9}",    // 2 bytes
    "\u{20ac}",  // 3 bytes
    "\u{1d4b3}", // 4 bytes
    "e\u{301}",  // a letter and a combining mark
    "\u{301}",   // a combining mark alone
    "\u{130}",   // 2 bytes, its lower case is 3
    "\u{1e9e}",  // 3 bytes, its lower case is 2
    "\u{212a}",  // 3 bytes, its lower case is 1
    "\u{df}",    // its upper case is two letters
    "\u{fb01}",  // a ligature: its upper case is two letters
    "\u{c5}",    // longer under NFD
    "A\u{30a}",  // shorter under NFC
    "\u{fb2c}",  // longer under NFC and under NFD
    "\u{feff}",  // a byte order mark
    "\u{0}",     // NUL
    "\u{200d}",  // a joiner
    "\u{202e}",  // a bidirectional override
    "\u{2028}",  // a line separator
    "\u{85}",    // next line
    "\r",
    "\n",
    "\r\n",
    "\t",
    " ",
];

/// The same, without the characters that end a line: for text that must stay one line.
const TRICKY_INLINE: &[&str] = &[
    "\u{e9}",
    "\u{20ac}",
    "\u{1d4b3}",
    "e\u{301}",
    "\u{301}",
    "\u{130}",
    "\u{1e9e}",
    "\u{212a}",
    "\u{df}",
    "\u{fb01}",
    "\u{c5}",
    "A\u{30a}",
    "\u{fb2c}",
    "\u{feff}",
    "\u{200d}",
];

/// The marks the parsers of this code look for.
const MARKS: &[&str] = &[
    "#",
    "[",
    "]",
    "(",
    ")",
    "@",
    ":",
    "|",
    "-",
    "---",
    "[[",
    "]]",
    "^",
    "#^",
    "code://",
    "`",
    "```",
    "\"",
    "'",
    "\\",
    "/",
    "//",
    "*",
    "**",
    "?",
    "{",
    "}",
    "<",
    ">",
    "=",
    ",",
    ";",
    ".",
    "..",
    "~",
    "!",
    "%",
    "%2",
    "%zz",
    "$",
    "&",
    "+",
    "_",
    "(by:",
    "src:[[",
    "@effective:",
    "@effective[",
    "#stated",
    "@m",
    " p.",
];

/// `template` with each of `extras` put in at every character boundary, the first and
/// the last included.
fn inserted(template: &str, extras: &[&str]) -> Vec<String> {
    let mut out = Vec::new();
    let mut cuts: Vec<usize> = template.char_indices().map(|(i, _)| i).collect();
    cuts.push(template.len());
    for at in cuts {
        let (head, tail) = template.split_at(at);
        for extra in extras {
            out.push(format!("{head}{extra}{tail}"));
        }
    }
    out
}

/// `template` with each character in turn replaced by each of `extras`.
fn replaced(template: &str, extras: &[&str]) -> Vec<String> {
    let mut out = Vec::new();
    for (at, c) in template.char_indices() {
        let (head, tail) = (&template[..at], &template[at + c.len_utf8()..]);
        for extra in extras {
            out.push(format!("{head}{extra}{tail}"));
        }
    }
    out
}

/// Every proper prefix and every proper suffix of `template`, cut at character
/// boundaries; the empty string is not among them.
fn truncated(template: &str) -> Vec<String> {
    let mut out = Vec::new();
    for (at, _) in template.char_indices().skip(1) {
        out.push(template[..at].to_string());
        out.push(template[at..].to_string());
    }
    out
}

/// Every variant of each template: insertions and replacements of the tricky
/// characters, and truncations.
fn variants(templates: &[&str], extras: &[&str]) -> Vec<String> {
    let mut out = Vec::new();
    for template in templates {
        out.push((*template).to_string());
        out.extend(inserted(template, extras));
        out.extend(replaced(template, extras));
        out.extend(truncated(template));
    }
    out.sort();
    out.dedup();
    out
}

/// Strings that fit no one argument in particular: marks alone, repeated and nested,
/// the tricky characters alone and between marks, numbers at the limits, long text.
fn general_strings() -> Vec<String> {
    let mut out: Vec<String> = vec![
        String::new(),
        " ".into(),
        "   ".into(),
        "\t\n".into(),
        "0".into(),
        "-1".into(),
        "-0".into(),
        "9223372036854775807".into(),
        "9223372036854775808".into(),
        "-9223372036854775808".into(),
        "-9223372036854775809".into(),
        "18446744073709551615".into(),
        "18446744073709551616".into(),
        "340282366920938463463374607431768211456".into(),
        "1e400".into(),
        "NaN".into(),
        "0x7fffffffffffffff".into(),
        "null".into(),
        "true".into(),
        "{}".into(),
        "[]".into(),
        "a".repeat(70_000),
        "\u{20ac}".repeat(30_000),
        "[".repeat(5_000),
        "(".repeat(5_000),
        "[[".repeat(2_000) + &"]]".repeat(2_000),
        "((((((((((a))))))))))".into(),
        "a b".repeat(3_000),
        "*".repeat(300),
        "**/".repeat(300),
        "../../../../etc/passwd".into(),
        "/".into(),
        "//".into(),
        ".".into(),
        "..".into(),
        ".git".into(),
        ".git/config".into(),
        "AND".into(),
        "OR NOT".into(),
        "\" \"".into(),
        "\"".into(),
        "\"\"".into(),
        "-".into(),
        "--".into(),
        "- - -".into(),
        "+ + +".into(),
        "a OR".into(),
        "NEAR(".into(),
        "a* b* c*".into(),
        "^$".into(),
        "(?i)".into(),
        "(".into(),
        "a{99999}".into(),
        "(a*)*b".into(),
        "\\".into(),
        "[a-".into(),
        "\\p{Greek}+".into(),
        "(?P<n>".into(),
        "HEAD".into(),
        "HEAD~1".into(),
        "HEAD^{tree}".into(),
        "@{-1}".into(),
        "refs/heads/main".into(),
        "main:src/lib.rs".into(),
        ":/price".into(),
        "0000000".into(),
        "0".repeat(40),
        "f".repeat(64),
        "F".repeat(40),
        "--output=x".into(),
        "-c".into(),
    ];
    for extra in TRICKY {
        out.push((*extra).to_string());
        out.push(extra.repeat(3));
        out.push(format!("a{extra}"));
        out.push(format!("{extra}a"));
        for mark in MARKS {
            out.push(format!("{extra}{mark}"));
            out.push(format!("{mark}{extra}"));
            out.push(format!("a{mark}{extra}{mark}b"));
        }
    }
    for mark in MARKS {
        out.push((*mark).to_string());
        out.push(mark.repeat(2));
        out.push(mark.repeat(64));
        out.push(format!("a{mark}"));
        out.push(format!("{mark}a"));
        out.push(format!("a{mark}b"));
    }
    out.sort();
    out.dedup();
    out
}

/// Numbers at and past the limits of the integer types, as JSON values.
fn hostile_numbers() -> Vec<Value> {
    vec![
        json!(0),
        json!(1),
        json!(-1),
        json!(2),
        json!(199),
        json!(200),
        json!(201),
        json!(2000),
        json!(2001),
        json!(20000),
        json!(20001),
        json!(u32::MAX),
        json!(u64::from(u32::MAX) + 1),
        json!(i64::MAX),
        json!(i64::MIN),
        json!(u64::MAX),
        json!(1.5),
        json!(1.0),
        json!(-0.0),
        json!(1e300),
        json!(-1e300),
        json!("1"),
        json!(null),
        json!(true),
        json!([]),
        json!({}),
    ]
}

/// Every `step`-th item, the first and the last always: the quick form of a table.
fn sample<T: Clone>(all: &[T], step: usize) -> Vec<T> {
    let mut out: Vec<T> = all.iter().step_by(step.max(1)).cloned().collect();
    if let Some(last) = all.last()
        && all.len() > 1
        && !(all.len() - 1).is_multiple_of(step.max(1))
    {
        out.push(last.clone());
    }
    out
}

// ---------------------------------------------------------------------------
// The fixture: one repository and one vault, indexed
// ---------------------------------------------------------------------------

const LIB_RS: &str = "//! Prices.\n\npub struct PricingClient;\n\nimpl PricingClient {\n    /// The price of an order.\n    pub fn price(&self, order: u32) -> u32 {\n        round(order) + 1\n    }\n}\n\npub fn round(x: u32) -> u32 {\n    x\n}\n";

const PRICING_MD: &str = "---\ntitle: Pricing\ntype: project\nauthor: alex\n---\n# Pricing\n\n## Observations\n- [decision] Price lookups go through code://example.test/acme/app/src/lib.rs#PricingClient.price@COMMIT #stated (by:alex 2026-11-30) src:[[Interview]] @m1 (2026-11-28)\n- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:alex 2026-11-30) src:[[Interview]] @m2 (2026-07-27)\n- [fact] The refund window is 30 days #inferred (by:alex 2026-11-30) (unsourced - owner fiat, review) (2026-11-30)\n\n## Relations\n- depends_on [[Interview]]\n";

const INTERVIEW_MD: &str = "---\ntitle: Interview\ntype: meeting\n---\n# Interview\n\nm1 Sam: every price lookup goes through the pricing client.\nm2 Priya: quotes were served from the legacy cache.\n";

/// A repository of three commits in several languages, with a mailmap, trailers and a
/// git note; a vault of two notes; both indexed.
struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    head: String,
}

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session of the test agent acting for the test person, holding the lease, so that
/// it may write.
fn holder(t: &TestRoot) -> Ctx {
    drop(wait_for_lease(&t.root));
    testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap()
}

fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up/app"));
    repo.write("src/lib.rs", LIB_RS);
    repo.write("README.md", "# App\n\nPrices and refunds.\n");
    repo.write(
        "Cargo.toml",
        "[package]\nname = \"app\"\nversion = \"0.1.0\"\n\n[dependencies]\nserde = \"1\"\n",
    );
    repo.write(
        ".mailmap",
        "Ada Fixture <ada@example.test> <ada@old.example.test>\n",
    );
    repo.commit("Add prices\n\nThe first version.\n\nCo-authored-by: Bo Fixture <bo@example.test>");
    repo.write(
        "tools/report.py",
        "import os\n\ndef price(order):\n    return order + 1\n\nclass Report:\n    def run(self):\n        return price(2)\n",
    );
    repo.write(
        "web/app.ts",
        "export function price(order: number): number {\n  return order + 1;\n}\n",
    );
    repo.write("cmd/main.go", "package main\n\nfunc price(order int) int {\n\treturn order + 1\n}\n\nfunc main() {\n\tprice(1)\n}\n");
    let second = repo.commit_as(
        "Add the report\n\nAssisted-by: some-tool (some-model)\nSigned-off-by: Ada Fixture <ada@old.example.test>",
        "Ada Fixture",
        "ada@old.example.test",
    );
    repo.add_note(
        "refs/notes/ai",
        &second,
        "tool: some-tool\nmodel: some-model\n",
    );
    repo.write(
        "src/lib.rs",
        LIB_RS.replace("round(order) + 1", "round(order) + 2"),
    );
    let head = repo.commit("Raise the price").to_hex();

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note("projects/pricing.md", &PRICING_MD.replace("COMMIT", &head));
    t.write_note("sources/interview.md", INTERVIEW_MD);
    sync(&t);
    Fixture { _tmp: tmp, t, head }
}

// ---------------------------------------------------------------------------
// Tool arguments
// ---------------------------------------------------------------------------

/// Calls that succeed on the fixture, per tool. Hostile values replace one argument of
/// one of these at a time, so the rest of the call is one the tool goes on to serve.
fn base_calls(head: &str) -> Vec<(&'static str, Value)> {
    let anchor = format!("code://{REPO}/src/lib.rs#PricingClient.price@{head}");
    let observation = json!({"category": "fact", "text": "The window is 30 days",
        "provenance": "stated", "unsourced": "review"});
    vec![
        ("search", json!({"query": "price"})),
        (
            "search",
            json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"], "limit": 2}),
        ),
        (
            "search",
            json!({"query": "pri.e", "mode": "regex", "scope": ["code", "notes", "commits", "diffs"]}),
        ),
        (
            "search",
            json!({"query": "Price", "mode": "literal", "case_sensitive": true, "group_by": "path"}),
        ),
        ("read", json!({"repo": REPO, "path": "src/lib.rs"})),
        (
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "symbol": "PricingClient.price"}),
        ),
        ("read", json!({"repo": REPO, "commit": head})),
        ("read", json!({"note": "projects/pricing.md"})),
        ("read", json!({"anchor": anchor})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("symbol", json!({"op": "references", "name": "price"})),
        ("symbol", json!({"op": "callers", "name": "round"})),
        ("symbol", json!({"op": "callees", "name": "price"})),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        ("map", json!({})),
        ("map", json!({"node": REPO})),
        ("map", json!({"node": format!("{REPO}/src")})),
        ("history", json!({"op": "log", "repo": [REPO]})),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "path": "src/lib.rs", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "repo": [REPO], "query": "round"}),
        ),
        (
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": "month"}),
        ),
        ("links", json!({"repo": REPO, "path": "src/lib.rs"})),
        (
            "links",
            json!({"repo": REPO, "path": "src/lib.rs", "symbol": "PricingClient.price"}),
        ),
        ("links", json!({"note": "projects/pricing.md"})),
        (
            "note_append",
            json!({"note": "projects/pricing.md", "observations": [observation.clone()]}),
        ),
        (
            "note_append",
            json!({"note": "inbox/new.md", "title": "New", "type": "project",
                "observations": [observation],
                "relations": [{"type": "depends_on", "target": "Pricing"}]}),
        ),
        ("status", json!({})),
        ("status", json!({"repo": [REPO], "verbosity": "detailed"})),
    ]
}

/// The hostile values to try for one argument, from its schema: strings for a string,
/// numbers for an integer, lists of each for an array, and for an object each of its
/// properties in turn. A value of the wrong JSON type is tried for every argument.
fn hostile_values(schema: &Value, strings: &[String], out: &mut Vec<Value>) {
    for wrong in [
        json!(null),
        json!(7),
        json!(-7),
        json!(true),
        json!("x"),
        json!([]),
        json!({}),
        json!([null]),
        json!([[]]),
        json!({"x": {}}),
    ] {
        out.push(wrong);
    }
    match schema.get("type").and_then(Value::as_str) {
        Some("string") => {
            out.extend(strings.iter().map(|s| json!(s)));
            // The values the schema names, in other cases and with marks around them.
            for allowed in schema
                .get("enum")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
            {
                out.push(json!(allowed.to_uppercase()));
                out.push(json!(format!("{allowed} ")));
                out.push(json!(format!("{allowed}\u{0}")));
            }
        }
        Some("integer") => out.extend(hostile_numbers()),
        Some("boolean") => out.extend([json!("true"), json!(0), json!(1)]),
        Some("array") => {
            let mut items = Vec::new();
            if let Some(item) = schema.get("items") {
                hostile_values(item, strings, &mut items);
            }
            for item in items {
                out.push(json!([item.clone()]));
                out.push(json!([item.clone(), item]));
            }
            out.push(Value::Array(vec![json!("a"); 5_000]));
            out.push(Value::Array(vec![json!(1); 3]));
            out.push(Value::Array(vec![json!(i64::MAX), json!(1)]));
            out.push(Value::Array(vec![json!(5), json!(1)]));
            out.push(Value::Array(vec![json!(u32::MAX), json!(u32::MAX)]));
            out.push(Value::Array(vec![json!(u64::MAX), json!(u64::MAX)]));
            out.push(Value::Array(vec![json!(1), json!(u64::MAX)]));
            out.push(Value::Array(vec![json!(0), json!(0)]));
        }
        Some("object") => {
            let properties = schema
                .get("properties")
                .and_then(Value::as_object)
                .cloned()
                .unwrap_or_default();
            // What the object needs besides the property under attack.
            let filler = |name: &str| match name {
                "category" => json!("fact"),
                "text" => json!("Some text"),
                "provenance" => json!("stated"),
                "title" => json!("Interview"),
                _ => Value::Null,
            };
            let required: Vec<&str> = schema
                .get("required")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .collect();
            for (name, property) in &properties {
                let mut values = Vec::new();
                hostile_values(property, strings, &mut values);
                for value in values {
                    let mut object = Map::new();
                    for other in &required {
                        object.insert((*other).to_string(), filler(other));
                    }
                    if properties.contains_key("unsourced") {
                        object.insert("unsourced".to_string(), json!("review"));
                    }
                    object.insert(name.clone(), value);
                    out.push(Value::Object(object));
                }
            }
        }
        _ => {}
    }
}

/// Every tool, every argument of its schema, every hostile value: one argument of a
/// working call replaced at a time. `step` thins the string table for the quick run.
fn attack_arguments(step: usize) {
    let f = fixture();
    let mut ctx = holder(&f.t);
    let strings = sample(&general_strings(), step);
    let mut crashes = Crashes::default();
    let defs = tool_defs().unwrap();
    for (tool, base) in base_calls(&f.head) {
        let def = defs.iter().find(|d| d.name == tool).unwrap();
        let schema = served(&def.input_schema);
        let properties = schema["properties"].as_object().unwrap();
        for (name, property) in properties {
            let mut values = Vec::new();
            hostile_values(property, &strings, &mut values);
            for value in values {
                let mut args = base.clone();
                args[name.as_str()] = value;
                crashes.call(&mut ctx, tool, &args);
            }
        }
        // Arguments the schema does not have, and no arguments at all.
        let mut extra = base.clone();
        extra["no_such_argument"] = json!(1);
        crashes.call(&mut ctx, tool, &extra);
        crashes.call(&mut ctx, tool, &json!({}));
        crashes.call(&mut ctx, tool, &json!([]));
        crashes.call(&mut ctx, tool, &json!(null));
        crashes.call(&mut ctx, tool, &json!("{}"));
    }
    for name in general_strings().iter().step_by(step.max(1) * 4) {
        crashes.call(&mut ctx, name, &json!({}));
    }
    crashes.finish("tool arguments");
}

#[test]
#[ignore = "audit P0 evidence, slow: a sample of hostile strings in every argument of every tool"]
fn hostile_tool_arguments_are_answered_quick() {
    attack_arguments(40);
}

#[test]
#[ignore = "audit P0 evidence, slow: every general hostile string in every argument of every tool"]
fn hostile_tool_arguments_are_answered_full() {
    attack_arguments(1);
}

// ---------------------------------------------------------------------------
// The built binary
// ---------------------------------------------------------------------------

fn exograph(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "60")
        .output()
        .expect("run the exograph binary")
}

/// How a process of the binary ended, when it ended the way a crash ends it: a Rust
/// panic (exit status 101, or a panic message on standard error) or a signal (a stack
/// overflow ends the process with one). `None` for an ordinary end, success or failure.
fn crash_of(out: &Output) -> Option<String> {
    let stderr = String::from_utf8_lossy(&out.stderr);
    if out.status.code() == Some(101) || stderr.contains("panicked at") {
        return Some(format!(
            "panic, {}: {}",
            out.status,
            brief(stderr.trim(), 400)
        ));
    }
    if out.status.code().is_none() {
        return Some(format!(
            "killed by a signal, {}: {}",
            out.status,
            brief(stderr.trim(), 400)
        ));
    }
    if stderr.contains("has overflowed its stack") {
        return Some(format!("stack overflow: {}", brief(stderr.trim(), 400)));
    }
    None
}

/// `exograph sync --root <root>`: the process's end and the report it printed.
fn sync_binary(root: &Path) -> (Output, Value) {
    let out = exograph(&["sync", "--root", root.to_str().unwrap()]);
    let report = serde_json::from_slice(&out.stdout).unwrap_or(Value::Null);
    (out, report)
}

// ---------------------------------------------------------------------------
// Note files
// ---------------------------------------------------------------------------

/// A note that holds every token the vault parser knows.
const NOTE: &str = "---\ntitle: \"Pricing\"\ntype: project\nauthor: alex\ntags: [a, b]\n---\n# Pricing\n\n## Observations\n- [decision] @effective:2026-06 Lookups go through code://example.test/acme/app/src/lib.rs#PricingClient.price@COMMIT #stated (by:alex@0123abcd 2026-11-30) src:[[Interview]] @m1 (2026-11-28)\n- [status] @effective[2026-06-10,2026-07-27) Served #inferred (by:alex 2026-11-30) src:[[Interview]] p.2 (unsourced - owner fiat, review) (2026-07)\n- [supersedes] New [[Pricing#^0123456789ab]] #hunch\n- [ ] todo\n```rust\n- [fact] in a fence\n```\n## Relations\n- depends_on [[Interview]]\n| a | b |\n";

/// True for a byte offset of `text` that a parser cares about: the start and the end
/// of the text and of every line, and either side of a mark.
fn is_parser_boundary(text: &str, at: usize) -> bool {
    const SIDES: &[u8] = b"#[]()@:|-^`\n\"',. /";
    let bytes = text.as_bytes();
    at == 0
        || at == bytes.len()
        || bytes.get(at).is_some_and(|b| SIDES.contains(b))
        || bytes.get(at - 1).is_some_and(|b| SIDES.contains(b))
}

/// Hostile note files, as bytes. The quick table puts a few characters at every
/// boundary a parser cares about; the full one puts every tricky character at every
/// character boundary, replaces every character, and cuts the note at every length.
fn hostile_notes(head: &str, full: bool) -> Vec<Vec<u8>> {
    let note = NOTE.replace("COMMIT", head);
    let mut texts: Vec<String> = vec![
        String::new(),
        "\n".into(),
        "\r".into(),
        "\r\n".into(),
        " ".into(),
        " \t \n \n".into(),
        "\u{feff}".into(),
        "\u{feff}\n".into(),
        format!("\u{feff}{note}"),
        "---".into(),
        "---\n".into(),
        "---\n---".into(),
        "---\n---\n".into(),
        "---\n\n---\n".into(),
        "----\n".into(),
        "--- \n--- \n".into(),
        "---\ntitle".into(),
        "---\ntitle:".into(),
        "---\ntitle: \"".into(),
        "---\ntitle: '".into(),
        "---\ntitle: \"a\\".into(),
        "---\ntitle: [".into(),
        "---\ntitle: [a, [b, [c".into(),
        "---\ntitle: {a: {b: {c".into(),
        "---\ntitle: >\n  folded\n  text\n---\n".into(),
        "---\ntitle: |\n  literal\n---\n".into(),
        "---\ntitle: a\n  wrapped\n   onto\n---\n# x\n".into(),
        "---\ntitle: \"a\n  wrapped\"\n---\n".into(),
        "---\ntitle: 'it''s'\n---\n".into(),
        "---\ntitle: &a x\nother: *a\n---\n".into(),
        "---\n: x\n---\n".into(),
        "---\n:\n---\n".into(),
        "---\n? x\n---\n".into(),
        "---\n- a\n- b\n---\n".into(),
        "---\ntitle:\n  - a\n  - b\ntype:\n- c\n---\n".into(),
        "---\ntitle: a\ntitle: b\n---\n".into(),
        "---\ntitle: \ntype: \nauthor: \n---\n".into(),
        "---\ntitle:    \n---\n".into(),
        "---\nauthor: 0\ntitle: 0\ntype: null\n---\n".into(),
        "---\ntitle: 9223372036854775808\ncreated: 99999-99-99\n---\n".into(),
        "---\ntitle: a # comment\n---\n".into(),
        "---\ntitle: \"a\" trailing\n---\n".into(),
        "---\n\ttitle: a\n---\n".into(),
        "---\ntitle: a\n...\n# x\n".into(),
        format!("---\n{}---\n# x\n", "k: v\n".repeat(20_000)),
        format!("---\ntitle: {}\n---\n", "a".repeat(300_000)),
        format!("---\ntitle: [{}]\n---\n", "a, ".repeat(50_000)),
        format!("---\ntitle: {}\n---\n", "[".repeat(20_000)),
        format!(
            "---\ntitle: {}{}\n---\n",
            "[".repeat(20_000),
            "]".repeat(20_000)
        ),
        format!("---\ntitle: {}\n---\n", "{a: ".repeat(20_000)),
        format!(
            "---\ntitle: {}x{}\n---\n",
            "\"".repeat(9_999),
            "\"".repeat(9_999)
        ),
        "# Only a heading".into(),
        "#".into(),
        "# ".into(),
        "##".into(),
        "## Observations".into(),
        "## Observations\n## Observations\n## Relations\n## Relations\n".into(),
        "## Relations\n- depends_on [[A]]\n## Observations\n- [fact] x #stated\n".into(),
        "- [".into(),
        "- []".into(),
        "- [] ".into(),
        "- [ ]".into(),
        "- [x]".into(),
        "- [-] ".into(),
        "- [a".into(),
        "- [a]".into(),
        "- [a] ".into(),
        "- [a]]".into(),
        "- [[a]]".into(),
        "- [[".into(),
        "- [[]]".into(),
        "- [[#^]]".into(),
        "- [[#^0123456789ab]]".into(),
        "- [[a#^]]".into(),
        "- [[a#^0123456789a]]".into(),
        "- [[a#^0123456789abc]]".into(),
        "- [[a|b]]".into(),
        "- [[a#b|c]]".into(),
        "- [[a]] [[b]]".into(),
        "- x [[".into(),
        "- x [[a".into(),
        "- x [[a]".into(),
        "- depends_on".into(),
        "- depends_on ".into(),
        "- depends_on [[".into(),
        "- depends_on [[]]".into(),
        "- depends_on [[a]] trailing".into(),
        "- 9 [[a]]".into(),
        "- _ [[a]]".into(),
        "- [fact] (by:".into(),
        "- [fact] (by:)".into(),
        "- [fact] (by: )".into(),
        "- [fact] (by:a".into(),
        "- [fact] (by:a)".into(),
        "- [fact] (by:a )".into(),
        "- [fact] (by:a@".into(),
        "- [fact] (by:a@)".into(),
        "- [fact] (by:a@ 2026)".into(),
        "- [fact] (by:a@0123abcd)".into(),
        "- [fact] (by:a@0123abcd 2026".into(),
        "- [fact] (by:a@0123abcd 2026-13-01)".into(),
        "- [fact] (by:a@0123abcd 2026-02-30)".into(),
        "- [fact] (by:a@0123abcd 0000-00-00)".into(),
        "- [fact] (by:a@0123abcd 9999-12-31)".into(),
        "- [fact] (by:a@0123abcd 99999-12-31)".into(),
        "- [fact] (by:a@0123ABCD 2026-11-30)".into(),
        "- [fact] (by:a@0123abcde 2026-11-30)".into(),
        "- [fact] (by:a@0123abc 2026-11-30)".into(),
        "- [fact] (by:a 2026-11-30) (by:b 2026-11-30) (by:c@00000000 2026)".into(),
        "- [fact] @effective:".into(),
        "- [fact] @effective:2026-".into(),
        "- [fact] @effective:2026-00".into(),
        "- [fact] @effective:99999".into(),
        "- [fact] @effective[".into(),
        "- [fact] @effective[,".into(),
        "- [fact] @effective[,)".into(),
        "- [fact] @effective[2026,".into(),
        "- [fact] @effective[2026,)".into(),
        "- [fact] @effective[2026,2025)".into(),
        "- [fact] @effective[2026-02-30,2026-02-31)".into(),
        "- [fact] @effective[9999-12-31,9999-12-31)".into(),
        "- [fact] @effective[0000,0000)".into(),
        "- [fact] @effective[2026,2027) @effective:2028 @effective[2029,)".into(),
        "- [fact] x (".into(),
        "- [fact] x ()".into(),
        "- [fact] x (2026".into(),
        "- [fact] x (2026)".into(),
        "- [fact] x (2026-1)".into(),
        "- [fact] x (9999-12-31)".into(),
        "- [fact] x (0000)".into(),
        "- [fact] x (0000-01-01)".into(),
        "- [fact] x (2026-12-32)".into(),
        "- [fact] x (2024-02-29) (2023-02-29) (1900-02-29) (2000-02-29)".into(),
        "- [fact] src:".into(),
        "- [fact] src:[[".into(),
        "- [fact] src:[[]]".into(),
        "- [fact] src:[[a]] @".into(),
        "- [fact] src:[[a]] @m".into(),
        "- [fact] src:[[a]] @m99999999999999999999999".into(),
        "- [fact] src:[[a]] @m-1".into(),
        "- [fact] src:[[a]] p.".into(),
        "- [fact] src:[[a]] p.99999999999999999999999".into(),
        "- [fact] src:[[a]] @2026-99-99".into(),
        "- [fact] (unsourced".into(),
        "- [fact] (unsourced - owner fiat,".into(),
        "- [fact] (unsourced - owner fiat, )".into(),
        "- [fact] (unsourced - owner fiat, a) (unsourced - owner fiat, b".into(),
        "- [fact] #".into(),
        "- [fact] #stated#inferred#hunch #extracted #Stated".into(),
        "- [fact] code://".into(),
        "- [fact] code://@".into(),
        "- [fact] code://a@".into(),
        "- [fact] code://a@0123456".into(),
        "- [fact] code:///@0123456".into(),
        "- [fact] code://a/b/c@0123456".into(),
        "- [fact] code://a/b/c/@0123456".into(),
        "- [fact] code://a/b/c/d#@0123456".into(),
        "- [fact] code://a/b/c/d#L@0123456".into(),
        "- [fact] code://a/b/c/d#L0@0123456".into(),
        "- [fact] code://a/b/c/d#L1-@0123456".into(),
        "- [fact] code://a/b/c/d#L1-L@0123456".into(),
        "- [fact] code://a/b/c/d#L2-L1@0123456".into(),
        "- [fact] code://a/b/c/d#L99999999999999999999-L99999999999999999999@0123456".into(),
        "- [fact] code://a/b/c/d#L4294967295-L4294967296@0123456".into(),
        "- [fact] code://a/b/c/d#L-1@0123456".into(),
        "- [fact] code://a/b/c/d%@0123456".into(),
        "- [fact] code://a/b/c/d%2@0123456".into(),
        "- [fact] code://a/b/c/d%zz@0123456".into(),
        "- [fact] code://a/b/c/d%00@0123456".into(),
        "- [fact] code://a/b/c/d%ff%fe@0123456".into(),
        "- [fact] code://a/b/c/d%c3@0123456".into(),
        "- [fact] code://a/b/c/d%e2%82@0123456".into(),
        "- [fact] code://a/b/c/d%2523%23@0123456".into(),
        "- [fact] code://a/b/c/d@@@@0123456".into(),
        "- [fact] code://a/b/c/d@0123456@89abcdef".into(),
        "- [fact] code://a/b/c/d#x#y#z@0123456".into(),
        format!("- [fact] code://a/b/c/d@{}", "0".repeat(39)),
        format!("- [fact] code://a/b/c/d@{}", "0".repeat(41)),
        format!("- [fact] code://a/b/c/d@{}", "0".repeat(63)),
        format!("- [fact] code://a/b/c/d@{}", "0".repeat(65)),
        format!("- [fact] code://a/b/c/d@{}", "0".repeat(100_000)),
        format!("- [fact] code://{}@0123456", "a/".repeat(50_000)),
        format!("- [fact] code://{REPO}@{head}"),
        format!("- [fact] code://{REPO}/@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L1@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L0-L0@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L14-L15@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L15-L99@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L99@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#L3-L1@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#PricingClient@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#PricingClient.@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#.price@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs#nothing@{head}"),
        format!("- [fact] code://{REPO}/src@{head}"),
        format!("- [fact] code://{REPO}/src/@{head}"),
        format!("- [fact] code://{REPO}/src/nothing.rs@{head}"),
        format!("- [fact] code://{REPO}/src/lib.rs@{}", &head[..7]),
        format!("- [fact] code://{REPO}/src/lib.rs@{}", &head[..6]),
        format!("- [fact] code://{REPO}/src/lib.rs@{}", "0".repeat(40)),
        format!("- [fact] code://{REPO}x/src/lib.rs@{head}"),
        format!(
            "- [fact] code://{}/src/lib.rs@{head}",
            &REPO[..REPO.len() - 1]
        ),
        "```".into(),
        "```\n".into(),
        "```\n```".into(),
        "````\n```\n- [fact] x\n````\n".into(),
        "~~~\n- [fact] x\n".into(),
        "```\n- [fact] never closed\n## Observations\n- [fact] x #stated\n".into(),
        "> - [fact] quoted\n>> - [fact] more\n".into(),
        "    - [fact] indented four\n\t- [fact] indented tab\n".into(),
        "-[fact] no space\n-  [fact] two spaces\n* [fact] star\n+ [fact] plus\n".into(),
        format!("- [fact] {}\n", "x".repeat(2_000_000)),
        format!("- [fact] {}\n", "[[a]] ".repeat(50_000)),
        format!("- [fact] {}\n", "(by:a 2026) ".repeat(50_000)),
        format!("- [fact] {}\n", "code://a/b/c/d@0123456 ".repeat(20_000)),
        format!("- [{}] x\n", "c".repeat(100_000)),
        format!("- {} [[a]]\n", "r".repeat(100_000)),
        "- [fact] x #stated\n".repeat(60_000),
        "\n".repeat(200_000),
        "- depends_on [[a]]\n".repeat(30_000),
        format!("{}- [fact] deep\n", " ".repeat(100_000)),
        format!("{} x\n", "#".repeat(100_000)),
        format!("{}\n", "[".repeat(100_000)),
        format!("{}\n", "(".repeat(100_000)),
        format!("{}\n", "[[".repeat(50_000)),
        format!("- [fact] {}\n", "(by:".repeat(30_000)),
        format!("- [fact] {}\n", "src:[[".repeat(30_000)),
        format!("- [fact] {}\n", "@effective[".repeat(30_000)),
        note.replace('\n', "\r\n"),
        note.replace('\n', "\r"),
        note.replace('\n', "\n\r"),
        note.replace('\n', "\u{2028}"),
        note.replace('\n', "\u{85}"),
        note.trim_end().to_string(),
        note.replace(' ', "\t"),
        note.replace(' ', "\u{a0}"),
        note.replace(' ', "\u{3000}"),
        note.replace(' ', "  "),
        note.replace("- ", "-"),
        note.to_uppercase(),
        note.to_lowercase(),
        note.replace("alex", "\u{130}"),
        note.replace("Pricing", "\u{1e9e}\u{212a}\u{130}"),
        note.replace("Interview", "e\u{301}\u{c5}A\u{30a}"),
        note.repeat(50),
    ];
    let quick_extras: &[&str] = &[
        "\u{e9}",
        "\u{20ac}",
        "\u{1d4b3}",
        "\u{301}",
        "\u{130}",
        "\r",
    ];
    let mut cuts: Vec<usize> = note.char_indices().map(|(i, _)| i).collect();
    cuts.push(note.len());
    for (n, at) in cuts.iter().enumerate() {
        let (head, tail) = note.split_at(*at);
        if full {
            for extra in TRICKY {
                texts.push(format!("{head}{extra}{tail}"));
            }
            texts.push(head.to_string());
            texts.push(tail.to_string());
        } else if is_parser_boundary(&note, *at) {
            // One character at each boundary, taken in turn, and a cut at every fifth.
            let extra = quick_extras[n % quick_extras.len()];
            texts.push(format!("{head}{extra}{tail}"));
            if n % 5 == 0 {
                texts.push(head.to_string());
            }
        }
    }
    if full {
        texts.extend(replaced(
            &note,
            &["\u{e9}", "\u{1d4b3}", "\u{130}", "\u{0}"],
        ));
        for mark in MARKS {
            texts.extend(inserted("- [fact] a (by:alex 2026-11-30)", &[mark]));
        }
    }
    let mut out: Vec<Vec<u8>> = texts.into_iter().map(String::into_bytes).collect();
    // Bytes that are not UTF-8, and NUL, at a spread of offsets.
    let bytes = note.as_bytes();
    let step = if full { 3 } else { 61 };
    for at in (0..=bytes.len()).step_by(step) {
        for bad in [
            &b"\xff"[..],
            &b"\xc3"[..],
            &b"\xe2\x82"[..],
            &b"\xf0\x9d\x92"[..],
            &b"\xed\xa0\x80"[..],
            &b"\xc0\x80"[..],
            &b"\x00"[..],
        ] {
            let mut v = bytes[..at].to_vec();
            v.extend_from_slice(bad);
            v.extend_from_slice(&bytes[at..]);
            out.push(v);
        }
    }
    out.push(b"\xff\xfe-\x00 \x00[\x00f\x00]\x00".to_vec());
    out.push(vec![0; 4096]);
    out.push(vec![0xff; 4096]);
    out.sort();
    out.dedup();
    out
}

/// Places every hostile note in the vault, indexes the vault, then reads each note,
/// asks for its links, searches the notes and appends to each note.
fn attack_notes(level: u8) {
    let full = level == 2;
    let f = fixture();
    let notes = hostile_notes(&f.head, full);
    // The quick level keeps every ninth note of the medium table.
    let notes = if level == 0 { sample(&notes, 9) } else { notes };
    let dir = f.t.vault().vault_dir().join("fuzz");
    std::fs::create_dir_all(&dir).unwrap();
    for (n, bytes) in notes.iter().enumerate() {
        std::fs::write(dir.join(format!("n{n:05}.md")), bytes).unwrap();
    }
    let mut crashes = Crashes::default();
    let what = || format!("sync of a vault of {} hostile notes", notes.len());
    crashes.guard(&what, || {
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default())
    });
    let mut ctx = holder(&f.t);
    for query in ["Pricing", "fence", "\u{e9}", "todo", "\u{130}"] {
        for extra in [
            json!({}),
            json!({"group_by": "kind"}),
            json!({"group_by": "author"}),
            json!({"kind": ["fact", "decision", "supersedes"]}),
            json!({"since": "2026-01-01", "until": "2026-12-31"}),
            json!({"as_of": "2026-07-01"}),
            json!({"author": {"agent": "alex"}}),
            json!({"mode": "regex", "limit": 200}),
            json!({"verbosity": "detailed", "limit": 200}),
        ] {
            let mut args = json!({"query": query, "scope": ["notes"]});
            for (key, value) in extra.as_object().unwrap() {
                args[key.as_str()] = value.clone();
            }
            crashes.call(&mut ctx, "search", &args);
        }
    }
    crashes.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    for (n, bytes) in notes.iter().enumerate() {
        let name = format!("fuzz/n{n:05}.md");
        crashes.call(&mut ctx, "read", &json!({"note": name}));
        crashes.call(
            &mut ctx,
            "read",
            &json!({"note": name, "lines": [1, 3], "verbosity": "detailed"}),
        );
        crashes.call(
            &mut ctx,
            "read",
            &json!({"note": name, "lines": [2, 2000], "max_lines": 1}),
        );
        crashes.call(
            &mut ctx,
            "links",
            &json!({"note": name, "depth": 2, "verbosity": "detailed"}),
        );
        crashes.call(
            &mut ctx,
            "links",
            &json!({"note": name, "line_id": exograph::util::line_id(&String::from_utf8_lossy(bytes))}),
        );
    }
    // An append makes the server find the note's sections and its last lines, and
    // index the vault again. Every append indexes the whole vault, so the large notes
    // are taken out first and then appended to one at a time.
    let append = |crashes: &mut Crashes, ctx: &mut Ctx, name: &str, bytes: &[u8]| {
        crashes.call(
            ctx,
            "note_append",
            &json!({"note": name, "expected_checksum": exograph::util::note_checksum(bytes),
                "observations": [{"category": "fact", "text": "Appended to a hostile note",
                    "provenance": "stated", "unsourced": "review"}],
                "relations": [{"type": "depends_on", "target": "Interview"}]}),
        );
        crashes.call(ctx, "read", &json!({"note": name}));
    };
    const LARGE: usize = 8 * 1024;
    for (n, bytes) in notes.iter().enumerate() {
        if bytes.len() > LARGE {
            std::fs::remove_file(dir.join(format!("n{n:05}.md"))).unwrap();
        }
    }
    let every = if full { 16 } else { 4 };
    for (n, bytes) in notes.iter().enumerate() {
        if bytes.len() <= LARGE && n % every == 0 {
            append(&mut crashes, &mut ctx, &format!("fuzz/n{n:05}.md"), bytes);
        }
    }
    for (n, bytes) in notes.iter().enumerate() {
        if bytes.len() > LARGE {
            let path = dir.join(format!("n{n:05}.md"));
            std::fs::write(&path, bytes).unwrap();
            append(&mut crashes, &mut ctx, &format!("fuzz/n{n:05}.md"), bytes);
            std::fs::remove_file(&path).unwrap();
        }
    }
    // The vault as the appends left it is indexed once more.
    drop(ctx);
    let what = || "sync of the vault after the appends".to_string();
    crashes.guard(&what, || {
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default())
    });
    let mut ctx = holder(&f.t);
    crashes.call(
        &mut ctx,
        "search",
        &json!({"query": "Appended", "scope": ["notes"], "limit": 200}),
    );
    crashes.call(
        &mut ctx,
        "links",
        &json!({"note": "sources/interview.md", "direction": "in", "limit": 200}),
    );
    crashes.finish("note files");
}

#[test]
#[ignore = "audit P0 evidence, slow: a sample of hostile note files, indexed, read and appended to"]
fn hostile_note_files_are_indexed_read_and_appended_to_quick() {
    attack_notes(0);
}

#[test]
#[ignore = "audit P0 evidence, slow: a few tricky characters at every parser boundary of a note"]
fn hostile_note_files_are_indexed_read_and_appended_to_medium() {
    attack_notes(1);
}

#[test]
#[ignore = "audit P0 evidence, slow: every tricky character at every offset of a note, every cut"]
fn hostile_note_files_are_indexed_read_and_appended_to_full() {
    attack_notes(2);
}

// ---------------------------------------------------------------------------
// Repositories built byte by byte: git data and source files
// ---------------------------------------------------------------------------

/// Runs `git` in `dir`, fed `stdin`: its standard output, or its standard error when it
/// fails. The user's and the system's git configuration are not read.
fn git_in(dir: &Path, args: &[&str], stdin: &[u8]) -> Result<String, String> {
    use std::io::Write;
    use std::process::Stdio;
    let mut child = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_AUTHOR_NAME", "Ada Fixture")
        .env("GIT_AUTHOR_EMAIL", "ada@example.test")
        .env("GIT_COMMITTER_NAME", "Ada Fixture")
        .env("GIT_COMMITTER_EMAIL", "ada@example.test")
        .env("GIT_AUTHOR_DATE", "1700000000 +0000")
        .env("GIT_COMMITTER_DATE", "1700000000 +0000")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    if let Some(mut input) = child.stdin.take() {
        input.write_all(stdin).map_err(|e| e.to_string())?;
    }
    let out = child.wait_with_output().map_err(|e| e.to_string())?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).trim().to_string())
    }
}

/// An empty SHA-1 repository on branch `main` at `dir`.
fn new_repo(dir: &Path) {
    std::fs::create_dir_all(dir).unwrap();
    git_in(
        dir,
        &[
            "init",
            "--quiet",
            "--initial-branch=main",
            "--object-format=sha1",
        ],
        b"",
    )
    .unwrap();
}

/// A path in the C-style quotes `git fast-import` reads: any byte but NUL can be written.
fn quoted(path: &[u8]) -> String {
    let mut out = String::from("\"");
    for b in path {
        match b {
            b'"' => out.push_str("\\\""),
            b'\\' => out.push_str("\\\\"),
            0x20..=0x7e => out.push(char::from(*b)),
            _ => out.push_str(&format!("\\{b:03o}")),
        }
    }
    out.push('"');
    out
}

/// A `git fast-import` stream: blobs, commits on `refs/heads/main` and notes, all bytes.
#[derive(Default)]
struct Stream {
    out: Vec<u8>,
    marks: usize,
}

impl Stream {
    fn data(&mut self, bytes: &[u8]) {
        self.out
            .extend_from_slice(format!("data {}\n", bytes.len()).as_bytes());
        self.out.extend_from_slice(bytes);
        self.out.push(b'\n');
    }

    fn blob(&mut self, bytes: &[u8]) -> usize {
        self.marks += 1;
        self.out
            .extend_from_slice(format!("blob\nmark :{}\n", self.marks).as_bytes());
        self.data(bytes);
        self.marks
    }

    /// A commit by `who` (`Name <email>`, as bytes) that sets each of `files` to a blob.
    fn commit(
        &mut self,
        who: &[u8],
        time: i64,
        message: &[u8],
        files: &[(Vec<u8>, usize)],
    ) -> usize {
        self.marks += 1;
        let mark = self.marks;
        self.out
            .extend_from_slice(format!("commit refs/heads/main\nmark :{mark}\nauthor ").as_bytes());
        self.out.extend_from_slice(who);
        self.out.extend_from_slice(
            format!(" {time} +0000\ncommitter Ada Fixture <ada@example.test> {time} +0000\n")
                .as_bytes(),
        );
        self.data(message);
        for (path, blob) in files {
            self.out
                .extend_from_slice(format!("M 100644 :{blob} {}\n", quoted(path)).as_bytes());
        }
        self.out.push(b'\n');
        mark
    }

    /// One commit on `refs/notes/ai` that attaches each text to its commit.
    fn notes(&mut self, notes: &[(usize, Vec<u8>)]) {
        let blobs: Vec<(usize, usize)> = notes
            .iter()
            .map(|(commit, text)| (*commit, self.blob(text)))
            .collect();
        self.out.extend_from_slice(
            b"commit refs/notes/ai\ncommitter Ada Fixture <ada@example.test> 1800000000 +0000\n",
        );
        self.data(b"Notes");
        for (commit, blob) in blobs {
            self.out
                .extend_from_slice(format!("N :{blob} :{commit}\n").as_bytes());
        }
        self.out.push(b'\n');
    }

    fn import(&self, dir: &Path) -> Result<String, String> {
        git_in(dir, &["fast-import", "--quiet", "--force"], &self.out)
    }
}

/// A root whose config tracks `HEAD` of each repository, with the test person and agent.
fn root_with(dir: &Path, repos: &[(String, std::path::PathBuf)]) -> TestRoot {
    let mut config = CONFIG_HEAD.to_string();
    for (id, path) in repos {
        config.push_str(&format!(
            "\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = [\"HEAD\"]\n",
            path.to_str().unwrap()
        ));
    }
    TestRoot::with_config(dir, &config).in_vault(&format!("person/{PRINCIPAL}"))
}

/// `exograph sync` in a process of its own, so that a crash of any kind (a panic, a
/// stack overflow, a signal) is seen and recorded. The report it printed.
fn sync_in_process(crashes: &mut Crashes, root: &Path, what: &str) -> Value {
    crashes.calls += 1;
    let (out, report) = sync_binary(root);
    if let Some(crash) = crash_of(&out) {
        crashes.panics.push(format!("{what}: {crash}"));
    }
    report
}

/// Every string in `value` that is a full commit id.
fn commit_ids(value: &Value, out: &mut Vec<String>) {
    match value {
        Value::String(s) if s.len() == 40 && s.bytes().all(|b| b.is_ascii_hexdigit()) => {
            out.push(s.clone());
        }
        Value::Array(items) => items.iter().for_each(|v| commit_ids(v, out)),
        Value::Object(map) => map.values().for_each(|v| commit_ids(v, out)),
        _ => {}
    }
}

/// Altered copies of a value the server handed out (a cursor, a checksum, an id), as a
/// client might send it back: cut at every character, characters swapped for tricky
/// ones, case changed, padded.
fn tampered(value: &str, step: usize) -> Vec<String> {
    let mut out = vec![
        value.to_uppercase(),
        value.to_lowercase(),
        format!("{value}{value}"),
        format!(" {value}"),
        format!("{value} "),
        format!("{value}\u{0}"),
        value.chars().rev().collect(),
        value.replace('=', ""),
        value.replace('_', "/").replace('-', "+"),
    ];
    let mut cuts: Vec<String> = Vec::new();
    for (at, _) in value.char_indices().skip(1) {
        cuts.push(value[..at].to_string());
    }
    out.extend(sample(&cuts, step));
    out.extend(sample(
        &replaced(value, &["\u{e9}", "\u{1d4b3}", "0", "_", "-"]),
        step,
    ));
    out.extend(sample(&inserted(value, &["\u{20ac}", "\u{301}"]), step));
    out.sort();
    out.dedup();
    out.retain(|v| v != value);
    out
}

/// The tools a caller points at one repository: every page of the log (each page's
/// cursor also sent back altered), activity in every grouping, blame, pickaxe, reads of
/// commits and files, outlines, the map, searches of commits, diffs and code, status.
fn exercise_repo(
    crashes: &mut Crashes,
    ctx: &mut Ctx,
    repo: &str,
    paths: &[Vec<u8>],
    queries: &[String],
    step: usize,
) -> usize {
    let mut commits = Vec::new();
    let mut cursor: Option<String> = None;
    let mut tampered_once = false;
    for _ in 0..50 {
        let mut args = json!({"op": "log", "repo": [repo], "limit": 200, "verbosity": "detailed"});
        if let Some(c) = &cursor {
            args["cursor"] = json!(c);
        }
        let Some(page) = crashes.call(ctx, "history", &args) else {
            break;
        };
        commit_ids(&page, &mut commits);
        cursor = page
            .get("cursor")
            .and_then(Value::as_str)
            .map(str::to_string);
        let Some(c) = &cursor else { break };
        if !tampered_once {
            tampered_once = true;
            for bad in tampered(c, step) {
                let mut args = args.clone();
                args["cursor"] = json!(bad);
                crashes.call(ctx, "history", &args);
            }
        }
    }
    commits.sort();
    commits.dedup();
    for group in ["repo", "path", "author", "month", "kind"] {
        crashes.call(
            ctx,
            "history",
            &json!({"op": "activity", "repo": [repo], "group_by": group, "limit": 200}),
        );
        crashes.call(
            ctx,
            "search",
            &json!({"query": "a", "repo": [repo], "scope": ["commits", "diffs"], "group_by": if group == "month" { "lang" } else { group }}),
        );
    }
    crashes.call(
        ctx,
        "history",
        &json!({"op": "log", "repo": [repo], "first_parent": true, "since": "1969-01-01", "until": "2100-01-01", "verbosity": "detailed"}),
    );
    for query in queries {
        crashes.call(
            ctx,
            "history",
            &json!({"op": "pickaxe", "repo": [repo], "query": query, "limit": 50}),
        );
        crashes.call(
            ctx,
            "history",
            &json!({"op": "log", "repo": [repo], "author": {"person": query}, "limit": 50}),
        );
        crashes.call(
            ctx,
            "search",
            &json!({"query": query, "repo": [repo], "scope": ["code", "commits", "diffs"], "limit": 50, "verbosity": "detailed"}),
        );
    }
    for commit in commits.iter().step_by(step.max(1)) {
        crashes.call(
            ctx,
            "read",
            &json!({"repo": repo, "commit": commit, "verbosity": "detailed"}),
        );
        crashes.call(
            ctx,
            "history",
            &json!({"op": "log", "repo": [repo], "ref": commit, "limit": 5}),
        );
    }
    for path in paths.iter().step_by(step.max(1)) {
        let path = String::from_utf8_lossy(path).into_owned();
        crashes.call(
            ctx,
            "read",
            &json!({"repo": repo, "path": path, "max_lines": 50}),
        );
        crashes.call(
            ctx,
            "read",
            &json!({"repo": repo, "path": path, "lines": [2, 3]}),
        );
        crashes.call(
            ctx,
            "symbol",
            &json!({"op": "outline", "repo": [repo], "path": path, "limit": 200}),
        );
        crashes.call(
            ctx,
            "history",
            &json!({"op": "blame", "repo": [repo], "path": path}),
        );
        crashes.call(ctx, "links", &json!({"repo": repo, "path": path}));
        if let Some((dir, _)) = path.rsplit_once('/') {
            crashes.call(
                ctx,
                "map",
                &json!({"node": format!("{repo}/{dir}"), "verbosity": "detailed"}),
            );
        }
    }
    crashes.call(ctx, "map", &json!({"node": repo, "verbosity": "detailed"}));
    crashes.call(ctx, "map", &json!({}));
    for op in ["definitions", "references", "callers", "callees"] {
        for name in ["price", "main", "a", "\u{e9}"] {
            crashes.call(
                ctx,
                "symbol",
                &json!({"op": op, "name": name, "repo": [repo], "limit": 200, "verbosity": "detailed"}),
            );
        }
    }
    crashes.call(
        ctx,
        "status",
        &json!({"repo": [repo], "verbosity": "detailed"}),
    );
    commits.len()
}

/// Commit messages: the tricky characters at every place in a message with a subject,
/// a body, an anchor, a wiki link and a trailer block; and messages that are empty, only
/// separators, only trailers, long, not UTF-8 or with NUL.
fn hostile_messages(step: usize) -> Vec<Vec<u8>> {
    const MESSAGE: &str = "Fix [x] (#12): price @a\n\nSee code://example.test/acme/app/src/lib.rs#L1@0123456 and [[Note]].\n\nCo-authored-by: Bo Fixture <bo@example.test>\nAssisted-by: some-tool (some-model)\nSigned-off-by: Ada Fixture <ada@example.test>\n";
    let mut out: Vec<Vec<u8>> = sample(&variants(&[MESSAGE], TRICKY), step)
        .into_iter()
        .map(String::into_bytes)
        .collect();
    for special in [
        "",
        "\n",
        "\n\n\n",
        " ",
        ":",
        ":\n:\n:",
        "---\n",
        "Subject\n\n---\n:::\n: :\n",
        "Subject\n\nCo-authored-by:",
        "Subject\n\nCo-authored-by: ",
        "Subject\n\nCo-authored-by: <>",
        "Subject\n\nCo-authored-by: a <",
        "Subject\n\nCo-authored-by: a <b",
        "Subject\n\nCo-authored-by: <b@c>",
        "Subject\n\nCo-authored-by: a > b <c>",
        "Subject\n\nAssisted-by:",
        "Subject\n\nAssisted-by: (",
        "Subject\n\nAssisted-by: a (b",
        "Subject\n\nAssisted-by: a ()",
        "Subject\n\nAssisted-by: \u{e9} (\u{1d4b3})",
        "Subject\n\nSigned-off-by: \u{130} <\u{212a}@\u{1e9e}>",
        "Subject\n\nKey: value\nKey: value\nKey:value\n Key: continued\n",
        "Subject\r\n\r\nCo-authored-by: Bo <bo@example.test>\r\n",
        "Subject\r\rCo-authored-by: Bo <bo@example.test>\r",
        "Co-authored-by: Bo <bo@example.test>",
        "\n\nCo-authored-by: Bo <bo@example.test>",
    ] {
        out.push(special.as_bytes().to_vec());
    }
    out.push(format!("{}\n", "a".repeat(200_000)).into_bytes());
    out.push("line\n".repeat(50_000).into_bytes());
    out.push(
        format!(
            "Subject\n\n{}",
            "Co-authored-by: Bo <bo@example.test>\n".repeat(5_000)
        )
        .into_bytes(),
    );
    out.push(b"Subject \xff\xfe\n\nCo-authored-by: \xc3 <\xe2\x82@x>\n".to_vec());
    out.push(b"Subject\0with NUL\n\nCo-authored-by: A\0 <a@b>\n".to_vec());
    out
}

/// `Name <email>` of an author, as bytes, with the tricky characters in the name and in
/// the email; and empty, not UTF-8 and long ones.
fn hostile_idents(step: usize) -> Vec<Vec<u8>> {
    let fits = |s: &String| !s.contains(['<', '>', '\n', '\0']);
    let names: Vec<String> = sample(&variants(&["Ada Fixture"], TRICKY_INLINE), step)
        .into_iter()
        .filter(fits)
        .collect();
    let emails: Vec<String> = sample(&variants(&["ada@example.test"], TRICKY_INLINE), step)
        .into_iter()
        .filter(fits)
        .collect();
    let mut out: Vec<Vec<u8>> = Vec::new();
    for (i, name) in names.iter().enumerate() {
        out.push(format!("{name} <{}>", emails[i % emails.len()]).into_bytes());
    }
    for email in &emails {
        out.push(format!("Ada Fixture <{email}>").into_bytes());
    }
    for special in [
        &b"<ada@example.test>"[..],
        b"Ada <>",
        b"Ada Fixture <ADA@EXAMPLE.TEST>",
        b"Ada Fixture <ada@old.example.test>",
        b"\xff\xfe <\xc3@x>",
        b"\xc3\x28 <a@b>",
        b"@ <@>",
        b"a@b <a@b>",
        b"(by:a 2026) <a@b>",
    ] {
        out.push(special.to_vec());
    }
    out.push(format!("{} <a@b>", "\u{20ac}".repeat(10_000)).into_bytes());
    out
}

/// A `.mailmap` of one line per form: the tricky characters in a full mapping line, and
/// lines that are malformed in every way the format allows.
fn hostile_mailmap() -> Vec<u8> {
    let line = "Ada Fixture <ada@example.test> Old Name <ada@old.example.test>";
    let mut lines: Vec<String> = variants(&[line], TRICKY_INLINE);
    for special in [
        "",
        "#",
        "# comment",
        "<",
        ">",
        "<>",
        "<> <>",
        "A",
        "A <",
        "A <b",
        "A <b>",
        "<b>",
        "<b> <c>",
        "A <b> B",
        "A <b> B <",
        "A <b> <c> <d>",
        "  <b@c>  ",
        "\t<b>\t<c>",
        ">a<",
        "A <b> # comment",
        "A <b@c> B <d@e> trailing",
        "\u{130} <\u{130}@x> <\u{69}\u{307}@x>",
        "\u{212a} <k@x> <\u{212a}@x>",
    ] {
        lines.push(special.to_string());
    }
    let mut out = lines.join("\n").into_bytes();
    out.extend_from_slice(b"\n\xff <\xfe@x> <a@b>\r\nA <b>\r\n");
    out
}

/// One repository whose history carries every hostile message, author and note, whose
/// head has a hostile `.mailmap`, and whose tree holds files with hostile names. Synced
/// in a process of its own, then served.
fn attack_git_history(step: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path().join("up/history");
    new_repo(&dir);
    let messages = hostile_messages(step);
    let idents = hostile_idents(step);
    let mut s = Stream::default();
    let lib = s.blob(LIB_RS.as_bytes());
    let mailmap = s.blob(&hostile_mailmap());
    let mut files: Vec<(Vec<u8>, usize)> = vec![
        (b"src/lib.rs".to_vec(), lib),
        (b".mailmap".to_vec(), mailmap),
    ];
    let names = hostile_file_names();
    for (n, name) in names.iter().enumerate() {
        let blob = s.blob(format!("fn f{n}() {{}}\n// {n}\n").as_bytes());
        files.push((name.clone(), blob));
    }
    let first = s.commit(
        b"Ada Fixture <ada@example.test>",
        1_700_000_000,
        b"Start",
        &files,
    );
    let mut commits = vec![first];
    let mut notes = Vec::new();
    for (n, message) in messages.iter().enumerate() {
        let who = &idents[n % idents.len()];
        let log = s.blob(message);
        let mut changed = vec![(b"log.txt".to_vec(), log)];
        if n % 5 == 0 {
            let mut text = LIB_RS.as_bytes().to_vec();
            text.extend_from_slice(b"// ");
            text.extend_from_slice(who);
            text.push(b'\n');
            changed.push((b"src/lib.rs".to_vec(), s.blob(&text)));
        }
        let mark = s.commit(
            who,
            1_700_000_000 + 3_600 * (n as i64 + 1),
            message,
            &changed,
        );
        commits.push(mark);
        if n % 7 == 0 {
            notes.push((mark, message.clone()));
        }
    }
    let note_texts = variants(&["tool: some-tool\nmodel: some-model\n"], TRICKY);
    for (n, mark) in commits.iter().enumerate().step_by(3) {
        notes.push((*mark, note_texts[n % note_texts.len()].clone().into_bytes()));
    }
    notes.sort_by_key(|(mark, _)| *mark);
    notes.dedup_by_key(|(mark, _)| *mark);
    s.notes(&notes);
    s.import(&dir).unwrap();

    let t = root_with(&tmp.path().join("root"), &[(REPO.to_string(), dir.clone())]);
    let mut crashes = Crashes::default();
    let report = sync_in_process(&mut crashes, t.root.dir(), "sync of the hostile history");
    eprintln!(
        "git history: {} commits imported; sync report ok = {}",
        commits.len(),
        report["ok"]
    );
    let mut ctx = holder(&t);
    let mut paths: Vec<Vec<u8>> = names.clone();
    paths.push(b"log.txt".to_vec());
    paths.push(b"src/lib.rs".to_vec());
    paths.push(b".mailmap".to_vec());
    let queries: Vec<String> = sample(&general_strings(), step * 8)
        .into_iter()
        .filter(|q| q.len() < 1_000)
        .chain(TRICKY_INLINE.iter().map(|s| (*s).to_string()))
        .chain(
            [
                "Ada",
                "Old Name",
                "ada@old.example.test",
                "Bo Fixture",
                "some-tool",
            ]
            .map(String::from),
        )
        .collect();
    let served = exercise_repo(&mut crashes, &mut ctx, REPO, &paths, &queries, step);
    eprintln!("git history: the log served {served} distinct commit ids");
    assert!(
        served > commits.len() / 2,
        "the history was indexed: {report}"
    );
    crashes.finish("git history");
}

#[test]
#[ignore = "audit P0 evidence, slow: a sample of hostile commit messages, authors, notes and a mailmap"]
fn hostile_git_history_is_synced_and_served_quick() {
    attack_git_history(200);
}

#[test]
#[ignore = "audit P0 evidence, slow: every tricky character at every place of a commit message and an author"]
fn hostile_git_history_is_synced_and_served_full() {
    attack_git_history(6);
}

/// File names a tree can hold: the tricky characters and the marks in a name, names
/// that are not UTF-8, long, deep, or made only of dots and dashes.
fn hostile_file_names() -> Vec<Vec<u8>> {
    let mut out: Vec<Vec<u8>> = Vec::new();
    for t in TRICKY.iter().filter(|t| **t != "\u{0}") {
        out.push(format!("odd/{t}.rs").into_bytes());
        out.push(format!("odd/a{t}b/c{t}.py").into_bytes());
        out.push(format!("odd/{t}").into_bytes());
    }
    for mark in MARKS.iter().filter(|m| !m.contains('/')) {
        out.push(format!("odd/m{mark}.rs").into_bytes());
        out.push(format!("odd/{mark}x/y.go").into_bytes());
    }
    for name in [
        &b"odd/-"[..],
        b"odd/--output=x",
        b"odd/ -",
        b"odd/.hidden",
        b"odd/..x",
        b"odd/...",
        b"odd/x.",
        b"odd/.rs",
        b"odd/x.RS",
        b"odd/x.tar.GZ",
        b"odd/\xff.rs",
        b"odd/\xc3.rs",
        b"odd/\xe2\x82.rs",
        b"odd/\xed\xa0\x80.rs",
        b"odd/x\\y.rs",
        b"odd/C:x.rs",
        b"odd/x#L1.rs",
        b"odd/x@0123456.rs",
        b"odd/x%2e%2e.rs",
        b"odd/COM1",
        b"odd/x\x01y.rs",
        b"odd/x\x7fy.rs",
    ] {
        out.push(name.to_vec());
    }
    out.push(format!("odd/{}.rs", "a".repeat(250)).into_bytes());
    out.push(format!("odd/{}.rs", "\u{20ac}".repeat(80)).into_bytes());
    out.push(format!("odd/{}x.rs", "d/".repeat(150)).into_bytes());
    out.sort();
    out.dedup();
    out
}

/// A commit object as bytes after its `tree` line: every form of author and committer
/// line, time and zone this code reads, and objects missing parts.
fn hostile_commit_objects(quick: bool) -> Vec<Vec<u8>> {
    let pair = |ident: &str| format!("author {ident}\ncommitter {ident}\n\nm\n");
    let mut out: Vec<String> = Vec::new();
    let times: &[&str] = if quick {
        &[
            "99999999999999999999",
            "-9223372036854775808",
            "253402300800",
            "abc",
        ]
    } else {
        &[
            "0",
            "-1",
            "99999999999999999999",
            "9223372036854775807",
            "9223372036854775808",
            "-9223372036854775808",
            "-9223372036854775809",
            "18446744073709551615",
            "253402300799",
            "253402300800",
            "-62135596801",
            "",
            "abc",
            "1700000000.5",
            "+1700000000",
        ]
    };
    for time in times {
        out.push(pair(&format!("A <a@example.test> {time} +0000")));
    }
    let zones: &[&str] = if quick {
        &["+9999", "", "+\u{e9}"]
    } else {
        &[
            "+9999",
            "-9999",
            "+2400",
            "-0000",
            "+0",
            "",
            "Z",
            "+00000000000",
            "+1360",
            "+\u{e9}",
        ]
    };
    for zone in zones {
        out.push(pair(&format!("A <a@example.test> 1700000000 {zone}")));
    }
    let idents: &[&str] = if quick {
        &[
            "A a@b> 1 +0000",
            "A <<a@b>> 1 +0000",
            "\u{e9}\u{20ac}\u{1d4b3} <\u{130}@\u{212a}> 1 +0000",
        ]
    } else {
        &[
            "",
            " ",
            "A",
            "<a@b>",
            "A <a@b",
            "A a@b> 1 +0000",
            "A <a@b> <c@d> 1 +0000",
            "A<a@b>1 +0000",
            "A <<a@b>> 1 +0000",
            "A > <a@b> 1 +0000",
            "A <a@b>    1    +0000",
            "A <a@b> 1 +0000 extra",
            "\u{e9}\u{20ac}\u{1d4b3} <\u{130}@\u{212a}> 1 +0000",
        ]
    };
    for ident in idents {
        out.push(pair(ident));
    }
    if !quick {
        let ok = "A <a@example.test> 1700000000 +0000";
        out.push(format!("committer {ok}\n\nno author\n"));
        out.push(format!("author {ok}\n\nno committer\n"));
        out.push(format!(
            "author {ok}\nauthor {ok}\ncommitter {ok}\n\ntwo authors\n"
        ));
        out.push(format!("author {ok}\ncommitter {ok}\n"));
        out.push(format!("author {ok}\ncommitter {ok}"));
        out.push(format!(
            "author {ok}\ncommitter {ok}\nencoding x-unknown\n\nm\n"
        ));
        out.push(format!(
            "author {ok}\ncommitter {ok}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n -----END PGP SIGNATURE-----\n\nm\n"
        ));
        out.push(format!("author {ok}\r\ncommitter {ok}\r\n\r\nm\r\n"));
    }
    let mut bytes: Vec<Vec<u8>> = out.into_iter().map(String::into_bytes).collect();
    let ok = b"A <a@example.test> 1700000000 +0000";
    let mut latin1 = b"author ".to_vec();
    latin1.extend_from_slice(ok);
    latin1.extend_from_slice(b"\ncommitter ");
    latin1.extend_from_slice(ok);
    latin1.extend_from_slice(b"\nencoding ISO-8859-1\n\ncaf\xe9 \xff\0\n");
    bytes.push(latin1);
    bytes.push(
        b"author A\0B <a\xff@b> 1 +0000\ncommitter A\0B <a\xff@b> 1 +0000\n\n\xc3\n".to_vec(),
    );
    bytes
}

/// Each hostile commit object as the parent of an ordinary commit at the head of a
/// repository of its own, all in one root, synced in a process of its own, then served.
fn attack_commit_objects(quick: bool) {
    let tmp = tempfile::tempdir().unwrap();
    let cases = hostile_commit_objects(quick);
    let mut repos = Vec::new();
    let mut made = 0;
    for (n, case) in cases.iter().enumerate() {
        let dir = tmp.path().join(format!("up/c{n:03}"));
        new_repo(&dir);
        let built = (|| -> Result<(), String> {
            let blob = git_in(&dir, &["hash-object", "-w", "--stdin"], b"x\n")?;
            let tree = git_in(
                &dir,
                &["mktree"],
                format!("100644 blob {blob}\tf.txt\n").as_bytes(),
            )?;
            let mut body = format!("tree {tree}\n").into_bytes();
            body.extend_from_slice(case);
            let hostile = git_in(
                &dir,
                &[
                    "hash-object",
                    "-t",
                    "commit",
                    "-w",
                    "--literally",
                    "--stdin",
                ],
                &body,
            )?;
            let top = format!(
                "tree {tree}\nparent {hostile}\nauthor A <a@example.test> 1700003600 +0000\ncommitter A <a@example.test> 1700003600 +0000\n\nOn top\n"
            );
            let top = git_in(
                &dir,
                &["hash-object", "-t", "commit", "-w", "--stdin"],
                top.as_bytes(),
            )?;
            git_in(&dir, &["update-ref", "refs/heads/main", &top], b"")?;
            Ok(())
        })();
        match built {
            Ok(()) => {
                made += 1;
                repos.push((format!("example.test/acme/c{n:03}"), dir));
            }
            Err(e) => eprintln!("commit object {n}: git would not build it: {e}"),
        }
    }
    let t = root_with(&tmp.path().join("root"), &repos);
    let mut crashes = Crashes::default();
    let report = sync_in_process(
        &mut crashes,
        t.root.dir(),
        "sync of the hostile commit objects",
    );
    let failed = report["repos"]
        .as_array()
        .map(|r| r.iter().filter(|r| !r["error"].is_null()).count())
        .unwrap_or(0);
    eprintln!(
        "commit objects: {} cases, {made} repositories built, {failed} of them refused by the sync with an error",
        cases.len()
    );
    let mut ctx = holder(&t);
    let queries = vec!["m".to_string(), "A".to_string(), "\u{e9}".to_string()];
    for (id, _) in &repos {
        exercise_repo(
            &mut crashes,
            &mut ctx,
            id,
            &[b"f.txt".to_vec()],
            &queries,
            1,
        );
    }
    crashes.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    crashes.finish("commit objects");
}

#[test]
#[ignore = "audit P0 evidence, slow: a few malformed commit objects, one repository each"]
fn hostile_commit_objects_are_synced_and_served_quick() {
    attack_commit_objects(true);
}

#[test]
#[ignore = "audit P0 evidence, slow: every malformed author line, time and zone in a repository of its own"]
fn hostile_commit_objects_are_synced_and_served_full() {
    attack_commit_objects(false);
}

// ---------------------------------------------------------------------------
// Source files and manifests in a mirrored repository
// ---------------------------------------------------------------------------

/// A small program per supported extension, with definitions, calls and comments.
const PROGRAMS: &[(&str, &str)] = &[
    (
        "rs",
        "/// Doc.\npub struct S { a: u32 }\nimpl S {\n    pub fn price(&self, o: u32) -> u32 { round(o) + 1 }\n}\nfn round(x: u32) -> u32 { x }\nmacro_rules! m { () => {} }\n",
    ),
    (
        "py",
        "\"\"\"Doc.\"\"\"\nimport os\n\nclass Report:\n    def price(self, o):\n        return round(o) + 1\n\ndef round(x):\n    return x\n",
    ),
    (
        "js",
        "// Doc.\nexport class Report {\n  price(o) { return round(o) + 1; }\n}\nfunction round(x) { return x; }\nconst f = () => `t${round(1)}`;\n",
    ),
    (
        "ts",
        "export interface P { a: number }\nexport function price(o: number): number {\n  return round(o) + 1;\n}\nfunction round<T>(x: T): T { return x; }\n",
    ),
    (
        "tsx",
        "export function View(p: { a: string }) {\n  return <div className=\"a\">{p.a}</div>;\n}\n",
    ),
    (
        "go",
        "package main\n\n// Price is.\nfunc price(o int) int {\n\treturn round(o) + 1\n}\n\nfunc round(x int) int { return x }\n\ntype S struct{ A int }\n",
    ),
    (
        "java",
        "package a;\n/** Doc. */\npublic class Report {\n  int price(int o) { return round(o) + 1; }\n  static int round(int x) { return x; }\n}\n",
    ),
    (
        "c",
        "#include <stdio.h>\n/* Doc. */\nstatic int round_(int x) { return x; }\nint price(int o) { return round_(o) + 1; }\n#define M(x) (x)\n",
    ),
    (
        "h",
        "#ifndef A_H\n#define A_H\nint price(int o);\nstruct s { int a; };\n#endif\n",
    ),
    (
        "cpp",
        "namespace a {\ntemplate <typename T> T round(T x) { return x; }\nclass R { public: int price(int o) { return round(o) + 1; } };\n}\n",
    ),
    (
        "cs",
        "namespace A {\n  /// <summary>Doc.</summary>\n  public class Report {\n    int Price(int o) => Round(o) + 1;\n    static int Round(int x) { return x; }\n  }\n}\n",
    ),
    (
        "rb",
        "# Doc.\nmodule A\n  class Report\n    def price(o)\n      round(o) + 1\n    end\n  end\nend\ndef round(x) = x\n",
    ),
];

/// A manifest per format this code reads, by file name.
const MANIFESTS: &[(&str, &str)] = &[
    (
        "Cargo.toml",
        "[package]\nname = \"app\"\nversion = \"0.1.0\"\n\n[dependencies]\nserde = \"1\"\ntokio = { version = \"1\", features = [\"rt\"] }\n\n[dev-dependencies]\ntempfile = \"3\"\n",
    ),
    (
        "package.json",
        "{\"name\": \"app\", \"version\": \"1.0.0\", \"dependencies\": {\"left-pad\": \"^1.0.0\"}, \"devDependencies\": {\"jest\": \"29\"}}\n",
    ),
    (
        "pyproject.toml",
        "[project]\nname = \"app\"\ndependencies = [\"requests>=2\", \"numpy\"]\n\n[tool.poetry.dependencies]\npython = \"^3.11\"\n",
    ),
    (
        "setup.cfg",
        "[metadata]\nname = app\n\n[options]\ninstall_requires =\n    requests>=2\n    numpy\n",
    ),
    (
        "go.mod",
        "module example.test/app\n\ngo 1.22\n\nrequire (\n\tgithub.com/a/b v1.2.3\n\tgolang.org/x/c v0.1.0 // indirect\n)\n\nreplace github.com/a/b => ../b\n",
    ),
    (
        "pom.xml",
        "<project><groupId>a</groupId><artifactId>app</artifactId><dependencies><dependency><groupId>org.x</groupId><artifactId>y</artifactId><version>1</version></dependency></dependencies></project>\n",
    ),
    (
        "Gemfile",
        "source \"https://rubygems.org\"\ngem \"rails\", \"~> 7.0\"\ngem 'rake'\n",
    ),
    (
        "a.csproj",
        "<Project Sdk=\"Microsoft.NET.Sdk\"><ItemGroup><PackageReference Include=\"Newtonsoft.Json\" Version=\"13.0.1\" /></ItemGroup></Project>\n",
    ),
    (
        "x.gemspec",
        "Gem::Specification.new do |s|\n  s.name = \"x\"\n  s.add_dependency \"rack\", \">= 2\"\n  s.add_development_dependency 'rspec'\nend\n",
    ),
    (
        "requirements.txt",
        "requests>=2.0\nnumpy==1.26 ; python_version > \"3.8\"\n-r other.txt\n# comment\ngit+https://example.test/a.git#egg=a\n",
    ),
];

/// Hostile forms of `text`: empty, only a BOM, cut at character boundaries, tricky
/// characters put in at boundaries, line ends changed, deeply nested, long, many lines,
/// not UTF-8, NUL.
fn hostile_sources(text: &str, step: usize) -> Vec<Vec<u8>> {
    // The quick table keeps the shapes and shrinks the sizes.
    let size = |n: usize| if step >= 60 { n / 20 } else { n };
    let mut out: Vec<Vec<u8>> = vec![
        Vec::new(),
        b"\xef\xbb\xbf".to_vec(),
        format!("\u{feff}{text}").into_bytes(),
        text.replace('\n', "\r\n").into_bytes(),
        text.replace('\n', "\r").into_bytes(),
        text.trim_end().as_bytes().to_vec(),
        b"\n\n\n".to_vec(),
        b"   \t ".to_vec(),
    ];
    let cuts: Vec<String> = text
        .char_indices()
        .skip(1)
        .map(|(at, _)| text[..at].to_string())
        .collect();
    out.extend(sample(&cuts, step).into_iter().map(String::into_bytes));
    let extras: &[&str] = &[
        "\u{e9}",
        "\u{20ac}",
        "\u{1d4b3}",
        "e\u{301}",
        "\u{130}",
        "\u{feff}",
        "\r",
        "\u{0}",
    ];
    out.extend(
        sample(&inserted(text, extras), step * 4)
            .into_iter()
            .map(String::into_bytes),
    );
    out.extend(
        sample(&replaced(text, &["\u{1d4b3}", "\u{212a}"]), step * 4)
            .into_iter()
            .map(String::into_bytes),
    );
    for open in [
        "{",
        "(",
        "[",
        "<",
        "\"",
        "/*",
        "#if 1\n",
        "begin\n",
        "def a():\n ",
    ] {
        out.push(format!("{text}{}", open.repeat(size(20_000))).into_bytes());
    }
    out.push(format!("{}{}", "{".repeat(size(5_000)), "}".repeat(size(5_000))).into_bytes());
    out.push(format!("{}{}", "(".repeat(size(5_000)), ")".repeat(size(5_000))).into_bytes());
    out.push(format!("{}{}", "[".repeat(size(5_000)), "]".repeat(size(5_000))).into_bytes());
    out.push(format!("x = \"{}\"\n{text}", "a".repeat(size(1_000_000))).into_bytes());
    out.push(text.repeat(size(2_000)).into_bytes());
    out.push("a\n".repeat(size(200_000)).into_bytes());
    let mut latin1 = text.as_bytes().to_vec();
    latin1.extend_from_slice(b"\n// caf\xe9 \xff\xfe\n");
    out.push(latin1);
    let mut utf16 = vec![0xff, 0xfe];
    for unit in text.encode_utf16() {
        utf16.extend_from_slice(&unit.to_le_bytes());
    }
    out.push(utf16);
    let mut nul = text.as_bytes().to_vec();
    nul.insert(nul.len() / 2, 0);
    out.push(nul);
    out
}

/// Manifests with the wrong types and shapes, per format.
fn wrong_manifests(name: &str) -> Vec<&'static str> {
    match name {
        "Cargo.toml" => vec![
            "dependencies = 5\n",
            "[dependencies]\nserde = 5\n",
            "[dependencies]\nserde = { version = [1] }\n",
            "[dependencies]\nserde = []\n",
            "[dependencies]\n\"\" = \"1\"\n",
            "[dependencies.serde]\n[dependencies.serde.version]\n",
            "[target.'cfg(unix)'.dependencies]\nlibc = \"0.2\"\n[target.x]\ndependencies = 1\n",
            "[workspace]\nmembers = 5\n[workspace.dependencies]\na = { workspace = true }\n",
            "[package\nname = \"x\"\n",
            "[[dependencies]]\na = 1\n",
        ],
        "package.json" => vec![
            "[]",
            "\"str\"",
            "null",
            "5",
            "{\"dependencies\": []}",
            "{\"dependencies\": {\"a\": 5}}",
            "{\"dependencies\": {\"\": \"\"}}",
            "{\"dependencies\": null, \"devDependencies\": \"x\"}",
            "{\"dependencies\": {\"a\": {\"b\": \"c\"}}}",
            "{\"name\": \"a\", \"name\": \"b\"}",
            "{\"dependencies\": {\"a\": \"1\"",
        ],
        "pyproject.toml" => vec![
            "[project]\ndependencies = \"requests\"\n",
            "[project]\ndependencies = [1, 2]\n",
            "[project]\ndependencies = [[\"a\"]]\n",
            "project = 5\n",
            "[project.optional-dependencies]\nx = 5\n",
            "[tool.poetry.dependencies]\nrequests = 5\n",
        ],
        "setup.cfg" => vec![
            "[options]\ninstall_requires",
            "[options]\ninstall_requires =",
            "install_requires = a\n",
            "[options\ninstall_requires = a\n",
            "[options]\ninstall_requires = \n  \n  ;\n  #\n",
        ],
        "go.mod" => vec![
            "require",
            "require (",
            "require )",
            "require (\n\tgithub.com/a/b\n",
            "require github.com/a/b",
            "module\nrequire ( ) ( )\n",
            "require \"github.com/a/b\" \"v1\"\n",
            "replace => \n",
        ],
        "pom.xml" => vec![
            "<project>",
            "<project><dependencies><dependency>",
            "<dependency><artifactId></artifactId></dependency>",
            "<project><dependencies><dependency><groupId>a<groupId>b</groupId></groupId></dependency></dependencies></project>",
            "<!-- <dependency><artifactId>x</artifactId></dependency>",
            "<![CDATA[<dependency>]]>",
        ],
        "Gemfile" | "x.gemspec" => vec![
            "gem",
            "gem \"",
            "gem '",
            "gem \"a\", \"",
            "s.add_dependency",
            "s.add_dependency \"",
            "gem %q{a}\n",
        ],
        "a.csproj" => vec![
            "<PackageReference",
            "<PackageReference Include=",
            "<PackageReference Include=\"",
            "<PackageReference Include=\"a\" Version=\"",
            "<PackageReference Version=\"1\" />",
        ],
        _ => vec![
            "-r",
            "-e",
            "==",
            ">=",
            "a[",
            "a[b",
            "a @",
            "a @ ",
            "a ; ",
            "\\\n",
            "a==1 \\\n",
        ],
    }
}

/// One commit holding every hostile source file and manifest, synced in a process of its
/// own (a stack overflow in a parser would end that process), then served.
fn attack_sources(step: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path().join("up/sources");
    new_repo(&dir);
    let mut s = Stream::default();
    let mut files: Vec<(Vec<u8>, usize)> = Vec::new();
    for (ext, program) in PROGRAMS {
        for (n, text) in hostile_sources(program, step).iter().enumerate() {
            let blob = s.blob(text);
            files.push((format!("l/{ext}/f{n:04}.{ext}").into_bytes(), blob));
        }
    }
    // Files that are typed by their name or by a `#!` line.
    let shebangs: Vec<String> = [
        "#!",
        "#!\n",
        "#!/usr/bin/env",
        "#!/usr/bin/env -S",
        "#!/usr/bin/env -S python3 -u\nimport os\n",
        "#!/usr/bin/env VAR=1 node\nlet a = 1;\n",
        "#!/usr/bin/ruby3.3\nputs 1\n",
        "#!python\u{e9}\n",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .chain([
        format!("#!/usr/bin/env {}python\n", "a".repeat(250)),
        format!("#!/{}\u{e9}python\n", "a".repeat(253)),
        format!("#!/{}\u{1d4b3}\n", "a".repeat(252)),
    ])
    .collect();
    for (n, text) in shebangs.iter().enumerate() {
        let blob = s.blob(text.as_bytes());
        files.push((format!("bin/tool{n}").into_bytes(), blob));
    }
    let blob = s.blob(b"#!\xff\xfe\n");
    files.push((b"bin/bad".to_vec(), blob));
    for (name, manifest) in MANIFESTS {
        let mut texts = hostile_sources(manifest, step);
        texts.extend(wrong_manifests(name).iter().map(|t| t.as_bytes().to_vec()));
        for (n, text) in texts.iter().enumerate() {
            let blob = s.blob(text);
            files.push((format!("m/{n:04}/{name}").into_bytes(), blob));
        }
    }
    s.commit(
        b"Ada Fixture <ada@example.test>",
        1_700_000_000,
        b"Sources",
        &files,
    );
    s.import(&dir).unwrap();

    let t = root_with(&tmp.path().join("root"), &[(REPO.to_string(), dir.clone())]);
    let mut crashes = Crashes::default();
    let report = sync_in_process(&mut crashes, t.root.dir(), "sync of the hostile sources");
    eprintln!(
        "sources: {} files; sync report ok = {}",
        files.len(),
        report["ok"]
    );
    let mut ctx = holder(&t);
    let paths: Vec<Vec<u8>> = files.iter().map(|(p, _)| p.clone()).collect();
    let queries = vec![
        "price".to_string(),
        "round".to_string(),
        "\u{e9}".to_string(),
    ];
    let stride = if step >= 60 { 11 } else { 1 };
    exercise_repo(&mut crashes, &mut ctx, REPO, &paths, &queries, stride);
    for (ext, _) in PROGRAMS {
        crashes.call(
            &mut ctx,
            "map",
            &json!({"node": format!("{REPO}/l/{ext}"), "verbosity": "detailed"}),
        );
        crashes.call(
            &mut ctx,
            "symbol",
            &json!({"op": "definitions", "name": "price", "path": format!("l/{ext}/**"), "limit": 200}),
        );
    }
    crashes.call(
        &mut ctx,
        "map",
        &json!({"node": format!("{REPO}/m"), "verbosity": "detailed", "budget_tokens": 100000}),
    );
    assert_eq!(
        report["ok"],
        json!(true),
        "the sources were indexed: {report}"
    );
    crashes.finish("source files");
}

#[test]
#[ignore = "audit P0 evidence, slow: every language and manifest, truncated, nested, not UTF-8 (50 MB; its sync did not finish in 30 minutes on a debug build)"]
fn hostile_source_files_are_synced_and_served_full() {
    attack_sources(3);
}

#[test]
#[ignore = "audit P0 evidence, slow: a sample of hostile source files and manifests"]
fn hostile_source_files_are_synced_and_served_quick() {
    attack_sources(60);
}

// ---------------------------------------------------------------------------
// exograph.toml
// ---------------------------------------------------------------------------

/// A config that uses every key of schema 2. The repository has no `id`, so its id is
/// derived from the url.
const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[index]\nmax_text_bytes = 1000000\n\n[fetch]\npoll_seconds = 60\n\n[hosted]\ncommit_seconds = 30\n\n[people.alex]\nteams = [\"platform\"]\n\n[agents.test-agent]\nowner = \"person:alex\"\nteams = [\"platform\"]\nceiling = [\"org\", \"team\", \"person\", \"agent\"]\nmodel = \"provider/model\"\nharness = \"some-harness\"\nkind = \"ai\"\n\n[legacy]\nbo = \"human\"\n\n[[repo]]\nurl = \"https://example.test/acme/app.git\"\nrefs = [\"HEAD\", \"refs/heads/main\"]\n";

/// A string as a TOML basic string.
fn toml_string(s: &str) -> String {
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            c if (c as u32) < 0x20 || c == '\u{7f}' => {
                out.push_str(&format!("\\u{:04X}", c as u32))
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Hostile configs: the tricky characters at every place of [`CONFIG`], every quoted
/// value and every number replaced by hostile ones, and urls, names and owners of every
/// odd shape.
fn hostile_configs(step: usize) -> Vec<String> {
    let mut out: Vec<String> = vec![
        String::new(),
        "\u{feff}".into(),
        format!("\u{feff}{CONFIG}"),
        CONFIG.replace('\n', "\r\n"),
        CONFIG.replace('\n', "\r"),
        CONFIG.replace("schema = 2", "schema = 1"),
        CONFIG.replace("schema = 2", "schema = -1"),
        CONFIG.replace("schema = 2", "schema = 99999999999999999999"),
        CONFIG.replace("schema = 2", "schema = \"2\""),
        CONFIG.replace("schema = 2", "schema = 2.0"),
        CONFIG.replace("schema = 2\n", ""),
        format!("{CONFIG}{CONFIG}"),
        format!("{CONFIG}\n[[repo]]\nurl = \"https://example.test/acme/app.git\"\n"),
        format!(
            "{CONFIG}\n[agents.{}]\nowner = \"person:alex\"\n",
            "a".repeat(10_000)
        ),
        format!(
            "{CONFIG}\n{}",
            "[[repo]]\nurl = \"https://example.test/a/b\"\nid = \"x\"\n".repeat(3)
        ),
    ];
    out.extend(sample(&variants(&[CONFIG], TRICKY), step));
    let strings = sample(&general_strings(), step / 2 + 1);
    let quoted: Vec<&str> = CONFIG.split('"').skip(1).step_by(2).collect();
    for value in &quoted {
        for s in &strings {
            if s.len() < 5_000 {
                out.push(CONFIG.replacen(&format!("\"{value}\""), &toml_string(s), 1));
            }
        }
    }
    for number in ["1000000", "60", "30"] {
        for n in [
            "0",
            "-1",
            "18446744073709551615",
            "18446744073709551616",
            "9223372036854775808",
            "1e400",
            "nan",
            "inf",
            "\"5\"",
            "[]",
        ] {
            out.push(CONFIG.replacen(&format!("= {number}\n"), &format!("= {n}\n"), 1));
        }
    }
    for url in [
        "",
        " ",
        "/",
        "//",
        "https://",
        "https:///",
        "https://@/",
        "https://[::1/a",
        "https://[",
        "https://h:99999999999/a/b",
        "git@",
        "git@:",
        ":",
        "h:",
        "file://",
        "file:///",
        "file://localhost",
        "a b",
        "https://example.test/acme/app.git.git",
        "https://example.test/../../..",
        "https://example.test/./.",
        "https://\u{130}.test/\u{212a}/\u{1e9e}",
        "https://example.test/a\u{301}/b",
        "\u{feff}https://example.test/a/b",
        "https://example.test/a/b\n",
        "-c core.sshCommand=x",
        "--upload-pack=x",
    ] {
        out.push(CONFIG.replacen(
            "\"https://example.test/acme/app.git\"",
            &toml_string(url),
            1,
        ));
    }
    for owner in [
        "",
        ":",
        "person:",
        "team:",
        "agent:alex",
        "person:ALEX",
        "person:\u{130}",
        "team:platform",
        "person:alex > agent:x",
        "x:y:z",
    ] {
        out.push(CONFIG.replacen("\"person:alex\"", &toml_string(owner), 1));
    }
    for name in [
        "",
        "-",
        "A",
        "\u{e9}",
        "\u{130}",
        "a.b",
        "a b",
        "a/b",
        "a:b",
        "a>b",
        "0",
        &"a".repeat(300),
    ] {
        out.push(CONFIG.replacen(
            "[people.alex]",
            &format!("[people.{}]", toml_string(name)),
            1,
        ));
        out.push(CONFIG.replacen(
            "[agents.test-agent]",
            &format!("[agents.{}]", toml_string(name)),
            1,
        ));
        out.push(CONFIG.replace("\"platform\"", &toml_string(name)));
    }
    out.sort();
    out.dedup();
    out
}

/// Every hostile config is read by `Root::open`; the ones that open serve a session.
/// A sample also goes through the binary, `exograph call` and `exograph sync`.
fn attack_configs(step: usize, binary_every: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path().join("root");
    std::fs::create_dir_all(dir.join("vaults/org")).unwrap();
    std::fs::create_dir_all(dir.join("vaults/person/alex")).unwrap();
    let configs = hostile_configs(step);
    let mut crashes = Crashes::default();
    let mut opened = 0;
    for (n, config) in configs.iter().enumerate() {
        std::fs::write(dir.join("exograph.toml"), config).unwrap();
        let what = || format!("Root::open of {config:?}");
        let Some(root) = crashes.guard(&what, || Root::open(&dir)) else {
            continue;
        };
        let Ok(root) = root else { continue };
        opened += 1;
        for who in [Some(AGENT.to_string()), Some(PRINCIPAL.to_string()), None] {
            let what = || format!("open a session as {who:?} on {config:?}");
            let who2 = who.clone();
            let root2 = root.clone();
            if let Some(Ok(mut ctx)) = crashes.guard(&what, || testkit::open(root2, who2, false)) {
                crashes.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
                crashes.call(&mut ctx, "map", &json!({}));
                crashes.call(&mut ctx, "search", &json!({"query": "a"}));
            }
        }
        if n % binary_every == 0 {
            for args in [
                vec![
                    "call",
                    "--root",
                    dir.to_str().unwrap(),
                    "--as",
                    "agent:test-agent",
                    "--for",
                    "person:alex",
                    "status",
                    "{}",
                ],
                vec!["call", "--root", dir.to_str().unwrap(), "status", "{}"],
                vec!["sync", "--root", dir.to_str().unwrap(), "--no-fetch"],
                vec!["credential", "list", "--root", dir.to_str().unwrap()],
            ] {
                crashes.calls += 1;
                let out = exograph(&args);
                if let Some(crash) = crash_of(&out) {
                    crashes
                        .panics
                        .push(format!("{args:?} on {config:?}: {crash}"));
                }
            }
        }
    }
    eprintln!(
        "configs: {} hostile configs, {opened} of them opened",
        configs.len()
    );
    crashes.finish("exograph.toml");
}

#[test]
#[ignore = "audit P0 evidence, slow: a sample of hostile exograph.toml files"]
fn hostile_configs_are_read_quick() {
    attack_configs(40, 40);
}

#[test]
#[ignore = "audit P0 evidence, slow: every tricky character at every place of exograph.toml"]
fn hostile_configs_are_read_full() {
    attack_configs(1, 25);
}

// ---------------------------------------------------------------------------
// Credentials: tokens a client presents, files in credentials/
// ---------------------------------------------------------------------------

/// The fields of a credential file, as JSON, with one field replaced.
fn credential_file(id: &str, field: &str, value: Value) -> String {
    let mut stored = json!({
        "v": 1,
        "id": id,
        "chain": "agent:test-agent > agent:test-agent",
        "created": "2026-11-30T22:14:05Z",
        "token_sha256": "0".repeat(64),
    });
    stored["chain"] = json!(format!("person:{PRINCIPAL} > agent:{AGENT}"));
    if value.is_null() {
        if let Some(map) = stored.as_object_mut() {
            map.remove(field);
        }
    } else {
        stored[field] = value;
    }
    stored.to_string()
}

/// RFC 3339 times as a credential file holds them: valid, impossible, out of range, and
/// with multi-byte characters at the byte offsets the parser reads.
fn hostile_times() -> Vec<String> {
    let mut out: Vec<String> = [
        "2026-11-30T22:14:05Z",
        "2026-11-30T22:14:05.123456789Z",
        "2026-11-30T22:14:05+14:00",
        "2026-11-30T22:14:05-23:59",
        "2026-11-30t22:14:05z",
        "2026-11-30T22:14:60Z",
        "2026-11-30T24:00:00Z",
        "2026-02-30T00:00:00Z",
        "0000-01-01T00:00:00Z",
        "9999-12-31T23:59:59Z",
        "99999-12-31T23:59:59Z",
        "2026-11-30T22:14:05.Z",
        "2026-11-30T22:14:05.",
        "2026-11-30T22:14:05+99:99",
        "2026-11-30T22:14:05+0000",
        "2026-11-30T22:14:05",
        "2026-11-30",
        "",
        "Z",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .collect();
    let base = "2026-11-30T22:14:05Z";
    out.extend(replaced(
        base,
        &["\u{e9}", "\u{20ac}", "\u{1d4b3}", "\u{0}"],
    ));
    out.extend(inserted(base, &["\u{e9}", "\u{1d4b3}"]));
    out.extend(truncated(base));
    out
}

#[test]
#[ignore = "audit P0 evidence, slow: hostile tokens and credential files"]
fn hostile_tokens_and_credential_files_are_refused() {
    use exograph::access::credential;
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root_dir = t.root.dir().to_path_buf();
    let chain =
        exograph::access::Chain::parse(&format!("person:{PRINCIPAL} > agent:{AGENT}")).unwrap();
    let now = exograph::util::now_unix();
    let issued = credential::issue(&t.root, chain, None, now).unwrap();
    let token = issued.token.clone();
    let id = issued.credential.id.clone();
    let mut crashes = Crashes::default();

    // Tokens a client presents.
    let mut tokens = tampered(&token, 1);
    tokens.extend(general_strings().into_iter().filter(|s| s.len() < 10_000));
    for extra in TRICKY {
        tokens.push(format!("exg_{id}_{extra}"));
        tokens.push(format!("exg_{extra}_{}", "0".repeat(64)));
        tokens.push(format!("exg{extra}{id}_{}", "0".repeat(64)));
    }
    for t in [
        "exg_",
        "exg__",
        "exg___",
        &format!("exg_{id}"),
        &format!("exg_{id}_"),
    ] {
        tokens.push(t.to_string());
    }
    for bad in &tokens {
        let what = || format!("authenticate {bad:?}");
        if let Some(Some(c)) =
            crashes.guard(&what, || credential::authenticate(&root_dir, bad, now))
        {
            panic!("a tampered token {bad:?} authenticated as {}", c.id);
        }
    }
    let what = || "authenticate the issued token".to_string();
    assert!(
        crashes
            .guard(&what, || credential::authenticate(&root_dir, &token, now))
            .flatten()
            .is_some()
    );

    // Files in credentials/ that hold every hostile value of every field.
    let dir = credential::credentials_dir(&root_dir);
    let mut files: Vec<String> = Vec::new();
    for time in hostile_times() {
        for field in ["created", "expires", "revoked"] {
            files.push(credential_file("0123456789ab", field, json!(time)));
        }
    }
    for chain in sample(&general_strings(), 7).into_iter().chain([
        "person:alex >".into(),
        "> agent:x".into(),
        ">".into(),
        "team:t".into(),
        "person:alex > agent:a > agent:a".into(),
        "agent:a > ".repeat(9) + "agent:z",
    ]) {
        files.push(credential_file("0123456789ab", "chain", json!(chain)));
    }
    for (field, values) in [
        (
            "v",
            vec![
                json!(0),
                json!(2),
                json!(-1),
                json!(u64::MAX),
                json!("1"),
                json!(null),
            ],
        ),
        (
            "id",
            vec![
                json!(""),
                json!("0123456789AB"),
                json!("0123456789a\u{e9}"),
                json!(5),
            ],
        ),
        (
            "parent",
            vec![
                json!(""),
                json!("0123456789ab"),
                json!("x"),
                json!(5),
                json!("../../x"),
            ],
        ),
        (
            "token_sha256",
            vec![
                json!(""),
                json!("0".repeat(63)),
                json!("0".repeat(65)),
                json!("Z".repeat(64)),
                json!(format!("{}\u{e9}", "0".repeat(62))),
                json!(7),
            ],
        ),
    ] {
        for value in values {
            files.push(credential_file("0123456789ab", field, value));
        }
    }
    files.extend([
        "".into(),
        "{".into(),
        "[]".into(),
        "null".into(),
        "\u{feff}{}".into(),
        "{\"v\":1}".into(),
    ]);
    for (n, text) in files.iter().enumerate() {
        std::fs::write(dir.join("0123456789ab.json"), text).unwrap();
        let fake = format!("exg_0123456789ab_{}", "0".repeat(64));
        let what = || format!("credential file {n}: {text}");
        crashes.guard(&what, || {
            let _ = credential::list_all(&root_dir);
            let _ = credential::load(&root_dir, "0123456789ab");
            credential::authenticate(&root_dir, &fake, now)
        });
        if n % 15 == 0 {
            crashes.calls += 1;
            let out = exograph(&["credential", "list", "--root", root_dir.to_str().unwrap()]);
            if let Some(crash) = crash_of(&out) {
                crashes
                    .panics
                    .push(format!("credential list with file {text}: {crash}"));
            }
        }
    }
    eprintln!(
        "credentials: {} tokens, {} credential files",
        tokens.len(),
        files.len()
    );
    crashes.finish("credentials");
}

/// An `exograph serve --http` process on a port the system picks; stopped when dropped.
struct HttpServer {
    child: std::process::Child,
    addr: String,
    stderr: std::sync::mpsc::Receiver<String>,
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        use std::io::BufRead;
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in std::io::BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let addr = loop {
            let line = rx
                .recv_timeout(std::time::Duration::from_secs(120))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        HttpServer {
            child,
            addr,
            stderr: rx,
        }
    }

    /// One POST to /mcp with `authorization` as the raw bytes of that header: the status
    /// code of the answer, or `None` when the connection ended without one.
    fn post(&self, authorization: &[u8], body: &str) -> Option<u16> {
        use std::io::{Read, Write};
        let mut stream = std::net::TcpStream::connect(&self.addr).ok()?;
        stream
            .set_read_timeout(Some(std::time::Duration::from_secs(60)))
            .ok()?;
        let mut request = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: {}\r\nAuthorization: ",
            self.addr,
            body.len()
        )
        .into_bytes();
        request.extend_from_slice(authorization);
        request.extend_from_slice(b"\r\n\r\n");
        request.extend_from_slice(body.as_bytes());
        stream.write_all(&request).ok()?;
        let mut answer = Vec::new();
        let _ = stream.read_to_end(&mut answer);
        let text = String::from_utf8_lossy(&answer);
        text.split(' ').nth(1)?.parse().ok()
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
#[ignore = "audit P0 evidence, slow: hostile Authorization headers against a live HTTP server"]
fn hostile_authorization_headers_get_an_answer_and_the_server_stays_up() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root = t.root.dir().to_path_buf();
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        &format!("person:{PRINCIPAL}"),
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    let token = issued["token"].as_str().unwrap().to_string();
    let server = HttpServer::start(&root);
    let init = r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"audit","version":"1"}}}"#;
    let mut headers: Vec<Vec<u8>> = Vec::new();
    // Spaces around the token are the header's, not the token's: those copies are not
    // tampered.
    for bad in tampered(&token, 2)
        .into_iter()
        .filter(|b| b.trim() != token)
    {
        headers.push(format!("Bearer {bad}").into_bytes());
    }
    for extra in TRICKY_INLINE {
        headers.push(format!("Bearer {extra}").into_bytes());
        headers.push(format!("Bearer{extra}{token}").into_bytes());
        headers.push(format!("{extra}Bearer {token}").into_bytes());
    }
    for raw in [
        &b""[..],
        b"Bearer",
        b"Bearer ",
        b"Bearer  ",
        b"bearer exg_",
        b"Basic YTpi",
        b"Bearer \xff\xfe",
        b"Bearer \xc3",
        b"Bearer exg_\xe2\x82_",
    ] {
        headers.push(raw.to_vec());
    }
    headers.push(format!("Bearer {}", "a".repeat(60_000)).into_bytes());
    let mut statuses: BTreeMap<String, usize> = BTreeMap::new();
    for header in &headers {
        let status = server.post(header, init);
        *statuses
            .entry(status.map_or("no answer".to_string(), |s| s.to_string()))
            .or_default() += 1;
        assert_ne!(
            status,
            Some(200),
            "{:?} was let in",
            String::from_utf8_lossy(header)
        );
    }
    eprintln!(
        "authorization headers: {} sent, answers {statuses:?}",
        headers.len()
    );
    // The server is still up, still answers the right token, and logged no panic.
    let good = server.post(format!("Bearer {token}").as_bytes(), init);
    assert_eq!(good, Some(200));
    let mut server = server;
    assert!(
        server.child.try_wait().unwrap().is_none(),
        "the server is still running"
    );
    let logged: Vec<String> = server.stderr.try_iter().collect();
    assert!(
        !logged.iter().any(|l| l.contains("panicked")),
        "{}",
        logged.join("\n")
    );
}

// ---------------------------------------------------------------------------
// Filesystem state: the vault and the derived index
// ---------------------------------------------------------------------------

#[test]
#[ignore = "audit P0 evidence, slow: odd vault files and a damaged index"]
fn hostile_vault_and_index_state_is_answered() {
    use std::os::unix::fs::{PermissionsExt, symlink};
    let f = fixture();
    let vault = f.t.vault().vault_dir();
    let mut crashes = Crashes::default();
    std::fs::create_dir_all(vault.join("d.md")).unwrap();
    std::fs::write(vault.join("d.md/inner.md"), "# Inner\n").unwrap();
    symlink("loop.md", vault.join("loop.md")).unwrap();
    symlink("gone.md", vault.join("dangling.md")).unwrap();
    symlink(".", vault.join("self")).unwrap();
    symlink("../../..", vault.join("up")).unwrap();
    std::fs::write(vault.join("locked.md"), "# Locked\n").unwrap();
    std::fs::set_permissions(
        vault.join("locked.md"),
        std::fs::Permissions::from_mode(0o000),
    )
    .unwrap();
    std::fs::create_dir_all(vault.join("closed")).unwrap();
    std::fs::write(vault.join("closed/x.md"), "# X\n").unwrap();
    std::fs::set_permissions(vault.join("closed"), std::fs::Permissions::from_mode(0o000)).unwrap();
    let deep: std::path::PathBuf = (0..120).map(|i| format!("d{i}")).collect();
    std::fs::create_dir_all(vault.join(&deep)).unwrap();
    std::fs::write(
        vault.join(&deep).join("deep.md"),
        "# Deep\n- [fact] deep #stated\n",
    )
    .unwrap();
    std::fs::write(vault.join("caf\u{e9}.md"), "# NFC\n").unwrap();
    let _ = std::fs::write(vault.join("cafe\u{301}.md"), "# NFD\n");
    std::fs::write(vault.join("UPPER.MD"), "# Upper\n").unwrap();
    std::fs::write(vault.join(".hidden.md"), "# Hidden\n").unwrap();
    std::fs::write(vault.join("-dash.md"), "# Dash\n").unwrap();
    std::fs::write(vault.join("sp ace.md"), "# Space\n").unwrap();

    let what = || "sync of a vault with odd files".to_string();
    crashes.guard(&what, || {
        sync_all(&f.t.root, &f.t.lease(), &SyncOptions::default())
    });
    let mut ctx = holder(&f.t);
    for note in [
        "d.md",
        "d.md/inner.md",
        "loop.md",
        "dangling.md",
        "self/projects/pricing.md",
        "up/x.md",
        "locked.md",
        "closed/x.md",
        "caf\u{e9}.md",
        "cafe\u{301}.md",
        "upper.md",
        "UPPER.MD",
        ".hidden.md",
        "-dash.md",
        "sp ace.md",
    ] {
        crashes.call(&mut ctx, "read", &json!({"note": note}));
        crashes.call(&mut ctx, "links", &json!({"note": note}));
        crashes.call(
            &mut ctx,
            "note_append",
            &json!({"note": note, "observations": [{"category": "fact", "text": "x", "provenance": "stated", "unsourced": "review"}]}),
        );
    }
    let deep_note = format!("{}/deep.md", deep.to_str().unwrap());
    crashes.call(&mut ctx, "read", &json!({"note": deep_note}));
    crashes.call(
        &mut ctx,
        "search",
        &json!({"query": "deep", "scope": ["notes"]}),
    );
    crashes.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    drop(ctx);
    std::fs::set_permissions(
        vault.join("locked.md"),
        std::fs::Permissions::from_mode(0o644),
    )
    .unwrap();
    std::fs::set_permissions(vault.join("closed"), std::fs::Permissions::from_mode(0o755)).unwrap();

    // The derived index: each SQLite file replaced by a damaged copy in turn.
    let index = f.t.root.index_dir();
    let mut files = Vec::new();
    let mut stack = vec![index.clone()];
    while let Some(d) = stack.pop() {
        for entry in std::fs::read_dir(&d).unwrap().flatten() {
            let path = entry.path();
            if path.is_dir() {
                stack.push(path);
            } else if path.extension().is_some_and(|e| e == "sqlite") {
                files.push(path);
            }
        }
    }
    assert!(!files.is_empty(), "the index has files");
    for file in &files {
        let good = std::fs::read(file).unwrap();
        let mut flipped = good.clone();
        for i in (100..flipped.len()).step_by(997) {
            flipped[i] ^= 0x5a;
        }
        let damaged: Vec<Vec<u8>> = vec![
            Vec::new(),
            b"not a database".to_vec(),
            good[..good.len() / 2].to_vec(),
            good[..100.min(good.len())].to_vec(),
            flipped,
            vec![0xff; good.len()],
        ];
        for (n, bytes) in damaged.iter().enumerate() {
            for side in ["-wal", "-shm"] {
                let mut p = file.clone().into_os_string();
                p.push(side);
                let _ = std::fs::remove_file(std::path::PathBuf::from(p));
            }
            std::fs::write(file, bytes).unwrap();
            let label = format!(
                "{} damaged as form {n}",
                file.file_name().unwrap().to_string_lossy()
            );
            let what = || format!("open a session on an index with {label}");
            let root = f.t.root.clone();
            if let Some(Ok(mut ctx)) = crashes.guard(&what, || {
                testkit::open(root, Some(AGENT.to_string()), false)
            }) {
                for (tool, args) in base_calls(&f.head) {
                    if tool != "note_append" {
                        crashes.call(&mut ctx, tool, &args);
                    }
                }
            }
            crashes.calls += 1;
            let out = exograph(&[
                "sync",
                "--root",
                f.t.root.dir().to_str().unwrap(),
                "--no-fetch",
            ]);
            if let Some(crash) = crash_of(&out) {
                crashes.panics.push(format!("sync with {label}: {crash}"));
            }
        }
        std::fs::write(file, &good).unwrap();
    }
    crashes.finish("vault and index state");
}

// ---------------------------------------------------------------------------
// The command line
// ---------------------------------------------------------------------------

/// `exograph credential issue --expires <text>` with a duration that ends in a multi-byte
/// character. `parse_duration` (src/access/credential.rs:531) splits the trimmed text at
/// its last byte with `str::split_at`, which panics when that byte is inside a character.
/// The correct answer is the same `invalid_argument` error an ASCII typo gets.
#[test]
fn credential_issue_with_a_multibyte_expiry_is_refused_without_a_panic() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root = t.root.dir().to_str().unwrap().to_string();
    for expires in ["1\u{e9}", "30\u{20ac}", "1\u{1d4b3}", "\u{e9}"] {
        let out = exograph(&[
            "credential",
            "issue",
            "--root",
            &root,
            "--as",
            &format!("person:{PRINCIPAL}"),
            "--expires",
            expires,
        ]);
        assert_eq!(
            crash_of(&out),
            None,
            "--expires {expires:?} crashed the command"
        );
        assert_eq!(out.status.code(), Some(1), "--expires {expires:?}");
    }
}

/// The ASCII forms of the same mistake are refused with an error, not a panic.
#[test]
fn credential_issue_with_an_ascii_bad_expiry_is_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root = t.root.dir().to_str().unwrap().to_string();
    for expires in [
        "",
        " ",
        "1x",
        "d",
        "-1d",
        "0s",
        "99999999999999999999d",
        "3651d",
        "1 d",
    ] {
        let out = exograph(&[
            "credential",
            "issue",
            "--root",
            &root,
            "--as",
            &format!("person:{PRINCIPAL}"),
            "--expires",
            expires,
        ]);
        assert_eq!(crash_of(&out), None, "--expires {expires:?}");
        assert_eq!(out.status.code(), Some(1), "--expires {expires:?}");
    }
}

// ---------------------------------------------------------------------------
// A fast case: dates and globs in tool arguments, on a root with one note
// ---------------------------------------------------------------------------

/// `since`, `until` and `as_of` (parsed by `NoteDate::parse` and `parse_rfc3339`,
/// src/util.rs:248-338) and `path` globs (`path_glob_match`, src/util.rs:816-855) with
/// multi-byte characters at every byte offset the parsers read.
#[test]
fn hostile_dates_and_globs_in_arguments_are_answered() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD)
        .in_vault(&format!("person/{PRINCIPAL}"));
    t.write_note(
        "projects/a.md",
        "# A\n\n## Observations\n- [fact] Price is 2 #stated (by:alex 2026-11-30) (unsourced - owner fiat, review) (2026-11-30)\n",
    );
    sync(&t);
    let mut ctx = holder(&t);
    let mut crashes = Crashes::default();
    let mut dates = hostile_times();
    for base in ["2026-09-30", "2026-09", "2026"] {
        dates.extend(replaced(base, &["\u{e9}", "\u{1d4b3}"]));
        dates.extend(inserted(base, &["\u{20ac}"]));
    }
    dates.extend(
        [
            "0000-00-00",
            "9999-12-31",
            "0000-01-01T00:00:00-23:59",
            "9999-12-31T23:59:59+00:00",
        ]
        .map(String::from),
    );
    for date in &dates {
        for key in ["since", "until", "as_of"] {
            crashes.call(
                &mut ctx,
                "search",
                &json!({"query": "price", "scope": ["notes"], key: date}),
            );
        }
    }
    let mut globs: Vec<String> = Vec::new();
    for base in ["projects/*.md", "**/a.md", "projects"] {
        globs.extend(inserted(base, &["\u{e9}", "*", "**", "/"]));
    }
    for glob in &globs {
        crashes.call(&mut ctx, "search", &json!({"query": "price", "path": glob}));
    }
    eprintln!(
        "dates and globs: {} dates, {} globs",
        dates.len(),
        globs.len()
    );
    crashes.finish("dates and globs");
}
