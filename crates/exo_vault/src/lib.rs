//! exo_vault: the note format of an Exograph vault, as pure functions of text.
//!
//! A port of the Rust reference (`src/vault/{parse,frontmatter,anchor}.rs` and the pieces
//! of `src/util.rs` they need), in Rattle's Rust dialect. See `rattle/CONVENTIONS.md` and
//! this crate's `NOTES.md`.
//!
//! | Module | Holds | Reference |
//! |---|---|---|
//! | `model` | the parsed forms: `ParsedNote`, `Observation`, `Pointer`, `Anchor`, ... | `vault/mod.rs`, `mcp/types.rs` |
//! | `date` | `NoteDate`: `YYYY`, `YYYY-MM`, `YYYY-MM-DD` | `util.rs` |
//! | `ids` | git object ids | `util.rs` |
//! | `text` | line counting and splitting, small scanning helpers | `text/mod.rs`, `parse.rs` |
//! | `word` | the `\w` class of the reference's regex engine | the `regex` crate |
//! | `scan` | the tokens of a line, matched by hand | the patterns of `parse.rs` |
//! | `frontmatter` | the YAML subset of a note's frontmatter | `vault/frontmatter.rs` |
//! | `anchor` | `code://` anchors: the reader and the writer | `vault/anchor.rs` |
//! | `parse` | lines, notes, and the canonical form of written lines | `vault/parse.rs` |
//! | `path` | which paths inside a vault are a note's | `Env::note_file` of `vault/query.rs` |
//!
//! Nothing here reads a file, a clock or a database. SHA-256, hex and line ids come
//! from `exo_hash`.

pub mod anchor;
pub mod date;
pub mod frontmatter;
pub mod ids;
pub mod model;
pub mod parse;
pub mod path;
mod scan;
pub mod text;
mod word;

#[cfg(test)]
mod fixture_tests;
#[cfg(test)]
mod line_cost_tests;
#[cfg(test)]
mod property_tests;
#[cfg(test)]
mod testkit;

pub use date::NoteDate;
pub use ids::Oid;
pub use model::{
    Anchor, CodeLoc, Fragment, Layer, Observation, ParsedNote, Pointer, Provenance, Stamp,
};
pub use parse::{ParsedLine, RenderObservation, parse_line, render_observation, render_relation};

/// The version of the note reader this crate ports: the reference's
/// `vault::PARSER_SET`.
pub const PARSER_SET: &str = "vault/4";

/// Parses one `code://` anchor from the start of `text` (contract 4.3). `repo_ids` are
/// the configured repository ids. `None` when `text` does not start with a well-formed
/// anchor.
pub fn parse_anchor(text: &str, repo_ids: &[&str]) -> Option<Anchor> {
    anchor::parse(text, repo_ids)
}

/// Parses a note (contract 4.1 to 4.4). `path` is relative to the vault and decides the
/// layer and the fallback title; `repo_ids` are the configured repository ids, needed
/// to split anchors.
///
/// Pure: no file system, no database, no clock. Never fails: bytes that are not UTF-8
/// are read lossily, and a line that fits no rule is plain text.
pub fn parse_note(path: &str, bytes: &[u8], repo_ids: &[&str]) -> ParsedNote {
    parse::parse_note_impl(path, bytes, repo_ids)
}
