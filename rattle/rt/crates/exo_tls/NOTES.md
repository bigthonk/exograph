# exo_tls_rt

Native Rattle port of `rattle/rust/crates/exo_tls` (issue #10). It is a TLS 1.3 client
(RFC 8446) with one cipher suite (TLS_CHACHA20_POLY1305_SHA256) and one group (X25519).
The Bazel target and crate name are `exo_tls_rt`, and the folder is `exo_tls`:

- proved build: `bazel build //rt/crates/exo_tls:exo_tls_rt //rt/crates/exo_tls:exo_tls_rt.tests`
- tests: `bazel test //rt/crates/exo_tls:exo_tls_rt_test`

## Dependencies

The crate uses the `//rust/crates/<dep>` twins, never another stream's rt crate:
`exo_chacha`, `exo_ecdsa`, `exo_hash`, `exo_hkdf`, `exo_trust`, `exo_x25519` and
`exo_x509`. The issue's list was exo_chacha, exo_x25519, exo_hkdf, exo_hash, exo_sha512
and exo_trust. The twin also needs `exo_x509` (certificate parsing and signature checks)
and `exo_ecdsa` (the signature algorithm enum). It does not use `exo_sha512`. SHA-384
signatures go through `exo_x509`. The differential tests link `//rust/crates/exo_tls`
through `test_deps`.

## Layout

- `src/lib.rt`: errors, `Fault`, alert handling, the handshake driver, `TlsStream`.
- `src/state.rt`: the handshake state machine (`State`, `Event`, `Check`, `step`).
- `src/wire.rt`: the handshake message reader (`Reader`), writers and parsers.
- `src/record.rt`: record headers, the record reader, nonces, AEAD `Keys`.
- `src/keys.rt`: the key schedule, the transcript, `ct_eq`.
- `specs/Lib.antt`: header bounds, the state machine (`step`), `run` over a trace,
  `Fatal`, `HasFatal`, `Passed`.
- `proofs/Trace.antt`: lemmas about runs of the state machine.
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

- The cryptography's meaning. SHA-256, HKDF, ChaCha20-Poly1305, X25519, X.509 and ECDSA
  come from `.rs` dialect crates with no contracts. Nothing proved says the key
  schedule follows RFC 8446 section 7, or that `seal`/`open` are the AEAD. The RFC 8448
  vectors, the recorded handshakes and the differential tests check those values.
- The meaning of the verdicts. The three `Verdict` booleans come from
  `exo_trust::verify_server(..).is_ok()`, `exo_x509::verify_signature(..).is_ok()` and
  `ct_eq` against `finished_mac`. The proofs show that the connection never reaches
  `Connected` without three passing verdicts. Whether `verify_server` and
  `verify_signature` themselves are right is up to the twins.
- Totality of everything that calls those crates (`handshake`, `connect_with`,
  `recv`, `send`, `Keys::seal`/`open`, the key schedule). Their roots are `.rs`, so
  they are unconfined, and unconfined callers cannot be `#[total]`.
- The received alert is not recorded in the trace. A handshake alert stops the driver
  through `handshake_record`'s error before the next `advance`, so no `Done` is ever
  built. `AlertReceived` and `Broken` exist so that the model states the rule.
- That the server's ALPN choice is one the client offered (`wire::offered`). The tests
  check it, but no contract states it.
- `seal` on success. Only the refusal (`too_long` leaves the keys unchanged) is stated.

## Deliberate differences from the twin

- `send` marks the connection failed when writing to the transport fails. The twin
  leaves it usable. Failing closed is what the `fails_closed` clause states.
- `read_some` treats a reader that claims more bytes than the buffer as an error
  (`Protocol`). The twin would panic on the slice.
- `TlsError`'s `Debug` is written by hand (`#[unconfined]`), because the derived one
  would call the dialect `TrustError`'s formatter from confined code. It prints the
  same text.
- `TlsStream<S>` needs `S: Read + Write + Drop`, because Rattle types are linear unless
  they derive `Drop`.
- `wire::put_vec16` and `wire::message` keep the twin's truncating `as` casts, written
  as `% 65536` / `% 2^24`, so the bytes are the same.
- `unix_now` clamps a clock past `i64::MAX` seconds to `i64::MAX`. The twin's `as i64`
  wraps there.
- Extra public items: `Fault`, `alert_name`, `Incoming`, `TlsStream::has_failed`,
  `recv` and `send` (the `Read`/`Write` impls delegate to them). They carry the contracts
  that the trait methods cannot add.

## Library gaps

- Dialect crates (`exo_trust`, `exo_x509`, `exo_ecdsa`) have types without Rattle
  `PartialEq` (`TrustError`, `SignatureAlgorithm`). Tests compare them with `match`.
- A trait impl cannot add `ensures`, so the fail-closed contracts sit on `recv`/`send`
  and the `Read`/`Write` impls call those.
- In `#[total]` tests, `assert!` becomes a proof goal. Tests that assert runtime values
  are therefore not marked `#[total]`.

## Tests

`bazel test //rt/crates/exo_tls:exo_tls_rt_test` runs 28 tests:

- All of the twin's tests: RFC 8448 key schedule and records, recorded handshakes,
  hostile servers, cut and changed streams.
- New tests for record headers, alerts, every state-machine transition, the 16-entry
  certificate limit, chains of 1 to 16 entries, and an alert after the handshake.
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
pub use exo_trust;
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
