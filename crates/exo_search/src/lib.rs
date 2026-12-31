//! exo_search: the code path of the `search` tool, end to end. A query becomes a
//! requirement on trigrams (`exo_text`), the trigram index gives candidate contents,
//! each candidate is read (`exo_git`) and checked line by line (`exo_regex`, or a
//! substring search for literals), and the verified lines are tied to symbols
//! (`exo_code`, `exo_graph`), ordered and paged as the Rust reference does.
//!
//! | File | Holds | IO |
//! |---|---|---|
//! | `glob.rs` | `PathGlob`, the `path` filter | none |
//! | `needle.rs` | [`Needle`]: substring search with simple case folding | none |
//! | `matcher.rs` | [`Matcher`]: the compiled pattern, `exo_text`'s `LineMatcher` | none |
//! | `index.rs` | [`CodeIndex`], [`text_batch`]: the text index of a commit | through `BlobSource` |
//! | `collect.rs` | [`collect`]: candidates, verification, symbols | through `BlobSource` |
//! | `hits.rs` | [`search`]: order, page, hits, groups, the argument rules | through `BlobSource` |
//! | `repo.rs` | [`open_search`]: a repository and an index directory | git objects, index files |
//!
//! See `NOTES.md` for what agrees with the Rust reference and what does not.

// Style the conventions ask for (indices, plain `match`, no `if let` chains) and
// clippy would rewrite.
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_map)]
#![allow(clippy::needless_range_loop)]
#![allow(clippy::question_mark)]
#![allow(clippy::map_entry)]
#![allow(clippy::too_many_arguments)]

mod collect;
mod glob;
mod hits;
mod index;
mod matcher;
mod needle;
mod repo;

#[cfg(test)]
mod testkit;
#[cfg(test)]
mod tests_fixture;
#[cfg(test)]
mod tests_matcher;
#[cfg(test)]
mod tests_owed;
// tests/repo.rs (cargo only) reads the repository this crate lives in, by `CARGO_MANIFEST_DIR`.

pub use collect::{CodeQuery, Found, SearchStats, annotate, collect, definition_line};
pub use glob::{
    PATH_GLOB_MAX_CHARS, PATH_GLOB_MAX_SEGMENTS, PathGlob, path_glob_match, path_glob_segments,
    segment_match, segments,
};
pub use hits::{
    DEFAULT_LIMIT, Hit, MAX_LIMIT, Request, SearchResult, group_counts, hits, order, page,
    score_share, search, validate,
};
pub use index::{BuildStats, CodeIndex, memory_index, text_batch};
pub use matcher::{Matcher, SearchError, engine_config, regex_literal, required_literals};
pub use needle::Needle;
pub use repo::{
    DEFAULT_CACHE_BYTES, RepoError, RepoSearch, RepoSource, commit_inputs, open_repo, open_search,
    sync_text_dir,
};
