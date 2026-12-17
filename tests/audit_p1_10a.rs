//! Audit P1, check 1.10 run A (tag 10a): panics, hangs and stack overflow on arbitrary
//! input in the frontmatter reader, the note parser and the vault path check, on commit
//! b0ae803.
//!
//! The fuzzing itself is in the harness package docs/audits/harness/2026-12-p1-fuzz/
//! (cargo-fuzz, nightly). This file holds what a plain `cargo test` can keep:
//!
//! - ordinary tests: hostile inputs of the kinds the fuzzer explores (multi-byte
//!   characters at every slicing point, unterminated quotes, bytes that are not UTF-8,
//!   paths that leave the vault), which the code handles correctly today;
//! - tests marked `#[ignore = "audit P1 finding ..."]`: each asserts the correct
//!   behaviour and FAILS on b0ae803, which is the finding's reproducer;
//! - the committed fuzz corpus of the `frontmatter` and `note` targets, replayed.
//!
//! Run the ordinary tests with
//!   cargo test --locked --test audit_p1_10a
//! and the finding with
//!   cargo test --locked --test audit_p1_10a -- --ignored

use std::time::{Duration, Instant};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot};
use exograph::vault::{ParsedNote, parse_anchor, parse_note};
use serde_json::json;

const REPO_IDS: &[&str] = &["example.test/acme/payments"];
const COMMIT: &str = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";
const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

fn parse(text: &str) -> ParsedNote {
    parse_note("projects/a.md", text.as_bytes(), REPO_IDS)
}

/// A root whose vault is `person/alex`, holding `notes` (path, content).
fn root_with(dir: &std::path::Path, notes: &[(&str, &str)]) -> TestRoot {
    let t = TestRoot::with_config(dir.join("root"), CONFIG).in_vault("person/alex");
    for (path, content) in notes {
        t.write_note(path, content);
    }
    t
}

fn session(t: &TestRoot, lease: bool) -> Ctx {
    if lease {
        drop(testkit::wait_for_lease(&t.root));
    }
    testkit::open(t.root.clone(), Some("claude-code".to_string()), lease).unwrap()
}

// ---------------------------------------------------------------------------
// Frontmatter: hostile blocks that parse without a panic, to the right values
// ---------------------------------------------------------------------------

/// Multi-byte characters next to every byte offset the frontmatter reader slices at:
/// a quoted key, the colon search, a block scalar indented with a no-break space, a
/// flow list, a comment cut.
#[test]
fn frontmatter_with_multibyte_characters_at_slicing_points_parses() {
    let cases = [
        "---\n\"é\": v\ntitle: x\n---\n",
        "---\n'ü' : w\n---\n",
        "---\n\"unterminated é\n---\n",
        "---\nsummary: |\n\u{a0}\u{a0}é\n  b\n---\n",
        "---\nsummary: >\n\u{3000}x\n é\n---\n",
        "---\ntags: [é, \"ü\", 'ö', ]\n---\n",
        "---\ntags: [\"unterminated ü, x\n---\n",
        "---\ntags: [é\n  , ü]\n---\n",
        "---\ntitle: é #comment ü\n---\n",
        "---\ntitle: \"\\u00\"\nauthor: \"\\uD800\"\ntype: \"\\U0010FFFF\\x4\"\n---\n",
        "---\ntitle: \"ends with a backslash \\\n---\n",
        "---\né:\n- ü\n-\n- \"x\n---\n",
        "\u{feff}---\r\ntitle: é\r\n...\r\n",
        "---\n:\n: x\n\"\": y\n---\n",
    ];
    for text in cases {
        let note = parse(text);
        assert!(!note.title.is_empty(), "{text:?}");
    }
}

/// The values a well-formed hostile block yields: quoted, wrapped and escaped scalars
/// come out as the YAML reading of them, as one trimmed line.
#[test]
fn frontmatter_values_survive_hostile_quoting() {
    let note = parse(
        "---\ntitle: \"a \\\"quoted\\\" \\u00e9\n  wrapped\"\ntype: 'it''s'\nauthor: |\n  two\n  lines\n---\n# Heading\n",
    );
    assert_eq!(note.title, "a \"quoted\" é wrapped");
    assert_eq!(note.type_.as_deref(), Some("it's"));
    assert_eq!(note.author.as_deref(), Some("two lines"));
}

/// A frontmatter block that never closes is not frontmatter: the note is read as
/// text, and its title comes from the first heading.
#[test]
fn an_unclosed_frontmatter_block_is_text() {
    let note = parse("---\ntitle: never closed\n# Real title\n- [fact] x #stated\n");
    assert_eq!(note.title, "Real title");
    assert_eq!(note.observations.len(), 1);
}

// ---------------------------------------------------------------------------
// Note lines: hostile lines that parse without a panic
// ---------------------------------------------------------------------------

/// Lines that put multi-byte characters, line ends or the end of the text at each
/// point where the line parser slices: the category bracket, the anchor scheme, a
/// percent escape, a `src:` prefix, a `#^` line id, the `@effective` bracket.
#[test]
fn note_lines_with_hostile_tokens_parse() {
    let lines = [
        "- [é] x",
        "- [x]é",
        "- [é]",
        "- [] x",
        "-  [fact]  x",
        "\u{a0}- [fact] x #stated",
        "#é",
        "####### seven",
        "code://",
        "écode://example.test/acme/payments/a.rs@3c9d0e1",
        "code://example.test/acme/payments/a%",
        "code://example.test/acme/payments/a%C3@3c9d0e1",
        "code://example.test/acme/payments/a%FF%FE@3c9d0e1",
        "code://example.test/acme/payments/a.rs#L99999999999-L1@3c9d0e1",
        "code://example.test/acme/payments/a.rs#@3c9d0e1",
        "code://@3c9d0e1",
        "src:[[a]]",
        "- [fact] x src:[[é]] @m99999999999999999999 #stated",
        "- [fact] x [[a#^]] [[#^0123456789ab]] [[|]] [[ ]] #stated",
        "- [fact] @effective[2026-01-01, x #stated",
        "- [fact] @effective:2026-02-30 x (by:a@zzzzzzzz 2026-13-01) (2026-00-00) #stated",
        "- [fact] (unsourced - owner fiat, ) #hunch",
        "- depends_on [[]]",
        "- é [[a]]",
        "``` é",
        "~~~é",
    ];
    for line in lines {
        let text = format!("# T\n\n{line}\n");
        let _ = parse(&text);
        let _ = parse_anchor(line, REPO_IDS);
        for (at, _) in line.match_indices("code://") {
            let _ = parse_anchor(&line[at..], REPO_IDS);
        }
    }
}

/// Bytes that are not UTF-8 are read lossily, with line numbers counted on the bytes.
#[test]
fn a_note_that_is_not_utf8_parses_with_the_right_line_numbers() {
    let mut bytes = b"# T\n\xff\xfe\n- [fact] \xc3 x #stated\n\xe2\x82".to_vec();
    bytes.extend_from_slice(b"\n- [rule] y #inferred (unsourced - owner fiat, chat)\n");
    let note = parse_note("projects/a.md", &bytes, REPO_IDS);
    assert_eq!(note.lines, 5);
    let lines: Vec<u32> = note.observations.iter().map(|o| o.line).collect();
    assert_eq!(lines, vec![3, 5]);
}

/// An anchor read back from its own raw text is the same anchor, for anchors with
/// percent escapes, symbols and line spans.
#[test]
fn anchors_read_back_from_their_raw_text() {
    let text = format!(
        "- [fact] code://example.test/acme/payments/a%20b.rs#L1-L2@{COMMIT} and \
         code://example.test/acme/payments/src/x.rs#Svc.check@{c7} and \
         code://example.test/other/repo@{COMMIT}{COMMIT} #stated\n",
        c7 = &COMMIT[..7]
    );
    let note = parse(&text);
    assert!(!note.anchors.is_empty());
    for (_, _, anchor) in &note.anchors {
        assert_eq!(parse_anchor(&anchor.raw, REPO_IDS).as_ref(), Some(anchor));
    }
}

/// Fenced code hides everything inside it, whatever fence opens it, and a fence that
/// never closes runs to the end of the note.
#[test]
fn an_unclosed_fence_hides_the_rest_of_the_note() {
    let note = parse("# T\n````é\n- [fact] hidden #stated\n```\n- [fact] still hidden #stated\n");
    assert!(note.observations.is_empty());
}

// ---------------------------------------------------------------------------
// The vault path check, through the note_append tool
// ---------------------------------------------------------------------------

/// Paths that leave the vault or are not clean are refused by `note_append`, and no
/// file or directory appears anywhere in the vault. Each path ends in `.md`, so the
/// schema's own pattern lets it through to the check.
#[test]
fn note_append_refuses_paths_that_are_not_clean() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_with(tmp.path(), &[("projects/p.md", "# P\n")]);
    let mut ctx = session(&t, false);
    let vault = t.vault().vault_dir();
    let before = std::fs::read_dir(&vault).unwrap().count();
    for note in [
        "../x.md",
        "a/../../x.md",
        "/etc/x.md",
        "./a.md",
        "a//b.md",
        "a/./b.md",
        "a\\..\\b.md",
        "a\u{0}b.md",
        "a\u{202e}b.md",
        "a\u{200b}/b.md",
        "-rf.md",
        "a/-b/c.md",
        ".git/x.md",
        ".exograph/authors/x.md",
        "sources/x.md",
        "SOURCES/x.md",
        ".md",
        "a/.md",
    ] {
        let answer = call_tool(
            &mut ctx,
            "note_append",
            &json!({"note": note, "title": "T",
                    "observations": [{"category": "decision", "text": "x", "provenance": "stated",
                                      "unsourced": "chat"}]}),
        );
        let error = answer.expect_err(note);
        assert_eq!(error.code(), "refused", "{note:?}: {error:?}");
    }
    assert_eq!(std::fs::read_dir(&vault).unwrap().count(), before);
    assert!(!tmp.path().join("x.md").exists());
    assert!(!tmp.path().join("root/vaults/x.md").exists());
}

// ---------------------------------------------------------------------------
// The committed fuzz corpus, replayed
// ---------------------------------------------------------------------------

/// Every input of the committed corpus of the `frontmatter` and `note` targets parses
/// without a panic, as the fuzz targets feed it (about 1,000 inputs, well under a second).
/// The corpus is committed as one archive, `corpus.tar.xz`; the test unpacks it with the
/// system `tar` into a temporary directory.
#[test]
fn the_committed_fuzz_corpus_parses_without_a_panic() {
    let archive = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("docs/audits/harness/2026-12-p1-fuzz/corpus.tar.xz");
    let tmp = tempfile::tempdir().unwrap();
    let status = std::process::Command::new("tar")
        .arg("-xJf")
        .arg(&archive)
        .arg("-C")
        .arg(tmp.path())
        .status()
        .expect("tar runs");
    assert!(status.success(), "tar -xJf {archive:?} failed: {status}");
    let base = tmp.path().join("corpus");
    let mut count = 0;
    for target in ["frontmatter", "note"] {
        for entry in std::fs::read_dir(base.join(target)).unwrap() {
            let data = std::fs::read(entry.unwrap().path()).unwrap();
            if target == "frontmatter" {
                let mut bytes = data.clone();
                if !data.starts_with(b"---") {
                    bytes = [b"---\n".as_slice(), &data, b"\n---\n# Body\n"].concat();
                }
                let _ = parse_note("notes/a.md", &bytes, REPO_IDS);
            } else if let Some((&pick, rest)) = data.split_first() {
                let path = ["projects/a.md", "sources/s.md", "a.md"][usize::from(pick) % 3];
                let _ = parse_note(path, rest, REPO_IDS);
            }
            count += 1;
        }
    }
    assert!(count > 100, "the corpus has {count} inputs");
}

// ---------------------------------------------------------------------------
// P1-10a-1: links on one line cost the square of their number
// ---------------------------------------------------------------------------

/// `n` wiki links, all on one line or one per line: the same bytes either way.
fn links(n: usize, one_line: bool) -> String {
    let sep = if one_line { " " } else { "\n" };
    format!("# Links\n\n{}\n", format!("[[a]]{sep}").repeat(n))
}

/// Wall time of a `note_append` through the tool call, in a session holding the indexer
/// lease, as `exograph serve` does: the write is followed by a vault pass, which parses
/// every note of every vault.
fn timed_write(note: &str) -> Duration {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_with(tmp.path(), &[("big.md", note)]);
    let mut ctx = session(&t, true);
    let started = Instant::now();
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "projects/p.md", "title": "P",
                "observations": [{"category": "decision", "text": "x", "provenance": "stated",
                                  "unsourced": "chat"}]}),
    )
    .unwrap();
    started.elapsed()
}

/// P1-10a-1. The line parser checks each wiki link (and each anchor) of a line against
/// every span found before it on that line (`src/vault/parse.rs:304` for links, `:273` for anchors), so
/// one line with n links costs n squared. A vault file is read whole up to 8 MiB
/// (`MAX_NOTE_BYTES`), and every vault pass parses every note again, including the
/// pass that follows each `note_append` in a session holding the lease.
///
/// Here 60,000 links (360 KB, under 5% of the cap) on one line make a single write
/// slower than the same bytes with one link per line by far more than the factor of 5
/// this test allows.
#[test]
#[ignore = "audit P1 evidence, slow: fixed by vault: a note line of many wiki-links or anchors costs about its length to read"]
fn links_on_one_line_cost_no_more_than_links_on_many_lines() {
    let n = 60_000;
    let spread = timed_write(&links(n, false));
    let one_line = timed_write(&links(n, true));
    eprintln!("note_append with {n} links: one per line {spread:?}, all on one line {one_line:?}");
    assert!(
        one_line <= spread * 5 + Duration::from_secs(2),
        "one line: {one_line:?}; one per line: {spread:?}"
    );
}
