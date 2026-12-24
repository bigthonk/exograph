//! Cargo only: a server's indexer over HTTP from `git http-backend` behind exo_smart's
//! `gen/server.py`. It takes the lease, clones the mirror, and after a push upstream its
//! poll (`ls-refs` through the real `Fetcher`) sees the remote ahead, fetches and
//! indexes the new head; the remote file then says the remote is at the indexed
//! commit. Skipped when git or python3 is missing. Rattle has no `Command`, so this
//! cannot be a Rattle test.

use exo_cli::ToolSource;
use exo_config::Config;
use exo_tools::{remote, store};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const REPO: &str = "example.test/acme/tiny";

fn has(program: &str) -> bool {
    Command::new(program).arg("--version").output().is_ok()
}

/// Runs git in `dir` with a fixed identity, and no user or system config.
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
        std::thread::sleep(Duration::from_millis(50));
    }
    panic!("the server did not start");
}

/// Waits up to a minute for `done`.
fn wait_for<F: Fn() -> bool>(what: &str, done: F) {
    let started = Instant::now();
    while !done() {
        assert!(started.elapsed() < Duration::from_secs(60), "{what}");
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn indexed_head(root: &Path) -> Option<String> {
    match store::read_state(root, REPO) {
        Some(state) => state.heads.first().map(|h| h.commit.to_hex()),
        None => None,
    }
}

#[test]
fn a_server_clones_then_follows_its_remote_over_http() {
    if !has("git") || !has("python3") {
        eprintln!("skipped: git or python3 is missing");
        return;
    }
    let dir = std::env::temp_dir().join(format!("exo_tools-indexer-{}", std::process::id()));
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
    git(&dir, &["clone", "-q", "--bare", "work", "served/tiny.git"]);
    let (_server, port) = serve(&served);
    std::fs::write(
        root.join("exograph.toml"),
        format!(
            "schema       = 2\norganisation = \"alex\"\n\n[fetch]\npoll_seconds = 1\n\n[[repo]]\nurl  = \"http://127.0.0.1:{port}/tiny.git\"\nid   = \"{REPO}\"\n\n[people.alex]\n"
        ),
    )
    .unwrap();
    let config = Config::load(&root).unwrap();

    let source = exo_tools::Source::new();
    source.start_serving(
        &root,
        &config,
        &std::sync::Arc::new(exo_cli::Follow::new(&root, &config)),
    );
    assert_eq!(source.open(&root, &config).role(), "indexer");
    let first = git(&work, &["rev-parse", "main"]).trim().to_string();
    wait_for("the first pass clones and indexes", || {
        indexed_head(&root).as_deref() == Some(first.as_str())
    });
    // The clone was a fetch: the remote is where the index is (recorded just after the
    // state file is written).
    wait_for("the clone is recorded as a check of the remote", || {
        let seen = remote::read(&root, REPO);
        seen.error.is_none()
            && seen.find("refs/heads/main").map(|r| r.remote.to_hex()) == Some(first.clone())
    });

    // Upstream moves on: a poll sees it, and the sync that follows fetches it.
    std::fs::write(work.join("lib.rs"), "pub fn two() -> i32 {\n    2\n}\n").unwrap();
    git(&work, &["commit", "-q", "-am", "two"]);
    git(&work, &["push", "-q", "../served/tiny.git", "main"]);
    let second = git(&work, &["rev-parse", "main"]).trim().to_string();
    wait_for("a poll and a sync follow the push", || {
        indexed_head(&root).as_deref() == Some(second.as_str())
    });
    let mirror = store::mirror_path(&root, REPO);
    assert_eq!(git(&mirror, &["rev-parse", "main"]).trim(), second);
    wait_for("the remote is where the index is", || {
        let seen = remote::read(&root, REPO);
        match seen.find("refs/heads/main") {
            Some(r) => {
                r.remote.to_hex() == second && r.behind_since.is_none() && seen.error.is_none()
            }
            None => false,
        }
    });

    source.stop_serving();
    assert!(
        store::Lease::try_acquire(&root).unwrap().is_some(),
        "the lease is given back"
    );
    let _ = std::fs::remove_dir_all(&dir);
}
