# exo_history_rt

The native Rattle rewrite of `//rust/crates/exo_history` (issue #10): the commit graph
(how a tracked ref's commits are read, numbered and walked) and the text parsers the
history model reads commits and repository files with (dates, globs, attribution
signals, trailers, `.mailmap`, `CODEOWNERS`), the index's other rows and their bytes
(the codec), and the run postings. The port goes on in a series of PRs; see
"Port status". It is written in plain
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
| `order.rt`, `oid.rt` | `Vec::sort_by`, `exo_git::Oid` | The three orders, binary insertion, ids as the orders compare them |
| `gitload.rt`: `load`, `load_from`, `from_git`, `to_git` | `gitsource.rs` (commits) | Reading the commits from a repository on disk with `exo_git_rt` |
| `when.rt`: `format_rfc3339`, `parse_rfc3339`, `WhenDate` (`parse`, `upper_unix`, `lower_unix`), `month_key` | `when.rs` | RFC 3339 and calendar dates, `When` bounds, the month key of `activity` |
| `glob.rt`: `segment_match`, `segments`, `path_glob_segments`, `PathGlob` (`new`, `matches`), `path_glob_match`, `path_glob_prefix` | `glob.rs` | `PathGlob` over changed paths |
| `contrib.rt`: `AuthorKind` (`as_str`, `parse`, `code`, `from_code`), the four signal names, `signal_code`, `signal_from_code`, `Signal`, `tokens`, `names_an_ai`, `non_empty`, `parse_person`, `person_kind`, `combine_kinds`, `tool_matches`, `model_matches` | `contrib.rs` | Attribution signals and the human/ai/unknown labels |
| `trailers.rt`: `MAX_TRAILERS`, `parse_trailers`, `trailer_block` | `trailers.rs` | `Co-authored-by`, `Assisted-by`, `ai-assisted-by` in the trailer block |
| `mailmap.rt`: `Mailmap` (`parse`, `is_empty`, `resolve`, `identities`), `Identity` | `mailmap.rs` | `.mailmap`, git's four forms, and the `identity` rows |
| `owners.rt`: `CODEOWNERS_PATHS`, `OwnerLine`, `OwnerRow`, `parse_codeowners`, `owner_rows`, `owning_rule`, `owners_of` | `owners.rs` | `CODEOWNERS` rules, the `owner` rows, last matching pattern wins |
| `text.rt`: `lines` | `str::lines` | Lines as the twin's parsers split them |
| `model.rt`: `PARSER_SET`, `AI_NOTES_REF`, `DEFAULT_MAX_TEXT_BYTES`, `Strings` (`len`, `is_empty`, `get`, `push`, and `find`), `People`, `ChangeStatus`, `ChangeRow`, `SymKey`, `Touch` (`letter`, `code`, `from_code`), `TouchRow`, `ContribRow`, `AttrRow`, `NoteRows`, `Index` (`new`, `head`, `commit_seq`, `parents_of`, `changes_of`, `change_at`, `touches_of`, `trailers_of`, `note_contribs_of`, `attrs_of`, `symkey`, `cmp_symkeys`) | `model.rs` | The index's rows, the string pool and the lookups by commit |
| `codec.rt`: `FORMAT_VERSION`, `CodecError` (`message`), `encode`, `decode`, `fnv1a` | `codec.rs` (with `exo_text::run::fnv1a`) | The index as bytes, the same bytes as the twin's, and every check of `decode` |
| `postings.rt`: `RUN_KIND`, `path_key`, `symbol_key`, `run_from` (as `Postings`) | `postings.rs` | The commits of a path or a symbol as sorted-run postings |
| `notes.rt`: `NOTE_TIER`, `NOTE_MAX_BYTES`, `NOTE_MAX_RANGES`, `NOTE_MAX_PATH_BYTES`, `NoteRange`, `ParsedNote` (`path_of`), `unread_note`, `parse_ranges`, `parse_note`, `annotated_commit` | `notes.rs` | Git AI authorship notes (`refs/notes/ai`, version 3): contributors and line ranges, with the JSON read by `exo_json_rt` |

`CommitRow` keeps the three fields the walks read.

## Port status

Ported so far: the commit graph and walks (PR #50), the text parsers (PR #82), the
model's rows, the codec and the postings (PR #109), `gitload` on `exo_git_rt` (PR #128),
and the git-ai notes (this PR, reading JSON with `exo_json_rt`,
`//rt/crates/exo_json:exo_json_rt`): about 100 of the twin's 146 public functions. Still
to come, one PR at a time:

- the rest of `ingest.rs` and `delta.rs` that fills the rows ported here (changes,
  symbol touches, trailer and note rows, `refresh_notes`);
- the queries over the walks: `log`, `commit`, `signals`, `activity`, `churn`,
  `owners`, `author_keys`, `resolve_when`, `Filter`, `blame`, `pickaxe`.

`gitload` reads repositories with `exo_git_rt` (`//rt/crates/exo_git:exo_git_rt`), and
the change rows use its `ChangeStatus` (PR #128). Ids stay this crate's `oid::Oid`, a
33-byte key, and `from_git`/`to_git` (total) convert at the edge: `exo_git_rt::Oid` has
private fields, no `Ord`, and no clause about its bytes beyond their length, so the
order proofs here (`oid_cmp` is `text_cmp` on the key) could not be stated over it
without a contract in `exo_git_rt`. `Repo`'s reads are `#[unconfined] #[partial]` in
`exo_git_rt`, so `load` and `load_from` stay so too; nothing else in the crate is.

## What is proved

`bazel build //rt/crates/exo_history:exo_history_rt` proves all of the following, with
no goal left open and no `proved = False`, `unproved` or axiom. That covers every
function but `gitload::load` and `load_from`, which are `#[unconfined] #[partial]` and
outside the proofs (see Not proved).

- **Every walk ends, on any input.** The crate is `#![total]`, so every function in
  `oid`, `order`, `source`, `graph`, `ingest`, `lookup` and `walk` is total: no panic,
  and every loop has a measure (`proofs/Invariants.antt`) that the proof shows falls on each pass. Nothing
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
  overflows or reads out of bounds either. Commit numbers are `u32`, as in the twin,
  and stop below `NONE`: `build` and `extend` promise (`bounded`) a graph of at most
  2^32 - 1 commits, and say `too_many` past that; `Source::new` refuses more than
  2^32 - 1 commits rather than dropping any.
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
  `by_time` and `NewestFirst` for any graph of at most 2^32 - 1 commits, which every
  graph from `build` or `extend` is (their `bounded` clause).
- **`Source::find` is sound:** a position it returns is in bounds and holds a commit
  with the id asked for (`found`). That a `None` means the id is absent rests on the
  source being sorted by id, which is not a contract (see Not proved).
- **The visiting orders are fixed by the rows.** `proofs/Facts.antt` proves
  `sorted_unique` (two lists strictly sorted by a total order, with the same members,
  are equal) and its instance `determined`: two lists that meet those `sorted` and
  `members` clauses for the same rows are one list. So `by_oid` and `by_time` are
  functions of the commit rows (ids, times, numbers) alone: not of the order the
  commits came in, of hash order, or of which pushes built the graph. The twin's stable
  `sort_by` gives that same list, since its ties go by number too.
- **Determinism, and what it does not cover.** Every function here is a function of
  its arguments: there is no hash iteration, randomness, clock or global state. With
  the above, a walk's output is fixed by the graph (rows, parents, chain), the source
  and the range. That this output is the twin's (the numbering, and each walk's order)
  is tested, not proved: there is no functional spec of either (see Not proved).
- **The walks keep their bookkeeping consistent:** `push_parents`, `push_missing` and
  `mark_parents` keep the flags' length and do not raise the measure; `insert_commit`
  and `ensure` only add rows; `extend`'s chain loop keeps `i ≤ length chain`.

### The text parsers

`bazel build` proves these too, with no answer written by hand beyond the loop
invariants in `proofs/Invariants.antt` and the lemmas in `proofs/Signals.antt` and
`proofs/Text.antt`:

- **Every parser is total**: no panic, no overflow, no index out of bounds, and every
  loop ends, on any text. Dates are computed with unsigned numbers shifted by whole eras
  of 400 years, so the twin's calendar arithmetic is proved free of overflow for every
  `i64` of seconds; `format_rfc3339(i64::MIN)` and `(i64::MAX)` print.
- **Codes round trip** (`contrib.rt`): `AuthorKind::code` is the variant's position
  (`specs.Contrib.kind_code`), `from_code` returns a kind with that code and fails only
  past 3, `as_str` is `kind_name`, and `parse` returns only a kind whose name is the text.
- **`combine_kinds` is a function of which kinds occur**: its result is
  `specs.Contrib.combine` of the list (mixed, else ai, else human, else unknown), proved
  through the loop.
- **Trailer rows** (`trailers.rt`): `parse_trailers` returns at most `MAX_TRAILERS`
  signals, and every one is a `TrailerRow`: tier 2 rows are ai and name a model, tier 3
  rows name none.
- **Globs** (`glob.rt`): every segment `segments` returns is neither empty nor `.`, and
  `path_glob_prefix` holds no `*`.
- **`CODEOWNERS` row count**: `owner_rows` returns as many rows as there are owners over
  all rules, counting a rule with none as one (`specs.Owners.row_count`). The clause says
  nothing about what a row holds (its `ord`, `pattern`, `owner`); that is checked only by
  `twin_agrees_on_codeowners`.
- **`.mailmap` lookups are sound**: an entry `find_entry` or `find_name` returns holds the
  key asked for, and a position it returns is in bounds.

### The rows and the codec

`bazel build` proves `model.rt`, `codec.rt` and `postings.rt` total as well: `decode`
reads any bytes without a panic, an overflow or an index out of bounds, and every
lookup of an `Index` is total whatever its rows hold (a binary search over rows that
are not sorted returns a wrong row or none, never a fault). With one hand answer
(`proofs/Lib.antt`) and loop invariants, it also proves:

- **Words and sums**: `put_u32` appends `specs.Codec.le32` of the value, and `fnv1a` is
  `specs.Codec.fnv` of the bytes (FNV-1a 64, by the twin's definition).
- **`rows`** returns `n` only when `n * width` is the section's length, and `take`
  returns exactly `n` bytes (that they are the bytes at the cursor is not a clause).
- **A decoded index has one `People` row per commit** (`length people ≡ length
  graph.commits`), so `encode` of a decoded index never fails for want of one.
- **The string pool**: `push` returns the next id and grows the pool by one, or changes
  nothing; `find` returns only an id in range. The codec's `status_from` and
  `Touch::from_code` are defined on every code they write.
- **The row lookups** (`change_bound` and the others) return a position within the rows.

### The git-ai notes

`notes.rt` is total too: `parse_note` reads any bytes (not UTF-8, not JSON, at the size
cap, with paths and range lists of any length) without a panic, an overflow or an index
out of bounds. With one hand answer (`proofs/Lib.antt`, `notes-push_range-returns`, by
the lemma `inside-snoc`) and loop invariants, it also proves:

- **Every range of a parsed note names a path and a contributor of that note**
  (`specs.Notes.Inside (length paths) (length contribs) ranges`), so `path_of` of a
  range `parse_note` returns never falls back to the empty path.
- **A note has at most `NOTE_MAX_RANGES` ranges** (`length ranges ≤ 100000`).
- **A range read starts at line 1 or later and does not run backwards**: `parse_piece`
  returns `(first, last)` only with `1 ≤ first ≤ last`.
- **The halving searches** (`find_signal`, `find_path`) return a position within the
  sorted list they search.

## Not proved

- **The walks' results have no functional spec.** Which commits `ensure` numbers in
  which order, what `Walk::next` yields for a range, and what `first_parent_chain` and
  `ancestors` return are not tied to a spec; they are proved to end and to be safe, and
  the differential tests check them against the twin (see Tests). A spec of
  reachability in AnTT (the least set closed under parents) and of the numbering would
  be the next step; the walks' invariants would then say "the flags are what the
  stack's commits reach, plus what is marked".
- **`extend` equals `build`** is the twin's documented promise. It is checked by the
  tests (from every build to every head), not proved.
- **`Source::new` sorts by id with each id once**, and so **`find` finds every id the
  source holds**, are not contracts: `find`'s `found` clause covers what it returns,
  not what it misses. A missed id would read as a missing commit (where history
  starts); the differential tests would see it.
- **A walk need not yield distinct commits.** Off the chain, a first-parent cycle in
  the graph's rows makes `own_chain` repeat commits until it has as many as the graph,
  as the twin's does. The tests check that no walk is longer than the graph.
- **`gitload::load` and `load_from`** read a repository through `exo_git_rt::Repo`,
  whose reads are `#[unconfined] #[partial]`, so these two are as well and promise
  memory safety only. Their loop ends in practice (each id is visited once, and at most
  `limit + 1` commits are read: the one past the limit is read, then refused), but that
  is not proved. Everything they hand on is checked
  by the total code. The rest of `gitload.rt` (`from_git`, `to_git`, the sorted search
  of the ids seen) is total. An id `Oid::from_raw` refuses (none should be: every
  `exo_git_rt::Oid` is 20 or 32 bytes) is an `internal` error, not skipped.
- **The parsers' outputs have no functional spec** beyond the clauses above: which
  signals a message gives, what a glob or a `CODEOWNERS` pattern matches, how a
  `.mailmap` resolves, and the dates are tested against the twin, not proved. Not
  proved either: that `parse_trailers` drops only exact repeats (it keeps the signals
  seen so far sorted, but the sortedness is not a clause), that a rule's owners are
  each named once, and that a `.mailmap` lookup that fails means the address is absent
  (the entries' order is not a clause, as with `Source::find`).
- **The codec has no functional spec.** That `decode(encode(i))` gives `i` back and
  `encode(decode(b))` gives `b` (the twin's documented promise), and that the orders
  `decode` checks (`by_oid` by id, the change rows by commit and path, `symkeys_sorted`
  by text, the chain by first parent) are clauses of its result, are tested, not proved.
  So `Index::commit_seq` and the other binary searches are proved safe on a decoded
  index but not proved to find every row; `by_oid` from `ingest` has its contract, a
  decoded one is checked at run time only.
- **`parse_note` has no functional spec** beyond the clauses above: which contributors
  and ranges a note gives, that `contribs` and `paths` are sorted with no repeats, and
  that of two entries starting at one line the twin's choice is kept are tested against
  the twin, not proved. `parse_ranges` has no clause (its pieces are `parse_piece`'s,
  but no clause carries that through the loop), and neither does `annotated_commit`.
- **The tests are proved safe only.** `src/tests.rt`, `src/differential.rt`,
  `src/tests_text.rt`, `src/differential_text.rt`, `src/differential_codec.rt` and
  `src/differential_notes.rt` are in the Rust dialect, and the differential tests are `#[unconfined]` because they call the
  twin.

## Deliberate differences from the twin

The differential tests check that these give the same results on the same inputs,
except where a point below names an input on which they differ.

- **`Source` is a list, not a trait.** The twin reads commits on demand through its
  `Source` trait (git on disk, or `MemRepo`). Here a `Source` holds the commits up front,
  sorted by id, and finds them by binary search; `gitload::load` reads the commits a
  head reaches from disk into one, and `load_from` those several heads reach. So a range
  that names a commit outside the source (a `since` on a branch the head does not
  reach) is `not_found` here where `RepoSource` would read it from git: load the source
  from those commits too. A repeated id keeps its first commit.
  Missing commits read as `not_found` with the message `no commit {oid}`, as `MemRepo`
  words it (`RepoSource` passes on `exo_git`'s message).
- **No hash sets.** The twin's `HashSet<Oid>` and `HashMap<Oid, u32>` are flags by
  position in the source (`Vec<bool>`) and sorted lists searched by halving, so the
  walks' measures are counts of clear flags.
- **Sorting by binary insertion.** The twin sorts with `sort_by` and `sort_unstable`.
  Here every sorted list of the commit graph (`order.rt`, `ingest.rt`, `lookup.rt`) is built by `insert_sorted`/`insert_new` into a list that is
  sorted at each step, which is what the proofs reason about. That is O(n log n)
  comparisons but O(n²) element moves; `std` has no verified O(n log n) sort yet (see
  Library gaps). `extend` re-sorts all of `by_oid` rather than merging the new numbers in.
  The codec's search for repeated strings and `postings::run_from` call `std`'s
  `sort_unstable` (no contract is needed of it there: its output is only compared, and
  the tests check it against the twin).
- **2^32 - 1 commits, not 2^32.** The twin numbers a commit 0xffff_ffff, which is also
  its `NONE`; here numbering stops one short, and a source of more commits is refused.
- **Ids are 33 bytes.** `Oid` is the 32 bytes padded with zeros and then the kind (0 for
  SHA-1, 1 for SHA-256), so that byte order is `exo_git::Oid`'s derived `Ord`.
- **`Walk` is one struct** with a mode and the fields of all three of the twin's
  `Order` variants, so that `next`'s measure can name them.
- **Parsers.** `parse_trailers` drops repeated signals with a list kept sorted by
  `signal_cmp` (the twin's derived `Ord` of `Signal`, which the tests compare) where the
  twin has a `HashSet`. Glob and `CODEOWNERS` segments are matched by keeping, for each
  pattern prefix, whether it matches the text read so far, where the twin backtracks to
  the last `*`. Dates are computed shifted by whole eras so that every quantity is
  unsigned. `WhenDate::upper_unix` and `lower_unix` saturate at the ends of `i64` on a day
  count that no date gives, where the twin overflows (it panics in the Rust dialect).
  Numbers are written by hand rather than with `format!`. Words in `contrib.rt` are
  compared as bytes.
- **The index keeps its commit rows in two lists**: the graph's (`Graph::commits`: id,
  parents, commit time, which the walks read) and `Index::people` (authors, committer,
  subject) at the same position, where the twin has one `CommitRow`. The codec writes
  the twin's row from both; `encode` refuses an index whose two lists differ in length
  (`Unencodable("commit rows without their authors")`), which the twin cannot hold.
- **The codec**: `decode` reports the first fault the twin reports, in the twin's order.
  The twin finds a repeated string with a `HashSet` as it reads the pool; here the pool
  is read up to its first broken offset or string, and the repeats among what was read
  are found by one sort, so a repeat before a broken string is still named first.
  `fnv1a` is written here (the twin calls `exo_text::run::fnv1a`). Time fields are
  stored as the twin's `as u64` casts, written out (`wrap_i64`, `unwrap_i64`), since a
  cast here must fit. The count of keys numbered by first touch is a `u32` that wraps, as
  the twin's does in a release build (a debug build of the twin panics past 2^32 keys).
  No input is known to get a different answer from the two decoders. Some checks no bytes can reach, here or in the twin: an id of
  the wrong length (the length is 20 or 32 by then) and rows of width 0. A string pool
  over 4 GiB needs an input over 4 GiB, and is not tested.
- **The model**: `ChangeStatus` is `exo_git_rt`'s (the twin's is `exo_git`'s); its
  codes are the codec's `status_code` and `status_from`, as in the twin. `Strings` has `new` in
  place of `Default`, and `find` (a scan) for the ingest to come; `Index` has no
  `PartialEq` or `Debug` (the tests compare encodings and lookups). The lookups by
  commit are four small binary searches, one per row type, where the twin passes a
  function pointer (a call through a pointer or a trait is not total here).
  `change_at` returns the row by value (rows are `Copy`).
- **Postings** are returned as `Postings { ids, entries }`, the parts of the twin's
  `exo_text::run::RunData` (its `kind` is `RUN_KIND`, `removed` is empty), so that this
  crate does not depend on `exo_text`; `encoded_len` is not ported.
- **Notes**: the twin keeps a `HashMap` from (path, first line) to the entry kept, and
  `HashMap`s naming each path and contributor once. Here the paths and contributors are
  lists with a second list of their positions in sorted order, searched by halving, and
  every range piece is collected as (path, first line, arrival, last line,
  contributor), sorted, and grouped by key once all are read: a key is kept when it is
  among the first `NOTE_MAX_RANGES` keys to arrive, and holds its least (last line,
  contributor) of all its pieces, which is what the twin's map ends up holding. Memory
  is proportional to the pieces read, not to the distinct keys as in the twin (a note
  is at most `NOTE_MAX_BYTES`, so at most about two million pieces). `str::split(',')`,
  `split_whitespace` and the quote stripping are written out over bytes and `get`, and
  `annotated_commit` returns an `exo_git_rt::Oid`. `NoteRange` is `Copy` and has no
  `Ord` (the ranges are sorted as tuples), and `ParsedNote` has no `Default`.
- **`RefStats` has no `skipped`**: it counts commits whose changes were not read, and
  the ingest that reads changes is still to come (the rows and their codec are here).

## Tests

`bazel test //rt/crates/exo_history:exo_history_rt_test` runs 74 tests:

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
- `src/differential.rt` (6): one list of commits through this crate and through
  `//rust/crates/exo_history` (`test_deps`), the twin reading it with `TwinSource`, an
  implementation of its `Source` trait. For each history, from every id (every commit,
  every parent, and two ids that are nowhere): `first_parent_chain` with three stops
  and `ancestors`; then `build`, comparing every row, parent, the chain, `by_oid`,
  `chain_ord`, `by_time`, `ord_of`, `commit_seq`, `parents_of` and `reached` from every
  number, and errors by code and message; then the walks of 27 ranges (3 fixed, 24
  random `since`/`until`/`after`/`at`/`first_parent`/`merges`) and every commit as an
  `after` and an `at` cursor both ways, results and errors, and no walk longer than the
  graph; then `extend` from every build to every id, against the twin and against
  `build`. The corpus: the story with and without `b1`, 40 random DAGs of 3 to 32
  commits (branches, merges, a skewed clock; half of them mix SHA-1 and SHA-256 ids),
  40 random hostile graphs, a history where every commit has the same time, a
  first-parent cycle, a cycle through merges, self-parents, repeated ids and the empty
  history. Also ids to `exo_git_rt` and back (`to_git`, `from_git`), and `oid_cmp` and
  `same_oid` against the Rust `exo_git::Oid`'s `Ord` and `==`, and `exo_git_rt::Oid`'s
  `==`, on 4,000 random pairs of either kind that share prefixes.
  - On disk: a bare repository written by the test (loose objects in stored-block zlib,
    named by `exo_git::hash_object`) holding the story, a root whose parent is missing
    (a shallow clone) and a side branch. `gitload::load` and `load_from`, reading it with
    `exo_git_rt`, against the twin's `RepoSource` reading it with the Rust `exo_git`:
    what a head reaches, the `limit` (and its message), a
    head that is not there (the same `not_found` and message), an object over
    `exo_git`'s size limit (the same `not_indexed` and message), and from every head the
    same graph and the walks of 75 ranges (each id as `since`, `until`, `after` and `at`,
    both ways).

Planting a bug in the walk (`> 1` parents for a merge made `> 2`) failed 8 of the 17
tests of the first version, 4 of them differential.

- `src/tests_text.rt` (30): the twin's unit tests of `when.rs`, `glob.rs`,
  `contrib.rs`, `trailers.rs`, `mailmap.rs` and `owners.rs`, ported, plus the ends of
  `i64`, saturating bounds, and `lines` against `str::lines`. The twin's test of 50,000
  and 200,000 trailer lines is cut to 5,000 and 20,000 (the same cap and the same
  repeats, under the harness's time limit).
- `src/differential_text.rt` (9), against the twin: `lines` against `str::lines` on
  5,000 random texts; every day of the years 0000-0003,
  1968-1971 and 9996-9999 (formatted, parsed back, and as a date), 40,000 random times and
  the ends of `i64`, 5,000 mangled times, 5,000 random strings and 5,000 times with a random offset
  (hours 0 to 29, minutes 0 to 69, either sign), through
  `format_rfc3339`, `month_key`, `parse_rfc3339`, `WhenDate` and its bounds; 4,000 random
  globs and paths (with newlines, tabs, backslashes, `#`, spaces and capitals among the
  bytes)
  through every function of `glob.rt`, each compiled `PathGlob` against five paths; 3,000 random strings (built from
  the characters and words the parsers treat specially: Unicode spaces, `İ`, `Σ`,
  brackets, `@`, `:`, `*`), the exact kind and signal names, and every word and address
  of the AI and bot lists in nine forms each (alone, beside a name, as each part of an
  address), through `tokens`, `non_empty`, `parse_person`, `signal_code` and
  `AuthorKind::parse`, and each as a name, an address and both through `names_an_ai` and
  `person_kind`; 6,000 random pairs through `names_an_ai`, `person_kind`,
  `tool_matches` and `model_matches`; every code, every
  pair of kinds through `kind_cmp` and `same_kind`, and every list of up to three kinds
  through `combine_kinds`; the values of the twin's trailer unit tests under five keys,
  a block of 1,100 distinct trailers (past the cap) and one of 3,000 repeats, and 8,000
  random messages, through `trailer_block` and `parse_trailers`, with `signal_cmp`
  against the twin's `Ord` on every pair of their signals; `signal_cmp` and `opt_cmp`
  against the twin's derived `Ord` on every pair of 300 random signals (every kind,
  signal name and tier, absent and present texts); 1,500 random `.mailmap` files
  (rows, `resolve` for 70 fixed name/address pairs and for every piece of each line) and
  1,500 random `CODEOWNERS` files (rules, rows, and `owning_rule` and `owners_of` for 16
  fixed paths and one random one each).

Planting a bug in `?` of a `CODEOWNERS` pattern, and dropping the `//` test of
`Assisted-by`, failed 4 tests, 3 of them differential.

- `src/differential_codec.rt` (11), against the twin's `model.rs`, `codec.rs` and
  `postings.rs`. The twin builds 27 indexes with its own ingest from its in-memory
  repository (`testkit::MemRepo`): its story with notes on two commits (at the default
  `max_text_bytes` and at 16), 24 random histories (edits and removals of Rust, Python,
  Markdown and binary files, branches merged back, three authors, clocks that go back,
  trailers of every tier and a bot, git-ai notes on a third of the commits, in both
  note path forms; in half of them trees past the budget, so skipped commits, and in a
  quarter a notes commit past it), and the empty index. Each encoding is decoded here and encoded back
  to the same bytes, and every lookup is compared with the twin's index: every string
  and `find`, the head, every commit's row and parents, `commit_seq`, `changes_of` and
  `change_at` for eleven paths, `touches_of`, `trailers_of`, `note_contribs_of`,
  `attrs_of` for every commit and past the end, `symkey` for every key and two
  non-keys, `cmp_symkeys` on every pair, skipped commits and the note header. Then both
  decoders get the same damaged bytes and must agree (the same error message, or both
  accept, encode to exactly those bytes, and answer every lookup above alike): every truncation of the story and flipped
  bits 0, 3 and 7 of every byte; header fields; every byte of every section of four
  indexes set to other values (ten for the story) with the sums written again, which
  meets at least 20 distinct errors; 3,000 rounds of random damage, resealed or not and
  cut short, and 300 random byte strings; and 31 contradictions between rows (the
  twin's list, plus tiers and signals out of range or in the wrong table, and broken
  string pools, a repeat named before a broken offset). Also the empty index's bytes,
  ids of two lengths (`Unencodable`), the message of every `CodecError` variant against
  the twin's `Display`, the twin's `strings_are_named_by_position`, the time casts at the ends of
  `i64`, `run_from` from six starting commits of every index, with the keys, and every
  index with its ids widened to SHA-256 (encoded here, decoded and encoded back by the
  twin to the same bytes, then 200 resealed damages each).

Planting two bugs in `decode` (a broken string named before an earlier repeat, and tier
4 accepted) failed 2 tests, both differential (`resealed_damage_gets_the_twins_answer`
and `rows_that_contradict_one_another_are_named_as_the_twin_names_them`).

- `src/differential_notes.rt` (6), against the twin's `notes.rs`: the twin's fixtures
  (every record kind, two sessions of one tool, a session with no lines, a note with no
  records, keys the metadata lacks, ties at one line, odd shapes, and the nine
  unrecognised inputs), 29 more edge cases (Windows line ends and a lone `\r`, every
  quoting of a path, Unicode space around and inside entries, ties broken by last line
  and then by contributor, one path written twice, records filed under the wrong map,
  records that are not objects, duplicate JSON keys, blank, padded and non-string text
  fields, session keys with several `::`, signs, overflow and spaces in ranges, the
  divider padded, doubled or last, and invalid UTF-8 in a path, a key and the
  metadata), the byte cap (at it and one past), the path cap, and the range cap (100,000
  keys kept of 105,000, a better range for a kept key arriving after the cap, a path
  first named after it), then 4,000 random notes built from paths, keys, range pieces
  and six metadata objects, comparing contributors, paths, ranges and `path_of`;
  `parse_ranges` on 4,016 lists; and `annotated_commit` on 15 fixed paths and 2,000
  random ones (fan-out levels, capitals, SHA-256 lengths), as hex.

Planting three bugs in `parse_note` (ties broken by the greater contributor, one range
fewer than the cap, a lone `"` read as the empty path) failed 2, 1 and 2 tests, all of
them in `differential_notes.rt`.

## Library gaps

- **No verified sort in `std`.** An O(n log n) `sort_by` with a contract (sorted, a
  permutation) would replace the binary insertions in `order.rt`.
- **Slice `get` is opaque to the default tactic** (it gives a `Gets` fact that the
  proofs could not use), so the code indexes after an explicit bound check.
- **`==` on `core::cmp::Ordering` is opaque**, so comparisons are `match`es.
- **`str::lines` is an iterator whose `for` loop needs a measure** that the library
  doesn't give: the proved build asks for `remaining.at_most lines.result < endless` of
  `str-split-impl-Iterator-for-Lines-a-members`, which no lemma in `library/core`
  answers (`grep -RnE 'Lines' library/core/src/str/split.rt` and the core specs), so
  `text::lines` splits by bytes.
- **Signed literals in clauses**: a clause reads an `i64` as `ℤ`, and a numeral there is
  a `ℕ` (`neg_of_nat` is needed for a negative bound), so `when.rt` keeps its arithmetic
  in `u64` where a range has to be stated.
- **`&&` does not carry its left side's fact to its right side** in the proved build:
  `if p < used.len() && used[p]` leaves an index goal, so such checks are nested `if`s.
- **Slicing a `str` (`&s[a..b]`) asks for a proof that both ends are character
  boundaries**, which no lemma about `find` or a byte scan gives, so `notes.rt` slices
  with `str::get` (an `Option`) and `split_once`.
- **No `Hash` for ids**: `exo_git_rt::Oid` has no `Hash` or `Ord`, so `gitload` keeps a
  sorted list of this crate's ids instead of the twin's `HashSet<Oid>`.

## Proof layout

- `specs/Order.antt`: the orders (`compare`, `by_id`, `stamp_at`), `Sorted` (strict, by
  positions) and `mem`.
- `specs/Graph.antt`: `stamps_of`, the stamps of a graph's rows. `specs/Walks.antt`:
  `unseen`.
- `specs/Codec.antt`: `le32`, `fnv_step`, `fnv_from`, `fnv`. `specs/Notes.antt`: `Inside`.
- `specs/Contrib.antt`: `kind_code`, `kind_name`, `has`, `combine`, `Each`, `TrailerRow`.
  `specs/Glob.antt`: `Segment`, `Segments`, `NoStar`. `specs/Owners.antt`: `row_count`.
- `proofs/Signals.antt`: `each_snoc`. `proofs/Text.antt`: `segments-snoc`,
  `no_star_append`, `inside-snoc`.
- `proofs/Facts.antt`: the orders are total with no ties (`compare_total`,
  `compare_equal`); members of appended, sliced and inserted lists; `sorted_insert`
  and `absent` (the steps of binary insertion); `unseen_set`; `sorted_unique` and
  `determined`.
- `proofs/Invariants.antt`: the invariant and measure of every loop.
- `proofs/Lib.antt`: the default tactic, and the answers it leaves: the binary search
  in `place`, the clauses of `insert_sorted`, `insert_new`, `holds_at` and `stamp_at`,
  `decode`'s people clause, and `push_range`'s clause (a range pushed in bounds keeps
  every range in bounds).

## Size and build time

| Part | Files | Lines | Without blanks and comments |
| --- | --- | ---: | ---: |
| Code | `src/` (20 files, tests aside) | 5,865 | 4,682 |
| Specs | `specs/*.antt` | 177 | 112 |
| Proofs | `proofs/*.antt` | 943 | 774 |
| Tests | `src/tests*.rt`, `src/differential*.rt` | 3,493 | 3,084 |

The crate is past the thousand lines `CONVENTIONS.md` asks for. The clean split is
along the twin's modules: the text parsers (`when`, `glob`, `contrib`, `trailers`,
`mailmap`, `owners`, `text`) need nothing from the commit graph and can be their own
crate, `exo_history_text_rt`, once the queries that read them are ported here and the
dependency can be named. Of these, the text parsers are 1,994 lines of code, 76 of specs, 264 of proofs (nearly
all loop invariants) and 1,198 of tests. The rows, the codec and the postings are 1,721
lines of code, 19 of specs, 66 of proofs and 749 of tests; they read the commit graph's
rows, so they stay in this crate. The notes are 640 lines of code, 10 of specs, 65 of
proofs and 375 of tests.

On a warm Bazel cache, with `--local_resources=cpu=4`, a change to one module re-checks
the crate in 6 to 9 s (`bazel build`, critical path), and `bazel test` builds and checks
the test harness in about 40 to 100 s and runs the 74 tests in about four seconds. A `.dev` run
takes 2 to 10 s. The proved build of the whole crate, from the shared disk cache, takes 30
to 50 s.
