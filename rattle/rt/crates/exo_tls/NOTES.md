# exo_tls_rt

Native Rattle port of `rattle/rust/crates/exo_tls` (issue #10). It is a TLS 1.3 client
(RFC 8446) with one cipher suite (TLS_CHACHA20_POLY1305_SHA256) and one group (X25519).
The Bazel target and crate name are `exo_tls_rt`, and the folder is `exo_tls`:

- proved build: `bazel build //rt/crates/exo_tls:exo_tls_rt //rt/crates/exo_tls:exo_tls_rt.tests`
- tests: `bazel test //rt/crates/exo_tls:exo_tls_rt_test`

## Dependencies

Native crates with contracts, where one is merged and its API fits:

- `//rt/crates/exo_hash:exo_hash_rt`: SHA-256 with `result ≡ specs.sha256 bytes`. The
  transcript hash, and the HMAC and HKDF of `src/keys.rt`, are built on it.
- `//rt/crates/exo_x25519:exo_x25519_rt`: `public_key` and `shared_secret` with the
  RFC 7748 ladder as their contract.
- `//rt/crates/exo_trust:exo_trust_rt`: `verify_server`, `parse_host`, `TrustStore`.
  It is re-exported as `exo_trust`, the twin's name.

Rust-dialect crates that are still needed:

- `//rust/crates/exo_chacha`: no native crate is merged yet.
- `//rust/crates/exo_x509` and `//rust/crates/exo_ecdsa`: `exo_trust_rt`'s API is
  written with their types (`TrustError::BadCertificate(exo_x509::X509Error)`,
  `PublicKeyInfo::Ec { curve: exo_ecdsa::Curve }`). The leaf is parsed with the same
  `exo_x509` so that its error fits `TrustError`. `exo_x509_rt::verify_signature` has
  no contract either (it calls the dialect RSA and ECDSA crates), so switching would
  prove nothing more about the signature verdict.

Not used: `exo_hkdf_rt`. It calls the Rust-dialect `exo_hash`, so its functions are
unconfined and have no functional contract (its NOTES say so). `src/keys.rt` writes
HMAC and HKDF over `exo_hash_rt` instead (about 60 lines), and a differential test
checks them against `//rust/crates/exo_hkdf`.

`test_deps`: `//rust/crates/exo_tls` (the twin) and `//rust/crates/exo_hkdf`.

## Layout

- `src/lib.rt`: errors, `Fault`, alert handling, the handshake driver, `TlsStream`.
- `src/state.rt`: the handshake state machine (`State`, `Event`, `Check`, `step`).
- `src/wire.rt`: the handshake message reader (`Reader`), writers and parsers.
- `src/record.rt`: record headers, the record reader, nonces, AEAD `Keys`.
- `src/keys.rt`: HMAC, HKDF, the key schedule, the transcript, `ct_eq`.
- `specs/Lib.antt`: header bounds, the state machine (`step`), `run` over a trace,
  `Fatal`, `HasFatal`, `Passed`, `Offered`.
- `specs/Keys.antt`: HMAC (RFC 2104), HKDF (RFC 5869), HKDF-Expand-Label,
  Derive-Secret and the secrets of RFC 8446 section 7, over `exo_hash_rt`'s `sha256`;
  `ecdhe`, over `exo_x25519_rt`'s `x25519_value`.
- `proofs/Trace.antt`: lemmas about runs of the state machine.
- `proofs/Keys.antt`: the HMAC key block and pads, and `expand_one` (HKDF-Expand of at
  most 32 bytes is the front of T(1)).
- `proofs/Alpn.antt`: the ALPN choice is offered.
- `proofs/Handshake.antt`: `handshake`'s `keyed` clause.
- `proofs/Invariants.antt`, `proofs/Lib.antt`: loop invariants and answers.
- `src/tests.rt`, `src/tests/*.rt`: the twin's tests and new ones.
- `src/differential.rt`: differential tests against the twin.

## Proved

Memory safety of the whole crate, including the tests: every index, overflow and cast
is discharged, and the proved build exits 0. In addition:

**The handshake state machine is total.** `state::step`, `on_message` and `on_verdict`
are `#[total]` and equal `specs.step`, `specs.on_message` and `specs.on_verdict`. Every state with every event gives a state, and
`Failed` is absorbing.

**It fails closed.**
- `step`: `AlertReceived` and `Broken` lead to `Failed` from any state. A failed
  verdict (`Verdict(check, false)`) leads to `Failed`. Through `specs.step`, a message
  kind that the state does not expect also leads to `Failed`.
- `Trace.fails_closed`: a trace that contains any fatal event ends in `Failed`, and
  nothing after it brings the run back.
- `Trace.connected_needs_every_check`: a run from `WaitServerHello` reaches `Connected`
  only if the trace holds a passing verdict for the chain, the signature and the
  Finished MAC. `step`'s `connected` clause says the only way into `Connected` is a
  passing Finished MAC check from `CheckFinished`.
- `handshake()` records each event in a trace through `advance`. `advance` keeps the
  state equal to `specs.run WaitServerHello trace`. That uses `Trace.run_snoc`. The
  driver stops with an error as soon as `advance` reports `Failed`. On `Ok`,
  `handshake`'s contract gives `state ≡ Connected`, `run … trace ≡ Connected`, and
  `Passed` for each of the three checks.
- `handshake_record` never accepts an alert record. A received alert therefore ends the
  handshake with an error. `classify` turns an alert after the handshake into either
  close_notify or an error, never into data.
- `TlsStream::recv` and `send`: once `failed` is set it stays set, and no later call
  returns `Ok` (`sticky`). Every `Err` sets `failed` (`fails_closed`).
  `connect_with` returns a stream that is neither failed nor closed.
- `ct_eq` returning true implies the two slices are equal.

**The key schedule is RFC 8446 over the HKDF spec.** Every function of `src/keys.rt`
is `#[total]` and equals its spec in `specs/Keys.antt`:
- `hmac(key, text) ≡ specs.hmac key text`: `sha256 (K0 ⊕ opad ++ sha256 (K0 ⊕ ipad ++ text))`,
  where K0 is the key, or its SHA-256 if it is longer than 64 bytes, padded with zeros
  to 64. `sha256` is `exo_hash_rt`'s spec, whose own proofs tie it to FIPS 180-4.
- `hkdf_extract ≡ specs.hkdf_extract` (HMAC(salt, IKM)). `hkdf_expand` writes
  `specs.hkdf_expand prk info L`, the general RFC 5869 definition (T(1) || ... || T(N),
  N = ceil(L/32)), for every L ≤ 32; `proofs/Keys.antt` `expand_one` shows that it is
  the front of T(1) there.
- `hkdf_label`, `expand_label`, `derive_secret`: the HkdfLabel struct, HKDF-Expand-Label
  and Derive-Secret of section 7.1.
- `Schedule::new(shared).handshake_secret ≡ specs.handshake_secret shared` (Early Secret
  with no PSK, then Handshake Secret). `handshake_traffic` and `application_traffic`
  return the `c/s hs traffic` and `c/s ap traffic` secrets, the latter from
  `specs.master_from`. `finished_mac ≡ specs.verify_data` (section 4.4.4),
  `next_traffic_secret ≡ specs.next_traffic_secret` (section 7.2), and `Keys::new`
  (now `#[total]`) gives `key ≡ specs.write_key` and `iv ≡ specs.write_iv`
  (section 7.3).
- `Transcript::current ≡ specs.transcript_hash messages`, SHA-256 of every message
  added, in order (`add` appends the message's bytes).
- `handshake`'s `keyed` clause, on `Ok d`:
  - `specs.ecdhe d.shared.1 entropy.key d.server_share.1`: the shared secret is the
    canonical encoding of RFC 7748's X25519 of our key and the server's key share
    (`exo_x25519_rt::shared_secret`'s contract);
  - the client and server handshake traffic secrets are
    `specs.{client,server}_handshake_traffic_secret d.shared.1 (ClientHello ++ ServerHello)`;
  - `d.client_secret` and `d.server_secret` are
    `specs.{client,server}_application_traffic_secret d.shared.1 (ClientHello ++ ServerHello ++ EncryptedExtensions ++ CertificateRequest ++ Certificate ++ CertificateVerify ++ server Finished)`,
    with `CertificateRequest` empty when the server sent none.

  Each message in `d` is a `Seen` snapshot (no runtime cost) of the bytes that the
  driver read and added to the transcript, and the ClientHello is the one it wrote.
  The transcript is the driver's own variable, and `read_message`'s `added` clause says
  that each message read is appended to it. `proofs/Handshake.antt` follows it message
  by message.
- Planted-bug checks: changing opad to 93 in `specs.hmac`, or one byte of the
  `s hs traffic` label, fails the build at `keys-hmac` and
  `keys-impl-Schedule-handshake_traffic`; swapping the client's and the server's secret
  in `keyed` fails it at `handshake`, and so does leaving the CertificateRequest out of
  the application secrets' transcript (there the error is grind's, on the proof).

**The ALPN protocol chosen was offered.** `wire::offered` returning true implies
`specs.Offered offered name` (one of the offered `&str`s has exactly those bytes).
`encrypted_extensions`' `offered` clause: `Ok (Some p)` only if `specs.Offered alpn p`.
It carries to `handshake` (`alpn_offered`), `connect_with` (`alpn_offered`: the stream's
`alpn` was in `config.alpn`), and `TlsStream::alpn` returns that field.

**Record parsing is bounded.**
- `record::check_header` accepts every header that `specs.header_ok` accepts, and it
  returns that header's type and length. Any length it returns is at most
  `MAX_CIPHERTEXT` (16640). For every type other than application data, the length is
  between 1 and `MAX_PLAINTEXT` (16384).
- `read_record` returns a body of at most 16640 bytes. The loops' invariants keep every
  read inside the header buffer and the body. A reader that reports more bytes than it
  was lent is an error, not an index fault.
- `Keys::open` returns at most `MAX_PLAINTEXT` (16384) bytes and a non-zero content
  type. `inner_plaintext` finds the last non-zero byte, and every byte after it is zero.
- `wire::Reader` keeps `pos ≤ length bytes` (a type invariant). Every `u8` / `u16` /
  `u24` / `vecN` read is bounds-checked. A short read fails with
  `Protocol("malformed handshake message")` instead of indexing out of range. `u24` is below 2^24.
- `whole_message` and `Handshake::next_message`: a handshake message is at least 4 bytes
  and at most 4 + 131072, and its first byte is its kind.
- `wire::certificate` returns between 1 and `MAX_PRESENTED` (16) entries.
- `key_update` accepts only 0 and 1 (`not_requested`, `requested`, `refused`).

## Open goals

- ChaCha20-Poly1305. `seal`/`open` call the Rust-dialect `exo_chacha` (no native crate
  is merged yet), so nothing proved says they are the AEAD, and they stay
  `#[unconfined]`. Only `seal`'s refusal (`too_long` leaves the keys unchanged) and
  `open`'s bounds are stated. The RFC 8448 records and the differential tests check them.
- The meaning of the chain and signature verdicts. `Verdict(Chain, ..)` is
  `exo_trust_rt::verify_server(..).is_ok()`, whose contract gives only that `Ok` needs a
  chain of 1 to 16 certificates and a non-empty store. Its path checks, and
  `exo_x509::verify_signature` for `Verdict(Signature, ..)`, call Rust-dialect crates
  with no contracts. The proofs show that `Connected` needs three passing verdicts, not
  that the chain and signature checks are right.
- The Finished MAC in a contract. `finished_mac` equals `specs.verify_data`, `ct_eq`
  returning true implies equal bytes, and `keyed` names the server handshake secret, but
  `handshake`'s contract does not state that the server's Finished body equals
  `verify_data` of that secret over the transcript up to CertificateVerify. It would need
  the verdict's boolean tied to the trace, beside the `authenticated` clause.
- That the server's key share in `keyed` is the one in the ServerHello bytes:
  `wire::server_hello` has no contract on the key it returns.
- Totality of the driver (`handshake`, `connect_with`, `recv`, `send`, `Keys::seal`/
  `open`): they do IO or call the dialect crates above.
- The received alert is not recorded in the trace. A handshake alert stops the driver
  through `handshake_record`'s error before the next `advance`, so no `Done` is ever
  built. `AlertReceived` and `Broken` exist so that the model states the rule.
- Constant time (`ct_eq`, X25519) is not a property Rattle can state.

## Deliberate differences from the twin

- `send` marks the connection failed when writing to the transport fails. The twin
  leaves it usable. Failing closed is what the `fails_closed` clause states.
- `read_some` treats a reader that claims more bytes than the buffer as an error
  (`Protocol`). The twin would panic on the slice.
- `TlsError`'s `Debug` is written by hand (`#[unconfined]`), because the derived one
  would call `TrustError`'s unconfined formatter from confined code. It prints the
  same text.
- `TlsStream<S>` needs `S: Read + Write + Drop`, because Rattle types are linear unless
  they derive `Drop`.
- `wire::put_vec16` and `wire::message` keep the twin's truncating `as` casts, written
  as `% 65536` / `% 2^24`, so the bytes are the same.
- `Transcript` keeps the handshake messages and hashes them when asked
  (`exo_hash_rt::sha256` over the bytes), where the twin keeps a running `Sha256`. The
  digests are the same. It is hashed five times per handshake, over a few kilobytes.
- `Schedule::new` takes the Early Secret with a salt of 32 zero bytes (RFC 8446's "0"),
  where the twin passes an empty salt. Both are the same HMAC key, so the secret is the
  same; a differential test checks it.
- `hkdf_label`, `expand_label` and `derive_secret` require lengths that fit their fields
  (output < 2^16 and at most 32, label ≤ 249, context ≤ 255), where the twin truncates
  with `as` casts. Every caller is within them.
- The transcript is a local of `handshake`, passed to `read_message`, rather than a
  field of the reader, so that the contract can follow it.
- `TlsError` is `#[partial]`, because `exo_trust_rt::TrustError`'s derived `Drop` is.
- `unix_now` clamps a clock past `i64::MAX` seconds to `i64::MAX`. The twin's `as i64`
  wraps there.
- Extra public items: `Fault`, `alert_name`, `Incoming`, `TlsStream::has_failed`,
  `recv` and `send` (the `Read`/`Write` impls delegate to them). They carry the contracts
  that the trait methods cannot add.

## Library gaps

- Dialect crates (`exo_x509`, `exo_ecdsa`) have types without Rattle `PartialEq`
  (`SignatureAlgorithm`), and `exo_trust_rt::TrustError`'s equality is the loose one.
  Tests compare them with `match`.
- `exo_hkdf_rt` has no functional contract (see Dependencies). Once it is built on
  `exo_hash_rt`, `src/keys.rt`'s HMAC and HKDF and their specs could move there.
- `exo_trust_rt`'s API carries Rust-dialect types (`exo_x509::X509Error`), so a client
  that uses it can't switch to `exo_x509_rt` for the leaf without converting errors.
- A trait impl cannot add `ensures`, so the fail-closed contracts sit on `recv`/`send`
  and the `Read`/`Write` impls call those.
- In `#[total]` tests, `assert!` becomes a proof goal. Tests that assert runtime values
  are therefore not marked `#[total]`.

## Tests

`bazel test //rt/crates/exo_tls:exo_tls_rt_test` runs 29 tests:

- All of the twin's tests: RFC 8448 key schedule and records, recorded handshakes,
  hostile servers, cut and changed streams.
- New tests for record headers, alerts, every state-machine transition, the 16-entry
  certificate limit, chains of 1 to 16 entries, and an alert after the handshake.
- `differential_hmac_and_hkdf`: `keys.rt`'s HMAC, HKDF-Extract and HKDF-Expand (every
  length 0 to 32) against `//rust/crates/exo_hkdf`, on keys and texts of 0 to 200 bytes
  around the 64-byte block, and the empty salt against 32 zero bytes. For each of the
  schedule's nine labels, `hkdf_label` is compared with the HkdfLabel bytes written out
  in the test from RFC 8446 section 7.1, and `expand_label` (and `derive_secret` once)
  with the twin's HKDF-Expand over those bytes. The RFC 8448 test checks the whole
  schedule against the published secrets.
- Six differential tests that run both crates on the same bytes and compare the outcome.
  On success they compare every byte written, the response, the chosen ALPN, and a read
  after `close`. On failure they compare the error text, every byte written, and what a
  later read and write give. The tests:
  - the recorded handshakes;
  - changed trust, time, host and randomness;
  - every 7th / 97th byte flipped, for all four servers;
  - streams cut at record edges, read whole and 3 bytes at a time;
  - hostile servers, including a TLS 1.2 ServerHello;
  - traffic after the handshake. The server's application secret comes from this
    crate's `handshake`, and sealed records follow the recorded handshake:
    NewSessionTicket (whole and split), KeyUpdate with and without a reply, a full
    record, an empty record, requests longer than a record, fatal and malformed
    alerts, an unexpected handshake message, a bad KeyUpdate, a key change inside a
    record, stale keys, a missing close_notify, an unknown record type, a plaintext
    ChangeCipherSpec, and every byte changed.

## Public API

```
pub use exo_trust_rt as exo_trust;
pub enum TlsError { Io, Protocol, Alert, Certificate, BadSignature, BadFinished, ... }
pub enum Fault;                       // total errors of the parsers; into_error()
pub fn alert_name(code: u8) -> &'static str;
pub enum Incoming { Data, Handshake, CloseNotify }
pub struct Config<'a> { store, alpn };
pub struct Entropy;                   // from_os()
pub fn unix_now() -> i64;
pub struct TlsStream<S: Read + Write + Drop>;
    connect, connect_with, alpn, get_ref, has_failed, close, recv, send; Read; Write
```
