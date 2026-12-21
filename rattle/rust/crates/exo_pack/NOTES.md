# exo_pack

Indexes a pack that a server sent, as `git index-pack` does, for the in-process git
transport (issue #7). The Rust reference runs system git (`git clone`, `git fetch`), so
the reference behaviour is git's own: the same objects named, the same `.idx` bytes.

## Done

- `index_pack(pack, limits)`: checks the `PACK` header (version 2 or 3), the object
  count against the pack's size and `Limits::max_objects`, and the trailing SHA-1 before
  anything else. Pass 1 inflates every entry (`exo_inflate`, the entry's end found from
  the stream), records its CRC-32 and offset, and names whole objects. Pass 2 resolves
  deltas: for each whole object, an explicit stack (no recursion) of the objects made
  from it, by offset (`ofs-delta`) or by name (`ref-delta`). Bases must be in the pack: a thin pack, a delta loop or a delta whose base never
  appears is refused (`Corrupt`), as is an object named twice.
- `Limits` (`DEFAULT`: 1 GiB an object, a chain 4096 deltas deep, 1 GiB held for one
  chain, 50 million objects): every size read from the pack (entry headers, delta
  headers, copy and insert commands) is checked before it is used, with checked
  arithmetic; a delta must produce exactly its stated size from exactly its base's.
- `Indexed`: the entries sorted by name, the pack's checksum, `find`, `name()`
  (`pack-<checksum>`) and `idx_bytes()`: version 2 (fanout, names, CRC-32s, 31-bit
  offsets and the 64-bit table above 2^31, the pack checksum, the index's SHA-1).
- `concatenate(packs)` joins packs' entries under one new header and checksum (each
  pack's own checked first; offset deltas stay within their pack's entries), and
  `index_merged_pack` indexes the result allowing an object more than once: each copy
  keeps its entry, next to each other, as git's index-pack writes them when not strict
  (git checks that an index counts every object of its pack). `exo_fetch` merges small
  packs with them.
- 7 tests (`cargo test -p exo_pack`):
  - Two packs git made of the same history (`gen/vectors.sh`, git 2.43.0), one with
    offset deltas and one with ref deltas, 25 objects and 7 deltas each: every object
    is named as git names it, and `idx_bytes()` equals git's `.idx` byte for byte.
  - Every cut of a git pack is refused; every byte changed (with the checksum made to
    match again) never panics; a change without a matching checksum is refused.
  - Packs built in the test: deltas in any order and depth, each bound at its edge,
    each kind of broken pack, and offsets past 2^31 in the 64-bit table.
  - The two git packs joined: refused as a fetched pack (the same objects twice),
    indexed copy by copy as a merged one; cut or changed packs are not joined.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No thin packs (the client never asks for them), no SHA-256, no `.rev` or bitmap
  files, no pack version 1.
- The whole pack is held in memory (bounded by the caller's `max_pack_bytes`); a
  streaming indexer would need a seekable pack file.
