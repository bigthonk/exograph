//! What may be copied, and the copying. A source is immutable once it is in a vault, so
//! nothing here replaces a note: a file is written where nothing is, or not at all.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use exo_hash::{is_lower_hex, sha256_hex};
use exo_write::fsio::{create_private_dir, new_private_file, random_hex};
use serde::{Deserialize, Serialize};
use unicode_normalization::UnicodeNormalization;

use super::mounts::{self, Mounts, System};
use super::plan::{Plan, PlannedFile, Status};

pub use exo_write::validate::MAX_NOTE_BYTES;

/// What happens to one file of the plan.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Outcome {
    Copy,
    /// The vault holds these very bytes at this path.
    Present,
    Refused(String),
}

/// The checked plan: an outcome for each of its files, in its order.
pub struct Work<'a> {
    pub outcomes: Vec<Outcome>,
    mounts: &'a dyn Mounts,
}

impl Work<'_> {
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

/// The record of one import, `import-<checksum>.json` beside the notes: the notes it put,
/// or found, in the vault. It holds no time and no path of the machine, so the same notes
/// give the same bytes. It is named by the checksum of those bytes and never rewritten:
/// an import of other notes has a record of its own. The server does not index it, as the
/// name does not end in `.md`.
#[derive(Debug, Serialize, Deserialize)]
struct Manifest {
    version: u32,
    subtree: String,
    /// By path in the vault.
    files: BTreeMap<String, Imported>,
}

#[derive(Debug, Serialize, Deserialize)]
struct Imported {
    size: u64,
    sha256: String,
}

fn manifest_name(bytes: &[u8]) -> String {
    format!("import-{}.json", &sha256_hex(bytes)[..16])
}

/// True for a name a manifest can have, in any spelling.
fn is_manifest_name(name: &str) -> bool {
    fold(name)
        .strip_prefix("import-")
        .and_then(|rest| rest.strip_suffix(".json"))
        .is_some_and(|sum| sum.len() == 16 && is_lower_hex(sum))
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
pub fn check(plan: &Plan, collection: &Path, vault: &Path) -> Result<Work<'static>, String> {
    check_with(&System, plan, collection, vault)
}

pub fn check_with<'a>(
    mounts: &'a dyn Mounts,
    plan: &Plan,
    collection: &Path,
    vault: &Path,
) -> Result<Work<'a>, String> {
    let mut checks = Checks::new(mounts, plan, collection, vault)?;
    let mut outcomes = Vec::with_capacity(plan.files.len());
    for file in &plan.files {
        outcomes.push(checks.outcome(file, collection, vault)?);
    }
    Ok(Work { outcomes, mounts })
}

/// What the files of a plan are checked against.
struct Checks<'a> {
    listings: Listings<'a>,
    history: History,
    /// The spellings of each path and directory the plan has, by [`fold`].
    spellings: HashMap<String, BTreeSet<&'a str>>,
}

impl<'a> Checks<'a> {
    fn new(
        mounts: &'a dyn Mounts,
        plan: &'a Plan,
        collection: &Path,
        vault: &Path,
    ) -> Result<Checks<'a>, String> {
        // The paths were compared, but a file system can take two spellings for one name.
        if is_or_holds(collection, vault)? || is_or_holds(vault, collection)? {
            return Err("the collection and the vault must not contain one another".to_string());
        }
        if let Some(ours) = mounts::meeting(mounts, collection, vault)? {
            return Err(format!(
                "{} and {} are one place, or one is in the other, through a mount; a copy could write to the originals",
                ours.display(),
                vault.display()
            ));
        }
        let mut listings = Listings {
            mounts,
            own: mounts.id_of(vault)?,
            names: HashMap::new(),
            elsewhere: HashMap::new(),
        };
        let history = History::read(plan, vault, &mut listings)?;
        let mut spellings: HashMap<String, BTreeSet<&str>> = HashMap::new();
        for prefix in plan.files.iter().flat_map(|f| prefixes(&f.destination)) {
            spellings.entry(fold(prefix)).or_default().insert(prefix);
        }
        Ok(Checks {
            listings,
            history,
            spellings,
        })
    }

    fn outcome(
        &mut self,
        file: &PlannedFile,
        collection: &Path,
        vault: &Path,
    ) -> Result<Outcome, String> {
        // The planner says so too, unless its plan was edited.
        let twice = prefixes(&file.destination).any(|p| self.spellings[&fold(p)].len() > 1);
        if twice || file.status == Status::CaseCollision {
            return Ok(refused(format!(
                "its name differs only in letter case or Unicode form from another ({}); rename one of them and plan again",
                file.reason.as_deref().unwrap_or("both are in the plan")
            )));
        }
        if file.status == Status::Blocked {
            return Ok(refused(format!(
                "something else is in the way ({})",
                file.reason.as_deref().unwrap_or("see the plan")
            )));
        }
        if file.source.split('/').next().is_some_and(is_manifest_name) {
            return Ok(refused(
                "its directory has a name that this program keeps for its own records; rename it and plan again",
            ));
        }
        if let Some(why) = self.history.objects(file) {
            return Ok(refused(why));
        }
        match read_source(file, collection) {
            Ok(bytes) => Ok(self.destination(file, &bytes, vault)),
            Err(why) => Ok(refused(why)),
        }
    }

    /// What the vault holds where `file`, whose bytes are given, would go.
    fn destination(&mut self, file: &PlannedFile, bytes: &[u8], vault: &Path) -> Outcome {
        let path = vault.join(&file.destination);
        let meta = match spot(vault, &file.destination, &mut self.listings) {
            Spot::Free => return Outcome::Copy,
            Spot::NoWay(why) | Spot::Unknown(why) => return refused(why),
            Spot::Directory | Spot::Other => {
                return refused("the vault has something other than a file there");
            }
            Spot::File(meta) => meta,
        };
        // The size first, so that a huge file is not read to be refused.
        let there = if meta.len() == file.size {
            match self.listings.is_elsewhere(&path) {
                Ok(false) => fs::read(&path).map_err(|e| e.to_string()),
                Ok(true) => return refused(ELSEWHERE),
                Err(why) => Err(why),
            }
        } else {
            Ok(Vec::new())
        };
        match there {
            Err(e) => refused(format!(
                "the vault has a file there that cannot be read: {e}"
            )),
            Ok(there) if meta.len() != file.size || there != bytes => refused(
                "the vault already has a file there with other content, and sources never change; to keep both, plan under another name",
            ),
            Ok(_) if has_other_names(&path, &meta, &mut self.listings) => refused(
                "the vault's file there has another name somewhere (a hard link), so an edit under that name would change it too; replace it with a copy",
            ),
            Ok(_) => Outcome::Present,
        }
    }
}

/// What earlier imports into the subtree brought, from their manifests: each note and each
/// directory, by [`fold`] of the path. A source never changes, so this holds even for
/// notes deleted since.
#[derive(Default)]
struct History(HashMap<String, Record>);

/// A path as it was spelled, and the checksum of a note or `None` for a directory.
type Record = (String, Option<String>);

/// The records of a note and of the directories it is in.
fn records(path: &str, sha256: &str) -> impl Iterator<Item = (String, Record)> {
    prefixes(path).map(move |prefix| {
        let sha256 = (prefix == path).then(|| sha256.to_string());
        (fold(prefix), (prefix.to_string(), sha256))
    })
}

impl History {
    fn read(plan: &Plan, vault: &Path, listings: &mut Listings<'_>) -> Result<History, String> {
        let mut history = History::default();
        // With something else in place of the directory every file is refused, and says so.
        match spot(vault, &plan.subtree, listings) {
            Spot::Directory => {}
            // There may be manifests that this look did not find.
            Spot::Unknown(why) => return Err(why),
            Spot::Free | Spot::File(_) | Spot::Other | Spot::NoWay(_) => return Ok(history),
        }
        let dir = vault.join(&plan.subtree);
        let mut entries = fs::read_dir(&dir)
            .and_then(|dir| dir.collect::<io::Result<Vec<_>>>())
            .map_err(|e| at(&dir, &e))?;
        entries.sort_by_key(fs::DirEntry::file_name);
        for entry in entries {
            let name = entry.file_name().to_string_lossy().into_owned();
            if is_manifest_name(&name) {
                let manifest = read_manifest(&entry.path(), &name, plan, listings)?;
                let files = manifest.files.iter();
                for (folded, record) in files.flat_map(|(path, i)| records(path, &i.sha256)) {
                    // Two vaults that were merged can each have a true manifest.
                    if history.0.get(&folded).is_some_and(|other| *other != record) {
                        return Err(format!(
                            "the manifests in {} disagree about {:?}; keep those of one import, or plan under another name",
                            dir.display(),
                            record.0
                        ));
                    }
                    history.0.insert(folded, record);
                }
            }
        }
        Ok(history)
    }

    /// Why `file` cannot join what was imported before.
    fn objects(&self, file: &PlannedFile) -> Option<String> {
        records(&file.destination, &file.sha256).find_map(|(folded, record)| {
            let other = self.0.get(&folded).filter(|other| **other != record)?;
            Some(if other.0 != record.0 {
                format!(
                    "an earlier import has {:?} where this needs {:?}: the names differ only in letter case or Unicode form",
                    other.0, record.0
                )
            } else if other.1.is_some() && record.1.is_some() {
                "an earlier import copied another version of it, and sources never change; to keep both, plan under another name".to_string()
            } else {
                "an earlier import has a note where this needs a directory, or a directory where this is a note".to_string()
            })
        })
    }
}

fn read_manifest(
    path: &Path,
    name: &str,
    plan: &Plan,
    listings: &mut Listings<'_>,
) -> Result<Manifest, String> {
    let unusable = |why: &str| {
        format!(
            "{} is not a manifest this program wrote ({why}); move it away or plan under another name",
            path.display()
        )
    };
    let meta = fs::symlink_metadata(path).map_err(|e| at(path, &e))?;
    if !meta.is_file() {
        return Err(unusable("it is not an ordinary file"));
    }
    if listings.is_elsewhere(path)? {
        return Err(unusable(ELSEWHERE));
    }
    if has_other_names(path, &meta, listings) {
        return Err(unusable("it has another name somewhere, a hard link"));
    }
    let bytes = fs::read(path).map_err(|e| at(path, &e))?;
    if manifest_name(&bytes) != name {
        return Err(unusable("its content does not match its name"));
    }
    let manifest: Manifest =
        serde_json::from_slice(&bytes).map_err(|e| unusable(&e.to_string()))?;
    if manifest.version != 1 || manifest.subtree != plan.subtree {
        return Err(unusable("it has another version or place"));
    }
    Ok(manifest)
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

/// Whether `inner` is the directory `outer`, or in it, by the device and inode of each
/// directory on the way.
#[cfg(unix)]
pub fn is_or_holds(outer: &Path, inner: &Path) -> Result<bool, String> {
    use std::os::unix::fs::MetadataExt;
    let id = |dir: &Path| {
        let meta = fs::metadata(dir).map_err(|e| at(dir, &e))?;
        Ok::<_, String>((meta.dev(), meta.ino()))
    };
    let outer = id(outer)?;
    for dir in inner.ancestors() {
        if id(dir)? == outer {
            return Ok(true);
        }
    }
    Ok(false)
}

#[cfg(not(unix))]
pub fn is_or_holds(outer: &Path, inner: &Path) -> Result<bool, String> {
    Ok(inner.starts_with(outer))
}

/// Whether a file has a hard link that this program did not make. The other name may be an
/// original's, and the link count is the only trace of it. A run that was killed right
/// after it put a file in place left its temporary name, and that one does not count.
#[cfg(unix)]
fn has_other_names(path: &Path, meta: &fs::Metadata, listings: &mut Listings<'_>) -> bool {
    use std::os::unix::fs::MetadataExt;
    // A mount shows a file under a name that is not a link to it.
    let mut is_own = |entry: fs::DirEntry| {
        let same = |other: fs::Metadata| (other.dev(), other.ino()) == (meta.dev(), meta.ino());
        is_temporary_name(&entry.file_name().to_string_lossy())
            && fs::symlink_metadata(entry.path()).is_ok_and(same)
            && listings.is_elsewhere(&entry.path()) == Ok(false)
    };
    let mut beside = path.parent().into_iter().flat_map(fs::read_dir).flatten();
    match meta.nlink() {
        0 | 1 => false,
        2 => !beside.any(|entry| entry.is_ok_and(&mut is_own)),
        _ => true,
    }
}

#[cfg(not(unix))]
fn has_other_names(_: &Path, _: &fs::Metadata, _: &mut Listings<'_>) -> bool {
    false
}

/// What is at a path of the vault.
enum Spot {
    Free,
    /// An ordinary file, reached through ordinary directories.
    File(fs::Metadata),
    Directory,
    /// A link, a pipe or the like.
    Other,
    /// The path cannot be used, and why: a directory on the way is not one, or something
    /// on it is spelled another way.
    NoWay(String),
    /// It could not be looked at, and why. Another look may find anything.
    Unknown(String),
}

fn spot(vault: &Path, rel: &str, listings: &mut Listings<'_>) -> Spot {
    let mut path = vault.to_path_buf();
    let mut parts = rel.split('/').peekable();
    while let Some(part) = parts.next() {
        match listings.other_spelling(&path, part) {
            Ok(None) => {}
            Err(why) => return Spot::Unknown(why),
            Ok(Some(other)) => {
                return Spot::NoWay(format!(
                    "the vault has {other:?} where this needs {part:?}: the names differ only in letter case or Unicode form"
                ));
            }
        }
        path.push(part);
        let meta = match fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Spot::Free,
            Err(e) => return Spot::Unknown(at(&path, &e)),
        };
        if meta.is_dir() {
            match listings.is_elsewhere(&path) {
                Ok(false) => {}
                Ok(true) => return Spot::NoWay(format!("{part:?} in the vault: {ELSEWHERE}")),
                Err(why) => return Spot::Unknown(why),
            }
        }
        if parts.peek().is_none() {
            return if meta.is_file() {
                Spot::File(meta)
            } else if meta.is_dir() {
                Spot::Directory
            } else {
                Spot::Other
            };
        }
        if !meta.is_dir() {
            return Spot::NoWay(format!("{part:?} in the vault is not a plain directory"));
        }
    }
    Spot::Free
}

const ELSEWHERE: &str = "something is mounted there, and an import stays on the mount of the vault, as a mount can lead back to the originals";

/// What was learned of the vault's directories, each looked at once.
struct Listings<'a> {
    mounts: &'a dyn Mounts,
    /// The mount the vault is on.
    own: String,
    /// The names in each directory, by [`fold`].
    names: HashMap<PathBuf, HashMap<String, Vec<String>>>,
    elsewhere: HashMap<PathBuf, bool>,
}

impl Listings<'_> {
    /// Whether a file or directory is on another mount than the vault.
    fn is_elsewhere(&mut self, path: &Path) -> Result<bool, String> {
        if let Some(known) = self.elsewhere.get(path) {
            return Ok(*known);
        }
        let elsewhere = self.mounts.id_of(path)? != self.own;
        self.elsewhere.insert(path.to_path_buf(), elsewhere);
        Ok(elsewhere)
    }

    /// An entry of `dir` that some file systems take for `name`, though it is spelled
    /// another way.
    fn other_spelling(&mut self, dir: &Path, name: &str) -> Result<Option<String>, String> {
        if !self.names.contains_key(dir) {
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
            self.names.insert(dir.to_path_buf(), names);
        }
        let same = self.names[dir].get(&fold(name));
        Ok(same.and_then(|names| names.iter().find(|n| *n != name).cloned()))
    }
}

/// The planner's `fold`: equal for names that a file system may hold to be one.
pub fn fold(name: &str) -> String {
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

/// The manifest of a finished import.
pub struct Written {
    /// Its path in the vault.
    pub manifest: String,
    /// False when an earlier import of the same notes left it.
    pub new: bool,
}

/// Copies the files whose outcome is [`Outcome::Copy`], looks at every note again, and
/// then writes the manifest.
///
/// Stopped at any moment, it leaves whole notes and at most one temporary file, which
/// the server does not read. The next run finds the notes in place, copies the rest and
/// ends with the same notes and manifest as a run that was never stopped. It leaves the
/// temporary file: nothing proves whose it is.
pub fn copy(plan: &Plan, work: &Work, collection: &Path, vault: &Path) -> Result<Written, String> {
    let accepted = || {
        let files = plan.files.iter().zip(&work.outcomes);
        files.filter(|(_, outcome)| !matches!(outcome, Outcome::Refused(_)))
    };
    let mut done = 0;
    let stopped = |file: &PlannedFile, why: String, done: usize| {
        format!(
            "stopped at {:?}: {why}\n{done} files were copied and are whole; there is no manifest of this import yet. Run the same command again to go on; if a file changed, plan again first.",
            file.source
        )
    };
    for (file, outcome) in accepted() {
        if *outcome == Outcome::Copy {
            copy_one(file, collection, vault).map_err(|why| stopped(file, why, done))?;
            done += 1;
        }
    }
    // The manifest says that the vault has what the collection has. Someone may have
    // worked in either since the check.
    let mut checks = Checks::new(work.mounts, plan, collection, vault)?;
    let mut files = BTreeMap::new();
    for (file, _) in accepted() {
        match checks.outcome(file, collection, vault)? {
            Outcome::Present => {}
            Outcome::Copy => {
                let why = "its copy in the vault went away meanwhile".to_string();
                return Err(stopped(file, why, done));
            }
            Outcome::Refused(why) => return Err(stopped(file, why, done)),
        }
        let (size, sha256) = (file.size, file.sha256.clone());
        files.insert(file.destination.clone(), Imported { size, sha256 });
    }
    write_manifest(plan, files, vault)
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

fn temporary_name(random: &str) -> String {
    format!(".import-{random}.tmp")
}

fn is_temporary_name(name: &str) -> bool {
    name.strip_prefix(".import-")
        .and_then(|rest| rest.strip_suffix(".tmp"))
        .is_some_and(|random| random.len() == 16 && is_lower_hex(random))
}

/// Writes `bytes` to a temporary file beside `target`, lets `place` put it there, and
/// flushes both to disk. The name is random and new, and the server does not read it. That
/// nobody else moves files under that name in the meantime is taken for granted.
fn with_temporary(
    target: &Path,
    bytes: &[u8],
    place: impl FnOnce(&Path) -> io::Result<()>,
) -> io::Result<()> {
    let suffix =
        random_hex(&mut exo_access::OsRandom, 8).map_err(|e| io::Error::other(e.to_string()))?;
    let temp = target.with_file_name(temporary_name(&suffix));
    let mut file = new_private_file(&temp)?;
    let result = file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .and_then(|()| place(&temp));
    fs::remove_file(&temp)?;
    result?;
    target.parent().map_or(Ok(()), sync)
}

fn sync(dir: &Path) -> io::Result<()> {
    File::open(dir)?.sync_all()
}

fn write_manifest(
    plan: &Plan,
    files: BTreeMap<String, Imported>,
    vault: &Path,
) -> Result<Written, String> {
    let manifest = Manifest {
        version: 1,
        subtree: plan.subtree.clone(),
        files,
    };
    let mut bytes = serde_json::to_vec_pretty(&manifest).map_err(|e| e.to_string())?;
    bytes.push(b'\n');
    let manifest = format!("{}/{}", plan.subtree, manifest_name(&bytes));
    let path = vault.join(&manifest);
    // An earlier import of the same notes left it, unless it was edited just now.
    if fs::symlink_metadata(&path).is_ok_and(|meta| meta.is_file())
        && fs::read(&path).is_ok_and(|there| there == bytes)
    {
        return Ok(Written {
            manifest,
            new: false,
        });
    }
    with_temporary(&path, &bytes, |temp| fs::hard_link(temp, &path)).map_err(|e| {
        let why = at(&path, &e);
        format!("the notes are copied, but not the manifest: {why}\nRun the same command again.")
    })?;
    Ok(Written {
        manifest,
        new: true,
    })
}
