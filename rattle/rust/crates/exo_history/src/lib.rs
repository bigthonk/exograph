//! The history model of code: which commits a tracked ref holds, what each changed,
//! which symbols it touched and who is credited, with the queries of the `history`
//! tool over them. No database: flat sorted arrays, one encoded file.
//!
//! - Pure parsers: [`trailers`], [`mailmap`], [`owners`], [`notes`], [`contrib`],
//!   [`when`], [`glob`].
//! - The repository as the model reads it: [`source`] (a trait), [`gitsource`] (over
//!   `exo_git`), [`testkit`] (in memory).
//! - The index: [`model`] (the arrays), [`delta`] (one changed path), [`ingest`]
//!   (build and extend), [`codec`] (bytes), [`lookup`] (derived orders), [`postings`]
//!   (sorted runs for path and symbol lookups on disk).
//! - The queries: [`query`], [`blame`], [`pickaxe`].
//!
//! See `NOTES.md` for what each table of the reference became.

#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_map)]
#![allow(clippy::needless_range_loop)]
#![allow(clippy::question_mark)]
#![allow(clippy::map_entry)]
#![allow(clippy::too_many_arguments)]
#![allow(clippy::type_complexity)]
#![allow(clippy::manual_is_multiple_of)]
#![allow(clippy::unnecessary_sort_by)]
#![allow(clippy::manual_clamp)]

pub mod blame;
pub mod codec;
pub mod contrib;
pub mod delta;
pub mod gitsource;
pub mod glob;
pub mod ingest;
pub mod lookup;
pub mod mailmap;
pub mod model;
pub mod notes;
pub mod owners;
pub mod pickaxe;
pub mod postings;
pub mod query;
pub mod source;
pub mod testkit;
pub mod trailers;
pub mod when;

pub use codec::{CodecError, decode, encode};
pub use delta::{Extractor, NoSymbols, SymbolSpan, SyntaxExtractor};
pub use gitsource::RepoSource;
pub use ingest::{RefStats, build, extend, refresh_notes};
pub use lookup::Lookup;
pub use model::{DEFAULT_MAX_TEXT_BYTES, Index};
pub use query::{HistoryQuery, View};
pub use source::{Error, Result, Source};

#[cfg(test)]
mod tests_mem;
// tests/git.rs (cargo only) drives the system `git`; Rattle has no `Command`.
