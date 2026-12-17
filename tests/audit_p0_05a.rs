//! Audit P0, check 0.5 (durable writes), run A, on commit 82c8c3f.
//!
//! The check: every vault write is a temporary file in the same directory, `write_all`,
//! `sync_all`, a rename, and `sync_all` on the directory; a failed step fails the call;
//! git durability is decided. Everything here goes through a surface a caller or a
//! file reaches: `exograph::mcp::call_tool` on a real root, the built binary
//! (`exograph call`, `exograph serve --http` on 127.0.0.1 with a port the system
//! picks), and files placed in a vault.
//!
//! - The tests that are not ignored are hostile or awkward cases the code handles
//!   correctly. They are evidence for the parts of the check that pass, and they pass.
//! - Each ignored test is one finding of the audit. It asserts the correct behaviour,
//!   so it FAILS on commit 82c8c3f, and it is ignored so that the ordinary suite stays
//!   green. Its `#[ignore]` text names the finding.
//!
//! A flush to disk (`sync_all`) has no effect a test can see on a healthy machine: the
//! clauses about flushes rest on source listings, which the audit's evidence files
//! give as commands, not on this file.
//!
//! Run the passing evidence:  `cargo test --locked --test audit_p0_05a`
//! Run the findings:          `cargo test --locked --test audit_p0_05a -- --ignored`

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::util::note_checksum;
use serde_json::{Value, json};

const CONFIG: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n";

/// A root whose one person is alex. Its vault is `person/alex`, a plain directory,
/// where a write by alex's agent goes when it names no vault.
fn root_of(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG).in_vault("person/alex")
}

/// A session of `agent:claude-code` acting for `person:alex` that does not index: a
/// write is the log line and the note, and nothing else.
fn writer(t: &TestRoot) -> Ctx {
    testkit::open(t.root.clone(), Some("claude-code".to_string()), false).unwrap()
}

/// The same caller, holding the indexer lease: every write is indexed before it
/// returns, so `read` shows what the index knows of each line.
fn indexer(t: &TestRoot) -> Ctx {
    drop(wait_for_lease(&t.root));
    testkit::open(t.root.clone(), Some("claude-code".to_string()), true).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the audit"})
}

/// Creates `note` with one line.
fn create(ctx: &mut Ctx, note: &str, text: &str) -> exograph::error::Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": format!("T {note}"), "observations": [observation(text)]}),
    )
}

/// Appends one line to `note`, which exists and has `checksum`.
fn append(ctx: &mut Ctx, note: &str, checksum: &str, text: &str) -> exograph::error::Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "expected_checksum": checksum, "observations": [observation(text)]}),
    )
}

fn checksum_of(path: &Path) -> String {
    note_checksum(&std::fs::read(path).unwrap())
}

/// The names in `dir`, sorted.
fn names_in(dir: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    names
}

/// A note of about `bytes` bytes: a heading and filler paragraphs.
fn large_note(bytes: usize) -> String {
    let mut text = String::from("# Large\n\n## Notes\n\n");
    let mut n = 0;
    while text.len() < bytes {
        text.push_str(&format!(
            "Paragraph {n}: filler that makes the note large enough for a write to take a while.\n\n"
        ));
        n += 1;
    }
    text
}

fn is_lower_hex(text: &str, len: usize) -> bool {
    text.len() == len && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// True when `name` is the temporary name of a write of `note_name` by `session`:
/// `.<note name>.<session>-<16 hex digits>.tmp`.
fn is_temporary_name_of(name: &str, note_name: &str, session: &str) -> bool {
    name.strip_prefix(&format!(".{note_name}.{session}-"))
        .and_then(|rest| rest.strip_suffix(".tmp"))
        .is_some_and(|random| is_lower_hex(random, 16))
}

/// Every line of every write-log file of the vault at `vault`, with whether it is one
/// whole JSON object. The log is JSON lines (contract 5.2), so this reads it without
/// the server's own reader.
fn log_lines(vault: &Path) -> Vec<(String, Option<Value>)> {
    let mut out = Vec::new();
    let writes = vault.join(".exograph/writes");
    let Ok(months) = std::fs::read_dir(&writes) else {
        return out;
    };
    let mut files: Vec<PathBuf> = months
        .flat_map(|m| std::fs::read_dir(m.unwrap().path()).unwrap())
        .map(|f| f.unwrap().path())
        .collect();
    files.sort();
    for file in files {
        let text = String::from_utf8_lossy(&std::fs::read(&file).unwrap()).into_owned();
        for line in text.split('\n').filter(|l| !l.is_empty()) {
            out.push((line.to_string(), serde_json::from_str::<Value>(line).ok()));
        }
    }
    out
}

/// The write ids of the whole entries of the vault's log.
fn logged_ids(vault: &Path) -> Vec<String> {
    log_lines(vault)
        .into_iter()
        .filter_map(|(_, parsed)| parsed)
        .filter_map(|entry| entry.get("id").and_then(Value::as_str).map(str::to_string))
        .collect()
}

// ---------------------------------------------------------------------------
// Evidence for a pass: the note is replaced whole, through a temporary file
// ---------------------------------------------------------------------------

/// A reader that reads the note file again and again while twelve appends rewrite it
/// sees, every time, one of the thirteen whole versions: the bytes before the first
/// append or the bytes after one of them, by checksum. It never sees a part.
#[test]
fn a_reader_sees_the_old_note_or_the_new_one_never_a_part() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    t.write_note("big.md", &large_note(1 << 20));
    let path = t.vault().vault_dir().join("big.md");
    let mut whole: BTreeSet<String> = BTreeSet::new();
    let mut checksum = checksum_of(&path);
    whole.insert(checksum.clone());

    let stop = Arc::new(AtomicBool::new(false));
    let reader = {
        let (stop, path) = (stop.clone(), path.clone());
        std::thread::spawn(move || {
            let mut seen: Vec<(usize, String)> = Vec::new();
            while !stop.load(Ordering::Relaxed) {
                // The note is always there: a rename replaces it, nothing removes it.
                let bytes = std::fs::read(&path).expect("the note exists at every moment");
                seen.push((bytes.len(), note_checksum(&bytes)));
            }
            seen
        })
    };
    let mut ctx = writer(&t);
    for n in 0..12 {
        let answer = append(&mut ctx, "big.md", &checksum, &format!("line {n}")).unwrap();
        checksum = answer["checksum"].as_str().unwrap().to_string();
        whole.insert(checksum.clone());
    }
    stop.store(true, Ordering::Relaxed);
    let seen = reader.join().unwrap();

    assert_eq!(whole.len(), 13);
    assert!(!seen.is_empty(), "the reader read during the writes");
    for (len, sum) in &seen {
        assert!(
            whole.contains(sum),
            "a reader saw {len} bytes that are no whole version of the note"
        );
    }
    let versions: BTreeSet<&String> = seen.iter().map(|(_, sum)| sum).collect();
    println!(
        "{} reads during 12 appends saw {} of the 13 whole versions and nothing else",
        seen.len(),
        versions.len()
    );
    assert_eq!(names_in(path.parent().unwrap()), [".exograph", "big.md"]);
}

/// While a note is written, a watcher of its directory sees the temporary file: in the
/// note's own directory, named `.<note>.<session>-<16 random hex digits>.tmp` (hidden,
/// not `.md`, a new name for every write), and readable by its owner only. When the
/// write returns it is gone.
#[test]
fn the_temporary_file_is_beside_the_note_hidden_private_and_randomly_named() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    t.write_note("projects/big.md", &large_note(2 << 20));
    let dir = t.vault().vault_dir().join("projects");
    let path = dir.join("big.md");

    let stop = Arc::new(AtomicBool::new(false));
    let seen: Arc<Seen> = Arc::default();
    let watcher = {
        let (stop, seen, dir) = (stop.clone(), seen.clone(), dir.clone());
        std::thread::spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                let Ok(entries) = std::fs::read_dir(&dir) else {
                    continue;
                };
                for entry in entries.flatten() {
                    let name = entry.file_name().to_string_lossy().into_owned();
                    if name != "big.md" {
                        let mode = entry.metadata().ok().and_then(|m| mode_of(&m));
                        seen.lock().unwrap().insert((name, mode));
                    }
                }
            }
        })
    };
    let mut ctx = writer(&t);
    let session = ctx.session.clone();
    let mut checksum = checksum_of(&path);
    let mut writes = 0;
    // Until the watcher has caught two writes in the act; far more tries than it needs.
    while writes < 200 && names_of(&seen).len() < 2 {
        let answer = append(
            &mut ctx,
            "projects/big.md",
            &checksum,
            &format!("line {writes}"),
        );
        checksum = answer.unwrap()["checksum"].as_str().unwrap().to_string();
        writes += 1;
    }
    stop.store(true, Ordering::Relaxed);
    watcher.join().unwrap();

    let names = names_of(&seen);
    println!("{writes} writes; the watcher saw {names:?}");
    assert!(
        names.len() >= 2,
        "the watcher saw the temporary file of fewer than two of {writes} writes: {names:?}"
    );
    for name in &names {
        assert!(
            is_temporary_name_of(name, "big.md", &session),
            "{name:?} is not .big.md.{session}-<16 hex digits>.tmp"
        );
    }
    for (name, mode) in seen.lock().unwrap().iter() {
        if let Some(mode) = mode {
            assert_eq!(mode & 0o777, 0o600, "{name} is open to others");
        }
    }
    // Nothing is left behind, in the note's directory or anywhere else in the vault.
    assert_eq!(names_in(&dir), ["big.md"]);
    assert_eq!(names_in(&t.vault().vault_dir()), [".exograph", "projects"]);
}

/// What the watcher saw beside the note: each name, with its mode where there is one.
type Seen = Mutex<BTreeSet<(String, Option<u32>)>>;

fn names_of(seen: &Seen) -> BTreeSet<String> {
    seen.lock()
        .unwrap()
        .iter()
        .map(|(n, _)| n.clone())
        .collect()
}

#[cfg(unix)]
fn mode_of(meta: &std::fs::Metadata) -> Option<u32> {
    Some(std::os::unix::fs::PermissionsExt::mode(&meta.permissions()))
}

#[cfg(not(unix))]
fn mode_of(_: &std::fs::Metadata) -> Option<u32> {
    None
}

/// An append does not write into the note's file. It makes a new file and renames it
/// over the note: the note is another file afterwards, and a second name for the old
/// file (a hard link made before the write) still holds the old bytes, every one.
#[cfg(unix)]
#[test]
fn an_append_replaces_the_note_file_and_leaves_the_old_bytes_whole() {
    use std::os::unix::fs::MetadataExt;
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = writer(&t);
    create(&mut ctx, "a.md", "first").unwrap();
    let path = t.vault().vault_dir().join("a.md");
    let before = std::fs::read(&path).unwrap();
    let old_file = tmp.path().join("the-old-file");
    std::fs::hard_link(&path, &old_file).unwrap();
    let inode = std::fs::metadata(&path).unwrap().ino();

    append(&mut ctx, "a.md", &note_checksum(&before), "second").unwrap();

    let after = std::fs::read(&path).unwrap();
    assert!(after.len() > before.len());
    assert!(String::from_utf8_lossy(&after).contains("second"));
    assert_ne!(std::fs::metadata(&path).unwrap().ino(), inode);
    assert_eq!(std::fs::metadata(&old_file).unwrap().ino(), inode);
    assert_eq!(std::fs::read(&old_file).unwrap(), before);
}

/// A write whose temporary file cannot be created (the note's directory does not allow
/// it) is an error to the caller, not a success: the note keeps its bytes, nothing is
/// left in the directory, and the same call succeeds once the directory allows it.
#[cfg(unix)]
#[test]
fn a_write_that_cannot_make_its_temporary_file_fails_and_changes_nothing() {
    use std::os::unix::fs::PermissionsExt;
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = writer(&t);
    create(&mut ctx, "projects/p.md", "first").unwrap();
    let dir = t.vault().vault_dir().join("projects");
    let path = dir.join("p.md");
    let before = std::fs::read(&path).unwrap();

    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o500)).unwrap();
    if std::fs::write(dir.join("probe"), b"x").is_ok() {
        // Run by a user no directory mode stops (root): the case cannot be made.
        std::fs::remove_file(dir.join("probe")).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        return;
    }
    let failed = append(&mut ctx, "projects/p.md", &note_checksum(&before), "second");
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let error = failed.expect_err("a write that could not be made must not report success");
    assert_eq!(error.code(), "internal", "{error}");
    assert_eq!(std::fs::read(&path).unwrap(), before);
    assert_eq!(names_in(&dir), ["p.md"]);

    let retried = append(&mut ctx, "projects/p.md", &note_checksum(&before), "second").unwrap();
    assert_eq!(retried["checksum"], checksum_of(&path));
    assert_eq!(names_in(&dir), ["p.md"]);
}

/// A write that cannot write its log line writes no note either: the log comes first.
#[test]
fn a_write_that_fails_at_the_log_writes_no_note() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let vault = t.vault().vault_dir();
    std::fs::create_dir_all(vault.join(".exograph")).unwrap();
    std::fs::write(vault.join(".exograph/writes"), "not a directory\n").unwrap();
    let mut ctx = writer(&t);

    let failed = create(&mut ctx, "a.md", "first");
    assert!(failed.is_err(), "{failed:?}");
    assert!(!vault.join("a.md").exists());
    let names = names_in(&vault);
    assert_eq!(names, [".exograph"], "{names:?}");
}

/// A file as a write killed between creating its temporary file and renaming it leaves
/// (the name the watcher test saw, holding the start of a note) is not a note: `read`
/// does not serve it. The next write to that note removes it.
#[test]
fn a_leftover_temporary_file_is_not_a_note_and_the_next_write_to_the_note_removes_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = indexer(&t);
    create(&mut ctx, "a.md", "first").unwrap();
    let vault = t.vault().vault_dir();
    let leftover = ".a.md.0123456789ab-0123456789abcdef.tmp";
    std::fs::write(
        vault.join(leftover),
        "# T a.md\n\n## Observations\n\n- [fact] zebrafi",
    )
    .unwrap();

    let served = call_tool(&mut ctx, "read", &json!({"note": leftover}));
    assert!(served.is_err(), "{served:?}");
    let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
    assert_eq!(status["vault"]["notes"], 1, "{status}");

    let checksum = checksum_of(&vault.join("a.md"));
    append(&mut ctx, "a.md", &checksum, "second").unwrap();
    assert_eq!(names_in(&vault), [".exograph", "a.md"]);
    let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
    assert_eq!(status["vault"]["notes"], 1, "{status}");
}

/// A symbolic link planted at a leftover temporary name is removed by the next write,
/// as a link: the file it points at, outside the vault, is neither written nor removed.
#[cfg(unix)]
#[test]
fn a_link_at_a_leftover_name_is_removed_and_never_followed() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = writer(&t);
    create(&mut ctx, "a.md", "first").unwrap();
    let vault = t.vault().vault_dir();
    let outside = tmp.path().join("outside.txt");
    std::fs::write(&outside, "keep").unwrap();
    let planted = vault.join(".a.md.0123456789ab-0123456789abcdef.tmp");
    std::os::unix::fs::symlink(&outside, &planted).unwrap();

    let checksum = checksum_of(&vault.join("a.md"));
    append(&mut ctx, "a.md", &checksum, "second").unwrap();

    assert_eq!(std::fs::read(&outside).unwrap(), b"keep");
    assert!(
        std::fs::symlink_metadata(&planted).is_err(),
        "the link is gone"
    );
    assert_eq!(names_in(&vault), [".exograph", "a.md"]);
}

/// In local mode the server creates a vault with `git init` and commits nothing
/// (contract 7.7): after two writes the vault's git has no commit, and the note, the
/// author record and the log are files in the working tree.
#[test]
fn a_local_write_creates_the_vault_with_git_and_commits_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    // Only `vaults/org` exists: `person/alex` is made by the first write.
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
    let vault = t.root.dir().join("vaults/person/alex");
    assert!(!vault.exists());
    let mut ctx = writer(&t);
    let made = create(&mut ctx, "a.md", "first").unwrap();
    append(
        &mut ctx,
        "a.md",
        made["checksum"].as_str().unwrap(),
        "second",
    )
    .unwrap();

    assert!(vault.join(".git/HEAD").is_file());
    assert!(vault.join("a.md").is_file());
    assert_eq!(logged_ids(&vault).len(), 2);
    let commits = git(&vault, &["rev-list", "--all"]);
    assert_eq!(commits, "", "local mode commits nothing");
}

/// System git in `dir`; its standard output.
fn git(dir: &Path, args: &[&str]) -> String {
    let out = std::process::Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .env_remove("GIT_DIR")
        .env_remove("GIT_WORK_TREE")
        .env_remove("GIT_INDEX_FILE")
        .output()
        .expect("run git");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

// ---------------------------------------------------------------------------
// Findings: each test asserts the correct behaviour and fails on 82c8c3f
// ---------------------------------------------------------------------------

/// P0-05a-1. The write log is not written through the temporary file: a line is
/// appended in place to `<vault>/.exograph/writes/<month>/<session>.jsonl`. An append
/// that is cut short (a full disk; `docs/audits/reproducers/2026-12-p0/05a-1.sh` makes
/// one with a file size limit) fails the call and leaves the start of a line with no
/// line end. The next write of the session then puts its own line straight after that
/// fragment, so the two are one line that is not JSON: the note is written and the
/// call succeeds, but the log, which the contract calls the truth, has no entry for it.
///
/// Here the fragment is put at the end of the session's log by hand, exactly as the
/// cut-short append leaves it. Correct: the entry of the write that succeeds is one
/// whole line of the log, and the index knows which write made the line.
#[test]
fn finding_1_a_cut_short_log_line_must_not_swallow_the_entry_of_the_next_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let vault = t.vault().vault_dir();
    let mut ctx = indexer(&t);
    let first = create(&mut ctx, "a.md", "first").unwrap();
    let first_id = first["write_id"].as_str().unwrap().to_string();
    assert_eq!(logged_ids(&vault), std::slice::from_ref(&first_id));
    // The control: `read` names the write that made a line whose entry is whole.
    let detailed = json!({"note": "a.md", "verbosity": "detailed"});
    let read = call_tool(&mut ctx, "read", &detailed).unwrap();
    assert!(read.to_string().contains(&first_id), "{read}");

    // What a cut-short append of this session's next line leaves: its first bytes.
    let month = std::fs::read_dir(vault.join(".exograph/writes"))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let log = month.join(format!("{}.jsonl", ctx.session));
    let whole = std::fs::read(&log).unwrap();
    let mut cut = whole.clone();
    cut.extend_from_slice(&whole[..whole.len() / 2]);
    std::fs::write(&log, &cut).unwrap();

    // The next write succeeds and the note has its line.
    let second = append(
        &mut ctx,
        "a.md",
        first["checksum"].as_str().unwrap(),
        "second",
    )
    .unwrap();
    let id = second["write_id"].as_str().unwrap().to_string();
    let note = std::fs::read_to_string(vault.join("a.md")).unwrap();
    assert!(note.contains("second"), "{note}");

    // Correct: its entry is a whole line of the log.
    let ids = logged_ids(&vault);
    let broken: Vec<String> = log_lines(&vault)
        .into_iter()
        .filter(|(_, parsed)| parsed.is_none())
        .map(|(line, _)| format!("{} bytes", line.len()))
        .collect();
    // And the index credits the line to the write: `read` names the write of a line.
    let read = call_tool(&mut ctx, "read", &detailed).unwrap();
    let credited = read.to_string().contains(&id);
    assert!(
        ids.contains(&id) && credited,
        "write {id} succeeded. Whole entries of the log: {ids:?}; lines of the log that are not JSON: {broken:?}; read names the write: {credited}"
    );
}

/// P0-05a-4. Before a write, every file beside the note named `.<note>.<anything>.tmp`
/// is deleted as a stale temporary file. The server's own temporary names are
/// `.<note>.<12 hex>-<16 hex>.tmp` (and `.<id>.md.author-<16 hex>.tmp`); the pattern
/// that is deleted is much wider, so a file the server never made is deleted by a write
/// to another file. Correct: a write removes only what the server can have left.
#[test]
fn finding_4_a_write_must_not_delete_a_file_the_server_did_not_make() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let mut ctx = writer(&t);
    create(&mut ctx, "a.md", "first").unwrap();
    let vault = t.vault().vault_dir();
    // Neither is a name the server gives a temporary file.
    let theirs = [".a.md.tmp", ".a.md.draft of the owner.tmp"];
    for name in theirs {
        std::fs::write(vault.join(name), "the owner's own file\n").unwrap();
    }

    let checksum = checksum_of(&vault.join("a.md"));
    append(&mut ctx, "a.md", &checksum, "second").unwrap();

    let left = names_in(&vault);
    for name in theirs {
        assert!(
            left.contains(&name.to_string()),
            "a write to a.md deleted {name:?}, which the server did not make; left: {left:?}"
        );
    }
}

/// P0-05a-6. In hosted mode every tick stages the whole vault (`git add -A`) and
/// commits it. A temporary file left by a killed write is cleaned only by the next
/// write to the same note, so until then it is staged like any file: a part of a note
/// that was never written enters the vault's git history, which the contract says is
/// for good. Correct: no commit ever holds a temporary file.
#[test]
fn finding_6_a_leftover_temporary_file_must_not_enter_the_vault_history() {
    let tmp = tempfile::tempdir().unwrap();
    let config = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n[hosted]\ncommit_seconds = 1\n";
    let t = TestRoot::with_config(tmp.path().join("root"), config);
    let root = t.root.dir().to_path_buf();
    let vault = root.join("vaults/person/alice");
    // A local write creates the vault (git init) and its first note.
    let args = json!({"note": "a.md", "title": "A", "observations": [observation("first")]});
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["call", "--root"])
        .arg(&root)
        .args(["--as", "person:alice", "note_append", &args.to_string()])
        .output()
        .unwrap();
    assert!(
        out.status.success() && vault.join("a.md").is_file(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    // What a write to b.md killed before its rename leaves (the watcher test shows
    // the name and the place).
    let leftover = ".b.md.0123456789ab-0123456789abcdef.tmp";
    std::fs::write(
        vault.join(leftover),
        "# B\n\n## Observations\n\n- [fact] half a li",
    )
    .unwrap();

    // The hosted server commits every vault at its first tick.
    let mut server = std::process::Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["serve", "--root"])
        .arg(&root)
        .args(["--http", "127.0.0.1:0"])
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .expect("start exograph serve --http");
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(120);
    let committed = loop {
        let tracked = std::process::Command::new("git")
            .arg("-C")
            .arg(&vault)
            .args(["ls-tree", "-r", "--name-only", "HEAD"])
            .output()
            .unwrap();
        if tracked.status.success() {
            break String::from_utf8_lossy(&tracked.stdout).into_owned();
        }
        if std::time::Instant::now() > deadline {
            break String::new();
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    };
    server.kill().unwrap();
    server.wait().unwrap();

    assert!(
        committed.contains("a.md\n"),
        "no commit was made: {committed:?}"
    );
    assert!(
        !committed.contains(".tmp"),
        "the first commit of the vault holds a temporary file:\n{committed}"
    );
}

/// P0-05a-7. The temporary name is the note's name plus 35 bytes. A file name may be
/// 255 bytes long on the file systems the server runs on, so a note whose name is 221
/// to 255 bytes long cannot be written: the temporary file cannot be created. The call
/// fails with `internal`, after its log line was written. Such a note can exist (the
/// owner, or a git pull, made it) and `read` serves it. Correct: a note the vault
/// holds and `read` serves can be appended to.
#[test]
fn finding_7_a_note_with_a_long_name_can_be_appended_to() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_of(tmp.path());
    let name = format!("{}.md", "n".repeat(240));
    t.write_note(&name, "# Long\n");
    let vault = t.vault().vault_dir();
    let mut ctx = writer(&t);
    let read = call_tool(&mut ctx, "read", &json!({"note": name})).unwrap();
    let checksum = read["loc"]["checksum"].as_str().unwrap().to_string();
    assert_eq!(checksum, checksum_of(&vault.join(&name)));

    let appended = append(&mut ctx, &name, &checksum, "first");

    let logged = log_lines(&vault).len();
    match appended {
        Ok(answer) => assert_eq!(answer["checksum"], checksum_of(&vault.join(&name))),
        Err(error) => panic!(
            "a note with a name of {} bytes cannot be written: code {:?}, and the failed call left {logged} line(s) in the write log. {}",
            name.len(),
            error.code(),
            error.to_string().replace(&"n".repeat(240), "<240 n>")
        ),
    }
}
