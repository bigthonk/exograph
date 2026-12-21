# exo_code_rt

This is the native Rattle port of `rattle/rust/crates/exo_code` (issue #10). The Bazel
target and the crate are both named `exo_code_rt`.

## Dependencies

| Dependency | Used for | Status |
|---|---|---|
| `//rt/crates/exo_git:exo_git_rt` | `Oid`, tree listings, opening and reading repositories | native, merged |
| `//rt/crates/exo_graph:exo_graph_rt` | fact rows, `BlobMeta`, `Snapshot`, `build` | native, merged |
| `//rt/crates/exo_syntax:exo_syntax_rt` | `extract`, the route helpers (`derive`), `iface`, `manifest`, `manifest_kind` | native, merged |

`exo_text` is not a direct dependency. `classify` uses the standard library's
`core::str::from_utf8`. `exo_regex` is reached only through `exo_syntax`.

Every dependency is native. Since PR 186, `exo_syntax_rt::extract` reads all eleven
languages, so `analyze` and the pipeline (`update`) no longer reach a Rust twin.

The differential tests link `//rust/crates/exo_code`, `//rust/crates/exo_git`,
`//rust/crates/exo_graph` and `//rust/crates/exo_syntax` (for its language and
manifest tables) through `test_deps`.

## Layout

Every module except the two test modules (`tests.rt`, `differential.rt`, in the
dialect) is plain Rattle, and no module calls a Rust twin. `xlink.rt` (651 lines), the cross-repository join `derive`,
moved to plain Rattle on `exo_syntax_rt`'s route helpers (`grpc_method`,
`normalized_route`, `route_is_specific`, `routes_match`), and is total, as are the
facts it reads (`RepoFacts::from_inputs`, `package_key`, `is_proto_path` and
`segments` in `xedge.rt`).

Audit of `src/` without `tests.rt` and `differential.rt` (the audit used for issue #10):

| | before (PR 46) | before PR 230 | PR 230 | PR 237 | PR 264 | now |
|---|---|---|---|---|---|---|
| lines in the dialect | 1797 of 3695 | 579 of 4387 (`xlink.rt`) | 0 of 4426 | 0 of 4371 | 0 of 4752 | 0 of 4881 |
| `#[total]` fns | 73 | 146 | 172 | 180 | 189 | 195 |
| `#[unconfined]` fns | 41 | 22 | 20 | 10 | 10 | 10 |
| fns with neither `#[total]` nor `#[partial]` | 54 | 0 | 0 | 0 | 0 | 0 |

The 10 unconfined fns are the IO edges. `repo.rt` has `size`, `read`, `index_commit`,
`update_repo` and `index_repo`, which open and read git objects. `store.rt` has `new`,
`place`, `disk_usage`, `load` and `save`, which read and write files. The traits
`BlobSource` and `RecordCache` declare their methods without `#[unconfined]`, so the
generic `update` is total over them; an impl that does IO (`RepoSource`, `CacheDir`)
marks its methods `#[unconfined] #[partial]`, and only unconfined callers can pass it.

Every fn that is not `#[total]` says `#[partial]`: it may fail to end or may panic. In
practice that happens only on IO.

## Proved

`bazel build //rt/crates/exo_code:exo_code_rt` proves the crate:

- No goal is left open.
- No contract was weakened to close a goal.
- Nothing uses `proved = False`.
- Each `#[total]` loop has an invariant and a measure in `proofs/Invariants.antt`.

### Totality

Every plain fn outside the groups above is `#[total]`:

- Detection: `detect_lang`, `shebang_lang`, `basename`, `base_name`, `extension`,
  `by_extension`, `extension_lang`, `ManifestKind::of_path`, `ManifestKind::named`,
  `recipe` and `manifest_name`, with the byte helpers `lower`, `same_bytes`,
  `eq_ignore_case`, `base_start` and `dot_start`.
- The codec reader and writer. `decode_record` is now total, because the fact rows of
  `exo_graph_rt` have a total drop.
- The pipeline: `update`, which is generic over `BlobSource` and `RecordCache`, its
  step `extract`, and `analyze` on `exo_syntax_rt::extract` with its converter
  `sym_fact`.
- In `index.rt`: `build`, `snapshot`, `unique_paths`, `distinct_contents`,
  `colliding`, `without_losers`, `reuse_previous`, `content_of`, `facts_of`, `fits`,
  `blob_id`, the
  byte orders `bytes_cmp` and `oid_cmp`, and the in-memory caches `NoCache` and
  `MemCache`.
- `report::summary`.
- `repo::listing_of`.
- `RepoFacts::from_inputs` and the `xedge` key and path helpers.
- `xlink::derive` (exported as `derive_xedges`) and its helpers: the package, rpc,
  route and import edges, the route cap `allowed_repos`, the hand-written orders
  `key_cmp`, `provider_cmp` and `repo_cmp`, and the groups that stand for the twin's
  maps.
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

### The spec model: what `analyze`, `extract`, `update` and `xlink` compute

`specs/Recipe.antt` models how a path and a shebang choose a record's language and
manifest kind, as the twin's code does:

- `extension path`: the bytes after the last `.` of the base name, if any. A name that
  starts with its only dot (`.bashrc`) or ends with a dot has none.
- `ext_code`: the 31 extensions of the twin's table, compared ignoring ASCII case, to
  language codes (`c` 1, `c_sharp` 2, `cpp` 3, `go` 4, `java` 5, `javascript` 6,
  `python` 7, `ruby` 8, `rust` 9, `tsx` 10, `typescript` 11). `ruby_name` gives
  `Gemfile`, `Rakefile`, `Guardfile` and `Vagrantfile`.
- `recipe_lang path shebang`: with an extension, its language (none for an unknown
  one, and final); with no extension, a Ruby name gives Ruby; otherwise the shebang's
  language.
- `recipe_manifest path`: the code of `exo_syntax_rt`'s `manifest_kind` of the path.
- `path_reading path`: how `exo_syntax_rt` reads the path beyond the language and the
  manifest kind. By `extension path`, ignoring ASCII case: `proto` gives 1 (proto
  interface rows), `yaml` and `yml` give 2 (OpenAPI YAML), `json` gives 3 (OpenAPI
  JSON) unless the base name is exactly `package.json`. Otherwise a file of the
  `requirements` kind (code 10) whose base name contains, ignoring ASCII case, `dev`,
  `test`, `lint` or `doc` (`dev_name`, through `occurs_lower` and `starts_lower`) gives
  4 (dependency scope `dev`), and anything else 0.
- `fits_text size max lang shebang manifest reading path`: `size ≤ max`, the language
  and manifest kind are the ones the recipe gives for the path and shebang, and
  `reading ≡ path_reading path`.

The detection code is the model, clause by clause, for every path:

- `extension(path)` is `specs.extension`, `by_extension(ext)` is `specs.ext_code`,
  `extension_lang(path)` is `specs.path_lang`.
- `ManifestKind::of_path` is `specs.recipe_manifest`, and `ManifestKind::named` is
  `specs.manifest_code`.
- `recipe(path, shebang)` gives `recipe_lang`, `recipe_manifest` and `path_reading`.
- `path_reading(path)` is `specs.path_reading`, and so are its helpers
  (`starts_lower`, `occurs_lower`, `dev_name`, `requirements_reading`).
- `same_lang` and `same_manifest` are `specs.same_code` on the codes.

`analyze(path, bytes, options)` is stated per class. Every clause is proved:

- `size`: `meta.size ≡ length bytes`.
- The class: `Oversize` exactly when `max < length bytes`, otherwise `Binary`,
  `Text` or `NotUtf8` as `classify` says (above). Never `Unreadable`.
- `not_text`: a record that is not `Text` has no lines, shebang, language, manifest
  or parse, `manifest_read` false, and no rows of any kind.
- `lines`: a `Text` record has `lines ≡ specs.line_count bytes`.
- `recipe`: a `Text` record's language and manifest kind are the recipe's for its path
  and its shebang, and its `reading` is `specs.path_reading path`. A record that is not
  `Text` has `reading` 0.
- `no_parser`: no language means parse `None` and no symbols. `no_manifest`: no
  manifest kind means `manifest_read` false and no dependency rows.
- `fits`: the record fits the path it was made at (`specs.FitsMeta`, below).

`specs/Pipeline.antt` defines what the pipeline's clauses share. `FitsMeta m path max`
is: `Text` and `specs.fits_text` holds, or `Oversize` with `max < size`, or `Binary` or
`NotUtf8` with `size ≤ max`. `fits(meta, path, options)` is that test, exactly:

- `unreadable`: `Unreadable` never fits.
- `oversize`: an `Oversize` record fits exactly when `max < size`.
- `not_text`: a `Binary` or `NotUtf8` record fits exactly when `size ≤ max`.
- `text`: a `Text` record fits exactly when `specs.fits_text` holds.
- `sound`: `fits` true gives `FitsMeta`. The four clauses above give the converse, so
  `fits` is true of every record `analyze` makes, at its path.

The pipeline:

- `extract` (`Ok made` gives `FitsMeta made.meta path max`) and `reuse_previous`
  (`Some found` gives `FitsMeta found.0 path max`).
- `content_of`, one step of `update`'s loop: the record it keeps is `Unreadable`, or
  it fits the path it was asked about.
- `distinct_contents`: no longer than its input, and (`holders`, `specs.Holders`)
  each row `(oid, at)` names a file at `at` whose id is `oid`.
- `unique_paths` and `without_losers` never grow the list. With no losers,
  `without_losers` gives the list back.
- `update` (`aligned`): one meta and one facts row per id. `files`: no more files than
  were given. `contents`: no more ids than files. `kept` (`specs.Kept`): each record of
  the result is `Unreadable`, or there is a file `j` of the result that holds that
  record's id, and the record fits `j`'s path. The loop answers for `holders` and
  `kept` are in `proofs/Lib.antt`, with the push lemmas in `proofs/Pushes.antt`.

`xlink`:

- `allowed_repos(matches)` is the route cap. Proved: it keeps at most 8
  (`ROUTE_PROVIDER_CAP`) repositories (`cap`), each the repository of one of the
  matches (`from_matches`). Not proved: that they are distinct, that they are the
  first 8 distinct ones in the order of `matches`, and that there are 8 when 8 or
  more match (an empty list meets both clauses). `client_edges` (no contract) puts a
  route row only for a provider whose repository is in that list.
- `find_group` returns an index in range.

## Open goals

- **No theorem names the twin.** The twin has no contracts to cite, so the specs
  restate its code. Agreement with the twin itself is checked by the differential
  tests (below).
- **`manifest_name` is `exo_syntax_rt::manifest_kind`.** The `manifests` differential
  test still compares it with the twin's on every manifest path and every test path.
- **Not proved:**
  - That `package_key` keeps a UTF-8 name UTF-8. It does: each step maps ASCII to
    ASCII. When the key is not UTF-8, the fn falls back to `name`, and the fallback is
    proved.
  - Contracts for `unique_paths`, `colliding` and `without_losers` beyond the length
    bounds above. The tests check that they agree with the twin.
- **The two corners where `update` differed from `analyze` of the changed tree are
  closed** (in the twin too). `fits` used to read only the class, the size, and the
  language and manifest kind, while `interface_rows` follows the extension (a record
  made at `api/pricing.proto` fitted `notes/pricing.txt` and kept its proto rows there)
  and `manifest_rows` gives a `requirements` file whose name says `dev`, `test`, `lint`
  or `doc` the scope `dev` (a record made at `requirements.txt` fitted
  `requirements-dev.txt` and kept scope `runtime`). The record now keeps
  `meta.reading` (FORMAT_VERSION 2, so records of format 1 are refused and read again),
  and `fits` compares it with the new path's. Proved: `analyze` sets it to
  `specs.path_reading path`, `fits` true gives `FitsMeta`, which includes it, and `kept`
  ties every kept record to a holder whose path reads the same way. That
  `path_reading` names exactly what the readers do is checked, not proved
  (`exo_syntax_rt`'s `iface` and `manifest` have no contracts): the differential test
  `differential_the_path_reading_is_what_the_readers_do` (below).
- **`update` equals `analyze` of the changed tree elsewhere: tested, not proved.**
  What is open, precisely:
  - `analyze` has no full model, because `exo_syntax_rt`'s `extract`, `iface` and
    `manifest` have no functional contracts. So the rows of a record, and the
    `local_id` numbering of extracted rows, are not specified here. `lines`, the class,
    the recipe and the empty cases are (above).
  - That every id of the result has the content's own record: for `reuse_previous` and
    the caches, a record found by id is the one `analyze` would make only if the id
    names the bytes (a hash property, outside the prover) and the record fits (proved).
  - `facts[i].blob ≡ blob_id(oids[i])`: `Oid::as_bytes` has no contract tying it to
    `blob_id`'s input.
  - That `oids` is ascending and has no duplicates, and that every file's content has
    an id (the converse of `kept`).
  - That the file `kept` names is the first holder of the id in path order, the one
    whose path a fresh run analyzes the content at. `kept` says only that some file
    of the result holds the id and the record fits its path. That is enough exactly
    when the rows depend on the path only through the recipe and `path_reading`,
    which is the unproved part named above.
  - The run counters (`extracted`, `reused_previous`, `reused_cache`, `bytes_read`).
  - The test `a_run_on_earlier_runs_gives_what_a_fresh_run_gives` checks the
    statement itself: 200 rounds of random histories,
    with each run compared to a fresh one (below).
- **`xlink::derive` exactness: tested, not proved.** The statement: for every pair of
  distinct repositories `s` and `d` (by name), `derive` has a `package` edge for each
  dependency row of `s` whose package key `d` provides, a `schema` edge for each gRPC
  method literal of `s` whose method `d`'s proto declares and for each proto import of
  `s` that `d` holds, and a `route` edge for each client URL of `s` that matches a
  route of `d`, when `d` is among the first 8 such repositories in id order; none
  when `s` provides the same name itself; one row per key, the first found; sorted by
  key. Proved so far: the two `allowed_repos` clauses (at most 8, each from a match).
  Not proved: which repositories the cap keeps, the joins, the
  own-provider rule, the one-row-per-key rule (`put`) and the order. `key_cmp` and
  `provider_cmp` have no contracts, and `exo_syntax_rt`'s `routes_match` and
  `normalized_route` have none. The `xedges` and `generated_xedges` differential tests
  check the whole statement against the twin.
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

`bazel test //rt/crates/exo_code:exo_code_rt_test` runs 49 tests.

30 tests are ported from the twin's `tests.rs`. Five more are native only:
`resealed_damage_reaches_the_payload_reader`, the three described below, and
`same_tells_records_and_inputs_apart` (further below). These 35 tests cover:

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

`a_run_on_earlier_runs_gives_what_a_fresh_run_gives` is the tested form of "`update`
of a changed tree equals `analyze` of that tree". It runs 200 rounds. Each round makes a
random history of trees over 14 contents and one of 5000 bytes (oversize under the
4096-byte limit, read as Rust text in the rounds with a 1 MiB limit), with random
directories (including `requirements/` and `api/`), names (including
`requirements-dev` and `Docs`) and extensions (including `.proto`, `.PROTO`, `.yml`,
`.yaml`, `.json` and `.txt`), so a proto, an OpenAPI YAML and JSON document and a
requirements file move between paths that read them differently and the same way.
It runs each tree after the previous one,
alternately from nothing with a cache, from the previous run with a cache, and from
the previous run with no cache, and compares each with a fresh run of the same tree
(`Inputs::same`, and `check_inputs`). The run gave 625 extracted, 38 reused from the
previous run and 141 from the cache.

`the_path_reading_follows_the_extension_and_the_requirements_name` checks
`path_reading` on the readers' cases. `a_record_is_read_again_where_the_path_reads_interfaces_or_scope_differently`
moves a proto, an OpenAPI YAML and JSON document and a requirements file 11 ways,
through the previous run and through the cache: each run equals a fresh one, the
record is reused exactly when the two paths read alike (`.proto` to `.PROTO`, `.yaml`
to `.yml`, `requirements/base.txt` to `requirements/prod.txt`, `requirements-test.txt`
to `requirements-lint.txt`), and `fits` says so.

`same_tells_records_and_inputs_apart` checks that the hand-written equality notices a
change in any single field of a record. It also checks a change to the files, ids,
metas or facts of an inputs value, including its interface rows, and to its run.

The 14 differential tests run the native code and the twin on the same inputs and
compare the results:

- `detect_and_classify`: per path and per content.
- `every_extension_and_name`: each of the 31 extensions of the twin's table and 24
  near misses, in lower, upper and mixed case, as `file.x`, `a.b.x` and `.x`, plus the
  Ruby file names, the manifest names and dotted edge cases (`x.`, `..`, `..rs`), under
  six directories: 3132 paths, with `extension_lang`, `ManifestKind::of_path` and
  `recipe` (three shebangs) compared. 1158 of them get a language from the path. The
  native detection is the chain of comparisons that `specs/Recipe.antt` models, so this
  is what ties the model to the twin's tables.
- `analyze_and_codec`: records field by field, encoded bytes, and hostile payloads.
- `generated_analyze`: a file in each of the eleven languages, a proto and an OpenAPI
  document, each whole, cut at 30 places, with 30 single bytes replaced (brackets,
  quotes, newlines, invalid UTF-8), nested too deep and with a long line: 819 records
  compared field by field with the twin's `analyze`. The run gave 299 `Ok`, 360
  `Partial`, 138 `None`, 11 each of `FailedNesting` and `FailedLongLines`, and 2266
  symbols, 3490 references and 236 API rows (the routes in the code, and the proto's
  and OpenAPI document's interfaces).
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
- `a_record_is_read_again_where_the_path_reads_differently_in_both`: a proto moved to
  `.txt` and `requirements.txt` moved to `requirements-dev.txt` are read again by both,
  equal to a fresh run, and a proto moved to `.PROTO` is reused by both.
- `the_path_reading_is_what_the_readers_do`: 26 names under 5 directories (130 paths).
  Native and twin `path_reading` agree, and for each path the native and twin
  interface readers give rows from proto, YAML and JSON documents exactly when the
  reading names that reader, and both manifest readers give scope `dev` exactly when
  it is 4.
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

- The proved build of the crate and the test target took about 40 to 60 seconds
  together, and the tests passed all 49.
