//! Test support: small throwaway git repositories with scripted commits.
//!
//! Every module's tests, and the evaluation harness, build their fixtures with this. It
//! only shells out to system git, in the directory it is given, and it panics on any
//! failure, because a fixture that cannot be built is a broken test and not a condition
//! to handle.
//!
//! Author and committer names, emails and dates are fixed through git's environment
//! variables, and the user's and the system's git configuration are not read. The same
//! script therefore produces the same object ids on every machine.
//!
//! ```no_run
//! use exograph::git::testkit::TestRepo;
//!
//! let tmp = std::env::temp_dir().join("example-fixture");
//! let mut repo = TestRepo::init(&tmp);
//! repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
//! let first = repo.commit("Add price");
//! repo.write("src/lib.rs", "pub fn price() -> u32 { 2 }\n");
//! let second = repo.commit("Raise the price\n\nCo-Authored-By: Bot <bot@example.test>");
//! assert_ne!(first, second);
//! // Hand `repo.url()` to `[[repo]] url` in a test root's exograph.toml.
//! ```

use std::path::{Path, PathBuf};
use std::process::Command;

use crate::util::Oid;

/// Author and committer of every commit unless a call says otherwise.
pub const AUTHOR_NAME: &str = "Ada Fixture";
pub const AUTHOR_EMAIL: &str = "ada@example.test";

/// Author and committer time of the first commit: 2023-11-14T22:13:20Z.
pub const BASE_TIME: i64 = 1_700_000_000;

/// Each later commit, tag or note is this many seconds after the one before.
pub const STEP_SECONDS: i64 = 3_600;

/// A working repository on branch `main`, driven by system git.
#[derive(Debug)]
pub struct TestRepo {
    dir: PathBuf,
    /// Time the next commit, tag or note will carry.
    clock: i64,
}

impl TestRepo {
    /// Creates `dir` (and its parents) and initialises an empty repository in it, with
    /// `main` as the branch to be born.
    pub fn init(dir: impl AsRef<Path>) -> TestRepo {
        let dir = dir.as_ref().to_path_buf();
        std::fs::create_dir_all(&dir).expect("create the fixture directory");
        let repo = TestRepo {
            dir,
            clock: BASE_TIME,
        };
        // The object format is pinned like the branch name: the binary reads SHA-1
        // repositories only, and git's default for a new repository can be changed by
        // the environment and will change with git 3.
        repo.git(&[
            "init",
            "--quiet",
            "--initial-branch=main",
            "--object-format=sha1",
        ]);
        repo
    }

    /// The working directory.
    pub fn path(&self) -> &Path {
        &self.dir
    }

    /// The path as a clone URL, for `[[repo]] url`.
    pub fn url(&self) -> String {
        self.dir.to_string_lossy().into_owned()
    }

    /// The time the next commit will carry, as Unix seconds.
    pub fn next_time(&self) -> i64 {
        self.clock
    }

    /// Sets the time the next commit will carry.
    pub fn set_time(&mut self, unix: i64) -> &mut Self {
        self.clock = unix;
        self
    }

    /// Writes a file, creating its directories. A directory of the same name is
    /// replaced.
    pub fn write(&self, rel: &str, content: impl AsRef<[u8]>) -> &Self {
        let path = self.dir.join(rel);
        if path.is_dir() {
            std::fs::remove_dir_all(&path).expect("replace a directory with a file");
        }
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).expect("create the file's directories");
        }
        std::fs::write(&path, content).expect("write a fixture file");
        self
    }

    /// Removes a file or a whole directory. Missing paths are ignored.
    pub fn remove(&self, rel: &str) -> &Self {
        let path = self.dir.join(rel);
        if path.is_dir() && !path.is_symlink() {
            std::fs::remove_dir_all(&path).expect("remove a fixture directory");
        } else if path.exists() || path.is_symlink() {
            std::fs::remove_file(&path).expect("remove a fixture file");
        }
        self
    }

    /// Creates a symbolic link at `rel` pointing at `target` (kept as written).
    pub fn symlink(&self, rel: &str, target: &str) -> &Self {
        let path = self.dir.join(rel);
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).expect("create the link's directories");
        }
        #[cfg(unix)]
        std::os::unix::fs::symlink(target, &path).expect("create a symbolic link");
        #[cfg(not(unix))]
        {
            // Without symlink support, store the entry in the index directly.
            let blob = self.git_stdin(&["hash-object", "-w", "--stdin"], target.as_bytes());
            self.git(&[
                "update-index",
                "--add",
                "--cacheinfo",
                &format!("120000,{},{rel}", blob.trim()),
            ]);
        }
        self
    }

    /// Marks a tracked or untracked file executable in the next commit.
    pub fn set_executable(&self, rel: &str) -> &Self {
        self.git(&["add", "--", rel]);
        self.git(&["update-index", "--chmod=+x", "--", rel]);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let path = self.dir.join(rel);
            let mut perms = std::fs::metadata(&path)
                .expect("stat a fixture file")
                .permissions();
            perms.set_mode(0o755);
            std::fs::set_permissions(&path, perms).expect("chmod a fixture file");
        }
        self
    }

    /// Stages everything and commits it as [`AUTHOR_NAME`], then advances the clock. An
    /// empty commit is allowed. Returns the new commit's id.
    pub fn commit(&mut self, message: &str) -> Oid {
        self.commit_as(message, AUTHOR_NAME, AUTHOR_EMAIL)
    }

    /// Like [`TestRepo::commit`], with another author. The committer stays
    /// [`AUTHOR_NAME`].
    pub fn commit_as(&mut self, message: &str, author_name: &str, author_email: &str) -> Oid {
        self.git(&["add", "--all"]);
        self.run(
            &[
                "commit",
                "--quiet",
                "--allow-empty",
                "--no-verify",
                "-m",
                message,
            ],
            Some((author_name, author_email)),
            None,
        );
        self.clock += STEP_SECONDS;
        self.head()
    }

    /// Creates a branch at the current commit, without switching to it.
    pub fn branch(&self, name: &str) -> &Self {
        self.git(&["branch", "--", name]);
        self
    }

    /// Switches to an existing branch.
    pub fn checkout(&self, name: &str) -> &Self {
        self.git(&["checkout", "--quiet", name]);
        self
    }

    /// Merges `branch` into the current branch with a merge commit (never a
    /// fast-forward), then advances the clock. Returns the merge commit's id.
    pub fn merge(&mut self, branch: &str, message: &str) -> Oid {
        self.git(&[
            "merge",
            "--quiet",
            "--no-ff",
            "--no-verify",
            "-m",
            message,
            branch,
        ]);
        self.clock += STEP_SECONDS;
        self.head()
    }

    /// Tags the current commit. With a message the tag is annotated, otherwise
    /// lightweight.
    pub fn tag(&mut self, name: &str, message: Option<&str>) -> &mut Self {
        match message {
            Some(m) => {
                self.git(&["tag", "-a", "-m", m, "--", name]);
                self.clock += STEP_SECONDS;
            }
            None => {
                self.git(&["tag", "--", name]);
            }
        }
        self
    }

    /// Attaches a git note to `commit` under `notes_ref` (for example `refs/notes/ai`),
    /// replacing any note already there, then advances the clock.
    pub fn add_note(&mut self, notes_ref: &str, commit: &Oid, text: &str) -> &mut Self {
        self.git(&[
            "notes",
            "--ref",
            notes_ref,
            "add",
            "--force",
            "-m",
            text,
            &commit.to_hex(),
        ]);
        self.clock += STEP_SECONDS;
        self
    }

    /// The id of the current commit.
    pub fn head(&self) -> Oid {
        self.rev("HEAD")
    }

    /// The commit id a revision names.
    pub fn rev(&self, rev: &str) -> Oid {
        let out = self.git(&["rev-parse", "--verify", &format!("{rev}^{{commit}}")]);
        Oid::from_hex(out.trim()).expect("git rev-parse prints a full object id")
    }

    /// Runs any git command in the repository and returns its standard output. The
    /// fixed identity and the current clock apply.
    pub fn git(&self, args: &[&str]) -> String {
        self.run(args, None, None)
    }

    /// Like [`TestRepo::git`], feeding `stdin` to the command.
    pub fn git_stdin(&self, args: &[&str], stdin: &[u8]) -> String {
        self.run(args, None, Some(stdin))
    }

    fn run(&self, args: &[&str], author: Option<(&str, &str)>, stdin: Option<&[u8]>) -> String {
        let date = format!("{} +0000", self.clock);
        let (author_name, author_email) = author.unwrap_or((AUTHOR_NAME, AUTHOR_EMAIL));
        let mut cmd = Command::new("git");
        // A test run from a git hook must not touch the repository the hook runs in.
        super::isolate_git_location(&mut cmd);
        cmd.arg("-C")
            .arg(&self.dir)
            .args([
                "-c",
                "commit.gpgsign=false",
                "-c",
                "tag.gpgsign=false",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "advice.detachedHead=false",
                "-c",
                "protocol.file.allow=always",
                // No background work in a fixture: from git 2.47 every commit starts a
                // detached `git maintenance` process, which would repack a repository
                // that a test is reading or deleting.
                "-c",
                "maintenance.auto=false",
                "-c",
                "gc.auto=0",
            ])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_SYSTEM", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env_remove("GIT_DEFAULT_HASH")
            .env("GIT_TERMINAL_PROMPT", "0")
            .env("LC_ALL", "C")
            .env("TZ", "UTC")
            .env("GIT_AUTHOR_NAME", author_name)
            .env("GIT_AUTHOR_EMAIL", author_email)
            .env("GIT_AUTHOR_DATE", &date)
            .env("GIT_COMMITTER_NAME", AUTHOR_NAME)
            .env("GIT_COMMITTER_EMAIL", AUTHOR_EMAIL)
            .env("GIT_COMMITTER_DATE", &date)
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped());
        let output = match stdin {
            None => cmd
                .stdin(std::process::Stdio::null())
                .output()
                .expect("run system git"),
            Some(bytes) => {
                use std::io::Write;
                let mut child = cmd
                    .stdin(std::process::Stdio::piped())
                    .spawn()
                    .expect("run system git");
                child
                    .stdin
                    .take()
                    .expect("git's stdin is piped")
                    .write_all(bytes)
                    .expect("write to git's stdin");
                child.wait_with_output().expect("wait for system git")
            }
        };
        assert!(
            output.status.success(),
            "git {:?} failed in {}: {}",
            args,
            self.dir.display(),
            String::from_utf8_lossy(&output.stderr)
        );
        String::from_utf8_lossy(&output.stdout).into_owned()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scripted_commits_have_fixed_ids_and_dates() {
        let build = |dir: &Path| {
            let mut repo = TestRepo::init(dir);
            repo.write("a.txt", "one\n");
            let first = repo.commit("first");
            repo.write("a.txt", "two\n");
            let second = repo.commit_as("second", "Grace Fixture", "grace@example.test");
            (repo, first, second)
        };
        let tmp = tempfile::tempdir().unwrap();
        let (repo, a1, a2) = build(&tmp.path().join("one"));
        let (_, b1, b2) = build(&tmp.path().join("two"));
        assert_eq!((a1, a2), (b1, b2));
        assert_ne!(a1, a2);
        assert_eq!(repo.head(), a2);
        assert_eq!(repo.rev("HEAD~1"), a1);
        assert_eq!(repo.next_time(), BASE_TIME + 2 * STEP_SECONDS);
        let log = repo.git(&["log", "--format=%an|%ae|%at|%cn|%ct|%s"]);
        let lines: Vec<&str> = log.lines().collect();
        assert_eq!(
            lines,
            [
                format!(
                    "Grace Fixture|grace@example.test|{0}|{AUTHOR_NAME}|{0}|second",
                    BASE_TIME + STEP_SECONDS
                ),
                format!("{AUTHOR_NAME}|{AUTHOR_EMAIL}|{BASE_TIME}|{AUTHOR_NAME}|{BASE_TIME}|first"),
            ]
        );
        assert_eq!(repo.git(&["branch", "--show-current"]).trim(), "main");
        assert!(repo.url().ends_with("one"));
    }

    #[test]
    fn branches_merges_tags_and_removals() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("r"));
        repo.write("dir/a.txt", "a\n").write("b.txt", "b\n");
        let base = repo.commit("base");
        repo.branch("side").checkout("side");
        repo.write("side.txt", "s\n");
        let side = repo.commit("side work");
        repo.checkout("main");
        assert_eq!(repo.head(), base);
        let merged = repo.merge("side", "merge side");
        let parents = repo.git(&["log", "-1", "--format=%P"]);
        assert_eq!(parents.trim(), format!("{base} {side}"));
        repo.tag("light", None).tag("heavy", Some("annotated"));
        assert_eq!(repo.rev("light"), merged);
        assert_eq!(repo.rev("heavy"), merged);
        repo.remove("dir").remove("absent.txt");
        let after = repo.commit("drop dir");
        let files = repo.git(&["ls-tree", "-r", "--name-only", &after.to_hex()]);
        assert_eq!(files.lines().collect::<Vec<_>>(), ["b.txt", "side.txt"]);
        let empty = repo.commit("nothing changed");
        assert_ne!(empty, after, "an empty commit is allowed");
        let hashed = repo.git_stdin(&["hash-object", "--stdin"], b"b\n");
        assert_eq!(hashed.trim().len(), 40);
    }
}
