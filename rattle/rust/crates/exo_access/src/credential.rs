//! Credentials for the hosted server (contract 7.4): bearer tokens that carry a chain.
//!
//! A credential is one file in a [`CredentialStore`], `<root>/credentials/<id>.json` on
//! disk. It is state: not truth, not derived, never inside a vault or the index. A file
//! holds the SHA-256 of the token and never the token, which is given once when the
//! credential is issued ([`crate::stored`] has the file's text, [`crate::token`] the
//! token's).
//!
//! A credential made by exchange ([`exchange`]) names its parent, and is refused
//! whenever any credential up its line of parents is revoked or expired: revoking a
//! parent revokes every child without touching the children's files.
//!
//! Nothing here reads a clock: every function takes `now`, Unix seconds.

use std::fmt;

use exo_hash::{hex_encode, sha256_hex_prefix};

use crate::error::{Error, Result};
use crate::identity::{Caller, Chain, Identity, IdentityTrust};
use crate::org::Org;
use crate::reach::reach;
use crate::store::CredentialStore;
use crate::stored::{from_json, to_json};
use crate::token::{RandomSource, is_id, new_token, same_hash, token_hash, token_id};

/// The longest an exchanged credential lives (contract 7.4).
pub const EXCHANGE_SECONDS: i64 = 3600;
/// How long an exchanged credential's file is kept after it expires, so that
/// `credential list` still shows it for a while; then [`prune`] removes it.
pub const PRUNE_AFTER_SECONDS: i64 = 3600;
/// The longest `--expires` an issued credential may be given: ten years (contract 7.4).
pub const MAX_LIFETIME_SECONDS: i64 = 3650 * 86_400;

/// One credential as its file holds it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Credential {
    /// Twelve lowercase hex digits; also the file name.
    pub id: String,
    pub chain: Chain,
    /// Unix seconds.
    pub created: i64,
    /// Unix seconds; `None` never expires.
    pub expires: Option<i64>,
    /// When it was revoked, if it was.
    pub revoked: Option<i64>,
    /// The credential this one was exchanged from.
    pub parent: Option<String>,
    pub(crate) token_sha256: [u8; 32],
}

/// A credential just issued, with the only copy of its token.
pub struct Issued {
    pub credential: Credential,
    pub token: String,
}

impl fmt::Debug for Issued {
    /// Without the token, so that it does not reach a log by way of `{:?}`.
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "Issued {{ credential: {:?}, token: .. }}",
            self.credential
        )
    }
}

impl Credential {
    /// The caller a request with this credential's token is served as: its chain, with
    /// trust `credential` and this credential's [`log_ref`](Credential::log_ref), which
    /// is what its write-log entries record.
    pub fn caller(&self) -> Caller {
        Caller {
            chain: self.chain.clone(),
            trust: IdentityTrust::Credential,
            credential: Some(self.log_ref()),
        }
    }

    /// What the write log records for this credential (contract 7.5), in place of its
    /// id: the first sixteen hex digits of the SHA-256 of `exograph-credential-ref/1`,
    /// a line feed, and the hex of the token's SHA-256.
    pub fn log_ref(&self) -> String {
        let mut text = String::from("exograph-credential-ref/1\n");
        text.push_str(&hex_encode(&self.token_sha256));
        sha256_hex_prefix(text.as_bytes(), 16)
    }

    /// True when the credential's own file says it may be used at `now`: not revoked,
    /// not expired. Its parents are not looked at; [`authenticate`] does that.
    pub fn is_live(&self, now: i64) -> bool {
        if self.revoked.is_some() {
            return false;
        }
        match self.expires {
            Some(at) => now < at,
            None => true,
        }
    }

    /// True when `token` is this credential's, compared by hash in constant time.
    pub fn matches_token(&self, token: &str) -> bool {
        same_hash(&token_hash(token), &self.token_sha256)
    }
}

/// Reads credential `id`. `Ok(None)` when there is no such file, and for an `id` that
/// is not twelve lowercase hex digits, which is never looked up.
pub fn load<S: CredentialStore>(store: &S, id: &str) -> Result<Option<Credential>> {
    if !is_id(id) {
        return Ok(None);
    }
    let text = match store.read(id)? {
        Some(text) => text,
        None => return Ok(None),
    };
    let credential = match from_json(&text) {
        Ok(credential) => credential,
        Err(why) => {
            return Err(Error::config(format!(
                "{} is not a credential: {why}",
                store.describe(id)
            )));
        }
    };
    if credential.id != id {
        return Err(Error::config(format!(
            "{} holds credential {}",
            store.describe(id),
            credential.id
        )));
    }
    Ok(Some(credential))
}

/// The credentials of a store, and the files there that could not be read.
#[derive(Debug, Default)]
pub struct Listing {
    /// Oldest first, then by id. Tokens are not in the files, so none is here.
    pub credentials: Vec<Credential>,
    /// Why each file that is not a readable credential was skipped, in name order. Such
    /// a file authenticates nothing ([`authenticate`] fails closed on it).
    pub unreadable: Vec<Error>,
}

/// True when `a` comes before `b` in a listing: older first, then by id.
fn listed_before(a: &Credential, b: &Credential) -> bool {
    a.created < b.created || (a.created == b.created && a.id < b.id)
}

/// Every credential of the store. One unreadable file does not hide the others: it is
/// reported in [`Listing::unreadable`]. Only a store that cannot be listed is an error.
pub fn list_all<S: CredentialStore>(store: &S) -> Result<Listing> {
    let mut ids: Vec<String> = Vec::new();
    for name in store.names()? {
        if is_id(&name) {
            ids.push(name);
        }
    }
    // In name order, so the unreadable files are reported in the same order everywhere.
    ids.sort();
    let mut out = Listing::default();
    for id in &ids {
        match load(store, id) {
            Ok(Some(credential)) => {
                let mut at = out.credentials.len();
                while at > 0 && listed_before(&credential, &out.credentials[at - 1]) {
                    at -= 1;
                }
                out.credentials.insert(at, credential);
            }
            Ok(None) => {}
            Err(e) => out.unreadable.push(e),
        }
    }
    Ok(out)
}

/// Every readable credential of the store ([`list_all`]); unreadable files are left
/// out.
pub fn list<S: CredentialStore>(store: &S) -> Result<Vec<Credential>> {
    Ok(list_all(store)?.credentials)
}

fn find<'a>(all: &'a [Credential], id: &str) -> Option<&'a Credential> {
    for credential in all {
        if credential.id == id {
            return Some(credential);
        }
    }
    None
}

fn new_credential<S: CredentialStore, R: RandomSource>(
    store: &mut S,
    random: &mut R,
    chain: Chain,
    expires: Option<i64>,
    parent: Option<String>,
    now: i64,
) -> Result<Issued> {
    let (id, token) = new_token(random)?;
    let credential = Credential {
        id,
        chain,
        created: now,
        expires,
        revoked: None,
        parent,
        token_sha256: token_hash(&token),
    };
    let mut text = to_json(&credential);
    text.push('\n');
    store.write(&credential.id, &text, true)?;
    Ok(Issued { credential, token })
}

/// The rule for `--expires` (contract 7.4): after `now`, and no more than
/// [`MAX_LIFETIME_SECONDS`] after it. `invalid_argument` on `expires` otherwise.
pub fn check_expiry(expires: Option<i64>, now: i64) -> Result<()> {
    let at = match expires {
        Some(at) => at,
        None => return Ok(()),
    };
    if at <= now {
        return Err(Error::invalid(
            "expires",
            "a credential must expire in the future".to_string(),
        ));
    }
    let too_far = match now.checked_add(MAX_LIFETIME_SECONDS) {
        Some(max) => at > max,
        None => true,
    };
    if too_far {
        return Err(Error::invalid(
            "expires",
            "a credential may expire at most ten years (3650d) from now".to_string(),
        ));
    }
    Ok(())
}

/// Issues a credential for `chain` (`exograph credential issue`). The chain must reach
/// something in `org` ([`reach`]); `refused` with the reason otherwise. `expires` is
/// Unix seconds ([`check_expiry`]).
pub fn issue<S: CredentialStore, R: RandomSource>(
    store: &mut S,
    random: &mut R,
    org: &Org,
    chain: Chain,
    expires: Option<i64>,
    now: i64,
) -> Result<Issued> {
    reach(org, &chain)?;
    check_expiry(expires, now)?;
    new_credential(store, random, chain, expires, None, now)
}

/// Marks credential `id` revoked (`exograph credential revoke`). Revoking a revoked
/// credential keeps the first time. `not_found` when there is none.
pub fn revoke<S: CredentialStore>(store: &mut S, id: &str, now: i64) -> Result<Credential> {
    let loaded = match load(store, id) {
        Ok(loaded) => loaded,
        Err(e) => {
            return Err(Error::config(format!(
                "{e}; it authenticates nothing as it is, so remove the file to be rid of it"
            )));
        }
    };
    let mut credential = match loaded {
        Some(credential) => credential,
        None => return Err(Error::not_found(format!("no credential {id:?}"))),
    };
    if credential.revoked.is_none() {
        credential.revoked = Some(now);
        let mut text = to_json(&credential);
        text.push('\n');
        store.write(&credential.id, &text, false)?;
    }
    Ok(credential)
}

/// The credential `token` belongs to, if it may be used at `now`: the token hashes to
/// what its file holds, and neither it nor any credential up its line of parents is
/// revoked or expired. `None` for every other case, whichever it is, so that a server
/// can answer them all the same way. The chain is not checked against the organisation
/// here; the server does that on every request.
pub fn authenticate<S: CredentialStore>(store: &S, token: &str, now: i64) -> Option<Credential> {
    match authenticate_line(store, token, now) {
        Some((credential, _)) => Some(credential),
        None => None,
    }
}

/// [`authenticate`], and the id of the issued credential at the top of the line of
/// parents: the credential itself when it was issued, not exchanged. The hosted server
/// counts exchanges by it.
pub fn authenticate_line<S: CredentialStore>(
    store: &S,
    token: &str,
    now: i64,
) -> Option<(Credential, String)> {
    // Hash first, so an unknown id and a wrong secret cost the same.
    let presented = token_hash(token);
    let id = token_id(token)?;
    let credential = match load(store, id) {
        Ok(Some(credential)) => credential,
        _ => return None,
    };
    if !same_hash(&presented, &credential.token_sha256) || !credential.is_live(now) {
        return None;
    }
    let mut top = credential.id.clone();
    let mut parent = credential.parent.clone();
    // Each exchange adds one link, so a line of parents is shorter than a chain.
    for _ in 0..Chain::MAX_LEN {
        let id = match parent {
            Some(id) => id,
            None => return Some((credential, top)),
        };
        let up = match load(store, &id) {
            Ok(Some(up)) => up,
            _ => return None,
        };
        if !up.is_live(now) {
            return None;
        }
        top = up.id;
        parent = up.parent;
    }
    None
}

/// The id of the issued credential at the top of `credential`'s line of parents among
/// `all` ([`list`]), if `credential` may be used at `now`: it and every parent are live
/// and present.
pub fn line_top<'a>(
    all: &'a [Credential],
    credential: &'a Credential,
    now: i64,
) -> Option<&'a str> {
    let mut current = credential;
    for _ in 0..=Chain::MAX_LEN {
        if !current.is_live(now) {
            return None;
        }
        match &current.parent {
            None => return Some(&current.id),
            Some(id) => current = find(all, id)?,
        }
    }
    None
}

/// `live`, `revoked` or `expired`: whether `credential` may be used at `now`, given
/// `all` the credentials of the root ([`list`]). A credential whose parent is revoked,
/// expired or gone is `revoked` or `expired` with it.
pub fn state(all: &[Credential], credential: &Credential, now: i64) -> &'static str {
    let mut current = credential;
    for step in 0..=Chain::MAX_LEN {
        if current.revoked.is_some() {
            return "revoked";
        }
        if !current.is_live(now) {
            return "expired";
        }
        match &current.parent {
            // A line of nine credentials is longer than any chain allows; the
            // reference calls its last one revoked, and so does this.
            None => {
                return if step < Chain::MAX_LEN {
                    "live"
                } else {
                    "revoked"
                };
            }
            Some(id) => match find(all, id) {
                Some(parent) => current = parent,
                None => return "revoked",
            },
        }
    }
    "revoked"
}

/// When a credential exchanged at `now` from a parent that expires at `parent_expires`
/// expires itself: [`EXCHANGE_SECONDS`] later, or with its parent if that is sooner.
/// `None` when that is not after `now`.
pub fn exchange_expiry(parent_expires: Option<i64>, now: i64) -> Option<i64> {
    let mut expires = now.checked_add(EXCHANGE_SECONDS)?;
    if let Some(at) = parent_expires {
        if at < expires {
            expires = at;
        }
    }
    if expires <= now { None } else { Some(expires) }
}

/// Exchanges `parent`, already authenticated, for a credential for its chain with
/// `agent` added (contract 7.4). The longer chain must reach something in `org`
/// ([`reach`]), which includes that `agent` may act for the chain's first identity;
/// `refused` with the reason otherwise, and `invalid_argument` on `agent` for a name
/// that is not one, or a chain that would be longer than eight. The new credential
/// expires within [`EXCHANGE_SECONDS`], and never after its parent.
pub fn exchange<S: CredentialStore, R: RandomSource>(
    store: &mut S,
    random: &mut R,
    org: &Org,
    parent: &Credential,
    agent: &str,
    now: i64,
) -> Result<Issued> {
    let agent = match Identity::agent(agent) {
        Ok(agent) => agent,
        Err(e) => return Err(Error::invalid("agent", e.to_string())),
    };
    let chain = match parent.chain.then(agent) {
        Ok(chain) => chain,
        Err(e) => return Err(Error::invalid("agent", e.to_string())),
    };
    reach(org, &chain)?;
    let expires = match exchange_expiry(parent.expires, now) {
        Some(expires) => expires,
        None => return Err(Error::refused("the credential expires now".to_string())),
    };
    new_credential(
        store,
        random,
        chain,
        Some(expires),
        Some(parent.id.clone()),
        now,
    )
}

/// True when [`prune`] removes `credential` at `now`: it was exchanged, and expired at
/// least [`PRUNE_AFTER_SECONDS`] ago.
pub fn is_prunable(credential: &Credential, now: i64) -> bool {
    if credential.parent.is_none() {
        return false;
    }
    match credential.expires {
        Some(at) => at.saturating_add(PRUNE_AFTER_SECONDS) <= now,
        None => false,
    }
}

/// Removes the files of exchanged credentials that expired at least
/// [`PRUNE_AFTER_SECONDS`] before `now`, and returns how many. An exchanged credential
/// never outlives its parent, so no live credential names a removed one. Issued
/// credentials are the operator's, and are never removed; nor is a file that cannot be
/// read.
pub fn prune<S: CredentialStore>(store: &mut S, now: i64) -> Result<usize> {
    let mut removed: usize = 0;
    for credential in list_all(store)?.credentials {
        if is_prunable(&credential, now) && store.remove(&credential.id)? {
            removed = removed.saturating_add(1);
        }
    }
    Ok(removed)
}

/// Parses a duration such as `90s`, `45m`, `12h` or `30d` into seconds; at most
/// [`MAX_LIFETIME_SECONDS`].
pub fn parse_duration(text: &str) -> Result<i64> {
    match duration_seconds(text.trim()) {
        Some(seconds) => {
            if seconds > MAX_LIFETIME_SECONDS {
                Err(Error::invalid(
                    "expires",
                    format!("{:?} is longer than ten years (3650d)", text.trim()),
                ))
            } else {
                Ok(seconds)
            }
        }
        None => Err(Error::invalid(
            "expires",
            format!("{text:?} is not a duration such as 90s, 45m, 12h or 30d"),
        )),
    }
}

/// The seconds of `<digits><unit>`, more than 0. `None` for anything else.
fn duration_seconds(text: &str) -> Option<i64> {
    let b = text.as_bytes();
    if b.len() < 2 {
        return None;
    }
    // The unit is the last byte. A last character of more than one byte ends in a
    // byte that is no unit, so it is refused without splitting inside it.
    let last = b.len() - 1;
    let scale: i64 = match b[last] {
        b's' => 1,
        b'm' => 60,
        b'h' => 3600,
        b'd' => 86_400,
        _ => return None,
    };
    let mut n: i64 = 0;
    for i in 0..last {
        if !b[i].is_ascii_digit() {
            return None;
        }
        n = n.checked_mul(10)?.checked_add((b[i] - b'0') as i64)?;
    }
    let seconds = n.checked_mul(scale)?;
    if seconds > 0 { Some(seconds) } else { None }
}
