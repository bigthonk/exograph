//! Who reaches what (contract 7.3), who owns an agent (7.1), and the callers the
//! start-up flags name (7.4).
//!
//! Everything here is a pure function of an [`Org`] and a [`Chain`]: no file, no clock,
//! no randomness. [`may_read`] and [`may_write`] are the access decision itself.

use crate::error::{Error, Result};
use crate::identity::{Caller, Chain, Identity, IdentityKind};
use crate::org::{Ceiling, Org};
use crate::vault_id::{VaultId, VaultKind};

/// The vaults a chain may read and write. Each list is in order (by kind, then name)
/// and holds no vault twice, and every vault in `write` is in `read`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Reach {
    read: Vec<VaultId>,
    write: Vec<VaultId>,
}

fn holds(list: &[VaultId], vault: &VaultId) -> bool {
    for entry in list {
        if entry == vault {
            return true;
        }
    }
    false
}

fn all_in(list: &[VaultId], other: &[VaultId]) -> bool {
    for entry in list {
        if !holds(other, entry) {
            return false;
        }
    }
    true
}

/// Inserts `vault` into the sorted list `list` unless it is there.
fn insert_sorted(list: &mut Vec<VaultId>, vault: VaultId) {
    let mut at = 0;
    while at < list.len() && list[at] < vault {
        at += 1;
    }
    if at < list.len() && list[at] == vault {
        return;
    }
    list.insert(at, vault);
}

fn keep(list: &[VaultId], ceiling: Ceiling) -> Vec<VaultId> {
    let mut out = Vec::with_capacity(list.len());
    for vault in list {
        if ceiling.allows(vault.kind()) {
            out.push(vault.clone());
        }
    }
    out
}

impl Reach {
    /// The vaults the chain reads, in order.
    pub fn read(&self) -> &[VaultId] {
        &self.read
    }

    /// The vaults the chain writes, in order. A subset of [`Reach::read`].
    pub fn write(&self) -> &[VaultId] {
        &self.write
    }

    pub fn can_read(&self, vault: &VaultId) -> bool {
        holds(&self.read, vault)
    }

    pub fn can_write(&self, vault: &VaultId) -> bool {
        holds(&self.write, vault)
    }

    /// True when the chain reaches no vault at all.
    pub fn is_empty(&self) -> bool {
        self.read.is_empty()
    }

    /// True when every vault this reaches, `other` reaches the same way.
    pub fn is_subset(&self, other: &Reach) -> bool {
        all_in(&self.read, &other.read) && all_in(&self.write, &other.write)
    }

    fn add(&mut self, vault: VaultId, write: bool) {
        if write {
            insert_sorted(&mut self.write, vault.clone());
        }
        insert_sorted(&mut self.read, vault);
    }

    fn keep_kinds(&mut self, ceiling: Ceiling) {
        self.read = keep(&self.read, ceiling);
        self.write = keep(&self.write, ceiling);
    }
}

/// The person or team that answers for `agent` now (contract 7.1).
///
/// The configured owner, unless that owner is a person no longer among the people: then
/// the first team the agent is in. `refused` when the agent is not listed under
/// `[agents]`, and when its owner has left and it is in no team: it is suspended.
pub fn owner_of(org: &Org, agent: &str) -> Result<Identity> {
    let entry = match org.agent(agent) {
        Some(entry) => entry,
        None => {
            return Err(Error::refused(format!(
                "agent {agent:?} is not listed under [agents] in exograph.toml, so it cannot act"
            )));
        }
    };
    let owner = entry.owner();
    if owner.is_person() && !org.has_person(owner.name()) {
        return match entry.teams().first() {
            Some(team) => Ok(Identity::unchecked(IdentityKind::Team, team)),
            None => Err(Error::refused(format!(
                "agent:{agent} is suspended: its owner {owner} is no longer under [people] and the agent is in no team, so it has no owner until exograph.toml gives it one"
            ))),
        };
    }
    Ok(owner.clone())
}

/// Whether `agent` may act after `first`, the chain's first identity (contract 7.1 and
/// 7.3). Its owner, after [`owner_of`], decides:
///
/// | First | The agent may act when its owner is |
/// |---|---|
/// | `person:P` | `person:P`, or a team P is in |
/// | `agent:A` | a team A is in |
///
/// The agents between the first identity and this one do not matter. `refused` when
/// the agent cannot act at all ([`owner_of`]).
pub fn may_act_for(org: &Org, agent: &str, first: &Identity) -> Result<bool> {
    let owner = owner_of(org, agent)?;
    if owner.is_team() {
        return Ok(org.is_member(owner.name(), first));
    }
    Ok(first.is_person() && owner == *first)
}

/// Checks that the organisation holds `identity` and that it can act. `refused`
/// otherwise.
fn check_known(org: &Org, identity: &Identity) -> Result<()> {
    match identity.kind() {
        IdentityKind::Person => {
            if org.has_person(identity.name()) {
                Ok(())
            } else {
                Err(Error::refused(format!(
                    "{identity} is not under [people] in exograph.toml"
                )))
            }
        }
        IdentityKind::Agent => match owner_of(org, identity.name()) {
            Ok(_) => Ok(()),
            Err(e) => Err(e),
        },
        IdentityKind::Team => Err(Error::refused(format!(
            "{identity} is a team, and a team never acts"
        ))),
    }
}

/// The vaults `chain` reaches (contract 7.3).
///
/// The first identity fixes the reach:
///
/// | First | Reads and writes | Reads only |
/// |---|---|---|
/// | `person:P` | `org`, `team/T` for each team of P, `person/P` | `agent/A` for each agent A owned by P or by a team of P |
/// | `agent:A` | `org`, `team/T` for each team of A, `agent/A` | - |
///
/// Each later agent must be allowed to act for the first identity ([`may_act_for`]),
/// and cuts the reach down to the vault kinds in its `ceiling`. Reach never grows along
/// a chain.
///
/// `refused`, with the reason, when the chain reaches nothing: an identity the
/// organisation does not hold, a suspended agent, or an agent that may not act for the
/// first identity.
pub fn reach(org: &Org, chain: &Chain) -> Result<Reach> {
    for identity in chain.identities() {
        check_known(org, identity)?;
    }
    let first = chain.for_whom();
    let mut reach = Reach::default();
    reach.add(VaultId::org(), true);
    for team in org.teams_of(first) {
        reach.add(VaultId::unchecked(VaultKind::Team, team), true);
    }
    match first.kind() {
        IdentityKind::Person => {
            reach.add(VaultId::unchecked(VaultKind::Person, first.name()), true);
            for agent in org.agents() {
                // A suspended agent has no owner, so no one reads its vault.
                let owner = match owner_of(org, agent.name()) {
                    Ok(owner) => owner,
                    Err(_) => continue,
                };
                let owned =
                    owner == *first || (owner.is_team() && org.is_member(owner.name(), first));
                if owned {
                    reach.add(VaultId::unchecked(VaultKind::Agent, agent.name()), false);
                }
            }
        }
        IdentityKind::Agent => {
            reach.add(VaultId::unchecked(VaultKind::Agent, first.name()), true);
        }
        // A chain never starts with a team, and `check_known` refused one above.
        IdentityKind::Team => {
            return Err(Error::refused(format!(
                "{first} is a team, and a team never acts"
            )));
        }
    }
    for agent in chain.delegates() {
        if !may_act_for(org, agent.name(), first)? {
            let owner = owner_of(org, agent.name())?;
            let why = match owner.kind() {
                IdentityKind::Team => format!("{first} is not in team {}", owner.name()),
                _ => "an agent owned by a person acts only for that person".to_string(),
            };
            return Err(Error::refused(format!(
                "{agent} may not act for {first}: it is owned by {owner}, and {why}"
            )));
        }
        // `may_act_for` found the agent, so it has an entry; no ceiling means no reach.
        let ceiling = match org.agent(agent.name()) {
            Some(entry) => entry.ceiling(),
            None => Ceiling::NONE,
        };
        reach.keep_kinds(ceiling);
    }
    Ok(reach)
}

/// The access decision for reading: true exactly when `chain` is one the organisation
/// allows and its reach holds `vault`. A refused chain reads nothing.
pub fn may_read(org: &Org, chain: &Chain, vault: &VaultId) -> bool {
    match reach(org, chain) {
        Ok(reach) => reach.can_read(vault),
        Err(_) => false,
    }
}

/// The access decision for writing. Whatever may be written may be read.
pub fn may_write(org: &Org, chain: &Chain, vault: &VaultId) -> bool {
    match reach(org, chain) {
        Ok(reach) => reach.can_write(vault),
        Err(_) => false,
    }
}

/// The vault a write goes to when the call names none (contract 7.3): the chain's own
/// private vault, `person/P` when it starts with a person and `agent/A` when it starts
/// with an agent.
pub fn default_write_vault(chain: &Chain) -> VaultId {
    let first = chain.for_whom();
    let kind = match first.kind() {
        IdentityKind::Agent => VaultKind::Agent,
        _ => VaultKind::Person,
    };
    VaultId::unchecked(kind, first.name())
}

/// The caller of `exograph serve --as <identity> [--for <chain>]` (contract 7.4): the
/// `--for` chain, which may be one identity or several (`a > b`), then `--as`. Trust is
/// `local`. `refused` or `invalid_argument` when the chain is not one the organisation
/// allows, so that the server refuses to start.
pub fn caller_from_flags(org: &Org, as_: &str, for_: Option<&str>) -> Result<Caller> {
    let actor = Identity::parse(as_.trim())?;
    let chain = match for_ {
        Some(text) => Chain::parse(text)?.then(actor)?,
        None => Chain::of(actor)?,
    };
    reach(org, &chain)?;
    Ok(Caller::local(chain))
}

/// The caller of `--agent <name>` on a schema-2 root (contract 7.4): exactly
/// `--as agent:<name>` ([`caller_from_flags`]), checked the same way.
pub fn caller_from_agent_flag(org: &Org, name: &str) -> Result<Caller> {
    caller_from_flags(org, &format!("agent:{name}"), None)
}
