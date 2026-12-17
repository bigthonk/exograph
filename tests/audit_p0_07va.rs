//! Audit P0, check 0.7 (panics reachable from tool arguments, file contents, git
//! output or filesystem state), module group "v" (`src/vault/`), run A. Written
//! against commit 82c8c3f.
//!
//! The 103 non-test lint hits of `src/vault/` (indexing, slicing, string slicing and
//! `expect`) are classified one by one in
//! `docs/audits/2026-12-p0-evidence/07va-hits.tsv`. Every test here sends hostile
//! input at those lines through a surface an attacker or a file reaches: a note placed
//! in a vault and then indexed, or a tool call (`exograph::mcp::call_tool`, the function
//! the stdio server, the HTTP server and `exograph call` all run a tool with).
//!
//! The tests that are not ignored are evidence for a pass: each asserts that the
//! hostile input gets an answer or an error, never a panic. A panic inside a tool is
//! caught by the server and comes back as the error code `internal` with the word
//! "panicked", so that is what `answered` refuses; a panic in an index pass is not
//! caught on this path and fails the test outright.
//!
//! An ignored test, if there is one, is a finding: it asserts the correct behaviour
//! and fails on this commit. Its `#[ignore]` text names the finding. This file has
//! none: no input was found that makes `src/vault/` panic.
//!
//! Two scripts beside the table measure what these tests cannot say about themselves,
//! on a throwaway copy of the sources in which every hit is marked
//! (`docs/audits/2026-12-p0-evidence/07va-reach.sh`): that the tests run every one of
//! the 103 hits, that a panic at any one of them fails these tests, and what such a
//! panic does to a running server (`07va-panic-effect.py`).
//!
//! Run the evidence:  cargo test --locked --test audit_p0_07va
//! Run the findings:  cargo test --locked --test audit_p0_07va -- --ignored

use exograph::Error;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, PRINCIPAL, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, SyncReport, sync_all};
use exograph::util::note_checksum;
use exograph::vault::Fragment;
use serde_json::{Value, json};

// ---------------------------------------------------------------------------
// The harness
// ---------------------------------------------------------------------------

/// A root with one person (`alex`), one agent that may write for that person, no code
/// repository, and the vault `person/alex`.
fn root() -> (tempfile::TempDir, TestRoot) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::new(tmp.path().join("root"), &[]);
    (tmp, t)
}

/// One index pass over the root, as the server's indexer runs it. A panic in the pass
/// is not caught here, so it fails the test.
fn index(t: &TestRoot) -> SyncReport {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:#?}");
    report
}

/// A session of the person: reads the notes of `person/alex`.
fn reader(t: &TestRoot) -> Ctx {
    let ctx = testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap();
    assert!(ctx.caller.is_some());
    ctx
}

/// A session of the agent acting for the person: reads and writes `person/alex`.
fn writer(t: &TestRoot) -> Ctx {
    let ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
    assert!(ctx.caller.is_some());
    ctx
}

/// Runs a tool and refuses the one outcome this audit looks for: a panic, which the
/// server reports as `internal ... panicked`. Any other error is an answer.
fn answered(ctx: &mut Ctx, tool: &str, args: &Value) -> Result<Value, Error> {
    let outcome = call_tool(ctx, tool, args);
    if let Err(e) = &outcome {
        assert!(
            e.code() != "internal" && !e.to_string().contains("panicked"),
            "{tool} {args}: {} {e}",
            e.code()
        );
    }
    outcome
}

/// [`answered`], for a call that must succeed.
fn served(ctx: &mut Ctx, tool: &str, args: &Value) -> Value {
    match answered(ctx, tool, args) {
        Ok(answer) => answer,
        Err(e) => panic!("{tool} {args} failed: {} {e}", e.code()),
    }
}

/// The path of a note file of the test vault.
fn note_path(t: &TestRoot, rel: &str) -> std::path::PathBuf {
    t.vault().vault_dir().join(rel)
}

/// Writes raw bytes as a note, so that a note can hold bytes that are not UTF-8.
fn write_bytes(t: &TestRoot, rel: &str, bytes: &[u8]) {
    let path = note_path(t, rel);
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, bytes).unwrap();
}

/// Reads every given note through `read` in the ways that reach the span and line
/// code: whole, detailed, the first line, a span past the end, one line at a time.
fn read_every_way(ctx: &mut Ctx, notes: &[String]) {
    for note in notes {
        for args in [
            json!({"note": note}),
            json!({"note": note, "verbosity": "detailed"}),
            json!({"note": note, "lines": [1, 1]}),
            json!({"note": note, "lines": [2, 4_000_000_000_u32], "max_lines": 1}),
            json!({"note": note, "lines": [3, 3], "verbosity": "detailed"}),
            json!({"note": note, "max_lines": 1, "verbosity": "detailed"}),
        ] {
            // A span past the end of a short note is `invalid_argument`: an answer.
            let _ = answered(ctx, "read", &args);
        }
        let _ = answered(ctx, "links", &json!({"note": note}));
        let _ = answered(
            ctx,
            "links",
            &json!({"note": note, "verbosity": "detailed", "depth": 2}),
        );
    }
}

/// Searches the notes in every mode, with the filters that reach the line code.
fn search_every_way(ctx: &mut Ctx, queries: &[&str]) {
    for query in queries {
        for mode in ["words", "literal", "regex"] {
            for extra in [
                json!({}),
                json!({"verbosity": "detailed"}),
                json!({"kind": ["fact", "é"], "verbosity": "detailed"}),
                json!({"as_of": "2024-06-01", "verbosity": "detailed"}),
                json!({"since": "2024-01-01", "until": "2024-12-31"}),
                json!({"group_by": "kind"}),
                json!({"group_by": "author"}),
                json!({"group_by": "path"}),
                json!({"limit": 1}),
            ] {
                let mut args = json!({"query": query, "mode": mode, "scope": ["notes"]});
                for (key, value) in extra.as_object().unwrap() {
                    args[key] = value.clone();
                }
                // A text that is not a regular expression is `invalid_argument`.
                let _ = answered(ctx, "search", &args);
            }
        }
    }
}

/// Text fragments that end, start or hold what the readers cut text at: characters of
/// two, three and four bytes, the token starts, and the quotes of frontmatter.
const FRAGMENTS: &[&str] = &[
    "é",
    "文",
    "😀",
    "\u{a0}",
    "\u{3000}",
    "\u{feff}",
    "\u{301}",
    "İ",
    " ",
    "\t",
    "#",
    "##",
    "#stated",
    "- [",
    "- [fact] ",
    "]",
    "[[",
    "]]",
    "[[T]]",
    "[[T#^0123456789ab]]",
    "|",
    "src:",
    "src:[[S]]",
    " @m1",
    " @2024-02-30",
    " p.4",
    "code://",
    "code://a/b/c",
    "@abcdef1",
    "@abcdef12345",
    "%",
    "%4",
    "%E2%82",
    "%4C10",
    "#L1-L2",
    "/",
    "(by:alex 2024-01-01)",
    "(by:alex@abcdef12 2024-01)",
    "(unsourced - owner fiat, é)",
    "@effective:2024",
    "@effective[2024-01, 2025)",
    "(2024-01-01)",
    "```",
    "~~~",
    "\"",
    "'",
    "\\",
    ":",
    ": ",
    "[",
    ",",
    "---",
    "- ",
    "-",
    ">",
    "\r",
    "\0",
];

/// Every fragment alone, every ordered pair of fragments, and each pair once more
/// behind an observation head: the lines of the sweeps below.
fn fragment_lines() -> Vec<String> {
    let mut lines: Vec<String> = FRAGMENTS.iter().map(|f| (*f).to_string()).collect();
    for a in FRAGMENTS {
        for b in FRAGMENTS {
            lines.push(format!("{a}{b}"));
            lines.push(format!("- [fact] x{a}{b} #stated (by:alex 2024-01-01)"));
        }
    }
    lines
}

// ---------------------------------------------------------------------------
// What a failed call does to a session
// ---------------------------------------------------------------------------

/// `call_tool` is the function every surface runs a tool with. After a call that
/// fails, for any reason an argument or a file can give, the session answers the next
/// call. What happens after a panic cannot be shown from here, because no input was
/// found that panics: `07va-panic-effect.py` shows it with a panic injected into a
/// copy of the sources, and the crate's own unit tests
/// `mcp::tests::a_panic_inside_a_tool_is_an_internal_error` and
/// `mcp::server::tests::tool_calls_run_against_the_shared_session` show the guard.
#[test]
fn a_session_answers_after_failed_calls() {
    let (_tmp, t) = root();
    t.write_note("a.md", "# A\n\n- [fact] one #stated (by:alex 2024-01-01)\n");
    index(&t);
    let mut ctx = reader(&t);
    for (tool, args) in [
        ("frobnicate", json!({})),
        ("read", json!({"note": "missing.md"})),
        ("read", json!({"note": "a.md", "lines": [9, 9]})),
        ("search", json!({"query": "(", "mode": "regex"})),
        ("read", json!("not an object")),
    ] {
        let err = answered(&mut ctx, tool, &args).unwrap_err();
        assert_ne!(err.code(), "internal", "{tool} {args}: {err}");
    }
    let answer = served(&mut ctx, "read", &json!({"note": "a.md"}));
    assert!(answer.to_string().contains("one"), "{answer}");
    served(&mut ctx, "status", &json!({}));
}

// ---------------------------------------------------------------------------
// anchor.rs: decode, write_fragment, commit_marker, parse
// ---------------------------------------------------------------------------

const ANCHORS: &[&str] = &[
    "code://",
    "code://@abcdef1",
    "code://a@abcdef1",
    "code://é@abcdef1",
    "code://a/b/c@abcdef1",
    "code://a/b/c@abcdef",
    "code://a/b/c@ABCDEF1",
    "code://a/b/c/%@abcdef1",
    "code://a/b/c/%4@abcdef1",
    "code://a/b/c/%4C@abcdef1",
    "code://a/b/c/%ZZ@abcdef1",
    "code://a/b/c/%é1@abcdef1",
    "code://a/b/c/%E2%82@abcdef1",
    "code://a/b/c/%FF@abcdef1",
    "code://%@abcdef1",
    "code://%2@abcdef1",
    "code://%2F%2F@abcdef1",
    "code://a/b/c/x%20y#%4C10@abcdef1",
    "code://a/b/c/d#L10@abcdef1",
    "code://a/b/c/d#L0@abcdef1",
    "code://a/b/c/d#L5-L2@abcdef1",
    "code://a/b/c/d#L99999999999999999999@abcdef1",
    "code://a/b/c/d#L1-L@abcdef1",
    "code://a/b/c/d#L@abcdef1",
    "code://a/b/c/d#@abcdef1",
    "code://a/b/c/d#é@abcdef1",
    "code://a/b/c/d#%E2%82@abcdef1",
    "code://a/b/c#frag@abcdef1",
    "code://a//b@abcdef1",
    "code://a/b/c/@abcdef1",
    "code:///a@abcdef1",
    "code://a@b@c@abcdef1é",
    "code://a/b/c/d@abcdef1@",
    "code://a/b/c/d@abcdef1@é",
    "code://é/ü/ß/文件.rs#L1@abcdef1",
    "code://😀@abcdef1😀",
    "code://a/b/c/d@0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "code://a/b/c/d@0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0",
    "code://a/b/c/d@abcdef1\u{a0}tail",
    "code://a/b/c/d\u{3000}@abcdef1",
    "code://@@@@@@@@abcdef1",
    "code://#@abcdef1",
    "code://##@abcdef1",
];

/// The `anchor` argument of `read` is read by `anchor::parse`; so is every `code://`
/// in a note line. Hits: anchor.rs 54, 56, 61, 195, 222, 227, 228, 250, 259, 260, 283.
#[test]
fn hostile_anchors_are_read_without_a_panic_as_arguments_and_in_notes() {
    let (_tmp, t) = root();
    let mut note = String::from("# Anchors\n\n");
    for anchor in ANCHORS {
        note.push_str(&format!(
            "- [fact] é{anchor} {anchor}) x{anchor} [[T]]{anchor} #stated (by:alex 2024-01-01)\n"
        ));
        note.push_str(&format!("{anchor}\n"));
    }
    t.write_note("anchors.md", &note);
    let report = index(&t);
    assert_eq!(report.vault.notes, 1);

    let mut ctx = reader(&t);
    for anchor in ANCHORS {
        // No repository is configured, so a well-formed anchor is `not_found` and a
        // malformed one `invalid_argument`. Either is an answer.
        let err = answered(&mut ctx, "read", &json!({"anchor": anchor})).unwrap_err();
        assert_ne!(err.code(), "internal", "{anchor}: {err}");
        for extra in FRAGMENTS {
            let _ = answered(
                &mut ctx,
                "read",
                &json!({"anchor": format!("{anchor}{extra}")}),
            );
        }
    }
    read_every_way(&mut ctx, &["anchors.md".to_string()]);
    search_every_way(&mut ctx, &["code", "abcdef1"]);
}

/// With repositories configured, the repository id of an anchor is the longest
/// configured id the location starts with, and the path is what follows it
/// (anchor.rs 250). The ids here hold characters of several bytes and are prefixes of
/// one another. The repositories are never fetched: their URLs name no directory.
#[test]
fn anchors_into_configured_repositories_are_split_without_a_panic() {
    let tmp = tempfile::tempdir().unwrap();
    let ids = [
        "example.test/acme/päy",
        "example.test/acme/päy/文",
        "example.test/acme/päyé",
        "example.test/acme/p",
    ];
    let mut config = testkit::CONFIG_HEAD.to_string();
    for (i, id) in ids.iter().enumerate() {
        let url = format!(
            "file://{}",
            tmp.path().join(format!("absent-{i}.git")).display()
        );
        config.push_str(&format!(
            "\n[[repo]]\nurl = {url:?}\nid = {id:?}\nrefs = [\"HEAD\"]\n"
        ));
    }
    let t = TestRoot::with_config(tmp.path().join("root"), &config).in_vault("person/alex");
    let tails = [
        "",
        "/",
        "/x",
        "/x/é.rs",
        "/文",
        "/文/x#L1",
        "é",
        "é/x",
        "%C3%A9/x",
        "/%",
        "//x",
        "/x#é",
        "\u{301}/x",
        "😀",
    ];
    let mut anchors = Vec::new();
    for id in ids {
        for tail in tails {
            anchors.push(format!("code://{id}{tail}@abcdef1"));
            anchors.push(format!(
                "code://{}{tail}@abcdef1",
                id.replace('ä', "%C3%A4")
            ));
            let mut shorter = id.to_string();
            shorter.pop();
            anchors.push(format!("code://{shorter}{tail}@abcdef1"));
        }
    }
    let mut note = String::from("# Anchors\n\n");
    for anchor in &anchors {
        note.push_str(&format!(
            "- [fact] at {anchor} #stated (by:alex 2024-01-01)\n"
        ));
    }
    t.write_note("anchors.md", &note);
    // The repositories fail to clone, which is reported; the vault is indexed all the same.
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    drop(lease);
    assert_eq!(report.catalog_error, None, "{report:#?}");
    assert_eq!(report.vault.notes, 1);

    let mut ctx = reader(&t);
    for anchor in &anchors {
        let _ = answered(&mut ctx, "read", &json!({"anchor": anchor}));
    }
    read_every_way(&mut ctx, &["anchors.md".to_string()]);
    let answer = served(
        &mut ctx,
        "links",
        &json!({"note": "anchors.md", "kind": ["anchor"], "limit": 200}),
    );
    assert!(
        answer.to_string().contains("example.test/acme/päy/文"),
        "{answer}"
    );
}

/// A symbol whose name reads as a line span is written with its first letter encoded
/// (anchor.rs 111 cuts that letter off). A symbol name comes from a source file in a
/// mirror; this calls the public writer with the names that take that branch and
/// reads each anchor back.
#[test]
fn a_symbol_named_like_a_line_span_is_written_and_read_back() {
    for name in [
        "L10", "L1-L2", "L0", "L", "Lé", "L1é", "L1-L", "é", "L١", "%4C10", " L1",
    ] {
        let fragment = Fragment::Symbol(name.to_string());
        let text =
            exograph::mcp::anchor::format_parts("a/b/c", "d é.rs", Some(&fragment), "abcdef1");
        let back = exograph::vault::parse_anchor(&text, &[]).unwrap();
        assert_eq!(back.fragment, Some(fragment), "{name}: {text}");
    }
}

// ---------------------------------------------------------------------------
// frontmatter.rs
// ---------------------------------------------------------------------------

const FRONTMATTERS: &[&str] = &[
    "---\n---\n",
    "---\n",
    "---",
    "---\n...\n",
    "\u{feff}---\ntitle: é\n...\nbody\n",
    "---\ntitle: é\n",
    "---\n\"ключ\": значение\n'é': ü\n\"unterminated: x\n\": y\n': z\n\"\": empty\n'a' b: c\n\"a\"é: c\n---\n# T\n",
    "---\n\"\n'\n\"é\n'文\n---\n",
    "---\n\"k\"\u{a0}: v\n'k'\u{3000}:v\n\"é\"😀: v\n---\n",
    "---\ntags: [é, \"ü\", 'ß', 文, \"unterminated\n---\n",
    "---\ntags: [\n---\n",
    "---\ntags: [é\n---\n",
    "---\ntags: [\"é\n---\n",
    "---\ntags: ['é\n---\n",
    "---\ntags: [\"a\" é, 文]\n---\n",
    "---\ntags: [\"é\"ü😀, 'ß'文,é]\n---\n",
    "---\ntags: ['a''b'é, \"\\u00e9\\x\", \"\\\n---\n",
    "---\ntags: [\"\\u00e9\\xZZ\\U0001F600\\uD800é\", '''', \"\\\"]\n---\n",
    "---\ntags: [é,,,]]]],\"\",'',\n  ü, [x]]\n\t文\n---\n",
    "---\ntags: [é]😀 trailing\n---\n",
    "---\ntags: [\u{a0}é\u{a0},\u{3000}]\n---\n",
    "---\ntitle: \"é\\\n---\n",
    "---\ntitle: \"é\n  ü\\\n  ß\n\n  文\n---\n",
    "---\ntitle: 'é''\n  ü\n---\n",
    "---\ntitle: |\n  é\n \u{3000}ü\n\u{a0}\u{a0}ß\n---\n",
    "---\ntitle: >-\n\u{3000}é\n\n  ü\n---\n",
    "---\ntitle: |é\n  x\n---\n",
    "---\ntitle: # only a comment\ntype: \t#x\nauthor: é #c\n---\n",
    "---\né: ü\n:\n: x\na:\n  - é\n  - \"ü\n- at margin\n-\n key:é\né\n---\n",
    "---\ntitle: {é: ü}\ntype: &a é\nauthor: *a\nx: !tag é\n---\n",
    "---\ntitle:\n  nested: é\ntype:\n  é\n\n  ü\n---\n",
    "---\ntitle: é:ü: ß:\n---\n",
    "---\n#é\n-é\n é\n\té\n---\n",
    "---\r\ntitle: é\r\ntags: [é, ü]\r\n---\r\n# T\r\n",
    "---\ntitle: \u{0}\ntags: [\u{0}, \"\u{0}\"]\n---\n",
];

/// Frontmatter is read from every note that is indexed, read or appended to. Hits:
/// frontmatter.rs 65, 69, 79, 89, 108, 109, 111, 115, 122, 141, 178, 385 to 421.
#[test]
fn hostile_frontmatter_is_indexed_and_read_without_a_panic() {
    let (_tmp, t) = root();
    let mut notes = Vec::new();
    for (i, text) in FRONTMATTERS.iter().enumerate() {
        let rel = format!("fm/{i:03}.md");
        t.write_note(&rel, text);
        notes.push(rel);
    }
    // Every fragment line as a key line of one frontmatter block, and each as the
    // first key line of its own.
    let lines = fragment_lines();
    t.write_note(
        "fm/sweep.md",
        &format!("---\n{}\n---\n# Sweep\n", lines.join("\n")),
    );
    notes.push("fm/sweep.md".to_string());
    for (i, a) in FRAGMENTS.iter().enumerate() {
        for (shape, head) in [
            "{a}: [{b}",
            "\"{a}\": \"{b}",
            "'{a}': '{b}",
            "tags: [\"{a}\"{b}, '{a}'{b}, {b}{a}",
        ]
        .iter()
        .enumerate()
        {
            let mut text = String::from("---\n");
            for b in FRAGMENTS {
                text.push_str(&head.replace("{a}", a).replace("{b}", b));
                text.push('\n');
            }
            text.push_str("---\n");
            let rel = format!("fm/sweep-{i:02}-{shape}.md");
            t.write_note(&rel, &text);
            notes.push(rel);
        }
    }
    let report = index(&t);
    assert_eq!(report.vault.notes as usize, notes.len());

    let mut ctx = reader(&t);
    read_every_way(&mut ctx, &notes);
    search_every_way(&mut ctx, &["é", "tags"]);
}

// ---------------------------------------------------------------------------
// parse.rs: fences, headings, observation heads, tokens, masking
// ---------------------------------------------------------------------------

const NOTES: &[&str] = &[
    "",
    "\n",
    "\r",
    "\r\n",
    "\n\n\n",
    "é",
    "\u{feff}",
    "~~~é\ntext\n~~~\n",
    "```é`x\n- [fact] in no fence #stated\n",
    "````\n- [fact] fenced #stated\n```\n````é\n````\n",
    "   ```\n\u{3000}```\n```😀\n",
    "`\n``\n~~\n```",
    "#\n######\n#######\n#é\n# é #\n   # é ##\n    # x\n\u{3000}# x\n#\u{a0}x\n## é ü ##\u{a0}#\n#\t\n# #\n# ##é\n",
    "- [é] text #stated (by:alex 2024-01-01)\n- [\n- []\n- [ ] x\n- [x] done\n- [é]\n- [fact]é\n",
    "\u{a0}\u{3000}- [fact] é #stated\n- [fact] \n- [fact]  \u{a0}\n- [a]b] c\n- [😀] 😀\n",
    "- [fact] é#stated #é #stated-é #statedé #hunch\n- [fact] #\n- [fact] x #\n- [fact] 文#\n#stated\n",
    "- [fact] [[é]] [[é|ü]] [[#^abcdef123456]] [[x#^abcdef123456]] [[ |x]] [[a]][[b]] [[[c]]] [[]] [[d\n",
    "- [fact] src:[[é]] @m1 src:[[S]] @2024-13-99 src:[[S]] p.4 ésrc:[[S]] _src:[[S]] src:[[S]]@m1 #stated\n",
    "src:[[x]] @m12\nsrc:[[x]]\n src:[[é]] p.1é\n[[x]]src:\nsrc:\n- [fact] src:[[x]] @2024é\n",
    "- relates_to [[é]]\n- é [[x]]\n- a [[x]] [[y#^abcdef123456]]\n\u{3000}- rel [[x]]\n- a_b [[x|é]] src:[[S]]\n",
    "- [fact] x (by:é 2024) (by:alex@zzzzzzzz 2024-01) (by:alex@abcdef12 2024-99-99) (by:alex 2024-01-01)é\n",
    "- [rule] x (unsourced - owner fiat, é) (unsourced - owner fiat, ) (unsourced - owner fiat, \u{a0}) #stated\n",
    "- [fact] x @effective:2024é @effective[2024, ) @effective[2024,\t2025-13) @effective:9999-99-99 (2024-02-30)\n",
    "- [supersedes] new [[T#^abcdef123456]] #stated (by:alex 2024-01-01)\n- [endorsed] [[missing#^000000000000]] #stated\n",
    "- [fact] code://a/b/c/[[w]]@abcdef1 [[code://a/b/c@abcdef1]] src:code://a/b/c@abcdef1[[x]] #stated\n",
    "- [fact] [[a]]code://a/b/c@abcdef1[[b]]src:[[c]] @m1code://a/b/c@abcdef1 #stated (2024-01-01)\n",
    "- [fact] écode://a/b/c@abcdef1 文code://a/b/c@abcdef1 _code://a/b/c@abcdef1 code://code://a/b/c@abcdef1@abcdef1\n",
    "# T\r\n\r\n- [fact] é #stated (by:alex 2024-01-01)\r\n- [fact] [[T]] code://a/b/c@abcdef1\r",
    "# T\n- [fact] no line end #stated (by:alex 2024-01-01)",
    "- [fact] a\0b [[\0]] code://a/b/c/\0@abcdef1 #stated\n\0\n",
];

/// Every line of a derived note goes through `classify`, `heading_of` and
/// `parse_line`. Hits: parse.rs 20 to 43 (the patterns compile), 106, 150, 214 to 241,
/// 276 to 338, 368, 372; index.rs 567; query.rs 825, 1328.
#[test]
fn hostile_note_lines_are_indexed_read_and_searched_without_a_panic() {
    let (_tmp, t) = root();
    let mut notes = Vec::new();
    for (i, text) in NOTES.iter().enumerate() {
        let rel = format!("n/{i:03}.md");
        t.write_note(&rel, text);
        notes.push(rel);
    }
    // The same texts as raw sources, which are read line by line and never parsed as
    // observations.
    for (i, text) in NOTES.iter().enumerate().take(12) {
        let rel = format!("sources/{i:03}.md");
        t.write_note(&rel, text);
        notes.push(rel);
    }
    // Bytes that are not UTF-8, around every token.
    write_bytes(
        &t,
        "n/bytes.md",
        b"---\ntitle: \xff\xfe\ntags: [\xff, \"\xfe\n---\n# T \xff\n\n- [fact\xff] \xff\xfe code://a/b/c@abcdef1\xff [[x\xff]] src:[[S\xfe]] @m1 #stated\xff (by:alex 2024-01-01)\n- [fact] \xc3 \xe2\x82 \xf0\x9f\x98 #stated\n```\xff\n",
    );
    notes.push("n/bytes.md".to_string());
    // Every fragment, alone and in pairs, as a line of a derived note and of a source.
    let lines = fragment_lines();
    t.write_note("n/sweep.md", &format!("# Sweep\n\n{}\n", lines.join("\n")));
    notes.push("n/sweep.md".to_string());
    t.write_note("sources/sweep.md", &lines.join("\r\n"));
    notes.push("sources/sweep.md".to_string());

    let report = index(&t);
    assert_eq!(report.vault.notes as usize, notes.len());

    let mut ctx = reader(&t);
    read_every_way(&mut ctx, &notes);
    search_every_way(
        &mut ctx,
        &[
            "é",
            "x",
            "fact",
            "é-ü",
            "a.b.c",
            "code://a/b/c@abcdef1",
            "\"é ü\" 文",
            "😀",
            "İ",
            "-",
            "\0",
            "[[",
        ],
    );
}

// ---------------------------------------------------------------------------
// index.rs and query.rs: resolving names, pointers, the write log
// ---------------------------------------------------------------------------

/// Notes that share a title, a file name or a path stem; pointers at lines that exist,
/// that do not, and that several notes could hold. Hits: index.rs 170, 174, 258, 618
/// to 697, 812, 833; query.rs 218, 602, 605, 1130, 1176.
#[test]
fn shared_titles_and_dangling_pointers_are_resolved_without_a_panic() {
    let (_tmp, t) = root();
    let line = "- [fact] the price is 40 #stated (by:alex 2024-01-01)";
    let id = exograph::util::line_id(line);
    t.write_note("a/pricing.md", &format!("# Pricing\n\n{line}\n"));
    t.write_note("b/pricing.md", &format!("# Pricing\n\n{line}\n{line}\n"));
    t.write_note("c/Pricing.md", "---\ntitle: pricing\n---\n# Other\n");
    // Two directories: a file system that folds case holds these two names as one.
    t.write_note("d/İ.md", "# İ\n");
    t.write_note("e/i̇.md", "# i̇\n");
    t.write_note("sources/pricing.md", "# Pricing\n\nraw words\n");
    t.write_note("sources/Pricing#x.md", "# Pricing#x\n");
    t.write_note(
        "reviews.md",
        &format!(
            "# Reviews\n\n\
             - [supersedes] the price is 45 [[Pricing#^{id}]] #stated (by:alex 2024-02-01)\n\
             - [supersedes] the price is 50 [[a/pricing#^{id}]] [[b/pricing.md#^{id}]] #stated (by:alex 2024-03-01) @effective:2024-03\n\
             - [endorsed] yes [[Pricing#^{id}]] [[Pricing#^000000000000]] [[Nowhere#^{id}]] #stated (by:alex 2024-02-02)\n\
             - [contradiction] no [[/Pricing#x#^{id}]] [[./a/pricing.md#heading]] [[#^{id}]] #stated (by:alex 2024-02-03)\n\
             - [fact] cited src:[[Pricing]] @m1 src:[[pricing#x]] p.4 src:[[Nowhere]] #stated (by:alex 2024-02-04)\n\
             - relates_to [[Pricing]]\n\
             - relates_to [[Reviews]]\n"
        ),
    );
    let report = index(&t);
    assert_eq!(report.vault.notes, 8);

    let mut ctx = reader(&t);
    // A title that several notes have is `ambiguous`; a path is one note.
    for name in [
        "Pricing",
        "pricing",
        "PRICING",
        "a/pricing.md",
        "a/pricing",
        "Pricing#x",
        "İ",
        "i̇",
        "I",
        "Reviews",
        "reviews",
        "Other",
        "nowhere",
        "/",
        "#",
        ".md",
    ] {
        for tool in ["read", "links"] {
            let _ = answered(&mut ctx, tool, &json!({"note": name}));
            let _ = answered(
                &mut ctx,
                tool,
                &json!({"note": name, "vault": "person/alex", "verbosity": "detailed"}),
            );
        }
        let _ = answered(&mut ctx, "links", &json!({"note": name, "line_id": id}));
    }
    let err = answered(&mut ctx, "read", &json!({"note": "Pricing"})).unwrap_err();
    assert_eq!(err.code(), "ambiguous", "{err}");
    let answer = served(
        &mut ctx,
        "search",
        &json!({"query": "price", "scope": ["notes"], "verbosity": "detailed"}),
    );
    assert!(answer.to_string().contains("the price is 45"), "{answer}");
    search_every_way(&mut ctx, &["price", "pric", "the price is", "price-is 4"]);
    served(&mut ctx, "status", &json!({"verbosity": "detailed"}));
}

/// The write log is a file in the vault. Entries that name a note that is gone, a
/// note under `sources/`, lines no note holds, the same write twice, and lines that
/// are not entries at all are all read by the next index pass. Hits: index.rs 618,
/// 619, 625, 640.
#[test]
fn a_damaged_or_lying_write_log_is_indexed_without_a_panic() {
    let (_tmp, t) = root();
    t.write_note("sources/s.md", "# S\n\nraw words\n");
    index(&t);
    let mut ctx = writer(&t);
    let first = served(
        &mut ctx,
        "note_append",
        &json!({"note": "w.md", "title": "W", "observations": [
            {"category": "fact", "text": "written once é", "provenance": "stated",
             "sources": [{"title": "S", "at": "m1"}]}]}),
    );
    let checksum = first["checksum"].as_str().unwrap().to_string();
    served(
        &mut ctx,
        "note_append",
        &json!({"note": "w.md", "expected_checksum": checksum, "observations": [
            {"category": "fact", "text": "written twice", "provenance": "stated",
             "sources": [{"title": "S"}]}]}),
    );
    let report = index(&t);
    assert_eq!(report.vault.lines, 2, "{report:#?}");

    // The log as the server wrote it, and every way of spoiling it that keeps a line
    // a JSON object.
    let writes = t.vault().writes_dir();
    let month = std::fs::read_dir(&writes)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let file = std::fs::read_dir(&month)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let log = std::fs::read_to_string(&file).unwrap();
    let real: Vec<&str> = log.lines().collect();
    assert_eq!(real.len(), 2, "{log}");
    let mut spoiled: Vec<Vec<u8>> = Vec::new();
    for line in &real {
        spoiled.push(line.as_bytes().to_vec());
        spoiled.push(line.replace("w.md", "gone.md").into_bytes());
        spoiled.push(line.replace("w.md", "sources/s.md").into_bytes());
        spoiled.push(line.replace("w.md", "../../org/x.md").into_bytes());
        spoiled.push(line.replace("w.md", "").into_bytes());
        spoiled.push(line.replace("written", "never written").into_bytes());
        spoiled.push(line.replace("sha256:", "sha256:zz").into_bytes());
        spoiled.push(line.as_bytes()[..line.len() / 2].to_vec());
        spoiled.push(line.replace('"', "'").into_bytes());
        let mut bytes = line.as_bytes().to_vec();
        bytes.insert(bytes.len() / 2, 0xff);
        spoiled.push(bytes);
        if let Ok(Value::Object(entry)) = serde_json::from_str::<Value>(line) {
            for key in entry.keys() {
                let mut without = entry.clone();
                without.remove(key);
                spoiled.push(Value::Object(without).to_string().into_bytes());
                for wrong in [
                    json!(null),
                    json!(-1),
                    json!([]),
                    json!({}),
                    json!("é"),
                    json!([[]]),
                ] {
                    let mut other = entry.clone();
                    other.insert(key.clone(), wrong);
                    spoiled.push(Value::Object(other).to_string().into_bytes());
                }
            }
        }
    }
    spoiled.extend([
        b"{}".to_vec(),
        b"[]".to_vec(),
        b"null".to_vec(),
        b"\xff\xfe".to_vec(),
    ]);
    let mut bytes = Vec::new();
    for line in &spoiled {
        bytes.extend_from_slice(line);
        bytes.push(b'\n');
    }
    std::fs::write(&file, &bytes).unwrap();
    std::fs::write(month.join("000000000000.jsonl"), &bytes).unwrap();
    std::fs::write(month.join("not-a-session.jsonl"), &bytes).unwrap();
    index(&t);

    // The note changes under the log: edited, emptied, replaced by a source, removed.
    let mut reader = reader(&t);
    for content in ["# W\n\n- [fact] written once é\n", "", "\u{feff}"] {
        t.write_note("w.md", content);
        index(&t);
        read_every_way(&mut reader, &["w.md".to_string()]);
        search_every_way(&mut reader, &["written"]);
    }
    std::fs::remove_file(note_path(&t, "w.md")).unwrap();
    index(&t);
    let _ = answered(&mut reader, "read", &json!({"note": "w.md"}));
    served(&mut reader, "status", &json!({"verbosity": "detailed"}));
}

// ---------------------------------------------------------------------------
// append.rs: the note path, the lines, the place in the note
// ---------------------------------------------------------------------------

fn one_fact(text: &str) -> Value {
    json!([{"category": "fact", "text": text, "provenance": "stated", "unsourced": "the owner said so"}])
}

/// The `note` argument is split at `/` and walked one segment at a time. Hits:
/// append.rs 211, 292, 319, 344, 350.
#[test]
fn hostile_note_paths_are_answered_without_a_panic() {
    let (_tmp, t) = root();
    t.write_note("dir/kept.md", "# Kept\n");
    t.write_note("file.md", "# File\n");
    let vault = t.vault().vault_dir();
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(vault.join("dir"), vault.join("link")).unwrap();
        std::os::unix::fs::symlink(vault.join("file.md"), vault.join("linked.md")).unwrap();
        std::os::unix::fs::symlink(vault.join("nowhere"), vault.join("dangling")).unwrap();
    }
    std::fs::create_dir_all(vault.join("dir.md")).unwrap();
    index(&t);
    let mut ctx = writer(&t);
    let long = format!("{}.md", "é/".repeat(400));
    let deep = format!("{}x.md", "d/".repeat(300));
    for note in [
        "",
        ".md",
        "/",
        "/.md",
        "/a.md",
        "//.md",
        "a//b.md",
        "a/./b.md",
        "a/../b.md",
        "../b.md",
        "..md",
        "./.md",
        "a/.md",
        ".a/b.md",
        "a/.b/c.md",
        "\u{feff}.md",
        "é/ü/文.md",
        "😀.md",
        "a\\b.md",
        "a\0b.md",
        "a\nb.md",
        "sources/x.md",
        "Sources/x.md",
        "ſources/x.md",
        "DIR/new.md",
        "Dir/Kept.md",
        "dir/KEPT.md",
        "dir/kept.md/x.md",
        "file.md/x.md",
        "file.md/",
        "dir.md",
        "dir.md/x.md",
        "link/x.md",
        "link/kept.md",
        "linked.md",
        "dangling/x.md",
        "dir/",
        "dir",
        "-.md",
        "--help.md",
        long.as_str(),
        deep.as_str(),
    ] {
        for extra in [json!({"title": "T é"}), json!({})] {
            let mut args = json!({"note": note, "observations": one_fact("x")});
            for (key, value) in extra.as_object().unwrap() {
                args[key] = value.clone();
            }
            let _ = answered(&mut ctx, "note_append", &args);
        }
    }
    // Nothing was written through a link or over the kept note.
    assert_eq!(
        std::fs::read_to_string(vault.join("dir/kept.md")).unwrap(),
        "# Kept\n"
    );
    assert_eq!(
        std::fs::read_to_string(vault.join("file.md")).unwrap(),
        "# File\n"
    );
}

/// Observation texts, source titles and relation targets are rendered and read back
/// by the note reader before anything is written. Hits: append.rs 445, 453, 695 to
/// 697; parse.rs as above.
#[test]
fn hostile_lines_are_validated_without_a_panic() {
    let (_tmp, t) = root();
    t.write_note("sources/s.md", "# S\n\nraw\n");
    t.write_note("sources/é.md", "---\ntitle: \"é [[x]]\"\n---\n");
    t.write_note("derived.md", "# Derived\n");
    index(&t);
    let mut ctx = writer(&t);
    let lines = fragment_lines();
    let mut n = 0;
    for chunk in lines.chunks(50) {
        // As observation texts, all at once and one by one; as source titles; as
        // relation targets and types.
        let observations: Vec<Value> = chunk
            .iter()
            .map(|text| json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": text}))
            .collect();
        n += 1;
        let _ = answered(
            &mut ctx,
            "note_append",
            &json!({"note": format!("out/all-{n}.md"), "title": format!("All {n}"), "observations": observations}),
        );
        let relations: Vec<Value> = chunk
            .iter()
            .map(|text| json!({"type": "relates_to", "target": text}))
            .collect();
        let _ = answered(
            &mut ctx,
            "note_append",
            &json!({"note": format!("out/rel-{n}.md"), "title": format!("Rel {n}"), "relations": relations}),
        );
    }
    for (i, text) in lines.iter().enumerate().take(FRAGMENTS.len() * 9) {
        for args in [
            json!({"note": format!("out/o-{i}.md"), "title": text, "type": text, "observations": one_fact(text)}),
            json!({"note": format!("out/s-{i}.md"), "title": format!("S {i}"), "observations": [
                {"category": "fact", "text": "cited", "provenance": "inferred",
                 "sources": [{"title": text}, {"title": "S", "at": "m1"}, {"title": "derived"}]}]}),
            json!({"note": format!("out/r-{i}.md"), "title": format!("R {i}"), "relations": [
                {"type": text, "target": "S"}, {"type": "a_b", "target": text}]}),
            json!({"note": format!("out/d-{i}.md"), "title": format!("D {i}"), "model": text, "observations": [
                {"category": "decision", "text": "dated", "provenance": "hunch", "unsourced": "é",
                 "date": "2024-02-30", "effective_from": "2024-13", "effective_to": "0000"}]}),
        ] {
            let _ = answered(&mut ctx, "note_append", &args);
        }
    }
    // What was written reads back, and the next pass indexes it.
    index(&t);
    let mut reader = reader(&t);
    search_every_way(&mut reader, &["x", "cited"]);
}

const EXISTING: &[&[u8]] = &[
    b"",
    b"\n",
    b"\r",
    b"\r\n",
    b"\n\n\n",
    b"## Observations",
    b"## Observations\r\n",
    b"## Observations\n\n\n\t\n   \n",
    b"## Observations ##\n   \n\t\n## Relations",
    b"## Relations\n## Observations\n## Relations\n## Observations\n",
    b"```\n## Observations\n```\n",
    b"```\n## Observations\n",
    b"---\n## Observations\n",
    b"---\n## Observations\n---\n",
    b"---\ntitle: T\n---\n## Observations\n\n- [fact] a #stated\n## Relations\n- r [[x]]\n# Next\ntext",
    b"\xff\xfe\n## Observations\n\xff",
    b"## Observations\xff\n## Relations\xc3",
    b"\r\n\r\n## Relations\r\n\r\n- x [[y]]\r\n\r\n\r\n",
    b"#\xc2\xa0## Observations\n",
    b"\xef\xbb\xbf## Observations\n",
    b"   ## Observations   \n### deeper\ntext\n# shallower\n",
    b"## Observations\n\0\n## Relations\0",
    b"# \xc3\xa9\n\n## Observations\n\n- [fact] \xc3\xa9 #stated\n\n## \xe6\x96\x87\n",
];

/// `insert_block` places the new lines in a note of any shape, byte for byte around
/// the original. Hits: append.rs 728, 742, 749, 750, 764, 766, 807, 809; parse.rs
/// 106, 150.
#[test]
fn lines_are_inserted_into_notes_of_any_shape_without_a_panic() {
    let (_tmp, t) = root();
    for (i, bytes) in EXISTING.iter().enumerate() {
        write_bytes(&t, &format!("e/{i:02}.md"), bytes);
    }
    index(&t);
    let mut ctx = writer(&t);
    let mut written = 0;
    for (i, original) in EXISTING.iter().enumerate() {
        let rel = format!("e/{i:02}.md");
        let mut before = original.to_vec();
        for round in 0..3 {
            let args = json!({
                "note": rel,
                "expected_checksum": note_checksum(&before),
                "observations": one_fact(&format!("round {round} é")),
                "relations": [{"type": "relates_to", "target": "Target é"}],
            });
            let after = match answered(&mut ctx, "note_append", &args) {
                Ok(answer) => {
                    let after = std::fs::read(note_path(&t, &rel)).unwrap();
                    assert_eq!(answer["checksum"], note_checksum(&after), "{rel}");
                    after
                }
                Err(e) => {
                    // A section that ends inside a code block that is never closed
                    // takes no line: the call says so and writes nothing.
                    assert_eq!(e.code(), "invalid_line", "{rel}: {e}");
                    assert_eq!(std::fs::read(note_path(&t, &rel)).unwrap(), before);
                    continue;
                }
            };
            written += 1;
            // The lines are put in; the note's own bytes are all still there, in
            // order.
            assert!(after.len() > before.len(), "{rel}");
            let mut at = 0;
            for byte in &after {
                if at < before.len() && *byte == before[at] {
                    at += 1;
                }
            }
            assert_eq!(at, before.len(), "{rel}: a byte of the note was changed");
            before = after;
        }
    }
    assert!(
        written >= EXISTING.len() * 2,
        "only {written} writes landed"
    );
    index(&t);
    let notes: Vec<String> = (0..EXISTING.len())
        .map(|i| format!("e/{i:02}.md"))
        .collect();
    let mut reader = reader(&t);
    read_every_way(&mut reader, &notes);
}
