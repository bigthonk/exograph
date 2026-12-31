# exo_tls_rt

Native Rattle port of `crates/exo_tls` (issue #10). It is a TLS 1.3 client
(RFC 8446) with one cipher suite (TLS_CHACHA20_POLY1305_SHA256) and one group (X25519).
The Bazel target and crate name are `exo_tls_rt`, and the folder is `exo_tls`:

- proved build: `bazel build //rattle/crates/exo_tls:exo_tls_rt //rattle/crates/exo_tls:exo_tls_rt.tests`
- tests: `bazel test //rattle/crates/exo_tls:exo_tls_rt_test`

## Dependencies

Native crates with contracts, where one is merged and its API fits:

- `//rattle/crates/exo_chacha:exo_chacha_rt`: AEAD_CHACHA20_POLY1305 (RFC 8439). Its `seal`
  and `open` are total, and their contracts are the RFC's key stream and Poly1305 tag.
  `Keys::seal` and `Keys::open` call them.
- `//rattle/crates/exo_hkdf:exo_hkdf_rt`: HMAC-SHA256 and HKDF (RFC 2104, RFC 5869) over
  `exo_hash_rt`, total, with `specs.hmac_sha256`, `specs.hkdf_extract` and
  `specs.hkdf_expand` as contracts. The key schedule of `src/keys.rt` is built on it.
- `//rattle/crates/exo_hash:exo_hash_rt`: SHA-256 with `result ≡ specs.sha256 bytes` (the
  transcript hash), and `ct_eq` with `(result ≡ true) ↔ (a ≡ b)` (the server's Finished).
- `//rattle/crates/exo_x25519:exo_x25519_rt`: `public_key` and `shared_secret` with the
  RFC 7748 ladder as their contract.
- `//rattle/crates/exo_trust:exo_trust_rt`: `verify_server`, `parse_host`, `TrustStore`.
  It is re-exported as `exo_trust`, the twin's name. `verify_server` is total, and its
  `trusted` clause says that `Ok` means `specs.chain_trusted`: a path from the leaf to a
  store anchor with every signature verified (over `exo_rsa_rt` and `exo_ecdsa_rt`), the
  leaf valid at `now` and naming the host.

- `//rattle/crates/exo_x509:exo_x509_rt`: the leaf is parsed with its `parse` (total,
  fails closed, `CertIs der leaf`), so a parse error is the `X509Error` that
  `exo_trust_rt`'s `TrustError::BadCertificate` holds. `verify_signature` (total) checks
  the CertificateVerify; its `ok` clause is `specs.Verified alg key message signature`,
  over `exo_rsa_rt`'s RSASSA-PSS and `exo_ecdsa_rt`'s ECDSA.

No Rust-dialect crate is a library dependency, and every function is `#[total]` except
the OS edge (`Entropy::from_os`, `unix_now`, `TlsStream::connect`). In the tests, only
the 13 functions of `src/differential.rt` that call the Rust-dialect twin (or
`//crates/exo_hkdf`) are `#[unconfined]`; the rest are confined.

`test_deps`: `//crates/exo_tls` (the twin) and `//crates/exo_hkdf`.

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
  `ecdhe` and `public_share`, over `exo_x25519_rt`'s `x25519_value`; `updated n s`,
  `next_traffic_secret` applied n times.
- `specs/Wire.antt`: the bytes of the parsed messages: `be16`, `be24`, a whole handshake
  message (`handshake_message`), the Certificate body (`certificate_body`), the
  CertificateVerify body, an extension list (`extensions_of`), a list without repeats
  (`distinct`), the ServerHello with its key share (`server_hello_key`), the
  HelloRetryRequest random, and what CertificateVerify signs (`verify_content`); the
  ClientHello body (`client_hello_body`, with `vec16`, `extension`,
  `server_name_extension`, `alpn_extension`, `offered_schemes`), and the server name
  sent for a host (`sent_name`, `name_for`, `trimmed`, over `exo_trust_rt`'s `host_of`).
- `specs/Auth.antt`: which SignatureScheme fits which key (`scheme_fits`), the leaf's
  signature (`leaf_signed`) and the server's authentication (`server_authenticated`),
  over `exo_x509_rt`'s `CertIs` and `Verified` and `exo_trust_rt`'s `chain_trusted`.
- `specs/Record.antt`: the record nonce, the protected record's header, the sealed
  record, a plaintext record (`plain_record`), the client's sealed flight
  (`client_flight`), and what an accepted record holds, over `exo_chacha_rt`'s `xor_stream`,
  `chacha20_block` and `aead_tag`.
- `proofs/Trace.antt`: lemmas about runs of the state machine.
- `proofs/Record.antt`: `Keys::seal`'s `sealed` clause, `Keys::open`'s `authentic` and
  `decrypted` clauses.
- `proofs/Alpn.antt`: the ALPN choice is offered.
- `proofs/Handshake.antt`: `handshake`'s `keyed` and `finished` clauses.
- `proofs/Auth.antt`: `handshake`'s `authentic` and `key_share` clauses, and
  `connect_with`'s restatements over the stream's log.
- `proofs/Framing.antt`: `handshake`'s `framed` clause (the header of each message).
- `proofs/Finished.antt`: `handshake`'s `client_finished` and `alpn_offered` clauses.
- `proofs/Updates.antt`: the `updates` invariant of `TlsStream` (KeyUpdate count).
- `proofs/Written.antt`: `handshake`'s `written` clause (the bytes passed to `write_all`).
- `proofs/Hello.antt`: `wire::client_hello`'s `body` clause, its writers and ALPN loop,
  and `handshake`'s `hello` clause.
- `proofs/Sni.antt`: `server_name`'s `sent` clause.
- `proofs/Wire.antt`: what the `Reader` reads, and the encodings of the Certificate,
  CertificateVerify, extension list and ServerHello; `verify_content`.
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
  Part 4: group 30 for 29 in `specs.server_hello_key` fails `server_hello`'s proof;
  dropping the zero byte from `specs.verify_content` fails `verify_content`; 1283 for
  1027 in `ec_scheme` fails `verify_algorithm`; `!trusted.is_ok()` for the chain
  verdict fails `authentic` (the verdict step); the CertificateVerify inside the signed
  transcript fails `authentic`; length 31 for the random fails `server_hello`;
  swapping `AlertReceived` and `Broken` in `record_failure` fails it; and swapping the
  stream's read and write secrets fails `connect_with`'s `keyed`.
  Part 5: `be24 (n - 3)` in `whole_message`'s `header` fails it and `next_message`;
  kind 16 for the CertificateVerify in `framed` fails `handshake`; the server's
  handshake secret for the client Finished's MAC fails `client_finished`, and so does
  leaving the empty Certificate out of the transcript; KeyUpdate's write keys from the
  read secret fails `post_handshake_messages` (the `keyed` loop invariant).
  Part 6: the KeyUpdate write secret from the read secret fails `write_update`; leaving
  the read keys as they were fails `read_update`; version 0x0301 on the
  ChangeCipherSpec record fails `written`; two signature schemes swapped, and a 255
  modulus on an ALPN name's length, fail `wire::client_hello`'s `body`; sending the host
  name with its trailing dots fails `server_name`'s `sent`; a CertificateRequest
  context of one byte accepted fails `context`; and the random for the key share fails
  `hello` (each at its grind or as an unproved goal).

**The ServerHello is a TLS 1.3 ServerHello (section 4.1.3).** Besides the key share,
`server_hello_key` states that the random is not the HelloRetryRequest value (this
client does not answer a HelloRetryRequest, so one is refused; `same`'s `differ`
clause gives it), that no extension type repeats (`distinct`, section 4.2:
`wire::extensions` refuses repeats, and a loop invariant over the types read so far
proves its `distinct` clause), and that one extension is supported_versions (43) with
the body `03 04`, TLS 1.3 (section 4.2.1). The proof of `server_hello` carries the
supported_versions extension's place through its loop.

**Each logged message is a whole handshake message of the type the state machine
took (section 4).** `handshake`'s `framed` clause, on `Ok d`: `specs.handshake_message k m`
(the first byte is `k`, the next three are the big-endian length of the rest) for the
ServerHello (2), EncryptedExtensions (8), CertificateRequest (13, or empty when none),
Certificate (11), CertificateVerify (15) and Finished (20). `whole_message`'s and
`read_message`'s `header` / `framed` clauses give the length, and `read_message`'s
`whole` the first byte; `advance` going on says that `step` took a `Got(k)` for the
type that state waits for (`proofs/Framing.antt`: `got`, `passed`, `frame`). The
clauses over the logged server messages therefore cover every byte of them that went
into the transcript, not only the bodies. The ClientHello, the transcript's first
message, is covered by `hello` (below).

**The client's Finished (section 4.4.4).** `handshake`'s `client_finished` clause, on
`Ok d`: `d.client_finished.1`, the message the client sealed into the flight that it
then writes (`written`, below), is a whole Finished message
(type 20), and its body is
`specs.verify_data d.client_handshake.1 (specs.transcript_hash (ClientHello ++ … ++ server Finished ++ client Certificate))`:
HMAC under the client's finished_key over the transcript through the server's Finished
and the client's own Certificate. Either the server sent no CertificateRequest and the
client sent no Certificate, or it sent one (at least a header) whose
certificate_request_context is empty (`take 1 (drop 4 cr) ≡ [ 0 ]`) and the client sent
the empty Certificate `0b 00 00 04 00 00 00 00` (section 4.4.2: no certificate is
available, and the empty context echoes the request's).
`wire::certificate_request`'s `context` clause (`Ok` only when the first body byte, the
context's length, is 0; section 4.3.2) gives the echo. `4 ≤ length d.certificate_request.1` is meant to be read with `framed`,
whose CertificateRequest part says that a non-empty one is a whole type-13 message.
`wire::message`'s `body` / `framed` clauses and `keys::finished_mac`'s `length` clause
(32 bytes, so the 3-byte length is exact) give the frame.

**The record keys follow the traffic secrets (sections 7.2, 7.3).** `TlsStream` has a
ghost invariant `keyed`: its read and write keys' key and IV are always
`specs.write_key` / `specs.write_iv` of its current read and write secrets. With
`connect_with`'s `keyed` clause, the records after the handshake are protected under
the key and IV of the application traffic secrets until a KeyUpdate. On a KeyUpdate the
code sets the secret to `keys::next_traffic_secret` of it and the keys to `Keys::new`
of the new secret, and `keyed` (carried by a loop invariant) keeps the key and IV
matched to whatever the secret is. `Keys::seal`, `open` and `next_nonce` have a `kept`
clause (the key and IV stay, also on `Err`), and so does `send_protected_alert`, which
`fail` uses.

**KeyUpdates are counted (section 4.6.3).** `TlsStream`'s ghost invariant `updates`:
for some n, `read_secret ≡ specs.updated n log.server_application.1`, and for some m,
`write_secret ≡ specs.updated m log.client_application.1`, where the log holds the
application traffic secrets the stream started with. `connect_with`'s `started`
clause says those are the stream's secrets on `Ok t` (so n = m = 0 then), and its
`keyed` clause says what they are. So the secrets are always the application traffic
secrets with `next_traffic_secret` applied some number of times, never anything else.
`post_handshake_messages` handles at most one KeyUpdate per call, and its clauses
limit what a call can do: `read_update`, either the read secret and keys are
unchanged, or the read secret is `next_traffic_secret` of the old one and the read
keys' sequence number is 0; `write_update`, the same for the write side. With `keyed`,
the key and IV after an update are those of the new secret, from sequence number 0
(section 5.3). The clauses do not say that an update happens when a KeyUpdate
arrives, nor that the write side moves exactly when the server set
`update_requested` (see Open goals).

**The ALPN protocol chosen was offered.** `wire::offered` returning true implies
`specs.Offered offered name` (one of the offered `&str`s has exactly those bytes).
`encrypted_extensions`' `offered` clause: `Ok (Some p)` only if `specs.Offered alpn p`.
It carries to `handshake` (`alpn_offered`), `connect_with` (`alpn_offered`: the stream's
`alpn` was in `config.alpn`), and `TlsStream::alpn` returns that field.

**The server is authenticated (sections 4.4.2, 4.4.3).** `handshake`'s `authentic`
clause, on `Ok d`: `specs.server_authenticated anchors d.certificate.1
d.certificate_verify.1 (transcript_hash (ClientHello ++ ServerHello ++
EncryptedExtensions ++ CertificateRequest ++ Certificate)) host now`. That is, there is
a chain such that
- the Certificate message's body (after its 4-byte header) is `certificate_body chain`,
  the bytes that encode it (`wire::certificate`'s `encodes`);
- `exo_trust_rt`'s `chain_trusted` holds for that chain, the store's anchors, the host
  and `now` (the `Chain` verdict passed, so `verify_server` returned `Ok`: `advance`'s
  `rejected` and `verify_server`'s `trusted`);
- the chain's first entry is the DER of a certificate `leaf` (`exo_x509_rt::parse`'s
  `fields`: `CertIs der leaf`), and the CertificateVerify body is
  `certificate_verify_body scheme signature`, where `scheme` names an algorithm that fits
  the leaf's key (`specs.scheme_fits`: 0x0403 with P-256, 0x0503 with P-384, 0x0804 to
  0x0806 with RSA; `verify_algorithm`'s `fits`), and `exo_x509_rt`'s `Verified` holds
  for that algorithm, the leaf's key, `verify_content hash` (64 spaces, the context
  string, a zero byte, the hash; `wire::verify_content`) and the signature (the
  `Signature` verdict passed, so `verify_signature` returned `Ok`).

**The key share is the ServerHello's.** `handshake`'s `key_share` clause, on `Ok d`:
`specs.server_hello_key (drop 4 d.server_hello.1) entropy.session_id d.server_share.1`.
The ServerHello body is legacy_version 0x0303, a 32-byte random, the session id echoed,
cipher suite 0x1303, compression 0 and an extension list, and one of its extensions is
key_share (51) with group x25519 (29) and `d.server_share.1` as its 32-byte
key_exchange. With `keyed`, the shared secret is X25519 of our key and that key.
`wire::Reader`'s reads say what they consumed (`take pos bytes` grows by the bytes
read), so each parser's result is tied to the bytes: `certificate`, `certificate_verify`,
`extensions` and `server_hello` have `encodes` / `key_share` clauses.

**The public `connect_with` carries all of it.** `TlsStream` keeps a ghost
`HandshakeLog` (`Seen` copies, no runtime cost) of the trace, the X25519 secret and key
share, the handshake traffic secrets and each handshake message. On `Ok t`,
`connect_with` ensures `authenticated` (the trace runs to `Connected` and passed the
chain, signature and Finished MAC checks), `keyed` (`ecdhe`, the handshake secrets, and
`t.write_secret` / `t.read_secret` as the client / server application traffic
secrets), `started`, `finished`, `client_finished`, `written`, `hello`, `framed`,
`key_share` and `authentic`, all over `t.log`, as well as `live` and `alpn_offered`.
`run_handshake` passes `handshake`'s clauses through.

**A failed handshake is in the trace.** `connect_with` runs the handshake through
`run_handshake`, which owns nothing but passes a fresh state and trace to `handshake`
and, on `Err`, records the failure with `record_failure`: `AlertReceived` when the
error is the server's alert (`TlsError::Alert`, from a well-formed two-byte alert
record), `Broken` otherwise (a malformed alert record is `Protocol("malformed alert")`,
so `Broken`). Its contract: the
state is always `specs.run WaitServerHello trace`; on `Err e` the state is `Failed`
and the trace ends with `AlertReceived` (if `e` is `Alert c`) or `Broken` (if not); on
`Ok` the state is `Connected`. On `Err` that trace is a local of `connect_with` and is
dropped there (see Open goals).

**What the client writes (sections 4.1.2, 5.1, 5.2).** `handshake`'s `written` clause,
on `Ok d`: `d.client_hello_record.1`, a `Seen` copy of the buffer passed to
`write_all` first, is
`specs.plain_record 22 769 d.client_hello.1` (a handshake record with legacy version
0x0301 around the ClientHello), and `d.client_flight.1`, the copy of the buffer passed
to `write_all` after the server's Finished, is `specs.plain_record 20 771 [ 1 ]`
(ChangeCipherSpec, appendix D.4) followed by `specs.client_flight`: the client's
Certificate (if any) sealed at sequence number 0 and its Finished at the next number,
or the Finished alone at 0, each a `specs.sealed_record` of type 22 under
`specs.write_key` / `specs.write_iv` of the client handshake traffic secret.
`record::plain_record` equals `specs.plain_record`. That each copy is of the buffer
then written is by the code (the copy is taken of the same local, next to the call):
the `Read`/`Write` traits have no contract over what the stream receives.

**The ClientHello (section 4.1.2).** `handshake`'s `hello` clause, on `Ok d`:
`d.client_hello.1` starts with type 1 and, when its body is under 2^24 bytes, is a whole
`specs.handshake_message 1` (a longer body would wrap its 3-byte length, as the twin's
casts do; a ClientHello that long needs ALPN names or a host of megabytes). Its body is
`specs.client_hello_body entropy.random entropy.session_id d.key_share.1 d.server_name.1 config.alpn`:
legacy_version 0x0303, the random, the 32-byte session id, the one cipher suite
0x1303, null compression, then server_name (RFC 6066) when a name is sent,
supported_groups with x25519 only, signature_algorithms with the eight schemes of
`offered_schemes` in order, ALPN (RFC 7301) with every configured name when there is
one, supported_versions with TLS 1.3 only, and key_share with one x25519 entry. The
key share is `specs.public_share entropy.key`: canonical X25519(key, 9). The name is
`specs.sent_name host`: for a DNS name (as `exo_trust_rt`'s `host_of` reads the host)
the name less all its trailing dots, nothing for an IP address. `wire::client_hello`'s
`body` clause and the writers' clauses (`put_u16`, `put_vec16`, `put_extension`) give
the bytes; `server_name`'s `sent` clause gives the name.

**The driver is total.** `handshake`, `run_handshake`, `connect_with`, `recv`, `send`,
`close`, the record and message readers, the `Read`/`Write` impls and the error
formatters are `#[total]`: every loop has a measure. Retries on `Interrupted` are
bounded (`MAX_INTERRUPTS`), `next_message` drops at most 8 ChangeCipherSpec records
and the buffer only grows to its bound, and `fill` reads at most
`MAX_RECORDS_WITHOUT_DATA` records without application data.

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
  and at most 4 + 131072, its first byte is its kind, and bytes 1 to 3 are the
  big-endian length of the rest (`header`, `framed`).
- `wire::certificate` returns between 1 and `MAX_PRESENTED` (16) entries.
- `key_update` accepts only 0 and 1 (`not_requested`, `requested`, `refused`).

## Open goals

- Constant time (`ct_eq`, X25519) is not a property Rattle can state: a contract is
  about values, not about the time taken. It stays a review item.
- `post_handshake_messages`' `read_update` / `write_update` bound how the secrets move
  (at most one `next_traffic_secret` step each, and then sequence number 0), but do not
  say that a received KeyUpdate always moves the read side, nor that the write side
  moves exactly when `update_requested` was set (section 4.6.3). Stating that needs a
  spec of the post-handshake message stream. The KeyUpdate differential tests compare
  the records (with and without a requested reply) with the twin's.
- `written` is about `Seen` copies of the buffers; that they are what reaches the
  stream is by the code, as `Read`/`Write` have no contract over the bytes sent.
- On `Err`, the failure trace is `run_handshake`'s, a local of `connect_with` that is
  dropped there; only a connected `TlsStream` keeps its trace. `connect_with` returns
  the twin's `TlsError`, so the trace has no way out, and a clause that only says "some
  trace ends in `Failed` with `AlertReceived` or `Broken`" would hold of
  `[AlertReceived]` or `[Broken]` alone (both lead to `Failed` from any state), so it is
  not stated. Closing this needs a new public entry point that takes the trace as an
  `&mut Vec<Event>` (with `connect_with` calling it), carrying `connect_with`'s
  clauses as well.
- Two inputs give messages the RFCs forbid, as the twin does: a host text of two or more
  dots only (such as `..`, which `exo_trust_rt`'s `dns_ok` accepts) trims to an empty
  name, sent as an empty HostName (RFC 6066 needs 1 to 2^16-1 bytes;
  `trimmed` allows `length s ≡ 0`); and an empty ALPN name in `config.alpn` is sent as
  an empty ProtocolName (RFC 7301 needs 1 to 255 bytes). Review items; the bytes match
  the twin's.
- `Entropy::from_os` has no contract (the random, session id and key are whatever the
  OS gave); `hello` and `keyed` are stated over the `Entropy` passed to `connect_with`.

Closed in part 6 (this PR): the KeyUpdate count and sequence-number reset (`updates`,
`started`, `read_update`, `write_update`; within the limits above), the client's
flight and ClientHello record as written (`written`), the ClientHello's contents
(`hello`), and the CertificateRequest context echo (`client_finished`, `context`).
The validity times are not a gap here: `exo_x509_rt`'s `CertIs` ties `not_before` /
`not_after` to the DER through `exo_der_rt`'s `specs.time` (UTCTime and
GeneralizedTime), so `chain_trusted`'s validity check is over the times in the DER.

Closed in part 5: the ServerHello extras (HelloRetryRequest random, distinct
extensions, supported_versions) are in `server_hello_key`, and the message headers are
in `framed`.

## Deliberate differences from the twin

- `send` marks the connection failed when writing to the transport fails. The twin
  leaves it usable. Failing closed is what the `fails_closed` clause states.
- `read_some` treats a reader that claims more bytes than the buffer as an error
  (`Protocol`). The twin would panic on the slice.
- `TlsError`'s `Debug` is written by hand (`#[total]`), as the twin's derived one. It
  prints the same text.
- `TlsError`'s `Display` text is made by `error_text`, which writes out exo_trust_rt's
  and exo_x509_rt's `Display` texts (`push_trust_text`, `x509_text`) so that the
  formatter is total. The differential tests compare the texts with the twin's.
- `io_error` builds the `io::Error` from that text (a `String`), where the twin boxes
  the `TlsError`. The `Display` is the same; the `io::Error`'s `Debug` shows the text
  rather than the variant, and `get_ref` gives a `String`, not a `TlsError`.
- `read_some` retries on `Interrupted` at most `MAX_INTERRUPTS` (2^20) times in a row,
  then returns the error. The twin retries forever. After the handshake the error goes
  through `recv`, so the connection is failed for good, where the twin's caller could
  have retried.
- `fill` reads at most `MAX_RECORDS_WITHOUT_DATA` (4096) records (handshake messages
  after the handshake, empty records) before application data, then fails with
  `Protocol("too many records without application data")`: the connection is failed for
  good and an unexpected_message alert is sent. The twin has no bound.
- `TlsStream<S>` needs `S: Read + Write + Drop`, because Rattle types are linear unless
  they derive `Drop`.
- `post_handshake_messages` sends the KeyUpdate reply before it changes the read keys
  (the twin changes them first), and returns after a KeyUpdate rather than looping
  once more (a KeyUpdate must end its record, so nothing is left). The bytes written
  are the same; on an error the connection fails either way.
- `server_name` trims the trailing dots (the twin's `trim_end_matches('.')`) by moving an end
  index, `wire::client_hello` writes the eight signature schemes one by one, and its
  ALPN loop walks the names with `split_first`. The bytes are the same.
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

`bazel test //rattle/crates/exo_tls:exo_tls_rt_test` runs 29 tests:

- All of the twin's tests: RFC 8448 key schedule and records, recorded handshakes,
  hostile servers, cut and changed streams.
- New tests for record headers, alerts, every state-machine transition, the 16-entry
  certificate limit, chains of 1 to 16 entries, and an alert after the handshake.
- `differential_hmac_and_hkdf`: `keys.rt`'s HMAC, HKDF-Extract and HKDF-Expand (every
  length 0 to 32, now thin wrappers of `exo_hkdf_rt`) against `//crates/exo_hkdf`, on keys and texts of 0 to 200 bytes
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
