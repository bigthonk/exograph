//! Cargo only: `sync` with fetching clones and then fetches a mirror over HTTP from
//! `git http-backend` behind exo_smart's `gen/server.py`, and indexes it; system git
//! checks the mirror (`git fsck --strict`). Skipped when git or python3 is missing.
//! Rattle has no `Command`, so this cannot be a Rattle test.

use exo_config::Config;
use exo_tools::{SyncOptions, store, sync::sync};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

const REPO: &str = "example.test/acme/tiny";

fn has(program: &str) -> bool {
    Command::new(program).arg("--version").output().is_ok()
}

/// Runs git in `dir` with a fixed identity and dates, and no user or system config.
fn git(dir: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .args(args)
        .current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_AUTHOR_NAME", "T")
        .env("GIT_AUTHOR_EMAIL", "t@example.test")
        .env("GIT_COMMITTER_NAME", "T")
        .env("GIT_COMMITTER_EMAIL", "t@example.test")
        .env("GIT_AUTHOR_DATE", "2030-01-01T00:00:00Z")
        .env("GIT_COMMITTER_DATE", "2030-01-01T00:00:00Z")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}

/// The server, stopped when dropped.
struct Server(Child);

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn serve(root: &Path) -> (Server, u16) {
    let port = TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../exo_smart/gen/server.py");
    let child = Command::new("python3")
        .arg(script)
        .arg(port.to_string())
        .arg(root)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let server = Server(child);
    for _ in 0..100 {
        if TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return (server, port);
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    panic!("the server did not start");
}

#[test]
fn sync_clones_then_fetches_a_mirror_over_http_and_indexes_it() {
    if !has("git") || !has("python3") {
        eprintln!("skipped: git or python3 is missing");
        return;
    }
    let dir = std::env::temp_dir().join(format!("exo_tools-fetch-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let work = dir.join("work");
    let served = dir.join("served");
    let root = dir.join("root");
    for d in [&work, &served, &root] {
        std::fs::create_dir_all(d).unwrap();
    }
    git(&work, &["init", "-q", "-b", "main"]);
    std::fs::write(work.join("lib.rs"), "pub fn one() -> i32 {\n    1\n}\n").unwrap();
    git(&work, &["add", "lib.rs"]);
    git(&work, &["commit", "-q", "-m", "one"]);
    git(&work, &["branch", "feature"]);
    git(&dir, &["clone", "-q", "--bare", "work", "served/tiny.git"]);
    git(
        &served.join("tiny.git"),
        &["update-ref", "refs/pull/1/head", "main"],
    );
    let (_server, port) = serve(&served);
    std::fs::write(
        root.join("exograph.toml"),
        format!(
            "schema       = 2\norganisation = \"alex\"\n\n[[repo]]\nurl  = \"http://127.0.0.1:{port}/tiny.git\"\nid   = \"{REPO}\"\nrefs = [\"HEAD\", \"feature\"]\n\n[people.alex]\n"
        ),
    )
    .unwrap();
    let config = Config::load(&root).unwrap();
    let options = SyncOptions {
        repo: None,
        fetch: true,
    };

    let report = sync(&root, &config, &options).unwrap();
    let repo = &report.repos[0];
    assert_eq!(repo.error, None);
    assert_eq!((repo.cloned, repo.fetched), (true, true));
    assert_eq!(repo.unfetched, None);
    assert_eq!(repo.refs.len(), 2);
    assert_eq!(repo.refs[0].ref_name, "refs/heads/main");
    assert_eq!(repo.refs[0].files, 1);
    let mirror = store::mirror_path(&root, REPO);
    git(&mirror, &["fsck", "--strict", "--no-dangling"]);
    let refs = git(&mirror, &["for-each-ref", "--format=%(refname)"]);
    assert_eq!(
        refs, "refs/heads/feature\nrefs/heads/main\n",
        "no refs/pull"
    );

    // Upstream moves on: the next sync fetches, and the index follows.
    std::fs::write(work.join("lib.rs"), "pub fn two() -> i32 {\n    2\n}\n").unwrap();
    git(&work, &["commit", "-q", "-am", "two"]);
    git(&work, &["push", "-q", "../served/tiny.git", "main"]);
    let report = sync(&root, &config, &options).unwrap();
    let repo = &report.repos[0];
    assert_eq!(repo.error, None);
    assert_eq!((repo.cloned, repo.fetched), (false, true));
    assert!(repo.refs[0].moved());
    assert!(!repo.refs[1].moved());
    git(&mirror, &["fsck", "--strict", "--no-dangling"]);
    assert_eq!(
        git(&mirror, &["rev-parse", "main"]),
        git(&work, &["rev-parse", "main"])
    );
    let json = exo_json::to_string(&report.to_json());
    assert!(json.contains("\"cloned\":false"), "{json}");
    assert!(json.contains("\"fetched\":true"), "{json}");
    let _ = std::fs::remove_dir_all(&dir);
}
