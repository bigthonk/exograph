//! The IO edge: a git repository and a directory for the trigram index. Objects are
//! only ever read; the index directory is the only thing written.

use std::collections::BTreeMap;
use std::path::Path;

use exo_code::{BlobSource, Inputs, NoCache, Options, RepoIndex, index_commit};
use exo_git::{Oid, Repo};
use exo_text::index::{IndexError, TrigramDir};
use exo_text::store::FileSource;

use crate::index::{BuildStats, CodeIndex, text_batch};

/// How many bytes of contents [`RepoSource`] keeps by default.
pub const DEFAULT_CACHE_BYTES: u64 = 256 * 1024 * 1024;

/// File contents from a git repository, with the contents already read kept in memory:
/// a search reads every content its index nominates, and inflating them again for each
/// query costs more than everything else a query does. The reference does the same
/// through its git library's object cache (`OBJECT_CACHE_BYTES`, `src/git/mirror.rs`).
pub struct RepoSource {
    pub repo: Repo,
    cache: BTreeMap<Oid, Vec<u8>>,
    cached_bytes: u64,
    cache_budget: u64,
}

impl RepoSource {
    /// `cache_budget` bytes of contents are kept; 0 keeps none. Once full, nothing
    /// more is kept: contents never change under their id, so nothing goes stale.
    pub fn new(repo: Repo, cache_budget: u64) -> RepoSource {
        RepoSource {
            repo,
            cache: BTreeMap::new(),
            cached_bytes: 0,
            cache_budget,
        }
    }

    /// The bytes of contents held in memory.
    pub fn cached_bytes(&self) -> u64 {
        self.cached_bytes
    }

    /// Forgets the contents held in memory.
    pub fn clear_cache(&mut self) {
        self.cache.clear();
        self.cached_bytes = 0;
    }
}

impl BlobSource for RepoSource {
    fn size(&mut self, oid: &Oid) -> Result<u64, String> {
        if let Some(bytes) = self.cache.get(oid) {
            return Ok(bytes.len() as u64);
        }
        match self.repo.blob_size(oid) {
            Ok(size) => Ok(size),
            Err(error) => Err(error.to_string()),
        }
    }

    fn read(&mut self, oid: &Oid) -> Result<Vec<u8>, String> {
        if let Some(bytes) = self.cache.get(oid) {
            return Ok(bytes.clone());
        }
        let bytes = match self.repo.blob(oid) {
            Ok(bytes) => bytes,
            Err(error) => return Err(error.to_string()),
        };
        let size = bytes.len() as u64;
        // Only what a search can ask for again: larger contents are never text.
        if size <= exo_code::DEFAULT_MAX_TEXT_BYTES {
            if let Some(total) = self.cached_bytes.checked_add(size) {
                if total <= self.cache_budget {
                    self.cache.insert(*oid, bytes.clone());
                    self.cached_bytes = total;
                }
            }
        }
        Ok(bytes)
    }
}

/// Why a repository could not be opened, indexed or its index written.
#[derive(Debug)]
pub enum RepoError {
    Git(exo_git::Error),
    Io(String),
    Index(IndexError),
}

impl core::fmt::Display for RepoError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            RepoError::Git(error) => error.fmt(f),
            RepoError::Io(message) => f.write_str(message),
            RepoError::Index(error) => write!(f, "the text index: {error:?}"),
        }
    }
}

/// Opens the repository at `path` and resolves `rev` to a commit.
pub fn open_repo(path: &Path, rev: &str) -> Result<(RepoSource, Oid), RepoError> {
    let mut repo = match Repo::open(path) {
        Ok(repo) => repo,
        Err(error) => return Err(RepoError::Git(error)),
    };
    let commit = match repo.resolve_rev(rev) {
        Ok(commit) => commit,
        Err(error) => return Err(RepoError::Git(error)),
    };
    Ok((RepoSource::new(repo, DEFAULT_CACHE_BYTES), commit))
}

/// The files, contents and definitions of `commit` (`exo_code`, without its cache).
pub fn commit_inputs(source: &mut RepoSource, commit: &Oid) -> Result<RepoIndex, RepoError> {
    match index_commit(
        &mut source.repo,
        commit,
        Inputs::default(),
        &mut NoCache,
        &Options::DEFAULT,
    ) {
        Ok(indexed) => Ok(indexed),
        Err(exo_code::Error::Git(error)) => Err(RepoError::Git(error)),
    }
}

/// Brings the trigram index in `dir` (created when missing, open to its owner only) to
/// the text contents of `inputs`: contents it lacks are read from `source` and added in
/// one new run, documents of other commits are removed by it, and once more than
/// `max_runs` runs have gathered they are merged into one.
pub fn sync_text_dir<B: BlobSource>(
    dir: &Path,
    inputs: &Inputs,
    source: &mut B,
    max_runs: u64,
) -> Result<(TrigramDir, BuildStats), RepoError> {
    // The index is its owner's alone: 0700 on Unix, however open the umask
    // (docs/CONTRACT.md, section 1).
    let mut builder = std::fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    if let Err(error) = builder.create(dir) {
        return Err(RepoError::Io(format!("{}: {error}", dir.display())));
    }
    let mut text = match TrigramDir::open(dir) {
        Ok(text) => text,
        Err(error) => return Err(RepoError::Index(error)),
    };
    let present: Vec<u64> = match text.index() {
        Ok(index) => index.docs().to_vec(),
        Err(error) => return Err(RepoError::Index(error)),
    };
    let (batch, stats) = text_batch(&present, inputs, source);
    if let Err(error) = text.commit(&batch) {
        return Err(RepoError::Index(error));
    }
    if text.run_count() > max_runs {
        if let Err(error) = text.merge() {
            return Err(RepoError::Index(error));
        }
    }
    Ok((text, stats))
}

/// A repository opened for search at one commit.
pub struct RepoSearch {
    pub source: RepoSource,
    pub index: CodeIndex<FileSource>,
    /// What the text index took in this time.
    pub built: BuildStats,
}

/// Indexes `rev` of the repository at `path` and opens it for search: the commit's
/// inputs and graph are made in memory, and the trigram index under `text_dir` is
/// brought up to date. Hits are reported under `repo_id`.
pub fn open_search(
    path: &Path,
    rev: &str,
    repo_id: &str,
    text_dir: &Path,
) -> Result<RepoSearch, RepoError> {
    let (mut source, commit) = open_repo(path, rev)?;
    let indexed = commit_inputs(&mut source, &commit)?;
    let inputs = indexed.indexed.inputs;
    let graph = exo_code::build(&inputs).ok();
    let (dir, built) = sync_text_dir(text_dir, &inputs, &mut source, 8)?;
    let text = match dir.index() {
        Ok(text) => text,
        Err(error) => return Err(RepoError::Index(error)),
    };
    Ok(RepoSearch {
        source,
        index: CodeIndex {
            repo: String::from(repo_id),
            commit,
            inputs,
            graph,
            text,
        },
        built,
    })
}
