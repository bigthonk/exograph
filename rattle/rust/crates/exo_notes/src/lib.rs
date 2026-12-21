//! exo_notes: the read side of an Exograph memory.
//!
//! The index of the vaults as a pure function of their files, held as flat sorted
//! arrays over one string table; and the queries over it, every one behind the single
//! gate that decides what a caller may see. A port of the reference's
//! `src/vault/{index,query}.rs` without SQLite, in Rattle's Rust dialect. See
//! `rattle/CONVENTIONS.md` and this crate's `NOTES.md`.
//!
//! | Group | Modules | Holds | IO |
//! |---|---|---|---|
//! | rows | `strings`, `rows` | the string table, the rows, their rules (`Index::seal`) | none |
//! | build | `resolve`, `build` | link resolution, the vault pass, incremental update | none |
//! | codec | `codec` | the index as bytes, validated on the way back | none |
//! | gate | `gate` | the snapshot, the reach, the only views of rows | none |
//! | queries | `error`, `out`, `names`, `lines`, `read`, `links`, `citing`, `readset`, `glob` | the answers | none |
//! | text | `text`, `search` | tokens, bm25, the word index, note search | none |
//! | edge | `load` | reading a root from disk | all of it |

#![allow(clippy::needless_range_loop)]
#![allow(clippy::manual_find)]
#![allow(clippy::manual_map)]
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_flatten)]
#![allow(clippy::collapsible_else_if)]
#![allow(clippy::collapsible_match)]
#![allow(clippy::while_let_loop)]
#![allow(clippy::explicit_counter_loop)]
#![allow(clippy::question_mark)]
#![allow(clippy::manual_unwrap_or_default)]
#![allow(clippy::too_many_arguments)]
#![allow(clippy::type_complexity)]
// Maps are read and written with `get`, `contains_key` and `insert`, and bounds are
// applied with plain comparisons: the forms the dialect is sure to have.
#![allow(clippy::map_entry)]
#![allow(clippy::unnecessary_get_then_check)]
#![allow(clippy::manual_clamp)]
#![allow(clippy::manual_filter)]
#![allow(clippy::field_reassign_with_default)]

pub mod build;
pub mod citing;
pub mod codec;
pub mod drift;
pub mod error;
pub mod gate;
pub mod glob;
pub mod lines;
pub mod links;
pub mod load;
pub mod names;
pub mod out;
pub mod read;
pub mod readset;
pub mod resolve;
pub mod rows;
pub mod search;
pub mod strings;
pub mod text;

#[cfg(test)]
mod tests;
