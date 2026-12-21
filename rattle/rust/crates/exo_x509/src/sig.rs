//! The signature algorithms accepted, read from an `AlgorithmIdentifier`, and checking a
//! signature under a certificate's key.

use crate::X509Error;
use crate::cert::PublicKeyInfo;
use crate::oids;
use exo_der::{Reader, tag};

/// A signature algorithm: the scheme and its hash.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SignatureAlgorithm {
    RsaPkcs1Sha256,
    RsaPkcs1Sha384,
    RsaPkcs1Sha512,
    /// RSA-PSS with MGF1 over the same hash and a salt as long as the digest.
    RsaPssSha256,
    RsaPssSha384,
    RsaPssSha512,
    EcdsaSha256,
    EcdsaSha384,
    EcdsaSha512,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum HashKind {
    Sha256,
    Sha384,
    Sha512,
}

impl HashKind {
    fn len(self) -> u64 {
        match self {
            HashKind::Sha256 => 32,
            HashKind::Sha384 => 48,
            HashKind::Sha512 => 64,
        }
    }

    fn digest(self, message: &[u8]) -> Vec<u8> {
        match self {
            HashKind::Sha256 => exo_hash::sha256(message).to_vec(),
            HashKind::Sha384 => exo_sha512::sha384(message).to_vec(),
            HashKind::Sha512 => exo_sha512::sha512(message).to_vec(),
        }
    }

    fn rsa(self) -> exo_rsa::Hash {
        match self {
            HashKind::Sha256 => exo_rsa::Hash::Sha256,
            HashKind::Sha384 => exo_rsa::Hash::Sha384,
            HashKind::Sha512 => exo_rsa::Hash::Sha512,
        }
    }
}

impl SignatureAlgorithm {
    fn hash(self) -> HashKind {
        match self {
            SignatureAlgorithm::RsaPkcs1Sha256
            | SignatureAlgorithm::RsaPssSha256
            | SignatureAlgorithm::EcdsaSha256 => HashKind::Sha256,
            SignatureAlgorithm::RsaPkcs1Sha384
            | SignatureAlgorithm::RsaPssSha384
            | SignatureAlgorithm::EcdsaSha384 => HashKind::Sha384,
            SignatureAlgorithm::RsaPkcs1Sha512
            | SignatureAlgorithm::RsaPssSha512
            | SignatureAlgorithm::EcdsaSha512 => HashKind::Sha512,
        }
    }
}

fn hash_of_oid(oid: &[u8]) -> Option<HashKind> {
    if oid == oids::SHA256 {
        Some(HashKind::Sha256)
    } else if oid == oids::SHA384 {
        Some(HashKind::Sha384)
    } else if oid == oids::SHA512 {
        Some(HashKind::Sha512)
    } else {
        None
    }
}

/// A hash `AlgorithmIdentifier` (contents of the SEQUENCE): one of the three hashes,
/// with NULL or no parameters (both are in use).
fn hash_algorithm(value: &[u8]) -> Result<HashKind, X509Error> {
    let mut r = Reader::new(value);
    let oid = exo_der::oid(r.expect(tag::OID)?)?;
    if r.optional(tag::NULL)?
        .is_some_and(|null| !null.value.is_empty())
    {
        return Err(X509Error::Malformed);
    }
    r.finish()?;
    match hash_of_oid(oid) {
        Some(h) => Ok(h),
        None => Err(X509Error::Unsupported),
    }
}

/// RSASSA-PSS-params (RFC 4055, section 3.1), accepted only with an explicit hash, MGF1
/// over the same hash, and a salt length equal to the digest's. A field left out takes its
/// DEFAULT (SHA-1, MGF1 with SHA-1, a salt of 20), none of which is accepted, so the
/// algorithm is unsupported rather than malformed. The trailer field must be absent (its
/// only value is the default, which DER leaves out).
fn pss_params(value: &[u8]) -> Result<SignatureAlgorithm, X509Error> {
    let mut r = Reader::new(value);
    // Each field is EXPLICIT: [n] holds one value.
    let hash = match r.optional(tag::context_constructed(0))? {
        Some(w) => {
            let mut hash_wrapper = Reader::new(w.value);
            let hash = hash_algorithm(hash_wrapper.expect(tag::SEQUENCE)?);
            hash_wrapper.finish()?;
            Some(hash)
        }
        None => None,
    };
    let mgf_hash = match r.optional(tag::context_constructed(1))? {
        Some(w) => {
            let mut mgf_wrapper = Reader::new(w.value);
            let mut mgf = Reader::new(mgf_wrapper.expect(tag::SEQUENCE)?);
            mgf_wrapper.finish()?;
            let is_mgf1 = exo_der::oid(mgf.expect(tag::OID)?)? == oids::MGF1;
            let params = mgf.read()?;
            mgf.finish()?;
            if is_mgf1 {
                if params.tag != tag::SEQUENCE {
                    return Err(X509Error::Malformed);
                }
                Some(hash_algorithm(params.value))
            } else {
                Some(Err(X509Error::Unsupported))
            }
        }
        None => None,
    };
    let salt = match r.optional(tag::context_constructed(2))? {
        Some(w) => {
            let mut salt_wrapper = Reader::new(w.value);
            let salt = exo_der::small_unsigned(salt_wrapper.expect(tag::INTEGER)?)?;
            salt_wrapper.finish()?;
            salt
        }
        None => 20,
    };
    r.finish()?;

    // Malformed wins over unsupported, whichever field it is in.
    if hash == Some(Err(X509Error::Malformed)) || mgf_hash == Some(Err(X509Error::Malformed)) {
        return Err(X509Error::Malformed);
    }
    let hash = match hash {
        Some(h) => h?,
        None => return Err(X509Error::Unsupported),
    };
    let mgf_hash = match mgf_hash {
        Some(h) => h?,
        None => return Err(X509Error::Unsupported),
    };
    if mgf_hash != hash || salt != hash.len() {
        return Err(X509Error::Unsupported);
    }
    Ok(match hash {
        HashKind::Sha256 => SignatureAlgorithm::RsaPssSha256,
        HashKind::Sha384 => SignatureAlgorithm::RsaPssSha384,
        HashKind::Sha512 => SignatureAlgorithm::RsaPssSha512,
    })
}

/// A signature `AlgorithmIdentifier` (contents of the SEQUENCE). PKCS #1 v1.5 takes NULL
/// parameters (RFC 4055, section 5), ECDSA none (RFC 5758, section 3.2).
pub(crate) fn parse_algorithm(value: &[u8]) -> Result<SignatureAlgorithm, X509Error> {
    let mut r = Reader::new(value);
    let oid = exo_der::oid(r.expect(tag::OID)?)?;
    let pkcs1 = if oid == oids::SHA256_WITH_RSA {
        Some(SignatureAlgorithm::RsaPkcs1Sha256)
    } else if oid == oids::SHA384_WITH_RSA {
        Some(SignatureAlgorithm::RsaPkcs1Sha384)
    } else if oid == oids::SHA512_WITH_RSA {
        Some(SignatureAlgorithm::RsaPkcs1Sha512)
    } else {
        None
    };
    if let Some(alg) = pkcs1 {
        if !r.expect(tag::NULL)?.is_empty() {
            return Err(X509Error::Malformed);
        }
        r.finish()?;
        return Ok(alg);
    }
    let ecdsa = if oid == oids::ECDSA_SHA256 {
        Some(SignatureAlgorithm::EcdsaSha256)
    } else if oid == oids::ECDSA_SHA384 {
        Some(SignatureAlgorithm::EcdsaSha384)
    } else if oid == oids::ECDSA_SHA512 {
        Some(SignatureAlgorithm::EcdsaSha512)
    } else {
        None
    };
    if let Some(alg) = ecdsa {
        r.finish()?;
        return Ok(alg);
    }
    if oid == oids::RSA_PSS {
        let params = r.expect(tag::SEQUENCE)?;
        r.finish()?;
        return pss_params(params);
    }
    Err(X509Error::Unsupported)
}

/// Checks `signature` over `message` with `algorithm` under `key`. The key's type must
/// fit the algorithm: an RSA key for the RSA schemes, an EC key for ECDSA.
pub fn verify_signature(
    algorithm: SignatureAlgorithm,
    key: &PublicKeyInfo,
    message: &[u8],
    signature: &[u8],
) -> Result<(), X509Error> {
    let hash = algorithm.hash();
    match (algorithm, key) {
        (
            SignatureAlgorithm::RsaPkcs1Sha256
            | SignatureAlgorithm::RsaPkcs1Sha384
            | SignatureAlgorithm::RsaPkcs1Sha512,
            PublicKeyInfo::Rsa { n, e },
        ) => {
            let k = match exo_rsa::PublicKey::new(n, e) {
                Ok(k) => k,
                Err(_) => return Err(X509Error::Unsupported),
            };
            match exo_rsa::verify_pkcs1v15(&k, hash.rsa(), message, signature) {
                Ok(()) => Ok(()),
                Err(_) => Err(X509Error::BadSignature),
            }
        }
        (
            SignatureAlgorithm::RsaPssSha256
            | SignatureAlgorithm::RsaPssSha384
            | SignatureAlgorithm::RsaPssSha512,
            PublicKeyInfo::Rsa { n, e },
        ) => {
            let k = match exo_rsa::PublicKey::new(n, e) {
                Ok(k) => k,
                Err(_) => return Err(X509Error::Unsupported),
            };
            match exo_rsa::verify_pss(&k, hash.rsa(), message, signature) {
                Ok(()) => Ok(()),
                Err(_) => Err(X509Error::BadSignature),
            }
        }
        (
            SignatureAlgorithm::EcdsaSha256
            | SignatureAlgorithm::EcdsaSha384
            | SignatureAlgorithm::EcdsaSha512,
            PublicKeyInfo::Ec { curve, point },
        ) => {
            let k = match exo_ecdsa::PublicKey::from_sec1(*curve, point) {
                Ok(k) => k,
                Err(_) => return Err(X509Error::Unsupported),
            };
            match exo_ecdsa::verify(&k, &hash.digest(message), signature) {
                Ok(()) => Ok(()),
                Err(_) => Err(X509Error::BadSignature),
            }
        }
        _ => Err(X509Error::Unsupported),
    }
}
