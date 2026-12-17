//! `history`: commits, what each one changed, which symbols it touched, who is credited,
//! and the queries over them.
//!
//! Two kinds of time are kept apart (ARCHITECTURE.md, "The git-history model"): a
//! position in the commit graph, and wall-clock time. Every `When` argument is resolved
//! to a commit on a first-parent chain, and the response says which.
//!
//! | File | Holds |
//! |---|---|
//! | `index.rs` | [`index_ref`], [`sweep`], [`refresh_notes`]: every row this module writes to a shard |
//! | `delta.rs` | one changed path: its contents, line counts and touched symbols |
//! | `trailers.rs` | attribution trailers of a commit message, and the human/ai/unknown rules |
//! | `notes.rs` | the Git AI authorship log under `refs/notes/ai` |
//! | `mailmap.rs` | `.mailmap` and `CODEOWNERS`, and the catalog rows made from them |
//! | `query.rs` | `When` resolution, ranges, filters, [`log`], [`commit`], [`activity`], [`churn`] |
//! | `diff.rs` | unified diffs, the pickaxe scan, blame |
//! | `search.rs` | the `commits` and `diffs` scopes of `search` |
//!
//! Guesses made where the contract was silent are in `docs/ASSUMPTIONS.md` (History module).

mod delta;
mod diff;
mod index;
mod mailmap;
mod notes;
mod query;
mod search;
mod trailers;

use rusqlite::Connection;

use crate::error::{Error, Result};
use crate::git::Mirror;
use crate::mcp::types::{
    ActivityGroup, AuthorFilter, BlameSpan, Churn, Commit, Hit, Lines, OwnerRule, Resolved, Signals,
};
use crate::store::{Head, RepoView};
use crate::text::Pattern;
use crate::util::Oid;

pub use delta::{Extractor, SymbolSpan, syntax_symbols};
pub use diff::{SCAN_MAX_BYTES, SCAN_MAX_CHANGES};
pub use index::{
    META_NOTES_HEAD, META_NOTES_SKIPPED, META_SKIPPED_COMMITS, default_extractor, skipped_commits,
};
pub use query::{
    CHURN_DAYS, DETAIL_MAX_FILES, DETAIL_MAX_SYMBOLS, author_filter_unsupported, bound_detail,
    without_detail,
};
pub use search::SCAN_MAX_MESSAGES;

/// This module's part of `meta.parser_set`: the rules it applies when it reads commits
/// (trailers, notes, mailmap, CODEOWNERS, symbol touches).
///
/// It changes whenever a rule changes what is stored; an index whose `meta` row differs
/// is deleted and rebuilt on the next sync.
pub const PARSER_SET: &str = "history/1";

/// The notes ref that line-level AI attribution is read from, when a repository has it.
pub const AI_NOTES_REF: &str = "refs/notes/ai";

/// What one run of [`index_ref`] did.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct RefStats {
    /// `commits` rows inserted.
    pub commits: u64,
    /// True when the ref's previous head was not on the first-parent chain of
    /// `new_head`: the ref was forced to another history. Commits of the old history
    /// may now be unreachable, and the indexer answers by calling [`sweep`].
    pub rewritten: bool,
    /// Commits inserted without their change, because their tree or change expands
    /// past the tree budget (`not_indexed`, a "git bomb"): see [`META_SKIPPED_COMMITS`].
    pub skipped: u64,
}

/// Brings the history rows of one tracked ref up to `new_head`. Called inside the
/// repository's ingest transaction, after the blobs, `tree` rows and `edge` rows of the
/// ref are at `new_head`, and before the `head` row is written.
///
/// Fills `commits`, `commit_text`, `chain`, `change`, `symkey`, `sym_touch`, `contrib`
/// and `attr`:
///
/// - `chain` ends up exactly the first-parent history of `new_head`, `ord` 0 at the
///   oldest commit. When the ref's previous tip is not on that history the rows are
///   rebuilt from the newest commit both histories share, and `rewritten` is reported;
/// - `commits` gets a row for every commit `new_head` reaches, on the chain or through
///   a merge, that it does not hold yet, with the words of its message in `commit_text`;
/// - `change` rows are [`Mirror::changes`] (first parent, no rename detection), with
///   `added` and `deleted` from [`crate::git::diff_lines`], and `NULL` for content that
///   is binary or larger than `max_text_bytes`;
/// - `sym_touch` rows come from running the syntax module's extractor on the old and
///   the new content of each changed path ([`default_extractor`]);
/// - `contrib` has one row per attribution signal (trailers, and a note under
///   [`AI_NOTES_REF`], which also gives `attr`), and none when a commit carries no
///   signal: silence is `unknown`, never `human`.
///
/// Where the ref stood before is read from its own `chain` rows, so `old_head` is not
/// needed and the call is idempotent. Nothing here reads the clock, and the rows are
/// the same whether the history arrives in one call or push by push.
pub fn index_ref(
    conn: &Connection,
    mirror: &Mirror,
    ref_id: i64,
    ref_name: &str,
    old_head: Option<&Oid>,
    new_head: &Oid,
    max_text_bytes: u64,
) -> Result<RefStats> {
    let _ = (ref_name, old_head);
    index::index_ref_with(
        conn,
        mirror,
        ref_id,
        new_head,
        max_text_bytes,
        Some(default_extractor()),
    )
}

/// [`index_ref`] with the symbol extractor given by the caller: `None` writes no
/// `symkey` or `sym_touch` row. Tests use it to index with a fake extractor.
///
/// An index must be built with one extractor throughout: the rows of a commit are only
/// the same on a rebuild if the function that found its symbols is.
pub fn index_ref_with(
    conn: &Connection,
    mirror: &Mirror,
    ref_id: i64,
    new_head: &Oid,
    max_text_bytes: u64,
    extract: Option<Extractor<'_>>,
) -> Result<RefStats> {
    index::index_ref_with(conn, mirror, ref_id, new_head, max_text_bytes, extract)
}

/// Removes the history rows of commits that none of `heads` reaches any more. Called
/// inside the repository's ingest transaction, after every ref was brought to its new
/// head, and only when a tracked ref was dropped from the config or [`index_ref`]
/// reported `rewritten`.
///
/// `heads` are the heads of all tracked refs. Afterwards `commits` holds exactly the
/// commits reachable from them ([`Mirror::reachable`]), and no `commit_text`, `change`,
/// `sym_touch`, `contrib`, `attr` or `symkey` row is left that only a removed commit
/// used. This is what makes a shard that saw a forced push equal to one built from
/// nothing (contract rule 2). Returns the number of commits removed.
pub fn sweep(conn: &Connection, mirror: &Mirror, heads: &[Oid]) -> Result<u64> {
    index::sweep(conn, mirror, heads)
}

/// Brings the rows read from [`AI_NOTES_REF`] in line with that ref as the mirror has
/// it now: `contrib` rows with signal `git-ai-note`, and `attr`. Returns the number of
/// commits whose rows changed.
///
/// A note can arrive, change or disappear without the commit it annotates moving any
/// tracked ref. [`index_ref`] does this itself whenever it runs; the indexer also calls
/// this once per sync of a repository, so that a fetch that brought only notes is
/// indexed too. Cheap when the notes ref has not moved.
pub fn refresh_notes(conn: &Connection, mirror: &Mirror) -> Result<u64> {
    index::sync_notes(conn, mirror, &[])
}

/// Rebuilds the `identity` rows (from `.mailmap`) and the `owner` rows (from
/// `CODEOWNERS`: `.github/`, then the root, then `docs/`) of one repository, reading
/// both files at its default head. Called inside the catalog transaction when that
/// head moved.
///
/// `repo_row` is `repo.id` in the catalog. The repository's old rows are deleted first.
/// `owner.ord` is the rule's line number in the file.
pub fn derive_identity_and_owners(
    catalog: &Connection,
    repo_row: i64,
    view: &RepoView,
) -> Result<()> {
    mailmap::derive_identity_and_owners(catalog, repo_row, view)
}

/// Which side of a range a `When` argument stands on (tools-v2.json, `When`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum WhenBound {
    /// `until` and `as_of`: for a date, the commit nearest the head that is not later
    /// than it ([`crate::util::WhenDate::upper_unix`]).
    Upper,
    /// `since`: for a date, the commit nearest the head that is earlier than it
    /// ([`crate::util::WhenDate::lower_unix`]). Commits after the resolved one are in
    /// range.
    Lower,
}

/// Resolves a `When` argument against the first-parent chain of `head`.
///
/// `input` is tried as a date ([`crate::util::WhenDate::parse`]), then as a tracked ref
/// (which means its indexed head), then as a commit id or any other ref
/// ([`Mirror::resolve_rev`]). The result names what it was read as and the commit it
/// came to.
///
/// `not_found` when nothing matches, and when no commit on the chain qualifies for a
/// date: as an upper bound the date is before the oldest commit, as a lower bound no
/// commit is older than it (the caller may read that as "from the beginning").
/// `not_indexed` when the commit exists and no tracked ref reaches it.
pub fn resolve_when(
    view: &RepoView,
    head: &Head,
    input: &str,
    bound: WhenBound,
) -> Result<Resolved> {
    query::resolve_when(view, head, input, bound)
}

/// A `history` call for one repository at one tracked ref. `since` and `until` arrive
/// already resolved by [`resolve_when`].
///
/// The query functions see one shard and its mirror, not the catalog. For
/// `author.person` and for grouping by author ("after mailmap") they read `.mailmap`
/// from the mirror at `head` with the parser [`derive_identity_and_owners`] uses.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct HistoryQuery {
    /// `PathGlob` on changed paths. blame: one exact file path.
    pub path: Option<String>,
    /// log only: a qualified name inside `path`.
    pub symbol: Option<String>,
    /// blame only: the span to blame.
    pub lines: Option<Lines>,
    /// pickaxe only: lines added or removed must match this.
    pub pattern: Option<Pattern>,
    /// Lower bound, exclusive: only commits after this one. Commits it reaches are out.
    pub since: Option<Oid>,
    /// Upper bound, inclusive, and the revision blame reads. `None` is the indexed head.
    pub until: Option<Oid>,
    /// true: commits on the first-parent chain. false: every non-merge commit reachable
    /// from `until`; `log` (and its signals) given `path` also keeps a merge whose path
    /// differs from every parent, as `git log -- <path>` does.
    pub first_parent: bool,
    pub author: Option<AuthorFilter>,
    /// activity only: `repo`, `path`, `author`, `month` or `kind`.
    pub group_by: Option<String>,
    /// Return at most this many items, the first ones in contract order. The caller
    /// merges across repositories and pages.
    pub limit: usize,
    /// `verbosity: detailed`: fill the detailed fields of each [`Commit`].
    pub detailed: bool,
}

/// Commits that changed `query.path` or `query.symbol`, newest first: head first along
/// the first-parent chain, or with `first_parent: false` by committer time descending,
/// then commit id ascending.
///
/// `invalid_argument` when `query.author` names `id` or `principal`, which describe
/// note authors ([`author_filter_unsupported`]). `not_indexed` when `until` is a commit
/// no tracked ref reaches, or a symbol is asked for in an index built without symbols.
pub fn log(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Vec<Commit>> {
    query::log(view, head, query, None)
}

/// The next page of [`log`]: the commits that follow `after` in the same order, where
/// `after` is the last commit of the page before. A cursor for `log` needs to hold no
/// more than that commit and the head it was issued at.
///
/// `cursor_expired` when `after` is not among the commits of the range any more.
pub fn log_after(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    after: &Oid,
) -> Result<Vec<Commit>> {
    query::log(view, head, query, Some(after))
}

/// How many commits a [`log`], [`pickaxe`] or [`activity`] call looked at before the
/// author filter, and how many of those carry any attribution signal
/// (`HistoryResult.signals`). The caller sets it whenever `author` was used: counts by
/// kind, agent or model are a lower bound, because most history predates any signal.
pub fn signals(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Signals> {
    query::signals(view, head, query)
}

/// The commit that last changed each line of `query.path` as of `query.until`, in line
/// order ([`Mirror::blame`], which checks `query.lines` against the file: a span that
/// starts past the end is `invalid_argument`, one that runs past it is cut).
///
/// Nothing of it is stored in the index; recent answers are kept in memory.
pub fn blame(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Vec<BlameSpan>> {
    diff::blame(view, head, query)
}

/// The outcome of a scan that reads contents from git and is allowed to stop early.
#[derive(Clone, Debug, PartialEq)]
pub struct Scan<T> {
    /// What was found before the scan ended, in contract order.
    pub items: Vec<T>,
    /// True when the scan hit its cap ([`SCAN_MAX_CHANGES`], [`SCAN_MAX_BYTES`],
    /// [`SCAN_MAX_MESSAGES`]) before it reached the end of the range: more may exist.
    pub truncated: bool,
    /// For a truncated first-parent pickaxe: the commit the scan stopped at. Passing it
    /// as `until` continues from there.
    pub resume: Option<Oid>,
}

/// Commits whose diff against the first parent adds or removes a line that matches
/// `query.pattern`, newest first, with the cap on the work reported.
///
/// The index narrows the candidates (range, path, author); the lines themselves are
/// read from git, at most [`SCAN_MAX_CHANGES`] changed paths and [`SCAN_MAX_BYTES`] per
/// call. Binary and oversize contents are not looked at.
pub fn pickaxe_scan(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Scan<Commit>> {
    diff::pickaxe_scan(view, head, query, None)
}

/// The next page of [`pickaxe_scan`]: the scan starts after the commit `after`, the
/// last commit of the page before, in the same order. `cursor_expired` when `after` is
/// not among the commits of the range any more.
pub fn pickaxe_scan_after(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    after: &Oid,
) -> Result<Scan<Commit>> {
    diff::pickaxe_scan(view, head, query, Some(after))
}

/// Where a scan begins among the commits of its range, in their contract order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ScanFrom {
    /// At the first commit of the range.
    Start,
    /// After this commit: the last one of the page before.
    After(Oid),
    /// At this commit: the one a scan that was cut stopped at ([`Scan::resume`]).
    At(Oid),
}

/// [`pickaxe_scan`] from a given place, for a caller that pages through a scan in
/// either order.
///
/// Unlike [`pickaxe_scan`], a scan that was cut names the commit it stopped at in
/// `resume` with `first_parent: false` too; [`ScanFrom::At`] that commit goes on from
/// there with the cap on work counted anew. A scan that is cut again at the commit it
/// began at, with nothing found, cannot get past that commit. `cursor_expired` when the
/// commit of `from` is not among the commits of the range.
pub fn pickaxe_scan_from(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    from: &ScanFrom,
) -> Result<Scan<Commit>> {
    diff::pickaxe_scan_from(view, head, query, from)
}

fn cut_short(what: &str) -> Error {
    Error::not_indexed(format!(
        "{what} reached its limit on work before the end of the range; \
         narrow it with path, since or until"
    ))
}

/// [`pickaxe_scan`] for a caller that has no place for the `truncated` flag: a scan
/// that was cut short is `not_indexed` instead of a list that looks complete.
pub fn pickaxe(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Vec<Commit>> {
    let scan = pickaxe_scan(view, head, query)?;
    if scan.truncated {
        return Err(cut_short("the scan of changed lines"));
    }
    Ok(scan.items)
}

/// Counts per `query.group_by` group over the commits in range: commits, lines added
/// and deleted, and distinct authors after mailmap. Grouping by `path` is by changed
/// file. The second value is set when `query.author` was used or the grouping is
/// `kind`: how many commits were looked at and how many carried any attribution
/// signal, because AI counts are a lower bound.
pub fn activity(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityGroup>, Option<Signals>)> {
    query::activity(view, head, query)
}

/// One [`activity`] group with its authors named instead of counted.
///
/// Counts add up across repositories and distinct authors do not, so a caller that
/// merges the groups of several repositories needs the authors themselves.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActivityTally {
    pub key: String,
    pub commits: u64,
    pub added: u64,
    pub deleted: u64,
    /// Author emails after mailmap, lowercased: what `ActivityGroup.authors` counts.
    pub authors: std::collections::BTreeSet<String>,
}

/// [`activity`] before its groups are counted down, ordered and cut: every group of the
/// range in key order, each with the set of its authors. `query.limit` is not applied.
/// The second value is the one [`activity`] returns.
pub fn activity_tallies(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityTally>, Option<Signals>)> {
    query::activity_tallies(view, head, query)
}

/// Commits on the first-parent chain of `head`, and their distinct authors after
/// mailmap, in the [`CHURN_DAYS`] days up to the head commit's time: `MapResult.churn`.
/// `path` narrows it to commits that changed something under that `PathGlob`.
pub fn churn(view: &RepoView, head: &Head, path: Option<&str>) -> Result<Churn> {
    query::churn(view, head, path)
}

/// The rule lines of the repository's `CODEOWNERS` file at `head`, in file order:
/// `MapResult.owners`. The file is read from the mirror at the head's commit with the
/// parser that fills the catalog's `owner` table, so the answer also holds for a ref
/// that is not the repository's default one, which the table does not describe. A rule
/// that names no owner has an empty `owners` list; a tree without the file has no rules.
pub fn owners(view: &RepoView, head: &Head) -> Result<Vec<OwnerRule>> {
    mailmap::owners(view, head)
}

/// One commit as tools return it. At `detailed` it carries the author, parents, body,
/// changed files, touched symbols and attribution signals. `not_found` when the mirror
/// has no such commit; a commit the index has no row for is built from git alone, with
/// `symbols` and `contrib` left out.
pub fn commit(view: &RepoView, oid: &Oid, detailed: bool) -> Result<Commit> {
    query::commit(view, oid, detailed)
}

/// Lines a [`diff_text`] may hold before it is cut.
pub const DIFF_TEXT_MAX_LINES: usize = 200_000;

/// The unified diff of a commit against its first parent (a root commit against the
/// empty tree), in git's layout, optionally limited to the paths a `PathGlob` matches:
/// the `text` of a `read` call that names a commit. Empty when nothing matches.
///
/// Cut after `max_lines` lines; the second value says whether it was.
pub fn diff_text_limited(
    view: &RepoView,
    oid: &Oid,
    path: Option<&str>,
    max_lines: usize,
) -> Result<(String, bool)> {
    diff::diff_text_limited(view, oid, path, max_lines)
}

/// [`diff_text_limited`] with [`DIFF_TEXT_MAX_LINES`]. A diff longer than that ends
/// with a line that says so.
pub fn diff_text(view: &RepoView, oid: &Oid, path: Option<&str>) -> Result<String> {
    let (mut text, truncated) = diff_text_limited(view, oid, path, DIFF_TEXT_MAX_LINES)?;
    if truncated {
        text.push_str(&format!("\\ diff cut after {DIFF_TEXT_MAX_LINES} lines\n"));
    }
    Ok(text)
}

/// A `search` call narrowed to scopes `commits` and `diffs` in one repository.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct CommitQuery {
    pub pattern: Pattern,
    /// Search commit messages.
    pub messages: bool,
    /// Search added and removed lines.
    pub diffs: bool,
    /// `PathGlob` on changed paths.
    pub path: Option<String>,
    pub author: Option<AuthorFilter>,
    pub since: Option<Oid>,
    pub until: Option<Oid>,
    /// Return at most this many hits, the best ones in contract order.
    pub limit: usize,
    pub detailed: bool,
}

/// Searches commit messages (`commit_text`) and, when asked, diffs, along the
/// first-parent chain of `head`, with the cap on the work reported. Each [`Hit`] has
/// scope `commits` or `diffs` and a [`crate::mcp::types::CommitLoc`]; hits are ordered
/// by score descending and then newest first.
///
/// - `commits`: in `words` mode the index ranks (BM25, the subject weighted double) and
///   a word is a whole word; `literal` and `regex` are checked line by line against the
///   message read from git, and the score is the number of matching lines, plus one
///   when the subject is among them.
/// - `diffs`: the scan of [`pickaxe_scan`]; the score is the number of matching added
///   or removed lines, and `text` shows each with its `+` or `-`.
///
/// An author filter on `id` or `principal` matches no commit and gives no hits.
pub fn search_scan(view: &RepoView, head: &Head, query: &CommitQuery) -> Result<Scan<Hit>> {
    search::search_scan(view, head, query)
}

/// The key each of `commits` is counted under when `search` groups commit hits by
/// author: `Name <email>` of the commit's author after the `.mailmap` at `head`, the
/// key [`activity`] gives an author group and the form `author.person` accepts back.
/// One key per commit, in the order given. `not_found` for a commit the mirror lacks.
pub fn author_keys(view: &RepoView, head: &Head, commits: &[Oid]) -> Result<Vec<String>> {
    search::author_keys(view, head, commits)
}

/// [`search_scan`] for a caller that has no place for the `truncated` flag: a scan
/// that was cut short is `not_indexed` instead of a list that looks complete.
pub fn search(view: &RepoView, head: &Head, query: &CommitQuery) -> Result<Vec<Hit>> {
    let scan = search_scan(view, head, query)?;
    if scan.truncated {
        return Err(cut_short("the search of commits"));
    }
    Ok(scan.items)
}
