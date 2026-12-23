//! `exograph.toml` (contract sections 1 and 7.1) and the repository id rule (contract
//! section 0).
//!
//! The file is written by the owner. Exograph only reads it, but for the commands that
//! add and remove a `[[repo]]` table (`edit.rs`). One schema is read:
//! schema 2, an organisation of people, agents and teams with a vault per scope.
//! Schema 1, one data owner (`principal`) with one vault, was withdrawn before the
//! first release, and [`Config::parse`] refuses a file that declares it.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use serde::Deserialize;

use crate::access::{Identity, IdentityKind, VaultKind};
use crate::error::{Error, Result};
use crate::mcp::types::AuthorKind;

/// The index schema version this binary reads and writes: the `v1` in index file names.
/// It is not the config's `schema`, which is 2.
pub const SCHEMA_VERSION: u32 = 1;

/// What a file with `schema = 1` is answered: the schema was withdrawn before the first
/// release, and the decision note says how to convert a root.
const SCHEMA_1_WITHDRAWN: &str = "schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root";

/// Default of `[index] max_text_bytes`.
pub const DEFAULT_MAX_TEXT_BYTES: u64 = 2_097_152;

/// Default of `[fetch] poll_seconds`.
pub const DEFAULT_POLL_SECONDS: u64 = 90;

/// Default of `[hosted] commit_seconds` (contract 7.7).
pub const DEFAULT_COMMIT_SECONDS: u64 = 30;

/// Where a root keeps its vaults, relative to the root (contract 7.2).
pub const VAULTS_DIR: &str = "vaults";

/// A parsed and validated `exograph.toml`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    /// `organisation`, the accountable organisation for this root. Implicit authors
    /// (contract 5.1) are hashed under this name.
    pub principal: String,
    /// Larger files are not text-indexed.
    pub max_text_bytes: u64,
    pub poll_seconds: u64,
    /// `[hosted] commit_seconds`: in hosted mode, how long writes wait at most before
    /// the server commits them to their vault's git (contract 7.7).
    pub commit_seconds: u64,
    /// In file order. Ids are unique.
    pub repos: Vec<RepoConfig>,
    /// One entry per person.
    pub people: BTreeMap<String, PersonConfig>,
    /// One entry per agent name that may write.
    pub agents: BTreeMap<String, AgentConfig>,
    /// Kind of each name that appears in stamps without an id.
    pub legacy: BTreeMap<String, AuthorKind>,
}

/// One `[[repo]]` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RepoConfig {
    /// The repository id: the `id` key if given, else derived from `url`.
    pub id: String,
    /// The clone URL as written.
    pub url: String,
    /// Tracked refs as written, in order; never empty. `"HEAD"` is the remote's default
    /// branch. The first one is the repository's default ref for every tool.
    pub refs: Vec<String>,
}

/// One `[people.<name>]` table.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PersonConfig {
    /// The teams the person is in, as written.
    pub teams: Vec<String>,
}

/// One `[agents.<name>]` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AgentConfig {
    /// `human` or `ai`; `ai` when the key is absent.
    pub kind: AuthorKind,
    /// The person or team that answers for the agent, as written. A person who is not
    /// under `[people]` has left; see [`crate::access::owner_of`] for who owns the
    /// agent then.
    pub owner: Identity,
    /// The teams the agent is in when it acts as itself, as written.
    pub teams: Vec<String>,
    /// The vault kinds it may reach when it acts for someone else. All four by default.
    pub ceiling: BTreeSet<VaultKind>,
    /// Pinning a field marks it `configured` in the author record.
    pub model: Option<String>,
    pub harness: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawConfig {
    schema: u32,
    /// A key of the withdrawn schema 1. It is still recognised, so that a file that
    /// keeps it under `schema = 2` is told what replaces it.
    principal: Option<String>,
    organisation: Option<String>,
    /// A table of the withdrawn schema 1, recognised for the same reason, whatever it
    /// holds.
    vault: Option<toml::Value>,
    #[serde(default)]
    index: RawIndex,
    #[serde(default)]
    fetch: RawFetch,
    hosted: Option<RawHosted>,
    #[serde(default)]
    repo: Vec<RawRepo>,
    people: Option<BTreeMap<String, RawPerson>>,
    #[serde(default)]
    agents: BTreeMap<String, RawAgent>,
    #[serde(default)]
    legacy: BTreeMap<String, String>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct RawIndex {
    max_text_bytes: Option<u64>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct RawFetch {
    poll_seconds: Option<u64>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct RawHosted {
    commit_seconds: Option<u64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RawRepo {
    url: String,
    refs: Option<Vec<String>>,
    id: Option<String>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct RawPerson {
    #[serde(default)]
    teams: Vec<String>,
}

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct RawAgent {
    kind: Option<String>,
    owner: Option<String>,
    teams: Option<Vec<String>>,
    ceiling: Option<Vec<String>>,
    model: Option<String>,
    harness: Option<String>,
}

/// The answer to a file whose `schema` is not 2: schema 1 was withdrawn, and any other
/// is one this binary does not know.
fn other_schema(schema: i64) -> Error {
    if schema == 1 {
        Error::config(SCHEMA_1_WITHDRAWN)
    } else {
        Error::config(format!(
            "schema = {schema} is not supported; this binary reads schema = 2"
        ))
    }
}

fn single_line(key: &str, value: Option<String>) -> Result<String> {
    match value {
        Some(v) if !v.trim().is_empty() && !v.contains('\n') => Ok(v),
        _ => Err(Error::config(format!(
            "{key} must be a non-empty single line"
        ))),
    }
}

/// A list of team names: each a name, none twice.
fn team_list(table: &str, teams: &[String]) -> Result<()> {
    for (i, team) in teams.iter().enumerate() {
        if !is_agent_name(team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is not a name: a lowercase letter or digit, then letters, digits or '-'"
            )));
        }
        if teams[..i].contains(team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is listed twice"
            )));
        }
    }
    Ok(())
}

impl Config {
    /// Reads and validates `<root>/exograph.toml`.
    pub fn load(root_dir: &Path) -> Result<Config> {
        Config::parse(&Config::read(root_dir)?)
    }

    /// The text of `<root>/exograph.toml`.
    pub(crate) fn read(root_dir: &Path) -> Result<String> {
        let path = root_dir.join("exograph.toml");
        let failed = |e| Error::io(format!("read {}", path.display()), e);
        let mut options = std::fs::OpenOptions::new();
        options.read(true);
        // Opening a named pipe would otherwise wait for a writer, and with it every session
        // of a server that reads the file again.
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::custom_flags(&mut options, libc::O_NONBLOCK);
        let mut file = options.open(&path).map_err(failed)?;
        if !file.metadata().map_err(failed)?.is_file() {
            return Err(failed(std::io::Error::other("it is not a regular file")));
        }
        let mut text = String::new();
        std::io::Read::read_to_string(&mut file, &mut text).map_err(failed)?;
        Ok(text)
    }

    /// Parses and validates the text of an `exograph.toml`. Unknown keys are errors, so
    /// a misspelt setting is never ignored silently.
    ///
    /// A file of another schema is answered about its schema, whatever else it holds,
    /// and never about a key that only this schema lacks.
    pub fn parse(text: &str) -> Result<Config> {
        let raw: RawConfig = match toml::from_str(text) {
            Ok(raw) => raw,
            Err(e) => {
                // The tables did not parse as schema 2. When the file says it is of
                // another schema, that is the reason to give.
                let declared = toml::from_str::<toml::Table>(text)
                    .ok()
                    .and_then(|file| file.get("schema").and_then(toml::Value::as_integer));
                return Err(match declared {
                    Some(schema) if schema != 2 => other_schema(schema),
                    _ => Error::config(format!("exograph.toml: {e}")),
                });
            }
        };
        if raw.schema != 2 {
            return Err(other_schema(i64::from(raw.schema)));
        }
        let not_in = |key: &str, why: &str| {
            Err(Error::config(format!(
                "{key} is not a key of schema = 2: {why}"
            )))
        };
        // A file converted by half: the header says 2 and a schema-1 key is still there.
        if raw.principal.is_some() {
            return not_in("principal", "organisation replaces it");
        }
        if raw.vault.is_some() {
            return not_in("[vault]", "vaults live under vaults/ (contract 7.2)");
        }
        let principal = single_line("organisation", raw.organisation)?;

        let mut repos: Vec<RepoConfig> = Vec::with_capacity(raw.repo.len());
        for (i, r) in raw.repo.into_iter().enumerate() {
            // What a message calls it. An id made from the URL is not shown: it holds what
            // the URL has after its host, which may be a secret, and `status` and logs show
            // these messages. Nor is one that is unusable, which may be the URL itself.
            let what = match &r.id {
                Some(id) if unusable_id(id).is_none() => format!("repository {id:?}"),
                _ => format!("[[repo]] table {} of the file", i + 1),
            };
            let bad = |why: &str| Error::config(format!("{what}: {why}"));
            let id = match r.id {
                Some(id) => match unusable_id(&id) {
                    None => id,
                    Some(why) => return Err(bad(&format!("its id is not usable: {why}"))),
                },
                None => {
                    let id = repo_id_from_url(&r.url).map_err(|e| match e {
                        Error::Config(why) => bad(&why),
                        e => e,
                    })?;
                    if let Some(why) = unusable_id(&id) {
                        return Err(bad(&format!(
                            "the id made from its url is not usable: {why}"
                        )));
                    }
                    id
                }
            };
            if repos.iter().any(|other| other.id == id) {
                return Err(bad("its id is configured twice"));
            }
            let refs = r.refs.unwrap_or_else(|| vec!["HEAD".to_string()]);
            if refs.is_empty() || refs.iter().any(|name| name.trim().is_empty()) {
                return Err(bad("refs must name at least one ref"));
            }
            for (i, name) in refs.iter().enumerate() {
                if refs[..i].contains(name) {
                    return Err(bad(&format!("ref {name:?} is listed twice")));
                }
            }
            repos.push(RepoConfig {
                id,
                url: r.url,
                refs,
            });
        }

        let mut people = BTreeMap::new();
        for (name, p) in raw.people.unwrap_or_default() {
            if !is_agent_name(&name) {
                return Err(Error::config(format!(
                    "[people.{name}]: a name is a lowercase letter or digit, then letters, digits or '-'"
                )));
            }
            team_list(&format!("[people.{name}]"), &p.teams)?;
            people.insert(name, PersonConfig { teams: p.teams });
        }

        let mut agents = BTreeMap::new();
        for (name, a) in raw.agents {
            let table = format!("[agents.{name}]");
            if !is_agent_name(&name) {
                return Err(Error::config(format!(
                    "{table}: a name is a lowercase letter or digit, then letters, digits or '-'"
                )));
            }
            // An agent is never `mixed`: a person working through an agent is the chain
            // `person:<name> > agent:<name>` (contract 7.1). Records that carry the
            // kind are read as they are.
            let kind = match a.kind.as_deref() {
                None => AuthorKind::Ai,
                Some(k) => match AuthorKind::parse(k) {
                    Some(AuthorKind::Mixed) => {
                        return Err(Error::config(format!(
                            "{table}: kind must be human or ai; a person working through this agent is the chain person:<name> > agent:{name}, not a kind"
                        )));
                    }
                    Some(AuthorKind::Unknown) | None => {
                        return Err(Error::config(format!(
                            "{table}: kind must be human or ai, not {k:?}"
                        )));
                    }
                    Some(kind) => kind,
                },
            };
            for (key, value) in [("model", &a.model), ("harness", &a.harness)] {
                if value
                    .as_deref()
                    .is_some_and(|v| v.is_empty() || v.contains('\n'))
                {
                    return Err(Error::config(format!(
                        "{table}: {key} must be a non-empty single line"
                    )));
                }
            }
            let Some(owner) = a.owner else {
                return Err(Error::config(format!(
                    "{table}: owner is required: a person or a team, such as owner = \"person:alice\""
                )));
            };
            let owner = Identity::parse(&owner)
                .map_err(|e| Error::config(format!("{table}: owner: {e}")))?;
            if owner.is_agent() {
                return Err(Error::config(format!(
                    "{table}: owner {owner} is an agent; an owner is a person or a team"
                )));
            }
            let teams = a.teams.unwrap_or_default();
            team_list(&table, &teams)?;
            let ceiling = match a.ceiling {
                None => VaultKind::ALL.into_iter().collect(),
                Some(list) => {
                    let mut set = BTreeSet::new();
                    for value in list {
                        let kind = VaultKind::parse(&value).ok_or_else(|| {
                            Error::config(format!(
                                "{table}: ceiling holds {value:?}; the vault kinds are org, team, person and agent"
                            ))
                        })?;
                        if !set.insert(kind) {
                            return Err(Error::config(format!(
                                "{table}: ceiling lists {value:?} twice"
                            )));
                        }
                    }
                    set
                }
            };
            agents.insert(
                name,
                AgentConfig {
                    kind,
                    owner,
                    teams,
                    ceiling,
                    model: a.model,
                    harness: a.harness,
                },
            );
        }

        let mut legacy = BTreeMap::new();
        for (name, kind) in raw.legacy {
            let kind = AuthorKind::parse(&kind).ok_or_else(|| {
                Error::config(format!(
                    "[legacy] {name}: kind must be human, ai, mixed or unknown, not {kind:?}"
                ))
            })?;
            legacy.insert(name, kind);
        }

        let commit_seconds = raw
            .hosted
            .as_ref()
            .and_then(|h| h.commit_seconds)
            .unwrap_or(DEFAULT_COMMIT_SECONDS);
        if commit_seconds == 0 {
            return Err(Error::config("[hosted] commit_seconds must be at least 1"));
        }
        let config = Config {
            principal,
            max_text_bytes: raw.index.max_text_bytes.unwrap_or(DEFAULT_MAX_TEXT_BYTES),
            poll_seconds: raw.fetch.poll_seconds.unwrap_or(DEFAULT_POLL_SECONDS),
            commit_seconds,
            repos,
            people,
            agents,
            legacy,
        };
        config.check_identities()?;
        Ok(config)
    }

    /// The rules that span tables (contract 7.1): names are unique across
    /// people, agents and teams, and an owner names a person or a team that exists. A
    /// person owner who is not under `[people]` has left; that is not an error.
    fn check_identities(&self) -> Result<()> {
        for name in self.people.keys() {
            if self.agents.contains_key(name) {
                return Err(Error::config(format!(
                    "{name} is both a person and an agent; names are unique across people, agents and teams"
                )));
            }
        }
        let teams = self.teams();
        for team in teams.keys() {
            let clash = if self.people.contains_key(team) {
                Some("a person")
            } else if self.agents.contains_key(team) {
                Some("an agent")
            } else {
                None
            };
            if let Some(what) = clash {
                return Err(Error::config(format!(
                    "{team} is both a team and {what}; names are unique across people, agents and teams"
                )));
            }
        }
        // A name is a directory name (`vaults/person/<name>`), and a file system that
        // folds case (the default on macOS and Windows) would give two names that
        // differ only in case one directory: one identity would read and write the
        // other's vault (finding A2). Names are ASCII (contract 4.2), so folding case
        // is all the normalising there is to do.
        let mut folded: BTreeMap<String, String> = BTreeMap::new();
        let all = (self.people.keys().map(|n| format!("person:{n}")))
            .chain(self.agents.keys().map(|n| format!("agent:{n}")))
            .chain(teams.keys().map(|n| format!("team:{n}")));
        for identity in all {
            let name = identity.split_once(':').map_or("", |(_, n)| n);
            let key: String = name.chars().flat_map(char::to_lowercase).collect();
            if let Some(first) = folded.insert(key, identity.clone()) {
                return Err(Error::config(format!(
                    "{first} and {identity} differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
                )));
            }
        }
        for (name, agent) in &self.agents {
            let owner = &agent.owner;
            match owner.kind() {
                IdentityKind::Team if !teams.contains_key(owner.name()) => {
                    return Err(Error::config(format!(
                        "[agents.{name}]: owner {owner} is a team that no person or agent names"
                    )));
                }
                IdentityKind::Person
                    if self.agents.contains_key(owner.name())
                        || teams.contains_key(owner.name()) =>
                {
                    return Err(Error::config(format!(
                        "[agents.{name}]: owner {owner} is not a person; {} is an agent or a team",
                        owner.name()
                    )));
                }
                _ => {}
            }
        }
        Ok(())
    }

    /// Every team and its members, people then agents, each in name order. A team
    /// exists when a person or an agent names it.
    pub fn teams(&self) -> BTreeMap<String, Vec<Identity>> {
        let mut teams: BTreeMap<String, Vec<Identity>> = BTreeMap::new();
        for (name, person) in &self.people {
            for team in &person.teams {
                teams
                    .entry(team.clone())
                    .or_default()
                    .push(Identity::unchecked(IdentityKind::Person, name));
            }
        }
        for (name, agent) in &self.agents {
            for team in &agent.teams {
                teams
                    .entry(team.clone())
                    .or_default()
                    .push(Identity::unchecked(IdentityKind::Agent, name));
            }
        }
        teams
    }

    /// The teams `identity` is in, as configured: a person's `[people]` teams, an
    /// agent's `teams`. Empty for a team or an identity the config does not hold.
    pub fn teams_of(&self, identity: &Identity) -> &[String] {
        match identity.kind() {
            IdentityKind::Person => self
                .people
                .get(identity.name())
                .map_or(&[], |p| p.teams.as_slice()),
            IdentityKind::Agent => self
                .agents
                .get(identity.name())
                .map_or(&[], |a| a.teams.as_slice()),
            IdentityKind::Team => &[],
        }
    }

    /// True when `identity` is a member of `team`.
    pub fn is_member(&self, team: &str, identity: &Identity) -> bool {
        self.teams_of(identity).iter().any(|t| t == team)
    }

    /// The `[[repo]]` entry with this id.
    pub fn repo(&self, id: &str) -> Option<&RepoConfig> {
        self.repos.iter().find(|r| r.id == id)
    }
}

impl RepoConfig {
    /// The URL to hand to system git. A relative local path is taken relative to the
    /// root directory; everything else is returned as written.
    pub fn clone_url(&self, root_dir: &Path) -> String {
        if is_local_path(&self.url) && Path::new(&self.url).is_relative() {
            root_dir.join(&self.url).to_string_lossy().into_owned()
        } else {
            self.url.clone()
        }
    }
}

/// The `name` rule of contract 4.2: a lowercase letter or digit, then letters, digits or
/// `-`.
pub fn is_agent_name(name: &str) -> bool {
    let mut chars = name.chars();
    match chars.next() {
        Some(c) if c.is_ascii_lowercase() || c.is_ascii_digit() => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_alphanumeric() || c == '-')
}

pub(crate) fn is_local_path(url: &str) -> bool {
    if url.contains("://") {
        return false;
    }
    // git's rule for the scp-like form: a colon before any slash.
    match (url.find(':'), url.find('/')) {
        (Some(colon), Some(slash)) => colon > slash,
        (Some(_), None) => false,
        (None, _) => true,
    }
}

/// The repository id of a clone URL: its host and path, without credentials, port, a
/// trailing `.git` or a trailing slash. The host is lowercased; the path is kept.
///
/// | URL | Id |
/// |---|---|
/// | `git@github.com:acme/payments.git` | `github.com/acme/payments` |
/// | `ssh://git@github.com:22/acme/payments.git` | `github.com/acme/payments` |
/// | `https://github.com/acme/payments` | `github.com/acme/payments` |
/// | `file:///srv/git/payments.git`, `/srv/git/payments.git` | `localhost/srv/git/payments` |
///
/// A local path has no host, so it gets `localhost`; give such a repository an `id` in
/// the config to keep ids the same on every machine.
pub fn repo_id_from_url(url: &str) -> Result<String> {
    // The URL is not quoted: it may hold a password, and `status` and logs show this.
    let bad =
        |why: &str| Error::config(format!("cannot derive a repository id from its url: {why}"));
    let url_trimmed = url.trim();
    if url_trimmed.is_empty() {
        return Err(bad("the url is empty"));
    }
    let (host, path) = if let Some(rest) = url_trimmed.strip_prefix("file://") {
        // file://[host]/path: the host part is empty or "localhost".
        let path = rest.strip_prefix("localhost").unwrap_or(rest);
        ("localhost".to_string(), path.to_string())
    } else if let Some((_scheme, rest)) = url_trimmed.split_once("://") {
        let (authority, path) = rest.split_once('/').unwrap_or((rest, ""));
        let host_port = authority.rsplit_once('@').map_or(authority, |(_, h)| h);
        let host = if let Some(v6) = host_port.strip_prefix('[') {
            v6.split_once(']').map_or(v6, |(h, _)| h)
        } else {
            host_port.split_once(':').map_or(host_port, |(h, _)| h)
        };
        (host.to_ascii_lowercase(), path.to_string())
    } else if is_local_path(url_trimmed) {
        ("localhost".to_string(), url_trimmed.to_string())
    } else {
        // scp-like: [user@]host:path
        let (authority, path) = url_trimmed.split_once(':').unwrap_or((url_trimmed, ""));
        let host = authority.rsplit_once('@').map_or(authority, |(_, h)| h);
        (host.to_ascii_lowercase(), path.to_string())
    };
    if host.is_empty() {
        return Err(bad("it has no host"));
    }
    let segments: Vec<&str> = path
        .split('/')
        .filter(|s| !s.is_empty() && *s != "." && *s != "..")
        .collect();
    let mut joined = segments.join("/");
    if let Some(stripped) = joined.strip_suffix(".git") {
        joined = stripped.to_string();
    }
    if joined.is_empty() {
        return Err(bad("it has no path"));
    }
    Ok(format!("{host}/{joined}"))
}

/// A repository id names a directory under `mirrors/` and a file under `index/shards/`,
/// so it must be a clean relative path: `/`-separated, no empty, `.` or `..` segment, no
/// backslash, no control character, and no leading `-` in a segment.
pub fn validate_repo_id(id: &str) -> Result<()> {
    match unusable_id(id) {
        None => Ok(()),
        Some(why) => Err(Error::config(format!(
            "repository id {id:?} is not usable: {why}"
        ))),
    }
}

/// Why `id` cannot be a repository id, without quoting it.
fn unusable_id(id: &str) -> Option<&'static str> {
    if id.is_empty() {
        return Some("it is empty");
    }
    if id.chars().any(|c| c.is_control() || c == '\\') {
        return Some("it holds a control character or a backslash");
    }
    for seg in id.split('/') {
        if seg.is_empty() || seg == "." || seg == ".." {
            return Some("it has an empty, '.' or '..' segment");
        }
        if seg.starts_with('-') {
            return Some("a segment starts with '-'");
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The example in contract section 1, with its comments removed: a schema-1 file.
    const CONTRACT_EXAMPLE: &str = r#"
schema    = 1
principal = "alex"

[vault]
path = "vault"

[index]
max_text_bytes = 2097152

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"
refs = ["HEAD"]

[agents.claude-code]
kind    = "ai"

[legacy]
claude = "ai"
alex   = "human"
"#;

    /// Schema 1 was withdrawn before the first release. A file that declares it gets
    /// one message, which names the schema this binary reads and the note that says
    /// how to convert a root, whatever else the file holds.
    #[test]
    fn schema_1_is_refused_and_says_what_to_do() {
        let withdrawn = "config: schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root";
        let e = Config::parse(CONTRACT_EXAMPLE).unwrap_err();
        assert!(matches!(e, Error::Config(_)));
        assert_eq!(e.to_string(), withdrawn);
        for text in [
            "schema = 1\n",
            "schema = 1\nprincipal = \"alex\"\n",
            // With the principal as an agent and an agent of kind mixed, as schema 1 had.
            "schema = 1\nprincipal = \"alex\"\n[agents.alex]\nkind = \"human\"\n[agents.pair]\nkind = \"mixed\"\n",
            // With the keys of schema 2, and with a key of neither schema.
            "schema = 1\norganisation = \"alex\"\n[people.alex]\n[hosted]\ncommit_seconds = 5\n",
            "schema = 1\nprincipal = \"alex\"\ncolour = \"red\"\n",
        ] {
            assert_eq!(
                Config::parse(text).unwrap_err().to_string(),
                withdrawn,
                "{text}"
            );
        }

        // Any other schema is one this binary does not know.
        let unknown = "config: schema = 3 is not supported; this binary reads schema = 2";
        for text in [
            "schema = 3\norganisation = \"o\"\n".to_string(),
            CONTRACT_EXAMPLE.replace("schema    = 1", "schema = 3"),
            "schema = 3\ncolour = \"red\"\n".to_string(),
        ] {
            assert_eq!(
                Config::parse(&text).unwrap_err().to_string(),
                unknown,
                "{text}"
            );
        }
        assert_eq!(
            Config::parse("schema = 0\n").unwrap_err().to_string(),
            "config: schema = 0 is not supported; this binary reads schema = 2"
        );
    }

    /// A file converted by half says `schema = 2` and still holds a key of schema 1.
    /// Each such key gets its own message, which says what replaces it.
    #[test]
    fn a_half_converted_file_is_told_what_replaces_each_schema_1_key() {
        let header = CONTRACT_EXAMPLE.replace("schema    = 1", "schema = 2");
        assert_ne!(header, CONTRACT_EXAMPLE);
        assert_eq!(
            Config::parse(&header).unwrap_err().to_string(),
            "config: principal is not a key of schema = 2: organisation replaces it"
        );
        let organisation = header.replace("principal = \"alex\"", "organisation = \"alex\"");
        assert_ne!(organisation, header);
        assert_eq!(
            Config::parse(&organisation).unwrap_err().to_string(),
            "config: [vault] is not a key of schema = 2: vaults live under vaults/ (contract 7.2)"
        );
        // The table is recognised whatever it holds.
        assert_eq!(
            Config::parse("schema = 2\norganisation = \"alex\"\n[vault]\n")
                .unwrap_err()
                .to_string(),
            "config: [vault] is not a key of schema = 2: vaults live under vaults/ (contract 7.2)"
        );
        // With both gone, the file is read as schema 2, whose agents name an owner.
        let no_vault = organisation.replace("[vault]\npath = \"vault\"\n", "");
        assert_ne!(no_vault, organisation);
        assert_eq!(
            Config::parse(&no_vault).unwrap_err().to_string(),
            "config: [agents.claude-code]: owner is required: a person or a team, such as owner = \"person:alice\""
        );
        let converted = no_vault.replace(
            "[agents.claude-code]\n",
            "[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n",
        );
        assert_eq!(
            Config::parse(&converted).unwrap(),
            Config::parse(SECTION_1_TABLES).unwrap()
        );
    }

    /// The example in contract 7.1, with its comments removed.
    const SCHEMA_2_EXAMPLE: &str = r#"
schema       = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.juno]
kind  = "ai"
owner = "team:platform"
teams = ["platform"]

[agents.alice-assistant]
kind  = "ai"
owner = "person:alice"
"#;

    #[test]
    fn parses_the_schema_2_example() {
        let c = Config::parse(SCHEMA_2_EXAMPLE).unwrap();
        assert_eq!(c.principal, "larkspur", "the organisation");
        assert_eq!(c.people.keys().collect::<Vec<_>>(), ["alice", "bob"]);
        assert_eq!(c.people["alice"].teams, ["platform"]);
        assert!(c.people["bob"].teams.is_empty());
        let juno = &c.agents["juno"];
        assert_eq!(juno.owner.to_string(), "team:platform");
        assert_eq!(juno.teams, ["platform"]);
        assert_eq!(juno.ceiling.len(), 4, "all four vault kinds by default");
        assert_eq!(
            c.agents["alice-assistant"].owner.to_string(),
            "person:alice"
        );
        let teams = c.teams();
        assert_eq!(
            teams["platform"]
                .iter()
                .map(Identity::to_string)
                .collect::<Vec<_>>(),
            ["person:alice", "agent:juno"]
        );
        let alice = Identity::person("alice").unwrap();
        assert!(c.is_member("platform", &alice));
        assert!(!c.is_member("platform", &Identity::person("bob").unwrap()));
        assert_eq!(c.teams_of(&Identity::agent("juno").unwrap()), ["platform"]);

        let narrow = Config::parse(&format!(
            "{SCHEMA_2_EXAMPLE}[agents.narrow]\nowner = \"team:platform\"\nceiling = [\"org\", \"team\"]\n"
        ))
        .unwrap();
        assert_eq!(
            narrow.agents["narrow"].ceiling,
            [VaultKind::Org, VaultKind::Team].into_iter().collect()
        );
        // An owner who left (no [people] table) is not an error: contract 7.1 passes
        // the agent to its first team, or suspends it (crate::access::owner_of).
        let left = Config::parse(&format!(
            "{SCHEMA_2_EXAMPLE}[agents.old]\nowner = \"person:carol\"\n"
        ))
        .unwrap();
        assert_eq!(left.agents["old"].owner.to_string(), "person:carol");
    }

    /// `[legacy]` is read the same in schema 2 (contract section 1): the kind of each
    /// name that appears in stamps without an id, `mixed` and `unknown` included, though
    /// no agent of schema 2 may be `mixed`.
    #[test]
    fn a_schema_2_config_keeps_its_legacy_table() {
        let c = Config::parse(&format!(
            "{SCHEMA_2_EXAMPLE}\n[legacy]\nclaude = \"ai\"\nalice = \"human\"\necho = \"mixed\"\ngpt = \"unknown\"\n"
        ))
        .unwrap();
        assert_eq!(
            c.legacy
                .iter()
                .map(|(n, k)| (n.as_str(), *k))
                .collect::<Vec<_>>(),
            [
                ("alice", AuthorKind::Human),
                ("claude", AuthorKind::Ai),
                ("echo", AuthorKind::Mixed),
                ("gpt", AuthorKind::Unknown),
            ]
        );
        assert!(Config::parse(SCHEMA_2_EXAMPLE).unwrap().legacy.is_empty());
        let e =
            Config::parse(&format!("{SCHEMA_2_EXAMPLE}\n[legacy]\nold = \"robot\"\n")).unwrap_err();
        assert_eq!(
            e.to_string(),
            "config: [legacy] old: kind must be human, ai, mixed or unknown, not \"robot\""
        );
    }

    /// The tables contract section 1 defines and 7.1 keeps as they are (`[index]`,
    /// `[fetch]`, `[[repo]]`, the pins of `[agents.<name>]` and `[legacy]`), under a
    /// schema-2 header: the section 1 example with `organisation` for `principal`,
    /// `[people.alex]` for the principal, an owner for the agent and no `[vault]`.
    const SECTION_1_TABLES: &str = r#"
schema       = 2
organisation = "alex"

[index]
max_text_bytes = 2097152

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"
refs = ["HEAD"]

[people.alex]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[legacy]
claude = "ai"
alex   = "human"
"#;

    #[test]
    fn a_schema_2_config_parses_the_tables_of_section_1() {
        let c = Config::parse(SECTION_1_TABLES).unwrap();
        assert_eq!(c.principal, "alex");
        assert_eq!(c.max_text_bytes, 2_097_152);
        assert_eq!(c.poll_seconds, 90);
        assert_eq!(c.repos.len(), 1);
        assert_eq!(c.repos[0].id, "github.com/acme/payments");
        assert_eq!(c.repos[0].refs, ["HEAD"]);
        assert_eq!(c.agents["claude-code"].kind, AuthorKind::Ai);
        assert_eq!(c.agents["claude-code"].model, None);
        assert_eq!(c.legacy["alex"], AuthorKind::Human);
        assert!(c.repo("github.com/acme/payments").is_some());
        assert!(c.repo("github.com/acme/other").is_none());
    }

    #[test]
    fn defaults_and_overrides() {
        let c = Config::parse("schema = 2\norganisation = \"alex\"\n").unwrap();
        assert_eq!(c.max_text_bytes, DEFAULT_MAX_TEXT_BYTES);
        assert_eq!(c.poll_seconds, DEFAULT_POLL_SECONDS);
        assert!(c.repos.is_empty() && c.agents.is_empty() && c.legacy.is_empty());
        assert!(c.people.is_empty());

        let c = Config::parse(
            r#"
schema = 2
organisation = "alex"
[[repo]]
url = "/srv/fixtures/payments"
id = "example.test/acme/payments"
refs = ["HEAD", "refs/heads/release"]
[[repo]]
url = "https://github.com/acme/ledger.git"
[people.alex]
[agents.claude-code]
owner = "person:alex"
model = "anthropic/claude-fable-5-2"
harness = "claude-code"
[agents.desk]
owner = "person:alex"
kind = "human"
"#,
        )
        .unwrap();
        assert_eq!(c.repos[0].id, "example.test/acme/payments");
        assert_eq!(c.repos[0].refs.len(), 2);
        assert_eq!(c.repos[1].id, "github.com/acme/ledger");
        assert_eq!(c.repos[1].refs, ["HEAD"], "refs defaults to HEAD");
        assert_eq!(
            c.agents["claude-code"].model.as_deref(),
            Some("anthropic/claude-fable-5-2")
        );
        assert_eq!(
            c.agents["claude-code"].harness.as_deref(),
            Some("claude-code")
        );
        assert_eq!(
            c.agents["claude-code"].kind,
            AuthorKind::Ai,
            "kind defaults to ai"
        );
        assert_eq!(c.agents["desk"].kind, AuthorKind::Human);
    }

    /// The rules of the header and of the tables contract section 1 defines. The rules
    /// of contract 7.1 are in `rejects_bad_schema_2_configs`.
    #[test]
    fn rejects_bad_configs() {
        let base = "schema = 2\norganisation = \"alex\"\n";
        let cases = [
            ("organisation = \"alex\"\n".to_string(), "schema"),
            (
                "schema = 2\norganisation = \"\"\n".to_string(),
                "organisation",
            ),
            (format!("{base}colour = \"red\"\n"), "colour"),
            (format!("{base}[index]\nmax_bytes = 1\n"), "max_bytes"),
            (
                format!(
                    "{base}[[repo]]\nurl = \"git@h:a/b.git\"\n[[repo]]\nurl = \"https://h/a/b\"\n"
                ),
                "twice",
            ),
            (
                format!("{base}[[repo]]\nurl = \"git@h:a/b\"\nrefs = []\n"),
                "at least one",
            ),
            (
                format!("{base}[[repo]]\nurl = \"git@h:a/b\"\nrefs = [\"main\", \"main\"]\n"),
                "listed twice",
            ),
            (
                format!("{base}[[repo]]\nurl = \"x\"\nid = \"../escape\"\n"),
                "not usable",
            ),
            (
                format!("{base}[agents.Claude]\nowner = \"person:alex\"\n"),
                "a name is",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:alex\"\nmodel = \"\"\n"),
                "model",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:alex\"\nharness = \"a\\nb\"\n"),
                "harness",
            ),
            (format!("{base}[legacy]\nold = \"robot\"\n"), "robot"),
        ];
        for (text, needle) in cases {
            let err = Config::parse(&text).unwrap_err();
            assert!(matches!(err, Error::Config(_)), "{text}");
            assert!(
                err.to_string().contains(needle),
                "{err} should mention {needle}"
            );
        }
    }

    #[test]
    fn hosted_commit_seconds_is_a_schema_2_setting() {
        let c = Config::parse(SCHEMA_2_EXAMPLE).unwrap();
        assert_eq!(c.commit_seconds, DEFAULT_COMMIT_SECONDS);
        let c =
            Config::parse(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_seconds = 5\n")).unwrap();
        assert_eq!(c.commit_seconds, 5);
        let zero = Config::parse(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_seconds = 0\n"))
            .unwrap_err();
        assert!(zero.to_string().contains("at least 1"), "{zero}");
        let typo = Config::parse(&format!("{SCHEMA_2_EXAMPLE}[hosted]\ncommit_secs = 5\n"));
        assert!(typo.is_err());
    }

    #[test]
    fn rejects_bad_schema_2_configs() {
        let base =
            "schema = 2\norganisation = \"larkspur\"\n[people.alice]\nteams = [\"platform\"]\n";
        let cases = [
            ("schema = 2\n".to_string(), "organisation"),
            (
                format!("{base}principal = \"x\"\n").replace(
                    "[people.alice]\nteams = [\"platform\"]\nprincipal",
                    "principal",
                ),
                "principal",
            ),
            (
                "schema = 2\norganisation = \"o\"\n[vault]\npath = \"v\"\n".to_string(),
                "[vault]",
            ),
            (
                "schema = 3\norganisation = \"o\"\n".to_string(),
                "schema = 3",
            ),
            (format!("{base}[agents.bot]\n"), "owner is required"),
            (format!("{base}[agents.bot]\nowner = \"alice\"\n"), "owner"),
            (
                format!("{base}[agents.bot]\nowner = \"agent:x\"\n"),
                "is an agent",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"team:nobody\"\n"),
                "no person or agent names",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:platform\"\n"),
                "not a person",
            ),
            (
                format!(
                    "{base}[agents.bot]\nowner = \"person:alice\"\n[agents.helper]\nowner = \"person:bot\"\n"
                ),
                "not a person",
            ),
            (
                format!("{base}[agents.alice]\nowner = \"person:alice\"\n"),
                "both a person and an agent",
            ),
            (
                format!("{base}[people.platform]\n"),
                "both a team and a person",
            ),
            (
                format!("{base}[agents.platform]\nowner = \"person:alice\"\n"),
                "both a team and an agent",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:alice\"\nceiling = [\"repo\"]\n"),
                "ceiling",
            ),
            (
                format!(
                    "{base}[agents.bot]\nowner = \"person:alice\"\nceiling = [\"org\", \"org\"]\n"
                ),
                "twice",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:alice\"\nteams = [\"Ops\"]\n"),
                "not a name",
            ),
            (
                format!("{base}[people.bob]\nteams = [\"x\", \"x\"]\n"),
                "twice",
            ),
            (format!("{base}[people.Bob]\n"), "a name is"),
            // Finding A2: names that differ only in case would share a vault directory.
            (
                format!("{base}[people.bob]\n[people.bOb]\n"),
                "person:bOb and person:bob differ only in case",
            ),
            (
                format!("{base}[agents.aLice]\nowner = \"person:alice\"\n"),
                "person:alice and agent:aLice differ only in case",
            ),
            (
                format!("{base}[people.bob]\nteams = [\"pLatform\"]\n"),
                "team:pLatform and team:platform differ only in case",
            ),
            // `mixed` is a chain in schema 2, not a kind (contract 7.1).
            (
                format!("{base}[agents.bot]\nowner = \"person:alice\"\nkind = \"mixed\"\n"),
                "person:<name> > agent:bot",
            ),
            (
                format!("{base}[agents.bot]\nowner = \"person:alice\"\nkind = \"unknown\"\n"),
                "human or ai",
            ),
        ];
        for (text, needle) in cases {
            let err = Config::parse(&text).unwrap_err();
            assert!(matches!(err, Error::Config(_)), "{text}");
            assert!(
                err.to_string().contains(needle),
                "{err} should mention {needle}"
            );
        }
    }

    #[test]
    fn repository_ids_from_urls() {
        let cases = [
            (
                "git@github.com:acme/payments.git",
                "github.com/acme/payments",
            ),
            ("github.com:acme/payments", "github.com/acme/payments"),
            (
                "git@GitHub.com:Acme/Payments.git",
                "github.com/Acme/Payments",
            ),
            (
                "ssh://git@github.com/acme/payments.git",
                "github.com/acme/payments",
            ),
            (
                "ssh://git@github.com:22/acme/payments.git",
                "github.com/acme/payments",
            ),
            (
                "https://github.com/acme/payments.git",
                "github.com/acme/payments",
            ),
            (
                "https://github.com/acme/payments/",
                "github.com/acme/payments",
            ),
            (
                "https://user:token@gitlab.example.com:8443/group/sub/repo.git",
                "gitlab.example.com/group/sub/repo",
            ),
            ("git://[::1]:9418/acme/payments.git", "::1/acme/payments"),
            ("file:///srv/git/payments.git", "localhost/srv/git/payments"),
            (
                "file://localhost/srv/git/payments.git",
                "localhost/srv/git/payments",
            ),
            ("/srv/git/payments.git", "localhost/srv/git/payments"),
            ("../fixtures/payments", "localhost/fixtures/payments"),
            ("./a/b:c", "localhost/a/b:c"),
        ];
        for (url, id) in cases {
            assert_eq!(repo_id_from_url(url).unwrap(), id, "{url}");
            validate_repo_id(id).unwrap();
        }
        for url in [
            "",
            "https://github.com",
            "https://github.com/",
            "git@github.com:",
        ] {
            assert!(repo_id_from_url(url).is_err(), "{url:?}");
        }
        // No message about a table without an `id` shows any of its URL.
        let head = crate::store::testkit::CONFIG_HEAD;
        let good = "[[repo]]\nurl = \"https://example.test/a?token=s3cret\"\n";
        let pasted = format!(
            "{head}[[repo]]\nurl = \"/srv/a\"\nid = \"https://me:s3cret@example.test/a\"\n"
        );
        assert_eq!(
            Config::parse(&pasted).unwrap_err().to_string(),
            "config: [[repo]] table 1 of the file: its id is not usable: it has an empty, '.' or '..' segment"
        );
        for (url, refs, why) in [
            (
                "https://me:s3cret@example.test/",
                "[\"HEAD\"]",
                "cannot derive a repository id from its url: it has no path",
            ),
            (
                "https://example.test/a?token=s3cret",
                "[\"HEAD\"]",
                "its id is configured twice",
            ),
            (
                "https://example.test/b?token=s3cret",
                "[]",
                "refs must name at least one ref",
            ),
            (
                "https://example.test/b?token=s3cret",
                "[\"x\", \"x\"]",
                "ref \"x\" is listed twice",
            ),
            (
                "https://example.test/-b?token=s3cret",
                "[\"HEAD\"]",
                "the id made from its url is not usable: a segment starts with '-'",
            ),
        ] {
            let text = format!("{head}{good}[[repo]]\nurl = {url:?}\nrefs = {refs}\n");
            assert_eq!(
                Config::parse(&text).unwrap_err().to_string(),
                format!("config: [[repo]] table 2 of the file: {why}")
            );
        }
    }

    #[test]
    fn repository_id_validation() {
        for ok in [
            "github.com/acme/payments",
            "example.test/a",
            "localhost/tmp/x y",
        ] {
            validate_repo_id(ok).unwrap();
        }
        for bad in [
            "", "/a", "a/", "a//b", "a/../b", "./a", "a\\b", "a/-rf", "a\nb",
        ] {
            assert!(validate_repo_id(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn clone_urls() {
        let root = Path::new("/roots/alex");
        let repo = |url: &str| RepoConfig {
            id: "x/y".into(),
            url: url.into(),
            refs: vec!["HEAD".into()],
        };
        assert_eq!(
            repo("../fixtures/p").clone_url(root),
            "/roots/alex/../fixtures/p"
        );
        assert_eq!(repo("/abs/p").clone_url(root), "/abs/p");
        assert_eq!(repo("git@h:a/b.git").clone_url(root), "git@h:a/b.git");
        assert_eq!(repo("file:///abs/p").clone_url(root), "file:///abs/p");
        assert_eq!(repo("https://h/a/b").clone_url(root), "https://h/a/b");
    }

    #[test]
    fn agent_names() {
        for ok in ["claude-code", "alex", "4o", "a", "helper-2"] {
            assert!(is_agent_name(ok), "{ok}");
        }
        for bad in ["", "Claude", "-x", "a b", "a_b", "a@b", "é"] {
            assert!(!is_agent_name(bad), "{bad}");
        }
    }
}
