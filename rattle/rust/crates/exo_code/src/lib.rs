//! exo_code: the code-indexing pipeline. The files of one commit become the linked
//! graph of `exo_graph`, through `exo_git` (the files and their contents) and
//! `exo_syntax` (the rows of each content).
//!
//! A small pure core and a thin IO edge:
//!
//! | File | Holds | IO |
//! |---|---|---|
//! | `detect.rs` | which parser and which manifest reader a path gets | none |
//! | `record.rs` | [`Record`]: everything kept about one file content; [`analyze`] | none |
//! | `codec.rs` | a record as bytes and back, validated | none |
//! | `index.rs` | [`update`]: file list + known records to graph inputs; [`build`] | through two traits |
//! | `report.rs` | [`Summary`]: what the inputs hold, by language and by skip reason | none |
//! | `store.rs` | [`CacheDir`]: one file per content under a directory | files |
//! | `repo.rs` | [`index_repo`]: a repository path and a revision to graph inputs | git objects |
//! | `xedge.rs` | [`derive_xedges`]: package, schema and route edges between repositories | none |
//!
//! See `NOTES.md` for what agrees with the Rust reference and what does not.

// Clippy's preferences for `let` chains and iterator helpers; the conventions ask for
// plain nested `if`s and matches here.
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_range_contains)]
#![allow(clippy::manual_ok_err)]
#![allow(clippy::single_match)]
#![allow(clippy::field_reassign_with_default)]

mod codec;
mod detect;
mod index;
mod record;
mod repo;
mod report;
mod store;
mod xedge;

#[cfg(test)]
mod tests;
// tests/repo.rs (cargo only) reads the repository this crate lives in, by `CARGO_MANIFEST_DIR`.

pub use codec::{CacheError, FORMAT_VERSION, RULES_VERSION, decode_record, encode_record};
pub use detect::{
    Lang, ManifestKind, READS_DEV_REQUIREMENTS, READS_NOTHING_MORE, READS_OPENAPI_JSON,
    READS_OPENAPI_YAML, READS_PROTO, Recipe, basename, detect_lang, extension_lang, path_reading,
    recipe, shebang_lang,
};
pub use index::{
    BlobSource, Indexed, Inputs, Listed, MemCache, NoCache, RecordCache, RunError, RunStats,
    blob_id, build, snapshot, update,
};
pub use record::{
    BlobMeta, DEFAULT_MAX_TEXT_BYTES, Options, Parse, Record, TextClass, analyze, classify,
    count_lines, is_binary,
};
pub use repo::{Error, Listing, RepoIndex, index_commit, index_repo, listing_of, update_repo};
pub use report::{LangCount, Summary, summary};
pub use store::CacheDir;
pub use xedge::{ROUTE_PROVIDER_CAP, RepoFacts, XEdge, derive as derive_xedges, package_key};
