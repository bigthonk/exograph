# exo_ecdsa

ECDSA verification on P-256 and P-384 (FIPS 186-5, SEC 1), for the certificate and
`CertificateVerify` checks of the in-process git transport (issue #7). github.com's
certificate is P-256, signed by a P-256 CA that a P-384 root signs.

## Done

- `PublicKey::from_sec1`: uncompressed points only (04 || X || Y), coordinates below p,
  on the curve.
- `verify` (DER `Ecdsa-Sig-Value`) and `verify_raw` (r, s): r and s in [1, n - 1]; the
  digest truncated to the order's length; u1 G + u2 Q in one pass (Shamir's trick) in
  Jacobian coordinates (dbl-2001-b and add-2007-bl for a = -3, with the cases P = Q,
  P = -Q and infinity handled); a result at infinity refused.
- `parse_signature`: strict DER, short-form lengths, no negative INTEGER, no needless
  leading zero, nothing after the SEQUENCE.
- The caller hashes: the crate takes the digest, so it has no hash dependency.
- 8 tests (`cargo test -p exo_ecdsa`): 12 OpenSSL signatures (both curves with SHA-256,
  SHA-384 and SHA-512, `gen/vectors.py`) verify; each is refused for another digest,
  another key and flipped bits, and a change past the order's length is not seen
  (truncation); (r, n - s) verifies, as in OpenSSL; r or s of 0, n, s + n and too long;
  keys off the curve, compressed, at infinity, short, x = p, of the wrong curve; eight
  DER malformations; k G against OpenSSL for k = 1, 2, 3, 0xdeadbeef and n - 1; P + P,
  P - P, O + P, 2O and n G.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No compressed points, no P-521, no Ed25519: none is needed for github.com or the hosts
  checked (gitlab.com uses RSA-PSS).
- Not constant-time; it handles only public values (see `exo_bignum`).

## Public API

```
pub enum Curve { P256, P384 }       // size()
pub enum EcdsaError { BadKey, BadSignature }
pub struct PublicKey;  PublicKey::from_sec1(Curve, bytes), curve()
pub fn verify(key, digest, signature_der) -> Result<(), EcdsaError>;
pub fn verify_raw(key, digest, r_be, s_be) -> Result<(), EcdsaError>;
pub fn parse_signature(der) -> Option<(&[u8], &[u8])>;
```

## Standard library

Only `exo_bignum` and slices; nothing new from Rattle's library.

## Worth proving first

No panic on any input; `parse_signature` accepts exactly strict DER.
