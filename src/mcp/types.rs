//! The response shapes of contract section 3.2, one Rust type per `ts` type, with the
//! same field names.
//!
//! - A field marked `?` in the contract is an `Option` (or a `Vec` for `Base.resolved`)
//!   and is left out of the JSON when absent.
//! - A field typed `T | null` in the contract is an `Option` that serialises as `null`.
//! - `A & B` intersections are written out as one struct, so the field order in the JSON
//!   is the order below and never depends on a map.
//! - String unions are enums; each has `as_str()` and `parse()` for use as SQL values.
//!
//! These are data only. Nothing here opens a file or a database.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

pub use crate::access::IdentityTrust;

pub use crate::util::Oid;

/// Defines an enum whose variants are fixed strings, in JSON and in SQL.
macro_rules! string_enum {
    ($(#[$meta:meta])* $name:ident { $($(#[$vmeta:meta])* $variant:ident => $text:literal),+ $(,)? }) => {
        $(#[$meta])*
        #[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
        pub enum $name { $($(#[$vmeta])* $variant),+ }

        impl $name {
            /// Every value, in the order the contract lists them.
            pub const ALL: &'static [$name] = &[$($name::$variant),+];

            /// The string used in JSON, in vault text and in SQL.
            pub const fn as_str(&self) -> &'static str {
                match self { $($name::$variant => $text),+ }
            }

            /// The value for a string, or `None` when it is not one of them.
            pub fn parse(s: &str) -> Option<$name> {
                match s { $($text => Some($name::$variant),)+ _ => None }
            }
        }

        impl std::fmt::Display for $name {
            fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str(self.as_str())
            }
        }

        impl Serialize for $name {
            fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
                s.serialize_str(self.as_str())
            }
        }

        impl<'de> Deserialize<'de> for $name {
            fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
                let s = String::deserialize(d)?;
                $name::parse(&s).ok_or_else(|| {
                    serde::de::Error::unknown_variant(&s, &[$($text),+])
                })
            }
        }
    };
}

// ---- input types shared by several tools (tools-v2.json $defs) ----

string_enum! {
    /// `Verbosity`: every tool takes it.
    #[derive(Default)]
    Verbosity {
        #[default]
        Concise => "concise",
        Detailed => "detailed",
    }
}

impl Verbosity {
    pub fn is_detailed(&self) -> bool {
        matches!(self, Verbosity::Detailed)
    }
}

/// `AuthorFilter` of `search` and `history`. At least one field is set.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuthorFilter {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kind: Option<AuthorKind>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub principal: Option<String>,
    /// Agent name on note lines; tool name on commits.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub agent: Option<String>,
    /// `provider/model`. A trailing `*` matches a prefix.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    /// Commit author by name or email, after mailmap.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub person: Option<String>,
}

// ---- shared ----

/// `[first, last]`, 1-based, inclusive.
pub type Lines = [u32; 2];

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct CodeLoc {
    pub repo: String,
    pub path: String,
    pub commit: Oid,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lines: Option<Lines>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub symbol: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct CommitLoc {
    pub repo: String,
    pub commit: Oid,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct NoteLoc {
    /// The vault that holds the note (contract 7.2): `org`, `team/<name>`,
    /// `person/<name>` or `agent/<name>`.
    pub vault: String,
    /// Path relative to the vault.
    pub note: String,
    /// `sha256:` and 64 hex digits.
    pub checksum: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lines: Option<Lines>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line_id: Option<String>,
}

/// `CodeLoc | CommitLoc | NoteLoc`. The JSON carries no tag: a `path` beside `repo` makes
/// it a code location, `repo` alone a commit, and `note` a note.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Loc {
    Code(CodeLoc),
    Commit(CommitLoc),
    Note(NoteLoc),
}

impl From<CodeLoc> for Loc {
    fn from(l: CodeLoc) -> Self {
        Loc::Code(l)
    }
}

impl From<CommitLoc> for Loc {
    fn from(l: CommitLoc) -> Self {
        Loc::Commit(l)
    }
}

impl From<NoteLoc> for Loc {
    fn from(l: NoteLoc) -> Self {
        Loc::Note(l)
    }
}

string_enum! {
    /// What a `When` argument was read as.
    ResolvedAs { Commit => "commit", Ref => "ref", Date => "date" }
}

/// What one `When` argument resolved to in one repository.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Resolved {
    /// The argument as the caller wrote it.
    pub input: String,
    #[serde(rename = "as")]
    pub as_: ResolvedAs,
    pub repo: String,
    /// The tracked ref whose first-parent chain was used.
    #[serde(rename = "ref")]
    pub ref_: String,
    pub commit: Oid,
    /// Committer time of `commit`, RFC 3339 in UTC.
    pub commit_time: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct Group {
    pub key: String,
    pub count: u64,
}

string_enum! {
    /// The provenance of parser output. Note lines never carry it (contract 4.2).
    Extracted { Extracted => "extracted" }
}

/// The label every derived edge carries (contract rule 6, and the tier table in 2.1).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct Label {
    pub provenance: Extracted,
    /// `scip`, `import`, `unique-name`, `fuzzy`, `manifest`, `proto` or
    /// `route-literal`.
    pub resolver: String,
    /// 1 to 4.
    pub tier: u8,
}

impl Label {
    pub fn new(resolver: impl Into<String>, tier: u8) -> Label {
        Label {
            provenance: Extracted::Extracted,
            resolver: resolver.into(),
            tier,
        }
    }
}

string_enum! {
    Trust { Configured => "configured", ClientReported => "client-reported" }
}

string_enum! {
    /// Who wrote something. `Unknown` means no signal; it is never read as `Human`.
    AuthorKind { Human => "human", Ai => "ai", Mixed => "mixed", Unknown => "unknown" }
}

string_enum! {
    /// `Record`: a file under `.exograph/authors/`. `Implicit`: a legacy name.
    AuthorOrigin { Record => "record", Implicit => "implicit" }
}

/// An author (contract 7.6): who wrote, for whom, and who answers for each agent.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Author {
    /// 8 hex digits.
    pub id: String,
    pub kind: AuthorKind,
    /// The identity that wrote, as `person:<name>` or `agent:<name>`: the last of
    /// `chain`.
    pub actor: String,
    /// From the identity the work was for to the actor. A version 1 record is a chain
    /// of one.
    pub chain: Vec<String>,
    /// The owner of each agent in the chain at the time of writing, by agent.
    pub owners: BTreeMap<String, String>,
    pub identity_trust: IdentityTrust,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model_trust: Option<Trust>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub harness: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub harness_trust: Option<Trust>,
    pub origin: AuthorOrigin,
}

impl Author {
    /// The actor's name without its kind: the name on a line's stamp.
    pub fn actor_name(&self) -> &str {
        self.actor
            .split_once(':')
            .map_or(self.actor.as_str(), |(_, name)| name)
    }

    /// The chain's first name, the one the work was for.
    pub fn for_whom_name(&self) -> &str {
        let first = self
            .chain
            .first()
            .map_or(self.actor.as_str(), String::as_str);
        first.split_once(':').map_or(first, |(_, name)| name)
    }
}

string_enum! {
    /// Contract 4.3.
    DriftState { None => "none", Changed => "changed", Gone => "gone", Unresolved => "unresolved" }
}

string_enum! {
    /// What a drift check compared.
    DriftBasis { Symbol => "symbol", Lines => "lines", Blob => "blob" }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Drift {
    /// The `code://` anchor as written.
    pub anchor: String,
    /// Line of the note that holds the anchor, 1-based.
    pub line: u32,
    pub drift: DriftState,
    pub basis: DriftBasis,
    /// The head commit the flag was computed against.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub head: Option<Oid>,
}

string_enum! {
    /// `change.status`.
    FileStatus { Added => "A", Modified => "M", Deleted => "D", TypeChanged => "T" }
}

string_enum! {
    /// `sym_touch.touch`.
    Touch { Added => "A", Modified => "M", Deleted => "D" }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Person {
    pub name: String,
    pub email: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct FileChange {
    pub path: String,
    pub status: FileStatus,
    /// Lines added. Absent for a binary file.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub added: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deleted: Option<u64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct SymbolTouch {
    pub path: String,
    /// Qualified name.
    pub symbol: String,
    pub touch: Touch,
}

/// One attribution signal found on a commit (`contrib` row).
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Contrib {
    pub kind: AuthorKind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    /// `co-authored-by`, `assisted-by`, `ai-assisted-by` or `git-ai-note`.
    pub signal: String,
    /// 1 to 3.
    pub tier: u8,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Commit {
    pub loc: CommitLoc,
    /// Committer time, RFC 3339 in UTC.
    pub time: String,
    pub subject: String,
    // detailed
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub author: Option<Person>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parents: Option<Vec<Oid>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub body: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub files: Option<Vec<FileChange>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub symbols: Option<Vec<SymbolTouch>>,
    /// At `detailed`, an empty list means no attribution signal, which means unknown.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub contrib: Option<Vec<Contrib>>,
    /// `files` or `symbols` holds only the first 500 entries, or `subject` or `body`
    /// was shortened to fit the answer's byte cap.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

string_enum! {
    /// The tag a note line carries. A line with none has `provenance: null`.
    Provenance { Stated => "stated", Inferred => "inferred", Hunch => "hunch" }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Validity {
    /// `YYYY-MM-DD`, inclusive.
    pub from: String,
    /// `YYYY-MM-DD`, exclusive. Absent while open.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub to: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct SourceRef {
    /// The link target as written.
    pub target: String,
    /// `m12`, a date, or `p.41`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub at: Option<String>,
    pub resolved: bool,
}

string_enum! {
    PointerType { Endorses => "endorses", Supersedes => "supersedes", Contradicts => "contradicts" }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Pointer {
    #[serde(rename = "type")]
    pub type_: PointerType,
    pub target: String,
    pub line_id: String,
    pub resolved: bool,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ObsLine {
    pub loc: NoteLoc,
    pub category: String,
    /// `null` when the line carries no tag.
    pub provenance: Option<Provenance>,
    pub author: Author,
    /// The stamp date.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub written: Option<String>,
    /// The observation date.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub date: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub valid: Option<Validity>,
    pub sources: Vec<SourceRef>,
    /// The `where` of an unsourced marker.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unsourced: Option<String>,
    pub pointers: Vec<Pointer>,
    pub anchors: Vec<Drift>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub write_id: Option<String>,
    /// The lines that supersede this one (contract 4.4), so that a reader need not
    /// work out which way a `supersedes` pointer runs.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub superseded_by: Vec<NoteLoc>,
}

/// A line of a note span that later lines supersede (contract 4.4).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Superseded {
    pub line: u32,
    /// The lines that supersede it.
    pub by: Vec<NoteLoc>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct NoteRead {
    /// The vault of the note (contract 7.5). Absent in a version 1 log entry, whose
    /// notes are all in the vault of the entry.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub vault: String,
    pub path: String,
    pub checksum: String,
}

/// What the server served to a session before a write (contract 5.2).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReadSet {
    /// `code://` anchors at the granularity served.
    pub code: Vec<String>,
    /// Whole-commit anchors.
    pub commits: Vec<String>,
    pub notes: Vec<NoteRead>,
    /// Calls per tool. A sorted map, so the log line is stable.
    pub tools: BTreeMap<String, u64>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct SymbolInfo {
    pub loc: CodeLoc,
    pub kind: String,
    pub name: String,
    // detailed
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub signature: Option<String>,
    /// Qualified name of the enclosing symbol.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parent: Option<String>,
    /// Number of resolved references to it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub refs: Option<u64>,
}

// ---- search ----

string_enum! {
    Scope { Code => "code", Notes => "notes", Commits => "commits", Diffs => "diffs" }
}

/// A scope that a filter could not match (contract rule 5).
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct Skipped {
    pub scope: String,
    pub filter: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Hit {
    pub loc: Loc,
    pub scope: Scope,
    pub score: f64,
    /// code: references to the enclosing symbol.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub refs: Option<u64>,
    /// code: the best tier among those references.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tier: Option<u8>,
    /// notes: who wrote an observation line (contract 7.6), so that it needs no second
    /// call.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub by: Option<By>,
    // detailed
    /// The matching lines, verbatim.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<Vec<String>>,
    /// code: the enclosing symbol's signature.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub signature: Option<String>,
    /// notes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub line: Option<ObsLine>,
    /// commits, diffs.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commit: Option<Commit>,
    /// In an answer marked `match: "partial"`: how many of the query's words the hit
    /// holds.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub matched: Option<u32>,
    /// Something in this object was shortened to keep the answer under its byte cap
    /// (contract 3.2, "Cuts"). Absent when nothing was.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
    /// notes: the lines that supersede this observation line (contract 4.4).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub superseded_by: Vec<NoteLoc>,
}

/// Who wrote a note line, in short: the actor and its kind (contract 7.6).
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct By {
    pub actor: String,
    pub kind: AuthorKind,
}

/// `Base & Page & { hits?, groups?, skipped?, vaults? }`.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct SearchResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub more: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cursor: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hits: Option<Vec<Hit>>,
    /// Replaces `hits` when `group_by` is set.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub groups: Option<Vec<Group>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub skipped: Option<Vec<Skipped>>,
    /// The vaults searched, when notes were (contract 7.3). Never one outside the
    /// caller's reach.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vaults: Option<Vec<String>>,
    /// `"partial"` when no hit holds every word of a `words` query and the hits are
    /// the notes lines that hold the most of them.
    #[serde(rename = "match", default, skip_serializing_if = "Option::is_none")]
    pub match_: Option<String>,
    /// With `match`: how many different words the query has.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub words: Option<u32>,
    /// What a glob or the default selected and that was not searched because it has
    /// no index yet.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unindexed: Option<Unindexed>,
    /// Commit scans that reached their limit on work before the end of the range.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub partial: Option<Vec<PartialScan>>,
    /// Something in this object was shortened to keep the answer under its byte cap
    /// (contract 3.2, "Cuts"). Absent when nothing was.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

/// `SearchResult.unindexed`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Unindexed {
    /// Repositories without an index yet, in id order.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub repos: Vec<String>,
    /// True when notes were not searched because the vaults are not indexed yet.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub notes: bool,
}

/// `SearchResult.partial`: a scan that stopped at its limit on work. Either a scan of
/// commits or diffs in `repo`: the hits cover the commits after `stopped_at`, and
/// `until: stopped_at` (with a narrower `path`) asks for the rest. Or the notes search,
/// which ranks at most [`crate::vault::NOTE_SEARCH_MAX_HITS`] hits: it stopped inside
/// `note` of `vault`, and its hits rank the notes before that one in vault and path
/// order and the lines of it read so far; a narrower `path`, `vault` or query asks for
/// the rest.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct PartialScan {
    /// The repository of a commit scan.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub repo: Option<String>,
    /// The commit the scan stopped inside; absent when it stopped before any commit.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stopped_at: Option<Oid>,
    /// The vault of the note the notes search stopped inside.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vault: Option<String>,
    /// The note the notes search stopped inside, a path in `vault`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

// ---- read ----

/// `Base & { loc, text, truncated, next?, drift?, ... }`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ReadResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub loc: Loc,
    /// A file span, a note span, or a unified diff, verbatim.
    pub text: String,
    pub truncated: bool,
    /// The next span to ask for when `truncated`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next: Option<Lines>,
    /// note: every anchor in the span whose drift is not `none`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drift: Option<Vec<Drift>>,
    /// note: every observation line in the span that a later line supersedes.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub superseded: Vec<Superseded>,
    // detailed
    /// code: symbols overlapping the span.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub outline: Option<Vec<SymbolInfo>>,
    /// code: observation lines whose anchors point into the span.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cited_by: Option<Vec<NoteLoc>>,
    /// note: every observation line in the span.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lines: Option<Vec<ObsLine>>,
    /// diff.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commit: Option<Commit>,
    /// The vaults looked in: for a note, and for `cited_by` (contract 7.3).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vaults: Option<Vec<String>>,
    /// Something in this object was shortened to keep the answer under its byte cap
    /// (contract 3.2, "Cuts"). Absent when nothing was.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

// ---- symbol ----

string_enum! {
    /// `edge.kind`.
    EdgeKind { Call => "call", Import => "import", Type => "type" }
}

/// `Label & { from, to, kind, depth, text? }`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct SymbolEdge {
    pub provenance: Extracted,
    pub resolver: String,
    pub tier: u8,
    pub from: CodeLoc,
    pub to: CodeLoc,
    pub kind: EdgeKind,
    pub depth: u32,
    // detailed
    /// The line at `from`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    /// Something in this object was shortened to keep the answer under its byte cap
    /// (contract 3.2, "Cuts"). Absent when nothing was.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

/// `Base & Page & { symbols?, edges?, exhaustive }`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SymbolResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub more: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cursor: Option<String>,
    /// op definitions, outline.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub symbols: Option<Vec<SymbolInfo>>,
    /// op references, callers, callees.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub edges: Option<Vec<SymbolEdge>>,
    /// True only if every edge is tier 1; otherwise more may exist.
    pub exhaustive: bool,
}

// ---- map ----

string_enum! {
    NodeKind { Root => "root", Group => "group", Repo => "repo", Dir => "dir", File => "file" }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct MapChild {
    pub node: String,
    /// `group`, `repo`, `dir` or `file`.
    pub kind: NodeKind,
    pub files: u64,
    pub bytes: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LangBytes {
    pub lang: String,
    pub bytes: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Route {
    pub name: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub method: Option<String>,
    pub loc: CodeLoc,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ModuleDegree {
    pub path: String,
    pub in_degree: u64,
}

/// Counted back from the head commit's time, not from now. `days` is always 90.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Churn {
    pub days: u32,
    pub commits: u64,
    pub authors: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct OwnerRule {
    pub pattern: String,
    pub owners: Vec<String>,
}

/// `Base & { node, kind, children, notes, truncated, ... }`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct MapResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub node: String,
    /// `root`, `group`, `repo` or `dir`.
    pub kind: NodeKind,
    pub children: Vec<MapChild>,
    /// Observation lines anchored at or below this node.
    pub notes: Vec<NoteLoc>,
    /// Lists were cut to fit `budget_tokens`.
    pub truncated: bool,
    // detailed
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub languages: Option<Vec<LangBytes>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub manifests: Option<Vec<CodeLoc>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub entry_points: Option<Vec<CodeLoc>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub routes: Option<Vec<Route>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub top_modules: Option<Vec<ModuleDegree>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub churn: Option<Churn>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owners: Option<Vec<OwnerRule>>,
    /// The vaults whose notes `notes` was taken from (contract 7.3).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vaults: Option<Vec<String>>,
}

// ---- history ----

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BlameSpan {
    pub lines: Lines,
    pub commit: Commit,
    /// The blame reached its limit on work before it found where these lines came
    /// from: they are unchanged since `commit`, which may not be where they were
    /// written. Absent otherwise.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ActivityGroup {
    pub key: String,
    pub commits: u64,
    pub added: u64,
    pub deleted: u64,
    pub authors: u64,
}

/// Set when `author` or `kind` was used: AI counts are a lower bound.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Signals {
    pub commits: u64,
    pub with_signal: u64,
}

/// `Base & Page & { commits?, blame?, groups?, signals? }`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HistoryResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub more: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cursor: Option<String>,
    /// op log, pickaxe; newest first.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commits: Option<Vec<Commit>>,
    /// op blame; in line order.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub blame: Option<Vec<BlameSpan>>,
    /// op activity.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub groups: Option<Vec<ActivityGroup>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub signals: Option<Signals>,
}

// ---- links ----

string_enum! {
    LinkKind {
        Package => "package", Schema => "schema", Route => "route",
        Anchor => "anchor", Relation => "relation", Evidence => "evidence",
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct RepoRef {
    pub repo: String,
}

/// `Loc | { repo: string }`: one end of a link.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(untagged)]
pub enum LinkEnd {
    Loc(Loc),
    Repo(RepoRef),
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Link {
    pub kind: LinkKind,
    pub from: LinkEnd,
    pub to: LinkEnd,
    pub depth: u32,
    /// Package, service or route name; relation type.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    /// package, schema, route.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub label: Option<Label>,
    /// anchor.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drift: Option<Drift>,
    /// anchor, relation, evidence: who wrote the observation line at `from`; absent
    /// when that line is not an observation line.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub by: Option<By>,
    // detailed
    /// The source line that states the link.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    /// Something in this object was shortened to keep the answer under its byte cap.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<bool>,
}

/// `Base & Page & { edges?, groups? }`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct LinksResult {
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resolved: Vec<Resolved>,
    pub more: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cursor: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub edges: Option<Vec<Link>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub groups: Option<Vec<Group>>,
    /// The vaults whose notes the walk could reach (contract 7.3).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vaults: Option<Vec<String>>,
}

// ---- note_append ----

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct WrittenLine {
    /// Line number in the note after the write, 1-based.
    pub line: u32,
    pub line_id: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct AppendResult {
    /// The vault written (contract 7.3).
    pub vault: String,
    pub note: String,
    /// The note's checksum after the write.
    pub checksum: String,
    pub write_id: String,
    pub author: Author,
    pub written: Vec<WrittenLine>,
    // detailed
    /// The lines exactly as written.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<Vec<String>>,
    /// The read-set, as logged (contract 5.2).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub served: Option<ReadSet>,
}

// ---- status ----

string_enum! {
    /// `Indexer`: this process holds the lease. `Reader`: another one does.
    Role { Indexer => "indexer", Reader => "reader" }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServerInfo {
    pub version: String,
    pub schema: u32,
    pub role: Role,
    /// The root's organisation.
    pub principal: String,
    /// The name of the identity making the calls, when the session has one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub agent: Option<String>,
    /// The session's chain (contract 7.6), when it has one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chain: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub identity_trust: Option<IdentityTrust>,
    /// The vaults this session reads (contract 7.6), in text order.
    #[serde(default)]
    pub vaults: Vec<String>,
    /// Of those, the vaults it may write to; the first is where a `note_append`
    /// without `vault` goes. Empty when the session cannot write.
    #[serde(default)]
    pub write_vaults: Vec<String>,
    /// Why the server does not use the `exograph.toml` that is on disk now and goes on
    /// with the last good one; left out when it uses it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub config_error: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Totals {
    pub repos: u64,
    pub behind: u64,
    pub max_lag_seconds: u64,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct VaultStatus {
    pub notes: u64,
    pub lines: u64,
    /// Observation lines with no provenance tag or no evidence.
    pub defects: u64,
    /// Anchors whose drift is not `none`.
    pub drifted: u64,
    /// Author records whose id does not match their fields (contract 5.1).
    pub rejected_authors: u64,
    /// Notes the index left out.
    pub skipped: VaultSkipped,
    /// Hosted mode: the commit ticks in a row that failed for these vaults, since the
    /// last commit of each that succeeded (contract 7.7); left out when 0.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub failed_commits: u64,
}

/// The notes of the vaults a caller reads that the index left out (contract 3.2).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct VaultSkipped {
    /// Notes over 8 MiB: not indexed, and not served (`not_found`, contract 3.3).
    pub oversize: u64,
    /// Notes, directories and write-log files the server could not read.
    pub unreadable: u64,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SkippedCounts {
    pub binary: u64,
    pub oversize: u64,
    pub not_utf8: u64,
    /// Commits whose change, or notes tree, was not indexed because it expands past the
    /// tree budget (a "git bomb"); left out when there are none.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub commits: u64,
}

fn is_zero(n: &u64) -> bool {
    *n == 0
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct RepoStatus {
    pub repo: String,
    #[serde(rename = "ref")]
    pub ref_: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub indexed: Option<Oid>,
    /// 0 when up to date; `null` before the first remote check.
    pub lag_seconds: Option<u64>,
    // detailed
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub indexed_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub remote: Option<Oid>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub checked_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub blobs: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text_bytes: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub symbols: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commits: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub skipped: Option<SkippedCounts>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct StatusResult {
    pub server: ServerInfo,
    pub totals: Totals,
    /// concise: only repositories that are behind or were named in the call.
    pub repos: Vec<RepoStatus>,
    pub vault: VaultStatus,
    // detailed
    /// How this session's writes will be attributed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub author: Option<Author>,
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn oid() -> Oid {
        Oid::from_hex("4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c").unwrap()
    }

    fn round_trip<T>(value: &T) -> Value
    where
        T: Serialize + for<'de> Deserialize<'de> + PartialEq + std::fmt::Debug,
    {
        let json = serde_json::to_value(value).unwrap();
        let back: T = serde_json::from_value(json.clone()).unwrap();
        assert_eq!(&back, value);
        json
    }

    fn author() -> Author {
        Author {
            id: "015ee0e9".into(),
            kind: AuthorKind::Ai,
            actor: "agent:claude-code".into(),
            chain: vec!["person:alex".into(), "agent:claude-code".into()],
            owners: [("agent:claude-code".to_string(), "person:alex".to_string())]
                .into_iter()
                .collect(),
            identity_trust: IdentityTrust::Local,
            model: Some("anthropic/claude-fable-5-2".into()),
            model_trust: Some(Trust::ClientReported),
            harness: None,
            harness_trust: None,
            origin: AuthorOrigin::Record,
        }
    }

    #[test]
    fn string_enums() {
        assert_eq!(Verbosity::default(), Verbosity::Concise);
        assert_eq!(Verbosity::parse("detailed"), Some(Verbosity::Detailed));
        assert_eq!(Verbosity::parse("verbose"), None);
        assert!(Verbosity::Detailed.is_detailed());
        assert_eq!(Trust::ClientReported.as_str(), "client-reported");
        assert_eq!(FileStatus::TypeChanged.to_string(), "T");
        assert_eq!(AuthorKind::ALL.len(), 4);
        assert_eq!(json!(DriftState::None), json!("none"));
        assert!(serde_json::from_value::<AuthorKind>(json!("robot")).is_err());
        for kind in LinkKind::ALL {
            assert_eq!(LinkKind::parse(kind.as_str()), Some(*kind));
        }
    }

    #[test]
    fn locs_are_untagged_and_tell_themselves_apart() {
        let code = Loc::Code(CodeLoc {
            repo: "github.com/acme/payments".into(),
            path: "src/price.rs".into(),
            commit: oid(),
            lines: Some([10, 42]),
            symbol: None,
        });
        let j = round_trip(&code);
        assert_eq!(
            j,
            json!({"repo": "github.com/acme/payments", "path": "src/price.rs",
                   "commit": oid().to_hex(), "lines": [10, 42]})
        );

        let commit = Loc::Commit(CommitLoc {
            repo: "github.com/acme/payments".into(),
            commit: oid(),
        });
        let j = round_trip(&commit);
        assert_eq!(j.as_object().unwrap().len(), 2);

        let note = Loc::Note(NoteLoc {
            vault: String::new(),
            note: "projects/pricing.md".into(),
            checksum: "sha256:00".into(),
            lines: None,
            line_id: Some("7eb7bae91f7a".into()),
        });
        let j = round_trip(&note);
        assert_eq!(j["line_id"], "7eb7bae91f7a");
        assert!(j.get("lines").is_none());

        let end = LinkEnd::Repo(RepoRef {
            repo: "github.com/acme/payments".into(),
        });
        assert_eq!(
            round_trip(&end),
            json!({"repo": "github.com/acme/payments"})
        );
        round_trip(&LinkEnd::Loc(commit));
    }

    #[test]
    fn renamed_fields() {
        let r = Resolved {
            input: "2026-09-30".into(),
            as_: ResolvedAs::Date,
            repo: "github.com/acme/payments".into(),
            ref_: "refs/heads/main".into(),
            commit: oid(),
            commit_time: "2026-09-29T10:00:00Z".into(),
        };
        let j = round_trip(&r);
        assert_eq!(j["as"], "date");
        assert_eq!(j["ref"], "refs/heads/main");
        assert!(j.get("as_").is_none() && j.get("ref_").is_none());

        let p = Pointer {
            type_: PointerType::Supersedes,
            target: "Pricing".into(),
            line_id: "7eb7bae91f7a".into(),
            resolved: true,
        };
        assert_eq!(round_trip(&p)["type"], "supersedes");
    }

    #[test]
    fn nulls_and_absences() {
        let line = ObsLine {
            loc: NoteLoc {
                vault: String::new(),
                note: "projects/pricing.md".into(),
                checksum: "sha256:00".into(),
                lines: Some([12, 12]),
                line_id: Some("7eb7bae91f7a".into()),
            },
            category: "decision".into(),
            provenance: None,
            author: author(),
            written: None,
            date: None,
            valid: None,
            sources: vec![],
            unsourced: None,
            pointers: vec![],
            anchors: vec![],
            write_id: None,
            superseded_by: Vec::new(),
        };
        let j = round_trip(&line);
        assert!(j["provenance"].is_null(), "no tag is null, not absent");
        assert!(j.as_object().unwrap().contains_key("provenance"));
        assert!(j.get("written").is_none());
        assert_eq!(j["sources"], json!([]));
        assert!(j["author"].get("harness").is_none());
        assert_eq!(j["author"]["model_trust"], "client-reported");

        let status = RepoStatus {
            repo: "github.com/acme/payments".into(),
            ref_: "refs/heads/main".into(),
            indexed: None,
            lag_seconds: None,
            indexed_at: None,
            remote: None,
            checked_at: None,
            blobs: None,
            text_bytes: None,
            symbols: None,
            commits: None,
            skipped: None,
        };
        let j = round_trip(&status);
        assert!(j.as_object().unwrap().contains_key("lag_seconds"));
        assert!(j["lag_seconds"].is_null());
        assert_eq!(j.as_object().unwrap().len(), 3);
    }

    #[test]
    fn results_keep_base_and_page_fields_flat() {
        let res = SearchResult {
            vaults: None,
            resolved: vec![],
            more: false,
            cursor: None,
            hits: Some(vec![Hit {
                by: None,
                loc: Loc::Commit(CommitLoc {
                    repo: "r".into(),
                    commit: oid(),
                }),
                scope: Scope::Commits,
                score: 1.5,
                refs: None,
                tier: None,
                text: None,
                signature: None,
                line: None,
                commit: None,
                matched: None,
                cut: None,
                superseded_by: Vec::new(),
            }]),
            groups: None,
            skipped: Some(vec![Skipped {
                scope: "notes".into(),
                filter: "lang".into(),
            }]),
            match_: None,
            words: None,
            unindexed: None,
            partial: None,
            cut: None,
        };
        let j = round_trip(&res);
        assert!(
            j.get("resolved").is_none(),
            "absent when no When argument was given"
        );
        assert_eq!(j["more"], false);
        assert_eq!(j["hits"][0]["scope"], "commits");
        assert!(j.get("groups").is_none());

        let edge = SymbolEdge {
            provenance: Extracted::Extracted,
            resolver: "unique-name".into(),
            tier: 3,
            from: CodeLoc {
                repo: "r".into(),
                path: "a.rs".into(),
                commit: oid(),
                lines: Some([3, 3]),
                symbol: Some("main".into()),
            },
            to: CodeLoc {
                repo: "r".into(),
                path: "b.rs".into(),
                commit: oid(),
                lines: Some([1, 9]),
                symbol: Some("PricingClient.price".into()),
            },
            kind: EdgeKind::Call,
            depth: 1,
            text: None,
            cut: None,
        };
        let j = round_trip(&edge);
        assert_eq!(j["provenance"], "extracted");
        assert_eq!(j["tier"], 3);
        assert_eq!(Label::new("manifest", 1).provenance, Extracted::Extracted);

        let sym = SymbolResult {
            exhaustive: false,
            edges: Some(vec![edge]),
            ..Default::default()
        };
        assert_eq!(round_trip(&sym)["exhaustive"], false);
    }

    #[test]
    fn commit_detail_is_optional() {
        let concise = Commit {
            loc: CommitLoc {
                repo: "r".into(),
                commit: oid(),
            },
            time: "2026-11-30T22:14:05Z".into(),
            subject: "Fix the cache".into(),
            author: None,
            parents: None,
            body: None,
            files: None,
            symbols: None,
            contrib: None,
            cut: None,
        };
        assert_eq!(round_trip(&concise).as_object().unwrap().len(), 3);

        let detailed = Commit {
            author: Some(Person {
                name: "Ada".into(),
                email: "ada@example.test".into(),
            }),
            parents: Some(vec![]),
            body: Some(String::new()),
            files: Some(vec![FileChange {
                path: "a.bin".into(),
                status: FileStatus::Added,
                added: None,
                deleted: None,
            }]),
            symbols: Some(vec![SymbolTouch {
                path: "a.rs".into(),
                symbol: "main".into(),
                touch: Touch::Modified,
            }]),
            contrib: Some(vec![]),
            ..concise
        };
        let j = round_trip(&detailed);
        assert_eq!(
            j["contrib"],
            json!([]),
            "empty means unknown, and is still present"
        );
        assert_eq!(j["files"][0], json!({"path": "a.bin", "status": "A"}));
        assert_eq!(j["symbols"][0]["touch"], "M");
    }

    #[test]
    fn remaining_shapes_round_trip() {
        let map = MapResult {
            vaults: None,
            resolved: vec![],
            node: "github.com/acme".into(),
            kind: NodeKind::Group,
            children: vec![MapChild {
                node: "github.com/acme/payments".into(),
                kind: NodeKind::Repo,
                files: 3,
                bytes: 120,
            }],
            notes: vec![],
            truncated: false,
            languages: None,
            manifests: None,
            entry_points: None,
            routes: None,
            top_modules: None,
            churn: Some(Churn {
                days: 90,
                commits: 4,
                authors: 2,
            }),
            owners: None,
        };
        assert_eq!(round_trip(&map)["churn"]["days"], 90);

        let hist = HistoryResult {
            groups: Some(vec![ActivityGroup {
                key: "2026-11".into(),
                commits: 2,
                added: 10,
                deleted: 1,
                authors: 1,
            }]),
            signals: Some(Signals {
                commits: 2,
                with_signal: 1,
            }),
            ..Default::default()
        };
        round_trip(&hist);

        let link = Link {
            kind: LinkKind::Package,
            from: LinkEnd::Repo(RepoRef { repo: "a".into() }),
            to: LinkEnd::Repo(RepoRef { repo: "b".into() }),
            depth: 1,
            name: Some("serde".into()),
            label: Some(Label::new("manifest", 1)),
            drift: None,
            by: None,
            text: None,
            cut: None,
        };
        round_trip(&LinksResult {
            edges: Some(vec![link]),
            ..Default::default()
        });

        let mut read_set = ReadSet::default();
        read_set.tools.insert("search".into(), 7);
        read_set.tools.insert("read".into(), 4);
        let append = AppendResult {
            vault: String::new(),
            note: "projects/pricing.md".into(),
            checksum: "sha256:00".into(),
            write_id: "8c41d2e09a7b.3".into(),
            author: author(),
            written: vec![WrittenLine {
                line: 14,
                line_id: "7eb7bae91f7a".into(),
            }],
            text: None,
            served: Some(read_set),
        };
        let j = round_trip(&append);
        let tools: Vec<&String> = j["served"]["tools"].as_object().unwrap().keys().collect();
        assert_eq!(tools, ["read", "search"], "tool counts are in key order");

        let status = StatusResult {
            server: ServerInfo {
                vaults: Vec::new(),
                write_vaults: Vec::new(),
                version: "0.1.0".into(),
                schema: 1,
                role: Role::Reader,
                principal: "alex".into(),
                agent: None,
                chain: None,
                identity_trust: None,
                config_error: None,
            },
            totals: Totals::default(),
            repos: vec![],
            vault: VaultStatus::default(),
            author: None,
        };
        let j = round_trip(&status);
        assert_eq!(j["server"]["role"], "reader");
        assert!(j["server"].get("agent").is_none());
        assert!(j["server"].get("config_error").is_none());

        let filter: AuthorFilter = serde_json::from_value(json!({"kind": "ai"})).unwrap();
        assert_eq!(filter.kind, Some(AuthorKind::Ai));
        assert!(serde_json::from_value::<AuthorFilter>(json!({"name": "x"})).is_err());
    }
}
