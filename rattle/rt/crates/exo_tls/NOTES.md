# exo_tls_rt

Native Rattle port of `rattle/rust/crates/exo_tls` (issue #10). It is a TLS 1.3 client
(RFC 8446) with one cipher suite (TLS_CHACHA20_POLY1305_SHA256) and one group (X25519).
The Bazel target and crate name are `exo_tls_rt`, and the folder is `exo_tls`:

- proved build: `bazel build //rt/crates/exo_tls:exo_tls_rt //rt/crates/exo_tls:exo_tls_rt.tests`
- tests: `bazel test //rt/crates/exo_tls:exo_tls_rt_test`

## Dependencies

Native crates with contracts, where one is merged and its API fits:

- `//rt/crates/exo_chacha:exo_chacha_rt`: AEAD_CHACHA20_POLY1305 (RFC 8439). Its `seal`
  and `open` are total, and their contracts are the RFC's key stream and Poly1305 tag.
  `Keys::seal` and `Keys::open` call them.
- `//rt/crates/exo_hkdf:exo_hkdf_rt`: HMAC-SHA256 and HKDF (RFC 2104, RFC 5869) over
  `exo_hash_rt`, total, with `specs.hmac_sha256`, `specs.hkdf_extract` and
  `specs.hkdf_expand` as contracts. The key schedule of `src/keys.rt` is built on it.
- `//rt/crates/exo_hash:exo_hash_rt`: SHA-256 with `result ≡ specs.sha256 bytes` (the
  transcript hash), and `ct_eq` with `(result ≡ true) ↔ (a ≡ b)` (the server's Finished).
- `//rt/crates/exo_x25519:exo_x25519_rt`: `public_key` and `shared_secret` with the
  RFC 7748 ladder as their contract.
- `//rt/crates/exo_trust:exo_trust_rt`: `verify_server`, `parse_host`, `TrustStore`.
  It is re-exported as `exo_trust`, the twin's name.

- `//rt/crates/exo_x509:exo_x509_rt`: the leaf is parsed with its `parse` (total,
  fails closed), so a parse error is the `X509Error` that `exo_trust_rt`'s
  `TrustError::BadCertificate` holds. `verify_signature` checks the CertificateVerify;
  it calls the dialect RSA and ECDSA crates and has no functional contract.

No Rust-dialect crate is a library dependency any more. `exo_x509_rt` and
`exo_trust_rt` still call the dialect RSA and ECDSA crates inside, so their callers here
stay `#[unconfined]` (see Open goals). When the `exo_rsa`/`exo_ecdsa` follow-ups give
`verify_signature` a contract, those callers can be revisited.

`test_deps`: `//rust/crates/exo_tls` (the twin) and `//rust/crates/exo_hkdf`.

## Layout

- `src/lib.rt`: errors, `Fault`, alert handling, the handshake driver, `TlsStream`.
- `src/state.rt`: the handshake state machine (`State`, `Event`, `Check`, `step`).
- `src/wire.rt`: the handshake message reader (`Reader`), writers and parsers.
- `src/record.rt`: record headers, the record reader, nonces, AEAD `Keys`.
- `src/keys.rt`: the key schedule over `exo_hkdf_rt`, the transcript, `ct_eq`.
- `specs/Lib.antt`: header bounds, the state machine (`step`), `run` over a trace,
  `Fatal`, `HasFatal`, `Passed`, `Offered`.
- `specs/Keys.antt`: HKDF-Expand-Label, Derive-Secret and the secrets of RFC 8446
  section 7, over `exo_hkdf_rt`'s `hmac_sha256`, `hkdf_extract` and `hkdf_expand`;
  `ecdhe`, over `exo_x25519_rt`'s `x25519_value`.
- `specs/Record.antt`: the record nonce, the protected record's header, the sealed
  record, and what an accepted record holds, over `exo_chacha_rt`'s `xor_stream`,
  `chacha20_block` and `aead_tag`.
- `proofs/Trace.antt`: lemmas about runs of the state machine.
- `proofs/Record.antt`: `Keys::seal`'s `sealed` clause, `Keys::open`'s `authentic` and
  `decrypted` clauses.
- `proofs/Alpn.antt`: the ALPN choice is offered.
- `proofs/Handshake.antt`: `handshake`'s `keyed` and `finished` clauses.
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
- `ct_eq` returns true exactly when the two slices are equal (`exo_hash_rt::ct_eq`).
- `advance`'s `rejected` clause: a failed verdict makes it return false, so the driver
  goes on past a verdict only when the check passed.

**The key schedule is RFC 8446 over the HKDF spec.** Every function of `src/keys.rt`
is `#[total]` and equals its spec in `specs/Keys.antt`:
- `hmac`, `hkdf_extract` and `hkdf_expand` (for L ≤ 32) call `exo_hkdf_rt` and equal
  its `specs.hmac_sha256`, `specs.hkdf_extract` and `specs.hkdf_expand`: RFC 2104's
  HMAC and RFC 5869's Extract and Expand (T(1) || ... || T(N), N = ceil(L/32)), over
  `exo_hash_rt`'s `sha256`, whose own proofs tie it to FIPS 180-4. `exo_hkdf_rt`'s
  proofs show that its streaming code equals those specs.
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
- `handshake`'s `finished` clause, on `Ok d`: the server's Finished body (the message
  after its 4-byte header) is
  `specs.verify_data d.server_handshake.1 (specs.transcript_hash (ClientHello ++ ServerHello ++ EncryptedExtensions ++ CertificateRequest ++ Certificate ++ CertificateVerify))`,
  HMAC under the server's finished_key over the transcript hash up to
  CertificateVerify (section 4.4.4). The proof follows the `FinishedMac` verdict:
  `advance` returned true, so `mac_ok` is true (`rejected`), so `ct_eq`'s `↔` gives the
  equation with `finished_mac`'s result.
- Planted-bug checks (PR #67): one byte of the `s hs traffic` label fails the build at
  `keys-impl-Schedule-handshake_traffic`; swapping the client's and the server's secret
  in `keyed` fails it at `handshake`, and so does leaving the CertificateRequest out of
  the application secrets' transcript (there the error is grind's, on the proof).
  Part 3: `xor_stream key 0` in `specs.sealed_record` fails the proof of `seal`'s
  `sealed`; byte 6 of the sequence number in place of byte 7 in `specs.record_nonce`
  fails `record_nonce`; the empty header in place of the record's in `specs.authentic`
  fails `open`'s `authentic`; and the client's handshake secret in place of the
  server's in `finished` fails `handshake` (each at its grind, on the proof).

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

**Records are protected with RFC 8439's AEAD.** `Keys::seal`, `Keys::open`,
`next_nonce` and `record_nonce` are `#[total]` and call `exo_chacha_rt`:
- `record_nonce(iv, seq) ≡ specs.record_nonce iv seq`: the sequence number, big-endian
  and padded to 12 bytes, xor the IV (section 5.3).
- `seal`'s `sealed` clause: on `Ok out`, `out ≡ specs.sealed_record key iv seq type data`,
  the header `23 03 03 len`, then `data ++ [type]` encrypted with the ChaCha20 key
  stream from block 1 under `record_nonce iv seq`, then the Poly1305 tag of RFC 8439
  section 2.8 over the header (the additional data) and that ciphertext, under the
  one-time key from block 0. The sequence number goes up by one, and the key and IV
  stay. `too_long`: more than 16384 bytes is refused and changes nothing.
- `open`'s clauses, on `Ok (type, content)`: `authentic`, the body's last 16 bytes are
  the AEAD tag of the header and the bytes before them under the key and
  `record_nonce iv seq`; `decrypted`, `content` is the front of those bytes decrypted
  and `type` the byte after it; `counted`, the sequence number went up by one.
  `exo_chacha_rt::open`'s contract only says what happens when the tag matches or not,
  so the proof decides the tag's equality (`list_dec`) and the block count, and
  rules out the error cases with `is_err`.
- `wire::Reader` keeps `pos ≤ length bytes` (a type invariant). Every `u8` / `u16` /
  `u24` / `vecN` read is bounds-checked. A short read fails with
  `Protocol("malformed handshake message")` instead of indexing out of range. `u24` is below 2^24.
- `whole_message` and `Handshake::next_message`: a handshake message is at least 4 bytes
  and at most 4 + 131072, and its first byte is its kind.
- `wire::certificate` returns between 1 and `MAX_PRESENTED` (16) entries.
- `key_update` accepts only 0 and 1 (`not_requested`, `requested`, `refused`).

## Open goals

- The meaning of the chain and signature verdicts. `Verdict(Chain, ..)` is
  `exo_trust_rt::verify_server(..).is_ok()`. Its contract says that `Ok` needs a chain
  of 1 to 16 certificates, a non-empty store, a leaf that `exo_x509_rt::parse` accepts
  (fails closed) and a store anchor that does too. It does not say that the path
  checks are right: host matching (`matches_dns_name`, `matches_ip`) has no functional
  contract, and the signature checks, like `exo_x509_rt::verify_signature` for
  `Verdict(Signature, ..)`, call the dialect RSA and ECDSA crates. The proofs show that
  `Connected` needs three passing verdicts, not that those checks are right.
- That the server's key share in `keyed` is the one in the ServerHello bytes:
  `wire::server_hello` has no contract on the key it returns.
- Totality of the driver (`handshake`, `connect_with`, `recv`, `send`, the record
  reader): they do IO through the stream, or call `exo_trust_rt`/`exo_x509_rt`, whose
  signature checks call the dialect RSA and ECDSA crates.
  `Handshake::next_message`, `read_more`, `read_message`, `send_alert`,
  `post_handshake_messages` and `fill` were `#[unconfined]` only because the record
  layer called the dialect `exo_chacha`; they are confined now. `close`, `fail` and
  `io_error` stay unconfined, since they box a `TlsError` into an `io::Error`, whose
  formatter calls `TrustError`'s.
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
- `unix_now` clamps a clock past `i64::MAX` seconds to `i64::MAX`. The twin's `as i64`
  wraps there.
- Extra public items: `Fault`, `alert_name`, `Incoming`, `TlsStream::has_failed`,
  `recv` and `send` (the `Read`/`Write` impls delegate to them). They carry the contracts
  that the trait methods cannot add.

## Library gaps

- Tests compare errors with `match`.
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
  length 0 to 32, now thin wrappers of `exo_hkdf_rt`) against `//rust/crates/exo_hkdf`, on keys and texts of 0 to 200 bytes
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
