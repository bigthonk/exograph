# exo_trust_rt

Native Rattle rewrite of `//rust/crates/exo_trust` (issue #10). The crate is named
`exo_trust_rt` so the differential tests can link the Rust-dialect twin beside it.

Certificate DER is read by `//rust/crates/exo_x509`, which uses `//rust/crates/exo_der`.
This crate depends on both and calls only `exo_x509`.

## Proved

`bazel build //rt/crates/exo_trust:exo_trust_rt` checks the contracts. No
`proved = False`.

Host parsing, base64 and PEM are total. Their contracts:

- `parse_host` returns `Some(Ip a)` only with `length a` 4 or 16.
- `base64_decode` returns `Some` only when the input length is a multiple of 4.
- `certificates` returns at most `length text` certificates, and skips at most
  `length text + 1` blocks.
- `is_digit` is true only for `'0'..='9'`. `sextet` returns `Some n` only for `n < 64`.

`TrustStore::len`, `is_empty` and `skipped` match the stored fields.

Chain checks that do not need a functional contract from `exo_x509`:

- `check_leaf`: a leaf with nameConstraints is not `Ok`. Validity is checked first,
  as in the twin, so a constrained leaf that is also expired reports `Expired`.
- `may_issue`: a CA with nameConstraints returns false.
- `verify_server`: an empty chain, or one longer than 16, is `BadChainLength`.
  `Ok` only when the chain length is from 1 to 16. An empty store never yields `Ok`.
- After `check_leaf` returns `Ok`, `leaf_cleared` requires that the leaf has no
  nameConstraints. The anchor loop keeps a parsed certificate only when
  `has_name_constraints` is false, and the loop invariant says every kept anchor
  has that field false. `Ok` is returned only after `anchor_may_vouch`, which
  requires the same of the anchor whose signature was checked.

## Open

`exo_x509::parse`, `verify_signature`, `matches_dns_name` and `matches_ip` are
Rust-dialect functions with no functional contracts. These are therefore not proved
from those callees:

- that a successful signature check means the issuer signed the certificate;
- that `Ok` means the leaf names the host and a path reaches a trusted anchor;
- that a store whose certificate bytes all carry nameConstraints never yields `Ok`.
  The store holds DER, and `parse` has no contract that relates those bytes to
  `has_name_constraints`. The filter on the parsed field is proved above.

`from_pem`, `from_file`, `system`, `read_at_most`, `valid_at`, `check_leaf`,
`may_issue` and `verify_server` are `#[unconfined]` and `#[partial]`. Confined code
cannot call a crate whose root is a `.rs` file, and `File::open`, `File::read` and
`Path::is_file` are unconfined. `TrustError`'s `Debug` is written out and marked
`#[unconfined]` because `X509Error`'s derived `Debug` may do IO. Its equality derives
are `#[partial]` because `X509Error`'s derived equality may panic.

IPv4 parsing returns `None` before the multiply when the value is already above 25
or the part already has three digits. The twin multiplies first and then rejects a
value above 255. Both reject the same inputs; the differential tests check that.

## Tests

`bazel test //rt/crates/exo_trust:exo_trust_rt_test`: 16 passed. Fourteen are the
twin's unit tests and its four file-loading cases. Two are differential tests
against `//rust/crates/exo_trust` on the same hosts, base64, PEM and chains,
including depth, the 64-check bound, chain length, a leaf that does not parse,
a constrained root beside a usable root, and a leaf, an intermediate and a root
with nameConstraints.
