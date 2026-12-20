//! Authors (contract 5.1 and 7.5): the immutable records under `.exograph/authors/`,
//! the implicit authors of legacy names, and the author a session writes as
//! (`src/vault/authors.rs`, with the author ids of `src/util.rs`).
//!
//! New writes produce version 2 records, whose id hashes the chain, the owners and the
//! identity's trust (`exograph-author/2`). Version 1 records stay valid: their id is
//! checked against their version 1 fields, and they are presented in the version 2
//! shape as a chain of one with `identity_trust: local` ([`present_v1`]).
//!
//! The first half of this module is pure (ids, records as text, the author of a
//! caller); the second half reads and writes `.exograph/authors/`.

use std::collections::BTreeMap;
use std::io::Read as _;
use std::path::Path;

use exo_access::{
    Caller, Chain, Identity, IdentityKind, IdentityTrust, RandomSource, caller_from_agent_flag,
    owner_of, reach,
};
use exo_hash::{is_lower_hex, sha256_hex_prefix};
use exo_vault::NoteDate;
use exo_vault::frontmatter::{self, Value, write_scalar};
use exo_vault::text::split_lines;

use crate::error::{Error, Result};
use crate::fsio::{internal_dir, random_hex, read_dir_entered, write_atomically};
use crate::store::{Config, Root};
use crate::types::{Author, AuthorKind, AuthorOrigin, Trust};

/// The model, harness or kind of an author nothing is known about.
pub const UNKNOWN: &str = "unknown";

/// The largest author record that is read.
pub const MAX_RECORD_BYTES: u64 = 64 * 1024;

/// How many hex digits a record's `salt` has.
pub const SALT_HEX: usize = 16;

// ---------------------------------------------------------------------------
// Ids
// ---------------------------------------------------------------------------

/// The fields a version 1 author id is computed over (contract 5.1).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AuthorFields<'a> {
    /// `human`, `ai`, `mixed` or `unknown`.
    pub kind: &'a str,
    pub principal: &'a str,
    pub agent: &'a str,
    pub model: Option<&'a str>,
    /// `configured` or `client-reported`.
    pub model_trust: Option<&'a str>,
    pub harness: Option<&'a str>,
    pub harness_trust: Option<&'a str>,
}

/// The author id: the first 8 hex digits of the SHA-256 of the eight-line block in
/// contract 5.1.
pub fn author_id(f: &AuthorFields<'_>) -> String {
    let block = format!(
        "exograph-author/1\nkind={}\nprincipal={}\nagent={}\nmodel={}\nmodel_trust={}\nharness={}\nharness_trust={}\n",
        f.kind,
        f.principal,
        f.agent,
        f.model.unwrap_or(""),
        f.model_trust.unwrap_or(""),
        f.harness.unwrap_or(""),
        f.harness_trust.unwrap_or(""),
    );
    sha256_hex_prefix(block.as_bytes(), 8)
}

/// The fields a version 2 author id is computed over (contract 7.5).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AuthorFieldsV2<'a> {
    pub kind: &'a str,
    /// `person:alice > agent:alice-assistant`.
    pub chain: &'a str,
    /// `agent:alice-assistant=person:alice; ...`, in chain order.
    pub owners: &'a str,
    /// `credential` or `local`.
    pub identity_trust: &'a str,
    pub model: Option<&'a str>,
    pub model_trust: Option<&'a str>,
    pub harness: Option<&'a str>,
    pub harness_trust: Option<&'a str>,
}

/// The version 2 author id: the first 8 hex digits of the SHA-256 of the nine-line
/// block in contract 7.5, followed, for a record that carries a `salt`, by
/// `salt=<salt>` and a line feed.
pub fn author_id_v2_salted(f: &AuthorFieldsV2<'_>, salt: Option<&str>) -> String {
    let mut block = format!(
        "exograph-author/2\nkind={}\nchain={}\nowners={}\nidentity_trust={}\nmodel={}\nmodel_trust={}\nharness={}\nharness_trust={}\n",
        f.kind,
        f.chain,
        f.owners,
        f.identity_trust,
        f.model.unwrap_or(""),
        f.model_trust.unwrap_or(""),
        f.harness.unwrap_or(""),
        f.harness_trust.unwrap_or(""),
    );
    if let Some(salt) = salt {
        block.push_str(&format!("salt={salt}\n"));
    }
    sha256_hex_prefix(block.as_bytes(), 8)
}

/// The `owners` line of a record and of the id block: `agent=owner` for each agent of
/// the chain, in chain order, joined with `; `. Empty when the chain has no agent.
pub fn owners_line(chain: &[String], owners: &BTreeMap<String, String>) -> String {
    let mut out = String::new();
    for id in chain {
        if let Some(owner) = owners.get(id) {
            if !out.is_empty() {
                out.push_str("; ");
            }
            out.push_str(id);
            out.push('=');
            out.push_str(owner);
        }
    }
    out
}

fn parse_owners(text: &str) -> Option<BTreeMap<String, String>> {
    let mut owners = BTreeMap::new();
    if text.trim().is_empty() {
        return Some(owners);
    }
    for part in text.split(';') {
        let (agent, owner) = part.trim().split_once('=')?;
        let agent = match Identity::parse(agent.trim()) {
            Ok(agent) => agent,
            Err(_) => return None,
        };
        if !agent.is_agent() {
            return None;
        }
        let owner = match Identity::parse(owner.trim()) {
            Ok(owner) => owner,
            Err(_) => return None,
        };
        if owner.is_agent() {
            return None;
        }
        owners.insert(agent.to_string(), owner.to_string());
    }
    Some(owners)
}

fn trust_str(trust: Option<Trust>) -> Option<&'static str> {
    match trust {
        Some(trust) => Some(trust.as_str()),
        None => None,
    }
}

/// The version 2 id of `author`'s fields (contract 7.5).
pub fn id_of(author: &Author) -> String {
    id_of_salted(author, None)
}

/// [`id_of`] for a record that carries `salt`.
pub fn id_of_salted(author: &Author, salt: Option<&str>) -> String {
    author_id_v2_salted(
        &AuthorFieldsV2 {
            kind: author.kind.as_str(),
            chain: &author.chain.join(" > "),
            owners: &owners_line(&author.chain, &author.owners),
            identity_trust: author.identity_trust.as_str(),
            model: author.model.as_deref(),
            model_trust: trust_str(author.model_trust),
            harness: author.harness.as_deref(),
            harness_trust: trust_str(author.harness_trust),
        },
        salt,
    )
}

/// `kind:name`, for a name that need not be one an identity may have (a legacy name is
/// any text).
fn identity_text(kind: IdentityKind, name: &str) -> String {
    format!("{}:{name}", kind.as_str())
}

/// A version 1 author as contract 7.5 presents it: the actor, the chain of that one
/// identity, and the owner of the agent. In version 1 the principal is the one person
/// and every agent belongs to them; an author whose agent name is the principal's own
/// is that person.
pub fn present_v1(principal: &str, agent: &str) -> (String, Vec<String>, BTreeMap<String, String>) {
    if agent == principal {
        let actor = identity_text(IdentityKind::Person, agent);
        return (actor.clone(), vec![actor], BTreeMap::new());
    }
    let actor = identity_text(IdentityKind::Agent, agent);
    let owner = identity_text(IdentityKind::Person, principal);
    let mut owners = BTreeMap::new();
    owners.insert(actor.clone(), owner);
    (actor.clone(), vec![actor], owners)
}

/// The implicit author of a legacy name (contract 5.1): the kind from `[legacy]`, else
/// from `[agents.<name>]`, else `unknown`; no model, no harness. Its id is the version
/// 1 id of the name under the config's principal.
pub fn implicit_author(config: &Config, name: &str) -> Author {
    let kind = match config.legacy.get(name) {
        Some(kind) => *kind,
        None => match config.agent(name) {
            Some(agent) => agent.kind,
            None => AuthorKind::Unknown,
        },
    };
    let identity_kind = if config.org.has_person(name) {
        IdentityKind::Person
    } else {
        IdentityKind::Agent
    };
    let actor = identity_text(identity_kind, name);
    let id = author_id(&AuthorFields {
        kind: kind.as_str(),
        principal: &config.principal,
        agent: name,
        model: None,
        model_trust: None,
        harness: None,
        harness_trust: None,
    });
    Author {
        id,
        kind,
        actor: actor.clone(),
        chain: vec![actor],
        owners: BTreeMap::new(),
        identity_trust: IdentityTrust::Local,
        model: None,
        model_trust: None,
        harness: None,
        harness_trust: None,
        origin: AuthorOrigin::Implicit,
    }
}

/// True when two authors have the same fields, whatever their ids and origins.
pub fn same_fields(a: &Author, b: &Author) -> bool {
    a.kind == b.kind
        && a.actor == b.actor
        && a.chain == b.chain
        && a.owners == b.owners
        && a.identity_trust == b.identity_trust
        && a.model == b.model
        && a.model_trust == b.model_trust
        && a.harness == b.harness
        && a.harness_trust == b.harness_trust
}

/// The agent names of the config, in name order.
fn agent_names(config: &Config) -> Vec<String> {
    let mut names = Vec::new();
    for agent in config.org.agents() {
        names.push(agent.name().to_string());
    }
    names.sort();
    names
}

/// The authors the config itself defines: the implicit author of every legacy name and
/// of every agent, and the author each agent writes as when it calls as itself with
/// nothing reported. A record must not take the id of one of these with other fields.
pub fn config_identities(config: &Config) -> Vec<Author> {
    let mut found: Vec<Author> = Vec::new();
    let agents = agent_names(config);
    for name in config.legacy.keys() {
        found.push(implicit_author(config, name));
    }
    for name in &agents {
        found.push(implicit_author(config, name));
    }
    for name in &agents {
        let caller = match caller_from_agent_flag(&config.org, name) {
            Ok(caller) => caller,
            Err(_) => continue,
        };
        if let Ok(author) = session_author(config, Some(&caller), None, None) {
            found.push(author);
        }
    }
    found
}

/// The first of `known` that has `candidate`'s id and other fields.
pub fn collision<'a>(known: &'a [Author], candidate: &Author) -> Option<&'a Author> {
    for k in known {
        if k.id == candidate.id && !same_fields(k, candidate) {
            return Some(k);
        }
    }
    None
}

fn scalar(front: &frontmatter::Frontmatter, key: &str) -> Option<String> {
    match front.values.get(key) {
        Some(Value::Scalar(s)) => {
            if s.is_empty() {
                None
            } else {
                Some(s.clone())
            }
        }
        _ => None,
    }
}

fn need(front: &frontmatter::Frontmatter, key: &str) -> std::result::Result<String, String> {
    match scalar(front, key) {
        Some(value) => Ok(value),
        None => Err(format!("it has no {key}")),
    }
}

fn trust_of(
    front: &frontmatter::Frontmatter,
    key: &str,
) -> std::result::Result<Option<Trust>, String> {
    match scalar(front, key) {
        None => Ok(None),
        Some(t) => match Trust::parse(&t) {
            Some(trust) => Ok(Some(trust)),
            None => Err(format!("its {key} {t:?} is not a trust label")),
        },
    }
}

/// Reads one author record. `stem` is the file name without `.md`. The error says why
/// the record is rejected.
pub fn parse_record(stem: &str, bytes: &[u8]) -> std::result::Result<Author, String> {
    let text = String::from_utf8_lossy(bytes);
    let lines = split_lines(&text);
    let front = frontmatter::parse(&lines);
    if front.lines == 0 {
        return Err("it has no frontmatter".into());
    }
    if scalar(&front, "type").as_deref() != Some("author") {
        return Err("its type is not author".into());
    }
    let id = need(&front, "id")?;
    if id.len() != 8 || !is_lower_hex(&id) {
        return Err(format!("its id {id:?} is not 8 lowercase hex digits"));
    }
    if id != stem {
        return Err(format!("its id {id} is not its file name"));
    }
    let kind = need(&front, "kind")?;
    let kind = match AuthorKind::parse(&kind) {
        Some(kind) => kind,
        None => return Err(format!("its kind {kind:?} is not one")),
    };
    let model = scalar(&front, "model");
    let model_trust = trust_of(&front, "model_trust")?;
    let harness = scalar(&front, "harness");
    let harness_trust = trust_of(&front, "harness_trust")?;
    let salt = scalar(&front, "salt");
    if let Some(salt) = &salt {
        if salt.len() != SALT_HEX || !is_lower_hex(salt) {
            return Err(format!(
                "its salt {salt:?} is not {SALT_HEX} lowercase hex digits"
            ));
        }
    }

    if scalar(&front, "chain").is_none() {
        if salt.is_some() {
            return Err("it has both the version 1 fields and a salt".into());
        }
        // Version 1: principal and agent, hashed as `exograph-author/1`.
        let principal = need(&front, "principal")?;
        let agent = need(&front, "agent")?;
        let computed = author_id(&AuthorFields {
            kind: kind.as_str(),
            principal: &principal,
            agent: &agent,
            model: model.as_deref(),
            model_trust: trust_str(model_trust),
            harness: harness.as_deref(),
            harness_trust: trust_str(harness_trust),
        });
        if computed != id {
            return Err(format!(
                "its id {id} does not match its fields, which give {computed}"
            ));
        }
        let (actor, chain, owners) = present_v1(&principal, &agent);
        return Ok(Author {
            id,
            kind,
            actor,
            chain,
            owners,
            identity_trust: IdentityTrust::Local,
            model,
            model_trust,
            harness,
            harness_trust,
            origin: AuthorOrigin::Record,
        });
    }

    // Version 2.
    for old in ["principal", "agent"] {
        if scalar(&front, old).is_some() {
            return Err(format!("it has both chain and the version 1 field {old}"));
        }
    }
    let chain_text = need(&front, "chain")?;
    let chain = match Chain::parse(&chain_text) {
        Ok(chain) => chain,
        Err(e) => {
            let e = Error::from(e);
            return Err(format!("its chain {chain_text:?} is not one: {e}"));
        }
    };
    let chain_strings = chain.to_strings();
    let owners_text = scalar(&front, "owners").unwrap_or_default();
    let owners = match parse_owners(&owners_text) {
        Some(owners) => owners,
        None => {
            return Err(format!(
                "its owners {owners_text:?} are not agent=owner pairs"
            ));
        }
    };
    for agent in owners.keys() {
        if !chain_strings.contains(agent) {
            return Err(format!(
                "its owners name {agent}, which is not in its chain"
            ));
        }
    }
    let identity_trust = need(&front, "identity_trust")?;
    let identity_trust = match IdentityTrust::parse(&identity_trust) {
        Some(trust) => trust,
        None => {
            return Err(format!(
                "its identity_trust {identity_trust:?} is not credential or local"
            ));
        }
    };
    let actor = chain.actor().to_string();
    if let Some(given) = scalar(&front, "actor") {
        if given != actor {
            return Err(format!(
                "its actor {given} is not the last identity of its chain, {actor}"
            ));
        }
    }
    let author = Author {
        id,
        kind,
        actor,
        chain: chain_strings,
        owners,
        identity_trust,
        model,
        model_trust,
        harness,
        harness_trust,
        origin: AuthorOrigin::Record,
    };
    let computed = id_of_salted(&author, salt.as_deref());
    if computed != author.id {
        return Err(format!(
            "its id {} does not match its fields, which give {computed}",
            author.id
        ));
    }
    Ok(author)
}

fn push_field(out: &mut String, key: &str, value: &str) {
    out.push_str(key);
    out.push_str(": ");
    out.push_str(&write_scalar(value));
    out.push('\n');
}

/// The record file for `author` (contract 7.5), with its `salt` when its id needed one.
pub fn render_record(author: &Author, salt: Option<&str>, created: NoteDate) -> String {
    let mut out = String::from("---\ntype: author\n");
    push_field(&mut out, "id", &author.id);
    push_field(&mut out, "kind", author.kind.as_str());
    push_field(&mut out, "actor", &author.actor);
    push_field(&mut out, "chain", &author.chain.join(" > "));
    let owners = owners_line(&author.chain, &author.owners);
    if !owners.is_empty() {
        push_field(&mut out, "owners", &owners);
    }
    push_field(&mut out, "identity_trust", author.identity_trust.as_str());
    if let Some(model) = &author.model {
        push_field(&mut out, "model", model);
    }
    if let Some(trust) = author.model_trust {
        push_field(&mut out, "model_trust", trust.as_str());
    }
    if let Some(harness) = &author.harness {
        push_field(&mut out, "harness", harness);
    }
    if let Some(trust) = author.harness_trust {
        push_field(&mut out, "harness_trust", trust.as_str());
    }
    if let Some(salt) = salt {
        push_field(&mut out, "salt", salt);
    }
    push_field(&mut out, "created", &created.to_string());
    out.push_str("---\n");
    out
}

/// One line of printable text: control characters become spaces, runs of white space
/// one space; `None` when nothing is left.
pub fn one_line(value: &str) -> Option<String> {
    let mut cleaned = String::with_capacity(value.len());
    for c in value.chars() {
        if c.is_control() {
            cleaned.push(' ');
        } else {
            cleaned.push(c);
        }
    }
    let mut out = String::new();
    for word in cleaned.split_whitespace() {
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    if out.is_empty() { None } else { Some(out) }
}

/// The refusal of a write through a server that was started with no caller.
pub fn no_caller() -> Error {
    Error::refused(
        "this server was started without an agent or an identity (--agent, or --as), so it cannot write"
            .to_string(),
    )
}

fn pinned_or_reported(
    pinned: Option<String>,
    reported: Option<String>,
) -> (Option<String>, Option<Trust>) {
    match (pinned, reported) {
        (Some(pinned), _) => (Some(pinned), Some(Trust::Configured)),
        (None, Some(reported)) => (Some(reported), Some(Trust::ClientReported)),
        (None, None) => (None, None),
    }
}

/// The author a call by `caller` writes as, with the id its fields give
/// ([`settle_id`] may change it). `model` is the tool call's `model` argument and
/// `client` the MCP client's reported name and version. Reads no file.
pub fn session_author(
    config: &Config,
    caller: Option<&Caller>,
    model: Option<&str>,
    client: Option<&str>,
) -> Result<Author> {
    let caller = match caller {
        Some(caller) => caller,
        None => return Err(no_caller()),
    };
    reach(&config.org, &caller.chain)?;
    let actor = caller.chain.actor();
    let pinned = match actor.kind() {
        IdentityKind::Agent => config.agent(actor.name()),
        _ => None,
    };
    let (kind, pinned_model, pinned_harness) = match pinned {
        Some(agent) => (agent.kind, agent.model, agent.harness),
        None => (AuthorKind::Human, None, None),
    };
    let reported_model = match model {
        Some(model) => one_line(model),
        None => None,
    };
    let reported_harness = match client {
        Some(client) => one_line(client),
        None => None,
    };
    let (model, model_trust) = pinned_or_reported(pinned_model, reported_model);
    let (harness, harness_trust) = pinned_or_reported(pinned_harness, reported_harness);
    let mut owners = BTreeMap::new();
    for identity in caller.chain.identities() {
        if identity.is_agent() {
            let owner = owner_of(&config.org, identity.name())?;
            owners.insert(identity.to_string(), owner.to_string());
        }
    }
    let mut author = Author {
        id: String::new(),
        kind,
        actor: actor.to_string(),
        chain: caller.chain.to_strings(),
        owners,
        identity_trust: caller.trust,
        model,
        model_trust,
        harness,
        harness_trust,
        origin: AuthorOrigin::Record,
    };
    author.id = id_of(&author);
    Ok(author)
}

// ---------------------------------------------------------------------------
// Records on disk
// ---------------------------------------------------------------------------

/// What is at the place of an author record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RecordFile {
    /// Nothing.
    Missing,
    /// A symbolic link, dangling or not: never opened.
    Link,
    /// A file that is no record, with the reason.
    NotARecord(&'static str),
    /// The bytes of a regular file of at most [`MAX_RECORD_BYTES`].
    Bytes(Vec<u8>),
}

/// Reads the record at `path` without following a link and without reading more than
/// a record may hold.
pub fn read_record_file(path: &Path) -> std::io::Result<RecordFile> {
    const TOO_LARGE: &str = "it is too large to be a record";
    let meta = match std::fs::symlink_metadata(path) {
        Ok(meta) => meta,
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(RecordFile::Missing);
            }
            return Err(e);
        }
    };
    if meta.file_type().is_symlink() {
        return Ok(RecordFile::Link);
    }
    if !meta.is_file() {
        return Ok(RecordFile::NotARecord("it is not a regular file"));
    }
    if meta.len() > MAX_RECORD_BYTES {
        return Ok(RecordFile::NotARecord(TOO_LARGE));
    }
    // The file may grow after it was looked at: never read more than one byte past
    // what a record may hold.
    let mut file = std::fs::File::open(path)?;
    let mut bytes: Vec<u8> = Vec::new();
    let mut block = [0u8; 4096];
    loop {
        let n = match file.read(&mut block) {
            Ok(n) => n,
            Err(e) => {
                if e.kind() == std::io::ErrorKind::Interrupted {
                    continue;
                }
                return Err(e);
            }
        };
        if n == 0 {
            break;
        }
        match block.get(..n) {
            Some(read) => bytes.extend_from_slice(read),
            None => break,
        }
        if bytes.len() as u64 > MAX_RECORD_BYTES {
            return Ok(RecordFile::NotARecord(TOO_LARGE));
        }
    }
    Ok(RecordFile::Bytes(bytes))
}

/// The author records of a vault.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Records {
    /// By id.
    pub valid: BTreeMap<String, Author>,
    /// File name and reason, in file-name order.
    pub rejected: Vec<(String, String)>,
}

/// Reads every `*.md` file of `.exograph/authors/`. A missing directory is no records.
pub fn read_records(root: &Root<'_>) -> Result<Records> {
    let dir = match internal_dir(root, &["authors"], false) {
        Ok(dir) => dir,
        // A link where the directory should be: nothing outside the vault is read.
        Err(Error::Refused(_)) => return Ok(Records::default()),
        Err(e) => return Err(e),
    };
    let identities = config_identities(root.config);
    let entries = match read_dir_entered(&dir) {
        Ok(entries) => entries,
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(Records::default());
            }
            return Err(Error::io(format!("list {}", dir.display()), e));
        }
    };
    let mut files: Vec<(String, std::path::PathBuf)> = Vec::new();
    for entry in entries {
        let entry = match entry {
            Ok(entry) => entry,
            Err(e) => return Err(Error::io(format!("list {}", dir.display()), e)),
        };
        let name = match entry.file_name().into_string() {
            Ok(name) => name,
            Err(_) => continue,
        };
        if !name.ends_with(".md") {
            continue;
        }
        let kind = match entry.file_type() {
            Ok(kind) => kind,
            Err(e) => return Err(Error::io(format!("list {}", dir.display()), e)),
        };
        if kind.is_file() {
            files.push((name, entry.path()));
        }
    }
    files.sort();
    let mut records = Records::default();
    for (name, path) in files {
        let stem = name.strip_suffix(".md").unwrap_or(&name);
        let parsed = match read_record_file(&path) {
            Ok(RecordFile::Bytes(bytes)) => parse_record(stem, &bytes),
            Ok(RecordFile::NotARecord(reason)) => Err(reason.to_string()),
            Ok(RecordFile::Link) => Err("it is a symbolic link".to_string()),
            Ok(RecordFile::Missing) => Err("it is no longer there".to_string()),
            Err(e) => Err(format!("it cannot be read: {e}")),
        };
        // An 8-digit id can be made to collide. A record that has the id of an author
        // the config defines, and other fields, would take that author's lines.
        let parsed = match parsed {
            Ok(author) => match collision(&identities, &author) {
                Some(known) => Err(format!(
                    "its id is also the id of {} ({}), whose fields differ",
                    known.actor,
                    known.kind.as_str()
                )),
                None => Ok(author),
            },
            Err(reason) => Err(reason),
        };
        match parsed {
            Ok(author) => {
                records.valid.insert(author.id.clone(), author);
            }
            Err(reason) => records.rejected.push((name, reason)),
        }
    }
    Ok(records)
}

/// Gives `author` the id it writes under in the vault `root` is narrowed to, and the
/// salt of its record if it needs one. An 8-digit id can be made to collide (a second
/// preimage is 2^32 work): when the id of the author's fields is already the record of
/// another author in this vault, or the id of an author the config defines, the author
/// writes under the id of its own salted record there, or a new one. Called under the
/// write lock.
pub fn settle_id<R: RandomSource>(
    root: &Root<'_>,
    author: Author,
    random: &mut R,
) -> Result<(Author, Option<String>)> {
    let mut author = author;
    let dir = match internal_dir(root, &["authors"], false) {
        Ok(dir) => dir,
        // [`ensure_record`] says why.
        Err(Error::Refused(_)) => return Ok((author, None)),
        Err(e) => return Err(e),
    };
    let identities = config_identities(root.config);
    let own = dir.join(format!("{}.md", author.id));
    let taken_by_another = match read_record_file(&own) {
        Ok(RecordFile::Bytes(bytes)) => match parse_record(&author.id, &bytes) {
            Ok(existing) => existing != author,
            Err(_) => false,
        },
        // A file there that is not a valid record was tampered with or damaged: it is
        // never rewritten, and [`ensure_record`] refuses the write.
        Ok(RecordFile::NotARecord(_)) => false,
        // A link there is never opened. A dangling one holds the name: the author
        // takes another id. [`ensure_record`] refuses any other.
        Ok(RecordFile::Link) => std::fs::metadata(&own).is_err(),
        Ok(RecordFile::Missing) => collision(&identities, &author).is_some(),
        Err(_) => std::fs::symlink_metadata(&own).is_ok(),
    };
    if !taken_by_another {
        return Ok((author, None));
    }
    let records = read_records(root)?;
    for record in records.valid.values() {
        if same_fields(record, &author) {
            author.id = record.id.clone();
            return Ok((author, None));
        }
    }
    for _ in 0..8 {
        let salt = random_hex(random, SALT_HEX / 2)?;
        let mut salted = author.clone();
        salted.id = id_of_salted(&author, Some(&salt));
        let free = std::fs::symlink_metadata(dir.join(format!("{}.md", salted.id))).is_err();
        if free && collision(&identities, &salted).is_none() {
            return Ok((salted, Some(salt)));
        }
    }
    Err(Error::internal(format!(
        "no free author id was found for {} in this vault; nothing was written",
        author.actor
    )))
}

/// Writes the record of `author` if the vault has none yet. A record that exists is
/// never rewritten: one that is not this author's, or is not valid, or a link in its
/// place, stops the write.
pub fn ensure_record<R: RandomSource>(
    root: &Root<'_>,
    author: &Author,
    salt: Option<&str>,
    today: NoteDate,
    random: &mut R,
) -> Result<()> {
    let dir = internal_dir(root, &["authors"], true)?;
    let name = format!("{}.md", author.id);
    let path = dir.join(&name);
    let shown = format!("vault/.exograph/authors/{name}");
    match read_record_file(&path) {
        Ok(RecordFile::Link) => {
            return Err(Error::refused(format!(
                "{shown} is a symbolic link; author records are only read and written inside the vault"
            )));
        }
        Ok(RecordFile::NotARecord(reason)) => {
            return Err(Error::internal(format!(
                "the author record {shown} exists and is not valid ({reason}); it is never rewritten, so nothing was written"
            )));
        }
        Ok(RecordFile::Bytes(bytes)) => {
            return match parse_record(&author.id, &bytes) {
                Ok(existing) => {
                    if existing == *author {
                        Ok(())
                    } else {
                        Err(Error::internal(format!(
                            "author id {} collides with the record of another author ({}); nothing was written. Records are never rewritten: if {shown} is not a record the owner trusts, the owner can delete it",
                            author.id, existing.actor
                        )))
                    }
                }
                Err(reason) => Err(Error::internal(format!(
                    "the author record {shown} exists and is not valid ({reason}); it is never rewritten, so nothing was written"
                ))),
            };
        }
        Ok(RecordFile::Missing) => {}
        Err(e) => return Err(Error::io(format!("read {shown}"), e)),
    }
    if let Some(known) = collision(&config_identities(root.config), author) {
        return Err(Error::internal(format!(
            "author id {} is also the id of {} ({}), whose fields differ; a record under it would take that author's lines, so nothing was written",
            author.id,
            known.actor,
            known.kind.as_str()
        )));
    }
    let text = render_record(author, salt, today);
    write_atomically(&path, text.as_bytes(), "author", random)
}
