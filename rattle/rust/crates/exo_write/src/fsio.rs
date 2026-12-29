//! The file-system edge of a write: private files and directories, the atomic write of
//! a note, the root's write lock, the way from a note path to a file with no link on
//! it, the titles of a vault, and the creation of a vault (`src/vault/append.rs`
//! "Files" and "The target", `src/util.rs` "Private files", `src/vault/index.rs`
//! "Walking the vault").
//!
//! The server runs on Unix: modes are set through `std::os::unix`.

use std::fs::{DirBuilder, File, Metadata, OpenOptions};
use std::io::Write as _;
use std::os::unix::fs::{DirBuilderExt as _, OpenOptionsExt as _, PermissionsExt as _};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use exo_access::RandomSource;
use exo_hash::{hex_encode, is_lower_hex, sha256_hex};
use exo_vault::Layer;
use exo_vault::parse::{classify, title_of};
use exo_vault::path::{is_file_name, is_folder_name};
use exo_vault::text::split_lines;

use crate::error::{Error, Result};
use crate::resolver::{Resolver, Titles, other_in, source_in};
use crate::skeleton::{looks_hidden, looks_like_sources};
use crate::store::Root;
use crate::validate::MAX_NOTE_BYTES;

// ---------------------------------------------------------------------------
// Randomness
// ---------------------------------------------------------------------------

/// `n` random bytes from `random`, as lowercase hex.
pub fn random_hex<R: RandomSource>(random: &mut R, n: usize) -> Result<String> {
    let mut bytes = vec![0u8; n];
    match random.fill(&mut bytes) {
        Ok(()) => Ok(hex_encode(&bytes)),
        Err(exo_access::Error::Internal(m)) => {
            if m.starts_with("the system's random source failed: ") {
                Err(Error::Internal(m))
            } else {
                Err(Error::internal(format!(
                    "the system's random source failed: {m}"
                )))
            }
        }
        Err(e) => Err(Error::internal(format!(
            "the system's random source failed: {e}"
        ))),
    }
}

// ---------------------------------------------------------------------------
// Private files and directories
// ---------------------------------------------------------------------------

/// Creates a new file at `path` for writing, readable and writable by its owner only
/// (0600). Fails with `AlreadyExists` when anything is at `path`, a symbolic link
/// included, which is never followed (`O_CREAT | O_EXCL`).
pub fn new_private_file(path: &Path) -> std::io::Result<File> {
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    options.mode(0o600);
    options.open(path)
}

/// Opens `path` for appending (`O_APPEND`), creating it readable and writable by its
/// owner only (0600) when it does not exist. The file is also open for reading, so the
/// caller can look at what it ends with; every write still lands at its end.
pub fn append_private_file(path: &Path) -> std::io::Result<File> {
    let mut options = OpenOptions::new();
    options.create(true).read(true).append(true);
    options.mode(0o600);
    options.open(path)
}

/// `create_dir_all`, with every directory it creates open to its owner only (0700).
/// Directories that exist are left as they are.
pub fn create_private_dir_all(path: &Path) -> std::io::Result<()> {
    let mut builder = DirBuilder::new();
    builder.recursive(true);
    builder.mode(0o700);
    builder.create(path)
}

/// `create_dir`, the directory open to its owner only (0700).
pub fn create_private_dir(path: &Path) -> std::io::Result<()> {
    let mut builder = DirBuilder::new();
    builder.mode(0o700);
    builder.create(path)
}

/// The entries of the directory `dir`, if it can also be entered. A directory that may
/// be read but not searched lists its names, yet nothing in it can be looked at; it is
/// refused here as one that cannot be listed.
pub fn read_dir_entered(dir: &Path) -> std::io::Result<std::fs::ReadDir> {
    let entries = std::fs::read_dir(dir)?;
    std::fs::symlink_metadata(dir.join("."))?;
    Ok(entries)
}

/// True when `path` is a symbolic link, dangling or not.
pub fn is_link(path: &Path) -> bool {
    match std::fs::symlink_metadata(path) {
        Ok(meta) => meta.file_type().is_symlink(),
        Err(_) => false,
    }
}

fn not_found(e: &std::io::Error) -> bool {
    e.kind() == std::io::ErrorKind::NotFound
}

/// `<vault>/.exograph/<parts...>`, after making sure that no directory on the way from
/// the vault is a symbolic link: a vault pulled from elsewhere can hold links, and
/// nothing is read from or written to a place outside the vault. With `create`,
/// directories that do not exist are created, private to their owner.
pub fn internal_dir(root: &Root<'_>, parts: &[&str], create: bool) -> Result<PathBuf> {
    let vault = root.vault_dir();
    if create {
        if let Err(e) = create_private_dir_all(&vault) {
            return Err(Error::io(format!("create {}", vault.display()), e));
        }
    }
    internal_dir_in(vault, parts, create)
}

/// [`internal_dir`] for the vault at `vault`.
pub fn internal_dir_in(vault: PathBuf, parts: &[&str], create: bool) -> Result<PathBuf> {
    // The way to the vault may pass through links above its directory: where those
    // live is the owner's choice. The vault directory itself is not a link.
    let mut current = match std::fs::canonicalize(&vault) {
        Ok(real) => real,
        Err(_) => vault,
    };
    let mut shown = String::from("vault");
    let mut all: Vec<&str> = Vec::with_capacity(parts.len() + 1);
    all.push(".exograph");
    for part in parts {
        all.push(part);
    }
    for part in all {
        current.push(part);
        shown.push('/');
        shown.push_str(part);
        match std::fs::symlink_metadata(&current) {
            Ok(meta) => {
                if meta.file_type().is_symlink() {
                    return Err(Error::refused(format!(
                        "{shown} is a symbolic link; author records and the write log are only read and written inside the vault"
                    )));
                }
                if !meta.is_dir() {
                    return Err(Error::refused(format!("{shown} is not a directory")));
                }
            }
            Err(e) => {
                if !not_found(&e) {
                    return Err(Error::io(format!("look at {shown}"), e));
                }
                if !create {
                    continue;
                }
                if let Err(e) = create_private_dir(&current) {
                    if e.kind() != std::io::ErrorKind::AlreadyExists {
                        return Err(Error::io(format!("create {shown}"), e));
                    }
                }
            }
        }
    }
    Ok(current)
}

// ---------------------------------------------------------------------------
// Writing a file whole
// ---------------------------------------------------------------------------

/// The longest file name the server makes, in bytes.
pub const MAX_FILE_NAME_BYTES: usize = 255;
/// How many random hex digits end a temporary name.
pub const TEMP_RANDOM_HEX: usize = 16;
/// What a temporary name adds to its stem at most: `.`, `.`, a 12-digit session, `-`,
/// the random digits and `.tmp`.
pub const TEMP_NAME_EXTRA: usize = 1 + 1 + 12 + 1 + TEMP_RANDOM_HEX + 4;
/// What the stem of a temporary name starts with when the file's own name is too long
/// to be part of it.
pub const LONG_NAME_MARKER: &str = "exograph-";

/// True when `tag` may be the tag of a temporary name: a session (12 lowercase hex
/// digits) or `author`.
pub fn is_temp_tag(tag: &str) -> bool {
    tag == "author" || (tag.len() == 12 && is_lower_hex(tag))
}

/// The stem of the temporary names of a file called `name`: `name` itself, or, when
/// that would make a temporary name longer than a file name may be, the marker and 16
/// hex digits of the name's SHA-256.
pub fn temp_stem(name: &str) -> String {
    if name.len() + TEMP_NAME_EXTRA <= MAX_FILE_NAME_BYTES {
        return name.to_string();
    }
    let digest = sha256_hex(name.as_bytes());
    let short = match digest.get(..16) {
        Some(short) => short,
        None => digest.as_str(),
    };
    format!("{LONG_NAME_MARKER}{short}")
}

/// True when `candidate` is a temporary name the server gives a write of a file whose
/// [`temp_stem`] is `stem`: exactly `.<stem>.<tag>-<16 lowercase hex digits>.tmp`.
pub fn is_temp_name_of(candidate: &str, stem: &str) -> bool {
    let rest = match candidate.strip_prefix('.') {
        Some(rest) => rest,
        None => return false,
    };
    let rest = match rest.strip_prefix(stem) {
        Some(rest) => rest,
        None => return false,
    };
    let rest = match rest.strip_prefix('.') {
        Some(rest) => rest,
        None => return false,
    };
    let rest = match rest.strip_suffix(".tmp") {
        Some(rest) => rest,
        None => return false,
    };
    match rest.split_once('-') {
        Some((tag, random)) => {
            is_temp_tag(tag) && random.len() == TEMP_RANDOM_HEX && is_lower_hex(random)
        }
        None => false,
    }
}

/// Git pathspecs that leave out every name of the shape [`write_atomically`] gives a
/// temporary file, in any directory of a vault. A hosted commit stages the vault with
/// these, so a file a killed writer left behind never enters the vault's history.
pub fn temp_name_excludes() -> [String; 2] {
    let random = "[0-9a-f]".repeat(TEMP_RANDOM_HEX);
    let session = "[0-9a-f]".repeat(12);
    [
        format!(":(exclude,glob)**/.*.{session}-{random}.tmp"),
        format!(":(exclude,glob)**/.*.author-{random}.tmp"),
    ]
}

/// Writes `bytes` to `path` through a temporary file in the same directory that is
/// flushed (`fsync`) and then renamed over it, and flushes the directory: a reader sees
/// the old content or the new, never a part, and after the call returns a crash keeps
/// the new.
///
/// The temporary name is `.<stem>.<tag>-<16 random hex digits>.tmp`. `tag` is the
/// writer's session or `author`. The file is created only if no entry of that name
/// exists (`O_EXCL`), which also refuses a symbolic link planted there, and readable
/// by its owner only. Temporary files of the same target that an earlier, killed
/// writer left are removed first.
pub fn write_atomically<R: RandomSource>(
    path: &Path,
    bytes: &[u8],
    tag: &str,
    random: &mut R,
) -> Result<()> {
    if !is_temp_tag(tag) {
        return Err(Error::internal(format!(
            "{tag:?} is not a session or `author`, so it cannot tag a temporary name"
        )));
    }
    let dir = match path.parent() {
        Some(dir) => dir,
        None => {
            return Err(Error::internal(format!(
                "{} has no directory",
                path.display()
            )));
        }
    };
    let name = match path.file_name() {
        Some(name) => name.to_string_lossy().into_owned(),
        None => String::new(),
    };
    let stem = temp_stem(&name);
    // Writers of a root take turns, so any temporary file of this target is stale, and
    // so is a link at such a name. Only names of the exact shape are taken.
    if let Ok(entries) = std::fs::read_dir(dir) {
        for entry in entries {
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => continue,
            };
            let other = entry.file_name();
            let ours = match other.to_str() {
                Some(other) => is_temp_name_of(other, &stem),
                None => false,
            };
            if !ours {
                continue;
            }
            let removable = match entry.file_type() {
                Ok(kind) => kind.is_file() || kind.is_symlink(),
                Err(_) => false,
            };
            if removable {
                let _ = std::fs::remove_file(entry.path());
            }
        }
    }
    let mut made: Option<(PathBuf, File)> = None;
    for _ in 0..8 {
        let suffix = random_hex(random, TEMP_RANDOM_HEX / 2)?;
        let temp = dir.join(format!(".{stem}.{tag}-{suffix}.tmp"));
        match new_private_file(&temp) {
            Ok(file) => {
                made = Some((temp, file));
                break;
            }
            Err(e) => {
                if e.kind() != std::io::ErrorKind::AlreadyExists {
                    return Err(Error::io(format!("create {}", temp.display()), e));
                }
            }
        }
    }
    let (temp, mut file) = match made {
        Some(made) => made,
        None => {
            return Err(Error::internal(format!(
                "no free temporary name was found in {}",
                dir.display()
            )));
        }
    };
    let mut result: Result<()> = Ok(());
    if let Err(e) = file.write_all(bytes) {
        result = Err(Error::io(format!("write {}", temp.display()), e));
    }
    if result.is_ok() {
        if let Err(e) = file.sync_all() {
            result = Err(Error::io(format!("flush {}", temp.display()), e));
        }
    }
    drop(file);
    if result.is_ok() {
        if let Err(e) = std::fs::rename(&temp, path) {
            result = Err(Error::io(format!("rename onto {}", path.display()), e));
        }
    }
    if result.is_err() {
        let _ = std::fs::remove_file(&temp);
        return result;
    }
    // The rename is an entry in the directory: until the directory is flushed a crash
    // can bring back the old note, or no note, though the call reported success.
    sync_dir(dir)
}

/// Flushes the entries of `dir` to disk.
pub fn sync_dir(dir: &Path) -> Result<()> {
    let flushed = match File::open(dir) {
        Ok(handle) => handle.sync_all(),
        Err(e) => Err(e),
    };
    match flushed {
        Ok(()) => Ok(()),
        Err(e) => Err(Error::io(format!("flush {}", dir.display()), e)),
    }
}

// ---------------------------------------------------------------------------
// The write lock
// ---------------------------------------------------------------------------

/// How long a write waits for the root's write lock.
pub const LOCK_WAIT: Duration = Duration::from_secs(30);

/// The lock every write of a root holds from before it reads the note until after the
/// note is renamed into place: `<root>/.lock`, locked exclusively (`flock`). It is not
/// in `index/`, which may be deleted at any time: a lock on a deleted file excludes
/// nobody. The operating system releases it when the file closes, and so when the
/// process ends, however it ends.
#[derive(Debug)]
pub struct WriteLock {
    _file: File,
}

impl WriteLock {
    /// Takes the lock, waiting up to [`LOCK_WAIT`].
    pub fn acquire(root: &Root<'_>) -> Result<WriteLock> {
        WriteLock::acquire_within(root, LOCK_WAIT)
    }

    /// Takes the lock, trying every 2 ms for up to `wait`.
    pub fn acquire_within(root: &Root<'_>, wait: Duration) -> Result<WriteLock> {
        let path = root.write_lock_path();
        let file = match OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&path)
        {
            Ok(file) => file,
            Err(e) => return Err(Error::io(format!("open {}", path.display()), e)),
        };
        let started = Instant::now();
        loop {
            match file.try_lock() {
                Ok(()) => return Ok(WriteLock { _file: file }),
                Err(std::fs::TryLockError::WouldBlock) => {
                    if started.elapsed() < wait {
                        std::thread::sleep(Duration::from_millis(2));
                    } else {
                        return Err(Error::internal(format!(
                            "another write has held {} for {} seconds",
                            path.display(),
                            wait.as_secs()
                        )));
                    }
                }
                Err(std::fs::TryLockError::Error(e)) => {
                    return Err(Error::io(format!("lock {}", path.display()), e));
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// The target
// ---------------------------------------------------------------------------

/// True when `<vault>/<first>` is, on disk, the directory `<vault>/sources` under
/// another spelling: a file system that folds names may take a name the text checks do
/// not know for `sources`.
pub fn same_dir_as_sources(vault: &Path, first: &str) -> bool {
    if first == "sources" {
        return false;
    }
    match (
        std::fs::canonicalize(vault.join(first)),
        std::fs::canonicalize(vault.join("sources")),
    ) {
        (Ok(a), Ok(b)) => a == b,
        _ => false,
    }
}

fn joined(segments: &[&str], through: usize) -> String {
    let mut out = String::new();
    for (i, segment) in segments.iter().enumerate() {
        if i > through {
            break;
        }
        if i > 0 {
            out.push('/');
        }
        out.push_str(segment);
    }
    out
}

fn refuse_note(note: &str, why: String) -> Error {
    Error::refused(format!("note {note:?}: {why}"))
}

/// The file a checked note path names ([`crate::validate::check_note_path`]), after
/// making sure that no part of it is a symbolic link and that the directories that
/// exist are inside the vault and spelled as the caller wrote them.
pub fn locate(root: &Root<'_>, note: &str) -> Result<PathBuf> {
    let vault = root.vault_dir();
    // A vault under `vaults/` is a directory of its own, never a link to one.
    match std::fs::symlink_metadata(&vault) {
        Ok(meta) => {
            if !meta.is_dir() {
                return Err(Error::refused(format!(
                    "vault {} is not a directory",
                    root.vault_id()
                )));
            }
        }
        Err(e) => {
            // A vault that does not exist yet holds nothing on the way to the note. It
            // is created only once the write is known to land.
            if not_found(&e) {
                return Ok(vault.join(note));
            }
            return Err(Error::io(format!("look at {}", vault.display()), e));
        }
    }
    if let Err(e) = create_private_dir_all(&vault) {
        return Err(Error::io(format!("create {}", vault.display()), e));
    }
    let vault = match std::fs::canonicalize(&vault) {
        Ok(real) => real,
        Err(e) => return Err(Error::io(format!("resolve {}", vault.display()), e)),
    };
    let mut current = vault.clone();
    let segments: Vec<&str> = note.split('/').collect();
    for (i, segment) in segments.iter().enumerate() {
        current.push(segment);
        let last = i + 1 == segments.len();
        let meta = match std::fs::symlink_metadata(&current) {
            Ok(meta) => meta,
            Err(e) => {
                if not_found(&e) {
                    break;
                }
                return Err(Error::io(format!("look at {}", current.display()), e));
            }
        };
        if meta.file_type().is_symlink() {
            return Err(refuse_note(
                note,
                format!(
                    "{} is a symbolic link, and a write never follows one",
                    joined(&segments, i)
                ),
            ));
        }
        if last {
            if !meta.is_file() {
                return Err(refuse_note(note, "it is not a file".to_string()));
            }
            // On a file system that ignores case the file may be spelled another way
            // than the caller wrote it. The log and the index name a note by its one
            // true path.
            let real = match std::fs::canonicalize(&current) {
                Ok(real) => real,
                Err(e) => return Err(Error::io(format!("resolve {}", current.display()), e)),
            };
            let spelled = match real.strip_prefix(&vault) {
                Ok(inside) => Some(
                    inside
                        .to_string_lossy()
                        .replace(std::path::MAIN_SEPARATOR, "/"),
                ),
                Err(_) => None,
            };
            if spelled.as_deref() != Some(note) {
                return Err(Error::invalid(
                    "note",
                    format!(
                        "note {note:?} is spelled {:?} in the vault",
                        spelled.unwrap_or_default()
                    ),
                ));
            }
            continue;
        }
        if !meta.is_dir() {
            return Err(refuse_note(
                note,
                format!("{} is not a directory", joined(&segments, i)),
            ));
        }
        // The directory as the file system spells it.
        let real = match std::fs::canonicalize(&current) {
            Ok(real) => real,
            Err(e) => return Err(Error::io(format!("resolve {}", current.display()), e)),
        };
        let inside = match real.strip_prefix(&vault) {
            Ok(inside) => inside,
            Err(_) => return Err(refuse_note(note, "it is outside the vault".to_string())),
        };
        let mut spelled: Vec<String> = Vec::new();
        for component in inside.components() {
            spelled.push(component.as_os_str().to_string_lossy().into_owned());
        }
        for s in &spelled {
            if looks_hidden(s) {
                return Err(refuse_note(
                    note,
                    "it is under a directory whose name starts with a dot".to_string(),
                ));
            }
        }
        let first_is_sources = match spelled.first() {
            Some(first) => looks_like_sources(first),
            None => false,
        };
        if first_is_sources || (i == 0 && same_dir_as_sources(&vault, segment)) {
            return Err(refuse_note(
                note,
                "notes under sources/ are immutable".to_string(),
            ));
        }
        let mut same = spelled.len() == i + 1;
        if same {
            for (k, s) in spelled.iter().enumerate() {
                if segments.get(k).copied() != Some(s.as_str()) {
                    same = false;
                }
            }
        }
        if !same {
            return Err(Error::invalid(
                "note",
                format!(
                    "directory {:?} is spelled {:?} in the vault",
                    joined(&segments, i),
                    spelled.join("/")
                ),
            ));
        }
    }
    Ok(vault.join(note))
}

/// What is at a located note path: the note's bytes, or `None` when there is no file.
/// A note larger than [`MAX_NOTE_BYTES`] is refused.
pub fn read_note(path: &Path, note: &str) -> Result<Option<Vec<u8>>> {
    match std::fs::metadata(path) {
        Ok(meta) => {
            if meta.len() > MAX_NOTE_BYTES {
                return Err(Error::refused(format!(
                    "note {note:?} is larger than {MAX_NOTE_BYTES} bytes and is not written to"
                )));
            }
            match std::fs::read(path) {
                Ok(bytes) => Ok(Some(bytes)),
                Err(e) => Err(Error::io(format!("read {}", path.display()), e)),
            }
        }
        Err(e) => {
            if not_found(&e) {
                Ok(None)
            } else {
                Err(Error::io(format!("look at {}", path.display()), e))
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Walking the vault
// ---------------------------------------------------------------------------

/// A Markdown file of the vault.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NoteFile {
    /// Path relative to the vault, `/`-separated.
    pub rel: String,
    pub abs: PathBuf,
}

/// What a walk of a vault found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Walk {
    /// The notes, in path order.
    pub files: Vec<NoteFile>,
    /// The entry budget stopped a bounded walk before it finished.
    pub truncated: bool,
    /// Links, plus non-UTF-8 names of regular .md files and non-dot directories.
    pub skipped: u64,
    /// The walk already counted a link at the vault's own .exograph entry.
    pub internal_link: bool,
    /// Directories that could not be listed, entries whose kind could not be told, and
    /// notes and directories whose name no note path holds ([`exo_vault::path`]).
    pub unreadable: u64,
    /// The subset of `unreadable` excluded by the vault path grammar.
    pub invalid_names: u64,
}

/// Every `*.md` file under `vault`, in path order, outside directories whose name
/// starts with a dot. Each path is one that `exo_vault::path::is_note_path` takes, so a
/// note the walk finds can be asked for by its path. Symbolic links are not followed, so
/// nothing outside the vault is ever read. A missing directory is an empty vault.
pub fn walk_notes(vault: &Path) -> Walk {
    walk_notes_within(vault, usize::MAX)
}

/// As [`walk_notes`], setting `truncated` if the entry limit cuts the walk short.
pub fn walk_notes_within(vault: &Path, entries: usize) -> Walk {
    walk_from(vault.to_path_buf(), String::new(), entries)
}

/// The notes under `sources/` only, with the same rules and the same paths as
/// [`walk_notes`] gives them. The directory is the entry of the vault whose name on
/// disk is exactly `sources`; a link in its place is not followed.
pub fn walk_sources(vault: &Path) -> Result<Vec<NoteFile>> {
    let entries = match std::fs::read_dir(vault) {
        Ok(entries) => entries,
        Err(e) => {
            if not_found(&e) {
                return Ok(Vec::new());
            }
            return Err(Error::io(format!("list {}", vault.display()), e));
        }
    };
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => continue,
        };
        if entry.file_name().to_str() != Some("sources") {
            continue;
        }
        let is_dir = match entry.file_type() {
            Ok(kind) => kind.is_dir(),
            Err(_) => false,
        };
        if is_dir {
            return Ok(walk_from(entry.path(), "sources/".to_string(), usize::MAX).files);
        }
    }
    Ok(Vec::new())
}

fn walk_from(start: PathBuf, prefix: String, mut left: usize) -> Walk {
    let mut walk = Walk::default();
    let mut pending: Vec<(PathBuf, String)> = vec![(start, prefix)];
    'walk: while let Some((dir, prefix)) = pending.pop() {
        let entries = match read_dir_entered(&dir) {
            Ok(entries) => entries,
            Err(e) => {
                if !not_found(&e) {
                    walk.unreadable += 1;
                }
                continue;
            }
        };
        for entry in entries {
            if left == 0 {
                walk.truncated = true;
                break 'walk;
            }
            left -= 1;
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => {
                    walk.unreadable += 1;
                    continue;
                }
            };
            let kind = match entry.file_type() {
                Ok(kind) => kind,
                Err(_) => {
                    walk.unreadable += 1;
                    continue;
                }
            };
            // A link can stand for a folder. Count the entry once without
            // inspecting the target, even for a dangling or non-UTF-8 link.
            if kind.is_symlink() {
                if prefix.is_empty()
                    && entry.file_name().as_os_str().as_encoded_bytes() == b".exograph"
                {
                    walk.internal_link = true;
                }
                walk.skipped += 1;
                continue;
            }
            let name = match entry.file_name().into_string() {
                Ok(name) => name,
                Err(name) => {
                    // The dot-directory and note suffix rules are ASCII.
                    let bytes = name.as_os_str().as_encoded_bytes();
                    if (kind.is_dir() && !bytes.starts_with(b"."))
                        || (kind.is_file() && bytes.ends_with(b".md"))
                    {
                        walk.skipped += 1;
                    }
                    continue;
                }
            };
            if kind.is_dir() {
                if name.starts_with('.') {
                    continue;
                }
                if is_folder_name(&name) {
                    pending.push((entry.path(), format!("{prefix}{name}/")));
                } else {
                    walk.invalid_names += 1;
                    walk.unreadable += 1;
                }
            } else if kind.is_file() && name.ends_with(".md") {
                if is_file_name(&name) {
                    walk.files.push(NoteFile {
                        rel: format!("{prefix}{name}"),
                        abs: entry.path(),
                    });
                } else {
                    walk.invalid_names += 1;
                    walk.unreadable += 1;
                }
            }
        }
    }
    walk.files.sort_by(|a, b| a.rel.cmp(&b.rel));
    walk
}

/// The titles of `files`, read from disk. A file that is too large or cannot be read
/// is left out.
pub fn titles_of(files: &[NoteFile]) -> Resolver {
    let mut resolver = Resolver::default();
    for file in files {
        if let Ok(meta) = std::fs::metadata(&file.abs) {
            if meta.len() > MAX_NOTE_BYTES {
                continue;
            }
        }
        let bytes = match std::fs::read(&file.abs) {
            Ok(bytes) => bytes,
            Err(_) => continue,
        };
        let text = String::from_utf8_lossy(&bytes);
        let lines = split_lines(&text);
        let (front, kinds) = classify(&lines);
        resolver.add(&file.rel, &title_of(&file.rel, &front, &lines, &kinds));
    }
    resolver
}

/// The titles of a vault on disk, read once per call and only when asked: first those
/// of the notes under `sources/`, which is all a valid citation needs, and the rest
/// only to say why one is refused, or to check a new note's title.
#[derive(Clone, Debug)]
pub struct FsTitles {
    vault: PathBuf,
    sources: Option<Resolver>,
    all: Option<Resolver>,
}

impl FsTitles {
    /// The titles of the vault at `vault`. Reads nothing yet.
    pub fn new(vault: PathBuf) -> FsTitles {
        FsTitles {
            vault,
            sources: None,
            all: None,
        }
    }
}

impl Titles for FsTitles {
    fn source_of(&mut self, title: &str) -> Result<Option<(Layer, Option<usize>)>> {
        let sources = match self.sources.take() {
            Some(sources) => sources,
            None => titles_of(&walk_sources(&self.vault)?),
        };
        let found = source_in(&sources, title);
        self.sources = Some(sources);
        if found.is_some() {
            return Ok(found);
        }
        let all = match self.all.take() {
            Some(all) => all,
            None => titles_of(&walk_notes(&self.vault).files),
        };
        let found = other_in(&all, title);
        self.all = Some(all);
        Ok(found)
    }

    fn note_named(&mut self, title: &str) -> Result<Option<String>> {
        let all = match self.all.take() {
            Some(all) => all,
            None => titles_of(&walk_notes(&self.vault).files),
        };
        let found = match all.resolve(title, false) {
            Some(i) => Some(all.path(i).to_string()),
            None => None,
        };
        self.all = Some(all);
        Ok(found)
    }
}

// ---------------------------------------------------------------------------
// Creating a vault
// ---------------------------------------------------------------------------

/// What makes a new vault a git working tree (contract 7.2). The reference runs
/// `git init -q <dir>` with system git; a Rattle program cannot start a process, so
/// the server passes in what does it.
pub trait VaultInit {
    /// Makes `dir`, which exists and is private, a git working tree. It may already be
    /// one in part: only what is missing is added. Nothing is committed.
    fn init_working_tree(&mut self, dir: &Path) -> Result<()>;
}

/// Leaves a new vault a plain directory. For tests, and for a server that runs
/// `git init` itself before the first write.
#[derive(Clone, Copy, Debug, Default)]
pub struct NoGit;

impl VaultInit for NoGit {
    fn init_working_tree(&mut self, _dir: &Path) -> Result<()> {
        Ok(())
    }
}

/// Makes a new vault a git working tree by writing the files `git init` writes, with
/// no process: what a Rattle program, which cannot start `git`, uses. It writes git's
/// built-in defaults (branch `master`, the same `[core]` settings, `description`,
/// `info/exclude`, the empty `objects/` and `refs/` directories) and no hook samples;
/// a file or directory that is already there is left as it is, as `git init` does.
/// Unlike system git it reads no configuration (`init.defaultBranch`, templates).
#[derive(Clone, Copy, Debug, Default)]
pub struct GitSkeleton;

/// The files [`GitSkeleton`] writes under `.git`, with their contents.
pub const GIT_SKELETON_FILES: [(&str, &str); 4] = [
    ("HEAD", "ref: refs/heads/master\n"),
    (
        "config",
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n\tlogallrefupdates = true\n",
    ),
    (
        "description",
        "Unnamed repository; edit this file 'description' to name the repository.\n",
    ),
    (
        "info/exclude",
        "# git ls-files --others --exclude-from=.git/info/exclude\n# Lines that start with '#' are comments.\n# For a project mostly in C, the following would be a good set of\n# exclude patterns (uncomment them if you want to use them):\n# *.[oa]\n# *~\n",
    ),
];

/// The directories [`GitSkeleton`] makes under `.git`, parents first.
pub const GIT_SKELETON_DIRS: [&str; 7] = [
    "",
    "info",
    "objects",
    "objects/info",
    "objects/pack",
    "refs/heads",
    "refs/tags",
];

impl VaultInit for GitSkeleton {
    fn init_working_tree(&mut self, dir: &Path) -> Result<()> {
        let git = dir.join(".git");
        for sub in GIT_SKELETON_DIRS {
            let path = if sub.is_empty() {
                git.clone()
            } else {
                git.join(sub)
            };
            if let Err(e) = std::fs::create_dir_all(&path) {
                return Err(Error::io(format!("create {}", path.display()), e));
            }
        }
        for (name, text) in GIT_SKELETON_FILES {
            let path = git.join(name);
            let made = std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&path);
            match made {
                Ok(mut file) => {
                    if let Err(e) = std::io::Write::write_all(&mut file, text.as_bytes()) {
                        return Err(Error::io(format!("write {}", path.display()), e));
                    }
                }
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(e) => return Err(Error::io(format!("create {}", path.display()), e)),
            }
        }
        Ok(())
    }
}

/// The start of the temporary name a vault is built under: `.new-vault.<12 hex
/// digits>`, in the directory the vault goes to. A name that begins with a dot is never
/// taken for a vault.
pub const NEW_VAULT_PREFIX: &str = ".new-vault.";

/// Creates the vault `root` is narrowed to if it does not exist yet, as a git working
/// tree of its own. A vault that exists is left as it is, unless it is what a writer
/// of an older version killed before its `git init` finished left
/// ([`left_by_a_killed_creation`]): then `git` is run in it, in place.
///
/// The vault is built whole under a temporary name beside it and then renamed into
/// place, so a writer killed at any moment leaves either no vault or a vault that is a
/// repository. What such a kill leaves under a temporary name is removed by the next
/// creation of a vault in the same directory.
pub fn create_vault<G: VaultInit, R: RandomSource>(
    root: &Root<'_>,
    git: &mut G,
    random: &mut R,
) -> Result<()> {
    let dir = root.vault_dir();
    match std::fs::symlink_metadata(&dir) {
        Ok(meta) => {
            if left_by_a_killed_creation(&meta, &dir) {
                return git.init_working_tree(&dir);
            }
            return Ok(());
        }
        Err(e) => {
            if !not_found(&e) {
                return Err(Error::io(format!("look at {}", dir.display()), e));
            }
        }
    }
    let parent = match dir.parent() {
        Some(parent) => parent,
        None => {
            return Err(Error::internal(format!(
                "vault directory {} has no parent",
                dir.display()
            )));
        }
    };
    if let Err(e) = create_private_dir_all(parent) {
        return Err(Error::io(format!("create {}", parent.display()), e));
    }
    remove_unfinished_vaults(parent);
    let suffix = random_hex(random, 6)?;
    // The vault's name is not in the temporary name, so a vault whose name is as long
    // as a file name may be can still be built.
    let temp = parent.join(format!("{NEW_VAULT_PREFIX}{suffix}"));
    // Made private before `git init` fills it.
    let mut made: Result<()> = match create_private_dir(&temp) {
        Ok(()) => Ok(()),
        Err(e) => Err(Error::io(format!("create {}", temp.display()), e)),
    };
    if made.is_ok() {
        made = git.init_working_tree(&temp);
    }
    if made.is_ok() {
        if let Err(e) = std::fs::rename(&temp, &dir) {
            made = Err(Error::io(
                format!("rename {} to {}", temp.display(), dir.display()),
                e,
            ));
        }
    }
    if made.is_err() {
        // Nothing half-made is left for the next write to take for a vault.
        let _ = std::fs::remove_dir_all(&temp);
    }
    made
}

/// True when `dir`, whose metadata is `meta`, is what an older version's writer killed
/// before its `git init` finished left: a directory (not a link), private (mode 0700)
/// and holding nothing, or nothing but a `.git` directory (not a link) that has no
/// `HEAD` yet.
pub fn left_by_a_killed_creation(meta: &Metadata, dir: &Path) -> bool {
    let private = meta.permissions().mode() & 0o777 == 0o700;
    if !meta.is_dir() || !private {
        return false;
    }
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return false,
    };
    let mut names = Vec::new();
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => return false,
        };
        names.push(entry.file_name());
        if names.len() > 1 {
            return false;
        }
    }
    let name = match names.first() {
        Some(name) => name,
        None => return true,
    };
    if name.to_str() != Some(".git") {
        return false;
    }
    let git = dir.join(".git");
    let git_is_dir = match std::fs::symlink_metadata(&git) {
        Ok(meta) => meta.is_dir(),
        Err(_) => false,
    };
    let no_head = match std::fs::symlink_metadata(git.join("HEAD")) {
        Ok(_) => false,
        Err(e) => not_found(&e),
    };
    git_is_dir && no_head
}

/// Removes, from `parent`, what a creation killed before its rename left: a directory
/// (not a link) named exactly as [`create_vault`] names its temporary directory,
/// holding nothing but a `.git`, or nothing. Anything else is left alone, and a
/// failure is ignored: the leftover is never read. Every creation holds the root's
/// write lock, so no other writer is building a vault under such a name meanwhile.
pub fn remove_unfinished_vaults(parent: &Path) {
    let entries = match std::fs::read_dir(parent) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(_) => continue,
        };
        let file_name = entry.file_name();
        let hex = match file_name.to_str() {
            Some(name) => match name.strip_prefix(NEW_VAULT_PREFIX) {
                Some(hex) => hex,
                None => continue,
            },
            None => continue,
        };
        if hex.len() != 12 || !is_lower_hex(hex) {
            continue;
        }
        let path = entry.path();
        let is_dir = match std::fs::symlink_metadata(&path) {
            Ok(meta) => meta.is_dir(),
            Err(_) => false,
        };
        if !is_dir {
            continue;
        }
        let mut only_git = false;
        if let Ok(inner) = std::fs::read_dir(&path) {
            only_git = true;
            for item in inner {
                if let Ok(item) = item {
                    if item.file_name().to_str() != Some(".git") {
                        only_git = false;
                    }
                }
            }
        }
        if only_git {
            let _ = std::fs::remove_dir_all(&path);
        }
    }
}
