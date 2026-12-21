# exo_x509_rt

The native Rattle rewrite (issue #10) of `//rust/crates/exo_x509`: X.509 certificates
(RFC 5280) for the git transport's TLS client. Parsing, the accepted signature
algorithms, and host-name matching (RFC 6125). The Bazel target and crate are called
`exo_x509_rt`, so that the differential tests can link the Rust-dialect twin beside it.
Behaviour is the twin's, byte for byte; its `NOTES.md` describes what is parsed and
refused.

## What is proved

`bazel build //rt/crates/exo_x509` proves all of the following. No goal uses
`proved = False`, `unproved` or an axiom.

- **Totality.** The crate is `#![total]`. `parse`, every helper it calls,
  `parse_algorithm`, `matches_dns_name`, `matches_ip`, `allows_server_auth` and
  `allows_key_usage` never panic, always end, and do no IO, on every input. Every
  index, slice, cast and arithmetic step is a discharged goal, and every loop has a
  measure (`proofs/Invariants.antt`). The only function that is not total is
  `verify_signature` (see "Not proved").
- **The DER reader reads strict DER, as specified** (`src/der.rt` against
  `specs/Der.antt`). `Reader::read` returns `Ok t` only when
  `specs.tlv rest_before ≡ Some (t.tag, t.value, rest_after)`. `tlv` is the AnTT twin of
  strict DER: a single tag byte (tag numbers of 31 and up are refused), a short length or
  a long one of 1 to 4 bytes with no leading zero byte and a value of at least 0x80, and
  contents that fit. `expect`, `optional` (`Skips`), `finish`, `long_length` and
  `boolean` have matching contracts, and every read is shown to shrink what is left,
  which is the measure of each loop over a SEQUENCE.
- **`parse` fails closed** on extensions (`specs/Extensions.antt`). Its contract is
  `result ≡ Ok c → specs.CertFailsClosed der`. `CertFailsClosed` says that there is a
  reading of the input by `tlv` (a function, so the only one) as one SEQUENCE, with
  nothing after it, whose first TLV is a SEQUENCE (the TBSCertificate) whose fields are a
  run of TLVs that ends exactly at its end (`FieldsOk`). Each field tagged `[3]` is
  `ExtsOk`: exactly one SEQUENCE, with nothing after it, whose contents
  - are not empty (`SIZE (1..MAX)`);
  - are a run of SEQUENCEs that ends exactly at the end (`AllOk`);
  - consist of entries that are each exactly `OID, [BOOLEAN of 00 or FF], OCTET
    STRING` with nothing after it (`EntryOk`). Where the BOOLEAN is FF (critical), the
    OID is one of the five processed extensions: basicConstraints, keyUsage,
    extKeyUsage, subjectAltName and nameConstraints (`IsKnown`).

  Every predicate asks for a reading to exist, so bytes that `tlv` can't read satisfy
  none of them. So a returned certificate has no unknown critical extension and no malformed
  extension entry. `extensions` has the same property as `ExtsOk`.

The proofs were checked against broken code. If the refusal of unknown critical
extensions is weakened (`&& seen.len() > 5`), `EntryOk` no longer proves. If
`long_length` accepts a long length of 0x7f, its `ensures` fails.

### How the proofs go

- The tactic (`with_elements`) proves totality, the DER reader's contracts, `Skips` and
  most of the `prove!` steps by itself.
- `proofs/Lib.antt` has the answers that it leaves:
  - the loop invariant of `extensions`: what is still to read is `AllOk` only if the
    whole list is, as each entry adds a `step`;
  - `EntryOk` for one entry, split on whether the BOOLEAN is present;
  - the chain of `prove!` steps in `parse`. After each field of the TBSCertificate,
    `FieldsOk rest → FieldsOk tbs`, using two lemmas, `fields_read` (a field not tagged
    `[3]`) and `fields_opt` (an optional one);
  - the final step: `finish` leaves `[]`, and since `tlv` is a function, the reading
    in the contract is the code's.
- `specs` use inductive families (`AllOk`, `FieldsOk`, `EntryOk`) rather than recursion
  with fuel, so no lemma about fuel is needed.

## Differences from the twin (none observable)

- **Its own DER reader.** `src/der.rt` rewrites the part of `//rust/crates/exo_der`
  that parsing needs. The task named `//rust/crates/exo_der` as the dependency, but
  exo_der's root is a `.rs` file, which makes it an unconfined crate. Confined code,
  and so a `#[total]` `parse`, can't call it (Rattle `docs/REFERENCE.md`, "Contracts":
  "confined code can't call those functions"). exo_der is a `test_deps` of this crate
  instead, and the differential tests compare the two readers and every helper on the
  same bytes, and exo_der's own tests are ported (`src/tests/der_reference.rt`). Every
  DER failure is `X509Error::Malformed`, which is what exo_x509 turns `DerError` into.
- **`days_from_civil`** works on natural numbers. Every year is shifted by one era
  (400 years, 146,097 days), which is then taken back off. exo_der uses signed division
  for the year before March of year 0. The answer is the same. The tests compare
  `time` with exo_der's on every date of 116 years (see Tests).
- **Checks that never fire.** They keep the arithmetic or the proof local, and each is
  commented:
  - the guard on the accumulator in `long_length` and `small_unsigned`;
  - `rest.len() != 11 || year > 9999` in `time`;
  - the explicit `inner_alg.tag != SEQUENCE` in `parse`, which equal raw encodings
    already imply;
  - `entries.is_empty()` before the loop in `extensions`, which the twin finds after
    the loop with the same error.
- **Order of the refusals** in `extensions`. `critical && !is_known(id)` is tested
  before the five known ids are dispatched. The twin reaches that refusal only after
  them, so the answer is the same.
- **`Curve`** is this crate's own enum (`P256`, `P384`), which `verify_signature` maps
  to `exo_ecdsa::Curve`. This keeps `parse` free of the crypto crates. Its `Debug` text
  is the same.
- **OIDs** are arrays (`[u8; N]`) rather than `&[u8]` constants.
- **`Certificate` derives `Drop`** too, as plain Rattle types are linear.

## Not proved (open goals and limits)

- **`verify_signature` is `#[unconfined] #[partial]`.** It calls exo_hash, exo_sha512,
  exo_rsa and exo_ecdsa, Rust-dialect crates with `.rs` roots, so it is proved only free
  of undefined behaviour. Its answer is theirs, and the differential tests check it
  against the twin on 21 certificates against 6 issuers, also with a changed byte in
  the signed part.
- **Only the `Ok` direction.** The contracts say what an `Ok` implies: the DER reader
  reads what `tlv` reads, and a returned certificate fails closed. Since the
  predicates are false on bytes that break them, a certificate that breaks them gets an
  `Err`. That every well-formed certificate gets an `Ok` (completeness) is not stated.
- **Duplicate extensions** are refused (`DuplicateExtension`), but that is tested, not
  proved. Proving it would need `AllOk` to carry the ids seen so far.
- **The `[3]` field only in version 3** is tested, not stated in `CertFailsClosed`.
- **The OID check** (`der::oid`) is not part of `EntryOk`, which takes the OID's
  contents as they are.
- **Host-name matching** (`matches_dns_name`, the wildcard rules) and `matches_ip`
  are total but have no functional contract. They are checked against the twin on 16
  patterns and 33 host names, on label and name length limits, and on the names of the
  real certificates.
- **Field values** (validity times, keys, keyUsage bits, names) have no functional
  contract beyond totality. The differential tests compare every field.

## Library gaps

- **An unconfined crate can't be called from confined code** (REFERENCE.md,
  "Contracts"). Every Rust-dialect crate with a `.rs` root is one, so a native crate
  that wants totality has to rewrite what it calls (here exo_der's reader), or wait for
  a `.rt` root in the dependency.
- **`&str` constants need `const_eval = True`**, even in a test module in the Rust
  dialect (`core::str::RefStr` is another crate's type). The rule sets it for
  `src/tests/vectors.rt`.
- Nothing else was missing: `split_first`, `split_last`, `split_at`, `is_empty`, `==` on
  slices (proved by `with_elements`), `Vec::push` (allowed in total code) and
  `str::as_bytes` all have the contracts that were needed.

## Tests

- **`src/tests.rt`**: the twin's 12 tests, ported. They run in the Rust dialect, each
  `#[partial]`, and `#[unconfined]` where they check signatures. Vectors are in
  `src/tests/vectors.rt`, the twin's `src/tests/vectors.rs` copied unchanged.
- **`src/tests/der_reference.rt`**: exo_der's 10 tests, ported to `src/der.rt` in 8
  functions. Each input is also checked against exo_der itself. Added cases:
  - every length byte from 0x80 to 0x86 with every first value;
  - every one- and two-byte value through every helper;
  - years 0000 and 0001;
  - all days 0 to 32 of months 0 to 13 of every UTCTime year and 16 GeneralizedTime
    years at the edges of eras and centuries, compared with exo_der's `time`. That is
    the check on the rewritten `days_from_civil`.
- **`src/tests/differential.rt`**: 7 tests against `//rust/crates/exo_x509` and
  `//rust/crates/exo_der`. Whole results are compared through their `Debug` text.
  - `parse` on all 21 vectors, every prefix and three changes of every byte of six of
    them, and 3,150 changes of 1 to 4 random bytes (fixed xorshift seed);
  - the DER reader, walked into every constructed value, and each DER helper on the
    contents of every value;
  - `verify_signature` on 21 × 6 child and issuer pairs;
  - host names and IP addresses;
  - `allows_server_auth` and `allows_key_usage` on every parsed certificate, with
    several purposes and key usages;
  - the `Display` and `Debug` text of every error.

  The prefix and byte-change inputs also go through the DER comparison. The twin's
  `parse_algorithm` is private, so the RSA-PSS cases in `tests.rt` keep the twin's
  expected answers, and certificates carry it into the comparison.

  Loosening the wildcard rule (`*.com`) on purpose makes two tests fail.

## Size

| | Lines |
|---|---|
| Code, `src/*.rt` without tests | 1,510 (1,222 without comments and blank lines) |
| Specs, `specs/*.antt` | 122 |
| Proofs, `proofs/*.antt` | 246 |
| Tests, `src/tests.rt`, `src/tests/*.rt` | 1,221 (47 of them vectors), 27 tests |

The twin's `src/*.rs` without tests is 856 lines (with its Display impl). The rest is the DER reader (447 lines,
including comments) and the contracts.

If the crate grows, split it at `der.rt` (the reader), which could become its own
`.rt` crate for exo_trust and exo_tls to share.
