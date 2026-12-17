//! Audit P0, check 0.12, run A (tag 12a): discarded errors on write and git paths,
//! on commit 82c8c3f.
//!
//! Each test makes one write step fail without privileges (a read-only directory or
//! file, a path that is a directory, a `.exograph` that is a file, a damaged or locked
//! index file, git missing from `PATH`, an unreadable note) and asserts what the
//! caller is told. The question of the check is: is the error swallowed, and does a
//! call report success after a failed write?
//!
//! The ordinary tests are hostile cases the code handles correctly. A test marked
//! `#[ignore = "audit P0 finding ..."]` asserts the correct behaviour and fails on this
//! commit: it is the reproducer of that finding. A test marked
//! `#[ignore = "audit P0 evidence, slow: ..."]` passes but takes several seconds.
//!
//! cargo test --locked --test audit_p0_12a
//! cargo test --locked --test audit_p0_12a -- --ignored
#![cfg(unix)]

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use exograph::error::Result;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, AGENT, CONFIG_HEAD, TestRoot, wait_for_lease};
use exograph::store::{Catalog, Shard, begin_write, heads, sync_vault};
use serde_json::{Value, json};

/// A root whose vault is `person/alex`, a plain directory (no git).
fn root_in(tmp: &Path) -> TestRoot {
    TestRoot::new(tmp.join("root"), &[])
}

/// A session of the test agent acting for alex, holding the indexer lease, so each
/// `note_append` also runs the vault pass of `append_and_index`.
fn holder(t: &TestRoot) -> Ctx {
    // The lease can be held for an instant by a child process another test thread is
    // starting (see `wait_for_lease`), so the session is opened until it has it.
    for _ in 0..500 {
        drop(wait_for_lease(&t.root));
        let ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), true).unwrap();
        if ctx.lease().is_some() {
            return ctx;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    panic!("the session never got the lease");
}

/// The `vault.lines` count `status` reports, from the catalog.
fn indexed_lines(ctx: &mut Ctx) -> u64 {
    let answer = call_tool(ctx, "status", &json!({})).unwrap();
    answer["vault"]["lines"].as_u64().unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

fn create(ctx: &mut Ctx, note: &str, text: &str) -> Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": format!("T {note}"), "observations": [observation(text)]}),
    )
}

fn append(ctx: &mut Ctx, note: &str, checksum: &str, text: &str) -> Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "expected_checksum": checksum, "observations": [observation(text)]}),
    )
}

fn checksum_of(answer: &Value) -> String {
    answer["checksum"].as_str().unwrap().to_string()
}

/// True when a literal search over the notes has a hit for `text` (a concise hit is a
/// location, without the text: each test searches for words only one line holds).
fn found(ctx: &mut Ctx, text: &str) -> bool {
    let answer = call_tool(
        ctx,
        "search",
        &json!({"query": text, "mode": "literal", "scope": ["notes"]}),
    )
    .unwrap();
    !answer["hits"].as_array().unwrap().is_empty()
}

/// Sets the mode of `path` and puts the old one back when dropped, so the temporary
/// directory can be removed afterwards.
struct Mode {
    path: PathBuf,
    old: u32,
}

fn restrict(path: &Path, mode: u32) -> Mode {
    let old = std::fs::metadata(path).unwrap().permissions().mode() & 0o7777;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
    Mode {
        path: path.to_path_buf(),
        old,
    }
}

impl Drop for Mode {
    fn drop(&mut self) {
        let _ = std::fs::set_permissions(&self.path, std::fs::Permissions::from_mode(self.old));
    }
}

/// Every `.jsonl` file under `dir`, recursively.
fn logs_under(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(d) = pending.pop() {
        for entry in std::fs::read_dir(&d).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                pending.push(path);
            } else if path.extension().is_some_and(|e| e == "jsonl") {
                out.push(path);
            }
        }
    }
    out
}

fn exograph(args: &[&str], root: &Path) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_exograph"));
    cmd.args(args).arg("--root").arg(root);
    cmd
}

fn shown(out: &Output) -> String {
    format!(
        "status {:?}\nstdout {}\nstderr {}",
        out.status.code(),
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

// ---------------------------------------------------------------------------
// The vault write: the note, the write log, the author record
// ---------------------------------------------------------------------------

/// The note's directory is read-only: the temporary file cannot be made. The call
/// fails with `internal` and the note is unchanged.
#[test]
fn an_append_in_a_read_only_directory_fails_and_changes_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    let before = std::fs::read(&note).unwrap();

    let _mode = restrict(note.parent().unwrap(), 0o555);
    let r = append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "second line",
    );
    assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
    assert_eq!(std::fs::read(&note).unwrap(), before);
}

/// The note path is a directory. The call fails; nothing is reported as written.
#[test]
fn an_append_to_a_path_that_is_a_directory_fails() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let dir = t.vault().vault_dir().join("projects/d.md");
    std::fs::create_dir_all(&dir).unwrap();
    let mut ctx = holder(&t);
    let r = create(&mut ctx, "projects/d.md", "a line");
    assert!(r.is_err(), "{r:?}");
    assert!(dir.is_dir());
}

/// The session's write-log file is read-only. The log line is written before the
/// note, so the call fails and the note is unchanged.
#[test]
fn a_read_only_write_log_fails_the_append_before_the_note() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    let before = std::fs::read(&note).unwrap();
    let logs = logs_under(&t.vault().writes_dir());
    assert_eq!(logs.len(), 1, "{logs:?}");

    let _mode = restrict(&logs[0], 0o444);
    let r = append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "second line",
    );
    assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
    assert_eq!(std::fs::read(&note).unwrap(), before);
}

/// The month directory of the write log is read-only, so a new session cannot make
/// its log file. The call fails and the note is unchanged.
#[test]
fn a_read_only_write_log_directory_fails_a_new_session() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let made = {
        let mut ctx = holder(&t);
        create(&mut ctx, "projects/p.md", "first line").unwrap()
    };
    let note = t.vault().vault_dir().join("projects/p.md");
    let before = std::fs::read(&note).unwrap();
    let logs = logs_under(&t.vault().writes_dir());
    let month = logs[0].parent().unwrap().to_path_buf();

    let _mode = restrict(&month, 0o555);
    let mut ctx = holder(&t);
    let r = append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "second line",
    );
    assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
    assert_eq!(std::fs::read(&note).unwrap(), before);
}

/// `.exograph` is a file: neither the author record nor the log can be written. The
/// call is refused and no note is made.
#[test]
fn an_exograph_entry_that_is_a_file_refuses_the_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    std::fs::write(t.vault().vault_dir().join(".exograph"), "not a directory\n").unwrap();
    let mut ctx = holder(&t);
    let r = create(&mut ctx, "projects/p.md", "a line");
    assert!(r.is_err(), "{r:?}");
    assert!(!t.vault().vault_dir().join("projects/p.md").exists());
}

/// The authors directory is read-only and a new author (another model) writes: the
/// author record cannot be made, the call fails and the note is unchanged.
#[test]
fn a_read_only_authors_directory_fails_a_new_author() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    let before = std::fs::read(&note).unwrap();
    let authors = t.vault().vault_dir().join(".exograph/authors");
    assert!(authors.is_dir());

    let _mode = restrict(&authors, 0o555);
    let r = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "projects/p.md", "expected_checksum": checksum_of(&made),
                "model": "example/another-model", "observations": [observation("second line")]}),
    );
    assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
    assert_eq!(std::fs::read(&note).unwrap(), before);
}

/// The vault directory is read-only: the log line lands (it is an abandoned write,
/// contract 5.2) but the new note cannot be made. The call fails; the next write of
/// the session still works once the directory is writable again.
#[test]
fn a_read_only_vault_directory_fails_a_new_note() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, "projects/p.md", "first line").unwrap();
    let vault = t.vault().vault_dir();
    {
        let _mode = restrict(&vault, 0o555);
        let r = create(&mut ctx, "top.md", "a line");
        assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
        assert!(!vault.join("top.md").exists());
    }
    create(&mut ctx, "top.md", "a line").unwrap();
    assert!(vault.join("top.md").is_file());
}

/// `note_append` to a note that exists and cannot be read: `internal`, unchanged.
#[test]
fn an_append_to_an_unreadable_note_fails_with_internal() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    let _mode = restrict(&note, 0o000);
    let r = append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "second line",
    );
    assert_eq!(r.as_ref().map_err(|e| e.code()).unwrap_err(), "internal");
}

/// `exograph credential issue` when the credentials directory is read-only: the
/// stale temporary file is removed with its error discarded
/// (src/access/credential.rs:261), but the write that follows fails, the command exits
/// non-zero and prints no token.
#[test]
fn issuing_a_credential_into_a_read_only_directory_fails() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let dir = t.root.dir().join("credentials");
    std::fs::create_dir(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let _mode = restrict(&dir, 0o500);
    let out = exograph(&["credential", "issue"], t.root.dir())
        .args(["--as", "agent:test-agent", "--for", "person:alex"])
        .output()
        .unwrap();
    assert!(!out.status.success(), "{}", shown(&out));
    assert!(
        !String::from_utf8_lossy(&out.stdout).contains("token"),
        "{}",
        shown(&out)
    );
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 0);
}

// ---------------------------------------------------------------------------
// The vault creation: git init
// ---------------------------------------------------------------------------

/// The first write to a vault runs `git init`. With no git on `PATH` the call fails,
/// says so, exits non-zero, and leaves no half-made vault behind.
#[test]
fn creating_a_vault_without_git_fails_and_leaves_no_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let vault = t.root.dir().join("vaults/person/alex");
    assert!(!vault.exists());
    let args =
        json!({"note": "projects/p.md", "title": "P", "observations": [observation("a line")]})
            .to_string();
    let out = exograph(&["call"], t.root.dir())
        .args([
            "--as",
            "agent:test-agent",
            "--for",
            "person:alex",
            "note_append",
            &args,
        ])
        .env("PATH", "")
        .output()
        .unwrap();
    assert!(!out.status.success(), "{}", shown(&out));
    assert!(
        String::from_utf8_lossy(&out.stderr).contains("git"),
        "{}",
        shown(&out)
    );
    assert!(
        !vault.exists(),
        "a half-made vault was left: {}",
        shown(&out)
    );
}

// ---------------------------------------------------------------------------
// The index: the vault pass after a write, and `exograph sync`
// ---------------------------------------------------------------------------

/// A damaged catalog at the time of a write: the vault pass deletes it and builds it
/// again, so the call succeeds and the new line is found.
#[test]
fn a_damaged_catalog_is_rebuilt_by_the_pass_after_a_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();
    let catalog = t.root.catalog_path();
    assert!(catalog.is_file());
    for suffix in ["-wal", "-shm"] {
        let mut side = catalog.clone().into_os_string();
        side.push(suffix);
        let _ = std::fs::remove_file(PathBuf::from(side));
    }
    std::fs::write(&catalog, vec![0x5a; 8192]).unwrap();

    append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "zebra quartz",
    )
    .unwrap();
    assert!(found(&mut ctx, "zebra quartz"));
}

/// Another connection holds a write transaction on the catalog while a write runs.
/// The note lands and the call succeeds: the failed vault pass is discarded by
/// `append_and_index` (src/vault/mod.rs:756), as its documentation says. Nothing is
/// lost: the line is in the file, a `read` serves it, and the next pass indexes it.
#[test]
#[ignore = "audit P0 evidence, slow: waits out the 5 s SQLite busy timeout"]
fn a_locked_catalog_does_not_lose_the_write_and_the_next_pass_indexes_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    let made = create(&mut ctx, "projects/p.md", "first line").unwrap();

    assert_eq!(indexed_lines(&mut ctx), 1);

    let mut other = Catalog::open_rw(&t.root).unwrap();
    let tx = begin_write(&mut other.conn).unwrap();
    let answer = append(
        &mut ctx,
        "projects/p.md",
        &checksum_of(&made),
        "walrus ember",
    )
    .unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    assert!(
        std::fs::read_to_string(&note)
            .unwrap()
            .contains("walrus ember")
    );
    // The catalog did not take the line (the pass failed, and the call was not told),
    // yet search serves the note's live text for a note whose checksum moved.
    assert_eq!(indexed_lines(&mut ctx), 1);
    assert!(found(&mut ctx, "walrus ember"));
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"note": "projects/p.md", "vault": "person/alex"}),
    )
    .unwrap();
    assert_eq!(read["loc"]["checksum"], answer["checksum"]);
    assert!(read.to_string().contains("walrus ember"));

    drop(tx);
    drop(other);
    sync_vault(&t.root, ctx.lease().unwrap()).unwrap();
    assert_eq!(indexed_lines(&mut ctx), 2);
}

/// The same in a stdio server, which is how the discarded pass reaches anyone: the
/// call is answered as a success (the note is written), and the server's indexer,
/// woken by the write, tries the pass again and reports its failure on standard
/// error. The error is not lost; it is not told to the caller.
#[test]
#[ignore = "audit P0 evidence, slow: a stdio server waits out the SQLite busy timeout twice"]
fn a_stdio_server_logs_the_vault_pass_that_the_write_discarded() {
    use std::io::{BufRead, BufReader, Write};
    use std::process::Stdio;
    use std::sync::mpsc::channel;
    use std::time::{Duration, Instant};

    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    t.write_note("projects/p.md", "# P\n");
    let mut child = exograph(&["serve"], t.root.dir())
        .args(["--as", "agent:test-agent", "--for", "person:alex"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = child.stdin.take().unwrap();
    let (out_tx, out_rx) = channel::<String>();
    let out = child.stdout.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(out)
            .lines()
            .map_while(std::result::Result::ok)
        {
            let _ = out_tx.send(line);
        }
    });
    let (err_tx, err_rx) = channel::<String>();
    let err = child.stderr.take().unwrap();
    std::thread::spawn(move || {
        for line in BufReader::new(err)
            .lines()
            .map_while(std::result::Result::ok)
        {
            let _ = err_tx.send(line);
        }
    });
    let mut next = 0u64;
    let mut request = |method: &str, params: Value| -> Value {
        next += 1;
        let message = json!({"jsonrpc": "2.0", "id": next, "method": method, "params": params});
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
        loop {
            let line = out_rx.recv_timeout(Duration::from_secs(60)).unwrap();
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == json!(next) {
                return frame;
            }
        }
    };
    request(
        "initialize",
        json!({"protocolVersion": "2025-06-18", "capabilities": {},
               "clientInfo": {"name": "audit-12a", "version": "1"}}),
    );
    // Until the server is the indexer and its first vault pass has run.
    let started = Instant::now();
    loop {
        let status = request("tools/call", json!({"name": "status", "arguments": {}}));
        let status = &status["result"]["structuredContent"];
        if status["server"]["role"] == "indexer" && status["vault"]["notes"] == 1 {
            break;
        }
        assert!(started.elapsed() < Duration::from_secs(60), "{status}");
        std::thread::sleep(Duration::from_millis(100));
    }

    let mut other = Catalog::open_rw(&t.root).unwrap();
    let tx = begin_write(&mut other.conn).unwrap();
    let answer = request(
        "tools/call",
        json!({"name": "note_append", "arguments": {"note": "projects/q.md", "title": "Q",
               "observations": [observation("heron basalt")]}}),
    );
    assert_eq!(answer["result"]["isError"], false, "{answer}");
    assert!(
        std::fs::read_to_string(t.vault().vault_dir().join("projects/q.md"))
            .unwrap()
            .contains("heron basalt")
    );
    let mut logged = Vec::new();
    let started = Instant::now();
    while started.elapsed() < Duration::from_secs(60) {
        if let Ok(line) = err_rx.recv_timeout(Duration::from_millis(200)) {
            logged.push(line);
            if logged
                .iter()
                .any(|l| l.contains("could not index the vault"))
            {
                break;
            }
        }
    }
    drop(tx);
    drop(other);
    drop(request);
    let _ = child.kill();
    let _ = child.wait();
    assert!(
        logged
            .iter()
            .any(|l| l.contains("could not index the vault")),
        "{logged:?}"
    );
}

/// `exograph sync` when a note cannot be read: the error is not swallowed. Until audit
/// P1 finding S-6 (P1-06-2) the vault index could then not be written at all, and the
/// report said so in `catalog_error`; since, the note is left out, the rest of every
/// vault is indexed, and the report counts the note under `vault.skipped.unreadable`.
#[test]
fn sync_counts_a_note_that_cannot_be_read_and_indexes_the_rest() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    t.write_note("projects/p.md", "# P\n");
    t.write_note("projects/q.md", "# Q\n");
    let ok = exograph(&["sync"], t.root.dir()).output().unwrap();
    assert!(ok.status.success(), "{}", shown(&ok));

    let _mode = restrict(&t.vault().vault_dir().join("projects/p.md"), 0o000);
    let out = exograph(&["sync"], t.root.dir()).output().unwrap();
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        report["vault"]["skipped"]["unreadable"],
        1,
        "{}",
        shown(&out)
    );
    assert_eq!(report["vault"]["notes"], 1, "q.md: {}", shown(&out));
    assert!(out.status.success(), "{}", shown(&out));
}

/// `exograph sync` when the catalog file is read-only: the report names the failure
/// and the exit status is not 0.
#[test]
fn sync_fails_and_says_so_when_the_catalog_is_read_only() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    t.write_note("projects/p.md", "# P\n");
    let ok = exograph(&["sync"], t.root.dir()).output().unwrap();
    assert!(ok.status.success(), "{}", shown(&ok));

    t.write_note("projects/q.md", "# Q\n");
    let _mode = restrict(&t.root.catalog_path(), 0o444);
    let out = exograph(&["sync"], t.root.dir()).output().unwrap();
    assert!(!out.status.success(), "{}", shown(&out));
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["ok"], false, "{}", shown(&out));
    assert!(report["catalog_error"].is_string(), "{}", shown(&out));
}

// ---------------------------------------------------------------------------
// Errors turned into another meaning
// ---------------------------------------------------------------------------

/// P0-12a-1. `read` of a note that exists and cannot be read answers `not_found`
/// ("cannot be read"), from `std::fs::read(..).ok()` in `Env::bytes`
/// (src/vault/query.rs:340). Contract 3.3: `not_found` is "no such note"; a disk error
/// is `internal`, which is what `note_append` answers for the same note.
#[test]
fn reading_an_unreadable_note_is_internal_not_not_found() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, "projects/p.md", "first line").unwrap();
    let note = t.vault().vault_dir().join("projects/p.md");
    let _mode = restrict(&note, 0o000);
    let r = call_tool(
        &mut ctx,
        "read",
        &json!({"note": "projects/p.md", "vault": "person/alex"}),
    );
    let code = r.as_ref().map_err(|e| e.code()).unwrap_err();
    assert_eq!(code, "internal", "{r:?}");
}

/// P0-12a-2. `status` reads its vault counts, ref states and sync errors from the
/// catalog with `.unwrap_or_default()` (src/mcp/tools/status.rs:291, 295, 332). When
/// the catalog cannot be read, `search` answers `internal` or `not_indexed`, but
/// `status` answers with a vault of 0 notes and 0 lines and no error. The correct
/// answer is an error, or counts that are not those of an empty vault.
#[test]
fn status_does_not_report_an_empty_vault_when_the_catalog_cannot_be_read() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    {
        let mut ctx = holder(&t);
        create(&mut ctx, "projects/p.md", "first line").unwrap();
        assert_eq!(indexed_lines(&mut ctx), 1);
    }
    let catalog = t.root.catalog_path();
    let mut outcomes = Vec::new();
    // Unreadable, then damaged.
    {
        let _mode = restrict(&catalog, 0o000);
        let mut reader = testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
        let search = call_tool(
            &mut reader,
            "search",
            &json!({"query": "first", "mode": "literal", "scope": ["notes"]}),
        );
        assert!(search.is_err(), "search {search:?}");
        outcomes.push(("unreadable", call_tool(&mut reader, "status", &json!({}))));
    }
    for suffix in ["-wal", "-shm"] {
        let mut side = catalog.clone().into_os_string();
        side.push(suffix);
        let _ = std::fs::remove_file(PathBuf::from(side));
    }
    std::fs::write(&catalog, vec![0x5a; 8192]).unwrap();
    let mut reader = testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
    outcomes.push(("damaged", call_tool(&mut reader, "status", &json!({}))));
    for (state, outcome) in outcomes {
        if let Ok(answer) = &outcome {
            assert_ne!(
                answer["vault"]["notes"], 0,
                "{state} catalog: status reports an empty vault: {answer}"
            );
        }
    }
}

fn git(dir: &Path, args: &[&str], input: Option<&str>) -> String {
    use std::io::Write;
    let mut child = Command::new("git")
        .args([
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.test",
            "-c",
            "init.defaultBranch=main",
        ])
        .args(args)
        .current_dir(dir)
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()
        .unwrap();
    let mut stdin = child.stdin.take().unwrap();
    if let Some(text) = input {
        stdin.write_all(text.as_bytes()).unwrap();
    }
    drop(stdin);
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success(), "git {args:?}");
    String::from_utf8(out.stdout).unwrap().trim().to_string()
}

/// P0-12a-3. A tracked ref outside branches and tags (`refs/changes/1/1`) is fetched on
/// its own, and `fetch_tracking` keeps it only when that fetch `.is_ok()`
/// (src/git/mirror.rs:348); any failure is taken for "the remote does not have it".
/// Here the remote still advertises the ref, but it names an object the remote cannot
/// send, so git's fetch fails. `exograph sync` then deletes the mirror's good copy of
/// the ref, drops it from the index, and answers `ok: true` with exit status 0, the ref
/// listed under `missing_refs` as if the remote had deleted it.
///
/// Correct: the failed fetch is reported (an `error` for the repository and a non-zero
/// exit status) and the mirror keeps the ref at its last fetched commit.
#[test]
fn a_failed_fetch_of_a_tracked_ref_is_reported_and_keeps_the_ref() {
    let tmp = tempfile::tempdir().unwrap();
    let up = tmp.path().join("up");
    std::fs::create_dir(&up).unwrap();
    git(&up, &["init", "-q"], None);
    std::fs::write(up.join("a.txt"), "a\n").unwrap();
    git(&up, &["add", "a.txt"], None);
    git(&up, &["commit", "-qm", "one"], None);
    let c1 = git(&up, &["rev-parse", "HEAD"], None);
    let tree = git(&up, &["rev-parse", "HEAD^{tree}"], None);
    let c2 = git(&up, &["commit-tree", &tree, "-p", &c1], Some("two\n"));
    git(&up, &["update-ref", "refs/changes/1/1", &c2], None);

    let config = format!(
        "{CONFIG_HEAD}\n[[repo]]\nurl = {:?}\nid = \"example.test/a/b\"\nrefs = [\"HEAD\", \"refs/changes/1/1\"]\n",
        up.to_str().unwrap()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let first = exograph(&["sync"], t.root.dir()).output().unwrap();
    assert!(first.status.success(), "{}", shown(&first));
    let mirror = t.root.mirror_path("example.test/a/b");
    let refs = |mirror: &Path| {
        git(
            mirror,
            &["for-each-ref", "--format=%(refname) %(objectname)"],
            None,
        )
    };
    assert!(refs(&mirror).contains(&format!("refs/changes/1/1 {c2}")));

    // The remote moves the ref to a commit whose object it then loses.
    let c3 = git(&up, &["commit-tree", &tree, "-p", &c2], Some("three\n"));
    git(&up, &["update-ref", "refs/changes/1/1", &c3], None);
    std::fs::remove_file(up.join(".git/objects").join(&c3[..2]).join(&c3[2..])).unwrap();
    assert!(git(&up, &["ls-remote", ".", "refs/changes/1/1"], None).starts_with(&c3));

    let second = exograph(&["sync"], t.root.dir()).output().unwrap();
    let report: Value = serde_json::from_slice(&second.stdout).unwrap();
    let kept = refs(&mirror);
    let indexed: Vec<String> = Shard::open_ro(&t.root, "example.test/a/b")
        .and_then(|shard| heads(&shard.conn))
        .map(|all| all.into_iter().map(|h| h.ref_name).collect())
        .unwrap_or_default();
    assert!(
        report["repos"][0]["error"].is_string() && !second.status.success(),
        "the failed fetch was not reported:\n{}\nmirror refs now:\n{kept}\nindexed refs now: {indexed:?}",
        shown(&second)
    );
    assert!(
        kept.contains(&format!("refs/changes/1/1 {c2}")),
        "the mirror lost the ref: {kept}"
    );
}
