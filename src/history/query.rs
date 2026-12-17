//! The reading side: resolving a `When`, walking a range of commits in contract order,
//! the filters of a `history` call, and the answers built from index rows.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use rusqlite::{Connection, OptionalExtension};

use super::delta::Contents;
use super::mailmap::{Mailmap, load_mailmap};
use super::trailers::{combine_kinds, model_matches, tool_matches};
use super::{ActivityTally, HistoryQuery, WhenBound};
use crate::error::{Error, Result};
use crate::mcp::types::{
    ActivityGroup, AuthorFilter, AuthorKind, Churn, Commit, CommitLoc, Contrib, FileChange,
    FileStatus, Person, Resolved, ResolvedAs, Signals, SymbolTouch, Touch,
};
use crate::store::{Head, RepoView, find_head, meta_get};
use crate::util::{
    NoteDate, Oid, PathGlob, WhenDate, format_rfc3339, path_glob_prefix, split_oids,
};

/// The window `map` reports churn for, in days (contract 3.2, `MapResult.churn`).
pub const CHURN_DAYS: u32 = 90;

/// A `commits` row, as far as the queries need it.
#[derive(Clone, Debug)]
pub(crate) struct CommitRow {
    pub id: i64,
    pub oid: Oid,
    pub parents: Vec<u8>,
    pub author_name: String,
    pub author_email: String,
    pub commit_time: i64,
    pub subject: String,
}

/// The columns of [`CommitRow`], for a table aliased `c`.
pub(crate) const ROW_COLUMNS: &str =
    "c.id, c.oid, c.parents, c.author_name, c.author_email, c.commit_time, c.subject";

pub(crate) fn read_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<CommitRow> {
    Ok(CommitRow {
        id: r.get(0)?,
        oid: r.get(1)?,
        parents: r.get(2)?,
        author_name: r.get(3)?,
        author_email: r.get(4)?,
        commit_time: r.get(5)?,
        subject: r.get(6)?,
    })
}

pub(crate) fn row_by_oid(conn: &Connection, oid: &Oid) -> Result<Option<CommitRow>> {
    Ok(conn
        .prepare_cached(&format!(
            "SELECT {ROW_COLUMNS} FROM commits c WHERE c.oid = ?1"
        ))?
        .query_row([oid], read_row)
        .optional()?)
}

pub(crate) fn chain_ord(conn: &Connection, ref_id: i64, oid: &Oid) -> Result<Option<i64>> {
    Ok(conn
        .prepare_cached(
            "SELECT ch.ord FROM chain ch JOIN commits c ON c.id = ch.commit_id
             WHERE ch.ref_id = ?1 AND c.oid = ?2",
        )?
        .query_row((ref_id, oid), |r| r.get(0))
        .optional()?)
}

/// `[index] max_text_bytes` as the shard was built with it.
pub(crate) fn max_text_bytes(conn: &Connection) -> Result<u64> {
    Ok(meta_get(conn, crate::store::db::META_MAX_TEXT_BYTES)?
        .and_then(|v| v.parse().ok())
        .unwrap_or(2 * 1024 * 1024))
}

// ---------------------------------------------------------------------------
// When
// ---------------------------------------------------------------------------

/// See [`crate::history::resolve_when`].
pub(crate) fn resolve_when(
    view: &RepoView,
    head: &Head,
    input: &str,
    bound: WhenBound,
) -> Result<Resolved> {
    let trimmed = input.trim();
    let resolved = |as_: ResolvedAs, ref_name: &str, commit: Oid, time: i64| Resolved {
        input: input.to_string(),
        as_,
        repo: view.repo_id.clone(),
        ref_: ref_name.to_string(),
        commit,
        commit_time: format_rfc3339(time),
    };

    if let Some(date) = WhenDate::parse(trimmed) {
        // Committer times do not have to rise along a chain. "Nearest the head" is by
        // position, so the answer is the newest position whose time qualifies.
        let (limit, comparison) = match bound {
            WhenBound::Upper => (date.upper_unix(), "<="),
            WhenBound::Lower => (date.lower_unix(), "<"),
        };
        let found: Option<(Oid, i64)> = view
            .conn
            .query_row(
                &format!(
                    "SELECT c.oid, c.commit_time FROM chain ch JOIN commits c ON c.id = ch.commit_id
                     WHERE ch.ref_id = ?1 AND c.commit_time {comparison} ?2
                     ORDER BY ch.ord DESC LIMIT 1"
                ),
                (head.ref_id, limit),
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        return match found {
            Some((commit, time)) => Ok(resolved(ResolvedAs::Date, &head.ref_name, commit, time)),
            None => Err(Error::not_found(format!(
                "no commit on {} of {} is {} {trimmed}",
                head.ref_name,
                view.repo_id,
                match bound {
                    WhenBound::Upper => "as old as",
                    WhenBound::Lower => "older than",
                }
            ))),
        };
    }

    // A tracked ref means its indexed head, not wherever the mirror has moved to since.
    if let Some(tracked) = find_head(&view.heads, Some(trimmed)) {
        let time = commit_time(view, &tracked.commit)?;
        return Ok(resolved(
            ResolvedAs::Ref,
            &tracked.ref_name,
            tracked.commit,
            time,
        ));
    }
    let commit = view.mirror.resolve_rev(trimmed).map_err(|e| match e {
        Error::NotFound(_) => Error::not_found(format!(
            "{trimmed:?} is not a date, a commit or a ref of {}",
            view.repo_id
        )),
        other => other,
    })?;
    let is_hex = trimmed.len() >= 7 && trimmed.chars().all(|c| c.is_ascii_hexdigit());
    let as_ = if is_hex && commit.to_hex().starts_with(&trimmed.to_ascii_lowercase()) {
        ResolvedAs::Commit
    } else {
        ResolvedAs::Ref
    };
    if row_by_oid(&view.conn, &commit)?.is_none() {
        return Err(Error::not_indexed(format!(
            "commit {commit} of {} is not reachable from an indexed ref",
            view.repo_id
        )));
    }
    let time = commit_time(view, &commit)?;
    Ok(resolved(as_, &head.ref_name, commit, time))
}

fn commit_time(view: &RepoView, oid: &Oid) -> Result<i64> {
    match row_by_oid(&view.conn, oid)? {
        Some(row) => Ok(row.commit_time),
        None => Ok(view.mirror.commit(oid)?.committer.time),
    }
}

// ---------------------------------------------------------------------------
// Ranges
// ---------------------------------------------------------------------------

/// Which commits a call is about, and in which order they are visited.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Range {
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
    /// Without `first_parent`, visit merge commits too. The caller decides which of
    /// them to keep: see [`Filter::accepts_merge`].
    pub merges: bool,
}

impl Range {
    pub(crate) fn of(query: &HistoryQuery) -> Range {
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
    pub(crate) fn of_log(query: &HistoryQuery) -> Range {
        Range {
            merges: !query.first_parent && query.path.is_some(),
            ..Range::of(query)
        }
    }

    pub(crate) fn after(mut self, after: Option<&Oid>) -> Range {
        self.after = after.copied();
        self
    }

    pub(crate) fn at(mut self, at: Option<&Oid>) -> Range {
        self.at = at.copied();
        self
    }
}

/// Visits the commits of `range` in contract order (CONTRACT 3.2) until `visit` returns
/// `false`: head first along the first-parent chain of `until`, or, without
/// `first_parent`, every non-merge commit `until` reaches (every commit, merges too,
/// with `range.merges`) by committer time descending and then commit id ascending.
///
/// `not_found` when a bound is not a commit of the mirror, `not_indexed` when `until`
/// has no row, `cursor_expired` when `range.after` or `range.at` is not among the
/// commits of the range.
pub(crate) fn walk(
    view: &RepoView,
    head: &Head,
    range: &Range,
    visit: &mut dyn FnMut(&CommitRow) -> Result<bool>,
) -> Result<()> {
    let conn = &view.conn;
    let until = range.until.unwrap_or(head.commit);
    if row_by_oid(conn, &until)?.is_none() {
        return Err(if view.mirror.has_commit(&until) {
            Error::not_indexed(format!(
                "commit {until} of {} is not reachable from an indexed ref",
                view.repo_id
            ))
        } else {
            Error::not_found(format!("no commit {until} in {}", view.repo_id))
        });
    }
    if let Some(since) = &range.since
        && !view.mirror.has_commit(since)
    {
        return Err(Error::not_found(format!(
            "no commit {since} in {}",
            view.repo_id
        )));
    }
    let ancestors_of = |oid: &Oid| -> Result<HashSet<Oid>> {
        Ok(view.mirror.reachable(&[*oid], &[])?.into_iter().collect())
    };
    let expired = |after: &Oid| {
        Error::CursorExpired(format!(
            "commit {after} is no longer in this range of {}",
            view.repo_id
        ))
    };
    // Where the visit begins: after a commit, or at one. `None` is the first commit.
    let begin: Option<(Oid, bool)> = match (range.after, range.at) {
        (Some(after), _) => Some((after, false)),
        (None, Some(at)) => Some((at, true)),
        (None, None) => None,
    };
    // Off the indexed chain there is no position to jump to: commits are passed over
    // until the cursor's commit has gone by, or the commit to begin at has come.
    let mut pending = begin;
    let mut step = |row: &CommitRow| -> Result<(bool, bool)> {
        match pending {
            Some((mark, _)) if row.oid != mark => Ok((true, false)),
            Some((_, inclusive)) => {
                pending = None;
                match inclusive {
                    true => Ok((visit(row)?, true)),
                    false => Ok((true, true)),
                }
            }
            None => Ok((visit(row)?, true)),
        }
    };

    if !range.first_parent {
        // With one tracked ref, the table holds exactly what its head reaches.
        let whole_table =
            view.heads.len() == 1 && until == view.heads[0].commit && range.since.is_none();
        let allowed: Option<HashSet<Oid>> = if whole_table {
            None
        } else {
            let hidden: Vec<Oid> = range.since.into_iter().collect();
            Some(
                view.mirror
                    .reachable(&[until], &hidden)?
                    .into_iter()
                    .collect(),
            )
        };
        let mut stmt = conn.prepare(&format!(
            "SELECT {ROW_COLUMNS} FROM commits c WHERE length(c.parents) <= ?1
             ORDER BY c.commit_time DESC, c.oid ASC"
        ))?;
        let parents_max = match range.merges {
            true => i64::MAX,
            false => until.as_bytes().len() as i64,
        };
        let mut rows = stmt.query([parents_max])?;
        let mut found = begin.is_none();
        while let Some(r) = rows.next()? {
            let row = read_row(r)?;
            if allowed.as_ref().is_some_and(|set| !set.contains(&row.oid)) {
                continue;
            }
            let (go_on, seen) = step(&row)?;
            found |= seen;
            if !go_on {
                break;
            }
        }
        return match begin {
            Some((mark, _)) if !found => Err(expired(&mark)),
            _ => Ok(()),
        };
    }

    let Some(until_ord) = chain_ord(conn, head.ref_id, &until)? else {
        // `until` is indexed and not on this ref's chain (a merged branch, a tag on
        // another ref): its own first-parent chain is read from the mirror. Every
        // commit on it has a row, because the table is closed under ancestry.
        let chain = view
            .mirror
            .first_parent_chain(&until, range.since.as_ref())?;
        let hidden = match &range.since {
            Some(since) if !chain.reached_stop => Some(ancestors_of(since)?),
            _ => None,
        };
        let mut found = begin.is_none();
        for oid in &chain.commits {
            if hidden.as_ref().is_some_and(|set| set.contains(oid)) {
                break;
            }
            let Some(row) = row_by_oid(conn, oid)? else {
                break;
            };
            let (go_on, seen) = step(&row)?;
            found |= seen;
            if !go_on {
                break;
            }
        }
        return match begin {
            Some((mark, _)) if !found => Err(expired(&mark)),
            _ => Ok(()),
        };
    };

    let since_ord = since_ord(view, head, until_ord, range.since.as_ref())?;
    // On the chain a cursor is a position.
    let until_ord = match &begin {
        None => until_ord,
        Some((mark, inclusive)) => match chain_ord(conn, head.ref_id, mark)? {
            Some(ord) if ord <= until_ord && ord > since_ord => match inclusive {
                true => ord,
                false => ord - 1,
            },
            _ => return Err(expired(mark)),
        },
    };
    let mut stmt = conn.prepare(&format!(
        "SELECT {ROW_COLUMNS} FROM chain ch JOIN commits c ON c.id = ch.commit_id
         WHERE ch.ref_id = ?1 AND ch.ord <= ?2 AND ch.ord > ?3 ORDER BY ch.ord DESC"
    ))?;
    let mut rows = stmt.query((head.ref_id, until_ord, since_ord))?;
    while let Some(r) = rows.next()? {
        if !visit(&read_row(r)?)? {
            break;
        }
    }
    Ok(())
}

/// The chain position that `since` excludes up to (and including); -1 when it excludes
/// nothing.
fn since_ord(view: &RepoView, head: &Head, until_ord: i64, since: Option<&Oid>) -> Result<i64> {
    let Some(since) = since else {
        return Ok(-1);
    };
    if let Some(ord) = chain_ord(&view.conn, head.ref_id, since)? {
        return Ok(ord);
    }
    // `since` is off the chain. What it reaches is left out, and on a first-parent
    // chain that is everything up to one position.
    let hidden: HashSet<Oid> = view.mirror.reachable(&[*since], &[])?.into_iter().collect();
    let mut stmt = view.conn.prepare(
        "SELECT ch.ord, c.oid FROM chain ch JOIN commits c ON c.id = ch.commit_id
         WHERE ch.ref_id = ?1 AND ch.ord <= ?2 ORDER BY ch.ord DESC",
    )?;
    let mut rows = stmt.query((head.ref_id, until_ord))?;
    while let Some(r) = rows.next()? {
        if hidden.contains(&r.get::<_, Oid>(1)?) {
            return Ok(r.get(0)?);
        }
    }
    Ok(-1)
}

/// The chain positions a first-parent range covers on the chain of `head`:
/// `(below the oldest, newest)`. `None` when `until` is not on that chain, and then
/// [`walk`] is the only way through the range.
pub(crate) fn chain_bounds(
    view: &RepoView,
    head: &Head,
    range: &Range,
) -> Result<Option<(i64, i64)>> {
    let until = range.until.unwrap_or(head.commit);
    let Some(until_ord) = chain_ord(&view.conn, head.ref_id, &until)? else {
        return Ok(None);
    };
    if let Some(since) = &range.since
        && !view.mirror.has_commit(since)
    {
        return Err(Error::not_found(format!(
            "no commit {since} in {}",
            view.repo_id
        )));
    }
    Ok(Some((
        since_ord(view, head, until_ord, range.since.as_ref())?,
        until_ord,
    )))
}

// ---------------------------------------------------------------------------
// Filters
// ---------------------------------------------------------------------------

/// A `PathGlob` over `change.path`.
#[derive(Clone, Debug)]
pub(crate) struct PathSpec {
    glob: PathGlob,
    /// The glob's directory prefix without wildcards; empty when it has none.
    prefix: String,
}

/// One `change` row, as far as the queries need it.
#[derive(Clone, Debug)]
pub(crate) struct ChangeRow {
    pub path: String,
    pub status: String,
    pub old: Option<Oid>,
    pub new: Option<Oid>,
    pub added: Option<i64>,
    pub deleted: Option<i64>,
}

fn read_change(r: &rusqlite::Row<'_>) -> rusqlite::Result<ChangeRow> {
    Ok(ChangeRow {
        path: r.get(0)?,
        status: r.get(1)?,
        old: r.get(2)?,
        new: r.get(3)?,
        added: r.get(4)?,
        deleted: r.get(5)?,
    })
}

impl PathSpec {
    pub(crate) fn new(pattern: &str) -> PathSpec {
        PathSpec {
            glob: PathGlob::new(pattern),
            prefix: path_glob_prefix(pattern),
        }
    }

    pub(crate) fn matches(&self, path: &str) -> bool {
        self.glob.matches(path)
    }
}

/// The `change` rows of a commit that `spec` matches (all of them without a spec), in
/// path order.
pub(crate) fn changes_of(
    conn: &Connection,
    commit_id: i64,
    spec: Option<&PathSpec>,
) -> Result<Vec<ChangeRow>> {
    const COLUMNS: &str = "path, status, old_blob, new_blob, added, deleted";
    let rows: Vec<ChangeRow> = match spec {
        Some(spec) if !spec.prefix.is_empty() => {
            // The prefix itself (a file), or anything under it: `/` + 1 is `0`.
            conn.prepare_cached(&format!(
                "SELECT {COLUMNS} FROM change
                 WHERE commit_id = ?1 AND (path = ?2 OR (path >= ?3 AND path < ?4)) ORDER BY path"
            ))?
            .query_map(
                (
                    commit_id,
                    &spec.prefix,
                    format!("{}/", spec.prefix),
                    format!("{}0", spec.prefix),
                ),
                read_change,
            )?
            .collect::<rusqlite::Result<_>>()?
        }
        _ => conn
            .prepare_cached(&format!(
                "SELECT {COLUMNS} FROM change WHERE commit_id = ?1 ORDER BY path"
            ))?
            .query_map([commit_id], read_change)?
            .collect::<rusqlite::Result<_>>()?,
    };
    Ok(match spec {
        Some(spec) => rows.into_iter().filter(|c| spec.matches(&c.path)).collect(),
        None => rows,
    })
}

/// The part of an [`AuthorFilter`] that no commit can match: `id` and `principal`
/// describe authors of note lines. `None` when the filter applies to commits.
///
/// The `history` functions answer such a filter with `invalid_argument` on the field
/// returned here; [`crate::history::search`] returns no hits, and the caller should
/// name the filter under `skipped`.
pub fn author_filter_unsupported(filter: &AuthorFilter) -> Option<&'static str> {
    if filter.id.is_some() {
        Some("author.id")
    } else if filter.principal.is_some() {
        Some("author.principal")
    } else {
        None
    }
}

/// Everything a call narrows commits by, beyond the range.
pub(crate) struct Filter {
    pub path: Option<PathSpec>,
    /// Commits that touched the wanted symbol.
    symbol_commits: Option<HashSet<i64>>,
    /// Author identities, as commits wrote them, that are the wanted person.
    persons: Option<HashSet<(String, String)>>,
    kind: Option<AuthorKind>,
    /// Commits with a `contrib` row that matches the wanted agent and model.
    tool_commits: Option<HashSet<i64>>,
    /// The kind of every commit that has `contrib` rows.
    kinds: HashMap<i64, AuthorKind>,
    pub mailmap: Mailmap,
    /// True when the call filtered by author.
    pub by_author: bool,
}

impl Filter {
    /// `with_signals` loads the attribution of every commit, for [`Filter::kind_of`] and
    /// [`Filter::has_signal`]; it is loaded anyway when the author filter needs it.
    pub(crate) fn build(
        view: &RepoView,
        head: &Head,
        path: Option<&str>,
        symbol: Option<&str>,
        author: Option<&AuthorFilter>,
        with_signals: bool,
    ) -> Result<Filter> {
        let conn = &view.conn;
        if let Some(field) = author.and_then(author_filter_unsupported) {
            return Err(Error::invalid(
                field,
                "this describes the author of a note line; commits have author.person, \
                 author.kind, author.agent and author.model",
            ));
        }
        let path = path.map(PathSpec::new);
        let mailmap = load_mailmap(&view.mirror, &head.commit)?;

        let symbol_commits = match symbol {
            None => None,
            Some(qname) => {
                let mut keys = conn.prepare("SELECT id, path FROM symkey WHERE qname = ?1")?;
                let mut touches =
                    conn.prepare("SELECT commit_id FROM sym_touch WHERE key_id = ?1")?;
                let mut commits = HashSet::new();
                let mut rows = keys.query([qname])?;
                while let Some(r) = rows.next()? {
                    let (key_id, key_path): (i64, String) = (r.get(0)?, r.get(1)?);
                    if path.as_ref().is_some_and(|spec| !spec.matches(&key_path)) {
                        continue;
                    }
                    for commit in touches.query_map([key_id], |r| r.get::<_, i64>(0))? {
                        commits.insert(commit?);
                    }
                }
                Some(commits)
            }
        };

        let persons = match author.and_then(|a| a.person.as_deref()) {
            None => None,
            Some(wanted) => {
                let wanted = wanted.trim();
                let mut stmt =
                    conn.prepare("SELECT DISTINCT author_name, author_email FROM commits")?;
                let mut set = HashSet::new();
                let mut rows = stmt.query([])?;
                while let Some(r) = rows.next()? {
                    let (name, email): (String, String) = (r.get(0)?, r.get(1)?);
                    let (canonical_name, canonical_email) = mailmap.resolve(&name, &email);
                    let same = |text: &str| text.to_lowercase() == wanted.to_lowercase();
                    if same(&canonical_name)
                        || same(&canonical_email)
                        || same(&person_key(&canonical_name, &canonical_email))
                    {
                        set.insert((name, email));
                    }
                }
                Some(set)
            }
        };

        let mut kinds: HashMap<i64, AuthorKind> = HashMap::new();
        let mut tool_commits: Option<HashSet<i64>> = None;
        {
            let agent = author.and_then(|a| a.agent.as_deref());
            let model = author.and_then(|a| a.model.as_deref());
            if agent.is_some() || model.is_some() {
                tool_commits = Some(HashSet::new());
            }
            // The table is only read when something asks about attribution.
            let wanted =
                with_signals || tool_commits.is_some() || author.is_some_and(|a| a.kind.is_some());
            let mut stmt = conn.prepare(
                "SELECT commit_id, kind, tool, model FROM contrib ORDER BY commit_id, ord",
            )?;
            let mut rows = stmt.query([])?;
            while wanted && let Some(r) = rows.next()? {
                let commit_id: i64 = r.get(0)?;
                let kind =
                    AuthorKind::parse(&r.get::<_, String>(1)?).unwrap_or(AuthorKind::Unknown);
                let (tool, row_model): (Option<String>, Option<String>) = (r.get(2)?, r.get(3)?);
                let entry = kinds.entry(commit_id).or_insert(AuthorKind::Unknown);
                *entry = combine_kinds([*entry, kind]);
                if let Some(set) = &mut tool_commits {
                    let agent_ok = agent.is_none_or(|wanted| {
                        tool.as_deref()
                            .is_some_and(|tool| tool_matches(wanted, tool))
                    });
                    let model_ok = model.is_none_or(|wanted| {
                        row_model
                            .as_deref()
                            .is_some_and(|model| model_matches(wanted, model))
                    });
                    if agent_ok && model_ok {
                        set.insert(commit_id);
                    }
                }
            }
        }

        Ok(Filter {
            path,
            symbol_commits,
            persons,
            kind: author.and_then(|a| a.kind),
            tool_commits,
            kinds,
            mailmap,
            by_author: author.is_some(),
        })
    }

    /// The attribution kind of a commit: from its `contrib` rows, `unknown` without any.
    pub(crate) fn kind_of(&self, commit_id: i64) -> AuthorKind {
        self.kinds
            .get(&commit_id)
            .copied()
            .unwrap_or(AuthorKind::Unknown)
    }

    /// True when the commit carries any attribution signal.
    pub(crate) fn has_signal(&self, commit_id: i64) -> bool {
        self.kinds.contains_key(&commit_id)
    }

    /// The symbol part of the filter, which needs no further query.
    pub(crate) fn accepts_symbol(&self, row: &CommitRow) -> bool {
        self.symbol_commits
            .as_ref()
            .is_none_or(|set| set.contains(&row.id))
    }

    /// The author part of the filter.
    pub(crate) fn accepts_author(&self, row: &CommitRow) -> bool {
        self.persons
            .as_ref()
            .is_none_or(|set| set.contains(&(row.author_name.clone(), row.author_email.clone())))
            && self.kind.is_none_or(|kind| self.kind_of(row.id) == kind)
            && self
                .tool_commits
                .as_ref()
                .is_none_or(|set| set.contains(&row.id))
    }

    /// The path and symbol part: is the commit in scope at all, whoever wrote it?
    pub(crate) fn accepts_scope(&self, conn: &Connection, row: &CommitRow) -> Result<bool> {
        if !self.accepts_symbol(row) {
            return Ok(false);
        }
        // A wanted symbol already implies the path: its key was matched against it.
        match (&self.path, &self.symbol_commits) {
            (Some(spec), None) => Ok(!changes_of(conn, row.id, Some(spec))?.is_empty()),
            _ => Ok(true),
        }
    }

    pub(crate) fn accepts(&self, conn: &Connection, row: &CommitRow) -> Result<bool> {
        Ok(self.accepts_author(row) && self.accepts_scope(conn, row)?)
    }

    /// The scope of a commit met on a walk that is not along the first-parent chain.
    /// A merge is in scope, as in `git log -- <path>`, only when the path differs from
    /// every parent: a merge that took the path as one parent had it (TREESAME to that
    /// parent) is left out, and so is every merge without a path filter.
    pub(crate) fn accepts_scope_any_parent(
        &self,
        view: &RepoView,
        row: &CommitRow,
    ) -> Result<bool> {
        let parents = split_oids(&row.parents, row.oid.as_bytes().len()).unwrap_or_default();
        if parents.len() < 2 {
            return self.accepts_scope(&view.conn, row);
        }
        let Some(spec) = &self.path else {
            return Ok(false);
        };
        // The stored changes are against the first parent.
        if !self.accepts_symbol(row) || changes_of(&view.conn, row.id, Some(spec))?.is_empty() {
            return Ok(false);
        }
        for parent in &parents[1..] {
            let changes = match view.mirror.diff_commits(Some(parent), &row.oid) {
                Ok(changes) => changes,
                // A parent the mirror does not have: nothing to compare with.
                Err(Error::NotFound(_)) => return Ok(false),
                Err(e) => return Err(e),
            };
            if !changes.iter().any(|c| spec.matches(&c.path)) {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// [`Filter::accepts`] on a walk that is not along the first-parent chain.
    pub(crate) fn accepts_any_parent(&self, view: &RepoView, row: &CommitRow) -> Result<bool> {
        Ok(self.accepts_author(row) && self.accepts_scope_any_parent(view, row)?)
    }

    /// The commit's author after mailmap.
    pub(crate) fn person(&self, row: &CommitRow) -> (String, String) {
        self.mailmap.resolve(&row.author_name, &row.author_email)
    }
}

/// How a person is written as a group key: `Name <email>`.
pub(crate) fn person_key(name: &str, email: &str) -> String {
    format!("{name} <{email}>")
}

// ---------------------------------------------------------------------------
// Commits
// ---------------------------------------------------------------------------

fn file_status(status: &str) -> FileStatus {
    FileStatus::parse(status).unwrap_or(FileStatus::Modified)
}

/// The most entries of `Commit.files` a `detailed` commit carries: the first in path
/// order. `Commit` has no field that says a list was cut, so a list of exactly this
/// length may be a part of the whole (docs/ASSUMPTIONS.md).
pub const DETAIL_MAX_FILES: usize = 500;
/// The most entries of `Commit.symbols`, in path and then name order; see
/// [`DETAIL_MAX_FILES`].
pub const DETAIL_MAX_SYMBOLS: usize = 500;

/// Cuts the lists of a `detailed` commit to what a tool serves: at most
/// [`DETAIL_MAX_FILES`] files and [`DETAIL_MAX_SYMBOLS`] symbols, the first in the
/// order they are in. A tool calls this on each commit it is about to return, after
/// anything that counts over the whole lists (grouping by path) is done. A commit
/// whose list was cut says so with `cut: true` (contract rule 5).
pub fn bound_detail(commit: &mut Commit) {
    let mut cut = false;
    if let Some(files) = &mut commit.files {
        cut |= files.len() > DETAIL_MAX_FILES;
        files.truncate(DETAIL_MAX_FILES);
    }
    if let Some(symbols) = &mut commit.symbols {
        cut |= symbols.len() > DETAIL_MAX_SYMBOLS;
        symbols.truncate(DETAIL_MAX_SYMBOLS);
    }
    if cut {
        commit.cut = Some(true);
    }
}

/// Takes from a commit everything that `detailed` adds, leaving what `concise` gives:
/// where it is, its time and its subject.
pub fn without_detail(commit: &mut Commit) {
    commit.author = None;
    commit.parents = None;
    commit.body = None;
    commit.files = None;
    commit.symbols = None;
    commit.contrib = None;
}

/// A `commits` row as tools return it.
pub(crate) fn to_commit(view: &RepoView, row: &CommitRow, detailed: bool) -> Result<Commit> {
    let mut commit = Commit {
        loc: CommitLoc {
            repo: view.repo_id.clone(),
            commit: row.oid,
        },
        time: format_rfc3339(row.commit_time),
        subject: row.subject.clone(),
        author: None,
        parents: None,
        body: None,
        files: None,
        symbols: None,
        contrib: None,
        cut: None,
    };
    if !detailed {
        return Ok(commit);
    }
    let conn = &view.conn;
    commit.author = Some(Person {
        name: row.author_name.clone(),
        email: row.author_email.clone(),
    });
    commit.parents = Some(split_oids(&row.parents, row.oid.as_bytes().len()).unwrap_or_default());
    // The body stays in git (shard-v1.sql, `commits.subject`).
    commit.body = Some(view.mirror.commit(&row.oid)?.body().to_string());
    commit.files = Some(
        changes_of(conn, row.id, None)?
            .into_iter()
            .map(|c| FileChange {
                path: c.path,
                status: file_status(&c.status),
                added: c.added.map(|n| n.max(0) as u64),
                deleted: c.deleted.map(|n| n.max(0) as u64),
            })
            .collect(),
    );
    let symbols: Vec<SymbolTouch> = conn
        .prepare_cached(
            "SELECT k.path, k.qname, t.touch FROM sym_touch t JOIN symkey k ON k.id = t.key_id
             WHERE t.commit_id = ?1 ORDER BY k.path, k.qname, k.kind",
        )?
        .query_map([row.id], |r| {
            Ok(SymbolTouch {
                path: r.get(0)?,
                symbol: r.get(1)?,
                touch: Touch::parse(&r.get::<_, String>(2)?).unwrap_or(Touch::Modified),
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    // The indexer always looks for symbols, so an empty list means none was touched.
    commit.symbols = Some(symbols);
    commit.contrib = Some(
        conn.prepare_cached(
            "SELECT kind, name, tool, model, signal, tier FROM contrib
             WHERE commit_id = ?1 ORDER BY ord",
        )?
        .query_map([row.id], |r| {
            Ok(Contrib {
                kind: AuthorKind::parse(&r.get::<_, String>(0)?).unwrap_or(AuthorKind::Unknown),
                name: r.get(1)?,
                tool: r.get(2)?,
                model: r.get(3)?,
                signal: r.get(4)?,
                tier: r.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?,
    );
    Ok(commit)
}

/// See [`crate::history::commit`].
pub(crate) fn commit(view: &RepoView, oid: &Oid, detailed: bool) -> Result<Commit> {
    if let Some(row) = row_by_oid(&view.conn, oid)? {
        return to_commit(view, &row, detailed);
    }
    // No row: built from git alone, without what only the index knows.
    let info = view.mirror.commit(oid)?;
    let mut commit = Commit {
        loc: CommitLoc {
            repo: view.repo_id.clone(),
            commit: *oid,
        },
        time: format_rfc3339(info.committer.time),
        subject: info.subject().to_string(),
        author: None,
        parents: None,
        body: None,
        files: None,
        symbols: None,
        contrib: None,
        cut: None,
    };
    if detailed {
        commit.author = Some(Person {
            name: info.author.name.clone(),
            email: info.author.email.clone(),
        });
        commit.parents = Some(info.parents.clone());
        commit.body = Some(info.body().to_string());
        let mut contents = Contents::new(&view.mirror, max_text_bytes(&view.conn)?);
        let mut files = Vec::new();
        for change in view.mirror.changes(oid)? {
            let delta = contents.delta(&change, None)?;
            files.push(FileChange {
                status: file_status(change.status.as_str()),
                path: change.path,
                added: delta.added,
                deleted: delta.deleted,
            });
        }
        commit.files = Some(files);
    }
    Ok(commit)
}

/// See [`crate::history::log`].
pub(crate) fn log(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
    after: Option<&Oid>,
) -> Result<Vec<Commit>> {
    let filter = Filter::build(
        view,
        head,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        false,
    )?;
    let mut out = Vec::new();
    if query.limit == 0 {
        return Ok(out);
    }
    walk(view, head, &Range::of_log(query).after(after), &mut |row| {
        let accepted = match query.first_parent {
            true => filter.accepts(&view.conn, row)?,
            false => filter.accepts_any_parent(view, row)?,
        };
        if accepted {
            out.push(to_commit(view, row, query.detailed)?);
        }
        Ok(out.len() < query.limit)
    })?;
    Ok(out)
}

/// See [`crate::history::signals`].
pub(crate) fn signals(view: &RepoView, head: &Head, query: &HistoryQuery) -> Result<Signals> {
    let filter = Filter::build(
        view,
        head,
        query.path.as_deref(),
        query.symbol.as_deref(),
        // Validated like the call it belongs to; the counts themselves ignore it.
        query.author.as_ref(),
        true,
    )?;
    let mut signals = Signals {
        commits: 0,
        with_signal: 0,
    };
    walk(view, head, &Range::of_log(query), &mut |row| {
        let in_scope = match query.first_parent {
            true => filter.accepts_scope(&view.conn, row)?,
            false => filter.accepts_scope_any_parent(view, row)?,
        };
        if in_scope {
            signals.commits += 1;
            signals.with_signal += u64::from(filter.has_signal(row.id));
        }
        Ok(true)
    })?;
    Ok(signals)
}

// ---------------------------------------------------------------------------
// Activity and churn
// ---------------------------------------------------------------------------

#[derive(Default)]
struct Tally {
    commits: u64,
    added: u64,
    deleted: u64,
    authors: BTreeSet<String>,
}

/// See [`crate::history::activity`].
pub(crate) fn activity(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityGroup>, Option<Signals>)> {
    let (tallies, signals) = activity_tallies(view, head, query)?;
    let mut out: Vec<ActivityGroup> = tallies
        .into_iter()
        .map(|tally| ActivityGroup {
            key: tally.key,
            commits: tally.commits,
            added: tally.added,
            deleted: tally.deleted,
            authors: tally.authors.len() as u64,
        })
        .collect();
    // Count descending, then key ascending (CONTRACT 3.2). The tallies came in key order.
    out.sort_by(|a, b| b.commits.cmp(&a.commits).then_with(|| a.key.cmp(&b.key)));
    out.truncate(query.limit);
    Ok((out, signals))
}

/// See [`crate::history::activity_tallies`].
pub(crate) fn activity_tallies(
    view: &RepoView,
    head: &Head,
    query: &HistoryQuery,
) -> Result<(Vec<ActivityTally>, Option<Signals>)> {
    let group_by = match query.group_by.as_deref() {
        Some(g @ ("repo" | "path" | "author" | "month" | "kind")) => g,
        Some(other) => {
            return Err(Error::invalid(
                "group_by",
                format!("{other:?} is not one of repo, path, author, month, kind"),
            ));
        }
        None => {
            return Err(Error::invalid(
                "group_by",
                "activity needs group_by: repo, path, author, month or kind",
            ));
        }
    };
    let filter = Filter::build(
        view,
        head,
        query.path.as_deref(),
        query.symbol.as_deref(),
        query.author.as_ref(),
        true,
    )?;
    let conn = &view.conn;
    let mut groups: BTreeMap<String, Tally> = BTreeMap::new();
    let mut signals = Signals {
        commits: 0,
        with_signal: 0,
    };
    walk(view, head, &Range::of(query), &mut |row| {
        if !filter.accepts_symbol(row) {
            return Ok(true);
        }
        let changes = changes_of(conn, row.id, filter.path.as_ref())?;
        if filter.path.is_some() && changes.is_empty() {
            return Ok(true);
        }
        signals.commits += 1;
        signals.with_signal += u64::from(filter.has_signal(row.id));
        if !filter.accepts_author(row) {
            return Ok(true);
        }
        let (name, email) = filter.person(row);
        let author = email.to_lowercase();
        let lines = |c: &crate::history::query::ChangeRow| {
            (
                c.added.unwrap_or(0).max(0) as u64,
                c.deleted.unwrap_or(0).max(0) as u64,
            )
        };
        if group_by == "path" {
            for change in &changes {
                let tally = groups.entry(change.path.clone()).or_default();
                let (added, deleted) = lines(change);
                tally.commits += 1;
                tally.added += added;
                tally.deleted += deleted;
                tally.authors.insert(author.clone());
            }
            return Ok(true);
        }
        let key = match group_by {
            "repo" => view.repo_id.clone(),
            "author" => person_key(&name, &email),
            "month" => {
                let date = NoteDate::from_unix(row.commit_time);
                format!("{:04}-{:02}", date.year, date.month.unwrap_or(1))
            }
            _ => filter.kind_of(row.id).as_str().to_string(),
        };
        let tally = groups.entry(key).or_default();
        tally.commits += 1;
        for change in &changes {
            let (added, deleted) = lines(change);
            tally.added += added;
            tally.deleted += deleted;
        }
        tally.authors.insert(author);
        Ok(true)
    })?;

    // The map gives key order.
    let out: Vec<ActivityTally> = groups
        .into_iter()
        .map(|(key, tally)| ActivityTally {
            key,
            commits: tally.commits,
            added: tally.added,
            deleted: tally.deleted,
            authors: tally.authors,
        })
        .collect();
    let signals = (filter.by_author || group_by == "kind").then_some(signals);
    Ok((out, signals))
}

/// See [`crate::history::churn`].
pub(crate) fn churn(view: &RepoView, head: &Head, path: Option<&str>) -> Result<Churn> {
    let conn = &view.conn;
    let head_time = commit_time(view, &head.commit)?;
    let spec = path.map(PathSpec::new);
    let mailmap = load_mailmap(&view.mirror, &head.commit)?;
    let mut stmt = conn.prepare(&format!(
        "SELECT {ROW_COLUMNS} FROM chain ch JOIN commits c ON c.id = ch.commit_id
         WHERE ch.ref_id = ?1 AND c.commit_time >= ?2 AND c.commit_time <= ?3"
    ))?;
    // The first second inside the window. The head commit's time is whatever its
    // repository wrote, down to i64::MIN: saturate, so the head stays in its own window.
    let window_start = head_time.saturating_sub(i64::from(CHURN_DAYS) * 86_400 - 1);
    let mut rows = stmt.query((head.ref_id, window_start, head_time))?;
    let mut commits = 0;
    let mut authors: BTreeSet<String> = BTreeSet::new();
    while let Some(r) = rows.next()? {
        let row = read_row(r)?;
        if let Some(spec) = &spec
            && changes_of(conn, row.id, Some(spec))?.is_empty()
        {
            continue;
        }
        commits += 1;
        authors.insert(
            mailmap
                .resolve(&row.author_name, &row.author_email)
                .1
                .to_lowercase(),
        );
    }
    Ok(Churn {
        days: CHURN_DAYS,
        commits,
        authors: authors.len() as u64,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::store::testkit::TestRoot;
    use crate::store::{SyncOptions, sync_all};

    const ID: &str = "example.test/acme/tallies";

    /// The tallies are the groups of [`activity`] with the authors named: the same keys
    /// and counts, in key order, with no limit applied.
    #[test]
    fn activity_tallies_name_the_authors_activity_counts() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("up"));
        repo.write("src/a.txt", "1\n2\n");
        repo.commit("Add a");
        repo.write("src/a.txt", "1\n2\n3\n");
        repo.write("docs/d.md", "d\n");
        repo.commit_as("Edit a, add d", "Grace Fixture", "Grace@Example.test");
        repo.write("src/a.txt", "1\n3\n");
        repo.commit("Assisted\n\nAssisted-by: codex:gpt-5");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head().clone();
        let query = |group_by: &str, limit: usize| HistoryQuery {
            group_by: Some(group_by.into()),
            first_parent: true,
            limit,
            ..Default::default()
        };

        let (tallies, signals) = activity_tallies(&view, &head, &query("path", 1)).unwrap();
        assert_eq!(signals, None);
        let seen: Vec<(&str, u64, u64, u64, Vec<&str>)> = tallies
            .iter()
            .map(|t| {
                (
                    t.key.as_str(),
                    t.commits,
                    t.added,
                    t.deleted,
                    t.authors.iter().map(String::as_str).collect(),
                )
            })
            .collect();
        assert_eq!(
            seen,
            [
                ("docs/d.md", 1, 1, 0, vec!["grace@example.test"]),
                (
                    "src/a.txt",
                    3,
                    3,
                    1,
                    vec!["ada@example.test", "grace@example.test"]
                ),
            ],
            "key order, emails lowercased, and the limit of 1 is not applied"
        );

        // `activity` is the same groups, counted, ordered and cut.
        for group_by in ["repo", "path", "author", "month", "kind"] {
            let (tallies, tally_signals) =
                activity_tallies(&view, &head, &query(group_by, 0)).unwrap();
            let (groups, signals) = activity(&view, &head, &query(group_by, 100)).unwrap();
            assert_eq!(tally_signals, signals, "{group_by}");
            assert_eq!(signals.is_some(), group_by == "kind");
            let mut counted: Vec<ActivityGroup> = tallies
                .into_iter()
                .map(|t| ActivityGroup {
                    key: t.key,
                    commits: t.commits,
                    added: t.added,
                    deleted: t.deleted,
                    authors: t.authors.len() as u64,
                })
                .collect();
            counted.sort_by(|a, b| b.commits.cmp(&a.commits).then_with(|| a.key.cmp(&b.key)));
            assert_eq!(counted, groups, "{group_by}");
        }
        let (kinds, signals) = activity_tallies(&view, &head, &query("kind", 0)).unwrap();
        assert_eq!(
            kinds
                .iter()
                .map(|t| (t.key.as_str(), t.commits))
                .collect::<Vec<_>>(),
            [("ai", 1), ("unknown", 2)]
        );
        assert_eq!(
            signals,
            Some(Signals {
                commits: 3,
                with_signal: 1
            })
        );
        let missing = HistoryQuery::default();
        assert_eq!(
            activity_tallies(&view, &head, &missing).unwrap_err().code(),
            "invalid_argument"
        );
    }
}
