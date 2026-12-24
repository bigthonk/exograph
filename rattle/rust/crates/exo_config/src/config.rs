//! `exograph.toml` (contract sections 1 and 7.1) and the repository id rule (contract
//! section 0): the reference's `src/store/config.rs`, with the same keys, defaults,
//! checks in the same order, and messages.

use std::collections::BTreeMap;
use std::path::Path;

use exo_access::{Ceiling, Error, Identity, IdentityKind, Org, OrgBuilder, Result, VaultKind};
use exo_write::{AgentMeta, AuthorKind};

use crate::document;
use crate::plain::check_plain;
use crate::raw::{RawConfig, read_config};
use crate::value::Value;

/// The index schema version the reference reads and writes. It is not the config's
/// `schema`, which is 2.
pub const SCHEMA_VERSION: u32 = 1;

const SCHEMA_1_WITHDRAWN: &str = "schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root";

/// Default of `[index] max_text_bytes`.
pub const DEFAULT_MAX_TEXT_BYTES: u64 = 2_097_152;

/// Default of `[fetch] poll_seconds`.
pub const DEFAULT_POLL_SECONDS: u64 = 90;

/// Default of `[hosted] commit_seconds` (contract 7.7).
pub const DEFAULT_COMMIT_SECONDS: u64 = 30;

/// The file's name in a root.
pub const FILE_NAME: &str = "exograph.toml";

const NAME_RULE: &str = "a lowercase letter or digit, then letters, digits or '-'";

/// A parsed and validated `exograph.toml`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    /// `organisation`. Implicit authors (contract 5.1) are hashed under this name.
    pub principal: String,
    /// Larger files are not text-indexed.
    pub max_text_bytes: u64,
    pub poll_seconds: u64,
    /// `[hosted] commit_seconds` (contract 7.7).
    pub commit_seconds: u64,
    /// In file order. Ids are unique.
    pub repos: Vec<RepoConfig>,
    /// One entry per person.
    pub people: BTreeMap<String, PersonConfig>,
    /// One entry per agent name that may write.
    pub agents: BTreeMap<String, AgentConfig>,
    /// Kind of each name that appears in stamps without an id.
    pub legacy: BTreeMap<String, AuthorKind>,
    /// `[people]` and `[agents]` as the access rules read them.
    pub org: Org,
}

/// One `[[repo]]` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RepoConfig {
    /// The `id` key if given, else derived from `url`.
    pub id: String,
    /// The clone URL as written.
    pub url: String,
    /// Tracked refs as written, in order; never empty.
    pub refs: Vec<String>,
}

/// One `[people.<name>]` table.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PersonConfig {
    pub teams: Vec<String>,
}

/// One `[agents.<name>]` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AgentConfig {
    /// `human` or `ai`; `ai` when the key is absent.
    pub kind: AuthorKind,
    /// The person or team that answers for the agent, as written.
    pub owner: Identity,
    pub teams: Vec<String>,
    /// The vault kinds it may reach when it acts for someone else. All four by default.
    pub ceiling: Ceiling,
    pub model: Option<String>,
    pub harness: Option<String>,
}

fn other_schema(schema: i64) -> Error {
    if schema == 1 {
        Error::config(SCHEMA_1_WITHDRAWN.to_string())
    } else {
        Error::config(format!(
            "schema = {schema} is not supported; this binary reads schema = 2"
        ))
    }
}

fn single_line(key: &str, value: Option<String>) -> Result<String> {
    if let Some(v) = value
        && !v.trim().is_empty()
        && !v.contains('\n')
    {
        return Ok(v);
    }
    Err(Error::config(format!(
        "{key} must be a non-empty single line"
    )))
}

fn listed_before(list: &[String], index: usize, value: &str) -> bool {
    for earlier in list.iter().take(index) {
        if earlier == value {
            return true;
        }
    }
    false
}

/// A list of team names: each a name, none twice.
fn team_list(table: &str, teams: &[String]) -> Result<()> {
    for (i, team) in teams.iter().enumerate() {
        if !is_agent_name(team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is not a name: {NAME_RULE}"
            )));
        }
        if listed_before(teams, i, team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is listed twice"
            )));
        }
    }
    Ok(())
}

fn bad_line(value: &Option<String>) -> bool {
    match value {
        Some(v) => v.is_empty() || v.contains('\n'),
        None => false,
    }
}

fn as_strs(list: &[String]) -> Vec<&str> {
    let mut out = Vec::with_capacity(list.len());
    for item in list {
        out.push(item.as_str());
    }
    out
}

/// Lower case. Every name that gets here passed the name rule, so it is ASCII.
fn lowercase(name: &str) -> String {
    name.to_ascii_lowercase()
}

/// What the document says its schema is, when it is a document a plain table reads and
/// `schema` is an integer.
fn declared_schema(text: &str) -> Option<i64> {
    let table = match document::parse(text) {
        Ok(table) => table,
        Err(_) => return None,
    };
    if check_plain(&table).is_err() {
        return None;
    }
    match table.get("schema") {
        Some(Value::Integer(integer)) => integer.to_i64(),
        _ => None,
    }
}

fn read_raw(text: &str) -> std::result::Result<RawConfig, crate::error::TomlError> {
    let table = document::parse(text)?;
    read_config(&table)
}

impl Config {
    /// Reads and validates `<root>/exograph.toml`.
    pub fn load(root_dir: &Path) -> Result<Config> {
        Config::parse(&Config::read(root_dir)?)
    }

    /// The text of `<root>/exograph.toml`. Only a regular file is read: a server reads
    /// the file again while it runs, and must not wait at what was put in its place.
    pub fn read(root_dir: &Path) -> Result<String> {
        let path = root_dir.join(FILE_NAME);
        let mut options = std::fs::OpenOptions::new();
        options.read(true);
        // Opening a named pipe would otherwise wait for a writer, and with it every
        // session of a server that reads the file again.
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::custom_flags(&mut options, open_nonblocking());
        let mut file = match options.open(&path) {
            Ok(file) => file,
            Err(e) => return Err(read_failed(&path, e)),
        };
        match file.metadata() {
            Ok(meta) => {
                if !meta.is_file() {
                    return Err(read_failed(
                        &path,
                        std::io::Error::other("it is not a regular file"),
                    ));
                }
            }
            Err(e) => return Err(read_failed(&path, e)),
        }
        let mut text = String::new();
        match std::io::Read::read_to_string(&mut file, &mut text) {
            Ok(_) => Ok(text),
            Err(e) => Err(read_failed(&path, e)),
        }
    }

    /// Parses and validates the text of an `exograph.toml`. Unknown keys are errors.
    ///
    /// A file of another schema is answered about its schema, whatever else it holds.
    pub fn parse(text: &str) -> Result<Config> {
        let raw = match read_raw(text) {
            Ok(raw) => raw,
            Err(e) => {
                return Err(match declared_schema(text) {
                    Some(2) | None => Error::config(format!("exograph.toml: {}", e.render(text))),
                    Some(schema) => other_schema(schema),
                });
            }
        };
        if raw.schema != 2 {
            return Err(other_schema(i64::from(raw.schema)));
        }
        if raw.principal.is_some() {
            return Err(Error::config(
                "principal is not a key of schema = 2: organisation replaces it".to_string(),
            ));
        }
        if raw.vault {
            return Err(Error::config(
                "[vault] is not a key of schema = 2: vaults live under vaults/ (contract 7.2)"
                    .to_string(),
            ));
        }
        let principal = single_line("organisation", raw.organisation)?;

        let mut repos: Vec<RepoConfig> = Vec::with_capacity(raw.repo.len());
        for r in raw.repo {
            // Each table before this one left an entry, so this is its place in the file.
            let what = table_name(&r.id, repos.len());
            let id = table_id(&what, r.id, &r.url)?;
            for other in &repos {
                if other.id == id {
                    return Err(bad_table(&what, "its id is configured twice"));
                }
            }
            let refs = match r.refs {
                Some(refs) => refs,
                None => vec!["HEAD".to_string()],
            };
            let mut blank = refs.is_empty();
            for name in &refs {
                if name.trim().is_empty() {
                    blank = true;
                }
            }
            if blank {
                return Err(bad_table(&what, "refs must name at least one ref"));
            }
            for (i, name) in refs.iter().enumerate() {
                if listed_before(&refs, i, name) {
                    return Err(bad_table(&what, &format!("ref {name:?} is listed twice")));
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
                    "[people.{name}]: a name is {NAME_RULE}"
                )));
            }
            team_list(&format!("[people.{name}]"), &p.teams)?;
            people.insert(name, PersonConfig { teams: p.teams });
        }

        let mut agents = BTreeMap::new();
        for (name, a) in raw.agents {
            let table = format!("[agents.{name}]");
            if !is_agent_name(&name) {
                return Err(Error::config(format!("{table}: a name is {NAME_RULE}")));
            }
            let kind = match &a.kind {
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
            if bad_line(&a.model) {
                return Err(Error::config(format!(
                    "{table}: model must be a non-empty single line"
                )));
            }
            if bad_line(&a.harness) {
                return Err(Error::config(format!(
                    "{table}: harness must be a non-empty single line"
                )));
            }
            let owner = match a.owner {
                Some(owner) => owner,
                None => {
                    return Err(Error::config(format!(
                        "{table}: owner is required: a person or a team, such as owner = \"person:alice\""
                    )));
                }
            };
            let owner = match Identity::parse(&owner) {
                Ok(owner) => owner,
                Err(e) => return Err(Error::config(format!("{table}: owner: {e}"))),
            };
            if owner.is_agent() {
                return Err(Error::config(format!(
                    "{table}: owner {owner} is an agent; an owner is a person or a team"
                )));
            }
            let teams = a.teams.unwrap_or_default();
            team_list(&table, &teams)?;
            let ceiling = match a.ceiling {
                None => Ceiling::ALL,
                Some(list) => {
                    let mut set = Ceiling::NONE;
                    for value in list {
                        let kind = match VaultKind::parse(&value) {
                            Some(kind) => kind,
                            None => {
                                return Err(Error::config(format!(
                                    "{table}: ceiling holds {value:?}; the vault kinds are org, team, person and agent"
                                )));
                            }
                        };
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
            match AuthorKind::parse(&kind) {
                Some(parsed) => {
                    legacy.insert(name, parsed);
                }
                None => {
                    return Err(Error::config(format!(
                        "[legacy] {name}: kind must be human, ai, mixed or unknown, not {kind:?}"
                    )));
                }
            }
        }

        let commit_seconds = raw.commit_seconds.unwrap_or(DEFAULT_COMMIT_SECONDS);
        if commit_seconds == 0 {
            return Err(Error::config(
                "[hosted] commit_seconds must be at least 1".to_string(),
            ));
        }
        check_identities(&people, &agents)?;
        let org = build_org(&people, &agents)?;
        Ok(Config {
            principal,
            max_text_bytes: raw.max_text_bytes.unwrap_or(DEFAULT_MAX_TEXT_BYTES),
            poll_seconds: raw.poll_seconds.unwrap_or(DEFAULT_POLL_SECONDS),
            commit_seconds,
            repos,
            people,
            agents,
            legacy,
            org,
        })
    }

    /// Every team and its members, people then agents, each in name order. A team
    /// exists when a person or an agent names it.
    pub fn teams(&self) -> BTreeMap<String, Vec<Identity>> {
        teams_of_tables(&self.people, &self.agents)
    }

    /// The teams `identity` is in, as configured. Empty for a team or an identity the
    /// config does not hold.
    pub fn teams_of(&self, identity: &Identity) -> &[String] {
        match identity.kind() {
            IdentityKind::Person => match self.people.get(identity.name()) {
                Some(person) => person.teams.as_slice(),
                None => &[],
            },
            IdentityKind::Agent => match self.agents.get(identity.name()) {
                Some(agent) => agent.teams.as_slice(),
                None => &[],
            },
            IdentityKind::Team => &[],
        }
    }

    /// True when `identity` is a member of `team`.
    pub fn is_member(&self, team: &str, identity: &Identity) -> bool {
        for name in self.teams_of(identity) {
            if name == team {
                return true;
            }
        }
        false
    }

    /// The `[[repo]]` entry with this id.
    pub fn repo(&self, id: &str) -> Option<&RepoConfig> {
        self.repos.iter().find(|r| r.id == id)
    }

    /// The part of the file a write reads, for `exo_write`.
    pub fn write_config(&self) -> exo_write::Config {
        let mut repo_ids = Vec::with_capacity(self.repos.len());
        for repo in &self.repos {
            repo_ids.push(repo.id.clone());
        }
        let mut agent_meta = BTreeMap::new();
        for (name, agent) in &self.agents {
            agent_meta.insert(
                name.clone(),
                AgentMeta {
                    kind: agent.kind,
                    model: agent.model.clone(),
                    harness: agent.harness.clone(),
                },
            );
        }
        exo_write::Config {
            principal: self.principal.clone(),
            org: self.org.clone(),
            repo_ids,
            legacy: self.legacy.clone(),
            agent_meta,
        }
    }
}

fn teams_of_tables(
    people: &BTreeMap<String, PersonConfig>,
    agents: &BTreeMap<String, AgentConfig>,
) -> BTreeMap<String, Vec<Identity>> {
    let mut teams: BTreeMap<String, Vec<Identity>> = BTreeMap::new();
    for (name, person) in people {
        // Every key passed the name rule when the tables were read.
        if let Ok(identity) = Identity::person(name) {
            for team in &person.teams {
                teams
                    .entry(team.clone())
                    .or_default()
                    .push(identity.clone());
            }
        }
    }
    for (name, agent) in agents {
        if let Ok(identity) = Identity::agent(name) {
            for team in &agent.teams {
                teams
                    .entry(team.clone())
                    .or_default()
                    .push(identity.clone());
            }
        }
    }
    teams
}

/// The rules that span tables (contract 7.1): names are unique across people, agents
/// and teams, and an owner names a person or a team that exists. A person owner who is
/// not under `[people]` has left; that is not an error.
fn check_identities(
    people: &BTreeMap<String, PersonConfig>,
    agents: &BTreeMap<String, AgentConfig>,
) -> Result<()> {
    for name in people.keys() {
        if agents.contains_key(name) {
            return Err(Error::config(format!(
                "{name} is both a person and an agent; names are unique across people, agents and teams"
            )));
        }
    }
    let teams = teams_of_tables(people, agents);
    for team in teams.keys() {
        let clash = if people.contains_key(team) {
            Some("a person")
        } else if agents.contains_key(team) {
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
    // A file system that folds case would give two names that differ only in case one
    // vault directory.
    let mut all: Vec<(String, &String)> = Vec::new();
    for name in people.keys() {
        all.push((format!("person:{name}"), name));
    }
    for name in agents.keys() {
        all.push((format!("agent:{name}"), name));
    }
    for name in teams.keys() {
        all.push((format!("team:{name}"), name));
    }
    let mut folded: BTreeMap<String, String> = BTreeMap::new();
    for (identity, name) in all {
        if let Some(first) = folded.insert(lowercase(name), identity.clone()) {
            return Err(Error::config(format!(
                "{first} and {identity} differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory"
            )));
        }
    }
    for (name, agent) in agents {
        let owner = &agent.owner;
        match owner.kind() {
            IdentityKind::Team => {
                if !teams.contains_key(owner.name()) {
                    return Err(Error::config(format!(
                        "[agents.{name}]: owner {owner} is a team that no person or agent names"
                    )));
                }
            }
            IdentityKind::Person => {
                if agents.contains_key(owner.name()) || teams.contains_key(owner.name()) {
                    return Err(Error::config(format!(
                        "[agents.{name}]: owner {owner} is not a person; {} is an agent or a team",
                        owner.name()
                    )));
                }
            }
            IdentityKind::Agent => {}
        }
    }
    Ok(())
}

/// Hands the checked tables to `exo_access`, which applies the same rules again.
fn build_org(
    people: &BTreeMap<String, PersonConfig>,
    agents: &BTreeMap<String, AgentConfig>,
) -> Result<Org> {
    let mut builder = OrgBuilder::new();
    for (name, person) in people {
        builder.person(name, &as_strs(&person.teams))?;
    }
    for (name, agent) in agents {
        let owner = agent.owner.to_string();
        let mut ceiling: Vec<&str> = Vec::new();
        for kind in VaultKind::ALL {
            if agent.ceiling.allows(kind) {
                ceiling.push(kind.as_str());
            }
        }
        builder.agent(
            name,
            Some(owner.as_str()),
            &as_strs(&agent.teams),
            Some(ceiling.as_slice()),
        )?;
    }
    builder.finish()
}

impl RepoConfig {
    /// The URL to hand to git. A relative local path is taken relative to the root
    /// directory; everything else is returned as written.
    pub fn clone_url(&self, root_dir: &Path) -> String {
        if is_local_path(&self.url) && Path::new(&self.url).is_relative() {
            root_dir.join(&self.url).to_string_lossy().into_owned()
        } else {
            self.url.clone()
        }
    }
}

/// The `name` rule of contract 4.2: a lowercase letter or digit, then letters, digits
/// or `-`.
pub fn is_agent_name(name: &str) -> bool {
    let bytes = name.as_bytes();
    match bytes.first() {
        Some(b) => {
            if !(b.is_ascii_lowercase() || b.is_ascii_digit()) {
                return false;
            }
        }
        None => return false,
    }
    for b in bytes {
        if !(b.is_ascii_alphanumeric() || *b == b'-') {
            return false;
        }
    }
    true
}

/// True when `url` is a path on this machine and not a URL or the scp-like form.
pub fn is_local_path(url: &str) -> bool {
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

/// `O_NONBLOCK`, which Rattle's dialect has no name for: 4 on macOS and the BSDs,
/// 0o4000 on Linux. Right for x86-64 and aarch64, which exograph is built for; Linux
/// on mips, sparc, alpha and parisc has another number (NOTES.md, "std APIs").
#[cfg(unix)]
fn open_nonblocking() -> i32 {
    match std::env::consts::OS {
        "linux" | "android" => 0o4000,
        _ => 4,
    }
}

fn read_failed(path: &Path, e: std::io::Error) -> Error {
    Error::io(format!("read {}", path.display()), e)
}

/// What a message calls the `[[repo]]` table after `before` others. An id made from the
/// URL is not shown: it holds what the URL has after its host, which may be a secret,
/// and `status` and logs show these messages. Nor is one that is unusable, which may be
/// the URL itself. A usable id of the owner's is shown as written, also where they wrote
/// an scp-like URL there.
fn table_name(id: &Option<String>, before: usize) -> String {
    let place = format!("[[repo]] table {} of the file", before.saturating_add(1));
    match id {
        None => place,
        Some(id) => match unusable_id(id) {
            None => format!("repository {id:?}"),
            Some(_) => place,
        },
    }
}

fn bad_table(what: &str, why: &str) -> Error {
    Error::config(format!("{what}: {why}"))
}

/// The id of a `[[repo]]` table: its `id` key, else the one made from its `url`.
fn table_id(what: &str, id: Option<String>, url: &str) -> Result<String> {
    match id {
        Some(id) => match unusable_id(&id) {
            None => Ok(id),
            Some(why) => Err(bad_table(what, &format!("its id is not usable: {why}"))),
        },
        None => {
            let id = match repo_id_from_url(url) {
                Ok(id) => id,
                Err(Error::Config(why)) => return Err(bad_table(what, &why)),
                Err(e) => return Err(e),
            };
            match unusable_id(&id) {
                None => Ok(id),
                Some(why) => Err(bad_table(
                    what,
                    &format!("the id made from its url is not usable: {why}"),
                )),
            }
        }
    }
}

// The URL is not quoted: it may hold a password, and `status` and logs show this.
fn no_id(why: &str) -> Error {
    Error::config(format!("cannot derive a repository id from its url: {why}"))
}

/// The repository id of a clone URL: its host and path, without credentials, port, a
/// trailing `.git` or a trailing slash. The host is lowercased; the path is kept. A
/// local path gets the host `localhost`.
pub fn repo_id_from_url(url: &str) -> Result<String> {
    let trimmed = url.trim();
    if trimmed.is_empty() {
        return Err(no_id("the url is empty"));
    }
    let (host, path): (String, &str) = if let Some(rest) = trimmed.strip_prefix("file://") {
        let path = match rest.strip_prefix("localhost") {
            Some(path) => path,
            None => rest,
        };
        ("localhost".to_string(), path)
    } else if let Some((_scheme, rest)) = trimmed.split_once("://") {
        let (authority, path) = match rest.split_once('/') {
            Some(parts) => parts,
            None => (rest, ""),
        };
        let host_port = match authority.rsplit_once('@') {
            Some((_, h)) => h,
            None => authority,
        };
        let host = if let Some(v6) = host_port.strip_prefix('[') {
            match v6.split_once(']') {
                Some((h, _)) => h,
                None => v6,
            }
        } else {
            match host_port.split_once(':') {
                Some((h, _)) => h,
                None => host_port,
            }
        };
        (host.to_ascii_lowercase(), path)
    } else if is_local_path(trimmed) {
        ("localhost".to_string(), trimmed)
    } else {
        // scp-like: [user@]host:path
        let (authority, path) = match trimmed.split_once(':') {
            Some(parts) => parts,
            None => (trimmed, ""),
        };
        let host = match authority.rsplit_once('@') {
            Some((_, h)) => h,
            None => authority,
        };
        (host.to_ascii_lowercase(), path)
    };
    if host.is_empty() {
        return Err(no_id("it has no host"));
    }
    let mut joined = String::new();
    for segment in path.split('/') {
        if segment.is_empty() || segment == "." || segment == ".." {
            continue;
        }
        if !joined.is_empty() {
            joined.push('/');
        }
        joined.push_str(segment);
    }
    if let Some(stripped) = joined.strip_suffix(".git") {
        joined = stripped.to_string();
    }
    if joined.is_empty() {
        return Err(no_id("it has no path"));
    }
    Ok(format!("{host}/{joined}"))
}

/// A repository id names a directory under `mirrors/` and a file under
/// `index/shards/`, so it must be a clean relative path: `/`-separated, no empty, `.`
/// or `..` segment, no backslash, no control character, and no leading `-` in a
/// segment.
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
    for c in id.chars() {
        if c.is_control() || c == '\\' {
            return Some("it holds a control character or a backslash");
        }
    }
    for segment in id.split('/') {
        if segment.is_empty() || segment == "." || segment == ".." {
            return Some("it has an empty, '.' or '..' segment");
        }
        if segment.starts_with('-') {
            return Some("a segment starts with '-'");
        }
    }
    None
}
