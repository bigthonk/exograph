//! What the remotes were last seen at, for `status`'s `lag_seconds`: the reference's
//! `state` columns of `repo_ref` (`remote_head`, `checked_at`, `behind_since`) and its
//! `sync_error:<repository>` rows, in one file per repository,
//! `<index dir>/repos/<repo id>/remote`. Only the lease holder writes it.
//!
//! The file also says which URL all of it is of (the reference's `url` column of
//! `repo`), as the SHA-256 of the URL as the config writes it ([`url_mark`]): a URL can
//! hold a password, and the file only has to tell one URL from another. It is one
//! record, replaced whole, so a reader never has one remote's answers under another's
//! URL. While the config has another URL for the id than the record's, the repository
//! was not synced since the change: what the record saw of the refs is of the remote
//! before, and `status` shows none of that and counts the repository as behind
//! ([`RemoteState::is_of_another`]). A failure the record holds is the repository's
//! whichever URL it was, and `status` still shows since when, and why
//! ([`sync_error`]).
//!
//! Two writers, as in the reference:
//!
//! - [`record_sync`], after each repository of a sync (`exograph sync` or a pass of the
//!   server's indexer): a fetch that worked means the remote is at the indexed heads
//!   (`lag_seconds` 0); a failure is recorded, with the time it was first seen.
//!   A sync that was given a fetcher and fails once its server was told to stop is not
//!   recorded at all.
//! - [`poll`], the server's check of the remotes every `[fetch] poll_seconds`: it lists
//!   each remote's tracked refs (`ls-refs`, the reference's `git ls-remote`), records
//!   what it saw, and says which repositories are behind and should be synced.
//!
//! Neither writes where the root is: a failure's message goes into the record with
//! `<root>` for the root's directory ([`placeless`], [`forget_place`]), because
//! `status` shows it later, when the root may be somewhere else.

use std::path::Path;

use exo_config::{Config, RepoConfig};
use exo_git::{Oid, Repo};

use crate::store::{self, Lease};
use crate::sync::{Fetcher, RepoSync};

/// What the remote of one indexed ref was last seen at.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RemoteRef {
    /// Full ref name, as in the state file.
    pub ref_name: String,
    /// The commit the remote's ref led to.
    pub remote: Oid,
    /// When that was seen, in Unix seconds.
    pub checked_at: i64,
    /// When the remote was first seen at another commit than the indexed one; `None`
    /// while the two are equal.
    pub behind_since: Option<i64>,
}

/// The remote file of one repository.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RemoteState {
    pub refs: Vec<RemoteRef>,
    /// The last clone, fetch, remote check or index pass failed: when the first
    /// failure of the run of failures was seen, and the latest message (one line).
    pub error: Option<(i64, String)>,
    /// Which URL all of this is of: [`url_mark`] of the URL the last sync or check was
    /// of. `None` when nothing recorded one: no sync ran yet, or a build that did not
    /// write it ran the last one.
    pub source: Option<String>,
}

impl RemoteState {
    /// What a record tells a writer that asked the remote at `url`: all of it when it
    /// says that URL. When it says another, or none (an earlier build wrote it, of
    /// whichever URL the config had then), what it saw of the refs is not of this
    /// remote and goes, as the reference clears `remote_head`, `checked_at` and
    /// `behind_since` of a repository whose URL changed. The failure stays: it is the
    /// repository's (the reference's `sync_error:<repository>` row), and a change of
    /// the URL does not end it. What ends it is one of three things, wherever the
    /// record is from: a fetch that worked, a remote that answered a poll, and a sync
    /// that indexed the mirror of a URL this build cannot fetch from
    /// ([`record_sync`]). Marked with `url` either way.
    pub fn of_url(mut self, url: &str) -> RemoteState {
        let mark = url_mark(url);
        if self.source.as_deref() != Some(mark.as_str()) {
            self.refs = Vec::new();
        }
        self.source = Some(mark);
        self
    }

    /// True when this is of another URL than `url`, the one the config has for the
    /// repository now (the reference's `moved_repos`): what it says is then of the
    /// remote before. False when no URL was recorded.
    pub fn is_of_another(&self, url: &str) -> bool {
        match &self.source {
            Some(recorded) => *recorded != url_mark(url),
            None => false,
        }
    }

    pub fn find(&self, ref_name: &str) -> Option<&RemoteRef> {
        self.refs.iter().find(|&r| r.ref_name == ref_name)
    }

    /// Records a failure seen at `now`: the time of the first failure in a row is
    /// kept, the message is the latest.
    pub fn fail(&mut self, now: i64, message: &str) {
        let since = match &self.error {
            Some((since, _)) => *since,
            None => now,
        };
        let line = message.lines().next().unwrap_or_default();
        self.error = Some((since, line.to_string()));
    }

    /// Keeps only the entries of refs the index holds, as the reference deletes the
    /// `repo_ref` rows of heads that went.
    fn keep_heads(&mut self, heads: &[store::Head]) {
        let mut kept = Vec::with_capacity(self.refs.len());
        for r in &self.refs {
            let mut indexed = false;
            for head in heads {
                if head.ref_name == r.ref_name {
                    indexed = true;
                }
            }
            if indexed {
                kept.push(r.clone());
            }
        }
        self.refs = kept;
    }

    /// Sets what the remote of `ref_name` was seen at, at `now`. `behind_since` is
    /// kept from an earlier check while the remote stays ahead, and cleared when the
    /// two are equal again.
    fn saw(&mut self, ref_name: &str, remote: Oid, indexed: Oid, now: i64) {
        let behind = remote != indexed;
        let mut earlier: Option<i64> = None;
        let mut at: Option<usize> = None;
        for (i, r) in self.refs.iter().enumerate() {
            if r.ref_name == ref_name {
                earlier = r.behind_since;
                at = Some(i);
            }
        }
        let behind_since = if behind {
            match earlier {
                Some(since) => Some(since),
                None => Some(now),
            }
        } else {
            None
        };
        let entry = RemoteRef {
            ref_name: ref_name.to_string(),
            remote,
            checked_at: now,
            behind_since,
        };
        match at {
            Some(i) => self.refs[i] = entry,
            None => self.refs.push(entry),
        }
    }
}

const MAGIC: &str = "exo_tools remote 1";

pub fn encode(state: &RemoteState) -> String {
    let mut out = String::from(MAGIC);
    out.push('\n');
    if let Some(mark) = &state.source {
        out.push_str(&format!("source {mark}\n"));
    }
    if let Some((since, message)) = &state.error {
        out.push_str(&format!("error {since} {message}\n"));
    }
    for r in &state.refs {
        let since = match r.behind_since {
            Some(since) => since.to_string(),
            None => "-".to_string(),
        };
        out.push_str(&format!(
            "ref {} {since} {} {}\n",
            r.checked_at,
            r.remote.to_hex(),
            r.ref_name
        ));
    }
    out.push_str("end\n");
    out
}

/// Reads a remote file. `None` for anything that is not a whole file of this version.
pub fn decode(text: &str) -> Option<RemoteState> {
    let mut lines = text.split('\n');
    if lines.next() != Some(MAGIC) || !text.ends_with("\nend\n") {
        return None;
    }
    let mut state = RemoteState::default();
    let mut ended = false;
    for line in lines {
        if ended {
            if !line.is_empty() {
                return None;
            }
            continue;
        }
        if line == "end" {
            ended = true;
            continue;
        }
        let (word, rest) = line.split_once(' ')?;
        match word {
            "source" => {
                if state.source.is_some() || !is_mark(rest) {
                    return None;
                }
                state.source = Some(rest.to_string());
            }
            "error" => {
                if state.error.is_some() {
                    return None;
                }
                let (since, message) = match rest.split_once(' ') {
                    Some((since, message)) => (since, message),
                    None => (rest, ""),
                };
                state.error = Some((since.parse::<i64>().ok()?, message.to_string()));
            }
            "ref" => {
                let mut parts = rest.splitn(4, ' ');
                let checked_at = parts.next()?.parse::<i64>().ok()?;
                let behind_since = match parts.next()? {
                    "-" => None,
                    since => Some(since.parse::<i64>().ok()?),
                };
                let remote = Oid::from_hex(parts.next()?)?;
                let ref_name = parts.next()?;
                if ref_name.is_empty() || state.find(ref_name).is_some() {
                    return None;
                }
                state.refs.push(RemoteRef {
                    ref_name: ref_name.to_string(),
                    remote,
                    checked_at,
                    behind_since,
                });
            }
            _ => return None,
        }
    }
    if ended { Some(state) } else { None }
}

fn path(root_dir: &Path, repo_id: &str) -> std::path::PathBuf {
    store::repo_dir(root_dir, repo_id).join("remote")
}

/// The remote file of a repository; empty when there is none or it cannot be read
/// (nothing was checked yet, which is what the reference says of a catalog it does
/// not have).
pub fn read(root_dir: &Path, repo_id: &str) -> RemoteState {
    match std::fs::read_to_string(path(root_dir, repo_id)) {
        Ok(text) => decode(&text).unwrap_or_default(),
        Err(_) => RemoteState::default(),
    }
}

/// Replaces the remote file of a repository, by rename. A failure is left to the next
/// run: the file only feeds `status`.
pub fn write(root_dir: &Path, repo_id: &str, state: &RemoteState) -> crate::err::Result<()> {
    store::write_replacing(&path(root_dir, repo_id), encode(state).as_bytes())
}

// ---------------------------------------------------------------------------
// Which URL the remote file is of
// ---------------------------------------------------------------------------

/// What the remote file holds for `url`: the SHA-256 of the URL as the config writes
/// it, in hex.
pub fn url_mark(url: &str) -> String {
    exo_hash::sha256_hex_prefix(url.as_bytes(), 64)
}

/// Whether `text` is a mark as [`url_mark`] writes one: 64 digits of lower-case hex.
fn is_mark(text: &str) -> bool {
    if text.len() != 64 {
        return false;
    }
    for byte in text.bytes() {
        if !(byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
            return false;
        }
    }
    true
}

/// True when the remote file of `repo` is of another URL than the config has for it
/// now ([`RemoteState::is_of_another`]).
pub fn moved(root_dir: &Path, repo: &RepoConfig) -> bool {
    read(root_dir, &repo.id).is_of_another(&repo.url)
}

/// What one repository's sync tells about its remote, recorded as the reference's
/// `sync_catalog` records it: a failure is kept (since when, and the message); a fetch
/// that worked clears it and sets every indexed head's remote to the indexed commit,
/// checked now. Entries of refs the index no longer holds go. Best effort.
///
/// A sync that was to fetch, but found a URL this build cannot fetch from and indexed
/// the mirror as it is (`unfetched`), also clears a failure: it did all this build can
/// do, where the reference's git would have fetched. It says nothing of the remote.
///
/// `url` is the URL the sync was of. When the record is of another, or says none, the
/// refs it held are dropped first ([`RemoteState::of_url`]): this remote has not been
/// asked for them. A failure is kept across a change of URL, as the reference keeps
/// it, until one of the two syncs above ends it or a remote answers a poll. The file
/// that replaces the record says the URL in the same write.
///
/// Best effort: the heads are on disk when this is called, and when the write of the
/// record fails the old record stays, still under the old URL, beside the new heads.
/// `status` shows none of its refs while the config has another URL (a failure in it
/// is the repository's and still counts); should the config go back to the old URL
/// before a record is written, it shows what that remote was last seen at beside
/// these heads, and the repository as behind where the two differ (NOTES.md, "Which
/// URL").
///
/// `asked_at` is when the remote answered the fetch, which is what a fetch that worked
/// was checked at (the reference's `asked_at`); `now`, when the sync ended, stands in
/// for it when the caller does not say, and is when a failure was seen.
pub fn record_sync(root_dir: &Path, url: &str, done: &RepoSync, asked_at: Option<i64>, now: i64) {
    let before = read(root_dir, &done.repo_id);
    let mut state = before.clone().of_url(url);
    let heads = match store::read_state(root_dir, &done.repo_id) {
        Some(indexed) => indexed.heads,
        None => Vec::new(),
    };
    match &done.error {
        Some(message) => state.fail(now, &placeless(root_dir, message)),
        None => {
            if done.fetched {
                state.error = None;
                let checked_at = match asked_at {
                    Some(at) => at,
                    None => now,
                };
                for head in &heads {
                    state.saw(&head.ref_name, head.commit, head.commit, checked_at);
                }
            } else if done.unfetched.is_some() {
                state.error = None;
            }
        }
    }
    state.keep_heads(&heads);
    forget_place(root_dir, &mut state);
    if state != before {
        let _ = write(root_dir, &done.repo_id, &state);
    }
}

/// `message` with `<root>` for each text the root's directory is known by now
/// (`exo_cli::tools::root_texts`), as a tool's error says it. The writers call it on a
/// failure's whole message, before [`RemoteState::fail`] keeps its first line: a
/// directory's name may hold a line break, and half a name is not found.
///
/// `status` shows the record to callers who are not told where the root is, and it
/// takes the same texts out again ([`shown_message`]). That alone is not enough: the
/// record outlives a move of the root, and the texts of the day it is shown are then
/// not the ones in it.
pub fn placeless(root_dir: &Path, message: &str) -> String {
    exo_cli::tools::without_root(message, &exo_cli::tools::root_texts(root_dir))
}

/// [`placeless`] for the failure `state` already holds, which a writer may keep as it
/// is (a sync that neither fetched nor failed): a record that a build before this one
/// wrote with the root's place in it loses the place the root has now at the next sync
/// or failed poll, so that a later move does not show it.
///
/// A place the root has left is not known to anyone, and stays in such a record until
/// a later failure replaces the message or the failure ends.
pub fn forget_place(root_dir: &Path, state: &mut RemoteState) {
    let said = match &state.error {
        Some((since, message)) => Some((*since, placeless(root_dir, message))),
        None => None,
    };
    state.error = said;
}

/// `lag_seconds` of an indexed ref (the reference's `status::lag_seconds`): `None`
/// when its remote was never checked, 0 when the remote is at the indexed commit,
/// otherwise the seconds since the remote was first seen elsewhere, at least 1.
pub fn lag_seconds(indexed: &Oid, seen: Option<&RemoteRef>, now: i64) -> Option<u64> {
    let seen = seen?;
    if seen.remote == *indexed {
        return Some(0);
    }
    let since = match seen.behind_since {
        Some(since) => since,
        None => seen.checked_at,
    };
    Some(seconds_since(since, now))
}

/// `now - since`, at least 1.
pub fn seconds_since(since: i64, now: i64) -> u64 {
    let elapsed = now.saturating_sub(since);
    if elapsed < 1 { 1 } else { elapsed as u64 }
}

/// The most characters of a failure's message that `status` shows, as many as of a
/// config error (`exo_cli::follow::CONFIG_ERROR_MAX_CHARS`).
pub const SYNC_ERROR_MAX_CHARS: usize = 500;

/// A recorded failure's message as `status` shows it: where it names the root by its
/// place on this machine (`roots`, `exo_cli::tools::root_texts`) it says `<root>`, as a
/// tool's error does; then at most [`SYNC_ERROR_MAX_CHARS`] characters of it, with a
/// space for each control character and line separator. The record holds one line
/// ([`RemoteState::fail`]) without the root's place ([`placeless`]), but a file can be
/// written by anything, and by a build that kept the place. Of such a record only the
/// texts the root is known by now are taken out: one written before the root was moved
/// still names the old place, until a later failure replaces the message or the
/// failure ends.
pub fn shown_message(message: &str, roots: &[String]) -> String {
    let said = exo_cli::tools::without_root(message, roots);
    let mut out = String::new();
    for c in said.chars().take(SYNC_ERROR_MAX_CHARS) {
        if c.is_control() || c == '\u{2028}' || c == '\u{2029}' {
            out.push(' ');
        } else {
            out.push(c);
        }
    }
    out
}

/// `sync_error` of a repository's `status` entries: why its last clone, fetch, remote
/// check or index pass failed (`message`, [`shown_message`]) and when the first failure
/// of that run of failures was seen (`since`, RFC 3339). Left out of the entries of a
/// repository that has no failure on record.
pub fn sync_error(since: i64, message: &str, roots: &[String]) -> exo_json::Value {
    exo_json::ObjectBuilder::new()
        .field("message", shown_message(message, roots))
        .field("since", exo_history::when::format_rfc3339(since))
        .build()
}

// ---------------------------------------------------------------------------
// Asking the remotes
// ---------------------------------------------------------------------------

/// What a remote lists: each ref's full name and the commit it leads to (the peeled
/// object of an annotated tag), and the branch its `HEAD` names, in full too
/// (`refs/heads/main`).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Listing {
    pub refs: Vec<(String, Oid)>,
    pub head: Option<String>,
}

/// Lists the refs of a remote: `git ls-remote` in the reference.
pub trait Lister {
    /// The refs of the repository at `url` under `prefixes` (full ref names or their
    /// beginnings), and its `HEAD`. `Ok(None)` when this build cannot ask a remote at
    /// such a URL (a local path, ssh); `Err` with the message when asking failed.
    fn list(
        &mut self,
        url: &str,
        prefixes: &[&str],
    ) -> core::result::Result<Option<Listing>, String>;

    /// What clones and fetches mirrors in a sync, when this lister can; `None` (the
    /// default) indexes the mirrors as they are on disk.
    fn fetcher(&mut self) -> Option<&mut Fetcher> {
        None
    }
}

impl Lister for Fetcher {
    /// Ask through the same transport as the next fetch.
    fn list(
        &mut self,
        url: &str,
        prefixes: &[&str],
    ) -> core::result::Result<Option<Listing>, String> {
        if let Some(git) = self.git {
            let listed = git
                .list(url, prefixes, false, Some(&|| self.stopped()))
                .map_err(|e| format!("git: {e}"))?;
            return Ok(Some(listing_of(&listed)));
        }
        let secure = match exo_smart::parse_url(url) {
            Ok(parsed) => parsed.secure,
            Err(exo_smart::FetchError::Unsupported(_)) => return Ok(None),
            Err(e) => return Err(format!("git: {e}")),
        };
        let connector = match self.connector(secure) {
            Ok(connector) => connector,
            Err(e) => return Err(e.message),
        };
        let mut remote = match exo_smart::Remote::open(connector, url) {
            Ok(remote) => remote,
            Err(e) => return Err(format!("git: {e}")),
        };
        let listed = match remote.ls_refs(prefixes) {
            Ok(listed) => listed,
            Err(e) => return Err(format!("git: {e}")),
        };
        Ok(Some(listing_of(&listed)))
    }

    fn fetcher(&mut self) -> Option<&mut Fetcher> {
        Some(self)
    }
}

/// A listing from what `ls-refs` answered: a ref with an object id (an unborn `HEAD`
/// has none), peeled when it is an annotated tag.
pub fn listing_of(listed: &[exo_smart::RemoteRef]) -> Listing {
    let mut out = Listing::default();
    for r in listed {
        if r.name == "HEAD" {
            if let Some(target) = &r.symref_target {
                out.head = Some(target.clone());
            }
        }
        let hex = match (&r.peeled, &r.oid) {
            (Some(peeled), _) => peeled,
            (None, Some(oid)) => oid,
            (None, None) => continue,
        };
        if let Some(oid) = Oid::from_hex(hex) {
            out.refs.push((r.name.clone(), oid));
        }
    }
    out
}

/// True when `short`, a ref as the config writes it, names the ref `full` by the
/// reference's rules: the name itself, or the name under `refs/`, `refs/tags/`,
/// `refs/heads/` or `refs/remotes/`.
pub fn names_ref(short: &str, full: &str) -> bool {
    if full == short {
        return true;
    }
    for prefix in ["refs/", "refs/tags/", "refs/heads/", "refs/remotes/"] {
        if full.strip_prefix(prefix) == Some(short) {
            return true;
        }
    }
    false
}

/// The prefixes that ask a remote for whatever `short` could name ([`names_ref`]).
fn prefixes_naming(short: &str, out: &mut Vec<String>) {
    let mut wanted = vec![short.to_string()];
    for prefix in ["refs/", "refs/tags/", "refs/heads/", "refs/remotes/"] {
        wanted.push(format!("{prefix}{short}"));
    }
    for p in wanted {
        // `HEAD` is always listed; a name outside `refs/` is no prefix of a ref.
        if p.starts_with("refs/") && !out.contains(&p) {
            out.push(p);
        }
    }
}

/// Asks the remote at `url` about `names`, each a ref as the config writes one: for
/// each, whether the remote has a ref it names ([`names_ref`]), and the branch its
/// `HEAD` names. `exograph repo add` warns with it. `Ok(None)` and `Err` as
/// [`Lister::list`] gives them.
pub fn asked<L: Lister>(
    lister: &mut L,
    url: &str,
    names: &[&str],
) -> core::result::Result<Option<exo_cli::RemoteRefs>, String> {
    let mut prefixes: Vec<String> = Vec::new();
    for name in names {
        prefixes_naming(name, &mut prefixes);
    }
    let mut asked: Vec<&str> = Vec::with_capacity(prefixes.len());
    for prefix in &prefixes {
        asked.push(prefix.as_str());
    }
    let listing = match lister.list(url, &asked)? {
        Some(listing) => listing,
        None => return Ok(None),
    };
    let mut has = Vec::with_capacity(names.len());
    for name in names {
        let mut found = false;
        for (full, _) in &listing.refs {
            if names_ref(name, full) {
                found = true;
            }
        }
        has.push(found);
    }
    Ok(Some(exo_cli::RemoteRefs {
        has,
        default_branch: listing.head,
    }))
}

/// What one round of asking the remotes found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Polled {
    /// Repositories that are behind and should be synced, in config order.
    pub behind: Vec<String>,
    /// Repositories whose remote could not be asked, with the reason.
    pub failed: Vec<(String, String)>,
}

/// Asks the remote of every configured repository but those in `skip` for its tracked
/// refs, records what it saw in the repository's remote file, and says which
/// repositories are behind: the reference's `poll_remotes_except`. A remote that
/// cannot be asked is recorded as a failure and does not stop the others.
///
/// A repository is also behind when its mirror's tracked refs are not the indexed
/// heads (another program fetched it), which is all that can be checked for a
/// repository whose remote this build cannot ask.
pub fn poll<L: Lister>(
    root_dir: &Path,
    config: &Config,
    _lease: &Lease,
    skip: &[String],
    lister: &mut L,
) -> Polled {
    let mut polled = Polled::default();
    for repo in &config.repos {
        if skip.contains(&repo.id) {
            continue;
        }
        let now = store::now_unix();
        match poll_one(root_dir, repo, lister, now) {
            Ok(true) => polled.behind.push(repo.id.clone()),
            Ok(false) => {}
            Err(message) => {
                // A cancelled listing says nothing about this or the remaining remotes.
                if lister.fetcher().is_some_and(|f| f.stopped()) {
                    break;
                }
                // The record as it is now, and of it only what is of the URL that was
                // asked: it was read before the remote was, and is not trusted to be
                // the same record still.
                let mut state = read(root_dir, &repo.id).of_url(&repo.url);
                state.fail(now, &placeless(root_dir, &message));
                forget_place(root_dir, &mut state);
                let _ = write(root_dir, &repo.id, &state);
                polled.failed.push((repo.id.clone(), message));
            }
        }
    }
    polled
}

/// Asks one remote. True when the repository is behind.
fn poll_one<L: Lister>(
    root_dir: &Path,
    repo: &RepoConfig,
    lister: &mut L,
    now: i64,
) -> core::result::Result<bool, String> {
    let mirror_path = store::mirror_path(root_dir, &repo.id);
    if !mirror_path.join("HEAD").exists() {
        return Ok(true);
    }
    let indexed = match store::read_state(root_dir, &repo.id) {
        Some(state) => state,
        // Never indexed, or an index of another version: a sync builds it.
        None => return Ok(true),
    };
    if moved(root_dir, repo) {
        // Indexed from another URL: the sync of this one is still to come.
        return Ok(true);
    }
    let mut mirror = match Repo::open(&mirror_path) {
        Ok(mirror) => mirror,
        Err(e) => return Err(format!("git: {e}")),
    };
    // Full names of the tracked refs the mirror has, with their commits, and the
    // config's names of those it does not have (a branch that did not exist at the
    // last fetch).
    let mut tracked: Vec<(String, Oid)> = Vec::new();
    let mut absent: Vec<&str> = Vec::new();
    for name in &repo.refs {
        match mirror.resolve_ref(name) {
            Ok((full, commit)) => {
                let mut known = false;
                for (have, _) in &tracked {
                    if *have == full {
                        known = true;
                    }
                }
                if !known {
                    tracked.push((full, commit));
                }
            }
            Err(_) => absent.push(name),
        }
    }
    // The mirror moved past the index, or the refs it tracks changed.
    let mut behind = tracked.len() != indexed.heads.len();
    for (at, (name, commit)) in tracked.iter().enumerate() {
        match indexed.heads.get(at) {
            Some(head) => {
                if head.ref_name != *name || head.commit != *commit {
                    behind = true;
                }
            }
            None => behind = true,
        }
    }

    let mut follows_default = false;
    for name in &repo.refs {
        if name == "HEAD" {
            follows_default = true;
        }
    }
    let mut prefixes: Vec<String> = Vec::new();
    for (name, _) in &tracked {
        if !prefixes.contains(name) {
            prefixes.push(name.clone());
        }
    }
    for name in &absent {
        prefixes_naming(name, &mut prefixes);
    }
    if prefixes.is_empty() {
        // Without a prefix a server lists every ref; `HEAD` is what is left to ask.
        prefixes.push("HEAD".to_string());
    }
    let mut asked: Vec<&str> = Vec::with_capacity(prefixes.len());
    for p in &prefixes {
        asked.push(p.as_str());
    }
    let listing = match lister.list(&repo.clone_url(root_dir), &asked)? {
        Some(listing) => listing,
        // No way to ask this remote: what the mirror says is all there is.
        None => return Ok(behind),
    };

    // Read after the remote answered, and kept only where it is of the URL that was
    // asked.
    let mut state = read(root_dir, &repo.id).of_url(&repo.url);
    for (name, _) in &tracked {
        let mut seen: Option<Oid> = None;
        for (listed, commit) in &listing.refs {
            if listed == name {
                seen = Some(*commit);
            }
        }
        let mut head: Option<Oid> = None;
        for h in &indexed.heads {
            if h.ref_name == *name {
                head = Some(h.commit);
            }
        }
        match (seen, head) {
            (Some(seen), Some(head)) => {
                if seen != head {
                    behind = true;
                }
                state.saw(name, seen, head, now);
            }
            // In the mirror and never indexed: a sync indexes it.
            (Some(_), None) => behind = true,
            // The remote dropped a ref the index still describes: a sync prunes it.
            (None, Some(_)) => behind = true,
            (None, None) => {}
        }
    }
    // A tracked ref the mirror does not have yet is worth a fetch once the remote has
    // it.
    for name in &absent {
        for (listed, _) in &listing.refs {
            if names_ref(name, listed) {
                behind = true;
            }
        }
    }
    // The remote made another branch its default: the fetch of a sync follows it.
    if follows_default {
        if let Some(branch) = &listing.head {
            let mirror_branch = match mirror.head() {
                Ok(exo_git::Head::Branch { name, .. }) => Some(name),
                _ => None,
            };
            if mirror_branch.as_ref() != Some(branch) {
                behind = true;
            }
        }
    }
    state.error = None;
    state.keep_heads(&indexed.heads);
    if let Err(e) = write(root_dir, &repo.id, &state) {
        return Err(e.message);
    }
    Ok(behind)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn oid(byte: u8) -> Oid {
        Oid::from_hex(&format!("{byte:02x}").repeat(20)).unwrap()
    }

    fn sample() -> RemoteState {
        RemoteState {
            refs: vec![
                RemoteRef {
                    ref_name: "refs/heads/main".into(),
                    remote: oid(1),
                    checked_at: 90,
                    behind_since: None,
                },
                RemoteRef {
                    ref_name: "refs/tags/v 1".into(),
                    remote: oid(2),
                    checked_at: 95,
                    behind_since: Some(40),
                },
            ],
            error: Some((30, "git: HTTP 503: unavailable".into())),
            source: Some(url_mark("https://example.test/acme/tiny.git")),
        }
    }

    #[test]
    fn the_remote_file_round_trips_and_refuses_anything_else() {
        let state = sample();
        let text = encode(&state);
        assert_eq!(decode(&text), Some(state.clone()));
        assert_eq!(
            decode(&encode(&RemoteState::default())),
            Some(RemoteState::default())
        );
        // A file of a build that recorded no URL is read as before.
        let unmarked = RemoteState {
            source: None,
            ..state.clone()
        };
        let plain = encode(&unmarked);
        assert!(!plain.contains("source"));
        assert_eq!(decode(&plain), Some(unmarked));
        // Every proper prefix is refused: a file cut short is no file. Of both.
        for text in [&text, &plain] {
            for cut in 0..text.len() {
                if text.is_char_boundary(cut) {
                    assert_eq!(decode(&text[..cut]), None, "{cut}");
                }
            }
        }
        for bad in [
            "exo_tools remote 2\nend\n",
            "exo_tools remote 1\nref 1 - nothex refs/heads/main\nend\n",
            "exo_tools remote 1\nref x - 0101010101010101010101010101010101010101 refs/heads/main\nend\n",
            "exo_tools remote 1\nref 1 y 0101010101010101010101010101010101010101 refs/heads/main\nend\n",
            "exo_tools remote 1\nref 1 - 0101010101010101010101010101010101010101 \nend\n",
            "exo_tools remote 1\nref 1 - 0101010101010101010101010101010101010101 a\nref 2 - 0101010101010101010101010101010101010101 a\nend\n",
            "exo_tools remote 1\nerror 1 a\nerror 2 b\nend\n",
            "exo_tools remote 1\nerror x a\nend\n",
            "exo_tools remote 1\nwhat 1\nend\n",
            "exo_tools remote 1\nsource 0101\nend\n",
            "exo_tools remote 1\nsource\nend\n",
            &format!("exo_tools remote 1\nsource {}\nend\n", "A".repeat(64)),
            &format!("exo_tools remote 1\nsource {}\nend\n", "a".repeat(65)),
            &format!(
                "exo_tools remote 1\nsource {m}\nsource {m}\nend\n",
                m = "a".repeat(64)
            ),
            "exo_tools remote 1\nend\nmore\n",
        ] {
            assert_eq!(decode(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn lag_is_what_the_reference_computes() {
        let head = oid(1);
        assert_eq!(lag_seconds(&head, None, 100), None);
        let equal = RemoteRef {
            ref_name: "r".into(),
            remote: head,
            checked_at: 90,
            behind_since: None,
        };
        assert_eq!(lag_seconds(&head, Some(&equal), 100), Some(0));
        let behind = RemoteRef {
            ref_name: "r".into(),
            remote: oid(2),
            checked_at: 90,
            behind_since: Some(40),
        };
        assert_eq!(lag_seconds(&head, Some(&behind), 100), Some(60));
        // A clock that went backwards still says "behind".
        assert_eq!(lag_seconds(&head, Some(&behind), 10), Some(1));
        // Seen equal to an older indexed head: behind since the check.
        let stale = RemoteRef {
            ref_name: "r".into(),
            remote: oid(2),
            checked_at: 90,
            behind_since: None,
        };
        assert_eq!(lag_seconds(&head, Some(&stale), 100), Some(10));
        assert_eq!(
            seconds_since(i64::MIN, i64::MAX),
            u64::try_from(i64::MAX).unwrap()
        );
    }

    #[test]
    fn a_failure_is_shown_on_one_line_without_the_root_and_cut_at_the_cap() {
        let roots = vec!["/srv/exograph/root".to_string(), "/data".to_string()];
        assert_eq!(
            shown_message("git: HTTP 503: unavailable", &roots),
            "git: HTTP 503: unavailable"
        );
        assert_eq!(
            shown_message(
                "read /srv/exograph/root/index/a: no; /data/mirrors/b too",
                &roots
            ),
            "read <root>/index/a: no; <root>/mirrors/b too"
        );
        assert_eq!(
            shown_message("read /srv/exograph/root/index/a", &[]),
            "read /srv/exograph/root/index/a"
        );
        assert_eq!(
            shown_message("a\tb\rc\u{0}d\u{7f}e\u{85}f\u{2028}g\u{2029}h\ni", &[]),
            "a b c d e f g h i"
        );
        assert_eq!(shown_message("", &roots), "");
        // The cap counts characters, and the root is taken out before it is applied.
        assert_eq!(SYNC_ERROR_MAX_CHARS, 500);
        assert_eq!(shown_message(&"x".repeat(500), &[]), "x".repeat(500));
        assert_eq!(shown_message(&"x".repeat(501), &[]), "x".repeat(500));
        assert_eq!(
            shown_message(&"\u{1f600}".repeat(600), &[]),
            "\u{1f600}".repeat(500)
        );
        let long = format!("{}/data", "y".repeat(494));
        assert_eq!(
            shown_message(&long, &roots),
            format!("{}<root>", "y".repeat(494))
        );

        assert_eq!(
            exo_json::to_string(&sync_error(1_000, "git: refused in /data/x", &roots)),
            r#"{"message":"git: refused in <root>/x","since":"1970-01-01T00:16:40Z"}"#
        );
        // A time no clock gives is still written, as `checked_at` is.
        for since in [i64::MIN, -1, 0, i64::MAX] {
            let shown = sync_error(since, "", &[]);
            assert!(
                shown
                    .get("since")
                    .and_then(exo_json::Value::as_str)
                    .is_some_and(|when| when.ends_with('Z')),
                "{since}"
            );
        }
    }

    #[test]
    fn a_check_keeps_the_time_the_remote_first_moved_ahead() {
        let mut state = RemoteState::default();
        state.saw("refs/heads/main", oid(2), oid(1), 100);
        assert_eq!(
            state.find("refs/heads/main").unwrap().behind_since,
            Some(100)
        );
        state.saw("refs/heads/main", oid(3), oid(1), 150);
        let seen = state.find("refs/heads/main").unwrap();
        assert_eq!(
            (seen.remote, seen.checked_at, seen.behind_since),
            (oid(3), 150, Some(100))
        );
        state.saw("refs/heads/main", oid(1), oid(1), 200);
        assert_eq!(state.find("refs/heads/main").unwrap().behind_since, None);
        assert_eq!(state.refs.len(), 1);

        state.fail(300, "git: one\nand more");
        state.fail(400, "git: two");
        assert_eq!(state.error, Some((300, "git: two".to_string())));
        state.fail(500, "");
        assert_eq!(state.error, Some((300, String::new())));
    }

    #[test]
    fn names_follow_the_references_lookup_rules() {
        assert!(names_ref("main", "refs/heads/main"));
        assert!(names_ref("v1", "refs/tags/v1"));
        assert!(names_ref("heads/main", "refs/heads/main"));
        assert!(names_ref("origin/main", "refs/remotes/origin/main"));
        assert!(names_ref("refs/pull/1/head", "refs/pull/1/head"));
        assert!(!names_ref("main", "refs/heads/xmain"));
        assert!(!names_ref("main", "refs/heads/main/x"));
        let mut prefixes = Vec::new();
        prefixes_naming("main", &mut prefixes);
        prefixes_naming("refs/heads/main", &mut prefixes);
        assert_eq!(
            prefixes,
            [
                "refs/main",
                "refs/tags/main",
                "refs/heads/main",
                "refs/remotes/main",
                "refs/refs/heads/main",
                "refs/tags/refs/heads/main",
                "refs/heads/refs/heads/main",
                "refs/remotes/refs/heads/main"
            ]
        );
    }

    #[test]
    fn a_listing_peels_tags_and_names_the_default_branch() {
        let r = |name: &str, oid: Option<&str>, symref: Option<&str>, peeled: Option<&str>| {
            exo_smart::RemoteRef {
                name: name.to_string(),
                oid: oid.map(str::to_string),
                symref_target: symref.map(str::to_string),
                peeled: peeled.map(str::to_string),
            }
        };
        let one = "01".repeat(20);
        let two = "02".repeat(20);
        let listing = listing_of(&[
            r("HEAD", Some(&one), Some("refs/heads/main"), None),
            r("refs/heads/main", Some(&one), None, None),
            r("refs/tags/v1", Some(&two), None, Some(&one)),
            r("refs/heads/unborn", None, None, None),
        ]);
        assert_eq!(listing.head.as_deref(), Some("refs/heads/main"));
        assert_eq!(
            listing.refs,
            vec![
                ("HEAD".to_string(), oid(1)),
                ("refs/heads/main".to_string(), oid(1)),
                ("refs/tags/v1".to_string(), oid(1))
            ]
        );
    }
}
