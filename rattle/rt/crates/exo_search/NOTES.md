# exo_search_rt

The native Rattle rewrite of `//rust/crates/exo_search` (issue #10): the code path of
the `search` tool. A query becomes expressions and a trigram requirement, the index
gives candidate contents, each candidate is checked line by line, and the verified
lines are tied to symbols, ordered, paged and grouped as the twin does. The crate and
Bazel target are `exo_search_rt`, so that its differential tests can link the Rust twin
beside it.

## Layout

The pure parts are in plain Rattle, total and with contracts. Matching, the needle,
and the text types come from `exo_regex_rt` and `exo_text_rt`, which are plain and
confined. Indexing a commit comes from `exo_code_rt`. The parts that drive
`exo_code_rt` and the remaining Rust-dialect crates (`exo_git`, `exo_graph`, whose
roots are `.rs` files, so calling them is unconfined) are in the Rust dialect and are
`#[partial]` and `#[unconfined]`.

`exo_git` and `exo_graph` stay the Rust twins, because `exo_code_rt` is built on them:
its `BlobSource` and `index_commit` take the Rust `exo_git`'s `Oid` and `Repo`, and its
`build` returns the Rust `exo_graph`'s `Graph`. `exo_git_rt::Oid` is a different type
with no `Ord`, so `RepoSource`'s `BTreeMap<Oid, Vec<u8>>` would not type-check against
it either. Both move when `exo_code_rt` moves onto `exo_git_rt` and `exo_graph_rt`.
The twin's `exo_search` still takes the Rust `exo_code`'s `Inputs` and `BlobSource`,
so the tests build the twin's inputs with the twin's own `update` over the same files
(`testkit::twin_inputs`) and compare them with ours on everything the search reads
(`same_inputs`: files, contents, facts, and each content's size, lines, class and
language; not the manifest and parse fields).

| File | Holds | Dialect |
|---|---|---|
| `query.rt` | query words, expressions, the argument rules, `SearchError`, `PatternError` | plain, total |
| `glob.rt` | `PathGlob`, the `path` filter | plain, total |
| `needle.rt` | `Needle`: substring search with simple case folding | plain, total |
| `lines.rt` | lines of a text, the whole-text pass of a literal | plain, total |
| `places.rt` | which symbol a line is in, membership, the definition line, file order | plain, total |
| `order.rt` | paging, the served order of hits and groups | plain, total |
| `required.rt` | the shortest required literal, and the better of two sets | plain, total |
| `matcher.rt` | `Matcher`: the compiled pattern over `exo_regex_rt` | plain; matching total, compiling partial |
| `index.rt` | `CodeIndex`, `text_batch`, `memory_index` | Rust, unconfined |
| `collect.rt` | `collect`: candidates, verification, symbols | Rust, unconfined |
| `hits.rt` | `search`: order, page, hits, groups | Rust, unconfined |
| `repo.rt` | `open_search`, `sync_text_dir`, `RepoSource` | Rust, unconfined |

The shell files call the plain modules for every decision they make (the expressions,
the needle pass, which symbol a line is in, file order, the served order, paging, and
which required-literal set to keep), so those decisions carry the proofs.

## What is proved

`bazel build //rt/crates/exo_search:exo_search_rt` proves all of the following. No goal
is left open, no contract was weakened to close one, and nothing uses `proved = False`,
`unproved` or an axiom.

- **Totality of the plain modules, and so of query parsing.** The crate is `#![total]`.
  In the plain modules no function panics, every loop ends (each `while` and `for` has a
  measure or an invariant in `proofs/Invariants.antt`) and every `+`, `-`, `*`, cast,
  index and slice is a proof obligation, so nothing overflows and **nothing reads out of
  bounds** on any input. That covers parsing a query (`query_words`, `expressions`,
  `validate_args`, `PatternError::message`, `PathGlob::new`, `Needle::of_spellings`) and
  every lookup in the text: `Needle::find`/`matches_at`, `next_line`, `line_start`,
  `needle_pass`, `symbol_around`, `definition_line_of`, `segment_match`.
- **Query parsing.** `expressions` succeeds only on a query of at most 4096 bytes and
  gives 1 to 64 expressions (`ok`). `validate_args` accepts only a non-empty query, a
  limit from 1 to 200 and a path that is not empty and at most 1024 characters (`ok`),
  and accepts every such call without a path (`complete`). `char_count` is
  `specs.char_count` (the bytes that do not continue a UTF-8 character).
- **Lookups stay in bounds.** `Needle::find` returns a position from `from` to the end of
  the text; `next_line` gives `start ≤ end ≤ next ≤ len` and `start < next`, or `None` at
  the end; `line_start(bytes, at) ≤ at`; `count_line_feeds ≤ len` (and is `specs.lf_count`); `symbol_around` gives
  an index of the spans whose span holds the line; `position` gives an index below the
  length of its list; `definition_line_of` stays in the symbol's lines; `dense_ranks` and
  `path_order` give one entry per input and `group_order` at most one per key.
- **Paths.** `segments` gives only segments that are not empty and not `.`
  (`specs.Segments`). `segment_match` is `specs.seg_match`: `*` matches any run of bytes,
  and every other byte matches itself. `PathGlob::new` stores `specs.collapse` of the
  pattern segments, and `PathGlob::matches` is `specs.glob_match_pat`: the collapsed
  pattern matches the path, or a leading run of its segments, by the recursive
  definition `glob_go`. `path_glob_match` is the same definition on the pattern text.
- **Required literals.** `weakest` is `specs.shortest` (0 on an empty set, otherwise the
  length of the shortest string). `keep_better` leaves `specs.kept`: the candidate when
  there was no set yet, or when its shortest string is longer, or equally long and the
  set has fewer strings. The loop starts `least` at `usize::MAX`, written in the
  invariant as `18446744073709551615`, the same 64-bit value the other contracts of
  this `x86_64-linux` crate use.
- **Pages.** `page(items, offset, limit)` is `specs.page` (the items from
  `min offset len` to `min (start + limit) len`), and its flag says whether items are
  left after the page.
- **Ranking is deterministic.** A hit's place in the served order is a `RankKey`
  (`worse = u64::MAX - total_key(share)`, then the file's dense (repository, path) rank,
  the line, and the raw index), built by `rank_key` (proved field by field, with
  `total_key` proved to be `specs.total_key` of the float's bits, the monotone map from
  IEEE-754 total order to `u64`). `sort_keys` is proved to give a permutation of its keys
  (`permutes`) that is sorted by the lexicographic order `specs.key_le` (`sorted`), and
  that **it is the only sorted permutation** (`determined`): any other list that is a
  permutation of the keys and is sorted is equal to it. The theorem behind it is
  `sorted-unique` in `proofs/Order.antt` (sorted lists that are permutations of each
  other are equal, by the antisymmetry of `key_le`). So the order cannot depend on the
  sort algorithm or on the order of the candidates, and the differential tests check
  that it is the twin's.
- **Matching is total.** `match_text`, `terms_matching`, `line_pass`, `required_pass`,
  `whole_pass`, `regex_literal`, `required_literals` and `Needle::new` are total.
  `Matcher::terms` is the number of compiled expressions, and `literal_terms` is at
  most that. `terms_matching` returns at most the number of expressions.
- **Every expression of a match found a line.** On `Some`, `match_text` returns one
  `term_lines` count per expression, and every count is at least 1
  (`specs.AllPositive`): a text that some expression does not match gives `None`.
- **The whole-text passes report lines the text has, with the term's bit.**
  `whole_pass` (a regular expression) and `needle_pass` (a literal) keep what `found`
  held (`keeps`). Every pair they add (`lines`, `specs.FoundFrom`) carries the term's
  bit and the number `specs.line_of text p` for some `p`: one more than the line feeds
  before byte `p` (`specs.lf_count`), capped at `u32::MAX` as the matcher stores it.
  For `whole_pass`, `p` is a character boundary (`specs.IsBoundary`); for
  `needle_pass`, `p ≤ length text`. That is all the clause states. Every line start is
  such a `p`, so a pass that pushed `(1, bit)` would satisfy it too. What it rules out
  is a number outside 1 to the text's line feeds plus one (`p = length text` is
  allowed, so after a final line feed that is one past the last line `str::lines`
  gives). The clause
  cannot say which line, because it cannot name the match (see "Not proved"). The
  proof takes `p` from the match start (`find_at_with`'s `boundaries` contract, or
  `Needle::find`'s bounds). It carries the line count exactly through both loops:
  `count_line_feeds` is proved to be `specs.lf_count`, and the jump to the next line
  adds exactly the one line feed it steps over (`proofs/Lines.antt`). A planted
  off-by-one in either count fails the build, because the loop invariants tie `line`
  to `lf_count`; the clause alone would not exclude every off-by-one.
- **Smaller facts:** `byte_weight ≤ 200`, `saturating_u32` is `min n (2^32 - 1)`,
  `Needle::len`/`is_empty`, `line_pass` and `required_pass` only add to `found`,
  `settle` and `falses` keep the row lengths that `PathGlob::matches` indexes with.

## Not proved (open goals)

- **Functional correctness of needle search and word breaks.** `Needle::find` is proved
  in bounds, not proved to find the first match; `query_words` has no spec of word
  breaks. The differential tests compare them with the twin.
- **Which lines a pattern matches is the engine's word.** `exo_regex_rt` has no spec
  of what a pattern matches: `is_match_with` has no contract, and `find_at_with`'s
  contract gives only where a match lies (`start ≤ m.start ≤ m.end ≤ length text`, on
  character boundaries), not that the pattern matches there or that no earlier match
  was skipped. So no contract here ties a reported line to a match: `whole_pass`'s
  clause says only that each number is `line_of` some boundary (the proof uses the
  match start, the clause cannot say so), and nothing shows it finds every matching
  line. `line_pass` and `required_pass` decide each line
  with `is_match_with` and prove only that `found` grows; their line numbers are not
  tied to `specs.line_of` (that would need a spec of `next_line`'s line ends).
  `match_text` sorts and merges the pairs into `TextMatch::lines`; that every merged
  line is one the passes reported is not carried through the sort and merge, and
  that a pass adds its lines in ascending order is tested, not proved. That a regex
  term matches the lines `exo_regex_rt` matches is checked by the owed tests: every
  generated expression that compiles, on every line, against the twin's independent
  Rust `exo_regex` engine (and both engines refuse the same expressions). The fast
  path is checked against the engine through `terms_matching` on every line in the
  noise test, and for single-literal expressions in the planner test. The differential tests also check it,
  comparing `match_text` with the twin's on the Rust engine.
- **Compiling stays partial.** `Matcher::new` and `with_options` print a refused
  pattern with `exo_regex_rt::Error`'s `Display`. That impl is in `exo_regex_rt`'s
  Rust-dialect `error.rt` and is not marked total, so it may panic as far as a proof
  can see. The tests require the reference's message byte for
  byte, so `regex_error_text`, `new` and `with_options` are `#[partial]`. Matching
  does not print an error and is total.
- **The shell is proved safe only, not correct.** `index.rt`, `collect.rt`,
  `hits.rt` and `repo.rt` are in the Rust dialect: their arithmetic and indexing are
  checked at run time, and they have no contracts. A spec of `search` as a whole
  (candidates → verified lines → order → page) would need contracts on `exo_code_rt`'s
  indexing and on `exo_git`, which is still a Rust crate. `repo.rt` also opens files and a git
  repository, which those twins still own.
- **`score_share`** is in the Rust dialect, since it is float arithmetic (`f64` division
  and rounding to four places) that the plain dialect does not model; the tests compare it
  with the twin bit for bit.
- **`group_order` and `dense_ranks`** are proved in bounds and the right length, not
  proved sorted; the group order is checked against the twin.

## Deliberate differences from the twin

All give the same results on the same inputs; the differential tests check it.

- `segment_match` matches a glob segment by dynamic programming over rows (proved equal
  to `specs.seg_match`) where the twin backtracks.
- `Needle` adds its anchor weights and offsets with `saturating_add`, `query_words`
  advances its offset with `saturating_add`: these cannot overflow for texts that fit in
  memory, and saturating makes it provable.
- The served order is one sort of `RankKey`s with the derived `Ord`, where the twin sorts
  hits with a comparison closure on (share, repository, path, line, index); the
  (repository, path) pair becomes a dense rank first (`dense_ranks`). The tests compare
  the orders on 400 searches made to tie.
- `collect` orders files with `path_order` (a sort of indices by path) instead of the
  twin's `sort_by` closure; `group_counts` uses `group_order` (count descending, then key
  by bytes, then index).
- Types that hold Rust-crate values have hand-written `Debug` impls (see the gaps below);
  `CodeIndex<S>` is `Debug` when `S` is, and shows its inputs by their sizes, since
  `exo_code_rt::Inputs` has no `Debug`. `RepoError` and `RepoSearch` do the same.
  `Matcher` has no `Debug` (the twin's derives one): `Regex::fmt` is not total, so a
  derive is refused, and nothing prints a matcher.

## Tests

`bazel test //rt/crates/exo_search:exo_search_rt_test` runs 48 tests:

- 33 tests ported from the twin (`tests/fixture.rt`, `tests/matcher.rt`,
  `tests/owed.rt`, `tests/glob.rt`, with `tests/testkit.rt`), run against this crate,
  including `the_index_directory_follows_commits`. The twin's cargo-only
  `tests/repo.rs` (`this_repository_at_head`) is not ported: it finds the checkout
  from `CARGO_MANIFEST_DIR`, and a bazel test runs in the runfiles tree, which has
  no `.git`. The differential test below writes its own repository instead.
- 15 differential tests (`tests/differential.rt`) that run the same inputs through this
  crate and through `//rust/crates/exo_search` (`test_deps`) and compare every field of
  every result and error. This crate's `Pattern`, `MemSource` and ranked rows are
  `exo_text_rt`'s, and the twin's are the Rust `exo_text` types, so the differential
  tests copy fields across that split before they compare:
  - `searches_of_the_corpus_agree`: every query of a generated corpus (literal, words,
    regex, case-sensitive or not), with and without the literal fast path, in pages of
    200 up to 2000 hits, detailed, and grouped by path, language, kind and repository
    (more than 600 searches);
  - `filters_pages_and_refusals_agree`: path, language, symbol-kind and repository
    filters, small pages, offsets past the end, and refusals, on the code fixture (with
    symbols, a graph and references) and on the corpus;
  - `the_order_and_the_groups_agree`: 400 generated searches built to tie (equal
    scores, repeated repositories and paths that sort against their indices, lines out of
    order) through `order` and `group_counts` by each grouping, and the corpus's collected
    hits through `collect` and `order`;
  - `score_shares_agree`: `score_share` on every pair of 18 edge values (zeros, NaN,
    infinities, the smallest normal and the largest value), bit for bit;
  - `path_globs_agree`: every pattern of up to three levels of 11 parts (`**`, `*`,
    `*.rs`, `.`, empty, multi-byte…) against every path of up to three levels of 8 names,
    and `segment_match` on every pair of words of up to 5 letters over `a`, `b`, `*`;
  - `needles_agree`: 3000 random literals, case-sensitive or not, `find` from every
    position (and `usize::MAX`) of random texts over 22 characters with case partners,
    line breaks and multi-byte forms;
  - `the_argument_rules_agree`, `compiled_patterns_agree` (query words, expressions,
    `Matcher`, `match_text`, `terms_matching`, `regex_literal`, `required_literals`),
    `pages_agree`, `text_batches_agree`, `annotations_agree`;
  - `unreadable_contents_fail_alike`: four contents of the corpus gone in turn, every
    query with and without the fast path, so that searches fail with the twin's error.
  - `text_directories_agree`: `sync_text_dir` of this crate and of the twin, on the same
    contents, give the same stats, run counts and search answers. A second commit
    drops the last copy of a content, so `removed` is compared, and a search after
    that commit agrees. With `max_runs` 2 the second commit leaves two runs. A third
    commit takes the count past `max_runs`, both sides merge to one run, and a search
    after the merge agrees. Syncing that commit again adds nothing and removes
    nothing. A path that is a file fails on both with the same IO reason once the
    path is set aside (the two directories differ, and the message starts with the
    path);
  - `repo_open_errors_agree`: a missing repository fails `open_repo` and `open_search`
    on both, with the same `Display` and `Debug` of the `Git` error;
  - `repo_search_of_a_checkout_agrees`: the test writes a small git repository (loose
    objects, stored zlib) and opens it. `open_search` and `RepoSource` agree on every
    field of the build, the cache, a cleared cache, and a search of HEAD. The twin's
    `RepoSearch` has no `Debug`; this crate's hand-written one names the struct and
    writes `index` and `built`. The opened indexes agree on the repository id, the
    commit inputs and the graph. The repository holds loose objects and one nested
    tree. It is not a packfile, and no annotated tag is resolved. The cache keeps
    nothing at budget 0 and stops when the budget is full. A content past
    `DEFAULT_MAX_TEXT_BYTES` is read through a source whose budget still has room,
    and it is not kept. After a kept content's object file is removed, `size` and
    `read` still answer from the cache. A fresh source cannot size or read that
    id, and the two error strings agree. An unknown revision and a commit the
    repository does not have fail on both with the same `Display` and `Debug`. A
    text directory whose `CURRENT` file is not an index fails on both with the
    same `Display` and `Debug` of the `Index` error. These branches are not
    reached by a test: the sum in `checked_add` cannot overflow on contents that
    fit in memory; `sync_text_dir` fails its later `index`, `commit` or `merge`
    only if the directory changes under it; `open_search` sets `graph` to `None`
    only when `exo_code_rt::build` fails, which this fixture does not; and
    `BuildStats.failed` stays empty on the repository path, because every text
    content of the fixture can be read. Each test names its directories with the
    process id and removes only those.
  Errors are compared by code, field, message and `Display`.

## Proof layout

- `specs/Lib.antt`: `Segment`/`Segments`, `char_count`, `page_start`/`page_end`/`page`,
  `total_key`, and the served order `key_leb`/`key_le`/`KeysSorted`.
- `specs/Glob.antt`: `seg_match`, `split_segments`, `split_ok`, `bytes_of_refs`,
  `kept_one`, `collapse`, `collapse_snoc`, `glob_go`, `glob_match`, `glob_match_pat`,
  `glob_exact`, `settled`, `falses`, `apply_step`, `step_upto`, `step_row`,
  `row_from`, `row_after`, `any_flag`, `glob_from`, and `reading_ok`. The row is what
  `PathGlob::matches` keeps.
- `specs/Required.antt`: `shortest`, `prefers` and `kept`.
- `proofs/Invariants.antt`: invariants and measures of the loops of `glob`, `lines`,
  `needle`, `query`, `order`, `places`, `required` and `matcher`.
- `proofs/Order.antt`: `key_le-refl`, `key_le-antisym`, `sorted-tail`, `head-least`,
  `heads-equal`, `sorted-unique`.
- `proofs/Glob.antt`: the flag row means the recursive glob, and a finished reading
  equals `glob_go`.
- `proofs/Lib.antt`: lemmas `segments-snoc` and `char_count-le`, the default tactic,
  the answers for `PathGlob::matches`, `weakest`, and `sort_keys`' `determined` clause.

## Library gaps and surprises

- A `derive(Debug)` on a type with a field from a Rust-dialect crate "may do any IO", so
  in a `#![total]` crate it does not build; `#[partial]` on the type fixes it for
  derived impls but is refused on a generic struct with no derives (`CodeIndex<S>`), and
  `#[unconfined]` is not accepted on a type at all (on a `Copy` type it gave an
  unrelated `false ≡ true` error). Hand-written `Debug` impls marked
  `#[partial] #[unconfined]` work; `core::fmt` is not in scope there, `std::fmt` is.
- `.rt` files reject invisible characters such as U+200D even inside string literals;
  the ported test uses `\u{200D}`.
- `ghost { … }` imports are per file, not per crate.
- `&str` elements are `str-RefStr-Value`, not lists, so specs over a `Vec<&str>` go
  through `get_elem?` and `.now`.
- The index of `std.List.get_elem?_of_mem` is `std.Nat.ℕ`, which does not unify with the
  prelude's `ℕ` used by `native.List.get_elem?`; `moves_to` from
  `Rattle.core.specs.Lemmas.Lists` (on `Permᴰ`) avoids it.
- For truncation elimination (`Perm` is a truncated `Permᴰ`), the order is stated with a
  `Bool` (`key_leb … ≡ true`), which is a proposition.
- A crate whose root is plain Rattle does not print a panic message, so a failed
  `assert!` in a dialect test exits 132 with empty stderr.
- `RepoSource` and `RepoError` hold values whose drop may do IO, so each is
  `#[partial] #[derive(Drop)]`.
- A contract cannot name `Regex::is_match_with` or `find_at_with`: the spec of
  `Regex` exposes only the fields `pattern` and `program`.
- `Error`'s `Display` (Rust-dialect, not marked total) may panic as far as a proof sees, so
  `format!("{error}")` is not total. `Term` cannot derive `Debug` for the same
  reason: `Regex::fmt` may panic or loop.
- A loop invariant of a `MutValue` names the current list as `.old`. `.now` is the
  field of a `RefValue`.

## Build

From `rattle/`: `bazel build //rt/crates/exo_search:exo_search_rt` proves the crate,
`bazel test //rt/crates/exo_search:exo_search_rt_test` runs the tests, and
`bazel run //rt/crates/exo_search:exo_search_rt.dev` rechecks only what changed.

The proved build after the matcher move onto `exo_regex_rt` took 13 s with the disk
cache warm. The test target took 37 s, and the tests ran in 11 s.
