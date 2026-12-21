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
| `src/facts.rt` | The input types (`SymFact`, `RefFact`, `DepFact`, `BlobFacts`, `TreeEntry`, `Snapshot`, `Edge`, `InputError`) and `normalise`, which sorts blobs and paths and rejects duplicates. |
| `src/text.rt` | The byte-slice helpers of the twin's `text.rs`: `join`, `child`, `split_alias`, `name_parts`, `qname_tail`, `trim` and the rest. |
| `src/world.rt` | The twin's `world.rs`: files in path order, the symbols and linked references of each, and the sorted indexes by directory, base name, name and qualified-name tail. |
| `src/imports.rt` | The twin's `imports.rs`: what each file's imports bring into scope, per language (Rust, Python, JavaScript and TypeScript, Go, Java, C and C++, C#, Ruby). |
| `src/linker.rt` | The twin's `linker.rs`: `link`, `link_normal`, `FUZZY_CAP` and the tiers. |
| `src/csr.rt` | `Primary` (the arrays that define a graph), `Graph`, `Graph::build`, `assemble`, `finish`, the derived rows and the accessors. |
| `src/queries.rt` | The twin's `queries.rs`: `definitions`, `counterparts`, `walk`, `references`, `callers`, `callees`, `ref_count`, `outline`, `symbols_in_span`, `enclosing_symbol`, `neighbours`, the map tool's readers, `normal_name`, `in_dir`, and the accessors `string_opt`, `file_by_path`, `symbol_local_id`, `site_edges`, `resolver` and `dir_name`. |
| `src/codec.rt` | `encode`, `decode`, `DecodeError`, `FORMAT_VERSION`. |
| `src/tests.rt` | Differential tests of the graph and the codec, in the Rust dialect, all `#[unconfined]`. |
| `src/linker_tests.rt` | Differential tests of the linker in every language family, and the text helpers against `str`. |
| `src/query_tests.rt` | `compare_queries`: every query asked of both graphs. |
| `src/fixtures.rt` | The twin's reference fixtures, copied for the tests. |
| `specs/Lib.antt` | `le32`, `Le32At`, and FNV-1a as `fnv`. |
| `specs/Csr.antt` | `Ascends`, `InRow`, `Has`, `Transposed`, `AllBelow`, and the packed-pair specs `key_of`, `value_of`, `Nondecreasing`, `KeysBelow`, `Splits`, `ValuesOf`. |
| `proofs/Invariants.antt` | The loop invariants and measures. |
| `proofs/Offsets.antt` | Lemmas on `Ascends`: every entry is at most the total, and entries never descend. |
| `proofs/Rows.antt` | `values_of` and `split_rows`: rows cut from sorted packed pairs. |
| `proofs/Pairs.antt` | `edge_pairs` (each edge packed as `target * 2^32 + site`) and `all_below`. |
| `proofs/Transpose.antt` | `reverse_rows` gives the transpose of the forward rows. |
| `proofs/Words.antt` | The codec round trip for one word. |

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
  - `counts` (on `Primary` only): sites and symbols each number below `2^32 - 1`, and edges at
    most `2^32 - 1`. These are the twin's limits.

  `Graph` also carries these:
  - `reverse`: `Ascends rev_off (length rev_src)`, `length rev_off = length syms + 1`, and
    `length rev_src = length fwd_dst`, which gives one reverse entry per forward edge.
  - `transposed`: `Transposed fwd_off fwd_dst rev_off rev_src`. Symbol `d` is in forward row
    `s` exactly when site `s` is in reverse row `d` (`specs.InRow`, `specs.Transposed`).
    `InRow` is membership. Together with the equal lengths above, the reverse rows hold the
    same pairs as the forward rows, with the same total count. `decode` checks, and the linker
    ensures, that no forward row names a target twice. Given that, no reverse row names a
    site twice either. The invariant does not state that, nor that each reverse row ascends.
    Both hold by construction, because the rows come from sorted words.

  Every `Primary` comes from `primary()`, and both `assemble` and `decode` call it. `primary()`
  checks the invariant at run time and returns `None` if it fails. The checks the callers already
  make imply those checks, so `None` never happens: `assemble` would map it to
  `InputError::TooLarge` and `decode` to `DecodeError::Edges`. The differential tests confirm that
  every input reaches the twin's result. `finish` proves the `Graph` fields from the `Primary`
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
- `fnv1a` computes `specs.fnv`, the FNV-1a hash of the bytes.
- `edge_pairs` gives exactly one packed word per forward edge, so `length rev_src = length fwd_dst`.
- `ascends_to(offsets, total) = true` implies `Ascends offsets total`. `all_below` likewise
  implies `AllBelow`.

## Open goals

- **Codec round trip for whole graphs.** Two statements are not proved: `decode(encode(g)) = Ok(g)`,
  and `decode(bytes) = Ok(g)` implies `encode(g) = bytes`. Each needs a functional spec of the
  whole layout: a header, ten arrays, the string text and a checksum over the body. `encode` and
  `decode` would each need loop invariants stating that spec, field by field. Only the word level
  above is proved. These tests check the graph level against the twin:
  - `a_graph_survives_encoding_and_decoding`
  - `the_layout_of_the_bytes_is_fixed`
  - `bytes_cut_short_or_changed_anywhere_agree_with_the_twin`
  - `counts_that_do_not_fit_the_length_agree_with_the_twin`
  - `a_damaged_body_with_a_good_checksum_agrees_with_the_twin`
- **`build` does not depend on input order.** `normalise` sorts blobs by `(blob, index)` and paths
  by `(path, index)`, then rejects equal keys. So the sorted lists of two permuted inputs are
  equal, and the rest of `build` sees only those lists. Proving this needs two things that do not
  exist yet:
  - a library lemma that two permutations sorted under a strict key are equal (no
    `eq_of_perm_of_sorted` in `antt/lib/src/List*`);
  - functional contracts for `normalise` and `assemble`, which today have only safety contracts.

  `the_same_input_in_any_order_builds_the_same_bytes` shuffles 200 generated inputs and checks
  that the bytes stay the same. `links_in_every_language_do_not_depend_on_input_order` does the same for
  the linker's edges and the bytes in all eight language families.
- **The derived rows other than `rev`.** The ghost invariant does not state `enc_off`/`enc_site`,
  `dep_off`/`dep_dst`, `use_off`/`use_src`, `by_name` or `file_dir`/`dir_file`. `rows_of` and
  `offsets` count with saturating guards and have no contract. The differential tests compare
  every one of them with the twin's accessors. The exception is `by_name`, which the twin keeps
  private to its crate. For `by_name`, the test checks that it ascends strictly by
  `(name id, node id)` and has one entry per symbol, so it holds every symbol exactly once. The route to proving them is the one `reverse_rows` takes:
  packed pairs, `sorted`, `split_rows` and `values_of`.
- **Ids in the records are in range.** Two things are not stated:
  - `SymRec`'s string ids and `parent`, and `SiteRec`'s string ids and `enclosing`, are each an
    id in range or `NONE` (`specs.IdOrNone`);
  - `by_name` is a permutation of the symbol ids.

  `decode` checks the first at run time (`read_syms`, `read_sites`), but no `ensures` carries
  the check out of those functions yet.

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
  same graph. The edges must be in the linker's `(src_file, src_ref)` order: one pass attaches
  them to the sites, so an edge out of that order is dropped.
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
- **`ApiFact`.** `BlobFacts.apis` holds the twin's `api` rows. Neither the linker nor the graph
  reads them.
- **Size.** The crate is about 4,800 lines of code. `csr.rt` and `queries.rt` are each near a
  thousand. If the crate grows further, split it into two crates at `csr`: the linker (`text`,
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
| `a_graph_survives_encoding_and_decoding` | Round trip, and the twin decodes the native bytes. |
| `the_layout_of_the_bytes_is_fixed` | Header fields and offsets. |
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

- No lemma that two sorted permutations under a strict order are equal. Searched with
  `grep -RnE 'pub [^ ]*(sorted|Sorted)[^ ]* *:' antt/lib/src/List* rattle/library/core/specs`.
  It finds `IsSorted` and the sort contracts, but no uniqueness lemma. Without it, order
  independence cannot be proved.
- `Permᴰ.length-eq` states `std.List.length`. Rattle's goals use native `length`, so the proofs
  use `native.List.Perm-length-eq`.
- `sort_unstable` on tuples has a contract only through the tuple's `Ord`. This crate sorts packed
  `u64` words instead, because `IsSorted` over `nat_cmp` turns directly into `Nondecreasing`.
