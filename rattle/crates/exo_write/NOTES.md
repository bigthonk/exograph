# exo_write_rt

Native Rattle port of `crates/exo_write` (issue #10). Vault write path:
atomic file writes, the write log, author records, and path confinement. The Bazel
target and crate name are `exo_write_rt`, so the proved build is
`bazel build //rattle/crates/exo_write:exo_write_rt`.

The crate depends on the proved native crates `//rattle/crates/exo_access:exo_access_rt`,
`exo_hash_rt`, `exo_json_rt` and `exo_vault_rt`. Differential tests link the twin
`//crates/exo_write` through `test_deps`, with `//crates/exo_access` and
`//crates/exo_vault` to build the twin's arguments.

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
| 5 | `logjson`'s reader `#[total]` (and through it most of `logline`'s parsing); `locate` proves its path lies under the base (`inside`); `observation_line`, `plan`, the author comparisons and `in_write_order` `#[total]` after `exo_vault_rt`'s total derives (#176) | done (#188) |
| 6 | `authors::parse_record`/`render_record`, `writelog::LineReader` and the users of `store`'s mutexes `#[total]`; author records read back what they write, field by field; `locate`'s base, with `canonicalize` and `symlink_metadata` behind contracts at the IO edge | done (#227) |
| 7 | Functional contracts for `exo_notes_rt`: `author_id`, `implicit_author`, `owners_line`, `Author::actor_name`, `Config::agent`, `Config::legacy_kind` | done (#244) |
| 8 | The author round trip past the text: H-id and H-decode discharged (`id_of_salted`, `decode_v2`, the owners line read byte by byte, and the map its pairs build) | done (#267) |
| 9 | Functional contracts for `exo_notes_rt`: `same_author` and `same_fields` (`specs.same_author`, `specs.same_fields`) | done (#284) |
| 10 | `insert_block`'s choices proved (`specs.Placed`): a new module `lines` with proved copies of `exo_vault_rt`'s `heading_of`, `classify` and frontmatter fences, of `String::from_utf8_lossy` and of the blank test | this PR |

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
them unmarked; the callers that hand it a `File` are the ones marked. Since step 6
they are `#[total]` too.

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

### Step 5 (#188)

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
- `types::same_author` and `authors::same_fields` are `#[total]` (and since step 9 state
  their answer, `specs/Same.antt`): they compare
  `AuthorKind`, `Option<Trust>` and `AuthorOrigin` through `types::same_kind`,
  `same_opt_trust` and `same_origin`, matches with the derived `==`'s answers. This
  crate's own derived `PartialEq` does not promise to end, and the types derive
  `Debug`, which a `#[total]` mark on them would not cover; `#![total(derives)]` on the
  crate would take in a dozen derived `Debug` and `Drop` impls that do not prove.

### Step 6 (#227)

- **Totality.** `authors::parse_record` and `render_record` are `#[total]`. Their two
  `format!`s over a `Display` (`exo_access_rt::Error` and `NoteDate`) now format a
  `String`: `Error::text()` (new, `#[total]`, the text `Display` writes, which now calls
  it) and `NoteDate::text()`. `writelog::LineReader::fill` and `next_line` are
  `#[total]`:
  - `fill` retries an `Interrupted` read at most `MAX_INTERRUPTS` (2^20) times in a row,
    then returns that error. The twin retries forever. Its clause `more` says that an
    `Ok(true)` leaves bytes to take and never adds to what is left.
  - `next_line` takes the rest of the buffer with saturating arithmetic. Its measure is
    what is left in the file and in the buffer.
- **`store` without a waiting lock.** A plain `Mutex::lock` may wait forever, so no
  total function can take one.
  - `WriteGate` is now two atomics, `closed` and `under_way`. `enter` counts itself and
    then looks at `closed` again; if the gate closed meanwhile, it takes its count back
    and refuses. So a write that starts as the gate closes is either counted (and
    `close` waits for it) or refused, as under the twin's mutex. Unlike the twin, the
    count `close` returns may for a moment include a write that `enter` then refuses
    (with `within` spent, it reports 1 where the twin reports 0; otherwise it polls
    once more); nothing outside tests reads the count. `enter`, `is_closed`
    and `WriteTurn::drop` are `#[total]`. `close` stays `#[unconfined]` (it sleeps) and
    polls `under_way` every 5 ms, as before.
  - `RootState::scans` is a `Mutex` with a level (`Mutex::with_level`).
    `forget_order_scans`, and the new `writelog::scan_of`/`put_scan`, are total when
    the caller may take that lock (`total_if { MayLock ... }`). Each takes it, does no
    IO and lets it go in the same function.
  - `last_order` copies its scan out, reads the log with the lock let go, and puts the
    scan back. The write lock keeps every other `last_order` of the vault out
    meanwhile (`append` calls it only under that lock). Two calls without the write
    lock, or a `forget_order_scans` between the copy and the put, now lose one
    update, where the twin's mutex held through the scan serialized them; only tests
    do either. On an IO error the partial scan is dropped, and the next call reads the
    same lines again.
  - `WriteGate`, `OrderScan` and `RootState` write out their `Default` (the same empty
    values).
- **Author records, field by field.** A record is written as `fields_of` the author,
  then put as text by `fields_text`. It is read as `read_fields` of its frontmatter,
  then `read_head`, `v2_only`, `decode_v2`, `finish`, and the id check.
  - The refusals, their order and their messages are as before.
  - The text is as before for every record the crate writes. A field whose value is
    empty is now left out rather than written empty; `scalar` reads both as missing.
  - What is proved of the round trip, and what it rests on, is under "Proved" and
    "Open goals".
- **`locate`'s base and the IO edge.** `fsio::entry_at` (`symlink_metadata`, as an
  `Entry`: `Missing`, `Link`, `Dir`, `File`, `Other`) and `fsio::resolve`
  (`canonicalize`) are the only ways `locate` and `same_dir_as_sources` ask the OS
  about a path. Each has the narrowest contract its body proves. `resolve` refuses a
  path that does not read as `specs.Resolved`, which `canonicalize` never gives on
  Linux, so no answer changes. `locate` states `base`, and what is assumed of the OS is
  under "Assumed of the OS".
- With `locate`'s answers built as `vault.as_path().join(note)`, the default tactic
  proves `inside` and `joins_note` itself. The step 5 hand answers and their lemmas
  (`joined_relative`, `sep_of`, `checked_note`) are gone from `proofs/Lib.antt`. The
  step 5 plant (`locate` checking `"a.md"`) still fails the trial.
- `Root::vaults_dir` and `vault_dir` state their paths
  (`specs.path_joined dir "vaults"`, `specs.vault_dir_of`). They go through
  `PathBuf::as_path`, whose contract names the bytes, rather than `Deref`.
- `AuthorKind::parse` and `Trust::parse` read back what `as_str` gives
  (`specs.kind_text`, `specs.trust_text`).
- `validate::split_path` cuts through the new `split_bytes` (any bytes, the same loop),
  which `validate::is_resolved` also uses.

### Step 7 (#244)

`exo_notes_rt` builds its tables from these functions, and asked for contracts that
say what they return (`specs/Config.antt`):

- `Config::legacy_kind(name)` (new) is `specs.legacy_kind_of`: `specs.text_lookup` of
  the `[legacy]` map's entries, std's `lookup` with the query `text_cmp name`, which
  is what `BTreeMap::get` with a `&str` gives. `implicit_author` calls it rather than
  `legacy.get`.
- `Config::agent(name)` is `specs.agent_of`: none unless the org has the agent
  (`exo_access`'s `find_agent`); then its `[agents.<name>]` table, or
  `specs.default_meta` (`ai`, no model, no harness). It copies the table with the new
  `AgentMeta::copy` (`result ≡ self`), where it used the derived `Clone`, and builds
  the default in place, the same value as `AgentMeta::default()`.
- `author_id(f)` is `specs.id_text (specs.v1_block ...)`: the first 8 hex digits of
  the SHA-256 (`exo_hash`'s `hex`/`sha256`) of the eight-line block of contract 5.1,
  an absent field written empty. The block is built with `push_str` where it was one
  `format!`; the bytes are the same.
- `implicit_author(config, name)` satisfies `specs.ImplicitAuthor`, field by field:
  - the kind is `specs.implicit_kind` (`[legacy]`, else the agent's table, else
    `unknown`);
  - the id is `author_id` of the version 1 fields (that kind, the principal, the
    name, no model or harness);
  - the actor is `specs.implicit_actor` (`person:` for a person of the org, else
    `agent:`), and the chain is that one actor;
  - there are no owners, the identity trust is `local`, there is no model, harness or
    trust, and the origin is `implicit`.

  `identity_text` builds `kind:name` with `push_str` (`specs.identity_text`).
- `owners_line(chain, owners)` is `specs.owners_text`: for each identity of the chain
  that has an owner, `id=owner`, joined with `; `. The loop's invariant is in
  `proofs/Invariants.antt`. It looks up `id.as_str()` and pushes `"="` rather than
  `'='`, which gives the same bytes.
- `Author::actor_name` (through `types::name_of`) is `specs.name_part`: the bytes
  after the first `:`, or all of them. `name_of` splits on `":"` rather than `':'`, so
  std's contract is a plain byte match (`StartsWith`). `proofs/Names.antt` shows that
  a first match is the first `:` byte, and that no match means no `:` byte. A `:` is
  one byte, so its position is a boundary the search looked at. The answer is
  `types-name_of-returns` in `proofs/Lib.antt`.
- Planted bugs, each failing the trial or the build:
  - `legacy_kind` dropping a kind;
  - `agent`'s default as `human`;
  - `owners_line` joining with `;`;
  - `author_id` writing `harness-trust=`;
  - `implicit_author` defaulting to `mixed`;
  - `name_of` splitting on `>` (the build: the hand answer no longer checks).

### Step 8 (#267)

`exo_access_rt` now states its round trips (#225): `Chain::parse` reads back the text
of a chain (`texts.chain_text`), `to_strings` and `actor` say what they give, and
`Identity::parse` and `IdentityTrust::parse` read back `text` and `as_str`. With them,
and with the id of contract 7.5 given a contract here, two of step 6's three
hypotheses are discharged. Only H-text, which waits on `exo_vault_rt`, is left.

- `parse_record` is the text layer, then the new `read_record(stem, f)`. Its clause
  `round_trip` says `read_record(a.id, f)` is `Ok(a)` for fields `f` with
  `specs.FieldsOf f a salt`. `FieldsOf` now covers `chain`, `owners` and
  `identity_trust` too. The conditions on `a`, all stated in `specs/`, none an axiom:
  - `GoodId`, `GoodSalt` and `Plain`, as in step 6;
  - `specs.ChainOf a`: the chain is the texts of identities that `exo_access`
    accepts as a chain (`access.IsChain`, which takes in the name rule since #247), and
    the actor is the text of the last one;
  - `specs.OwnersOf a`: each entry is an agent and an owner that is not one, names
    that keep the name rule; each agent is in the chain; the entries are in key order,
    as in every `BTreeMap`;
  - `a.id ≡ specs.v2_id a salt`: the id is the one `id_of_salted` gives. This was
    H-id, a statement about code. It is now a condition on `a`, stated through a
    spec.
- **H-id**: `id_of_salted(a, salt)` is `specs.v2_id a salt`. That is the first 8 hex
  digits of the SHA-256 of `specs.v2_block`: the nine lines of contract 7.5, then
  `salt=<salt>` if there is a salt (`specs.salted`). `author_id_v2_salted` builds the
  block with `push_str` where it used one `format!`; the bytes are the same.
  `chain_line` joins the chain with ` > ` (`specs.chain_line`, `exo_access`'s
  `joined arrow`), where `id_of_salted` and `fields_of` used `join`. `opt_str` takes
  the place of `as_deref`. So `read_record`'s last check passes.
- **H-decode**: `decode_v2(f)` is `Ok(d)` with `specs.DecodedOf d a`, in four parts:
  - `read_chain` (new): `Chain::parse` of the chain line gives a chain whose texts are
    `a.chain` and whose last identity is `a`'s actor (`specs.ChainIs`). That is
    `Chain::parse`'s clause `round_trip`. `to_strings` and `actor().text()` then give
    `a.chain` and `a.actor`.
  - `read_identity_trust` (new): `IdentityTrust::parse`'s clause `round_trip`.
  - `parse_owners` gives back `a.owners`. A line written as `owners_line` writes it
    is read byte by byte. `owner_texts` (`specs.owner_pairs`, a state machine over the
    bytes) cuts it into `agent=owner` pairs. `read_identity` reads each side, through
    `from_utf8` and `Identity::parse`. `owners_of_pairs` inserts the pairs in turn
    (`specs.inserts`). Any line the byte path does not take, because `owner_texts`
    cannot cut it or `owners_of_pairs` refuses a pair, goes to `parse_owners_chars`,
    the twin's reader (`trim`, `split(';')`, `split_once('=')`), as before. For a line
    the byte path takes, the two agree: every part is then the text of an identity,
    which has no space, `;` or `=`. The test `owners_lines_read_the_same_both_ways`
    checks this on 26,880 lines. 24 of them take the byte path, among them 16 of two
    pairs joined with `; ` (8 naming one agent twice, where the last pair wins on
    both paths). 156 read as some map. It also checks every line `owners_line`
    writes, for 53 distinct pairs of a chain and an owner map: every subset of the
    three agents, each with or without an owner, with the chain forward or reversed.
    The 38 lines with owners are cut by `owner_texts` and inserted back by
    `owners_of_pairs` (the byte path itself). The 15 without owners are empty, and
    `owner_texts` gives `None` for them. `parse_owners` reads every one of them back.
  - `stray_owner` (new) finds an owner that is not in the chain; `in_chain` is
    `contains` with the contract `has_text`. For such an author `stray_owner` finds none.
- `proofs/Owners.antt` holds the lemmas, by induction:
  - The map from inserts: inserting the pairs a chain names (`specs.pairs_of`, in
    chain order) into an empty map gives back the map, when the map is in key order
    and the chain names every key (`inserts_pairs`). Several steps lead there:
    - `keep c m`, the entries whose key `c` names, in order;
    - inserting the next pair adds its entry, which is `altered` on a sorted list
      (`alter_keep`);
    - an identity the map has no entry for changes nothing (`absent`, by
      `text_total.trans`);
    - `text_cmp x y ≡ Equal` gives `x ≡ y` (`same_text`).
  - The text: the owners line is the pairs joined with `; ` (`owners_joined`). The
    byte reader cuts that back into the pairs (`owner_pairs_joined`), since no agent
    has `=` or `;` and no owner has `;` (`id_lacks`, from the name rule).
  - An empty owners line is that of no owners (`owners_empty`). The chain line of a
    chain is never empty (`chain_present`), so a version 2 record never reads as
    version 1.
  - The bytes of an identity are ASCII, so UTF-8 (`ascii_utf8`, copied from
    `exo_access`'s proofs, which another crate cannot import).
- Planted bugs, each failing the trial:
  - `owners_of_pairs` inserting owner and agent the other way round;
  - `chain_line` joining with `>`;
  - the salt line written `salt:`;
  - `read_record` checking the id without the salt;
  - `parse_owners` answering `None` for an empty line;
  - `decode_v2` taking the actor from `for_whom`;
  - `in_chain` answering `false` on a match;
  - `owners_of_pairs` refusing an agent rather than a non-agent.

### Step 9 (#284)

`exo_notes_rt` picks an observation row's author with `same_author` (`Authors::place`)
and a record with `same_fields` (`implicit_or_record`), so both now state their answer
(`specs/Same.antt`):

- `same_author(a, b) ≡ specs.same_author a b` and `same_fields(a, b) ≡ specs.same_fields
  a b`. The spec is the `&&` of one comparison per field, in the code's order. Texts
  compare with `text_eq` (as `str ==` does). The chain compares with `texts_eq`
  (`list_eq text_eq`), and the owners' entries with `owners_eq` (`list_eq entry_eq`,
  agent then owner). The enums compare by variant (`kind_eq`, `identity_trust_eq`,
  `opt_trust_eq`, `origin_eq`), and an optional text with `opt_text_eq`. Each is true
  exactly when the two sides are the same value: `text_eq-eq` in core's
  `Lemmas.Text.Pattern` and `Decides-list_eq` in the std lemmas
  (`compiler/lemmas/std/specs/Lemmas/Comparisons.antt`). A caller that wants that
  equality needs those lemmas, which `specs/Same.antt` does not restate.
- `String`'s `==` states no contract (see the library gaps), and neither, through it,
  does `==` on `Vec<String>`, `Option<String>` or `BTreeMap<String, String>`. The fields
  are therefore compared by new helpers in `types`, each with a contract:
  - `same_text` (`as_str() ==`);
  - `same_opt_text`;
  - `same_texts`, a `for` loop over one slice and `split_first` on the other;
  - `same_owners`, a `for` loop over one map's `iter()` and `next()` on the other's.
  The loop invariants say that what is left compares as the whole does. For the map,
  they also say that each iterator's `len` is the length of what it has left: `Reads`
  ends with `len ≡ 0 ⊎ left ≡ []`, and the invariant turns that into `left ≡ []`.
  `same_kind`, `same_trust`, `same_opt_trust` and `same_origin` (matches) state theirs
  too. Every goal is proved by the default tactic; there are no hand answers.
- The answers are those of the derived `==` they replace, field by field: `String ==`
  is `as_str() ==` (`string.rt`), and `==` on a `Vec`, an `Option` or a `BTreeMap`
  compares lengths and then entries in order.
- The new test `same_author_and_same_fields_compare_every_field` changes one field at a
  time, 20 ways (among them an owner's value, an extra or missing entry, a chain one
  shorter or longer, `None` against `Some`). It checks both functions both ways round.
- Planted bugs, each failing the trial:
  - `same_owners` comparing only keys;
  - `same_texts` answering `true` when the second list is longer;
  - `same_author` without the origin;
  - `same_opt_text` taking `None` as equal to `Some`.

### Step 10 (this PR)

`InsertedSlice` said what the run of new bytes is made of, for *some* line end and
flags. `insert_block` now also states *which* ones it picks (clause `placed`,
`specs.Placed` in `specs/Lines.antt`). The note's lines, as `insert_block` reads them,
are named `texts`, with `specs.TextsOf original (specs.line_ranges original) texts`:
each is the lossy decoding of its bytes (`specs.LossyText`), without a final `\r`.
The run goes at `min p.0 (length original)`, and it is exactly
`specs.assembled p.1 p.2 p.3 p.4 heading lines p.5`, where
`p = specs.placement original texts (characters_of heading)`.

`placement` spells the choices:

- **Kinds.** `text_kinds` marks the lines that are not frontmatter, a fence or inside
  a fence. Frontmatter is `front_lines`: a first line that is `---` (after any BOMs,
  before trailing white space), through the next line that is `---` or `...` (also
  before trailing white space); with no such line there is none. Fences are `fence_cs`: after leading white space, three or
  more backticks or tildes, with no backtick after a backtick run. A fence closes on a
  run of the same character, at least as long, with nothing but white space after it.
- **Headings.** `heading_cs` is a line with at most three bytes of leading white space,
  then one to six `#`, then a space, a tab or the end. Its text is trimmed, and a
  closing run of `#` is taken off when what is before it is empty or ends with a space.
- **The section.** `section_go` gives the first text line whose heading has level 2
  and text `characters_of heading`.
- **In the section.** The section ends at the next text heading of level 1 or 2
  (`end_go`). The run goes after its last line that is not blank (`kept_go`, blank
  being all `char::is_whitespace`), or after the heading. `close` holds when that line
  has no line end, `opened` when it is the heading, and `post` when the next line is
  there and not blank. `fresh` is false.
- **No such section.** The run goes at the end. `close` holds when the note is not
  empty and does not end with `\n`, `opened` when its last line is there and not blank, and `fresh`
  holds. `post` is false.
- **The line end.** `crlf` holds when the first line ends with `\r`, before its `\n`
  or, in a one-line note with no `\n`, before the end (`crlf_at`); the old code did the
  same.

The code is a new plain module `src/lines.rt`, every function `#[total]`, and each
with a contract but `first_line` and `to_u32`, which compute `first` and `before`
(not stated, see the open goals). It works over characters (`&[char]`, numbers in the specs) rather than
`&str`, because `exo_vault_rt`'s functions state no contract and other crates' proofs
cannot be imported (library gaps). `insert_block` no longer calls `classify`,
`heading_of` or `String::from_utf8_lossy`; it calls `line_ranges`, `line_texts`,
`text_kinds`, `chars_of` and `placement`. `lossy` is `from_utf8_lossy`'s loop over
`utf8_chunks()`, whose contract (`YieldsChunk`) the spec `LossyText` follows chunk by
chunk.

Proof notes:

- Loops that walk a slice use `split_first`/`split_last` or a `for` loop. Where a merged
  `if` in a loop body would not prove, a helper returns per branch (`kind_of`,
  `inside_after`, `kept_step`).
- A counter that might pass the slice length is the one goal the default tactic cannot
  close (`k + 1` with only `length < address_space`). So `front_lines` counts from 1,
  and `section_of`, `body_len` and `kept` state a `bound` clause (result below the
  length), which makes `in_section`'s index arithmetic automatic.
- Hand answers in `proofs/Lib.antt`: the `split_last` loops (`trim_end_ws`,
  `trim_end_hashes`), `without_cr`, the `for` loops over `chars()`, `utf8_chunks()` and
  ranges (`chars_of`, `lossy`, `line_texts`, `line_ranges`, `text_kinds`), `crlf_at`,
  `in_section`, and `insert_block`'s `placed`. `inserted` is now read off `placed`.
  The lemmas are in `proofs/Lines.antt` (`got_at`: what `get` gives is `get_elem?`).

That these copies answer as `exo_vault_rt` and std do is tested, not proved. The tests
are in `src/tests/lines_diff.rt`:

- `heading_cs` against `parse::heading_of`, and `all_ws` against `str::trim().is_empty()`,
  on every line of up to three of 22 pieces (10,648 lines), and twelve headings with
  closing runs of `#`;
- `text_kinds` against `classify`, and `front_lines` against `frontmatter::parse(..).lines`,
  on 55,897 notes of up to four lines (among them backtick fences with a backtick in
  the info string, fences indented by a tab or U+3000, a closer `...` with trailing
  white space, two BOMs before `---`, and `---` with a tab after);
- `lossy` and `chars_of` against `String::from_utf8_lossy` on every string of one or two
  bytes and 5,616 longer ones around the UTF-8 boundaries;
- `line_ranges` and `line_texts` against the cutting `insert_block` did before (ranges
  and texts), on 6,561
  notes of `\n`, `\r`, `\r\n`, bad UTF-8 and text.

The twin's `insert_block` differential tests (about 35,000 notes) pass unchanged.

Planted bugs, each failing the trial:

- `is_low_heading` taking level 3;
- `without_cr` stripping `\n` instead of `\r`;
- `kept_step` keeping the first line that is not blank rather than the last;
- `post` negated in `in_section`;
- `insert_block` passing `fresh` and `opened` to `assemble` swapped.

## Proved

`bazel build //rattle/crates/exo_write:exo_write_rt` proves the crate, tests included. No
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
- **Where the run goes, and its flags** (clause `placed`, step 10): the offset is
  `specs.placement`'s (at most the note's length), and the run is `specs.assembled` of
  `placement`'s line end and flags, for the note's lines as `specs.TextsOf` decodes
  them. `placement` spells `exo_vault_rt`'s `heading_of`, `classify` (frontmatter and
  fences) and the blank test over characters; that it agrees with them is tested
  (`src/tests/lines_diff.rt`), not proved.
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
- **`locate`'s base** (clause `base`): an `Ok` path is `specs.path_joined base note`
  for a `base` that is one of these:
  - `specs.vault_dir_of root`, the vault's directory as the root names it
    (`<root>/vaults/org`, or the vault `Root::for_vault` set), when there is nothing
    there yet;
  - a `specs.Resolved` path: absolute, with no empty, `.` or `..` segment after the
    root. That path is what `resolve` gave for that directory.

  With `inside`, the path is that base, a `/`, and a clean relative note.
- **The IO edge**:
  - `entry_at`: an `Err` is never `NotFound` (`specs.IsNotFound e → ⊥`); a path that is
    not there is `Ok(Entry::Missing)`.
  - `resolve`: an `Ok` path is `specs.Resolved`. `validate::is_resolved`, which checks
    it, is proved to answer `true` only for such a path.
  - `fsio::not_found` is `true` exactly when the error is `NotFound` (errno 2).
- **Author records read back what they write**, field by field (`specs/Records.antt`).
  Take an author `a` that `specs.Plain` admits (a record's, with no model or harness
  that is there but empty), whose id is 8 lowercase hex digits (`specs.GoodId`), and
  whose salt is none or 16 lowercase hex digits (`specs.GoodSalt`). Then:
  - `fields_of(a, salt, _)` has `specs.FieldsOf a salt`: the type, the id, the kind
    (`specs.kind_text`), the actor, the model and harness, their trusts
    (`specs.trust_text`) and the salt, each as a field holds it (`specs.present`), and
    no `principal` or `agent`.
  - `read_head(a.id, f)`, for any `f` with `FieldsOf a salt`, is `Ok` of a head with
    `a`'s id, kind, model, trusts, harness and salt (`specs.HeadOf`). Every check
    passes: type, id format, id against the file name, kind, both trusts, salt format.
  - `v2_only(f)` is `Ok`.
  - `decode_v2(f)` is `Ok` of the identities as `a` holds them (`specs.DecodedOf`),
    for an `a` with `specs.ChainOf a` and `specs.OwnersOf a` (step 8).
  - `finish(head, f, d)` is `Ok(a)` for a head with `HeadOf`, fields with `FieldsOf`,
    and identities decoded as `a` holds them (`specs.DecodedOf`). The `actor` check
    passes.
  - `id_of_salted(a, salt)` is `specs.v2_id a salt`.
  - So `read_record(a.id, f)` is `Ok(a)` (clause `round_trip`), when also
    `a.id ≡ specs.v2_id a salt`.

  `parse_record` is `read_record` of the fields its text layer reads, and
  `render_record` writes exactly `fields_text(fields_of(...))`. So
  `parse_record(a.id, render_record(a, salt, _))` is `Ok(a)` given H-text, the one
  hypothesis left (open goals), for an `a` whose text fields are each one line (H-text's
  condition) and that keeps the conditions above. Every author `session_author` builds
  keeps them, though that is not proved: `one_line`, a chain from `exo_access`, a config
  that refuses a model or harness that is not a non-empty single line, and the id from
  `id_of` (or a salted one from `settle_id`; when `settle_id` reuses an existing record's
  id, that id holds for the record's own salt, not for the salt `None` it returns). Also: `AuthorKind::parse(as_str k) ≡ Some k` and
  `Trust::parse(as_str t) ≡ Some t`.
- **No waiting lock in total code**: `WriteGate`'s atomics, and the leveled `scans`
  mutex behind `total_if { MayLock }` (`RootState::new` gives it level 0 in
  `proofs/Invariants.antt`).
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
  In step 6 each of these fails the trial too:
  - in `finish`, model and harness swapped;
  - in `fields_of`, the harness written as the model;
  - in `AuthorKind::parse`, `"ai"` read as `Mixed`;
  - in `resolve`, the `is_resolved` check dropped;
  - in `entry_at`, a `NotFound` returned as `Err`;
  - in `locate`, a missing vault answered under `vaults_dir` rather than `vault_dir`.

- **Author comparisons** (`specs/Same.antt`, step 9): `same_author ≡ specs.same_author`
  and `same_fields ≡ specs.same_fields`, field by field, through `same_text`,
  `same_texts`, `same_opt_text`, `same_owners` and the enum matches, each with its own
  contract.

## Open goals

- Every function of the library that does no IO is `#[total]`, or total when it may
  take its lock (`total_if { MayLock }`: `forget_order_scans`, `scan_of`, `put_scan`).
- **Author records, the text layer.** `read_record`'s round trip is proved (above;
  H-id and H-decode were discharged in step 8). `parse_record(a.id, render_record(a,
  salt, _)) ≡ Ok(a)` also needs one hypothesis, named here and not an axiom:
  - **H-text**: reading back the text gives the same fields:
    `frontmatter::parse(split_lines(fields_text(f)))` has `lines ≠ 0` (so
    `parse_record` does not refuse "it has no frontmatter"), and `read_fields` of it is
    `f`, for fields whose values are one line and not empty. `String::from_utf8_lossy` of the
    rendered (UTF-8) text is that text. This needs contracts from `exo_vault_rt` that it
    does not all state yet. `split_lines` cuts at line ends: it does since #243
    (`specs.text_lines`). `write_scalar` and `frontmatter::parse` must read back a
    scalar: today `parse` ensures only `result.lines ≤ length lines`, and
    `write_scalar` ensures nothing.

  When `exo_vault_rt` states them, H-text becomes a lemma and a follow-up discharges
  it. Not proved either: that the authors this crate builds (`session_author`,
  `settle_id`) keep `ChainOf`, `OwnersOf` and the id condition. That needs contracts
  on `exo_access`'s callers and chains that say which chain a caller gives.
- The functions that do IO are `#[unconfined]` and have no contract and no `#[total]`:
  `read_record_file`, `read_records`, `settle_id` and `ensure_record` in `authors`, and
  the IO functions of `store`, `fsio`, `writelog` and `append` (the file system, the
  clock, the lock file, `git init`, the log's files).
- `placed` (step 10) states `insert_block`'s choices through `src/lines.rt`'s specs,
  which copy `exo_vault_rt`'s `heading_of`, `classify` and frontmatter fences. That
  these copies agree with `exo_vault_rt` (and `lossy` with `String::from_utf8_lossy`) is
  tested, not proved; it needs contracts in `exo_vault_rt` (library gaps). Not stated
  either: `first`, `before` and `added`, which the differential tests check against the
  twin; and that `specs.LossyText` relates each byte string to one text only (the
  clause names the texts, and the code's are one such choice).
- That the `Resolved` base of `locate`'s path is the vault's directory, and that no
  symbolic link or other spelling on the way leads out of it. `base` and `inside`
  prove what the text of the path is. What that text names on disk rests on the OS, as
  the next section states (tested by `refused_paths_do_not_escape`, the hostile tests
  and the differential tests).

### Assumed of the OS

std gives `symlink_metadata` and `canonicalize` no contract (both are `#[partial]
#[unconfined]`). `fsio::entry_at` and `fsio::resolve` are the only calls of them on
`locate`'s path. What their contracts do not state, and `locate`'s safety rests on, is
this:

- **A1 (`resolve`, std's `canonicalize`)**: Rattle's std builds `canonicalize` from
  `lstat` and `readlink` (`library/third_party/rust/std/src/fs/links.rt`), name by
  name, as glibc `realpath(3)` does. Assumed: those calls answer truly, so when
  `canonicalize(p)` answers `Ok(r)`, then at the time of the call `r` names the same
  file or directory as `p`, and no segment of `r` is a symbolic link. Proved, not
  assumed: `r` is absolute with no empty, `.` or `..` segment (`specs.Resolved`),
  because `resolve` checks it.
  Not given, by the OS or by std: the spelling a directory stores. Every name of `r`
  is kept as written, so on a file system that folds case (vfat, ext4 casefold, CIFS)
  `locate`'s spelling checks (`spelled` against the note) do not see a respelling in
  case. The twin has the same gap on Linux; on macOS, where Rust's `canonicalize`
  returns stored names, the twin catches it and this crate does not.
- **A2 (`entry_at`, `lstat(2)`)**: when `symlink_metadata(p)` answers `Ok`, its kind is
  that of the entry at `p` itself at the time of the call. A final symbolic link is
  `Link`, not what it points to. `NotFound` means no entry is at `p`. Proved, not
  assumed: an `Err` is never `NotFound`.
- **A3 (no other writer of the vault's tree)**: between `locate`'s checks and the write,
  no other process creates, replaces or moves an entry on the note's path, the vault
  directory included, whether `locate` saw it or saw nothing there (a missing vault,
  or the first missing segment, where the walk stops). The write lock keeps out only
  exo writers (time of check against time of use).

From A1 to A3: every directory on the note's path that exists is a real directory, not
a link. Its resolved path is under the resolved vault, its text is the note's, and it
is not hidden or `sources`. The file, if there, is a regular file whose resolved path
is the note's. Nothing is created through a link. That the stored spelling is the
note's is not among these (A1).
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
- `std::fs::canonicalize` and `std::fs::symlink_metadata` have no contract
  (`#[partial] #[never_panics] #[unconfined]`), so what they answer is assumed (A1, A2
  above). `Metadata` and `FileType` tie nothing to the file system either.
- A plain `Mutex::lock` is `#[partial]` (it may wait forever). Only a leveled mutex,
  under `total_if { MayLock }`, is total; atomics are total.
- `exo_vault_rt`: `write_scalar` has no contract, and `frontmatter::parse` ensures only
  `result.lines ≤ length lines` (H-text above). `split_lines` has read back
  (`specs.text_lines`) since #243.
- Closed by #225: `exo_access_rt`'s `Chain::parse`, `to_strings`, `actor`,
  `Identity::parse`/`text` and `IdentityTrust::parse`/`as_str` had no contracts that
  read back (H-decode, discharged in step 8). Its proofs are not importable from another
  crate, so `proofs/Owners.antt` copies the six ASCII lemmas it needs.
- `<[String]>::contains` states its answer through `T-PartialEq.eq`, and `String`'s
  `eq` (`library/std/src/string.rt`) states no contract of its own, so
  `authors::in_chain` compares `as_str()`s in a loop instead (contract: `has_text`).
  For the same reason `same_author` and `same_fields` compare their texts, lists and
  maps with `types::same_text`, `same_texts`, `same_opt_text` and `same_owners` (step 9).
- A `PathBuf`'s `Deref` to `Path` gives only `lends`, which the tactic does not take
  to the bytes; `PathBuf::as_path` states `result.bytes.now ≡ self.now.bytes`.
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
- `exo_vault_rt`'s `parse::heading_of`, `fence_of` and `classify` state no contract.
  `frontmatter::parse` says where frontmatter ends only for lines of the form it
  writes (since #294), not for any note (a byte-order mark, a `...` closer, a line
  that is not a field). Other crates' proofs cannot be imported. So `src/lines.rt` copies them with contracts
  of its own (step 10), and tests them against the originals.
- `String::from_utf8_lossy` has no contract; `<[u8]>::utf8_chunks` does (`YieldsChunk`),
  so `lines::lossy` is the same loop over it.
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
write; `src/lines.rt` against `exo_vault_rt`'s `heading_of`, `classify` and
`frontmatter::parse` and std's `from_utf8_lossy` and `trim` (step 10); `insert_block` on about 35,000 generated notes (every note of up to three of
eleven kinds of line, with `\n` and `\r\n`, with and without a final line end, into
either section, with zero, one and two lines), and fourteen longer notes (headings after
and inside frontmatter and fences, a level-3 heading of the same name, look-alike
headings, a `\r` inside a line, mixed line ends, bytes that are not UTF-8); log lines
(an entry, an older entry, a read line, an entry by position, every prefix of each and a
dozen variants: `parse_any`'s verdict and value, `entry_charge`/`read_charge`, `pieces`,
`order_of`); and PR #45's corpus: `insert_block`, temporary names, validators,
`new_note_head`, `write_atomically` on disk, a leftover temporary, a failed write, and
refused escape paths. `src/tests/names.rt` writes a table of names and every ASCII
character in a name to a disk: the walk gives the twin's files and counts, takes what
`exo_vault_rt::path` takes, and finds what `check_note_path` lets a write make.

## Verification

From `rattle/`, with `--override_module=rattle=/home/ubuntu/rattle/rattle`, output base
`$HOME/.cache/bz-exo_write_rt`, and the shared disk cache:

- `bazel run //rattle/crates/exo_write:exo_write_rt.dev` — trial passes
- `bazel run //rattle/crates/exo_write:exo_write_rt.tests.dev` — trial passes
- `bazel build //rattle/crates/exo_write:exo_write_rt` — the proved build passes
- `bazel test //rattle/crates/exo_write:exo_write_rt_test --nocache_test_results` — passes,
  every test of the crate green (the PR gives the count and times)

## Size

See the PR for the counts of this step.
