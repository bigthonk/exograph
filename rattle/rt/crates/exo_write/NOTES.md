# exo_write_rt

Native Rattle port of `rattle/rust/crates/exo_write` (issue #10). Vault write path:
atomic file writes, the write log, author records, and path confinement. The Bazel
target and crate name are `exo_write_rt`, so the proved build is
`bazel build //rt/crates/exo_write:exo_write_rt`.

The crate depends on the proved native crates `//rt/crates/exo_access:exo_access_rt`,
`exo_hash_rt`, `exo_json_rt` and `exo_vault_rt`. Differential tests link the twin
`//rust/crates/exo_write` through `test_deps`, with `//rust/crates/exo_access` and
`//rust/crates/exo_vault` to build the twin's arguments.

## The port to plain Rattle

PR #45 ported the crate as `#![dialect(Rust)]` files under a dialect root, which made it
an unconfined crate: every function in the dialect, no contracts beyond two. The follow-up
gives it a plain root and ports it to plain `#[total]` Rattle with contracts, in a series
of pull requests to main, each opened after the previous one merges.

| Step | Modules | State |
|---|---|---|
| 1 | root, deps on the `_rt` crates, `chars`, `skeleton`, `skeleton_table`, `error`, `validate` (path rules) | done (#114) |
| 2 | `core` plain, `insert` (new), the inserted slice of `insert_block` | done (#137) |
| 3 | `types` with the modules that share its maps: `resolver`, `logjson`, `logline`, `authors` (`observation_line` and `plan` stay partial: see the open goals) | done (#156) |
| 4 | `store`, `fsio` (`locate`), `writelog`, `append`: plain, with the IO in `#[unconfined]` functions | done (#165) |
| 5 | `logjson`'s reader `#[total]` (and through it most of `logline`'s parsing); `locate` proves its path lies under the base (`inside`); `observation_line`, `plan`, the author comparisons and `in_write_order` `#[total]` after `exo_vault_rt`'s total derives (#176) | this PR |

After step 4 every module of the library is plain; only the tests (`src/tests/`,
`src/chars/tests.rt`, `src/skeleton/tests.rt`, `src/testkit.rt`), which call the twin,
stay in the dialect.

Why `types` moves with its users (found in step 2): a dialect module's `BTreeMap` is
`std::lang::rust::collections::BTreeMap`, not the plain `std::collections::BTreeMap`,
and a dialect derive of `PartialEq` is not the plain one. `Author.owners` and
`ReadSet.tools` are maps that `authors` and `logline` build and read, so a plain
`types` does not type-check against the dialect `authors` and `logline` (8 errors), and
a plain struct cannot derive `PartialEq` over a dialect one (`core::Plan` over
`WrittenLine`). A module can go plain alone only where no map or derived trait crosses
the boundary, as `core` does.

With a plain root the crate is confined: a function may do IO only if it says
`#[unconfined]`. Each function that does IO carries it (and so does each test that calls
the twin or touches files); a module cannot be `#![unconfined]` as a whole.
`writelog::LineReader` is generic over `R: Read`: its `fill` and `next_line` read only
through `R`, so they are as confined as the reader given them, and the trial accepts
them unmarked; the callers that hand it a `File` are the ones marked.

### Step 1 (#114)

- `lib.rt` is a plain root. `BUILD.bazel` depends on the four `_rt` crates, not on their
  Rust twins.
- Their APIs differ from the twins' in places, and the dialect modules were adjusted:
  `VaultId`, `Identity` and `Chain` have `text()` and `copy()` for `Display` and `Clone`;
  `IdentityTrust` has no `PartialEq` (`types::same_trust`, and a hand-written
  `PartialEq` for `Author`); `exo_access_rt::Error::Io` keeps the message, so
  `Error::Io` here is `{ context, message }` too (the text of `Display` is unchanged);
  `VaultId` has no `Ord`, so `logline::left_out` keys its map by kind and name, the order
  of the twin's `VaultId`, and returns a sorted list.
- So the public API here differs from the twin's in these places, each forced by an `_rt`
  type: `left_out` returns a `Vec` sorted as the twin's map, not a `BTreeMap`;
  `Error::Io` holds the message, not the `std::io::Error`; `Author` has no `Hash`
  (`IdentityTrust` has none); `Writer` has no `PartialEq` (nor has `Caller`); `Config`
  and `Root` have no `Clone` or `PartialEq` (nor has `Org`). The differential tests
  compare what the twin's callers read: the order of `left_out`, the text and code of
  `Error::Io`, and each field of an `Author`.
- `chars`, `skeleton`, `skeleton_table`, `error` and `validate` are plain. Every function
  in the first three is `#[total]`; in `error`, the constructors but `io` (it formats
  the `std::io::Error`; total since step 5), `code`, `field` and `From<exo_access_rt::Error>`; in `validate`, everything but `observation_line` and
  `relation_line` (step 3: they call the `Titles` trait and the types, still in the
  dialect).
- `skeleton` scans its tables in order instead of the twin's binary search, so that the
  contract is a walk of the list. The tables are flattened to lists of numbers
  (`first, last, ...` and `char, skeleton, ...`), with `ss` as the byte `S`.
  `specs/SkeletonTable.antt` holds the same lists; `skeleton::tables` proves that the
  code's constants are those lists (the default tactic computes it).
- `check_note_path` cuts the path into byte segments with `split_path` (a loop that only
  pushes, contract `specs.split_slash`, which is `str::split('/')`), checks them one by
  one, and turns a directory into `&str` with `str::from_utf8` for the skeleton checks
  (a segment of a text cut at `/` is text; the `Err` arm refuses and is never taken).
  The refusals, their order and their messages are the twin's.

### Step 2 (#137)

- `core` is plain. Every function in it is `#[total]` but `plan` (it calls
  `validate::observation_line`/`relation_line` and `Author::actor_name`, which wait for
  step 3). `new_note_head` formats the date with `NoteDate::text()` (total) rather than
  through `Display`, whose `format!` the library does not promise to succeed; the text is
  the same. `Plan`
  lost its `PartialEq`/`Eq` derive (its `written` is a dialect `WrittenLine`); nothing
  compared plans.
- `insert` (new, plain, every function `#[total]`) builds the run of bytes
  `insert_block` puts in a note from five choices: the line end, closing the last line,
  a blank line after the heading, a new section's heading, and a blank line before text
  that follows. `insert_block` now decides those choices first and makes one call to
  `insert::assemble`, where it pushed text in each branch; the bytes are the same (the
  differential tests check it on about 35,000 notes).
- A few `+ 1` on indices that cannot reach `usize::MAX` became `saturating_add(1)`, and
  `*end > 0 && … *end - 1` became `checked_sub`: the same values, without an overflow
  goal.

### Step 3 (#156)

- `types`, `resolver`, `logjson`, `logline` and `authors` are plain, together, as step 2
  found they must be. `types` re-exports the plain `std::collections::BTreeMap` as
  `crate::types::BTreeMap`; the dialect tests build the maps of `types` (an author's
  owners, a read-set's tools) through it.
- `Author` has no `PartialEq` any more: a hand-written one in plain Rattle owes a spec of
  `eq` and the laws of an equivalence, and `IdentityTrust` has no `PartialEq` to derive
  from. `types::same_author` compares every field, as the old impl did; `authors` uses it
  where it compared records, and so do the tests. `AppendResult` and `authors::Records`
  lost their `PartialEq`/`Eq` derives with it.
- `#[total]`: every function of `types` but `same_author`, every function of `resolver`
  (`accepted` matches on `Layer` rather than `==`, and `MemTitles::new` builds its
  resolvers with `Resolver::empty` rather than the derived `Default`), most of
  `logline` (all but `parse_any`, `parse_entry`, `order_of`, `in_write_order`, `grown`
  and `entry_charge`), most of `authors`, `validate::relation_line`, and in `logjson` the
  small helpers. The rest are open goals below.
- Counters and charge sums that cannot reach their type's limit use saturating
  arithmetic (`saturating_add` in `hex4`, the surrogate pair, `redacted`, `pieces`,
  `entry_charge` and `read_charge`; `saturating_mul` in `hex4` and `map_heap`): the same
  values, without an overflow goal.
- `logjson`'s `Fields` trait asks for `Drop`, and `settle_id`/`ensure_record` ask for
  `R: RandomSource + Drop`.

### Step 4 (#165)

- `store`, `fsio`, `writelog` and `append` are plain. The IO stays in the functions
  marked `#[unconfined]` (the file system, the clock, the lock file, `git init`); the
  rest of each module is plain code, and 31 more functions are `#[total]`.
- The plain `Mutex` does not poison, so `lock()` gives the guard; the twin's
  `Err(poisoned) => poisoned.into_inner()` arms are gone, with the same result.
- The plain `Condvar` has no timed wait (`wait_timeout`). `WriteGate::close` waits for
  the writes under way by letting go of the state, sleeping at most 5 ms
  (`CLOSE_POLL`), and looking again, until they end or the time is up. It returns the
  same count as the twin; it may notice the last write ending up to 5 ms later.
- `LineReader` asks for `R: Read + Drop`, and `random_hex`, `write_atomically`,
  `create_vault`, `append` and `append_within` for `R: RandomSource + Drop`.
- Counters of the log scan and the walk, and a few index sums, add with
  `saturating_add`: the same values, without an overflow goal.
- `locate` states `joins_note`: an `Ok` path is some base joined with the note exactly as
  given (`specs.path_joined base note`, std's `Path::join`). Every way out that answers
  `Ok` joins the note itself, never a respelled one; a plant that joins another name
  fails the trial. The base is left open: the clause does not say it is the vault.

### Step 5 (this PR)

- Every function of `logjson` is `#[total]`. The reader's methods state how they move
  through the line: `peek` gives a byte only below the end, `eat` asks for one there
  and moves one on, `next` does both, and every other method keeps the bytes and never
  moves back (`keeps`). `skip_number`, `string`, `record` and a `next_key` that finds a
  key also move on by at least one byte when they succeed (`shrinks`). Each `loop` and
  `while` of the reader has as its measure what is left to read, `length bytes - at`;
  the `for` loops (`ident`, `hex4`, `record` by position) need no measure, only the
  invariant that the bytes are kept and the position does not move back.
  `skip_value`'s outer loop notes where a round began (`mark`, read only by the
  proof); its inner loop, which closes brackets, starts past `mark` and keeps so, so
  each round eats a byte even when the inner loop stops at once without eating.
- `Fields::read` (the trait) promises `keeps` of the reader it is given, so the generic
  `list` and `record` loops get their measures without knowing the type they read. A
  generic total function assumes its bounds' methods end, so each caller at a type
  (`RawLine`, `RawReadSet`, `NoteRead`, `RawReadNote`) needs that type's `Default`,
  `Drop` and `Fields` methods total. The derived `Default` is not, and a `#[total]` mark
  on the type does not cover the derived `Debug` (a macro), which the tests use; so the
  four types write `Default` out (the same empty values), keep their other derives, and
  the reader's recursion (`RawLine` → `RawReadSet` → `NoteRead`, and `RawLine` →
  `RawReadNote`) is through bounds, with no cycle for the trial to size.
- With the reader total, `logline::parse_any`, `parse_entry`, `order_of` and
  `entry_charge` are `#[total]` with no change to their bodies, and `grown` (the
  capacity doubling from 4) with a measure, `want - cap`. `grown` takes the length as
  `u64::try_from(len).unwrap_or(u64::MAX)` rather than `len as u64`: the same value on
  a 64-bit target, without a goal about the cast.
- `locate` checks the note with `check_note_path` before anything else. `append` has
  already checked it, and the tests pass checked notes, so no caller sees another
  answer; the check is what the new clause `inside` stands on: for one `base`, an `Ok`
  path is both `specs.path_joined base note` and `base ++ specs.sep_after base ++
  note`, where `sep_after base` is `/` unless `base` is empty or already ends with
  one, and no segment of the note is empty, `.` or `..` (`specs.any_bad (split_slash
  note) ≡ false`; so the note does not start with `/` either). `proofs/Lib.antt` shows
  it from std's `Path::join` contract (`joined_relative`: a path that does not start
  with `/` is put after the base, not in its place).
- The twin's `locate` does not check the note itself; this one does, so a caller that
  hands it an unchecked note gets `check_note_path`'s refusal before any look at the
  file system, where the twin would walk it. Every caller checks first, so no answer
  differs.
- Also `#[total]` now, with no change to their bodies: `authors::implicit_author`,
  `config_identities` and `session_author`, and `error::Error::io` and
  `Display::fmt` for `Error`.
- `exo_vault_rt` makes its derives total (#176), so `validate::observation_line` and
  `core::plan`, which compare its values with `==`, and `authors::collision` are
  `#[total]`. One change in `observation_line`: the message for an `effective_to` not
  after `effective_from` formats `to.text()` and `from.text()` rather than the dates
  themselves. `text` is what `NoteDate`'s `Display` writes, so the message is the
  same; but `format!` over a `Display` owes a goal that the `Display` never fails,
  which `NoteDate`'s does not state.
- `logline::in_write_order` is `#[total]`. Its merge of the two sorted runs was an
  open `loop` that ends when both are empty; it is now `for _ in 0..total`, as many
  turns as entries. Each turn takes exactly one entry while any is left, so the last
  turn takes the last one and the result is the same (`exo_notes_rt`'s copy of the
  function does the same).
- `types::same_author` and `authors::same_fields` are `#[total]`: they compare
  `AuthorKind`, `Option<Trust>` and `AuthorOrigin` through `types::same_kind`,
  `same_opt_trust` and `same_origin`, matches with the derived `==`'s answers. This
  crate's own derived `PartialEq` does not promise to end, and the types derive
  `Debug`, which a `#[total]` mark on them would not cover; `#![total(derives)]` on the
  crate would take in a dozen derived `Debug` and `Drop` impls that do not prove.

## Proved

`bazel build //rt/crates/exo_write:exo_write_rt` proves the crate, tests included. No
goal is closed with `proved = False`, and there is no axiom.

- Memory safety of every function, and totality of every function marked `#[total]`
  (see above).
- **Characters** (`specs/Chars.antt`). `unsafe_in_a_line(c) ≡ specs.unsafe_line c` and
  `unsafe_in_a_path(c) ≡ specs.unsafe_path c`: the classes of the twin, as numbers.
  `any_unsafe_in_a_line(t)` and `any_unsafe_in_a_path(t)` (which also refuses `\`) are
  `specs.any_unsafe_line`/`any_unsafe_path` of `specs.characters_of t`, the UTF-8
  decoding of the text (core's `characters_of`). The loop proofs use
  `proofs/Chars.antt`: the characters of a text whose first character is `c` are `c`
  and the characters of the rest (`chars_step`, from core's `characters_back`).
- **Skeletons** (`specs/Skeleton.antt`). `skel_of(c) ≡ specs.skel c`: ASCII by its lower
  case, then the dropped ranges, then the mapped table. `looks_hidden(s) ≡ specs.hidden
  (characters_of s)`: the first character whose skeleton is not empty has a skeleton
  that starts with `.`. `looks_like_sources(s) ≡ specs.sources_from 0 (characters_of s)`:
  the skeletons that are not empty spell `sources`, byte by byte, and nothing more.
- **Path rules** (`specs/Paths.antt`). An `Ok` from `check_note_path(note)` means
  `specs.PathRules note`: no character of the path is unsafe in a path or a backslash;
  no segment of `split_slash note` is empty, `.` or `..`, or starts with `-`; the file
  (the last segment) is a name of more than three bytes ending in `.md`; no directory
  (every segment but the last) looks hidden; and the first directory does not look like
  `sources`. "Looks hidden" and "looks like sources" are `specs.hidden` and
  `specs.sources_from` over the skeletons of `specs.skel`, which spell the reference's
  `path_skeleton` tests over the twin's tables; that the specs equal the twin's code is
  checked by the differential tests, not proved.
- `check_note_path` also keeps PR #45's `confined` clause (`specs.confined_note_path`:
  non-empty, at most 1024 bytes, relative, no `../`, `./`, leading `-`, `/../`, `/./`,
  `//`, `/-`, ends with `.md`).
- `insert_block` (`core`, `#[total]`): the offset is within the original, the result
  is longer by the inserted length, and `specs.one_run` holds (from PR #45).
- **The inserted slice** (`specs/Insert.antt`). The bytes `insert_block` puts in,
  `take len (drop offset bytes)`, satisfy `specs.InsertedSlice heading lines`: for some
  line end (`\n` or `\r\n`) and flags, they are exactly `specs.assembled`: at most a
  line end that closes the last line, a blank line, and `## <heading>` with a line end
  and a blank line; then every line of `lines`, in order, each followed by the line
  end (`specs.rendered`); then at most one more line end. Nothing else goes in.
  `insert::assemble` is proved equal to `specs.assembled` of its arguments, and
  `proofs/Lib.antt` (`splice_middle`) shows that the slice read back from the result is
  the run spliced in.
- **`locate` joins the note** (`fsio::locate`, clause `joins_note`): an `Ok` path is
  `specs.path_joined base note` for some `base`, so the file named is the note as the
  caller gave it under some directory, never another spelling. It does not say which
  directory: the base is the vault directory or what `canonicalize` made of it, and no
  contract names the latter (see the open goals).
- **`locate` stays under its base** (clause `inside`): an `Ok` path is `base`, then a
  `/` unless `base` is empty or ends with one, then the note, which `check_note_path`
  accepted (the call is in `locate`): no segment empty, `.` or `..`. So, as text, the
  path names something below `base` and cannot climb out of it. Which directory `base`
  is, the clause does not say (see the open goals).
- **The log reader ends** (`logjson`, all `#[total]`): each `loop` and `while` has the
  bytes left to read as its measure, and every method keeps the bytes and moves only
  forward (`keeps`/`shrinks` clauses on the `Reader` methods and on `Fields::read`).
- Planted bugs: a false clause on `check_note_path` (every segment, the file included,
  not hidden), a wrong byte for `.` in `skeleton::hidden_step`, `# ` for `## ` in
  `insert::header`, and `locate` joining `"x"` instead of the note all fail the build.
  So do, in step 5: `locate` checking `"a.md"` instead of the note (the `inside` answer
  no longer type-checks), `skip_digits` not moving on (`loop-self-smaller`), and
  `skip_value` not eating an opening `[` or `{`, which would read the same bracket
  forever (`loop-self-2-init`).

## Open goals

- Not yet `#[total]`: in `authors` `parse_record` and `render_record`; in `store`
  `WriteGate::enter`/`is_closed`/`state`, `WriteTurn::drop`, `RootState::new` and
  `forget_order_scans` (they lock a `Mutex` or use the derived `Default`, which the
  trial does not take as total), and in `writelog`
  `LineReader::fill`/`next_line` (they read through `R`, whose `read` promises nothing).
- The functions that do IO are `#[unconfined]` and have no contract and no `#[total]`:
  `read_record_file`, `read_records`, `settle_id` and `ensure_record` in `authors`, and
  the IO functions of `store`, `fsio`, `writelog` and `append` (the file system, the
  clock, the lock file, `git init`, the log's files).
- `InsertedSlice` says what the run is made of, not which flags `insert_block` picks
  (for example that the heading is there exactly when the note has no such section);
  the differential tests check those choices against the twin.
- That the base of `locate`'s path is the vault's directory, and that no symbolic link
  or other spelling on the way leads out of it. `inside` proves the path is under its
  base as text. The base is `Root::vault_dir`, or what `canonicalize` made of it, and
  the walk refuses links and directories whose resolved path is not under it; but
  `canonicalize` and `symlink_metadata` have no contracts that name the resolved path
  or tie their answers to the file system, so those checks stay in the body (tested by
  `refused_paths_do_not_escape`, the hostile tests and the differential tests).
- Writes of a note are atomic: `write_atomically` creates a temporary file, writes every
  byte, calls `sync_all`, and only then `rename`s onto the note. That order is in the
  body. It stays a minimal IO edge, `#[unconfined]` with no contract: `std::fs::rename`
  states only `panics_only_if` and `File::rename` states `IsRename` (the syscall), not
  POSIX replacement, and `File::sync_all` has no durability `ensures`.
- The write log is not atomic. `writelog` appends in place with `write_all`. A cut-short
  append can leave a torn line; the next append ends that fragment, and readers count it
  as damaged and skip it.
- The log entry and the note rename are two steps; a crash between them can leave a log
  line whose note was not renamed. The note itself stays whole.
- The native crate matches the twin on every input. The differential tests check the
  corpus listed below; they are tests, not a theorem.

## Library gaps

- Closed by #176: the `PartialEq` that `exo_vault_rt` derives for `Provenance`,
  `Stamp`, `NoteDate`, `Anchor` and its other model types did not promise to end
  (`eq-ends` goals), so a `#[total]` function could not compare them with `==`; its
  `#![total(derives)]` makes them total, and `observation_line` and `plan` are total.
- A derived `PartialEq` in this crate does not promise to end either, and its types
  derive `Debug`, so neither a type mark nor `#![total(derives)]` (which also takes in
  derived `Debug` and `Drop` impls that do not prove) is a cheap way out; the author
  comparisons match by hand (`same_kind`, `same_opt_trust`, `same_origin`).
- `NoteDate`'s `Display` is `#[total]` but does not state that it never fails, so a
  `format!` of a date owes a `panics_only_if` goal; `NoteDate::text` gives the same text.

- `std::fs::rename` has no atomicity contract: `library/std/src/fs/rename.rt`, the public
  function is `#[unconfined]` with `panics_only_if` only; `File::rename` ensures
  `specs.paths.IsRename`.
- `File::sync_all` has no durability contract: `library/std/src/fs/control.rt`.
- A `#[total]` mark on a type makes its standard derives total, but it is all or
  nothing: it does not cover a derived `Debug` (a macro), and the trial refuses the
  mark on a type that derives one. A derived `Default` on a type without the mark is not
  total, so a generic total function bound by `Default` needs it written out on types
  that keep a derived `Debug` (the four types the reader builds: `RawLine`,
  `RawReadSet`, `RawReadNote` and `types::NoteRead`).
- `str::split` yields an iterator (`specs.split.searching`,
  `library/core/src/str/split.rt`), so the segments are cut by hand.
- A `for` loop over `chars()` gives the next character as `Takes IsFirst` inside a
  `Lift`, and the default tactic does not take it from there to `characters_of`; each
  such loop needs a short hand answer (`proofs/Lib.antt`, through the lemmas of
  `proofs/Chars.antt` and `proofs/Skeleton.antt`).

## Differential tests

`src/tests/differential.rt`, `src/tests/rules_diff.rt` and `src/tests/log_diff.rt` run
this crate and the twin on the same inputs: every character of the Basic Multilingual
Plane, every 7th code above it, and both sides of every table edge (classes and
skeletons); about 8,000 generated segments (`looks_like_sources`, `looks_hidden`, both
`any_unsafe_*`, `char_count`); about 4,400 generated paths and four over the length
limit, one with a backslash (`check_note_path`'s verdict, code and message, the
backslash and unsafe characters, and `split_path` against `str::split('/')`); `left_out`
on reads of every vault kind, out of order and repeated (vaults in order, notes in order
with their places); the text and code of `Error::Io`; every field of the author of a
write; `insert_block` on about 35,000 generated notes (every note of up to three of
eleven kinds of line, with `\n` and `\r\n`, with and without a final line end, into
either section, with zero, one and two lines), and fourteen longer notes (headings after
and inside frontmatter and fences, a level-3 heading of the same name, look-alike
headings, a `\r` inside a line, mixed line ends, bytes that are not UTF-8); log lines
(an entry, an older entry, a read line, an entry by position, every prefix of each and a
dozen variants: `parse_any`'s verdict and value, `entry_charge`/`read_charge`, `pieces`,
`order_of`); and PR #45's corpus: `insert_block`, temporary names, validators,
`new_note_head`, `write_atomically` on disk, a leftover temporary, a failed write, and
refused escape paths.

## Verification

From `rattle/`, with `--override_module=rattle=/home/ubuntu/rattle/rattle`, output base
`$HOME/.cache/bz-exo_write_rt`, and the shared disk cache:

- `bazel run //rt/crates/exo_write:exo_write_rt.dev` — trial passes
- `bazel run //rt/crates/exo_write:exo_write_rt.tests.dev` — trial passes
- `bazel build //rt/crates/exo_write:exo_write_rt` — the proved build passes
- `bazel test //rt/crates/exo_write:exo_write_rt_test --nocache_test_results` — passes,
  every test of the crate green (the PR gives the count and times)

## Size

See the PR for the counts of this step.
