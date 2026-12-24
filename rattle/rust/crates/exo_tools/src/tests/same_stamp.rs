//! Edits that keep a file's path, length and modification time, as `cp -p`, `rsync -t`
//! and `tar` leave them, and two writes within one tick of the file system's clock.

use std::path::{Path, PathBuf};
use std::time::Duration;

use exo_config::Config;

use super::{FakeRemote, call, quiet, synced};
use crate::indexer::{Background, Indexer};
use crate::notes::{Files, NotesState, look, stored_len, vault_stamp};
use crate::testkit::{NOTE, TINY, TestRoot};
use crate::{Tools, store};

const LOG: &str = ".exograph/writes/2026-12/0123456789ab.jsonl";

fn vault(root: &TestRoot) -> PathBuf {
    root.dir.join("vaults/person/alex")
}

fn ledger(root: &TestRoot) -> PathBuf {
    vault(root).join("decisions/ledger.md")
}

/// The ledger with another word of the same length in its line.
fn said(word: &str) -> String {
    assert_eq!(word.len(), "append-only".len());
    NOTE.replace("append-only", word)
}

/// Writes `text`, as long as what `path` holds, into the file or in its place, and puts
/// the modification time back.
fn edit(path: &Path, text: &str, replace: bool) {
    let before = std::fs::metadata(path).unwrap();
    let written = if replace { path.with_extension("new") } else { path.to_path_buf() };
    std::fs::write(&written, text).unwrap();
    std::fs::File::options().write(true).open(&written).unwrap().set_modified(before.modified().unwrap()).unwrap();
    if replace {
        std::fs::rename(&written, path).unwrap();
    }
    let after = std::fs::metadata(path).unwrap();
    assert_eq!((after.len(), after.modified().unwrap()), (before.len(), before.modified().unwrap()));
}

fn answer(tools: &mut Tools, root: &TestRoot) -> String {
    let read = call(tools, root, "read", r#"{"note":"decisions/ledger.md"}"#).unwrap();
    exo_json::to_string(&read)
}

fn refreshed(notes: &mut NotesState, root: &TestRoot, config: &Config) -> (bool, String) {
    notes.refresh(&root.dir, config).unwrap();
    let docs = notes.documents();
    assert_eq!(docs.len(), 1);
    let snapshot = notes.snapshot(&docs, &[]).unwrap();
    assert_ne!(snapshot.words_key(), {
        // The key of the same index with no text bound: the note is not left out.
        notes.snapshot(&[], &[]).unwrap().words_key()
    });
    (notes.from_disk, String::from_utf8(docs[0].2.to_vec()).unwrap())
}

fn indexer(root: &TestRoot, config: &Config) -> Indexer<FakeRemote> {
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let remote = FakeRemote { answer: Ok(None), asked: Vec::new() };
    let mut indexer = Indexer::new(&root.dir, config, std::sync::Arc::new(Background::default()), lease, remote, quiet);
    indexer.tick();
    indexer
}

/// Gives the stored stamp the stamp the files have now, as if what was written since had
/// been written within one tick of the clock. `settled` leaves the digests out.
fn forge(root: &TestRoot, before: &str, settled: bool) {
    let path = store::vault_stamp_path(&root.dir);
    let stored = std::fs::read_to_string(&path).unwrap();
    let mut forged = vault_stamp(&root.dir);
    for line in stored.strip_prefix(before).unwrap().lines() {
        if !settled || !line.starts_with("read ") {
            forged.push_str(line);
            forged.push('\n');
        }
    }
    std::fs::write(&path, forged).unwrap();
}

/// The times are old when each edit is made, so that the stamp alone has to tell. While
/// nothing changes no file is read again, also one whose time lies ahead of the clock.
#[test]
fn an_edit_that_keeps_length_and_time_is_seen_and_an_old_vault_is_not_read_again() {
    let (root, config) = synced("same-stamp");
    let ahead = std::time::SystemTime::now() + Duration::from_secs(3600);
    std::fs::File::options().write(true).open(ledger(&root)).unwrap().set_modified(ahead).unwrap();
    let mut indexer = indexer(&root, &config);
    let mut tools = Tools::new();
    let mut notes = NotesState::new();
    assert!(answer(&mut tools, &root).contains("append-only"));
    assert!(refreshed(&mut notes, &root, &config).0);
    assert_ne!(notes.reread(), 0);

    for (word, replace) in [("write-once.", false), ("kept by two", true)] {
        // The indexer meets the stamp it wrote; then each reads the file a last time.
        indexer.tick();
        std::thread::sleep(Duration::from_millis(4100));
        assert!(refreshed(&mut notes, &root, &config).0);
        indexer.tick();
        let (reread, by_indexer) = (notes.reread(), indexer.reread());
        let index = std::fs::metadata(store::vault_index_path(&root.dir)).unwrap().modified().unwrap();
        for _ in 0..3 {
            assert!(refreshed(&mut notes, &root, &config).0);
            indexer.tick();
        }
        assert_eq!((notes.reread(), indexer.reread()), (reread, by_indexer), "read again");
        let after = std::fs::metadata(store::vault_index_path(&root.dir)).unwrap().modified().unwrap();
        assert_eq!(after, index, "indexed again");

        edit(&ledger(&root), &said(word), replace);
        // A running session, one that starts before the vault is indexed again, and one
        // that starts after.
        assert!(answer(&mut tools, &root).contains(word));
        assert_eq!(refreshed(&mut notes, &root, &config), (false, said(word)));
        assert_eq!(refreshed(&mut NotesState::new(), &root, &config), (false, said(word)));
        assert!(answer(&mut Tools::new(), &root).contains(word));
        indexer.tick();
        notes = NotesState::new();
        assert_eq!(refreshed(&mut notes, &root, &config), (true, said(word)));
    }
}

/// The second of two writes in one tick leaves the stamp of the first. A session that
/// read the first, a server that starts on the index of the first, and the indexer each
/// find the second, in a note and in the write log.
#[test]
fn a_second_write_in_the_same_tick_is_seen() {
    let (root, config) = synced("same-tick");
    let log = vault(&root).join(LOG);
    std::fs::create_dir_all(log.parent().unwrap()).unwrap();
    std::fs::write(&log, "{\"a\":1}\n").unwrap();
    let mut indexer = indexer(&root, &config);
    for (path, text) in [(ledger(&root), said("write-once.")), (log, "{\"a\":2}\n".to_string())] {
        let mut notes = NotesState::new();
        assert!(refreshed(&mut notes, &root, &config).0);
        let before = vault_stamp(&root.dir);
        let index = std::fs::read(store::vault_stamp_path(&root.dir)).unwrap();
        edit(&path, &text, false);
        notes.take_stamp(&root.dir);
        forge(&root, &before, false);
        assert!(!refreshed(&mut notes, &root, &config).0, "{}", path.display());
        assert!(!refreshed(&mut NotesState::new(), &root, &config).0, "{}", path.display());
        indexer.tick();
        assert_ne!(std::fs::read(store::vault_stamp_path(&root.dir)).unwrap(), index);
        assert!(refreshed(&mut NotesState::new(), &root, &config).0, "{}", path.display());
    }
    assert!(answer(&mut Tools::new(), &root).contains("write-once."));
}

/// The same without a hand in it: writes as fast as they come, each asked for at once.
#[test]
fn writes_in_quick_succession_are_each_answered() {
    let (root, _) = synced("quick");
    let mut tools = Tools::new();
    for i in 0..200 {
        let word = format!("write-{i:05}");
        edit(&ledger(&root), &said(&word), i % 2 == 1);
        assert!(answer(&mut tools, &root).contains(&word), "{word}");
    }
}

/// A file system that keeps no change time gives an edited file its old stamp however
/// long ago it was written. A server that starts compares each note with the index, so it
/// leaves none out.
#[test]
fn a_server_that_starts_leaves_no_note_out_whatever_the_stamp_says() {
    let (root, config) = synced("no-change-time");
    let before = vault_stamp(&root.dir);
    edit(&ledger(&root), &said("write-once."), false);
    forge(&root, &before, true);
    let stored = std::fs::read_to_string(store::vault_stamp_path(&root.dir)).unwrap();
    assert!(stored_len(&stored, &vault_stamp(&root.dir)).is_some());
    assert_eq!(refreshed(&mut NotesState::new(), &root, &config), (false, said("write-once.")));
    assert!(answer(&mut Tools::new(), &root).contains("write-once."));
}

/// Only what the index is made from is read for a digest, and a file that cannot be read
/// has none.
#[test]
fn only_files_the_index_is_made_from_are_read_for_a_digest() {
    use std::os::unix::fs::PermissionsExt as _;
    let (root, _) = synced("digests");
    let vault = vault(&root);
    for (path, bytes) in [
        (LOG, "log"),
        (".exograph/authors/00000000.md", "author"),
        ("with space\n.md", "name"),
        ("closed.md", "closed"),
        ("picture.png", "no"),
        (".draft.md", "a note"),
        (".git/refs.md", "no"),
        ("decisions/.trash/old.md", "no"),
        ("decisions/.exograph/x.md", "no"),
    ] {
        std::fs::create_dir_all(vault.join(path).parent().unwrap()).unwrap();
        std::fs::write(vault.join(path), bytes).unwrap();
    }
    std::fs::set_permissions(vault.join("closed.md"), std::fs::Permissions::from_mode(0o000)).unwrap();
    let big = std::fs::File::create(vault.join("big.md")).unwrap();
    big.set_len(exo_notes::build::MAX_NOTE_BYTES + 1).unwrap();
    std::os::unix::fs::symlink("closed.md", vault.join("link.md")).unwrap();
    std::fs::write(root.dir.join("vaults/person/loose.md"), "no").unwrap();

    let stored = Files::found(&root.dir, look(&root.dir)).stored_with(b"index");
    assert_eq!(stored_len(&stored, &vault_stamp(&root.dir)), Some(5));
    let mut digests: Vec<String> = Vec::new();
    for line in stored.lines() {
        if let Some(read) = line.strip_prefix("read ") {
            digests.push(read.split(' ').next().unwrap().to_string());
        }
    }
    let mut expected: Vec<String> = Vec::new();
    for bytes in ["log", "author", "name", "a note", NOTE] {
        expected.push(exo_hash::sha256_hex(bytes.as_bytes()));
    }
    expected.push(match std::fs::read(vault.join("closed.md")) {
        Ok(bytes) => exo_hash::sha256_hex(&bytes),
        Err(_) => "-".to_string(),
    });
    digests.sort();
    expected.sort();
    assert_eq!(digests, expected);

    // Cut short or misshapen, it is of no index.
    let files = vault_stamp(&root.dir);
    for bad in [format!("{files}read x"), format!("{files}read x y\n"), stored.replacen("read ", "reed ", 1)] {
        assert_eq!(stored_len(&bad, &files), None);
    }
}

/// A session opens a repository anew when its state file changed and kept its heads, its
/// length and its time.
#[test]
fn a_view_is_opened_anew_when_the_state_kept_its_length_and_time() {
    let (root, config) = synced("same-stamp-state");
    let mut views = store::Views::new();
    let was = views.repo(&root.dir, &config, TINY).unwrap().counts;
    let path = store::repo_dir(&root.dir, TINY).join("state");
    let time = std::fs::metadata(&path).unwrap().modified().unwrap();
    let mut state = store::read_state(&root.dir, TINY).unwrap();
    assert!(state.counts.blobs < 9);
    state.counts.blobs += 1;
    store::write_state(&root.dir, TINY, &state).unwrap();
    std::fs::File::options().write(true).open(&path).unwrap().set_modified(time).unwrap();
    assert_eq!(views.repo(&root.dir, &config, TINY).unwrap().counts.blobs, was.blobs + 1);
}
