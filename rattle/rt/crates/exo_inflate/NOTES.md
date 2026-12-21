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

- `specs/Encoder.antt` states what the encoder writes and the claims it must meet
  (`Deflates` here, and `Compresses` for the zlib wrapper, below).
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

### The round trip: the zlib stream decodes to the data

- `specs/Encoder.antt`, `Compresses content zlib`: whatever bytes follow `zlib`, the
  RFC 1950 reader `stream` gives `content` and leaves them, and on its own `zlib`
  decodes to `content` (`decode`, what `decompress` is checked against).
- `flg` has `ensures header`: with CMF `0x78`, each FLG it gives passes
  `specs.is_header` (FCHECK holds, FDICT is clear).
- `compress` has `ensures round_trip { 8 ≤ result → specs.Compresses data.now (take
  result out.new) }`: its bytes are the two header bytes, `deflate`'s stream (`decodes`)
  and the big-endian Adler-32 of the data, which `to_be_bytes` gives (`zlib-stream` and
  the goal in `proofs/CompressCode.antt`). `compress_to_vec` has the same clause on
  the vector it returns.
- `proofs/RoundTrip.antt` states the round trip against the decoders' contracts. On
  bytes that `compress` wrote, `decompress` gives `Ok n` only with `take n out ≡ data`
  (`decompress-ok`), never `Invalid` (`decompress-valid`), and `TooSmall` only when `out`
  is shorter than the data (`decompress-room`). So, given an `out` at least as long as
  the data, it gives `Ok (length data)` with the data at the start of `out`
  (`decompress-round-trip`). The same three cases and the same conclusion are proved
  for `decompress_to_vec` (with `limit` for `out`), for `decompress_prefix` and
  `decompress_prefix_to_vec` with any bytes after the stream (they read exactly the
  stream and leave those bytes), and for `inflate` on what `deflate` wrote
  (`inflate-round-trip`). The room is that of `out`
  as the decoder left it, which `inflate`, `decompress` and `decompress_prefix` ensure
  has the length of the `out` passed in (`same_length`).
- `proofs/CompressCode.antt` states the round trip over the functions' own contracts.
  `compress-then-decompress`: when `compress` gives `n ≥ 8` (any nonzero result, by
  `zero_or_stream`), `decompress` of the
  first `n` bytes it wrote, into an `out` at least as long as the data, gives
  `Ok (length data)` with the data at the start of `out`. `deflate-then-inflate` and
  `compress-then-decompress_prefix`: the same for `inflate` on what `deflate` wrote, and
  for `decompress_prefix`, with any bytes after the stream, which they leave.
  `compress_to_vec-then-decompress_to_vec` and
  `compress_to_vec-then-decompress_prefix_to_vec`: the `_to_vec` decoders on the
  vector, under a `limit` at least the data's length, give the data.
- The round trip is against this crate's spec, which departs from the RFC text in the
  ways listed below. The encoder writes either stored blocks or one fixed-code block
  (`blocks`, next section), so the departures about dynamic blocks do not bear on it,
  and the FDICT one makes the spec stricter. That leaves two, the window and the
  length-258 ones, and `blocks` proves that the encoder keeps to the RFC on both. Like
  the decoder's spec, `blocks` reads the length and distance tables from
  `src/tables.rt` (`specs/Tables.antt`); those values are the tables of RFC 1951 3.2.5.
- FLG `0x9d` for `0x9c` at level 6, CMF `0x79` for `0x78`, the trailer written with
  `to_le_bytes` (with the proof's field renamed to match), and `length_symbol`'s search
  started at symbol 284 each made the build fail. So did a false conclusion (`Ok []`)
  planted in `compress_to_vec-then-decompress_to_vec`.

### What the encoder writes: no dynamic blocks, and matches within the window

- `specs/Encoder.antt` states the shape of what the encoder writes:
  - `Token`: a literal byte, or a match given by its length symbol (257 + l), the
    extra bits, its distance symbol and those extra bits. `token_bits` gives its bits in
    the fixed codes (3.2.6), with Huffman codes most significant bit first and extra
    bits least significant first (3.1.1).
  - `TokenOk`: a literal is below 256. A match has a length symbol below 286 and a
    distance symbol below 30, with extra bits that fit. It never gives length 258 as
    symbol 284 (RFC 1951 3.2.5 gives 284 lengths 227 to 257). Its distance,
    `distance_base d + de`, is at most 32768, the window that CINFO 7 declares. That
    bound is stated outright, though the distance code's range already implies it
    (symbol 29 with 13 extra bits reaches 24577 + 8191 = 32768): with CINFO 7, the
    largest window, a valid distance code cannot leave the window. So the new content of
    `blocks` is the block types (no BTYPE 10 or 11), the symbol and extra-bit ranges,
    and the length-258 rule; the window bound comes with them.
  - `FixedBlock stream`: the bits of `stream` are BFINAL 1 and BTYPE 01, then tokens that
    each meet `TokenOk`, the end-of-block code and zeros up to the byte.
  - `StoredOrFixed content stream`: `stream` is `stored_stream content` (blocks of BTYPE
    00) or a `FixedBlock`, and so never a block of BTYPE 10 or 11.
- `emit`'s `decodes` also gives the token that it wrote, with `TokenOk`. The match's
  distance bound comes from `is_match`'s `window`, and the length-258 rule from
  `length_symbol`'s `last` (`proofs/EmitCode.antt`, with `match-token` in
  `proofs/Tokens.antt`). `fixed`'s loop invariant keeps the list of tokens behind the
  block's body.
- `fixed` has `ensures blocks { Some n → specs.FixedBlock (take n out.new) }`; the
  default tactic proves it from the loop invariant and the `writes` of
  `literal_or_length` and `finish`. `deflate` has `ensures blocks { 2 ≤ result →
  specs.StoredOrFixed data.now (take result out.new) }`.
- `compress` has `ensures blocks`: when it writes a stream, the first byte is CMF 0x78
  (CM 8, CINFO 7: a 32 KiB window), and the bytes between the two header bytes and the
  4-byte trailer are `StoredOrFixed` for the data. `compress_to_vec` has the same
  clause on its vector (`proofs/CompressCode.antt`).
- BTYPE 10 written for 01 (`sink.put(2, 2)`) made the build fail at `fixed`'s `blocks`.
  So did `is_match` accepting a distance of 32769 with its `window` clause dropped,
  which fails `emit`'s token and `distance_symbol`'s `requires`.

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
  always returned 0 would meet every clause. `deflate`'s `decodes` and `compress`'s
  `round_trip` say that their bytes decode to the data. The proof of `fits` is
  `stored`'s: its loop invariant says that every block before the last holds 65535 bytes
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
  lists 284 as lengths 227 to 257. The encoder never writes it (`blocks`: `TokenOk`).
- Like zlib's `inftrees.c`, a literal/length or distance code may be incomplete only
  when it is one code of length 1. A distance code may also be empty. The
  code-length code must be complete. RFC 1951 does not state a rule for incomplete
  codes. Over-subscribed codes are always rejected.
- A zlib header with FDICT set is rejected. RFC 1950 allows a preset dictionary. Git
  never uses one, and neither does the twin.
- A match distance is checked only against the data decoded so far, not against the
  window that CINFO declares. RFC 1950 says a stream must not refer back further than
  that window. `compress` declares CINFO 7 (32 KiB), and its `blocks` proves that no
  match it writes refers back further (`TokenOk`).

## Open goals

- The encoder's bytes are not proved to be the Rust twin's; the differential tests
  check that at levels 0, 1, 3, 6 and 9. Nothing is proved about how well they
  compress. (Its totality, bounds, round trip at every level and block types are
  proved: see Proved. The round-trip unit tests also check the round trip at levels
  0 to 10.)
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
