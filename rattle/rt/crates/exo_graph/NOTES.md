# exo_graph_rt

This is the native Rattle port of the graph core of `rattle/rust/crates/exo_graph` (issue #10).
It covers the facts, the compressed sparse rows and the binary codec. The Bazel target and crate
name are `exo_graph_rt`. The folder is `exo_graph`, so from `rattle/`:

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
| `src/csr.rt` | `Primary` (the arrays that define a graph), `Graph`, `assemble`, `finish`, the derived rows and the accessors. |
| `src/codec.rt` | `encode`, `decode`, `DecodeError`, `FORMAT_VERSION`. |
| `src/tests.rt` | Differential tests in the Rust dialect, all `#[unconfined]`. |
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
and never panics, indexes out of bounds or overflows. That includes `normalise`, `assemble`,
`finish`, `encode` and `decode`.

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
  that the bytes stay the same.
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

- **Scope.** This crate ports the graph core: facts, `normalise`, CSR assembly, the derived rows,
  the accessors and the codec. These stay in Rust, in `//rust/crates/exo_graph`:
  - the linker (`link`, `Resolver`, `FUZZY_CAP`), the queries (`definitions`, `counterparts`,
    `walk`, `references`), `imports`, `text`, `world` and `reference_rows`;
  - the accessors `string_opt`, `file_by_path`, `symbol_local_id` and `resolver`.

  `site_edges` is split into `site_targets` and `site_tiers`.
- **`Graph::build(snapshot, facts, edges)`** takes the linker's edges as an argument. The twin
  calls `link` inside `build`. The edges must be in the linker's `(src_file, src_ref)` order,
  as `exo_graph::link` returns them. One pass attaches them to the sites, as in the twin's
  `assemble`, so an edge out of that order is dropped. Each native `Edge` stores its tier as a `u8` (2 to 4) where the twin
  stores a `Resolver`. The tests convert `exo_graph::link`'s output.
- **Defensive branches.** Where the twin indexes and could panic, the native code uses `.get()` or
  saturating arithmetic with a fallback that the invariants make unreachable. The counts are
  clamped to the twin's limits: below `2^32 - 1` for files, symbols, sites and strings, and at
  most `2^32 - 1` for edges and string bytes. None of these changes a result for any input the
  twin accepts. The differential tests check that on small inputs, not at the limits themselves.
- **Size.** `csr.rt` is close to a thousand lines. If it grows further, split it at
  `finish`: the derived rows (`finish`, `reverse_rows`, `edge_pairs`, `split_rows`,
  `values_of` and the other `*_rows` functions) would move to `src/rows.rt`, and assembly and
  the accessors would stay.

## Differential tests

`src/tests.rt` builds each input with both crates and compares them:

- the encoded bytes;
- every count, row and accessor, including the `file`, `symbol` and `site` records, and each
  directory's name (`dir_file`, through the twin's `dir_name`);
- every error.

| Test | What it checks |
|---|---|
| `hand_written_inputs_build_the_twins_graph` | 6 hand-written snapshots. One uses hostile names and paths: non-ASCII, NUL, empty names, `..` and `//`. |
| `generated_inputs_build_the_twins_graph` | 200 generated snapshots (xorshift). |
| `the_same_input_in_any_order_builds_the_same_bytes` | Shuffled facts and tree entries. |
| `input_that_a_key_forbids_is_the_twins_error` | Duplicate paths, blobs and local ids. |
| `a_graph_survives_encoding_and_decoding` | Round trip, and the twin decodes the native bytes. |
| `the_layout_of_the_bytes_is_fixed` | Header fields and offsets. |
| `bytes_cut_short_or_changed_anywhere_agree_with_the_twin` | Every truncation and many byte flips. |
| `counts_that_do_not_fit_the_length_agree_with_the_twin` | Header counts against the body length. |
| `a_damaged_body_with_a_good_checksum_agrees_with_the_twin` | Changes resealed with a valid checksum. |
| `none_is_the_largest_word` | `NONE = u32::MAX`. |
| `every_reference_fixture_builds_the_twins_graph` | The twin's 19 reference fixtures, each also decoded and re-encoded. |

`src/fixtures.rt` is a copy of the twin's `reference_rows.rs`, which is private to that crate.
The copy drops only the `#[rustfmt::skip]` attributes, because Rattle does not parse them. The
crate's rule sets `const_eval = True` for these constants. The tests do not cover edges that a caller passes out of the linker's
order, because the twin's `build` never takes edges.

## Library gaps

- No lemma that two sorted permutations under a strict order are equal. Searched with
  `grep -RnE 'pub [^ ]*(sorted|Sorted)[^ ]* *:' antt/lib/src/List* rattle/library/core/specs`.
  It finds `IsSorted` and the sort contracts, but no uniqueness lemma. Without it, order
  independence cannot be proved.
- `Permᴰ.length-eq` states `std.List.length`. Rattle's goals use native `length`, so the proofs
  use `native.List.Perm-length-eq`.
- `sort_unstable` on tuples has a contract only through the tuple's `Ord`. This crate sorts packed
  `u64` words instead, because `IsSorted` over `nat_cmp` turns directly into `Nondecreasing`.
