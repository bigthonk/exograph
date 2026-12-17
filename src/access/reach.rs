//! Who reaches what (contract 7.3), who owns an agent (7.1), and the callers the
//! start-up flags name (7.4).

use std::collections::BTreeSet;

use super::{Caller, Chain, Identity, IdentityKind, VaultId, VaultKind};
use crate::error::{Error, Result};
use crate::store::Config;

/// The vaults a chain may read and write. `write` is always a subset of `read`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Reach {
    pub read: BTreeSet<VaultId>,
    pub write: BTreeSet<VaultId>,
}

impl Reach {
    pub fn can_read(&self, vault: &VaultId) -> bool {
        self.read.contains(vault)
    }

    pub fn can_write(&self, vault: &VaultId) -> bool {
        self.write.contains(vault)
    }

    /// True when the chain reaches no vault at all.
    pub fn is_empty(&self) -> bool {
        self.read.is_empty()
    }

    /// True when every vault this reaches, `other` reaches the same way.
    pub fn is_subset(&self, other: &Reach) -> bool {
        self.read.is_subset(&other.read) && self.write.is_subset(&other.write)
    }

    fn add(&mut self, vault: VaultId, write: bool) {
        if write {
            self.write.insert(vault.clone());
        }
        self.read.insert(vault);
    }

    fn keep_kinds(&mut self, kinds: &BTreeSet<VaultKind>) {
        self.read.retain(|v| kinds.contains(&v.kind()));
        self.write.retain(|v| kinds.contains(&v.kind()));
    }
}

fn refused(message: String) -> Error {
    Error::refused(message)
}

/// The person or team that answers for `agent` now (contract 7.1).
///
/// The configured owner, unless that owner is a person no longer under `[people]`: then
/// the first team the agent is in. `refused` when the agent is not listed under
/// `[agents]`, and when its owner has left and it is in no team: it is suspended.
pub fn owner_of(config: &Config, agent: &str) -> Result<Identity> {
    let Some(entry) = config.agents.get(agent) else {
        return Err(refused(format!(
            "agent {agent:?} is not listed under [agents] in exograph.toml, so it cannot act"
        )));
    };
    let owner = &entry.owner;
    if owner.is_person() && !config.people.contains_key(owner.name()) {
        return match entry.teams.first() {
            Some(team) => Ok(Identity::unchecked(IdentityKind::Team, team)),
            None => Err(refused(format!(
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
/// So an agent owned by a person acts only for that person, and an agent owned by a
/// team acts for any member of the team, person or agent. The agents between the first identity and this one do not matter: every agent in a
/// chain acts for the first identity, and each one only narrows the reach.
/// `refused` when the agent cannot act at all ([`owner_of`]).
pub fn may_act_for(config: &Config, agent: &str, first: &Identity) -> Result<bool> {
    let owner = owner_of(config, agent)?;
    if owner.is_team() {
        return Ok(config.is_member(owner.name(), first));
    }
    Ok(first.is_person() && owner == *first)
}

/// Checks that the config holds `identity` and that it can act. `refused` otherwise.
fn check_known(config: &Config, identity: &Identity) -> Result<()> {
    match identity.kind() {
        IdentityKind::Person if !config.people.contains_key(identity.name()) => Err(refused(
            format!("{identity} is not under [people] in exograph.toml"),
        )),
        IdentityKind::Agent => owner_of(config, identity.name()).map(|_| ()),
        IdentityKind::Team => Err(refused(format!(
            "{identity} is a team, and a team never acts"
        ))),
        IdentityKind::Person => Ok(()),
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
/// `refused`, with the reason, when the chain reaches nothing: an identity the config
/// does not hold, a suspended agent, or an agent that may not act for the first
/// identity. A server turns that into a refusal to start, or a refused request.
pub fn reach(config: &Config, chain: &Chain) -> Result<Reach> {
    for identity in chain.identities() {
        check_known(config, identity)?;
    }
    let first = chain.for_whom();
    let mut reach = Reach::default();
    reach.add(VaultId::org(), true);
    for team in config.teams_of(first) {
        reach.add(VaultId::unchecked(VaultKind::Team, team), true);
    }
    match first.kind() {
        IdentityKind::Person => {
            reach.add(VaultId::unchecked(VaultKind::Person, first.name()), true);
            for name in config.agents.keys() {
                // A suspended agent has no owner, so no one reads its vault.
                let Ok(owner) = owner_of(config, name) else {
                    continue;
                };
                let owned =
                    owner == *first || (owner.is_team() && config.is_member(owner.name(), first));
                if owned {
                    reach.add(VaultId::unchecked(VaultKind::Agent, name), false);
                }
            }
        }
        IdentityKind::Agent => {
            reach.add(VaultId::unchecked(VaultKind::Agent, first.name()), true);
        }
        IdentityKind::Team => unreachable!("a chain never starts with a team"),
    }
    for agent in chain.delegates() {
        if !may_act_for(config, agent.name(), first)? {
            let owner = owner_of(config, agent.name())?;
            return Err(refused(format!(
                "{agent} may not act for {first}: it is owned by {owner}, and {}",
                match owner.kind() {
                    IdentityKind::Team => format!("{first} is not in team {}", owner.name()),
                    _ => "an agent owned by a person acts only for that person".to_string(),
                }
            )));
        }
        reach.keep_kinds(&config.agents[agent.name()].ceiling);
    }
    Ok(reach)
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
/// `local`. `refused` or `invalid_argument` when the chain is not one the config allows,
/// so that the server refuses to start.
pub fn caller_from_flags(config: &Config, as_: &str, for_: Option<&str>) -> Result<Caller> {
    let actor = Identity::parse(as_.trim())?;
    let chain = match for_ {
        Some(text) => Chain::parse(text)?.then(actor)?,
        None => Chain::of(actor)?,
    };
    reach(config, &chain)?;
    Ok(Caller::local(chain))
}

/// The caller of `--agent <name>` (contract 7.4, row 30): exactly `--as agent:<name>`
/// ([`caller_from_flags`]), checked the same way.
pub fn caller_from_agent_flag(config: &Config, name: &str) -> Result<Caller> {
    caller_from_flags(config, &format!("agent:{name}"), None)
}
