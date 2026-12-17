//! Audit P0, check 0.5 run B (tag 05b), on commit 82c8c3f: crash safety of vault writes
//! and failure injection on the write path.
//!
//! The pass criterion of the check is "one write function; a crash leaves the old or the
//! new content, never a part; the durability point is documented". The kills themselves
//! are in `docs/audits/reproducers/2026-12-p0/05b-1.sh` (SIGKILL of a writer at swept
//! delays), `05b-2.sh` (each step made to fail without a kill), `05b-3.sh` (the
//! hosted server killed around its commit), `05b-4.sh` (P0-05b-3 through a vault's
//! git) and `05b-5.sh` (the kill that leaves a vault without `.git`, P0-05b-1). Each
//! takes the binary's path. This file holds what a test can do: every
//! case goes through the tool call path (`exograph::mcp::call_tool`) or the built
//! binary, against file-system state a vault can be in.
//!
//! - The tests that are not ignored are hostile cases the code handles correctly. They
//!   pass, and are evidence for the check.
//! - A test marked `#[ignore = "audit P0 finding <id>: ..."]` asserts the correct
//!   behaviour and fails on this commit: it is the reproducer of that finding.
//! - A test marked `#[ignore = "audit P0 evidence, slow: ..."]` passes and is only slow.
//!
//! Run the passing cases, then the findings and the slow evidence:
//!
//! ```text
//! cargo test --locked --test audit_p0_05b
//! cargo test --locked --test audit_p0_05b -- --ignored
//! ```
#![cfg(unix)]

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::util::note_checksum;
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";
const NOTE: &str = "projects/p.md";

/// A root whose person is alex; a write by alex's agent goes to `person/alex`.
fn root_of(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG).in_vault("person/alex")
}

/// A session of `agent:claude-code` acting for `person:alex` that holds the indexer
/// lease, so every write is indexed before its call returns.
fn holder(t: &TestRoot) -> Ctx {
    drop(wait_for_lease(&t.root));
    testkit::open(t.root.clone(), Some("claude-code".to_string()), true).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

fn vault_dir(t: &TestRoot) -> PathBuf {
    t.vault().vault_dir()
}

/// Creates `note` through the tool, with one line.
fn create(ctx: &mut Ctx, note: &str) -> exograph::error::Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": format!("T {note}"), "observations": [observation("seed line")]}),
    )
}

/// Appends one line holding `text` to `note`, with the checksum of the file as it is.
fn append(t: &TestRoot, ctx: &mut Ctx, note: &str, text: &str) -> exograph::error::Result<Value> {
    let current = std::fs::read(vault_dir(t).join(note)).unwrap();
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "expected_checksum": note_checksum(&current),
                "observations": [observation(text)]}),
    )
}

/// The notes in which `search` finds `word`.
fn found_in(ctx: &mut Ctx, word: &str) -> Vec<String> {
    let answer = call_tool(ctx, "search", &json!({"query": word, "scope": ["notes"]})).unwrap();
    answer["hits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|hit| hit["loc"]["note"].as_str().unwrap_or("?").to_string())
        .collect()
}

/// Everything in the write log of the vault, as text.
fn log_text(t: &TestRoot) -> String {
    let mut text = String::new();
    let Ok(months) = std::fs::read_dir(t.vault().writes_dir()) else {
        return text;
    };
    for month in months.flatten() {
        let Ok(files) = std::fs::read_dir(month.path()) else {
            continue;
        };
        for file in files.flatten() {
            text.push_str(&std::fs::read_to_string(file.path()).unwrap_or_default());
        }
    }
    text
}

/// The names in `dir`, sorted.
fn names(dir: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    names
}

/// Sets the mode of a path and puts the old one back when dropped, so that the
/// temporary directory of a failed test can still be removed.
struct Mode {
    path: PathBuf,
    old: u32,
}

impl Mode {
    fn set(path: &Path, mode: u32) -> Mode {
        let old = std::fs::metadata(path).unwrap().permissions().mode();
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
        Mode {
            path: path.to_path_buf(),
            old,
        }
    }
}

impl Drop for Mode {
    fn drop(&mut self) {
        let _ = std::fs::set_permissions(&self.path, std::fs::Permissions::from_mode(self.old));
    }
}

/// False when the process may write into a read-only directory (it runs as root): the
/// permission cases say nothing then, and return early.
fn modes_are_enforced(dir: &Path) -> bool {
    let probe = dir.join("probe");
    std::fs::create_dir(&probe).unwrap();
    let _locked = Mode::set(&probe, 0o555);
    let enforced = std::fs::write(probe.join("x"), "x").is_err();
    if !enforced {
        eprintln!("skipped: this user writes into read-only directories");
    }
    enforced
}

// ---------------------------------------------------------------------------
// Each step made to fail: the caller is told, and the note is the old one
// ---------------------------------------------------------------------------

/// The temporary file cannot be created. The call fails, the note is byte for byte the
/// old one, nothing is left beside it, and the log line that was already written is an
/// abandoned write: the index does not show its line. The same call then lands.
#[test]
fn a_read_only_note_directory_fails_the_call_and_keeps_the_note() {
    let tmp = tempfile::tempdir().unwrap();
    if !modes_are_enforced(tmp.path()) {
        return;
    }
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let dir = vault_dir(&t).join("projects");
    let before = std::fs::read(dir.join("p.md")).unwrap();

    let locked = Mode::set(&dir, 0o555);
    let failed = append(&t, &mut ctx, NOTE, "zebrafinch never landed").unwrap_err();
    drop(locked);
    assert_eq!(failed.code(), "internal", "{failed}");
    assert_eq!(std::fs::read(dir.join("p.md")).unwrap(), before);
    assert_eq!(names(&dir), ["p.md"], "nothing is left beside the note");
    assert!(
        log_text(&t).contains("zebrafinch"),
        "the log line was written first"
    );

    // The index ignores the abandoned entry.
    create(&mut ctx, "projects/other.md").unwrap();
    assert!(found_in(&mut ctx, "zebrafinch").is_empty());

    // The same lines again: the write lands once.
    append(&t, &mut ctx, NOTE, "zebrafinch never landed").unwrap();
    let after = String::from_utf8(std::fs::read(dir.join("p.md")).unwrap()).unwrap();
    assert!(after.starts_with(std::str::from_utf8(&before).unwrap()));
    assert_eq!(after.matches("zebrafinch").count(), 1);
    assert!(after.ends_with('\n'));
    assert_eq!(found_in(&mut ctx, "zebrafinch"), [NOTE]);
}

/// A read-only note file does not stop a write: the file is replaced by renaming, which
/// asks the directory, not the file. The caller is told success and the note did
/// change, so the answer and the disk agree. The new file is owner-only (0600).
#[test]
fn a_read_only_note_file_is_replaced_and_the_caller_is_told_so() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let path = vault_dir(&t).join(NOTE);
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o444)).unwrap();

    let answer = append(&t, &mut ctx, NOTE, "quokka landed").unwrap();
    let after = std::fs::read(&path).unwrap();
    assert!(String::from_utf8_lossy(&after).contains("quokka landed"));
    assert_eq!(answer["checksum"], note_checksum(&after));
    assert_eq!(
        std::fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
}

/// The write log cannot be appended to. The call fails before the note is touched.
#[test]
fn a_read_only_log_directory_fails_the_call_before_the_note_changes() {
    let tmp = tempfile::tempdir().unwrap();
    if !modes_are_enforced(tmp.path()) {
        return;
    }
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let path = vault_dir(&t).join(NOTE);
    let before = std::fs::read(&path).unwrap();
    let month = std::fs::read_dir(t.vault().writes_dir())
        .unwrap()
        .flatten()
        .next()
        .unwrap()
        .path();

    // `ctx` appends to the file of its own session, which exists: a second session
    // needs a new file in the month's directory.
    let mut other = testkit::open(t.root.clone(), Some("claude-code".to_string()), false).unwrap();
    let locked = Mode::set(&month, 0o555);
    let failed = append(&t, &mut other, NOTE, "axolotl never landed").unwrap_err();
    drop(locked);
    assert_eq!(failed.code(), "internal", "{failed}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert!(!log_text(&t).contains("axolotl"));
    assert_eq!(names(path.parent().unwrap()), ["p.md"]);
}

/// A file where `.exograph` belongs, or where the month's log directory belongs: the
/// write is refused and nothing is written.
#[test]
fn a_file_where_a_directory_of_the_vault_belongs_refuses_the_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let path = vault_dir(&t).join(NOTE);
    let before = std::fs::read(&path).unwrap();

    let month = std::fs::read_dir(t.vault().writes_dir())
        .unwrap()
        .flatten()
        .next()
        .unwrap()
        .path();
    let kept = tmp.path().join("month");
    std::fs::rename(&month, &kept).unwrap();
    std::fs::write(&month, "not a directory\n").unwrap();
    let failed = append(&t, &mut ctx, NOTE, "narwhal never landed").unwrap_err();
    assert_eq!(failed.code(), "refused", "{failed}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
    std::fs::remove_file(&month).unwrap();
    std::fs::rename(&kept, &month).unwrap();

    let internal = vault_dir(&t).join(".exograph");
    let kept = tmp.path().join("exograph");
    std::fs::rename(&internal, &kept).unwrap();
    std::fs::write(&internal, "not a directory\n").unwrap();
    let failed = append(&t, &mut ctx, NOTE, "narwhal never landed").unwrap_err();
    assert_eq!(failed.code(), "refused", "{failed}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert_eq!(
        std::fs::read_to_string(&internal).unwrap(),
        "not a directory\n"
    );
    assert_eq!(names(path.parent().unwrap()), ["p.md"]);
}

/// The lock of the root cannot be opened (a directory is in its place). The call fails
/// and nothing is written: no log line, no change to the note.
#[test]
fn a_lock_that_cannot_be_opened_fails_the_call_and_writes_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let path = vault_dir(&t).join(NOTE);
    let before = std::fs::read(&path).unwrap();
    let lock = t.root.write_lock_path();
    std::fs::remove_file(&lock).unwrap();
    std::fs::create_dir(&lock).unwrap();

    let failed = append(&t, &mut ctx, NOTE, "pangolin never landed").unwrap_err();
    assert_eq!(failed.code(), "internal", "{failed}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert!(!log_text(&t).contains("pangolin"));
    assert!(lock.is_dir(), "the directory is left as it was");
}

/// The index cannot be written after the note landed (its directory is read-only). The
/// write is not undone and not failed: the caller is told success and the line is in
/// the note. The index follows once it can be written again.
#[test]
fn an_index_that_cannot_be_written_neither_fails_nor_undoes_the_write() {
    let tmp = tempfile::tempdir().unwrap();
    if !modes_are_enforced(tmp.path()) {
        return;
    }
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let path = vault_dir(&t).join(NOTE);
    let index = t.root.dir().join("index");

    let locked = Mode::set(&index, 0o555);
    for file in std::fs::read_dir(&index).unwrap().flatten() {
        let _ = std::fs::set_permissions(file.path(), std::fs::Permissions::from_mode(0o444));
    }
    let answer = append(&t, &mut ctx, NOTE, "manatee landed").unwrap();
    // While it cannot be written the index does not show the line: a search finds
    // nothing, or fails because the database cannot be opened for its own bookkeeping.
    let shown = call_tool(
        &mut ctx,
        "search",
        &json!({"query": "manatee", "scope": ["notes"]}),
    );
    assert!(
        shown
            .as_ref()
            .map_or(true, |a| a["hits"].as_array().is_some_and(Vec::is_empty)),
        "the index was written all the same, so the case injected nothing: {shown:?}"
    );
    for file in std::fs::read_dir(&index).unwrap().flatten() {
        let _ = std::fs::set_permissions(file.path(), std::fs::Permissions::from_mode(0o600));
    }
    drop(locked);
    let after = std::fs::read(&path).unwrap();
    assert!(String::from_utf8_lossy(&after).contains("manatee landed"));
    assert_eq!(answer["checksum"], note_checksum(&after));

    // The next write indexes the vault, the earlier line included.
    create(&mut ctx, "projects/other.md").unwrap();
    assert_eq!(found_in(&mut ctx, "manatee"), [NOTE]);
}

// ---------------------------------------------------------------------------
// What a killed writer leaves behind
// ---------------------------------------------------------------------------

/// A writer killed between creating its temporary file and renaming it leaves
/// `.<note>.<session>-<random>.tmp` beside the note (seen 05b-1.sh). The file holds the
/// lines that never landed. It is not taken for a note: search does not find its text.
/// The next write to the note removes it, and the note is the old content plus the new
/// line.
#[test]
fn a_stale_temporary_file_is_not_a_note_and_the_next_write_removes_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let dir = vault_dir(&t).join("projects");
    let before = std::fs::read_to_string(dir.join("p.md")).unwrap();
    let stale = dir.join(".p.md.0123456789ab-0123456789abcdef.tmp");
    std::fs::write(
        &stale,
        format!(
            "{before}- [fact] wolverine never landed #stated (unsourced - owner fiat, agent)\n"
        ),
    )
    .unwrap();

    // A write to another note runs the indexer over the vault.
    create(&mut ctx, "projects/other.md").unwrap();
    assert!(stale.exists(), "a write to another note leaves it");
    assert!(found_in(&mut ctx, "wolverine").is_empty());
    assert!(found_in(&mut ctx, "seed").contains(&NOTE.to_string()));

    append(&t, &mut ctx, NOTE, "ocelot landed").unwrap();
    assert!(!stale.exists());
    assert_eq!(names(&dir), ["other.md", "p.md"]);
    let after = std::fs::read_to_string(dir.join("p.md")).unwrap();
    assert!(after.starts_with(&before));
    assert_eq!(after[before.len()..].lines().count(), 1);
    assert!(after.contains("ocelot landed") && !after.contains("wolverine"));
}

/// A symbolic link at a temporary name is removed as a stale file. What it points at,
/// outside the vault, is not touched.
#[test]
fn a_link_at_a_temporary_name_is_removed_and_its_target_is_kept() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let outside = tmp.path().join("outside.txt");
    std::fs::write(&outside, "keep").unwrap();
    let link = vault_dir(&t).join("projects/.p.md.0123456789ab-0123456789abcdef.tmp");
    std::os::unix::fs::symlink(&outside, &link).unwrap();

    append(&t, &mut ctx, NOTE, "tapir landed").unwrap();
    assert_eq!(std::fs::read_to_string(&outside).unwrap(), "keep");
    assert!(std::fs::symlink_metadata(&link).is_err());
}

/// One call writes one note: the tool takes a single `note`, and a list of notes is an
/// unknown key. So there is no call that can be killed between two notes.
#[test]
fn one_call_names_one_note() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    let refused = call_tool(
        &mut ctx,
        "note_append",
        &json!({"notes": ["a.md", "b.md"], "title": "T", "observations": [observation("x")]}),
    )
    .unwrap_err();
    assert_eq!(refused.code(), "invalid_argument", "{refused}");
    let refused = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": ["a.md", "b.md"], "title": "T", "observations": [observation("x")]}),
    )
    .unwrap_err();
    assert_eq!(refused.code(), "invalid_argument", "{refused}");
    assert!(names(&vault_dir(&t)).is_empty());
}

// ---------------------------------------------------------------------------
// Findings
// ---------------------------------------------------------------------------

/// P0-05b-1. A writer killed after it made the vault's directory and before `git init`
/// made `.git` in it leaves an empty vault directory with no repository (05b-1.sh,
/// scenario C, reaches this state by SIGKILL). The next write sees that the directory
/// exists, takes it for a vault and writes into it; no write ever runs `git init`
/// again, so the vault is never a repository and hosted mode never commits it
/// (contract 7.7: a vault without its own `.git` is not committed). Correct: the write
/// makes the repository, or fails and says why.
#[test]
fn a_vault_left_without_git_by_a_killed_writer_becomes_a_repository() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    let dir = vault_dir(&t);
    // What the kill leaves: the directory, private, and nothing in it.
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let outcome = create(&mut ctx, NOTE);
    let again = outcome
        .is_ok()
        .then(|| append(&t, &mut ctx, NOTE, "second write"));
    assert!(
        dir.join(".git").is_dir() || outcome.is_err(),
        "the write answered success ({}), a second write answered {:?}, and the vault is still not a git repository",
        outcome.is_ok(),
        again.map(|r| r.is_ok())
    );
}

/// P0-05b-2. The note's directory can be written and searched but not opened (mode
/// 0300), so the flush of the directory after the rename fails. The call answers
/// `internal`, yet the note has already been replaced: the caller is told the write
/// failed and the line is in the note. Correct: a call that reports failure has left
/// the note as it was (or says that it did not).
#[test]
#[ignore = "audit P0 finding P0-05b-2: a write that fails at the directory flush has already replaced the note"]
fn a_call_that_reports_failure_has_left_the_note_as_it_was() {
    let tmp = tempfile::tempdir().unwrap();
    if !modes_are_enforced(tmp.path()) {
        return;
    }
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let dir = vault_dir(&t).join("projects");
    let before = std::fs::read(dir.join("p.md")).unwrap();

    let locked = Mode::set(&dir, 0o300);
    let outcome = append(&t, &mut ctx, NOTE, "capybara");
    drop(locked);
    let after = std::fs::read(dir.join("p.md")).unwrap();
    let said_so = outcome
        .as_ref()
        .err()
        .is_some_and(|e| e.to_string().contains("was written"));
    assert!(
        outcome.is_ok() || after == before || said_so,
        "the call failed ({}), and the note changed all the same: it now holds the line",
        outcome.unwrap_err()
    );
}

/// P0-05b-3. Before each write the server deletes every file beside the note named
/// `.<note>.<anything>.tmp`, taking it for a temporary file a killed writer left. The
/// name is the only test, so a file the server never made is deleted with the caller
/// told nothing. Correct: only the server's own temporary files are removed.
#[test]
fn a_write_keeps_the_files_it_did_not_make() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = holder(&t);
    create(&mut ctx, NOTE).unwrap();
    let dir = vault_dir(&t).join("projects");
    for name in [".p.md.draft.tmp", ".p.md.tmp"] {
        std::fs::write(dir.join(name), "the owner's own text\n").unwrap();
    }

    append(&t, &mut ctx, NOTE, "ibex landed").unwrap();
    assert_eq!(
        names(&dir),
        [".p.md.draft.tmp", ".p.md.tmp", "p.md"],
        "the write deleted files that were not its own"
    );
}

// ---------------------------------------------------------------------------
// Kills, in small: the scripts run the sweeps
// ---------------------------------------------------------------------------

/// The built binary, appending to a note, killed with SIGKILL at 120 delays from 0 to
/// 40 ms. After every kill the note is byte for byte the old content or the old content
/// plus the whole new line, and the next write succeeds at once.
#[test]
#[ignore = "audit P0 evidence, slow: 120 writers killed with SIGKILL, the note is old or new each time"]
fn a_killed_writer_leaves_the_old_note_or_the_new_one() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let root = t.root.dir().to_path_buf();
    let path = vault_dir(&t).join(NOTE);
    let call = |arguments: &Value| {
        let mut command = std::process::Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(["call", "--root"])
            .arg(&root)
            .args([
                "--as",
                "agent:claude-code",
                "--for",
                "person:alex",
                "note_append",
            ])
            .arg(arguments.to_string())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null());
        command
    };
    let seeded =
        call(&json!({"note": NOTE, "title": "P", "observations": [observation("seed line")]}))
            .status()
            .unwrap();
    assert!(seeded.success());

    let (mut old, mut new, mut left) = (0, 0, 0);
    for i in 0..120u64 {
        let before = std::fs::read(&path).unwrap();
        let word = format!("killed{i:03}");
        let mut child = call(
            &json!({"note": NOTE, "expected_checksum": note_checksum(&before),
                                     "observations": [observation(&word)]}),
        )
        .spawn()
        .unwrap();
        std::thread::sleep(std::time::Duration::from_micros(i * 40_000 / 120));
        let _ = child.kill();
        child.wait().unwrap();

        let after = std::fs::read(&path).unwrap();
        if after == before {
            old += 1;
        } else {
            let text = String::from_utf8(after.clone()).unwrap();
            let added = &text[before.len()..];
            assert!(
                after.starts_with(&before),
                "kill {i}: the old content is gone"
            );
            assert!(
                added.ends_with('\n') && added.lines().count() == 1 && added.contains(&word),
                "kill {i}: the new line is not whole: {added:?}"
            );
            new += 1;
        }
        let beside = names(path.parent().unwrap());
        left += usize::from(beside.len() > 1);

        // The next writer is not locked out, and it clears what the kill left.
        let started = std::time::Instant::now();
        let next = call(
            &json!({"note": NOTE, "expected_checksum": note_checksum(&after),
                                "observations": [observation(&format!("next{i:03}"))]}),
        )
        .status()
        .unwrap();
        assert!(next.success(), "kill {i}: the next write failed");
        assert!(started.elapsed() < std::time::Duration::from_secs(10));
        assert_eq!(names(path.parent().unwrap()), ["p.md"]);
    }
    eprintln!("120 kills: note old {old}, note new {new}, temporary file left {left}");
    assert!(
        old > 0 && new > 0,
        "the sweep missed the write: old {old}, new {new}"
    );
}
