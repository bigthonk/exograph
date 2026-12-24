//! The reading side: resolving a `When`, walking a range of commits in contract order,
//! the filters of a `history` call, and the answers built from index rows.
//!
//! Ported from the reference's `src/history/query.rs`, over the arrays of
//! [`crate::model::Index`] in place of SQL. Every function is bounded by the index and
//! by `limit`; what the index does not hold (a commit's body, the `.mailmap`, the other
//! parents of a merge) is read from the [`Source`].

use std::collections::HashMap;

use exo_git::{ChangeStatus, Oid};

use crate::contrib::{AuthorKind, combine_kinds, model_matches, signal_from_code, tool_matches};
use crate::delta::{Contents, NoSymbols};
use crate::glob::{PathGlob, path_glob_prefix};
use crate::lookup::Lookup;
use crate::mailmap::Mailmap;
use crate::model::{ChangeRow, ContribRow, Index, Touch};
use crate::owners::OwnerLine;
use crate::source::{
    Error, Result, Source, ancestors, body_of, changes_of_commit, load_codeowners, load_mailmap,
};
use crate::when::{WhenDate, month_key};

/// The window `map` reports churn for, in days (contract 3.2, `MapResult.churn`).
pub const CHURN_DAYS: u32 = 90;
/// The most entries of `Commit.files` a `detailed` commit carries: the first in path
/// order.
pub const DETAIL_MAX_FILES: usize = 500;
/// The most entries of `Commit.symbols`, in path and then name order.
pub const DETAIL_MAX_SYMBOLS: usize = 500;

/// One repository at one tracked ref: its index, the orders made from it, and its git
/// data.
pub struct View<'a, S: Source> {
    pub index: &'a Index,
    pub lookup: &'a Lookup,
    pub source: &'a mut S,
    /// The repository id, as error messages name it.
    pub repo_id: &'a str,
    /// The full name of the tracked ref, such as `refs/heads/main`.
    pub ref_name: &'a str,
}

/// `AuthorFilter` of tools-v2.json.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct AuthorFilter {
    /// A commit author by name, email or `Name <email>`, after `.mailmap`.
    pub person: Option<String>,
    pub kind: Option<AuthorKind>,
    pub agent: Option<String>,
    pub model: Option<String>,
    /// These two describe note authors; no commit matches them.
    pub id: Option<String>,
    pub principal: Option<String>,
}

/// A `history` call for one repository at one tracked ref. `since` and `until` arrive
/// already resolved by [`resolve_when`].
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct HistoryQuery {
    /// `PathGlob` on changed paths. blame: one exact file path.
    pub path: Option<String>,
    /// log only: a qualified name inside `path`.
    pub symbol: Option<String>,
    /// blame only: the span to blame.
    pub lines: Option<[u32; 2]>,
    /// Lower bound, exclusive: only commits after this one. Commits it reaches are out.
    pub since: Option<Oid>,
    /// Upper bound, inclusive, and the revision blame reads. `None` is the indexed head.
    pub until: Option<Oid>,
    /// true: commits on the first-parent chain. false: every non-merge commit reachable
    /// from `until`; `log` given `path` also keeps a merge whose path differs from every
    /// parent, as `git log -- <path>` does.
    pub first_parent: bool,
    pub author: Option<AuthorFilter>,
    /// activity only: `repo`, `path`, `author`, `month` or `kind`.
    pub group_by: Option<String>,
    /// Return at most this many items, the first ones in contract order.
    pub limit: usize,
    /// Fill the detailed fields of each [`Commit`].
    pub detailed: bool,
}

/// One changed file of a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FileChange {
    pub path: String,
    pub status: ChangeStatus,
    pub added: Option<u64>,
    pub deleted: Option<u64>,
}

/// One touched symbol of a commit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SymbolTouch {
    pub path: String,
    pub symbol: String,
    pub touch: Touch,
}

/// One attribution signal of a commit, as tools return it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Contrib {
    pub kind: AuthorKind,
    pub name: Option<String>,
    pub tool: Option<String>,
    pub model: Option<String>,
    pub signal: &'static str,
    pub tier: u8,
}

/// One commit as tools return it. The fields after `subject` are set only at
/// `detailed`; `symbols` and `contrib` only for a commit the index has a row for.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Commit {
    pub oid: Oid,
    /// Committer time, Unix seconds ([`crate::when::format_rfc3339`] prints it).
    pub time: i64,
    pub subject: String,
    /// `(name, email)` as the commit wrote them.
    pub author: Option<(String, String)>,
    pub parents: Option<Vec<Oid>>,
    pub body: Option<String>,
    pub files: Option<Vec<FileChange>>,
    pub symbols: Option<Vec<SymbolTouch>>,
    pub contrib: Option<Vec<Contrib>>,
    /// A list was cut by [`bound_detail`].
    pub cut: bool,
}

/// How many commits a call looked at before the author filter, and how many of those
/// carry any attribution signal.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Signals {
    pub commits: u64,
    pub with_signal: u64,
}

/// One `activity` group.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActivityGroup {
    pub key: String,
    pub commits: u64,
    pub added: u64,
    pub deleted: u64,
    /// Distinct author emails after mailmap.
    pub authors: u64,
}

/// One `activity` group with its authors named instead of counted, for a caller that
/// merges the groups of several repositories.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActivityTally {
    pub key: String,
    pub commits: u64,
    pub added: u64,
    pub deleted: u64,
    /// Author emails after mailmap, lowercased, ascending.
    pub authors: Vec<String>,
}

/// `MapResult.churn`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Churn {
    pub days: u32,
    pub commits: u64,
    pub authors: u64,
}

/// What a `When` argument was read as.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ResolvedAs {
    Commit,
    Ref,
    Date,
}

impl ResolvedAs {
    pub fn as_str(self) -> &'static str {
        match self {
            ResolvedAs::Commit => "commit",
            ResolvedAs::Ref => "ref",
            ResolvedAs::Date => "date",
        }
    }
}

/// What one `When` argument resolved to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Resolved {
    /// The argument as the caller wrote it.
    pub input: String,
    pub as_: ResolvedAs,
    pub ref_name: String,
    pub commit: Oid,
    pub commit_time: i64,
}

/// Which side of a range a `When` argument stands on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WhenBound {
    /// `until` and `as_of`: for a date, the commit nearest the head that is not later.
    Upper,
    /// `since`: for a date, the commit nearest the head that is earlier.
    Lower,
}

fn head_of<S: Source>(view: &View<'_, S>) -> Result<Oid> {
    match view.index.head() {
        Some(head) => Ok(head),
        None => Err(Error::NotIndexed(format!(
            "{} has no indexed commit",
            view.repo_id
        ))),
    }
}

// ---------------------------------------------------------------------------
// When
// ---------------------------------------------------------------------------

/// True when `wanted` names the tracked ref: `HEAD`, its full name, or its name
/// without `refs/heads/`, `refs/tags/`, `refs/remotes/` or `refs/`.
fn names_tracked_ref(ref_name: &str, wanted: &str) -> bool {
    if wanted == "HEAD" || wanted == ref_name {
        return true;
    }
    for prefix in ["refs/heads/", "refs/tags/", "refs/remotes/", "refs/"] {
        if ref_name.strip_prefix(prefix) == Some(wanted) {
            return true;
        }
    }
    false
}

fn commit_time<S: Source>(view: &mut View<'_, S>, oid: &Oid) -> Result<i64> {
    match view.index.commit_seq(oid) {
        Some(seq) => Ok(view.index.commits[seq as usize].commit_time),
        None => Ok(view.source.commit(oid)?.committer.time),
    }
}

/// Resolves a `When` argument against the first-parent chain of the tracked ref.
///
/// `input` is tried as a date, then as the tracked ref (which means its indexed head),
/// then as a commit id or any other ref. `not_found` when nothing matches, and when no
/// commit on the chain qualifies for a date; `not_indexed` when the commit exists and
/// the index does not hold it.
pub fn resolve_when<S: Source>(
    view: &mut View<'_, S>,
    input: &str,
    bound: WhenBound,
) -> Result<Resolved> {
    let trimmed = input.trim();
    if let Some(date) = WhenDate::parse(trimmed) {
        // Committer times do not have to rise along a chain. "Nearest the head" is by
        // position, so the answer is the newest position whose time qualifies.
        let limit = match bound {
            WhenBound::Upper => date.upper_unix(),
            WhenBound::Lower => date.lower_unix(),
        };
        let mut ord = view.index.chain.len();
        while ord > 0 {
            ord -= 1;
            let row = &view.index.commits[view.index.chain[ord] as usize];
            let qualifies = match bound {
                WhenBound::Upper => row.commit_time <= limit,
                WhenBound::Lower => row.commit_time < limit,
            };
            if qualifies {
                return Ok(Resolved {
                    input: String::from(input),
                    as_: ResolvedAs::Date,
                    ref_name: String::from(view.ref_name),
                    commit: row.oid,
                    commit_time: row.commit_time,
                });
            }
        }
        return Err(Error::NotFound(format!(
            "no commit on {} of {} is {} {trimmed}",
            view.ref_name,
            view.repo_id,
            match bound {
                WhenBound::Upper => "as old as",
                WhenBound::Lower => "older than",
            }
        )));
    }

    // The tracked ref means its indexed head, not wherever the repository has moved to.
    if names_tracked_ref(view.ref_name, trimmed) {
        let head = head_of(view)?;
        let time = commit_time(view, &head)?;
        return Ok(Resolved {
            input: String::from(input),
            as_: ResolvedAs::Ref,
            ref_name: String::from(view.ref_name),
            commit: head,
            commit_time: time,
        });
    }
    let commit = match view.source.resolve_rev(trimmed) {
        Ok(commit) => commit,
        Err(Error::NotFound(_)) => {
            return Err(Error::NotFound(format!(
                "{trimmed:?} is not a date, a commit or a ref of {}",
                view.repo_id
            )));
        }
        Err(e) => return Err(e),
    };
    let mut is_hex = trimmed.len() >= 7;
    for b in trimmed.bytes() {
        if !b.is_ascii_hexdigit() {
            is_hex = false;
        }
    }
    let as_ = if is_hex && commit.to_hex().starts_with(&trimmed.to_ascii_lowercase()) {
        ResolvedAs::Commit
    } else {
        ResolvedAs::Ref
    };
    let seq = match view.index.commit_seq(&commit) {
        Some(seq) => seq,
        None => {
            return Err(Error::NotIndexed(format!(
                "commit {commit} of {} is not reachable from an indexed ref",
                view.repo_id
            )));
        }
    };
    Ok(Resolved {
        input: String::from(input),
        as_,
        ref_name: String::from(view.ref_name),
        commit,
        commit_time: view.index.commits[seq as usize].commit_time,
    })
}

// ---------------------------------------------------------------------------
// Ranges
// ---------------------------------------------------------------------------

/// Which commits a call is about, and in which order they are visited.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Range {
    /// Exclusive lower bound: commits this one reaches are left out.
    pub since: Option<Oid>,
    /// Inclusive upper bound; `None` is the indexed head.
    pub until: Option<Oid>,
    pub first_parent: bool,
    /// A cursor: only the commits that come after this one in the visiting order.
    pub after: Option<Oid>,
    /// Where a scan that was cut goes on: this commit and the ones after it in the
    /// visiting order. Ignored when `after` is set.
    pub at: Option<Oid>,
    /// Without `first_parent`, visit merge commits too.
    pub merges: bool,
}

impl Range {
    pub fn of(query: &HistoryQuery) -> Range {
        Range {
            since: query.since,
            until: query.until,
            first_parent: query.first_parent,
            after: None,
            at: None,
            merges: false,
        }
    }

    /// The range of a `log` call: as [`Range::of`], with the merges a path filter keeps
    /// when the walk is not along the first-parent chain (`git log -- <path>`).
    pub fn of_log(query: &HistoryQuery) -> Range {
        let mut range = Range::of(query);
        range.merges = !query.first_parent && query.path.is_some();
        range
    }
}

enum Order {
    /// Chain positions from `next - 1` down to `stop` (both as position + 1).
    Chain { next: usize, stop: usize },
    /// These commits, in this order.
    Listed { seqs: Vec<u32>, at: usize },
    /// [`Lookup::by_time`], keeping the allowed commits (a flag per commit number).
    ByTime {
        at: usize,
        allowed: Option<Vec<bool>>,
        merges: bool,
    },
}

/// The commits of a range in contract order (CONTRACT 3.2), one at a time: head first
/// along the first-parent chain of `until`, or, without `first_parent`, every non-merge
/// commit `until` reaches (merges too, with `range.merges`) by committer time
/// descending and then commit id ascending.
pub struct Walk {
    order: Order,
    /// A cursor still to pass: its commit, and whether the visit begins at it.
    pending: Option<(Oid, bool)>,
    begin: Option<Oid>,
    found: bool,
}

impl Walk {
    /// [`Walk::next`] reads the index only, and so does this unless `since` is a commit
    /// the index has no row for: then what it reaches is read from git.
    ///
    /// `not_found` when a bound is not a commit of the repository, `not_indexed` when
    /// `until` has no row, `cursor_expired` when the cursor is not on the chain range.
    pub fn new<S: Source>(view: &mut View<'_, S>, range: &Range) -> Result<Walk> {
        let index = view.index;
        let head = head_of(view)?;
        let until = range.until.unwrap_or(head);
        let until_seq = match index.commit_seq(&until) {
            Some(seq) => seq,
            None => {
                return Err(if view.source.has_commit(&until) {
                    Error::NotIndexed(format!(
                        "commit {until} of {} is not reachable from an indexed ref",
                        view.repo_id
                    ))
                } else {
                    Error::NotFound(format!("no commit {until} in {}", view.repo_id))
                });
            }
        };
        if let Some(since) = &range.since {
            if !view.source.has_commit(since) {
                return Err(Error::NotFound(format!(
                    "no commit {since} in {}",
                    view.repo_id
                )));
            }
        }
        // Where the visit begins: after a commit, or at one. `None` is the first commit.
        let begin: Option<(Oid, bool)> = match (range.after, range.at) {
            (Some(after), _) => Some((after, false)),
            (None, Some(at)) => Some((at, true)),
            (None, None) => None,
        };
        let begin_oid = match begin {
            Some((oid, _)) => Some(oid),
            None => None,
        };

        if !range.first_parent {
            // The index holds exactly what its head reaches.
            let whole = until == head && range.since.is_none();
            let allowed = if whole {
                None
            } else {
                let mut wanted = reached(index, until_seq);
                if let Some(since) = &range.since {
                    let hidden = hidden_by(view, since)?;
                    for seq in 0..wanted.len() {
                        if hidden[seq] {
                            wanted[seq] = false;
                        }
                    }
                }
                Some(wanted)
            };
            return Ok(Walk {
                order: Order::ByTime {
                    at: 0,
                    allowed,
                    merges: range.merges,
                },
                pending: begin,
                begin: begin_oid,
                found: begin.is_none(),
            });
        }

        let until_ord = match view.lookup.ord_of(until_seq) {
            Some(ord) => ord as usize,
            None => {
                // `until` is indexed and not on the chain (a merged branch): its own
                // first-parent chain, read from the parents the index holds. Every
                // commit on it has a row, because the index is closed under ancestry.
                let hidden = match &range.since {
                    Some(since) => Some(hidden_by(view, since)?),
                    None => None,
                };
                let mut seqs = Vec::new();
                let mut next = Some(until_seq);
                // A chain is no longer than the index; bytes that claim a cycle end here.
                while let Some(seq) = next {
                    if seqs.len() >= index.commits.len() {
                        break;
                    }
                    if let Some(hidden) = &hidden {
                        if hidden.get(seq as usize) == Some(&true) {
                            break;
                        }
                    }
                    seqs.push(seq);
                    next = match index.parents_of(seq).first() {
                        Some(parent) => index.commit_seq(parent),
                        None => None,
                    };
                }
                return Ok(Walk {
                    order: Order::Listed { seqs, at: 0 },
                    pending: begin,
                    begin: begin_oid,
                    found: begin.is_none(),
                });
            }
        };

        // Positions below are `ord + 1`, so that "nothing excluded" is 0.
        let stop = since_stop(view, until_ord, range.since.as_ref())?;
        // On the chain a cursor is a position.
        let next = match begin {
            None => until_ord + 1,
            Some((mark, inclusive)) => {
                let ord = match index.commit_seq(&mark) {
                    Some(seq) => view.lookup.ord_of(seq),
                    None => None,
                };
                match ord {
                    Some(ord) => {
                        let ord = ord as usize;
                        if ord <= until_ord && ord + 1 > stop {
                            if inclusive { ord + 1 } else { ord }
                        } else {
                            return Err(expired(&mark, view.repo_id));
                        }
                    }
                    None => return Err(expired(&mark, view.repo_id)),
                }
            }
        };
        Ok(Walk {
            order: Order::Chain { next, stop },
            pending: None,
            begin: None,
            found: true,
        })
    }

    /// The next commit of the range, by number.
    pub fn next(&mut self, index: &Index, lookup: &Lookup) -> Option<u32> {
        loop {
            let seq = match &mut self.order {
                Order::Chain { next, stop } => {
                    if *next <= *stop {
                        return None;
                    }
                    *next -= 1;
                    *index.chain.get(*next)?
                }
                Order::Listed { seqs, at } => {
                    let seq = *seqs.get(*at)?;
                    *at += 1;
                    seq
                }
                Order::ByTime {
                    at,
                    allowed,
                    merges,
                } => {
                    let seq = *lookup.by_time.get(*at)?;
                    *at += 1;
                    if !*merges && index.parents_of(seq).len() > 1 {
                        continue;
                    }
                    if let Some(allowed) = allowed {
                        if allowed.get(seq as usize) != Some(&true) {
                            continue;
                        }
                    }
                    seq
                }
            };
            // Off the chain there is no position to jump to: commits are passed over
            // until the cursor's commit has gone by, or the commit to begin at has come.
            match self.pending {
                Some((mark, inclusive)) => {
                    if index.commits.get(seq as usize)?.oid != mark {
                        continue;
                    }
                    self.pending = None;
                    self.found = true;
                    if inclusive {
                        return Some(seq);
                    }
                }
                None => return Some(seq),
            }
        }
    }

    /// After the walk: `cursor_expired` when the cursor's commit never came by.
    pub fn finish(&self, repo_id: &str) -> Result<()> {
        match &self.begin {
            Some(mark) => {
                if self.found {
                    Ok(())
                } else {
                    Err(expired(mark, repo_id))
                }
            }
            None => Ok(()),
        }
    }
}

fn expired(mark: &Oid, repo_id: &str) -> Error {
    Error::CursorExpired(format!(
        "commit {mark} is no longer in this range of {repo_id}"
    ))
}

/// The chain position (plus one) that `since` excludes up to and including; 0 when it
/// excludes nothing.
fn since_stop<S: Source>(
    view: &mut View<'_, S>,
    until_ord: usize,
    since: Option<&Oid>,
) -> Result<usize> {
    let since = match since {
        Some(since) => since,
        None => return Ok(0),
    };
    if let Some(seq) = view.index.commit_seq(since) {
        if let Some(ord) = view.lookup.ord_of(seq) {
            return Ok(ord as usize + 1);
        }
    }
    // `since` is off the chain. What it reaches is left out, and on a first-parent
    // chain that is everything up to one position.
    let hidden = hidden_by(view, since)?;
    let mut ord = until_ord + 1;
    while ord > 0 {
        ord -= 1;
        let seq = match view.index.chain.get(ord) {
            Some(seq) => *seq,
            None => continue,
        };
        if hidden.get(seq as usize) == Some(&true) {
            return Ok(ord + 1);
        }
    }
    Ok(0)
}

/// A flag per commit of the index: `seq` reaches it (itself included). Read from the
/// parents the index holds; a parent without a row is where history starts.
pub fn reached(index: &Index, seq: u32) -> Vec<bool> {
    let mut flags = vec![false; index.commits.len()];
    let mut stack: Vec<u32> = vec![seq];
    while let Some(at) = stack.pop() {
        match flags.get_mut(at as usize) {
            Some(flag) => {
                if *flag {
                    continue;
                }
                *flag = true;
            }
            None => continue,
        }
        for parent in index.parents_of(at) {
            if let Some(parent_seq) = index.commit_seq(parent) {
                stack.push(parent_seq);
            }
        }
    }
    flags
}

/// A flag per commit of the index: `since` reaches it, so a range that starts after
/// `since` leaves it out. `since` need not have a row itself; then git is asked.
fn hidden_by<S: Source>(view: &mut View<'_, S>, since: &Oid) -> Result<Vec<bool>> {
    if let Some(seq) = view.index.commit_seq(since) {
        return Ok(reached(view.index, seq));
    }
    let hidden = ancestors(view.source, since)?;
    let mut flags = vec![false; view.index.commits.len()];
    for seq in 0..view.index.commits.len() {
        if hidden.contains(&view.index.commits[seq].oid) {
            flags[seq] = true;
        }
    }
    Ok(flags)
}

// ---------------------------------------------------------------------------
// Filters
// ---------------------------------------------------------------------------

/// A `PathGlob` over `change.path`.
#[derive(Clone, Debug)]
pub struct PathSpec {
    glob: PathGlob,
    /// The glob's directory prefix without wildcards; empty when it has none.
    prefix: String,
}

impl PathSpec {
    pub fn new(pattern: &str) -> PathSpec {
        PathSpec {
            glob: PathGlob::new(pattern),
            prefix: path_glob_prefix(pattern),
        }
    }

    pub fn matches(&self, path: &str) -> bool {
        self.glob.matches(path)
    }
}

/// The `change` rows of a commit that `spec` matches (all of them without a spec), in
/// path order.
pub fn changes_matching<'a>(
    index: &'a Index,
    seq: u32,
    spec: Option<&PathSpec>,
) -> Vec<&'a ChangeRow> {
    let rows = index.changes_of(seq);
    let mut out = Vec::new();
    let spec = match spec {
        Some(spec) => spec,
        None => {
            for row in rows {
                out.push(row);
            }
            return out;
        }
    };
    // Every path the glob matches is its prefix or lies under it: `/` + 1 is `0`.
    let mut start = 0;
    let mut upper = String::new();
    if !spec.prefix.is_empty() {
        let mut lo = 0;
        let mut hi = rows.len();
        while lo < hi {
            let mid = lo + (hi - lo) / 2;
            if index.strings.get(rows[mid].path) < spec.prefix.as_str() {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        start = lo;
        upper.push_str(&spec.prefix);
        upper.push('0');
    }
    for row in &rows[start..] {
        let path = index.strings.get(row.path);
        if !upper.is_empty() && path >= upper.as_str() {
            break;
        }
        if spec.matches(path) {
            out.push(row);
        }
    }
    out
}

/// The part of an [`AuthorFilter`] that no commit can match: `id` and `principal`
/// describe authors of note lines. `None` when the filter applies to commits.
pub fn author_filter_unsupported(filter: &AuthorFilter) -> Option<&'static str> {
    if filter.id.is_some() {
        Some("author.id")
    } else if filter.principal.is_some() {
        Some("author.principal")
    } else {
        None
    }
}

/// How a person is written as a group key: `Name <email>`.
pub fn person_key(name: &str, email: &str) -> String {
    format!("{name} <{email}>")
}

/// Everything a call narrows commits by, beyond the range.
pub struct Filter {
    pub path: Option<PathSpec>,
    /// Per commit: it touched the wanted symbol.
    symbol_commits: Option<Vec<bool>>,
    /// Per commit: its author, as the commit wrote it, is the wanted person.
    persons: Option<Vec<bool>>,
    kind: Option<AuthorKind>,
    /// Per commit: a `contrib` row matches the wanted agent and model.
    tool_commits: Option<Vec<bool>>,
    /// The kind of every commit that has `contrib` rows.
    kinds: Vec<Option<AuthorKind>>,
    pub mailmap: Mailmap,
    /// True when the call filtered by author.
    pub by_author: bool,
}

fn flag(set: &Option<Vec<bool>>, seq: u32) -> bool {
    match set {
        Some(set) => match set.get(seq as usize) {
            Some(value) => *value,
            None => false,
        },
        None => true,
    }
}

fn row_matches_tool(
    index: &Index,
    in_notes: bool,
    row: &ContribRow,
    agent: Option<&str>,
    model: Option<&str>,
) -> bool {
    let strings = if in_notes {
        &index.notes.strings
    } else {
        &index.strings
    };
    let agent_ok = match agent {
        Some(wanted) => match row.tool {
            Some(tool) => tool_matches(wanted, strings.get(tool)),
            None => false,
        },
        None => true,
    };
    let model_ok = match model {
        Some(wanted) => match row.model {
            Some(found) => model_matches(wanted, strings.get(found)),
            None => false,
        },
        None => true,
    };
    agent_ok && model_ok
}

impl Filter {
    /// `with_signals` loads the attribution of every commit, for [`Filter::kind_of`] and
    /// [`Filter::has_signal`]; it is loaded anyway when the author filter needs it.
    pub fn build<S: Source>(
        view: &mut View<'_, S>,
        path: Option<&str>,
        symbol: Option<&str>,
        author: Option<&AuthorFilter>,
        with_signals: bool,
    ) -> Result<Filter> {
        let index = view.index;
        if let Some(author) = author {
            if let Some(field) = author_filter_unsupported(author) {
                return Err(Error::invalid(
                    field,
                    String::from(
                        "this describes the author of a note line; commits have author.person, \
                         author.kind, author.agent and author.model",
                    ),
                ));
            }
        }
        let path = match path {
            Some(path) => Some(PathSpec::new(path)),
            None => None,
        };
        let head = head_of(view)?;
        let mailmap = load_mailmap(view.source, &head)?;
        let n = index.commits.len();

        let symbol_commits = match symbol {
            None => None,
            Some(qname) => {
                let mut set = vec![false; n];
                for key in view.lookup.keys_named(index, qname) {
                    let key_path = index.strings.get(index.symkeys[*key as usize].path);
                    if let Some(spec) = &path {
                        if !spec.matches(key_path) {
                            continue;
                        }
                    }
                    for (_, commit) in view.lookup.commits_touching(*key) {
                        if let Some(slot) = set.get_mut(*commit as usize) {
                            *slot = true;
                        }
                    }
                }
                Some(set)
            }
        };

        let wanted_person = match author {
            Some(author) => author.person.as_deref(),
            None => None,
        };
        let persons = match wanted_person {
            None => None,
            Some(wanted) => {
                let wanted = wanted.trim().to_lowercase();
                // One answer per identity as commits wrote it.
                let mut known: HashMap<(u32, u32), bool> = HashMap::new();
                let mut set = vec![false; n];
                for seq in 0..n {
                    let row = &index.commits[seq];
                    let key = (row.author_name, row.author_email);
                    let is = match known.get(&key) {
                        Some(is) => *is,
                        None => {
                            let (name, email) =
                                mailmap.resolve(index.strings.get(key.0), index.strings.get(key.1));
                            let is = name.to_lowercase() == wanted
                                || email.to_lowercase() == wanted
                                || person_key(&name, &email).to_lowercase() == wanted;
                            known.insert(key, is);
                            is
                        }
                    };
                    set[seq] = is;
                }
                Some(set)
            }
        };

        let agent = match author {
            Some(author) => author.agent.as_deref(),
            None => None,
        };
        let model = match author {
            Some(author) => author.model.as_deref(),
            None => None,
        };
        let kind = match author {
            Some(author) => author.kind,
            None => None,
        };
        let wants_tool = agent.is_some() || model.is_some();
        let mut tool_commits = if wants_tool {
            Some(vec![false; n])
        } else {
            None
        };
        let mut kinds: Vec<Option<AuthorKind>> = Vec::new();
        // The rows are only read when something asks about attribution.
        if with_signals || wants_tool || kind.is_some() {
            kinds = vec![None; n];
            for in_notes in [false, true] {
                let rows = if in_notes {
                    &index.notes.contribs
                } else {
                    &index.contribs
                };
                for row in rows {
                    let seq = row.commit as usize;
                    if let Some(slot) = kinds.get_mut(seq) {
                        let so_far = slot.unwrap_or(AuthorKind::Unknown);
                        *slot = Some(combine_kinds(&[so_far, row.kind]));
                    }
                    if let Some(set) = &mut tool_commits {
                        if row_matches_tool(index, in_notes, row, agent, model) {
                            if let Some(slot) = set.get_mut(seq) {
                                *slot = true;
                            }
                        }
                    }
                }
            }
        }

        Ok(Filter {
            path,
            symbol_commits,
            persons,
            kind,
            tool_commits,
            kinds,
            mailmap,
            by_author: author.is_some(),
        })
    }

    /// The attribution kind of a commit: from its `contrib` rows, `unknown` without any.
    pub fn kind_of(&self, seq: u32) -> AuthorKind {
        match self.kinds.get(seq as usize) {
            Some(Some(kind)) => *kind,
            _ => AuthorKind::Unknown,
        }
    }

    /// True when the commit carries any attribution signal.
    pub fn has_signal(&self, seq: u32) -> bool {
        matches!(self.kinds.get(seq as usize), Some(Some(_)))
    }

    /// The symbol part of the filter.
    pub fn accepts_symbol(&self, seq: u32) -> bool {
        flag(&self.symbol_commits, seq)
    }

    /// The author part of the filter.
    pub fn accepts_author(&self, seq: u32) -> bool {
        let kind_ok = match self.kind {
            Some(kind) => self.kind_of(seq) == kind,
            None => true,
        };
        flag(&self.persons, seq) && kind_ok && flag(&self.tool_commits, seq)
    }

    /// The path and symbol part: is the commit in scope at all, whoever wrote it?
    pub fn accepts_scope(&self, index: &Index, seq: u32) -> bool {
        if !self.accepts_symbol(seq) {
            return false;
        }
        // A wanted symbol already implies the path: its key was matched against it.
        match (&self.path, &self.symbol_commits) {
            (Some(spec), None) => !changes_matching(index, seq, Some(spec)).is_empty(),
            _ => true,
        }
    }

    pub fn accepts(&self, index: &Index, seq: u32) -> bool {
        self.accepts_author(seq) && self.accepts_scope(index, seq)
    }

    /// The scope of a commit met on a walk that is not along the first-parent chain.
    /// A merge is in scope, as in `git log -- <path>`, only when the path differs from
    /// every parent: a merge that took the path as one parent had it is left out, and
    /// so is every merge without a path filter.
    pub fn accepts_scope_any_parent<S: Source>(
        &self,
        view: &mut View<'_, S>,
        seq: u32,
    ) -> Result<bool> {
        let index = view.index;
        let parents = index.parents_of(seq);
        if parents.len() < 2 {
            return Ok(self.accepts_scope(index, seq));
        }
        let spec = match &self.path {
            Some(spec) => spec,
            None => return Ok(false),
        };
        // The stored changes are against the first parent.
        if !self.accepts_symbol(seq) || changes_matching(index, seq, Some(spec)).is_empty() {
            return Ok(false);
        }
        let oid = index.commits[seq as usize].oid;
        for parent in &parents[1..] {
            let changes = match view.source.diff_commits(Some(parent), &oid) {
                Ok(changes) => changes,
                // A parent the repository does not have: nothing to compare with.
                Err(Error::NotFound(_)) => return Ok(false),
                Err(e) => return Err(e),
            };
            let mut any = false;
            for change in &changes {
                if spec.matches(&change.path) {
                    any = true;
                    break;
                }
            }
            if !any {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// [`Filter::accepts`] on a walk that is not along the first-parent chain.
    pub fn accepts_any_parent<S: Source>(&self, view: &mut View<'_, S>, seq: u32) -> Result<bool> {
        if !self.accepts_author(seq) {
            return Ok(false);
        }
        self.accepts_scope_any_parent(view, seq)
    }

    /// The commit's author after mailmap.
    pub fn person(&self, index: &Index, seq: u32) -> (String, String) {
        match index.commits.get(seq as usize) {
            Some(row) => self.mailmap.resolve(
                index.strings.get(row.author_name),
                index.strings.get(row.author_email),
            ),
            None => (String::new(), String::new()),
        }
    }
}

// ---------------------------------------------------------------------------
// Commits
// ---------------------------------------------------------------------------

/// Cuts the lists of a `detailed` commit to what a tool serves: at most
/// [`DETAIL_MAX_FILES`] files and [`DETAIL_MAX_SYMBOLS`] symbols, the first in the
/// order they are in, and says so with `cut`.
pub fn bound_detail(commit: &mut Commit) {
    if let Some(files) = &mut commit.files {
        if files.len() > DETAIL_MAX_FILES {
            files.truncate(DETAIL_MAX_FILES);
            commit.cut = true;
        }
    }
    if let Some(symbols) = &mut commit.symbols {
        if symbols.len() > DETAIL_MAX_SYMBOLS {
            symbols.truncate(DETAIL_MAX_SYMBOLS);
            commit.cut = true;
        }
    }
}

/// Takes from a commit everything that `detailed` adds.
pub fn without_detail(commit: &mut Commit) {
    commit.author = None;
    commit.parents = None;
    commit.body = None;
    commit.files = None;
    commit.symbols = None;
    commit.contrib = None;
}

fn opt_string(strings: &crate::model::Strings, id: Option<u32>) -> Option<String> {
    match id {
        Some(id) => Some(String::from(strings.get(id))),
        None => None,
    }
}

fn push_contribs(out: &mut Vec<Contrib>, strings: &crate::model::Strings, rows: &[ContribRow]) {
    for row in rows {
        out.push(Contrib {
            kind: row.kind,
            name: opt_string(strings, row.name),
            tool: opt_string(strings, row.tool),
            model: opt_string(strings, row.model),
            signal: signal_from_code(row.signal).unwrap_or(""),
            tier: row.tier,
        });
    }
}

/// A commit of the index as tools return it.
pub fn to_commit<S: Source>(view: &mut View<'_, S>, seq: u32, detailed: bool) -> Result<Commit> {
    let index = view.index;
    let row = match index.commits.get(seq as usize) {
        Some(row) => row,
        None => return Err(Error::Internal(format!("no commit {seq} in the index"))),
    };
    let mut commit = Commit {
        oid: row.oid,
        time: row.commit_time,
        subject: String::from(index.strings.get(row.subject)),
        author: None,
        parents: None,
        body: None,
        files: None,
        symbols: None,
        contrib: None,
        cut: false,
    };
    if !detailed {
        return Ok(commit);
    }
    commit.author = Some((
        String::from(index.strings.get(row.author_name)),
        String::from(index.strings.get(row.author_email)),
    ));
    commit.parents = Some(index.parents_of(seq).to_vec());
    // The body stays in git.
    let info = view.source.commit(&row.oid)?;
    commit.body = Some(String::from(body_of(&info.message)));
    let mut files = Vec::new();
    for change in index.changes_of(seq) {
        files.push(FileChange {
            path: String::from(index.strings.get(change.path)),
            status: change.status,
            added: change.lines.map(|l| l.0),
            deleted: change.lines.map(|l| l.1),
        });
    }
    commit.files = Some(files);
    // By path, name and kind, as the reference orders them.
    let mut touched: Vec<(&str, &str, &str, Touch)> = Vec::new();
    for touch in index.touches_of(seq) {
        if let Some(key) = index.symkeys.get(touch.key as usize) {
            touched.push((
                index.strings.get(key.path),
                index.strings.get(key.qname),
                index.strings.get(key.kind),
                touch.touch,
            ));
        }
    }
    touched.sort();
    let mut symbols = Vec::with_capacity(touched.len());
    for (path, qname, _, touch) in touched {
        symbols.push(SymbolTouch {
            path: String::from(path),
            symbol: String::from(qname),
            touch,
        });
    }
    // The index always looks for symbols, so an empty list means none was touched.
    commit.symbols = Some(symbols);
    let mut contrib = Vec::new();
    push_contribs(&mut contrib, &index.strings, index.trailers_of(seq));
    push_contribs(
        &mut contrib,
        &index.notes.strings,
        index.note_contribs_of(seq),
    );
    commit.contrib = Some(contrib);
    Ok(commit)
}

/// One commit as tools return it. `not_found` when the repository has no such commit;
/// a commit the index has no row for is built from git alone, with `symbols` and
/// `contrib` left out.
pub fn commit<S: Source>(view: &mut View<'_, S>, oid: &Oid, detailed: bool) -> Result<Commit> {
    if let Some(seq) = view.index.commit_seq(oid) {
        return to_commit(view, seq, detailed);
    }
    let info = view.source.commit(oid)?;
    let mut commit = Commit {
        oid: *oid,
        time: info.committer.time,
        subject: String::from(info.subject()),
        author: None,
        parents: None,
        body: None,
        files: None,
        symbols: None,
        contrib: None,
        cut: false,
    };
    if detailed {
        commit.author = Some((info.author.name.clone(), info.author.email.clone()));
        commit.parents = Some(info.parents.clone());
        commit.body = Some(String::from(info.body()));
        let mut contents = Contents::new(view.index.max_text_bytes);
        let mut changes = changes_of_commit(view.source, &info)?;
        changes.sort_by(|a, b| a.path.cmp(&b.path));
        let mut files = Vec::new();
        for change in changes {
            let delta = contents.delta::<S, NoSymbols>(view.source, &change, None)?;
            files.push(FileChange {
                status: change.status,
                path: change.path,
                added: delta.lines.map(|l| l.0),
                deleted: delta.lines.map(|l| l.1),
            });
        }
        commit.files = Some(files);
    }
    Ok(commit)
}

/// Commits that changed `query.path` or `query.symbol`, newest first: head first along
/// the first-parent chain, or with `first_parent: false` by committer time descending,
/// then commit id ascending. `after` is the last commit of the page before.
///
/// `invalid_argument` when `query.author` names `id` or `principal`; `not_indexed` when
/// `until` is a commit the index does not hold; `cursor_expired` when `after` is not
/// among the commits of the range any more.
pub fn log<S: Source>(
    view: &mut View<'_, S>,
    query: &HistoryQuery,
    after: Option<&Oid>,
) -> Result<Vec<Commit>> {
    let filter = Filter::build(
        view,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        false,
    )?;
    let mut out = Vec::new();
    if query.limit == 0 {
        return Ok(out);
    }
    let mut range = Range::of_log(query);
    range.after = after.copied();
    let mut walk = Walk::new(view, &range)?;
    while let Some(seq) = walk.next(view.index, view.lookup) {
        let accepted = if query.first_parent {
            filter.accepts(view.index, seq)
        } else {
            filter.accepts_any_parent(view, seq)?
        };
        if accepted {
            out.push(to_commit(view, seq, query.detailed)?);
        }
        if out.len() >= query.limit {
            break;
        }
    }
    walk.finish(view.repo_id)?;
    Ok(out)
}

/// How many commits a [`log`] call looked at before the author filter, and how many of
/// those carry any attribution signal (`HistoryResult.signals`).
pub fn signals<S: Source>(view: &mut View<'_, S>, query: &HistoryQuery) -> Result<Signals> {
    // The author filter is validated like the call it belongs to; the counts ignore it.
    let filter = Filter::build(
        view,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        true,
    )?;
    let mut signals = Signals::default();
    let mut walk = Walk::new(view, &Range::of_log(query))?;
    while let Some(seq) = walk.next(view.index, view.lookup) {
        let in_scope = if query.first_parent {
            filter.accepts_scope(view.index, seq)
        } else {
            filter.accepts_scope_any_parent(view, seq)?
        };
        if in_scope {
            signals.commits += 1;
            if filter.has_signal(seq) {
                signals.with_signal += 1;
            }
        }
    }
    Ok(signals)
}

// ---------------------------------------------------------------------------
// Activity and churn
// ---------------------------------------------------------------------------

fn add_author(authors: &mut Vec<String>, author: &str) {
    if let Err(at) = authors.binary_search_by(|have| have.as_str().cmp(author)) {
        authors.insert(at, String::from(author));
    }
}

fn tally_at<'a>(
    groups: &'a mut Vec<ActivityTally>,
    ids: &mut HashMap<String, usize>,
    key: &str,
) -> &'a mut ActivityTally {
    let at = match ids.get(key) {
        Some(at) => *at,
        None => {
            groups.push(ActivityTally {
                key: String::from(key),
                commits: 0,
                added: 0,
                deleted: 0,
                authors: Vec::new(),
            });
            ids.insert(String::from(key), groups.len() - 1);
            groups.len() - 1
        }
    };
    &mut groups[at]
}

/// The groups of `activity` before they are counted down, ordered and cut: every group
/// of the range in key order, each with the set of its authors. `query.limit` is not
/// applied. The second value is set when `query.author` was used or the grouping is
/// `kind`.
pub fn activity_tallies<S: Source>(
    view: &mut View<'_, S>,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityTally>, Option<Signals>)> {
    let group_by = match query.group_by.as_deref() {
        Some(g) => {
            if g == "repo" || g == "path" || g == "author" || g == "month" || g == "kind" {
                g
            } else {
                return Err(Error::invalid(
                    "group_by",
                    format!("{g:?} is not one of repo, path, author, month, kind"),
                ));
            }
        }
        None => {
            return Err(Error::invalid(
                "group_by",
                String::from("activity needs group_by: repo, path, author, month or kind"),
            ));
        }
    };
    let filter = Filter::build(
        view,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        true,
    )?;
    let index = view.index;
    let mut groups: Vec<ActivityTally> = Vec::new();
    let mut ids: HashMap<String, usize> = HashMap::new();
    let mut signals = Signals::default();
    let mut walk = Walk::new(view, &Range::of(query))?;
    while let Some(seq) = walk.next(index, view.lookup) {
        if !filter.accepts_symbol(seq) {
            continue;
        }
        let changes = changes_matching(index, seq, filter.path.as_ref());
        if filter.path.is_some() && changes.is_empty() {
            continue;
        }
        signals.commits += 1;
        if filter.has_signal(seq) {
            signals.with_signal += 1;
        }
        if !filter.accepts_author(seq) {
            continue;
        }
        let (name, email) = filter.person(index, seq);
        let author = email.to_lowercase();
        if group_by == "path" {
            for change in &changes {
                let tally = tally_at(&mut groups, &mut ids, index.strings.get(change.path));
                let (added, deleted) = change.lines.unwrap_or((0, 0));
                tally.commits += 1;
                tally.added = tally.added.saturating_add(added);
                tally.deleted = tally.deleted.saturating_add(deleted);
                add_author(&mut tally.authors, &author);
            }
            continue;
        }
        let key = if group_by == "repo" {
            String::from(view.repo_id)
        } else if group_by == "author" {
            person_key(&name, &email)
        } else if group_by == "month" {
            month_key(index.commits[seq as usize].commit_time)
        } else {
            String::from(filter.kind_of(seq).as_str())
        };
        let tally = tally_at(&mut groups, &mut ids, &key);
        tally.commits += 1;
        for change in &changes {
            let (added, deleted) = change.lines.unwrap_or((0, 0));
            tally.added = tally.added.saturating_add(added);
            tally.deleted = tally.deleted.saturating_add(deleted);
        }
        add_author(&mut tally.authors, &author);
    }
    walk.finish(view.repo_id)?;
    groups.sort_by(|a, b| a.key.cmp(&b.key));
    let signals = if filter.by_author || group_by == "kind" {
        Some(signals)
    } else {
        None
    };
    Ok((groups, signals))
}

/// Counts per `query.group_by` group over the commits in range: commits, lines added
/// and deleted, and distinct authors after mailmap; commits descending, then key
/// ascending, at most `query.limit` groups.
pub fn activity<S: Source>(
    view: &mut View<'_, S>,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityGroup>, Option<Signals>)> {
    let (tallies, signals) = activity_tallies(view, query)?;
    let mut out: Vec<ActivityGroup> = Vec::with_capacity(tallies.len());
    for tally in tallies {
        out.push(ActivityGroup {
            key: tally.key,
            commits: tally.commits,
            added: tally.added,
            deleted: tally.deleted,
            authors: tally.authors.len() as u64,
        });
    }
    out.sort_by(|a, b| b.commits.cmp(&a.commits).then(a.key.cmp(&b.key)));
    out.truncate(query.limit);
    Ok((out, signals))
}

/// Commits on the first-parent chain, and their distinct authors after mailmap, in the
/// [`CHURN_DAYS`] days up to the head commit's time. `path` narrows it to commits that
/// changed something under that `PathGlob`.
pub fn churn<S: Source>(view: &mut View<'_, S>, path: Option<&str>) -> Result<Churn> {
    let index = view.index;
    let head = head_of(view)?;
    let head_time = commit_time(view, &head)?;
    let spec = match path {
        Some(path) => Some(PathSpec::new(path)),
        None => None,
    };
    let mailmap = load_mailmap(view.source, &head)?;
    // The first second inside the window. The head commit's time is whatever its
    // repository wrote: saturate, so the head stays in its own window.
    let window_start = head_time.saturating_sub(i64::from(CHURN_DAYS) * 86_400 - 1);
    let mut commits = 0u64;
    let mut authors: Vec<String> = Vec::new();
    for seq in &index.chain {
        let row = &index.commits[*seq as usize];
        if row.commit_time < window_start || row.commit_time > head_time {
            continue;
        }
        if let Some(spec) = &spec {
            if changes_matching(index, *seq, Some(spec)).is_empty() {
                continue;
            }
        }
        commits += 1;
        let (_, email) = mailmap.resolve(
            index.strings.get(row.author_name),
            index.strings.get(row.author_email),
        );
        add_author(&mut authors, &email.to_lowercase());
    }
    Ok(Churn {
        days: CHURN_DAYS,
        commits,
        authors: authors.len() as u64,
    })
}

/// The rule lines of the repository's `CODEOWNERS` file at the indexed head, in file
/// order: `MapResult.owners`.
pub fn owners<S: Source>(view: &mut View<'_, S>) -> Result<Vec<OwnerLine>> {
    let head = head_of(view)?;
    load_codeowners(view.source, &head)
}

/// The key each of `commits` is counted under when a caller groups commits by author:
/// `Name <email>` of the commit's author after the `.mailmap` at the head.
pub fn author_keys<S: Source>(view: &mut View<'_, S>, commits: &[Oid]) -> Result<Vec<String>> {
    let head = head_of(view)?;
    let mailmap = load_mailmap(view.source, &head)?;
    let mut out = Vec::with_capacity(commits.len());
    for oid in commits {
        let (name, email) = match view.index.commit_seq(oid) {
            Some(seq) => {
                let row = &view.index.commits[seq as usize];
                mailmap.resolve(
                    view.index.strings.get(row.author_name),
                    view.index.strings.get(row.author_email),
                )
            }
            None => {
                let info = view.source.commit(oid)?;
                mailmap.resolve(&info.author.name, &info.author.email)
            }
        };
        out.push(person_key(&name, &email));
    }
    Ok(out)
}
