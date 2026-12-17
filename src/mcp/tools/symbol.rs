//! `symbol`: definitions, references, callers, callees, or the outline of a file.
//!
//! # What `run` returns
//!
//! [`SymbolResult`]: `resolved`, `more`, `cursor`, `exhaustive`, and `symbols`
//! ([`SymbolInfo`]) for op `definitions` and `outline`, or `edges` ([`SymbolEdge`], each
//! with its resolver and tier) for op `references`, `callers` and `callees`. The list is
//! always present, empty when nothing matched. `signature`, `parent` and `refs` of a
//! symbol and `text` of an edge only at `detailed`.
//!
//! | `op` | Answers | From |
//! |---|---|---|
//! | `definitions` | the definitions `name` names | [`syntax::definitions`] |
//! | `references` | every resolved reference to them | [`syntax::references`] |
//! | `callers` | call edges into them, `depth` hops | [`syntax::callers`] |
//! | `callees` | call edges out of them, `depth` hops | [`syntax::callees`] |
//! | `outline` | the symbols of one file, in file order | [`syntax::outline`] |
//!
//! # Order
//!
//! Depth, then repository, then path and line ascending (contract 3.2). Within one
//! repository the order is the syntax module's, which adds keys until it is total; an
//! outline is in file order.
//!
//! # Which repositories answer
//!
//! `repo` selects configured repositories ([`expand_repos`]); `ref` names the tracked
//! ref each is read at, the first tracked ref when it is not given.
//!
//! | A selected repository that | named outright | matched by a glob, or by default |
//! |---|---|---|
//! | is not indexed yet | `not_indexed` | left out, and `exhaustive` is false; `not_indexed` when the name was then found nowhere |
//! | does not track `ref` | `not_found` | left out |
//!
//! When that leaves no repository at all the call fails: `not_found` when none tracks
//! `ref` or the globs matched nothing, `not_indexed` when none is indexed. When `ref` is
//! given, `resolved` has one entry per repository that answered, with the full ref name
//! and the commit it was read at, so the caller sees which repositories those were.
//!
//! # Filters
//!
//! `name` matches a symbol's name, its whole qualified name or the tail of it
//! (`price`, `PricingClient.price`, `PricingClient::price`). `path` and `kind` narrow
//! the definitions that `name` names, for the edge ops as well: `references` with
//! `path: "src"` lists the references to the definitions under `src`, wherever they are
//! made. For `outline`, `kind` filters the listed symbols. A `kind` that is not one of
//! [`KINDS`] could never match and is `invalid_argument`.
//!
//! # Errors
//!
//! | Code | When |
//! |---|---|
//! | `invalid_argument` | an unknown `kind`; for `outline`, a `path` that is a glob or a directory; a `cursor` of another call |
//! | `not_found` | a repository id that is not configured; a ref no selected repository tracks; a name no selected repository defines; for `outline`, a file that is not in the tree |
//! | `not_indexed` | a repository named outright, or every selected repository, is not indexed yet; a name no indexed repository defines while a selected one is not indexed yet |
//! | `ambiguous` | an edge op whose `name` has more than [`syntax::MAX_FRONTIER`] definitions in one repository: the walk would leave some out, so it lists the first [`CANDIDATES`] and asks for a narrower name |
//! | `cursor_expired` | an indexed head the call reads moved since the cursor was issued |
//!
//! A name that is defined, but not under `path` or with `kind`, is an empty list and not
//! an error: the filters matched nothing.
//!
//! # Paging
//!
//! The cursor is an offset into the merged list, valid for the same arguments and the
//! same indexed heads ([`crate::mcp::cursor`]). Every repository is asked for its first
//! `offset + limit + 1` items in concise form; the page is cut from the merge, and only
//! the repositories with an item on the page are asked again for detail. A later page
//! therefore costs more than an earlier one.
//!
//! # `exhaustive`
//!
//! True only when the list is complete and every edge in it is tier 1: the last page of
//! an edge op, no selected repository left out, at least one edge, and no edge above
//! tier 1 on any page. No resolver in this build is tier 1, so it is false in practice;
//! it is always false for `definitions` and `outline`, which have no edges.
//!
//! # Already checked before `run`
//!
//! By the schema: `op` is one of the five; `name`, `ref`, `path` and `cursor` are
//! non-empty strings; `repo` is a non-empty list of non-empty strings without repeats;
//! `kind` is a non-empty list of non-empty strings; `depth` is 1 to 5 (default 1);
//! `limit` is 1 to 200 (default 20); `verbosity` is set.
//!
//! By the rules ([`crate::mcp::rules`]): `name` is given unless `op` is `outline`, and
//! is not given for `outline`; for `outline`, `repo` holds exactly one id with no `*`,
//! and `path` is given; `depth` other than 1 is given only for `callers` and `callees`.
//!
//! Guesses made where the contract is silent are in `docs/ASSUMPTIONS.md`, under
//! "The `symbol` tool".

use std::collections::BTreeMap;

use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::cursor::{CursorScope, HeadKey, Position};
use crate::mcp::support::{Call, expand_repos, found_nothing_yet, page, resolved_ref};
use crate::mcp::types::{Loc, Resolved, SymbolEdge, SymbolInfo, SymbolResult};
use crate::store::{Head, RepoView};
use crate::syntax::{self, SymbolQuery};
use crate::util::repo_glob_match;

/// The symbol kinds of the contract (`sym.kind` in `docs/contract/shard-v1.sql`).
pub const KINDS: [&str; 13] = [
    "function",
    "method",
    "class",
    "struct",
    "enum",
    "interface",
    "trait",
    "module",
    "type",
    "const",
    "var",
    "field",
    "macro",
];

/// How many definitions an `ambiguous` error lists.
pub const CANDIDATES: usize = 20;

/// How often a call starts again when an indexed head moves while it runs.
const ATTEMPTS: usize = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Op {
    Definitions,
    References,
    Callers,
    Callees,
    Outline,
}

impl Op {
    fn parse(op: &str) -> Option<Op> {
        match op {
            "definitions" => Some(Op::Definitions),
            "references" => Some(Op::References),
            "callers" => Some(Op::Callers),
            "callees" => Some(Op::Callees),
            "outline" => Some(Op::Outline),
            _ => None,
        }
    }
}

/// The arguments of one call.
struct Request<'a> {
    op: Op,
    /// Empty for `outline`.
    name: &'a str,
    path: Option<&'a str>,
    kinds: Vec<String>,
    depth: u32,
    limit: usize,
    /// `ref` as the caller wrote it.
    wanted_ref: Option<&'a str>,
    detailed: bool,
}

impl<'a> Request<'a> {
    fn read(call: &Call<'a>) -> Result<Request<'a>> {
        let op = call
            .str("op")
            .and_then(Op::parse)
            .ok_or_else(|| Error::invalid("op", "is not an op of symbol"))?;
        let kinds = call.strings("kind").unwrap_or_default();
        if let Some(unknown) = kinds.iter().find(|kind| !KINDS.contains(&kind.as_str())) {
            return Err(Error::invalid(
                "kind",
                format!(
                    "{unknown:?} is not a symbol kind; the kinds are {}",
                    KINDS.join(", ")
                ),
            ));
        }
        Ok(Request {
            op,
            name: call.str("name").unwrap_or_default(),
            path: call.str("path"),
            kinds,
            depth: call.u32("depth").unwrap_or(1),
            limit: call.limit(),
            wanted_ref: call.str("ref"),
            detailed: call.detailed(),
        })
    }

    /// The query for one repository: its first `limit` items.
    fn query(&self, limit: usize, detailed: bool) -> SymbolQuery {
        SymbolQuery {
            name: self.name.to_string(),
            path: self.path.map(str::to_string),
            kinds: self.kinds.clone(),
            depth: self.depth,
            limit,
            detailed,
        }
    }

    /// `name` alone, with neither `path` nor `kind`: is it defined at all?
    fn name_only(&self) -> SymbolQuery {
        SymbolQuery {
            name: self.name.to_string(),
            path: None,
            kinds: Vec::new(),
            depth: 1,
            limit: 1,
            detailed: false,
        }
    }

    fn is_filtered(&self) -> bool {
        self.path.is_some() || !self.kinds.is_empty()
    }
}

/// One repository that answers, at the head it is read at.
struct Target {
    repo: String,
    head: Head,
}

impl Target {
    fn key(&self) -> HeadKey {
        HeadKey::new(
            self.repo.as_str(),
            self.head.ref_name.as_str(),
            self.head.commit,
        )
    }

    /// True while the view still stands at the head this target was chosen at. The
    /// indexer runs beside the session, so a later look at the same repository can find
    /// another commit under the same ref.
    fn still_at(&self, view: &RepoView, wanted_ref: Option<&str>) -> bool {
        view.head(wanted_ref).is_ok_and(|head| {
            head.commit == self.head.commit
                && head.ref_id == self.head.ref_id
                && head.ref_name == self.head.ref_name
        })
    }
}

/// What one repository found for a name.
struct Found<T> {
    /// Its first items in the repository's own order.
    items: Vec<T>,
    /// True when `name`, with `path` and `kind` applied, names a definition here.
    defined: bool,
}

/// What the two kinds of list have in common: a symbol and an edge.
trait Item: Clone + PartialEq + Sized {
    /// 0 for a symbol.
    fn depth(&self) -> u32;
    /// The tier of an edge.
    fn tier(&self) -> Option<u8>;
    /// The item without what only `detailed` adds.
    fn concise(&self) -> Self;
    /// The first `limit` items of one repository, concise.
    fn find(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Found<Self>>;
    /// The same list again, detailed.
    fn detail(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Vec<Self>>;
    fn put(result: &mut SymbolResult, items: Vec<Self>);
}

impl Item for SymbolInfo {
    fn depth(&self) -> u32 {
        0
    }

    fn tier(&self) -> Option<u8> {
        None
    }

    fn concise(&self) -> SymbolInfo {
        SymbolInfo {
            signature: None,
            parent: None,
            refs: None,
            ..self.clone()
        }
    }

    fn find(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Found<SymbolInfo>> {
        let items = syntax::definitions(view, head, &request.query(limit, false))?;
        Ok(Found {
            defined: !items.is_empty(),
            items,
        })
    }

    fn detail(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Vec<SymbolInfo>> {
        syntax::definitions(view, head, &request.query(limit, true))
    }

    fn put(result: &mut SymbolResult, items: Vec<SymbolInfo>) {
        result.symbols = Some(items);
    }
}

fn edges_of(
    view: &RepoView,
    head: &Head,
    request: &Request<'_>,
    limit: usize,
    detailed: bool,
) -> Result<Vec<SymbolEdge>> {
    let query = request.query(limit, detailed);
    match request.op {
        Op::References => syntax::references(view, head, &query),
        Op::Callers => syntax::callers(view, head, &query),
        Op::Callees => syntax::callees(view, head, &query),
        Op::Definitions | Op::Outline => Err(Error::internal("this op has no edges")),
    }
}

impl Item for SymbolEdge {
    fn depth(&self) -> u32 {
        self.depth
    }

    fn tier(&self) -> Option<u8> {
        Some(self.tier)
    }

    fn concise(&self) -> SymbolEdge {
        SymbolEdge {
            text: None,
            ..self.clone()
        }
    }

    fn find(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Found<SymbolEdge>> {
        // The walk starts from at most MAX_FRONTIER definitions and would leave the
        // rest out without a word. A name that broad is refused instead.
        let definitions = syntax::definitions(
            view,
            head,
            &request.query(syntax::MAX_FRONTIER.saturating_add(1), false),
        )?;
        if definitions.len() > syntax::MAX_FRONTIER {
            return Err(Error::Ambiguous {
                message: format!(
                    "{:?} names more than {} definitions in {}, which is more than one call \
                     walks; the first {CANDIDATES} are listed; narrow it with a qualified name, \
                     path or kind",
                    request.name,
                    syntax::MAX_FRONTIER,
                    view.repo_id
                ),
                candidates: definitions
                    .into_iter()
                    .take(CANDIDATES)
                    .map(|definition| Loc::from(definition.loc))
                    .collect(),
            });
        }
        if definitions.is_empty() {
            return Ok(Found {
                items: Vec::new(),
                defined: false,
            });
        }
        Ok(Found {
            items: edges_of(view, head, request, limit, false)?,
            defined: true,
        })
    }

    fn detail(
        view: &RepoView,
        head: &Head,
        request: &Request<'_>,
        limit: usize,
    ) -> Result<Vec<SymbolEdge>> {
        edges_of(view, head, request, limit, true)
    }

    fn put(result: &mut SymbolResult, items: Vec<SymbolEdge>) {
        result.edges = Some(items);
    }
}

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<SymbolResult> {
    let request = Request::read(call)?;
    let patterns = call.strings("repo");
    let selected = expand_repos(&ctx.root.config, patterns.as_deref())?;
    if request.op == Op::Outline {
        return outline(ctx, call, &request, &selected);
    }
    // A repository the caller named outright must answer; one that a glob or the
    // default brought in may be left out.
    let named: Vec<bool> = selected
        .iter()
        .map(|id| {
            patterns.as_deref().is_some_and(|patterns| {
                patterns
                    .iter()
                    .any(|pattern| !pattern.contains('*') && repo_glob_match(pattern, id))
            })
        })
        .collect();
    for _ in 0..ATTEMPTS {
        let answer = match request.op {
            Op::Definitions => by_name::<SymbolInfo>(ctx, call, &request, &selected, &named)?,
            _ => by_name::<SymbolEdge>(ctx, call, &request, &selected, &named)?,
        };
        if let Some(result) = answer {
            return Ok(result);
        }
    }
    Err(Error::not_indexed(
        "the index changed under this call several times in a row; make the call again",
    ))
}

/// The error of a call that no repository can answer.
fn nothing_answers(
    request: &Request<'_>,
    selected: usize,
    not_indexed: usize,
    untracked: usize,
) -> Error {
    if selected == 0 {
        return Error::not_found(format!(
            "no configured repository matches repo, so {:?} was looked for nowhere",
            request.name
        ));
    }
    if not_indexed == 0 {
        return Error::not_found(format!(
            "none of the {untracked} selected repositories tracks ref {}",
            request.wanted_ref.unwrap_or("HEAD")
        ));
    }
    Error::not_indexed(format!(
        "none of the {selected} selected repositories can answer yet: {not_indexed} not indexed, \
         {untracked} without the ref asked for"
    ))
}

/// One attempt at an op that takes a `name`. `None` when an indexed head moved while it
/// ran: the caller starts again.
fn by_name<T: Item>(
    ctx: &mut Ctx,
    call: &Call<'_>,
    request: &Request<'_>,
    selected: &[String],
    named: &[bool],
) -> Result<Option<SymbolResult>> {
    // Without a cursor the first visit of a repository can already ask it for the
    // first page. With one, every head must be known before the cursor can be read.
    let first_page = call.cursor().is_none();
    let first_want = request.limit.saturating_add(1);

    let mut targets: Vec<Target> = Vec::new();
    let mut resolved: Vec<Resolved> = Vec::new();
    let mut found: Vec<Found<T>> = Vec::new();
    let (mut not_indexed, mut untracked) = (0usize, 0usize);
    let mut unindexed: Vec<String> = Vec::new();
    for (id, named) in selected.iter().zip(named) {
        let view = match ctx.views.repo(&ctx.root, id) {
            Ok(view) => view,
            Err(Error::NotIndexed(_)) if !named => {
                not_indexed += 1;
                unindexed.push(id.clone());
                continue;
            }
            Err(e) => return Err(e),
        };
        let head = match view.head(request.wanted_ref) {
            Ok(head) => head.clone(),
            Err(Error::NotFound(_)) if !named => {
                untracked += 1;
                continue;
            }
            Err(e) => return Err(e),
        };
        if let Some(input) = request.wanted_ref {
            resolved.push(resolved_ref(view, &head, input)?);
        }
        if first_page {
            found.push(T::find(view, &head, request, first_want)?);
        }
        targets.push(Target {
            repo: id.clone(),
            head,
        });
    }
    if targets.is_empty() {
        return Err(nothing_answers(
            request,
            selected.len(),
            not_indexed,
            untracked,
        ));
    }

    let heads: Vec<HeadKey> = targets.iter().map(Target::key).collect();
    let scope = CursorScope::new(call.tool.name(), call.args, &heads);
    let offset = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    if !first_page {
        let want = offset.saturating_add(request.limit).saturating_add(1);
        for target in &targets {
            let Ok(view) = ctx.views.repo(&ctx.root, &target.repo) else {
                return Ok(None);
            };
            if !target.still_at(view, request.wanted_ref) {
                return Ok(None);
            }
            found.push(T::find(view, &target.head, request, want)?);
        }
    }

    if !found.iter().any(|f| f.defined) {
        // Nothing matched. A name that is defined, only not under `path` or with
        // `kind`, is an empty answer; a name nobody defines is `not_found`.
        let mut defined = false;
        if request.is_filtered() {
            for target in &targets {
                let Ok(view) = ctx.views.repo(&ctx.root, &target.repo) else {
                    return Ok(None);
                };
                if !target.still_at(view, request.wanted_ref) {
                    return Ok(None);
                }
                if !syntax::definitions(view, &target.head, &request.name_only())?.is_empty() {
                    defined = true;
                    break;
                }
            }
        }
        // "Nobody defines it" cannot be said while some repositories were left out.
        if !defined && !unindexed.is_empty() {
            return Err(found_nothing_yet(
                &format!("no symbol named {:?}", request.name),
                &unindexed,
                false,
            ));
        }
        if !defined {
            return Err(Error::not_found(format!(
                "no symbol named {:?} in the {} selected {}",
                request.name,
                targets.len(),
                if targets.len() == 1 {
                    "repository"
                } else {
                    "repositories"
                }
            )));
        }
    }

    // The merge. Repositories were visited in id order and each list is in its own
    // contract order, so a stable sort by depth alone gives depth, repository, path,
    // line. Each item remembers where it came from, for the detail pass.
    let mut merged: Vec<(usize, usize, T)> = found
        .into_iter()
        .enumerate()
        .flat_map(|(target, f)| {
            f.items
                .into_iter()
                .enumerate()
                .map(move |(position, item)| (target, position, item))
        })
        .collect();
    merged.sort_by_key(|(_, _, item)| item.depth());
    let all_tier_one =
        !merged.is_empty() && merged.iter().all(|(_, _, item)| item.tier() == Some(1));
    let (mut on_page, more) = page(merged, offset, request.limit);

    if request.detailed {
        // How far into each repository's list the page reaches.
        let mut reach: BTreeMap<usize, usize> = BTreeMap::new();
        for (target, position, _) in &on_page {
            let needed = reach.entry(*target).or_insert(0);
            *needed = (*needed).max(position + 1);
        }
        let mut details: BTreeMap<usize, Vec<T>> = BTreeMap::new();
        for (index, needed) in reach {
            let target = &targets[index];
            let Ok(view) = ctx.views.repo(&ctx.root, &target.repo) else {
                return Ok(None);
            };
            if !target.still_at(view, request.wanted_ref) {
                return Ok(None);
            }
            details.insert(index, T::detail(view, &target.head, request, needed)?);
        }
        for (target, position, item) in &mut on_page {
            let detailed = details
                .get(target)
                .and_then(|list| list.get(*position))
                .filter(|detailed| detailed.concise() == *item);
            match detailed {
                Some(detailed) => *item = detailed.clone(),
                // The second look found another list: the index moved in between.
                None => return Ok(None),
            }
        }
    }

    let served = on_page.len();
    let mut result = SymbolResult {
        resolved,
        more,
        cursor: more.then(|| scope.encode(&Position::at(offset.saturating_add(served) as u64))),
        symbols: None,
        edges: None,
        exhaustive: all_tier_one && !more && not_indexed == 0,
    };
    T::put(
        &mut result,
        on_page.into_iter().map(|(_, _, item)| item).collect(),
    );
    Ok(Some(result))
}

/// The path of the one file `outline` reads, without empty and `.` segments. A glob or
/// a path that says it is a directory is `invalid_argument`.
fn one_file(path: &str) -> Result<String> {
    if path.contains('*') {
        return Err(Error::invalid(
            "path",
            "op outline reads one file: give its path, not a glob",
        ));
    }
    let segments: Vec<&str> = path
        .split('/')
        .filter(|segment| !segment.is_empty() && *segment != ".")
        .collect();
    if segments.is_empty() || path.ends_with('/') {
        return Err(Error::invalid(
            "path",
            format!("op outline reads one file: {path:?} names a directory"),
        ));
    }
    Ok(segments.join("/"))
}

/// True when the tree at `head` has a file under `path`.
fn is_directory(view: &RepoView, head: &Head, path: &str) -> Result<bool> {
    // Every path under the directory sorts between `path/` and `path0`: `0` is the
    // character after `/`.
    Ok(view.conn.query_row(
        "SELECT EXISTS (SELECT 1 FROM tree WHERE ref_id = ?1 AND path >= ?2 AND path < ?3)",
        (head.ref_id, format!("{path}/"), format!("{path}0")),
        |r| r.get(0),
    )?)
}

/// Op `outline`: one repository, one file. The rules layer already made sure that
/// `repo` is one id and `path` is given.
fn outline(
    ctx: &mut Ctx,
    call: &Call<'_>,
    request: &Request<'_>,
    selected: &[String],
) -> Result<SymbolResult> {
    let path = one_file(request.path.unwrap_or_default())?;
    let [repo] = selected else {
        return Err(Error::invalid(
            "repo",
            "op outline reads one file: give exactly one repository id, without '*'",
        ));
    };
    let view = ctx.views.repo(&ctx.root, repo)?;
    let head = view.head(request.wanted_ref)?.clone();
    let symbols = match syntax::outline(view, &head, &path, request.detailed) {
        Ok(symbols) => symbols,
        Err(Error::NotFound(message)) => {
            return Err(if is_directory(view, &head, &path)? {
                Error::invalid(
                    "path",
                    format!("op outline reads one file: {path:?} is a directory of {repo}"),
                )
            } else {
                Error::NotFound(message)
            });
        }
        Err(e) => return Err(e),
    };
    let resolved = match request.wanted_ref {
        Some(input) => vec![resolved_ref(view, &head, input)?],
        None => Vec::new(),
    };
    let symbols: Vec<SymbolInfo> = symbols
        .into_iter()
        .filter(|symbol| request.kinds.is_empty() || request.kinds.contains(&symbol.kind))
        .collect();

    let target = Target {
        repo: repo.clone(),
        head,
    };
    let scope = CursorScope::new(call.tool.name(), call.args, &[target.key()]);
    let offset = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    let (symbols, more) = page(symbols, offset, request.limit);
    Ok(SymbolResult {
        resolved,
        more,
        cursor: more
            .then(|| scope.encode(&Position::at(offset.saturating_add(symbols.len()) as u64))),
        symbols: Some(symbols),
        edges: None,
        exhaustive: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::ResolvedAs;
    use crate::util::format_rfc3339;

    #[test]
    fn the_kinds_are_those_of_the_shard_schema() {
        // The comment on `sym.kind` in the contract DDL is the list.
        let ddl = crate::store::db::SHARD_SQL;
        let line = ddl
            .lines()
            .find(|line| line.trim_start().starts_with("kind ") && line.contains("function"))
            .expect("the sym.kind column of shard-v1.sql");
        let (_, comment) = line.split_once("--").unwrap();
        let listed: Vec<&str> = comment.split(',').map(str::trim).collect();
        assert_eq!(listed, KINDS);
    }

    #[test]
    fn ops_parse() {
        for (text, op) in [
            ("definitions", Op::Definitions),
            ("references", Op::References),
            ("callers", Op::Callers),
            ("callees", Op::Callees),
            ("outline", Op::Outline),
        ] {
            assert_eq!(Op::parse(text), Some(op));
        }
        assert_eq!(Op::parse("Outline"), None);
        assert_eq!(Op::parse(""), None);
    }

    #[test]
    fn the_path_of_an_outline_is_one_file() {
        assert_eq!(one_file("src/price.rs").unwrap(), "src/price.rs");
        assert_eq!(one_file("./src//price.rs").unwrap(), "src/price.rs");
        assert_eq!(one_file("/README.md").unwrap(), "README.md");
        for bad in ["src/*.rs", "**", "src/", "/", ".", "./"] {
            let e = one_file(bad).unwrap_err();
            assert_eq!(e.code(), "invalid_argument", "{bad}");
            assert_eq!(e.to_json()["error"]["field"], "path", "{bad}");
        }
    }

    #[test]
    fn nothing_answers_says_why() {
        let request = |wanted_ref| Request {
            op: Op::Definitions,
            name: "price",
            path: None,
            kinds: Vec::new(),
            depth: 1,
            limit: 20,
            wanted_ref,
            detailed: false,
        };
        assert_eq!(nothing_answers(&request(None), 0, 0, 0).code(), "not_found");
        let e = nothing_answers(&request(Some("release")), 3, 0, 3);
        assert_eq!(e.code(), "not_found");
        assert!(e.to_string().contains("release"), "{e}");
        assert_eq!(
            nothing_answers(&request(None), 2, 2, 0).code(),
            "not_indexed"
        );
        // Some are not indexed yet: the ref may be there once they are.
        assert_eq!(
            nothing_answers(&request(Some("release")), 3, 1, 2).code(),
            "not_indexed"
        );
    }

    /// A target is good for as long as its repository stands at the head it was chosen
    /// at; the indexer may move it between two looks of one call.
    #[test]
    fn a_target_notices_that_its_head_moved() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};

        const ID: &str = "example.test/acme/app";
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.rs", "fn a() {}\n");
        repo.commit("Add a");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();

        let mut views = crate::mcp::Views::new();
        let view = views.repo(&t.root, ID).unwrap();
        let target = Target {
            repo: ID.to_string(),
            head: view.default_head().clone(),
        };
        assert_eq!(
            target.key(),
            HeadKey::new(ID, "refs/heads/main", repo.head())
        );
        for wanted in [None, Some("main"), Some("refs/heads/main"), Some("HEAD")] {
            assert!(target.still_at(view, wanted), "{wanted:?}");
        }
        assert!(!target.still_at(view, Some("release")), "another ref");
        let resolved = resolved_ref(view, &target.head, "main").unwrap();
        assert_eq!(resolved.input, "main");
        assert_eq!(resolved.as_, ResolvedAs::Ref);
        assert_eq!(resolved.ref_, "refs/heads/main");
        assert_eq!(resolved.commit, repo.head());
        assert_eq!(
            resolved.commit_time,
            format_rfc3339(crate::git::testkit::BASE_TIME)
        );

        repo.write("b.rs", "fn b() {}\n");
        repo.commit("Add b");
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let view = views.repo(&t.root, ID).unwrap();
        assert!(!target.still_at(view, None), "the head moved");
        assert!(is_directory(view, view.default_head(), "a.rs").is_ok_and(|d| !d));
    }

    #[test]
    fn a_directory_is_told_from_a_file() {
        use crate::git::testkit::TestRepo;
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};

        const ID: &str = "example.test/acme/app";
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("src/net/a.rs", "fn a() {}\n");
        repo.write("src/net0", "not under src/net\n");
        repo.write("src/net.rs", "fn net() {}\n");
        repo.commit("Add files");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head();
        for (path, expected) in [
            ("src", true),
            ("src/net", true),
            ("src/net/a.rs", false),
            ("src/net0", false),
            ("src/net.rs", false),
            ("src/ne", false),
            ("sr", false),
            ("nowhere", false),
        ] {
            assert_eq!(is_directory(&view, head, path).unwrap(), expected, "{path}");
        }
    }

    #[test]
    fn items_compare_without_their_detail() {
        let loc = crate::mcp::types::CodeLoc {
            repo: "r".into(),
            path: "a.rs".into(),
            commit: crate::util::Oid::from_bytes(&[1; 20]).unwrap(),
            lines: Some([1, 2]),
            symbol: Some("a".into()),
        };
        let concise = SymbolInfo {
            loc: loc.clone(),
            kind: "function".into(),
            name: "a".into(),
            signature: None,
            parent: None,
            refs: None,
        };
        let detailed = SymbolInfo {
            signature: Some("fn a()".into()),
            refs: Some(2),
            ..concise.clone()
        };
        assert_ne!(detailed, concise);
        assert_eq!(detailed.concise(), concise);
        assert_eq!((concise.depth(), concise.tier()), (0, None));

        let edge = SymbolEdge {
            provenance: crate::mcp::types::Extracted::Extracted,
            resolver: "import".into(),
            tier: 2,
            from: loc.clone(),
            to: loc,
            kind: crate::mcp::types::EdgeKind::Call,
            depth: 3,
            text: Some("a();".into()),
            cut: None,
        };
        assert_eq!((edge.depth(), edge.tier()), (3, Some(2)));
        assert_eq!(edge.concise().text, None);
        assert_ne!(edge.concise(), edge);
    }
}
