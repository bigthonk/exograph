# exo_x509

X.509 certificates (RFC 5280) for the in-process git transport's TLS client (issue #7):
parsing, the accepted signature algorithms, and host-name matching (RFC 6125). Chain
building and the trust store are `exo_trust`'s.

## Done

- `parse`: one certificate, nothing after it. Version 1 to 3; the serial as a minimal
  INTEGER (negative and over-long serials, which some CAs issued, are read); the signature
  algorithm inside the signed part must equal the one outside, byte for byte; issuer and
  subject kept as their encoded Names (compared byte for byte when building chains);
  validity as Unix seconds; the subject key; extensions (version 3 only).
- Keys: RSA (`n`, `e`) and EC on P-256 and P-384 (named curves). Other keys (DSA,
  Ed25519, other curves) parse as `PublicKeyInfo::Unsupported`, so a store holding them
  still loads; nothing verifies under them.
- Signature algorithms: sha256/384/512WithRSAEncryption (NULL parameters), RSA-PSS with
  SHA-256/384/512 (explicit hash, MGF1 with the same hash, salt as long as the digest, no
  trailer field), ecdsa-with-SHA256/384/512 (no parameters). Others, such as SHA-1, parse
  as `signature_algorithm: None`: some roots are self-signed that way, and a root is
  trusted for its key, not its signature. PSS fields left out take their SHA-1 defaults
  and are unsupported, not malformed.
- Extensions read: basicConstraints, keyUsage, extKeyUsage, subjectAltName (dNSName and
  iPAddress; other forms kept as `Other`), and whether nameConstraints is present. Any
  other extension marked critical is refused (`UnknownCriticalExtension`), as is any
  extension that appears twice. At most 64 extensions and 1,024 names.
- `allows_server_auth` (no extKeyUsage, or one with serverAuth or anyExtendedKeyUsage) and
  `allows_key_usage`.
- `verify_signature(algorithm, key, message, signature)`: hashes with `exo_hash` or
  `exo_sha512`, checks with `exo_rsa` or `exo_ecdsa`; a key that does not fit the
  algorithm is `Unsupported`.
- `matches_dns_name`: dNSNames only (the subject's common name is not used, as RFC 6125
  and the CA/Browser Forum require); ASCII case-insensitive; one trailing dot dropped on
  either side; a wildcard only as the whole leftmost label and with at least two labels
  after it (`*.example.com`, not `*.com`, `f*.example.com` or `a.*.example.com`); it
  covers one label. `matches_ip`: iPAddress entries, byte for byte.
- 12 tests (`cargo test -p exo_x509`), on certificates from `gen/vectors.py` (Python's
  cryptography, with fresh keys at each run, so the generated `src/tests/vectors.rs` is
  the record) and github.com's real chain up to the USERTrust ECC root of the system
  store: fields of leaves, CAs, roots and a version 1 certificate; ECDSA P-256/P-384,
  RSA PKCS #1 v1.5 and RSA-PSS SHA-256/512 signatures verify; wrong keys, mismatched key
  types, changed signed bytes and signatures, and PSS read as PKCS #1 v1.5 (and the
  reverse) are refused; SHA-1 and salt-20 PSS certificates parse without an algorithm;
  unknown critical and duplicate extensions, a mismatched inner algorithm, a padded
  serial, trailing and missing bytes and version 4 are refused; every prefix and 3 changes of every byte of
  three certificates are read without a panic; 22 host names against wildcard and
  plain patterns; IP addresses; 19 RSA-PSS and other algorithm encodings; purposes and key usages.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- nameConstraints is not processed; `exo_trust` refuses a chain that has it. No policy
  extensions, no revocation (CRL, OCSP), no certificate transparency.
- Names other than the encoded bytes are not compared: two encodings of one Name differ.
  RFC 5280 asks for more, but CAs copy the issuer's subject bytes, and a store root
  matches its intermediates byte for byte in practice.
- No IDNA: a host name is compared as given (the transport takes ASCII host names).
- An explicit version 1 (`[0] INTEGER 0`, which DER should leave out) is accepted, as
  in other verifiers.

## Public API

```
pub enum X509Error { Malformed, Unsupported, UnknownCriticalExtension, DuplicateExtension,
                     BadSignature }
pub enum SignatureAlgorithm { RsaPkcs1Sha256 .., RsaPssSha256 .., EcdsaSha256 .. }
pub enum PublicKeyInfo<'a> { Rsa { n, e }, Ec { curve, point }, Unsupported }
pub struct BasicConstraints { ca, path_len }
pub enum GeneralName<'a> { Dns(&[u8]), Ip(&[u8]), Other }
pub struct Certificate<'a> { der, tbs, signature_algorithm, signature, version, issuer,
    subject, not_before, not_after, public_key, basic_constraints, key_usage,
    ext_key_usage, subject_alt_names, has_name_constraints }
    allows_server_auth(), allows_key_usage(bit)
pub const KEY_USAGE_DIGITAL_SIGNATURE, KEY_USAGE_KEY_CERT_SIGN;
pub fn parse(der) -> Result<Certificate, X509Error>;
pub fn verify_signature(algorithm, &key, message, signature) -> Result<(), X509Error>;
pub fn matches_dns_name(names, host) -> bool;  matches_ip(names, ip) -> bool;
```
