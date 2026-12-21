# exo_hash_rt

The native Rattle port of `//rust/crates/exo_hash` (issue #10): SHA-256 and SHA-1 with
streaming, lowercase hex, constant-time comparison, and the digests derived from SHA-256
(note checksums, line ids, short hex ids). The public API is the twin's, name for name.

## What is proved

`bazel build //rt/crates/exo_hash:exo_hash_rt` proves every goal. Nothing uses
`proved = False`, and the rule has no `unproved`. Every function is `#[total]`: it never
panics and always returns.

| Function | Contract |
|---|---|
| `sha256::compress`, `sha1::compress` | `state.new ≡ sha256_compress state.old block` (FIPS 180-4 6.2.2 / 6.1.2: schedule, rounds, add) |
| `schedule` (both) | the message schedule of FIPS 180-4 6.2.2 step 1 / 6.1.2 step 1 |
| `Sha256::new`, `Sha1::new` | the initial hash value H(0), no pending bytes, count 0 |
| `update` (both) | `self.new ≡ absorb C self.old data` |
| `update`, clause `streaming` | `absorb C self.new rest ≡ absorb C self.old (data ++ rest)` for every `rest` |
| `finalize` (both) | `result ≡ finish C self`: the padding below fed through the same block loop, then the words big-endian |
| `sha256`, `sha1` | `result ≡ finish C (absorb C init bytes)`, the one-shot as one `update` and a `finalize` |
| `sha256`, `sha1`, clause `fips` | `result ≡ fips C init bytes`: compress each 64-byte block of `pad bytes`, from H(0) (FIPS 180-4 5.1.1, 6.x.2) |
| `Clone` (both) | `is_clone = λ original copy. copy ≡ original`: a clone is the same computation |
| `ct_eq` | `(result ≡ true) ↔ (a ≡ b)` |
| `hex_encode` | `result ≡ hex bytes`; clause `round_trip`: `unhex result ≡ Some bytes` |
| `hex_decode` | `result ≡ unhex text`; clause `round_trip`: `result ≡ Some b → hex b ≡ text` |
| `hex_decode_array::<N>` | `result ≡ unhex_exact N text` (`unhex` when the text has exactly `2N` digits) |
| `hex_val`, `is_lower_hex` | `val c`, `is_lower_hex s` |
| `sha256_hex`, `sha1_hex` | `hex (sha256 bytes)`; length 64 (40 for SHA-1); every character ASCII (`Ascii`) |
| `sha256_hex_prefix` | `take digits (hex (sha256 bytes))`; `digits ≤ 64 → length result ≡ digits`; `truncate` is proved not to panic, since the text is ASCII |
| `note_checksum`, `checksum_to_string` | `"sha256:" ++ hex sha` |
| `parse_checksum` | `"sha256:"` then `unhex_exact 32`, else `None` |
| `line_id` | `length result ≡ 12` |

The theorems behind the issue's list:

- **Streaming equals one-shot.** The `streaming` clause of `update`, with `sha256 msg`
  defined as `finish (absorb init msg)` and proved equal to the `fips` form. Any split
  of a message into `update`s gives the same state as one `update`, so the same digest.
- **Exact padding.** `specs/Stream.antt` `pad msg = msg ++ (0x80 ∷ replicate (zeros (length msg % 64)) 0) ++ big_endian 8 (8 · length msg mod 2^64)`,
  with `zeros f = 55 - f` if `f < 56`, else `119 - f`: the least number of zero bytes
  that makes the length a multiple of 64. `proofs/Fips.antt` `pad-whole-blocks` proves
  `length (pad msg) % 64 ≡ 0`. `stream-is-fips` proves that the streaming state machine
  (`finalize` pushes `0x80`, `zeros` zero bytes and the length through `push_byte`)
  computes exactly `fips`, the FIPS block loop over `pad msg`.
- **Hex round trip, both directions.** `proofs/Hex.antt` `unhex-hex`: decoding the hex of
  bytes gives the bytes. `hex-unhex`: whatever decodes encodes back to the same text,
  so the decoder accepts only canonical lowercase text. Both are also on the contracts
  of `hex_encode` and `hex_decode` (`round_trip` clauses).
- **`ct_eq a b == (a == b)`**, as its contract.

The FIPS 180-4 test vectors (empty, `abc`, 448 and 896 bits, a million `a`) and the
padding-boundary tests pin the compression spec itself to the standard. The proofs show
the code equals the spec, and the vectors show the spec is SHA.

## Open goals

None.

## Not specified

These are total, but no contract says more than the table above:

- `line_body` has no `ensures`. Its contract would restate `trim_start`, `strip_prefix`
  and `trim_end` (`specs.pattern.TrimsStart`, `TrimsEnd`), all of which have library
  contracts. The differential test checks it against the twin on ASCII and Unicode
  whitespace.
- `line_id` promises only its length. Its value is `sha256_hex_prefix` of `line_body`.
- `Default` takes the trait's (empty) contract. It is `new`.
- Constant time is not a property Rattle can state. `ct_eq` keeps the twin's shape: no
  early exit, `black_box` on each byte difference and on the result.

## How the specs are built

- `specs/Stream.antt` holds what both hashes share, as functions of a compression function
  `C`: `push` (one byte into the block, compressing a full one), `feed`, `absorb`
  (`update`), the padding and `finish` (`finalize`), and `pad`, `blocks` and `fips`
  (the standard's view: pad, split into blocks, compress each).
- `specs/Sha256.antt` and `specs/Sha1.antt` are FIPS 180-4 sections 4.1 and 6 (and
  SHA-1's K, 4.2.1): the functions, the schedule, the rounds and the compression, over
  `ℕ` words.
- `specs/Constants.antt` holds the constants as FIPS 180-4 writes them: SHA-256's round
  constants K (section 4.2.2) and H(0) (5.3.3), and SHA-1's H(0) (5.3.1). The specs use
  these, not the code's arrays. `specs/Code.antt` proves by computation (`refl`) that
  `types.sha256-K`, `types.sha256-INIT` and `types.sha1-INIT` are these lists, so a
  mistyped constant in `src/` fails the build, not only the test vectors. They are in
  `specs/` because this crate's own `proofs/` could not name the constants: the proved
  build refused `from Rattle.exo_hash_rt.types use sha256-K` there. SHA-1's four round
  constants are written in `specs.sha1_k` itself.
- A hasher's model is `(state, buf[..filled], total)`: the chaining words, the message
  bytes of the block being filled, and the byte count modulo 2^64 (`impl Model`). The
  ghost invariant `filled < 64` is on the struct.
- `specs/Hex.antt` has `hex`, `val`, `unhex` (`None` for an odd length or a non-digit),
  `unhex_exact`, `is_lower_hex`, `Ascii`, the checksum text and its parser.

## Library notes

- No gap blocked a proof. Every std call used (`wrapping_add`, `rotate_left/right`,
  `to_be_bytes`, `from_be_bytes`, `String::push`, `push_str`, `truncate`,
  `strip_prefix`, `black_box`, `Vec::push`, `saturating_mul`) has a contract.
- `String::truncate` panics unless the cut is a character boundary (`IsBoundary`). Rather
  than avoiding it, `sha256_hex` promises `Ascii result`, which proves the boundary.
- Indexing gives `get_elem? xs i ≡ some x` and the specs use `get_or`. `proofs/Rounds.antt`
  `got` bridges them; the library's `get_elem?-eq-get_or` needs the bound as well.
- An `unfoldable` spec is seen inside only after importing it from its defining module
  (`Rattle.exo_hash_rt.specs.Sha256`), not from the `specs` re-export.

## Tests

`bazel test //rt/crates/exo_hash:exo_hash_rt_test` runs 47 tests:

- **Ported (39).** The twin's unit tests, in `src/tests/{ct,digest,hex,sha1,sha256}.rt`,
  in the Rust dialect.
- **Differential (8).** `src/tests/differential.rt`, against `//rust/crates/exo_hash`
  (`test_deps`):
  - one-shot hashes on every length from 0 to 200 and long inputs;
  - streaming in every piece size from 1 to 70, with an empty `update` between pieces;
  - hex encode, decode and `is_lower_hex`, with corruptions;
  - `hex_val` on all 256 bytes;
  - array decode for N = 0, 1, 20 and 32, on odd lengths and on a bad digit at either end;
  - `ct_eq`;
  - the digests, prefixes and `parse_checksum`;
  - `line_body` and `line_id` on Unicode-whitespace lines.

  These functions are `#[unconfined]`, because the twin, being a Rust-dialect crate, may
  do IO.

## Size

729 lines of code (`src/*.rt` without the tests), 725 of tests, 335 of specs and 1000 of
proofs. The crate is under the thousand-line guide, so it isn't split. If it grows, SHA-1
(`src/sha1.rt`, `specs/Sha1.antt`) is the clean cut.
