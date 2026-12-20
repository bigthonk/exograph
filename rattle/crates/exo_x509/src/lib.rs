//! exo_x509: X.509 certificates (RFC 5280) for the git transport's TLS client (issue #7):
//! parsing, the signature algorithms the transport accepts, and matching a host name
//! against a certificate's subjectAltName (RFC 6125).
//!
//! It parses what server authentication needs and refuses what it cannot judge: an
//! unknown critical extension, a duplicate extension, a signature or key algorithm
//! outside the short list below, or anything that is not strict DER. Chain building and
//! the trust store are `exo_trust`'s.
//!
//! Signature algorithms: RSA PKCS #1 v1.5 and RSA-PSS with SHA-256/384/512, ECDSA with
//! SHA-256/384/512. Keys: RSA (2048 to 8192 bits) and ECDSA on P-256 and P-384.
//!
//! Nothing panics on any input, and nothing recurses.

// Nested `if`s are kept as plain arms, which CONVENTIONS.md prefers for later proof.
#![allow(clippy::collapsible_if)]

mod cert;
mod name;
mod oids;
mod sig;

pub use cert::{
    BasicConstraints, Certificate, GeneralName, KEY_USAGE_DIGITAL_SIGNATURE,
    KEY_USAGE_KEY_CERT_SIGN, PublicKeyInfo, parse,
};
pub use name::{matches_dns_name, matches_ip};
pub use sig::{SignatureAlgorithm, verify_signature};

/// Why a certificate or a signature was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum X509Error {
    /// Not strict DER, or not the structure RFC 5280 gives.
    Malformed,
    /// An algorithm, key type or curve outside the supported list.
    Unsupported,
    /// An extension marked critical that this crate does not process (RFC 5280,
    /// section 4.2: such a certificate must be refused).
    UnknownCriticalExtension,
    /// The same extension appears twice.
    DuplicateExtension,
    /// The signature does not verify under the key.
    BadSignature,
}

impl std::fmt::Display for X509Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            X509Error::Malformed => "malformed certificate",
            X509Error::Unsupported => "unsupported algorithm or key in certificate",
            X509Error::UnknownCriticalExtension => "certificate has an unknown critical extension",
            X509Error::DuplicateExtension => "certificate repeats an extension",
            X509Error::BadSignature => "signature does not verify",
        })
    }
}

impl std::error::Error for X509Error {}

impl From<exo_der::DerError> for X509Error {
    fn from(_: exo_der::DerError) -> X509Error {
        X509Error::Malformed
    }
}

#[cfg(test)]
mod tests;
