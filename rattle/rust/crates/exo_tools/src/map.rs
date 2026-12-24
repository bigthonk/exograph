//! `map`: the deterministic descriptor and children of the whole root, an organisation,
//! a repository or a directory, with the notes anchored there. The reference's
//! `src/mcp/tools/map.rs` and `map/`.
//!
//! | `node` | `kind` | `children` |
//! |---|---|---|
//! | `''` | `root` | the first segment of every configured repository id: a `group`, or a `repo` when the id has one segment |
//! | a leading run of segments of a repository id | `group` | the next segment below it |
//! | a repository id | `repo` | the directories (`dir`) and files (`file`) at the top of its tree |
//! | a repository id, `/`, a directory path | `dir` | the directories and files directly inside it |
//!
//! `files` and `bytes` of a child count every file below it at the head the call
//! describes. `notes` are the observation lines with a `code://` anchor at or below the
//! node. `resolved` names the ref and commit of a `repo` or `dir` answer (`input` is
//! `HEAD` when `ref` was left out). At `detailed` come `languages`, `manifests`,
//! `entry_points`, `routes`, and for one repository `top_modules`, `churn`, `owners`.
//!
//! The response is at most `budget_tokens`, counted as the bytes of its compact JSON
//! divided by 4, rounded up: `children` and `notes` are cut to the largest common
//! length that fits with the detailed lists empty, then the detailed lists to the
//! largest length that still fits; `truncated` says so.
//!
//! `routes` are the `api` rows of role `provides` that `exo_code` keeps for each file
//! (routes declared in code, OpenAPI operations and `.proto` rpcs), by path and
//! `local_id`, each at its line and with the qualified name of its handler.

mod entry;
mod node;
mod owners;

use std::collections::BTreeMap;

use exo_code::Inputs;
use exo_git::Oid;
use exo_json::{Map, ObjectBuilder, Value};
use exo_notes::gate::{Gate, NoteLoc};

use crate::Ctx;
use crate::call::Call;
use crate::err::{self, Result, internal, invalid, not_found};
use crate::out;
use crate::store::RepoView;
use crate::support::{json_len, resolved_ref};

use node::{Node, join, shown};

/// How many files `top_modules` lists at most.
pub const TOP_MODULES: usize = 20;

/// `budget_tokens` when the call gives none (tools-v2.json).
const DEFAULT_BUDGET_TOKENS: u64 = 2000;

/// No item of any list of the response is shorter than this in JSON. The shortest is a
/// language entry, `{"lang":"c","bytes":1}`.
const MIN_ITEM_BYTES: u64 = 16;

/// The whole answer, before the budget cuts it.
#[derive(Clone, Debug, Default, PartialEq)]
struct Whole {
    resolved: Option<Value>,
    node: String,
    kind: &'static str,
    children: Vec<Value>,
    notes: Vec<Value>,
    /// The six lists of `detailed`, in the order of [`DETAIL_KEYS`]; `None` at `brief`,
    /// or one by one above a repository.
    detail: [Option<Vec<Value>>; 6],
    churn: Option<Value>,
    vaults: Vec<String>,
}

const DETAIL_KEYS: [&str; 6] = [
    "languages",
    "manifests",
    "entry_points",
    "routes",
    "top_modules",
    "owners",
];
const LANGUAGES: usize = 0;
const MANIFESTS: usize = 1;
const ENTRY_POINTS: usize = 2;
const ROUTES: usize = 3;
const TOP: usize = 4;
const OWNERS: usize = 5;

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let node = Node::parse(ctx.config, call.str("node").unwrap_or_default())?;
    let given_ref = call.str("ref");
    let whole = match &node {
        Node::Root | Node::Group(_) => {
            if given_ref.is_some() {
                return Err(invalid(
                    "ref",
                    "a ref applies to one repository; give a repository id, or a path inside one, as node",
                ));
            }
            above_repositories(ctx, &node, call.detailed())?
        }
        Node::Repo { repo, dir } => {
            in_repository(ctx, &node, repo, dir, given_ref, call.detailed())?
        }
    };
    let budget = match call.u64("budget_tokens") {
        Some(budget) => budget,
        None => DEFAULT_BUDGET_TOKENS,
    };
    Ok(cut_to_budget(&whole, budget))
}

/// The notes anchored at a node, as locations.
fn notes_json(locs: &[NoteLoc]) -> Vec<Value> {
    let mut list = Vec::with_capacity(locs.len());
    for loc in locs {
        list.push(out::note_loc(loc));
    }
    list
}

/// The observation lines anchored in `repo` at or below `dir`, or (with `repos`) in any
/// of several repositories, among the vaults the caller reads.
fn notes_of(ctx: &mut Ctx<'_>, repo: Option<(&str, &str)>, repos: &[String]) -> Result<Vec<Value>> {
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let documents = ctx.notes.documents();
    let repo_ids = ctx.repo_ids();
    let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    let locs = match repo {
        Some((repo, dir)) => exo_notes::citing::notes_citing(&gate, repo, dir, None),
        None => exo_notes::citing::notes_citing_repos(&gate, repos),
    };
    Ok(notes_json(&locs))
}

// ---------------------------------------------------------------------------
// One head of one repository
// ---------------------------------------------------------------------------

/// True when `path` is `dir` or under it. No directory, or an empty one, holds
/// everything.
fn in_dir(path: &str, dir: Option<&str>) -> bool {
    let dir = match dir {
        Some(dir) => dir.trim_matches('/'),
        None => return true,
    };
    if dir.is_empty() || path == dir {
        return true;
    }
    match path.strip_prefix(dir) {
        Some(rest) => rest.starts_with('/'),
        None => false,
    }
}

fn size_of(inputs: &Inputs, oid: &Oid) -> u64 {
    match inputs.blob_index(oid) {
        Some(at) => match inputs.metas.get(at) {
            Some(meta) => meta.size,
            None => 0,
        },
        None => 0,
    }
}

fn child_json(node: &str, kind: &str, files: u64, bytes: u64) -> Value {
    ObjectBuilder::new()
        .field("node", node)
        .field("kind", kind)
        .field("files", files)
        .field("bytes", bytes)
        .build()
}

/// The directories and files directly inside `dir` of `repo` (`""` for the top of the
/// tree), by name. `not_found` when a directory has no file below it; `invalid_argument`
/// on `node` when it is a file.
fn children(inputs: &Inputs, repo: &str, dir: &str) -> Result<Vec<Value>> {
    let base = join(repo, dir);
    // name -> (is a directory, files, bytes)
    let mut found: BTreeMap<&str, (bool, u64, u64)> = BTreeMap::new();
    for file in &inputs.files {
        let rest = if dir.is_empty() {
            file.path.as_str()
        } else {
            match file.path.strip_prefix(dir) {
                Some(rest) => match rest.strip_prefix('/') {
                    Some(rest) => rest,
                    None => continue,
                },
                None => continue,
            }
        };
        let (name, is_dir) = match rest.split_once('/') {
            Some((name, _)) => (name, true),
            None => (rest, false),
        };
        if name.is_empty() {
            continue;
        }
        let bytes = size_of(inputs, &file.oid);
        let entry = found.entry(name).or_insert((is_dir, 0, 0));
        entry.1 = entry.1.saturating_add(1);
        entry.2 = entry.2.saturating_add(bytes);
    }
    if found.is_empty() && !dir.is_empty() {
        let mut is_file = false;
        for file in &inputs.files {
            if file.path == dir {
                is_file = true;
                break;
            }
        }
        return Err(if is_file {
            invalid(
                "node",
                &format!(
                    "{} is a file; map describes a repository or a directory (read returns a file's text, symbol its outline)",
                    shown(&base)
                ),
            )
        } else {
            not_found(&format!("no such path in {repo}: {}", shown(dir)))
        });
    }
    let mut out = Vec::with_capacity(found.len());
    for (name, (is_dir, files, bytes)) in &found {
        out.push(child_json(
            &join(&base, name),
            if *is_dir { "dir" } else { "file" },
            *files,
            *bytes,
        ));
    }
    Ok(out)
}

/// The files and bytes of a head.
fn totals(inputs: &Inputs) -> (u64, u64) {
    let mut bytes = 0u64;
    for file in &inputs.files {
        bytes = bytes.saturating_add(size_of(inputs, &file.oid));
    }
    (inputs.files.len() as u64, bytes)
}

/// Bytes per language under `dir`, unordered. Files with no recognised language are
/// left out.
fn add_languages(inputs: &Inputs, dir: Option<&str>, totals: &mut BTreeMap<String, u64>) {
    for file in &inputs.files {
        if !in_dir(&file.path, dir) {
            continue;
        }
        let meta = match inputs.blob_index(&file.oid) {
            Some(at) => match inputs.metas.get(at) {
                Some(meta) => meta,
                None => continue,
            },
            None => continue,
        };
        if let Some(lang) = meta.lang {
            let slot = totals.entry(lang.name().to_string()).or_insert(0);
            *slot = slot.saturating_add(meta.size);
        }
    }
}

/// Largest first, then by name.
fn languages_json(totals: BTreeMap<String, u64>) -> Vec<Value> {
    let mut list: Vec<(String, u64)> = totals.into_iter().collect();
    list.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let mut out = Vec::with_capacity(list.len());
    for (lang, bytes) in &list {
        out.push(
            ObjectBuilder::new()
                .field("lang", lang.as_str())
                .field("bytes", *bytes)
                .build(),
        );
    }
    out
}

/// The files under `dir` that a manifest reader took packages from, in path order.
fn manifests(inputs: &Inputs, repo: &str, commit: &Oid, dir: Option<&str>) -> Vec<Value> {
    let mut out = Vec::new();
    for file in &inputs.files {
        if !in_dir(&file.path, dir) {
            continue;
        }
        let has_deps = match inputs.blob_index(&file.oid) {
            Some(at) => match inputs.facts.get(at) {
                Some(facts) => !facts.deps.is_empty(),
                None => false,
            },
            None => false,
        };
        if has_deps {
            out.push(out::code_loc(repo, &file.path, commit, None, None));
        }
    }
    out
}

/// The interfaces provided under `dir`, by path and then as the file lists them: the
/// reference's `routes` query.
fn routes(inputs: &Inputs, repo: &str, commit: &Oid, dir: Option<&str>) -> Vec<Value> {
    let mut out = Vec::new();
    for file in &inputs.files {
        if !in_dir(&file.path, dir) {
            continue;
        }
        let Some(facts) = (match inputs.blob_index(&file.oid) {
            Some(at) => inputs.facts.get(at),
            None => None,
        }) else {
            continue;
        };
        let mut apis: Vec<&exo_graph::ApiFact> = Vec::new();
        for api in &facts.apis {
            if api.role == "provides" {
                apis.push(api);
            }
        }
        apis.sort_by_key(|a| a.local_id);
        for api in apis {
            let mut symbol: Option<&str> = None;
            if let Some(id) = api.sym {
                for sym in &facts.syms {
                    if sym.local_id == id {
                        symbol = Some(sym.qname.as_str());
                        break;
                    }
                }
            }
            let span = match api.line {
                Some(line) => Some([line, line]),
                None => None,
            };
            let mut route = ObjectBuilder::new().field("name", api.name.as_str());
            if let Some(method) = &api.method {
                route = route.field("method", method.as_str());
            }
            out.push(
                route
                    .field("loc", out::code_loc(repo, &file.path, commit, span, symbol))
                    .build(),
            );
        }
    }
    out
}

fn top_modules(view: &mut RepoView, head: usize, dir: Option<&str>) -> Result<Vec<Value>> {
    let (graph, _, _) = view.graph_parts(head)?;
    let mut out = Vec::new();
    for top in graph.top_files(dir, TOP_MODULES) {
        out.push(
            ObjectBuilder::new()
                .field("path", graph.path(top.file))
                .field("in_degree", u64::from(top.in_degree))
                .build(),
        );
    }
    Ok(out)
}

/// `churn` and `owners` of one head.
fn churn_and_owners(view: &mut RepoView, head: usize, dir: &str) -> Result<(Value, Vec<Value>)> {
    let parts = view.history_parts(head)?;
    let mut source = exo_history::RepoSource::new(parts.repo);
    let mut hv = exo_history::query::View {
        index: parts.index,
        lookup: parts.lookup,
        source: &mut source,
        repo_id: parts.repo_id,
        ref_name: parts.ref_name,
    };
    let under = if dir.is_empty() { None } else { Some(dir) };
    let churn = match exo_history::query::churn(&mut hv, under) {
        Ok(churn) => churn,
        Err(e) => return Err(err::history(&e)),
    };
    let rules = match exo_history::query::owners(&mut hv) {
        Ok(rules) => rules,
        Err(e) => return Err(err::history(&e)),
    };
    let mut list = Vec::new();
    for rule in &rules {
        if owners::can_apply_under(&rule.pattern, dir) {
            list.push(
                ObjectBuilder::new()
                    .field("pattern", rule.pattern.as_str())
                    .field("owners", out::strings(&rule.owners))
                    .build(),
            );
        }
    }
    let churn = ObjectBuilder::new()
        .field("days", u64::from(churn.days))
        .field("commits", churn.commits)
        .field("authors", churn.authors)
        .build();
    Ok((churn, list))
}

// ---------------------------------------------------------------------------
// The root and the groups
// ---------------------------------------------------------------------------

fn is_not_indexed(e: &exo_mcp::ToolError) -> bool {
    e.code == "not_indexed"
}

/// The whole root, or a host or organisation: the repositories below it added up.
fn above_repositories(ctx: &mut Ctx<'_>, node: &Node, detailed: bool) -> Result<Whole> {
    let prefix = node.name();
    let repos = node::repos_under(ctx.config, &prefix);
    let vaults = ctx.readable_vaults();
    let notes = notes_of(ctx, None, &repos)?;

    let mut sums: BTreeMap<String, (u64, u64)> = BTreeMap::new();
    let mut languages: BTreeMap<String, u64> = BTreeMap::new();
    let mut manifest_list: Vec<Value> = Vec::new();
    let mut entry_points: Vec<Value> = Vec::new();
    let mut route_list: Vec<Value> = Vec::new();
    // In repository id order, so the lists are by repository and then path.
    for id in &repos {
        // Not fetched or not indexed yet: it has nothing to describe and counts nothing.
        let mut sum = (0u64, 0u64);
        match ctx.repo(id) {
            Ok(view) => {
                let commit = match view.heads.first() {
                    Some(head) => head.commit,
                    None => return Err(internal("a repository view has no head")),
                };
                match view.graph_parts(0) {
                    Ok((_, inputs, git)) => {
                        sum = totals(inputs);
                        if detailed {
                            add_languages(inputs, None, &mut languages);
                            manifest_list.extend(manifests(inputs, id, &commit, None));
                            entry_points
                                .extend(entry::entry_points(inputs, git, id, &commit, None));
                            route_list.extend(routes(inputs, id, &commit, None));
                        }
                    }
                    Err(e) => {
                        if detailed {
                            return Err(e);
                        }
                    }
                }
            }
            Err(e) => {
                if detailed && !is_not_indexed(&e) {
                    return Err(e);
                }
            }
        }
        sums.insert(id.clone(), sum);
    }
    let mut whole = Whole {
        resolved: None,
        node: prefix.clone(),
        kind: match node {
            Node::Root => "root",
            _ => "group",
        },
        children: Vec::new(),
        notes,
        detail: [None, None, None, None, None, None],
        churn: None,
        vaults,
    };
    for (child, kind, files, bytes) in node::group_children(ctx.config, &prefix, &sums) {
        whole.children.push(child_json(&child, kind, files, bytes));
    }
    if detailed {
        whole.detail[LANGUAGES] = Some(languages_json(languages));
        whole.detail[MANIFESTS] = Some(manifest_list);
        whole.detail[ENTRY_POINTS] = Some(entry_points);
        whole.detail[ROUTES] = Some(route_list);
    }
    Ok(whole)
}

// ---------------------------------------------------------------------------
// A repository and its directories
// ---------------------------------------------------------------------------

/// A repository (`dir` empty) or a directory inside it, at the head `given_ref` names.
fn in_repository(
    ctx: &mut Ctx<'_>,
    node: &Node,
    repo: &str,
    dir: &str,
    given_ref: Option<&str>,
    detailed: bool,
) -> Result<Whole> {
    let vaults = ctx.readable_vaults();
    let mut whole = Whole {
        resolved: None,
        node: node.name(),
        kind: if dir.is_empty() { "repo" } else { "dir" },
        children: Vec::new(),
        notes: Vec::new(),
        detail: [None, None, None, None, None, None],
        churn: None,
        vaults,
    };
    {
        let view = ctx.repo(repo)?;
        let head = view.head(given_ref)?;
        let commit = match view.heads.get(head) {
            Some(h) => h.commit,
            None => return Err(internal("no such head")),
        };
        let under = if dir.is_empty() { None } else { Some(dir) };
        {
            let (_, inputs, git) = view.graph_parts(head)?;
            // First of all: whether the node exists.
            whole.children = children(inputs, repo, dir)?;
            if detailed {
                let mut languages = BTreeMap::new();
                add_languages(inputs, under, &mut languages);
                whole.detail[LANGUAGES] = Some(languages_json(languages));
                whole.detail[MANIFESTS] = Some(manifests(inputs, repo, &commit, under));
                whole.detail[ENTRY_POINTS] =
                    Some(entry::entry_points(inputs, git, repo, &commit, under));
                whole.detail[ROUTES] = Some(routes(inputs, repo, &commit, under));
            }
        }
        // `HEAD` is the first tracked ref, which is what an omitted `ref` means.
        let resolved = resolved_ref(
            view,
            head,
            match given_ref {
                Some(name) => name,
                None => "HEAD",
            },
        )?;
        whole.resolved = Some(Value::Array(vec![resolved.to_json()]));
        if detailed {
            whole.detail[TOP] = Some(top_modules(view, head, under)?);
            let (churn, owners) = churn_and_owners(view, head, dir)?;
            whole.churn = Some(churn);
            whole.detail[OWNERS] = Some(owners);
        }
    }
    whole.notes = notes_of(ctx, Some((repo, dir)), &[])?;
    Ok(whole)
}

// ---------------------------------------------------------------------------
// The budget
// ---------------------------------------------------------------------------

/// The size of a response as `budget_tokens` counts it: the UTF-8 bytes of its compact
/// JSON divided by 4, rounded up.
fn json_tokens(value: &Value) -> u64 {
    (json_len(value) as u64).div_ceil(4)
}

/// The largest `n` in `0..=max` for which `fits(n)` is true, found in about `log2(max)`
/// calls. `fits` must be monotone: if it holds for `n` it holds for everything smaller.
/// Returns 0 when nothing fits, which is the smallest cut there is.
fn largest_fitting(max: usize, whole: &Whole, main: Option<usize>, budget_tokens: u64) -> usize {
    if fits(whole, main, max, budget_tokens) {
        return max;
    }
    // Invariant: `low` fits (or is 0), `high` does not.
    let mut low = 0usize;
    let mut high = max;
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if fits(whole, main, middle, budget_tokens) {
            low = middle;
        } else {
            high = middle;
        }
    }
    low
}

/// Whether the response fits with `n` items: of `children` and `notes` and no detail
/// (`main` not yet chosen), or of each detailed list beside `main` items of those two.
fn fits(whole: &Whole, main: Option<usize>, n: usize, budget_tokens: u64) -> bool {
    let cut_to = match main {
        None => cut(whole, n, 0),
        Some(main) => cut(whole, main, n),
    };
    json_tokens(&cut_to) <= budget_tokens
}

/// The length of the longer of the two lists every answer has.
fn longest_main(whole: &Whole) -> usize {
    whole.children.len().max(whole.notes.len())
}

/// The length of the longest list that only `detailed` adds.
fn longest_detail(whole: &Whole) -> usize {
    let mut longest = 0usize;
    for list in whole.detail.iter().flatten() {
        longest = longest.max(list.len());
    }
    longest
}

fn first(list: &[Value], n: usize) -> Value {
    Value::Array(match list.get(..n) {
        Some(head) => head.to_vec(),
        None => list.to_vec(),
    })
}

/// `whole` with `children` and `notes` cut to their first `main` items and every list of
/// `detailed` to its first `detail` items, and `truncated` saying whether that left
/// anything out.
fn cut(whole: &Whole, main: usize, detail: usize) -> Value {
    let mut out = Map::new();
    if let Some(resolved) = &whole.resolved {
        out.insert("resolved", resolved.clone());
    }
    out.insert("node", whole.node.as_str());
    out.insert("kind", whole.kind);
    out.insert("children", first(&whole.children, main));
    out.insert("notes", first(&whole.notes, main));
    out.insert(
        "truncated",
        main < longest_main(whole) || detail < longest_detail(whole),
    );
    for (key, list) in DETAIL_KEYS.iter().zip(whole.detail.iter()) {
        if let Some(list) = list {
            out.insert(*key, first(list, detail));
        }
    }
    if let Some(churn) = &whole.churn {
        out.insert("churn", churn.clone());
    }
    out.insert("vaults", out::strings(&whole.vaults));
    Value::Object(out)
}

/// Cuts a response to `budget_tokens`: first the largest number of `children` and
/// `notes` that fits with the lists of `detailed` empty, then, with those kept, the
/// largest number of items of each `detailed` list that still fits.
fn cut_to_budget(whole: &Whole, budget_tokens: u64) -> Value {
    let all = cut(whole, usize::MAX, usize::MAX);
    if json_tokens(&all) <= budget_tokens {
        return all;
    }
    // A list of more items than this is over the budget by itself, so there is no need
    // to try: it keeps the search from copying a directory of a hundred thousand files.
    let most = match usize::try_from(budget_tokens.saturating_mul(4) / MIN_ITEM_BYTES) {
        Ok(most) => most.saturating_add(1),
        Err(_) => usize::MAX,
    };
    let main = largest_fitting(longest_main(whole).min(most), whole, None, budget_tokens);
    let detail = largest_fitting(
        longest_detail(whole).min(most),
        whole,
        Some(main),
        budget_tokens,
    );
    cut(whole, main, detail)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn whole(children: usize, notes: usize, languages: Option<usize>) -> Whole {
        let mut w = Whole {
            node: "h/o/r".to_string(),
            kind: "repo",
            ..Whole::default()
        };
        for i in 0..children {
            w.children
                .push(child_json(&format!("h/o/r/file{i:04}"), "file", 1, 100));
        }
        for i in 0..notes {
            w.notes.push(
                ObjectBuilder::new()
                    .field("note", format!("n{i:04}.md"))
                    .build(),
            );
        }
        if let Some(n) = languages {
            let mut list = Vec::new();
            for i in 0..n {
                list.push(
                    ObjectBuilder::new()
                        .field("lang", format!("lang{i:03}"))
                        .field("bytes", 1u64)
                        .build(),
                );
            }
            w.detail[LANGUAGES] = Some(list);
            w.detail[ROUTES] = Some(Vec::new());
        }
        w
    }

    fn len(v: &Value, key: &str) -> usize {
        v.get(key)
            .and_then(Value::as_array)
            .map(|a| a.len())
            .unwrap_or(usize::MAX)
    }

    #[test]
    fn an_answer_within_the_budget_is_whole() {
        let w = whole(3, 1, Some(2));
        let v = cut_to_budget(&w, 2000);
        assert_eq!(len(&v, "children"), 3);
        assert_eq!(len(&v, "languages"), 2);
        assert_eq!(len(&v, "routes"), 0);
        assert_eq!(v.get("truncated").and_then(Value::as_bool), Some(false));
        assert!(
            v.get("resolved").is_none() && v.get("churn").is_none() && v.get("owners").is_none()
        );
    }

    #[test]
    fn the_children_are_kept_before_the_detail_and_the_cut_is_the_largest_that_fits() {
        let w = whole(400, 50, Some(300));
        for budget in [200u64, 333, 1000, 2000, 5000] {
            let v = cut_to_budget(&w, budget);
            assert!(json_tokens(&v) <= budget, "{budget}");
            assert_eq!(v.get("truncated").and_then(Value::as_bool), Some(true));
            let main = len(&v, "children");
            let detail = len(&v, "languages");
            assert_eq!(len(&v, "notes"), main.min(50));
            // One more child does not fit even without the detail, and one more
            // language does not fit beside these children.
            if main < 400 {
                assert!(json_tokens(&cut(&w, main + 1, 0)) > budget, "{budget}");
            }
            if detail < 300 {
                assert!(json_tokens(&cut(&w, main, detail + 1)) > budget, "{budget}");
            }
        }
        // The fixed fields alone over the budget: every list empty, returned all the same.
        let tiny = cut_to_budget(&whole(400, 50, Some(300)), 1);
        assert_eq!(
            (
                len(&tiny, "children"),
                len(&tiny, "notes"),
                len(&tiny, "languages")
            ),
            (0, 0, 0)
        );
    }

    #[test]
    fn tokens_round_up_and_a_directory_holds_its_own_paths() {
        assert_eq!(json_tokens(&Value::from("ab")), 1);
        assert_eq!(json_tokens(&Value::from("abc")), 2);
        assert!(
            in_dir("src/a.rs", Some("src")) && in_dir("src", Some("/src/")) && in_dir("x", None)
        );
        assert!(!in_dir("srcs/a.rs", Some("src")) && in_dir("a", Some("")));
    }
}
