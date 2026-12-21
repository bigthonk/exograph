# exo_graph_rt

This is the native Rattle port of `rattle/rust/crates/exo_graph` (issue #10), module for module:
the facts, the linker (with its world, imports and text helpers), the compressed sparse rows,
the queries and the binary codec. The Bazel target and crate name are `exo_graph_rt`. The folder
is `exo_graph`, so from `rattle/`:

```
bazel build //rt/crates/exo_graph:exo_graph_rt          # proves the crate
bazel test  //rt/crates/exo_graph:exo_graph_rt_test     # differential tests against the twin
bazel run   //rt/crates/exo_graph:exo_graph_rt.dev      # rechecks only what changed
```

The only dependency is `@rattle//library/std`. Tests link `//rust/crates/exo_graph` through
`test_deps`.

## Layout

| File | What it holds |
|---|---|
| `src/facts.rt` | The input types (`SymFact`, `RefFact`, `DepFact`, `BlobFacts`, `TreeEntry`, `Snapshot`, `Edge`, `InputError`) and `normalise`, which sorts blobs and paths and rejects duplicates, with its helpers (`order_by_id`, `in_order`, `normal_blob`, `slot_of`) and `order_free`, a proof-only function stating that order does not matter. |
| `src/text.rt` | The byte-slice helpers of the twin's `text.rs`: `join`, `child`, `split_alias`, `name_parts`, `qname_tail`, `trim` and the rest. |
| `src/world.rt` | The twin's `world.rs`: files in path order, the symbols and linked references of each, and the sorted indexes by directory, base name, name and qualified-name tail. |
| `src/imports.rt` | The twin's `imports.rs`: what each file's imports bring into scope, per language (Rust, Python, JavaScript and TypeScript, Go, Java, C and C++, C#, Ruby). |
| `src/linker.rt` | The twin's `linker.rs`: `link`, `link_normal`, `FUZZY_CAP` and the tiers. |
| `src/csr.rt` | `Primary` (the arrays that define a graph), `Graph`, `Graph::build`, `assemble`, `finish`, the derived rows and the accessors. |
| `src/queries.rt` | The twin's `queries.rs`: `definitions`, `counterparts`, `walk`, `references`, `callers`, `callees`, `ref_count`, `outline`, `symbols_in_span`, `enclosing_symbol`, `neighbours`, the map tool's readers, `normal_name`, `in_dir`, and the accessors `string_opt`, `file_by_path`, `symbol_local_id`, `site_edges`, `resolver` and `dir_name`. |
| `src/codec.rt` | `encode`, `decode`, `DecodeError`, `FORMAT_VERSION`, and `round_trip`, which states `decode(encode(g)) = Ok(g)`. |
| `src/tests.rt` | Differential tests of the graph and the codec, in the Rust dialect, all `#[unconfined]`. |
| `src/linker_tests.rt` | Differential tests of the linker in every language family, and the text helpers against `str`. |
| `src/query_tests.rt` | `compare_queries`: every query asked of both graphs. |
| `src/fixtures.rt` | The twin's reference fixtures, copied for the tests. |
| `specs/Lib.antt` | `le32`, `Le32At`, FNV-1a as `fnv`, and the codec's layout: `put32`, `put64`, `put_each`, `clamp32`, `header`, `layout` and `sealed`. |
| `specs/Csr.antt` | `Ascends`, `InRow`, `Has`, `Transposed`, `AllBelow`, `IdOrNone`, `Each`, `field_of`, `Joins` (an edge joins two files), `RowsAscend`, and the packed-pair specs `key_of`, `value_of`, `Nondecreasing`, `Ascending`, `KeysBelow`, `ValuesBelow`, `Splits`, `ValuesOf`; the strings and directories `string_spec`, `dir_spec`, `dir_of_file`, `TextBefore`, `Covers`, `DirsNamed`; what `decode` checks, `StringsAscend`, `PathsAscend`, `SymBlocks`, `SiteBlocks`, `TiersOk`, and all of it with the ranges and `Ascends` as `Valid`; what `normalise` gives, `OrderOf`, `Picked`, `SortedRel`, `Distinct`, `KeySorted`, `KeyPrefix`, `SlotOf`, `same_opt`, and the input relations `SameElems` and `SameUpTo`. |
| `proofs/Invariants.antt` | The loop invariants and measures. |
| `proofs/Offsets.antt` | Lemmas on `Ascends`: every entry is at most the total, and entries never descend. |
| `proofs/Rows.antt` | `values_of` and `split_rows`: rows cut from sorted packed pairs. |
| `proofs/Pairs.antt` | `edge_pairs` (each edge packed as `target * 2^32 + site`) and `all_below`. |
| `proofs/Transpose.antt` | `reverse_rows` gives the transpose of the forward rows. |
| `proofs/Packed.antt` | Rows cut from a sorted permutation of any packed pairs (`into_row`, `out_of_row`, `values_below`), and `enclosing_rows`. |
| `proofs/Derived.antt` | `by_name` holds each symbol once, and the bounds of the directory tables. |
| `proofs/Dirs.antt` | `string_at`, `dir_of`, `same_text`, `files_by_dir` and `directories`: each file's directory, the directories numbered in name order, and `dir_file[d]` the smallest file of `d`. |
| `proofs/Files.antt` | `file_pairs` and `distinct`: the file pairs an edge joins, each once. `file_rows`: `dep` holds exactly those pairs, each row ascends strictly, and `use` is its transpose. |
| `proofs/Unique.antt` | `csr_unique`: rows that ascend strictly are fixed by what they hold. List lemmas on `Memᴰ`, `Nodup` and `Distinct` (`distinct_perm`, `ascending_of`). |
| `proofs/Pinned.antt` | The order inside the derived rows: the packed words each builder sorts are distinct, so the reverse, enclosing and `use` rows ascend strictly, and `by_name` ascends by `(name, node)`. |
| `proofs/Free.antt` | `derived_free`: two graphs with the same ten arrays, whose forward rows ascend strictly, are equal. |
| `proofs/Normal.antt` | `order_by_id`, `in_order`, `normal_blob`, `slot_of` and `normalise`: the accepted lists, sorted and matched to the input. The uniqueness lemmas (`strict_unique`, `sorted_rel_unique`, `keysorted_unique`, `prefix_unique`, `slot_unique`) and `order_free`. |
| `proofs/Ids.antt` | `files_ok`, `syms_ok` and `sites_ok`: the ids checks `primary()` makes. |
| `proofs/Checks.antt` | The other checks `primary()` and `decode` share: `strings_ascend`, `paths_ascend`, `sym_blocks`, `site_blocks`, `targets_ok` and `tiers_ok` return true exactly when their spec holds (for `targets_ok`, given the premises its callers have). |
| `proofs/Order.antt` | `sorted-unique`: two sorted permutations of a list of words are equal; so are the rows and values cut from them. |
| `proofs/Words.antt` | The codec round trip for one word. |
| `proofs/Codec.antt` | `encode` writes `sealed (layout …)` of its graph, and the bytes `decode` accepts are `sealed (layout …)` of the graph it returns. The list lemmas `put_step`, `put_each_snoc`, `put_more`, `of_gets_from`, `take_snoc`, `take4` and `split_take`. |
| `proofs/Complete.antt` | `decode` accepts the bytes of every `Valid` graph and gives back its ten arrays: the prefix and writer lemmas (`Pre`, `stage`, `each_inj`, `put32_inj`), `chain` (every prefix of `sealed (layout …)`), and one answer per early return of `decode`. The answers were written from a step list by a throwaway script, so each repeats the reads before its return. |

## Proved

The proved build exits 0. Every function outside the tests is `#[total]`, so each one ends
and never panics, indexes out of bounds or overflows. That includes `normalise`, `link`, every
per-language import rule, `assemble`, `finish`, every query, `encode` and `decode`. Every loop
has a measure in `proofs/Invariants.antt`: the walks are bounded by their limits and by the bit
set of symbols seen, and the twin's open `loop`s that climb a path are bounded by the path's
length (see Differences).

- **Decode is total.** `decode` is `#[total]` on any `&[u8]`. Bytes that are corrupt, cut short or
  inconsistent give `Err(DecodeError::…)` and never a panic.
- **The CSR invariant, as ghost fields.** Both `Primary` and `Graph` carry these:
  - `forward`: `Ascends fwd_off (length fwd_dst)`, which means the offsets start at 0, never
    descend and end at the edge count. Also `length fwd_off = length sites + 1`, every
    `fwd_dst` is below `length syms`, and there is one tier in `fwd_res` per edge.
  - `tables`: `str_off` ascends to the length of `str_text`. `file_sym` and `file_site` ascend to
    the symbol and site counts, and each holds one entry more than there are files.
  - `counts`: files, sites and symbols each number below `2^32 - 1`, and edges at most
    `2^32 - 1`. These are the twin's limits.
  - `ids`: every id in a record is in range. A file's `path` is a string and its `lang` a
    string or `NONE`. A symbol's `file` is a file, its `parent` a symbol or `NONE`, its `kind`,
    `name` and `qname` strings and its `signature` a string or `NONE` (`specs.IdOrNone`). A
    site's `file` is a file, its `enclosing` a symbol or `NONE`, and its `kind` and `name`
    strings. The twin's `decode` checks each of these or something stronger: the string ids
    with `id_ok` and `id_or_none_ok`, a record's `file` by equality with the file being read,
    and `parent` and `enclosing` as `NONE` or one of that file's own symbols. The invariant
    states only the weaker, global ranges.
  - `checked`: what else `decode` checks. There are fewer than `2^32` string offsets and text
    bytes. Each string is cut on character boundaries and comes strictly after the one before
    it in byte order (`specs.StringsAscend`). Paths ascend strictly (`PathsAscend`). Each
    file's block of symbols names that file, and a symbol's parent is `NONE` or in the same
    block (`SymBlocks`). Likewise for sites and their enclosing symbols, and the sites of a
    file ascend strictly by `local_id` (`SiteBlocks`). Each forward row ascends strictly
    (`RowsAscend`), and every tier is 2, 3 or 4 (`TiersOk`).

  `Graph` also carries these:
  - `reverse`: `Ascends rev_off (length rev_src)`, `length rev_off = length syms + 1`, and
    `length rev_src = length fwd_dst`, which gives one reverse entry per forward edge.
  - `transposed`: `Transposed fwd_off fwd_dst rev_off rev_src`. Symbol `d` is in forward row
    `s` exactly when site `s` is in reverse row `d` (`specs.InRow`, `specs.Transposed`).
    `InRow` is membership. Together with the equal lengths above, the reverse rows hold the
    same pairs as the forward rows, with the same total count. `decode` checks, and the linker
    ensures, that no forward row names a target twice. Given that, no reverse row names a
    site twice either. `pinned` states that each reverse row ascends strictly whenever each
    forward row does.
  - `enclosing`: `enc_off` has one entry more than there are symbols and ascends to the
    length of `enc_site`, every entry of `enc_site` is a site, and site `s` is in row `d`
    exactly when its `enclosing` field is `d` (and `d` is a symbol).
  - `names`: `by_name` has one entry per symbol, each is a symbol, and every symbol is in it.
    So it holds each symbol exactly once: it is a permutation of the symbol ids.
  - `files`: `dep_off` and `use_off` each have one entry more than there are files and ascend
    to the lengths of `dep_dst` and `use_src`, every entry of those is a file, and
    `Transposed dep_off dep_dst use_off use_src`: file `g` is in row `f` of `dep` exactly
    when `f` is in row `g` of `use`. And what `dep` holds: `g` is in row `f` exactly when
    `specs.Joins … f g`, that is, some edge goes from a site whose `file` is `f` to a symbol
    whose `file` is `g`, and `f ≠ g`. Each `dep` row ascends strictly (`specs.RowsAscend`), so
    it names each file once. Through the transpose, `use` row `g` holds exactly the files `f`
    that join `g`.
  - `dirs`: `file_dir` has one entry per file, `dir_file` is no longer than the list of files,
    every entry of `dir_file` is a file, and every entry of `file_dir` is a directory. And what
    they mean (`specs.DirsNamed`): with `dir f` the directory of file `f`'s path
    (`specs.dir_of_file`: the string `str_off[path]..str_off[path + 1]` as `string_at` reads
    it, cut before its last `/`, or empty), `file_dir[f] = file_dir[g]` exactly when
    `dir f = dir g`, and `file_dir[f] < file_dir[g]` exactly when `dir f` comes first in byte
    order (`text_cmp`). `dir_file[d]` is a file whose `file_dir` is `d`. So the directories are
    numbered in name order, one number per distinct directory.
  - `pinned`: the order inside the derived rows and the file chosen for each directory. Each
    enclosing and `use` row ascends strictly, and so does each reverse row when each forward
    row does (`specs.RowsAscend`). `by_name` ascends strictly by `name * 2^32 + node`
    (`specs.NameBefore`). `dir_file[d]` is the smallest file of directory `d`.

  All of these state content as well as shape.

  `finish` proves these from the contracts of `reverse_rows`, `enclosing_rows`, `by_name`,
  `file_rows` and `directories`. `enclosing_rows` and `file_rows` build their rows the way `reverse_rows` does:
  packed words, `sorted`, `split_rows`, `values_of`. `proofs/Packed.antt` proves that route once
  for any list of pairs and applies it to `enclosing_rows`; `Files.antt` applies it to
  `file_rows`. `by_name` keeps only the values of its sorted `(name, node)` words
  (`proofs/Derived.antt`).

  Every `Primary` comes from `primary()`, and both `assemble` and `decode` call it. `primary()`
  checks the invariant at run time, including every id (`files_ok`, `syms_ok`, `sites_ok`) and
  `checked` (the same check functions `decode` calls: `strings_ascend`, `paths_ascend`,
  `sym_blocks`, `site_blocks`, `targets_ok`, `tiers_ok`), and returns `None` if it fails.
  `assemble` maps `None` to `InputError::TooLarge`, and `decode` maps it to
  `DecodeError::Edges`. In `decode`, `None` never happens, because `decode` first makes each
  of these checks itself with the same functions. This is proved for the bytes of every
  `Valid` graph (decode's `complete` clause) and argued for other bytes. In `Graph::build`,
  `None` never happens either, which is argued:
  - `normalise` rejects duplicate paths and sorts them;
  - `all_strings` sorts the strings and drops repeats;
  - `assemble` builds each file's blocks in file order, with `local_id`s ascending;
  - the linker sorts its edges and keeps one per pair, so each site's targets ascend
    strictly, and its tiers are 2 to 4.

  `build_with_edges` takes its edges from the caller. If they break that last point (within
  one site, targets that repeat or descend, or a tier outside 2 to 4), it returns `TooLarge`.
  Before `checked`, it built a graph that `decode` refuses. The differential tests confirm
  that every input reaches the twin's result. `finish` proves the `Graph` fields from the `Primary`
  fields and the contract of `reverse_rows`.
- **Forward and reverse rows are transposes.** `reverse_rows` packs every edge as
  `target * 2^32 + site` (`edge_pairs`), sorts the packed words (`sorted`: `Nondecreasing` and
  `Perm`), cuts rows where the target changes (`split_rows`: `Ascends` and `Splits`) and takes the
  sites (`values_of`). The proof covers both directions:
  - An edge `s → d` packs to a word in the list (`edge_pairs`). The permutation moves it to some
    place `j` of the sorted list (`moves_to`). `Splits` puts `j` inside row `d`.
  - Place `j` in row `d` holds a word whose key is `d` (by `Splits` on both bounds) and whose
    value is `s` (`ValuesOf`). The inverse permutation leads back to a packed edge, and
    `edge_pairs`'s soundness clause gives `InRow fwd_off fwd_dst s d`.

  As a check that the proof does real work, swapping target and site in `edge_pairs` makes the
  build fail: `omega` finds a counterexample in `proofs/Pairs.antt`.
- **The codec round trip, one word at a time, in both directions.**
  - `put_u32` appends exactly `le32 value`.
  - `read_u32`, clause `written`: if the bytes at `at` are `le32 v` with `v < 2^32`, it returns
    `Ok(v)`.
  - `read_u32`, clause `read`: if it returns `Ok(v)`, the four bytes at `at` are `le32 v` and `at`
    moved on by 4.
  - `word_at` (`proofs/Words.antt`): after any prefix, the bytes `put_u32` wrote are where
    `read_u32` reads them (`Le32At (front ++ le32 v ++ back) (length front) v`).

  So reading a written word gives it back, and writing a read word gives the same bytes.
- **The bytes of a whole graph, and what `decode` accepts.** `specs.layout` spells out the
  format as a chain of appends: the header (`"EXOGRAPH"`, version 1, six counts), then each
  array in turn, each record field by field (`put32`, `put64`, `put_each`), and `specs.sealed`
  adds the FNV-1a checksum of everything before it. The counts are `clamp32` of the lengths:
  the length itself when it is below `NONE`, `NONE` otherwise. Five come from `Graph`'s count
  accessors, which ensure exactly that; the text length goes through `clamp`, which does too.
  - `encode(graph)` returns `sealed (layout …)` of `graph`'s ten arrays (`proofs/Codec.antt`).
  - When `decode(bytes)` returns `Ok(g)`, `bytes` is `sealed (layout …)` of `g`'s ten arrays,
    the same expression. So re-encoding any graph `decode` accepts gives back the very bytes it
    read: each graph has one encoding, and two different byte strings never decode to the same
    graph.

  The read side rests on clauses of the form "the bytes up to the new `at` are the bytes up to
  the old `at` with this appended": `read_u32` (`took`), `read_u64`, `read_u32s`, `read_bytes`,
  `read_files`, `read_syms` and `read_sites`. `is_magic` gives the eight magic bytes, `primary` and `finish`
  keep the ten arrays, and the counts are tied to the lengths through the checks `decode`
  makes (the length of each array it reads, and the last entry of `file_sym` and `file_site`,
  which `Primary`'s invariant ties to the number of symbols and sites).

  Planted bugs fail the proved build: the symbol and site counts swapped in `decode`'s clause,
  and the checksum taken one array early in `encode`'s proof.
- **The order of the pairs does not matter** (`proofs/Order.antt`). `sorted-unique`: two
  `Nondecreasing` lists that are permutations of each other are equal. `rows_unique` and
  `values_unique`: the cut that `Splits` describes and the values that `ValuesOf` describes are
  unique. Together, `packed_rows_order_free`: two lists of packed pairs that are permutations
  of each other give the same rows and values through `sorted`, `split_rows` and `values_of`,
  whatever order they came in. This covers the reverse, enclosing and file rows and `by_name`
  (`packed_values_order_free`). The lemma follows exo_search's `sorted-unique`, restated for
  `ℕ`; on `ℕ`, `≤` is antisymmetric, so no tie-break is needed.
- **What `normalise` accepts, and that order does not matter.** When `normalise` returns
  `Ok(n)`:
  - `n.blobs[0]` is the empty slot: blob 0, no facts.
  - The rest of `n.blobs` lists one blob per element of `facts`, in strictly ascending `blob`
    (`specs.SortedRel`), and no two elements of `facts` share a `blob` (`specs.Distinct`). Each
    is matched to its fact: the same `blob`; its `refs` and `deps` are the fact's, each once, in
    strictly ascending `local_id`, and no two of the fact's share a `local_id`
    (`specs.KeySorted`); its `syms` are the fact's symbols whose `local_id`s are `0, 1, …` up
    to the first missing one, each at the place its `local_id` names, and no two of the fact's
    symbols share a `local_id` (`specs.KeyPrefix`).
  - `n.files` lists one file per tree entry, in strictly ascending path (`text_cmp`), and no
    two entries share a path. Each file has its entry's path, blob and language, and its slot
    is the place in `n.blobs` (from 1) of the blob with its `blob`, or 0 when there is none
    (`specs.SlotOf`, from `slot_of`'s contract).

  The helpers: `order_by_id` returns the places of the ids by ascending id, each once
  (`specs.OrderOf`), or `None` when two ids are equal. `in_order` picks the items in that
  order (`specs.Picked`). `normal_blob` turns that into `KeySorted` and `KeyPrefix`.

  `order_free` (a function with an empty body that nothing calls) then proves that these
  clauses fix `n`. Two inputs whose entry lists hold the same elements (`specs.SameElems`), and
  whose fact lists pair up blob by blob with the same `blob` and the same elements in `syms`,
  `refs` and `deps` (`specs.SameUpTo`), give equal `Normal`s when both are accepted. Its
  first two `requires` relate the inputs as above; the other ten are `normalise`'s five
  `ensures`, once for each input and its result. The proof rests on
  `strict_unique`: two lists that are strictly ascending under a strict order and hold the same
  elements are equal. `prefix_unique`, `slot_unique` and `same_opt_unique` cover the symbol
  prefix, the slot and the language.

  `Graph::build`, `link` and `build_with_edges` pass only that `Normal` to `link_normal` and
  `assemble`, so two accepted inputs that differ only in the order of their lists build the
  same graph and the same edges. This last step is argued rather than proved: calls are
  opaque to proofs, so no clause can say that two calls with equal arguments return equal
  results.

  Planted bugs fail the proved build: a reversed blob order in `normalise`'s clause,
  `slot_of` returning 1 for a missing blob, a `blob` off by one in `normal_blob`'s clause, and a
  non-strict blob order in one of `order_free`'s requires.
- **The derived rows are fixed by the ten arrays** (`derived_free` in `csr.rt`,
  `proofs/Free.antt`). Two graphs with the same ten arrays, whose forward rows ascend strictly,
  are equal: all 21 fields. The forward condition is the one `decode` checks at run time
  (`targets_ok`), and it is in `Graph`'s `checked`. `round_trip` uses this (below).
  - `csr_unique` (`proofs/Unique.antt`): two sets of rows with the same number of rows, each
    `Ascends` to its values and each row ascending strictly, that hold the same `InRow` pairs
    are equal, offsets and values. It is applied to the reverse rows (both transpose the same
    forward rows), the enclosing rows (both hold the sites by `enclosing`), `dep` (both hold
    `Joins`) and `use` (both transpose `dep`).
  - `by_name`: both hold every symbol and ascend strictly by `(name, node)`, so
    `strict_unique` makes them equal.
  - `dir_file`: both ascend strictly by directory name, and each holds the smallest file of
    each directory, so each holds the other's entries and `strict_unique` makes them equal.
    `file_dir` follows from `DirsNamed`.

  The builders prove the order (`proofs/Pinned.antt`; the loop invariants behind it are
  answered in `Pairs.antt`, `Packed.antt` and `Derived.antt`, and `directories` in
  `Dirs.antt`). The words each one sorts are distinct:
  `edge_pairs` keeps each pair at its edge's place in `fwd_dst`, so two equal pairs would
  repeat a target within a forward row; `enclosed_pairs` pushes one pair per site, in site
  order; the `use` words are the `dep` words turned round, which loses nothing below `2^32`;
  `named_pairs` holds one word per node. A sorted permutation of distinct words ascends strictly
  (`distinct_perm`, `ascending_of`), and so do the rows cut from it (`rows_ascend`).
  `directories` keeps, for each new directory, the first file in `files_by_dir`'s order, which
  sorts by directory name and then by file (the sort's tie order, which the default tactic
  proves as `TextBefore x.0 y.0 ⊎ x.1 ≤ y.1`).

  Planted bugs fail the proved build: `RowsAscend` of the forward rows weakened to `Ascends` in
  `derived_free`'s requires, and `dir_file`'s minimality weakened to `f ≤ g + 1` in `pinned`.
- **`decode(encode(g)) = Ok(g)` for every graph** (`round_trip` in `codec.rt`,
  `proofs/Complete.antt`). `round_trip(g)` returns `decode(encode(g))` and ensures
  `result ≡ Ok g.now`. Every graph `build` (or `decode`) makes is a `Graph`, so this covers
  them all. It rests on three steps:
  - `decodable(g)` (`csr.rt`): a `Graph`'s ten arrays are `specs.Valid`, which is exactly what
    `decode` checks: the count ranges, `Ascends` of the three offset tables, `StringsAscend`,
    UTF-8 text, the id ranges, `PathsAscend`, `SymBlocks`, `SiteBlocks`, `RowsAscend` and
    `TiersOk`. It follows from the invariant (`tables`, `forward`, `counts`, `ids`, `checked`) and
    from the text being a `String`. The default tactic proves it.
  - `decode`'s `complete` clause: for any `g` with `Valid` arrays, `decode` of
    `sealed (layout …)` of them returns `Ok(h)` with the same ten arrays. In
    `proofs/Complete.antt`, each early return of `decode` is shown not to happen on those bytes.
    `chain` lists every prefix of the bytes (`Pre`: `take (length p) xs ≡ p`). `stage` then
    follows each read. The bytes up to the old `at` were the prefix before this array. The read
    wrote what it returned after them, and the bytes there are the graph's array written after
    the same prefix. The writers are injective at a fixed width (`each_inj`, from
    `put32_inj`), so what was read is the graph's array. Each check's own `complete` clause,
    fed `Valid`, then gives `true`. Each read has a `complete` clause (it returns `Ok` when the
    bytes are long enough), which `fits` feeds. `expected_len` and `is_magic` gained exact
    clauses, and the checksum is unique by `put64_inj`. The last return needs `primary()`'s
    `complete` clause: `Valid` arrays give `Some`.
  - `derived_free`: `h` and `g` share the ten arrays and `g`'s forward rows ascend strictly,
    so `h ≡ g`.

  For this, `decode` reads each part before it checks it, and both `decode` and `primary()`
  call the same check functions (`strings_ascend`, `paths_ascend`, `sym_blocks`,
  `site_blocks`, `targets_ok`, `tiers_ok`, `files_ok`, `syms_ok`, `sites_ok`). Each has a
  soundness clause and a `complete` clause, answered in `proofs/Checks.antt` and
  `proofs/Ids.antt` where the default tactic leaves goals. `targets_ok`'s clauses carry the
  premises its callers have: its soundness needs at most one offset more than there are sites,
  and its completeness needs the targets to be symbols. The errors are
  unchanged. Every read is in bounds once the length check has passed, so reading first moves
  no error earlier. The differential tests (every truncation, byte flip and resealed change)
  confirm that `decode` still returns the twin's error. `compare` runs `round_trip` on every
  graph it builds.

  Planted bugs fail the proved build: an extra `return Err(Edges)` in `decode` when there are
  exactly 7 edges (the `complete` goal at that return is left unproved), and `round_trip`
  without the call to `decodable`.
- `fnv1a` computes `specs.fnv`, the FNV-1a hash of the bytes.
- `edge_pairs` gives exactly one packed word per forward edge, so `length rev_src = length fwd_dst`.
- `ascends_to(offsets, total) = true` implies `Ascends offsets total`. `all_below` likewise
  implies `AllBelow`.

## Open goals

- **Order independence beyond accepted inputs.** `order_free` covers two inputs that are both
  accepted. Two points are open:
  - Which error comes back can depend on the order, as it does in the twin. Of two entries with
    the same path, the one sorted first is counted before the duplicate is seen: if only its
    blob takes the symbol count past `LIMIT`, one order gives `TooLarge` and the other
    `DuplicatePath`. Of two facts with the same blob, the one sorted first goes through
    `normal_blob` before the duplicate is seen: if only it has a reserved `doc_start` or a
    repeated `local_id`, one order gives `Reserved` or `DuplicateLocalId` and the other
    `DuplicateBlob`. Only `Ok` results are order free. Making the error independent of the
    order is not cheap here. The native code returns the twin's error on every input, and the
    differential tests check that error. To change it, the twin (`rattle/rust/crates/exo_graph`,
    outside this crate) would have to check for duplicates before it counts or normalises.
    Proving it would also need `Err` contracts on `normalise`.
  - That one ordering is accepted exactly when another is. Under `SameElems` this is false: a
    symbol listed twice is `DuplicateLocalId`, listed once it is accepted. Under a permutation it
    holds, but stating it needs contracts for the `Err` cases, which `normalise` does not have.

  `the_same_input_in_any_order_builds_the_same_bytes` shuffles the hand-written inputs and 40
  generated ones, five times each, and checks that the bytes stay the same. `links_in_every_language_do_not_depend_on_input_order` does the same for
  the linker's edges and the bytes in all eight language families.
## Differences from the twin

- **Small enums are numbers.** The twin's private `Family`, `Kind` and `RefKind` are `u8`
  constants in `world.rt` (`FAMILY_*`, `KIND_*`, `REF_*`). A definition (`Def`) is the word
  `file * 2 ^ 32 + local`, so sorting definitions orders them by path and file order exactly as
  the twin's derived `Ord` on `(file, local)` does. This keeps the code to `u8` and `u64`
  comparisons, which the default tactic proves without derived-`Ord` goals.
- **A resolver is its tier.** The twin's public `Resolver` enum is the tier `u8` (2 import, 3
  unique name, 4 fuzzy) in `Edge.tier`, `WalkEdge.resolver`, `site_edges` and `resolver()`;
  `tier_label` gives the twin's `label()` text. The tests compare each with `Resolver::tier()`.
- **`Graph::build(snapshot, facts)`** links and builds, as the twin's does. `build_with_edges`
  also takes edges found elsewhere, which the tests use to check that the twin's edges give the
  same graph. The edges must be as `link` returns them. One pass attaches them to the sites
  in `(src_file, src_ref)` order, so an edge out of that order is dropped, and so is an edge
  whose `dst_sym` is not a symbol of `dst_file`. Within a site, the
  targets must ascend strictly, and every tier must be 2 to 4. Otherwise `build_with_edges`
  returns `InputError::TooLarge` rather than a graph `decode` would refuse.
- **Bounded loops.** Where the twin climbs a path with an open `loop` (`rust_src_root`,
  Python's roots) or reads a `ByLine` until it is empty (`definitions`, `counterparts`,
  `edges_at`), the native loop also stops after one more round than the path has bytes or the
  list has nodes. Each round shortens the path or reads a node, so the bound never decides.
  `go_package_files` tests `start < len - 1` for the twin's `start + 1 < len`.
- **Defensive branches.** Where the twin indexes and could panic, the native code uses `.get()` or
  saturating arithmetic with a fallback that the invariants make unreachable. The counts are
  clamped to the twin's limits: below `2^32 - 1` for files, symbols, sites and strings, and at
  most `2^32 - 1` for edges and string bytes. `DirEdge.files` saturates. None of these changes a
  result for any input the twin accepts. The differential tests check that on small inputs, not
  at the limits themselves.
- **Rows from packed words.** `enclosing_rows`, `by_name` and `file_rows` sort packed `u64` words
  `key * 2^32 + value` where the twin sorts `(u32, u32)` tuples; the order is the same.
  `enclosing_rows` keeps the sites whose `enclosing` is below the symbol count, where the twin
  keeps those whose `enclosing` is not `NONE`. The `ids` invariant makes every `enclosing` a
  symbol or `NONE`, so the two tests keep the same sites. `file_pairs` indexes `sites[s]` and
  `syms[fwd_dst[at]]` directly, as the twin does; the `forward` invariant keeps both in bounds,
  and `ids` makes each `.file` a file. (Before the `ids` invariant, the native loop also tested
  both files against the file count, and `distinct` stopped at `2^32 - 1` pairs.)

  `primary()` also checks that there are fewer than `2^32 - 1` files. Both callers already
  ensure that: `decode` rejects `NONE` as a count, and `normalise` stops at `LIMIT`.
- **Directory names compared as bytes.** `directories` tests `!same_text(a, b)`, which compares
  `a.as_bytes()` with `b.as_bytes()`, where the twin tests `a != b` on `&str`. Two strings are
  equal exactly when their bytes are, so the result is the same; the bytes have a contract
  (Library gaps).
- **`ApiFact`.** `BlobFacts.apis` holds the twin's `api` rows. Neither the linker nor the graph
  reads them.
- **Size.** The crate is about 6,150 lines of code outside the tests and fixtures, and about
  7,700 lines of specs and proofs. Of those, about 1,550 are the generated answers in
  `proofs/Complete.antt`, after its 315 lines of lemmas. `csr.rt` (1,480 lines) and
  `queries.rt` (1,060) are the largest. If the crate grows further, split it into two crates at `csr`: the linker (`text`,
  `world`, `imports`, `linker`) depends only on `facts`, and the graph, queries and codec need
  only `link_normal` from it. Within `csr.rt`, the derived rows (`finish`, `reverse_rows`,
  `edge_pairs`, `split_rows`, `values_of` and the other `*_rows` functions) would move to
  `src/rows.rt`.

## Differential tests

Each input is built by both crates. `compare` (`src/tests.rt`) checks:

- the native linker's edges against `exo_graph::link`, edge for edge and in order;
- the encoded bytes, and that `build_with_edges` with the twin's edges gives the same bytes;
- every count, row and accessor, including the `file`, `symbol` and `site` records, and each
  directory's name;
- every error.

`compare_all` adds `compare_queries` (`src/query_tests.rt`): `string_opt`, `file_by_path`,
`dir_name`, `outline`, `symbols_in_span`, `enclosing_symbol`, `file_dependencies` and
`file_dependents` with several limits, `top_files` for every directory, `dir_dependencies`,
`site_edges` and `resolver` for every site, `definitions` for every symbol's name and qualified
name (as written with `.`, `::` and spaces, with and without kinds and limits), and from each
start node `symbol_local_id`, `counterparts`, `ref_count`, `references`, `callers` and
`callees` at several depths and limits, and `neighbours` at several hops and caps, then walks
from every node at once.

| Test | What it checks |
|---|---|
| `hand_written_inputs_build_the_twins_graph` | 6 hand-written snapshots, with all queries. One uses hostile names and paths: non-ASCII, NUL, empty names, `..` and `//`. |
| `generated_inputs_build_the_twins_graph` | 200 generated Python and Rust snapshots (xorshift), with all queries. |
| `generated_inputs_in_every_language_link_as_the_twin_does` | 320 generated trees across the eight language families, with manifests (`Cargo.toml`, `go.mod`, `package.json`) and imports of each shape the rules read, with all queries. |
| `the_twins_hand_written_linker_inputs_link_as_the_twin_does` | The inputs of the twin's own linker and query tests (kinds, qualified names, `self` calls, crates by package name, Go paths without `go.mod`, re-exports followed and not followed, files without a language), and inputs added to reach every rule the generated trees miss: a JS tree of rewrites (`.js`, `.cjs`, `.mjs`), extensions, `index` files, npm packages entered by `index`, `src/index`, `lib/index` and a subpath, `default as` and `* as` imports, and a relative path that climbs above the root; Java top-level and `com.acme.*` imports; Ruby root files (with a decoy that the tail search would also find); Rust `src` without a manifest, imported from a nested file; Python `src` roots; C headers with six definitions; and a re-export hub of 70 files past `FOLLOW_FILES`. Each added input was checked by planting the bug it targets and seeing this test fail. |
| `hostile_names_and_paths_link_as_the_twin_does` | The twin's hostile-names input: 50 odd names as symbols, references and packages in 12 languages and paths. |
| `a_wide_hop_walks_as_the_twin_does` | More callers than `MAX_FRONTIER`: walks and neighbours at every interesting limit. |
| `counterparts_are_capped_as_the_twin_caps_them` | More definitions of one C prototype than `MAX_COUNTERPARTS`. |
| `links_in_every_language_do_not_depend_on_input_order` | 48 multi-language trees, each shuffled 4 times. |
| `the_same_input_in_any_order_builds_the_same_bytes` | Shuffled facts and tree entries. |
| `input_that_a_key_forbids_is_the_twins_error` | Duplicate paths, blobs and local ids. |
| `a_graph_survives_encoding_and_decoding` | Round trip, and the twin decodes the native bytes. With every other `compare` test, `round_trip` on each graph built. |
| `the_layout_of_the_bytes_is_fixed` | Header fields and offsets. |
| `handed_edges_that_break_the_linkers_order_are_refused` | `build_with_edges` with a repeated target or a tier of 5 returns `TooLarge`. The linker's own edges build a graph that `round_trip` gives back. |
| `bytes_cut_short_or_changed_anywhere_agree_with_the_twin` | Every truncation and many byte flips. |
| `counts_that_do_not_fit_the_length_agree_with_the_twin` | Header counts against the body length. |
| `a_damaged_body_with_a_good_checksum_agrees_with_the_twin` | Changes resealed with a valid checksum. |
| `name_and_directory_helpers_agree_with_the_twin` | `normal_name` and `in_dir` on odd names and directories. |
| `text_helpers_agree_with_str` | The twin's `text.rs` tests: splitting, trimming and `starts_like_a_variable` against `str`. |
| `none_is_the_largest_word` | `NONE = u32::MAX`. |
| `every_reference_fixture_builds_the_twins_graph` | The twin's 19 reference fixtures, with all queries, each also decoded and re-encoded. |

`src/fixtures.rt` is a copy of the twin's `reference_rows.rs`, which is private to that crate.
The copy drops only the `#[rustfmt::skip]` attributes, because Rattle does not parse them. The
crate's rule sets `const_eval = True` for these constants. The twin's private `text` helpers
are tested against `str`, as the twin's own tests do. The twin's `Unicode` tables are rustc's
and Rattle's are version 17, so `starts_like_a_variable` could differ on letters added since;
the tests use none.

## Library gaps

- No lemma that two sorted permutations are equal. Searched with
  `grep -RnE 'pub [^ ]*(sorted|Sorted)[^ ]* *:' antt/lib/src/List* rattle/library/core/specs`.
  It finds `IsSorted` and the sort contracts, but no uniqueness lemma. `proofs/Order.antt` proves
  one for `ℕ` under `Nondecreasing` (`sorted-unique`), following exo_search's, and
  `proofs/Normal.antt` one for any strict order and lists with the same elements
  (`strict_unique`).
- `Permᴰ.length-eq` states `std.List.length`. Rattle's goals use native `length`, so the proofs
  use `native.List.Perm-length-eq`.
- `sort_unstable` on tuples has a contract only through the tuple's derived `Ord`. The default
  tactic does turn it into the lexicographic order for a tuple of words (a probe on
  `(u64, usize)` proved `x.0 < y.0 ⊎ (x.0 ≡ y.0 × x.1 ≤ y.1)` with no answer), but this crate
  sorts packed `u64` words where it can, because `IsSorted` over `nat_cmp` turns directly into
  `Nondecreasing` and the lemmas of `proofs/Packed.antt` apply. For `(&str, u32)`
  (`files_by_dir`) the default tactic likewise gives the byte order of the strings
  (`text_cmp x.0 y.0 ≢ Greater`) with no answer.
- `hlevel` does not prove `IsProp (a < b)` on `ℕ` by itself; `hlevel (le_prop)` does.
- No lemma that a list of length `n` whose places `0 … n-1` hold known values equals the list
  of those values, nor that `take e xs` is `take s xs` followed by `drop s (take e xs)` when
  `s ≤ e`. `proofs/Codec.antt` proves both (`of_gets_from`, `split_take`); `decode` needs the first for
  its counts and for each symbol and site record it reads as a run of words.
- `==` on `&str` has no contract a proof can use: the default tactic proves neither direction of
  `a == b ↔ a.now ≡ b.now`. Comparing `as_bytes()` does have one, through
  `Lemmas.Text.Pattern.same_bytes`, so `directories` compares neighbouring directories with
  `same_text`, which does that, and so does `normalise` for neighbouring paths.
- The default tactic proves no loop that grows a `Vec` by `push` under a clause about every
  element (`(i v) → get_elem? xs i ≡ Some v → …`). Those loops are answered by hand with
  `pushed` (`proofs/Derived.antt`) and `pushed_at` (`proofs/Pairs.antt`).
