//! `history`: the commit log for a path, symbol or range; blame for a line span;
//! pickaxe; activity counts.
//!
//! The answers come from [`crate::history`], one repository at a time. This file
//! decides which repositories a call is about, resolves `since` and `until` in each,
//! puts the per-repository answers into one list, pages it and issues the cursor.
//! Guesses made where the contract is silent are in `docs/ASSUMPTIONS.md`, under
//! "The `history` tool".
//!
//! # What `run` returns
//!
//! [`HistoryResult`]: `resolved`, `more`, `cursor`, and by `op`:
//!
//! | `op` | Field | Order |
//! |---|---|---|
//! | `log`, `pickaxe` | `commits` ([`Commit`]) | repository id ascending; inside a repository head first along the first-parent chain, or with `first_parent: false` committer time descending, then commit id ascending |
//! | `blame` | `blame` ([`BlameSpan`]) | line order |
//! | `activity` | `groups` ([`ActivityGroup`]) | commits descending, then key ascending |
//!
//! The list of the chosen `op` is always present, empty when nothing matched. `author`,
//! `parents`, `body`, `files`, `symbols` and `contrib` of a commit only at `detailed`.
//!
//! - `resolved` has one entry per `since`, `until` and `ref` given and repository, on
//!   every page. A date that no commit of a repository satisfies has no entry there: as
//!   `since` it means "from the beginning"; as `until` it leaves that repository without
//!   commits (`blame`, which needs a revision to read, answers `not_found`). A `since`
//!   or `until` given as a commit id or a ref name belongs to the repositories that
//!   have it; the others have no commits in range and no entry.
//! - A repository that does not track `ref` is `not_found` when `repo` names it
//!   outright, and is left out when a glob or the default selected it; the `ref` entries
//!   of `resolved` are the repositories that answered.
//! - `signals` ([`Signals`]) is set when `author` was given, or `group_by` is `kind`:
//!   the commits in range that pass the path and symbol filters, before the author
//!   filter, and how many of those carry any attribution signal. Summed over the
//!   repositories, and the same on every page.
//! - A group key of `activity` is the repository id (`repo`), `<repository id>/<path>`
//!   (`path`), `Name <email>` after mailmap (`author`), `YYYY-MM` (`month`) or the
//!   attribution kind (`kind`). Groups with the same key in several repositories are
//!   one group; its `authors` counts distinct emails across them.
//!
//! # Paging
//!
//! `limit` and `cursor` apply to every `op`. A cursor of `log` and `pickaxe` names the
//! repository and the commit to go on from, so a later page costs what the first one
//! did; `blame` and `activity` compute their whole list again and skip what was served.
//! A cursor expires when the indexed head of a selected repository moves
//! (`cursor_expired`).
//!
//! `pickaxe` reads file contents from git and stops after a fixed amount of work
//! ([`history::SCAN_MAX_CHANGES`], [`history::SCAN_MAX_BYTES`]) per repository. The
//! response type has no `truncated` field, so a scan that was cut is reported as
//! `more: true` with a cursor that continues it, on a page that may hold fewer commits
//! than `limit`, or none. When a scan cannot get any further, because one commit alone
//! is over the cap, the answer is `not_indexed`, never a list that only looks complete.
//!
//! # Already checked before `run`
//!
//! By the schema: `op` is `log`, `blame`, `pickaxe` or `activity`; `repo` is a non-empty
//! list of non-empty strings without repeats; `ref`, `path`, `symbol`, `query`, `since`,
//! `until` and `cursor` are non-empty strings; `lines` is two integers of at least 1;
//! `mode` is `literal` or `regex` (default `literal`); `first_parent` is a boolean
//! (no schema default: `false` for `log` and `pickaxe` given `path`, else `true`, set in
//! `Request::read`; with `false` the walk is every non-merge commit, and `log` given
//! `path` also lists a merge whose path differs from every parent, as
//! `git log -- <path>` does, while `pickaxe`, like `git log -S`, lists no merge); `author` is an object with at least one known field
//! (`call.author_filter()`); `group_by` is `repo`, `path`, `author`, `month` or `kind`;
//! `limit` is 1 to 200 (default 20); `verbosity` is set.
//!
//! By the rules ([`crate::mcp::rules`]):
//! - `symbol` is given only for `log`, and then `path` is given too;
//! - `lines` is given only for `blame`, with its first line at or before its last;
//! - `blame` has `repo` with exactly one id and no `*`, and `path`;
//! - `query` is given for `pickaxe` and only there; `mode` other than `literal` is given
//!   only for `pickaxe`;
//! - `group_by` is given for `activity` and only there.
//!
//! # Checked here
//!
//! | What | Answer |
//! |---|---|
//! | `since` or `author` with `blame`; `first_parent: false` with `blame` | `invalid_argument` on that field |
//! | `author.id` or `author.principal`, which describe note authors | `invalid_argument` on `author.id` or `author.principal` |
//! | a `regex` query that does not compile | `invalid_argument` on `query` |
//! | a `blame` path with `*` that is not a file | `invalid_argument` on `path` |
//! | a `blame` span that starts past the end of the file | `invalid_argument` on `lines` |
//! | a repository id that is not configured; a ref that a repository named outright, or every selected repository, does not track; a `since` or `until` that is no date and no commit or ref of any selected repository; a `blame` path that is not a file at the revision | `not_found` |
//! | a selected repository that is not indexed yet; a commit no tracked ref reaches; a scan that cannot go on | `not_indexed` |
//! | a cursor of another call, or text that is not a cursor | `invalid_argument` on `cursor` |
//! | a cursor issued before an indexed head moved | `cursor_expired` |

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Value, json};

use crate::error::{Error, Result};
use crate::history::{self, HistoryQuery, ScanFrom};
use crate::mcp::cursor::{CursorScope, HeadKey, Position};
use crate::mcp::support::{
    Bound, Call, ResolvedSet, WHEN_REF, WHEN_SINCE, WHEN_UNTIL, WhenArg, expand_repos, page,
    resolved_ref,
};
use crate::mcp::types::{
    ActivityGroup, AuthorFilter, BlameSpan, Commit, HistoryResult, Lines, Resolved, Signals,
};
use crate::mcp::{Ctx, ToolName};
use crate::store::{Head, RepoView, find_head};
use crate::text::{Pattern, SearchMode};
use crate::util::Oid;

/// How often a call starts over when an indexed head moves while it runs.
const ATTEMPTS: usize = 3;

/// Repository ids named in the message about repositories that are not indexed.
const NAMED_IN_MESSAGE: usize = 5;

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<HistoryResult> {
    let request = Request::read(call)?;
    for _ in 0..ATTEMPTS {
        if let Some(result) = attempt(ctx, call, &request)? {
            return Ok(result);
        }
    }
    Err(Error::not_indexed(
        "the index kept changing while the call ran; make the call again",
    ))
}

// ---------------------------------------------------------------------------
// The request
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Op {
    Log,
    Blame,
    Pickaxe,
    Activity,
}

/// The arguments of one call, read once.
#[derive(Clone, Debug)]
struct Request {
    op: Op,
    repos: Option<Vec<String>>,
    ref_name: Option<String>,
    path: Option<String>,
    symbol: Option<String>,
    lines: Option<Lines>,
    pattern: Option<Pattern>,
    since: Option<String>,
    until: Option<String>,
    first_parent: bool,
    author: Option<AuthorFilter>,
    group_by: Option<String>,
    limit: usize,
    detailed: bool,
}

impl Request {
    /// Reads the arguments and answers everything that can be answered without the
    /// index: arguments that do not apply to the `op`, an author filter no commit can
    /// match, a query that is not a regular expression.
    fn read(call: &Call<'_>) -> Result<Request> {
        let op = match call.str("op") {
            Some("log") => Op::Log,
            Some("blame") => Op::Blame,
            Some("pickaxe") => Op::Pickaxe,
            Some("activity") => Op::Activity,
            other => {
                return Err(Error::invalid(
                    "op",
                    format!("{other:?} is not one of log, blame, pickaxe, activity"),
                ));
            }
        };
        // Default (decision 57): narrowed to a path, `log` and `pickaxe` answer "which
        // commit changed this", as `git log -- <path>` does, so they list the commits that
        // made the change rather than the merges that brought it in; `log` adds a merge
        // only where the path differs from every parent (the merge made that content).
        // Otherwise the first-parent chain.
        let first_parent = call
            .bool("first_parent")
            .unwrap_or(!(matches!(op, Op::Log | Op::Pickaxe) && call.was_given("path")));
        if op == Op::Blame {
            const WHY: &str = "does not apply to op blame, which reads one file at one revision";
            for key in ["since", "author"] {
                if call.was_given(key) {
                    return Err(Error::invalid(key, WHY));
                }
            }
            // Written out with its default it asks for nothing (`rules.rs` reads `mode`
            // the same way).
            if !first_parent {
                return Err(Error::invalid("first_parent", WHY));
            }
        }
        let author = call.author_filter()?;
        if let Some(field) = author.as_ref().and_then(history::author_filter_unsupported) {
            return Err(Error::invalid(
                field,
                "this describes the author of a note line; commits have author.person, \
                 author.kind, author.agent and author.model",
            ));
        }
        let pattern = match (op, call.str("query")) {
            (Op::Pickaxe, Some(query)) => {
                let pattern = Pattern {
                    query: query.to_string(),
                    mode: match call.str("mode") {
                        Some("regex") => SearchMode::Regex,
                        _ => SearchMode::Literal,
                    },
                    // `history` has no case argument; git's own pickaxe tells case apart.
                    case_sensitive: true,
                };
                // `invalid_argument` on `query` when it does not compile.
                pattern.regexes()?;
                Some(pattern)
            }
            (Op::Pickaxe, None) => {
                return Err(Error::invalid("query", "is required for op pickaxe"));
            }
            _ => None,
        };
        let group_by = call.string("group_by");
        if op == Op::Activity && group_by.is_none() {
            return Err(Error::invalid("group_by", "is required for op activity"));
        }
        Ok(Request {
            op,
            repos: call.strings("repo"),
            ref_name: call.string("ref"),
            path: call.string("path"),
            symbol: call.string("symbol"),
            lines: call.lines("lines"),
            pattern,
            since: call.string("since"),
            until: call.string("until"),
            first_parent,
            author,
            group_by,
            limit: call.limit(),
            detailed: call.detailed(),
        })
    }

    /// The query for one repository, asking for at most `limit` items.
    fn query(&self, plan: &Plan, limit: usize) -> HistoryQuery {
        HistoryQuery {
            path: self.path.clone(),
            symbol: self.symbol.clone(),
            lines: self.lines,
            pattern: self.pattern.clone(),
            since: plan.since,
            until: plan.until,
            first_parent: self.first_parent,
            author: self.author.clone(),
            group_by: self.group_by.clone(),
            limit,
            detailed: self.detailed,
        }
    }

    /// True when the response carries `signals`.
    fn wants_signals(&self) -> bool {
        self.author.is_some()
            || (self.op == Op::Activity && self.group_by.as_deref() == Some("kind"))
    }
}

// ---------------------------------------------------------------------------
// The plan: repositories, heads and bounds
// ---------------------------------------------------------------------------

/// What a call asks of one repository.
#[derive(Clone, Debug)]
struct Plan {
    repo: String,
    /// The indexed head of the ref the call is about.
    head: Head,
    /// Exclusive lower bound; `None` is the beginning.
    since: Option<Oid>,
    /// Inclusive upper bound; `None` is the indexed head.
    until: Option<Oid>,
    /// `until` is a date before the oldest commit: no commit is in range.
    nothing: bool,
}

/// One page of a list, before it is put into the response.
struct Paged<T> {
    items: Vec<T>,
    more: bool,
    cursor: Option<String>,
    signals: Option<Signals>,
}

/// Selects the repositories, finds the head of each and resolves `since` and `until`
/// there. Returns the plans in repository order and the `resolved` list.
///
/// A repository that does not track `ref` is `not_found` when the caller named it
/// outright and is left out otherwise, as in `search` and `symbol`; `resolved` lists
/// the repositories that answered for the ref. `since` and `until` are read by
/// [`WhenArg`], the same reader `search` uses.
fn plan(ctx: &mut Ctx, request: &Request) -> Result<(Vec<Plan>, Vec<Resolved>)> {
    let repos = expand_repos(&ctx.root.config, request.repos.as_deref())?;
    let selected = repos.len();
    let is_named = |id: &str| {
        request
            .repos
            .iter()
            .flatten()
            .any(|pattern| !pattern.contains('*') && crate::util::repo_glob_match(pattern, id))
    };
    let mut plans = Vec::with_capacity(selected);
    let mut resolved = ResolvedSet::new();
    let mut since = WhenArg::new(WHEN_SINCE, "since", request.since.as_deref());
    let mut until = WhenArg::new(WHEN_UNTIL, "until", request.until.as_deref());
    let mut unindexed: Vec<(String, Error)> = Vec::new();
    let mut indexed = 0usize;
    for repo in repos {
        let view = match ctx.views.repo(&ctx.root, &repo) {
            Ok(view) => view,
            Err(e @ Error::NotIndexed(_)) => {
                unindexed.push((repo, e));
                continue;
            }
            Err(e) => return Err(e),
        };
        indexed += 1;
        let head = match find_head(&view.heads, request.ref_name.as_deref()) {
            Some(head) => head.clone(),
            None if is_named(&repo) => {
                return Err(Error::not_found(format!(
                    "repository {repo} does not track ref {}",
                    request.ref_name.as_deref().unwrap_or("HEAD")
                )));
            }
            None => continue,
        };
        if let Some(input) = request.ref_name.as_deref() {
            resolved.add(WHEN_REF, resolved_ref(view, &head, input)?);
        }
        // Both are resolved before either is used, so that `resolved` lists both
        // whatever the other came to.
        let from = since.resolve(view, &head, &mut resolved)?;
        let to = until.resolve(view, &head, &mut resolved)?;
        // Blame needs a revision to read: a date before the oldest commit names none.
        if request.op == Op::Blame
            && to == Bound::Nothing
            && until.is_date()
            && let Some(input) = request.until.as_deref()
        {
            return Err(Error::not_found(format!(
                "no commit on {} of {repo} is as old as {}",
                head.ref_name,
                input.trim()
            )));
        }
        plans.push(Plan {
            repo,
            head,
            since: from.commit(),
            until: to.commit(),
            nothing: from == Bound::Nothing || to == Bound::Nothing,
        });
    }
    match unindexed.len() {
        0 => {}
        1 => return Err(unindexed.remove(0).1),
        count => {
            let named: Vec<&str> = unindexed
                .iter()
                .take(NAMED_IN_MESSAGE)
                .map(|(repo, _)| repo.as_str())
                .collect();
            let rest = match count - named.len() {
                0 => String::new(),
                rest => format!(" and {rest} more"),
            };
            return Err(Error::not_indexed(format!(
                "{count} of the {selected} selected repositories are not indexed yet: {}{rest}; \
                 status lists them, and repo can name the ones that are",
                named.join(", ")
            )));
        }
    }
    if let Some(wanted) = &request.ref_name
        && indexed > 0
        && plans.is_empty()
    {
        return Err(Error::not_found(format!(
            "no selected repository tracks ref {wanted}"
        )));
    }
    since.check()?;
    until.check()?;
    Ok((plans, resolved.into_vec()))
}

/// The view of a planned repository, or `None` when its head is no longer the planned
/// one: the indexer moved it while the call ran, and the call starts over.
fn open<'a>(ctx: &'a mut Ctx, plan: &Plan) -> Result<Option<&'a RepoView>> {
    let view = ctx.views.repo(&ctx.root, &plan.repo)?;
    let unmoved = view
        .heads
        .iter()
        .any(|head| head.ref_name == plan.head.ref_name && head.commit == plan.head.commit);
    Ok(unmoved.then_some(view))
}

/// One run of the call against the heads as they are now. `None` when a head moved
/// under it.
fn attempt(ctx: &mut Ctx, call: &Call<'_>, request: &Request) -> Result<Option<HistoryResult>> {
    let (plans, resolved) = plan(ctx, request)?;
    let heads: Vec<HeadKey> = plans
        .iter()
        .map(|plan| HeadKey::new(&plan.repo, &plan.head.ref_name, plan.head.commit))
        .collect();
    let scope = CursorScope::new(ToolName::History.name(), call.args, &heads);
    let position = call.cursor().map(|text| scope.decode(text)).transpose()?;

    let mut result = HistoryResult {
        resolved,
        ..HistoryResult::default()
    };
    match request.op {
        Op::Log | Op::Pickaxe => {
            let Some(paged) = commits(ctx, request, &plans, &scope, position.as_ref())? else {
                return Ok(None);
            };
            let mut items = paged.items;
            items.iter_mut().for_each(history::bound_detail);
            result.commits = Some(items);
            (result.more, result.cursor, result.signals) =
                (paged.more, paged.cursor, paged.signals);
        }
        Op::Blame => {
            let Some(paged) = blame(ctx, request, &plans, &scope, position.as_ref())? else {
                return Ok(None);
            };
            // The detail of a commit stands on the first span of the page that names
            // it. One commit often owns many spans of a file, and its detail on each of
            // them made a blame of 31 spans 20 MB.
            let mut spans = paged.items;
            let mut detailed_once: BTreeSet<Oid> = BTreeSet::new();
            for span in &mut spans {
                if detailed_once.insert(span.commit.loc.commit) {
                    history::bound_detail(&mut span.commit);
                } else {
                    history::without_detail(&mut span.commit);
                }
            }
            result.blame = Some(spans);
            (result.more, result.cursor) = (paged.more, paged.cursor);
        }
        Op::Activity => {
            let Some(paged) = activity(ctx, request, &plans, &scope, position.as_ref())? else {
                return Ok(None);
            };
            result.groups = Some(paged.items);
            (result.more, result.cursor, result.signals) =
                (paged.more, paged.cursor, paged.signals);
        }
    }
    Ok(Some(result))
}

// ---------------------------------------------------------------------------
// log and pickaxe
// ---------------------------------------------------------------------------

/// Where a list of commits goes on inside one repository.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Resume {
    /// At the first commit of the range.
    Start,
    /// After this commit, the last one served.
    After(Oid),
    /// At this commit, where a pickaxe scan was cut.
    From(Oid),
}

/// What a cursor of `log` and `pickaxe` holds.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Place {
    /// Index into the plans.
    index: usize,
    resume: Resume,
    /// `signals` as the first page computed it.
    signals: Option<Signals>,
    /// Commits served on the pages before.
    served: u64,
}

fn unreadable_cursor() -> Error {
    Error::invalid("cursor", "is not a cursor this server issued")
}

impl Place {
    fn start() -> Place {
        Place {
            index: 0,
            resume: Resume::Start,
            signals: None,
            served: 0,
        }
    }

    /// Reads the place out of a decoded cursor. The cursor already matched the call's
    /// arguments and heads, so a state that does not fit is not one this server wrote.
    fn read(plans: &[Plan], position: &Position) -> Result<Place> {
        let state = position.state.as_ref().ok_or_else(unreadable_cursor)?;
        let repo = state["r"].as_str().ok_or_else(unreadable_cursor)?;
        let index = plans
            .iter()
            .position(|plan| plan.repo == repo)
            .ok_or_else(unreadable_cursor)?;
        let commit = || {
            state["c"]
                .as_str()
                .and_then(Oid::from_hex)
                .ok_or_else(unreadable_cursor)
        };
        let resume = match state["k"].as_str() {
            Some("start") => Resume::Start,
            Some("after") => Resume::After(commit()?),
            Some("from") => Resume::From(commit()?),
            _ => return Err(unreadable_cursor()),
        };
        let signals = match &state["g"] {
            Value::Null => None,
            Value::Array(pair) if pair.len() == 2 => Some(Signals {
                commits: pair[0].as_u64().ok_or_else(unreadable_cursor)?,
                with_signal: pair[1].as_u64().ok_or_else(unreadable_cursor)?,
            }),
            _ => return Err(unreadable_cursor()),
        };
        Ok(Place {
            index,
            resume,
            signals,
            served: position.offset,
        })
    }

    fn write(&self, plans: &[Plan], scope: &CursorScope) -> String {
        let mut state = json!({ "r": plans[self.index].repo });
        match self.resume {
            Resume::Start => state["k"] = json!("start"),
            Resume::After(commit) => {
                state["k"] = json!("after");
                state["c"] = json!(commit.to_hex());
            }
            Resume::From(commit) => {
                state["k"] = json!("from");
                state["c"] = json!(commit.to_hex());
            }
        }
        if let Some(signals) = &self.signals {
            state["g"] = json!([signals.commits, signals.with_signal]);
        }
        scope.encode(&Position {
            offset: self.served,
            state: Some(state),
        })
    }
}

/// What one repository gave for one request of commits.
struct Batch {
    items: Vec<Commit>,
    /// The scan stopped at its cap on work before the end of the range.
    cut: bool,
    /// The commit a cut scan stopped at: where to go on from.
    cut_at: Option<Oid>,
}

impl Batch {
    fn whole(items: Vec<Commit>) -> Batch {
        Batch {
            items,
            cut: false,
            cut_at: None,
        }
    }

    fn scanned(scan: history::Scan<Commit>) -> Batch {
        Batch {
            items: scan.items,
            cut: scan.truncated,
            cut_at: scan.resume,
        }
    }
}

/// At most `limit` commits of one repository, from `resume` on.
fn fetch(
    view: &RepoView,
    plan: &Plan,
    request: &Request,
    resume: Resume,
    limit: usize,
) -> Result<Batch> {
    let query = request.query(plan, limit);
    let head = &plan.head;
    match (request.op, resume) {
        (Op::Log, Resume::Start) => history::log(view, head, &query).map(Batch::whole),
        (Op::Log, Resume::After(after)) => {
            history::log_after(view, head, &query, &after).map(Batch::whole)
        }
        (Op::Pickaxe, resume) => {
            let from = match resume {
                Resume::Start => ScanFrom::Start,
                Resume::After(after) => ScanFrom::After(after),
                Resume::From(at) => ScanFrom::At(at),
            };
            history::pickaxe_scan_from(view, head, &query, &from).map(Batch::scanned)
        }
        _ => Err(unreadable_cursor()),
    }
}

/// `signals` of a `log` or `pickaxe` call: summed over the repositories.
fn commit_signals(ctx: &mut Ctx, request: &Request, plans: &[Plan]) -> Result<Option<Signals>> {
    let mut total = Signals {
        commits: 0,
        with_signal: 0,
    };
    for plan in plans.iter().filter(|plan| !plan.nothing) {
        let Some(view) = open(ctx, plan)? else {
            return Ok(None);
        };
        let one = history::signals(view, &plan.head, &request.query(plan, 0))?;
        total.commits += one.commits;
        total.with_signal += one.with_signal;
    }
    Ok(Some(total))
}

fn stuck(plan: &Plan, at: Option<Oid>) -> Error {
    let place = match at {
        Some(at) => format!(" at commit {at}"),
        None => String::new(),
    };
    Error::not_indexed(format!(
        "the scan of changed lines in {} reached its limit on work{place} and cannot go on \
         from there; narrow it with path, since or until",
        plan.repo
    ))
}

/// One page of `log` or `pickaxe`: the repositories in id order, each in its own order.
fn commits(
    ctx: &mut Ctx,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged<Commit>>> {
    let mut place = match position {
        Some(position) => Place::read(plans, position)?,
        None => Place::start(),
    };
    if request.wants_signals() && place.signals.is_none() {
        match commit_signals(ctx, request, plans)? {
            Some(signals) => place.signals = Some(signals),
            None => return Ok(None),
        }
    }

    let mut out: Vec<Commit> = Vec::new();
    let mut more = false;
    while place.index < plans.len() {
        let plan = &plans[place.index];
        if plan.nothing {
            place.index += 1;
            place.resume = Resume::Start;
            continue;
        }
        let Some(view) = open(ctx, plan)? else {
            return Ok(None);
        };
        // One more than the page still needs: whether anything follows is then known
        // without a second question.
        let need = request.limit.saturating_sub(out.len());
        let mut batch = fetch(view, plan, request, place.resume, need.saturating_add(1))?;
        if batch.items.len() > need {
            batch.items.truncate(need);
            if let Some(last) = batch.items.last() {
                place.resume = Resume::After(last.loc.commit);
            }
            out.append(&mut batch.items);
            more = true;
            break;
        }
        let found = batch.items.len();
        let last = batch.items.last().map(|commit| commit.loc.commit);
        out.append(&mut batch.items);
        if !batch.cut {
            // This repository is done.
            place.index += 1;
            place.resume = Resume::Start;
            continue;
        }
        // The scan was cut. Where it started, when that is known: a scan that stops in
        // the commit it started at, with nothing found, would stop there again.
        let started_at = match place.resume {
            Resume::From(at) => Some(at),
            Resume::Start if request.first_parent => Some(plan.until.unwrap_or(plan.head.commit)),
            _ => None,
        };
        let next = match (batch.cut_at, last) {
            (Some(at), _) if found == 0 && started_at == Some(at) => None,
            (Some(at), _) => Some(Resume::From(at)),
            (None, Some(last)) => Some(Resume::After(last)),
            (None, None) => None,
        };
        match next {
            Some(next) => place.resume = next,
            // Nothing to hand out and nowhere to go on from. With commits of earlier
            // repositories on the page they are served first, and the next call says it.
            None if out.is_empty() => return Err(stuck(plan, batch.cut_at)),
            None => {}
        }
        more = true;
        break;
    }

    // A cursor is not signed, so its count can be anything; one this server wrote never
    // comes near the end of u64.
    place.served = place
        .served
        .checked_add(out.len() as u64)
        .ok_or_else(unreadable_cursor)?;
    let signals = place.signals.clone();
    let cursor = more.then(|| place.write(plans, scope));
    Ok(Some(Paged {
        items: out,
        more,
        cursor,
        signals,
    }))
}

// ---------------------------------------------------------------------------
// blame
// ---------------------------------------------------------------------------

/// Where a list that is computed whole on every page goes on.
fn offset_of(position: Option<&Position>) -> usize {
    position.map_or(0, |position| {
        usize::try_from(position.offset).unwrap_or(usize::MAX)
    })
}

fn offset_cursor(scope: &CursorScope, offset: usize, served: usize) -> String {
    scope.encode(&Position::at(offset.saturating_add(served) as u64))
}

/// One page of `blame`: the spans of one file in line order.
fn blame(
    ctx: &mut Ctx,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged<BlameSpan>>> {
    // The rules give `blame` exactly one repository id, and an id that is not
    // configured was `not_found` before this.
    let [plan] = plans else {
        return Err(Error::invalid(
            "repo",
            "op blame reads one file: give exactly one repository id, without '*'",
        ));
    };
    let path = request
        .path
        .as_deref()
        .ok_or_else(|| Error::invalid("path", "op blame needs the path of one file"))?;
    let Some(view) = open(ctx, plan)? else {
        return Ok(None);
    };
    let offset = offset_of(position);
    let wanted = offset.saturating_add(request.limit).saturating_add(1);
    let spans = match history::blame(view, &plan.head, &request.query(plan, wanted)) {
        Ok(spans) => spans,
        // A file may have `*` in its name, so the path is tried as it is first.
        Err(Error::NotFound(message)) if path.contains('*') => {
            return Err(Error::invalid(
                "path",
                format!("op blame reads one file; give its path, not a glob ({message})"),
            ));
        }
        Err(e) => return Err(e),
    };
    let (items, more) = page(spans, offset, request.limit);
    let cursor = more.then(|| offset_cursor(scope, offset, items.len()));
    Ok(Some(Paged {
        items,
        more,
        cursor,
        signals: None,
    }))
}

// ---------------------------------------------------------------------------
// activity
// ---------------------------------------------------------------------------

#[derive(Default)]
struct Merged {
    commits: u64,
    added: u64,
    deleted: u64,
    authors: BTreeSet<String>,
}

/// One page of `activity`: the groups of every repository, merged by key.
fn activity(
    ctx: &mut Ctx,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged<ActivityGroup>>> {
    let by_path = request.group_by.as_deref() == Some("path");
    let mut merged: BTreeMap<String, Merged> = BTreeMap::new();
    let mut signals = Signals {
        commits: 0,
        with_signal: 0,
    };
    for plan in plans.iter().filter(|plan| !plan.nothing) {
        let Some(view) = open(ctx, plan)? else {
            return Ok(None);
        };
        let (tallies, counted) =
            history::activity_tallies(view, &plan.head, &request.query(plan, 0))?;
        if let Some(counted) = counted {
            signals.commits += counted.commits;
            signals.with_signal += counted.with_signal;
        }
        for tally in tallies {
            // A path means nothing without its repository.
            let key = match by_path {
                true => format!("{}/{}", plan.repo, tally.key),
                false => tally.key,
            };
            let group = merged.entry(key).or_default();
            group.commits += tally.commits;
            group.added += tally.added;
            group.deleted += tally.deleted;
            group.authors.extend(tally.authors);
        }
    }
    let mut groups: Vec<ActivityGroup> = merged
        .into_iter()
        .map(|(key, group)| ActivityGroup {
            key,
            commits: group.commits,
            added: group.added,
            deleted: group.deleted,
            authors: group.authors.len() as u64,
        })
        .collect();
    // Count descending, then key ascending (CONTRACT 3.2). The map gave key order.
    groups.sort_by(|a, b| b.commits.cmp(&a.commits).then_with(|| a.key.cmp(&b.key)));

    let offset = offset_of(position);
    let (items, more) = page(groups, offset, request.limit);
    let cursor = more.then(|| offset_cursor(scope, offset, items.len()));
    Ok(Some(Paged {
        items,
        more,
        cursor,
        signals: request.wants_signals().then_some(signals),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::store::testkit::TestRoot;
    use crate::store::{SyncOptions, sync_all};
    use serde_json::Map;

    const ID: &str = "example.test/acme/payments";

    fn oid(byte: u8) -> Oid {
        Oid::from_bytes(&[byte; 20]).unwrap()
    }

    fn planned(repo: &str, byte: u8) -> Plan {
        Plan {
            repo: repo.to_string(),
            head: Head {
                ref_id: 1,
                ref_name: "refs/heads/main".to_string(),
                commit: oid(byte),
                indexed_at: 0,
            },
            since: None,
            until: None,
            nothing: false,
        }
    }

    #[test]
    fn a_place_survives_its_cursor() {
        let plans = [planned("a.test/x/one", 1), planned("a.test/x/two", 2)];
        let scope = CursorScope::new("history", &Map::new(), &[]);
        let places = [
            Place {
                index: 1,
                resume: Resume::Start,
                signals: None,
                served: 0,
            },
            Place {
                index: 0,
                resume: Resume::After(oid(7)),
                signals: Some(Signals {
                    commits: 12,
                    with_signal: 3,
                }),
                served: 40,
            },
            Place {
                index: 1,
                resume: Resume::From(oid(9)),
                signals: Some(Signals {
                    commits: 0,
                    with_signal: 0,
                }),
                served: u64::MAX,
            },
        ];
        for place in places {
            let cursor = place.write(&plans, &scope);
            assert!(cursor.len() < 320, "a cursor stays short: {}", cursor.len());
            let position = scope.decode(&cursor).unwrap();
            assert_eq!(Place::read(&plans, &position).unwrap(), place);
        }
    }

    #[test]
    fn a_state_this_file_did_not_write_is_not_a_cursor() {
        let plans = [planned("a.test/x/one", 1)];
        let hex = oid(7).to_hex();
        let states = [
            None,
            Some(json!({})),
            Some(json!([])),
            Some(json!({ "r": "a.test/x/other", "k": "start" })),
            Some(json!({ "r": "a.test/x/one" })),
            Some(json!({ "r": "a.test/x/one", "k": "sideways" })),
            Some(json!({ "r": "a.test/x/one", "k": "after" })),
            Some(json!({ "r": "a.test/x/one", "k": "from", "c": "xyz" })),
            Some(json!({ "r": "a.test/x/one", "k": "after", "c": 7 })),
            Some(json!({ "r": 1, "k": "start" })),
            Some(json!({ "r": "a.test/x/one", "k": "start", "g": [1] })),
            Some(json!({ "r": "a.test/x/one", "k": "start", "g": [1, -2] })),
            Some(json!({ "r": "a.test/x/one", "k": "start", "g": "1,2" })),
        ];
        for state in states {
            let position = Position {
                offset: 0,
                state: state.clone(),
            };
            let e = Place::read(&plans, &position).unwrap_err();
            assert_eq!(e.code(), "invalid_argument", "{state:?}");
            assert_eq!(e.to_json()["error"]["field"], "cursor", "{state:?}");
        }
        let good = Position {
            offset: 3,
            state: Some(json!({ "r": "a.test/x/one", "k": "after", "c": hex, "g": [5, 1] })),
        };
        let place = Place::read(&plans, &good).unwrap();
        assert_eq!(place.resume, Resume::After(oid(7)));
        assert_eq!(place.served, 3);
        // `signals` goes with an author filter, and with grouping by kind.
        let bare = |op| Request {
            op,
            repos: None,
            ref_name: None,
            path: None,
            symbol: None,
            lines: None,
            pattern: None,
            since: None,
            until: None,
            first_parent: true,
            author: None,
            group_by: None,
            limit: 20,
            detailed: false,
        };
        assert!(!bare(Op::Log).wants_signals());
        let kinds = Request {
            group_by: Some("kind".into()),
            ..bare(Op::Activity)
        };
        assert!(kinds.wants_signals());
        let filtered = Request {
            author: Some(AuthorFilter::default()),
            ..bare(Op::Pickaxe)
        };
        assert!(filtered.wants_signals());
    }

    /// The indexer writes through its own connections while a call runs. A call that
    /// planned against one head and then finds another does not mix the two: `open`
    /// reports it, and `run` starts over.
    #[test]
    fn a_head_that_moves_under_a_call_is_noticed() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        let first = repo.commit("One");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let sync = || {
            let lease = t.lease();
            assert!(
                sync_all(&t.root, &lease, &SyncOptions::default())
                    .unwrap()
                    .ok()
            );
        };
        sync();
        let mut ctx = crate::store::testkit::open(t.root.clone(), None, false).unwrap();
        let args = json!({ "op": "log", "limit": 20, "first_parent": true, "mode": "literal",
                           "verbosity": "concise" });
        let args = args.as_object().unwrap();
        let call = Call {
            tool: ToolName::History,
            args,
            given: args,
            verbosity: crate::mcp::types::Verbosity::Concise,
        };
        let request = Request::read(&call).unwrap();

        let (plans, resolved) = plan(&mut ctx, &request).unwrap();
        assert!(resolved.is_empty());
        assert_eq!(plans.len(), 1);
        assert_eq!(plans[0].head.commit, first);
        assert!(open(&mut ctx, &plans[0]).unwrap().is_some());

        repo.write("a.txt", "two\n");
        let second = repo.commit("Two");
        sync();
        assert!(
            open(&mut ctx, &plans[0]).unwrap().is_none(),
            "the plan was made at another head"
        );
        // Planned again, the call answers at the new head.
        let answer = run(&mut ctx, &call).unwrap();
        let commits: Vec<Oid> = answer
            .commits
            .unwrap()
            .iter()
            .map(|c| c.loc.commit)
            .collect();
        assert_eq!(commits, [second, first]);
    }
}
