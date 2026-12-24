//! exo_graph: the code graph of one snapshot and its linker, as flat arrays.
//!
//! Replaces the `sym`, `ref`, `dep`, `tree` and `edge` tables of the Rust reference
//! (`docs/contract/shard-v1.sql`), its link step (`src/syntax/link.rs`) and the queries
//! behind the `symbol` and `map` tools (`src/syntax/query.rs`). See
//! `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! - [`facts`]: what the extractor gives, row for row as the reference stores it.
//! - [`linker`] (with `world`, `imports`, `text`): references resolved to definitions,
//!   a pure function of the facts.
//! - [`csr`]: the graph, built by sorting; dense ids, one string table, edges in
//!   compressed sparse rows in both directions.
//! - [`queries`]: definitions, references, callers, callees, outlines, neighbours and
//!   the file and directory summaries, each with a limit.
//! - [`codec`]: a graph as bytes and back, with every offset and id checked.
//!
//! Nothing here panics on any input, and nothing depends on the order of the input.

// Clippy's preferences for iterator chains, `let` chains and one-line initialisers; the
// conventions ask for plain loops and matches here.
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_map)]
#![allow(clippy::same_item_push)]
#![allow(clippy::vec_init_then_push)]
#![allow(clippy::manual_unwrap_or_default)]
#![allow(clippy::manual_range_contains)]
#![allow(clippy::while_let_loop)]
#![allow(clippy::question_mark)]

pub mod codec;
pub mod csr;
pub mod facts;
mod imports;
pub mod linker;
pub mod queries;
mod text;
mod world;

#[cfg(test)]
mod reference_rows;
#[cfg(test)]
mod tests;

pub use codec::{DecodeError, FORMAT_VERSION, decode, encode};
pub use csr::{FileRec, Graph, NONE, SiteRec, SymRec};
pub use facts::{
    ApiFact, BlobFacts, BlobId, DepFact, InputError, RefFact, Snapshot, SymFact, TreeEntry,
};
pub use linker::{Edge, FUZZY_CAP, Resolver, link};
pub use queries::{
    DirEdge, Direction, FileDegree, MAX_COUNTERPARTS, MAX_DEPTH, MAX_FRONTIER, MIN_FAN_OUT,
    Neighbour, WalkEdge, in_dir, normal_name,
};
