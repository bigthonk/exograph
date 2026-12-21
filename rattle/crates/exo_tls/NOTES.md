# exo_tls

A TLS 1.3 client (RFC 8446) for the in-process git transport (issue #7). The Rust
reference has no counterpart: it fetches with system git, which links a TLS library.

## Done

- One cipher suite, TLS_CHACHA20_POLY1305_SHA256, and one group, X25519: both are plain
  arithmetic in constant time (`exo_chacha`, `exo_x25519`), with no tables to index by
  secrets. github.com, gitlab.com, bitbucket.org and codeberg.org all accept the pair.
- `TlsStream::connect(stream, host, &Config)` over any `Read + Write`, with 96 bytes of
  /dev/urandom (client random, legacy session id, X25519 key) and the system clock;
  `connect_with` takes the time and randomness, for tests. `TlsStream` is `Read` and
  `Write`; `close` sends close_notify; `alpn` is the protocol the server chose.
- ClientHello: TLS 1.3 only (supported_versions), server_name for DNS hosts (not for
  addresses, RFC 6066), the X25519 key share, ALPN when asked, and signature algorithms
  ECDSA P-256/P-384, RSA-PSS and, for certificates only, RSA PKCS #1 v1.5.
- ServerHello read strictly: the session id echoed, the offered suite, no compression,
  supported_versions 0x0304 (else "server does not speak TLS 1.3"), an X25519 share of 32
  bytes, no other extension, nothing repeated. A HelloRetryRequest is refused with a
  clear error (it asks for another group or a cookie).
- Key schedule (section 7) on `exo_hkdf`: HKDF-Expand-Label, Derive-Secret, handshake and
  application traffic secrets, Finished keys, KeyUpdate's "traffic upd".
- Records (section 5): 2^14 bytes of plaintext at most, 2^14 + 256 of ciphertext; the
  nonce is the IV XOR the sequence number, which may not wrap; the header is the
  additional data; padding stripped; a record without a content type refused.
  Unprotected ChangeCipherSpec records (byte 1) before the server's Finished are dropped
  (section 5), at most 8 of them and never inside a handshake message split over
  records (section 5.1); the client sends one before its Finished (appendix D.4).
- Handshake messages may be split over records and records may hold several; a message
  may not span a key change; at most 128 KiB per message.
- EncryptedExtensions: only server_name (empty, and only if one was sent),
  supported_groups and an ALPN protocol that was offered. Certificate: an empty context,
  1 to 16 entries, no entry extensions (the client asks for none: no OCSP, no SCTs). The chain is checked by `exo_trust::verify_server` for the host at the
  current time. CertificateVerify: the scheme must fit the leaf's key (P-256 for
  ecdsa_secp256r1_sha256, P-384 for ecdsa_secp384r1_sha384, RSA for rsa_pss_rsae_*;
  never PKCS #1 v1.5), checked with `exo_x509::verify_signature` over the RFC's content.
  Finished compared in constant time. A CertificateRequest (empty context, with
  signature_algorithms) is answered with an empty Certificate.
- After the handshake: NewSessionTicket is read past; KeyUpdate updates the read keys and,
  when asked, the write keys after sending one back; close_notify ends reading; any other
  alert fails the connection; an end of stream without close_notify is an error
  (`UnexpectedEof`), never a short read.
- On a failure the client sends a fatal alert (protected once keys exist): unexpected
  message, handshake failure, bad record MAC, certificate expired, unknown CA, bad
  certificate or decrypt error.
- 16 tests (`cargo test -p exo_tls`):
  - Five handshakes recorded against `openssl s_server` (OpenSSL 3.0.13; `gen/record.sh`,
    with fixed randomness and time): an ECDSA leaf, an RSA leaf (RSA-PSS
    CertificateVerify), an IP-address host (no server_name, iPAddress match), a host the
    certificate does not name, and a server that sends a CertificateRequest (`-verify 1`;
    it checks the client's Finished over the empty Certificate). Each is replayed, also in 1- and 7-byte reads, and the
    client's bytes must equal the recording.
  - Every byte of the server's short records, and every 61st byte of the long ones,
    changed: the connection fails, except for the ignored legacy version of plaintext
    records. The stream cut at and around each record boundary: always `Truncated`.
  - Expired, not yet valid, unknown issuer, name mismatch, a bad host; other client
    randomness (BadRecordMac), another session id; X25519 clamping.
  - RFC 8448 section 3: shared secret, transcript hash, handshake and application
    traffic secrets, HKDF-Expand-Label for 16- and 12-byte outputs and the server
    Finished, with the RFC's messages (`gen/rfc8448.py` copies them from the RFC).
  - Record sealing and opening, padding, the size limits, changed headers, out-of-order
    records, short and unprotected records; ServerHello and EncryptedExtensions cases
    (HelloRetryRequest, TLS 1.2, wrong suite, group, key length, extensions not offered
    or repeated, every prefix); CertificateRequest and Certificate entry extensions; the
    ClientHello's fields; CertificateVerify schemes against key types; alerts.
  - ChangeCipherSpec dropped between messages, up to 8; refused inside a split message.
  - KeyUpdate on a connection: read keys change at the message, the client answers a
    request under its old keys and then writes under new ones, old-key data fails its
    tag, and a KeyUpdate not at a record boundary is refused.
- Tried by hand (`cargo run --example get <host> <path>`, system store) on 2026-12-20:
  github.com, gitlab.com, bitbucket.org and codeberg.org each completed the handshake,
  answered `GET /<repo>.git/info/refs?service=git-upload-pack` and closed with
  close_notify.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No AES-GCM, P-256 key exchange, HelloRetryRequest, PSK resumption, 0-RTT, client
  certificates, OCSP stapling or certificate transparency. A server that supports only
  AES suites fails with `handshake_failure`.
- No `Drop` that sends close_notify: callers call `close`.

## Public API

```
pub struct Config<'a> { store: &TrustStore, alpn: &[&str] }
pub struct Entropy { random, session_id, key: [u8; 32] };  Entropy::from_os()
pub fn unix_now() -> i64;
pub struct TlsStream<S: Read + Write>;  connect(stream, host, &config),
    connect_with(stream, host, &config, now, &entropy), alpn(), get_ref(), close();
    impl Read, Write
pub enum TlsError { Io, Truncated, Alert(u8), Protocol(&str), Unsupported(&str),
                    BadRecordMac, Certificate(TrustError), BadSignature, BadFinished,
                    NoRandom, BadHost }
pub use exo_trust;
```
