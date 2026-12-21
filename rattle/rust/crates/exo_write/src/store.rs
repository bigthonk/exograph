//! The layout of a root as a write needs it (`src/store/mod.rs`): where the vaults, the
//! write lock, the author records and the write log are, the part of the config a write
//! reads, and the gate a closing server shuts.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::{Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use exo_access::{Org, VaultId};

use crate::error::{Error, Result};
use crate::types::AuthorKind;

/// The directory of a root that holds its vaults.
pub const VAULTS_DIR: &str = "vaults";

/// What an `[agents.<name>]` table says besides who owns the agent and where it reaches
/// (those are in the [`Org`]).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AgentMeta {
    /// `human` or `ai`; `ai` when the key is absent.
    pub kind: AuthorKind,
    /// Pinning a field marks it `configured` in the author record.
    pub model: Option<String>,
    pub harness: Option<String>,
}

impl Default for AgentMeta {
    fn default() -> AgentMeta {
        AgentMeta {
            kind: AuthorKind::Ai,
            model: None,
            harness: None,
        }
    }
}

/// The part of `exograph.toml` a write reads. The config crate fills it; nothing here
/// parses TOML.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    /// `organisation`: implicit authors (contract 5.1) are hashed under this name.
    pub principal: String,
    /// `[people]` and `[agents]`, as the access rules read them.
    pub org: Org,
    /// The ids of the `[[repo]]` tables, in file order.
    pub repo_ids: Vec<String>,
    /// `[legacy]`: the kind of each name that appears in stamps without an id.
    pub legacy: BTreeMap<String, AuthorKind>,
    /// `kind`, `model` and `harness` of the agents that give any. An agent of the
    /// [`Org`] that is not here has the defaults ([`AgentMeta::default`]); an entry for
    /// a name the [`Org`] does not hold is ignored.
    pub agent_meta: BTreeMap<String, AgentMeta>,
}

impl Config {
    /// A config with no repository, no legacy name and nothing pinned.
    pub fn new(principal: &str, org: Org) -> Config {
        Config {
            principal: principal.to_string(),
            org,
            repo_ids: Vec::new(),
            legacy: BTreeMap::new(),
            agent_meta: BTreeMap::new(),
        }
    }

    /// The `[agents.<name>]` table of `name`, when the config lists that agent.
    pub fn agent(&self, name: &str) -> Option<AgentMeta> {
        match self.org.agent(name) {
            None => None,
            Some(_) => match self.agent_meta.get(name) {
                Some(meta) => Some(meta.clone()),
                None => Some(AgentMeta::default()),
            },
        }
    }

    /// The repository ids as the note parser takes them.
    pub fn repo_id_refs(&self) -> Vec<&str> {
        let mut out = Vec::with_capacity(self.repo_ids.len());
        for id in &self.repo_ids {
            out.push(id.as_str());
        }
        out
    }
}

/// Whether the writes of one opened root may still start, and how many are under way.
/// A closing server closes it once it stops waiting for its tool calls: a write that
/// takes the root's write lock after that refuses before it writes anything, and one
/// already under way is waited for.
#[derive(Debug, Default)]
pub struct WriteGate {
    /// (closed, writes under way)
    state: Mutex<(bool, usize)>,
    changed: Condvar,
}

/// One write under way, from just before its first byte to its end. Dropping it ends
/// the write.
#[derive(Debug)]
pub struct WriteTurn<'a> {
    gate: &'a WriteGate,
}

impl WriteGate {
    fn state(&self) -> MutexGuard<'_, (bool, usize)> {
        match self.state.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    /// Starts a write: `None` once the gate is closed.
    pub fn enter(&self) -> Option<WriteTurn<'_>> {
        let mut state = self.state();
        if state.0 {
            return None;
        }
        state.1 = state.1.saturating_add(1);
        Some(WriteTurn { gate: self })
    }

    /// Closes the gate, so that no write starts any more, and waits up to `within` for
    /// the writes under way to end. Returns how many are still under way.
    pub fn close(&self, within: Duration) -> usize {
        let started = Instant::now();
        let mut state = self.state();
        state.0 = true;
        while state.1 > 0 {
            let waited = started.elapsed();
            if waited >= within {
                break;
            }
            let left = within.saturating_sub(waited);
            state = match self.changed.wait_timeout(state, left) {
                Ok((guard, _)) => guard,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
        state.1
    }

    /// True once [`WriteGate::close`] was called.
    pub fn is_closed(&self) -> bool {
        self.state().0
    }
}

impl Drop for WriteTurn<'_> {
    fn drop(&mut self) {
        let mut state = self.gate.state();
        state.1 = state.1.saturating_sub(1);
        self.gate.changed.notify_all();
    }
}

/// How far the write log of one vault was read for [`crate::writelog::last_order`]: for
/// each file the bytes read, up to the end of its last ended line, and the highest
/// order seen.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct OrderScan {
    pub read: BTreeMap<PathBuf, u64>,
    pub last: u64,
}

/// What every [`Root`] of one opening shares: the write gate, and how far the write
/// log of each vault was read for the write order ([`crate::writelog::last_order`]).
#[derive(Debug, Default)]
pub struct RootState {
    pub(crate) gate: WriteGate,
    pub(crate) scans: Mutex<BTreeMap<PathBuf, OrderScan>>,
}

impl RootState {
    pub fn new() -> RootState {
        RootState::default()
    }

    /// Forgets what was read of every write log, as a new process has read nothing.
    pub fn forget_order_scans(&self) {
        let mut scans = match self.scans.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        scans.clear();
    }
}

/// True when `path` is a directory itself: not a symbolic link, not a file, and there.
pub fn is_plain_dir(path: &Path) -> bool {
    match std::fs::symlink_metadata(path) {
        Ok(meta) => meta.is_dir(),
        Err(_) => false,
    }
}

/// A root on disk (contract section 1), as far as a write goes.
#[derive(Clone, Debug)]
pub struct Root<'a> {
    dir: PathBuf,
    /// The config, read once when the root was opened.
    pub config: &'a Config,
    /// Set by [`Root::for_vault`]: the vault the single-vault paths name instead of
    /// the default one.
    vault: Option<(VaultId, PathBuf)>,
    state: &'a RootState,
}

impl<'a> Root<'a> {
    /// The root at `dir`, made absolute against the working directory. Creates nothing.
    pub fn open(dir: &Path, config: &'a Config, state: &'a RootState) -> Result<Root<'a>> {
        let dir = match std::path::absolute(dir) {
            Ok(dir) => dir,
            Err(e) => return Err(Error::io(format!("resolve {}", dir.display()), e)),
        };
        Ok(Root {
            dir,
            config,
            vault: None,
            state,
        })
    }

    /// Whether writes through this root, and its clones, may still start.
    pub fn writes(&self) -> &'a WriteGate {
        &self.state.gate
    }

    /// What this root shares with its clones.
    pub fn state(&self) -> &'a RootState {
        self.state
    }

    /// The root directory, absolute.
    pub fn dir(&self) -> &Path {
        &self.dir
    }

    /// `<root>/vaults`.
    pub fn vaults_dir(&self) -> PathBuf {
        self.dir.join(VAULTS_DIR)
    }

    /// The vault the single-vault code paths read and write: `<root>/vaults/org`, or,
    /// for a root narrowed by [`Root::for_vault`], that vault.
    pub fn vault_dir(&self) -> PathBuf {
        match &self.vault {
            Some((_, dir)) => dir.clone(),
            None => self.vaults_dir().join("org"),
        }
    }

    /// The id of the vault at [`Root::vault_dir`].
    pub fn vault_id(&self) -> VaultId {
        match &self.vault {
            Some((id, _)) => id.clone(),
            None => VaultId::org(),
        }
    }

    /// This root with its single-vault paths set to `vault`. `None` when the vault's
    /// directory is on disk under another spelling ([`Root::checked_vault_dir`]).
    pub fn for_vault(&self, vault: &VaultId) -> Option<Root<'a>> {
        let dir = self.vault_dir_of(vault)?;
        Some(Root {
            dir: self.dir.clone(),
            config: self.config,
            vault: Some((vault.clone(), dir)),
            state: self.state,
        })
    }

    /// The directory of a vault: `<root>/vaults/<id>`, whether or not it exists yet.
    /// `None` when [`Root::checked_vault_dir`] refuses it.
    pub fn vault_dir_of(&self, vault: &VaultId) -> Option<PathBuf> {
        match self.checked_vault_dir(vault) {
            Ok(dir) => dir,
            Err(_) => None,
        }
    }

    /// [`Root::vault_dir_of`], with a `refused` error when the vault's directory, or
    /// its kind's directory under `vaults/`, exists but no directory entry is spelled
    /// exactly so (the file system found it by folding names, so it belongs to another
    /// name), and when the vault's directory itself exists and is not a directory of
    /// its own (a symbolic link there is not followed).
    pub fn checked_vault_dir(&self, vault: &VaultId) -> Result<Option<PathBuf>> {
        let mut dir = self.vaults_dir();
        let mut parts: Vec<&str> = vec![vault.kind().as_str()];
        if let Some(name) = vault.name() {
            parts.push(name);
        }
        for (i, part) in parts.iter().enumerate() {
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
            let entries = match std::fs::read_dir(&parent) {
                Ok(entries) => entries,
                Err(_) => continue,
            };
            let mut names: Vec<std::ffi::OsString> = Vec::new();
            for entry in entries {
                if let Ok(entry) = entry {
                    names.push(entry.file_name());
                }
            }
            let mut exact = false;
            for name in &names {
                if name.to_str() == Some(*part) {
                    exact = true;
                }
            }
            if exact {
                continue;
            }
            let mut found = "another spelling";
            for name in &names {
                if let Some(text) = name.to_str() {
                    if text.eq_ignore_ascii_case(part) {
                        found = text;
                        break;
                    }
                }
            }
            return Err(Error::refused(format!(
                "the directory of vault {vault} is on disk as `{found}`, not `{part}`: it \
                 belongs to another name, so it is not used; the owner can rename or \
                 remove it"
            )));
        }
        Ok(Some(dir))
    }

    /// `<vault>/.exograph/authors`: author records (contract 5.1).
    pub fn authors_dir(&self) -> PathBuf {
        self.vault_dir().join(".exograph").join("authors")
    }

    /// `<vault>/.exograph/writes`: the write log (contract 5.2).
    pub fn writes_dir(&self) -> PathBuf {
        self.vault_dir().join(".exograph").join("writes")
    }

    /// `<root>/index`. Deleting it is always safe; a write keeps nothing there.
    pub fn index_dir(&self) -> PathBuf {
        self.dir.join("index")
    }

    /// `<root>/.lock`: the lock every vault write holds. It is outside `index/`, so
    /// `rm -rf index/` during a write cannot let a second writer in, and outside the
    /// vault, so it never shows in the owner's git status.
    pub fn write_lock_path(&self) -> PathBuf {
        self.dir.join(".lock")
    }
}
