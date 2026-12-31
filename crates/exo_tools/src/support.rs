//! What several tools share: the reference's `src/mcp/support.rs`.

use exo_config::Config;
use exo_git::Oid;
use exo_history::query::{ResolvedAs, View, WhenBound};
use exo_history::when::{WhenDate, format_rfc3339};
use exo_json::{ObjectBuilder, Value};
use exo_mcp::ToolError;

use crate::err::{self, Result, not_found, not_indexed};
use crate::store::{RepoView, find_head};

/// The most commits a reachability question reads before it gives up.
pub const ANCESTOR_LIMIT: usize = 1_000_000;

/// The configured repositories a `repo` argument selects, sorted.
pub fn expand_repos(config: &Config, patterns: Option<&[String]>) -> Result<Vec<String>> {
    exo_cli::status::expand_repos(config, patterns)
}

const NAMED_IN_MESSAGE: usize = 5;

/// The error of a call that found nothing in what is indexed while part of what it
/// was asked to look in is not indexed yet.
pub fn found_nothing_yet(what: &str, unindexed: &[String], vault: bool) -> ToolError {
    let mut missing: Vec<String> = Vec::new();
    if !unindexed.is_empty() {
        let mut named: Vec<&str> = Vec::new();
        for repo in unindexed.iter().take(NAMED_IN_MESSAGE) {
            named.push(repo.as_str());
        }
        let rest = unindexed.len().saturating_sub(named.len());
        let rest = if rest == 0 {
            String::new()
        } else {
            format!(" and {rest} more")
        };
        missing.push(format!(
            "{} selected {} not indexed yet ({}{rest})",
            unindexed.len(),
            if unindexed.len() == 1 {
                "repository is"
            } else {
                "repositories are"
            },
            named.join(", ")
        ));
    }
    if vault {
        missing.push("the vault is not indexed yet".to_string());
    }
    not_indexed(&format!(
        "{what} in what is indexed, and {}: it may be there; status lists what is indexed, and repo can name the repositories that are",
        missing.join(", and ")
    ))
}

pub const WHEN_SINCE: u32 = 0;
pub const WHEN_UNTIL: u32 = 1;
pub const WHEN_AS_OF: u32 = 2;
pub const WHEN_REF: u32 = 3;
pub const WHEN_COMMIT: u32 = 4;

/// One entry of `resolved`: how a ref, commit or date argument was read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Resolved {
    pub input: String,
    pub as_: ResolvedAs,
    pub repo: String,
    pub ref_name: String,
    pub commit: Oid,
    /// RFC 3339.
    pub commit_time: String,
}

fn as_rank(as_: ResolvedAs) -> u8 {
    match as_ {
        ResolvedAs::Date => 0,
        ResolvedAs::Ref => 1,
        ResolvedAs::Commit => 2,
    }
}

impl Resolved {
    pub fn to_json(&self) -> Value {
        ObjectBuilder::new()
            .field("input", self.input.as_str())
            .field("as", self.as_.as_str())
            .field("repo", self.repo.as_str())
            .field("ref", self.ref_name.as_str())
            .field("commit", self.commit.to_hex())
            .field("commit_time", self.commit_time.as_str())
            .build()
    }
}

/// The `resolved` entry for the indexed head `head` of `view`.
pub fn resolved_ref(view: &mut RepoView, head: usize, input: &str) -> Result<Resolved> {
    let (ref_name, commit) = match view.heads.get(head) {
        Some(h) => (h.ref_name.clone(), h.commit),
        None => return Err(err::internal("no such head")),
    };
    let time = view.commit_time(&commit)?;
    Ok(Resolved {
        input: input.to_string(),
        as_: ResolvedAs::Ref,
        repo: view.repo_id.clone(),
        ref_name,
        commit,
        commit_time: format_rfc3339(time),
    })
}

fn is_hex_text(text: &str) -> bool {
    if text.len() < 7 {
        return false;
    }
    for c in text.chars() {
        if !c.is_ascii_hexdigit() {
            return false;
        }
    }
    true
}

/// Git's "no such revision", as `not_found`; anything else as it is.
fn rev_error(error: &exo_git::Error, trimmed: &str, repo_id: &str) -> ToolError {
    match error {
        exo_git::Error::NotFound(_)
        | exo_git::Error::Ambiguous(_)
        | exo_git::Error::Unsupported(_) => not_found(&format!(
            "{trimmed:?} is not a commit or a ref of {repo_id}"
        )),
        other => err::git(other),
    }
}

/// Whether a file system could hold a ref of this name. exo_git looks a name up as a
/// file under the repository, and a name no file can have comes back from it as an
/// I/O error ("File name too long") where git says the ref does not exist; names
/// like that are answered here as not found. No commit id is this long.
pub fn can_name_a_ref(name: &str) -> bool {
    if name.len() > 512 {
        return false;
    }
    for part in name.split('/') {
        if part.len() > 255 {
            return false;
        }
    }
    true
}

/// Resolves a revision (a tracked ref, any other ref, or a commit id of 7 to 64 hex
/// digits) for a tool that reads code at it. A tracked ref means its indexed head.
pub fn resolved_rev(view: &mut RepoView, head: usize, input: &str) -> Result<Resolved> {
    let trimmed = input.trim();
    if let Some(tracked) = find_head(&view.heads, Some(trimmed)) {
        return resolved_ref(view, tracked, input);
    }
    if !can_name_a_ref(trimmed) {
        return Err(not_found(&format!(
            "{trimmed:?} is not a commit or a ref of {}",
            view.repo_id
        )));
    }
    let commit = match view.git.repo.resolve_rev(trimmed) {
        Ok(commit) => commit,
        Err(e) => return Err(rev_error(&e, trimmed, &view.repo_id)),
    };
    let ref_name = match tracked_ref_reaching(view, head, &commit)? {
        Some(at) => match view.heads.get(at) {
            Some(h) => h.ref_name.clone(),
            None => return Err(err::internal("no such head")),
        },
        None => return Err(untracked(trimmed, &view.repo_id)),
    };
    let as_ = if is_hex_text(trimmed) && commit.to_hex().starts_with(&trimmed.to_ascii_lowercase())
    {
        ResolvedAs::Commit
    } else {
        ResolvedAs::Ref
    };
    let time = view.commit_time(&commit)?;
    Ok(Resolved {
        input: input.to_string(),
        as_,
        repo: view.repo_id.clone(),
        ref_name,
        commit,
        commit_time: format_rfc3339(time),
    })
}

/// The error for a commit that exists in the mirror but that no tracked ref reaches.
pub fn untracked(input: &str, repo_id: &str) -> ToolError {
    not_found(&format!(
        "{input:?} is not a commit or a ref on a tracked ref of {repo_id}"
    ))
}

fn is_ancestor(view: &mut RepoView, commit: &Oid, tip: &Oid) -> Result<bool> {
    match view.git.repo.is_ancestor(commit, tip, ANCESTOR_LIMIT) {
        Ok(yes) => Ok(yes),
        Err(e) => Err(err::git(&e)),
    }
}

/// The tracked ref (its place in `view.heads`) that reaches `commit`, `preferred`
/// first, then the others in tracked order; `None` when none does.
pub fn tracked_ref_reaching(
    view: &mut RepoView,
    preferred: usize,
    commit: &Oid,
) -> Result<Option<usize>> {
    let mut order: Vec<usize> = Vec::with_capacity(view.heads.len());
    if preferred < view.heads.len() {
        order.push(preferred);
    }
    for i in 0..view.heads.len() {
        if i != preferred {
            order.push(i);
        }
    }
    for at in &order {
        if let Some(h) = view.heads.get(*at) {
            if h.commit == *commit {
                return Ok(Some(*at));
            }
        }
    }
    // Being indexed says something of these heads only while the index has them: a sync
    // may have put others there since the view was opened (the config can drop a ref of
    // a running server, issue #329). The view's own files may be gone then, so they are
    // not asked; and what they said counts only when the index still had these heads
    // after they were read, where the reference reads both from one snapshot.
    let mut same = view.is_current();
    let mut indexed = false;
    if same {
        let found = view.commit_indexed(commit);
        same = view.is_current();
        match found {
            Ok(found) => indexed = same && found,
            Err(e) => {
                if same {
                    return Err(e);
                }
            }
        }
    }
    if indexed || !same {
        if indexed && order.len() == 1 {
            return Ok(Some(preferred));
        }
        for at in &order {
            let tip = match view.heads.get(*at) {
                Some(h) => h.commit,
                None => continue,
            };
            if is_ancestor(view, commit, &tip)? {
                return Ok(Some(*at));
            }
        }
    }
    if !same {
        // The mirror may have moved a ref that is not tracked any more, so it is not
        // asked. Until the next call opens a new view, other commits are not found.
        return Ok(None);
    }
    // Fetched but not indexed: the mirror says where the refs point now.
    for at in &order {
        let (name, indexed_tip) = match view.heads.get(*at) {
            Some(h) => (h.ref_name.clone(), h.commit),
            None => continue,
        };
        let tip = match view.git.repo.resolve_ref(&name) {
            Ok((_, tip)) => tip,
            Err(exo_git::Error::NotFound(_)) => continue,
            Err(e) => return Err(err::git(&e)),
        };
        if tip != indexed_tip && is_ancestor(view, commit, &tip)? {
            return Ok(Some(*at));
        }
    }
    if indexed {
        Ok(Some(preferred))
    } else {
        Ok(None)
    }
}

/// What a `since`, `until` or `as_of` argument came to in one repository.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Bound {
    /// The argument was not given, or bounds nothing here.
    Open,
    At(Oid),
    /// The bound selects nothing here.
    Nothing,
}

impl Bound {
    pub fn commit(self) -> Option<Oid> {
        match self {
            Bound::At(commit) => Some(commit),
            _ => None,
        }
    }
}

/// One `When` argument of a call, read in each selected repository in turn.
pub struct WhenArg<'a> {
    argument: u32,
    name: &'static str,
    input: Option<&'a str>,
    is_date: bool,
    tried: usize,
    found: usize,
}

/// `resolve_when` of exo_history against one head of a view, with the two cases the
/// reference answers from the whole repository and one ref's history index cannot:
/// the name of another tracked ref means that ref's indexed head (and is reported
/// under that ref), and a commit that only another tracked ref's index holds is
/// indexed all the same.
pub fn history_resolve_when(
    view: &mut RepoView,
    head: usize,
    input: &str,
    bound: WhenBound,
) -> core::result::Result<exo_history::query::Resolved, exo_history::Error> {
    let trimmed = input.trim();
    let is_date = WhenDate::parse(trimmed).is_some();
    if !is_date && !can_name_a_ref(trimmed) {
        return Err(exo_history::Error::NotFound(format!(
            "{trimmed:?} is not a commit or a ref of {}",
            view.repo_id
        )));
    }
    if !is_date {
        if let Some(tracked) = find_head(&view.heads, Some(trimmed)) {
            let (ref_name, commit) = match view.heads.get(tracked) {
                Some(h) => (h.ref_name.clone(), h.commit),
                None => return Err(exo_history::Error::Internal(String::from("no such head"))),
            };
            let commit_time = match view.commit_time(&commit) {
                Ok(time) => time,
                Err(e) => {
                    return Err(exo_history::Error::Internal(
                        err::bare_message(&e).to_string(),
                    ));
                }
            };
            return Ok(exo_history::query::Resolved {
                input: input.to_string(),
                as_: ResolvedAs::Ref,
                ref_name,
                commit,
                commit_time,
            });
        }
    }
    let first = {
        let parts = match view.history_parts(head) {
            Ok(parts) => parts,
            Err(e) => {
                if e.code == "not_indexed" {
                    return Err(exo_history::Error::NotIndexed(e.message));
                }
                return Err(exo_history::Error::Internal(
                    err::bare_message(&e).to_string(),
                ));
            }
        };
        let mut source = exo_history::RepoSource::new(parts.repo);
        let mut hv = View {
            index: parts.index,
            lookup: parts.lookup,
            source: &mut source,
            repo_id: parts.repo_id,
            ref_name: parts.ref_name,
        };
        exo_history::query::resolve_when(&mut hv, input, bound)
    };
    let why = match first {
        Err(exo_history::Error::NotIndexed(why)) => why,
        other => return other,
    };
    if is_date {
        return Err(exo_history::Error::NotIndexed(why));
    }
    // The commit exists and this ref's index does not hold it: another ref's may.
    let commit = match view.git.repo.resolve_rev(trimmed) {
        Ok(commit) => commit,
        Err(_) => return Err(exo_history::Error::NotIndexed(why)),
    };
    let elsewhere = view.commit_indexed(&commit).unwrap_or_default();
    if !elsewhere {
        return Err(exo_history::Error::NotIndexed(why));
    }
    let ref_name = match view.heads.get(head) {
        Some(h) => h.ref_name.clone(),
        None => return Err(exo_history::Error::Internal(String::from("no such head"))),
    };
    let commit_time = match view.commit_time(&commit) {
        Ok(time) => time,
        Err(e) => {
            return Err(exo_history::Error::Internal(
                err::bare_message(&e).to_string(),
            ));
        }
    };
    let as_ = if is_hex_text(trimmed) && commit.to_hex().starts_with(&trimmed.to_ascii_lowercase())
    {
        ResolvedAs::Commit
    } else {
        ResolvedAs::Ref
    };
    Ok(exo_history::query::Resolved {
        input: input.to_string(),
        as_,
        ref_name,
        commit,
        commit_time,
    })
}

impl<'a> WhenArg<'a> {
    pub fn new(argument: u32, name: &'static str, input: Option<&'a str>) -> WhenArg<'a> {
        let is_date = match input {
            Some(text) => WhenDate::parse(text.trim()).is_some(),
            None => false,
        };
        WhenArg {
            argument,
            name,
            input,
            is_date,
            tried: 0,
            found: 0,
        }
    }

    pub fn is_date(&self) -> bool {
        self.is_date
    }

    pub fn input(&self) -> Option<&'a str> {
        self.input
    }

    /// Reads the argument in one repository and records how it resolved.
    pub fn resolve(
        &mut self,
        view: &mut RepoView,
        head: usize,
        resolved: &mut ResolvedSet,
    ) -> Result<Bound> {
        let input = match self.input {
            Some(input) => input,
            None => return Ok(Bound::Open),
        };
        self.tried = self.tried.saturating_add(1);
        let lower = self.argument == WHEN_SINCE;
        let bound = if lower {
            WhenBound::Lower
        } else {
            WhenBound::Upper
        };
        let entry = match history_resolve_when(view, head, input, bound) {
            Ok(entry) => Resolved {
                input: entry.input,
                as_: entry.as_,
                repo: view.repo_id.clone(),
                ref_name: entry.ref_name,
                commit: entry.commit,
                commit_time: format_rfc3339(entry.commit_time),
            },
            Err(exo_history::Error::NotFound(_)) => {
                if self.is_date {
                    self.found = self.found.saturating_add(1);
                    return Ok(if lower { Bound::Open } else { Bound::Nothing });
                }
                return Ok(Bound::Nothing);
            }
            Err(exo_history::Error::NotIndexed(why)) => {
                if self.argument == WHEN_AS_OF {
                    match resolved_rev(view, head, input) {
                        Ok(entry) => entry,
                        Err(e) => {
                            if e.code == "not_found" {
                                return Ok(Bound::Nothing);
                            }
                            return Err(e);
                        }
                    }
                } else {
                    if let Ok(commit) = view.git.repo.resolve_rev(input.trim()) {
                        if tracked_ref_reaching(view, head, &commit)?.is_none() {
                            return Ok(Bound::Nothing);
                        }
                    }
                    return Err(not_indexed(&why));
                }
            }
            Err(e) => return Err(err::history(&e)),
        };
        self.found = self.found.saturating_add(1);
        let commit = entry.commit;
        resolved.add(self.argument, entry);
        Ok(Bound::At(commit))
    }

    /// After every selected repository was tried: `not_found` when the argument is no
    /// date and no repository had it.
    pub fn check(&self) -> Result<()> {
        match self.input {
            Some(input) => {
                if !self.is_date && self.tried > 0 && self.found == 0 {
                    return Err(not_found(&format!(
                        "{}: {input:?} is not a date, and no selected repository has it as a commit or a ref",
                        self.name
                    )));
                }
                Ok(())
            }
            None => Ok(()),
        }
    }
}

/// The `resolved` list of an answer, gathered while the call runs.
#[derive(Clone, Debug, Default)]
pub struct ResolvedSet {
    entries: Vec<(u32, Resolved)>,
}

impl ResolvedSet {
    pub fn new() -> ResolvedSet {
        ResolvedSet::default()
    }

    pub fn add(&mut self, argument: u32, resolved: Resolved) {
        self.entries.push((argument, resolved));
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// The entries: one per argument and repository, sorted by argument (since,
    /// until, as_of, ref, commit), then repo, then ref.
    pub fn into_vec(mut self) -> Vec<Resolved> {
        self.entries.sort_by(|(a_arg, a), (b_arg, b)| {
            a_arg
                .cmp(b_arg)
                .then_with(|| a.repo.cmp(&b.repo))
                .then_with(|| a.ref_name.cmp(&b.ref_name))
                .then_with(|| a.input.cmp(&b.input))
                .then_with(|| a.commit.cmp(&b.commit))
                .then_with(|| as_rank(a.as_).cmp(&as_rank(b.as_)))
        });
        self.entries.dedup();
        let mut out = Vec::with_capacity(self.entries.len());
        for (_, entry) in self.entries {
            out.push(entry);
        }
        out
    }

    /// The entries as the `resolved` member of an answer.
    pub fn into_json(self) -> Value {
        let entries = self.into_vec();
        let mut out = Vec::with_capacity(entries.len());
        for entry in &entries {
            out.push(entry.to_json());
        }
        Value::Array(out)
    }
}

/// One page of `items`: the items from `offset`, at most `limit`, and whether more
/// follow.
pub fn page<T>(items: Vec<T>, offset: usize, limit: usize) -> (Vec<T>, bool) {
    let more = items.len() > offset.saturating_add(limit);
    let mut out = Vec::new();
    for (i, item) in items.into_iter().enumerate() {
        if i < offset {
            continue;
        }
        if out.len() >= limit {
            break;
        }
        out.push(item);
    }
    (out, more)
}

/// Bytes of `value` as compact JSON.
pub fn json_len(value: &Value) -> usize {
    exo_json::to_string(value).len()
}
