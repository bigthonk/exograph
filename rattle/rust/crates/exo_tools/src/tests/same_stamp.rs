//! Edits that keep a file's path, length and modification time, as `cp -p`, `rsync -t`
//! and `tar` leave them, and two writes within one tick of the file system's clock.

use std::path::{Path, PathBuf};
use std::time::Duration;

use exo_config::Config;

use super::{FakeRemote, call, quiet, synced};
use crate::indexer::{Background, Indexer};
use crate::notes::{Files, NotesState, Stored, load, look, stored_len, vault_stamp};
use crate::testkit::{NOTE, TINY, TestRoot};
use crate::{Tools, store};

const LOG: &str = ".exograph/writes/2026-12/0123456789ab.jsonl";

#[test]
fn a_changed_vault_reuses_only_settled_readable_notes() {
    use std::os::unix::fs::PermissionsExt as _;
    let root = crate::testkit::root("reuse");
    let config = Config::load(&root.dir).unwrap();
    let other = vault(&root).join("other.md");
    // Compare a second vault and paths whose order differs from a DFS.
    let org = root.dir.join("vaults/org");
    std::fs::create_dir_all(&org).unwrap();
    std::fs::write(org.join("other.md"), "# Organisation\n").unwrap();
    std::fs::write(vault(&root).join("decisions.md"), "# List\n").unwrap();
    for rel in [LOG, ".exograph/authors/00000000.md"] {
        let path = vault(&root).join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, "damaged\n").unwrap();
    }
    std::fs::write(&other, "# Third\n").unwrap();
    let stale = exo_notes::codec::encode(&load(&root.dir, &config).unwrap().index);
    std::fs::write(&other, "# Other\n").unwrap();
    let mut young = NotesState::new();
    young.refresh(&root.dir, &config).unwrap();
    std::thread::sleep(Duration::from_millis(4100));
    crate::sync::sync_vault(&root.dir, &config).unwrap();
    let mut notes = NotesState::new();
    notes.refresh(&root.dir, &config).unwrap();
    assert!(notes.from_disk);
    let check = |notes: &mut NotesState| {
        notes.refresh(&root.dir, &config).unwrap();
        let clean = load(&root.dir, &config).unwrap();
        let docs = notes.documents();
        assert_eq!(docs.len(), clean.docs.len());
        for (actual, (vault, path, bytes)) in docs.iter().zip(&clean.docs) {
            assert_eq!(*actual, (vault.as_str(), path.as_str(), bytes.as_slice()));
        }
        let snapshot = notes.snapshot(&docs, &[]).unwrap();
        assert_eq!(snapshot.bound(), docs.len());
        assert_eq!(
            exo_notes::codec::encode(snapshot.index()),
            exo_notes::codec::encode(&clean.index)
        );
    };
    std::fs::write(ledger(&root), format!("{NOTE}\n- [fact] Added.\n")).unwrap();
    check(&mut young);
    assert_eq!(young.reused(), 0, "a young read aged into a hit");
    check(&mut notes);
    assert!(!notes.from_disk);
    assert_eq!(notes.reused(), 3);

    // Rotate the index between calls. A valid new pair still needs matching bytes.
    std::fs::write(ledger(&root), NOTE).unwrap();
    crate::sync::sync_vault(&root.dir, &config).unwrap();
    check(&mut notes);
    assert!(notes.from_disk);
    assert_eq!(notes.reused(), 3);

    // A correctly paired stamp and index can still have the wrong checksum
    // for a settled hit. Force a refresh without changing any note.
    std::fs::write(vault(&root).join("marker"), "").unwrap();
    let stamp = Files::found(&root.dir, &look(&root.dir)).stored_with(&stale);
    std::fs::write(store::vault_index_path(&root.dir), stale).unwrap();
    std::fs::write(store::vault_stamp_path(&root.dir), stamp).unwrap();
    check(&mut young);
    assert!(!young.from_disk);
    assert_eq!(young.reused(), 0);

    std::fs::set_permissions(&other, std::fs::Permissions::from_mode(0o000)).unwrap();
    check(&mut notes);
    std::fs::set_permissions(&other, std::fs::Permissions::from_mode(0o600)).unwrap();
    check(&mut notes);
    edit(&other, "# Third\n", true);
    check(&mut notes);
    std::fs::remove_file(&other).unwrap();
    check(&mut notes);
    assert_eq!(notes.documents().len(), 3);
}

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
    let written = if replace {
        path.with_extension("new")
    } else {
        path.to_path_buf()
    };
    std::fs::write(&written, text).unwrap();
    std::fs::File::options()
        .write(true)
        .open(&written)
        .unwrap()
        .set_modified(before.modified().unwrap())
        .unwrap();
    if replace {
        std::fs::rename(&written, path).unwrap();
    }
    let after = std::fs::metadata(path).unwrap();
    assert_eq!(
        (after.len(), after.modified().unwrap()),
        (before.len(), before.modified().unwrap())
    );
}

/// Puts a file's time an hour ahead of the clock: its stamp is not settled then however
/// long the test takes.
fn ahead(path: &Path) {
    let time = std::time::SystemTime::now() + Duration::from_secs(3600);
    std::fs::File::options()
        .write(true)
        .open(path)
        .unwrap()
        .set_modified(time)
        .unwrap();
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
    (
        notes.from_disk,
        String::from_utf8(docs[0].2.to_vec()).unwrap(),
    )
}

fn indexer(root: &TestRoot, config: &Config) -> Indexer<FakeRemote> {
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let remote = FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    };
    let mut indexer = Indexer::new(
        &root.dir,
        config,
        std::sync::Arc::new(Background::default()),
        lease,
        remote,
        quiet,
    );
    indexer.tick();
    indexer
}

/// Gives the stored stamp the stamp the files have now, as if what was written since had
/// been written within one tick of the clock.
fn forge(root: &TestRoot, before: &str) {
    let path = store::vault_stamp_path(&root.dir);
    let stored = std::fs::read_to_string(&path).unwrap();
    let forged = vault_stamp(&root.dir) + stored.strip_prefix(before).unwrap();
    std::fs::write(&path, forged).unwrap();
}

/// The times are old when each edit is made, so that the stamp alone has to tell. While
/// nothing changes no file is read again, also one whose time lies ahead of the clock.
#[test]
fn an_edit_that_keeps_length_and_time_is_seen_and_an_old_vault_is_not_read_again() {
    let (root, config) = synced("same-stamp");
    ahead(&ledger(&root));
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
        let index = std::fs::metadata(store::vault_index_path(&root.dir))
            .unwrap()
            .modified()
            .unwrap();
        for _ in 0..3 {
            assert!(refreshed(&mut notes, &root, &config).0);
            indexer.tick();
        }
        assert_eq!(
            (notes.reread(), indexer.reread()),
            (reread, by_indexer),
            "read again"
        );
        let after = std::fs::metadata(store::vault_index_path(&root.dir))
            .unwrap()
            .modified()
            .unwrap();
        assert_eq!(after, index, "indexed again");

        edit(&ledger(&root), &said(word), replace);
        // A running session, one that starts before the vault is indexed again, and one
        // that starts after.
        assert!(answer(&mut tools, &root).contains(word));
        assert_eq!(refreshed(&mut notes, &root, &config), (false, said(word)));
        assert_eq!(
            refreshed(&mut NotesState::new(), &root, &config),
            (false, said(word))
        );
        assert!(answer(&mut Tools::new(), &root).contains(word));
        indexer.tick();
        notes = NotesState::new();
        assert_eq!(refreshed(&mut notes, &root, &config), (true, said(word)));
    }
}

/// The second of two writes in one tick leaves the stamp of the first. A session that
/// read the first, a server that starts on the index of the first, and the indexer each
/// find the second, in a note, an author record and the write log.
#[test]
fn a_second_write_in_the_same_tick_is_seen() {
    let (root, config) = synced("same-tick");
    let log = vault(&root).join(LOG);
    std::fs::create_dir_all(log.parent().unwrap()).unwrap();
    std::fs::write(&log, "{\"a\":1}\n").unwrap();
    let author = vault(&root).join(".exograph/authors/00000000.md");
    std::fs::create_dir_all(author.parent().unwrap()).unwrap();
    std::fs::write(&author, "one").unwrap();
    for path in [ledger(&root), log.clone(), author.clone()] {
        ahead(&path);
    }
    let mut indexer = indexer(&root, &config);
    for (path, text) in [
        (ledger(&root), said("write-once.")),
        (log, "{\"a\":2}\n".to_string()),
        (author, "two".to_string()),
    ] {
        let mut notes = NotesState::new();
        assert!(refreshed(&mut notes, &root, &config).0);
        // The indexer meets the stamp it wrote.
        indexer.tick();
        let before = vault_stamp(&root.dir);
        edit(&path, &text, false);
        notes.take_stamp(&root.dir);
        forge(&root, &before);
        indexer.take_stamp();
        let forged = std::fs::read(store::vault_stamp_path(&root.dir)).unwrap();
        assert!(
            !refreshed(&mut notes, &root, &config).0,
            "{}",
            path.display()
        );
        assert!(
            !refreshed(&mut NotesState::new(), &root, &config).0,
            "{}",
            path.display()
        );
        indexer.tick();
        assert_ne!(
            std::fs::read(store::vault_stamp_path(&root.dir)).unwrap(),
            forged
        );
        assert!(
            refreshed(&mut NotesState::new(), &root, &config).0,
            "{}",
            path.display()
        );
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
    edit(&ledger(&root), &said("write-once."), false);
    // The stamp fits the files as they are, and its index is of what they were.
    let index = std::fs::read(store::vault_index_path(&root.dir)).unwrap();
    let found = look(&root.dir);
    let stored = Files::found(&root.dir, &look(&root.dir)).stored_with(&index);
    assert!(
        Stored::parse(&stored, &found)
            .unwrap()
            .files
            .are_unchanged(&root.dir, &found)
    );
    std::fs::write(store::vault_stamp_path(&root.dir), stored).unwrap();
    assert_eq!(
        refreshed(&mut NotesState::new(), &root, &config),
        (false, said("write-once."))
    );
    assert!(answer(&mut Tools::new(), &root).contains("write-once."));
}

/// Only what the index is made from is read for a digest, and a file that cannot be read
/// has none.
#[test]
fn only_files_the_index_is_made_from_are_read_for_a_digest() {
    use std::os::unix::ffi::OsStrExt as _;
    use std::os::unix::fs::PermissionsExt as _;
    let (root, _) = synced("digests");
    let vault = vault(&root);
    for (path, bytes) in [
        (LOG, "log"),
        (".exograph/authors/00000000.md", "author"),
        ("with space\n.md", "name"),
        ("closed.md", "closed"),
        ("picture.png", "no"),
        ("back\\slash.md", "no"),
        ("back\\slash/x.md", "no"),
        (".exograph/unrelated.tmp", "no"),
        (".exograph/authors/old/x.md", "no"),
        (".exograph/writes/loose.jsonl", "no"),
        (".exograph/writes/2026-12/x.tmp", "no"),
        (".exograph/writes/2026-12/.jsonl", "no"),
        (".draft.md", "a note"),
        (".git/refs.md", "no"),
        ("decisions/.trash/old.md", "no"),
        ("decisions/.exograph/x.md", "no"),
    ] {
        std::fs::create_dir_all(vault.join(path).parent().unwrap()).unwrap();
        std::fs::write(vault.join(path), bytes).unwrap();
        ahead(&vault.join(path));
    }
    ahead(&ledger(&root));
    let raw = std::ffi::OsStr::from_bytes(b"\xff.md");
    std::fs::write(vault.join(raw), "no").unwrap();
    std::fs::set_permissions(
        vault.join("closed.md"),
        std::fs::Permissions::from_mode(0o000),
    )
    .unwrap();
    let big = std::fs::File::create(vault.join("big.md")).unwrap();
    big.set_len(exo_notes::build::MAX_NOTE_BYTES + 1).unwrap();
    std::os::unix::fs::symlink("closed.md", vault.join("link.md")).unwrap();
    std::fs::write(root.dir.join("vaults/person/loose.md"), "no").unwrap();

    let stored = Files::found(&root.dir, &look(&root.dir)).stored_with(b"index");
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

    // Each digest is of a file the index is made from, once, and none is missing.
    let first = stored
        .lines()
        .find(|line| line.starts_with("read "))
        .unwrap()
        .to_string()
        + "\n";
    let found = look(&root.dir);
    let probe = exo_hash::hex_encode(b"probe");
    let png = exo_hash::hex_encode(b"picture.png");
    let alex = exo_hash::hex_encode(b"alex");
    assert!(Stored::parse(&stored, &found).is_some());
    for bad in [
        stored.replacen(&first, "", 1),
        stored.replacen(&first, &format!("{first}{first}"), 1),
        stored.replacen(&first, &format!("{first}read - ../{probe}\n"), 1),
        stored.replacen(&first, &format!("{first}read - person/{alex}/{png}\n"), 1),
    ] {
        assert_ne!(bad, stored);
        assert!(Stored::parse(&bad, &found).is_none(), "{bad}");
    }

    // Cut short or misshapen, it is of no index.
    let files = vault_stamp(&root.dir);
    for bad in [
        format!("{files}read x"),
        format!("{files}read x y\n"),
        stored.replacen("read ", "reed ", 1),
    ] {
        assert_eq!(stored_len(&bad, &files), None);
    }
}

/// A note can hold something else while it is indexed than when its digest was taken, and
/// be put back within the tick. The digest that is kept is of what was indexed.
#[test]
fn the_digest_of_a_note_is_of_the_bytes_that_were_indexed() {
    let (root, config) = synced("put-back");
    let read = |files: &Files| {
        let stored = files.stored_with(b"index");
        let line = stored
            .lines()
            .find(|line| line.starts_with("read "))
            .unwrap()
            .to_string();
        line.split(' ').nth(1).unwrap().to_string()
    };
    ahead(&ledger(&root));
    let found = look(&root.dir);
    let mut files = Files::found(&root.dir, &found);
    assert_eq!(read(&files), exo_hash::sha256_hex(NOTE.as_bytes()));
    edit(&ledger(&root), &said("write-once."), false);
    let loaded = load(&root.dir, &config).unwrap();
    edit(&ledger(&root), NOTE, false);
    files.take_notes(&root.dir, &found, &loaded.index);
    assert_eq!(
        read(&files),
        exo_hash::sha256_hex(said("write-once.").as_bytes())
    );
}

/// The same for a note that was gone while the vault was indexed, and for one that was
/// there only then: the index is of no files, and is built again.
#[test]
fn an_index_with_a_note_too_many_or_too_few_is_of_no_files() {
    let (root, config) = synced("too-few");
    let aside = root.dir.join("aside.md");
    let other = vault(&root).join("other.md");
    let gone = || std::fs::rename(ledger(&root), &aside).unwrap();
    let back = || std::fs::rename(&aside, ledger(&root)).unwrap();
    let cases = [
        (&(|| ()) as &dyn Fn(), &(|| ()) as &dyn Fn(), true),
        (&gone, &back, false),
        (
            &|| std::fs::write(&other, "other").unwrap(),
            &|| std::fs::remove_file(&other).unwrap(),
            false,
        ),
    ];
    // The ledger's times are old for the first three, and lie ahead for the others.
    for (at, (during, after, whole)) in cases.iter().chain(&cases).enumerate() {
        let whole = *whole;
        if at < 3 {
            std::thread::sleep(Duration::from_millis(if at == 1 { 0 } else { 4100 }));
        } else {
            ahead(&ledger(&root));
        }
        let found = look(&root.dir);
        assert_eq!(
            Files::found(&root.dir, &found)
                .stored_with(b"index")
                .contains("read "),
            at >= 3
        );
        let mut files = Files::found(&root.dir, &found);
        during();
        let loaded = load(&root.dir, &config).unwrap();
        after();
        files.take_notes(&root.dir, &found, &loaded.index);
        assert_eq!(files.are_unchanged(&root.dir, &found), whole);
        assert_eq!(
            Stored::parse(&files.stored_with(b"index"), &found).is_some(),
            whole
        );
    }
}

/// A note that may not be opened is left out of the index and does not have it built again.
/// One that could be opened when its digest was taken does.
#[test]
fn only_a_note_that_was_closed_all_along_is_left_out() {
    use std::os::unix::fs::PermissionsExt as _;
    let (root, config) = synced("closed-note");
    ahead(&ledger(&root));
    let mode = |mode: u32| {
        std::fs::set_permissions(ledger(&root), std::fs::Permissions::from_mode(mode)).unwrap();
    };
    for closed_before in [true, false] {
        mode(if closed_before { 0o000 } else { 0o644 });
        let found = look(&root.dir);
        let mut files = Files::found(&root.dir, &found);
        mode(0o000);
        let loaded = load(&root.dir, &config).unwrap();
        files.take_notes(&root.dir, &found, &loaded.index);
        // Root opens it all the same, and then nothing is left out.
        let is_open = loaded.index.notes().len() == 1;
        if !closed_before {
            mode(0o644);
        }
        assert_eq!(
            files.are_unchanged(&root.dir, &found),
            closed_before || is_open
        );
    }

    // An old note whose folder was closed for less than a tick, or that was gone as long.
    let file = std::fs::File::options()
        .write(true)
        .open(ledger(&root))
        .unwrap();
    file.set_modified(std::time::UNIX_EPOCH + Duration::from_secs(1_000_000))
        .unwrap();
    std::thread::sleep(Duration::from_millis(4100));
    let found = look(&root.dir);
    let folder = ledger(&root).parent().unwrap().to_path_buf();
    let aside = root.dir.join("aside.md");
    for is_gone in [false, true] {
        let mode = |mode: u32| {
            std::fs::set_permissions(&folder, std::fs::Permissions::from_mode(mode)).unwrap()
        };
        let mut files = Files::found(&root.dir, &found);
        if is_gone {
            std::fs::rename(ledger(&root), &aside).unwrap();
        } else {
            mode(0o000);
        }
        let is_open = std::fs::File::open(ledger(&root)).is_ok();
        assert!(!is_gone || !is_open);
        let loaded = load(&root.dir, &config).unwrap();
        assert_eq!(loaded.index.notes().len(), is_open as usize);
        files.take_notes(&root.dir, &found, &loaded.index);
        assert_eq!(files.are_unchanged(&root.dir, &found), !is_gone);
        // The same goes for the indexer, which knows them by the stored stamp.
        let stored = files.stored_with(b"index");
        assert_eq!(stored.contains("read - "), !is_open && !is_gone);
        assert_eq!(Stored::parse(&stored, &found).is_some(), !is_gone);
        if is_gone {
            std::fs::rename(&aside, ledger(&root)).unwrap();
        } else {
            mode(0o755);
        }
        assert_eq!(files.are_unchanged(&root.dir, &found), is_open);
        if let Some(mut stored) = Stored::parse(&stored, &found) {
            assert_eq!(stored.files.are_unchanged(&root.dir, &found), is_open);
        }
    }

    // One that stays closed is tried until the process has waited, and then left alone.
    mode(0o000);
    let is_open = std::fs::File::open(ledger(&root)).is_ok();
    std::thread::sleep(Duration::from_millis(4100));
    let found = look(&root.dir);
    let mut files = Files::found(&root.dir, &found);
    files.take_notes(&root.dir, &found, &load(&root.dir, &config).unwrap().index);
    for (tried, wait) in [(1, 0), (2, 0), (3, 3100), (3, 0)] {
        std::thread::sleep(Duration::from_millis(wait));
        assert!(files.are_unchanged(&root.dir, &look(&root.dir)));
        assert_eq!(files.reread(), if is_open { 0 } else { tried });
    }
}

/// A file that could not be read twice is not taken for unchanged.
#[test]
fn a_file_that_cannot_be_read_is_not_an_unchanged_one() {
    let (root, _) = synced("unread");
    let log = vault(&root).join(LOG);
    std::fs::create_dir_all(log.parent().unwrap()).unwrap();
    std::fs::write(&log, "{}\n").unwrap();
    ahead(&log);
    let found = look(&root.dir);
    std::fs::remove_file(&log).unwrap();
    let mut files = Files::found(&root.dir, &found);
    let stored = files.stored_with(b"index");
    assert!(stored.contains("read ? "));
    assert!(!files.are_unchanged(&root.dir, &found));
    assert!(
        !Stored::parse(&stored, &found)
            .unwrap()
            .files
            .are_unchanged(&root.dir, &found)
    );
}

/// A file that grew since the look is read no further than it takes to tell.
#[test]
fn a_file_that_grew_is_not_read_to_its_end() {
    let (root, _) = synced("grown");
    ahead(&ledger(&root));
    let found = look(&root.dir);
    let file = std::fs::File::options()
        .write(true)
        .open(ledger(&root))
        .unwrap();
    file.set_len(1 << 40).unwrap();
    let grown = Files::found(&root.dir, &found).stored_with(b"index");
    assert!(!grown.contains(&exo_hash::sha256_hex(NOTE.as_bytes())));
    let read = NOTE.to_string() + "\0";
    assert!(grown.contains(&exo_hash::sha256_hex(read.as_bytes())));
}

/// Each file is read again until it is settled, on its own. One whose time lies ahead of
/// the clock is, until `OWN_WAIT_SECONDS` after the first look had ended, however long it took.
#[test]
fn each_file_is_read_again_until_it_is_settled() {
    let (root, _) = synced("until-settled");
    std::fs::write(vault(&root).join("other.md"), "other").unwrap();
    ahead(&ledger(&root));
    let first = look(&root.dir);
    std::thread::sleep(Duration::from_millis(4100));
    let mut files = Files::found(&root.dir, &first);
    for reread in [2, 3, 4] {
        assert!(files.are_unchanged(&root.dir, &look(&root.dir)));
        assert_eq!(files.reread(), reread);
    }
    std::thread::sleep(Duration::from_millis(3100));
    for _ in 0..3 {
        assert!(files.are_unchanged(&root.dir, &look(&root.dir)));
        assert_eq!(files.reread(), 5);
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
    std::fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_modified(time)
        .unwrap();
    assert_eq!(
        views.repo(&root.dir, &config, TINY).unwrap().counts.blobs,
        was.blobs + 1
    );
}
