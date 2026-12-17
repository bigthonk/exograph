// The oracle shared by the `frontmatter` and `note` targets: what must hold of any
// parse, beyond "it returns". A broken assertion aborts the run like a panic, and
// libFuzzer keeps the input under artifacts/.

use exograph::vault::{ParsedNote, parse_anchor, parse_note};

/// The repository ids the targets configure, so that anchors split by a known id too.
pub const REPO_IDS: &[&str] = &["example.test/acme/payments", "example.test/acme"];

/// Parses `bytes` as the note at `path` twice and checks what any parse must satisfy.
pub fn check_note(path: &str, bytes: &[u8]) -> ParsedNote {
    let note = parse_note(path, bytes, REPO_IDS);
    // Pure: the same bytes give the same note.
    assert_eq!(
        note,
        parse_note(path, bytes, REPO_IDS),
        "parse_note is not deterministic"
    );

    let lines = u32::try_from(exograph::text::count_lines(bytes)).unwrap_or(u32::MAX);
    assert_eq!(
        note.lines, lines,
        "ParsedNote.lines differs from count_lines"
    );
    assert!(
        !note.title.is_empty(),
        "empty title for a note whose file stem is not empty"
    );

    // Line numbers are 1-based, inside the file, and in file order.
    let mut previous = 0;
    for o in &note.observations {
        assert!(
            o.line >= 1 && o.line <= lines,
            "observation line {} of {lines}",
            o.line
        );
        assert!(o.line > previous, "observations out of file order");
        previous = o.line;
        assert!(!o.category.is_empty(), "observation with an empty category");
    }
    let mut previous = (0, 0);
    for p in &note.pointers {
        assert!(
            p.line >= 1 && p.line <= lines,
            "pointer line {} of {lines}",
            p.line
        );
        assert!((p.line, p.ord) >= previous, "pointers out of file order");
        previous = (p.line, p.ord);
    }
    let text = String::from_utf8_lossy(bytes);
    for (line, _, anchor) in &note.anchors {
        assert!(
            *line >= 1 && *line <= lines,
            "anchor line {line} of {lines}"
        );
        // Contract 4.3: 7 to 64 lowercase hex digits.
        let c = anchor.commit.as_bytes();
        assert!(
            (7..=64).contains(&c.len())
                && c.iter()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b)),
            "anchor commit {:?}",
            anchor.commit
        );
        assert!(
            text.contains(anchor.raw.as_str()),
            "anchor raw text is not in the note"
        );
        // Reading an anchor back from its own raw text gives the same anchor.
        assert_eq!(
            parse_anchor(&anchor.raw, REPO_IDS).as_ref(),
            Some(anchor),
            "an anchor read back from its raw text differs"
        );
    }
    note
}
