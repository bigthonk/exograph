//! `git`: bare mirrors of code repositories.
//!
//! Two rules from KICKOFF.md shape this module:
//!
//! - **The network and every write go through the system `git` binary**, as a
//!   subprocess: `clone --mirror`, `fetch --prune` and `ls-remote`. Whatever credentials
//!   system git has are the credentials used; exograph holds none.
//! - **Local reads go through `gix`**, in-process: refs, commits, trees, blobs, diffs,
//!   walks and blame.
//!
//! Nothing here touches the index. Object ids cross the module boundary as
//! [`crate::util::Oid`], never as a `gix` type.

mod mirror;
pub mod testkit;

use std::ffi::{OsStr, OsString};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

pub use mirror::{
    BLAME_MAX_COMMITS, BLAME_MAX_DIFF_LINES, MAX_TREE_ENTRIES, MAX_TREE_PATH_BYTES, diff_lines,
    is_binary,
};

use crate::error::{Error, Result};
use crate::util::Oid;

/// The hash a repository names its objects with.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ObjectFormat {
    Sha1,
    Sha256,
}

impl ObjectFormat {
    /// `sha1` or `sha256`: the value of the shard's `meta.object_format`.
    pub fn as_str(&self) -> &'static str {
        match self {
            ObjectFormat::Sha1 => "sha1",
            ObjectFormat::Sha256 => "sha256",
        }
    }

    pub fn parse(s: &str) -> Option<ObjectFormat> {
        match s {
            "sha1" => Some(ObjectFormat::Sha1),
            "sha256" => Some(ObjectFormat::Sha256),
            _ => None,
        }
    }

    /// Bytes in one object id: 20 or 32.
    pub fn oid_len(&self) -> usize {
        match self {
            ObjectFormat::Sha1 => 20,
            ObjectFormat::Sha256 => 32,
        }
    }
}

/// A ref and the commit it points at, after peeling tags.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RefTarget {
    /// Full name, such as `refs/heads/main`.
    pub name: String,
    pub commit: Oid,
}

/// The author or committer of a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Signature {
    /// As written in the commit, trimmed. Bytes that are not UTF-8 are replaced.
    pub name: String,
    pub email: String,
    /// Unix seconds. 0 when the commit's date cannot be read.
    pub time: i64,
}

/// A commit, decoded.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommitInfo {
    pub oid: Oid,
    pub tree: Oid,
    /// First parent first. Empty for a root commit.
    pub parents: Vec<Oid>,
    pub author: Signature,
    pub committer: Signature,
    /// The whole message. Bytes that are not UTF-8 are replaced.
    pub message: String,
}

impl CommitInfo {
    /// The first line of the message: the `commits.subject` column.
    pub fn subject(&self) -> &str {
        self.message.lines().next().unwrap_or("").trim_end()
    }

    /// Everything after the subject line, without the blank lines that separate them
    /// and without trailing whitespace. Trailers are part of it.
    pub fn body(&self) -> &str {
        match self.message.split_once('\n') {
            Some((_, rest)) => rest.trim_start_matches(['\n', '\r']).trim_end(),
            None => "",
        }
    }
}

/// A file in a tree.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct TreeEntry {
    /// `/`-separated, relative to the repository root.
    pub path: String,
    /// The blob's object id.
    pub oid: Oid,
    /// The git file mode: 33188 (0100644), 33261 (0100755) or 40960 (0120000, a
    /// symbolic link, whose blob holds the link target).
    pub mode: u32,
}

/// Every file in a commit's tree.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TreeListing {
    /// Sorted by path, bytewise.
    pub entries: Vec<TreeEntry>,
    /// Files skipped because their path is not UTF-8 (contract section 0).
    pub skipped_non_utf8: u64,
    /// Submodule entries, which are skipped: their content lives in another repository.
    pub submodules: u64,
    /// Files skipped because the tree that holds them is malformed: a name that is
    /// empty, `.`, `..` or holds a `/`, or a path that an earlier entry already took.
    /// git never writes such trees, but a remote that does not check what it is sent
    /// can serve them.
    pub skipped_malformed: u64,
}

impl TreeListing {
    /// Paths of files the listing left out, other than submodules: the shard's
    /// `skipped_paths`.
    pub fn skipped_paths(&self) -> u64 {
        self.skipped_non_utf8 + self.skipped_malformed
    }
}

/// How a commit changed one path, against its first parent.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum ChangeStatus {
    Added,
    Modified,
    Deleted,
    /// The entry changed between a regular file and a symbolic link.
    TypeChanged,
}

impl ChangeStatus {
    /// `A`, `M`, `D` or `T`: the `change.status` column.
    pub fn as_str(&self) -> &'static str {
        match self {
            ChangeStatus::Added => "A",
            ChangeStatus::Modified => "M",
            ChangeStatus::Deleted => "D",
            ChangeStatus::TypeChanged => "T",
        }
    }
}

/// One changed path. No rename detection: a rename is a `Deleted` and an `Added`.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Change {
    pub path: String,
    pub status: ChangeStatus,
    /// The old content; `None` when added.
    pub old: Option<Oid>,
    /// The new content; `None` when deleted.
    pub new: Option<Oid>,
    pub old_mode: Option<u32>,
    pub new_mode: Option<u32>,
}

/// The first-parent history of a head.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FirstParentChain {
    /// Head first. When a stop commit was given and reached, it is not included.
    pub commits: Vec<Oid>,
    /// True when the walk ended at the stop commit; false when it ended at a root
    /// commit, which means the stop commit is not on this chain (a forced update).
    pub reached_stop: bool,
}

/// One changed stretch of a line diff. Line numbers are 1-based. When a count is 0 the
/// hunk is a pure insertion or deletion, and the matching start is the line it sits
/// before in that file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LineHunk {
    pub old_start: u32,
    pub old_lines: u32,
    pub new_start: u32,
    pub new_lines: u32,
}

/// A run of lines that one commit last changed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BlameHunk {
    /// `[first, last]` in the blamed file, 1-based, inclusive.
    pub lines: [u32; 2],
    pub commit: Oid,
    /// First line of the same run in that commit's version of the file.
    pub source_first: u32,
    /// The blame stopped at its limit on work ([`BLAME_MAX_DIFF_LINES`],
    /// [`BLAME_MAX_COMMITS`]) before it found where these lines came from: they are
    /// in `commit`'s version of the file, unchanged since, but may be older.
    pub cut: bool,
}

/// A bare mirror under `<root>/mirrors/`.
///
/// `Send` but not `Sync`: it keeps `gix`'s object caches, which are per thread. Open one
/// per thread; opening is cheap.
pub struct Mirror {
    path: std::path::PathBuf,
    repo: gix::Repository,
}

/// Environment variables through which a calling process can point git at a repository
/// of its own. A git hook sets several of them, and a server or a test started from a
/// hook would otherwise fetch into, or commit to, the repository the hook runs in.
const GIT_LOCATION_ENV: [&str; 8] = [
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
];

/// Makes a git command act on the directory it is given and on nothing else. The
/// server's own git commands need it no longer, as they start from an empty environment
/// ([`PASSED_ENV`]); the test kit's fixture commands still use it.
pub(crate) fn isolate_git_location(cmd: &mut Command) {
    for name in GIT_LOCATION_ENV {
        cmd.env_remove(name);
    }
}

/// The variables of the server's environment that reach a git subprocess. Every git
/// command starts from an empty environment and is given these, when set, and nothing
/// else of the caller's: no `GIT_DIR` or other variable that points git at another
/// repository, no `GIT_CONFIG*` (configuration added, or a global or system file
/// replaced), no `GIT_EXEC_PATH`, no `GIT_TRACE*`, no `GIT_DEFAULT_HASH`.
///
/// What is kept is what an operator's fetch needs: where programs, the home directory
/// (and with it the user's git configuration and ssh keys) and temporary files are; the
/// ssh agent and a chosen ssh program; proxies; extra certificate authorities; the
/// session bus a keyring credential helper talks to; the Kerberos ticket cache; and
/// what git for Windows needs. `GIT_SSL_NO_VERIFY` is left out: turning certificate
/// checks off is a setting of a git configuration file (`http.sslVerify`).
/// `docs/ASSUMPTIONS.md` ("Git runs with a cleared environment") says why each is
/// there and what is left out.
pub(crate) const PASSED_ENV: [&str; 35] = [
    "PATH",
    "HOME",
    "XDG_CONFIG_HOME",
    "TMPDIR",
    "SSH_AUTH_SOCK",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_SSH_VARIANT",
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
    "no_proxy",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "GIT_SSL_CAINFO",
    "GIT_SSL_CAPATH",
    "DBUS_SESSION_BUS_ADDRESS",
    // Where the session bus is when the variable above is not set (libdbus falls back to
    // it under systemd), and where some credential managers keep their sockets.
    "XDG_RUNTIME_DIR",
    // The Kerberos ticket cache, for an https remote that takes Kerberos (GSSAPI).
    "KRB5CCNAME",
    // git's own switch that treats every repository as another user's: it can only
    // make git refuse more, and the tests use it to show that the server never tells
    // git to trust a repository it does not own.
    "GIT_TEST_ASSUME_DIFFERENT_OWNER",
    // Windows.
    "SYSTEMROOT",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "TEMP",
    "TMP",
    "PATHEXT",
    "COMSPEC",
];

/// The variables of [`PASSED_ENV`] that `lookup` (the server's environment) has a value
/// for, with that value.
fn passed_env(lookup: impl Fn(&str) -> Option<OsString>) -> Vec<(&'static str, OsString)> {
    PASSED_ENV
        .iter()
        .filter_map(|name| lookup(name).map(|value| (*name, value)))
        .collect()
}

/// Given to every git command, before its own arguments, so that no configuration the
/// command reads (the repository's, the user's or the system's) can run a hook or start
/// a file-system monitor.
const NO_HOOKS: [&str; 4] = [
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
];

/// The directory a git command that is given no directory of its own runs in: one that
/// only the system's administrator can write to and that has nothing above it on Unix
/// (`/`), so git finds no repository there and reads no repository's configuration,
/// whatever directory the server was started in. Elsewhere the temporary directory, with
/// the search for a repository stopped there ([`ceiling_above`]).
fn neutral_dir() -> PathBuf {
    if cfg!(unix) {
        PathBuf::from("/")
    } else {
        std::env::temp_dir()
    }
}

/// The value of `GIT_CEILING_DIRECTORIES` for a git command run in `dir`: the directory
/// above `dir`, so git takes `dir` itself for the repository or finds none, and never
/// walks up into a repository that holds `dir` (a mirror git does not accept as a
/// repository, say one whose `HEAD` it cannot read, would otherwise send the command to
/// the repository `<root>` sits in). `None` when nothing is above `dir`, or when `dir`
/// cannot be resolved, in which case git cannot change to it either and fails.
///
/// An error when the directory above holds the separator of path lists (`:`, or `;` on
/// Windows), which git would read as two directories.
fn ceiling_above(dir: &Path) -> Result<Option<OsString>> {
    // git resolves links in the entries it is given, and compares them with the
    // directory it runs in, resolved too. On Windows a resolved path takes a `\\?\`
    // form git does not read, and `absolute` already removes `..` there.
    let full = if cfg!(windows) {
        std::path::absolute(dir)
    } else {
        std::fs::canonicalize(dir)
    };
    let Some(above) = full
        .ok()
        .and_then(|full| full.parent().map(Path::to_path_buf))
    else {
        return Ok(None);
    };
    std::env::join_paths([&above]).map(Some).map_err(|_| {
        Error::git(format!(
            "{}: git cannot be told to stop its search for a repository at this directory, as its path holds the separator of path lists; move the root to a path without it",
            above.display()
        ))
    })
}

/// The one place a git subprocess is made: system git with the environment of
/// [`PASSED_ENV`] and no other, run in `cwd` (`-C`) when one is given and in
/// [`neutral_dir`] when not, with [`NO_HOOKS`], no terminal prompt, messages in English,
/// and nothing on standard input. The caller adds the command's own arguments.
///
/// `GIT_CEILING_DIRECTORIES` is set to the directory above the one the command runs in
/// ([`ceiling_above`]), so git takes that directory for the repository or finds none,
/// and never acts on a repository further up. The directory is not named to git with
/// `--git-dir` (or `GIT_DIR`), which would stop the search altogether, because an
/// explicit `--git-dir` also turns off git's check that the repository belongs to the
/// user the server runs as (`safe.directory`).
fn git_command(cwd: Option<&Path>) -> Result<Command> {
    let mut cmd = Command::new("git");
    cmd.env_clear()
        .envs(passed_env(|name| std::env::var_os(name)));
    let start = match cwd {
        Some(dir) => {
            cmd.arg("-C").arg(dir);
            dir.to_path_buf()
        }
        None => {
            let dir = neutral_dir();
            cmd.current_dir(&dir);
            dir
        }
    };
    if let Some(ceiling) = ceiling_above(&start)? {
        cmd.env("GIT_CEILING_DIRECTORIES", ceiling);
    }
    cmd.args(NO_HOOKS)
        .env("GIT_TERMINAL_PROMPT", "0")
        .env("LC_ALL", "C")
        .stdin(Stdio::null());
    Ok(cmd)
}

/// How long `git ls-remote` may take before it is killed.
pub const LS_REMOTE_LIMIT: Duration = Duration::from_secs(120);

/// How long a git command that talks to no remote may take before it is killed.
pub(crate) const LOCAL_LIMIT: Duration = Duration::from_secs(60);

/// How long one `git clone` or `git fetch` may take before it is killed, unless the
/// environment variable `EXOGRAPH_GIT_TIMEOUT_SECONDS` names another number of seconds.
pub const TRANSFER_LIMIT: Duration = Duration::from_secs(3600);

/// The limit of a clone or a fetch: [`TRANSFER_LIMIT`], or the whole number of seconds
/// in `EXOGRAPH_GIT_TIMEOUT_SECONDS` when that is set to one above zero.
pub fn transfer_limit() -> Duration {
    std::env::var("EXOGRAPH_GIT_TIMEOUT_SECONDS")
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
        .filter(|seconds| *seconds > 0)
        .map_or(TRANSFER_LIMIT, Duration::from_secs)
}

/// Settings every network command gets, so that a remote which accepts the connection
/// and then says nothing ends the command instead of holding it for ever: an HTTP
/// transfer that moves less than one byte a second for half a minute is given up.
const STALL_CONFIG: [&str; 4] = ["-c", "http.lowSpeedLimit=1", "-c", "http.lowSpeedTime=30"];

/// What a command that talks to a remote is told so that nothing waits for a person:
/// no askpass program (an empty `core.askPass`, with `GIT_ASKPASS` below, makes git skip
/// it), and credential helpers that can prompt, such as Git Credential Manager, must
/// not. Helpers that answer from storage (`store`, `cache`, the keychain) still work.
const NO_PROMPT_CONFIG: [&str; 4] = ["-c", "core.askPass=", "-c", "credential.interactive=never"];

/// The environment of the same commands: an empty `GIT_ASKPASS` overrides any
/// `core.askPass` and `SSH_ASKPASS` git would run; ssh is told never to run its own
/// askpass; Git Credential Manager is told not to open a window.
const NO_PROMPT_ENV: [(&str, &str); 4] = [
    ("GIT_ASKPASS", ""),
    ("SSH_ASKPASS", ""),
    ("SSH_ASKPASS_REQUIRE", "never"),
    ("GCM_INTERACTIVE", "never"),
];

/// What ssh is told when git starts it, unless the caller's environment or git
/// configuration already chose an ssh command: never ask a question, give up a
/// connection attempt after 20 seconds, and give up a connection that has been silent
/// for a minute.
const SSH_COMMAND: &str =
    "ssh -oBatchMode=yes -oConnectTimeout=20 -oServerAliveInterval=15 -oServerAliveCountMax=4";

thread_local! {
    /// Set by a thread that wants its git subprocesses ended early: see [`cancel_when`].
    static CANCEL: std::cell::RefCell<Option<Arc<AtomicBool>>> =
        const { std::cell::RefCell::new(None) };
    /// Set by a thread whose work may be given up: see [`give_up_when`].
    static GIVE_UP: std::cell::RefCell<Option<Arc<GiveUp>>> =
        const { std::cell::RefCell::new(None) };
}

/// From now on, every git subprocess this thread starts is killed soon after `flag`
/// becomes true, and the call that started it fails. The server's indexer threads use
/// it, so that a closing server does not leave a clone running.
pub fn cancel_when(flag: Arc<AtomicBool>) {
    CANCEL.with(|slot| *slot.borrow_mut() = Some(flag));
}

/// Work on another thread that nobody may want any more before it is done: see
/// [`give_up_when`].
#[derive(Debug, Default)]
pub(crate) struct GiveUp(std::sync::Mutex<bool>);

impl GiveUp {
    /// From when this returns, the work keeps nothing it had not kept before: it waits
    /// for a [`keep`] that has begun, and later ones do not run.
    pub(crate) fn give_up(&self) {
        *self.lock() = true;
    }

    pub(crate) fn given_up(&self) -> bool {
        *self.lock()
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, bool> {
        self.0
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

/// From now on, once `work` is given up, this thread starts no git subprocess, and
/// [`keep`] keeps nothing. Unlike [`cancel_when`] this kills none that is running: a git
/// that is killed while it writes a mirror leaves its lock files, and the server that
/// goes on would find them at every later fetch.
pub(crate) fn give_up_when(work: Arc<GiveUp>) {
    GIVE_UP.with(|slot| *slot.borrow_mut() = Some(work));
}

#[cfg(test)]
thread_local! {
    /// How many calls of [`keep`] on this thread are left until its work is given up.
    static GIVE_UP_IN: std::cell::Cell<u32> = const { std::cell::Cell::new(0) };
}

/// This thread's work is given up right before its `nth` step from now (1 is the next).
#[cfg(test)]
pub(crate) fn give_up_at(nth: u32) {
    give_up_when(Arc::default());
    GIVE_UP_IN.set(nth);
}

/// Whether the step [`give_up_at`] named was reached.
#[cfg(test)]
pub(crate) fn was_given_up() -> bool {
    GIVE_UP_IN.get() == 0
}

#[cfg(test)]
fn count_step() {
    let left = GIVE_UP_IN.get();
    GIVE_UP_IN.set(left.saturating_sub(1));
    if left == 1 {
        GIVE_UP.with(|slot| {
            if let Some(work) = slot.borrow().as_ref() {
                work.give_up();
            }
        });
    }
}

/// From now on this thread's work can no longer be given up: it goes on to its end.
pub(crate) fn see_it_through() {
    GIVE_UP.with(|slot| *slot.borrow_mut() = None);
}

/// Runs `step` unless this thread's work was given up: the commit that makes the work
/// last, or the start of a git. `None` when it was given up. [`GiveUp::give_up`] waits
/// for a step that has begun.
pub(crate) fn keep<T>(step: impl FnOnce() -> T) -> Option<T> {
    #[cfg(test)]
    count_step();
    let work = GIVE_UP.with(|slot| slot.borrow().clone());
    let given_up = work.as_ref().map(|work| work.lock());
    if given_up.as_deref() == Some(&true) {
        return None;
    }
    Some(step())
}

fn cancelled() -> bool {
    CANCEL.with(|slot| {
        slot.borrow()
            .as_ref()
            .is_some_and(|flag| flag.load(Ordering::Relaxed))
    })
}

/// True when `url` is fetched over ssh: `ssh://...`, or the `user@host:path` form.
fn is_ssh_url(url: &str) -> bool {
    if url.starts_with("ssh://") || url.starts_with("git+ssh://") {
        return true;
    }
    if url.contains("://") {
        return false;
    }
    // The scp-like form has a colon before any slash. A Windows drive letter is one
    // character before its colon and is a local path.
    match url.split_once(':') {
        Some((host, _)) => host.len() > 1 && !host.contains('/'),
        None => false,
    }
}

/// True when neither the environment nor git's configuration names an ssh command.
fn ssh_command_is_free() -> bool {
    if std::env::var_os("GIT_SSH_COMMAND").is_some() || std::env::var_os("GIT_SSH").is_some() {
        return false;
    }
    // Run in the neutral directory ([`git_command`]), so the configuration of a
    // repository the server was started in is not read: only the user's and the system's.
    let configured = git_command(None).and_then(|mut cmd| {
        cmd.args(["config", "--get", "core.sshCommand"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        // Only the start is guarded: giving up does not wait for this git to end.
        keep(|| cmd.spawn())
            .ok_or_else(|| Error::git("the work was given up"))?
            .and_then(|child| child.wait_with_output())
            .map_err(|e| Error::git(format!("could not run system git (config): {e}")))
    });
    // Exit status 1 means the key is not set anywhere.
    matches!(configured, Ok(out) if out.status.code() == Some(1))
}

/// Reads a pipe of a child to its end on a thread of its own, so that a child which
/// writes much is never blocked on a full pipe.
fn drain<R: Read + Send + 'static>(pipe: Option<R>) -> std::sync::mpsc::Receiver<Vec<u8>> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut bytes = Vec::new();
        if let Some(mut pipe) = pipe {
            let _ = pipe.read_to_end(&mut bytes);
        }
        let _ = tx.send(bytes);
    });
    rx
}

/// Makes `dir` a git working tree with system git (`git init`): how a vault is created
/// the first time something is written to it (contract 7.2). `dir` may exist already:
/// the vault's caller creates it, private, before this runs, and `git init` on a
/// directory that is already a repository only fills in what is missing. Nothing is
/// committed.
///
/// Like every other git call, it runs with no hooks and no fsmonitor ([`NO_HOOKS`]), in
/// [`neutral_dir`]: a relative `dir` is first made absolute against the server's working
/// directory.
pub(crate) fn init_working_tree(dir: &Path) -> Result<()> {
    let dir =
        std::path::absolute(dir).map_err(|e| Error::io(format!("resolve {}", dir.display()), e))?;
    run_git(
        None,
        [OsStr::new("init"), OsStr::new("-q"), dir.as_os_str()],
        None,
        LOCAL_LIMIT,
    )
    .map(|_| ())
}

/// Runs system git and returns its standard output. A non-zero exit is an error that
/// carries the first lines of standard error.
///
/// The command is made by [`git_command`]: an environment of [`PASSED_ENV`] only, no
/// hook or file-system monitor whatever any configuration says, and no repository
/// looked for above the directory it runs in. A command given no `cwd` runs in
/// [`neutral_dir`], so paths among its arguments must be absolute.
///
/// Prompts are disabled: a missing credential fails at once instead of waiting on a
/// terminal that is not there, and, for a command that talks to a remote, on an askpass
/// program or a credential window ([`NO_PROMPT_ENV`]) either. The command is killed, and the call fails, when it has
/// not ended after `limit`, or when the thread asked for that with [`cancel_when`].
/// `remote` is the URL the command talks to, when it talks to one.
pub(crate) fn run_git<I, S>(
    cwd: Option<&Path>,
    args: I,
    remote: Option<&str>,
    limit: Duration,
) -> Result<Vec<u8>>
where
    I: IntoIterator<Item = S>,
    S: AsRef<OsStr>,
{
    run_git_input(cwd, args, remote, limit, None)
}

/// [`run_git`], feeding `input` to the command's standard input when it is given.
pub(crate) fn run_git_input<I, S>(
    cwd: Option<&Path>,
    args: I,
    remote: Option<&str>,
    limit: Duration,
    input: Option<Vec<u8>>,
) -> Result<Vec<u8>>
where
    I: IntoIterator<Item = S>,
    S: AsRef<OsStr>,
{
    let mut cmd = git_command(cwd)?;
    if remote.is_some() {
        cmd.args(STALL_CONFIG)
            .args(NO_PROMPT_CONFIG)
            .envs(NO_PROMPT_ENV);
    }
    if remote.is_some_and(is_ssh_url) && ssh_command_is_free() {
        cmd.env("GIT_SSH_COMMAND", SSH_COMMAND);
    }
    let args: Vec<std::ffi::OsString> = args.into_iter().map(|a| a.as_ref().to_owned()).collect();
    cmd.args(&args)
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let shown = args
        .first()
        .map(|a| a.to_string_lossy().into_owned())
        .unwrap_or_default();
    let mut child = keep(|| cmd.spawn())
        .ok_or_else(|| {
            Error::git(format!(
                "git {shown} was not started: its result is no longer wanted"
            ))
        })?
        .map_err(|e| Error::git(format!("could not run system git ({shown}): {e}")))?;
    if let (Some(input), Some(mut pipe)) = (input, child.stdin.take()) {
        // Written from another thread, so a command that does not read it all cannot
        // block this one; the pipe closes when the thread ends.
        std::thread::spawn(move || {
            use std::io::Write;
            let _ = pipe.write_all(&input);
        });
    }
    let stdout = drain(child.stdout.take());
    let stderr = drain(child.stderr.take());

    let started = Instant::now();
    let mut pause = Duration::from_millis(1);
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(Error::git(format!("could not wait for git {shown}: {e}")));
            }
        }
        let stopped = cancelled();
        if stopped || started.elapsed() >= limit {
            // The helper git started for the transport ends by itself once git is gone
            // or its own stall limit passes; its end of the pipes is not waited for.
            let _ = child.kill();
            let _ = child.wait();
            return Err(Error::git(if stopped {
                format!("git {shown} was stopped because the server is closing")
            } else {
                format!(
                    "git {shown} did not finish within {} seconds and was stopped",
                    limit.as_secs()
                )
            }));
        }
        std::thread::sleep(pause);
        pause = (pause * 2).min(Duration::from_millis(50));
    };
    // git has ended. A helper that outlives it may still hold the pipes open, so the
    // output is waited for only briefly once the exit status is known.
    let patience = Duration::from_secs(if status.success() { 30 } else { 2 });
    let out = stdout.recv_timeout(patience).unwrap_or_default();
    let err = stderr.recv_timeout(patience).unwrap_or_default();
    if !status.success() {
        let stderr = String::from_utf8_lossy(&err);
        let brief: Vec<&str> = stderr.lines().take(6).collect();
        return Err(Error::git(format!(
            "git {shown} failed ({status}): {}",
            brief.join(" | ")
        )));
    }
    Ok(out)
}

/// Asks a remote which commits its refs point at, with system git: `git ls-remote`.
///
/// `patterns` are passed through (`HEAD`, `refs/heads/main`, ...); with none, every ref
/// is listed. An annotated tag is reported with the commit it peels to. The name of the
/// default branch entry is `HEAD`.
pub fn ls_remote(url: &str, patterns: &[&str]) -> Result<Vec<RefTarget>> {
    Ok(ls_remote_with_default(url, patterns)?.0)
}

/// The full name of the branch the remote's `HEAD` names, such as `refs/heads/main`:
/// `git ls-remote --symref <url> HEAD`. `None` when the remote does not say, which an
/// empty repository and a very old server do not.
pub fn remote_default_branch(url: &str) -> Result<Option<String>> {
    Ok(ls_remote_with_default(url, &["HEAD"])?.1)
}

/// [`ls_remote`], and with it the branch the remote's `HEAD` names when `patterns`
/// asks for `HEAD` and the remote says which branch that is.
pub fn ls_remote_with_default(
    url: &str,
    patterns: &[&str],
) -> Result<(Vec<RefTarget>, Option<String>)> {
    let mut args: Vec<String> = vec![
        "ls-remote".into(),
        "--symref".into(),
        "--quiet".into(),
        "--".into(),
        url.into(),
    ];
    for pattern in patterns {
        args.push((*pattern).to_string());
        if *pattern != "HEAD" {
            // git lists the commit behind an annotated tag as a second entry, named with
            // this suffix, and only when a pattern asks for that name too.
            args.push(format!("{pattern}^{{}}"));
        }
    }
    let out = run_git(None, args, Some(url), LS_REMOTE_LIMIT)?;
    let mut refs: Vec<RefTarget> = Vec::new();
    let mut default_branch: Option<String> = None;
    for line in String::from_utf8_lossy(&out).lines() {
        let Some((hex, name)) = line.split_once('\t') else {
            continue;
        };
        if let Some(target) = hex.strip_prefix("ref: ") {
            // `ref: refs/heads/main<TAB>HEAD`: what a symbolic ref points at.
            if name == "HEAD" {
                default_branch = Some(target.trim().to_string());
            }
            continue;
        }
        let Some(commit) = Oid::from_hex(hex.trim()) else {
            continue;
        };
        if let Some(base) = name.strip_suffix("^{}") {
            // The peeled value of an annotated tag follows the tag's own line.
            match refs.iter_mut().find(|r| r.name == base) {
                Some(existing) => existing.commit = commit,
                None => refs.push(RefTarget {
                    name: base.to_string(),
                    commit,
                }),
            }
        } else {
            refs.push(RefTarget {
                name: name.to_string(),
                commit,
            });
        }
    }
    Ok((refs, default_branch))
}

/// Writes a "git bomb" into `repo` and returns the id of its tree: `fan` files under
/// names of `name_len` bytes, and above them `depth - 1` levels of trees, each holding
/// the level below `fan` times. It takes a few hundred bytes of objects and names
/// `fan^depth` files.
#[cfg(test)]
pub(crate) fn write_git_bomb(
    repo: &testkit::TestRepo,
    fan: usize,
    depth: usize,
    name_len: usize,
) -> Oid {
    let blob = repo.git_stdin(&["hash-object", "-w", "--stdin"], b"x\n");
    let name = |kind: char, i: usize| format!("{kind}{i:0>width$}", width = name_len - 1);
    let mut listing: String = (0..fan)
        .map(|i| format!("100644 blob {}\t{}\n", blob.trim(), name('f', i)))
        .collect();
    let mut tree = repo.git_stdin(&["mktree"], listing.as_bytes());
    for _ in 1..depth {
        listing = (0..fan)
            .map(|i| format!("040000 tree {}\t{}\n", tree.trim(), name('d', i)))
            .collect();
        tree = repo.git_stdin(&["mktree"], listing.as_bytes());
    }
    Oid::from_hex(tree.trim()).expect("git mktree prints an object id")
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Giving up waits for a commit that has begun, and none begins after it.
    #[test]
    fn work_that_is_given_up_keeps_nothing_from_then_on() {
        let work = Arc::new(GiveUp::default());
        give_up_when(work.clone());
        let (said, heard) = std::sync::mpsc::channel();
        let giving_up = keep(|| {
            assert!(work.0.try_lock().is_err(), "held for as long as this runs");
            let work = work.clone();
            let thread = std::thread::spawn(move || {
                work.give_up();
                said.send(()).unwrap();
            });
            let early = heard.recv_timeout(Duration::from_millis(100));
            assert!(early.is_err(), "given up in the middle of a commit");
            thread
        });
        giving_up.expect("not given up yet").join().unwrap();
        assert_eq!(keep(|| ()), None);
        let e = run_git(None, ["version"], None, LOCAL_LIMIT).unwrap_err();
        assert!(e.to_string().contains("was not started"), "{e}");
    }

    /// A git that writes a mirror is not killed when its work is given up: it would leave
    /// its lock files there.
    #[cfg(unix)]
    #[test]
    fn a_git_that_runs_when_its_work_is_given_up_ends_by_itself() {
        let tmp = tempfile::tempdir().unwrap();
        let work = Arc::new(GiveUp::default());
        // Says that it runs, waits until it may end, and says that it did.
        let script = "alias.w=!touch runs; until [ -e go ]; do sleep 0.01; done; echo ended";
        std::thread::scope(|scope| {
            let git = scope.spawn(|| {
                give_up_when(work.clone());
                let first = run_git(Some(tmp.path()), ["-c", script, "w"], None, LOCAL_LIMIT);
                let next = run_git(Some(tmp.path()), ["version"], None, LOCAL_LIMIT);
                (first, next, keep(|| ()))
            });
            let started = Instant::now();
            while !tmp.path().join("runs").exists() {
                assert!(started.elapsed() < LOCAL_LIMIT, "git did not start");
                std::thread::sleep(Duration::from_millis(5));
            }
            work.give_up();
            // Long enough for the loop that waits for the git to look again.
            std::thread::sleep(Duration::from_millis(300));
            std::fs::write(tmp.path().join("go"), "").unwrap();
            let (first, next, kept) = git.join().unwrap();
            assert_eq!(first.unwrap(), b"ended\n");
            assert!(next.unwrap_err().to_string().contains("was not started"));
            assert_eq!(kept, None);
        });
    }

    /// GC-7: a new vault is created with no hooks and no fsmonitor, as every other
    /// git call runs.
    #[test]
    fn a_vault_is_initialised_without_hooks_or_fsmonitor() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("vault");
        let args: Vec<String> = git_command(None)
            .unwrap()
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert_eq!(args, NO_HOOKS, "{args:?}");
        init_working_tree(&dir).unwrap();
        assert!(dir.join(".git").is_dir());
    }

    /// Audit P0, G-2: hooks and the file-system monitor are off in every git command,
    /// not only in those run in a vault, whatever configuration the command reads.
    #[test]
    fn every_git_command_runs_without_hooks_or_fsmonitor() {
        let tmp = tempfile::tempdir().unwrap();
        let repo = tmp.path().join("r.git");
        run_git(
            None,
            [
                OsStr::new("init"),
                OsStr::new("-q"),
                OsStr::new("--bare"),
                repo.as_os_str(),
            ],
            None,
            LOCAL_LIMIT,
        )
        .unwrap();
        let config = repo.join("config");
        let mut text = std::fs::read_to_string(&config).unwrap();
        text.push_str("[core]\n\thooksPath = /somewhere/else\n\tfsmonitor = true\n");
        std::fs::write(&config, text).unwrap();
        for remote in [None, Some("https://example.test/x.git")] {
            let get = |key: &str| {
                let out = run_git(Some(&repo), ["config", "--get", key], remote, LOCAL_LIMIT);
                String::from_utf8(out.unwrap()).unwrap().trim().to_string()
            };
            assert_eq!(get("core.hooksPath"), "/dev/null", "{remote:?}");
            assert_eq!(get("core.fsmonitor"), "false", "{remote:?}");
        }
    }

    /// Audit P0, G-2 (second review): git looks for the repository in the directory a
    /// command is given and never above it. A bare repository git does not accept (its
    /// `HEAD` says `ref: main`) inside another repository is no repository at all, not
    /// the outer one; once its `HEAD` is sound it is found, and a working tree inside
    /// the outer repository is found too.
    #[test]
    fn git_does_not_look_for_a_repository_above_the_directory_it_is_given() {
        let tmp = tempfile::tempdir().unwrap();
        let outer = tmp.path().join("outer");
        init_working_tree(&outer).unwrap();
        let bare = outer.join("mirrors/m.git");
        run_git(
            None,
            [
                OsStr::new("init"),
                OsStr::new("-q"),
                OsStr::new("--bare"),
                bare.as_os_str(),
            ],
            None,
            LOCAL_LIMIT,
        )
        .unwrap();
        let git_dir = |dir: &Path| {
            run_git(
                Some(dir),
                ["rev-parse", "--absolute-git-dir"],
                None,
                LOCAL_LIMIT,
            )
            .map(|out| PathBuf::from(String::from_utf8(out).unwrap().trim()))
        };
        std::fs::write(bare.join("HEAD"), "ref: main\n").unwrap();
        let err = git_dir(&bare).unwrap_err().to_string();
        assert!(err.contains("not a git repository"), "{err}");
        std::fs::write(bare.join("HEAD"), "ref: refs/heads/main\n").unwrap();
        let found = git_dir(&bare).unwrap();
        assert_eq!(found, std::fs::canonicalize(&bare).unwrap());
        let vault = outer.join("vaults/v");
        std::fs::create_dir_all(&vault).unwrap();
        init_working_tree(&vault).unwrap();
        let found = git_dir(&vault).unwrap();
        assert_eq!(found, std::fs::canonicalize(vault.join(".git")).unwrap());
    }

    /// Audit P0, G-2 (second review): a command given no directory (`ls-remote`, `git
    /// config --get core.sshCommand`, `clone`, `init`) runs in [`neutral_dir`], not in
    /// the server's working directory, so the configuration of a repository the server
    /// was started in is not read. The tests run in the crate's directory, which is
    /// usually a git checkout.
    #[test]
    fn a_command_given_no_directory_runs_where_there_is_no_repository() {
        let cmd = git_command(None).unwrap();
        assert_eq!(cmd.get_current_dir(), Some(neutral_dir().as_path()));
        let err = run_git(None, ["rev-parse", "--git-dir"], None, LOCAL_LIMIT)
            .unwrap_err()
            .to_string();
        assert!(err.contains("not a git repository"), "{err}");
    }

    /// Audit P0, G-2: git gets the variables of [`PASSED_ENV`] and none of the
    /// variables that point it at another repository, add configuration, replace its
    /// programs or trace it.
    #[test]
    fn git_is_given_only_the_passed_environment() {
        let everything = passed_env(|name| Some(OsString::from(format!("v-{name}"))));
        let names: Vec<&str> = everything.iter().map(|(name, _)| *name).collect();
        assert_eq!(names, PASSED_ENV);
        assert!(
            everything
                .iter()
                .all(|(name, value)| *value == *format!("v-{name}"))
        );
        assert!(passed_env(|_| None).is_empty());
        for name in names {
            assert!(
                !GIT_LOCATION_ENV.contains(&name)
                    && !name.starts_with("GIT_CONFIG")
                    && !name.starts_with("GIT_TRACE")
                    && !name.starts_with("LD_")
                    && !name.starts_with("DYLD_")
                    && ![
                        "GIT_EXEC_PATH",
                        "GIT_DEFAULT_HASH",
                        "GIT_ASKPASS",
                        "SSH_ASKPASS",
                        "GIT_SSL_NO_VERIFY"
                    ]
                    .contains(&name),
                "{name}"
            );
        }
    }

    /// Audit P0, G-2: a variable of the server's environment that is not in
    /// [`PASSED_ENV`] does not reach git. Cargo gives every test `CARGO_MANIFEST_DIR`.
    #[test]
    fn the_callers_environment_does_not_reach_git() {
        assert!(std::env::var_os("CARGO_MANIFEST_DIR").is_some());
        for remote in [None, Some("https://example.test/x.git")] {
            let out = run_git(
                None,
                ["-c", "alias.dumpenv=!env", "dumpenv"],
                remote,
                LOCAL_LIMIT,
            )
            .unwrap();
            let env = String::from_utf8(out).unwrap();
            assert!(!env.contains("CARGO_MANIFEST_DIR="), "{env}");
            assert!(env.lines().any(|line| line.starts_with("PATH=")), "{env}");
            assert!(env.lines().any(|line| line == "LC_ALL=C"), "{env}");
        }
    }

    /// GC-8: a command that talks to a remote runs no askpass program and lets no
    /// credential helper prompt, whatever the caller's environment says.
    #[test]
    fn remote_commands_never_prompt() {
        let out = run_git(
            None,
            ["-c", "alias.dumpenv=!env", "dumpenv"],
            Some("https://example.test/x.git"),
            LOCAL_LIMIT,
        )
        .unwrap();
        let env = String::from_utf8(out).unwrap();
        for (name, value) in NO_PROMPT_ENV {
            assert!(
                env.lines().any(|line| line == format!("{name}={value}")),
                "{name} in {env}"
            );
        }
        let get = |key: &str| {
            let out = run_git(
                None,
                ["config", "--get", key],
                Some("https://example.test/x.git"),
                LOCAL_LIMIT,
            );
            out.map(|o| String::from_utf8(o).unwrap().trim().to_string())
        };
        assert_eq!(get("credential.interactive").unwrap(), "never");
        assert_eq!(get("core.askPass").unwrap(), "");
    }

    /// The tests below read the process environment through the code they pin
    /// (`GIT_SSH_COMMAND`, `HOME`, `EXOGRAPH_GIT_TIMEOUT_SECONDS`). So that no test
    /// changes the environment of the process the other tests run in, each starts this
    /// test binary again as a child process with an environment of its own, and the
    /// child runs one `child_*` test, which does nothing unless [`CHILD`] names it.
    mod child {
        use std::ffi::OsString;
        use std::path::Path;
        use std::process::{Command, Output};

        use crate::git::Mirror;
        use crate::git::testkit::TestRepo;

        /// Set in a child process started by [`run_child`]: it names what the child does.
        const CHILD: &str = "EXOGRAPH_TEST_GIT_CHILD";
        /// The URL the child talks to.
        const CHILD_URL: &str = "EXOGRAPH_TEST_GIT_CHILD_URL";
        /// The directory the child clones a mirror into.
        const CHILD_DEST: &str = "EXOGRAPH_TEST_GIT_CHILD_DEST";

        /// Runs the test `git::tests::child::<test>` of this binary in a child process
        /// with `envs` set and `remove` unset, and returns its output.
        fn run_child(test: &str, envs: &[(&str, OsString)], remove: &[&str]) -> Output {
            let mut cmd = Command::new(std::env::current_exe().expect("the test binary"));
            cmd.args([
                "--exact",
                &format!("git::tests::child::{test}"),
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, test);
            for name in remove {
                cmd.env_remove(name);
            }
            for (name, value) in envs {
                cmd.env(name, value);
            }
            let out = cmd.output().expect("start the test binary again");
            assert!(
                String::from_utf8_lossy(&out.stdout).contains("1 passed"),
                "the child test {test} did not run: {}",
                String::from_utf8_lossy(&out.stdout)
            );
            out
        }

        /// In the child: `ls_remote` of the URL in [`CHILD_URL`]. Prints whether it
        /// succeeded.
        #[test]
        fn child_ls_remote() {
            if std::env::var(CHILD).as_deref() != Ok("child_ls_remote") {
                return;
            }
            let url = std::env::var(CHILD_URL).expect("the parent names a URL");
            let outcome = crate::git::ls_remote(&url, &["HEAD"]);
            println!("ls_remote ok: {}", outcome.is_ok());
        }

        /// In the child: the transfer limit, then `Mirror::ensure` of the URL in
        /// [`CHILD_URL`] into [`CHILD_DEST`]. Prints both.
        #[test]
        fn child_ensure() {
            if std::env::var(CHILD).as_deref() != Ok("child_ensure") {
                return;
            }
            println!(
                "transfer limit: {} s",
                crate::git::transfer_limit().as_secs()
            );
            let url = std::env::var(CHILD_URL).expect("the parent names a URL");
            let dest = std::env::var_os(CHILD_DEST).expect("the parent names a directory");
            match Mirror::ensure(Path::new(&dest), &url) {
                Ok(_) => println!("ensure ok: true"),
                Err(e) => println!("ensure ok: false: {e}"),
            }
        }

        /// A directory with an executable script `name` that appends its name and
        /// arguments, one per line, to `log`, then fails as ssh does when it cannot
        /// connect.
        #[cfg(unix)]
        fn recorder(dir: &Path, name: &str, log: &Path) -> std::path::PathBuf {
            use std::os::unix::fs::PermissionsExt;
            std::fs::create_dir_all(dir).unwrap();
            let path = dir.join(name);
            std::fs::write(
                &path,
                format!(
                    "#!/bin/sh\nprintf '%s\\n' {name} \"$@\" >> '{}'\nexit 255\n",
                    log.display()
                ),
            )
            .unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
            path
        }

        /// `PATH` with `dir` first.
        #[cfg(unix)]
        fn path_with(dir: &Path) -> OsString {
            let mut paths = vec![dir.to_path_buf()];
            paths.extend(std::env::split_paths(
                &std::env::var_os("PATH").unwrap_or_default(),
            ));
            std::env::join_paths(paths).unwrap()
        }

        /// What the recorders appended to `log`, or nothing when none ran.
        #[cfg(unix)]
        fn recorded(log: &Path) -> String {
            std::fs::read_to_string(log).unwrap_or_default()
        }

        /// Audit P1, T-3 (`ssh_command_is_free`, `is_ssh_url` and the `GIT_SSH_COMMAND`
        /// line of `run_git_input`): a fetch over ssh, when neither the environment nor
        /// git's configuration chose an ssh command, runs ssh with `BatchMode` (never
        /// ask a question) and connection time limits, so that a host that asks for a
        /// password or never answers cannot hold the indexer for ever.
        #[cfg(unix)]
        #[test]
        fn an_ssh_fetch_runs_ssh_in_batch_mode_when_nothing_chose_an_ssh_command() {
            let tmp = tempfile::tempdir().unwrap();
            let log = tmp.path().join("ssh.log");
            let bin = tmp.path().join("bin");
            recorder(&bin, "ssh", &log);
            let home = tmp.path().join("home");
            std::fs::create_dir_all(&home).unwrap();
            let out = run_child(
                "child_ls_remote",
                &[
                    ("PATH", path_with(&bin)),
                    ("HOME", home.clone().into_os_string()),
                    (CHILD_URL, "git@example.invalid:acme/payments.git".into()),
                ],
                &["GIT_SSH_COMMAND", "GIT_SSH", "XDG_CONFIG_HOME"],
            );
            let stdout = String::from_utf8_lossy(&out.stdout);
            assert!(stdout.contains("ls_remote ok: false"), "{stdout}");
            let calls = recorded(&log);
            let words: Vec<&str> = calls.lines().collect();
            assert_eq!(words.first(), Some(&"ssh"), "ssh was not run: {calls:?}");
            for option in [
                "-oBatchMode=yes",
                "-oConnectTimeout=20",
                "-oServerAliveInterval=15",
                "-oServerAliveCountMax=4",
            ] {
                assert!(words.contains(&option), "{option} missing: {calls:?}");
            }
            // A local path is not ssh: nothing sets an ssh command for it.
            let out = run_child(
                "child_ls_remote",
                &[
                    ("PATH", path_with(&bin)),
                    ("HOME", home.into_os_string()),
                    (CHILD_URL, "/nonexistent/acme/payments.git".into()),
                ],
                &["GIT_SSH_COMMAND", "GIT_SSH", "XDG_CONFIG_HOME"],
            );
            assert!(String::from_utf8_lossy(&out.stdout).contains("ls_remote ok: false"));
            assert_eq!(recorded(&log), calls, "a local path ran ssh");
        }

        /// One way an operator chooses an ssh command: its name, the variables set and
        /// those unset in the child.
        #[cfg(unix)]
        type Case<'a> = (&'a str, Vec<(&'a str, OsString)>, Vec<&'a str>);

        /// Audit P1, T-3 (`ssh_command_is_free`): an ssh command the operator chose, in
        /// `GIT_SSH_COMMAND` or in the user's `core.sshCommand`, is the one git runs;
        /// the server's own does not replace it.
        #[cfg(unix)]
        #[test]
        fn an_ssh_command_the_operator_chose_is_the_one_git_runs() {
            let tmp = tempfile::tempdir().unwrap();
            let log = tmp.path().join("ssh.log");
            let bin = tmp.path().join("bin");
            recorder(&bin, "ssh", &log);
            let own = recorder(&bin, "operator-ssh", &log);
            let empty_home = tmp.path().join("home-empty");
            std::fs::create_dir_all(&empty_home).unwrap();
            let configured_home = tmp.path().join("home-configured");
            std::fs::create_dir_all(&configured_home).unwrap();
            std::fs::write(
                configured_home.join(".gitconfig"),
                format!("[core]\n\tsshCommand = {}\n", own.display()),
            )
            .unwrap();
            let url: OsString = "git@example.invalid:acme/payments.git".into();
            let cases: [Case<'_>; 2] = [
                (
                    "GIT_SSH_COMMAND",
                    vec![
                        ("PATH", path_with(&bin)),
                        ("HOME", empty_home.into_os_string()),
                        ("GIT_SSH_COMMAND", own.clone().into_os_string()),
                        (CHILD_URL, url.clone()),
                    ],
                    vec!["GIT_SSH", "XDG_CONFIG_HOME"],
                ),
                (
                    "core.sshCommand",
                    vec![
                        ("PATH", path_with(&bin)),
                        ("HOME", configured_home.into_os_string()),
                        (CHILD_URL, url),
                    ],
                    vec!["GIT_SSH_COMMAND", "GIT_SSH", "XDG_CONFIG_HOME"],
                ),
            ];
            for (what, envs, remove) in cases {
                let _ = std::fs::remove_file(&log);
                let out = run_child("child_ls_remote", &envs, &remove);
                let stdout = String::from_utf8_lossy(&out.stdout);
                assert!(stdout.contains("ls_remote ok: false"), "{what}: {stdout}");
                let calls = recorded(&log);
                let ran: Vec<&str> = calls
                    .lines()
                    .filter(|l| *l == "ssh" || *l == "operator-ssh")
                    .collect();
                assert!(!ran.is_empty(), "{what}: no ssh ran");
                assert!(
                    ran.iter().all(|l| *l == "operator-ssh"),
                    "{what}: the server's ssh command replaced the operator's: {calls:?}"
                );
            }
        }

        /// Audit P1, T-10 (`transfer_limit`): `EXOGRAPH_GIT_TIMEOUT_SECONDS=0` is not a
        /// limit of zero seconds, which would kill every clone and fetch at once, but
        /// the default ([`crate::git::TRANSFER_LIMIT`]): only a number above zero is
        /// kept. A clone under it succeeds.
        #[test]
        fn a_transfer_limit_of_zero_seconds_is_the_default_and_not_zero() {
            let tmp = tempfile::tempdir().unwrap();
            let mut up = TestRepo::init(tmp.path().join("up"));
            up.write("a.txt", "one\n");
            up.commit("First");
            let default = crate::git::TRANSFER_LIMIT.as_secs();
            for (value, limit) in [("0", default), (" 0 ", default), ("7", 7)] {
                let dest = tmp
                    .path()
                    .join(format!("m-{}.git", value.trim().replace(' ', "-")));
                let out = run_child(
                    "child_ensure",
                    &[
                        ("EXOGRAPH_GIT_TIMEOUT_SECONDS", value.into()),
                        (CHILD_URL, up.url().into()),
                        (CHILD_DEST, dest.clone().into_os_string()),
                    ],
                    &[],
                );
                let stdout = String::from_utf8_lossy(&out.stdout);
                assert!(
                    stdout.contains(&format!("transfer limit: {limit} s")),
                    "{value:?}: {stdout}"
                );
                assert!(stdout.contains("ensure ok: true"), "{value:?}: {stdout}");
                assert!(dest.join("HEAD").is_file(), "{value:?}");
            }
        }
    }

    /// A listener that accepts connections and never answers them, and its URL.
    fn silent_remote() -> (std::net::TcpListener, String) {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        (listener, format!("http://127.0.0.1:{port}/slow.git"))
    }

    #[test]
    fn a_remote_that_accepts_and_never_answers_does_not_hold_git_for_ever() {
        let (_listener, url) = silent_remote();
        let started = Instant::now();
        let outcome = run_git(
            None,
            ["ls-remote", "--quiet", "--", url.as_str(), "HEAD"],
            Some(&url),
            Duration::from_secs(2),
        );
        let message = outcome.unwrap_err().to_string();
        assert!(
            message.contains("did not finish within 2 seconds"),
            "{message}"
        );
        assert!(started.elapsed() < Duration::from_secs(20));
    }

    #[test]
    fn a_thread_can_have_its_git_commands_stopped() {
        let (_listener, url) = silent_remote();
        let flag = Arc::new(AtomicBool::new(false));
        let stop = flag.clone();
        let stopper = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(300));
            stop.store(true, Ordering::Relaxed);
        });
        let worker = std::thread::spawn(move || {
            cancel_when(flag);
            let started = Instant::now();
            let outcome = run_git(
                None,
                ["ls-remote", "--quiet", "--", url.as_str(), "HEAD"],
                Some(&url),
                Duration::from_secs(50),
            );
            (outcome, started.elapsed())
        });
        stopper.join().unwrap();
        let (outcome, took) = worker.join().unwrap();
        let message = outcome.unwrap_err().to_string();
        assert!(message.contains("was stopped because"), "{message}");
        assert!(took < Duration::from_secs(20));
    }

    #[test]
    fn the_output_of_git_is_returned() {
        let out = run_git(None, ["--version"], None, LOCAL_LIMIT).unwrap();
        assert!(String::from_utf8_lossy(&out).starts_with("git version"));
    }

    #[test]
    fn which_urls_are_fetched_over_ssh() {
        for url in ["git@github.com:acme/payments.git", "ssh://git@host/x.git"] {
            assert!(is_ssh_url(url), "{url}");
        }
        for url in [
            "https://github.com/acme/payments.git",
            "file:///tmp/x.git",
            "/tmp/x.git",
            "C:\\repos\\x.git",
            "../x.git",
        ] {
            assert!(!is_ssh_url(url), "{url}");
        }
    }

    #[test]
    fn object_formats() {
        assert_eq!(ObjectFormat::Sha1.as_str(), "sha1");
        assert_eq!(ObjectFormat::parse("sha256"), Some(ObjectFormat::Sha256));
        assert_eq!(ObjectFormat::parse("md5"), None);
        assert_eq!(ObjectFormat::Sha1.oid_len(), 20);
        assert_eq!(ObjectFormat::Sha256.oid_len(), 32);
    }

    #[test]
    fn subject_and_body() {
        let c = |message: &str| CommitInfo {
            oid: Oid::from_bytes(&[1; 20]).unwrap(),
            tree: Oid::from_bytes(&[2; 20]).unwrap(),
            parents: vec![],
            author: Signature {
                name: "a".into(),
                email: "a@example.test".into(),
                time: 0,
            },
            committer: Signature {
                name: "a".into(),
                email: "a@example.test".into(),
                time: 0,
            },
            message: message.to_string(),
        };
        let one = c("Fix the cache\n");
        assert_eq!(one.subject(), "Fix the cache");
        assert_eq!(one.body(), "");
        let two = c("Fix the cache\n\nIt went stale.\n\nCo-Authored-By: X <x@example.test>\n");
        assert_eq!(two.subject(), "Fix the cache");
        assert_eq!(
            two.body(),
            "It went stale.\n\nCo-Authored-By: X <x@example.test>"
        );
        assert_eq!(c("").subject(), "");
        assert_eq!(c("no newline").subject(), "no newline");
        assert_eq!(c("crlf\r\n\r\nbody\r\n").subject(), "crlf");
        assert_eq!(c("crlf\r\n\r\nbody\r\n").body(), "body");
    }

    #[test]
    fn git_commands_ignore_a_repository_named_by_the_environment() {
        let mut cmd = Command::new("git");
        cmd.env("GIT_DIR", "/somewhere/else/.git")
            .env("GIT_INDEX_FILE", "/somewhere/else/.git/index");
        isolate_git_location(&mut cmd);
        let removed: Vec<&OsStr> = cmd
            .get_envs()
            .filter(|(_, value)| value.is_none())
            .map(|(name, _)| name)
            .collect();
        for name in GIT_LOCATION_ENV {
            assert!(removed.contains(&OsStr::new(name)), "{name}");
        }
    }

    #[test]
    fn a_failing_git_command_reports_stderr() {
        let err = run_git(None, ["definitely-not-a-git-command"], None, LOCAL_LIMIT).unwrap_err();
        assert!(matches!(err, Error::Git(_)));
        assert!(err.to_string().contains("definitely-not-a-git-command"));
    }
}
