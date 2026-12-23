//! What happens when somebody works in the collection or the vault between the check and
//! the copy. tests/import_apply.rs runs the whole program and cannot stop it there.

#![cfg(unix)]

use std::fs;
use std::path::{Path, PathBuf};

use exograph::util::sha256_hex;
use mounts::Mounts;
use serde_json::json;

#[expect(dead_code, reason = "these tests use only part of it")]
mod copy;
mod mounts;
#[expect(dead_code, reason = "these tests use only part of it")]
mod plan;

const NOTES: [(&str, &str); 3] = [
    ("field/Herons.md", "# Herons\n"),
    ("index.md", "# Index\n"),
    ("sluice.md", "# Sluice\n"),
];

struct Desk {
    _tmp: tempfile::TempDir,
    collection: PathBuf,
    vault: PathBuf,
}

impl Desk {
    fn new() -> Desk {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let desk = Desk {
            collection: base.join("notebook"),
            vault: base.join("vault"),
            _tmp: tmp,
        };
        fs::create_dir(&desk.vault).unwrap();
        for (source, text) in NOTES {
            write(&desk.collection.join(source), text);
        }
        desk
    }

    /// A plan of the notes as they are, as the planner prints it.
    fn plan(&self) -> plan::Plan {
        let files: Vec<_> = NOTES
            .iter()
            .map(|(source, _)| {
                let bytes = fs::read(self.collection.join(source)).unwrap();
                json!({"source": source, "destination": format!("sources/notebook/{source}"),
                    "size": bytes.len(), "sha256": sha256_hex(&bytes), "status": "copy"})
            })
            .collect();
        let plan = json!({"version": 1, "subtree": "sources/notebook", "files": files,
            "ignored": [], "ambiguous_titles": []});
        plan::Plan::parse(&plan.to_string()).unwrap()
    }

    /// Copies with `change` made between the check and the first write.
    fn copy(&self, change: impl FnOnce()) -> Result<copy::Written, String> {
        let plan = self.plan();
        let (collection, vault) = copy::directories(&self.collection, &self.vault)?;
        let work = copy::check(&plan, &collection, &vault)?;
        assert_eq!(work.refused(), 0);
        change();
        copy::copy(&plan, &work, &collection, &vault)
    }

    fn imported(&self, rel: &str) -> PathBuf {
        self.vault.join("sources/notebook").join(rel)
    }

    /// The error of a copy with `change` made meanwhile. No manifest may say it was done,
    /// and no temporary file may stay.
    fn stops(&self, change: impl FnOnce()) -> String {
        let error = self.copy(change).err().expect("the copy stops");
        for dir in [self.imported(""), self.imported("field")] {
            for entry in fs::read_dir(dir).into_iter().flatten() {
                let name = entry.unwrap().file_name().into_string().unwrap();
                assert!(!name.contains("import-"), "{name}");
            }
        }
        error
    }
}

fn write(path: &Path, text: &str) {
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, text).unwrap();
}

#[test]
fn a_file_that_appears_is_not_replaced() {
    let desk = Desk::new();
    let mine = desk.imported("index.md");
    let error = desk.stops(|| write(&mine, "# Mine\n"));
    assert!(error.contains("a file appeared in the vault"), "{error}");
    assert!(error.contains("1 files were copied"), "{error}");
    assert_eq!(fs::read_to_string(&mine).unwrap(), "# Mine\n");
}

#[test]
fn another_spelling_that_appears_is_noticed() {
    let desk = Desk::new();
    let other = desk.imported("Index.md");
    let error = desk.stops(|| write(&other, "# Mine\n"));
    // Which of the two checks meets it depends on the file system.
    assert!(error.contains("stopped at \"index.md\""), "{error}");
    assert_eq!(fs::read_to_string(&other).unwrap(), "# Mine\n");
}

#[test]
fn an_original_that_changes_stops_the_copy_there() {
    let desk = Desk::new();
    let index = desk.collection.join("index.md");
    let error = desk.stops(|| write(&index, "# Changed\n"));
    assert!(error.contains("it changed since the plan"), "{error}");
    assert!(desk.imported("field/Herons.md").is_file());
    assert!(!desk.imported("index.md").exists());
    // Planning again goes on from there.
    assert!(desk.copy(|| {}).unwrap().new);
    let copied = fs::read_to_string(desk.imported("index.md")).unwrap();
    assert_eq!(copied, "# Changed\n");
}

#[test]
fn a_note_that_was_already_there_is_looked_at_again() {
    for lose_the_copy in [true, false] {
        let desk = Desk::new();
        let there = desk.imported("field/Herons.md");
        let original = desk.collection.join("field/Herons.md");
        write(&there, NOTES[0].1);
        let lost = if lose_the_copy { &there } else { &original };
        let error = desk.stops(|| fs::remove_file(lost).unwrap());
        assert!(error.contains("stopped at \"field/Herons.md\""), "{error}");
    }
}

/// A file system that ignores the case of letters gives a directory a second path. A test
/// cannot count on one, but `check` follows a symbolic link, which `directories` refuses.
#[test]
fn directories_that_are_one_under_two_names_are_not_checked_further() {
    let desk = Desk::new();
    let plan = desk.plan();
    desk.copy(|| {}).unwrap();
    let base = desk.vault.parent().unwrap();
    let alias = base.join("alias");
    for (real, inside) in [
        (base, ""),
        (&*desk.vault, ""),
        (&*desk.vault, "sources/notebook/field"),
    ] {
        std::os::unix::fs::symlink(real, &alias).unwrap();
        let collection = alias.join(inside);
        let error = copy::check(&plan, &collection, &desk.vault).err().unwrap();
        assert!(error.contains("must not contain one another"), "{error}");
        fs::remove_file(&alias).unwrap();
    }
}

/// The mounts as they are, but with something mounted at every path in the vault that ends
/// in `at`.
struct Mounted {
    vault: PathBuf,
    at: &'static str,
}

impl Mounts for Mounted {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        mounts::System.table()
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        let real = mounts::System.id_of(path)?;
        let inside = path.strip_prefix(&self.vault).ok().and_then(Path::to_str);
        let other = !self.at.is_empty()
            && inside.is_some_and(|inside| format!("/{inside}").ends_with(self.at));
        Ok(if other { real + "0000" } else { real })
    }
}

#[test]
fn nothing_that_is_mounted_in_the_vault_is_taken_for_a_copy() {
    let desk = Desk::new();
    let plan = desk.plan();
    desk.copy(|| {}).unwrap();
    // A killed run leaves a second link, and a mount could show the file by such a name.
    let left = desk.imported(".import-0123456789abcdef.tmp");
    fs::hard_link(desk.imported("sluice.md"), left).unwrap();
    for (at, refused) in [
        ("", &[][..]),
        ("/field", &["field/Herons.md"]),
        ("/index.md", &["index.md"]),
        (".tmp", &["sluice.md"]),
        ("/sources", &["field/Herons.md", "index.md", "sluice.md"]),
        ("/notebook", &["field/Herons.md", "index.md", "sluice.md"]),
    ] {
        let vault = desk.vault.clone();
        let mounted = Mounted { vault, at };
        let work = copy::check_with(&mounted, &plan, &desk.collection, &desk.vault);
        let outcomes = work.unwrap().outcomes;
        let found: Vec<&str> = NOTES
            .iter()
            .zip(&outcomes)
            .filter(|(_, outcome)| matches!(outcome, copy::Outcome::Refused(_)))
            .map(|((source, _), _)| *source)
            .collect();
        assert_eq!(found, refused, "{at}");
    }
    let vault = desk.vault.clone();
    let mounted = Mounted { vault, at: ".json" };
    let error = copy::check_with(&mounted, &plan, &desk.collection, &desk.vault);
    let error = error.err().unwrap();
    assert!(error.contains("something is mounted there"), "{error}");
}

/// A table of our own: the collection is on the mount `on.0` and the vault on `on.1`.
struct Table {
    on: (&'static str, &'static str),
    vault: PathBuf,
    table: Vec<u8>,
}

impl Mounts for Table {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        Ok(Some(self.table.clone()))
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        let in_vault = path.starts_with(&self.vault);
        let id = if in_vault { self.on.1 } else { self.on.0 };
        Ok(id.to_string())
    }
}

#[test]
fn a_collection_and_a_vault_that_meet_through_a_mount_are_kept_apart() {
    let desk = Desk::new();
    let plan = desk.plan();
    let base = desk.vault.parent().unwrap();
    fs::create_dir(desk.collection.join(".view")).unwrap();
    fs::create_dir(base.join("other")).unwrap();
    let path = |path: &Path| path.to_str().unwrap().replace(' ', "\\040");
    let (ours, theirs, base) = (path(&desk.collection), path(&desk.vault), path(base));
    // Where on the disk 8:1 the mount 2 starts, and where it is.
    for (on, start, at, meet) in [
        // Something of the vault is seen in the collection, or what holds the vault.
        (("1", "1"), theirs.clone(), format!("{ours}/.view"), true),
        (
            ("1", "1"),
            format!("{theirs}/sources"),
            format!("{ours}/.view"),
            true,
        ),
        (("1", "1"), "/".into(), format!("{ours}/.view"), true),
        (
            ("1", "1"),
            theirs.to_uppercase(),
            format!("{ours}/.view"),
            true,
        ),
        // The same elsewhere, or something else in the collection.
        (("1", "1"), theirs.clone(), format!("{base}/other"), false),
        (
            ("1", "1"),
            format!("{base}/other"),
            format!("{ours}/.view"),
            false,
        ),
        // It cannot be looked at.
        (("1", "1"), theirs.clone(), format!("{base}/gone"), true),
        // The vault is a mount of the collection or of a directory in it, or the reverse.
        (("1", "2"), ours.clone(), theirs.clone(), true),
        (
            ("1", "2"),
            format!("{ours}/.private/old"),
            theirs.clone(),
            true,
        ),
        (("2", "1"), format!("{theirs}/sources"), ours.clone(), true),
        (("1", "2"), "/elsewhere".into(), theirs.clone(), false),
    ] {
        let table = format!(
            "1 0 8:1 / / rw - ext4 /dev/sda rw\n2 1 8:1 {start} {at} rw shared:1 - ext4 /dev/sda rw\n"
        );
        let mounts = Table {
            on,
            vault: desk.vault.clone(),
            table: table.into_bytes(),
        };
        let found = copy::check_with(&mounts, &plan, &desk.collection, &desk.vault);
        let met = found.err().is_some_and(|error| {
            assert!(error.contains("through a mount"), "{error}");
            true
        });
        assert_eq!(met, meet, "{start} at {at}");
    }
}

/// Mounts that cannot be told at the first look at a path that ends in this.
struct Failing(&'static str, std::cell::Cell<bool>);

impl Mounts for Failing {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        mounts::System.table()
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        if path.ends_with(self.0) && !self.1.replace(true) {
            return Err("no answer".to_string());
        }
        mounts::System.id_of(path)
    }
}

#[test]
fn a_history_that_could_not_be_read_is_not_taken_for_none() {
    let desk = Desk::new();
    desk.copy(|| {}).unwrap();
    // Another version, where only the manifest remembers the first.
    fs::remove_file(desk.imported("index.md")).unwrap();
    write(&desk.collection.join("index.md"), "# Changed\n");
    let plan = desk.plan();
    for at in ["vault/sources", "vault/sources/notebook"] {
        let mounts = Failing(at, std::cell::Cell::new(false));
        let work = copy::check_with(&mounts, &plan, &desk.collection, &desk.vault);
        assert_eq!(work.err().as_deref(), Some("no answer"), "{at}");
    }
}

/// A name that is not UTF-8 is not mistaken for the one it is shown as.
#[cfg(target_os = "linux")]
#[test]
fn a_mount_below_a_name_that_is_not_utf8_is_found() {
    use std::os::unix::ffi::OsStrExt;
    let desk = Desk::new();
    let plan = desk.plan();
    let base = desk.vault.parent().unwrap();
    let odd = base.join(std::ffi::OsStr::from_bytes(b"c\xff"));
    fs::rename(&desk.collection, &odd).unwrap();
    fs::create_dir(odd.join(".view")).unwrap();
    fs::create_dir_all(base.join("c\u{fffd}/.view")).unwrap();
    let escaped = |path: &Path| {
        let bytes = path.as_os_str().as_bytes().iter();
        let bytes = bytes.flat_map(|b| match b {
            b' ' => b"\\040".to_vec(),
            b => vec![*b],
        });
        bytes.collect::<Vec<u8>>()
    };
    let table = [
        &b"1 0 8:1 / / rw - ext4 /dev/sda rw\n2 1 8:1 "[..],
        &escaped(&desk.vault),
        b" ",
        &escaped(&odd.join(".view")),
        b" rw - ext4 /dev/sda rw\n",
    ];
    let mounts = Table {
        on: ("1", "1"),
        vault: desk.vault.clone(),
        table: table.concat(),
    };
    let error = copy::check_with(&mounts, &plan, &odd, &desk.vault);
    let error = error.err().unwrap();
    assert!(error.contains("through a mount"), "{error}");
}

/// The mounts as they are, but a look at the note writes to it.
struct Writing(PathBuf);

impl Mounts for Writing {
    fn table(&self) -> Result<Option<Vec<u8>>, String> {
        mounts::System.table()
    }

    fn id_of(&self, path: &Path) -> Result<String, String> {
        if *path == self.0 {
            fs::write(path, "# Indes\n").unwrap();
        }
        mounts::System.id_of(path)
    }
}

#[test]
fn a_note_is_read_after_its_mount_is_known() {
    let desk = Desk::new();
    let plan = desk.plan();
    let note = desk.imported("index.md");
    write(&note, NOTES[1].1);
    let mounts = Writing(note);
    let work = copy::check_with(&mounts, &plan, &desk.collection, &desk.vault);
    assert_eq!(work.unwrap().refused(), 1);
}
