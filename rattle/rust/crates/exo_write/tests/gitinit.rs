//! System git takes the skeleton a new vault gets ([`exo_write::GitSkeleton`]) for a
//! repository.
//!
//! **cargo only.** It starts `git` (`std::process::Command`), which Rattle cannot do. As
//! an integration test outside `src/` it is never read by Rattle (its rules take only
//! `src/**`); `src/tests/gitinit.rs` checks the skeleton's files under both toolchains.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use exo_write::{GitSkeleton, VaultInit};

static NEXT_DIR: AtomicU64 = AtomicU64::new(0);

/// A directory that is removed when the value is dropped.
struct TempDir {
    path: PathBuf,
}

impl TempDir {
    fn new() -> TempDir {
        let n = NEXT_DIR.fetch_add(1, Ordering::SeqCst);
        let base = std::env::temp_dir().join(format!("exo_write-it-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        // The path without links on the way, as git reports it.
        let path = std::fs::canonicalize(&base).unwrap();
        TempDir { path }
    }

    fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.path);
    }
}

/// System git, when there is one, takes the skeleton for a repository.
#[test]
fn system_git_reads_it() {
    let dir = TempDir::new();
    GitSkeleton.init_working_tree(dir.path()).unwrap();
    std::fs::write(dir.path().join("a.md"), "# A\n").unwrap();
    let out = std::process::Command::new("git")
        .args(["status", "--porcelain=v1", "--branch"])
        .current_dir(dir.path())
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .output();
    let Ok(out) = out else { return };
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        "## No commits yet on master\n?? a.md\n"
    );
    let top = std::process::Command::new("git")
        .args(["rev-parse", "--show-toplevel"])
        .current_dir(dir.path())
        .output()
        .unwrap();
    let shown = String::from_utf8_lossy(&top.stdout).trim().to_string();
    assert_eq!(std::path::Path::new(&shown), dir.path());
}
