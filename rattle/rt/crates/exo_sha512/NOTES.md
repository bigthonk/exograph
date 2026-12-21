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
  `finalize`, `sha512`, and `sha384` return that digest, with SHA-384 keeping 48 bytes.
- `schedule`, `compress`, `push_byte`, and the digests meet the contracts that name the
  FIPS 180-4 schedule, round function, and compression.
- The NIST examples (empty, `abc`, the 896-bit message, and one million `a` bytes), the
  padding-boundary lengths, streaming splits, and clone all pass, and the differential
  tests match `//rust/crates/exo_sha512` on the same inputs.

## Open goals

- No separate theorem says `sha512 msg ≡ sha512_fips msg`. The contracts stop at the
  streaming model `finish (absorb ...)`. Relating that model to `blocks` of `pad msg`
  is not proved.
- The byte count is kept modulo 2^64, and the length written at the end is that count
  times 8. FIPS 180-4 counts bits modulo 2^128. The two agree while the message is
  shorter than 2^64 bytes, which is the range these tests use. A message of 2^64 bytes
  or more is outside the model.

## Library gaps

None blocked a proof. `u64::wrapping_add` already states the sum modulo 2^64, so the
proofs do not need `usize_bits ≡ 64`. The Rust-dialect twin may do IO, so the
differential tests and their helpers are `#[unconfined]`.
