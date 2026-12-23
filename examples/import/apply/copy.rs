//! What may be copied, and the copying. A source is immutable once it is in a vault, so
//! nothing here replaces a note: a file is written where nothing is, or not at all.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use exograph::util::{create_private_dir, new_private_file, sha256_hex};
use serde::{Deserialize, Serialize};
use unicode_normalization::UnicodeNormalization;

use super::plan::{Plan, PlannedFile, Status};

/// The server reads no larger note (`MAX_NOTE_BYTES` of src/vault/index.rs).
pub const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;
/// Beside the copied notes. It does not end in `.md`, so the server does not index it
/// and no note of a collection can have its name.
pub const MANIFEST: &str = "import-manifest.json";

/// What a file is called until it is whole. The server does not read it either.
const TEMPORARY: &str = ".import-apply.tmp";

/// What happens to one file of the plan.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Outcome {
    Copy,
    /// The vault holds these very bytes at this path.
    Present,
    Refused(String),
}

/// The checked plan: an outcome for each of its files, in its order.
pub struct Work {
    pub outcomes: Vec<Outcome>,
    manifest: Manifest,
}

impl Work {
    pub fn count(&self, wanted: &Outcome) -> usize {
        self.outcomes.iter().filter(|o| *o == wanted).count()
    }

    pub fn refused(&self) -> usize {
        self.outcomes
            .iter()
            .filter(|o| matches!(o, Outcome::Refused(_)))
            .count()
    }
}

/// The record of what was imported into one subtree. It holds no time and no path of
/// the machine, so the same files always give the same bytes.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
struct Manifest {
    version: u32,
    subtree: String,
    /// By path in the vault.
    files: BTreeMap<String, Imported>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
struct Imported {
    size: u64,
    sha256: String,
}

fn at(path: &Path, e: &io::Error) -> String {
    format!("{}: {e}", path.display())
}

/// The two directories, as absolute paths without links, when they can be used together.
pub fn directories(collection: &Path, vault: &Path) -> Result<(PathBuf, PathBuf), String> {
    let plain = |path: &Path| {
        let absolute = std::path::absolute(path).map_err(|e| at(path, &e))?;
        let meta = fs::symlink_metadata(&absolute).map_err(|e| at(path, &e))?;
        if !meta.is_dir() {
            return Err(format!("{} is not a plain directory", path.display()));
        }
        absolute.canonicalize().map_err(|e| at(path, &e))
    };
    let (collection, vault) = (plain(collection)?, plain(vault)?);
    if collection.starts_with(&vault) || vault.starts_with(&collection) {
        return Err("the collection and the vault must not contain one another".to_string());
    }
    if vault.join("exograph.toml").exists() {
        return Err(format!(
            "{} is a root, not a vault: name one of the vaults in it, such as vaults/org or vaults/person/<name>",
            vault.display()
        ));
    }
    Ok((collection, vault))
}

/// Keeps a second copy into `vault` out until the file is dropped. The lock is on the
/// directory itself, so it leaves nothing behind.
pub fn lock(vault: &Path) -> Result<File, String> {
    let dir = File::open(vault).map_err(|e| at(vault, &e))?;
    match dir.try_lock() {
        Ok(()) => Ok(dir),
        Err(fs::TryLockError::WouldBlock) => {
            Err("another import into this vault is running".to_string())
        }
        Err(fs::TryLockError::Error(e)) => Err(at(vault, &e)),
    }
}

// ---------------------------------------------------------------------------
// Checking
// ---------------------------------------------------------------------------

/// Decides what happens to each file, from the files as they are now. The plan's word
/// that a file can be copied is not taken: both sides may have changed since.
pub fn check(plan: &Plan, collection: &Path, vault: &Path) -> Result<Work, String> {
    let manifest = read_manifest(plan, vault)?;
    let mut listings = Listings::default();
    let mut outcomes = Vec::with_capacity(plan.files.len());
    for file in &plan.files {
        outcomes.push(match file.status {
            Status::CaseCollision => refused(format!(
                "its name differs only in letter case or accents from another file ({}); rename one of them and plan again",
                file.reason.as_deref().unwrap_or("see the plan")
            )),
            Status::Blocked => refused(format!(
                "something else is in the way ({})",
                file.reason.as_deref().unwrap_or("see the plan")
            )),
            Status::Copy | Status::Identical | Status::Changed => {
                match read_source(file, collection) {
                    Ok(_) => destination(file, vault, &manifest, &mut listings)?,
                    Err(why) => refused(why),
                }
            }
        });
    }
    Ok(Work { outcomes, manifest })
}

fn refused(why: impl Into<String>) -> Outcome {
    Outcome::Refused(why.into())
}

/// The bytes of a file of the collection, when they are the ones that were planned.
pub fn read_source(file: &PlannedFile, collection: &Path) -> Result<Vec<u8>, String> {
    if file.size > MAX_NOTE_BYTES {
        return Err("it is over 8 MiB, the most Exograph reads".to_string());
    }
    let mut path = collection.to_path_buf();
    let mut parts = file.source.split('/').peekable();
    while let Some(part) = parts.next() {
        path.push(part);
        let meta = match fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                return Err("it is gone since the plan was made; plan again".to_string());
            }
            Err(e) => return Err(format!("it cannot be read: {e}")),
        };
        let expected = if parts.peek().is_some() {
            meta.is_dir()
        } else {
            // The size first: a file that grew to gigabytes is not read to be refused.
            meta.is_file() && meta.len() == file.size
        };
        if !expected {
            return Err("it changed since the plan was made; plan again".to_string());
        }
    }
    let bytes = fs::read(&path).map_err(|e| format!("it cannot be read: {e}"))?;
    if sha256_hex(&bytes) != file.sha256 {
        return Err("it changed since the plan was made; plan again".to_string());
    }
    Ok(bytes)
}

/// What the vault holds where `file` would go.
fn destination(
    file: &PlannedFile,
    vault: &Path,
    manifest: &Manifest,
    listings: &mut Listings,
) -> Result<Outcome, String> {
    if let Some(imported) = manifest.files.get(&file.destination)
        && imported.sha256 != file.sha256
    {
        return Ok(refused(
            "an earlier import copied another version of it, and sources never change; to keep both, plan under another name",
        ));
    }
    let mut path = vault.to_path_buf();
    let mut parts = file.destination.split('/').peekable();
    while let Some(part) = parts.next() {
        if let Some(other) = listings.other_spelling(&path, part)? {
            return Ok(refused(format!(
                "the vault has {other:?} where this needs {part:?}: the names differ only in letter case or accents"
            )));
        }
        path.push(part);
        let meta = match fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Outcome::Copy),
            Err(e) => return Err(at(&path, &e)),
        };
        if parts.peek().is_some() {
            if !meta.is_dir() {
                return Ok(refused(format!(
                    "{part:?} in the vault is not a plain directory"
                )));
            }
        } else if !meta.is_file() {
            return Ok(refused("the vault has something other than a file there"));
        } else if meta.len() != file.size
            || sha256_hex(&fs::read(&path).map_err(|e| at(&path, &e))?) != file.sha256
        {
            return Ok(refused(
                "the vault already has a file there with other content, and sources never change; to keep both, plan under another name",
            ));
        }
    }
    Ok(Outcome::Present)
}

/// The names in the directories of the vault, by [`fold`], each directory read once.
#[derive(Default)]
struct Listings(HashMap<PathBuf, HashMap<String, Vec<String>>>);

impl Listings {
    /// An entry of `dir` that some file systems take for `name`, though it is spelled
    /// another way.
    fn other_spelling(&mut self, dir: &Path, name: &str) -> Result<Option<String>, String> {
        if !self.0.contains_key(dir) {
            let mut names: HashMap<String, Vec<String>> = HashMap::new();
            match fs::read_dir(dir) {
                Ok(entries) => {
                    for entry in entries {
                        let name = entry.map_err(|e| at(dir, &e))?.file_name();
                        let name = name.to_string_lossy().into_owned();
                        names.entry(fold(&name)).or_default().push(name);
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => return Err(at(dir, &e)),
            }
            self.0.insert(dir.to_path_buf(), names);
        }
        let same = self.0[dir].get(&fold(name));
        Ok(same.and_then(|names| names.iter().find(|n| *n != name).cloned()))
    }
}

/// The planner's `fold`: equal for names that a file system may hold to be one.
fn fold(name: &str) -> String {
    name.nfd()
        .flat_map(char::to_lowercase)
        .flat_map(char::to_uppercase)
        .flat_map(char::to_lowercase)
        .nfd()
        .collect()
}

// ---------------------------------------------------------------------------
// Copying
// ---------------------------------------------------------------------------

/// Copies the files whose outcome is [`Outcome::Copy`], then writes the manifest. True
/// when the manifest changed.
///
/// Stopped at any moment, it leaves whole notes and at most one temporary file, which
/// the server does not read. The next run removes that file, finds the notes in place,
/// copies the rest and ends with the same files as a run that was never stopped.
pub fn copy(plan: &Plan, work: &Work, collection: &Path, vault: &Path) -> Result<bool, String> {
    clear_leftovers(plan, work, vault)?;
    let mut done = 0;
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        if *outcome == Outcome::Copy {
            copy_one(file, collection, vault).map_err(|why| {
                format!(
                    "stopped at {:?}: {why}\n{done} files were copied before it. They are whole; run the same command again to go on.",
                    file.source
                )
            })?;
            done += 1;
        }
    }
    write_manifest(plan, work, vault)
}

/// Removes the temporary file of a stopped run from every directory this run may write
/// to. The vault is locked, so no other run is using one.
fn clear_leftovers(plan: &Plan, work: &Work, vault: &Path) -> Result<(), String> {
    let mut dirs = BTreeSet::from([vault.join(&plan.subtree)]);
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        // The directories of a refused file may be links to elsewhere.
        if !matches!(outcome, Outcome::Refused(_)) {
            let path = vault.join(&file.destination);
            dirs.extend(path.parent().map(Path::to_path_buf));
        }
    }
    for dir in dirs {
        let temp = dir.join(TEMPORARY);
        clear(&temp).map_err(|e| at(&temp, &e))?;
    }
    Ok(())
}

fn clear(temp: &Path) -> io::Result<()> {
    match fs::remove_file(temp) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

fn copy_one(file: &PlannedFile, collection: &Path, vault: &Path) -> Result<(), String> {
    // Read and compared again: the file may have changed since it was checked.
    let bytes = read_source(file, collection)?;
    let target = vault.join(&file.destination);
    let dir = make_dirs(vault, &file.destination)?;
    // Linking fails when anything is at the target, so no file is ever replaced.
    let result = with_temporary(&dir, &bytes, |temp| fs::hard_link(temp, &target));
    match result {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
            Err("a file appeared at its place in the vault".to_string())
        }
        other => other.map_err(|e| at(&target, &e)),
    }
}

/// The directory `destination` goes into, made where it is missing. A link on the way is
/// refused, as it could lead out of the vault.
fn make_dirs(vault: &Path, destination: &str) -> Result<PathBuf, String> {
    let mut dir = vault.to_path_buf();
    let (parents, _) = destination.rsplit_once('/').unwrap_or_default();
    for part in parents.split('/') {
        let parent = dir.clone();
        dir.push(part);
        match create_private_dir(&dir) {
            Ok(()) => sync(&parent).map_err(|e| at(&parent, &e))?,
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
                if !fs::symlink_metadata(&dir).is_ok_and(|meta| meta.is_dir()) {
                    return Err(format!("{} is not a plain directory", dir.display()));
                }
            }
            Err(e) => return Err(at(&dir, &e)),
        }
    }
    Ok(dir)
}

/// Writes `bytes` to a temporary file in `dir`, lets `place` put it where it belongs,
/// and flushes both to disk. One name serves every file, because the vault is locked: a
/// file by that name is what a stopped run left.
fn with_temporary(
    dir: &Path,
    bytes: &[u8],
    place: impl FnOnce(&Path) -> io::Result<()>,
) -> io::Result<()> {
    let temp = dir.join(TEMPORARY);
    clear(&temp)?;
    let mut file = new_private_file(&temp)?;
    let result = file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .and_then(|()| place(&temp));
    clear(&temp)?;
    result?;
    sync(dir)
}

fn sync(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}

// ---------------------------------------------------------------------------
// The manifest
// ---------------------------------------------------------------------------

/// The manifest of the subtree, empty when there is none.
fn read_manifest(plan: &Plan, vault: &Path) -> Result<Manifest, String> {
    let path = vault.join(&plan.subtree).join(MANIFEST);
    match fs::symlink_metadata(&path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            return Ok(Manifest {
                version: 1,
                subtree: plan.subtree.clone(),
                files: BTreeMap::new(),
            });
        }
        Err(e) => return Err(at(&path, &e)),
        Ok(_) => {}
    }
    let unusable = |why: String| {
        format!(
            "{} is not a manifest this program wrote ({why}); move it away or plan under another name",
            path.display()
        )
    };
    let bytes = fs::read(&path).map_err(|e| at(&path, &e))?;
    let manifest: Manifest = serde_json::from_slice(&bytes).map_err(|e| unusable(e.to_string()))?;
    if manifest.version != 1 || manifest.subtree != plan.subtree {
        return Err(unusable(format!(
            "version {}, {}",
            manifest.version, manifest.subtree
        )));
    }
    Ok(manifest)
}

/// Adds the files of the plan that are now in the vault to the manifest. It is written
/// last, so a file it names was in the vault.
fn write_manifest(plan: &Plan, work: &Work, vault: &Path) -> Result<bool, String> {
    let mut manifest = work.manifest.clone();
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        if !matches!(outcome, Outcome::Refused(_)) {
            manifest.files.insert(
                file.destination.clone(),
                Imported {
                    size: file.size,
                    sha256: file.sha256.clone(),
                },
            );
        }
    }
    if manifest == work.manifest {
        return Ok(false);
    }
    let mut bytes = serde_json::to_vec_pretty(&manifest).map_err(|e| e.to_string())?;
    bytes.push(b'\n');
    let destination = format!("{}/{MANIFEST}", plan.subtree);
    let path = vault.join(&destination);
    let dir = make_dirs(vault, &destination)?;
    with_temporary(&dir, &bytes, |temp| fs::rename(temp, &path)).map_err(|e| at(&path, &e))?;
    Ok(true)
}
