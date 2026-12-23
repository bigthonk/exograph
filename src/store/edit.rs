//! `exograph repo add` and `exograph repo remove`: the only code that changes an
//! `exograph.toml` that exists.
//!
//! The file is the owner's, comments and layout included, so it is not written anew from
//! the parsed config: an entry is added as text at the end, or its lines are cut out.
//! The result is parsed before it replaces the file and must be the old config with
//! exactly that change; otherwise the file stays as it is and the owner is asked to edit
//! it. Running servers follow the file ([`Root::refresh_repos`]).

use std::io::Write as _;
use std::path::{Path, PathBuf};

use super::Root;
use super::config::{Config, RepoConfig, is_local_path, repo_id_from_url, validate_repo_id};
use super::init::{repo_url, toml_string};
use crate::error::{Error, Result};
use crate::git::{self, LOCAL_LIMIT};
use crate::util::{new_private_file, random_hex};

/// What `exograph repo add` did.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Added {
    pub repo: RepoConfig,
    /// What the user should know: how the URL and the refs were chosen, and what is
    /// likely to go wrong. One line each.
    pub notes: Vec<String>,
}

/// Adds a repository to the root's `exograph.toml`. `value` is a clone URL, or the path
/// of a local repository relative to `cwd`; `refs` empty stands for the default ones;
/// `id` is needed only when the one derived from the URL will not do.
///
/// `refused` when the id is configured already.
pub fn add_repo(
    root: &Root,
    value: &str,
    refs: &[String],
    id: Option<&str>,
    cwd: &Path,
) -> Result<Added> {
    if let Some(twice) = (1..refs.len()).find(|&n| refs[..n].contains(&refs[n])) {
        return Err(Error::invalid(
            "ref",
            format!("{} is given twice", refs[twice]),
        ));
    }
    let Source {
        url,
        default_refs,
        mut notes,
        asked,
    } = source(root, value, refs.is_empty(), cwd)?;
    let id = match id {
        Some(id) => id.to_string(),
        None => repo_id_from_url(&url)?,
    };
    validate_repo_id(&id)?;
    let repo = RepoConfig {
        id,
        url,
        refs: if refs.is_empty() {
            default_refs
        } else {
            refs.to_vec()
        },
    };
    // Before the remote is asked about named refs, and again under the lock.
    refuse_duplicate(&Config::load(root.dir())?, &repo.id)?;
    if !(asked && refs.is_empty()) {
        notes.extend(look_at_refs(&repo, refs));
    }
    edit(root, |text, config| {
        refuse_duplicate(config, &repo.id)?;
        config.repos.push(repo.clone());
        Ok(format!("{}{}", with_blank_line(text), table(&repo)))
    })?;
    Ok(Added { repo, notes })
}

/// Removes the repository `id` from the root's `exograph.toml` and returns its entry. The
/// id may be given as it is printed ([`shown_id`]). `refused` when that is not one entry.
pub fn remove_repo(root: &Root, id: &str) -> Result<RepoConfig> {
    let mut removed = None;
    edit(root, |text, config| {
        let named = |repo: &RepoConfig| repo.id == id || shown_id(repo) == id;
        let mut matching = (0..config.repos.len()).filter(|&n| named(&config.repos[n]));
        let found = matching.next();
        if matching.next().is_some() {
            return Err(Error::refused(format!(
                "more than one repository is printed as {}, so none was removed; edit \
                 exograph.toml by hand",
                as_typed(id)
            )));
        }
        let Some(at) = found else {
            let known: Vec<String> = config.repos.iter().map(shown_id).collect();
            // Cut for print, the id could read like one that is listed after it.
            let missing = if as_typed(id) == id {
                format!("no such repository: {id}")
            } else {
                "no repository has the id that was given in full (its query is not repeated \
                 here)"
                    .to_string()
            };
            return Err(Error::not_found(format!(
                "{missing}; exograph.toml has {}",
                if known.is_empty() {
                    "none".to_string()
                } else {
                    known.join(", ")
                }
            )));
        };
        removed = Some(config.repos.remove(at));
        without_table(text, at).ok_or_else(by_hand)
    })?;
    removed.ok_or_else(|| Error::internal("nothing was removed"))
}

fn refuse_duplicate(config: &Config, id: &str) -> Result<()> {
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

/// Where a repository is fetched from, and why from there.
struct Source {
    url: String,
    default_refs: Vec<String>,
    notes: Vec<String>,
    /// The remote has answered for the default refs.
    asked: bool,
}

/// `follow_defaults`: the user named no refs, so the notes speak of the default ones.
fn source(root: &Root, value: &str, follow_defaults: bool, cwd: &Path) -> Result<Source> {
    let head = || vec!["HEAD".to_string()];
    let url = repo_url(value, cwd)?;
    if let Some(path) = local_dir(&url)? {
        // git's word for it: a directory may have an empty `.git`, or a file named HEAD.
        git::run_git(Some(&path), ["rev-parse", "--git-dir"], None, LOCAL_LIMIT)?;
        let inside = |dir: &Path| std::fs::canonicalize(dir).is_ok_and(|dir| path.starts_with(dir));
        if inside(root.dir()) {
            // A vault served as code would show its notes to every caller.
            return Err(Error::refused(format!(
                "{} is inside the root itself, which is not code to index",
                path.display()
            )));
        }
    }
    if !is_local_path(&url) {
        if has_password(&url) {
            return Err(Error::refused(
                "the URL holds a password, which exograph.toml would keep in plain text; give \
                 the URL without it and let git's credential helper supply it",
            ));
        }
        refuse_query(&url)?;
        // A user name of an http(s) URL may be a token.
        let bare = without_userinfo(&url);
        let notes = if bare == url {
            Vec::new()
        } else {
            vec![format!(
                "left the user name out of the URL, as it may be a token: {bare}; git's \
                 credential helper supplies it"
            )]
        };
        return Ok(Source {
            url: bare,
            default_refs: head(),
            notes,
            asked: false,
        });
    }

    let checkout = Path::new(&url);
    let itself = |why: &str| Source {
        url: url.clone(),
        default_refs: head(),
        notes: vec![format!(
            "tracking the local repository itself, {url}, because {why}; commits are indexed \
             without a push"
        )],
        asked: false,
    };
    // The whole list, because asking for one key fails alike when it is not there and when
    // git could not look. git fetches from the first URL; more of them are for pushing.
    let list = git::run_git(
        Some(checkout),
        ["config", "--list", "-z"],
        None,
        LOCAL_LIMIT,
    )?;
    let origin = String::from_utf8_lossy(&list)
        .split('\0')
        .find_map(|entry| entry.strip_prefix("remote.origin.url\n"))
        .map(|url| url.trim().to_string())
        .filter(|url| !url.is_empty());
    let Some(origin) = origin else {
        return Ok(itself("it has no remote called origin"));
    };
    // The checkout's own configuration may send git elsewhere (`url.<base>.insteadOf`). What
    // the user's does, it does for the indexer too, so the URL is then kept as written,
    // unless it would be taken for a path.
    let sent_to = |dir: Option<&Path>| -> Result<String> {
        let args = ["ls-remote", "--get-url", "--", &origin];
        let out = git::run_git(dir, args, None, LOCAL_LIMIT)?;
        Ok(String::from_utf8_lossy(&out).trim().to_string())
    };
    let here = sent_to(Some(checkout))?;
    let keep = !is_local_path(&origin) && here == sent_to(None)?;
    let origin = if keep { origin } else { here };
    if is_local_path(&origin) || origin.starts_with("file://") {
        return Ok(itself("its origin is a local directory too"));
    }
    refuse_query(&origin)?;
    let origin = without_userinfo(&origin);
    // Empty when no branch is checked out. Never written in another way when a tag has the
    // name too, as `symbolic-ref --short` does.
    let shown = git::run_git(
        Some(checkout),
        ["branch", "--show-current"],
        None,
        LOCAL_LIMIT,
    )?;
    let branch =
        Some(String::from_utf8_lossy(&shown).trim().to_string()).filter(|name| !name.is_empty());
    let pushed = branch.as_ref().map(|name| format!("refs/heads/{name}"));
    let mut patterns = vec!["HEAD"];
    patterns.extend(pushed.as_deref());
    let (found, default) = match git::ls_remote_with_default(&origin, &patterns) {
        Ok(answer) => answer,
        Err(e) => {
            return Ok(itself(&format!(
                "its origin {origin} does not answer ({e})"
            )));
        }
    };
    let mut notes = vec![format!(
        "tracking {origin}, the origin of {url}: what is pushed there is indexed. To index \
         the local repository instead, unpushed commits included, {}",
        if git_decodes(&url) {
            "move it to a path without a %, as git would decode that".to_string()
        } else {
            format!("add file://{url}")
        }
    )];
    let mut default_refs = head();
    if follow_defaults
        && let (Some(name), Some(full)) = (branch, pushed)
        && default.as_ref() != Some(&full)
    {
        if found.iter().any(|target| target.name == full) {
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
    Ok(Source {
        url: origin,
        default_refs,
        notes,
        asked: found.iter().any(|target| target.name == "HEAD"),
    })
}

/// The directory a URL of this machine names, resolved; `None` for a URL of another. It
/// must exist as it is written: git decodes `%2F` in a `file://` URL, and such a one
/// would name a directory that is not the one checked here.
fn local_dir(url: &str) -> Result<Option<PathBuf>> {
    let path = match url.strip_prefix("file://") {
        Some(rest) => rest.strip_prefix("localhost").unwrap_or(rest),
        None if is_local_path(url) => url,
        None => return Ok(None),
    };
    if url.starts_with("file://") && git_decodes(path) {
        return Err(Error::invalid(
            "repo",
            "git would decode the % in this file:// URL and look in another directory; give \
             the path, or move the repository to a path without it",
        ));
    }
    // As for a path: it must be a git repository.
    repo_url(path, Path::new("/")).map(|path| Some(path.into()))
}

/// Whether git reads the path of a `file://` URL as another one: it decodes `%2F`.
fn git_decodes(path: &str) -> bool {
    path.split('%').skip(1).any(|rest| {
        let hex = rest.as_bytes().get(..2);
        hex.is_some_and(|hex| hex.iter().all(u8::is_ascii_hexdigit))
    })
}

/// The part of `scheme://userinfo@host/path` before the `@`.
fn userinfo(url: &str) -> Option<&str> {
    let (_, rest) = url.split_once("://")?;
    let authority = rest.split(['/', '?', '#']).next()?;
    authority.rsplit_once('@').map(|(user, _)| user)
}

fn is_http(url: &str) -> bool {
    // As the id is derived: an entry written by hand may have spaces around the URL.
    url.trim().split_once("://").is_some_and(|(scheme, _)| {
        ["http", "https"]
            .iter()
            .any(|s| scheme.eq_ignore_ascii_case(s))
    })
}

/// A query is where some servers take a token, and it would become part of the id too.
fn refuse_query(url: &str) -> Result<()> {
    if is_http(url) && url.contains('?') {
        return Err(Error::refused(
            "the URL has a query (after the ?), which can hold a token that exograph.toml and \
             the id would keep in plain text; give a clone URL without one",
        ));
    }
    Ok(())
}

/// A configured URL as it is printed: without what may be a secret in it.
pub fn shown_url(url: &str) -> String {
    if !is_http(url) {
        // Kept to the letter but for a password: the name of a directory may end in a space.
        return without_userinfo(url);
    }
    let bare = without_userinfo(url.trim());
    match bare.split_once('?') {
        Some((before, _)) => format!("{before}?..."),
        None => bare,
    }
}

/// An id from the command line in an error: it may be one that holds the query of a URL.
fn as_typed(id: &str) -> String {
    match id.split_once('?') {
        Some((before, _)) => format!("{before}?..."),
        None => id.to_string(),
    }
}

/// The id of an entry as it is printed: without the query, when it was derived from a URL
/// that has one.
pub fn shown_id(repo: &RepoConfig) -> String {
    let derived = || repo_id_from_url(&repo.url).is_ok_and(|id| id == repo.id);
    match repo.id.split_once('?') {
        Some((before, _)) if is_http(&repo.url) && repo.url.contains('?') && derived() => {
            format!("{before}?...")
        }
        _ => repo.id.clone(),
    }
}

fn has_password(url: &str) -> bool {
    userinfo(url).is_some_and(|user| user.contains(':'))
}

/// An http(s) URL without its user name and password, either of which may be a token:
/// git's credential helper supplies them. ssh needs its user name, so other URLs lose
/// only a password.
fn without_userinfo(url: &str) -> String {
    let Some(user) = userinfo(url) else {
        return url.to_string();
    };
    let http = is_http(url);
    match user.split_once(':') {
        _ if http => url.replacen(&format!("{user}@"), "", 1),
        Some((name, _)) => url.replacen(&format!("{user}@"), &format!("{name}@"), 1),
        None => url.to_string(),
    }
}

/// Asks the remote about the refs the user named (`HEAD` when none), for a word of
/// warning now rather than an error in `status` later. The entry is added all the same:
/// a remote can be away and a branch not pushed yet.
fn look_at_refs(repo: &RepoConfig, named: &[String]) -> Vec<String> {
    let wanted: Vec<&str> = if named.is_empty() {
        vec!["HEAD"]
    } else {
        named.iter().map(String::as_str).collect()
    };
    let found = match git::ls_remote(&repo.url, &wanted) {
        Ok(found) => found,
        Err(e) => {
            return vec![format!(
                "{} does not answer now, so nothing is indexed until it does: {e}",
                repo.url
            )];
        }
    };
    wanted
        .into_iter()
        .filter(|name| {
            !found.iter().any(|target| {
                target.name == *name
                    || target
                        .name
                        .strip_suffix(name)
                        .is_some_and(|before| before.ends_with('/'))
            })
        })
        .map(|name| format!("{} has no ref {name} now", repo.url))
        .collect()
}

/// The `[[repo]]` table of an entry. The id is left out when it follows from the URL.
fn table(repo: &RepoConfig) -> String {
    let refs: Vec<String> = repo.refs.iter().map(|name| toml_string(name)).collect();
    let mut text = format!("[[repo]]\nurl  = {}\n", toml_string(&repo.url));
    if repo_id_from_url(&repo.url).ok().as_ref() != Some(&repo.id) {
        text.push_str(&format!("id   = {}\n", toml_string(&repo.id)));
    }
    text.push_str(&format!("refs = [{}]\n", refs.join(", ")));
    text
}

/// `text`, ended so that a table after it stands apart.
fn with_blank_line(text: &str) -> String {
    let mut text = text.to_string();
    if !text.is_empty() && !text.ends_with('\n') {
        text.push('\n');
    }
    if !text.is_empty() && !text.ends_with("\n\n") && !text.ends_with("\r\n\r\n") {
        text.push('\n');
    }
    text
}

/// `text` without its `at`-th `[[repo]]` table: from the header to the last line before
/// the next header that is not blank or a comment. Comments around the table stay, and
/// those between its lines go with it. `None`
/// when there is no such header. The caller checks the result by parsing it.
fn without_table(text: &str, at: usize) -> Option<String> {
    let lines: Vec<&str> = text.split_inclusive('\n').collect();
    let is_repo = |line: &&str| {
        line.trim_start()
            .strip_prefix("[[")
            .and_then(|rest| rest.split_once("]]"))
            .is_some_and(|(key, _)| key.trim() == "repo")
    };
    let start = lines
        .iter()
        .enumerate()
        .filter(|(_, line)| is_repo(line))
        .nth(at)?
        .0;
    let next = lines[start + 1..]
        .iter()
        .position(|line| line.trim_start().starts_with('['))
        .map_or(lines.len(), |n| start + 1 + n);
    let mut end = next;
    while end > start + 1 {
        let line = lines[end - 1].trim();
        if !(line.is_empty() || line.starts_with('#')) {
            break;
        }
        end -= 1;
    }
    // One of the two gaps around it goes too.
    if start
        .checked_sub(1)
        .is_none_or(|before| lines[before].trim().is_empty())
        && lines.get(end).is_some_and(|line| line.trim().is_empty())
    {
        end += 1;
    }
    Some([&lines[..start], &lines[end..]].concat().concat())
}

fn by_hand() -> Error {
    Error::refused(
        "exograph.toml is laid out in a way this command cannot change safely, so it was left \
         as it is; edit its [[repo]] tables by hand",
    )
}

/// Replaces `exograph.toml` by what `change` makes of its text. `change` also makes the
/// same change to the parsed config, and the new text must parse to that.
///
/// The root's write lock is held, so two commands do not lose each other's entry, and
/// the new file is renamed into place, so a server reads the old one or the new one.
fn edit(root: &Root, change: impl FnOnce(&str, &mut Config) -> Result<String>) -> Result<()> {
    let _lock = crate::vault::append::hold_write_lock(root)?;
    let text = Config::read(root.dir())?;
    let mut config = Config::parse(&text)?;
    let new = change(&text, &mut config)?;
    if !Config::parse(&new).is_ok_and(|parsed| parsed == config) {
        return Err(by_hand());
    }
    // The file may be a link into the owner's own configuration repository.
    let path = std::fs::canonicalize(root.config_path())
        .map_err(|e| Error::io(format!("resolve {}", root.config_path().display()), e))?;
    let tag = random_hex(8).map_err(|e| Error::io("make a temporary name", e))?;
    let temp = path.with_file_name(format!(".exograph.toml.{tag}.tmp"));
    let written = (|| {
        let mut file = new_private_file(&temp)?;
        file.write_all(new.as_bytes())?;
        let old = std::fs::metadata(&path)?;
        #[cfg(unix)]
        {
            // Another account may read the file by its group. The owner may not give a
            // file to another user, and then the command fails and changes nothing.
            use std::os::unix::fs::{MetadataExt, fchown};
            let new = file.metadata()?;
            let uid = (new.uid() != old.uid()).then(|| old.uid());
            let gid = (new.gid() != old.gid()).then(|| old.gid());
            if uid.is_some() || gid.is_some() {
                fchown(&file, uid, gid)?;
            }
        }
        file.set_permissions(old.permissions())?;
        file.sync_all()
    })()
    .map_err(|e| Error::io(format!("write {}", path.display()), e))
    // An editor does not take the lock. This is a last look, not a guard.
    .and_then(|()| match Config::read(root.dir())? == text {
        true => Ok(()),
        false => Err(Error::refused(
            "exograph.toml changed while this command ran, so it was left as it is; run the \
             command again",
        )),
    })
    .and_then(|()| {
        std::fs::rename(&temp, &path)
            .map_err(|e| Error::io(format!("rename onto {}", path.display()), e))
    });
    if written.is_err() {
        let _ = std::fs::remove_file(&temp);
        return written;
    }
    match path.parent() {
        Some(dir) => crate::vault::append::sync_dir(dir),
        None => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;

    const BASE: &str = "# mine\nschema = 2\norganisation = \"acme\" # us\n";

    fn root_with(text: &str) -> (tempfile::TempDir, Root) {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("root");
        std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("exograph.toml"), text).unwrap();
        let root = Root::open(&dir).unwrap();
        (tmp, root)
    }

    fn text_of(root: &Root) -> String {
        std::fs::read_to_string(root.config_path()).unwrap()
    }

    #[test]
    fn a_local_repository_is_added_and_removed_and_the_rest_stays() {
        let (tmp, root) = root_with(BASE);
        let mut repo = TestRepo::init(tmp.path().join("code"));
        repo.write("a.rs", "fn a() {}\n");
        repo.commit("a");
        let added = add_repo(&root, "code", &[], None, tmp.path()).unwrap();
        let path = std::fs::canonicalize(tmp.path().join("code")).unwrap();
        assert_eq!(added.repo.url, path.to_str().unwrap());
        assert_eq!(added.repo.refs, ["HEAD"]);
        assert_eq!(added.notes.len(), 1, "{:?}", added.notes);
        assert!(added.notes[0].contains("no remote called origin"));
        let text = text_of(&root);
        assert!(text.starts_with(&format!("{BASE}\n[[repo]]\n")), "{text}");
        assert_eq!(
            Config::parse(&text).unwrap().repos,
            std::slice::from_ref(&added.repo)
        );

        // The id is taken, whatever the path is written like; the root was opened before.
        let e = add_repo(&root, "./code/", &[], None, tmp.path()).unwrap_err();
        assert_eq!(e.code(), "refused");
        assert!(e.to_string().contains("--id"), "{e}");
        assert_eq!(text_of(&root), text);

        // Another id and other refs. One of them does not exist, and that is said.
        let refs = ["HEAD".to_string(), "nope".to_string()];
        let second = add_repo(&root, "code", &refs, Some("acme/code"), tmp.path()).unwrap();
        assert_eq!(second.repo.refs, refs);
        assert!(
            second
                .notes
                .last()
                .unwrap()
                .ends_with("has no ref nope now")
        );
        assert_eq!(Config::load(root.dir()).unwrap().repos.len(), 2);

        assert_eq!(remove_repo(&root, &added.repo.id).unwrap(), added.repo);
        assert_eq!(remove_repo(&root, "acme/code").unwrap(), second.repo);
        assert_eq!(text_of(&root).trim_end(), BASE.trim_end());
        let e = remove_repo(&root, "acme/code").unwrap_err();
        assert_eq!(e.code(), "not_found");
    }

    #[test]
    fn the_origin_of_a_checkout_is_tracked_only_when_it_answers() {
        let (tmp, root) = root_with(BASE);
        let mut repo = TestRepo::init(tmp.path().join("code"));
        repo.write("a.rs", "fn a() {}\n");
        repo.commit("a");
        let set = |url: &str| {
            let args = ["config", "remote.origin.url", url];
            git::run_git(Some(repo.path()), args, None, LOCAL_LIMIT).unwrap();
        };
        for (origin, why) in [
            ("../elsewhere", "a local directory too"),
            // Nothing listens on port 1 of this machine.
            ("http://user:s3cret@127.0.0.1:1/a/b.git", "does not answer"),
        ] {
            set(origin);
            let source = source(&root, "code", true, tmp.path()).unwrap();
            assert!(Path::new(&source.url).ends_with("code"));
            assert!(source.notes[0].contains(why), "{:?}", source.notes);
            assert!(!source.notes[0].contains("s3cret"), "{:?}", source.notes);
        }
    }

    #[test]
    fn a_url_is_added_as_given_unless_it_holds_a_password() {
        let (tmp, root) = root_with(BASE);
        let url = "http://127.0.0.1:1/a/b.git";
        let added = add_repo(&root, url, &[], None, tmp.path()).unwrap();
        assert_eq!(
            (added.repo.id.as_str(), added.repo.url.as_str()),
            ("127.0.0.1/a/b", url)
        );
        assert!(added.notes[0].contains("does not answer now"));
        let token = "http://t0ken@127.0.0.1:1/a/c.git";
        let added = add_repo(&root, token, &[], None, tmp.path()).unwrap();
        assert_eq!(added.repo.url, "http://127.0.0.1:1/a/c.git");
        assert!(added.notes[0].contains("left the user name out"));
        assert!(!text_of(&root).contains("t0ken"));
        let query = "https://127.0.0.1:1/a/d.git?token=s3cret";
        let e = add_repo(&root, query, &[], None, tmp.path()).unwrap_err();
        assert!(
            e.code() == "refused" && !e.to_string().contains("s3cret"),
            "{e}"
        );
        assert_eq!(shown_url(query), "https://127.0.0.1:1/a/d.git?...");
        let e = add_repo(&root, "https://a:b@example.test/x", &[], None, tmp.path()).unwrap_err();
        assert_eq!(e.code(), "refused");
        assert!(!e.to_string().contains("a:b"), "{e}");
        for (url, clean) in [
            ("https://t0ken@h/x.git", "https://h/x.git"),
            ("HTTPS://t0ken@h/x.git", "HTTPS://h/x.git"),
            ("https://u:p@h:8443/x", "https://h:8443/x"),
            ("ssh://git:p@h/x", "ssh://git@h/x"),
            ("ssh://git@h/x", "ssh://git@h/x"),
            ("git@h:x/y.git", "git@h:x/y.git"),
            ("https://h/x@y", "https://h/x@y"),
        ] {
            assert_eq!(without_userinfo(url), clean);
        }
    }

    /// git fetches from the first URL of a remote, and a failure to look is no answer.
    #[test]
    fn the_origin_is_the_one_git_fetches_from() {
        let (tmp, root) = root_with(BASE);
        let mut repo = TestRepo::init(tmp.path().join("code"));
        repo.write("a.rs", "fn a() {}\n");
        repo.commit("a");
        for url in [
            "http://127.0.0.1:1/first/x.git",
            "http://127.0.0.1:1/second/x.git",
        ] {
            repo.git(&["config", "--add", "remote.origin.url", url]);
        }
        let from = source(&root, "code", true, tmp.path()).unwrap();
        assert!(from.notes[0].contains("/first/x.git"), "{:?}", from.notes);
        // The checkout's own rewriting is followed.
        repo.git(&[
            "config",
            "url.http://127.0.0.1:1/fork/.insteadOf",
            "http://127.0.0.1:1/first/",
        ]);
        let from = source(&root, "code", true, tmp.path()).unwrap();
        assert!(from.notes[0].contains("/fork/x.git"), "{:?}", from.notes);
        // Also when the URL would pass for a path without it.
        repo.git(&["config", "--unset-all", "remote.origin.url"]);
        repo.git(&["config", "remote.origin.url", "acme/x.git"]);
        repo.git(&["config", "url.http://127.0.0.1:1/acme/.insteadOf", "acme/"]);
        let from = source(&root, "code", true, tmp.path()).unwrap();
        assert!(from.notes[0].contains(":1/acme/x.git"), "{:?}", from.notes);

        let odd = tmp.path().join("team:work/code");
        std::fs::create_dir_all(odd.parent().unwrap()).unwrap();
        std::fs::rename(repo.path(), &odd).unwrap();
        assert!(source(&root, odd.to_str().unwrap(), true, tmp.path()).is_err());
    }

    /// What is said is about the refs that were chosen, and an entry can come back
    /// through a root that was opened before it went.
    #[test]
    fn named_refs_are_the_ones_spoken_of() {
        let (tmp, root) = root_with(BASE);
        let mut repo = TestRepo::init(tmp.path().join("100%/code"));
        repo.write("a.rs", "fn a() {}\n");
        repo.commit("a");
        repo.git(&["branch", "release"]);
        let release = ["release".to_string()];
        let url = format!("file://{}", repo.path().display());
        let added = add_repo(&root, &url, &release, Some("a/b"), tmp.path()).unwrap();
        assert_eq!(added.repo.refs, release);
        assert!(
            added.notes.iter().all(|note| !note.contains("HEAD")),
            "{:?}",
            added.notes
        );
        let opened = Root::open(root.dir()).unwrap();
        remove_repo(&opened, "a/b").unwrap();
        add_repo(&opened, &url, &release, Some("a/b"), tmp.path()).unwrap();

        let twice = ["dev".to_string(), "dev".to_string()];
        let e = add_repo(&root, &url, &twice, Some("a/c"), tmp.path()).unwrap_err();
        assert!(e.to_string().contains("given twice"), "{e}");
    }

    #[test]
    fn a_vault_is_not_code() {
        let (tmp, root) = root_with(BASE);
        let vault = root.dir().join("vaults/org");
        TestRepo::init(&vault);
        for value in [
            vault.to_str().unwrap().to_string(),
            format!("file://{}", vault.display()),
        ] {
            let e = add_repo(&root, &value, &[], None, tmp.path()).unwrap_err();
            assert_eq!(e.code(), "refused", "{value}");
        }
        // Nor is it by a name that only git resolves, or a directory that is not there yet.
        let encoded = format!("file://{}", vault.display()).replace("/org", "%2Forg");
        let missing = format!("file://{}/no", vault.display());
        let plain = format!("file://{}", tmp.path().display());
        let hollow = tmp.path().join("hollow");
        std::fs::create_dir_all(hollow.join(".git")).unwrap();
        let hollow_url = format!("file://{}", hollow.display());
        let hollow = hollow.to_str().unwrap().to_string();
        for value in [encoded, missing, plain, hollow_url, hollow] {
            assert!(
                add_repo(&root, &value, &[], None, tmp.path()).is_err(),
                "{value}"
            );
        }
        assert_eq!(text_of(&root), BASE);
    }

    #[test]
    fn one_table_is_cut_out_of_a_file_laid_out_by_hand() {
        let text = format!(
            "{BASE}\n# Code.\n[[repo]] # first\nurl = \"/srv/a\"\nrefs = [\n  \"HEAD\",\n  # and\n  \
             \"dev\",\n]\n\n# The second one.\n[[ repo ]]\nurl = \"/srv/b\"\n\n[people.bea]\n"
        );
        let (_tmp, root) = root_with(&text);
        assert_eq!(
            remove_repo(&root, "localhost/srv/a").unwrap().refs,
            ["HEAD", "dev"]
        );
        assert_eq!(
            text_of(&root),
            format!(
                "{BASE}\n# Code.\n\n# The second one.\n[[ repo ]]\nurl = \"/srv/b\"\n\n[people.bea]\n"
            )
        );
        remove_repo(&root, "localhost/srv/b").unwrap();
        assert!(text_of(&root).ends_with("# The second one.\n\n[people.bea]\n"));
    }

    /// An id is shortened only when it holds the query of its URL, and one that is printed
    /// for two entries removes neither.
    #[test]
    fn an_id_as_it_is_printed_removes_one_entry_or_none() {
        let blue = "[[repo]]\nurl = \"https://h.test/a?t=blue\"\n";
        let green = "[[repo]]\nurl = \"https://h.test/a?t=green\"\n";
        let literal = "[[repo]]\nurl = \"/srv/a\"\nid = \"h.test/a?...\"\n";
        for other in [green, literal] {
            let text = format!("{BASE}{blue}{other}");
            let (_tmp, root) = root_with(&text);
            let e = remove_repo(&root, "h.test/a?...").unwrap_err();
            assert_eq!(e.code(), "refused");
            assert!(!e.to_string().contains("blue"), "{e}");
            assert_eq!(text_of(&root), text);
            // The whole id still names one.
            let whole = "h.test/a?t=blue";
            // An id that is taken is refused, also the one written out in the file. No
            // removal is advised, as the one by the printed id was refused above.
            let mut taken = vec![whole];
            if other == literal {
                taken.push("h.test/a?...");
            }
            for id in taken {
                let twice = add_repo(&root, "https://127.0.0.1:1/x", &[], Some(id), root.dir());
                let e = twice.unwrap_err();
                assert_eq!(e.code(), "refused", "{e}");
                let said = e.to_string();
                assert!(
                    said.starts_with("repository h.test/a?... is configured already, from "),
                    "{said}"
                );
                assert!(!said.contains("blue") && !said.contains("remove"), "{said}");
            }
            assert_eq!(text_of(&root), text);
            remove_repo(&root, whole).unwrap();
            // The id that is gone is not printed cut: so it reads like the one that is left.
            let e = remove_repo(&root, whole).unwrap_err();
            assert_eq!(e.code(), "not_found", "{e}");
            assert_eq!(
                e.to_string(),
                "no repository has the id that was given in full (its query is not repeated \
                 here); exograph.toml has h.test/a?..."
            );
            let e = remove_repo(&root, "h.test/b").unwrap_err();
            assert_eq!(
                e.to_string(),
                "no such repository: h.test/b; exograph.toml has h.test/a?..."
            );
            assert_eq!(
                text_of(&root).trim_end(),
                format!("{BASE}{other}").trim_end()
            );
            remove_repo(&root, "h.test/a?...").unwrap();
        }
        let own = RepoConfig {
            id: "acme/pay?staging".into(),
            url: "https://h.test/acme/pay.git".into(),
            refs: vec!["HEAD".into()],
        };
        assert_eq!(shown_id(&own), own.id);
        let spaced = " https://h.test/a?t=blue ";
        let text = format!("{BASE}[[repo]]\nurl = \"{spaced}\"\n");
        let entry = Config::parse(&text).unwrap().repos.remove(0);
        assert_eq!(shown_id(&entry), "h.test/a?...");
        assert_eq!(shown_url(&entry.url), "https://h.test/a?...");
        // Only an http(s) URL is trimmed: a path may end in a space, and is printed whole.
        let text = format!("{BASE}[[repo]]\nurl = \"/srv/pay \"\nid = \"acme/pay\"\n");
        let entry = Config::parse(&text).unwrap().repos.remove(0);
        assert_eq!(shown_url(&entry.url), "/srv/pay ");
        assert_eq!(
            shown_url(" ssh://git:s3cret@h.test/a "),
            " ssh://git@h.test/a "
        );
        assert_eq!(shown_url(" HTTPS://t0ken@h.test/a "), "HTTPS://h.test/a");
    }

    /// Entries that are not `[[repo]]` tables, and a header inside a string: the file is
    /// left alone.
    #[test]
    fn a_file_that_cannot_be_changed_safely_is_left_as_it_is() {
        let inline = format!("{BASE}repo = [{{ url = \"/srv/a\" }}]\n");
        let quoted =
            "schema = 2\norganisation = \"\"\"\\\n[[repo]]\"\"\"\n[[repo]]\nurl = \"/srv/a\"\n";
        for text in [inline.as_str(), quoted] {
            let (_tmp, root) = root_with(text);
            let e = remove_repo(&root, "localhost/srv/a").unwrap_err();
            assert!(e.to_string().contains("by hand"), "{e}");
            assert_eq!(text_of(&root), text);
        }
        let (tmp, root) = root_with(&inline);
        let e = add_repo(&root, "http://127.0.0.1:1/a/b", &[], None, tmp.path()).unwrap_err();
        assert!(e.to_string().contains("by hand"), "{e}");
        assert_eq!(text_of(&root), inline);
    }

    #[cfg(unix)]
    #[test]
    fn a_linked_config_keeps_its_link_and_its_mode() {
        use std::os::unix::fs::PermissionsExt;
        let (tmp, root) = root_with(BASE);
        let real = tmp.path().join("dotfiles.toml");
        std::fs::rename(root.config_path(), &real).unwrap();
        std::fs::set_permissions(&real, std::fs::Permissions::from_mode(0o644)).unwrap();
        std::os::unix::fs::symlink(&real, root.config_path()).unwrap();
        add_repo(&root, "http://127.0.0.1:1/a/b", &[], None, tmp.path()).unwrap();
        let link = std::fs::symlink_metadata(root.config_path()).unwrap();
        assert!(link.file_type().is_symlink());
        let mode = std::fs::metadata(&real).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o644);
        assert!(std::fs::read_to_string(&real).unwrap().contains("[[repo]]"));
    }
}
