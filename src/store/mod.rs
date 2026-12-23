//! `store`: the config, the layout of a root on disk, the two kinds of index file, the
//! indexer lease, the indexing pipeline that calls every other module, and the new root
//! and default root of `exograph init` ([`init`]).
//!
//! Contract sections 1 and 2. Everything under `index/` is derived and disposable.

pub mod config;
pub mod db;
pub mod edit;
pub mod indexer;
pub mod init;
pub mod testkit;

use std::fs::{File, OpenOptions, TryLockError};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

pub use config::{AgentConfig, Config, PersonConfig, RepoConfig, SCHEMA_VERSION, repo_id_from_url};
pub use db::{
    Catalog, Head, NewBlob, Shard, begin_write, blob_id, blob_oid, catalog_repo_id, find_head,
    heads, insert_blob, meta_count, meta_get, meta_set, set_vault_stats, vault_stats,
};
pub use indexer::{
    Polled, RefSync, RepoSync, SyncOptions, SyncReport, poll_remotes, poll_remotes_except,
    sync_all, sync_catalog, sync_repo, sync_vault,
};

use crate::access::{IdentityKind, VaultId, VaultKind};
use crate::error::{Error, Result};
use crate::git::Mirror;

/// True when `path` is a directory itself: not a symbolic link (to a directory or
/// anything else), not a file, and there. What a vault's directory and its kind's
/// directory under `vaults/` must be for a read, a write or the indexer to use them.
pub(crate) fn is_plain_dir(path: &Path) -> bool {
    std::fs::symlink_metadata(path).is_ok_and(|meta| meta.is_dir())
}

/// A root on disk (contract section 1): one data owner's config, vault, mirrors and index.
#[derive(Clone, Debug)]
pub struct Root {
    dir: PathBuf,
    /// The parsed `exograph.toml`, as it was when the root was opened. Its `[[repo]]`
    /// list follows the file from then on ([`Root::refresh_repos`]); the other tables
    /// stay as they were.
    pub config: Config,
    /// What this process last made of `exograph.toml`; shared by every clone, so that
    /// a server's sessions and its indexer thread follow one list.
    followed: Arc<Mutex<Followed>>,
    /// Why the `exograph.toml` on disk is not in force, when it is not, as of this
    /// clone's last [`Root::refresh_repos`].
    config_refused: Option<String>,
    /// See [`Root::config_is_current`].
    config_current: bool,
    /// Set by [`Root::for_vault`]: the vault the single-vault paths name instead of
    /// the default one.
    vault: Option<(VaultId, PathBuf)>,
    /// Whether this opening of the root still starts writes; shared by every clone.
    writes: Arc<WriteGate>,
}

/// The `[[repo]]` list in force for one opened [`Root`] and its clones.
#[derive(Debug)]
struct Followed {
    /// The text of the last `exograph.toml` that was good.
    text: String,
    /// Its `[[repo]]` tables.
    repos: Vec<RepoConfig>,
    /// The file on disk, when it is not that one and cannot be used.
    refused: Option<RefusedConfig>,
    /// Whether the last look found the file to be that one: neither refused nor in the
    /// middle of a change.
    current: bool,
}

/// An `exograph.toml` that was read after the root was opened and is not used.
#[derive(Debug)]
struct RefusedConfig {
    /// What the file held; `None` when it could not be read.
    text: Option<String>,
    /// What is wrong with it, on one line.
    why: String,
}

/// How the `[[repo]]` list of a [`Root`] changed in one [`Root::refresh_repos`].
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RepoChanges {
    /// Ids listed now that were not before, and ids whose URL or refs changed.
    pub changed: Vec<String>,
    /// Ids no longer listed.
    pub removed: Vec<String>,
}

/// How long [`Root::refresh_repos`] waits before it reads a changed file once more, to
/// see that nobody is in the middle of writing it.
pub(crate) const CONFIG_SETTLE: Duration = Duration::from_millis(50);

impl Followed {
    /// Reads the file again. See [`Root::refresh_repos`].
    fn look(&mut self, root: &Root) {
        self.look_with(root, || Config::read(root.dir()));
    }

    /// [`Followed::look`], with `file` for the reads.
    fn look_with(&mut self, root: &Root, mut file: impl FnMut() -> Result<String>) {
        let mut read = file();
        if let Ok(text) = &read {
            if *text == self.text {
                // The file in force: as it was, or put back after a bad edit.
                self.refused = None;
                self.current = true;
                return;
            }
            self.current = false;
            if self.refused.as_ref().and_then(|r| r.text.as_ref()) == Some(text) {
                return;
            }
            std::thread::sleep(CONFIG_SETTLE);
            let again = file();
            if again.as_ref().is_ok_and(|now| now != text) {
                if again.is_ok_and(|now| now == self.text) {
                    self.refused = None;
                    self.current = true;
                }
                return;
            }
            read = again;
        }
        let text = read.as_ref().ok().cloned();
        match read.and_then(|text| Ok((Config::parse(&text)?, text))) {
            Ok((config, text)) => {
                *self = Followed {
                    text,
                    repos: config.repos,
                    refused: None,
                    current: true,
                };
            }
            Err(e) => {
                let why = one_line(&crate::mcp::without_root_paths(root, e).to_string());
                self.refused = Some(RefusedConfig { text, why });
                self.current = false;
            }
        }
    }
}

/// Whether the writes of one opened [`Root`] (and its clones) may still start, and how
/// many are under way. A closing server closes it once it stops waiting for its tool
/// calls: a write that takes the root's write lock after that refuses before it
/// writes anything, and one already under way is waited for, so the process never
/// exits in the middle of a write.
#[derive(Debug, Default)]
pub struct WriteGate {
    /// (closed, writes under way)
    state: Mutex<(bool, usize)>,
    changed: Condvar,
}

/// One write under way, from just before its first byte to its end. Dropping it ends
/// the write.
#[derive(Debug)]
pub struct WriteTurn {
    gate: Arc<WriteGate>,
}

impl WriteGate {
    fn state(&self) -> MutexGuard<'_, (bool, usize)> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Starts a write, which holds the root's write lock and has written nothing yet:
    /// `None` once the gate is closed.
    pub fn enter(self: &Arc<Self>) -> Option<WriteTurn> {
        let mut state = self.state();
        if state.0 {
            return None;
        }
        state.1 += 1;
        Some(WriteTurn { gate: self.clone() })
    }

    /// Closes the gate, so that no write starts any more, and waits up to `within` for
    /// the writes under way to end. Returns how many are still under way.
    pub fn close(&self, within: Duration) -> usize {
        let deadline = Instant::now() + within;
        let mut state = self.state();
        state.0 = true;
        while state.1 > 0 {
            let now = Instant::now();
            if now >= deadline {
                break;
            }
            state = self
                .changed
                .wait_timeout(state, deadline - now)
                .map(|(guard, _)| guard)
                .unwrap_or_else(|poisoned| poisoned.into_inner().0);
        }
        state.1
    }

    /// True once [`WriteGate::close`] was called.
    pub fn is_closed(&self) -> bool {
        self.state().0
    }
}

impl Drop for WriteTurn {
    fn drop(&mut self) {
        let mut state = self.gate.state();
        state.1 = state.1.saturating_sub(1);
        self.gate.changed.notify_all();
    }
}

impl Root {
    /// Opens the root at `dir` by reading its `exograph.toml`. Creates nothing.
    pub fn open(dir: impl AsRef<Path>) -> Result<Root> {
        let dir = dir.as_ref();
        let dir = std::path::absolute(dir)
            .map_err(|e| Error::io(format!("resolve {}", dir.display()), e))?;
        let text = Config::read(&dir)?;
        let config = Config::parse(&text)?;
        let followed = Arc::new(Mutex::new(Followed {
            text,
            repos: config.repos.clone(),
            refused: None,
            current: true,
        }));
        Ok(Root {
            dir,
            config,
            followed,
            config_refused: None,
            config_current: true,
            vault: None,
            writes: Arc::default(),
        })
    }

    /// Reads `exograph.toml` again and, when it changed and parses, puts its `[[repo]]`
    /// list in force for this root and its clones, each of which takes it over at its
    /// own next call; returns how the list of this one changed. Every other setting
    /// stays as it was when the root was opened: a session's identity is fixed at
    /// start, and the poller's pace and the index's limits belong to the running
    /// process.
    ///
    /// A file that cannot be read or does not parse changes nothing: the list in force
    /// stays, and [`Root::config_refused`] says why until the file is good again.
    ///
    /// The file is read whole and compared, so a change that keeps its size and time is
    /// seen. An editor may empty a file before it writes it, and half a config can
    /// parse with repositories missing; so a changed file counts only when a second
    /// read, a moment later, finds the same. Blocks for that moment, so it is not for
    /// an async thread.
    pub fn refresh_repos(&mut self) -> RepoChanges {
        let followed = self.followed.clone();
        let now = {
            let mut followed = followed
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            followed.look(self);
            self.config_refused = followed.refused.as_ref().map(|r| r.why.clone());
            self.config_current = followed.current;
            if followed.repos == self.config.repos {
                return RepoChanges::default();
            }
            followed.repos.clone()
        };
        let before = std::mem::replace(&mut self.config.repos, now);
        let now = &self.config.repos;
        RepoChanges {
            changed: now
                .iter()
                .filter(|repo| !before.contains(repo))
                .map(|repo| repo.id.clone())
                .collect(),
            removed: before
                .iter()
                .filter(|old| now.iter().all(|repo| repo.id != old.id))
                .map(|old| old.id.clone())
                .collect(),
        }
    }

    /// Why the `exograph.toml` on disk is not in force, as the last
    /// [`Root::refresh_repos`] found it. `None` when it is.
    pub fn config_refused(&self) -> Option<&str> {
        self.config_refused.as_deref()
    }

    /// Whether the last [`Root::refresh_repos`] found the list in force to be that of the
    /// file on disk. False while the file is bad or being changed: another process may
    /// have seen a newer list then, and index by it.
    pub fn config_is_current(&self) -> bool {
        self.config_current
    }

    /// Takes the people and agents of `config`, which was read from this root's
    /// `exograph.toml` for the request at hand (contract 7.4). That file was good, so
    /// nothing refused is reported for the request.
    pub fn use_identities(&mut self, config: &Config) {
        self.config.people = config.people.clone();
        self.config.agents = config.agents.clone();
        self.config_refused = None;
    }

    /// Whether writes through this root, and its clones, may still start.
    pub fn writes(&self) -> &Arc<WriteGate> {
        &self.writes
    }

    /// The root directory, absolute.
    pub fn dir(&self) -> &Path {
        &self.dir
    }

    /// `<root>/exograph.toml`.
    pub fn config_path(&self) -> PathBuf {
        self.dir.join("exograph.toml")
    }

    /// The vault the single-vault code paths read and write: `<root>/vaults/org`, or,
    /// for a root narrowed by [`Root::for_vault`], that vault.
    pub fn vault_dir(&self) -> PathBuf {
        match &self.vault {
            Some((_, dir)) => dir.clone(),
            None => self.vaults_dir().join("org"),
        }
    }

    /// The id of the vault at [`Root::vault_dir`]: `org` (contract 7.2), or the vault
    /// of [`Root::for_vault`].
    pub fn vault_id(&self) -> VaultId {
        match &self.vault {
            Some((id, _)) => id.clone(),
            None => VaultId::org(),
        }
    }

    /// This root with its single-vault paths ([`Root::vault_dir`], [`Root::vault_id`],
    /// [`Root::authors_dir`], [`Root::writes_dir`]) set to `vault`, so that the code
    /// that reads or writes one vault can be pointed at any of them. `None` when the
    /// vault's directory is on disk under another spelling ([`Root::vault_dir_of`]).
    pub fn for_vault(&self, vault: &VaultId) -> Option<Root> {
        let dir = self.vault_dir_of(vault)?;
        Some(Root {
            dir: self.dir.clone(),
            config: self.config.clone(),
            followed: self.followed.clone(),
            config_refused: self.config_refused.clone(),
            config_current: self.config_current,
            vault: Some((vault.clone(), dir)),
            writes: self.writes.clone(),
        })
    }

    /// The directory of the vault whose id is `text`, as the catalog stores it. `None`
    /// for text that names no vault of this root.
    pub fn vault_dir_named(&self, text: &str) -> Option<PathBuf> {
        self.vault_dir_of(&VaultId::parse(text).ok()?)
    }

    /// Every vault the root holds on disk, by id in text order (contract 7.2), with its
    /// directory, and the number of entries under `vaults/` that are not a vault (a
    /// file, a symbolic link, a name that breaks the name rule).
    ///
    /// `vaults/org` when it is a directory, and each directory `vaults/<kind>/<name>`
    /// of the three other kinds. A vault directory that is a symbolic link is not
    /// followed ([`is_plain_dir`], the test [`Root::checked_vault_dir`] makes too).
    pub fn vaults_on_disk(&self) -> (Vec<(VaultId, PathBuf)>, u64) {
        let base = self.vaults_dir();
        let mut found = Vec::new();
        let mut skipped = 0;
        let org = base.join("org");
        if is_plain_dir(&org) {
            found.push((VaultId::org(), org));
        }
        for kind in [VaultKind::Team, VaultKind::Person, VaultKind::Agent] {
            let dir = base.join(kind.as_str());
            // One that cannot be listed or entered is counted by `unlistable_kinds`.
            let Ok(entries) = crate::util::read_dir_entered(&dir) else {
                continue;
            };
            for entry in entries.flatten() {
                let path = entry.path();
                let name = entry.file_name();
                let Some(name) = name.to_str() else {
                    skipped += 1;
                    continue;
                };
                if name.starts_with('.') {
                    continue;
                }
                match VaultId::new(kind, name) {
                    Ok(id) if is_plain_dir(&path) => found.push((id, path)),
                    _ => skipped += 1,
                }
            }
        }
        found.sort_by_key(|(id, _)| id.to_string());
        (found, skipped)
    }

    /// The kinds whose directory under `vaults/` is there but cannot be listed or
    /// entered ([`crate::util::read_dir_entered`]), so that [`Root::vaults_on_disk`]
    /// finds none of their vaults.
    pub fn unlistable_kinds(&self) -> Vec<VaultKind> {
        let base = self.vaults_dir();
        [VaultKind::Team, VaultKind::Person, VaultKind::Agent]
            .into_iter()
            .filter(|kind| {
                crate::util::read_dir_entered(&base.join(kind.as_str()))
                    .is_err_and(|e| e.kind() != std::io::ErrorKind::NotFound)
            })
            .collect()
    }

    /// `<root>/vaults`: where the root keeps one git working tree per vault
    /// (contract 7.2).
    pub fn vaults_dir(&self) -> PathBuf {
        self.dir.join(config::VAULTS_DIR)
    }

    /// The directory of a vault: `<root>/vaults/<id>`, whether or not it exists yet.
    ///
    /// `None` when a directory on the way is on disk under another spelling, so that
    /// on a file system that ignores case `person/bOb` never opens a departed `bob`'s
    /// `vaults/person/bob` ([`Root::checked_vault_dir`] says why).
    pub fn vault_dir_of(&self, vault: &VaultId) -> Option<PathBuf> {
        self.checked_vault_dir(vault).ok().flatten()
    }

    /// [`Root::vault_dir_of`], with a `refused` error when the vault's directory, or
    /// its kind's directory under `vaults/`, exists but no directory entry is spelled
    /// exactly so: the file system found it by folding case (or another
    /// normalisation), so it belongs to another name. Also `refused` when the vault's
    /// directory itself exists and is not a directory of its own ([`is_plain_dir`]): a
    /// symbolic link there is not followed by a read, a write or the indexer
    /// ([`Root::vaults_on_disk`]), so all three see the same vaults. A link above it
    /// (the root, `vaults/`, a kind's directory) is where the owner put the root, and
    /// is followed by all three.
    pub fn checked_vault_dir(&self, vault: &VaultId) -> Result<Option<PathBuf>> {
        let mut dir = self.vaults_dir();
        let parts: Vec<&str> = std::iter::once(vault.kind().as_str())
            .chain(vault.name())
            .collect();
        for (i, part) in parts.iter().copied().enumerate() {
            let parent = dir.clone();
            dir.push(part);
            // Nothing there yet: the write that creates it spells it as given.
            if std::fs::symlink_metadata(&dir).is_err() {
                continue;
            }
            if i + 1 == parts.len() && !is_plain_dir(&dir) {
                return Err(Error::refused(format!(
                    "the directory of vault {vault} is a symbolic link or not a directory: a \
                     vault is a directory of its own, so it is not used"
                )));
            }
            let Some(entries) = std::fs::read_dir(&parent).ok() else {
                continue;
            };
            let names: Vec<std::ffi::OsString> = entries.flatten().map(|e| e.file_name()).collect();
            if names.iter().any(|n| n == part) {
                continue;
            }
            let found = names
                .iter()
                .filter_map(|n| n.to_str())
                .find(|n| n.eq_ignore_ascii_case(part))
                .unwrap_or("another spelling");
            return Err(Error::refused(format!(
                "the directory of vault {vault} is on disk as `{found}`, not `{part}`: it \
                 belongs to another name, so it is not used; the owner can rename or \
                 remove it"
            )));
        }
        Ok(Some(dir))
    }

    /// The identity that owns a vault: `team:T`, `person:P`, `agent:A`; `None` for
    /// `org`.
    pub fn vault_owner(vault: &VaultId) -> Option<crate::access::Identity> {
        let kind = match vault.kind() {
            VaultKind::Org => return None,
            VaultKind::Team => IdentityKind::Team,
            VaultKind::Person => IdentityKind::Person,
            VaultKind::Agent => IdentityKind::Agent,
        };
        vault
            .name()
            .map(|name| crate::access::Identity::unchecked(kind, name))
    }

    /// `<vault>/.exograph/authors`: author records (contract 5.1).
    pub fn authors_dir(&self) -> PathBuf {
        self.vault_dir().join(".exograph").join("authors")
    }

    /// `<vault>/.exograph/writes`: the write log (contract 5.2).
    pub fn writes_dir(&self) -> PathBuf {
        self.vault_dir().join(".exograph").join("writes")
    }

    /// `<root>/mirrors`.
    pub fn mirrors_dir(&self) -> PathBuf {
        self.dir.join("mirrors")
    }

    /// `<root>/mirrors/<repository id>.git`. The id's slashes become directories.
    pub fn mirror_path(&self, repo_id: &str) -> PathBuf {
        self.mirrors_dir().join(format!("{repo_id}.git"))
    }

    /// `<root>/index`. Deleting it is always safe.
    pub fn index_dir(&self) -> PathBuf {
        self.dir.join("index")
    }

    /// `<root>/index/shards`.
    pub fn shards_dir(&self) -> PathBuf {
        self.index_dir().join("shards")
    }

    /// `<root>/index/shards/<repository id>-v1.sqlite`.
    pub fn shard_path(&self, repo_id: &str) -> PathBuf {
        self.shards_dir()
            .join(format!("{repo_id}-v{SCHEMA_VERSION}.sqlite"))
    }

    /// `<root>/index/catalog-v1.sqlite`.
    pub fn catalog_path(&self) -> PathBuf {
        self.index_dir()
            .join(format!("catalog-v{SCHEMA_VERSION}.sqlite"))
    }

    /// `<root>/index/lease.lock`.
    pub fn lease_path(&self) -> PathBuf {
        self.index_dir().join("lease.lock")
    }

    /// `<root>/.lock`: the lock every vault write holds. It is outside `index/`, so
    /// `rm -rf index/` during a write cannot let a second writer in, and outside the
    /// vault, so it never shows in the owner's git status.
    pub fn write_lock_path(&self) -> PathBuf {
        self.dir.join(".lock")
    }
}

/// A config error on one line, for `status`: without the lines of the file that the
/// TOML parser quotes, and at most 500 characters.
fn one_line(message: &str) -> String {
    let said: Vec<&str> = message
        .lines()
        .filter(|line| {
            let quoted = line
                .trim_start()
                .trim_start_matches(|c: char| c.is_ascii_digit());
            !quoted.trim_start().starts_with('|')
        })
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    // A name in the file can hold any character, written as an escape.
    let breaks = |c: char| c.is_control() || matches!(c, '\u{2028}' | '\u{2029}');
    let plain = |c: char| if breaks(c) { ' ' } else { c };
    said.join(": ").chars().map(plain).take(500).collect()
}

/// The indexer lease: an exclusive lock on `index/lease.lock`.
///
/// Several server processes may share one root. The one that holds the lease fetches and
/// writes the index; the rest open it read-only. The lock is released when the value is
/// dropped or the process ends, however it ends.
#[derive(Debug)]
pub struct Lease {
    file: File,
    path: PathBuf,
}

impl Lease {
    /// Tries to take the lease without waiting. `Ok(None)` when another process holds it.
    pub fn try_acquire(root: &Root) -> Result<Option<Lease>> {
        #[cfg(test)]
        testkit::about_to_ask();
        let path = root.lease_path();
        if let Some(dir) = path.parent() {
            crate::util::create_private_dir_all(dir)
                .map_err(|e| Error::io(format!("create {}", dir.display()), e))?;
        }
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&path)
            .map_err(|e| Error::io(format!("open {}", path.display()), e))?;
        match file.try_lock() {
            Ok(()) => Ok(Some(Lease { file, path })),
            Err(TryLockError::WouldBlock) => Ok(None),
            Err(TryLockError::Error(e)) => Err(Error::io(format!("lock {}", path.display()), e)),
        }
    }

    /// True while `index/lease.lock` is still the file this lease locked.
    ///
    /// `rm -rf index/` is always safe (contract section 1), and it removes the lock
    /// file from under its holder: the holder then has a lock on a file nobody can
    /// find, and the next process to ask locks a new file and becomes a second
    /// indexer. A holder that finds this false gives the lease up and asks again.
    pub fn still_held(&self) -> bool {
        let (Ok(mine), Ok(named)) = (self.file.metadata(), std::fs::metadata(&self.path)) else {
            return false;
        };
        same_file(&mine, &named)
    }

    /// Fails when the lease is no longer held. Every pass asks right before it opens an
    /// index file for writing, which may replace it, before it commits, and before it
    /// deletes one: what is at the path after `index/` was deleted may be the new
    /// holder's. As good as [`Lease::still_held`], which on systems other than Unix
    /// cannot tell a new lock file from the old one.
    pub(crate) fn check(&self) -> Result<()> {
        #[cfg(all(test, unix))]
        testkit::maybe_lose(&self.path);
        if self.still_held() {
            return Ok(());
        }
        Err(Error::internal(
            "index/ was deleted during the pass, and the lease with it",
        ))
    }
}

#[cfg(unix)]
fn same_file(a: &std::fs::Metadata, b: &std::fs::Metadata) -> bool {
    use std::os::unix::fs::MetadataExt;
    a.dev() == b.dev() && a.ino() == b.ino()
}

/// Where a file has no identity that std can read, the path still naming a file is
/// all that is checked.
#[cfg(not(unix))]
fn same_file(_a: &std::fs::Metadata, b: &std::fs::Metadata) -> bool {
    b.is_file()
}

/// Everything a read-only query against one repository needs: its shard, its mirror and
/// its indexed heads.
///
/// Query functions in `text`, `syntax`, `history` and `vault` take a `&RepoView` and one
/// of its [`Head`]s. A `RepoView` is `Send` but not `Sync`: use one per thread.
pub struct RepoView {
    pub repo_id: String,
    /// The shard, opened read-only.
    pub conn: rusqlite::Connection,
    pub mirror: Mirror,
    /// In tracked order; the first is the repository's default ref. Never empty.
    pub heads: Vec<Head>,
}

impl RepoView {
    /// Opens the mirror and the shard of a configured repository.
    ///
    /// `not_found` when the repository is not in the config; `not_indexed` when it has no
    /// mirror, no shard or no indexed head yet.
    pub fn open(root: &Root, repo_id: &str) -> Result<RepoView> {
        if root.config.repo(repo_id).is_none() {
            return Err(Error::not_found(format!("no such repository: {repo_id}")));
        }
        let mirror_path = root.mirror_path(repo_id);
        if !mirror_path.exists() {
            return Err(Error::not_indexed(format!(
                "repository {repo_id} has not been fetched yet"
            )));
        }
        let mirror = Mirror::open(&mirror_path)?;
        let shard = Shard::open_ro(root, repo_id)?;
        let heads = db::heads(&shard.conn)?;
        if heads.is_empty() {
            return Err(Error::not_indexed(format!(
                "repository {repo_id} has no indexed ref yet"
            )));
        }
        Ok(RepoView {
            repo_id: repo_id.to_string(),
            conn: shard.conn,
            mirror,
            heads,
        })
    }

    /// The head a `Ref` argument names; `None` is the default ref. `not_found` when the
    /// ref is not tracked.
    pub fn head(&self, wanted: Option<&str>) -> Result<&Head> {
        find_head(&self.heads, wanted).ok_or_else(|| {
            Error::not_found(format!(
                "repository {} does not track ref {}",
                self.repo_id,
                wanted.unwrap_or("HEAD")
            ))
        })
    }

    /// The default head: that of the first tracked ref.
    pub fn default_head(&self) -> &Head {
        &self.heads[0]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_lease_knows_when_its_lock_file_was_deleted_under_it() {
        let tmp = tempfile::tempdir().unwrap();
        let t = crate::store::testkit::TestRoot::with_config(tmp.path().join("root"), MINIMAL);
        let lease = t.lease();
        assert!(lease.still_held());
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        assert!(!lease.still_held(), "the file it locked is gone");
        // Somebody else locks a new file of the same name: still not this lease's.
        let other = Lease::try_acquire(&t.root).unwrap();
        assert!(other.is_some(), "a new lock file can be locked at once");
        assert!(!lease.still_held());
        assert!(other.unwrap().still_held());
    }

    fn root_with(config: &str) -> (tempfile::TempDir, Root) {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::write(tmp.path().join("exograph.toml"), config).unwrap();
        let root = Root::open(tmp.path()).unwrap();
        (tmp, root)
    }

    const MINIMAL: &str = "schema = 2\norganisation = \"alex\"\n";

    #[test]
    fn layout_matches_the_contract() {
        let (_tmp, root) = root_with(MINIMAL);
        let d = root.dir().to_path_buf();
        assert!(d.is_absolute());
        assert_eq!(root.config_path(), d.join("exograph.toml"));
        assert_eq!(root.vault_dir(), d.join("vaults/org"));
        assert_eq!(root.authors_dir(), d.join("vaults/org/.exograph/authors"));
        assert_eq!(root.writes_dir(), d.join("vaults/org/.exograph/writes"));
        assert_eq!(
            root.mirror_path("github.com/acme/payments"),
            d.join("mirrors/github.com/acme/payments.git")
        );
        assert_eq!(
            root.shard_path("github.com/acme/payments"),
            d.join("index/shards/github.com/acme/payments-v1.sqlite")
        );
        assert_eq!(root.catalog_path(), d.join("index/catalog-v1.sqlite"));
        assert_eq!(root.lease_path(), d.join("index/lease.lock"));
    }

    #[test]
    fn a_schema_2_root_keeps_its_vaults_under_vaults() {
        let (_tmp, root) = root_with(
            "schema = 2\norganisation = \"larkspur\"\n[people.alice]\nteams = [\"platform\"]\n",
        );
        let d = root.dir().to_path_buf();
        assert_eq!(root.vaults_dir(), d.join("vaults"));
        assert_eq!(root.vault_id(), VaultId::org());
        assert_eq!(
            root.vault_dir(),
            d.join("vaults/org"),
            "the single-vault paths use org"
        );
        assert_eq!(root.authors_dir(), d.join("vaults/org/.exograph/authors"));
        for (id, path) in [
            ("org", "vaults/org"),
            ("team/platform", "vaults/team/platform"),
            ("person/alice", "vaults/person/alice"),
            ("agent/juno", "vaults/agent/juno"),
        ] {
            let id = VaultId::parse(id).unwrap();
            assert_eq!(root.vault_dir_of(&id), Some(d.join(path)));
        }
        assert_eq!(
            Root::vault_owner(&VaultId::parse("team/platform").unwrap())
                .unwrap()
                .to_string(),
            "team:platform"
        );
        assert_eq!(Root::vault_owner(&VaultId::org()), None);
    }

    /// A vault directory that is a symbolic link or a file is refused by the check
    /// reads and writes make, and the indexer's list of vaults skips it: the three
    /// agree. A kind's directory that is a link is followed by all three.
    #[cfg(unix)]
    #[test]
    fn a_linked_vault_directory_is_no_vault_for_reads_writes_or_the_indexer() {
        use std::os::unix::fs::symlink;
        let (tmp, root) = root_with(MINIMAL);
        let vaults = tmp.path().join("vaults");
        std::fs::create_dir_all(vaults.join("person/bea")).unwrap();
        std::fs::create_dir_all(vaults.join("agent/juno")).unwrap();
        symlink("bea", vaults.join("person/alex")).unwrap();
        std::fs::write(vaults.join("person/carl"), "a file\n").unwrap();
        let teams = tmp.path().join("teams-elsewhere");
        std::fs::create_dir_all(teams.join("platform")).unwrap();
        symlink(&teams, vaults.join("team")).unwrap();
        let id = |text: &str| VaultId::parse(text).unwrap();

        for refused in ["person/alex", "person/carl"] {
            let err = root.checked_vault_dir(&id(refused)).unwrap_err();
            assert_eq!(err.code(), "refused", "{refused}");
            assert!(
                err.to_string().contains("symbolic link"),
                "{refused}: {err}"
            );
            assert_eq!(root.vault_dir_of(&id(refused)), None, "{refused}");
            assert!(root.for_vault(&id(refused)).is_none(), "{refused}");
        }
        for plain in [
            "person/bea",
            "agent/juno",
            "person/dora",
            "org",
            "team/platform",
        ] {
            assert!(root.vault_dir_of(&id(plain)).is_some(), "{plain}");
        }

        let (found, skipped) = root.vaults_on_disk();
        let found: Vec<String> = found.iter().map(|(id, _)| id.to_string()).collect();
        assert_eq!(found, ["agent/juno", "person/bea", "team/platform"]);
        assert_eq!(skipped, 2, "person/alex and person/carl");
    }

    fn repo_table(id: &str, refs: &str) -> String {
        format!("[[repo]]\nurl = \"/srv/{id}\"\nid = \"{id}\"\nrefs = {refs}\n")
    }

    #[test]
    fn refresh_repos_follows_the_repositories_and_nothing_else() {
        let a = repo_table("a", "[\"HEAD\"]");
        let b = repo_table("b", "[\"HEAD\"]");
        let (tmp, mut root) = root_with(&format!("{MINIMAL}{a}{b}"));
        let path = tmp.path().join("exograph.toml");
        let write = |text: String| std::fs::write(&path, text).unwrap();
        let none = RepoChanges::default();
        assert_eq!(root.refresh_repos(), none, "nothing changed");

        // `a` tracks another ref, `b` is gone, `c` is new, and the pace changes too.
        let a2 = repo_table("a", "[\"HEAD\", \"dev\"]");
        let c = repo_table("c", "[\"HEAD\"]");
        let edited = format!("{MINIMAL}[fetch]\npoll_seconds = 7\n{a2}{c}[people.bea]\n");
        write(edited.clone());
        let mut other = root.clone();
        let expected = RepoChanges {
            changed: vec!["a".into(), "c".into()],
            removed: vec!["b".into()],
        };
        assert_eq!(root.refresh_repos(), expected);
        assert_eq!(root.config.repo("a").unwrap().refs, ["HEAD", "dev"]);
        assert!(root.config.repo("b").is_none());
        assert_eq!(root.config.poll_seconds, config::DEFAULT_POLL_SECONDS);
        assert!(root.config.people.is_empty(), "identities are the start's");
        assert_eq!(root.refresh_repos(), none, "said once");

        // A bad file changes nothing. A clone that never saw the good one before it
        // takes over the same list, and says the same about the bad one.
        write(format!("{edited}{c}"));
        assert_eq!(root.refresh_repos(), none);
        let why = root.config_refused().unwrap().to_string();
        assert!(why.contains("configured twice"), "{why}");
        assert_eq!(other.refresh_repos(), expected);
        assert_eq!(other.config, root.config);
        assert_eq!(other.config_refused(), Some(why.as_str()));

        // So with one that is not there. Its place on the machine is not told.
        std::fs::remove_file(&path).unwrap();
        assert_eq!(root.refresh_repos(), none);
        let why = root.config_refused().unwrap();
        assert!(why.starts_with("read <root>/exograph.toml: "), "{why}");

        // The file in force is put back.
        write(edited);
        assert_eq!(root.refresh_repos(), none);
        assert_eq!(root.config_refused(), None);
        assert_eq!(root.config.repos.len(), 2);
    }

    /// What the second read of a changed file finds decides.
    #[test]
    fn a_changed_file_counts_when_a_second_read_finds_the_same() {
        let (_tmp, root) = root_with(MINIMAL);
        let look = |second: Result<String>| {
            let mut followed = Followed {
                text: MINIMAL.to_string(),
                repos: Vec::new(),
                refused: Some(RefusedConfig {
                    text: None,
                    why: "an earlier one".to_string(),
                }),
                current: true,
            };
            let new = format!("{MINIMAL}{}", repo_table("a", "[\"HEAD\"]"));
            let mut reads = vec![second, Ok(new)];
            followed.look_with(&root, || reads.pop().expect("at most two reads"));
            assert!(reads.is_empty(), "both reads were made");
            let current = followed.current;
            (
                followed.repos.len(),
                followed.refused.map(|r| r.why),
                current,
            )
        };
        let new = format!("{MINIMAL}{}", repo_table("a", "[\"HEAD\"]"));
        assert_eq!(look(Ok(new.clone())), (1, None, true));
        let still = Some("an earlier one".to_string());
        assert_eq!(
            look(Ok(format!("{new}# more"))),
            (0, still, false),
            "looked at later"
        );
        assert_eq!(look(Ok(MINIMAL.to_string())), (0, None, true), "put back");
        let (repos, why, current) = look(Err(Error::internal("the file went away")));
        assert_eq!((repos, current), (0, false));
        assert!(why.is_some_and(|why| why.contains("the file went away")));
    }

    #[test]
    fn a_config_error_is_told_on_one_line_without_the_file_s_text() {
        let e = Config::parse("schema = 2\norganisation = \"a|b\"\nsecret = = 1\n").unwrap_err();
        assert!(e.to_string().contains("secret"), "{e}");
        let line = one_line(&e.to_string());
        assert!(
            line.starts_with("config: exograph.toml: TOML parse error at line 3, column"),
            "{line}"
        );
        assert!(!line.contains('\n') && !line.contains("secret"), "{line}");
        assert_eq!(one_line(&"x".repeat(900)).len(), 500);
        let text =
            "schema = 2\norganisation = \"a\"\n[people.\"bad\\r\\u001b\\u2028\\u2029name\"]\n";
        let line = one_line(&Config::parse(text).unwrap_err().to_string());
        assert!(line.contains("[people.bad    name]"), "{line:?}");
    }

    /// A named pipe in place of the config is an error at once: opening it would wait.
    #[cfg(unix)]
    #[test]
    fn a_config_that_is_a_pipe_is_refused_and_the_file_after_it_read() {
        let (_tmp, mut root) = root_with(MINIMAL);
        let (path, aside) = (root.config_path(), root.dir().join("aside"));
        std::fs::rename(&path, &aside).unwrap();
        let made = std::process::Command::new("mkfifo").arg(&path).status();
        assert!(made.unwrap().success());
        assert_eq!(root.refresh_repos(), RepoChanges::default());
        let why = root.config_refused().unwrap();
        assert!(why.contains("not a regular file"), "{why}");
        std::fs::rename(&aside, &path).unwrap();
        root.refresh_repos();
        assert_eq!(root.config_refused(), None);
    }

    #[test]
    fn opening_a_directory_without_a_config_fails() {
        let tmp = tempfile::tempdir().unwrap();
        let err = Root::open(tmp.path()).unwrap_err();
        assert!(matches!(err, Error::Io { .. }));
        assert!(err.to_string().contains("exograph.toml"));
    }

    #[test]
    fn the_lease_is_exclusive_and_released_on_drop() {
        let (_tmp, root) = root_with(MINIMAL);
        let first = Lease::try_acquire(&root).unwrap();
        assert!(first.is_some());
        assert!(root.lease_path().exists());
        assert!(
            Lease::try_acquire(&root).unwrap().is_none(),
            "a second holder is turned away without waiting"
        );
        // The same root opened a second time, as another server process would, and from
        // another thread: still one holder.
        let again = Root::open(root.dir()).unwrap();
        assert!(Lease::try_acquire(&again).unwrap().is_none());
        let from_thread = std::thread::spawn(move || Lease::try_acquire(&again).unwrap().is_none())
            .join()
            .unwrap();
        assert!(from_thread);
        drop(first);
        let _second = testkit::wait_for_lease(&root);
        assert!(Lease::try_acquire(&root).unwrap().is_none());
    }

    #[test]
    fn index_files_are_created_reopened_and_rebuilt() {
        let (_tmp, root) = root_with(MINIMAL);
        let id = "example.test/acme/payments";
        assert!(matches!(
            Shard::open_ro(&root, id),
            Err(Error::NotIndexed(_))
        ));
        assert!(matches!(Catalog::open_ro(&root), Err(Error::NotIndexed(_))));

        let shard = Shard::open_rw(&root, id, crate::git::ObjectFormat::Sha1).unwrap();
        assert_eq!(shard.path, root.shard_path(id));
        assert_eq!(
            meta_get(&shard.conn, db::META_REPO_ID).unwrap().as_deref(),
            Some(id)
        );
        assert_eq!(
            meta_get(&shard.conn, db::META_PARSER_SET)
                .unwrap()
                .as_deref(),
            Some(indexer::shard_parser_set().as_str())
        );
        assert_eq!(
            meta_get(&shard.conn, db::META_TEXT_INDEX)
                .unwrap()
                .as_deref(),
            Some(crate::text::TEXT_INDEX)
        );
        assert_eq!(
            shard.object_format().unwrap(),
            crate::git::ObjectFormat::Sha1
        );
        let mode: String = shard
            .conn
            .query_row("PRAGMA journal_mode", [], |r| r.get(0))
            .unwrap();
        assert_eq!(mode, "wal");
        meta_set(&shard.conn, "marker", "kept").unwrap();
        drop(shard);

        // Reopening keeps the data.
        let shard = Shard::open_rw(&root, id, crate::git::ObjectFormat::Sha1).unwrap();
        assert_eq!(
            meta_get(&shard.conn, "marker").unwrap().as_deref(),
            Some("kept")
        );
        drop(shard);

        // A reader sees it and cannot write.
        let reader = Shard::open_ro(&root, id).unwrap();
        assert_eq!(
            meta_get(&reader.conn, "marker").unwrap().as_deref(),
            Some("kept")
        );
        assert!(meta_set(&reader.conn, "marker", "changed").is_err());
        drop(reader);

        // The file sits under the directories the id's slashes name.
        assert!(
            root.dir()
                .join("index/shards/example.test/acme/payments-v1.sqlite")
                .is_file()
        );

        // A shard built with another max_text_bytes is rebuilt from nothing: the setting
        // decides which contents are text-indexed.
        {
            let mut other = root.clone();
            other.config.max_text_bytes += 1;
            let shard = Shard::open_rw(&other, id, crate::git::ObjectFormat::Sha1).unwrap();
            assert_eq!(meta_get(&shard.conn, "marker").unwrap(), None);
            meta_set(&shard.conn, "marker", "kept").unwrap();
            drop(shard);
            let shard = Shard::open_rw(&root, id, crate::git::ObjectFormat::Sha1).unwrap();
            assert_eq!(meta_get(&shard.conn, "marker").unwrap(), None);
            meta_set(&shard.conn, "marker", "kept").unwrap();
        }

        // A shard written for another parser set is rebuilt from nothing.
        {
            let shard = Shard::open_rw(&root, id, crate::git::ObjectFormat::Sha1).unwrap();
            meta_set(&shard.conn, db::META_PARSER_SET, "some-older-set").unwrap();
        }
        assert!(matches!(
            Shard::open_ro(&root, id),
            Err(Error::NotIndexed(_))
        ));
        let shard = Shard::open_rw(&root, id, crate::git::ObjectFormat::Sha1).unwrap();
        assert_eq!(meta_get(&shard.conn, "marker").unwrap(), None);
        drop(shard);

        let catalog = Catalog::open_rw(&root).unwrap();
        assert_eq!(
            meta_get(&catalog.conn, db::META_SCHEMA).unwrap().as_deref(),
            Some("1")
        );
        drop(catalog);
        Catalog::open_ro(&root).unwrap();
    }

    #[test]
    fn deferred_foreign_keys_allow_pipeline_order() {
        let (_tmp, root) = root_with(MINIMAL);
        let mut shard =
            Shard::open_rw(&root, "example.test/a/b", crate::git::ObjectFormat::Sha1).unwrap();
        let oid = crate::util::Oid::from_bytes(&[3u8; 20]).unwrap();

        // A tree row before its head row: fine, as long as the head row is there at commit.
        let tx = begin_write(&mut shard.conn).unwrap();
        let blob = insert_blob(
            &tx,
            &NewBlob {
                oid,
                lang: None,
                bytes: 1,
                lines: 1,
                text: false,
                parse: "none",
            },
        )
        .unwrap();
        tx.execute(
            "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (1, 'a', ?1, 33188)",
            [blob],
        )
        .unwrap();
        tx.execute(
            "INSERT INTO head (ref_id, ref_name, commit_oid, indexed_at) VALUES (1, 'refs/heads/main', ?1, 0)",
            [&oid],
        )
        .unwrap();
        tx.commit().unwrap();

        // A dangling reference still fails, at commit.
        let tx = begin_write(&mut shard.conn).unwrap();
        tx.execute(
            "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (99, 'b', ?1, 33188)",
            [blob],
        )
        .unwrap();
        assert!(tx.commit().is_err());
    }
}
