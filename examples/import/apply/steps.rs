//! What happens when somebody works in the collection or the vault between the check and
//! the copy. tests/import_apply.rs runs the whole program and cannot stop it there.

#![cfg(unix)]

use std::fs;
use std::path::{Path, PathBuf};

use exograph::util::sha256_hex;
use serde_json::json;

#[expect(dead_code, reason = "these tests use only part of it")]
mod copy;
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

/// A mount gives a directory a second path, and its files a link count of one. Tests
/// cannot mount, but `check` sees the same when it is given such a path itself.
#[test]
fn a_directory_of_the_collection_in_the_vault_is_refused() {
    let desk = Desk::new();
    let plan = desk.plan();
    for (collection, why) in [
        (
            "vault/sources/notebook",
            "\"notebook\" in the vault is a directory of the collection",
        ),
        (
            "vault/sources",
            "\"sources\" in the vault is a directory of the collection",
        ),
    ] {
        let collection = desk.vault.with_file_name("").join(collection);
        for (source, text) in NOTES {
            write(&desk.imported(source), text);
            write(&collection.join(source), text);
        }
        let work = copy::check(&plan, &collection, &desk.vault).unwrap();
        for outcome in &work.outcomes {
            let copy::Outcome::Refused(reason) = outcome else {
                panic!("{outcome:?}");
            };
            assert!(reason.contains(why), "{reason}");
        }
    }
    // The vault is in the collection, or is one of its directories.
    for collection in [desk.vault.parent().unwrap(), &desk.vault] {
        let error = copy::check(&plan, collection, &desk.vault).err().unwrap();
        assert!(
            error.contains("the vault is a directory of the collection"),
            "{error}"
        );
    }
}
