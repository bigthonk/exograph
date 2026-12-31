# exo_search_rt

The native Rattle rewrite of `//crates/exo_search` (issue #10): the code path of
the `search` tool. A query becomes expressions and a trigram requirement, the index
gives candidate contents, each candidate is checked line by line, and the verified
lines are tied to symbols, ordered, paged and grouped as the twin does. The crate and
Bazel target are `exo_search_rt`, so that its differential tests can link the Rust twin
beside it.

## Layout

The pure parts are in plain Rattle, total and with contracts. Matching, the needle,
and the text types come from `exo_regex_rt` and `exo_text_rt`, which are plain and
confined. Indexing a commit comes from `exo_code_rt`, ids and repositories from
`exo_git_rt`, and the facts and the graph from `exo_graph_rt`: every dependency is a
native crate, and no Rust twin is left outside the tests. Every module is plain
Rattle; only the tests are in the Rust dialect, since they link the twin. The crate is
`#![total]`, and a function is `#[partial]` only where it calls a function of another
crate that is not marked total. Each such function names its callee in its module docs:

| `#[partial]` here | because of |
|---|---|
| `repo.rt`, the IO edge (but `RepoSource::new`, `cached_bytes`, `clear_cache` and `RepoError`'s `Debug`, which are total) | `exo_git_rt`'s `Repo::open`, `resolve_rev`, `blob`, `blob_size`; `exo_git_rt`'s `Error` `Display`; `exo_code_rt::index_commit` (it reads the commit from git); `exo_text_rt`'s `TrigramDir`; `std::fs::DirBuilder::create` (the text directory is made 0700, however open the umask, as the twin's is), `Path::display` and `std::io::Error`'s `Display`; `exo_text_rt`'s derived `FileSource` `Debug` (a `std::fs::File`, printed by `RepoSearch`'s `Debug`); `RepoSource` and `RepoSearch` are `#[partial]` types since dropping a `Repo` may do IO |

`exo_code_rt`'s `BlobSource` declares its methods confined (and `exo_text_rt`'s
`Source` too), so the functions that read contents through one (`text_batch`,
`memory_index`, `collect`, `hits`, `search`) are confined and total over the source
they are given. An impl that does IO, as `repo.rt`'s `RepoSource` does, marks its
methods `#[unconfined] #[partial]`, and only an unconfined caller can pass it.

`exo_git_rt::Oid` has no `Ord`, so `RepoSource`'s cache is keyed by the id's bytes.
The twin's `exo_search` takes the Rust `exo_code`, `exo_git` and `exo_graph` types, so
the tests keep each side on its own crates: `testkit::twin_inputs` builds the twin's
inputs with the twin's own `update` over the same files, `MemBlobs` serves both crates'
`BlobSource` from contents keyed by id bytes, ids are converted by hex (`twin_oid`,
`rt_oid`), and `same_inputs` compares the two sides' inputs on everything the search
reads (files, contents, every fact row through the twin's row types, and each
content's size, lines, class and language; not the manifest and parse fields). The
repository test compares the two graphs by their encodings.

| File | Holds | Dialect |
|---|---|---|
| `query.rt` | query words, expressions, the argument rules, `SearchError`, `PatternError` | plain, total |
| `glob.rt` | `PathGlob`, the `path` filter | plain, total |
| `needle.rt` | `Needle`: substring search with simple case folding | plain, total |
| `lines.rt` | lines of a text, the whole-text pass of a literal | plain, total |
| `places.rt` | which symbol a line is in, membership, the definition line, file order | plain, total |
| `order.rt` | paging, the served order of hits and groups | plain, total |
| `required.rt` | the shortest required literal, and the better of two sets | plain, total |
| `matcher.rt` | `Matcher`: the compiled pattern over `exo_regex_rt` | plain; total |
| `index.rt` | `CodeIndex`, `text_batch`, `memory_index` | plain; total |
| `collect.rt` | `collect`: candidates, verification, symbols | plain; total |
| `hits.rt` | `search`: order, page, hits, groups | plain; total |
| `repo.rt` | `open_search`, `sync_text_dir`, `RepoSource` | plain; the IO edge, partial but for `RepoSource::new`, `cached_bytes`, `clear_cache`, `RepoError`'s `Debug` |

`index.rt`, `collect.rt` and `hits.rt` call the proved modules for every decision they make (the expressions,
the needle pass, which symbol a line is in, file order, the served order, paging, and
which required-literal set to keep), so those decisions carry the proofs.

## What is proved

`bazel build //rattle/crates/exo_search:exo_search_rt` proves all of the following. No goal
is left open, no contract was weakened to close one, and nothing uses `proved = False`,
`unproved` or an axiom.

- **Totality of the total functions, and so of query parsing.** The crate is
  `#![total]`. In every function not marked `#[partial]` (see Layout) nothing panics,
  every loop ends (each `while` and `for` has a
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
- **`whole_pass` reports only lines where the regex's program accepts a match.**
  `whole_pass` (a regular expression) and `needle_pass` (a literal) keep what `found`
  held (`keeps`). Every pair they add (`lines`, `specs.FoundFrom`) carries the term's
  bit and the number `specs.line_of text p`: one more than the line feeds before byte
  `p` (`specs.lf_count`), capped at `u32::MAX` as the matcher stores it. For
  `whole_pass`, `p` satisfies `specs.StartsMatch program text p`: it is a character
  boundary, and the term's compiled program accepts the text from `p` to some `e`
  (`exo_regex_rt`'s `specs.Accepts`: some run of the program from instruction 0 at `p`
  reaches a `Match` at `e`). That is the `boundaries` and `accepts` contracts of
  `find_at_with`, carried from the match start to the reported line. So a line on
  which no match of the term's compiled program starts is never reported by
  `whole_pass`. (An expression that matches the empty string can report, at
  `p = length text` after a final line feed, the line one past the last that
  `str::lines` gives, as the twin does.) For
  `needle_pass`, the needle occurs at `p` (`specs.Occurs`, from `Needle::find`'s
  `sound`, below). The line count is carried exactly through both loops:
  `count_line_feeds` is proved to be `specs.lf_count`, and the jump to the next line
  adds exactly the one line feed it steps over (`proofs/Lines.antt`). A planted
  off-by-one in either count fails the build.
- **`line_pass` and `required_pass` report only lines the term accepts.** Both keep
  what `found` held and prove `lines` with `specs.LineHolds`: every pair they add
  carries the term's bit and the number `specs.line_of text p` of a line start `p`
  (`specs.LineStart`: `p` is 0 or just after a line feed), and the line from `p` to
  its end `end` as `next_line` cuts it (`specs.LineEnd`: `p` is inside the text, no line
  feed between them, and `end` is the end of the text, a line feed with no carriage
  return just before it in the line, or a carriage return just before a line feed, so
  only one `end` fits) is one the term accepts (`specs.TermHolds`). For a regular
  expression that means its compiled program accepts a match from `s` to `e` with
  `s ≤ e ≤` the line's length (`specs.LineAccepts`, from `find_at_with`'s `offsets` and
  `accepts`); for a literal, its needle occurs in the line (`specs.Occurs`, from
  `Needle::find`'s `sound`). Each line is tested by `line_at_matches`, which runs
  `exo_regex_rt`'s `find_at_with` from the line's start rather than its
  `is_match_with` (which has no `accepts` clause to carry); both run the same `vm::search`
  from the same place and differ only in where they stop (see "Deliberate
  differences"). `next_line` is proved to cut lines that
  way (`line`: `LineEnd`, and `specs.LineNext`: a next start inside the text is just
  after a line feed, with exactly one line feed more before it), and `line_start` to
  return a line start. `required_pass` carries "every start is a line start"
  (`specs.AllLineStarts`) through the push, the sort (`Permᴰ`) and `dedup_starts`
  (proved to keep only starts it was given, `specs.Within`), and counts the line feeds
  before each start (`specs.lf_count`).
- **The merged lines of `match_text` rise and were reported.** On `Some`,
  `matched.lines` strictly ascend by line (`specs.Rising`), and every line is the line
  `specs.line_of text p` of a position `p` that some expression's pass reported
  (`specs.Reported`, `specs.TermAt`): for a regular expression, a match of its
  compiled program starts at `p` (`whole_pass`) or `p` starts a line in which the
  program accepts a match (`line_pass`, `required_pass`); for a literal, its needle
  occurs at `p` (`needle_pass`) or in the line `p` starts (`line_pass`). The pairs
  are carried through `sort_unstable` (`Permᴰ`, and `IsSorted` on the line) and
  through the merge, which pushes one `LineMatch` per run of equal lines. Which bits
  a merged line's `terms` holds is not stated.
- **No literal hit is dropped, nor, with ASCII word assertions, a regex hit outside
  `required_pass`.** Each pass but `required_pass` is also proved complete for what it
  is proved to accept (`complete`, `specs.AllFound`): every position `p` of which the
  term's `specs.TermHit` holds has the pair of its line and the term's bit among the
  pairs the pass adds. For a literal that holds no line break (`needle_pass`) that is
  every position where its needle occurs (`specs.Occurs`); `find`'s `first` and
  `complete` show that the scan skips none, and the jump to the next line skips only
  positions on the line just reported. For any other literal (`line_pass`) it is every
  line start whose line, as `next_line` cuts it, holds the needle (`specs.LineHolds`,
  `specs.TermHits`): `line_at_matches` is true on such a line (`complete`, from `find`'s
  `complete`), `next_line`'s `inside` puts no line start strictly inside a line, and a
  line has only one end (`end-unique`). A regular expression that `line_pass` runs (one
  that may match a line end and whose `required` list is empty: it has no required
  literal, or the literal fast path is off) is complete the same way, under
  `exo_regex_rt`'s premise that its word assertions take word characters to be ASCII
  (`specs.AsciiWords`): every line start whose line holds a span, starting at a
  character boundary of the line, that the pattern matches (`specs.HirMatches` on the
  lowered tree the `Regex` keeps) is reported. `regex_line_matches` gets that from
  `find_at_with`'s `complete`, and the line's bounds are character boundaries
  (`boundary-line-start`, `boundary-line-end`: next to a line feed or a carriage return,
  or an end of the text), so cutting the line out never fails. Soundness is stated
  against the compiled program (`specs.Accepts`, from `find_at_with`'s `accepts`) and
  completeness against the tree (`specs.HirMatches`, from its `complete`). Its `pattern`
  clause would also give soundness against the tree, but that is not carried here (open
  goals). `term_pass` routes each term to its pass and carries both clauses. So
  `match_text` is complete for these terms: on `Some`, every line some term hits is
  among `matched.lines` (`complete`, `specs.Covers`), and it returns `None` only when
  some term hits no position at all (`none`). `TermHit` is empty for a regular
  expression that `required_pass` runs, or whose word assertions are Unicode (open
  goals), so `none` constrains only queries whose every term is a literal or a regular
  expression with ASCII word assertions that `whole_pass` or `line_pass` runs. With the
  soundness above, a literal's pass reports a line exactly when its needle occurs in it
  (at a position on it for `needle_pass`, inside the line as `next_line` cuts it for
  `line_pass`). `Needle::is_match` is true exactly when the needle occurs in the text
  (`sound`, `complete`). Planting a `term_pass` that sends a line-safe literal to
  `line_pass` or a regular expression with no required literals to `required_pass`, or a
  `line_at_matches` or `regex_line_matches` that searches a line from byte 1, fails the
  build. So does one that sends a line-safe regular expression to `required_pass`, or a
  `whole_pass` that stops at the end of the text without searching there (it misses an
  empty match after a final line feed).
- **`whole_pass` drops no match start.** Under the same `specs.AsciiWords` premise,
  every character boundary of the text where a match of the term's pattern starts
  (`specs.WholeHit`, `specs.MatchStarts`: `HirMatches` in the whole text) has its line
  reported (`complete`). A search from `at` skips no match start before the one it
  returns (`find_at_with`'s `leftmost`), the starts from there to the line's end are on
  the line just reported, and when the search returns `None` there is none left (its
  `complete`, which asks that `at` is a character boundary: it starts a line). With
  `lines`, a line is reported when a match of the tree starts on it, and only when a
  match of the compiled program does. `Matcher` sends an expression here only when it is
  a literal or a word without a line break and the literal fast path is off (it is then
  its `escape`d text, run as in the reference); a free-form regular expression goes to
  `line_pass` or `required_pass`, or, when it is itself a literal and the fast path is
  on (`regex_literal`), is searched for by its needle. `term_pass` and `match_text` do
  not rely on that: they take the pass from the term's fields.
- **The needle finds exactly the occurrences of its spellings** (`specs/Needle.antt`,
  `proofs/Needle.antt`). `specs.Occurs needle hay at` says the needle occurs at byte
  `at`: one of its spellings per position, in sequence, each equal to the bytes of
  `hay` where it falls (`specs.FitN`, `specs.SpellAt`), and the last ending inside
  `hay`.
  `matches_at` is true exactly when it occurs there (`sound`, `complete`). `find`
  returns a position where it occurs (`sound`), with none between `from` and it
  (`first`), and `None` only when it occurs nowhere from `from` on (`complete`). The
  scan for a position stops at the first spelling that fits; any other spelling that
  fits there starts with the same byte, so it is as long (`width-same`), and the rest
  of the match is the same. `find` tries only the bytes where the anchor's first bytes
  are; that skips no match because of the struct's ghost invariant `specs.NeedleOk`,
  which `of_spellings` and `choose_anchor` establish. It says that every spelling is as
  long as its first byte says in UTF-8 (`specs.Lead`). It also says that the positions
  before the anchor each have one width, which add up to `anchor_offset`
  (`specs.Span`), and that every spelling of the anchor starts with a byte `find` tries
  (`specs.Heads`, `specs.Cand`). Planting a `find` that steps two bytes, or a
  `matches_at` that tries only a position's last spelling, fails the build. Which
  spellings a position has (the characters case folding equates, from
  `exo_regex_rt::case_fold_partners`) is the tests' to check.
- **Smaller facts:** `byte_weight ≤ 200`, `saturating_u32` is `min n (2^32 - 1)`,
  `Needle::len`/`is_empty`, `settle` and `falses` keep the row lengths that
  `PathGlob::matches` indexes with.

## Not proved (open goals)

- **Word breaks, and a needle's spellings.** `query_words` has no spec of word breaks.
  `Needle::new` is not proved to give each position the characters that simple case
  folding equates with it, and `of_spellings` is not proved to store each character's
  UTF-8 as its position's spellings (only that each spelling is as long as its first
  byte says). The needle is proved against its own spellings (above).
  The differential tests compare both with the twin.
- **The match against the expression.** This crate's soundness clauses state what
  `find_at_with`'s `accepts` clause gives: the compiled program accepts the match
  (`specs.Accepts`). `find_at_with` also ensures `pattern`, that the lowered tree the
  `Regex` keeps matches it (`HirMatches`, `exo_regex_rt` NOTES property 13); that clause
  is not carried into `StartsMatch`, `LineAccepts` or `TermHolds`, which still take
  the program (`TermHits`, the completeness side, takes the `Regex` and uses
  `HirMatches`). What stays open in `exo_regex_rt` is that
  the parser and lowering give the tree the pattern's syntax means.
- **Completeness for the other regular expressions.** Literals and the regular
  expressions `whole_pass` and `line_pass` run are proved complete (above), the latter
  two only for patterns with ASCII word assertions (`specs.AsciiWords`; Unicode word
  characters stay open in `exo_regex_rt`). `required_pass` is proved sound, not complete,
  and `specs.HitAt` is empty for its terms: it would need that every line the pattern
  matches in holds one of the term's required literals (`required_literals` has no such
  spec). `whole_pass` is proved against match starts in the whole text. That these are
  the lines `line_pass` would report is not proved: it needs that no match of a
  `line_safe` expression holds a line end, and that no match depends on the text around
  its line (both hold for the `escape`d literals `Matcher` sends there; an empty match
  after a final line feed is on a line `line_pass` never sees). That
  a regex term matches the lines `exo_regex_rt` matches is checked by the owed tests:
  every generated expression that compiles, on every line, against the twin's
  independent Rust `exo_regex` engine (and both engines refuse the same expressions).
  The fast path is checked against the engine through `terms_matching` on every line in
  the noise test, and for single-literal expressions in the planner test. The
  differential tests also check it, comparing `match_text` with the twin's on the Rust
  engine. `terms_matching` (the path and name boost) still decides a regex term with
  `is_match_with` and proves only its bound.
- **The search pipeline is proved safe, not correct.** `collect`, `search`,
  `annotate`, `order`, `score_share`, `hits`, `group_counts`, `validate`,
  `text_batch`, `memory_index` and compiling (`Matcher::new`, `with_options`) are
  total: nothing panics, overflows or reads out of bounds, and every loop ends. The
  `repo.rt` functions (but `RepoSource`'s three helpers and `RepoError`'s `Debug`) are
  plain but partial (see Layout), so their arithmetic and indexing are still proved in
  bounds, but not that they end. None of them has a contract of what it returns. A
  spec of `search` as a whole (candidates → verified lines → order → page) would need
  contracts on `exo_text_rt`'s index and on `exo_code_rt`'s indexing.
- **`score_share`** divides on `MaybeNan` (no precondition, so a NaN share is allowed
  as in the twin) and rounds with `exo_text_rt`'s total `round4`. It has no contract;
  the tests compare it with the twin bit for bit.
- **`group_order` and `dense_ranks`** are proved in bounds and the right length, not
  proved sorted; the group order is checked against the twin.

## Deliberate differences from the twin

All give the same results on the same inputs; the differential tests check it.

- `segment_match` matches a glob segment by dynamic programming over rows (proved equal
  to `specs.seg_match`) where the twin backtracks.
- `Needle` adds its anchor weights with `saturating_add`, and `query_words` advances its
  offset with `saturating_add`. These cannot overflow for texts that fit in memory, and
  saturating makes them provable. `choose_anchor` stops choosing at a position whose
  width would overflow the anchor offset (it cannot: the offset is at most the needle's
  byte count), where the twin adds without a check.
- The served order is one sort of `RankKey`s with the derived `Ord`, where the twin sorts
  hits with a comparison closure on (share, repository, path, line, index); the
  (repository, path) pair becomes a dense rank first (`dense_ranks`). The tests compare
  the orders on 400 searches made to tie.
- `line_pass` and `required_pass` test a regular expression on a line with
  `exo_regex_rt`'s `find_at_with` from the line's start (`line_at_matches`), where the
  twin calls `is_match_with` on its Rust `exo_regex` engine, since `exo_regex_rt`'s
  `is_match_with` has no `accepts` clause, which `specs.LineAccepts` needs.
  `exo_regex_rt`'s two run the same `vm::search` from the same place; `is_match_with`
  stops at the first thread that matches, so they agree on whether there is a match. The
  owed and differential tests hold the result against the twin's engine.
- `required_pass` counts the line feeds before a start from the last start counted,
  and from the start of the text should a start come before it; the starts ascend
  (sorted with several literals, found in order with one), so the second never runs.
  `match_text` sorts the pairs with one expression too, where they already ascend.
- `collect` orders files with `path_order` (a sort of indices by path) instead of the
  twin's `sort_by` closure; `group_counts` uses `group_order` (count descending, then key
  by bytes, then index).
- The counters of `BuildStats` and `SearchStats` add with `saturating_add` where the
  twin uses `+=`, and `order` and `hits` look entries up with `get` where the twin
  indexes. A counter cannot reach `u64::MAX` on contents that fit in memory, and every
  lookup finds its entry (`offsets` has one entry per search, `dense_ranks` one per
  pair, `sort_keys` permutes the raw indices), so the answers are the same.
- `CodeIndex<S>` has a hand-written `Debug` (when `S` is `Debug`) that shows its inputs
  by their sizes and its graph by whether there is one, since `exo_code_rt::Inputs` and
  `exo_graph_rt`'s `Graph` have no `Debug`. `RepoError`, `RepoSearch` and the
  `RepoSource`-holding types are written out too; every other type derives `Debug`.
  `Matcher` has no `Debug` (the twin's derives one): `Regex::fmt` is not total, so a
  derive is refused, and nothing prints a matcher.

## Tests

`bazel test //rattle/crates/exo_search:exo_search_rt_test` runs 48 tests:

- 33 tests ported from the twin (`tests/fixture.rt`, `tests/matcher.rt`,
  `tests/owed.rt`, `tests/glob.rt`, with `tests/testkit.rt`), run against this crate,
  including `the_index_directory_follows_commits`. The twin's cargo-only
  `tests/repo.rs` (`this_repository_at_head`) is not ported: it finds the checkout
  from `CARGO_MANIFEST_DIR`, and a bazel test runs in the runfiles tree, which has
  no `.git`. The differential test below writes its own repository instead.
- 15 differential tests (`tests/differential.rt`) that run the same inputs through this
  crate and through `//crates/exo_search` (`test_deps`) and compare every field of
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
  `needle`, `query`, `order`, `places`, `required`, `matcher` and `collect`
  (`annotate`).
- `proofs/Order.antt`: `key_le-refl`, `key_le-antisym`, `sorted-tail`, `head-least`,
  `heads-equal`, `sorted-unique`.
- `proofs/Glob.antt`: the flag row means the recursive glob, and a finished reading
  equals `glob_go`.
- `specs/Lines.antt`: `lf_count`, `line_of`, `FoundAt`, `FoundFrom`, `AllPositive`,
  `StartsMatch`, the lines as `next_line` cuts them (`NoLf`, `LineStart`, `LineEnd`,
  `LineNext`), what a line test proves (`LineAccepts`, `TermHolds`, `LineHolds`),
  `AllLineStarts`, `Within`, the merge (`AtFor`, `TermAt`, `Reported`, `Rising`,
  `Climbing`), and what is proved to be found (`TermHits`, `MatchStarts`, `WholeHit`,
  `HitAt`, `TermHit`, `AllFound`, `Covers`).
- `proofs/Lines.antt`: line-feed counts (`lf-take-split`, `lf-take-at`, `lf-nolf`, …),
  pushes (`pushed`, `found-push`, `keeps-push`, `starts-push`, `within-push`,
  `reported-push`, `rising-push`, `last-of-push`), permutations (`starts-moves`,
  `reported-moves`), and the per-pass step `reported-pass`.
- `proofs/Lib.antt`: lemmas `segments-snoc` and `char_count-le`, the default tactic,
  the answers for `PathGlob::matches`, `weakest`, `sort_keys`' `determined` clause,
  the passes' loops, `next_line`'s `line` clause, `dedup_starts`, and `match_text`'s
  loops.

## Library gaps and surprises

- A `derive(Debug)` on a type with a field from a Rust-dialect crate "may do any IO", so
  in a `#![total]` crate it does not build; `#[partial]` on the type fixes it for
  derived impls but was refused on a generic struct with no derives (`CodeIndex<S>`,
  which now derives `Drop` and needs no mark), and
  `#[unconfined]` is not accepted on a type at all (on a `Copy` type it gave an
  unrelated `false ≡ true` error). Hand-written `Debug` impls work; `core::fmt` is not
  in scope there, `std::fmt` is. `CodeIndex`'s is `#[total]` (relative to `S`'s
  `Debug`): `debug_struct` over its fields, `exo_git_rt`'s derived `Oid` `Debug` and
  `exo_text_rt`'s derived `TrigramIndex<S>` `Debug` all pass; a planted loop in it fails
  the build.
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
- `RepoSource` and `RepoSearch` hold a `Repo`, whose drop may do IO, so each is
  `#[partial] #[derive(Drop)]`. `RepoError` needs no mark: `exo_git_rt::Error` and
  `IndexError` drop without IO.
- A contract cannot name `Regex::is_match_with` or `find_at_with`, only what their
  contracts give over the fields `program` and `hir`. `find_at_with` has `accepts`
  (`specs.Accepts`); `is_match_with` speaks only of the tree (`pattern`, `complete`), so
  the passes that report lines call `find_at_with`.
- `exo_regex_rt`'s `Error` `Display` is not marked total, so `format!("{error}")` is
  not total; `regex_error_text` calls `Error::text`, which is total and is the text
  `Display` writes. `Term` cannot derive `Debug`: `Regex::fmt` may panic or loop.
- `format!` is not proved not to panic when it prints a value whose `Debug` has no spec
  of its text, even a total one: it panics when the impl returns an error. `collect`
  prints `exo_text_rt`'s (total) `IndexError` `Debug` with `write!` into a `String`
  instead, which gives the same text and cannot panic.
- A loop invariant of a `MutValue` names the current list as `.old`. `.now` is the
  field of a `RefValue`.

## Build

From `rattle/`: `bazel build //rattle/crates/exo_search:exo_search_rt` proves the crate,
`bazel test //rattle/crates/exo_search:exo_search_rt_test` runs the tests, and
`bazel run //rattle/crates/exo_search:exo_search_rt.dev` rechecks only what changed.

The proved build after the matcher move onto `exo_regex_rt` took 13 s with the disk
cache warm. The test target took 37 s, and the tests ran in 11 s.
