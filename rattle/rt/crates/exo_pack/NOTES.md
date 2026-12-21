# exo_pack_rt

Native Rattle port of `rattle/rust/crates/exo_pack` (issue #10). It indexes a pack
the way `git index-pack` does: it checks the trailing SHA-1, inflates every entry,
resolves offset and ref deltas, names every object, and writes a version 2 index.
The Bazel target and crate name are `exo_pack_rt`.

The crate depends on `//rt/crates/exo_hash:exo_hash_rt` for SHA-1 and on
`//rust/crates/exo_inflate` for CRC-32 and zlib. Differential tests link
`//rust/crates/exo_pack` through `test_deps`, and they still link
`//rust/crates/exo_hash` for the twin's SHA-1. Inflate stays on the Rust crate
because this stream does not port it.

## Done

- Same public surface as the Rust twin: `Limits`, `Entry`, `Indexed`, `PackError`,
  `index_pack`, `index_merged_pack`, `concatenate`, `IDX_SIGNATURE`, plus the pack
  parsers `parse_pack_header`, `parse_entry_header`, `delta_sizes` and `apply_delta`.
- `Oid` and `Kind` are native. The twin takes them from `exo_git`.
- Unit tests from the twin run as `#[test]` functions, including the two packs git
  wrote and the indexes `git index-pack` wrote for them.
- `differential` compares this crate with `//rust/crates/exo_pack` on those git packs,
  on every prefix of the offset-delta pack, on byte changes with and without a
  rewritten checksum, on the synthetic packs from the unit tests, on concatenation,
  and on the object-count, object-size, delta-depth and chain-byte bounds. Success
  compares ids, offsets, CRCs, kinds, the pack checksum, the index bytes and the pack
  name. Failure compares the error variant, because the twin wraps `exo_git` messages
  and this crate does not.
- `differential` also compares `idx_bytes` with the twin, including offsets at
  `0x7fff_ffff`, `0x8000_0000` and `0x1_2345_6789`, and including an entry list that
  is not sorted. `exo_git::Index::parse` reads those indexes back. The four exported
  parsers are compared with `exo_git` on cuts, a bad signature, version 3 and 4,
  size LEBs at the 64-bit edge, a copy whose size field is 0, a copy at the edge of
  the base, and an insert that runs past the delta. `test_deps` includes
  `//rust/crates/exo_git` for those checks.
- The fan-out writer counts each first byte, then writes the running totals. The
  table matches the twin for any order of entries, and the two loops are linear in
  the entry count plus 256.
- `idx::recover_tables` writes the tables and reads them back. The unit test with
  64-bit offsets calls it and checks the recovered ids, offsets, CRCs and checksum.

## Proved

`bazel build //rt/crates/exo_pack:exo_pack_rt` proves the following. No goal is closed
with `proved = False`.

- Pack-header parsing, entry-header parsing, delta-size parsing and delta application
  are `#[total]`: they end and do not panic on any input. A short pack header is
  refused. A successful pack header means `specs.pack_header_ok` holds, and it
  returns the object count named by `specs.pack_count`. A successful entry header or
  delta header consumes between 1 byte and the length of the input.
- A successful `delta_varint` agrees with `specs.delta_leb`: the value and the new
  position are the spec's. A successful `delta_sizes` agrees with `specs.delta_header`.
- `apply_delta` stays in bounds: a successful result has length at most `max_result`.
  Every copy lies inside the base, and every insert lies inside the delta. On success
  the result length is the size the delta declares, and the base length is the base
  size the delta declares: `specs.delta_result delta.now ≡ Some (length out)` and
  `specs.delta_base delta.now ≡ Some (length base.now)`.
- `index_pack` and `index_merged_pack` return at most `limits.max_objects` entries.
  `read_entries` returns at most that many raw entries, and only for a pack of at
  least 32 bytes.
- `Indexed::name` returns 45 bytes. `Oid::as_bytes` returns 20 bytes, and the bytes
  are the id. `Oid::from_sha1` stores the 20 bytes it is given.
- `idx::write` returns at least `specs.idx_min_len` of the entry count. `idx::decode`
  refuses an index shorter than `specs.idx_min_len 0`.
- `idx::write_tables` and `idx::decode_tables` are `#[total]`. They write and read
  the index tables without the trailing SHA-1. `write_tables` returns at least
  `specs.idx_tables_len` of the entry count, its last 20 bytes are the pack
  checksum, and its bytes are `specs.idx_tables`. A successful `be32` agrees with
  `specs.be32_at`, and a miss agrees that the word is absent. The same holds for
  `be64` and `specs.dword_at`. `decode_tables` refuses tables shorter than
  `specs.idx_tables_len 0`. A successful decode agrees with `specs.idx_decode_tables`
  and reports every entry as a blob. If the spec recovers rows, decode does not
  return an error.
- Index table encode/decode round trip. When every id is 20 bytes, every id byte is
  below 256, every CRC-32 fits in 32 bits, every offset fits in 64 bits, the entry
  count is at most `2^32 - 1`, there are fewer than `2^31` large offsets, and the
  pack checksum is 20 bytes, `specs.idx_decode_tables (specs.idx_tables entries checksum)`
  is `Some` of those rows and that checksum. `idx::recover_tables` then returns `Ok`,
  and the recovered rows, checksum and blob kinds match. The large-offset bound is
  required because the writer stores a slot as `large.len() as u32`.
- `idx::write` and `idx::decode` are `#[total]`. `write` returns at least
  `specs.idx_min_len` of the entry count. Its body appends `exo_hash_rt::sha1`,
  and `decode` checks that digest with `Sha1::new`, `update` and `finalize`.
- Binary search in `find`, `entry_at`, `range_of_usize` and `range_of_oid` stays
  inside the slice it searches.

## Open goals

- The bytes `idx::write` returns are not yet stated as the tables followed by
  `specs.sha1` of those tables. `write` ensures only the minimum length.
- Full index round trip through SHA-1 as a contract. `idx::round_trip` writes the
  tables, appends `sha1` of those bytes, and `idx::decode` checks that digest before
  it reads the tables. The table round trip above is proved. A contract that
  `decode (write entries checksum)` recovers the same ids, offsets, CRCs and pack
  checksum is still open: it needs the SHA-1 append and the digest comparison, and
  the comparison loop in `round_trip`, stated against `specs.sha1`. The unit tests
  call `idx_round_trip` on the git packs and on a table with 64-bit offsets.
- `index_pack` and `concatenate` stay unconfined because they call CRC-32 or zlib
  inflate from `//rust/crates/exo_inflate`. Their contracts state the bounds that do
  not depend on those callees. The twin's unit tests and the differential tests check
  the bytes.
- Functional agreement with git's pack and index formats, beyond the bounds above.
  The two git packs, the hostile cases, and the differential tests check the bytes.

## Library gaps

- Contracts cannot call Rattle functions, so the header, length, delta-size and
  index-layout checks live in `specs/Lib.antt` and `specs/Idx.antt`.
- `//rust/crates/exo_pack` exports no contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_pack/src/*.rs` finds none.
- The fan-out writer counts first bytes, as the twin does, so the table does not
  depend on the order of the entries. The git indexes in the unit tests match the
  bytes it writes.
- A contract cannot unfold a spec that `specs/Lib.antt` re-exports with
  `pub from Idx use *`. Proofs import those names from
  `Rattle.exo_pack_rt.specs.Idx`.

## Differences from the twin that the tests still match

- Error text can differ. The differential tests compare error variants.
- `parsers_refuse_short_and_hostile_headers` is new. It checks short pack headers,
  a version this build does not read, a short entry header, and a delta that copies
  its whole base. The copy omits the offset bytes, because offset 0 is encoded that
  way, and it writes the size explicitly, because a size of 0 means 65536.
- An offset-delta distance of `u64::MAX` followed by another continuation byte is
  refused as corrupt. The twin adds 1 to that distance and overflows. The test
  `parsers_refuse_short_and_hostile_headers` pins the refusal. The differential
  parser check leaves this header out, because the twin aborts on it.
- The index writer stores a 64-bit offset's slot as `large.len() as u32`, the same
  cast as the twin. A table with 2^31 or more large offsets would reuse a slot.
  The round trip needs fewer large offsets than that. `idx_refuses_short_and_hostile_indexes`
  checks a cut index, a bad magic, version 3, a decreasing fan-out, a length that
  does not match the tables, a bad checksum, a slot past the 64-bit table, and a
  64-bit table whose length is not a multiple of 8. The differential index check
  compares the header, fan-out and length refusals with `exo_git::Index::parse`.
  That parser does not check the index SHA-1.

## Size

- Library sources: 1633 lines (`lib`, `parse`, `idx`).
- Tests and vectors: 1196 lines (`tests`, `differential`, `fixtures`, `vectors`).
- Specs: 364 lines (`Lib`, `Idx`).
- Proofs: 5452 lines (`Invariants`, `Invariants/ForTests`, `Leb`, `Fan`, `Idx`,
  `Write`, `Read`, `Round`, `Recover`, `Lib`).
- The library is past the thousand-line guide. A later split can put the pack and
  delta parsers in one crate and the index encoder and decoder in another, and
  leave `index_pack` and `concatenate` here.

## Build labels

Issue #10 names the Bazel target and the crate `exo_pack_rt`, so the twin's crate
name `exo_pack` stays free for `test_deps`. From `rattle/`:

```
bazel build //rt/crates/exo_pack:exo_pack_rt
bazel test //rt/crates/exo_pack:exo_pack_rt_test
```
