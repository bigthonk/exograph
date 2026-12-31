//! The unified diff of a commit against its first parent, as text: the reference's
//! `history::diff::diff_text_limited`, byte for byte. The lines come from git at query
//! time; the index holds only which paths changed.

use exo_diff::LineHunk;
use exo_git::{ChangeStatus, Oid};
use exo_history::delta::{Content, Contents, Opaque, line_hunks};
use exo_history::query::PathSpec;
use exo_history::source::{Change, Source, changes_of_commit};

/// Unchanged lines shown on each side of a change.
const CONTEXT_LINES: usize = 3;

/// The most lines of difference one diff computes (`SCAN_MAX_DIFF_LINES`).
pub const SCAN_MAX_DIFF_LINES: usize = 2_000_000;

/// The most lines of one diff that `read` serves (`DIFF_TEXT_MAX_LINES`).
pub const DIFF_TEXT_MAX_LINES: usize = 200_000;

/// The lines of a content, without their newlines; a last line without one counts.
pub fn split_lines(bytes: &[u8]) -> Vec<&[u8]> {
    let mut lines: Vec<&[u8]> = Vec::new();
    if bytes.is_empty() {
        return lines;
    }
    let mut start = 0usize;
    for (i, b) in bytes.iter().enumerate() {
        if *b == b'\n' {
            lines.push(bytes.get(start..i).unwrap_or(&[]));
            start = i + 1;
        }
    }
    if start < bytes.len() {
        lines.push(bytes.get(start..).unwrap_or(&[]));
    }
    lines
}

fn ends_without_newline(bytes: &[u8]) -> bool {
    match bytes.last() {
        Some(b) => *b != b'\n',
        None => false,
    }
}

/// The work of diffing two contents: the lines between their common start and end.
fn diff_work(status: ChangeStatus, old: &[&[u8]], new: &[&[u8]]) -> usize {
    if status != ChangeStatus::Modified {
        return 0;
    }
    let mut prefix = 0usize;
    while prefix < old.len() && prefix < new.len() && old[prefix] == new[prefix] {
        prefix += 1;
    }
    let mut suffix = 0usize;
    while suffix < old.len() - prefix
        && suffix < new.len() - prefix
        && old[old.len() - 1 - suffix] == new[new.len() - 1 - suffix]
    {
        suffix += 1;
    }
    (old.len() + new.len()).saturating_sub(2 * (prefix + suffix))
}

fn hunk_range(start: usize, count: usize) -> String {
    match count {
        0 => format!("{start},0"),
        1 => format!("{}", start + 1),
        _ => format!("{},{count}", start + 1),
    }
}

fn push_line(out: &mut String, sign: char, line: &[u8], open_end: bool) {
    out.push(sign);
    out.push_str(&String::from_utf8_lossy(line));
    out.push('\n');
    if open_end {
        out.push_str("\\ No newline at end of file\n");
    }
}

/// 0-based, half-open ranges of a hunk on both sides, kept inside the contents.
fn span(h: &LineHunk, old_len: usize, new_len: usize) -> (usize, usize, usize, usize) {
    let old_begin = (h.old_start as usize).saturating_sub(1).min(old_len);
    let new_begin = (h.new_start as usize).saturating_sub(1).min(new_len);
    (
        old_begin,
        old_begin.saturating_add(h.old_lines as usize).min(old_len),
        new_begin,
        new_begin.saturating_add(h.new_lines as usize).min(new_len),
    )
}

fn write_hunks(out: &mut String, old: &[u8], new: &[u8], hunks: &[LineHunk]) {
    let old_lines = split_lines(old);
    let new_lines = split_lines(new);
    let old_open = ends_without_newline(old);
    let new_open = ends_without_newline(new);
    let (ol, nl) = (old_lines.len(), new_lines.len());
    let mut index = 0usize;
    while index < hunks.len() {
        // Changes whose context would touch or overlap share one hunk.
        let mut last = index;
        while last + 1 < hunks.len()
            && span(&hunks[last + 1], ol, nl).0 <= span(&hunks[last], ol, nl).1 + 2 * CONTEXT_LINES
        {
            last += 1;
        }
        let (first_old, _, first_new, _) = span(&hunks[index], ol, nl);
        let (_, last_old_end, _, last_new_end) = span(&hunks[last], ol, nl);
        let lead = first_old.min(CONTEXT_LINES);
        let old_from = first_old - lead;
        let new_from = first_new.saturating_sub(lead);
        let old_to = (last_old_end + CONTEXT_LINES).min(ol);
        let new_to = (last_new_end + (old_to - last_old_end)).min(nl);
        out.push_str(&format!(
            "@@ -{} +{} @@\n",
            hunk_range(old_from, old_to - old_from),
            hunk_range(new_from, new_to.saturating_sub(new_from))
        ));
        let mut cursor = old_from;
        for at in index..=last {
            let (old_begin, old_end, new_begin, new_end) = span(&hunks[at], ol, nl);
            for i in cursor..old_begin {
                push_line(out, ' ', old_lines[i], old_open && i + 1 == ol);
            }
            for i in old_begin..old_end {
                push_line(out, '-', old_lines[i], old_open && i + 1 == ol);
            }
            for i in new_begin..new_end {
                push_line(out, '+', new_lines[i], new_open && i + 1 == nl);
            }
            cursor = old_end;
        }
        for i in cursor..old_to {
            push_line(out, ' ', old_lines[i], old_open && i + 1 == ol);
        }
        index = last + 1;
    }
}

fn short(oid: Option<&Oid>) -> String {
    match oid {
        Some(oid) => {
            let hex = oid.to_hex();
            match hex.get(..7) {
                Some(head) => head.to_string(),
                None => hex,
            }
        }
        None => "0000000".to_string(),
    }
}

fn opaque_of(content: Content) -> Option<Opaque> {
    match content {
        Content::Opaque(why) => Some(why),
        _ => None,
    }
}

fn write_file_diff(
    out: &mut String,
    change: &Change,
    contents: &Contents,
    old: Content,
    new: Content,
) {
    let path = &change.path;
    out.push_str(&format!("diff --git a/{path} b/{path}\n"));
    match (change.old_mode, change.new_mode) {
        (None, Some(mode)) => out.push_str(&format!("new file mode {mode:o}\n")),
        (Some(mode), None) => out.push_str(&format!("deleted file mode {mode:o}\n")),
        (Some(a), Some(b)) => {
            if a != b {
                out.push_str(&format!("old mode {a:o}\nnew mode {b:o}\n"));
            }
        }
        (None, None) => {}
    }
    if change.old == change.new {
        // Only the mode changed.
        return;
    }
    let same_mode = match (change.old_mode, change.new_mode) {
        (Some(a), Some(b)) => {
            if a == b {
                format!(" {a:o}")
            } else {
                String::new()
            }
        }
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
    let (old_text, new_text) = match (contents.text(old), contents.text(new)) {
        (Some(old_text), Some(new_text)) => (old_text, new_text),
        _ => {
            let why = match opaque_of(old) {
                Some(why) => Some(why),
                None => opaque_of(new),
            };
            match why {
                Some(Opaque::Binary) | None => {
                    out.push_str(&format!("Binary files {old_name} and {new_name} differ\n"));
                }
                Some(Opaque::Oversize) => out.push_str(&format!(
                    "Files {old_name} and {new_name} differ (not shown: larger than max_text_bytes)\n"
                )),
                Some(Opaque::Missing) => out.push_str(&format!(
                    "Files {old_name} and {new_name} differ (not shown: content missing from the mirror)\n"
                )),
            }
            return;
        }
    };
    let hunks = line_hunks(change.status, old_text, new_text);
    if hunks.is_empty() {
        return;
    }
    out.push_str(&format!("--- {old_name}\n+++ {new_name}\n"));
    write_hunks(out, old_text, new_text, &hunks);
}

fn count_newlines(text: &str) -> usize {
    let mut n = 0usize;
    for b in text.bytes() {
        if b == b'\n' {
            n += 1;
        }
    }
    n
}

/// The byte just past the `n`th newline of `text` (from 1); the end when there are
/// fewer.
fn after_newline(text: &str, n: usize) -> usize {
    let mut seen = 0usize;
    for (i, b) in text.bytes().enumerate() {
        if b == b'\n' {
            seen += 1;
            if seen == n {
                return i + 1;
            }
        }
    }
    text.len()
}

/// The unified diff of `commit` against its first parent (a root commit against the
/// empty tree), only for the paths `path` matches when it is given. At most
/// `max_lines` lines; the flag says the diff was cut there (or at the cap on work).
pub fn diff_text_limited<S: Source>(
    source: &mut S,
    commit: &Oid,
    path: Option<&str>,
    max_text_bytes: u64,
    max_lines: usize,
) -> exo_history::Result<(String, bool)> {
    let spec = match path {
        Some(path) => Some(PathSpec::new(path)),
        None => None,
    };
    let info = source.commit(commit)?;
    let changes = changes_of_commit(source, &info)?;
    let mut contents = Contents::new(max_text_bytes);
    let mut out = String::new();
    let mut lines = 0usize;
    let mut diffed = 0usize;
    for change in &changes {
        if let Some(spec) = &spec {
            if !spec.matches(&change.path) {
                continue;
            }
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
            let (old, new) = contents.sides(source, change)?;
            write_file_diff(&mut out, &gone, &contents, old, Content::Absent);
            write_file_diff(&mut out, &born, &contents, Content::Absent, new);
        } else {
            let (old, new) = contents.sides(source, change)?;
            if let (Some(old_text), Some(new_text)) = (contents.text(old), contents.text(new)) {
                diffed = diffed.saturating_add(diff_work(
                    change.status,
                    &split_lines(old_text),
                    &split_lines(new_text),
                ));
            }
            write_file_diff(&mut out, change, &contents, old, new);
        }
        let added = count_newlines(out.get(from..).unwrap_or(""));
        if lines.saturating_add(added) > max_lines {
            // Keep whole lines up to the limit.
            let keep = max_lines - lines;
            let cut = if keep == 0 {
                from
            } else {
                from + after_newline(out.get(from..).unwrap_or(""), keep)
            };
            out.truncate(cut);
            return Ok((out, true));
        }
        lines += added;
    }
    Ok((out, false))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hunk(old_start: u32, old_lines: u32, new_start: u32, new_lines: u32) -> LineHunk {
        LineHunk {
            old_start,
            old_lines,
            new_start,
            new_lines,
        }
    }

    #[test]
    fn lines_split_as_git_counts_them() {
        assert!(split_lines(b"").is_empty());
        assert_eq!(split_lines(b"a\nb\n"), [b"a".as_slice(), b"b"]);
        assert_eq!(split_lines(b"a\nb"), [b"a".as_slice(), b"b"]);
        assert_eq!(split_lines(b"\n\n"), [b"".as_slice(), b""]);
    }

    #[test]
    fn a_hunk_carries_three_lines_of_context_and_says_a_missing_newline() {
        let old = b"1\n2\n3\n4\n5\n6\n7\n8\n9\n";
        let new = b"1\n2\n3\n4\nfive\n6\n7\n8\n9";
        let mut out = String::new();
        write_hunks(&mut out, old, new, &[hunk(5, 1, 5, 1), hunk(9, 1, 9, 1)]);
        assert_eq!(
            out,
            "@@ -2,8 +2,8 @@\n 2\n 3\n 4\n-5\n+five\n 6\n 7\n 8\n-9\n+9\n\\ No newline at end of file\n"
        );
    }

    #[test]
    fn far_changes_get_their_own_hunks_and_ranges_read_as_gits() {
        let mut old = String::new();
        let mut new = String::new();
        for i in 1..=30 {
            old.push_str(&format!("{i}\n"));
            if i == 2 {
                new.push_str("two\n");
            } else if i != 20 {
                new.push_str(&format!("{i}\n"));
            }
        }
        let mut out = String::new();
        write_hunks(
            &mut out,
            old.as_bytes(),
            new.as_bytes(),
            &[hunk(2, 1, 2, 1), hunk(20, 1, 20, 0)],
        );
        assert!(
            out.starts_with("@@ -1,5 +1,5 @@\n 1\n-2\n+two\n 3\n 4\n 5\n@@ -17,7 +17,6 @@\n 17\n"),
            "{out}"
        );
        assert_eq!(hunk_range(0, 0), "0,0");
        assert_eq!(hunk_range(4, 1), "5");
        // A new file: no old lines.
        let mut added = String::new();
        write_hunks(&mut added, b"", b"x\ny\n", &[hunk(1, 0, 1, 2)]);
        assert_eq!(added, "@@ -0,0 +1,2 @@\n+x\n+y\n");
    }

    #[test]
    fn the_work_of_a_diff_is_what_lies_between_the_common_ends() {
        let old = split_lines(b"a\nb\nc\nd\n");
        let new = split_lines(b"a\nx\nd\n");
        assert_eq!(diff_work(ChangeStatus::Modified, &old, &new), 3);
        assert_eq!(diff_work(ChangeStatus::Added, &[], &new), 0);
        assert_eq!(diff_work(ChangeStatus::Modified, &old, &old), 0);
        assert_eq!(after_newline("a\nb\nc\n", 2), 4);
        assert_eq!(after_newline("a", 1), 1);
    }
}
