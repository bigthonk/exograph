//! The git edge: a repository path and a revision to the inputs of the graph. All
//! reading of objects goes through `exo_git`; nothing is ever written to a repository.

use std::path::Path;

use exo_git::{MODE_GITLINK, Oid, Repo, TreeListing};

use crate::index::{BlobSource, Indexed, Inputs, Listed, NoCache, RecordCache, update};
use crate::record::Options;
use crate::store::CacheDir;

/// Why a commit could not be indexed at all: the repository, the revision or the tree
/// could not be read. Trouble with single files is in the report instead.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    Git(exo_git::Error),
}

impl core::fmt::Display for Error {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            Error::Git(error) => error.fmt(f),
        }
    }
}

/// The files of a tree as the indexer takes them, and what it leaves out, with the
/// reference's three counts (`TreeListing` of `src/git/mirror.rs`).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Listing {
    /// Ascending by path.
    pub files: Vec<Listed>,
    /// Paths that are not UTF-8.
    pub skipped_non_utf8: u64,
    /// Submodule entries: their ids name commits of other repositories.
    pub submodules: u64,
    /// Entries of malformed trees, as `exo_git` counts them.
    pub skipped_malformed: u64,
}

/// Pure: the files of a tree listing whose paths are text and that are not submodules.
/// Symbolic links stay: their content is the target's path, as in the reference.
pub fn listing_of(tree: &TreeListing) -> Listing {
    let mut out = Listing {
        files: Vec::with_capacity(tree.entries.len()),
        skipped_non_utf8: 0,
        submodules: 0,
        skipped_malformed: tree.skipped_malformed,
    };
    for entry in &tree.entries {
        if entry.mode == MODE_GITLINK {
            out.submodules += 1;
            continue;
        }
        match core::str::from_utf8(&entry.path) {
            Ok(path) => out.files.push(Listed {
                path: String::from(path),
                oid: entry.oid,
            }),
            Err(_) => out.skipped_non_utf8 += 1,
        }
    }
    out
}

struct RepoSource<'a> {
    repo: &'a mut Repo,
}

impl<'a> BlobSource for RepoSource<'a> {
    fn size(&mut self, oid: &Oid) -> Result<u64, String> {
        match self.repo.blob_size(oid) {
            Ok(size) => Ok(size),
            Err(error) => Err(error.to_string()),
        }
    }

    fn read(&mut self, oid: &Oid) -> Result<Vec<u8>, String> {
        match self.repo.blob(oid) {
            Ok(bytes) => Ok(bytes),
            Err(error) => Err(error.to_string()),
        }
    }
}

/// One commit, indexed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RepoIndex {
    pub commit: Oid,
    pub skipped_non_utf8: u64,
    pub submodules: u64,
    pub skipped_malformed: u64,
    pub indexed: Indexed,
}

/// Indexes `commit` of an open repository on top of `previous` (see [`update`]).
pub fn index_commit<C: RecordCache>(
    repo: &mut Repo,
    commit: &Oid,
    previous: Inputs,
    cache: &mut C,
    options: &Options,
) -> Result<RepoIndex, Error> {
    let tree = match repo.list_files(commit) {
        Ok(tree) => tree,
        Err(error) => return Err(Error::Git(error)),
    };
    let listing = listing_of(&tree);
    let mut source = RepoSource { repo };
    let indexed = update(previous, &listing.files, &mut source, cache, options);
    Ok(RepoIndex {
        commit: *commit,
        skipped_non_utf8: listing.skipped_non_utf8,
        submodules: listing.submodules,
        skipped_malformed: listing.skipped_malformed,
        indexed,
    })
}

/// Opens the repository at `path` (a working tree, a git directory or a bare
/// repository), resolves `rev` (`HEAD`, a ref, an id, `main~2`, ...) to a commit and
/// indexes it on top of `previous`, with the facts cache under `cache_dir` when one is
/// given.
pub fn update_repo(
    previous: Inputs,
    path: &Path,
    rev: &str,
    cache_dir: Option<&Path>,
    options: &Options,
) -> Result<RepoIndex, Error> {
    let mut repo = match Repo::open(path) {
        Ok(repo) => repo,
        Err(error) => return Err(Error::Git(error)),
    };
    let commit = match repo.resolve_rev(rev) {
        Ok(commit) => commit,
        Err(error) => return Err(Error::Git(error)),
    };
    match cache_dir {
        Some(dir) => {
            let mut cache = CacheDir::new(dir);
            index_commit(&mut repo, &commit, previous, &mut cache, options)
        }
        None => index_commit(&mut repo, &commit, previous, &mut NoCache, options),
    }
}

/// [`update_repo`] from nothing: the first index of a commit.
pub fn index_repo(
    path: &Path,
    rev: &str,
    cache_dir: Option<&Path>,
    options: &Options,
) -> Result<RepoIndex, Error> {
    update_repo(Inputs::default(), path, rev, cache_dir, options)
}
