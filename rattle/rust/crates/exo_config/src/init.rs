//! A new root for `exograph init`, and the root every command uses when `--root` is
//! not given: the reference's `src/store/init.rs`. The text of the new file is the
//! reference's, byte for byte.

use std::ffi::OsString;
use std::io::Write;
use std::path::{Path, PathBuf};

use exo_access::{Error, Result};

use crate::config::{Config, FILE_NAME, is_agent_name, is_local_path};

/// The variable that names the default root.
pub const ROOT_ENV: &str = "EXOGRAPH_ROOT";

/// The default root's directory under the home directory, when [`ROOT_ENV`] is unset.
pub const DEFAULT_ROOT_DIR: &str = "exograph";

/// The root a command uses without `--root`: `$EXOGRAPH_ROOT` when it is set and not
/// empty, else `~/exograph`. `None` when neither can be found.
pub fn default_root() -> Option<PathBuf> {
    default_root_from(std::env::var_os(ROOT_ENV), std::env::home_dir())
}

/// [`default_root`] with the variable and the home directory given.
pub fn default_root_from(env: Option<OsString>, home: Option<PathBuf>) -> Option<PathBuf> {
    if let Some(dir) = env {
        if !dir.is_empty() {
            return Some(PathBuf::from(dir));
        }
    }
    match home {
        Some(home) => {
            if home.as_os_str().is_empty() {
                None
            } else {
                Some(home.join(DEFAULT_ROOT_DIR))
            }
        }
        None => None,
    }
}

/// A name for the config from a login name: lowercase ASCII letters and digits, with
/// any run of other characters made one `-`, and no `-` at either end. `None` when
/// nothing is left. The result passes [`is_agent_name`].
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
    if is_agent_name(&name) { Some(name) } else { None }
}

/// The login name of whoever runs the command: `$USER`, else `$USERNAME`.
pub fn login_name() -> Option<String> {
    for key in ["USER", "USERNAME"] {
        if let Ok(value) = std::env::var(key) {
            if !value.is_empty() {
                return Some(value);
            }
        }
    }
    None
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

#[derive(Clone, Copy, PartialEq, Eq)]
enum Quote {
    Basic,
    Literal,
    MlBasic,
    MlLiteral,
}

fn is_bare_key_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-' || b == b'_'
}

/// A TOML string, quoted and escaped as `toml` 1.2 writes a string value: in plain
/// double quotes when nothing needs an escape, else in the form that needs fewest.
pub fn toml_string(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut subset = true;
    for b in bytes {
        if !(is_bare_key_byte(*b) || matches!(*b, b'.' | b'/' | b' ' | b':')) {
            subset = false;
        }
    }
    if subset {
        return format!("\"{s}\"");
    }
    let mut max_single: u8 = 0;
    let mut max_double: u8 = 0;
    let mut run_single: u8 = 0;
    let mut run_double: u8 = 0;
    let mut escape_codes = false;
    let mut escape = false;
    let mut newline = false;
    for b in bytes {
        if *b == b'\'' {
            run_single = run_single.saturating_add(1);
            if run_single > max_single {
                max_single = run_single;
            }
        } else {
            run_single = 0;
        }
        if *b == b'"' {
            run_double = run_double.saturating_add(1);
            if run_double > max_double {
                max_double = run_double;
            }
        } else {
            run_double = 0;
        }
        match *b {
            b'\\' => escape = true,
            b'\t' => {}
            b'\n' => newline = true,
            c => {
                if c <= 0x1f || c == 0x7f {
                    escape_codes = true;
                }
            }
        }
    }
    let quote = if !(escape_codes || escape || max_double > 0 || newline) {
        Quote::Basic
    } else if !(escape_codes || max_single > 0 || newline) {
        Quote::Literal
    } else if !(escape_codes || escape || max_double > 2) {
        Quote::MlBasic
    } else if !(escape_codes || max_single > 2) {
        Quote::MlLiteral
    } else if newline {
        Quote::MlBasic
    } else {
        Quote::Basic
    };
    let (delimiter, escaped, multi_line) = match quote {
        Quote::Basic => ("\"", true, false),
        Quote::Literal => ("'", false, false),
        Quote::MlBasic => ("\"\"\"", true, true),
        Quote::MlLiteral => ("'''", false, true),
    };
    let mut out = String::with_capacity(s.len() + 8);
    out.push_str(delimiter);
    if newline && multi_line {
        out.push('\n');
    }
    if !escaped {
        out.push_str(s);
        out.push_str(delimiter);
        return out;
    }
    let allowed_quotes: u32 = if multi_line { 2 } else { 0 };
    let mut quotes: u32 = 0;
    for c in s.chars() {
        if c == '"' {
            quotes += 1;
            if quotes > allowed_quotes {
                out.push_str("\\\"");
                quotes = 0;
            } else {
                out.push('"');
            }
            continue;
        }
        quotes = 0;
        match c {
            '\u{8}' => out.push_str("\\b"),
            '\t' => out.push_str("\\t"),
            '\n' => {
                if multi_line {
                    out.push('\n');
                } else {
                    out.push_str("\\n");
                }
            }
            '\u{c}' => out.push_str("\\f"),
            '\r' => out.push_str("\\r"),
            '\\' => out.push_str("\\\\"),
            _ => {
                let code = u32::from(c);
                if code <= 0x1f || code == 0x7f {
                    out.push_str(&format!("\\u{code:04X}"));
                } else {
                    out.push(c);
                }
            }
        }
    }
    out.push_str(delimiter);
    out
}

impl NewRoot {
    /// The text of the new root's `exograph.toml`, checked with [`Config::parse`].
    pub fn config_text(&self) -> Result<String> {
        let person = &self.person;
        let mut text = String::new();
        text.push_str(
            "# Written by `exograph init`. The file is yours to edit: docs/CONTRACT.md,\n# section 7.1, has every key.\nschema       = 2\n",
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
                "# One agent per AI client, owned by you. A client connects as its agent\n# acting for you: --as agent:<name> --for person:{person}.\n"
            ));
            for agent in &self.agents {
                text.push_str(&format!(
                    "[agents.{agent}]\nowner = {}\n\n",
                    toml_string(&format!("person:{person}"))
                ));
            }
        }
        text.push_str(
            "# Code to index. Add a [[repo]] table for each repository; a running server\n# fetches them, or run `exograph sync`. Private repositories need the same\n# ssh key or credential helper that `git clone` uses.\n",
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
/// is made absolute, since the config may be read from any directory, and must be a
/// git repository: a work tree with `.git`, or a bare repository.
pub fn repo_url(value: &str, cwd: &Path) -> Result<String> {
    let value = value.trim();
    if value.is_empty() {
        return Err(Error::invalid(
            "repo",
            "a repository URL or path is empty".to_string(),
        ));
    }
    if !is_local_path(value) {
        return Ok(value.to_string());
    }
    let path = cwd.join(value);
    let path = match std::fs::canonicalize(&path) {
        Ok(path) => path,
        Err(e) => return Err(Error::io(format!("repository {}", path.display()), e)),
    };
    if !(path.join(".git").exists() || path.join("HEAD").is_file()) {
        return Err(Error::invalid(
            "repo",
            format!("{} is not a git repository", path.display()),
        ));
    }
    match path.to_str() {
        Some(text) => Ok(text.to_string()),
        None => Err(Error::invalid(
            "repo",
            format!("{} is not valid UTF-8", path.to_string_lossy()),
        )),
    }
}

/// Writes `text` as `<dir>/exograph.toml`, making `dir` if it is missing. Refused when
/// the file exists: an existing config is never replaced.
pub fn write_config(dir: &Path, text: &str) -> Result<()> {
    if let Err(e) = std::fs::create_dir_all(dir) {
        return Err(Error::io(format!("create {}", dir.display()), e));
    }
    let path = dir.join(FILE_NAME);
    let mut file = match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
    {
        Ok(file) => file,
        Err(e) => {
            if e.kind() == std::io::ErrorKind::AlreadyExists {
                return Err(Error::refused(format!(
                    "{} exists already",
                    path.display()
                )));
            }
            return Err(Error::io(format!("create {}", path.display()), e));
        }
    };
    if let Err(e) = file.write_all(text.as_bytes()) {
        return Err(Error::io(format!("write {}", path.display()), e));
    }
    match file.sync_all() {
        Ok(()) => Ok(()),
        Err(e) => Err(Error::io(format!("write {}", path.display()), e)),
    }
}
