# exo_inflate_rt

Native Rattle port of `rattle/rust/crates/exo_inflate` (issue #10). zlib (RFC 1950) and
deflate (RFC 1951), with Adler-32 and CRC-32. The Bazel target and crate name are
`exo_inflate_rt`.

The crate depends on `@rattle//library/std` only. Differential tests link
`//rust/crates/exo_inflate` through `test_deps`.

## Done

- Same public API as the Rust twin: `Error`, `compress_bound`, `compress`, `decompress`,
  `decompress_prefix`, `decompress_prefix_to_vec`, `decompress_to_vec`, `compress_to_vec`,
  `inflate`, `deflate`, `deflate_bound`, `adler32`, `adler32_update`, `crc32`,
  `crc32_update`.
- The four buffer functions, `compress_bound` and `Error` keep the signatures of
  Rattle's verified zlib (`examples/zlib`, crates `zip` and `codec`).
- The crate is `#![total]`. Every library function is `#[total]`.
- Unit tests from the twin run as `#[test]` functions, including the zlib vectors.
- `differential` compares the native crate with `//rust/crates/exo_inflate` on all 45
  vectors and every prefix of them, on round trips including long and window-sized
  inputs at levels 0, 1, 3, 6 and 9, on short output buffers for both the encoder and
  the decoder, and on checksums and bounds.

## Proved

- Memory safety and totality of the library. The unit tests are proved to terminate
  and to stay in bounds. Each one is `panics_only_if { ⊤ }`, because `assert` may
  panic. The proved build exits 0.
- `inflate`, `decompress`, `decompress_prefix`, `decompress_prefix_to_vec` and
  `decompress_to_vec` stay inside the buffers they are given: a successful result's
  written length is at most the output length, and a prefix read is at most the input
  length. `decompress_to_vec` and `decompress_prefix_to_vec` also stay within `limit`.
- `deflate` and `compress` return 0 or a length that fits in `out` and is at most
  `deflate_bound` / `compress_bound` of the input. A nonzero result is a stream of at
  least 2 bytes (`deflate`) or 8 bytes (`compress`).
- `deflate_bound` is at least 5 and at most the spec bound. `compress_bound` is at
  least 8 and at most the spec bound.
- `Bits` keeps `count ≤ 64` and `count / 8 ≤ next`. A refill, take or skip does not
  move `next` past the input when `next` started inside it.
- Adler-32 keeps both sums below 65521. The update reduces after every byte, which is
  the same checksum as the stride of 5552 and keeps the `u32` additions in range.
- A Huffman walk returns a symbol below 288 and a length from 1 to 15. `reversed`
  returns a value below `2 ^ len` when `len ≤ 15`.
- `is_header` is the RFC 1950 header check named in `specs.is_header`.

## Open goals

- Functional agreement with RFC 1951 and with the verified decoder in
  `examples/zlib`. The proved contracts are totality and the buffer bounds. The zlib
  vectors, the twin's unit tests, and the differential tests check the bytes.
- Prefix independence: decoding a prefix of a stream, then the rest, is not stated as
  a contract. The differential tests decode every prefix of each zlib vector and
  compare both crates.
- `inflate` and `symbols` stop with `Invalid` if a fuel counter reaches zero
  (`input.len() * 8 + 64` blocks, and that plus `out.len()` symbols). The counter is
  there so the loops have a decreasing measure. The tests agree with the twin on the
  suite, including long repeats and stored blocks up to 131071 bytes. A proof that
  every stream the twin accepts still has fuel left is open.
- Adler-32 and CRC-32 equal the RFC definitions as functions of the input. Known-answer
  tests, continuation tests, and the differential tests check the values.
- The differential tests call the Rust twin. That crate's root is a `.rs` file, so its
  functions are unconfined and not total. Those tests, `check_pair`, `same_compressed`
  and `noise` are `#[partial]`. The library itself stays total.

## Library gaps

- Contracts cannot call Rattle functions, so the numeric bounds live in `specs/Lib.antt`.
- `//rust/crates/exo_inflate` exports no contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_inflate/src/*.rs` finds none.
- `examples/zlib` proves a stronger `Inflates` relation. This crate does not depend on
  that example, and its contracts do not name that relation.
- A `for` loop in a `#[partial]` function has no measure field. The prefix loop in
  `twin_matches_on_zlib_vectors` therefore has an invariant and no measure.

## Differences from the twin that the tests still match

- Adler-32 reduces after every byte.
- `compress_bound` and `deflate_bound` clamp a result below 8 or 5 up to that minimum.
  For every length the ordinary formula is already above the minimum, and the
  differential tests check lengths 0, 1, 100, 65535, 65536, 70000 and 131071.
- The decoder rejects a few out-of-range table entries that a well-formed code never
  produces. The differential tests compare all 45 vectors, every prefix of them,
  80 freshly damaged streams from four vectors, and 40 random inputs both raw and
  with a zlib header, with the twin. Every vector is also decoded into buffers of 0
  and 1 bytes. The damaged streams and the random inputs with a zlib header are also
  decoded into a buffer of 1 byte.
- The encoder has extra checks the twin does not: `stored` and `deflate` return 0 when
  the output is short or the fixed-code length is outside 2 through the bound,
  `Sink::finish` returns `None` when `at` is past the buffer, and `emit` writes the
  extra bits only when the base is at most the value. On the inputs the twin accepts,
  those checks do not change the bytes. The differential tests compare the compressed
  output.
- Two unit tests differ from the twin's source. `round_trips_across_stored_block_sizes`
  builds each length with `noise(1, len)`, so the seed stays a `u32`.
  `trailing_bytes_and_the_count_consumed` matches the decode result instead of calling
  `unwrap`, and still asserts that the decode succeeded.

## Size

The library sources are longer than the twin because of contracts and the bounds the
prover needs. A clean split would be the decoder (`inflate`, `bits`, `code`) and the
encoder (`deflate`), with the checksums shared. This stream keeps them in one crate,
as the twin does. The folder stays `exo_inflate`, and the target is `exo_inflate_rt`,
because issue #10 names that target and the twin already uses the crate name
`exo_inflate`.

## Build labels

Issue #10 names the Bazel target and the crate `exo_inflate_rt`, so the twin's crate
name `exo_inflate` stays free for `test_deps`. From `rattle/`:

```
bazel build //rt/crates/exo_inflate:exo_inflate_rt
bazel test //rt/crates/exo_inflate:exo_inflate_rt_test
```

## Public API

```
pub enum Error { Invalid, TooSmall }
pub fn compress_bound(len: usize) -> usize;
pub fn compress(data: &[u8], level: u8, out: &mut [u8]) -> usize;
pub fn decompress(stream: &[u8], out: &mut [u8]) -> Result<usize, Error>;
pub fn decompress_prefix(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error>;
pub fn decompress_prefix_to_vec(input: &[u8], limit: usize) -> Result<(Vec<u8>, usize), Error>;
pub fn decompress_to_vec(stream: &[u8], limit: usize) -> Result<Vec<u8>, Error>;
pub fn compress_to_vec(data: &[u8], level: u8) -> Vec<u8>;
pub fn inflate(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error>;
pub fn deflate(data: &[u8], level: u8, out: &mut [u8]) -> usize;
pub fn deflate_bound(len: usize) -> usize;
pub fn adler32(data: &[u8]) -> u32;
pub fn adler32_update(adler: u32, data: &[u8]) -> u32;
pub fn crc32(data: &[u8]) -> u32;
pub fn crc32_update(crc: u32, data: &[u8]) -> u32;
```
