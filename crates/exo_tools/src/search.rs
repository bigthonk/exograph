//! The `search` tool: one query over code, notes, commit messages and diffs. The
//! reference's `src/mcp/tools/search.rs`.
//!
//! | File | Holds |
//! |---|---|
//! | `search.rs` | the call read once ([`Plan`]), the repositories, the merge, the page |
//! | `search/code.rs` | scope `code`: `exo_search` at a head or at an `as_of` commit |
//! | `search/commits.rs` | scopes `commits` and `diffs`: the message scan, the pickaxe |
//! | `search/notes.rs` | scope `notes`: `exo_notes` behind its gate |
//!
//! Each scope scores its own hits as a share of its best one; the answer orders the
//! shares, then repository, vault, path and line, then the scope in contract order.

mod code;
mod commits;
mod notes;

use std::cmp::Ordering;
use std::collections::BTreeMap;

use exo_git::Oid;
use exo_history::when::WhenDate;
use exo_json::{Map, ObjectBuilder, Value};
use exo_notes::gate::Gate;
use exo_search::Matcher;
use exo_text::plan::{Pattern, SearchMode, sentence_words};
use exo_text::rank::{CodeSearch, GroupBy, Ranked, total_cmp};
use exo_vault::NoteDate;

use crate::Ctx;
use crate::call::Call;
use crate::cursor::{CursorScope, HeadKey, Position};
use crate::err::{self, Result};
use crate::store::{Views, find_head};
use crate::support::{
    Bound, ResolvedSet, WHEN_AS_OF, WHEN_REF, WHEN_SINCE, WHEN_UNTIL, WhenArg, expand_repos,
    found_nothing_yet, resolved_ref,
};

/// The key of hits that have nothing to be grouped under.
const NO_KEY: &str = "";

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let plan = Plan::of(call)?;
    let found = repositories(ctx, &plan)?;

    let scope = CursorScope::new(call.tool, call.args, &found.heads);
    let offset = match call.cursor() {
        Some(text) => match usize::try_from(scope.decode(text)?.offset) {
            Ok(offset) => offset,
            Err(_) => usize::MAX,
        },
        None => 0,
    };

    if !plan.notes {
        return finish(
            ctx.views,
            ctx.drift,
            ctx.root_dir,
            ctx.config,
            &plan,
            found,
            &scope,
            offset,
            None,
        );
    }
    let vaults = selected_vaults(&ctx.readable_vaults(), plan.vaults.as_deref());
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let config = ctx.config;
    let mut repo_ids: Vec<&str> = Vec::with_capacity(config.repos.len());
    for repo in &config.repos {
        repo_ids.push(repo.id.as_str());
    }
    let reach = ctx.reach();
    let documents = ctx.notes.documents();
    let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
    let gate = Gate::new(&snapshot, &reach);
    let scope_notes = NotesScope {
        gate: &gate,
        vaults,
    };
    finish(
        ctx.views,
        ctx.drift,
        ctx.root_dir,
        config,
        &plan,
        found,
        &scope,
        offset,
        Some(&scope_notes),
    )
}

// ---------------------------------------------------------------------------
// The call, read once
// ---------------------------------------------------------------------------

/// The four scopes, in contract order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Scope {
    Code,
    Notes,
    Commits,
    Diffs,
}

const SCOPES: [Scope; 4] = [Scope::Code, Scope::Notes, Scope::Commits, Scope::Diffs];

impl Scope {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Scope::Code => "code",
            Scope::Notes => "notes",
            Scope::Commits => "commits",
            Scope::Diffs => "diffs",
        }
    }

    fn rank(self) -> u8 {
        match self {
            Scope::Code => 0,
            Scope::Notes => 1,
            Scope::Commits => 2,
            Scope::Diffs => 3,
        }
    }
}

/// `group_by`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Grouping {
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

    /// Whether hits of `scope` have this key at all.
    fn applies(self, scope: Scope) -> bool {
        match self {
            Grouping::Path => true,
            Grouping::Repo => scope != Scope::Notes,
            Grouping::Lang => scope == Scope::Code,
            Grouping::Kind => scope == Scope::Code || scope == Scope::Notes,
            Grouping::Author => scope != Scope::Code,
        }
    }
}

/// A `When` argument as notes read it: they have dates, and no commits or refs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum NoteWhen {
    Absent,
    Day(NoteDate),
    NotADate,
}

impl NoteWhen {
    fn of(input: Option<&str>) -> NoteWhen {
        let text = match input {
            Some(text) => text,
            None => return NoteWhen::Absent,
        };
        match WhenDate::parse(text.trim()) {
            Some(WhenDate::Date(days)) => {
                NoteWhen::Day(NoteDate::from_unix(days.saturating_mul(86_400)))
            }
            Some(WhenDate::Time(unix)) => NoteWhen::Day(NoteDate::from_unix(unix)),
            None => NoteWhen::NotADate,
        }
    }

    fn day(self) -> Option<NoteDate> {
        match self {
            NoteWhen::Day(day) => Some(day),
            _ => None,
        }
    }
}

/// The `author` argument, as written.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct AuthorArg {
    pub id: Option<String>,
    pub kind: Option<String>,
    pub principal: Option<String>,
    pub agent: Option<String>,
    pub model: Option<String>,
    pub person: Option<String>,
}

fn author_member(map: &Map, key: &str) -> Result<Option<String>> {
    match map.get(key) {
        None => Ok(None),
        Some(Value::Null) => Ok(None),
        Some(value) => match value.as_str() {
            Some(text) => Ok(Some(text.to_string())),
            None => Err(err::invalid("author", &format!("{key} is not a string"))),
        },
    }
}

impl AuthorArg {
    fn of(call: &Call<'_>) -> Result<Option<AuthorArg>> {
        let value = match call.args.get("author") {
            Some(value) => value,
            None => return Ok(None),
        };
        let map = match value {
            Value::Object(map) => map,
            _ => return Err(err::invalid("author", "expected an object")),
        };
        if let Some(key) = map.unknown_key(&["id", "kind", "principal", "agent", "model", "person"])
        {
            return Err(err::invalid(
                "author",
                &format!(
                    "unknown field `{key}`, expected one of `id`, `kind`, `principal`, `agent`, `model`, `person`"
                ),
            ));
        }
        let kind = author_member(map, "kind")?;
        if let Some(kind) = &kind {
            if exo_write::AuthorKind::parse(kind).is_none() {
                return Err(err::invalid(
                    "author",
                    &format!(
                        "unknown variant `{kind}`, expected one of `human`, `ai`, `mixed`, `unknown`"
                    ),
                ));
            }
        }
        Ok(Some(AuthorArg {
            id: author_member(map, "id")?,
            kind,
            principal: author_member(map, "principal")?,
            agent: author_member(map, "agent")?,
            model: author_member(map, "model")?,
            person: author_member(map, "person")?,
        }))
    }

    /// The member no commit can match: `id` and `principal` describe the authors of
    /// note lines.
    fn unsupported_for_commits(&self) -> Option<&'static str> {
        if self.id.is_some() {
            Some("author.id")
        } else if self.principal.is_some() {
            Some("author.principal")
        } else {
            None
        }
    }
}

/// One `skipped` entry: a scope that was not searched because of a filter it has not.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Skipped {
    scope: &'static str,
    filter: &'static str,
}

pub(crate) struct Plan {
    /// What code, commit messages and diffs are searched for: the query as written.
    pub pattern: Pattern,
    /// What notes are searched for: in mode `words`, the words without the punctuation
    /// of the sentence they were asked in.
    pub note_pattern: Pattern,
    pub detailed: bool,
    limit: usize,
    group_by: Option<Grouping>,
    repos: Option<Vec<String>>,
    vaults: Option<Vec<String>>,
    ref_name: Option<String>,
    pub path: Option<String>,
    pub langs: Vec<String>,
    pub kinds: Vec<String>,
    pub author: Option<AuthorArg>,
    since: Option<String>,
    until: Option<String>,
    as_of: Option<String>,
    note_since: NoteWhen,
    note_until: NoteWhen,
    note_as_of: NoteWhen,
    code: bool,
    notes: bool,
    commits: bool,
    diffs: bool,
    skipped: Vec<Skipped>,
    /// How many expressions `note_pattern` has: the words of a `words` query.
    note_terms: usize,
}

/// `pattern` as notes are searched for it. Notes are sentences, so the question mark of
/// "When does Kestrel launch?" is no part of its last word. In code and in commit
/// messages (`fix:`) punctuation says something, so those get the query as written.
fn in_notes(pattern: &Pattern) -> Pattern {
    let mut out = pattern.clone();
    if pattern.mode == SearchMode::Words {
        out.query = sentence_words(&pattern.query).join(" ");
    }
    out
}

fn owned(text: Option<&str>) -> Option<String> {
    match text {
        Some(text) => Some(text.to_string()),
        None => None,
    }
}

impl Plan {
    fn of(call: &Call<'_>) -> Result<Plan> {
        let mode = match call.str("mode") {
            Some(text) => SearchMode::parse(text).unwrap_or_default(),
            None => SearchMode::default(),
        };
        let pattern = Pattern {
            query: match call.str("query") {
                Some(query) => query.to_string(),
                None => String::new(),
            },
            mode,
            case_sensitive: call.bool("case_sensitive") == Some(true),
        };
        // Whether the query can be run at all is known before anything is opened.
        let mut note_terms = match Matcher::new(&pattern) {
            Ok(matcher) => matcher.terms(),
            Err(e) => return Err(err::search(&e)),
        };
        let note_pattern = in_notes(&pattern);
        if note_pattern.query != pattern.query {
            note_terms = match Matcher::new(&note_pattern) {
                Ok(matcher) => matcher.terms(),
                Err(e) => return Err(err::search(&e)),
            };
        }

        let named = match call.strings("scope") {
            Some(named) => named,
            None => vec!["code".to_string(), "notes".to_string()],
        };
        let author = AuthorArg::of(call)?;
        let group_by = match call.str("group_by") {
            Some(text) => Grouping::parse(text),
            None => None,
        };
        let mut plan = Plan {
            pattern,
            note_pattern,
            detailed: call.detailed(),
            limit: call.limit(),
            group_by,
            repos: call.strings("repo"),
            vaults: call.strings("vault"),
            ref_name: owned(call.str("ref")),
            path: owned(call.str("path")),
            langs: call.strings("lang").unwrap_or_default(),
            kinds: call.strings("kind").unwrap_or_default(),
            author,
            since: owned(call.str("since")),
            until: owned(call.str("until")),
            as_of: owned(call.str("as_of")),
            note_since: NoteWhen::of(call.str("since")),
            note_until: NoteWhen::of(call.str("until")),
            note_as_of: NoteWhen::of(call.str("as_of")),
            code: false,
            notes: false,
            commits: false,
            diffs: false,
            skipped: Vec::new(),
            note_terms,
        };
        // In the contract's order of scopes, whatever order the caller wrote.
        for scope in SCOPES {
            let mut asked = false;
            for name in &named {
                if name == scope.as_str() {
                    asked = true;
                }
            }
            if !asked {
                continue;
            }
            let unmatched = plan.unmatched(scope);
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
                    scope: scope.as_str(),
                    filter,
                });
            }
        }
        Ok(plan)
    }

    /// The filters and the grouping of this call that `scope` has nothing to match
    /// against. A scope with any is not searched: it could only answer with hits the
    /// filter was meant to leave out.
    fn unmatched(&self, scope: Scope) -> Vec<&'static str> {
        let mut out: Vec<&'static str> = Vec::new();
        match scope {
            Scope::Code => {
                if self.vaults.is_some() {
                    out.push("vault");
                }
                if self.author.is_some() {
                    out.push("author");
                }
                if self.since.is_some() {
                    out.push("since");
                }
                if self.until.is_some() {
                    out.push("until");
                }
            }
            Scope::Notes => {
                if self.repos.is_some() {
                    out.push("repo");
                }
                if self.ref_name.is_some() {
                    out.push("ref");
                }
                if !self.langs.is_empty() {
                    out.push("lang");
                }
                // A note line has no person: that is a commit's author after mailmap.
                if let Some(author) = &self.author {
                    if author.person.is_some() {
                        out.push("author.person");
                    }
                }
                if self.note_since == NoteWhen::NotADate {
                    out.push("since");
                }
                if self.note_until == NoteWhen::NotADate {
                    out.push("until");
                }
                if self.note_as_of == NoteWhen::NotADate {
                    out.push("as_of");
                }
            }
            Scope::Commits | Scope::Diffs => {
                if self.vaults.is_some() {
                    out.push("vault");
                }
                if !self.langs.is_empty() {
                    out.push("lang");
                }
                if !self.kinds.is_empty() {
                    out.push("kind");
                }
                if let Some(author) = &self.author {
                    if let Some(field) = author.unsupported_for_commits() {
                        out.push(field);
                    }
                }
                if self.as_of.is_some() {
                    out.push("as_of");
                }
            }
        }
        if let Some(by) = self.group_by {
            if !by.applies(scope) {
                out.push("group_by");
            }
        }
        out
    }

    fn uses_repos(&self) -> bool {
        self.code || self.commits || self.diffs
    }
}

/// The readable vaults a `vault` argument selects, in text order.
fn selected_vaults(readable: &[String], patterns: Option<&[String]>) -> notes::Selection {
    let patterns = match patterns {
        Some(patterns) => patterns,
        None => {
            return notes::Selection {
                names: readable.to_vec(),
                all: true,
            };
        }
    };
    let mut names: Vec<String> = Vec::new();
    for id in readable {
        let mut wanted = false;
        for pattern in patterns {
            if exo_cli::status::repo_glob_match(pattern, id) {
                wanted = true;
            }
        }
        if wanted {
            names.push(id.clone());
        }
    }
    let all = names.len() == readable.len();
    notes::Selection { names, all }
}

// ---------------------------------------------------------------------------
// The repositories
// ---------------------------------------------------------------------------

/// A cut scan: what it found is served, and the answer says where it stopped.
struct Partial {
    repo: Option<String>,
    stopped_at: Option<Oid>,
}

/// What the selected repositories gave.
struct Found {
    heads: Vec<HeadKey>,
    resolved: ResolvedSet,
    code: Vec<code::Run>,
    searches: Vec<CodeSearch>,
    commit_hits: Vec<commits::Hit>,
    diff_hits: Vec<commits::Hit>,
    groups: BTreeMap<String, u64>,
    /// What a glob or the default selected and no index can answer for yet.
    unindexed: Vec<String>,
    partial: Vec<Partial>,
}

fn count(groups: &mut BTreeMap<String, u64>, key: &str, n: u64) {
    if n == 0 {
        return;
    }
    match groups.get_mut(key) {
        Some(slot) => *slot = slot.saturating_add(n),
        None => {
            groups.insert(key.to_string(), n);
        }
    }
}

fn repositories(ctx: &mut Ctx<'_>, plan: &Plan) -> Result<Found> {
    // A repository id that is not configured is `not_found`, whatever the scopes.
    let selected = expand_repos(ctx.config, plan.repos.as_deref())?;
    // The entries of `repo` that name one repository instead of matching several.
    let mut named: Vec<&str> = Vec::new();
    if let Some(patterns) = &plan.repos {
        for pattern in patterns {
            if !pattern.contains('*') {
                named.push(pattern.as_str());
            }
        }
    }
    let mut found = Found {
        heads: Vec::new(),
        resolved: ResolvedSet::new(),
        code: Vec::new(),
        searches: Vec::new(),
        commit_hits: Vec::new(),
        diff_hits: Vec::new(),
        groups: BTreeMap::new(),
        unindexed: Vec::new(),
        partial: Vec::new(),
    };
    if !plan.uses_repos() {
        return Ok(found);
    }
    let matcher = match Matcher::new(&plan.pattern) {
        Ok(matcher) => matcher,
        Err(e) => return Err(err::search(&e)),
    };
    let terms = commits::Terms::of(&plan.pattern)?;
    let mut since = WhenArg::new(WHEN_SINCE, "since", plan.since.as_deref());
    let mut until = WhenArg::new(WHEN_UNTIL, "until", plan.until.as_deref());
    let mut as_of = WhenArg::new(WHEN_AS_OF, "as_of", plan.as_of.as_deref());
    let path_glob = match &plan.path {
        Some(path) => Some(exo_history::glob::PathGlob::new(path)),
        None => None,
    };
    let root_dir = ctx.root_dir;
    let mut indexed = 0usize;
    let mut tracking = 0usize;
    for id in &selected {
        let mut is_named = false;
        for name in &named {
            if exo_cli::status::repo_glob_match(name, id) {
                is_named = true;
            }
        }
        let view = match ctx.views.repo(root_dir, ctx.config, id) {
            Ok(view) => view,
            Err(e) => {
                // Not fetched or not indexed yet, and not asked for by name: `status`
                // reports it, and the search covers what there is.
                if e.code == "not_indexed" && !is_named {
                    found.unindexed.push(id.clone());
                    continue;
                }
                return Err(e);
            }
        };
        indexed += 1;
        // `ref` is a condition on hits: a repository that does not track it has none
        // at it.
        let head = match find_head(&view.heads, plan.ref_name.as_deref()) {
            Some(head) => head,
            None => {
                if is_named {
                    return Err(err::not_found(&format!(
                        "repository {id} does not track ref {}",
                        match &plan.ref_name {
                            Some(name) => name.as_str(),
                            None => "HEAD",
                        }
                    )));
                }
                continue;
            }
        };
        tracking += 1;
        match view.heads.get(head) {
            Some(h) => found.heads.push(HeadKey::new(id, &h.ref_name, h.commit)),
            None => return Err(err::internal("no such head")),
        }
        if let Some(input) = &plan.ref_name {
            found
                .resolved
                .add(WHEN_REF, resolved_ref(view, head, input)?);
        }

        if plan.code {
            let at = as_of.resolve(view, head, &mut found.resolved)?;
            if at != Bound::Nothing {
                let (run, search) =
                    code::collect(root_dir, view, head, plan, &matcher, at.commit())?;
                found.code.push(run);
                found.searches.push(search);
            }
        }

        if plan.commits || plan.diffs {
            // Both are resolved before either is used, so that `resolved` lists both
            // whatever the other came to.
            let from = since.resolve(view, head, &mut found.resolved)?;
            let to = until.resolve(view, head, &mut found.resolved)?;
            if from == Bound::Nothing || to == Bound::Nothing {
                continue;
            }
            let query = commits::Query {
                pattern: &plan.pattern,
                terms: &terms,
                messages: plan.commits,
                diffs: plan.diffs,
                path: plan.path.as_deref(),
                author: plan.author.as_ref(),
                since: from.commit(),
                until: to.commit(),
            };
            let scan = commits::scan(view, head, &query)?;
            if scan.truncated {
                found.partial.push(Partial {
                    repo: Some(id.clone()),
                    stopped_at: scan.resume,
                });
            }
            match plan.group_by {
                None => {
                    for hit in scan.messages {
                        found.commit_hits.push(hit);
                    }
                    for hit in scan.diffs {
                        found.diff_hits.push(hit);
                    }
                }
                Some(Grouping::Repo) => {
                    let n = scan.messages.len().saturating_add(scan.diffs.len());
                    count(&mut found.groups, id, n as u64);
                }
                Some(Grouping::Path) => {
                    let mut seqs: Vec<u32> = Vec::new();
                    for hit in &scan.messages {
                        seqs.push(hit.seq);
                    }
                    for hit in &scan.diffs {
                        seqs.push(hit.seq);
                    }
                    for paths in commits::changed_paths(view, scan.head, &seqs)? {
                        let mut any = false;
                        for path in &paths {
                            let wanted = match &path_glob {
                                Some(glob) => glob.matches(path),
                                None => true,
                            };
                            if wanted {
                                count(&mut found.groups, path, 1);
                                any = true;
                            }
                        }
                        if !any {
                            count(&mut found.groups, NO_KEY, 1);
                        }
                    }
                }
                Some(Grouping::Author) => {
                    let mut oids: Vec<Oid> = Vec::new();
                    for hit in &scan.messages {
                        oids.push(hit.oid);
                    }
                    for hit in &scan.diffs {
                        oids.push(hit.oid);
                    }
                    for key in commits::author_keys(view, scan.head, &oids)? {
                        count(&mut found.groups, &key, 1);
                    }
                }
                // `lang` and `kind`: the scope was skipped.
                Some(Grouping::Lang) => {}
                Some(Grouping::Kind) => {}
            }
        }
    }
    if let Some(wanted) = &plan.ref_name {
        if indexed > 0 && tracking == 0 {
            return Err(err::not_found(&format!(
                "no selected repository tracks ref {wanted}"
            )));
        }
    }
    since.check()?;
    until.check()?;
    as_of.check()?;
    Ok(found)
}

// ---------------------------------------------------------------------------
// The merge and the page
// ---------------------------------------------------------------------------

/// The notes of a call: the gate they are read through and the vaults searched.
struct NotesScope<'g> {
    gate: &'g Gate<'g>,
    vaults: notes::Selection,
}

enum Item {
    Code(Ranked),
    /// A place in the notes ranking.
    Note(usize),
    /// A place in the commit hits or the diff hits, as the entry's scope says.
    Commit(usize),
}

/// One hit of the merged list, small enough to sort by the thousand.
struct Entry {
    /// The share of the best score of its scope.
    score: f64,
    scope: Scope,
    /// The position within its scope, for a stable order between equal hits.
    seq: usize,
    item: Item,
}

/// Repository, path and line: where a hit that is no note sorts among equal scores.
/// A note has no repository, so it sorts before all of these, among its own in the
/// order of its ranking (vault, path, line).
fn place<'a>(
    entry: &Entry,
    searches: &'a [CodeSearch],
    commit_hits: &'a [commits::Hit],
    diff_hits: &'a [commits::Hit],
) -> (&'a str, &'a str, u32) {
    match &entry.item {
        Item::Code(ranked) => match searches.get(ranked.search) {
            Some(search) => match search.files.get(ranked.file) {
                Some(file) => match file.lines.get(ranked.line) {
                    Some(line) => (search.repo.as_str(), file.path.as_str(), line.line),
                    None => (search.repo.as_str(), file.path.as_str(), 0),
                },
                None => (search.repo.as_str(), "", 0),
            },
            None => ("", "", 0),
        },
        Item::Commit(at) => {
            let list = if entry.scope == Scope::Diffs {
                diff_hits
            } else {
                commit_hits
            };
            match list.get(*at) {
                Some(hit) => (hit.repo.as_str(), "", 0),
                None => ("", "", 0),
            }
        }
        Item::Note(_) => ("", "", 0),
    }
}

fn is_note(entry: &Entry) -> bool {
    matches!(entry.item, Item::Note(_))
}

/// Each score as a share of the best finite one.
fn normalise(scores: &mut [f64]) {
    let mut best = 0.0_f64;
    for score in scores.iter() {
        if score.is_finite() && *score > best {
            best = *score;
        }
    }
    for score in scores.iter_mut() {
        *score = exo_search::score_share(*score, best);
    }
}

fn commit_entries(hits: &[commits::Hit], scope: Scope, out: &mut Vec<Entry>) {
    let mut scores: Vec<f64> = Vec::with_capacity(hits.len());
    for hit in hits {
        scores.push(hit.score);
    }
    normalise(&mut scores);
    for (seq, score) in scores.into_iter().enumerate() {
        out.push(Entry {
            score,
            scope,
            seq,
            item: Item::Commit(seq),
        });
    }
}

fn note_entries(ranking: &notes::Ranking<'_>, out: &mut Vec<Entry>) {
    for seq in 0..ranking.len() {
        out.push(Entry {
            score: ranking.score(seq),
            scope: Scope::Notes,
            seq,
            item: Item::Note(seq),
        });
    }
}

fn page_of<T>(items: Vec<T>, offset: usize, limit: usize) -> (Vec<T>, bool) {
    crate::support::page(items, offset, limit)
}

fn skipped_json(skipped: &[Skipped]) -> Value {
    let mut out = Vec::with_capacity(skipped.len());
    for entry in skipped {
        out.push(
            ObjectBuilder::new()
                .field("scope", entry.scope)
                .field("filter", entry.filter)
                .build(),
        );
    }
    Value::Array(out)
}

fn partial_json(partial: &[Partial], notes_stopped: bool) -> Option<Value> {
    if partial.is_empty() && !notes_stopped {
        return None;
    }
    let mut out = Vec::with_capacity(partial.len() + 1);
    for entry in partial {
        let mut one = ObjectBuilder::new();
        if let Some(repo) = &entry.repo {
            one = one.field("repo", repo.as_str());
        }
        if let Some(commit) = &entry.stopped_at {
            one = one.field("stopped_at", commit.to_hex());
        }
        out.push(one.build());
    }
    if notes_stopped {
        // The sibling says that the notes scan stopped, and not at which note.
        out.push(ObjectBuilder::new().build());
    }
    Some(Value::Array(out))
}

/// The members every answer has, hits or groups.
fn envelope(
    plan: &Plan,
    resolved: ResolvedSet,
    more: bool,
    cursor: Option<String>,
    vaults: Option<&notes::Selection>,
    unindexed: &[String],
    partial: Option<Value>,
) -> Map {
    let mut out = Map::new();
    if !resolved.is_empty() {
        out.insert("resolved", resolved.into_json());
    }
    out.insert("more", more);
    if let Some(cursor) = cursor {
        out.insert("cursor", cursor);
    }
    if !plan.skipped.is_empty() {
        out.insert("skipped", skipped_json(&plan.skipped));
    }
    if let Some(vaults) = vaults {
        out.insert("vaults", crate::out::strings(&vaults.names));
    }
    if !unindexed.is_empty() {
        out.insert(
            "unindexed",
            ObjectBuilder::new()
                .field("repos", crate::out::strings(unindexed))
                .build(),
        );
    }
    if let Some(partial) = partial {
        out.insert("partial", partial);
    }
    out
}

fn finish(
    views: &mut Views,
    drift: &mut crate::drift::DriftCache,
    root_dir: &std::path::Path,
    config: &exo_config::Config,
    plan: &Plan,
    found: Found,
    cursor: &CursorScope,
    offset: usize,
    notes_scope: Option<&NotesScope<'_>>,
) -> Result<Value> {
    let Found {
        heads: _,
        resolved,
        code: code_runs,
        searches,
        commit_hits,
        diff_hits,
        mut groups,
        unindexed,
        partial,
    } = found;
    let vaults = match notes_scope {
        Some(scope) => Some(&scope.vaults),
        None => None,
    };

    // The notes hits in compact form: only those of the page are built, below.
    let mut ranking: Option<notes::Ranking<'_>> = None;
    let mut notes_stopped = false;
    if let Some(scope) = notes_scope {
        match plan.group_by {
            None => {
                let ranked = notes::rank(scope.gate, plan, &scope.vaults, false)?;
                notes_stopped = ranked.stopped();
                ranking = Some(ranked);
            }
            Some(by) => {
                let by = match by {
                    Grouping::Path => "path",
                    Grouping::Kind => "kind",
                    _ => "author",
                };
                for (key, n) in notes::groups(scope.gate, plan, &scope.vaults, by)? {
                    count(&mut groups, &key, n);
                }
            }
        }
    }

    if let Some(by) = plan.group_by {
        let by_code = match by {
            Grouping::Repo => Some(GroupBy::Repo),
            Grouping::Path => Some(GroupBy::Path),
            Grouping::Lang => Some(GroupBy::Lang),
            Grouping::Kind => Some(GroupBy::Kind),
            Grouping::Author => None,
        };
        if let Some(by_code) = by_code {
            // `group_counts` gives the key of "no language" and "defines nothing" as
            // the empty string already.
            for group in exo_search::group_counts(&searches, by_code) {
                count(&mut groups, &group.key, group.count);
            }
        }
        let mut all: Vec<(String, u64)> = Vec::with_capacity(groups.len());
        for (key, n) in groups {
            all.push((key, n));
        }
        if all.is_empty() && partial.is_empty() && !unindexed.is_empty() {
            return Err(found_nothing_yet("nothing matched", &unindexed, false));
        }
        // Contract 3.2: count descending, then key ascending.
        all.sort_by(|a, b| match b.1.cmp(&a.1) {
            Ordering::Equal => a.0.cmp(&b.0),
            other => other,
        });
        let (page, more) = page_of(all, offset, plan.limit);
        let next = if more {
            Some(cursor.encode(&Position::at(offset.saturating_add(page.len()) as u64)))
        } else {
            None
        };
        let mut list = Vec::with_capacity(page.len());
        for (key, n) in &page {
            list.push(
                ObjectBuilder::new()
                    .field("key", key.as_str())
                    .field("count", *n)
                    .build(),
            );
        }
        let mut out = envelope(
            plan,
            resolved,
            more,
            next,
            vaults,
            &unindexed,
            partial_json(&partial, false),
        );
        out.insert("groups", Value::Array(list));
        return Ok(Value::Object(out));
    }

    // One list: each scope's scores as a share of its best, then the contract's order.
    let mut entries: Vec<Entry> = Vec::new();
    for (seq, ranked) in exo_search::order(&searches).into_iter().enumerate() {
        entries.push(Entry {
            score: ranked.score,
            scope: Scope::Code,
            seq,
            item: Item::Code(ranked),
        });
    }
    if let Some(ranking) = &ranking {
        note_entries(ranking, &mut entries);
    }
    commit_entries(&commit_hits, Scope::Commits, &mut entries);
    commit_entries(&diff_hits, Scope::Diffs, &mut entries);

    // No hit holds every word: the notes lines that hold the most of them, marked as
    // such, spare the caller a round of retries with fewer words. Only notes, and only
    // the vaults already searched.
    let mut words: Option<usize> = None;
    let mut some_partial = !partial.is_empty() || notes_stopped;
    if entries.is_empty() && !some_partial && ranking.is_some() {
        if let Some(scope) = notes_scope {
            if plan.pattern.mode == SearchMode::Words && plan.note_terms >= 2 {
                let ranked = notes::rank(scope.gate, plan, &scope.vaults, true)?;
                if ranked.len() > 0 {
                    words = Some(plan.note_terms);
                    note_entries(&ranked, &mut entries);
                    notes_stopped = ranked.stopped();
                    some_partial = notes_stopped;
                    ranking = Some(ranked);
                }
            }
        }
    }
    // An empty list would say "there is none" about repositories nobody searched.
    if entries.is_empty() && !some_partial && !unindexed.is_empty() {
        return Err(found_nothing_yet("nothing matched", &unindexed, false));
    }
    entries.sort_by(|a, b| {
        match total_cmp(b.score, a.score) {
            Ordering::Equal => {}
            other => return other,
        }
        match (is_note(a), is_note(b)) {
            (true, true) => a.seq.cmp(&b.seq),
            (true, false) => Ordering::Less,
            (false, true) => Ordering::Greater,
            (false, false) => {
                let pa = place(a, &searches, &commit_hits, &diff_hits);
                let pb = place(b, &searches, &commit_hits, &diff_hits);
                match pa.cmp(&pb) {
                    Ordering::Equal => match a.scope.rank().cmp(&b.scope.rank()) {
                        Ordering::Equal => a.seq.cmp(&b.seq),
                        other => other,
                    },
                    other => other,
                }
            }
        }
    });
    let (entries, more) = page_of(entries, offset, plan.limit);

    // The hits of the page, and only those, are built now.
    let mut built: Vec<Option<Value>> = Vec::with_capacity(entries.len());
    for _ in &entries {
        built.push(None);
    }
    // Code: repository by repository, each search once.
    let mut wanted: Vec<Vec<(usize, Ranked)>> = Vec::with_capacity(searches.len());
    for _ in &searches {
        wanted.push(Vec::new());
    }
    for (at, entry) in entries.iter().enumerate() {
        if let Item::Code(ranked) = &entry.item {
            if let Some(list) = wanted.get_mut(ranked.search) {
                list.push((at, *ranked));
            }
        }
    }
    let mut runs = code_runs.into_iter();
    let mut lists = wanted.into_iter();
    for search in searches {
        let (run, list) = match (runs.next(), lists.next()) {
            (Some(run), Some(list)) => (run, list),
            _ => return Err(err::internal("a code search lost its repository")),
        };
        if list.is_empty() {
            continue;
        }
        let mut ranked: Vec<Ranked> = Vec::with_capacity(list.len());
        for (_, r) in &list {
            ranked.push(*r);
        }
        let view = views.repo(root_dir, config, &search.repo)?;
        let hits = code::hits(view, run, search, &ranked, plan.detailed)?;
        if hits.len() != list.len() {
            return Err(err::internal("a hit of the page was not built"));
        }
        for ((at, _), hit) in list.iter().zip(hits) {
            let score = match entries.get(*at) {
                Some(entry) => entry.score,
                None => hit.score,
            };
            if let Some(slot) = built.get_mut(*at) {
                *slot = Some(code::hit_json(&hit, score, plan.detailed));
            }
        }
    }
    for (at, entry) in entries.iter().enumerate() {
        match &entry.item {
            Item::Code(_) => {}
            Item::Note(i) => {
                let (scope, ranking) = match (notes_scope, &ranking) {
                    (Some(scope), Some(ranking)) => (scope, ranking),
                    _ => return Err(err::internal("a notes hit has no ranking")),
                };
                let hit = ranking.build(scope.gate, *i, plan.detailed)?;
                if let Some(slot) = built.get_mut(at) {
                    let mut engine =
                        crate::drift::DriftEngine::new(root_dir, config, &mut *views, &mut *drift);
                    *slot = Some(notes::hit_json(&hit, entry.score, &mut engine));
                }
            }
            Item::Commit(i) => {
                let list = if entry.scope == Scope::Diffs {
                    &diff_hits
                } else {
                    &commit_hits
                };
                let hit = match list.get(*i) {
                    Some(hit) => hit,
                    None => return Err(err::internal("a hit of the page was not built")),
                };
                let view = views.repo(root_dir, config, &hit.repo)?;
                let json = commits::hit_json(view, hit, entry.scope, entry.score, plan.detailed)?;
                if let Some(slot) = built.get_mut(at) {
                    *slot = Some(json);
                }
            }
        }
    }
    let mut hits: Vec<Value> = Vec::with_capacity(built.len());
    for slot in built {
        match slot {
            Some(hit) => hits.push(hit),
            None => return Err(err::internal("a hit of the page was not built")),
        }
    }

    let next = if more {
        Some(cursor.encode(&Position::at(offset.saturating_add(hits.len()) as u64)))
    } else {
        None
    };
    // A search of partial matches replaces what was cut before it: there was nothing.
    let partial_value = match words {
        Some(_) => partial_json(&[], notes_stopped),
        None => partial_json(&partial, notes_stopped),
    };
    let mut out = envelope(
        plan,
        resolved,
        more,
        next,
        vaults,
        &unindexed,
        partial_value,
    );
    out.insert("hits", Value::Array(hits));
    if let Some(words) = words {
        out.insert("match", "partial");
        out.insert("words", words as u64);
    }
    Ok(Value::Object(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan_of(json: &str) -> Result<Plan> {
        let args = match exo_json::parse(json) {
            Ok(Value::Object(map)) => map,
            _ => panic!("not an object"),
        };
        let call = Call {
            tool: "search",
            args: &args,
            given: &args,
        };
        Plan::of(&call)
    }

    fn skipped(plan: &Plan) -> Vec<(&'static str, &'static str)> {
        let mut out = Vec::new();
        for s in &plan.skipped {
            out.push((s.scope, s.filter));
        }
        out
    }

    #[test]
    fn the_default_scope_is_code_and_notes() {
        let plan = plan_of(r#"{"query":"cache"}"#).unwrap();
        assert!(plan.code && plan.notes && !plan.commits && !plan.diffs);
        assert!(plan.skipped.is_empty());
        assert_eq!(plan.note_terms, 1);
    }

    #[test]
    fn a_filter_a_scope_lacks_skips_the_scope_in_contract_order() {
        let plan = plan_of(
            r#"{"query":"a b","scope":["diffs","notes","code","commits"],"since":"main","lang":["rust"],"author":{"id":"x"}}"#,
        )
        .unwrap();
        assert!(!plan.code && !plan.notes && !plan.commits && !plan.diffs);
        assert_eq!(
            skipped(&plan),
            vec![
                ("code", "author"),
                ("code", "since"),
                ("notes", "lang"),
                ("notes", "since"),
                ("commits", "lang"),
                ("commits", "author.id"),
                ("diffs", "lang"),
                ("diffs", "author.id"),
            ]
        );
        assert_eq!(plan.note_terms, 2);
    }

    #[test]
    fn a_date_bounds_notes_and_anything_else_skips_them() {
        let plan = plan_of(r#"{"query":"x","scope":["notes"],"since":"2026-01-02","as_of":"2026-03-04T05:06:07Z"}"#).unwrap();
        assert!(plan.notes);
        assert_eq!(plan.note_since.day(), NoteDate::parse("2026-01-02"));
        assert_eq!(plan.note_as_of.day(), NoteDate::parse("2026-03-04"));
        let plan = plan_of(r#"{"query":"x","scope":["notes"],"until":"v1"}"#).unwrap();
        assert!(!plan.notes);
        assert_eq!(skipped(&plan), vec![("notes", "until")]);
    }

    #[test]
    fn only_notes_are_searched_without_the_punctuation_of_a_sentence() {
        let plan = plan_of(r#"{"query":"(When does  f() launch, Launch?)"}"#).unwrap();
        assert_eq!(plan.pattern.query, "(When does  f() launch, Launch?)");
        assert_eq!(plan.note_pattern.query, "When does f() launch Launch");
        assert_eq!(plan.note_terms, 4);
        for mode in ["literal", "regex"] {
            let plan = plan_of(&format!(r#"{{"query":"launch?","mode":"{mode}"}}"#)).unwrap();
            assert_eq!(plan.note_pattern, plan.pattern);
        }
    }

    #[test]
    fn grouping_applies_to_some_scopes_only() {
        let plan =
            plan_of(r#"{"query":"x","scope":["code","notes","commits"],"group_by":"author"}"#)
                .unwrap();
        assert!(!plan.code && plan.notes && plan.commits);
        assert_eq!(skipped(&plan), vec![("code", "group_by")]);
        let plan = plan_of(r#"{"query":"x","scope":["code","notes","commits"],"group_by":"lang"}"#)
            .unwrap();
        assert!(plan.code && !plan.notes && !plan.commits);
    }

    #[test]
    fn a_query_that_cannot_run_is_refused_first() {
        let error = match plan_of(r#"{"query":"(","mode":"regex","author":{"nope":1}}"#) {
            Err(error) => error,
            Ok(_) => panic!("accepted"),
        };
        assert_eq!(error.code, "invalid_argument");
        assert_eq!(error.field(), Some("query"));
        let error = match plan_of(r#"{"query":"x","author":{"nope":1}}"#) {
            Err(error) => error,
            Ok(_) => panic!("accepted"),
        };
        assert_eq!(error.field(), Some("author"));
    }

    #[test]
    fn a_vault_argument_selects_among_the_readable() {
        let readable = vec![
            "person/alex".to_string(),
            "team/core".to_string(),
            "team/web".to_string(),
        ];
        let all = selected_vaults(&readable, None);
        assert!(all.all);
        assert_eq!(all.names, readable);
        let some = selected_vaults(&readable, Some(&["team/*".to_string()]));
        assert!(!some.all);
        assert_eq!(
            some.names,
            vec!["team/core".to_string(), "team/web".to_string()]
        );
        let none = selected_vaults(&readable, Some(&["org/x".to_string()]));
        assert!(none.names.is_empty() && !none.all);
    }

    #[test]
    fn shares_are_of_the_best_finite_score() {
        let mut scores = vec![2.0, 1.0, f64::NAN, 0.5];
        normalise(&mut scores);
        assert_eq!(scores, vec![1.0, 0.5, 0.0, 0.25]);
        let mut none = vec![0.0, 0.0];
        normalise(&mut none);
        assert_eq!(none, vec![1.0, 1.0]);
    }
}
