//! The token format (contract 7.4) and the random source behind it.
//!
//! A token is `exg_<id>_<64 hex digits>`: the credential's id, twelve lowercase hex
//! digits, and 32 random bytes. The server stores the SHA-256 of the whole token and
//! compares hashes in constant time.

use std::io::Read as _;

use exo_hash::{ct_eq, hex_encode, sha256};

use crate::error::{Error, Result};

/// What every token starts with.
pub const TOKEN_PREFIX: &str = "exg_";
/// Hex digits of a credential id.
pub const ID_LEN: usize = 12;
/// Random bytes in a credential id.
pub const ID_BYTES: usize = ID_LEN / 2;
/// Random bytes in a token.
pub const SECRET_BYTES: usize = 32;
/// The length of every token, in bytes.
pub const TOKEN_LEN: usize = 4 + ID_LEN + 1 + SECRET_BYTES * 2;

fn all_lower_hex(s: &str) -> bool {
    for c in s.as_bytes() {
        if !matches!(*c, b'0'..=b'9' | b'a'..=b'f') {
            return false;
        }
    }
    true
}

/// True for twelve lowercase hex digits: a credential id, and so a safe file name.
pub fn is_id(s: &str) -> bool {
    s.len() == ID_LEN && all_lower_hex(s)
}

/// The credential id `token` names, if it has the shape of a token, whether or not
/// there is such a credential. Nothing is read.
pub fn token_id(token: &str) -> Option<&str> {
    let rest = token.strip_prefix(TOKEN_PREFIX)?;
    let (id, secret) = rest.split_once('_')?;
    if is_id(id) && secret.len() == SECRET_BYTES * 2 && all_lower_hex(secret) {
        Some(id)
    } else {
        None
    }
}

/// The SHA-256 of the whole token: what a credential file holds.
pub fn token_hash(token: &str) -> [u8; 32] {
    sha256(token.as_bytes())
}

/// True when `a` and `b` are equal, in a time that does not depend on where they
/// differ.
pub fn same_hash(a: &[u8; 32], b: &[u8; 32]) -> bool {
    ct_eq(a, b)
}

/// The id and the token made of these random bytes.
pub fn format_token(id: &[u8; ID_BYTES], secret: &[u8; SECRET_BYTES]) -> (String, String) {
    let id = hex_encode(id);
    let mut token = String::with_capacity(TOKEN_LEN);
    token.push_str(TOKEN_PREFIX);
    token.push_str(&id);
    token.push('_');
    token.push_str(&hex_encode(secret));
    (id, token)
}

/// Where random bytes come from. Issuing a credential is the only thing that asks.
pub trait RandomSource {
    /// Fills all of `bytes`, or fails. A source never returns `Ok` after filling less.
    fn fill(&mut self, bytes: &mut [u8]) -> Result<()>;
}

/// The operating system's random source, read from `/dev/urandom`. See `NOTES.md` for
/// why it is a file and not `getrandom`.
#[derive(Clone, Copy, Debug, Default)]
pub struct OsRandom;

const URANDOM: &str = "/dev/urandom";

fn random_failed(why: &str) -> Error {
    Error::internal(format!("the system's random source failed: {why}"))
}

impl RandomSource for OsRandom {
    fn fill(&mut self, bytes: &mut [u8]) -> Result<()> {
        let mut file = match std::fs::File::open(URANDOM) {
            Ok(file) => file,
            Err(e) => return Err(random_failed(&e.to_string())),
        };
        let mut filled = 0;
        // A read of a device may be short or interrupted; a thousand of either in a
        // row is a broken source.
        let mut tries = 0;
        while filled < bytes.len() {
            if tries >= 1000 {
                return Err(random_failed("too many short reads"));
            }
            tries += 1;
            match file.read(&mut bytes[filled..]) {
                Ok(0) => return Err(random_failed("end of file")),
                Ok(n) => {
                    filled = match filled.checked_add(n) {
                        Some(sum) if sum <= bytes.len() => sum,
                        _ => return Err(random_failed("a read returned too much")),
                    };
                }
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(random_failed(&e.to_string()));
                    }
                }
            }
        }
        Ok(())
    }
}

/// A new id and token from `random`.
pub fn new_token<R: RandomSource>(random: &mut R) -> Result<(String, String)> {
    let mut id = [0u8; ID_BYTES];
    random.fill(&mut id)?;
    let mut secret = [0u8; SECRET_BYTES];
    random.fill(&mut secret)?;
    Ok(format_token(&id, &secret))
}
