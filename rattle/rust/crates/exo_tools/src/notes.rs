//! The notes of a root, as a session holds them: the index and the bytes of the notes
//! it was built from, ready to be bound into a `Snapshot` for one call.
//!
//! `sync` writes the index (`exo_notes::codec`) and a stamp of the vault files it was
//! built from. A session uses that index while the stamp still describes the files and
//! names that index. When the files changed since (a `note_append`, an edit by hand), or
//! the index is another one, it builds the index again in memory from the files as they
//! are, and never writes it.

use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use exo_config::Config;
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

/// Entries under `<root>/vaults`, including the write log. Even an
/// empty folder or a link can change the counts. Hex keeps each name on one line
/// and distinguishes invalid UTF-8 from a literal replacement character.
pub fn vault_stamp(root_dir: &Path) -> String {
    let base = root_dir.join("vaults");
    let mut lines: Vec<String> = Vec::new();
    // Open the same paths as vaults_on_disk. The parent can be searchable
    // without being listable, and only the three kind directories may be links.
    let mut stack: Vec<(PathBuf, String, usize)> = Vec::new();
    for kind in ["person", "team", "agent"] {
        stack.push((base.join(kind), String::from(kind), 1));
    }
    let org = base.join("org");
    if is_plain_dir(&org) {
        stack.push((org, String::from("org"), 1));
    }
    let mut listed = 0usize;
    while let Some((dir, rel, depth)) = stack.pop() {
        // A linked parent can be retargeted to a tree with identical names
        // and file times. A directory change time can also reveal an entry
        // added and removed between the stamp and the next check.
        let parent = depth == 1 && rel != "org";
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
                Err(_) => return String::from(INCOMPLETE),
            };
            listed = listed.saturating_add(1);
            if listed > STAMP_MAX_ENTRIES {
                return String::from(INCOMPLETE);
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
            let name = exo_hash::hex_encode(entry.file_name().as_os_str().as_encoded_bytes());
            let child = format!("{rel}/{name}");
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
                    return String::from(INCOMPLETE);
                }
                stack.push((entry.path(), child, depth + 1));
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
            let modified = match meta.modified() {
                Ok(time) => match time.duration_since(std::time::UNIX_EPOCH) {
                    Ok(d) => d.as_nanos(),
                    Err(_) => 0,
                },
                Err(_) => 0,
            };
            let mode = meta.mode();
            lines.push(format!("{} {} {tag} {mode} {child}", meta.len(), modified));
        }
    }
    lines.sort();
    let mut out = String::from("exo_tools vault stamp 3\n");
    for line in lines {
        out.push_str(&line);
        out.push('\n');
    }
    out
}

/// What `vault/stamp` holds: the stamp of the files an index was built from, then which
/// index that is, by length and SHA-256. The two files are written one after the other,
/// and after `rm -rf index/` two processes can write them at once
/// (`Lease::still_held`), so a stamp alone does not say which index lies beside it.
pub fn stored_stamp(files: &str, index: &[u8]) -> String {
    format!("{files}index {} {}\n", index.len(), exo_hash::sha256_hex(index))
}

/// The length of the index that `stored` was written for, when it was built from the
/// files that `files` describes and from no more: the digest ends the stamp.
pub fn stored_len(stored: &str, files: &str) -> Option<u64> {
    if files == INCOMPLETE {
        return None;
    }
    let index = stored.strip_prefix(files)?.strip_prefix("index ")?.strip_suffix('\n')?;
    let (len, digest) = index.split_once(' ')?;
    if digest.len() != 64 {
        return None;
    }
    len.parse().ok()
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
fn read_docs(root_dir: &Path, config: &Config) -> Result<Vec<(String, String, Vec<u8>)>> {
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

/// The notes of a session.
#[derive(Default)]
pub struct NotesState {
    /// The stamp of the files `index` and `docs` describe; `None` before the first use.
    stamp: Option<String>,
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
        let now = vault_stamp(root_dir);
        if now.as_str() != INCOMPLETE
            && self.index.is_some()
            && self.stamp.as_deref() == Some(now.as_str())
        {
            return Ok(());
        }
        // The index sync wrote, when it still describes these files and is the one its
        // stamp was written for.
        let stored = std::fs::read_to_string(store::vault_stamp_path(root_dir)).unwrap_or_default();
        if stored_len(&stored, &now).is_some() {
            if let Ok(bytes) = std::fs::read(store::vault_index_path(root_dir)) {
                if stored == stored_stamp(&now, &bytes) {
                    if let Ok(index) = exo_notes::codec::decode(&bytes) {
                        self.docs = read_docs(root_dir, config)?;
                        self.index = Some(index);
                        self.stamp = Some(now);
                        self.from_disk = true;
                        return Ok(());
                    }
                }
            }
        }
        let loaded = load(root_dir, config)?;
        self.index = Some(loaded.index);
        self.docs = loaded.docs;
        self.stamp = Some(now);
        self.from_disk = false;
        Ok(())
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
