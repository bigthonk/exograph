//! Who may see an event, and how much of it: [`Viewer`].
//!
//! Two decisions, in order (`docs/ui/DESIGN.md`, section 8.6):
//!
//! 1. **Whose calls.** A viewer whose chain is one identity sees the calls whose chain
//!    starts with that identity, and, when the viewer is `person:P`, the calls whose
//!    chain starts with an agent P owns ([`crate::access::owner_of`]). An agent a team
//!    owns is not enough, even when P is in the team. A viewer whose chain is longer
//!    sees only the calls made with exactly that chain. A call without a caller is
//!    nobody's. Any other call is left out whole: no tool, no time, no count.
//! 2. **Which vaults.** What is left is cut to the vaults the viewer reads, as
//!    [`crate::access::reach`] says now: the decision every MCP call is checked with.
//!    A note in a vault outside reach is dropped from `subject` and `touched`, a count
//!    that involves such a vault is not added up, search ranks are renumbered over what
//!    is left, the summary of the arguments is dropped when it names such a vault (or a
//!    note whose vault is not known; for a search, when it covered one), and so is a
//!    write into one. Code, commits and
//!    repositories are visible to every caller of a root, as in MCP.
//!
//! The error message of a failed call is shown only to a viewer with the call's own
//! chain: it is what that caller was told. Anyone else who sees the call sees its code.

use std::collections::BTreeSet;

use super::record::{Recorded, Scope};
use super::{Counts, Event, Failure, Place, PlaceKind, Via};
use crate::access::{Caller, Chain, IdentityKind, Reach, VaultId, owner_of, reach};
use crate::error::Result;
use crate::store::Config;

/// Someone watching the activity of a root: a chain, what it reaches, and the agents it
/// owns, as the config said when the viewer was made.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Viewer {
    chain: Vec<String>,
    person: bool,
    reach: Reach,
    /// For a viewer `person:P` of one identity: the agents P owns now.
    owned_agents: BTreeSet<String>,
    include_ui: bool,
}

impl Viewer {
    /// The viewer `chain`, under `config`. `refused`, with the reason, when the chain
    /// reaches nothing: the same check, by the same function, an MCP call gets.
    pub fn new(config: &Config, chain: &Chain) -> Result<Viewer> {
        let reach = reach(config, chain)?;
        let first = chain.for_whom();
        let person = chain.len() == 1 && first.kind() == IdentityKind::Person;
        let owned_agents = if person {
            config
                .agents
                .keys()
                .filter(|name| owner_of(config, name).is_ok_and(|owner| owner == *first))
                .cloned()
                .collect()
        } else {
            BTreeSet::new()
        };
        Ok(Viewer {
            chain: chain.to_strings(),
            person,
            reach,
            owned_agents,
            include_ui: false,
        })
    }

    /// The viewer of a caller's chain ([`Viewer::new`]).
    pub fn of_caller(config: &Config, caller: &Caller) -> Result<Viewer> {
        Viewer::new(config, &caller.chain)
    }

    /// Whether the viewer's own calls through the web UI's API (`via: "ui"`) are
    /// shown. Off by default; anyone else's calls there are always shown.
    pub fn with_ui_calls(mut self, include: bool) -> Viewer {
        self.include_ui = include;
        self
    }

    /// The viewer's chain, each identity as text.
    pub fn chain(&self) -> &[String] {
        &self.chain
    }

    /// The vaults the viewer reaches.
    pub fn reach(&self) -> &Reach {
        &self.reach
    }

    /// True when the viewer may see that a call with `chain` was made (rule 1).
    pub fn sees_call(&self, chain: Option<&[String]>) -> bool {
        let Some(chain) = chain else {
            return false;
        };
        if self.chain.len() > 1 {
            return chain == self.chain.as_slice();
        }
        let Some(first) = chain.first() else {
            return false;
        };
        if *first == self.chain[0] {
            return true;
        }
        self.person
            && first
                .strip_prefix("agent:")
                .is_some_and(|agent| self.owned_agents.contains(agent))
    }

    /// True when the viewer reads the vault whose id is `vault`.
    pub fn reads(&self, vault: &str) -> bool {
        VaultId::parse(vault).is_ok_and(|id| self.reach.can_read(&id))
    }

    /// True when the viewer may see `place` (rule 2).
    pub fn sees_place(&self, place: &Place) -> bool {
        match place.kind {
            PlaceKind::Note => place.vault.as_deref().is_some_and(|v| self.reads(v)),
            PlaceKind::Code | PlaceKind::Commit | PlaceKind::Repo => true,
        }
    }

    fn sees_scope(&self, scope: &Scope) -> bool {
        !scope.unknown && scope.vaults.iter().all(|v| self.reads(v))
    }

    /// The event `seq` as this viewer may see it, or `None` when the viewer may not see
    /// the call at all.
    pub(crate) fn view(&self, seq: u64, recorded: &Recorded) -> Option<Event> {
        if !self.sees_call(recorded.chain.as_deref()) {
            return None;
        }
        let own = recorded.chain.as_deref() == Some(self.chain.as_slice());
        // Only the viewer's own UI calls are left out: anyone with a token can call
        // `/api/<tool>`, and an agent's calls there stay on its owner's stream.
        if recorded.ui && own && !self.include_ui {
            return None;
        }
        let mut rank = 0u32;
        let touched = recorded
            .touched
            .iter()
            .filter(|place| self.sees_place(place))
            .map(|place| match place.rank {
                Some(_) => {
                    rank += 1;
                    Place {
                        rank: Some(rank),
                        ..place.clone()
                    }
                }
                None => place.clone(),
            })
            .collect();
        Some(Event {
            seq,
            t: recorded.t(),
            session: recorded.session.clone(),
            tool: recorded.tool.clone(),
            ok: recorded.ok,
            ms: recorded.ms,
            transport: recorded.transport,
            via: recorded.ui.then_some(Via::Ui),
            chain: recorded.chain.clone(),
            client: recorded.client.clone(),
            args_summary: recorded
                .summary
                .as_ref()
                .filter(|s| self.sees_scope(&s.scope))
                .map(|s| s.text.clone()),
            counts: self.counts(recorded),
            subject: recorded
                .subject
                .clone()
                .filter(|place| self.sees_place(place)),
            touched,
            write: recorded.write.clone().filter(|w| self.reads(&w.vault)),
            error: recorded.error.as_ref().map(|e| Failure {
                code: e.code.clone(),
                message: own.then(|| e.message.clone()),
            }),
        })
    }

    /// The counts of a call over what the viewer may see. Which counts a tool has does
    /// not depend on what was found, so a count of 0 says nothing about what was cut.
    fn counts(&self, recorded: &Recorded) -> Option<Counts> {
        if !recorded.ok {
            return None;
        }
        let (hits, edges, lines) = match recorded.tool.as_str() {
            "search" | "history" => (true, false, false),
            "symbol" => (true, true, false),
            "links" => (false, true, false),
            "read" | "note_append" => (false, false, true),
            _ => return None,
        };
        let mut sum = (0u32, 0u32, 0u32);
        for tally in &recorded.tallies {
            if tally.vaults.iter().all(|v| self.reads(v)) {
                sum.0 = sum.0.saturating_add(tally.hits);
                sum.1 = sum.1.saturating_add(tally.edges);
                sum.2 = sum.2.saturating_add(tally.lines);
            }
        }
        Some(Counts {
            hits: hits.then_some(sum.0),
            edges: edges.then_some(sum.1),
            lines: lines.then_some(sum.2),
        })
    }
}

/// Where a subscription gets its viewer from, before each batch of events and at each
/// heartbeat: so that a credential revoked, a person removed from the config or a
/// reach narrowed takes effect on a stream that is already open. An error ends the
/// stream.
///
/// It is called on a blocking thread, so it may read files. A fixed [`Viewer`] is a
/// source that never changes; a closure `Fn() -> Result<Viewer>` is one that checks
/// again each time.
pub trait ViewerSource: Send + Sync {
    fn viewer(&self) -> Result<Viewer>;
}

impl ViewerSource for Viewer {
    fn viewer(&self) -> Result<Viewer> {
        Ok(self.clone())
    }
}

impl<F> ViewerSource for F
where
    F: Fn() -> Result<Viewer> + Send + Sync,
{
    fn viewer(&self) -> Result<Viewer> {
        self()
    }
}
