//! `search`: ranked hits over code, notes, commit messages and diffs.
//!
//! # What `run` returns
//!
//! [`SearchResult`]: `resolved`, `more`, `cursor`, and either `hits` ([`Hit`], each with
//! a [`Loc`] and its `scope`) or, when `group_by` is given, `groups` ([`Group`]) in
//! place of `hits`; `skipped` ([`Skipped`]) names every scope a given filter could not
//! match. `text`, `signature`, `line` and `commit` of a hit only at `detailed`.
//! `unindexed` ([`Unindexed`]) names what a glob or the default selected and no index
//! could answer for yet; `partial` ([`PartialScan`]) names each scan of commits or
//! diffs that stopped at its limit on work, and the note where the notes search stopped
//! when it met more than [`vault::NOTE_SEARCH_MAX_HITS`] hits; `match: "partial"` and
//! `words` mark an answer of partial matches (below).
//!
//! # Partial matches
//!
//! A `words` query of two or more different words, without `group_by`, that finds no
//! hit in any scope (and no scan was cut) is asked again of the notes alone, for the
//! lines and titles that hold at least half of its words ([`vault::search_partial_ranking`]).
//! If there are any, they are the hits, each with `matched` (the words it holds), the
//! answer says `match: "partial"` and `words` (the words of the query), and the order
//! is most words first. The vaults are those already searched, so a partial match is
//! never outside the caller's reach. Code, commits and diffs are not asked again: a
//! line of code holding a few common words is noise, and a word too short for the
//! trigram index would make it a scan of every file.
//!
//! # Where the hits come from
//!
//! | Scope | Module | A hit is |
//! |---|---|---|
//! | `code` | [`crate::text`]: `collect` per repository, one `rank` over all of them | a matching line of a file at the searched commit |
//! | `notes` | [`crate::vault::search_ranking`], which keeps each hit in a few bytes; [`crate::vault::search_build`] builds the hits of the page only | an observation line, a line of a source, or a note whose title matches |
//! | `commits` | [`crate::history::search_scan`] | a commit on the ref's first-parent chain whose message matches |
//! | `diffs` | the same scan | such a commit whose diff adds or removes a matching line |
//!
//! # One list out of four
//!
//! Each scope scores in its own unit (a BM25 over lines, a BM25 over the notes searched, a count of
//! lines), so the raw numbers cannot be compared. The score of a hit in the response is
//! its raw score divided by the best raw score of its scope in this call, rounded to
//! four decimals: 1 is the best hit of each scope, and 0.5 a hit half as strong as the
//! best of its own scope. The merged list is in the contract's order (3.2): score
//! descending, then repository, vault, path and line ascending. A note has no
//! repository and sorts before any; code and commits have no vault; a commit has no
//! path and no line. What is still equal after that
//! goes by scope (`code`, `notes`, `commits`, `diffs`) and then by the order the scope's
//! own module gave, which for commits is newest first.
//!
//! The whole list is computed on every call and a page is cut from it, so an offset
//! means the same thing on every page for as long as the heads stand still.
//!
//! # Filters, and what is skipped
//!
//! The table of contract section 3, as it is applied here. A dash means the scope has no
//! such attribute: the scope is not searched, and the response names the pair under
//! `skipped`.
//!
//! | Filter | `code` | `notes` | `commits`, `diffs` |
//! |---|---|---|---|
//! | `repo`, `ref` | the repositories and the tracked ref searched | - | the same |
//! | `vault` | - | the vaults searched, among those the caller reads | - |
//! | `lang` | `blob.lang` | - | - |
//! | `path` | repository path | vault path | a changed path |
//! | `kind` | lines that define a symbol of that kind | lines of that category | - |
//! | `author` | - | the line's author; `author.person` is a dash | the commit; `author.id` and `author.principal` are dashes |
//! | `since`, `until` | - | the line's own date; a dash unless the value is a date | the commit range |
//! | `as_of` | the tree at that commit | lines valid on that date; a dash unless the value is a date | - |
//! | `group_by` | `repo`, `path`, `lang`, `kind` | `path`, `kind`, `author` | `repo`, `path`, `author` |
//!
//! # Vaults (contract 7.3, 7.6)
//!
//! Notes are searched in the vaults the caller reads ([`Ctx::vaults`]), narrowed by
//! `vault` when it is given; a pattern that matches none of them, a vault the caller
//! does not read among them, matches nothing and is no error, so that the answer is the
//! same for a vault that exists and one that does not. A response that searched notes
//! lists the vaults it searched under `vaults`.
//!
//! # `resolved`
//!
//! One entry per repository for each of `since`, `until`, `as_of` and `ref` that was
//! given and that the repository could resolve, in that order of arguments. A
//! repository that a glob or the default selected and that does not track `ref` is left
//! out; the `ref` entries are the repositories that answered.
//!
//! # Errors
//!
//! - `invalid_argument` on `query`: a regular expression that does not compile, or a
//!   `words` query with no word. On `cursor`: not a cursor of this call.
//! - `not_found`: an entry of `repo` without `*` that names no configured repository; a
//!   `ref` that a repository named outright, or every selected repository, does not
//!   track; a `since`, `until` or `as_of` that is not a date and that no selected
//!   repository has as a commit or a ref.
//! - `not_indexed`: a repository named in `repo` that has no index yet; `scope` naming
//!   `notes` before the vault was indexed; a `since` or `until` commit no tracked ref
//!   reaches; a call that found nothing, not even a partial match, while a repository
//!   that a glob or the default selected, or the vault under the default scope, has no
//!   index yet (an answer with hits is given from what is indexed, and names the rest
//!   under `unindexed`). A scan of commits or diffs that hit its cap on work is no
//!   error: its hits are served and `partial` says where it stopped.
//! - `cursor_expired`: an indexed head moved since the cursor was issued.
//!
//! The guesses made here are in `docs/ASSUMPTIONS.md`, under "The `search` tool".
//!
//! # Already checked before `run`
//!
//! By the schema ([`crate::mcp::schema`]), with defaults filled in: `query` is present
//! and not empty; `mode`, `scope`, `case_sensitive`, `group_by`, `limit` and `verbosity`
//! hold one of their values; `repo`, `lang` and `kind` are non-empty lists of non-empty
//! strings; `ref`, `path`, `since`, `until`, `as_of` and `cursor` are non-empty strings;
//! `author` is an object with at least one known key. No rule beyond the schema applies.

use std::collections::BTreeMap;

use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::history::{self, CommitQuery};
use crate::mcp::Ctx;
use crate::mcp::cursor::{CursorScope, HeadKey, Position};
use crate::mcp::support::{
    Bound, Call, ResolvedSet, WHEN_AS_OF, WHEN_REF, WHEN_SINCE, WHEN_UNTIL, WhenArg, expand_repos,
    found_nothing_yet, page, resolved_ref,
};
use crate::mcp::types::{
    AuthorFilter, Group, Hit, Loc, PartialScan, Scope, SearchResult, Skipped, Unindexed,
};
use crate::store::{Head, find_head};
use crate::text::rank::NO_GROUP;
use crate::text::{self, CodeQuery, CodeSearch, GroupBy, Pattern, Ranked, SearchMode};
use crate::util::{NoteDate, Oid, PathGlob, WhenDate, repo_glob_match, score_share};
use crate::vault::{self, NoteQuery, NoteRanking, Vaults};

/// How often a call starts over when an index file changes under it before it gives
/// up. The indexer writes on its own thread, so a head can move between the search of
/// a repository and the reading of its hits.
const ATTEMPTS: usize = 3;

/// The key of a group whose hits lack the attribute: a file with no recognised
/// language, a line that defines nothing, a note hit that is not an observation line,
/// a commit that changed no path. Empty, because no real key is.
const NO_KEY: &str = "";

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<SearchResult> {
    let plan = Plan::of(call)?;
    for _ in 0..ATTEMPTS {
        if let Some(result) = attempt(ctx, call, &plan)? {
            return Ok(result);
        }
    }
    Err(Error::not_indexed(
        "the index changed under this search several times in a row; make the call again",
    ))
}

// ---------------------------------------------------------------------------
// The call, read once
// ---------------------------------------------------------------------------

/// `group_by` of tools-v2.json.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Grouping {
    Repo,
    Path,
    Lang,
    Kind,
    Author,
}

impl Grouping {
    fn parse(s: &str) -> Option<Grouping> {
        match s {
            "repo" => Some(Grouping::Repo),
            "path" => Some(Grouping::Path),
            "lang" => Some(Grouping::Lang),
            "kind" => Some(Grouping::Kind),
            "author" => Some(Grouping::Author),
            _ => None,
        }
    }

    /// Whether the hits of `scope` have the attribute: the filter table of contract
    /// section 3, read for grouping.
    fn applies(self, scope: Scope) -> bool {
        match self {
            Grouping::Path => true,
            Grouping::Repo => scope != Scope::Notes,
            Grouping::Lang => scope == Scope::Code,
            Grouping::Kind => matches!(scope, Scope::Code | Scope::Notes),
            Grouping::Author => scope != Scope::Code,
        }
    }
}

/// A `When` argument as notes read it: the day it names.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum NoteWhen {
    /// The argument was not given.
    Absent,
    /// A date, or the day of an RFC 3339 time in UTC.
    Day(NoteDate),
    /// A commit id or a ref name, which says nothing about a note line.
    NotADate,
}

impl NoteWhen {
    fn of(input: Option<&str>) -> NoteWhen {
        match input.map(|text| WhenDate::parse(text.trim())) {
            None => NoteWhen::Absent,
            Some(Some(WhenDate::Date(day))) => NoteWhen::Day(day),
            Some(Some(WhenDate::Time(unix))) => NoteWhen::Day(NoteDate::from_unix(unix)),
            Some(None) => NoteWhen::NotADate,
        }
    }

    fn day(self) -> Option<NoteDate> {
        match self {
            NoteWhen::Day(day) => Some(day),
            _ => None,
        }
    }
}

/// Everything the arguments say, before any index is opened.
struct Plan {
    pattern: Pattern,
    detailed: bool,
    limit: usize,
    group_by: Option<Grouping>,
    repos: Option<Vec<String>>,
    vaults: Option<Vec<String>>,
    ref_name: Option<String>,
    path: Option<String>,
    langs: Vec<String>,
    kinds: Vec<String>,
    author: Option<AuthorFilter>,
    since: Option<String>,
    until: Option<String>,
    as_of: Option<String>,
    note_since: NoteWhen,
    note_until: NoteWhen,
    note_as_of: NoteWhen,
    /// The scopes that are searched: those asked for, less the skipped ones.
    code: bool,
    notes: bool,
    commits: bool,
    diffs: bool,
    /// Whether the caller wrote `scope` out, and so asked for each scope by name.
    scope_given: bool,
    skipped: Vec<Skipped>,
}

impl Plan {
    fn of(call: &Call<'_>) -> Result<Plan> {
        let pattern = Pattern {
            query: call.string("query").unwrap_or_default(),
            mode: call
                .str("mode")
                .and_then(SearchMode::parse)
                .unwrap_or_default(),
            case_sensitive: call.bool("case_sensitive").unwrap_or(false),
        };
        // Whether the query can be run at all is known before anything is opened.
        pattern.regexes()?;

        let named = call
            .strings("scope")
            .unwrap_or_else(|| vec!["code".to_string(), "notes".to_string()]);
        let author = call.author_filter()?;
        let group_by = call.str("group_by").and_then(Grouping::parse);
        let mut plan = Plan {
            pattern,
            detailed: call.detailed(),
            limit: call.limit(),
            group_by,
            repos: call.strings("repo"),
            vaults: call.strings("vault"),
            ref_name: call.string("ref"),
            path: call.string("path"),
            langs: call.strings("lang").unwrap_or_default(),
            kinds: call.strings("kind").unwrap_or_default(),
            author,
            since: call.string("since"),
            until: call.string("until"),
            as_of: call.string("as_of"),
            note_since: NoteWhen::of(call.str("since")),
            note_until: NoteWhen::of(call.str("until")),
            note_as_of: NoteWhen::of(call.str("as_of")),
            code: false,
            notes: false,
            commits: false,
            diffs: false,
            scope_given: call.was_given("scope"),
            skipped: Vec::new(),
        };
        // In the contract's order of scopes, whatever order the caller wrote.
        for scope in Scope::ALL {
            if !named.iter().any(|name| name == scope.as_str()) {
                continue;
            }
            let unmatched = plan.unmatched(*scope);
            if unmatched.is_empty() {
                match scope {
                    Scope::Code => plan.code = true,
                    Scope::Notes => plan.notes = true,
                    Scope::Commits => plan.commits = true,
                    Scope::Diffs => plan.diffs = true,
                }
            }
            for filter in unmatched {
                plan.skipped.push(Skipped {
                    scope: scope.as_str().to_string(),
                    filter: filter.to_string(),
                });
            }
        }
        Ok(plan)
    }

    /// The given filters that nothing in `scope` can match, in the order of the
    /// contract's table, with `group_by` last.
    fn unmatched(&self, scope: Scope) -> Vec<&'static str> {
        let mut out = Vec::new();
        let mut dash = |given: bool, filter: &'static str| {
            if given {
                out.push(filter);
            }
        };
        match scope {
            Scope::Code => {
                dash(self.vaults.is_some(), "vault");
                dash(self.author.is_some(), "author");
                dash(self.since.is_some(), "since");
                dash(self.until.is_some(), "until");
            }
            Scope::Notes => {
                dash(self.repos.is_some(), "repo");
                dash(self.ref_name.is_some(), "ref");
                dash(!self.langs.is_empty(), "lang");
                // A note line has no person: that is a commit's author after mailmap.
                dash(
                    self.author.as_ref().is_some_and(|a| a.person.is_some()),
                    "author.person",
                );
                dash(self.note_since == NoteWhen::NotADate, "since");
                dash(self.note_until == NoteWhen::NotADate, "until");
                dash(self.note_as_of == NoteWhen::NotADate, "as_of");
            }
            Scope::Commits | Scope::Diffs => {
                dash(self.vaults.is_some(), "vault");
                dash(!self.langs.is_empty(), "lang");
                dash(!self.kinds.is_empty(), "kind");
                // `author.id` and `author.principal` describe authors of note lines.
                if let Some(field) = self
                    .author
                    .as_ref()
                    .and_then(history::author_filter_unsupported)
                {
                    dash(true, field);
                }
                dash(self.as_of.is_some(), "as_of");
            }
        }
        dash(self.group_by.is_some_and(|g| !g.applies(scope)), "group_by");
        out
    }

    fn uses_repos(&self) -> bool {
        self.code || self.commits || self.diffs
    }
}

// ---------------------------------------------------------------------------
// One attempt
// ---------------------------------------------------------------------------

/// One hit of the merged list, before its page is known.
struct Entry {
    /// The raw score of the scope's module, then the score of the response.
    score: f64,
    scope: Scope,
    /// Place in the scope's own order.
    seq: usize,
    item: Item,
}

enum Item {
    /// A line of `searches[ranked.search]`; its `Hit` is built for the page only.
    Code(Ranked),
    /// Hit `i` of the notes ranking; its `Hit` is built for the page only.
    Note(usize),
    /// A hit a module already built.
    Ready(Box<Hit>),
}

impl Entry {
    /// Repository, vault, path and line: what the contract orders equal scores by. A
    /// note has no repository, code and a commit no vault, a commit no path and no line.
    fn place<'a>(
        &'a self,
        searches: &'a [CodeSearch],
        notes: Option<&'a NoteRanking>,
    ) -> (&'a str, &'a str, &'a str, u32) {
        let first = |lines: &Option<[u32; 2]>| lines.map_or(0, |l| l[0]);
        match &self.item {
            Item::Code(ranked) => {
                let search = &searches[ranked.search];
                let file = &search.files[ranked.file];
                (&search.repo, "", &file.path, file.lines[ranked.line].line)
            }
            Item::Note(i) => {
                let (vault, path, line) = notes.expect("a notes hit has its ranking").place(*i);
                ("", vault, path, line)
            }
            Item::Ready(hit) => match &hit.loc {
                Loc::Code(loc) => (&loc.repo, "", &loc.path, first(&loc.lines)),
                Loc::Commit(loc) => (&loc.repo, "", "", 0),
                Loc::Note(loc) => ("", &loc.vault, &loc.note, first(&loc.lines)),
            },
        }
    }
}

/// Replaces the raw scores of one scope's entries by their share of the scope's best
/// ([`score_share`]). A scope whose best score is not positive has nothing to divide
/// by: all its hits score 1. Notes hits come from the vault with their share already
/// ([`vault::search_ranking`]).
fn normalise(entries: &mut [Entry]) {
    let best = entries
        .iter()
        .map(|e| e.score)
        .filter(|s| s.is_finite())
        .fold(0.0_f64, f64::max);
    for entry in entries {
        entry.score = score_share(entry.score, best);
    }
}

/// Adds `n` to the count of group `key`. Nothing found is not a group: a key is only
/// made for a count above zero.
fn count(groups: &mut BTreeMap<String, u64>, key: &str, n: u64) {
    if n > 0 {
        *groups.entry(key.to_string()).or_default() += n;
    }
}

/// The `partial` entry of a notes search that stopped at its budget, naming the note.
fn notes_stop(ranking: &NoteRanking) -> Option<PartialScan> {
    ranking.stopped().map(|(vault, note)| PartialScan {
        repo: None,
        stopped_at: None,
        vault: Some(vault.to_string()),
        note: Some(note.to_string()),
    })
}

/// The commit of a hit of scope `commits` or `diffs`.
fn commit_of(hit: &Hit) -> Option<Oid> {
    match &hit.loc {
        Loc::Commit(loc) => Some(loc.commit),
        _ => None,
    }
}

/// Runs the call once. `None` when an index file changed between the search of a
/// repository and the reading of its hits; the caller starts over.
fn attempt(ctx: &mut Ctx, call: &Call<'_>, plan: &Plan) -> Result<Option<SearchResult>> {
    // A repository id that is not configured is `not_found`, whatever the scopes.
    let selected = expand_repos(&ctx.root.config, plan.repos.as_deref())?;
    // The entries of `repo` that name one repository instead of matching several.
    let named: Vec<&str> = plan
        .repos
        .iter()
        .flatten()
        .filter(|pattern| !pattern.contains('*'))
        .map(String::as_str)
        .collect();
    let is_named = |id: &str| named.iter().any(|name| repo_glob_match(name, id));

    let mut heads: Vec<HeadKey> = Vec::new();
    let mut resolved = ResolvedSet::new();
    let mut since = WhenArg::new(WHEN_SINCE, "since", plan.since.as_deref());
    let mut until = WhenArg::new(WHEN_UNTIL, "until", plan.until.as_deref());
    let mut as_of = WhenArg::new(WHEN_AS_OF, "as_of", plan.as_of.as_deref());
    // Per repository searched for code: the head it was searched at, and what was found.
    let mut code_heads: Vec<Head> = Vec::new();
    let mut searches: Vec<CodeSearch> = Vec::new();
    let mut commit_hits: Vec<Hit> = Vec::new();
    let mut diff_hits: Vec<Hit> = Vec::new();
    let mut groups: BTreeMap<String, u64> = BTreeMap::new();
    // What a glob or the default selected and no index can answer for yet.
    let mut unindexed: Vec<String> = Vec::new();
    let mut vault_unindexed = false;
    let mut partial: Vec<PartialScan> = Vec::new();
    // Compiled once for the call, not once per path.
    let path_glob = plan.path.as_deref().map(PathGlob::new);

    if plan.uses_repos() {
        let (mut indexed, mut tracking) = (0usize, 0usize);
        for id in &selected {
            let view = match ctx.views.repo(&ctx.root, id) {
                Ok(view) => view,
                // Not fetched or not indexed yet, and not asked for by name: `status`
                // reports it, and the search covers what there is. Should that turn
                // out to be nothing, the call says so instead of answering "no hits".
                Err(Error::NotIndexed(_)) if !is_named(id) => {
                    unindexed.push(id.clone());
                    continue;
                }
                Err(e) => return Err(e),
            };
            indexed += 1;
            // `ref` is a condition on hits: a repository that does not track it has
            // none at it.
            let Some(head) = find_head(&view.heads, plan.ref_name.as_deref()) else {
                // A repository asked for by name must answer, as in `symbol` and
                // `history`; one a glob or the default brought in is left out, and
                // `resolved` lists the ones that answered.
                if is_named(id) {
                    return Err(Error::not_found(format!(
                        "repository {id} does not track ref {}",
                        plan.ref_name.as_deref().unwrap_or("HEAD")
                    )));
                }
                continue;
            };
            tracking += 1;
            heads.push(HeadKey::new(id.clone(), head.ref_name.clone(), head.commit));
            // Which repositories answered for the ref, and at which commit.
            if let Some(input) = plan.ref_name.as_deref() {
                resolved.add(WHEN_REF, resolved_ref(view, head, input)?);
            }

            if plan.code {
                let at = as_of.resolve(view, head, &mut resolved)?;
                if at != Bound::Nothing {
                    let found = text::collect(
                        view,
                        head,
                        &CodeQuery {
                            pattern: plan.pattern.clone(),
                            path: plan.path.clone(),
                            langs: plan.langs.clone(),
                            kinds: plan.kinds.clone(),
                            as_of: at.commit(),
                            limit: 0,
                            detailed: plan.detailed,
                        },
                    )?;
                    code_heads.push(head.clone());
                    searches.push(found);
                }
            }

            if plan.commits || plan.diffs {
                // Both are resolved before either is used, so that `resolved` lists
                // both whatever the other came to.
                let from = since.resolve(view, head, &mut resolved)?;
                let to = until.resolve(view, head, &mut resolved)?;
                if from == Bound::Nothing || to == Bound::Nothing {
                    continue;
                }
                let scan = history::search_scan(
                    view,
                    head,
                    &CommitQuery {
                        pattern: plan.pattern.clone(),
                        messages: plan.commits,
                        diffs: plan.diffs,
                        path: plan.path.clone(),
                        author: plan.author.clone(),
                        since: from.commit(),
                        until: to.commit(),
                        // Every hit: the merge and the page are made here.
                        limit: usize::MAX,
                        // Grouping by path needs the changed paths of each commit; any
                        // other count needs no detail at all.
                        detailed: match plan.group_by {
                            None => plan.detailed,
                            Some(by) => by == Grouping::Path,
                        },
                    },
                )?;
                // A scan cut at its limit on work: what it found is served, and the
                // answer says where it stopped (rule 5).
                if scan.truncated {
                    partial.push(PartialScan {
                        repo: Some(id.clone()),
                        stopped_at: scan.resume,
                        vault: None,
                        note: None,
                    });
                }
                match plan.group_by {
                    None => {
                        for hit in scan.items {
                            match hit.scope {
                                Scope::Diffs => diff_hits.push(hit),
                                _ => commit_hits.push(hit),
                            }
                        }
                    }
                    Some(Grouping::Repo) => count(&mut groups, id, scan.items.len() as u64),
                    Some(Grouping::Path) => {
                        for hit in &scan.items {
                            let files = hit.commit.as_ref().and_then(|c| c.files.as_ref());
                            let mut any = false;
                            for file in files.into_iter().flatten() {
                                if path_glob
                                    .as_ref()
                                    .is_none_or(|glob| glob.matches(&file.path))
                                {
                                    count(&mut groups, &file.path, 1);
                                    any = true;
                                }
                            }
                            if !any {
                                count(&mut groups, NO_KEY, 1);
                            }
                        }
                    }
                    Some(Grouping::Author) => {
                        let commits: Vec<Oid> = scan.items.iter().filter_map(commit_of).collect();
                        for key in history::author_keys(view, head, &commits)? {
                            count(&mut groups, &key, 1);
                        }
                    }
                    // `lang` and `kind`: the scope was skipped.
                    Some(Grouping::Lang | Grouping::Kind) => {}
                }
            }
        }
        if let Some(wanted) = &plan.ref_name
            && indexed > 0
            && tracking == 0
        {
            return Err(Error::not_found(format!(
                "no selected repository tracks ref {wanted}"
            )));
        }
        since.check()?;
        until.check()?;
        as_of.check()?;
    }

    let scope = CursorScope::new(call.tool.name(), call.args, &heads);
    let offset = match call.cursor() {
        Some(text) => usize::try_from(scope.decode(text)?.offset).unwrap_or(usize::MAX),
        None => 0,
    };
    let next = |served: usize| scope.encode(&Position::at(offset.saturating_add(served) as u64));

    // The notes hits in compact form: only those of the page are built, below.
    let mut note_ranking: Option<NoteRanking> = None;
    let mut searched_vaults: Option<Vec<String>> = None;
    // The notes query, kept for a search of partial matches when nothing matched.
    let mut note_query: Option<NoteQuery> = None;
    if plan.notes {
        let vaults: Vec<VaultId> = ctx
            .vaults()
            .into_iter()
            .filter(|v| {
                let id = v.to_string();
                plan.vaults
                    .as_ref()
                    .is_none_or(|patterns| patterns.iter().any(|p| repo_glob_match(p, &id)))
            })
            .collect();
        searched_vaults = Some(vaults.iter().map(VaultId::to_string).collect());
        let query = NoteQuery {
            pattern: plan.pattern.clone(),
            vaults: Vaults::Only(vaults),
            path: plan.path.clone(),
            kinds: plan.kinds.clone(),
            author: plan.author.clone(),
            since: plan.note_since.day(),
            until: plan.note_until.day(),
            as_of: plan.note_as_of.day(),
            // 0 means every hit.
            limit: 0,
            detailed: plan.detailed,
        };
        match ctx.views.catalog(&ctx.root) {
            Ok(catalog) => match plan.group_by {
                None => {
                    let ranking = vault::search_ranking(catalog, &ctx.root, &query)?;
                    if let Some(stopped) = notes_stop(&ranking) {
                        partial.push(stopped);
                    }
                    note_ranking = Some(ranking);
                    note_query = Some(query);
                }
                Some(by) => {
                    let by = match by {
                        Grouping::Path => "path",
                        Grouping::Kind => "kind",
                        _ => "author",
                    };
                    for group in vault::search_groups(catalog, &ctx.root, &query, by)? {
                        count(&mut groups, &group.key, group.count);
                    }
                }
            },
            // Before the first sync there is no catalog. A caller that named `notes`
            // is told; the default scope covers what there is.
            Err(Error::NotIndexed(_)) if !plan.scope_given => vault_unindexed = true,
            Err(e) => return Err(e),
        }
    }

    let skipped = (!plan.skipped.is_empty()).then(|| plan.skipped.clone());
    let unindexed_field = (!unindexed.is_empty() || vault_unindexed).then(|| Unindexed {
        repos: unindexed.clone(),
        notes: vault_unindexed,
    });
    let mut partial = (!partial.is_empty()).then_some(partial);

    if let Some(by) = plan.group_by {
        let by_code = match by {
            Grouping::Repo => Some(GroupBy::Repo),
            Grouping::Path => Some(GroupBy::Path),
            Grouping::Lang => Some(GroupBy::Lang),
            Grouping::Kind => Some(GroupBy::Kind),
            Grouping::Author => None,
        };
        if let Some(by_code) = by_code {
            for group in text::groups(&searches, by_code) {
                // The text module's word for "no language" and "defines nothing".
                let absent =
                    matches!(by_code, GroupBy::Lang | GroupBy::Kind) && group.key == NO_GROUP;
                count(
                    &mut groups,
                    if absent { NO_KEY } else { &group.key },
                    group.count,
                );
            }
        }
        let mut all: Vec<Group> = groups
            .into_iter()
            .map(|(key, count)| Group { key, count })
            .collect();
        if all.is_empty() && partial.is_none() && (!unindexed.is_empty() || vault_unindexed) {
            return Err(found_nothing_yet(
                "nothing matched",
                &unindexed,
                vault_unindexed,
            ));
        }
        // Contract 3.2: count descending, then key ascending.
        all.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.key.cmp(&b.key)));
        let (groups, more) = page(all, offset, plan.limit);
        return Ok(Some(SearchResult {
            resolved: resolved.into_vec(),
            more,
            cursor: more.then(|| next(groups.len())),
            hits: None,
            groups: Some(groups),
            skipped,
            vaults: searched_vaults,
            match_: None,
            words: None,
            unindexed: unindexed_field,
            partial,
            cut: None,
        }));
    }

    // One list: each scope's scores as a share of its best, then the contract's order.
    // Notes hits come with their share of the best already, and in their order.
    let scored = |ranking: &NoteRanking| -> Vec<Entry> {
        (0..ranking.len())
            .map(|i| Entry {
                score: ranking.score(i),
                scope: Scope::Notes,
                seq: i,
                item: Item::Note(i),
            })
            .collect()
    };
    let ready = |hits: Vec<Hit>, scope: Scope| -> Vec<Entry> {
        let mut entries: Vec<Entry> = hits
            .into_iter()
            .enumerate()
            .map(|(seq, hit)| Entry {
                score: hit.score,
                scope,
                seq,
                item: Item::Ready(Box::new(hit)),
            })
            .collect();
        normalise(&mut entries);
        entries
    };
    let mut entries: Vec<Entry> = text::rank(&searches)
        .into_iter()
        .enumerate()
        .map(|(seq, ranked)| Entry {
            score: ranked.score,
            scope: Scope::Code,
            seq,
            item: Item::Code(ranked),
        })
        .collect();
    normalise(&mut entries);
    if let Some(ranking) = &note_ranking {
        entries.extend(scored(ranking));
    }
    entries.extend(ready(commit_hits, Scope::Commits));
    entries.extend(ready(diff_hits, Scope::Diffs));
    // No hit holds every word: the notes lines that hold the most of them, marked as
    // such, spare the caller a round of retries with fewer words. Only notes, and only
    // the vaults already searched: a partial match never comes from outside reach.
    let mut words: Option<u32> = None;
    if entries.is_empty()
        && partial.is_none()
        && let Some(query) = &note_query
    {
        let catalog = ctx.views.catalog(&ctx.root)?;
        if let Some(found) = vault::search_partial_ranking(catalog, &ctx.root, query)?
            && !found.is_empty()
        {
            words = Some(plan.pattern.regexes()?.len() as u32);
            entries.extend(scored(&found));
            partial = notes_stop(&found).map(|stopped| vec![stopped]);
            note_ranking = Some(found);
        }
    }
    // An empty list would say "there is none" about repositories nobody searched.
    if entries.is_empty() && partial.is_none() && (!unindexed.is_empty() || vault_unindexed) {
        return Err(found_nothing_yet(
            "nothing matched",
            &unindexed,
            vault_unindexed,
        ));
    }
    entries.sort_by(|a, b| {
        b.score
            .total_cmp(&a.score)
            .then_with(|| {
                a.place(&searches, note_ranking.as_ref())
                    .cmp(&b.place(&searches, note_ranking.as_ref()))
            })
            .then_with(|| a.scope.cmp(&b.scope))
            .then_with(|| a.seq.cmp(&b.seq))
    });
    let (entries, more) = page(entries, offset, plan.limit);

    // The code hits of the page are built now, repository by repository: a view is
    // borrowed from the session one at a time.
    let mut lines: BTreeMap<usize, Vec<(usize, Ranked)>> = BTreeMap::new();
    for (at, entry) in entries.iter().enumerate() {
        if let Item::Code(ranked) = &entry.item {
            lines.entry(ranked.search).or_default().push((
                at,
                Ranked {
                    search: 0,
                    ..*ranked
                },
            ));
        }
    }
    let mut built: BTreeMap<usize, Hit> = BTreeMap::new();
    for (search, wanted) in lines {
        let found = &searches[search];
        let view = ctx.views.repo(&ctx.root, &found.repo)?;
        // The rows the search read its ids from must still be the ones in the file.
        if !view.heads.contains(&code_heads[search]) {
            return Ok(None);
        }
        let ranked: Vec<Ranked> = wanted.iter().map(|(_, ranked)| *ranked).collect();
        let hits = text::hits(std::slice::from_ref(found), &[view], &ranked, plan.detailed)?;
        for ((at, _), hit) in wanted.iter().zip(hits) {
            built.insert(*at, hit);
        }
    }
    // The notes hits of the page, and only those: their notes are read again, and a
    // note that changed since it was ranked makes the call start over.
    let picked: Vec<(usize, usize)> = entries
        .iter()
        .enumerate()
        .filter_map(|(at, entry)| match entry.item {
            Item::Note(i) => Some((at, i)),
            _ => None,
        })
        .collect();
    if let (Some(ranking), Some(query)) = (&note_ranking, &note_query)
        && !picked.is_empty()
    {
        let catalog = ctx.views.catalog(&ctx.root)?;
        let indices: Vec<usize> = picked.iter().map(|&(_, i)| i).collect();
        let Some(hits) = vault::search_build(catalog, &ctx.root, query, ranking, &indices)? else {
            return Ok(None);
        };
        for ((at, _), hit) in picked.iter().zip(hits) {
            built.insert(*at, hit);
        }
    }
    let mut hits = Vec::with_capacity(entries.len());
    for (at, entry) in entries.into_iter().enumerate() {
        let mut hit = match entry.item {
            Item::Ready(hit) => *hit,
            Item::Code(_) | Item::Note(_) => built
                .remove(&at)
                .ok_or_else(|| Error::internal("a hit of the page was not built"))?,
        };
        hit.score = entry.score;
        if let Some(commit) = &mut hit.commit {
            history::bound_detail(commit);
        }
        hits.push(hit);
    }

    Ok(Some(SearchResult {
        resolved: resolved.into_vec(),
        more,
        cursor: more.then(|| next(hits.len())),
        hits: Some(hits),
        groups: None,
        skipped,
        vaults: searched_vaults,
        match_: words.map(|_| "partial".to_string()),
        words,
        unindexed: unindexed_field,
        partial,
        cut: None,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::ToolName;
    use crate::mcp::types::{CommitLoc, NoteLoc, Verbosity};
    use serde_json::{Value, json};

    fn plan_of(args: Value) -> Result<Plan> {
        let validated = crate::mcp::schema::validate_arguments(ToolName::Search, &args)?;
        let call = Call {
            tool: ToolName::Search,
            args: validated.as_object().unwrap(),
            given: args.as_object().unwrap(),
            verbosity: Verbosity::Concise,
        };
        Plan::of(&call)
    }

    fn skipped(plan: &Plan) -> Vec<(String, String)> {
        plan.skipped
            .iter()
            .map(|s| (s.scope.clone(), s.filter.clone()))
            .collect()
    }

    fn pair(scope: &str, filter: &str) -> (String, String) {
        (scope.to_string(), filter.to_string())
    }

    #[test]
    fn the_default_call_searches_code_and_notes() {
        let plan = plan_of(json!({"query": "price"})).unwrap();
        assert!(plan.code && plan.notes && !plan.commits && !plan.diffs);
        assert!(!plan.scope_given && plan.skipped.is_empty());
        assert_eq!(plan.limit, 20);
        assert_eq!(plan.pattern.mode, SearchMode::Words);
        assert!(!plan.pattern.case_sensitive);

        let err = plan_of(json!({"query": "(", "mode": "regex"}))
            .err()
            .unwrap();
        assert_eq!(err.code(), "invalid_argument");
        assert_eq!(err.to_json()["error"]["field"], "query");
        let err = plan_of(json!({"query": "   "})).err().unwrap();
        assert_eq!(err.to_json()["error"]["field"], "query");
        // The same text is fine as a literal.
        assert!(plan_of(json!({"query": "(", "mode": "literal"})).is_ok());
    }

    #[test]
    fn every_dash_of_the_filter_table_is_skipped() {
        let all = ["code", "notes", "commits", "diffs"];
        let dashes = |extra: Value| {
            let mut args = json!({"query": "x", "scope": ["diffs", "commits", "notes", "code"]});
            for (key, value) in extra.as_object().unwrap() {
                args[key] = value.clone();
            }
            let plan = plan_of(args).unwrap();
            let active: Vec<&str> = all
                .into_iter()
                .zip([plan.code, plan.notes, plan.commits, plan.diffs])
                .filter_map(|(scope, on)| on.then_some(scope))
                .collect();
            (skipped(&plan), active)
        };
        assert_eq!(dashes(json!({})), (vec![], all.to_vec()));
        assert_eq!(dashes(json!({"path": "src"})), (vec![], all.to_vec()));
        assert_eq!(
            dashes(json!({"repo": ["a/b/c"], "ref": "main"})),
            (
                vec![pair("notes", "repo"), pair("notes", "ref")],
                vec!["code", "commits", "diffs"]
            )
        );
        assert_eq!(
            dashes(json!({"lang": ["rust"]})),
            (
                vec![
                    pair("notes", "lang"),
                    pair("commits", "lang"),
                    pair("diffs", "lang")
                ],
                vec!["code"]
            )
        );
        assert_eq!(
            dashes(json!({"kind": ["function"]})),
            (
                vec![pair("commits", "kind"), pair("diffs", "kind")],
                vec!["code", "notes"]
            )
        );
        // Each part of an author filter goes where it means something.
        assert_eq!(
            dashes(json!({"author": {"kind": "ai"}})),
            (
                vec![pair("code", "author")],
                vec!["notes", "commits", "diffs"]
            )
        );
        assert_eq!(
            dashes(json!({"author": {"person": "Ada"}})),
            (
                vec![pair("code", "author"), pair("notes", "author.person")],
                vec!["commits", "diffs"]
            )
        );
        assert_eq!(
            dashes(json!({"author": {"id": "015ee0e9"}})),
            (
                vec![
                    pair("code", "author"),
                    pair("commits", "author.id"),
                    pair("diffs", "author.id")
                ],
                vec!["notes"]
            )
        );
        assert_eq!(
            dashes(json!({"author": {"principal": "alex"}})).0[1],
            pair("commits", "author.principal")
        );
        // A date applies to notes and to commits; a commit or a ref only to commits.
        assert_eq!(
            dashes(json!({"since": "2026-01-01", "until": "2026-12-31T00:00:00Z"})),
            (
                vec![pair("code", "since"), pair("code", "until")],
                vec!["notes", "commits", "diffs"]
            )
        );
        assert_eq!(
            dashes(json!({"since": "v1.0", "until": "main"})),
            (
                vec![
                    pair("code", "since"),
                    pair("code", "until"),
                    pair("notes", "since"),
                    pair("notes", "until")
                ],
                vec!["commits", "diffs"]
            )
        );
        assert_eq!(
            dashes(json!({"as_of": "2026-06-30"})),
            (
                vec![pair("commits", "as_of"), pair("diffs", "as_of")],
                vec!["code", "notes"]
            )
        );
        assert_eq!(
            dashes(json!({"as_of": "0123abcd"})),
            (
                vec![
                    pair("notes", "as_of"),
                    pair("commits", "as_of"),
                    pair("diffs", "as_of")
                ],
                vec!["code"]
            )
        );
        // A scope the call did not ask for is never named.
        let plan = plan_of(json!({"query": "x", "scope": ["code"], "lang": ["rust"]})).unwrap();
        assert!(plan.skipped.is_empty() && plan.code && !plan.notes);
    }

    #[test]
    fn a_scope_without_the_grouping_attribute_is_skipped() {
        let by = |group_by: &str| {
            let plan = plan_of(json!({"query": "x", "group_by": group_by,
                "scope": ["code", "notes", "commits", "diffs"]}))
            .unwrap();
            skipped(&plan)
        };
        assert_eq!(by("path"), vec![]);
        assert_eq!(by("repo"), vec![pair("notes", "group_by")]);
        assert_eq!(
            by("lang"),
            vec![
                pair("notes", "group_by"),
                pair("commits", "group_by"),
                pair("diffs", "group_by")
            ]
        );
        assert_eq!(
            by("kind"),
            vec![pair("commits", "group_by"), pair("diffs", "group_by")]
        );
        assert_eq!(by("author"), vec![pair("code", "group_by")]);
        // After the filters of the same scope.
        let plan = plan_of(json!({"query": "x", "group_by": "repo", "lang": ["go"]})).unwrap();
        assert_eq!(
            skipped(&plan),
            vec![pair("notes", "lang"), pair("notes", "group_by")]
        );
    }

    #[test]
    fn a_when_is_a_day_for_notes() {
        let day = |text: &str| NoteDate::parse(text).unwrap();
        assert_eq!(NoteWhen::of(None), NoteWhen::Absent);
        assert_eq!(
            NoteWhen::of(Some("2026-09-30")),
            NoteWhen::Day(day("2026-09-30"))
        );
        assert_eq!(
            NoteWhen::of(Some(" 2026-09-30T23:59:59Z ")),
            NoteWhen::Day(day("2026-09-30"))
        );
        // An offset is converted to UTC first.
        assert_eq!(
            NoteWhen::of(Some("2026-09-30T23:30:00-02:00")),
            NoteWhen::Day(day("2026-10-01"))
        );
        for not_a_date in ["main", "2026", "2026-09", "0123abcd", "2026-02-30"] {
            assert_eq!(
                NoteWhen::of(Some(not_a_date)),
                NoteWhen::NotADate,
                "{not_a_date}"
            );
        }
        assert_eq!(NoteWhen::NotADate.day(), None);
    }

    fn entry(score: f64, scope: Scope, seq: usize, loc: Loc) -> Entry {
        Entry {
            score,
            scope,
            seq,
            item: Item::Ready(Box::new(Hit {
                by: None,
                loc,
                scope,
                score,
                refs: None,
                tier: None,
                text: None,
                signature: None,
                line: None,
                commit: None,
                matched: None,
                cut: None,
                superseded_by: Vec::new(),
            })),
        }
    }

    #[test]
    fn scores_become_a_share_of_the_best_of_their_scope() {
        let note = |line: u32| {
            Loc::Note(NoteLoc {
                vault: String::new(),
                note: "a.md".into(),
                checksum: "sha256:00".into(),
                lines: Some([line, line]),
                line_id: None,
            })
        };
        let scores = |raw: &[f64]| {
            let mut entries: Vec<Entry> = raw
                .iter()
                .enumerate()
                .map(|(i, s)| entry(*s, Scope::Notes, i, note(i as u32 + 1)))
                .collect();
            normalise(&mut entries);
            entries.iter().map(|e| e.score).collect::<Vec<f64>>()
        };
        assert_eq!(scores(&[8.0, 4.0, 1.0]), [1.0, 0.5, 0.125]);
        assert_eq!(scores(&[3.0, 1.0]), [1.0, 0.3333]);
        // Tiny scores, as SQLite's bm25 gives for a common word, keep their ratio.
        assert_eq!(scores(&[2e-6, 1e-6]), [1.0, 0.5]);
        assert_eq!(scores(&[7.0]), [1.0]);
        // Nothing to divide by.
        assert_eq!(scores(&[0.0, 0.0]), [1.0, 1.0]);
        assert_eq!(scores(&[-1.0, f64::NAN]), [1.0, 1.0]);
        assert_eq!(scores(&[2.0, -1.0, f64::NAN]), [1.0, 0.0, 0.0]);
        assert_eq!(scores(&[]), Vec::<f64>::new());
    }

    #[test]
    fn equal_scores_go_by_repository_path_and_line() {
        let oid = Oid::from_bytes(&[1; 20]).unwrap();
        let commit = |repo: &str| {
            Loc::Commit(CommitLoc {
                repo: repo.into(),
                commit: oid,
            })
        };
        let note = |path: &str, line: Option<u32>| {
            Loc::Note(NoteLoc {
                vault: String::new(),
                note: path.into(),
                checksum: "sha256:00".into(),
                lines: line.map(|l| [l, l]),
                line_id: None,
            })
        };
        let none: [CodeSearch; 0] = [];
        let a = entry(1.0, Scope::Notes, 0, note("z.md", Some(4)));
        let b = entry(1.0, Scope::Notes, 1, note("z.md", None));
        let c = entry(1.0, Scope::Commits, 0, commit("a/b/c"));
        assert_eq!(a.place(&none, None), ("", "", "z.md", 4));
        assert_eq!(b.place(&none, None), ("", "", "z.md", 0));
        assert_eq!(c.place(&none, None), ("a/b/c", "", "", 0));
        // A note has no repository and comes before any; the note as a whole comes
        // before its lines.
        assert!(b.place(&none, None) < a.place(&none, None));
        assert!(a.place(&none, None) < c.place(&none, None));
    }

    /// A hit of the merged list costs a few bytes until its page is known: the notes
    /// search may rank 100,000 hits, and each is an entry here (docs/ASSUMPTIONS.md).
    #[test]
    fn an_entry_of_the_merged_list_is_small() {
        assert!(std::mem::size_of::<Entry>() <= 64);
    }
}
