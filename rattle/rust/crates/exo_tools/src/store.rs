//! Where the index of a root lives on disk, and how a session opens it.
//!
//! ```text
//! <root>/mirrors/<repo id>.git                  the bare repository (never written here)
//! <root>/index/rattle-v1/
//!     sync.lock                                 the indexer lease (flock)
//!     repos/<repo id>/state                     the indexed heads and the counts `status` prints
//!     repos/<repo id>/remote                    what the remote was last seen at, for `lag_seconds`
//!     repos/<repo id>/facts/                    exo_code's cache: one record per file content
//!     repos/<repo id>/refs/<16 hex>/graph-<commit>     exo_graph::encode
//!     repos/<repo id>/refs/<16 hex>/history-<commit>   exo_history::encode
//!     repos/<repo id>/refs/<16 hex>/text-<commit>/     exo_text's trigram runs
//!     vault/index                               exo_notes::codec::encode
//!     vault/stamp                               the vault files the index was built from, and which index that is
//! ```
//!
//! `<16 hex>` is the start of the SHA-256 of the full ref name. `state` is written
//! last, by rename, so a reader sees a repository wholly at its old heads or wholly at
//! its new ones: the files a head names carry its commit in their name.

use std::path::{Path, PathBuf};

use exo_code::{BlobSource, Inputs, Options, Record, RecordCache};
use exo_config::Config;
use exo_git::{Oid, Repo};
use exo_graph::Graph;
use exo_history::Lookup;
use exo_search::CodeIndex;
use exo_search::RepoSource;
use exo_text::index::TrigramDir;
use exo_text::store::FileSource;

use crate::err::{Result, git, internal, io, not_found, not_indexed};

/// The directory of this build's index under a root.
pub fn index_dir(root_dir: &Path) -> PathBuf {
    root_dir.join("index").join("rattle-v1")
}

/// A repository id as a relative path: its segments, none of them empty or a dot name.
fn id_path(base: &Path, repo_id: &str) -> Option<PathBuf> {
    let mut out = base.to_path_buf();
    let mut any = false;
    for segment in repo_id.split('/') {
        if segment.is_empty() || segment == "." || segment == ".." || segment.contains('\\') {
            return None;
        }
        out.push(segment);
        any = true;
    }
    if any { Some(out) } else { None }
}

/// `<root>/mirrors/<repo id>.git`.
pub fn mirror_path(root_dir: &Path, repo_id: &str) -> PathBuf {
    let base = root_dir.join("mirrors");
    match id_path(&base, repo_id) {
        Some(mut path) => {
            let mut name = match path.file_name() {
                Some(name) => name.to_os_string(),
                None => std::ffi::OsString::new(),
            };
            name.push(".git");
            path.set_file_name(name);
            path
        }
        None => base.join("\0invalid"),
    }
}

/// The index directory of one repository.
pub fn repo_dir(root_dir: &Path, repo_id: &str) -> PathBuf {
    let base = index_dir(root_dir).join("repos");
    match id_path(&base, repo_id) {
        Some(path) => path,
        None => base.join("\0invalid"),
    }
}

/// The directory of one tracked ref inside a repository's index directory.
pub fn ref_dir(repo_dir: &Path, ref_name: &str) -> PathBuf {
    repo_dir.join("refs").join(exo_hash::sha256_hex_prefix(ref_name.as_bytes(), 16))
}

pub fn graph_path(ref_dir: &Path, commit: &Oid) -> PathBuf {
    ref_dir.join(format!("graph-{}", commit.to_hex()))
}

pub fn history_path(ref_dir: &Path, commit: &Oid) -> PathBuf {
    ref_dir.join(format!("history-{}", commit.to_hex()))
}

pub fn text_dir(ref_dir: &Path, commit: &Oid) -> PathBuf {
    ref_dir.join(format!("text-{}", commit.to_hex()))
}

pub fn facts_dir(repo_dir: &Path) -> PathBuf {
    repo_dir.join("facts")
}

pub fn vault_index_path(root_dir: &Path) -> PathBuf {
    index_dir(root_dir).join("vault").join("index")
}

pub fn vault_stamp_path(root_dir: &Path) -> PathBuf {
    index_dir(root_dir).join("vault").join("stamp")
}

/// Unix time now; 0 when the clock is before 1970.
pub fn now_unix() -> i64 {
    match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(d) => i64::try_from(d.as_secs()).unwrap_or(i64::MAX),
        Err(_) => 0,
    }
}

/// Writes `bytes` to `path` through a temporary file beside it and a rename. The
/// temporary name holds the process id (`<name>.<process id>.tmp`): after
/// `rm -rf index/` two processes can write the same file at once (`Lease::still_held`).
/// Processes in two containers can have one id. Then a rename can fail, and a session
/// still takes only the index that the stamp names. The directories it has to make are
/// open to their owner only (0700), and so is the file (0600), however open the umask
/// (`docs/CONTRACT.md`, section 1).
pub fn write_replacing(path: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write as _;
    if let Some(dir) = path.parent() {
        if let Err(e) = exo_write::fsio::create_private_dir_all(dir) {
            return Err(io(&format!("create {}", dir.display()), &e));
        }
    }
    let mut tmp = path.as_os_str().to_os_string();
    tmp.push(format!(".{}.tmp", std::process::id()));
    let tmp = PathBuf::from(tmp);
    let mut file = match new_private_file(&tmp) {
        Ok(file) => file,
        // Nothing of this call's is there to remove.
        Err(e) => return Err(io(&format!("write {}", tmp.display()), &e)),
    };
    if let Err(e) = file.write_all(bytes) {
        // What was written of it would stay: the next process has another name.
        let _ = std::fs::remove_file(&tmp);
        return Err(io(&format!("write {}", tmp.display()), &e));
    }
    if let Err(e) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_file(&tmp);
        return Err(io(&format!("rename to {}", path.display()), &e));
    }
    Ok(())
}

/// A new file at `path` that only its owner can read and write (0600). What a run
/// that was stopped left at `path` is removed first, so the file is this call's own
/// (`O_EXCL`): it never keeps the mode of an older file, and is never opened through
/// a link.
fn new_private_file(path: &Path) -> std::io::Result<std::fs::File> {
    let _ = std::fs::remove_file(path);
    exo_write::fsio::new_private_file(path)
}

/// Copies the file `from` to a new file `to` that only its owner can read and write
/// (0600), whatever the mode of `from`. What is at `to` already is left as it is, and
/// the copy fails. A copy that fails part way leaves no file.
pub fn copy_private(from: &Path, to: &Path) -> std::io::Result<()> {
    let mut source = std::fs::File::open(from)?;
    let mut file = exo_write::fsio::new_private_file(to)?;
    if let Err(e) = std::io::copy(&mut source, &mut file) {
        // Part of a copy, in a file this call made: none is better.
        let _ = std::fs::remove_file(to);
        return Err(e);
    }
    Ok(())
}

/// The permission bits and the owner of `path` when it is a directory (or, with
/// `file`, a file), and not a link to one.
fn bits_and_owner(path: &Path, file: bool) -> Option<(u32, u32)> {
    use std::os::unix::fs::{MetadataExt as _, PermissionsExt as _};
    match std::fs::symlink_metadata(path) {
        Ok(meta) => {
            if (file && meta.is_file()) || (!file && meta.is_dir()) {
                Some((meta.permissions().mode() & 0o7777, meta.uid()))
            } else {
                None
            }
        }
        Err(_) => None,
    }
}

/// The user that a file this process makes in `dir` belongs to, which is the user of
/// the process as the file system there sees it: the standard library has no call
/// that tells it. The file is `owner.<process id>.tmp`, made for its owner only and
/// removed again. `None` when the process can make no file there.
pub(crate) fn user_in(dir: &Path) -> Option<u32> {
    use std::os::unix::fs::MetadataExt as _;
    let probe = dir.join(format!("owner.{}.tmp", std::process::id()));
    let made = match new_private_file(&probe) {
        Ok(made) => made,
        Err(_) => return None,
    };
    let user = match made.metadata() {
        Ok(meta) => Some(meta.uid()),
        Err(_) => None,
    };
    drop(made);
    let _ = std::fs::remove_file(&probe);
    user
}

/// Closes the index of an earlier build, which left its modes to the umask (0755 and
/// 0644 under 022): `index/` and `index/rattle-v1/` lose what they grant to their group
/// and to everyone else. No other bit changes, and none is ever added.
///
/// An index is an earlier build's when `index/` and `index/rattle-v1/` are directories,
/// the lease's lock file is a file, none of them is a link, and both
/// `index/rattle-v1/` and the lock file grant something to the group or to the others.
/// This build makes them 0700 and 0600, so only an earlier one left them so. Each of
/// the two directories is then closed if this process's user owns it. Any other
/// `index/` is taken as the owner's or the reference's and keeps its mode
/// (`docs/CONTRACT.md`, section 1), with this build's directory closed inside it. A
/// change the system refuses is not an error: what is written below is private either
/// way.
pub(crate) fn close_earlier_index(root_dir: &Path) {
    use std::os::unix::fs::PermissionsExt as _;
    let index = root_dir.join("index");
    let own = index_dir(root_dir);
    let (outer, inner, lock) =
        match (bits_and_owner(&index, false), bits_and_owner(&own, false), bits_and_owner(&lease_path(root_dir), true)) {
            (Some(outer), Some(inner), Some(lock)) => (outer, inner, lock),
            _ => return,
        };
    if inner.0 & 0o077 == 0 || lock.0 & 0o077 == 0 {
        return;
    }
    let user = match user_in(&own) {
        Some(user) => user,
        None => return,
    };
    if outer.1 == user && outer.0 & 0o077 != 0 {
        let _ = std::fs::set_permissions(&index, std::fs::Permissions::from_mode(outer.0 & 0o7700));
    }
    if inner.1 == user {
        let _ = std::fs::set_permissions(&own, std::fs::Permissions::from_mode(inner.0 & 0o7700));
    }
}

// ---------------------------------------------------------------------------
// The indexer lease
// ---------------------------------------------------------------------------

/// `<index dir>/sync.lock`: the file the indexer lease locks.
pub fn lease_path(root_dir: &Path) -> PathBuf {
    index_dir(root_dir).join("sync.lock")
}

/// The indexer lease: an exclusive lock on `<index dir>/sync.lock`, the reference's
/// `Lease` over this build's index. The process that holds it is the only one that
/// fetches mirrors and writes the index: `exograph sync` for the length of its run, a
/// server for as long as it serves. The operating system releases the lock when the
/// value is dropped or the process ends, however it ends.
#[derive(Debug)]
pub struct Lease {
    file: std::fs::File,
    path: PathBuf,
}

impl Lease {
    /// Takes the lease without waiting. `Ok(None)` when another process holds it.
    pub fn try_acquire(root_dir: &Path) -> Result<Option<Lease>> {
        use std::os::unix::fs::OpenOptionsExt as _;
        // Whoever writes the index asks for the lease first, so an index of an earlier
        // build is closed here. What is below the two directories cannot be reached
        // through them, and is private once rewritten.
        close_earlier_index(root_dir);
        let dir = index_dir(root_dir);
        if let Err(e) = exo_write::fsio::create_private_dir_all(&dir) {
            return Err(io(&format!("create {}", dir.display()), &e));
        }
        let path = lease_path(root_dir);
        let file = match std::fs::OpenOptions::new().create(true).truncate(false).write(true).mode(0o600).open(&path) {
            Ok(file) => file,
            Err(e) => return Err(io(&format!("open {}", path.display()), &e)),
        };
        match file.try_lock() {
            Ok(()) => Ok(Some(Lease { file, path })),
            Err(std::fs::TryLockError::WouldBlock) => Ok(None),
            Err(std::fs::TryLockError::Error(e)) => Err(io(&format!("lock {}", path.display()), &e)),
        }
    }

    /// True while the lock file is still the file this lease locked. `rm -rf index/`
    /// is always safe, and it takes the lock file away from under its holder: the
    /// next process to ask then locks a new file. A holder that finds this false
    /// gives the lease up and asks again, as the reference's does.
    pub fn still_held(&self) -> bool {
        use std::os::unix::fs::MetadataExt;
        let mine = match self.file.metadata() {
            Ok(meta) => meta,
            Err(_) => return false,
        };
        let named = match std::fs::metadata(&self.path) {
            Ok(meta) => meta,
            Err(_) => return false,
        };
        mine.dev() == named.dev() && mine.ino() == named.ino()
    }
}

// ---------------------------------------------------------------------------
// The state file of a repository
// ---------------------------------------------------------------------------

/// An indexed head: the reference's row of the shard's `head` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Head {
    /// Full ref name, such as `refs/heads/main`.
    pub ref_name: String,
    pub commit: Oid,
    /// When the head was last written.
    pub indexed_at: i64,
}

/// The counts `status` prints for a repository at `detailed`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Counts {
    pub blobs: u64,
    pub text_bytes: u64,
    pub symbols: u64,
    pub commits: u64,
    pub skipped_binary: u64,
    pub skipped_oversize: u64,
    pub skipped_not_utf8: u64,
    pub skipped_commits: u64,
}

/// What `state` holds: the heads in tracked order (the default ref first) and the
/// counts.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoState {
    pub heads: Vec<Head>,
    pub counts: Counts,
    /// `max_text_bytes` the index was built with.
    pub max_text_bytes: u64,
}

/// The first line of a state file: this layout's version, and the extraction rules
/// the graphs and history were derived under. A file that starts otherwise is of
/// another version, and its repository counts as not indexed until the next sync.
fn state_magic() -> String {
    format!("exo_tools state 1 rules {}", exo_code::RULES_VERSION)
}

pub fn encode_state(state: &RepoState) -> String {
    let mut out = state_magic();
    out.push('\n');
    out.push_str(&format!("max_text_bytes {}\n", state.max_text_bytes));
    let c = &state.counts;
    out.push_str(&format!(
        "counts {} {} {} {} {} {} {} {}\n",
        c.blobs, c.text_bytes, c.symbols, c.commits, c.skipped_binary, c.skipped_oversize, c.skipped_not_utf8, c.skipped_commits
    ));
    for head in &state.heads {
        out.push_str(&format!("head {} {} {}\n", head.indexed_at, head.commit.to_hex(), head.ref_name));
    }
    out.push_str("end\n");
    out
}

fn number(text: Option<&str>) -> Option<u64> {
    match text {
        Some(text) => text.parse::<u64>().ok(),
        None => None,
    }
}

/// Reads a state file. `None` for anything that is not a whole state file of this
/// version: such a repository is not indexed yet.
pub fn decode_state(text: &str) -> Option<RepoState> {
    let mut lines = text.split('\n');
    if lines.next() != Some(state_magic().as_str()) || !text.ends_with("\nend\n") {
        return None;
    }
    let mut state = RepoState::default();
    let mut ended = false;
    for line in lines {
        if ended {
            if !line.is_empty() {
                return None;
            }
            continue;
        }
        if line == "end" {
            ended = true;
            continue;
        }
        let (word, rest) = line.split_once(' ')?;
        match word {
            "max_text_bytes" => state.max_text_bytes = rest.parse::<u64>().ok()?,
            "counts" => {
                let mut parts = rest.split(' ');
                state.counts = Counts {
                    blobs: number(parts.next())?,
                    text_bytes: number(parts.next())?,
                    symbols: number(parts.next())?,
                    commits: number(parts.next())?,
                    skipped_binary: number(parts.next())?,
                    skipped_oversize: number(parts.next())?,
                    skipped_not_utf8: number(parts.next())?,
                    skipped_commits: number(parts.next())?,
                };
                if parts.next().is_some() {
                    return None;
                }
            }
            "head" => {
                let mut parts = rest.splitn(3, ' ');
                let indexed_at = parts.next()?.parse::<i64>().ok()?;
                let commit = Oid::from_hex(parts.next()?)?;
                let ref_name = parts.next()?;
                if ref_name.is_empty() {
                    return None;
                }
                for head in &state.heads {
                    if head.ref_name == ref_name {
                        return None;
                    }
                }
                state.heads.push(Head { ref_name: ref_name.to_string(), commit, indexed_at });
            }
            _ => return None,
        }
    }
    if ended { Some(state) } else { None }
}

/// The state of a repository's index, or `None` when it has none that can be read.
pub fn read_state(root_dir: &Path, repo_id: &str) -> Option<RepoState> {
    let path = repo_dir(root_dir, repo_id).join("state");
    match std::fs::read_to_string(&path) {
        Ok(text) => decode_state(&text),
        Err(_) => None,
    }
}

pub fn write_state(root_dir: &Path, repo_id: &str, state: &RepoState) -> Result<()> {
    write_replacing(&repo_dir(root_dir, repo_id).join("state"), encode_state(state).as_bytes())
}

/// Picks the head a `Ref` argument names: `None` and `HEAD` are the first tracked
/// ref; otherwise a full name, or a short one such as `main` or `v3.2`.
pub fn find_head(heads: &[Head], wanted: Option<&str>) -> Option<usize> {
    let name = match wanted {
        None | Some("HEAD") => return if heads.is_empty() { None } else { Some(0) },
        Some(name) => name,
    };
    for (i, head) in heads.iter().enumerate() {
        if head.ref_name == name {
            return Some(i);
        }
    }
    for (i, head) in heads.iter().enumerate() {
        for prefix in ["refs/heads/", "refs/tags/", "refs/remotes/", "refs/"] {
            if head.ref_name.strip_prefix(prefix) == Some(name) {
                return Some(i);
            }
        }
    }
    None
}

// ---------------------------------------------------------------------------
// A repository opened for reading
// ---------------------------------------------------------------------------

/// The facts cache, read only: a session never writes the index.
pub struct ReadOnlyCache {
    pub inner: exo_code::CacheDir,
}

impl RecordCache for ReadOnlyCache {
    fn load(&mut self, oid: &Oid) -> Option<Record> {
        self.inner.load(oid)
    }

    fn save(&mut self, _oid: &Oid, _record: &Record) {}
}

/// The history of one tracked ref, with the orders made from it.
pub struct HistoryIndex {
    pub index: exo_history::Index,
    pub lookup: Lookup,
}

/// What a history query borrows of a [`RepoView`]: the index of one ref, and git.
pub struct HistoryParts<'a> {
    pub index: &'a exo_history::Index,
    pub lookup: &'a Lookup,
    pub repo: &'a mut Repo,
    pub repo_id: &'a str,
    pub ref_name: &'a str,
}

/// Everything a read-only query against one repository needs: its mirror, its indexed
/// heads, and (opened on first use, per head) the code index and the history index.
pub struct RepoView {
    pub repo_id: String,
    /// The mirror, with the contents already read kept in memory.
    pub git: RepoSource,
    /// In tracked order; the first is the repository's default ref. Never empty.
    pub heads: Vec<Head>,
    pub counts: Counts,
    pub max_text_bytes: u64,
    dir: PathBuf,
    code: Vec<Option<CodeIndex<FileSource>>>,
    history: Vec<Option<HistoryIndex>>,
}

/// What a file of the index is missing or damaged comes to: the repository is not
/// indexed, and a sync builds the file again.
fn damaged(repo_id: &str, what: &str, why: &str) -> exo_mcp::ToolError {
    not_indexed(&format!(
        "the index of repository {repo_id} cannot be read ({what}: {why}); run `exograph sync` to build it again"
    ))
}

impl RepoView {
    /// Opens the mirror and the index state of a configured repository: `not_found`
    /// when the repository is not in the config; `not_indexed` when it has no mirror,
    /// no index or no indexed head yet.
    pub fn open(root_dir: &Path, config: &Config, repo_id: &str) -> Result<RepoView> {
        if config.repo(repo_id).is_none() {
            return Err(not_found(&format!("no such repository: {repo_id}")));
        }
        let mirror = mirror_path(root_dir, repo_id);
        if !mirror.exists() {
            return Err(not_indexed(&format!("repository {repo_id} has not been fetched yet")));
        }
        let repo = match Repo::open(&mirror) {
            Ok(repo) => repo,
            Err(e) => return Err(git(&e)),
        };
        let state = match read_state(root_dir, repo_id) {
            Some(state) => state,
            None => return Err(not_indexed(&format!("repository {repo_id} has not been indexed yet"))),
        };
        if state.heads.is_empty() {
            return Err(not_indexed(&format!("repository {repo_id} has no indexed ref yet")));
        }
        let mut code = Vec::with_capacity(state.heads.len());
        let mut history = Vec::with_capacity(state.heads.len());
        for _ in &state.heads {
            code.push(None);
            history.push(None);
        }
        Ok(RepoView {
            repo_id: repo_id.to_string(),
            git: RepoSource::new(repo, exo_search::DEFAULT_CACHE_BYTES),
            heads: state.heads,
            counts: state.counts,
            max_text_bytes: state.max_text_bytes,
            dir: repo_dir(root_dir, repo_id),
            code,
            history,
        })
    }

    /// The head a `Ref` argument names; `None` is the default ref. `not_found` when
    /// the ref is not tracked.
    pub fn head(&self, wanted: Option<&str>) -> Result<usize> {
        match find_head(&self.heads, wanted) {
            Some(at) => Ok(at),
            None => Err(not_found(&format!(
                "repository {} does not track ref {}",
                self.repo_id,
                wanted.unwrap_or("HEAD")
            ))),
        }
    }

    fn load_code(&mut self, head: usize) -> Result<()> {
        let (commit, ref_name) = match self.heads.get(head) {
            Some(h) => (h.commit, h.ref_name.clone()),
            None => return Err(internal("no such head")),
        };
        let refs = ref_dir(&self.dir, &ref_name);
        let mut cache = ReadOnlyCache { inner: exo_code::CacheDir::new(&facts_dir(&self.dir)) };
        let options = Options { max_text_bytes: self.max_text_bytes };
        let indexed = match exo_code::index_commit(&mut self.git.repo, &commit, Inputs::default(), &mut cache, &options) {
            Ok(indexed) => indexed,
            Err(exo_code::Error::Git(e)) => return Err(git(&e)),
        };
        let inputs = indexed.indexed.inputs;
        let graph_file = graph_path(&refs, &commit);
        let graph = match std::fs::read(&graph_file) {
            Ok(bytes) => match exo_graph::decode(&bytes) {
                Ok(graph) => graph,
                Err(e) => return Err(damaged(&self.repo_id, "graph", &format!("{e:?}"))),
            },
            Err(e) => return Err(damaged(&self.repo_id, "graph", &e.to_string())),
        };
        let text = match TrigramDir::open(&text_dir(&refs, &commit)) {
            Ok(dir) => match dir.index() {
                Ok(text) => text,
                Err(e) => return Err(damaged(&self.repo_id, "text", &format!("{e:?}"))),
            },
            Err(e) => return Err(damaged(&self.repo_id, "text", &format!("{e:?}"))),
        };
        let index = CodeIndex { repo: self.repo_id.clone(), commit, inputs, graph: Some(graph), text };
        if let Some(slot) = self.code.get_mut(head) {
            *slot = Some(index);
        }
        Ok(())
    }

    /// The code index of one head and the mirror, for a query that reads both.
    pub fn code_parts(&mut self, head: usize) -> Result<(&mut CodeIndex<FileSource>, &mut RepoSource)> {
        let loaded = match self.code.get(head) {
            Some(slot) => slot.is_some(),
            None => return Err(internal("no such head")),
        };
        if !loaded {
            self.load_code(head)?;
        }
        match self.code.get_mut(head) {
            Some(Some(index)) => Ok((index, &mut self.git)),
            _ => Err(internal("the code index of a head did not load")),
        }
    }

    /// The code index of one head.
    pub fn code(&mut self, head: usize) -> Result<&mut CodeIndex<FileSource>> {
        match self.code_parts(head) {
            Ok((index, _)) => Ok(index),
            Err(e) => Err(e),
        }
    }

    /// The graph of one head and the mirror.
    pub fn graph_parts(&mut self, head: usize) -> Result<(&Graph, &Inputs, &mut RepoSource)> {
        let (index, git) = self.code_parts(head)?;
        match &index.graph {
            Some(graph) => Ok((graph, &index.inputs, git)),
            None => Err(internal("the code index has no graph")),
        }
    }

    fn load_history(&mut self, head: usize) -> Result<()> {
        let (commit, ref_name) = match self.heads.get(head) {
            Some(h) => (h.commit, h.ref_name.clone()),
            None => return Err(internal("no such head")),
        };
        let file = history_path(&ref_dir(&self.dir, &ref_name), &commit);
        let index = match std::fs::read(&file) {
            Ok(bytes) => match exo_history::decode(&bytes) {
                Ok(index) => index,
                Err(e) => return Err(damaged(&self.repo_id, "history", &format!("{e:?}"))),
            },
            Err(e) => return Err(damaged(&self.repo_id, "history", &e.to_string())),
        };
        let lookup = Lookup::new(&index);
        if let Some(slot) = self.history.get_mut(head) {
            *slot = Some(HistoryIndex { index, lookup });
        }
        Ok(())
    }

    /// The history index of one head and git, as a history query takes them.
    pub fn history_parts(&mut self, head: usize) -> Result<HistoryParts<'_>> {
        let loaded = match self.history.get(head) {
            Some(slot) => slot.is_some(),
            None => return Err(internal("no such head")),
        };
        if !loaded {
            self.load_history(head)?;
        }
        let ref_name = match self.heads.get(head) {
            Some(h) => h.ref_name.as_str(),
            None => return Err(internal("no such head")),
        };
        match self.history.get(head) {
            Some(Some(history)) => Ok(HistoryParts {
                index: &history.index,
                lookup: &history.lookup,
                repo: &mut self.git.repo,
                repo_id: &self.repo_id,
                ref_name,
            }),
            _ => Err(internal("the history index of a head did not load")),
        }
    }

    /// True when the history index of any tracked ref holds `commit`.
    pub fn commit_indexed(&mut self, commit: &Oid) -> Result<bool> {
        for head in 0..self.heads.len() {
            let parts = self.history_parts(head)?;
            if parts.index.commit_seq(commit).is_some() {
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Committer time of a commit, from git.
    pub fn commit_time(&mut self, commit: &Oid) -> Result<i64> {
        match self.git.repo.commit(commit) {
            Ok(c) => Ok(c.time()),
            Err(e) => Err(git(&e)),
        }
    }
}

/// A content of a repository, bounded: `Ok(None)` when it is larger than `max`.
pub fn read_blob(source: &mut RepoSource, oid: &Oid, max: u64) -> Result<Option<Vec<u8>>> {
    let size = match source.size(oid) {
        Ok(size) => size,
        Err(m) => return Err(internal(&format!("git: {m}"))),
    };
    if size > max {
        return Ok(None);
    }
    match source.read(oid) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(m) => Err(internal(&format!("git: {m}"))),
    }
}

// ---------------------------------------------------------------------------
// The repositories a session has open
// ---------------------------------------------------------------------------

/// What tells an index file that changed from one that did not.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Stamp {
    len: u64,
    modified: Option<std::time::SystemTime>,
}

fn stamp(path: &Path) -> Option<Stamp> {
    match std::fs::metadata(path) {
        Ok(meta) => Some(Stamp { len: meta.len(), modified: meta.modified().ok() }),
        Err(_) => None,
    }
}

struct OpenRepo {
    view: RepoView,
    files: (Option<Stamp>, Option<Stamp>),
    used: u64,
}

/// The most repositories a session keeps open (the reference's `MAX_OPEN`).
pub const MAX_OPEN: usize = 32;

/// The repositories of one session, opened on first use and kept until their state
/// file or their mirror's `HEAD` changes.
#[derive(Default)]
pub struct Views {
    repos: Vec<(String, OpenRepo)>,
    clock: u64,
    /// The edges between repositories, with the default heads they were derived from
    /// (repository id and commit, sorted): `links` derives them again when those move.
    pub xedges: Option<(Vec<(String, Oid)>, Vec<exo_code::XEdge>)>,
}

impl Views {
    pub fn new() -> Views {
        Views::default()
    }

    fn find(&self, repo_id: &str) -> Option<usize> {
        for (i, (id, _)) in self.repos.iter().enumerate() {
            if id == repo_id {
                return Some(i);
            }
        }
        None
    }

    /// The view of a repository, as its index is now.
    pub fn repo(&mut self, root_dir: &Path, config: &Config, repo_id: &str) -> Result<&mut RepoView> {
        self.clock = self.clock.saturating_add(1);
        let files = (
            stamp(&repo_dir(root_dir, repo_id).join("state")),
            stamp(&mirror_path(root_dir, repo_id).join("HEAD")),
        );
        let mut at = self.find(repo_id);
        if let Some(i) = at {
            let current = match self.repos.get(i) {
                Some((_, open)) => open.files == files,
                None => false,
            };
            if !current {
                self.repos.remove(i);
                at = None;
            }
        }
        if at.is_none() {
            let view = RepoView::open(root_dir, config, repo_id)?;
            if self.repos.len() >= MAX_OPEN {
                let mut oldest = 0usize;
                let mut oldest_used = u64::MAX;
                for (i, (_, open)) in self.repos.iter().enumerate() {
                    if open.used < oldest_used {
                        oldest_used = open.used;
                        oldest = i;
                    }
                }
                self.repos.remove(oldest);
            }
            self.repos.push((repo_id.to_string(), OpenRepo { view, files, used: self.clock }));
            at = Some(self.repos.len() - 1);
        }
        let clock = self.clock;
        match at {
            Some(i) => match self.repos.get_mut(i) {
                Some((_, open)) => {
                    open.used = clock;
                    Ok(&mut open.view)
                }
                None => Err(internal("an open repository left the cache")),
            },
            None => Err(internal("an open repository left the cache")),
        }
    }

    pub fn clear(&mut self) {
        self.repos.clear();
        self.xedges = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_state_file_round_trips_and_a_damaged_one_is_no_state() {
        let state = RepoState {
            heads: vec![
                Head {
                    ref_name: "refs/heads/main with space".to_string(),
                    commit: Oid::from_hex("a70eb0895e30dc63b738ec01d29e48dbf32fcd96").unwrap(),
                    indexed_at: 1_700_000_000,
                },
                Head {
                    ref_name: "refs/tags/v1".to_string(),
                    commit: Oid::from_hex("4ad93fc553d17484346a7de9236846e4933aeb83").unwrap(),
                    indexed_at: -5,
                },
            ],
            counts: Counts { blobs: 1, text_bytes: 2, symbols: 3, commits: 4, skipped_binary: 5, skipped_oversize: 6, skipped_not_utf8: 7, skipped_commits: 8 },
            max_text_bytes: 2_097_152,
        };
        let text = encode_state(&state);
        assert_eq!(decode_state(&text), Some(state.clone()));
        for cut in 0..text.len() {
            if let Some(part) = text.get(..cut) {
                assert_eq!(decode_state(part), None, "cut at {cut}");
            }
        }
        assert_eq!(decode_state(&text.replace("head ", "heads ")), None);
        assert_eq!(decode_state(&format!("{text}x")), None);
        assert_eq!(find_head(&state.heads, None), Some(0));
        assert_eq!(find_head(&state.heads, Some("HEAD")), Some(0));
        assert_eq!(find_head(&state.heads, Some("v1")), Some(1));
        assert_eq!(find_head(&state.heads, Some("tags/v1")), Some(1));
        assert_eq!(find_head(&state.heads, Some("main")), None);
        assert_eq!(find_head(&[], None), None);
    }

    #[test]
    fn paths_stay_under_the_root() {
        let root = Path::new("/r");
        assert_eq!(mirror_path(root, "github.com/acme/payments"), Path::new("/r/mirrors/github.com/acme/payments.git"));
        assert_eq!(
            repo_dir(root, "github.com/acme/payments"),
            Path::new("/r/index/rattle-v1/repos/github.com/acme/payments")
        );
        for bad in ["", "a//b", "../x", "a/../b", "a/./b"] {
            assert!(repo_dir(root, bad).starts_with("/r/index/rattle-v1/repos"), "{bad}");
            assert!(!mirror_path(root, bad).exists(), "{bad}");
        }
    }
}
