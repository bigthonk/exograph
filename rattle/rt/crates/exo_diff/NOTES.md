# exo_diff_rt

Native Rattle port of `//rust/crates/exo_diff` for issue #10. The folder is
`rattle/rt/crates/exo_diff/`. The Bazel target and crate name are `exo_diff_rt`, so the
differential tests can link the Rust twin beside it. The only library dependency is
`@rattle//library/std`. Tests link `//rust/crates/exo_diff` through `test_deps`.

From `rattle/`:

```
bazel build //rt/crates/exo_diff:exo_diff_rt
bazel test  //rt/crates/exo_diff:exo_diff_rt_test
bazel run   //rt/crates/exo_diff:exo_diff_rt.dev
```

## Proved

`bazel build //rt/crates/exo_diff:exo_diff_rt` exits 0. No goal is closed with
`proved = False` or by weakening a contract.

- The hunk theorem. `diff_lines`, `diff_lines_limited`, and `checked_diff` ensure
  `applies`: `specs.apply_hunks old new hunks ≡ specs.split_lines new`. Applying the
  hunks to the old lines (keep the old lines before each hunk, drop its old lines, put its
  new lines in their place) yields the new lines. They also ensure `ordered`:
  `specs.in_order old new hunks ≡ true`. Each hunk changes a line, lies inside both
  sides, and starts past the end of the hunk before it with at least one unchanged line
  between them, so the hunks are in order and do not overlap or touch. Both are proved
  from `reconstructs` (`proofs/Hunks.antt`): any hunk list that `reconstructs` accepts
  applies to give the new lines, in order and apart. The algorithm's own hunks are proved
  to pass `reconstructs` (see "The hunks reconstruct" below), so no runtime check stands
  behind these clauses.
- `hunks_apply(old, new, hunks)` equals `specs.reconstructs`. Applying those hunks to the
  old lines yields the new lines exactly when the result is true. This is the
  functional spec of a hunk list. `specs.check_hunk` also asks that every hunk changes at
  least one line, that the hunks come in order, and that the gaps before them hold the
  same unchanged lines on both sides. A hunk after the first needs at least one
  unchanged line before it. So the hunks do not overlap or touch, as the twin's do not.
- `diff_lines` ensures `specs.reconstructs old new result`. The hunks it returns rebuild
  the new lines from the old lines. `diff_lines_limited` ensures the same of
  `result.hunks`.
- `diff_lines` also ensures that equal contents give an empty hunk list, when both sides
  together have fewer than `i32::MAX` lines (`specs.same_bytes` and `specs.intern_fits`).
  `diff_lines_limited` ensures the same of `result.hunks`.
  The twin returns a whole-file hunk when `intern` cannot number that many lines, so the
  identity clause is conditioned on `intern_fits`.
- `same_bytes` equals `specs.same_bytes`. `intern_fits` equals `specs.intern_fits`.
- `count_lines` equals the length of `specs.split_lines`, and is at most one more than the
  byte length.
- `whole_file_hunks` ensures `specs.reconstructs`.
- `checked_diff` carries the same reconstruction and identity clauses as `diff_lines`.
  It runs the twin's algorithm and clears the hunks when the contents are equal and
  `intern_fits`. It does not check the hunks at runtime.
- Every function is proved free of overflow, out-of-bounds indexing, and casts that do
  not fit, on `x86_64-linux`.
- The crate is `#![total]`. Every function terminates and does not panic. A loop that
  spends from a `Budget` decreases that counter. A loop that walks an index decreases
  the distance to the end of its slice. `process_changes` advances through the change
  list: `process_change` ensures that a turn leaves the hunk or the change spent
  (`progress`), and that with no change it passes the whole hunk on (`drained`), so two
  `prove!`s replace the runtime checks there. `Post::next_hunk` moves the unchanged
  offset or the removed-side cursor; that is a `prove!` too (see the pairing item below).
- The marks pair up by content: the unmarked lines of the old side hold the same tokens,
  in the same order, as the unmarked lines of the new side (`specs.kept removed before 0
  ≡ specs.kept added after 0`). `mark` ensures it as `paired`, and `postprocess` requires
  and keeps it. `mark` requires a ready region (`specs.diff_ready`: nothing marked, and
  the common prefix and suffix the same tokens on both sides), and `raw_diff`
  establishes it.
  - `histogram::diff` ensures `paired`. It works from the end: past its frontier the
    marks are done and pair up, and each box it finishes keeps the same tokens unmarked
    on each side (`specs.frontier`, `specs.chain`, `specs.leaf`). A common stretch it
    splits at holds the same tokens on both sides (`find_lcs`'s `stretch`, below).
    `fill_in` ensures `filled`.
  - `myers::diff` ensures `paired` as a `specs.leaf` on its region. `prune` keeps the
    tokens of the lines it keeps (`specs.toks_at`). `Myers::run` pairs the kept lines in
    index space with the same frontier argument, and two loops copy its marks back to
    the whole sides (`specs.mapped`). The trimmed common ends are unchanged on both
    sides.
  - `slide_down` and `slide_up` ensure `strong`: the unchanged lines after the two
    cursors stay in step. A slide moves a run of marks over a line with the token it
    uncovers, so the unmarked tokens stay the same (`slide_keep`). `next_hunk` then
    always moves a cursor, and
    `prove! { (next_off ≡ off) ⊎ ((0 < unchanged) ⊎ (from < end)) }` replaces the check
    (`proofs/Keep.antt`, `proofs/Post.antt`, `proofs/Histogram.antt`, `proofs/Myers.antt`).
- The hunks reconstruct (`proofs/Raw.antt`). `hunks_of` ensures `fits`: for any tokens
  whose unmarked lines pair up, its raw hunks are in order and apart, and the lines
  between them pair one to one with the same token (`specs.raw_ok`). `raw_diff` ensures
  `fits` on the interned tokens, from `hunks_of` or, for a cut, from the common prefix and
  suffix around its one hunk. `diff_lines_limited` lifts that to lines with `intern`'s
  soundness and walks `specs.reconstructs` hunk by hunk, so it ensures `applied`.
  `checked_diff` no longer runs `hunks_apply`, and its whole-file fallback is gone.
- The histogram's common stretch lies in the region it searched (`proofs/Anchors.antt`).
  `Occurrences::populate` ensures `placed`: each token's `first` entry, and each `next`
  link, is `NONE` or a line of the region with that token (`specs.firsts_in`,
  `specs.nexts_in`). `clear` empties `first` again (`specs.all_none`), and
  `histogram::diff` keeps it empty between regions. `update_lcs` keeps its best stretch
  inside the region with the same tokens on both sides (`specs.stretch_ok`), and
  `find_lcs` ensures `stretch`. `histogram::diff`'s runtime check of the stretch is gone.
- `intern` is sound: equal tokens stand for equal lines. `intern_hashed` and
  `intern_sorted` ensure `sound` (`specs.tokens_sound`), using `same_line`, which
  ensures `same`. `intern` ensures `sound` over both sides together, and `sides`: the
  old side has one token per old line.
- Besides the two removals above, three more fallbacks that the first total port added
  are proved unreachable, and are gone from the code:
  - `hunks_of` keeps `i ≤ j + |removed|` and `j ≤ i + |added|`, with one cursor still
    within its side. Its cursors are then at most `|removed| + |added|`, so `i += 1`
    and `j += 1` cannot overflow.
  - `slide_down` ensures `still`: when it returns `false`, the run stays where it was.
    `Post::run`'s inner loop keeps the run fixed while `down_steps ≡ 0`. A changed
    size therefore follows a slide down, and `prove! { 0 < down_steps }` replaces the
    `Internal` check.
  - A Myers search keeps `specs.search_ok`: `dmin ≤ kmin ≤ kmax ≤ dmax` in a box at least
    two wide. `new_search` establishes it, `next_d` keeps it, and `split` carries it in
    its loop invariant. `split` and `new_search` require both sides of the box to be
    non-empty, which `Myers::run` has checked before it calls `split`. `step` requires
    `kmin ≤ kmax`, so its `kmax < kmin` check is gone.
  The test functions in `tests.rt` and `differential.rt`, and their helpers that may
  panic, are `#[partial]` because a failing test panics.
- The index and arithmetic fallbacks of the histogram pass, `raw_diff` and the hunk
  helpers are proved unreachable and are gone. These now index and add plainly, as the
  twin does:
  - `intern` ensures `below`: every token is below the number of distinct lines
    (`specs.toks_below`, from `specs.numbered` in `intern_hashed` and `intern_sorted`).
    It also ensures `small`: the two sides together have fewer than `i32::MAX` lines.
    `raw_diff`, `mark` and `histogram::diff` require both.
  - `histogram::diff` carries the mark and occurrence lengths in its loop invariants
    (`specs.occ_fit`). `Occurrences::populate`, `clear`, `find_lcs` and `update_lcs`
    index `first`, `count`, `next` and the token lists directly. `populate` and `clear`
    no longer return a `Result`. The `b_past`/`a_past` `checked_add`s are plain
    additions, proved in range by the region bounds. `fill_in` marks a range the caller
    proved in bounds. The old `fill`, `elem`, `put` and `bump` stay for the passes
    that still use them.
  - `raw_diff` scans the common ends with direct indexing and plain subtraction.
    `whole` requires its hunk to fit in `2^63` and adds plainly. `work` is
    `max_work - budget.left()`: `Budget::new` ensures `left ≡ steps` and `mark` ensures
    `kept`.
  - `diff_lines_limited` builds each line hunk with plain `+ 1` and `-`: the raw hunks
    lie in order inside both sides (`specs.raw_ok`), so each is ordered and below
    `2^63` (`specs.raw_bounded`).
  - `diff_work` is the twin's code. `map_line` indexes the hunks directly and adds the
    shift plainly: its loop keeps `|shift| ≤ 2^33`. `intern_fits` adds the two line
    counts plainly.
- The post-processing pass indexes and adds plainly as well, apart from the twin's own
  checks (the `pos > len` checks of the cursors, `start.checked_sub(1)`,
  `top_end.checked_sub(group)`, `b_start.checked_sub(1)`, the length check in
  `postprocess`, and `Stop::Internal` when a needed slide fails). These keep the twin's
  behaviour and stay:
  - `Indents` carries a ghost field: its cache is as long as its line list. `of`
    indexes both directly.
  - `split_score` ensures its indent lies in `-255 ..= 255` and its penalty in
    `-2000 ..= 2000`, and `range_score` ensures twice that. The bounds are deliberately
    loose: the indent is in `-1 ..= 200` and the penalty about `-1108 ..= 46`. `is_improvement` requires
    those bounds, so the score sums are plain `i32` arithmetic, as in the twin.
  - `best_slider_end` requires `start ≤ end`, `earliest_end ≤ end` and
    `end ≤ |tokens|`. `Post::run` meets the second with a loop invariant: `slide_down`
    ensures `grows`, so its run never ends above where it started.
  - `next_hunk`, `slide_down`, `slide_up`, `find_next_change`, `find_hunk_end` and
    `find_hunk_start` index the marks and tokens directly and move the cursors plainly.
    The cursors stay inside their sides: `post_paired`, part of the `specs.post_weak`
    and `specs.post_strong` they require and keep.
- `diff_lines_limited` ensures `result.work ≤ limits.max_work`. That bound holds
  because `raw_diff` computes `work` as `max_work` less what is left in the budget,
  whatever the passes spent. It is not a proof of the algorithm's cost; the loop
  measures are. A `Cut::Lines` result spent no work (`result.work ≡ 0`).
- A `Cut::Work` result spent the whole budget: `result.cut ≡ Some Work → result.work ≡
  limits.max_work`. Every pass that spends (`mark`, `histogram::diff`, `find_lcs`,
  `update_lcs`, `myers::diff`, `Myers::run`, `step`, `split`, `best_slider_end`,
  `Post::run`, `postprocess`, and `Budget::spend_len`) ensures `drained`: a
  `Stop::Work` error leaves the budget at 0. Every helper that fails without spending
  (`elem`, `put`, `bump`, `fill`, the Myers helpers, and the hunk cursors in
  `post.rt`) ensures `internal`: its only error is `Stop::Internal`.
- `checked_diff`, `hunks::diff_lines_limited`, and `raw_diff` ensure the same work
  clauses as `diff_lines_limited`.
- A `Cut::Lines` result is only reported when the two contents together have more than
  `limits.max_lines` lines: `diff_lines_limited`, `checked_diff`, and
  `hunks::diff_lines_limited` ensure `result.cut ≡ Some Lines → limits.max_lines <
  length (split_lines old) + length (split_lines new)`. `raw_diff` ensures that its
  middle, which it compares with `max_lines`, is no longer than both token lists
  together, and `intern` ensures those token lists hold one token per line of each
  content.
- The converse holds on the tokens. `raw_diff` ensures `lines_fit`: without a
  `Cut::Lines`, under `Some(m)`, the token lists have common ends that leave at most `m`
  tokens between them, both sides together (`specs.fits_after_ends`,
  `specs.common_ends`). Equivalently, when every common prefix and suffix leaves more
  than `max_lines` tokens in the middle, the result is `Cut::Lines`. The loops keep
  `take prefix before ≡ take prefix after` and the matching `drop` of the suffix.
  `elem` ensures `got`: the value it returns is the element at the index.
- The converse also holds on lines. With `intern` sound, `diff_lines_limited`,
  `hunks::diff_lines_limited`, and `checked_diff` ensure `lines_fit`: without a
  `Cut::Lines` or `Cut::Internal`, the lines of `old` and `new` have common ends that
  leave at most `max_lines` lines between them (`specs.lines_fit_after_ends`).
- `blame` ensures that an `Ok` answer to a `Some([first, last])` span has
  `0 < first ≤ last`. Any other span is refused with `BadSpan` or an earlier error.

`diff_lines`, `diff_lines_limited`, `checked_diff`, and `whole_file_hunks` require each
input to be shorter than 4294967295 bytes. Line counts are stored as `u32`, and a slice
of that length has at most that many lines.

## Myers pass

The Myers search in `src/myers.rt` (`Myers::run`, `split`, `step`, `next_d`,
`best_position` and their helpers) indexes its diagonals and adds plainly, as the twin
does. Its index and `Stop::Internal` fallbacks are proved unreachable and are gone.
`specs/Myers.antt` states the search, and `proofs/MyersSearch.antt`,
`proofs/MyersSnake.antt`, `proofs/MyersRound.antt` and `proofs/MyersSplit.antt` prove it.

- Each search keeps its diagonals in its own vector, `kfwd` and `kbwd`, with diagonal
  `k` at `base + k`. `diff` sizes both at `len1 + len2 + 3` with `base = len2 + 1`
  (`specs.shaped`). The twin keeps both in one `kvec` of `2 * ndiags + 2` cells with two
  offsets. The cells read and written are the same, at the same diagonals.
- `read` and `write` require `specs.slot`: the cell is inside the vector. `split`
  requires a box with lines on both sides that fits the vectors and `i32`
  (`specs.sized`). `Myers::run` proves it from `shaped` and its loop invariants. Those
  invariants also carry the vectors' lengths through `split`.
- The middle snake. The backward search is the forward one seen from the far corner
  (`x' = N - x`, `k' = (N - M) - k`), so its facts are stated once, for a search seen from
  its own corner (`specs.view`). After round `r`, each search's layer is
  `specs.layer_at`. The layer `lo..hi` grows by one each way per round and turns back at
  the box's edges (`ranged`). Each cell is past the corner and at most `r` moves outside
  the box (`good`). Neighbouring cells outside the box are at most one apart. The end
  cells are inside the box on their own side. The forward layer is also `hot_at`: the
  other search's checks show it is short of the far edges. `split`'s loop invariant
  carries both layers, both `hot_at` facts and the parity of `N - M`. So a step that
  meets the other search meets it inside the box. `Found` and the heuristics'
  `exact_split` points then lie within `0..=N` and `0..=M`. `split` ensures that, so
  `Myers::run` adds `mid1 = lo1 + idx1` plainly and the old `idx > span` check is gone.
- `next_d` ensures `widened`: each edge of the layer moves out by one, or back in at
  the box's edge. A widened edge gets a sentinel (`i32::MIN` forward, `i32::MAX`
  backward) two past the old edge. No step takes a sentinel over a real cell.
- `step` keeps every cell it reads or writes `bounded`: within `i32` and not past the
  far corner. Its `i64` arithmetic therefore stays far inside range (`specs.small`).
- `bogo_sqrt` ensures `result ≤ 2^32`, so `max_cost < 2^61` and the cost sums in
  `split` and `best_position` do not overflow.
- `myers::diff` requires `length removed ≡ length before` and `length added ≡ length
  after`, as `histogram::diff` already does. With `prune`'s increasing indices inside the
  trimmed box, the pruned sides together are shorter than `2147483647`, so
  `ndiags = len1 + len2 + 3` is a plain sum.

Still checked in `myers.rt`: `myers::diff`'s scans of the common ends, counts and mark
copies, `prune`, and `should_prune_common_line` keep their `elem`, `put`, `bump`, `fill`
and `checked_*` fallbacks.

## Public API

- `diff_lines(old, new)` returns the hunks. `diff_lines_limited` also returns the cut and
  the work spent.
- `whole_file_hunks`, `count_lines`, `line_counts`, `diff_work`, `is_binary`, `overlaps`,
  `hunks_touch`, `new_to_old`, `old_to_new`.
- `split_lines` and `intern`.
- `blame` and `blame_since`, over a caller-supplied `History`.
- `hunks_apply` and `same_bytes` decide `specs.reconstructs` and `specs.same_bytes` at
  runtime. The diff no longer calls `hunks_apply`; the tests do. The twin does not
  export them.

## Differential tests

`bazel test //rt/crates/exo_diff:exo_diff_rt_test` passed. The tests compare this crate
with `//rust/crates/exo_diff` on the same bytes: `diff_lines`, `diff_lines_limited`,
`count_lines`, `diff_work`, `is_binary`, `whole_file_hunks`, `line_counts`, `split_lines`,
`intern`, `new_to_old`, `old_to_new`, `overlaps`, `hunks_touch`, and blame. The inputs
include the twin's literal cases, repeated lines past the histogram occurrence cap, a
run of 120 identical lines past `MAX_SLIDING`, a 200-line reversal, a 180-line two-value
pair, indented lines, a line-limit cut, a work-limit cut, and a merge. Blame is also
compared on `NotFound`, `BadSpan`, `PastEnd`, `Binary`, and `History`, on a span, on a
diverged merge, on a parent that holds the same blob, and on a line limit that marks
rows `cut` and stops `blame_since`. Happy-path blame requires both sides to return
`Ok`. The tests check that `hunks_apply` accepts the native hunks, and that a content
diffed against itself gives no hunks. A 600-line pair whose sides share no line is
included so the Myers search reaches its cost heuristics. Blame is also compared when
every commit has the same time, and when `max_commits` or `max_work` cuts the walk.
`src/tests.rt` ports the twin's public unit tests for line diffs, the binary test, the
line limit, work counts, whole-file hunks, `hunks_touch`, overlaps, line maps, `intern`,
the literal expected hunks, and line splitting. It also ports the twin's tests of
`intern_hashed`, `intern_sorted`, `OrdMap`, the blame heap, `bogo_sqrt`, indents, and
common-line pruning. Those functions are visible to the crate's own tests.
Two tests call `postprocess` on hand-built marks: a pure insertion into an empty old
side, and one at the end of the file. `proofs/ForTests.antt` shows that their marks
pair. The earlier test that fed `postprocess` marks that cannot pair is gone, because
`postprocess` now requires marks that pair.

The public diff functions require each input length to be known and below 4294967295
bytes. A runtime length check does not discharge that precondition, so a test that
builds its input in a loop cannot call them. The twin's generated tables and the
120 k-line pathological case are built that way and are not ported. The literal cases
above are the check that those paths still match the twin.

## Differences from the twin

These keep the proved build inside Rattle's checks. On the inputs in the differential
tests, the results match the twin.

- `diff_lines`, `diff_lines_limited`, and `whole_file_hunks` require each input to be
  shorter than 4294967295 bytes, because line counts are `u32`. The twin has no such
  precondition.
- Outside the functions listed under "Proved" as indexing and adding plainly,
  arithmetic on sizes uses `checked_*` or `saturating_*`. The twin uses the same saturating forms in
  several places, and plain arithmetic elsewhere. Where the twin would overflow, this
  crate stops or saturates.
- `intern_sorted` and several index paths return `None` instead of panicking when an
  index does not fit.
- `line_counts` adds with `saturating_add`; the twin adds plainly. The sum is over the
  caller's slice, which can hold enough hunks to pass `u64::MAX`, so this difference is
  reachable and stays.
- `split_score`'s scan above the split stops when it would read past the end of
  `tokens`, which happens only when `at` is past the end; the twin panics there. A
  precondition `at ≤ |tokens|` would replace the check, but the twin test
  `indents_are_gits` calls `split_score` on a list it builds in a loop, and a test's
  loop cannot carry an invariant (the invariant file is read by every build, and test
  functions exist only in test builds). The test's calls stay inside `tokens`, but that
  cannot be proved there, so the check stays.
- `Post::run` counts its slides down with `saturating_add` for a `prove!`; the twin has
  no such counter.
- `Myers::run` marks the kept lines by their place among the kept lines, in two arrays
  of its own. `myers::diff` then copies those marks to the whole sides. The twin marks
  the whole sides from inside the search. The marks are the same.
- `blame` reports `BlameError::Internal` where a checked subtraction fails, instead of
  overflowing.
- Where the twin would loop forever, overflow, or panic, the `#![total]` port stops
  with `Stop::Internal` (seen as `Cut::Internal` or `BlameError::Internal`), or stops
  early. One check is left where the twin's counter overflows:
  - `blame_since` returns the commit-limit cut when its commit counter would pass
    `u64::MAX`. That is exactly where the twin's `walked += 1` overflows: it panics in
    a debug build and wraps to 0 in a release build. Below that, the two take the same
    steps. This is a real difference, reachable only by a history of more than 2^64
    commits, not an unreachable check.

  The loop checks in `process_changes`, `hunks_of`, `Post::run`, `Post::next_hunk` and
  Myers `step`, `checked_diff`'s reconstruction fallback, and `histogram::diff`'s
  stretch check were all proved unreachable and removed (see "Proved"), as were the
  histogram, `raw_diff`, line hunk, `diff_work`, `map_line`, `intern_fits` and
  post-processing fallbacks.
  The other `checked_*` and index fallbacks listed above remain, and are not proved
  unreachable.

## Split

The crate is past a thousand lines. Blame (`src/blame.rt`) is the clean split from the
line diff. The histogram, Myers, and indent passes stay with the diff.

## Open goals

The contract goals above are proved. These properties are not contracts, and the
differential tests are what checks them:

- The hunk list equals the twin's histogram diff, slider, and indent heuristic. The
  contract asks that the hunks apply to the old lines to give the new lines, in order
  and apart, not that they are the twin's particular hunks. That the passes' hunks
  apply is proved from their marks; that they are the twin's choice among the hunk
  lists that apply is not. A spec of that algorithm would restate the passes, and the
  tactic does not unfold them into the hunk list.
- The converse of the work clause is false. `Cut::Work → work ≡ max_work` is proved,
  but `work ≡ max_work` does not imply `Cut::Work`. A budget of exactly the work a diff
  needs is spent to 0 and gives no cut. `differential_cut_boundaries` in
  `src/differential.rt` checks that edge, and the line-limit edge, against the twin.
  What is true is that `Cut::Work` comes from a refused spend: every pass ensures
  `drained`, and no other code builds `Stop::Work`. That is not a property of the result
  alone, so it is not a clause.
- `diff_lines_limited` does not ensure that `cut` and `work` match the twin. When the
  contents are equal, `intern` fits, and the
  algorithm already returned no hunks, `checked_diff` leaves `cut` as the algorithm
  set it, including `Cut::Work` when `max_work` is 0. The differential tests compare
  `cut` and `work` with the twin.
- Blame matches the twin on a supplied history. `blame`'s only contract is the span
  clause above, and `blame_since` has none. The walk's answer depends on the caller's
  `History`, and a contract cannot call that trait, so the rows cannot be stated in
  terms of the history.

## Library gaps

- A contract cannot call a Rattle function, so `split_lines`, `reconstructs`,
  `same_bytes`, and `intern_fits` are restated in `specs/Lib.antt`.
- Library `ensures` print as `…-ensures-as-written`. The proofs open slice `last` with
  `last_open`, proved by `refl`.
- `suc i` and `i + 1` are not definitionally equal. The count-lines proofs transport
  with `suc_add`.
- This worktree's `MODULE.bazel` resolves `rattle` as `../../rattle/rattle`, which is
  outside the worktree. Builds pass `--override_module=rattle=/home/ubuntu/rattle/rattle`.
  That flag is not a repository change.

## Size

About 3952 lines of code, 1677 lines of tests, 522 lines of specs, and 9868 lines of
proofs. The latest proved build and test run of `exo_diff_rt` and `exo_history_rt`
exited 0 in 69s.
The test target exited 0 with 30 tests passed.
