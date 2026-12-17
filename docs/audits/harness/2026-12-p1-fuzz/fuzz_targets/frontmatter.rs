//! Fuzz target `frontmatter`: the frontmatter reader (`vault/frontmatter.rs`), which
//! is crate-private, through the nearest public entry, `exograph::vault::parse_note`.
//!
//! The input becomes the body of a `---` block: unless it already starts with `---`,
//! it is wrapped as `---\n<input>\n---\n# Body\n`, so nearly every run reaches the
//! YAML-subset reader instead of falling through as plain text. Reachable in the
//! product as a file in a vault: the indexer parses every note with the same code
//! (`vault/index.rs` calls `parse::parse_text`, which `parse_note` calls too).
#![no_main]

use libfuzzer_sys::fuzz_target;

// The shared oracle, included as text: the repository allows no #[path] attribute
// (tests/audit_p0_10.rs).
mod common {
    include!("common.rs");
}

fuzz_target!(|data: &[u8]| {
    let bytes = if data.starts_with(b"---") {
        data.to_vec()
    } else {
        let mut v = b"---\n".to_vec();
        v.extend_from_slice(data);
        v.extend_from_slice(b"\n---\n# Body\n");
        v
    };
    let note = common::check_note("notes/a.md", &bytes);
    // The scalars the note keeps from its frontmatter are single lines, trimmed.
    for value in [Some(&note.title), note.type_.as_ref(), note.author.as_ref()]
        .into_iter()
        .flatten()
    {
        assert!(
            !value.contains('\n'),
            "a frontmatter scalar holds a line break: {value:?}"
        );
        assert_eq!(
            value.trim(),
            value,
            "a frontmatter scalar is not trimmed: {value:?}"
        );
    }
});
