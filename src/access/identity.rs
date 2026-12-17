//! Identities, chains and callers (contract 7.1 and 7.3).

use std::fmt;
use std::str::FromStr;

use serde::{Deserialize, Serialize};

use crate::error::{Error, Result};
use crate::store::config::is_agent_name;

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
/// contract 4.2 ([`is_agent_name`]).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Identity {
    kind: IdentityKind,
    name: String,
}

impl Identity {
    /// An identity of `kind` named `name`. `invalid_argument` on field `identity` when
    /// the name breaks the name rule.
    pub fn new(kind: IdentityKind, name: &str) -> Result<Identity> {
        if !is_agent_name(name) {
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

    /// An identity whose name is not checked. Only for names the config has checked
    /// already, and for those a version 1 author record or a stamp without an id
    /// already holds, which may break the name rule (the `principal` of a version 1
    /// record is any single line).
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
        let Some((kind, name)) = text.split_once(':') else {
            return Err(Error::invalid(
                "identity",
                format!(
                    "{text:?} is not an identity: write person:<name>, agent:<name> or team:<name>"
                ),
            ));
        };
        let kind = IdentityKind::parse(kind).ok_or_else(|| {
            Error::invalid(
                "identity",
                format!("{text:?} is not an identity: the kind is person, agent or team"),
            )
        })?;
        Identity::new(kind, name)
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
/// the config and is checked by [`crate::access::reach`].
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Chain(Vec<Identity>);

impl Chain {
    /// The longest chain (contract 7.4).
    pub const MAX_LEN: usize = 8;

    /// `invalid_argument` on field `chain` when the identities do not form a chain.
    pub fn new(identities: Vec<Identity>) -> Result<Chain> {
        let bad = |why: String| Err(Error::invalid("chain", why));
        let Some(first) = identities.first() else {
            return bad("a chain names at least one identity".into());
        };
        if identities.len() > Chain::MAX_LEN {
            return bad(format!(
                "a chain has at most {} identities, not {}",
                Chain::MAX_LEN,
                identities.len()
            ));
        }
        if first.is_team() {
            return bad(format!(
                "{first} cannot start a chain: a team never acts, only a person or an agent"
            ));
        }
        for (i, later) in identities.iter().enumerate().skip(1) {
            if !later.is_agent() {
                return bad(format!(
                    "{later} cannot follow another identity in a chain: only agents act for someone else"
                ));
            }
            if identities[..i].contains(later) {
                return bad(format!("{later} is in the chain twice"));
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
        let identities = text
            .split('>')
            .map(|part| Identity::parse(part.trim()))
            .collect::<Result<Vec<_>>>()?;
        Chain::new(identities)
    }

    /// The same chain with `agent` added at the end: what a token exchange gives
    /// (contract 7.4).
    pub fn then(&self, agent: Identity) -> Result<Chain> {
        let mut identities = self.0.clone();
        identities.push(agent);
        Chain::new(identities)
    }

    /// In chain order. Never empty.
    pub fn identities(&self) -> &[Identity] {
        &self.0
    }

    /// The identity making the call: the last one.
    pub fn actor(&self) -> &Identity {
        self.0.last().expect("a chain is never empty")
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

    /// Each identity as text, in order: the `chain` of an [`crate::mcp::types::Author`].
    pub fn to_strings(&self) -> Vec<String> {
        self.0.iter().map(Identity::to_string).collect()
    }
}

impl fmt::Display for Chain {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        for (i, identity) in self.0.iter().enumerate() {
            if i > 0 {
                f.write_str(" > ")?;
            }
            write!(f, "{identity}")?;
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
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum IdentityTrust {
    /// From a credential presented over HTTP.
    Credential,
    /// From the start-up flags of a local stdio server: enforced for answers, proves
    /// nothing.
    Local,
}

impl IdentityTrust {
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
    /// The id of the credential the chain came from; `None` over stdio. It goes into
    /// each write-log entry (contract 7.5).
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
