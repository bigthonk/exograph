//! exo_trust: whether a TLS server's certificate chain is trusted for a host (issue #7):
//! the system trust store, PEM, and path building from the server's certificate to a
//! trust anchor (RFC 5280, section 6, for the cases server authentication needs).
//!
//! A trust anchor is a store certificate's subject and key (as in rustls's webpki): its
//! own signature, validity and other extensions are not checked, so a SHA-1 self-signed
//! root still anchors. A store certificate with nameConstraints anchors nothing, since
//! they are not processed.
//!
//! The leaf must be valid at `now`, not a CA, allowed for server authentication (if it
//! has extKeyUsage) and for digital signatures (if it has keyUsage), and must name the
//! host in its subjectAltName. Each intermediate must be valid at `now`, a CA by
//! basicConstraints, within its pathLenConstraint, allowed to sign certificates (if it
//! has keyUsage) and for server authentication (if it has extKeyUsage). A certificate
//! with nameConstraints is refused, since they are not processed.
//!
//! Path building tries the server's certificates in any order, backtracks, uses each
//! certificate once per path, and is bounded: at most 16 certificates from the server,
//! 6 intermediates in a path and 64 signature checks per verification. Nothing recurses.

// Nested `if`s are kept as plain arms, which CONVENTIONS.md prefers for later proof.
#![allow(clippy::collapsible_if)]

mod host;
mod pem;

pub use host::{Host, parse_host};
pub use pem::{base64_decode, certificates};

use exo_x509::{
    Certificate, KEY_USAGE_DIGITAL_SIGNATURE, KEY_USAGE_KEY_CERT_SIGN, X509Error, matches_dns_name,
    matches_ip, parse, verify_signature,
};

/// Most certificates a server may send.
pub const MAX_PRESENTED: usize = 16;
/// Most intermediates between the leaf and the anchor.
pub const MAX_INTERMEDIATES: usize = 6;
/// Most signature checks in one verification.
pub const MAX_SIGNATURE_CHECKS: usize = 64;
/// Largest trust store file read.
pub const MAX_STORE_BYTES: usize = 16 << 20;

/// Where the system trust store is looked for when `SSL_CERT_FILE` is not set, in this
/// order: Debian and Ubuntu, Fedora and RHEL, openSUSE, older RHEL, Alpine and macOS.
pub const SYSTEM_STORE_FILES: [&str; 6] = [
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/etc/pki/tls/cacert.pem",
    "/etc/ssl/cert.pem",
];

/// Why a chain was not trusted, or a store not loaded.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TrustError {
    /// The server sent no certificate, or more than `MAX_PRESENTED`.
    BadChainLength,
    /// The server's certificate could not be read.
    BadCertificate(X509Error),
    /// `now` is before the leaf's notBefore.
    NotYetValid,
    /// `now` is after the leaf's notAfter.
    Expired,
    /// The leaf is a CA, is limited to other purposes, or has nameConstraints.
    NotForServers,
    /// The host is not one of the leaf's subjectAltNames, or is not a host name.
    NameMismatch,
    /// No path from the leaf to a trust anchor passes the checks.
    UnknownIssuer,
    /// The path search reached `MAX_SIGNATURE_CHECKS` without finding a path.
    TooManySteps,
    /// No trust store file was found, or none could be read.
    NoStore(String),
    /// The trust store holds no usable certificate.
    EmptyStore(String),
}

impl std::fmt::Display for TrustError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            TrustError::BadChainLength => write!(f, "server sent no certificates or too many"),
            TrustError::BadCertificate(e) => write!(f, "server certificate: {e}"),
            TrustError::NotYetValid => write!(f, "server certificate is not yet valid"),
            TrustError::Expired => write!(f, "server certificate has expired"),
            TrustError::NotForServers => {
                write!(f, "server certificate is not for TLS server authentication")
            }
            TrustError::NameMismatch => write!(f, "server certificate is not for this host"),
            TrustError::UnknownIssuer => {
                write!(f, "server certificate is not issued by a trusted authority")
            }
            TrustError::TooManySteps => write!(f, "server certificate chain is too complex"),
            TrustError::NoStore(why) => write!(f, "no trust store: {why}"),
            TrustError::EmptyStore(path) => write!(f, "trust store {path} has no certificates"),
        }
    }
}

impl std::error::Error for TrustError {}

/// Trust anchors, as the DER of the store's certificates that parse.
#[derive(Clone, Debug, Default)]
pub struct TrustStore {
    anchors: Vec<Vec<u8>>,
    skipped: usize,
}

impl TrustStore {
    /// The certificates of PEM `text`. Blocks that are not base64 and certificates that do
    /// not parse are skipped and counted: a store with one odd entry still loads.
    pub fn from_pem(text: &[u8]) -> TrustStore {
        let (ders, mut skipped) = certificates(text);
        let mut anchors = Vec::new();
        for der in ders {
            if parse(&der).is_ok() {
                anchors.push(der);
            } else {
                skipped += 1;
            }
        }
        TrustStore { anchors, skipped }
    }

    /// The certificates of the PEM file at `path`.
    pub fn from_file(path: &str) -> Result<TrustStore, TrustError> {
        let text = match read_at_most(path, MAX_STORE_BYTES) {
            Ok(Some(t)) => t,
            Ok(None) => return Err(TrustError::NoStore(format!("{path}: larger than 16 MiB"))),
            Err(e) => return Err(TrustError::NoStore(format!("{path}: {e}"))),
        };
        let store = TrustStore::from_pem(&text);
        if store.anchors.is_empty() {
            return Err(TrustError::EmptyStore(path.to_string()));
        }
        Ok(store)
    }

    /// The system store: the file `SSL_CERT_FILE` names if it is set (and then only that
    /// file, so a wrong setting is an error, not a fallback), else the first of
    /// `SYSTEM_STORE_FILES` that exists.
    pub fn system() -> Result<TrustStore, TrustError> {
        let path = match std::env::var("SSL_CERT_FILE") {
            Ok(p) if !p.is_empty() => return TrustStore::from_file(&p),
            _ => SYSTEM_STORE_FILES
                .iter()
                .find(|p| std::path::Path::new(p).is_file()),
        };
        match path {
            Some(p) => TrustStore::from_file(p),
            None => Err(TrustError::NoStore(
                "set SSL_CERT_FILE to a PEM file of CA certificates".to_string(),
            )),
        }
    }

    /// How many anchors the store holds.
    pub fn len(&self) -> usize {
        self.anchors.len()
    }

    /// True when the store holds no anchor.
    pub fn is_empty(&self) -> bool {
        self.anchors.is_empty()
    }

    /// How many entries were skipped when loading.
    pub fn skipped(&self) -> usize {
        self.skipped
    }
}

/// The file at `path`, or None when it is longer than `limit`; it stops reading one
/// byte past the limit, so a huge file is not read whole.
fn read_at_most(path: &str, limit: usize) -> std::io::Result<Option<Vec<u8>>> {
    use std::io::Read;
    let mut file = std::fs::File::open(path)?;
    let mut text = Vec::new();
    let mut buffer = vec![0u8; 1 << 16];
    loop {
        let n = match file.read(&mut buffer) {
            Ok(n) => n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        };
        if n == 0 {
            return Ok(Some(text));
        }
        text.extend_from_slice(&buffer[..n]);
        if text.len() > limit {
            return Ok(None);
        }
    }
}

fn valid_at(c: &Certificate, now: i64) -> bool {
    c.not_before <= now && now <= c.not_after
}

/// The leaf's own checks.
fn check_leaf(leaf: &Certificate, host: &str, now: i64) -> Result<(), TrustError> {
    if now < leaf.not_before {
        return Err(TrustError::NotYetValid);
    }
    if now > leaf.not_after {
        return Err(TrustError::Expired);
    }
    if leaf.basic_constraints.is_some_and(|b| b.ca)
        || !leaf.allows_server_auth()
        || !leaf.allows_key_usage(KEY_USAGE_DIGITAL_SIGNATURE)
        || leaf.has_name_constraints
    {
        return Err(TrustError::NotForServers);
    }
    let names: &[exo_x509::GeneralName] = match &leaf.subject_alt_names {
        Some(n) => n,
        None => &[],
    };
    let matched = match parse_host(host) {
        Some(Host::Ip(ip)) => matches_ip(names, &ip),
        Some(Host::Dns(name)) => matches_dns_name(names, &name),
        None => false,
    };
    if !matched {
        return Err(TrustError::NameMismatch);
    }
    Ok(())
}

/// Whether `ca` may issue the next certificate down a path, given how many intermediates
/// are already below it.
fn may_issue(ca: &Certificate, below: usize, now: i64) -> bool {
    let constraints = match ca.basic_constraints {
        Some(b) if b.ca => b,
        _ => return false,
    };
    if let Some(n) = constraints.path_len {
        if (below as u64) > n {
            return false;
        }
    }
    valid_at(ca, now)
        && ca.allows_key_usage(KEY_USAGE_KEY_CERT_SIGN)
        && ca.allows_server_auth()
        && !ca.has_name_constraints
        && ca.signature_algorithm.is_some()
}

/// One step of the search: a certificate of the path, and the next candidate issuer to
/// try for it (anchors first, then the server's other certificates).
struct Frame {
    node: usize,
    next: usize,
}

/// Checks a server's `chain` (leaf first, as sent) for `host` at `now` (Unix seconds)
/// against `store`.
pub fn verify_server(
    store: &TrustStore,
    chain: &[&[u8]],
    host: &str,
    now: i64,
) -> Result<(), TrustError> {
    if chain.is_empty() || chain.len() > MAX_PRESENTED {
        return Err(TrustError::BadChainLength);
    }
    let leaf = match parse(chain[0]) {
        Ok(c) => c,
        Err(e) => return Err(TrustError::BadCertificate(e)),
    };
    check_leaf(&leaf, host, now)?;

    // The server's other certificates; one that does not parse is left out (it cannot
    // be part of a path), as is one that repeats the leaf.
    let mut nodes: Vec<Certificate> = vec![leaf];
    for der in &chain[1..] {
        if let Ok(c) = parse(der) {
            if c.der != nodes[0].der {
                nodes.push(c);
            }
        }
    }
    // An anchor with nameConstraints is left out: they are not processed, so such a
    // root could otherwise vouch for names outside its constraints.
    let mut anchors: Vec<Certificate> = Vec::new();
    for der in &store.anchors {
        if let Ok(c) = parse(der) {
            if !c.has_name_constraints {
                anchors.push(c);
            }
        }
    }

    let candidates = anchors.len() + nodes.len() - 1;
    let mut checks = 0usize;
    let mut stack = vec![Frame { node: 0, next: 0 }];
    while let Some(top) = stack.last_mut() {
        if top.next >= candidates {
            stack.pop();
            continue;
        }
        let candidate = top.next;
        top.next += 1;
        let child = &nodes[top.node];
        let algorithm = match child.signature_algorithm {
            Some(a) => a,
            None => {
                // Nothing verifies this certificate's signature; give up on it.
                stack.pop();
                continue;
            }
        };
        if candidate < anchors.len() {
            let anchor = &anchors[candidate];
            if anchor.subject != child.issuer {
                continue;
            }
            if checks == MAX_SIGNATURE_CHECKS {
                return Err(TrustError::TooManySteps);
            }
            checks += 1;
            if verify_signature(algorithm, &anchor.public_key, child.tbs, child.signature).is_ok() {
                return Ok(());
            }
            continue;
        }
        let index = candidate - anchors.len() + 1;
        let ca = &nodes[index];
        let depth = stack.len(); // certificates in the path so far, the leaf included
        if ca.subject != child.issuer
            || depth > MAX_INTERMEDIATES
            || stack.iter().any(|f| f.node == index)
            || !may_issue(ca, depth - 1, now)
        {
            continue;
        }
        if checks == MAX_SIGNATURE_CHECKS {
            return Err(TrustError::TooManySteps);
        }
        checks += 1;
        if verify_signature(algorithm, &ca.public_key, child.tbs, child.signature).is_ok() {
            stack.push(Frame {
                node: index,
                next: 0,
            });
        }
    }
    Err(TrustError::UnknownIssuer)
}

#[cfg(test)]
mod tests;
