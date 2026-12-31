# exo_history_rt

The native Rattle rewrite of `//crates/exo_history` (issue #10): the commit graph
(how a tracked ref's commits are read, numbered and walked) and the text parsers the
history model reads commits and repository files with (dates, globs, attribution
signals, trailers, `.mailmap`, `CODEOWNERS`), the index's other rows and their bytes
(the codec), the run postings, the git-ai notes, the ingest that writes an index's rows from a
repository (`build`, `extend`, `refresh_notes`), and the queries that answer from an
index (`log`, `commit`, `signals`, `activity`, `churn`, `owners`, `resolve_when`), and
the two that read file contents again (`blame`, `pickaxe`), with the symbols of eleven
languages (`SyntaxExtractor`, on `exo_code_rt` and `exo_syntax_rt`). The
port was done in a series of PRs; see "Port status". It is written in plain
Rattle (`.rt`) with contracts, AnTT specs and proofs. Its crate and Bazel target are
`exo_history_rt`, so that its differential tests can link the Rust twin beside it.

## What is ported

| This crate | The twin | What |
| --- | --- | --- |
| `source.rt`: `Source`, `SourceCommit`, `first_parent_chain`, `ancestors`, `reachable`, `Error` (`invalid`, `code`, `message`) | `source.rs` | The commits a walk reads, the two walks over them, and what one tip reaches past another |
| `repository.rt`: `Repository`, `GitRepository`, `Person`, `CommitInfo` (`subject`, `body`), `subject_of`, `body_of`, `Change`, `FileRef`, `changes_of_commit`, `SMALL_FILE_MAX_BYTES`, `small_file`, `load_mailmap`, `load_codeowners`, `map_err` | `source.rs` (the trait), `gitsource.rs` (`RepoSource`) | What the queries read from git beyond the graph, as a trait, and its implementation over `exo_git_rt` |
| `ingest.rt`: `build`, `extend`, `RefStats` | `ingest.rs` | Numbering: the chain, the commits each chain commit brings in, `by_oid` |
| `graph.rt`: `Graph`, `CommitRow` | `model.rs` (`Index`) | The commit rows: id, parents, committer time; the chain; `by_oid` |
| `lookup.rt`: `Lookup` | `lookup.rs` | `chain_ord` and `by_time` |
| `walk.rt`: `Range`, `Walk`, `reached` | `query.rs` | The walks of a range, with cursors |
| `order.rt`, `oid.rt` | `Vec::sort_by`, `exo_git::Oid` | The three orders, binary insertion, ids as the orders compare them |
| `gitload.rt`: `load_through`, `load_new`, `load`, `load_from`, `from_git`, `checked`, `to_git` | `gitsource.rs` (commits), `source.rs` (`ancestors`) | Reading the commits some heads reach from any `Repository`, and from a repository on disk with `exo_git_rt` |
| `when.rt`: `format_rfc3339`, `parse_rfc3339`, `WhenDate` (`parse`, `upper_unix`, `lower_unix`), `month_key` | `when.rs` | RFC 3339 and calendar dates, `When` bounds, the month key of `activity` |
| `glob.rt`: `segment_match`, `segments`, `path_glob_segments`, `PathGlob` (`new`, `matches`), `path_glob_match`, `path_glob_prefix` | `glob.rs` | `PathGlob` over changed paths |
| `contrib.rt`: `AuthorKind` (`as_str`, `parse`, `code`, `from_code`), the four signal names, `signal_code`, `signal_from_code`, `Signal`, `tokens`, `names_an_ai`, `non_empty`, `parse_person`, `person_kind`, `combine_kinds`, `tool_matches`, `model_matches` | `contrib.rs` | Attribution signals and the human/ai/unknown labels |
| `trailers.rt`: `MAX_TRAILERS`, `parse_trailers`, `trailer_block` | `trailers.rs` | `Co-authored-by`, `Assisted-by`, `ai-assisted-by` in the trailer block |
| `mailmap.rt`: `Mailmap` (`parse`, `is_empty`, `resolve`, `identities`), `Identity` | `mailmap.rs` | `.mailmap`, git's four forms, and the `identity` rows |
| `owners.rt`: `CODEOWNERS_PATHS`, `OwnerLine`, `OwnerRow`, `parse_codeowners`, `owner_rows`, `owning_rule`, `owners_of` | `owners.rs` | `CODEOWNERS` rules, the `owner` rows, last matching pattern wins |
| `text.rt`: `lines` | `str::lines` | Lines as the twin's parsers split them |
| `model.rt`: `PARSER_SET`, `AI_NOTES_REF`, `DEFAULT_MAX_TEXT_BYTES`, `Strings` (`len`, `is_empty`, `get`, `push`, and `find`), `People`, `ChangeStatus`, `ChangeRow`, `SymKey`, `Touch` (`letter`, `code`, `from_code`), `TouchRow`, `ContribRow`, `AttrRow`, `NoteRows`, `Index` (`new`, `head`, `commit_seq`, `parents_of`, `changes_of`, `change_at`, `touches_of`, `trailers_of`, `note_contribs_of`, `attrs_of`, `symkey`, `cmp_symkeys`) | `model.rs` | The index's rows, the string pool and the lookups by commit |
| `codec.rt`: `FORMAT_VERSION`, `CodecError` (`message`), `encode`, `decode`, `fnv1a` | `codec.rs` (with `exo_text::run::fnv1a`) | The index as bytes, the same bytes as the twin's, and every check of `decode` |
| `postings.rt`: `RUN_KIND`, `path_key`, `symbol_key`, `run_from` (as `Postings`), `run_data`, `encoded_len` | `postings.rs` (with `exo_text::run::encode_run`) | The commits of a path or a symbol as sorted-run postings |
| `delta.rt`: `SymbolSpan`, `Extractor`, `NoSymbols`, `SyntaxExtractor`, `Opaque`, `Content`, `Contents` (`new`, `sides`, `text`, `delta`), `MAX_DIFF_BYTES`, `Delta` (`none`), `is_binary`, `line_hunks`, `symbol_touches` | `delta.rs` | One changed path's two contents, line counts and touched symbols, with `exo_diff_rt`'s line diff |
| `query.rt`: `CHURN_DAYS`, `DETAIL_MAX_FILES`, `DETAIL_MAX_SYMBOLS`, `SymbolLookup`, `View`, `AuthorFilter`, `HistoryQuery`, `FileChange`, `SymbolTouch`, `Contrib`, `Commit`, `Signals`, `ActivityGroup`, `ActivityTally`, `Churn`, `ResolvedAs`, `Resolved`, `WhenBound`, `resolve_when`, `range_of`, `range_of_log`, `walk_source`, `walk_of`, `PathSpec`, `changes_matching`, `author_filter_unsupported`, `person_key`, `Filter` (`build`, `kind_of`, `has_signal`, `accepts_symbol`, `accepts_author`, `accepts_scope`, `accepts`, `accepts_scope_any_parent`, `accepts_any_parent`, `person`), `bound_detail`, `without_detail`, `to_commit`, `commit`, `log`, `signals`, `activity_tallies`, `activity`, `churn`, `owners`, `author_keys` | `query.rs` | The queries: a `When` resolved, the filters of a `history` call, and the answers built from index rows |
| `rows.rt`: `RefStats`, `build`, `extend`, `refresh_notes` | `ingest.rs` | The whole index from a `Repository` and an `Extractor`: the graph (by `ingest.rt`), then each new commit's people, changes, symbol touches, trailer rows, the sorted symbol keys and the note rows |
| `blame.rt`: `FileHistory` (an `exo_diff_rt::History`), `BlameSpan`, `blame_hunks`, `blame` | `blame.rs` | Which commit last changed each line of a file, with `exo_diff_rt::blame` |
| `pickaxe.rt`: `SCAN_MAX_CHANGES`, `SCAN_MAX_BYTES`, `SCAN_MAX_DIFF_LINES`, `LineMatch`, `Needles` (`new`), `split_lines`, `Scan`, `DiffMatch`, `ScanFrom`, `scan_diffs`, `pickaxe` | `pickaxe.rs` | The commits whose diff adds or removes a line that matches, with the lines |
| `notes.rt`: `NOTE_TIER`, `NOTE_MAX_BYTES`, `NOTE_MAX_RANGES`, `NOTE_MAX_PATH_BYTES`, `NoteRange`, `ParsedNote` (`path_of`), `unread_note`, `parse_ranges`, `parse_note`, `annotated_commit` | `notes.rs` | Git AI authorship notes (`refs/notes/ai`, version 3): contributors and line ranges, with the JSON read by `exo_json_rt` |

`CommitRow` keeps the three fields the walks read.

## Port status

Ported so far: the commit graph and walks (PR #50), the text parsers (PR #82), the
model's rows, the codec and the postings (PR #109), `gitload` on `exo_git_rt` (PR #128),
the git-ai notes (PR #135, reading JSON with `exo_json_rt`), the `Repository` trait
with `GitRepository`, `delta.rs` with `NoSymbols`, and the queries of `query.rs` (with
`exo_diff_rt`'s line diff, `//rattle/crates/exo_diff:exo_diff_rt`) (PR #169), the rest of
`ingest.rs` (`rows.rt`: `build`, `extend` and `refresh_notes` fill every row of the
index, with `NoSymbols` or any `Extractor`; PR #215), the diffing functions made total
once `exo_diff_rt` was (PR #226), `blame.rs` and `pickaxe.rs` (PR #276), and the
twin's `SyntaxExtractor` (PR #296): the language of a path (or of a `#!` line) from
`exo_code_rt::detect_lang` (`//rattle/crates/exo_code:exo_code_rt`) and the definitions
from `exo_syntax_rt::extract` (`//rattle/crates/exo_syntax:exo_syntax_rt`, all eleven
languages since its PR #186), where the twin reads the Rust `exo_code` and
`exo_syntax`. Until then the ingest here was tested with the twin's extractor
wrapped as an `Extractor` (decided with the coordinator, issue #10). The last two
public functions, `source::reachable` (which nothing in the twin calls) and
`postings::encoded_len` (on `exo_text_rt::run::encode_run`,
`//rattle/crates/exo_text:exo_text_rt`), followed in their own PR. Every public function of
the twin now has a counterpart here, and every public type but `RepoSource` (here
`GitRepository`). Its `testkit` (the
in-memory `MemRepo`) has none either: the tests here use the twin's. The twin's
`ingest::build` and `extend` are `rows::build` and `extend` here; `ingest.rt` keeps
the commit graph's numbering, which they call.

`gitload` reads repositories with `exo_git_rt` (`//rattle/crates/exo_git:exo_git_rt`), and
the change rows use its `ChangeStatus` (PR #128). Ids stay this crate's `oid::Oid`, a
33-byte key, and `from_git`/`to_git` (total) convert at the edge: `exo_git_rt::Oid` has
private fields, no `Ord`, and no clause about its bytes beyond their length, so the
order proofs here (`oid_cmp` is `text_cmp` on the key) could not be stated over it
without a contract in `exo_git_rt`. `Repo`'s reads are `#[unconfined] #[partial]` in
`exo_git_rt`, so `GitRepository`'s methods, `load` and `load_from` are so too. The
queries, the deltas, the ingest (`build`, `extend`, `refresh_notes`), `load_through`
and `load_new` are written over the `Repository` trait and are total over any
implementation, with `exo_diff_rt`'s line diff, which is total too (it was not when
the deltas and the queries were ported, so the diffing functions were `#[partial]`
until PR #226). `blame` and `pickaxe` are total over any `Repository` too, and
`SyntaxExtractor` is total, as `exo_code_rt::detect_lang` and `exo_syntax_rt::extract`
are.

## What is proved

`bazel build //rattle/crates/exo_history:exo_history_rt` proves all of the following, with
no goal left open and no `proved = False`, `unproved` or axiom. That covers every
function but `gitload::load` and `load_from` and `GitRepository`'s methods, which are
`#[unconfined] #[partial]` (see Not proved).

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

### The queries, the deltas and the `Repository` functions

`repository.rt` (but `GitRepository`'s methods), `gitload::load_through`, `query.rt`
and `delta.rt` are total over any `Repository`, given that its methods return: whatever they return (ids the
index does not hold, cycles, parents that are missing, huge blobs), no query panics,
overflows, reads out of bounds or runs forever. Every walk of a query is bounded by the
length of the graph; `load_through` finds at most `limit + 1` commits (the last is the
limit error), and between two finds its pops (`next_commit`) are bounded by the stack's
length. The queries call it with `limit` = `usize::MAX`, so there the proof gives an end
but no useful bound: in practice each id is read once, so it reads the commits `since`
reaches, as the twin's `ancestors` does, and the reads of parents the repository lacks
are not counted. Also bounded: the open-addressing table of `Contents` by its size,
the merge of `symbol_touches` by the two span lists (`(length old - i) + (length new -
j)`), and the sums of lines saturate. The line diff is `exo_diff_rt`'s, called within
its `requires` (both contents under 2^32 - 1 bytes, which `Contents` ensures by treating
a longer blob as over the size limit). With loop invariants, it also proves:

- **`tally_at` returns the position of its group** (`result < length groups`), and
  `known_at`'s halving search returns `Ok` only within the cache and `Err` at most at its
  end, so every index the activity and filter code takes from them is in bounds.
- **`gitload`'s search of the ids seen** returns `Ok` only within the list and `Err` at
  most at its end.

### The ingest (`rows.rt`)

All of `rows.rt` (`build`, `extend`, `refresh_notes` and their helpers) and `load_new`
are total over any `Repository` and `Extractor`, given that their methods return. Every
loop has a measure: the binary
insertions of `by_path`, `by_key` and `merge_symkeys` halve `hi - lo`, and the merge of
the sorted symbol keys moves one of its two positions each pass
(`(length sorted - i) + (length fresh - j)`). `load_new` is `load_through`'s walk with
the commits the graph already holds left out, so its bounds are `load_through`'s.
Commit numbers stop below `NONE`, as the graph's do (see above); a string id or
symbol key id that would not fit a `u32` is refused with the twin's `internal` error
(`the history index cannot number more than 2^32 ...`), and the ordinals of note rows
saturate. With contracts it also proves:

- **The three searches by halving** (`Pool::search` of the string pool, `KeyTable::search`
  of the symbol keys, `note_at` of the notes listing) return `Ok` only within their list
  and `Err` at most at its end, so every insertion and index they lead to is in bounds.

### Blame and the pickaxe (`blame.rt`, `pickaxe.rt`)

`blame`, `blame_hunks`, `pickaxe`, `scan_diffs` and the rest of both modules are total
over any `Repository` (and any `LineMatch`), given that their methods return. The walk
of a blame is `exo_diff_rt::blame`, total and bounded by its `BlameLimits`; `FileHistory`
only reads through the `Repository`. A pickaxe's walk is a query's walk (bounded by the
length of the graph), its loops run over lists, and `diff_work`'s two loops move one
line each pass (`length old - prefix`, `length old - suffix`, with the invariant that
`prefix + suffix` stays within both sides, so that every index is in bounds and the
subtractions do not wrap). The line diff is called within `exo_diff_rt`'s `requires`.
With a contract it also proves:

- **`find_commit`**, the halving search of the commits a blame has dressed, returns
  `Ok` only within the list and `Err` at most at its end, so every index and insertion
  it leads to is in bounds.

## Not proved

- **The walks' results have no functional spec.** Which commits `ensure` numbers in
  which order, what `Walk::next` yields for a range, and what `first_parent_chain`,
  `ancestors` and `reachable` return are not tied to a spec; they are proved to end and to be safe, and
  the differential tests check them against the twin (see Tests). A spec of
  reachability in AnTT (the least set closed under parents) and of the numbering would
  be the next step; the walks' invariants would then say "the flags are what the
  stack's commits reach, plus what is marked".
- **`extend` equals `build`** is the twin's documented promise, of `ingest::extend` (the
  graph) and of `rows::extend` (every row). It is checked by the tests (from every build
  to every head, and for the rows from every story commit to every other and on random
  pairs), not proved.
- **The rows `rows::build` and `extend` write have no functional spec**: that strings and symbol keys are numbered by first use, that `symkeys_sorted`
  is sorted by `cmp_symkeys` and holds every key once, that `by_path` and `by_key`
  sort stably, and that the note rows are those of `refs/notes/ai` are tested against
  the twin (compared as the codec's bytes), not proved. `Pool` keeps its ids sorted by
  their strings' text and `KeyTable` by the three string ids of each key, which their
  searches rely on to find an entry; that is not a clause either (a miss would add a
  repeated string or key, and the bytes would not be the twin's).
- **`Source::new` sorts by id with each id once**, and so **`find` finds every id the
  source holds**, are not contracts: `find`'s `found` clause covers what it returns,
  not what it misses. A missed id would read as a missing commit (where history
  starts); the differential tests would see it.
- **A walk need not yield distinct commits.** Off the chain, a first-parent cycle in
  the graph's rows makes `own_chain` repeat commits until it has as many as the graph,
  as the twin's does. The tests check that no walk is longer than the graph.
- **`gitload::load` and `load_from`** read a repository through `GitRepository`, whose
  methods call `exo_git_rt::Repo`'s `#[unconfined] #[partial]` reads, so these two are
  as well and promise memory safety only. They are thin: the walk is `load_through`,
  which is total and so proved to end (at most `limit + 1` commits are found: the one
  past the limit is found, then refused; reads of missing parents are not counted). The rest of `gitload.rt` (`from_git`, `to_git`,
  the sorted search of the ids seen) is total. An id from `exo_git_rt` that
  `Oid::from_raw` refuses (none should be: every `exo_git_rt::Oid` is 20 or 32 bytes) is
  an `internal` error wherever `load_from` and `GitRepository` read one (`checked`), not
  the zero id; `GitRepository::resolve_ref` reads it as no ref.
- **The queries have no functional spec.** Which commits `log` returns, in which order,
  what `Filter` accepts, how `activity` groups and orders, and what `resolve_when`
  resolves are tested against the twin, not proved; the proofs cover totality and the
  bounds above. That `add_author` and `tally_at` keep their lists sorted is not a clause
  either (the tests compare the sorted results).
- **Blame and the pickaxe have no functional spec.** Which commit a blame names for a
  line is `exo_diff_rt::blame`'s (whose own NOTES say what it proves); that the spans
  and their commits, the errors, and which commits a pickaxe matches with which lines
  are the twin's is tested, not proved. That `find_commit`'s list stays sorted by id is
  not a clause (a miss would dress a commit twice, with the same answer), and neither is
  that `diff_work` counts the lines between the common start and end.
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
  `src/tests_text.rt`, `src/differential_text.rt`, `src/differential_codec.rt`,
  `src/differential_notes.rt`, `src/differential_queries.rt`, `src/differential_rows.rt`,
  `src/differential_blame.rt` and `src/differential_symbols.rt` are in the Rust dialect, and the differential tests are `#[unconfined]` because they call the
  twin.

## Deliberate differences from the twin

The differential tests check that these give the same results on the same inputs,
except where a point below names an input on which they differ.

- **The walks read a `Source` list; the queries read a `Repository` trait.** The twin
  has one `Source` trait, which the walks and the queries both read on demand. Here the
  walks of `walk.rt` take a `Source` that holds the commits up front, sorted by id, and
  finds them by binary search, so that their measures can name it; the trait the twin's
  queries read through is `Repository` (`repository.rt`, the same methods with this
  crate's ids). A query builds the `Source` its walk needs from the `Repository` first
  (`query::walk_source`): `until` when the index has no row for it, `since` when it does,
  and otherwise everything `since` reaches (`gitload::load_through`, as the twin's walk
  reads it through `ancestors`), so the queries see what the twin's see. Called directly,
  `Walk::new` with a source from `gitload::load` reads a `since` outside the head's
  history as `not_found` where the twin would read it from git: load the source from
  those commits too. A repeated id keeps its first commit.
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
  SHA-1, 1 for SHA-256), so that byte order is `exo_git::Oid`'s derived `Ord`. It
  derives `Ord` (that same byte order) and `Drop` as well, since `exo_diff_rt::blame`'s
  commits and blobs must be `Ord`, and its `BlameHunk<C>` holds them by value.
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
  place of `Default`, and `find` (a scan, which the tests use; the ingest keeps a
  `Pool`); `Index` has no
  `PartialEq` or `Debug` (the tests compare encodings and lookups). The lookups by
  commit are four small binary searches, one per row type, where the twin passes a
  function pointer (a call through a function pointer is not total here; a generic call
  of a trait method is, which is how the queries call a `Repository`).
  `change_at` returns the row by value (rows are `Copy`).
- **Postings** are returned as `Postings { ids, entries }`, the parts of the twin's
  `exo_text::run::RunData` (its `kind` is `RUN_KIND`, `removed` is empty); `run_data`
  makes them an `exo_text_rt::run::RunData`, which `encoded_len` takes as the twin's
  takes its `RunData`.
- **`reachable`** returns a flag per position of the source, as `ancestors` does here,
  where the twin returns a `HashSet<Oid>`; the same commits are flagged.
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
- **`GitRepository`** is the twin's `RepoSource` over `exo_git_rt`, with `exo_git_rt`'s
  error messages (the variant's prefix written out, as `exo_git_rt`'s `Display` is not
  total). It is tested against `RepoSource` on a repository on disk, through `gitload` and
  through every query (see Tests).
- **Deltas.** Contents of 2^32 - 1 bytes or more are over the size limit whatever
  `max_text_bytes` says (`MAX_DIFF_BYTES`), since `exo_diff_rt` diffs only shorter ones;
  the twin diffs any size under its limit (the default limit is far below). The twin's
  `HashMap<Oid, Content>` of kept contents is an open-addressing table of this crate's
  ids (`OidTable`), and the twin's cache of the last 4,096 symbol lists is not kept: an
  extractor is pure, so it changes only the work. `is_binary` is `exo_diff_rt`'s, as
  the twin's is `exo_diff`'s. `by_key` orders spans by binary
  insertion, and `symbol_touches` merges with explicit positions. `SyntaxExtractor`
  reads the language and the definitions with `exo_code_rt` and `exo_syntax_rt`, which
  are tested against the Rust `exo_code` and `exo_syntax` in their own crates; their
  differences, if any, are theirs (see their NOTES), and the tests here compare the
  symbols that come out.
- **Queries.** The twin's `HashMap`s and `HashSet`s become sorted lists searched by
  halving: the activity groups are kept sorted by key as they arrive (the twin sorts its
  arrival-order list at the end, so the results are the same), each group's authors are
  a sorted list (as the twin's), and `Filter` caches what it knows of each
  (name, email) in a sorted list. `SymbolLookup` holds the symbol keys by qualified name
  and the touches by key, sorted once with `sort_unstable` (`View` carries it beside the
  `Lookup`, where the twin's `Lookup` holds both lists). Messages that quote a value
  quote it with `{:?}` as the twin does. Line sums saturate, as the twin's.
- **Rows `decode` would refuse.** On an index whose rows contradict one another (which
  `decode` does not hand out), the queries carry on where the twin would panic: a time
  out of range reads as 0, a chain entry or symbol key out of range is skipped, a
  missing id reads as no match, the walks stop after as many steps as the graph has
  commits, and counts saturate.
- **The ingest** (`rows.rt`). The twin's `Ingest` reads each commit as it numbers it
  and writes its rows at once. Here the commits are first read into a `Source`
  (`gitload::load_new`, which leaves out the ones the index holds, or `load_through`
  when the index is built again), numbered by `ingest::extend` (the graph alone, as
  before), and then read again one by one, in number order, for their rows; so the
  strings, the symbol keys and the rows come in the twin's order. The order of reads
  differs, so when a repository fails on two objects the error is the one met first
  here, not necessarily the twin's (the tests plant one fault at a time, on every
  commit and on note and file blobs, in builds and in extends of the story, and fail
  a refresh's listing or all of its note reads, and get the twin's error, and after a
  failed refresh the twin's index). Likewise of two
  limits (2^32 strings, parents or commits) the one named is the first met here: the
  graph's are met before any string is interned. Each commit is read twice here (the
  twin reads each at least twice), but an extend that turns into a rebuild reads the
  new commits a third time (once to find that the old head is not on the new chain,
  then twice for the rebuild), so a repository whose reads of one commit fail
  only from the third on fails here and not in the twin. The two reads are used for
  different fields: the graph (parents, committer time, numbering) is from the first
  here and the people, the diff and the trailers from the second, where the twin
  takes them all from its second; so a repository whose answer for one commit changes
  between reads (a `git replace` or graft changed mid-ingest) can give a different
  index. The row of a commit is the numbered id's, and its diff that id's against its
  first parent, also when the `Repository` answers a read with a `CommitInfo` whose
  `oid` is another id (the twin writes and diffs the id it is given back);
  `GitRepository` and `MemRepo` give back the id asked for. A commit's trailer rows
  are at most `MAX_TRAILERS`, so their ordinals and the note rows' base fit a `u32`
  (here they would stop or saturate, where the twin's `as u32` would wrap).
  `extend` to the index's own head reads no commit (the notes are synced, as in the
  twin); to a commit the index already holds
  it builds again (`rewritten`) without a walk, which is the twin's answer on any
  history without a cycle (the index holds only the old head's ancestors, so the old
  head is not on the new head's chain). The twin's `HashMap`s from text to string id
  and from `SymKey` to key id are `Pool` and `KeyTable`, the ids sorted (by text, and
  by the key's three string ids) and searched by halving; as in the twin, of two equal strings in a pool (which `decode`
  refuses) the later id is found. The changes of a commit are sorted by path and its
  touches by key with stable binary insertions (the twin's `sort_by` is stable). A
  commit's touches never share a key (a key names its path, each path is one change,
  and `symbol_touches` gives each identity once), so an unstable `by_key` gives the
  same rows: planted, it is not caught, and cannot be. The new symbol keys are sorted the same way and
  merged into `symkeys_sorted`, as the twin's `merge_sorted`. `sync_notes` keeps the
  notes listing as a list sorted by commit id where the twin has a `HashMap`, with the
  same rule: of two paths that name one commit, the later in the listing wins.
  `ingest.rt`'s own `RefStats` (of the graph) has no `skipped`; `rows::RefStats`, the
  twin's, has.
- **Blame** (`blame.rt`). The twin dresses each commit a blame names once, with a
  `HashMap`; here the commits are kept in a list sorted by id and found by halving
  (`find_commit`), which gives the same answers. `blame_hunks` takes its
  `FileHistory` apart after the walk (it holds a `&mut R`, which Rattle cannot drop
  in a struct generic over `R`, see Library gaps).
- **The pickaxe** (`pickaxe.rt`). Its walk takes at most as many commits as the
  graph holds (as every query's here); no walk yields more (see Not proved), so the
  bound cuts none. A content pair of 2^32 - 1
  bytes or more is skipped before the line diff, as `exo_diff_rt` requires: `Contents`
  already treats such a blob as over the size limit, so this never happens, but it is
  what lets the call be proved within `requires`. `diff_work` saturates and floors at
  0 where the twin's sum could overflow (it cannot: both sides are lists in memory),
  the count of matching lines saturates, `lines_of` is `span_of` (positions, not a
  slice), and the resume commit is read only when its number is in the graph (it
  always is). The twin's whole-text check stops at the first expression that matches,
  as `either_matches` does.

## Tests

`bazel test //rattle/crates/exo_history:exo_history_rt_test` runs 98 tests:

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
  `//crates/exo_history` (`test_deps`), the twin reading it with `TwinSource`, an
  implementation of its `Source` trait. For each history, from every id (every commit,
  every parent, and two ids that are nowhere): `first_parent_chain` with three stops
  and `ancestors`, and `reachable` hiding nothing and hiding each id in turn (commits,
  parents the source lacks, ids nowhere); then `build`, comparing every row, parent, the chain, `by_oid`,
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
tests of the first version, 4 of them differential. In `reachable`, a hidden commit the source does not
hold looked up anyway, and the hidden commits not taken out, each failed all four
differential history tests; an `encoded_len` of 1 for a run the writer refuses, and a
`run_data` of another kind, each failed `run_postings_match_the_twin`.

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
  `i64`, `run_from` from six starting commits of every index, with the keys and
  `encoded_len` (never 0 for a run of an index), `encoded_len` of four runs the writer
  refuses (0 on both sides), and every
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

- `src/differential_queries.rt` (6), against the twin's `query.rs`, `source.rs` and
  `delta.rs`. The twin builds 24 indexes from its `MemRepo`: the story at its head, and
  with a side branch off its root that the index does not hold (as a `since` it hides
  only the root, so its pages are not empty); the
  story indexed one commit short of its head while `refs/heads/main` is at the head (so
  the last commit has no row and `HEAD` is not the indexed head), also at 16 bytes of
  text, with `b1` lost (`forget_commit`, a parent a walk from an unindexed `since`
  passes) and with `b2` lost (a merge's second parent); the story at 16 bytes of text;
  12 random histories (a third indexed one commit short); commits of exactly 500 and
  501 files, and of one file of 500 and of 501 functions; six commits 40
  days apart (churn's 90 days leave the first ones out; `CODEOWNERS` in `.github/`, at
  the root and in `docs/`; a `.mailmap` whose blob is missing); files `small_file`
  skips (a `.mailmap` that is a symbolic link, a `CODEOWNERS` over 4 MiB, so the one in
  `docs/` is read) with, past the index, a file that becomes a symbolic link, a file
  whose blob is missing, an edit and a file of exactly 16 bytes, also at 16 bytes of
  text (so the query's own diff leaves the grown file's lines out and counts the
  16-byte file's); and `CODEOWNERS` at the root and in `docs/` with a
  `.mailmap` of exactly 4 MiB (read). The story is also read with an empty index. This
  crate decodes the twin's bytes and reads the same repository through `Twin`, a test
  `Repository` over the twin's `Source` that shuffles each diff (the trait promises no
  order, so the queries' own sort is exercised), and both answer the same calls,
  compared field by field (hex ids, file status letters, touch letters, contributor
  kind, signal and tier, `cut`), or with the same error code, field and message:
  `resolve_when` both ways on every commit's id in full, abbreviated, too short, in
  capitals and padded, every indexed commit's time and the second either side and its
  day, refs (`HEAD`, `main`, `refs/heads/main`, a tag, bad ones) and junk (over 2,000
  calls, each input once per bound; over 500 calls resolve to a commit id, 50 to a ref
  and 500 to a date, but over `MemRepo` the id forms are resolved by the twin's
  `resolve_rev` through `Twin`: this crate's resolution of them is `GitRepository`'s,
  held to over 50 commit ids on disk below); 4,830
  random queries (path globs and paths, among them `src/net.rs`, which the story's merge
  changes against both parents, symbols, authors by person, kind, agent, model, `id` and
  `principal`, `since` and `until` among the commits or held by no repository,
  `first_parent`, `group_by` of every kind and invalid, limits 0, 1, 2, 3 and 100,
  `detailed`) through `log` with up to four cursors from its page and one random commit
  or unknown id as a cursor (over 100 expired), `signals`, `activity_tallies` and
  `activity`. Of the `log` calls with a limit above 0, over 1,000 are answered (over 500
  with a non-empty page, at least 5 holding a merge a path filter kept, and over 5 with
  a `since` the index has no row for) and over 100
  refused; over 300 `activity` calls give groups and over 500 are refused. Then `commit` detailed and not of every indexed commit, the
  commits past the index (at least 8 of them detailed, beside an index) and an id no
  repository holds, then `bound_detail` (500 files and 500 symbols are kept whole, 501
  are cut to 500) and `without_detail`; `churn` for five paths, `owners` (with lines from each `CODEOWNERS` case), and `author_keys`. The
  same comparisons run over a bare repository on disk written by the test (real trees, a
  merge, a symbolic link, an executable bit, a binary file, `CODEOWNERS` in two places,
  a `.mailmap`, a tag, a commit past the index, a branch the index does not reach, a
  shallow commit whose parent the repository lacks, and
  two commits whose ids share seven hex digits, so that prefix is an error), indexed by
  the twin with its `SyntaxExtractor` (so with symbol rows), read here by
  `GitRepository` over `exo_git_rt` and by the twin's `RepoSource` over the Rust
  `exo_git`, with 300 random queries and per-kind counts of the `resolve_when` answers. Also `subject_of` and `body_of` on 3,007
  messages, `symbol_touches` on 3,000 random span lists and hunks, `line_hunks` for
  every status over 64 pairs of texts, and `is_binary` at the 8,000-byte boundary. On
  disk too, `differential_blame.rt`'s blames (its 8 paths and one none holds, at every
  commit) and 300 random pickaxes, through `GitRepository`: over 100 blames answered,
  over 10 of them naming more than one commit, over 10 `blame_hunks` calls with a cut
  hunk, and over 3 matching scans with over 20 lines. All
  ids in these tests are SHA-1 (neither `MemRepo` nor the disk fixture makes SHA-256
  ones); SHA-256 ids are compared in `differential.rt` and `differential_codec.rt`.

Planting three bugs in `query.rt` (500 files cut at 499, a `since` date taking a commit
at the instant, ties in `activity` in descending key order) failed exactly the three
tests that cover them (`commits_churn_owners_and_author_keys_are_the_twins`,
`whens_resolve_as_the_twins_do`, `logs_signals_and_activity_are_the_twins`). Three more
(the agent filter ignored, `body_of` not skipping `\r`, `is_binary`, then written here,
looking at 7,999 bytes) failed `logs_signals_and_activity_are_the_twins`,
`subjects_and_bodies_are_the_twins` and `symbol_touches_and_line_hunks_are_the_twins`.
In `repository.rt`, a symbolic link read by `small_file` failed
`logs_signals_and_activity_are_the_twins` and
`commits_churn_owners_and_author_keys_are_the_twins` (over `MemRepo`), and `map_err`
rewording `not_found` failed `queries_over_git_on_disk_are_the_twins` and `gitload`'s
`load_agrees_with_the_twins_repo_source`, the two tests on disk. Each of these, planted
alone, was caught too: `by_path` not sorting, `Contents` ignoring `max_text_bytes`,
`docs/CODEOWNERS` before the root one (all three by
`commits_churn_owners_and_author_keys_are_the_twins`), and `small_file` refusing a file
of exactly 4 MiB (by that test and `logs_signals_and_activity_are_the_twins`); so were
cutting at 500 files or at 500 symbols, refusing a content of exactly `max_text_bytes`
(each by `commits_churn_owners_and_author_keys_are_the_twins`), accepting a merge whose
second parent is lost, and ignoring the second parent (by
`logs_signals_and_activity_are_the_twins`, the last also on disk).

- `src/differential_rows.rt` (7), against the twin's `ingest.rs`: `build`, `extend`
  and `refresh_notes` here and in the twin, compared as the codec's bytes of the index
  and the `RefStats`, or as the same error code and message. The histories are the
  twin's story, 24 random histories of `MemRepo` (the codec tests' corpus: trees past
  the budget, notes in both path forms, a notes commit past the budget), the story with
  `b2` (a merge's second parent) lost and the story with its root lost. A build from
  every commit each reaches, with `SyntaxExtractor` on each side (this crate's here,
  the twin's there, so with symbol rows) and `NoSymbols` at the default text limit, and
  with symbols at 16 bytes: over 300 indexes, over 100 with touches, over 20 with notes
  and over 20 with skipped commits, and heads the repository lost refused alike. Then
  `extend` from every story commit to every other (in all three stories), and 12
  random pairs in each random history, against the twin's `extend` and against a build
  from nothing of the new head (over 300 extended, over 50 of them rewritten). Then
  `refresh_notes` on the story's index: the ref unmoved, moved to new notes (one commit
  named by both path forms, a note of exactly 4 MiB, which is read, one over 4 MiB, one
  that is not JSON), moved again, a notes tree past the budget, and the ref removed;
  each side logs its listings and blob reads, and this crate does no more than the twin
  (none while the ref has not moved). Before each move is read, a refresh whose listing
  fails (the old rows and head are kept) and one whose note reads fail (the rows are
  dropped with the notes head, so the next refresh reads every note again): the same
  error, and the same index after it. And an extend to the story's head from each other
  commit after the notes ref moved (at least three of them along the chain), which
  writes every note row again. The refusals: an extractor that is not the
  index's, and a head no repository holds. On disk: a bare repository written by the
  test (commits committed by someone other than the author, one by an author and a
  committer who are both new, a merge with an executable bit, a symbolic link and a
  binary file, and `refs/notes/ai` in both path forms), built by `GitRepository` over
  `exo_git_rt` and by the twin's `RepoSource` over the Rust `exo_git` from each head
  with and without symbols, and from a head that is not there, and extended from the
  root to each head. Then faults planted one at a time, the same on both sides
  (`Faulty`, a twin `Source` over `MemRepo`, which this crate reads through `Twin`): in
  the story and eight random histories, every commit unreadable, unreadable after its
  first read (so on the ingest's second read here), and its diff failing; the notes
  listing failing; and each note's blob and up to six of the head's file blobs
  unreadable, missing, gone after their size was read, or failing after their size was
  read (over 150 builds refused with the planted error alike, and over 10 built with a
  note's blob missing or gone); the same faults in an extend to the story's head from
  each of its commits (over 50 refused alike); every diff naming each path a second time as a deletion
  (the first of a path is kept, as in the twin); and every commit read answering with
  another id, where this crate's index is the twin's over the true answers (the rows
  are the numbered ids', see Deliberate differences). Last, the story pairs of the
  extend test and 12 other random pairs in each random history, with symbols, logging
  each side's reads: this crate reads no commit and no blob the twin does not, and
  lists no more trees, and along the chain reads commits no more often than the twin
  (over 100 of them add commits along the chain, where only the new commits are read);
  every build of the fault test that succeeds reads commits no more often than the
  twin either.

Planting four bugs in `rows.rt` failed the tests that cover them: the first of two note
paths for one commit kept (`note_refreshes_are_the_twins`), an `extend` back to a
commit the index holds taken as a partial one (`extends_are_the_twins_and_builds`), the
new symbol keys merged in descending order (that test and
`builds_from_git_on_disk_are_the_twins`), and the subject interned before the committer
(`builds_from_git_on_disk_are_the_twins`, where commits have a committer who is not the
author). An unstable `by_key` was not caught; it gives the same rows (see Deliberate
differences). Eighteen more, each planted alone, were caught.
`planted_faults_are_the_twins` caught eight: a failing diff read as no change, a
missing note blob (at its size, and at its content) read as an error, a note blob whose
content read fails taken as unread, the repeated path kept, an unstable `by_path`, a
failing second read of a commit skipped, and the rows written under the id a read
answers with. `builds_from_git_on_disk_are_the_twins` caught the committer interned
before the author, and `note_refreshes_are_the_twins` caught a note of exactly 4 MiB
left unread. `extends_read_no_more_than_the_twins` caught `load_new` reading the commits
the index holds and every note read again on an unmoved ref; it and
`note_refreshes_are_the_twins` caught the unmoved notes listed again. A missing head
taken as no commit in `load_new` gives the same message here as the twin's (`no commit
...`) and was caught by `gitload`'s `load_agrees_with_the_twins_repo_source`. A notes
head recorded before the note rows are read (so a failed refresh leaves partial rows
that the next refresh keeps) failed `note_refreshes_are_the_twins`, and one more read
of each commit failed `planted_faults_are_the_twins` and
`extends_read_no_more_than_the_twins`. Last, an extend after the notes ref moved keeping
the old commits' note rows, and the note rows dropped before a refresh's listing fails,
each failed `note_refreshes_are_the_twins`.

- `src/differential_blame.rt` (8), against the twin's `blame.rs` and `pickaxe.rs`, over
  `differential_queries.rt`'s 25 indexes (the twin's 24 and the empty one) and its disk
  fixture (above).
  `blames_are_the_twins`: at the commits each case names (at most eight, indexed or
  not: the story's, or a random history's head and its parents), at the head and at an
  id no repository holds, for up to six paths and one none holds, `blame` with eight spans (none, one line, past the end, `[0, 1]`,
  `[3, 2]`, ...), limits 1, 2 and 100, detailed and not, compared span by span with
  each commit dressed and `cut`, or by error code, field and message; then
  `blame_hunks` under three small `BlameLimits` (4 diff lines, 2 commits, 60 units of
  work), hunk by hunk with each `cut`. Over 1,000 blames are answered (over 100 naming
  more than one commit), over 20 `blame_hunks` calls have a cut hunk, and blames are
  refused with `not_found`,
  `invalid_argument` and `internal` (a binary version). `pickaxes_are_the_twins`: 120
  random queries per index (`differential_queries.rt`'s, with one to three needles of
  words, an empty one and non-ASCII ones, either case; or, one in four, a test pattern
  that matches lines starting with `}`, `    `, `fn ` and so on, which skips the
  whole-text check), each from the start (half of them), after a commit or at a commit
  (a quarter each; one in eight of those an id nowhere), through `pickaxe` (commits, `truncated`, `resume`) and `scan_diffs` with no
  stop and with stops 0, 1 and 2 (every matching line as the diff shows it, and its
  count). Over 2,500 scans, over 40 matching (over 5 anchored, at least 3 after and 5 at
  a cursor) with over 400 lines, and over 500 refused alike.
  `scans_stop_at_the_cap_on_changed_paths_as_the_twins_do`: two commits of changed
  files, every other one matching (the others are counted too, though the whole-text
  check skips them): 2,600 and 2,600 (the newest matches; the scan examines 5,000
  paths and stops at the 5,001st, the older commit's 2,401st, and goes on at it),
  2,500 and 2,500 (exactly the cap: not cut, and a binary file after the 5,000th path
  is skipped as a row with no lines before the cap is checked) and 2,501 and 2,500
  (cut at the last text path, before the binary one), with a limit of one not
  truncated.
  `lines_and_needles_are_the_twins`: the twin's unit tests of `split_lines` and
  `diff_work` (with a common start that is also a common end), `Needles`, and
  `split_lines` and `Needles` against the twin's on 4,000 random texts with `\r`, NUL,
  combining marks and letters whose lower case is longer (`İ`).
  `scans_stop_at_the_cap_on_lines_diffed_as_the_twins_do`: eleven files modified at
  their second and second-to-last lines, so each diffs all but its common first and
  last lines: at 100,002 lines ten files diff exactly 2,000,000 and the scan stops at
  the eleventh; with one of them two lines shorter (1,999,996) the newer commit is
  scanned whole and matches, and the scan stops at the older one. A modified file that
  does not match (first in path order) is not counted, nor are 21 files of 100,000
  lines added and then deleted around a commit that matches (only modified files that
  pass the whole-text check are).
  `scans_stop_at_the_cap_on_bytes_read_as_the_twins_do`: 129 added files of exactly
  2 MiB (`DEFAULT_MAX_TEXT_BYTES`, still read), 65 in the newer commit (which matches)
  and 64 in the older: after 128 the scan has read exactly 256 MiB, counted across the
  two commits, and stops at the 129th. `blames_cut_under_the_default_limits_as_the_twins_do`:
  a file of 300,000 lines changed twice, so that its history hands the line diff
  1,200,000 lines, past `BLAME_MAX_DIFF_LINES`: `blame` (with `BlameLimits::DEFAULT`)
  gives cut spans, as the twin's does.
  `scans_and_blames_with_a_blob_lost_since_the_index_are_the_twins`: a blob the index
  read (so its change rows have line counts) lost from the repository afterwards: the
  scans skip its rows and go on to the next path, and blames of it fail with
  `not_found`, as the twin's do, compared line by line for six needles, 60 random
  pickaxes and the blames of `check_blames`; and a pattern of no expressions matches no
  commit. Not reached by any test: `blame`'s
  default `max_commits` (100,000) and `max_work`, `walk_error`'s
  `BlameError::Internal` message (`exo_diff_rt` gives it only when its own bookkeeping
  fails), the `0`s it reports for a `BadSpan` or a `PastEnd` with no span (both come
  only from a span), and in `scan_diffs` the skip of contents of 2^32 - 1 bytes or more
  and a resume commit out of the graph (see Deliberate differences: neither can
  happen), nor the other guards the proofs need of what cannot happen (the clamps of
  `span_of`, `diff_work`'s floor at 0, `split_lines`' `None` arms, an expression
  number past `satisfied`). Not tested either: that a type change is not counted as
  lines diffed (only modified files are; the type changes of the tests are far below
  the cap).

Each of these bugs, planted alone in `blame.rt` or `pickaxe.rt`, was caught: missing
parents kept as parents (`blames_are_the_twins` and on disk), the limit on spans
taken as `>` (the same two), the last line without a newline dropped
(`lines_and_needles_are_the_twins`), the whole-text check made for every pattern
(`pickaxes_are_the_twins` and on disk), a commit matching when only some of its
expressions do (the same two), the changed-path cap at 4,999
(`scans_stop_at_the_cap_on_changed_paths_as_the_twins_do`) and `span_of` one line off
(`pickaxes_are_the_twins` and that test); so were, after review, the lines diffed not
counted, the cap on lines diffed taken as `>`, files of every status counted as diffed,
`diff_work` leaving out the common end only (each by
`scans_stop_at_the_cap_on_lines_diffed_as_the_twins_do`, the last also by
`lines_and_needles_are_the_twins`), the cap on bytes read taken as `>`
(`scans_stop_at_the_cap_on_bytes_read_as_the_twins_do`) and `blame`'s spans never
`cut` (`blames_cut_under_the_default_limits_as_the_twins_do`); and after a second
review, paths counted only past the whole-text check and rows with no lines skipped
only after the cap is checked (each by
`scans_stop_at_the_cap_on_changed_paths_as_the_twins_do`), lines diffed counted before
the whole-text check and deleted files counted as diffed (each by
`scans_stop_at_the_cap_on_lines_diffed_as_the_twins_do`), and the bytes read counted
afresh for each commit (`scans_stop_at_the_cap_on_bytes_read_as_the_twins_do`); and
after a third, a side that can no longer be read ending the commit's scan, or read as
empty (each by `scans_and_blames_with_a_blob_lost_since_the_index_are_the_twins`); and
after a fourth, a commit with no matching line kept when the pattern has no
expressions (the same test).

- `src/differential_symbols.rt` (3), `SyntaxExtractor` against the twin's (the
  symbols' names, kinds and lines, in order). `the_twins_extractor_tests_pass`: the
  twin's unit test, and the tags of both extractors. `symbols_are_the_twins`: fifteen
  snippets (classes, nested functions, methods, enums, interfaces, modules and
  templates in the eleven languages, and four files read by their `#!` line) each
  under 54 paths (every extension and well-known name `exo_code_rt` detects, some
  extensions in upper case, well-known names in another case, which it does not
  detect, and other paths it does not detect), so that every parser also reads the other languages;
  all eleven languages give symbols, over 1,000 in all. Then 6,000 snippets mangled
  one to three times (cut, spliced with brackets, quotes, comments, keywords, CRLF,
  non-ASCII, a byte that is not UTF-8 and NUL, a span dropped, a line repeated, lines of
  another snippet spliced in) under a random path: over 5,000 symbols.
  `symbols_at_the_limits_are_the_twins`: the empty content, a line of 4,094 to 4,098
  bytes (`MAX_LINE_BYTES` is 4,096), lines of 205 bytes in contents of 4,094 to 4,097
  bytes (a mean line length past 200 is refused from 4,096 bytes: 4,094 and 4,095 are
  read, 4,096 and 4,097 not), lines of 195 to 205 bytes in contents of 19 to 22 lines
  (widths 200 and 201 straddle the mean), a mean of exactly 200 and just past it (the
  remainder decides; the last line ended or not), brackets nested 4,999 to 5,001 deep
  in Rust and in Python, angle brackets nested 4,999 to 5,001 deep in TypeScript
  (after closing ones, and 6,000 with a `;` halfway, which starts them again),
  functions in modules nested three to five deep with 200-byte names, and with
  qualified names of exactly 1,000 and 1,001 bytes (`MAX_QNAME_BYTES` is 1,000), contents of exactly `MAX_PARSE_BYTES` and one byte more, 50,000 and
  50,001 functions (`MAX_SYMS_PER_FILE`: both give 50,000), names of 199 to 201 bytes
  (`MAX_NAME_BYTES` is 200) in nested modules, a byte that is not UTF-8 and a BOM:
  over 30 give symbols and over 15 none (refused, or blank), alike.
  The ingest tests of `differential_rows.rt` build with this extractor on this side
  and the twin's on the other (they used the twin's on both until PR #296), so the
  symbol keys and touches of over 300 indexes are compared too.

Each of these bugs, planted alone in `SyntaxExtractor`, was caught: another tag (by the
extractor tests and seven ingest tests), the name for the qualified name, the `#!` line
not read (each by `symbols_are_the_twins`), the start and end lines swapped (by all
three symbol tests and four ingest tests) and the first symbol dropped (by all three
and six ingest tests); after review, the symbols past the 45,000th dropped
(`symbols_at_the_limits_are_the_twins`).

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
- **`Display` of `exo_git_rt::Error` is not total**, so `repository::map_err` writes
  the messages out.
- **A closure that returns a tuple, or a call with a `requires` clause, leaves goals
  even in a `#[partial]` test function**, so the differential tests use loops and a
  checking helper there.
- **No `Hash` for ids**: `exo_git_rt::Oid` has no `Hash` or `Ord`, so `gitload` keeps a
  sorted list of this crate's ids instead of the twin's `HashSet<Oid>`.
- **A struct generic over `R` that holds a `&mut R` cannot be dropped**, even with
  `#[derive(Drop)]` (it would need `R: Drop`, which the `Repository` trait does not
  ask), so `blame_hunks` takes its `FileHistory` apart with a `let` pattern.
- **A `#[derive(Drop)]` generic struct asks its parameters to be `Drop`**: holding
  `exo_diff_rt::BlameHunk<Oid>` by value needs `Oid: Drop`, so `Oid` derives it.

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
| Code | `src/` (26 files, tests aside) | 9,572 | 7,697 |
| Specs | `specs/*.antt` | 177 | 112 |
| Proofs | `proofs/*.antt` | 1,100 | 905 |
| Tests | `src/tests*.rt`, `src/differential*.rt` | 6,717 | 5,921 |

The crate is past the thousand lines `CONVENTIONS.md` asks for. The clean split is
along the twin's modules: the text parsers (`when`, `glob`, `contrib`, `trailers`,
`mailmap`, `owners`, `text`) need nothing from the commit graph and can be their own
crate, `exo_history_text_rt`, which this crate (the ingest and the queries read them)
would then depend on. Of these, the text parsers are 1,994 lines of code, 76 of specs, 264 of proofs (nearly
all loop invariants) and 1,198 of tests. The rows, the codec and the postings are 1,721
lines of code, 19 of specs, 66 of proofs and 780 of tests; they read the commit graph's
rows, so they stay in this crate. The notes are 640 lines of code, 10 of specs, 65 of
proofs and 375 of tests. The `Repository` trait, the deltas and the queries
(`repository.rt`, `delta.rt`, `query.rt`) are 2,434 lines of code, 92 of proofs (loop
invariants) and 1,276 of tests; the queries read every part of the crate, so they stay.
The ingest (`rows.rt`) is 610 lines of code, 48 of proofs (loop invariants) and 848 of
tests; it writes every row, so it stays too. Blame and the pickaxe (`blame.rt`,
`pickaxe.rt`) are 566 lines of code, 18 of proofs (loop invariants) and 730 of tests;
they answer from the index and the repository, as the queries do. `SyntaxExtractor`
adds 34 lines to `delta.rt`; its tests are 329 lines.

On a warm Bazel cache, with `--local_resources=cpu=4`, a change to one module re-checks
the crate in 6 to 9 s (`bazel build`, critical path), and `bazel test` builds and checks
the test harness in about 40 to 100 s and runs the 98 tests in about 10 seconds. A `.dev` run
takes 2 to 10 s. The proved build of the whole crate, from the shared disk cache, takes 30
to 50 s.
