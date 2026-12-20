//! Errors and limits.

use std::fmt;

/// Why a read failed. The text says what was being read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// The operating system refused a read.
    Io(String),
    /// No such repository, object, ref or revision.
    NotFound(String),
    /// An abbreviated id that more than one object starts with.
    Ambiguous(String),
    /// Bytes on disk that are not what git writes.
    Corrupt(String),
    /// Something larger than a size in [`Limits`].
    TooLarge(String),
    /// A depth or a count in [`Limits`] was reached.
    Limit(String),
    /// A repository or a revision form this crate does not read.
    Unsupported(String),
}

pub type Result<T> = core::result::Result<T, Error>;

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(m) => write!(f, "io: {m}"),
            Error::NotFound(m) => write!(f, "not found: {m}"),
            Error::Ambiguous(m) => write!(f, "ambiguous: {m}"),
            Error::Corrupt(m) => write!(f, "corrupt: {m}"),
            Error::TooLarge(m) => write!(f, "too large: {m}"),
            Error::Limit(m) => write!(f, "limit reached: {m}"),
            Error::Unsupported(m) => write!(f, "unsupported: {m}"),
        }
    }
}

pub(crate) fn corrupt(what: &str) -> Error {
    Error::Corrupt(what.to_string())
}

/// The bounds on what one repository may make this crate allocate or walk. A repository
/// that passes one gets an error, never a larger allocation or a longer walk.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// The largest object, inflated, in bytes.
    pub max_object_bytes: u64,
    /// The largest pack index file.
    pub max_index_bytes: u64,
    /// The most packs, over the repository and its alternates.
    pub max_packs: usize,
    /// The longest chain of deltas under one object.
    pub max_delta_depth: usize,
    /// The most bytes of deltas held while one object is rebuilt.
    pub max_chain_bytes: u64,
    /// Bytes of delta bases kept between reads.
    pub cache_bytes: usize,
    /// Delta bases kept between reads.
    pub cache_entries: usize,
    /// The largest `packed-refs` file.
    pub max_packed_refs_bytes: u64,
    /// The most refs one listing returns.
    pub max_refs: usize,
    /// How many symbolic refs may name one another in a row (git allows 5).
    pub max_symref_depth: usize,
    /// How many object directories `objects/info/alternates` files may add.
    pub max_alternates: usize,
    /// How many annotated tags may tag one another in a row.
    pub max_tag_depth: usize,
    /// How deep directories may nest in a listing or a diff.
    pub max_tree_depth: usize,
    /// The most tree entries one listing or one side of a diff may read.
    pub max_tree_entries: u64,
    /// The most bytes of paths one listing or one side of a diff may build.
    pub max_tree_path_bytes: u64,
    /// The most steps `~N` may take in a revision.
    pub max_rev_steps: u64,
}

impl Limits {
    pub const DEFAULT: Limits = Limits {
        max_object_bytes: 1 << 30,
        max_index_bytes: 1 << 31,
        max_packs: 4096,
        max_delta_depth: 4096,
        max_chain_bytes: 1 << 30,
        cache_bytes: 16 * 1024 * 1024,
        cache_entries: 64,
        max_packed_refs_bytes: 256 * 1024 * 1024,
        max_refs: 1_000_000,
        max_symref_depth: 5,
        max_alternates: 16,
        max_tag_depth: 64,
        max_tree_depth: 2048,
        max_tree_entries: 2_000_000,
        max_tree_path_bytes: 256 * 1024 * 1024,
        max_rev_steps: 1_000_000,
    };
}

impl Default for Limits {
    fn default() -> Limits {
        Limits::DEFAULT
    }
}
