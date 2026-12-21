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

The proved build exits 0, with no `proved = False` and no open goal. A false lemma
planted in `proofs/Prefix.antt`, and a false `ensures` planted on
`decompress_prefix_to_vec`, each made the build fail, so the build checks these proofs.

### Functional agreement with RFC 1951 and RFC 1950

- `specs/Deflate.antt` is a functional spec of RFC 1951 decoding: a parser `inflate`
  from bytes to the decoded data and the bytes left after the stream. Stored, fixed
  and dynamic blocks, the code-length code, its runs 16, 17 and 18, and the length and
  distance tables (3.2.5) are all covered. `specs/Zlib.antt` wraps it as RFC 1950 (`stream`
  and `decode`): CMF/FLG check, deflate data, big-endian Adler-32 trailer. Both are
  adapted from Rattle's `examples/zlib/format/specs`.
- `inflate` has `ensures twin { Inflates input.now out.new result }`
  (`specs/Claims.antt`):
  - `Ok (w, r)` means the spec gives exactly `take w out` and leaves `drop r input`.
  - `Invalid` means the spec rejects the input.
  - `TooSmall` means: if the spec accepts the input, its data is longer than `out`. The
    relation is an implication, so on an input that the spec rejects, `TooSmall` is
    allowed as well as `Invalid`. The decoder says `TooSmall` when the next literal,
    match or stored block does not fit in what is left of `out`. Tests check that, but
    it is not proved.
- The block decoders `stored`, `fixed`, `dynamic`, `block` and `symbols` each have a
  `Gives` contract against their spec parser. `Gives` has the same three cases.
  `header`, `runs`, `run`, `match_length` and `match_distance` give exactly what their
  spec parser gives. `copy_back` equals the spec's `copy_back`.
  In `code.rt`:
  - `Code::new` keeps the lengths. It fails only on more than 288 lengths, a length
    over 15, or a Kraft sum over 1 (`Kraft`, `specs/Codes.antt`). The spec never
    builds such a code.
  - `Code::symbol` gives what the spec `symbol` gives on the unread bits: canonical
    Huffman decoding, RFC 1951 3.2.2, in `specs/Huffman.antt`.
- The zlib wrappers agree with `specs/Zlib.antt`:
  - `decompress_prefix` with `DecodesPrefix` (the bytes written and read against `stream`);
  - `decompress` with `Decodes` (against `decode`, so trailing bytes are `Invalid`);
  - `decompress_prefix_to_vec` with `DecodesPrefixUnder`;
  - `decompress_to_vec` with `DecodesUnder`.

  `trimmed` gives `take len out`.

### What the encoder writes: stored blocks

- `specs/Encoder.antt` states what the encoder writes and the claim it must meet.
  `Deflates content stream` says that `inflate (stream ++ rest) ≡ some (content, rest)`
  for every `rest`, the claim of Rattle's verified zlib. `stored_stream data` is the
  stored blocks (RFC 1951 3.2.4) of the data: 65535 bytes a block, the last one final
  and holding the rest, and one empty final block for empty data. Each block is the
  header byte (BFINAL, BTYPE 00, zeros up to the byte), LEN and NLEN with the low byte
  first, then the bytes.
- `proofs/Stores.antt`, `stored-deflates`: `Bytes data → Deflates data (stored_stream
  data)`. Each block is one turn of the spec's block loop (`stored-step`), and the turns
  add the blocks' bytes in order (`stored-loop`).
- `stored` has `ensures writes { 2 ≤ result → take result out.new ≡ specs.stored_stream
  data.now }`. Its loop invariant says that what it has written, followed by the blocks
  of the data it has not reached, is `stored_stream data` (`proofs/StoredCode.antt`).
  The header bytes are written with one `copy_from_slice` of a 5-byte array, and the
  bytes with another, so both writes are lent slices (`two-lends`).
- `deflate` has `ensures stores`: at level 0 a nonzero result is
  `take result out.new ≡ specs.stored_stream data.now`. When `deflate` stores, at any
  level, the stream decodes to the data by `stored-deflates`.
- A non-final block marked final in the code, and a wrong NLEN in the spec, each made
  the build fail.

### What the encoder writes: the bit sink and the fixed codes' words

- `specs/Encoder.antt`, `sink_bits out at word count`: the bits that the encoder's bit
  sink `Sink` has, the bytes before `at` (`bits`, lowest bit first, RFC 1951 3.1.1), then
  the `count` low bits of `word`.
- `Sink::put` appends `lsb n value` to `sink_bits`, given `value < 2 ^ n` and
  `word < 2 ^ count`. `byte` moves 8 bits from the word to `out` and keeps `sink_bits`.
  Each has `ensures writes`, which holds unless a byte was dropped (`full`); `full` is
  never unset. `finish` returns the length only if no byte was dropped, and then the bits
  of those bytes are `sink_bits` followed by zeros up to the byte.
- `literal_or_length` writes `specs.word fixed_lengths symbol`, the symbol's word in the
  fixed literal/length code of 3.2.6, for each symbol below 288.
  `proofs/FixedWords.antt` works out that code from the spec's canonical codes (3.2.2):
  `fixed-literal`, `fixed-high`, `fixed-end` and `fixed-top` give the word for each
  range of the table in 3.2.6, and `fixed-distance` gives each distance symbol's 5 bits
  (used for the distance that `emit` writes, below).
  `run-word` gives consecutive codes to a run of words of one length.
- `length_symbol` and `distance_symbol` give a symbol whose base is at most the length
  or distance, with the rest below `2 ^ extra`, so the extra bits that `emit` writes
  hold it (3.2.5).
- The proofs of the goals are in `proofs/SinkCode.antt`.
- A literal code of `0x31 + symbol` for `0x30 + symbol`, `>=` for `>` in
  `length_symbol`'s search, and `>>= 7` for `>>= 8` in `byte` each made the build fail.

### The fixed block decodes to the data

- `specs/Encoder.antt`, `FixedTurn before after written`: whatever bits follow
  `written`, one turn of the spec's symbol loop in the fixed codes (`next_symbol`,
  3.2.5) takes the bytes decoded so far from `before` to `after`.
- `emit` has `ensures decodes`: unless a byte was dropped, it appends to `sink_bits` some
  `written`, at least 1 bit, with `FixedTurn (take at data) (take (at + result) data)
  written`. A literal's word adds that byte (`literal-turn`). A match's length symbol,
  extra bits, distance symbol and extra bits read back as its length and distance, and
  the spec's `copy_back` then gives the next bytes of the data (`match-turn`,
  `copy-run`), because `is_match` has `ensures repeats`: each of those bytes equals the
  one `distance` back, and `distance ≤ at`. These are in `proofs/Turns.antt`, and the
  goal is answered in `proofs/EmitCode.antt`.
- `fixed`'s loop invariant says that, unless a byte was dropped, the sink has the block's
  header bits and then a `body` that runs the symbol loop from no bytes to
  `take at data`, with no more turns than bits (`Runs`, `runs-start`, `runs-step`). After
  the loop `at` is the data's length; then come the end-of-block word (symbol 256,
  `end-turn`) and the zeros up to the byte. `fixed-deflates` reads that as one final
  block of type 01 that decodes to the data, and `fixed` has `ensures decodes`:
  `Some n → specs.Deflates data.now (take n out.new)` (`proofs/FixedCode.antt`).
- `deflate` has `ensures decodes { 2 ≤ result → specs.Deflates data.now (take result
  out.new) }` at every level: either the fixed block, which `fixed` wrote at the front of
  `out[..stored_len - 1]`, or stored blocks.
- `is_match` checking a match from its second byte, the distance symbol written without
  `reversed`, and the block ended with symbol 257 each made the build fail.

### Prefix independence

- `proofs/Prefix.antt`, `inflate-prefix`:
  `inflate input ≡ some (x, rest) → inflate (input ++ more) ≡ some (x, rest ++ more)`.
  Each bit-level parser is shown to be stable under appending whole bytes.
- `proofs/Inflate.antt`, `inflate-prefix-independent`: for the function itself, by
  its `Inflates` contract. If `inflate` decodes `input` with `Ok (w, r)`, it decodes
  `input ++ more` into any buffer of at least `w` bytes with the same `w`, the same
  `r`, and the same bytes.

### Fuel

- The decoder has no fuel counter any more. `inflate`'s block loop, `symbols`, `runs`
  and the stored-block copy each terminate by a measure: unread bits, or output room.
  So every stream that the spec accepts, with room for its data, is decoded. No
  stream is cut off by running out of fuel.

### Checksums

- `adler32`, `adler32_update`, `crc32` and `crc32_update` equal the definitions in
  `specs/Checksum.antt`, as functions of the input:
  - Adler-32 as RFC 1950 2.2 / 9 defines it: two sums mod 65521, s1 from 1;
  - CRC-32 as ISO 3309 / RFC 1952 8 defines it: reflected polynomial 0xEDB88320, initial
    and final XOR with 0xFFFFFFFF, bit by bit.

  The update forms continue from a previous value. The table-driven `crc32` is proved
  equal to the bitwise definition.

### Safety and bounds

- Memory safety and totality of the library. The unit tests are proved to terminate
  and to stay in bounds. Each one is `panics_only_if { ⊤ }`, because `assert` may
  panic.
- `inflate`, `decompress`, `decompress_prefix`, `decompress_prefix_to_vec` and
  `decompress_to_vec` stay inside the buffers they are given: a successful result's
  written length is at most the output length, and a prefix read is at most the input
  length. `decompress_to_vec` and `decompress_prefix_to_vec` also stay within `limit`.
- `deflate` and `compress` return 0 or a length that fits in `out` and is at most
  `deflate_bound` / `compress_bound` of the input. A nonzero result is at least 2 bytes
  (`deflate`) or 8 bytes (`compress`).
- Given the room they ask for, they never return 0 (`fits`): an `out` of at least
  `specs.deflate_bound` / `specs.compress_bound` bytes gives a result of at least 2 / 8.
  With less room they return 0 (`short`), so, whenever the spec bound fits in a
  `usize`, the room condition is an "if and only if". Without `fits`, a function that
  always returned 0 would meet every clause. `deflate`'s `decodes` says that its bytes
  decode to the data; a `compress` that returned 8 without writing anything would
  still meet its clauses (see Open goals). The proof of `fits` is `stored`'s: its loop
  invariant says that every block before the last holds 65535 bytes
  (`from % 65535 ≡ 0`) and that `to ≡ from + 5 (from / 65535)`, so the room check never
  fails when `out` has `n + 5 (n / 65535 + 1)` bytes. `compress_to_vec`
  gets the same (`nonempty`: at least 8 bytes) whenever `specs.compress_bound` fits in
  a `usize`, which holds for any real slice.
- `deflate_bound` is at least 5 and at most the spec bound, and equal to it when the spec
  bound fits in a `usize` (`exact`). `compress_bound` is at least 8 and at most the spec
  bound, and likewise `exact`.
- `is_header` is the RFC 1950 header check named in `specs.is_header`.

### Where the spec departs from the RFC text

The spec follows zlib, the Rust twin, and Rattle's `examples/zlib` spec. Where those differ
from a literal reading of the RFCs:

- HDIST is at most 29 (30 distance codes), as in zlib and the twin. RFC 1951 3.2.7 allows
  up to 32 codes, of which codes 30 and 31 never occur in data.
- Length code 284 with extra bits 31 decodes to length 258, as in zlib. RFC 1951 3.2.5
  lists 284 as lengths 227 to 257.
- Like zlib's `inftrees.c`, a literal/length or distance code may be incomplete only
  when it is one code of length 1. A distance code may also be empty. The
  code-length code must be complete. RFC 1951 does not state a rule for incomplete
  codes. Over-subscribed codes are always rejected.
- A zlib header with FDICT set is rejected. RFC 1950 allows a preset dictionary. Git
  never uses one, and neither does the twin.

## Open goals

- The encoder: `deflate`, `compress` and `compress_to_vec` are proved total and within
  their bounds. `deflate` and `compress` are proved to return a nonzero length exactly
  when given the room (when the spec bound fits in a `usize`), and `compress_to_vec` a
  vector of at least 8 bytes. `deflate` is proved to write a deflate stream that
  decodes to the data, at every level (see above). `compress` and `compress_to_vec`
  have no round-trip clause yet: the zlib header and the Adler-32 trailer around that
  stream are not proved. By reading the code, the encoder never writes dynamic blocks.
  The round-trip unit tests check the round trip at levels 0 to 10, and the
  differential tests at levels 0, 1, 3, 6 and 9.
- `inflate` is not proved equal to the verified decoder in `examples/zlib` itself. The
  spec here is adapted from that example's spec, but this crate does not depend on the
  example (see Library gaps).
- The differential tests call the Rust twin. That crate's root is a `.rs` file, so its
  functions are unconfined and not total. Those tests, `check_pair`, `same_compressed`
  and `noise` are `#[partial]`. The library itself stays total.

## Library gaps

- Contracts cannot call Rattle functions, so the numeric bounds live in
  `specs/Bounds.antt`, which `specs/Lib.antt` re-exports.
- `//rust/crates/exo_inflate` exports no contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_inflate/src/*.rs` finds none.
- `examples/zlib` is not a library target that a crate can depend on, so its spec is
  copied and adapted into `specs/` rather than imported.
- The native `List` library has no lemma for the bits of a list with whole bytes after it.
  `proofs/Prefix.antt` proves `bits-append` and `drop-append-le` itself.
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
  extra bits only when the base is at most the value and the count of extra bits at
  most 32. On the inputs the twin accepts, those checks do not change the bytes. The
  guard in `emit` always holds: that the base is at most the value is proved
  (`length_symbol` and `distance_symbol`'s `fits`); that the count is at most 32 is
  read off the tables, which have at most 13 extra bits. The differential tests
  compare the compressed output.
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
