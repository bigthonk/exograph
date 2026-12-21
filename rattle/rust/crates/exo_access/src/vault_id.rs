//! Vault ids (contract 7.2): a vault's path under `<root>/vaults/`.

use std::fmt;
use std::str::FromStr;

use crate::error::{Error, Result};
use crate::identity::is_name;

/// The four kinds of vault. Also the values of an agent's `ceiling` (contract 7.1).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum VaultKind {
    Org,
    Team,
    Person,
    Agent,
}

impl VaultKind {
    pub const ALL: [VaultKind; 4] = [
        VaultKind::Org,
        VaultKind::Team,
        VaultKind::Person,
        VaultKind::Agent,
    ];

    pub fn as_str(&self) -> &'static str {
        match self {
            VaultKind::Org => "org",
            VaultKind::Team => "team",
            VaultKind::Person => "person",
            VaultKind::Agent => "agent",
        }
    }

    pub fn parse(s: &str) -> Option<VaultKind> {
        match s {
            "org" => Some(VaultKind::Org),
            "team" => Some(VaultKind::Team),
            "person" => Some(VaultKind::Person),
            "agent" => Some(VaultKind::Agent),
            _ => None,
        }
    }
}

impl fmt::Display for VaultKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// `org`, `team/<name>`, `person/<name>` or `agent/<name>`. They order by kind, then by
/// name, as the reference's do.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct VaultId {
    kind: VaultKind,
    /// Empty for `org`.
    name: String,
}

impl VaultId {
    /// The organisation's vault.
    pub fn org() -> VaultId {
        VaultId {
            kind: VaultKind::Org,
            name: String::new(),
        }
    }

    /// The vault of `kind` named `name`. `invalid_argument` on field `vault` when the
    /// name breaks the name rule, or when `org` is given a name.
    pub fn new(kind: VaultKind, name: &str) -> Result<VaultId> {
        if kind == VaultKind::Org {
            return if name.is_empty() {
                Ok(VaultId::org())
            } else {
                Err(Error::invalid(
                    "vault",
                    "the org vault has no name".to_string(),
                ))
            };
        }
        if !is_name(name) {
            return Err(Error::invalid(
                "vault",
                format!(
                    "{}/{name} is not a vault: a name is a lowercase letter or digit, then letters, digits or '-'",
                    kind.as_str()
                ),
            ));
        }
        Ok(VaultId {
            kind,
            name: name.to_string(),
        })
    }

    /// A vault id whose name is not checked here: the name of an identity, which was
    /// checked when the identity was made. Never called with `VaultKind::Org`.
    pub(crate) fn unchecked(kind: VaultKind, name: &str) -> VaultId {
        VaultId {
            kind,
            name: name.to_string(),
        }
    }

    pub fn team(name: &str) -> Result<VaultId> {
        VaultId::new(VaultKind::Team, name)
    }

    pub fn person(name: &str) -> Result<VaultId> {
        VaultId::new(VaultKind::Person, name)
    }

    pub fn agent(name: &str) -> Result<VaultId> {
        VaultId::new(VaultKind::Agent, name)
    }

    /// Parses `org` or `<kind>/<name>`.
    pub fn parse(text: &str) -> Result<VaultId> {
        if text == "org" {
            return Ok(VaultId::org());
        }
        if let Some((kind, name)) = text.split_once('/') {
            match VaultKind::parse(kind) {
                Some(VaultKind::Org) => {}
                Some(kind) => return VaultId::new(kind, name),
                None => {}
            }
        }
        Err(Error::invalid(
            "vault",
            format!(
                "{text:?} is not a vault: write org, team/<name>, person/<name> or agent/<name>"
            ),
        ))
    }

    pub fn kind(&self) -> VaultKind {
        self.kind
    }

    /// `None` for `org`.
    pub fn name(&self) -> Option<&str> {
        if self.kind == VaultKind::Org {
            None
        } else {
            Some(self.name.as_str())
        }
    }
}

impl fmt::Display for VaultId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.kind {
            VaultKind::Org => f.write_str("org"),
            kind => write!(f, "{}/{}", kind.as_str(), self.name),
        }
    }
}

impl FromStr for VaultId {
    type Err = Error;
    fn from_str(s: &str) -> Result<VaultId> {
        VaultId::parse(s)
    }
}
