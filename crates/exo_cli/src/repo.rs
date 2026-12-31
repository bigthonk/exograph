//! `exograph repo add`, `remove` and `list`: where a repository is fetched from, what
//! the user should know about it, and what is printed. A port of `add_repo`, `source`
//! and `look_at_refs` in the reference's `src/store/edit.rs`; the change to the file
//! itself is `exo_config::edit`.
//!
//! A local repository is looked at with the system's git ([`Runner::git`]), and a
//! remote is asked through the tools ([`ToolSource::remote_refs`]), as the next sync
//! will fetch from it.

use std::path::Path;

use exo_access::{Error, OsRandom};
use exo_config::edit::{git_decodes, has_password, local_dir, refuse_duplicate, refuse_query};
use exo_config::edit::{shown_id, shown_url, without_userinfo};
use exo_config::{Config, RepoConfig, is_local_path, repo_id_from_url, repo_url, validate_repo_id};
use exo_json::{ObjectBuilder, Value};
use exo_mcp::ToolError;

use crate::clients::Runner;
use crate::init::OpenRoot;
use crate::run::Failure;
use crate::tools::{RemoteRefs, ToolSource};

/// What `exograph repo add` did.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Added {
    pub repo: RepoConfig,
    /// What the user should know: how the URL and the refs were chosen, and what is
    /// likely to go wrong. One line each.
    pub notes: Vec<String>,
}

/// A repository as `exograph repo` prints it.
pub fn repo_json(repo: &RepoConfig) -> Value {
    let mut refs = Vec::with_capacity(repo.refs.len());
    for name in &repo.refs {
        refs.push(Value::String(name.clone()));
    }
    ObjectBuilder::new()
        .field("id", shown_id(repo))
        .field("url", shown_url(&repo.url))
        .field("refs", Value::Array(refs))
        .build()
}

/// What `exograph repo list` prints: the repositories of the config, in its order.
pub fn list_json(config: &Config) -> Value {
    let mut repos = Vec::with_capacity(config.repos.len());
    for repo in &config.repos {
        repos.push(repo_json(repo));
    }
    ObjectBuilder::new()
        .field("repos", Value::Array(repos))
        .build()
}

/// What follows the entry `exograph repo add` prints, on standard error.
pub const ADDED: &str = "added to exograph.toml. Running servers take it up within seconds, or after the sync they are in (one of release 0.1.0 must be restarted first), and their `status` tool says how far it is. With none running, run `exograph sync`";

/// What a remote is said to answer in a build whose tools ask none.
pub const NO_REMOTES: &str = "this build of exograph asks no remote";

/// The reference's `Error::Git`: the code `internal`, the text after `git: `.
fn git_failed(why: &str) -> Failure {
    Failure::Command(ToolError::new("internal", &format!("git: {why}")))
}

/// A git command that talks to no remote, in `dir`.
fn git<R: Runner>(runner: &mut R, dir: Option<&Path>, args: &[&str]) -> Result<Vec<u8>, Failure> {
    match runner.git(dir, args) {
        Ok(out) => Ok(out),
        Err(why) => Err(git_failed(&why)),
    }
}

fn ask<S: ToolSource>(tools: &S, url: &str, names: &[&str]) -> Result<RemoteRefs, String> {
    match tools.remote_refs(url, names) {
        Some(answer) => answer,
        None => Err(NO_REMOTES.to_string()),
    }
}

/// Whether the remote has the `at`-th name it was asked about.
fn has(answer: &RemoteRefs, at: usize) -> bool {
    match answer.has.get(at) {
        Some(has) => *has,
        None => false,
    }
}

/// Adds a repository to the root's `exograph.toml`. `value` is a clone URL, or the path
/// of a local repository relative to `cwd`; `refs` empty stands for the default ones;
/// `id` is needed only when the one derived from the URL will not do.
///
/// `refused` when the id is configured already.
pub fn add_repo<S: ToolSource, R: Runner>(
    root: &OpenRoot,
    value: &str,
    refs: &[String],
    id: Option<&str>,
    cwd: &Path,
    tools: &S,
    runner: &mut R,
) -> Result<Added, Failure> {
    for n in 1..refs.len() {
        if refs[..n].contains(&refs[n]) {
            return Err(Error::invalid("ref", format!("{} is given twice", refs[n])).into());
        }
    }
    let from = source(root, value, refs.is_empty(), cwd, tools, runner)?;
    let id = match id {
        Some(id) => id.to_string(),
        None => repo_id_from_url(&from.url)?,
    };
    validate_repo_id(&id)?;
    let repo = RepoConfig {
        id,
        url: from.url,
        refs: if refs.is_empty() {
            from.default_refs
        } else {
            refs.to_vec()
        },
    };
    // Before the remote is asked about named refs, and again under the lock.
    refuse_duplicate(&Config::load(&root.dir)?, &repo.id)?;
    let mut notes = from.notes;
    if !(from.asked && refs.is_empty()) {
        for note in look_at_refs(&repo, refs, tools) {
            notes.push(note);
        }
    }
    exo_config::edit::add(&root.dir, &repo, &mut OsRandom)?;
    Ok(Added { repo, notes })
}

/// Removes the repository `id` from the root's `exograph.toml` and returns its entry.
/// The id may be given as it is printed.
pub fn remove_repo(root: &OpenRoot, id: &str) -> Result<RepoConfig, Failure> {
    Ok(exo_config::edit::remove(&root.dir, id, &mut OsRandom)?)
}

/// Where a repository is fetched from, and why from there.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Source {
    url: String,
    default_refs: Vec<String>,
    notes: Vec<String>,
    /// The remote has answered for the default refs.
    asked: bool,
}

fn head() -> Vec<String> {
    vec!["HEAD".to_string()]
}

/// The local repository at `url`, tracked as it is.
fn itself(url: &str, why: &str) -> Source {
    Source {
        url: url.to_string(),
        default_refs: head(),
        notes: vec![format!(
            "tracking the local repository itself, {url}, because {why}; commits are indexed without a push"
        )],
        asked: false,
    }
}

/// The URL of the remote called origin in what `git config --list -z` printed. git
/// fetches from the first URL; more of them are for pushing.
fn origin_in(list: &[u8]) -> Option<String> {
    let text = String::from_utf8_lossy(list);
    for entry in text.split('\0') {
        if let Some(url) = entry.strip_prefix("remote.origin.url\n") {
            let url = url.trim();
            if url.is_empty() {
                return None;
            }
            return Some(url.to_string());
        }
    }
    None
}

/// Where git would send a fetch from `origin`, run in `dir`: its configuration may send
/// it elsewhere (`url.<base>.insteadOf`).
fn sent_to<R: Runner>(runner: &mut R, dir: Option<&Path>, origin: &str) -> Result<String, Failure> {
    let out = git(runner, dir, &["ls-remote", "--get-url", "--", origin])?;
    Ok(String::from_utf8_lossy(&out).trim().to_string())
}

/// `follow_defaults`: the user named no refs, so the notes speak of the default ones.
fn source<S: ToolSource, R: Runner>(
    root: &OpenRoot,
    value: &str,
    follow_defaults: bool,
    cwd: &Path,
    tools: &S,
    runner: &mut R,
) -> Result<Source, Failure> {
    let url = repo_url(value, cwd)?;
    if let Some(path) = local_dir(&url)? {
        // git's word for it: a directory may have an empty `.git`, or a file named HEAD.
        git(runner, Some(&path), &["rev-parse", "--git-dir"])?;
        if let Ok(dir) = std::fs::canonicalize(&root.dir) {
            if path.starts_with(&dir) {
                // A vault served as code would show its notes to every caller.
                return Err(Error::refused(format!(
                    "{} is inside the root itself, which is not code to index",
                    path.display()
                ))
                .into());
            }
        }
    }
    if !is_local_path(&url) {
        if has_password(&url) {
            return Err(Error::refused(
                "the URL holds a password, which exograph.toml would keep in plain text; give the URL without it and let git's credential helper supply it"
                    .to_string(),
            )
            .into());
        }
        refuse_query(&url)?;
        // A user name of an http(s) URL may be a token.
        let bare = without_userinfo(&url);
        let mut notes = Vec::new();
        if bare != url {
            notes.push(format!(
                "left the user name out of the URL, as it may be a token: {bare}; git's credential helper supplies it"
            ));
        }
        return Ok(Source {
            url: bare,
            default_refs: head(),
            notes,
            asked: false,
        });
    }

    let checkout = Path::new(&url);
    // The whole list, because asking for one key fails alike when it is not there and
    // when git could not look.
    let list = git(runner, Some(checkout), &["config", "--list", "-z"])?;
    let origin = match origin_in(&list) {
        Some(origin) => origin,
        None => return Ok(itself(&url, "it has no remote called origin")),
    };
    // The checkout's own configuration may send git elsewhere. What the user's does, it
    // does for the indexer too, so the URL is then kept as written, unless it would be
    // taken for a path.
    let here = sent_to(runner, Some(checkout), &origin)?;
    let keep = !is_local_path(&origin) && here == sent_to(runner, None, &origin)?;
    let origin = if keep { origin } else { here };
    if is_local_path(&origin) || origin.starts_with("file://") {
        return Ok(itself(&url, "its origin is a local directory too"));
    }
    refuse_query(&origin)?;
    let origin = without_userinfo(&origin);
    // Empty when no branch is checked out. Never written in another way when a tag has
    // the name too, as `symbolic-ref --short` does.
    let shown = git(runner, Some(checkout), &["branch", "--show-current"])?;
    let shown = String::from_utf8_lossy(&shown).trim().to_string();
    let branch = if shown.is_empty() { None } else { Some(shown) };
    let pushed = match &branch {
        Some(name) => Some(format!("refs/heads/{name}")),
        None => None,
    };
    let mut names = vec!["HEAD"];
    if let Some(full) = &pushed {
        names.push(full.as_str());
    }
    let answer = match ask(tools, &origin, &names) {
        Ok(answer) => answer,
        Err(e) => {
            return Ok(itself(
                &url,
                &format!("its origin {origin} does not answer ({e})"),
            ));
        }
    };
    let instead = if git_decodes(&url) {
        "move it to a path without a %, as git would decode that".to_string()
    } else {
        format!("add file://{url}")
    };
    let mut notes = vec![format!(
        "tracking {origin}, the origin of {url}: what is pushed there is indexed. To index the local repository instead, unpushed commits included, {instead}"
    )];
    let mut default_refs = head();
    if follow_defaults {
        if let (Some(name), Some(full)) = (branch, pushed) {
            if answer.default_branch.as_ref() != Some(&full) {
                if has(&answer, 1) {
                    notes.push(format!(
                        "tracking the branch you are on, {name}, beside the default branch"
                    ));
                    default_refs.push(name);
                } else {
                    notes.push(format!(
                        "the branch you are on, {name}, is not on the origin, so it is not indexed"
                    ));
                }
            }
        }
    }
    Ok(Source {
        url: origin,
        default_refs,
        notes,
        asked: has(&answer, 0),
    })
}

/// Asks the remote about the refs the user named (`HEAD` when none), for a word of
/// warning now rather than an error in `status` later. The entry is added all the same:
/// a remote can be away and a branch not pushed yet.
fn look_at_refs<S: ToolSource>(repo: &RepoConfig, named: &[String], tools: &S) -> Vec<String> {
    let mut wanted: Vec<&str> = Vec::with_capacity(named.len().max(1));
    for name in named {
        wanted.push(name.as_str());
    }
    if wanted.is_empty() {
        wanted.push("HEAD");
    }
    let answer = match ask(tools, &repo.url, &wanted) {
        Ok(answer) => answer,
        Err(e) => {
            return vec![format!(
                "{} does not answer now, so nothing is indexed until it does: {e}",
                repo.url
            )];
        }
    };
    let mut notes = Vec::new();
    for (at, name) in wanted.iter().enumerate() {
        if !has(&answer, at) {
            notes.push(format!("{} has no ref {name} now", repo.url));
        }
    }
    notes
}
