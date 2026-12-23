//! What the eight tool files share: the validated call they are handed, and the small
//! helpers every one of them needs (repository selection, `resolved` entries, paging,
//! the size budget of `map`, a canonical JSON text).
//!
//! Nothing here opens a file or a database; the `resolved` helpers read from a
//! repository view the tool already holds.

use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::{Map, Value};

use super::ToolName;
use super::types::{AuthorFilter, Lines, Resolved, ResolvedAs, Verbosity};
use crate::error::{Error, Result};
use crate::history::{self, WhenBound};
use crate::store::{Config, Head, RepoView, find_head};
use crate::util::{Oid, WhenDate, format_rfc3339, repo_glob_match};

// ---------------------------------------------------------------------------
// The call
// ---------------------------------------------------------------------------

/// One tool call after validation: what [`super::call_tool`] hands to a tool file.
///
/// The arguments already passed the tool's input schema and the rules stated in its
/// descriptions ([`super::schema`], [`super::rules`]), so the getters below never need to
/// fail: a wrong type, an unknown key or an out-of-range number was answered with
/// `invalid_argument` before the tool ran.
#[derive(Clone, Copy, Debug)]
pub struct Call<'a> {
    pub tool: ToolName,
    /// The arguments with every schema default filled in (`limit`, `mode`, `scope`,
    /// `depth`, `direction`, `first_parent`, `max_lines`, `budget_tokens`, `node`,
    /// `case_sensitive`, `verbosity`). Integers are JSON integers even when the client
    /// wrote `20.0`.
    pub args: &'a Map<String, Value>,
    /// The arguments exactly as the caller gave them, for a tool that must know whether
    /// a defaulted argument was written out.
    pub given: &'a Map<String, Value>,
    pub verbosity: Verbosity,
}

impl<'a> Call<'a> {
    /// True at `verbosity: detailed`.
    pub fn detailed(&self) -> bool {
        self.verbosity.is_detailed()
    }

    /// True when the argument is present, given or defaulted.
    pub fn has(&self, key: &str) -> bool {
        self.args.contains_key(key)
    }

    /// True when the caller wrote the argument out.
    pub fn was_given(&self, key: &str) -> bool {
        self.given.contains_key(key)
    }

    /// A string argument.
    pub fn str(&self, key: &str) -> Option<&'a str> {
        self.args.get(key).and_then(Value::as_str)
    }

    /// A string argument, owned.
    pub fn string(&self, key: &str) -> Option<String> {
        self.str(key).map(str::to_string)
    }

    /// A boolean argument.
    pub fn bool(&self, key: &str) -> Option<bool> {
        self.args.get(key).and_then(Value::as_bool)
    }

    /// A non-negative integer argument.
    pub fn u64(&self, key: &str) -> Option<u64> {
        self.args.get(key).and_then(Value::as_u64)
    }

    /// A non-negative integer argument that fits `u32`.
    pub fn u32(&self, key: &str) -> Option<u32> {
        self.u64(key).and_then(|n| u32::try_from(n).ok())
    }

    /// `limit`: 1 to 200, 20 when the caller gave none.
    pub fn limit(&self) -> usize {
        self.u64("limit").map_or(20, |n| n as usize)
    }

    /// `cursor`, when the caller continues an earlier page.
    pub fn cursor(&self) -> Option<&'a str> {
        self.str("cursor")
    }

    /// An array-of-strings argument (`repo`, `lang`, `kind`, `scope`), in the caller's
    /// order.
    pub fn strings(&self, key: &str) -> Option<Vec<String>> {
        let items = self.args.get(key)?.as_array()?;
        Some(
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect(),
        )
    }

    /// A `Lines` argument. The rules layer already checked that the first line is not
    /// after the last and that both fit `u32`.
    pub fn lines(&self, key: &str) -> Option<Lines> {
        let items = self.args.get(key)?.as_array()?;
        let first = u32::try_from(items.first()?.as_u64()?).ok()?;
        let last = u32::try_from(items.get(1)?.as_u64()?).ok()?;
        Some([first, last])
    }

    /// The `author` filter of `search` and `history`.
    pub fn author_filter(&self) -> Result<Option<AuthorFilter>> {
        self.parse("author")
    }

    /// One argument deserialised into a type of the caller's choice.
    pub fn parse<T: DeserializeOwned>(&self, key: &str) -> Result<Option<T>> {
        match self.args.get(key) {
            None => Ok(None),
            Some(value) => serde_json::from_value(value.clone())
                .map(Some)
                .map_err(|e| Error::invalid(key, e.to_string())),
        }
    }

    /// All arguments but the named ones, as one JSON object: `call.without(&["verbosity"])`
    /// is what `vault::AppendRequest` deserialises from.
    pub fn without(&self, keys: &[&str]) -> Value {
        Value::Object(
            self.args
                .iter()
                .filter(|(key, _)| !keys.contains(&key.as_str()))
                .map(|(key, value)| (key.clone(), value.clone()))
                .collect(),
        )
    }
}

/// Serialises a response type of [`super::types`] into the JSON a tool returns.
pub fn to_value<T: Serialize>(response: &T) -> Result<Value> {
    Ok(serde_json::to_value(response)?)
}

// ---------------------------------------------------------------------------
// Canonical JSON
// ---------------------------------------------------------------------------

/// The JSON text of `value` with the keys of every object in bytewise order and no
/// whitespace. Two equal values always give the same text, whatever order their keys
/// were inserted in, so the text can be hashed or compared.
pub fn canonical_json(value: &Value) -> String {
    let mut out = String::new();
    write_canonical(value, &mut out);
    out
}

fn write_canonical(value: &Value, out: &mut String) {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort_unstable();
            out.push('{');
            for (i, key) in keys.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                out.push_str(&Value::String(key.clone()).to_string());
                out.push(':');
                write_canonical(&map[key], out);
            }
            out.push('}');
        }
        Value::Array(items) => {
            out.push('[');
            for (i, item) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_canonical(item, out);
            }
            out.push(']');
        }
        scalar => out.push_str(&scalar.to_string()),
    }
}

// ---------------------------------------------------------------------------
// Repository selection
// ---------------------------------------------------------------------------

/// The configured repositories a `Repos` argument selects, in ascending id order and
/// without duplicates. `None` selects every configured repository.
///
/// An entry with a `*` is a glob over one path segment and may match nothing. An entry
/// without one names a repository, and `not_found` is returned when the config does not
/// list it: a typing mistake must not look like an empty result (contract rule 5).
pub fn expand_repos(config: &Config, patterns: Option<&[String]>) -> Result<Vec<String>> {
    let mut selected: Vec<String> = match patterns {
        None => config.repos.iter().map(|r| r.id.clone()).collect(),
        Some(patterns) => {
            let mut selected = Vec::new();
            for pattern in patterns {
                let before = selected.len();
                selected.extend(
                    config
                        .repos
                        .iter()
                        .filter(|r| repo_glob_match(pattern, &r.id))
                        .map(|r| r.id.clone()),
                );
                if selected.len() == before && !pattern.contains('*') {
                    return Err(Error::not_found(format!("no such repository: {pattern}")));
                }
            }
            selected
        }
    };
    selected.sort_unstable();
    selected.dedup();
    Ok(selected)
}

/// How many repository ids an error message spells out.
const NAMED_IN_MESSAGE: usize = 5;

/// The error of a call that found nothing while part of what it was asked to look in
/// has no index yet: `unindexed` holds the repositories a glob or the default selected
/// that were left out, and `vault` says the notes could not be searched either.
///
/// "Nothing found" would be a claim about places nobody looked in (contract rule 5).
/// `not_indexed` is the code for "it may exist, but the index cannot answer for that
/// scope". A call that did find something is answered from what is indexed.
pub fn found_nothing_yet(what: &str, unindexed: &[String], vault: bool) -> Error {
    let mut missing = Vec::new();
    if !unindexed.is_empty() {
        let named: Vec<&str> = unindexed
            .iter()
            .take(NAMED_IN_MESSAGE)
            .map(String::as_str)
            .collect();
        let rest = match unindexed.len() - named.len() {
            0 => String::new(),
            rest => format!(" and {rest} more"),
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
    Error::not_indexed(format!(
        "{what} in what is indexed, and {}: it may be there; status lists what is indexed, \
         and repo can name the repositories that are",
        missing.join(", and ")
    ))
}

// ---------------------------------------------------------------------------
// `resolved`
// ---------------------------------------------------------------------------

/// Position of `since` in a [`ResolvedSet`].
pub const WHEN_SINCE: u32 = 0;
/// Position of `until` in a [`ResolvedSet`].
pub const WHEN_UNTIL: u32 = 1;
/// Position of `as_of` in a [`ResolvedSet`].
pub const WHEN_AS_OF: u32 = 2;
/// Position of `ref` in a [`ResolvedSet`]: after the `When` arguments.
pub const WHEN_REF: u32 = 3;
/// Position of the `commit` argument of `read` in a [`ResolvedSet`].
pub const WHEN_COMMIT: u32 = 4;

/// What a `ref` argument stands for in one repository: the indexed head of that tracked
/// ref, under its full name. `input` is the argument as the caller wrote it.
///
/// Every tool that takes `ref` lists this entry for each repository that answered, so
/// one rule holds everywhere: `resolved` names what every `When` argument and every
/// `ref` argument came to, per repository.
pub fn resolved_ref(view: &RepoView, head: &Head, input: &str) -> Result<Resolved> {
    Ok(Resolved {
        input: input.to_string(),
        as_: ResolvedAs::Ref,
        repo: view.repo_id.clone(),
        ref_: head.ref_name.clone(),
        commit: head.commit,
        commit_time: format_rfc3339(view.mirror.commit(&head.commit)?.committer.time),
    })
}

/// What a commit id or a ref name stands for in the mirror of one repository, whether
/// or not the index describes that commit. `history::resolve_when` answers
/// `not_indexed` for a commit no tracked ref reaches; the text of a file needs no index
/// row, so `read` and the `as_of` of a code search come here for such a commit.
///
/// A tracked ref means its indexed head, not wherever the mirror has moved to since.
/// For anything else `ref` is a tracked ref that reaches the commit, `head` (the one the
/// call is about) if it does ([`tracked_ref_reaching`]). `not_found` when the mirror has
/// no such commit or ref, or no tracked ref reaches it (GC-6).
pub fn resolved_rev(view: &RepoView, head: &Head, input: &str) -> Result<Resolved> {
    let trimmed = input.trim();
    if let Some(tracked) = find_head(&view.heads, Some(trimmed)) {
        return resolved_ref(view, tracked, input);
    }
    let commit = view.mirror.resolve_rev(trimmed).map_err(|e| match e {
        Error::NotFound(_) => Error::not_found(format!(
            "{trimmed:?} is not a commit or a ref of {}",
            view.repo_id
        )),
        other => other,
    })?;
    let Some(ref_name) = tracked_ref_reaching(view, head, &commit)? else {
        return Err(untracked(trimmed, &view.repo_id));
    };
    let is_hex = trimmed.len() >= 7 && trimmed.chars().all(|c| c.is_ascii_hexdigit());
    Ok(Resolved {
        input: input.to_string(),
        as_: if is_hex && commit.to_hex().starts_with(&trimmed.to_ascii_lowercase()) {
            ResolvedAs::Commit
        } else {
            ResolvedAs::Ref
        },
        repo: view.repo_id.clone(),
        ref_: ref_name.to_string(),
        commit,
        commit_time: format_rfc3339(view.mirror.commit(&commit)?.committer.time),
    })
}

/// The `not_found` of a commit or ref the mirror holds but no tracked ref reaches, such
/// as the head of a branch the config does not list (GC-6). It is answered as if the
/// mirror did not have it: such code was never on a tracked ref.
pub fn untracked(input: &str, repo_id: &str) -> Error {
    Error::not_found(format!(
        "{input:?} is not a commit or a ref on a tracked ref of {repo_id}"
    ))
}

/// The tracked ref that reaches `commit`, `preferred` first, then the others in tracked
/// order; `None` when no tracked ref does (GC-6).
///
/// The mirror also holds branches and tags the config does not track, so a commit it
/// has is not necessarily one a tracked ref ever pointed at. A commit in the index is
/// on the history of an indexed head. Any other one must be reached from where the
/// mirror has a tracked ref now, which covers commits fetched but not yet indexed.
pub fn tracked_ref_reaching<'v>(
    view: &'v RepoView,
    preferred: &'v Head,
    commit: &Oid,
) -> Result<Option<&'v str>> {
    use rusqlite::OptionalExtension;
    let order: Vec<&Head> = std::iter::once(preferred)
        .chain(
            view.heads
                .iter()
                .filter(|h| h.ref_name != preferred.ref_name),
        )
        .collect();
    if let Some(head) = order.iter().find(|h| h.commit == *commit) {
        return Ok(Some(&head.ref_name));
    }
    // Being indexed says something of these heads only while the index has them: a sync may
    // have put others there since the view was opened. Both are read from one snapshot.
    let (indexed, now) = {
        let snapshot = view.conn.unchecked_transaction()?;
        let indexed = snapshot
            .prepare_cached("SELECT 1 FROM commits WHERE oid = ?1")?
            .query_row([commit], |_| Ok(()))
            .optional()?
            .is_some();
        let now = crate::store::heads(&snapshot)?;
        (indexed && now == view.heads, now)
    };
    if indexed || now != view.heads {
        if indexed && order.len() == 1 {
            return Ok(Some(&preferred.ref_name));
        }
        for head in &order {
            if view.mirror.is_ancestor(commit, &head.commit)? {
                return Ok(Some(&head.ref_name));
            }
        }
    }
    // Of the refs that are tracked still: another may be anywhere in the mirror. The file
    // is asked, not the open one, which may have been deleted.
    let now = match view.conn.path() {
        Some(path) => crate::store::db::heads_at(std::path::Path::new(path))?,
        None => now,
    };
    for head in &order {
        if !now.iter().any(|h| h.ref_name == head.ref_name) {
            continue;
        }
        let tip = match view.mirror.resolve_ref(&head.ref_name) {
            Ok(target) => target.commit,
            Err(Error::NotFound(_)) => continue,
            Err(e) => return Err(e),
        };
        if tip != head.commit && view.mirror.is_ancestor(commit, &tip)? {
            return Ok(Some(&head.ref_name));
        }
    }
    // An indexed commit is on an indexed head's history even if no walk above saw it.
    Ok(indexed.then_some(preferred.ref_name.as_str()))
}

/// What a `When` argument comes to in one repository.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Bound {
    /// The argument was not given, or it is a lower bound older than every commit.
    Open,
    At(Oid),
    /// Nothing in this repository can be on the wanted side of it: an upper bound
    /// before the oldest commit, or a commit or ref of another repository.
    Nothing,
}

impl Bound {
    /// The commit of a bound that names one.
    pub fn commit(self) -> Option<Oid> {
        match self {
            Bound::At(commit) => Some(commit),
            _ => None,
        }
    }
}

/// One `When` argument (`since`, `until` or `as_of`) over all the repositories of a
/// call. `search` and `history` both read their bounds through it, so a date, a commit
/// and a ref mean the same thing in both and are reported the same way:
///
/// - what the argument came to in a repository is added to the [`ResolvedSet`];
/// - a date no commit of a repository satisfies is not an error: as a lower bound the
///   repository is read from its beginning ([`Bound::Open`]), as an upper bound it has
///   nothing in range ([`Bound::Nothing`]), and neither has an entry in `resolved`;
/// - a commit id or a ref name belongs to the repositories that have it. The others
///   have nothing in range, and [`WhenArg::check`] is `not_found` when none had it, so
///   a typing mistake does not look like an empty result.
pub struct WhenArg<'a> {
    /// [`WHEN_SINCE`], [`WHEN_UNTIL`] or [`WHEN_AS_OF`].
    argument: u32,
    name: &'static str,
    input: Option<&'a str>,
    is_date: bool,
    /// Repositories it was looked up in, and those it named something in.
    tried: usize,
    found: usize,
}

impl<'a> WhenArg<'a> {
    pub fn new(argument: u32, name: &'static str, input: Option<&'a str>) -> WhenArg<'a> {
        WhenArg {
            argument,
            name,
            input,
            is_date: input.is_some_and(|text| WhenDate::parse(text.trim()).is_some()),
            tried: 0,
            found: 0,
        }
    }

    /// True when the argument was given as a date or a time, not as a commit or a ref.
    pub fn is_date(&self) -> bool {
        self.is_date
    }

    /// Resolves the argument in one repository and records what it came to.
    ///
    /// `not_indexed` when a `since` or `until` names a commit of the mirror that a
    /// tracked ref reaches but the index does not describe yet: a commit range cannot
    /// be read without the index. An `as_of` at such a commit resolves
    /// ([`resolved_rev`]), because code can be read at any commit of a tracked ref. A
    /// commit no tracked ref reaches is not this repository's ([`untracked`], GC-6).
    pub fn resolve(
        &mut self,
        view: &RepoView,
        head: &Head,
        resolved: &mut ResolvedSet,
    ) -> Result<Bound> {
        let Some(input) = self.input else {
            return Ok(Bound::Open);
        };
        self.tried += 1;
        let lower = self.argument == WHEN_SINCE;
        let bound = if lower {
            WhenBound::Lower
        } else {
            WhenBound::Upper
        };
        let entry = match history::resolve_when(view, head, input, bound) {
            Ok(entry) => entry,
            // No commit is old enough. Below a lower bound that is the whole history;
            // above an upper bound it is nothing.
            Err(Error::NotFound(_)) if self.is_date => {
                self.found += 1;
                return Ok(if lower { Bound::Open } else { Bound::Nothing });
            }
            // A commit or a ref of another repository.
            Err(Error::NotFound(_)) => return Ok(Bound::Nothing),
            // A commit of the mirror that is not indexed. Unless a tracked ref reaches
            // it, it is not this repository's (GC-6): an untracked branch's commit.
            Err(Error::NotIndexed(_)) if self.argument == WHEN_AS_OF => {
                match resolved_rev(view, head, input) {
                    Ok(entry) => entry,
                    Err(Error::NotFound(_)) => return Ok(Bound::Nothing),
                    Err(e) => return Err(e),
                }
            }
            Err(Error::NotIndexed(why)) => {
                if let Ok(commit) = view.mirror.resolve_rev(input.trim())
                    && tracked_ref_reaching(view, head, &commit)?.is_none()
                {
                    return Ok(Bound::Nothing);
                }
                return Err(Error::NotIndexed(why));
            }
            Err(e) => return Err(e),
        };
        self.found += 1;
        let commit = entry.commit;
        resolved.add(self.argument, entry);
        Ok(Bound::At(commit))
    }

    /// `not_found` when the argument names a commit or a ref and no repository had it.
    pub fn check(&self) -> Result<()> {
        match self.input {
            Some(input) if !self.is_date && self.tried > 0 && self.found == 0 => {
                Err(Error::not_found(format!(
                    "{}: {input:?} is not a date, and no selected repository has it as a commit or a ref",
                    self.name
                )))
            }
            _ => Ok(()),
        }
    }
}

/// Collects the `resolved` list of a response: one entry per `When` argument and
/// repository (contract 3.2, `Base`), and one per `ref` argument and repository.
///
/// Entries may be added in any order, for example while fanning out over repositories.
/// [`ResolvedSet::into_vec`] returns them ordered by argument, then repository, then ref,
/// with exact duplicates removed, so a rebuilt index gives the same list.
#[derive(Clone, Debug, Default)]
pub struct ResolvedSet {
    entries: Vec<(u32, Resolved)>,
}

impl ResolvedSet {
    pub fn new() -> ResolvedSet {
        ResolvedSet::default()
    }

    /// Adds what one `When` argument resolved to in one repository. `argument` orders
    /// the arguments among themselves: [`WHEN_SINCE`], [`WHEN_UNTIL`], [`WHEN_AS_OF`],
    /// [`WHEN_REF`], [`WHEN_COMMIT`].
    pub fn add(&mut self, argument: u32, resolved: Resolved) {
        self.entries.push((argument, resolved));
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// The list for the response's `resolved` field.
    pub fn into_vec(mut self) -> Vec<Resolved> {
        self.entries.sort_by(|(a_arg, a), (b_arg, b)| {
            a_arg
                .cmp(b_arg)
                .then_with(|| a.repo.cmp(&b.repo))
                .then_with(|| a.ref_.cmp(&b.ref_))
                .then_with(|| a.input.cmp(&b.input))
                .then_with(|| a.commit.cmp(&b.commit))
                .then_with(|| a.as_.cmp(&b.as_))
        });
        self.entries.dedup();
        self.entries.into_iter().map(|(_, r)| r).collect()
    }
}

// ---------------------------------------------------------------------------
// Paging
// ---------------------------------------------------------------------------

/// One page of a list that is already in its contract order: the items from `offset`,
/// at most `limit` of them, and whether more follow (`Page.more`).
pub fn page<T>(items: Vec<T>, offset: usize, limit: usize) -> (Vec<T>, bool) {
    let more = items.len() > offset.saturating_add(limit);
    let page = items.into_iter().skip(offset).take(limit).collect();
    (page, more)
}

// ---------------------------------------------------------------------------
// The byte cap of every answer
// ---------------------------------------------------------------------------

/// The most bytes of compact JSON one answer holds (contract 3.2, "Cuts"). The MCP
/// result carries the JSON twice, as `structuredContent` and as text.
pub const ANSWER_MAX_BYTES: usize = 256 * 1024;

/// What a shortened content string keeps at least, in bytes.
const CUT_KEEPS: usize = 256;

/// The keys whose strings are verbatim content, and so may be shortened: a line or a
/// span of text, a commit's subject and body, a signature. Locations, ids and cursors
/// are never touched.
const CONTENT_KEYS: [&str; 4] = ["text", "body", "signature", "subject"];

/// The keys whose strings are locations, ids or cursors: the last guard of
/// [`fit_answer`] shortens every string but these, which a client passes back.
const LOCATION_KEYS: [&str; 18] = [
    "repo",
    "path",
    "commit",
    "symbol",
    "note",
    "checksum",
    "line_id",
    "vault",
    "cursor",
    "id",
    "write_id",
    "anchor",
    "head",
    "ref",
    "parents",
    "stopped_at",
    "key",
    "node",
];

/// The bytes `"cut":true,` adds to an object.
const CUT_MARK_BYTES: usize = 11;

/// How many times the last guard of [`fit_answer`] cuts a nested list before it gives
/// up: each time the longest list left loses what the answer is over by.
const LIST_ROUNDS: usize = 64;

fn json_len(value: &Value) -> usize {
    serde_json::to_vec(value).map_or(usize::MAX, |v| v.len())
}

/// Which strings a round of [`shorten_strings`] may shorten.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Strings {
    /// Those under [`CONTENT_KEYS`], or in a list under one.
    Content,
    /// Every string but those under [`LOCATION_KEYS`].
    AllButLocations,
}

impl Strings {
    /// Whether the strings under `key` (or in a list under it) may be shortened.
    fn under(self, key: &str) -> bool {
        match self {
            Strings::Content => CONTENT_KEYS.contains(&key),
            Strings::AllButLocations => !LOCATION_KEYS.contains(&key),
        }
    }
}

/// Keeps an answer within `cap` bytes of compact JSON, and says where it cut.
///
/// First the content strings (under [`CONTENT_KEYS`], or in a list under one) are
/// shortened, the longest first and all to the same length, never below
/// [`CUT_KEEPS`] bytes; each object that held one gets `"cut": true`. If that is not
/// enough, the longest list of the answer's own fields loses items from its end and the
/// answer itself gets `"cut": true`.
///
/// If the answer is still over (a list keeps at least one item, and one item can be
/// large), a last guard runs: every other string except locations, ids and cursors
/// ([`LOCATION_KEYS`]) is shortened the same way, and then the longest list with more
/// than one item anywhere in the answer loses items from its end, its object and the
/// answer saying `"cut": true`, until the answer fits or no list can lose more. Returns
/// whether anything was cut; the caller checks the size of what is left.
pub fn fit_answer(answer: &mut Value, cap: usize) -> bool {
    let mut cut = shorten_strings(answer, cap, Strings::Content);
    if json_len(answer) <= cap {
        return cut;
    }
    cut |= cut_top_list(answer, cap);
    if json_len(answer) <= cap {
        return cut;
    }
    // The last guard.
    cut |= shorten_strings(answer, cap, Strings::AllButLocations);
    for _ in 0..LIST_ROUNDS {
        if json_len(answer) <= cap || !cut_longest_list(answer, cap) {
            break;
        }
        cut = true;
    }
    cut
}

/// Shortens the strings `which` names, the longest first and all to one length, never
/// below [`CUT_KEEPS`], until the answer fits `cap` or nothing is left to shorten.
fn shorten_strings(answer: &mut Value, cap: usize, which: Strings) -> bool {
    let mut cut = false;
    // Escapes make the JSON longer than the strings, so it may take a few rounds.
    for _ in 0..4 {
        let size = json_len(answer);
        if size <= cap {
            return cut;
        }
        let mut lens = Vec::new();
        string_lens(answer, false, which, &mut lens);
        let Some(&longest) = lens.iter().max() else {
            break;
        };
        if longest <= CUT_KEEPS {
            break;
        }
        let over = size - cap;
        let saves = |keep: usize| -> usize {
            lens.iter()
                .filter(|&&n| n > keep)
                .map(|&n| (n - keep).saturating_sub(CUT_MARK_BYTES))
                .sum()
        };
        // The longest length to keep that saves enough, or the floor.
        let (mut lo, mut hi) = (CUT_KEEPS, longest);
        if saves(lo) < over {
            hi = lo;
        }
        while lo < hi {
            let mid = lo + (hi - lo).div_ceil(2);
            if saves(mid) >= over {
                lo = mid;
            } else {
                hi = mid - 1;
            }
        }
        shorten(answer, lo, false, which);
        cut = true;
    }
    cut
}

/// The longest list of the answer's own fields loses items from its end, keeping one,
/// and the answer gets `"cut": true`. False when no such list has two items.
fn cut_top_list(answer: &mut Value, cap: usize) -> bool {
    let size = json_len(answer);
    let Value::Object(fields) = answer else {
        return false;
    };
    let longest = fields
        .iter()
        .filter(|(_, v)| v.as_array().is_some_and(|a| a.len() > 1))
        .max_by_key(|(_, v)| json_len(v))
        .map(|(k, _)| k.clone());
    let Some(key) = longest else {
        return false;
    };
    if let Some(Value::Array(items)) = fields.get_mut(&key) {
        let mut over = (size + CUT_MARK_BYTES).saturating_sub(cap);
        while over > 0 && items.len() > 1 {
            let last = items.pop().map_or(0, |v| json_len(&v) + 1);
            over = over.saturating_sub(last);
        }
    }
    fields.insert("cut".to_string(), Value::Bool(true));
    true
}

/// The longest list with more than one item anywhere in the answer, by its bytes of
/// JSON, loses items from its end, keeping one; the object that holds it and the answer
/// get `"cut": true`. False when there is no such list.
fn cut_longest_list(answer: &mut Value, cap: usize) -> bool {
    let size = json_len(answer);
    let mut best: Option<(usize, Vec<Step>)> = None;
    longest_list(answer, &mut Vec::new(), &mut best);
    let Some((_, path)) = best else {
        return false;
    };
    let (last, parents) = path
        .split_last()
        .expect("a list below the answer has a path");
    let mut holder = &mut *answer;
    for step in parents {
        holder = match (holder, step) {
            (Value::Object(map), Step::Key(key)) => map.get_mut(key).expect("path from a walk"),
            (Value::Array(items), Step::Index(i)) => &mut items[*i],
            _ => return false,
        };
    }
    let list = match (&mut *holder, last) {
        (Value::Object(map), Step::Key(key)) => map.get_mut(key),
        (Value::Array(items), Step::Index(i)) => items.get_mut(*i),
        _ => None,
    };
    if let Some(Value::Array(items)) = list {
        let mut over = (size + 2 * CUT_MARK_BYTES).saturating_sub(cap);
        while over > 0 && items.len() > 1 {
            let gone = items.pop().map_or(0, |v| json_len(&v) + 1);
            over = over.saturating_sub(gone);
        }
    }
    if let Value::Object(map) = holder {
        map.insert("cut".to_string(), Value::Bool(true));
    }
    if let Value::Object(map) = answer {
        map.insert("cut".to_string(), Value::Bool(true));
    }
    true
}

/// One step from a value to a child: a key of an object or an index of a list.
enum Step {
    Key(String),
    Index(usize),
}

/// Walks `value` once and keeps in `best` the biggest list with more than one item,
/// with the path to it. Returns the bytes of `value` as compact JSON, near enough to
/// compare lists.
fn longest_list(value: &Value, at: &mut Vec<Step>, best: &mut Option<(usize, Vec<Step>)>) -> usize {
    match value {
        Value::Object(map) => {
            let mut size = 2 + map.len().saturating_sub(1);
            for (key, child) in map {
                at.push(Step::Key(key.clone()));
                size += key.len() + 3 + longest_list(child, at, best);
                at.pop();
            }
            size
        }
        Value::Array(items) => {
            let mut size = 2 + items.len().saturating_sub(1);
            for (i, item) in items.iter().enumerate() {
                at.push(Step::Index(i));
                size += longest_list(item, at, best);
                at.pop();
            }
            if items.len() > 1 && !at.is_empty() && best.as_ref().is_none_or(|(b, _)| size > *b) {
                let path = at
                    .iter()
                    .map(|step| match step {
                        Step::Key(key) => Step::Key(key.clone()),
                        Step::Index(i) => Step::Index(*i),
                    })
                    .collect();
                *best = Some((size, path));
            }
            size
        }
        other => json_len(other),
    }
}

/// The byte lengths of the strings `which` names under `value`.
fn string_lens(value: &Value, wanted: bool, which: Strings, out: &mut Vec<usize>) {
    match value {
        Value::Object(map) => {
            for (key, child) in map {
                string_lens(child, which.under(key), which, out);
            }
        }
        Value::Array(items) => {
            for item in items {
                string_lens(item, wanted, which, out);
            }
        }
        Value::String(s) if wanted => out.push(s.len()),
        _ => {}
    }
}

/// Shortens the strings `which` names under `value` to at most `keep` bytes, on a
/// character boundary. Each object that held one gets `"cut": true`; returns whether a
/// string was shortened that no object below has flagged yet.
fn shorten(value: &mut Value, keep: usize, wanted: bool, which: Strings) -> bool {
    match value {
        Value::Object(map) => {
            let mut any = false;
            for (key, child) in map.iter_mut() {
                any |= shorten(child, keep, which.under(key), which);
            }
            if any {
                map.insert("cut".to_string(), Value::Bool(true));
            }
            false
        }
        Value::Array(items) => {
            let mut any = false;
            for item in items {
                any |= shorten(item, keep, wanted, which);
            }
            any
        }
        Value::String(s) if wanted && s.len() > keep => {
            let mut at = keep;
            while !s.is_char_boundary(at) {
                at -= 1;
            }
            s.truncate(at);
            true
        }
        _ => false,
    }
}

// ---------------------------------------------------------------------------
// The size budget of `map`
// ---------------------------------------------------------------------------

/// The size of a response as `budget_tokens` counts it: the UTF-8 bytes of its compact
/// JSON divided by 4, rounded up.
pub fn json_tokens<T: Serialize>(response: &T) -> Result<u64> {
    let bytes = serde_json::to_vec(response)?.len() as u64;
    Ok(bytes.div_ceil(4))
}

/// The largest `n` in `0..=max` for which `fits(n)` is true, found in about `log2(max)`
/// calls. `fits` must be monotone: if it holds for `n` it holds for everything smaller.
/// Returns 0 when nothing fits, which is the smallest cut there is.
pub fn largest_fitting(max: usize, mut fits: impl FnMut(usize) -> Result<bool>) -> Result<usize> {
    if fits(max)? {
        return Ok(max);
    }
    // Invariant: `low` fits (or is 0), `high` does not.
    let (mut low, mut high) = (0usize, max);
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if fits(middle)? {
            low = middle;
        } else {
            high = middle;
        }
    }
    Ok(low)
}

/// Cuts a response to `budget_tokens`.
///
/// `cut(n)` builds the response with every list shortened to at most `n` items; `longest`
/// is the length of the longest list, so `cut(longest)` is the whole response. Returns
/// the largest version that fits and whether anything was cut (`MapResult.truncated`).
/// When even `cut(0)` is over the budget it is returned all the same: the fixed fields
/// of a response cannot be cut.
pub fn fit_to_budget<T: Serialize>(
    budget_tokens: u64,
    longest: usize,
    cut: impl Fn(usize) -> T,
) -> Result<(T, bool)> {
    let kept = largest_fitting(longest, |n| Ok(json_tokens(&cut(n))? <= budget_tokens))?;
    Ok((cut(kept), kept < longest))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mcp::types::ResolvedAs;
    use crate::util::Oid;
    use serde_json::json;

    /// A view that was open while a sync put another branch in the place of its own does not
    /// say that a commit of the new one is on the old one.
    #[test]
    fn a_commit_that_came_after_the_view_is_not_on_its_ref() {
        use crate::store::testkit::TestRoot;
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = crate::git::testkit::TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        let first = repo.commit("Add a");
        repo.write("a.txt", "a, and more\n");
        repo.commit("Change a");
        repo.git(&["checkout", "-q", "--orphan", "dev"]);
        repo.write("d.txt", "d\n");
        let other = repo.commit("Add d");
        repo.git(&["checkout", "-q", "main"]);
        let t = TestRoot::new(tmp.path().join("root"), &[("x/one", &repo)]);
        let mut root = t.root.clone();
        let lease = t.lease();
        crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
        let view = RepoView::open(&root, "x/one").unwrap();
        let reaching = |commit| tracked_ref_reaching(&view, view.default_head(), commit).unwrap();
        assert_eq!(reaching(&first), Some("refs/heads/main"));
        assert_eq!(reaching(&other), None);
        // Meanwhile its branch moves to where the new one is not.
        repo.git(&["checkout", "-q", "--orphan", "else"]);
        repo.write("e.txt", "e\n");
        let elsewhere = repo.commit("Add e");
        repo.git(&["branch", "-f", "main"]);
        root.config.repos[0].refs = vec!["dev".into()];
        crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
        assert!(view.mirror.has_commit(&elsewhere));
        assert_eq!(reaching(&elsewhere), None);
        assert_eq!(reaching(&other), None);
        // Its own are, though the index has them no more.
        assert_eq!(reaching(&first), Some("refs/heads/main"));

        // The same when the shard was deleted and made again: the open one still has main.
        root.config.repos[0].refs = vec!["main".into()];
        crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
        let view = RepoView::open(&root, "x/one").unwrap();
        let entry = root.config.repos.pop().unwrap();
        crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
        assert!(!root.shard_path("x/one").exists());
        repo.git(&["checkout", "-q", "--orphan", "far"]);
        repo.write("f.txt", "f\n");
        let far = repo.commit("Add f");
        repo.git(&["branch", "-f", "main"]);
        root.config.repos.push(crate::store::RepoConfig {
            refs: vec!["dev".into()],
            ..entry
        });
        crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
        assert!(view.mirror.has_commit(&far));
        let on = tracked_ref_reaching(&view, view.default_head(), &far).unwrap();
        assert_eq!(on, None);
    }

    #[test]
    fn an_answer_under_the_cap_is_left_as_it_is() {
        let mut answer = json!({"more": false, "hits": [{"text": ["short"]}]});
        let before = answer.clone();
        assert!(!fit_answer(&mut answer, 1000));
        assert_eq!(answer, before);
    }

    #[test]
    fn long_content_is_shortened_evenly_and_each_holder_says_cut() {
        let long = "é".repeat(5000);
        let mut answer = json!({
            "more": false,
            "cursor_like": "x".repeat(3000),
            "hits": [
                {"loc": {"path": "a"}, "text": [long.clone()]},
                {"loc": {"path": "b"}, "text": ["short"]},
                {"loc": {"path": "c"}, "commit": {"subject": "s", "body": long.clone()}},
            ]
        });
        assert!(fit_answer(&mut answer, 8000));
        assert!(json_len(&answer) <= 8000, "{}", json_len(&answer));
        let hits = answer["hits"].as_array().unwrap();
        assert_eq!(
            hits.len(),
            3,
            "no hit is dropped while strings can be shortened"
        );
        assert_eq!(hits[0]["cut"], true);
        assert!(hits[1].get("cut").is_none(), "a short line is whole");
        assert_eq!(hits[2]["commit"]["cut"], true);
        assert!(
            hits[2].get("cut").is_none(),
            "the commit, not the hit, held it"
        );
        // Cut on a character boundary, and to the same length.
        let a = hits[0]["text"][0].as_str().unwrap();
        let b = hits[2]["commit"]["body"].as_str().unwrap();
        assert!(a.len() < long.len() && a.len().abs_diff(b.len()) <= 1);
        // What is not content is never touched.
        assert_eq!(answer["cursor_like"].as_str().unwrap().len(), 3000);
        assert!(answer.get("cut").is_none());
    }

    #[test]
    fn a_list_too_long_even_when_shortened_loses_its_tail() {
        let items: Vec<Value> = (0..500)
            .map(|i| json!({"loc": {"path": format!("file-{i:04}.rs")}, "text": ["x".repeat(400)]}))
            .collect();
        let mut answer = json!({"more": false, "hits": items});
        assert!(fit_answer(&mut answer, 64 * 1024));
        assert!(json_len(&answer) <= 64 * 1024);
        assert_eq!(answer["cut"], true);
        let hits = answer["hits"].as_array().unwrap();
        assert!(hits.len() < 500 && hits.len() > 100, "{}", hits.len());
        assert_eq!(
            hits[0]["loc"]["path"], "file-0000.rs",
            "the tail goes, not the head"
        );
    }

    /// The last guard: one item whose long strings are not content (an observation
    /// line's unsourced marker), and a list nested inside one item (its sources).
    #[test]
    fn strings_and_lists_below_one_item_are_cut_too() {
        let cap = 64 * 1024;
        let loc = json!({"note": "n.md", "checksum": "sha256:00", "line_id": "abcdef012345"});
        let mut answer = json!({"loc": loc, "text": "t".repeat(1000), "lines": [
            {"loc": loc, "category": "fact", "unsourced": "m".repeat(300_000), "sources": []}
        ]});
        assert!(fit_answer(&mut answer, cap));
        assert!(json_len(&answer) <= cap, "{}", json_len(&answer));
        assert_eq!(answer["lines"][0]["cut"], true);
        assert_eq!(answer["lines"][0]["loc"], loc, "a location is never cut");
        assert_eq!(answer["lines"][0]["category"], "fact");

        let sources: Vec<Value> = (0..8000)
            .map(|i| json!({"target": format!("source {i}"), "resolved": true}))
            .collect();
        let mut answer = json!({"loc": loc, "lines": [{"loc": loc, "sources": sources}]});
        assert!(fit_answer(&mut answer, cap));
        assert!(json_len(&answer) <= cap, "{}", json_len(&answer));
        assert_eq!(answer["cut"], true);
        assert_eq!(answer["lines"][0]["cut"], true);
        let kept = answer["lines"][0]["sources"].as_array().unwrap();
        assert!(kept.len() > 1000 && kept.len() < 8000, "{}", kept.len());
        assert_eq!(kept[0]["target"], "source 0", "the tail goes, not the head");

        // Locations alone over the cap: what is left is still over, and the caller
        // refuses it.
        let mut answer = json!({"loc": {"path": "p".repeat(cap)}});
        fit_answer(&mut answer, cap);
        assert!(json_len(&answer) > cap);
    }

    fn config(ids: &[&str]) -> Config {
        let mut text = String::from("schema = 2\norganisation = \"alex\"\n");
        for id in ids {
            text.push_str(&format!(
                "[[repo]]\nurl = \"https://{id}.git\"\nid = \"{id}\"\n"
            ));
        }
        Config::parse(&text).unwrap()
    }

    #[test]
    fn call_getters_read_validated_arguments() {
        let args = json!({
            "query": "price", "limit": 50, "case_sensitive": true,
            "repo": ["b", "a"], "lines": [3, 9], "verbosity": "detailed",
            "author": {"kind": "ai"}
        });
        let given = json!({"query": "price"});
        let call = Call {
            tool: ToolName::Search,
            args: args.as_object().unwrap(),
            given: given.as_object().unwrap(),
            verbosity: Verbosity::Detailed,
        };
        assert!(call.detailed());
        assert_eq!(call.str("query"), Some("price"));
        assert_eq!(call.string("query").as_deref(), Some("price"));
        assert_eq!(call.limit(), 50);
        assert_eq!(call.u32("limit"), Some(50));
        assert_eq!(call.bool("case_sensitive"), Some(true));
        assert_eq!(call.strings("repo").unwrap(), ["b", "a"]);
        assert_eq!(call.lines("lines"), Some([3, 9]));
        assert_eq!(call.cursor(), None);
        assert!(call.has("limit") && !call.was_given("limit"));
        assert!(call.was_given("query"));
        assert_eq!(
            call.author_filter().unwrap().unwrap().kind,
            Some(crate::mcp::types::AuthorKind::Ai)
        );
        assert_eq!(call.str("missing"), None);
        assert_eq!(call.strings("missing"), None);
        let rest = call.without(&["verbosity", "author"]);
        assert!(rest.get("verbosity").is_none() && rest.get("author").is_none());
        assert_eq!(rest["query"], "price");

        let empty = Map::new();
        let bare = Call {
            tool: ToolName::Search,
            args: &empty,
            given: &empty,
            verbosity: Verbosity::Concise,
        };
        assert_eq!(bare.limit(), 20);
        assert!(!bare.detailed());
    }

    #[test]
    fn canonical_json_sorts_keys_at_every_level() {
        let a: Value =
            serde_json::from_str(r#"{"b":1,"a":{"z":[{"y":1,"x":2}],"k":"v"}}"#).unwrap();
        let b: Value =
            serde_json::from_str(r#"{"a":{"k":"v","z":[{"x":2,"y":1}]},"b":1}"#).unwrap();
        assert_eq!(
            canonical_json(&a),
            r#"{"a":{"k":"v","z":[{"x":2,"y":1}]},"b":1}"#
        );
        assert_eq!(canonical_json(&a), canonical_json(&b));
        assert_eq!(canonical_json(&json!("a\"b")), r#""a\"b""#);
        assert_eq!(canonical_json(&json!([1, null, true])), "[1,null,true]");
    }

    #[test]
    fn repos_expand_in_id_order() {
        let cfg = config(&[
            "github.com/acme/web",
            "github.com/acme/payments",
            "github.com/other/tool",
        ]);
        assert_eq!(
            expand_repos(&cfg, None).unwrap(),
            [
                "github.com/acme/payments",
                "github.com/acme/web",
                "github.com/other/tool"
            ]
        );
        let pick = |patterns: &[&str]| {
            let owned: Vec<String> = patterns.iter().map(|p| p.to_string()).collect();
            expand_repos(&cfg, Some(&owned))
        };
        assert_eq!(
            pick(&["github.com/acme/*"]).unwrap(),
            ["github.com/acme/payments", "github.com/acme/web"]
        );
        // Overlapping entries select a repository once.
        assert_eq!(
            pick(&["github.com/acme/web", "github.com/*/web"]).unwrap(),
            ["github.com/acme/web"]
        );
        // '*' stays inside one segment.
        assert!(pick(&["github.com/*"]).unwrap().is_empty());
        // A glob may match nothing; a plain id that is not configured is an error.
        assert!(pick(&["gitlab.com/*/*"]).unwrap().is_empty());
        let err = pick(&["github.com/acme/paymnets"]).unwrap_err();
        assert_eq!(err.code(), "not_found");
        assert!(err.to_string().contains("paymnets"));
    }

    fn resolved(input: &str, repo: &str, byte: u8) -> Resolved {
        Resolved {
            input: input.into(),
            as_: ResolvedAs::Date,
            repo: repo.into(),
            ref_: "refs/heads/main".into(),
            commit: Oid::from_bytes(&[byte; 20]).unwrap(),
            commit_time: "2026-09-29T10:00:00Z".into(),
        }
    }

    #[test]
    fn resolved_entries_come_out_in_one_order() {
        let mut one = ResolvedSet::new();
        assert!(one.is_empty());
        one.add(WHEN_UNTIL, resolved("2026-09-30", "b", 2));
        one.add(WHEN_SINCE, resolved("2026-09-30", "b", 1));
        one.add(WHEN_UNTIL, resolved("2026-09-30", "a", 4));
        one.add(WHEN_SINCE, resolved("2026-09-30", "a", 3));
        one.add(WHEN_SINCE, resolved("2026-09-30", "a", 3));
        let mut other = ResolvedSet::new();
        other.add(WHEN_SINCE, resolved("2026-09-30", "a", 3));
        other.add(WHEN_SINCE, resolved("2026-09-30", "b", 1));
        other.add(WHEN_UNTIL, resolved("2026-09-30", "a", 4));
        other.add(WHEN_UNTIL, resolved("2026-09-30", "b", 2));
        let list = one.into_vec();
        assert_eq!(list, other.into_vec());
        // since before until, each by repository; the duplicate is gone. The same input
        // text under two arguments stays two entries, because they resolve differently.
        let order: Vec<(String, u8)> = list
            .iter()
            .map(|r| (r.repo.clone(), r.commit.as_bytes()[0]))
            .collect();
        assert_eq!(
            order,
            [
                ("a".to_string(), 3),
                ("b".to_string(), 1),
                ("a".to_string(), 4),
                ("b".to_string(), 2)
            ]
        );
    }

    #[test]
    fn pages() {
        let items: Vec<u32> = (0..10).collect();
        assert_eq!(page(items.clone(), 0, 3), (vec![0, 1, 2], true));
        assert_eq!(page(items.clone(), 7, 3), (vec![7, 8, 9], false));
        assert_eq!(page(items.clone(), 8, 3), (vec![8, 9], false));
        assert_eq!(page(items.clone(), 20, 3), (vec![], false));
        assert_eq!(page(items, 0, usize::MAX).0.len(), 10);
        assert_eq!(page(Vec::<u32>::new(), 0, 5), (vec![], false));
    }

    #[test]
    fn budgets_count_json_bytes_over_four() {
        // {"a":1} is 7 bytes: two tokens, rounded up.
        assert_eq!(json_tokens(&json!({"a": 1})).unwrap(), 2);
        assert_eq!(json_tokens(&json!("abcdef")).unwrap(), 2);
        // Bytes, not characters: "é" is two bytes in UTF-8.
        assert_eq!(json_tokens(&json!("ééé")).unwrap(), 2);
        assert_eq!(json_tokens(&json!([])).unwrap(), 1);
    }

    #[test]
    fn the_largest_fitting_cut_is_found() {
        for max in [0usize, 1, 2, 7, 100] {
            for bound in 0..=max + 1 {
                let mut calls = 0;
                let found = largest_fitting(max, |n| {
                    calls += 1;
                    Ok(n <= bound)
                })
                .unwrap();
                assert_eq!(found, bound.min(max), "max {max} bound {bound}");
                assert!(calls <= 9, "{calls} calls for max {max}");
            }
        }
        // Nothing fits: the smallest cut is the answer.
        assert_eq!(largest_fitting(50, |_| Ok(false)).unwrap(), 0);
        // An error from the check is passed on.
        assert!(largest_fitting(5, |_| Err(Error::internal("boom"))).is_err());
    }

    #[test]
    fn a_response_is_cut_to_its_budget() {
        let children: Vec<String> = (0..500).map(|i| format!("child-{i:04}")).collect();
        let cut = |n: usize| json!({ "node": "", "children": children[..n.min(children.len())] });
        let (whole, truncated) = fit_to_budget(100_000, children.len(), cut).unwrap();
        assert!(!truncated);
        assert_eq!(whole["children"].as_array().unwrap().len(), 500);

        let (small, truncated) = fit_to_budget(200, children.len(), cut).unwrap();
        assert!(truncated);
        let kept = small["children"].as_array().unwrap().len();
        assert!(json_tokens(&small).unwrap() <= 200);
        assert!(
            json_tokens(&cut(kept + 1)).unwrap() > 200,
            "one more child would not fit"
        );

        // A budget below the fixed fields still answers, with every list empty.
        let (least, truncated) = fit_to_budget(1, children.len(), cut).unwrap();
        assert!(truncated);
        assert!(least["children"].as_array().unwrap().is_empty());
    }
}
