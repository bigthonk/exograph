//! Walks: a path in a tree, every file of a tree, the difference of two trees, and
//! the history of commits. All loops; nothing recurses.

use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap, HashSet};

use crate::error::{Error, Result};
use crate::id::Oid;
use crate::object::{MODE_TYPE_MASK, TreeEntry};
use crate::repo::Repo;

/// A file of a tree: anything that is not a directory, so symbolic links and
/// submodules (mode 0160000, whose id names a commit elsewhere) are files here.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct FileEntry {
    /// `/`-separated, relative to the root of the tree. Bytes: git paths need not be
    /// UTF-8.
    pub path: Vec<u8>,
    pub mode: u32,
    pub oid: Oid,
}

/// Every file under a tree.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TreeListing {
    /// Sorted by path, bytewise.
    pub entries: Vec<FileEntry>,
    /// Entries left out because the tree that holds them is malformed: a name that is
    /// empty, `.`, `..` or holds a `/`, or a path that another entry already took.
    pub skipped_malformed: u64,
}

/// How a path changed.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum ChangeStatus {
    Added,
    Modified,
    Deleted,
    /// The entry changed kind: between a regular file, a symbolic link and a submodule.
    TypeChanged,
}

impl ChangeStatus {
    /// `A`, `M`, `D` or `T`, as `git diff-tree` writes them.
    pub fn letter(self) -> &'static str {
        match self {
            ChangeStatus::Added => "A",
            ChangeStatus::Modified => "M",
            ChangeStatus::Deleted => "D",
            ChangeStatus::TypeChanged => "T",
        }
    }
}

/// One changed file. No rename detection: a rename is a `Deleted` and an `Added`.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Change {
    pub path: Vec<u8>,
    pub status: ChangeStatus,
    /// `None` when added.
    pub old: Option<Oid>,
    /// `None` when deleted.
    pub new: Option<Oid>,
    pub old_mode: Option<u32>,
    pub new_mode: Option<u32>,
}

/// The first-parent history of a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FirstParentChain {
    /// Head first. The stop commit, when reached, is not included.
    pub commits: Vec<Oid>,
    /// True when the walk ended at the stop commit.
    pub reached_stop: bool,
    /// True when the walk ended because it reached the caller's limit.
    pub truncated: bool,
}

/// The commits a walk found.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommitWalk {
    /// Newest committer time first; ties by id, largest first.
    pub commits: Vec<Oid>,
    /// True when the walk ended because it reached the caller's limit: commits are
    /// missing, and with hidden commits some listed ones might have been hidden later.
    pub truncated: bool,
}

/// What a listing or a diff has read, against the limits.
struct Budget {
    entries: u64,
    path_bytes: u64,
    max_entries: u64,
    max_path_bytes: u64,
}

impl Budget {
    fn spend(&mut self, entries: u64, path_bytes: u64) -> Result<()> {
        self.entries = self.entries.saturating_add(entries);
        self.path_bytes = self.path_bytes.saturating_add(path_bytes);
        if self.entries > self.max_entries || self.path_bytes > self.max_path_bytes {
            return Err(Error::TooLarge(format!(
                "a tree expands to more than {} entries or {} bytes of paths",
                self.max_entries, self.max_path_bytes
            )));
        }
        Ok(())
    }
}

fn join_path(prefix: &[u8], name: &[u8]) -> Vec<u8> {
    let mut path = Vec::with_capacity(prefix.len() + name.len() + 1);
    path.extend_from_slice(prefix);
    path.extend_from_slice(name);
    path
}

/// The entries of one side of a diff: sound names only, sorted by name, one entry per
/// name (the last one stored wins).
fn by_name(entries: Vec<TreeEntry>, skip_gitlinks: bool) -> Vec<TreeEntry> {
    let mut kept: Vec<TreeEntry> = Vec::new();
    for e in entries {
        if e.has_sound_name() && !(skip_gitlinks && e.is_gitlink()) {
            kept.push(e);
        }
    }
    kept.sort_by(|a, b| a.name.cmp(&b.name));
    let mut out: Vec<TreeEntry> = Vec::new();
    for e in kept {
        let same = match out.last() {
            Some(last) => last.name == e.name,
            None => false,
        };
        if same {
            out.pop();
        }
        out.push(e);
    }
    out
}

/// The row for one name that is a file on at least one side; `None` when unchanged.
fn file_change(path: &[u8], old: Option<&TreeEntry>, new: Option<&TreeEntry>) -> Option<Change> {
    let status = match (old, new) {
        (None, None) => return None,
        (None, Some(_)) => ChangeStatus::Added,
        (Some(_), None) => ChangeStatus::Deleted,
        (Some(a), Some(b)) => {
            if a.oid == b.oid && a.mode == b.mode {
                return None;
            }
            if a.mode & MODE_TYPE_MASK != b.mode & MODE_TYPE_MASK {
                ChangeStatus::TypeChanged
            } else {
                ChangeStatus::Modified
            }
        }
    };
    Some(Change {
        path: path.to_vec(),
        status,
        old: old.map(|e| e.oid),
        new: new.map(|e| e.oid),
        old_mode: old.map(|e| e.mode),
        new_mode: new.map(|e| e.mode),
    })
}

/// A commit waiting in a walk, ordered by time and then id.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Queued {
    time: i64,
    id: Oid,
}

/// The state of one commit walk.
struct WalkState {
    /// For each commit met: `WANTED`, `HIDDEN`, `QUEUED`.
    flags: HashMap<Oid, u8>,
    /// The parents of the queued commits, read when they were queued.
    parents: HashMap<Oid, Vec<Oid>>,
    queue: BinaryHeap<Queued>,
    /// Queued commits that are wanted and not hidden. The walk has work while it is
    /// not 0.
    live: u64,
}

const WANTED: u8 = 1;
const HIDDEN: u8 = 2;
const QUEUED: u8 = 4;

/// How many hidden commits a walk still reads once nothing wanted is queued, so that a
/// hidden commit older than what it hides can still hide it. git's `SLOP`.
const HIDDEN_SLOP: u32 = 5;

impl Repo {
    /// The entry at `path` in the tree `tree`: a file, a directory or a submodule.
    /// Empty parts of the path are ignored (`a//b/` is `a/b`). `None` when there is
    /// no such entry.
    pub fn tree_entry_at(&mut self, tree: &Oid, path: &[u8]) -> Result<Option<TreeEntry>> {
        let mut parts: Vec<&[u8]> = Vec::new();
        for part in path.split(|b| *b == b'/') {
            if !part.is_empty() {
                parts.push(part);
            }
        }
        let mut cur = *tree;
        let mut found: Option<TreeEntry> = None;
        for (i, part) in parts.iter().enumerate() {
            let entries = self.tree(&cur)?;
            let last = i + 1 == parts.len();
            let mut hit: Option<TreeEntry> = None;
            for e in entries {
                // A directory on the way must be a tree; the last part may be anything.
                if e.name == *part && (last || e.is_tree()) {
                    hit = Some(e);
                    break;
                }
            }
            let Some(e) = hit else {
                return Ok(None);
            };
            cur = e.oid;
            found = Some(e);
        }
        Ok(found)
    }

    /// The entry at `path` in the tree of `commit`. See [`Repo::tree_entry_at`].
    pub fn entry_at(&mut self, commit: &Oid, path: &[u8]) -> Result<Option<TreeEntry>> {
        let tree = self.commit(commit)?.tree;
        self.tree_entry_at(&tree, path)
    }

    /// Every file under `tree`, with its full path, sorted by path. Directories that
    /// nest deeper than `max_tree_depth` are `Limit`; a tree that expands past
    /// `max_tree_entries` or `max_tree_path_bytes` is `TooLarge` (trees that share
    /// subtrees can name far more paths than they take bytes).
    pub fn list_tree(&mut self, tree: &Oid) -> Result<TreeListing> {
        let mut listing = TreeListing::default();
        let mut budget = Budget {
            entries: 0,
            path_bytes: 0,
            max_entries: self.limits.max_tree_entries,
            max_path_bytes: self.limits.max_tree_path_bytes,
        };
        // (tree, the path of that tree with its closing `/`, depth)
        let mut stack: Vec<(Oid, Vec<u8>, usize)> = vec![(*tree, Vec::new(), 0)];
        while let Some((id, prefix, depth)) = stack.pop() {
            let entries = self.tree(&id)?;
            let mut bytes: u64 = 0;
            for e in &entries {
                bytes = bytes.saturating_add((prefix.len() + e.name.len()) as u64);
            }
            budget.spend(entries.len() as u64, bytes)?;
            for e in entries {
                if !e.has_sound_name() {
                    listing.skipped_malformed += 1;
                    continue;
                }
                let mut path = join_path(&prefix, &e.name);
                if e.is_tree() {
                    if depth >= self.limits.max_tree_depth {
                        return Err(Error::Limit(format!(
                            "tree {tree}: directories nest deeper than {}",
                            self.limits.max_tree_depth
                        )));
                    }
                    path.push(b'/');
                    stack.push((e.oid, path, depth + 1));
                } else {
                    listing.entries.push(FileEntry {
                        path,
                        mode: e.mode,
                        oid: e.oid,
                    });
                }
            }
        }
        listing.entries.sort();
        // Sorted by path, then mode and id: which copy of a path is kept does not
        // depend on the order of the tree.
        let mut unique: Vec<FileEntry> = Vec::new();
        for e in std::mem::take(&mut listing.entries) {
            let same = match unique.last() {
                Some(last) => last.path == e.path,
                None => false,
            };
            if same {
                listing.skipped_malformed += 1;
            } else {
                unique.push(e);
            }
        }
        listing.entries = unique;
        Ok(listing)
    }

    /// Every file in the tree of `commit`. See [`Repo::list_tree`].
    pub fn list_files(&mut self, commit: &Oid) -> Result<TreeListing> {
        let tree = self.commit(commit)?.tree;
        self.list_tree(&tree)
    }

    /// What changed from tree `old` to tree `new`; `None` is the empty tree. Sorted
    /// by path. Only directories that differ are read. A name that is a file on one
    /// side and a directory on the other gives a row for the file and rows for the
    /// files under the directory, as `git diff-tree -r` does. With `skip_gitlinks`,
    /// submodule entries are treated as absent, as in the reference.
    pub fn diff_trees(
        &mut self,
        old: Option<&Oid>,
        new: Option<&Oid>,
        skip_gitlinks: bool,
    ) -> Result<Vec<Change>> {
        let mut out: Vec<Change> = Vec::new();
        // One budget per side.
        let mut budget = Budget {
            entries: 0,
            path_bytes: 0,
            max_entries: self.limits.max_tree_entries.saturating_mul(2),
            max_path_bytes: self.limits.max_tree_path_bytes.saturating_mul(2),
        };
        let mut stack: Vec<(Option<Oid>, Option<Oid>, Vec<u8>, usize)> =
            vec![(old.copied(), new.copied(), Vec::new(), 0)];
        while let Some((old, new, prefix, depth)) = stack.pop() {
            if old == new {
                continue;
            }
            let a = match old {
                Some(id) => by_name(self.tree(&id)?, skip_gitlinks),
                None => Vec::new(),
            };
            let b = match new {
                Some(id) => by_name(self.tree(&id)?, skip_gitlinks),
                None => Vec::new(),
            };
            let mut bytes: u64 = 0;
            for e in a.iter().chain(b.iter()) {
                bytes = bytes.saturating_add((prefix.len() + e.name.len()) as u64);
            }
            budget.spend((a.len() + b.len()) as u64, bytes)?;
            let (mut i, mut j) = (0usize, 0usize);
            while i < a.len() || j < b.len() {
                let order = match (a.get(i), b.get(j)) {
                    (Some(x), Some(y)) => x.name.cmp(&y.name),
                    (Some(_), None) => Ordering::Less,
                    _ => Ordering::Greater,
                };
                let o = if order != Ordering::Greater {
                    a.get(i)
                } else {
                    None
                };
                let n = if order != Ordering::Less {
                    b.get(j)
                } else {
                    None
                };
                if o.is_some() {
                    i += 1;
                }
                if n.is_some() {
                    j += 1;
                }
                let name = match (o, n) {
                    (Some(e), _) => &e.name,
                    (None, Some(e)) => &e.name,
                    (None, None) => break,
                };
                let path = join_path(&prefix, name);
                let old_tree = o.filter(|e| e.is_tree()).map(|e| e.oid);
                let new_tree = n.filter(|e| e.is_tree()).map(|e| e.oid);
                if old_tree != new_tree {
                    if depth >= self.limits.max_tree_depth {
                        return Err(Error::Limit(format!(
                            "directories nest deeper than {}",
                            self.limits.max_tree_depth
                        )));
                    }
                    let mut dir = path.clone();
                    dir.push(b'/');
                    stack.push((old_tree, new_tree, dir, depth + 1));
                }
                let old_file = o.filter(|e| !e.is_tree());
                let new_file = n.filter(|e| !e.is_tree());
                if let Some(change) = file_change(&path, old_file, new_file) {
                    out.push(change);
                }
            }
        }
        out.sort();
        Ok(out)
    }

    /// What changed between the trees of two commits; `old == None` compares with the
    /// empty tree.
    pub fn diff_commits(
        &mut self,
        old: Option<&Oid>,
        new: &Oid,
        skip_gitlinks: bool,
    ) -> Result<Vec<Change>> {
        let old_tree = match old {
            Some(id) => Some(self.commit(id)?.tree),
            None => None,
        };
        let new_tree = self.commit(new)?.tree;
        self.diff_trees(old_tree.as_ref(), Some(&new_tree), skip_gitlinks)
    }

    /// What `commit` changed against its first parent; a root commit is compared with
    /// the empty tree.
    pub fn changes(&mut self, commit: &Oid, skip_gitlinks: bool) -> Result<Vec<Change>> {
        let c = self.commit(commit)?;
        let old_tree = match c.parents.first() {
            Some(parent) => Some(self.commit(parent)?.tree),
            None => None,
        };
        self.diff_trees(old_tree.as_ref(), Some(&c.tree), skip_gitlinks)
    }

    /// The first-parent history of `head`, head first, back to the root commit, to
    /// `stop` when it lies on the chain (`stop` itself is left out), or until `limit`
    /// commits are listed.
    pub fn first_parent_chain(
        &mut self,
        head: &Oid,
        stop: Option<&Oid>,
        limit: usize,
    ) -> Result<FirstParentChain> {
        let mut chain = FirstParentChain {
            commits: Vec::new(),
            reached_stop: false,
            truncated: false,
        };
        let mut next = Some(*head);
        while let Some(id) = next {
            if stop == Some(&id) {
                chain.reached_stop = true;
                break;
            }
            if chain.commits.len() >= limit {
                chain.truncated = true;
                break;
            }
            let commit = self.commit(&id)?;
            chain.commits.push(id);
            next = commit.parents.first().copied();
        }
        Ok(chain)
    }

    /// Gives `id` the flag `flag` in a walk, and queues it when that leaves work to
    /// do. A hidden commit that is not in the repository is marked and not queued.
    fn walk_mark(&mut self, id: &Oid, flag: u8, walk: &mut WalkState) -> Result<()> {
        let mut state = walk.flags.get(id).copied().unwrap_or(0);
        if state & flag != 0 {
            return Ok(());
        }
        let counted = state & QUEUED != 0 && state & WANTED != 0 && state & HIDDEN == 0;
        state |= flag;
        if flag == HIDDEN && counted {
            walk.live = walk.live.saturating_sub(1);
        }
        // A hidden commit is queued (again, if need be) to pass the flag on to its
        // parents. A wanted one is queued unless it is already known to be hidden.
        if state & QUEUED == 0 && (flag == HIDDEN || state & HIDDEN == 0) {
            let commit = match self.commit(id) {
                Ok(c) => c,
                Err(Error::NotFound(m)) => {
                    if flag == HIDDEN {
                        walk.flags.insert(*id, state);
                        return Ok(());
                    }
                    return Err(Error::NotFound(m));
                }
                Err(e) => return Err(e),
            };
            walk.queue.push(Queued {
                time: commit.time(),
                id: *id,
            });
            walk.parents.insert(*id, commit.parents);
            state |= QUEUED;
            if state & WANTED != 0 && state & HIDDEN == 0 {
                walk.live = walk.live.saturating_add(1);
            }
        }
        walk.flags.insert(*id, state);
        Ok(())
    }

    /// Every commit reachable from `tips` and not from `hidden`, newest committer time
    /// first, reading at most `limit` commits.
    ///
    /// Commits leave a queue ordered by time, and the walk ends a few hidden commits
    /// after nothing wanted is left in it. Like `git rev-list`, this trusts that a
    /// commit is not much older than its parents: with clocks that ran backwards, a
    /// commit can be listed although a hidden one reaches it through commits the walk
    /// never came to. Hidden ids that are not commits here are ignored; a tip that is
    /// not one is `NotFound`.
    pub fn ancestry(&mut self, tips: &[Oid], hidden: &[Oid], limit: usize) -> Result<CommitWalk> {
        let mut walk = WalkState {
            flags: HashMap::new(),
            parents: HashMap::new(),
            queue: BinaryHeap::new(),
            live: 0,
        };
        for h in hidden {
            if self.has_commit(h) {
                self.walk_mark(h, HIDDEN, &mut walk)?;
            }
        }
        for t in tips {
            self.walk_mark(t, WANTED, &mut walk)?;
        }
        let mut found: Vec<Oid> = Vec::new();
        let mut truncated = false;
        let mut read = 0usize;
        let mut slop = HIDDEN_SLOP;
        loop {
            if walk.live == 0 {
                // Only hidden commits are queued now.
                if slop == 0 {
                    break;
                }
                slop -= 1;
            } else {
                slop = HIDDEN_SLOP;
            }
            let Some(Queued { id, .. }) = walk.queue.pop() else {
                break;
            };
            if read >= limit {
                truncated = walk.live > 0;
                break;
            }
            read += 1;
            let state = walk.flags.get(&id).copied().unwrap_or(0) & !QUEUED;
            walk.flags.insert(id, state);
            let parents = match walk.parents.remove(&id) {
                Some(p) => p,
                None => Vec::new(),
            };
            let flag = if state & HIDDEN != 0 {
                HIDDEN
            } else {
                walk.live = walk.live.saturating_sub(1);
                found.push(id);
                WANTED
            };
            for p in &parents {
                self.walk_mark(p, flag, &mut walk)?;
            }
        }
        // Drop what turned out to be hidden after it was listed.
        let mut commits: Vec<Oid> = Vec::new();
        for id in found {
            if walk.flags.get(&id).copied().unwrap_or(0) & HIDDEN == 0 {
                commits.push(id);
            }
        }
        Ok(CommitWalk { commits, truncated })
    }

    /// True when `tip` reaches `ancestor`, or is it: `git merge-base --is-ancestor`.
    /// Reads at most `limit` commits; `Limit` when that is not enough to know.
    pub fn is_ancestor(&mut self, ancestor: &Oid, tip: &Oid, limit: usize) -> Result<bool> {
        if ancestor == tip {
            return Ok(true);
        }
        let mut seen: HashSet<Oid> = HashSet::new();
        let mut stack: Vec<Oid> = vec![*tip];
        seen.insert(*tip);
        let mut read = 0usize;
        while let Some(id) = stack.pop() {
            if read >= limit {
                return Err(Error::Limit(format!(
                    "whether {ancestor} is an ancestor of {tip} is not known after {limit} commits"
                )));
            }
            read += 1;
            for p in self.commit(&id)?.parents {
                if p == *ancestor {
                    return Ok(true);
                }
                if seen.insert(p) {
                    stack.push(p);
                }
            }
        }
        Ok(false)
    }
}
