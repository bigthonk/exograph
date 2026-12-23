# exo_text

Text search without SQLite: the pure logic of the reference's `src/text` (fold, trigram
queries, query planning, line verification, ranking) and our own on-disk index in place
of FTS5. `cargo test -p exo_text`: 66 tests, no warnings.

## Layout

About 3,400 lines outside tests (2,540 without comments and blanks), so the crate is
cut into modules that can each become a crate. Nothing depends "upwards".

| Module | Lines (non-test) | Uses | Would become |
|---|---|---|---|
| `run.rs` | 919 | nothing | `exo_run`, with `store.rs` |
| `store.rs` | 535 | `run` | `exo_run` |
| `fold.rs` | 74 | nothing | `exo_text_plan` |
| `trigram.rs` | 331 | `fold` | `exo_text_plan` |
| `plan.rs` | 581 | `trigram` | `exo_text_plan` |
| `index.rs` | 364 | all above | `exo_text` (what is left) |
| `verify.rs` | 186 | nothing | `exo_text_rank` |
| `rank.rs` | 374 | nothing | `exo_text_rank` |

### Lifting the sorted run into its own crate

`run.rs` and `store.rs` know nothing about trigrams or text and import nothing from the
rest of this crate (`store` imports only `crate::run`). To lift them:

1. Create `crates/exo_run` (Cargo.toml and BUILD.bazel as any stub here), move the two
   files in as `src/run.rs` and `src/store.rs`, and declare both in its `lib.rs`.
   `store.rs` keeps `use crate::run::...` unchanged.
2. Their tests come along as they are, except that `store::tests::temp_dir` is also
   used by `index::tests` and `run::tests::{Rng, resum, random_run, meaning}` by
   `store` and `index` tests. Inside `exo_run` nothing changes; `exo_text`'s
   `index::tests` needs its own copy of `temp_dir` and `resum` (or `exo_run` exports a
   small `testing` module). `run.rs` deliberately has its own `Rng` instead of using
   `trigram::tests::Rng`.
3. In `exo_text`, depend on `exo_run` and replace `crate::run` / `crate::store` by
   `exo_run::run` / `exo_run::store` in `index.rs` (the only user).

Every other index (line id to location, name to symbols, target to citing lines) is
then a module like `index.rs`: choose a `kind` number, decide how keys are spelled as
bytes, post document ids with `RunBuilder`, and read with `Stack::lookup`. If `run.rs`
alone should stay under a thousand lines, split it at `Table` (format and id lists
below, `RunData`/merge/`RunBuilder` above).

## The sorted run (`run.rs`): file format, version 1

A run is one batch of changes to an index:

- `ids`: the documents this run describes. The run holds *all* postings of each.
- `removed`: documents deleted by this run (tombstones).
- entries: key (any byte string) to the ascending list of documents posted under it.
  Every listed document is in `ids`.

Runs are stacked oldest to newest. An id in the `ids` or `removed` of a run *shadows*
that id in every older run. Replacing a document is writing it again in a newer run.
`merge_runs` folds a stack into one run with the same meaning and no tombstones.

Document ids are `u64`, chosen by the caller. For code the id is a blob (file content)
id, so identical contents are indexed once.

All integers little-endian. Header, then five sections, no padding; the file length is
exactly the sum.

```text
header (112 bytes)
  0  magic          8 bytes  "EXORUN1\n"
  8  version        u32      1
 12  kind           u32      caller's tag: which index, and the version of what decides its keys
 16  id_count       u64      documents in ids
 24  ids_len        u64      bytes of the ids section
 32  removed_count  u64      documents in removed
 40  removed_len    u64      bytes of the removed section
 48  key_count      u64      entries
 56  keys_len       u64      bytes of the keys section
 64  postings_len   u64      bytes of the postings section
 72  ids_sum        u64      FNV-1a 64 of the ids section
 80  removed_sum    u64      FNV-1a 64 of the removed section
 88  table_sum      u64      FNV-1a 64 of the table section followed by the keys section
 96  postings_sum   u64      FNV-1a 64 of the postings section
104  header_sum     u64      FNV-1a 64 of bytes 0..104
removed   id list, removed_count ids
ids       id list, id_count ids
table     key_count entries of 16 bytes: key_end u64, postings_end u64
keys      the keys concatenated, in strictly ascending byte order
postings  one id list per key, concatenated, in key order
```

- Table entry `i` gives where key `i` and its postings *end* (offsets into the keys and
  postings sections); they start where entry `i-1` ends, 0 for the first. `key_end`
  never decreases (only the first key may be empty), `postings_end` strictly increases
  (no empty list), and the last entry ends both sections exactly.
- An id list is strictly ascending `u64`s as LEB128 varints: the first id, then each
  gap minus one. Varints are minimal (at most ten bytes; a longer spelling is an
  error). A list fills its byte range exactly.
- `removed` and `ids` are disjoint.
- So there is exactly one file for a given run: `encode_run(parse_run(b)) == b`.

Reading. `Run::open` reads header, removed, ids, table and keys (five reads) and checks
their checksums and structure; a lookup is a binary search in memory and **one read of
one postings list**. Stacks keep each run's document lists in memory to apply
shadowing, so a query never reads them again. No mmap; `Source::read_at` is seek plus
`read_exact`. Untrusted input: all sizes go through `checked_*`, the header's layout
must equal the file's length before any section is allocated (so an allocation never
exceeds the file's real size, and never the reader's section limit, 1 GiB by default),
slices are taken with `get`. `postings_sum` covers the whole postings section and is
only verified when a run is read whole (`parse_run`, used by merge); a single list is
checked structurally (canonical varints, ascending, exact length, ids within the run's
`ids`). A bit flip inside one list can therefore go unnoticed by a point lookup if it
still decodes to documents of the run; the cost is a wrong *candidate* set until the
next merge reports it. If that is not acceptable for the other indexes (where a posting
is an answer, not a candidate), add a per-list check byte in version 2.

Directory (`store::RunDir`): run files `%020d.run` and a 32-byte `CURRENT` file (magic
`EXOCUR1\n`, `first` u64, `next` u64, FNV-1a 64 of those 24 bytes); the live runs are
`first..next`. Files are written to `name.tmp` and renamed. They are part of a root's
index, so each is made open to its owner only (0600, with `O_EXCL`, after what a
stopped run left under the temporary name is removed), however open the umask
(`docs/CONTRACT.md`, section 1). The call that sets the mode is under `cfg(unix)`. The
directory is the caller's to make. A merge writes run `next`,
points `CURRENT` at it alone, then deletes the old files. One writer at a time is the
caller's job. No `fsync` (see "Not done").

## The trigram index (`index.rs`)

One user of the run. `kind = 0x5452_0000 | FOLD_VERSION`. A document is posted under
each of its folded trigrams; the key is the three code points packed 21 bits each into
a `u64`, written big-endian (8 bytes), so byte order is string order of the trigram.
Nothing of the text is kept. A `TrigramQuery` is evaluated over `Stack::lookup`:
`Tri` is a lookup, `And` intersects (stopping at empty), `Or` unites, top-level `All`
answers `None` (every document) as the reference does.

## Public API in brief

- `fold`: `fold_char`, `fold_str`, `FOLD_VERSION`.
- `trigram`: `TrigramQuery {All, Tri, And, Or}` with `literal`, `and`, `or`, `terms`,
  `limited`, `accepts`, `accepts_folded`, `is_all`, `is_well_formed`; `TriKey`,
  `tri_key`, `key_of_str`, `key_chars`, `key_bytes`, `text_keys`; `MAX_TERMS`,
  `MAX_QUERY_DEPTH`.
- `plan`: `SearchMode`, `Pattern`, `Pattern::expressions -> Result<Vec<Expr>, PatternError>`,
  `PatternError::message`, `query_words`, `is_word_break`, `plan`, `regex_query`,
  `Needs` + `needs_query`, `MAX_QUERY_BYTES`, `MAX_QUERY_WORDS`.
- `verify`: traits `LineMatcher` (`terms`, `is_match(term, line)`) and `Texts`
  (`text(doc)`); `match_by_line`, `verify`, `terms_matching`, `split_lines`,
  `lines_at`, `count_lines`, `LineMatch`, `TextMatch`.
- `rank`: `CodeSearch`, `FileMatch`, `FileLine`, `SymSpan`, `Ranked`, `rank`, `page`,
  `GroupBy`, `Group`, `groups`, `round4`, `total_cmp`, the constants.
- `run`: `RunData`, `encode_run`, `parse_run`, `merge_runs(kind, runs)`, `RunBuilder`
  (`put`, `post`, `remove`, `data`, `encode`), `Header`, `parse_header`,
  `encode_header`, `layout`, `Table` (`parse`, `find`, `key`, `postings_range`),
  `parse_id_section`, `parse_postings`, varints (`put_varint`, `get_varint`), id lists
  (`put_ids`, `get_ids`), set operations (`intersect`, `union`, `difference`,
  `is_subset`, `is_ascending`), `fnv1a`, `RunError`.
- `store`: trait `Source` with `MemSource` and `FileSource`; `Run` (`open`,
  `open_with_limit`, `postings`, `read_all`, `ids`, `removed`); `Stack` (`new`,
  `lookup`, `ids`, `merged`); `mem_stack`; `RunDir` (`open`, `push`, `merge`, `stack`);
  `encode_current`, `parse_current`, `run_file_name`; `StoreError`.
- `index`: `Batch` (`add(doc, bytes)`, `remove(doc)`, `encode`), `TrigramIndex`
  (`from_files`, `new`, `candidates`, `docs`, `merged`), `TrigramDir` (`open`,
  `commit`, `merge`, `index`), `TRIGRAM_KIND`, `IndexError`, and the properties:
  `scan`, `canonical_index`, `index_equals_scan`, `Change`, `final_documents`,
  `history_runs`, `history_merges_to_canonical`.

## Ported from the reference, and what differs

| Reference | Here | Differences |
|---|---|---|
| `fold.rs` | `fold.rs` | Same function. `fold_for_ascii_folding_index` dropped (it existed for SQLite). The two tests against the regex crate are not ported; a std-only check of one-to-one case pairs stands in. |
| `trigram.rs` `TrigramQuery` | `trigram.rs` | Same normal form, `limited`, `accepts`. Recursive readers stop at depth 80 (weakest answer). `to_fts5` dropped. Trait `TrigramIndex` and `Fts5Trigram` replaced by `index::TrigramIndex`. |
| `plan.rs` | `plan.rs` | `plan` and `regex_query` same behaviour; all table tests ported. The two properties checked against the regex crate are replaced by weaker std-only ones. |
| `mod.rs` `Pattern::regexes` | `Pattern::expressions` | Returns the expressions *before* compilation (`Expr {text, literal}`) with the same length, word-count, duplicate and emptiness rules and the same messages. Compiling is the engine's. |
| `mod.rs` `count_lines`, `query_words` | `verify::count_lines`, `plan::query_words` | Same. `classify`/`index_blob` not ported (they need git's binary test and the store). |
| `verify.rs` | `verify.rs` | `match_by_line` is the definition; the whole-text fast path (`match_whole`) needs `find_at` from the engine and is not here. Same results, slower for literals. |
| `rank.rs` | `rank.rs` | `rank`, `page`, `groups` same. `hits` not ported (reads git and the shard). `FileMatch`/`CodeSearch` carry only what ranking uses (no `blob`, `bytes`, `commit`, `stats`, `indexed`, ids). |
| `search.rs`, `oracle.rs` | not ported | Need the store, git and syntax crates. |

### Adapters to write later

- **exo_regex → `LineMatcher`.** Compile `Pattern::expressions()` (escape `literal`
  ones; multi-line mode; case-insensitive unless `case_sensitive`) and implement
  `terms`/`is_match`. Then port the reference's `Matcher::match_whole` fast path next
  to it and the test that it equals `match_by_line`.
- **exo_regex → planner.** Nothing is needed for parity: the reference plans from the
  expression's text, and so does `regex_query`. If the engine exposes literals of its
  parsed form, map them to `plan::Needs` (`Literal`, `All` for concatenation, `OneOf`
  for alternation, `Anything` otherwise) and call `needs_query`; texts are `String`
  because trigrams are of characters, not bytes.
- **Tests owed once exo_regex exists:** `a_planned_requirement_never_rejects_a_matching_line`,
  `noise_is_read_without_panic_and_without_a_wrong_requirement`, and the two fold
  tests (`characters_the_regex_engine_equates_share_a_key`,
  `no_case_pair_reaches_outside_the_checked_set`). The last two matter most: the fold
  must be at least as coarse as the engine's case-insensitive matching, with *Rattle's*
  Unicode tables.

### Differences from FTS5 that could change search results

Verified results should not change; candidate sets and error cases do.

1. **Exact candidates.** For a well-formed query the index returns exactly the
   documents `accepts` accepts. FTS5 folded once more with SQLite's own table and could
   return extra candidates. Fewer reads, same hits.
2. **Fold tables.** Keys depend on the standard library's case tables. Rattle's may be
   from another Unicode version than Rust's; the index is right as long as index and
   query use the same binary and the fold is as coarse as the regex engine's (test
   owed, above). `FOLD_VERSION` is in every run's `kind`: bump it when either changes,
   and old runs are refused rather than misread.
3. **Adding an id that exists replaces it.** FTS5 required "not in the index".
4. **A hand-made `Tri` that is not three characters** counts as "every document"
   here; FTS5 raised an error (phrase query on `detail=none`). The planner never
   builds one.
5. **Ids are `u64`**, not SQLite's `i64` rowids.
6. **Non-UTF-8 content** is an error from `Batch::add`, not silently skipped; the
   caller classifies first, as the reference's `classify` did.
7. **Ranking arithmetic.** Scores use `f64::ln`; if Rattle's `ln` differs from Rust's
   in the last place, a score that sits on a rounding boundary at four decimals could
   differ by 0.0001 and reorder a tie. `total_cmp` is reimplemented bit for bit.
8. **Durability.** SQLite journals; this writes by rename without `fsync`.

## std APIs avoided here

Written by hand or avoided, although Rattle's library has them (corrected 2026-12-19,
checked with `grep -R`; The earlier search missed them because most of `library/{core,alloc,std}/src` is symbolic links into `library/third_party/*/` (a plain `grep -r` skips those; see CONVENTIONS.md).): `char::is_control`
(`plan::is_word_break` spells out Cc; `library/core/src/char.rt:125`), `char::to_digit`
(`char.rt:82`), `f64::total_cmp` (`rank::total_cmp`; `core/src/num/float_values.rt:27`),
`f64::clamp` (`core/src/num/partial.rt:12`), `Option::is_none_or` (`core/src/option.rt:264`),
`Ordering::then_with` (`core/src/cmp.rt:110`), `str::lines` (`verify::split_lines`;
`core/src/str/split.rt:45`). Not in Rattle: `mmap`. Not used on purpose: `read_dir` (the
`CURRENT` file names the runs), iterator adaptor chains, closures capturing `&mut`,
`dyn`, match guards, recursion without a depth bound (`plan` 32, queries 80).

Used and found in the library by name: `char::to_uppercase/to_lowercase`,
`char::from_u32`, `is_alphanumeric`, `str::from_utf8`, `f64::to_bits/round/is_finite`,
`File::open`, `Seek`/`SeekFrom`, `read_exact`, `fs::read/write/rename/remove_file`,
`Path::join/to_path_buf`, `BTreeMap`/`BTreeSet`, `sort_by`, `sort_unstable`, `dedup`,
`to_vec`, `copy_from_slice`. Assumed, not confirmed by grep (the library defines many
methods through macros): `f64::ln` as a method, `char::is_whitespace`, `len_utf8`,
`Vec::extend_from_slice`, `str::to_lowercase`, `str::contains(&str)`, `str::get(range)`,
`u128` arithmetic, `io::Error::kind`, `usize::try_from(u64)`. Tests use more of std
(`format!` widths, iterator chains, `str::lines`, `env::temp_dir`, `process::id`,
`create_dir_all`, `remove_dir_all`, `f64::total_cmp`) and may need trimming when
Rattle runs them.

## Not done

- `search.rs` (`collect`), `rank::hits`, `oracle.rs`, `index_blob`/`classify`: need
  the store, git and syntax crates.
- The regex-backed tests listed above.
- `fsync` on run files, `CURRENT` and the directory; a lock for the single writer.
- Partial merges (only "merge everything"), and a merge that streams instead of
  holding all runs in memory. `RunBuilder` also holds a batch in memory.
- A per-list checksum (see the format section).
- The workspace currently fails to load in cargo because `crates/exo_graph` has no
  `src/lib.rs` yet (another agent's stub). This crate was tested through a scratch
  workspace that has `exo_text` as its only member.

## Properties worth proving first

1. **No panic on any bytes** in `get_varint`, `get_ids`, `parse_header`, `layout`,
   `Table::parse`/`find`/`key`, `parse_run`: total functions, which is the reader's
   whole safety claim. They are loops over slices with `get` and `checked_*`.
2. **Round trip and canonicity:** `parse_run(encode_run(d)) == Ok(d)` for valid `d`,
   and `encode_run(parse_run(b)) == b` whenever `parse_run(b)` is `Ok`. Starts with
   `get_varint(put_varint(v)) == v` and `get_ids(put_ids(l)) == l` for ascending `l`.
3. **Set operations** on ascending lists equal the set operations (and stay ascending).
4. **Merge is the stack's meaning:** with `meaning` = "per document, the newest run
   that mentions it decides", `meaning([merge_runs(rs)]) == meaning(rs)`, the result
   has no tombstones, and `Stack::lookup(k)` equals the lookup in the merge.
5. **`index::index_equals_scan`** (property 1 of the brief): for well-formed `q`,
   `candidates(q) == scan(docs, q)`. Rests on `text_keys(t)` containing
   `key_of_str(s)` exactly when `fold_str(t)` contains `s`, for three-character `s`.
6. **`index::history_merges_to_canonical`** (property 2): the merged index is
   `canonical_index(final_documents(history))`, byte for byte; follows from 2, 4 and
   `RunBuilder::data` depending only on each document's final state.
7. **The planner only weakens:** `limited(q, n)` accepts every text `q` accepts, and
   `and`/`or` are the conjunction/disjunction of their parts under `accepts`.
8. `fold_char` is idempotent.
