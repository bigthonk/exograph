//! A history held in memory, for tests that need no repository: a working tree to
//! write files into, commits, merges, refs, and the failures a real repository can
//! show (a missing parent, a tree past the tree budget).
//!
//! Object ids are made from the content with FNV-1a, not SHA-1: equal content has an
//! equal id and that is all the history model asks of them.

use std::collections::{HashMap, HashSet};

use exo_git::{ChangeStatus, Oid};
use exo_text::run::{fnv1a, fnv1a_more};

use crate::source::{Change, CommitInfo, Error, FileRef, Person, Result, Source};

const MODE_FILE: u32 = 0o100644;
const MODE_LINK: u32 = 0o120000;
const MODE_TYPE_MASK: u32 = 0o170000;

#[derive(Clone, Debug)]
struct MemCommit {
    info: CommitInfo,
    /// `(path, mode, blob)`, sorted by path.
    tree: Vec<(String, u32, Oid)>,
}

/// See the module text.
#[derive(Clone, Debug)]
pub struct MemRepo {
    commits: HashMap<Oid, MemCommit>,
    blobs: HashMap<Oid, Vec<u8>>,
    refs: HashMap<String, Oid>,
    /// Commits whose tree is "past the tree budget".
    bombs: HashSet<Oid>,
    /// The working tree: `(path, mode, blob)`, sorted by path.
    work: Vec<(String, u32, Oid)>,
    /// The parents of the next commit.
    parents: Vec<Oid>,
    /// The author and committer of the next commit.
    pub name: String,
    pub email: String,
    /// The time of the next commit; each commit adds 60 to it.
    pub time: i64,
}

fn make_oid(tag: &[u8], data: &[u8]) -> Oid {
    let a = fnv1a_more(fnv1a(tag), data);
    let b = fnv1a_more(a, b"second");
    let c = fnv1a_more(b, b"third");
    let mut raw = [0u8; 20];
    raw[..8].copy_from_slice(&a.to_be_bytes());
    raw[8..16].copy_from_slice(&b.to_be_bytes());
    raw[16..].copy_from_slice(&c.to_be_bytes()[..4]);
    Oid::from_sha1(raw)
}

impl Default for MemRepo {
    fn default() -> MemRepo {
        MemRepo::new()
    }
}

impl MemRepo {
    pub fn new() -> MemRepo {
        MemRepo {
            commits: HashMap::new(),
            blobs: HashMap::new(),
            refs: HashMap::new(),
            bombs: HashSet::new(),
            work: Vec::new(),
            parents: Vec::new(),
            name: String::from("Ada"),
            email: String::from("ada@example.test"),
            time: 1_700_000_000,
        }
    }

    /// Stores a blob and returns its id.
    pub fn add_blob(&mut self, bytes: &[u8]) -> Oid {
        let oid = make_oid(b"blob", bytes);
        self.blobs.insert(oid, bytes.to_vec());
        oid
    }

    fn set(&mut self, path: &str, mode: u32, oid: Oid) {
        match self
            .work
            .binary_search_by(|entry| entry.0.as_str().cmp(path))
        {
            Ok(at) => self.work[at] = (String::from(path), mode, oid),
            Err(at) => self.work.insert(at, (String::from(path), mode, oid)),
        }
    }

    /// Writes a file into the working tree.
    pub fn write(&mut self, path: &str, bytes: &[u8]) {
        let oid = self.add_blob(bytes);
        self.set(path, MODE_FILE, oid);
    }

    /// Writes a file with a given mode (0o100755, 0o120000).
    pub fn write_mode(&mut self, path: &str, bytes: &[u8], mode: u32) {
        let oid = self.add_blob(bytes);
        self.set(path, mode, oid);
    }

    /// Puts a file into the working tree whose blob the repository does not hold.
    pub fn write_missing(&mut self, path: &str, bytes: &[u8]) {
        let oid = make_oid(b"blob", bytes);
        self.blobs.remove(&oid);
        self.set(path, MODE_FILE, oid);
    }

    pub fn remove(&mut self, path: &str) {
        if let Ok(at) = self
            .work
            .binary_search_by(|entry| entry.0.as_str().cmp(path))
        {
            self.work.remove(at);
        }
    }

    /// Commits the working tree on top of the current head.
    pub fn commit_work(&mut self, message: &str) -> Oid {
        let mut data: Vec<u8> = Vec::new();
        for parent in &self.parents {
            data.extend_from_slice(parent.as_bytes());
        }
        for (path, mode, oid) in &self.work {
            data.extend_from_slice(path.as_bytes());
            data.push(0);
            data.extend_from_slice(&mode.to_be_bytes());
            data.extend_from_slice(oid.as_bytes());
        }
        data.extend_from_slice(self.name.as_bytes());
        data.push(0);
        data.extend_from_slice(self.email.as_bytes());
        data.push(0);
        data.extend_from_slice(&self.time.to_be_bytes());
        data.extend_from_slice(message.as_bytes());
        let oid = make_oid(b"commit", &data);
        let who = Person {
            name: self.name.clone(),
            email: self.email.clone(),
            time: self.time,
        };
        self.commits.insert(
            oid,
            MemCommit {
                info: CommitInfo {
                    oid,
                    parents: self.parents.clone(),
                    author: who.clone(),
                    committer: who,
                    message: String::from(message),
                },
                tree: self.work.clone(),
            },
        );
        self.parents = vec![oid];
        self.time = self.time.saturating_add(60);
        oid
    }

    /// A commit of exactly these files with no parent, off to the side: the head and
    /// the working tree stay as they are. For a notes tree.
    pub fn commit_tree(&mut self, files: &[(&str, &[u8])], message: &str) -> Oid {
        let work = self.work.clone();
        let parents = self.parents.clone();
        self.work.clear();
        self.parents.clear();
        for (path, bytes) in files {
            self.write(path, bytes);
        }
        let oid = self.commit_work(message);
        self.work = work;
        self.parents = parents;
        oid
    }

    /// Makes `oid` the head: its tree becomes the working tree.
    pub fn checkout(&mut self, oid: &Oid) {
        if let Some(found) = self.commits.get(oid) {
            self.work = found.tree.clone();
            self.parents = vec![*oid];
        }
    }

    /// Starts a history with no parent: an empty working tree.
    pub fn orphan(&mut self) {
        self.work.clear();
        self.parents.clear();
    }

    /// Commits a merge of `other` into the head. Files of `other` that the working tree
    /// lacks are taken over; the caller writes whatever else the merge should hold
    /// before calling.
    pub fn merge(&mut self, other: &Oid, message: &str) -> Oid {
        let theirs = match self.commits.get(other) {
            Some(found) => found.tree.clone(),
            None => Vec::new(),
        };
        for (path, mode, oid) in theirs {
            if self
                .work
                .binary_search_by(|entry| entry.0.as_str().cmp(&path))
                .is_err()
            {
                self.set(&path, mode, oid);
            }
        }
        self.parents.push(*other);
        self.commit_work(message)
    }

    pub fn set_ref(&mut self, name: &str, oid: &Oid) {
        self.refs.insert(String::from(name), *oid);
    }

    pub fn remove_ref(&mut self, name: &str) {
        self.refs.remove(name);
    }

    /// Takes a commit out of the repository, as a shallow clone lacks it.
    pub fn forget_commit(&mut self, oid: &Oid) {
        self.commits.remove(oid);
    }

    /// Marks a commit's tree as past the tree budget.
    pub fn make_bomb(&mut self, oid: &Oid) {
        self.bombs.insert(*oid);
    }

    fn tree_of(&self, oid: &Oid) -> Result<&MemCommit> {
        match self.commits.get(oid) {
            Some(found) => {
                if self.bombs.contains(oid) {
                    Err(Error::NotIndexed(format!(
                        "the tree of {oid} is past the tree budget"
                    )))
                } else {
                    Ok(found)
                }
            }
            None => Err(Error::NotFound(format!("no commit {oid}"))),
        }
    }
}

impl Source for MemRepo {
    fn commit(&mut self, id: &Oid) -> Result<CommitInfo> {
        match self.commits.get(id) {
            Some(found) => Ok(found.info.clone()),
            None => Err(Error::NotFound(format!("no commit {id}"))),
        }
    }

    fn has_commit(&mut self, id: &Oid) -> bool {
        self.commits.contains_key(id)
    }

    fn diff_commits(&mut self, old: Option<&Oid>, new: &Oid) -> Result<Vec<Change>> {
        let empty: Vec<(String, u32, Oid)> = Vec::new();
        let old_tree = match old {
            Some(old) => &self.tree_of(old)?.tree,
            None => &empty,
        };
        let new_tree = &self.tree_of(new)?.tree;
        let mut out = Vec::new();
        let mut i = 0;
        let mut j = 0;
        while i < old_tree.len() || j < new_tree.len() {
            let order = if i == old_tree.len() {
                core::cmp::Ordering::Greater
            } else if j == new_tree.len() {
                core::cmp::Ordering::Less
            } else {
                old_tree[i].0.cmp(&new_tree[j].0)
            };
            match order {
                core::cmp::Ordering::Less => {
                    let (path, mode, oid) = &old_tree[i];
                    out.push(Change {
                        path: path.clone(),
                        status: ChangeStatus::Deleted,
                        old: Some(*oid),
                        new: None,
                        old_mode: Some(*mode),
                        new_mode: None,
                    });
                    i += 1;
                }
                core::cmp::Ordering::Greater => {
                    let (path, mode, oid) = &new_tree[j];
                    out.push(Change {
                        path: path.clone(),
                        status: ChangeStatus::Added,
                        old: None,
                        new: Some(*oid),
                        old_mode: None,
                        new_mode: Some(*mode),
                    });
                    j += 1;
                }
                core::cmp::Ordering::Equal => {
                    let (path, old_mode, old_oid) = &old_tree[i];
                    let (_, new_mode, new_oid) = &new_tree[j];
                    if old_mode != new_mode || old_oid != new_oid {
                        let retyped = old_mode & MODE_TYPE_MASK != new_mode & MODE_TYPE_MASK
                            || (*old_mode == MODE_LINK) != (*new_mode == MODE_LINK);
                        out.push(Change {
                            path: path.clone(),
                            status: if retyped {
                                ChangeStatus::TypeChanged
                            } else {
                                ChangeStatus::Modified
                            },
                            old: Some(*old_oid),
                            new: Some(*new_oid),
                            old_mode: Some(*old_mode),
                            new_mode: Some(*new_mode),
                        });
                    }
                    i += 1;
                    j += 1;
                }
            }
        }
        Ok(out)
    }

    fn blob_size(&mut self, id: &Oid) -> Result<u64> {
        match self.blobs.get(id) {
            Some(bytes) => Ok(bytes.len() as u64),
            None => Err(Error::NotFound(format!("no object {id}"))),
        }
    }

    fn blob(&mut self, id: &Oid) -> Result<Vec<u8>> {
        match self.blobs.get(id) {
            Some(bytes) => Ok(bytes.clone()),
            None => Err(Error::NotFound(format!("no object {id}"))),
        }
    }

    fn file_at(&mut self, commit: &Oid, path: &str) -> Result<Option<FileRef>> {
        let tree = &self.tree_of(commit)?.tree;
        match tree.binary_search_by(|entry| entry.0.as_str().cmp(path)) {
            Ok(at) => Ok(Some(FileRef {
                mode: tree[at].1,
                oid: tree[at].2,
            })),
            Err(_) => Ok(None),
        }
    }

    fn list_files(&mut self, commit: &Oid) -> Result<Vec<(String, Oid)>> {
        let tree = &self.tree_of(commit)?.tree;
        let mut out = Vec::with_capacity(tree.len());
        for (path, _, oid) in tree {
            out.push((path.clone(), *oid));
        }
        Ok(out)
    }

    fn resolve_ref(&mut self, name: &str) -> Option<Oid> {
        self.refs.get(name).copied()
    }

    fn resolve_rev(&mut self, text: &str) -> Result<Oid> {
        for prefix in ["", "refs/", "refs/tags/", "refs/heads/", "refs/remotes/"] {
            let mut name = String::from(prefix);
            name.push_str(text);
            if let Some(oid) = self.refs.get(&name) {
                return Ok(*oid);
            }
        }
        let mut found: Option<Oid> = None;
        if text.len() >= 7 {
            let wanted = text.to_ascii_lowercase();
            for oid in self.commits.keys() {
                if oid.to_hex().starts_with(&wanted) {
                    if found.is_some() {
                        return Err(Error::NotFound(format!("{text} names several commits")));
                    }
                    found = Some(*oid);
                }
            }
        }
        match found {
            Some(oid) => Ok(oid),
            None => Err(Error::NotFound(format!("no revision {text}"))),
        }
    }
}
