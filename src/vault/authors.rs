//! Authors (contract 5.1 and 7.5): the immutable records under `.exograph/authors/`,
//! the implicit authors of legacy names, and the author a session writes as.
//!
//! New writes produce version 2 records, whose id hashes the chain, the owners and the
//! identity's trust (`exograph-author/2`). Version 1 records stay valid: their id is
//! checked against their version 1 fields, and they are presented in the version 2
//! shape as a chain of one with `identity_trust: local` ([`present_v1`]).

use std::collections::BTreeMap;
use std::path::PathBuf;

use super::frontmatter::{self, Value, write_scalar};
use super::parse::split_lines;
use crate::access::{Caller, Chain, Identity, IdentityKind, IdentityTrust, owner_of, reach};
use crate::error::{Error, Result};
use crate::mcp::types::{Author, AuthorKind, AuthorOrigin, Trust};
use crate::store::{Config, Root};
use crate::util::{
    AuthorFields, AuthorFieldsV2, NoteDate, author_id, author_id_v2_salted, create_private_dir,
    create_private_dir_all, is_lower_hex, random_hex,
};

/// The agent name of a line that names no one.
pub(crate) const UNKNOWN: &str = "unknown";

/// A record file larger than this is not an author record.
const MAX_RECORD_BYTES: u64 = 64 * 1024;

/// The `owners` line of contract 7.5: `agent=owner` for each agent of the chain that
/// has an owner, in chain order, joined by `; `.
pub(crate) fn owners_line(chain: &[String], owners: &BTreeMap<String, String>) -> String {
    chain
        .iter()
        .filter_map(|id| owners.get(id).map(|owner| format!("{id}={owner}")))
        .collect::<Vec<_>>()
        .join("; ")
}

/// Reads an `owners` line back. `None` when a part is not `agent:<name>=<owner>`.
fn parse_owners(text: &str) -> Option<BTreeMap<String, String>> {
    let mut owners = BTreeMap::new();
    if text.trim().is_empty() {
        return Some(owners);
    }
    for part in text.split(';') {
        let (agent, owner) = part.trim().split_once('=')?;
        let agent = Identity::parse(agent.trim())
            .ok()
            .filter(Identity::is_agent)?;
        let owner = Identity::parse(owner.trim())
            .ok()
            .filter(|o| !o.is_agent())?;
        owners.insert(agent.to_string(), owner.to_string());
    }
    Some(owners)
}

/// The version 2 id of these fields (contract 7.5).
pub(crate) fn id_of(author: &Author) -> String {
    id_of_salted(author, None)
}

/// The number of hex digits of a record's `salt`.
const SALT_HEX: usize = 16;

/// The version 2 id of these fields and, for a record that has one, its `salt`.
fn id_of_salted(author: &Author, salt: Option<&str>) -> String {
    author_id_v2_salted(
        &AuthorFieldsV2 {
            kind: author.kind.as_str(),
            chain: &author.chain.join(" > "),
            owners: &owners_line(&author.chain, &author.owners),
            identity_trust: author.identity_trust.as_str(),
            model: author.model.as_deref(),
            model_trust: author.model_trust.map(|t| t.as_str()),
            harness: author.harness.as_deref(),
            harness_trust: author.harness_trust.map(|t| t.as_str()),
        },
        salt,
    )
}

/// A version 1 author in the version 2 shape: `actor`, `chain` and `owners`.
///
/// The principal's own name is the principal, `person:<name>`. Any other name is an
/// agent, `agent:<name>`, owned by `person:<principal>`: in version 1 the principal
/// answered for every agent of the root. Trust is `local`.
pub(crate) fn present_v1(
    principal: &str,
    agent: &str,
) -> (String, Vec<String>, BTreeMap<String, String>) {
    if agent == principal {
        let actor = Identity::unchecked(IdentityKind::Person, agent).to_string();
        return (actor.clone(), vec![actor], BTreeMap::new());
    }
    let actor = Identity::unchecked(IdentityKind::Agent, agent).to_string();
    let owner = Identity::unchecked(IdentityKind::Person, principal).to_string();
    let owners = [(actor.clone(), owner)].into_iter().collect();
    (actor.clone(), vec![actor], owners)
}

/// The implicit author of a legacy name: the kind `[legacy]` gives it, else the kind of
/// its `[agents]` table (`ai` when the table names none), else `unknown`; no model or
/// harness, and the version 1 id of that name under the root's organisation
/// ([`Config::principal`]).
///
/// No principal answers for every name: a name under `[people]` is that person, any
/// other is `agent:<name>`, and no owner is given, since the line does not record one.
pub(crate) fn implicit_author(config: &Config, name: &str) -> Author {
    let kind = config
        .legacy
        .get(name)
        .copied()
        .or_else(|| config.agents.get(name).map(|a| a.kind))
        .unwrap_or(AuthorKind::Unknown);
    let (actor, chain, owners) = {
        let kind = if config.people.contains_key(name) {
            IdentityKind::Person
        } else {
            IdentityKind::Agent
        };
        let actor = Identity::unchecked(kind, name).to_string();
        (actor.clone(), vec![actor], BTreeMap::new())
    };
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
        actor,
        chain,
        owners,
        identity_trust: IdentityTrust::Local,
        model: None,
        model_trust: None,
        harness: None,
        harness_trust: None,
        origin: AuthorOrigin::Implicit,
    }
}

/// A directory under `<vault>/.exograph` (`parts` are the names below it), reached
/// without passing through a symbolic link below the vault, and created when `create`
/// is set and it is missing.
///
/// `refused` when `.exograph` or a name below it is a symbolic link or is not a
/// directory: the server writes author records and the write log only inside the
/// vault, as it writes notes (`append::locate`), and reads them only from there.
pub(crate) fn internal_dir(root: &Root, parts: &[&str], create: bool) -> Result<PathBuf> {
    let vault = root.vault_dir();
    if create {
        create_private_dir_all(&vault)
            .map_err(|e| Error::io(format!("create {}", vault.display()), e))?;
    }
    internal_dir_in(vault, parts, create)
}

/// [`internal_dir`] of the vault directory `vault`, which exists when `create` is set.
pub(crate) fn internal_dir_in(vault: PathBuf, parts: &[&str], create: bool) -> Result<PathBuf> {
    // The way to the vault may pass through links above its directory (the root,
    // `vaults/`, a kind's directory): where those live is the owner's choice. The vault
    // directory itself is not a link: reads and writes take it from
    // `Root::checked_vault_dir`, and the indexer from `Root::vaults_on_disk`.
    let mut current = std::fs::canonicalize(&vault).unwrap_or(vault);
    let mut shown = String::from("vault");
    for part in std::iter::once(&".exograph").chain(parts) {
        current.push(part);
        shown.push('/');
        shown.push_str(part);
        match std::fs::symlink_metadata(&current) {
            Ok(meta) if meta.file_type().is_symlink() => {
                return Err(Error::refused(format!(
                    "{shown} is a symbolic link; author records and the write log are only read and written inside the vault"
                )));
            }
            Ok(meta) if !meta.is_dir() => {
                return Err(Error::refused(format!("{shown} is not a directory")));
            }
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                if !create {
                    continue;
                }
                match create_private_dir(&current) {
                    Ok(()) => {}
                    Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
                    Err(e) => return Err(Error::io(format!("create {shown}"), e)),
                }
            }
            Err(e) => return Err(Error::io(format!("look at {shown}"), e)),
        }
    }
    Ok(current)
}

/// What is at the name of one author record.
#[derive(Debug, PartialEq)]
pub(crate) enum RecordFile {
    /// Nothing.
    Missing,
    /// A symbolic link. It is not followed.
    Link,
    /// Something that cannot be a record, and why: not a regular file (a named pipe, a
    /// device, a directory), or larger than [`MAX_RECORD_BYTES`]. It is not read.
    NotARecord(&'static str),
    /// The bytes of a regular file of at most [`MAX_RECORD_BYTES`].
    Bytes(Vec<u8>),
}

/// Reads the author record file at `path` (contract 7.5), the one way every reader
/// of a record opens it. A link is not followed, and a file that is not a regular
/// file is not opened, so a link out of the vault is not served and a named pipe does
/// not block the reader. At most [`MAX_RECORD_BYTES`] are read: a larger file is not
/// a record and is not truncated into one.
pub(crate) fn read_record_file(path: &std::path::Path) -> std::io::Result<RecordFile> {
    use std::io::Read;
    const TOO_LARGE: &str = "it is too large to be a record";
    let meta = match std::fs::symlink_metadata(path) {
        Ok(meta) => meta,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(RecordFile::Missing),
        Err(e) => return Err(e),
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
    let mut bytes = Vec::new();
    std::fs::File::open(path)?
        .take(MAX_RECORD_BYTES + 1)
        .read_to_end(&mut bytes)?;
    // The file may have grown since it was looked at.
    if bytes.len() as u64 > MAX_RECORD_BYTES {
        return Ok(RecordFile::NotARecord(TOO_LARGE));
    }
    Ok(RecordFile::Bytes(bytes))
}

/// True when `path` exists and is a symbolic link.
pub(crate) fn is_link(path: &std::path::Path) -> bool {
    std::fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_symlink())
}

/// The fields of an author besides its id and origin, compared one by one: two authors
/// that differ here and share an id are a collision.
pub(crate) fn same_fields(a: &Author, b: &Author) -> bool {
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

/// The authors the config itself defines: the implicit author of every `[legacy]` name
/// and of every `[agents]` name, and each agent as it writes over stdio when the client
/// reports no model and no harness (as itself, `--as agent:<name>`).
pub(crate) fn config_identities(root: &Root) -> Vec<Author> {
    let config = &root.config;
    let mut found: Vec<Author> = Vec::new();
    for name in config.legacy.keys().chain(config.agents.keys()) {
        found.push(implicit_author(config, name));
    }
    for name in config.agents.keys() {
        let Ok(caller) = crate::access::caller_from_agent_flag(config, name) else {
            continue;
        };
        if let Ok(author) = session_author_impl(root, Some(&caller), None, None) {
            found.push(author);
        }
    }
    found
}

/// The identity among `known` that has the id of `candidate` and other fields: the one
/// `candidate` would be taken for.
pub(crate) fn collision<'a>(known: &'a [Author], candidate: &Author) -> Option<&'a Author> {
    known
        .iter()
        .find(|k| k.id == candidate.id && !same_fields(k, candidate))
}

/// Reads one author record. `stem` is the file name without `.md`. The error says why
/// the record is rejected.
pub(crate) fn parse_record(stem: &str, bytes: &[u8]) -> std::result::Result<Author, String> {
    let text = String::from_utf8_lossy(bytes);
    let lines = split_lines(&text);
    let front = frontmatter::parse(&lines);
    if front.lines == 0 {
        return Err("it has no frontmatter".into());
    }
    let get = |key: &str| -> Option<String> {
        match front.values.get(key) {
            Some(Value::Scalar(s)) if !s.is_empty() => Some(s.clone()),
            _ => None,
        }
    };
    let need = |key: &str| get(key).ok_or_else(|| format!("it has no {key}"));
    if get("type").as_deref() != Some("author") {
        return Err("its type is not author".into());
    }
    let id = need("id")?;
    if id.len() != 8 || !is_lower_hex(&id) {
        return Err(format!("its id {id:?} is not 8 lowercase hex digits"));
    }
    if id != stem {
        return Err(format!("its id {id} is not its file name"));
    }
    let kind = need("kind")?;
    let kind = AuthorKind::parse(&kind).ok_or_else(|| format!("its kind {kind:?} is not one"))?;
    let trust = |key: &str| -> std::result::Result<Option<Trust>, String> {
        match get(key) {
            None => Ok(None),
            Some(t) => Trust::parse(&t)
                .map(Some)
                .ok_or_else(|| format!("its {key} {t:?} is not a trust label")),
        }
    };
    let model = get("model");
    let model_trust = trust("model_trust")?;
    let harness = get("harness");
    let harness_trust = trust("harness_trust")?;
    let salt = get("salt");
    if let Some(salt) = &salt
        && (salt.len() != SALT_HEX || !is_lower_hex(salt))
    {
        return Err(format!(
            "its salt {salt:?} is not {SALT_HEX} lowercase hex digits"
        ));
    }

    if get("chain").is_none() {
        if salt.is_some() {
            return Err("it has both the version 1 fields and a salt".into());
        }
        // Version 1: principal and agent, hashed as `exograph-author/1`.
        let principal = need("principal")?;
        let agent = need("agent")?;
        let computed = author_id(&AuthorFields {
            kind: kind.as_str(),
            principal: &principal,
            agent: &agent,
            model: model.as_deref(),
            model_trust: model_trust.map(|t| t.as_str()),
            harness: harness.as_deref(),
            harness_trust: harness_trust.map(|t| t.as_str()),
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
        if get(old).is_some() {
            return Err(format!("it has both chain and the version 1 field {old}"));
        }
    }
    let chain_text = need("chain")?;
    let chain = Chain::parse(&chain_text)
        .map_err(|e| format!("its chain {chain_text:?} is not one: {e}"))?;
    let chain_strings = chain.to_strings();
    let owners_text = get("owners").unwrap_or_default();
    let owners = parse_owners(&owners_text)
        .ok_or_else(|| format!("its owners {owners_text:?} are not agent=owner pairs"))?;
    if let Some(stray) = owners.keys().find(|agent| !chain_strings.contains(agent)) {
        return Err(format!(
            "its owners name {stray}, which is not in its chain"
        ));
    }
    let identity_trust = need("identity_trust")?;
    let identity_trust = IdentityTrust::parse(&identity_trust).ok_or_else(|| {
        format!("its identity_trust {identity_trust:?} is not credential or local")
    })?;
    let actor = chain.actor().to_string();
    if let Some(given) = get("actor")
        && given != actor
    {
        return Err(format!(
            "its actor {given} is not the last identity of its chain, {actor}"
        ));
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

/// The text of a version 2 author record, in the field order of contract 7.5. An
/// empty `owners` (a person acting alone) is left out, and so is an absent `salt`.
pub(crate) fn render_record(author: &Author, salt: Option<&str>, created: NoteDate) -> String {
    let mut out = String::from("---\ntype: author\n");
    let mut field = |key: &str, value: &str| {
        out.push_str(&format!("{key}: {}\n", write_scalar(value)));
    };
    field("id", &author.id);
    field("kind", author.kind.as_str());
    field("actor", &author.actor);
    field("chain", &author.chain.join(" > "));
    let owners = owners_line(&author.chain, &author.owners);
    if !owners.is_empty() {
        field("owners", &owners);
    }
    field("identity_trust", author.identity_trust.as_str());
    if let Some(model) = &author.model {
        field("model", model);
    }
    if let Some(trust) = author.model_trust {
        field("model_trust", trust.as_str());
    }
    if let Some(harness) = &author.harness {
        field("harness", harness);
    }
    if let Some(trust) = author.harness_trust {
        field("harness_trust", trust.as_str());
    }
    if let Some(salt) = salt {
        field("salt", salt);
    }
    field("created", &created.to_string());
    out.push_str("---\n");
    out
}

/// The author records of a vault.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct Records {
    /// By id.
    pub valid: BTreeMap<String, Author>,
    /// File name and reason, in file-name order.
    pub rejected: Vec<(String, String)>,
}

/// Reads every `*.md` file of `.exograph/authors/`. A record whose id does not match
/// its fields is rejected. A missing directory holds no records.
pub(crate) fn read_records(root: &Root) -> Result<Records> {
    let dir = match internal_dir(root, &["authors"], false) {
        Ok(dir) => dir,
        // A link where the directory should be: nothing outside the vault is read.
        Err(Error::Refused(_)) => return Ok(Records::default()),
        Err(e) => return Err(e),
    };
    let identities = config_identities(root);
    let listing = |e| Error::io(format!("list {}", dir.display()), e);
    let entries = match crate::util::read_dir_entered(&dir) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Records::default()),
        Err(e) => return Err(listing(e)),
    };
    let mut files: Vec<(String, PathBuf)> = Vec::new();
    for entry in entries {
        let entry = entry.map_err(listing)?;
        let Ok(name) = entry.file_name().into_string() else {
            continue;
        };
        if name.ends_with(".md") && entry.file_type().map_err(listing)?.is_file() {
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
        let parsed = parsed.and_then(|author| match collision(&identities, &author) {
            Some(known) => Err(format!(
                "its id is also the id of {} ({}), whose fields differ",
                known.actor,
                known.kind.as_str()
            )),
            None => Ok(author),
        });
        match parsed {
            Ok(author) => {
                records.valid.insert(author.id.clone(), author);
            }
            Err(reason) => records.rejected.push((name, reason)),
        }
    }
    Ok(records)
}

/// One line of text from a client, safe to put in a record: control characters become
/// spaces, runs of whitespace collapse. `None` when nothing is left.
fn one_line(value: &str) -> Option<String> {
    let cleaned: String = value
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let cleaned = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    (!cleaned.is_empty()).then_some(cleaned)
}

/// The refusal of a write by a session that has no caller.
pub(crate) fn no_caller() -> Error {
    Error::refused(
        "this server was started without an agent or an identity (--agent, or --as), so it cannot write",
    )
}

/// The author a write by `caller` gets (contract 7.5). `refused` when there is no
/// caller, or when its chain reaches nothing ([`reach`]).
///
/// `kind`, `model` and `harness` come from the actor: an agent's `[agents]` table; a
/// person is `human` with nothing pinned.
pub(crate) fn session_author_impl(
    root: &Root,
    caller: Option<&Caller>,
    model: Option<&str>,
    client: Option<&str>,
) -> Result<Author> {
    let Some(caller) = caller else {
        return Err(no_caller());
    };
    let config = &root.config;
    reach(config, &caller.chain)?;
    let actor = caller.chain.actor();
    let pinned = match actor.kind() {
        IdentityKind::Agent => config.agents.get(actor.name()),
        _ => None,
    };
    let kind = pinned.map_or(AuthorKind::Human, |a| a.kind);
    let pinned_model = pinned.and_then(|a| a.model.clone());
    let pinned_harness = pinned.and_then(|a| a.harness.clone());
    let (model, model_trust) = match (pinned_model, model.and_then(one_line)) {
        (Some(pinned), _) => (Some(pinned), Some(Trust::Configured)),
        (None, Some(reported)) => (Some(reported), Some(Trust::ClientReported)),
        (None, None) => (None, None),
    };
    let (harness, harness_trust) = match (pinned_harness, client.and_then(one_line)) {
        (Some(pinned), _) => (Some(pinned), Some(Trust::Configured)),
        (None, Some(reported)) => (Some(reported), Some(Trust::ClientReported)),
        (None, None) => (None, None),
    };
    let mut owners = BTreeMap::new();
    for agent in caller.chain.identities().iter().filter(|i| i.is_agent()) {
        owners.insert(
            agent.to_string(),
            owner_of(config, agent.name())?.to_string(),
        );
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

/// The id a write by `author` goes under in this vault, and the salt of a record still
/// to be written under it (contract 7.5). Called under the write lock.
///
/// The id of the author's fields, unless another record already holds it: an author
/// id has 32 bits, and `model` and `harness` are the client's to choose, so a record of
/// someone else may have been made to take it first. Then the author's own salted
/// record, found by its fields, if it wrote here before; else a new salted id. A salt
/// is 64 random bits, so no one can take that id ahead of the author.
pub(crate) fn settle_id(root: &Root, mut author: Author) -> Result<(Author, Option<String>)> {
    let dir = match internal_dir(root, &["authors"], false) {
        Ok(dir) => dir,
        // [`ensure_record`] says why.
        Err(Error::Refused(_)) => return Ok((author, None)),
        Err(e) => return Err(e),
    };
    let identities = config_identities(root);
    let free = |id: &str| -> bool {
        let path = dir.join(format!("{id}.md"));
        std::fs::symlink_metadata(&path).is_err()
    };
    let own = dir.join(format!("{}.md", author.id));
    let taken_by_another = match read_record_file(&own) {
        Ok(RecordFile::Bytes(bytes)) => {
            parse_record(&author.id, &bytes).is_ok_and(|existing| existing != author)
        }
        // A file there that is not a valid record was tampered with or damaged: it is
        // never rewritten, and [`ensure_record`] refuses the write, as before.
        Ok(RecordFile::NotARecord(_)) => false,
        // A link there is never opened. A dangling one holds the name: the author takes
        // another id. [`ensure_record`] refuses any other.
        Ok(RecordFile::Link) => std::fs::metadata(&own).is_err(),
        Ok(RecordFile::Missing) => collision(&identities, &author).is_some(),
        Err(_) => !free(&author.id),
    };
    if !taken_by_another {
        return Ok((author, None));
    }
    let records = read_records(root)?;
    if let Some(mine) = records
        .valid
        .values()
        .find(|record| same_fields(record, &author))
    {
        author.id = mine.id.clone();
        return Ok((author, None));
    }
    for _ in 0..8 {
        let salt = random_hex(SALT_HEX / 2)
            .map_err(|e| Error::internal(format!("the system's random source failed: {e}")))?;
        let mut salted = author.clone();
        salted.id = id_of_salted(&author, Some(&salt));
        if free(&salted.id) && collision(&identities, &salted).is_none() {
            return Ok((salted, Some(salt)));
        }
    }
    Err(Error::internal(format!(
        "no free author id was found for {} in this vault; nothing was written",
        author.actor
    )))
}

/// Writes the record of `author` if it does not exist yet, with `salt` when
/// [`settle_id`] gave one. An existing record is never rewritten: one with the same
/// fields is left as it is, and one with other fields, or one that does not validate,
/// is an error (an id collision).
pub(crate) fn ensure_record(
    root: &Root,
    author: &Author,
    salt: Option<&str>,
    today: NoteDate,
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
                Ok(existing) if existing == *author => Ok(()),
                Ok(existing) => Err(Error::internal(format!(
                    "author id {} collides with the record of another author ({}); nothing was written. Records are never rewritten: if {shown} is not a record the owner trusts, the owner can delete it",
                    author.id, existing.actor
                ))),
                Err(reason) => Err(Error::internal(format!(
                    "the author record {shown} exists and is not valid ({reason}); it is never rewritten, so nothing was written"
                ))),
            };
        }
        Ok(RecordFile::Missing) => {}
        Err(e) => return Err(Error::io(format!("read {shown}"), e)),
    }
    if let Some(known) = collision(&config_identities(root), author) {
        return Err(Error::internal(format!(
            "author id {} is also the id of {} ({}), whose fields differ; a record under it would take that author's lines, so nothing was written",
            author.id,
            known.actor,
            known.kind.as_str()
        )));
    }
    let text = render_record(author, salt, today);
    debug_assert_eq!(
        parse_record(&author.id, text.as_bytes()).as_ref(),
        Ok(author)
    );
    super::append::write_atomically(&path, text.as_bytes(), "author")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit::TestRoot;

    /// The version 1 record of contract 5.1.
    const EXAMPLE: &str = "---\ntype: author\nid: 015ee0e9\nkind: ai\nprincipal: alex\nagent: claude-code\nmodel: anthropic/claude-fable-5-2\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: 2026-11-30\n---\n";

    /// The version 2 record of contract 7.5.
    const EXAMPLE_V2: &str = "---\ntype: author\nid: 6907aef2\nkind: ai\nactor: agent:review-bot\nchain: person:alice > agent:alice-assistant > agent:review-bot\nowners: agent:alice-assistant=person:alice; agent:review-bot=team:platform\nidentity_trust: credential\nmodel: anthropic/claude-opus-5-5\nmodel_trust: client-reported\nharness: claude-code 2.1.334\nharness_trust: client-reported\ncreated: 2026-11-09\n---\n";

    /// The organisation of `eval/compare/facts.py`.
    const ORG: &str = "schema = 2\norganisation = \"larkspur\"\n[people.alice]\nteams = [\"platform\"]\n[people.bob]\n[agents.juno]\nowner = \"team:platform\"\nteams = [\"platform\"]\n[agents.review-bot]\nowner = \"team:platform\"\nteams = [\"platform\"]\n[agents.alice-assistant]\nowner = \"person:alice\"\n";

    fn map(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs
            .iter()
            .map(|(a, b)| (a.to_string(), b.to_string()))
            .collect()
    }

    /// [`EXAMPLE`] as it is presented: a chain of one, owned by the principal.
    fn example() -> Author {
        Author {
            id: "015ee0e9".into(),
            kind: AuthorKind::Ai,
            actor: "agent:claude-code".into(),
            chain: vec!["agent:claude-code".into()],
            owners: map(&[("agent:claude-code", "person:alex")]),
            identity_trust: IdentityTrust::Local,
            model: Some("anthropic/claude-fable-5-2".into()),
            model_trust: Some(Trust::ClientReported),
            harness: Some("claude-code 2.1.332".into()),
            harness_trust: Some(Trust::ClientReported),
            origin: AuthorOrigin::Record,
        }
    }

    fn example_v2() -> Author {
        Author {
            id: "6907aef2".into(),
            kind: AuthorKind::Ai,
            actor: "agent:review-bot".into(),
            chain: vec![
                "person:alice".into(),
                "agent:alice-assistant".into(),
                "agent:review-bot".into(),
            ],
            owners: map(&[
                ("agent:alice-assistant", "person:alice"),
                ("agent:review-bot", "team:platform"),
            ]),
            identity_trust: IdentityTrust::Credential,
            model: Some("anthropic/claude-opus-5-5".into()),
            model_trust: Some(Trust::ClientReported),
            harness: Some("claude-code 2.1.334".into()),
            harness_trust: Some(Trust::ClientReported),
            origin: AuthorOrigin::Record,
        }
    }

    fn date(s: &str) -> NoteDate {
        NoteDate::parse(s).unwrap()
    }

    /// The caller a name gives on a test root: the person of that name, else the agent
    /// acting for `person:alex` ([`crate::store::testkit::caller`]).
    fn caller(root: &Root, who: &str) -> Caller {
        crate::store::testkit::caller(root, Some(who)).unwrap()
    }

    #[test]
    fn the_contract_record_reads_and_writes_byte_for_byte() {
        // Version 2 (contract 7.5): read, written and hashed exactly.
        assert_eq!(
            parse_record("6907aef2", EXAMPLE_V2.as_bytes()),
            Ok(example_v2())
        );
        assert_eq!(
            render_record(&example_v2(), None, date("2026-11-09")),
            EXAMPLE_V2
        );
        assert_eq!(id_of(&example_v2()), "6907aef2");
        assert_eq!(example_v2().actor_name(), "review-bot");
        assert_eq!(example_v2().for_whom_name(), "alice");
        // Version 1 (contract 5.1): still valid, read as a chain of one.
        assert_eq!(parse_record("015ee0e9", EXAMPLE.as_bytes()), Ok(example()));
    }

    #[test]
    fn a_human_record_has_no_model() {
        // Version 1: the principal's own name is the principal.
        let v1 = "---\ntype: author\nid: 2911fed2\nkind: human\nprincipal: alex\nagent: alex\ncreated: 2026-12-02\n---\n";
        let human = parse_record("2911fed2", v1.as_bytes()).unwrap();
        assert_eq!(human.chain, ["person:alex"]);
        assert_eq!(
            (human.actor.as_str(), human.kind),
            ("person:alex", AuthorKind::Human)
        );
        assert!(human.owners.is_empty());
        assert_eq!(human.identity_trust, IdentityTrust::Local);
        // Version 2: a person alone has no owners line.
        let mut person = Author {
            id: String::new(),
            kind: AuthorKind::Human,
            actor: "person:alice".into(),
            chain: vec!["person:alice".into()],
            owners: BTreeMap::new(),
            identity_trust: IdentityTrust::Local,
            model: None,
            model_trust: None,
            harness: None,
            harness_trust: None,
            origin: AuthorOrigin::Record,
        };
        person.id = id_of(&person);
        let text = render_record(&person, None, date("2026-12-03"));
        assert_eq!(
            text,
            format!(
                "---\ntype: author\nid: {}\nkind: human\nactor: person:alice\nchain: person:alice\nidentity_trust: local\ncreated: 2026-12-03\n---\n",
                person.id
            )
        );
        assert_eq!(parse_record(&person.id, text.as_bytes()), Ok(person));
    }

    #[test]
    fn records_that_do_not_validate_are_rejected() {
        let reject = |stem: &str, text: &str| parse_record(stem, text.as_bytes()).unwrap_err();
        assert!(reject("015ee0e9", "no frontmatter").contains("frontmatter"));
        assert!(
            reject("015ee0e9", &EXAMPLE.replace("type: author", "type: note")).contains("type")
        );
        assert!(reject("deadbeef", EXAMPLE).contains("file name"));
        // Any edited field changes the id the fields give, in either version.
        for (from, to) in [
            ("kind: ai", "kind: human"),
            ("principal: alex", "principal: sam"),
            ("agent: claude-code", "agent: claude"),
            ("claude-fable-5-2", "claude-fable-6"),
            ("model_trust: client-reported", "model_trust: configured"),
            ("2.1.332", "2.1.333"),
            ("harness_trust: client-reported\n", ""),
        ] {
            let reason = reject("015ee0e9", &EXAMPLE.replace(from, to));
            assert!(reason.contains("does not match"), "{from}: {reason}");
        }
        for (from, to) in [
            ("kind: ai", "kind: mixed"),
            (
                "chain: person:alice > agent:alice-assistant > agent:review-bot",
                "chain: person:bob > agent:alice-assistant > agent:review-bot",
            ),
            (
                "agent:review-bot=team:platform",
                "agent:review-bot=person:alice",
            ),
            ("identity_trust: credential", "identity_trust: local"),
            ("claude-opus-5-5", "claude-opus-6"),
            ("2.1.334", "2.1.335"),
        ] {
            let reason = reject("6907aef2", &EXAMPLE_V2.replace(from, to));
            assert!(reason.contains("does not match"), "{from}: {reason}");
        }
        // The actor is not hashed, and must be the chain's last identity.
        assert!(
            reject(
                "6907aef2",
                &EXAMPLE_V2.replace("actor: agent:review-bot", "actor: agent:juno")
            )
            .contains("last identity")
        );
        assert!(
            parse_record(
                "6907aef2",
                EXAMPLE_V2
                    .replace("actor: agent:review-bot\n", "")
                    .as_bytes()
            )
            .is_ok(),
            "an absent actor is implied"
        );
        assert!(
            reject(
                "6907aef2",
                &EXAMPLE_V2.replace("person:alice > ", "team:x > ")
            )
            .contains("chain")
        );
        assert!(
            reject(
                "6907aef2",
                &EXAMPLE_V2.replace("agent:review-bot=", "agent:juno=")
            )
            .contains("not in its chain")
        );
        assert!(
            reject(
                "6907aef2",
                &EXAMPLE_V2.replace("; agent:review-bot", "; review-bot")
            )
            .contains("owners")
        );
        assert!(
            reject("6907aef2", &EXAMPLE_V2.replace("credential", "trusted"))
                .contains("identity_trust")
        );
        assert!(
            reject(
                "6907aef2",
                &EXAMPLE_V2.replace("kind: ai\n", "kind: ai\nprincipal: alex\n")
            )
            .contains("version 1")
        );
        assert!(reject("015ee0e9", &EXAMPLE.replace("kind: ai", "kind: robot")).contains("kind"));
        assert!(
            reject("015ee0e9", &EXAMPLE.replace("client-reported", "guessed")).contains("trust")
        );
        assert!(
            reject("015ee0e9", &EXAMPLE.replace("principal: alex\n", "")).contains("principal")
        );
        assert!(reject("015EE0E9", &EXAMPLE.replace("015ee0e9", "015EE0E9")).contains("hex"));
        // The created date is not part of the id.
        assert!(
            parse_record(
                "015ee0e9",
                EXAMPLE.replace("2026-11-30", "2020-01-01").as_bytes()
            )
            .is_ok()
        );
        assert!(
            parse_record(
                "6907aef2",
                EXAMPLE_V2.replace("2026-11-09", "2020-01-01").as_bytes()
            )
            .is_ok()
        );
        assert!(parse_record("015ee0e9", &[0xff, 0xfe]).is_err());
    }

    #[test]
    fn values_that_need_quoting_round_trip() {
        let mut author = example_v2();
        author.harness = Some("odd: harness #1 \"beta\"".into());
        author.model = Some("12345".into());
        author.id = id_of(&author);
        let text = render_record(&author, None, date("2026-11-30"));
        assert_eq!(parse_record(&author.id, text.as_bytes()), Ok(author));
    }

    #[test]
    fn implicit_authors_follow_the_legacy_table() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n[people.alex]\n[legacy]\nclaude = \"ai\"\nalex = \"human\"\n",
        );
        let config = &t.root.config;
        let alex = implicit_author(config, "alex");
        assert_eq!(alex.kind, AuthorKind::Human);
        assert_eq!(
            alex.id, "2911fed2",
            "the id a version 1 record of the same fields has"
        );
        assert_eq!(alex.origin, AuthorOrigin::Implicit);
        assert_eq!(alex.chain, ["person:alex"]);
        let claude = implicit_author(config, "claude");
        assert_eq!(
            (claude.kind, claude.actor.as_str()),
            (AuthorKind::Ai, "agent:claude")
        );
        assert!(claude.owners.is_empty(), "the line records no owner");
        assert_eq!(claude.for_whom_name(), "claude");
        assert_eq!(claude.model, None);
        let stranger = implicit_author(config, "gpt");
        assert_eq!(stranger.kind, AuthorKind::Unknown);
        assert_eq!(implicit_author(config, UNKNOWN).kind, AuthorKind::Unknown);
        assert_ne!(stranger.id, claude.id);

        // People are people, other names agents, and no owner is guessed.
        let v2 = Config::parse(ORG).unwrap();
        let alice = implicit_author(&v2, "alice");
        assert_eq!(
            (alice.actor.as_str(), alice.owners.len()),
            ("person:alice", 0)
        );
        let juno = implicit_author(&v2, "juno");
        assert_eq!((juno.actor.as_str(), juno.owners.len()), ("agent:juno", 0));
    }

    #[test]
    fn implicit_authors_take_their_kind_from_the_agents_table() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n[people.alex]\n[legacy]\nboth = \"human\"\n\n\
             [agents.claude-code]\nowner = \"person:alex\"\n\n\
             [agents.desk]\nkind = \"human\"\nowner = \"person:alex\"\n\n\
             [agents.both]\nowner = \"person:alex\"\n",
        );
        let config = &t.root.config;
        // The frontmatter author of a note `note_append` created is its agent.
        assert_eq!(implicit_author(config, "claude-code").kind, AuthorKind::Ai);
        assert_eq!(implicit_author(config, "desk").kind, AuthorKind::Human);
        // `[legacy]` still decides a name it lists.
        assert_eq!(implicit_author(config, "both").kind, AuthorKind::Human);
        assert_eq!(implicit_author(config, "gpt").kind, AuthorKind::Unknown);
        let v2 = Config::parse(ORG).unwrap();
        assert_eq!(implicit_author(&v2, "juno").kind, AuthorKind::Ai);
        assert_eq!(implicit_author(&v2, "alice").kind, AuthorKind::Unknown);
    }

    #[test]
    fn the_session_author_and_its_trust_labels() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n\n[agents.pinned]\nkind = \"human\"\nowner = \"person:alex\"\nmodel = \"anthropic/claude-fable-5-2\"\nharness = \"house-harness\"\n",
        );
        let root = &t.root;
        // Nothing pinned: the client's own report, labelled as such.
        let reported = session_author_impl(
            root,
            Some(&caller(root, "claude-code")),
            Some("anthropic/claude-fable-5-2"),
            Some("claude-code 2.1.332"),
        )
        .unwrap();
        assert_eq!(reported.chain, ["person:alex", "agent:claude-code"]);
        assert_eq!(reported.actor, "agent:claude-code");
        assert_eq!(
            reported.owners,
            map(&[("agent:claude-code", "person:alex")])
        );
        assert_eq!(reported.identity_trust, IdentityTrust::Local);
        assert_eq!(reported.model_trust, Some(Trust::ClientReported));
        assert_eq!(reported.harness_trust, Some(Trust::ClientReported));
        assert_eq!(reported.id, id_of(&reported));
        // Pinned in the config: configured, and the client's report is ignored.
        let pinned = session_author_impl(
            root,
            Some(&caller(root, "pinned")),
            Some("other/model"),
            Some("x 1"),
        )
        .unwrap();
        assert_eq!(pinned.kind, AuthorKind::Human, "the kind of its table");
        assert_eq!(pinned.model.as_deref(), Some("anthropic/claude-fable-5-2"));
        assert_eq!(pinned.model_trust, Some(Trust::Configured));
        assert_eq!(pinned.harness.as_deref(), Some("house-harness"));
        assert_eq!(pinned.harness_trust, Some(Trust::Configured));
        assert_eq!(pinned.id, id_of(&pinned));
        // Nothing known: absent, with no trust label. A person is a person alone.
        let bare = session_author_impl(root, Some(&caller(root, "alex")), None, None).unwrap();
        assert_eq!(bare.chain, ["person:alex"]);
        assert_eq!(bare.kind, AuthorKind::Human);
        assert!(bare.owners.is_empty());
        assert_eq!((bare.model.clone(), bare.model_trust), (None, None));
        assert_eq!((bare.harness.clone(), bare.harness_trust), (None, None));
        // A client cannot put a line break into a record.
        let odd = session_author_impl(
            root,
            Some(&caller(root, "claude-code")),
            None,
            Some("evil\nkind: human\t1"),
        )
        .unwrap();
        assert_eq!(odd.harness.as_deref(), Some("evil kind: human 1"));
        // Not listed, or no caller at all: refused.
        let stranger = Caller::local(Chain::parse("person:alex > agent:stranger").unwrap());
        for c in [None, Some(&stranger)] {
            let err = session_author_impl(root, c, None, None).unwrap_err();
            assert_eq!(err.code(), "refused", "{c:?}");
        }
    }

    /// The author of contract 7.5, as a session over HTTP would write it.
    #[test]
    fn the_session_author_of_a_chain_is_the_contract_example() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(tmp.path().join("root"), ORG);
        let caller = Caller {
            chain: Chain::parse("person:alice > agent:alice-assistant > agent:review-bot").unwrap(),
            trust: IdentityTrust::Credential,
            credential: Some("c0ffee".into()),
        };
        let author = session_author_impl(
            &t.root,
            Some(&caller),
            Some("anthropic/claude-opus-5-5"),
            Some("claude-code 2.1.334"),
        )
        .unwrap();
        assert_eq!(author, example_v2());
        // Over stdio the same chain is another author.
        let local = Caller::local(caller.chain.clone());
        let author = session_author_impl(&t.root, Some(&local), None, None).unwrap();
        assert_ne!(author.id, "6907aef2");
        // A chain that reaches nothing has no author.
        let bob = Caller::local(Chain::parse("person:bob > agent:juno").unwrap());
        assert_eq!(
            session_author_impl(&t.root, Some(&bob), None, None)
                .unwrap_err()
                .code(),
            "refused"
        );
    }

    #[test]
    fn a_record_is_written_once_and_never_rewritten() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let path = root.authors_dir().join("6907aef2.md");
        ensure_record(&root, &example_v2(), None, date("2026-11-09")).unwrap();
        assert_eq!(std::fs::read_to_string(&path).unwrap(), EXAMPLE_V2);
        // A later write by the same author leaves the file alone, date included.
        ensure_record(&root, &example_v2(), None, date("2027-01-01")).unwrap();
        assert_eq!(std::fs::read_to_string(&path).unwrap(), EXAMPLE_V2);
        // A version 1 record beside it is read too.
        std::fs::write(root.authors_dir().join("015ee0e9.md"), EXAMPLE).unwrap();

        let records = read_records(&root).unwrap();
        assert_eq!(records.valid.len(), 2);
        assert_eq!(records.valid["6907aef2"], example_v2());
        assert_eq!(records.valid["015ee0e9"], example());
        assert!(records.rejected.is_empty());

        // A record that does not validate is counted, and is not replaced by a write.
        std::fs::remove_file(root.authors_dir().join("015ee0e9.md")).unwrap();
        std::fs::write(&path, EXAMPLE_V2.replace("kind: ai", "kind: human")).unwrap();
        std::fs::write(root.authors_dir().join("notes.txt"), "not a record").unwrap();
        std::fs::write(root.authors_dir().join("zzzzzzzz.md"), "junk").unwrap();
        let records = read_records(&root).unwrap();
        assert!(records.valid.is_empty());
        assert_eq!(
            records
                .rejected
                .iter()
                .map(|(n, _)| n.as_str())
                .collect::<Vec<_>>(),
            ["6907aef2.md", "zzzzzzzz.md"]
        );
        let err = ensure_record(&root, &example_v2(), None, date("2026-11-09")).unwrap_err();
        assert!(err.to_string().contains("never rewritten"), "{err}");
        assert!(
            std::fs::read_to_string(&path)
                .unwrap()
                .contains("kind: human")
        );
    }

    #[test]
    fn a_salted_record_reads_back_and_its_salt_is_hashed() {
        let salt = "0123456789abcdef";
        let mut author = example_v2();
        author.id = id_of_salted(&author, Some(salt));
        assert_ne!(author.id, "6907aef2");
        let text = render_record(&author, Some(salt), date("2026-11-09"));
        assert!(
            text.contains("\nsalt: 0123456789abcdef\ncreated: "),
            "{text}"
        );
        assert_eq!(
            parse_record(&author.id, text.as_bytes()),
            Ok(author.clone())
        );
        // Another salt, a salt that is not 16 hex digits, or no salt: the id no longer
        // matches, or the record is not one.
        for bad in [
            text.replace(salt, "fedcba9876543210"),
            text.replace(salt, "0123"),
            text.replace("salt: 0123456789abcdef\n", ""),
        ] {
            assert!(parse_record(&author.id, bad.as_bytes()).is_err(), "{bad}");
        }
        // Version 1 records never had one.
        let v1 = EXAMPLE.replace("created:", "salt: 0123456789abcdef\ncreated:");
        assert!(parse_record("015ee0e9", v1.as_bytes()).is_err());
    }

    #[test]
    fn a_record_file_is_read_only_when_it_is_a_small_regular_file() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let file = dir.join("6907aef2.md");
        std::fs::write(&file, EXAMPLE_V2).unwrap();
        assert_eq!(
            read_record_file(&file).unwrap(),
            RecordFile::Bytes(EXAMPLE_V2.as_bytes().to_vec())
        );
        assert_eq!(
            read_record_file(&dir.join("00000000.md")).unwrap(),
            RecordFile::Missing
        );
        // A file of exactly the limit is read; one byte more is not a record.
        let full = dir.join("full.md");
        std::fs::write(&full, vec![b'x'; MAX_RECORD_BYTES as usize]).unwrap();
        assert!(
            matches!(read_record_file(&full).unwrap(), RecordFile::Bytes(b) if b.len() == MAX_RECORD_BYTES as usize)
        );
        let large = dir.join("large.md");
        std::fs::write(&large, vec![b'x'; MAX_RECORD_BYTES as usize + 1]).unwrap();
        assert_eq!(
            read_record_file(&large).unwrap(),
            RecordFile::NotARecord("it is too large to be a record")
        );
        assert_eq!(
            read_record_file(dir).unwrap(),
            RecordFile::NotARecord("it is not a regular file")
        );
    }

    #[cfg(unix)]
    #[test]
    fn a_record_file_that_is_a_link_or_a_pipe_is_not_opened() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let file = dir.join("6907aef2.md");
        std::fs::write(&file, EXAMPLE_V2).unwrap();
        let link = dir.join("link.md");
        std::os::unix::fs::symlink(&file, &link).unwrap();
        assert_eq!(read_record_file(&link).unwrap(), RecordFile::Link);
        // Opening a named pipe for reading would block until a writer comes.
        let pipe = dir.join("pipe.md");
        let made = std::process::Command::new("mkfifo")
            .arg(&pipe)
            .status()
            .unwrap();
        assert!(made.success());
        assert_eq!(
            read_record_file(&pipe).unwrap(),
            RecordFile::NotARecord("it is not a regular file")
        );
    }

    /// A write by an author whose record name holds a named pipe, or a file too large to
    /// be a record, answers without reading it, and the record is not rewritten.
    #[cfg(unix)]
    #[test]
    fn a_write_does_not_open_a_pipe_or_read_a_large_file_at_its_record() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let path = internal_dir(&root, &["authors"], true)
            .unwrap()
            .join("6907aef2.md");
        let made = std::process::Command::new("mkfifo")
            .arg(&path)
            .status()
            .unwrap();
        assert!(made.success());
        let (settled, salt) = settle_id(&root, example_v2()).unwrap();
        assert_eq!((settled.id.as_str(), salt), ("6907aef2", None));
        let err = ensure_record(&root, &settled, None, date("2026-11-09")).unwrap_err();
        assert!(err.to_string().contains("not a regular file"), "{err}");

        std::fs::remove_file(&path).unwrap();
        std::fs::write(&path, vec![b'x'; MAX_RECORD_BYTES as usize + 1]).unwrap();
        let err = ensure_record(&root, &example_v2(), None, date("2026-11-09")).unwrap_err();
        assert!(err.to_string().contains("too large"), "{err}");
        assert_eq!(
            std::fs::metadata(&path).unwrap().len(),
            MAX_RECORD_BYTES + 1
        );
        let records = read_records(&root).unwrap();
        assert_eq!(
            records.rejected,
            [(
                "6907aef2.md".to_string(),
                "it is too large to be a record".to_string()
            )]
        );
    }

    /// A link at the writer's own record is never opened: the write is refused, unless
    /// the link dangles, when the writer takes a salted id beside it.
    #[cfg(unix)]
    #[test]
    fn a_link_at_the_writers_record_is_refused_unless_it_dangles() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let root = t.vault();
        let path = internal_dir(&root, &["authors"], true)
            .unwrap()
            .join("6907aef2.md");
        let pipe = tmp.path().join("pipe");
        let made = std::process::Command::new("mkfifo")
            .arg(&pipe)
            .status()
            .unwrap();
        assert!(made.success());
        std::os::unix::fs::symlink(&pipe, &path).unwrap();
        let (settled, salt) = settle_id(&root, example_v2()).unwrap();
        assert_eq!((settled.id.as_str(), salt), ("6907aef2", None));
        let err = ensure_record(&root, &settled, None, date("2026-11-09")).unwrap_err();
        assert_eq!(err.code(), "refused", "{err}");

        std::fs::remove_file(&path).unwrap();
        std::os::unix::fs::symlink(tmp.path().join("not-there"), &path).unwrap();
        let (settled, salt) = settle_id(&root, example_v2()).unwrap();
        assert_ne!(settled.id, "6907aef2");
        assert!(salt.is_some());
    }

    #[test]
    fn no_authors_directory_is_no_records() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        assert_eq!(read_records(&t.root).unwrap(), Records::default());
        assert_eq!(read_records(&t.vault()).unwrap(), Records::default());
    }
}
