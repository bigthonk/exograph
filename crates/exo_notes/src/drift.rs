//! Drift of `code://` anchors (contract 4.3), the note side: what a check says, which
//! anchors there are to check, and the comparisons that need no repository. A port of
//! the pure parts of the reference's `src/vault/drift.rs`.
//!
//! The check itself reads a repository (the anchor's target at its pinned commit
//! against the same path at the indexed head), which this crate does not have. The
//! caller that holds the repositories makes a [`Drift`] per anchor from a
//! [`Target`], and gives it back where an answer of this crate carries one
//! ([`crate::links::link_groups_by_drift`]).

use std::collections::BTreeMap;

use exo_vault::Fragment;

use crate::out::{AnchorAt, Group, Link};
use crate::rows::TLink;

/// Contract 4.3.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum DriftState {
    None,
    Changed,
    Gone,
    Unresolved,
}

impl DriftState {
    pub fn as_str(&self) -> &'static str {
        match self {
            DriftState::None => "none",
            DriftState::Changed => "changed",
            DriftState::Gone => "gone",
            DriftState::Unresolved => "unresolved",
        }
    }
}

/// What a drift check compared.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum DriftBasis {
    Symbol,
    Lines,
    Blob,
}

impl DriftBasis {
    pub fn as_str(&self) -> &'static str {
        match self {
            DriftBasis::Symbol => "symbol",
            DriftBasis::Lines => "lines",
            DriftBasis::Blob => "blob",
        }
    }
}

/// The result of checking one anchor.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Drift {
    pub state: DriftState,
    pub basis: DriftBasis,
    /// The head the flag was computed against, in full lowercase hex; `None` when the
    /// repository has none.
    pub head: Option<String>,
    /// The pinned commit in full, when the repository has it.
    pub commit: Option<String>,
}

/// What of an anchor a check reads: its parts, as the index holds them.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Target {
    pub repo: String,
    /// False when `repo` is not a configured repository; drift is then `unresolved`.
    pub repo_known: bool,
    /// Empty for a whole-commit anchor.
    pub path: String,
    /// The fragment as text, without its `#`.
    pub fragment: Option<String>,
    /// The commit as written: 7 to 64 hex digits.
    pub commit: String,
}

impl Target {
    /// The target of an anchor a query of this crate returned.
    pub fn of_anchor(anchor: &AnchorAt) -> Target {
        Target {
            repo: anchor.repo.clone(),
            repo_known: anchor.repo_known,
            path: anchor.path.clone(),
            fragment: anchor.fragment.clone(),
            commit: anchor.commit.clone(),
        }
    }

    /// The target of a `link` row: for a caller that indexes every vault and reads
    /// for nobody (`sync` counts the drifted anchors of a root).
    pub fn of_row(row: &TLink) -> Target {
        Target {
            repo: row.repo.clone(),
            repo_known: row.repo_known,
            path: row.path.clone(),
            fragment: row.fragment.clone(),
            commit: row.commit.clone(),
        }
    }

    /// The fragment, read as the reference reads the stored text.
    pub fn parsed_fragment(&self) -> Option<Fragment> {
        match &self.fragment {
            Some(text) => Some(Fragment::from_text(text)),
            None => None,
        }
    }

    /// The basis the anchor's form implies, used when nothing could be compared.
    pub fn natural_basis(&self) -> DriftBasis {
        natural_basis(self.parsed_fragment().as_ref())
    }

    /// What an anchor that could not be compared is: `unresolved`, by its natural
    /// basis. `head` is the head it would have been compared against, when there is
    /// one.
    pub fn unresolved(&self, head: Option<String>) -> Drift {
        Drift {
            state: DriftState::Unresolved,
            basis: self.natural_basis(),
            head,
            commit: None,
        }
    }
}

/// The basis a fragment implies.
pub fn natural_basis(fragment: Option<&Fragment>) -> DriftBasis {
    match fragment {
        None => DriftBasis::Blob,
        Some(Fragment::Lines(..)) => DriftBasis::Lines,
        Some(Fragment::Symbol(_)) => DriftBasis::Symbol,
    }
}

/// The lines `first..=last` (1-based; line 0 is read as line 1) of a content, without
/// their line ends. Lines past the end are not there.
pub fn line_span(bytes: &[u8], first: u32, last: u32) -> Vec<&[u8]> {
    let mut out: Vec<&[u8]> = Vec::new();
    if bytes.is_empty() {
        return out;
    }
    let body = match bytes.strip_suffix(b"\n") {
        Some(body) => body,
        None => bytes,
    };
    let skip = first.saturating_sub(1) as usize;
    let take = (last.saturating_sub(first) as usize).saturating_add(1);
    let mut index = 0usize;
    for line in body.split(|b| *b == b'\n') {
        if index >= skip {
            if out.len() >= take {
                break;
            }
            out.push(line);
        }
        index = index.saturating_add(1);
    }
    out
}

/// `(qualified name, start byte, end byte)` of each symbol of a content, in file order.
pub type Spans = Vec<(String, u32, u32)>;

/// The bytes of the first symbol with this qualified name. A span past the end of the
/// content is empty.
pub fn symbol_bytes<'a>(bytes: &'a [u8], spans: &Spans, qname: &str) -> Option<&'a [u8]> {
    for (name, start, end) in spans {
        if name != qname {
            continue;
        }
        let start = *start as usize;
        let end = if (*end as usize) < bytes.len() {
            *end as usize
        } else {
            bytes.len()
        };
        return Some(match bytes.get(start..end) {
            Some(slice) => slice,
            None => &[],
        });
    }
    None
}

/// Counts links by the drift of their anchor: `states` holds, for each link in order,
/// the state of its anchor (`None` for a link that is no anchor, or one past the end
/// of `states`). A link without a drift is counted under the empty key, as every
/// other attribute a link lacks is.
pub(crate) fn groups_by_drift(links: &[Link], states: &[Option<DriftState>]) -> Vec<Group> {
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    for i in 0..links.len() {
        let key = match states.get(i) {
            Some(Some(state)) => state.as_str().to_string(),
            _ => String::new(),
        };
        match counts.get_mut(&key) {
            Some(n) => *n = n.saturating_add(1),
            None => {
                counts.insert(key, 1);
            }
        }
    }
    crate::links::groups_from(counts)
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
        assert_eq!(line_span(b"\n", 1, 1), [b""]);
        assert!(
            line_span(text, 9, 2).len() <= 1,
            "a span written backwards takes one line at most"
        );
    }

    #[test]
    fn symbol_spans_take_the_first_of_a_name() {
        let bytes = b"fn a() {}\nfn a() { 1 }\n";
        let spans: Spans = vec![
            ("a".into(), 0, 9),
            ("a".into(), 10, 22),
            ("b".into(), 90, 99),
            ("c".into(), 9, 3),
        ];
        assert_eq!(symbol_bytes(bytes, &spans, "a"), Some(&b"fn a() {}"[..]));
        assert_eq!(symbol_bytes(bytes, &spans, "missing"), None);
        assert_eq!(
            symbol_bytes(bytes, &spans, "b"),
            Some(&b""[..]),
            "a span past the end is empty, not a panic"
        );
        assert_eq!(
            symbol_bytes(bytes, &spans, "c"),
            Some(&b""[..]),
            "a span that ends before it starts is empty"
        );
    }

    #[test]
    fn the_basis_follows_the_fragment() {
        let mut target = Target {
            repo: "r".to_string(),
            repo_known: true,
            path: "p".to_string(),
            fragment: None,
            commit: "0123456".to_string(),
        };
        assert_eq!(target.natural_basis(), DriftBasis::Blob);
        target.fragment = Some("L10-L20".to_string());
        assert_eq!(target.natural_basis(), DriftBasis::Lines);
        target.fragment = Some("L20-L10".to_string());
        assert_eq!(
            target.natural_basis(),
            DriftBasis::Symbol,
            "not a span of lines: a name"
        );
        target.fragment = Some("Ledger.post".to_string());
        assert_eq!(target.natural_basis(), DriftBasis::Symbol);
        let drift = target.unresolved(None);
        assert_eq!(
            (drift.state.as_str(), drift.basis.as_str()),
            ("unresolved", "symbol")
        );
        assert_eq!((drift.head, drift.commit), (None, None));
    }

    #[test]
    fn the_names_of_the_contract() {
        let states = [
            DriftState::None,
            DriftState::Changed,
            DriftState::Gone,
            DriftState::Unresolved,
        ];
        let names: Vec<&str> = states.iter().map(|s| s.as_str()).collect();
        assert_eq!(names, ["none", "changed", "gone", "unresolved"]);
        let bases = [DriftBasis::Symbol, DriftBasis::Lines, DriftBasis::Blob];
        let names: Vec<&str> = bases.iter().map(|s| s.as_str()).collect();
        assert_eq!(names, ["symbol", "lines", "blob"]);
    }
}
