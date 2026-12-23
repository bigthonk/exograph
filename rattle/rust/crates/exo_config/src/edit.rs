//! `exograph repo add` and `exograph repo remove`, as far as the file goes: the only
//! code that changes an `exograph.toml` that exists. The reference's
//! `src/store/edit.rs`, without the part that asks git (`exo_cli::repo`).
//!
//! The file is the owner's, comments and layout included, so it is not written anew
//! from the parsed config: an entry is added as text at the end, or its lines are cut
//! out. The result is parsed before it replaces the file and must be the old config
//! with exactly that change; otherwise the file stays as it is and the owner is asked
//! to edit it.

use std::io::Write;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use exo_access::{Error, RandomSource, Result};
use exo_write::fsio::{WriteLock, new_private_file, random_hex, sync_dir};
use exo_write::store::{Root, RootState};

use crate::config::{Config, FILE_NAME, RepoConfig, is_local_path, repo_id_from_url};
use crate::init::{repo_url, toml_string};

// ---------------------------------------------------------------------------
// What is printed
// ---------------------------------------------------------------------------

/// The part of `scheme://userinfo@host/path` before the `@`.
fn userinfo(url: &str) -> Option<&str> {
    let rest = match url.split_once("://") {
        Some((_, rest)) => rest,
        None => return None,
    };
    // The authority ends at the first of these.
    let mut end = rest.len();
    for (at, byte) in rest.bytes().enumerate() {
        if byte == b'/' || byte == b'?' || byte == b'#' {
            end = at;
            break;
        }
    }
    let authority = rest.get(..end)?;
    match authority.rsplit_once('@') {
        Some((user, _)) => Some(user),
        None => None,
    }
}

/// Whether `url` is an http or https one. As the id is derived: an entry written by
/// hand may have spaces around the URL.
pub fn is_http(url: &str) -> bool {
    match url.trim().split_once("://") {
        Some((scheme, _)) => {
            scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https")
        }
        None => false,
    }
}

/// A query is where some servers take a token, and it would become part of the id too.
pub fn refuse_query(url: &str) -> Result<()> {
    if is_http(url) && url.contains('?') {
        return Err(Error::refused(
            "the URL has a query (after the ?), which can hold a token that exograph.toml and \
             the id would keep in plain text; give a clone URL without one"
                .to_string(),
        ));
    }
    Ok(())
}

/// `text` up to its first `?`, marked as cut; whole when it has none.
fn without_query(text: &str) -> String {
    match text.split_once('?') {
        Some((before, _)) => format!("{before}?..."),
        None => text.to_string(),
    }
}

/// A configured URL as it is printed: without what may be a secret in it.
pub fn shown_url(url: &str) -> String {
    if !is_http(url) {
        // Kept to the letter but for a password: the name of a directory may end in a
        // space.
        return without_userinfo(url);
    }
    without_query(&without_userinfo(url.trim()))
}

/// An id from the command line in an error: it may be one that holds the query of a
/// URL.
pub fn as_typed(id: &str) -> String {
    without_query(id)
}

/// Whether the id of `repo` is the one its URL gives.
fn follows_from_url(repo: &RepoConfig) -> bool {
    match repo_id_from_url(&repo.url) {
        Ok(id) => id == repo.id,
        Err(_) => false,
    }
}

/// The id of an entry as it is printed: without the query, when it was derived from a
/// URL that has one.
pub fn shown_id(repo: &RepoConfig) -> String {
    if repo.id.contains('?')
        && is_http(&repo.url)
        && repo.url.contains('?')
        && follows_from_url(repo)
    {
        return without_query(&repo.id);
    }
    repo.id.clone()
}

/// Whether the URL holds a password beside its user name.
pub fn has_password(url: &str) -> bool {
    match userinfo(url) {
        Some(user) => user.contains(':'),
        None => false,
    }
}

/// An http(s) URL without its user name and password, either of which may be a token:
/// git's credential helper supplies them. ssh needs its user name, so other URLs lose
/// only a password.
pub fn without_userinfo(url: &str) -> String {
    let user = match userinfo(url) {
        Some(user) => user,
        None => return url.to_string(),
    };
    if is_http(url) {
        return url.replacen(&format!("{user}@"), "", 1);
    }
    match user.split_once(':') {
        Some((name, _)) => url.replacen(&format!("{user}@"), &format!("{name}@"), 1),
        None => url.to_string(),
    }
}

// ---------------------------------------------------------------------------
// A directory of this machine
// ---------------------------------------------------------------------------

/// Whether git reads the path of a `file://` URL as another one: it decodes `%2F`.
pub fn git_decodes(path: &str) -> bool {
    let bytes = path.as_bytes();
    let mut at = 0;
    while at < bytes.len() {
        if bytes[at] == b'%'
            && hex_at(bytes, at.saturating_add(1))
            && hex_at(bytes, at.saturating_add(2))
        {
            return true;
        }
        at += 1;
    }
    false
}

fn hex_at(bytes: &[u8], at: usize) -> bool {
    match bytes.get(at) {
        Some(byte) => byte.is_ascii_hexdigit(),
        None => false,
    }
}

/// The directory a URL of this machine names, resolved; `None` for a URL of another.
/// It must exist as it is written: git decodes `%2F` in a `file://` URL, and such a
/// one would name a directory that is not the one checked here.
pub fn local_dir(url: &str) -> Result<Option<PathBuf>> {
    let path = match url.strip_prefix("file://") {
        Some(rest) => {
            let path = match rest.strip_prefix("localhost") {
                Some(path) => path,
                None => rest,
            };
            if git_decodes(path) {
                return Err(Error::invalid(
                    "repo",
                    "git would decode the % in this file:// URL and look in another directory; \
                     give the path, or move the repository to a path without it"
                        .to_string(),
                ));
            }
            path
        }
        None => {
            if !is_local_path(url) {
                return Ok(None);
            }
            url
        }
    };
    // As for a path: it must be a git repository.
    match repo_url(path, Path::new("/")) {
        Ok(path) => Ok(Some(PathBuf::from(path))),
        Err(e) => Err(e),
    }
}

// ---------------------------------------------------------------------------
// The text
// ---------------------------------------------------------------------------

/// The `[[repo]]` table of an entry. The id is left out when it follows from the URL.
pub fn table(repo: &RepoConfig) -> String {
    let mut text = format!("[[repo]]\nurl  = {}\n", toml_string(&repo.url));
    if !follows_from_url(repo) {
        text.push_str(&format!("id   = {}\n", toml_string(&repo.id)));
    }
    let mut refs: Vec<String> = Vec::with_capacity(repo.refs.len());
    for name in &repo.refs {
        refs.push(toml_string(name));
    }
    text.push_str(&format!("refs = [{}]\n", refs.join(", ")));
    text
}

/// `text`, ended so that a table after it stands apart.
pub fn with_blank_line(text: &str) -> String {
    let mut text = text.to_string();
    if !text.is_empty() && !text.ends_with('\n') {
        text.push('\n');
    }
    if !text.is_empty() && !text.ends_with("\n\n") && !text.ends_with("\r\n\r\n") {
        text.push('\n');
    }
    text
}

/// Whether the line is the header of a `[[repo]]` table.
fn is_repo_header(line: &str) -> bool {
    match line.trim_start().strip_prefix("[[") {
        Some(rest) => match rest.split_once("]]") {
            Some((key, _)) => key.trim() == "repo",
            None => false,
        },
        None => false,
    }
}

/// `text` without its `at`-th `[[repo]]` table: from the header to the last line before
/// the next header that is not blank or a comment. Comments around the table stay, and
/// those between its lines go with it. `None` when there is no such header. The caller
/// checks the result by parsing it.
pub fn without_table(text: &str, at: usize) -> Option<String> {
    let mut lines: Vec<&str> = Vec::new();
    for line in text.split_inclusive('\n') {
        lines.push(line);
    }
    let mut start = lines.len();
    let mut seen: usize = 0;
    for (n, line) in lines.iter().enumerate() {
        if is_repo_header(line) {
            if seen == at {
                start = n;
                break;
            }
            seen += 1;
        }
    }
    if start >= lines.len() {
        return None;
    }
    let mut next = lines.len();
    for (n, line) in lines.iter().enumerate() {
        if n > start && line.trim_start().starts_with('[') {
            next = n;
            break;
        }
    }
    let mut end = next;
    while end > start + 1 {
        let line = lines[end - 1].trim();
        if !(line.is_empty() || line.starts_with('#')) {
            break;
        }
        end -= 1;
    }
    // One of the two gaps around it goes too.
    let gap_before = start == 0 || lines[start - 1].trim().is_empty();
    let gap_after = end < lines.len() && lines[end].trim().is_empty();
    if gap_before && gap_after {
        end += 1;
    }
    let mut kept = String::with_capacity(text.len());
    for (n, line) in lines.iter().enumerate() {
        if n < start || n >= end {
            kept.push_str(line);
        }
    }
    Some(kept)
}

// ---------------------------------------------------------------------------
// The change
// ---------------------------------------------------------------------------

/// `refused` when the id is configured already.
pub fn refuse_duplicate(config: &Config, id: &str) -> Result<()> {
    match config.repo(id) {
        None => Ok(()),
        Some(known) => Err(Error::refused(format!(
            "repository {} is configured already, from {} with refs {}; to change it, edit \
             exograph.toml, and to keep both give this one another id with --id",
            as_typed(id),
            shown_url(&known.url),
            known.refs.join(", ")
        ))),
    }
}

fn by_hand() -> Error {
    Error::refused(
        "exograph.toml is laid out in a way this command cannot change safely, so it was left \
         as it is; edit its [[repo]] tables by hand"
            .to_string(),
    )
}

/// One change to the `[[repo]]` tables of the file.
enum Change<'a> {
    Add(&'a RepoConfig),
    /// By the id, whole or as it is printed ([`shown_id`]).
    Remove(&'a str),
}

/// Which entry `id` names, whole or as it is printed. `refused` when that is more than
/// one, `not_found` when it is none.
fn named(config: &Config, id: &str) -> Result<usize> {
    let mut found = None;
    for (n, repo) in config.repos.iter().enumerate() {
        if repo.id == id || shown_id(repo) == id {
            if found.is_some() {
                return Err(Error::refused(format!(
                    "more than one repository is printed as {}, so none was removed; edit \
                     exograph.toml by hand",
                    as_typed(id)
                )));
            }
            found = Some(n);
        }
    }
    if let Some(at) = found {
        return Ok(at);
    }
    let mut known: Vec<String> = Vec::with_capacity(config.repos.len());
    for repo in &config.repos {
        known.push(shown_id(repo));
    }
    // Cut for print, the id could read like one that is listed after it.
    let missing = if as_typed(id) == id {
        format!("no such repository: {id}")
    } else {
        "no repository has the id that was given in full (its query is not repeated here)"
            .to_string()
    };
    let has = if known.is_empty() {
        "none".to_string()
    } else {
        known.join(", ")
    };
    Err(Error::not_found(format!(
        "{missing}; exograph.toml has {has}"
    )))
}

/// What `change` makes of `text`, with the same change made to `config`, and the entry
/// it took out.
fn changed(
    change: &Change<'_>,
    text: &str,
    config: &mut Config,
) -> Result<(String, Option<RepoConfig>)> {
    match change {
        Change::Add(repo) => {
            refuse_duplicate(config, &repo.id)?;
            config.repos.push((*repo).clone());
            Ok((format!("{}{}", with_blank_line(text), table(repo)), None))
        }
        Change::Remove(id) => {
            let at = named(config, id)?;
            let removed = config.repos.remove(at);
            match without_table(text, at) {
                Some(text) => Ok((text, Some(removed))),
                None => Err(by_hand()),
            }
        }
    }
}

/// Adds `repo` to the `exograph.toml` of the root at `root_dir`, as a table at its end.
/// `refused` when its id is configured already.
pub fn add<R: RandomSource>(root_dir: &Path, repo: &RepoConfig, random: &mut R) -> Result<()> {
    match edit(root_dir, &Change::Add(repo), random) {
        Ok(_) => Ok(()),
        Err(e) => Err(e),
    }
}

/// Removes the repository `id` from the `exograph.toml` of the root at `root_dir` and
/// returns its entry. The id may be given as it is printed ([`shown_id`]). `refused`
/// when that is more than one entry, `not_found` when it is none.
pub fn remove<R: RandomSource>(root_dir: &Path, id: &str, random: &mut R) -> Result<RepoConfig> {
    match edit(root_dir, &Change::Remove(id), random) {
        Ok(Some(removed)) => Ok(removed),
        Ok(None) => Err(Error::internal("nothing was removed".to_string())),
        Err(e) => Err(e),
    }
}

// ---------------------------------------------------------------------------
// The file
// ---------------------------------------------------------------------------

/// The write crate's error with the same code and text.
fn from_write(error: exo_write::Error) -> Error {
    match error {
        exo_write::Error::InvalidArgument { field, message } => Error::invalid(&field, message),
        exo_write::Error::NotFound(message) => Error::not_found(message),
        exo_write::Error::Refused(message) => Error::refused(message),
        exo_write::Error::Io { context, source } => Error::io(context, source),
        exo_write::Error::Config(message) => Error::config(message),
        exo_write::Error::Internal(message) => Error::internal(message),
        other => Error::internal(other.to_string()),
    }
}

/// Replaces `exograph.toml` by what `change` makes of its text. The same change is
/// made to the parsed config, and the new text must parse to that.
///
/// The root's write lock is held, so two commands do not lose each other's entry, and
/// the new file is renamed into place, so a server reads the old one or the new one.
fn edit<R: RandomSource>(
    root_dir: &Path,
    change: &Change<'_>,
    random: &mut R,
) -> Result<Option<RepoConfig>> {
    // The write crate finds the lock through a root, which wants the write's part of
    // a config. The file is read again once the lock is held.
    let write_config = Config::load(root_dir)?.write_config();
    let state = RootState::new();
    let root = match Root::open(root_dir, &write_config, &state) {
        Ok(root) => root,
        Err(e) => return Err(from_write(e)),
    };
    let _lock = match WriteLock::acquire(&root) {
        Ok(lock) => lock,
        Err(e) => return Err(from_write(e)),
    };
    let text = Config::read(root.dir())?;
    let mut config = Config::parse(&text)?;
    let (new, removed) = changed(change, &text, &mut config)?;
    match Config::parse(&new) {
        Ok(parsed) => {
            if parsed != config {
                return Err(by_hand());
            }
        }
        Err(_) => return Err(by_hand()),
    }
    // The file may be a link into the owner's own configuration repository.
    let named = root.dir().join(FILE_NAME);
    let path = match std::fs::canonicalize(&named) {
        Ok(path) => path,
        Err(e) => return Err(Error::io(format!("resolve {}", named.display()), e)),
    };
    let tag = match random_hex(random, 8) {
        Ok(tag) => tag,
        Err(e) => return Err(from_write(e)),
    };
    let temp = path.with_file_name(format!(".exograph.toml.{tag}.tmp"));
    if let Err(e) = replace(&temp, &path, &new, root.dir(), &text) {
        let _ = std::fs::remove_file(&temp);
        return Err(e);
    }
    match path.parent() {
        Some(dir) => match sync_dir(dir) {
            Ok(()) => Ok(removed),
            Err(e) => Err(from_write(e)),
        },
        None => Ok(removed),
    }
}

/// Writes `new` beside `path` as `temp` and renames it onto `path`, unless the file is
/// no longer `text`.
fn replace(temp: &Path, path: &Path, new: &str, root_dir: &Path, text: &str) -> Result<()> {
    if let Err(e) = write_like(temp, path, new) {
        return Err(Error::io(format!("write {}", path.display()), e));
    }
    // An editor does not take the lock. This is a last look, not a guard.
    if Config::read(root_dir)? != text {
        return Err(Error::refused(
            "exograph.toml changed while this command ran, so it was left as it is; run the \
             command again"
                .to_string(),
        ));
    }
    match std::fs::rename(temp, path) {
        Ok(()) => Ok(()),
        Err(e) => Err(Error::io(format!("rename onto {}", path.display()), e)),
    }
}

/// A new file `temp` that holds `new`, with the owner, the group and the mode of the
/// file at `path`, flushed to disk.
fn write_like(temp: &Path, path: &Path, new: &str) -> std::io::Result<()> {
    let mut file = new_private_file(temp)?;
    file.write_all(new.as_bytes())?;
    let old = std::fs::metadata(path)?;
    // Another account may read the file by its group. The owner may not give a file to
    // another user, and then the command fails and changes nothing.
    let now = file.metadata()?;
    let uid = if now.uid() != old.uid() {
        Some(old.uid())
    } else {
        None
    };
    let gid = if now.gid() != old.gid() {
        Some(old.gid())
    } else {
        None
    };
    if uid.is_some() || gid.is_some() {
        std::os::unix::fs::fchown(&file, uid, gid)?;
    }
    file.set_permissions(old.permissions())?;
    file.sync_all()
}
