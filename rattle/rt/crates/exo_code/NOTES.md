# exo_code_rt

This is the native Rattle port of `rattle/rust/crates/exo_code` (issue #10). The Bazel
target and the crate are both named `exo_code_rt`.

## Dependencies

| Dependency | Used for | Status |
|---|---|---|
| `//rt/crates/exo_git:exo_git_rt` | `Oid`, tree listings, opening and reading repositories | native, merged |
| `//rt/crates/exo_graph:exo_graph_rt` | fact rows, `BlobMeta`, `Snapshot`, `build` | native, merged |
| `//rt/crates/exo_syntax:exo_syntax_rt` | the route helpers (`derive`), `iface`, `manifest`, `manifest_kind` | native, merged |
| `//rust/crates/exo_syntax` | `extract` | **twin**, until `exo_syntax_rt` has the JavaScript and TypeScript scanners |

`exo_text` is not a direct dependency. `classify` uses the standard library's
`core::str::from_utf8`. `exo_regex` is reached only through `exo_syntax`.

On main as of 2026-12-21 (after PR 207), `exo_syntax_rt` has the route helpers,
`iface`, the manifest readers and `extract` for eight of the eleven languages; the
JavaScript, TypeScript and TSX scanners are in flight (PR 186). So the cross-repository
links, the interface rows and the manifest rows use `exo_syntax_rt` and are total,
while `extract` stays on the twin, which reads all eleven. Once the three scanners
merge, switch `extract` too and drop the twin (see "Open goals").

The differential tests link `//rust/crates/exo_code`, `//rust/crates/exo_git` and
`//rust/crates/exo_graph` through `test_deps`.

## Layout

Every module except the two test modules (`tests.rt`, `differential.rt`, in the
dialect) is plain Rattle. `xlink.rt` (635 lines), the cross-repository join `derive`,
moved to plain Rattle on `exo_syntax_rt`'s route helpers (`grpc_method`,
`normalized_route`, `route_is_specific`, `routes_match`), and is total, as are the
facts it reads (`RepoFacts::from_inputs`, `package_key`, `is_proto_path` and
`segments` in `xedge.rt`).

Audit of `src/` without `tests.rt` and `differential.rt` (the audit used for issue #10):

| | before (PR 46) | before this change | now |
|---|---|---|---|
| lines in the dialect | 1797 of 3695 | 579 of 4387 (`xlink.rt`) | 0 of 4425 |
| `#[total]` fns | 73 | 146 | 172 |
| `#[unconfined]` fns | 41 | 22 | 20 |
| fns with neither `#[total]` nor `#[partial]` | 54 | 0 | 0 |

The 20 unconfined fns fall into these groups:

- The IO edges. `repo.rt` has `size`, `read`, `index_commit`, `update_repo` and
  `index_repo`, which open and read git objects. `store.rt` has `new`, `place`,
  `disk_usage`, `load` and `save`, which read and write files.
- The four `RecordCache` impls. The trait methods are declared `#[unconfined]` so that
  a cache can do IO. `MemCache`'s own `find`, `get` and `put` are total.
- Everything that calls the twin's `extract`: `analyze`, its three converters
  (`sym_fact`, `twin_ref_fact`, `twin_api_fact`), `index::extract` and `update`.

Every fn that is not `#[total]` says `#[partial]`: it may fail to end or may panic. In
practice that happens only inside the twin's `extract`, or on IO.

## Proved

`bazel build //rt/crates/exo_code:exo_code_rt` proves the crate:

- No goal is left open.
- No contract was weakened to close a goal.
- Nothing uses `proved = False`.
- Each `#[total]` loop has an invariant and a measure in `proofs/Invariants.antt`.

### Totality

Every plain fn outside the groups above is `#[total]`:

- Detection: `detect_lang`, `shebang_lang`, `basename`, `extension_lang`,
  `ManifestKind::of_path`, `recipe` and `manifest_name`.
- The codec reader and writer. `decode_record` is now total, because the fact rows of
  `exo_graph_rt` have a total drop.
- In `index.rt`: `build`, `snapshot`, `unique_paths`, `distinct_contents`,
  `colliding`, `without_losers`, `reuse_previous`, `facts_of`, `fits`, `blob_id`, and
  the byte orders `bytes_cmp` and `oid_cmp`.
- `report::summary`.
- `repo::listing_of`.
- `RepoFacts::from_inputs` and the `xedge` key and path helpers.
- `xlink::derive` (exported as `derive_xedges`) and its helpers: the package, rpc,
  route and import edges, the hand-written orders `key_cmp`, `provider_cmp` and
  `repo_cmp`, and the groups that stand for the twin's maps.
- In `record.rt`: `interface_rows` and `manifest_rows`, which read a content with
  `exo_syntax_rt`'s `iface` and `manifest`, and their converters `api_fact`, `ref_fact`
  and `dep_fact`. Both keep `meta.size`, so `analyze`'s `size` contract still holds.
- `manifest_name`, which is `exo_syntax_rt::manifest_kind` (its contract is
  `specs.manifest_kind`).
- The hand-written `copy` and `same` helpers for records, inputs and runs.

### Functional contracts

Each contract below is stated against a spec in `specs/Lib.antt`, which follows the
twin's code.

- `classify(bytes, max)` is fully characterized:
  - `Oversize` exactly when `max < length bytes`.
  - Otherwise `Binary` exactly when `specs.has_nul_in` finds a NUL in the first 8000
    bytes.
  - Otherwise `Text` exactly when the bytes are UTF-8 (`specs.utf8.IsUtf8`).
  - Otherwise `NotUtf8`.
- `count_lines(bytes) ≡ specs.line_count bytes`. That is the number of `\n` bytes, plus
  one when bytes follow the last `\n`. The count is 0 on empty input and at most
  `length bytes`.
- `be_prefix` gives the big-endian value of the first 8 bytes, with zeros past the end
  (`specs.be_prefix`, through `u64::from_be_bytes`). `blob_id(oid)` is
  `be_prefix(oid.as_bytes())`.
- `package_key_bytes(ecosystem, name)` equals `specs.package_key_bytes` for every
  ecosystem and name:
  - `pypi`: PEP 503. Lowercase ASCII. Each inner run of `-`, `_` and `.` becomes one
    `-`, and leading and trailing runs are dropped.
  - `cargo`: `_` becomes `-`.
  - `nuget`: lowercase ASCII.
  - Every other ecosystem (npm, go, ...): the name is unchanged.
- `package_key(ecosystem, name)` equals that byte key when the key is UTF-8, and gives
  back `name` otherwise.
- `listing_of(tree)` places every tree entry in exactly one place:
  `length files + skipped_non_utf8 + submodules ≡ length entries`. It copies
  `skipped_malformed`.
- `summary(inputs)` has `files ≡ length inputs.files` and
  `contents ≡ length inputs.oids`.
- `search_oids`, `MemCache::find` and `Inputs::blob_index` return indices in range.
  `snapshot` has one entry per file. `lang_slot` and `manifest_slot` return a valid
  slot.
- The detection and codec contracts carried over from PR 46:
  - The `next_word` and `ws_len` bounds.
  - Short inputs have no shebang.
  - The reader advances on success and stays inside its slice.
  - `decode_record` refuses a short header. A successful key is at most 64 ASCII
    bytes (`specs.text.IsAscii`), and each row list is no longer than the input.
- `analyze` records `meta.size ≡ length bytes`.

## Open goals

- **Code on the twin's `extract` stays unconfined:** `analyze`, `sym_fact`,
  `twin_ref_fact`, `twin_api_fact`, `index::extract` and `update`. When the
  JavaScript, TypeScript and TSX scanners of `exo_syntax_rt` merge (PR 186):
  1. Call `exo_syntax_rt::extract`, drop the twin converters and the
     `//rust/crates/exo_syntax` dependency.
  2. Make `analyze`, `extract` and `update` `#[total]` over the trait methods.
- **No theorem names the twin.** The twin has no contracts to cite, so the specs
  restate its code. Agreement with the twin itself is checked by the differential
  tests (below).
- **`manifest_name` is `exo_syntax_rt::manifest_kind`.** The `manifests` differential
  test still compares it with the twin's on every manifest path and every test path.
- **Not proved:**
  - That `package_key` keeps a UTF-8 name UTF-8. It does: each step maps ASCII to
    ASCII. When the key is not UTF-8, the fn falls back to `name`, and the fallback is
    proved.
  - Contracts for `unique_paths`, `colliding` and `without_losers` beyond totality.
    The tests check that they agree with the twin.
- **Library gaps:**
  - `exo_graph_rt`'s rows (`SymFact`, `RefFact`, `DepFact`, `ApiFact`, `BlobFacts`)
    derive only `Drop`. Record and inputs comparison and copying are therefore
    hand-written (`same_*`, `copy_*`).
  - `exo_git_rt::Oid` has no `Ord`. Ids are ordered with `oid_cmp`, which is byte order
    and the same as the twin's derived `Ord` on `[u8; 20]`.
  - Derived `PartialEq` and `Default` on plain types leave `eq-ends` and `allowed`
    goals. Plain code compares with `same_lang`, `same_manifest`, `class_code` and so
    on, and builds explicit struct literals.

## Deliberate differences from the twin

- `Record` and `Inputs` have no `Clone` or `PartialEq` (see the library gaps). They
  have `copy` and `same`. The `same_tells_records_and_inputs_apart` test checks that
  `same` notices a change in any single field of a record. For inputs, it checks one
  change to each list. The row and meta helpers are the ones the record checks
  cover.
- Counters in `RunStats`, `CacheDir` and `Summary` use `saturating_add`, where the
  twin uses `+=`. They cannot overflow on real input.
- `count_lines` is a single walk with a pending-line flag. `package_key` works on
  bytes, then turns the result back into a `String`. Both give the twin's results.
- Interface `local_id` values use `u32::try_from` and stop if the count does not fit,
  where the twin writes `as u32`.
- `next_word` starts the word at `start + 1` after the skip loop. The word is the same
  as the twin's.
- `xlink::derive` keeps its maps as vectors of groups searched in order (the twin:
  `BTreeMap`s), works on the positions of the repositories in id order instead of
  references, and sorts with `sort_unstable_by` and hand-written comparisons where the
  twin sorts by derived `Ord`: row keys are distinct (`put` keeps the first value of
  each), equal providers are equal in every field, and repositories with the same name
  are ordered by their place in the caller's list, as the twin's stable sort leaves
  them. Interface row ids past `u32::MAX` end the list (`interface_rows`), where the
  twin writes `as u32`; a content of at most 4 MiB never has that many rows.

## Tests

`bazel test //rt/crates/exo_code:exo_code_rt_test` runs 42 tests.

30 tests are ported from the twin's `tests.rs`. Two more are native only: one is
`resealed_damage_reaches_the_payload_reader`, and the other is described below. These
32 tests cover:

- Detection, classification and extraction.
- The codec, including resealed hostile payloads.
- The in-memory pipeline and incremental runs.
- Collisions and file trouble.
- The cache directory.
- Listings.
- The cross-repository edges. The `xedges` helper also runs the twin on each edge
  case and requires the same printed rows. The case for the route cap, for own-provider
  suppression, for `.PROTO` and for the order of repositories is therefore also a
  differential test.

`same_tells_records_and_inputs_apart` checks that the hand-written equality notices a
change in any single field of a record. It also checks a change to the files, ids,
metas or facts of an inputs value, including its interface rows, and to its run.

The 10 differential tests run the native code and the twin on the same inputs and
compare the results:

- `detect_and_classify`: per path and per content.
- `analyze_and_codec`: records field by field, encoded bytes, and hostile payloads.
- `package_key`: `pypi`, `cargo`, `nuget`, `npm`, `go`, `maven`, the case-sensitive
  `PyPI`, and an empty ecosystem. It runs on names that are empty, all separators,
  non-ASCII or mixed case.
- `pipeline`: 25 files including a duplicate path, in several list orders, at limits
  of 16, 64 and 4096 bytes. It compares files, ids, metas, facts, run stats, errors,
  summaries and the encoded graph bytes, or the graph build errors.
- `incremental_runs`: the cache contents, byte for byte.
- `trouble_and_collisions`: unreadable files and colliding short ids.
- `listing`: a tree with submodules, non-UTF-8 paths and malformed entries.
- `manifests`: `manifest_name` against `exo_syntax::manifest_kind`.
- `xedges`: three repositories in all six orders, and every ordered pair of them.
  Between them they reach all three edge kinds.
- `generated_xedges`: 150 rounds of 2 to 5 generated repositories (in every tenth
  round 10 to 12, all but one serving a route the first calls, which reaches the route
  cap) from 14 file templates: manifests of seven formats, protos with services and
  imports, Python routes and client URLs, OpenAPI paths and Go gRPC literals. Both
  pipelines read them and both `derive`s link them, in the order generated and
  reversed. The run gave 194 package, 93 schema and 229 route edges, and the cap in all
  15 big rounds.

## Build

From `rattle/`:

```
bazel build //rt/crates/exo_code:exo_code_rt
bazel test //rt/crates/exo_code:exo_code_rt_test
bazel run //rt/crates/exo_code:exo_code_rt.dev
```

On a warm output base, with the dependencies already built:

- The proved build of the crate took about 8 seconds.
- The test target took about 22 seconds and passed all 41 tests.
