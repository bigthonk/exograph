//! `map`: the deterministic descriptor and children of the whole root, an organisation,
//! a repository or a directory, with the notes anchored there.
//!
//! # What `run` returns
//!
//! [`MapResult`] (contract 3.2). Every field is a count, a name or a location read from
//! the index or from git; nothing is worded by the server.
//!
//! | `node` | `kind` | `children` |
//! |---|---|---|
//! | `''` | `root` | the first segment of every configured repository id: a `group`, or a `repo` when the id has one segment |
//! | a leading run of segments of a repository id (`github.com`, `github.com/acme`) | `group` | the next segment below it: a `group`, or a `repo` when it completes an id |
//! | a repository id | `repo` | the directories (`dir`) and files (`file`) at the top of its tree |
//! | a repository id, `/`, a directory path | `dir` | the directories and files directly inside it |
//!
//! - **Which repository.** The longest configured repository id that is the node, or
//!   that the node continues after a `/`; the rest is the directory. Slashes at either
//!   end of `node` are ignored, and the response's `node` is written without them. A
//!   repository whose id continues another's (`acme/tools/lint` beside `acme/tools`) is
//!   listed beside it under their group, and its node is the repository, not the outer
//!   one's directory of that name.
//! - **`children`**, by `node`, which within one parent is by name. Each child's `node`
//!   is the whole string to pass as `node` next. `files` and `bytes` count every file
//!   below the child at the head the call describes (a file counts itself); above the
//!   repositories they add up the default heads, and a repository that is not indexed
//!   yet counts nothing.
//! - **`notes`**: the observation lines with a `code://` anchor at or below the node, in
//!   note path and line order. For a `root` or `group` node, the lines anchored in any
//!   configured repository below it.
//! - **`resolved`**: for a `repo` or `dir` node, one entry naming the ref and the commit
//!   the answer describes, also when `ref` was left to its default (`input` is then
//!   `HEAD`). `map` has no `When` argument; `ref` is its only way to pick a commit.
//! - **`truncated`**: the lists were cut to fit `budget_tokens`.
//!
//! Only at `detailed`:
//!
//! | Field | `repo`, `dir` | `root`, `group` |
//! |---|---|---|
//! | `languages` | bytes per language below the node, largest first | summed over the repositories below |
//! | `manifests`, `entry_points`, `routes` | below the node, in path order | of every repository below, by repository and then path |
//! | `top_modules` | the [`TOP_MODULES`] files below the node with the highest in-degree | absent |
//! | `churn` | commits and authors that changed something below the node in the 90 days up to the head commit's time | absent |
//! | `owners` | the `CODEOWNERS` rules, in file order; for a directory only those that can apply at or below it | absent |
//!
//! The three absent fields describe one repository at one head and have no field to say
//! which, so they do not apply above a repository.
//!
//! # The budget
//!
//! The response is at most `budget_tokens`, counted as the UTF-8 bytes of its compact
//! JSON divided by 4, rounded up. When the whole answer is larger, `children` and
//! `notes` are cut to their first `n` items, with the largest `n` that fits when the
//! detailed lists are left empty; then each detailed list is cut to its first `m`
//! items, with the largest `m` that still fits beside them; and `truncated` is true.
//! The children come first because they are what `map` is asked for. The lists are in
//! their contract order, so the same call always keeps the same items. `resolved`, `churn` and the
//! scalar fields are never cut; if they alone are over the budget they are returned all
//! the same, with every list empty.
//!
//! # Errors
//!
//! - `not_found`: `node` names nothing configured, or no path of the repository's tree;
//!   `ref` is not a tracked ref of the repository.
//! - `invalid_argument` on `node`: it names a file. On `ref`: the node is the root or a
//!   group, which has no repository for the ref to apply to.
//! - `not_indexed`: the repository has not been fetched or indexed yet, or the root has
//!   no catalog yet (the notes could not be answered).
//!
//! # Already checked before `run`
//!
//! By the schema: `node` is a string (default `""`, the whole root; an empty string is
//! allowed); `ref` is a non-empty string; `budget_tokens` is 200 to 20000 (default
//! 2000); `verbosity` is set. No rule beyond the schema applies to `map`.

mod node;
mod owners;
mod tree;

use std::collections::BTreeMap;

use crate::error::{Error, Result};
use crate::history;
use crate::mcp::Ctx;
use crate::mcp::support::{Call, json_tokens, largest_fitting, resolved_ref};
use crate::mcp::types::{
    Churn, CodeLoc, LangBytes, MapResult, ModuleDegree, NodeKind, OwnerRule, Resolved, Route,
};
use crate::{syntax, vault};

use node::Node;

/// How many files `top_modules` lists at most.
pub const TOP_MODULES: usize = 20;

/// `budget_tokens` when the call gives none (tools-v2.json).
const DEFAULT_BUDGET_TOKENS: u64 = 2000;

/// No item of any list of a [`MapResult`] is shorter than this in JSON. The shortest is
/// a language entry, `{"lang":"c","bytes":1}`.
const MIN_ITEM_BYTES: u64 = 16;

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<MapResult> {
    let node = Node::parse(&ctx.root.config, call.str("node").unwrap_or(""))?;
    let given_ref = call.str("ref");
    let whole = match &node {
        Node::Root | Node::Group(_) => {
            if given_ref.is_some() {
                return Err(Error::invalid(
                    "ref",
                    "a ref applies to one repository; give a repository id, or a path inside \
                     one, as node",
                ));
            }
            above_repositories(ctx, &node, call.detailed())?
        }
        Node::Repo { repo, dir } => {
            in_repository(ctx, &node, repo, dir, given_ref, call.detailed())?
        }
    };
    let budget = call.u64("budget_tokens").unwrap_or(DEFAULT_BUDGET_TOKENS);
    cut_to_budget(whole, budget)
}

/// The vaults whose notes a node lists: those the caller reads (contract 7.3), and the
/// list the response names them in.
fn reach(ctx: &Ctx) -> (vault::Vaults, Option<Vec<String>>) {
    let vaults = ctx.vaults();
    let listed = Some(vaults.iter().map(ToString::to_string).collect());
    (vault::Vaults::Only(vaults), listed)
}

/// The catalog, which holds the notes' anchors. Without it the `notes` of a node cannot
/// be answered, and an empty list would say that there are none.
fn catalog(ctx: &mut Ctx) -> Result<&rusqlite::Connection> {
    ctx.views.catalog(&ctx.root).map_err(|e| match e {
        Error::NotIndexed(_) => Error::not_indexed(
            "the catalog has not been built yet, so the notes anchored at a node cannot be \
             listed; status reports what is indexed",
        ),
        other => other,
    })
}

// ---------------------------------------------------------------------------
// The root and the groups
// ---------------------------------------------------------------------------

/// The whole root, or a host or organisation: the repositories below it added up.
fn above_repositories(ctx: &mut Ctx, node: &Node, detailed: bool) -> Result<MapResult> {
    let prefix = node.name();
    let repos = node::repos_under(&ctx.root.config, &prefix);

    let (vaults, listed) = reach(ctx);
    let notes = vault::notes_citing_repos_in(catalog(ctx)?, &vaults, &repos)?;

    let mut totals: BTreeMap<String, (u64, u64)> = BTreeMap::new();
    for id in &repos {
        totals.insert(id.clone(), tree::repo_totals(&ctx.root, id)?);
    }
    let children = node::group_children(&ctx.root.config, &prefix, &totals);

    let mut result = MapResult {
        resolved: Vec::new(),
        node: prefix,
        kind: match node {
            Node::Root => NodeKind::Root,
            _ => NodeKind::Group,
        },
        children,
        notes,
        truncated: false,
        languages: None,
        manifests: None,
        entry_points: None,
        routes: None,
        top_modules: None,
        churn: None,
        owners: None,
        vaults: listed,
    };
    if detailed {
        let mut languages: BTreeMap<String, u64> = BTreeMap::new();
        let mut manifests: Vec<CodeLoc> = Vec::new();
        let mut entry_points: Vec<CodeLoc> = Vec::new();
        let mut routes: Vec<Route> = Vec::new();
        // In repository id order, so the three lists are by repository and then path.
        for id in &repos {
            let view = match ctx.views.repo(&ctx.root, id) {
                Ok(view) => view,
                // Not fetched or not indexed yet: it has nothing to describe, as in the
                // counts above.
                Err(Error::NotIndexed(_)) => continue,
                Err(e) => return Err(e),
            };
            let head = view.default_head();
            for entry in syntax::languages(view, head, None)? {
                *languages.entry(entry.lang).or_default() += entry.bytes;
            }
            manifests.extend(syntax::manifests(view, head, None)?);
            entry_points.extend(syntax::entry_points(view, head, None)?);
            routes.extend(syntax::routes(view, head, None)?);
        }
        let mut languages: Vec<LangBytes> = languages
            .into_iter()
            .map(|(lang, bytes)| LangBytes { lang, bytes })
            .collect();
        languages.sort_by(|a, b| b.bytes.cmp(&a.bytes).then_with(|| a.lang.cmp(&b.lang)));
        result.languages = Some(languages);
        result.manifests = Some(manifests);
        result.entry_points = Some(entry_points);
        result.routes = Some(routes);
    }
    Ok(result)
}

// ---------------------------------------------------------------------------
// A repository and its directories
// ---------------------------------------------------------------------------

/// The detailed descriptors of a repository or a directory.
struct Descriptors {
    languages: Vec<LangBytes>,
    manifests: Vec<CodeLoc>,
    entry_points: Vec<CodeLoc>,
    routes: Vec<Route>,
    top_modules: Vec<ModuleDegree>,
    churn: Churn,
    owners: Vec<OwnerRule>,
}

/// A repository (`dir` empty) or a directory inside it, at the head `given_ref` names.
fn in_repository(
    ctx: &mut Ctx,
    node: &Node,
    repo: &str,
    dir: &str,
    given_ref: Option<&str>,
    detailed: bool,
) -> Result<MapResult> {
    let (resolved, children, descriptors) = {
        let view = ctx.views.repo(&ctx.root, repo)?;
        let head = view.head(given_ref)?;
        // First of all: whether the node exists.
        let children = tree::children(&view.conn, head.ref_id, repo, dir)?;

        // `HEAD` is the first tracked ref, which is what an omitted `ref` means.
        let resolved: Resolved = resolved_ref(view, head, given_ref.unwrap_or("HEAD"))?;

        let descriptors = if detailed {
            let under = (!dir.is_empty()).then_some(dir);
            Some(Descriptors {
                languages: syntax::languages(view, head, under)?,
                manifests: syntax::manifests(view, head, under)?,
                entry_points: syntax::entry_points(view, head, under)?,
                routes: syntax::routes(view, head, under)?,
                top_modules: syntax::top_modules(view, head, under, TOP_MODULES)?,
                churn: history::churn(view, head, under)?,
                owners: owners::rules_under(history::owners(view, head)?, dir),
            })
        } else {
            None
        };
        (resolved, children, descriptors)
    };

    let (vaults, listed) = reach(ctx);
    let notes = vault::notes_citing_in(catalog(ctx)?, &vaults, repo, dir, None)?;

    let mut result = MapResult {
        resolved: vec![resolved],
        node: node.name(),
        kind: if dir.is_empty() {
            NodeKind::Repo
        } else {
            NodeKind::Dir
        },
        children,
        notes,
        truncated: false,
        languages: None,
        manifests: None,
        entry_points: None,
        routes: None,
        top_modules: None,
        churn: None,
        owners: None,
        vaults: listed,
    };
    if let Some(d) = descriptors {
        result.languages = Some(d.languages);
        result.manifests = Some(d.manifests);
        result.entry_points = Some(d.entry_points);
        result.routes = Some(d.routes);
        result.top_modules = Some(d.top_modules);
        result.churn = Some(d.churn);
        result.owners = Some(d.owners);
    }
    Ok(result)
}

// ---------------------------------------------------------------------------
// The budget
// ---------------------------------------------------------------------------

fn len_of<T>(list: &Option<Vec<T>>) -> usize {
    list.as_ref().map_or(0, Vec::len)
}

/// The length of the longer of the two lists every answer has: `children` and `notes`.
fn longest_main(whole: &MapResult) -> usize {
    whole.children.len().max(whole.notes.len())
}

/// The length of the longest list that only `detailed` adds.
fn longest_detail(whole: &MapResult) -> usize {
    [
        len_of(&whole.languages),
        len_of(&whole.manifests),
        len_of(&whole.entry_points),
        len_of(&whole.routes),
        len_of(&whole.top_modules),
        len_of(&whole.owners),
    ]
    .into_iter()
    .max()
    .unwrap_or(0)
}

fn first<T: Clone>(list: &[T], n: usize) -> Vec<T> {
    list[..n.min(list.len())].to_vec()
}

/// `whole` with `children` and `notes` cut to their first `main` items and every list
/// of `detailed` to its first `detail` items, and `truncated` saying whether that left
/// anything out.
fn cut(whole: &MapResult, main: usize, detail: usize) -> MapResult {
    fn some<T: Clone>(list: &Option<Vec<T>>, n: usize) -> Option<Vec<T>> {
        list.as_ref().map(|list| first(list, n))
    }
    MapResult {
        resolved: whole.resolved.clone(),
        node: whole.node.clone(),
        kind: whole.kind,
        children: first(&whole.children, main),
        notes: first(&whole.notes, main),
        truncated: main < longest_main(whole) || detail < longest_detail(whole),
        languages: some(&whole.languages, detail),
        manifests: some(&whole.manifests, detail),
        entry_points: some(&whole.entry_points, detail),
        routes: some(&whole.routes, detail),
        top_modules: some(&whole.top_modules, detail),
        churn: whole.churn.clone(),
        owners: some(&whole.owners, detail),
        vaults: whole.vaults.clone(),
    }
}

/// Cuts a response to `budget_tokens` (see the file header): first the largest number
/// of `children` and `notes` that fits with the lists of `detailed` empty, then, with
/// those kept, the largest number of items of each `detailed` list that still fits.
///
/// The children are what `map` is asked for, so they come first. Cutting every list to
/// one length left a `detailed` call with a small budget with no children at all: one
/// item of each of eight lists was already over the budget.
fn cut_to_budget(whole: MapResult, budget_tokens: u64) -> Result<MapResult> {
    if json_tokens(&whole)? <= budget_tokens {
        return Ok(whole);
    }
    // A list of more items than this is over the budget by itself, so there is no need
    // to try: it keeps the search from copying a directory of a hundred thousand files.
    let most = usize::try_from(budget_tokens.saturating_mul(4) / MIN_ITEM_BYTES)
        .unwrap_or(usize::MAX)
        .saturating_add(1);
    let main = largest_fitting(longest_main(&whole).min(most), |n| {
        Ok(json_tokens(&cut(&whole, n, 0))? <= budget_tokens)
    })?;
    let detail = largest_fitting(longest_detail(&whole).min(most), |n| {
        Ok(json_tokens(&cut(&whole, main, n))? <= budget_tokens)
    })?;
    Ok(cut(&whole, main, detail))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::{MapChild, NoteLoc};
    use crate::util::Oid;

    fn child(i: usize) -> MapChild {
        MapChild {
            node: format!("example.test/acme/payments/src/file-{i:05}.rs"),
            kind: NodeKind::File,
            files: 1,
            bytes: 1000 + i as u64,
        }
    }

    fn note(i: usize) -> NoteLoc {
        NoteLoc {
            vault: String::new(),
            note: format!("projects/note-{i:03}.md"),
            checksum: format!("sha256:{}", "ab".repeat(32)),
            lines: Some([i as u32 + 1, i as u32 + 1]),
            line_id: Some("7eb7bae91f7a".into()),
        }
    }

    fn response(children: usize, notes: usize, languages: Option<usize>) -> MapResult {
        MapResult {
            vaults: None,
            resolved: vec![Resolved {
                input: "HEAD".into(),
                as_: crate::mcp::types::ResolvedAs::Ref,
                repo: "example.test/acme/payments".into(),
                ref_: "refs/heads/main".into(),
                commit: Oid::from_bytes(&[7; 20]).unwrap(),
                commit_time: "2026-11-30T22:14:05Z".into(),
            }],
            node: "example.test/acme/payments/src".into(),
            kind: NodeKind::Dir,
            children: (0..children).map(child).collect(),
            notes: (0..notes).map(note).collect(),
            truncated: false,
            languages: languages.map(|n| {
                (0..n)
                    .map(|i| LangBytes {
                        lang: format!("lang{i}"),
                        bytes: 10,
                    })
                    .collect()
            }),
            manifests: None,
            entry_points: None,
            routes: None,
            top_modules: None,
            churn: languages.map(|_| Churn {
                days: 90,
                commits: 3,
                authors: 2,
            }),
            owners: None,
        }
    }

    #[test]
    fn a_response_within_the_budget_is_returned_whole() {
        let whole = response(5, 2, Some(3));
        let out = cut_to_budget(whole.clone(), 2000).unwrap();
        assert_eq!(out, whole);
        assert!(!out.truncated);
        // Exactly at the budget is within it.
        let exact = json_tokens(&whole).unwrap();
        assert_eq!(cut_to_budget(whole.clone(), exact).unwrap(), whole);
        assert!(cut_to_budget(whole, exact - 1).unwrap().truncated);
    }

    #[test]
    fn children_and_notes_are_cut_first_and_the_detailed_lists_get_what_is_left() {
        let whole = response(400, 30, Some(8));
        for budget in [200u64, 201, 350, 777, 2000, 5000, 20000] {
            let out = cut_to_budget(whole.clone(), budget).unwrap();
            let size = json_tokens(&out).unwrap();
            let kept = out.children.len();
            if kept == 400 && out.languages.as_deref().map(<[_]>::len) == Some(8) {
                assert!(!out.truncated, "budget {budget}");
                assert_eq!(out, whole);
                continue;
            }
            assert!(out.truncated, "budget {budget}");
            assert!(size <= budget, "budget {budget}: {size} tokens");
            // The first items of each list.
            assert_eq!(out.children, whole.children[..kept]);
            assert_eq!(out.notes, whole.notes[..kept.min(30)]);
            let languages = out.languages.as_deref().unwrap();
            assert_eq!(
                languages,
                &whole.languages.as_deref().unwrap()[..languages.len()]
            );
            // What is never cut.
            assert_eq!(out.resolved, whole.resolved);
            assert_eq!(out.churn, whole.churn);
            assert_eq!(
                (out.node.as_str(), out.kind),
                (whole.node.as_str(), whole.kind)
            );
            // One more child would not fit even with no detailed list at all, and one
            // more item of the detailed lists would not fit beside the children kept.
            if kept < 400 {
                assert!(
                    json_tokens(&cut(&whole, kept + 1, 0)).unwrap() > budget,
                    "budget {budget} keeps {kept}"
                );
            }
            if languages.len() < 8 {
                assert!(
                    json_tokens(&cut(&whole, kept, languages.len() + 1)).unwrap() > budget,
                    "budget {budget} keeps {} languages",
                    languages.len()
                );
            }
            // The same call keeps the same items.
            assert_eq!(cut_to_budget(whole.clone(), budget).unwrap(), out);
        }
    }

    /// The smallest budget at `detailed`: one item of each of the detailed lists is
    /// already more than the budget. The children must still be there.
    #[test]
    fn a_small_budget_at_detailed_still_lists_children() {
        let mut whole = response(40, 0, Some(12));
        let loc = |i: usize| crate::mcp::types::CodeLoc {
            repo: "example.test/acme/payments".into(),
            path: format!(
                "services/billing/{}module-{i:02}/Cargo.toml",
                "deeper/".repeat(40)
            ),
            commit: Oid::from_bytes(&[7; 20]).unwrap(),
            lines: None,
            symbol: None,
        };
        whole.manifests = Some((0..12).map(loc).collect());
        whole.entry_points = Some((0..12).map(loc).collect());
        let one_of_each = cut(&whole, 1, 1);
        assert!(
            json_tokens(&one_of_each).unwrap() > 200,
            "the case the old cut emptied"
        );
        let out = cut_to_budget(whole.clone(), 200).unwrap();
        assert!(out.truncated);
        assert!(
            !out.children.is_empty(),
            "children come before the detailed lists"
        );
        assert!(json_tokens(&out).unwrap() <= 200);
        assert_eq!(out.children, whole.children[..out.children.len()]);
    }

    #[test]
    fn a_cut_that_only_shortens_a_short_list_is_flagged() {
        // Three children and many notes: the children fit whole, the notes do not.
        let whole = response(3, 300, None);
        let out = cut_to_budget(whole.clone(), 400).unwrap();
        assert!(out.truncated);
        assert_eq!(out.children.len(), 3);
        assert!(out.notes.len() < 300 && out.notes.len() > 3);
        assert!(json_tokens(&out).unwrap() <= 400);
        assert!(out.languages.is_none() && out.churn.is_none());
    }

    #[test]
    fn fixed_fields_over_the_budget_come_back_with_empty_lists() {
        let mut whole = response(50, 5, Some(4));
        whole.node = format!("example.test/acme/payments/{}", "deep/".repeat(200));
        let out = cut_to_budget(whole.clone(), 200).unwrap();
        assert!(out.truncated);
        assert!(out.children.is_empty() && out.notes.is_empty());
        assert_eq!(out.languages.as_deref(), Some(&[][..]));
        assert_eq!(out.node, whole.node);
        assert!(json_tokens(&out).unwrap() > 200);
    }

    #[test]
    fn the_search_never_tries_a_list_that_cannot_fit() {
        // Far more children than any budget holds: the cut is found from the cap down.
        let whole = response(60_000, 0, None);
        let out = cut_to_budget(whole.clone(), 20_000).unwrap();
        assert!(out.truncated);
        assert!(json_tokens(&out).unwrap() <= 20_000);
        let kept = out.children.len();
        assert!(kept > 500 && kept < 60_000, "{kept}");
        assert!(json_tokens(&cut(&whole, kept + 1, 0)).unwrap() > 20_000);
        // The bound the cap rests on.
        let smallest = serde_json::to_vec(&LangBytes {
            lang: "c".into(),
            bytes: 1,
        })
        .unwrap();
        assert!(smallest.len() as u64 >= MIN_ITEM_BYTES);
        assert_eq!(longest_main(&whole), 60_000);
        assert_eq!(longest_main(&response(0, 0, None)), 0);
        assert_eq!(longest_detail(&response(0, 0, Some(3))), 3);
    }
}
