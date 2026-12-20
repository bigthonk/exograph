//! The reference's unit tests of the pure pieces (`src/vault/append.rs`): where lines
//! go in a note, note paths, models, citation places, the head of a new note,
//! temporary names.

use crate::core::{Insertion, insert_block, is_old_with_runs_inserted, new_note_head};
use crate::fsio::{is_temp_name_of, is_temp_tag, temp_name_excludes, temp_stem};
use crate::testkit::date;
use crate::validate::{
    MAX_MODEL_BYTES, MAX_PATH_BYTES, check_note_path, count_matches, is_word, shown, valid_at,
    valid_model,
};

fn lines(texts: &[&str]) -> Vec<String> {
    texts.iter().map(|t| t.to_string()).collect()
}

fn insert(note: &str, heading: &str, new: &[&str]) -> (String, u32) {
    let inserted = insert_block(note.as_bytes(), heading, &lines(new));
    assert!(is_old_with_runs_inserted(
        note.as_bytes(),
        &inserted.bytes,
        &[Insertion {
            offset: inserted.offset,
            len: inserted.len
        }]
    ));
    (String::from_utf8(inserted.bytes).unwrap(), inserted.first)
}

#[test]
fn lines_go_to_the_end_of_their_section() {
    let note = "# T\n\n## Observations\n\n- [a] one\n\n## Relations\n\n- r [[X]]\n";
    let (text, first) = insert(note, "Observations", &["- [a] two", "- [a] three"]);
    assert_eq!(
        text,
        "# T\n\n## Observations\n\n- [a] one\n- [a] two\n- [a] three\n\n## Relations\n\n- r [[X]]\n"
    );
    assert_eq!(first, 6);
    let (text, first) = insert(note, "Relations", &["- s [[Y]]"]);
    assert!(text.ends_with("- r [[X]]\n- s [[Y]]\n"));
    assert_eq!(first, 10);
}

#[test]
fn an_empty_section_gets_a_blank_line_first() {
    let (text, first) = insert(
        "# T\n\n## Observations\n\n## Relations\n",
        "Observations",
        &["- [a] x"],
    );
    assert_eq!(text, "# T\n\n## Observations\n\n- [a] x\n\n## Relations\n");
    assert_eq!(first, 5);
    let (text, _) = insert(
        "## Observations\n## Relations\n",
        "Observations",
        &["- [a] x"],
    );
    assert_eq!(text, "## Observations\n\n- [a] x\n\n## Relations\n");
    let (text, first) = insert("## Observations", "Observations", &["- [a] x"]);
    assert_eq!(text, "## Observations\n\n- [a] x\n");
    assert_eq!(first, 3);
}

#[test]
fn a_missing_section_is_created_at_the_end() {
    let (text, first) = insert("# T\n\ntext\n", "Observations", &["- [a] x"]);
    assert_eq!(text, "# T\n\ntext\n\n## Observations\n\n- [a] x\n");
    assert_eq!(first, 7);
    let (text, first) = insert("# T\n\ntext", "Relations", &["- r [[X]]"]);
    assert_eq!(text, "# T\n\ntext\n\n## Relations\n\n- r [[X]]\n");
    assert_eq!(first, 7);
    let (text, first) = insert("# T\n\n", "Observations", &["- [a] x"]);
    assert_eq!(text, "# T\n\n## Observations\n\n- [a] x\n");
    assert_eq!(first, 5);
    let (text, first) = insert("", "Observations", &["- [a] x"]);
    assert_eq!(text, "## Observations\n\n- [a] x\n");
    assert_eq!(first, 3);
    // Observations are created after an existing Relations section: at the end.
    let (text, _) = insert("## Relations\n\n- r [[X]]\n", "Observations", &["- [a] x"]);
    assert_eq!(
        text,
        "## Relations\n\n- r [[X]]\n\n## Observations\n\n- [a] x\n"
    );
}

#[test]
fn a_section_ends_at_the_next_heading_of_its_level_or_above() {
    let note = "## Observations\n\n- [a] one\n\n### Detail\n\n- [a] deep\n\n# Next\n\ntext\n";
    let (text, first) = insert(note, "Observations", &["- [a] x"]);
    assert_eq!(
        text,
        "## Observations\n\n- [a] one\n\n### Detail\n\n- [a] deep\n- [a] x\n\n# Next\n\ntext\n"
    );
    assert_eq!(first, 8);
    // Content that runs straight into the next heading gets a blank line after it.
    let (text, _) = insert(
        "## Observations\n- [a] one\n## Relations\n",
        "Observations",
        &["- [a] x"],
    );
    assert_eq!(
        text,
        "## Observations\n- [a] one\n- [a] x\n\n## Relations\n"
    );
}

#[test]
fn headings_in_frontmatter_and_fences_are_not_sections() {
    let note = "---\ntitle: T\nnote: |\n  ## Observations\n---\n```\n## Observations\n```\n\n## Observations\n\n- [a] one\n";
    let (text, first) = insert(note, "Observations", &["- [a] x"]);
    assert!(text.ends_with("- [a] one\n- [a] x\n"));
    assert_eq!(first, 13);
    // Only the exact heading counts.
    for other in [
        "## Observations 2\n",
        "### Observations\n",
        "# Observations\n",
        "## observations\n",
        "##Observations\n",
    ] {
        let (text, _) = insert(other, "Observations", &["- [a] x"]);
        assert!(
            text.contains("\n## Observations\n\n- [a] x\n"),
            "{other:?}: {text:?}"
        );
    }
    let (text, _) = insert("## Observations ##  \n", "Observations", &["- [a] x"]);
    assert_eq!(text, "## Observations ##  \n\n- [a] x\n");
}

#[test]
fn windows_line_ends_are_kept() {
    let note = "# T\r\n\r\n## Observations\r\n\r\n- [a] one\r\n";
    let (text, first) = insert(note, "Observations", &["- [a] x"]);
    assert_eq!(
        text,
        "# T\r\n\r\n## Observations\r\n\r\n- [a] one\r\n- [a] x\r\n"
    );
    assert_eq!(first, 6);
}

#[test]
fn bytes_that_are_not_utf8_are_left_alone() {
    let mut note = b"# T \xff\xfe\n\n## Observations\n\n- [a] \xc3\x28 odd\n".to_vec();
    let inserted = insert_block(&note, "Observations", &lines(&["- [a] x"]));
    assert!(is_old_with_runs_inserted(
        &note,
        &inserted.bytes,
        &[Insertion {
            offset: inserted.offset,
            len: inserted.len
        }]
    ));
    note.extend_from_slice(b"- [a] x\n");
    assert_eq!(inserted.bytes, note);
    assert_eq!(inserted.first, 6);
}

#[test]
fn note_paths() {
    for ok in [
        "a.md",
        "projects/pricing.md",
        "deep/er/dir/x.md",
        "notes/日本語.md",
        "notes/a b.md",
        "my sources/x.md",
        "notes/sources/x.md",
        "sources2/x.md",
        "a.b/c.md",
        "notes/x.md.md",
        "notes/.hidden.md",
        "na\u{ef}ve/x.md",
    ] {
        assert!(check_note_path(ok).is_ok(), "{ok}");
    }
    for bad in [
        "",
        "/abs.md",
        "../up.md",
        "notes/../x.md",
        "notes/./x.md",
        "notes//x.md",
        "notes/x.md/",
        "notes/x",
        "notes/.md",
        ".md",
        "x.txt",
        "x.MD",
        "sources/x.md",
        "Sources/x.md",
        "SOURCES/x.md",
        "\u{017F}ources/x.md",
        "\u{0455}ources/x.md",
        "s\u{043E}urces/x.md",
        "s\u{0301}ources/x.md",
        "\u{FF53}ources/x.md",
        ".git/x.md",
        "notes/.hidden/x.md",
        "\u{FE52}git/x.md",
        "\u{2024}x/y.md",
        "-x.md",
        "notes/-x.md",
        "-dir/x.md",
        "notes\\x.md",
        "notes/a\nb.md",
        "notes/a\0b.md",
        "notes/a\u{200B}b.md",
        "notes/a\u{200D}b.md",
        "notes/a\u{00A0}b.md",
        "notes/a\u{202E}b.md",
        "notes/a\u{FE0F}b.md",
    ] {
        let error = check_note_path(bad).unwrap_err();
        assert_eq!(error.code(), "refused", "{bad:?}");
        assert!(
            error.to_string().starts_with(&format!("note {bad:?}: ")),
            "{error}"
        );
    }
    // The reasons, one of each.
    let why = |note: &str| check_note_path(note).unwrap_err().to_string();
    assert!(why("/a.md").ends_with("the path must be relative to the vault"));
    assert!(
        why("a/../b.md")
            .ends_with("the path leaves the vault or is not clean ('..', '.' or an empty segment)")
    );
    assert!(why("-a.md").ends_with("a file or directory name of the path starts with '-'"));
    assert!(why("a.txt").ends_with("a note is a file whose name ends in .md"));
    assert!(why(".x/a.md").ends_with("it is under a directory whose name starts with a dot, or with a character that looks like one"));
    assert!(why("sources/a.md").ends_with("notes under sources/ are immutable, and a directory whose name folds to or looks like sources is refused"));
    // The bound is on bytes, and is exact.
    let longest = format!("{}/x.md", "d".repeat(MAX_PATH_BYTES - 5));
    assert_eq!(longest.len(), MAX_PATH_BYTES);
    assert!(check_note_path(&longest).is_ok());
    assert!(check_note_path(&format!("d{longest}")).is_err());
}

#[test]
fn models() {
    for ok in ["anthropic/claude-fable-5-2", "openai/gpt-5.1", "x/y:z_A"] {
        assert!(valid_model(ok), "{ok}");
    }
    for bad in [
        "",
        "claude",
        "/x",
        "x/",
        "Anthropic/claude",
        "a/b/c",
        "a/b c",
        "a/b\n",
    ] {
        assert!(!valid_model(bad), "{bad}");
    }
    let longest = format!("a/{}", "b".repeat(MAX_MODEL_BYTES - 2));
    assert!(valid_model(&longest));
    assert!(!valid_model(&format!("{longest}b")));
}

#[test]
fn citation_positions() {
    for ok in ["m1", "m120", "p.41", "2026-11-28"] {
        assert!(valid_at(ok), "{ok}");
    }
    for bad in [
        "",
        "m",
        "mx",
        "p.",
        "p41",
        "2026-11",
        "2026",
        "2026-13-01",
        "@m4",
        "m4 ",
        "page 4",
    ] {
        assert!(!valid_at(bad), "{bad}");
    }
}

#[test]
fn a_new_note_starts_as_the_contract_shows() {
    let today = date("2026-11-30");
    assert_eq!(
        new_note_head("Pricing", "project", "claude-code", today),
        "---\ntitle: Pricing\ntype: project\nderived: true\nauthor: claude-code\ncreated: 2026-11-30\n---\n# Pricing\n"
    );
    // A title a YAML reader would misread is quoted in the frontmatter only.
    assert_eq!(
        new_note_head("Q3: plans #1", "note", "a", today),
        "---\ntitle: \"Q3: plans #1\"\ntype: note\nderived: true\nauthor: a\ncreated: 2026-11-30\n---\n# Q3: plans #1\n"
    );
}

#[test]
fn a_temporary_name_is_tagged_by_a_session_or_author_only() {
    assert!(is_temp_tag("author"));
    assert!(is_temp_tag("5e5510000001"));
    for bad in [
        "",
        "Author",
        "5E5510000001",
        "5e551000000",
        "5e55100000011",
        "../x",
        "author2",
    ] {
        assert!(!is_temp_tag(bad), "{bad}");
    }
    assert!(is_temp_name_of(
        ".a.md.5e5510000001-0123456789abcdef.tmp",
        "a.md"
    ));
    assert!(is_temp_name_of(".a.md.author-0123456789abcdef.tmp", "a.md"));
    for other in [
        "a.md.5e5510000001-0123456789abcdef.tmp",
        ".a.md.5e5510000001-0123456789abcde.tmp",
        ".a.md.5e5510000001-0123456789ABCDEF.tmp",
        ".a.md.5e5510000001-0123456789abcdef.tmp2",
        ".b.md.5e5510000001-0123456789abcdef.tmp",
        ".a.md.someone-0123456789abcdef.tmp",
        ".a.md.tmp",
        ".a.md",
    ] {
        assert!(!is_temp_name_of(other, "a.md"), "{other}");
    }
    // A name too long to carry its temporary name gets a hashed stem of fixed length.
    assert_eq!(temp_stem("a.md"), "a.md");
    let long = format!("{}.md", "n".repeat(252));
    assert_eq!(long.len(), 255);
    let stem = temp_stem(&long);
    assert!(
        stem.starts_with("exograph-") && stem.len() == 9 + 16,
        "{stem}"
    );
    let edge = format!("{}.md", "n".repeat(255 - 35 - 3));
    assert_eq!(temp_stem(&edge), edge, "the longest name that still fits");
    assert_ne!(temp_stem(&format!("n{edge}")), format!("n{edge}"));
    assert_eq!(
        temp_name_excludes(),
        [
            format!(
                ":(exclude,glob)**/.*.{}-{}.tmp",
                "[0-9a-f]".repeat(12),
                "[0-9a-f]".repeat(16)
            ),
            format!(":(exclude,glob)**/.*.author-{}.tmp", "[0-9a-f]".repeat(16)),
        ]
    );
}

#[test]
fn small_rules() {
    assert!(is_word("fact", &['_', '-']) && is_word("a1_b-c", &['_', '-']));
    for bad in ["", "1a", "A", "a b", "é", "a-b."] {
        assert!(!is_word(bad, &['_', '-']), "{bad}");
    }
    assert!(!is_word("a-b", &['_']));
    assert_eq!(shown("short"), "short");
    let long = "é".repeat(81);
    assert_eq!(shown(&long), format!("{}...", "é".repeat(80)));
    assert_eq!(shown(&"é".repeat(80)), "é".repeat(80));
    assert_eq!(count_matches("code://a code://b", "code://"), 2);
    assert_eq!(count_matches("aaaa", "aa"), 2);
    assert_eq!(count_matches("", "code://"), 0);
    assert_eq!(count_matches("x", ""), 0);
}

#[test]
fn the_old_note_can_be_a_prefix_without_a_run_at_its_end() {
    // The counterexample to the converse of P2, kept as a test.
    let old = "# T\n## Observations\n\n";
    let inserted = insert_block(old.as_bytes(), "Observations", &lines(&["- [a] x"]));
    assert_eq!(inserted.bytes, b"# T\n## Observations\n\n- [a] x\n\n");
    assert!(inserted.offset < old.len());
    assert!(inserted.bytes.starts_with(old.as_bytes()));
}
