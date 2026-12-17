//! Exograph: an MCP-first, code-aware memory engine.
//!
//! Two things are true: a Markdown vault, and bare mirrors of code repositories. Both
//! live in git. Everything else is an index that can be deleted and rebuilt, one SQLite
//! file per repository plus a catalog. `docs/CONTRACT.md` and the three files under
//! `docs/contract/` are the specification; this crate loads those three files as they
//! are.
//!
//! The crate has eight modules and no more (KICKOFF.md, rule 1, caps them at ten):
//!
//! | Module | Holds |
//! |---|---|
//! | [`git`] | Mirrors: clone and fetch through system git, local reads through `gix` |
//! | [`text`] | The text index over file contents, and code search |
//! | [`syntax`] | Symbols, references, manifests, the link step, cross-repository edges |
//! | [`history`] | Commits, changes, symbol touches, attribution, blame, date resolution |
//! | [`vault`] | The note reader, anchors and drift, authorship, `note_append` |
//! | [`store`] | Config, the layout of a root, the index files, the lease, the pipeline |
//! | [`mcp`] | The eight tools, their response types, the stdio server |
//! | [`access`] | Identities, callers and which vaults a caller reaches (contract 7.1 to 7.4) |
//!
//! [`error`] and [`util`] are shared plumbing, not modules in that sense.
//!
//! No `unsafe`, and no call to a language model anywhere in the crate.

#![forbid(unsafe_code)]
// The compiled doc examples are crates of their own: forbid unsafe code there too.
#![doc(test(attr(forbid(unsafe_code))))]

// The guards that keep one failing tool call or index pass from ending the server
// (`catch_unwind` in `mcp`) work only when a panic unwinds. Cargo.toml sets
// `panic = "unwind"` in every profile; a build that asks for `abort` stops here.
#[cfg(not(panic = "unwind"))]
compile_error!(
    "exograph must be built with panic = \"unwind\": its catch_unwind guards keep one failing call from ending the server"
);

pub mod error;
pub mod util;

pub mod access;
pub mod git;
pub mod history;
pub mod mcp;
pub mod store;
pub mod syntax;
pub mod text;
pub mod vault;

pub use error::{Error, Result};
