//! Opening a repository, and its objects by type.

use std::path::{Path, PathBuf};
use std::time::Instant;

use crate::error::{Error, Limits, Result};
use crate::id::{HashKind, Kind, Oid, Prefix};
use crate::io::read_file;
use crate::object::{Commit, Tag, TreeEntry, parse_commit, parse_tag, parse_tree};
use crate::odb::Odb;
use crate::refs::PackedRef;
use crate::stamp::FileStamp;

/// `packed-refs` as last parsed, and the file's stamp then.
pub(crate) struct PackedCache {
    pub(crate) stamp: FileStamp,
    /// What the file held, until its stamp is settled: the file is read again each
    /// time and compared with this. `None` when the stamp alone answers for it.
    pub(crate) unsettled: Option<Vec<u8>>,
    /// From after the first look that found this stamp.
    pub(crate) since: Instant,
    pub(crate) refs: Vec<PackedRef>,
}

/// A git repository, open for reading.
///
/// Reads take `&mut self`: the reader keeps open pack files and a small cache of delta
/// bases, and uses no interior mutability. Open one per thread; opening reads the pack
/// indexes and nothing else.
pub struct Repo {
    pub(crate) git_dir: PathBuf,
    bare: bool,
    pub(crate) odb: Odb,
    pub(crate) limits: Limits,
    pub(crate) packed: Option<PackedCache>,
}

fn is_dir(path: &Path) -> bool {
    match std::fs::metadata(path) {
        Ok(m) => m.is_dir(),
        Err(_) => false,
    }
}

fn is_file(path: &Path) -> bool {
    match std::fs::metadata(path) {
        Ok(m) => m.is_file(),
        Err(_) => false,
    }
}

/// True when `dir` has what git asks of a git directory: `objects`, `refs` and `HEAD`.
fn is_git_dir(dir: &Path) -> bool {
    is_dir(&dir.join("objects")) && is_dir(&dir.join("refs")) && is_file(&dir.join("HEAD"))
}

/// The git directory for `path`, and whether `path` is that directory itself (a bare
/// repository, or a `.git` named directly). No directory above `path` is looked at.
fn discover(path: &Path) -> Result<(PathBuf, bool)> {
    if is_git_dir(path) {
        return Ok((path.to_path_buf(), true));
    }
    let dot = path.join(".git");
    if is_git_dir(&dot) {
        return Ok((dot, false));
    }
    if is_file(&dot) {
        return Err(Error::Unsupported(format!(
            "{}: `.git` is a file that names a git directory elsewhere (a linked worktree or a submodule), which this reader does not follow",
            path.display()
        )));
    }
    Err(Error::NotFound(format!(
        "{}: not a git repository",
        path.display()
    )))
}

/// Refuses what `config` says this reader cannot read: SHA-256 object names and the
/// reftable ref store. Like the reference, this looks for the setting on a line of its
/// own, whatever the whitespace and case, and does not parse sections.
fn check_config(git_dir: &Path) -> Result<()> {
    let Some(config) = read_file(&git_dir.join("config"), 1 << 20)? else {
        return Ok(());
    };
    for line in config.split(|b| *b == b'\n') {
        let mut setting: Vec<u8> = Vec::new();
        for b in line {
            if !b.is_ascii_whitespace() {
                setting.push(b.to_ascii_lowercase());
            }
        }
        if setting == b"objectformat=sha256" {
            return Err(Error::Unsupported(format!(
                "open {}: the repository names its objects with SHA-256, and this build reads SHA-1 repositories only",
                git_dir.display()
            )));
        }
        if setting == b"refstorage=reftable" {
            return Err(Error::Unsupported(format!(
                "open {}: the repository keeps its refs in reftable files, and this build reads loose and packed refs only",
                git_dir.display()
            )));
        }
    }
    Ok(())
}

impl Repo {
    /// Opens the repository at `path`: a bare repository or a git directory, or a
    /// working tree whose `.git` is a directory.
    pub fn open(path: &Path) -> Result<Repo> {
        Repo::open_with(path, Limits::DEFAULT)
    }

    pub fn open_with(path: &Path, limits: Limits) -> Result<Repo> {
        let (git_dir, bare) = discover(path)?;
        if is_file(&git_dir.join("commondir")) {
            return Err(Error::Unsupported(format!(
                "{}: a linked worktree's git directory (it has `commondir`), which this reader does not follow",
                git_dir.display()
            )));
        }
        check_config(&git_dir)?;
        let odb = Odb::open(&git_dir.join("objects"), HashKind::Sha1, limits)?;
        Ok(Repo {
            git_dir,
            bare,
            odb,
            limits,
            packed: None,
        })
    }

    /// The git directory: the repository itself when bare, else its `.git`.
    pub fn git_dir(&self) -> &Path {
        &self.git_dir
    }

    /// True when the path given to `open` was the git directory itself.
    pub fn is_bare(&self) -> bool {
        self.bare
    }

    pub fn hash_kind(&self) -> HashKind {
        self.odb.hash()
    }

    pub fn limits(&self) -> &Limits {
        &self.limits
    }

    /// The object database, for reads that are not by type.
    pub fn odb(&mut self) -> &mut Odb {
        &mut self.odb
    }

    /// Looks for packs written since the repository was opened. Reads do this by
    /// themselves when an object is missing.
    pub fn refresh(&mut self) -> Result<bool> {
        self.odb.refresh()
    }

    /// The kind and content of `id`. `NotFound` when there is no such object.
    pub fn read_object(&mut self, id: &Oid) -> Result<(Kind, Vec<u8>)> {
        match self.odb.read(id)? {
            Some(found) => Ok(found),
            None => Err(Error::NotFound(format!("no object {id}"))),
        }
    }

    /// [`Repo::read_object`], checking that the content hashes to `id`.
    pub fn read_object_verified(&mut self, id: &Oid) -> Result<(Kind, Vec<u8>)> {
        match self.odb.read_verified(id)? {
            Some(found) => Ok(found),
            None => Err(Error::NotFound(format!("no object {id}"))),
        }
    }

    /// The kind and size of `id`; `None` when there is no such object.
    pub fn object_header(&mut self, id: &Oid) -> Result<Option<(Kind, u64)>> {
        self.odb.header(id)
    }

    fn read_kind(&mut self, id: &Oid, want: Kind) -> Result<Vec<u8>> {
        let (kind, data) = match self.odb.read(id)? {
            Some(found) => found,
            None => return Err(Error::NotFound(format!("no {} {id}", want.name()))),
        };
        if kind != want {
            return Err(Error::NotFound(format!(
                "object {id} is a {}, not a {}",
                kind.name(),
                want.name()
            )));
        }
        Ok(data)
    }

    /// True when `id` is a commit in this repository. An unreadable object is not one.
    pub fn has_commit(&mut self, id: &Oid) -> bool {
        matches!(self.odb.header(id), Ok(Some((Kind::Commit, _))))
    }

    /// Reads a commit. `NotFound` when `id` is absent or not a commit.
    pub fn commit(&mut self, id: &Oid) -> Result<Commit> {
        let data = self.read_kind(id, Kind::Commit)?;
        parse_commit(&data).map_err(|e| about(id, e))
    }

    /// Reads a tree's entries, in stored order.
    pub fn tree(&mut self, id: &Oid) -> Result<Vec<TreeEntry>> {
        let data = self.read_kind(id, Kind::Tree)?;
        parse_tree(&data, self.odb.hash()).map_err(|e| about(id, e))
    }

    /// Reads an annotated tag.
    pub fn tag(&mut self, id: &Oid) -> Result<Tag> {
        let data = self.read_kind(id, Kind::Tag)?;
        parse_tag(&data).map_err(|e| about(id, e))
    }

    /// The bytes of a blob. `NotFound` when `id` is absent or not a blob.
    pub fn blob(&mut self, id: &Oid) -> Result<Vec<u8>> {
        self.read_kind(id, Kind::Blob)
    }

    /// The size of an object in bytes, from its header. Like the reference's
    /// `blob_size`, this does not ask that the object be a blob.
    pub fn blob_size(&mut self, id: &Oid) -> Result<u64> {
        match self.odb.header(id)? {
            Some((_, size)) => Ok(size),
            None => Err(Error::NotFound(format!("no object {id}"))),
        }
    }

    /// Follows annotated tags from `id` to the first object that is not a tag.
    pub fn peel_tags(&mut self, id: &Oid) -> Result<(Oid, Kind)> {
        let mut cur = *id;
        let mut depth = 0usize;
        loop {
            let kind = match self.odb.header(&cur)? {
                Some((kind, _)) => kind,
                None => return Err(Error::NotFound(format!("no object {cur}"))),
            };
            if kind != Kind::Tag {
                return Ok((cur, kind));
            }
            depth += 1;
            if depth > self.limits.max_tag_depth {
                return Err(Error::Limit(format!(
                    "{id}: more than {} tags of tags",
                    self.limits.max_tag_depth
                )));
            }
            cur = self.tag(&cur)?.target;
        }
    }

    /// The commit `id` is or, through tags, leads to. `NotFound` otherwise.
    pub fn peel_to_commit(&mut self, id: &Oid) -> Result<Oid> {
        let (end, kind) = self.peel_tags(id)?;
        if kind != Kind::Commit {
            return Err(Error::NotFound(format!(
                "{id} leads to a {}, not to a commit",
                kind.name()
            )));
        }
        Ok(end)
    }

    /// The tree `id` is or leads to: through tags, and from a commit to its tree.
    pub fn peel_to_tree(&mut self, id: &Oid) -> Result<Oid> {
        let (end, kind) = self.peel_tags(id)?;
        match kind {
            Kind::Tree => Ok(end),
            Kind::Commit => Ok(self.commit(&end)?.tree),
            _ => Err(Error::NotFound(format!(
                "{id} leads to a {}, not to a tree",
                kind.name()
            ))),
        }
    }

    /// The one object whose id starts with `prefix`. `NotFound` when there is none,
    /// `Ambiguous` when there are several.
    pub fn find_prefix(&mut self, prefix: &Prefix) -> Result<Oid> {
        let found = self.odb.find_prefix(prefix)?;
        match found.as_slice() {
            [] => Err(Error::NotFound(format!(
                "no object starts with {}",
                prefix.to_hex()
            ))),
            [one] => Ok(*one),
            _ => Err(Error::Ambiguous(format!(
                "more than one object starts with {}",
                prefix.to_hex()
            ))),
        }
    }
}

/// Puts the object's id in front of an error's text.
fn about(id: &Oid, e: Error) -> Error {
    match e {
        Error::Corrupt(m) => Error::Corrupt(format!("{id}: {m}")),
        other => other,
    }
}
