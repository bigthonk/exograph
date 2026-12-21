//! The pure core of blame: gix-blame 0.21.0 (`src/file/function.rs`, `src/file/mod.rs`,
//! `src/types.rs`) as the reference calls it from `Mirror::blame`, with the reference's
//! own limit on work (`Mirror::blame_since`). No git access: the caller answers four
//! questions about the history through [`History`].
//!
//! The walk goes through all parents, newest commit time first. A commit keeps the lines
//! that none of its parents has; a parent holding the same content takes everything.

use crate::budget::{Budget, Stop};
use crate::hunks::{Cut, MAX_DIFF_WORK, RawHunk, count_lines, is_binary, raw_diff};
use crate::lines::intern;
use crate::ordmap::OrdMap;

/// The most lines one blame may hand to its line diffs, both sides of each diff counted
/// (`BLAME_MAX_DIFF_LINES` in the reference).
pub const BLAME_MAX_DIFF_LINES: u64 = 1_000_000;
/// The most commits one blame may walk (`BLAME_MAX_COMMITS` in the reference).
pub const BLAME_MAX_COMMITS: u64 = 100_000;

/// What blame asks about the history of one path.
pub trait History {
    /// A commit id.
    type Commit: Copy + Ord;
    /// The id of a content. Equal ids must mean equal content.
    type Blob: Copy + Ord;
    type Error;
    /// The committer time of a commit, in seconds.
    fn commit_time(&mut self, commit: Self::Commit) -> Result<i64, Self::Error>;
    /// The parents of a commit, in order.
    fn parents(&mut self, commit: Self::Commit) -> Result<Vec<Self::Commit>, Self::Error>;
    /// The content id of the blamed path at a commit; `None` when it is not a file there.
    fn blob_at(&mut self, commit: Self::Commit) -> Result<Option<Self::Blob>, Self::Error>;
    /// The bytes of a content.
    fn content(&mut self, blob: Self::Blob) -> Result<Vec<u8>, Self::Error>;
}

/// A run of lines that one commit last changed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BlameHunk<C> {
    /// `[first, last]` in the blamed file, 1-based, inclusive.
    pub lines: [u32; 2],
    pub commit: C,
    /// First line of the same run in that commit's version of the file.
    pub source_first: u32,
    /// The blame stopped at a limit before it found where these lines came from: they
    /// are in `commit`'s version of the file, unchanged since, but may be older.
    pub cut: bool,
}

/// The limits of one blame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BlameLimits {
    /// Lines handed to line diffs, both sides counted, before the walk is cut.
    pub max_diff_lines: u64,
    /// Commits walked before the walk is cut.
    pub max_commits: u64,
    /// Steps for all the line diffs and the bookkeeping together. When they run out the
    /// walk ends, and every line not yet placed stays on the commit it had reached (the
    /// first, when several were still suspected), marked `cut`.
    pub max_work: u64,
}

impl BlameLimits {
    /// The reference's two limits and this crate's work limit.
    pub const DEFAULT: BlameLimits = BlameLimits {
        max_diff_lines: BLAME_MAX_DIFF_LINES,
        max_commits: BLAME_MAX_COMMITS,
        max_work: 2 * MAX_DIFF_WORK,
    };
}

/// Why a blame gave no answer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BlameError<E> {
    /// The path is not a file at the commit (the reference's `not_found`).
    NotFound,
    /// `lines` is not a span: it counts from 1 and `first` must not be after `last`
    /// (the reference's `invalid_argument` on `lines`).
    BadSpan,
    /// `lines` starts past the end of the file, which has `total` lines.
    PastEnd { total: u64 },
    /// A version of the file that had to be diffed is binary. gix refuses it too.
    Binary,
    /// A defect in this crate, reported instead of panicking.
    Internal,
    /// The caller's [`History`] failed.
    History(E),
}

/// A 0-based half-open range of lines.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Span {
    pub(crate) start: u32,
    pub(crate) end: u32,
}

impl Span {
    fn contains(&self, line: u32) -> bool {
        self.start <= line && line < self.end
    }
}

/// What a diff says about a stretch of the newer file, in order (gix-blame's `Change`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Change {
    /// These lines are the same in the parent.
    Unchanged(Span),
    /// These lines are new, replacing this many lines of the parent.
    AddedOrReplaced(Span, u32),
    /// Before this line, this many lines of the parent were deleted.
    Deleted(u32, u32),
}

/// Lines not yet placed: where they are in the blamed file, and where they are in each
/// commit still suspected of having written them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Unblamed<C> {
    pub(crate) blamed: Span,
    pub(crate) suspects: Vec<(C, Span)>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Entry<C> {
    start_in_blamed: u32,
    start_in_source: u32,
    len: u32,
    commit: C,
    cut: bool,
}

impl<C: Copy + Eq> Unblamed<C> {
    fn range(&self, suspect: C) -> Option<Span> {
        for entry in &self.suspects {
            if entry.0 == suspect {
                return Some(entry.1);
            }
        }
        None
    }

    fn has_suspect(&self, suspect: C) -> bool {
        self.range(suspect).is_some()
    }

    /// Renames the first suspect `from` to `to`.
    fn pass_blame(&mut self, from: C, to: C) {
        for entry in self.suspects.iter_mut() {
            if entry.0 == from {
                entry.0 = to;
                return;
            }
        }
    }

    /// Moves the range of `suspect` by the lines added (`offset > 0`) or deleted before
    /// it, from the newer file's numbering to the parent's.
    fn shift_by(&mut self, suspect: C, offset: i64) -> Result<(), Stop> {
        for entry in self.suspects.iter_mut() {
            if entry.0 == suspect {
                entry.1 = Span {
                    start: shift(entry.1.start, offset)?,
                    end: shift(entry.1.end, offset)?,
                };
                return Ok(());
            }
        }
        Ok(())
    }

    /// `self` passed from `suspect` to `parent` and shifted: lines the diff left alone.
    fn passed(mut self, suspect: C, parent: C, offset: i64) -> Result<Unblamed<C>, Stop> {
        self.pass_blame(suspect, parent);
        self.shift_by(parent, offset)?;
        Ok(self)
    }

    /// Splits at `line` of `suspect`'s numbering when it is strictly inside the range.
    fn split_at(self, suspect: C, line: u32) -> (Unblamed<C>, Option<Unblamed<C>>) {
        let range = match self.range(suspect) {
            Some(range) => range,
            None => return (self, None),
        };
        if !range.contains(line) || line == range.start {
            return (self, None);
        }
        let from_start = line - range.start;
        let mut before = Vec::with_capacity(self.suspects.len());
        let mut after = Vec::with_capacity(self.suspects.len());
        for entry in &self.suspects {
            let mid = entry.1.start.saturating_add(from_start);
            before.push((
                entry.0,
                Span {
                    start: entry.1.start,
                    end: mid,
                },
            ));
            after.push((
                entry.0,
                Span {
                    start: mid,
                    end: entry.1.end,
                },
            ));
        }
        let mid = self.blamed.start.saturating_add(from_start);
        (
            Unblamed {
                blamed: Span {
                    start: self.blamed.start,
                    end: mid,
                },
                suspects: before,
            },
            Some(Unblamed {
                blamed: Span {
                    start: mid,
                    end: self.blamed.end,
                },
                suspects: after,
            }),
        )
    }

    fn entry(&self, commit: C, cut: bool) -> Option<Entry<C>> {
        let range = self.range(commit)?;
        Some(Entry {
            start_in_blamed: self.blamed.start,
            start_in_source: range.start,
            len: range.end.saturating_sub(range.start),
            commit,
            cut,
        })
    }
}

fn shift(line: u32, offset: i64) -> Result<u32, Stop> {
    u32::try_from(i64::from(line) - offset).map_err(|_| Stop::Internal)
}

/// Whether the last line of `test` is inside `containing`.
fn end_in_range(test: Span, containing: Span) -> bool {
    test.end > containing.start && test.end <= containing.end
}

fn added_len(added: Span) -> i64 {
    i64::from(added.end) - i64::from(added.start)
}

/// One step of gix-blame's `process_change`: `hunk` (lines suspected on `suspect`)
/// against `change` (from the diff of `suspect` with `parent`). Lines a change adds stay
/// on `suspect`; lines it leaves alone pass to `parent`, renumbered by `offset`, the
/// lines added less the lines deleted so far. Returns what of each is still to process.
fn process_change<C: Copy + Eq>(
    out: &mut Vec<Unblamed<C>>,
    offset: &mut i64,
    suspect: C,
    parent: C,
    hunk: Option<Unblamed<C>>,
    change: Option<Change>,
) -> Result<(Option<Unblamed<C>>, Option<Change>), Stop> {
    let hunk = match hunk {
        Some(hunk) => hunk,
        None => {
            // No lines left: only the offset moves.
            match change {
                Some(Change::AddedOrReplaced(added, deleted)) => {
                    *offset += added_len(added) - i64::from(deleted);
                }
                Some(Change::Deleted(_, deleted)) => *offset -= i64::from(deleted),
                Some(Change::Unchanged(_)) | None => {}
            }
            return Ok((None, None));
        }
    };
    let change = match change {
        Some(change) => change,
        None => {
            // No changes left: the rest is the parent's.
            out.push(hunk.passed(suspect, parent, *offset)?);
            return Ok((None, None));
        }
    };
    let range = match hunk.range(suspect) {
        Some(range) => range,
        None => {
            // Not this suspect's lines.
            out.push(hunk);
            return Ok((None, Some(change)));
        }
    };
    match change {
        Change::Unchanged(unchanged) => {
            if end_in_range(unchanged, range) {
                // The unchanged stretch ends inside the hunk: a change follows.
                return Ok((Some(hunk), None));
            }
            if !range.contains(unchanged.start) && unchanged.end <= range.start {
                // Wholly before the hunk.
                return Ok((Some(hunk), None));
            }
            // Reaches past the end of the hunk: the hunk is the parent's.
            out.push(hunk.passed(suspect, parent, *offset)?);
            Ok((None, Some(change)))
        }
        Change::AddedOrReplaced(added, deleted) => {
            let grows = added_len(added) - i64::from(deleted);
            let starts_inside = range.contains(added.start);
            let ends_inside = end_in_range(added, range);
            if starts_inside && ends_inside {
                // The hunk splits in up to three: before (parent's), added (suspect's),
                // after (still to process).
                let (first, second) = hunk.split_at(suspect, added.start);
                let at_added = match second {
                    None => first,
                    Some(after) => {
                        out.push(first.passed(suspect, parent, *offset)?);
                        after
                    }
                };
                *offset += grows;
                let (blamed, rest) = at_added.split_at(suspect, added.end);
                out.push(blamed);
                Ok((rest, None))
            } else if starts_inside {
                // Added runs past the end of the hunk.
                let (first, second) = hunk.split_at(suspect, added.start);
                let at_added = match second {
                    None => first,
                    Some(after) => {
                        out.push(first.passed(suspect, parent, *offset)?);
                        after
                    }
                };
                out.push(at_added);
                Ok((None, Some(change)))
            } else if ends_inside {
                // Added began before the hunk and ends in it.
                *offset += grows;
                let (blamed, rest) = hunk.split_at(suspect, added.end);
                out.push(blamed);
                Ok((rest, None))
            } else if added.end <= range.start {
                // Wholly before the hunk.
                *offset += grows;
                Ok((Some(hunk), None))
            } else if range.end <= added.start {
                // Wholly after the hunk: the hunk is the parent's.
                out.push(hunk.passed(suspect, parent, *offset)?);
                Ok((None, Some(change)))
            } else {
                // Added covers the hunk: all of it stays on the suspect.
                out.push(hunk);
                Ok((None, Some(change)))
            }
        }
        Change::Deleted(at, deleted) => {
            if at < range.start {
                *offset -= i64::from(deleted);
                Ok((Some(hunk), None))
            } else if at < range.end {
                let (first, second) = hunk.split_at(suspect, at);
                let rest = match second {
                    None => first,
                    Some(after) => {
                        out.push(first.passed(suspect, parent, *offset)?);
                        after
                    }
                };
                *offset -= i64::from(deleted);
                Ok((Some(rest), None))
            } else {
                out.push(hunk.passed(suspect, parent, *offset)?);
                Ok((None, Some(change)))
            }
        }
    }
}

/// gix-blame's `process_changes`: every unblamed hunk against the changes of one diff.
/// Each hunk starts again from the first change, as there, so the cost is the product of
/// the two lengths; the caller charges it before calling. Every turn of the inner loop
/// uses up a change or ends a piece of the hunk, so it ends.
pub(crate) fn process_changes<C: Copy + Eq>(
    hunks: Vec<Unblamed<C>>,
    changes: &[Change],
    suspect: C,
    parent: C,
) -> Result<Vec<Unblamed<C>>, Stop> {
    let mut out: Vec<Unblamed<C>> = Vec::new();
    for hunk in hunks {
        let mut offset = 0i64;
        let mut next = 0usize;
        let mut hunk = Some(hunk);
        let mut change: Option<Change> = changes.first().copied();
        if change.is_some() {
            next = 1;
        }
        loop {
            let (rest, left) =
                process_change(&mut out, &mut offset, suspect, parent, hunk, change)?;
            hunk = rest;
            change = left;
            if change.is_none() {
                if let Some(c) = changes.get(next) {
                    change = Some(*c);
                    next += 1;
                }
            }
            if hunk.is_none() {
                break;
            }
        }
    }
    Ok(out)
}

/// The changes of a diff as blame reads them (`blob_changes_from_data`): the hunks with
/// the unchanged stretches of the newer file between them.
pub(crate) fn changes_of(hunks: &[RawHunk], new_lines: usize) -> Vec<Change> {
    let mut out = Vec::new();
    let mut last_end = 0usize;
    for h in hunks {
        if h.a0 > last_end {
            out.push(Change::Unchanged(span(last_end, h.a0)));
        }
        let deleted = to_u32(h.b1 - h.b0);
        if h.a1 > h.a0 {
            out.push(Change::AddedOrReplaced(span(h.a0, h.a1), deleted));
        } else if h.b1 > h.b0 {
            out.push(Change::Deleted(to_u32(h.a0), deleted));
        }
        last_end = h.a1;
    }
    if new_lines > last_end {
        out.push(Change::Unchanged(span(last_end, new_lines)));
    }
    out
}

fn to_u32(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

fn span(start: usize, end: usize) -> Span {
    Span {
        start: to_u32(start),
        end: to_u32(end),
    }
}

/// A binary max-heap that pops, among equal keys, what `std`'s `BinaryHeap` pops: gix
/// keeps its queue of commits in one keyed by time alone, so the order of commits with
/// the same time, and with it the blame of a merge, depends on these exact moves.
pub(crate) struct Heap<K, V> {
    data: Vec<(K, V)>,
}

impl<K: Copy + Ord, V: Copy> Heap<K, V> {
    pub(crate) fn new() -> Heap<K, V> {
        Heap { data: Vec::new() }
    }

    pub(crate) fn is_empty(&self) -> bool {
        self.data.is_empty()
    }

    pub(crate) fn push(&mut self, key: K, value: V) {
        self.data.push((key, value));
        self.sift_up(0, self.data.len() - 1);
    }

    pub(crate) fn pop(&mut self) -> Option<(K, V)> {
        let mut item = self.data.pop()?;
        if !self.data.is_empty() {
            std::mem::swap(&mut item, &mut self.data[0]);
            self.sift_down_to_bottom();
        }
        Some(item)
    }

    /// Moves the element at `pos` up while it is greater than its parent.
    fn sift_up(&mut self, start: usize, pos: usize) {
        let mut pos = pos;
        let element = self.data[pos];
        while pos > start {
            let parent = (pos - 1) / 2;
            if element.0 <= self.data[parent].0 {
                break;
            }
            self.data[pos] = self.data[parent];
            pos = parent;
        }
        self.data[pos] = element;
    }

    /// Moves the root to the bottom along the greater children, then back up.
    fn sift_down_to_bottom(&mut self) {
        let end = self.data.len();
        let element = self.data[0];
        let mut pos = 0usize;
        let mut child = 1usize;
        while child <= end.saturating_sub(2) {
            if self.data[child].0 <= self.data[child + 1].0 {
                child += 1;
            }
            self.data[pos] = self.data[child];
            pos = child;
            child = 2 * pos + 1;
        }
        if child == end - 1 {
            self.data[pos] = self.data[child];
            pos = child;
        }
        self.data[pos] = element;
        self.sift_up(0, pos);
    }
}

fn history<T, E>(result: Result<T, E>) -> Result<T, BlameError<E>> {
    result.map_err(BlameError::History)
}

fn internal<T, E>(result: Result<T, Stop>) -> Result<T, BlameError<E>> {
    result.map_err(|_| BlameError::Internal)
}

/// The `since` that keeps a blame at `commit` within `max_diff_lines` and `max_commits`;
/// `None` when the whole history fits (`Mirror::blame_since`).
///
/// It walks as the blame does, newest commit time first, and counts the lines of both
/// sides of every diff the blame could make: a parent with the same content passes the
/// file on without a diff; a parent with another content costs both. At the commit where
/// a limit is passed it answers that commit's time plus one.
pub fn blame_since<H: History>(
    h: &mut H,
    commit: H::Commit,
    limits: BlameLimits,
) -> Result<Option<i64>, BlameError<H::Error>> {
    let mut lines_of: OrdMap<H::Blob, u64> = OrdMap::new();
    let mut queue: Heap<(i64, H::Commit), ()> = Heap::new();
    let mut seen: OrdMap<H::Commit, ()> = OrdMap::new();
    seen.insert(commit, ());
    queue.push((history(h.commit_time(commit))?, commit), ());
    let (mut spent, mut walked) = (0u64, 0u64);
    while let Some(((time, oid), ())) = queue.pop() {
        walked += 1;
        if walked > limits.max_commits {
            return Ok(Some(time.saturating_add(1)));
        }
        let entry = match history(h.blob_at(oid))? {
            Some(entry) => entry,
            None => continue,
        };
        let parents = history(h.parents(oid))?;
        let mut differing: Vec<(H::Commit, H::Blob)> = Vec::new();
        let mut same: Option<H::Commit> = None;
        for parent in parents {
            match history(h.blob_at(parent))? {
                Some(found) => {
                    if found == entry {
                        same = Some(parent);
                        break;
                    }
                    differing.push((parent, found));
                }
                None => {}
            }
        }
        let mut next: Vec<H::Commit> = Vec::new();
        match same {
            Some(parent) => next.push(parent),
            None => {
                for pair in &differing {
                    spent = spent
                        .saturating_add(lines_cached(h, &mut lines_of, entry)?)
                        .saturating_add(lines_cached(h, &mut lines_of, pair.1)?);
                    next.push(pair.0);
                }
                if spent > limits.max_diff_lines {
                    return Ok(Some(time.saturating_add(1)));
                }
            }
        }
        for parent in next {
            if seen.insert(parent, ()) {
                queue.push((history(h.commit_time(parent))?, parent), ());
            }
        }
    }
    Ok(None)
}

fn lines_cached<H: History>(
    h: &mut H,
    cache: &mut OrdMap<H::Blob, u64>,
    blob: H::Blob,
) -> Result<u64, BlameError<H::Error>> {
    if let Some(n) = cache.get(blob) {
        return Ok(n);
    }
    let n = count_lines(&history(h.content(blob))?);
    cache.insert(blob, n);
    Ok(n)
}

/// For each line of the path as of `commit`, the commit that last changed it, in line
/// order (`Mirror::blame`). `lines` limits the answer to `[first, last]`, 1-based and
/// inclusive; `last` past the end is cut to the end. No rename following.
pub fn blame<H: History>(
    h: &mut H,
    commit: H::Commit,
    lines: Option<[u32; 2]>,
    limits: BlameLimits,
) -> Result<Vec<BlameHunk<H::Commit>>, BlameError<H::Error>> {
    let blob = match history(h.blob_at(commit))? {
        Some(blob) => blob,
        None => return Err(BlameError::NotFound),
    };
    let content = history(h.content(blob))?;
    let total = count_lines(&content);
    if total == 0 && lines.is_none() {
        return Ok(Vec::new());
    }
    let span = match lines {
        Some([first, last]) => {
            if first == 0 || first > last {
                return Err(BlameError::BadSpan);
            }
            if u64::from(first) > total {
                return Err(BlameError::PastEnd { total });
            }
            let last = u64::from(last).min(total);
            Span {
                start: first - 1,
                end: to_u32(usize::try_from(last).unwrap_or(usize::MAX)),
            }
        }
        None => Span {
            start: 0,
            end: to_u32(usize::try_from(total).unwrap_or(usize::MAX)),
        },
    };
    drop(content);
    let since = blame_since(h, commit, limits)?;
    let entries = walk(h, commit, span, since, limits.max_work)?;
    let mut out = Vec::with_capacity(entries.len());
    let mut times: OrdMap<H::Commit, i64> = OrdMap::new();
    for e in &entries {
        let mut cut = e.cut;
        if let Some(since) = since {
            // A run on a commit older than the limit is where the walk stopped, not
            // where the lines were written.
            let time = match times.get(e.commit) {
                Some(time) => time,
                None => {
                    let time = history(h.commit_time(e.commit))?;
                    times.insert(e.commit, time);
                    time
                }
            };
            cut = cut || time < since;
        }
        let first = e.start_in_blamed.saturating_add(1);
        out.push(BlameHunk {
            lines: [first, first.saturating_add(e.len.saturating_sub(1))],
            commit: e.commit,
            source_first: e.start_in_source.saturating_add(1),
            cut,
        });
    }
    Ok(out)
}

/// Moves every hunk suspected on `suspect` to `out` as that commit's. True when no
/// hunk is left.
fn take_all<C: Copy + Eq>(
    hunks: &mut Vec<Unblamed<C>>,
    out: &mut Vec<Entry<C>>,
    suspect: C,
) -> bool {
    let mut rest = Vec::new();
    for hunk in hunks.drain(..) {
        match hunk.entry(suspect, false) {
            Some(entry) => out.push(entry),
            None => rest.push(hunk),
        }
    }
    *hunks = rest;
    hunks.is_empty()
}

/// gix-blame's `file` for `Start::Commit`, without rename tracking: the lines `span`
/// (0-based, not empty unless the file is) of the path at `start`.
fn walk<H: History>(
    h: &mut H,
    start: H::Commit,
    span: Span,
    since: Option<i64>,
    max_work: u64,
) -> Result<Vec<Entry<H::Commit>>, BlameError<H::Error>> {
    let mut budget = Budget::new(max_work);
    let mut out: Vec<Entry<H::Commit>> = Vec::new();
    let mut hunks: Vec<Unblamed<H::Commit>> = Vec::new();
    if span.start < span.end {
        hunks.push(Unblamed {
            blamed: span,
            suspects: vec![(start, span)],
        });
    }
    let mut queue: Heap<i64, H::Commit> = Heap::new();
    if !hunks.is_empty() {
        queue.push(history(h.commit_time(start))?, start);
    }
    // Set when the work limit is reached: the walk ends and every line not yet placed
    // stays on the commit it had reached.
    let mut exhausted = false;
    while let Some((_, suspect)) = queue.pop() {
        if hunks.is_empty() {
            break;
        }
        if budget.spend_len(hunks.len() + 1).is_err() {
            exhausted = true;
            break;
        }
        let mut wanted = false;
        for hunk in &hunks {
            if hunk.has_suspect(suspect) {
                wanted = true;
                break;
            }
        }
        if !wanted {
            continue;
        }
        let time = history(h.commit_time(suspect))?;
        let too_old = match since {
            Some(since) => time < since,
            None => false,
        };
        if too_old {
            if take_all(&mut hunks, &mut out, suspect) {
                break;
            }
            continue;
        }
        let parent_ids = history(h.parents(suspect))?;
        let mut parents: Vec<(H::Commit, i64)> = Vec::with_capacity(parent_ids.len());
        for parent in parent_ids {
            parents.push((parent, history(h.commit_time(parent))?));
        }
        if parents.is_empty() {
            // gix places a root commit's lines only when nothing else is queued.
            if queue.is_empty() && take_all(&mut hunks, &mut out, suspect) {
                break;
            }
            continue;
        }
        let entry = match history(h.blob_at(suspect))? {
            Some(entry) => entry,
            None => continue,
        };
        // A parent with the same content takes everything, and the others are not asked.
        let mut passed = false;
        for parent in &parents {
            if history(h.blob_at(parent.0))? == Some(entry) {
                for hunk in hunks.iter_mut() {
                    hunk.pass_blame(suspect, parent.0);
                }
                queue.push(parent.1, parent.0);
                passed = true;
                break;
            }
        }
        if passed {
            continue;
        }
        let more_than_one_parent = parents.len() > 1;
        let mut done = false;
        let mut new_content: Option<Vec<u8>> = None;
        for parent in &parents {
            queue.push(parent.1, parent.0);
            let previous = match history(h.blob_at(parent.0))? {
                Some(previous) => previous,
                None => {
                    // The file is new against this parent. With one parent the commit
                    // wrote it; with several, another parent is taken to have had it.
                    if !more_than_one_parent && take_all(&mut hunks, &mut out, suspect) {
                        done = true;
                        break;
                    }
                    continue;
                }
            };
            if new_content.is_none() {
                new_content = Some(history(h.content(entry))?);
            }
            let new = match &new_content {
                Some(new) => new,
                None => return Err(BlameError::Internal),
            };
            let old = history(h.content(previous))?;
            if is_binary(&old) || is_binary(new) {
                return Err(BlameError::Binary);
            }
            let changes = match blob_changes(&old, new, &mut budget) {
                Ok(changes) => changes,
                Err(Stop::Internal) => return Err(BlameError::Internal),
                Err(Stop::Work) => {
                    exhausted = true;
                    break;
                }
            };
            // Every run meets every change, and a run splits at most once per change.
            let steps = (changes.len() as u64).saturating_mul(2).saturating_add(2);
            if budget
                .spend((hunks.len() as u64).saturating_mul(steps))
                .is_err()
            {
                exhausted = true;
                break;
            }
            hunks = internal(process_changes(hunks, &changes, suspect, parent.0))?;
        }
        if done || exhausted {
            break;
        }
        // What is still only this commit's after every parent was asked, it wrote.
        let mut kept = Vec::with_capacity(hunks.len());
        for mut hunk in hunks.drain(..) {
            if hunk.suspects.len() == 1 {
                if let Some(entry) = hunk.entry(suspect, false) {
                    out.push(entry);
                    continue;
                }
            }
            let mut suspects = Vec::with_capacity(hunk.suspects.len());
            for s in &hunk.suspects {
                if s.0 != suspect {
                    suspects.push(*s);
                }
            }
            hunk.suspects = suspects;
            kept.push(hunk);
        }
        hunks = kept;
    }
    if exhausted {
        for hunk in &hunks {
            if let Some(first) = hunk.suspects.first() {
                if let Some(entry) = hunk.entry(first.0, true) {
                    out.push(entry);
                }
            }
        }
    }
    out.sort_by_key(|entry| entry.start_in_blamed);
    Ok(coalesce(out))
}

/// The changes from `old` to `new` for blame: the histogram diff with no line limit.
/// When the work runs out inside one diff, `Stop::Work`.
fn blob_changes(old: &[u8], new: &[u8], budget: &mut Budget) -> Result<Vec<Change>, Stop> {
    let input = intern(old, new).ok_or(Stop::Internal)?;
    let (raw, cut, work) = raw_diff(&input, None, budget.left().min(MAX_DIFF_WORK));
    budget.spend(work)?;
    match cut {
        None => {}
        Some(Cut::Work) => return Err(Stop::Work),
        Some(Cut::Lines) | Some(Cut::Internal) => return Err(Stop::Internal),
    }
    Ok(changes_of(&raw, input.after.len()))
}

/// Joins neighbouring entries of one commit whose lines are also neighbours in that
/// commit's file (`coalesce_blame_entries`).
fn coalesce<C: Copy + Eq>(entries: Vec<Entry<C>>) -> Vec<Entry<C>> {
    let mut out: Vec<Entry<C>> = Vec::with_capacity(entries.len());
    for entry in entries {
        let mut joined = false;
        if let Some(prev) = out.last_mut() {
            if prev.commit == entry.commit
                && prev.cut == entry.cut
                && prev.start_in_blamed.saturating_add(prev.len) == entry.start_in_blamed
                && prev.start_in_source.saturating_add(prev.len) == entry.start_in_source
            {
                prev.len = prev.len.saturating_add(entry.len);
                joined = true;
            }
        }
        if !joined {
            out.push(entry);
        }
    }
    out
}
