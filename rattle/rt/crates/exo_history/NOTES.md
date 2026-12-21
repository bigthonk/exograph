# exo_history_rt

The native Rattle rewrite of the commit graph of `//rust/crates/exo_history` (issue #10):
how a tracked ref's commits are read, numbered and walked. It is written in plain
Rattle (`.rt`) with contracts, AnTT specs and proofs. Its crate and Bazel target are
`exo_history_rt`, so that its differential tests can link the Rust twin beside it.

## What is ported

| This crate | The twin | What |
| --- | --- | --- |
| `source.rt`: `Source`, `SourceCommit`, `first_parent_chain`, `ancestors`, `Error` | `source.rs` | The commits of a repository, and the two walks over them |
| `ingest.rt`: `build`, `extend`, `RefStats` | `ingest.rs` | Numbering: the chain, the commits each chain commit brings in, `by_oid` |
| `graph.rt`: `Graph`, `CommitRow` | `model.rs` (`Index`) | The commit rows: id, parents, committer time; the chain; `by_oid` |
| `lookup.rt`: `Lookup` | `lookup.rs` | `chain_ord` and `by_time` |
| `walk.rt`: `Range`, `Walk`, `reached` | `query.rs` | The walks of a range, with cursors |
| `order.rt`, `oid.rt` | `Vec::sort_by`, `exo_git::Oid` | The three orders, binary insertion, ids |
| `gitload.rt`: `load`, `from_git`, `to_git` | `gitsource.rs` (commits) | Reading the commits from a repository on disk with `exo_git` |

Not ported: the rows that are not about the commit graph (strings, authors, subjects,
changes, symbols, touches, contribution signals, notes), the codec, and the queries
built on the walks (`log`, `blame`, `activity`, ...). `CommitRow` keeps the three
fields the walks read.

## What is proved

`bazel build //rt/crates/exo_history:exo_history_rt` proves all of the following. No
goal is left open, and nothing uses `proved = False`, `unproved` or an axiom.

- **Every walk ends, on any input.** Every function in `oid`, `order`, `source`,
  `graph`, `ingest`, `lookup` and `walk` is `#[total]`: no panic, and every loop has a
  measure (`proofs/Invariants.antt`) that the proof shows falls on each pass. Nothing
  assumes the graph is a DAG: the source can hold cycles, commits that are their own
  parents, repeated or missing parents and repeated ids, and the graph's fields can
  hold anything. The measures:
  - the depth-first walks (`ancestors`, `reached`, `ingest::ensure`) mark a commit when
    they push it, by its position: `length stack + unseen flags`, where `unseen` counts
    the clear flags (lemma `unseen_set`: setting a clear flag leaves one fewer);
  - `first_parent_chain` marks each commit it passes: `unseen seen`. A commit met twice
    is the twin's error `commit {oid} is its own ancestor`;
  - a walk off the chain (`own_chain`) stops at the length of the graph, as the twin's
    does; `Walk::next` moves one position along a list each pass
    (`next + (length seqs + length by_time - at)`); the binary searches halve `hi - lo`.
  Plain Rattle makes every `+`, `-`, cast and index a proof obligation, so nothing
  overflows or reads out of bounds either. Commit numbers are `u32`, as in the twin:
  past 2^32 commits `build` says so (`too_many`).
- **The orders are total and leave no ties.** `order::compare` is proved equal to
  `specs.Order.compare`: `NewestFirst` is committer time descending, `OldestFirst`
  time ascending, `ById` neither; then id ascending (bytes, so that the order is
  `exo_git::Oid`'s derived `Ord`: `oid_cmp` is proved to be `text_cmp` on the 33 bytes);
  then commit number. Facts `compare_total` (each is a total order) and `compare_equal`
  (only a number ties with itself).
- **The lookups are sorted, with each commit once.** `order::sorted_range` returns the
  numbers `0..count` strictly sorted by an order (`sorted`, `members`, `size`), by
  binary insertion (`place`, `insert_sorted`, `insert_new`, each with a functional
  contract). `build` and `extend` promise that `by_oid` is strictly sorted `ById` and
  holds exactly the numbers of the graph's commits; `Lookup::new` promises the same of
  `by_time` and `NewestFirst`.
- **The order is determined by the rows alone.** `proofs/Facts.antt` proves
  `sorted_unique` (two lists strictly sorted by a total order, with the same members,
  are equal) and its instance `determined`: two lists that meet those `sorted` and
  `members` clauses for the same rows are one list. So `by_oid` and `by_time` do not
  depend on how the commits came in, on hash order, or on which pushes built the graph;
  the twin's stable `sort_by` gives the same list, since its ties go by number too.
  Rattle functions have no hidden state, so every walk, which reads only the graph, the
  lookup and the source, is a function of them.
- **The walks keep their bookkeeping consistent:** `push_parents`, `push_missing` and
  `mark_parents` keep the flags' length and do not raise the measure; `insert_commit`
  and `ensure` only add rows; `extend`'s chain loop keeps `i ≤ length chain`.

## Not proved

- **The walks' results have no functional spec.** Which commits `ensure` numbers in
  which order, what `Walk::next` yields for a range, and what `first_parent_chain` and
  `ancestors` return are not tied to a spec; they are proved to end and to be safe, and
  the differential tests check them against the twin (see Tests). A spec of
  reachability in AnTT (the least set closed under parents) and of the numbering would
  be the next step; the walks' invariants would then say "the flags are what the
  stack's commits reach, plus what is marked".
- **`extend` equals `build`** is the twin's documented promise. It is checked by the
  tests (after every build, to every other head), not proved.
- **`Walk` yields each commit at most once** is not a contract. Tested.
- **`gitload`** reads a repository through `exo_git`, a crate whose root is a `.rs` file,
  so its functions are `#[unconfined]` and promise memory safety only. Its loop ends
  in practice (each id is visited once, and there are at most `limit`), but that is not
  proved. Everything it hands on is checked by the `#[total]` code.
- **The tests are proved safe only.** `src/tests.rt` and `src/differential.rt` are in the
  Rust dialect, and the differential tests are `#[unconfined]` because they call the
  twin.

## Deliberate differences from the twin

The differential tests check that these give the same results on the same inputs.

- **`Source` is a list, not a trait.** The twin reads commits on demand through its
  `Source` trait (git on disk, or `MemRepo`). Here a `Source` holds the commits up front,
  sorted by id, and finds them by binary search; `gitload::load` reads the commits a
  head reaches from disk into one. A repeated id keeps its first commit.
  Missing commits read as `not_found` with the message `no commit {oid}`, as `MemRepo`
  words it (`RepoSource` passes on `exo_git`'s message).
- **No hash sets.** The twin's `HashSet<Oid>` and `HashMap<Oid, u32>` are flags by
  position in the source (`Vec<bool>`) and sorted lists searched by halving, so the
  walks' measures are counts of clear flags.
- **Sorting by binary insertion.** The twin sorts with `sort_by` and `sort_unstable`.
  Here every sorted list is built by `insert_sorted`/`insert_new` into a list that is
  sorted at each step, which is what the proofs reason about. That is O(n log n)
  comparisons but O(n²) element moves; `std` has no verified O(n log n) sort yet (see
  Library gaps). `extend` re-sorts all of `by_oid` rather than merging the new numbers in.
- **Ids are 33 bytes.** `Oid` is the 32 bytes padded with zeros and then the kind (0 for
  SHA-1, 1 for SHA-256), so that byte order is `exo_git::Oid`'s derived `Ord`.
- **`Walk` is one struct** with a mode and the fields of all three of the twin's
  `Order` variants, so that `next`'s measure can name them.
- **`RefStats` has no `skipped`**: it counts commits whose changes were not read, and
  changes are not ported.

## Tests

`bazel test //rt/crates/exo_history:exo_history_rt_test` runs 17 tests:

- `src/tests.rt` (12): the twin's story graph (`tests_mem.rs`) with its rows, chain,
  `by_oid`, `chain_ord` and `by_time` spelled out; the log in both orders, with pages of
  two by cursor, `at`, and expired cursors; ranges by `since` and `until` on and off the
  chain, and bounds that are not commits or not indexed; a history whose branch starts
  at a missing parent; `extend` along the chain, as a rewrite, and to the same head;
  ids and hex. Hostile graphs: a first-parent cycle and a commit that is its own first
  parent (`internal`, named), a cycle through a second parent (ends; walks and
  `reached` from every commit), repeated ids, repeated and missing parents, empty
  sources and graphs, and 60 random graphs of 12 commits with random parents among all
  of them (cycles, self-parents, ties) built from every head.
- `src/differential.rt` (5): one list of commits through this crate and through
  `//rust/crates/exo_history` (`test_deps`), the twin reading it with `TwinSource`, an
  implementation of its `Source` trait. For each history, from every id (every commit,
  every parent, and two ids that are nowhere): `first_parent_chain` with three stops
  and `ancestors`; then `build`, comparing every row, parent, the chain, `by_oid`,
  `chain_ord`, `by_time`, `ord_of`, `commit_seq`, `parents_of` and `reached` from every
  number, and errors by code and message; then the walks of 27 ranges (3 fixed, 24
  random `since`/`until`/`after`/`at`/`first_parent`/`merges`) and every commit as an
  `after` and an `at` cursor both ways, results and errors; then `extend` from six
  builds to eight heads, against the twin and against `build`. The corpus: the story
  with and without `b1`, 40 random DAGs of 3 to 32 commits grown as the twin's
  `random_history` grows them (branches, merges, a skewed clock), 40 random hostile
  graphs, a history where every commit has the same time, a first-parent cycle, a
  cycle through merges, self-parents, repeated ids and the empty history. Also ids to
  `exo_git` and back, and `oid_cmp` against `exo_git::Oid`'s `Ord`.

Planting a bug in the walk (`> 1` parents for a merge made `> 2`) fails 8 of the 17,
4 of them differential.

## Library gaps

- **No verified sort in `std`.** An O(n log n) `sort_by` with a contract (sorted, a
  permutation) would replace the binary insertions in `order.rt`.
- **Slice `get` is opaque to the default tactic** (it gives a `Gets` fact that the
  proofs could not use), so the code indexes after an explicit bound check.
- **`==` on `core::cmp::Ordering` is opaque**, so comparisons are `match`es.
- **No `Hash` for Rust-dialect types in confined code**: `HashSet<exo_git::Oid>` is
  refused in `gitload`, which keeps a sorted list of ids instead.

## Proof layout

- `specs/Order.antt`: the orders (`compare`, `by_id`, `stamp_at`), `Sorted` (strict, by
  positions) and `mem`.
- `specs/Graph.antt`: `stamps_of`, the stamps of a graph's rows. `specs/Walks.antt`:
  `unseen`.
- `proofs/Facts.antt`: the orders are total with no ties (`compare_total`,
  `compare_equal`); members of appended, sliced and inserted lists; `sorted_insert`
  and `absent` (the steps of binary insertion); `unseen_set`; `sorted_unique` and
  `determined`.
- `proofs/Invariants.antt`: the invariant and measure of every loop.
- `proofs/Lib.antt`: the default tactic, and the answers it leaves: the binary search
  in `place` and the clauses of `insert_sorted`, `insert_new`, `holds_at` and `stamp_at`.

## Size and build time

| Part | Files | Lines | Without blanks and comments |
| --- | --- | ---: | ---: |
| Code | `src/` (9 files, tests aside) | 1,500 | 1,192 |
| Specs | `specs/*.antt` | 70 | 46 |
| Proofs | `proofs/*.antt` | 546 | 456 |
| Tests | `src/tests.rt`, `src/differential.rt` | 911 | 781 |

On a warm Bazel cache, with `--local_resources=cpu=4`, a change to one module re-checks
the crate in 6 to 9 s (`bazel build`, critical path), and `bazel test` builds and checks
the test harness in about 40 to 50 s and runs the 17 tests in 0.3 s. A `.dev` run takes
2 to 9 s.
