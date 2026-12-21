# exo_sha512_rt

Native Rattle rewrite of `//rust/crates/exo_sha512` for issue #10. The crate and Bazel
target are `exo_sha512_rt`, so the differential tests can link the Rust twin beside it.

## Proved

Every function is `#[total]`. The checker accepts the crate, including the tests.

- `update` leaves the engine equal to `absorb` of the old state and the new bytes, and
  the `streaming` clause says a later `absorb` of `rest` equals one `absorb` of the bytes
  joined. The same two clauses hold for `Sha512::update` and `Sha384::update`.
- `finish` returns the eight words of `finish`, which feeds `pad_tail`: the `0x80` byte,
  `zeros filled` zero bytes, and the length in bits as a 16-byte big-endian number.
  `finalize` returns that digest, with SHA-384 keeping 48 bytes.
- `sha512` and `sha384` return `sha512_fips` and `sha384_fips`: the FIPS 180-4 padding
  `pad`, then `blocks` of every 128-byte block. The proof uses that a slice is shorter
  than 2^64 bytes (`2 * length < 2^64` on this target).
- The initial values and the 80 round constants are written in `specs/Constants.antt`.
  `Sha512::new` and `Sha384::new` ensure those lists, so the code arrays are checked
  against the specification rather than against generated copies of themselves.
- `schedule`, `compress`, `push_byte`, and the digests meet the contracts that name the
  FIPS 180-4 schedule, round function, and compression.
- The NIST examples (empty, `abc`, the 896-bit message, and one million `a` bytes), the
  padding-boundary lengths, streaming splits, and clone all pass, and the differential
  tests match `//rust/crates/exo_sha512` on the same inputs, including bytes above 127
  and updates split into chunks of 17.

## Open goals

- The byte count is kept modulo 2^64, and the length written at the end is that count
  times 8. FIPS 180-4 counts bits modulo 2^128. The two agree while the message is
  shorter than 2^64 bytes. A one-shot slice is in that range. A stream of 2^64 bytes or
  more is outside the model, and `finalize` is specified by the streaming `finish`, not
  by `fips` of the whole stream.
- `Engine`, `Sha512`, and `Sha384` derive `Debug`, as the Rust twin does. The twin also
  derives `Clone` and `Default`, which this crate implements by hand.
- `clone` and `default` are `#[total]`, and the tests check them, including SHA-384.
  Rattle takes the clauses of a trait method from the trait, so these impls cannot add
  `ensures result ≡ self` or `ensures result ≡ (init, [], 0)`. The bodies call the
  contracted `new` and copy the engine fields.

## Library gaps

None blocked a proof. `u64::wrapping_add` already states the sum modulo 2^64, so the
proofs do not need `usize_bits ≡ 64`. The Rust-dialect twin may do IO, so the
differential tests and their helpers are `#[unconfined]`. An impl of `Clone` or
`Default` cannot carry its own `ensures`: the compiler reports that an impl's method
takes its clauses from its trait.
