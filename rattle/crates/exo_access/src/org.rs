//! The organisation as the access rules see it: the `[people]` and `[agents]` tables of
//! `exograph.toml` (contract 7.1), validated.
//!
//! This crate does not read TOML. A later config crate parses the file and hands each
//! table to an [`OrgBuilder`], which applies the reference's checks
//! (`Config::parse` and `check_identities` in `src/store/config.rs`) with the same
//! messages. An [`Org`] exists only when every check passed.

use crate::error::{Error, Result};
use crate::identity::{Identity, IdentityKind, is_name};
use crate::vault_id::VaultKind;

/// The vault kinds an agent may reach when it acts for someone else (`ceiling`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ceiling {
    org: bool,
    team: bool,
    person: bool,
    agent: bool,
}

impl Ceiling {
    /// All four kinds: the default.
    pub const ALL: Ceiling = Ceiling {
        org: true,
        team: true,
        person: true,
        agent: true,
    };

    /// No kind at all.
    pub const NONE: Ceiling = Ceiling {
        org: false,
        team: false,
        person: false,
        agent: false,
    };

    pub fn allows(&self, kind: VaultKind) -> bool {
        match kind {
            VaultKind::Org => self.org,
            VaultKind::Team => self.team,
            VaultKind::Person => self.person,
            VaultKind::Agent => self.agent,
        }
    }

    /// Adds `kind`. False when it was there already.
    pub fn insert(&mut self, kind: VaultKind) -> bool {
        let slot = match kind {
            VaultKind::Org => &mut self.org,
            VaultKind::Team => &mut self.team,
            VaultKind::Person => &mut self.person,
            VaultKind::Agent => &mut self.agent,
        };
        let new = !*slot;
        *slot = true;
        new
    }
}

/// One `[people.<name>]` table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PersonEntry {
    name: String,
    teams: Vec<String>,
}

impl PersonEntry {
    pub fn name(&self) -> &str {
        &self.name
    }

    /// The teams the person is in, as written.
    pub fn teams(&self) -> &[String] {
        &self.teams
    }
}

/// One `[agents.<name>]` table, without `kind`, `model` and `harness`, which decide no
/// access.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AgentEntry {
    name: String,
    owner: Identity,
    teams: Vec<String>,
    ceiling: Ceiling,
}

impl AgentEntry {
    pub fn name(&self) -> &str {
        &self.name
    }

    /// The person or team that answers for the agent, as written. A person who is not
    /// among the people has left; see [`crate::owner_of`] for who owns the agent then.
    pub fn owner(&self) -> &Identity {
        &self.owner
    }

    /// The teams the agent is in when it acts as itself, as written.
    pub fn teams(&self) -> &[String] {
        &self.teams
    }

    pub fn ceiling(&self) -> Ceiling {
        self.ceiling
    }
}

/// A validated organisation. People and agents are each in name order, and no name is
/// used twice across people, agents and teams.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Org {
    people: Vec<PersonEntry>,
    agents: Vec<AgentEntry>,
}

/// Collects the tables of an organisation; [`OrgBuilder::finish`] checks the rules that
/// span them.
#[derive(Clone, Debug, Default)]
pub struct OrgBuilder {
    people: Vec<PersonEntry>,
    agents: Vec<AgentEntry>,
}

const NAME_RULE: &str = "a name is a lowercase letter or digit, then letters, digits or '-'";

fn contains(list: &[String], item: &str) -> bool {
    for entry in list {
        if entry == item {
            return true;
        }
    }
    false
}

/// A list of team names: each a name, none twice.
fn team_list(table: &str, teams: &[&str]) -> Result<Vec<String>> {
    let mut out: Vec<String> = Vec::with_capacity(teams.len());
    for team in teams {
        if !is_name(team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is not a name: a lowercase letter or digit, then letters, digits or '-'"
            )));
        }
        if contains(&out, team) {
            return Err(Error::config(format!(
                "{table}: team {team:?} is listed twice"
            )));
        }
        out.push(team.to_string());
    }
    Ok(out)
}

fn parse_ceiling(table: &str, ceiling: Option<&[&str]>) -> Result<Ceiling> {
    let list = match ceiling {
        None => return Ok(Ceiling::ALL),
        Some(list) => list,
    };
    let mut set = Ceiling::NONE;
    for value in list {
        let kind = match VaultKind::parse(value) {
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
    Ok(set)
}

/// ASCII lower case; names are ASCII (contract 4.2).
fn fold(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    for b in name.as_bytes() {
        out.push(b.to_ascii_lowercase() as char);
    }
    out
}

impl OrgBuilder {
    pub fn new() -> OrgBuilder {
        OrgBuilder::default()
    }

    /// Adds `[people.<name>]` with its `teams` (empty when the key is absent).
    pub fn person(&mut self, name: &str, teams: &[&str]) -> Result<()> {
        if !is_name(name) {
            return Err(Error::config(format!("[people.{name}]: {NAME_RULE}")));
        }
        let table = format!("[people.{name}]");
        let teams = team_list(&table, teams)?;
        let mut at = 0;
        while at < self.people.len() && self.people[at].name.as_str() < name {
            at += 1;
        }
        if at < self.people.len() && self.people[at].name == name {
            return Err(Error::config(format!("{table} is given twice")));
        }
        self.people.insert(
            at,
            PersonEntry {
                name: name.to_string(),
                teams,
            },
        );
        Ok(())
    }

    /// Adds `[agents.<name>]`: `owner` as written (`None` when the key is absent, which
    /// is refused), `teams` (empty when absent) and `ceiling` (`None` when absent: all
    /// four kinds).
    pub fn agent(
        &mut self,
        name: &str,
        owner: Option<&str>,
        teams: &[&str],
        ceiling: Option<&[&str]>,
    ) -> Result<()> {
        let table = format!("[agents.{name}]");
        if !is_name(name) {
            return Err(Error::config(format!("{table}: {NAME_RULE}")));
        }
        let owner = match owner {
            Some(owner) => owner,
            None => {
                return Err(Error::config(format!(
                    "{table}: owner is required: a person or a team, such as owner = \"person:alice\""
                )));
            }
        };
        let owner = match Identity::parse(owner) {
            Ok(owner) => owner,
            Err(e) => return Err(Error::config(format!("{table}: owner: {e}"))),
        };
        if owner.is_agent() {
            return Err(Error::config(format!(
                "{table}: owner {owner} is an agent; an owner is a person or a team"
            )));
        }
        let teams = team_list(&table, teams)?;
        let ceiling = parse_ceiling(&table, ceiling)?;
        let mut at = 0;
        while at < self.agents.len() && self.agents[at].name.as_str() < name {
            at += 1;
        }
        if at < self.agents.len() && self.agents[at].name == name {
            return Err(Error::config(format!("{table} is given twice")));
        }
        self.agents.insert(
            at,
            AgentEntry {
                name: name.to_string(),
                owner,
                teams,
                ceiling,
            },
        );
        Ok(())
    }

    /// The rules that span tables (contract 7.1): names are unique across people,
    /// agents and teams, with case ignored, and an owner names a person or a team that
    /// exists. A person owner who is not among the people has left; that is not an
    /// error.
    pub fn finish(self) -> Result<Org> {
        let org = Org {
            people: self.people,
            agents: self.agents,
        };
        org.check()?;
        Ok(org)
    }
}

impl Org {
    fn check(&self) -> Result<()> {
        for person in &self.people {
            if self.agent(&person.name).is_some() {
                return Err(Error::config(format!(
                    "{} is both a person and an agent; names are unique across people, agents and teams",
                    person.name
                )));
            }
        }
        let teams = self.team_names();
        for team in &teams {
            let clash = if self.has_person(team) {
                Some("a person")
            } else if self.agent(team).is_some() {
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
        // folds case would give two names that differ only in case one directory.
        let mut all: Vec<Identity> = Vec::new();
        for person in &self.people {
            all.push(Identity::unchecked(IdentityKind::Person, &person.name));
        }
        for agent in &self.agents {
            all.push(Identity::unchecked(IdentityKind::Agent, &agent.name));
        }
        for team in &teams {
            all.push(Identity::unchecked(IdentityKind::Team, team));
        }
        let mut folded: Vec<String> = Vec::with_capacity(all.len());
        for i in 0..all.len() {
            let key = fold(all[i].name());
            for j in 0..i {
                if folded[j] == key {
                    return Err(Error::config(format!(
                        "{} and {} differ only in case; names are unique across people, agents and teams with case ignored, since a file system that ignores case would give them one vault directory",
                        all[j], all[i]
                    )));
                }
            }
            folded.push(key);
        }
        for agent in &self.agents {
            let owner = &agent.owner;
            match owner.kind() {
                IdentityKind::Team => {
                    if !contains(&teams, owner.name()) {
                        return Err(Error::config(format!(
                            "[agents.{}]: owner {owner} is a team that no person or agent names",
                            agent.name
                        )));
                    }
                }
                IdentityKind::Person => {
                    if self.agent(owner.name()).is_some() || contains(&teams, owner.name()) {
                        return Err(Error::config(format!(
                            "[agents.{}]: owner {owner} is not a person; {} is an agent or a team",
                            agent.name,
                            owner.name()
                        )));
                    }
                }
                IdentityKind::Agent => {}
            }
        }
        Ok(())
    }

    /// In name order.
    pub fn people(&self) -> &[PersonEntry] {
        &self.people
    }

    /// In name order.
    pub fn agents(&self) -> &[AgentEntry] {
        &self.agents
    }

    pub fn person(&self, name: &str) -> Option<&PersonEntry> {
        for person in &self.people {
            if person.name == name {
                return Some(person);
            }
        }
        None
    }

    pub fn has_person(&self, name: &str) -> bool {
        self.person(name).is_some()
    }

    pub fn agent(&self, name: &str) -> Option<&AgentEntry> {
        for agent in &self.agents {
            if agent.name == name {
                return Some(agent);
            }
        }
        None
    }

    /// Every team, in name order. A team exists when a person or an agent names it.
    pub fn team_names(&self) -> Vec<String> {
        let mut teams: Vec<String> = Vec::new();
        for person in &self.people {
            for team in &person.teams {
                insert_sorted(&mut teams, team);
            }
        }
        for agent in &self.agents {
            for team in &agent.teams {
                insert_sorted(&mut teams, team);
            }
        }
        teams
    }

    /// The teams `identity` is in, as configured: a person's `[people]` teams, an
    /// agent's `teams`. Empty for a team or an identity the organisation does not hold.
    pub fn teams_of(&self, identity: &Identity) -> &[String] {
        match identity.kind() {
            IdentityKind::Person => match self.person(identity.name()) {
                Some(person) => &person.teams,
                None => &[],
            },
            IdentityKind::Agent => match self.agent(identity.name()) {
                Some(agent) => &agent.teams,
                None => &[],
            },
            IdentityKind::Team => &[],
        }
    }

    /// True when `identity` is a member of `team`.
    pub fn is_member(&self, team: &str, identity: &Identity) -> bool {
        contains(self.teams_of(identity), team)
    }
}

/// Inserts `item` into the sorted list `list` unless it is there.
fn insert_sorted(list: &mut Vec<String>, item: &str) {
    let mut at = 0;
    while at < list.len() && list[at].as_str() < item {
        at += 1;
    }
    if at < list.len() && list[at] == item {
        return;
    }
    list.insert(at, item.to_string());
}
