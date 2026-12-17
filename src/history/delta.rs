//! What one changed path amounts to: its two contents, the line counts of the `change`
//! row, and the symbols the change touched.
//!
//! Used by the indexer for every commit it inserts, and by the queries for commits the
//! index has no row for and for pickaxe, which has to look at the changed lines again.

use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

use crate::error::{Error, Result};
use crate::git::{Change, ChangeStatus, LineHunk, Mirror, diff_lines, is_binary};
use crate::mcp::types::Touch;
use crate::text::count_lines;
use crate::util::Oid;

/// A definition as the history module needs it: its identity across commits and the
/// lines it spans.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SymbolSpan {
    /// Names of the enclosing symbols, outermost first, joined with `.` (`sym.qname`).
    pub qname: String,
    /// `sym.kind`.
    pub kind: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
}

/// Finds the definitions in one file content, given its path. Must be pure: the same
/// path and bytes always give the same list.
pub type Extractor<'a> = &'a dyn Fn(&str, &[u8]) -> Vec<SymbolSpan>;

/// The definitions the syntax module finds in a file content.
pub fn syntax_symbols(path: &str, bytes: &[u8]) -> Vec<SymbolSpan> {
    crate::syntax::extract(path, bytes)
        .syms
        .into_iter()
        .map(|sym| SymbolSpan {
            qname: sym.qname,
            kind: sym.kind,
            start_line: sym.start_line,
            end_line: sym.end_line,
        })
        .collect()
}

/// Why a content has no line diff.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Opaque {
    /// A NUL byte in its first 8000 bytes ([`is_binary`]).
    Binary,
    /// Larger than `[index] max_text_bytes`; never read.
    Oversize,
    /// The mirror does not hold the object (a partial or damaged clone).
    Missing,
}

/// One side of a change.
#[derive(Clone, Debug)]
pub(crate) enum Content {
    /// The path did not exist on this side.
    Absent,
    Text(Rc<Vec<u8>>),
    Opaque(Opaque),
}

impl Content {
    /// The bytes to diff: empty for a side that does not exist, `None` when there is no
    /// line diff to make.
    pub(crate) fn text(&self) -> Option<&[u8]> {
        match self {
            Content::Text(bytes) => Some(bytes),
            Content::Absent => Some(&[]),
            Content::Opaque(_) => None,
        }
    }

    pub(crate) fn opaque(&self) -> Option<Opaque> {
        match self {
            Content::Opaque(why) => Some(*why),
            _ => None,
        }
    }
}

/// Bytes of file contents kept between changes. A commit's new content is the next
/// commit's old content, so a small cache halves the reads of a linear history.
const CONTENT_CACHE_BYTES: usize = 64 * 1024 * 1024;
/// Contents kept at most, whatever their size (a binary content is kept as a marker).
const CONTENT_CACHE_ENTRIES: usize = 65_536;
/// Symbol lists kept between changes, for the same reason.
const SYMBOL_CACHE_ENTRIES: usize = 4096;

/// Reads file contents from a mirror, with the size limit of the text index applied
/// before anything is loaded.
pub(crate) struct Contents<'a> {
    mirror: &'a Mirror,
    max_text_bytes: u64,
    cache: HashMap<Oid, Content>,
    cached_bytes: usize,
    symbols: HashMap<(Oid, String), Rc<Vec<SymbolSpan>>>,
    /// Bytes read from the mirror so far, cache hits not counted: the work a capped scan
    /// measures.
    pub(crate) bytes_read: u64,
}

impl<'a> Contents<'a> {
    pub(crate) fn new(mirror: &'a Mirror, max_text_bytes: u64) -> Contents<'a> {
        Contents {
            mirror,
            max_text_bytes,
            cache: HashMap::new(),
            cached_bytes: 0,
            symbols: HashMap::new(),
            bytes_read: 0,
        }
    }

    pub(crate) fn get(&mut self, oid: Option<&Oid>) -> Result<Content> {
        let Some(oid) = oid else {
            return Ok(Content::Absent);
        };
        if let Some(content) = self.cache.get(oid) {
            return Ok(content.clone());
        }
        let content = match self.mirror.blob_size(oid) {
            Ok(size) if size > self.max_text_bytes => Content::Opaque(Opaque::Oversize),
            Ok(_) => match self.mirror.blob(oid) {
                Ok(bytes) => {
                    self.bytes_read += bytes.len() as u64;
                    if is_binary(&bytes) {
                        Content::Opaque(Opaque::Binary)
                    } else {
                        Content::Text(Rc::new(bytes))
                    }
                }
                Err(Error::NotFound(_)) => Content::Opaque(Opaque::Missing),
                Err(e) => return Err(e),
            },
            // The change row is still written, without line counts.
            Err(Error::NotFound(_)) => Content::Opaque(Opaque::Missing),
            Err(e) => return Err(e),
        };
        let size = match &content {
            Content::Text(bytes) => bytes.len(),
            _ => 0,
        };
        if self.cached_bytes + size > CONTENT_CACHE_BYTES
            || self.cache.len() >= CONTENT_CACHE_ENTRIES
        {
            self.cache.clear();
            self.cached_bytes = 0;
        }
        self.cached_bytes += size;
        self.cache.insert(*oid, content.clone());
        Ok(content)
    }

    fn symbols_of(
        &mut self,
        extract: Extractor<'_>,
        path: &str,
        oid: &Oid,
        bytes: &[u8],
    ) -> Rc<Vec<SymbolSpan>> {
        let key = (*oid, path.to_string());
        if let Some(found) = self.symbols.get(&key) {
            return found.clone();
        }
        if self.symbols.len() >= SYMBOL_CACHE_ENTRIES {
            self.symbols.clear();
        }
        let found = Rc::new(extract(path, bytes));
        self.symbols.insert(key, found.clone());
        found
    }

    /// Both contents of a change.
    pub(crate) fn sides(&mut self, change: &Change) -> Result<(Content, Content)> {
        Ok((
            self.get(change.old.as_ref())?,
            self.get(change.new.as_ref())?,
        ))
    }

    /// Everything the index stores about one changed path.
    pub(crate) fn delta(
        &mut self,
        change: &Change,
        extract: Option<Extractor<'_>>,
    ) -> Result<Delta> {
        // A change of the mode alone: same content, no lines, no symbols.
        if change.old.is_some() && change.old == change.new {
            return Ok(Delta {
                added: Some(0),
                deleted: Some(0),
                touches: Vec::new(),
            });
        }
        let (old, new) = self.sides(change)?;
        let (Some(old_text), Some(new_text)) = (old.text(), new.text()) else {
            return Ok(Delta::default());
        };
        let hunks = line_hunks(change.status, old_text, new_text);
        let added = hunks.iter().map(|h| u64::from(h.new_lines)).sum();
        let deleted = hunks.iter().map(|h| u64::from(h.old_lines)).sum();
        let touches = match extract {
            Some(extract) => {
                let old_syms = match (&change.old, &old) {
                    (Some(oid), Content::Text(bytes)) => {
                        Some(self.symbols_of(extract, &change.path, oid, bytes))
                    }
                    _ => None,
                };
                let new_syms = match (&change.new, &new) {
                    (Some(oid), Content::Text(bytes)) => {
                        Some(self.symbols_of(extract, &change.path, oid, bytes))
                    }
                    _ => None,
                };
                let none: &[SymbolSpan] = &[];
                symbol_touches(
                    old_syms.as_deref().map_or(none, Vec::as_slice),
                    new_syms.as_deref().map_or(none, Vec::as_slice),
                    &hunks,
                )
            }
            None => Vec::new(),
        };
        Ok(Delta {
            added: Some(added),
            deleted: Some(deleted),
            touches,
        })
    }
}

/// The stored facts of one changed path.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Delta {
    /// `None` when either content is binary or over the size limit.
    pub added: Option<u64>,
    pub deleted: Option<u64>,
    /// `(qname, kind, touch)`, sorted and without repeats.
    pub touches: Vec<(String, String, Touch)>,
}

/// The changed stretches between two text contents.
///
/// An added or deleted file is one stretch covering all of it, and so is each side of a
/// type change (a file that became a symbolic link shares no lines with the link's
/// target), which is what `git diff --numstat` counts too.
pub(crate) fn line_hunks(status: ChangeStatus, old: &[u8], new: &[u8]) -> Vec<LineHunk> {
    match status {
        ChangeStatus::Modified => diff_lines(old, new),
        ChangeStatus::Added | ChangeStatus::Deleted | ChangeStatus::TypeChanged => {
            let (old_lines, new_lines) = (count_lines(old) as u32, count_lines(new) as u32);
            if old_lines == 0 && new_lines == 0 {
                Vec::new()
            } else {
                vec![LineHunk {
                    old_start: 1,
                    old_lines,
                    new_start: 1,
                    new_lines,
                }]
            }
        }
    }
}

fn overlaps(start: u32, lines: u32, spans: &[(u32, u32)]) -> bool {
    lines > 0
        && spans
            .iter()
            .any(|(first, last)| start <= *last && start + lines > *first)
}

/// Which symbols a change touched (`sym_touch`), by symbol identity `(qname, kind)`:
/// `A` for one only the new content has, `D` for one only the old content has, and `M`
/// for one in both when a changed stretch overlaps its span on either side.
///
/// Several definitions in one file may share an identity (overloads, `impl` blocks);
/// they are one symbol here, as they are one `symkey` row.
pub(crate) fn symbol_touches(
    old: &[SymbolSpan],
    new: &[SymbolSpan],
    hunks: &[LineHunk],
) -> Vec<(String, String, Touch)> {
    type Spans<'s> = BTreeMap<(&'s str, &'s str), Vec<(u32, u32)>>;
    fn by_key(syms: &[SymbolSpan]) -> Spans<'_> {
        let mut map: Spans<'_> = BTreeMap::new();
        for sym in syms {
            map.entry((sym.qname.as_str(), sym.kind.as_str()))
                .or_default()
                .push((sym.start_line, sym.end_line));
        }
        map
    }
    let (old, new) = (by_key(old), by_key(new));
    let mut out = Vec::new();
    for (key, old_spans) in &old {
        match new.get(key) {
            None => out.push((key.0.to_string(), key.1.to_string(), Touch::Deleted)),
            Some(new_spans) => {
                let touched = hunks.iter().any(|h| {
                    overlaps(h.old_start, h.old_lines, old_spans)
                        || overlaps(h.new_start, h.new_lines, new_spans)
                });
                if touched {
                    out.push((key.0.to_string(), key.1.to_string(), Touch::Modified));
                }
            }
        }
    }
    for key in new.keys() {
        if !old.contains_key(key) {
            out.push((key.0.to_string(), key.1.to_string(), Touch::Added));
        }
    }
    out.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn span(qname: &str, kind: &str, start: u32, end: u32) -> SymbolSpan {
        SymbolSpan {
            qname: qname.into(),
            kind: kind.into(),
            start_line: start,
            end_line: end,
        }
    }

    fn hunk(old_start: u32, old_lines: u32, new_start: u32, new_lines: u32) -> LineHunk {
        LineHunk {
            old_start,
            old_lines,
            new_start,
            new_lines,
        }
    }

    fn touches(
        old: &[SymbolSpan],
        new: &[SymbolSpan],
        hunks: &[LineHunk],
    ) -> Vec<(String, String, &'static str)> {
        symbol_touches(old, new, hunks)
            .into_iter()
            .map(|(q, k, t)| (q, k, t.as_str()))
            .collect()
    }

    fn t(q: &str, k: &str, touch: &'static str) -> (String, String, &'static str) {
        (q.to_string(), k.to_string(), touch)
    }

    #[test]
    fn added_deleted_and_modified_symbols() {
        let old = [
            span("Client", "struct", 1, 3),
            span("Client.price", "method", 5, 8),
            span("round", "function", 10, 12),
            span("gone", "function", 14, 16),
        ];
        let new = [
            span("Client", "struct", 1, 3),
            span("Client.price", "method", 5, 8),
            span("Client.discounted", "method", 10, 13),
            span("round", "function", 15, 17),
        ];
        // Lines 10-13 are inserted, a line of `round` is rewritten, `gone` is removed.
        let hunks = [hunk(10, 0, 10, 4), hunk(11, 1, 16, 1), hunk(13, 4, 18, 0)];
        assert_eq!(
            touches(&old, &new, &hunks),
            [
                t("Client.discounted", "method", "A"),
                t("gone", "function", "D"),
                t("round", "function", "M"),
            ],
            "untouched symbols have no row, even when they moved"
        );
    }

    #[test]
    fn an_enclosing_symbol_is_modified_with_its_member() {
        let syms = [
            span("Client", "class", 1, 20),
            span("Client.price", "method", 5, 8),
            span("Client.other", "method", 10, 12),
        ];
        assert_eq!(
            touches(&syms, &syms, &[hunk(6, 1, 6, 1)]),
            [t("Client", "class", "M"), t("Client.price", "method", "M")]
        );
    }

    #[test]
    fn pure_insertions_and_deletions_overlap_only_their_own_side() {
        let old = [span("a", "function", 1, 3), span("b", "function", 5, 7)];
        // Two lines inserted between `a` and `b`: neither is touched.
        let new = [span("a", "function", 1, 3), span("b", "function", 7, 9)];
        assert_eq!(touches(&old, &new, &[hunk(4, 0, 4, 2)]), []);
        // A line inserted inside `b`.
        let new = [span("a", "function", 1, 3), span("b", "function", 5, 8)];
        assert_eq!(
            touches(&old, &new, &[hunk(6, 0, 6, 1)]),
            [t("b", "function", "M")]
        );
        // A line deleted inside `a`.
        let new = [span("a", "function", 1, 2), span("b", "function", 4, 6)];
        assert_eq!(
            touches(&old, &new, &[hunk(2, 1, 2, 0)]),
            [t("a", "function", "M")]
        );
    }

    #[test]
    fn the_same_name_with_another_kind_is_another_symbol() {
        let old = [span("Price", "struct", 1, 3)];
        let new = [span("Price", "enum", 1, 3)];
        assert_eq!(
            touches(&old, &new, &[hunk(1, 3, 1, 3)]),
            [t("Price", "enum", "A"), t("Price", "struct", "D")]
        );
    }

    #[test]
    fn definitions_that_share_an_identity_are_one_symbol() {
        let old = [span("f", "function", 1, 2), span("f", "function", 4, 5)];
        let new = [span("f", "function", 1, 2)];
        // One overload is removed: the symbol still exists, and it was touched.
        assert_eq!(
            touches(&old, &new, &[hunk(3, 3, 3, 0)]),
            [t("f", "function", "M")]
        );
        assert_eq!(touches(&old, &old, &[]), []);
        assert_eq!(touches(&[], &[], &[hunk(1, 1, 1, 1)]), []);
    }

    #[test]
    fn whole_file_hunks() {
        assert_eq!(
            line_hunks(ChangeStatus::Added, b"", b"a\nb\n"),
            [hunk(1, 0, 1, 2)]
        );
        assert_eq!(
            line_hunks(ChangeStatus::Deleted, b"a\nb\nc", b""),
            [hunk(1, 3, 1, 0)]
        );
        assert_eq!(
            line_hunks(ChangeStatus::TypeChanged, b"target", b"a\nb\n"),
            [hunk(1, 1, 1, 2)]
        );
        assert_eq!(line_hunks(ChangeStatus::Added, b"", b""), []);
        assert_eq!(
            line_hunks(ChangeStatus::Modified, b"a\nb\nc\n", b"a\nB\nc\nd\n"),
            [hunk(2, 1, 2, 1), hunk(4, 0, 4, 1)]
        );
        assert_eq!(line_hunks(ChangeStatus::Modified, b"a\n", b"a\n"), []);
    }
}
