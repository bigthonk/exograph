//! The modes of the index the program makes, with the umask set to 022 by the shell that
//! starts it (`docs/CONTRACT.md`, section 1 and row 88: directories 0700, files 0600,
//! however open the umask). Cargo only: these tests start `/bin/sh`, `git` and the program,
//! and a test cannot set its own umask with the standard library alone.

use std::os::unix::fs::PermissionsExt as _;
use std::path::{Path, PathBuf};
use std::process::Command;

const EXOGRAPH: &str = env!("CARGO_BIN_EXE_exograph");
const REPO: &str = "example.test/acme/tiny";
const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[[repo]]\nurl = \"https://example.test/acme/tiny.git\"\nid = \"example.test/acme/tiny\"\n\n[people.alex]\n\n[agents.codex]\nowner = \"person:alex\"\n";
const LINE: &str = r#"{"note":"decisions/ledger.md","title":"Ledger","observations":[{"text":"The ledger is append-only.","category":"decision","provenance":"stated","unsourced":"said at the review"}]}"#;

/// Runs `program` with `args` in `dir` under umask 022, and fails unless it succeeds.
fn run(dir: &Path, program: &str, args: &[&str]) -> String {
    let out = Command::new("/bin/sh")
        .args(["-c", "umask 022 && exec \"$@\"", "sh", program])
        .args(args)
        .current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{program} {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

fn git(dir: &Path, args: &[&str]) {
    let identity = ["-c", "user.name=T", "-c", "user.email=t@example.test"];
    run(dir, "git", &[&identity[..], args].concat());
}

/// A root in a new temporary directory: a config, and the mirror of a repository with
/// one commit. The root is 0755, as `mkdir` makes it under umask 022.
fn root(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("exograph-modes-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let dir = std::fs::canonicalize(&dir).unwrap();
    run(&dir, "mkdir", &["work", "r"]);
    let work = dir.join("work");
    git(&work, &["init", "-q", "-b", "main", "."]);
    std::fs::write(
        work.join("lib.rs"),
        "pub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n",
    )
    .unwrap();
    git(&work, &["add", "."]);
    git(&work, &["commit", "-q", "-m", "Start"]);
    git(
        &dir,
        &[
            "clone",
            "-q",
            "--bare",
            "work",
            &format!("r/mirrors/{REPO}.git"),
        ],
    );
    std::fs::write(dir.join("r/exograph.toml"), CONFIG).unwrap();
    dir
}

/// Another commit in the work tree, pushed to the mirror.
fn commit_more(dir: &Path) {
    let work = dir.join("work");
    std::fs::write(
        work.join("more.rs"),
        "pub fn twice(a: i32) -> i32 {\n    a + a\n}\n",
    )
    .unwrap();
    git(&work, &["add", "."]);
    git(&work, &["commit", "-q", "-m", "Add twice"]);
    git(
        &work,
        &["push", "-q", &format!("../r/mirrors/{REPO}.git"), "main"],
    );
}

fn exograph(dir: &Path, args: &[&str]) -> String {
    run(dir, EXOGRAPH, args)
}

/// Everything at and under `top` with its permission bits, links not followed.
fn modes_under(top: &Path) -> Vec<(PathBuf, bool, u32)> {
    let mut out = Vec::new();
    let mut todo = vec![top.to_path_buf()];
    while let Some(path) = todo.pop() {
        let meta = std::fs::symlink_metadata(&path).unwrap();
        if meta.is_dir() {
            for entry in std::fs::read_dir(&path).unwrap() {
                todo.push(entry.unwrap().path());
            }
        }
        out.push((path, meta.is_dir(), meta.permissions().mode() & 0o777));
    }
    out.sort();
    out
}

fn mode_of(path: &Path) -> u32 {
    std::fs::symlink_metadata(path)
        .unwrap()
        .permissions()
        .mode()
        & 0o777
}

/// Fails unless every directory under `top` is 0700 and every file 0600. The number of
/// files.
fn assert_private(top: &Path, what: &str) -> usize {
    let all = modes_under(top);
    for (path, is_dir, mode) in &all {
        assert_eq!(
            *mode,
            if *is_dir { 0o700 } else { 0o600 },
            "{what}: {} is {mode:o}",
            path.display()
        );
    }
    all.iter().filter(|entry| !entry.1).count()
}

#[test]
fn under_umask_022_the_index_is_its_owners_alone() {
    let dir = root("fresh");
    let r = dir.join("r");
    // (Not so where the temporary directory has a default ACL that takes more away.)
    assert_eq!(mode_of(&r), 0o755, "the umask of the shell is in force");

    assert!(exograph(&dir, &["sync", "--root", "r", "--no-fetch"]).contains("\"ok\": true"));
    // The lease, the vault's pair, and the repository's state, contents, facts, graph,
    // history and text runs.
    let first = assert_private(&r.join("index"), "the first sync");
    assert!(first >= 10, "{first} files");

    // A note, read back by a session, and a moved head: the vault's pair and a head's
    // files are written again.
    let who = ["--as", "agent:codex", "--for", "person:alex"];
    exograph(
        &dir,
        &[&["call", "--root", "r"], &who[..], &["note_append", LINE]].concat(),
    );
    let found = exograph(
        &dir,
        &[
            &["call", "--root", "r"],
            &who[..],
            &["search", r#"{"query":"append-only"}"#],
        ]
        .concat(),
    );
    assert!(found.contains("ledger.md"), "{found}");
    commit_more(&dir);
    assert!(exograph(&dir, &["sync", "--root", "r", "--no-fetch"]).contains("\"ok\": true"));
    assert!(assert_private(&r.join("index"), "the second sync") >= first);

    // What the owner made is as the umask left it.
    assert_eq!(mode_of(&r), 0o755);
    assert_eq!(mode_of(&r.join("mirrors")), 0o755);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn an_index_made_at_0755_keeps_its_modes_and_what_is_written_is_private() {
    let dir = root("earlier");
    let r = dir.join("r");
    // As a build that left the modes to the umask made it, with the owner's own vault.
    assert!(exograph(&dir, &["sync", "--root", "r", "--no-fetch"]).contains("\"ok\": true"));
    let index = r.join("index");
    for (path, is_dir, _) in modes_under(&index) {
        std::fs::set_permissions(
            &path,
            std::fs::Permissions::from_mode(if is_dir { 0o755 } else { 0o644 }),
        )
        .unwrap();
    }
    run(&r, "mkdir", &["-p", "vaults/person/alex/decisions"]);
    let note = r.join("vaults/person/alex/decisions/own.md");
    std::fs::write(
        &note,
        "---\ntitle: Own\ntype: decision\n---\n# Own\n\n- [decision] The owner wrote this. #own\n",
    )
    .unwrap();
    std::fs::set_permissions(&note, std::fs::Permissions::from_mode(0o644)).unwrap();
    let before = modes_under(&index);
    let owners = modes_under(&r.join("vaults"));

    commit_more(&dir);
    assert!(exograph(&dir, &["sync", "--root", "r", "--no-fetch"]).contains("\"ok\": true"));
    assert_eq!(mode_of(&index), 0o755);
    assert_eq!(mode_of(&index.join("rattle-v1")), 0o755);
    // The lock file is opened, not written again.
    assert_eq!(mode_of(&index.join("rattle-v1/sync.lock")), 0o644);
    // A directory that was there has the mode it had, a file that or 0600, and what is
    // new is private. The vault's pair and the repository's state were written again.
    let mut written = 0;
    for (path, is_dir, mode) in modes_under(&index) {
        match before.iter().find(|old| old.0 == path) {
            Some(old) => assert!(
                mode == old.2 || (!is_dir && mode == 0o600),
                "{} went from {:o} to {mode:o}",
                path.display(),
                old.2
            ),
            None => {
                assert_eq!(
                    mode,
                    if is_dir { 0o700 } else { 0o600 },
                    "{} is {mode:o}",
                    path.display()
                );
                written += 1;
            }
        }
    }
    assert!(written >= 3, "{written} new files and directories");
    for again in ["vault/index", "vault/stamp", &format!("repos/{REPO}/state")] {
        assert_eq!(
            mode_of(&index.join("rattle-v1").join(again)),
            0o600,
            "{again}"
        );
    }
    // The owner's vault is as it was.
    assert_eq!(modes_under(&r.join("vaults")), owners);
    assert_eq!(mode_of(&note), 0o644);
    assert_eq!(mode_of(&r.join("vaults/person/alex/decisions")), 0o755);
    let _ = std::fs::remove_dir_all(&dir);
}
