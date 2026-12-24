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
                } else if name.starts_with(b".") {
                    Place::Other
                } else {
                    Place::Notes
                }
            }
        }
    }

    /// Whether the index is made from the bytes of a file in this directory.
    fn is_read(self, name: &[u8], len: u64) -> bool {
        match self {
            Place::Vault | Place::Notes => name.ends_with(b".md") && len <= exo_notes::build::MAX_NOTE_BYTES,
            Place::Authors => name.ends_with(b".md") && len <= exo_write::authors::MAX_RECORD_BYTES,
            Place::Month => name.ends_with(b".jsonl"),
            Place::Kind | Place::Internal | Place::Writes | Place::Other => false,
        }
    }
}

/// One look at the vaults. It reads no file.
pub struct Look {
    /// The [`vault_stamp`].
    stamp: String,
    /// The files the index is made from, as the stamp names them, and whether the stamp
    /// of each was settled at the look ([`FileStamp::is_settled`]).
    read: Vec<(String, bool)>,
    began: Instant,
}

impl Look {
    fn incomplete(began: Instant) -> Look {
        Look { stamp: String::from(INCOMPLETE), read: Vec::new(), began }
    }

    /// The files whose stamp was not settled.
    fn unsettled(&self) -> BTreeSet<&str> {
        let mut out = BTreeSet::new();
        for (child, settled) in &self.read {
            if !*settled {
                out.insert(child.as_str());
            }
        }
        out
    }

    /// Whether `digests` are of files the index is made from, one for each, and none is
    /// missing for a file that is not settled.
    fn is_covered(&self, digests: &[(String, String)]) -> bool {
        if digests.is_empty() {
            return self.unsettled().is_empty();
        }
        let mut left = BTreeMap::new();
        for (child, settled) in &self.read {
            left.insert(child.as_str(), *settled);
        }
        for (child, _) in digests {
            if left.remove(child.as_str()).is_none() {
                return false;
            }
        }
        for settled in left.values() {
            if !*settled {
                return false;
            }
        }
        true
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
    let mut read: Vec<(String, bool)> = Vec::new();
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
            let FileStamp { len, modified, changed, device, inode } = stamp;
            lines.push(format!(
                "{len} {}:{} {}:{} {device}:{inode} {tag} {mode} {child}",
                modified.0, modified.1, changed.0, changed.1
            ));
            if kind.is_file() && place.is_read(name, len) {
                read.push((child, stamp.is_settled(now)));
            }
        }
    }
    lines.sort();
    let mut out = String::from("exo_tools vault stamp 4\n");
    for line in lines {
        out.push_str(&line);
        out.push('\n');
    }
    Look { stamp: out, read, began }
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

/// The SHA-256 of a file's bytes, or `-` for one that cannot be read. A write log has no
/// size limit, so the file is read a block at a time.
fn digest(root_dir: &Path, child: &str) -> String {
    let mut file = match named_file(root_dir, child) {
        Some(path) => match std::fs::File::open(path) {
            Ok(file) => file,
            Err(_) => return String::from("-"),
        },
        None => return String::from("-"),
    };
    let mut sum = exo_hash::Sha256::new();
    let mut block = [0u8; 8192];
    loop {
        match file.read(&mut block) {
            Ok(0) => return exo_hash::hex_encode(&sum.finalize()),
            Ok(n) => sum.update(&block[..n]),
            Err(e) => {
                if e.kind() != std::io::ErrorKind::Interrupted {
                    return String::from("-");
                }
            }
        }
    }
}

/// The files an index was built from, as far as it takes to tell whether they changed.
pub struct Files {
    stamp: String,
    /// The files whose stamp does not answer for their bytes yet, each with the digest
    /// of what it held before the index was built.
    unsettled: Vec<(String, String)>,
    /// From after the look at which this process first met this stamp.
    since: Instant,
    /// How many files were read again to compare them.
    reread: u64,
}

impl Files {
    /// The files `look` found. The index is to be built after this, and
    /// [`Files::take_notes`] is to have it: a write between the two then makes them other
    /// files at the next look, and costs one more build.
    pub fn found(root_dir: &Path, look: Look) -> Files {
        let since = Instant::now();
        let mut unsettled = Vec::new();
        for child in look.unsettled() {
            unsettled.push((String::from(child), digest(root_dir, child)));
        }
        Files { stamp: look.stamp.clone(), unsettled, since, reread: 0 }
    }

    /// Takes the digests of the notes from `index`, which was built from these files: a
    /// note that changed twice since [`Files::found`] can hold again what it held then,
    /// and the index what it held in between.
    pub fn take_notes(&mut self, index: &Index) {
        for (child, held) in &mut self.unsettled {
            if let Some(sum) = sum_of(index, child.as_str()) {
                *held = exo_hash::hex_encode(&sum);
            }
        }
    }

    /// Whether the files `look` found are these, unchanged. Only those whose stamp was
    /// not settled are read again, each for the last time at a look that finds it settled,
    /// or that began long enough after the first look at the stamp ([`has_waited`]).
    pub fn are_unchanged(&mut self, root_dir: &Path, look: &Look) -> bool {
        if look.stamp.as_str() == INCOMPLETE || look.stamp.as_str() != self.stamp.as_str() {
            return false;
        }
        if self.unsettled.is_empty() {
            return true;
        }
        for (child, held) in &self.unsettled {
            self.reread = self.reread.saturating_add(1);
            if digest(root_dir, child.as_str()).as_str() != held.as_str() {
                return false;
            }
        }
        let mut left = Vec::new();
        if !has_waited(self.since, look.began) {
            let unsettled = look.unsettled();
            for file in std::mem::take(&mut self.unsettled) {
                if unsettled.contains(file.0.as_str()) {
                    left.push(file);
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
        for (child, held) in &self.unsettled {
            files.push_str(&format!("read {held} {child}\n"));
        }
        stored_stamp(&files, index)
    }

    /// How many files were read again to see whether they changed.
    pub fn reread(&self) -> u64 {
        self.reread
    }
}

/// `files`, then which index was built from them.
pub fn stored_stamp(files: &str, index: &[u8]) -> String {
    format!("{files}index {} {}\n", index.len(), exo_hash::sha256_hex(index))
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
    /// stamps tell. A digest is only taken of a file that `look` found.
    pub fn parse(text: &str, look: &Look) -> Option<Stored> {
        let (unsettled, index_len) = after_files(text.strip_prefix(look.stamp.as_str())?)?;
        if !look.is_covered(&unsettled) {
            return None;
        }
        let files = Files { stamp: look.stamp.clone(), unsettled, since: Instant::now(), reread: 0 };
        Some(Stored { text: text.to_string(), files, index_len })
    }

    /// Whether `text` is what this was read from.
    pub fn is_of(&self, text: &str) -> bool {
        self.text == text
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
/// files whose stamp is `files` and from no more.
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
    let mut docs = Vec::new();
    for (vault, path, bytes) in world.documents() {
        docs.push((vault.to_string(), path.to_string(), bytes.to_vec()));
    }
    Ok(Loaded { index, docs })
}

/// The bytes of every note file, without parsing: what a stored index is bound to.
fn read_docs(root_dir: &Path, config: &Config) -> Result<Docs> {
    let write_config = config.write_config();
    let state = RootState::new();
    let root = match Root::open(root_dir, &write_config, &state) {
        Ok(root) => root,
        Err(e) => return Err(internal(&format!("open the root: {e}"))),
    };
    let (vaults, _, _) = exo_notes::load::vaults_on_disk(&root);
    let mut docs = Vec::new();
    for (id, dir) in vaults {
        let name = id.to_string();
        let walk = exo_write::fsio::walk_notes(&dir);
        for file in &walk.files {
            let small = match std::fs::metadata(&file.abs) {
                Ok(meta) => meta.len() <= exo_notes::build::MAX_NOTE_BYTES,
                Err(_) => false,
            };
            if !small {
                continue;
            }
            if let Ok(bytes) = std::fs::read(&file.abs) {
                docs.push((name.clone(), file.rel.clone(), bytes));
            }
        }
    }
    Ok(docs)
}

/// Every note read: vault, path and bytes.
type Docs = Vec<(String, String, Vec<u8>)>;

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
        let of = if at == 1 && vault != "org" { &mut vault } else { &mut path };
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

/// The index `sync` wrote and the notes it is of, when it was built from the files
/// `look` found and is the one its stamp was written for.
fn from_disk(root_dir: &Path, config: &Config, look: &Look) -> Result<Option<(Files, Index, Docs)>> {
    let text = std::fs::read_to_string(store::vault_stamp_path(root_dir)).unwrap_or_default();
    let mut stored = match Stored::parse(&text, look) {
        Some(stored) => stored,
        None => return Ok(None),
    };
    let bytes = match std::fs::read(store::vault_index_path(root_dir)) {
        Ok(bytes) => bytes,
        Err(_) => return Ok(None),
    };
    if !stored.names(&bytes) || !stored.files.are_unchanged(root_dir, look) {
        return Ok(None);
    }
    let index = match exo_notes::codec::decode(&bytes) {
        Ok(index) => index,
        Err(_) => return Ok(None),
    };
    let docs = read_docs(root_dir, config)?;
    if !is_index_of(&index, &docs) {
        return Ok(None);
    }
    Ok(Some((stored.files, index, docs)))
}

/// The notes of a session.
#[derive(Default)]
pub struct NotesState {
    /// The files `index` and `docs` describe; `None` before the first use.
    files: Option<Files>,
    index: Option<Index>,
    docs: Vec<(String, String, Vec<u8>)>,
    /// True when `index` is the one `sync` wrote; false when it was built in memory
    /// because the files changed since, no sync has run, or the index on disk is not the
    /// one its stamp names.
    pub from_disk: bool,
}

impl NotesState {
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
        if let Some((files, index, docs)) = from_disk(root_dir, config, &look)? {
            self.files = Some(files);
            self.index = Some(index);
            self.docs = docs;
            self.from_disk = true;
            return Ok(());
        }
        let mut files = Files::found(root_dir, look);
        let loaded = load(root_dir, config)?;
        files.take_notes(&loaded.index);
        self.files = Some(files);
        self.index = Some(loaded.index);
        self.docs = loaded.docs;
        self.from_disk = false;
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
            files.stamp = vault_stamp(root_dir);
        }
    }

    /// The notes' bytes, as `Snapshot::bind` takes them.
    pub fn documents(&self) -> Vec<(&str, &str, &[u8])> {
        let mut out = Vec::with_capacity(self.docs.len());
        for (vault, path, bytes) in &self.docs {
            out.push((vault.as_str(), path.as_str(), bytes.as_slice()));
        }
        out
    }

    /// A snapshot for one call. `documents` is [`NotesState::documents`] of this state
    /// and `repo_ids` the configured repository ids.
    pub fn snapshot<'a>(&self, documents: &[(&str, &str, &'a [u8])], repo_ids: &[&str]) -> Result<Snapshot<'a>> {
        match &self.index {
            Some(index) => Ok(Snapshot::bind(index.clone(), documents, repo_ids)),
            None => Err(internal("the notes were not loaded")),
        }
    }
}
