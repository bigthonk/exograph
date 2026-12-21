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
`TrustStore::from_pem`, `len`, `is_empty`, `skipped`, `valid_at`, `check_leaf`,
`may_issue`, `path_has`, and `TrustError`'s derives and `Display`. Before this follow-up,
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
- `check_leaf` ensures `leaf_passes` on `Ok`: the leaf is valid at `now`, is not a CA
  by basicConstraints, and has no nameConstraints.
- `may_issue` ensures `ca_passes` when it returns true:
  - basicConstraints is present, with `cA` true;
  - the pathLenConstraint, if any, allows `below` intermediates;
  - the CA is valid at `now`;
  - it has no nameConstraints.
- **`Ok` means a path from the leaf to a kept anchor** (`specs.trusted_path`). The only
  `return Ok(())` comes right after the call `path_found(&nodes, &anchors, &stack,
  candidate, now)`, whose `requires` is `trusted_path`. So these hold of the parsed
  certificates at that point:
  - the leaf is the first of them and passed `check_leaf` (`leaf_ok`);
  - the stack is a path of 1 to 7 certificates (at most 6 intermediates) that starts at
    the leaf (`path_ok`);
  - each certificate above the leaf is named as the issuer of the one below it (subject
    bytes equal to issuer bytes), and passed `may_issue` with the right number of
    intermediates below it (`link`);
  - the anchor tried is one the filter kept, so it has no nameConstraints, and its
    subject is the top certificate's issuer.

  The search loop's invariant holds `leaf_ok` and `path_ok` across every `pop`, every
  `stack[top_at].next += 1` (a `set` that keeps the frame's node) and every `push`
  (`proofs/Lib.antt`: `path_pop`, `path_set`, `path_push`, `set_step`).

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
  `empty` all fail).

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

  So `trusted_path` covers every check except the signatures. That each link's signature
  verified is in the code, at the `push` and at the `Ok`, but no contract states it.
- **That `Ok` means the leaf names the host.** `matches_dns_name` and `matches_ip` are
  total in `exo_x509_rt`, but they have no functional contract.
- **That a store whose certificate bytes all carry nameConstraints never yields `Ok`.**
  `exo_x509_rt::parse`'s contract says only `CertFailsClosed der`. No field of the
  returned `Certificate` (here `has_name_constraints`) is tied to the input bytes, and
  `CertFailsClosed` does not say which extensions are present. What is proved: the
  filter on the parsed field (`kept_clear`), and the anchor that vouches has that field
  false (`trusted_path`). Closing this needs a clause on `parse` in `exo_x509_rt`, such
  as `c.has_name_constraints ≡ true ↔` "the extensions hold 2.5.29.30".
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

`bazel test //rt/crates/exo_trust:exo_trust_rt_test` passes 17 tests:

- the twin's 10 unit tests and its 4 file-loading cases;
- 3 differential tests against `//rust/crates/exo_trust` on the same inputs:
  - hosts, base64 and PEM;
  - chains, including:
    - depth, the 64-check bound, and chain length;
    - a leaf that does not parse;
    - a constrained root beside a usable root;
    - a leaf, an intermediate and a root with nameConstraints;
    - github.com's real chain;
  - new: the `Debug` and `Display` text of every `TrustError` variant, including each
    `X509Error` payload. `TrustError`'s `Debug` is now derived, and the payload is now
    `exo_x509_rt::X509Error`.

The tests use `exo_x509_rt::parse` and `exo_x509_rt::X509Error` where they used the
Rust-dialect crate. `//rust/crates/exo_x509` is a `test_deps` only, so that the twin's
errors can be built.
