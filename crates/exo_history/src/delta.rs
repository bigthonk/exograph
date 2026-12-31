//! What one changed path amounts to: its two contents, the line counts of the `change`
//! row, and the symbols the change touched.
//!
//! Ported from the reference's `src/history/delta.rs`. Used by the index build for
//! every commit it adds, and by the queries for commits the index has no row for and
//! for pickaxe, which has to look at the changed lines again.

use std::collections::HashMap;

use exo_diff::LineHunk;
use exo_git::{ChangeStatus, Oid};

use crate::model::Touch;
use crate::source::{Change, Error, Result, Source};

/// A definition as the history model needs it: its identity across commits and the
/// lines it spans.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SymbolSpan {
    /// Names of the enclosing symbols, outermost first, joined with `.`.
    pub qname: String,
    pub kind: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
}

/// Finds the definitions in one file content, given its path. Must be pure: the same
/// path and bytes always give the same list.
pub trait Extractor {
    /// A number that names the extractor and its rules. An index is built with one
    /// extractor throughout: [`crate::ingest::extend`] refuses another.
    fn tag(&self) -> u32;
    fn symbols(&mut self, path: &str, bytes: &[u8]) -> Vec<SymbolSpan>;
}

/// No symbols at all: an index with no `symkey` or `sym_touch` row.
pub struct NoSymbols;

impl Extractor for NoSymbols {
    fn tag(&self) -> u32 {
        0
    }

    fn symbols(&mut self, _path: &str, _bytes: &[u8]) -> Vec<SymbolSpan> {
        Vec::new()
    }
}

/// The definitions `exo_syntax` finds, with the language chosen as the reference
/// chooses it (`exo_code::detect_lang`). A language outside `exo_syntax::SUPPORTED` has
/// no symbols.
pub struct SyntaxExtractor;

impl Extractor for SyntaxExtractor {
    fn tag(&self) -> u32 {
        1
    }

    fn symbols(&mut self, path: &str, bytes: &[u8]) -> Vec<SymbolSpan> {
        let lang = match exo_code::detect_lang(path, bytes) {
            Some(lang) => lang,
            None => return Vec::new(),
        };
        let extracted = match exo_syntax::extract(lang.name(), bytes) {
            Ok(extracted) => extracted,
            Err(_) => return Vec::new(),
        };
        let mut out = Vec::with_capacity(extracted.syms.len());
        for sym in extracted.syms {
            out.push(SymbolSpan {
                qname: sym.qname,
                kind: String::from(sym.kind.as_str()),
                start_line: sym.start_line,
                end_line: sym.end_line,
            });
        }
        out
    }
}

/// Why a content has no line diff.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Opaque {
    /// A NUL byte in its first 8000 bytes.
    Binary,
    /// Larger than `max_text_bytes`; never read.
    Oversize,
    /// The repository does not hold the object (a partial or damaged clone).
    Missing,
}

/// One side of a change. `Text` names a content held by [`Contents`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Content {
    /// The path did not exist on this side.
    Absent,
    Text(usize),
    Opaque(Opaque),
}

/// Bytes of file contents kept between changes. A commit's new content is the next
/// commit's old content, so a small cache halves the reads of a linear history.
const CONTENT_CACHE_BYTES: usize = 64 * 1024 * 1024;
/// Contents kept at most, whatever their size (a binary content is kept as a marker).
const CONTENT_CACHE_ENTRIES: usize = 65_536;
/// Symbol lists kept between changes, for the same reason.
const SYMBOL_CACHE_ENTRIES: usize = 4096;

/// Reads file contents, with the size limit of the text index applied before anything
/// is loaded. The caches only save reads: every answer is a function of the object ids.
pub struct Contents {
    max_text_bytes: u64,
    texts: Vec<Vec<u8>>,
    cache: HashMap<Oid, Content>,
    cached_bytes: usize,
    symbol_lists: Vec<Vec<SymbolSpan>>,
    symbols: HashMap<(Oid, String), usize>,
    /// Bytes read from the repository so far, cache hits not counted: the work a capped
    /// scan measures.
    pub bytes_read: u64,
}

/// The stored facts of one changed path.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Delta {
    /// `(added, deleted)`; `None` when either content is binary, over the size limit or
    /// missing.
    pub lines: Option<(u64, u64)>,
    /// `(qname, kind, touch)`, sorted and without repeats.
    pub touches: Vec<(String, String, Touch)>,
}

impl Contents {
    pub fn new(max_text_bytes: u64) -> Contents {
        Contents {
            max_text_bytes,
            texts: Vec::new(),
            cache: HashMap::new(),
            cached_bytes: 0,
            symbol_lists: Vec::new(),
            symbols: HashMap::new(),
            bytes_read: 0,
        }
    }

    /// Forgets the kept contents when they are past their budget. Every [`Content`]
    /// handed out before is void afterwards, so this runs only between changes.
    fn make_room(&mut self) {
        if self.cached_bytes > CONTENT_CACHE_BYTES || self.cache.len() >= CONTENT_CACHE_ENTRIES {
            self.cache.clear();
            self.texts.clear();
            self.cached_bytes = 0;
        }
        if self.symbols.len() >= SYMBOL_CACHE_ENTRIES {
            self.symbols.clear();
            self.symbol_lists.clear();
        }
    }

    fn get<S: Source>(&mut self, source: &mut S, oid: Option<&Oid>) -> Result<Content> {
        let oid = match oid {
            Some(oid) => oid,
            None => return Ok(Content::Absent),
        };
        if let Some(content) = self.cache.get(oid) {
            return Ok(*content);
        }
        let content = match source.blob_size(oid) {
            Ok(size) => {
                if size > self.max_text_bytes {
                    Content::Opaque(Opaque::Oversize)
                } else {
                    match source.blob(oid) {
                        Ok(bytes) => {
                            self.bytes_read = self.bytes_read.saturating_add(bytes.len() as u64);
                            if exo_diff::is_binary(&bytes) {
                                Content::Opaque(Opaque::Binary)
                            } else {
                                self.cached_bytes = self.cached_bytes.saturating_add(bytes.len());
                                self.texts.push(bytes);
                                Content::Text(self.texts.len() - 1)
                            }
                        }
                        Err(Error::NotFound(_)) => Content::Opaque(Opaque::Missing),
                        Err(e) => return Err(e),
                    }
                }
            }
            // The change row is still written, without line counts.
            Err(Error::NotFound(_)) => Content::Opaque(Opaque::Missing),
            Err(e) => return Err(e),
        };
        self.cache.insert(*oid, content);
        Ok(content)
    }

    /// Both contents of a change. What they name stays valid until the next call.
    pub fn sides<S: Source>(
        &mut self,
        source: &mut S,
        change: &Change,
    ) -> Result<(Content, Content)> {
        self.make_room();
        let old = self.get(source, change.old.as_ref())?;
        let new = self.get(source, change.new.as_ref())?;
        Ok((old, new))
    }

    /// The bytes to diff: empty for a side that does not exist, `None` when there is no
    /// line diff to make.
    pub fn text(&self, content: Content) -> Option<&[u8]> {
        match content {
            Content::Text(at) => match self.texts.get(at) {
                Some(bytes) => Some(bytes),
                None => None,
            },
            Content::Absent => Some(&[]),
            Content::Opaque(_) => None,
        }
    }

    /// The symbol list of the content `oid` at `path`, as a position in
    /// `self.symbol_lists`.
    fn symbols_of<E: Extractor>(
        &mut self,
        extract: &mut E,
        path: &str,
        oid: &Oid,
        content: Content,
    ) -> Option<usize> {
        let at = match content {
            Content::Text(at) => at,
            _ => return None,
        };
        let key = (*oid, String::from(path));
        if let Some(found) = self.symbols.get(&key) {
            return Some(*found);
        }
        let found = extract.symbols(path, self.texts.get(at)?);
        self.symbol_lists.push(found);
        let id = self.symbol_lists.len() - 1;
        self.symbols.insert(key, id);
        Some(id)
    }

    fn symbol_list(&self, id: Option<usize>) -> &[SymbolSpan] {
        match id {
            Some(id) => match self.symbol_lists.get(id) {
                Some(list) => list,
                None => &[],
            },
            None => &[],
        }
    }

    /// Everything the index stores about one changed path. `extract: None` finds no
    /// symbols.
    pub fn delta<S: Source, E: Extractor>(
        &mut self,
        source: &mut S,
        change: &Change,
        extract: Option<&mut E>,
    ) -> Result<Delta> {
        // A change of the mode alone: same content, no lines, no symbols.
        if change.old.is_some() && change.old == change.new {
            return Ok(Delta {
                lines: Some((0, 0)),
                touches: Vec::new(),
            });
        }
        let (old, new) = self.sides(source, change)?;
        let hunks = match (self.text(old), self.text(new)) {
            (Some(old_text), Some(new_text)) => line_hunks(change.status, old_text, new_text),
            _ => return Ok(Delta::default()),
        };
        let (added, deleted) = exo_diff::line_counts(&hunks);
        let touches = match extract {
            Some(extract) => {
                let old_syms = match &change.old {
                    Some(oid) => self.symbols_of(extract, &change.path, oid, old),
                    None => None,
                };
                let new_syms = match &change.new {
                    Some(oid) => self.symbols_of(extract, &change.path, oid, new),
                    None => None,
                };
                symbol_touches(
                    self.symbol_list(old_syms),
                    self.symbol_list(new_syms),
                    &hunks,
                )
            }
            None => Vec::new(),
        };
        Ok(Delta {
            lines: Some((added, deleted)),
            touches,
        })
    }
}

/// The changed stretches between two text contents.
///
/// An added or deleted file is one stretch covering all of it, and so is each side of a
/// type change (a file that became a symbolic link shares no lines with the link's
/// target), which is what `git diff --numstat` counts too.
pub fn line_hunks(status: ChangeStatus, old: &[u8], new: &[u8]) -> Vec<LineHunk> {
    match status {
        ChangeStatus::Modified => exo_diff::diff_lines(old, new),
        ChangeStatus::Added | ChangeStatus::Deleted | ChangeStatus::TypeChanged => {
            exo_diff::whole_file_hunks(old, new)
        }
    }
}

/// The spans of every symbol identity of a list: `(qname, kind, spans)`, by identity.
fn by_key(syms: &[SymbolSpan]) -> Vec<(&str, &str, Vec<(u32, u32)>)> {
    let mut order: Vec<usize> = Vec::with_capacity(syms.len());
    for i in 0..syms.len() {
        order.push(i);
    }
    order.sort_by(|a, b| {
        let (x, y) = (&syms[*a], &syms[*b]);
        x.qname
            .cmp(&y.qname)
            .then(x.kind.cmp(&y.kind))
            .then(a.cmp(b))
    });
    let mut out: Vec<(&str, &str, Vec<(u32, u32)>)> = Vec::new();
    for i in order {
        let sym = &syms[i];
        let span = (sym.start_line, sym.end_line);
        let same = match out.last() {
            Some(last) => last.0 == sym.qname && last.1 == sym.kind,
            None => false,
        };
        if same {
            if let Some(last) = out.last_mut() {
                last.2.push(span);
            }
        } else {
            out.push((sym.qname.as_str(), sym.kind.as_str(), vec![span]));
        }
    }
    out
}

/// Which symbols a change touched (`sym_touch`), by symbol identity `(qname, kind)`:
/// `A` for one only the new content has, `D` for one only the old content has, and `M`
/// for one in both when a changed stretch overlaps its span on either side.
///
/// Several definitions in one file may share an identity (overloads, `impl` blocks);
/// they are one symbol here, as they are one `symkey` row. The result is sorted by
/// identity.
pub fn symbol_touches(
    old: &[SymbolSpan],
    new: &[SymbolSpan],
    hunks: &[LineHunk],
) -> Vec<(String, String, Touch)> {
    let old = by_key(old);
    let new = by_key(new);
    let mut out = Vec::new();
    let mut i = 0;
    let mut j = 0;
    // Both lists are sorted by identity: one pass over the two.
    while i < old.len() || j < new.len() {
        let order = if i == old.len() {
            core::cmp::Ordering::Greater
        } else if j == new.len() {
            core::cmp::Ordering::Less
        } else {
            old[i].0.cmp(new[j].0).then(old[i].1.cmp(new[j].1))
        };
        match order {
            core::cmp::Ordering::Less => {
                out.push((
                    String::from(old[i].0),
                    String::from(old[i].1),
                    Touch::Deleted,
                ));
                i += 1;
            }
            core::cmp::Ordering::Greater => {
                out.push((String::from(new[j].0), String::from(new[j].1), Touch::Added));
                j += 1;
            }
            core::cmp::Ordering::Equal => {
                if exo_diff::hunks_touch(hunks, &old[i].2, &new[j].2) {
                    out.push((
                        String::from(old[i].0),
                        String::from(old[i].1),
                        Touch::Modified,
                    ));
                }
                i += 1;
                j += 1;
            }
        }
    }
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
            .map(|(q, k, t)| (q, k, t.letter()))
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
                t("round", "function", "M")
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

    #[test]
    fn the_syntax_extractor_reads_what_exo_syntax_supports() {
        let mut extract = SyntaxExtractor;
        let rust = extract.symbols("src/a.rs", b"struct A;\nfn f() {\n}\n");
        let names: Vec<(&str, &str, u32, u32)> = rust
            .iter()
            .map(|s| (s.qname.as_str(), s.kind.as_str(), s.start_line, s.end_line))
            .collect();
        assert_eq!(names, [("A", "struct", 1, 1), ("f", "function", 2, 3)]);
        assert_eq!(extract.symbols("a.py", b"def f():\n    pass\n").len(), 1);
        assert!(extract.symbols("a.unknown", b"fn f() {}\n").is_empty());
        assert!(extract.symbols("notes.txt", b"fn f() {}\n").is_empty());
        assert!(extract.symbols("a.rs", b"\xff\xfe").is_empty());
    }
}
