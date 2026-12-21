# exo_rsa

RSA signature verification (RFC 8017): RSASSA-PKCS1-v1_5 and RSASSA-PSS with SHA-256,
SHA-384 and SHA-512, for the certificate and `CertificateVerify` checks of the in-process
git transport (issue #7).

## Done

- `PublicKey::new(n, e)`: n odd, 2048 to 8192 bits; e odd, at least 3, below n.
- `verify_pkcs1v15`: the signature must be exactly the modulus's length and below n, and
  the whole encoded message must equal 00 01 FF..FF 00 DigestInfo (at least eight FF).
  Comparing the whole block, not parsing it, leaves no room for the padding-parsing
  forgeries of lenient verifiers.
- `verify_pss`: MGF1 over the same hash, salt as long as the digest (the only form TLS 1.3
  allows, RFC 8446 section 4.2.3), including moduli whose bit length is 1 mod 8, where
  the encoded message is a byte shorter than the modulus.
- 8 tests (`cargo test -p exo_rsa`): 24 valid signatures from OpenSSL (2048, 2049, 3072
  and 4096-bit keys; three hashes; both schemes; `gen/vectors.py`) all verify; each one
  is refused under the other scheme, another hash, another message, flipped bits, and
  when cut, lengthened or empty; a signature not below n; PSS salts of 0 and 20 bytes;
  a SHA-1 signature; exponent 3; refused keys (1024 bits, bad exponents, e = n, even n,
  8200 bits); the DigestInfo prefixes of RFC 8017.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No SHA-1 (refused, as TLS 1.3 and current certificates refuse it) and no PSS with
  other salt lengths or MGF hashes. A certificate signed that way fails to verify.
- Not constant-time; it handles only public values (see `exo_bignum`).

## Public API

```
pub const MIN_BITS: usize = 2048; pub const MAX_BITS: usize = 8192;
pub enum Hash { Sha256, Sha384, Sha512 }   // output_len, digest(&[&[u8]])
pub enum RsaError { BadKey, BadSignature }
pub struct PublicKey;  PublicKey::new(n_be, e_be), bits()
pub fn verify_pkcs1v15(key, Hash, message, signature) -> Result<(), RsaError>;
pub fn verify_pss(key, Hash, message, signature) -> Result<(), RsaError>;
```

## Standard library

`u8::checked_shl`, `Option::unwrap_or`, `usize::div_ceil`, `Vec::truncate`: in Rattle's
library.

## Worth proving first

No panic on any input; acceptance implies the encoded message equals the expected one.
