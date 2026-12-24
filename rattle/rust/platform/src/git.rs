//! System git in a vault: `exo_tools`' `VaultGit`. The reference's `src/git/mod.rs`
//! (`run_git`), as far as a command that talks to no remote needs it.

use std::ffi::OsString;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

/// How long a git command may take before it is killed.
const LIMIT: Duration = Duration::from_secs(60);

/// The variables of the server's environment that reach git, when set: the reference's
/// list, but for what only git for Windows needs. Nothing else does: no `GIT_DIR` or
/// other variable that points git at another repository, no `GIT_CONFIG*`, no
/// `GIT_TRACE*`.
const PASSED_ENV: [&str; 24] = [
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
    "XDG_RUNTIME_DIR",
    "KRB5CCNAME",
    "GIT_TEST_ASSUME_DIFFERENT_OWNER",
];

/// The directory above `dir`, for `GIT_CEILING_DIRECTORIES`: git takes `dir` itself for
/// the repository or finds none, and never a repository further up. `None` when there is
/// none above, or `dir` cannot be resolved, in which case git cannot change to it either.
fn ceiling_above(dir: &Path) -> Result<Option<OsString>, String> {
    let above = match std::fs::canonicalize(dir) {
        Ok(full) => full.parent().map(Path::to_path_buf),
        Err(_) => None,
    };
    let Some(above) = above else {
        return Ok(None);
    };
    std::env::join_paths([&above]).map(Some).map_err(|_| {
        format!(
            "{}: git cannot be told to stop its search for a repository at this directory, as its path holds the separator of path lists; move the root to a path without it",
            above.display()
        )
    })
}

/// Reads a pipe to its end on a thread of its own, so a command that fills one pipe
/// while the other is read cannot block.
fn drain(mut pipe: impl std::io::Read + Send + 'static) -> Receiver<Vec<u8>> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = pipe.read_to_end(&mut bytes);
        let _ = tx.send(bytes);
    });
    rx
}

/// Runs git in the vault at `dir`, for its own repository only, with no hook, no
/// file-system monitor, no prompt and nothing on standard input; its standard output.
pub fn vault_git(dir: &Path, args: &[&str]) -> Result<Vec<u8>, String> {
    run(Some(dir), args, LIMIT)
}

/// Runs git for `exograph repo add`, which looks at a local repository before it is
/// configured: in `dir`, for the repository there only, or, with no `dir`, in a
/// directory that is no repository, where only the user's and the system's
/// configuration count.
/// As [`vault_git`] otherwise. `exo_cli`'s `Runner::git`.
pub fn local_git(dir: Option<&Path>, args: &[&str]) -> Result<Vec<u8>, String> {
    run(dir, args, LIMIT)
}

/// Where a command given no directory runs: one that is in no repository, the
/// reference's `neutral_dir` on Unix.
const NEUTRAL_DIR: &str = "/";

fn run(dir: Option<&Path>, args: &[&str], limit: Duration) -> Result<Vec<u8>, String> {
    let shown = shown(args);
    let mut command = Command::new("git");
    command.env_clear();
    for name in PASSED_ENV {
        if let Some(value) = std::env::var_os(name) {
            command.env(name, value);
        }
    }
    let start = match dir {
        Some(dir) => {
            command.arg("-C").arg(dir);
            dir
        }
        None => {
            command.current_dir(NEUTRAL_DIR);
            Path::new(NEUTRAL_DIR)
        }
    };
    if let Some(ceiling) = ceiling_above(start)? {
        command.env("GIT_CEILING_DIRECTORIES", ceiling);
    }
    let spawned = command
        .args([
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
        ])
        .args(args)
        .env("GIT_TERMINAL_PROMPT", "0")
        .env("LC_ALL", "C")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn();
    let mut child = match spawned {
        Ok(child) => child,
        Err(e) => return Err(format!("could not run system git ({shown}): {e}")),
    };
    let stdout = child.stdout.take().map(drain);
    let stderr = child.stderr.take().map(drain);

    let started = Instant::now();
    let mut pause = Duration::from_millis(1);
    let status = loop {
        let failed = match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if started.elapsed() < limit => {
                std::thread::sleep(pause);
                pause = (pause * 2).min(Duration::from_millis(50));
                continue;
            }
            Ok(None) => format!(
                "git {shown} did not finish within {} seconds and was stopped",
                limit.as_secs()
            ),
            Err(e) => format!("could not wait for git {shown}: {e}"),
        };
        let _ = child.kill();
        let _ = child.wait();
        return Err(failed);
    };
    // git has ended. A helper that outlives it may still hold the pipes open, so the
    // output is waited for only briefly once the exit status is known.
    let patience = Duration::from_secs(if status.success() { 30 } else { 2 });
    let said = |pipe: Option<Receiver<Vec<u8>>>| {
        pipe.and_then(|rx| rx.recv_timeout(patience).ok())
            .unwrap_or_default()
    };
    let out = said(stdout);
    if status.success() {
        return Ok(out);
    }
    let err = String::from_utf8_lossy(&said(stderr)).into_owned();
    let brief: Vec<&str> = err.lines().take(6).collect();
    Err(format!(
        "git {shown} failed ({status}): {}",
        brief.join(" | ")
    ))
}

/// The word an error calls the command by, as the reference does: its first argument.
fn shown(args: &[&str]) -> String {
    args.first().map(|arg| arg.to_string()).unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use exo_tools::commits::{Pending, commit_pending, commit_vault};
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;

    struct Temp(PathBuf);

    impl Temp {
        fn new(name: &str) -> Temp {
            let dir =
                std::env::temp_dir().join(format!("exo_platform-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).unwrap();
            Temp(dir)
        }

        /// A git working tree at `name` in it.
        fn repository(&self, name: &str) -> PathBuf {
            let dir = self.0.join(name);
            std::fs::create_dir_all(&dir).unwrap();
            git(&dir, &["init", "-q"]);
            dir
        }
    }

    impl Drop for Temp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn git(dir: &Path, args: &[&str]) -> String {
        String::from_utf8(vault_git(dir, args).unwrap()).unwrap()
    }

    #[test]
    fn a_commit_names_the_write_ids_it_adds() {
        let temp = Temp::new("ids");
        let dir = temp.repository("vault");
        assert_eq!(commit_vault(vault_git, &dir), Ok(None), "nothing to commit");
        let log = dir.join(".exograph/writes/2026-12");
        std::fs::create_dir_all(&log).unwrap();
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        std::fs::write(
            log.join("s1.jsonl"),
            "{\"v\":1,\"id\":\"s1.1\"}\n{\"v\":1,\"id\":\"s1.2\"}\n",
        )
        .unwrap();
        assert_eq!(
            commit_vault(vault_git, &dir),
            Ok(Some(vec!["s1.1".to_string(), "s1.2".to_string()]))
        );
        let body = git(&dir, &["log", "-1", "--format=%an <%ae>%n%B"]);
        assert_eq!(
            body.trim_end(),
            "exograph <exograph@localhost>\nexograph: 2 writes\n\nExograph-Write: s1.1\nExograph-Write: s1.2"
        );
        assert_eq!(git(&dir, &["status", "--porcelain"]), "");

        // The next commit names only the lines it adds.
        std::fs::write(
            log.join("s1.jsonl"),
            "{\"v\":1,\"id\":\"s1.1\"}\n{\"v\":1,\"id\":\"s1.2\"}\n{\"v\":1,\"id\":\"s1.3\"}\n",
        )
        .unwrap();
        assert_eq!(
            commit_vault(vault_git, &dir),
            Ok(Some(vec!["s1.3".to_string()]))
        );
        assert_eq!(git(&dir, &["rev-list", "--count", "HEAD"]).trim(), "2");
        assert_eq!(commit_vault(vault_git, &dir), Ok(None));
    }

    #[test]
    fn a_commit_runs_no_hook() {
        let temp = Temp::new("hooks");
        let dir = temp.repository("vault");
        let ran = temp.0.join("ran");
        std::fs::create_dir(&ran).unwrap();
        let elsewhere = temp.0.join("hooks");
        std::fs::create_dir(&elsewhere).unwrap();
        std::fs::create_dir_all(dir.join(".git/hooks")).unwrap();
        for hook in [
            "pre-commit",
            "prepare-commit-msg",
            "commit-msg",
            "post-commit",
            "reference-transaction",
            "post-index-change",
        ] {
            for hooks in [dir.join(".git/hooks"), elsewhere.clone()] {
                let path = hooks.join(hook);
                std::fs::write(
                    &path,
                    format!("#!/bin/sh\ntouch '{}/{hook}'\n", ran.display()),
                )
                .unwrap();
                std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
            }
        }
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        assert_eq!(commit_vault(vault_git, &dir), Ok(Some(Vec::new())));
        git(
            &dir,
            &["config", "core.hooksPath", elsewhere.to_str().unwrap()],
        );
        std::fs::write(dir.join("b.md"), "# B\n").unwrap();
        assert_eq!(commit_vault(vault_git, &dir), Ok(Some(Vec::new())));
        assert_eq!(
            git(&dir, &["log", "--format=%s"]),
            "exograph: vault changes without a write id\n".repeat(2)
        );
        assert_eq!(std::fs::read_dir(&ran).unwrap().count(), 0, "hooks ran");
    }

    /// What a writer killed before its rename leaves, in any directory, is never staged;
    /// a file of another name ending in `.tmp` is the vault's and is committed.
    #[test]
    fn a_commit_leaves_out_the_temporary_files_of_writes() {
        let temp = Temp::new("temps");
        let dir = temp.repository("vault");
        std::fs::create_dir_all(dir.join("projects")).unwrap();
        for name in [
            ".a.md.0123456789ab-0123456789abcdef.tmp",
            "projects/.p.md.0123456789ab-0123456789abcdef.tmp",
            "projects/.0f1e2d3c.md.author-0123456789abcdef.tmp",
        ] {
            std::fs::write(dir.join(name), "half a note").unwrap();
        }
        assert_eq!(
            commit_vault(vault_git, &dir),
            Ok(None),
            "only leftovers: no commit"
        );
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        std::fs::write(dir.join("projects/.p.md.draft.tmp"), "the owner's\n").unwrap();
        assert_eq!(commit_vault(vault_git, &dir), Ok(Some(Vec::new())));
        assert_eq!(git(&dir, &["ls-files"]), "a.md\nprojects/.p.md.draft.tmp\n");
    }

    #[test]
    fn a_directory_that_is_not_its_own_repository_is_left_alone() {
        let temp = Temp::new("outer");
        let outer = temp.repository("outer");
        let inner = outer.join("vaults/person/alice");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join("a.md"), "# A\n").unwrap();
        assert_eq!(commit_vault(vault_git, &inner), Ok(None));
        // Nor does git itself look further up, whatever `.git` is there.
        std::fs::create_dir(inner.join(".git")).unwrap();
        assert!(
            commit_vault(vault_git, &inner)
                .unwrap_err()
                .contains("not a git repository")
        );
        assert!(git(&outer, &["status", "--porcelain"]).contains("vaults/"));
    }

    /// A git lock left in a vault fails every commit tick of that vault: each one is
    /// counted, and the vault stays pending, until a commit goes through.
    #[test]
    fn failed_commit_ticks_are_counted_until_one_succeeds() {
        let temp = Temp::new("failures");
        let dir = temp.repository("vaults/person/alex");
        std::fs::write(dir.join("a.md"), "# A\n").unwrap();
        std::fs::write(
            temp.0.join("exograph.toml"),
            "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n",
        )
        .unwrap();
        let config = exo_config::Config::load(&temp.0).unwrap().write_config();
        let state = exo_write::store::RootState::new();
        let root = exo_write::store::Root::open(&temp.0, &config, &state).unwrap();
        let pending = Pending::new();
        let alex = ["person/alex".to_string()];
        let quiet: fn(&str) = |_| {};
        std::fs::write(dir.join(".git/index.lock"), "").unwrap();
        pending.mark_text("person/alex");
        for tick in 1..=3 {
            commit_pending(vault_git, &root, &pending, quiet);
            assert_eq!(pending.failed_commits(&alex), tick);
        }
        std::fs::remove_file(dir.join(".git/index.lock")).unwrap();
        commit_pending(vault_git, &root, &pending, quiet);
        assert_eq!(pending.failed_commits(&alex), 0);
        assert!(pending.take().is_empty());
        assert_eq!(git(&dir, &["rev-list", "--count", "HEAD"]).trim(), "1");
    }

    /// `exograph repo add` looks at a directory and at no repository above it; with no
    /// directory, the configuration of no repository counts.
    #[test]
    fn a_local_command_sees_the_repository_it_runs_in_or_none() {
        let temp = Temp::new("local");
        let dir = temp.repository("code");
        git(
            &dir,
            &[
                "config",
                "url.https://example.test/fork/.insteadOf",
                "acme-fork/",
            ],
        );
        let sent = |dir: Option<&Path>| {
            let args = ["ls-remote", "--get-url", "--", "acme-fork/x.git"];
            String::from_utf8(local_git(dir, &args).unwrap()).unwrap()
        };
        assert_eq!(sent(Some(&dir)), "https://example.test/fork/x.git\n");
        assert_eq!(sent(None), "acme-fork/x.git\n");
        // A directory inside a repository is none itself.
        let inside = dir.join("src");
        std::fs::create_dir(&inside).unwrap();
        assert!(local_git(Some(&dir), &["rev-parse", "--git-dir"]).is_ok());
        // The whole message, as the reference's `run_git` words it: the command by its
        // first argument, how it ended, and what git wrote.
        assert_eq!(
            local_git(Some(&inside), &["rev-parse", "--git-dir"]),
            Err("git rev-parse failed (exit status: 128): fatal: not a git repository (or any of the parent directories): .git".to_string())
        );
        // No other argument is named: one may be a URL with a token in it.
        let secret = "https://someone:t0ken@example.test/a.git?token=s3cret";
        assert_eq!(
            shown(&["ls-remote", "--get-url", "--", secret]),
            "ls-remote"
        );
        let failed = local_git(
            Some(&dir),
            &["ls-remote", "--get-url", "--no-such-option", secret],
        )
        .unwrap_err();
        assert!(
            failed.starts_with("git ls-remote failed (exit status: 129): "),
            "{failed}"
        );
        assert!(
            !failed.contains("t0ken") && !failed.contains("s3cret"),
            "{failed}"
        );
        // git cannot be told to stop above a directory whose path reads as two.
        let odd = temp.0.join("team:work/code");
        std::fs::create_dir_all(&odd).unwrap();
        let refused = local_git(Some(&odd), &["rev-parse", "--git-dir"]).unwrap_err();
        assert!(refused.contains("the separator of path lists"), "{refused}");
    }

    #[test]
    fn a_git_that_does_not_end_is_stopped() {
        let temp = Temp::new("slow");
        let dir = temp.repository("vault");
        // The `#` keeps the arguments from `sleep`.
        git(&dir, &["config", "alias.nap", "!sleep 20 #"]);
        let started = Instant::now();
        let secret = "https://someone:t0ken@example.test/a.git?token=s3cret";
        let ended = run(Some(&dir), &["nap", secret], Duration::from_millis(200));
        assert_eq!(
            ended,
            Err("git nap did not finish within 0 seconds and was stopped".to_string())
        );
        assert!(started.elapsed() < Duration::from_secs(10));
    }
}
