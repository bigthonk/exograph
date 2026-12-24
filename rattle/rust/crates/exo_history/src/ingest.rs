//! The writing side: builds the index of a tracked ref from a [`Source`], and extends
//! it when the ref moves.
//!
//! Ported from the reference's `src/history/index.rs`, for one ref. Two rules make an
//! index that followed many pushes equal, byte for byte, to one built from nothing:
//!
//! - every row of a commit is a function of that commit and the repository alone,
//!   never of the push that brought it in;
//! - commits are numbered in an order that only the head decides: oldest first along
//!   the first-parent chain, and the commits a chain commit reaches that no earlier
//!   chain commit reaches go in just before it, by committer time and then object id.
//!   Strings and symbol keys are numbered by first use in that order.
//!
//! So a push appends: new commits get the next numbers, their rows go at the end of
//! each array, and nothing of the old rows is read again. Only the two sorted lookups
//! (`by_oid`, `symkeys_sorted`) are merged. When the old head is not on the new
//! first-parent chain (a forced push, or a branch merged the other way round) the
//! numbering of the old commits no longer holds and the index is built again.

use std::collections::{HashMap, HashSet};

use exo_git::Oid;

use crate::contrib::{Signal, signal_code};
use crate::delta::{Contents, Extractor};
use crate::model::{
    AI_NOTES_REF, AttrRow, ChangeRow, CommitRow, ContribRow, Index, NoteRows, Strings, SymKey,
    TouchRow,
};
use crate::notes::{NOTE_MAX_BYTES, ParsedNote, annotated_commit, parse_note, unread_note};
use crate::source::{CommitInfo, Error, Result, Source, changes_of_commit, first_parent_chain};
use crate::trailers::parse_trailers;

/// What one run of [`build`] or [`extend`] did.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct RefStats {
    /// Commits added.
    pub commits: u64,
    /// True when the ref's previous head was not on the first-parent chain of the new
    /// one, and the index was built again from nothing.
    pub rewritten: bool,
    /// Commits added without their change, because their tree or change expands past
    /// the tree budget (a "git bomb").
    pub skipped: u64,
}

fn too_many(what: &str) -> Error {
    Error::Internal(format!(
        "the history index cannot number more than 2^32 {what}"
    ))
}

/// A string pool being added to.
struct Pool {
    ids: HashMap<String, u32>,
}

impl Pool {
    fn of(strings: &Strings) -> Pool {
        let mut ids = HashMap::with_capacity(strings.len());
        for id in 0..strings.len() {
            ids.insert(String::from(strings.get(id as u32)), id as u32);
        }
        Pool { ids }
    }

    fn intern(&mut self, strings: &mut Strings, text: &str) -> Result<u32> {
        if let Some(id) = self.ids.get(text) {
            return Ok(*id);
        }
        let id = match strings.push(text) {
            Some(id) => id,
            None => return Err(too_many("strings")),
        };
        self.ids.insert(String::from(text), id);
        Ok(id)
    }

    fn intern_opt(&mut self, strings: &mut Strings, text: &Option<String>) -> Result<Option<u32>> {
        match text {
            Some(text) => Ok(Some(self.intern(strings, text)?)),
            None => Ok(None),
        }
    }
}

fn contrib_row(
    pool: &mut Pool,
    strings: &mut Strings,
    commit: u32,
    ord: u32,
    signal: &Signal,
) -> Result<ContribRow> {
    Ok(ContribRow {
        commit,
        ord,
        kind: signal.kind,
        name: pool.intern_opt(strings, &signal.name)?,
        email: pool.intern_opt(strings, &signal.email)?,
        tool: pool.intern_opt(strings, &signal.tool)?,
        model: pool.intern_opt(strings, &signal.model)?,
        signal: signal_code(signal.signal).unwrap_or(0),
        tier: signal.tier,
    })
}

/// Adds commits, each with everything that hangs off it.
struct Ingest<'a, S: Source, E: Extractor> {
    index: Index,
    source: &'a mut S,
    extract: &'a mut E,
    contents: Contents,
    /// Every commit of the index, by id.
    known: HashMap<Oid, u32>,
    pool: Pool,
    symkeys: HashMap<SymKey, u32>,
    skipped: u64,
}

impl<'a, S: Source, E: Extractor> Ingest<'a, S, E> {
    fn new(index: Index, source: &'a mut S, extract: &'a mut E) -> Ingest<'a, S, E> {
        let mut known = HashMap::with_capacity(index.commits.len());
        for seq in 0..index.commits.len() {
            known.insert(index.commits[seq].oid, seq as u32);
        }
        let mut symkeys = HashMap::with_capacity(index.symkeys.len());
        for id in 0..index.symkeys.len() {
            symkeys.insert(index.symkeys[id], id as u32);
        }
        let pool = Pool::of(&index.strings);
        let contents = Contents::new(index.max_text_bytes);
        Ingest {
            index,
            source,
            extract,
            contents,
            known,
            pool,
            symkeys,
            skipped: 0,
        }
    }

    /// Makes sure `oid` and all its ancestors have rows, and returns its number.
    ///
    /// The index is closed under ancestry, so the walk stops at the first commit it
    /// finds there. What is missing is added by committer time, then object id, and
    /// `oid` itself last.
    fn ensure(&mut self, oid: &Oid) -> Result<u32> {
        if let Some(seq) = self.known.get(oid) {
            return Ok(*seq);
        }
        let info = self.source.commit(oid)?;
        let mut missing: Vec<(i64, Oid)> = Vec::new();
        let mut seen: HashSet<Oid> = HashSet::new();
        seen.insert(*oid);
        let mut stack: Vec<Oid> = info.parents.clone();
        while let Some(parent) = stack.pop() {
            if !seen.insert(parent) || self.known.contains_key(&parent) {
                continue;
            }
            match self.source.commit(&parent) {
                Ok(parent_info) => {
                    for grandparent in &parent_info.parents {
                        stack.push(*grandparent);
                    }
                    missing.push((parent_info.committer.time, parent));
                }
                // A parent the repository does not hold (a shallow or damaged clone)
                // is where this history starts.
                Err(Error::NotFound(_)) => {}
                Err(e) => return Err(e),
            }
        }
        missing.sort_unstable();
        for (_, ancestor) in missing {
            let ancestor_info = self.source.commit(&ancestor)?;
            self.insert_commit(&ancestor_info)?;
        }
        self.insert_commit(&info)
    }

    fn intern(&mut self, text: &str) -> Result<u32> {
        self.pool.intern(&mut self.index.strings, text)
    }

    fn symkey(&mut self, key: SymKey) -> Result<u32> {
        if let Some(id) = self.symkeys.get(&key) {
            return Ok(*id);
        }
        let id = match u32::try_from(self.index.symkeys.len()) {
            Ok(id) => id,
            Err(_) => return Err(too_many("symbols")),
        };
        self.index.symkeys.push(key);
        self.symkeys.insert(key, id);
        Ok(id)
    }

    fn insert_commit(&mut self, info: &CommitInfo) -> Result<u32> {
        let seq = match u32::try_from(self.index.commits.len()) {
            Ok(seq) => seq,
            Err(_) => return Err(too_many("commits")),
        };
        let author_name = self.intern(&info.author.name)?;
        let author_email = self.intern(&info.author.email)?;
        let committer_name = self.intern(&info.committer.name)?;
        let committer_email = self.intern(&info.committer.email)?;
        let subject = self.intern(info.subject())?;
        for parent in &info.parents {
            self.index.parents.push(*parent);
        }
        let parents_end = match u32::try_from(self.index.parents.len()) {
            Ok(end) => end,
            Err(_) => return Err(too_many("parents")),
        };
        self.index.commits.push(CommitRow {
            oid: info.oid,
            parents_end,
            author_name,
            author_email,
            author_time: info.author.time,
            committer_name,
            committer_email,
            commit_time: info.committer.time,
            subject,
        });

        let mut changes = match changes_of_commit(self.source, info) {
            Ok(changes) => changes,
            // The first parent, or a tree, is not in the repository: nothing to
            // compare with.
            Err(Error::NotFound(_)) => Vec::new(),
            // A tree, or the change, past the tree budget: the commit is kept without
            // its change, and counted, so the rest of the history is indexed. Whether a
            // commit is over the budget depends on it and the repository only, so a
            // rebuild skips the same commits.
            Err(Error::NotIndexed(_)) => {
                self.index.skipped.push(seq);
                self.skipped += 1;
                Vec::new()
            }
            Err(e) => return Err(e),
        };
        changes.sort_by(|a, b| a.path.cmp(&b.path));
        let mut touched: Vec<TouchRow> = Vec::new();
        let mut last_path: Option<u32> = None;
        for change in &changes {
            let path = self.intern(&change.path)?;
            // A path is one row (`change` is keyed by commit and path).
            if let Some(last) = last_path {
                if self.index.strings.get(last) == change.path {
                    continue;
                }
            }
            last_path = Some(path);
            let delta = self
                .contents
                .delta(self.source, change, Some(&mut *self.extract))?;
            self.index.changes.push(ChangeRow {
                commit: seq,
                path,
                status: change.status,
                old: change.old,
                new: change.new,
                lines: delta.lines,
            });
            for (qname, kind, touch) in &delta.touches {
                let qname = self.intern(qname)?;
                let kind = self.intern(kind)?;
                let key = self.symkey(SymKey { path, qname, kind })?;
                touched.push(TouchRow {
                    commit: seq,
                    key,
                    touch: *touch,
                });
            }
        }
        touched.sort_by(|a, b| a.key.cmp(&b.key));
        for row in touched {
            self.index.touches.push(row);
        }
        let signals = parse_trailers(&info.message);
        for ord in 0..signals.len() {
            let row = contrib_row(
                &mut self.pool,
                &mut self.index.strings,
                seq,
                ord as u32,
                &signals[ord],
            )?;
            self.index.contribs.push(row);
        }
        self.known.insert(info.oid, seq);
        Ok(seq)
    }
}

/// Merges `fresh` into `sorted`; both are ascending by `cmp`.
fn merge_sorted<F: Fn(u32, u32) -> core::cmp::Ordering>(
    sorted: &[u32],
    fresh: &[u32],
    cmp: F,
) -> Vec<u32> {
    let mut out = Vec::with_capacity(sorted.len() + fresh.len());
    let mut i = 0;
    let mut j = 0;
    while i < sorted.len() && j < fresh.len() {
        if cmp(fresh[j], sorted[i]) == core::cmp::Ordering::Less {
            out.push(fresh[j]);
            j += 1;
        } else {
            out.push(sorted[i]);
            i += 1;
        }
    }
    out.extend_from_slice(&sorted[i..]);
    out.extend_from_slice(&fresh[j..]);
    out
}

/// Brings `by_oid` and `symkeys_sorted` in line with rows added since they covered
/// `commits_before` commits and `keys_before` keys.
fn merge_lookups(index: &mut Index, commits_before: usize, keys_before: usize) {
    let mut fresh: Vec<u32> = Vec::new();
    for seq in commits_before..index.commits.len() {
        fresh.push(seq as u32);
    }
    {
        let commits = &index.commits;
        fresh.sort_by(|a, b| commits[*a as usize].oid.cmp(&commits[*b as usize].oid));
        index.by_oid = merge_sorted(&index.by_oid, &fresh, |a, b| {
            commits[a as usize].oid.cmp(&commits[b as usize].oid)
        });
    }
    let mut fresh: Vec<u32> = Vec::new();
    for id in keys_before..index.symkeys.len() {
        fresh.push(id as u32);
    }
    let merged = {
        let view: &Index = index;
        fresh.sort_by(|a, b| {
            view.cmp_symkeys(&view.symkeys[*a as usize], &view.symkeys[*b as usize])
        });
        merge_sorted(&view.symkeys_sorted, &fresh, |a, b| {
            view.cmp_symkeys(&view.symkeys[a as usize], &view.symkeys[b as usize])
        })
    };
    index.symkeys_sorted = merged;
}

/// Builds the index of the ref whose head is `head`.
pub fn build<S: Source, E: Extractor>(
    source: &mut S,
    extract: &mut E,
    head: &Oid,
    max_text_bytes: u64,
) -> Result<(Index, RefStats)> {
    extend(
        Index::new(max_text_bytes, extract.tag()),
        source,
        extract,
        head,
    )
}

/// Brings an index up to `new_head`: the commits the new head reaches and the index
/// lacks are added, and the chain is extended. The result is the index [`build`] gives
/// for `new_head`, byte for byte once encoded.
///
/// The note rows are brought in line with `refs/notes/ai` as well. `Invalid` when the
/// extractor is not the one the index was built with.
pub fn extend<S: Source, E: Extractor>(
    index: Index,
    source: &mut S,
    extract: &mut E,
    new_head: &Oid,
) -> Result<(Index, RefStats)> {
    if index.extractor != extract.tag() {
        return Err(Error::invalid(
            "extractor",
            format!(
                "the index was built with extractor {}, not {}",
                index.extractor,
                extract.tag()
            ),
        ));
    }
    let tip = index.head();
    let mut rewritten = false;
    let (new_chain, index) = match tip {
        None => {
            let (walk, _) = first_parent_chain(source, new_head, None)?;
            (walk, Index::new(index.max_text_bytes, index.extractor))
        }
        Some(tip) => {
            let (walk, reached) = first_parent_chain(source, new_head, Some(&tip))?;
            if reached {
                (walk, index)
            } else {
                // The old tip is not on the new chain: the commit numbers of the old
                // index are not the ones a build from nothing gives.
                rewritten = true;
                (walk, Index::new(index.max_text_bytes, index.extractor))
            }
        }
    };
    let commits_before = index.commits.len();
    let keys_before = index.symkeys.len();
    let mut ingest = Ingest::new(index, source, extract);
    // `new_chain` is head first; `ord` rises towards the head.
    let mut i = new_chain.len();
    while i > 0 {
        i -= 1;
        let seq = ingest.ensure(&new_chain[i])?;
        ingest.index.chain.push(seq);
    }
    let skipped = ingest.skipped;
    let mut index = ingest.index;
    merge_lookups(&mut index, commits_before, keys_before);
    sync_notes(&mut index, source, commits_before)?;
    let commits = (index.commits.len() - commits_before) as u64;
    Ok((
        index,
        RefStats {
            commits,
            rewritten,
            skipped,
        },
    ))
}

fn read_note<S: Source>(source: &mut S, blob: &Oid) -> Result<ParsedNote> {
    match source.blob_size(blob) {
        Ok(size) => {
            if size > NOTE_MAX_BYTES {
                return Ok(unread_note());
            }
            match source.blob(blob) {
                Ok(bytes) => Ok(parse_note(&bytes)),
                Err(Error::NotFound(_)) => Ok(unread_note()),
                Err(e) => Err(e),
            }
        }
        Err(Error::NotFound(_)) => Ok(unread_note()),
        Err(e) => Err(e),
    }
}

/// Brings the note rows in line with `refs/notes/ai` as the repository has it now.
/// Returns true when they changed. Cheap when the notes ref has not moved.
///
/// A note is not part of the commit it annotates: it can arrive, change or go away
/// after the commit was indexed.
pub fn refresh_notes<S: Source>(index: &mut Index, source: &mut S) -> Result<bool> {
    let before = index.notes.clone();
    sync_notes(index, source, index.commits.len())?;
    Ok(index.notes != before)
}

/// The note rows of the commits from `first_new` on are added; when the notes ref has
/// moved since the rows were written, all of them are written again.
fn sync_notes<S: Source>(index: &mut Index, source: &mut S, first_new: usize) -> Result<()> {
    let current = match source.resolve_ref(AI_NOTES_REF) {
        Some(current) => current,
        None => {
            index.notes = NoteRows::default();
            return Ok(());
        }
    };
    // The rows exist exactly when the repository has the ref and the index has commits.
    if index.commits.is_empty() {
        index.notes = NoteRows::default();
        return Ok(());
    }
    let unmoved = index.notes.head == Some(current);
    if unmoved && first_new >= index.commits.len() {
        return Ok(());
    }
    let listing = match source.list_files(&current) {
        Ok(listing) => listing,
        // The notes tree is past the tree budget: no note is read, as if the ref were
        // not there, and the notes commit is recorded as skipped.
        Err(Error::NotIndexed(_)) => {
            index.notes = NoteRows::default();
            index.notes.skipped = Some(current);
            return Ok(());
        }
        Err(e) => return Err(e),
    };
    // The listing is in path order; of two paths that name one commit the later wins.
    let mut notes: HashMap<Oid, Oid> = HashMap::new();
    for (path, blob) in &listing {
        if let Some(commit) = annotated_commit(path) {
            notes.insert(commit, *blob);
        }
    }
    let from = if unmoved {
        first_new
    } else {
        index.notes = NoteRows::default();
        0
    };
    let mut pool = Pool::of(&index.notes.strings);
    for seq in from..index.commits.len() {
        let blob = match notes.get(&index.commits[seq].oid) {
            Some(blob) => *blob,
            None => continue,
        };
        let note = read_note(source, &blob)?;
        let seq = seq as u32;
        // Note rows follow the commit's trailer rows.
        let base = index.trailers_of(seq).len() as u32;
        for offset in 0..note.contribs.len() {
            let ord = base.saturating_add(offset as u32);
            let row = contrib_row(
                &mut pool,
                &mut index.notes.strings,
                seq,
                ord,
                &note.contribs[offset],
            )?;
            index.notes.contribs.push(row);
        }
        for range in &note.ranges {
            let path = pool.intern(&mut index.notes.strings, note.path_of(range))?;
            index.notes.attrs.push(AttrRow {
                commit: seq,
                path,
                start_line: range.start_line,
                end_line: range.end_line,
                contrib_ord: base.saturating_add(range.contrib),
            });
        }
    }
    index.notes.head = Some(current);
    index.notes.skipped = None;
    Ok(())
}
