//! Identities, chains and callers (contract 7.1 and 7.3).

use std::fmt;
use std::str::FromStr;

use crate::error::{Error, Result};

/// The `name` rule of contract 4.2: a lowercase letter or digit, then letters, digits or
/// `-`. (`is_agent_name` in the reference's `src/store/config.rs`.)
pub fn is_name(name: &str) -> bool {
    let bytes = name.as_bytes();
    if bytes.is_empty() {
        return false;
    }
    let first = bytes[0];
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return false;
    }
    for i in 1..bytes.len() {
        let c = bytes[i];
        if !(c.is_ascii_alphanumeric() || c == b'-') {
            return false;
        }
    }
    true
}

/// The three kinds of identity.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum IdentityKind {
    /// A human member of the organisation.
    Person,
    /// A lasting identity with credentials of its own. Not a session and not a model.
    Agent,
    /// A group of people and agents. It owns a vault and holds grants; it never writes.
    Team,
}

impl IdentityKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            IdentityKind::Person => "person",
            IdentityKind::Agent => "agent",
            IdentityKind::Team => "team",
        }
    }

    pub fn parse(s: &str) -> Option<IdentityKind> {
        match s {
            "person" => Some(IdentityKind::Person),
            "agent" => Some(IdentityKind::Agent),
            "team" => Some(IdentityKind::Team),
            _ => None,
        }
    }
}

/// `person:<name>`, `agent:<name>` or `team:<name>`. The name follows the name rule of
/// contract 4.2 ([`is_name`]): no `Identity` holds any other name.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Identity {
    kind: IdentityKind,
    name: String,
}

impl Identity {
    /// An identity of `kind` named `name`. `invalid_argument` on field `identity` when
    /// the name breaks the name rule.
    pub fn new(kind: IdentityKind, name: &str) -> Result<Identity> {
        if !is_name(name) {
            return Err(Error::invalid(
                "identity",
                format!(
                    "{}:{name} is not an identity: a name is a lowercase letter or digit, then letters, digits or '-'",
                    kind.as_str()
                ),
            ));
        }
        Ok(Identity {
            kind,
            name: name.to_string(),
        })
    }

    /// An identity whose name the caller has checked already (a name out of an
    /// [`crate::Org`]).
    pub(crate) fn unchecked(kind: IdentityKind, name: &str) -> Identity {
        Identity {
            kind,
            name: name.to_string(),
        }
    }

    pub fn person(name: &str) -> Result<Identity> {
        Identity::new(IdentityKind::Person, name)
    }

    pub fn agent(name: &str) -> Result<Identity> {
        Identity::new(IdentityKind::Agent, name)
    }

    pub fn team(name: &str) -> Result<Identity> {
        Identity::new(IdentityKind::Team, name)
    }

    /// Parses `<kind>:<name>`.
    pub fn parse(text: &str) -> Result<Identity> {
        let (kind, name) = match text.split_once(':') {
            Some(parts) => parts,
            None => {
                return Err(Error::invalid(
                    "identity",
                    format!(
                        "{text:?} is not an identity: write person:<name>, agent:<name> or team:<name>"
                    ),
                ));
            }
        };
        match IdentityKind::parse(kind) {
            Some(kind) => Identity::new(kind, name),
            None => Err(Error::invalid(
                "identity",
                format!("{text:?} is not an identity: the kind is person, agent or team"),
            )),
        }
    }

    pub fn kind(&self) -> IdentityKind {
        self.kind
    }

    pub fn name(&self) -> &str {
        &self.name
    }

    pub fn is_person(&self) -> bool {
        self.kind == IdentityKind::Person
    }

    pub fn is_agent(&self) -> bool {
        self.kind == IdentityKind::Agent
    }

    pub fn is_team(&self) -> bool {
        self.kind == IdentityKind::Team
    }
}

impl fmt::Display for Identity {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}:{}", self.kind.as_str(), self.name)
    }
}

impl FromStr for Identity {
    type Err = Error;
    fn from_str(s: &str) -> Result<Identity> {
        Identity::parse(s)
    }
}

/// A caller's chain (contract 7.3): the identity the work is for, then each agent that
/// acted, last of all the one making the call.
///
/// Built only through [`Chain::new`] or [`Chain::parse`], so a `Chain` always holds one
/// to [`Chain::MAX_LEN`] identities, the first a person or an agent, every later one an
/// agent, and none twice. Whether the agents may act for the first identity depends on
/// the organisation and is checked by [`crate::reach`].
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Chain(Vec<Identity>);

fn bad_chain<T>(why: String) -> Result<T> {
    Err(Error::invalid("chain", why))
}

impl Chain {
    /// The longest chain (contract 7.4).
    pub const MAX_LEN: usize = 8;

    /// `invalid_argument` on field `chain` when the identities do not form a chain.
    pub fn new(identities: Vec<Identity>) -> Result<Chain> {
        if identities.is_empty() {
            return bad_chain("a chain names at least one identity".to_string());
        }
        if identities.len() > Chain::MAX_LEN {
            return bad_chain(format!(
                "a chain has at most {} identities, not {}",
                Chain::MAX_LEN,
                identities.len()
            ));
        }
        let first = &identities[0];
        if first.is_team() {
            return bad_chain(format!(
                "{first} cannot start a chain: a team never acts, only a person or an agent"
            ));
        }
        for i in 1..identities.len() {
            let later = &identities[i];
            if !later.is_agent() {
                return bad_chain(format!(
                    "{later} cannot follow another identity in a chain: only agents act for someone else"
                ));
            }
            for j in 0..i {
                if identities[j] == *later {
                    return bad_chain(format!("{later} is in the chain twice"));
                }
            }
        }
        Ok(Chain(identities))
    }

    /// A chain of one.
    pub fn of(identity: Identity) -> Result<Chain> {
        Chain::new(vec![identity])
    }

    /// Parses `a > b > c`; the spaces around `>` are optional.
    pub fn parse(text: &str) -> Result<Chain> {
        let mut identities = Vec::new();
        for part in text.split('>') {
            identities.push(Identity::parse(part.trim())?);
        }
        Chain::new(identities)
    }

    /// The same chain with `agent` added at the end: what a token exchange gives
    /// (contract 7.4).
    pub fn then(&self, agent: Identity) -> Result<Chain> {
        let mut identities = self.0.clone();
        identities.push(agent);
        Chain::new(identities)
    }

    /// The first `n` identities as a chain. `invalid_argument` when `n` is 0 or more
    /// than the chain holds.
    pub fn prefix(&self, n: usize) -> Result<Chain> {
        if n == 0 || n > self.0.len() {
            return bad_chain(format!(
                "a chain of {} identities has no prefix of {n}",
                self.0.len()
            ));
        }
        let mut identities = Vec::with_capacity(n);
        for i in 0..n {
            identities.push(self.0[i].clone());
        }
        Chain::new(identities)
    }

    /// In chain order. Never empty.
    pub fn identities(&self) -> &[Identity] {
        &self.0
    }

    /// The identity making the call: the last one.
    pub fn actor(&self) -> &Identity {
        // A chain is never empty (`Chain::new`), so the index is in range.
        &self.0[self.0.len() - 1]
    }

    /// The identity the work is for: the first one.
    pub fn for_whom(&self) -> &Identity {
        &self.0[0]
    }

    /// The agents after the first identity, in order.
    pub fn delegates(&self) -> &[Identity] {
        &self.0[1..]
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    /// Always false: a chain is never empty. Here for clippy's `len_without_is_empty`.
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    /// Each identity as text, in order: the `chain` of an author record.
    pub fn to_strings(&self) -> Vec<String> {
        let mut out = Vec::with_capacity(self.0.len());
        for identity in &self.0 {
            out.push(identity.to_string());
        }
        out
    }
}

impl fmt::Display for Chain {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        for i in 0..self.0.len() {
            if i > 0 {
                f.write_str(" > ")?;
            }
            write!(f, "{}", self.0[i])?;
        }
        Ok(())
    }
}

impl FromStr for Chain {
    type Err = Error;
    fn from_str(s: &str) -> Result<Chain> {
        Chain::parse(s)
    }
}

/// How the server knows the chain (contract 7.4 and 7.5).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum IdentityTrust {
    /// From a credential presented over HTTP.
    Credential,
    /// From the start-up flags of a local stdio server: enforced for answers, proves
    /// nothing.
    Local,
}

impl IdentityTrust {
    /// Also the JSON form (`"credential"`, `"local"`).
    pub fn as_str(&self) -> &'static str {
        match self {
            IdentityTrust::Credential => "credential",
            IdentityTrust::Local => "local",
        }
    }

    pub fn parse(s: &str) -> Option<IdentityTrust> {
        match s {
            "credential" => Some(IdentityTrust::Credential),
            "local" => Some(IdentityTrust::Local),
            _ => None,
        }
    }
}

impl fmt::Display for IdentityTrust {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Who is calling: a chain and how the server knows it. Fixed for a session (stdio) or a
/// request (HTTP); no tool argument can set or change it.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Caller {
    pub chain: Chain,
    pub trust: IdentityTrust,
    /// The reference of the credential the chain came from
    /// ([`crate::Credential::log_ref`]); `None` over stdio. It goes into each write-log
    /// entry (contract 7.5).
    pub credential: Option<String>,
}

impl Caller {
    /// A caller from start-up flags over stdio: trust `local`, no credential.
    pub fn local(chain: Chain) -> Caller {
        Caller {
            chain,
            trust: IdentityTrust::Local,
            credential: None,
        }
    }

    /// The identity making the call.
    pub fn actor(&self) -> &Identity {
        self.chain.actor()
    }
}
