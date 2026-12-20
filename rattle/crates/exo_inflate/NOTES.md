# exo_inflate

zlib (RFC 1950) and deflate (RFC 1951) for reading and writing git objects, with Adler-32
and CRC-32. It replaces the zlib that `gix` links. Std only, no `unsafe`, no recursion.

## Done

- **Decoding**: stored, fixed and dynamic blocks, into a buffer that the caller gives. It
  accepts and refuses the same streams as zlib and as the reference decoder of Rattle's
  verified zlib (`examples/zlib/format/src/deflate.rt`, whose header lists the differences
  from the RFC): at most 286 literal/length and 30 distance symbols, a complete code
  length code, a literal/length code that is complete or one word of one bit and gives
  the end of the block a word, and a distance code that is complete, one word of one bit,
  or empty.
- **The zlib frame**: CM, CINFO, FCHECK, no preset dictionary, and the Adler-32 trailer.
- **Packs**: `decompress_prefix` and `inflate` stop at the end of the stream and give the
  count of bytes read. Bytes after the stream are never looked at.
- **Limits**: output never passes the caller's buffer or limit. The decoder's own state
  is on the stack (about 4 KiB), and `decompress_prefix_to_vec` allocates at most
  `min(limit, max(64 KiB, 4 × the real data))` at once.
- **Compression**: level 0 writes stored blocks. Levels 1 to 10 write one fixed-codes
  block from a greedy search along hash chains (4, 16, 64 or 256 tries by level), and fall
  back to stored blocks when that is no shorter. Each match is compared with the data
  before it is written.
- **Checksums**: `adler32`, `crc32`, and `_update` forms to continue one.

## Not done

- No dynamic codes when compressing, and no lazy matching. On 600 objects of this
  repository (15.2 MB) level 6 gave 8.20 MB where zlib gives 7.65 MB.
- No streaming: input and output are whole slices. A loose object's header can't be read
  without decoding the object (a small buffer gives `TooSmall`, and promises nothing
  about the bytes written so far).
- No preset dictionaries, no gzip frame.
- Inputs of 4 GiB or more are compressed as stored blocks only.
- `Error` has two cases, as the verified zlib's has. A stream that is cut short and one
  with a wrong checksum are both `Invalid`.
- Speed is unmeasured beyond one figure: about 200 MB/s of output on this repository's
  pack, with one symbol per table lookup.

## Public API

```rust
pub enum Error { Invalid, TooSmall }

// The verified zlib's interface (crates `zip` and `codec`): same names and signatures.
pub fn compress_bound(len: usize) -> usize;
pub fn compress(data: &[u8], level: u8, out: &mut [u8]) -> usize;
pub fn decompress(stream: &[u8], out: &mut [u8]) -> Result<usize, Error>;       // one whole stream
pub fn deflate_bound(len: usize) -> usize;
pub fn deflate(data: &[u8], level: u8, out: &mut [u8]) -> usize;
pub fn inflate(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error>;  // (written, read)

// On top of those, for git.
pub fn decompress_prefix(input: &[u8], out: &mut [u8]) -> Result<(usize, usize), Error>; // (written, read)
pub fn decompress_prefix_to_vec(input: &[u8], limit: usize) -> Result<(Vec<u8>, usize), Error>;
pub fn decompress_to_vec(stream: &[u8], limit: usize) -> Result<Vec<u8>, Error>;
pub fn compress_to_vec(data: &[u8], level: u8) -> Vec<u8>;

pub fn adler32(data: &[u8]) -> u32;
pub fn adler32_update(adler: u32, data: &[u8]) -> u32;   // starts from 1
pub fn crc32(data: &[u8]) -> u32;
pub fn crc32_update(crc: u32, data: &[u8]) -> u32;       // starts from 0
```

For a pack entry, pass the size from the entry's header as `limit` to
`decompress_prefix_to_vec`, check that the data has that length, and advance by the
count read. For a loose object, `decompress_to_vec` with the largest object you accept.

`TooSmall` may also be the answer for an invalid stream whose data doesn't fit, as in
the verified contract. `Invalid` is only ever said of a stream that is invalid.

## Swapping in the verified zlib

`/Users/dancarroll/Documents/github/rattle/rattle/examples/zlib` proves `compress` and
`decompress` (crate `zip`) and `deflate` and `inflate` (crate `codec`, chosen by
`--define=variant=`) against a reference decoder. To use it:

1. Depend on `@rattle//examples/zlib/zip` and its `codec` in `BUILD.bazel`.
2. In `lib.rs`, replace `mod bits; mod code; mod deflate; mod inflate; mod tables;` and
   the bodies of `compress`, `decompress` and `compress_bound` by
   `pub use zip::{Error, compress, compress_bound, decompress};` and
   `pub use codec::{deflate, inflate};`. Keep `deflate_bound` (it is `Claims.deflate_bound`).
3. Keep `decompress_prefix`, the three `_to_vec` functions, `is_header`, and the
   checksums. `decompress_prefix` is the body of `zip`'s `decompress` with the count of
   bytes read returned in place of the comparison of lengths, so its contract follows from
   `Inflates` and the reference's `twin.stream`. `crc32` has no counterpart there.

Three differences to carry over:

- The verified `compress` and `deflate` have `requires` that `out` has the bound's room.
  Here they return 0 instead. `compress_to_vec` always gives that room, so it is the only
  caller that needs the proof.
- The verified `compress_bound` requires `2 * len < 2^64`. Here it saturates.
- `Error` there derives only `Clone, Copy, Debug`. The tests here compare errors with
  `==`, so they need `matches!` or an `Eq` impl after the swap.

The tests of decoding hold for any correct zlib, so they should pass unchanged. Those of
`compression_gains` that compare with zlib byte for byte hold for stored and empty
streams only.

## Std APIs that Rattle lacks or changes, and what is used instead

- `Result::as_deref` gives `Result<U, &E>` in Rattle's `core`, not `Result<&U, &E>`. Not
  used, in tests either.
- `slice::fill` is not used, though it exists (`library/core/src/slice/edit.rt:64`;
  corrected 2026-12-19). Arrays start from `[v; N]` and are written in loops.
- `include_bytes!` and starting a process don't exist, so the test streams are byte
  literals in `src/vectors.rs`, written ahead of time by `python3`'s zlib 1.2.12.
- The CRC-32 table is a literal, since evaluating a `const fn` loop at compile time was
  not checked. A test rebuilds it from the polynomial.
- Avoided: `usize::div_ceil`, `RangeInclusive::contains`, `u32::reverse_bits` on a
  `usize`. All three exist (`library/core/src/num/unsigned/dividing.rt:65`,
  `core/src/lang/rust/ranges.rt:18` for the dialect, `core/src/num/direct.rt:130`;
  checked 2026-12-19).
- Used, and found by grep in `library/`: `copy_from_slice`, `copy_within`,
  `split_at`/`split_at_mut`, `slice::get` with a range, `extend_from_slice`, `truncate`,
  `to_vec`, `vec![0; n]`, `to_be_bytes`, `wrapping_mul`, `saturating_add`/`_mul`/`_sub`,
  `min`, let-else.

## Tests

30 tests in `src/tests.rs`. Decoding is tested only against streams that zlib wrote, or
that were written by hand bit by bit and then given to zlib, whose verdict is in each
vector's comment (`src/vectors.rs`, 45 streams). They cover empty input, each block
type, several blocks with flushes, words longer than the fast table, matches that reach
into themselves, distances of 32740 and exactly 32768, every prefix of nine streams,
wrong checksums and headers, 15 invalid headers of dynamic blocks, three odd codes that
zlib accepts, distances before the data, limits, bytes after a stream with the count
read, round trips at every level, and 5400 damaged or random inputs.

Checked once by hand and not kept, since a test can't read the repository or run zlib:
all 102 loose objects and all 778 entries of this repository's pack decoded to what zlib
gives; walking the pack by the counts read ended exactly at its trailer, and the offsets
and `crc32` of each entry equalled those in the `.idx`; zlib decoded this crate's output
for 600 objects at levels 0, 1, 6 and 9.

## Properties to prove first

1. **`inflate` is total**: no panic, and it ends. Every index is below a length that
   was just compared, and each block takes at least 3 bits of a finite input. This is
   what a server that reads hostile packs needs before anything else.
2. **`inflate`'s bounds**: on `Ok((n, m))`, `n <= out.len()` and `m <= input.len()`, and
   `out[n..]` aside, the answer depends only on `input[..m]`. The pack reader's walk
   rests on the second part.
3. **`Code::symbol` agrees with the reference**: for lengths whose shape isn't `Over`,
   the fast table and `walk` find the symbol and length that
   `format/src/huffman.rt`'s `Code::symbol` finds. With `copy_back` equal to the
   reference's, this gives `Inflates`, the verified contract.
4. **`deflate` round trips**: `Deflated data out result`. The shape of the proof is that
   `emit` only writes a match after `is_match` compared it, so `Chains` needs no
   contract at all, and `Sink` either holds the bits put so far or is `full`.
5. **`adler32_update` doesn't overflow** and equals the sum's definition: the stride of
   5552 is the fact to prove.

## If it grows

It is about 770 lines of code without tests. The clean split is `deflate.rs` (211 lines)
into its own crate, since readers don't need it, and then `checksum.rs`.
