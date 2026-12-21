//! The parsed forms of a note and of what its lines carry (contract 4.1 to 4.4).
//!
//! The types of the reference's `vault/mod.rs`, with the same names and fields, and the
//! two types of `mcp/types.rs` the format needs: [`Provenance`] and [`CodeLoc`].

use std::fmt;

use crate::date::NoteDate;
use crate::ids::Oid;

/// The tag a note line carries. A line with none has no provenance.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Provenance {
    Stated,
    Inferred,
    Hunch,
}

impl Provenance {
    /// Every tag, in the order of the contract.
    pub const ALL: [Provenance; 3] = [Provenance::Stated, Provenance::Inferred, Provenance::Hunch];

    /// The word after the `#` of the tag.
    pub fn as_str(&self) -> &'static str {
        match self {
            Provenance::Stated => "stated",
            Provenance::Inferred => "inferred",
            Provenance::Hunch => "hunch",
        }
    }

    /// The tag whose word is exactly `text`.
    pub fn parse(text: &str) -> Option<Provenance> {
        match text {
            "stated" => Some(Provenance::Stated),
            "inferred" => Some(Provenance::Inferred),
            "hunch" => Some(Provenance::Hunch),
            _ => None,
        }
    }
}

impl fmt::Display for Provenance {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// `note.layer`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Layer {
    /// Under `sources/`: immutable, indexed as text only.
    Source,
    /// Every other note: its observation and relation lines are parsed.
    Derived,
}

impl Layer {
    pub fn as_str(&self) -> &'static str {
        match self {
            Layer::Source => "source",
            Layer::Derived => "derived",
        }
    }

    /// The layer of a note from its path relative to the vault.
    pub fn of_path(path: &str) -> Layer {
        if path == "sources" || path.starts_with("sources/") {
            Layer::Source
        } else {
            Layer::Derived
        }
    }
}

/// The fragment of a `code://` anchor (contract 4.3).
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Fragment {
    /// `#L10-L42`, or `#L10` with both ends equal.
    Lines(u32, u32),
    /// A qualified name, as in `sym.qname`.
    Symbol(String),
}

/// A parsed `code://` anchor.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Anchor {
    /// The anchor exactly as written, without anything that followed it on the line.
    pub raw: String,
    /// The repository id: the longest configured id that prefixes the rest, else the
    /// first three segments.
    pub repo: String,
    /// False when `repo` is not a configured repository; drift is then `unresolved`.
    pub repo_known: bool,
    /// Percent-decoded. Empty for a whole-commit anchor.
    pub path: String,
    pub fragment: Option<Fragment>,
    /// 7 to 64 lowercase hex digits, as written.
    pub commit: String,
}

/// A location in code that a tool served: what `anchor::format_loc` writes an anchor
/// for (contract 5.2).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct CodeLoc {
    pub repo: String,
    pub path: String,
    pub commit: Oid,
    /// First and last line, from 1.
    pub lines: Option<[u32; 2]>,
    pub symbol: Option<String>,
}

/// The `(by:name@id date)` stamp of a line.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Stamp {
    pub name: String,
    /// 8 hex digits. `None` for a legacy stamp, which resolves to an implicit author.
    pub author_id: Option<String>,
    pub date: NoteDate,
}

/// One pointer from a note to a note: a `rel` row before its target is resolved.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pointer {
    /// 1-based line in the file.
    pub line: u32,
    /// Position within the line, from 0.
    pub ord: u32,
    /// The relation type as written, or `src`, `mentions`, `endorses`, `supersedes` or
    /// `contradicts`.
    pub type_: String,
    /// The link target as written: a title, or a path relative to the vault.
    pub target: String,
    /// For `[[Title#^line-id]]` pointers.
    pub to_line_id: Option<String>,
    /// `src` only: `m12`, a date, or `p.41`.
    pub at: Option<String>,
}

/// One observation line of a derived note: an `obs` row before its author is resolved.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Observation {
    /// 1-based line in the file.
    pub line: u32,
    /// `exo_hash::line_id` of the line.
    pub line_id: String,
    pub category: String,
    /// `None` when the line has no tag: a defect.
    pub provenance: Option<Provenance>,
    pub stamp: Option<Stamp>,
    /// `(date)` as the last thing on the line.
    pub obs_date: Option<NoteDate>,
    /// `@effective`: the start, and the exclusive end when given.
    pub effective: Option<(NoteDate, Option<NoteDate>)>,
    /// The `where` of an `(unsourced - owner fiat, where)` marker.
    pub unsourced: Option<String>,
    /// True when the line has a `src:` citation, a `code://` anchor or the unsourced
    /// marker. False is a defect.
    pub has_evidence: bool,
}

/// A note, parsed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ParsedNote {
    /// Frontmatter `title`, else the first heading, else the file name without `.md`.
    pub title: String,
    /// Frontmatter `type`.
    pub type_: Option<String>,
    /// Frontmatter `author`, a legacy name.
    pub author: Option<String>,
    pub layer: Layer,
    /// SHA-256 of the file's bytes.
    pub checksum: [u8; 32],
    /// [`crate::text::count_lines`] of the file.
    pub lines: u32,
    /// Empty for a source note. In file order.
    pub observations: Vec<Observation>,
    /// Relation lines, `src:` citations, wiki-links and line pointers. Empty for a
    /// source note. In file order.
    pub pointers: Vec<Pointer>,
    /// `(line, position within the line, anchor)`. Empty for a source note.
    pub anchors: Vec<(u32, u32, Anchor)>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn provenance_words() {
        for p in Provenance::ALL {
            assert_eq!(Provenance::parse(p.as_str()), Some(p));
            assert_eq!(p.to_string(), p.as_str());
        }
        for odd in ["", "Stated", "stated ", "extracted", "hunch\0"] {
            assert_eq!(Provenance::parse(odd), None, "{odd:?}");
        }
    }

    #[test]
    fn layers() {
        assert_eq!(Layer::of_path("sources/a.md"), Layer::Source);
        assert_eq!(Layer::of_path("sources"), Layer::Source);
        assert_eq!(Layer::of_path("sources2/a.md"), Layer::Derived);
        assert_eq!(Layer::of_path("a/sources/b.md"), Layer::Derived);
        assert_eq!(Layer::of_path(""), Layer::Derived);
        assert_eq!(Layer::Source.as_str(), "source");
        assert_eq!(Layer::Derived.as_str(), "derived");
    }
}
