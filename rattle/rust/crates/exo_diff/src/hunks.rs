//! The line diff the server uses (`diff_lines` and `is_binary` in the reference's
//! `src/git/mirror.rs`), its limits, and what the history index does with hunks
//! (`src/history/delta.rs`): line counts, symbol touch, line mapping.

use crate::budget::{Budget, Stop};
use crate::histogram::{self, Region};
use crate::lines::{Interned, intern, split_lines};
use crate::post;

/// One changed stretch of a line diff. Line numbers are 1-based. When a count is 0 the
/// hunk is a pure insertion or deletion, and the matching start is the line it sits
/// before in that file.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LineHunk {
    pub old_start: u32,
    pub old_lines: u32,
    pub new_start: u32,
    pub new_lines: u32,
}

/// Lines, on both sides together and between the common start and end, past which the
/// reference does not diff (`MAX_DIFFED_LINES` in `diff_lines`).
pub const MAX_DIFFED_LINES: usize = 200_000;

/// The default work limit of one diff, in steps (one step is about one line compared).
/// Far above what any pair within [`MAX_DIFFED_LINES`] was seen to need; see `NOTES.md`.
pub const MAX_DIFF_WORK: u64 = 2_000_000_000;

/// How much one diff may do.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// The most lines between the common ends, both sides together, that are diffed.
    pub max_lines: usize,
    /// The most steps the diff may take.
    pub max_work: u64,
}

impl Limits {
    /// The reference's line limit and this crate's work limit.
    pub const DEFAULT: Limits = Limits {
        max_lines: MAX_DIFFED_LINES,
        max_work: MAX_DIFF_WORK,
    };
}

/// Why a diff is one stretch replaced whole instead of the reference's hunks.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cut {
    /// More than `max_lines` lines between the common ends, as the reference cuts.
    Lines,
    /// `max_work` steps were not enough.
    Work,
    /// 2^31 lines or more, or a defect in this crate.
    Internal,
}

/// A line diff and whether it was cut.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LineDiff {
    pub hunks: Vec<LineHunk>,
    /// `None` when `hunks` are the reference's hunks. Otherwise `hunks` is at most one
    /// hunk: everything between the common start and the common end.
    pub cut: Option<Cut>,
    /// Steps spent, out of `Limits::max_work`.
    pub work: u64,
}

/// A changed stretch in 0-based half-open line ranges.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct RawHunk {
    pub(crate) b0: usize,
    pub(crate) b1: usize,
    pub(crate) a0: usize,
    pub(crate) a1: usize,
}

/// Git's test for binary content: a NUL byte in the first 8000 bytes.
pub fn is_binary(bytes: &[u8]) -> bool {
    let end = bytes.len().min(8000);
    for i in 0..end {
        if bytes[i] == 0 {
            return true;
        }
    }
    false
}

/// The number of lines in a content: the number of `\n` bytes, plus one when the content
/// does not end with one. Empty content has 0. (`count_lines` in `src/text/mod.rs`.)
pub fn count_lines(bytes: &[u8]) -> u64 {
    let mut newlines = 0u64;
    for i in 0..bytes.len() {
        if bytes[i] == b'\n' {
            newlines += 1;
        }
    }
    match bytes.last() {
        None => 0,
        Some(b'\n') => newlines,
        Some(_) => newlines + 1,
    }
}

/// The line diff from `old` to `new` as the reference computes it: histogram diff with
/// git's slider and indent heuristics, lines split after `\n`, no white space ignored,
/// under [`Limits::DEFAULT`].
pub fn diff_lines(old: &[u8], new: &[u8]) -> Vec<LineHunk> {
    diff_lines_limited(old, new, Limits::DEFAULT).hunks
}

/// [`diff_lines`] under the given limits, saying whether a limit cut it.
pub fn diff_lines_limited(old: &[u8], new: &[u8], limits: Limits) -> LineDiff {
    let (raw, cut, work) = match intern(old, new) {
        Some(input) => raw_diff(&input, Some(limits.max_lines), limits.max_work),
        None => {
            let (b, a) = (split_lines(old).len(), split_lines(new).len());
            (whole(0, b, a), Some(Cut::Internal), 0)
        }
    };
    let mut hunks = Vec::with_capacity(raw.len());
    for h in &raw {
        hunks.push(LineHunk {
            old_start: clamp(h.b0 + 1),
            old_lines: clamp(h.b1 - h.b0),
            new_start: clamp(h.a0 + 1),
            new_lines: clamp(h.a1 - h.a0),
        });
    }
    LineDiff { hunks, cut, work }
}

fn clamp(n: usize) -> u32 {
    u32::try_from(n).unwrap_or(u32::MAX)
}

/// One hunk replacing `b` old lines by `a` new lines after `prefix` common lines; none
/// when both are 0.
fn whole(prefix: usize, b: usize, a: usize) -> Vec<RawHunk> {
    if a == 0 && b == 0 {
        return Vec::new();
    }
    vec![RawHunk {
        b0: prefix,
        b1: prefix + b,
        a0: prefix,
        a1: prefix + a,
    }]
}

/// The hunks of interned input. With `max_lines`, a middle (the lines between the common
/// start and the common end, both sides together) longer than that is not diffed but
/// reported as one hunk: the reference's cut.
pub(crate) fn raw_diff(
    input: &Interned<'_>,
    max_lines: Option<usize>,
    max_work: u64,
) -> (Vec<RawHunk>, Option<Cut>, u64) {
    let (before, after) = (&input.before, &input.after);
    let mut prefix = 0usize;
    while prefix < before.len() && prefix < after.len() && before[prefix] == after[prefix] {
        prefix += 1;
    }
    let mut suffix = 0usize;
    while suffix < before.len() - prefix
        && suffix < after.len() - prefix
        && before[before.len() - 1 - suffix] == after[after.len() - 1 - suffix]
    {
        suffix += 1;
    }
    let old_mid = before.len() - prefix - suffix;
    let new_mid = after.len() - prefix - suffix;
    if let Some(max_lines) = max_lines {
        if old_mid + new_mid > max_lines {
            return (whole(prefix, old_mid, new_mid), Some(Cut::Lines), 0);
        }
    }
    let mut removed = vec![false; before.len()];
    let mut added = vec![false; after.len()];
    let region = Region {
        b0: prefix,
        b1: before.len() - suffix,
        a0: prefix,
        a1: after.len() - suffix,
    };
    let mut budget = Budget::new(max_work);
    let result = mark(input, region, &mut removed, &mut added, &mut budget);
    let work = max_work - budget.left();
    match result {
        Ok(()) => (hunks_of(&removed, &added), None, work),
        Err(Stop::Work) => (whole(prefix, old_mid, new_mid), Some(Cut::Work), work),
        Err(Stop::Internal) => (whole(prefix, old_mid, new_mid), Some(Cut::Internal), work),
    }
}

fn mark(
    input: &Interned<'_>,
    region: Region,
    removed: &mut [bool],
    added: &mut [bool],
    budget: &mut Budget,
) -> Result<(), Stop> {
    histogram::diff(
        &input.before,
        &input.after,
        region,
        input.lines.len(),
        removed,
        added,
        budget,
    )?;
    post::postprocess(
        &input.before,
        &input.after,
        removed,
        added,
        &input.lines,
        budget,
    )
}

/// The runs of marked lines, paired up: imara-diff's `HunkIter`. Unchanged lines pair
/// one to one, so both sides are walked together.
pub(crate) fn hunks_of(removed: &[bool], added: &[bool]) -> Vec<RawHunk> {
    let mut out = Vec::new();
    let (mut i, mut j) = (0usize, 0usize);
    loop {
        let (b0, a0) = (i, j);
        while i < removed.len() && removed[i] {
            i += 1;
        }
        while j < added.len() && added[j] {
            j += 1;
        }
        if i > b0 || j > a0 {
            out.push(RawHunk {
                b0,
                b1: i,
                a0,
                a1: j,
            });
        } else if i >= removed.len() && j >= added.len() {
            return out;
        }
        // Step over the unchanged line that ended the runs.
        i += 1;
        j += 1;
        if i > removed.len() && j > added.len() {
            return out;
        }
    }
}

/// The lines a line diff of the two contents compares: those between their common start
/// and their common end, both sides together (`diff_work` in `src/history/diff.rs`,
/// which the reference sums against its scan limit). Lines are compared without their
/// line feeds there, so a missing final line feed does not count as a difference.
pub fn diff_work(old: &[u8], new: &[u8]) -> usize {
    let a = bare_lines(old);
    let b = bare_lines(new);
    let mut prefix = 0usize;
    while prefix < a.len() && prefix < b.len() && a[prefix] == b[prefix] {
        prefix += 1;
    }
    let mut suffix = 0usize;
    while suffix < a.len() - prefix
        && suffix < b.len() - prefix
        && a[a.len() - 1 - suffix] == b[b.len() - 1 - suffix]
    {
        suffix += 1;
    }
    a.len() + b.len() - 2 * (prefix + suffix)
}

/// Lines without their line feeds.
fn bare_lines(bytes: &[u8]) -> Vec<&[u8]> {
    let mut lines = split_lines(bytes);
    for line in lines.iter_mut() {
        if let Some((last, rest)) = line.split_last() {
            if *last == b'\n' {
                *line = rest;
            }
        }
    }
    lines
}

/// The hunks of a file added, deleted or changed in type: all of each side, which is
/// what `git diff --numstat` counts (`line_hunks` in `src/history/delta.rs`).
pub fn whole_file_hunks(old: &[u8], new: &[u8]) -> Vec<LineHunk> {
    let old_lines = count_lines(old) as u32;
    let new_lines = count_lines(new) as u32;
    if old_lines == 0 && new_lines == 0 {
        return Vec::new();
    }
    vec![LineHunk {
        old_start: 1,
        old_lines,
        new_start: 1,
        new_lines,
    }]
}

/// `(added, deleted)`: the sums of `new_lines` and of `old_lines`.
pub fn line_counts(hunks: &[LineHunk]) -> (u64, u64) {
    let (mut added, mut deleted) = (0u64, 0u64);
    for h in hunks {
        added += u64::from(h.new_lines);
        deleted += u64::from(h.old_lines);
    }
    (added, deleted)
}

/// Whether `lines` lines from `start` overlap any of `spans`, each `(first, last)`
/// inclusive and 1-based. A stretch of no lines overlaps nothing (`overlaps` in
/// `src/history/delta.rs`).
pub fn overlaps(start: u32, lines: u32, spans: &[(u32, u32)]) -> bool {
    if lines == 0 {
        return false;
    }
    let end = u64::from(start) + u64::from(lines);
    for span in spans {
        if start <= span.1 && end > u64::from(span.0) {
            return true;
        }
    }
    false
}

/// Whether any hunk overlaps a span of a symbol on either side: the old spans against
/// the hunks' old lines, the new spans against their new lines. This is when the
/// reference writes a `sym_touch` row `M` for a symbol present on both sides.
pub fn hunks_touch(hunks: &[LineHunk], old_spans: &[(u32, u32)], new_spans: &[(u32, u32)]) -> bool {
    for h in hunks {
        if overlaps(h.old_start, h.old_lines, old_spans)
            || overlaps(h.new_start, h.new_lines, new_spans)
        {
            return true;
        }
    }
    false
}

/// Where a line of one side is on the other.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LineMap {
    /// The line is unchanged and is this line of the other side.
    Line(u32),
    /// The line is inside the hunk with this index: it has no counterpart.
    Changed(usize),
}

/// Maps 1-based `new_line` of the new content to the old content. `hunks` must be in
/// order, as [`diff_lines`] gives them. `None` for line 0 or a result past `u32`.
pub fn new_to_old(hunks: &[LineHunk], new_line: u32) -> Option<LineMap> {
    map_line(hunks, new_line, false)
}

/// Maps 1-based `old_line` of the old content to the new content.
pub fn old_to_new(hunks: &[LineHunk], old_line: u32) -> Option<LineMap> {
    map_line(hunks, old_line, true)
}

fn map_line(hunks: &[LineHunk], line: u32, from_old: bool) -> Option<LineMap> {
    if line == 0 {
        return None;
    }
    let line = i64::from(line);
    // What to add to a line between the previous hunk and the next to cross sides.
    let mut shift = 0i64;
    for index in 0..hunks.len() {
        let h = &hunks[index];
        let (start, count, other_start, other_count) = if from_old {
            (h.old_start, h.old_lines, h.new_start, h.new_lines)
        } else {
            (h.new_start, h.new_lines, h.old_start, h.old_lines)
        };
        let (start, count) = (i64::from(start), i64::from(count));
        if line < start {
            break;
        }
        if line < start + count {
            return Some(LineMap::Changed(index));
        }
        shift = (i64::from(other_start) + i64::from(other_count)) - (start + count);
    }
    match u32::try_from(line + shift) {
        Ok(mapped) => {
            if mapped > 0 {
                Some(LineMap::Line(mapped))
            } else {
                None
            }
        }
        Err(_) => None,
    }
}
