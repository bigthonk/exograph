//! Diffs read back from git at query time: the unified diff of a commit, the scan behind
//! pickaxe and the `diffs` search scope, and blame.
//!
//! The index stores which paths a commit changed and how many lines, not the lines
//! themselves (the contract has no table for diff text or for blame). So these answers
//! are narrowed by index rows first and then computed from the two contents in the
//! mirror, with a cap on the work and an honest flag when the cap was hit.

use std::collections::{HashMap, VecDeque};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use regex::Regex;

use super::delta::{Content, Contents, Opaque, line_hunks};
use super::query::{
    ChangeRow, CommitRow, Filter, PathSpec, Range, changes_of, commit, max_text_bytes, to_commit,
    walk,
};
use super::{HistoryQuery, Scan, ScanFrom};
use crate::error::{Error, Result};
use crate::git::{BlameHunk, Change, ChangeStatus, LineHunk};
use crate::mcp::types::{BlameSpan, Commit, Lines};
use crate::store::{Head, RepoView};
use crate::util::Oid;

/// Lines of context around each change in a unified diff, as git shows by default.
const CONTEXT_LINES: usize = 3;

/// Lines one call may hand to the line diff: those of modified paths between the
/// common start and the common end of the two sides, summed over the paths. The byte
/// caps bound what is read, not the CPU a line diff spends on it (GC-3); a pickaxe or
/// `diffs` scan that reaches this is cut with `truncated` and `resume`, and a commit
/// diff that reaches it is cut as one over its line limit is.
pub const SCAN_MAX_DIFF_LINES: usize = 2_000_000;

/// The lines a line diff of this change compares: for a modified text, those between
/// the common start and the common end of the two sides. Added, deleted and retyped
/// paths are not diffed.
fn diff_work(status: ChangeStatus, old: &[&[u8]], new: &[&[u8]]) -> usize {
    if status != ChangeStatus::Modified {
        return 0;
    }
    let prefix = old.iter().zip(new).take_while(|(a, b)| a == b).count();
    let suffix = old[prefix..]
        .iter()
        .rev()
        .zip(new[prefix..].iter().rev())
        .take_while(|(a, b)| a == b)
        .count();
    old.len() + new.len() - 2 * (prefix + suffix)
}

/// The lines of a content, without their terminators. `a\nb` and `a\nb\n` are both two
/// lines; empty content has none.
pub(crate) fn split_lines(bytes: &[u8]) -> Vec<&[u8]> {
    if bytes.is_empty() {
        return Vec::new();
    }
    let mut lines: Vec<&[u8]> = bytes.split(|b| *b == b'\n').collect();
    if bytes.ends_with(b"\n") {
        lines.pop();
    }
    lines
}

fn ends_without_newline(bytes: &[u8]) -> bool {
    !bytes.is_empty() && !bytes.ends_with(b"\n")
}

/// `start,count` as a hunk header writes it: the count is left out when it is 1, and an
/// empty range names the line before it.
fn hunk_range(start: usize, count: usize) -> String {
    match count {
        0 => format!("{start},0"),
        1 => format!("{}", start + 1),
        _ => format!("{},{count}", start + 1),
    }
}

/// Appends the `@@` hunks of a line diff, with context, to `out`.
fn write_hunks(out: &mut String, old: &[u8], new: &[u8], hunks: &[LineHunk]) {
    const NO_NEWLINE: &str = "\\ No newline at end of file\n";
    let (old_lines, new_lines) = (split_lines(old), split_lines(new));
    let old_open = ends_without_newline(old);
    let new_open = ends_without_newline(new);
    let push = |out: &mut String, sign: char, line: &[u8], open_end: bool| {
        out.push(sign);
        out.push_str(&String::from_utf8_lossy(line));
        out.push('\n');
        if open_end {
            out.push_str(NO_NEWLINE);
        }
    };
    // 0-based, half-open ranges on both sides.
    let span = |h: &LineHunk| {
        let old_begin = (h.old_start as usize)
            .saturating_sub(1)
            .min(old_lines.len());
        let new_begin = (h.new_start as usize)
            .saturating_sub(1)
            .min(new_lines.len());
        (
            old_begin,
            (old_begin + h.old_lines as usize).min(old_lines.len()),
            new_begin,
            (new_begin + h.new_lines as usize).min(new_lines.len()),
        )
    };
    let mut index = 0;
    while index < hunks.len() {
        // Changes whose context would touch or overlap share one hunk.
        let mut last = index;
        while last + 1 < hunks.len()
            && span(&hunks[last + 1]).0 <= span(&hunks[last]).1 + 2 * CONTEXT_LINES
        {
            last += 1;
        }
        let (first_old, _, first_new, _) = span(&hunks[index]);
        let (_, last_old_end, _, last_new_end) = span(&hunks[last]);
        let lead = first_old.min(CONTEXT_LINES);
        let old_from = first_old - lead;
        let new_from = first_new.saturating_sub(lead);
        let old_to = (last_old_end + CONTEXT_LINES).min(old_lines.len());
        let new_to = (last_new_end + (old_to - last_old_end)).min(new_lines.len());
        out.push_str(&format!(
            "@@ -{} +{} @@\n",
            hunk_range(old_from, old_to - old_from),
            hunk_range(new_from, new_to - new_from)
        ));
        let mut cursor = old_from;
        for hunk in &hunks[index..=last] {
            let (old_begin, old_end, new_begin, new_end) = span(hunk);
            for (i, line) in old_lines.iter().enumerate().take(old_begin).skip(cursor) {
                push(out, ' ', line, old_open && i + 1 == old_lines.len());
            }
            for (i, line) in old_lines.iter().enumerate().take(old_end).skip(old_begin) {
                push(out, '-', line, old_open && i + 1 == old_lines.len());
            }
            for (i, line) in new_lines.iter().enumerate().take(new_end).skip(new_begin) {
                push(out, '+', line, new_open && i + 1 == new_lines.len());
            }
            cursor = old_end;
        }
        for (i, line) in old_lines.iter().enumerate().take(old_to).skip(cursor) {
            push(out, ' ', line, old_open && i + 1 == old_lines.len());
        }
        index = last + 1;
    }
}

fn short(oid: Option<&Oid>) -> String {
    match oid {
        Some(oid) => oid.to_hex()[..7].to_string(),
        None => "0000000".to_string(),
    }
}

/// Appends the diff of one changed path in git's layout: the `diff --git` line, the
/// mode lines, the `index` line, then the hunks or a line saying why there are none.
fn write_file_diff(out: &mut String, change: &Change, old: &Content, new: &Content) {
    let path = &change.path;
    out.push_str(&format!("diff --git a/{path} b/{path}\n"));
    match (change.old_mode, change.new_mode) {
        (None, Some(mode)) => out.push_str(&format!("new file mode {mode:o}\n")),
        (Some(mode), None) => out.push_str(&format!("deleted file mode {mode:o}\n")),
        (Some(a), Some(b)) if a != b => {
            out.push_str(&format!("old mode {a:o}\nnew mode {b:o}\n"));
        }
        _ => {}
    }
    if change.old == change.new {
        // Only the mode changed.
        return;
    }
    let same_mode = match (change.old_mode, change.new_mode) {
        (Some(a), Some(b)) if a == b => format!(" {a:o}"),
        _ => String::new(),
    };
    out.push_str(&format!(
        "index {}..{}{same_mode}\n",
        short(change.old.as_ref()),
        short(change.new.as_ref())
    ));
    let old_name = match change.old {
        Some(_) => format!("a/{path}"),
        None => "/dev/null".to_string(),
    };
    let new_name = match change.new {
        Some(_) => format!("b/{path}"),
        None => "/dev/null".to_string(),
    };
    let (Some(old_text), Some(new_text)) = (old.text(), new.text()) else {
        let why = old.opaque().or(new.opaque());
        out.push_str(&match why {
            Some(Opaque::Binary) | None => {
                format!("Binary files {old_name} and {new_name} differ\n")
            }
            Some(Opaque::Oversize) => format!(
                "Files {old_name} and {new_name} differ (not shown: larger than max_text_bytes)\n"
            ),
            Some(Opaque::Missing) => format!(
                "Files {old_name} and {new_name} differ (not shown: content missing from the mirror)\n"
            ),
        });
        return;
    };
    let hunks = line_hunks(change.status, old_text, new_text);
    if hunks.is_empty() {
        return;
    }
    out.push_str(&format!("--- {old_name}\n+++ {new_name}\n"));
    write_hunks(out, old_text, new_text, &hunks);
}

/// See [`crate::history::diff_text_limited`].
pub(crate) fn diff_text_limited(
    view: &RepoView,
    oid: &Oid,
    path: Option<&str>,
    max_lines: usize,
) -> Result<(String, bool)> {
    let spec = path.map(PathSpec::new);
    let mut contents = Contents::new(&view.mirror, max_text_bytes(&view.conn)?);
    let mut out = String::new();
    let mut lines = 0;
    let mut diffed = 0usize;
    for change in view.mirror.changes(oid)? {
        if spec
            .as_ref()
            .is_some_and(|spec| !spec.matches(&change.path))
        {
            continue;
        }
        if diffed >= SCAN_MAX_DIFF_LINES {
            return Ok((out, true));
        }
        let from = out.len();
        if change.status == ChangeStatus::TypeChanged {
            // As git shows it: the old entry is deleted, then the new one is added.
            let gone = Change {
                status: ChangeStatus::Deleted,
                new: None,
                new_mode: None,
                ..change.clone()
            };
            let born = Change {
                status: ChangeStatus::Added,
                old: None,
                old_mode: None,
                ..change.clone()
            };
            let old = contents.get(change.old.as_ref())?;
            let new = contents.get(change.new.as_ref())?;
            write_file_diff(&mut out, &gone, &old, &Content::Absent);
            write_file_diff(&mut out, &born, &Content::Absent, &new);
        } else {
            let (old, new) = contents.sides(&change)?;
            if let (Some(old_text), Some(new_text)) = (old.text(), new.text()) {
                diffed += diff_work(
                    change.status,
                    &split_lines(old_text),
                    &split_lines(new_text),
                );
            }
            write_file_diff(&mut out, &change, &old, &new);
        }
        let added = out[from..].bytes().filter(|b| *b == b'\n').count();
        if lines + added > max_lines {
            // Keep whole lines up to the limit.
            let keep = max_lines - lines;
            let cut = match keep {
                0 => from,
                _ => out[from..]
                    .match_indices('\n')
                    .nth(keep - 1)
                    .map_or(out.len(), |(at, _)| from + at + 1),
            };
            out.truncate(cut);
            return Ok((out, true));
        }
        lines += added;
    }
    Ok((out, false))
}

// ---------------------------------------------------------------------------
// Pickaxe
// ---------------------------------------------------------------------------

/// Changed paths one scan may read both contents of.
pub const SCAN_MAX_CHANGES: usize = 5_000;
/// Bytes of file content one scan may read from the mirror.
pub const SCAN_MAX_BYTES: u64 = 256 * 1024 * 1024;
/// A commit whose diff matched.
pub(crate) struct DiffMatch {
    pub row: CommitRow,
    /// Every matching line, each as the diff shows it: `+` or `-`, then the line. The
    /// scan that finds them is bounded by [`SCAN_MAX_CHANGES`], [`SCAN_MAX_BYTES`] and
    /// [`SCAN_MAX_DIFF_LINES`].
    pub lines: Vec<String>,
    /// How many added or removed lines matched.
    pub count: u64,
}

fn change_status(status: &str) -> ChangeStatus {
    match status {
        "A" => ChangeStatus::Added,
        "D" => ChangeStatus::Deleted,
        "T" => ChangeStatus::TypeChanged,
        _ => ChangeStatus::Modified,
    }
}

/// Finds the commits of `range` whose diff against the first parent adds or removes
/// lines that satisfy `regexes`: every expression matches some changed line of the
/// commit (one expression for a literal or a regex; one per word in `words` mode).
///
/// Commits are visited in contract order and the scan stops after `stop_after`
/// matches, or when it has examined [`SCAN_MAX_CHANGES`] changed paths, read
/// [`SCAN_MAX_BYTES`] or diffed [`SCAN_MAX_DIFF_LINES`]. In that case `truncated` is
/// set and `resume` names the commit the scan was at.
///
/// `whole_text_first` lets a content pair be skipped when no expression matches either
/// content as a whole. It is only sound for expressions without anchors, so the caller
/// sets it for literals and words and not for a regex.
pub(crate) fn scan_diffs(
    view: &RepoView,
    head: &Head,
    range: &Range,
    filter: &Filter,
    regexes: &[Regex],
    stop_after: Option<usize>,
    whole_text_first: bool,
) -> Result<Scan<DiffMatch>> {
    let conn = &view.conn;
    let mut contents = Contents::new(&view.mirror, max_text_bytes(conn)?);
    let mut scan = Scan {
        items: Vec::new(),
        truncated: false,
        resume: None,
    };
    if stop_after == Some(0) {
        return Ok(scan);
    }
    let mut examined = 0usize;
    let mut diffed = 0usize;
    walk(view, head, range, &mut |row| {
        if !filter.accepts_author(row) || !filter.accepts_symbol(row) {
            return Ok(true);
        }
        let changes: Vec<ChangeRow> = changes_of(conn, row.id, filter.path.as_ref())?
            .into_iter()
            // No line counts: binary or oversize. No lines: a mode change, an empty file.
            .filter(|c| c.added.unwrap_or(0) + c.deleted.unwrap_or(0) > 0)
            .collect();
        let mut satisfied = vec![false; regexes.len()];
        let mut lines: Vec<String> = Vec::new();
        let mut count = 0u64;
        for change in &changes {
            if examined >= SCAN_MAX_CHANGES
                || contents.bytes_read >= SCAN_MAX_BYTES
                || diffed >= SCAN_MAX_DIFF_LINES
            {
                scan.truncated = true;
                scan.resume = Some(row.oid);
                return Ok(false);
            }
            examined += 1;
            let old = contents.get(change.old.as_ref())?;
            let new = contents.get(change.new.as_ref())?;
            let (Some(old_text), Some(new_text)) = (old.text(), new.text()) else {
                continue;
            };
            if whole_text_first {
                let (old_str, new_str) = (
                    String::from_utf8_lossy(old_text),
                    String::from_utf8_lossy(new_text),
                );
                if !regexes
                    .iter()
                    .any(|re| re.is_match(&old_str) || re.is_match(&new_str))
                {
                    continue;
                }
            }
            let (old_lines, new_lines) = (split_lines(old_text), split_lines(new_text));
            let status = change_status(&change.status);
            diffed += diff_work(status, &old_lines, &new_lines);
            for hunk in line_hunks(status, old_text, new_text) {
                let removed = old_lines
                    .iter()
                    .skip((hunk.old_start as usize).saturating_sub(1))
                    .take(hunk.old_lines as usize)
                    .map(|line| ('-', line));
                let added = new_lines
                    .iter()
                    .skip((hunk.new_start as usize).saturating_sub(1))
                    .take(hunk.new_lines as usize)
                    .map(|line| ('+', line));
                for (sign, line) in removed.chain(added) {
                    let text = String::from_utf8_lossy(line);
                    let mut any = false;
                    for (i, re) in regexes.iter().enumerate() {
                        if re.is_match(&text) {
                            satisfied[i] = true;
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
        if count > 0 && satisfied.iter().all(|s| *s) {
            scan.items.push(DiffMatch {
                row: row.clone(),
                lines,
                count,
            });
        }
        Ok(stop_after.is_none_or(|limit| scan.items.len() < limit))
    })?;
    Ok(scan)
}

/// See [`crate::history::pickaxe_scan`].
pub(crate) fn pickaxe_scan(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    after: Option<&Oid>,
) -> Result<Scan<Commit>> {
    let mut scan = pickaxe_scan_in(view, head, query, Range::of(query).after(after))?;
    // Passing the commit as `until` only continues a first-parent scan.
    if !query.first_parent {
        scan.resume = None;
    }
    Ok(scan)
}

/// See [`crate::history::pickaxe_scan_from`].
pub(crate) fn pickaxe_scan_from(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    from: &ScanFrom,
) -> Result<Scan<Commit>> {
    let range = match from {
        ScanFrom::Start => Range::of(query),
        ScanFrom::After(after) => Range::of(query).after(Some(after)),
        ScanFrom::At(at) => Range::of(query).at(Some(at)),
    };
    pickaxe_scan_in(view, head, query, range)
}

/// The pickaxe scan over `range`. `resume` is the commit a cut scan stopped at, in
/// either order.
fn pickaxe_scan_in(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    range: Range,
) -> Result<Scan<Commit>> {
    let pattern = query
        .pattern
        .as_ref()
        .ok_or_else(|| Error::invalid("query", "pickaxe needs a query"))?;
    let regexes = pattern.regexes()?;
    let filter = Filter::build(
        view,
        head,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        false,
    )?;
    let found = scan_diffs(
        view,
        head,
        &range,
        &filter,
        &regexes,
        Some(query.limit),
        pattern.mode != crate::text::SearchMode::Regex,
    )?;
    let mut items = Vec::with_capacity(found.items.len());
    for hit in &found.items {
        items.push(to_commit(view, &hit.row, query.detailed)?);
    }
    Ok(Scan {
        items,
        // Reaching the limit is not a truncation: the caller asked for no more.
        truncated: found.truncated,
        resume: found.resume,
    })
}

// ---------------------------------------------------------------------------
// Blame
// ---------------------------------------------------------------------------

type BlameKey = (PathBuf, Oid, String, Option<Lines>);
type BlameEntry = (BlameKey, Arc<Vec<BlameHunk>>);

/// Blame answers kept in this process. A blame is a function of the commit, the path
/// and the span alone, so an entry never goes stale; the index holds none of it.
static BLAME_CACHE: Mutex<VecDeque<BlameEntry>> = Mutex::new(VecDeque::new());
const BLAME_CACHE_ENTRIES: usize = 32;

fn cached_blame(
    view: &RepoView,
    commit: &Oid,
    path: &str,
    lines: Option<Lines>,
) -> Result<Arc<Vec<BlameHunk>>> {
    let key: BlameKey = (
        view.mirror.path().to_path_buf(),
        *commit,
        path.to_string(),
        lines,
    );
    if let Ok(cache) = BLAME_CACHE.lock()
        && let Some((_, hunks)) = cache.iter().find(|(k, _)| *k == key)
    {
        return Ok(hunks.clone());
    }
    let hunks = Arc::new(view.mirror.blame(commit, path, lines)?);
    if let Ok(mut cache) = BLAME_CACHE.lock() {
        if cache.len() >= BLAME_CACHE_ENTRIES {
            cache.pop_front();
        }
        cache.push_back((key, hunks.clone()));
    }
    Ok(hunks)
}

/// See [`crate::history::blame`].
pub(crate) fn blame(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Vec<BlameSpan>> {
    let path = query
        .path
        .as_deref()
        .ok_or_else(|| Error::invalid("path", "blame needs the path of one file"))?;
    let revision = query.until.unwrap_or(head.commit);
    let hunks = cached_blame(view, &revision, path, query.lines)?;
    let mut commits: HashMap<Oid, Commit> = HashMap::new();
    let mut out = Vec::new();
    for hunk in hunks.iter().take(query.limit) {
        let found = match commits.get(&hunk.commit) {
            Some(found) => found.clone(),
            None => {
                let found = commit(view, &hunk.commit, query.detailed)?;
                commits.insert(hunk.commit, found.clone());
                found
            }
        };
        out.push(BlameSpan {
            lines: hunk.lines,
            commit: found,
            cut: hunk.cut.then_some(true),
        });
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::diff_lines;

    fn unified(old: &str, new: &str) -> String {
        let mut out = String::new();
        write_hunks(
            &mut out,
            old.as_bytes(),
            new.as_bytes(),
            &diff_lines(old.as_bytes(), new.as_bytes()),
        );
        out
    }

    #[test]
    fn lines_split_without_terminators() {
        assert_eq!(split_lines(b""), Vec::<&[u8]>::new());
        assert_eq!(split_lines(b"a"), [b"a"]);
        assert_eq!(split_lines(b"a\n"), [b"a"]);
        assert_eq!(split_lines(b"a\nb"), [b"a", b"b"]);
        assert_eq!(split_lines(b"\n\n"), [b"", b""]);
        assert_eq!(split_lines(b"a\r\n"), [&b"a\r"[..]]);
    }

    #[test]
    fn one_changed_line_with_context() {
        let old = "1\n2\n3\n4\n5\n6\n7\n8\n9\n";
        let new = "1\n2\n3\n4\nfive\n6\n7\n8\n9\n";
        assert_eq!(
            unified(old, new),
            "@@ -2,7 +2,7 @@\n 2\n 3\n 4\n-5\n+five\n 6\n 7\n 8\n"
        );
    }

    #[test]
    fn near_changes_share_a_hunk_and_far_ones_do_not() {
        let old: String = (1..=30).map(|n| format!("{n}\n")).collect();
        let near = old
            .replace("\n5\n", "\nfive\n")
            .replace("\n9\n", "\nnine\n");
        assert_eq!(
            unified(&old, &near),
            "@@ -2,11 +2,11 @@\n 2\n 3\n 4\n-5\n+five\n 6\n 7\n 8\n-9\n+nine\n 10\n 11\n 12\n"
        );
        let far = old
            .replace("\n5\n", "\nfive\n")
            .replace("\n20\n", "\ntwenty\n");
        assert_eq!(
            unified(&old, &far),
            "@@ -2,7 +2,7 @@\n 2\n 3\n 4\n-5\n+five\n 6\n 7\n 8\n\
             @@ -17,7 +17,7 @@\n 17\n 18\n 19\n-20\n+twenty\n 21\n 22\n 23\n"
        );
    }

    #[test]
    fn insertions_deletions_and_file_edges() {
        // At the very start and the very end.
        assert_eq!(
            unified("a\nb\n", "new\na\nb\n"),
            "@@ -1,2 +1,3 @@\n+new\n a\n b\n"
        );
        assert_eq!(
            unified("a\nb\n", "a\nb\nnew\n"),
            "@@ -1,2 +1,3 @@\n a\n b\n+new\n"
        );
        assert_eq!(
            unified("a\nb\nc\n", "a\nc\n"),
            "@@ -1,3 +1,2 @@\n a\n-b\n c\n"
        );
        // A whole file, as an added or a deleted path is shown.
        let mut out = String::new();
        write_hunks(
            &mut out,
            b"",
            b"a\nb\n",
            &line_hunks(ChangeStatus::Added, b"", b"a\nb\n"),
        );
        assert_eq!(out, "@@ -0,0 +1,2 @@\n+a\n+b\n");
        let mut out = String::new();
        write_hunks(
            &mut out,
            b"only\n",
            b"",
            &line_hunks(ChangeStatus::Deleted, b"only\n", b""),
        );
        assert_eq!(out, "@@ -1 +0,0 @@\n-only\n");
        assert_eq!(unified("same\n", "same\n"), "");
    }

    #[test]
    fn a_missing_final_newline_is_marked() {
        assert_eq!(
            unified("a\nb", "a\nb\n"),
            "@@ -1,2 +1,2 @@\n a\n-b\n\\ No newline at end of file\n+b\n"
        );
        assert_eq!(
            unified("a\nb\n", "a\nc"),
            "@@ -1,2 +1,2 @@\n a\n-b\n+c\n\\ No newline at end of file\n"
        );
        assert_eq!(
            unified("a\nb\nc", "A\nb\nc"),
            "@@ -1,3 +1,3 @@\n-a\n+A\n b\n c\n\\ No newline at end of file\n"
        );
    }

    #[test]
    fn bytes_that_are_not_utf8_do_not_panic() {
        let mut out = String::new();
        let (old, new) = (&b"caf\xe9\nx\n"[..], &b"caf\xe9!\nx\n"[..]);
        write_hunks(&mut out, old, new, &diff_lines(old, new));
        assert!(out.contains("-caf\u{fffd}\n+caf\u{fffd}!\n"), "{out}");
        // Hunks that point outside the content are clipped.
        let mut out = String::new();
        write_hunks(
            &mut out,
            b"a\n",
            b"b\n",
            &[LineHunk {
                old_start: 9,
                old_lines: 9,
                new_start: 0,
                new_lines: 9,
            }],
        );
        assert!(out.starts_with("@@ "), "{out}");
    }

    #[test]
    fn hunk_ranges() {
        assert_eq!(hunk_range(0, 0), "0,0");
        assert_eq!(hunk_range(4, 0), "4,0");
        assert_eq!(hunk_range(4, 1), "5");
        assert_eq!(hunk_range(4, 3), "5,3");
    }

    /// Lines drawn from `a` to `d`, the same for the same seed.
    fn few_valued_lines(lines: u64, seed: u64) -> String {
        let mut state = seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) | 1;
        (0..lines)
            .map(|_| {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                ["a\n", "b\n", "c\n", "d\n"][(state % 4) as usize]
            })
            .collect()
    }

    /// GC-3: two 1 M-line files of `a` to `d` took seconds of histogram diff each, and
    /// the byte caps let a scan diff dozens of them. The middle of such a pair is now
    /// one stretch replaced whole, found in linear time.
    #[test]
    fn a_pathological_line_diff_is_one_replaced_stretch() {
        let (old, new) = (
            format!("head\n{}tail\n", few_valued_lines(1_000_000, 1)),
            format!("head\n{}tail\n", few_valued_lines(1_000_000, 2)),
        );
        // The work is shown by the answer, not timed (audit P1, T-2): a histogram diff
        // of two runs of `a` to `d` finds hundreds of thousands of small stretches, so
        // one stretch replaced whole is the answer of the path that does not diff.
        let hunks = diff_lines(old.as_bytes(), new.as_bytes());
        let [hunk] = hunks[..] else {
            panic!("{} hunks", hunks.len())
        };
        // The common first and last lines are left out of it.
        assert_eq!((hunk.old_start, hunk.new_start), (2, 2));
        assert!(hunk.old_lines <= 1_000_000 && hunk.old_lines > 999_000);
        assert!(hunk.new_lines <= 1_000_000 && hunk.new_lines > 999_000);
        // A large file with a small change is still diffed line by line.
        let big: String = (0..300_000).map(|n| format!("{n}\n")).collect();
        let changed = big.replace("\n150000\n", "\nchanged\n");
        assert_eq!(
            diff_lines(big.as_bytes(), changed.as_bytes()),
            [LineHunk {
                old_start: 150_001,
                old_lines: 1,
                new_start: 150_001,
                new_lines: 1,
            }]
        );
    }

    #[test]
    fn diff_work_counts_the_lines_between_the_common_ends() {
        let lines = |s: &'static str| split_lines(s.as_bytes());
        let modified = ChangeStatus::Modified;
        assert_eq!(
            diff_work(modified, &lines("a\nb\nc\n"), &lines("a\nx\ny\nc\n")),
            3
        );
        assert_eq!(diff_work(modified, &lines("a\n"), &lines("a\n")), 0);
        assert_eq!(diff_work(modified, &lines("a\na\n"), &lines("a\n")), 1);
        assert_eq!(diff_work(ChangeStatus::Added, &lines(""), &lines("a\n")), 0);
    }

    /// GC-3: a `diffs` scan over pathological pairs stops at the diff budget, with
    /// `truncated` and the commit to resume at, instead of spending minutes.
    #[test]
    fn a_scan_stops_at_the_diff_budget() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};

        const ID: &str = "example.test/acme/slowdiff";
        const LINES: u64 = 400_000;
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("up"));
        let mut commits = Vec::new();
        for seed in 0..4 {
            repo.write("data.txt", few_valued_lines(LINES, seed));
            commits.push(repo.commit(&format!("c{seed}")));
        }
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head().clone();
        let started = std::time::Instant::now();
        let query = HistoryQuery {
            pattern: Some(crate::text::Pattern {
                query: "zz+q".into(),
                mode: crate::text::SearchMode::Regex,
                case_sensitive: true,
            }),
            first_parent: true,
            limit: 100,
            ..Default::default()
        };
        let scan = pickaxe_scan(&view, &head, &query, None).unwrap();
        // Each rewrite is about 2 * LINES lines to diff; three of them pass the budget.
        assert!(3 * 2 * LINES as usize > SCAN_MAX_DIFF_LINES);
        assert!(scan.items.is_empty());
        assert!(scan.truncated);
        assert_eq!(scan.resume, Some(commits[0]));
        assert!(started.elapsed() < std::time::Duration::from_secs(60));
    }

    /// A scan can begin at the start of its range, after a commit or at a commit, in
    /// both orders. (A scan that is cut and continued is in `tests/tool_history.rs`,
    /// which needs thousands of files for it.)
    #[test]
    fn a_pickaxe_scan_begins_where_it_is_told_to() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};
        use crate::text::{Pattern, SearchMode};

        const ID: &str = "example.test/acme/scan";
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "token 0\n");
        let c0 = repo.commit("c0");
        repo.write("a.txt", "token 1\n");
        let c1 = repo.commit("c1");
        repo.branch("side").checkout("side");
        repo.write("s.txt", "token s\n");
        let s1 = repo.commit("s1");
        repo.checkout("main");
        repo.write("b.txt", "nothing here\n");
        let c2 = repo.commit("c2");
        let merge = repo.merge("side", "merge");
        repo.write("a.txt", "token 3\n");
        let c3 = repo.commit("c3");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head().clone();
        let query = |first_parent: bool| HistoryQuery {
            pattern: Some(Pattern {
                query: "token".into(),
                mode: SearchMode::Literal,
                case_sensitive: true,
            }),
            first_parent,
            limit: 100,
            ..Default::default()
        };
        let found = |first_parent: bool, from: ScanFrom| -> Vec<Oid> {
            let scan = pickaxe_scan_from(&view, &head, &query(first_parent), &from).unwrap();
            assert!(!scan.truncated && scan.resume.is_none());
            scan.items.iter().map(|c| c.loc.commit).collect()
        };

        // On the chain: the merge is what brought the branch's line in.
        assert_eq!(found(true, ScanFrom::Start), [c3, merge, c1, c0]);
        assert_eq!(found(true, ScanFrom::After(merge)), [c1, c0]);
        assert_eq!(found(true, ScanFrom::At(merge)), [merge, c1, c0]);
        assert_eq!(found(true, ScanFrom::At(c3)), [c3, merge, c1, c0]);
        assert_eq!(found(true, ScanFrom::At(c0)), [c0]);
        assert_eq!(found(true, ScanFrom::After(c0)), Vec::<Oid>::new());
        // A commit that does not match is still a place to begin.
        assert_eq!(found(true, ScanFrom::At(c2)), [c1, c0]);
        assert_eq!(found(true, ScanFrom::After(c2)), [c1, c0]);
        // Off the chain: every non-merge commit, newest first.
        assert_eq!(found(false, ScanFrom::Start), [c3, s1, c1, c0]);
        assert_eq!(found(false, ScanFrom::At(s1)), [s1, c1, c0]);
        assert_eq!(found(false, ScanFrom::After(s1)), [c1, c0]);
        assert_eq!(found(false, ScanFrom::At(c2)), [s1, c1, c0]);
        assert_eq!(found(false, ScanFrom::At(c0)), [c0]);

        // The functions that were there before answer the same.
        for first_parent in [true, false] {
            let q = query(first_parent);
            let all: Vec<Oid> = pickaxe_scan(&view, &head, &q, None)
                .unwrap()
                .items
                .iter()
                .map(|c| c.loc.commit)
                .collect();
            assert_eq!(all, found(first_parent, ScanFrom::Start));
            let after: Vec<Oid> = pickaxe_scan(&view, &head, &q, Some(&c1))
                .unwrap()
                .items
                .iter()
                .map(|c| c.loc.commit)
                .collect();
            assert_eq!(after, found(first_parent, ScanFrom::After(c1)));
            assert_eq!(after, [c0]);
        }

        // A commit outside the range is not a place in it.
        let ranged = HistoryQuery {
            since: Some(c1),
            ..query(true)
        };
        for from in [ScanFrom::At(c0), ScanFrom::After(c0), ScanFrom::At(s1)] {
            let err = pickaxe_scan_from(&view, &head, &ranged, &from).unwrap_err();
            assert_eq!(err.code(), "cursor_expired", "{from:?}");
        }
        let merges_are_skipped =
            pickaxe_scan_from(&view, &head, &query(false), &ScanFrom::At(merge));
        assert_eq!(merges_are_skipped.unwrap_err().code(), "cursor_expired");
    }
}
