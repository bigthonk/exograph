//! The git skeleton a new vault gets ([`crate::GitSkeleton`]). System git's view of it
//! is `tests/gitinit.rs` (cargo only: it starts a process).

use crate::testkit::TempDir;
use crate::{GitSkeleton, VaultInit};

#[test]
fn the_skeleton_is_what_git_init_writes() {
    let dir = TempDir::new();
    GitSkeleton.init_working_tree(dir.path()).unwrap();
    let git = dir.path().join(".git");
    assert_eq!(
        std::fs::read_to_string(git.join("HEAD")).unwrap(),
        "ref: refs/heads/master\n"
    );
    for sub in [
        "objects/info",
        "objects/pack",
        "refs/heads",
        "refs/tags",
        "info",
    ] {
        assert!(git.join(sub).is_dir(), "{sub}");
    }
}

#[test]
fn only_what_is_missing_is_added() {
    let dir = TempDir::new();
    let git = dir.path().join(".git");
    std::fs::create_dir_all(&git).unwrap();
    std::fs::write(git.join("HEAD"), "ref: refs/heads/main\n").unwrap();
    GitSkeleton.init_working_tree(dir.path()).unwrap();
    GitSkeleton.init_working_tree(dir.path()).unwrap();
    assert_eq!(
        std::fs::read_to_string(git.join("HEAD")).unwrap(),
        "ref: refs/heads/main\n"
    );
    assert!(git.join("config").is_file() && git.join("refs/tags").is_dir());
}
