//! `access`: identities, callers and who reaches which vault (contract 7.1 to 7.4).
//!
//! A caller is a [`Chain`] of identities, from the person or agent the work is for to
//! the agent making the call, together with how the server knows it
//! ([`IdentityTrust`]). [`reach`] says which vaults the chain may read and write; it
//! depends on the config and on nothing else, so the stdio server, the HTTP server and
//! the tools all ask it the same question. [`credential`] holds the bearer tokens of the
//! hosted server.
//!
//! ```
//! use exograph::access::{Chain, VaultId, reach};
//! use exograph::store::Config;
//!
//! let config = Config::parse(
//!     "schema = 2\norganisation = \"larkspur\"\n\
//!      [people.alice]\nteams = [\"platform\"]\n\
//!      [agents.alice-assistant]\nowner = \"person:alice\"\n",
//! )
//! .unwrap();
//! let chain = Chain::parse("person:alice > agent:alice-assistant").unwrap();
//! let reach = reach(&config, &chain).unwrap();
//! assert!(reach.can_write(&VaultId::parse("person/alice").unwrap()));
//! assert!(reach.can_read(&VaultId::parse("team/platform").unwrap()));
//! ```

pub mod credential;
mod identity;
mod reach;
mod vault_id;

#[cfg(test)]
mod tests;

pub use identity::{Caller, Chain, Identity, IdentityKind, IdentityTrust};
pub use reach::{
    Reach, caller_from_agent_flag, caller_from_flags, default_write_vault, may_act_for, owner_of,
    reach,
};
pub use vault_id::{VaultId, VaultKind};
