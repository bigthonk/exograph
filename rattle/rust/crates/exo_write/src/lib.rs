//! exo_write: the write path of an Exograph vault.
//!
//! A port of the Rust reference (`src/vault/{append,writelog,authors}.rs`, with what
//! they use of `src/store/mod.rs`, `src/util.rs`, `src/error.rs` and
//! `src/vault/index.rs`), in Rattle's Rust dialect. See `rattle/CONVENTIONS.md` and
//! this crate's `NOTES.md`.
//!
//! The crate is laid out so that each group of modules could be a crate of its own:
//!
//! | Group | Modules | Holds | IO |
//! |---|---|---|---|
//! | request | `error`, `types`, `chars`, `skeleton`, `skeleton_table`, `resolver`, `validate` | the request, its checks, the lines it writes | none |
//! | core | `core` | the note as it will be, the log entry, the properties | none |
//! | log | `logjson`, `logline` | the lines of the write log, written and read | none |
//! | authors | `authors` | author ids, records, the author of a caller | records on disk |
//! | edge | `store`, `fsio`, `writelog`, `append` | the root, files, the lock, the log's files, the call | all of it |
//!
//! Everything a write depends on besides the files comes in as a value or behind a
//! small trait: the time and date ([`Writer`], [`Clock`]), randomness
//! ([`exo_access::RandomSource`]), `git init` for a new vault ([`VaultInit`]), and the
//! titles of the vault ([`Titles`]).

// The dialect prefers loops with indices and a plain `match` to iterator chains and
// combinators (rattle/CONVENTIONS.md), which is the opposite of what these lints ask.
#![allow(clippy::needless_range_loop)]
#![allow(clippy::manual_find)]
#![allow(clippy::manual_map)]
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_flatten)]
#![allow(clippy::collapsible_else_if)]
// A plain `match` with an `if` inside it, a `loop` with a `match`, and a counter kept by
// hand are the shapes the Rattle checker reads best (CONVENTIONS.md); clippy would have
// each folded into a guard, a `while let`, `?` or an iterator adaptor.
#![allow(clippy::collapsible_match)]
#![allow(clippy::while_let_loop)]
#![allow(clippy::explicit_counter_loop)]
#![allow(clippy::question_mark)]
#![allow(clippy::manual_unwrap_or_default)]

pub mod append;
pub mod authors;
pub mod chars;
pub mod core;
pub mod error;
pub mod fsio;
pub mod logjson;
pub mod logline;
pub mod resolver;
pub mod skeleton;
mod skeleton_table;
pub mod store;
pub mod types;
pub mod validate;
pub mod writelog;

#[cfg(test)]
mod testkit;
#[cfg(test)]
mod tests;

pub use append::{Clock, FixedClock, UtcClock, append, append_within, may_write, target_vault};
pub use error::{Error, Result};
pub use fsio::{FsTitles, GitSkeleton, NoGit, VaultInit, WriteLock};
pub use resolver::{MemTitles, Resolver, Titles};
pub use store::{AgentMeta, Config, Root, RootState, WriteGate};
pub use types::{
    AppendRequest, AppendResult, Author, AuthorKind, AuthorOrigin, NewObservation, NewRelation,
    NewSource, NoteRead, ReadSet, Trust, Writer, WrittenLine,
};
