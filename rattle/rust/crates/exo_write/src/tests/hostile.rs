//! Hostile names and paths: traversal, absolute paths, reserved names, look-alikes,
//! symbolic links that leave the vault, and what a write creates
//! (`tests/security_names.rs`, `tests/security_fs_write.rs`, and the vault tests of
//! `src/vault/append.rs`).

use std::os::unix::fs::PermissionsExt as _;
use std::os::unix::fs::symlink;

use crate::fsio::{
    NEW_VAULT_PREFIX, create_vault, left_by_a_killed_creation, locate, write_atomically,
};
use crate::testkit::*;
use crate::types::{AppendRequest, NoteRead, ReadSet};

const VAULT: &str = "person/alex";

fn mode(path: &std::path::Path) -> u32 {
    std::fs::symlink_metadata(path)
        .unwrap()
        .permissions()
        .mode()
        & 0o777
}

#[test]
fn targets_outside_the_writable_vault_are_refused() {
    let kit = Kit::new();
    kit.write(VAULT, "notes/existing.md", "# Existing\n");
    let outside = kit.tmp.path().join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("target.md"), "# Outside\n").unwrap();
    symlink(
        outside.join("target.md"),
        kit.vault_dir(VAULT).join("notes/link.md"),
    )
    .unwrap();
    symlink(&outside, kit.vault_dir(VAULT).join("linkdir")).unwrap();
    symlink(
        kit.vault_dir(VAULT).join("notes"),
        kit.vault_dir(VAULT).join("inner"),
    )
    .unwrap();
    symlink(
        outside.join("nothing.md"),
        kit.vault_dir(VAULT).join("notes/dangling.md"),
    )
    .unwrap();
    std::fs::create_dir_all(kit.vault_dir(VAULT).join("notes/dir.md")).unwrap();
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    for (note, why) in [
        ("../escape.md", "the path leaves the vault"),
        ("notes/../../escape.md", "the path leaves the vault"),
        ("/etc/passwd.md", "the path must be relative"),
        ("sources/new.md", "notes under sources/ are immutable"),
        ("Sources/new.md", "notes under sources/ are immutable"),
        (
            "\u{017F}ources/new.md",
            "notes under sources/ are immutable",
        ),
        (
            "\u{0455}ources/new.md",
            "notes under sources/ are immutable",
        ),
        (".exograph/authors/00000000.md", "starts with a dot"),
        (".git/hooks/x.md", "starts with a dot"),
        ("\u{FE52}git/x.md", "starts with a dot"),
        ("-rf.md", "starts with '-'"),
        ("notes/x.txt", "ends in .md"),
        (
            "notes/link.md",
            "notes/link.md is a symbolic link, and a write never follows one",
        ),
        (
            "notes/dangling.md",
            "notes/dangling.md is a symbolic link, and a write never follows one",
        ),
        (
            "linkdir/x.md",
            "linkdir is a symbolic link, and a write never follows one",
        ),
        (
            "inner/existing.md",
            "inner is a symbolic link, and a write never follows one",
        ),
        (
            "notes/existing.md/x.md",
            "notes/existing.md is not a directory",
        ),
        ("notes/dir.md", "it is not a file"),
    ] {
        let mut request = create(note, "Hostile");
        request.observations = vec![unsourced("x")];
        let error = kit.refused(&w, &request, "refused");
        assert!(error.to_string().contains(why), "{note}: {error}");
    }
    // Nothing was written outside either.
    assert_eq!(
        std::fs::read_to_string(outside.join("target.md")).unwrap(),
        "# Outside\n"
    );
    assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 1);
    assert!(
        kit.log_lines(VAULT).is_empty(),
        "a refused target logs nothing"
    );
}

#[test]
fn a_vault_that_is_a_link_or_a_file_is_not_written_to() {
    let kit = Kit::new();
    let elsewhere = kit.tmp.path().join("elsewhere");
    std::fs::create_dir_all(&elsewhere).unwrap();
    std::fs::create_dir_all(kit.dir().join("vaults")).unwrap();
    symlink(&elsewhere, kit.dir().join("vaults/org")).unwrap();
    let who = caller(&kit.config, "alex");
    let mut request = create("notes/a.md", "A");
    request.vault = Some("org".into());
    request.observations = vec![unsourced("x")];
    let error = kit.refused(&writer(who.as_ref(), 1), &request, "refused");
    assert_eq!(
        error.to_string(),
        "the directory of vault org is a symbolic link or not a directory: a vault is a directory of its own, so it is not used"
    );
    assert_eq!(std::fs::read_dir(&elsewhere).unwrap().count(), 0);
}

#[test]
fn links_inside_the_vaults_own_directories_are_refused() {
    let who_config = config();
    let who = caller(&who_config, "claude-code");
    let outside_of = |kit: &Kit| {
        let outside = kit.tmp.path().join("outside");
        std::fs::create_dir_all(&outside).unwrap();
        outside
    };
    // `.exograph` itself.
    let kit = Kit::new();
    let outside = outside_of(&kit);
    symlink(&outside, kit.vault_dir(VAULT).join(".exograph")).unwrap();
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "refused");
    assert_eq!(
        error.to_string(),
        "vault/.exograph is a symbolic link; author records and the write log are only read and written inside the vault"
    );
    assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
    // `.exograph/authors`.
    let kit = Kit::new();
    let outside = outside_of(&kit);
    std::fs::create_dir_all(kit.vault_dir(VAULT).join(".exograph")).unwrap();
    symlink(&outside, kit.vault_dir(VAULT).join(".exograph/authors")).unwrap();
    let error = kit.refused(&writer(who.as_ref(), 1), &create("a.md", "A"), "refused");
    assert!(
        error
            .to_string()
            .starts_with("vault/.exograph/authors is a symbolic link"),
        "{error}"
    );
    assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
    // `.exograph/writes`: the author record is written first, as in the reference;
    // the log and the note are not.
    let kit = Kit::new();
    let outside = outside_of(&kit);
    std::fs::create_dir_all(kit.vault_dir(VAULT).join(".exograph")).unwrap();
    symlink(&outside, kit.vault_dir(VAULT).join(".exograph/writes")).unwrap();
    let error = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap_err();
    assert_eq!(error.code(), "refused");
    assert!(
        error
            .to_string()
            .starts_with("vault/.exograph/writes is a symbolic link"),
        "{error}"
    );
    assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
    assert!(!kit.vault_dir(VAULT).join("a.md").exists());
    // The session's log file.
    let kit = Kit::new();
    let outside = outside_of(&kit);
    let month = kit.vault_dir(VAULT).join(".exograph/writes/2026-11");
    std::fs::create_dir_all(&month).unwrap();
    symlink(
        outside.join("log.jsonl"),
        month.join(format!("{SESSION}.jsonl")),
    )
    .unwrap();
    let error = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap_err();
    assert_eq!(
        error.to_string(),
        format!(
            "vault/.exograph/writes/2026-11/{SESSION}.jsonl is a symbolic link; the write log is only written inside the vault"
        )
    );
    assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
    assert!(!kit.vault_dir(VAULT).join("a.md").exists());
    // A file where a directory should be.
    let kit = Kit::new();
    kit.write(VAULT, ".exograph/writes", "not a directory");
    let error = kit
        .append(&writer(who.as_ref(), 1), &create("a.md", "A"))
        .unwrap_err();
    assert_eq!(
        error.to_string(),
        "vault/.exograph/writes is not a directory"
    );
}

#[test]
fn a_planted_link_at_a_temp_name_is_never_followed() {
    let kit = Kit::new();
    let outside = kit.tmp.path().join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("victim"), "untouched").unwrap();
    let dir = kit.vault_dir(VAULT).join("notes");
    std::fs::create_dir_all(&dir).unwrap();
    // The exact name the next write will try first, and a stale one of an older write.
    let mut random = SeqRandom(7);
    let first = crate::fsio::random_hex(&mut random, 8).unwrap();
    let planted = dir.join(format!(".a.md.{SESSION}-{first}.tmp"));
    symlink(outside.join("victim"), &planted).unwrap();
    // A link under another file's temporary name is not this write's to remove.
    let other = dir.join(format!(".b.md.{SESSION}-0123456789abcdef.tmp"));
    symlink(outside.join("victim"), &other).unwrap();
    let mut random = SeqRandom(7);
    write_atomically(&dir.join("a.md"), b"new content", SESSION, &mut random).unwrap();
    assert_eq!(
        std::fs::read_to_string(dir.join("a.md")).unwrap(),
        "new content"
    );
    assert_eq!(
        std::fs::read_to_string(outside.join("victim")).unwrap(),
        "untouched"
    );
    assert!(
        std::fs::symlink_metadata(&planted).is_err(),
        "the stale name of this file is swept"
    );
    assert!(
        std::fs::symlink_metadata(&other).is_ok(),
        "another file's is left alone"
    );
    assert_eq!(mode(&dir.join("a.md")), 0o600);
}

#[test]
fn a_write_removes_only_the_exact_temporary_names_of_its_own_file() {
    let kit = Kit::new();
    let dir = kit.vault_dir(VAULT).join("notes");
    std::fs::create_dir_all(&dir).unwrap();
    let stale = [
        format!(".a.md.{SESSION}-0123456789abcdef.tmp"),
        ".a.md.author-0123456789abcdef.tmp".to_string(),
        ".a.md.aaaaaaaaaaaa-ffffffffffffffff.tmp".to_string(),
    ];
    let kept = [
        ".a.md.tmp".to_string(),
        format!(".a.md.{SESSION}-0123456789abcdef.tmp.bak"),
        format!(".ab.md.{SESSION}-0123456789abcdef.tmp"),
        format!("a.md.{SESSION}-0123456789abcdef.tmp"),
        ".a.md.someone-0123456789abcdef.tmp".to_string(),
        "b.md".to_string(),
    ];
    for name in stale.iter().chain(kept.iter()) {
        std::fs::write(dir.join(name), "x").unwrap();
    }
    // A directory of a stale name is not a file the server made.
    std::fs::create_dir(dir.join(format!(".a.md.{SESSION}-aaaaaaaaaaaaaaaa.tmp"))).unwrap();
    write_atomically(&dir.join("a.md"), b"content", SESSION, &mut SeqRandom(1)).unwrap();
    for name in &stale {
        assert!(!dir.join(name).exists(), "{name}");
    }
    for name in &kept {
        assert!(dir.join(name).exists(), "{name}");
    }
    assert!(
        dir.join(format!(".a.md.{SESSION}-aaaaaaaaaaaaaaaa.tmp"))
            .is_dir()
    );
    // A tag that is no session is refused before anything is touched.
    let error =
        write_atomically(&dir.join("a.md"), b"x", "../../x", &mut SeqRandom(1)).unwrap_err();
    assert_eq!(
        error.to_string(),
        "internal: \"../../x\" is not a session or `author`, so it cannot tag a temporary name"
    );
    // A random source that fails stops the write with nothing left behind.
    let before = std::fs::read_dir(&dir).unwrap().count();
    let error = write_atomically(&dir.join("a.md"), b"x", SESSION, &mut NoRandom).unwrap_err();
    assert_eq!(
        error.to_string(),
        "internal: the system's random source failed: no entropy"
    );
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), before);
    assert_eq!(
        std::fs::read_to_string(dir.join("a.md")).unwrap(),
        "content"
    );
}

#[test]
fn a_file_with_the_longest_name_is_written_and_its_leftovers_found() {
    let kit = Kit::new();
    let who = caller(&kit.config, "claude-code");
    let name = format!("{}.md", "n".repeat(252));
    let note = format!("notes/{name}");
    let dir = kit.vault_dir(VAULT).join("notes");
    std::fs::create_dir_all(&dir).unwrap();
    // A leftover of a killed writer of this same note, under its hashed stem.
    let stem = crate::fsio::temp_stem(&name);
    let leftover = dir.join(format!(".{stem}.{SESSION}-0123456789abcdef.tmp"));
    std::fs::write(&leftover, "half").unwrap();
    let result = kit
        .append(&writer(who.as_ref(), 1), &create(&note, "Long"))
        .unwrap();
    assert_eq!(result.note, note);
    assert!(dir.join(&name).is_file());
    assert!(!leftover.exists());
    let names: Vec<String> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert_eq!(names, [name]);
}

#[test]
fn what_a_write_creates_is_private() {
    let kit = Kit::with(config());
    let who = caller(&kit.config, "claude-code");
    let mut git = GitMark::default();
    let mut request = create("deep/er/a.md", "A");
    request.observations = vec![unsourced("x")];
    crate::append(
        &kit.root(),
        &writer(who.as_ref(), 1),
        &request,
        &ReadSet::default(),
        false,
        &mut git,
        &mut SeqRandom(1),
    )
    .unwrap();
    let vault = kit.vault_dir(VAULT);
    for dir in [
        "",
        "deep",
        "deep/er",
        ".exograph",
        ".exograph/authors",
        ".exograph/writes",
        ".exograph/writes/2026-11",
    ] {
        assert_eq!(mode(&vault.join(dir)), 0o700, "{dir}");
    }
    assert_eq!(mode(&kit.dir().join("vaults/person")), 0o700);
    assert_eq!(mode(&vault.join("deep/er/a.md")), 0o600);
    assert_eq!(
        mode(&vault.join(format!(".exograph/writes/2026-11/{SESSION}.jsonl"))),
        0o600
    );
    for entry in std::fs::read_dir(vault.join(".exograph/authors")).unwrap() {
        assert_eq!(mode(&entry.unwrap().path()), 0o600);
    }
    // The vault was made a working tree once, under its temporary name.
    assert_eq!(git.calls.len(), 1);
    let built = git.calls[0]
        .file_name()
        .unwrap()
        .to_string_lossy()
        .into_owned();
    assert!(
        built.starts_with(NEW_VAULT_PREFIX) && built.len() == NEW_VAULT_PREFIX.len() + 12,
        "{built}"
    );
    assert!(vault.join(".git/HEAD").is_file());
    assert!(!git.calls[0].exists(), "the temporary name is gone");
}

#[test]
fn a_vault_is_created_whole_and_a_killed_creation_is_swept() {
    let kit = Kit::with(config());
    let parent = kit.dir().join("vaults/person");
    std::fs::create_dir_all(&parent).unwrap();
    // What two killed creations left, and things that only look like it.
    std::fs::create_dir_all(parent.join(".new-vault.0123456789ab/.git")).unwrap();
    std::fs::create_dir_all(parent.join(".new-vault.aaaaaaaaaaaa")).unwrap();
    std::fs::create_dir_all(parent.join(".new-vault.bbbbbbbbbbbb/notes")).unwrap();
    std::fs::create_dir_all(parent.join(".new-vault.short")).unwrap();
    std::fs::write(parent.join(".new-vault.cccccccccccc"), "a file").unwrap();
    let root = kit.vault(VAULT);
    // A failing `git init` leaves no vault and no temporary directory.
    let mut failing = GitMark {
        fail: true,
        ..GitMark::default()
    };
    let error = create_vault(&root, &mut failing, &mut SeqRandom(1)).unwrap_err();
    assert_eq!(error.to_string(), "git: init failed");
    assert!(!kit.vault_dir(VAULT).exists());
    assert!(!failing.calls[0].exists());
    // The leftovers were swept by that creation; the look-alikes were not.
    assert!(!parent.join(".new-vault.0123456789ab").exists());
    assert!(!parent.join(".new-vault.aaaaaaaaaaaa").exists());
    assert!(parent.join(".new-vault.bbbbbbbbbbbb/notes").is_dir());
    assert!(parent.join(".new-vault.short").is_dir());
    assert!(parent.join(".new-vault.cccccccccccc").is_file());
    // A creation that works.
    let mut git = GitMark::default();
    create_vault(&root, &mut git, &mut SeqRandom(1)).unwrap();
    assert!(kit.vault_dir(VAULT).join(".git/HEAD").is_file());
    assert_eq!(mode(&kit.vault_dir(VAULT)), 0o700);
    // A vault that exists is left as it is.
    create_vault(&root, &mut git, &mut SeqRandom(2)).unwrap();
    assert_eq!(git.calls.len(), 1);
}

#[test]
fn a_vault_left_by_a_killed_creation_becomes_a_repository_and_others_are_left_alone() {
    let kit = Kit::with(config());
    let dir = kit.vault_dir(VAULT);
    let meta = |d: &std::path::Path| std::fs::symlink_metadata(d).unwrap();
    // Private and empty: what an older writer killed before `git init` left.
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    assert!(left_by_a_killed_creation(&meta(&dir), &dir));
    // Private with a `.git` that has no HEAD yet.
    std::fs::create_dir(dir.join(".git")).unwrap();
    assert!(left_by_a_killed_creation(&meta(&dir), &dir));
    let mut git = GitMark::default();
    create_vault(&kit.vault(VAULT), &mut git, &mut SeqRandom(1)).unwrap();
    assert_eq!(git.calls.len(), 1);
    assert_eq!(git.calls[0], dir, "git init ran in place");
    assert!(
        !left_by_a_killed_creation(&meta(&dir), &dir),
        "a repository is not a leftover"
    );
    // Others: made by hand with the usual mode, or holding anything else.
    let by_hand = kit.vault_dir("org");
    std::fs::create_dir_all(&by_hand).unwrap();
    std::fs::set_permissions(&by_hand, std::fs::Permissions::from_mode(0o755)).unwrap();
    assert!(!left_by_a_killed_creation(&meta(&by_hand), &by_hand));
    std::fs::set_permissions(&by_hand, std::fs::Permissions::from_mode(0o700)).unwrap();
    std::fs::write(by_hand.join("note.md"), "x").unwrap();
    assert!(!left_by_a_killed_creation(&meta(&by_hand), &by_hand));
    std::fs::remove_file(by_hand.join("note.md")).unwrap();
    symlink(kit.tmp.path(), by_hand.join(".git")).unwrap();
    assert!(
        !left_by_a_killed_creation(&meta(&by_hand), &by_hand),
        "a .git that is a link"
    );
}

#[test]
fn a_note_has_one_spelling_on_a_file_system_that_ignores_case() {
    let kit = Kit::new();
    kit.write(VAULT, "Notes/Existing.md", "# Existing\n");
    if !kit.vault_dir(VAULT).join("notes/existing.md").exists() {
        // The file system tells the two names apart: both are notes of their own.
        return;
    }
    let who = caller(&kit.config, "claude-code");
    let w = writer(who.as_ref(), 1);
    let sum = kit.checksum(VAULT, "Notes/Existing.md");
    let error = kit.refused(&w, &add("Notes/existing.md", &sum, "x"), "invalid_argument");
    assert_eq!(
        error.to_string(),
        "note: note \"Notes/existing.md\" is spelled \"Notes/Existing.md\" in the vault"
    );
    let error = kit.refused(&w, &create("notes/new.md", "New"), "invalid_argument");
    assert_eq!(
        error.to_string(),
        "note: directory \"notes\" is spelled \"Notes\" in the vault"
    );
    // A vault directory spelled otherwise belongs to another name.
    std::fs::create_dir_all(kit.dir().join("vaults/team/Platform")).unwrap();
    let root = kit.root();
    let error = root
        .checked_vault_dir(&exo_access::VaultId::parse("team/platform").unwrap())
        .unwrap_err();
    assert!(
        error.to_string().starts_with(
            "the directory of vault team/platform is on disk as `Platform`, not `platform`"
        ),
        "{error}"
    );
    kit.append(&w, &add("Notes/Existing.md", &sum, "x"))
        .unwrap();
}

#[test]
fn locate_names_the_file_without_creating_anything() {
    let kit = Kit::new();
    let root = kit.vault(VAULT);
    let path = locate(&root, "deep/er/new.md").unwrap();
    assert_eq!(path, kit.vault_dir(VAULT).join("deep/er/new.md"));
    assert!(!kit.vault_dir(VAULT).join("deep").exists());
    // A vault that does not exist yet holds nothing on the way to the note.
    let none = kit.vault("org");
    assert_eq!(
        locate(&none, "a/b.md").unwrap(),
        kit.vault_dir("org").join("a/b.md")
    );
    assert!(!kit.vault_dir("org").exists());
    // A directory of the vault that is `sources` under a look-alike name on disk.
    std::fs::create_dir_all(kit.vault_dir(VAULT).join(".hidden")).unwrap();
    symlink(
        kit.vault_dir(VAULT).join("sources"),
        kit.vault_dir(VAULT).join("alias"),
    )
    .unwrap();
    let error = locate(&root, "alias/x.md").unwrap_err();
    assert!(
        error.to_string().contains("alias is a symbolic link"),
        "{error}"
    );
}

#[test]
fn a_shared_vaults_log_does_not_name_notes_its_readers_cannot_read() {
    // alice and bob both read org; only alice reads person/alice.
    let kit = Kit::with(team_config());
    kit.make_vault("org");
    kit.make_vault("person/alice");
    let alice = exo_access::caller_from_flags(&kit.config.org, "person:alice", None).unwrap();
    let sum = exo_hash::note_checksum(b"x");
    let read_set = ReadSet {
        notes: vec![
            NoteRead {
                vault: "org".into(),
                path: "shared.md".into(),
                checksum: sum.clone(),
            },
            NoteRead {
                vault: "person/alice".into(),
                path: "private.md".into(),
                checksum: sum.clone(),
            },
            NoteRead {
                vault: "team/platform".into(),
                path: "team.md".into(),
                checksum: sum.clone(),
            },
            NoteRead {
                vault: "person/alice".into(),
                path: "diary.md".into(),
                checksum: sum.clone(),
            },
            NoteRead {
                vault: "not a vault".into(),
                path: "odd.md".into(),
                checksum: sum.clone(),
            },
        ],
        ..ReadSet::default()
    };
    let request = AppendRequest {
        vault: Some("org".into()),
        note: "notes/a.md".into(),
        title: Some("A".into()),
        observations: vec![unsourced("From what I read")],
        ..AppendRequest::default()
    };
    let result = crate::append(
        &kit.root(),
        &writer(Some(&alice), 1),
        &request,
        &read_set,
        true,
        &mut crate::NoGit,
        &mut SeqRandom(1),
    )
    .unwrap();
    assert_eq!(
        result.served.as_ref(),
        Some(&read_set),
        "the caller is answered with all of it"
    );
    let org = kit.log_lines("org");
    assert_eq!(org.len(), 1);
    assert!(org[0].contains(&format!(
        "\"notes\":[{{\"vault\":\"org\",\"path\":\"shared.md\",\"checksum\":\"{sum}\"}}],\"redacted\":4,\"tools\":{{}}"
    )), "{}", org[0]);
    assert!(
        !org[0].contains("private.md")
            && !org[0].contains("diary.md")
            && !org[0].contains("team.md")
    );
    // Each left-out note is named in the log of its own vault, with its place.
    let own = kit.log_lines("person/alice");
    assert_eq!(
        own,
        [format!(
            "{{\"v\":1,\"write\":\"{SESSION}.1\",\"time\":\"2026-11-30T22:14:05Z\",\"vault\":\"org\",\"notes\":[{{\"path\":\"private.md\",\"checksum\":\"{sum}\",\"at\":1}},{{\"path\":\"diary.md\",\"checksum\":\"{sum}\",\"at\":3}}]}}"
        )]
    );
    // The team vault does not exist on disk: nothing is created for a read line.
    assert!(!kit.vault_dir("team/platform").exists());
    // And the log reads back: one entry in org, one read line in the private vault.
    let mut budget = crate::writelog::ReadBudget::default();
    let log = crate::writelog::read_log(&kit.vault("person/alice"), &mut budget).unwrap();
    assert_eq!((log.entries.len(), log.reads.len(), log.damaged), (0, 1, 0));
    assert_eq!(
        log.reads[0].notes[1],
        (3, "diary.md".to_string(), sum.clone())
    );
    let log = crate::writelog::read_log(&kit.vault("org"), &mut budget).unwrap();
    assert_eq!((log.entries.len(), log.reads.len(), log.damaged), (1, 0, 0));
    assert_eq!(log.entries[0].served.notes.len(), 1);
}
