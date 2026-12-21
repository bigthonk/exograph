//! exo_access: identities, callers and who reaches which vault (contract 7.1 to 7.4),
//! and the bearer tokens of the hosted server. Ported from `src/access` of the Rust
//! reference. See `rattle/CONVENTIONS.md` and `NOTES.md`.
//!
//! A caller is a [`Chain`] of identities, from the person or agent the work is for to
//! the agent making the call, together with how the server knows it
//! ([`IdentityTrust`]). [`reach`] says which vaults the chain may read and write; it
//! depends on the [`Org`] and on nothing else, so the stdio server, the HTTP server and
//! the tools all ask it the same question. [`may_read`] and [`may_write`] are that
//! question for one vault.
//!
//! [`credential`] holds the rules of the hosted server's tokens, over a
//! [`CredentialStore`] and a [`RandomSource`], so that only [`DirStore`] touches files
//! and only [`OsRandom`] asks for random bytes.

// The conventions ask for index loops and plain `match` where clippy would rather see
// iterator chains and combinators; `if let` chains are not known to Rattle. Rattle has
// no lints and erases these attributes.
#![allow(clippy::needless_range_loop)]
#![allow(clippy::manual_find)]
#![allow(clippy::manual_map)]
#![allow(clippy::collapsible_if)]

pub mod credential;
mod error;
mod identity;
mod org;
mod reach;
pub mod store;
pub mod stored;
mod time;
pub mod token;
mod vault_id;

#[cfg(test)]
mod tests;

pub use credential::{Credential, Issued, Listing};
pub use error::{Error, Result};
pub use identity::{Caller, Chain, Identity, IdentityKind, IdentityTrust, is_name};
pub use org::{AgentEntry, Ceiling, Org, OrgBuilder, PersonEntry};
pub use reach::{
    Reach, caller_from_agent_flag, caller_from_flags, default_write_vault, may_act_for, may_read,
    may_write, owner_of, reach,
};
pub use store::{CredentialStore, DirStore, MemStore, credentials_dir};
pub use time::{format_rfc3339, parse_rfc3339};
pub use token::{OsRandom, RandomSource};
pub use vault_id::{VaultId, VaultKind};
