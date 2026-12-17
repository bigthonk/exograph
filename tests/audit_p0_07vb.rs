//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git output
//! or filesystem state), module group "v": `src/vault/`. Run B: from the inputs inward.
//!
//! Audited commit: 82c8c3f. The 103 lint hits of this group and their classes are in
//! `docs/audits/2026-12-p0-evidence/07vb-hits.tsv`.
//!
//! The method is attack first, classify second. Every test builds a table of hostile
//! inputs in loops (no random numbers), sends each through a surface the input really
//! arrives by, and asserts that every call gives an answer or an error and that nothing
//! panics. The surfaces are: a file placed in a vault and then indexed
//! (`exograph::store::sync_vault`, which is what `exograph sync` and the server's
//! indexer run), a tool call (`exograph::mcp::call_tool`, which is what `exograph call`,
//! the stdio server and the HTTP server all run), a write-log or author-record file
//! under `.exograph/`, a row of the catalog on disk, and a mirrored git repository that
//! a note anchors into.
//!
//! A panic inside a tool does not unwind into the test: `call_tool` catches it and
//! answers `internal: tool <name> panicked: ...`. So "did not panic" is asserted as
//! "no answer is an `internal` error that says `panicked`", and a panic hook records
//! the file and line of every panic on the test's thread, so that a failure names the
//! line. The indexer is called directly and is wrapped in `catch_unwind`.
//!
//! The last two tests show what a panic in a tool call does, with the one panic this
//! run reached: per-vault counts in the catalog whose sum does not fit in u64 make
//! `status` panic in a debug build (src/mcp/tools/status.rs:336, outside src/vault/,
//! and only for someone who can write the catalog file). The call is answered with an
//! `internal` error; the session, the stdio process, the write lock and the indexer go
//! on.
//!
//! - An ordinary `#[test]` is a table of hostile cases the code handles correctly. It
//!   passes.
//! - `#[ignore = "audit P0 finding <id>: ..."]` would mark a test that asserts the
//!   correct behaviour and fails on the audited commit. This file has none: run B found
//!   no input that makes `src/vault/` panic.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` marks a passing table that is too
//!   large for the ordinary suite.
//!
//! Run it:
//!
//! ```sh
//! cargo test --locked --test audit_p0_07vb
//! cargo test --locked --test audit_p0_07vb -- --ignored
//! ```

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Write};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::Once;

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, PRINCIPAL, TestRoot};
use exograph::store::{SyncOptions, sync_all, sync_vault};
use exograph::util::note_checksum;
use serde_json::{Value, json};

const REPO: &str = "example.test/acme/payments";
const COMMIT: &str = "0123456789abcdef0123456789abcdef01234567";

// ---------------------------------------------------------------------------
// Recording panics
// ---------------------------------------------------------------------------

thread_local! {
    /// `file:line: message` of every panic on this thread since it was last emptied.
    static PANICS: RefCell<Vec<String>> = const { RefCell::new(Vec::new()) };
}

/// Makes every panic of the process record where it happened, on the thread it
/// happened on, and then report as before.
fn record_panics() {
    static HOOK: Once = Once::new();
    HOOK.call_once(|| {
        let before = std::panic::take_hook();
        std::panic::set_hook(Box::new(move |info| {
            let at = info
                .location()
                .map(|l| format!("{}:{}", l.file(), l.line()))
                .unwrap_or_default();
            let message = info
                .payload()
                .downcast_ref::<&str>()
                .map(|s| (*s).to_string())
                .or_else(|| info.payload().downcast_ref::<String>().cloned())
                .unwrap_or_default();
            PANICS.with(|p| p.borrow_mut().push(format!("{at}: {message}")));
            before(info);
        }));
    });
}

fn take_panics() -> Vec<String> {
    PANICS.with(|p| std::mem::take(&mut *p.borrow_mut()))
}

/// The start of a value, for a message: a megabyte of input is not repeated.
fn short(text: &str) -> String {
    let mut out: String = text.chars().take(160).collect();
    if out.len() < text.len() {
        out.push_str("...");
    }
    out
}

/// What a table of calls did.
#[derive(Default)]
struct Tally {
    calls: usize,
    answers: usize,
    /// Errors by code.
    errors: BTreeMap<String, usize>,
    /// Calls that panicked, with the line that did.
    panics: Vec<String>,
    /// `internal` errors that are not panics: not what this check looks for, but
    /// reported.
    internal: Vec<String>,
    /// The message of the last error, for a test that looks at what was refused.
    last_error: Option<String>,
}

impl Tally {
    fn new() -> Tally {
        record_panics();
        take_panics();
        Tally::default()
    }

    /// One tool call. `Some` for an answer.
    fn call(&mut self, ctx: &mut Ctx, tool: &str, args: &Value) -> Option<Value> {
        self.calls += 1;
        let outcome = catch_unwind(AssertUnwindSafe(|| call_tool(ctx, tool, args)));
        let seen = take_panics();
        match outcome {
            Ok(Ok(answer)) => {
                if !seen.is_empty() {
                    self.panics.push(format!(
                        "{tool} {}: answered, after a panic at {seen:?}",
                        short(&args.to_string())
                    ));
                }
                self.answers += 1;
                Some(answer)
            }
            Ok(Err(e)) => {
                let message = e.to_string();
                self.last_error = Some(message.clone());
                *self.errors.entry(e.code().to_string()).or_default() += 1;
                if !seen.is_empty() || (e.code() == "internal" && message.contains("panicked")) {
                    self.panics.push(format!(
                        "{tool} {}: {} at {seen:?}",
                        short(&args.to_string()),
                        short(&message)
                    ));
                } else if e.code() == "internal" {
                    self.internal.push(format!(
                        "{tool} {}: {}",
                        short(&args.to_string()),
                        short(&message)
                    ));
                }
                None
            }
            Err(_) => {
                self.panics.push(format!(
                    "{tool} {}: a panic left call_tool, at {seen:?}",
                    short(&args.to_string())
                ));
                None
            }
        }
    }

    /// Anything else that must not panic: the indexer, a pure reader.
    fn run<T>(&mut self, what: &str, work: impl FnOnce() -> T) -> Option<T> {
        self.calls += 1;
        let outcome = catch_unwind(AssertUnwindSafe(work));
        let seen = take_panics();
        match outcome {
            Ok(value) if seen.is_empty() => {
                self.answers += 1;
                Some(value)
            }
            _ => {
                self.panics
                    .push(format!("{}: panicked at {seen:?}", short(what)));
                None
            }
        }
    }

    /// Prints the counts, which the evidence file quotes, and fails on any panic.
    fn finish(self, what: &str) {
        println!(
            "07vb {what}: {} calls, {} answers, errors {:?}, {} panics, {} other internal errors",
            self.calls,
            self.answers,
            self.errors,
            self.panics.len(),
            self.internal.len()
        );
        for line in self.internal.iter().take(5) {
            println!("07vb {what}: internal: {line}");
        }
        assert!(
            self.panics.is_empty(),
            "{what}: {} of {} calls panicked; the first:\n{}",
            self.panics.len(),
            self.calls,
            self.panics
                .iter()
                .take(10)
                .cloned()
                .collect::<Vec<_>>()
                .join("\n")
        );
    }
}

// ---------------------------------------------------------------------------
// Roots, sessions
// ---------------------------------------------------------------------------

/// A root whose config lists one repository, [`REPO`], that is not mirrored: an anchor
/// into it has a known repository id and resolves to nothing.
fn bare_root(dir: &Path) -> TestRoot {
    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = \"https://example.test/acme/payments.git\"\nid = {REPO:?}\n"
    );
    TestRoot::with_config(dir, &config).in_vault(&format!("person/{PRINCIPAL}"))
}

fn write_bytes(t: &TestRoot, rel: &str, content: &[u8]) {
    let path = t.vault().vault_dir().join(rel);
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(&path, content).unwrap();
}

/// Rebuilds the vault tables, as `exograph sync` and the server's indexer do.
fn index(t: &TestRoot, tally: &mut Tally, what: &str) -> bool {
    let lease = t.lease();
    match tally.run(what, || sync_vault(&t.root, &lease)) {
        Some(Ok(_)) => true,
        Some(Err(e)) => {
            *tally
                .errors
                .entry(format!("sync:{}", e.code()))
                .or_default() += 1;
            false
        }
        None => false,
    }
}

/// A session of the root's person, which reads the notes of `person/alex`.
fn reader(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap()
}

/// A session of the root's agent acting for its person, which may write there.
fn writer(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap()
}

// ---------------------------------------------------------------------------
// The hostile alphabet
// ---------------------------------------------------------------------------

/// Text that breaks byte-offset arithmetic: characters of 2, 3 and 4 bytes, combining
/// marks, characters whose other case has another length, characters that change
/// length under NFC or NFD, whitespace that is not ASCII, and the markers the note
/// reader looks for.
const TEXT_SPECIALS: &[&str] = &[
    "\u{e9}",    // 2 bytes
    "\u{df}",    // 2 bytes; upper case is "SS"
    "\u{130}",   // 2 bytes; lower case is 3 bytes (i and a combining dot)
    "\u{1e9e}",  // 3 bytes; lower case is 2 bytes
    "\u{212a}",  // Kelvin sign, 3 bytes; lower case is 1 byte
    "\u{212b}",  // Angstrom sign, 3 bytes; NFC is 2 bytes
    "\u{fb01}",  // a ligature; upper case is two letters
    "\u{149}",   // lower case only; upper case is two characters
    "\u{20ac}",  // 3 bytes
    "\u{ac00}",  // Hangul, 3 bytes; NFD is three characters
    "\u{1f600}", // 4 bytes
    "\u{1d42c}", // 4 bytes, a look-alike of s
    "e\u{301}",  // NFC joins these two
    "\u{301}",   // a combining mark alone
    "\u{344}",   // NFC and NFD both replace it
    "\u{a0}",    // whitespace, 2 bytes
    "\u{3000}",  // whitespace, 3 bytes
    "\u{2028}",  // line separator
    "\u{85}",    // next line
    "\u{feff}",  // byte order mark
    "\u{200b}",  // zero width
    "\u{202e}",  // right-to-left override
    "\u{fffd}",  // what a lossy read leaves
    "\0",
    "\r",
    "\t",
    " ",
    "#",
    "[",
    "]",
    "(",
    ")",
    "@",
    ":",
    "|",
    "-",
    "%",
    "^",
    "\"",
    "'",
    "\\",
    ",",
    "`",
    "~",
    ">",
    "{",
    "}",
    "/",
    ".",
    "L",
    "0",
    "[[",
    "]]",
    "#^",
    "src:",
    "code://",
    "(by:",
    "@effective",
    "- [",
    "%4C",
    "%E",
    "%ff",
    "@0123456",
    "p.1",
    "@m1",
    "99999999999999999999",
    "-9223372036854775809",
];

/// Bytes that are not UTF-8: a continuation byte alone, bytes no encoding uses, each
/// multi-byte form cut short, a surrogate and an overlong form.
const RAW_SPECIALS: &[&[u8]] = &[
    b"\x80",
    b"\xff",
    b"\xc3",
    b"\xe2\x82",
    b"\xf0\x9f\x98",
    b"\xed\xa0\x80",
    b"\xc0\x80",
    b"\xf8\x88\x80\x80\x80",
];

/// Markers that change what the lines around them are.
const STRUCTURE_SPECIALS: &[&str] = &[
    "\n",
    "\r\n",
    "\r",
    "\n\n",
    "---\n",
    "---",
    "...\n",
    "```\n",
    "```",
    "~~~~\n",
    "\u{feff}",
    "\n## Observations\n",
    "\n- [fact] ",
    "\n  - ",
    ": ",
    " #",
];

fn specials() -> Vec<Vec<u8>> {
    TEXT_SPECIALS
        .iter()
        .map(|s| s.as_bytes().to_vec())
        .chain(RAW_SPECIALS.iter().map(|s| s.to_vec()))
        .collect()
}

/// `template` with `special` put in at every character boundary, one variant per
/// boundary: before its first byte, after its last, and between every two characters.
fn at_every_boundary(template: &str, special: &[u8]) -> Vec<Vec<u8>> {
    let mut cuts: Vec<usize> = template.char_indices().map(|(i, _)| i).collect();
    cuts.push(template.len());
    cuts.into_iter()
        .map(|cut| {
            let mut out = template.as_bytes()[..cut].to_vec();
            out.extend_from_slice(special);
            out.extend_from_slice(&template.as_bytes()[cut..]);
            out
        })
        .collect()
}

/// `template` with one character taken out, one variant per character: every bracket,
/// quote and marker is unclosed once.
fn with_each_character_removed(template: &str) -> Vec<Vec<u8>> {
    template
        .char_indices()
        .map(|(i, c)| {
            let mut out = template.as_bytes()[..i].to_vec();
            out.extend_from_slice(&template.as_bytes()[i + c.len_utf8()..]);
            out
        })
        .collect()
}

/// Lines of a derived note that hold every token the reader knows (contract 4.2 to
/// 4.4): a category, `@effective` in both forms, anchors with a symbol, a line span, an
/// encoded character and no path, a provenance tag, stamps with and without an author
/// id, `src:` citations with each kind of `at`, the unsourced marker, a closing date,
/// wiki-links with a line id, a heading and a shown text, a relation line, a heading
/// and a checkbox.
fn line_templates() -> Vec<String> {
    vec![
        format!(
            "- [fact] The price is set here code://{REPO}/src/price.rs#Client.price@{COMMIT} #stated (by:alex@0a1b2c3d 2026-11-30) src:[[Pricing review]] @m4 (2026-11-28)"
        ),
        "- [decision] @effective[2026-01, 2026-06) Rounding is to ten #inferred (by:claude 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)".to_string(),
        "- [supersedes] @effective:2026 Newer [[Pricing#^0123456789ab]] and [[Other note|shown]] #hunch (by:test-agent 2026) src:[[sources/reviews/r.md]] p.12 src:[[Minutes]] @2026-11-28 (2026)".to_string(),
        "- depends_on [[Claims Intake#Heading]] and [[b/dup]]".to_string(),
        "## Observations ##".to_string(),
        format!(
            "    - [x] todo code://{REPO}@0123456 and code://a/b/c/d%20e.rs#L10-L42@abcdef0123) trailing."
        ),
        format!(
            "plain [[link]] src:[[x]] @m1 code://{REPO}/README.md#%4C10@0123456789abcdef and (by:a 2026)"
        ),
        "- [endorsed] ok [[T#^aaaaaaaaaaaa]] #stated (by:alex 2026-12-01) (unsourced - owner fiat, here) (2026-12-01)".to_string(),
    ]
}

/// A note with frontmatter in every form the reader takes (contract 4.1): plain, quoted
/// and wrapped scalars, both list forms, a quoted key, both block scalars, a nested
/// mapping, a comment, escapes, and a body after it.
const DOCUMENT: &str = "---\ntitle: Pricing review\ntype: project\ntags: [alpha, \"be ta\", 'ga''mma', d]\naliases:\n  - one\n  - \"two\"\n- three\nauthor: claude\n\"quoted key\": value # comment\ndescription: >-\n  folded\n  text\nsummary: |\n  literal\nwrapped: \"a\\x41\\u00e9\\U0001F600 b\\\n  c\"\nnested:\n  key: value\n---\n# Heading\n\n## Observations\n\n- [fact] One #stated (by:alex 2026) (unsourced - owner fiat, here) (2026)\n\n```rust\n- [fact] In a fence\n```\n\n## Relations\n\n- depends_on [[Other]]\n";

/// The bytes of frontmatter in [`DOCUMENT`], both `---` lines included.
fn document_front_bytes() -> usize {
    DOCUMENT.find("# Heading").unwrap()
}

// ---------------------------------------------------------------------------
// Notes placed in a vault
// ---------------------------------------------------------------------------

/// Indexes the notes of `files` in a root of their own and reads each back through
/// every tool that reads a note: `read` at both verbosity levels and with a span,
/// `links`, and then `search`, `map` and `status` over all of them.
fn serve_notes(tally: &mut Tally, what: &str, files: &[(String, Vec<u8>)]) {
    let tmp = tempfile::tempdir().unwrap();
    let t = bare_root(&tmp.path().join("root"));
    for (rel, content) in files {
        write_bytes(&t, rel, content);
    }
    if !index(&t, tally, what) {
        return;
    }
    let mut ctx = reader(&t);
    for (rel, _) in files {
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": rel, "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": rel, "lines": [2, 3], "max_lines": 1}),
        );
        tally.call(
            &mut ctx,
            "links",
            &json!({"note": rel, "verbosity": "detailed", "depth": 2}),
        );
    }
    for args in [
        json!({"query": "price review one", "scope": ["notes"], "verbosity": "detailed", "limit": 200}),
        json!({"query": "o", "mode": "literal", "scope": ["notes"], "verbosity": "detailed", "as_of": "2026-06-15"}),
        json!({"query": ".", "mode": "regex", "scope": ["notes"], "limit": 200}),
        json!({"query": "\\[\\[|code://|\\(by:", "mode": "regex", "scope": ["notes"], "group_by": "kind"}),
        json!({"query": "e", "mode": "literal", "scope": ["notes"], "group_by": "author", "since": "2026-01-01", "until": "2027"}),
        json!({"query": "the", "scope": ["notes"], "group_by": "path", "kind": ["fact", "superseded"]}),
    ] {
        tally.call(&mut ctx, "search", &args);
    }
    tally.call(&mut ctx, "map", &json!({}));
    tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
}

/// Every line of [`line_templates`] with every special at every boundary, and with
/// each character removed; one note per template and special, `stride` apart.
fn line_notes(stride: usize) -> Vec<(String, Vec<u8>)> {
    let mut files = Vec::new();
    for (ti, template) in line_templates().iter().enumerate() {
        let mut tables: Vec<Vec<Vec<u8>>> = specials()
            .iter()
            .map(|special| at_every_boundary(template, special))
            .collect();
        tables.push(with_each_character_removed(template));
        for (si, lines) in tables.into_iter().enumerate() {
            if !(ti + si).is_multiple_of(stride) {
                continue;
            }
            let mut content = format!("# T{ti} S{si}\n\n## Observations\n\n").into_bytes();
            for line in lines {
                content.extend_from_slice(&line);
                content.push(b'\n');
            }
            content.extend_from_slice(b"\n## Relations\n\n- depends_on [[T0 S0]]\n");
            files.push((format!("lines/t{ti}-s{si}.md"), content));
        }
    }
    files
}

/// [`DOCUMENT`] with every special at every boundary of its frontmatter, and every
/// structure marker at every boundary of the whole note: one note each, keeping every
/// `stride`-th.
fn document_notes(stride: usize) -> Vec<(String, Vec<u8>)> {
    let front = &DOCUMENT[..document_front_bytes()];
    let body = &DOCUMENT[document_front_bytes()..];
    let mut files = Vec::new();
    let mut n = 0usize;
    for (si, special) in specials().iter().enumerate() {
        for (pi, mut content) in at_every_boundary(front, special).into_iter().enumerate() {
            n += 1;
            if !n.is_multiple_of(stride) {
                continue;
            }
            content.extend_from_slice(body.as_bytes());
            files.push((format!("front/s{si}/p{pi}.md"), content));
        }
    }
    for (si, special) in STRUCTURE_SPECIALS.iter().enumerate() {
        for (pi, content) in at_every_boundary(DOCUMENT, special.as_bytes())
            .into_iter()
            .enumerate()
        {
            n += 1;
            if !n.is_multiple_of(stride) {
                continue;
            }
            files.push((format!("structure/s{si}/p{pi}.md"), content));
        }
    }
    for (pi, mut content) in with_each_character_removed(front).into_iter().enumerate() {
        n += 1;
        if !n.is_multiple_of(stride) {
            continue;
        }
        content.extend_from_slice(body.as_bytes());
        files.push((format!("removed/p{pi}.md"), content));
    }
    files
}

/// Whole files that a reader of lines, fences and frontmatter gets wrong first: empty,
/// only a fence, only whitespace, only a byte order mark, every line end, no final
/// line end, NUL bytes, bytes that are not UTF-8, unclosed and nested markers, numbers
/// past every limit, dates out of range, very long lines and very many lines.
fn whole_files() -> Vec<Vec<u8>> {
    let observation = "- [fact] One #stated (by:alex 2026) (unsourced - owner fiat, here) (2026)";
    let mut files: Vec<Vec<u8>> = [
        "",
        "\n",
        "\r",
        "\r\n",
        " ",
        "\t\n  \n",
        "\u{feff}",
        "\u{feff}\n",
        "\u{feff}---",
        "\u{feff}---\n---\n",
        "\u{feff}\u{feff}---\ntitle: \u{feff}\n---\n",
        "---",
        "---\n",
        "---\n---",
        "---\n---\n",
        "---\n...\n",
        "---\r\n---\r\n",
        "---\r---\r",
        "--- \n--- \n",
        "---\ntitle: x",
        "---\ntitle: x\n",
        "---\n\n\n\n",
        "---\n---\n---\n---\n",
        "...\n---\n",
        "```",
        "```\n",
        "~~~",
        "````\n```\n",
        "```\n~~~\n```\n~~~\n",
        "``` a`b\n",
        "   ```\n    ```\n",
        "#",
        "# ",
        "#\t",
        "######",
        "#######",
        "# #",
        "# x #",
        "   # x",
        "    # x",
        "\u{3000}# x",
        "- [",
        "- [x",
        "- []",
        "- [ ]",
        "- [ ] x",
        "- [a]",
        "- [a] ",
        "- [a]  ",
        "- [a]x",
        "- [\u{e9}] x",
        "- [a] \u{e9}",
        "\u{3000}- [a] x",
        "- [a] x #",
        "- [a] x #stated",
        "- [a] x #stated\u{e9}",
        "- [a] x\u{e9}#stated",
        "- [a] x (by:",
        "- [a] x (by:a",
        "- [a] x (by:a 2026",
        "- [a] x (by:a 2026)",
        "- [a] x (by:a@ 2026)",
        "- [a] x (by:a@0a1b2c3 2026)",
        "- [a] x (by:a@0a1b2c3d 0000)",
        "- [a] x (by:a 9999-12-31) (9999-12-31)",
        "- [a] x (by:a 0000-00-00) (2026-02-30)",
        "- [a] x (by:a 2026-13-01) (2026-00-01)",
        "- [a] @effective[9999-12-31, 0000) x (by:a 9999)",
        "- [a] @effective[0000,) x @effective:9999-12 (0000)",
        "- [a] @effective[2026,2026-01-01)@effective:2026 x",
        "- [a] x (unsourced - owner fiat, )",
        "- [a] x (unsourced - owner fiat, (()",
        "- [a] x (unsourced - owner fiat, \u{e9})(2026)",
        "[[",
        "]]",
        "[[]]",
        "[[ ]]",
        "[[|]]",
        "[[#^]]",
        "[[#^0123456789ab]]",
        "[[a#^0123456789ab]]",
        "[[a#^0123456789ab|b]]",
        "[[a#^0123456789a\u{e9}]]",
        "[[a|b|c]]",
        "[[[[a]]]]",
        "[[a]][[b]]]]",
        "- x [[a]]",
        "- x_1 [[a]] [[b]]",
        "- \u{e9} [[a]]",
        "src:",
        "src:[[",
        "src:[[a]]",
        "src:[[a]] @",
        "src:[[a]] @m",
        "src:[[a]] @m99999999999999999999999",
        "src:[[a]] p.",
        "src:[[a]] p.99999999999999999999999",
        "src:[[a]] @9999-99-99",
        "xsrc:[[a]] \u{e9}src:[[a]] src:[[a]]\u{e9}",
        "- [a] x src:[[a]] @m1src:[[b]] @2026-11-28",
        "code://",
        "code://@",
        "code://@0123456",
        "code://a@0123456",
        "code://a@012345",
        "code://a/@0123456",
        "code://a//b@0123456",
        "code:///a@0123456",
        "code://a/b/c/@0123456",
        "code://a/b/c/d#@0123456",
        "code://a/b/c#x@0123456",
        "code://a/b/c/d#L0@0123456",
        "code://a/b/c/d#L1-L0@0123456",
        "code://a/b/c/d#L99999999999@0123456",
        "code://a/b/c/d#L4294967295-L4294967296@0123456",
        "code://a/b/c/d#L18446744073709551616@0123456",
        "code://a/b/c/d#L-1@0123456",
        "code://a/b/c/d#L1-L@0123456",
        "code://a/b/c/d#L@0123456",
        "code://a/b/c/d#%4C1@0123456",
        "code://a/b/c/d#%4c1@0123456",
        "code://%@0123456",
        "code://%4@0123456",
        "code://%ff@0123456",
        "code://a/b/c/d#%ff@0123456",
        "code://%00/%0a/%2F/%23@0123456",
        "code://a/b/c/d%@0123456",
        "code://a/b/c/d%4@0123456",
        "code://a/b/c/d%41@0123456%",
        "code://\u{e9}/\u{1f600}/\u{130}/\u{212a}#\u{1e9e}@0123456",
        "code://a@0123456@abcdef0@",
        "code://a@@@@@@@0123456",
        "code://a/b/c/d#a#b#c@0123456",
        "xcode://a@0123456 \u{e9}code://a@0123456 code://a@0123456\u{e9}",
        "- [a] code://example.test/acme/payments@0123456 code://example.test/acme/paymentsx@0123456 code://example.test/acme/payments/@0123456",
        "a\0b\n- [fact] x\0y #stated (by:a\0 2026)\n\0",
        "a\rb\rc",
        "a\r\nb\rc\n\rd",
        "- [a] x\r\r\n",
        "\n\n\n",
    ]
    .iter()
    .map(|s| s.as_bytes().to_vec())
    .collect();

    // A commit of exactly 64, of 65 and of a thousand digits.
    for digits in [6, 7, 39, 40, 41, 63, 64, 65, 1000] {
        files.push(format!("- [a] code://a/b/c/d@{}", "a".repeat(digits)).into_bytes());
    }
    // Bytes that are not UTF-8, where a parser cares.
    files.extend([
        b"\xff\xfe- [fact] \xc3 #stated (by:a 2026)\n".to_vec(),
        b"---\ntitle: \xff\n---\n# \xc3\n- [a\x80] x\n".to_vec(),
        b"- [a] x [[\xf0\x9f\x98]] src:[[\xe2\x82]] @m1 code://a/b\xff/c@0123456\xc3".to_vec(),
        b"\xef\xbb\xbf---\n\xef\xbb".to_vec(),
        b"- [a] x (by:a 2026)\xf0".to_vec(),
        b"\xff\xfe-\x00 \x00[\x00a\x00]\x00 \x00x\x00\n\x00".to_vec(),
        vec![0x80; 4096],
        (0u8..=255).collect(),
        (0u8..=255).rev().cycle().take(5000).collect(),
    ]);
    // Frontmatter values the YAML subset reads.
    for value in [
        ": x",
        "\"",
        "\"k",
        "\"k\"",
        "\"k\" x",
        "'k': 'v",
        "\u{e9}\"k\u{e9}\": v",
        "k:",
        "k: ",
        "k:\u{e9}",
        "k: [",
        "k: [a, \"b",
        "k: [a, 'b''",
        "k: [\u{e9}, \u{1f600}\u{e9}]\u{e9}",
        "k: [\"\u{e9}\"\u{e9}, '\u{e9}'\u{e9}, \u{e9}",
        "k: [,,,]",
        "k: []]]",
        "k: [\n  a,\n  b\n",
        "k: |",
        "k: |+9\n  x",
        "k: >-\n\u{3000}x\n \u{e9}\n",
        "k: |\n\u{e9}",
        "k: \"\\x\"",
        "k: \"\\x4\"",
        "k: \"\\u12\"",
        "k: \"\\UFFFFFFFF\"",
        "k: \"\\ud800\"",
        "k: \"\\",
        "k: \"a\\\n  b\\\\\n  c\"",
        "k: '\n\n\n",
        "k: ''''",
        "k: &a *b !c",
        "k: {a: [}",
        "k: # only a comment",
        "k: a #\u{e9}",
        "k:\n  - \n  -\n  - \"\n  - '\n",
        "k:\n- a\n-\n- \u{e9}\n",
        "k:\n  n: v\n",
        "#k: v",
        "-k: v",
        " k: v",
        "k : v",
        "k:v",
        "::::",
        "title:\n  wrapped\n\n  title\n",
        "title: ~",
        "title: null",
        "title: \u{a0}\u{3000}",
        "title: \"\"",
        "type: [a]",
        "author: \u{130}\u{1e9e}\u{212a}",
    ] {
        files.push(format!("---\n{value}\n---\n# H\n{observation}\n").into_bytes());
        files.push(format!("---\r\n{value}\r\n---\r\n# H\r\n{observation}").into_bytes());
    }
    // Repeated and nested markers.
    for (marker, times) in [
        ("#", 5000),
        ("[", 5000),
        ("[[", 5000),
        ("]]", 5000),
        ("[[a]]", 3000),
        ("(", 5000),
        ("(by:", 3000),
        ("(by:a 2026)", 3000),
        ("@effective:2026 ", 3000),
        ("code://", 3000),
        ("code://a@0123456 ", 2000),
        ("src:[[a]] @m1 ", 2000),
        ("%", 5000),
        ("@", 5000),
        ("|", 5000),
        ("-", 5000),
        ("`", 5000),
        ("\u{301}", 5000),
        ("\u{1f600}", 5000),
        ("---\n", 3000),
        ("```\n", 3001),
        ("- [a] x\n", 3000),
        ("\r", 5000),
        ("\n", 5000),
        ("# h\n## Observations\n", 1500),
    ] {
        files.push(marker.repeat(times).into_bytes());
        files.push(format!("- [a] {}", marker.repeat(times)).into_bytes());
        files.push(format!("---\ntitle: {}\n---\n", marker.repeat(times)).into_bytes());
    }
    // A line of a megabyte, and one that is a megabyte of one token.
    files.push(format!("- [a] {} #stated (by:a 2026)", "x".repeat(1 << 20)).into_bytes());
    files.push(format!("- [a] [[{}]]", "\u{e9}".repeat(1 << 19)).into_bytes());
    files.push(format!("code://{}@0123456", "a/".repeat(1 << 18)).into_bytes());
    files
}

fn whole_file_notes() -> Vec<(String, Vec<u8>)> {
    let mut files = Vec::new();
    for (i, content) in whole_files().into_iter().enumerate() {
        // Derived, and as a source: the reader takes the two layers differently.
        files.push((format!("whole/n{i}.md"), content.clone()));
        files.push((format!("sources/whole/n{i}.md"), content));
    }
    files
}

#[test]
fn notes_with_every_special_at_every_boundary_of_a_line_are_indexed_and_served() {
    let mut tally = Tally::new();
    // Every 16th of the notes; the slow test below takes them all.
    let files = line_notes(16);
    let lines: usize = files
        .iter()
        .map(|(_, c)| c.iter().filter(|b| **b == b'\n').count())
        .sum();
    println!("07vb lines (fast): {} notes, {lines} lines", files.len());
    serve_notes(&mut tally, "lines (fast)", &files);
    tally.finish("lines (fast)");
}

#[test]
#[ignore = "audit P0 evidence, slow: every special at every boundary of every line template, about 50,000 lines"]
fn every_note_line_of_the_full_table_is_indexed_and_served() {
    let mut tally = Tally::new();
    let files = line_notes(1);
    let lines: usize = files
        .iter()
        .map(|(_, c)| c.iter().filter(|b| **b == b'\n').count())
        .sum();
    println!("07vb lines (full): {} notes, {lines} lines", files.len());
    for chunk in files.chunks(60) {
        serve_notes(&mut tally, "lines (full)", chunk);
    }
    tally.finish("lines (full)");
}

#[test]
fn notes_with_every_special_in_their_frontmatter_are_indexed_and_served() {
    let mut tally = Tally::new();
    // Every 97th of the notes (a prime, so that every special and every boundary
    // comes up); the slow test below takes them all.
    let files = document_notes(97);
    println!("07vb documents (fast): {} notes", files.len());
    serve_notes(&mut tally, "documents (fast)", &files);
    tally.finish("documents (fast)");
}

#[test]
#[ignore = "audit P0 evidence, slow: every special at every boundary of the frontmatter, about 27,000 notes"]
fn every_document_of_the_full_table_is_indexed_and_served() {
    let mut tally = Tally::new();
    let files = document_notes(1);
    println!("07vb documents (full): {} notes", files.len());
    for chunk in files.chunks(400) {
        serve_notes(&mut tally, "documents (full)", chunk);
    }
    tally.finish("documents (full)");
}

#[test]
fn hostile_whole_files_are_indexed_and_served() {
    let mut tally = Tally::new();
    let files = whole_file_notes();
    println!("07vb whole files: {} notes", files.len());
    for chunk in files.chunks(150) {
        serve_notes(&mut tally, "whole files", chunk);
    }
    tally.finish("whole files");
}

/// Frontmatter lines from every key form, every value form and every special, placed
/// at every character boundary of the line: before and after every quote, bracket,
/// comma and colon. The frontmatter reader walks flow lists, quoted keys and quoted
/// values byte by byte (src/vault/frontmatter.rs:108 to 122 and 385 to 421). One note
/// per line; every `stride`-th is kept.
fn frontmatter_piece_notes(stride: usize) -> Vec<(String, Vec<u8>)> {
    let keys = ["title", "\"title\"", "'title'", "\"ti:tle\"", "\"t", "'"];
    let values = [
        "[a, \"b c\", 'd''e', f]",
        "[\"a\",'b']",
        "[a,b,]",
        "[,]",
        "[\"",
        "['",
        "[a",
        "[",
        "\"a\\x4\\u00\\U0001F6\"",
        "\"a\\",
        "'a''",
        "|-",
        ">",
        "&a",
        "{a: b}",
        "a #c",
    ];
    let mut files = Vec::new();
    let mut n = 0usize;
    for key in keys {
        for value in values {
            let line = format!("{key}: {value}");
            let mut variants = vec![line.clone().into_bytes()];
            for special in specials() {
                variants.extend(at_every_boundary(&line, &special));
            }
            for variant in variants {
                n += 1;
                if !n.is_multiple_of(stride) {
                    continue;
                }
                let mut content = b"---\n".to_vec();
                content.extend_from_slice(&variant);
                content.extend_from_slice(b"\n  - item\ntype: x\n---\n# Body\n");
                files.push((format!("fm/n{n}.md"), content));
            }
        }
    }
    files
}

#[test]
fn frontmatter_lines_built_from_every_piece_are_indexed_and_served() {
    let mut tally = Tally::new();
    // Every 401st (a prime); the slow test below takes every 5th.
    let files = frontmatter_piece_notes(401);
    println!("07vb frontmatter pieces (fast): {} notes", files.len());
    serve_notes(&mut tally, "frontmatter pieces (fast)", &files);
    tally.finish("frontmatter pieces (fast)");
}

#[test]
#[ignore = "audit P0 evidence, slow: every 5th line of the frontmatter piece table, about 19,000 notes, indexed and searched"]
fn every_fifth_frontmatter_piece_is_indexed_and_searched() {
    let mut tally = Tally::new();
    let files = frontmatter_piece_notes(5);
    println!("07vb frontmatter pieces (full): {} notes", files.len());
    // Indexed in roots of 2,000 notes, then searched and listed, without reading each.
    for chunk in files.chunks(2000) {
        let tmp = tempfile::tempdir().unwrap();
        let t = bare_root(&tmp.path().join("root"));
        for (rel, content) in chunk {
            write_bytes(&t, rel, content);
        }
        if !index(&t, &mut tally, "frontmatter pieces (full)") {
            continue;
        }
        let mut ctx = reader(&t);
        for args in [
            json!({"query": "title item", "scope": ["notes"], "limit": 200, "verbosity": "detailed"}),
            json!({"query": "a", "mode": "literal", "scope": ["notes"], "limit": 200}),
        ] {
            tally.call(&mut ctx, "search", &args);
        }
        for (rel, _) in chunk.iter().step_by(50) {
            tally.call(
                &mut ctx,
                "read",
                &json!({"note": rel, "verbosity": "detailed"}),
            );
        }
        tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    }
    tally.finish("frontmatter pieces (full)");
}

/// The public function the indexer and every tool read a note's bytes with, on the
/// full tables. This is a screen, not a surface: it shows which bytes to place in a
/// vault, and the tests above and below place them.
#[test]
fn the_note_reader_takes_the_full_tables() {
    let mut tally = Tally::new();
    let mut notes = 0usize;
    let ids = [REPO, "a", "a/b", "\u{e9}/\u{1f600}"];
    for (rel, content) in line_notes(1)
        .into_iter()
        .chain(document_notes(1))
        .chain(frontmatter_piece_notes(1))
        .chain(whole_file_notes())
    {
        notes += 1;
        tally.run(&rel, || exograph::vault::parse_note(&rel, &content, &ids));
    }
    // Anchors alone: every special at every boundary of each form, as text.
    for template in [
        format!("code://{REPO}/src/price.rs#Client.price@{COMMIT}"),
        format!("code://{REPO}/src/a%20b.rs#L10-L42@0123456) and more"),
        format!("code://{REPO}@0123456789"),
        "code://a/b/c/d/e#%4C10@abcdef0".to_string(),
    ] {
        for special in TEXT_SPECIALS {
            for anchor in at_every_boundary(&template, special.as_bytes()) {
                let text = String::from_utf8_lossy(&anchor).into_owned();
                tally.run(&text, || exograph::vault::parse_anchor(&text, &ids));
            }
        }
    }
    println!("07vb reader: {notes} notes");
    tally.finish("reader");
}

// ---------------------------------------------------------------------------
// File names and the state of the vault directory
// ---------------------------------------------------------------------------

#[test]
fn hostile_file_names_and_vault_states_are_indexed_and_served() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = bare_root(&tmp.path().join("root"));
    let vault = t.vault().vault_dir();
    let body = "# Same title\n\n- [fact] One #stated (by:alex 2026) (unsourced - owner fiat, here) (2026)\n- depends_on [[Same title]]\n";
    let mut names: Vec<String> = [
        "a.md",
        "A.MD",
        ".md",
        "..md",
        "-.md",
        "--help.md",
        "-rf.md",
        " .md",
        "a b.md",
        "a\tb.md",
        "a\nb.md",
        "a\rb.md",
        "a#b.md",
        "a#^0123456789ab.md",
        "[[a]].md",
        "a|b.md",
        "a%20b.md",
        "a%.md",
        "a?.md",
        "a*.md",
        "**.md",
        "[a-z].md",
        "{a,b}.md",
        "a\\b.md",
        "a:b.md",
        "a\"b.md",
        "a'b.md",
        "code:.md",
        "src:[[x]].md",
        "caf\u{e9}.md",
        "cafe\u{301}.md",
        "\u{130}stanbul.md",
        "\u{1e9e}.md",
        "\u{212a}elvin.md",
        "\u{212b}.md",
        "\u{fb01}.md",
        "\u{1f600}.md",
        "\u{feff}.md",
        "\u{200b}.md",
        "\u{202e}dm.x.md",
        "\u{3000}.md",
        "a.md.md",
        "a.markdown",
        "a.md ",
        "sub/deep/er/a.md",
        "sub/.hidden/a.md",
        ".hidden/a.md",
        "sub/caf\u{e9}/\u{1f600}/a.md",
        "sources/a.md",
        "Sources/a.md",
        "sources.md",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    names.push(format!("{}.md", "n".repeat(252)));
    names.push(format!("{}.md", "\u{e9}".repeat(126)));
    let mut placed = Vec::new();
    for name in &names {
        let path = vault.join(name);
        // A name the file system refuses is not a state the vault can be in.
        if std::fs::create_dir_all(path.parent().unwrap()).is_ok()
            && std::fs::write(&path, body).is_ok()
        {
            placed.push(name.clone());
        }
    }
    // Things that are not notes, under names that say they are.
    std::fs::create_dir_all(vault.join("dir.md/inner.md")).unwrap();
    std::fs::write(vault.join("dir.md/inner.md/x.md"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::symlink;
        symlink("a.md", vault.join("link.md")).unwrap();
        symlink("nowhere.md", vault.join("dangling.md")).unwrap();
        symlink(".", vault.join("loop")).unwrap();
        symlink(tmp.path(), vault.join("outside")).unwrap();
        symlink("link-b.md", vault.join("link-a.md")).unwrap();
        symlink("link-a.md", vault.join("link-b.md")).unwrap();
    }
    std::fs::write(vault.join("empty.md"), "").unwrap();
    println!(
        "07vb names: {} of {} names placed",
        placed.len(),
        names.len()
    );

    assert!(index(&t, &mut tally, "names"), "{:?}", tally.errors);
    let mut ctx = reader(&t);
    let asked: Vec<String> = names
        .iter()
        .cloned()
        .chain(
            [
                "link.md",
                "dangling.md",
                "loop/a.md",
                "outside/root/exograph.toml",
                "link-a.md",
                "dir.md",
                "dir.md/inner.md",
                "dir.md/inner.md/x.md",
                "empty.md",
                "Same title",
                "same TITLE",
                "CAF\u{c9}",
                "caf\u{e9}",
                "cafe\u{301}",
                "i\u{307}stanbul",
                "ISTANBUL",
                "\u{df}",
                "SS",
                "kelvin",
                "\u{c5}",
            ]
            .iter()
            .map(|s| s.to_string()),
        )
        .collect();
    for name in &asked {
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": name, "verbosity": "detailed"}),
        );
        tally.call(&mut ctx, "links", &json!({"note": name, "depth": 5}));
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "One", "scope": ["notes"], "path": name}),
        );
    }
    tally.call(&mut ctx, "status", &json!({}));

    // The vault changes under a session that has read it: a note is cut short, grows,
    // is replaced by a directory and by a link, and goes away, with the index as it
    // was. Every tool reads the file as it is now beside rows that describe the old one.
    let long: String = (0..200)
        .map(|i| format!("- [fact] Line {i} code://{REPO}/src/a.rs#L{i}@{COMMIT} #stated (by:alex 2026) (unsourced - owner fiat, here) (2026)\n- depends_on [[Same title]]\n"))
        .collect();
    write_bytes(&t, "moving.md", long.as_bytes());
    assert!(index(&t, &mut tally, "moving"));
    let mut ctx = reader(&t);
    let states: Vec<Box<dyn Fn()>> = vec![
        Box::new(|| std::fs::write(vault.join("moving.md"), "").unwrap()),
        Box::new(|| std::fs::write(vault.join("moving.md"), "- [fact] \u{e9}").unwrap()),
        Box::new(|| std::fs::write(vault.join("moving.md"), b"\xff\xfe\n\n\n").unwrap()),
        Box::new(|| std::fs::write(vault.join("moving.md"), long.repeat(3)).unwrap()),
        Box::new(|| {
            std::fs::write(
                vault.join("moving.md"),
                long.replace("- [fact]", "- [\u{e9}]"),
            )
            .unwrap()
        }),
        Box::new(|| {
            std::fs::remove_file(vault.join("moving.md")).unwrap();
            std::fs::create_dir(vault.join("moving.md")).unwrap();
        }),
        Box::new(|| {
            std::fs::remove_dir(vault.join("moving.md")).unwrap();
            #[cfg(unix)]
            std::os::unix::fs::symlink("a.md", vault.join("moving.md")).unwrap();
        }),
        Box::new(|| {
            let _ = std::fs::remove_file(vault.join("moving.md"));
        }),
    ];
    for change in &states {
        change();
        for args in [
            json!({"note": "moving.md", "verbosity": "detailed"}),
            json!({"note": "moving.md", "lines": [150, 400], "verbosity": "detailed"}),
            json!({"note": "moving.md", "lines": [400, 401]}),
        ] {
            tally.call(&mut ctx, "read", &args);
        }
        tally.call(
            &mut ctx,
            "links",
            &json!({"note": "moving.md", "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "links",
            &json!({"note": "a.md", "depth": 3, "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "links",
            &json!({"repo": REPO, "path": "src/a.rs", "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "Line", "scope": ["notes"], "verbosity": "detailed", "limit": 200}),
        );
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "Line 150", "scope": ["notes"], "as_of": "2026"}),
        );
        tally.call(&mut ctx, "map", &json!({"node": REPO}));
    }
    tally.finish("names and states");
}

// ---------------------------------------------------------------------------
// Tool arguments
// ---------------------------------------------------------------------------

/// A small indexed vault whose notes have titles that fold, normalise and sort oddly.
fn argument_root(dir: &Path) -> TestRoot {
    let t = bare_root(dir);
    t.write_note(
        "projects/pricing.md",
        &format!(
            "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n\
             - [decision] Prices go through code://{REPO}/src/price.rs#Client.price@{COMMIT} #inferred (by:alex 2026-11-30) src:[[Pricing review]] @m4 (2026-11-28)\n\
             - [fact] Rounding is to ten #stated (by:alex 2026-12-01) (unsourced - owner fiat, review 2026-12-01) (2026-12-01)\n\
             - [supersedes] Rounding is to five [[Pricing#^0123456789ab]] #stated (by:{AGENT} 2026-12-02) (unsourced - owner fiat, review) (2026-12-02)\n\
             \n## Relations\n\n- depends_on [[\u{130}stanbul]]\n- depends_on [[Pricing]]\n"
        ),
    );
    t.write_note(
        "sources/review.md",
        "---\ntitle: Pricing review\n---\nm4 Alex: every price goes through the client.\n",
    );
    t.write_note("a/dup.md", "---\ntitle: Dup\n---\nThe first.\n");
    t.write_note("b/dup.md", "---\ntitle: Dup\n---\nThe second.\n");
    t.write_note("c/dup.md", "---\ntitle: DUP\n---\nThe third.\n");
    t.write_note(
        "odd/istanbul.md",
        "---\ntitle: \u{130}stanbul\n---\n- [fact] \u{130}\u{1e9e}\u{212a} e\u{301} \u{1f600} #stated (by:alex 2026) (unsourced - owner fiat, x) (2026)\n",
    );
    t.write_note("odd/empty.md", "");
    t.write_note("odd/crlf.md", "# CRLF\r\n\r\nline two\r\nline three");
    t
}

/// Strings that are hostile as any argument: empty, blank, operators only, very long,
/// with every special, and shaped like the other arguments.
fn hostile_strings() -> Vec<String> {
    let mut out: Vec<String> = [
        "",
        " ",
        "\t\n",
        "\u{3000}",
        "\0",
        "a\0b",
        "\"",
        "\"\"",
        "\" OR \"",
        "*",
        "**",
        "?",
        "+",
        "-",
        "--",
        "AND",
        "OR NOT",
        "NEAR(a b)",
        "a AND",
        "^",
        "$",
        "(",
        ")",
        "()",
        "[",
        "]",
        "[]",
        "[[",
        "[[]]",
        "{",
        "{1,",
        "a{99999}",
        "(?i)",
        "(?",
        "\\",
        "\\A",
        "\\z",
        "\\p{",
        "\\u{110000}",
        "(a|",
        "(((((((((((a)))))))))))",
        "a**",
        ".*.*.*.*.*.*.*.*.*.*x",
        "\\b\\B",
        "title:",
        "title:x",
        "note_text:x",
        "{title body}:x",
        "x*",
        "\"x\"*",
        "x NOT y",
        "- [fact]",
        "#stated",
        "(by:alex 2026)",
        "code://",
        "code://@",
        "src:[[x]]",
        "[[Pricing#^0123456789ab]]",
        "Pricing#^0123456789ab",
        "Pricing#",
        "#",
        "#^",
        "./",
        "/",
        "//",
        "../",
        "../../exograph.toml",
        "/etc/passwd",
        "projects/pricing",
        "projects/pricing.md",
        "PROJECTS/PRICING.MD",
        "projects//pricing.md",
        "projects/./pricing.md",
        "projects/pricing.md/",
        "projects\\pricing.md",
        ".md",
        "a.md",
        "Dup",
        "dup",
        "DUP",
        "\u{130}stanbul",
        "i\u{307}stanbul",
        "istanbul",
        "\u{131}stanbul",
        "pricing",
        "PRICING",
        "Pr\u{131}c\u{131}ng",
        "\u{212a}",
        "\u{1e9e}",
        "\u{df}",
        "SS",
        "e\u{301}",
        "\u{e9}",
        "\u{1f600}",
        "\u{feff}",
        "\u{202e}",
        "\u{fffd}",
        "0",
        "-1",
        "9223372036854775807",
        "9223372036854775808",
        "18446744073709551615",
        "18446744073709551616",
        "1e999",
        "NaN",
        "0000",
        "0000-00-00",
        "9999-12-31",
        "99999-01-01",
        "2026-02-30",
        "2026-13",
        "-2026",
        "2026-11-30T25:61:61Z",
        "1970-01-01T00:00:00Z",
        "@0",
        "@-1",
        "@99999999999999999999",
        "sha256:",
        "sha256:zz",
        "null",
        "true",
        "{}",
        "[]",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    for special in TEXT_SPECIALS {
        out.push(format!("{special}Pricing"));
        out.push(format!("Pri{special}cing"));
        out.push(format!("Pricing{special}"));
        out.push(special.repeat(3));
    }
    out.push("x".repeat(100_000));
    out.push("x ".repeat(5_000));
    out.push("\u{1f600}".repeat(20_000));
    out.push("(".repeat(5_000));
    out.push("[[".repeat(5_000));
    out.push("a/".repeat(5_000));
    out.push("\"".repeat(5_001));
    out
}

/// Values that are hostile as a number, a list or a flag.
fn hostile_values() -> Vec<Value> {
    vec![
        Value::Null,
        json!(true),
        json!(false),
        json!(0),
        json!(-1),
        json!(1),
        json!(2),
        json!(200),
        json!(201),
        json!(2000),
        json!(2001),
        json!(4294967295u64),
        json!(4294967296u64),
        json!(i64::MAX),
        json!(i64::MIN),
        json!(u64::MAX),
        json!(0.5),
        json!(-0.0),
        json!(1e308),
        json!(1.0),
        json!(""),
        json!("1"),
        json!([]),
        json!([0]),
        json!([0, 0]),
        json!([1, 0]),
        json!([0, 1]),
        json!([1, 1]),
        json!([2, 1]),
        json!([1, 2, 3]),
        json!([-1, 1]),
        json!([1, -1]),
        json!([1, 4294967295u64]),
        json!([4294967295u64, 4294967295u64]),
        json!([4294967295u64, 4294967296u64]),
        json!([4294967296u64, 4294967297u64]),
        json!([u64::MAX, u64::MAX]),
        json!([1, u64::MAX]),
        json!([i64::MAX, i64::MAX]),
        json!([1.5, 2.5]),
        json!(["1", "2"]),
        json!([[1, 2]]),
        json!([null, null]),
        json!({}),
        json!({"a": 1}),
        json!([""]),
        json!(["notes"]),
        json!(["notes", "notes"]),
        json!(["org"]),
        json!(["person/alex"]),
        json!(["person/nobody"]),
        json!(["team/"]),
        json!(["../.."]),
        json!(["fact"]),
        json!(["superseded", "supersedes", "x", "X", ""]),
    ]
}

/// Every argument of a tool set, one at a time, to every hostile string and value,
/// with the others as in `base`.
fn one_argument_at_a_time(
    tally: &mut Tally,
    ctx: &mut Ctx,
    tool: &str,
    base: &Value,
    fields: &[&str],
) {
    let strings = hostile_strings();
    let values = hostile_values();
    for field in fields {
        for value in strings
            .iter()
            .map(|s| Value::String(s.clone()))
            .chain(values.iter().cloned())
        {
            let mut args = base.clone();
            args[*field] = value;
            tally.call(ctx, tool, &args);
        }
    }
}

#[test]
fn hostile_arguments_of_search_are_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    assert!(index(&t, &mut tally, "arguments"));
    let mut ctx = reader(&t);
    let fields = [
        "query",
        "mode",
        "scope",
        "case_sensitive",
        "vault",
        "path",
        "kind",
        "since",
        "until",
        "as_of",
        "group_by",
        "limit",
        "cursor",
        "verbosity",
    ];
    for mode in ["words", "literal", "regex"] {
        let base =
            json!({"query": "price", "mode": mode, "scope": ["notes"], "verbosity": "detailed"});
        one_argument_at_a_time(&mut tally, &mut ctx, "search", &base, &fields);
    }
    // The author filter, field by field.
    for field in ["id", "kind", "principal", "agent", "model", "person"] {
        for value in hostile_strings().iter().take(140) {
            tally.call(
                &mut ctx,
                "search",
                &json!({"query": "price", "scope": ["notes"], "author": {field: value}}),
            );
        }
    }
    // A cursor of one search given to another, and a cursor after the vault changed.
    let first = tally
        .call(
            &mut ctx,
            "search",
            &json!({"query": "the", "scope": ["notes"], "limit": 1}),
        )
        .unwrap();
    if let Some(cursor) = first["cursor"].as_str() {
        for args in [
            json!({"query": "the", "scope": ["notes"], "limit": 1, "cursor": cursor}),
            json!({"query": "other", "scope": ["notes"], "cursor": cursor}),
            json!({"query": "the", "mode": "regex", "scope": ["notes"], "cursor": cursor}),
            json!({"query": "the", "scope": ["notes"], "cursor": format!("{cursor}x")}),
            json!({"query": "the", "scope": ["notes"], "cursor": &cursor[..cursor.len() / 2]}),
            json!({"query": "the", "scope": ["notes"], "cursor": cursor.to_uppercase()}),
        ] {
            tally.call(&mut ctx, "search", &args);
        }
        t.write_note("projects/pricing.md", "");
        assert!(index(&t, &mut tally, "arguments, after a change"));
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "the", "scope": ["notes"], "limit": 1, "cursor": cursor}),
        );
    }
    tally.finish("search arguments");
}

#[test]
fn hostile_arguments_of_read_links_map_and_status_are_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    assert!(index(&t, &mut tally, "arguments"));
    let mut ctx = reader(&t);
    for note in [
        "projects/pricing.md",
        "odd/empty.md",
        "odd/crlf.md",
        "sources/review.md",
    ] {
        one_argument_at_a_time(
            &mut tally,
            &mut ctx,
            "read",
            &json!({"note": note, "verbosity": "detailed"}),
            &[
                "note",
                "vault",
                "lines",
                "max_lines",
                "verbosity",
                "as_of",
                "ref",
                "anchor",
            ],
        );
        one_argument_at_a_time(
            &mut tally,
            &mut ctx,
            "links",
            &json!({"note": note, "verbosity": "detailed"}),
            &[
                "note",
                "vault",
                "line_id",
                "direction",
                "kind",
                "depth",
                "group_by",
                "limit",
                "cursor",
                "verbosity",
            ],
        );
    }
    // Every span of a short note, with every limit: first and last line, one past the
    // end, and the largest numbers the schema lets through.
    for note in ["odd/crlf.md", "odd/empty.md", "projects/pricing.md"] {
        for first in [1u64, 2, 3, 4, 5, 18, 19, 4294967295] {
            for last in [1u64, 2, 3, 4, 5, 18, 19, 4294967295] {
                for max_lines in [1, 2, 2000] {
                    tally.call(
                        &mut ctx,
                        "read",
                        &json!({"note": note, "lines": [first, last], "max_lines": max_lines, "verbosity": "detailed"}),
                    );
                }
            }
        }
    }
    // The anchor argument of `read`, which the vault's anchor reader takes.
    let template = format!("code://{REPO}/src/price.rs#Client.price@{COMMIT}");
    for special in TEXT_SPECIALS {
        for anchor in at_every_boundary(&template, special.as_bytes())
            .into_iter()
            .step_by(3)
        {
            let anchor = String::from_utf8(anchor).unwrap();
            tally.call(&mut ctx, "read", &json!({"anchor": anchor}));
        }
    }
    // Links from code, which the vault answers from its anchors.
    one_argument_at_a_time(
        &mut tally,
        &mut ctx,
        "links",
        &json!({"repo": REPO, "path": "src/price.rs", "direction": "in"}),
        &["repo", "path", "symbol"],
    );
    one_argument_at_a_time(
        &mut tally,
        &mut ctx,
        "map",
        &json!({}),
        &["node", "ref", "budget_tokens", "verbosity"],
    );
    one_argument_at_a_time(
        &mut tally,
        &mut ctx,
        "status",
        &json!({}),
        &["repo", "verbosity"],
    );
    // No arguments, arguments that are no object, and a tool that does not exist.
    for tool in [
        "search",
        "read",
        "links",
        "map",
        "status",
        "note_append",
        "",
        "Search",
        "\u{e9}",
    ] {
        for args in [
            json!({}),
            Value::Null,
            json!([]),
            json!("x"),
            json!(1),
            json!({"": ""}),
            json!({"\u{e9}": 1}),
        ] {
            tally.call(&mut ctx, tool, &args);
        }
    }
    tally.finish("read, links, map and status arguments");
}

// ---------------------------------------------------------------------------
// note_append
// ---------------------------------------------------------------------------

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the audit"})
}

#[test]
fn hostile_arguments_of_note_append_are_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    assert!(index(&t, &mut tally, "arguments"));
    let mut ctx = writer(&t);
    let existing = std::fs::read(t.vault().vault_dir().join("projects/pricing.md")).unwrap();
    let checksum = note_checksum(&existing);

    // Top-level arguments, on a note that exists and on one that does not.
    let fields = [
        "vault",
        "note",
        "expected_checksum",
        "title",
        "type",
        "observations",
        "relations",
        "model",
        "verbosity",
    ];
    one_argument_at_a_time(
        &mut tally,
        &mut ctx,
        "note_append",
        &json!({"note": "projects/pricing.md", "expected_checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "observations": [observation("hello")]}),
        &fields,
    );
    one_argument_at_a_time(
        &mut tally,
        &mut ctx,
        "note_append",
        &json!({"note": "new/never.md", "title": "Never", "observations": [observation("hello")], "expected_checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000"}),
        &fields,
    );
    // Note paths, with `.md` added so that the schema lets them through.
    for name in hostile_strings() {
        if name.len() > 20_000 {
            continue;
        }
        tally.call(
            &mut ctx,
            "note_append",
            &json!({"note": format!("{name}.md"), "expected_checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "observations": [observation("hello")]}),
        );
    }
    // Every field of an observation, a source and a relation. The checksum is wrong on
    // purpose: the lines are validated before it is compared, so nothing is written
    // and the note stays as it is for the next row.
    let wrong = "sha256:1111111111111111111111111111111111111111111111111111111111111111";
    let strings = hostile_strings();
    let values = hostile_values();
    let all = || {
        strings
            .iter()
            .filter(|s| s.len() <= 20_000)
            .map(|s| Value::String(s.clone()))
            .chain(values.iter().cloned())
    };
    for field in [
        "category",
        "text",
        "provenance",
        "sources",
        "unsourced",
        "date",
        "effective_from",
        "effective_to",
    ] {
        for value in all() {
            let mut line = observation("hello");
            if field == "sources" {
                line.as_object_mut().unwrap().remove("unsourced");
            }
            line[field] = value;
            tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": "projects/pricing.md", "expected_checksum": wrong, "observations": [line]}),
            );
        }
    }
    for field in ["title", "at"] {
        for value in all() {
            let mut source = json!({"title": "Pricing review", "at": "m4"});
            source[field] = value;
            tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": "projects/pricing.md", "expected_checksum": wrong,
                        "observations": [{"category": "fact", "text": "hello", "provenance": "stated", "sources": [source]}]}),
            );
        }
    }
    for field in ["type", "target"] {
        for value in all() {
            let mut relation = json!({"type": "depends_on", "target": "Pricing"});
            relation[field] = value;
            tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": "projects/pricing.md", "expected_checksum": wrong, "relations": [relation]}),
            );
        }
    }
    // The text of an observation, with every special at every boundary of a text that
    // holds an anchor and a link: the server reads its own line back before it writes.
    let template =
        format!("See code://{REPO}/src/price.rs#Client.price@{COMMIT} and [[Pricing]] too");
    for special in TEXT_SPECIALS {
        for text in at_every_boundary(&template, special.as_bytes())
            .into_iter()
            .step_by(2)
        {
            let text = String::from_utf8(text).unwrap();
            tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": "projects/pricing.md", "expected_checksum": wrong,
                        "observations": [{"category": "fact", "text": text, "provenance": "inferred"}]}),
            );
        }
    }
    // The note was never written.
    assert_eq!(
        std::fs::read(t.vault().vault_dir().join("projects/pricing.md")).unwrap(),
        existing
    );
    // Fifty and fifty-one lines, with the right checksum.
    for count in [50usize, 51] {
        let lines: Vec<Value> = (0..count)
            .map(|i| observation(&format!("line {i}")))
            .collect();
        tally.call(
            &mut ctx,
            "note_append",
            &json!({"note": "projects/pricing.md", "expected_checksum": checksum, "observations": lines}),
        );
    }
    tally.finish("note_append arguments");
}

/// `note_append` walks the note path one segment at a time (src/vault/append.rs:285 to
/// 360) and names the segments so far in its refusals. Paths through a link, through
/// a file, through a directory spelled in another case, and into a link, at every
/// depth, each with multi-byte names: every call is answered, and nothing is written
/// outside the vault.
#[test]
fn note_append_paths_through_links_and_files_are_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    let vault = t.vault().vault_dir();
    std::fs::create_dir_all(vault.join("d\u{e9}j\u{e0}/\u{1f600}")).unwrap();
    std::fs::write(vault.join("plain.md"), "x\n").unwrap();
    std::fs::write(vault.join("d\u{e9}j\u{e0}/file\u{130}"), "x\n").unwrap();
    std::fs::create_dir_all(tmp.path().join("outside")).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::symlink;
        symlink("projects", vault.join("linked")).unwrap();
        symlink(tmp.path().join("outside"), vault.join("out\u{e9}")).unwrap();
        symlink("../projects", vault.join("d\u{e9}j\u{e0}/up")).unwrap();
        symlink("plain.md", vault.join("note-link.md")).unwrap();
        symlink("nowhere.md", vault.join("dangling.md")).unwrap();
    }
    let mut ctx = writer(&t);
    let mut paths = Vec::new();
    for prefix in [
        "linked",
        "out\u{e9}",
        "d\u{e9}j\u{e0}/up",
        "plain.md",
        "d\u{e9}j\u{e0}/file\u{130}",
        "PROJECTS",
        "Projects",
        "D\u{c9}J\u{c0}",
        "de\u{301}ja\u{300}",
        "d\u{e9}j\u{e0}/\u{1f600}",
    ] {
        paths.push(format!("{prefix}/new.md"));
        paths.push(format!("{prefix}/a/b/new.md"));
        paths.push(format!("{prefix}/pricing.md"));
    }
    for name in ["note-link.md", "dangling.md", "plain.md"] {
        paths.push(name.to_string());
    }
    let mut kinds: BTreeMap<String, usize> = BTreeMap::new();
    for path in &paths {
        for title in [Value::Null, json!("T")] {
            let mut args = json!({"note": path, "observations": [observation("through")]});
            if !title.is_null() {
                args["title"] = title;
            }
            if tally.call(&mut ctx, "note_append", &args).is_none()
                && let Some(message) = tally.last_error.take()
            {
                // The refusal without the path: what kind of refusal it was.
                let kind = message.rsplit(": ").next().unwrap_or("").to_string();
                *kinds.entry(kind).or_default() += 1;
            }
        }
    }
    for (kind, count) in &kinds {
        println!("07vb note_append paths: {count} x {}", short(kind));
    }
    assert!(
        std::fs::read_dir(tmp.path().join("outside"))
            .unwrap()
            .next()
            .is_none(),
        "a write landed outside the vault"
    );
    tally.finish("note_append paths");
}

/// `note_append` onto notes that are already hostile: the server finds or makes the
/// section in the bytes of the file as it is, and reads the result back.
#[test]
fn note_append_onto_hostile_notes_is_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = bare_root(&tmp.path().join("root"));
    let mut files: Vec<Vec<u8>> = whole_files()
        .into_iter()
        .filter(|f| f.len() < 200_000)
        .collect();
    // Sections in every state: there, empty, last, cut short, repeated, in a fence,
    // with each line end, with no final line end.
    for eol in ["\n", "\r\n", "\r"] {
        for tail in ["", eol, "\u{e9}", "```", "---", "\0", " ", "\t"] {
            for body in [
                "## Observations",
                "## Observations ##",
                "## Observations\u{3000}",
                "  ## Observations",
                "## Relations{E}{E}## Observations",
                "## Observations{E}## Observations{E}## Relations{E}## Relations",
                "## Observations{E}{E}- [a] x{E}{E}{E}## Relations{E}- r [[x]]{E}{E}",
                "## Observations{E}```{E}## Relations",
                "```{E}## Observations{E}```{E}## Relations{E}```",
                "---{E}title: x{E}---{E}## Observations{E}# Top{E}## Relations",
                "---{E}## Observations{E}## Relations",
                "# Observations{E}### Relations{E}#### deep",
                "## Observations{E}- [a] x{E}### sub{E}text",
            ] {
                files.push(format!("{}{tail}", body.replace("{E}", eol)).into_bytes());
            }
        }
    }
    println!("07vb append onto: {} notes", files.len());
    let mut ctx = writer(&t);
    for (i, content) in files.iter().enumerate() {
        let rel = format!("onto/n{i}.md");
        write_bytes(&t, &rel, content);
        let mut checksum = note_checksum(content);
        // Twice: the second call finds the sections the first one made.
        for round in 0..2 {
            let answer = tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": rel, "expected_checksum": checksum,
                        "observations": [observation(&format!("round {round} \u{e9}")), observation("second")],
                        "relations": [{"type": "depends_on", "target": "Other \u{1f600}"}],
                        "verbosity": "detailed"}),
            );
            match answer {
                Some(answer) => checksum = answer["checksum"].as_str().unwrap().to_string(),
                None => break,
            }
        }
        // Relations only, and observations only, on the note as it is now.
        let now = std::fs::read(t.vault().vault_dir().join(&rel)).unwrap();
        tally.call(
            &mut ctx,
            "note_append",
            &json!({"note": rel, "expected_checksum": note_checksum(&now),
                    "relations": [{"type": "r", "target": "x"}]}),
        );
    }
    // What was written is indexed and read back.
    assert!(index(&t, &mut tally, "append onto"));
    let mut ctx = reader(&t);
    for i in 0..files.len() {
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": format!("onto/n{i}.md"), "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "links",
            &json!({"note": format!("onto/n{i}.md"), "verbosity": "detailed"}),
        );
    }
    tally.finish("note_append onto hostile notes");
}

// ---------------------------------------------------------------------------
// The write log, author records and the catalog
// ---------------------------------------------------------------------------

#[test]
fn hostile_write_logs_and_author_records_are_indexed_and_served() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    // One real write, so that the log, the record and their directories are as the
    // server makes them.
    let mut ctx = writer(&t);
    let made = tally
        .call(
            &mut ctx,
            "note_append",
            &json!({"note": "log/real.md", "title": "Real", "observations": [observation("a real line")],
                    "relations": [{"type": "depends_on", "target": "Pricing"}]}),
        )
        .unwrap();
    let author = made["author"]["id"].as_str().unwrap().to_string();
    let vault = t.vault().vault_dir();
    let writes = vault.join(".exograph/writes");
    let month = std::fs::read_dir(&writes)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let real_file = std::fs::read_dir(&month)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let real_line = std::fs::read_to_string(&real_file).unwrap();
    let real: Value = serde_json::from_str(real_line.trim()).unwrap();
    let session = real["session"].as_str().unwrap().to_string();
    let line_text = real["lines"][0].as_str().unwrap().to_string();

    // Entries that are well formed and say hostile things, and lines that are not
    // entries at all.
    let entry = |change: &dyn Fn(&mut Value)| {
        let mut e = real.clone();
        change(&mut e);
        e.to_string()
    };
    let mut lines: Vec<String> = vec![
        // The same entry again, and again with another number.
        real_line.trim().to_string(),
        entry(&|e| e["id"] = json!(format!("{session}.2"))),
        entry(&|e| e["id"] = json!(format!("{session}.18446744073709551615"))),
        entry(&|e| e["id"] = json!(format!("{session}.18446744073709551616"))),
        entry(&|e| e["id"] = json!(format!("{session}.0"))),
        entry(&|e| e["id"] = json!(format!("{session}.-1"))),
        entry(&|e| e["id"] = json!(format!("{session}.01"))),
        entry(&|e| e["id"] = json!(format!("{session}."))),
        entry(&|e| e["id"] = json!("")),
        entry(&|e| e["session"] = json!("\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}")),
        entry(&|e| e["session"] = json!("")),
        // Notes that are not there, are sources, are directories, leave the vault.
        entry(&|e| e["note"] = json!("nowhere.md")),
        entry(&|e| e["note"] = json!("sources/review.md")),
        entry(&|e| e["note"] = json!("../../exograph.toml")),
        entry(&|e| e["note"] = json!("/etc/passwd")),
        entry(&|e| e["note"] = json!("projects")),
        entry(&|e| e["note"] = json!("")),
        entry(&|e| e["note"] = json!("\0")),
        entry(&|e| e["note"] = json!("projects/pricing.md")),
        entry(&|e| e["note"] = json!("odd/empty.md")),
        // Lines that are in other notes, are empty, are huge, are not text.
        entry(&|e| e["lines"] = json!([])),
        entry(&|e| e["lines"] = json!([""])),
        entry(&|e| e["lines"] = json!(["", "", ""])),
        entry(&|e| e["lines"] = json!([" ", "\n", "\u{3000}"])),
        entry(&|e| e["lines"] = json!([line_text, line_text, line_text])),
        entry(&|e| e["lines"] = json!(["x".repeat(100_000)])),
        entry(&|e| e["lines"] = json!([1, null, {}])),
        entry(&|e| e["lines"] = json!("not a list")),
        // The checksum the write found.
        entry(&|e| e["before"] = Value::Null),
        entry(&|e| e["before"] = json!("")),
        entry(&|e| e["before"] = json!("sha256:")),
        entry(&|e| e["before"] = json!(1)),
        // Times.
        entry(&|e| e["time"] = json!("0000-00-00T00:00:00Z")),
        entry(&|e| e["time"] = json!("9999-12-31T23:59:60Z")),
        entry(&|e| e["time"] = json!("99999-12-31T23:59:59Z")),
        entry(&|e| e["time"] = json!("1970-01-01T00:00:00+99:99")),
        entry(&|e| e["time"] = json!("")),
        entry(&|e| e["time"] = json!(0)),
        // Authors.
        entry(&|e| e["author"] = json!("00000000")),
        entry(&|e| e["author"] = json!("\u{e9}\u{e9}\u{e9}\u{e9}")),
        entry(&|e| e["author"] = json!("")),
        // Versions.
        entry(&|e| e["v"] = json!(0)),
        entry(&|e| e["v"] = json!(2)),
        entry(&|e| e["v"] = json!(4294967296u64)),
        entry(&|e| e["v"] = json!(-1)),
        entry(&|e| e["v"] = json!("1")),
        // The read-set.
        entry(&|e| e["served"] = json!({})),
        entry(&|e| e["served"] = Value::Null),
        entry(&|e| e["served"] = json!([])),
        entry(&|e| {
            e["served"] = json!({"code": ["code://", "code://@", "\u{e9}", "", format!("code://{REPO}/a#L0@{COMMIT}"), format!("code://{REPO}@{COMMIT}")],
                 "commits": ["", "code://x@0123456", format!("code://{REPO}@{COMMIT}")],
                 "notes": [{"vault": "", "path": "", "checksum": ""},
                           {"vault": "person/alex", "path": "projects/pricing.md", "checksum": "sha256:zz"},
                           {"vault": "../..", "path": "../../exograph.toml", "checksum": ""},
                           {"vault": "org", "path": "x.md", "checksum": "\u{e9}"}],
                 "tools": {"": 0, "search": 18446744073709551615u64, "\u{e9}": 1}})
        }),
        entry(&|e| e["served"] = json!({"tools": {"search": -1}})),
        entry(&|e| e["served"] = json!({"tools": {"search": 18446744073709551616.0}})),
        entry(&|e| {
            e.as_object_mut().unwrap().remove("served");
            e["read_set"] = json!({"code": ["code://a/b/c@0123456"]});
        }),
        // Read lines.
        json!({"v": 1, "write": format!("{session}.1"), "time": "2026-12-12T00:00:00Z", "vault": "org",
               "notes": [{"path": "projects/pricing.md", "checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "at": 0}]}).to_string(),
        json!({"v": 1, "write": format!("{session}.1"), "time": "", "vault": "org",
               "notes": [{"path": "x.md", "checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "at": 18446744073709551615u64},
                         {"path": "y.md", "checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "at": 9223372036854775807u64},
                         {"path": "z.md", "checksum": "sha256:0000000000000000000000000000000000000000000000000000000000000000", "at": 9223372036854775808u64}]}).to_string(),
        json!({"v": 1, "write": format!("{session}.1"), "vault": "person/alex", "notes": []}).to_string(),
        json!({"v": 1, "write": "", "vault": "", "notes": [{}]}).to_string(),
        json!({"v": 1, "write": ".", "vault": "org", "notes": [{"at": -1}]}).to_string(),
        json!({"v": 1, "write": format!("{session}.99999999999999999999"), "vault": "org"}).to_string(),
        // Not entries.
        "".to_string(),
        "{}".to_string(),
        "[]".to_string(),
        "null".to_string(),
        "{".to_string(),
        "{\"v\":1".to_string(),
        "{\"v\":1}{\"v\":1}".to_string(),
        "\u{feff}{\"v\":1}".to_string(),
        "\0".to_string(),
        "[".repeat(100_000),
        "{\"a\":".repeat(10_000),
        format!("{{\"v\":1,\"id\":\"{}\"}}", "x".repeat(1_000_000)),
        "1e999".to_string(),
        "\"\\ud800\"".to_string(),
    ];
    // Every special at every boundary of the real entry, every third.
    for special in TEXT_SPECIALS.iter().step_by(4) {
        lines.extend(
            at_every_boundary(real_line.trim(), special.as_bytes())
                .into_iter()
                .step_by(7)
                .map(|l| String::from_utf8(l).unwrap()),
        );
    }
    println!("07vb log: {} hostile log lines", lines.len());
    let mut log = real_line.clone().into_bytes();
    for line in &lines {
        log.extend_from_slice(line.as_bytes());
        log.push(b'\n');
    }
    // Bytes that are not UTF-8, a line with no end, and files under other names.
    log.extend_from_slice(b"\xff\xfe{\"v\":1}\n{\"v\":1,\"note\":\"\xc3\"}\n");
    log.extend_from_slice(real_line.trim().as_bytes());
    std::fs::write(&real_file, &log).unwrap();
    std::fs::write(month.join("zzzzzzzzzzzz.jsonl"), &log).unwrap();
    std::fs::write(month.join("000000000000.jsonl"), "").unwrap();
    std::fs::write(month.join("empty.jsonl"), "\n\n\n").unwrap();
    std::fs::write(month.join("not-a-log.txt"), &log).unwrap();
    std::fs::create_dir_all(writes.join("9999-99/sub.jsonl")).unwrap();
    std::fs::write(writes.join("9999-99/aaaaaaaaaaaa.jsonl"), &log).unwrap();
    std::fs::write(writes.join("stray.jsonl"), &log).unwrap();
    std::fs::create_dir_all(writes.join("\u{e9}")).unwrap();
    std::fs::write(writes.join("\u{e9}/\u{1f600}.jsonl"), &log).unwrap();

    // Author records: the real one under other names and with every special, and
    // files that are no record.
    let authors = vault.join(".exograph/authors");
    let record = std::fs::read_to_string(authors.join(format!("{author}.md"))).unwrap();
    let mut records: Vec<(String, Vec<u8>)> = vec![
        ("00000000.md".to_string(), record.clone().into_bytes()),
        ("ffffffff.md".to_string(), Vec::new()),
        ("0a0a0a0a.md".to_string(), b"---\n---\n".to_vec()),
        (
            "0b0b0b0b.md".to_string(),
            b"---\ntype: author\nid: 0b0b0b0b\nkind: ai\n---\n".to_vec(),
        ),
        (
            "0c0c0c0c.md".to_string(),
            b"---\ntype: author\nid: 0c0c0c0c\nkind: ai\nprincipal: \xff\nagent: \xc3\n---\n"
                .to_vec(),
        ),
        (
            "0d0d0d0d.md".to_string(),
            b"---\ntype: author\nid: 0d0d0d0d\nkind: ai\nchain: [\nowners: {\nsalt: zz\n---\n"
                .to_vec(),
        ),
        (
            "0e0e0e0e.md".to_string(),
            format!(
                "---\ntype: author\nid: 0e0e0e0e\nkind: ai\nchain: {}\n---\n",
                "agent:a > ".repeat(10_000)
            )
            .into_bytes(),
        ),
        ("\u{e9}.md".to_string(), record.clone().into_bytes()),
        ("not-hex.md".to_string(), record.clone().into_bytes()),
        (".md".to_string(), record.clone().into_bytes()),
        (format!("{author}.MD"), record.clone().into_bytes()),
        (author.clone(), record.clone().into_bytes()),
        ("big.md".to_string(), vec![b'x'; 100_000]),
    ];
    let mut n = 0u32;
    for special in specials().iter().step_by(3) {
        for content in at_every_boundary(&record, special).into_iter().step_by(11) {
            n += 1;
            records.push((format!("{n:08x}.md"), content));
        }
    }
    println!("07vb log: {} hostile author records", records.len());
    for (name, content) in &records {
        std::fs::write(authors.join(name), content).unwrap();
    }
    std::fs::create_dir_all(authors.join("dddddddd.md")).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(
        authors.join(format!("{author}.md")),
        authors.join("eeeeeeee.md"),
    )
    .unwrap();
    // Notes whose stamps name those records, real and not.
    let mut stamped = String::from("# Stamped\n\n");
    for id in [
        author.as_str(),
        "00000000",
        "ffffffff",
        "0a0a0a0a",
        "0b0b0b0b",
        "0c0c0c0c",
        "0d0d0d0d",
        "0e0e0e0e",
        "dddddddd",
        "eeeeeeee",
        "00000001",
        "12345678",
    ] {
        stamped.push_str(&format!(
            "- [fact] By {id} #stated (by:{AGENT}@{id} 2026) (unsourced - owner fiat, x) (2026)\n- [fact] By {id} as another #stated (by:nobody@{id} 2026) (unsourced - owner fiat, x) (2026)\n"
        ));
    }
    t.write_note("log/stamped.md", &stamped);

    assert!(
        index(&t, &mut tally, "hostile log and records"),
        "{:?}",
        tally.errors
    );
    let mut ctx = reader(&t);
    for note in [
        "log/real.md",
        "log/stamped.md",
        "projects/pricing.md",
        "odd/empty.md",
        "sources/review.md",
    ] {
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": note, "verbosity": "detailed"}),
        );
        for direction in ["out", "in", "both"] {
            tally.call(
                &mut ctx,
                "links",
                &json!({"note": note, "direction": direction, "depth": 5, "verbosity": "detailed"}),
            );
            for group_by in ["kind", "repo", "tier", "drift", "author"] {
                tally.call(
                    &mut ctx,
                    "links",
                    &json!({"note": note, "direction": direction, "group_by": group_by}),
                );
            }
        }
    }
    for args in [
        json!({"repo": REPO, "direction": "in", "verbosity": "detailed"}),
        json!({"repo": "a/b/c", "direction": "in", "verbosity": "detailed"}),
        json!({"repo": "x", "direction": "in"}),
    ] {
        tally.call(&mut ctx, "links", &args);
    }
    for args in [
        json!({"query": "line", "scope": ["notes"], "verbosity": "detailed"}),
        json!({"query": "By", "scope": ["notes"], "group_by": "author"}),
        json!({"query": "By", "scope": ["notes"], "author": {"agent": AGENT}, "verbosity": "detailed"}),
        json!({"query": "By", "scope": ["notes"], "author": {"id": author}}),
        json!({"query": "By", "scope": ["notes"], "author": {"model": "*"}}),
    ] {
        tally.call(&mut ctx, "search", &args);
    }
    tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    // And a write still lands beside all of it.
    let mut ctx = writer(&t);
    tally.call(
        &mut ctx,
        "note_append",
        &json!({"note": "log/after.md", "title": "After", "observations": [observation("still writes")]}),
    );
    tally.finish("write log and author records");
}

/// The rows `status` and the query tools read from the catalog are a file on disk. One
/// with counts of the wrong shape, lines out of range and ids that name nothing is
/// answered.
#[test]
fn hostile_catalog_rows_are_answered() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    assert!(index(&t, &mut tally, "catalog"));
    let catalog = rusqlite::Connection::open(t.root.catalog_path()).unwrap();
    let changes: &[&str] = &[
        // The per-vault counts of `status`: too few, too many, not numbers, negative,
        // past u64, empty.
        "UPDATE meta SET value = '1 2 3' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = '1 2 3 4 5 6' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = '' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = ' ' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = 'a b c d' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = '-1 -2 -3 -4 -5' WHERE key LIKE 'vault_stats:%'",
        "UPDATE meta SET value = '18446744073709551616 1 1 1' WHERE key LIKE 'vault_stats:%'",
        // Counts that each parse but whose sum over the caller's vaults passes u64 are
        // left out here: `status` (src/mcp/tools/status.rs:336, outside src/vault/)
        // panics on them in a debug build. The test
        // `a_panic_in_a_tool_call_is_an_error_and_the_session_goes_on` takes that row.
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('vault_stats:', '1 2 3 4')",
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('vault_stats:../..', '1 2 3 4')",
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('vault_stats:person/alex', '1 2 3 4')",
        "UPDATE meta SET value = 'x' WHERE key IN ('vault_rejected_authors', 'vault_ignored_writes', 'vault_skipped_files')",
        // Lines and ids that the files do not have.
        "UPDATE obs SET line = 4294967295",
        "UPDATE obs SET line = 0",
        "UPDATE obs SET line_id = ''",
        "UPDATE rel SET line = 4294967295, to_note = 999999, to_line_id = 'zzzzzzzzzzzz'",
        "UPDATE rel SET to_note = (SELECT min(id) FROM note), type = 'supersedes', to_line_id = (SELECT line_id FROM obs LIMIT 1)",
        "UPDATE link SET line = 4294967295, ord = 4294967295, fragment = 'L0-L0', commit_oid = x'00', drift = 'nonsense', basis = ''",
        "UPDATE link SET fragment = 'L4294967295-L1', commit_oid = x''",
        "UPDATE link SET path = '', fragment = NULL, repo = ''",
        "UPDATE note SET lines = 4294967295, checksum = x'00'",
        "UPDATE note SET path = '../../exograph.toml' WHERE id = (SELECT min(id) FROM note)",
        "UPDATE note SET path = '' WHERE id = (SELECT max(id) FROM note)",
        "UPDATE note SET title = '' ",
        "UPDATE author SET kind = 'nonsense', chain = '', owners = '=;=; ; a=b=c', identity_trust = ''",
        "DELETE FROM author",
        "DELETE FROM obs",
        "DELETE FROM note",
    ];
    let mut ctx = reader(&t);
    for change in changes {
        // A change the schema refuses is not a state the catalog can be in.
        if catalog.execute(change, []).is_err() {
            println!("07vb catalog: refused by the schema: {change}");
            continue;
        }
        tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
        for note in ["projects/pricing.md", "Pricing", "odd/istanbul.md", "Dup"] {
            tally.call(
                &mut ctx,
                "read",
                &json!({"note": note, "verbosity": "detailed"}),
            );
            tally.call(
                &mut ctx,
                "links",
                &json!({"note": note, "depth": 3, "verbosity": "detailed"}),
            );
            tally.call(
                &mut ctx,
                "links",
                &json!({"note": note, "group_by": "author"}),
            );
        }
        tally.call(
            &mut ctx,
            "links",
            &json!({"repo": REPO, "direction": "in", "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "price", "scope": ["notes"], "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "o", "mode": "literal", "scope": ["notes"], "as_of": "2026-12-05", "verbosity": "detailed"}),
        );
        tally.call(&mut ctx, "map", &json!({"node": REPO}));
    }
    tally.finish("catalog rows");
}

// ---------------------------------------------------------------------------
// Mirrored repositories that notes anchor into
// ---------------------------------------------------------------------------

/// Source files in every language the server parses, and manifests, each empty, cut
/// short, deeply nested, not UTF-8 and with the wrong types; and notes that anchor
/// into each of them by file, by line span and by symbol, at a pinned commit, at an
/// abbreviation, and at a commit that is not there. The drift of every anchor is
/// computed when the vault is indexed and again when a note is read.
#[test]
fn anchors_into_hostile_repositories_are_indexed_and_served() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    let sources: Vec<(&str, &str)> = vec![
        (
            "rs",
            "pub struct Client;\nimpl Client {\n    pub fn price(&self) -> u32 { 1 }\n}\n",
        ),
        (
            "py",
            "class Client:\n    def price(self):\n        return 1\n",
        ),
        ("js", "class Client {\n  price() { return 1; }\n}\n"),
        (
            "ts",
            "export class Client {\n  price(): number { return 1; }\n}\n",
        ),
        ("tsx", "export function Client() { return <div/>; }\n"),
        (
            "go",
            "package p\n\ntype Client struct{}\n\nfunc (c Client) Price() int { return 1 }\n",
        ),
        ("java", "class Client {\n  int price() { return 1; }\n}\n"),
        (
            "c",
            "struct Client { int base; };\nint price(struct Client *c) { return 1; }\n",
        ),
        ("h", "int price(void);\n"),
        (
            "cpp",
            "class Client { public: int price() { return 1; } };\n",
        ),
        (
            "proto",
            "syntax = \"proto3\";\nservice Client { rpc Price (Q) returns (A); }\n",
        ),
        ("sql", "CREATE TABLE client (id INT);\n"),
        ("md", "# Client\n"),
    ];
    let manifests: Vec<&str> = vec![
        "Cargo.toml",
        "package.json",
        "go.mod",
        "pyproject.toml",
        "requirements.txt",
        "pom.xml",
        "build.gradle",
        "setup.py",
        "openapi.yaml",
        "openapi.json",
    ];
    let mut paths: Vec<String> = Vec::new();
    // The first commit: every file as a parser expects it.
    for (ext, good) in &sources {
        let path = format!("good/client.{ext}");
        repo.write(&path, good);
        paths.push(path);
    }
    for name in &manifests {
        repo.write(&format!("good/{name}"), "{}\n");
        paths.push(format!("good/{name}"));
    }
    let first = repo.commit("Add the client in every language");
    // The second commit: every file hostile, at the same paths and at new ones.
    let deep_open = "{".repeat(20_000);
    let deep_paren = "(".repeat(20_000);
    let variants: Vec<(&str, Vec<u8>)> = vec![
        ("empty", Vec::new()),
        ("nul", b"\0".to_vec()),
        ("bom", b"\xef\xbb\xbf".to_vec()),
        ("notutf8", b"fn \xff\xfe() {}\nclass \xc3 {}\n".to_vec()),
        ("deep", deep_open.clone().into_bytes()),
        ("parens", deep_paren.clone().into_bytes()),
        (
            "longline",
            format!("fn f() {{ {} }}", "x + ".repeat(50_000)).into_bytes(),
        ),
        ("crlf", b"fn a() {}\r\nfn b() {}\r".to_vec()),
        ("odd", "fn \u{130}\u{1e9e}() {}\nclass \u{1f600} {}\ndef e\u{301}(): pass\n".as_bytes().to_vec()),
        ("wrongtypes", b"[package]\nname = 1\nversion = []\n[dependencies]\na = {version = 1}\nb = 2\n".to_vec()),
        ("wrongjson", b"{\"name\": 1, \"dependencies\": [], \"devDependencies\": {\"a\": 1, \"\": null}, \"paths\": 3}".to_vec()),
        ("unclosed", b"{\"dependencies\": {\"a\": \"".to_vec()),
        ("gomod", b"module\nrequire (\n\t\n\ta\n\tb v1 v2 v3\n)\nreplace => \nrequire".to_vec()),
        ("xml", b"<project><dependencies><dependency><groupId></dependency></project".to_vec()),
    ];
    for (ext, good) in &sources {
        // Cut short at every eighth byte, and each hostile content.
        for cut in (0..good.len()).step_by(8) {
            let path = format!("cut/c{cut}.{ext}");
            repo.write(&path, &good.as_bytes()[..cut]);
            paths.push(path);
        }
        for (name, content) in &variants {
            let path = format!("bad/{name}.{ext}");
            repo.write(&path, content);
            paths.push(path);
        }
        repo.write(&format!("good/client.{ext}"), &variants[3].1);
    }
    for name in &manifests {
        for (variant, content) in &variants {
            let path = format!("bad/{variant}/{name}");
            repo.write(&path, content);
            paths.push(path);
        }
        repo.write(&format!("good/{name}"), "");
    }
    let second = repo.commit_as(
        "\u{130}\u{1e9e}\u{212a} e\u{301}\n\n: :\n:\n-- \nCo-Authored-By: <>\nSigned-off-by:\n\u{1f600}: \u{1f600}",
        "\u{130} \u{1f600} <>",
        "@",
    );
    println!("07vb repositories: {} paths", paths.len());

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    // Notes that anchor into every path: the file, a span, spans past the end, symbols
    // that are there, are not, and are hostile; at the first commit, the second, an
    // abbreviation and a commit that is not there.
    let commits = [
        first.to_hex(),
        second.to_hex(),
        first.to_hex()[..7].to_string(),
        COMMIT.to_string(),
    ];
    let mut notes: Vec<String> = Vec::new();
    for (n, chunk) in paths.chunks(40).enumerate() {
        let mut note = String::from("# Anchors\n\n## Observations\n\n");
        for path in chunk {
            for commit in &commits {
                for fragment in [
                    "",
                    "#L1",
                    "#L1-L3",
                    "#L2-L4294967295",
                    "#L4294967295",
                    "#Client",
                    "#Client.price",
                    "#price",
                    "#Client.Price",
                    "#%4C1",
                    "#\u{130}\u{1e9e}",
                    "#a%20b%ZZ%",
                ] {
                    note.push_str(&format!(
                        "- [fact] See code://{REPO}/{path}{fragment}@{commit} #stated (by:alex 2026) (2026)\n"
                    ));
                }
            }
        }
        note.push_str(&format!(
            "- [fact] The whole of code://{REPO}@{} and code://{REPO}@{} and code://{REPO}@{COMMIT} (by:alex 2026)\n",
            commits[0], commits[2]
        ));
        let rel = format!("anchors/n{n}.md");
        t.write_note(&rel, &note);
        notes.push(rel);
    }
    let lease = t.lease();
    let synced = tally.run("sync a hostile repository", || {
        sync_all(&t.root, &lease, &SyncOptions::default())
    });
    drop(lease);
    match synced {
        Some(Ok(report)) => assert!(report.ok(), "{report:#?}"),
        Some(Err(e)) => panic!("the sync failed: {e}"),
        None => {}
    }
    let mut ctx = reader(&t);
    for note in &notes {
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": note, "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "links",
            &json!({"note": note, "verbosity": "detailed", "limit": 200}),
        );
    }
    // The file changes after the index was built: drift is computed at read time.
    for note in notes.iter().take(3) {
        let path = t.vault().vault_dir().join(note);
        let mut content = std::fs::read(&path).unwrap();
        content.extend_from_slice(b"\n- [fact] one more line (by:alex 2026)\n");
        std::fs::write(&path, content).unwrap();
        tally.call(
            &mut ctx,
            "read",
            &json!({"note": note, "verbosity": "detailed"}),
        );
        tally.call(
            &mut ctx,
            "search",
            &json!({"query": "See", "scope": ["notes"], "path": note, "verbosity": "detailed", "limit": 200}),
        );
    }
    for path in paths.iter().step_by(9) {
        tally.call(
            &mut ctx,
            "links",
            &json!({"repo": REPO, "path": path, "direction": "in", "verbosity": "detailed"}),
        );
    }
    for args in [
        json!({"repo": REPO, "direction": "in", "group_by": "drift"}),
        json!({"repo": REPO, "symbol": "Client.price", "direction": "in"}),
        json!({"repo": REPO, "path": "bad", "direction": "in", "group_by": "author"}),
    ] {
        tally.call(&mut ctx, "links", &args);
    }
    tally.call(&mut ctx, "map", &json!({"node": REPO}));
    tally.call(
        &mut ctx,
        "map",
        &json!({"node": format!("{REPO}/bad"), "verbosity": "detailed"}),
    );
    tally.call(&mut ctx, "status", &json!({"verbosity": "detailed"}));
    tally.finish("anchors into hostile repositories");
}

// ---------------------------------------------------------------------------
// The config
// ---------------------------------------------------------------------------

/// What the vault reads from `exograph.toml`: repository ids, which split every
/// anchor, and the names of people and agents, which decide the author of a line.
/// A config the server refuses is refused when the root is opened, without a panic;
/// one it takes is indexed and served.
#[test]
fn hostile_configs_are_refused_or_served() {
    let mut tally = Tally::new();
    let tmp = tempfile::tempdir().unwrap();
    let ids = [
        "a",
        "a/b",
        "a/b/c/d/e/f",
        "\u{e9}/\u{1f600}/\u{130}",
        "e\u{301}/x",
        "a b/c",
        "a#b/c",
        "a%20b/c",
        "a@0123456/b",
        "code://a/b",
        "a//b",
        "/a/b",
        "a/b/",
        ".",
        "..",
        "../..",
        "",
        " ",
        "\u{3000}",
        "-a/b",
        "a/b\u{0}c",
    ];
    let names = [
        "alex",
        "\u{e9}",
        "\u{130}",
        "a b",
        "",
        "-",
        "unknown",
        "claude",
        "0",
        "a@0a1b2c3d",
    ];
    let mut opened = 0usize;
    let mut refused = 0usize;
    let mut reasons: BTreeMap<String, usize> = BTreeMap::new();
    for (i, id) in ids.iter().enumerate() {
        for (j, name) in names.iter().enumerate() {
            let dir = tmp.path().join(format!("r{i}-{j}"));
            std::fs::create_dir_all(dir.join("vaults/org")).unwrap();
            // The name is a second person (names are unique across people and agents,
            // and `alex` is already there), and the organisation.
            let person = if *name == "alex" {
                String::new()
            } else {
                format!("[people.{name:?}]\n\n")
            };
            let config = format!(
                "schema = 2\norganisation = {name:?}\n\n[people.alex]\n\n{person}[agents.test-agent]\nowner = \"person:alex\"\n\n[[repo]]\nurl = \"https://example.test/x.git\"\nid = {id:?}\n"
            );
            std::fs::write(dir.join("exograph.toml"), &config).unwrap();
            let root = match tally.run(&config, || exograph::store::Root::open(&dir)) {
                Some(Ok(root)) => root,
                Some(Err(e)) => {
                    refused += 1;
                    let reason = e.to_string();
                    let reason = reason.split(':').take(2).collect::<Vec<_>>().join(":");
                    *reasons.entry(reason).or_default() += 1;
                    continue;
                }
                None => continue,
            };
            opened += 1;
            let vault = dir.join("vaults/person/alex");
            std::fs::create_dir_all(&vault).unwrap();
            std::fs::write(
                vault.join("n.md"),
                format!(
                    "---\nauthor: {name}\n---\n- [fact] See code://{id}/src/a.rs#L1@{COMMIT} and code://{id}@{COMMIT} and code://{id}x/y@{COMMIT} #stated (by:{name} 2026) (unsourced - owner fiat, x) (2026)\n- [fact] Other (by:{name}@00000000 2026)\n"
                ),
            )
            .unwrap();
            let lease = testkit::wait_for_lease(&root);
            tally.run("index under a hostile config", || sync_vault(&root, &lease));
            drop(lease);
            let mut ctx = testkit::open(root, Some("alex".to_string()), false).unwrap();
            tally.call(
                &mut ctx,
                "read",
                &json!({"note": "n.md", "verbosity": "detailed"}),
            );
            tally.call(
                &mut ctx,
                "links",
                &json!({"note": "n.md", "verbosity": "detailed"}),
            );
            tally.call(&mut ctx, "links", &json!({"repo": id, "direction": "in"}));
            tally.call(
                &mut ctx,
                "search",
                &json!({"query": "See", "scope": ["notes"], "group_by": "author"}),
            );
            tally.call(
                &mut ctx,
                "note_append",
                &json!({"note": "w.md", "title": "W", "observations": [
                    {"category": "fact", "text": format!("See code://{id}/a@{COMMIT}"), "provenance": "stated"}]}),
            );
        }
    }
    println!("07vb configs: {opened} opened, {refused} refused");
    for (reason, count) in &reasons {
        println!("07vb configs: refused {count} times: {}", short(reason));
    }
    assert!(opened > 0, "no config was opened: {reasons:?}");
    tally.finish("configs");
}

// ---------------------------------------------------------------------------
// What a panic does to the server
// ---------------------------------------------------------------------------

/// One line of JSON-RPC to a server, and the answer with the same id.
fn rpc(stdin: &mut impl Write, stdout: &mut impl BufRead, id: u64, message: Value) -> Value {
    writeln!(stdin, "{message}").unwrap();
    stdin.flush().unwrap();
    loop {
        let mut line = String::new();
        assert!(
            stdout.read_line(&mut line).unwrap() > 0,
            "the server closed its output before answering {id}"
        );
        let frame: Value = serde_json::from_str(&line).expect("a JSON-RPC frame");
        if frame["id"] == json!(id) {
            return frame;
        }
    }
}

/// A stdio server answers a table of hostile calls, each with a result or a tool
/// error, and is still the same process afterwards: none of them took it down. What a
/// panic inside a tool does is shown by the two tests after this one.
#[test]
fn a_stdio_server_outlives_a_table_of_hostile_calls() {
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    for (i, content) in whole_files().into_iter().take(120).enumerate() {
        write_bytes(&t, &format!("whole/n{i}.md"), &content);
    }
    let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("serve")
        .arg("--root")
        .arg(t.root.dir())
        .arg("--as")
        .arg(format!("agent:{AGENT}"))
        .arg("--for")
        .arg(format!("person:{PRINCIPAL}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start exograph serve");
    let mut stdin = child.stdin.take().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let stderr = child.stderr.take().unwrap();
    let errors = std::thread::spawn(move || {
        let mut text = String::new();
        let _ = std::io::Read::read_to_string(&mut BufReader::new(stderr), &mut text);
        text
    });
    let mut id = 1;
    let init = rpc(
        &mut stdin,
        &mut stdout,
        id,
        json!({"jsonrpc": "2.0", "id": id, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-07vb", "version": "0"}}}),
    );
    assert!(init["result"].is_object(), "{init}");
    writeln!(
        stdin,
        "{}",
        json!({"jsonrpc": "2.0", "method": "notifications/initialized"})
    )
    .unwrap();

    let mut calls: Vec<(&str, Value)> = Vec::new();
    for i in 0..120 {
        calls.push((
            "read",
            json!({"note": format!("whole/n{i}.md"), "verbosity": "detailed"}),
        ));
    }
    for query in hostile_strings().into_iter().take(150) {
        calls.push((
            "search",
            json!({"query": query, "mode": "regex", "scope": ["notes"]}),
        ));
        calls.push(("read", json!({"note": query})));
    }
    calls.push((
        "note_append",
        json!({"note": "stdio/n.md", "title": "N", "observations": [observation("over stdio")]}),
    ));
    let mut answers = 0usize;
    let mut tool_errors = 0usize;
    let mut panics = Vec::new();
    for (tool, arguments) in &calls {
        id += 1;
        let frame = rpc(
            &mut stdin,
            &mut stdout,
            id,
            json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                   "params": {"name": tool, "arguments": arguments}}),
        );
        let text = frame.to_string();
        if text.contains("panicked") {
            panics.push(format!(
                "{tool} {}: {}",
                short(&arguments.to_string()),
                short(&text)
            ));
        }
        if frame["result"]["isError"] == json!(true) || frame["error"].is_object() {
            tool_errors += 1;
        } else {
            answers += 1;
        }
    }
    // Still the same process, and it still answers.
    assert!(child.try_wait().unwrap().is_none(), "the server has exited");
    id += 1;
    let status = rpc(
        &mut stdin,
        &mut stdout,
        id,
        json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
               "params": {"name": "status", "arguments": {}}}),
    );
    assert!(status["result"].is_object(), "{status}");
    assert_ne!(status["result"]["isError"], json!(true), "{status}");
    drop(stdin);
    let exit = child.wait().unwrap();
    let said = errors.join().unwrap();
    println!(
        "07vb stdio: {} calls, {answers} answers, {tool_errors} errors, {} panics, exit {exit}",
        calls.len(),
        panics.len()
    );
    assert!(panics.is_empty(), "{panics:#?}");
    assert!(!said.contains("panicked"), "{}", short(&said));
    assert!(
        exit.success(),
        "the server ended with {exit}: {}",
        short(&said)
    );
}

/// Sets every per-vault count that `status` sums to `u64::MAX`. Each one parses; their
/// sum over two or more vaults does not fit, and `status` adds them with `+=`
/// (src/mcp/tools/status.rs:336), which panics in a debug build and wraps in a release
/// build (Cargo.toml sets no `overflow-checks`). This needs write access to the catalog,
/// a file the server derives and owns: it is the one panic this run reached, it is
/// outside src/vault/, and it is used here only to see what a panic does.
fn make_status_overflow(catalog: &std::path::Path) -> usize {
    let catalog = rusqlite::Connection::open(catalog).unwrap();
    catalog
        .busy_timeout(std::time::Duration::from_secs(30))
        .unwrap();
    let max = u64::MAX;
    let value = format!("{max} {max} {max} {max} {max}");
    for vault in [
        "org",
        &format!("person/{PRINCIPAL}"),
        &format!("agent/{AGENT}"),
    ] {
        catalog
            .execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?1, ?2)",
                (format!("vault_stats:{vault}"), &value),
            )
            .unwrap();
    }
    catalog
        .query_row(
            "SELECT count(*) FROM meta WHERE key LIKE 'vault_stats:%'",
            [],
            |row| row.get::<_, i64>(0),
        )
        .unwrap() as usize
}

/// What a panic in a tool call does, in process: `call_tool`, which `exograph call`
/// (src/main.rs:473), the stdio server and the HTTP server (both through
/// `run_tool_prepared`, src/mcp/server.rs:104) run, catches it and answers an
/// `internal` error that says `tool <name> panicked`. The same session then reads,
/// searches and writes, so no lock is left held or poisoned, and the indexer runs again.
#[test]
fn a_panic_in_a_tool_call_is_an_error_and_the_session_goes_on() {
    record_panics();
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    let mut tally = Tally::new();
    assert!(index(&t, &mut tally, "panic"));
    let mut ctx = writer(&t);
    assert!(call_tool(&mut ctx, "status", &json!({})).is_ok());
    let keys = make_status_overflow(&t.root.catalog_path());
    assert!(keys >= 2, "{keys} vault_stats keys");
    take_panics();
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        call_tool(&mut ctx, "status", &json!({"verbosity": "detailed"}))
    }));
    let seen = take_panics();
    let outcome = outcome.expect("the panic did not leave call_tool");
    if cfg!(debug_assertions) {
        let error = outcome.expect_err("status answered on an overflowing sum");
        assert_eq!(error.code(), "internal");
        assert!(
            error.to_string().contains("tool status panicked"),
            "{error}"
        );
        assert!(
            seen.iter().any(|p| p.contains("src/mcp/tools/status.rs")),
            "{seen:?}"
        );
        println!("07vb panic, in process: status answered {error}; panic at {seen:?}");
    }
    // The session goes on: a read, a search, a write that takes the vault's write lock
    // and commits, and the indexer.
    let read = call_tool(&mut ctx, "read", &json!({"note": "projects/pricing.md"}));
    assert!(read.is_ok(), "{read:?}");
    let search = call_tool(
        &mut ctx,
        "search",
        &json!({"query": "price", "scope": ["notes"]}),
    );
    assert!(search.is_ok(), "{search:?}");
    let wrote = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "after/panic.md", "title": "After a panic", "observations": [observation("written after a panic")]}),
    );
    assert!(wrote.is_ok(), "{wrote:?}");
    assert!(index(&t, &mut tally, "after a panic"));
    assert!(call_tool(&mut ctx, "status", &json!({})).is_ok());
    assert!(take_panics().is_empty());
}

/// What a panic in a tool call does to a stdio server: the client gets a tool error
/// (`isError`) whose text says `tool status panicked`; the process stays up, answers
/// the next calls, writes, and ends with status 0 when its input closes.
#[test]
fn a_panic_in_a_stdio_tool_call_is_a_tool_error_and_the_server_goes_on() {
    if !cfg!(debug_assertions) {
        // The overflow wraps without overflow checks: there is no panic to look at.
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    let t = argument_root(&tmp.path().join("root"));
    let mut tally = Tally::new();
    assert!(index(&t, &mut tally, "stdio panic"));
    let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("serve")
        .arg("--root")
        .arg(t.root.dir())
        .arg("--as")
        .arg(format!("agent:{AGENT}"))
        .arg("--for")
        .arg(format!("person:{PRINCIPAL}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start exograph serve");
    let mut stdin = child.stdin.take().unwrap();
    let mut stdout = BufReader::new(child.stdout.take().unwrap());
    let stderr = child.stderr.take().unwrap();
    let errors = std::thread::spawn(move || {
        let mut text = String::new();
        let _ = std::io::Read::read_to_string(&mut BufReader::new(stderr), &mut text);
        text
    });
    let mut id = 1;
    let init = rpc(
        &mut stdin,
        &mut stdout,
        id,
        json!({"jsonrpc": "2.0", "id": id, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "audit-07vb", "version": "0"}}}),
    );
    assert!(init["result"].is_object(), "{init}");
    writeln!(
        stdin,
        "{}",
        json!({"jsonrpc": "2.0", "method": "notifications/initialized"})
    )
    .unwrap();
    let mut call = |tool: &str, arguments: Value| {
        id += 1;
        rpc(
            &mut stdin,
            &mut stdout,
            id,
            json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                   "params": {"name": tool, "arguments": arguments}}),
        )
    };
    assert_ne!(call("status", json!({}))["result"]["isError"], json!(true));
    // The server's own indexer may write the counts again between the change and the
    // call; the change is made again until a call sees it.
    let mut panicked = None;
    for _ in 0..20 {
        make_status_overflow(&t.root.catalog_path());
        let frame = call("status", json!({"verbosity": "detailed"}));
        if frame.to_string().contains("tool status panicked") {
            panicked = Some(frame);
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(500));
    }
    let frame = panicked.expect("no status call saw the overflowing counts");
    assert_eq!(frame["result"]["isError"], json!(true), "{frame}");
    println!("07vb panic, stdio: {}", short(&frame.to_string()));
    // Still up, and still answering, reading and writing.
    assert!(child.try_wait().unwrap().is_none(), "the server has exited");
    let read = call("read", json!({"note": "projects/pricing.md"}));
    assert_ne!(read["result"]["isError"], json!(true), "{read}");
    let wrote = call(
        "note_append",
        json!({"note": "stdio/after-panic.md", "title": "After", "observations": [observation("after a panic")]}),
    );
    assert_ne!(wrote["result"]["isError"], json!(true), "{wrote}");
    let again = call("status", json!({}));
    assert!(again["result"].is_object(), "{again}");
    drop(call);
    drop(stdin);
    let exit = child.wait().unwrap();
    let said = errors.join().unwrap();
    println!("07vb panic, stdio: exit {exit}; stderr: {}", short(&said));
    assert!(
        exit.success(),
        "the server ended with {exit}: {}",
        short(&said)
    );
}
