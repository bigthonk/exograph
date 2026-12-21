# exo_pack_rt

Native Rattle port of `rattle/rust/crates/exo_pack` (issue #10). It indexes a pack
the way `git index-pack` does: it checks the trailing SHA-1, inflates every entry,
resolves offset and ref deltas, names every object, and writes a version 2 index.
The Bazel target and crate name are `exo_pack_rt`.

The crate depends on `//rust/crates/exo_hash` and `//rust/crates/exo_inflate`.
Differential tests link `//rust/crates/exo_pack` through `test_deps`. Issue #10
requires a dependency on `//rust/crates/<dep>`, not on another stream's rt crate,
so this crate does not depend on `//rt/crates/exo_hash` or `//rt/crates/exo_inflate`.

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
- `Indexed::name` returns 45 bytes. `Oid::as_bytes` returns 20 bytes.
- `idx::write` returns at least `specs.idx_min_len` of the entry count. `idx::decode`
  refuses an index shorter than `specs.idx_min_len 0`.
- `idx::write_tables` and `idx::decode_tables` are `#[total]`. They write and read
  the index tables without the trailing SHA-1. `write_tables` returns at least
  `specs.idx_tables_len` of the entry count, and its last 20 bytes are the pack
  checksum. A successful `be32` agrees with `specs.be32_at`. `decode_tables`
  refuses tables shorter than `specs.idx_tables_len 0`.
- Binary search in `find`, `entry_at`, `range_of_usize` and `range_of_oid` stays
  inside the slice it searches.

## Open goals

- Index encode/decode round trip as a contract. `idx::write` appends SHA-1 and
  `idx::decode` checks it, both through `//rust/crates/exo_hash`. That crate's root
  is a `.rs` file, so those functions are unconfined and cannot be `#[total]`.
  Search: `grep -n ensures rattle/rust/crates/exo_hash/src/*.rs` finds no contract
  that a digest equals the SHA-1 of its input. The tables do not call SHA-1:
  `write_tables` and `decode_tables` are total, and `write_tables` is proved to
  end with the pack checksum. A contract that
  `decode_tables(write_tables(entries, checksum))` recovers the ids, offsets, CRCs
  and pack checksum is still open. Closing it needs a layout spec of the fan-out,
  the id table, the CRC table, the offset table and the 64-bit offset table, and
  loop invariants that the writer emits that layout and the reader recovers it.
  The round trip also needs fewer than 2^31 large offsets, because the slot is
  stored as `large.len() as u32`.
  The unit tests call `idx_round_trip` on the git packs and on a table with 64-bit
  offsets, and they also decode `write_tables` with `decode_tables`. The
  differential tests compare the index bytes with the twin and read them with
  `exo_git::Index::parse`. The index does not store the object kind, so a decoded
  entry is reported as a blob.
- `index_pack`, `concatenate` and the index reader are unconfined for the same
  reason: they call SHA-1, CRC-32 or zlib inflate. Their contracts state the bounds
  that do not depend on those callees. The twin's unit tests and the differential
  tests check the bytes.
- Functional agreement with git's pack and index formats, beyond the bounds above.
  The two git packs, the hostile cases, and the differential tests check the bytes.

## Library gaps

- Contracts cannot call Rattle functions, so the header, length and delta-size checks
  live in `specs/Lib.antt`.
- `//rust/crates/exo_pack` exports no contracts. Search:
  `grep -n ensures rattle/rust/crates/exo_pack/src/*.rs` finds none.
- The fan-out writer counts first bytes, as the twin does, so the table does not
  depend on the order of the entries. The git indexes in the unit tests match the
  bytes it writes.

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

- Library sources: 1582 lines (`lib`, `parse`, `idx`).
- Tests and vectors: 1188 lines (`tests`, `differential`, `fixtures`, `vectors`).
- Specs: 107 lines. Proofs: 890 lines (`Invariants`, `Invariants/ForTests`, `Leb`,
  `Fan`, `Lib`).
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
