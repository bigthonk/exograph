//! The notes of a root, as a session holds them: the index and the bytes of the notes
//! it was built from, ready to be bound into a `Snapshot` for one call.
//!
//! `sync` writes the index (`exo_notes::codec`) and a stamp of the vault files it was
//! built from. A session uses that index while the stamp still describes the files and
//! names that index. When the files changed since (a `note_append`, an edit by hand), or
//! the index is another one, it builds the index again in memory from the files as they
//! are, and never writes it.
//!
//! The stamp of a file that was written just before the look says nothing of its bytes: a
//! second write within the same tick of the file system's clock leaves it as it was. Such
//! files are read again, and compared by digest, until their times are old ([`Files`]).

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::Instant;

use exo_config::Config;
use exo_git::{FileStamp, clock_seconds, has_waited};
use exo_notes::build::World;
use exo_notes::gate::Snapshot;
use exo_notes::rows::Index;
use exo_write::fsio::read_dir_entered;
use exo_write::store::{Root, RootState, is_plain_dir};

use crate::err::{Result, internal};
use crate::store;

/// How deep the stamp walks under `vaults/`, and how many entries it lists.
const STAMP_MAX_DEPTH: usize = 64;
const STAMP_MAX_ENTRIES: usize = 4_000_000;
/// A partial listing cannot tell whether the number of skipped entries changed.
const INCOMPLETE: &str = "incomplete\n";
/// Whether the walk for notes (`exo_write`'s `walk_notes`) enters a folder of this name.
fn is_folder(name: &[u8]) -> bool {
    match std::str::from_utf8(name) {
        Ok(name) => !name.starts_with('.') && exo_vault::path::is_folder_name(name),
        Err(_) => false,
    }
}

/// Whether it takes a file of this name for a note.
fn is_note(name: &[u8]) -> bool {
    match std::str::from_utf8(name) {
        Ok(name) => name.ends_with(".md") && exo_vault::path::is_file_name(name),
        Err(_) => false,
    }
}

/// What a directory under `vaults/` holds, for the index.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Place {
    /// Vaults: `person/`, `team/` and `agent/`.
    Kind,
    /// A vault itself: notes, and `.exograph/`.
    Vault,
    Notes,
    /// `.exograph/`.
    Internal,
    /// The author records, `.exograph/authors/`.
    Authors,
    /// The write log, `.exograph/writes/`, which has a directory for each month.
    Writes,
    Month,
    /// Anything else, such as `.git/`: the index is not made from it.
    Other,
}

impl Place {
    /// What the directory `name` in this one holds.
    fn below(self, name: &[u8]) -> Place {
        match self {
            Place::Kind => Place::Vault,
            Place::Internal => {
                if name == b"authors" {
                    Place::Authors
                } else if name == b"writes" {
                    Place::Writes
                } else {
                    Place::Other
                }
            }
            Place::Writes => Place::Month,
            Place::Authors | Place::Month | Place::Other => Place::Other,
            Place::Vault | Place::Notes => {
                if self == Place::Vault && name == b".exograph" {
                    Place::Internal
                } else if is_folder(name) {
                    Place::Notes
                } else {
                    Place::Other
                }
            }
        }
    }

    /// Whether the index is made from the bytes of a file in this directory.
    fn is_read(self, name: &[u8], len: u64) -> bool {
        match self {
            Place::Vault | Place::Notes => is_note(name) && len <= exo_notes::build::MAX_NOTE_BYTES,
            Place::Authors => name.ends_with(b".md") && len <= exo_write::authors::MAX_RECORD_BYTES,
            // A name that is all extension has none, for `Path` and so for the log's reader.
            Place::Month => name.ends_with(b".jsonl") && name != b".jsonl",
            Place::Kind | Place::Internal | Place::Writes | Place::Other => false,
        }
    }
}

/// A file the index is made from, as a look found it.
struct Input {
    /// As the stamp names it.
    name: String,
    len: u64,
    is_note: bool,
    /// Whether its stamp was settled ([`FileStamp::is_settled`]).
    settled: bool,
}

/// A file whose stamp does not answer for its bytes yet.
struct Held {
    name: String,
    len: u64,
    /// The digest of what the index was built from; see [`digest`].
    sum: String,
}

/// One look at the vaults. It reads no file.
pub struct Look {
    /// The [`vault_stamp`].
    stamp: String,
    read: Vec<Input>,
    began: Instant,
}

impl Look {
    fn incomplete(began: Instant) -> Look {
        Look {
            stamp: String::from(INCOMPLETE),
            read: Vec::new(),
            began,
        }
    }

    /// The files that `digests` are of, when each is of a file the index is made from,
    /// once, and none is missing for a file that is not settled.
    fn held(&self, digests: &[(String, String)]) -> Option<Vec<Held>> {
        let mut left = BTreeMap::new();
        for file in &self.read {
            // Of a settled file a digest is only looked for when there are any.
            if !file.settled || !digests.is_empty() {
                left.insert(file.name.as_str(), file);
            }
        }
        let mut out = Vec::with_capacity(digests.len());
        for (name, sum) in digests {
            let file = left.remove(name.as_str())?;
            out.push(Held {
                name: name.clone(),
                len: file.len,
                sum: sum.clone(),
            });
        }
        for file in left.values() {
            if !file.settled {
                return None;
            }
        }
        Some(out)
    }
}

/// The stamp of the vaults, a line for each entry under `<root>/vaults`, including the
/// write log. Even an empty folder or a link can change the counts. Hex keeps each name
/// on one line and distinguishes invalid UTF-8 from a literal replacement character.
pub fn vault_stamp(root_dir: &Path) -> String {
    look(root_dir).stamp
}

/// Looks at the vaults as they are now.
pub fn look(root_dir: &Path) -> Look {
    let began = Instant::now();
    let now = clock_seconds();
    let base = root_dir.join("vaults");
    let mut lines: Vec<String> = Vec::new();
    let mut read: Vec<Input> = Vec::new();
    // Open the same paths as vaults_on_disk. The parent can be searchable
    // without being listable, and only the three kind directories may be links.
    let mut stack: Vec<(PathBuf, String, usize, Place)> = Vec::new();
    for kind in ["person", "team", "agent"] {
        stack.push((base.join(kind), String::from(kind), 1, Place::Kind));
    }
    let org = base.join("org");
    if is_plain_dir(&org) {
        stack.push((org, String::from("org"), 1, Place::Vault));
    }
    let mut listed = 0usize;
    while let Some((dir, rel, depth, place)) = stack.pop() {
        // A linked parent can be retargeted to a tree with identical names
        // and file times. A directory change time can also reveal an entry
        // added and removed between the stamp and the next check.
        let parent = place == Place::Kind;
        let info = if parent {
            // Keep the entry itself as well as the directory it resolves to.
            // A switch away and back need not change the target directory.
            if let Ok(meta) = std::fs::symlink_metadata(&dir) {
                lines.push(format!(
                    "parent/{rel} {}:{}:{}:{}",
                    meta.dev(),
                    meta.ino(),
                    meta.ctime(),
                    meta.ctime_nsec()
                ));
            }
            std::fs::metadata(&dir)
        } else {
            std::fs::symlink_metadata(&dir)
        };
        if let Ok(meta) = info {
            lines.push(format!(
                "dir/{rel} {}:{}:{}:{}",
                meta.dev(),
                meta.ino(),
                meta.ctime(),
                meta.ctime_nsec()
            ));
        }
        let entries = match read_dir_entered(&dir) {
            Ok(entries) => entries,
            Err(_) => {
                lines.push(format!("unlisted {rel}"));
                continue;
            }
        };
        for entry in entries {
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => return Look::incomplete(began),
            };
            listed = listed.saturating_add(1);
            if listed > STAMP_MAX_ENTRIES {
                return Look::incomplete(began);
            }
            // As in vaults_on_disk, only plain vault directories under
            // the kind parent contribute. A linked parent may also contain
            // unrelated trees, including the root's own index.
            if parent {
                let raw = entry.file_name();
                let valid = match raw.to_str() {
                    Some(name) => exo_access::is_name(name),
                    None => false,
                };
                if !valid || !is_plain_dir(&entry.path()) {
                    continue;
                }
            }
            let raw = entry.file_name();
            let name = raw.as_os_str().as_encoded_bytes();
            let child = format!("{rel}/{}", exo_hash::hex_encode(name));
            // The listing can tell us the kind even if the full path is too
            // long for a metadata lookup. Use it just as the note walk does.
            let kind = match entry.file_type() {
                Ok(kind) => kind,
                Err(_) => {
                    lines.push(format!("unknown {child}"));
                    continue;
                }
            };
            if kind.is_dir() {
                if depth >= STAMP_MAX_DEPTH {
                    return Look::incomplete(began);
                }
                stack.push((entry.path(), child, depth + 1, place.below(name)));
                continue;
            }
            let tag = if kind.is_symlink() {
                "link"
            } else if kind.is_file() {
                "file"
            } else {
                "special"
            };
            let meta = match std::fs::symlink_metadata(entry.path()) {
                Ok(meta) => meta,
                Err(_) => {
                    lines.push(format!("{tag} {child}"));
                    continue;
                }
            };
            let mode = meta.mode();
            let stamp = FileStamp::of(&meta);
            let FileStamp {
                len,
                modified,
                changed,
                device,
                inode,
            } = stamp;
            lines.push(format!(
                "{len} {}:{} {}:{} {device}:{inode} {tag} {mode} {child}",
                modified.0, modified.1, changed.0, changed.1
            ));
            if kind.is_file() && place.is_read(name, len) {
                let is_note = matches!(place, Place::Vault | Place::Notes);
                read.push(Input {
                    name: child,
                    len,
                    is_note,
                    settled: stamp.is_settled(now),
                });
            }
        }
    }
    lines.sort();
    let mut out = String::from("exo_tools vault stamp 4\n");
    for line in lines {
        out.push_str(&line);
        out.push('\n');
    }
    Look {
        stamp: out,
        read,
        began,
    }
}

/// The file under `<root>/vaults` that a line of the stamp names.
fn named_file(root_dir: &Path, child: &str) -> Option<PathBuf> {
    let mut path = root_dir.join("vaults");
    let mut kind = true;
    for part in child.split('/') {
        if kind {
            path.push(part);
            kind = false;
        } else {
            path.push(std::ffi::OsStr::from_bytes(&exo_hash::hex_decode(part)?));
        }
    }
    Some(path)
}

/// The digest of a file that could not be read, for another reason than [`CLOSED`]. It is
/// not taken for that of an unchanged file.
const UNREAD: &str = "?";
/// The digest of a file that may not be opened.
const CLOSED: &str = "-";

/// The SHA-256 of a file's bytes, or [`CLOSED`] or [`UNREAD`]. A write log has no size
/// limit, so the file is read a block at a time. One that has grown past `len`, its length
/// at the look, is another file already, and is read no further than one byte on.
fn digest(root_dir: &Path, child: &str, len: u64) -> String {
    let mut file = match named_file(root_dir, child) {
        Some(path) => match std::fs::File::open(path) {
            Ok(file) => file.take(len.saturating_add(1)),
            Err(e) => {
                let is_closed = e.kind() == std::io::ErrorKind::PermissionDenied;
                return String::from(if is_closed { CLOSED } else { UNREAD });
            }
        },
        None => return String::from(UNREAD),
    };
    let mut sum = exo_hash::Sha256::new();
    let mut block = [0u8; 8192];
    loop {
        match file.read(&mut block) {
            Ok(0) => return exo_hash::hex_encode(&sum.finalize()),
            Ok(n) => sum.update(&block[..n]),
            Err(e) => {
                if e.kind() != std::io::ErrorKind::Interrupted {
                    return String::from(UNREAD);
                }
            }
        }
    }
}

/// The files an index was built from, as far as it takes to tell whether they changed.
pub struct Files {
    stamp: String,
    unsettled: Vec<Held>,
    /// From after the look at which this process first met this stamp.
    since: Instant,
    /// How many files were read again to compare them.
    reread: u64,
}

impl Files {
    /// The files `look` found. The index is to be built after this, and
    /// [`Files::take_notes`] is to have it: a write between the two then makes them other
    /// files at the next look, and costs one more build.
    pub fn found(root_dir: &Path, look: &Look) -> Files {
        Files::collect(root_dir, look, false)
    }

    /// A session about to read all young notes gets their digests from
    /// take_notes. The placeholder cannot validate a missing note.
    fn collect(root_dir: &Path, look: &Look, defer_notes: bool) -> Files {
        let since = Instant::now();
        let mut unsettled = Vec::new();
        for file in &look.read {
            if !file.settled {
                let sum = if defer_notes && file.is_note {
                    String::from(UNREAD)
                } else {
                    digest(root_dir, file.name.as_str(), file.len)
                };
                unsettled.push(Held {
                    name: file.name.clone(),
                    len: file.len,
                    sum,
                });
            }
        }
        Files {
            stamp: look.stamp.clone(),
            unsettled,
            since,
            reread: 0,
        }
    }

    /// Takes the digests of the notes from `index`, which was built after `look` found
    /// these files. A note that changed twice since can hold again what it held then, and
    /// the index what it held in between. When the index has a note that the look did not
    /// find, or lacks one, it is of no files, and the next look has it built again. Only a
    /// note that may not be opened is rightly left out, and only while that is so: its
    /// folder can have been closed for less than a tick, so it is tried again.
    pub fn take_notes(&mut self, root_dir: &Path, look: &Look, index: &Index) {
        let mut sums = BTreeMap::new();
        let mut indexed = 0usize;
        let mut is_whole = true;
        let mut closed = Vec::new();
        for file in &look.read {
            if !file.is_note {
                continue;
            }
            let sum = sum_of(index, file.name.as_str());
            match sum {
                Some(_) => indexed = indexed.saturating_add(1),
                None => {
                    if digest(root_dir, file.name.as_str(), 0).as_str() != CLOSED {
                        is_whole = false;
                    } else if file.settled {
                        closed.push(Held {
                            name: file.name.clone(),
                            len: file.len,
                            sum: String::from(CLOSED),
                        });
                    }
                }
            }
            if !file.settled {
                sums.insert(file.name.as_str(), sum);
            }
        }
        for held in &mut self.unsettled {
            match sums.get(held.name.as_str()) {
                Some(Some(sum)) => held.sum = exo_hash::hex_encode(sum),
                Some(None) => is_whole = is_whole && held.sum.as_str() == CLOSED,
                None => {}
            }
        }
        self.unsettled.append(&mut closed);
        if !is_whole || indexed != index.notes().len() {
            self.stamp = String::from(INCOMPLETE);
        }
    }

    /// Whether the files `look` found are these, unchanged. Only those whose stamp was
    /// not settled are read again, each for the last time at a look that finds it settled,
    /// or that began long enough after the first look at the stamp ([`has_waited`]). One
    /// that could not be read is tried again until the latter.
    pub fn are_unchanged(&mut self, root_dir: &Path, look: &Look) -> bool {
        if look.stamp.as_str() == INCOMPLETE || look.stamp.as_str() != self.stamp.as_str() {
            return false;
        }
        if self.unsettled.is_empty() {
            return true;
        }
        for held in &self.unsettled {
            self.reread = self.reread.saturating_add(1);
            let sum = digest(root_dir, held.name.as_str(), held.len);
            if sum.as_str() == UNREAD || sum.as_str() != held.sum.as_str() {
                return false;
            }
        }
        let mut left = Vec::new();
        if !has_waited(self.since, look.began) {
            let mut young = BTreeSet::new();
            for file in &look.read {
                if !file.settled {
                    young.insert(file.name.as_str());
                }
            }
            for held in std::mem::take(&mut self.unsettled) {
                if held.sum.as_str() == CLOSED || young.contains(held.name.as_str()) {
                    left.push(held);
                }
            }
        }
        self.unsettled = left;
        true
    }

    /// What `vault/stamp` holds for an index built from these files: their stamp; a line
    /// for each whose stamp was not settled, with its digest; and which index that is, by
    /// length and SHA-256. The two files are written one after the other, and after
    /// `rm -rf index/` two processes can write them at once (`Lease::still_held`), so a
    /// stamp alone does not say which index lies beside it.
    pub fn stored_with(&self, index: &[u8]) -> String {
        let mut files = self.stamp.clone();
        for held in &self.unsettled {
            files.push_str(&format!("read {} {}\n", held.sum, held.name));
        }
        stored_stamp(&files, index)
    }

    /// How many files were read again to see whether they changed.
    pub fn reread(&self) -> u64 {
        self.reread
    }

    /// Takes the stamp the files have now, as if they had been written again within one
    /// tick of the clock.
    #[cfg(test)]
    fn take_stamp(&mut self, root_dir: &Path) {
        self.stamp = vault_stamp(root_dir);
        self.since = Instant::now();
    }
}

/// `files`, then which index was built from them.
pub fn stored_stamp(files: &str, index: &[u8]) -> String {
    format!(
        "{files}index {} {}\n",
        index.len(),
        exo_hash::sha256_hex(index)
    )
}

/// A `vault/stamp` that was read.
pub struct Stored {
    text: String,
    pub files: Files,
    /// The length of the index it was written for.
    pub index_len: u64,
}

impl Stored {
    /// The stamp `text`, when it is whole and of the files `look` found, as far as their
    /// stamps tell. A digest is only taken of a file that `look` found,
    /// and none is missing. One that is not a digest matches no file.
    pub fn parse(text: &str, look: &Look) -> Option<Stored> {
        if look.stamp.as_str() == INCOMPLETE {
            return None;
        }
        let (digests, index_len) = after_files(text.strip_prefix(look.stamp.as_str())?)?;
        let unsettled = look.held(&digests)?;
        let files = Files {
            stamp: look.stamp.clone(),
            unsettled,
            since: Instant::now(),
            reread: 0,
        };
        Some(Stored {
            text: text.to_string(),
            files,
            index_len,
        })
    }

    /// Whether `text` is what this was read from.
    pub fn is_of(&self, text: &str) -> bool {
        self.text == text
    }

    /// [`Files::take_stamp`], and that this was read from `text`.
    #[cfg(test)]
    pub(crate) fn take_stamp(&mut self, root_dir: &Path, text: &str) {
        self.text = String::from(text);
        self.files.take_stamp(root_dir);
    }

    /// Whether `index` is the one the stamp was written for.
    pub fn names(&self, index: &[u8]) -> bool {
        self.text.ends_with(&stored_stamp("", index))
    }
}

/// What follows the stamp of the files in a `vault/stamp`: the digests, each with the
/// file it is of, and the length of the index. `None` when it is not whole: the line of
/// the index ends it.
fn after_files(rest: &str) -> Option<(Vec<(String, String)>, u64)> {
    let mut unsettled: Vec<(String, String)> = Vec::new();
    let mut index_len: Option<u64> = None;
    for line in rest.split_inclusive('\n') {
        if index_len.is_some() {
            return None;
        }
        let line = line.strip_suffix('\n')?;
        match line.strip_prefix("read ") {
            Some(read) => {
                let (held, child) = read.split_once(' ')?;
                unsettled.push((child.to_string(), held.to_string()));
            }
            None => {
                let (len, digest) = line.strip_prefix("index ")?.split_once(' ')?;
                if digest.len() != 64 {
                    return None;
                }
                match len.parse::<u64>() {
                    Ok(len) => index_len = Some(len),
                    Err(_) => return None,
                }
            }
        }
    }
    Some((unsettled, index_len?))
}

/// The length of the index that `stored` was written for, when it was built from the
/// files whose stamp is `files` and from no more. It says nothing of the digests:
/// [`Stored::parse`] does.
pub fn stored_len(stored: &str, files: &str) -> Option<u64> {
    if files == INCOMPLETE {
        return None;
    }
    Some(after_files(stored.strip_prefix(files)?)?.1)
}

/// What reading the vaults gave.
pub struct Loaded {
    pub index: Index,
    /// (vault, path, bytes) of every note read.
    pub docs: Vec<(String, String, Vec<u8>)>,
}

/// Reads every vault of the root and builds the index from the files as they are.
pub fn load(root_dir: &Path, config: &Config) -> Result<Loaded> {
    let write_config = config.write_config();
    let state = RootState::new();
    let root = match Root::open(root_dir, &write_config, &state) {
        Ok(root) => root,
        Err(e) => return Err(internal(&format!("open the root: {e}"))),
    };
    let mut world = World::new(&write_config);
    if let Err(e) = exo_notes::load::load_root(&root, &mut world) {
        return Err(internal(&format!("read the vaults: {e:?}")));
    }
    let index = match world.index() {
        Ok(index) => index,
        Err(e) => return Err(internal(&format!("index the vaults: {}", e.message()))),
    };
    Ok(Loaded {
        index,
        docs: documents_of(&world),
    })
}

fn documents_of(world: &World<'_>) -> Docs {
    let mut docs = Vec::new();
    for (vault, path, bytes) in world.documents() {
        docs.push((vault.to_string(), path.to_string(), bytes.to_vec()));
    }
    docs
}

/// Every note read: vault, path and bytes, in vault and path order.
type Docs = Vec<(String, String, Vec<u8>)>;

/// Keep only the current snapshot. At most 8 MiB of extra metadata (64 bytes
/// per entry), with no second set of paths or bodies. Later notes are read normally.
const MAX_STAMPS: usize = 131_072;

#[derive(Default)]
struct Documents {
    docs: Docs,
    stamps: Vec<Option<FileStamp>>,
    reused: usize,
}

impl Documents {
    fn previous(&self, vault: &str, path: &str, stamp: FileStamp) -> Option<&[u8]> {
        let at = self
            .docs
            .binary_search_by(|doc| (doc.0.as_str(), doc.1.as_str()).cmp(&(vault, path)))
            .ok()?;
        if self.stamps.get(at) == Some(&Some(stamp)) {
            return Some(self.docs.get(at)?.2.as_slice());
        }
        None
    }

    /// Open even a hit: losing permission must never leave an old body visible.
    /// Take identity from that handle, and only remember a read whose times
    /// were already settled before opening it. A young read cannot age into a hit.
    fn read(
        &mut self,
        old: &Documents,
        vault: &str,
        path: &str,
        abs: &Path,
        now: i64,
    ) -> Option<Vec<u8>> {
        let meta = std::fs::symlink_metadata(abs).ok()?;
        if !meta.is_file() || meta.len() > exo_notes::build::MAX_NOTE_BYTES {
            return None;
        }
        let file = std::fs::File::open(abs).ok()?;
        let stamp = FileStamp::of(&file.metadata().ok()?);
        if stamp != FileStamp::of(&meta) {
            return None;
        }
        let settled = stamp.changed.0 > 0 && stamp.inode != 0 && stamp.is_settled(now);
        let previous = if settled {
            old.previous(vault, path, stamp)
        } else {
            None
        };
        let bytes = match previous {
            Some(bytes) => {
                self.reused = self.reused.saturating_add(1);
                bytes.to_vec()
            }
            None => {
                let limit = stamp.len.saturating_add(1);
                let mut bytes = Vec::with_capacity(usize::try_from(limit).ok()?);
                file.take(limit).read_to_end(&mut bytes).ok()?;
                if bytes.len() as u64 != stamp.len {
                    return None;
                }
                bytes
            }
        };
        if self.stamps.len() < MAX_STAMPS {
            self.stamps.push(if settled { Some(stamp) } else { None });
        }
        Some(bytes)
    }
}

/// Bind a stored index or rebuild a World with the same walk, write budget,
/// records and logs as load_root. On a rebuild leave unreadable inputs and
/// other exceptional cases to the full loader, which counts them for status.
fn read_docs(
    root_dir: &Path,
    config: &Config,
    old: &Documents,
    stored: Option<Index>,
) -> Option<(Index, Documents)> {
    let write_config = config.write_config();
    let state = RootState::new();
    let root = Root::open(root_dir, &write_config, &state).ok()?;
    let (vaults, _, unlistable) = exo_notes::load::vaults_on_disk(&root);
    if stored.is_none() && unlistable != 0 {
        return None;
    }
    let mut world = World::new(&write_config);
    let mut budget = exo_write::writelog::ReadBudget::default();
    let mut out = Documents::default();
    let mut last_vault = String::new();
    let now = clock_seconds();
    for (id, dir) in vaults {
        let name = id.to_string();
        // Stamps and documents share World order. A racing listing must
        // never let two copies of one path stand in for a missing note.
        if name.as_str() <= last_vault.as_str() {
            return None;
        }
        let walk = exo_write::fsio::walk_notes(&dir);
        if stored.is_none() && walk.unreadable != 0 {
            return None;
        }
        if stored.is_none() {
            let vault = root.for_vault(&id)?;
            let internal = exo_write::fsio::internal_dir(&vault, &[], false).ok()?;
            if let Err(e) = read_dir_entered(&internal) {
                if e.kind() != std::io::ErrorKind::NotFound {
                    return None;
                }
            }
            let log = exo_write::writelog::read_log(&vault, &mut budget).ok()?;
            let records = exo_write::authors::read_records(&vault).ok()?;
            let log = exo_notes::build::VaultLog {
                entries: log.entries,
                reads: log.reads,
                records: records.valid,
                rejected_authors: records.rejected.len() as u64,
                damaged: log.damaged,
                unreadable: log.unreadable,
                skipped: walk.skipped,
            };
            world.set_log(&name, log).ok()?;
        }
        let mut last_path = "";
        for file in &walk.files {
            if file.rel.as_str() <= last_path {
                return None;
            }
            last_path = file.rel.as_str();
            let bytes = match out.read(old, &name, &file.rel, &file.abs, now) {
                Some(bytes) => bytes,
                None => {
                    // A stored index already counts skipped files. Its complete
                    // set of indexed notes must still match below.
                    if stored.is_some() {
                        continue;
                    }
                    return None;
                }
            };
            if stored.is_none() {
                world.set_note(&name, &file.rel, bytes).ok()?;
            } else {
                out.docs.push((name.clone(), file.rel.clone(), bytes));
            }
        }
        last_vault = name;
    }
    let index = match stored {
        Some(index) => {
            if !is_index_of(&index, &out.docs) {
                return None;
            }
            index
        }
        None => {
            // Wait until the index builder has released its scratch space.
            let index = world.index().ok()?;
            out.docs = documents_of(&world);
            index
        }
    };
    Some((index, out))
}

/// The note of `index` at a path of a vault.
fn row_of<'i>(index: &'i Index, vault: &str, path: &str) -> Option<&'i exo_notes::rows::NoteRow> {
    let id = index.note_at(index.vault_named(vault)?, path)?;
    index.notes().get(id as usize)
}

/// The checksum `index` has of the note that a line of the stamp names; `None` for
/// another file.
fn sum_of(index: &Index, child: &str) -> Option<[u8; 32]> {
    let mut vault = String::new();
    let mut path = String::new();
    for (at, part) in child.split('/').enumerate() {
        if at == 0 {
            vault.push_str(part);
            continue;
        }
        let name = String::from_utf8(exo_hash::hex_decode(part)?).ok()?;
        let of = if at == 1 && vault != "org" {
            &mut vault
        } else {
            &mut path
        };
        if !of.is_empty() {
            of.push('/');
        }
        of.push_str(&name);
    }
    Some(row_of(index, &vault, &path)?.checksum)
}

/// Whether `docs` are the notes `index` was built from, by checksum. A note can change
/// between the look and the read, and a file system that keeps no change time can give
/// an edited note the stamp it had. A call would leave such a note out.
fn is_index_of(index: &Index, docs: &Docs) -> bool {
    if docs.len() != index.notes().len() {
        return false;
    }
    for (vault, path, bytes) in docs {
        let same = match row_of(index, vault, path) {
            Some(row) => row.checksum == exo_hash::sha256(bytes),
            None => false,
        };
        if !same {
            return false;
        }
    }
    true
}

/// The index `sync` wrote, when it was built from the files
/// `look` found and is the one its stamp was written for.
fn from_disk(root_dir: &Path, look: &Look) -> Option<(Files, Index)> {
    if look.stamp.as_str() == INCOMPLETE {
        return None;
    }
    let path = store::vault_stamp_path(root_dir);
    // An append can add log and author files. A shorter stamp cannot
    // contain even the prefix we require, so do not read it in full.
    if std::fs::metadata(&path).ok()?.len() < look.stamp.len() as u64 {
        return None;
    }
    let text = std::fs::read_to_string(path).ok()?;
    let mut stored = Stored::parse(&text, look)?;
    let bytes = std::fs::read(store::vault_index_path(root_dir)).ok()?;
    if !stored.names(&bytes) || !stored.files.are_unchanged(root_dir, look) {
        return None;
    }
    Some((stored.files, exo_notes::codec::decode(&bytes).ok()?))
}

/// The notes of a session.
#[derive(Default)]
pub struct NotesState {
    /// The files `index` and `docs` describe; `None` before the first use.
    files: Option<Files>,
    index: Option<Index>,
    documents: Documents,
    /// True when `index` is the one `sync` wrote; false when it was built in memory
    /// because the files changed since, no sync has run, or the index on disk is not the
    /// one its stamp names.
    pub from_disk: bool,
}

impl NotesState {
    #[cfg(test)]
    pub(crate) fn reused(&self) -> usize {
        self.documents.reused
    }

    pub fn new() -> NotesState {
        NotesState::default()
    }

    /// Brings the state in line with the vault files as they are now.
    pub fn refresh(&mut self, root_dir: &Path, config: &Config) -> Result<()> {
        let look = look(root_dir);
        if let Some(files) = &mut self.files {
            if self.index.is_some() && files.are_unchanged(root_dir, &look) {
                return Ok(());
            }
        }
        let (mut files, stored) = match from_disk(root_dir, &look) {
            Some((files, index)) => (files, Some(index)),
            None => (Files::collect(root_dir, &look, true), None),
        };
        let mut from_disk = stored.is_some();
        let refreshed = if look.stamp == INCOMPLETE {
            None
        } else {
            read_docs(root_dir, config, &self.documents, stored)
        };
        let (index, documents) = match refreshed {
            Some(pair) => pair,
            None => {
                // A checksum mismatch also disqualifies the old session bytes.
                files = Files::found(root_dir, &look);
                from_disk = false;
                let loaded = load(root_dir, config)?;
                (
                    loaded.index,
                    Documents {
                        docs: loaded.docs,
                        ..Documents::default()
                    },
                )
            }
        };
        if !from_disk {
            files.take_notes(root_dir, &look, &index);
        }
        self.files = Some(files);
        self.index = Some(index);
        self.documents = documents;
        self.from_disk = from_disk;
        Ok(())
    }

    /// [`Files::reread`], since the notes were last loaded.
    pub fn reread(&self) -> u64 {
        match &self.files {
            Some(files) => files.reread(),
            None => 0,
        }
    }

    /// Takes the stamp the files have now for that of what is held, as if they had been
    /// written again within one tick of the clock.
    #[cfg(test)]
    pub(crate) fn take_stamp(&mut self, root_dir: &Path) {
        if let Some(files) = &mut self.files {
            files.take_stamp(root_dir);
        }
    }

    /// The notes' bytes, as `Snapshot::bind` takes them.
    pub fn documents(&self) -> Vec<(&str, &str, &[u8])> {
        let mut out = Vec::with_capacity(self.documents.docs.len());
        for (vault, path, bytes) in &self.documents.docs {
            out.push((vault.as_str(), path.as_str(), bytes.as_slice()));
        }
        out
    }

    /// A snapshot for one call. `documents` is [`NotesState::documents`] of this state
    /// and `repo_ids` the configured repository ids.
    pub fn snapshot<'a>(
        &self,
        documents: &[(&str, &str, &'a [u8])],
        repo_ids: &[&str],
    ) -> Result<Snapshot<'a>> {
        match &self.index {
            Some(index) => Ok(Snapshot::bind(index.clone(), documents, repo_ids)),
            None => Err(internal("the notes were not loaded")),
        }
    }
}
