//! Audit P1, check 1.6 (tag 06): how a running server follows changes to the vaults,
//! the mirrors and the index, on commit b0ae803.
//!
//! There is no file-system watcher (no `notify` crate, no inotify, FSEvents or kqueue).
//! The indexer thread of `exograph serve` wakes every tick (`[fetch] poll_seconds`,
//! clamped to 1..=`VAULT_CHECK_SECONDS` = 5 s) and after a successful `note_append`,
//! takes a summary of every vault (path, size and modification time of each note and of
//! everything under `.exograph/`), and rebuilds all vault tables when the summary
//! differs from the one it last indexed. Mirrors follow `git ls-remote` every
//! `poll_seconds`, compared with the heads the catalog says are indexed. Nothing else
//! rescans: there is no periodic full rescan and no check that the index files still
//! hold what the indexer remembers writing.
//!
//! Every test here starts the built binary as an MCP client does (`exograph serve`
//! over stdio), changes files under its root while it runs, waits, and compares the
//! server's answers (`status` counts, `search` hits) with a brute-force scan of the
//! files. The roots use `poll_seconds = 1`, so a tick is one second.
//!
//! Ordinary tests are hostile cases the server handles correctly. A test marked
//! `#[ignore = "audit P1 finding P1-06-n: ..."]` asserts the correct behaviour and
//! FAILS on b0ae803: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P1 evidence, slow: ..."]` passes but takes longer than about two
//! seconds.
//!
//! Run:
//!   cargo test --locked --test audit_p1_06                 (the passing cases)
//!   cargo test --locked --test audit_p1_06 -- --ignored    (findings fail; slow evidence passes)

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\nteams = [\"core\"]\n\n[agents.test-agent]\nowner = \"person:alex\"\n\n[fetch]\npoll_seconds = 1\n";

const REPO_ID: &str = "example.test/acme/big";

/// How long one answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);
/// How long a passing case may take to converge on a loaded machine.
const CONVERGE: Duration = Duration::from_secs(120);
/// The longest a finding's reproducer waits before it asserts: sixty ticks of one
/// second, twelve times the longest tick the server ever uses (`VAULT_CHECK_SECONDS` =
/// 5). It stops waiting as soon as the server's answer is right ([`settle`]), so a
/// fixed finding costs a tick or two, and a loaded machine cannot make it flake.
const SETTLE: Duration = Duration::from_secs(60);

/// Asks `done` every 100 ms until it holds or [`SETTLE`] has passed.
fn settle(mut done: impl FnMut() -> bool) {
    let started = Instant::now();
    while !done() && started.elapsed() < SETTLE {
        std::thread::sleep(Duration::from_millis(100));
    }
}

// ---------------------------------------------------------------------------
// The server, over stdio
// ---------------------------------------------------------------------------

struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    stderr: Receiver<String>,
    next_id: u64,
}

impl Server {
    /// `exograph serve --root <root> --as person:alex`, after the MCP handshake.
    fn start(root: &Path) -> Server {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .arg("serve")
            .arg("--root")
            .arg(root)
            .arg("--as")
            .arg("person:alex")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let (out_tx, stdout) = channel();
        let out = child.stdout.take().expect("stdout");
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if out_tx.send(line).is_err() {
                    break;
                }
            }
        });
        let (err_tx, stderr) = channel();
        let mut err = child.stderr.take().expect("stderr");
        std::thread::spawn(move || {
            let mut text = String::new();
            let _ = err.read_to_string(&mut text);
            let _ = err_tx.send(text);
        });
        let mut server = Server {
            child,
            stdin,
            stdout,
            stderr,
            next_id: 1,
        };
        server.request(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "audit-p1-06", "version": "0"}
            }),
        );
        server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        server
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().expect("stdin open");
        writeln!(stdin, "{message}").expect("write to the server");
        stdin.flush().expect("flush");
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = match self.stdout.recv_timeout(ANSWER) {
                Ok(line) => line,
                Err(RecvTimeoutError::Timeout) => panic!("no answer in time"),
                Err(RecvTimeoutError::Disconnected) => panic!("the server closed its output"),
            };
            let frame: Value = serde_json::from_str(&line).expect("a JSON-RPC frame");
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    /// The structured result of a tool call: `Err` with the error body of a failed call.
    fn try_call(&mut self, tool: &str, arguments: Value) -> Result<Value, Value> {
        let answer = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        let result = &answer["result"];
        assert!(
            result["isError"].is_boolean(),
            "{tool} {arguments}: {answer}"
        );
        if result["isError"] == true {
            Err(result["structuredContent"].clone())
        } else {
            Ok(result["structuredContent"].clone())
        }
    }

    /// [`Server::try_call`]; panics on a failed call.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        self.try_call(tool, arguments.clone())
            .unwrap_or_else(|e| panic!("{tool} {arguments}: {e}"))
    }

    /// Closes standard input, waits for the exit and returns standard error.
    fn close(mut self) -> String {
        drop(self.stdin.take());
        let started = Instant::now();
        while self.child.try_wait().expect("wait").is_none() {
            if started.elapsed() > ANSWER {
                let _ = self.child.kill();
                break;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        self.stderr
            .recv_timeout(Duration::from_secs(5))
            .unwrap_or_default()
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

// ---------------------------------------------------------------------------
// Roots, notes and the brute-force scan
// ---------------------------------------------------------------------------

/// A root with `vaults/org` and `vaults/person/alex`, and `extra` appended to the config.
fn make_root(dir: &Path, extra: &str) -> PathBuf {
    let root = dir.join("root");
    std::fs::create_dir_all(root.join("vaults/org")).unwrap();
    std::fs::create_dir_all(root.join("vaults/person/alex")).unwrap();
    std::fs::write(root.join("exograph.toml"), format!("{CONFIG}{extra}")).unwrap();
    root
}

/// A note with one observation line holding `commonword` and `token`.
fn note(title: &str, token: &str) -> String {
    format!(
        "---\ntitle: {title}\n---\n# {title}\n\n- [fact] commonword {token} #stated (by:alex 2026-10-05) (unsourced - owner fiat) (2026-10-05)\n"
    )
}

fn write(path: &Path, content: &str) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, content).unwrap();
}

/// Every note of the root as the files say: `(vault, path) -> text`. A vault is
/// `vaults/org` or `vaults/<kind>/<name>`, a plain directory; a note is a `.md` regular
/// file outside directories whose name starts with a dot.
fn scan(root: &Path) -> BTreeMap<(String, String), String> {
    let mut out = BTreeMap::new();
    let base = root.join("vaults");
    let mut vaults: Vec<(String, PathBuf)> = Vec::new();
    if is_dir(&base.join("org")) {
        vaults.push(("org".into(), base.join("org")));
    }
    for kind in ["team", "person", "agent"] {
        let Ok(entries) = std::fs::read_dir(base.join(kind)) else {
            continue;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if !name.starts_with('.') && is_dir(&entry.path()) {
                vaults.push((format!("{kind}/{name}"), entry.path()));
            }
        }
    }
    for (vault, dir) in vaults {
        let mut pending = vec![(dir, String::new())];
        while let Some((dir, prefix)) = pending.pop() {
            let Ok(entries) = std::fs::read_dir(&dir) else {
                continue;
            };
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                let kind = entry.file_type().unwrap();
                if kind.is_dir() && !name.starts_with('.') {
                    pending.push((entry.path(), format!("{prefix}{name}/")));
                } else if kind.is_file() && name.ends_with(".md") {
                    let text = std::fs::read_to_string(entry.path()).unwrap_or_default();
                    out.insert((vault.clone(), format!("{prefix}{name}")), text);
                }
            }
        }
    }
    out
}

fn is_dir(path: &Path) -> bool {
    std::fs::symlink_metadata(path).is_ok_and(|m| m.is_dir())
}

/// What the brute-force scan says the index must answer.
#[derive(Debug, PartialEq, Eq)]
struct Truth {
    notes: u64,
    lines: u64,
    /// Notes with an observation line holding `commonword`.
    common: BTreeSet<(String, String)>,
}

fn truth(root: &Path) -> Truth {
    let files = scan(root);
    let mut lines = 0;
    let mut common = BTreeSet::new();
    for (key, text) in &files {
        for line in text.lines() {
            if line.starts_with("- [fact] ") {
                lines += 1;
                if line.contains(" commonword ") {
                    common.insert(key.clone());
                }
            }
        }
    }
    Truth {
        notes: files.len() as u64,
        lines,
        common,
    }
}

/// The same three things, as the running server answers them. `None` while a call
/// fails.
fn answers(server: &mut Server) -> Option<Truth> {
    let status = server.try_call("status", json!({})).ok()?;
    let mut common = BTreeSet::new();
    let mut cursor: Option<String> = None;
    loop {
        let mut args = json!({"query": "commonword", "scope": ["notes"], "limit": 200});
        if let Some(c) = &cursor {
            args["cursor"] = json!(c);
        }
        let page = server.try_call("search", args).ok()?;
        for hit in page["hits"].as_array().unwrap() {
            common.insert((
                hit["loc"]["vault"].as_str().unwrap().to_string(),
                hit["loc"]["note"].as_str().unwrap().to_string(),
            ));
        }
        match page["cursor"].as_str() {
            Some(c) if page["more"] == true => cursor = Some(c.to_string()),
            _ => break,
        }
    }
    Some(Truth {
        notes: status["vault"]["notes"].as_u64().unwrap(),
        lines: status["vault"]["lines"].as_u64().unwrap(),
        common,
    })
}

/// The notes a `words` search for `token` finds, every page: `vault/path` each.
fn found(server: &mut Server, token: &str) -> BTreeSet<String> {
    let mut notes = BTreeSet::new();
    let mut cursor: Option<String> = None;
    loop {
        let mut args = json!({"query": token, "scope": ["notes"], "limit": 200});
        if let Some(c) = &cursor {
            args["cursor"] = json!(c);
        }
        let page = server.call("search", args);
        for hit in page["hits"].as_array().unwrap() {
            notes.insert(format!(
                "{}/{}",
                hit["loc"]["vault"].as_str().unwrap(),
                hit["loc"]["note"].as_str().unwrap()
            ));
        }
        match page["cursor"].as_str() {
            Some(c) if page["more"] == true => cursor = Some(c.to_string()),
            _ => break,
        }
    }
    notes
}

/// Waits until the server's answers equal the scan, and returns how long it took.
/// Panics with both when they still differ at the deadline.
fn converge(server: &mut Server, root: &Path, what: &str) -> Duration {
    let started = Instant::now();
    loop {
        let want = truth(root);
        let got = answers(server);
        if got.as_ref() == Some(&want) {
            let took = started.elapsed();
            eprintln!(
                "{what}: index equals the scan after {took:?} ({} notes, {} lines)",
                want.notes, want.lines
            );
            return took;
        }
        if started.elapsed() > CONVERGE {
            let got = got.expect("the index answers");
            let missing: Vec<_> = want.common.difference(&got.common).take(5).collect();
            let extra: Vec<_> = got.common.difference(&want.common).take(5).collect();
            panic!(
                "{what}: the index never matched the files. files: {} notes, {} lines; \
                 index: {} notes, {} lines; missing from search {missing:?}; extra {extra:?}",
                want.notes, want.lines, got.notes, got.lines
            );
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}

/// Size and modification time of the catalog and of its write-ahead log, if any. The
/// indexer opens a write connection for each pass and closes it after, which
/// checkpoints the log into the catalog: any pass that commits changes these. Readers
/// do not (the shared-memory file is left out).
fn catalog_stamp(root: &Path) -> Vec<(String, u64, std::time::SystemTime)> {
    let mut out = Vec::new();
    for name in ["catalog-v1.sqlite", "catalog-v1.sqlite-wal"] {
        if let Ok(meta) = std::fs::metadata(root.join("index").join(name)) {
            out.push((name.to_string(), meta.len(), meta.modified().unwrap()));
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Vault: git checkout across a large diff
// ---------------------------------------------------------------------------

/// The vault `person/alex` is a git working tree with two branches 600 notes apart:
/// 400 notes on `a`; on `b` 150 of them deleted, 150 rewritten with new words, 200
/// added. Checking out `b` and back while the server runs leaves an index equal to the
/// files, and the rewritten words are found.
#[test]
#[ignore = "audit P1 evidence, slow: git checkout of 500 changed notes inside a vault, twice"]
fn a_git_checkout_across_a_large_diff_inside_a_vault_converges() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let mut vault = TestRepo::init(root.join("vaults/person/alex"));
    for i in 0..400 {
        vault.write(
            &format!("d{}/n{i}.md", i % 7),
            note(&format!("N{i}"), &format!("aa{i}x")),
        );
    }
    vault.commit("branch a");
    vault.git(&["branch", "a"]);
    vault.git(&["checkout", "--quiet", "-b", "b"]);
    for i in 0..150 {
        vault.remove(&format!("d{}/n{i}.md", i % 7));
    }
    for i in 150..300 {
        vault.write(
            &format!("d{}/n{i}.md", i % 7),
            note(&format!("N{i}"), &format!("bb{i}x")),
        );
    }
    for i in 400..600 {
        vault.write(
            &format!("e{}/n{i}.md", i % 5),
            note(&format!("N{i}"), &format!("bb{i}x")),
        );
    }
    vault.commit("branch b");
    vault.checkout("a");

    let mut server = Server::start(&root);
    converge(&mut server, &root, "branch a at start");
    assert_eq!(truth(&root).notes, 400, "the .git directory holds no note");

    vault.checkout("b");
    converge(&mut server, &root, "after checkout a -> b");
    assert_eq!(truth(&root).notes, 450);
    for i in [150, 222, 299] {
        assert_eq!(
            found(&mut server, &format!("bb{i}x")).len(),
            1,
            "rewritten words of n{i}"
        );
        assert!(
            found(&mut server, &format!("aa{i}x")).is_empty(),
            "old words of n{i}"
        );
    }
    assert!(found(&mut server, "aa10x").is_empty(), "a deleted note");
    assert_eq!(found(&mut server, "bb555x").len(), 1, "an added note");

    vault.checkout("a");
    converge(&mut server, &root, "after checkout b -> a");
    assert_eq!(found(&mut server, "aa10x").len(), 1);
    assert!(found(&mut server, "bb555x").is_empty());
    server.close();
}

// ---------------------------------------------------------------------------
// Vault root and vaults deleted and recreated
// ---------------------------------------------------------------------------

/// `vaults/` deleted while the server runs: the index empties. Recreated with other
/// notes: the index holds them and nothing of the old ones.
#[test]
#[ignore = "audit P1 evidence, slow: vaults/ deleted and recreated under a running server"]
fn deleting_and_recreating_the_vaults_directory_converges() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    for i in 0..60 {
        write(
            &root.join(format!("vaults/person/alex/n{i}.md")),
            &note(&format!("N{i}"), &format!("old{i}x")),
        );
        write(
            &root.join(format!("vaults/org/o{i}.md")),
            &note(&format!("O{i}"), &format!("old{i}y")),
        );
    }
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    std::fs::remove_dir_all(root.join("vaults")).unwrap();
    converge(&mut server, &root, "vaults/ deleted");
    assert_eq!(truth(&root).notes, 0);

    for i in 0..40 {
        write(
            &root.join(format!("vaults/person/alex/m{i}.md")),
            &note(&format!("M{i}"), &format!("new{i}x")),
        );
    }
    write(&root.join("vaults/team/core/t.md"), &note("T", "teamonly"));
    converge(&mut server, &root, "vaults/ recreated");
    assert!(found(&mut server, "old3x").is_empty());
    assert_eq!(found(&mut server, "new3x").len(), 1);
    server.close();
}

/// One vault deleted and recreated, fast enough that the server may never see it
/// absent, with other notes of different sizes.
#[test]
#[ignore = "audit P1 evidence, slow: one vault deleted and recreated under a running server"]
fn deleting_and_recreating_one_vault_converges() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let alex = root.join("vaults/person/alex");
    for i in 0..50 {
        write(
            &alex.join(format!("n{i}.md")),
            &note(&format!("N{i}"), &format!("old{i}x")),
        );
    }
    write(&root.join("vaults/org/keep.md"), &note("Keep", "keepme"));
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    std::fs::remove_dir_all(&alex).unwrap();
    std::fs::create_dir_all(&alex).unwrap();
    for i in 0..30 {
        write(
            &alex.join(format!("n{i}.md")),
            &note(&format!("N{i}"), &format!("renewed{i}xx")),
        );
    }
    converge(&mut server, &root, "vault person/alex recreated");
    assert!(found(&mut server, "old3x").is_empty());
    assert_eq!(found(&mut server, "renewed3xx").len(), 1);
    assert_eq!(found(&mut server, "keepme").len(), 1);
    server.close();
}

/// The whole root deleted (config, index and lease file included) and written again
/// with the same config and other notes: the server takes the lease again and
/// rebuilds the index.
#[test]
#[ignore = "audit P1 evidence, slow: the whole root deleted and recreated under a running server"]
fn deleting_and_recreating_the_whole_root_converges() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    for i in 0..20 {
        write(
            &root.join(format!("vaults/person/alex/n{i}.md")),
            &note(&format!("N{i}"), &format!("old{i}x")),
        );
    }
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    std::fs::remove_dir_all(&root).unwrap();
    let again = make_root(tmp.path(), "");
    assert_eq!(again, root);
    for i in 0..25 {
        write(
            &root.join(format!("vaults/person/alex/m{i}.md")),
            &note(&format!("M{i}"), &format!("new{i}x")),
        );
    }
    converge(&mut server, &root, "root recreated");
    assert!(found(&mut server, "old3x").is_empty());
    assert!(root.join("index/catalog-v1.sqlite").is_file());
    let stderr = server.close();
    assert!(stderr.contains("giving the lease up"), "{stderr}");
}

// ---------------------------------------------------------------------------
// Mass edits
// ---------------------------------------------------------------------------

/// 500 notes rewritten in five rounds as fast as the disk allows, each round with other
/// words and another length, while the server indexes: afterwards the index equals the
/// files.
#[test]
#[ignore = "audit P1 evidence, slow: 2,500 writes to 500 notes under a running server"]
fn mass_edits_while_the_server_indexes_converge() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let alex = root.join("vaults/person/alex");
    for i in 0..500 {
        write(
            &alex.join(format!("p{}/n{i}.md", i % 10)),
            &note(&format!("N{i}"), "round0"),
        );
    }
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");
    for round in 1..=5 {
        let pad = "z".repeat(round);
        for i in 0..500 {
            // Every fifth note is dropped in odd rounds and comes back in even ones.
            let path = alex.join(format!("p{}/n{i}.md", i % 10));
            if i % 5 == 0 && round % 2 == 1 {
                let _ = std::fs::remove_file(&path);
            } else {
                write(
                    &path,
                    &note(&format!("N{i}"), &format!("round{round}{pad}")),
                );
            }
        }
        std::thread::sleep(Duration::from_millis(300));
    }
    converge(&mut server, &root, "after five rounds of mass edits");
    assert_eq!(found(&mut server, "round5zzzzz").len(), 400);
    assert!(found(&mut server, "round4zzzz").is_empty());
    server.close();
}

// ---------------------------------------------------------------------------
// The server's own writes
// ---------------------------------------------------------------------------

/// A `note_append` through the running server is indexed by one vault pass, and the
/// server then writes neither the catalog nor the note again: no re-index loop, no
/// rewrite of its own file.
#[test]
#[ignore = "audit P1 evidence, slow: watches the catalog for eight ticks after a write"]
fn own_writes_are_indexed_once_and_not_rewritten() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(
        &root.join("vaults/person/alex/seed.md"),
        &note("Seed", "seedword"),
    );
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");
    // Idle: the catalog is not written at all.
    let idle = catalog_stamp(&root);
    std::thread::sleep(Duration::from_secs(3));
    assert_eq!(
        catalog_stamp(&root),
        idle,
        "an idle server writes the catalog"
    );

    let before = catalog_stamp(&root);
    let written = server.call(
        "note_append",
        json!({
            "vault": "person/alex",
            "note": "own/written.md",
            "title": "Written",
            "observations": [{"category": "fact", "text": "commonword ownwrite",
                              "provenance": "stated", "unsourced": "agent"}]
        }),
    );
    let note_path = root.join("vaults/person/alex/own/written.md");
    let bytes = std::fs::read(&note_path).unwrap();
    let mtime = std::fs::metadata(&note_path).unwrap().modified().unwrap();
    let started = Instant::now();
    while found(&mut server, "ownwrite").is_empty() {
        assert!(
            started.elapsed() < CONVERGE,
            "the write was never indexed: {written}"
        );
        std::thread::sleep(Duration::from_millis(100));
    }
    converge(&mut server, &root, "after note_append");
    let after_write = catalog_stamp(&root);
    let vault_files_after = file_stamps(&root.join("vaults"));
    // Eight ticks, each a chance for a loop to show; a tool call nudges the indexer too.
    for _ in 0..8 {
        std::thread::sleep(Duration::from_secs(1));
        server.call("status", json!({}));
    }
    let later = catalog_stamp(&root);
    eprintln!("catalog: before {before:?}\n indexed {after_write:?}\n 8 s later {later:?}");
    assert_ne!(
        after_write, before,
        "the write was indexed by a catalog write"
    );
    assert_eq!(
        later, after_write,
        "the catalog was written again with nothing changed"
    );
    assert_eq!(std::fs::read(&note_path).unwrap(), bytes);
    assert_eq!(
        std::fs::metadata(&note_path).unwrap().modified().unwrap(),
        mtime
    );
    assert_eq!(
        file_stamps(&root.join("vaults")),
        vault_files_after,
        "the server rewrote a file of the vault after its write"
    );
    server.close();
}

/// Path, size and modification time of every file under `dir`, `.git` included.
fn file_stamps(dir: &Path) -> BTreeMap<PathBuf, (u64, std::time::SystemTime)> {
    let mut out = BTreeMap::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(d) = pending.pop() {
        let Ok(entries) = std::fs::read_dir(&d) else {
            continue;
        };
        for entry in entries.flatten() {
            let meta = entry.metadata().unwrap();
            if meta.is_dir() {
                pending.push(entry.path());
            } else {
                out.insert(entry.path(), (meta.len(), meta.modified().unwrap()));
            }
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Mirrors: an upstream checkout across a large diff, a deleted mirror, a moved ref
// ---------------------------------------------------------------------------

/// Every path whose file content holds `token`, as git sees the commit `rev` of `repo`.
fn grep_paths(repo: &TestRepo, rev: &str, token: &str) -> BTreeSet<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(repo.path())
        .args(["grep", "-l", "-F", "-e", token, rev, "--"])
        .output()
        .unwrap();
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .map(|l| l.split_once(':').map_or(l, |(_, p)| p).to_string())
        .collect()
}

/// The paths a literal code search for `token` finds, every page.
fn code_paths(server: &mut Server, token: &str) -> BTreeSet<String> {
    let mut paths = BTreeSet::new();
    let mut cursor: Option<String> = None;
    loop {
        let mut args = json!({"query": token, "mode": "literal", "scope": ["code"],
                              "repo": [REPO_ID], "limit": 200});
        if let Some(c) = &cursor {
            args["cursor"] = json!(c);
        }
        let page = server.call("search", args);
        for hit in page["hits"].as_array().unwrap() {
            paths.insert(hit["loc"]["path"].as_str().unwrap().to_string());
        }
        match page["cursor"].as_str() {
            Some(c) if page["more"] == true => cursor = Some(c.to_string()),
            _ => break,
        }
    }
    paths
}

/// The commit `status` says is indexed for the repository, if any.
fn indexed(server: &mut Server) -> Option<String> {
    let status = server.try_call("status", json!({"repo": [REPO_ID]})).ok()?;
    status["repos"]
        .as_array()?
        .iter()
        .find(|r| r["repo"] == REPO_ID && r["ref"] == "refs/heads/main")
        .and_then(|r| r["indexed"].as_str().map(str::to_string))
}

fn wait_indexed(server: &mut Server, commit: &str, what: &str) -> Duration {
    let started = Instant::now();
    loop {
        if indexed(server).as_deref() == Some(commit) {
            let took = started.elapsed();
            eprintln!("{what}: indexed {commit} after {took:?}");
            return took;
        }
        assert!(
            started.elapsed() < CONVERGE,
            "{what}: {commit} never indexed; status: {:?}",
            server.try_call("status", json!({"repo": [REPO_ID]}))
        );
        std::thread::sleep(Duration::from_millis(250));
    }
}

fn source(i: usize, word: &str) -> String {
    format!("// common_marker\npub fn f{i}() -> &'static str {{ \"{word}\" }}\n")
}

/// The upstream repository's `main` moves across 400 changed files (as a checkout and
/// reset in a working copy does) while the server runs: the poll sees it, and code
/// search answers exactly what `git grep` finds at the new head. Then the mirror is
/// deleted under the server, and then its `main` is moved back by hand: the answers do
/// not change.
#[test]
#[ignore = "audit P1 evidence, slow: an upstream branch moved across 400 files, a mirror deleted and tampered with"]
fn a_mirror_follows_a_large_upstream_move_and_survives_deletion() {
    let tmp = tempfile::tempdir().unwrap();
    let mut up = TestRepo::init(tmp.path().join("up"));
    for i in 0..300 {
        up.write(
            &format!("src/m{}/f{i}.rs", i % 9),
            source(i, &format!("first{i}w")),
        );
    }
    let first = up.commit("first").to_hex();
    up.git(&["checkout", "--quiet", "-b", "big"]);
    for i in 0..150 {
        up.remove(&format!("src/m{}/f{i}.rs", i % 9));
    }
    for i in 150..250 {
        up.write(
            &format!("src/m{}/f{i}.rs", i % 9),
            source(i, &format!("second{i}w")),
        );
    }
    for i in 300..450 {
        up.write(
            &format!("lib/n{}/g{i}.rs", i % 4),
            source(i, &format!("second{i}w")),
        );
    }
    let second = up.commit("second").to_hex();
    up.git(&["checkout", "--quiet", "main"]);

    let root = make_root(
        tmp.path(),
        &format!(
            "\n[[repo]]\nurl = {:?}\nid = {REPO_ID:?}\nrefs = [\"main\"]\n",
            up.url()
        ),
    );
    let mut server = Server::start(&root);
    wait_indexed(&mut server, &first, "start");
    assert_eq!(
        code_paths(&mut server, "common_marker"),
        grep_paths(&up, "main", "common_marker")
    );

    up.git(&["reset", "--quiet", "--hard", "big"]);
    wait_indexed(&mut server, &second, "upstream main moved");
    let want = grep_paths(&up, "main", "common_marker");
    assert_eq!(want.len(), 300);
    assert_eq!(code_paths(&mut server, "common_marker"), want);
    assert_eq!(code_paths(&mut server, "second200w").len(), 1);
    assert!(code_paths(&mut server, "first200w").is_empty());
    assert!(code_paths(&mut server, "first10w").is_empty());

    // The mirror deleted: it is cloned again at the next poll.
    let mirror_dir = exograph::store::Root::open(&root)
        .unwrap()
        .mirror_path(REPO_ID);
    std::fs::remove_dir_all(&mirror_dir).unwrap();
    let started = Instant::now();
    loop {
        let ok =
            mirror_dir.join("HEAD").is_file() && code_paths(&mut server, "common_marker") == want;
        if ok {
            eprintln!("mirror deleted: answers back after {:?}", started.elapsed());
            break;
        }
        assert!(
            started.elapsed() < CONVERGE,
            "the deleted mirror never came back"
        );
        std::thread::sleep(Duration::from_millis(250));
    }

    // `main` of the mirror moved back by hand: the index keeps the remote's head, which
    // it reads its heads from, so the answers do not change.
    let moved = Command::new("git")
        .arg("--git-dir")
        .arg(&mirror_dir)
        .args(["update-ref", "refs/heads/main", &first])
        .status()
        .unwrap();
    assert!(moved.success());
    std::thread::sleep(Duration::from_secs(4));
    assert_eq!(indexed(&mut server).as_deref(), Some(second.as_str()));
    assert_eq!(code_paths(&mut server, "common_marker"), want);
    server.close();
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

/// P1-06-1. A note rewritten with the same number of bytes and its modification time
/// put back (what `rsync -a`, `cp -p`, `tar -x` or a restore from backup do when the
/// size matches) is never indexed again: the vault summary is path, size and
/// modification time only, and nothing rescans contents. Until another file of a vault
/// changes, word search misses the new words and the old ones, and `status` is right
/// only by accident.
#[test]
fn a_same_size_edit_that_keeps_the_mtime_is_reindexed() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let path = root.join("vaults/person/alex/one.md");
    write(&path, &note("One", "zebrafish"));
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");
    assert_eq!(found(&mut server, "zebrafish").len(), 1);

    let mtime = std::fs::metadata(&path).unwrap().modified().unwrap();
    let new = note("One", "quokkafin");
    assert_eq!(new.len(), note("One", "zebrafish").len());
    std::fs::write(&path, &new).unwrap();
    std::fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_modified(mtime)
        .unwrap();
    settle(|| found(&mut server, "quokkafin").len() == 1);
    let now = found(&mut server, "quokkafin");
    let old = found(&mut server, "zebrafish");
    eprintln!("within {SETTLE:?}: 'quokkafin' finds {now:?}, 'zebrafish' finds {old:?}");
    assert_eq!(
        now.len(),
        1,
        "the file says 'quokkafin', the index never learnt it (old word finds {old:?})"
    );
    server.close();
}

/// P1-06-2. One note the server cannot read (mode 000) makes every vault pass fail: no
/// other change to any vault is indexed until it is readable, and the server retries
/// the whole rebuild at every tick, logging the same line each time.
#[test]
fn one_unreadable_note_does_not_freeze_the_vault_index() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(&root.join("vaults/org/seed.md"), &note("Seed", "seedword"));
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    let locked = root.join("vaults/person/alex/locked.md");
    write(&locked, &note("Locked", "lockedword"));
    std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o000)).unwrap();
    if std::fs::read(&locked).is_ok() {
        // Running as root: mode 000 does not stop a read, so the case cannot be built.
        eprintln!("skipped: this user reads a mode-000 file");
        return;
    }
    write(
        &root.join("vaults/org/fresh.md"),
        &note("Fresh", "wombatfresh"),
    );
    settle(|| found(&mut server, "wombatfresh").len() == 1);
    let hits = found(&mut server, "wombatfresh");
    std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o644)).unwrap();
    let stderr = server.close();
    let failures = stderr.matches("could not index the vault").count();
    eprintln!(
        "within {SETTLE:?}: 'wombatfresh' finds {hits:?}; {failures} failed vault passes logged"
    );
    assert_eq!(
        hits.len(),
        1,
        "a new note in another vault was not indexed; {failures} failed passes:\n{stderr}"
    );
}

/// P1-06-2, second form: a directory the server cannot list (mode 000) inside a vault
/// has the same effect. The vault summary skips it quietly; the vault pass fails.
#[test]
fn one_unreadable_directory_does_not_freeze_the_vault_index() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(&root.join("vaults/org/seed.md"), &note("Seed", "seedword"));
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    let dir = root.join("vaults/person/alex/private");
    write(&dir.join("p.md"), &note("P", "privateword"));
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o000)).unwrap();
    if std::fs::read_dir(&dir).is_ok() {
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        eprintln!("skipped: this user lists a mode-000 directory");
        return;
    }
    write(
        &root.join("vaults/org/fresh.md"),
        &note("Fresh", "wombatfresh"),
    );
    settle(|| found(&mut server, "wombatfresh").len() == 1);
    let hits = found(&mut server, "wombatfresh");
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    let stderr = server.close();
    let failures = stderr.matches("could not index the vault").count();
    eprintln!(
        "within {SETTLE:?}: 'wombatfresh' finds {hits:?}; {failures} failed vault passes logged"
    );
    assert_eq!(
        hits.len(),
        1,
        "a new note in another vault was not indexed; {failures} failed passes:\n{stderr}"
    );
}

// ---------------------------------------------------------------------------
// Index files deleted under a running server
// ---------------------------------------------------------------------------

/// An upstream repository with `n` source files on `main`, and the commit.
fn upstream(dir: &Path, n: usize, word: &str) -> (TestRepo, String) {
    let mut up = TestRepo::init(dir.join("up"));
    for i in 0..n {
        up.write(&format!("src/f{i}.rs"), source(i, &format!("{word}{i}w")));
    }
    let head = up.commit("first").to_hex();
    (up, head)
}

fn repo_config(up: &TestRepo) -> String {
    format!(
        "\n[[repo]]\nurl = {:?}\nid = {REPO_ID:?}\nrefs = [\"main\"]\n",
        up.url()
    )
}

/// Deletes an index file and its SQLite side files.
fn delete_index_file(path: &Path) {
    std::fs::remove_file(path).unwrap();
    for side in ["-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(side);
        let _ = std::fs::remove_file(PathBuf::from(name));
    }
}

/// P1-06-3. The index of one repository (its shard, `index/repos/...`) deleted while
/// the server runs is never built again: the poll compares the remote's head with the
/// head the catalog says is indexed, finds them equal, and does nothing, while code
/// search fails. `docs/ARCHITECTURE.md` says the index is derived and safe to delete;
/// only deleting all of `index/` (which takes the lease file with it) is repaired.
#[test]
fn a_deleted_repository_shard_is_rebuilt() {
    let tmp = tempfile::tempdir().unwrap();
    let (up, head) = upstream(tmp.path(), 20, "shard");
    let root = make_root(tmp.path(), &repo_config(&up));
    let mut server = Server::start(&root);
    wait_indexed(&mut server, &head, "start");
    let want = grep_paths(&up, "main", "common_marker");
    assert_eq!(code_paths(&mut server, "common_marker"), want);

    let shard = exograph::store::Root::open(&root)
        .unwrap()
        .shard_path(REPO_ID);
    assert!(shard.is_file(), "{}", shard.display());
    delete_index_file(&shard);
    settle(|| {
        let args = json!({"query": "common_marker", "mode": "literal", "scope": ["code"], "repo": [REPO_ID]});
        server.try_call("search", args).is_ok()
    });
    let search = server.try_call(
        "search",
        json!({"query": "common_marker", "mode": "literal", "scope": ["code"], "repo": [REPO_ID]}),
    );
    let status = server.call("status", json!({"repo": [REPO_ID]}));
    let stderr = server.close();
    eprintln!(
        "within {SETTLE:?}: shard on disk: {}; search: {search:?}\nstatus: {status}\nlog:\n{stderr}",
        shard.is_file()
    );
    assert!(
        search.is_ok(),
        "code search still fails {SETTLE:?} after the shard was deleted: {search:?}"
    );
}

/// P1-06-4. In a root without repositories, the catalog file deleted while the server
/// runs (the lease file stays) comes back empty and stays empty: the indexer remembers
/// the vault summary it last indexed and the summary has not changed, so no vault pass
/// runs. `status` reports zero notes and search finds nothing until a note changes.
#[test]
fn a_deleted_catalog_is_refilled() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    for i in 0..10 {
        write(
            &root.join(format!("vaults/person/alex/n{i}.md")),
            &note(&format!("N{i}"), &format!("kept{i}x")),
        );
    }
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");

    delete_index_file(&root.join("index/catalog-v1.sqlite"));
    let want = truth(&root);
    settle(|| answers(&mut server).as_ref() == Some(&want));
    let got = answers(&mut server);
    let status = server.try_call("status", json!({}));
    let stderr = server.close();
    eprintln!(
        "within {SETTLE:?}: catalog on disk: {}; files {} notes; index {:?}\nstatus: {status:?}\nlog:\n{stderr}",
        root.join("index/catalog-v1.sqlite").is_file(),
        want.notes,
        got.as_ref().map(|t| (t.notes, t.lines, t.common.len()))
    );
    assert_eq!(got, Some(want), "the index does not equal the files");
}

/// While one note is unreadable (P1-06-2), a repository that moves upstream is still
/// indexed: `status` shows the new head and code search finds the new file. The
/// catalog transaction of each sync fails (it also rebuilds the vault tables), which
/// the log shows, and the poll fetches the repository again each time; the answers a
/// client sees for the repository are right.
#[test]
#[ignore = "audit P1 evidence, slow: a repository moved upstream while one note is unreadable"]
fn a_repository_is_indexed_while_one_note_is_unreadable() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let (mut up, first) = upstream(tmp.path(), 5, "before");
    let root = make_root(tmp.path(), &repo_config(&up));
    write(&root.join("vaults/org/seed.md"), &note("Seed", "seedword"));
    let mut server = Server::start(&root);
    wait_indexed(&mut server, &first, "start");

    let locked = root.join("vaults/person/alex/locked.md");
    write(&locked, &note("Locked", "lockedword"));
    std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o000)).unwrap();
    if std::fs::read(&locked).is_ok() {
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o644)).unwrap();
        eprintln!("skipped: this user reads a mode-000 file");
        return;
    }
    up.write("src/new.rs", source(99, "afterwards"));
    let second = up.commit("second").to_hex();
    wait_indexed(&mut server, &second, "upstream moved");
    let paths = code_paths(&mut server, "afterwards");
    std::thread::sleep(Duration::from_secs(3));
    std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o644)).unwrap();
    let stderr = server.close();
    let failures = stderr.matches("could not update the catalog").count();
    eprintln!("code search for the new file: {paths:?}; {failures} failed catalog updates logged");
    assert_eq!(paths, BTreeSet::from(["src/new.rs".to_string()]));
}

// ---------------------------------------------------------------------------
// Fast hostile cases
// ---------------------------------------------------------------------------

/// Odd entries named `*.md` in a vault (a dangling link, a link to a file outside the
/// vault, a directory, a FIFO, a note that is not UTF-8) do not stop the vault pass:
/// a note written beside them under the running server is found, and the link to a
/// file outside is not read.
#[test]
fn odd_entries_named_md_do_not_stop_the_vault_pass() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    let alex = root.join("vaults/person/alex");
    write(&alex.join("plain.md"), &note("Plain", "plainword"));
    write(
        &tmp.path().join("outside.md"),
        &note("Outside", "outsideword"),
    );
    std::os::unix::fs::symlink(tmp.path().join("nowhere.md"), alex.join("dangling.md")).unwrap();
    std::os::unix::fs::symlink(tmp.path().join("outside.md"), alex.join("link.md")).unwrap();
    std::fs::create_dir_all(alex.join("dir.md")).unwrap();
    let fifo = Command::new("mkfifo")
        .arg(alex.join("pipe.md"))
        .status()
        .unwrap();
    assert!(fifo.success());
    let mut bad = note("Bad", "badutf").into_bytes();
    bad.extend_from_slice(b"- [fact] \xff\xfe commonword broken #stated (by:alex 2026-10-05) (unsourced - owner fiat) (2026-10-05)\n");
    std::fs::write(alex.join("bad.md"), bad).unwrap();

    let mut server = Server::start(&root);
    let started = Instant::now();
    // A call made while the catalog is being created can fail (P0 finding H-20,
    // P0-06b-1, not scheduled): wait for an answer that finds the note.
    loop {
        let args = json!({"query": "plainword", "scope": ["notes"]});
        if let Ok(page) = server.try_call("search", args)
            && !page["hits"].as_array().unwrap().is_empty()
        {
            break;
        }
        assert!(started.elapsed() < CONVERGE, "the first pass never ran");
        std::thread::sleep(Duration::from_millis(50));
    }
    write(&alex.join("later.md"), &note("Later", "laterword"));
    while found(&mut server, "laterword").is_empty() {
        assert!(
            started.elapsed() < CONVERGE,
            "a note added later was never found"
        );
        std::thread::sleep(Duration::from_millis(50));
    }
    assert_eq!(
        found(&mut server, "badutf").len(),
        1,
        "the non-UTF-8 note is indexed"
    );
    assert!(
        found(&mut server, "outsideword").is_empty(),
        "the link was followed"
    );
    server.close();
}

/// A note written and deleted under a running server: found within ticks, then gone
/// within ticks, and `status` follows.
#[test]
fn a_note_added_and_removed_under_a_running_server_is_followed() {
    let tmp = tempfile::tempdir().unwrap();
    let root = make_root(tmp.path(), "");
    write(&root.join("vaults/org/a.md"), &note("A", "firstword"));
    let mut server = Server::start(&root);
    converge(&mut server, &root, "start");
    let path = root.join("vaults/team/core/deep/b.md");
    write(&path, &note("B", "secondword"));
    converge(&mut server, &root, "added");
    assert_eq!(found(&mut server, "secondword").len(), 1);
    std::fs::remove_file(&path).unwrap();
    converge(&mut server, &root, "removed");
    assert!(found(&mut server, "secondword").is_empty());
    server.close();
}
