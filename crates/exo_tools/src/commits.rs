//! Hosted commits (contract 7.7): in hosted mode the server is the only writer of every
//! vault of the root, and commits what it has written to the vault's git, at most every
//! `[hosted] commit_seconds`, with the write ids in the commit message. The reference's
//! `src/mcp/commits.rs`.
//!
//! ```text
//! a note_append over HTTP        marks its vault
//! every commit_seconds           for each marked vault, with writes held off:
//!                                  git add -A, but not temporary files
//!                                  the write ids: the write-log lines the commit adds
//!                                  git commit, one `Exograph-Write: <id>` trailer each
//! ```
//!
//! When the server stops, the thread commits once more, after the last write.
//!
//! What is committed is read from the vault, not remembered: the ids are those of the
//! write-log lines the staged change adds, so writes made before a restart, or through a
//! local server before hosting began, go into the next commit with their ids. At start
//! every vault is marked once for that reason.
//!
//! git is run through a [`VaultGit`], which the program supplies: Rattle's std starts no
//! process. Without one nothing is committed.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant, SystemTime};

use exo_access::VaultId;
use exo_config::Config;
use exo_json::Value;
use exo_write::store::{Root, RootState};

/// Runs `git` in the vault at the path with the arguments, and gives what it printed.
/// It must act on that directory's own repository or on none, run no hook and start no
/// file-system monitor whatever the vault's git config says (contract 7.7), and end
/// within a minute. `Err` is one line on what went wrong.
pub type VaultGit = fn(&Path, &[&str]) -> Result<Vec<u8>, String>;

/// How long a stopping server waits for the writes under way, once it has stopped
/// waiting for its calls.
pub const WRITE_GRACE: Duration = Duration::from_secs(10);

/// Who commits: the server, not the authors of the lines, who are in the write log.
const COMMITTER: [&str; 6] = [
    "-c",
    "user.name=exograph",
    "-c",
    "user.email=exograph@localhost",
    "-c",
    "commit.gpgsign=false",
];

/// The trailer each write id is given in a commit message.
pub const WRITE_TRAILER: &str = "Exograph-Write";

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    match mutex.lock() {
        Ok(guard) => guard,
        Err(poisoned) => poisoned.into_inner(),
    }
}

/// The vaults written since their last commit, and the lock writes and commits take.
#[derive(Debug, Default)]
pub struct Pending {
    vaults: Mutex<BTreeSet<VaultId>>,
    writing: Mutex<()>,
    /// For each vault whose last commit failed: how many commit ticks in a row failed.
    failures: Mutex<BTreeMap<String, u64>>,
}

impl Pending {
    pub fn new() -> Pending {
        Pending::default()
    }

    /// Held by every hosted write for the whole call, and by the commit tick, so that
    /// writes run one at a time and no write is half made while git looks. Reads do not
    /// take it.
    pub fn writing(&self) -> MutexGuard<'_, ()> {
        lock(&self.writing)
    }

    /// Marks `vault` as written.
    pub fn mark(&self, vault: VaultId) {
        lock(&self.vaults).insert(vault);
    }

    /// Marks the vault whose id is `text`, when it is one.
    pub fn mark_text(&self, text: &str) {
        if let Ok(vault) = VaultId::parse(text) {
            self.mark(vault);
        }
    }

    /// The marked vaults, by kind and then by name; none is marked afterwards.
    pub fn take(&self) -> Vec<VaultId> {
        let taken = core::mem::take(&mut *lock(&self.vaults));
        let mut out = Vec::with_capacity(taken.len());
        for vault in taken {
            out.push(vault);
        }
        out
    }

    /// Notes how the commit of `vault` went: a failure adds one to its count, anything
    /// else clears it.
    pub fn note_commit(&self, vault: &VaultId, failed: bool) {
        let mut failures = lock(&self.failures);
        let name = vault.to_string();
        if failed {
            let before = match failures.get(&name) {
                Some(n) => *n,
                None => 0,
            };
            failures.insert(name, before.saturating_add(1));
        } else {
            failures.remove(&name);
        }
    }

    /// The commit ticks in a row that failed for each of `vaults`, summed: what `status`
    /// reports as `vault.failed_commits`. 0 when every last commit succeeded.
    pub fn failed_commits(&self, vaults: &[String]) -> u64 {
        let failures = lock(&self.failures);
        let mut sum = 0u64;
        for vault in vaults {
            if let Some(n) = failures.get(vault) {
                sum = sum.saturating_add(*n);
            }
        }
        sum
    }
}

/// The ids of the write-log lines that `diff` (a unified diff of `.exograph/writes`)
/// adds, in diff order.
pub fn added_write_ids(diff: &str) -> Vec<String> {
    let mut ids = Vec::new();
    for line in diff.lines() {
        if line.starts_with("+++") {
            continue;
        }
        let added = match line.strip_prefix('+') {
            Some(added) => added,
            None => continue,
        };
        if let Ok(Value::Object(entry)) = exo_json::parse(added) {
            if let Some(Value::String(id)) = entry.get("id") {
                ids.push(id.clone());
            }
        }
    }
    ids
}

/// The message of a commit of `ids`.
pub fn message(ids: &[String]) -> String {
    let mut text = match ids.len() {
        0 => "exograph: vault changes without a write id".to_string(),
        1 => "exograph: 1 write".to_string(),
        n => format!("exograph: {n} writes"),
    };
    if !ids.is_empty() {
        text.push_str("\n\n");
        for id in ids {
            text.push_str(&format!("{WRITE_TRAILER}: {id}\n"));
        }
    }
    text
}

/// Commits everything changed in the vault at `dir` (contract 7.7). `Ok(None)` when
/// there is nothing to commit, or `dir` is not a git working tree of its own (a vault
/// made by hand); else the write ids the commit names.
pub fn commit_vault(git: VaultGit, dir: &Path) -> Result<Option<Vec<String>>, String> {
    // Without its own `.git`, git would find a repository further up, such as one the
    // root sits in, and commit there.
    if !dir.join(".git").exists() {
        return Ok(None);
    }
    // A writer killed before its rename leaves a temporary file beside the note; it is
    // the server's own and never a file of the vault, so it is not staged.
    let excludes = exo_write::fsio::temp_name_excludes();
    git(
        dir,
        &[
            "add",
            "-A",
            "--",
            ".",
            excludes[0].as_str(),
            excludes[1].as_str(),
        ],
    )?;
    if git(dir, &["diff", "--cached", "--name-only", "-z"])?.is_empty() {
        return Ok(None);
    }
    let diff = git(
        dir,
        &[
            "diff",
            "--cached",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--unified=0",
            "--",
            ".exograph/writes",
        ],
    )?;
    let ids = added_write_ids(&String::from_utf8_lossy(&diff));
    let text = message(&ids);
    let mut args: Vec<&str> = COMMITTER.to_vec();
    args.extend_from_slice(&["commit", "-q", "--no-verify", "-m", text.as_str()]);
    git(dir, &args)?;
    Ok(Some(ids))
}

/// Commits each pending vault of `root`, holding [`Pending::writing`], the lock every
/// write takes, so no write is half made while git looks. A vault that fails stays
/// pending.
pub fn commit_pending(git: VaultGit, root: &Root<'_>, pending: &Pending, log: fn(&str)) {
    if lock(&pending.vaults).is_empty() {
        return;
    }
    let _writes = pending.writing();
    for vault in pending.take() {
        let dir = match root.vault_dir_of(&vault) {
            Some(dir) => dir,
            None => continue,
        };
        match commit_vault(git, &dir) {
            Ok(Some(ids)) => {
                pending.note_commit(&vault, false);
                let s = if ids.len() == 1 { "" } else { "s" };
                log(&format!(
                    "committed {} write{s} to vault {vault}",
                    ids.len()
                ));
            }
            Ok(None) => pending.note_commit(&vault, false),
            Err(e) => {
                pending.note_commit(&vault, true);
                log(&format!(
                    "could not commit vault {vault}, will retry: git: {e}"
                ));
                pending.mark(vault);
            }
        }
    }
}

/// True when the vault at `dir` has a `.git/index.lock` older than `started`.
fn is_stale(dir: &Path, started: SystemTime) -> bool {
    let modified = match std::fs::symlink_metadata(dir.join(".git/index.lock")) {
        Ok(meta) => meta.modified(),
        Err(_) => return false,
    };
    match modified {
        Ok(modified) => modified < started,
        Err(_) => false,
    }
}

/// Removes the `.git/index.lock` of each vault of `root` that is older than `started`,
/// the moment this server started, with a log line for each, holding the root's write
/// lock (`<root>/.lock`) meanwhile. git leaves that file when it is stopped in the middle
/// of a commit, and every later commit of the vault fails on it. A git this server runs
/// starts after `started`, and no other writer of the root runs git in a vault, so a lock
/// that old belongs to a git that is gone. A newer one is left alone. Returns the vaults
/// whose lock was removed.
pub fn remove_stale_index_locks(
    root: &Root<'_>,
    started: SystemTime,
    log: fn(&str),
) -> Vec<VaultId> {
    let (vaults, _, _) = exo_notes::load::vaults_on_disk(root);
    let mut removed = Vec::new();
    if !vaults.iter().any(|(_, dir)| is_stale(dir, started)) {
        return removed;
    }
    let _lock = match exo_write::fsio::WriteLock::acquire(root) {
        Ok(lock) => lock,
        Err(e) => {
            log(&format!(
                "could not take the write lock to look for stale git locks: {e}"
            ));
            return removed;
        }
    };
    for (vault, dir) in vaults {
        if !is_stale(&dir, started) {
            continue;
        }
        match std::fs::remove_file(dir.join(".git/index.lock")) {
            Ok(()) => {
                log(&format!(
                    "removed .git/index.lock of vault {vault}: it is older than this server, so the git that left it is gone"
                ));
                removed.push(vault);
            }
            Err(e) => log(&format!(
                "could not remove the stale .git/index.lock of vault {vault}: {e}"
            )),
        }
    }
    removed
}

/// The request to stop, which the commit thread sleeps on.
#[derive(Default)]
struct Stop {
    asked: Mutex<bool>,
    changed: Condvar,
}

impl Stop {
    fn ask(&self) {
        *lock(&self.asked) = true;
        self.changed.notify_all();
    }

    /// Sleeps for `timeout`, or until asked to stop. True when asked.
    fn wait(&self, timeout: Duration) -> bool {
        let started = Instant::now();
        let mut asked = lock(&self.asked);
        loop {
            if *asked {
                return true;
            }
            let left = timeout.saturating_sub(started.elapsed());
            if left.is_zero() {
                return false;
            }
            asked = match self.changed.wait_timeout(asked, left) {
                Ok((guard, _)) => guard,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
    }
}

/// What the sessions of one HTTP server share: the write gate, and, when the program can
/// run git, what is to be committed and the thread that commits it.
pub struct Hosting {
    pub root_state: Arc<RootState>,
    /// `None` when nothing is committed.
    pub pending: Option<Arc<Pending>>,
    root_dir: PathBuf,
    config: exo_write::Config,
    log: fn(&str),
    stop: Arc<Stop>,
    thread: Mutex<Option<std::thread::JoinHandle<()>>>,
}

/// Starts hosting `root_dir`. `git` is the git to run and the time this process started.
/// With one, removes the git locks older than that time, marks every vault, and starts
/// the thread that commits every `[hosted] commit_seconds`.
pub fn start(
    root_dir: &Path,
    config: &Config,
    git: Option<(VaultGit, SystemTime)>,
    log: fn(&str),
) -> Hosting {
    let mut hosting = Hosting {
        root_state: Arc::new(RootState::new()),
        pending: None,
        root_dir: root_dir.to_path_buf(),
        config: config.write_config(),
        log,
        stop: Arc::new(Stop::default()),
        thread: Mutex::new(None),
    };
    let (git, started) = match git {
        Some(git) => git,
        None => return hosting,
    };
    let pending = Arc::new(Pending::new());
    match Root::open(root_dir, &hosting.config, &hosting.root_state) {
        Ok(root) => {
            remove_stale_index_locks(&root, started, log);
            // What was written before this process started is committed at the first tick.
            let (vaults, _, _) = exo_notes::load::vaults_on_disk(&root);
            for (vault, _) in vaults {
                pending.mark(vault);
            }
        }
        Err(e) => log(&format!("could not look for vaults to commit: {e}")),
    }
    let every = Duration::from_secs(config.commit_seconds);
    let marks = pending.clone();
    let stop = hosting.stop.clone();
    let state = hosting.root_state.clone();
    let write_config = hosting.config.clone();
    let dir = hosting.root_dir.clone();
    let thread = std::thread::Builder::new()
        .name("exograph-commits".to_string())
        .spawn(move || {
            loop {
                let last = stop.wait(every);
                match Root::open(&dir, &write_config, &state) {
                    Ok(root) => commit_pending(git, &root, &marks, log),
                    Err(e) => log(&format!("could not commit hosted writes: {e}")),
                }
                if last {
                    break;
                }
            }
        });
    match thread {
        Ok(thread) => hosting.thread = Mutex::new(Some(thread)),
        Err(e) => log(&format!(
            "could not start the thread that commits hosted writes: {e}"
        )),
    }
    hosting.pending = Some(pending);
    hosting
}

/// Closes the writes through `state`: one that has not begun refuses before it writes
/// anything, and one under way is waited for up to `grace`.
pub fn end_writes(
    root_dir: &Path,
    config: &exo_write::Config,
    state: &RootState,
    grace: Duration,
    log: fn(&str),
) {
    match Root::open(root_dir, config, state) {
        Ok(root) => {
            let writing = root.writes().close(grace);
            if writing > 0 {
                log(&format!(
                    "{writing} write(s) still under way after {} seconds; exiting anyway",
                    grace.as_secs()
                ));
            }
        }
        Err(e) => log(&format!("could not end the writes of this server: {e}")),
    }
}

impl Hosting {
    /// Stops hosting, once the server has waited for its calls: closes the writes, so
    /// that one that has not begun refuses before it writes anything, waits up to
    /// `grace` for one under way, and has every pending vault committed one last time.
    /// Afterwards the writes the server has answered are in the vaults' history, and,
    /// unless one took longer than `grace`, no write is left half made.
    pub fn stop(&self, grace: Duration) {
        end_writes(
            &self.root_dir,
            &self.config,
            &self.root_state,
            grace,
            self.log,
        );
        self.stop.ask();
        let thread = lock(&self.thread).take();
        if let Some(thread) = thread {
            let _ = thread.join();
        }
    }
}
