//! The history index of one tracked ref, as flat arrays: what the reference keeps in
//! the shard tables `commits`, `chain`, `change`, `symkey`, `sym_touch`, `contrib` and
//! `attr`.
//!
//! Every array has one order, stated on its field, and rows refer to one another by
//! position. Text is stored once in a pool and named by its position there. Nothing in
//! here depends on the sequence of pushes that built the index: see `ingest.rs`.

use core::cmp::Ordering;

use exo_git::{ChangeStatus, Oid};

use crate::contrib::AuthorKind;

/// The rules this crate applies when it reads commits (trailers, notes, symbol
/// touches). An encoded index whose number differs is rebuilt, not read.
pub const PARSER_SET: u32 = 1;

/// The notes ref that line-level AI attribution is read from.
pub const AI_NOTES_REF: &str = "refs/notes/ai";

/// `[index] max_text_bytes` of the reference: larger contents have no line counts.
pub const DEFAULT_MAX_TEXT_BYTES: u64 = 2 * 1024 * 1024;

/// Distinct strings, in the order they were first stored. A string's id is its position.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Strings {
    pub(crate) bytes: Vec<u8>,
    /// Where each string ends in `bytes`; it starts where the one before ends.
    pub(crate) ends: Vec<u32>,
}

impl Strings {
    pub fn len(&self) -> usize {
        self.ends.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ends.is_empty()
    }

    /// The string with this id; empty for an id out of range.
    pub fn get(&self, id: u32) -> &str {
        let i = id as usize;
        let end = match self.ends.get(i) {
            Some(end) => *end as usize,
            None => return "",
        };
        let start = if i == 0 { 0 } else { self.ends[i - 1] as usize };
        match self.bytes.get(start..end) {
            Some(slice) => core::str::from_utf8(slice).unwrap_or(""),
            None => "",
        }
    }

    /// Appends a string and returns its id. The caller keeps strings distinct.
    /// `None` when the pool would pass 4 GiB or 2^32 strings.
    pub(crate) fn push(&mut self, text: &str) -> Option<u32> {
        let id = u32::try_from(self.ends.len()).ok()?;
        let end = self.bytes.len().checked_add(text.len())?;
        let end = u32::try_from(end).ok()?;
        self.bytes.extend_from_slice(text.as_bytes());
        self.ends.push(end);
        Some(id)
    }
}

/// One `commits` row. Its position in [`Index::commits`] is the commit's number.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CommitRow {
    pub oid: Oid,
    /// Where this commit's parents end in [`Index::parents`].
    pub parents_end: u32,
    pub author_name: u32,
    pub author_email: u32,
    pub author_time: i64,
    pub committer_name: u32,
    pub committer_email: u32,
    pub commit_time: i64,
    /// First line of the message; the body stays in git.
    pub subject: u32,
}

/// One `change` row: a path a commit changed against its first parent.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ChangeRow {
    pub commit: u32,
    pub path: u32,
    pub status: ChangeStatus,
    /// `None` when added.
    pub old: Option<Oid>,
    /// `None` when deleted.
    pub new: Option<Oid>,
    /// `(added, deleted)` lines; `None` for content that is binary, larger than
    /// `max_text_bytes` or missing.
    pub lines: Option<(u64, u64)>,
}

/// One `symkey` row: the identity of a symbol across commits.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct SymKey {
    pub path: u32,
    pub qname: u32,
    pub kind: u32,
}

/// What a commit did to a symbol.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Touch {
    Added,
    Modified,
    Deleted,
}

impl Touch {
    /// `A`, `M` or `D`.
    pub fn letter(self) -> &'static str {
        match self {
            Touch::Added => "A",
            Touch::Modified => "M",
            Touch::Deleted => "D",
        }
    }

    pub(crate) fn code(self) -> u8 {
        match self {
            Touch::Added => 0,
            Touch::Modified => 1,
            Touch::Deleted => 2,
        }
    }

    pub(crate) fn from_code(code: u8) -> Option<Touch> {
        match code {
            0 => Some(Touch::Added),
            1 => Some(Touch::Modified),
            2 => Some(Touch::Deleted),
            _ => None,
        }
    }
}

/// One `sym_touch` row.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TouchRow {
    pub commit: u32,
    /// Position in [`Index::symkeys`].
    pub key: u32,
    pub touch: Touch,
}

/// One `contrib` row: an attribution signal found on a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ContribRow {
    pub commit: u32,
    pub ord: u32,
    pub kind: AuthorKind,
    pub name: Option<u32>,
    pub email: Option<u32>,
    pub tool: Option<u32>,
    pub model: Option<u32>,
    /// Position in [`crate::contrib::SIGNALS`].
    pub signal: u8,
    pub tier: u8,
}

/// One `attr` row: a line range of a file, as of the commit, attributed to one
/// contributor.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AttrRow {
    pub commit: u32,
    pub path: u32,
    pub start_line: u32,
    pub end_line: u32,
    /// `ord` of a row of [`NoteRows::contribs`] with the same commit.
    pub contrib_ord: u32,
}

/// The rows read from `refs/notes/ai`. They are a function of the notes commit and the
/// commits of the index, and are written again whenever the notes ref moves, so they
/// have their own string pool.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct NoteRows {
    /// The commit of the notes ref these rows describe (`history_notes_head`).
    pub head: Option<Oid>,
    /// The commit of the notes ref when its tree is past the tree budget and no note
    /// was read (`history_notes_skipped`).
    pub skipped: Option<Oid>,
    pub strings: Strings,
    /// `contrib` rows with signal `git-ai-note`, by (commit, ord). Their `ord` goes on
    /// from the commit's trailer rows.
    pub contribs: Vec<ContribRow>,
    /// By (commit, path, start line).
    pub attrs: Vec<AttrRow>,
}

/// The history rows of one tracked ref.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Index {
    /// Contents larger than this have no line counts and no symbols.
    pub max_text_bytes: u64,
    /// [`crate::ingest::Extractor::tag`] of the extractor the index was built with.
    pub extractor: u32,
    pub strings: Strings,
    /// Every commit the head reaches, in the order `ingest.rs` defines: oldest first
    /// along the first-parent chain, the commits a merge brings in just before it by
    /// committer time and then id.
    pub commits: Vec<CommitRow>,
    /// The parents of every commit, first parent first, in commit order.
    pub parents: Vec<Oid>,
    /// Commit numbers ordered by object id: the `oid` index.
    pub by_oid: Vec<u32>,
    /// `chain`: commit numbers along the first-parent history, `ord` 0 at the oldest.
    pub chain: Vec<u32>,
    /// By (commit, path).
    pub changes: Vec<ChangeRow>,
    /// In the order the keys were first touched.
    pub symkeys: Vec<SymKey>,
    /// Key numbers ordered by (path, qname, kind): the unique index of `symkey`.
    pub symkeys_sorted: Vec<u32>,
    /// By (commit, key).
    pub touches: Vec<TouchRow>,
    /// Trailer rows, by (commit, ord).
    pub contribs: Vec<ContribRow>,
    /// Commits indexed without their change because it is past the tree budget
    /// (`history_skipped_commits`), ascending.
    pub skipped: Vec<u32>,
    pub notes: NoteRows,
}

impl Index {
    /// An index of no commits.
    pub fn new(max_text_bytes: u64, extractor: u32) -> Index {
        Index {
            max_text_bytes,
            extractor,
            strings: Strings::default(),
            commits: Vec::new(),
            parents: Vec::new(),
            by_oid: Vec::new(),
            chain: Vec::new(),
            changes: Vec::new(),
            symkeys: Vec::new(),
            symkeys_sorted: Vec::new(),
            touches: Vec::new(),
            contribs: Vec::new(),
            skipped: Vec::new(),
            notes: NoteRows::default(),
        }
    }

    /// The indexed head: the newest commit of the chain.
    pub fn head(&self) -> Option<Oid> {
        let seq = *self.chain.last()?;
        Some(self.commits.get(seq as usize)?.oid)
    }

    /// The number of the commit with this id.
    pub fn commit_seq(&self, oid: &Oid) -> Option<u32> {
        let mut lo = 0;
        let mut hi = self.by_oid.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            let seq = self.by_oid[mid];
            let row = self.commits.get(seq as usize)?;
            match row.oid.cmp(oid) {
                Ordering::Less => lo = mid + 1,
                Ordering::Greater => hi = mid,
                Ordering::Equal => return Some(seq),
            }
        }
        None
    }

    /// The parents of a commit, first parent first.
    pub fn parents_of(&self, seq: u32) -> &[Oid] {
        let i = seq as usize;
        let end = match self.commits.get(i) {
            Some(row) => row.parents_end as usize,
            None => return &[],
        };
        let start = if i == 0 {
            0
        } else {
            self.commits[i - 1].parents_end as usize
        };
        self.parents.get(start..end).unwrap_or(&[])
    }

    /// The `change` rows of a commit, in path order.
    pub fn changes_of(&self, seq: u32) -> &[ChangeRow] {
        let (start, end) = commit_range(&self.changes, seq, change_commit);
        &self.changes[start..end]
    }

    /// The `change` row of a commit for exactly this path.
    pub fn change_at(&self, seq: u32, path: &str) -> Option<&ChangeRow> {
        let rows = self.changes_of(seq);
        let mut lo = 0;
        let mut hi = rows.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            match self.strings.get(rows[mid].path).cmp(path) {
                Ordering::Less => lo = mid + 1,
                Ordering::Greater => hi = mid,
                Ordering::Equal => return Some(&rows[mid]),
            }
        }
        None
    }

    /// The `sym_touch` rows of a commit, in key order.
    pub fn touches_of(&self, seq: u32) -> &[TouchRow] {
        let (start, end) = commit_range(&self.touches, seq, touch_commit);
        &self.touches[start..end]
    }

    /// The trailer rows of a commit, in `ord` order.
    pub fn trailers_of(&self, seq: u32) -> &[ContribRow] {
        let (start, end) = commit_range(&self.contribs, seq, contrib_commit);
        &self.contribs[start..end]
    }

    /// The note rows of a commit, in `ord` order.
    pub fn note_contribs_of(&self, seq: u32) -> &[ContribRow] {
        let (start, end) = commit_range(&self.notes.contribs, seq, contrib_commit);
        &self.notes.contribs[start..end]
    }

    /// The `attr` rows of a commit, by path and first line.
    pub fn attrs_of(&self, seq: u32) -> &[AttrRow] {
        let (start, end) = commit_range(&self.notes.attrs, seq, attr_commit);
        &self.notes.attrs[start..end]
    }

    /// The key number of a symbol identity.
    pub fn symkey(&self, path: &str, qname: &str, kind: &str) -> Option<u32> {
        let mut lo = 0;
        let mut hi = self.symkeys_sorted.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            let id = self.symkeys_sorted[mid];
            let key = self.symkeys.get(id as usize)?;
            let order = self
                .strings
                .get(key.path)
                .cmp(path)
                .then(self.strings.get(key.qname).cmp(qname))
                .then(self.strings.get(key.kind).cmp(kind));
            match order {
                Ordering::Less => lo = mid + 1,
                Ordering::Greater => hi = mid,
                Ordering::Equal => return Some(id),
            }
        }
        None
    }

    /// How the keys `a` and `b` order in the unique index of `symkey`.
    pub(crate) fn cmp_symkeys(&self, a: &SymKey, b: &SymKey) -> Ordering {
        self.strings
            .get(a.path)
            .cmp(self.strings.get(b.path))
            .then(self.strings.get(a.qname).cmp(self.strings.get(b.qname)))
            .then(self.strings.get(a.kind).cmp(self.strings.get(b.kind)))
    }
}

fn change_commit(row: &ChangeRow) -> u32 {
    row.commit
}

fn touch_commit(row: &TouchRow) -> u32 {
    row.commit
}

fn contrib_commit(row: &ContribRow) -> u32 {
    row.commit
}

fn attr_commit(row: &AttrRow) -> u32 {
    row.commit
}

/// The first position in `rows` (ordered by commit) whose commit is at least `seq`.
fn lower_bound<T>(rows: &[T], seq: u32, commit_of: fn(&T) -> u32) -> usize {
    let mut lo = 0;
    let mut hi = rows.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if commit_of(&rows[mid]) < seq {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

/// The stretch of `rows` (ordered by commit) that belongs to commit `seq`.
pub(crate) fn commit_range<T>(rows: &[T], seq: u32, commit_of: fn(&T) -> u32) -> (usize, usize) {
    let start = lower_bound(rows, seq, commit_of);
    let end = match seq.checked_add(1) {
        Some(next) => lower_bound(rows, next, commit_of),
        None => rows.len(),
    };
    (start, end)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strings_are_named_by_position() {
        let mut pool = Strings::default();
        assert_eq!(pool.push("src/a.rs"), Some(0));
        assert_eq!(pool.push(""), Some(1));
        assert_eq!(pool.push("\u{e9}"), Some(2));
        assert_eq!(
            (pool.get(0), pool.get(1), pool.get(2)),
            ("src/a.rs", "", "\u{e9}")
        );
        assert_eq!(pool.get(3), "");
        assert_eq!(pool.len(), 3);
        // A pool whose offsets lie gives empty strings, never a panic.
        let broken = Strings {
            bytes: vec![0xff, b'a'],
            ends: vec![9, 1, 2],
        };
        assert_eq!((broken.get(0), broken.get(1), broken.get(2)), ("", "", "a"));
    }

    #[test]
    fn an_empty_index_answers_nothing() {
        let index = Index::new(DEFAULT_MAX_TEXT_BYTES, 0);
        assert_eq!(index.head(), None);
        assert!(index.changes_of(0).is_empty());
        assert!(index.touches_of(u32::MAX).is_empty());
        assert!(index.parents_of(3).is_empty());
        assert_eq!(index.symkey("a", "b", "c"), None);
    }
}
