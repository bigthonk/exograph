# exo_notes_rt

The native Rattle rewrite of `exo_notes` (issue #10, the exo_notes stream). Every
module is plain Rattle, with contracts, AnTT specs and proofs. `build.rt` and
`load.rt` depend on the native crates `exo_access_rt`, `exo_hash_rt`,
`exo_vault_rt` and `exo_write_rt`. The twin is
`../../../rust/crates/exo_notes/` and stays the reference. The `exo_notes_rt_test`
target runs this crate's tests next to it, and the differential tests check that the
two give the same answers.

This slice moves `build.rt` and `load.rt` out of the Rust dialect, onto the native
crates. Every function of `build.rt` is `#[total]`. In `load.rt`, only the five
functions that touch the file system are `#[unconfined]` (`vaults_on_disk`,
`read_vault`, `load_root` and the private `list_kind` and `unlistable`), and what they read goes
into the world through `#[total]` functions. The slice before it added
`load_root` and `vaults_on_disk`. PR #127 added `build` and `World`. The first slice (PR #37) covered codes,
integers, FNV-1a, the string table, the header, and drift spans. PR #65 added the
row arrays, `Index::seal`, and the rest of `codec::encode` and `codec::decode`.
PR #71 added the remaining index lookups. PR #84 added `Tables`, `Tables::seal`
and `Index::tables`. PR #97 added `Resolver`. PR #105 added the text functions:
tokens, prefix phrases, lines, bm25 and the score share. PR #113 added the word
index and the run codec it stores.

## What is here

| File | Holds | The twin's |
|---|---|---|
| `src/codes.rt` | the one-byte codes of the index: `ReadKind`, `Layer`, `Provenance`, `AuthorKind`, `Trust`, `IdentityTrust`, `AuthorOrigin`, each with `*_code` and `*_of`, and `read_kind_name` | `codec.rs` (`*_code`/`*_of`), `rows.rs` (`ReadKind`), the enums of `exo_vault`, `exo_write`, `exo_access` |
| `src/bytes.rt` | little-endian `u32`/`u64` written and read, FNV-1a 64 | `codec.rs` (`put_*`, `get_*`), `exo_text::run::fnv1a` |
| `src/strings.rt` | `Strings`, the string table: `from_sorted`, `from_parts`, `get`, `opt`, `lower_bound`, `find`; `bytes_lt` (`str`'s order) and `bytes_eq` | `strings.rs` |
| `src/header.rt` | the index file's header (`encode_header`, `decode_header`, `file_len`), its string section (`encode_strings`, `decode_strings`), and `decode_prefix` | `codec.rs` |
| `src/rows.rt` | the nine row types, `Parts`, `Index`, `Index::seal`, which checks every rule of the twin's rows and derives the offsets and orders, the index lookups, and `Index::tables` | `rows.rs` |
| `src/tables.rt` | the loose rows (`TVault` … `TRead`, `Tables`), `Tables::seal`, and `from_index` | `rows.rs` ("The loose form", "From one form to the other") |
| `src/resolve.rt` | `Resolver`: a wiki-link target to a note of one vault, by path, title, or file name | `resolve.rs` |
| `src/run.rt` | the run codec the word index stores: varints, id lists, `encode_run`, `parse_run`, `RunBuilder` | `exo_text::run` |
| `src/text.rt` | tokens, prefix phrases, `terms`, `split_lines`, `note_tokens`, `NoteTerms`, `note_scores`, `score_share`, `documents_key`, `WordIndex` | `text.rs`, and `exo_vault::text::split_lines` |
| `src/build.rt` | `build`, `load`, `World`, and the vault pass that fills `Tables` | `build.rs`, `exo_write::authors`, `exo_write::logline` |
| `src/load.rt` | the file-system edge (`vaults_on_disk`, `list_kind`, `read_vault`, `load_root`) and the total steps it calls (`vault_entry`, `vault_log`, `put_vault`, `add_count`, `count_true`, `sorted_vaults`) | `load.rs` |
| `src/codec.rt` | `encode` and `decode` of a whole index, with the twin's checks in the twin's order | `codec.rs` |
| `src/drift.rt` | `DriftState` and `DriftBasis` and their names, `line_span`, `symbol_bytes` | `drift.rs` |
| `src/tests.rt` | the twin's tests of the first slice, ported | `tests/` |
| `src/differential.rt` | the same inputs through both crates | none |

Text is bytes here (`&[u8]`, `Vec<u8>`), not `str`/`String`: the byte order of UTF-8
text is `str`'s order, and the contracts speak of byte lists. The enums mirror the
twin's dependency enums with the same variants and codes. The plain modules depend
on Rattle's `std`. `build.rt` and `load.rt` also depend on `exo_access_rt`,
`exo_hash_rt`, `exo_vault_rt` and `exo_write_rt`, which are merged and complete:
the parsed note is `exo_vault_rt::ParsedNote`, the log entries and author records
are `exo_write_rt`'s, and the vault id is `exo_access_rt::VaultId`. The rows the
pass builds are sealed by `Tables::seal`. `VaultLog`, `VaultInput`, `NoteDoc`,
`VaultState`, `VaultRows` and `World` do not implement `Debug`, because native
`Tables` is not `Debug`. The twin crates `exo_notes`, `exo_text`, `exo_access`,
`exo_hash`, `exo_vault` and `exo_write` are `test_deps` only: the differential tests
build the twin's inputs and convert them field by field (`native_log`,
`native_author`, `native_entry`). No access check is ported: `build` asks
`VaultId::parse` only whether a vault id is canonical.

`build.rt` calls `exo_write_rt`'s total `implicit_author`, `same_fields`,
`same_author` and `in_write_order`. Its own comparisons (`same_text`,
`same_opt_text`, `same_texts`, `same_opt_bytes`) go through `bytes_eq`: a derived
`==` on another crate's types is not total. The visibility gate, the
queries, and search belong to `exo_notes_gate_rt`. This crate does not touch
`exo_notes_gate`.

`Index::seal` is the only way to make an `Index`. It refuses a table that breaks a
row rule, with the twin's message, and on success stores the parts together with the
derived offsets. Its contract says that the stored parts are the parts it was given
(see What is proved). The ghost invariant of `Index` records only that each row array is
shorter than `2^32 − 1`, which is what `encode` needs to cast a length to `u32`.
`decode` reads the header, the string section and the nine row arrays, then calls
`seal`. A row that `seal` refuses is `BadRows`.

`Tables` holds the same rows with their text. `Tables::seal` collects the strings,
looks each name up, and calls `Index::seal`. A vault, author or write is found by a
forward scan that keeps the last match, which is what the twin's map keeps. The scan
returns no row when the list is too long to name a row with a `u32`. `Tables::seal`
refuses such a list first, with `a table has too many rows`, which the twin does not
say: the twin casts the index and lets `Index::seal` refuse the rows. A list that
long cannot be built in a test. `Index::tables` is the inverse on a sealed index:
a missing author is the empty id and shadow 0, a missing write is `None`, and a bad
code takes the twin's fallback.

## What is proved

Every function is `#[total]`: it ends, and no index, slice, cast or arithmetic step can
panic. The proofs show that each one is in bounds. Beyond that, the contracts say:

- **Codes.** `*_code` is the variant's model and `*_of` is its inverse on codes that
  name a variant, with the twin's fallbacks (`codes.below`, `codes.or_zero`,
  `codes.zero_or_below` in `specs/Codes.antt`). `*_of (*_code x) ≡ x` follows from the two contracts (it is not stated as its own
  clause).
- **Bytes.** `put_u32`/`put_u64` append exactly `bytes.le N v`, and each reads back:
  `bytes.get_le N out.new (length out.old) ≡ Some v` (round trip). `get_u32`/`get_u64`
  are `bytes.get_le`. `fnv1a` is `bytes.fnv` (a left fold of the FNV-1a step modulo
  2^64), and `fnv1a_more` continues from any state.
- **String table.** A `Strings` carries the ghost invariant `table.Table text ends`, so
  it holds for every value of the type. Fewer than 2^32 − 1 strings and at most
  2^32 − 1 bytes, the text is UTF-8, each end is within the text and not before the
  one before it, each end and each start is a character boundary, the last end is the
  end of the text, and the strings are strictly ascending under `table.lex_lt`
  (proved a strict order in `proofs/Order.antt`: transitive, irreflexive, asymmetric).
  `bytes_lt` is `table.lex_lt`, `bytes_eq` is equality, `get` is `table.at` (the empty
  string for an id that names none). `opt` is `None` exactly for `NONE` and otherwise
  `table.at`. `lower_bound` is the partition point: every string below it sorts before
  `s`, and none at or above it does. `find` returns an id only if its string is `s`, and
  `None` only if no string is `s`.
- **`from_parts` and `from_sorted`.** `from_parts` returns its own two parts when it
  returns a table, and it returns `Some` whenever `table.Table text ends` holds.
  `from_sorted` returns `Some` whenever `table.SortedList` holds. When it returns a
  table, that table has one string per input string, and string `i` is input string `i`.
- **Header.** `file_len` is `header.file_len`, which cannot overflow. `encode_header`
  is `header.encode`, and `decode_header` is `header.decode`, which is the twin's
  sequence of checks as a spec (short, magic, version, header checksum, length, body
  checksum). **Round trip:** whenever the counts promise the body's length,
  `header.decode (encode_header counts body ++ body) ≡ Ok (head counts (fnv body))`
  (`proofs/Header.antt`, with `fnv-bound`: FNV-1a stays below 2^64).
- **String section.** `encode_strings` appends exactly
  `header.string_section ends text` (the ends as little-endian `u32`s, then the text).
  When `decode_strings` returns a table, that table's section is the corresponding
  slice of the input.
- **Rows and codec.** `seal`, `encode` and `decode` are total. `parts` returns the
  index's own parts. `span` returns two values below 2^32. `encode` casts each row
  count to `u32` because the index invariant bounds it. `take` returns exactly `n`
  bytes when it succeeds.
- **A successful `seal` keeps the rows it is given.** For every `Ok i` that
  `Index::seal(parts)` returns, `i.parts ≡ parts` (clause `kept`). Clause `each` states
  what follows from it part by part, as `rowspec.SameParts i.parts parts`
  (`specs/Rows.antt`): the string table's text and its ends, and the `vaults`,
  `notes`, `obs`, `rels`, `links`, `authors`, `writes`, `reads` and `oversize`
  arrays. Each array is equal as a list of rows, so sealing adds, drops, moves or
  changes no row and no field of a row.
  `same_parts` (`specs/Rows.antt`) proves that equal parts are the same part by part,
  for a proof that goes through the parts one at a time. The other way is not proved:
  a `Strings` also holds the proof of its rules, so `SameParts a b` is not shown to
  give `a ≡ b`. With `parts`, which returns the index's own parts, the rows read
  back from a sealed index are the rows that were sealed. The accessors of one
  array (`strings`, `vaults`, `notes`, `obs`, `rels`, `links`, `authors`, `writes`,
  `reads`, `oversize`) and `str` have no contract of their own. The default tactic
  proves both clauses.
  This is a statement about the eleven supplied arrays only. The twelve arrays that
  `seal` derives are outside the equality, and nothing is stated of them: the offsets
  `vault_notes`, `vault_authors`, `vault_writes`, `vault_oversize`, `note_obs`,
  `note_rels`, `note_links` and `write_reads`, and the orders `rels_in`,
  `obs_by_write`, `reads_by_target` and `links_by_repo`. It is also a statement about
  an `Ok` only: it does not say which parts `seal` accepts or refuses. It is the
  first of the three facts about `seal` that the whole-index round trip needs (open
  goal 2), and it is not that round trip. `decode` and `Tables::seal` call `seal` and
  do not state what they give it, so neither has a contract from this clause yet.
  The clauses were checked by hand against changed rows, each change planted in
  `seal` just before the index is made and taken out again. With the first `obs`
  row's `line` set to 0 or the first `authors` row's `kind` set to 255 (each
  under a test that the array has a row), with the last `notes` row popped, and
  with `Strings::new()` put in place of the given table, the proved build fails
  at `kept` and `each`. Each of the four changes a value whenever the accepted
  parts have such a row (or a table with a string in it), so the clauses are false
  of the changed code. The popped row also leaves the goal `invariant_of-result`
  (the bound on each row count) open, though a shorter array still keeps the bound:
  an open goal is what the default tactic could not prove, and stops the build
  either way. With an entry pushed onto `rels_in` and onto `vault_notes` the build
  passes, because the derived arrays are outside the equality. No test in the build
  repeats these runs.
- **Drift.** `symbol_bytes` returns `drift.symbol` (the first span with that name,
  clipped to the content), and returns `None` exactly when no span has the name.
  `line_span` returns at most `last − first + 1` lines, and the number of lines it
  returns is the number `drift.line_span` returns.
- **Tables.** `Tables::seal`, `Index::tables` and `from_index` are total. The
  differential test checks the round trip: `tables` of a decoded index matches the
  twin's field by field, and sealing those tables encodes back to the same file.
- **Resolve.** Every `Resolver` function is total. `specs/Resolve.antt` models the
  resolver as functions of its paths and titles in the order they were added (`new`
  and `add` state them). `resolve` is exactly `rs.resolve` and `candidates` is
  exactly `rs.candidates`; `by_path`, `titled`, `layer` and the helpers below them
  are exactly their models. `str::trim` is stated in the core specs only by a
  relation (`Trims is_whitespace`), so the specs take `trim` as a parameter that keeps
  to it (`TrimLaw`), and `proofs/Trim.antt` proves that the relation leaves one text
  only (`trims_once`, `trims_start_once`, `trims_end_once`). Every such `trim` gives
  the same answer, which is `str::trim`'s. The same holds for `trim_end`
  (`TrimEndLaw`). Such functions exist: `rs.trimmed` and `rs.trimmed_end` take the
  text's characters (core's `characters_of`), drop the whitespace at both ends or at
  the end, and encode the rest again, and `trimmed_law` and `trimmed_end_law` (`proofs/Trim.antt`)
  prove that they keep to the laws. So a contract that assumes a `trim` keeping to
  `TrimLaw` holds of `rs.trimmed`, and says something. `titled_ignoring_case`, which the
  pass does not call, and `len`, `is_empty` and `path` have no contract. The
  differential test checks that `resolve`, `candidates`, `titled`,
  `titled_ignoring_case`, `by_path`, `path` and `layer` agree with the twin,
  including a title whose lowercase is not ASCII, the final sigma of `ΟΔΟΣ`, and a
  path given twice, where both keep the last index.
- **Text.** Every function in `text.rt` is total. A count becomes an `f64` by the same
  rounding as Rust's `as f64`. Arithmetic that can make a NaN is done on `MaybeNan`,
  except `ln`, which returns a NaN for a negative ratio. A NaN takes the branch the
  twin takes when a comparison with a NaN is false. The differential test checks the
  bits of each score and share against the twin.
- **Word index.** Every function in `run.rt`, and `documents_key` and every
  `WordIndex` function, is total. A varint read that succeeds returns a position
  past the one it started at and within the bytes. `lower_bound` returns an index
  at most the number of keys. The run codec is written in this crate because a
  native crate may not depend on another stream's native crate. The differential
  test checks the encoded bytes, the ids, `holding`, `holding_prefix` and
  `candidates` against the twin, and that every truncation, and every flip by `^1`
  or `^128`, of an encoded index is accepted or refused alike. The same flips are
  checked again after the run checksums are recomputed. `parse_run` is compared
  with the twin on those damaged run bytes, including the error kind. The twin's
  `BadSum` and `BadIds` also name a section; this crate's errors do not, and the
  test compares the kind only.
- **Build.** `build`, `load`, every `World` function, the vault pass
  (`link_vault`, `vault_pass`, `possible_writes`, `landed_writes`, `Authors::place`), and the author
  helpers are `#[total]`: they end, and no index, cast or arithmetic step
  can panic. Indexes into the pass's per-note lists use `get`.
- **The vault pass's contract.** `specs/Build.antt` models the pass as AnTT
  functions of the vault's notes in path order (`NoteRef`: a path and what the world
  holds of the note). `link_vault` lists the notes and the oversize paths of a
  `VaultState` and calls `vault_pass`. When `vault_pass` returns rows:
  - `notes` is exactly `note_rows vault notes`: one row per note, in order, with
    the path, the parsed fields, the layer's code, and `front` at most `lines`.
  - `oversize` is exactly `oversize_rows vault oversize`.
  - `links` is exactly `link_rows 0 notes`: one row per anchor, note by note,
    numbered by the note's place, every field, with the fragment's text as
    `exo_vault_rt`'s `Fragment::as_text` states it (`fragment_text`).
  - `obs` is exactly `obs_rows 0 notes written entries closes ids`: one row per
    observation, note by note, with every field. The author and shadow of line `k`
    are `author_in ids k`, where `ids` is what `au.collect` gives each note (below).
    The dates are exact: `by_date` and `obs_date`
    are `NoteDate::text` (`date_text`, the `Display` form the twin writes),
    `valid_from` is the first day (`first_day_text`) of the `@effective` start, else
    of the observation date, and `valid_to` is the first day of the `@effective`
    end, else the day the line's validity closes. `closes` is `closes_of notes
    (wr.targets rs.trimmed notes)`: of each note, by line id, the earliest day from which
    a `supersedes` pointer that resolved to the note and names the line id starts
    (`supersedes_from` of the first observation on the pointer's line: its
    `valid_from`, else its stamp's first day). The twin keeps one map keyed by note
    and line id; `all_closes` keeps a `BTreeMap` for each note, keyed by the line
    id's text, with the same lookups. Its answers are in `proofs/Closes.antt`.
  - `ignored_writes` is exactly the count the model `wr.landing` gives, under the
    UTF-8 assumption below.
  - `rels` is exactly `rel_rows 0 notes (wr.targets rs.trimmed notes)`: one row per
    pointer, every field, with `to_note` and `line_found` as `specs/Writes.antt`
    says a pointer resolves (`target_of`: `Resolver::resolve`, or for a pointer to
    a line the first of `Resolver::candidates` whose note holds the line).
  - `writes` is exactly `write_rows vault entries order` and `reads` is exactly
    `read_rows vault entries order`, where `order` is `wr.write_order`: the landed
    entries put in a map under their ids, as the twin's `writes` map is, and read in
    key order. The map's model is std's `BTreeMap` model, which `insert` and
    `pop_first` state (`altered` on the sorted entry list). Each landed entry gives
    one `write` row, with every field (`n_lines` clamped to `u32::MAX`), and its
    `write_read` rows: its code anchors, commits, notes (a version 1 note read names
    the vault itself) and tools in key order with the count in decimal
    (`u64::to_string`, which std states as `of_natural`), numbered from 0. Their
    answers are in `proofs/Reads.antt`.
  - `authors` is exactly `author_rows vault st`, where `st` is the first half of
    `au.collect config records notes` (`specs/Authors.antt`). This is the twin's
    walk in `build.rs` (`vault_pass`), over `exo_write::authors`: the log's records, then note by note the note's
    author (put in unless its id has a row), then each line's author
    (`line_author`: of a stamped line, the record the stamp names if that record's
    actor has the stamp's name, else the implicit author of the stamp's name; of an
    unstamped line, the implicit author of the note's author, else of `unknown`; an
    implicit author is replaced by the record with its id when `same_fields` holds)
    placed by `Authors::place`. `place` gives 0 to a new id or the same author as the id's
    row (`same_author`), else the number after the first shadow that is the same
    author, else a new last shadow. The rows are id by id in key order, each
    row followed by its shadows numbered from 1, with `chain` joined by ` > ` and
    `owners` as `exo_write_rt`'s `owners_text`. The second half of `au.collect`
    gives each line's id and number to the `obs` rows. Like every clause, it is
    about an `Ok` (past 255 shadows of an id the pass gives `TooManyShadows`), and
    it needs no UTF-8 or trim premise. Its answers are in `proofs/Authors.antt`.
  Each row clause is proved by a loop invariant of the form
  `out ++ rows (drop i xs) ≡ rows xs` (`proofs/Invariants/Build.antt`), with
  answers in `proofs/Build.antt`.
  The `rels` and `obs` clauses are stated with `rs.trimmed` (where pointers go
  depends on the trimmed target), and the `obs`, `ignored_writes`, `writes` and
  `reads` clauses with `rs.trimmed_end` (which writes land depends on the lines), with
  no premise on trimming: the callees' contracts take any `trim` that keeps to the
  law, and the answers in `proofs/Build.antt` give them the witnesses. Those four
  clauses assume `wr.lines_text`: every line of each note the pass reads (a derived
  note the log names) is UTF-8. A line that is not is read with
  `String::from_utf8_lossy`, which has no contract in Rattle's std, and one such line
  anywhere in those notes leaves the four clauses saying nothing for the vault.
- **Which writes land (`specs/Writes.antt`).** `possible_writes` is exactly
  `wr.possible`: of each entry, whether the checksum chain leaves it possible
  (the groups by note and `before`, the witnessed `after`, the retried writes).
  `landed_writes` is exactly `wr.land_from`: an entry lands in the derived note it
  writes when it is possible, a line of it is in the note, its author has a record,
  and no entry that landed has its id; every other entry counts as ignored. Each
  landed entry, in log order, then claims the first unclaimed line of the note with
  the text of each of its lines (`wr.claims`), and an `obs` row's `write_id` is the
  id of the entry that claimed its line (`wr.write_at`). `note_lines` is
  `map trim_end (lines_of bytes)` when every line is UTF-8. The answers are in
  `proofs/Writes.antt`. These checks are list scans: `possible_writes` and
  `landed_writes` compare each entry with the log's other entries, and the claims
  compare each landed line with the note's lines, where the twin looks them up in
  `BTreeMap`s. The rows are the same; the time grows with the square of the log.
- **Counts and numbers.** No counter saturates (goal 14). Where the twin's
  `+= 1` would panic (overflow checks are on in every profile), this crate returns
  `BuildError::Overflow` at the same step: `ignored_writes` and the read-set `ord`
  go through `bump`, which is `Ok (n + 1)` below `u64::MAX`. A note number goes
  through `note_no`, which is `Ok i` below `NONE` and otherwise
  `Rows("a table has too many rows")`, the message `Index::seal` gives for a table
  of `NONE` rows or more. `shift_note` (a vault's first note added to its rows'
  note numbers) gives the same error past `u32`. These stand in for the twin's
  failure, not its exact one. With exactly `NONE` notes the twin's `seal`
  refuses the table. With more, its `i as u32` wraps: its `World::tables` returns
  rows with wrapped numbers, and `index` then refuses them, first in the string
  table ("the strings do not fit one table").
  Where its `o.note += first` overflows, the twin panics. This crate's `tables`
  already returns the `Rows` error. All of this needs some 4 billion notes in
  memory.
  `note_lines` cuts the bytes at line feeds and reads each line with
  `from_utf8_lossy` then `trim_end`. That gives the twin's lines because a line
  feed is one byte and is never inside a sequence that `from_utf8_lossy`
  replaces. For UTF-8 lines this is proved (above). For other lines it rests on
  that argument and on `note_lines_are_the_twins`, which compares 15 byte strings
  (invalid UTF-8, CR, empty and repeated lines, Unicode spaces) with the twin's
  reading.
  `shadow_no` is `Ok (i + 1)` below 255. Shadow numbers stay in a `u8` by a
  check, not a proof: `Authors::place` refuses a 256th different shadow of an id
  with `TooManyShadows`, as the twin does, so the `TooManyShadows` that
  `shadow_no` gives past 254 is not reached. `Authors` has no invariant that
  would prove it. `to_u32` remains only where the twin clamps too (`n_lines`) or the value
  is at most a `u32` (`front`). `read_line_ord` is `2^32 + at` when that is at most
  `i64::MAX`, and never more than `i64::MAX`. `same_text`, `same_opt_text` and
  `same_opt_bytes` are equality.
- **Load.** `vault_entry`, `vault_log`, `put_vault`, `add_count` and `count_true`
  are `#[total]`. `vault_entry` says `Skipped` for a name that is not UTF-8.
  `vault_log` keeps the log's damaged count and the walk's skipped count, counts the
  rejected records, and adds the log's unreadable count to the edge's. The skipped
  and unreadable counts of the edge go through `add_count`, which is `Ok (n + by)`
  when that fits a `u64` and `BuildError::Overflow` (in `LoadError::Build`) where
  the twin's `+=` panics. The unlistable kinds are three flags counted by
  `count_true`, at most 3, and the rejected records are a length.
  `vaults_on_disk`, `list_kind`, `read_vault`, `load_root` and
  `unlistable` are `#[unconfined]`: they list directories, read metadata and read
  files. `vaults_on_disk` states that at most 3 kinds are unlistable (one flag per
  kind through `count_true`), and `load_root` states the same of its report.
  `vaults_on_disk` also states that the vaults it gives are sorted by the text of
  their ids (`IsSorted ld.by_id`, `specs/Load.antt`). It assumes nothing about the
  order a directory is listed in, which is the OS's: the total `sorted_vaults`
  sorts what was found with `sort_by` (a permutation of it, `Perm`). The twin
  sorts the same way, by `id.to_string()` with a stable sort, so the two give the
  same order for the same listing. Two vaults can only share an id if a directory
  lists one name twice (`VaultId::new` keeps the name as given, and the kind is part
  of the text); nothing here relies on that not happening.
- There is no contract that `build` equals the twin. The differential test checks
  that `build` and a `World` edited note by note encode to the twin's bytes, and
  that the tables, documents, titles and note bytes match. A seal error from
  `Tables::seal` is bytes; `World::index` turns those bytes into the `Rows`
  message with `from_utf8_lossy`, as the twin's `String` error does when the
  bytes are UTF-8. `TooManyShadows` is not reached by the differential test.

## Tests

`bazel test //rt/crates/exo_notes:exo_notes_rt_test` runs 32 tests. The ported twin
tests (string tables, refused tables, `from_parts` checks, byte order, line and symbol
spans, names, integers with the FNV-1a vectors, refused headers) run alongside these
differential tests against `//rust/crates/exo_notes`:

- `fnv1a` against `exo_text::run::fnv1a`, `fnv1a_more` against `exo_text::run::fnv1a_more`
  from states other than the basis, and `put_u32`/`put_u64` against `to_le_bytes`.
- Indexes that the twin builds (`exo_notes::build::build` over vaults with person and org
  notes, sources and anchors, then `codec::encode`) are read alike. A further index has
  write-log entries, read lines, a write whose time is negative, and a note over the
  size limit, so the write, read and oversize rows are compared too. Their header is
  written again byte for byte from the decoded counts, and their string section from
  the decoded table. When both sides accept, every string and every field of every row
  is compared, `encode(decode(b))` is the file again, and the native encoding equals
  the twin's encoding of the twin's index.
- Every truncation of those files, one byte more, and every byte flipped by `^1` and
  `^128` are refused with the same error as the twin's `decode`, or accepted with the
  same rows.
- Crafted string sections (bad UTF-8, ends out of order, past the text, inside a
  character, strings not ascending) are refused alike.
- The twin's `rows_that_break_a_rule_are_refused`: each row rule that the test breaks
  (24 cases, not every rule) is refused by both seals, and the two messages are the
  same bytes. The index used here has writes,
  reads and an oversize note, and each of those cases asserts that the rows are there
  before it breaks them. The first relation is in `person/alex` and note 0 is the org
  handbook, so the cross-vault relation case names note 0. An oversize row whose vault
  names none is refused alike. A vault name with a capital after its first character
  (`person/aB`) is read alike. A row rule broken in the file, with both checksums made
  right, is `BadRows` with the twin's message.
- `vault_named`, `notes_of_vault`, `writes_of_vault`, `note_at` and `write_at` agree
  with the twin's on every decoded fixture. Each vault is asked for every note path
  and every write id, including ones that belong to another vault, so a miss still
  searches that vault's span. The same calls run for a vault index past the end, and
  `vault_named` is asked for a note path that is in the table and is not a vault.
  Those calls read the vault note and write offsets.
- The remaining index lookups agree with the twin's on the same fixtures:
  `authors_of_vault`, `oversize_of_vault`, `obs_of_note`, `rels_of_note`,
  `links_of_note`, `reads_of_write`, `rels_to`, `obs_of_write`, `reads_with_target`
  and `links_into`. Each is also asked for an owner past the end. `reads_with_target`
  is asked for every kind over the whole string table and over each read's own
  target. `links_into` is asked for every link's repository, for a note path that
  is in the table, and for a repository that is not in the table. The rich fixture
  has two relations to one note, one write that owns two observations, two links
  into one repository and a link into another, and two reads of one target, and the
  test asserts those groups before it compares them. Those calls read the derived
  offsets and orders, including the order of rows that share a key.
- `from_sorted`, `get`, `opt` (every id up to past the end, and `NONE`), `find` and
  `lower_bound` agree with the twin's `Strings` over a set of tables and queries. The
  same goes for `from_parts`, both on those tables' parts and on crafted cases, and the
  tables compare equal in text, ends and every string whenever both sides accept.
- Every code `0..=255` decodes alike for every enum, and each decoded value encodes to
  the same code on both sides.
- `line_span` and `symbol_bytes` agree with the twin's. The spans include ones inside the
  content, past it, backwards, and running over its end (clipped).
- A decoded index encodes back to the same bytes, and decoding those bytes again gives
  the same string count and note count.
- `tables` of each decoded fixture, including the rich one, matches the twin's tables
  field by field. Sealing those tables and encoding the result gives the file back,
  and the twin's seal of its own tables encodes to the same bytes. A note whose vault
  is not listed (the name holds a quote, a tab, DEL and NUL, so the quoted message is
  compared), a read that names a write that is not listed, an observation that names
  an author that is not listed, an observation that names a write that is not listed,
  an observation whose note is past the end, an author or a write whose vault is not
  listed, and an oversize row whose vault is not listed are refused by both seals with
  the same message. Two vaults with the same name are refused alike. A decoded index
  has no duplicate key, and `Index::seal` refuses a second row with the same key, so
  a seal that succeeds cannot tell last-match from first-match.
- `resolve`, `candidates`, `titled`, `titled_ignoring_case`, `by_path`, `path` and
  `layer` agree with the twin's `Resolver` on the twin's fixture, on `CAFÉ`, on the
  lowercase of `İ`, on the final sigma of `ΟΔΟΣ`, on a non-breaking space before a
  title, and when the same path is added twice.
- `tokens`, `phrase_count`, `terms`, `note_tokens`, `NoteTerms::of`, `note_scores` and
  `score_share` agree with the twin. The cases include the twin's own checks, `İ`,
  `ΟΔΟΣ` (character lowercase, so the final sigma stays `σ`), a combining accent, a
  held count above the total, an empty note list, and a frequency list shorter than
  the idf list. `split_lines` matches the vault rule on empty text, a trailing
  newline, a blank line, and a `\r` before the newline, and `split_lines` and
  `note_tokens` are compared with the twin on CRLF text, a lone `\r`, and text with
  no final newline, at several frontmatter lengths. A byte that is not UTF-8 has no
  tokens. Scores and shares are compared by their bits. The score cases include
  counts above `i64::MAX`, a NaN length, a NaN frequency, a length that cancels the
  norm, and an infinite length. The share cases include a NaN best, `-0.0`, negative
  infinity, and rounding ties.
- `documents_key` and `WordIndex::{build, encode, decode, ids, holding,
  holding_prefix, candidates}` agree with the twin on an empty index, the twin's
  word-index fixture with the third title changed to `École`, documents whose ids
  arrive out of order, a repeated document id, and the queries `école` and `é`.
  The encoded bytes are the twin's bytes. Every truncation is decoded alike as
  written. Every flip by `^1` or `^128` is decoded alike, both as written and
  after the run's checksums are recomputed, and `parse_run` returns the twin's
  result or the twin's error kind on those run bytes. The section named by the
  twin's `BadSum` and `BadIds` is not compared. A sound run of another kind, and
  a sound run with a removed id, are refused alike.
- The run codec agrees with `exo_text::run` on the twin's varint values and
  refusals, id lists including `u64::MAX`, an id that overflows, `encode_run`
  refusals for unsorted ids and a posting outside `ids`, and a builder that puts
  a document twice.
- `build` and `World` agree with the twin on an empty input, two vaults, and a
  rich input with writes, read lines, a negative write time and a note over the
  size limit. The encoded indexes and the tables match. Vaults and notes given
  in the other order build the same index, and the reversed input's native
  index is the forward index. After an edit, a removed note, a
  shortened log, an oversize path and a removed vault, the world's index is the
  twin's build of the edited vaults, and the world's documents, titles and note
  bytes match the twin world's. A note set to oversize bytes, and an oversize
  path set back to normal bytes, match the twin. `Person/alex`, `team/`, `nope`,
  an empty path, a path with a NUL, a vault given twice and a note given twice
  are refused with the twin's message.
- A further vault covers the pass branches the rich fixture does not reach. A
  record that shares the implicit author's id and differs in its harness makes a
  shadow row. Two supersede pointers close one line, and the earlier day is kept.
  A pointer with a line id finds the line, a pointer with a missing line id does
  not, and a `src` pointer carries a line id. A line with no stamp takes the
  note's frontmatter author. The checksum chain keeps a witnessed write, drops an
  unwitnessed write beside it, and drops the earlier of two retries. Writes are
  ignored when the author has no record, the id is repeated, the note is a
  source, the note is missing, or the line is not in the note. Those writes each
  have their own `before`, so the checksum chain does not drop them first. Two
  writes that name the same line text take the two copies. The log's damaged
  count is in `ignored_writes`. The test asserts that the twin's tables have a
  shadow, a closed `valid_to`, a found line, the four indexed write ids, both
  copies of the repeated line, and `ignored_writes` equal to 10 before it
  compares them.
  `TooManyShadows` is not reached: that refusal needs 256 different authors under
  one id, and a vault names one record per id. A second read line repeats one
  note at the same place, names an `at` past `i64::MAX`, and names `at` equal to
  `i64::MAX`, so the duplicate is dropped, the past-the-end place is skipped, and
  the ordinal is clamped.
- An agent vault has two author records with every kind of field: owners, a
  model and a harness under each trust, credential identity trust, and the `Ai`
  and `Mixed` kinds. Its lines are stamped `(by:claude@c1a0de00 ...)` and
  `(by:bot@b0b0b0b0 ...)`, which resolve to the records, and
  `(by:sam@c1a0de00 ...)`, whose id is a record of another actor, so it resolves
  to the implicit author of `sam`. A write by the agent has two tools in its
  read-set. The test asserts those rows in the twin's tables before it compares
  the two builds. This fixture caught a port bug that compared the record's
  `actor` (`agent:claude`) with the stamp's bare name instead of `actor_name()`.
- `vaults_on_disk` and `load_root` agree with the twin on an empty root and on a
  root with `org`, `person/alex`, `team/ops`, a name that is not a vault id, a
  valid id that is a file, a valid id that is a symbolic link, a dot name, a
  name that is not UTF-8, `vaults/agent` as a file, an oversize note, a note of
  exactly `MAX_NOTE_BYTES`, a note that is a symbolic link, and a directory
  that cannot be listed. `team/ops` is listed after `person/alex`, which is not
  the order the kinds are walked. A second root has `vaults/org` as a file, so
  `org` is left out. `person/alex` has a write log with an entry and two
  damaged lines, and author records with one valid record and one rejected
  record. `org` has a read line that names the write in `person/alex`, because
  a read of the vault that holds the write is not a row of its own. The test
  asserts that the twin's tables have the write, the read, an author and
  `limit.md`, and that `person/alex` has `rejected_authors` equal to 1 and
  `ignored_writes` equal to 2, and that `org` has `unreadable` equal to 1. The
  vault ids, the skipped and unlistable counts, and the world's index match.
  There is no contract that the loaded world equals the twin's.
- The build and load tests build the twin's inputs (`exo_write` entries, read
  lines and author records, `exo_access` organisations) and give the native
  crate the same values converted field by field into `exo_write_rt` and
  `exo_access_rt` values. The load tests open an `exo_write_rt::store::Root`
  and an `exo_write::store::Root` on the same directory. A swap of `j > k` in
  `possible_writes` fails `build_agrees_with_the_twin`, and a dot name read as
  skipped in `vault_entry` fails `load_agrees_with_the_twin`.

## Open goals

These are not claimed. Each one is either a stronger contract that is not proved yet or
a part not ported yet. No goal is closed by weakening a contract.

1. **`seal`'s rules.** `seal` is total and refuses a broken table, and the differential
   test checks that a decoded index has the twin's rows. An `Ok` result holds the
   parts it was given (clauses `kept` and `each`, see What is proved). What remains:
   - **Rejection.** No clause says which parts `seal` refuses, that a broken rule is
     refused, which message a refusal carries, or that parts keeping every rule are
     accepted. The differential test compares the message with the twin's for the
     refusals it provokes (see Tests), which are not all of them: among others it
     does not reach `a table has too many rows`, and `a derived order names no row`
     is a message the twin does not have.
   - **Row rules.** The `Index` invariant does not record the row rules themselves
     (references that name a row or a string, codes that name a variant, a note's
     layer and lines, vault names, used strings), and `seal` has no contract that an
     `Ok` result keeps them. They are checks in the code, not facts a caller can use.
   - **Ordering.** That the rows of an `Ok` result are in key order (vaults by name,
     notes by vault and path, and so on) is one of those rules, and is not stated
     either. Nor is anything about the four derived orders (`rels_in`,
     `obs_by_write`, `reads_by_target`, `links_by_repo`): that each is a permutation
     of the rows it should list, or that it is sorted by its key.
   - **Reading the rows back.** `parts` returns the index's own parts. The accessors
     of one array (`obs`, `authors` and the rest), `strings` and `str` state nothing,
     so a caller that reads through them has no contract to cite.
   - **Offsets.** Nothing is stated of the eight offset arrays of an `Index`: not
     that they ascend, that span `k` holds exactly the rows of owner `k`, or that
     the last offset is the row count. The helper `offsets` states only that its
     result has `owners + 1` entries, and `seal` does not pass that on. `offsets` and the
     insertion loops return early or give `a derived order names no row` on bounds
     that the checks before them rule out, and that those branches are dead is not
     proved.
2. **The whole-index round trip.** There is no contract `decode (encode i) ≡ Ok i`.
   A round trip up to the rows was proved for `exo_notes_gate_rt`'s own copy of the codec
   (PR #56), which was deleted when the gate moved to this crate. That proof does not
   carry over:
   - **It stopped before `Index::seal`.** The copy decoded to `Parts`, so its theorem
     gave the strings and rows back and said nothing of the rules on the rows. `decode`
     here ends in `Index::seal`, which can refuse (`BadRows`), and gives an `Index`,
     which also holds eight offset arrays and four sorted orders.
     `decode (encode i) ≡ Ok i` needs three facts about `seal`: it keeps the parts it is
     given, it accepts the parts of every index it made, and it derives the same arrays
     from them again. The first is proved: `seal`'s clauses `kept` and `each` (see What
     is proved). The other two are open, and the `Index` invariant records only a
     bound on each row count (goal 1). Together they
     need a model of all of `seal`: each row rule, the used strings, the offsets and the
     insertion sorts. The invariant would have to carry that model for every `Index`.
     The old proof has no part of it.
   - **The code is not tied to a layout.** The old lemmas are about spec functions for
     the bytes of each row and each table. A contract on one function per row and per
     table tied the old code to them. Here `encode` and `decode` are each one function
     with a loop per table, and neither they nor their private helpers have a contract
     on the bytes. The old lemmas would have to be ported to this crate's types and
     specs, and the code split up the same way or every loop given an invariant on the
     bytes. A write's `time` is also an `i64` here, and `i64_bits` and `u64_bits`, which
     turn it into its 64 bits and back, have no contract.

   Four pieces that the codec uses are proved: a `u32` or a `u64` reads back as it was
   written, a header reads back when its counts give the body's length,
   `Strings::from_parts` accepts the parts of every table and returns them, and an index
   that `seal` returns holds the parts it was given. That the
   counts `encode` writes give its body's length is not proved. Nor is anything about the
   string bytes: `encode` does not call `encode_strings`, and `decode` does not call
   `decode_strings`.

   The rest is tested, on three indexes that the twin builds. One is empty, and one has
   all nine row types. For each file `b`, `the_twins_indexes_are_read_alike` and
   `whole_indexes_round_trip_against_the_twin` check that `decode(b)` is `Ok(i)` with the
   twin's strings and rows, that `encode(i)` is `b`, byte for byte, and that
   `decode(encode(i))` is `Ok` with as many strings and notes. Since `encode(i)` is `b`,
   that second decode reads the bytes that gave `i`.
   `the_ported_lookups_agree_with_the_twin` compares the lookups that read the derived
   arrays. `tables_round_trip_and_refusals_agree_with_the_twin` seals the tables of each
   decoded index again and gets the same rows and the same file.
   `a_capital_in_a_vault_name_is_read_alike` reads and writes back a fourth index of the
   twin's. An index that this crate's own `build` makes is checked to encode to the
   twin's bytes and to have the twin's tables, but these tests do not decode it again.
   These are fixed cases: no test here makes indexes at random.
3. **The string section's decode of an encode.** `encode_strings` writes the section
   and a successful `decode_strings` returns a table whose section is the slice it
   read. The contract that decoding a freshly written section gives the same table is
   not stated. The differential test checks the round trip on the twin's files.
4. **`line_span`'s line bytes.** The number of lines is the spec's number. That each
   returned line is the corresponding line of `drift.line_span` is not stated. The
   differential test compares the bytes.
5. **The tables round trip.** The differential test checks that `tables` of a decoded
   index matches the twin and that sealing those tables encodes back to the file.
   There is no contract that `Tables::seal` of `Index::tables` returns an index with
   the same parts.
6. **Non-ASCII names in the missing-vault message.** For an ASCII name the message
   quotes the name as Rust's `Debug` does, including `\0` for NUL. Rust also escapes
   non-printing characters and combining marks above ASCII (`\u{85}`, `\u{301}`).
   Those names are copied through as UTF-8 bytes here. The quoted name is one that is
   not in the vault list, so `Index::seal`'s ASCII check never sees it. The gap is
   only in the error text: both seals still agree on whether they succeed or refuse.
   The production caller, `World::index`, builds rows from vaults it listed itself,
   so this message appears only if that build has a bug.
7. **The gate, the queries, and search are not in this crate.** The twin's
   `gate.rs`, the query modules (`names`, `lines`, `read`, `links`, `citing`,
   `readset`, `out`, `error`, `glob`), and `search.rs` go into
   `exo_notes_gate_rt`, which depends on `exo_notes_rt`. `build`, `World` and
   `load_root` are ported and tested against the twin; they have no contract
   that the index equals the twin's.
8. **A note whose title and body together are longer than a `usize`.** `NoteTerms::of`
   adds the two lengths in `usize` when the sum fits. When it does not, the twin panics
   in a debug build, and this crate adds the two rounded lengths as `f64`s. No test can
   build lists that long.
9. **The word index round trip.** The differential test checks that `decode` of
   `encode` gives the same key, ids and answers, and that the bytes are the twin's.
   There is no contract `decode (encode i) ≡ Some i`, and no contract that
   `parse_run (encode_run d)` returns `d`.

10. **What the vault pass computes, beyond what is stated.** `vault_pass` states its
    `note`, `oversize`, `link`, `obs`, `rel`, `author`, `write` and `write_read` rows
    and `ignored_writes` exactly (see What is proved). The `obs`, `ignored_writes`, `write` and `write_read` clauses assume
    the lines the pass reads are UTF-8, because `String::from_utf8_lossy` has no
    contract. The `vault` rows are made
    by `World::tables`, not by `vault_pass`, and have no contract; nor do the
    `write_read` rows that `World::tables` adds for read lines of other vaults, or its
    sort of them. No clause says when `vault_pass` returns `Ok`: each clause is about
    the rows of an `Ok`. The differential tests check every row against the twin.
    `link_vault`'s listing of a `VaultState`'s maps into the note list is not stated
    either.
11. **What the file-system edge reads.** `vaults_on_disk` and `load_root` state a
    bound on their reports. They do not state what they read: Rattle's `std::fs`
    contracts do not tie a directory listing or a read to the files on disk.
    `vaults_on_disk` does state that the vaults it gives are sorted by the text of
    their ids, whatever order they were listed in (see What is proved); that they
    are a permutation of the vaults found is stated of `sorted_vaults`, since what
    was found is not in `vaults_on_disk`'s contract. The decisions are in the
    total `vault_entry`, `vault_log`, `put_vault`, `add_count`, `count_true`,
    `sorted_vaults` and `by_id`.
12. **`LoadError::Write`'s text.** It is `exo_write_rt::Error`'s `Debug`, where the
    twin's is `exo_write::Error`'s. The two differ for an IO error, because the
    twin keeps the `std::io::Error` and `exo_write_rt` keeps its message. No test
    reaches this error: it needs a write log that fails past what the reader
    counts and goes on from.
13. **The copies of `exo_write` functions.** Closed: `build.rt` calls
    `exo_write_rt`'s `implicit_author`, `same_fields`, `same_author` and
    `in_write_order`, which are total there.
14. **Counters past their type.** Closed: no counter of the pass or the edge
    saturates. Each is a proved bound, an `Overflow`/`Rows` error that stands in
    for the twin's panic or refusal, or (shadow numbers) the twin's own check
    (see What is proved).

## Split

The crate is past a thousand lines of `.rt`, and a build reproves the whole crate
after any edit. This stream may change only this directory, so the split is not made
here. When a later change may add crates, the clean split is: the row types and
`Index::seal` in one crate, `codec` in another, and the differential tests in a test
crate that depends on both. `strings`, `header` and `drift` can stay with the codec,
which is what reads them.

## Rattle notes

- The checkout's `MODULE.bazel` points at Rattle with a relative path that does not
  resolve from a git worktree. Builds here passed
  `--override_module=rattle=<local Rattle checkout>`.
- Generated goal names follow the source. A test function needs its loops in a form
  whose bounds the checker can see (lengths in locals, both sides of an index in the
  loop test, `assert!` of a size bound before a cast).
- `DecodeError::BadRows` holds a `Vec<u8>`, so the error is not `Copy`. A test that
  needs the error code binds it once.
- A vault name follows the twin's `is_name`: the first character is a lowercase letter
  or a digit, and each later character is a letter, a digit, or `-`. A capital after
  the first character is allowed.
- The derived orders (`rels_in`, `obs_by_write`, `reads_by_target`, `links_by_repo`)
  are built by insertion. Each insert scans the order built so far, so the work is
  quadratic in the number of rows. A later slice can replace the scan if a large
  index needs it. The differential test compares the lookups that read those orders
  with the twin's.
- `Tables::seal` collects strings with a linear scan and an insertion sort, so that
  step is quadratic in the number of strings. Each write or author lookup scans the
  whole list and resolves each row's vault. `build` calls this seal on every
  index. A later slice can replace the scans if a large index needs it.
- `World::tables` recovers a write id with `from_utf8`, and uses the empty string
  if the bytes are not UTF-8. Write ids come from the twin's log entries, which
  are `String`, so the bytes are UTF-8 and the lookup matches the twin.
- A plain `as f64` is allowed only where the conversion is exact. `usize_to_f64` uses
  `f64::rounded_from`, the same rounding as Rust's `as`. An `f64` result that can be a
  NaN is computed on `MaybeNan` and turned back with `to_bits` when it is not a NaN.
  `ln` is the exception: it is called on a plain `f64`, and a negative ratio gives a
  NaN, which the comparison `v > 0` treats as the twin does.
- `tokens` lowercases each character with `char::to_lowercase`, as the twin does, and
  not the whole string. No lowercase mapping has more than three characters, so the
  mapping loop runs three times. A text that is not UTF-8 has no tokens.
- `Resolver` looks a path, a title or a file name up by scanning the notes it holds.
  The twin uses maps. The answers are the same, and the scan is linear in the number
  of notes. A target that is not UTF-8 is left untrimmed: the twin's `str` is always
  UTF-8.
- A vault, write or author list of `2^32 − 1` rows or more cannot name a row with a
  `u32`. The lookup returns no row in that case. `Tables::seal` refuses such a list
  before it looks a name up.
- The missing-vault message quotes an ASCII name the way Rust's `Debug` quotes a
  `str`: a quote, a backslash, tab, newline and return are escaped, NUL is `\0`, and
  any other byte below 32 or equal to 127 is written `\u{..}` with no leading zero.
  The differential test compares one such message. Non-ASCII escapes are open goal 6.
  The quoted name is absent from the vault list, so the ASCII rule on vault names
  does not limit this message. Both seals still agree on success or refusal.
- `exo_write_rt` gap, since closed (goal 13): `implicit_author`, `same_fields`,
  `same_author` and `in_write_order` were not `#[total]` there at first, so this
  crate had its own copies. At first the plain port of `build.rt` and `load.rt`
  needed no hand-written proof: the default tactic closed every goal, including
  the clauses on `to_u32`, `line_no`, `shadow_no`, `read_line_ord`, `vault_entry`
  and `vault_log`.
- No Rattle library gap blocked this crate. The proofs needed `native.List` (`take`, `drop`,
  `get_elem?`, `length-append`, `take-length`, `drop-append_of_le`, `length-take_of_le`,
  `get_or-take`), `native.Bool`, `native.Nat`, `Rattle.core.specs.Lemmas.Unsafe.Elements`,
  `std.List.append_assoc`, and `omega`/`grind`. Lemmas this crate had to prove itself
  and that would fit a library: `lex_lt` is a strict order (`proofs/Order.antt`),
  `value (le n v) ≡ v` for `v < 256^n`, a fold modulo 2^64 stays below 2^64
  (`fnv-small`), and the line count of a newline scan (`proofs/Drift.antt`).
- Two library gaps shape the vault pass's contract. `String::from_utf8_lossy` has no
  contract, so the clauses about lines assume UTF-8 notes. `str::trim` and
  `str::trim_end` are stated by relations with no function beside them, so the specs
  take `trim` as a parameter, and this crate proves a function that meets each
  (`rs.trimmed`, `rs.trimmed_end`). Those functions, and that the relations leave one
  text (`proofs/Trim.antt`, over any `Strips` whose matcher finds at most one cut),
  would fit core.
