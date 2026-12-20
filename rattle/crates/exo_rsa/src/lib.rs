//! exo_rsa: RSA signature verification, RSASSA-PKCS1-v1_5 and RSASSA-PSS (RFC 8017),
//! with SHA-256, SHA-384 and SHA-512. For the git transport's certificate and
//! `CertificateVerify` checks (issue #7).
//!
//! Verification only, on public values, so nothing needs to be constant-time (see
//! `exo_bignum`). The checks fail closed: a signature is accepted only when every byte
//! of the encoded message is what the scheme says. Nothing panics on any input.

use exo_bignum::{BigError, Modulus};
use exo_hash::Sha256;
use exo_sha512::{Sha384, Sha512};

/// The smallest modulus accepted, in bits. Smaller keys are refused, as browsers and the
/// CA/Browser Forum refuse them.
pub const MIN_BITS: usize = 2048;

/// The largest modulus accepted, in bits.
pub const MAX_BITS: usize = exo_bignum::MAX_BITS;

/// The hash of a signature scheme.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Hash {
    Sha256,
    Sha384,
    Sha512,
}

impl Hash {
    /// The digest length in bytes.
    pub fn output_len(self) -> usize {
        match self {
            Hash::Sha256 => 32,
            Hash::Sha384 => 48,
            Hash::Sha512 => 64,
        }
    }

    /// The digest of the concatenation of `parts`.
    pub fn digest(self, parts: &[&[u8]]) -> Vec<u8> {
        match self {
            Hash::Sha256 => {
                let mut h = Sha256::new();
                for p in parts {
                    h.update(p);
                }
                h.finalize().to_vec()
            }
            Hash::Sha384 => {
                let mut h = Sha384::new();
                for p in parts {
                    h.update(p);
                }
                h.finalize().to_vec()
            }
            Hash::Sha512 => {
                let mut h = Sha512::new();
                for p in parts {
                    h.update(p);
                }
                h.finalize().to_vec()
            }
        }
    }

    /// The DER `DigestInfo` header that comes before the digest in PKCS #1 v1.5
    /// (RFC 8017, section 9.2, note 1).
    fn digest_info_prefix(self) -> &'static [u8] {
        match self {
            Hash::Sha256 => &[
                0x30, 0x31, 0x30, 0x0d, 0x06, 0x09, 0x60, 0x86, 0x48, 0x01, 0x65, 0x03, 0x04, 0x02,
                0x01, 0x05, 0x00, 0x04, 0x20,
            ],
            Hash::Sha384 => &[
                0x30, 0x41, 0x30, 0x0d, 0x06, 0x09, 0x60, 0x86, 0x48, 0x01, 0x65, 0x03, 0x04, 0x02,
                0x02, 0x05, 0x00, 0x04, 0x30,
            ],
            Hash::Sha512 => &[
                0x30, 0x51, 0x30, 0x0d, 0x06, 0x09, 0x60, 0x86, 0x48, 0x01, 0x65, 0x03, 0x04, 0x02,
                0x03, 0x05, 0x00, 0x04, 0x40,
            ],
        }
    }
}

/// Why a key or a signature was refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RsaError {
    /// The modulus is even, shorter than [`MIN_BITS`] or longer than [`MAX_BITS`], or
    /// the exponent is even, below 3, or not below the modulus.
    BadKey,
    /// The signature does not verify, or is not of the modulus's length.
    BadSignature,
}

impl std::fmt::Display for RsaError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RsaError::BadKey => f.write_str("unacceptable RSA public key"),
            RsaError::BadSignature => f.write_str("RSA signature does not verify"),
        }
    }
}

impl std::error::Error for RsaError {}

/// An RSA public key.
#[derive(Clone, Debug)]
pub struct PublicKey {
    n: Modulus,
    /// The exponent, big-endian, without leading zeros.
    e: Vec<u8>,
}

impl PublicKey {
    /// The key of a modulus and an exponent, both big-endian (leading zeros allowed).
    pub fn new(n: &[u8], e: &[u8]) -> Result<PublicKey, RsaError> {
        let n = match Modulus::new(n) {
            Ok(m) => m,
            Err(BigError::BadModulus) | Err(BigError::OutOfRange) => return Err(RsaError::BadKey),
        };
        if n.bits() < MIN_BITS || n.bits() > MAX_BITS {
            return Err(RsaError::BadKey);
        }
        let mut start = 0;
        while start < e.len() && e[start] == 0 {
            start += 1;
        }
        let e = e[start..].to_vec();
        // Odd, at least 3 (a one-byte exponent of 1 is refused), and below n.
        let odd = !e.is_empty() && e[e.len() - 1] & 1 == 1;
        if !odd || (e.len() == 1 && e[0] < 3) || n.elem(&e).is_err() {
            return Err(RsaError::BadKey);
        }
        Ok(PublicKey { n, e })
    }

    /// The length of the modulus in bits.
    pub fn bits(&self) -> usize {
        self.n.bits()
    }

    /// RSAVP1 (RFC 8017, section 5.2.2): s^e mod n as `n.byte_len()` bytes, after
    /// checking that the signature has exactly that length and is below n.
    fn open(&self, signature: &[u8]) -> Result<Vec<u8>, RsaError> {
        if signature.len() != self.n.byte_len() {
            return Err(RsaError::BadSignature);
        }
        let s = match self.n.elem(signature) {
            Ok(s) => s,
            Err(_) => return Err(RsaError::BadSignature),
        };
        Ok(self.n.to_be_bytes(&self.n.pow(&s, &self.e)))
    }
}

/// Checks an RSASSA-PKCS1-v1_5 signature over `message` (RFC 8017, section 8.2.2): the
/// encoded message must be exactly 00 01 FF..FF 00 DigestInfo, with at least eight FF.
pub fn verify_pkcs1v15(
    key: &PublicKey,
    hash: Hash,
    message: &[u8],
    signature: &[u8],
) -> Result<(), RsaError> {
    let em = key.open(signature)?;
    let digest = hash.digest(&[message]);
    let prefix = hash.digest_info_prefix();
    let t_len = prefix.len() + digest.len();
    // 3 bytes of framing and at least 8 of padding.
    if em.len() < t_len + 11 {
        return Err(RsaError::BadSignature);
    }
    let mut expected = Vec::with_capacity(em.len());
    expected.push(0x00);
    expected.push(0x01);
    let ps = em.len() - t_len - 3;
    let mut i = 0;
    while i < ps {
        expected.push(0xff);
        i += 1;
    }
    expected.push(0x00);
    expected.extend_from_slice(prefix);
    expected.extend_from_slice(&digest);
    if em != expected {
        return Err(RsaError::BadSignature);
    }
    Ok(())
}

/// MGF1 (RFC 8017, appendix B.2.1): `len` bytes of mask from `seed`.
fn mgf1(hash: Hash, seed: &[u8], len: usize) -> Vec<u8> {
    let mut out = Vec::with_capacity(len + hash.output_len());
    let mut counter: u32 = 0;
    while out.len() < len {
        let block = hash.digest(&[seed, &counter.to_be_bytes()]);
        out.extend_from_slice(&block);
        counter = counter.wrapping_add(1);
    }
    out.truncate(len);
    out
}

/// Checks an RSASSA-PSS signature over `message` (RFC 8017, section 8.1.2), with MGF1 over
/// the same hash and a salt as long as the digest: the only form TLS 1.3 allows
/// (RFC 8446, section 4.2.3) and the one certificates use with these hashes.
pub fn verify_pss(
    key: &PublicKey,
    hash: Hash,
    message: &[u8],
    signature: &[u8],
) -> Result<(), RsaError> {
    let opened = key.open(signature)?;
    let h_len = hash.output_len();
    let s_len = h_len;
    let em_bits = key.bits() - 1;
    let em_len = em_bits.div_ceil(8);
    // I2OSP(m, emLen): when emLen is one byte shorter than the modulus, the first byte of
    // the opened value must be zero.
    let em: &[u8] = if em_len < opened.len() {
        if opened[0] != 0 {
            return Err(RsaError::BadSignature);
        }
        &opened[1..]
    } else {
        &opened
    };
    if em.len() != em_len || em_len < h_len + s_len + 2 || em[em_len - 1] != 0xbc {
        return Err(RsaError::BadSignature);
    }
    let db_len = em_len - h_len - 1;
    let masked_db = &em[..db_len];
    let h = &em[db_len..em_len - 1];
    // The top 8 × emLen - emBits bits of the first byte must be zero.
    let unused_bits = 8 * em_len - em_bits;
    let top_mask: u8 = 0xffu8.checked_shl(8 - unused_bits as u32).unwrap_or(0);
    if masked_db[0] & top_mask != 0 {
        return Err(RsaError::BadSignature);
    }
    let mask = mgf1(hash, h, db_len);
    let mut db = Vec::with_capacity(db_len);
    let mut i = 0;
    while i < db_len {
        db.push(masked_db[i] ^ mask[i]);
        i += 1;
    }
    db[0] &= !top_mask;
    // DB = PS (zeros) || 0x01 || salt.
    let ps_len = db_len - s_len - 1;
    i = 0;
    while i < ps_len {
        if db[i] != 0 {
            return Err(RsaError::BadSignature);
        }
        i += 1;
    }
    if db[ps_len] != 0x01 {
        return Err(RsaError::BadSignature);
    }
    let salt = &db[ps_len + 1..];
    let m_hash = hash.digest(&[message]);
    let h2 = hash.digest(&[&[0u8; 8], &m_hash, salt]);
    if h2 != h {
        return Err(RsaError::BadSignature);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
