# exo_x509_rt

The native Rattle rewrite (issue #10) of `//rust/crates/exo_x509`: X.509 certificates
(RFC 5280) for the git transport's TLS client. Parsing, the accepted signature
algorithms, signature checks, and host-name matching (RFC 6125). The Bazel target and
crate are called `exo_x509_rt`, so that the differential tests can link the Rust-dialect
twin beside it. Behaviour is the twin's, byte for byte; its `NOTES.md` describes what is
parsed and refused.

It is built on the native crates: DER is `exo_der_rt` (total and proved), and signatures
go through `exo_rsa_rt` and `exo_ecdsa_rt` (which hash with `exo_hash_rt` and
`exo_sha512_rt`). It has no Rust-dialect dependency outside its tests.

## What is proved

`bazel build //rt/crates/exo_x509` proves all of the following. No goal uses
`proved = False`, `unproved` or an axiom, and no function is `#[unconfined]`.

- **Totality.** The crate is `#![total]`, and every function is: `parse`,
  `verify_signature`, `matches_dns_name`, `matches_ip`, `allows_server_auth`,
  `allows_key_usage` and every helper never panic, always end and do no IO, on every
  input. Every `while` and `loop` has a measure (`proofs/Invariants.antt`); `for` loops
  run over a slice's iterator, which ends.
- **`parse` returns what the DER says** (`specs/Cert.antt`). Its `fields` clause is
  `result ≡ Ok c → specs.CertIs der c`, over exo_der_rt's specs of strict DER (`read`,
  `expect`, `first` and the contents of primitive values). `CertIs` says:
  - `der` is one SEQUENCE, with nothing after it, of the TBSCertificate (whose whole
    encoding is `c.tbs`), the signatureAlgorithm, and a BIT STRING with no unused bits
    whose bytes are `c.signature`; `c.der` is `der` (also its own clause `der`);
  - `c.signature_algorithm`, when there is one, is the algorithm the AlgorithmIdentifier
    names (`AlgIs`: the OID of `alg_oid a`, and the parameters of its scheme: NULL for
    PKCS #1 v1.5, nothing for ECDSA, and for PSS the RSASSA-PSS-params of
    RFC 4055 with an explicit hash, MGF1 over the same hash and a salt as long as the
    digest);
  - `TbsIs`: the version (`[0] EXPLICIT`, v1 when absent), a DER serialNumber, the inner
    signature whose whole encoding equals the outer one, `c.issuer` and `c.subject` as
    the whole encodings of their SEQUENCEs, a validity of two values, the public key
    (`KeyIs`: rsaEncryption with NULL parameters and an RSAPublicKey of two
    non-negative INTEGERs whose magnitudes are `n` and `e`; id-ecPublicKey on P-256 or
    P-384 with the point as it is; anything else is `Unsupported`), the optional
    issuerUniqueID and subjectUniqueID, and the optional extensions, then nothing;
  - the extensions (`ExtsIs`, only in a v3 certificate): exactly one non-empty SEQUENCE
    of Extensions (`Entries`), and each of `basic_constraints`, `key_usage`,
    `ext_key_usage`, `subject_alt_names` is absent when its extension is and otherwise
    the decoding of its extnValue (`BcIs`, `KuIs`, `EkuIs`, `SanIs`, with `NameIs` for
    each GeneralName); `has_name_constraints` says whether there is a nameConstraints
    extension (`ExtFieldsAre`).

  Every predicate asks for a reading to exist, and exo_der_rt's `read` is a function, so
  that reading is the only one.
- **`parse` fails closed** (`specs/Extensions.antt`, the unnamed clause, which
  exo_trust_rt uses): `result ≡ Ok c → specs.CertFailsClosed der`. A returned
  certificate has no extension marked critical other than the five it processes, and
  every extension entry is exactly `OID, [BOOLEAN], OCTET STRING`. It is now derived
  from `TbsIs` (`tbs-fields` in `proofs/Lib.antt`).
- **`verify_signature` is RFC 8017 and FIPS 186-5 verification, by exo_rsa_rt and
  exo_ecdsa_rt** (`specs/Sig.antt`).
  `result ≡ Ok tt → specs.Verified …` and `result ≡ Err x → specs.Refused … x`:
  - under an RSA key, `Ok` means the modulus and exponent are a key that exo_rsa_rt
    accepts (`IsKeyOf`: odd modulus of 2048 to 8192 bits, odd exponent of at least 3
    and below the modulus)
    and RSASSA-PKCS1-V1_5-VERIFY or RSASSA-PSS-VERIFY with the algorithm's hash answers
    "valid signature" (exo_rsa_rt's `Pkcs1Verifies` and `PssVerifies`). `BadSignature`
    means that the algorithm is an RSA one, the key is acceptable and the scheme answers
    "invalid signature"; `Unsupported` means an ECDSA algorithm or a key that is not
    acceptable;
  - under an EC key (`verify_ec`, `EcVerified` and `EcRefused`), `Ok` means an ECDSA
    algorithm, key bytes that are a point on the curve (exo_ecdsa_rt's `key_of`, SEC 1
    uncompressed), and a signature that is strict DER of (r, s) which FIPS 186-5 accepts
    (exo_ecdsa_rt's `verifies`) on that point and the algorithm's digest of the message
    (exo_rsa_rt's `hash_of`). `BadSignature` means the signature is not strict DER or
    `verifies` rejects it; `Unsupported` means an RSA algorithm or bytes that are not a
    point. The `verifies` part holds given `Inverts` (the curve's p is prime), the
    hypothesis that exo_ecdsa_rt's own contract takes;
  - any other key gives `Unsupported`.
- **Host-name matching is a byte-level RFC 6125 spec** (`specs/Name.antt`).
  `matches_dns_name names host ≡ specs.any_dns names host` and `matches_ip names ip ≡
  specs.any_ip names ip`, and each helper equals its namesake: `labels` (one trailing
  dot dropped, split at each dot, 1 to 253 bytes, labels of 1 to 63 bytes of letters,
  digits, `-`, `_` and `*`), `label_eq` (ASCII case-insensitive), `has_star`,
  `any_star`, `pairs_match` and `dns_matches` (the host has no `*`, as many labels, the
  first pattern label may be exactly `*` when the pattern has at least three labels, any
  other `*` matches nothing). `matches_ip` is byte equality with an iPAddress.
- **`is_known`** is exactly `IsKnown` (both directions).
- **Each helper of `parse` and `parse_algorithm`** has the contract its piece of the
  spec needs: `public_key` (`KeyIs`), `basic_constraints`, `key_usage`,
  `ext_key_usage`, `general_name`, `subject_alt_names`, `entry`, `extensions`,
  `version_of`, `serial_is_der`, `tbs_fields` (`TbsIs`), `hash_algorithm`, `pss_hash`,
  `pss_mgf`, `pss_salt`, `pss_params` (`PssResult`) and `parse_algorithm` (`AlgIs`).

The proofs were checked against broken specs: adding a false conjunct to `KeyIs`,
`CertIs`, `AlgIs`, `HashWrapIs`, or changing `VersionIs None` to 2, makes the matching
function's goal fail; so do, in `specs/Name.antt`, needing four labels around a
wildcard, comparing labels case-sensitively, dropping `_` from the label bytes,
splitting at `/` instead of `.`, letting the host hold a `*`, and letting a dNSName
match an IP address. Requiring `verifies ≡ false` in `EcVerified`, or dropping the
point condition from `EcRefused`'s `Unsupported`, fails too; so does dropping
nameConstraints from `is_known`.

### How the proofs go

- The tactic (`with_elements`) proves totality and most contracts by itself, given the
  loop invariants in `proofs/Invariants.antt`: each loop over a SEQUENCE says "what was
  read so far, then what the rest reads, is what the whole reads", and each name loop
  walks a slice with `split_first` and says "the answer for the whole is the answer for
  what is left".
- `proofs/Lib.antt` answers what it leaves: the Σ of each `…Is` predicate is built from
  the `known` record of the function (`expect`, `read` and `optional` ensures, and
  `cc` for injectivity of `Ok`); `lookup-hit` and `lookup-miss` move `ExtFieldsAre`
  across one more extension; `opt-of` turns an `optional` result into `OptIs`;
  `expect-read`, `expect-step`, `read-step` and `opt-step` turn `TbsIs` into
  `FieldsOk`; `split-label` says the first label is the bytes before the first dot;
  `strip-snoc` says what dropping a trailing dot does after `split_last`; `verify_ec`'s
  two clauses carry exo_ecdsa_rt's `KeyAt` point into `verify`'s `sec1` clause
  (`ec-moved` renames its curve and digest).

## Differences from the twin (none observable)

- **The DER reader is exo_der_rt**, through `?` and `impl From<DerError> for
  X509Error` (every DER failure is `Malformed`, as the twin's). `src/tag.rt` re-exports
  its tags and adds the context tags.
- **`pss_params` is split** into `pss_hash`, `pss_mgf` and `pss_salt`, one per field.
  Every failure in a field is still `Malformed` and every refusal `Unsupported`, with
  Malformed winning, as before.
- **The name loops** walk slices with `split_first` instead of indexing, and the first
  pair of labels is taken before the loop over the rest. The answers are the same
  booleans (the differential tests compare them on every name of up to four bytes over
  `a`, `B`, `_`, `*`, `.` and `/`, and more).
- **Checks that never fire.** They keep the proof local, and each is commented: the
  explicit `inner_alg.tag != SEQUENCE` in `tbs_fields`, which equal raw encodings
  already imply; `entries.is_empty()` before the loop in `extensions`, which the twin
  finds after the loop with the same error.
- **Order of the refusals** in `extensions`. `critical && !is_known(id)` is tested
  before the five known ids are dispatched. The twin reaches that refusal only after
  them, so the answer is the same.
- **`Curve`** is this crate's own enum (`P256`, `P384`), which `verify_signature` maps
  to `exo_ecdsa_rt::Curve`. Its `Debug` text is the twin's.
- **OIDs** are arrays (`[u8; N]`) rather than `&[u8]` constants.
- **`Certificate` derives `Drop`** too, as plain Rattle types are linear.

## Not proved (open goals and limits)

- **ECDSA rests on `Inverts`.** The EC verdict is stated under the hypothesis that the
  curve's p is prime (`Inverts`), as exo_ecdsa_rt's `sec1` clause is. Without it the
  contract still says that `Ok` needs an ECDSA algorithm, a point and a strict-DER
  signature.
- **Only the `Ok` direction for parsing.** The contracts say what an `Ok` implies; a
  certificate that breaks them gets an `Err`. That every well-formed certificate gets an
  `Ok` (completeness), and which error it gets, is not stated.
- **The validity times are not specified.** `CertIs` reads the two values of the
  validity, but `c.not_before` and `c.not_after` have no spec: exo_der_rt's `time` has
  no contract. The differential tests compare them with the twin.
- **`signature_algorithm ≡ None`** (an algorithm outside the supported list) is
  `SigAlgIs v None = ⊤`: it is not stated which algorithms give None.
- **`Verified` and `Refused` are not shown to exclude each other.** For RSA,
  `BadSignature` is stated with a key that exo_rsa_rt makes, and uniqueness of that key
  (`IsKeyOf` as a function of `n` and `e`) is not proved here. For EC, `key_of` is a
  function, so the point is the same in both, and `verifies` is a Bool.
- **Duplicate extensions** are refused (`DuplicateExtension`), but that is tested, not
  stated: `ExtFieldsAre` takes the last extension with an id (`lookup`), which is the
  only one in a certificate that `parse` returns.
- **nameConstraints are not matched.** Neither the twin nor this crate processes
  them: `has_name_constraints` is proved to say whether the extension is present, and
  exo_trust_rt refuses a CA that has one. There is no nameConstraints matcher to prove.
- **Policy fields** (allows_server_auth, allows_key_usage) are total but have no
  functional contract; the differential tests compare them.

## Library gaps

- **`&str` constants need `const_eval = True`**, even in a test module in the Rust
  dialect. The rule sets it for `src/tests/vectors.rt`.
- **Two slices' `==`** gives `eq a b`, a trait method that a spec can't compute with,
  so `same` keeps `result ≡ true ↔ a ≡ b` and `bytes_eq` restates it as
  `specs.same_bytes` with a short lemma.
- **Loop measures see slices as lists** (`length now.tail`), invariants as slices
  (`now.tail.now`).

## Tests

- **`src/tests.rt`**: the twin's 12 tests, ported. They run in the Rust dialect, each
  `#[partial]` and none `#[unconfined]`, now that `verify_signature` is native. Vectors
  are in `src/tests/vectors.rt`, the twin's `src/tests/vectors.rs` copied unchanged.
- **`src/tests/der_reference.rt`**: exo_der's tests, run on exo_der_rt (8 tests), most
  inputs also checked against exo_der: every length byte 0x80 to 0x86 with every first
  length byte, every one- and two-byte value through every helper, the absolute times
  of years 0000 and 0001, and every day 0 to 32 of months 0 to 13 of every UTCTime year
  and 16 GeneralizedTime years. exo_der_rt's own tests do not have the length-byte
  sweep, the absolute times of years 0000 and 0001, or the GeneralizedTime grid.
- **`src/tests/differential.rt`**: 9 tests against `//rust/crates/exo_x509` and
  `//rust/crates/exo_der`. Whole results are compared through their `Debug` text.
  - `parse` on all 21 vectors, every prefix and three changes of every byte of six of
    them, and 3,150 changes of 1 to 4 random bytes (fixed xorshift seed);
  - exo_der_rt's reader against exo_der's, walked into every constructed value, and
    each DER helper on the contents of every value;
  - `verify_signature` on each child that parses with a supported algorithm (13 of the
    21) against each of the 6 issuers;
  - host names and IP addresses: 22 patterns against 33 hosts, label and name length
    limits, the names of the real certificates, and every name of up to four bytes over
    `a`, `B`, `_`, `*`, `.` and `/` as a pattern against every other as a host
    (2,418,025 pairs);
  - `allows_server_auth` and `allows_key_usage` on every parsed certificate;
  - the `Display` and `Debug` text of every error;
  - the context tags against exo_der's `context_constructed` and `context_primitive`.

  The twin's `parse_algorithm` is private, so the RSA-PSS cases in `tests.rt` keep the
  twin's expected answers, and certificates carry it into the comparison.


## Size

| | Lines (`wc -l`) |
|---|---|
| Code, `src/*.rt` without tests | 1,371 (1,073 without comments and blank lines) |
| Specs, `specs/*.antt` | 691 |
| Proofs, `proofs/*.antt` | 1,060 |
| Tests, `src/tests.rt`, `src/tests/*.rt` | 1,317 (47 of them vectors), 29 tests |

A proved build of the crate takes about 25 s with a warm disk cache, and the test about
5 s.
