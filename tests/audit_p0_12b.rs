//! Audit P0, check 0.12, run B (tester): does any call report success after a failed
//! write? Written against commit 82c8c3f.
//!
//! Each test breaks one thing a write needs (a directory or file made read-only or
//! replaced, a lock file that cannot be opened, a read-only index database), runs the
//! write through the tool path (`exograph::mcp::call_tool`) or the built binary, and
//! checks the answer against the disk, then restores the fault and checks that the next
//! ordinary call recovers.
//!
//! The ordinary tests are hostile cases that the code handles correctly: evidence for
//! the check. A test marked `#[ignore = "audit P0 finding ..."]` asserts the correct
//! behaviour and fails on this commit: it is the reproducer of that finding.
//!
//! Run the evidence:  cargo test --locked --test audit_p0_12b
//! Run the findings:  cargo test --locked --test audit_p0_12b -- --ignored

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use exograph::access::{Caller, Chain};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// alex, alex's agent `test-agent`, and `tbot`, an agent of alex's team that may act
/// for alex: two authors who may write to `person/alex`.
const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\nteams = [\"platform\"]\n\n[agents.test-agent]\nowner = \"person:alex\"\n\n[agents.tbot]\nowner = \"team:platform\"\nteams = [\"platform\"]\n";

const NOTE: &str = "projects/p.md";

fn root_in(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG).in_vault("person/alex")
}

/// A session of `agent` acting for alex. `holder` takes the indexer lease.
fn session(t: &TestRoot, agent: &str, holder: bool) -> Ctx {
    if holder {
        drop(testkit::wait_for_lease(&t.root));
    }
    let chain = Chain::parse(&format!("person:alex > agent:{agent}")).unwrap();
    Ctx::open_as(t.root.clone(), Some(Caller::local(chain)), holder).unwrap()
}

fn obs(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

fn vault_dir(t: &TestRoot) -> PathBuf {
    t.vault().vault_dir()
}

fn note_path(t: &TestRoot) -> PathBuf {
    vault_dir(t).join(NOTE)
}

/// Creates the note through the tool, so that it has a log entry and an author record.
fn create(t: &TestRoot, ctx: &mut Ctx) {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": NOTE, "title": "P", "observations": [obs("alpha zebra")]}),
    )
    .unwrap();
    assert!(note_path(t).is_file());
}

/// Appends `text` to the note, expecting its current checksum.
fn append(t: &TestRoot, ctx: &mut Ctx, text: &str) -> exograph::error::Result<Value> {
    let checksum = note_checksum(&std::fs::read(note_path(t)).unwrap());
    call_tool(
        ctx,
        "note_append",
        &json!({"note": NOTE, "expected_checksum": checksum, "observations": [obs(text)]}),
    )
}

fn set_mode(path: &Path, mode: u32) {
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

/// Every write-log line of the vault, parsed.
fn log_entries(t: &TestRoot) -> Vec<Value> {
    let mut entries = Vec::new();
    let writes = vault_dir(t).join(".exograph/writes");
    let Ok(months) = std::fs::read_dir(&writes) else {
        return entries;
    };
    for month in months {
        let month = month.unwrap().path();
        if !month.is_dir() {
            continue;
        }
        for file in std::fs::read_dir(&month).unwrap() {
            let text = std::fs::read_to_string(file.unwrap().path()).unwrap();
            for line in text.lines().filter(|l| !l.trim().is_empty()) {
                entries.push(serde_json::from_str(line).unwrap());
            }
        }
    }
    entries
}

/// Names of files under `dir` whose name ends in `.tmp`, at any depth.
fn temp_files(dir: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let Ok(entries) = std::fs::read_dir(dir) else {
        return found;
    };
    for entry in entries {
        let path = entry.unwrap().path();
        if path.is_dir() {
            found.extend(temp_files(&path));
        } else if path.to_string_lossy().ends_with(".tmp") {
            found.push(path);
        }
    }
    found
}

fn exograph(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run the exograph binary")
}

fn sync(t: &TestRoot) -> (bool, Value) {
    let out = exograph(&[
        "sync",
        "--root",
        t.root.dir().to_str().unwrap(),
        "--no-fetch",
    ]);
    let report = serde_json::from_slice(&out.stdout).unwrap_or(Value::Null);
    (out.status.success(), report)
}

/// The one line of the note written by `actor`, as `read` serves it (`verbosity:
/// detailed`).
fn served_line(ctx: &mut Ctx, actor: &str) -> Value {
    let answer = call_tool(ctx, "read", &json!({"note": NOTE, "verbosity": "detailed"})).unwrap();
    let lines = answer["lines"]
        .as_array()
        .expect("read serves lines")
        .clone();
    lines
        .into_iter()
        .find(|l| l["author"]["actor"] == actor)
        .unwrap_or_else(|| panic!("no line by {actor}: {answer}"))
}

fn search_hits(ctx: &mut Ctx, query: &str) -> usize {
    let answer = call_tool(ctx, "search", &json!({"query": query})).unwrap();
    answer["hits"].as_array().map_or(0, Vec::len)
}

// ---------------------------------------------------------------------------
// Evidence: a failed write is answered as a failure and leaves the note as it was
// ---------------------------------------------------------------------------

/// The note's directory read-only: the temp file cannot be made. The call fails with
/// `internal` and says why; the note is unchanged; the log line written before the note
/// is an abandoned write (contract 5.2), which the index ignores; after the fault is
/// restored the next write lands and is found.
#[test]
fn a_read_only_note_directory_fails_the_write_and_leaves_the_note() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let dir = note_path(&t).parent().unwrap().to_path_buf();

    set_mode(&dir, 0o555);
    let failed = append(&t, &mut ctx, "bravo yak");
    set_mode(&dir, 0o755);

    let error = failed.unwrap_err();
    assert_eq!(error.code(), "internal");
    assert!(
        error.to_string().contains("Permission denied"),
        "the cause is named: {error}"
    );
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    assert!(temp_files(&vault_dir(&t)).is_empty());
    assert_eq!(log_entries(&t).len(), 2, "the entry and the abandoned one");

    append(&t, &mut ctx, "charlie wombat").unwrap();
    let (ok, report) = sync(&t);
    assert!(ok, "{report}");
    let mut reader = session(&t, "test-agent", false);
    assert_eq!(
        search_hits(&mut reader, "yak"),
        0,
        "the abandoned line is not served"
    );
    assert_eq!(search_hits(&mut reader, "wombat"), 1);
}

/// The write-log month directory read-only: the log line cannot be appended, so the
/// note is never touched and the call fails.
#[test]
fn a_read_only_write_log_directory_fails_before_the_note_is_touched() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let months = vault_dir(&t).join(".exograph/writes");
    let month = std::fs::read_dir(&months)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();

    // A new session, so that it opens a new log file in the read-only directory.
    let mut other = session(&t, "test-agent", false);
    set_mode(&month, 0o555);
    let failed = append(&t, &mut other, "bravo yak");
    set_mode(&month, 0o755);

    assert_eq!(failed.unwrap_err().code(), "internal");
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    assert_eq!(log_entries(&t).len(), 1);
    append(&t, &mut other, "charlie wombat").unwrap();
}

/// The session's own log file read-only after its first write: the second write fails
/// and the note keeps the first write only.
#[test]
fn a_read_only_session_log_file_fails_the_next_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let months = vault_dir(&t).join(".exograph/writes");
    let month = std::fs::read_dir(&months)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let file = std::fs::read_dir(&month)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();

    set_mode(&file, 0o444);
    let failed = append(&t, &mut ctx, "bravo yak");
    set_mode(&file, 0o600);

    assert_eq!(failed.unwrap_err().code(), "internal");
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    append(&t, &mut ctx, "charlie wombat").unwrap();
}

/// A new author while the authors directory is read-only: the record cannot be
/// written, so neither the log nor the note is.
#[test]
fn a_new_author_without_a_writable_authors_directory_writes_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let authors = vault_dir(&t).join(".exograph/authors");

    let mut tbot = session(&t, "tbot", false);
    set_mode(&authors, 0o555);
    let failed = append(&t, &mut tbot, "bravo yak");
    set_mode(&authors, 0o755);

    assert_eq!(failed.unwrap_err().code(), "internal");
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    assert_eq!(log_entries(&t).len(), 1);
    assert_eq!(std::fs::read_dir(&authors).unwrap().count(), 1);
    assert!(temp_files(&vault_dir(&t)).is_empty());
    append(&t, &mut tbot, "charlie wombat").unwrap();
}

/// `.exograph` replaced by a regular file: refused with a message that names it, and
/// nothing is written. With the directory back, the next write lands.
#[test]
fn a_dot_exograph_that_is_a_file_refuses_the_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let dot = vault_dir(&t).join(".exograph");
    let aside = tmp.path().join("dot-exograph-aside");

    std::fs::rename(&dot, &aside).unwrap();
    std::fs::write(&dot, "x\n").unwrap();
    let failed = append(&t, &mut ctx, "bravo yak");
    std::fs::remove_file(&dot).unwrap();
    std::fs::rename(&aside, &dot).unwrap();

    let error = failed.unwrap_err();
    assert_eq!(error.code(), "refused");
    assert!(error.to_string().contains("not a directory"), "{error}");
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    append(&t, &mut ctx, "charlie wombat").unwrap();
    assert_eq!(log_entries(&t).len(), 2);
}

/// The root's write lock cannot be opened: the call fails before reading the note.
#[test]
fn an_unopenable_write_lock_fails_the_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let before = std::fs::read(note_path(&t)).unwrap();
    let lock = t.root.dir().join(".lock");

    set_mode(&lock, 0o444);
    let failed = append(&t, &mut ctx, "bravo yak");
    set_mode(&lock, 0o644);

    let error = failed.unwrap_err();
    assert_eq!(error.code(), "internal");
    assert!(error.to_string().contains("Permission denied"), "{error}");
    assert_eq!(std::fs::read(note_path(&t)).unwrap(), before);
    assert_eq!(log_entries(&t).len(), 1);
    append(&t, &mut ctx, "charlie wombat").unwrap();
}

/// A first write to a vault whose kind directory is read-only: `git init` cannot make
/// the vault, the call fails, and no half-made vault is left for the next write.
#[test]
fn a_new_vault_that_cannot_be_made_is_not_left_half_made() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    let team = t.root.vaults_dir().join("team");
    std::fs::create_dir_all(&team).unwrap();

    set_mode(&team, 0o555);
    let failed = call_tool(
        &mut ctx,
        "note_append",
        &json!({"vault": "team/platform", "note": "t.md", "title": "T",
                "observations": [obs("bravo yak")]}),
    );
    set_mode(&team, 0o755);

    assert_eq!(failed.unwrap_err().code(), "internal");
    assert!(!team.join("platform").exists());
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"vault": "team/platform", "note": "t.md", "title": "T",
                "observations": [obs("charlie wombat")]}),
    )
    .unwrap();
    assert!(team.join("platform/.git").is_dir());
}

/// `credential issue` when `credentials` is a regular file: it fails and prints no
/// token, so no token exists that the root does not hold.
#[test]
fn a_credential_that_cannot_be_stored_is_not_printed() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_str().unwrap().to_string();
    std::fs::write(t.root.dir().join("credentials"), "x\n").unwrap();

    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        &root,
        "--as",
        "agent:test-agent",
        "--for",
        "person:alex",
    ]);
    assert!(!out.status.success());
    assert!(!String::from_utf8_lossy(&out.stdout).contains("exg_"));
    assert!(String::from_utf8_lossy(&out.stderr).contains("Not a directory"));
}

/// `credential revoke` that cannot write the revoked file (its temp path is taken by a
/// directory): it fails, and the credential is still listed as live, so the owner knows
/// the revocation did not happen.
#[test]
fn a_revocation_that_cannot_be_stored_fails_and_says_so() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root = t.root.dir().to_str().unwrap().to_string();
    let issued = exograph(&[
        "credential",
        "issue",
        "--root",
        &root,
        "--as",
        "agent:test-agent",
        "--for",
        "person:alex",
    ]);
    assert!(issued.status.success());
    let issued: Value = serde_json::from_slice(&issued.stdout).unwrap();
    let id = issued["id"].as_str().unwrap().to_string();
    let blocker = t.root.dir().join(format!("credentials/.{id}.json.tmp"));
    std::fs::create_dir(&blocker).unwrap();

    let out = exograph(&["credential", "revoke", "--root", &root, &id]);
    std::fs::remove_dir(&blocker).unwrap();

    assert!(!out.status.success());
    let listed = exograph(&["credential", "list", "--root", &root]);
    let listed: Value = serde_json::from_slice(&listed.stdout).unwrap();
    assert_eq!(listed[0]["state"], "live");
    let again = exograph(&["credential", "revoke", "--root", &root, &id]);
    assert!(again.status.success());
}

/// `sync` with the shard of a repository read-only: the report says `ok: false` and
/// names the database error, and the exit status is 1.
#[test]
fn a_sync_that_cannot_write_a_shard_reports_it() {
    let tmp = tempfile::tempdir().unwrap();
    let mut up = exograph::git::testkit::TestRepo::init(tmp.path().join("up"));
    up.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    up.commit("one");
    let t = TestRoot::new(tmp.path().join("root"), &[("example.test/acme/up", &up)]);
    let root = t.root.dir().to_str().unwrap().to_string();
    assert!(exograph(&["sync", "--root", &root]).status.success());
    up.write("src/lib.rs", "pub fn price() -> u32 { 2 }\n");
    up.commit("two");
    let shard = t
        .root
        .dir()
        .join("index/shards/example.test/acme/up-v1.sqlite");

    set_mode(&shard, 0o444);
    let out = exograph(&["sync", "--root", &root]);
    set_mode(&shard, 0o600);

    assert!(!out.status.success());
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["ok"], false);
    assert!(
        report["repos"][0]["error"]
            .as_str()
            .is_some_and(|e| e.contains("readonly")),
        "{report}"
    );
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

/// P0-12b-1. A write that fails after its log line is written leaves an abandoned
/// entry (contract 5.2). When another session's write to the same note lands in the
/// same second, the index orders the two entries by session id, a random string, and
/// when the abandoned one sorts later it takes the real write for a retry that "never
/// landed": the real write's row and read-set are dropped and its line is served
/// without its `write_id`, as if written by hand. Rebuilding the index from the log
/// gives the same answer.
///
/// The session ids are random, so the test repeats the scenario until the abandoned
/// session sorts after the other one within the same second (about half the attempts),
/// then asserts that the landed write keeps its id.
#[test]
fn a_failed_write_does_not_erase_a_landed_write_from_the_index() {
    for _attempt in 0..40 {
        let tmp = tempfile::tempdir().unwrap();
        let t = root_in(tmp.path());
        let mut first = session(&t, "test-agent", false);
        create(&t, &mut first);
        let dir = note_path(&t).parent().unwrap().to_path_buf();

        // The failed write: the note's directory is read-only.
        let mut failing = session(&t, "test-agent", false);
        set_mode(&dir, 0o555);
        let failed = append(&t, &mut failing, "bravo yak");
        set_mode(&dir, 0o755);
        assert_eq!(failed.unwrap_err().code(), "internal");

        // Another author's write, which lands.
        let mut tbot = session(&t, "tbot", false);
        let landed = append(&t, &mut tbot, "charlie wombat").unwrap();
        let landed_id = landed["write_id"].as_str().unwrap().to_string();

        let entries = log_entries(&t);
        let abandoned = entries
            .iter()
            .find(|e| e["lines"][0].as_str().unwrap().contains("bravo yak"))
            .unwrap();
        let real = entries.iter().find(|e| e["id"] == landed_id).unwrap();
        if abandoned["time"] != real["time"] {
            continue;
        }
        let abandoned_sorts_later =
            abandoned["session"].as_str().unwrap() > real["session"].as_str().unwrap();

        let (ok, report) = sync(&t);
        assert!(ok, "{report}");
        let mut reader = session(&t, "test-agent", false);
        let line = served_line(&mut reader, "agent:tbot");
        if !abandoned_sorts_later {
            // The control: the same scenario with the session ids the other way round
            // keeps the landed write's id.
            assert_eq!(line["write_id"].as_str(), Some(landed_id.as_str()));
            continue;
        }
        assert_eq!(
            line["write_id"].as_str(),
            Some(landed_id.as_str()),
            "the landed write {landed_id} was taken for a retry of the abandoned entry {}, \
             whose session sorts after it in the same second: {line}",
            abandoned["id"]
        );
        return;
    }
    panic!("in 40 attempts the abandoned session never sorted after the other in one second");
}

/// P0-12b-2, through the tool path. The catalog read-only while a lease holder writes:
/// the write lands, so success is the true answer, but the failed index pass leaves the
/// catalog's `-wal` or `-shm` file read-only. After the owner restores the catalog's
/// mode, the next write and every search still miss the new lines, and nothing in the
/// answers says so.
#[test]
#[ignore = "audit P0 finding P0-12b-2: after a read-only catalog is restored, new lines stay unsearchable"]
fn a_landed_write_becomes_searchable_once_a_read_only_catalog_is_restored() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", true);
    create(&t, &mut ctx);
    assert_eq!(search_hits(&mut ctx, "zebra"), 1);
    let catalog = t.root.dir().join("index/catalog-v1.sqlite");

    set_mode(&catalog, 0o444);
    let landed = append(&t, &mut ctx, "bravo yak");
    set_mode(&catalog, 0o600);

    landed.unwrap();
    let text = std::fs::read_to_string(note_path(&t)).unwrap();
    assert!(text.contains("bravo yak"));
    append(&t, &mut ctx, "charlie wombat").unwrap();
    assert_eq!(
        search_hits(&mut ctx, "wombat"),
        1,
        "the next write is not indexed"
    );
    assert_eq!(
        search_hits(&mut ctx, "yak"),
        1,
        "the landed write is not indexed"
    );
}

/// P0-12b-2. A `sync` that runs while the catalog is read-only fails and says so. But
/// SQLite creates the catalog's `-shm` file with the catalog's mode, read-only, and
/// nothing repairs it: once the owner restores the catalog's mode, every later sync
/// still fails with "attempt to write a readonly database", naming no file, until the
/// index is deleted by hand.
#[test]
#[ignore = "audit P0 finding P0-12b-2: after a read-only catalog is restored, sync keeps failing until the index is deleted by hand"]
fn a_sync_recovers_once_a_read_only_catalog_is_restored() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let mut ctx = session(&t, "test-agent", false);
    create(&t, &mut ctx);
    let (ok, report) = sync(&t);
    assert!(ok, "{report}");
    let catalog = t.root.dir().join("index/catalog-v1.sqlite");
    assert!(
        !t.root.dir().join("index/catalog-v1.sqlite-shm").exists(),
        "a closed catalog leaves no shared-memory file"
    );

    set_mode(&catalog, 0o444);
    let (ok, report) = sync(&t);
    set_mode(&catalog, 0o600);
    assert!(!ok, "a sync under the fault reports it: {report}");

    append(&t, &mut ctx, "bravo yak").unwrap();
    let (ok, report) = sync(&t);
    assert!(ok, "the fault is gone, but the sync still fails: {report}");
    let mut reader = session(&t, "test-agent", false);
    assert_eq!(search_hits(&mut reader, "yak"), 1);
}
