//! The background work of a server process: the reference's indexer thread
//! (`src/mcp/server.rs`, `Indexer`).
//!
//! ```text
//! serve
//! └── the indexer thread
//!     ├── with the lease:   sync everything once, then every tick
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

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use exo_config::{Config, RepoConfig};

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
    start_with(root_dir, config, Fetcher::new())
}

pub(crate) fn start_with(
    root_dir: &Path,
    config: &Config,
    mut fetcher: Fetcher,
) -> Arc<Background> {
    let background = Arc::new(Background::default());
    let lease = match Lease::try_acquire(root_dir) {
        Ok(lease) => lease,
        Err(e) => {
            log_stderr(&format!("could not ask for the indexer lease: {}", e.message));
            None
        }
    };
    background.set_indexer(lease.is_some());
    fetcher.background = Some(background.clone());
    let indexer = Indexer::new(
        root_dir,
        config,
        background.clone(),
        lease,
        fetcher,
        log_stderr,
    );
    let thread = std::thread::Builder::new().name("exograph-indexer".to_string()).spawn(move || indexer.run());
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
    /// Asks the remotes, and clones and fetches mirrors when it is a [`Fetcher`].
    lister: L,
    log: fn(&str),
    /// True once every repository and the vaults went through a first pass.
    synced: bool,
    last_poll: Option<Instant>,
    /// Repositories whose last sync or remote check failed: how often in a row, and
    /// when to try again.
    failing: BTreeMap<String, (u32, Instant)>,
    /// Repositories whose note "indexed as it is on disk" was already logged.
    noted: Vec<String>,
}

impl<L: Lister> Indexer<L> {
    pub fn new(
        root_dir: &Path,
        config: &Config,
        background: Arc<Background>,
        lease: Option<Lease>,
        lister: L,
        log: fn(&str),
    ) -> Indexer<L> {
        Indexer {
            root_dir: root_dir.to_path_buf(),
            config: config.clone(),
            background,
            lease,
            lister,
            log,
            synced: false,
            last_poll: None,
            failing: BTreeMap::new(),
            noted: Vec::new(),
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
            (self.log)("the lock file of the indexer lease is gone; giving the lease up and asking again");
            self.lease = None;
            self.background.set_indexer(false);
            self.synced = false;
            self.last_poll = None;
        }
        if self.lease.is_none() {
            match Lease::try_acquire(&self.root_dir) {
                Ok(Some(lease)) => {
                    self.lease = Some(lease);
                    self.background.set_indexer(true);
                    (self.log)("took the indexer lease; this process indexes now");
                }
                Ok(None) => return,
                Err(e) => {
                    (self.log)(&format!("could not ask for the indexer lease: {}", e.message));
                    return;
                }
            }
        }
        if !self.synced {
            // A first pass that failed is tried again at the pace of the poll, not at
            // every tick: it fetches every repository.
            if self.poll_due() {
                self.first_sync();
            }
            // The vault does not wait for a first pass that keeps failing.
            if !self.synced && !self.background.stopped() {
                self.check_vault();
            }
            return;
        }
        if self.poll_due() {
            self.poll();
        }
        self.retry();
        self.check_vault();
    }

    fn first_sync(&mut self) {
        self.last_poll = Some(Instant::now());
        let mut ids: Vec<String> = Vec::with_capacity(self.config.repos.len());
        for repo in &self.config.repos {
            ids.push(repo.id.clone());
        }
        if self.sync(&ids) {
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
            Some(lease) => remote::poll(&self.root_dir, &self.config, lease, &skip, &mut self.lister),
            None => return,
        };
        let Polled { behind, failed } = polled;
        for (repo_id, message) in &failed {
            (self.log)(&format!("could not ask the remote of {repo_id}: {message}"));
            self.note_outcome(repo_id, true);
        }
        if !behind.is_empty() {
            self.sync(&behind);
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

    /// Syncs the repositories named, in config order, then the vaults. False when it
    /// was stopped or the vaults could not be indexed.
    fn sync(&mut self, ids: &[String]) -> bool {
        self.sync_repos(ids);
        if self.background.stopped() {
            return false;
        }
        match sync::sync_vault(&self.root_dir, &self.config) {
            Ok(_) => true,
            Err(e) => {
                (self.log)(&format!("could not index the vault: {}", e.message));
                false
            }
        }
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
            let done = sync::sync_one(&self.root_dir, &self.config, lease, repo, self.lister.fetcher());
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
    /// is tried less and less often: `poll_seconds` times 2, 4, 8, ... up to
    /// [`LONGEST_BACKOFF_SECONDS`] (or `poll_seconds`, if that is longer).
    fn note_outcome(&mut self, repo_id: &str, failed: bool) {
        if !failed {
            self.failing.remove(repo_id);
            return;
        }
        let poll = self.config.poll_seconds.max(1);
        let count = match self.failing.get(repo_id) {
            Some((count, _)) => *count,
            None => 0,
        };
        let longest = LONGEST_BACKOFF_SECONDS.max(poll);
        let wait = poll.saturating_mul(1u64 << count.min(10)).min(longest);
        let now = Instant::now();
        let retry_at = match now.checked_add(Duration::from_secs(wait)) {
            Some(at) => at,
            None => now,
        };
        self.failing.insert(repo_id.to_string(), (count.saturating_add(1), retry_at));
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
        let stored = std::fs::read_to_string(store::vault_stamp_path(&self.root_dir)).unwrap_or_default();
        let index = std::fs::metadata(store::vault_index_path(&self.root_dir));
        let current = match (crate::notes::stored_len(&stored, &crate::notes::vault_stamp(&self.root_dir)), index) {
            (Some(len), Ok(index)) => index.is_file() && index.len() == len,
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
