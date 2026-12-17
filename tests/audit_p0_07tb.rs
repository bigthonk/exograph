//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "t" (`src/text/`, `src/history/`, `src/mcp/`),
//! run B: from the inputs inward. Written against commit 82c8c3f.
//!
//! Every test builds a root the way a user has one (files placed in a vault, a git
//! repository cloned as a mirror, `exograph.toml`), indexes it, and then calls the tools
//! with hostile input. The oracle is the same everywhere: each call returns an answer or
//! an error of the contract, and nothing panics. A panic inside a tool is caught by the
//! server and answered as `internal: tool <name> panicked: ...`; these tests count that
//! answer as a panic, and they install a panic hook that records the source line.
//!
//! The tests that are not ignored are evidence for a pass: hostile input the code
//! handles. A test marked `#[ignore = "audit P0 finding ..."]` asserts the correct
//! behaviour and fails on this commit: it is the reproducer of that finding. A test
//! marked `#[ignore = "audit P0 evidence, slow: ..."]` passes and takes longer than two
//! seconds. The two findings (P0-07tb-1 at `src/mcp/tools/history.rs:729`, P0-07tb-2
//! at `src/history/query.rs:1150`) are integer overflows: they panic in a build with
//! overflow checks, as tests and debug builds are, and wrap silently in a release
//! build. The evidence tests count panics at those two places apart and do not fail on
//! them; every other panic fails them.
//!
//! ```text
//! cargo test --locked --test audit_p0_07tb
//! cargo test --locked --test audit_p0_07tb -- --ignored
//! ```

use std::collections::BTreeMap;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::process::{Command, Output};
use std::sync::{Mutex, Once};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, PRINCIPAL, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/hostile";

// ---------------------------------------------------------------------------
// The oracle
// ---------------------------------------------------------------------------

/// Where each panic of this process happened: thread, `file:line:column`, message.
static PANICS: Mutex<Vec<(std::thread::ThreadId, String)>> = Mutex::new(Vec::new());
static HOOK: Once = Once::new();

/// Records the place of every panic, then lets the standard hook print it.
fn record_panics() {
    HOOK.call_once(|| {
        let standard = std::panic::take_hook();
        std::panic::set_hook(Box::new(move |info| {
            let place = info.location().map_or_else(
                || "unknown place".to_string(),
                |l| format!("{}:{}:{}", l.file(), l.line(), l.column()),
            );
            if let Ok(mut panics) = PANICS.lock() {
                panics.push((std::thread::current().id(), place));
            }
            standard(info);
        }));
    });
}

/// The places of the panics of this thread since the last call.
fn panics_here() -> Vec<String> {
    let me = std::thread::current().id();
    let Ok(mut panics) = PANICS.lock() else {
        return Vec::new();
    };
    let mine = panics
        .iter()
        .filter(|(id, _)| *id == me)
        .map(|(_, place)| place.clone())
        .collect();
    panics.retain(|(id, _)| *id != me);
    mine
}

/// What the calls of one test did.
#[derive(Default)]
struct Tally {
    answers: usize,
    /// Errors by code; `internal` errors that are not panics are listed too.
    errors: BTreeMap<String, usize>,
    internal: Vec<String>,
    panics: Vec<String>,
    /// Panics at the place of finding P0-07tb-1 or P0-07tb-2, which have their own
    /// reproducers: counted, printed, and not failed on, so that a test stays evidence
    /// for everything else.
    known: Vec<String>,
}

/// The places of the panics of findings P0-07tb-1 and P0-07tb-2.
const FINDINGS: &[&str] = &[
    "src/mcp/tools/history.rs:729:",
    "src/history/query.rs:1150:",
];

impl Tally {
    fn calls(&self) -> usize {
        self.answers + self.errors.values().sum::<usize>() + self.panics.len() + self.known.len()
    }

    /// One tool call. Returns the answer, when there was one.
    fn call(&mut self, ctx: &mut Ctx, tool: &str, args: &Value) -> Option<Value> {
        record_panics();
        let outcome = catch_unwind(AssertUnwindSafe(|| call_tool(ctx, tool, args)));
        let places = panics_here();
        let shown: String = args.to_string().chars().take(300).collect();
        match outcome {
            Ok(Ok(answer)) => {
                self.answers += 1;
                Some(answer)
            }
            Ok(Err(e)) => {
                let text = e.to_string();
                if !places.is_empty()
                    && places
                        .iter()
                        .all(|p| FINDINGS.iter().any(|f| p.starts_with(f)))
                {
                    self.known
                        .push(format!("{tool} {shown}: {text} at {places:?}"));
                } else if text.contains("panicked") || !places.is_empty() {
                    self.panics
                        .push(format!("{tool} {shown}: {text} at {places:?}"));
                } else {
                    *self.errors.entry(e.code().to_string()).or_default() += 1;
                    if e.code() == "internal" {
                        self.internal.push(format!("{tool} {shown}: {text}"));
                    }
                }
                None
            }
            Err(_) => {
                self.panics.push(format!(
                    "{tool} {shown}: a panic left call_tool at {places:?}"
                ));
                None
            }
        }
    }

    /// Fails with every panic seen. Prints the tally, for `--nocapture`.
    fn assert_no_panic(&self, what: &str) {
        eprintln!(
            "{what}: {} calls, {} answers, errors {:?}, {} panics, {} panics of the known findings",
            self.calls(),
            self.answers,
            self.errors,
            self.panics.len(),
            self.known.len()
        );
        for line in self.known.iter().take(3) {
            eprintln!("{what}: known finding: {line}");
        }
        for line in self.internal.iter().take(20) {
            eprintln!("{what}: internal error, not a panic: {line}");
        }
        assert!(
            self.panics.is_empty(),
            "{what}: {} of {} calls panicked:\n{}",
            self.panics.len(),
            self.calls(),
            self.panics
                .iter()
                .take(40)
                .cloned()
                .collect::<Vec<_>>()
                .join("\n")
        );
    }
}

/// Indexes the root in this process, as `exograph sync` does. A panic of the indexer is
/// returned as its place and message.
fn sync(t: &TestRoot) -> Result<String, String> {
    record_panics();
    let lease = t.lease();
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        sync_all(&t.root, &lease, &SyncOptions::default())
    }));
    let places = panics_here();
    match outcome {
        Ok(Ok(report)) => Ok(format!("{report:?}")),
        Ok(Err(e)) => Ok(format!("error: {e}")),
        Err(_) => Err(format!("the indexer panicked at {places:?}")),
    }
}

/// A session for the agent of the test roots acting for their person.
fn session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

// ---------------------------------------------------------------------------
// The binary, for what must not run inside the test process
// ---------------------------------------------------------------------------

fn exograph(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "20")
        .output()
        .expect("run the exograph binary")
}

/// `exograph call` as the agent of the test roots.
fn cli_call(root: &Path, tool: &str, arguments: &Value) -> Output {
    exograph(&[
        "call",
        "--root",
        root.to_str().unwrap(),
        "--as",
        &format!("agent:{AGENT}"),
        "--for",
        &format!("person:{PRINCIPAL}"),
        tool,
        &arguments.to_string(),
    ])
}

/// True when the process died of a panic, an abort or a signal: Rust exits with 101
/// after a panic, and a stack overflow or an abort ends the process with a signal.
fn died(out: &Output) -> bool {
    let stderr = String::from_utf8_lossy(&out.stderr);
    out.status.code().is_none()
        || out.status.code() == Some(101)
        || stderr.contains("panicked at")
        || stderr.contains("stack overflow")
}

// ---------------------------------------------------------------------------
// Hostile text
// ---------------------------------------------------------------------------

/// Characters chosen for byte-offset and case mistakes.
const TRICKY: &[&str] = &[
    "\u{E9}",                // 2 bytes
    "\u{20AC}",              // 3 bytes
    "\u{1F600}",             // 4 bytes
    "e\u{301}",              // a combining mark; NFC makes it one character
    "\u{130}",               // lower case is two characters and three bytes
    "\u{1E9E}",              // lower case is ß, shorter
    "\u{212A}",              // Kelvin sign: lower case is ASCII k
    "\u{DF}",                // upper case is two characters
    "\u{FB01}",              // a ligature: upper case is two characters
    "\u{149}",               // upper case is two characters
    "\u{212B}",              // Angstrom sign: NFC is another character
    "\u{344}",               // NFD is two characters
    "\u{1F1E6}\u{1F1FA}",    // a flag: two 4-byte characters
    "\u{200D}",              // zero width joiner
    "\u{FEFF}",              // a byte order mark
    "\u{2028}",              // line separator
    "\u{85}",                // next line
    "\u{202E}",              // right-to-left override
    "\u{FFFD}",              // the replacement character
    "\u{10FFFF}",            // the last code point
    "\u{3C3}\u{3C2}\u{3A3}", // three sigmas, one fold
    "\0",                    // NUL
];

/// Markers a parser of this code base cares about.
const MARKERS: &[&str] = &[
    "#", "[", "]", "(", ")", "@", ":", "|", "-", "---", "[[", "]]", "^", "`", "\"", "'", "<", ">",
    "*", "\\", "/", ".", "?", "+", "{", "}", "$", " ", "\t", "\n", "\r\n", "\r", "code://", "(by:",
    "src:", "#^", "..", "%", "_", "AND", "OR", "NOT", "NEAR",
];

/// Every tricky character before, after and around every marker, and the reverse.
fn boundary_strings() -> Vec<String> {
    let mut out = Vec::new();
    for t in TRICKY {
        for m in MARKERS {
            out.push(format!("{t}{m}"));
            out.push(format!("{m}{t}"));
            out.push(format!("{t}{m}{t}"));
            out.push(format!("{m}{t}{m}"));
            out.push(format!("a{t}{m}b{t}"));
        }
    }
    out
}

// ---------------------------------------------------------------------------
// The plain fixture: a repository and a vault with nothing wrong in them
// ---------------------------------------------------------------------------

struct Fixture {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    repo: TestRepo,
}

const AI_NOTE: &str = "src/lib.rs\n  s_c9883b05a2487d::t_9f8e7d6c5b4a32 1-2\n  h_31dce776f88375 3-4\n---\n{\"schema_version\": \"authorship/3.0.0\", \"sessions\": {\"s_c9883b05a2487d\": {\"agent_id\": {\"tool\": \"cursor\", \"model\": \"example-model\"}}}, \"humans\": {\"h_31dce776f88375\": {\"author\": \"Dev Fixture <dev@example.test>\"}}}\n";

const NOTE_PRICING: &str = "---\ntitle: Pricing\ntype: note\ntags: [money, caf\u{E9}]\n---\n# Pricing\n\n## Observations\n\n- [fact] Prices are whole cents, see code://example.test/acme/hostile/src/lib.rs#price #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning) (2026-11-01)\n- [decision] Gr\u{F6}\u{DF}e is spelled with \u{DF} \u{1F600} #inferred (by:alex 2026-11-02) (2026-11-02)\n\n## Relations\n\n- relates_to [[Billing]]\n- part_of [[Missing note]]\n";

const NOTE_BILLING: &str = "---\ntitle: Billing\n---\n# Billing\n\n- [fact] Billing follows [[Pricing]] and [[Pricing#Observations]] #stated (by:alex 2026-11-03) (2026-11-03)\n- [rule] Never bill twice the price #stated (by:alex 2026-11-03) (unsourced - said in planning) (2026-11-03)\n- [fact] The price list is public #stated (by:alex 2026-11-04) (2026-11-04)\n- [fact] A price of zero is allowed #inferred (by:alex 2026-11-05) (2026-11-05)\n";

/// Twelve commits by three identities with trailers, a `.mailmap`, a `CODEOWNERS`, an
/// authorship note, four languages and two manifests; and a vault of three notes.
fn plain_fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write(
        "src/lib.rs",
        "/// The price, in cents. Gr\u{F6}\u{DF}e \u{1F600}\npub fn price() -> u32 {\n    1\n}\n\npub struct Client;\n\nimpl Client {\n    pub fn price(&self) -> u32 {\n        price()\n    }\n}\n",
    );
    repo.write(
        "Cargo.toml",
        "[package]\nname = \"hostile\"\nversion = \"0.1.0\"\n\n[dependencies]\nserde = \"1\"\n",
    );
    let first = repo.commit(
        "Add the price\n\nThe first commit.\n\nCo-Authored-By: Example Bot <bot@example.test>",
    );
    repo.add_note("refs/notes/ai", &first, AI_NOTE);
    repo.write(
        "app/main.py",
        "import os\n\n\nclass Billing:\n    def total(self, items):\n        return sum(items)\n\n\ndef main():\n    print(Billing().total([1, 2]))\n",
    );
    repo.write(
        ".mailmap",
        "Ada Proper <ada@example.test> <ada.old@example.test>\n",
    );
    repo.commit_as(
        "Add billing in Python\n\nAssisted-by: Claude:claude-sonnet-4-5",
        "Ada Old",
        "ada.old@example.test",
    );
    repo.write(
        "web/index.ts",
        "export function total(items: number[]): number {\n  return items.reduce((a, b) => a + b, 0);\n}\n",
    );
    repo.write(
        "package.json",
        "{\"name\": \"hostile-web\", \"dependencies\": {\"left-pad\": \"1.0.0\"}}\n",
    );
    repo.write(
        ".github/CODEOWNERS",
        "* @acme/all\n/src/ @acme/core\n*.py ada@example.test\n",
    );
    repo.commit_as(
        "Add the web part of the price",
        "Bo Fixture",
        "bo@example.test",
    );
    repo.write(
        "cmd/main.go",
        "package main\n\nfunc Total(items []int) int {\n\tn := 0\n\tfor _, i := range items {\n\t\tn += i\n\t}\n\treturn n\n}\n",
    );
    repo.commit("Add the Go part");
    for n in 0..8 {
        repo.write(
            "src/lib.rs",
            format!(
                "/// The price, in cents. Gr\u{F6}\u{DF}e \u{1F600}\npub fn price() -> u32 {{\n    {n}\n}}\n\npub struct Client;\n\nimpl Client {{\n    pub fn price(&self) -> u32 {{\n        price()\n    }}\n}}\n// the price changed {n} times\n"
            ),
        );
        repo.commit(&format!("Raise the price to {n}\n\nRefs: #{n}"));
    }
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note("projects/pricing.md", NOTE_PRICING);
    t.write_note("projects/billing.md", NOTE_BILLING);
    t.write_note("inbox/empty.md", "");
    let report = sync(&t).unwrap();
    assert!(!report.starts_with("error"), "{report}");
    Fixture { _tmp: tmp, t, repo }
}

// ---------------------------------------------------------------------------
// Tool arguments
// ---------------------------------------------------------------------------

/// Values no schema expects, for any argument.
fn odd_values() -> Vec<Value> {
    vec![
        json!(null),
        json!(true),
        json!(0),
        json!(-1),
        json!(1),
        json!(i64::MAX),
        json!(i64::MIN),
        json!(u64::MAX),
        json!(1.5),
        json!(-0.0),
        json!(1e300),
        json!(""),
        json!(" "),
        json!("\0"),
        json!("\u{FEFF}"),
        json!("*"),
        json!("**"),
        json!("/"),
        json!(".."),
        json!("../.."),
        json!("-"),
        json!("--output=x"),
        json!("a".repeat(70_000)),
        json!("\u{1F600}".repeat(5_000)),
        json!([]),
        json!([null]),
        json!([""]),
        json!(["*"]),
        json!([0, 0]),
        json!([1, 0]),
        json!([0, 1]),
        json!([1, u64::MAX]),
        json!([u64::MAX, u64::MAX]),
        json!([u32::MAX, u32::MAX]),
        json!([4294967296u64, 4294967297u64]),
        json!([-1, -1]),
        json!([1, 1, 1]),
        json!(["1", "2"]),
        json!({}),
        json!({"id": ""}),
        json!({"id": "00000000"}),
        json!({"kind": "ai"}),
        json!({"kind": "nobody"}),
        json!({"person": ""}),
        json!({"person": "\u{130}"}),
        json!({"model": "*"}),
        json!({"model": "a/*"}),
        json!({"agent": "\0"}),
        json!({"principal": "*"}),
        json!({"id": "00000000", "kind": "human", "principal": "alex", "agent": "x", "model": "m", "person": "p"}),
    ]
}

/// A call of each tool that succeeds on the plain fixture, by tool name.
fn good_calls(head: &str) -> Vec<(&'static str, Value)> {
    vec![
        ("search", json!({"query": "price"})),
        (
            "search",
            json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"]}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["commits"], "group_by": "author"}),
        ),
        (
            "search",
            json!({"query": "pr.ce", "mode": "regex", "scope": ["diffs"]}),
        ),
        ("read", json!({"repo": REPO, "path": "src/lib.rs"})),
        (
            "read",
            json!({"repo": REPO, "path": "src/lib.rs", "symbol": "price"}),
        ),
        ("read", json!({"repo": REPO, "commit": "HEAD"})),
        ("read", json!({"note": "projects/pricing.md"})),
        (
            "read",
            json!({"anchor": format!("code://{REPO}/src/lib.rs#price@{head}")}),
        ),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("symbol", json!({"op": "references", "name": "price"})),
        (
            "symbol",
            json!({"op": "callers", "name": "price", "depth": 5}),
        ),
        ("symbol", json!({"op": "callees", "name": "Client.price"})),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        ("map", json!({})),
        ("map", json!({"node": REPO, "verbosity": "detailed"})),
        ("map", json!({"node": format!("{REPO}/src")})),
        ("history", json!({"op": "log"})),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "path": "src/lib.rs", "symbol": "price"}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        ),
        ("history", json!({"op": "pickaxe", "query": "price"})),
        ("history", json!({"op": "activity", "group_by": "author"})),
        ("history", json!({"op": "activity", "group_by": "month"})),
        ("history", json!({"op": "activity", "group_by": "path"})),
        ("history", json!({"op": "activity", "group_by": "kind"})),
        ("links", json!({"repo": REPO})),
        ("links", json!({"note": "projects/pricing.md"})),
        (
            "links",
            json!({"note": "Billing", "direction": "in", "depth": 5}),
        ),
        ("status", json!({})),
        ("status", json!({"repo": [REPO], "verbosity": "detailed"})),
    ]
}

/// Every argument name of the contract.
const ARGUMENT_NAMES: &[&str] = &[
    "query",
    "mode",
    "scope",
    "case_sensitive",
    "repo",
    "vault",
    "ref",
    "path",
    "lang",
    "kind",
    "author",
    "since",
    "until",
    "as_of",
    "group_by",
    "limit",
    "cursor",
    "verbosity",
    "anchor",
    "symbol",
    "commit",
    "note",
    "lines",
    "max_lines",
    "op",
    "name",
    "depth",
    "node",
    "budget_tokens",
    "first_parent",
    "line_id",
    "direction",
    "expected_checksum",
    "title",
    "type",
    "observations",
    "relations",
    "model",
    "unknown_argument",
];

/// Every good call with every argument name set to every odd value: about 60,000
/// calls. The schema refuses most; the rest reach the tools.
#[test]
#[ignore = "audit P0 evidence, slow: every argument of every tool set to each of 50 odd values"]
fn every_argument_set_to_every_odd_value_gets_an_answer_or_an_error() {
    let f = plain_fixture();
    let mut ctx = session(&f.t);
    let mut tally = Tally::default();
    let values = odd_values();
    for (tool, good) in good_calls(&f.repo.head().to_hex()) {
        assert!(
            tally.call(&mut ctx, tool, &good).is_some(),
            "the good call {tool} {good} fails: {:?}",
            tally.internal
        );
        for name in ARGUMENT_NAMES {
            for value in &values {
                let mut args = good.clone();
                args[*name] = value.clone();
                tally.call(&mut ctx, tool, &args);
            }
        }
    }
    tally.assert_no_panic("odd values");
    assert!(
        tally.answers > 500,
        "few calls reached a tool: {}",
        tally.answers
    );
}

/// Strings that are hostile as a query, a pattern, a path, a revision, a date, a name or
/// an anchor. `head` is the full id of the head commit of the plain fixture.
fn special_strings(head: &str) -> Vec<String> {
    let mut out: Vec<String> = [
        // Nothing, and only white space.
        "",
        " ",
        "\t",
        "\n",
        "\r\n",
        "\r",
        "   ",
        "\u{A0}",
        "\u{3000}",
        "\u{2028}",
        "\u{FEFF}",
        // Only operators, of the full-text index and of the trigram planner.
        "*",
        "**",
        "***",
        "?",
        "+",
        ".",
        "..",
        "...",
        "|",
        "||",
        "&&",
        "-",
        "--",
        "---",
        "!",
        "^",
        "$",
        "\\",
        "\\\\",
        "/",
        "//",
        "(",
        ")",
        "()",
        "[",
        "]",
        "[]",
        "{",
        "}",
        "{}",
        "\"",
        "\"\"",
        "\"\"\"",
        "'",
        "AND",
        "OR",
        "NOT",
        "NEAR",
        "AND AND",
        "a AND",
        "AND a",
        "NOT a",
        "a NOT",
        "a NEAR/0 b",
        "NEAR(a b, 0)",
        "\"a",
        "a\"",
        "a*",
        "*a",
        "^a",
        "a:b",
        "col:a",
        "message:a",
        "-a",
        "+a",
        "(a",
        "a)",
        "a OR",
        "OR OR OR",
        "a - b",
        "a -- b",
        "\"a\" \"b",
        "a\"b\"c",
        "{a b}:c",
        "a + b",
        "a , b",
        ";",
        "; DROP TABLE note; --",
        "' OR 1=1 --",
        "%",
        "_",
        "%_%",
        // Regular expressions.
        "(?",
        "(?i",
        "(?P<",
        "(?P<n>",
        "[^",
        "[a-",
        "[z-a]",
        "a{",
        "a{1,",
        "a{2,1}",
        "a{99999}",
        "a{1000}{1000}",
        "(a*)*b",
        "(?:a|a)*$",
        "(a|b|c|d|e)*f",
        "\\x",
        "\\xZZ",
        "\\u{110000}",
        "\\u{D800}",
        "\\p{",
        "\\pX",
        "\\p{Greek}",
        "\\b",
        "\\B",
        "^$",
        ".*",
        ".+",
        ".*?",
        "(?s).*",
        "(?s).",
        "(?m)^",
        "(?m)$",
        "(?x) a b",
        "(?-u:\\xFF)",
        "(?-u:.)",
        "\\C",
        "a|",
        "|a",
        "(|)",
        "(?:)",
        "x*?",
        "\\n",
        "\\r\\n",
        "[\\n]",
        "[^a]",
        "\\s",
        "\\s+",
        "\\S*",
        "\\z",
        "\\A",
        "\\d{0}",
        "$^",
        "\\b\\B",
        "(?i)\u{130}",
        "(?i)\u{DF}",
        "(?i)\u{212A}",
        "(?i:\u{1E9E})",
        "\\x{1F600}",
        "[\u{1F600}-\u{1F601}]",
        "\\Qa\\E",
        "(?<n>a)\\k<n>",
        "(a)\\1",
        "(?=a)",
        "(?!a)",
        "(?<=a)",
        "(?#c)",
        "\\p{L}+",
        "\\P{L}",
        "[[:alpha:]]",
        "[[:nope:]]",
        "[\\p{L}&&a]",
        "[a--b]",
        "[a~~b]",
        "\\",
        "a\\",
        "price\\",
        "(?R)",
        "\\G",
        "\\K",
        "\\X",
        "\\h",
        // Dates, numbers and revisions.
        "0000-00-00",
        "0000-01-01",
        "0001-01-01",
        "1969-12-31",
        "1970-01-01",
        "9999-12-31",
        "10000-01-01",
        "99999-01-01",
        "-0001-01-01",
        "2026-02-30",
        "2026-13-01",
        "2026-00-10",
        "2026-1-1",
        "2026-12",
        "2026",
        "2026-12-12T25:00:00Z",
        "2026-12-12T23:59:60Z",
        "2026-12-12T00:00:00+99:99",
        "2026-12-12T00:00:00-24:00",
        "2026-12-12T00:00:00.9999999999Z",
        "2026-12-12 00:00",
        "2026-12-12T",
        "T00:00:00Z",
        "292277026596-12-04T15:30:07Z",
        "-292277022657-01-27T08:29:52Z",
        "99999999999999999999",
        "-99999999999999999999",
        "9223372036854775807",
        "9223372036854775808",
        "-9223372036854775808",
        "-9223372036854775809",
        "18446744073709551615",
        "18446744073709551616",
        "0",
        "-0",
        "-1",
        "1e9",
        "0x10",
        "@0",
        "@9223372036854775807",
        "@-9223372036854775808",
        "now",
        "yesterday",
        "1 week ago",
        "HEAD",
        "HEAD~1",
        "HEAD^",
        "HEAD^0",
        "HEAD^2",
        "HEAD^99",
        "HEAD~99999999999",
        "HEAD~18446744073709551616",
        "HEAD@{0}",
        "HEAD@{99999999999999999999}",
        "HEAD@{now}",
        "@{-1}",
        "@{u}",
        "@",
        "@@",
        ":/price",
        ":0:src/lib.rs",
        "HEAD:src/lib.rs",
        "HEAD:",
        "main",
        "refs/heads/main",
        "refs/notes/ai",
        "refs/",
        "refs",
        "refs/heads/",
        "refs/heads/main/",
        "heads/main",
        "main..main",
        "main...main",
        "^main",
        "main^{tree}",
        "main^{commit}",
        "main^{/price}",
        "main^{",
        "main^{}",
        "main~",
        "main^-",
        "main^!",
        "main^@",
        "0000000",
        "0000000000000000000000000000000000000000",
        "ffffffffffffffffffffffffffffffffffffffff",
        "0123456",
        "g123456",
        "DEADBEEF",
        // Names and paths.
        "a.b",
        "a..b",
        ".a",
        "a.",
        "a::b",
        "::",
        "a#b",
        "a/b",
        "a\\b",
        "Client.price",
        "Client..price",
        ".price",
        "price.",
        "Client::price",
        "price()",
        "<anonymous>",
        "Client.",
        "..price",
        "price#",
        "./",
        "../",
        "a/../b",
        "/etc/passwd",
        "~",
        "**/",
        "/**",
        "**/*",
        "*/",
        "[a",
        "[!",
        "{a,",
        "a{b",
        "src/lib.rs/",
        "src//lib.rs",
        "/src/lib.rs",
        "src/",
        "src/**",
        "src/*.rs",
        "src/[l]ib.rs",
        "src/{lib,main}.rs",
        "*.rs",
        "!*.rs",
        "**/**/**/**",
        ".git",
        ".git/config",
        "-x",
        "--output=x",
        "org",
        "person/alex",
        "person/*",
        "*/*",
        "team/",
        "/org",
        "person/alex/",
        "person/alex/projects/pricing.md",
        "projects/pricing.md",
        "pricing",
        "Pricing",
        "PRICING",
        "projects/pricing",
        "projects/",
        "pricing.md",
        "Pricing#Observations",
        "Pricing#^000000000000",
        "[[Pricing]]",
        "example.test",
        "example.test/",
        "example.test/acme",
        "example.test/acme/",
        "example.test/acme/hostile/",
        "example.test/acme/hostile//src",
        "example.test/acme/hostile/src/",
        "example.test/acme/hostile/src/lib.rs",
        "example.test/acme/hostile/src/lib.rs/x",
        "example.test/acme/hostil",
        "EXAMPLE.TEST/ACME/HOSTILE",
        "rust",
        "Rust",
        "python",
        "typescript",
        "go",
        "nope",
        "function",
        "method",
        "struct",
        "fact",
        "decision",
        "alex",
        "test-agent",
        "Ada Proper",
        "ada@example.test",
        "ADA.OLD@EXAMPLE.TEST",
        "<ada@example.test>",
        "Ada Proper <ada@example.test>",
        "@",
        "a@",
        "@b",
        "<>",
        "<",
        ">",
        "anthropic/*",
        "*/*",
        "a/b/c",
        "/",
        "//",
        // Anchors.
        "code://",
        "code:///",
        "code://@",
        "code://#",
        "code://a",
        "code://a@",
        "code://a@0000000",
        "code://a/b@0000000",
        "code://a/b#c@0000000",
        "code://%",
        "code://%%",
        "code://%0",
        "code://%ZZ@0000000",
        "code://%FF@0000000",
        "code://%00@0000000",
        "code://%F0%9F@0000000",
        "code://a/b#L0@0000000",
        "code://a/b#L1-0@0000000",
        "code://a/b#L0-0@0000000",
        "code://a/b#L1-99999999999999999999@0000000",
        "code://a/b#L4294967295-4294967296@0000000",
        "code://a/b#L-1@0000000",
        "code://a/b#L1-@0000000",
        "code://a/b#L@0000000",
        "code://a/b#@0000000",
        "code://a/b##@0000000",
        "code://a/b@@0000000",
        "code://a/b@",
        "code://a/b@000000",
        "code://a/b@00000000000000000000000000000000000000000000000000000000000000000",
        "code://a/b@zzzzzzz",
        "code://@0000000",
        "code:///@0000000",
        "code:////@0000000",
        "CODE://a/b@0000000",
        "code://a/b@0000000@0000000",
        "code://a/b#c#d@0000000",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .collect();
    // Long, repeated and nested.
    for (unit, times) in [
        ("a", 10_000),
        ("\u{E9}", 5_000),
        ("\u{1F600}", 3_000),
        ("(", 5_000),
        (")", 5_000),
        ("[", 5_000),
        ("a ", 5_000),
        ("\\", 5_001),
        ("(a|", 2_000),
        ("a*", 2_000),
        ("/", 5_000),
        ("../", 2_000),
        ("**/", 2_000),
        ("*", 5_000),
        ("?", 5_000),
        ("a/", 5_000),
        (".", 5_000),
        ("^", 3_000),
        ("~", 3_000),
        ("\"", 3_001),
        ("-", 5_000),
        ("\n", 3_000),
        ("%F0", 2_000),
        ("#", 3_000),
        ("@", 3_000),
        ("AND ", 2_000),
        ("a OR ", 2_000),
        ("\u{301}", 4_000),
    ] {
        out.push(unit.repeat(times));
    }
    out.push(format!("{}{}", "(".repeat(300), ")".repeat(300)));
    out.push(format!("{}a{}", "(".repeat(300), ")".repeat(300)));
    out.push(format!("{}a{}", "[".repeat(300), "]".repeat(300)));
    out.push(format!("a{}", "{1,2}".repeat(300)));
    out.push(format!("HEAD{}", "^".repeat(3_000)));
    out.push(format!("HEAD{}", "~1".repeat(3_000)));
    // The fixture's own repository and head, cut and extended.
    for end in [0, 1, 6, 7, 8, 39, 40] {
        let cut = head.get(..end).unwrap_or(head);
        out.push(cut.to_string());
        out.push(cut.to_uppercase());
        out.push(format!("{cut}^"));
        out.push(format!("code://{REPO}@{cut}"));
        out.push(format!("code://{REPO}/src/lib.rs@{cut}"));
        out.push(format!("code://{REPO}/src/lib.rs#price@{cut}"));
        out.push(format!("code://{REPO}/src/lib.rs#L1-2@{cut}"));
    }
    for fragment in [
        "",
        "L0",
        "L1",
        "L1-1",
        "L2-1",
        "L0-0",
        "L1-0",
        "L99999",
        "L1-99999",
        "L4294967295",
        "L4294967296",
        "L1-4294967295",
        "L18446744073709551615",
        "L1-18446744073709551616",
        "L-1",
        "L1-",
        "L",
        "L1-2-3",
        "l1",
        "L01",
        "L+1",
        "L1.5",
        "L1,2",
        "Client.price",
        "Client..price",
        ".",
        "..",
        "%",
        "%2",
        "%23",
        "%FF",
        "%00",
        "price%20",
        "\u{1F600}",
        "\u{130}",
        "#",
        "@",
        "price@",
        "price#price",
        "L1@L1",
    ] {
        out.push(format!("code://{REPO}/src/lib.rs#{fragment}@{head}"));
        out.push(format!("code://{REPO}/#{fragment}@{head}"));
        out.push(format!("code://{REPO}#{fragment}@{head}"));
    }
    out.push(format!("{head}0"));
    out.push(format!("{head}{head}"));
    out.push(format!("{REPO}/{}", "a/".repeat(3_000)));
    out.push(format!("{REPO}/src/lib.rs"));
    out.push(format!("{REPO}/src/../src"));
    out.push(format!("{REPO}/./src"));
    out.push(format!("{REPO}/src\0"));
    out.push(format!("{REPO}\0"));
    out
}

/// Where a string goes in the arguments of a call.
#[derive(Clone, Copy, Debug)]
enum Slot {
    /// `args[key] = text`
    Key(&'static str),
    /// `args[key] = [text]`
    Item(&'static str),
    /// `args[key] = [text, text + "x"]`
    Items(&'static str),
    /// `args[key][sub] = text`
    Sub(&'static str, &'static str),
}

impl Slot {
    fn put(self, args: &Value, text: &str) -> Value {
        let mut args = args.clone();
        match self {
            Slot::Key(key) => args[key] = json!(text),
            Slot::Item(key) => args[key] = json!([text]),
            Slot::Items(key) => args[key] = json!([text, format!("{text}x")]),
            Slot::Sub(key, sub) => args[key] = json!({ sub: text }),
        }
        args
    }
}

/// Every string argument of every tool, each in a call that is otherwise good.
fn string_slots() -> Vec<(&'static str, Value, Slot)> {
    let all = json!(["code", "notes", "commits", "diffs"]);
    let mut out = Vec::new();
    for slot in [
        Slot::Key("path"),
        Slot::Key("ref"),
        Slot::Item("repo"),
        Slot::Items("repo"),
        Slot::Item("vault"),
        Slot::Items("vault"),
        Slot::Item("lang"),
        Slot::Items("kind"),
        Slot::Sub("author", "person"),
        Slot::Sub("author", "model"),
        Slot::Sub("author", "agent"),
        Slot::Sub("author", "principal"),
        Slot::Key("since"),
        Slot::Key("until"),
        Slot::Key("as_of"),
        Slot::Key("cursor"),
    ] {
        out.push(("search", json!({"query": "price", "scope": all}), slot));
    }
    for slot in [
        Slot::Key("since"),
        Slot::Key("until"),
        Slot::Sub("author", "person"),
    ] {
        out.push((
            "search",
            json!({"query": "price", "scope": ["commits", "diffs"], "group_by": "author"}),
            slot,
        ));
    }
    out.push(("read", json!({}), Slot::Key("anchor")));
    out.push(("read", json!({}), Slot::Key("note")));
    out.push(("read", json!({"vault": "person/alex"}), Slot::Key("note")));
    out.push(("read", json!({"path": "src/lib.rs"}), Slot::Key("repo")));
    out.push(("read", json!({"repo": REPO}), Slot::Key("path")));
    out.push(("read", json!({"repo": REPO}), Slot::Key("commit")));
    out.push((
        "read",
        json!({"repo": REPO, "commit": "HEAD"}),
        Slot::Key("path"),
    ));
    out.push((
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
        Slot::Key("symbol"),
    ));
    out.push((
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
        Slot::Key("ref"),
    ));
    out.push((
        "read",
        json!({"repo": REPO, "path": "src/lib.rs"}),
        Slot::Key("as_of"),
    ));
    out.push((
        "read",
        json!({"note": "projects/pricing.md"}),
        Slot::Key("as_of"),
    ));
    for op in ["definitions", "references", "callers", "callees"] {
        out.push(("symbol", json!({"op": op, "depth": 3}), Slot::Key("name")));
        out.push((
            "symbol",
            json!({"op": op, "name": "price"}),
            Slot::Key("path"),
        ));
    }
    out.push((
        "symbol",
        json!({"op": "definitions", "name": "price"}),
        Slot::Key("ref"),
    ));
    out.push((
        "symbol",
        json!({"op": "definitions", "name": "price"}),
        Slot::Items("kind"),
    ));
    out.push((
        "symbol",
        json!({"op": "definitions", "name": "price"}),
        Slot::Item("repo"),
    ));
    out.push((
        "symbol",
        json!({"op": "definitions", "name": "price"}),
        Slot::Key("cursor"),
    ));
    out.push((
        "symbol",
        json!({"op": "outline", "repo": [REPO]}),
        Slot::Key("path"),
    ));
    out.push((
        "symbol",
        json!({"op": "outline", "path": "src/lib.rs"}),
        Slot::Item("repo"),
    ));
    out.push(("map", json!({}), Slot::Key("node")));
    out.push((
        "map",
        json!({"verbosity": "detailed", "budget_tokens": 200}),
        Slot::Key("node"),
    ));
    out.push(("map", json!({"node": REPO}), Slot::Key("ref")));
    for op in ["log", "pickaxe", "activity"] {
        let mut base = json!({"op": op});
        if op == "pickaxe" {
            base["query"] = json!("price");
        }
        if op == "activity" {
            base["group_by"] = json!("author");
        }
        for slot in [
            Slot::Key("path"),
            Slot::Key("ref"),
            Slot::Key("since"),
            Slot::Key("until"),
            Slot::Item("repo"),
            Slot::Sub("author", "person"),
            Slot::Sub("author", "model"),
            Slot::Sub("author", "agent"),
            Slot::Key("cursor"),
        ] {
            out.push(("history", base.clone(), slot));
        }
    }
    out.push(("history", json!({"op": "pickaxe"}), Slot::Key("query")));
    out.push((
        "history",
        json!({"op": "pickaxe", "mode": "regex"}),
        Slot::Key("query"),
    ));
    out.push((
        "history",
        json!({"op": "pickaxe", "mode": "regex", "path": "src/lib.rs", "first_parent": true}),
        Slot::Key("query"),
    ));
    out.push((
        "history",
        json!({"op": "log", "repo": [REPO], "path": "src/lib.rs"}),
        Slot::Key("symbol"),
    ));
    out.push((
        "history",
        json!({"op": "blame", "repo": [REPO]}),
        Slot::Key("path"),
    ));
    out.push((
        "history",
        json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        Slot::Key("until"),
    ));
    out.push((
        "history",
        json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        Slot::Key("ref"),
    ));
    out.push((
        "history",
        json!({"op": "blame", "path": "src/lib.rs"}),
        Slot::Item("repo"),
    ));
    out.push(("links", json!({}), Slot::Key("repo")));
    out.push(("links", json!({"repo": REPO}), Slot::Key("path")));
    out.push((
        "links",
        json!({"repo": REPO, "path": "src/lib.rs"}),
        Slot::Key("symbol"),
    ));
    out.push(("links", json!({}), Slot::Key("note")));
    out.push((
        "links",
        json!({"vault": "person/alex", "depth": 5}),
        Slot::Key("note"),
    ));
    out.push((
        "links",
        json!({"note": "projects/pricing.md"}),
        Slot::Key("cursor"),
    ));
    out.push(("status", json!({}), Slot::Item("repo")));
    out
}

/// Every string argument of every tool set to every special string.
#[test]
#[ignore = "audit P0 evidence, slow: 500 hostile strings in each of 100 string arguments"]
fn every_string_argument_set_to_every_special_string_gets_an_answer_or_an_error() {
    let f = plain_fixture();
    let head = f.repo.head().to_hex();
    let mut ctx = session(&f.t);
    let mut tally = Tally::default();
    let strings = special_strings(&head);
    for (tool, base, slot) in string_slots() {
        let before = tally.answers;
        for text in &strings {
            tally.call(&mut ctx, tool, &slot.put(&base, text));
        }
        eprintln!("{tool} {base} {slot:?}: {} answers", tally.answers - before);
    }
    tally.assert_no_panic("special strings");
}

// ---------------------------------------------------------------------------
// Cursors a client sends back
// ---------------------------------------------------------------------------

const BASE64URL: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Base64 with the URL-safe alphabet and no padding, as a client would write it.
fn base64url(bytes: &[u8]) -> String {
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let b0 = u32::from(chunk.first().copied().unwrap_or(0));
        let b1 = u32::from(chunk.get(1).copied().unwrap_or(0));
        let b2 = u32::from(chunk.get(2).copied().unwrap_or(0));
        let all = (b0 << 16) | (b1 << 8) | b2;
        for (i, shift) in [18u32, 12, 6, 0].into_iter().enumerate() {
            if i <= chunk.len() {
                let sextet = usize::try_from((all >> shift) & 0x3f).unwrap_or(0);
                out.push(char::from(*BASE64URL.get(sextet).unwrap_or(&b'A')));
            }
        }
    }
    out
}

/// The bytes a cursor of the server encodes. Panics on text that is not base64url.
fn base64url_bytes(text: &str) -> Vec<u8> {
    let mut bits = 0u32;
    let mut held = 0u32;
    let mut out = Vec::new();
    for c in text.bytes() {
        let value = BASE64URL
            .iter()
            .position(|a| *a == c)
            .expect("a cursor is base64url");
        bits = (bits << 6) | u32::try_from(value).unwrap();
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push(u8::try_from((bits >> held) & 0xff).unwrap());
        }
    }
    out
}

/// The JSON object inside a cursor the server issued.
fn cursor_json(cursor: &str) -> Value {
    serde_json::from_slice(&base64url_bytes(cursor)).expect("a cursor holds JSON")
}

/// Calls that return a first page of one item and a cursor on the plain fixture.
fn paged_calls() -> Vec<(&'static str, Value)> {
    vec![
        ("search", json!({"query": "price", "limit": 1})),
        (
            "search",
            json!({"query": "price", "scope": ["notes"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["commits"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["diffs"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"], "limit": 1, "verbosity": "detailed"}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["commits"], "group_by": "author", "limit": 1}),
        ),
        (
            "search",
            json!({"query": "p", "mode": "literal", "group_by": "path", "limit": 1}),
        ),
        (
            "symbol",
            json!({"op": "references", "name": "price", "limit": 1}),
        ),
        (
            "symbol",
            json!({"op": "references", "name": "price", "limit": 1, "verbosity": "detailed"}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "price", "limit": 1, "verbosity": "detailed"}),
        ),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs", "limit": 1}),
        ),
        ("history", json!({"op": "log", "limit": 1})),
        (
            "history",
            json!({"op": "log", "limit": 1, "first_parent": false, "verbosity": "detailed"}),
        ),
        (
            "history",
            json!({"op": "log", "limit": 1, "path": "src/lib.rs"}),
        ),
        (
            "history",
            json!({"op": "log", "limit": 1, "author": {"kind": "human"}}),
        ),
        (
            "history",
            json!({"op": "log", "limit": 1, "repo": [REPO], "path": "src/lib.rs", "symbol": "price"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "query": "price", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "query": "pri.e", "mode": "regex", "limit": 1, "path": "src/*.rs"}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "activity", "group_by": "path", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "activity", "group_by": "author", "limit": 1}),
        ),
        ("links", json!({"note": "projects/pricing.md", "limit": 1})),
        (
            "links",
            json!({"note": "projects/pricing.md", "limit": 1, "verbosity": "detailed"}),
        ),
    ]
}

/// The variations of one issued cursor that a client can make without knowing anything
/// the server keeps to itself: the cursor is not signed, so its position and its state
/// are whatever the client writes.
fn forged_cursors(
    issued: &str,
    head: &str,
    older: &str,
    blob: &str,
    scan_states: bool,
    texts: bool,
) -> Vec<String> {
    let wire = cursor_json(issued);
    let mut out: Vec<String> = Vec::new();
    let mut push = |value: &Value| out.push(base64url(value.to_string().as_bytes()));
    let with = |key: &str, value: Value| {
        let mut forged = wire.clone();
        forged[key] = value;
        forged
    };
    // The position.
    for offset in [
        json!(0),
        json!(1),
        json!(2),
        json!(1_000_000),
        json!(u32::MAX - 1),
        json!(u32::MAX),
        json!(u64::from(u32::MAX) + 1),
        json!(1u64 << 53),
        json!(i64::MAX),
        json!(i64::MAX as u64 + 1),
        json!(u64::MAX - 1),
        json!(u64::MAX),
        json!(-1),
        json!(1.5),
        json!("1"),
        json!(null),
    ] {
        push(&with("o", offset.clone()));
        // The same position with no state, and with the state of a history scan.
        let mut bare = with("o", offset.clone());
        bare.as_object_mut().unwrap().remove("s");
        push(&bare);
    }
    // The state.
    let commits = [
        json!(head),
        json!(older),
        json!(blob),
        json!("0000000000000000000000000000000000000000"),
        json!("ffffffffffffffffffffffffffffffffffffffff"),
        json!(head.to_uppercase()),
        json!(&head[..7]),
        json!(format!("{head}00")),
        json!(""),
        json!("zz"),
        json!(null),
        json!(7),
    ];
    let repos = [
        json!(REPO),
        json!("example.test/acme/other"),
        json!(""),
        json!(null),
        json!(0),
        json!([REPO]),
    ];
    let signals = [
        json!(null),
        json!([0, 0]),
        json!([u64::MAX, u64::MAX]),
        json!([u64::MAX, 0]),
        json!([0, u64::MAX]),
        json!([i64::MAX, i64::MAX]),
        json!([1]),
        json!([1, 2, 3]),
        json!([-1, 0]),
        json!([1.5, 2]),
        json!(["a", "b"]),
        json!({}),
        json!("x"),
    ];
    let offsets = if scan_states {
        vec![
            json!(0),
            json!(u64::MAX),
            json!(u64::MAX - 1),
            json!(i64::MAX),
        ]
    } else {
        vec![json!(u64::MAX)]
    };
    let kinds: &[&str] = if scan_states {
        &["start", "after", "from", "bogus", ""]
    } else {
        &["after"]
    };
    for offset in offsets {
        for kind in kinds {
            for commit in &commits {
                for repo in &repos {
                    let mut forged = with("o", offset.clone());
                    forged["s"] = json!({"r": repo, "k": kind, "c": commit});
                    push(&forged);
                }
            }
            for signal in &signals {
                let mut forged = with("o", offset.clone());
                forged["s"] = json!({"r": REPO, "k": kind, "c": older, "g": signal});
                push(&forged);
            }
        }
    }
    for state in [
        json!(null),
        json!({}),
        json!([]),
        json!("x"),
        json!(0),
        json!(u64::MAX),
        json!(true),
        json!({"r": REPO}),
        json!({"k": "start"}),
        json!({"r": REPO, "k": "after"}),
        json!({"r": REPO, "k": "from"}),
        json!({"r": {"r": REPO}, "k": ["start"], "c": {"c": head}}),
        json!([REPO, "start", head]),
        json!({"r": "a".repeat(100_000), "k": "start"}),
    ] {
        push(&with("s", state));
    }
    let mut deep = json!(null);
    for _ in 0..100 {
        deep = json!({"r": [deep]});
    }
    push(&with("s", deep));
    // The other fields, and the shape.
    for (key, value) in [
        ("v", json!(0)),
        ("v", json!(2)),
        ("v", json!(u32::MAX)),
        ("v", json!(u64::MAX)),
        ("v", json!("1")),
        ("t", json!("")),
        ("t", json!("status")),
        ("t", json!(null)),
        ("a", json!("")),
        ("a", json!("0000000000000000")),
        ("h", json!("")),
        ("h", json!("0000000000000000")),
        ("x", json!("an unknown key")),
    ] {
        push(&with(key, value));
    }
    for key in ["v", "t", "a", "h", "o", "s"] {
        let mut forged = wire.clone();
        forged.as_object_mut().unwrap().remove(key);
        push(&forged);
    }
    for value in [
        json!(null),
        json!([]),
        json!({}),
        json!("cursor"),
        json!(1),
        json!([wire.clone()]),
    ] {
        push(&value);
    }
    // The text itself: cut at every length, one character changed at every place, and
    // bytes that are not JSON or not UTF-8.
    let ends = if texts { issued.len() } else { 0 };
    for end in 0..ends {
        out.push(issued.get(..end).unwrap_or("").to_string());
    }
    for at in 0..ends {
        for c in ["A", "_", "-", "=", "\u{E9}"] {
            let mut changed = String::new();
            changed.push_str(issued.get(..at).unwrap_or(""));
            changed.push_str(c);
            changed.push_str(issued.get(at + 1..).unwrap_or(""));
            out.push(changed);
        }
    }
    out.push(base64url(b"\xff\xfe\xfd"));
    out.push(base64url(
        b"{\"v\":1,\"t\":\"search\",\"a\":\"\",\"h\":\"\",\"o\":18446744073709551616}",
    ));
    out.push(base64url(
        b"{\"v\":1,\"t\":\"search\",\"a\":\"\",\"h\":\"\",\"o\":1e400}",
    ));
    out.push(format!("{issued}{issued}"));
    out.push(format!("{issued}="));
    out.push(format!(" {issued}"));
    out.push(issued.repeat(50));
    out
}

/// Runs `args` with each forged cursor, and follows every cursor that comes back for a
/// few pages. Returns how many forged cursors the server took as its own.
fn try_forged_cursors(
    tally: &mut Tally,
    ctx: &mut Ctx,
    tool: &str,
    args: &Value,
    forged: &[String],
) -> usize {
    let mut taken = 0;
    for cursor in forged {
        let mut call = args.clone();
        call["cursor"] = json!(cursor);
        let mut answer = tally.call(ctx, tool, &call);
        if answer.is_some() {
            taken += 1;
        }
        for _ in 0..3 {
            let Some(next) = answer.as_ref().and_then(|a| a.get("cursor")).cloned() else {
                break;
            };
            call["cursor"] = next;
            answer = tally.call(ctx, tool, &call);
        }
    }
    taken
}

#[test]
#[ignore = "audit P0 evidence, slow: 2,000 forged cursors for each of 23 paged calls"]
fn forged_cursors_get_an_answer_or_an_error() {
    let f = plain_fixture();
    let head = f.repo.head().to_hex();
    let older = f.repo.rev("HEAD~5").to_hex();
    let blob = f
        .repo
        .git(&["rev-parse", "HEAD:src/lib.rs"])
        .trim()
        .to_string();
    let mut ctx = session(&f.t);
    let mut tally = Tally::default();
    let mut seen = std::collections::BTreeSet::new();
    for (tool, args) in paged_calls() {
        let first = tally
            .call(&mut ctx, tool, &args)
            .unwrap_or_else(|| panic!("{tool} {args} fails: {:?}", tally.internal));
        let Some(issued) = first["cursor"].as_str().map(str::to_string) else {
            eprintln!("ONEPAGE {tool} {args} has one page: {first}");
            continue;
        };
        // The state of a scan is read by history's log and pickaxe; the text of the
        // cursor is read by one decoder, so its variations are tried once per tool.
        let scan = tool == "history" && matches!(args["op"].as_str(), Some("log" | "pickaxe"));
        let texts = seen.insert(tool);
        let forged = forged_cursors(&issued, &head, &older, &blob, scan, texts);
        let taken = try_forged_cursors(&mut tally, &mut ctx, tool, &args, &forged);
        eprintln!("{tool} {args}: {} forged, {taken} taken", forged.len());
        assert!(taken > 0, "{tool} {args}: no forged cursor was taken");
    }
    tally.assert_no_panic("forged cursors");
}

// ---------------------------------------------------------------------------
// Note files placed in a vault
// ---------------------------------------------------------------------------

/// Writes raw bytes as a file of the test vault, creating its directories.
fn put_note(t: &TestRoot, rel: &str, bytes: &[u8]) {
    let path = t.vault().vault_dir().join(rel);
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).unwrap();
    }
    std::fs::write(path, bytes).unwrap();
}

/// Notes that are hostile as a whole: empty, only a fence, only white space, only a
/// byte order mark, CRLF and lone CR, no final newline, NUL, invalid UTF-8, unclosed
/// brackets, fences and quotes, YAML of the wrong shape.
fn special_notes() -> Vec<(String, Vec<u8>)> {
    let texts: Vec<Vec<u8>> = [
        &b""[..],
        b"---",
        b"---\n",
        b"---\n---",
        b"---\n---\n",
        b"---\n---\n---\n",
        b"--- \n",
        b"   ",
        b"\n\n\n",
        b"\t\n \r\n",
        "\u{FEFF}".as_bytes(),
        "\u{FEFF}---\ntitle: x\n---\n".as_bytes(),
        "\u{FEFF}\u{FEFF}# x\n".as_bytes(),
        b"\r",
        b"\r\r\r",
        b"\r\n",
        b"---\r\ntitle: x\r\n---\r\n# x\r\n- [fact] y #stated (by:alex 2026-11-01) (2026-11-01)\r\n",
        b"---\rtitle: x\r---\r# x\r- [fact] y\r",
        b"# x\n- [fact] no final newline #stated (by:alex 2026-11-01) (2026-11-01)",
        b"\0",
        b"# a\0b\n- [fact] \0 #stated (by:alex 2026-11-01) (2026-11-01)\n",
        b"---\ntitle: \0\n---\n",
        b"\xff\xfe\xfd",
        b"# \xc3\n- [fact] \xe2\x82 x #stated (by:alex 2026-11-01) (2026-11-01)\n",
        b"---\ntitle: \xf0\x9f\n---\n# \xed\xa0\x80\n",
        b"- [fact] caf\xc3 #stated (by:al\xffex 2026-11-01) (2026-11-01)\n- relates_to [[\xff]]\n",
        b"---\ntitle: [unclosed\n---\n",
        b"---\ntitle: \"unclosed\n---\n",
        b"---\ntitle: 'x\n",
        b"---\ntitle: x\n",
        b"---\n: \n---\n",
        b"---\n- a\n- b\n---\n",
        b"---\n[1, 2]\n---\n",
        b"---\nnull\n---\n",
        b"---\ntitle: &a [*a]\n---\n",
        b"---\ntitle: !!binary aGk=\ntags: !!set {a, b}\n---\n",
        b"---\ntags: 99999999999999999999999\ndate: 99999-99-99\nupdated: -1\n---\n",
        b"---\ntitle:\n  - a\n  - {b: c}\ntype: [1]\ntags: {a: b}\n---\n",
        b"- [fact",
        b"- [",
        b"- [[",
        b"[[",
        b"]]",
        b"[[]]",
        b"[[#]]",
        b"[[|]]",
        b"[[#^]]",
        b"- relates_to [[",
        b"- relates_to [[a",
        b"- relates_to [[]]\n- [] [[x]]\n- [ ] y\n",
        b"(by:",
        b"- [fact] x (by:",
        b"- [fact] x (by:alex",
        b"- [fact] x (by:alex 9999-99-99)",
        b"- [fact] x (by:alex 2026-02-30) (2026-13-01)",
        b"- [fact] x (by:alex 0000-00-00) (99999-01-01) (-0001-01-01)",
        b"- [fact] x #stated (by:alex 2026-11-01) (unsourced - ) (2026-11-01)\n",
        b"- [fact] x ^",
        b"- [fact] x ^000000000000",
        b"- [fact] x ^000000000000 ^000000000000\n- [fact] y ^000000000000\n",
        b"code://",
        b"- [fact] code://a@",
        b"- [fact] code://example.test/acme/hostile/src/lib.rs#L4294967295-4294967296@0000000",
        b"```\n- [fact] in a fence\n",
        b"~~~\n",
        b"#",
        b"##########",
        b"# ",
        b"#\xc3\xa9",
        b"<!--\n- [fact] in a comment\n",
        b"| a | b |\n|---|---|\n| [[x]] | - [fact] y |\n",
    ]
    .iter()
    .map(|b| b.to_vec())
    .collect();
    texts
        .into_iter()
        .enumerate()
        .map(|(i, text)| (format!("special/s{i:03}.md"), text))
        .collect()
}

/// Notes that are hostile by size: nested and repeated markers, one long line, many
/// lines, deep frontmatter.
fn large_notes() -> Vec<(String, Vec<u8>)> {
    let mut texts: Vec<Vec<u8>> = Vec::new();
    for (unit, times) in [
        ("[", 5_000),
        ("[[", 3_000),
        ("]]", 3_000),
        ("(", 5_000),
        ("#", 5_000),
        ("- ", 5_000),
        ("---\n", 2_000),
        ("> ", 3_000),
        ("`", 3_000),
        ("\u{301}", 5_000),
        ("- [fact] ", 2_000),
        ("(by:alex 2026-11-01) ", 2_000),
    ] {
        texts.push(unit.repeat(times).into_bytes());
    }
    texts.push(format!("# {}\n", "x".repeat(1_000_000)).into_bytes());
    texts.push(
        format!(
            "- [fact] {} #stated (by:alex 2026-11-01) (2026-11-01)\n",
            "\u{1F600}".repeat(100_000)
        )
        .into_bytes(),
    );
    texts.push(
        "- [fact] a #stated (by:alex 2026-11-01) (2026-11-01)\n"
            .repeat(20_000)
            .into_bytes(),
    );
    texts.push("\n".repeat(200_000).into_bytes());
    texts.push(format!("---\n{}---\n", "a: [\n".repeat(2_000)).into_bytes());
    texts.push(format!("---\ntitle: {}\n---\n", "[".repeat(2_000)).into_bytes());
    texts
        .into_iter()
        .enumerate()
        .map(|(i, text)| (format!("large/l{i:03}.md"), text))
        .collect()
}

/// Notes with every tricky character at every marker a note parser cares about: as the
/// first and last bytes of a file, inside the frontmatter, and in each kind of line.
fn boundary_notes() -> Vec<(String, Vec<u8>)> {
    let mut out = Vec::new();
    let mut n = 0;
    for t in TRICKY {
        for m in MARKERS {
            // The first and the last byte of the file, no final newline.
            out.push((
                format!("edge/e{n:04}.md"),
                format!("{m}{t} body {t}{m}").into_bytes(),
            ));
            out.push((
                format!("front/f{n:04}.md"),
                format!("---\ntitle: {t}{m}\ntype: {m}{t}\ntags: [{t}{m}, a]\n---\n# {m}{t}\n- [fact] {t}{m} #stated (by:alex 2026-11-01) (2026-11-01)\n").into_bytes(),
            ));
            n += 1;
        }
    }
    let templates: Vec<fn(&str) -> String> = vec![
        |s| format!("- [fact] {s} #stated (by:alex 2026-11-01) (2026-11-01)\n"),
        |s| format!("- [{s}] x{s} #{s} (by:{s} 2026-11-01) ({s})\n"),
        |s| {
            format!(
                "- relates_to [[{s}]]\n- part_of [[{s}#{s}]]\n- [fact] [[{s}|{s}]] code://{s}@{s} #{s} ^{s}\n"
            )
        },
        |s| format!("## {s}\n{s}\n### {s}#\n"),
        |s| {
            format!(
                "- [fact] see code://example.test/acme/hostile/src/lib.rs#{s}@{s} #stated (by:alex 2026-11-01) (unsourced - {s}) (2026-11-01)\n"
            )
        },
    ];
    let strings = boundary_strings();
    for (k, template) in templates.iter().enumerate() {
        for (c, chunk) in strings.chunks(25).enumerate() {
            let body: String = chunk.iter().map(|s| template(s)).collect();
            out.push((
                format!("lines/t{k}/c{c:03}.md"),
                format!("# Lines {k} {c}\n\n{body}").into_bytes(),
            ));
        }
    }
    out
}

/// A root with the given notes in its vault, indexed. Its one repository is small.
fn note_fixture(notes: &[(String, Vec<u8>)]) -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    repo.commit("Add the price");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note("projects/pricing.md", NOTE_PRICING);
    for (rel, bytes) in notes {
        put_note(&t, rel, bytes);
    }
    let report = sync(&t).unwrap();
    assert!(!report.starts_with("error"), "{report}");
    Fixture { _tmp: tmp, t, repo }
}

/// Every read, link and append a client can make on each note, and searches for the
/// tricky characters and markers.
fn attack_notes(f: &Fixture, notes: &[(String, Vec<u8>)], searches: &[String], tally: &mut Tally) {
    let mut ctx = session(&f.t);
    for (i, (rel, bytes)) in notes.iter().enumerate() {
        for args in [
            json!({"note": rel}),
            json!({"note": rel, "verbosity": "detailed"}),
            json!({"note": rel, "lines": [1, 1]}),
            json!({"note": rel, "lines": [2, 4], "max_lines": 1}),
            json!({"note": rel, "lines": [1, u64::MAX]}),
            json!({"note": rel, "lines": [u64::from(u32::MAX), u64::from(u32::MAX) + 1]}),
        ] {
            tally.call(&mut ctx, "read", &args);
        }
        for args in [
            json!({"note": rel, "verbosity": "detailed"}),
            json!({"note": rel, "direction": "in", "depth": 5}),
            json!({"note": rel, "group_by": "kind"}),
        ] {
            tally.call(&mut ctx, "links", &args);
        }
        if i % 7 == 0 {
            let text = String::from_utf8_lossy(bytes);
            let sample: String = text
                .chars()
                .filter(|c| *c != '\n' && *c != '\r')
                .take(60)
                .collect();
            let sample = if sample.trim().is_empty() {
                "x".to_string()
            } else {
                sample
            };
            tally.call(
                &mut ctx,
                "note_append",
                &json!({
                    "note": rel,
                    "expected_checksum": exograph::util::note_checksum(bytes),
                    "observations": [{"category": "fact", "text": format!("about {sample}"), "provenance": "hunch"}],
                    "relations": [{"type": "relates_to", "target": sample}],
                    "model": "example/model-1"
                }),
            );
        }
    }
    for query in searches {
        for args in [
            json!({"query": query, "scope": ["notes"]}),
            json!({"query": query, "scope": ["notes"], "mode": "literal", "verbosity": "detailed"}),
            json!({"query": query, "scope": ["notes"], "mode": "regex", "case_sensitive": true}),
        ] {
            tally.call(&mut ctx, "search", &args);
        }
    }
    for args in [
        json!({}),
        json!({"verbosity": "detailed"}),
        json!({"node": "person/alex"}),
        json!({"node": "person/alex", "verbosity": "detailed"}),
    ] {
        tally.call(&mut ctx, "map", &args);
    }
    tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
}

/// The queries tried against hostile notes: each tricky character, each marker, and the
/// two together.
fn note_queries() -> Vec<String> {
    let mut out: Vec<String> = TRICKY.iter().map(|t| (*t).to_string()).collect();
    out.extend(MARKERS.iter().map(|m| (*m).to_string()));
    for t in TRICKY {
        for m in ["#", "[[", "]]", "(by:", "@", ":", "-", "|"] {
            out.push(format!("{t}{m}"));
            out.push(format!("{m}{t}"));
        }
    }
    out
}

/// Fast evidence: the whole-file oddities index, and every tool answers on them.
#[test]
fn special_note_files_index_and_every_note_tool_answers() {
    let notes = special_notes();
    let f = note_fixture(&notes);
    let mut tally = Tally::default();
    let queries: Vec<String> = ["fact", "\u{FEFF}", "\0", "x", "[[", "\u{1F600}", "\u{301}"]
        .iter()
        .map(|s| (*s).to_string())
        .collect();
    attack_notes(&f, &notes, &queries, &mut tally);
    tally.assert_no_panic("special notes");
    assert!(
        tally.answers > notes.len(),
        "few calls answered: {}",
        tally.answers
    );
}

#[test]
#[ignore = "audit P0 evidence, slow: notes of 1 MB, of 200,000 lines and of 5,000 nested markers"]
fn large_note_files_index_and_every_note_tool_answers() {
    let notes = large_notes();
    let f = note_fixture(&notes);
    let mut tally = Tally::default();
    let queries: Vec<String> = ["fact", "x", "[[", "\u{1F600}", "\u{301}", "(by:"]
        .iter()
        .map(|s| (*s).to_string())
        .collect();
    attack_notes(&f, &notes, &queries, &mut tally);
    tally.assert_no_panic("large notes");
    assert!(
        tally.answers > notes.len(),
        "few calls answered: {}",
        tally.answers
    );
}

#[test]
#[ignore = "audit P0 evidence, slow: about 2,800 notes with tricky characters at every marker"]
fn boundary_note_files_index_and_every_note_tool_answers() {
    let notes = boundary_notes();
    let f = note_fixture(&notes);
    let mut tally = Tally::default();
    attack_notes(&f, &notes, &note_queries(), &mut tally);
    tally.assert_no_panic("boundary notes");
    assert!(
        tally.answers > notes.len(),
        "few calls answered: {}",
        tally.answers
    );
}

// ---------------------------------------------------------------------------
// Git data: commit messages, identities, dates, trailers, .mailmap, CODEOWNERS,
// authorship notes, diffs
// ---------------------------------------------------------------------------

/// Commits `message` byte for byte, as `author`, on top of `HEAD`, with whatever the
/// working tree holds: an object git writes without checking it, as a hostile
/// repository can hold. `author` and `committer` are the whole identity lines after the
/// keyword.
fn raw_commit(repo: &TestRepo, message: &[u8], author: &[u8], committer: &[u8]) -> String {
    repo.git(&["add", "--all"]);
    let tree = repo.git(&["write-tree"]).trim().to_string();
    let parent = repo.git(&["rev-parse", "HEAD"]).trim().to_string();
    let mut body = format!("tree {tree}\nparent {parent}\n").into_bytes();
    body.extend_from_slice(b"author ");
    body.extend_from_slice(author);
    body.extend_from_slice(b"\ncommitter ");
    body.extend_from_slice(committer);
    body.extend_from_slice(b"\n\n");
    body.extend_from_slice(message);
    let oid = repo
        .git_stdin(
            &[
                "hash-object",
                "-t",
                "commit",
                "-w",
                "--stdin",
                "--literally",
            ],
            &body,
        )
        .trim()
        .to_string();
    repo.git(&["update-ref", "refs/heads/main", &oid]);
    oid
}

/// Commit messages with tricky characters at every place a trailer or subject parser
/// cares about.
fn hostile_messages() -> Vec<Vec<u8>> {
    let mut out: Vec<Vec<u8>> = [
        &b""[..],
        b"\n",
        b"\n\n\n",
        b" ",
        b"Subject\n\n:",
        b"Subject\n\n:\n:\n-:\n",
        b"Subject\n\n:\n\n:\n\n",
        b"Subject\n\nCo-Authored-By:",
        b"Subject\n\nCo-Authored-By: <",
        b"Subject\n\nCo-Authored-By: >",
        b"Subject\n\nCo-Authored-By: ><",
        b"Subject\n\nCo-Authored-By: <>",
        b"Subject\n\nCo-Authored-By: a <b@c",
        b"Subject\n\nCo-Authored-By: \"",
        b"Subject\n\nCo-Authored-By: \"\" <>",
        b"Subject\n\nCo-Authored-By: a <@> <@>",
        b"Subject\n\nAssisted-by:",
        b"Subject\n\nAssisted-by: :",
        b"Subject\n\nAssisted-by: ::::",
        b"Subject\n\nAI-Assisted-By: /",
        b"Subject\n\nAssisted-by: a:b:c:d",
        b"Subject\n\n Co-Authored-By: x <y@z>",
        b"Subject\n\nCo-Authored-By: x <y@z>\n continued\n\tagain",
        b"Subject\n\n(cherry picked from commit )",
        b"Subject\n\n(cherry picked from commit ",
        b"Subject\r\n\r\nCo-Authored-By: x <y@z>\r\n",
        b"Subject\r\rCo-Authored-By: x <y@z>\r",
        b"Subject\n\nCo-Authored-By: Example Bot <bot[bot]@users.noreply.github.com>",
        b"Subject\n\nCo-Authored-By: 123+claude[bot]@users.noreply.github.com",
        b"Subject\n\nCo-Authored-By: + <+@+>",
        b"Subject\n\nCo-Authored-By: @ <@>",
        b"\xff\xfe\n\nCo-Authored-By: \xff <\xfe@x>",
        b"Sub\x00ject\n\nCo-Authored-By: a\x00b <c\x00@d>",
        b"Subject \xc3\n\nAssisted-by: \xe2\x82:\xf0\x9f",
    ]
    .iter()
    .map(|b| b.to_vec())
    .collect();
    for t in TRICKY {
        for m in [
            "<", ">", ":", "@", "-", "+", "(", ")", "[", "]", "\n", "\n\n", " ", "\"", "#",
        ] {
            out.push(format!("{t}{m}{t}\n\n{m}{t} body {t}{m}\n\nCo-Authored-By: {t}{m} <{m}{t}@example.test>\nAssisted-by: {t}{m}:{m}{t}\nAI-Assisted-By: {m}{t}/{t}{m}\n{t}{m}: {m}{t}").into_bytes());
        }
    }
    out.push(format!("Long\n\n{}", "Co-Authored-By: a <b@c>\n".repeat(10_000)).into_bytes());
    out.push(format!("{}\n", "x".repeat(200_000)).into_bytes());
    out.push(format!("Many\n\n{}", ":\n".repeat(20_000)).into_bytes());
    out
}

/// How many of [`hostile_identities`] come first and have a broken shape.
const BROKEN_IDENTITIES: usize = 22;

/// Identity lines as a hostile repository can write them: first
/// [`BROKEN_IDENTITIES`] whose shape is broken, then sound ones with tricky text.
fn hostile_identities() -> Vec<Vec<u8>> {
    let mut out: Vec<Vec<u8>> = [
        &b"Name <a@example.test> 99999999999999999999 +0000"[..],
        b"Name <a@example.test> 9223372036854775807 +9999",
        b"Name <a@example.test> -9223372036854775808 -9999",
        b"Name <a@example.test> 9223372036854775808 +0000",
        b"Name <a@example.test> -1 +0000",
        b"Name <a@example.test> 0 +0000",
        b"Name <a@example.test> 253402300800 +0000",
        b"Name <a@example.test> -62135596801 +0000",
        b"Name <a@example.test> 1767225600 +ZZZZ",
        b"Name <a@example.test> 1767225600 +99999999",
        b"Name <a@example.test> 1767225600",
        b"Name <a@example.test> abc +0000",
        b"Name <a@example.test>",
        b"Name <a@example.test",
        b"Name a@example.test 0 +0000",
        b"<a@example.test> 1767225600 +0000",
        b" <> 1767225600 +0000",
        b"<> <> 1767225600 +0000",
        b"",
        b"\xff\xfe <\xff@example.test> 1767225600 +0000",
        b"N\x00me <a\x00@example.test> 1767225600 +0000",
        b"Name <a@example.test> 1767225600 +0000 trailing junk",
    ]
    .iter()
    .map(|b| b.to_vec())
    .collect();
    for t in TRICKY {
        if *t == "\0" {
            continue;
        }
        for m in ["", "@", "+", "[bot]", " ", "\"", "-"] {
            out.push(format!("{t}{m} Na{t}me{m} <{t}{m}@{t}.test> 1767225600 +0000").into_bytes());
        }
    }
    out
}

/// `.mailmap` lines a careless or hostile hand writes.
fn hostile_mailmap() -> String {
    let mut lines: Vec<String> = [
        "<",
        ">",
        "<>",
        "<<>>",
        "><",
        "Name <",
        "Name >",
        "> <",
        "<a> <",
        "<a> >",
        "Name <a@b> <",
        "<a@b> <c@d> <e@f>",
        "A <a@b> B <c@d> C <e@f>",
        "#",
        "# <a@b>",
        "\t<a@b>\t<c@d>",
        "Proper <> <commit@example.test>",
        "<> <commit@example.test>",
        "Proper <proper@example.test> <>",
        "  <  >  <  >  ",
        "Ada Proper <ada@example.test> <ADA.OLD@EXAMPLE.TEST>",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .collect();
    for t in TRICKY {
        for m in ["<", ">", " ", "#"] {
            lines.push(format!(
                "{t}{m}Proper <{t}{m}@example.test> {m}{t} <{t}{m}x@example.test>"
            ));
            lines.push(format!("<{t}> <{m}{t}>"));
            lines.push(format!("{t}{m}{t}"));
        }
    }
    let mut text = lines.join("\n");
    text.push_str("\r\nCR Name <cr@example.test>\r<lone@example.test>\r");
    text
}

/// `CODEOWNERS` lines of the same kind.
fn hostile_codeowners() -> String {
    let mut lines: Vec<String> = [
        "*",
        "**",
        "[",
        "[Section]",
        "^[Section]",
        "[Section",
        "^[",
        "]",
        "* #",
        "#*",
        "/ @a",
        "// @a",
        "*** @a",
        "?*?*?* @a",
        "**/** @a",
        "\\#x @a",
        "src/ #comment @a",
        "* @a @a @a",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .collect();
    for t in TRICKY {
        lines.push(format!("{t}* @{t}"));
        lines.push(format!("*{t}? {t}@example.test"));
        lines.push(format!("/{t}/ @acme/{t}"));
        lines.push(format!("[{t}]"));
    }
    lines.push(format!("{} @deep", "*".repeat(5_000)));
    lines.push(format!("{} @deep", "*/".repeat(2_000)));
    lines.join("\n")
}

/// Authorship notes as a hostile or broken tool writes them.
fn hostile_ai_notes() -> Vec<String> {
    let json = "{\"schema_version\": \"authorship/3.0.0\", \"sessions\": {\"s_1\": {\"agent_id\": {\"tool\": \"x\", \"model\": \"m\"}}}, \"humans\": {\"h_1\": {\"author\": \"A <a@b>\"}}, \"prompts\": {\"p\": {}}}";
    let mut out: Vec<String> = vec![
        String::new(),
        "---".to_string(),
        "---\n".to_string(),
        format!("---\n{json}"),
        format!("src/lib.rs\n---\n{json}"),
        format!("src/lib.rs\n  s_1 0-0\n  s_1 5-1\n  s_1 -\n  s_1 1-\n  s_1 -1\n  s_1 a-b\n  s_1 ,,,\n  s_1 4294967295-4294967296\n  s_1 1-4294967295\n---\n{json}"),
        format!("\"src/lib.rs\n  s_1 1\n\"\n  h_1 2\n\"\"\n  p 3\n---\n{json}"),
        format!("  s_1 1-2\nsrc/lib.rs\n---\n{json}"),
        format!("src/lib.rs\n  s_1\n  \n\t\n---\n{json}"),
        format!("src/lib.rs\n  s_1::::: 1\n  :: 2\n  h_ 3\n  s_ 4\n---\n{json}"),
        "src/lib.rs\n  s_1 1\n---\n{\"schema_version\": 7}".to_string(),
        "src/lib.rs\n  s_1 1\n---\n{\"schema_version\": \"authorship/\", \"sessions\": [1], \"humans\": \"x\", \"prompts\": null}".to_string(),
        format!("src/lib.rs\n  s_1 1\n---\n{}{}", "[".repeat(200), "]".repeat(200)),
        format!("src/lib.rs\n  s_1 1\n---\n{json}\n---\n{json}"),
        format!("src/lib.rs\n  s_1 {}\n---\n{json}", "1,".repeat(20_000)),
        format!("{}\n  s_1 1\n---\n{json}", "a".repeat(10_000)),
    ];
    for t in TRICKY {
        out.push(format!("src/{t}.rs\n  s_{t}::t_{t} 1-2\n  h_{t} 3\n---\n{{\"schema_version\": \"authorship/{t}\", \"sessions\": {{\"s_{t}\": {{\"agent_id\": {{\"tool\": \"{t}\", \"model\": \"{t}\"}}}}}}, \"humans\": {{\"h_{t}\": {{\"author\": \"{t} <{t}@x>\"}}}}}}"));
    }
    out
}

/// File contents for diffs: line ends, missing final newlines, binary and invalid
/// UTF-8, changes at the first and the last line.
fn hostile_contents() -> Vec<Vec<u8>> {
    let mut out: Vec<Vec<u8>> = [
        &b""[..],
        b"\n",
        b"a",
        b"a\n",
        b"a\nb",
        b"a\r\nb\r\n",
        b"a\rb\r",
        b"\0\x01\x02",
        b"\xff\xfe\n\xc3\n",
        b"x\ny\nz\n",
        b"y\nz\n",
        b"x\ny\n",
        "\u{1F600}\n\u{E9}\n\u{301}".as_bytes(),
        "\u{FEFF}a\n".as_bytes(),
    ]
    .iter()
    .map(|b| b.to_vec())
    .collect();
    out.push("line\n".repeat(5_000).into_bytes());
    out.push(format!("{}x\n", "line\n".repeat(5_000)).into_bytes());
    out.push("x".repeat(300_000).into_bytes());
    out
}

/// A repository whose history is made of hostile git data, and a second one written
/// only with what `git commit` accepts, so that one broken object cannot hide the rest.
fn git_fixture() -> (tempfile::TempDir, TestRoot, Vec<(String, TestRepo)>) {
    let tmp = tempfile::tempdir().unwrap();
    // The repository `git commit` writes.
    let mut good = TestRepo::init(tmp.path().join("good"));
    good.write(".mailmap", hostile_mailmap());
    good.write(".github/CODEOWNERS", hostile_codeowners());
    good.write("CODEOWNERS", hostile_codeowners());
    good.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    let first = good.commit("Add the price");
    good.add_note("refs/notes/ai", &first, AI_NOTE);
    let contents = hostile_contents();
    for (i, message) in hostile_messages().iter().enumerate() {
        let content = &contents[i % contents.len()];
        good.write("src/changing.txt", content);
        good.write(
            &format!("src/{}.txt", i % 5),
            contents[(i * 7) % contents.len()].clone(),
        );
        let msg = String::from_utf8_lossy(message).replace('\0', "");
        let t = TRICKY[i % TRICKY.len()].replace('\0', "");
        let name = format!("{t}Na{t}me{t}");
        let email = format!("{t}{i}@example.test");
        good.git_stdin(&["add", "--all"], b"");
        good.git_stdin(
            &[
                "commit",
                &format!("--author={name} <{email}>"),
                "--quiet",
                "--allow-empty",
                "--allow-empty-message",
                "--no-verify",
                "--cleanup=verbatim",
                "-F",
                "-",
            ],
            msg.as_bytes(),
        );
        if i % 9 == 0 {
            let notes = hostile_ai_notes();
            let note = &notes[(i / 9) % notes.len()];
            let head = good.head();
            good.git_stdin(
                &[
                    "notes",
                    "--ref",
                    "refs/notes/ai",
                    "add",
                    "--force",
                    "-F",
                    "-",
                    &head.to_hex(),
                ],
                note.as_bytes(),
            );
        }
    }
    // Repositories of raw objects. An object the reader refuses stops the indexing of
    // its whole repository, so each identity whose shape is broken gets a repository
    // of its own; identities whose shape is sound but whose text is tricky share one,
    // and so do the hostile messages.
    let mut odd: Vec<(String, TestRepo)> = Vec::new();
    let plain = b"Plain <plain@example.test> 1767225600 +0000".to_vec();
    let messages = hostile_messages();
    let start = |name: &str| {
        let mut repo = TestRepo::init(tmp.path().join(name));
        repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
        repo.commit("Start");
        repo
    };
    for (i, identity) in hostile_identities().iter().enumerate() {
        let shared = i >= BROKEN_IDENTITIES;
        if !shared || i == BROKEN_IDENTITIES {
            odd.push((
                format!("example.test/odd/i{i:03}"),
                start(&format!("odd{i:03}")),
            ));
        }
        let (_, repo) = odd.last().unwrap();
        repo.write("src/odd.txt", &contents[i % contents.len()]);
        raw_commit(repo, &messages[i % messages.len()], identity, &plain);
        repo.write("src/odd2.txt", format!("{i}\n"));
        raw_commit(repo, b"Committer\n", &plain, identity);
    }
    let messages_repo = start("odd-messages");
    for (i, message) in messages.iter().enumerate() {
        messages_repo.write("src/raw.txt", &contents[i % contents.len()]);
        raw_commit(&messages_repo, message, &plain, &plain);
    }
    odd.push(("example.test/odd/messages".to_string(), messages_repo));
    let mut repos: Vec<(&str, &TestRepo)> = vec![(REPO, &good)];
    repos.extend(odd.iter().map(|(id, repo)| (id.as_str(), repo)));
    let t = TestRoot::new(tmp.path().join("root"), &repos);
    odd.insert(0, (REPO.to_string(), good));
    (tmp, t, odd)
}

/// Every history question, commit search and commit read a client can make of the two
/// repositories.
fn attack_history(t: &TestRoot, repos: &[(String, TestRepo)], tally: &mut Tally) {
    let mut ctx = session(t);
    let mut calls: Vec<(&str, Value)> = Vec::new();
    for (repo, _) in repos {
        let repo = repo.as_str();
        for first_parent in [true, false] {
            for verbosity in ["concise", "detailed"] {
                calls.push(("history", json!({"op": "log", "repo": [repo], "first_parent": first_parent, "verbosity": verbosity, "limit": 1000})));
            }
        }
        for group_by in ["repo", "path", "author", "month", "kind"] {
            calls.push((
                "history",
                json!({"op": "activity", "repo": [repo], "group_by": group_by, "limit": 1000}),
            ));
        }
        for kind in ["ai", "human", "mixed", "unknown"] {
            calls.push((
                "history",
                json!({"op": "log", "repo": [repo], "author": {"kind": kind}}),
            ));
            calls.push(("history", json!({"op": "activity", "repo": [repo], "group_by": "kind", "author": {"kind": kind}})));
        }
        for path in [
            "src/changing.txt",
            "src/odd.txt",
            "src/raw.txt",
            "src/0.txt",
            "src/lib.rs",
            ".mailmap",
            "CODEOWNERS",
        ] {
            calls.push((
                "history",
                json!({"op": "blame", "repo": [repo], "path": path}),
            ));
            calls.push(("history", json!({"op": "blame", "repo": [repo], "path": path, "lines": [1, 3], "verbosity": "detailed"})));
            calls.push((
                "history",
                json!({"op": "log", "repo": [repo], "path": path, "first_parent": false}),
            ));
        }
        calls.push(("map", json!({"node": repo, "verbosity": "detailed"})));
        calls.push((
            "map",
            json!({"node": format!("{repo}/src"), "verbosity": "detailed"}),
        ));
        calls.push(("status", json!({"repo": [repo], "verbosity": "detailed"})));
    }
    let mut queries: Vec<String> = vec![
        "Co-Authored-By".into(),
        "body".into(),
        "line".into(),
        "x".into(),
        ":".into(),
    ];
    queries.extend(TRICKY.iter().map(|t| (*t).to_string()));
    for t in TRICKY {
        queries.push(format!("{t}<"));
        queries.push(format!(":{t}"));
        queries.push(format!("{t}@"));
    }
    for q in &queries {
        for mode in ["literal", "regex"] {
            calls.push((
                "history",
                json!({"op": "pickaxe", "query": q, "mode": mode}),
            ));
            calls.push(("search", json!({"query": q, "mode": mode, "scope": ["commits", "diffs"], "verbosity": "detailed"})));
        }
        calls.push((
            "search",
            json!({"query": q, "scope": ["commits"], "group_by": "author"}),
        ));
        calls.push(("history", json!({"op": "log", "author": {"person": q}})));
        calls.push(("history", json!({"op": "log", "author": {"model": q}})));
        calls.push(("history", json!({"op": "log", "author": {"agent": q}})));
    }
    for (tool, args) in &calls {
        tally.call(&mut ctx, tool, args);
    }
    for (repo, source) in repos {
        let all = source.git(&["rev-list", "--all"]);
        for id in all.lines() {
            tally.call(&mut ctx, "read", &json!({"repo": repo, "commit": id}));
            tally.call(
                &mut ctx,
                "read",
                &json!({"repo": repo, "commit": id, "max_lines": 1}),
            );
            tally.call(
                &mut ctx,
                "read",
                &json!({"repo": repo, "commit": id, "path": "src/changing.txt", "max_lines": 3}),
            );
            tally.call(
                &mut ctx,
                "history",
                &json!({"op": "log", "repo": [repo], "until": id, "limit": 3}),
            );
        }
    }
}

/// Hostile git data indexes or is refused with an error, and the history tools answer.
#[test]
#[ignore = "audit P0 evidence, slow: 24 repositories of hostile commits indexed, then about 6,000 history calls"]
fn hostile_git_data_indexes_and_history_answers() {
    let (_tmp, t, repos) = git_fixture();
    let report = sync(&t).unwrap_or_else(|panic| panic!("{panic}"));
    for line in report.split("RepoSync { ").skip(1) {
        let short: String = line.chars().take(90).collect();
        let error = line
            .split("error: ")
            .nth(1)
            .map_or("", |e| e.split(" }").next().unwrap_or(""));
        eprintln!("sync: {short} ... error: {error}");
    }
    let mut tally = Tally::default();
    attack_history(&t, &repos, &mut tally);
    tally.assert_no_panic("git data");
    assert!(tally.answers > 200, "few calls answered: {}", tally.answers);
}

// ---------------------------------------------------------------------------
// Source files and manifests in a mirrored repository
// ---------------------------------------------------------------------------

/// One sample per supported language, from the extractor's own fixtures.
const SAMPLES: &[(&str, &str)] = &[
    ("rs", include_str!("../src/syntax/fixtures/sample.rs")),
    ("py", include_str!("../src/syntax/fixtures/sample.py")),
    ("js", include_str!("../src/syntax/fixtures/sample.js")),
    ("ts", include_str!("../src/syntax/fixtures/sample.ts")),
    ("tsx", include_str!("../src/syntax/fixtures/sample.tsx")),
    ("go", include_str!("../src/syntax/fixtures/sample.go")),
    ("java", include_str!("../src/syntax/fixtures/Sample.java")),
    ("c", include_str!("../src/syntax/fixtures/sample.c")),
    ("cpp", include_str!("../src/syntax/fixtures/sample.cpp")),
    ("cs", include_str!("../src/syntax/fixtures/Sample.cs")),
    ("rb", include_str!("../src/syntax/fixtures/sample.rb")),
];

/// For each language: empty, only a byte order mark, NUL, invalid UTF-8, CRLF, lone CR,
/// truncated at many places (also inside a character), deeply nested, one long line,
/// and definitions whose names hold the tricky characters.
fn hostile_sources() -> Vec<(String, Vec<u8>)> {
    let mut out = Vec::new();
    for (ext, sample) in SAMPLES {
        let bytes = sample.as_bytes();
        let mut add =
            |name: &str, content: Vec<u8>| out.push((format!("lang/{ext}/{name}.{ext}"), content));
        add("empty", Vec::new());
        add("bom", "\u{FEFF}".as_bytes().to_vec());
        add("bom_sample", [&b"\xEF\xBB\xBF"[..], bytes].concat());
        add("nul", [bytes, b"\0\0\0", bytes].concat());
        add(
            "invalid",
            [
                &bytes[..bytes.len() / 2],
                b"\xff\xfe\xc3",
                &bytes[bytes.len() / 2..],
            ]
            .concat(),
        );
        add("crlf", sample.replace('\n', "\r\n").into_bytes());
        add("cr", sample.replace('\n', "\r").into_bytes());
        add(
            "long",
            format!("{}\n{sample}", "x".repeat(500_000)).into_bytes(),
        );
        for cut in (1..bytes.len()).step_by(61) {
            add(&format!("cut{cut:05}"), bytes[..cut].to_vec());
        }
        for (unit, open, close) in [
            ("brace", "{", "}"),
            ("paren", "(", ")"),
            ("bracket", "[", "]"),
        ] {
            add(
                &format!("deep_{unit}"),
                format!("{}{}", open.repeat(20_000), close.repeat(20_000)).into_bytes(),
            );
            add(&format!("open_{unit}"), open.repeat(20_000).into_bytes());
        }
        let nested_fn = match *ext {
            "rs" => ("fn f() {", "}"),
            "py" => ("def f():\n", ""),
            "go" => ("func f() {", "}"),
            "rb" => ("def f\n", "end\n"),
            "c" | "cpp" => ("void f() {", "}"),
            _ => ("function f() {", "}"),
        };
        add(
            "deep_fn",
            format!("{}{}", nested_fn.0.repeat(3_000), nested_fn.1.repeat(3_000)).into_bytes(),
        );
        let mut tricky = String::new();
        for (i, t) in TRICKY.iter().enumerate() {
            let line = match *ext {
                "rs" => format!(
                    "pub fn a{t}{i}() {{ b{t}(); }}\nstruct S{t}{i};\nimpl S{t}{i} {{ fn m{t}(&self) {{}} }}\n"
                ),
                "py" => format!(
                    "def a{t}{i}():\n    b{t}()\nclass C{t}{i}:\n    def m{t}(self): pass\n"
                ),
                "go" => format!("func A{t}{i}() {{ B{t}() }}\ntype S{t}{i} struct{{}}\n"),
                "rb" => format!("def a{t}{i}\n  b{t}\nend\nclass C{t}{i}; end\n"),
                "java" | "cs" => format!("class C{t}{i} {{ void m{t}() {{ b{t}(); }} }}\n"),
                "c" | "cpp" => format!("void a{t}{i}(void) {{ b{t}(); }}\n"),
                _ => format!("function a{t}{i}() {{ b{t}(); }}\nclass C{t}{i} {{ m{t}() {{}} }}\n"),
            };
            tricky.push_str(&line);
        }
        add("tricky_names", tricky.into_bytes());
    }
    out
}

/// Manifests that are empty, malformed, of the wrong types, deeply nested, or hold the
/// tricky characters, under each name this code reads.
fn hostile_manifests() -> Vec<(String, Vec<u8>)> {
    let names = [
        "Cargo.toml",
        "package.json",
        "pyproject.toml",
        "setup.cfg",
        "go.mod",
        "pom.xml",
        "Gemfile",
        "app.csproj",
        "app.gemspec",
        "requirements.txt",
        "requirements/dev.txt",
    ];
    let mut bodies: Vec<Vec<u8>> = [
        &b""[..],
        b"\n",
        b"\xEF\xBB\xBF",
        b"\0",
        b"\xff\xfe",
        b"{",
        b"[",
        b"<",
        b"(",
        b"\"",
        b"[package]\nname = 5\nversion = []\n[dependencies]\nserde = 7\nx = { path = 3 }\n[workspace]\nmembers = \"x\"\n",
        b"[dependencies]\n\"\" = \"\"\n\"\\u0000\" = \"1\"\n",
        b"{\"name\": {\"a\": 1}, \"dependencies\": [1, 2], \"devDependencies\": \"x\", \"workspaces\": 7, \"bin\": [], \"main\": null}",
        b"{\"dependencies\": {\"\": \"\", \"a\": 1, \"b\": null, \"c\": {}}}",
        b"[1, 2, 3]",
        b"null",
        b"[project]\nname = []\ndependencies = \"x\"\n[tool.poetry.dependencies]\npython = 3\n",
        b"[metadata]\nname\n[options]\ninstall_requires =\n  ==\n  [\n",
        b"module\n",
        b"module \"\nrequire (\n",
        b"require ( x v1\n",
        b"module a\nrequire a\nreplace => \ngo 99999999999999999999\n",
        b"<project><dependencies><dependency>",
        b"<project><artifactId><![CDATA[</artifactId>",
        b"<?xml version=\"1.0\"?><!DOCTYPE a [<!ENTITY b \"c\">]><project>&b;</project>",
        b"<Project><ItemGroup><PackageReference Include=\"\" Version=\"\"/><PackageReference/></ItemGroup></Project>",
        b"gem\ngem \"\ngem ''\ngem 'a', \ngroup :x do\n",
        b"Gem::Specification.new do |s|\n  s.add_dependency\n  s.add_dependency(\n",
        b"==\n-r\n-r \n-e\n-e .\npkg[extra\npkg @ \n--index-url\n\\\n# \n;python_version<'3'\n",
    ]
    .iter()
    .map(|b| b.to_vec())
    .collect();
    bodies.push(format!("{}{}", "[".repeat(10_000), "]".repeat(10_000)).into_bytes());
    bodies.push(format!("{}{}", "{\"a\":".repeat(5_000), "}".repeat(5_000)).into_bytes());
    bodies.push("<a>".repeat(10_000).into_bytes());
    bodies.push(format!("[dependencies]\n{}", "x = \"1\"\n".repeat(30_000)).into_bytes());
    bodies.push(format!("name = \"{}\"\n", "x".repeat(100_000)).into_bytes());
    for t in TRICKY {
        bodies.push(
            format!("[package]\nname = \"{t}\"\n[dependencies]\n\"{t}\" = \"{t}\"\n").into_bytes(),
        );
        bodies.push(
            format!("{{\"name\": \"{t}\", \"dependencies\": {{\"{t}\": \"{t}\"}}}}").into_bytes(),
        );
        bodies.push(format!("module {t}\nrequire {t} v{t}\n{t}\n").into_bytes());
        bodies.push(format!("{t}=={t}\n{t}[{t}]>={t}\n").into_bytes());
        bodies.push(format!("<project><artifactId>{t}</artifactId><dependency><artifactId>{t}</artifactId></dependency></project>").into_bytes());
        bodies.push(format!("gem '{t}', '{t}'\n").into_bytes());
    }
    let mut out = Vec::new();
    for (i, body) in bodies.iter().enumerate() {
        for name in names {
            out.push((format!("manifests/m{i:03}/{name}"), body.clone()));
        }
    }
    out
}

/// Code-reading calls on each hostile file and directory, and searches and symbol
/// questions for the tricky names.
fn attack_code(t: &TestRoot, files: &[(String, Vec<u8>)], tally: &mut Tally) {
    let mut ctx = session(t);
    let mut dirs = std::collections::BTreeSet::new();
    for (path, _) in files {
        if let Some((dir, _)) = path.rsplit_once('/') {
            dirs.insert(dir.to_string());
        }
        for args in [
            json!({"repo": REPO, "path": path}),
            json!({"repo": REPO, "path": path, "lines": [1, 1]}),
            json!({"repo": REPO, "path": path, "lines": [3, u64::MAX], "max_lines": 2}),
            json!({"repo": REPO, "path": path, "symbol": "f"}),
        ] {
            tally.call(&mut ctx, "read", &args);
        }
        tally.call(&mut ctx, "symbol", &json!({"op": "outline", "repo": [REPO], "path": path, "verbosity": "detailed", "limit": 1000}));
        tally.call(&mut ctx, "links", &json!({"repo": REPO, "path": path}));
    }
    for dir in &dirs {
        tally.call(
            &mut ctx,
            "map",
            &json!({"node": format!("{REPO}/{dir}"), "verbosity": "detailed"}),
        );
    }
    tally.call(
        &mut ctx,
        "map",
        &json!({"node": REPO, "verbosity": "detailed", "budget_tokens": 20000}),
    );
    tally.call(&mut ctx, "map", &json!({"verbosity": "detailed"}));
    let mut names: Vec<String> = vec![
        "f".into(),
        "a".into(),
        "m".into(),
        "S".into(),
        "C".into(),
        "price".into(),
    ];
    for (i, t) in TRICKY.iter().enumerate() {
        names.push(format!("a{t}{i}"));
        names.push(format!("b{t}"));
        names.push(format!("S{t}{i}.m{t}"));
        names.push(format!("C{t}{i}.m{t}"));
        names.push((*t).to_string());
    }
    for name in &names {
        for op in ["definitions", "references", "callers", "callees"] {
            tally.call(
                &mut ctx,
                "symbol",
                &json!({"op": op, "name": name, "depth": 5, "verbosity": "detailed"}),
            );
        }
        for mode in ["literal", "regex"] {
            tally.call(&mut ctx, "search", &json!({"query": name, "mode": mode, "scope": ["code"], "verbosity": "detailed", "limit": 200}));
        }
    }
    for lang in [
        "rust",
        "python",
        "javascript",
        "typescript",
        "tsx",
        "go",
        "java",
        "c",
        "cpp",
        "c_sharp",
        "ruby",
    ] {
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "f", "scope": ["code"], "lang": [lang], "group_by": "path"}),
        );
        tally.call(&mut ctx, "search", &json!({"query": "(", "mode": "literal", "scope": ["code"], "lang": [lang], "verbosity": "detailed"}));
    }
}

/// Indexing runs in a child process: a stack overflow ends the process that has it, and
/// it must not end this one. Returns the output of `exograph sync`.
fn sync_in_child(t: &TestRoot) -> Output {
    exograph(&["sync", "--root", t.root.dir().to_str().unwrap()])
}

#[test]
#[ignore = "audit P0 evidence, slow: about 2,400 hostile source files and manifests indexed, then read, mapped and searched"]
fn hostile_sources_and_manifests_index_and_code_tools_answer() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let mut files = hostile_sources();
    files.extend(hostile_manifests());
    for (path, bytes) in &files {
        repo.write(path, bytes);
    }
    repo.commit("Hostile sources");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let out = sync_in_child(&t);
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        !died(&out),
        "exograph sync died: {:?}\n{stderr}",
        out.status
    );
    eprintln!(
        "sync: {:?} {}",
        out.status,
        String::from_utf8_lossy(&out.stdout)
            .chars()
            .take(1_000)
            .collect::<String>()
    );
    let mut tally = Tally::default();
    attack_code(&t, &files, &mut tally);
    tally.assert_no_panic("sources");
    assert!(
        tally.answers > files.len(),
        "few calls answered: {}",
        tally.answers
    );
}

// ---------------------------------------------------------------------------
// exograph.toml
// ---------------------------------------------------------------------------

/// Configs that are malformed, of the wrong types, or hold the tricky characters. Each
/// is read by `exograph call` in a child process.
fn hostile_configs() -> Vec<String> {
    let mut out: Vec<String> = [
        "", "\u{FEFF}", "\0", "schema = 2", "schema = 2\norganisation = \"\"", "schema = \"2\"",
        "schema = 99999999999999999999", "schema = -1", "schema = 2\norganisation = 5",
        "schema = 2\norganisation = \"acme\"\n[people]\nalex = 1", "schema = 2\norganisation = \"acme\"\n[people.\"\"]",
        "schema = 2\norganisation = \"acme\"\n[people.alex]\nteams = [1, \"\", \"*\", \"../x\"]",
        "schema = 2\norganisation = \"acme\"\n[[repo]]\nurl = 5", "schema = 2\norganisation = \"acme\"\n[[repo]]\nurl = \"\"\nid = \"\"",
        "schema = 2\norganisation = \"acme\"\n[[repo]]\nurl = \"--upload-pack=x\"\nid = \"a/b/c\"\nrefs = []",
        "schema = 2\norganisation = \"acme\"\n[[repo]]\nurl = \"x\"\nid = \"a/b/c\"\nrefs = [\"\", \"*\", \"--x\"]",
        "schema = 2\norganisation = \"acme\"\n[agents.x]\nowner = \"\"", "schema = 2\norganisation = \"acme\"\n[agents.x]\nowner = \"person:\"",
        "schema = 2\norganisation = \"acme\"\n[hosted]\ncommit_seconds = -1", "schema = 2\norganisation = \"acme\"\n[hosted]\ncommit_seconds = 18446744073709551616",
        "schema = 2\norganisation = \"acme\"\n[index]\nmax_text_bytes = 0", "schema = 2\norganisation = \"acme\"\n[index]\nmax_text_bytes = -1",
        "[[", "a = [", "a = \"", "a = '''", "a = 1979-05-27T07:32:00Z\nb = 99999-99-99",
    ]
    .iter()
    .map(|s| (*s).to_string())
    .collect();
    for t in TRICKY {
        out.push(format!("schema = 2\norganisation = \"{t}\"\n[people.\"{t}\"]\nteams = [\"{t}\"]\n[agents.\"{t}\"]\nowner = \"person:{t}\"\n").replace('\0', "\\u0000"));
    }
    out.push(format!("{}{}", "a = [".repeat(5_000), "]".repeat(5_000)));
    out
}

#[test]
#[ignore = "audit P0 evidence, slow: about 50 hostile configs, each read by the binary"]
fn hostile_configs_are_refused_without_a_panic() {
    let mut deaths = Vec::new();
    for (i, config) in hostile_configs().iter().enumerate() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path().join("root");
        std::fs::create_dir_all(root.join("vaults/org")).unwrap();
        std::fs::write(root.join("exograph.toml"), config).unwrap();
        for (tool, args) in [("status", json!({})), ("search", json!({"query": "x"}))] {
            let out = cli_call(&root, tool, &args);
            if died(&out) {
                deaths.push(format!(
                    "config {i} {config:?} {tool}: {:?} {}",
                    out.status,
                    String::from_utf8_lossy(&out.stderr)
                ));
            }
        }
    }
    assert!(deaths.is_empty(), "{}", deaths.join("\n"));
}

// ---------------------------------------------------------------------------
// The finding, and what a panic does to the server
// ---------------------------------------------------------------------------

/// A root with one repository of three commits, indexed.
fn tiny_fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    for n in 0..3 {
        repo.write(
            "src/lib.rs",
            format!("pub fn price() -> u32 {{\n    {n}\n}}\n"),
        );
        repo.commit(&format!("Price {n}"));
    }
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let report = sync(&t).unwrap();
    assert!(!report.starts_with("error"), "{report}");
    Fixture { _tmp: tmp, t, repo }
}

/// The cursor a client writes from the first page of `history log`: the same as the
/// server issued, with its offset set to `offset`. The cursor is base64url of JSON and
/// is not signed, so this needs nothing the server keeps to itself.
fn forged_history_cursor(issued: &str, offset: u64) -> String {
    let mut wire = cursor_json(issued);
    wire["o"] = json!(offset);
    base64url(wire.to_string().as_bytes())
}

/// P0-07tb-1. `history` adds the commits of the page to the offset the cursor carries
/// with `+=` (`src/mcp/tools/history.rs:729`). With an offset near `u64::MAX` the
/// addition overflows: a panic in a build with overflow checks (debug builds, tests),
/// a silent wrap in a release build. The correct answer is a page or an
/// `invalid_argument` on `cursor`; every other tool saturates the same offset.
#[test]
fn a_history_cursor_with_a_huge_offset_gets_a_page_or_an_invalid_argument() {
    let f = tiny_fixture();
    let mut ctx = session(&f.t);
    let args = json!({"op": "log", "limit": 1});
    let first = call_tool(&mut ctx, "history", &args).unwrap();
    let issued = first["cursor"]
        .as_str()
        .expect("three commits, one per page")
        .to_string();
    let mut failures = Vec::new();
    for offset in [u64::MAX, u64::MAX - 1, u64::MAX - 2] {
        let mut call = args.clone();
        call["cursor"] = json!(forged_history_cursor(&issued, offset));
        record_panics();
        let outcome = catch_unwind(AssertUnwindSafe(|| call_tool(&mut ctx, "history", &call)));
        let places = panics_here();
        match outcome {
            Ok(Ok(_)) => {}
            Ok(Err(e)) if e.code() == "invalid_argument" => {}
            Ok(Err(e)) => failures.push(format!("offset {offset}: {} {e} at {places:?}", e.code())),
            Err(_) => failures.push(format!(
                "offset {offset}: a panic left call_tool at {places:?}"
            )),
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}

/// The smallest form of the finding, through the command line as a user runs it: the
/// debug binary answers the forged cursor with an `internal` error and prints the
/// panic on standard error. Evidence, and passes either way: it prints what it saw.
#[test]
fn the_command_line_shows_what_a_panic_in_a_tool_call_does() {
    let f = tiny_fixture();
    let root = f.t.root.dir().to_path_buf();
    let args = json!({"op": "log", "limit": 1});
    let first = cli_call(&root, "history", &args);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    let mut call = args.clone();
    call["cursor"] = json!(forged_history_cursor(
        first["cursor"].as_str().unwrap(),
        u64::MAX
    ));
    let out = cli_call(&root, "history", &call);
    let stderr = String::from_utf8_lossy(&out.stderr);
    eprintln!(
        "exograph call history with a forged cursor: exit {:?}\nstdout: {}\nstderr: {stderr}",
        out.status.code(),
        String::from_utf8_lossy(&out.stdout)
    );
    // The panic does not end the process: it is caught and answered.
    assert!(out.status.code().is_some(), "ended by a signal");
    assert_ne!(
        out.status.code(),
        Some(101),
        "the process died of the panic"
    );
}

/// One `exograph serve` over stdio, for the agent of the test roots.
struct Stdio {
    child: std::process::Child,
    stdin: Option<std::process::ChildStdin>,
    lines: std::sync::mpsc::Receiver<String>,
    stderr: std::sync::mpsc::Receiver<String>,
    next: u64,
}

impl Stdio {
    fn start(root: &Path) -> Stdio {
        use std::io::{BufRead, Read};
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root", root.to_str().unwrap()])
            .args([
                "--as",
                &format!("agent:{AGENT}"),
                "--for",
                &format!("person:{PRINCIPAL}"),
            ])
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let out = child.stdout.take().unwrap();
        let (tx, lines) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            for line in std::io::BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut err = child.stderr.take().unwrap();
        let (etx, stderr) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut text = String::new();
            let _ = err.read_to_string(&mut text);
            let _ = etx.send(text);
        });
        Stdio {
            child,
            stdin,
            lines,
            stderr,
            next: 1,
        }
    }

    fn send(&mut self, message: &Value) {
        use std::io::Write;
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next;
        self.next += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = self
                .lines
                .recv_timeout(std::time::Duration::from_secs(120))
                .expect("the server answers in time");
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        self.request("tools/call", json!({"name": tool, "arguments": arguments}))["result"].clone()
    }

    /// Closes standard input; the exit status and standard error.
    fn finish(mut self) -> (std::process::ExitStatus, String) {
        drop(self.stdin.take());
        let status = self.child.wait().unwrap();
        let stderr = self
            .stderr
            .recv_timeout(std::time::Duration::from_secs(60))
            .unwrap_or_default();
        (status, stderr)
    }
}

/// What a panic in a tool call does to a stdio server: the call is answered with an
/// error, the same process answers the next calls (the session lock is not left
/// poisoned), and it exits cleanly at the end of its input. Passes whether or not the
/// forged cursor still panics; it prints what it saw.
#[test]
fn a_panic_in_a_tool_call_leaves_the_stdio_server_answering() {
    let f = tiny_fixture();
    let mut server = Stdio::start(f.t.root.dir());
    let init = server.request(
        "initialize",
        json!({"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}}),
    );
    assert!(init.get("result").is_some(), "{init}");
    server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    let args = json!({"op": "log", "limit": 1});
    let first = server.call("history", args.clone());
    let issued = first["structuredContent"]["cursor"]
        .as_str()
        .expect("a cursor")
        .to_string();
    let mut forged = args.clone();
    forged["cursor"] = json!(forged_history_cursor(&issued, u64::MAX));
    let answer = server.call("history", forged);
    eprintln!("the forged cursor's answer: {answer}");
    let panicked = answer.to_string().contains("panicked");
    // The same process goes on answering, through the same session.
    for _ in 0..3 {
        let status = server.call("status", json!({}));
        assert_eq!(status["isError"], false, "{status}");
        let log = server.call("history", args.clone());
        assert_eq!(log["isError"], false, "{log}");
    }
    let (exit, stderr) = server.finish();
    eprintln!("exit {exit:?}; stderr: {stderr}");
    assert!(
        exit.success(),
        "the server did not exit cleanly: {exit:?}\n{stderr}"
    );
    if panicked {
        assert_eq!(answer["isError"], true, "{answer}");
        assert!(
            stderr.contains("panicked at"),
            "the panic is printed on standard error: {stderr}"
        );
    }
}

/// One `exograph serve --http` on a port the system picks, and a bearer token for it.
struct Hosted {
    child: std::process::Child,
    addr: String,
    token: String,
    session: Option<String>,
    next: u64,
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` in a body that is JSON or an event stream.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    if let Ok(v) = serde_json::from_str::<Value>(body)
        && v["id"] == json!(id)
    {
        return Some(v);
    }
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

impl Hosted {
    fn start(root: &Path) -> Hosted {
        use std::io::BufRead;
        let issued = exograph(&[
            "credential",
            "issue",
            "--root",
            root.to_str().unwrap(),
            "--as",
            &format!("agent:{AGENT}"),
            "--for",
            &format!("person:{PRINCIPAL}"),
        ]);
        assert!(
            issued.status.success(),
            "{}",
            String::from_utf8_lossy(&issued.stderr)
        );
        let issued: Value = serde_json::from_slice(&issued.stdout).unwrap();
        let token = issued["token"].as_str().unwrap().to_string();
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args([
                "serve",
                "--root",
                root.to_str().unwrap(),
                "--http",
                "127.0.0.1:0",
            ])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let err = child.stderr.take().unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            for line in std::io::BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                eprintln!("server: {line}");
                if tx.send(line).is_err() {
                    // Keep draining standard error after the address is known.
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
        Hosted {
            child,
            addr,
            token,
            session: None,
            next: 1,
        }
    }

    /// One POST to `/mcp`; the status, the session header and the body.
    fn post(&self, message: &Value, id: Option<u64>) -> (u16, Option<String>, String) {
        use std::io::{BufRead, Read, Write};
        let body = message.to_string();
        let mut stream = std::net::TcpStream::connect(&self.addr).unwrap();
        stream
            .set_read_timeout(Some(std::time::Duration::from_secs(120)))
            .unwrap();
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\nAuthorization: Bearer {}\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\n",
            self.addr,
            body.len(),
            self.token
        );
        if let Some(session) = &self.session {
            head.push_str(&format!(
                "Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n"
            ));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = std::io::BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let (mut chunked, mut length, mut session) = (false, None, None);
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            let (name, value) = l.split_once(':').unwrap();
            match name.to_ascii_lowercase().as_str() {
                "transfer-encoding" => chunked = value.trim().eq_ignore_ascii_case("chunked"),
                "content-length" => length = value.trim().parse::<usize>().ok(),
                "mcp-session-id" => session = Some(value.trim().to_string()),
                _ => {}
            }
        }
        let mut text = String::new();
        if chunked {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap() == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).unwrap();
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).unwrap();
                text.push_str(&String::from_utf8_lossy(chunk.get(..size).unwrap_or(&[])));
                if id.is_some_and(|id| message_with_id(&text, id).is_some()) {
                    break;
                }
            }
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            reader.read_exact(&mut bytes).unwrap();
            text = String::from_utf8_lossy(&bytes).into_owned();
        } else {
            reader.read_to_string(&mut text).unwrap();
        }
        (status, session, text)
    }

    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next;
        self.next += 1;
        let (status, session, body) = self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        );
        if self.session.is_none() {
            self.session = session;
        }
        (status, message_with_id(&body, id))
    }

    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let (status, message) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert_eq!(status, 200, "{message:?}");
        message.expect("an answer")["result"].clone()
    }
}

/// What a panic in a tool call does to an HTTP request: the request is answered with an
/// error and the same server and session answer the next requests. Passes whether or
/// not the forged cursor still panics; it prints what it saw.
#[test]
fn a_panic_in_a_tool_call_leaves_the_http_server_answering() {
    let f = tiny_fixture();
    let mut server = Hosted::start(f.t.root.dir());
    let (status, init) = server.request(
        "initialize",
        json!({"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "audit", "version": "0"}}),
    );
    assert_eq!(status, 200, "{init:?}");
    let (status, _, body) = server.post(
        &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        None,
    );
    assert_eq!(status, 202, "{body}");
    let args = json!({"op": "log", "limit": 1});
    let first = server.call("history", args.clone());
    let issued = first["structuredContent"]["cursor"]
        .as_str()
        .expect("a cursor")
        .to_string();
    let mut forged = args.clone();
    forged["cursor"] = json!(forged_history_cursor(&issued, u64::MAX));
    let answer = server.call("history", forged);
    eprintln!("the forged cursor's answer over HTTP: {answer}");
    if answer.to_string().contains("panicked") {
        assert_eq!(answer["isError"], true, "{answer}");
    }
    for _ in 0..3 {
        let status = server.call("status", json!({}));
        assert_eq!(status["isError"], false, "{status}");
        let log = server.call("history", args.clone());
        assert_eq!(log["isError"], false, "{log}");
    }
    assert!(
        server.child.try_wait().unwrap().is_none(),
        "the server ended"
    );
}

/// P0-07tb-2. `map` of a repository computes its churn window as
/// `head_time - 30 * 86_400` (`src/history/query.rs:1150`), where `head_time` is the
/// committer time of the head commit as the repository wrote it. A commit dated at the
/// smallest 64-bit time makes the subtraction overflow: a panic in a build with
/// overflow checks (debug builds, tests), a silent wrap in a release build. The correct
/// answer is a map, or an error of the contract.
#[test]
fn a_head_commit_at_the_smallest_time_gets_a_map_or_an_error() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    repo.commit("Start");
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    2\n}\n");
    let plain = b"Plain <plain@example.test> 1767225600 +0000";
    raw_commit(
        &repo,
        b"Dated at the smallest time\n",
        plain,
        b"Plain <plain@example.test> -9223372036854775808 +0000",
    );
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let report = sync(&t).unwrap();
    assert!(
        report.contains("error: None"),
        "the repository indexes: {report}"
    );
    let mut ctx = session(&t);
    let mut failures = Vec::new();
    for args in [
        json!({"node": REPO}),
        json!({"node": REPO, "verbosity": "detailed"}),
        json!({"node": format!("{REPO}/src"), "verbosity": "detailed"}),
    ] {
        record_panics();
        let outcome = catch_unwind(AssertUnwindSafe(|| call_tool(&mut ctx, "map", &args)));
        let places = panics_here();
        match outcome {
            Ok(Ok(_)) => {}
            Ok(Err(e)) if e.code() != "internal" => {}
            Ok(Err(e)) => failures.push(format!("{args}: {} {e} at {places:?}", e.code())),
            Err(_) => failures.push(format!("{args}: a panic left call_tool at {places:?}")),
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}
