//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "t": `src/text/`, `src/history/`, `src/mcp/`.
//! Written against commit 82c8c3f.
//!
//! The 96 lint hits of that group (80 `indexing_slicing`, 14 `string_slice`, 2
//! `expect_used`) are classified one by one in
//! `docs/audits/2026-12-p0-evidence/07ta-hits.tsv`. This file is the evidence behind the
//! table: hostile input is sent through the real surface (a repository that is indexed
//! by `sync_all`, a note in a vault, a tool call through `exograph::mcp::call_tool`, the
//! built binary over stdio, over HTTP and as `exograph call`), and every call must come
//! back as an answer or as an error of the contract. A panic inside a tool is caught by
//! the server and comes back as an `internal` error whose message says "panicked"
//! (`src/mcp/mod.rs`, line 421); a panic while indexing unwinds into the test. Either
//! one fails the test.
//!
//! - The tests that are not ignored are hostile cases the code handles correctly. They
//!   must pass.
//! - A test ignored with "audit P0 finding <id>" asserts the CORRECT behaviour and
//!   therefore FAILS on commit 82c8c3f. It is the reproducer of that finding.
//! - A test ignored with "audit P0 evidence, slow" starts the built binary; it passes,
//!   and it prints what the server did with a tool call that panicked.
//!
//! ```text
//! cargo test --locked --test audit_p0_07ta
//! cargo test --locked --test audit_p0_07ta -- --ignored
//! ```

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::OnceLock;
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::Error;
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::Oid;
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";

/// How long one answer of a started server may take. Generous: the machine is shared.
const ANSWER: Duration = Duration::from_secs(120);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

fn sync(t: &TestRoot) {
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
}

/// A session for the agent of the test roots acting for their person.
fn session(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

/// One tool call through the whole tool surface. The call may succeed or fail with an
/// error. It may not panic: a panic inside a tool comes back as an `internal` error
/// whose message is "tool <name> panicked: ...". An `internal` error that is not a
/// panic is outside this check; it is printed (run with `--nocapture` to see them).
fn call(ctx: &mut Ctx, tool: &str, args: &Value) -> Result<Value, Error> {
    let outcome = call_tool(ctx, tool, args);
    if let Err(e) = &outcome {
        assert!(!e.to_string().contains("panicked"), "{tool} {args}: {e}");
        if e.code() == "internal" {
            eprintln!("07ta note: an internal error that is not a panic: {tool} {args}: {e}");
        }
    }
    outcome
}

/// A call that must succeed.
fn ok(ctx: &mut Ctx, tool: &str, args: &Value) -> Value {
    call(ctx, tool, args).unwrap_or_else(|e| panic!("{tool} {args}: {e}"))
}

/// The error code of a call that must fail, with an error of the contract.
fn code(ctx: &mut Ctx, tool: &str, args: &Value) -> &'static str {
    match call(ctx, tool, args) {
        Ok(value) => panic!("{tool} {args} should fail, and answered {value}"),
        Err(e) => e.code(),
    }
}

/// `args` with more keys.
fn with(args: &Value, more: &Value) -> Value {
    let mut out = args.clone();
    for (key, value) in more.as_object().unwrap() {
        out[key] = value.clone();
    }
    out
}

/// Follows a call's cursors to the end and returns the number of pages.
fn page_through(ctx: &mut Ctx, tool: &str, args: &Value) -> usize {
    let mut page = ok(ctx, tool, args);
    let mut pages = 1;
    while page["more"] == json!(true) {
        let cursor = page["cursor"].clone();
        page = ok(ctx, tool, &with(args, &json!({ "cursor": cursor })));
        pages += 1;
        assert!(pages < 400, "paging does not end: {tool} {args}");
    }
    pages
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Base64 with the URL-safe alphabet and no padding, as a cursor is written.
fn b64_encode(bytes: &[u8]) -> String {
    let mut out = String::new();
    let mut bits = 0u32;
    let mut held = 0u32;
    for byte in bytes {
        bits = (bits << 8) | u32::from(*byte);
        held += 8;
        while held >= 6 {
            held -= 6;
            out.push(char::from(ALPHABET[((bits >> held) & 0x3f) as usize]));
        }
    }
    if held > 0 {
        out.push(char::from(ALPHABET[((bits << (6 - held)) & 0x3f) as usize]));
    }
    out
}

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let mut bits = 0u32;
    let mut held = 0u32;
    for c in text.bytes() {
        let value = ALPHABET
            .iter()
            .position(|a| *a == c)
            .unwrap_or_else(|| panic!("{text:?} is not base64url"));
        bits = (bits << 6) | value as u32;
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push(((bits >> held) & 0xff) as u8);
        }
    }
    out
}

/// The JSON a cursor carries. A cursor is not signed: it is base64url of a JSON object
/// with the format version `v`, the tool `t`, a digest of the arguments `a`, a digest of
/// the indexed heads `h`, the offset `o` and the tool's own state `s`.
fn cursor_json(cursor: &str) -> Value {
    serde_json::from_slice(&b64_decode(cursor))
        .unwrap_or_else(|e| panic!("{cursor:?} is not a cursor: {e}"))
}

/// A cursor a client made from one the server issued, by changing what it carries.
fn forged(cursor: &str, change: impl FnOnce(&mut Value)) -> String {
    let mut wire = cursor_json(cursor);
    change(&mut wire);
    b64_encode(wire.to_string().as_bytes())
}

/// The cursor of the first page of a call that has more than one page.
fn first_cursor(ctx: &mut Ctx, tool: &str, args: &Value) -> String {
    let page = ok(ctx, tool, args);
    assert_eq!(page["more"], true, "{tool} {args} has one page: {page}");
    page["cursor"].as_str().unwrap().to_string()
}

// ---------------------------------------------------------------------------
// The hostile repository
// ---------------------------------------------------------------------------

/// Every line form of `.mailmap`, and lines that are none of them: brackets that do
/// not close, that close before they open, that are empty or nested, and text of
/// several bytes a character on both sides of each bracket.
const MAILMAP: &str = "# a comment\n\
Proper Name <proper@example.test> <ada@example.test>\n\
<\n\
>\n\
><\n\
<>\n\
<<>>\n\
a < b\n\
\u{e9}<\u{e9}>\u{e9}<\u{e9}>\u{e9}\n\
Proper <only-open\n\
only-close> Proper\n\
<proper@example.test> Grace Old <grace.old@example.test>\n\
Grace \u{dc}n\u{ef}code <grace@example.test> Grace Old <grace.old@example.test> trailing \u{2603}\n\
\t<\u{2028}>\n\
\u{65e5}\u{672c}<\u{1f642}> <\u{1f642}\n";

/// Rule lines, and lines that are not rules: a pattern with no owner, a lone
/// backslash, an escaped space, sections, runs of `*` and `?`, and patterns in text of
/// several bytes a character.
const CODEOWNERS: &str = "# a comment\n\
*\n\
[Section]\n\
^[Optional]\n\
\\\n\
\\ \n\
\u{e9}* @owner\n\
src/**/*.rs @rust @rust\n\
/src/na\u{ef}ve/ @naive\n\
**\n\
*/*/*/* @deep\n\
??? @three\n\
a\\ b @spaced\n\
docs/* @docs\n\
/docs/ @docs2 # a comment\n\
*.txt\n\
#\n\
pattern-only\n\
***a***b***?*?* @stars\n\
src/*/\u{65e5}?.rs @han\n\
/src/price.rs/ @file-as-dir\n\
src/ @src\n\
src/pri*e.r? @glob\n\
/**/ @all\n";

const PRICE_V0: &str = "/// The price, \u{e9}t\u{e9} 2024.\n\
pub fn price() -> u32 {\n    tax() + 1\n}\n\n\
pub fn tax() -> u32 {\n    2 // \u{65e5}\u{672c}\u{8a9e}\n}\n\n\
pub struct Client;\n\n\
impl Client {\n    pub fn price(&self) -> u32 {\n        price()\n    }\n}\n";

const PRICE_V1: &str = "/// The price, \u{e9}t\u{e9} 2025.\n\
pub fn price() -> u32 {\n    tax() + 10\n}\n\n\
pub fn tax() -> u32 {\n    3 // \u{65e5}\u{672c}\n}\n\n\
pub struct Client;\n\n\
impl Client {\n    pub fn price(&self) -> u32 {\n        price()\n    }\n}\n";

/// Lines whose characters take one to four bytes, and whose lower-case form is longer
/// or shorter in bytes than they are (U+0130, U+1E9E, U+212A).
const MULTI_V0: &str = "\u{130}stanbul price\n\
STRASSE stra\u{df}e STRA\u{1e9e}E price\n\
\u{212a}elvin kelvin\n\
\u{65e5}\u{672c}\u{8a9e}\u{306e}\u{30c6}\u{30ad}\u{30b9}\u{30c8} price\n\
\u{1f642}\u{1f642} price\n\
e\u{301} combining price\n";

const MULTI_V1: &str = "\u{130}stanbul price\n\
STRASSE strasse STRA\u{1e9e}E price\n\
\u{212a}elvin kelvin\n\
\u{65e5}\u{672c}\u{306e}\u{30c6}\u{30ad}\u{30b9}\u{30c8} price\n\
\u{1f642} price\n\
e\u{301} combining price\n\
\u{1f642}";

/// A recognised authorship note with every odd shape: ranges that repeat, overlap, run
/// backwards, start at 0 or do not fit a number; several keys that claim the same first
/// line; keys filed under the wrong map; records that are not objects; a person with a
/// bracket that does not close.
const NOTE_RECOGNISED: &str = "src/price.rs\n\
  s_a::t_1 1-2,2-3,1-2,0-5,9-3,x,4294967295-4294967295,99999999999,-,3-,-3\n\
  h_b 1-2\n\
  h_b 1-1\n\
  zzz 1-9\n\
  h_wrong 1-1\n\
  s_x 1-1\n\
  s_a\n\
\tonly-key\n\
\"docs/a file.md\"\n\
  unknown 1\n\
\"\"\n\
  nokey 1\n\
\u{65e5}\u{672c}.rs\n\
  h_c 1,1,1\n\
---\n\
{\"schema_version\":\"authorship/3.0.0\",\
\"sessions\":{\"s_a\":{\"agent_id\":{\"tool\":\"\u{e9}\",\"model\":7}},\"h_wrong\":{\"author\":\"<\"}},\
\"humans\":{\"h_b\":{\"author\":\"\u{dc}n\u{ef} <\u{e9}\"},\"s_x\":5,\"h_c\":{\"author\":\"<>\"},\"h_d\":{\"author\":\">x<y\"}},\
\"prompts\":[1,2]}\n";

/// Commit messages. The trailer block is read from each.
const MESSAGES: [&str; 12] = [
    "Subject \u{e9}\n\nBody.\n\nCo-authored-by: <\nCo-authored-by: >x<\nCo-authored-by: \u{dc}n\u{ef} <\u{e9}@example.test>\nCo-authored-by: <>\nCo-authored-by: \"Quoted\" <q@example.test> trailing\nAssisted-by: \u{e9}:\u{fc}/\u{f6}\nAI-Assisted-By: <<>>\nCo-authored-by: a<b>c<d",
    ":\n\n:",
    "Subject\n\n \t \n\nKey: value\n continued\n(cherry picked from commit 0123)\n\nSigned-off-by: x",
    "\u{53ea}\u{6709}\u{4e3b}\u{9898}",
    "Co-authored-by: the subject is shaped like a trailer <x@example.test>",
    "s\n\nCo-authored-by:\nCo-authored-by:   \n-: x\nA-: <\u{feff}>\nAssisted-by: <",
    "Subject\n\nCo-authored-by: Claude <noreply@example.test>\n\nAssisted-by: codex:openai/gpt-5\n\nCo-authored-by: Grace Old <grace.old@example.test>",
    "Subject\n\nprose\nCo-authored-by: quoted in prose <p@example.test>",
    "Subject\n\n\n\n",
    "Subject\n\nCo-authored-by: \u{1f642}<\u{1f642}>\u{1f642}\nCo-authored-by: <\u{e9}\nCo-authored-by: \u{e9}>",
    "price \u{e9}-\u{fc} x \u{2026} \u{65e5}\u{672c}\u{8a9e} \u{30c6}\u{30b9}\u{30c8} a\"b\" c x*y - Co-authored-by: <",
    "Subject\n\nAssisted-by:\u{a0}\u{a0}\nAssisted-by: a:b:c:d/e/f\nAssisted-by: /\nAssisted-by: :",
];

struct Hostile {
    _tmp: tempfile::TempDir,
    t: TestRoot,
    /// Every commit of the first-parent chain of `main`, oldest first, and the commits
    /// of the merged branches.
    commits: Vec<Oid>,
    /// The first commit.
    first: Oid,
    /// The commit that changes the text files.
    changed: Oid,
    /// The commit that turns a file into a symbolic link and changes a mode.
    retyped: Oid,
}

fn build_hostile() -> Hostile {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    let mut commits = Vec::new();

    repo.write(".mailmap", MAILMAP);
    repo.write("CODEOWNERS", CODEOWNERS);
    repo.write("src/price.rs", PRICE_V0);
    repo.write(
        "src/na\u{ef}ve/\u{65e5}\u{672c}.rs",
        "pub fn \u{4fa1}\u{683c}() -> u32 {\n    1\n}\n",
    );
    repo.write("docs/multi.txt", MULTI_V0);
    repo.write("docs/crlf.txt", "one\r\ntwo\r\nthree");
    repo.write("docs/empty.txt", "");
    repo.write("docs/newlines.txt", "\n\n\n");
    repo.write("docs/latin1.txt", b"caf\xe9 one\ncaf\xe9 two\n");
    repo.write("bin/blob.bin", b"\x00\x01\x02\xff\n\x00price");
    repo.write("dup/a.txt", "the same price\nin two places\n");
    repo.write("dup/b.txt", "the same price\nin two places\n");
    repo.write("mode.sh", "#!/bin/sh\necho price\n");
    repo.write("kind", "a regular file, soon a link: price\n");
    let first = repo.commit("Add everything");
    commits.push(first);

    repo.write("src/price.rs", PRICE_V1);
    repo.write("docs/multi.txt", MULTI_V1);
    repo.write("docs/crlf.txt", "one\r\ntwo\r\nthree\r\n");
    repo.write("docs/empty.txt", "no longer empty");
    repo.write("docs/newlines.txt", "\n\n");
    repo.write("docs/latin1.txt", b"caf\xe9 one\ncaf\xe8 two\n\xff");
    repo.write("bin/blob.bin", b"\x00\x01\x02\xfe\n\x00price");
    let changed = repo.commit(MESSAGES[0]);
    commits.push(changed);

    repo.remove("kind");
    repo.symlink("kind", "docs/multi.txt");
    repo.set_executable("mode.sh");
    let retyped = repo.commit(MESSAGES[1]);
    commits.push(retyped);

    for (index, message) in MESSAGES.iter().enumerate().skip(2) {
        repo.write(
            "docs/log.txt",
            format!("entry {index} \u{e9}\nprice {index}\n"),
        );
        if index == 5 {
            repo.write("docs/empty.txt", "");
            repo.remove("docs/newlines.txt");
        }
        commits.push(repo.commit_as(
            message,
            if index % 2 == 0 {
                "Grace Old"
            } else {
                "\u{dc}n\u{ef} <odd>"
            },
            if index % 2 == 0 {
                "grace.old@example.test"
            } else {
                "\u{e9}@example.test"
            },
        ));
    }
    // A message that is empty.
    repo.write("docs/log.txt", "entry with no message\n");
    repo.git(&["add", "--all"]);
    repo.git(&[
        "commit",
        "--quiet",
        "--allow-empty-message",
        "--no-verify",
        "-m",
        "",
    ]);
    commits.push(repo.head());

    // A merge of one branch, then a merge of two at once.
    repo.branch("feature").checkout("feature");
    repo.write("docs/feature.txt", "feature price \u{e9}\n");
    commits.push(repo.commit("On the feature branch\n\nCo-authored-by: <"));
    repo.checkout("main");
    repo.write("docs/main.txt", "main price\n");
    commits.push(repo.commit("On main"));
    commits.push(repo.merge("feature", "Merge feature"));
    repo.branch("left").checkout("left");
    repo.write("docs/left.txt", "left price\n");
    commits.push(repo.commit("Left"));
    repo.checkout("main");
    repo.branch("right").checkout("right");
    repo.write("docs/right.txt", "right price\n");
    commits.push(repo.commit("Right"));
    repo.checkout("main");
    repo.git(&[
        "merge",
        "--quiet",
        "--no-ff",
        "--no-verify",
        "-m",
        "Merge two\n\nCo-authored-by: \u{e9} <",
        "left",
        "right",
    ]);
    commits.push(repo.head());
    repo.write("docs/multi.txt", MULTI_V0);
    commits.push(repo.commit("Back to the first text"));

    // Notes: one recognised and odd, and several that are not notes of the format.
    repo.add_note("refs/notes/ai", &first, NOTE_RECOGNISED);
    repo.add_note("refs/notes/ai", &changed, "---");
    repo.add_note("refs/notes/ai", &retyped, "x\n---");
    repo.add_note(
        "refs/notes/ai",
        &commits[3],
        "---\n{\"schema_version\":\"authorship/9\"}",
    );
    repo.add_note("refs/notes/ai", &commits[4], "model: example/model-1");
    repo.add_note("refs/notes/ai", &commits[5], "a\n---\n[1,2]");
    repo.add_note(
        "refs/notes/ai",
        &commits[6],
        "a\n  k 1\n---\n{\"schema_version\":\"authorship/3\",\"sessions\":7,\"humans\":null}",
    );

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    t.write_note(
        "pricing.md",
        &format!(
            "---\ntitle: Pricing\ntype: project\nlines: [1]\nnote: other.md\nchecksum: nope\n---\n# Pricing \u{e9}\n\n## Observations\n\n\
             - [fact] The price is here code://{REPO}/src/price.rs#price@{first} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
             - [fact] The text \u{65e5}\u{672c} is here code://{REPO}/docs/multi.txt#L2-L3@{first} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
             - [fact] Past the end code://{REPO}/docs/multi.txt#L900-L901@{first} #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
             - [idea] Another repository code://example.test/acme/claims/src/intake.rs@0123456789abcdef0123456789abcdef01234567 #hunch (by:claude 2026-10-02) (2026-10-02)\n\
             \n## Relations\n\n- depends_on [[Claims Intake]]\n"
        ),
    );
    sync(&t);
    Hostile {
        _tmp: tmp,
        t,
        commits,
        first,
        changed,
        retyped,
    }
}

/// The hostile root, built and indexed once for the whole file. Indexing it is itself
/// the first test: a panic while reading a commit message, the mailmap, a note or a
/// file would unwind out of `sync_all`.
fn hostile() -> &'static Hostile {
    static ROOT: OnceLock<Hostile> = OnceLock::new();
    ROOT.get_or_init(build_hostile)
}

// ---------------------------------------------------------------------------
// History: diffs, pickaxe, messages, trailers, mailmap, notes
// ---------------------------------------------------------------------------

/// `src/history/diff.rs` lines 45 to 274 (the line diff, its hunks and the cut of the
/// text), through `read` of a commit.
#[test]
fn the_diff_of_every_hostile_commit_is_served() {
    let h = hostile();
    let mut ctx = session(&h.t);
    for commit in &h.commits {
        let base = json!({"repo": REPO, "commit": commit.to_hex()});
        ok(&mut ctx, "read", &base);
        for more in [
            json!({"path": "docs/*"}),
            json!({"path": "src/**"}),
            json!({"path": "\u{e9}*"}),
            json!({"max_lines": 1}),
            json!({"lines": [1, 1]}),
            json!({"lines": [2, 7], "max_lines": 2}),
            json!({"lines": [4_000_000_000u32, 4_294_967_295u32]}),
            json!({"verbosity": "detailed"}),
        ] {
            let _ = call(&mut ctx, "read", &with(&base, &more));
        }
    }

    // What the diff says about the odd contents.
    let changed = ok(
        &mut ctx,
        "read",
        &json!({"repo": REPO, "commit": h.changed.to_hex(), "max_lines": 2000}),
    );
    let text = changed["text"].as_str().unwrap();
    assert!(text.contains("\\ No newline at end of file\n"), "{text}");
    assert!(text.contains("Binary files"), "{text}");
    assert!(text.contains("+\u{1f642} price\n"), "{text}");
    assert!(text.contains("-\u{1f642}\u{1f642} price\n"), "{text}");
    assert!(text.contains("diff --git a/docs/latin1.txt"), "{text}");

    let retyped = ok(
        &mut ctx,
        "read",
        &json!({"repo": REPO, "commit": h.retyped.to_hex()}),
    );
    let text = retyped["text"].as_str().unwrap();
    assert!(text.contains("deleted file mode 100644"), "{text}");
    assert!(text.contains("new file mode 120000"), "{text}");
    assert!(
        text.contains("old mode 100644\nnew mode 100755\n"),
        "{text}"
    );

    // A window of a diff is cut at line ends, never inside a character.
    let window = ok(
        &mut ctx,
        "read",
        &json!({"repo": REPO, "commit": h.changed.to_hex(), "path": "docs/multi.txt", "lines": [7, 9]}),
    );
    assert_eq!(
        window["text"].as_str().unwrap().lines().count(),
        3,
        "{window}"
    );
}

/// `src/history/diff.rs` line 274: a diff longer than the 200,000 lines one call reads
/// is cut inside the second file, at a line end, in text of two, three and four bytes
/// a character.
#[test]
fn a_diff_past_the_line_limit_is_cut_at_a_line_end() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    repo.write("a.txt", "x\n");
    repo.commit("First");
    repo.write("a.txt", "\u{e9}\n".repeat(150_000));
    repo.write("b.txt", "\u{65e5}\u{1f642}\n".repeat(100_000));
    let big = repo.commit("Two long files").to_hex();
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    sync(&t);
    let mut ctx = session(&t);
    let limit = u32::try_from(exograph::history::DIFF_TEXT_MAX_LINES).unwrap();

    let end = ok(
        &mut ctx,
        "read",
        &json!({"repo": REPO, "commit": big, "lines": [limit - 9, limit]}),
    );
    let text = end["text"].as_str().unwrap();
    assert_eq!(end["truncated"], true, "{end}");
    assert_eq!(text, "+\u{65e5}\u{1f642}\n".repeat(10), "{end}");
    assert_eq!(
        code(
            &mut ctx,
            "read",
            &json!({"repo": REPO, "commit": big, "lines": [limit + 1, limit + 2]})
        ),
        "not_indexed"
    );
    for more in [
        json!({}),
        json!({"max_lines": 1}),
        json!({"path": "b.txt", "lines": [100_000, 100_010]}),
        json!({"lines": [150_000, 150_012]}),
    ] {
        ok(
            &mut ctx,
            "read",
            &with(&json!({"repo": REPO, "commit": big}), &more),
        );
    }
}

/// `src/history/diff.rs` line 406 and `src/history/search.rs` lines 55 and 105: the
/// pickaxe and the `commits` and `diffs` scopes of `search`, with patterns in text of
/// several bytes a character.
#[test]
fn pickaxe_and_commit_search_take_any_pattern() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let literals = [
        "\u{e9}",
        "\u{65e5}\u{672c}\u{8a9e}",
        "\u{130}",
        "i\u{307}",
        "caf",
        "\u{fffd}",
        ".",
        "a b",
        "(",
        " ",
        "\t",
        "\u{e9}-\u{fc} x",
        " a",
        "a ",
        "\u{2026}",
        "\u{65e5}\u{672c}\u{8a9e} \u{30c6}\u{30b9}\u{30c8}",
        "Co-authored-by: <",
        "a\"b\" c",
        "x*y",
        "-",
        "price \u{e9}",
        "\u{1f642}\u{1f642} price",
        "\u{e9} \u{e9}",
        "\"",
        "\\",
        "\u{0}",
        "price\nprice",
    ];
    for literal in literals {
        for case_sensitive in [false, true] {
            let _ = call(
                &mut ctx,
                "history",
                &json!({"op": "pickaxe", "repo": [REPO], "query": literal, "verbosity": "detailed"}),
            );
            let _ = call(
                &mut ctx,
                "search",
                &json!({"query": literal, "mode": "literal", "scope": ["commits", "diffs"],
                        "case_sensitive": case_sensitive, "verbosity": "detailed"}),
            );
            let _ = call(
                &mut ctx,
                "search",
                &json!({"query": literal, "mode": "words", "scope": ["commits", "diffs"],
                        "case_sensitive": case_sensitive}),
            );
        }
    }
    let regexes = [
        "^$",
        "\u{e9}+",
        "\\bcaf",
        "(?i)\u{130}",
        "[^x]",
        "\\p{Han}+",
        "(?s).",
        "\\s",
        "$",
        "^",
        "(?m)^price$",
        "\\x{1F642}{2}",
        "(?-u:\\xff)",
    ];
    for regex in regexes {
        let _ = call(
            &mut ctx,
            "history",
            &json!({"op": "pickaxe", "repo": [REPO], "query": regex, "mode": "regex"}),
        );
        let _ = call(
            &mut ctx,
            "search",
            &json!({"query": regex, "mode": "regex", "scope": ["commits", "diffs"]}),
        );
    }
    assert_eq!(
        code(
            &mut ctx,
            "history",
            &json!({"op": "pickaxe", "repo": [REPO], "query": "(", "mode": "regex"})
        ),
        "invalid_argument"
    );
    // More words than the 32 the matcher tells apart, most of them on one line.
    let many: Vec<String> = (0..40).map(|i| format!("w{i}")).collect();
    let _ = call(
        &mut ctx,
        "search",
        &json!({"query": format!("price {}", many.join(" ")), "scope": ["commits", "diffs"]}),
    );
    // The pickaxe finds the character that takes four bytes, and says so on a line.
    let found = ok(
        &mut ctx,
        "history",
        &json!({"op": "pickaxe", "repo": [REPO], "query": "\u{1f642}\u{1f642} price", "verbosity": "detailed"}),
    );
    assert!(!found["commits"].as_array().unwrap().is_empty(), "{found}");
    // A search of messages finds the subject that is not ASCII.
    let found = ok(
        &mut ctx,
        "search",
        &json!({"query": "\u{53ea}\u{6709}\u{4e3b}\u{9898}", "mode": "literal", "scope": ["commits"]}),
    );
    assert_eq!(found["hits"].as_array().unwrap().len(), 1, "{found}");
}

/// `src/history/trailers.rs` (lines 159 to 327), `src/history/mailmap.rs` (61, 62),
/// `src/history/notes.rs` (161 to 278) and `src/history/query.rs` (296, 746): the
/// commits of the hostile repository were indexed, and every way of listing them
/// answers.
#[test]
fn log_blame_and_activity_answer_over_hostile_messages_mailmap_and_notes() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let log = json!({"op": "log", "repo": [REPO], "limit": 200, "verbosity": "detailed"});
    let all = ok(&mut ctx, "history", &log);
    // The first-parent chain of main: 18 commits, the two merges among them.
    assert_eq!(all["commits"].as_array().unwrap().len(), 18, "{all}");
    for more in [
        json!({"first_parent": false}),
        json!({"first_parent": true}),
        json!({"first_parent": false, "path": "docs/*"}),
        json!({"first_parent": false, "path": "docs/left.txt"}),
        json!({"first_parent": false, "path": "\u{65e5}*"}),
        json!({"path": "src/na\u{ef}ve/**"}),
        json!({"symbol": "price"}),
        json!({"author": {"kind": "ai"}}),
        json!({"author": {"kind": "human"}}),
        json!({"author": {"kind": "unknown"}}),
        json!({"author": {"kind": "mixed"}}),
        json!({"author": {"person": "\u{dc}n\u{ef}"}}),
        json!({"author": {"model": "\u{fc}/\u{f6}"}}),
        json!({"author": {"agent": "<"}}),
        json!({"since": h.first.to_hex()}),
        json!({"until": h.changed.to_hex(), "first_parent": false}),
        json!({"since": "2020-01-01", "until": "2100-01-01"}),
    ] {
        let _ = call(&mut ctx, "history", &with(&log, &more));
        page_through_or_fail(&mut ctx, &with(&with(&log, &more), &json!({"limit": 3})));
    }
    for group_by in ["repo", "path", "author", "month", "kind"] {
        for more in [
            json!({}),
            json!({"path": "docs/**"}),
            json!({"first_parent": false}),
        ] {
            let args = with(
                &json!({"op": "activity", "repo": [REPO], "group_by": group_by, "verbosity": "detailed"}),
                &more,
            );
            let _ = call(&mut ctx, "history", &args);
        }
    }
    for path in [
        "src/price.rs",
        "docs/multi.txt",
        "docs/crlf.txt",
        "docs/empty.txt",
        "docs/latin1.txt",
        "bin/blob.bin",
        "kind",
        "mode.sh",
        "src/na\u{ef}ve/\u{65e5}\u{672c}.rs",
        "nope",
        "docs",
    ] {
        for more in [
            json!({}),
            json!({"lines": [1, 1]}),
            json!({"lines": [2, 4_294_967_295u32]}),
            json!({"lines": [4_294_967_295u32, 4_294_967_295u32]}),
            json!({"verbosity": "detailed", "limit": 1}),
        ] {
            let args = with(&json!({"op": "blame", "repo": [REPO], "path": path}), &more);
            let _ = call(&mut ctx, "history", &args);
        }
    }
    // The trailers that name a contributor were read; the ones that name nobody and
    // the one quoted in prose were not.
    let names: Vec<&str> = all["commits"]
        .as_array()
        .unwrap()
        .iter()
        .flat_map(|commit| commit["contrib"].as_array().unwrap())
        .filter_map(|contrib| contrib["name"].as_str())
        .collect();
    assert!(names.contains(&"\u{dc}n\u{ef}"), "{names:?}");
    assert!(names.contains(&"\u{1f642}"), "{names:?}");
    assert!(
        !names.iter().any(|name| name.contains("quoted in prose")),
        "{names:?}"
    );
}

/// A list of commits paged to its end; an error of the contract is accepted (a filter
/// may match nothing), a panic is not.
fn page_through_or_fail(ctx: &mut Ctx, args: &Value) {
    let Ok(mut page) = call(ctx, "history", args) else {
        return;
    };
    let mut pages = 1;
    while page["more"] == json!(true) {
        let cursor = page["cursor"].clone();
        page = ok(ctx, "history", &with(args, &json!({ "cursor": cursor })));
        pages += 1;
        assert!(pages < 100, "paging does not end: {args}");
    }
}

// ---------------------------------------------------------------------------
// map and read
// ---------------------------------------------------------------------------

/// `src/history/mailmap.rs` line 227 and `src/mcp/tools/map/owners.rs` lines 79 to 93
/// (the owner rules), `src/mcp/tools/map.rs` line 330 (the budget) and
/// `src/mcp/tools/map/node.rs` line 99 (a caller's text cut for an error message).
#[test]
fn map_answers_over_hostile_owner_rules_and_node_names() {
    let h = hostile();
    let mut ctx = session(&h.t);
    for node in [
        String::new(),
        "example.test".to_string(),
        REPO.to_string(),
        format!("{REPO}/src"),
        format!("{REPO}/src/na\u{ef}ve"),
        format!("{REPO}/docs"),
        format!("{REPO}/dup"),
        format!("{REPO}/bin"),
        format!("{REPO}/src/price.rs"),
    ] {
        for budget in [200, 2000, 20000] {
            for verbosity in ["concise", "detailed"] {
                // A file is refused, a directory is described.
                let _ = call(
                    &mut ctx,
                    "map",
                    &json!({"node": node, "budget_tokens": budget, "verbosity": verbosity}),
                );
            }
        }
    }
    let owners = ok(
        &mut ctx,
        "map",
        &json!({"node": format!("{REPO}/src"), "budget_tokens": 20000, "verbosity": "detailed"}),
    );
    assert!(
        owners["owners"].to_string().contains("src/**/*.rs"),
        "{owners}"
    );

    // A node nobody has, long enough to be cut, with a two-byte, a three-byte and a
    // four-byte character across the 200th byte in turn.
    for wide in ["\u{e9}", "\u{65e5}", "\u{1f642}"] {
        for lead in 196..=200 {
            let name = format!("{}{}", "a".repeat(lead), wide.repeat(40));
            for node in [
                name.clone(),
                format!("{REPO}/{name}"),
                format!("{REPO}/src/{name}"),
                format!("example.test/{name}"),
            ] {
                assert_eq!(
                    code(&mut ctx, "map", &json!({ "node": node })),
                    "not_found",
                    "{node}"
                );
            }
        }
    }
}

/// `src/mcp/tools/read.rs` line 192: the lines of a file, cut at byte offsets.
#[test]
fn read_cuts_lines_of_any_text_at_line_ends() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let first = h.first.to_hex();
    // The file as it was at the first commit, by an anchor; `lines` counts lines of the
    // whole file.
    let line = |ctx: &mut Ctx, path: &str, lines: [u32; 2]| -> String {
        let value = ok(
            ctx,
            "read",
            &json!({"anchor": format!("code://{REPO}/{path}@{first}"), "lines": lines}),
        );
        value["text"].as_str().unwrap().to_string()
    };
    assert_eq!(
        line(&mut ctx, "docs/multi.txt", [1, 1]),
        "\u{130}stanbul price\n"
    );
    assert_eq!(
        line(&mut ctx, "docs/multi.txt", [4, 5]),
        "\u{65e5}\u{672c}\u{8a9e}\u{306e}\u{30c6}\u{30ad}\u{30b9}\u{30c8} price\n\u{1f642}\u{1f642} price\n"
    );
    assert_eq!(
        line(&mut ctx, "docs/multi.txt", [6, 4_294_967_295]),
        "e\u{301} combining price\n"
    );
    assert_eq!(line(&mut ctx, "docs/crlf.txt", [2, 3]), "two\r\nthree");
    assert_eq!(line(&mut ctx, "docs/crlf.txt", [3, 3]), "three");
    assert_eq!(line(&mut ctx, "docs/newlines.txt", [2, 3]), "\n\n");
    assert_eq!(
        line(&mut ctx, "src/na\u{ef}ve/\u{65e5}\u{672c}.rs", [1, 1]),
        "pub fn \u{4fa1}\u{683c}() -> u32 {\n"
    );

    for path in [
        "docs/multi.txt",
        "docs/crlf.txt",
        "docs/empty.txt",
        "docs/newlines.txt",
        "docs/latin1.txt",
        "bin/blob.bin",
        "kind",
        "mode.sh",
        "src/price.rs",
        "src/na\u{ef}ve/\u{65e5}\u{672c}.rs",
        "docs",
        "nope",
        "docs//multi.txt",
        "/docs/multi.txt/",
    ] {
        for more in [
            json!({}),
            json!({"lines": [1, 1]}),
            json!({"lines": [7, 7]}),
            json!({"lines": [3, 2]}),
            json!({"lines": [4_294_967_295u32, 4_294_967_295u32]}),
            json!({"lines": [1, 4_294_967_295u32], "max_lines": 1}),
            json!({"max_lines": 1, "verbosity": "detailed"}),
            json!({"symbol": "price"}),
            json!({"symbol": "Client.price", "lines": [1, 2]}),
            json!({"symbol": "\u{4fa1}\u{683c}", "verbosity": "detailed"}),
            json!({"ref": h.changed.to_hex()}),
            json!({"ref": h.retyped.to_hex(), "verbosity": "detailed"}),
        ] {
            let _ = call(
                &mut ctx,
                "read",
                &with(&json!({"repo": REPO, "path": path}), &more),
            );
        }
    }
    // Anchors: a span that runs backwards, starts at 0, or does not fit a number.
    for rest in [
        "/docs/multi.txt#L2-L3",
        "/docs/multi.txt#L9-L3",
        "/docs/multi.txt#L3-L2",
        "/docs/multi.txt#L0",
        "/docs/multi.txt#L4294967295",
        "/docs/multi.txt#L4294967296-L4294967297",
        "/docs/multi.txt#L99999999999999999999",
        "/docs/multi.txt#L6-L4294967295",
        "/docs/crlf.txt#L3",
        "/docs/empty.txt#L1",
        "/src/price.rs#price",
        "/src/price.rs#Client.price",
        "/src/na\u{ef}ve/\u{65e5}\u{672c}.rs#\u{4fa1}\u{683c}",
        "/src/price.rs#",
        "/#L1",
        "#L1",
        "",
    ] {
        for max_lines in [1, 400] {
            let _ = call(
                &mut ctx,
                "read",
                &json!({"anchor": format!("code://{REPO}{rest}@{first}"), "max_lines": max_lines}),
            );
        }
    }
    // The note, by lines.
    for more in [
        json!({}),
        json!({"lines": [1, 1]}),
        json!({"lines": [8, 9], "verbosity": "detailed"}),
        json!({"lines": [900, 901]}),
        json!({"max_lines": 1}),
    ] {
        let _ = call(
            &mut ctx,
            "read",
            &with(&json!({"note": "pricing.md"}), &more),
        );
    }
}

// ---------------------------------------------------------------------------
// search, symbol, links
// ---------------------------------------------------------------------------

/// `src/text/verify.rs` (106 to 187), `src/text/search.rs` (359 to 614),
/// `src/text/rank.rs` (88 to 291) and `src/mcp/tools/search.rs` (398 to 827): code
/// search over text of several bytes a character, in every mode, paged to the end.
#[test]
fn code_search_answers_for_any_pattern_and_pages_to_the_end() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let queries = [
        "price",
        "\u{130}stanbul",
        "istanbul",
        "i\u{307}stanbul",
        "\u{df}",
        "STRASSE",
        "stra\u{1e9e}e",
        "K",
        "\u{212a}",
        "kelvin",
        "\u{65e5}\u{672c}",
        "\u{1f642}",
        "\u{301}",
        "one",
        "caf",
        "three",
        "the same price",
        "price price price",
        "\u{e9}t\u{e9} 2024",
        "pub fn",
        "{",
        "\r",
        "e\u{301}",
        "\u{4fa1}\u{683c}",
    ];
    for query in queries {
        for mode in ["words", "literal", "regex"] {
            for case_sensitive in [false, true] {
                let args = json!({"query": query, "mode": mode, "scope": ["code"],
                                  "case_sensitive": case_sensitive});
                let Ok(found) = call(&mut ctx, "search", &args) else {
                    continue;
                };
                // Every hit names a line that exists.
                for hit in found["hits"].as_array().into_iter().flatten() {
                    let lines = &hit["loc"]["lines"];
                    assert!(lines[0].as_u64().unwrap() >= 1, "{hit}");
                }
                let _ = call(
                    &mut ctx,
                    "search",
                    &with(&args, &json!({"verbosity": "detailed", "limit": 3})),
                );
            }
        }
    }
    for regex in [
        "^",
        "$",
        ".*",
        "\\s",
        "[^a]",
        "(?s).",
        "\\n",
        "\\r?$",
        "^$",
        "(?m)$",
        "\\b",
        "\\B",
        "\\p{Han}",
        "(?-u:\\xe9)",
        "(?i)\u{212a}ELVIN",
        "price|\u{1f642}",
        "\u{1f642}*",
        "",
    ] {
        for more in [
            json!({}),
            json!({"verbosity": "detailed"}),
            json!({"group_by": "path"}),
        ] {
            let _ = call(
                &mut ctx,
                "search",
                &with(
                    &json!({"query": regex, "mode": "regex", "scope": ["code"]}),
                    &more,
                ),
            );
        }
    }
    let base = json!({"query": "price", "scope": ["code"]});
    for more in [
        json!({"group_by": "repo"}),
        json!({"group_by": "path"}),
        json!({"group_by": "lang"}),
        json!({"group_by": "kind"}),
        json!({"group_by": "author"}),
        json!({"kind": ["function"]}),
        json!({"kind": ["method"], "verbosity": "detailed"}),
        json!({"kind": ["\u{e9}"]}),
        json!({"lang": ["rust"]}),
        json!({"lang": ["\u{e9}"]}),
        json!({"path": "dup/*"}),
        json!({"path": "src/na\u{ef}ve/**"}),
        json!({"path": "\u{65e5}"}),
        json!({"ref": h.first.to_hex()}),
        json!({"ref": h.retyped.to_hex(), "verbosity": "detailed"}),
        json!({"as_of": h.changed.to_hex()}),
        json!({"as_of": "2023-11-15T00:00:00Z"}),
        json!({"scope": ["code", "notes", "commits", "diffs"]}),
        json!({"scope": ["code", "notes", "commits", "diffs"], "verbosity": "detailed", "limit": 200}),
    ] {
        let _ = call(&mut ctx, "search", &with(&base, &more));
    }
    // More words than the 32 the matcher tells apart, all on one line of one file.
    let words: Vec<String> = (0..40).map(|i| format!("w{i}")).collect();
    let _ = call(
        &mut ctx,
        "search",
        &json!({"query": words.join(" "), "scope": ["code"]}),
    );

    // The same content at two paths is two hits, and equal scores are ordered.
    let dup = ok(
        &mut ctx,
        "search",
        &json!({"query": "the same price", "mode": "literal", "scope": ["code"], "verbosity": "detailed"}),
    );
    let paths: Vec<&str> = dup["hits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|hit| hit["loc"]["path"].as_str().unwrap())
        .collect();
    assert_eq!(paths, ["dup/a.txt", "dup/b.txt"], "{dup}");

    // One hit a page, to the end, concise and detailed, alone and with every scope.
    for more in [
        json!({"limit": 1}),
        json!({"limit": 1, "verbosity": "detailed"}),
        json!({"limit": 2, "scope": ["code", "notes", "commits", "diffs"], "verbosity": "detailed"}),
        json!({"limit": 1, "group_by": "path"}),
    ] {
        let pages = page_through(&mut ctx, "search", &with(&base, &more));
        assert!(pages > 2, "{more}: {pages} pages");
    }
}

/// `src/mcp/tools/symbol.rs` line 612, and `src/mcp/rules.rs` line 69 for `outline`.
#[test]
fn symbol_answers_and_pages_with_detail() {
    let h = hostile();
    let mut ctx = session(&h.t);
    for op in ["definitions", "references", "callers", "callees"] {
        for name in [
            "price",
            "tax",
            "Client",
            "Client.price",
            "\u{4fa1}\u{683c}",
            "\u{e9}",
            ".",
            "::",
            "price.",
        ] {
            for more in [
                json!({}),
                json!({"verbosity": "detailed"}),
                json!({"verbosity": "detailed", "limit": 1}),
                json!({"depth": 5, "verbosity": "detailed"}),
                json!({"path": "src/**", "kind": ["function"]}),
                json!({"repo": [REPO], "ref": h.first.to_hex(), "verbosity": "detailed"}),
            ] {
                let args = with(&json!({"op": op, "name": name}), &more);
                if let Ok(page) = call(&mut ctx, "symbol", &args)
                    && page["more"] == json!(true)
                {
                    page_through(&mut ctx, "symbol", &args);
                }
            }
        }
    }
    let pages = page_through(
        &mut ctx,
        "symbol",
        &json!({"op": "definitions", "name": "price", "verbosity": "detailed", "limit": 1}),
    );
    assert_eq!(pages, 2, "price is defined twice");

    // `outline` reads one file of one repository.
    for repo in [
        json!([REPO]),
        json!(["*"]),
        json!(["example.test/*"]),
        json!([REPO, "example.test/acme/web"]),
        json!([]),
        json!([REPO, REPO]),
        json!([5]),
        json!(REPO),
        json!([""]),
        json!(["\u{e9}*"]),
    ] {
        for (tool, base) in [
            ("symbol", json!({"op": "outline", "path": "src/price.rs"})),
            ("history", json!({"op": "blame", "path": "src/price.rs"})),
        ] {
            let _ = call(&mut ctx, tool, &with(&base, &json!({ "repo": repo })));
        }
    }
    ok(
        &mut ctx,
        "symbol",
        &json!({"op": "outline", "repo": [REPO], "path": "src/price.rs", "verbosity": "detailed"}),
    );
    let _ = call(
        &mut ctx,
        "symbol",
        &json!({"op": "outline", "repo": [REPO], "path": "docs/latin1.txt"}),
    );
}

/// `src/mcp/tools/links.rs` line 385 (the line that states an edge) and
/// `src/mcp/readset.rs` lines 128 and 129 (every answer is walked for locations, the
/// note's own frontmatter and text included).
#[test]
fn links_answers_with_the_stating_lines() {
    let h = hostile();
    let mut ctx = session(&h.t);
    for base in [
        json!({"note": "pricing.md"}),
        json!({"repo": REPO}),
        json!({"repo": REPO, "path": "src/price.rs"}),
        json!({"repo": REPO, "path": "docs/multi.txt"}),
        json!({"repo": REPO, "symbol": "price"}),
    ] {
        for more in [
            json!({}),
            json!({"verbosity": "detailed"}),
            json!({"verbosity": "detailed", "limit": 1}),
            json!({"direction": "in", "verbosity": "detailed"}),
            json!({"direction": "out", "depth": 5, "verbosity": "detailed"}),
            json!({"group_by": "kind"}),
            json!({"group_by": "drift"}),
            json!({"kind": ["anchor", "relation", "evidence"], "verbosity": "detailed"}),
        ] {
            let args = with(&base, &more);
            if let Ok(page) = call(&mut ctx, "links", &args)
                && page["more"] == json!(true)
            {
                page_through(&mut ctx, "links", &args);
            }
        }
    }
    let detailed = ok(
        &mut ctx,
        "links",
        &json!({"note": "pricing.md", "verbosity": "detailed", "limit": 200}),
    );
    let edges = detailed["edges"].as_array().unwrap();
    assert!(edges.len() >= 4, "{detailed}");
    assert!(
        edges.iter().any(|edge| edge["text"]
            .as_str()
            .is_some_and(|text| text.contains("\u{65e5}\u{672c}"))),
        "{detailed}"
    );
    // The note itself, whose frontmatter holds keys shaped like a location.
    ok(
        &mut ctx,
        "read",
        &json!({"note": "pricing.md", "verbosity": "detailed"}),
    );
}

// ---------------------------------------------------------------------------
// Cursors
// ---------------------------------------------------------------------------

/// The paged calls of the hostile root, each with more than one page.
fn paged_calls() -> Vec<(&'static str, Value)> {
    vec![
        ("history", json!({"op": "log", "repo": [REPO], "limit": 1})),
        (
            "history",
            json!({"op": "log", "repo": [REPO], "limit": 1, "verbosity": "detailed"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "repo": [REPO], "query": "price", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO], "path": "src/price.rs", "limit": 1}),
        ),
        (
            "history",
            json!({"op": "activity", "repo": [REPO], "group_by": "path", "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["code"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["code", "commits"], "group_by": "path", "limit": 1}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "price", "limit": 1}),
        ),
        ("links", json!({"note": "pricing.md", "limit": 1})),
    ]
}

/// `src/mcp/cursor.rs` lines 190 to 228 (the decoder): text that is not a cursor is
/// `invalid_argument`, for every paged tool.
#[test]
fn text_that_is_not_a_cursor_is_refused() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let long = "A".repeat(100_000);
    let garbage = [
        "A",
        "AA",
        "AAA",
        "AAAA",
        "AAAAA",
        "====",
        "\u{e9}",
        "\u{1f642}\u{1f642}",
        "A B",
        "_-_-",
        "e30",
        "e30=",
        "bnVsbA",
        "W10",
        "MQ",
        "IiI",
        "/+/+",
        " ",
        "\n",
        "\u{0}",
        long.as_str(),
    ];
    for (tool, args) in paged_calls() {
        for text in garbage {
            assert_eq!(
                code(&mut ctx, tool, &with(&args, &json!({ "cursor": text }))),
                "invalid_argument",
                "{tool} {args} with cursor {:?}",
                &text[..text.len().min(12)]
            );
        }
        // JSON that is not what a cursor carries, well encoded.
        for wire in [
            json!({}),
            json!({"v": 1}),
            json!({"v": 2, "t": tool, "a": "", "h": "", "o": 0}),
            json!({"v": 1, "t": tool, "a": "", "h": "", "o": -1}),
            json!({"v": 1, "t": tool, "a": "", "h": "", "o": 1.5}),
            json!({"v": 1, "t": tool, "a": "", "h": "", "o": "1"}),
            json!({"v": 1, "t": tool, "a": "", "h": "", "o": 18446744073709551615u64}),
            json!({"v": 4294967296u64, "t": tool, "a": "", "h": "", "o": 0}),
            json!([1, 2, 3]),
            json!("cursor"),
            json!(null),
        ] {
            let text = b64_encode(wire.to_string().as_bytes());
            assert_eq!(
                code(&mut ctx, tool, &with(&args, &json!({ "cursor": text }))),
                "invalid_argument",
                "{tool} {args} with {wire}"
            );
        }
        // Bytes that are not UTF-8, well encoded.
        let text = b64_encode(b"{\"v\":1,\"t\":\"\xff\xfe\"}");
        assert_eq!(
            code(&mut ctx, tool, &with(&args, &json!({ "cursor": text }))),
            "invalid_argument"
        );
    }
}

/// `src/mcp/tools/history.rs` lines 533 to 560 and 674, `src/mcp/cursor.rs` line 161,
/// and the pages of `search`, `symbol` and `links`: a cursor the server issued, changed
/// by the client. The digests still match, so the changed offset and state reach the
/// tool. Every such call is answered or refused, none panics.
///
/// The offset `u64::MAX` on `history` `log` and `pickaxe` is left to
/// [`a_forged_cursor_offset_does_not_panic_history`]: that one does panic.
#[test]
fn a_cursor_changed_by_the_client_is_answered_or_refused() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let zeros = "0".repeat(40);
    for (tool, args) in paged_calls() {
        let issued = first_cursor(&mut ctx, tool, &args);
        let counts_served =
            tool == "history" && matches!(args["op"].as_str(), Some("log" | "pickaxe"));

        let mut offsets = vec![
            json!(0),
            json!(1),
            json!(2),
            json!(1_000_000),
            json!(4_294_967_295u64),
            json!(4_294_967_296u64),
            json!(9_007_199_254_740_993u64),
            json!(18_446_744_073_709_551_000u64),
        ];
        if !counts_served {
            offsets.push(json!(u64::MAX));
            offsets.push(json!(u64::MAX - 1));
        }
        for offset in offsets {
            let cursor = forged(&issued, |wire| wire["o"] = offset.clone());
            let _ = call(&mut ctx, tool, &with(&args, &json!({ "cursor": cursor })));
        }

        for state in [
            json!(null),
            json!("x"),
            json!(5),
            json!([]),
            json!([1, 2]),
            json!({}),
            json!({"r": 5}),
            json!({"r": "nope"}),
            json!({"r": REPO}),
            json!({"r": REPO, "k": "nope"}),
            json!({"r": REPO, "k": 7}),
            json!({"r": REPO, "k": "start"}),
            json!({"r": REPO, "k": "after"}),
            json!({"r": REPO, "k": "after", "c": "zz"}),
            json!({"r": REPO, "k": "after", "c": 5}),
            json!({"r": REPO, "k": "after", "c": zeros}),
            json!({"r": REPO, "k": "from", "c": zeros}),
            json!({"r": REPO, "k": "from", "c": h.first.to_hex()}),
            json!({"r": REPO, "k": "after", "c": h.first.to_hex()}),
            json!({"r": REPO, "k": "from", "c": h.commits.last().unwrap().to_hex()}),
            json!({"r": REPO, "k": "after", "c": "0".repeat(64)}),
            json!({"r": REPO, "k": "start", "g": [1]}),
            json!({"r": REPO, "k": "start", "g": [1, "x"]}),
            json!({"r": REPO, "k": "start", "g": [1, 2, 3]}),
            json!({"r": REPO, "k": "start", "g": {}}),
            json!({"r": REPO, "k": "start", "g": [-1, 2]}),
            json!({"r": REPO, "k": "start", "g": [1.5, 2]}),
            json!({"r": REPO, "k": "start", "g": [u64::MAX, u64::MAX]}),
            json!({"r": [REPO], "k": {"k": "start"}, "c": [zeros], "g": "g"}),
        ] {
            let cursor = forged(&issued, |wire| wire["s"] = state.clone());
            let _ = call(&mut ctx, tool, &with(&args, &json!({ "cursor": cursor })));
            let cursor = forged(&issued, |wire| {
                wire["s"] = state.clone();
                wire["o"] = json!(4_294_967_296u64);
            });
            let _ = call(&mut ctx, tool, &with(&args, &json!({ "cursor": cursor })));
        }

        // A cursor of another call, of other heads, or without its state.
        for (key, value, wanted) in [
            ("t", json!("status"), "invalid_argument"),
            ("a", json!("0000000000000000"), "invalid_argument"),
            ("a", json!("\u{e9}"), "invalid_argument"),
            ("h", json!("0000000000000000"), "cursor_expired"),
            ("h", json!(""), "cursor_expired"),
        ] {
            let cursor = forged(&issued, |wire| wire[key] = value.clone());
            assert_eq!(
                code(&mut ctx, tool, &with(&args, &json!({ "cursor": cursor }))),
                wanted,
                "{tool} {args}: {key} = {value}"
            );
        }
        // The cursor as issued still continues the call.
        ok(&mut ctx, tool, &with(&args, &json!({ "cursor": issued })));
    }
}

/// FINDING P0-07ta-1. `history` `log` and `pickaxe` add the commits of the page to the
/// offset the cursor carries with a plain `+=` (`src/mcp/tools/history.rs`, line 729).
/// A cursor is not signed, so a client can set the offset to `u64::MAX`; in a build
/// with overflow checks (the debug build, which `cargo test` and `cargo build` make)
/// the addition panics. Every other paged call adds with `saturating_add`.
///
/// The correct behaviour asserted here: the call is answered, or refused with an error
/// of the contract. On commit 82c8c3f it comes back as
/// `internal: tool history panicked: attempt to add with overflow`.
#[test]
fn a_forged_cursor_offset_does_not_panic_history() {
    let h = hostile();
    let mut ctx = session(&h.t);
    for args in [
        json!({"op": "log", "repo": [REPO], "limit": 1}),
        json!({"op": "pickaxe", "repo": [REPO], "query": "price", "limit": 1}),
    ] {
        let issued = first_cursor(&mut ctx, "history", &args);
        let cursor = forged(&issued, |wire| wire["o"] = json!(u64::MAX));
        let outcome = call_tool(
            &mut ctx,
            "history",
            &with(&args, &json!({ "cursor": cursor })),
        );
        if let Err(e) = outcome {
            assert_ne!(e.code(), "internal", "{args}: {e}");
        }
    }
}

// ---------------------------------------------------------------------------
// The built binary: what a panic inside a tool call does to the server
// ---------------------------------------------------------------------------

/// A small root with one repository of four commits, indexed.
fn small_root(tmp: &Path) -> (TestRepo, TestRoot) {
    let mut repo = TestRepo::init(tmp.join("upstream/payments"));
    for i in 0..4 {
        repo.write("src/price.rs", format!("pub fn price() -> u32 {{ {i} }}\n"));
        repo.commit(&format!("Change the price to {i}"));
    }
    let config = format!(
        "{CONFIG_HEAD}\n[fetch]\npoll_seconds = 1\n\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.join("root"), &config);
    sync(&t);
    (repo, t)
}

/// The arguments of the second page of `history` `log`, with the offset of its cursor
/// set to `u64::MAX`: the call that panics in a build with overflow checks (finding
/// P0-07ta-1). `first` is the answer to `LOG_PAGE`.
fn panicking_page(first: &Value) -> Value {
    let issued = first["cursor"]
        .as_str()
        .expect("the first page has a cursor");
    let cursor = forged(issued, |wire| wire["o"] = json!(u64::MAX));
    json!({"op": "log", "repo": [REPO], "limit": 1, "cursor": cursor})
}

fn log_page() -> Value {
    json!({"op": "log", "repo": [REPO], "limit": 1})
}

/// One `exograph serve` process over stdio.
struct Stdio_ {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    stderr: Receiver<String>,
    next_id: u64,
}

impl Stdio_ {
    fn start(root: &Path) -> Stdio_ {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .arg("serve")
            .arg("--root")
            .arg(root)
            .args(["--as", &format!("agent:{AGENT}"), "--for", "person:alex"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let (out_tx, stdout) = channel();
        let out = child.stdout.take().expect("the server's stdout");
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if out_tx.send(line).is_err() {
                    break;
                }
            }
        });
        let (err_tx, stderr) = channel();
        let mut err = child.stderr.take().expect("the server's stderr");
        std::thread::spawn(move || {
            let mut text = String::new();
            let _ = err.read_to_string(&mut text);
            let _ = err_tx.send(text);
        });
        Stdio_ {
            child,
            stdin,
            stdout,
            stderr,
            next_id: 1,
        }
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().expect("stdin is still open");
        writeln!(stdin, "{message}").expect("write to the server");
        stdin.flush().expect("flush to the server");
    }

    /// Sends a request and returns the frame that answers it. Every line of standard
    /// output must be a JSON-RPC frame.
    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = self
                .stdout
                .recv_timeout(ANSWER)
                .expect("the server answers in time and keeps its output open");
            let frame: Value = serde_json::from_str(&line)
                .unwrap_or_else(|e| panic!("stdout carried a line that is not JSON ({e}): {line}"));
            assert_eq!(frame["jsonrpc"], "2.0", "not a JSON-RPC frame: {line}");
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    fn handshake(&mut self) {
        let answer = self.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-07ta", "version": "1"}}),
        );
        assert!(answer["result"].is_object(), "{answer}");
        self.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    }

    /// `tools/call`: the `result` of the answer.
    fn call(&mut self, tool: &str, arguments: &Value) -> Value {
        let answer = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert!(answer.get("error").is_none(), "a protocol error: {answer}");
        answer["result"].clone()
    }

    /// Closes standard input, waits for the exit and returns the exit code and what
    /// the server wrote to standard error.
    fn close(mut self) -> (Option<i32>, String) {
        drop(self.stdin.take());
        let started = Instant::now();
        let status = loop {
            match self.child.try_wait().expect("wait for the server") {
                Some(status) => break status,
                None if started.elapsed() > ANSWER => {
                    panic!("the server did not exit after its input was closed")
                }
                None => std::thread::sleep(Duration::from_millis(20)),
            }
        };
        let stderr = self
            .stderr
            .recv_timeout(Duration::from_secs(10))
            .unwrap_or_default();
        (status.code(), stderr)
    }
}

impl Drop for Stdio_ {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// What the stdio server does with a tool call that panics. The panic is the one of
/// finding P0-07ta-1, so on a build without that defect this test only shows a refused
/// cursor; it says which of the two it saw.
///
/// Asserted: the call is answered with a tool error in a JSON-RPC frame; the same
/// session answers the next call; the indexer still follows a new commit; the process
/// exits with status 0 when its input closes; standard output carried frames only.
#[test]
#[ignore = "audit P0 evidence, slow: starts the built binary over stdio and waits for the indexer after a tool call that panicked"]
fn after_a_tool_call_panics_the_stdio_server_answers_and_indexes() {
    let tmp = tempfile::tempdir().unwrap();
    let (mut repo, t) = small_root(tmp.path());
    let mut server = Stdio_::start(t.root.dir());
    server.handshake();

    let first = server.call("history", &log_page());
    assert_eq!(first["isError"], false, "{first}");
    let hit = server.call("history", &panicking_page(&first["structuredContent"]));
    assert_eq!(hit["isError"], true, "{hit}");
    let error = &hit["structuredContent"]["error"];
    let panicked = error["message"]
        .as_str()
        .is_some_and(|m| m.contains("panicked"));
    eprintln!("07ta stdio: the forged cursor was answered with {error}");
    eprintln!("07ta stdio: the tool call panicked: {panicked}");

    // The session still answers, three times over, with the same first page.
    for _ in 0..3 {
        let again = server.call("history", &log_page());
        assert_eq!(again["structuredContent"], first["structuredContent"]);
    }
    // A second panic is answered like the first.
    let hit = server.call("history", &panicking_page(&first["structuredContent"]));
    assert_eq!(hit["isError"], true, "{hit}");

    // The indexer still follows the repository.
    repo.write("src/price.rs", "pub fn price() -> u32 { 99 }\n");
    let head = repo.commit("After the panic").to_hex();
    let started = Instant::now();
    loop {
        let page = server.call("history", &log_page());
        if page["structuredContent"]["commits"][0]["loc"]["commit"] == json!(head) {
            break;
        }
        assert!(
            started.elapsed() < ANSWER,
            "the indexer did not follow a commit made after the panic: {page}"
        );
        std::thread::sleep(Duration::from_millis(200));
    }
    eprintln!(
        "07ta stdio: the indexer followed a new commit {} ms after it was made",
        started.elapsed().as_millis()
    );

    let (status, stderr) = server.close();
    eprintln!("07ta stdio: exit status {status:?}");
    for line in stderr.lines().filter(|l| l.contains("panicked")) {
        eprintln!("07ta stdio: stderr: {line}");
    }
    assert_eq!(status, Some(0), "{stderr}");
}

/// What `exograph call` does with a tool call that panics: the error is printed and
/// the process ends with a status that is not 0 and is not a signal.
#[test]
#[ignore = "audit P0 evidence, slow: runs the built binary as `exograph call` with a tool call that panics"]
fn after_a_tool_call_panics_exograph_call_prints_an_error_and_exits() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let run = |arguments: &Value| {
        Command::new(env!("CARGO_BIN_EXE_exograph"))
            .arg("call")
            .arg("--root")
            .arg(t.root.dir())
            .arg("history")
            .arg(arguments.to_string())
            .output()
            .expect("run exograph call")
    };
    let first = run(&log_page());
    assert!(first.status.success(), "{first:?}");
    let first: Value = serde_json::from_slice(&first.stdout).unwrap();
    let hit = run(&panicking_page(&first));
    let stdout = String::from_utf8_lossy(&hit.stdout);
    let stderr = String::from_utf8_lossy(&hit.stderr);
    eprintln!("07ta call: exit status {:?}", hit.status.code());
    eprintln!("07ta call: stdout: {}", stdout.trim_end());
    for line in stderr.lines() {
        eprintln!("07ta call: stderr: {line}");
    }
    assert!(hit.status.code().is_some(), "ended by a signal: {hit:?}");
    assert!(!hit.status.success(), "{hit:?}");
}

/// One request the HTTP server answers by itself: method, path, headers and body.
type HttpCase<'a> = (&'a str, &'a str, Vec<(&'a str, &'a str)>, &'a [u8]);

/// One `exograph serve --http` process on a port the system picks.
struct Http {
    child: Child,
    addr: String,
    _stderr: Receiver<String>,
}

impl Http {
    fn start(root: &Path) -> Http {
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
        Http {
            child,
            addr,
            _stderr: rx,
        }
    }

    /// One request on its own connection: the status, the headers (names in lower
    /// case) and the body. Reading an event stream stops when `until` accepts it.
    fn send(
        &self,
        method: &str,
        path: &str,
        headers: &[(&str, &str)],
        body: &[u8],
        until: Option<&dyn Fn(&str) -> bool>,
    ) -> (u16, Vec<(String, String)>, String) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body).unwrap();
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line
            .split(' ')
            .nth(1)
            .unwrap_or_else(|| panic!("no status line: {line:?}"))
            .parse()
            .unwrap();
        let mut headers = Vec::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            let (name, value) = l.split_once(':').unwrap();
            headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
        }
        let header = |name: &str| {
            headers
                .iter()
                .find(|(n, _)| n == name)
                .map(|(_, v)| v.clone())
        };
        let mut text = String::new();
        if header("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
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
                text.push_str(&String::from_utf8_lossy(&chunk[..size]));
                if until.is_some_and(|done| done(&text)) {
                    break;
                }
            }
        } else if let Some(length) = header("content-length") {
            let mut bytes = vec![0u8; length.parse().unwrap()];
            reader.read_exact(&mut bytes).unwrap();
            text = String::from_utf8_lossy(&bytes).into_owned();
        } else {
            let mut bytes = Vec::new();
            let _ = reader.read_to_end(&mut bytes);
            text = String::from_utf8_lossy(&bytes).into_owned();
        }
        (status, headers, text)
    }
}

impl Drop for Http {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` in an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

/// An MCP client of the HTTP server, holding a token and, once initialised, a session.
struct Client<'a> {
    server: &'a Http,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl Client<'_> {
    fn request(&mut self, method: &str, params: Value) -> (u16, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        let auth = format!("Bearer {}", self.token);
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("Accept", "application/json, text/event-stream"),
        ];
        if let Some(session) = &self.session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        let message = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        let done = move |body: &str| message_with_id(body, id).is_some();
        let (status, answer_headers, body) = self.server.send(
            "POST",
            "/mcp",
            &headers,
            message.to_string().as_bytes(),
            Some(&done),
        );
        if self.session.is_none()
            && let Some((_, session)) = answer_headers.iter().find(|(n, _)| n == "mcp-session-id")
        {
            self.session = Some(session.clone());
        }
        (status, message_with_id(&body, id))
    }

    fn initialize(&mut self) {
        let (status, _) = self.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-07ta", "version": "1"}}),
        );
        assert_eq!(status, 200);
        let auth = format!("Bearer {}", self.token);
        let session = self.session.clone().expect("a session id");
        let (status, _, body) = self.server.send(
            "POST",
            "/mcp",
            &[
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
                ("Accept", "application/json, text/event-stream"),
                ("Mcp-Session-Id", &session),
                ("MCP-Protocol-Version", "2025-06-18"),
            ],
            json!({"jsonrpc": "2.0", "method": "notifications/initialized"})
                .to_string()
                .as_bytes(),
            None,
        );
        assert_eq!(status, 202, "{body}");
    }

    /// `tools/call`: the `result` of the answer.
    fn call(&mut self, tool: &str, arguments: &Value) -> Value {
        let (status, message) =
            self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert_eq!(status, 200, "{tool} {arguments}");
        message.expect("an answer to the call")["result"].clone()
    }
}

/// Issues a credential for the person of the test roots and returns its token.
fn issue_token(root: &Path) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(root)
        .args(["--as", "person:alex"])
        .output()
        .expect("run exograph credential issue");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// What the HTTP server does with a tool call that panics, and `src/mcp/http.rs` lines
/// 336 and 344 (the plain and JSON answers the server builds itself).
///
/// Asserted: the call that panics is answered with status 200 and a tool error; the
/// same session and a second session answer afterwards; requests the server refuses
/// (no token, a wrong token, an unknown path, a wrong method, a body that is not JSON)
/// get an HTTP answer each, and the server still serves after them.
#[test]
#[ignore = "audit P0 evidence, slow: starts the built binary over HTTP on a port the system picks and sends a tool call that panics"]
fn after_a_tool_call_panics_the_http_server_answers_this_and_other_sessions() {
    let tmp = tempfile::tempdir().unwrap();
    let (_repo, t) = small_root(tmp.path());
    let token = issue_token(t.root.dir());
    let server = Http::start(t.root.dir());
    let mut one = Client {
        server: &server,
        token: token.clone(),
        session: None,
        next_id: 1,
    };
    one.initialize();
    let first = one.call("history", &log_page());
    assert_eq!(first["isError"], false, "{first}");
    let hit = one.call("history", &panicking_page(&first["structuredContent"]));
    assert_eq!(hit["isError"], true, "{hit}");
    let error = &hit["structuredContent"]["error"];
    let panicked = error["message"]
        .as_str()
        .is_some_and(|m| m.contains("panicked"));
    eprintln!("07ta http: the forged cursor was answered with {error}");
    eprintln!("07ta http: the tool call panicked: {panicked}");

    let again = one.call("history", &log_page());
    assert_eq!(again["structuredContent"], first["structuredContent"]);
    let mut two = Client {
        server: &server,
        token: token.clone(),
        session: None,
        next_id: 1,
    };
    two.initialize();
    let other = two.call("history", &log_page());
    assert_eq!(other["structuredContent"], first["structuredContent"]);

    // The answers the server builds itself.
    let bearer = format!("Bearer {token}");
    let wrong = format!("Bearer {}x", &token[..token.len() - 1]);
    let json_type = ("Content-Type", "application/json");
    let accept = ("Accept", "application/json, text/event-stream");
    let cases: Vec<HttpCase> = vec![
        ("GET", "/", vec![], b""),
        ("GET", "/nope", vec![("Authorization", &bearer)], b""),
        ("GET", "/mcp/\u{e9}", vec![("Authorization", &bearer)], b""),
        ("POST", "/mcp", vec![json_type, accept], b"{}"),
        (
            "POST",
            "/mcp",
            vec![("Authorization", &wrong), json_type, accept],
            b"{}",
        ),
        (
            "POST",
            "/mcp",
            vec![("Authorization", "Bearer"), json_type, accept],
            b"{}",
        ),
        (
            "POST",
            "/mcp",
            vec![("Authorization", "Basic abc"), json_type, accept],
            b"{}",
        ),
        (
            "POST",
            "/mcp",
            vec![("Authorization", "Bearer \u{e9}\u{e9}"), json_type, accept],
            b"{}",
        ),
        (
            "POST",
            "/mcp",
            vec![("Authorization", &bearer), json_type, accept],
            b"not json",
        ),
        (
            "POST",
            "/mcp",
            vec![("Authorization", &bearer), json_type, accept],
            b"\xff\xfe",
        ),
        (
            "POST",
            "/mcp",
            vec![
                ("Authorization", &bearer),
                json_type,
                accept,
                ("Mcp-Session-Id", "nope"),
            ],
            b"{}",
        ),
        ("PUT", "/mcp", vec![("Authorization", &bearer)], b""),
        (
            "DELETE",
            "/mcp",
            vec![("Authorization", &bearer), ("Mcp-Session-Id", "nope")],
            b"",
        ),
        (
            "GET",
            "/credential/exchange",
            vec![("Authorization", &bearer)],
            b"",
        ),
        (
            "POST",
            "/credential/exchange",
            vec![("Authorization", &bearer), json_type],
            b"{}",
        ),
        (
            "POST",
            "/credential/exchange",
            vec![("Authorization", &bearer), json_type],
            b"\xff",
        ),
        (
            "POST",
            "/credential/exchange",
            vec![("Authorization", &bearer), json_type],
            b"{\"agent\": \"nobody\"}",
        ),
        (
            "POST",
            "/credential/exchange",
            vec![("Authorization", &bearer), json_type],
            b"{\"agent\": \"test-agent\"}",
        ),
        ("POST", "/credential/exchange", vec![json_type], b"\xff"),
    ];
    for (method, path, headers, body) in cases {
        let (status, _, text) = server.send(method, path, &headers, body, None);
        eprintln!(
            "07ta http: {method} {path} with {} header(s) -> {status} {:?}",
            headers.len(),
            text.chars().take(60).collect::<String>()
        );
        assert!((200..600).contains(&status), "{method} {path}: {status}");
    }
    let after = two.call("history", &log_page());
    assert_eq!(after["structuredContent"], first["structuredContent"]);
}

/// The hostile inputs above reach the code they are meant for, so the tests that only
/// require "no panic" are not passing because every call was refused early: the
/// authorship note was parsed (`src/history/notes.rs` 161 to 278), a trailer with
/// several brackets was split (`src/history/trailers.rs` 159 to 161), and a node name
/// with a four-byte character across byte 200 was cut for the error message
/// (`src/mcp/tools/map/node.rs` line 99).
#[test]
fn the_hostile_inputs_reach_the_code_under_test() {
    let h = hostile();
    let mut ctx = session(&h.t);
    let all = ok(
        &mut ctx,
        "history",
        &json!({"op": "log", "repo": [REPO], "limit": 200, "verbosity": "detailed", "first_parent": false}),
    );
    let contrib_of = |commit: &Oid| -> Vec<Value> {
        all["commits"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["loc"]["commit"] == json!(commit.to_hex()))
            .unwrap_or_else(|| panic!("{commit:?} is not in the log: {all}"))["contrib"]
            .as_array()
            .unwrap()
            .clone()
    };
    let noted = contrib_of(&h.first);
    assert!(
        noted
            .iter()
            .any(|c| c["signal"] == "git-ai-note" && c["tool"] == "\u{e9}"),
        "the recognised note was read: {noted:?}"
    );
    assert!(
        noted
            .iter()
            .any(|c| c["signal"] == "git-ai-note" && c["name"] == "\u{dc}n\u{ef} <\u{e9}"),
        "a person with a bracket that does not close: {noted:?}"
    );
    let trailers = contrib_of(&h.changed);
    assert!(
        trailers.iter().any(|c| c["name"] == "a<b>c<d"),
        "{trailers:?}"
    );

    for (node, kept) in [
        (
            format!("{}{}", "a".repeat(199), "\u{1f642}".repeat(40)),
            199,
        ),
        (
            format!("{REPO}/{}{}", "a".repeat(198), "\u{65e5}".repeat(40)),
            198,
        ),
    ] {
        let error = call(&mut ctx, "map", &json!({ "node": node })).unwrap_err();
        let message = error.to_string();
        assert_eq!(error.code(), "not_found", "{message}");
        assert!(message.contains(&"a".repeat(kept)), "{message}");
        assert!(
            !message.contains('\u{1f642}') && !message.contains('\u{65e5}'),
            "cut before the character that crosses byte 200: {message}"
        );
    }
}
