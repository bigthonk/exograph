//! A new root for `exograph init`, and the root every command uses when `--root` is not
//! given.
//!
//! `init` writes an `exograph.toml` with one person, an organisation of the same name
//! unless one is given, an agent owned by that person for each MCP client, and any
//! repositories named on the command line. The text is checked with [`Config::parse`]
//! before it is written, and an existing `exograph.toml` is never touched: from then on
//! the file is the owner's, as the rest of the crate assumes.

use std::ffi::OsString;
use std::io::Write;
use std::path::{Path, PathBuf};

use crate::error::{Error, Result};
use crate::store::config::{Config, is_agent_name, is_local_path};

/// The variable that names the default root.
pub const ROOT_ENV: &str = "EXOGRAPH_ROOT";

/// The default root's directory under the home directory, when [`ROOT_ENV`] is unset.
pub const DEFAULT_ROOT_DIR: &str = "exograph";

/// The root a command uses without `--root`: `$EXOGRAPH_ROOT` when it is set and not
/// empty, else `~/exograph`. `None` when neither can be found.
pub fn default_root() -> Option<PathBuf> {
    default_root_from(std::env::var_os(ROOT_ENV), std::env::home_dir())
}

fn default_root_from(env: Option<OsString>, home: Option<PathBuf>) -> Option<PathBuf> {
    match env {
        Some(dir) if !dir.is_empty() => Some(PathBuf::from(dir)),
        _ => home
            .filter(|h| !h.as_os_str().is_empty())
            .map(|h| h.join(DEFAULT_ROOT_DIR)),
    }
}

/// A name for the config from a login name: lowercase ASCII letters and digits, with any
/// run of other characters made one `-`, and no `-` at either end. `None` when nothing
/// is left. The result passes [`is_agent_name`].
pub fn name_from_login(login: &str) -> Option<String> {
    let mut name = String::with_capacity(login.len());
    for c in login.chars() {
        if c.is_ascii_alphanumeric() {
            name.push(c.to_ascii_lowercase());
        } else if !name.is_empty() && !name.ends_with('-') {
            name.push('-');
        }
    }
    while name.ends_with('-') {
        name.pop();
    }
    is_agent_name(&name).then_some(name)
}

/// The login name of whoever runs the command: `$USER`, else `$USERNAME`.
pub fn login_name() -> Option<String> {
    ["USER", "USERNAME"]
        .iter()
        .find_map(|key| std::env::var(key).ok().filter(|v| !v.is_empty()))
}

/// What a new root holds.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NewRoot {
    /// `organisation`.
    pub organisation: String,
    /// The one person, who owns every agent.
    pub person: String,
    /// One agent per MCP client, in this order.
    pub agents: Vec<String>,
    /// Clone URLs, or absolute paths of local repositories, in this order.
    pub repos: Vec<String>,
}

/// A TOML string, quoted and escaped.
pub(super) fn toml_string(s: &str) -> String {
    toml::Value::String(s.to_string()).to_string()
}

impl NewRoot {
    /// The text of the new root's `exograph.toml`, checked with [`Config::parse`].
    pub fn config_text(&self) -> Result<String> {
        let person = &self.person;
        let mut text = String::new();
        text.push_str(
            "# Written by `exograph init`. The file is yours to edit: docs/CONTRACT.md,\n\
             # section 7.1, has every key.\n\
             schema       = 2\n",
        );
        text.push_str(&format!(
            "organisation = {}\n\n",
            toml_string(&self.organisation)
        ));
        text.push_str(&format!(
            "# You. Your private notes are in vaults/person/{person}.\n[people.{person}]\n\n"
        ));
        if !self.agents.is_empty() {
            text.push_str(&format!(
                "# One agent per AI client, owned by you. A client connects as its agent\n\
                 # acting for you: --as agent:<name> --for person:{person}.\n"
            ));
            for agent in &self.agents {
                text.push_str(&format!(
                    "[agents.{agent}]\nowner = {}\n\n",
                    toml_string(&format!("person:{person}"))
                ));
            }
        }
        text.push_str(
            "# Code to index. `exograph repo add` adds a repository; a running server\n\
             # fetches it, or run `exograph sync`. Private repositories need the same\n\
             # ssh key or credential helper that `git clone` uses.\n",
        );
        if self.repos.is_empty() {
            text.push_str(
                "# [[repo]]\n# url  = \"https://github.com/BurntSushi/memchr.git\"\n# refs = [\"HEAD\"]\n",
            );
        }
        for url in &self.repos {
            text.push_str(&format!("[[repo]]\nurl = {}\n\n", toml_string(url)));
        }
        while text.ends_with("\n\n") {
            text.pop();
        }
        Config::parse(&text)?;
        Ok(text)
    }
}

/// A `--repo` value as the config should hold it. A URL is kept as given. A local path
/// is made absolute, since the config may be read from any directory, and must be a git
/// repository: a work tree with `.git`, or a bare repository.
pub fn repo_url(value: &str, cwd: &Path) -> Result<String> {
    let value = value.trim();
    if value.is_empty() {
        return Err(Error::invalid("repo", "a repository URL or path is empty"));
    }
    if !is_local_path(value) {
        return Ok(value.to_string());
    }
    let path = cwd.join(value);
    let path = std::fs::canonicalize(&path)
        .map_err(|e| Error::io(format!("repository {}", path.display()), e))?;
    if !(path.join(".git").exists() || path.join("HEAD").is_file()) {
        return Err(Error::invalid(
            "repo",
            format!("{} is not a git repository", path.display()),
        ));
    }
    path.to_str().map(str::to_string).ok_or_else(|| {
        Error::invalid(
            "repo",
            format!("{} is not valid UTF-8", path.to_string_lossy()),
        )
    })
}

/// Writes `text` as `<dir>/exograph.toml`, making `dir` if it is missing. Refused when
/// the file exists: an existing config is never replaced.
pub fn write_config(dir: &Path, text: &str) -> Result<()> {
    std::fs::create_dir_all(dir).map_err(|e| Error::io(format!("create {}", dir.display()), e))?;
    let path = dir.join("exograph.toml");
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
        .map_err(|e| {
            if e.kind() == std::io::ErrorKind::AlreadyExists {
                Error::refused(format!("{} exists already", path.display()))
            } else {
                Error::io(format!("create {}", path.display()), e)
            }
        })?;
    file.write_all(text.as_bytes())
        .and_then(|()| file.sync_all())
        .map_err(|e| Error::io(format!("write {}", path.display()), e))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_default_root_is_the_variable_then_the_home_directory() {
        let home = Some(PathBuf::from("/home/a"));
        assert_eq!(
            default_root_from(Some("/r".into()), home.clone()),
            Some(PathBuf::from("/r"))
        );
        assert_eq!(
            default_root_from(Some("".into()), home.clone()),
            Some(PathBuf::from("/home/a/exograph"))
        );
        assert_eq!(
            default_root_from(None, home),
            Some(PathBuf::from("/home/a/exograph"))
        );
        assert_eq!(default_root_from(None, Some(PathBuf::new())), None);
        assert_eq!(default_root_from(None, None), None);
    }

    #[test]
    fn a_login_name_becomes_a_config_name() {
        for (login, name) in [
            ("alice", Some("alice")),
            ("Alice.Smith", Some("alice-smith")),
            ("_svc__runner_", Some("svc-runner")),
            ("dan carroll", Some("dan-carroll")),
            ("josé", Some("jos")),
            ("1st", Some("1st")),
            ("---", None),
            ("", None),
            ("ü", None),
        ] {
            assert_eq!(name_from_login(login).as_deref(), name, "{login:?}");
        }
    }

    fn new_root(repos: &[&str]) -> NewRoot {
        NewRoot {
            organisation: "alice".into(),
            person: "alice".into(),
            agents: vec!["claude-code".into(), "cursor".into()],
            repos: repos.iter().map(|s| s.to_string()).collect(),
        }
    }

    #[test]
    fn the_config_text_parses_as_what_was_asked() {
        let text = new_root(&[]).config_text().unwrap();
        let config = Config::parse(&text).unwrap();
        assert_eq!(config.principal, "alice");
        assert_eq!(config.people.keys().collect::<Vec<_>>(), ["alice"]);
        assert_eq!(
            config.agents.keys().collect::<Vec<_>>(),
            ["claude-code", "cursor"]
        );
        for agent in config.agents.values() {
            assert_eq!(agent.owner.to_string(), "person:alice");
        }
        assert!(config.repos.is_empty());
        assert!(text.ends_with('\n') && !text.ends_with("\n\n"));

        let text = new_root(&["https://github.com/a/b.git", "/srv/git/\"odd\""])
            .config_text()
            .unwrap();
        let config = Config::parse(&text).unwrap();
        let urls: Vec<&str> = config.repos.iter().map(|r| r.url.as_str()).collect();
        assert_eq!(urls, ["https://github.com/a/b.git", "/srv/git/\"odd\""]);
    }

    #[test]
    fn a_config_that_would_not_parse_is_not_produced() {
        let mut clash = new_root(&[]);
        clash.person = "cursor".into();
        assert!(clash.config_text().is_err());
    }

    #[test]
    fn repo_values() {
        let dir = tempfile::tempdir().unwrap();
        let cwd = dir.path();
        assert_eq!(
            repo_url("git@github.com:a/b.git", cwd).unwrap(),
            "git@github.com:a/b.git"
        );
        assert!(repo_url(" ", cwd).is_err());
        assert!(repo_url("missing", cwd).is_err());
        std::fs::create_dir_all(cwd.join("plain")).unwrap();
        assert!(repo_url("plain", cwd).is_err());
        std::fs::create_dir_all(cwd.join("work/.git")).unwrap();
        let canon = std::fs::canonicalize(cwd.join("work")).unwrap();
        assert_eq!(
            repo_url("work", cwd).unwrap(),
            canon.to_str().unwrap().to_string()
        );
        assert_eq!(
            repo_url("./work/", cwd).unwrap(),
            canon.to_str().unwrap().to_string()
        );
    }

    #[test]
    fn an_existing_config_is_never_replaced() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("new/root");
        write_config(&root, "schema = 2\n").unwrap();
        let again = write_config(&root, "other\n").unwrap_err();
        assert_eq!(again.code(), "refused");
        assert_eq!(
            std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
            "schema = 2\n"
        );
    }
}
