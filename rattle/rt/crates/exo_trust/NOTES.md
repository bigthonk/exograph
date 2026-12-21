# exo_trust_rt

Native Rattle rewrite of `//rust/crates/exo_trust` (issue #10). The crate is named
`exo_trust_rt` so the differential tests can link the Rust-dialect twin beside it.

Certificates are parsed, and signatures checked, by the native
`//rt/crates/exo_x509:exo_x509_rt`, the only rt crate this one depends on. Its contracts
are what this crate's are built on:

- `parse` is total. A certificate it returns fails closed (`specs.CertFailsClosed`:
  strict DER, with no unknown critical extension and no malformed extension entry). It is
  what the input bytes encode (`specs.CertIs`), and `c.der` is the input. Every field is
  tied to the bytes except a `signature_algorithm` of `None`. Since #162, that includes
  notBefore and notAfter, as RFC 5280's Unix seconds through exo_der_rt's `specs.time`.
  `None` means the algorithm is not one exo_x509_rt verifies. `trusted_path` requires
  `Some` on every certificate of the path. It does not read the anchor's own algorithm,
  since an anchor is trusted by its subject and key.
- `verify_signature` is total. Its `Ok` means `specs.Verified`: RFC 8017 verification
  (RSASSA-PKCS1-v1_5 or RSASSA-PSS) for an RSA key. For an EC key, it means FIPS 186-5
  ECDSA verification over the given message. Since #182 that takes no hypothesis:
  exo_ecdsa_rt proves its curves' p prime, and exo_x509_rt uses its `verdict` clause in
  place of the `Inverts`-guarded `sec1`.
- `matches_dns_name` and `matches_ip` are total. Their results are `specs.any_dns` (RFC
  6125, section 6.4) and `specs.any_ip`.

The first follow-up moved this crate from the Rust-dialect `//rust/crates/exo_x509`, which
has no contracts, to `exo_x509_rt`. This second follow-up uses those three contracts. They
were added in #92. The third follow-up uses `CertIs`'s validity times (#162) and gives
`parse_host` a functional spec (`specs/Host.antt`).

## Proved

`bazel build //rt/crates/exo_trust:exo_trust_rt` checks the contracts. Nothing uses
`proved = False`, `unproved` or an axiom, and no earlier contract was weakened.

**Total** (no panic, always ends, no IO, on any input): host parsing, base64, PEM,
`TrustStore::from_pem`, `len`, `is_empty`, `skipped`, `valid_at`, `allows_server_auth`,
`allows_key_usage`, `same`, `check_leaf`, `may_issue`, `path_has`, `verify_server`, and
`TrustError`'s derives and `Display`.

- `from_pem`, `valid_at`, `check_leaf` and `may_issue` became total in the first
  follow-up.
- `verify_server` became total in this one. Its search loop now has a proved measure (see
  below).

**Contracts carried over unchanged:**

- `parse_host` returns `Some(Ip a)` only with `length a` 4 or 16 (`ip_len`).
- `base64_decode` returns `Some` only when the input length is a multiple of 4.
- `certificates` returns at most `length text` certificates, and skips at most
  `length text + 1` blocks.
- `sextet` returns `Some n` only for `n < 64`.
- `TrustStore::len`, `is_empty` and `skipped` match the stored fields.
- `check_leaf`: a leaf with nameConstraints is not `Ok`. Validity is checked first, as
  in the twin, so a constrained leaf that is also expired reports `Expired`.
- `may_issue`: a CA with nameConstraints returns false.
- `verify_server`: an empty chain, or one longer than 16, is `BadChainLength`. `Ok` only
  when the chain length is 1 to 16. An empty store never yields `Ok`.
- The anchor loop keeps a parsed certificate only when `has_name_constraints` is false
  (`specs.kept_clear`).

**New in the first follow-up** (`specs/Lib.antt` has the definitions; the second follow-up
extends several of these, as described in the next list):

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
- `check_leaf` ensures `leaf_passes` on `Ok`. That covered every check `check_leaf` makes
  except the host name, which the second follow-up adds (`names_host`):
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
- **`Ok` means a path from the leaf to a kept anchor** (`specs.trusted_path`). In the
  first follow-up, the only `return Ok(())` came right after a checkpoint call
  `path_found(..)`, whose `requires` was `trusted_path`. The second follow-up states it in
  `verify_server`'s `ensures trusted` instead, and adds the signatures and the host name.
  These hold of the parsed certificates at that point. The items marked (2) are new in the
  second follow-up:
  - the leaf is the first of them and meets `leaf_passes`: `check_leaf`'s checks,
    including (2) the host name as `names_host` states it (`leaf_ok`; exact since the
    third follow-up);
  - the stack is a path of 1 to 7 certificates (at most 6 intermediates) that starts at
    the leaf (`path_ok`), and no certificate is on it twice (`distinct`, from `path_has`'s
    new contract `absent`);
  - each certificate above the leaf is named as the issuer of the one below it (subject
    bytes equal to issuer bytes), and passed all of `may_issue`'s checks with the right
    number of intermediates below it; (2) its key verified the signature of the one below
    (`signed_by`, in `link`);
  - (2) the anchor's key verified the top certificate's signature (`signed_by`), so every
    certificate on the path has a signature algorithm that can be verified, the leaf
    included;
  - the anchor tried is one the filter kept, so it has no nameConstraints, and its
    subject is the top certificate's issuer.

  The search loop's invariant holds `leaf_ok`, `path_ok` and `distinct` across every
  `pop`, every `stack[top_at].next += 1` (a `set` that keeps the frame's node) and every
  `push` (`proofs/Lib.antt`: `path_pop`, `path_set`, `path_push`, `distinct_pop`,
  `distinct_set`, `distinct_push`, `set_step`).

  This replaces the earlier `anchor_may_vouch`, whose one requirement (the anchor has no
  nameConstraints) is part of `trusted_path`.

**New in the second follow-up** (`specs/Lib.antt` has the definitions):

- **`verify_server`'s `Ok` is stated from the bytes** (`ensures trusted`,
  `specs.chain_trusted`). There are certificates such that:
  - each is what one of the server's DER blobs encodes, byte for byte, and the leaf is
    what the first blob encodes (`from_chain`, via `CertIs`);
  - each anchor is what one of the store's blobs encodes (`from_store`, via `CertIs`);
  - and among them is a `trusted_path`.

  This replaces the `path_found` checkpoint. Its `requires` held only of the local
  `Certificate` values. The clause is now on the public function, so exo_tls_rt sees it.
  By `CertIs`, every field that `trusted_path` reads is the one the DER holds. In the
  second follow-up notBefore and notAfter were the exceptions; the third follow-up closes
  that. The other fields are subject, issuer,
  public key, TBS bytes, signature bytes, signature algorithm, basicConstraints,
  keyUsage, extKeyUsage, subjectAltName and the presence of nameConstraints.
- **Every link's signature verified** (`signed_by`, in `link` and in `trusted_path`'s top
  step). Each certificate on the path has a signature algorithm. With it,
  `verify_signature` accepted the certificate's signature over its own TBSCertificate
  bytes, under the key of the certificate above it. For the top certificate, the key is
  the anchor's. `Verified` is RFC 8017 for RSA keys. For EC keys, the key is a point on its
  curve, the signature is strict DER, and FIPS 186-5 accepts it (when this was written,
  given exo_ecdsa_rt's hypothesis `Inverts`, which #182 proved).
- **The leaf names the host** (`names_host`, now part of `leaf_passes` and so of
  `check_leaf`'s `passes` and of `trusted_path`). The third follow-up replaced this
  definition with an exact one, below. In this follow-up, the leaf has a subjectAltName,
  and one of two things holds:
  - some dNSName covers the host's bytes by exo_x509_rt's `any_dns` (RFC 6125, section
    6.4: the whole host, a wildcard only as the whole left-most label, ASCII case
    ignored);
  - or the host is shaped as an address (`ip_shaped`) and some iPAddress equals a 4- or
    16-byte address, byte for byte. `ip_shaped` holds when the host is in brackets, or
    has a colon, or is one or more digits and dots. So nothing names the empty host, and
    a host with a letter in it, no colon and no brackets, such as `example.com`, is named
    only through a dNSName.

  `parse_host` gains two clauses:
  - `dns`: `Some(Dns d)` has `d` equal to the host's bytes;
  - `ip_shape`: `Some(Ip a)` only for an `ip_shaped` host. `ipv4` gains `dotted`: `Some`
    only for non-empty text in which every byte is a digit or a dot.
  The code now writes `String::from(host)` where it wrote `host.to_string()`. Both make
  the same string, but only the first has a contract that gives it.
- **The vouching anchor's DER has no nameConstraints extension.** It was parsed with
  `has_name_constraints` false, and by `CertIs` that field is "the extensions hold
  2.5.29.30". So a store whose certificates all carry nameConstraints never yields `Ok`.
  That closes the old open item.
- **The search ends.** The measure is `specs.pot (candidates + 2) 8 stack`. It reads the
  stack as a number in base `candidates + 2`, with `candidates + 1 - next` as each
  frame's digit and the leaf's frame as the most significant digit.
  - Moving a frame's `next` on lowers its digit.
  - A pop drops a digit.
  - A push lowers the top digit by one and adds a digit of at most `candidates + 1` one
    place down. With at most 7 frames, every place stays at least the base.

  The loop invariant also carries `nexts_le` (every `next` is at most `candidates`). The
  lemmas `pot_set`, `pot_pop` and `pot_push` are proved by induction on the stack.
- `verify_signature` is now called through `match` rather than `.is_ok()`, so the `Ok`
  branch has the fact that the clause needs. The behaviour is the same.

**New in the third follow-up:**

- **The validity window is the DER's.** Since #162, `CertIs` ties `c.not_before` and
  `c.not_after` to the certificate's notBefore and notAfter Time values, as exo_der_rt's
  `specs.time` reads them: RFC 5280, section 4.1.2.5, in Unix seconds, with UTCTime
  years 50 to 99 as 19xx. `trusted` gives `CertIs` for the leaf and for every path
  certificate (`from_chain`). It gives `valid_at` at `now` for the leaf (`leaf_passes`)
  and for every certificate above it (`ca_passes`, in `link`). So `Ok` now means that
  `now` was checked against the window each DER states, both ends included. The anchor's
  own validity is not checked, as in webpki: an anchor is its subject and key. No
  contract changed for this, only what `CertIs` means, so the clauses and proofs here
  stand as they were.
- **`parse_host` is exactly `specs.host_of`** (`specs/Host.antt`), so `names_host` is
  exact. The text is read as follows:
  - in brackets: IPv6, nothing else;
  - otherwise dotted-decimal IPv4 if it is that;
  - otherwise IPv6 if it has a colon;
  - otherwise a DNS name of letters, digits, `-`, `.` and `_`, 1 to 253 bytes without
    one trailing dot.

  `ipv4` reads four parts of 1 to 3 digits, with no leading zero unless the part is `0`,
  each at most 255. `ipv6` follows RFC 4291, section 2.2: eight groups of 1 to 4 hex
  digits, or one `::` standing for one or more zero groups, and an optional IPv4 tail in
  place of the last two groups. There is no zone index. Both are byte-at-a-time
  recursive specs (`v4`, `v6`) whose arguments are the reader's state. `names_host` is
  now a case split on `host_of host`:
  - `Ip a`: some iPAddress equals `a` (`any_ip`);
  - `Dns`: some dNSName covers the host (`any_dns`);
  - no host: nothing names it.

  This is what `check_leaf` matches, not an approximation. The old looseness is gone both
  ways. `1.2.3.4` is no longer named by a leaf listing only `5.6.7.8`. A dNSName spelled
  `192.0.2.7` no longer names that address. `ip_shaped`, `dotted_upto` and `dotted_byte`
  are removed. So are `parse_host`'s `ip_shape` and `dns` clauses and `ipv4`'s `dotted`;
  the new contract implies them. `ip_len` stays.

  To make this provable, `ipv4` and `ipv6` were rewritten as `split_first` loops that
  mirror the specs, with helpers `part`, `group`, `hex`, `v6_end`, `has_colon` and
  `is_dns_name`. They now return `Vec<u8>` rather than arrays. Only one goal needed a
  hand answer: `v6_end`'s zero-fill loop (`replicate-snoc`, in `proofs/Lib.antt`). The
  default tactic proves the rest, including `check_leaf`'s `passes` against the new
  `names_host`.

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

New in the second follow-up. Each of these was refused by the proved build. The
`ip_shape` and `dotted` clauses were later replaced by the third follow-up's exact ones:

- `check_leaf` accepting any dNSName host, or any IP host (`passes`);
- `parse_host` returning another name (`dns`);
- `parse_host`'s bracket test changed to `(`, or its colon test to `z` (`ip_shape`);
- `ipv4` accepting `x` as the separator, or returning an address for empty text
  (`dotted`);
- an intermediate's signature checked with the child's key rather than the issuer's;
- the anchor step checking the signature over the whole DER rather than the TBS bytes;
- `next += 0` in place of `next += 1`, which breaks the measure.

New in the third follow-up. Each of these was refused by the proved build:

- `names_host`'s IP case reading `any_dns` (`check_leaf`'s `passes`);
- `v6_end` refusing 7 groups with a `::` (`ltb 12` for `ltb 14`);
- `part_ok` allowing a leading zero on two digits (`ltb 2` for `ltb 1`: `part`'s `none`);
- `v6` reading an IPv4 tail from after the dot rather than from the group's start
  (`ipv6`).

Two plants are not on this list: a node parsed from `chain[0]` and an anchor parsed from
`store.anchors[0]`. Both were refused, but only because the proofs' structure changed.
They do not break `from_chain` or `from_store` either, since those blobs are in the
input.

`allows_key_usage` returning true for a missing keyUsage is what the twin does. Making it
false instead keeps the contract true, and that plant was caught by the tests (4 of them
fail).

## Open

Still not proved, and why:

- **That `Ok` means RSA or ECDSA "mathematically" verifies.** This crate relies on
  exo_x509_rt's `Verified`. That rests on exo_rsa_rt's and exo_ecdsa_rt's specs of RFC
  8017 and FIPS 186-5 (with no hypothesis left since #182). Nothing here adds to or
  weakens that.
- **`Err` reasons.** Only the shape of `Ok` is specified, beyond `bad_len` and `empty`.
  For example, nothing says that `UnknownIssuer` means "no path exists". The search's
  completeness is not stated, so a refusal is checked by the tests only.

Still `#[unconfined] #[partial]`: `from_file`, `system` and `read_at_most`. They call
`File::open`, `File::read` and `Path::is_file`, which are unconfined in Rattle's std
unless the caller has `io` clauses under a claim (std's README). `std::env::var` is
confined. No rt crate uses `io` clauses yet. Moving these three would change their
public signatures, and `verify_server` and `from_pem` do not reach them.

The host readers differ from the twin's in shape, not in answers. The twin indexes,
scans each part ahead, and stops early (a fourth digit, a ninth group). These walk
the text once with `split_first`. They keep the part or group being read and check it
when a separator or the end comes. `ipv6` checks its group count once, at the end. Both
refuse the same inputs, since a count over the limit stays over it. The random
differential test checks this.

## Library gaps

- No clause can mention another function's result, such as "what `parse` returns for
  these bytes". `CertIs` gets around this: `chain_trusted` quantifies over certificates
  that the bytes encode, so `verify_server` states its `Ok` as an `ensures`. The checkpoint
  `path_found` is gone. `leaf_cleared` is kept.
- A loop's measure is a single ℕ, so the backtracking search needs the positional
  `pot` rather than a lexicographic order on the stack.
- Vec's `has_elements` (equality) and `AreClones Equal` (`all_equal same`) were enough
  to carry facts through `&ders[i]` and `der.clone()`. `at_take`, `at_set_same`,
  `at_set_other`, `at_front`, `at_end` and `length-take_of_le` covered the stack's
  `pop`, `set` and `push`. Nothing new was needed from Rattle's library.
- `same_bytes` (`Rattle.core.specs.Lemmas.Text.Pattern`) turns the slice `==` result
  into list equality.

## Tests

`bazel test //rt/crates/exo_trust:exo_trust_rt_test` passes 21 tests:

- the twin's 10 unit tests and its 4 file-loading cases;
- 7 differential tests against `//rust/crates/exo_trust` (and `//rust/crates/exo_x509`)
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
    parsers must also accept the same certificates;
  - new in the second follow-up: wrong signatures, made by flipping the last byte of a
    DER, which is the signature's last byte (`wrong_signatures_on_the_path_agree_with_the_twin`).
    A wrong signature on the leaf, on the intermediate, on a leaf straight under the root,
    or on an RSA leaf gives `UnknownIssuer` on both sides. A store root with a wrong
    signature still anchors on both sides, since an anchor is trusted by its subject and
    key;
  - new in the third follow-up: `parse_host` against the twin's on 40,000 pseudo-random
    hosts (`random_hosts_agree_with_the_twin`, a fixed-seed LCG). Half are random bytes
    or random sequences of address pieces. The other half are addresses: dotted quads,
    and eight groups with a run dropped for `::`, maybe an IPv4 tail, maybe brackets, and
    sometimes one byte changed. The test asserts that more than 2,000 of them read as
    addresses and more than 2,000 as names. A planted bug that drops the IPv6 low byte to
    `v % 255`, at the end of the text only, with the spec changed to match so that the
    build still passes, made this test fail. The fixed host lists did not catch it.

The tests use `exo_x509_rt::parse` and `exo_x509_rt::X509Error` where they used the
Rust-dialect crate. `//rust/crates/exo_x509` is a `test_deps` only, for the twin's errors
and methods.
