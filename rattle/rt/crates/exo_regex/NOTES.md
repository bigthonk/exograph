# exo_regex_rt

The native Rattle rewrite of `rust/crates/exo_regex` (issue #10): the same regular
expressions, the same matches, the same error text, built only by Rattle. The Bazel
target and crate name are `exo_regex_rt`, so that the differential tests can link the
Rust-dialect twin `//rust/crates/exo_regex` beside it.

The twin's `NOTES.md` describes the syntax, the differences from the `regex` crate, the
limits and the speed; all of it holds here unchanged. This file says what is different:
which parts are plain Rattle with contracts, what is proved, and what is not.

## Layout

The crate mixes the two dialects, as Rattle allows (`tests/dialect/README.md`). The
matcher and everything it calls are plain Rattle with contracts; the parser, the
lowering, the compiler and the tables are the twin's code, carried over in `.rt` files
that say `#![dialect(Rust)]` (proved free of undefined behaviour, no contracts).

| File | Dialect | What |
|---|---|---|
| `src/vm.rt` | plain, contracts | the Pike VM: `search`, `add_thread`, the thread sets, assertions, class lookup |
| `src/utf8.rt` | plain, contracts | `decode`, `decode_before`, `is_continuation`, `next_boundary` |
| `src/ranges.rt` | plain, contracts | binary searches over range tables and `(start, id)` partitions |
| `src/word.rt` | plain, contracts | `is_word`, `is_word_ascii`, the general-category bits, from the tables |
| `src/lib.rt` | Rust, with contracts on the search methods | the public API, as in the twin |
| `src/{ast,parse,error,hir,class,compile,unicode,tables}.rt` | Rust | the twin's files |
| `src/tests.rt`, `src/tests/*.rt` | Rust | the twin's tests, and `differential.rt` |
| `specs/Lib.antt` | | `unmarked` (the closure's measure), `AllIn` (where threads started) |
| `proofs/Invariants.antt` | | every loop invariant and measure |
| `proofs/Lib.antt` | | the tactic's rule set, four lemmas, three answers to open goals |

Changes from the twin's code, none of them visible from outside:

- `vm.rs` became `vm.rt` in plain Rattle. The thread set marks an instruction with the
  current generation, where the twin keeps a sparse set (`slots`); clearing moves to the
  next generation, and a wrap past `u32::MAX` resets every mark. Both answer
  `contains` and `insert` the same way. The generation mark only ever goes from absent to
  present within one closure, which gives the closure its measure.
- Reads that the twin knows are in range (`pcs[i]`, `starts[i]`, `bytes[at]` after a
  check) are `get`s with a fallback that never runs, and `index * 128 + code` in the class
  lookup is checked, so that no fact about the compiled program is needed for totality.
- `class_contains` moved from `compile.rs` to `vm.rt`, and `is_word` (`compile.rs`) and
  `in_ranges`, `partition_id`, `gc_bit`, `is_word`, `is_word_ascii` (`unicode.rs`) moved
  to `ranges.rt` and `word.rt`, so that the matcher only calls total functions.
  `ClassSet::contains_code` calls `ranges::in_ranges`. `is_word_ascii` compares code
  points instead of calling `char::is_ascii_alphanumeric`.
- `next_boundary` (`lib.rs`) moved to `utf8.rt`, and takes the bytes.

## What is proved

`bazel build //rt/crates/exo_regex:all` proves all of the following, with no axiom, no
`proved = False`, no `unproved` module and no weakened contract.

1. **Termination and no panic in the matcher.** Every function of `vm.rt`, `utf8.rt`,
   `ranges.rt` and `word.rt` is `#[total]`: on any compiled program (well-formed or not)
   and any text, no index is out of range, no arithmetic overflows, and every loop ends.
   `Regex::is_match`, `is_match_with`, `find`, `find_at`, `find_at_with`,
   `Match::as_str`, `escape` and `is_meta_character` are `#[total]` too. A search cannot
   hang or abort, whatever the pattern.
2. **No catastrophic backtracking.** There is no backtracking to bound. The measures in
   `proofs/Invariants.antt` prove the two halves of the linear-time argument:
   - `add_thread` (the closure over empty moves): measure
     `2 × unmarked + length stack`, where `unmarked` counts the instructions not yet in
     the thread list. Each turn pops the stack, and either finds the instruction present
     (the measure drops by 1) or marks it (drops by 2) and pushes at most two. So one
     closure takes at most `2 × marks + 1` turns, `marks` being the size of the largest
     program the scratch has served.
   - `search`: the outer loop's measure is `length bytes - at`; each time round the
     position moves forward by at least one byte (the skip loop never moves back). So at
     most `length text + 1` steps.
   - `decode_before`: at most three steps back; the binary searches: `hi - lo`.

   That all closures of one step together cost `O(instructions)` (at most one thread
   per instruction) is the argument, not a theorem: it rests on `clear` making every
   mark stale, which is tested (also across the wrap of the generation counter) and not
   proved. So the proved statement is termination with these bounds per loop, not a
   total work count; see "Open goals".
3. **Match offsets.** `vm::search` ensures that a result `(s, e)` has
   `start ≤ s ≤ e ≤ length text`; `find_at` and `find_at_with` ensure the same of the
   returned `Match`, and `find` that `start ≤ end ≤ length text`. That `s` and `e` fall
   on character boundaries is not stated (see "Open goals"); `Match::as_str` returns
   `""` rather than panic if they did not. The proof carries `AllIn start at` over both
   thread lists through the outer loop and `AllIn start next_at` through the inner one.
   `add_thread` ensures that every start in the list after the call lies in any range
   that held every start before the call and its own `start`, and that it only appends
   (the old list is a prefix of the new one). `reset` and `clear` ensure both lists are
   empty.
4. **UTF-8 bounds.** `decode` ensures a width of 1 to 4 that stays inside the bytes;
   `next_boundary` ensures it moves forward and stays within the text.
5. **Memory safety of the rest.** The dialect files are proved free of undefined
   behaviour, as in the twin; their checked operations abort rather than corrupt.

Each claim was checked against planted bugs: claiming `m.end ≤ m.start` in `find`,
swapping the pair in `matched = Some((thread_start, at))`, and a loop that never ends in
the dialect function `escape`, all fail the build at the expected goals. A planted change
of behaviour (`$` under `m` before `\r` instead of `\n`) fails the differential tests. So
does a wrap of the generation counter that skips resetting the marks.

Not total: `Matches::next` (`find_iter`). It is dialect code, and a trait method takes
its clauses from the trait, so it can't say `#[total]`. Each call is a total search, and
`next_boundary` is proved to move forward, but that the iterator ends is not proved.

## Agreement with the Rust twin

`src/tests/differential.rt` runs this crate and `//rust/crates/exo_regex` on the same
inputs (`test_deps` in `BUILD.bazel`). Compiling must agree (both accept, or both refuse
with the same message, kind, span and text), and every match must be the same:
`find_iter`, `is_match`, `is_match_with`, and `find_at` / `find_at_with` at every offset
of every text, including offsets inside a character and past the end. One `Scratch` is
reused across all the patterns of a test, large and small, as the server reuses it.

- every distinct pattern of the generated table (`cases.rs`, computed by the `regex`
  crate) under all four combinations of `i` and `m`, on all 26 table texts;
- every error pattern of the table, under two flag sets;
- 1,500 random expressions from the syntax's pieces (groups, flags, classes, Unicode
  properties, assertions, repetitions) on random texts;
- 2,500 random expressions under random builder options (`unicode`, `crlf`,
  `dot_matches_new_line`, `swap_greed`, `ignore_whitespace`, `i`, `m`) and, for half of
  them, small nest, pattern and program limits;
- 4,000 random strings of syntax characters;
- every table pattern on every table text with a scratch started a few steps short of
  the wrap of its generation counter, so that the searches cross the wrap;
- the syntax tree (`parse`) and lowered form (`lower`) of every table pattern, compared
  by their `Debug` text; `escape`, and that an escaped text matches itself whole;
- `is_word`, `is_word_ascii`, `is_alphabetic`, `is_alphanumeric`, `is_whitespace`,
  `general_category`, `is_meta_character`, `is_escapeable_character` on every code
  point, and `case_fold_partners` on every 61st;
- pathological patterns (`(a+)+b`, `(a*)*b`, `(?:a?){30}a{30}`, ...) on a 3,001-byte text,
  with `find_iter`, `is_match` and `find_at_with` at every 37th offset and the last 40.

The twin's own tests (`tests/{cases,engine,syntax,unicode}.rt`) run here unchanged.

## Open goals and what is not proved

- **The matcher's result against a semantics of patterns.** Nothing states which match
  is the right one (leftmost-first, as a backtracking engine would find it). That needs a
  specification of `Hir` matching and of backtracking order; the differential tests stand
  in for it, as the twin's notes already say (property 7 there).
- **An explicit work bound.** The measures prove termination and give the per-closure
  bound above, but no contract states the total work of a search as a number (that would
  need a ghost step counter and the invariant `length pcs + unmarked ≡ length marks`,
  which in turn needs every mark below the generation as a type invariant of `Threads`).
- **The thread set as a set.** That `contains` after `clear` is false for every
  instruction (every mark is below the new generation) is tested, not proved; it decides
  which threads run, not whether the search ends.
- **Character boundaries.** That match offsets fall on character boundaries of the text
  needs `IsUtf8` reasoning about the text through `decode` and the skip loop (the
  library has `specs.str.IsBoundary` and `specs.utf8`), and is not stated. The twin's
  tests check `as_str` against slicing for `find`, and the differential tests compare
  `as_str` with the twin's and check that `text.get(start..end)` succeeds for every
  `find_at`.
- **`find_iter` ends.** See above: `Matches::next` is not total.
- **The compiled program.** Nothing proves that `compile` keeps jump targets in range or
  stays within `program_limit`; the matcher does not need it, since it checks every read.
- **The parser, lowering and compiler** are dialect code: memory-safe, no contracts.
  Their termination (no recursion in the parser, recursion bounded by the nest limit in
  `hir` and `compile`) is argued in the twin's notes, not proved. Moving them to plain
  Rattle is the next step; `compile.rt` first, since its recursion follows the tree.
- **`ClassSet`'s invariant** (sorted, disjoint, not touching) and the set laws of its
  operations: not stated. `in_ranges` is total on any table, sorted or not, but it only
  answers correctly on a sorted one.
- **Completeness of the binary searches** (`in_ranges` finds a range that contains `c`
  when the table is sorted) is not stated; only their totality is.

## Rattle library gaps met

- `Vec::get`'s contract speaks through `specs.slice.Gets`; the tactic set
  `with_elements` bridges it to `get_elem?` for bounds goals, but for facts about the
  element read from a field of a `&mut` struct (`scratch.current.starts`) the answers in
  `proofs/Lib.antt` take the facts by hand, with `prove!` in the body to state them.
- No library lemma says that every element of `xs ++ [x]` is in a range when those of
  `xs` are, nor counts the elements that differ from a value; `all_in-push`,
  `all_in-widen` and `unmarked-set` are proved here.
- `char::is_ascii_alphanumeric` was not used in plain code (written as comparisons), to
  keep `word.rt` independent of the library's Unicode tables.

## Size

Counted with `wc -l`, comments included.

| | lines |
|---|---|
| plain Rattle with contracts: `vm` 420, `utf8` 106, `ranges` 45, `word` 70 | 641 |
| dialect code: `lib` and the twin's eight files | 5,117 |
| of which the generated tables | 1,226 |
| tests: the twin's 3,233 (1,723 generated) and `differential.rt` 376 | 3,609 |
| specs (`specs/Lib.antt`) | 15 |
| proofs (`proofs/Invariants.antt` 62, `proofs/Lib.antt` 78) | 140 |

A proved build of the crate and its tests, with Rattle's standard library already built,
takes about two minutes on four cores; a `.dev` recheck about 30 seconds. The tests run
in about three seconds.

## Where to split

Over the thousand-line guide, as the twin is. The cut the twin's notes give fits here
too, and it puts the verified code in the smallest crate: `exo_unicode` (`tables`,
`unicode`, `class`, `ranges`, `word`), `exo_regex_syntax` (`ast`, `parse`, `error`), and
`exo_regex` (`hir`, `compile`, `vm`, `utf8`, `lib`). Until the rest has contracts, a
split would only shorten rebuilds, which take about two minutes now.

## Commands

From `rattle/`:

```sh
bazel build //rt/crates/exo_regex:all                # proves the crate and its tests
bazel test //rt/crates/exo_regex:exo_regex_rt_test   # runs the tests, differential ones too
bazel run //rt/crates/exo_regex:exo_regex_rt.dev     # rechecks only what changed
```
