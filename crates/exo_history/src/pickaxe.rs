//! Pickaxe: the commits whose diff against the first parent adds or removes a line
//! that matches a pattern.
//!
//! The index narrows the candidates (range, path, author, symbol) and says which
//! changes have lines at all; the lines themselves are read from git and diffed again,
//! with caps on the work and an honest flag when a cap was hit. Ported from
//! `scan_diffs` of the reference's `src/history/diff.rs`.
//!
//! The pattern is a [`LineMatch`]: this crate has the literal and the words form, and
//! the regular-expression form is the search crate's matcher behind the same trait.

use exo_git::Oid;

use crate::delta::{Contents, line_hunks};
use crate::query::{Commit, Filter, HistoryQuery, Range, View, Walk, changes_matching, to_commit};
use crate::source::{Change, Result, Source};

/// Changed paths one scan may read both contents of.
pub const SCAN_MAX_CHANGES: usize = 5_000;
/// Bytes of file content one scan may read from the repository.
pub const SCAN_MAX_BYTES: u64 = 256 * 1024 * 1024;
/// Lines one scan may hand to the line diff: those of modified paths between the
/// common start and the common end of the two sides, summed over the paths.
pub const SCAN_MAX_DIFF_LINES: usize = 2_000_000;

/// A pattern of one or more expressions. A commit matches when every expression
/// matches some changed line of it; a line is a matching line when any expression
/// matches it.
pub trait LineMatch {
    /// How many expressions: one for a literal or a regular expression, one per word in
    /// `words` mode.
    fn parts(&self) -> usize;
    fn matches(&self, part: usize, text: &str) -> bool;
    /// True when a content pair may be skipped because no expression matches either
    /// content as a whole. Sound for expressions without anchors only.
    fn whole_text_first(&self) -> bool;
}

/// Literal needles: one for `literal` mode, one per distinct word for `words` mode.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Needles {
    needles: Vec<String>,
    ignore_case: bool,
}

impl Needles {
    /// With `ignore_case`, texts and needles are compared after `to_lowercase`.
    pub fn new(needles: &[&str], ignore_case: bool) -> Needles {
        let mut out = Vec::with_capacity(needles.len());
        for needle in needles {
            out.push(if ignore_case {
                needle.to_lowercase()
            } else {
                String::from(*needle)
            });
        }
        Needles {
            needles: out,
            ignore_case,
        }
    }
}

impl LineMatch for Needles {
    fn parts(&self) -> usize {
        self.needles.len()
    }

    fn matches(&self, part: usize, text: &str) -> bool {
        let needle = match self.needles.get(part) {
            Some(needle) => needle,
            None => return false,
        };
        if self.ignore_case {
            text.to_lowercase().contains(needle.as_str())
        } else {
            text.contains(needle.as_str())
        }
    }

    fn whole_text_first(&self) -> bool {
        true
    }
}

/// The lines of a content, without their terminators. `a\nb` and `a\nb\n` are both two
/// lines; empty content has none.
pub fn split_lines(bytes: &[u8]) -> Vec<&[u8]> {
    let mut lines: Vec<&[u8]> = Vec::new();
    let mut start = 0;
    for i in 0..bytes.len() {
        if bytes[i] == b'\n' {
            lines.push(&bytes[start..i]);
            start = i + 1;
        }
    }
    if start < bytes.len() {
        lines.push(&bytes[start..]);
    }
    lines
}

/// The lines a line diff of a modified text compares: those between the common start
/// and the common end of the two sides.
fn diff_work(old: &[&[u8]], new: &[&[u8]]) -> usize {
    let mut prefix = 0;
    while prefix < old.len() && prefix < new.len() && old[prefix] == new[prefix] {
        prefix += 1;
    }
    let mut suffix = 0;
    while suffix < old.len() - prefix
        && suffix < new.len() - prefix
        && old[old.len() - 1 - suffix] == new[new.len() - 1 - suffix]
    {
        suffix += 1;
    }
    old.len() + new.len() - 2 * (prefix + suffix)
}

/// What a scan found before it ended.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Scan<T> {
    /// In contract order.
    pub items: Vec<T>,
    /// True when the scan hit a cap before it reached the end of the range.
    pub truncated: bool,
    /// The commit a cut scan stopped at.
    pub resume: Option<Oid>,
}

/// A commit whose diff matched.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DiffMatch {
    /// The commit's number in the index.
    pub seq: u32,
    /// Every matching line as a diff shows it: `+` or `-`, then the line.
    pub lines: Vec<String>,
    /// How many added or removed lines matched.
    pub count: u64,
}

/// Where a scan begins.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ScanFrom {
    /// At the first commit of the range.
    Start,
    /// After this commit: the last one of the page before.
    After(Oid),
    /// At this commit: the one a scan that was cut stopped at.
    At(Oid),
}

fn lines_of<'a>(lines: &'a [&'a [u8]], start: u32, count: u32) -> &'a [&'a [u8]] {
    let from = (start as usize).saturating_sub(1).min(lines.len());
    let to = from.saturating_add(count as usize).min(lines.len());
    &lines[from..to]
}

/// Finds the commits of `range` whose diff against the first parent adds or removes
/// lines that satisfy `pattern`.
///
/// Commits are visited in contract order and the scan stops after `stop_after`
/// matches, or when it has examined [`SCAN_MAX_CHANGES`] changed paths, read
/// [`SCAN_MAX_BYTES`] or diffed [`SCAN_MAX_DIFF_LINES`]; then `truncated` is set and
/// `resume` names the commit the scan was at.
pub fn scan_diffs<S: Source, M: LineMatch>(
    view: &mut View<'_, S>,
    range: &Range,
    filter: &Filter,
    pattern: &M,
    stop_after: Option<usize>,
) -> Result<Scan<DiffMatch>> {
    let index = view.index;
    let mut contents = Contents::new(index.max_text_bytes);
    let mut scan = Scan {
        items: Vec::new(),
        truncated: false,
        resume: None,
    };
    if stop_after == Some(0) {
        return Ok(scan);
    }
    let parts = pattern.parts();
    let mut examined = 0usize;
    let mut diffed = 0usize;
    let mut walk = Walk::new(view, range)?;
    while let Some(seq) = walk.next(index, view.lookup) {
        if !filter.accepts_author(seq) || !filter.accepts_symbol(seq) {
            continue;
        }
        let mut satisfied = vec![false; parts];
        let mut lines: Vec<String> = Vec::new();
        let mut count = 0u64;
        for row in changes_matching(index, seq, filter.path.as_ref()) {
            // No line counts: binary or oversize. No lines: a mode change, an empty file.
            let (added, deleted) = row.lines.unwrap_or((0, 0));
            if added.saturating_add(deleted) == 0 {
                continue;
            }
            if examined >= SCAN_MAX_CHANGES
                || contents.bytes_read >= SCAN_MAX_BYTES
                || diffed >= SCAN_MAX_DIFF_LINES
            {
                scan.truncated = true;
                scan.resume = Some(index.commits[seq as usize].oid);
                break;
            }
            examined += 1;
            let change = Change {
                path: String::new(),
                status: row.status,
                old: row.old,
                new: row.new,
                old_mode: None,
                new_mode: None,
            };
            let (old, new) = contents.sides(view.source, &change)?;
            let (old_text, new_text) = match (contents.text(old), contents.text(new)) {
                (Some(old_text), Some(new_text)) => (old_text, new_text),
                _ => continue,
            };
            if pattern.whole_text_first() {
                let old_str = String::from_utf8_lossy(old_text);
                let new_str = String::from_utf8_lossy(new_text);
                let mut any = false;
                for part in 0..parts {
                    if pattern.matches(part, &old_str) || pattern.matches(part, &new_str) {
                        any = true;
                        break;
                    }
                }
                if !any {
                    continue;
                }
            }
            let old_lines = split_lines(old_text);
            let new_lines = split_lines(new_text);
            if row.status == exo_git::ChangeStatus::Modified {
                diffed = diffed.saturating_add(diff_work(&old_lines, &new_lines));
            }
            for hunk in line_hunks(row.status, old_text, new_text) {
                let removed = lines_of(&old_lines, hunk.old_start, hunk.old_lines);
                let added = lines_of(&new_lines, hunk.new_start, hunk.new_lines);
                for (sign, side) in [('-', removed), ('+', added)] {
                    for line in side {
                        let text = String::from_utf8_lossy(line);
                        let mut any = false;
                        for part in 0..parts {
                            if pattern.matches(part, &text) {
                                satisfied[part] = true;
                                any = true;
                            }
                        }
                        if any {
                            count += 1;
                            lines.push(format!("{sign}{text}"));
                        }
                    }
                }
            }
        }
        if scan.truncated {
            break;
        }
        let mut all = true;
        for s in &satisfied {
            if !*s {
                all = false;
            }
        }
        if count > 0 && all {
            scan.items.push(DiffMatch { seq, lines, count });
            if let Some(limit) = stop_after {
                if scan.items.len() >= limit {
                    break;
                }
            }
        }
    }
    walk.finish(view.repo_id)?;
    Ok(scan)
}

/// Commits whose diff against the first parent adds or removes a line that matches
/// `pattern`, newest first, at most `query.limit`, with the cap on the work reported.
/// A scan that was cut names the commit it stopped at in `resume`; [`ScanFrom::At`]
/// that commit goes on from there with the caps counted anew.
pub fn pickaxe<S: Source, M: LineMatch>(
    view: &mut View<'_, S>,
    query: &HistoryQuery,
    pattern: &M,
    from: ScanFrom,
) -> Result<Scan<Commit>> {
    let filter = Filter::build(
        view,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        false,
    )?;
    let mut range = Range::of(query);
    match from {
        ScanFrom::Start => {}
        ScanFrom::After(after) => range.after = Some(after),
        ScanFrom::At(at) => range.at = Some(at),
    }
    let found = scan_diffs(view, &range, &filter, pattern, Some(query.limit))?;
    let mut items = Vec::with_capacity(found.items.len());
    for hit in &found.items {
        items.push(to_commit(view, hit.seq, query.detailed)?);
    }
    // Reaching the limit is not a truncation: the caller asked for no more.
    Ok(Scan {
        items,
        truncated: found.truncated,
        resume: found.resume,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lines_split_without_terminators() {
        assert_eq!(split_lines(b""), Vec::<&[u8]>::new());
        assert_eq!(split_lines(b"a\nb"), [b"a".as_slice(), b"b"]);
        assert_eq!(split_lines(b"a\nb\n"), [b"a".as_slice(), b"b"]);
        assert_eq!(split_lines(b"\n\n"), [b"".as_slice(), b""]);
        assert_eq!(split_lines(b"a\r\n"), [b"a\r".as_slice()]);
    }

    #[test]
    fn diff_work_counts_the_lines_between_the_common_ends() {
        let old = split_lines(b"a\nb\nc\nd\n");
        let new = split_lines(b"a\nX\nY\nd\n");
        assert_eq!(diff_work(&old, &new), 4);
        assert_eq!(diff_work(&old, &old), 0);
        assert_eq!(diff_work(&old, &[]), 4);
        let longer = split_lines(b"a\nb\nc\nd\ne\n");
        assert_eq!(diff_work(&old, &longer), 1);
        // The common start is counted before the common end: no line twice.
        let twice = split_lines(b"a\na\n");
        let once = split_lines(b"a\n");
        assert_eq!(diff_work(&twice, &once), 1);
    }

    #[test]
    fn needles_match_parts() {
        let one = Needles::new(&["Price"], false);
        assert_eq!(one.parts(), 1);
        assert!(one.matches(0, "fn Price()"));
        assert!(!one.matches(0, "fn price()"));
        assert!(!one.matches(1, "Price"));
        let words = Needles::new(&["Price", "ROUND"], true);
        assert!(words.matches(0, "the price") && words.matches(1, "Round it"));
        assert!(!words.matches(1, "the price"));
    }
}
