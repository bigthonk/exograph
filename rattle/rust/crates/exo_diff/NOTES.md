# exo_diff

The line diff between two contents and the blame of a file, without git: lines as
tokens, the histogram diff with its fallback to the Myers diff, git's slider and indent
heuristics, the binary test, hunk utilities for the history index, and the core of blame
over a history the caller supplies. It replaces what the Rust reference takes from `gix`
with the features `blob-diff` and `blame` (`gix` 0.91.0, which brings `gix-imara-diff`
0.3.4 and `gix-blame` 0.21.0). Std only, no `unsafe`, no recursion, no file or git access,
no other workspace crate.

## What the server needs

All of it goes through three functions of `src/git/mirror.rs`.

**`diff_lines(old, new) -> Vec<LineHunk>`**

- Algorithm: `gix::diff::blob::diff_with_slider_heuristics(Algorithm::Histogram, ..)`,
  which is `Diff::compute(Histogram)` followed by `Diff::postprocess_lines`. So: the
  **histogram** diff of imara-diff, with its **fallback to Myers** (not minimal: the
  variant with git's preprocessing and its two search-cutting heuristics) for a region in
  which every common line occurs 64 times or more in the old side, then git's
  **slider compaction and indent heuristic**. Neither plain Myers nor minimal Myers is
  ever selected directly.
- Lines: `InternedInput::new(&[u8], &[u8])` uses `ByteLines`. A line ends after its
  `\n` and **includes it**, so a last line without a line feed is a different line from
  the same text with one. `\r` is ordinary content (CRLF and LF lines differ). No
  white space is ignored, no text conversion, no attributes.
- A hunk is a maximal run of removed old lines paired with the run of added new lines at
  the same place: `{old_start, old_lines, new_start, new_lines}`, starts 1-based. A count
  of 0 makes it a pure insertion or deletion and the matching start is the line it sits
  before. Hunks are in order and an unchanged line lies between any two.
- Limit: with `prefix` and `suffix` the common lines at the two ends, if
  `(old - prefix - suffix) + (new - prefix - suffix) > 200_000` lines the middle is not
  diffed and the answer is one hunk `{prefix + 1, old_mid, prefix + 1, new_mid}`. No time
  limit and no other size limit: callers bound bytes (`max_text_bytes`) before calling,
  and `src/history/diff.rs` sums `diff_work` (the same middle count) against
  `SCAN_MAX_DIFF_LINES = 2_000_000` per call.
- Callers (`src/history/delta.rs`): `line_hunks` diffs only `Modified` paths; an added,
  deleted or retyped path is one hunk covering each side whole (`count_lines`). The sums
  of `new_lines` and `old_lines` are `change.added` / `change.deleted`. `symbol_touches`
  writes a `sym_touch` row `M` for a symbol present on both sides when
  `overlaps(h.old_start, h.old_lines, old_spans) || overlaps(h.new_start, h.new_lines,
  new_spans)` for some hunk, where a hunk side of 0 lines overlaps nothing and spans are
  inclusive `(first, last)`. (`A` and `D` rows depend on the symbol sets alone.)
  `src/history/diff.rs` renders hunks as unified diff text and scans them for a pickaxe.

**`is_binary(bytes)`**: a NUL byte in the first 8000 bytes (git's test). Callers decide
what is binary before calling `diff_lines`; `diff_lines` itself diffs anything.

**`blame(commit, path, lines) -> Vec<BlameHunk>`** (the `history` tool's `op: blame`)

- `gix::Repository::blame_file` with `diff_algorithm: Some(Histogram)`, `rewrites: None`
  (no rename following), `ranges` one 1-based inclusive span or the whole file, and
  `since` from the reference's own `blame_since`.
- gix-blame walks **all parents**, not first parents, popping commits from a max-heap
  keyed by committer time alone. At a commit: a parent holding the same blob takes every
  line and the other parents are not asked (first such parent in order); otherwise the
  commit is diffed against each parent that has the file, lines a diff leaves alone
  become that parent's too, and what no parent took is the commit's. With one parent
  lacking the file the commit wrote it; with several parents such a parent is skipped.
  Diffs are the same histogram diff with heuristics and **no** 200,000-line cut. A binary
  side (NUL in 8000 bytes) makes gix fail the blame.
- What it returns: runs `{lines: [first, last], commit, source_first, cut}`, sorted,
  neighbours joined when commit and source lines are also adjacent.
- Limits (`blame_since`): a walk that counts both sides of every diff the blame could
  make and stops at `BLAME_MAX_DIFF_LINES = 1_000_000` lines or `BLAME_MAX_COMMITS =
  100_000` commits, answering that commit's time plus one as `since`. gix then puts what
  is left on the commits older than `since` where it stopped; the reference marks those
  runs `cut` (commit time `< since`).
- Checks before gix: path not a file at the commit is `not_found`; a span with
  `first == 0` or `first > last`, or starting past the end, is `invalid_argument`; `last`
  past the end is cut to the end; an empty file with no span is an empty answer.

## Done

- `lines.rs`: `split_lines`, `intern` (tokens by first appearance, old side first). An
  open-addressing table of our own with a probe budget; when lines built to collide
  exhaust it, the same tokens come from a sort, so interning is never quadratic.
- `histogram.rs`: imara-diff's histogram diff, with its quirks kept because hunks depend
  on them: occurrence lists stop at 64 entries (so a line occurring more often counts as
  64 and only its first 64 places are anchors), and the next anchor is chosen by
  comparing an old-side position with a new-side one.
- `myers.rs`: imara-diff's Myers (git's `xdiff`): token counts over the untrimmed
  region, `xdl_cleanup_records` pruning with the 100-line window, bidirectional middle
  snake, the snake heuristic after cost 256, the `max_cost` cut. Kept quirk: the forward
  snake check compares equal positions of both prefixes (a reversed `zip`), not the
  diagonal ending at the point.
- `post.rs`: slider compaction (old side first), alignment of an insertion with a
  removal, git's indent heuristic with its constants.
- `hunks.rs`: `diff_lines`, `diff_lines_limited`, `is_binary`, `count_lines`,
  `diff_work`, `whole_file_hunks`, `line_counts`, `overlaps`, `hunks_touch`,
  `new_to_old`, `old_to_new`.
- `blame.rs`: gix-blame's `file()` for `Start::Commit` without rename tracking
  (`process_change`, `process_changes`, the walk, coalescing), the reference's
  `blame_since` and `blame` wrappers, a heap that makes `std::BinaryHeap`'s exact moves
  (the order of equal-time commits decides merges).
- `budget.rs`: one counter of steps spent by every input-dependent loop.
- `ordmap.rs`: a small ordered map (sorted runs) for generic `Copy + Ord` keys.
- 31 tests; `cargo test -p exo_diff` and `cargo clippy -p exo_diff --all-targets` clean.

## Agreement with the reference

Measured by a harness outside the tree
(`/private/tmp/claude-501/s/451289566283/scratchpad/exo_diff_work/oracle`, depending on
`gix = "=0.91.0"` with the repository's `Cargo.lock`), which runs the reference's
`diff_lines`, `is_binary`, `blame` and `blame_since` verbatim over gix beside this crate.
Final run, all exact hunk-for-hunk equality:

| Corpus | Pairs | Agree |
|---|---|---|
| Exograph history, every consecutive pair of versions of every file (46 `M` rows, 31 distinct blob pairs) | 31 | 31 |
| Exograph history, every other ordered pair of versions of a path | 45 | 45 |
| Same file in two versions of a crate in the local cargo registry (266 crates) | 8,006 | 8,006 |
| Random edits of the repository's 691 text files (also without the line limit: 4,000 of 4,000) | 4,000 | 4,000 |
| Generated adversarial pairs, 13 kinds (few symbols, all-same, reversed, huge line, CRLF mixes, empty and missing final line feed, indented code, chain-limit frequencies, Myers fallback, long snakes, blank spellings, frequent separators), sizes to 200 k lines | 9,100 | 9,100 |
| Fixed special pairs (the line limit at, one past and with common ends; 300 k lines; 1 MiB line; 2 x 99 k lines over 2 to 200 symbols; reversed and swapped distinct lines) | 25 | 25 |

About 1.7 million hunks in all. `is_binary`: 722 of 722 blobs of the history and every
side of every pair above. Against `git diff --no-index --histogram --indent-heuristic
-U0` on 1,490 registry pairs: the reference equals git on 1,480, and this crate equals
git on those same 1,480 (and the reference on all 1,490).

Blame, every (commit, file) of a repository, six variants each (whole file, a random
span, 3-commit limit, 12-commit limit, 40-diffed-line limit, a bad span), comparing runs,
`cut` flags, error classes and `blame_since`:

| Repository | Blames | Agree |
|---|---|---|
| Exograph (11 commits, 3 merges, 7,991 targets) | 47,946 | 47,946 |
| Eight generated histories (70 to 220 commits, a quarter merges, several roots, equal and skewed times, files deleted and re-added, binary and link versions; 3,814 targets) | 22,884 | 22,884 |

The first run found one disagreement in 3,900 generated pairs (the 64-entry cap on
occurrence lists); none since.

## Differences from the reference

- **Work limit (deliberate).** The reference's only bound is 200,000 lines, inside which
  the histogram diff is still quadratic: two files of 100,000 distinct lines with
  neighbours swapped took gix 10 to 12 s here (10^10 steps). `diff_lines` stops after
  `MAX_DIFF_WORK = 2_000_000_000` steps (about 2 s) and answers as the line limit does,
  one hunk between the common ends (`Cut::Work`). The most any other tested pair needed
  was 1.4 x 10^8. `diff_lines_limited` with `max_work: u64::MAX` is the reference exactly.
- **Blame work limit (deliberate).** gix-blame diffs with no line cut and reprocesses
  every change for every unblamed run (a product). `blame` charges all of it to
  `BlameLimits::max_work` (default 4 x 10^9); when it runs out the walk ends and each
  line not yet placed stays on the commit it had reached (the first, when a merge left
  several suspected), marked `cut`. Never reached in the comparisons.
- **Blame of a binary version** is `BlameError::Binary`; gix fails with a message. gix
  can also treat a file as binary by attributes or `core.bigFileThreshold`; not here.
- **`History::blob_at` decides what a file is.** The reference's `entry_at` (not a
  directory, not a submodule) is used by `blame_since`, while gix looks the path up
  itself and can panic (`unreachable!`) when the path is a directory in a parent. With
  one `blob_at` both walks agree and nothing panics.
- **A parent whose commit cannot be read**: gix gives it time 0 and fails only if it is
  reached; here `commit_time` failing fails the blame at once.
- **`blame_since` ties**: commits with equal times pop in the order of `History::Commit`'s
  `Ord`. Use the object id's byte order (the reference's `Oid`) to match.
- 2^31 lines or more: the reference panics (imara-diff asserts); here `Cut::Internal`
  with one whole hunk.
- `overlaps` adds in 64 bits; the reference's `start + lines` in `u32` can overflow.

Kept on purpose, although they look like defects of the reference:

- **gix-blame leaves lines out.** It places a root commit's lines only when its queue is
  empty at that moment, so when a root is reached while other commits are still queued
  (several roots, or clock skew across a merge) the lines that would be the root's are in
  no run at all. 186 of 3,605 whole-file blames of the generated histories; none in
  Exograph's own history. Reproduced exactly (see the fixed history "two roots" in the
  tests). The server should probably fix this deliberately later; the place is the
  `parents.is_empty()` branch of `walk`.
- The histogram and Myers quirks listed under Done.

## Not done

- Not compiled by Rattle (no builder yet); no contracts, `specs/` and `proofs/` are empty.
- Rename following in blame (`rewrites`), blame of uncommitted content
  (`Start::Contents`), several spans at once: the reference uses none of them.
- Unified diff text and the pickaxe scan (`write_hunks`, `diff_text_limited` in
  `src/history/diff.rs`), `symbol_touches` itself (needs the symbol types; its overlap
  rule is `hunks_touch`), the blame cache: they belong with the history crate.
- gix-blame's own unit tests (`src/file/tests.rs`, 1,100 lines on `process_change`) are
  not ported; that code is covered by the 70,830 compared blames instead.
- Word diffs, plain Myers and minimal Myers as selectable algorithms (unused).

## Public API

```
pub fn split_lines(data: &[u8]) -> Vec<&[u8]>                 // each line with its \n
pub struct Interned<'a> { before: Vec<u32>, after: Vec<u32>, lines: Vec<&'a [u8]> }
pub fn intern<'a>(old: &'a [u8], new: &'a [u8]) -> Option<Interned<'a>>

pub struct LineHunk { old_start: u32, old_lines: u32, new_start: u32, new_lines: u32 }
pub const MAX_DIFFED_LINES: usize = 200_000;
pub const MAX_DIFF_WORK: u64 = 2_000_000_000;
pub struct Limits { max_lines: usize, max_work: u64 }         // Limits::DEFAULT
pub enum Cut { Lines, Work, Internal }
pub struct LineDiff { hunks: Vec<LineHunk>, cut: Option<Cut>, work: u64 }
pub fn diff_lines(old: &[u8], new: &[u8]) -> Vec<LineHunk>    // the reference's
pub fn diff_lines_limited(old: &[u8], new: &[u8], limits: Limits) -> LineDiff
pub fn is_binary(bytes: &[u8]) -> bool
pub fn count_lines(bytes: &[u8]) -> u64
pub fn diff_work(old: &[u8], new: &[u8]) -> usize             // lines between common ends
pub fn whole_file_hunks(old: &[u8], new: &[u8]) -> Vec<LineHunk>   // added/deleted/retyped
pub fn line_counts(hunks: &[LineHunk]) -> (u64, u64)          // (added, deleted)
pub fn overlaps(start: u32, lines: u32, spans: &[(u32, u32)]) -> bool
pub fn hunks_touch(hunks: &[LineHunk], old_spans: &[(u32, u32)], new_spans: &[(u32, u32)]) -> bool
pub enum LineMap { Line(u32), Changed(usize) }                // Changed: index of the hunk
pub fn new_to_old(hunks: &[LineHunk], new_line: u32) -> Option<LineMap>
pub fn old_to_new(hunks: &[LineHunk], old_line: u32) -> Option<LineMap>

pub trait History {
    type Commit: Copy + Ord; type Blob: Copy + Ord; type Error;
    fn commit_time(&mut self, commit: Self::Commit) -> Result<i64, Self::Error>;
    fn parents(&mut self, commit: Self::Commit) -> Result<Vec<Self::Commit>, Self::Error>;
    fn blob_at(&mut self, commit: Self::Commit) -> Result<Option<Self::Blob>, Self::Error>;
    fn content(&mut self, blob: Self::Blob) -> Result<Vec<u8>, Self::Error>;
}
pub struct BlameHunk<C> { lines: [u32; 2], commit: C, source_first: u32, cut: bool }
pub const BLAME_MAX_DIFF_LINES: u64 = 1_000_000;
pub const BLAME_MAX_COMMITS: u64 = 100_000;
pub struct BlameLimits { max_diff_lines: u64, max_commits: u64, max_work: u64 }  // ::DEFAULT
pub enum BlameError<E> { NotFound, BadSpan, PastEnd { total: u64 }, Binary, Internal, History(E) }
pub fn blame<H: History>(h: &mut H, commit: H::Commit, lines: Option<[u32; 2]>, limits: BlameLimits)
    -> Result<Vec<BlameHunk<H::Commit>>, BlameError<H::Error>>
pub fn blame_since<H: History>(h: &mut H, commit: H::Commit, limits: BlameLimits)
    -> Result<Option<i64>, BlameError<H::Error>>
```

For the git crate: `blob_at` is `entry_at(commit, path)` mapped to the blob id with
`NotFound` as `None`; `content` is `blob`; `commit_time` is the committer's seconds.
`blame` calls `content` for both sides of every diff and once more per blob in
`blame_since`, so a small cache in the caller pays.

## std APIs

Nothing used is missing from Rattle's library as far as a search of its `.rt` sources
shows (`Vec::split_off`, `drain`, `sort_unstable_by`, `sort_by_key`, `split_last`,
`last_mut`, `Ordering::then`, `div_ceil`, `leading_zeros`, `unsigned_abs`, `mem::swap`
are there). Avoided on purpose:

- `BTreeMap`/`BTreeSet`/`HashMap` with generic keys: in Rattle `BTreeMap::get` takes
  `Q: OrdQuery` with `K: OrdKey<Q>` and `BTreeSet::insert` needs `K: Ord + Drop`, which a
  caller's `Copy + Ord` id may not give. `ordmap.rs` stands in.
- `BinaryHeap`: gix's results depend on its exact sift order for equal keys, so the heap
  is written out (and tested against `std`'s).
- `HashMap` for interning: a table of our own, FNV-1a with a final mix, no random state.

`#![allow(clippy::needless_range_loop, collapsible_if, single_match, manual_find,
question_mark)]` in `lib.rs`: the conventions prefer indices and plain arms. The test
modules use closures, iterator chains and `format!` freely.

## Size and where to split

2,500 code lines without comments and tests (2,990 with comments); tests are 1,160 lines,
the shared generators 570, the expected tables 370. That is past a thousand. The clean
splits, each one-way:

1. `exo_blame`: `blame.rs` + `ordmap.rs` (810 code lines). It needs only `intern`,
   `is_binary`, `count_lines` and a hunk list from the diff crate (`raw_diff` would
   become public, or `diff_lines_limited` with `max_lines: usize::MAX`).
2. `exo_myers`: `myers.rs` (580), called only by `histogram.rs`, with `budget.rs`.
3. What remains (`lines`, `histogram`, `post`, `hunks`) is 1,100.

## Properties worth proving first

1. **No panic, bounded work.** Every public function returns for every input, and
   `diff_lines_limited(..).work <= limits.max_work`. Each loop spends from `Budget`
   before it repeats, so termination is the budget decreasing; indices are bounded by
   loop conditions (`histogram`, `post`) or go through checked accessors (`Myers::read`,
   `write`). Start with `budget.rs`, `lines.rs`, `ordmap.rs`, `Heap`.
2. **A diff is a diff.** For `hunks_of(removed, added)` after `mark`: the unmarked lines
   of the two sides are equal token for token in order. Equivalently, applying the hunks
   to the old lines gives the new lines (tested as `assert_valid`). The invariant through
   `histogram::diff` and `myers::diff` is that every region left unmarked is a common
   stretch; through `postprocess` that each slide swaps a mark across two equal tokens.
3. **Hunk shape.** Hunks are in order, non-empty, and an unchanged line separates any
   two; the cut answers are one hunk strictly between the common prefix and suffix.
4. **Interning.** `tokens[i] == tokens[j]` iff `lines[i] == lines[j]`; tokens are dense
   and numbered by first appearance; `intern_hashed` (when `Some`) equals `intern_sorted`.
5. **`diff(a, a)` is empty**, and so is the marking of any common prefix or suffix.
6. **Line maps.** For an unchanged new line `n`, `new_to_old` is `Line(o)` with
   `old[o] == new[n]` and `old_to_new(o) == Line(n)`; every line inside a hunk maps to
   `Changed` of that hunk.
7. **Blame soundness.** Each run `[first, last] -> (commit, source_first)` names lines
   equal to the blamed lines in that commit's content (what gix asserts in debug builds;
   tested as `assert_blame_sound`); runs are ordered and disjoint; in a history without
   merges every requested line is in exactly one run.
8. **`Heap` is a max-heap** (pops are non-increasing in the key) and `OrdMap::get`
   returns what `insert` stored. Equality of tie order with `std` stays a test.

Equality with gix itself is not a property to prove; it is what the harness measures.
