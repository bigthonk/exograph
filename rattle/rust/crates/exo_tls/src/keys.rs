//! The TLS 1.3 key schedule (RFC 8446, section 7) for SHA-256 and the record keys of
//! TLS_CHACHA20_POLY1305_SHA256.

use exo_hash::{SHA256_LEN, Sha256, sha256};
use exo_hkdf::{HmacSha256, hkdf_expand, hkdf_extract};

pub type Secret = [u8; SHA256_LEN];

/// HKDF-Expand-Label (section 7.1): `label` without its "tls13 " prefix. The lengths used
/// here are 12, 32 and 64 at most, so the expansion cannot fail.
pub fn expand_label(secret: &[u8], label: &[u8], context: &[u8], out: &mut [u8]) {
    let mut info = Vec::with_capacity(4 + 6 + label.len() + context.len());
    info.extend_from_slice(&(out.len() as u16).to_be_bytes());
    info.push((6 + label.len()) as u8);
    info.extend_from_slice(b"tls13 ");
    info.extend_from_slice(label);
    info.push(context.len() as u8);
    info.extend_from_slice(context);
    // At most 255 * 32 bytes are refused; nothing here asks for more than 32.
    let _ = hkdf_expand(secret, &info, out);
}

/// Derive-Secret (section 7.1) with the transcript hash already taken.
pub fn derive_secret(secret: &[u8], label: &[u8], transcript_hash: &[u8]) -> Secret {
    let mut out = [0u8; SHA256_LEN];
    expand_label(secret, label, transcript_hash, &mut out);
    out
}

/// The secrets of a full handshake without a PSK, in the order they are made.
pub struct Schedule {
    handshake_secret: Secret,
}

impl Schedule {
    /// From the (EC)DHE shared secret: Early Secret with no PSK, then Handshake Secret.
    pub fn new(shared: &[u8]) -> Schedule {
        let early = hkdf_extract(&[], &[0u8; SHA256_LEN]);
        let derived = derive_secret(&early, b"derived", &sha256(b""));
        Schedule {
            handshake_secret: hkdf_extract(&derived, shared),
        }
    }

    /// client_handshake_traffic_secret and server_handshake_traffic_secret, over the
    /// transcript hash of ClientHello..ServerHello.
    pub fn handshake_traffic(&self, hello_hash: &[u8]) -> (Secret, Secret) {
        (
            derive_secret(&self.handshake_secret, b"c hs traffic", hello_hash),
            derive_secret(&self.handshake_secret, b"s hs traffic", hello_hash),
        )
    }

    /// client_application_traffic_secret_0 and server_application_traffic_secret_0, over
    /// the transcript hash of ClientHello..server Finished.
    pub fn application_traffic(&self, finished_hash: &[u8]) -> (Secret, Secret) {
        let derived = derive_secret(&self.handshake_secret, b"derived", &sha256(b""));
        let master = hkdf_extract(&derived, &[0u8; SHA256_LEN]);
        (
            derive_secret(&master, b"c ap traffic", finished_hash),
            derive_secret(&master, b"s ap traffic", finished_hash),
        )
    }
}

/// The Finished MAC (section 4.4.4) for a traffic secret over a transcript hash.
pub fn finished_mac(traffic_secret: &[u8], transcript_hash: &[u8]) -> Secret {
    let mut key = [0u8; SHA256_LEN];
    expand_label(traffic_secret, b"finished", &[], &mut key);
    let mut mac = HmacSha256::new(&key);
    mac.update(transcript_hash);
    mac.finalize()
}

/// The next traffic secret after a KeyUpdate (section 7.2).
pub fn next_traffic_secret(secret: &[u8]) -> Secret {
    let mut out = [0u8; SHA256_LEN];
    expand_label(secret, b"traffic upd", &[], &mut out);
    out
}

/// The running transcript hash: every handshake message, as sent, in order.
#[derive(Clone)]
pub struct Transcript {
    hash: Sha256,
}

impl Transcript {
    pub fn new() -> Transcript {
        Transcript {
            hash: Sha256::new(),
        }
    }

    pub fn add(&mut self, message: &[u8]) {
        self.hash.update(message);
    }

    /// The hash of what has been added so far; the transcript goes on.
    pub fn current(&self) -> Secret {
        self.hash.clone().finalize()
    }
}
