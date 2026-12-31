//! What the queries answer with: the note parts of the reference's `mcp/types.rs`.
//!
//! Every vault and path in these types is inside a [`NoteLoc`], which only the gate
//! makes. Drift is left out everywhere (it needs git): an anchor is given as written.

use exo_access::IdentityTrust;
use exo_vault::Provenance;
use exo_write::{AuthorKind, AuthorOrigin, Trust};

use crate::gate::NoteLoc;

/// An author, as a `read` at `detailed` gives it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AuthorOut {
    pub id: String,
    pub kind: AuthorKind,
    pub actor: String,
    pub chain: Vec<String>,
    /// `(agent, owner)`, in agent order.
    pub owners: Vec<(String, String)>,
    pub identity_trust: IdentityTrust,
    pub model: Option<String>,
    pub model_trust: Option<Trust>,
    pub harness: Option<String>,
    pub harness_trust: Option<Trust>,
    pub origin: AuthorOrigin,
}

impl AuthorOut {
    /// The actor's name: what follows `person:` or `agent:`.
    pub fn actor_name(&self) -> &str {
        name_of(&self.actor)
    }

    /// The name of the identity the work is for: the first of the chain.
    pub fn for_whom_name(&self) -> &str {
        match self.chain.first() {
            Some(first) => name_of(first),
            None => name_of(&self.actor),
        }
    }
}

pub(crate) fn name_of(identity: &str) -> &str {
    match identity.split_once(':') {
        Some((_, name)) => name,
        None => identity,
    }
}

/// Who wrote a line, in short.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct By {
    pub actor: String,
    pub kind: AuthorKind,
}

/// When a line holds: from `from`, inclusive, to `to`, exclusive, or open.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Validity {
    pub from: String,
    pub to: Option<String>,
}

/// A `src:` citation of a line.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SourceRef {
    pub target: String,
    pub at: Option<String>,
    pub resolved: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum PointerType {
    Endorses,
    Supersedes,
    Contradicts,
}

impl PointerType {
    pub fn as_str(&self) -> &'static str {
        match self {
            PointerType::Endorses => "endorses",
            PointerType::Supersedes => "supersedes",
            PointerType::Contradicts => "contradicts",
        }
    }

    pub fn parse(s: &str) -> Option<PointerType> {
        match s {
            "endorses" => Some(PointerType::Endorses),
            "supersedes" => Some(PointerType::Supersedes),
            "contradicts" => Some(PointerType::Contradicts),
            _ => None,
        }
    }
}

/// A pointer of a review line at the line it reviews.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PointerOut {
    pub type_: PointerType,
    pub target: String,
    pub line_id: String,
    pub resolved: bool,
}

/// A `code://` anchor of a line, as written and in parts. Its drift is the caller's
/// to compute.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AnchorAt {
    pub anchor: String,
    pub line: u32,
    pub repo: String,
    pub repo_known: bool,
    pub path: String,
    pub fragment: Option<String>,
    pub commit: String,
}

/// One observation line, in full.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ObsLine {
    pub loc: NoteLoc,
    pub category: String,
    pub provenance: Option<Provenance>,
    pub author: AuthorOut,
    pub written: Option<String>,
    pub date: Option<String>,
    pub valid: Option<Validity>,
    pub sources: Vec<SourceRef>,
    pub unsourced: Option<String>,
    pub pointers: Vec<PointerOut>,
    pub anchors: Vec<AnchorAt>,
    pub write_id: Option<String>,
    pub superseded_by: Vec<NoteLoc>,
}

/// A line of a span that later lines replace.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Superseded {
    pub line: u32,
    pub by: Vec<NoteLoc>,
}

/// A span of a note.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadResult {
    pub loc: NoteLoc,
    /// The text of the span, byte for byte as the file has it (bytes that are not
    /// UTF-8 replaced, as the reference replaces them).
    pub text: String,
    pub truncated: bool,
    pub next: Option<[u32; 2]>,
    /// For a derived note: every anchor in the span. (The reference lists those whose
    /// drift is not `none`.)
    pub anchors: Option<Vec<AnchorAt>>,
    pub superseded: Vec<Superseded>,
    /// At `detailed`, for a derived note: every observation line in the span.
    pub lines: Option<Vec<ObsLine>>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum LinkKind {
    Anchor,
    Relation,
    Evidence,
}

impl LinkKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            LinkKind::Anchor => "anchor",
            LinkKind::Relation => "relation",
            LinkKind::Evidence => "evidence",
        }
    }
}

/// A place in code: a file, or lines or a symbol of it, at a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CodeLoc {
    pub repo: String,
    pub path: String,
    /// Full lowercase hex.
    pub commit: String,
    pub lines: Option<[u32; 2]>,
    pub symbol: Option<String>,
}

/// One end of a link.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LinkEnd {
    Note(NoteLoc),
    Code(CodeLoc),
    Commit {
        repo: String,
        commit: String,
    },
    /// An anchor whose commit is not known in full has no location, only its
    /// repository.
    Repo(String),
}

/// An edge of kind `anchor`, `relation` or `evidence`. It starts at a line of a note.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Link {
    pub kind: LinkKind,
    pub from: NoteLoc,
    pub to: LinkEnd,
    pub depth: u32,
    /// The relation's type.
    pub name: Option<String>,
    /// For an anchor: the anchor as written.
    pub anchor: Option<AnchorAt>,
    pub by: Option<By>,
    /// At `detailed`: the text of the line the link starts at.
    pub text: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Group {
    pub key: String,
    pub count: u64,
}

/// A hit of a note search.
#[derive(Clone, Debug, PartialEq)]
pub struct Hit {
    pub loc: NoteLoc,
    pub score: f64,
    pub by: Option<By>,
    pub text: Option<Vec<String>>,
    pub line: Option<ObsLine>,
    /// For a partial match: how many of the query's words the line holds.
    pub matched: Option<u32>,
    pub superseded_by: Vec<NoteLoc>,
}
