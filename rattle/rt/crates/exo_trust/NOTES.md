# exo_trust_rt

Native Rattle rewrite of `//rust/crates/exo_trust` (issue #10). The crate is named
`exo_trust_rt` so the differential tests can link the Rust-dialect twin beside it.

Certificates are parsed by the native `//rt/crates/exo_x509:exo_x509_rt`. Its `parse` is
total, and its contract says that a certificate it returns fails closed
(`specs.CertFailsClosed`: strict DER, with no unknown critical extension and no malformed
extension entry). Before this follow-up, the crate called the Rust-dialect
`//rust/crates/exo_x509`, which has no contracts. `exo_x509_rt` is the only rt crate it
depends on. `exo_der_rt`, `exo_rsa_rt` and `exo_ecdsa_rt` were not added, because none of
them would discharge a goal (see "Open").

## Proved

`bazel build //rt/crates/exo_trust:exo_trust_rt` checks the contracts. Nothing uses
`proved = False`, `unproved` or an axiom, and no earlier contract was weakened.

**Total** (no panic, always ends, no IO, on any input): host parsing, base64, PEM,
`TrustStore::from_pem`, `len`, `is_empty`, `skipped`, `valid_at`, `allows_server_auth`,
`allows_key_usage`, `same`, `check_leaf`, `may_issue`, `path_has`, and `TrustError`'s
derives and `Display`. Before this follow-up,
`from_pem`, `valid_at`, `check_leaf` and `may_issue` were `#[unconfined] #[partial]`,
because they called the Rust-dialect `exo_x509`.

**Contracts carried over unchanged:**

- `parse_host` returns `Some(Ip a)` only with `length a` 4 or 16.
- `base64_decode` returns `Some` only when the input length is a multiple of 4.
- `certificates` returns at most `length text` certificates, and skips at most
  `length text + 1` blocks.
- `is_digit` is true only for `'0'..='9'`. `sextet` returns `Some n` only for `n < 64`.
- `TrustStore::len`, `is_empty` and `skipped` match the stored fields.
- `check_leaf`: a leaf with nameConstraints is not `Ok`. Validity is checked first, as
  in the twin, so a constrained leaf that is also expired reports `Expired`.
- `may_issue`: a CA with nameConstraints returns false.
- `verify_server`: an empty chain, or one longer than 16, is `BadChainLength`. `Ok` only
  when the chain length is 1 to 16. An empty store never yields `Ok`.
- The anchor loop keeps a parsed certificate only when `has_name_constraints` is false
  (`specs.kept_clear`).

**New in this follow-up** (`specs/Lib.antt` has the definitions):

- `from_pem` ensures `all_fail_closed result.anchors`. Every certificate that the store
  keeps is DER that `exo_x509_rt::parse` accepted, so it fails closed.
- `verify_server` ensures `leaf_parsed`: on `Ok`, the server's first certificate fails
  closed.
- `verify_server` ensures `anchor_parsed`: on `Ok`, some certificate in the store fails
  closed (`some_fails_closed`). So a store with no certificate that is strict DER and
  free of unknown critical extensions never yields `Ok`. That is stronger than the
  earlier rule that an empty store never yields `Ok`.
- `valid_at` returns true only when `not_before ≤ now ≤ not_after`.
- `allows_server_auth` and `allows_key_usage` are this crate's copies of exo_x509_rt's
  `Certificate` methods, with contracts: true only when extKeyUsage is absent or lists
  serverAuth or anyExtendedKeyUsage (`eku_allows_server`), and only when keyUsage is
  absent or has every bit asked for (`key_usage_allows`). exo_x509_rt's methods have no
  contract. A differential test checks that both copies give the same answers as
  exo_x509_rt's and the twin's methods.
- `check_leaf` ensures `leaf_passes` on `Ok`. That covers every check `check_leaf` makes
  except the host name:
  - the leaf is valid at `now`;
  - it is not a CA by basicConstraints;
  - it is allowed for server authentication (extKeyUsage) and for digitalSignature
    (keyUsage);
  - it has no nameConstraints.
- `may_issue` ensures `ca_passes` when it returns true. That covers every check
  `may_issue` makes:
  - basicConstraints is present, with `cA` true;
  - the pathLenConstraint, if any, allows `below` intermediates;
  - the CA is valid at `now`;
  - it is allowed for keyCertSign (keyUsage) and server authentication (extKeyUsage);
  - it has no nameConstraints;
  - its signature algorithm is one that can be verified.
- **`Ok` means a path from the leaf to a kept anchor** (`specs.trusted_path`). The only
  `return Ok(())` comes right after the call `path_found(&nodes, &anchors, &stack,
  candidate, now)`, whose `requires` is `trusted_path`. So these hold of the parsed
  certificates at that point:
  - the leaf is the first of them and passed `check_leaf`'s checks other than the host
    name (`leaf_ok`);
  - the stack is a path of 1 to 7 certificates (at most 6 intermediates) that starts at
    the leaf (`path_ok`), and no certificate is on it twice (`distinct`, from `path_has`'s
    new contract `absent`);
  - each certificate above the leaf is named as the issuer of the one below it (subject
    bytes equal to issuer bytes), and passed all of `may_issue`'s checks with the right
    number of intermediates below it; the one below it has a signature algorithm that can
    be verified (`link`);
  - the top certificate has a signature algorithm that can be verified too, so every
    certificate on the path has one, the leaf included;
  - the anchor tried is one the filter kept, so it has no nameConstraints, and its
    subject is the top certificate's issuer.

  The search loop's invariant holds `leaf_ok`, `path_ok` and `distinct` across every
  `pop`, every `stack[top_at].next += 1` (a `set` that keeps the frame's node) and every
  `push` (`proofs/Lib.antt`: `path_pop`, `path_set`, `path_push`, `distinct_pop`,
  `distinct_set`, `distinct_push`, `set_step`).

  This replaces the earlier `anchor_may_vouch`, whose one requirement (the anchor has no
  nameConstraints) is part of `trusted_path`.

### Non-vacuity

Each of these planted bugs was refused by `exo_trust_rt.dev`, where the property breaks:

- `from_pem` keeps a block that does not parse;
- an intermediate compared on its issuer rather than its subject;
- `may_issue` called on the child rather than the candidate;
- an anchor compared on its issuer rather than its subject;
- the wrong node pushed;
- the nameConstraints filter on anchors dropped;
- leaf expiry not checked, or a CA leaf accepted (`check_leaf`'s `passes`);
- the pathLenConstraint loosened by one, or CA validity not checked (`may_issue`'s
  `passes`);
- `Ok` returned for a leaf that does not parse (`leaf_parsed`, `anchor_parsed` and
  `empty` all fail);
- the leaf's extKeyUsage or a CA's keyCertSign or signature algorithm not checked;
- `allows_server_auth` accepting any purpose, or `allows_key_usage` accepting any
  overlapping bit;
- `same` always true;
- `path_has` asked about the child rather than the candidate, or missing a match;
- the signature algorithm read from the leaf rather than the top certificate.

`allows_key_usage` returning true for a missing keyUsage is what the twin does. Making it
false instead keeps the contract true, and that plant was caught by the tests (4 of them
fail).

## Open

Still not proved, and why:

- **That a successful signature check means the issuer signed the certificate.**
  `exo_x509_rt::verify_signature` is `#[unconfined] #[partial]` with no functional
  contract, because it calls the Rust-dialect `exo_hash`, `exo_sha512`, `exo_rsa` and
  `exo_ecdsa`. Calling `exo_rsa_rt` or `exo_ecdsa_rt` directly would not help either:
  - `exo_rsa_rt`'s `verify_pkcs1v15` and `verify_pss` are unconfined, with no functional
    contract. Only its EMSA padding checks are specified.
  - `exo_ecdsa_rt::verify_raw` has no contract tying it to `specs.verifies_raw`. Its
    `verify` only promises to refuse a signature that is not strict DER.
  - Both would still need the Rust-dialect hashes for the digest.

  So `trusted_path` covers every check on the parsed certificates except the signatures
  and the host name (next item). That each link's signature verified is in the code, at
  the `push` and at the `Ok`, but no contract states it.
- **That `Ok` means the leaf names the host.** `matches_dns_name` and `matches_ip` are
  total in `exo_x509_rt`, but they have no functional contract.
- **That a store whose certificate bytes all carry nameConstraints never yields `Ok`.**
  `exo_x509_rt::parse`'s contract says only `CertFailsClosed der`. No field of the
  returned `Certificate` (here `has_name_constraints`) is tied to the input bytes, and
  `CertFailsClosed` does not say which extensions are present. What is proved: the
  filter on the parsed field (`kept_clear`), and the anchor that vouches has that field
  false (`trusted_path`). Closing this needs a clause on `parse` in `exo_x509_rt`, such
  as `c.has_name_constraints ≡ true ↔` "the extensions hold 2.5.29.30".
- **Which DER each parsed certificate came from.** `parse`'s contract does not say that
  `c.der` is the input. So the certificates on the path and the vouching anchor cannot be
  tied to their own bytes, and their bytes cannot be shown to fail closed one by one.
  What is proved: the leaf's DER fails closed (`leaf_parsed`), some store certificate's
  DER does (`anchor_parsed`), and every DER the store keeps does (`all_fail_closed`).
  A clause `result ≡ Ok c → c.der.now ≡ der.now` on `parse` would close this.
- **Field values in general.** The same gap makes `leaf_passes`, `ca_passes` and
  `trusted_path` statements about the parsed fields, not about the DER. They are sound
  for the `Certificate` values that `parse` returned in this run, because those are the
  values the code checks. But no contract says that `parse` read those fields correctly.
  The differential tests check that against the twin.

Still `#[unconfined] #[partial]`:

- `verify_server`, which calls `verify_signature`;
- `from_file`, `system` and `read_at_most`, because `File::open`, `File::read`,
  `Path::is_file` and `std::env::var` are unconfined.

IPv4 parsing returns `None` before the multiply when the value is already above 25 or
the part already has three digits. The twin multiplies first and then rejects a value
above 255. Both reject the same inputs, and the differential tests check that.

## Library gaps

- No clause can mention another function's result, such as "what `parse` returns for
  these bytes". A postcondition about a parsed certificate inside `verify_server` is
  therefore stated as the `requires` of a call at the return point (`path_found`,
  `leaf_cleared`), as the earlier version did with `anchor_may_vouch`.
- Vec's `has_elements` (equality) and `AreClones Equal` (`all_equal same`) were enough
  to carry facts through `&ders[i]` and `der.clone()`. `at_take`, `at_set_same`,
  `at_set_other`, `at_front`, `at_end` and `length-take_of_le` covered the stack's
  `pop`, `set` and `push`. Nothing new was needed from Rattle's library.
- `same_bytes` (`Rattle.core.specs.Lemmas.Text.Pattern`) turns the slice `==` result
  into list equality.

## Tests

`bazel test //rt/crates/exo_trust:exo_trust_rt_test` passes 19 tests:

- the twin's 10 unit tests and its 4 file-loading cases;
- 5 differential tests against `//rust/crates/exo_trust` (and `//rust/crates/exo_x509`)
  on the same inputs:
  - hosts, base64 and PEM;
  - chains, including:
    - depth, the 64-check bound, and chain length;
    - a leaf that does not parse;
    - a constrained root beside a usable root;
    - a leaf, an intermediate and a root with nameConstraints;
    - github.com's real chain;
  - new: the `Debug` and `Display` text of every `TrustError` variant, including each
    `X509Error` payload. `TrustError`'s `Debug` is now derived, and the payload is now
    `exo_x509_rt::X509Error`;
  - new: exo_x509's 17 test certificates (`src/x509_vectors.rt`, copied unchanged) run
    through the store, as the leaf and as an intermediate, with the hosts they name, so
    that their chains reach path building and signature checks. The test asserts that
    the ECDSA, RSA-PSS (SHA-256, SHA-512) and RSA-SHA384 leaves verify. It also asserts
    that RSA-PSS with a 20-byte salt and SHA-1 reach no anchor. They cover
    RSA-PSS, SHA-1, a P-384 root, and certificates that `parse` refuses (unknown critical
    extension, duplicate extension, mismatched algorithms, v1, padded serial, trailing
    byte, truncated). Also covered: a middle certificate that does not parse, and a store
    block that is not a certificate. This crate now parses with exo_x509_rt and the twin
    with exo_x509, so this checks that they agree wherever a trust answer depends on them;
  - new: `allows_server_auth` and `allows_key_usage` against exo_x509_rt's and exo_x509's
    methods, on every certificate of both vector files, with six keyUsage masks. Both
    parsers must also accept the same certificates.

The tests use `exo_x509_rt::parse` and `exo_x509_rt::X509Error` where they used the
Rust-dialect crate. `//rust/crates/exo_x509` is a `test_deps` only, for the twin's errors
and methods.
