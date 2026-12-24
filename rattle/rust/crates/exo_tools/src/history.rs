//! The `history` tool: the commit log for a path, symbol or range; blame for a line
//! span; pickaxe; activity counts. The reference's `src/mcp/tools/history.rs`.
//!
//! The answers come from `exo_history`, one repository at a time. This file decides
//! which repositories a call is about, resolves `since` and `until` in each, puts the
//! per-repository answers into one list, pages it and issues the cursor.
//!
//! | `op` | Member | Order |
//! |---|---|---|
//! | `log`, `pickaxe` | `commits` | repository id ascending; inside a repository head first along the first-parent chain, or with `first_parent: false` committer time descending, then commit id ascending |
//! | `blame` | `blame` | line order |
//! | `activity` | `groups` | commits descending, then key ascending |
//!
//! A cursor of `log` and `pickaxe` names the repository and the commit to go on from
//! (`{"r","k","c"}`, and `"g"` for the signals counted on the first page); `blame` and
//! `activity` compute their whole list again and skip what was served.

use std::collections::{BTreeMap, BTreeSet};

use exo_git::Oid;
use exo_history::pickaxe::{LineMatch, Needles, Scan, ScanFrom};
use exo_history::query::{AuthorFilter, Commit, HistoryQuery, Signals, View};
use exo_history::when::format_rfc3339;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolError;
use exo_search::Matcher;
use exo_text::plan::{Pattern, SearchMode};

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::err::{self, Result, invalid, not_found, not_indexed};
use crate::out;
use crate::store::{RepoView, find_head};
use crate::support::{
    Bound, ResolvedSet, WHEN_REF, WHEN_SINCE, WHEN_UNTIL, WhenArg, expand_repos, page, resolved_ref,
};

/// How often a call starts over when an indexed head moves while it runs.
const ATTEMPTS: usize = 3;

/// Repository ids named in the message about repositories that are not indexed.
const NAMED_IN_MESSAGE: usize = 5;

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let request = Request::read(call)?;
    for _ in 0..ATTEMPTS {
        if let Some(result) = attempt(ctx, call, &request)? {
            return Ok(result);
        }
    }
    Err(not_indexed(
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

/// The pattern of a pickaxe: a literal, or a regular expression run line by line.
#[derive(Clone, Debug)]
enum Lines {
    Literal(Needles),
    Regex(Matcher),
}

impl LineMatch for Lines {
    fn parts(&self) -> usize {
        match self {
            Lines::Literal(needles) => needles.parts(),
            Lines::Regex(_) => 1,
        }
    }

    fn matches(&self, part: usize, text: &str) -> bool {
        match self {
            Lines::Literal(needles) => needles.matches(part, text),
            Lines::Regex(matcher) => part == 0 && matcher.terms_matching(text) > 0,
        }
    }

    fn whole_text_first(&self) -> bool {
        match self {
            Lines::Literal(_) => true,
            Lines::Regex(_) => false,
        }
    }
}

/// The arguments of one call, read once.
#[derive(Clone, Debug)]
struct Request {
    op: Op,
    repos: Option<Vec<String>>,
    ref_name: Option<String>,
    path: Option<String>,
    symbol: Option<String>,
    lines: Option<[u32; 2]>,
    pattern: Option<Lines>,
    since: Option<String>,
    until: Option<String>,
    first_parent: bool,
    author: Option<AuthorFilter>,
    group_by: Option<String>,
    limit: usize,
    detailed: bool,
}

fn opt_string(map: &Map, key: &str) -> Option<String> {
    match map.get(key) {
        Some(Value::String(text)) => Some(text.clone()),
        _ => None,
    }
}

/// The `author` argument. The schema already checked its shape.
fn author_filter(call: &Call<'_>) -> Result<Option<AuthorFilter>> {
    let map = match call.object("author") {
        Some(map) => map,
        None => return Ok(None),
    };
    let kind = match map.get("kind") {
        Some(Value::String(text)) => match exo_history::contrib::AuthorKind::parse(text) {
            Some(kind) => Some(kind),
            None => {
                return Err(invalid(
                    "author",
                    &format!(
                        "unknown variant `{text}`, expected one of `human`, `ai`, `mixed`, `unknown`"
                    ),
                ));
            }
        },
        _ => None,
    };
    Ok(Some(AuthorFilter {
        person: opt_string(map, "person"),
        kind,
        agent: opt_string(map, "agent"),
        model: opt_string(map, "model"),
        id: opt_string(map, "id"),
        principal: opt_string(map, "principal"),
    }))
}

fn owned(text: Option<&str>) -> Option<String> {
    match text {
        Some(text) => Some(text.to_string()),
        None => None,
    }
}

impl Request {
    fn read(call: &Call<'_>) -> Result<Request> {
        let op = match call.str("op") {
            Some("log") => Op::Log,
            Some("blame") => Op::Blame,
            Some("pickaxe") => Op::Pickaxe,
            Some("activity") => Op::Activity,
            other => {
                return Err(invalid(
                    "op",
                    &format!("{other:?} is not one of log, blame, pickaxe, activity"),
                ));
            }
        };
        let scans_paths = (op == Op::Log || op == Op::Pickaxe) && call.was_given("path");
        let first_parent = match call.bool("first_parent") {
            Some(given) => given,
            None => !scans_paths,
        };
        if op == Op::Blame {
            const WHY: &str = "does not apply to op blame, which reads one file at one revision";
            for key in ["since", "author"] {
                if call.was_given(key) {
                    return Err(invalid(key, WHY));
                }
            }
            if !first_parent {
                return Err(invalid("first_parent", WHY));
            }
        }
        let author = author_filter(call)?;
        if let Some(filter) = &author {
            if let Some(field) = exo_history::query::author_filter_unsupported(filter) {
                return Err(invalid(
                    field,
                    "this describes the author of a note line; commits have author.person, author.kind, author.agent and author.model",
                ));
            }
        }
        let pattern = if op == Op::Pickaxe {
            let query = match call.str("query") {
                Some(query) => query,
                None => return Err(invalid("query", "is required for op pickaxe")),
            };
            let regex = call.str("mode") == Some("regex");
            let pattern = Pattern {
                query: query.to_string(),
                mode: if regex {
                    SearchMode::Regex
                } else {
                    SearchMode::Literal
                },
                case_sensitive: true,
            };
            // Compiled for both modes: the length rule and its message are shared.
            let matcher = match Matcher::new(&pattern) {
                Ok(matcher) => matcher,
                Err(e) => return Err(err::search(&e)),
            };
            if regex {
                Some(Lines::Regex(matcher))
            } else {
                Some(Lines::Literal(Needles::new(&[query], false)))
            }
        } else {
            None
        };
        let group_by = owned(call.str("group_by"));
        if op == Op::Activity && group_by.is_none() {
            return Err(invalid("group_by", "is required for op activity"));
        }
        Ok(Request {
            op,
            repos: call.strings("repo"),
            ref_name: owned(call.str("ref")),
            path: owned(call.str("path")),
            symbol: owned(call.str("symbol")),
            lines: call.lines("lines"),
            pattern,
            since: owned(call.str("since")),
            until: owned(call.str("until")),
            first_parent,
            author,
            group_by,
            limit: call.limit(),
            detailed: call.detailed(),
        })
    }

    fn query(&self, plan: &Plan, limit: usize) -> HistoryQuery {
        HistoryQuery {
            path: self.path.clone(),
            symbol: self.symbol.clone(),
            lines: self.lines,
            since: plan.since,
            until: plan.until,
            first_parent: self.first_parent,
            author: self.author.clone(),
            group_by: self.group_by.clone(),
            limit,
            detailed: self.detailed,
        }
    }

    fn wants_signals(&self) -> bool {
        self.author.is_some()
            || (self.op == Op::Activity && self.group_by.as_deref() == Some("kind"))
    }
}

// ---------------------------------------------------------------------------
// The repositories of a call
// ---------------------------------------------------------------------------

/// One selected repository: the head the call reads, and its range.
#[derive(Clone, Debug)]
struct Plan {
    repo: String,
    ref_name: String,
    head: Oid,
    since: Option<Oid>,
    until: Option<Oid>,
    /// A bound selects nothing here.
    nothing: bool,
}

struct Paged {
    items: Vec<Value>,
    more: bool,
    cursor: Option<String>,
    signals: Option<Signals>,
}

fn is_named(patterns: Option<&[String]>, id: &str) -> bool {
    let patterns = match patterns {
        Some(patterns) => patterns,
        None => return false,
    };
    for pattern in patterns {
        if !pattern.contains('*') && exo_cli::status::repo_glob_match(pattern, id) {
            return true;
        }
    }
    false
}

fn plan(ctx: &mut Ctx<'_>, request: &Request) -> Result<(Vec<Plan>, ResolvedSet)> {
    let repos = expand_repos(ctx.config, request.repos.as_deref())?;
    let selected = repos.len();
    let mut plans: Vec<Plan> = Vec::with_capacity(selected);
    let mut resolved = ResolvedSet::new();
    let mut since = WhenArg::new(WHEN_SINCE, "since", request.since.as_deref());
    let mut until = WhenArg::new(WHEN_UNTIL, "until", request.until.as_deref());
    let mut unindexed: Vec<(String, ToolError)> = Vec::new();
    let mut indexed = 0usize;
    for repo in repos {
        let view = match ctx.views.repo(ctx.root_dir, ctx.config, &repo) {
            Ok(view) => view,
            Err(e) => {
                if e.code == "not_indexed" {
                    unindexed.push((repo, e));
                    continue;
                }
                return Err(e);
            }
        };
        indexed = indexed.saturating_add(1);
        let head = match find_head(&view.heads, request.ref_name.as_deref()) {
            Some(head) => head,
            None => {
                if is_named(request.repos.as_deref(), &repo) {
                    return Err(not_found(&format!(
                        "repository {repo} does not track ref {}",
                        request.ref_name.as_deref().unwrap_or("HEAD")
                    )));
                }
                continue;
            }
        };
        let (ref_name, commit) = match view.heads.get(head) {
            Some(h) => (h.ref_name.clone(), h.commit),
            None => continue,
        };
        if let Some(input) = request.ref_name.as_deref() {
            let entry = resolved_ref(view, head, input)?;
            resolved.add(WHEN_REF, entry);
        }
        let from = since.resolve(view, head, &mut resolved)?;
        let to = until.resolve(view, head, &mut resolved)?;
        if request.op == Op::Blame && to == Bound::Nothing && until.is_date() {
            if let Some(input) = request.until.as_deref() {
                return Err(not_found(&format!(
                    "no commit on {ref_name} of {repo} is as old as {}",
                    input.trim()
                )));
            }
        }
        plans.push(Plan {
            repo,
            ref_name,
            head: commit,
            since: from.commit(),
            until: to.commit(),
            nothing: from == Bound::Nothing || to == Bound::Nothing,
        });
    }
    if unindexed.len() == 1 {
        if let Some((_, e)) = unindexed.pop() {
            return Err(e);
        }
    }
    if unindexed.len() > 1 {
        let count = unindexed.len();
        let mut named: Vec<&str> = Vec::new();
        for (repo, _) in unindexed.iter().take(NAMED_IN_MESSAGE) {
            named.push(repo.as_str());
        }
        let rest = count.saturating_sub(named.len());
        let rest = if rest == 0 {
            String::new()
        } else {
            format!(" and {rest} more")
        };
        return Err(not_indexed(&format!(
            "{count} of the {selected} selected repositories are not indexed yet: {}{rest}; status lists them, and repo can name the ones that are",
            named.join(", ")
        )));
    }
    if let Some(wanted) = &request.ref_name {
        if indexed > 0 && plans.is_empty() {
            return Err(not_found(&format!(
                "no selected repository tracks ref {wanted}"
            )));
        }
    }
    since.check()?;
    until.check()?;
    Ok((plans, resolved))
}

/// The repository of a plan and the place of the plan's head in it, while the index
/// still has that head; `None` when the head moved since the plan was made.
fn open<'a>(ctx: &'a mut Ctx<'_>, plan: &Plan) -> Result<Option<(&'a mut RepoView, usize)>> {
    let view = ctx.views.repo(ctx.root_dir, ctx.config, &plan.repo)?;
    let mut at: Option<usize> = None;
    for (i, head) in view.heads.iter().enumerate() {
        if head.ref_name == plan.ref_name && head.commit == plan.head {
            at = Some(i);
            break;
        }
    }
    match at {
        Some(at) => Ok(Some((view, at))),
        None => Ok(None),
    }
}

/// The head whose history index answers for a plan. The reference keeps the commits of
/// every tracked ref of a repository in one table, so a range may end at a commit
/// that only another ref reaches; here each ref has its own index, and the one that
/// holds the end of the range is the one that knows everything the range can hold.
fn index_head(view: &mut RepoView, head: usize, plan: &Plan) -> Result<usize> {
    let until = match plan.until {
        Some(until) => until,
        None => return Ok(head),
    };
    if view.history_parts(head)?.index.commit_seq(&until).is_some() {
        return Ok(head);
    }
    for other in 0..view.heads.len() {
        if other != head
            && view
                .history_parts(other)?
                .index
                .commit_seq(&until)
                .is_some()
        {
            return Ok(other);
        }
    }
    Ok(head)
}

fn attempt(ctx: &mut Ctx<'_>, call: &Call<'_>, request: &Request) -> Result<Option<Value>> {
    let (plans, resolved) = plan(ctx, request)?;
    let mut heads: Vec<HeadKey> = Vec::with_capacity(plans.len());
    for plan in &plans {
        heads.push(HeadKey::new(&plan.repo, &plan.ref_name, plan.head));
    }
    let scope = CursorScope::new("history", call.args, &heads);
    let position = match call.cursor() {
        Some(text) => Some(scope.decode(text)?),
        None => None,
    };

    let (member, paged) = match request.op {
        Op::Log | Op::Pickaxe => (
            "commits",
            commits(ctx, request, &plans, &scope, position.as_ref())?,
        ),
        Op::Blame => (
            "blame",
            blame(ctx, request, &plans, &scope, position.as_ref())?,
        ),
        Op::Activity => (
            "groups",
            activity(ctx, request, &plans, &scope, position.as_ref())?,
        ),
    };
    let paged = match paged {
        Some(paged) => paged,
        None => return Ok(None),
    };
    let mut out = ObjectBuilder::new();
    if !resolved.is_empty() {
        out = out.field("resolved", resolved.into_json());
    }
    out = out.field("more", paged.more);
    if let Some(cursor) = &paged.cursor {
        out = out.field("cursor", cursor.as_str());
    }
    out = out.field(member, Value::Array(paged.items));
    if let Some(signals) = &paged.signals {
        out = out.field("signals", signals_json(signals));
    }
    Ok(Some(out.build()))
}

// ---------------------------------------------------------------------------
// JSON
// ---------------------------------------------------------------------------

fn signals_json(signals: &Signals) -> Value {
    ObjectBuilder::new()
        .field("commits", signals.commits)
        .field("with_signal", signals.with_signal)
        .build()
}

/// A commit as an answer holds it: the members after `subject` only when set.
fn commit_json(repo: &str, commit: &Commit) -> Value {
    let mut out = ObjectBuilder::new()
        .field("loc", out::commit_loc(repo, &commit.oid))
        .field("time", format_rfc3339(commit.time))
        .field("subject", commit.subject.as_str());
    if let Some((name, email)) = &commit.author {
        out = out.field(
            "author",
            ObjectBuilder::new()
                .field("name", name.as_str())
                .field("email", email.as_str())
                .build(),
        );
    }
    if let Some(parents) = &commit.parents {
        let mut list = Vec::with_capacity(parents.len());
        for parent in parents {
            list.push(Value::from(parent.to_hex()));
        }
        out = out.field("parents", Value::Array(list));
    }
    if let Some(body) = &commit.body {
        out = out.field("body", body.as_str());
    }
    if let Some(files) = &commit.files {
        let mut list = Vec::with_capacity(files.len());
        for file in files {
            let mut one = ObjectBuilder::new()
                .field("path", file.path.as_str())
                .field("status", file.status.letter());
            if let Some(added) = file.added {
                one = one.field("added", added);
            }
            if let Some(deleted) = file.deleted {
                one = one.field("deleted", deleted);
            }
            list.push(one.build());
        }
        out = out.field("files", Value::Array(list));
    }
    if let Some(symbols) = &commit.symbols {
        let mut list = Vec::with_capacity(symbols.len());
        for touch in symbols {
            list.push(
                ObjectBuilder::new()
                    .field("path", touch.path.as_str())
                    .field("symbol", touch.symbol.as_str())
                    .field("touch", touch.touch.letter())
                    .build(),
            );
        }
        out = out.field("symbols", Value::Array(list));
    }
    if let Some(contribs) = &commit.contrib {
        let mut list = Vec::with_capacity(contribs.len());
        for contrib in contribs {
            let mut one = ObjectBuilder::new().field("kind", contrib.kind.as_str());
            if let Some(name) = &contrib.name {
                one = one.field("name", name.as_str());
            }
            if let Some(tool) = &contrib.tool {
                one = one.field("tool", tool.as_str());
            }
            if let Some(model) = &contrib.model {
                one = one.field("model", model.as_str());
            }
            list.push(
                one.field("signal", contrib.signal)
                    .field("tier", u64::from(contrib.tier))
                    .build(),
            );
        }
        out = out.field("contrib", Value::Array(list));
    }
    if commit.cut {
        out = out.field("cut", true);
    }
    out.build()
}

// ---------------------------------------------------------------------------
// log and pickaxe
// ---------------------------------------------------------------------------

/// Where the commits of one repository go on from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Resume {
    /// At the first commit of the range.
    Start,
    /// After this commit: the last one served.
    After(Oid),
    /// At this commit: the one a scan that was cut stopped at.
    From(Oid),
}

/// What a cursor of `log` and `pickaxe` holds.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Place {
    /// The plan the next page starts in.
    index: usize,
    resume: Resume,
    /// Counted on the first page and carried, so that every page says the same.
    signals: Option<Signals>,
    /// Commits served so far.
    served: u64,
}

fn unreadable_cursor() -> ToolError {
    invalid("cursor", "is not a cursor this server issued")
}

fn state_text<'a>(state: &'a Value, key: &str) -> Option<&'a str> {
    match state.get(key) {
        Some(value) => value.as_str(),
        None => None,
    }
}

fn state_commit(state: &Value) -> Result<Oid> {
    match state_text(state, "c") {
        Some(hex) => match Oid::from_hex(hex) {
            Some(oid) => Ok(oid),
            None => Err(unreadable_cursor()),
        },
        None => Err(unreadable_cursor()),
    }
}

/// An unsigned integer of a cursor's state; a float or a negative number is not one.
fn state_count(value: &Value) -> Result<u64> {
    match value {
        Value::Number(n) => {
            if n.is_f64() {
                return Err(unreadable_cursor());
            }
            match n.as_u64() {
                Some(n) => Ok(n),
                None => Err(unreadable_cursor()),
            }
        }
        _ => Err(unreadable_cursor()),
    }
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

    fn read(plans: &[Plan], position: &Position) -> Result<Place> {
        let state = match &position.state {
            Some(state) => state,
            None => return Err(unreadable_cursor()),
        };
        let repo = match state_text(state, "r") {
            Some(repo) => repo,
            None => return Err(unreadable_cursor()),
        };
        let mut index: Option<usize> = None;
        for (i, plan) in plans.iter().enumerate() {
            if plan.repo == repo {
                index = Some(i);
                break;
            }
        }
        let index = match index {
            Some(index) => index,
            None => return Err(unreadable_cursor()),
        };
        let resume = match state_text(state, "k") {
            Some("start") => Resume::Start,
            Some("after") => Resume::After(state_commit(state)?),
            Some("from") => Resume::From(state_commit(state)?),
            _ => return Err(unreadable_cursor()),
        };
        let signals = match state.get("g") {
            None | Some(Value::Null) => None,
            Some(Value::Array(pair)) => {
                if pair.len() != 2 {
                    return Err(unreadable_cursor());
                }
                let commits = match pair.first() {
                    Some(value) => state_count(value)?,
                    None => return Err(unreadable_cursor()),
                };
                let with_signal = match pair.get(1) {
                    Some(value) => state_count(value)?,
                    None => return Err(unreadable_cursor()),
                };
                Some(Signals {
                    commits,
                    with_signal,
                })
            }
            Some(_) => return Err(unreadable_cursor()),
        };
        Ok(Place {
            index,
            resume,
            signals,
            served: position.offset,
        })
    }

    fn write(&self, plans: &[Plan], scope: &CursorScope) -> String {
        let repo = match plans.get(self.index) {
            Some(plan) => plan.repo.as_str(),
            None => "",
        };
        let mut state = ObjectBuilder::new().field("r", repo);
        match self.resume {
            Resume::Start => state = state.field("k", "start"),
            Resume::After(commit) => state = state.field("k", "after").field("c", commit.to_hex()),
            Resume::From(commit) => state = state.field("k", "from").field("c", commit.to_hex()),
        }
        if let Some(signals) = &self.signals {
            state = state.field(
                "g",
                Value::Array(vec![
                    Value::from(signals.commits),
                    Value::from(signals.with_signal),
                ]),
            );
        }
        scope.encode(&Position {
            offset: self.served,
            state: Some(state.build()),
        })
    }
}

/// Commits of one repository, and whether a scan stopped before the end of the range.
struct Batch {
    items: Vec<Commit>,
    cut: bool,
    cut_at: Option<Oid>,
}

fn fetch(
    view: &mut RepoView,
    head: usize,
    plan: &Plan,
    request: &Request,
    resume: Resume,
    limit: usize,
) -> Result<Batch> {
    let query = request.query(plan, limit);
    let head = index_head(view, head, plan)?;
    let parts = view.history_parts(head)?;
    let mut source = exo_history::RepoSource::new(parts.repo);
    let mut hv = View {
        index: parts.index,
        lookup: parts.lookup,
        source: &mut source,
        repo_id: parts.repo_id,
        ref_name: plan.ref_name.as_str(),
    };
    if request.op == Op::Log {
        let after = match resume {
            Resume::Start => None,
            Resume::After(after) => Some(after),
            Resume::From(_) => return Err(unreadable_cursor()),
        };
        return match exo_history::query::log(&mut hv, &query, after.as_ref()) {
            Ok(items) => Ok(Batch {
                items,
                cut: false,
                cut_at: None,
            }),
            Err(e) => Err(err::history(&e)),
        };
    }
    let pattern = match (&request.pattern, request.op) {
        (Some(pattern), Op::Pickaxe) => pattern,
        _ => return Err(unreadable_cursor()),
    };
    let from = match resume {
        Resume::Start => ScanFrom::Start,
        Resume::After(after) => ScanFrom::After(after),
        Resume::From(at) => ScanFrom::At(at),
    };
    let scan: Scan<Commit> = match exo_history::pickaxe::pickaxe(&mut hv, &query, pattern, from) {
        Ok(scan) => scan,
        Err(e) => return Err(err::history(&e)),
    };
    Ok(Batch {
        items: scan.items,
        cut: scan.truncated,
        cut_at: scan.resume,
    })
}

/// `signals` of a `log` or `pickaxe`: summed over the repositories. `None` when a head
/// moved.
fn commit_signals(ctx: &mut Ctx<'_>, request: &Request, plans: &[Plan]) -> Result<Option<Signals>> {
    let mut total = Signals {
        commits: 0,
        with_signal: 0,
    };
    for plan in plans {
        if plan.nothing {
            continue;
        }
        let (view, head) = match open(ctx, plan)? {
            Some(found) => found,
            None => return Ok(None),
        };
        let query = request.query(plan, 0);
        let head = index_head(view, head, plan)?;
        let parts = view.history_parts(head)?;
        let mut source = exo_history::RepoSource::new(parts.repo);
        let mut hv = View {
            index: parts.index,
            lookup: parts.lookup,
            source: &mut source,
            repo_id: parts.repo_id,
            ref_name: plan.ref_name.as_str(),
        };
        let one = match exo_history::query::signals(&mut hv, &query) {
            Ok(one) => one,
            Err(e) => return Err(err::history(&e)),
        };
        total.commits = total.commits.saturating_add(one.commits);
        total.with_signal = total.with_signal.saturating_add(one.with_signal);
    }
    Ok(Some(total))
}

/// The error of a scan that cannot get past one commit.
fn stuck(plan: &Plan, at: Option<Oid>) -> ToolError {
    let place = match at {
        Some(at) => format!(" at commit {}", at.to_hex()),
        None => String::new(),
    };
    not_indexed(&format!(
        "the scan of changed lines in {} reached its limit on work{place} and cannot go on from there; narrow it with path, since or until",
        plan.repo
    ))
}

fn commits(
    ctx: &mut Ctx<'_>,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged>> {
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

    let mut out: Vec<Value> = Vec::new();
    let mut more = false;
    while place.index < plans.len() {
        let plan = match plans.get(place.index) {
            Some(plan) => plan,
            None => break,
        };
        if plan.nothing {
            place.index += 1;
            place.resume = Resume::Start;
            continue;
        }
        let (view, head) = match open(ctx, plan)? {
            Some(found) => found,
            None => return Ok(None),
        };
        // One more than the page still needs: whether anything follows is then known
        // without a second question.
        let need = request.limit.saturating_sub(out.len());
        let mut batch = fetch(
            view,
            head,
            plan,
            request,
            place.resume,
            need.saturating_add(1),
        )?;
        if batch.items.len() > need {
            batch.items.truncate(need);
            if let Some(last) = batch.items.last() {
                place.resume = Resume::After(last.oid);
            }
            for commit in &mut batch.items {
                exo_history::query::bound_detail(commit);
                out.push(commit_json(&plan.repo, commit));
            }
            more = true;
            break;
        }
        let found = batch.items.len();
        let last = match batch.items.last() {
            Some(commit) => Some(commit.oid),
            None => None,
        };
        for commit in &mut batch.items {
            exo_history::query::bound_detail(commit);
            out.push(commit_json(&plan.repo, commit));
        }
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
            Resume::Start => {
                if request.first_parent {
                    Some(plan.until.unwrap_or(plan.head))
                } else {
                    None
                }
            }
            Resume::After(_) => None,
        };
        let next = match (batch.cut_at, last) {
            (Some(at), _) => {
                if found == 0 && started_at == Some(at) {
                    None
                } else {
                    Some(Resume::From(at))
                }
            }
            (None, Some(last)) => Some(Resume::After(last)),
            (None, None) => None,
        };
        match next {
            Some(next) => place.resume = next,
            // Nothing to hand out and nowhere to go on from. With commits of earlier
            // repositories on the page they are served first, and the next call says it.
            None => {
                if out.is_empty() {
                    return Err(stuck(plan, batch.cut_at));
                }
            }
        }
        more = true;
        break;
    }

    // A cursor is not signed, so its count can be anything; one this server wrote never
    // comes near the end of u64.
    place.served = match place.served.checked_add(out.len() as u64) {
        Some(served) => served,
        None => return Err(unreadable_cursor()),
    };
    let signals = place.signals;
    let cursor = if more {
        Some(place.write(plans, scope))
    } else {
        None
    };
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

fn offset_of(position: Option<&Position>) -> usize {
    match position {
        Some(position) => usize::try_from(position.offset).unwrap_or(usize::MAX),
        None => 0,
    }
}

fn offset_cursor(scope: &CursorScope, offset: usize, served: usize) -> String {
    scope.encode(&Position::at(offset.saturating_add(served) as u64))
}

fn blame(
    ctx: &mut Ctx<'_>,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged>> {
    // The rules give `blame` exactly one repository id, and an id that is not
    // configured was `not_found` before this.
    let plan = match plans.first() {
        Some(plan) => {
            if plans.len() != 1 {
                return Err(one_repo());
            }
            plan
        }
        None => return Err(one_repo()),
    };
    let path = match request.path.as_deref() {
        Some(path) => path,
        None => return Err(invalid("path", "op blame needs the path of one file")),
    };
    let (view, head) = match open(ctx, plan)? {
        Some(found) => found,
        None => return Ok(None),
    };
    let offset = offset_of(position);
    let wanted = offset.saturating_add(request.limit).saturating_add(1);
    let query = request.query(plan, wanted);
    let spans = {
        let head = index_head(view, head, plan)?;
        let parts = view.history_parts(head)?;
        let mut source = exo_history::RepoSource::new(parts.repo);
        let mut hv = View {
            index: parts.index,
            lookup: parts.lookup,
            source: &mut source,
            repo_id: parts.repo_id,
            ref_name: plan.ref_name.as_str(),
        };
        match exo_history::blame::blame(&mut hv, &query) {
            Ok(spans) => spans,
            // A file may have `*` in its name, so the path is tried as it is first.
            Err(exo_history::Error::NotFound(message)) => {
                if path.contains('*') {
                    return Err(invalid(
                        "path",
                        &format!("op blame reads one file; give its path, not a glob ({message})"),
                    ));
                }
                return Err(not_found(&message));
            }
            Err(e) => return Err(err::history(&e)),
        }
    };
    let (mut items, more) = page(spans, offset, request.limit);
    // A commit's detail is given once: with the first of its spans on the page.
    let mut detailed_once: BTreeSet<Oid> = BTreeSet::new();
    let mut out = Vec::with_capacity(items.len());
    for span in &mut items {
        if detailed_once.insert(span.commit.oid) {
            exo_history::query::bound_detail(&mut span.commit);
        } else {
            exo_history::query::without_detail(&mut span.commit);
        }
        let mut one = ObjectBuilder::new()
            .field("lines", out::lines(span.lines))
            .field("commit", commit_json(&plan.repo, &span.commit));
        if span.cut {
            one = one.field("cut", true);
        }
        out.push(one.build());
    }
    let cursor = if more {
        Some(offset_cursor(scope, offset, out.len()))
    } else {
        None
    };
    Ok(Some(Paged {
        items: out,
        more,
        cursor,
        signals: None,
    }))
}

fn one_repo() -> ToolError {
    invalid(
        "repo",
        "op blame reads one file: give exactly one repository id, without '*'",
    )
}

// ---------------------------------------------------------------------------
// activity
// ---------------------------------------------------------------------------

/// One group, summed over the repositories.
#[derive(Default)]
struct Merged {
    commits: u64,
    added: u64,
    deleted: u64,
    authors: BTreeSet<String>,
}

fn activity(
    ctx: &mut Ctx<'_>,
    request: &Request,
    plans: &[Plan],
    scope: &CursorScope,
    position: Option<&Position>,
) -> Result<Option<Paged>> {
    let by_path = request.group_by.as_deref() == Some("path");
    let mut merged: BTreeMap<String, Merged> = BTreeMap::new();
    let mut signals = Signals {
        commits: 0,
        with_signal: 0,
    };
    for plan in plans {
        if plan.nothing {
            continue;
        }
        let (view, head) = match open(ctx, plan)? {
            Some(found) => found,
            None => return Ok(None),
        };
        let query = request.query(plan, 0);
        let head = index_head(view, head, plan)?;
        let parts = view.history_parts(head)?;
        let mut source = exo_history::RepoSource::new(parts.repo);
        let mut hv = View {
            index: parts.index,
            lookup: parts.lookup,
            source: &mut source,
            repo_id: parts.repo_id,
            ref_name: plan.ref_name.as_str(),
        };
        let (tallies, counted) = match exo_history::query::activity_tallies(&mut hv, &query) {
            Ok(found) => found,
            Err(e) => return Err(err::history(&e)),
        };
        if let Some(counted) = counted {
            signals.commits = signals.commits.saturating_add(counted.commits);
            signals.with_signal = signals.with_signal.saturating_add(counted.with_signal);
        }
        for tally in tallies {
            // A path means nothing without its repository.
            let key = if by_path {
                format!("{}/{}", plan.repo, tally.key)
            } else {
                tally.key
            };
            let group = merged.entry(key).or_default();
            group.commits = group.commits.saturating_add(tally.commits);
            group.added = group.added.saturating_add(tally.added);
            group.deleted = group.deleted.saturating_add(tally.deleted);
            for author in tally.authors {
                group.authors.insert(author);
            }
        }
    }
    let mut groups: Vec<(String, Merged)> = Vec::with_capacity(merged.len());
    for (key, group) in merged {
        groups.push((key, group));
    }
    // Count descending, then key ascending (contract 3.2). The map gave key order.
    groups.sort_by(|a, b| b.1.commits.cmp(&a.1.commits).then_with(|| a.0.cmp(&b.0)));

    let offset = offset_of(position);
    let (items, more) = page(groups, offset, request.limit);
    let mut out = Vec::with_capacity(items.len());
    for (key, group) in &items {
        out.push(
            ObjectBuilder::new()
                .field("key", key.as_str())
                .field("commits", group.commits)
                .field("added", group.added)
                .field("deleted", group.deleted)
                .field("authors", group.authors.len() as u64)
                .build(),
        );
    }
    let cursor = if more {
        Some(offset_cursor(scope, offset, out.len()))
    } else {
        None
    };
    let signals = if request.wants_signals() {
        Some(signals)
    } else {
        None
    };
    Ok(Some(Paged {
        items: out,
        more,
        cursor,
        signals,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn oid(hex: &str) -> Oid {
        Oid::from_hex(hex).unwrap()
    }

    fn map(text: &str) -> Map {
        match exo_json::parse(text) {
            Ok(Value::Object(map)) => map,
            _ => Map::new(),
        }
    }

    fn plans() -> Vec<Plan> {
        let head = oid("a70eb0895e30dc63b738ec01d29e48dbf32fcd96");
        let mut out = Vec::new();
        for repo in ["r/a", "r/b"] {
            out.push(Plan {
                repo: repo.to_string(),
                ref_name: "refs/heads/main".to_string(),
                head,
                since: None,
                until: None,
                nothing: false,
            });
        }
        out
    }

    fn request(text: &str) -> Result<Request> {
        let args = map(text);
        Request::read(&Call {
            tool: "history",
            args: &args,
            given: &args,
        })
    }

    #[test]
    fn a_place_survives_its_cursor() {
        let plans = plans();
        let scope = CursorScope::new("history", &map(r#"{"op":"log"}"#), &[]);
        let c = oid("4ad93fc553d17484346a7de9236846e4933aeb83");
        for resume in [Resume::Start, Resume::After(c), Resume::From(c)] {
            for signals in [
                None,
                Some(Signals {
                    commits: 9,
                    with_signal: 2,
                }),
            ] {
                let place = Place {
                    index: 1,
                    resume,
                    signals,
                    served: 40,
                };
                let cursor = place.write(&plans, &scope);
                let position = scope.decode(&cursor).unwrap();
                assert_eq!(Place::read(&plans, &position).unwrap(), place);
            }
        }
    }

    #[test]
    fn a_cursor_state_that_is_not_a_place_is_refused() {
        let plans = plans();
        let c = "4ad93fc553d17484346a7de9236846e4933aeb83";
        let bad = [
            "null".to_string(),
            "[]".to_string(),
            r#"{"k":"start"}"#.to_string(),
            r#"{"r":"r/zz","k":"start"}"#.to_string(),
            r#"{"r":"r/a"}"#.to_string(),
            r#"{"r":"r/a","k":"sideways"}"#.to_string(),
            r#"{"r":"r/a","k":"after"}"#.to_string(),
            r#"{"r":"r/a","k":"after","c":"xyz"}"#.to_string(),
            format!(r#"{{"r":"r/a","k":"from","c":"{c}","g":[1]}}"#),
            format!(r#"{{"r":"r/a","k":"from","c":"{c}","g":[1,-2]}}"#),
            format!(r#"{{"r":"r/a","k":"from","c":"{c}","g":[1,2.5]}}"#),
            format!(r#"{{"r":"r/a","k":"from","c":"{c}","g":"x"}}"#),
        ];
        for text in &bad {
            let state = exo_json::parse(text).unwrap();
            let state = if state.is_null() { None } else { Some(state) };
            let e = Place::read(&plans, &Position { offset: 0, state }).unwrap_err();
            assert_eq!(
                e.message, "cursor: is not a cursor this server issued",
                "{text}"
            );
        }
        let good =
            exo_json::parse(&format!(r#"{{"r":"r/b","k":"after","c":"{c}","g":[3,1]}}"#)).unwrap();
        let place = Place::read(
            &plans,
            &Position {
                offset: 7,
                state: Some(good),
            },
        )
        .unwrap();
        assert_eq!(place.index, 1);
        assert_eq!(place.served, 7);
        assert_eq!(
            place.signals,
            Some(Signals {
                commits: 3,
                with_signal: 1
            })
        );
    }

    #[test]
    fn first_parent_defaults_by_op_and_path() {
        assert!(request(r#"{"op":"log"}"#).unwrap().first_parent);
        assert!(
            !request(r#"{"op":"log","path":"src/**"}"#)
                .unwrap()
                .first_parent
        );
        assert!(
            !request(r#"{"op":"pickaxe","query":"x","path":"a"}"#)
                .unwrap()
                .first_parent
        );
        assert!(
            request(r#"{"op":"activity","group_by":"repo","path":"a"}"#)
                .unwrap()
                .first_parent
        );
        assert!(
            request(r#"{"op":"log","path":"a","first_parent":true}"#)
                .unwrap()
                .first_parent
        );
    }

    #[test]
    fn the_rules_of_the_request_name_their_field() {
        let cases = [
            (r#"{"op":"blame","since":"2020-01-01"}"#, "since"),
            (r#"{"op":"blame","author":{"person":"a"}}"#, "author"),
            (r#"{"op":"blame","first_parent":false}"#, "first_parent"),
            (r#"{"op":"log","author":{"id":"abc"}}"#, "author.id"),
            (
                r#"{"op":"log","author":{"principal":"abc"}}"#,
                "author.principal",
            ),
            (r#"{"op":"pickaxe"}"#, "query"),
            (r#"{"op":"pickaxe","query":"(","mode":"regex"}"#, "query"),
            (r#"{"op":"activity"}"#, "group_by"),
            (r#"{"op":"sideways"}"#, "op"),
        ];
        for (text, field) in cases {
            let e = request(text).unwrap_err();
            assert_eq!(e.code, "invalid_argument", "{text}");
            assert_eq!(e.field(), Some(field), "{text}");
        }
        // A literal is not compiled as an expression.
        assert!(request(r#"{"op":"pickaxe","query":"("}"#).is_ok());
        let long = format!(r#"{{"op":"pickaxe","query":"{}"}}"#, "a".repeat(5000));
        assert_eq!(request(&long).unwrap_err().field(), Some("query"));
        assert!(request(r#"{"op":"log"}"#).unwrap().pattern.is_none());
        assert!(
            request(r#"{"op":"log","author":{"kind":"ai"}}"#)
                .unwrap()
                .wants_signals()
        );
        assert!(
            request(r#"{"op":"activity","group_by":"kind"}"#)
                .unwrap()
                .wants_signals()
        );
        assert!(
            !request(r#"{"op":"activity","group_by":"month"}"#)
                .unwrap()
                .wants_signals()
        );
    }

    #[test]
    fn a_pattern_matches_lines_as_its_mode_says() {
        let r = request(r#"{"op":"pickaxe","query":"fn +main","mode":"regex"}"#).unwrap();
        let p = r.pattern.unwrap();
        assert_eq!(p.parts(), 1);
        assert!(p.matches(0, "pub fn   main() {"));
        assert!(!p.matches(0, "fn  Main"));
        assert!(!p.matches(1, "fn main"));
        assert!(!p.whole_text_first());
        let l = request(r#"{"op":"pickaxe","query":"fn +main"}"#)
            .unwrap()
            .pattern
            .unwrap();
        assert!(l.matches(0, "a fn +main b"));
        assert!(!l.matches(0, "fn  main"));
        assert!(l.whole_text_first());
    }

    #[test]
    fn a_commit_prints_only_what_it_holds() {
        let c = oid("4ad93fc553d17484346a7de9236846e4933aeb83");
        let mut commit = Commit {
            oid: c,
            time: 0,
            subject: "s".to_string(),
            author: None,
            parents: None,
            body: None,
            files: None,
            symbols: None,
            contrib: None,
            cut: false,
        };
        let mut concise = commit_json("r/a", &commit);
        concise.sort_all_keys();
        assert_eq!(
            exo_json::to_string(&concise),
            r#"{"loc":{"commit":"4ad93fc553d17484346a7de9236846e4933aeb83","repo":"r/a"},"subject":"s","time":"1970-01-01T00:00:00Z"}"#
        );
        commit.author = Some(("N".to_string(), "e@x".to_string()));
        commit.parents = Some(Vec::new());
        commit.body = Some(String::new());
        commit.contrib = Some(Vec::new());
        commit.cut = true;
        let detailed = commit_json("r/a", &commit);
        for key in ["author", "parents", "body", "contrib", "cut"] {
            assert!(detailed.get(key).is_some(), "{key}");
        }
        assert!(detailed.get("files").is_none());
    }
}
