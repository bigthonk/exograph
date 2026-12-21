# exo_sha512_rt

Native Rattle rewrite of `//rust/crates/exo_sha512` for issue #10. The crate and Bazel
target are `exo_sha512_rt`, so the differential tests can link the Rust twin beside it.

## Proved

Every function is `#[total]`. The checker accepts the crate, including the tests.

- `update` leaves the engine equal to `absorb` of the old state and the new bytes, and
  the `streaming` clause says a later `absorb` of `rest` equals one `absorb` of the bytes
  joined. The same two clauses hold for `Sha512::update` and `Sha384::update`. The byte
  count is a `u128`, wrapping modulo 2^128, which is the width of FIPS 180-4's length
  field.
- `finish` returns the eight words of `finish`, which feeds `pad_tail`: the `0x80` byte,
  `zeros filled` zero bytes, and the length in bits as a 16-byte big-endian number,
  `(count * 8) % 2^128`. `finalize` returns that digest, with SHA-384 keeping 48 bytes.
- `sha512` and `sha384` return `sha512_fips` and `sha384_fips`: the FIPS 180-4 padding
  `pad`, then `blocks` of every 128-byte block. Each also ensures `WithinLimit`: the
  message is shorter than 2^125 octets, which is FIPS 180-4's limit of 2^128 bits. A
  slice on this target is shorter than 2^64 octets, so it is inside that limit. The
  streaming digest equals the FIPS digest for every message shorter than 2^125 octets.
- The initial values and the 80 round constants are written in `specs/Constants.antt`.
  `Sha512::new` and `Sha384::new` ensure those lists, so the code arrays are checked
  against the specification rather than against generated copies of themselves.
- `schedule`, `compress`, `push_byte`, and the digests meet the contracts that name the
  FIPS 180-4 schedule, round function, and compression.
- `Clone` for `Engine`, `Sha512`, and `Sha384` has `is_clone = λ original copy. copy ≡
  original`: a clone is the same computation. `Default` for `Sha512` and `Sha384` has
  `is_default = λ it. it ≡ (init, [], 0)`: the default is the state before any input.
- The NIST examples (empty, `abc`, the 896-bit message, and one million `a` bytes), the
  padding-boundary lengths, streaming splits, and clone all pass, and the differential
  tests match `//rust/crates/exo_sha512` on the same inputs, including bytes above 127
  and updates split into chunks of 17.

## Open goals

- `finalize` is specified by the streaming `finish` of the current state, not by `fips`
  of the whole stream. The model is `(state, pending, total)` and does not keep the
  bytes already hashed, so the contract cannot name that stream. A one-shot slice is
  proved equal to `fips`. A stream of 2^125 octets or more is outside FIPS 180-4; the
  128-bit counter still wraps as the length field does.
- The Rust twin counts bytes modulo 2^64. This crate counts them modulo 2^128. The two
  agree on every stream shorter than 2^64 octets, which is every stream a test can feed.

## Library gaps

None blocked a proof. `u128::wrapping_add` and `u128::wrapping_mul` already state the
sum and the product modulo 2^128. The Rust-dialect twin may do IO, so the differential
tests and their helpers are `#[unconfined]`. An impl of `Clone` or `Default` cannot
carry its own `ensures`; the clauses are the trait's `is_clone` and `is_default`.
