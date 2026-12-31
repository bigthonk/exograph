//! `sync`: brings the index under a root in line with what its mirrors and vaults
//! hold. The reference's `store::indexer::sync`. With fetching asked for, a missing
//! mirror is cloned and an existing one fetched first. The Cargo binary supplies
//! system git. Without a process adapter only smart HTTP(S) is available.
//!
//! Per repository: the tracked refs are resolved in the mirror; for a ref whose head
//! moved, the files of the new head are read through the facts cache (a content seen
//! before is not read again), the graph is built and written, the trigram index of
//! the ref takes the new contents and drops the old, and the history index is
//! extended from the old head. The state file is written last.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use exo_code::{Inputs, Options, TextClass};
use exo_config::{Config, RepoConfig};
use exo_git::{Oid, Repo};
use exo_json::{ObjectBuilder, Value};
use exo_mcp::ToolError;
use exo_search::RepoSource;

use crate::err::{Result, bare_message, git, internal, not_found, not_indexed};
use crate::store::{self, Counts, Head, Lease, RepoState};

/// What `sync` is asked to do.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SyncOptions {
    /// Only this repository; the vaults are indexed either way.
    pub repo: Option<String>,
    /// Clone missing mirrors and fetch the others first.
    pub fetch: bool,
}

/// How long a transfer may go without a byte before it is given up, as the reference
/// tells git (`http.lowSpeedTime=30`).
const STALL_SECONDS: u64 = 30;

/// How long one connection of a clone or a fetch may take, unless
/// `EXOGRAPH_GIT_TIMEOUT_SECONDS` names another whole number of seconds above zero (the
/// reference's `transfer_limit`).
const TRANSFER_SECONDS: u64 = 3600;

fn transfer_limit() -> std::time::Duration {
    let mut seconds = TRANSFER_SECONDS;
    if let Ok(v) = std::env::var("EXOGRAPH_GIT_TIMEOUT_SECONDS") {
        if let Ok(n) = v.trim().parse::<u64>() {
            if n > 0 {
                seconds = n;
            }
        }
    }
    std::time::Duration::from_secs(seconds)
}

/// Opens connections for clones, fetches and remote checks, with the system trust
/// store, read once.
pub struct Fetcher {
    pub(crate) git: Option<&'static dyn exo_fetch::Git>,
    pub(crate) background: Option<std::sync::Arc<crate::indexer::Background>>,
    store: Option<core::result::Result<exo_trust::TrustStore, String>>,
}

impl Default for Fetcher {
    fn default() -> Fetcher {
        Fetcher::new()
    }
}

impl Fetcher {
    /// A fetcher that reads the trust store when it first connects.
    pub fn new() -> Fetcher {
        Fetcher::with_git(None)
    }

    pub(crate) fn with_git(git: Option<&'static dyn exo_fetch::Git>) -> Fetcher {
        Fetcher {
            git,
            background: None,
            store: None,
        }
    }

    pub(crate) fn stopped(&self) -> bool {
        self.background.as_ref().is_some_and(|b| b.stopped())
    }

    /// A connector for a repository at an https (`secure`) or http URL. Without a system
    /// trust store, https is refused; http goes on with an empty store, so that only a
    /// redirect to https fails (no server can be checked against it).
    pub(crate) fn connector(&mut self, secure: bool) -> Result<exo_smart::NetConnector> {
        if self.store.is_none() {
            let loaded = exo_trust::TrustStore::system();
            self.store = Some(loaded.map_err(|e| e.to_string()));
        }
        let store = match &self.store {
            Some(loaded) => store_for(loaded, secure)?,
            None => exo_trust::TrustStore::default(),
        };
        Ok(exo_smart::NetConnector {
            store,
            timeout: std::time::Duration::from_secs(STALL_SECONDS),
            limit: transfer_limit(),
        })
    }
}

/// The trust store a connection uses, from the system's (`loaded`): refused for https
/// when there is none, empty for http.
pub(crate) fn store_for(
    loaded: &core::result::Result<exo_trust::TrustStore, String>,
    secure: bool,
) -> Result<exo_trust::TrustStore> {
    match loaded {
        Ok(store) => Ok(store.clone()),
        Err(why) => {
            if secure {
                return Err(git_failure(&format!(
                    "no trust store to check https servers with: {why}"
                )));
            }
            Ok(exo_trust::TrustStore::default())
        }
    }
}

/// A clone or fetch failure, worded as the reference's `Error::Git` (`git: ...`, which
/// its report prints as it is).
fn git_failure(message: &str) -> ToolError {
    ToolError::new("internal", &format!("git: {message}"))
}

fn fetch_error(e: &exo_fetch::Error) -> ToolError {
    git_failure(&e.to_string())
}

/// What happened to one tracked ref.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RefSync {
    pub ref_name: String,
    /// The head the index described before; `None` the first time.
    pub old_head: Option<Oid>,
    pub new_head: Oid,
    /// Files at the new head; 0 when the head did not move.
    pub files: u64,
}

impl RefSync {
    pub fn moved(&self) -> bool {
        self.old_head != Some(self.new_head)
    }
}

/// What happened to one repository.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoSync {
    pub repo_id: String,
    pub refs: Vec<RefSync>,
    /// Tracked refs, as the config writes them, that the mirror does not have.
    pub missing_refs: Vec<String>,
    /// The mirror was cloned in this run.
    pub cloned: bool,
    /// The mirror was fetched (or cloned) in this run.
    pub fetched: bool,
    /// Fetching was asked for, but this build cannot fetch from the repository's URL:
    /// the note to print (not part of the report).
    pub unfetched: Option<String>,
    pub new_blobs: u64,
    pub removed_blobs: u64,
    /// Of the added contents, how many are not text, by reason.
    pub skipped_binary: u64,
    pub skipped_oversize: u64,
    pub skipped_not_utf8: u64,
    /// The failure that stopped this repository; the others were still synced.
    pub error: Option<String>,
}

/// What happened to the vaults.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct VaultSync {
    pub notes: u64,
    pub lines: u64,
    pub defects: u64,
    /// Anchors whose drift is not `none`, against the heads this run indexed.
    pub drifted: u64,
    pub skipped_oversize: u64,
    pub skipped_unreadable: u64,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SyncReport {
    pub repos: Vec<RepoSync>,
    pub vault: VaultSync,
    /// Why the index of a repository the config no longer lists could not be deleted
    /// (the reference's `catalog_error`: its catalog pass deletes those).
    pub catalog_error: Option<String>,
}

impl SyncReport {
    /// True when every repository and the vaults were indexed.
    pub fn ok(&self) -> bool {
        for repo in &self.repos {
            if repo.error.is_some() {
                return false;
            }
        }
        self.catalog_error.is_none() && self.vault.error.is_none()
    }

    /// The report as the reference's `sync` prints it.
    pub fn to_json(&self) -> Value {
        let mut repos = Vec::with_capacity(self.repos.len());
        for repo in &self.repos {
            let mut refs = Vec::with_capacity(repo.refs.len());
            for r in &repo.refs {
                refs.push(
                    ObjectBuilder::new()
                        .field("ref", r.ref_name.as_str())
                        .field(
                            "old_head",
                            match &r.old_head {
                                Some(oid) => Value::from(oid.to_hex()),
                                None => Value::Null,
                            },
                        )
                        .field("new_head", r.new_head.to_hex())
                        .field("moved", r.moved())
                        .field("files", r.files)
                        .build(),
                );
            }
            let mut missing = Vec::with_capacity(repo.missing_refs.len());
            for name in &repo.missing_refs {
                missing.push(Value::from(name.as_str()));
            }
            repos.push(
                ObjectBuilder::new()
                    .field("repo", repo.repo_id.as_str())
                    .field("cloned", repo.cloned)
                    .field("fetched", repo.fetched)
                    .field("refs", Value::Array(refs))
                    .field("missing_refs", Value::Array(missing))
                    .field("new_blobs", repo.new_blobs)
                    .field("removed_blobs", repo.removed_blobs)
                    .field(
                        "skipped",
                        ObjectBuilder::new()
                            .field("binary", repo.skipped_binary)
                            .field("oversize", repo.skipped_oversize)
                            .field("not_utf8", repo.skipped_not_utf8)
                            .build(),
                    )
                    .field(
                        "error",
                        match &repo.error {
                            Some(e) => Value::from(e.as_str()),
                            None => Value::Null,
                        },
                    )
                    .build(),
            );
        }
        let mut vault = ObjectBuilder::new()
            .field("notes", self.vault.notes)
            .field("lines", self.vault.lines)
            .field("defects", self.vault.defects)
            .field("drifted", self.vault.drifted)
            .field(
                "skipped",
                ObjectBuilder::new()
                    .field("oversize", self.vault.skipped_oversize)
                    .field("unreadable", self.vault.skipped_unreadable)
                    .build(),
            );
        if let Some(e) = &self.vault.error {
            vault = vault.field("error", e.as_str());
        }
        let mut out = ObjectBuilder::new()
            .field("ok", self.ok())
            .field("repos", Value::Array(repos))
            .field("vault", vault.build());
        if let Some(e) = &self.catalog_error {
            out = out.field("catalog_error", e.as_str());
        }
        out.build()
    }
}

/// Indexes the configured repositories (or the one `options.repo` names) and the
/// vaults. A repository that fails is reported and the rest go on; the error returned
/// is for what stops the whole run: an unknown repository, or the lease (held by a server
/// or another `sync`).
pub fn sync(root_dir: &Path, config: &Config, options: &SyncOptions) -> Result<SyncReport> {
    sync_with(root_dir, config, options, Fetcher::new())
}

pub(crate) fn sync_with(
    root_dir: &Path,
    config: &Config,
    options: &SyncOptions,
    mut fetcher: Fetcher,
) -> Result<SyncReport> {
    // The lease first, as the reference takes it before it looks at what was asked.
    let lease = match Lease::try_acquire(root_dir)? {
        Some(lease) => lease,
        None => return Err(crate::err::refused(&lease_held(config.poll_seconds))),
    };
    if let Some(only) = &options.repo {
        if config.repo(only).is_none() {
            return Err(not_found(&format!("no such repository: {only}")));
        }
    }
    if let Err(reason) = crate::capture::maintain(root_dir, config, true) {
        crate::indexer::log_stderr(reason);
    }
    let mut report = SyncReport::default();
    for repo in &config.repos {
        if let Some(only) = &options.repo {
            if *only != repo.id {
                continue;
            }
        }
        let fetching = if options.fetch {
            Some(&mut fetcher)
        } else {
            None
        };
        report
            .repos
            .push(sync_one(root_dir, config, &lease, repo, fetching));
    }
    report.vault = match sync_vault(root_dir, config) {
        Ok(done) => done,
        Err(e) => VaultSync {
            error: Some(e.message),
            ..VaultSync::default()
        },
    };
    // What the config no longer lists goes, as the reference's catalog pass deletes the
    // shards of unlisted repositories: after the vaults were indexed, and not when that
    // failed (there the pass ends at the failure, before the deletion). A failure of
    // the deletion is the report's `catalog_error`, as there; the next run tries again.
    if report.vault.error.is_none() {
        if let Err(e) = remove_unlisted(root_dir, config, &lease) {
            report.catalog_error = Some(e.message);
        }
    }
    Ok(report)
}

/// What `exograph sync` says when another process holds the lease: the reference's
/// words since it gained `exograph repo` (contract row 105), with this build's lock
/// file. `poll_seconds` is `[fetch] poll_seconds`.
pub fn lease_held(poll_seconds: u64) -> String {
    format!(
        "another exograph process is indexing this root (it holds index/rattle-v1/sync.lock), so nothing was synced here. If that is a running server, there is no need to: it takes up a change of exograph.toml within seconds, or after the sync it is in, and asks the remotes every {poll_seconds} seconds, and the `status` tool says how far each repository is. If it is another `exograph sync`, run this again when that has ended"
    )
}

/// The names a repository's index directory holds: files, then directories.
const REPO_FILES: [&str; 3] = ["state", "remote", "blobs"];
const REPO_DIRS: [&str; 2] = ["facts", "refs"];

/// True when `name` is a file of a repository's index: one of [`REPO_FILES`], or the
/// temporary file one of them is written through (`state.<process id>.tmp`, the id in
/// decimal digits, as [`store::write_replacing`] names it).
pub fn is_repo_file(name: &str) -> bool {
    for file in REPO_FILES {
        if name == file {
            return true;
        }
        let id = match name.strip_prefix(file) {
            Some(rest) => match rest.strip_prefix('.') {
                Some(rest) => match rest.strip_suffix(".tmp") {
                    Some(id) => id,
                    None => continue,
                },
                None => continue,
            },
            None => continue,
        };
        let mut digits = !id.is_empty();
        for byte in id.bytes() {
            if !byte.is_ascii_digit() {
                digits = false;
            }
        }
        if digits {
            return true;
        }
    }
    false
}

/// True when `id` is a configured repository, or the beginning of the id of one: its
/// directory is, or holds, an index that stays.
fn leads_to_listed(config: &Config, id: &str) -> bool {
    for repo in &config.repos {
        if repo.id == id {
            return true;
        }
        if let Some(rest) = repo.id.strip_prefix(id) {
            if rest.starts_with('/') {
                return true;
            }
        }
    }
    false
}

/// What [`remove_unlisted_while`] asks before each thing it deletes: whether this
/// process still is the root's indexer.
pub trait Holding {
    fn check(&mut self) -> Result<()>;
}

impl Holding for &Lease {
    fn check(&mut self) -> Result<()> {
        Lease::check(self)
    }
}

/// What an entry of a directory is, of the entry itself: a link is not followed.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Kind {
    Dir,
    /// A regular file: all the indexer writes besides directories.
    File,
    /// A link, a socket, a device: nothing of an index. Under the name of a file of
    /// an index it says nothing and stays. Inside the `facts` or `refs` of an index
    /// that is deleted it goes with them: the entry itself, not what a link leads to.
    Other,
}

/// What a directory holds, by name: the order things are deleted in does not depend on
/// the file system. `Ok(None)` when the directory is not there.
fn listed_by_name(dir: &Path) -> Result<Option<Vec<(std::ffi::OsString, Kind)>>> {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(None);
            }
            return Err(crate::err::io(&format!("list {}", dir.display()), &e));
        }
    };
    let mut out: Vec<(std::ffi::OsString, Kind)> = Vec::new();
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(e) => return Err(crate::err::io(&format!("list {}", dir.display()), &e)),
        };
        // Of the entry itself: a link to a directory is no directory here, and is not
        // followed.
        let kind = match entry.file_type() {
            Ok(kind) => kind,
            Err(e) => return Err(crate::err::io(&format!("list {}", dir.display()), &e)),
        };
        let kind = if kind.is_dir() {
            Kind::Dir
        } else if kind.is_file() {
            Kind::File
        } else {
            Kind::Other
        };
        out.push((entry.file_name(), kind));
    }
    out.sort();
    Ok(Some(out))
}

/// Deletes the directory `top` of a repository's index (`facts` or `refs`) with all it
/// holds, asking `holding` before each file and each directory.
fn remove_tree<H: Holding>(top: &Path, holding: &mut H) -> Result<()> {
    // Directories to list, and those that were listed and are deleted once what they
    // hold is gone: deepest last.
    let mut pending: Vec<PathBuf> = vec![top.to_path_buf()];
    let mut emptied: Vec<PathBuf> = Vec::new();
    while let Some(dir) = pending.pop() {
        let entries = match listed_by_name(&dir)? {
            Some(entries) => entries,
            None => continue,
        };
        for (name, kind) in entries {
            let path = dir.join(&name);
            if kind == Kind::Dir {
                pending.push(path);
                continue;
            }
            holding.check()?;
            if let Err(e) = std::fs::remove_file(&path) {
                return Err(crate::err::io(&format!("remove {}", path.display()), &e));
            }
        }
        emptied.push(dir);
    }
    let mut at = emptied.len();
    while at > 0 {
        at -= 1;
        holding.check()?;
        if let Err(e) = std::fs::remove_dir(&emptied[at]) {
            return Err(crate::err::io(
                &format!("remove {}", emptied[at].display()),
                &e,
            ));
        }
    }
    Ok(())
}

/// `entries` in the order an index is deleted in: `state` first, which is what says
/// that there is an index, then the directories, then the other files. A reader that
/// still lists the repository then finds no index, and not one whose state names files
/// that are gone. The other files go last because they are what says that the
/// directories beside them are an index's ([`holds_an_index`]): a deletion that is cut
/// short leaves them, and the next one finishes it.
///
/// A `state` with no other file of an index beside it is itself all that says so, and
/// goes after the directories. The indexer writes no such index (`blobs` is written
/// before `state`), so no reader of one of its indexes sees that order.
fn state_first(entries: Vec<(std::ffi::OsString, Kind)>) -> Vec<(std::ffi::OsString, Kind)> {
    let mut beside = false;
    for (name, kind) in &entries {
        if *kind == Kind::File
            && name.as_os_str() != "state"
            && name.to_str().is_some_and(is_repo_file)
        {
            beside = true;
        }
    }
    let mut out = Vec::with_capacity(entries.len());
    for round in 0..3 {
        for (name, kind) in &entries {
            let is_state = beside && *kind == Kind::File && name.as_os_str() == "state";
            let at = if is_state {
                0
            } else if *kind == Kind::Dir {
                1
            } else {
                2
            };
            if at == round {
                out.push((name.clone(), *kind));
            }
        }
    }
    out
}

/// Whether a directory with these entries is the index of a repository: it holds one of
/// the files an index is made of ([`is_repo_file`]), as a regular file. Only then are
/// its `facts` and `refs` an index's directories. In any other directory those two
/// names are segments of an id like any other (`a/refs/x`), and the walk goes on
/// through them. A link or anything else that is no regular file says nothing, whatever
/// its name: the indexer writes none.
fn holds_an_index(entries: &[(std::ffi::OsString, Kind)]) -> bool {
    for (name, kind) in entries {
        if *kind != Kind::File {
            continue;
        }
        if let Some(name) = name.to_str() {
            if is_repo_file(name) {
                return true;
            }
        }
    }
    false
}

/// True when `path` is a symbolic link itself.
fn is_link(path: &Path) -> bool {
    match std::fs::symlink_metadata(path) {
        Ok(meta) => meta.file_type().is_symlink(),
        Err(_) => false,
    }
}

/// Deletes the index of every repository `config` does not list, and returns how many
/// repositories it deleted one of: the reference's `remove_unlisted_shards`. The
/// directories left empty under `repos/` go too. The mirror of an unlisted repository
/// is truth and is not touched.
///
/// Only the process that holds `lease` may call this, and it asks the lease again
/// before each file and each directory it deletes: after `rm -rf index/` what is at a
/// path may be the new holder's. A symbolic link found under `repos/` is not followed,
/// and neither is `repos` when it is one itself: what a link leads to is not this
/// index's to delete, so nothing is deleted then.
pub fn remove_unlisted(root_dir: &Path, config: &Config, lease: &Lease) -> Result<u64> {
    let mut holding = lease;
    remove_unlisted_while(root_dir, config, &mut holding)
}

/// [`remove_unlisted`], with `holding` for the lease.
pub fn remove_unlisted_while<H: Holding>(
    root_dir: &Path,
    config: &Config,
    holding: &mut H,
) -> Result<u64> {
    let base = store::index_dir(root_dir).join("repos");
    let mut removed = 0u64;
    if is_link(&base) {
        return Ok(removed);
    }
    // Directories still to list, each with the id its path spells.
    let mut pending: Vec<(PathBuf, String)> = vec![(base, String::new())];
    let mut subdirs: Vec<PathBuf> = Vec::new();
    while let Some((dir, id)) = pending.pop() {
        let entries = match listed_by_name(&dir)? {
            Some(entries) => entries,
            None => continue,
        };
        // The index of a listed repository is left whole.
        let listed = config.repo(&id).is_some();
        let index = !id.is_empty() && holds_an_index(&entries);
        let mut held = false;
        for (name, kind) in state_first(entries) {
            let path = dir.join(&name);
            let name = match name.into_string() {
                Ok(name) => name,
                // No id is spelt with it, so it is nobody's index.
                Err(_) => continue,
            };
            let child = if id.is_empty() {
                name.clone()
            } else {
                format!("{id}/{name}")
            };
            if kind == Kind::Dir {
                let own = index && REPO_DIRS.contains(&name.as_str());
                if own && listed {
                    continue;
                }
                if own && !leads_to_listed(config, &child) {
                    remove_tree(&path, holding)?;
                    held = true;
                    continue;
                }
                subdirs.push(path.clone());
                pending.push((path, child));
                continue;
            }
            // Only a regular file is one of an index's: a link with such a name stays.
            if kind != Kind::File || id.is_empty() || listed || !is_repo_file(&name) {
                continue;
            }
            holding.check()?;
            if let Err(e) = std::fs::remove_file(&path) {
                return Err(crate::err::io(&format!("remove {}", path.display()), &e));
            }
            held = true;
        }
        if held {
            removed = removed.saturating_add(1);
        }
    }
    // Deepest first. Removing a directory that still holds something fails, and that
    // failure is the check: such a directory stays.
    subdirs.sort();
    let mut at = subdirs.len();
    while at > 0 {
        at -= 1;
        holding.check()?;
        let _ = std::fs::remove_dir(&subdirs[at]);
    }
    Ok(removed)
}

/// Syncs one repository under the lease, fetching through `fetcher` when one is given,
/// and records for `status` what the run learnt of its remote
/// ([`crate::remote::record_sync`]). A failure is the repository's `error`. One that
/// ends when the fetcher's server stops is not recorded: the stop may have cancelled
/// the transfer, which says nothing about the remote, as in [`crate::remote::poll`].
/// The next server's first pass meets again whatever else was wrong.
pub fn sync_one(
    root_dir: &Path,
    config: &Config,
    _lease: &Lease,
    repo: &RepoConfig,
    fetcher: Option<&mut Fetcher>,
) -> RepoSync {
    let mut asked_at: Option<i64> = None;
    let (outcome, stopped) = match fetcher {
        Some(fetcher) => {
            let outcome = sync_repo(root_dir, config, repo, Some(&mut *fetcher), &mut asked_at);
            (outcome, fetcher.stopped())
        }
        None => (
            sync_repo(root_dir, config, repo, None, &mut asked_at),
            false,
        ),
    };
    let done = match outcome {
        Ok(done) => done,
        Err(e) => RepoSync {
            repo_id: repo.id.clone(),
            error: Some(e.message),
            ..RepoSync::default()
        },
    };
    if done.error.is_none() || !stopped {
        crate::remote::record_sync(root_dir, &repo.url, &done, asked_at, store::now_unix());
    }
    done
}

/// Indexes the vaults: the index and the stamp of the files it was built from.
pub fn sync_vault(root_dir: &Path, config: &Config) -> Result<VaultSync> {
    // Stamp first so that sessions can detect changes during the load. This
    // is a metadata comparison, not an atomic snapshot of the file system.
    let look = crate::notes::look(root_dir);
    let mut files = crate::notes::Files::found(root_dir, &look);
    let loaded = crate::notes::load(root_dir, config)?;
    let index = &loaded.index;
    files.take_notes(root_dir, &look, index);
    let mut out = VaultSync {
        notes: index.notes().len() as u64,
        ..VaultSync::default()
    };
    for obs in index.obs() {
        out.lines = out.lines.saturating_add(1);
        if obs.provenance == 0 || !obs.has_evidence {
            out.defects = out.defects.saturating_add(1);
        }
    }
    out.skipped_oversize = index.oversize().len() as u64;
    for vault in index.vaults() {
        out.skipped_unreadable = out
            .skipped_unreadable
            .saturating_add(vault.unreadable)
            .saturating_add(vault.skipped);
    }
    // The repositories were indexed before the vaults, so the heads are this run's.
    let tables = index.tables();
    let mut targets = Vec::with_capacity(tables.links.len());
    for link in &tables.links {
        targets.push(exo_notes::drift::Target::of_row(link));
    }
    let mut views = store::Views::new();
    let mut cache = crate::drift::DriftCache::new();
    let mut engine = crate::drift::DriftEngine::new(root_dir, config, &mut views, &mut cache);
    out.drifted = crate::drift::drifted(&mut engine, &targets);
    let bytes = exo_notes::codec::encode(index);
    // The stamp goes away first and comes back last, and names the index it is for: a
    // process that lost the lease with `index/` may still be writing the same two files.
    let _ = std::fs::remove_file(store::vault_stamp_path(root_dir));
    store::write_replacing(&store::vault_index_path(root_dir), &bytes)?;
    store::write_replacing(
        &store::vault_stamp_path(root_dir),
        files.stored_with(&bytes).as_bytes(),
    )?;
    Ok(out)
}

fn read_blob_set(dir: &Path) -> BTreeSet<Oid> {
    let mut out = BTreeSet::new();
    if let Ok(text) = std::fs::read_to_string(dir.join("blobs")) {
        for line in text.lines() {
            if let Some(oid) = Oid::from_hex(line) {
                out.insert(oid);
            }
        }
    }
    out
}

fn write_blob_set(dir: &Path, blobs: &BTreeSet<Oid>) -> Result<()> {
    let mut text = String::with_capacity(blobs.len().saturating_mul(41));
    for oid in blobs {
        text.push_str(&oid.to_hex());
        text.push('\n');
    }
    store::write_replacing(&dir.join("blobs"), text.as_bytes())
}

/// The inputs of a commit, and how many of its paths are not UTF-8.
fn inputs_of(
    source: &mut RepoSource,
    commit: &Oid,
    cache: &mut exo_code::CacheDir,
    options: &Options,
) -> Result<(Inputs, u64)> {
    match exo_code::index_commit(&mut source.repo, commit, Inputs::default(), cache, options) {
        Ok(indexed) => Ok((indexed.indexed.inputs, indexed.skipped_non_utf8)),
        Err(exo_code::Error::Git(e)) => Err(git(&e)),
    }
}

fn history_error(e: &exo_history::Error) -> ToolError {
    crate::err::history(e)
}

/// Removes the files of a ref directory that belong to another commit than `keep`.
fn sweep_ref_dir(dir: &Path, keep: &Oid) {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    let hex = keep.to_hex();
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => continue,
        };
        let name = entry.file_name().to_string_lossy().into_owned();
        let mut stale = false;
        for prefix in ["graph-", "history-", "text-"] {
            if let Some(rest) = name.strip_prefix(prefix) {
                stale = rest != hex;
            }
        }
        if stale {
            let path = entry.path();
            if path.is_dir() {
                let _ = std::fs::remove_dir_all(&path);
            } else {
                let _ = std::fs::remove_file(&path);
            }
        }
    }
}

/// Copies the files of `from` (no directories) into `to`, which is made open to its
/// owner only, as the copies are. Best effort: what cannot be copied is left out, and
/// the caller copes with a partial copy.
fn copy_flat_dir(from: &Path, to: &Path) {
    let entries = match std::fs::read_dir(from) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    if exo_write::fsio::create_private_dir_all(to).is_err() {
        return;
    }
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => continue,
        };
        let path = entry.path();
        if path.is_file() {
            let _ = store::copy_private(&path, &to.join(entry.file_name()));
        }
    }
}

/// Clones or fetches the mirror of `repo`, as the reference's `sync_repo_once` does
/// with fetching: a missing mirror is cloned (with the tracked refs outside branches,
/// tags and notes), an existing one fetched. A URL this build cannot fetch from leaves
/// the mirror as it is, with a note in the report.
fn fetch_mirror(
    root_dir: &Path,
    repo: &RepoConfig,
    mirror: &Path,
    fetcher: &mut Fetcher,
    report: &mut RepoSync,
) -> Result<()> {
    let url = repo.clone_url(root_dir);
    if let Some(git) = fetcher.git {
        let stopped = || fetcher.stopped();
        let signal: Option<&dyn Fn() -> bool> = if fetcher.background.is_some() {
            Some(&stopped)
        } else {
            None
        };
        report.cloned = exo_fetch::sync_with_git(mirror, &url, &repo.refs, git, signal)
            .map_err(|e| fetch_error(&e))?;
        report.fetched = true;
        return Ok(());
    }
    let secure = match exo_smart::parse_url(&url) {
        Ok(parsed) => parsed.secure,
        Err(exo_smart::FetchError::Unsupported(why)) => {
            if !mirror.join("HEAD").exists() {
                return Err(not_indexed(&format!(
                    "repository {} has no mirror yet, and {why}",
                    repo.id
                )));
            }
            report.unfetched = Some(format!(
                "{}: {why}; its mirror was indexed as it is on disk",
                repo.id
            ));
            return Ok(());
        }
        Err(e) => return Err(git_failure(&e.to_string())),
    };
    let options = exo_fetch::Options::DEFAULT;
    let cloned = match exo_fetch::ensure(
        mirror,
        &url,
        fetcher.connector(secure)?,
        &repo.refs,
        &options,
    ) {
        Ok(c) => c,
        Err(e) => return Err(fetch_error(&e)),
    };
    if !cloned {
        if let Err(e) = exo_fetch::fetch(
            mirror,
            &url,
            fetcher.connector(secure)?,
            &repo.refs,
            &options,
        ) {
            return Err(fetch_error(&e));
        }
    }
    report.cloned = cloned;
    report.fetched = true;
    Ok(())
}

fn sync_repo(
    root_dir: &Path,
    config: &Config,
    repo: &RepoConfig,
    fetcher: Option<&mut Fetcher>,
    asked_at: &mut Option<i64>,
) -> Result<RepoSync> {
    let mut report = RepoSync {
        repo_id: repo.id.clone(),
        ..RepoSync::default()
    };
    let mirror = store::mirror_path(root_dir, &repo.id);
    if let Some(fetcher) = fetcher {
        fetch_mirror(root_dir, repo, &mirror, fetcher, &mut report)?;
        if report.fetched {
            // When the remote answered: indexing what it sent can take long.
            *asked_at = Some(store::now_unix());
        }
    }
    if !mirror.join("HEAD").exists() {
        return Err(not_indexed(&format!(
            "repository {} has no mirror yet; sync it with fetching enabled",
            repo.id
        )));
    }
    let git_repo = match Repo::open(&mirror) {
        Ok(repo) => repo,
        Err(e) => return Err(git(&e)),
    };
    let mut source = RepoSource::new(git_repo, exo_search::DEFAULT_CACHE_BYTES);

    // Tracked refs, in config order, each resolved to a full name and a commit.
    let mut targets: Vec<(String, Oid)> = Vec::new();
    for name in &repo.refs {
        match source.repo.resolve_ref(name) {
            Ok((full, commit)) => {
                let mut known = false;
                for (have, _) in &targets {
                    if *have == full {
                        known = true;
                    }
                }
                if !known {
                    targets.push((full, commit));
                }
            }
            Err(exo_git::Error::NotFound(_)) => report.missing_refs.push(name.clone()),
            Err(e) => return Err(git(&e)),
        }
    }

    let dir = store::repo_dir(root_dir, &repo.id);
    // An index built with another size limit is built again, and reported as new.
    let mut rebuilt = false;
    let old = match store::read_state(root_dir, &repo.id) {
        Some(state) => {
            if state.max_text_bytes == config.max_text_bytes {
                state
            } else {
                rebuilt = true;
                RepoState::default()
            }
        }
        None => RepoState::default(),
    };

    // Is anything to do? A ref moved, came or went, the order changed, or a file a
    // head names is gone.
    // An index of another size limit is replaced also when no tracked ref is left to
    // index: it is not this config's.
    let mut changed = rebuilt || old.heads.len() != targets.len();
    for (at, (name, commit)) in targets.iter().enumerate() {
        match old.heads.get(at) {
            Some(head) => {
                if head.ref_name != *name || head.commit != *commit {
                    changed = true;
                }
            }
            None => changed = true,
        }
        let refs = store::ref_dir(&dir, name);
        if !store::graph_path(&refs, commit).exists()
            || !store::history_path(&refs, commit).exists()
            || !store::text_dir(&refs, commit).exists()
        {
            changed = true;
        }
    }
    if !changed {
        for (name, commit) in &targets {
            report.refs.push(RefSync {
                ref_name: name.clone(),
                old_head: Some(*commit),
                new_head: *commit,
                files: 0,
            });
        }
        return Ok(report);
    }

    let options = Options {
        max_text_bytes: config.max_text_bytes,
    };
    let mut cache = exo_code::CacheDir::new(&store::facts_dir(&dir));
    let now = store::now_unix();
    let old_blobs = if rebuilt {
        BTreeSet::new()
    } else {
        read_blob_set(&dir)
    };
    let mut blobs: BTreeSet<Oid> = BTreeSet::new();
    let mut commits: BTreeSet<Oid> = BTreeSet::new();
    let mut counts = Counts::default();
    let mut heads: Vec<Head> = Vec::with_capacity(targets.len());

    for (name, commit) in &targets {
        let mut old_head: Option<Oid> = None;
        let mut indexed_at = now;
        for head in &old.heads {
            if head.ref_name == *name {
                old_head = Some(head.commit);
                if head.commit == *commit {
                    indexed_at = head.indexed_at;
                }
            }
        }
        let refs = store::ref_dir(&dir, name);
        let graph_file = store::graph_path(&refs, commit);
        let history_file = store::history_path(&refs, commit);
        let moved = old_head != Some(*commit);
        let (inputs, odd_paths) = inputs_of(&mut source, commit, &mut cache, &options)?;
        if heads.is_empty() {
            // As the reference counts them: with the contents that are not UTF-8.
            counts.skipped_not_utf8 = counts.skipped_not_utf8.saturating_add(odd_paths);
        }

        // Counts and the set of contents, over every tracked tree.
        for (at, oid) in inputs.oids.iter().enumerate() {
            if !blobs.insert(*oid) {
                continue;
            }
            let fresh = !old_blobs.contains(oid);
            if fresh {
                report.new_blobs = report.new_blobs.saturating_add(1);
            }
            counts.blobs = counts.blobs.saturating_add(1);
            if let Some(meta) = inputs.metas.get(at) {
                match meta.class {
                    TextClass::Text => {
                        counts.text_bytes = counts.text_bytes.saturating_add(meta.size)
                    }
                    TextClass::Binary => {
                        counts.skipped_binary = counts.skipped_binary.saturating_add(1);
                        if fresh {
                            report.skipped_binary = report.skipped_binary.saturating_add(1);
                        }
                    }
                    TextClass::Oversize => {
                        counts.skipped_oversize = counts.skipped_oversize.saturating_add(1);
                        if fresh {
                            report.skipped_oversize = report.skipped_oversize.saturating_add(1);
                        }
                    }
                    TextClass::NotUtf8 => {
                        counts.skipped_not_utf8 = counts.skipped_not_utf8.saturating_add(1);
                        if fresh {
                            report.skipped_not_utf8 = report.skipped_not_utf8.saturating_add(1);
                        }
                    }
                    TextClass::Unreadable => {}
                }
            }
            if let Some(facts) = inputs.facts.get(at) {
                counts.symbols = counts.symbols.saturating_add(facts.syms.len() as u64);
            }
        }

        if moved || !graph_file.exists() {
            let graph = match exo_code::build(&inputs) {
                Ok(graph) => graph,
                Err(e) => return Err(internal(&format!("build the graph of {name}: {e:?}"))),
            };
            store::write_replacing(&graph_file, &exo_graph::encode(&graph))?;
        }
        // The text index of the head: a copy of the old head's, which then takes the
        // new contents and drops the ones that went. The old head's stays as it is
        // until the state file names the new head.
        let text = store::text_dir(&refs, commit);
        if moved && !text.exists() {
            if let Some(old_commit) = old_head {
                copy_flat_dir(&store::text_dir(&refs, &old_commit), &text);
            }
        }
        if let Err(e) = exo_search::sync_text_dir(&text, &inputs, &mut source, 8) {
            // A copy that cannot be continued is dropped and the index built whole.
            let _ = std::fs::remove_dir_all(&text);
            if let Err(again) = exo_search::sync_text_dir(&text, &inputs, &mut source, 8) {
                return Err(internal(&format!(
                    "the text index of {name}: {e}; and built anew: {again}"
                )));
            }
        }

        // History: the old index of the ref, extended; built when there is none, or none
        // with this size limit.
        let history = if history_file.exists() {
            match std::fs::read(&history_file) {
                Ok(bytes) => match exo_history::decode(&bytes) {
                    Ok(index) if index.max_text_bytes == config.max_text_bytes => Some(index),
                    _ => None,
                },
                Err(_) => None,
            }
        } else {
            None
        };
        let history = match history {
            Some(index) => index,
            None => {
                let previous = match old_head {
                    Some(old_commit) => {
                        match std::fs::read(store::history_path(&refs, &old_commit)) {
                            Ok(bytes) => exo_history::decode(&bytes).ok(),
                            Err(_) => None,
                        }
                    }
                    None => None,
                };
                let mut git_source = exo_history::RepoSource::new(&mut source.repo);
                let mut extractor = exo_history::SyntaxExtractor;
                let built = match previous {
                    Some(index) => {
                        if index.max_text_bytes == config.max_text_bytes {
                            exo_history::extend(index, &mut git_source, &mut extractor, commit)
                        } else {
                            exo_history::build(
                                &mut git_source,
                                &mut extractor,
                                commit,
                                config.max_text_bytes,
                            )
                        }
                    }
                    None => exo_history::build(
                        &mut git_source,
                        &mut extractor,
                        commit,
                        config.max_text_bytes,
                    ),
                };
                let index = match built {
                    Ok((index, _)) => index,
                    Err(e) => return Err(history_error(&e)),
                };
                let bytes = match exo_history::encode(&index) {
                    Ok(bytes) => bytes,
                    Err(e) => {
                        return Err(internal(&format!("encode the history of {name}: {e:?}")));
                    }
                };
                store::write_replacing(&history_file, &bytes)?;
                index
            }
        };
        for row in &history.commits {
            commits.insert(row.oid);
        }
        counts.skipped_commits = counts
            .skipped_commits
            .saturating_add(history.skipped.len() as u64);

        heads.push(Head {
            ref_name: name.clone(),
            commit: *commit,
            indexed_at,
        });
        report.refs.push(RefSync {
            ref_name: name.clone(),
            old_head,
            new_head: *commit,
            files: if moved { inputs.files.len() as u64 } else { 0 },
        });
    }
    counts.commits = commits.len() as u64;
    for oid in &old_blobs {
        if !blobs.contains(oid) {
            report.removed_blobs = report.removed_blobs.saturating_add(1);
        }
    }

    write_blob_set(&dir, &blobs)?;
    let state = RepoState {
        heads,
        counts,
        max_text_bytes: config.max_text_bytes,
    };
    store::write_state(root_dir, &repo.id, &state)?;

    // What no head names any more.
    let mut kept: Vec<PathBuf> = Vec::with_capacity(targets.len());
    for (name, commit) in &targets {
        let refs = store::ref_dir(&dir, name);
        sweep_ref_dir(&refs, commit);
        kept.push(refs);
    }
    if let Ok(entries) = std::fs::read_dir(dir.join("refs")) {
        for entry in entries {
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => continue,
            };
            let path = entry.path();
            if !kept.contains(&path) {
                let _ = std::fs::remove_dir_all(&path);
            }
        }
    }
    Ok(report)
}

/// The message of a failure, for a caller that prints it.
pub fn failure_text(error: &ToolError) -> String {
    bare_message(error).to_string()
}

/// The root a command uses without `--root` (`exo_config::init::default_root`).
pub fn default_root() -> Option<PathBuf> {
    exo_config::init::default_root()
}
