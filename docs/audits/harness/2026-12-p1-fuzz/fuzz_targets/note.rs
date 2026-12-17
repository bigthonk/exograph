//! Fuzz target `note`: the note parser (`vault/parse.rs`: lines, fences, headings,
//! observation tokens, relations, wiki links, `src:` citations, `code://` anchors)
//! through `exograph::vault::parse_note`, and the anchor reader through
//! `exograph::vault::parse_anchor`. Reachable in the product as a file in a vault (the
//! indexer and `read`) and, for anchors, as the `anchor` argument of the `read` tool.
//!
//! The first byte picks the note's path (a derived note, a source note, a note at the
//! vault's top); the rest is the file's bytes, which need not be UTF-8.
#![no_main]

use libfuzzer_sys::fuzz_target;

// The shared oracle, included as text: the repository allows no #[path] attribute
// (tests/audit_p0_10.rs).
mod common {
    include!("common.rs");
}

const PATHS: [&str; 3] = ["projects/a.md", "sources/s.md", "a.md"];

fuzz_target!(|data: &[u8]| {
    let Some((&pick, bytes)) = data.split_first() else {
        return;
    };
    let path = PATHS[usize::from(pick) % PATHS.len()];
    let note = common::check_note(path, bytes);
    if path.starts_with("sources/") {
        assert!(
            note.observations.is_empty() && note.pointers.is_empty() && note.anchors.is_empty(),
            "a source note yielded observations, pointers or anchors"
        );
    }
    // Every `code://` in the text, read as an anchor from that point.
    let text = String::from_utf8_lossy(bytes);
    for (at, _) in text.match_indices("code://") {
        if let Some(anchor) = exograph::vault::parse_anchor(&text[at..], common::REPO_IDS) {
            assert!(
                text[at..].starts_with(anchor.raw.as_str()),
                "anchor raw is not a prefix of its input"
            );
        }
    }
});
