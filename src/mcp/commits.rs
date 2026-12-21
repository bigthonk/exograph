//! Hosted commits (contract 7.7): in hosted mode the server is the only writer of every
//! vault of the root, and commits what it has written to the vault's git, at most
//! every `[hosted] commit_seconds`, with the write ids in the commit message.
//!
//! ```text
//! a note_append over HTTP        marks its vault
//! every commit_seconds           for each marked vault, with writes held off:
//!                                  git add -A, but not temporary files
//!                                  the write ids: the write-log lines the commit adds
//!                                  git commit, one `Exograph-Write: <id>` trailer each
//! ```
//!
//! When the server stops (SIGTERM or SIGINT), the thread commits once more, after the
//! last write.
//!
//! What is committed is read from the vault, not remembered: the ids are those of the
//! write-log lines the staged change adds, so writes made before a restart, or through a
//! local server before hosting began, go into the next commit with their ids. At start
//! every vault is marked once for that reason.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use serde_json::Value;

use super::server::log;
use crate::access::VaultId;
use crate::error::Result;
use crate::git::{LOCAL_LIMIT, run_git};
use crate::store::Root;

/// Runs git in the vault at `dir`. No hook runs (contract 7.7), whatever the vault's
/// `.git/hooks` or `core.hooksPath` hold, and no file-system monitor is started:
/// [`run_git`] switches both off for every git command. `--no-verify` alone would
/// still run `prepare-commit-msg`, `post-commit` and `reference-transaction`.
fn vault_git<'a>(dir: &Path, args: impl IntoIterator<Item = &'a str>) -> Result<Vec<u8>> {
    run_git(Some(dir), args, None, LOCAL_LIMIT)
}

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

/// The vaults written since their last commit, and the lock writes and commits take.
#[derive(Debug, Default)]
pub(crate) struct Pending {
    vaults: Mutex<BTreeSet<VaultId>>,
    writing: Mutex<()>,
    /// For each vault whose last commit failed: how many commit ticks in a row failed.
    failures: Mutex<BTreeMap<VaultId, u64>>,
}

impl Pending {
    /// Held by every hosted write for the whole call (a UI triage write for its
    /// `note_append` step), and by the commit tick, so that writes run one at a time
    /// and no write is half made while git looks. Reads do not take it.
    pub(crate) fn writing(&self) -> std::sync::MutexGuard<'_, ()> {
        self.writing
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn guard(&self) -> std::sync::MutexGuard<'_, BTreeSet<VaultId>> {
        self.vaults
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Marks `vault` as written.
    pub(crate) fn mark(&self, vault: VaultId) {
        self.guard().insert(vault);
    }

    /// Marks the vault a tool's answer names, when the tool is `note_append`.
    pub(crate) fn mark_written(&self, tool: &str, answer: &Value) {
        if tool != "note_append" {
            return;
        }
        if let Some(vault) = answer
            .get("vault")
            .and_then(Value::as_str)
            .and_then(|text| VaultId::parse(text).ok())
        {
            self.mark(vault);
        }
    }

    pub(crate) fn take(&self) -> BTreeSet<VaultId> {
        std::mem::take(&mut *self.guard())
    }

    fn failures(&self) -> std::sync::MutexGuard<'_, BTreeMap<VaultId, u64>> {
        self.failures
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Notes how the commit of `vault` went: a failure adds one to its count, anything
    /// else clears it.
    pub(crate) fn note_commit(&self, vault: &VaultId, failed: bool) {
        let mut failures = self.failures();
        if failed {
            *failures.entry(vault.clone()).or_insert(0) += 1;
        } else {
            failures.remove(vault);
        }
    }

    /// The commit ticks in a row that failed for each of `vaults`, summed: what
    /// `status` reports as `vault.failed_commits`. 0 when every last commit succeeded.
    pub(crate) fn failed_commits<'a>(&self, vaults: impl IntoIterator<Item = &'a VaultId>) -> u64 {
        let failures = self.failures();
        vaults
            .into_iter()
            .filter_map(|v| failures.get(v))
            .fold(0, |sum, n| sum.saturating_add(*n))
    }
}

/// The ids of the write-log lines that `diff` (a unified diff of `.exograph/writes`)
/// adds, in diff order.
fn added_write_ids(diff: &str) -> Vec<String> {
    diff.lines()
        .filter(|l| !l.starts_with("+++"))
        .filter_map(|l| l.strip_prefix('+'))
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .filter_map(|v| v.get("id").and_then(Value::as_str).map(str::to_string))
        .collect()
}

/// The message of a commit of `ids`.
fn message(ids: &[String]) -> String {
    let subject = match ids.len() {
        0 => "exograph: vault changes without a write id".to_string(),
        1 => "exograph: 1 write".to_string(),
        n => format!("exograph: {n} writes"),
    };
    let mut text = subject;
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
pub(crate) fn commit_vault(dir: &Path) -> Result<Option<Vec<String>>> {
    // Without its own `.git`, git would find a repository further up, such as one the
    // root sits in, and commit there.
    if !dir.join(".git").exists() {
        return Ok(None);
    }
    // A writer killed before its rename leaves a temporary file beside the note; it is
    // the server's own and never a file of the vault, so it is not staged.
    let excludes = crate::vault::temp_name_excludes();
    let mut add = vec!["add", "-A", "--", "."];
    add.extend(excludes.iter().map(String::as_str));
    vault_git(dir, add)?;
    let staged = vault_git(dir, ["diff", "--cached", "--name-only", "-z"])?;
    if staged.is_empty() {
        return Ok(None);
    }
    let diff = vault_git(
        dir,
        [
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
    args.extend(["commit", "-q", "--no-verify", "-m", &text]);
    vault_git(dir, args)?;
    Ok(Some(ids))
}

/// Commits each pending vault of `root`, holding [`Pending::writing`], the lock every
/// write takes, so no write is half made while git looks. A vault that fails stays
/// pending.
fn commit_pending(root: &Root, pending: &Pending) {
    if pending.guard().is_empty() {
        return;
    }
    let _writes = pending.writing();
    let vaults = pending.take();
    for vault in vaults {
        let Some(dir) = root.vault_dir_of(&vault) else {
            continue;
        };
        match commit_vault(&dir) {
            Ok(Some(ids)) => {
                pending.note_commit(&vault, false);
                log(format!(
                    "committed {} write{} to vault {vault}",
                    ids.len(),
                    if ids.len() == 1 { "" } else { "s" }
                ));
            }
            Ok(None) => pending.note_commit(&vault, false),
            Err(e) => {
                pending.note_commit(&vault, true);
                log(format!("could not commit vault {vault}, will retry: {e}"));
                pending.mark(vault);
            }
        }
    }
}

/// Removes the `.git/index.lock` of each vault of `root` that is older than `started`,
/// the moment this server started, with a log line for each, holding the root's write
/// lock (`<root>/.lock`) meanwhile. git leaves that file when it is stopped in the
/// middle of a commit, by a signal to the server's process group, a kill or a power
/// loss, and every later commit of the vault fails on it. A git this server runs
/// starts after `started`, and no other writer of the root runs git in a vault, so a
/// lock that old belongs to a git that is gone. A newer one is left alone. Returns
/// the vaults whose lock was removed.
pub(crate) fn remove_stale_index_locks(root: &Root, started: SystemTime) -> Vec<VaultId> {
    let vaults = root.vaults_on_disk().0;
    let stale = |dir: &Path| {
        std::fs::symlink_metadata(dir.join(".git/index.lock"))
            .and_then(|meta| meta.modified())
            .is_ok_and(|modified| modified < started)
    };
    if !vaults.iter().any(|(_, dir)| stale(dir)) {
        return Vec::new();
    }
    let _lock = match crate::vault::hold_write_lock(root) {
        Ok(lock) => lock,
        Err(e) => {
            log(format!(
                "could not take the write lock to look for stale git locks: {e}"
            ));
            return Vec::new();
        }
    };
    let mut removed = Vec::new();
    for (vault, dir) in vaults {
        if !stale(&dir) {
            continue;
        }
        let lock = dir.join(".git/index.lock");
        match std::fs::remove_file(&lock) {
            Ok(()) => {
                log(format!(
                    "removed .git/index.lock of vault {vault}: it is older than this server, so the git that left it is gone"
                ));
                removed.push(vault);
            }
            Err(e) => log(format!(
                "could not remove the stale .git/index.lock of vault {vault}: {e}"
            )),
        }
    }
    removed
}

/// The thread that commits hosted writes, and what tool calls mark.
pub(crate) struct Committer {
    pub(crate) pending: Arc<Pending>,
    stop: std::sync::mpsc::Sender<()>,
    thread: Option<std::thread::JoinHandle<()>>,
}

impl Committer {
    /// Has the thread commit every pending vault one last time, and waits for it. A
    /// closing server calls it once no write runs any more, so the writes it has
    /// answered are in the vaults' history when it exits.
    pub(crate) fn stop(mut self) {
        let _ = self.stop.send(());
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

/// Starts the thread that commits hosted writes every `[hosted] commit_seconds`, and
/// once more when it is stopped ([`Committer::stop`]).
pub(crate) fn start(root: Root) -> Committer {
    let pending = Arc::new(Pending::default());
    // What was written before this process started is committed at the first tick.
    for (vault, _) in root.vaults_on_disk().0 {
        pending.mark(vault);
    }
    let every = Duration::from_secs(root.config.commit_seconds);
    let marks = pending.clone();
    let (stop, stopped) = std::sync::mpsc::channel::<()>();
    let thread = std::thread::Builder::new()
        .name("exograph-commits".into())
        .spawn(move || {
            loop {
                let last = !matches!(
                    stopped.recv_timeout(every),
                    Err(std::sync::mpsc::RecvTimeoutError::Timeout)
                );
                commit_pending(&root, &marks);
                if last {
                    return;
                }
            }
        });
    let thread = match thread {
        Ok(thread) => Some(thread),
        Err(e) => {
            log(format!(
                "could not start the thread that commits hosted writes: {e}"
            ));
            None
        }
    };
    Committer {
        pending,
        stop,
        thread,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn git(dir: &Path, args: &[&str]) -> String {
        String::from_utf8(run_git(Some(dir), args, None, LOCAL_LIMIT).unwrap()).unwrap()
    }

    #[test]
    fn a_commit_names_the_write_ids_it_adds() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("vault");
        crate::git::init_working_tree(&dir).unwrap();
        assert_eq!(commit_vault(&dir).unwrap(), None, "nothing to commit");

        let log = dir.join(".exograph/writes/2026-12");
        std::fs::create_dir_all(&log).unwrap();
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        std::fs::write(
            log.join("s1.jsonl"),
            "{\"v\":1,\"id\":\"s1.1\"}\n{\"v\":1,\"id\":\"s1.2\"}\n",
        )
        .unwrap();
        assert_eq!(
            commit_vault(&dir).unwrap(),
            Some(vec!["s1.1".to_string(), "s1.2".to_string()])
        );
        let body = git(&dir, &["log", "-1", "--format=%an%n%B"]);
        assert!(body.starts_with("exograph\nexograph: 2 writes\n"), "{body}");
        assert!(
            body.contains("Exograph-Write: s1.1\nExograph-Write: s1.2\n"),
            "{body}"
        );
        assert_eq!(git(&dir, &["status", "--porcelain"]), "");

        // The next commit names only the lines it adds.
        let mut more = std::fs::read_to_string(log.join("s1.jsonl")).unwrap();
        more.push_str("{\"v\":1,\"id\":\"s1.3\"}\n");
        std::fs::write(log.join("s1.jsonl"), more).unwrap();
        std::fs::write(dir.join("a.md"), "# A\n\n- [fact] x\n").unwrap();
        assert_eq!(commit_vault(&dir).unwrap(), Some(vec!["s1.3".to_string()]));
        assert_eq!(git(&dir, &["rev-list", "--count", "HEAD"]).trim(), "2");
        assert_eq!(commit_vault(&dir).unwrap(), None);
    }

    #[cfg(unix)]
    #[test]
    fn a_commit_runs_no_hook() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("vault");
        crate::git::init_working_tree(&dir).unwrap();
        let ran = tmp.path().join("ran");
        std::fs::create_dir(&ran).unwrap();
        // Hooks in the vault's own `.git/hooks`, and in a directory its config names.
        let elsewhere = tmp.path().join("hooks");
        std::fs::create_dir(&elsewhere).unwrap();
        for hook in [
            "pre-commit",
            "prepare-commit-msg",
            "commit-msg",
            "post-commit",
            "reference-transaction",
            "post-index-change",
        ] {
            for (place, hooks) in [
                ("own", dir.join(".git/hooks")),
                ("config", elsewhere.clone()),
            ] {
                let path = hooks.join(hook);
                std::fs::write(
                    &path,
                    format!("#!/bin/sh\ntouch '{}/{place}-{hook}'\n", ran.display()),
                )
                .unwrap();
                std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
            }
        }
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        assert_eq!(commit_vault(&dir).unwrap(), Some(vec![]));
        let mut ran_hooks: Vec<String> = std::fs::read_dir(&ran)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        ran_hooks.sort();
        assert_eq!(ran_hooks, Vec::<String>::new(), "hooks ran");

        git(
            &dir,
            &["config", "core.hooksPath", elsewhere.to_str().unwrap()],
        );
        std::fs::write(dir.join("b.md"), "# B\n").unwrap();
        assert_eq!(commit_vault(&dir).unwrap(), Some(vec![]));
        assert_eq!(std::fs::read_dir(&ran).unwrap().count(), 0, "hooks ran");
        assert_eq!(git(&dir, &["rev-list", "--count", "HEAD"]).trim(), "2");
    }

    /// What a writer killed before its rename leaves, in any directory, is never staged;
    /// a file of another name ending in `.tmp` is the vault's and is committed.
    #[test]
    fn a_commit_leaves_out_the_temporary_files_of_writes() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("vault");
        crate::git::init_working_tree(&dir).unwrap();
        std::fs::create_dir_all(dir.join("projects")).unwrap();
        let leftovers = [
            ".a.md.0123456789ab-0123456789abcdef.tmp",
            "projects/.p.md.0123456789ab-0123456789abcdef.tmp",
            ".exograph-0123456789abcdef.0123456789ab-0123456789abcdef.tmp",
            "projects/.0f1e2d3c.md.author-0123456789abcdef.tmp",
        ];
        for name in leftovers {
            std::fs::write(dir.join(name), "half a note").unwrap();
        }
        assert_eq!(
            commit_vault(&dir).unwrap(),
            None,
            "only leftovers: no commit"
        );

        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        std::fs::write(dir.join("projects/.p.md.draft.tmp"), "the owner's\n").unwrap();
        assert_eq!(commit_vault(&dir).unwrap(), Some(vec![]));
        let tracked = git(&dir, &["ls-files"]);
        assert_eq!(tracked, "a.md\nprojects/.p.md.draft.tmp\n");
        let left = git(&dir, &["status", "--porcelain", "--untracked-files=all"]);
        assert_eq!(left.lines().count(), leftovers.len(), "{left}");
    }

    #[test]
    fn a_directory_that_is_not_its_own_repository_is_left_alone() {
        let tmp = tempfile::tempdir().unwrap();
        crate::git::init_working_tree(&tmp.path().join("outer")).unwrap();
        let inner = tmp.path().join("outer/vaults/person/alice");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join("a.md"), "# A\n").unwrap();
        assert_eq!(commit_vault(&inner).unwrap(), None);
        let outer = tmp.path().join("outer");
        assert!(git(&outer, &["status", "--porcelain"]).contains("vaults/"));
    }

    /// A root whose vault `person/alex` is a git working tree with one note in it.
    fn hosted_root() -> (tempfile::TempDir, crate::store::testkit::TestRoot, VaultId) {
        let tmp = tempfile::tempdir().unwrap();
        let t = crate::store::testkit::TestRoot::new(tmp.path().join("root"), &[]);
        let vault = VaultId::person("alex").unwrap();
        let dir = t.root.vault_dir_of(&vault).unwrap();
        crate::git::init_working_tree(&dir).unwrap();
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        (tmp, t, vault)
    }

    /// A git lock left in a vault fails every commit tick of that vault: each one is
    /// counted, and the vault stays pending. Once a commit goes through, the count is
    /// cleared.
    #[test]
    fn failed_commit_ticks_are_counted_until_one_succeeds() {
        let (_tmp, t, vault) = hosted_root();
        let dir = t.root.vault_dir_of(&vault).unwrap();
        let org = VaultId::parse("org").unwrap();
        std::fs::write(dir.join(".git/index.lock"), "").unwrap();
        let pending = Pending::default();
        for tick in 1..=3 {
            pending.mark(vault.clone());
            commit_pending(&t.root, &pending);
            assert_eq!(pending.failed_commits([&vault]), tick);
            assert_eq!(pending.failed_commits([&vault, &org]), tick);
            assert_eq!(pending.failed_commits([&org]), 0);
            assert_eq!(
                pending.take().into_iter().collect::<Vec<_>>(),
                std::slice::from_ref(&vault)
            );
        }
        std::fs::remove_file(dir.join(".git/index.lock")).unwrap();
        pending.mark(vault.clone());
        commit_pending(&t.root, &pending);
        assert_eq!(pending.failed_commits([&vault]), 0);
        assert!(pending.take().is_empty());
        assert_eq!(git(&dir, &["rev-list", "--count", "HEAD"]).trim(), "1");
    }

    /// At start, a vault's `.git/index.lock` older than the server is removed, and the
    /// next commit goes through; one made after the server started is left.
    #[test]
    fn a_git_lock_older_than_the_server_is_removed_at_start_and_a_newer_one_stays() {
        let (_tmp, t, vault) = hosted_root();
        let dir = t.root.vault_dir_of(&vault).unwrap();
        let lock = dir.join(".git/index.lock");
        std::fs::write(&lock, "").unwrap();
        let modified = std::fs::metadata(&lock).unwrap().modified().unwrap();

        // Started before the lock was made: the lock may be a running git's.
        let before = modified - Duration::from_secs(5);
        assert_eq!(
            remove_stale_index_locks(&t.root, before),
            Vec::<VaultId>::new()
        );
        assert!(lock.exists());

        // Started after it: whatever made it is gone.
        let after = modified + Duration::from_secs(5);
        assert_eq!(
            remove_stale_index_locks(&t.root, after),
            std::slice::from_ref(&vault)
        );
        assert!(!lock.exists());
        assert_eq!(
            remove_stale_index_locks(&t.root, after),
            Vec::<VaultId>::new()
        );
        assert_eq!(commit_vault(&dir).unwrap(), Some(vec![]));
    }

    #[test]
    fn only_note_append_answers_mark_a_vault() {
        let pending = Pending::default();
        pending.mark_written("status", &serde_json::json!({"vault": "org"}));
        pending.mark_written("note_append", &serde_json::json!({"vault": "nonsense/"}));
        assert!(pending.take().is_empty());
        pending.mark_written("note_append", &serde_json::json!({"vault": "person/alice"}));
        pending.mark_written("note_append", &serde_json::json!({"vault": "person/alice"}));
        assert_eq!(
            pending.take().into_iter().collect::<Vec<_>>(),
            [VaultId::person("alice").unwrap()]
        );
    }
}
