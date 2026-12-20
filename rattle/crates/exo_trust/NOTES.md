# exo_trust

Whether a TLS server's certificate chain is trusted for a host, for the in-process git
transport (issue #7): the system trust store, PEM, and path building (RFC 5280, section
6, for what server authentication needs).

## Done

- `TrustStore::system`: the file `SSL_CERT_FILE` names (only that file when it is set,
  so a wrong setting is an error), else the first of `SYSTEM_STORE_FILES` that exists
  (Debian/Ubuntu, Fedora/RHEL, openSUSE, older RHEL, Alpine/macOS). `from_file` (16 MiB at
  most; it stops reading one byte past that) and `from_pem`. Entries that are not base64 or do not parse are skipped and
  counted; a store with none left is `EmptyStore`.
- `certificates`: CERTIFICATE blocks (RFC 7468) in any text, CRLF or LF, blanks around
  lines; other block types and text between blocks passed over; a block not ended, or
  not base64, skipped. `base64_decode`: standard alphabet, padding to a multiple of 4,
  unused bits zero.
- `verify_server(store, chain, host, now)`:
  - The leaf: valid at `now`; not a CA; extKeyUsage, if present, with serverAuth or
    anyExtendedKeyUsage; keyUsage, if present, with digitalSignature; no
    nameConstraints; the host in its subjectAltName (`exo_x509::matches_dns_name`, or
    `matches_ip` for an address).
  - Each intermediate: valid at `now`; basicConstraints with cA; pathLenConstraint at
    least the intermediates below it; keyUsage, if present, with keyCertSign;
    extKeyUsage, if present, with serverAuth or anyExtendedKeyUsage; no
    nameConstraints; a supported signature algorithm.
  - An anchor is a store certificate's subject and key (as in rustls's webpki): its own
    signature, validity and other extensions are not checked, so SHA-1 self-signed
    roots anchor. A store certificate with nameConstraints anchors nothing, since they
    are not processed.
  - Search: depth first over an explicit stack, anchors tried before the server's other
    certificates, which may come in any order; backtracks past a failing candidate (an
    expired copy of a CA, say); each certificate once per path; at most 16 certificates
    from the server, 6 intermediates in a path and 64 signature checks per call
    (`TooManySteps` past that). Issuer and subject Names are compared byte for byte.
- `parse_host`: IPv4 (four parts, no leading zeros), IPv6 (RFC 4291 text, `::`, an IPv4
  tail, with or without brackets, no zone), else a DNS name of letters, digits, `-`,
  `_` and `.`, 1 to 253 bytes.
- 10 tests (`cargo test -p exo_trust`) on chains from `gen/vectors.py` (Python's
  cryptography; fresh keys at each run, so `src/tests/vectors.rs` is the record) and
  github.com's real chain: good chains for each name form, at both ends of the validity
  period, straight under the root, RSA, extra and repeated certificates in any order;
  leaves for another host, expired, not yet valid, CA, client-only, without
  digitalSignature, without names, with nameConstraints; intermediates that are not CAs,
  have no basicConstraints, may not sign certificates, are client-only, have
  nameConstraints or are expired, and a path past the expired copy; pathLen 0 and 1; six
  and seven intermediates and a missing link; a wrong key, a wrong store, an empty
  store, a root with nameConstraints, a loop, a 155-check dead-end fan
  (`TooManySteps`), chain lengths, junk certificates; github.com through the
  cross-signed Sectigo E46 to USERTrust ECC and to the self-signed E46 root, for another
  host and after expiry; base64 and PEM edge cases; host parsing.
- 4 cargo integration tests (`tests/store.rs`, since they read files outside the crate):
  a missing file, a file without certificates, a file over 16 MiB, and the machine's own
  store, when there is one.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No revocation (CRL, OCSP, CRLite), certificate transparency, policies or name
  constraints (a chain with nameConstraints is refused). No `SSL_CERT_DIR`.
- Anchors' own constraints (pathLen, extKeyUsage, validity) are not applied.
- Names are compared as encoded, not by RFC 5280's comparison rules (see `exo_x509`).
- The caller supplies `now`; a wrong clock gives a wrong verdict.

## Public API

```
pub struct TrustStore;  system(), from_file(path), from_pem(text), len, is_empty, skipped
pub enum TrustError { BadChainLength, BadCertificate(X509Error), NotYetValid, Expired,
                      NotForServers, NameMismatch, UnknownIssuer, TooManySteps,
                      NoStore(String), EmptyStore(String) }
pub fn verify_server(&store, chain: &[&[u8]], host, now) -> Result<(), TrustError>;
pub enum Host { Ip(Vec<u8>), Dns(String) };  pub fn parse_host(host) -> Option<Host>;
pub fn certificates(pem) -> (Vec<Vec<u8>>, usize);  base64_decode(text) -> Option<Vec<u8>>;
pub const MAX_PRESENTED, MAX_INTERMEDIATES, MAX_SIGNATURE_CHECKS, MAX_STORE_BYTES,
          SYSTEM_STORE_FILES;
```
