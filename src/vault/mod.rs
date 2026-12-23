//! `vault`: the Markdown vault. Reading notes as they are written today, indexing them,
//! code anchors and their drift, authorship, and the one write: `note_append`.
//!
//! Contract sections 4 and 5. The vault is truth. Exograph reads it, appends to it
//! through [`append`], never rewrites an existing line, and never runs git in it.
//! The format conventions come from Basic Memory's documentation; none of its code is
//! used (KICKOFF.md rule 4).
//!
//! | File | Holds |
//! |---|---|
//! | `frontmatter.rs` | the YAML subset of a note's frontmatter, with no YAML dependency |
//! | `anchor.rs` | `code://` anchors: the one reader and writer, also used by the server |
//! | `parse.rs` | lines and tokens; the canonical form of written lines |
//! | `authors.rs` | author records, implicit authors, the author a session writes as |
//! | `writelog.rs` | the write log: one JSON line per `note_append` call |
//! | `drift.rs` | an anchor's target at its pinned commit against the default head |
//! | `index.rs` | the vault pass of the indexer: a full rebuild of the vault tables |
//! | `summary.rs` | the vault summary: whether the vault tables are out of date |
//! | `append.rs` | `note_append`: validation, the lock, and the order of the writes |
//! | `query.rs` | note search, reading a note, notes that cite code, links |
//! | `curation.rs` | human writes, correction drafts, and the review inbox |
//!
//! The choices this module makes where the contract is silent are listed in
//! `docs/ASSUMPTIONS.md` (Vault module).

pub mod anchor;
pub(crate) mod append;
mod authors;
pub mod curation;
mod drift;
mod frontmatter;
mod index;
mod parse;
mod query;
mod summary;
mod writelog;

pub(crate) use append::{hold_write_lock, temp_name_excludes};
pub use drift::{ExtractFn, default_extract};
pub use index::{
    IndexReport, META_IGNORED_WRITES, META_REJECTED_AUTHORS, META_SKIPPED_FILES,
    META_VAULT_STATS_PREFIX, index_report, vault_stats_by_vault,
};
pub use query::NoteRanking;
pub(crate) use summary::store_summary;
pub use summary::{META_VAULT_SUMMARY, indexed_summary, vaults_summary};

use rusqlite::Connection;
use serde::Deserialize;

use crate::access::{Caller, VaultId};
use crate::error::Result;
use crate::mcp::types::{
    AppendResult, Author, AuthorFilter, Drift, Group, Hit, Lines, Link, LinkKind, NoteLoc,
    Provenance, ReadResult, ReadSet,
};
use crate::store::Root;
use crate::text::Pattern;
use crate::util::NoteDate;

/// This module's part of the catalog's `meta.parser_set`: the version of the note
/// reader.
///
/// It changes whenever the reader changes what is stored. A catalog whose `meta` row
/// differs is deleted and rebuilt on the next sync.
pub const PARSER_SET: &str = "vault/4";

/// The vaults a query may look in (contract 7.3). A vault outside them is treated as
/// one that does not exist: its notes are not found, its lines are not counted, and
/// an edge that would lead into it is left out.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Vaults {
    /// Every vault of the root. What the functions without a `vaults` argument use.
    #[default]
    All,
    /// These vaults only.
    Only(Vec<VaultId>),
}

impl Vaults {
    /// True when a query may look in the vault with this id.
    pub fn allows(&self, vault: &str) -> bool {
        match self {
            Vaults::All => true,
            Vaults::Only(ids) => ids.iter().any(|id| id.to_string() == vault),
        }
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
    /// [`crate::util::line_id`] of the line.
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

/// Parses one `code://` anchor from the start of `text` (contract 4.3). `repo_ids` are
/// the configured repository ids. `None` when `text` does not start with a well-formed
/// anchor.
pub fn parse_anchor(text: &str, repo_ids: &[&str]) -> Option<Anchor> {
    anchor::parse(text, repo_ids)
}

/// Parses a note (contract 4.1 to 4.4). `path` is relative to the vault and decides the
/// layer and the fallback title; `repo_ids` are the configured repository ids, needed
/// to split anchors.
///
/// Pure: no file system, no database, no clock. Accepts the vault as it is written
/// today: frontmatter with plain, quoted and wrapped scalars and both list forms; tokens
/// in any order; the last of a repeated once-per-line token counts; nothing inside a
/// fenced code block is parsed; `[ ]`, `[x]` and `[-]` are checkboxes, not categories.
/// Never fails: bytes that are not UTF-8 are read lossily, and a line that fits no rule
/// is plain text.
pub fn parse_note(path: &str, bytes: &[u8], repo_ids: &[&str]) -> ParsedNote {
    parse::parse_note_impl(path, bytes, repo_ids)
}

/// Counts from one run of [`index_vault`]: the `vault` part of `status`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct VaultStats {
    pub notes: u64,
    /// Observation lines.
    pub lines: u64,
    /// Observation lines with no provenance tag or no evidence.
    pub defects: u64,
    /// Anchors whose drift is not `none`.
    pub drifted: u64,
    /// Author records whose id does not match their fields (contract 5.1).
    pub rejected_authors: u64,
    /// Notes over the size limit the indexer reads (8 MiB), left out of the index.
    pub oversize: u64,
    /// Notes, directories and write-log files that could not be read, left out of the
    /// index.
    pub unreadable: u64,
}

/// Rebuilds the vault tables of the catalog from the files: `note`, `note_text`,
/// `author`, `write`, `write_read`, `obs`, `rel` and `link`. Called inside the catalog
/// transaction, after the `repo` rows are current.
///
/// Must:
/// - walk every `.md` file under the vault outside directories whose name starts with a
///   dot, in path order, and insert rows in that order (contract rule 3);
/// - read author records from `.exograph/authors/`, reject and count any whose id does
///   not match its fields, and add implicit authors for legacy names and for `unknown`;
/// - rebuild `write` and `write_read` from the write log, ignoring an entry whose lines
///   are not in its note, or that the checksum chain rules out (an abandoned write:
///   another entry from the same `before` landed, or a later one is its retry), and
///   set `obs.write_id` where a line was written
///   through `note_append`; add to `write_read` the notes each read line names, as rows
///   of its write when that write is indexed (contract 5.2);
/// - resolve pointers to notes by path, then by title, and set `valid_to` of a line from
///   the first line that supersedes it;
/// - compute each anchor's drift against the default head of its repository ([`drift`]),
///   with `unresolved` for a repository that is not mirrored or not indexed.
///
/// A missing vault directory is an empty vault, not an error. Must not read the clock.
pub fn index_vault(catalog: &Connection, root: &Root) -> Result<VaultStats> {
    index::index_vault_impl(catalog, root, &default_extract)
}

/// [`index_vault`] with the function that finds the symbols of a file content passed
/// in, so that a test can decide what parses. [`index_vault`] passes
/// [`default_extract`].
pub fn index_vault_with(
    catalog: &Connection,
    root: &Root,
    extract: ExtractFn<'_>,
) -> Result<VaultStats> {
    index::index_vault_impl(catalog, root, extract)
}

/// Compares an anchor's target at its pinned commit with the same path at the default
/// head of its repository (contract 4.3). `line` is the note line that holds the anchor
/// and is copied into the result.
///
/// Opens the repository with [`crate::store::RepoView::open`] and uses
/// `syntax::extract` on both versions for a symbol anchor. Never fails for a target
/// that is missing: that is `unresolved` or `gone`.
pub fn drift(root: &Root, anchor: &Anchor, line: u32) -> Result<Drift> {
    drift_with(root, anchor, line, &default_extract)
}

/// [`drift`] with the function that finds the symbols of a file content passed in.
pub fn drift_with(
    root: &Root,
    anchor: &Anchor,
    line: u32,
    extract: ExtractFn<'_>,
) -> Result<Drift> {
    let checked = drift::DriftEngine::new(root, extract).check(anchor)?;
    Ok(Drift {
        anchor: anchor.raw.clone(),
        line,
        drift: checked.state,
        basis: checked.basis,
        head: checked.head,
    })
}

/// One observation of a `note_append` call (tools-v2.json).
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NewObservation {
    pub category: String,
    pub text: String,
    pub provenance: Provenance,
    #[serde(default)]
    pub sources: Vec<NewSource>,
    #[serde(default)]
    pub unsourced: Option<String>,
    #[serde(default)]
    pub date: Option<String>,
    #[serde(default)]
    pub effective_from: Option<String>,
    #[serde(default)]
    pub effective_to: Option<String>,
}

/// One source citation of a new observation.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NewSource {
    /// Title or path of a note under `sources/`.
    pub title: String,
    /// `m12`, a date, or `p.41`.
    #[serde(default)]
    pub at: Option<String>,
}

/// One relation of a `note_append` call.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NewRelation {
    #[serde(rename = "type")]
    pub type_: String,
    pub target: String,
}

/// The arguments of `note_append`, without `verbosity`.
#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AppendRequest {
    /// The vault to write to (contract 7.3); without it, the chain's own private vault.
    #[serde(default)]
    pub vault: Option<String>,
    /// Path relative to the vault, ending in `.md`.
    pub note: String,
    #[serde(default)]
    pub expected_checksum: Option<String>,
    #[serde(default)]
    pub title: Option<String>,
    #[serde(default, rename = "type")]
    pub type_: Option<String>,
    #[serde(default)]
    pub observations: Vec<NewObservation>,
    #[serde(default)]
    pub relations: Vec<NewRelation>,
    /// The caller's own model as `provider/model`.
    #[serde(default)]
    pub model: Option<String>,
}

/// Who is writing, and when. Everything a write depends on besides the request and the
/// files, passed in so that a test can fix all of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Writer<'a> {
    /// Who is calling: fixed when the server started (stdio) or by the credential
    /// (HTTP). `None`, or a chain that may not write to the vault written, means every
    /// write is `refused`. `caller.credential` goes into the write log.
    pub caller: Option<&'a Caller>,
    /// Twelve hex digits chosen when the server started ([`crate::util::random_session_id`]).
    pub session: &'a str,
    /// Unix time the session started; its month names the write-log directory.
    pub session_started: i64,
    /// This write's number within the session, from 1: the `n` of the write id.
    pub seq: u32,
    /// The MCP client's reported name and version (`"claude-code 2.1.332"`), if any.
    pub client: Option<&'a str>,
    /// The time of the write, for the log.
    pub now: i64,
    /// The server's local date, for the stamp ([`crate::util::today_local`]).
    pub today: NoteDate,
}

/// The author a write by `caller` would be attributed to (contract 7.5): the chain, the
/// owners, the trust labels and the id. `model` is the `model` argument of
/// `note_append`. `refused` when there is no caller or its chain reaches nothing.
/// Writes nothing.
pub fn session_author(
    root: &Root,
    caller: Option<&Caller>,
    model: Option<&str>,
    client: Option<&str>,
) -> Result<Author> {
    authors::session_author_impl(root, caller, model, client)
}

/// The core of `note_append`: validates, renders and appends lines to a derived note.
///
/// In order:
/// 1. `refused` when there is no caller, its chain reaches nothing, or it may not write
///    to the vault written: `request.vault`, else the chain's own private vault
///    ([`crate::access::default_write_vault`]). A vault outside the write reach is
///    refused whether or not it exists. Then when the target is under `sources/`,
///    under a directory whose name starts with a dot, or outside the vault.
/// 2. `invalid_argument` for a broken rule of the schema (no observation and no
///    relation; `title` on an existing note or missing on a new one; ...).
/// 3. `invalid_line` with the line's index (observations first, then relations, from 0)
///    when a line fails validation: text holding a line break or a token the server
///    writes itself; no evidence; a source that is not under `sources/`.
/// 4. `stale_checksum` with the current checksum when `expected_checksum` does not match
///    the file, or is absent for a note that exists.
/// 5. Creates the vault when it does not exist yet: on a schema-2 root, a directory
///    under `vaults/` made a git working tree with `git init` (nothing is committed).
///    Then writes the author record into that vault if this author has not written
///    there before; an id already held by a different record gets a salted record.
/// 6. Appends one line to the session's write-log file, then writes the note:
///    observations at the end of `## Observations`, relations at the end of
///    `## Relations`, a missing section created at the end of the file, no existing byte
///    changed. The note lands whole or not at all, and of two concurrent writes that
///    expect the same checksum exactly one succeeds.
///
/// Lines are rendered in the canonical order of contract 4.2 and stamped
/// `(by:<actor name>@<author-id> <today>)`. `read_set` is logged as `served`, less the notes of vaults some reader of the vault
/// written cannot read, which go as read lines into the logs of their own vaults
/// (contract 5.2, 7.5). The index is not
/// touched: the indexer picks the new lines up on its next pass over the vault.
pub fn append(
    root: &Root,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
) -> Result<AppendResult> {
    append::append_impl(root, writer, request, read_set, detailed)
}

/// A `search` call narrowed to scope `notes`.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct NoteQuery {
    pub pattern: Pattern,
    /// The vaults searched.
    pub vaults: Vaults,
    /// `PathGlob` on the vault path.
    pub path: Option<String>,
    /// Observation categories; empty means every line.
    pub kinds: Vec<String>,
    pub author: Option<AuthorFilter>,
    /// Bounds on the line's own date, inclusive.
    pub since: Option<NoteDate>,
    pub until: Option<NoteDate>,
    /// Only lines valid on this date.
    pub as_of: Option<NoteDate>,
    /// Return at most this many hits, the best ones in contract order. 0 means every
    /// hit.
    pub limit: usize,
    pub detailed: bool,
}

/// The most hits one note search ranks ([`search`], [`search_partial`],
/// [`search_ranking`]). The ranking keeps each hit in a few bytes until the order is
/// known and builds only the hits it returns; a search that meets more stops there, in
/// vault and path order, and ranks only what it met. [`NoteRanking::stopped`] says
/// where it stopped.
/// Grouping ([`search_groups`]) counts every hit and has no such bound.
pub const NOTE_SEARCH_MAX_HITS: usize = query::MAX_RANKED_HITS;

/// Searches notes. Each [`Hit`] has scope `notes` and a [`NoteLoc`]; at `detailed` it
/// carries the matching lines and, for an observation line, the parsed line. At most
/// [`NOTE_SEARCH_MAX_HITS`] hits are ranked.
pub fn search(catalog: &Connection, root: &Root, query: &NoteQuery) -> Result<Vec<Hit>> {
    query::search_impl(catalog, root, query, &default_extract)
}

/// Ranks the hits of [`search`] without building them ([`NoteRanking`]), in the order
/// of an answer that merges scopes: score descending, then vault, path and line, where
/// each score is its share of the best score of the search, rounded to four decimals
/// ([`crate::util::score_share`]). `query.limit` is not used. Build the hits a page
/// shows with [`search_build`].
pub fn search_ranking(catalog: &Connection, root: &Root, query: &NoteQuery) -> Result<NoteRanking> {
    query::search_ranking_impl(catalog, root, query, &default_extract, false)
}

/// [`search_ranking`] for the partial matches of [`search_partial`]: `None` where that
/// finds nothing more than [`search`].
pub fn search_partial_ranking(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
) -> Result<Option<NoteRanking>> {
    if query.pattern.mode != crate::text::SearchMode::Words || query.pattern.regexes()?.len() < 2 {
        return Ok(None);
    }
    query::search_ranking_impl(catalog, root, query, &default_extract, true).map(Some)
}

/// Builds hits `picked` (indices into `ranking`) in full, in the order given, with
/// `query` the query `ranking` was made with. Only the notes those hits fall in are
/// read. `None` when one of them changed since it was ranked: the caller starts over.
pub fn search_build(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    ranking: &NoteRanking,
    picked: &[usize],
) -> Result<Option<Vec<Hit>>> {
    query::search_build_impl(catalog, root, query, ranking, picked, &default_extract)
}

/// The best partial matches of a `words` search that found nothing: the lines (and
/// titles) that hold at least half of the query's different words, in the vaults of
/// `query.vaults` only. Each hit carries `matched`, the number of words it holds; the
/// list is ordered by that, then by full-text rank. Any other mode, or a query of one
/// word, finds nothing more than [`search`] and returns an empty list.
pub fn search_partial(catalog: &Connection, root: &Root, query: &NoteQuery) -> Result<Vec<Hit>> {
    if query.pattern.mode != crate::text::SearchMode::Words || query.pattern.regexes()?.len() < 2 {
        return Ok(Vec::new());
    }
    query::search_partial_impl(catalog, root, query, &default_extract)
}

/// The same search as [`search`], counted instead of listed: one group per vault path
/// (`"path"`), per observation category (`"kind"`) or per author (`"author"`, keyed
/// `agent@id` as a stamp writes it), over every hit and not only the first
/// `query.limit`. A hit that is not an observation line has no category and no author
/// and is counted under the empty key. Groups are in contract order: count descending,
/// then key.
pub fn search_groups(
    catalog: &Connection,
    root: &Root,
    query: &NoteQuery,
    group_by: &str,
) -> Result<Vec<Group>> {
    query::search_groups_impl(catalog, root, query, group_by, &default_extract)
}

/// Reads a span of a note for the `read` tool. `note` is a vault path or a title;
/// `ambiguous` when a title names several notes. The text is verbatim; `drift` lists
/// every anchor in the span whose drift is not `none`; at `detailed`, `lines` holds
/// every observation line in the span.
pub fn read(
    catalog: &Connection,
    root: &Root,
    note: &str,
    lines: Option<Lines>,
    max_lines: u32,
    detailed: bool,
) -> Result<ReadResult> {
    read_in(
        catalog,
        root,
        &Vaults::All,
        None,
        note,
        lines,
        max_lines,
        detailed,
    )
}

/// [`read`] within `vaults`, and in `vault` when it is given (contract 7.6). Without
/// `vault`, a name that means a note in exactly one of the vaults resolves there, and
/// in several is `ambiguous`. A vault outside `vaults` holds nothing: `not_found`.
#[expect(clippy::too_many_arguments, reason = "one per read tool parameter")]
pub fn read_in(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    vault: Option<&VaultId>,
    note: &str,
    lines: Option<Lines>,
    max_lines: u32,
    detailed: bool,
) -> Result<ReadResult> {
    let vault = vault.map(VaultId::to_string);
    query::read_impl(
        catalog,
        root,
        vaults,
        vault.as_deref(),
        note,
        lines,
        max_lines,
        detailed,
        &default_extract,
    )
}

/// Observation lines whose anchors point at `repo`, at or below `path` (a file or a
/// directory; empty for the whole repository), optionally only those overlapping
/// `lines` of that file. For `read.cited_by` and `map.notes`. In note path and line
/// order.
pub fn notes_citing(
    catalog: &Connection,
    repo: &str,
    path: &str,
    lines: Option<Lines>,
) -> Result<Vec<NoteLoc>> {
    query::notes_citing_impl(catalog, &Vaults::All, repo, path, lines)
}

/// [`notes_citing`], of the notes in `vaults` only, in vault, note path and line order.
pub fn notes_citing_in(
    catalog: &Connection,
    vaults: &Vaults,
    repo: &str,
    path: &str,
    lines: Option<Lines>,
) -> Result<Vec<NoteLoc>> {
    query::notes_citing_impl(catalog, vaults, repo, path, lines)
}

/// Observation lines with an anchor into any of `repos` (repository ids as anchors
/// write them), each line once, in note path and line order: `map.notes` of a host, an
/// organisation or the whole root. One pass over the anchors, where a call of
/// [`notes_citing`] per repository would make one pass each.
pub fn notes_citing_repos(catalog: &Connection, repos: &[String]) -> Result<Vec<NoteLoc>> {
    query::notes_citing_repos_impl(catalog, &Vaults::All, repos)
}

/// [`notes_citing_repos`], of the notes in `vaults` only.
pub fn notes_citing_repos_in(
    catalog: &Connection,
    vaults: &Vaults,
    repos: &[String],
) -> Result<Vec<NoteLoc>> {
    query::notes_citing_repos_impl(catalog, vaults, repos)
}

/// The subject of a `links` call that the vault tables can answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LinkSubject {
    /// A note by path or title, optionally one observation line of it; in `vault`
    /// when it is given, else in the one vault that holds a note of that name.
    Note {
        /// A vault id, as a `NoteLoc` writes it.
        vault: Option<String>,
        note: String,
        line_id: Option<String>,
    },
    /// Code: a repository, optionally a path and a symbol in it.
    Code {
        repo: String,
        path: Option<String>,
        symbol: Option<String>,
    },
}

/// Edges of kind `anchor`, `relation` and `evidence` at one subject, one hop: from the
/// `link`, `rel` and `write_read` tables. `outgoing` and `incoming` choose directions.
/// The caller walks further hops and adds the repository-to-repository kinds from
/// `xedge`.
pub fn links(
    catalog: &Connection,
    root: &Root,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    detailed: bool,
) -> Result<Vec<Link>> {
    query::links_impl(
        catalog,
        root,
        &Vaults::All,
        subject,
        outgoing,
        incoming,
        detailed,
        &default_extract,
    )
}

/// [`links`] for each of several subjects: one list per subject, in the order given, each
/// exactly what [`links`] returns for that subject, or the error it gives. The subjects
/// share one read of the catalog's notes, so a caller that walks many notes hop by hop
/// (the `links` tool) pays for it once per hop and not once per note.
pub fn links_each(
    catalog: &Connection,
    root: &Root,
    subjects: &[LinkSubject],
    outgoing: bool,
    incoming: bool,
    detailed: bool,
) -> Vec<Result<Vec<Link>>> {
    links_each_in(
        catalog,
        root,
        &Vaults::All,
        subjects,
        outgoing,
        incoming,
        detailed,
    )
}

/// [`links_each`] within `vaults`: a note outside them is not found, and an edge that
/// would end at one is left out.
pub fn links_each_in(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    subjects: &[LinkSubject],
    outgoing: bool,
    incoming: bool,
    detailed: bool,
) -> Vec<Result<Vec<Link>>> {
    query::links_each_impl(
        catalog,
        root,
        vaults,
        subjects,
        outgoing,
        incoming,
        detailed,
        &default_extract,
    )
}

/// The text of each given line of a note, exactly what [`links`] puts into `Link.text`
/// at `detailed` for an edge that starts at that line. A caller that lists many edges
/// and serves a page of them asks for the text of the page only.
pub fn line_texts(
    catalog: &Connection,
    root: &Root,
    lines: &[NoteLoc],
) -> Result<Vec<Option<String>>> {
    query::line_texts_impl(catalog, root, &Vaults::All, lines, &default_extract)
}

/// [`line_texts`] within `vaults`: a line of a note outside them has no text.
pub fn line_texts_in(
    catalog: &Connection,
    root: &Root,
    vaults: &Vaults,
    lines: &[NoteLoc],
) -> Result<Vec<Option<String>>> {
    query::line_texts_impl(catalog, root, vaults, lines, &default_extract)
}

/// [`links`] followed for up to `depth` hops (1 to 5), breadth first: the links of the
/// subject at depth 1, then the links of every note at their far ends at depth 2, and
/// so on. Each link is reported once, at the depth it was first reached, and a note is
/// expanded once. `kinds` keeps only links of those kinds, and only they are followed;
/// empty means `anchor`, `relation` and `evidence`. In contract order: depth, then
/// location.
#[expect(clippy::too_many_arguments, reason = "one per links tool parameter")]
pub fn links_walk(
    catalog: &Connection,
    root: &Root,
    subject: &LinkSubject,
    outgoing: bool,
    incoming: bool,
    kinds: &[LinkKind],
    depth: u32,
    detailed: bool,
) -> Result<Vec<Link>> {
    query::links_walk_impl(
        catalog,
        root,
        &Vaults::All,
        subject,
        outgoing,
        incoming,
        kinds,
        depth,
        detailed,
        &default_extract,
    )
}

/// Counts links per group for the `group_by` of the `links` tool: `"kind"`, `"repo"`
/// (the repository of the code end), `"tier"`, `"drift"` or `"author"` (the author of
/// the note line a link starts at, keyed `agent@id`). A link without the attribute is
/// counted under the empty key. In contract order: count descending, then key.
pub fn link_groups(catalog: &Connection, links: &[Link], group_by: &str) -> Result<Vec<Group>> {
    query::link_groups_impl(catalog, links, group_by)
}

/// [`append`], and then, when this process holds the indexer lease, one pass over the
/// vault so that the catalog shows the new lines at once. Without the lease the catalog
/// is the indexer process's to write: the lines are in the file, [`read`] serves them
/// with the file's current checksum, and search and links show them after that
/// process's next vault pass. A failure of the pass does not undo or fail the write,
/// which has already landed; the next pass tries again.
pub fn append_and_index(
    root: &Root,
    lease: Option<&crate::store::Lease>,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
) -> Result<AppendResult> {
    let result = append(root, writer, request, read_set, detailed)?;
    if let Some(lease) = lease {
        let _ = crate::store::sync_vault(root, lease);
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn layers() {
        assert_eq!(Layer::of_path("sources/reviews/a.md"), Layer::Source);
        assert_eq!(Layer::of_path("projects/pricing.md"), Layer::Derived);
        assert_eq!(Layer::of_path("sources-old/a.md"), Layer::Derived);
        assert_eq!(Layer::Source.as_str(), "source");
        assert_eq!(Layer::Derived.as_str(), "derived");
    }

    /// `links_each` answers each subject as `links` does, errors included.
    #[test]
    fn links_each_answers_every_subject_as_links_does() {
        use crate::store::testkit::TestRoot;
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n\n[[repo]]\nurl = \"https://example.test/acme/payments.git\"\n",
        );
        let commit = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";
        t.write_note(
            "sources/sync.md",
            "# Sync\n\nm1 Alex: the window is 30 days.\n",
        );
        t.write_note(
            "a.md",
            &format!(
                "# A\n\n- [fact] The window is checked in code://example.test/acme/payments/src/refund.rs#check@{commit} #stated src:[[Sync]] @m1\n- depends_on [[B]]\n"
            ),
        );
        t.write_note("b.md", "# B\n\n- [fact] See [[A]] #hunch\n");
        let lease = t.lease();
        crate::store::sync_vault(&t.root, &lease).unwrap();
        let catalog = crate::store::Catalog::open_ro(&t.root).unwrap();

        let note = |name: &str| LinkSubject::Note {
            vault: None,
            note: name.to_string(),
            line_id: None,
        };
        let subjects = [
            note("a.md"),
            note("B"),
            note("No such note"),
            LinkSubject::Code {
                repo: "example.test/acme/payments".into(),
                path: Some("src".into()),
                symbol: None,
            },
            note("sources/sync.md"),
        ];
        for (outgoing, incoming) in [(true, true), (true, false), (false, true), (false, false)] {
            for detailed in [false, true] {
                let each = links_each(
                    &catalog.conn,
                    &t.root,
                    &subjects,
                    outgoing,
                    incoming,
                    detailed,
                );
                assert_eq!(each.len(), subjects.len());
                for (subject, got) in subjects.iter().zip(each) {
                    let alone = links(
                        &catalog.conn,
                        &t.root,
                        subject,
                        outgoing,
                        incoming,
                        detailed,
                    );
                    match (got, alone) {
                        (Ok(got), Ok(alone)) => assert_eq!(got, alone, "{subject:?}"),
                        (Err(got), Err(alone)) => assert_eq!(got.code(), alone.code()),
                        (got, alone) => panic!("{subject:?}: {got:?} against {alone:?}"),
                    }
                }
            }
        }
        // Not vacuous: the first subject has an anchor, a citation and a relation out,
        // and a mention in; the third is an error; the code subject is cited once.
        let each = links_each(&catalog.conn, &t.root, &subjects, true, true, false);
        assert_eq!(each[0].as_ref().unwrap().len(), 4);
        assert_eq!(each[2].as_ref().unwrap_err().code(), "not_found");
        assert_eq!(each[3].as_ref().unwrap().len(), 1);
        assert_eq!(each[4].as_ref().unwrap().len(), 1);
        assert!(links_each(&catalog.conn, &t.root, &[], true, true, false).is_empty());
    }

    /// The request type accepts exactly what tools-v2.json describes.
    #[test]
    fn append_requests_deserialize() {
        let req: AppendRequest = serde_json::from_value(json!({
            "note": "projects/pricing.md",
            "expected_checksum": "sha256:00",
            "observations": [{
                "category": "decision",
                "text": "Price lookups go through the client",
                "provenance": "inferred",
                "sources": [{"title": "Pricing review 2026-11-28", "at": "m4"}],
                "date": "2026-11-28"
            }],
            "relations": [{"type": "depends_on", "target": "Claims Intake"}],
            "model": "anthropic/claude-fable-5-2"
        }))
        .unwrap();
        assert_eq!(req.observations[0].provenance, Provenance::Inferred);
        assert_eq!(req.observations[0].sources[0].at.as_deref(), Some("m4"));
        assert_eq!(req.relations[0].type_, "depends_on");
        assert_eq!(req.title, None);

        let minimal: AppendRequest =
            serde_json::from_value(json!({"note": "a.md", "title": "A", "type": "project"}))
                .unwrap();
        assert!(minimal.observations.is_empty() && minimal.relations.is_empty());
        assert_eq!(minimal.type_.as_deref(), Some("project"));

        assert!(
            serde_json::from_value::<AppendRequest>(json!({"note": "a.md", "agent": "x"})).is_err()
        );
        assert!(
            serde_json::from_value::<NewObservation>(
                json!({"category": "c", "text": "t", "provenance": "extracted"})
            )
            .is_err(),
            "extracted is never written on a note line"
        );
    }
}
