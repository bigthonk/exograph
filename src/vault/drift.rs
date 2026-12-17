//! Drift of `code://` anchors (contract 4.3): the target at the pinned commit against
//! the same path at the indexed head of the repository's first tracked ref.

use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

use super::{Anchor, Fragment};
use crate::error::{Error, Result};
use crate::git::{Mirror, TreeEntry};
use crate::mcp::types::{DriftBasis, DriftState};
use crate::store::{RepoView, Root};
use crate::syntax::{self, Extracted, ParseStatus};
use crate::util::Oid;

/// The function that finds the symbols of a file content: `syntax::extract`, or a
/// stand-in a test passes.
pub type ExtractFn<'a> = &'a dyn Fn(&str, &[u8]) -> Extracted;

/// What the indexer and the tools use for a symbol anchor: `syntax::extract`. A version
/// it cannot parse makes the anchor compare the whole file (basis `blob`), as the
/// contract says.
pub fn default_extract(path: &str, bytes: &[u8]) -> Extracted {
    syntax::extract(path, bytes)
}

/// The result of checking one anchor.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Checked {
    pub state: DriftState,
    pub basis: DriftBasis,
    /// The head the flag was computed against; `None` when the repository has none.
    pub head: Option<Oid>,
    /// The pinned commit in full, when the mirror has it.
    pub commit: Option<Oid>,
}

/// The basis an anchor's form implies, used when nothing could be compared.
fn natural_basis(anchor: &Anchor) -> DriftBasis {
    match anchor.fragment {
        None => DriftBasis::Blob,
        Some(Fragment::Lines(..)) => DriftBasis::Lines,
        Some(Fragment::Symbol(_)) => DriftBasis::Symbol,
    }
}

/// The full id of a pinned commit, if the mirror holds that commit.
fn resolve_commit(mirror: &Mirror, written: &str) -> Option<Oid> {
    match Oid::from_hex(written) {
        Some(oid) => mirror.has_commit(&oid).then_some(oid),
        // An abbreviation of 7 or more digits, accepted when reading.
        None => mirror.resolve_rev(written).ok(),
    }
}

/// `(qualified name, start byte, end byte)` of each symbol of a content, in file order.
type Spans = Vec<(String, u32, u32)>;

/// Blob contents and symbol spans read so far, so that many anchors into one file cost
/// one read and one parse.
#[derive(Default)]
struct Cache {
    blobs: HashMap<(String, Oid), Rc<Vec<u8>>>,
    blob_bytes: usize,
    spans: HashMap<(String, Oid, String), Option<Rc<Spans>>>,
}

/// Contents kept before the cache is emptied.
const CACHE_BYTES: usize = 64 * 1024 * 1024;

impl Cache {
    fn blob(&mut self, view: &RepoView, oid: &Oid) -> Result<Rc<Vec<u8>>> {
        let key = (view.repo_id.clone(), *oid);
        if let Some(bytes) = self.blobs.get(&key) {
            return Ok(bytes.clone());
        }
        let bytes = Rc::new(view.mirror.blob(oid)?);
        if self.blob_bytes + bytes.len() > CACHE_BYTES {
            self.blobs.clear();
            self.blob_bytes = 0;
        }
        self.blob_bytes += bytes.len();
        self.blobs.insert(key, bytes.clone());
        Ok(bytes)
    }

    /// The symbols of a file content, or `None` when it cannot be parsed: no parser, a
    /// failed parse, or a content over `max_bytes`.
    fn spans(
        &mut self,
        view: &RepoView,
        entry: &TreeEntry,
        path: &str,
        max_bytes: u64,
        extract: ExtractFn<'_>,
    ) -> Result<Option<Rc<Spans>>> {
        let key = (view.repo_id.clone(), entry.oid, path.to_string());
        if let Some(spans) = self.spans.get(&key) {
            return Ok(spans.clone());
        }
        let spans = if view.mirror.blob_size(&entry.oid)? > max_bytes {
            None
        } else {
            let bytes = self.blob(view, &entry.oid)?;
            let extracted = extract(path, &bytes);
            match extracted.parse {
                ParseStatus::Ok | ParseStatus::Partial => Some(Rc::new(
                    extracted
                        .syms
                        .into_iter()
                        .map(|s| (s.qname, s.start_byte, s.end_byte))
                        .collect::<Spans>(),
                )),
                ParseStatus::Failed | ParseStatus::None => None,
            }
        };
        self.spans.insert(key, spans.clone());
        Ok(spans)
    }
}

/// The lines `first..=last` of a content, without their line ends. Lines past the end
/// are not there.
fn line_span(bytes: &[u8], first: u32, last: u32) -> Vec<&[u8]> {
    let body = bytes.strip_suffix(b"\n").unwrap_or(bytes);
    if bytes.is_empty() {
        return Vec::new();
    }
    body.split(|b| *b == b'\n')
        .skip(first.saturating_sub(1) as usize)
        .take((last.saturating_sub(first) as usize).saturating_add(1))
        .collect()
}

/// The bytes of the first symbol with this qualified name.
fn symbol_bytes<'a>(bytes: &'a [u8], spans: &Spans, qname: &str) -> Option<&'a [u8]> {
    let (_, start, end) = spans.iter().find(|(name, _, _)| name == qname)?;
    let (start, end) = (*start as usize, (*end as usize).min(bytes.len()));
    Some(bytes.get(start..end).unwrap_or(&[]))
}

/// Checks anchors, keeping one open view per repository.
pub(crate) struct DriftEngine<'a> {
    root: &'a Root,
    extract: ExtractFn<'a>,
    views: BTreeMap<String, Option<RepoView>>,
    cache: Cache,
}

impl<'a> DriftEngine<'a> {
    pub fn new(root: &'a Root, extract: ExtractFn<'a>) -> DriftEngine<'a> {
        DriftEngine {
            root,
            extract,
            views: BTreeMap::new(),
            cache: Cache::default(),
        }
    }

    /// Checks one anchor. A target that is missing is never an error: that is
    /// `unresolved` or `gone`. Neither is a mirror that cannot be read: a repository
    /// whose objects are damaged or half fetched is not usably mirrored, and one broken
    /// mirror must not stop the vault from being indexed.
    pub fn check(&mut self, anchor: &Anchor) -> Result<Checked> {
        match self.compare(anchor) {
            Err(Error::Git(_) | Error::NotFound(_) | Error::NotIndexed(_) | Error::Io { .. }) => {
                Ok(Checked {
                    state: DriftState::Unresolved,
                    basis: natural_basis(anchor),
                    head: None,
                    commit: None,
                })
            }
            other => other,
        }
    }

    fn compare(&mut self, anchor: &Anchor) -> Result<Checked> {
        let basis = natural_basis(anchor);
        let unresolved = |head: Option<Oid>| Checked {
            state: DriftState::Unresolved,
            basis,
            head,
            commit: None,
        };
        if !anchor.repo_known {
            return Ok(unresolved(None));
        }
        if !self.views.contains_key(&anchor.repo) {
            let view = match RepoView::open(self.root, &anchor.repo) {
                Ok(view) => Some(view),
                // Not configured, not fetched, not indexed yet, or not readable.
                Err(
                    Error::NotFound(_) | Error::NotIndexed(_) | Error::Git(_) | Error::Io { .. },
                ) => None,
                Err(e) => return Err(e),
            };
            self.views.insert(anchor.repo.clone(), view);
        }
        let Some(view) = self.views.get(&anchor.repo).and_then(Option::as_ref) else {
            return Ok(unresolved(None));
        };
        let head = view.default_head().commit;
        let Some(pinned) = resolve_commit(&view.mirror, &anchor.commit) else {
            return Ok(unresolved(Some(head)));
        };
        let done = |state: DriftState, basis: DriftBasis| Checked {
            state,
            basis,
            head: Some(head),
            commit: Some(pinned),
        };
        let same = |same: bool| {
            if same {
                DriftState::None
            } else {
                DriftState::Changed
            }
        };

        if anchor.path.is_empty() {
            // A whole commit: the tree it names against the tree at the head.
            let unchanged = pinned == head
                || view.mirror.commit(&pinned)?.tree == view.mirror.commit(&head)?.tree;
            return Ok(done(same(unchanged), DriftBasis::Blob));
        }
        let old = view.mirror.entry_at(&pinned, &anchor.path)?;
        let Some(new) = view.mirror.entry_at(&head, &anchor.path)? else {
            return Ok(done(DriftState::Gone, basis));
        };
        let whole_file = same(old.as_ref().is_some_and(|old| old.oid == new.oid));
        let max_bytes = self.root.config.max_text_bytes;
        match &anchor.fragment {
            None => Ok(done(whole_file, DriftBasis::Blob)),
            Some(Fragment::Lines(first, last)) => {
                let Some(old) = old else {
                    return Ok(done(DriftState::Changed, DriftBasis::Lines));
                };
                if old.oid == new.oid {
                    return Ok(done(DriftState::None, DriftBasis::Lines));
                }
                // A content too large to index is not read for a comparison either.
                if view.mirror.blob_size(&old.oid)? > max_bytes
                    || view.mirror.blob_size(&new.oid)? > max_bytes
                {
                    return Ok(done(DriftState::Changed, DriftBasis::Blob));
                }
                let old_bytes = self.cache.blob(view, &old.oid)?;
                let new_bytes = self.cache.blob(view, &new.oid)?;
                let unchanged =
                    line_span(&old_bytes, *first, *last) == line_span(&new_bytes, *first, *last);
                Ok(done(same(unchanged), DriftBasis::Lines))
            }
            Some(Fragment::Symbol(qname)) => {
                let new_spans =
                    self.cache
                        .spans(view, &new, &anchor.path, max_bytes, self.extract)?;
                let old_spans = match &old {
                    Some(old) => {
                        self.cache
                            .spans(view, old, &anchor.path, max_bytes, self.extract)?
                    }
                    None => None,
                };
                let Some(new_spans) = new_spans else {
                    return Ok(done(whole_file, DriftBasis::Blob));
                };
                if old.is_some() && old_spans.is_none() {
                    return Ok(done(whole_file, DriftBasis::Blob));
                }
                let new_bytes = self.cache.blob(view, &new.oid)?;
                let Some(new_symbol) = symbol_bytes(&new_bytes, &new_spans, qname) else {
                    return Ok(done(DriftState::Gone, DriftBasis::Symbol));
                };
                let (Some(old), Some(old_spans)) = (old, old_spans) else {
                    // The path did not exist at the pinned commit.
                    return Ok(done(DriftState::Changed, DriftBasis::Symbol));
                };
                let old_bytes = self.cache.blob(view, &old.oid)?;
                let unchanged = symbol_bytes(&old_bytes, &old_spans, qname) == Some(new_symbol);
                Ok(done(same(unchanged), DriftBasis::Symbol))
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn line_spans() {
        let text = b"one\ntwo\nthree\n";
        assert_eq!(line_span(text, 1, 1), [b"one"]);
        assert_eq!(line_span(text, 2, 3), [&b"two"[..], &b"three"[..]]);
        assert_eq!(line_span(text, 3, 9), [b"three"]);
        assert!(line_span(text, 4, 9).is_empty());
        assert!(line_span(b"", 1, 1).is_empty());
        assert_eq!(line_span(b"no newline", 1, 1), [b"no newline"]);
        assert_eq!(line_span(b"a\n\n", 2, 2), [b""]);
        assert_eq!(line_span(text, 1, u32::MAX).len(), 3);
        assert_eq!(line_span(text, 0, 0), [b"one"], "line 0 is read as line 1");
    }

    #[test]
    fn symbol_spans_take_the_first_of_a_name() {
        let bytes = b"fn a() {}\nfn a() { 1 }\n";
        let spans: Spans = vec![
            ("a".into(), 0, 9),
            ("a".into(), 10, 22),
            ("b".into(), 90, 99),
        ];
        assert_eq!(symbol_bytes(bytes, &spans, "a"), Some(&b"fn a() {}"[..]));
        assert_eq!(symbol_bytes(bytes, &spans, "missing"), None);
        assert_eq!(
            symbol_bytes(bytes, &spans, "b"),
            Some(&b""[..]),
            "a span past the end is empty, not a panic"
        );
    }

    #[test]
    fn the_default_extractor_is_the_syntax_module() {
        let extracted = default_extract("src/lib.rs", b"fn main() {}\n");
        assert_eq!(extracted.parse, ParseStatus::Ok);
        assert_eq!(extracted.syms.len(), 1);
        assert_eq!(extracted.syms[0].qname, "main");
        let unknown = default_extract("notes.txt", b"fn main() {}\n");
        assert_eq!(unknown.parse, ParseStatus::None);
        assert!(unknown.syms.is_empty());
    }
}
