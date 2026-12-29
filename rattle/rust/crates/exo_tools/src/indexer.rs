//! The background work of a server process: the reference's indexer thread
//! (`src/mcp/server.rs`, `Indexer`).
//!
//! ```text
//! serve
//! └── the indexer thread
//!     ├── every tick:       read exograph.toml again; a changed [[repo]] list is in force
//!     ├── with the lease:   sync everything once, then every tick
//!     │   ├── the [[repo]] list changed            -> sync each repository added or
//!     │   │                                           changed, drop the index of each
//!     │   │                                           one removed
//!     │   ├── [fetch] poll_seconds have passed     -> remote::poll, sync each
//!     │   │                                           repository that is behind
//!     │   ├── a failing repository is due again    -> sync it
//!     │   └── the vault's files changed, or the index
//!     │       is not of its stamp's length         -> sync_vault
//!     └── without it:       try to take the lease, in case its holder went away
//! ```
//!
//! A tick is `[fetch] poll_seconds`, at most [`VAULT_CHECK_SECONDS`]. One thread does
//! everything in turn, where the reference syncs on a worker thread while it keeps
//! checking the vault, and retries a failing repository on a thread of its own. Here a
//! long pass delays the next vault check, which costs no answer: a session builds the
//! notes index from the files whenever the stored one is not of the files as they are
//! (NOTES.md). A stop request cancels a pending system git transfer.
//!
//! **Following the config** (issue #329, the reference's `Indexer::follow_config` and
//! `sync_changed`). Every process reads `exograph.toml` again at each tick, through the
//! [`Follow`] it shares with its sessions. The lease holder acts on a changed list at
//! that tick, not at the next poll. It deletes the index of what is no longer listed,
//! so a process that has the lease does not index, or delete, before it has found its
//! list to be that of the file on disk, twice ([`Indexer::confirm`]): it may have
//! missed the last good list, and would delete what its own lacks. Until then it
//! leaves the lease to a process that has, and serves as a reader.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use exo_cli::{CONFIG_SETTLE, Follow};
use exo_config::{Config, RepoConfig};

use crate::notes::Stored;
use crate::remote::{self, Lister, Polled};
use crate::store::{self, Lease};
use crate::sync::{self, Fetcher, RepoSync};

/// How often the indexer looks at the vault's files, at most. A shorter
/// `[fetch] poll_seconds` shortens it further.
pub const VAULT_CHECK_SECONDS: u64 = 5;

/// How long a closing server waits for a running pass to stop.
pub const SHUTDOWN_GRACE: Duration = Duration::from_secs(3);

/// The longest a repository that keeps failing waits for its next try.
pub const LONGEST_BACKOFF_SECONDS: u64 = 15 * 60;

/// Writes one line to standard error, after `exograph: `. A line that cannot be
/// written is dropped.
pub fn log_stderr(line: &str) {
    use std::io::Write;
    let mut whole = String::with_capacity(line.len().saturating_add(11));
    whole.push_str("exograph: ");
    whole.push_str(line);
    whole.push('\n');
    let _ = std::io::stderr().lock().write_all(whole.as_bytes());
}

#[derive(Default)]
struct SignalState {
    stop: bool,
    /// The indexer thread has ended (or never started).
    ended: bool,
}

/// What a server and its indexer thread share: whether the process is the indexer
/// now, and the request to stop.
#[derive(Default)]
pub struct Background {
    indexer: AtomicBool,
    state: Mutex<SignalState>,
    changed: Condvar,
}

impl Background {
    fn state(&self) -> MutexGuard<'_, SignalState> {
        match self.state.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    /// True while this process holds the indexer lease: `status` says `indexer`.
    pub fn is_indexer(&self) -> bool {
        self.indexer.load(Ordering::SeqCst)
    }

    fn set_indexer(&self, indexer: bool) {
        self.indexer.store(indexer, Ordering::SeqCst);
    }

    pub fn stopped(&self) -> bool {
        self.state().stop
    }

    /// Asks the indexer to stop, and waits up to `grace` for it to end. True when it
    /// ended.
    pub fn stop(&self, grace: Duration) -> bool {
        let started = Instant::now();
        let mut state = self.state();
        state.stop = true;
        self.changed.notify_all();
        loop {
            if state.ended {
                return true;
            }
            let left = grace.saturating_sub(started.elapsed());
            if left.is_zero() {
                return false;
            }
            state = match self.changed.wait_timeout(state, left) {
                Ok((guard, _)) => guard,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
    }

    /// Sleeps for `timeout`, or until a stop. True when stopped.
    fn wait(&self, timeout: Duration) -> bool {
        let started = Instant::now();
        let mut state = self.state();
        loop {
            if state.stop {
                return true;
            }
            let left = timeout.saturating_sub(started.elapsed());
            if left.is_zero() {
                return false;
            }
            state = match self.changed.wait_timeout(state, left) {
                Ok((guard, _)) => guard,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
    }

    fn end(&self) {
        self.set_indexer(false);
        self.state().ended = true;
        self.changed.notify_all();
    }
}

/// Takes the lease for `root_dir` if it is free and starts the indexer thread. The
/// returned value says whether this process is the indexer and stops the thread. A
/// lease that cannot be asked for (an `index/` that cannot be created) is logged and
/// asked for again at every tick, and the process serves as a reader meanwhile.
pub fn start(root_dir: &Path, config: &Config) -> Arc<Background> {
    start_with(
        root_dir,
        config,
        Fetcher::new(),
        Arc::new(Follow::new(root_dir, config)),
    )
}

/// [`start`], with what fetches and with the `[[repo]]` list the server's sessions
/// follow too.
pub(crate) fn start_with(
    root_dir: &Path,
    config: &Config,
    mut fetcher: Fetcher,
    follow: Arc<Follow>,
) -> Arc<Background> {
    let background = Arc::new(Background::default());
    let lease = match Lease::try_acquire(root_dir) {
        Ok(lease) => lease,
        Err(e) => {
            log_stderr(&format!(
                "could not ask for the indexer lease: {}",
                e.message
            ));
            None
        }
    };
    fetcher.background = Some(background.clone());
    let mut indexer = Indexer::sharing(
        root_dir,
        config,
        background.clone(),
        lease,
        fetcher,
        log_stderr,
        follow,
    );
    // The process is the indexer from the start when its list is the file's, which it
    // is unless the config changes or goes bad at this moment. Else the first tick
    // asks again.
    indexer.confirm_lease();
    let thread = std::thread::Builder::new()
        .name("exograph-indexer".to_string())
        .spawn(move || indexer.run());
    if let Err(e) = thread {
        // The closure, and the lease in it, are gone: this process serves as a reader.
        log_stderr(&format!("could not start the indexer thread: {e}"));
        background.end();
    }
    background
}

/// The background work of one server process.
pub struct Indexer<L: Lister> {
    root_dir: PathBuf,
    config: Config,
    background: Arc<Background>,
    lease: Option<Lease>,
    /// The `[[repo]]` list of this process, which its sessions follow too.
    follow: Arc<Follow>,
    /// Why the `exograph.toml` on disk is not in force, as the last look found it.
    refused: Option<String>,
    capture_error: Option<&'static str>,
    /// Whether the last look found the list in force to be that of the file on disk.
    current: bool,
    /// True once this process, while it held the lease, found its list of repositories
    /// to be that of the file on disk. Before that another holder may have indexed by a
    /// newer list, and a pass would delete what this one lacks.
    confirmed: bool,
    /// Asks the remotes, and clones and fetches mirrors when it is a [`Fetcher`].
    lister: L,
    log: fn(&str),
    /// True once every repository and the vaults went through a first pass.
    synced: bool,
    last_poll: Option<Instant>,
    /// True when a full pass that is owed does not wait for the poll: files of the
    /// index went, or the config changed. Any such pass that begins, even one that then
    /// fails, has answered it.
    at_once: bool,
    /// Repositories `exograph.toml` added or changed since the last pass over them.
    changed: BTreeSet<String>,
    /// True when `exograph.toml` stopped listing a repository whose index may still be
    /// on disk.
    unlisted: bool,
    /// Repositories whose last sync or remote check failed: how often in a row, and
    /// when to try again.
    failing: BTreeMap<String, (u32, Instant)>,
    /// The vaults' stamp as last read, with what is left to compare of their files.
    vault: Option<Stored>,
    /// Repositories whose note "indexed as it is on disk" was already logged.
    noted: Vec<String>,
    /// What passes between the two looks of [`Indexer::confirm`]: [`settle`], the
    /// pause. It is handed the root, and a test puts an edit of the config there.
    between_looks: fn(&Path),
}

/// The pause between the two looks at the config that confirm a lease.
fn settle(_root_dir: &Path) {
    std::thread::sleep(CONFIG_SETTLE);
}

/// The longest `[fetch] poll_seconds` a wait is counted from: a year, which can still
/// be added to the time it is now.
pub const LONGEST_POLL_SECONDS: u64 = 365 * 86_400;

/// How long a repository that has now failed `count + 1` times in a row waits for its
/// next try (the reference's `Indexer::backoff`): `poll_seconds`, at least 1 and at
/// most [`LONGEST_POLL_SECONDS`], times 1, 2, 4, 8, ... up to
/// [`LONGEST_BACKOFF_SECONDS`] (or that `poll_seconds`, if it is longer).
pub fn backoff_seconds(poll_seconds: u64, count: u32) -> u64 {
    let poll = poll_seconds.clamp(1, LONGEST_POLL_SECONDS);
    let longest = LONGEST_BACKOFF_SECONDS.max(poll);
    poll.saturating_mul(1u64 << count.min(10)).min(longest)
}

impl<L: Lister> Indexer<L> {
    /// An indexer that follows a list of its own.
    pub fn new(
        root_dir: &Path,
        config: &Config,
        background: Arc<Background>,
        lease: Option<Lease>,
        lister: L,
        log: fn(&str),
    ) -> Indexer<L> {
        let follow = Arc::new(Follow::new(root_dir, config));
        Indexer::sharing(root_dir, config, background, lease, lister, log, follow)
    }

    /// An indexer that follows `follow`, the list its server's sessions follow.
    pub fn sharing(
        root_dir: &Path,
        config: &Config,
        background: Arc<Background>,
        lease: Option<Lease>,
        lister: L,
        log: fn(&str),
        follow: Arc<Follow>,
    ) -> Indexer<L> {
        Indexer {
            root_dir: root_dir.to_path_buf(),
            config: config.clone(),
            background,
            lease,
            follow,
            refused: None,
            capture_error: None,
            current: true,
            confirmed: false,
            lister,
            log,
            synced: false,
            last_poll: None,
            at_once: false,
            changed: BTreeSet::new(),
            unlisted: false,
            failing: BTreeMap::new(),
            vault: None,
            noted: Vec::new(),
            between_looks: settle,
        }
    }

    fn poll_every(&self) -> Duration {
        Duration::from_secs(self.config.poll_seconds.max(1))
    }

    /// The pause between two ticks.
    fn tick_length(&self) -> Duration {
        Duration::from_secs(self.config.poll_seconds.clamp(1, VAULT_CHECK_SECONDS))
    }

    fn poll_due(&self) -> bool {
        match self.last_poll {
            None => true,
            Some(at) => at.elapsed() >= self.poll_every(),
        }
    }

    /// Ticks until stopped; the lease is given back before the thread says it ended.
    pub fn run(mut self) {
        loop {
            if self.background.stopped() {
                break;
            }
            self.tick();
            if self.background.wait(self.tick_length()) {
                break;
            }
        }
        self.lease = None;
        self.background.end();
    }

    /// One turn of the loop.
    pub fn tick(&mut self) {
        let mut lost = false;
        if let Some(lease) = &self.lease {
            lost = !lease.still_held();
        }
        if lost {
            // `index/` was deleted under this process, lock file included. Whoever
            // locks the new file is the indexer now; this process asks like any other.
            (self.log)(
                "the lock file of the indexer lease is gone; giving the lease up and asking again",
            );
            self.lease = None;
            self.confirmed = false;
            self.background.set_indexer(false);
            self.synced = false;
            self.at_once = true;
            // Should this process be the next holder, it builds everything again,
            // whatever failed before; and should it be another, this one does not see
            // which of them recover.
            self.failing.clear();
        }
        self.follow_config();
        if self.lease.is_none() {
            match Lease::try_acquire(&self.root_dir) {
                Ok(Some(lease)) => {
                    self.lease = Some(lease);
                    // Read under the lease: from now on nobody else indexes.
                    self.confirmed = false;
                    self.follow_config();
                }
                Ok(None) => {
                    // Its holder catches up; a full pass comes first if this process
                    // ever takes over.
                    self.caught_up();
                    return;
                }
                Err(e) => {
                    self.caught_up();
                    (self.log)(&format!(
                        "could not ask for the indexer lease: {}",
                        e.message
                    ));
                    return;
                }
            }
        }
        // Not even a vault pass before that. Another process may be able to read the
        // file, so the lease is free until the next tick.
        if !self.confirmed {
            if !self.confirm_lease() {
                self.lease = None;
                self.caught_up();
                return;
            }
            (self.log)("took the indexer lease; this process indexes now");
        }
        let error = crate::capture::maintain(&self.root_dir, &self.config, false).err();
        if self.capture_error != error {
            self.capture_error = error;
            if let Some(reason) = error {
                (self.log)(reason);
            }
        }
        if !self.synced {
            // A first pass that failed is tried again at the pace of the poll, not at
            // every tick: it fetches every repository. One with a very long poll does
            // not wait as long for what is owed.
            let long = match self.last_poll {
                Some(at) => at.elapsed() >= Duration::from_secs(LONGEST_BACKOFF_SECONDS),
                None => false,
            };
            if self.at_once || self.poll_due() || long {
                self.first_sync();
            }
            // The vault does not wait for a first pass that keeps failing.
            if !self.synced && !self.background.stopped() {
                self.check_vault();
            }
            return;
        }
        self.sync_changed();
        // Unless that failed and a full pass is owed: a later tick does it.
        if self.synced && self.poll_due() {
            self.poll();
        }
        self.retry();
        self.check_vault();
    }

    /// Confirms the list under the lease this process holds ([`Indexer::confirm`]).
    /// Only then is the process the indexer, for its sessions too. False without a
    /// lease, and when the lock file went during the pause.
    pub fn confirm_lease(&mut self) -> bool {
        if self.lease.is_none() {
            return false;
        }
        if self.confirm() {
            let held = match &self.lease {
                Some(lease) => lease.still_held(),
                None => false,
            };
            if held {
                self.background.set_indexer(true);
                self.confirmed = true;
            }
        }
        self.confirmed
    }

    /// Whether the list in force is that of the file, now and again after a pause: a
    /// file that is being saved can hold, for a moment, just what this process knew
    /// before. What it found before it had the lease counts for neither look.
    fn confirm(&mut self) -> bool {
        let list = match self.confirm_first() {
            Some(list) => list,
            None => return false,
        };
        (self.between_looks)(&self.root_dir);
        self.confirm_second(&list)
    }

    /// The first look of [`Indexer::confirm`]: the list in force, when it is the
    /// file's.
    pub(crate) fn confirm_first(&mut self) -> Option<Vec<RepoConfig>> {
        self.follow_config();
        if !self.current {
            return None;
        }
        Some(self.config.repos.clone())
    }

    /// The second look of [`Indexer::confirm`], after the pause.
    pub(crate) fn confirm_second(&mut self, list: &[RepoConfig]) -> bool {
        self.follow_config();
        self.current && self.config.repos == list
    }

    /// Reads `exograph.toml` again ([`Follow::refresh`]) and notes what the passes of
    /// this tick have to catch up with. A process without the lease does it too: its
    /// list is current when it takes the lease over.
    fn follow_config(&mut self) {
        let before = self.config.repos.clone();
        let looked = self.follow.refresh(&mut self.config.repos);
        self.current = looked.current;
        if looked.refused != self.refused {
            match &looked.refused {
                Some(why) => (self.log)(&format!(
                    "exograph.toml changed and cannot be used, so the last good one stays in force: {why}"
                )),
                None => (self.log)("exograph.toml can be used again"),
            }
            self.refused = looked.refused;
        }
        let changes = looked.changes;
        if changes.is_empty() {
            return;
        }
        (self.log)(&format!(
            "the repositories of exograph.toml changed: {} added or changed, {} removed",
            changes.changed.len(),
            changes.removed.len()
        ));
        let mut ids: Vec<&String> =
            Vec::with_capacity(changes.changed.len().saturating_add(changes.removed.len()));
        for id in &changes.changed {
            ids.push(id);
        }
        for id in &changes.removed {
            ids.push(id);
        }
        for id in ids {
            let mut old_url: Option<&str> = None;
            for repo in &before {
                if repo.id == *id {
                    old_url = Some(repo.url.as_str());
                }
            }
            let new_url = match self.config.repo(id) {
                Some(repo) => Some(repo.url.as_str()),
                None => None,
            };
            if old_url != new_url {
                // What is known of it was of another remote, or nobody asks.
                self.failing.remove(id);
            } else if let Some(failing) = self.failing.get_mut(id) {
                // The same remote is asked for other refs: at once.
                *failing = (0, Instant::now());
            }
        }
        // A pass that failed waits for the poll; one over a new list does not.
        self.at_once = true;
        if !changes.removed.is_empty() {
            self.unlisted = true;
        }
        for id in &changes.removed {
            self.changed.remove(id);
        }
        for id in changes.changed {
            self.changed.insert(id);
        }
    }

    /// Forgets the config changes a pass has caught up with.
    fn caught_up(&mut self) {
        self.changed.clear();
        self.unlisted = false;
    }

    /// Syncs what `exograph.toml` added or changed, and drops from the index what it no
    /// longer lists, without waiting for the next poll.
    fn sync_changed(&mut self) {
        let mut ids: Vec<String> = Vec::with_capacity(self.changed.len());
        for id in &self.changed {
            if self.config.repo(id).is_some() {
                ids.push(id.clone());
            }
        }
        if ids.is_empty() && !self.unlisted {
            return;
        }
        self.at_once = false;
        // Unless this pass does its work, a full one is owed, at the pace of the poll,
        // as after a first pass that failed.
        self.caught_up();
        self.synced = false;
        let polled = self.last_poll.replace(Instant::now());
        if self.sync(&ids) {
            self.synced = true;
            self.last_poll = polled;
        }
    }

    fn first_sync(&mut self) {
        self.at_once = false;
        self.last_poll = Some(Instant::now());
        // One that failed lately waits for its turn ([`Indexer::retry`]), so that a
        // remote which stalls does not hold up a pass that is owed for another reason.
        let now = Instant::now();
        let mut ids: Vec<String> = Vec::with_capacity(self.config.repos.len());
        for repo in &self.config.repos {
            let waits = match self.failing.get(&repo.id) {
                Some((_, retry_at)) => *retry_at > now,
                None => false,
            };
            if !waits {
                ids.push(repo.id.clone());
            }
        }
        if self.sync(&ids) {
            self.caught_up();
            self.synced = true;
            self.last_poll = Some(Instant::now());
        }
    }

    fn poll(&mut self) {
        self.last_poll = Some(Instant::now());
        // A repository that failed is not asked here: it is tried again on its own
        // schedule ([`Indexer::retry`]).
        let mut skip: Vec<String> = Vec::new();
        for id in self.failing.keys() {
            skip.push(id.clone());
        }
        let polled = match &self.lease {
            Some(lease) => {
                remote::poll(&self.root_dir, &self.config, lease, &skip, &mut self.lister)
            }
            None => return,
        };
        let Polled { behind, failed } = polled;
        for (repo_id, message) in &failed {
            (self.log)(&format!("could not ask the remote of {repo_id}: {message}"));
            self.note_outcome(repo_id, true);
        }
        if !behind.is_empty() {
            // A pass that could not do all its work leaves a full one owed, as after a
            // first pass that failed (the reference's `Indexer::poll`).
            self.synced = self.sync(&behind);
        }
    }

    /// Syncs the first failing repository whose next try is due, if any.
    fn retry(&mut self) {
        if self.background.stopped() {
            return;
        }
        let now = Instant::now();
        let mut due: Option<String> = None;
        for (id, (_, retry_at)) in &self.failing {
            if *retry_at <= now {
                due = Some(id.clone());
                break;
            }
        }
        if let Some(id) = due {
            self.sync_repos(&[id]);
        }
    }

    /// Syncs the repositories named, in config order, then the vaults, and deletes the
    /// index of each repository the config no longer lists. False when it was stopped,
    /// the vaults could not be indexed or such an index could not be deleted. Nothing
    /// is deleted in a pass whose vaults could not be indexed, as the reference's pass
    /// ends at that failure: the pass stays owed, and the one that works deletes.
    fn sync(&mut self, ids: &[String]) -> bool {
        self.sync_repos(ids);
        if self.background.stopped() {
            return false;
        }
        let mut done = true;
        if let Err(e) = sync::sync_vault(&self.root_dir, &self.config) {
            (self.log)(&format!("could not index the vault: {}", e.message));
            return false;
        }
        let removed = match &self.lease {
            Some(lease) => sync::remove_unlisted(&self.root_dir, &self.config, lease),
            None => return false,
        };
        if let Err(e) = removed {
            (self.log)(&format!(
                "could not remove the index of a repository that is no longer listed: {}",
                e.message
            ));
            done = false;
        }
        done
    }

    fn sync_repos(&mut self, ids: &[String]) {
        let mut repos: Vec<RepoConfig> = Vec::new();
        for repo in &self.config.repos {
            if ids.contains(&repo.id) {
                repos.push(repo.clone());
            }
        }
        for repo in &repos {
            if self.background.stopped() {
                return;
            }
            let lease = match &self.lease {
                Some(lease) => lease,
                None => return,
            };
            let done = sync::sync_one(
                &self.root_dir,
                &self.config,
                lease,
                repo,
                self.lister.fetcher(),
            );
            self.report(&done);
            self.note_outcome(&done.repo_id, done.error.is_some());
        }
    }

    /// Logs what a sync of one repository did, as the reference's `sync_one` does.
    fn report(&mut self, done: &RepoSync) {
        if let Some(e) = &done.error {
            (self.log)(&format!("could not sync {}: {e}", done.repo_id));
            return;
        }
        if let Some(note) = &done.unfetched {
            if !self.noted.contains(&done.repo_id) {
                self.noted.push(done.repo_id.clone());
                (self.log)(note);
            }
        }
        let mut moved = 0usize;
        for r in &done.refs {
            if r.moved() {
                moved += 1;
            }
        }
        if moved > 0 || done.cloned {
            (self.log)(&format!(
                "indexed {}: {moved} ref(s) moved, {} new file content(s)",
                done.repo_id, done.new_blobs
            ));
        }
    }

    /// Notes which repositories failed and which recovered. One that keeps failing
    /// is tried less and less often ([`backoff_seconds`]).
    fn note_outcome(&mut self, repo_id: &str, failed: bool) {
        if !failed {
            self.failing.remove(repo_id);
            return;
        }
        let count = match self.failing.get(repo_id) {
            Some((count, _)) => *count,
            None => 0,
        };
        let wait = backoff_seconds(self.config.poll_seconds, count);
        let now = Instant::now();
        let retry_at = match now.checked_add(Duration::from_secs(wait)) {
            Some(at) => at,
            None => now,
        };
        self.failing
            .insert(repo_id.to_string(), (count.saturating_add(1), retry_at));
    }

    /// Replaces what asks the remotes.
    #[cfg(test)]
    pub(crate) fn set_lister(&mut self, lister: L) {
        self.lister = lister;
    }

    /// Makes the next tick poll the remotes, whenever the last poll was.
    #[cfg(test)]
    pub(crate) fn poll_next_tick(&mut self) {
        self.last_poll = None;
    }

    /// What is owed: whether the first pass is still to do, how many repositories the
    /// config added or changed since the last pass over them, and whether an index
    /// that is no longer listed may be on disk.
    #[cfg(test)]
    pub(crate) fn owed(&self) -> (bool, usize, bool) {
        (!self.synced, self.changed.len(), self.unlisted)
    }

    /// How often in a row a repository has failed.
    #[cfg(test)]
    pub(crate) fn failures(&self, repo_id: &str) -> u32 {
        match self.failing.get(repo_id) {
            Some((count, _)) => *count,
            None => 0,
        }
    }

    /// Takes the stored stamp for the one it knows, and as the stamp the files have.
    #[cfg(test)]
    pub(crate) fn take_stamp(&mut self) {
        let stored = std::fs::read_to_string(store::vault_stamp_path(&self.root_dir)).unwrap();
        self.vault
            .as_mut()
            .unwrap()
            .take_stamp(&self.root_dir, &stored);
    }

    /// How many files the vault checks read again since the vaults were last indexed.
    #[cfg(test)]
    pub(crate) fn reread(&self) -> u64 {
        match &self.vault {
            Some(vault) => vault.files.reread(),
            None => 0,
        }
    }

    #[cfg(test)]
    pub(crate) fn has_lease(&self) -> bool {
        self.lease.is_some()
    }

    /// Puts `between` where the pause between the two looks of a confirmation is.
    #[cfg(test)]
    pub(crate) fn between_looks(&mut self, between: fn(&Path)) {
        self.between_looks = between;
    }

    /// Repositories that failed lately and are not due for another try yet.
    pub fn backing_off(&self) -> Vec<String> {
        let now = Instant::now();
        let mut out = Vec::new();
        for (id, (_, retry_at)) in &self.failing {
            if *retry_at > now {
                out.push(id.clone());
            }
        }
        out
    }

    /// Indexes the vaults when their files are not the ones the stored index was
    /// built from, or that index is not the one its stamp was written for. Only its
    /// length is compared here, on every tick; a session compares its digest too.
    fn check_vault(&mut self) {
        let stored =
            std::fs::read_to_string(store::vault_stamp_path(&self.root_dir)).unwrap_or_default();
        let index = std::fs::metadata(store::vault_index_path(&self.root_dir));
        let look = crate::notes::look(&self.root_dir);
        let known = match &self.vault {
            Some(vault) => vault.is_of(&stored),
            None => false,
        };
        if !known {
            self.vault = Stored::parse(&stored, &look);
        }
        let current = match (&mut self.vault, index) {
            (Some(vault), Ok(index)) => {
                index.is_file()
                    && index.len() == vault.index_len
                    && vault.files.are_unchanged(&self.root_dir, &look)
            }
            _ => false,
        };
        if current {
            return;
        }
        if let Err(e) = sync::sync_vault(&self.root_dir, &self.config) {
            (self.log)(&format!("could not index the vault: {}", e.message));
        }
    }
}
