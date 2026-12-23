//! What may be copied, and the copying. A source is immutable once it is in a vault, so
//! nothing here replaces a note: a file is written where nothing is, or not at all.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use exograph::util::{create_private_dir, new_private_file, random_hex, sha256_hex};
use serde::{Deserialize, Serialize};
use unicode_normalization::UnicodeNormalization;

use super::plan::{Plan, PlannedFile, Status};

/// The server reads no larger note (`MAX_NOTE_BYTES` of src/vault/index.rs).
pub const MAX_NOTE_BYTES: u64 = 8 * 1024 * 1024;
/// Beside the copied notes. It does not end in `.md`, so the server does not index it
/// and no note of a collection can have its name.
pub const MANIFEST: &str = "import-manifest.json";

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
    /// The bytes `manifest` was read from; `None` when there was no file.
    manifest_file: Option<Vec<u8>>,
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

/// The two directories, as absolute paths, when they can be used together. A link
/// anywhere in either is refused, as the planner refuses it.
pub fn directories(collection: &Path, vault: &Path) -> Result<(PathBuf, PathBuf), String> {
    let plain = |path: &Path| {
        let mut dir = PathBuf::new();
        for part in path.components() {
            dir.push(part);
            let meta = fs::symlink_metadata(&dir).map_err(|e| at(path, &e))?;
            if !meta.is_dir() {
                return Err(format!(
                    "{} is not a plain directory, reached without symbolic links",
                    path.display()
                ));
            }
        }
        dir.canonicalize().map_err(|e| at(path, &e))
    };
    let (collection, vault) = (plain(collection)?, plain(vault)?);
    if collection.starts_with(&vault) || vault.starts_with(&collection) {
        return Err("the collection and the vault must not contain one another".to_string());
    }
    // Also when it is a link: refusing a vault is the safe mistake.
    if fs::symlink_metadata(vault.join("exograph.toml")).is_ok() {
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
    let mut listings = Listings::default();
    let (manifest, manifest_file) = read_manifest(plan, vault, &mut listings)?;
    let mut spellings: HashMap<String, BTreeSet<&str>> = HashMap::new();
    let planned = plan.files.iter().map(|file| &file.destination);
    for prefix in planned
        .chain(manifest.files.keys())
        .flat_map(|p| prefixes(p))
    {
        spellings.entry(fold(prefix)).or_default().insert(prefix);
    }
    let mut outcomes = Vec::with_capacity(plan.files.len());
    for file in &plan.files {
        // The planner says so too, unless its plan was edited.
        let twice = prefixes(&file.destination).any(|p| spellings[&fold(p)].len() > 1);
        let first = file.source.split('/').next().unwrap_or_default();
        let takes_manifest = fold(first) == fold(MANIFEST);
        outcomes.push(if twice || file.status == Status::CaseCollision {
            refused(format!(
                "its name differs only in letter case or Unicode form from another ({}); rename one of them and plan again",
                file.reason.as_deref().unwrap_or("in the plan or an earlier import")
            ))
        } else if file.status == Status::Blocked {
            refused(format!(
                "something else is in the way ({})",
                file.reason.as_deref().unwrap_or("see the plan")
            ))
        } else if takes_manifest {
            refused(format!(
                "{MANIFEST} is the name of the import's own record; rename the directory and plan again"
            ))
        } else {
            match read_source(file, collection) {
                Ok(bytes) => destination(file, &bytes, vault, &manifest, &mut listings)?,
                Err(why) => refused(why),
            }
        });
    }
    Ok(Work {
        outcomes,
        manifest,
        manifest_file,
    })
}

/// Each directory of a path, from the top, and then the path itself.
fn prefixes(path: &str) -> impl Iterator<Item = &str> {
    path.match_indices('/')
        .map(|(i, _)| &path[..i])
        .chain([path])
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

/// What the vault holds where `file`, whose bytes are given, would go.
fn destination(
    file: &PlannedFile,
    bytes: &[u8],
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
    let path = vault.join(&file.destination);
    match spot(vault, &file.destination, listings)? {
        Spot::Taken(why) | Spot::NoWay(why) => Ok(refused(why)),
        Spot::File(size) => {
            // The size first, so that a huge file is not read to be refused.
            if size == file.size && fs::read(&path).map_err(|e| at(&path, &e))? == bytes {
                Ok(Outcome::Present)
            } else {
                Ok(refused(
                    "the vault already has a file there with other content, and sources never change; to keep both, plan under another name",
                ))
            }
        }
        Spot::Free => Ok(Outcome::Copy),
    }
}

/// What is at a path of the vault.
enum Spot {
    Free,
    /// An ordinary file of this size, reached through ordinary directories.
    File(u64),
    /// Something else, and what.
    Taken(String),
    /// A directory on the way is not one, or is spelled another way.
    NoWay(String),
}

fn spot(vault: &Path, rel: &str, listings: &mut Listings) -> Result<Spot, String> {
    let mut path = vault.to_path_buf();
    let mut parts = rel.split('/').peekable();
    while let Some(part) = parts.next() {
        if let Some(other) = listings.other_spelling(&path, part)? {
            let why = format!(
                "the vault has {other:?} where this needs {part:?}: the names differ only in letter case or Unicode form"
            );
            return Ok(if parts.peek().is_none() {
                Spot::Taken(why)
            } else {
                Spot::NoWay(why)
            });
        }
        path.push(part);
        let meta = match fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Spot::Free),
            Err(e) => return Err(at(&path, &e)),
        };
        if parts.peek().is_none() {
            return Ok(if meta.is_file() {
                Spot::File(meta.len())
            } else {
                Spot::Taken("the vault has something other than a file there".to_string())
            });
        }
        if !meta.is_dir() {
            return Ok(Spot::NoWay(format!(
                "{part:?} in the vault is not a plain directory"
            )));
        }
    }
    Ok(Spot::Free)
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
/// the server does not read. The next run finds the notes in place, copies the rest and
/// ends with the same notes and manifest as a run that was never stopped. It leaves the
/// temporary file: nothing proves whose it is.
pub fn copy(plan: &Plan, work: &Work, collection: &Path, vault: &Path) -> Result<bool, String> {
    let mut done = 0;
    for (file, outcome) in plan.files.iter().zip(&work.outcomes) {
        let result = match outcome {
            Outcome::Refused(_) => continue,
            Outcome::Present => still_there(file, collection, vault),
            Outcome::Copy => copy_one(file, collection, vault).inspect(|()| done += 1),
        };
        result.map_err(|why| {
            format!(
                "stopped at {:?}: {why}\n{done} files were copied before it, and they are whole. Run the same command again to go on; if a file changed, plan again first.",
                file.source
            )
        })?;
    }
    write_manifest(plan, work, vault)
}

fn copy_one(file: &PlannedFile, collection: &Path, vault: &Path) -> Result<(), String> {
    // Read and compared again: the file may have changed since it was checked.
    let bytes = read_source(file, collection)?;
    let target = vault.join(&file.destination);
    make_dirs(vault, &file.destination)?;
    // Linking fails when anything is at the target, so no file is ever replaced.
    let place = |temp: &Path| fs::hard_link(temp, &target);
    match with_temporary(&target, &bytes, place) {
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {
            Err(format!("a file appeared in the vault: {e}"))
        }
        other => other.map_err(|e| at(&target, &e)),
    }
}

/// The manifest will say that the vault holds what the collection has, so a note that
/// was in place is compared once more.
fn still_there(file: &PlannedFile, collection: &Path, vault: &Path) -> Result<(), String> {
    let bytes = read_source(file, collection)?;
    let path = vault.join(&file.destination);
    let is_file = fs::symlink_metadata(&path).is_ok_and(|meta| meta.is_file());
    if is_file && fs::read(&path).is_ok_and(|there| there == bytes) {
        return Ok(());
    }
    Err("its copy in the vault changed or went away meanwhile".to_string())
}

/// Makes the directories `destination` goes into where they are missing. A link on the
/// way is refused, as it could lead out of the vault.
fn make_dirs(vault: &Path, destination: &str) -> Result<(), String> {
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
    Ok(())
}

/// Writes `bytes` to a temporary file beside `target`, lets `place` put it there, and
/// flushes both to disk. The name is random and new, and the server does not read it.
fn with_temporary(
    target: &Path,
    bytes: &[u8],
    place: impl FnOnce(&Path) -> io::Result<()>,
) -> io::Result<()> {
    let temp = target.with_file_name(format!(".import-{}.tmp", random_hex(8)?));
    let mut file = new_private_file(&temp)?;
    let result = file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .and_then(|()| place(&temp));
    match fs::remove_file(&temp) {
        // Renamed into place.
        Err(e) if e.kind() == io::ErrorKind::NotFound => {}
        removed => removed?,
    }
    result?;
    target.parent().map_or(Ok(()), sync)
}

fn sync(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}

// ---------------------------------------------------------------------------
// The manifest
// ---------------------------------------------------------------------------

/// The manifest of the subtree and the bytes of its file; empty when there is none.
fn read_manifest(
    plan: &Plan,
    vault: &Path,
    listings: &mut Listings,
) -> Result<(Manifest, Option<Vec<u8>>), String> {
    let empty = Manifest {
        version: 1,
        subtree: plan.subtree.clone(),
        files: BTreeMap::new(),
    };
    let rel = format!("{}/{MANIFEST}", plan.subtree);
    let path = vault.join(&rel);
    let unusable = |why: String| {
        format!(
            "{} is not a manifest this program wrote ({why}); move it away or plan under another name",
            path.display()
        )
    };
    match spot(vault, &rel, listings)? {
        // Every file is refused for the same reason, and says so.
        Spot::Free | Spot::NoWay(_) => return Ok((empty, None)),
        Spot::Taken(why) => return Err(unusable(why)),
        Spot::File(_) => {}
    }
    let bytes = fs::read(&path).map_err(|e| at(&path, &e))?;
    let manifest: Manifest = serde_json::from_slice(&bytes).map_err(|e| unusable(e.to_string()))?;
    if manifest.version != 1 || manifest.subtree != plan.subtree {
        return Err(unusable(format!(
            "version {}, {}",
            manifest.version, manifest.subtree
        )));
    }
    // It is rewritten when files are added, which must not lose anything it holds.
    if manifest.to_bytes()? != bytes {
        return Err(unusable("it was edited".to_string()));
    }
    Ok((manifest, Some(bytes)))
}

impl Manifest {
    fn to_bytes(&self) -> Result<Vec<u8>, String> {
        let mut bytes = serde_json::to_vec_pretty(self).map_err(|e| e.to_string())?;
        bytes.push(b'\n');
        Ok(bytes)
    }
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
    let bytes = manifest.to_bytes()?;
    let destination = format!("{}/{MANIFEST}", plan.subtree);
    let path = vault.join(&destination);
    make_dirs(vault, &destination)?;
    let place = |temp: &Path| match &work.manifest_file {
        // Fails when one appeared since the check.
        None => fs::hard_link(temp, &path),
        Some(checked) if fs::read(&path)? == *checked => fs::rename(temp, &path),
        Some(_) => Err(io::Error::other("it changed during the copy")),
    };
    with_temporary(&path, &bytes, place).map_err(|e| {
        let why = at(&path, &e);
        format!("the notes are copied, but not the manifest: {why}\nRun the same command again.")
    })?;
    Ok(true)
}
