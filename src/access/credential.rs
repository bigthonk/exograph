//! Credentials for the hosted server (contract 7.4): bearer tokens that carry a chain.
//!
//! A credential is one file, `<root>/credentials/<id>.json`. It is state: not truth,
//! not derived, never inside a vault or the index. The directory is created with mode
//! 0700 and each file with mode 0600. A file holds the SHA-256 of the token and never
//! the token, which is printed once when the credential is issued:
//!
//! ```json
//! {"v":1,"id":"3f9a0c1d2b4e","chain":"person:alice > agent:alice-assistant",
//!  "created":"2026-12-03T10:00:00Z","expires":"2026-12-04T10:00:00Z",
//!  "parent":"0a1b2c3d4e5f","revoked":"2026-12-03T11:00:00Z",
//!  "token_sha256":"<64 hex digits>"}
//! ```
//!
//! `expires`, `parent` and `revoked` are left out when they have no value. A token is
//! `exg_<id>_<64 hex digits>`: the id, so that the server finds the file without
//! trying every one, and 32 bytes from the operating system's random source. Hashes
//! are compared in constant time.
//!
//! A credential made by exchange ([`exchange`]) names its parent, and is refused
//! whenever any credential up its line of parents is revoked or expired: revoking a
//! parent revokes every child without touching the children's files.

use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use subtle::ConstantTimeEq as _;

use super::{Caller, Chain, Identity, IdentityTrust, reach};
use crate::error::{Error, Result};
use crate::store::{Config, Root};
use crate::util::{format_rfc3339, hex_decode, hex_encode, parse_rfc3339, sha256_hex};

/// What every token starts with.
const TOKEN_PREFIX: &str = "exg_";
/// Hex digits of a credential id.
const ID_LEN: usize = 12;
/// Random bytes in a token.
const SECRET_BYTES: usize = 32;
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
    token_sha256: [u8; 32],
}

/// A credential just issued, with the only copy of its token.
#[derive(Debug)]
pub struct Issued {
    pub credential: Credential,
    pub token: String,
}

/// The file's shape.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Stored {
    v: u32,
    id: String,
    chain: String,
    created: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    expires: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    parent: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    revoked: Option<String>,
    token_sha256: String,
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
    /// a line feed, and the hex of the token's SHA-256. The id is in every token and
    /// names the credential to the limiter and to `credential revoke`; the reference
    /// cannot be turned back into it without the root's `credentials/`, where
    /// `credential list` shows each credential's reference beside its id.
    pub fn log_ref(&self) -> String {
        let text = format!(
            "exograph-credential-ref/1\n{}",
            hex_encode(&self.token_sha256)
        );
        sha256_hex(text.as_bytes())[..16].to_string()
    }

    /// True when the credential's own file says it may be used at `now`: not revoked,
    /// not expired. Its parents are not looked at; [`authenticate`] does that.
    pub fn is_live(&self, now: i64) -> bool {
        self.revoked.is_none() && self.expires.is_none_or(|at| now < at)
    }

    fn to_stored(&self) -> Stored {
        Stored {
            v: 1,
            id: self.id.clone(),
            chain: self.chain.to_string(),
            created: format_rfc3339(self.created),
            expires: self.expires.map(format_rfc3339),
            parent: self.parent.clone(),
            revoked: self.revoked.map(format_rfc3339),
            token_sha256: hex_encode(&self.token_sha256),
        }
    }

    fn from_stored(stored: Stored) -> Option<Credential> {
        let time = |s: &str| parse_rfc3339(s);
        let hash: [u8; 32] = hex_decode(&stored.token_sha256)?.try_into().ok()?;
        if stored.v != 1
            || !is_id(&stored.id)
            || stored.parent.as_deref().is_some_and(|p| !is_id(p))
        {
            return None;
        }
        Some(Credential {
            chain: Chain::parse(&stored.chain).ok()?,
            created: time(&stored.created)?,
            expires: match &stored.expires {
                Some(s) => Some(time(s)?),
                None => None,
            },
            revoked: match &stored.revoked {
                Some(s) => Some(time(s)?),
                None => None,
            },
            parent: stored.parent,
            id: stored.id,
            token_sha256: hash,
        })
    }
}

/// `<root>/credentials`.
pub fn credentials_dir(root_dir: &Path) -> PathBuf {
    root_dir.join("credentials")
}

fn is_id(s: &str) -> bool {
    s.len() == ID_LEN && s.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

fn random_bytes<const N: usize>() -> Result<[u8; N]> {
    let mut bytes = [0u8; N];
    getrandom::fill(&mut bytes)
        .map_err(|e| Error::internal(format!("the system's random source failed: {e}")))?;
    Ok(bytes)
}

fn token_hash(token: &str) -> [u8; 32] {
    let hex = sha256_hex(token.as_bytes());
    hex_decode(&hex)
        .and_then(|b| b.try_into().ok())
        .expect("a SHA-256 is 32 bytes")
}

/// True when `a` and `b` are equal, in a time that does not depend on where they
/// differ (`subtle`'s constant-time comparison).
fn same_hash(a: &[u8; 32], b: &[u8; 32]) -> bool {
    bool::from(a.as_slice().ct_eq(b.as_slice()))
}

/// The credential id `token` names, if it has the shape of a token, whether or not
/// there is such a credential. Nothing is read.
pub fn token_id(token: &str) -> Option<&str> {
    id_of_token(token)
}

/// The id a token names, if it has the shape of a token.
fn id_of_token(token: &str) -> Option<&str> {
    let rest = token.strip_prefix(TOKEN_PREFIX)?;
    let (id, secret) = rest.split_once('_')?;
    let secret_ok = secret.len() == SECRET_BYTES * 2
        && secret
            .bytes()
            .all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'));
    (is_id(id) && secret_ok).then_some(id)
}

/// Creates `credentials/` with mode 0700 if it is missing, and tightens it to 0700 if
/// it is looser. Refuses a root whose vault would contain it.
fn ensure_dir(root: &Root) -> Result<PathBuf> {
    let dir = credentials_dir(root.dir());
    let vault = root.vault_dir();
    if dir.starts_with(&vault) {
        return Err(Error::config(format!(
            "credentials/ would be inside the vault at {}; move the vault",
            vault.display()
        )));
    }
    if !dir.exists() {
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        builder
            .create(&dir)
            .or_else(|e| {
                if e.kind() == std::io::ErrorKind::AlreadyExists {
                    Ok(())
                } else {
                    Err(e)
                }
            })
            .map_err(|e| Error::io(format!("create {}", dir.display()), e))?;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let meta =
            fs::metadata(&dir).map_err(|e| Error::io(format!("read {}", dir.display()), e))?;
        if meta.permissions().mode() & 0o077 != 0 {
            fs::set_permissions(&dir, fs::Permissions::from_mode(0o700))
                .map_err(|e| Error::io(format!("restrict {}", dir.display()), e))?;
        }
    }
    Ok(dir)
}

/// Writes `credential` to its file, mode 0600, through a temporary file and a rename,
/// so a reader never sees half a file.
fn write(dir: &Path, credential: &Credential, create: bool) -> Result<()> {
    let path = dir.join(format!("{}.json", credential.id));
    if create && path.exists() {
        return Err(Error::internal("a new credential id is already taken"));
    }
    let tmp = dir.join(format!(".{}.json.tmp", credential.id));
    let mut text = serde_json::to_string(&credential.to_stored())?;
    text.push('\n');
    let _ = fs::remove_file(&tmp);
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let context = || format!("write {}", tmp.display());
    let mut file = options.open(&tmp).map_err(|e| Error::io(context(), e))?;
    file.write_all(text.as_bytes())
        .and_then(|()| file.sync_all())
        .map_err(|e| Error::io(context(), e))?;
    drop(file);
    fs::rename(&tmp, &path).map_err(|e| Error::io(format!("write {}", path.display()), e))
}

/// Reads credential `id`. `Ok(None)` when there is no such file.
pub fn load(root_dir: &Path, id: &str) -> Result<Option<Credential>> {
    if !is_id(id) {
        return Ok(None);
    }
    let path = credentials_dir(root_dir).join(format!("{id}.json"));
    let text = match fs::read_to_string(&path) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(Error::io(format!("read {}", path.display()), e)),
    };
    let stored: Stored = serde_json::from_str(&text)
        .map_err(|e| Error::config(format!("{} is not a credential: {e}", path.display())))?;
    let credential = Credential::from_stored(stored)
        .ok_or_else(|| Error::config(format!("{} is not a credential", path.display())))?;
    if credential.id != id {
        return Err(Error::config(format!(
            "{} holds credential {}",
            path.display(),
            credential.id
        )));
    }
    Ok(Some(credential))
}

/// The credentials under `credentials/`, and the files there that could not be read.
#[derive(Debug, Default)]
pub struct Listing {
    /// Oldest first. Tokens are not in the files, so none is here.
    pub credentials: Vec<Credential>,
    /// Why each file that is not a readable credential was skipped. Such a file
    /// authenticates nothing ([`authenticate`] fails closed on it).
    pub unreadable: Vec<Error>,
}

/// Every readable credential under `credentials/` ([`list_all`]); unreadable files are
/// left out.
pub fn list(root_dir: &Path) -> Result<Vec<Credential>> {
    Ok(list_all(root_dir)?.credentials)
}

/// Every credential under `credentials/`. One unreadable file does not hide the others:
/// it is reported in [`Listing::unreadable`]. Only a directory that cannot be read is
/// an error.
pub fn list_all(root_dir: &Path) -> Result<Listing> {
    let dir = credentials_dir(root_dir);
    // In name order, so the unreadable files are reported in the same order everywhere.
    let entries = match crate::util::sorted_dir(&dir) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Listing::default()),
        Err(e) => return Err(Error::io(format!("read {}", dir.display()), e)),
    };
    let mut out = Listing::default();
    for entry in entries {
        let name = entry.file_name();
        let Some(id) = name.to_str().and_then(|n| n.strip_suffix(".json")) else {
            continue;
        };
        match load(root_dir, id) {
            Ok(Some(credential)) => out.credentials.push(credential),
            Ok(None) => {}
            Err(e) => out.unreadable.push(e),
        }
    }
    out.credentials
        .sort_by(|a, b| a.created.cmp(&b.created).then_with(|| a.id.cmp(&b.id)));
    Ok(out)
}

fn new_credential(
    root: &Root,
    chain: Chain,
    expires: Option<i64>,
    parent: Option<String>,
    now: i64,
) -> Result<Issued> {
    let dir = ensure_dir(root)?;
    let id = hex_encode(&random_bytes::<{ ID_LEN / 2 }>()?);
    let token = format!(
        "{TOKEN_PREFIX}{id}_{}",
        hex_encode(&random_bytes::<SECRET_BYTES>()?)
    );
    let credential = Credential {
        id,
        chain,
        created: now,
        expires,
        revoked: None,
        parent,
        token_sha256: token_hash(&token),
    };
    write(&dir, &credential, true)?;
    Ok(Issued { credential, token })
}

/// Issues a credential for `chain` (`exograph credential issue`). The chain must reach
/// something under the root's config ([`reach`]); `refused` with the reason otherwise.
/// `expires` is Unix seconds, and must be after `now` and no more than
/// [`MAX_LIFETIME_SECONDS`] after it.
pub fn issue(root: &Root, chain: Chain, expires: Option<i64>, now: i64) -> Result<Issued> {
    reach(&root.config, &chain)?;
    if expires.is_some_and(|at| at <= now) {
        return Err(Error::invalid(
            "expires",
            "a credential must expire in the future",
        ));
    }
    if expires.is_some_and(|at| {
        now.checked_add(MAX_LIFETIME_SECONDS)
            .is_none_or(|max| at > max)
    }) {
        return Err(Error::invalid(
            "expires",
            "a credential may expire at most ten years (3650d) from now",
        ));
    }
    new_credential(root, chain, expires, None, now)
}

/// Marks credential `id` revoked (`exograph credential revoke`). Revoking a revoked
/// credential keeps the first time. `not_found` when there is none.
pub fn revoke(root: &Root, id: &str, now: i64) -> Result<Credential> {
    let loaded = load(root.dir(), id).map_err(|e| {
        Error::config(format!(
            "{e}; it authenticates nothing as it is, so remove the file to be rid of it"
        ))
    })?;
    let Some(mut credential) = loaded else {
        return Err(Error::not_found(format!("no credential {id:?}")));
    };
    if credential.revoked.is_none() {
        credential.revoked = Some(now);
        let dir = ensure_dir(root)?;
        write(&dir, &credential, false)?;
    }
    Ok(credential)
}

/// The credential `token` belongs to, if it may be used at `now`: the token hashes to
/// what its file holds, and neither it nor any credential up its line of parents is
/// revoked or expired. `None` for every other case, whichever it is, so that a server
/// can answer them all the same way. The chain is not checked against the config here;
/// the server does that on every request.
pub fn authenticate(root_dir: &Path, token: &str, now: i64) -> Option<Credential> {
    authenticate_line(root_dir, token, now).map(|(credential, _)| credential)
}

/// [`authenticate`], and the id of the issued credential at the top of the line of
/// parents: the credential itself when it was issued, not exchanged. The hosted server
/// counts exchanges by it.
pub fn authenticate_line(root_dir: &Path, token: &str, now: i64) -> Option<(Credential, String)> {
    // Hash first, so an unknown id and a wrong secret cost the same.
    let presented = token_hash(token);
    let id = id_of_token(token)?;
    let credential = load(root_dir, id).ok()??;
    if !same_hash(&presented, &credential.token_sha256) || !credential.is_live(now) {
        return None;
    }
    let mut top = credential.id.clone();
    let mut parent = credential.parent.clone();
    // Each exchange adds one link, so a line of parents is shorter than a chain.
    for _ in 0..Chain::MAX_LEN {
        let Some(id) = parent else {
            return Some((credential, top));
        };
        let up = load(root_dir, &id).ok()??;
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
    all: &std::collections::HashMap<&str, &'a Credential>,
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
            Some(id) => current = *all.get(id.as_str())?,
        }
    }
    None
}

/// `live`, `revoked` or `expired`: whether `credential` may be used at `now`, given
/// `all` the credentials of the root ([`list`]). A credential whose parent is revoked,
/// expired or gone is `revoked` or `expired` with it.
pub fn state(all: &[Credential], credential: &Credential, now: i64) -> &'static str {
    let mut current = Some(credential);
    for _ in 0..=Chain::MAX_LEN {
        let Some(c) = current else {
            return "live";
        };
        if c.revoked.is_some() {
            return "revoked";
        }
        if !c.is_live(now) {
            return "expired";
        }
        current = match &c.parent {
            None => None,
            Some(id) => match all.iter().find(|p| &p.id == id) {
                Some(parent) => Some(parent),
                None => return "revoked",
            },
        };
    }
    "revoked"
}

/// Exchanges `parent`, already authenticated, for a credential for its chain with
/// `agent` added (contract 7.4). The longer chain must reach something under `config`
/// ([`reach`]), which includes that `agent` may act for the chain's first identity;
/// `refused` with the reason otherwise, and `invalid_argument` on `agent` for a name
/// that is not one, or a chain that would be longer than eight. The new credential
/// expires within [`EXCHANGE_SECONDS`], and never after its parent.
pub fn exchange(
    root: &Root,
    config: &Config,
    parent: &Credential,
    agent: &str,
    now: i64,
) -> Result<Issued> {
    let agent = Identity::agent(agent).map_err(|e| Error::invalid("agent", e.to_string()))?;
    let chain = parent
        .chain
        .then(agent)
        .map_err(|e| Error::invalid("agent", e.to_string()))?;
    reach(config, &chain)?;
    let mut expires = now + EXCHANGE_SECONDS;
    if let Some(at) = parent.expires {
        expires = expires.min(at);
    }
    if expires <= now {
        return Err(Error::refused("the credential expires now"));
    }
    new_credential(root, chain, Some(expires), Some(parent.id.clone()), now)
}

/// Removes the files of exchanged credentials that expired at least
/// [`PRUNE_AFTER_SECONDS`] before `now`, and returns how many. An exchanged credential
/// never outlives its parent, so no live credential names a removed one. Issued
/// credentials are the operator's, and are never removed; nor is a file that cannot be
/// read.
pub fn prune(root_dir: &Path, now: i64) -> Result<usize> {
    let dir = credentials_dir(root_dir);
    let mut removed = 0;
    for credential in list_all(root_dir)?.credentials {
        let gone = credential.parent.is_some()
            && credential
                .expires
                .is_some_and(|at| at.saturating_add(PRUNE_AFTER_SECONDS) <= now);
        if gone {
            let path = dir.join(format!("{}.json", credential.id));
            match fs::remove_file(&path) {
                Ok(()) => removed += 1,
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => return Err(Error::io(format!("remove {}", path.display()), e)),
            }
        }
    }
    Ok(removed)
}

/// Parses a duration such as `90s`, `45m`, `12h` or `30d` into seconds; at most
/// [`MAX_LIFETIME_SECONDS`].
pub fn parse_duration(text: &str) -> Result<i64> {
    let bad = || {
        Error::invalid(
            "expires",
            format!("{text:?} is not a duration such as 90s, 45m, 12h or 30d"),
        )
    };
    let text = text.trim();
    // The unit is the last character, which need not be one byte long.
    let mut chars = text.chars();
    let unit = chars.next_back();
    let digits = chars.as_str();
    let scale = match unit {
        Some('s') => 1,
        Some('m') => 60,
        Some('h') => 3600,
        Some('d') => 86_400,
        _ => return Err(bad()),
    };
    if digits.is_empty() || !digits.bytes().all(|c| c.is_ascii_digit()) {
        return Err(bad());
    }
    let n: i64 = digits.parse().map_err(|_| bad())?;
    let seconds = n.checked_mul(scale).filter(|s| *s > 0).ok_or_else(bad)?;
    if seconds > MAX_LIFETIME_SECONDS {
        return Err(Error::invalid(
            "expires",
            format!("{text:?} is longer than ten years (3650d)"),
        ));
    }
    Ok(seconds)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit::TestRoot;

    const ORG: &str = r#"
schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[agents.review-bot]
owner = "team:platform"
"#;

    fn root() -> (tempfile::TempDir, Root) {
        let tmp = tempfile::tempdir().unwrap();
        let root = TestRoot::with_config(tmp.path().join("root"), ORG).root;
        (tmp, root)
    }

    fn chain(s: &str) -> Chain {
        Chain::parse(s).unwrap()
    }

    const NOW: i64 = 1_796_076_845;

    #[test]
    fn an_issued_token_authenticates_and_its_file_holds_no_token() {
        let (_tmp, root) = root();
        let issued = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let token = &issued.token;
        assert!(token.starts_with("exg_"));
        assert_eq!(token.len(), 4 + ID_LEN + 1 + 64);
        let found = authenticate(root.dir(), token, NOW + 10).unwrap();
        assert_eq!(found, issued.credential);
        let caller = found.caller();
        assert_eq!(caller.trust, IdentityTrust::Credential);
        // The write log gets a reference, not the id a token carries.
        let reference = found.log_ref();
        assert_eq!(caller.credential.as_deref(), Some(reference.as_str()));
        assert_eq!(reference.len(), 16);
        assert!(!reference.contains(&found.id), "{reference}");
        let other = issue(&root, chain("person:alice"), None, NOW).unwrap();
        assert_ne!(other.credential.log_ref(), reference);
        assert_eq!(
            reference,
            sha256_hex(
                format!(
                    "exograph-credential-ref/1\n{}",
                    sha256_hex(token.as_bytes())
                )
                .as_bytes()
            )[..16]
        );
        revoke(&root, &other.credential.id, NOW).unwrap();
        let other = load(root.dir(), &other.credential.id).unwrap().unwrap();

        let path = credentials_dir(root.dir()).join(format!("{}.json", found.id));
        let text = fs::read_to_string(&path).unwrap();
        let secret = token.rsplit('_').next().unwrap();
        assert!(!text.contains(secret), "{text}");
        let stored: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(stored["chain"], "person:alice");
        assert_eq!(stored["token_sha256"], sha256_hex(token.as_bytes()));
        assert!(stored.get("expires").is_none());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = |p: &Path| fs::metadata(p).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode(&path), 0o600);
            assert_eq!(mode(&credentials_dir(root.dir())), 0o700);
        }
        assert_eq!(list(root.dir()).unwrap().len(), 2);
        assert!(list(root.dir()).unwrap().contains(&issued.credential));
        assert!(list(root.dir()).unwrap().contains(&other));
    }

    #[test]
    fn wrong_malformed_expired_and_revoked_tokens_are_refused() {
        let (_tmp, root) = root();
        let issued = issue(&root, chain("person:bob"), Some(NOW + 60), NOW).unwrap();
        let token = issued.token.clone();
        // One hex digit of the secret changed.
        let mut wrong = token.clone();
        let last = wrong.pop().unwrap();
        wrong.push(if last == '0' { '1' } else { '0' });
        assert!(authenticate(root.dir(), &wrong, NOW).is_none());
        for bad in [
            "",
            "exg_",
            "Bearer x",
            "exg_../../exograph_00",
            &token[..token.len() - 1],
            &format!("{token}0"),
            &token.replace("exg_", "exh_"),
        ] {
            assert!(authenticate(root.dir(), bad, NOW).is_none(), "{bad:?}");
        }
        // An id that does not exist, with a well-formed secret.
        let other = format!("exg_000000000000_{}", &token[token.len() - 64..]);
        assert!(authenticate(root.dir(), &other, NOW).is_none());

        assert!(authenticate(root.dir(), &token, NOW + 59).is_some());
        assert!(
            authenticate(root.dir(), &token, NOW + 60).is_none(),
            "expired"
        );

        let revoked = revoke(&root, &issued.credential.id, NOW + 1).unwrap();
        assert_eq!(revoked.revoked, Some(NOW + 1));
        assert!(authenticate(root.dir(), &token, NOW + 2).is_none());
        // A second revoke keeps the first time.
        assert_eq!(
            revoke(&root, &issued.credential.id, NOW + 5)
                .unwrap()
                .revoked,
            Some(NOW + 1)
        );
        assert_eq!(
            revoke(&root, "abcdefabcdef", NOW).unwrap_err().code(),
            "not_found"
        );
    }

    /// The text of a credential file, as `credential issue` writes it, for `id` and
    /// the token whose hash it holds.
    fn credential_file(id: &str, chain: &str, token: &str) -> String {
        format!(
            "{{\"v\":1,\"id\":{id:?},\"chain\":{chain:?},\"created\":\"2026-12-01T00:00:00Z\",\"token_sha256\":\"{}\"}}\n",
            sha256_hex(token.as_bytes())
        )
    }

    /// Audit P1, T-1 (`is_id`, the only path guard of `load`): a token whose id is not
    /// twelve lowercase hex digits is refused before any file is read, even when its
    /// secret is well formed and a file at the path the id spells holds a matching
    /// hash.
    ///
    /// The id `../vaults/ab` is twelve characters long, so the guard must check the
    /// characters and not only the length. With the guard gone, `authenticate` reads
    /// `<root>/vaults/ab.json`, a file outside `credentials/` that anyone who can put a
    /// file under `vaults/` controls, and accepts it.
    #[test]
    fn a_token_whose_id_is_a_path_reads_no_file_outside_credentials() {
        let (_tmp, root) = root();
        let root_dir = root.dir().to_path_buf();
        // A real credential, so that credentials/ exists and `..` resolves through it.
        let real = issue(&root, chain("person:bob"), None, NOW).unwrap();
        assert!(authenticate(&root_dir, &real.token, NOW).is_some());

        let secret = "ab".repeat(32);
        for id in ["../vaults/ab", "../vaults/abcdef"] {
            let token = format!("exg_{id}_{secret}");
            let planted = credentials_dir(&root_dir).join(format!("{id}.json"));
            fs::create_dir_all(planted.parent().unwrap()).unwrap();
            fs::write(&planted, credential_file(id, "person:alice", &token)).unwrap();
            let where_ = fs::canonicalize(&planted).unwrap();
            let credentials = fs::canonicalize(credentials_dir(&root_dir)).unwrap();
            assert!(!where_.starts_with(&credentials), "{}", where_.display());
            assert_eq!(token_id(&token), None, "{token}");
            assert!(
                authenticate(&root_dir, &token, NOW).is_none(),
                "a token naming {id:?} authenticated from a file outside credentials/"
            );
            assert!(load(&root_dir, id).unwrap().is_none(), "{id}");
        }
    }

    /// Audit P1, T-1, second half (`id_of_token`): the secret of a token must be 64
    /// lowercase hex digits for the token to name a credential at all. A malformed
    /// secret names no id, so it is never counted against a credential id by the HTTP
    /// limiter.
    #[test]
    fn a_token_with_a_malformed_secret_names_no_credential() {
        let (_tmp, root) = root();
        let issued = issue(&root, chain("person:bob"), None, NOW).unwrap();
        let id = issued.credential.id.clone();
        assert_eq!(token_id(&issued.token), Some(id.as_str()));
        for secret in ["zz".repeat(32), "ab".repeat(31), "AB".repeat(32)] {
            let token = format!("exg_{id}_{secret}");
            assert_eq!(token_id(&token), None, "{token}");
        }
    }

    /// Audit P1, T-5 (`Credential::from_stored`): a credential file of another format
    /// version, or one whose `parent` is not a credential id, is not a credential.
    #[test]
    fn a_credential_file_of_another_version_or_with_a_bad_parent_is_refused() {
        let (_tmp, root) = root();
        let root_dir = root.dir().to_path_buf();
        let issued = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let dir = credentials_dir(&root_dir);
        let good = fs::read_to_string(dir.join(format!("{}.json", issued.credential.id))).unwrap();

        let other_version = good
            .replace("\"v\":1", "\"v\":2")
            .replace(&issued.credential.id, "0a0a0a0a0a0a");
        assert_ne!(other_version, good);
        fs::write(dir.join("0a0a0a0a0a0a.json"), other_version).unwrap();
        assert!(load(&root_dir, "0a0a0a0a0a0a").is_err(), "v 2");

        let bad_parent = good
            .replace(&issued.credential.id, "0b0b0b0b0b0b")
            .replace("\"created\":", "\"parent\":\"../evil\",\"created\":");
        assert!(bad_parent.contains("\"parent\":\"../evil\""));
        fs::write(dir.join("0b0b0b0b0b0b.json"), bad_parent).unwrap();
        assert!(load(&root_dir, "0b0b0b0b0b0b").is_err(), "parent");

        // Neither shows up as a credential; both are reported as unreadable.
        let listing = list_all(&root_dir).unwrap();
        assert_eq!(listing.credentials.len(), 1);
        assert_eq!(listing.unreadable.len(), 2);
    }

    /// Audit P1, T-6 (`load` and `list_all`): a credential store that cannot be read is
    /// an error, not an empty store. Only a missing file or directory means "no
    /// credential".
    #[test]
    fn a_credential_store_that_cannot_be_read_is_an_error_not_empty() {
        let (_tmp, root) = root();
        let root_dir = root.dir().to_path_buf();
        let dir = credentials_dir(&root_dir);

        // credentials/ is a file: listing it fails, and so does pruning.
        fs::write(&dir, "not a directory\n").unwrap();
        assert!(list_all(&root_dir).is_err(), "list_all");
        assert!(prune(&root_dir, NOW).is_err(), "prune");
        fs::remove_file(&dir).unwrap();

        // credentials/<id>.json is a directory: reading it fails, and the listing says
        // so.
        let issued = issue(&root, chain("person:alice"), None, NOW).unwrap();
        fs::create_dir(dir.join("0c0c0c0c0c0c.json")).unwrap();
        assert!(load(&root_dir, "0c0c0c0c0c0c").is_err(), "load");
        let listing = list_all(&root_dir).unwrap();
        assert_eq!(listing.credentials.len(), 1);
        assert_eq!(listing.credentials[0].id, issued.credential.id);
        assert_eq!(listing.unreadable.len(), 1, "{:?}", listing.unreadable);
    }

    /// Audit P1, T-7 (`state`, what `exograph credential list` prints): a credential
    /// whose parent is revoked is `revoked`, whatever other credentials the root holds
    /// and in whatever order they are listed. Each order is fixed here, so the answer
    /// does not depend on the random credential ids.
    #[test]
    fn the_state_of_a_child_follows_its_own_parent_and_no_other_credential() {
        let (_tmp, root) = root();
        let parent = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let other = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let child = exchange(
            &root,
            &root.config,
            &parent.credential,
            "alice-assistant",
            NOW,
        )
        .unwrap();
        let parent = revoke(&root, &parent.credential.id, NOW + 1).unwrap();
        let (other, child) = (other.credential, child.credential);
        // Every order of the listing gives the same answer.
        for all in [
            vec![other.clone(), parent.clone(), child.clone()],
            vec![parent.clone(), other.clone(), child.clone()],
            vec![child.clone(), other.clone(), parent.clone()],
        ] {
            assert_eq!(state(&all, &child, NOW + 2), "revoked");
            assert_eq!(state(&all, &other, NOW + 2), "live");
            assert_eq!(state(&all, &parent, NOW + 2), "revoked");
        }
        // A child whose parent is not in the listing at all is not live.
        assert_eq!(
            state(&[other.clone(), child.clone()], &child, NOW + 2),
            "revoked"
        );
    }

    #[test]
    fn issue_checks_the_chain() {
        let (_tmp, root) = root();
        let err = issue(
            &root,
            chain("person:bob > agent:alice-assistant"),
            None,
            NOW,
        )
        .unwrap_err();
        assert_eq!(err.code(), "refused");
        assert!(issue(&root, chain("person:carol"), None, NOW).is_err());
        assert!(issue(&root, chain("person:alice"), Some(NOW), NOW).is_err());
        assert!(list(root.dir()).unwrap().is_empty());
    }

    #[test]
    fn exchange_adds_one_agent_for_at_most_an_hour_and_dies_with_its_parent() {
        let (_tmp, root) = root();
        let parent = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let child = exchange(
            &root,
            &root.config,
            &parent.credential,
            "alice-assistant",
            NOW,
        )
        .unwrap();
        assert_eq!(
            child.credential.chain.to_string(),
            "person:alice > agent:alice-assistant"
        );
        assert_eq!(child.credential.expires, Some(NOW + EXCHANGE_SECONDS));
        assert_eq!(
            child.credential.parent.as_deref(),
            Some(parent.credential.id.as_str())
        );
        let grandchild = exchange(
            &root,
            &root.config,
            &child.credential,
            "review-bot",
            NOW + 10,
        )
        .unwrap();
        assert_eq!(grandchild.credential.expires, Some(NOW + EXCHANGE_SECONDS));
        assert!(authenticate(root.dir(), &grandchild.token, NOW + 20).is_some());

        // Never longer than the parent.
        let short = issue(&root, chain("person:alice"), Some(NOW + 100), NOW).unwrap();
        let c = exchange(&root, &root.config, &short.credential, "review-bot", NOW).unwrap();
        assert_eq!(c.credential.expires, Some(NOW + 100));

        // An agent that may not act for the first identity, and names that are not agents.
        let bob = issue(&root, chain("person:bob"), None, NOW).unwrap();
        let err =
            exchange(&root, &root.config, &bob.credential, "alice-assistant", NOW).unwrap_err();
        assert_eq!(err.code(), "refused");
        assert!(
            err.to_string().contains("may not act for person:bob"),
            "{err}"
        );
        assert_eq!(
            exchange(&root, &root.config, &parent.credential, "person:bob", NOW)
                .unwrap_err()
                .code(),
            "invalid_argument"
        );
        assert_eq!(
            exchange(
                &root,
                &root.config,
                &child.credential,
                "alice-assistant",
                NOW
            )
            .unwrap_err()
            .code(),
            "invalid_argument",
            "twice in a chain"
        );

        // Revoking the first revokes the whole line.
        revoke(&root, &parent.credential.id, NOW + 30).unwrap();
        assert!(authenticate(root.dir(), &child.token, NOW + 31).is_none());
        assert!(authenticate(root.dir(), &grandchild.token, NOW + 31).is_none());
        assert!(authenticate(root.dir(), &short.token, NOW + 31).is_some());
        let all = list(root.dir()).unwrap();
        let find = |id: &str| all.iter().find(|c| c.id == id).unwrap();
        assert_eq!(
            state(&all, find(&grandchild.credential.id), NOW + 31),
            "revoked"
        );
        assert_eq!(state(&all, find(&short.credential.id), NOW + 31), "live");
        assert_eq!(
            state(&all, find(&short.credential.id), NOW + 100),
            "expired"
        );
    }

    #[test]
    fn a_line_of_credentials_is_named_by_its_issued_credential() {
        let (_tmp, root) = root();
        let top = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let child = exchange(&root, &root.config, &top.credential, "alice-assistant", NOW).unwrap();
        let grandchild =
            exchange(&root, &root.config, &child.credential, "review-bot", NOW).unwrap();
        let id = |issued: &Issued| issued.credential.id.clone();
        for issued in [&top, &child, &grandchild] {
            let (found, line) = authenticate_line(root.dir(), &issued.token, NOW).unwrap();
            assert_eq!(found.id, id(issued));
            assert_eq!(line, id(&top));
        }
        let all = list(root.dir()).unwrap();
        let by_id: std::collections::HashMap<&str, &Credential> =
            all.iter().map(|c| (c.id.as_str(), c)).collect();
        assert_eq!(
            line_top(&by_id, &grandchild.credential, NOW),
            Some(top.credential.id.as_str())
        );
        // A line whose top is revoked, or a credential that expired, is no line.
        assert_eq!(
            line_top(&by_id, &grandchild.credential, NOW + EXCHANGE_SECONDS),
            None
        );
        revoke(&root, &top.credential.id, NOW).unwrap();
        let all = list(root.dir()).unwrap();
        let by_id: std::collections::HashMap<&str, &Credential> =
            all.iter().map(|c| (c.id.as_str(), c)).collect();
        assert_eq!(line_top(&by_id, &child.credential, NOW), None);
        assert!(authenticate_line(root.dir(), &grandchild.token, NOW).is_none());
    }

    #[test]
    fn expired_exchanged_credentials_are_pruned() {
        let (_tmp, root) = root();
        let parent = issue(&root, chain("person:alice"), Some(NOW + 60), NOW).unwrap();
        let forever = issue(&root, chain("person:alice"), None, NOW).unwrap();
        let mut children = Vec::new();
        for _ in 0..5 {
            children.push(
                exchange(&root, &root.config, &forever.credential, "review-bot", NOW).unwrap(),
            );
        }
        let short = exchange(&root, &root.config, &parent.credential, "review-bot", NOW).unwrap();
        assert_eq!(list(root.dir()).unwrap().len(), 8);
        // Nothing has expired long enough.
        assert_eq!(
            prune(root.dir(), NOW + 60 + PRUNE_AFTER_SECONDS - 1).unwrap(),
            0
        );
        // The short child is gone; its expired parent, issued by hand, stays.
        assert_eq!(
            prune(root.dir(), NOW + 60 + PRUNE_AFTER_SECONDS).unwrap(),
            1
        );
        assert!(load(root.dir(), &short.credential.id).unwrap().is_none());
        assert!(load(root.dir(), &parent.credential.id).unwrap().is_some());
        let later = NOW + EXCHANGE_SECONDS + PRUNE_AFTER_SECONDS;
        assert_eq!(prune(root.dir(), later).unwrap(), 5);
        let left: Vec<String> = list(root.dir())
            .unwrap()
            .into_iter()
            .map(|c| c.id)
            .collect();
        assert_eq!(left.len(), 2);
        assert!(left.contains(&forever.credential.id) && left.contains(&parent.credential.id));
        assert!(authenticate(root.dir(), &forever.token, later).is_some());
        assert!(authenticate(root.dir(), &children[0].token, later).is_none());
    }

    #[test]
    fn durations() {
        assert_eq!(parse_duration("90s").unwrap(), 90);
        assert_eq!(parse_duration("45m").unwrap(), 2700);
        assert_eq!(parse_duration("12h").unwrap(), 43_200);
        assert_eq!(parse_duration("30d").unwrap(), 2_592_000);
        assert_eq!(parse_duration("3650d").unwrap(), MAX_LIFETIME_SECONDS);
        for bad in [
            "3651d",
            "3000000000d",
            "",
            "d",
            "0h",
            "1.5h",
            "-1h",
            "1w",
            "h1",
            "99999999999999999999d",
            // A last character of more than one byte is refused, not split inside.
            "9é",
            "é",
            "30日",
            "1\u{1d4b3}",
            "é1d",
        ] {
            assert!(parse_duration(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn a_far_future_expiry_is_refused_and_one_bad_file_hides_no_other() {
        let (_tmp, root) = root();
        // Past the year 9999 the stored time would not read back.
        let err = issue(
            &root,
            chain("person:alice"),
            Some(NOW + 3_000_000_000 * 86_400),
            NOW,
        )
        .unwrap_err();
        assert_eq!(err.code(), "invalid_argument", "{err}");
        assert!(issue(&root, chain("person:alice"), Some(i64::MAX), NOW).is_err());
        assert!(
            issue(
                &root,
                chain("person:alice"),
                Some(NOW + MAX_LIFETIME_SECONDS + 1),
                NOW
            )
            .is_err()
        );
        let longest = issue(
            &root,
            chain("person:alice"),
            Some(NOW + MAX_LIFETIME_SECONDS),
            NOW,
        )
        .unwrap();
        assert_eq!(
            load(root.dir(), &longest.credential.id).unwrap(),
            Some(longest.credential.clone()),
            "the longest expiry reads back"
        );
        let good = issue(&root, chain("person:bob"), None, NOW).unwrap();

        // A file that does not read back, as a year past 9999 would write.
        let bad = credentials_dir(root.dir()).join("fa005a7f888e.json");
        let text = fs::read_to_string(
            credentials_dir(root.dir()).join(format!("{}.json", good.credential.id)),
        )
        .unwrap()
        .replace(&good.credential.id, "fa005a7f888e")
        .replace(
            "\"created\":\"",
            "\"expires\":\"8215747-12-14T00:00:00Z\",\"created\":\"",
        );
        fs::write(&bad, text).unwrap();
        assert!(load(root.dir(), "fa005a7f888e").is_err());

        let listing = list_all(root.dir()).unwrap();
        let mut ids: Vec<&str> = listing.credentials.iter().map(|c| c.id.as_str()).collect();
        ids.sort();
        let mut want = vec![longest.credential.id.as_str(), good.credential.id.as_str()];
        want.sort();
        assert_eq!(ids, want);
        assert_eq!(listing.unreadable.len(), 1);
        assert!(
            listing.unreadable[0].to_string().contains("fa005a7f888e"),
            "{}",
            listing.unreadable[0]
        );
        assert_eq!(list(root.dir()).unwrap().len(), 2);
        // Another credential is still revoked; the bad one says what to do.
        assert!(revoke(&root, &good.credential.id, NOW + 1).is_ok());
        let err = revoke(&root, "fa005a7f888e", NOW + 1).unwrap_err();
        assert!(err.to_string().contains("remove the file"), "{err}");
    }

    #[test]
    fn same_hash_compares_every_byte() {
        let a = [7u8; 32];
        let mut b = a;
        assert!(same_hash(&a, &b));
        b[31] ^= 1;
        assert!(!same_hash(&a, &b));
        b = a;
        b[0] ^= 0x80;
        assert!(!same_hash(&a, &b));
    }
}
