//! exo_git: a read-only reader of git repositories, in place of the `gix` crate of the
//! Rust reference (`src/git/mirror.rs`). See `NOTES.md` for what the server needs from
//! git, what is here and what is not.
//!
//! The layers, each of which could be a crate of its own:
//!
//! - `error`, `id`: errors, limits, object ids and abbreviations.
//! - `loose`, `index`, `pack`: pure parsers over byte slices (loose object headers,
//!   pack index v2, pack entry headers, delta application).
//! - `object`, `refs`: pure parsers of commits, trees, tags, ref files and
//!   `packed-refs`.
//! - `io`, `odb`: the thin layer that reads files (whole small files, and ranges of
//!   packs by seek and read) and resolves delta chains.
//! - `stamp`: whether a file is still the one that was read.
//! - `repo`, `refstore`, `rev`: discovery, typed objects, refs and revisions.
//! - `walk`: tree lookups, listings and diffs, and commit walks.
//!
//! Everything read from disk is untrusted: sizes, offsets and counts are checked before
//! use and bounded by [`Limits`]. No function here panics on any repository content.

mod error;
mod id;
mod index;
mod io;
mod loose;
mod object;
mod odb;
mod pack;
mod refs;
mod refstore;
mod repo;
mod rev;
mod stamp;
mod walk;

#[cfg(test)]
mod git_bytes;
#[cfg(test)]
mod testkit;
// tests/git.rs (cargo only) drives the system `git`; Rattle has no `Command`.
#[cfg(test)]
mod tests_hostile;
#[cfg(test)]
mod tests_pure;

pub use error::{Error, Limits, Result};
pub use id::{HashKind, Kind, MIN_PREFIX_HEX, Oid, Prefix, SHA1_LEN, SHA256_LEN};
pub use index::Index;
pub use loose::{hash_object, loose_path, parse_loose, parse_loose_header};
pub use object::{
    Commit, MODE_GITLINK, MODE_SYMLINK, MODE_TREE, Signature, Tag, TreeEntry, parse_commit,
    parse_signature, parse_tag, parse_tree,
};
pub use odb::Odb;
pub use pack::{
    DeltaSizes, EntryHeader, EntryKind, apply_delta, delta_sizes, parse_entry_header,
    parse_pack_header,
};
pub use refs::{
    PackedRef, RefValue, is_safe_ref_name, parse_packed_refs, parse_ref_file, ref_candidates,
};
pub use refstore::Head;
pub use repo::Repo;
pub use stamp::{FileStamp, OWN_WAIT_SECONDS, SETTLE_SECONDS, clock_seconds, has_waited};
pub use walk::{Change, ChangeStatus, CommitWalk, FileEntry, FirstParentChain, TreeListing};
