# exo_text_rt

The native Rattle rewrite of `//crates/exo_text` (issue #10). The twin crate stays the
reference: `src/differential.rt` runs both on the same inputs and compares the results.

## Layout

| Module | Written in | What the build checks |
|---|---|---|
| `ids` | plain Rattle | totality, no overflow or bad index, and the contracts below |
| `run` | plain Rattle | every function `#[total]`, the list and run round trips below, and `RunBuilder` against the batch model of `specs/Batch.antt` |
| `fold` | plain Rattle | `#[total]`, and the fold on ASCII |
| `keys` | plain Rattle | `#[total]`, the key layout and its round trip, and `text_keys` as the window keys of the folded characters |
| `verify` | plain Rattle | `#[total]` where the function is not generic, `count_lines` exactly |
| `paging` | plain Rattle | `#[total]`, `rank::page` exactly |
| `current` | plain Rattle | `#[total]`, the `CURRENT` file round trip, its canonical form, and the run file digits and their order |
| `found` | plain Rattle | `#[total]`, how the index combines `And` and `Or` |
| `digits` | plain Rattle | `#[total]`, the regex reader's repetition counts exactly |
| `trigram` | plain Rattle | no overflow or bad index; every function `#[total]`, the written-out `Hash` and `Debug` included; `Ord` is a total order; the constructors never lose what holds |
| `plan` | plain Rattle | no overflow or bad index; every function `#[total]`; `query_words` exactly; `bare_word` gives a piece of the word; `plan` never under-selects in literal and words mode, and in regex mode for a reading of the pattern in `specs/Regex.antt` (exact on ASCII literals; beyond ASCII, as in literal mode, the fold is left open) |
| `rank` | plain Rattle | every function `#[total]`, no NaN precondition left on the scores |
| `store` | plain Rattle | no overflow or bad index; `Run::open`'s round trip from the bytes of a valid run, `Table::find`, `Run::postings`, and `Stack::new`/`lookup` against the model of `specs/Stack.antt`, for in-memory sources; the run file name and its order; `#[total]` and confined but for the file system |
| `index` | plain Rattle | no overflow or bad index; `Batch` and `TrigramIndex` `#[total]` and confined; the generic query evaluation never drops a document whose postings cover it; `TrigramIndex::candidates` is complete for documents the stack's lookups find (`skt.Covered`), for in-memory sources (a `FileSource`'s `holds` is `⊥`); `Batch` against the batch model, and the lemmas by which a stack of batch runs covers each document whose last word is an `add` (composed by hand, for files of at most `2^30` bytes; see "Batches") |

Every module is plain Rattle. Only the tests are in the Rust dialect: each module's
tests are in `src/<module>_tests.rt` (where a failed assertion panics), and
`differential.rt` compares the crate with the twin.

`paging`, `current`, `found` and `digits` are the pure parts of `rank`, `store`, `index`
and `plan`, split out earlier so that they could carry contracts. `store` re-exports
`encode_current`, `parse_current` and the `CURRENT` constants, and every module keeps
the twin's public interface, with two exceptions. One field became `pub(crate)`, for the
tests only: `Run::source`, whose read counters a test checks. And `StoreError::Io` holds
a `String`, the `{:?}` text of the `std::io::Error`, where the twin holds the error
itself, so that `StoreError`'s and `IndexError`'s `Debug` are total (see "Totality of
the builders" below).

`trigram` keeps its query type and re-exports the key functions, which live in the
plain `keys` module. The crate is confined. A module-level `#![unconfined]` is rejected
in a plain crate, so every function in `store` and `index` that touches the file system
carries `#[unconfined]`: `FileSource`, `RunDir`, `TrigramDir` and the scan helpers that
the tests use. The rest of `store` and `index` (`MemSource`, `Run`, `Stack`, `Batch`,
`TrigramIndex`) is `#[total]` and confined. `Source`'s methods are declared confined, and
`FileSource`'s implementation marks its own `#[unconfined]`, so a generic function such as
`TrigramIndex::candidates` is confined, and its caller is unconfined only when it
instantiates it with a `FileSource`. Every test in `differential.rt` is unconfined,
because it calls the twin crate, which is unconfined.

## What is proved

Specs are in `specs/` (`Ids`, `Run`, `Text`, `Store`, `Found`, `Digits`, `Plan`, `Order`,
`Impls`, the models of `TrigramQuery`'s written-out trait impls, and `Index`, the
index's completeness lemmas), loop
invariants and measures in `proofs/Invariants.antt`, lemmas in `proofs/Ids.antt`,
`proofs/Run.antt`, `proofs/Names.antt` and `proofs/Current.antt`, the hand-written answers
in `proofs/Lib.antt`, the planner's lemmas and answers in `proofs/Plan.antt`, the laws of
`TrigramQuery`'s impls in `proofs/Impls.antt`, the answers about its `Clone`, `Drop` and
`Hash` (and the sizes of its `Debug`) in `proofs/Derives.antt`, the index's answers in
`proofs/Index.antt`, the byte level's in `proofs/Store.antt`, `text_keys`'s in
`proofs/Keys.antt`, and the batch model (`specs/Batch.antt`) with its answers in
`proofs/Batch.antt`.

### The round trips

- **Id lists**: `get_ids`'s `round_trip`: for ascending ids below `2^64`,
  `get_ids (id_list xs) ≡ Ok xs`. With `put_ids` (which appends exactly `id_list ids`)
  this is `get_ids (put_ids ids) ≡ Ok ids`.
- **Runs**: `encode_run`'s `encodes`: when it returns `Ok b`, then `b` is
  `run_bytes data` (`specs/Run.antt`, the file format byte for byte) and `data` is
  `Valid` (the rules written at the fields of `RunData`) and `Fits` (its numbers fit
  their types). `parse_run`'s `round_trip`: the bytes `run_bytes d` of a `Valid`, `Fits`
  run decode to `Ok d`. Together: whatever `encode_run` writes, `parse_run` reads back
  as the same run. `encode_run`'s `complete`: every `Valid` run is encoded.
- **`CURRENT` files**: `parse_current (encode_current first next) ≡ Some (first, next)`
  for `first ≤ next` (`round_trip`), with `encode_current` giving exactly
  `current_bytes first next`. `parse_current`'s `canonical`: when it returns
  `Some (f, n)`, then `f ≤ n` and the input is exactly `current_bytes f n`. So each live
  range has one `CURRENT` file, and no other 32 bytes are taken for one. The step it
  needs, `little_endian (length bs) (of_little_endian bs) ≡ bs` for bytes, is private
  in the library, so `proofs/Current.antt` proves it again (`le-back`, 15 lines).
- **Run file names sort as numbers do**: `run_file_digits` and `run_file_name` have an
  `order` clause: for every `m < 2^64` above `n`, the name of `n` is smaller as bytes
  (`bytes_lt`) than the name of `m`. `run_file_name` is exactly `run_name n`, the twenty
  digits and `.run`. `proofs/Names.antt` proves the order one decimal place at a time:
  a generic step (a smaller digit decides, an equal one passes to the rest) and, at each
  of the twenty places, the two facts about remainders that `omega` gets for a literal
  divisor.

### `ids`

- `fnv1a_more`, `fnv1a`: the result is `fnv` of the bytes, the FNV-1a twin.
- `put_varint`: appends exactly `varint value` (LEB128).
- `get_varint`:
  - `reads`: the result matches `rd`, the twin of the decoding loop: `Ok (v, pos + n)` when
    the twin reads `v` in `n` bytes, an error otherwise.
  - `round_trip`: for every `v < 2^64`, bytes starting `varint v ++ rest` at `pos` give
    `Ok (v, pos + length (varint v))`.
  - `canonical`: when it returns `Ok (v, next)`, then `pos < next ≤ length bytes` and the
    bytes between are exactly `varint v`. Overlong spellings (such as `[0x80, 0x00]`) and
    values past 64 bits are rejected, so each value has one spelling.
- `is_ascending`: the result is `ascending ids` (strictly ascending).
- `put_ids`: appends exactly `id_list ids` (first id, then each gap minus one, as varints).
- `get_ids`: `canonical`: when it returns `Ok xs`, `xs` is ascending and `id_list xs` is
  exactly the input bytes. So a section decodes to one list only, and only from its own
  spelling. `round_trip`: above.
- `intersect`, `union`, `difference`, `is_subset`: the result is `inter`, `uni`, `diff`
  and `subset` of the inputs. These twins (`specs/Ids.antt`) are the merges the code
  does, written by structural recursion on the first list; they hold for any input, and
  for ascending inputs they are the intersection, union, difference and inclusion.

### `run`

- `bytes_lt`: the twin `bytes_lt` (first difference decides, a prefix is smaller).
- `u32_at`, `u64_at`: `le_at`, the little-endian number at a place or `None` past the
  end. `header_u64`: `Ok v` when `le_at` gives `v`.
- `encode_header`: exactly `header_bytes header`. `parse_header`: `round_trip`, the bytes
  `header_bytes h ++ rest` of a header whose fields fit read back as `h`.
- `layout`: when the file length the header implies (112 header bytes, 16 bytes per
  table entry, and the section lengths) is below `2^64`, the places of every section,
  each as a sum of the header's fields.
- `section`: inside the bytes, exactly `take len (drop at bytes)`.
- `parse_id_section`, `parse_postings`: `round_trip`, the `id_list` of an ascending list
  with the right count and checksum (a non-empty list, for postings) gives that list.
- `Table::ends`, `starts`, `key`, `postings_range` (`of_entries`): on the table and keys
  of a list of entries, what the table says for entry `i`: the ends and starts of its key
  and postings, the key itself, and where its postings lie.
- `Table::parse`: `round_trip`, the table and keys of entries whose keys ascend and whose
  postings are not empty are accepted, and the table returned holds those entries.
- `check_data`: `valid` (`Ok` means `Valid data`) and `complete` (`Valid data` means `Ok`).
- `encode_run`, `parse_run`: above.
- All 30 functions are `#[total]`, including `merge_runs`, `Table::find` and
  `RunBuilder`. (`Table::len`'s contract only says it returns the stored `count` field.
  It does not say that this is the number of keys `parse` checked.)

### The plain halves of the Rust-dialect modules

- `paging::page` (`rank::page`): the page is exactly `take limit (drop offset items)` and
  the flag is `offset + limit < length items`, for every offset and limit up to
  `usize::MAX`. So pages of a positive limit laid end to end give every hit once, in
  order.
- `current::encode_current`, `parse_current`: above. `run_file_digits`: the twenty ASCII
  digits `decimal 20 (10^19) n` of `n`, most significant first, so the length is 20.
- `found::and_found`, `or_found` (`index`'s `eval`): `None` (narrows nothing) is the unit
  of `And` and absorbs `Or`; two lists meet in `inter` and join in `uni`.
- `digits::decimal_digit`: `Some (c - 48)` exactly for `'0'..='9'`. `read_number`: the
  twin `number`, the longest run of digits at `pos` read with the code's saturation at
  `u32::MAX`, and `pos < end ≤ length chars` when it returns `Some (value, end)`.

### The modules ported to plain Rattle in this round

`trigram`, `plan`, `rank`, `store` and `index` were in the Rust dialect, where only
memory safety is checked. They are plain now: every overflow, index, cast and float
obligation is discharged, and so is every drop. What that took, beyond `Drop` derives
and moving the tests out:

- `rank`: the scores are computed on `MaybeNan<f64>`, whose operators have no NaN
  precondition (`f64`'s have one per operation). A result that is not NaN has the bits
  that `f64` arithmetic gives, and `FloatCast` from the integers rounds to nearest, as
  Rust's `as` does, so the scores are bit-for-bit the twin's (the differential tests
  compare `Debug` output). `plain` turns a `MaybeNan` back into `f64` through its bits.
  `corpus_of`'s inner loop stops at `term_lines.len()`, which is `terms`. The place
  counter in `rank` saturates instead of wrapping; it counts one file's lines, so it
  never gets there. Every function in `rank` is `#[total]`, with measures in
  `proofs/Invariants.antt`.
- `plan`: the parser moves through `advance`, which stops at the end of the pattern.
  Every caller has just seen a character there, so the guard never fires; without it
  each `pos += 1` would need a "`pos` is inside the pattern" fact across calls. A group
  saves `depth` before reading its inside and restores it after; reading a group whole
  leaves the depth as it found it, so this is the old `+= 1` / `-= 1`. `query_words`
  walks `char_indices` instead of adding up `len_utf8`. `peek`, `advance`, `bump`, `eat`
  and `number` have contracts on `pos`, which give the measures that make `class`,
  `repetition` and `escape` `#[total]`.
- `store`: `Source` requires `Drop`. `Stack::new`'s loop keeps a shadow per run (loop
  invariant); `lookup`'s loop also stops at the end of `shadows`, which is the end of
  `runs`. `RunDir::run_count` saturates at zero; `first ≤ next` always holds (it is what
  `parse_current` checks, and `push` and `merge` keep it), but a type invariant would be
  needed to say so. `MemSource`'s read counters (public, for the tests) wrap, as the
  twin's `+=` does in a release build; a debug build of the twin panics there instead.
- `index`: nothing beyond `Drop` derives.
- `trigram`: the readers are `#[total]` with sizes `80 - depth`.

Each of these steps keeps the twin's results: the 66 tests ported from the twin and the
17 differential tests pass, including `plain_ports_agree`, which aims at what changed
(scores with counts near `u32::MAX` and line totals near `u64::MAX`, `round4` on every
edge float, 2,000 `CURRENT` files with any numbers (three in four with a valid checksum,
the rest with one bit flipped), 2,000 pairs of run file names compared with the twin's
and in byte order, and the regex reader on
unclosed groups, nesting past the depth limit and broken `\p{`).

### Totality of the builders, the index and the store

`exo_search_rt` calls `plan`, `Batch` and `TrigramIndex` from total functions, so these
are `#[total]` now, with everything they call. The public API is unchanged.

- `store` and `index`: every function but the file system's is `#[total]` (see the
  layout above for confinement). `Stack::new`'s loop is measured by `i`, and the loops of
  `lookup` and `merged` by `runs.len() - i`, with the length of `runs` kept as an
  invariant. `eval` (the query evaluation behind `TrigramIndex::candidates`) recurses on
  the query with size `80 - depth`.
- `trigram`: the constructors (`literal`, `literal_folded`, `and`, `or`, `from_set`,
  `limited`) put queries in a `BTreeSet` and sort them, which calls `TrigramQuery`'s
  `Ord` and `PartialEq`. The derived ones cannot be proved total (see the library gaps:
  `Vec`'s comparisons are total only when the element's are total on *every* pair, and
  the element here is the type being defined). So `PartialEq`, `Eq`, `PartialOrd` and
  `Ord` are written out: `cmp` ranks `All < Tri < And < Or`, compares `Tri`s by their
  bytes and the parts of `And`s and `Or`s with `cmp_parts`, a loop that stops at the
  first part that differs and otherwise lets the shorter list come first; `eq` is
  `cmp == Equal` and `partial_cmp` is `Some(cmp)`. This is the order the derive gives
  (the differential test `query_orders_agree` compares it with the twin's derived one
  on 3,000 pairs of random trees, at least a quarter of them equal). `cmp` and `cmp_parts` are
  `#[total]`, with sizes from `qsize`, the number of nodes of the tree, and
  `cmp_parts` ensures that it is `qcmps`, the model of comparing lists of parts.
  - The model `qcmp`/`qcmps` (`specs/Plan.antt`) is a total order:
    `specs/Order.antt` proves `qtotal : IsTotalOrder qcmp` with the library's
    `from_chains` (flipping the arguments reverses the result, and two steps in one
    direction give a step in that direction), by mutual induction over the ring. It
    also proves `same_query`: `qcmp p q ≡ Equal → p ≡ q`. `proofs/Impls.antt` gives the
    laws each impl owes (`PartialEq`, `Eq`, `PartialOrd`, `Ord`, `Hash`) from these.
  - The type is `#[total]`, so its derived `Clone` and `Drop` are proved total too
    (`proofs/Derives.antt`, sizes `qsize`). `Hash` and `Debug` are written out and
    `#[total]`: a derived `Debug` under a total type is refused, and a derived `Hash`
    gets no generated totality proof. Neither can go through the library's `Vec` impls
    or `debug_tuple`'s `field`, whose totality is asked of the element's impl on every
    value (see the library gaps), so both recurse directly: `Hash` calls `hash_parts`
    (the length as a `usize`, then each part's `hash`), and `Debug` calls `debug_query`
    and `debug_parts`, which write the derive's text for `{:?}` and for `{:#?}` (four
    spaces per level, a trailing comma after each field) themselves. Their sizes are
    `2 * qsize` of the query and `2 * qsum + 1` of the parts, as for `cmp`. The written-out
    `Hash` is tied to its model: `proofs/Derives.antt` proves that it hashes as `qhash`
    says. It writes the variant as one byte and then the field (the twin's derive writes
    it as an `isize`, so hash values differ from the twin's; nothing compares them). Its
    `respects_eq` law (equal queries hash alike) follows from `same_query`. The
    differential test `query_text_and_hash_agree` runs 3,000 random queries (with
    quotes, backslashes, newlines and non-ASCII in the text): `{:?}` and `{:#?}` of the
    query, and `{:#?}` of it inside `Some(vec![…])`, equal the twin's, and the bytes the
    hasher sees equal an encoding computed from the twin's tree. `Debug` is proved total
    only; its text is checked by this test, which also passes width and precision
    flags and a writer that fails part way. The hash model writes a list's length in eight
    bytes, as `write_usize` does on a 64-bit target.
  - The types `exo_search_rt` derives over are `#[total]`, so their derived `Clone`,
    `Default`, `PartialEq`, `Eq`, `Hash` and `Drop` are total: `SearchMode` and `Pattern`
    (`plan`), `SymSpan`, `FileLine`, `FileMatch`, `CodeSearch`, `GroupBy` and `Group`
    (`rank`), `RunError` and `Section` (`ids`), `StoreError` and `IndexError`. A derived
    `Debug` under a total type is refused, so each has its `Debug` written out and
    `#[total]`, with the derived text (`debug_struct` and `debug_tuple` over fields whose
    `Debug` is total). `StoreError::Io` keeps the `{:?}` text of the `std::io::Error`
    instead of the error, whose `Debug` is not total; under `{:#?}` or with width or sign
    flags that text is still the plain `{:?}` text, on one line. The differential test `written_out_debugs_agree` compares `{:?}` and
    `{:#?}` of every variant and of 200 random searches with the twin's derived text.
    With these, `exo_search_rt`'s `CodeQuery`, `Found`, `Request` and `SearchResult`
    check as total without their `#[partial]` (tried locally; that crate is left as
    it is here).
  - `plan`: `regex_query` and the reader's recursion (`alternation`, `concat`, `group`)
    are `#[total]`, with sizes `3 * (32 - depth) + 2`, `+ 1` and `+ 0`: a group's content
    is read one level deeper, and groups stop at `MAX_DEPTH`. The loops of `alternation`,
    `concat` and `group` are measured by the characters left. For that, the reader's
    steps have contracts on what they move: `eat` moves by one when it returns `true`,
    `number` does not move when it returns `None`, `alternation` and `concat` keep the
    pattern and the depth and never move back, `group` moves forward, and `class`,
    `escape` and `repetition` keep the pattern and the depth and never move back
    (`class` and `escape` move forward when they return a part). `needs_query` recurses
    with size `32 - depth`.

A wrong `ensures` on `cmp_parts`, a loop that never ends in `Batch::is_empty`, and a
size off by five in `group` were each planted and each failed the build.

### The index never drops a hit, given complete postings

`index::eval` and `candidates_of` (the body of `TrigramIndex::candidates`) are generic
over a crate-private trait, `Postings`, with a ghost relation `covers index d keys`:
the index knows document `d`, and every key in `keys` lists `d`. Its methods promise
what the evaluation needs: `every_doc` holds every covered document, and while `d` is
covered, `posted key` gives an ascending list that holds `d` when `key` is in `keys`, and
keeps `covers`. The ordering is promised only under `covers` too, which is all the
evaluation needs.

`candidates_of`'s `complete` clause: if `covers index d (chars_keys f)` holds for
characters `f` (`AreScalars f`; for a real index, the document's folded text), and
their UTF-8 bytes satisfy the
query (`ptwin.holds (encode_all f) query`, the planner's semantics), then the result
has `d` (`None` means every document). So the trigram filter never drops a true hit.
`chars_keys f` (`specs/Index.antt`) is the keys of the windows of three consecutive
characters, `key_bytes (tri_key a b c)`.

The steps, in `specs/Index.antt` and `proofs/Index.antt`:

- A `Tri` whose text occurs in `encode_all f` names a window of `f`: `key_of_str` now
  says its three characters are scalars whose encoding is the text, and a UTF-8 lemma
  (`occurs_window`, from `split`, `mid` and `lead`: an encoding that occurs at a lead
  byte starts at a character boundary) shows that three encoded characters that occur
  in `encode_all f` are three consecutive characters of `f`.
- `inter` keeps `d` when both inputs are ascending and hold it; `uni` keeps it from
  either side; both keep the result ascending (`inter_in`, `uni_in_left`, `uni_in_right`,
  `inter_asc`, `uni_asc`, used by `and_step` and `or_step`).
  `inter` and `uni` (`specs/Ids.antt`) are the models of the merges `found` proves for
  `and_found` and `or_found`, so the `And` and `Or` loops carry, for every covered
  document, "if the query holds, every part left holds and the result so far has `d`"
  and "if the query holds, some part left holds or the result so far has `d`".
- The early exits (`And` on an empty result, `Or` once a part narrows nothing, and the
  depth limit, which narrows nothing) keep it.

A key flipped in `Tri`'s lookup and an empty result for `All` were planted, and each
failed the build.

This is a statement about any `Postings` whose `covers` holds. The next section gives
`Stack`'s `covers`, and with it a `complete` clause on `TrigramIndex::candidates` itself.

### The byte level: what a stack of runs returns

`specs/Stack.antt` holds the model, `proofs/Store.antt` the proofs. A run is described
by the `RunData` it was encoded from (`rtwin.run_bytes d`, the twin of `encode_run`).

- **`Source`** has a ghost relation `holds source b`: the source reads as the bytes `b`.
  `size` and `read_at` keep it, and in bounds `read_at` fills the buffer with
  `take n (drop offset b)`. `MemSource`'s `holds` is `bytes ≡ b`, and its `read_at` is
  proved. `FileSource` keeps the default `⊥`, so nothing is claimed about files.
- **`Run::open`** (`round_trip`): for `d` that keeps the rules (`Valid`), fits its types
  (`Fits`) and the limit, a source that holds `run_bytes d` opens to a run that is
  `skt.Opened … d`: its ids, tombstones, table, keys, postings offset and kind are those
  of `d`, and the source still holds the bytes. Each section read (`read_section`) is
  `take len (drop offset b)` when it is within `b` and the limit, and the checks of the
  header, the sections and the membership pass on such bytes. `Run::kind`, `ids` and
  `removed` return those fields.
- **`Table::find`** (`of_entries`): over a table of entries whose keys ascend, a hit is
  the index of the entry with that key, and a miss means no entry has it. The binary
  search keeps "every entry below `low` is less than the key, every entry from `high` is
  greater" (`bytes_lt` is a strict total order: `lt_irrefl`, `lt_trans`, `lt_total`).
- **`Run::postings`**: in a run opened from `d`, the list `d` files under the key, or
  none (`skt.posted_of key d.entries`); the run stays opened from `d`.
- **`Stack::new`**: for runs whose ids, tombstones and kind are those of `datas`, all of
  the stack's kind, each run's shadow is `skt.cover` of the newer runs (every id and
  tombstone they name), and the documents are `skt.live_of datas`: each run's ids less
  what newer runs name.
- **`Stack::lookup`**: in a stack that stands for `datas` (`skt.RunsOf` and
  `skt.ShadowsOf`), the lookup is `skt.look key [] datas`: each run's list less its
  shadow, merged oldest first. It is ascending (`look_asc`, from `diff_asc`, `uni_asc` and
  the runs' `PostingsOk`). By the definition of `look` (each run's list less `cover` of
  the newer runs), a document that a newer run replaces or tombstones does not come back
  from an older run; no separate lemma states this.
- **`mem_stack`, `TrigramIndex::from_files`, `docs`**: for files that are `run_bytes` of
  `datas`, one for one (`Valid`, `Fits`, at most `2^30` bytes, the trigram kind), the
  stack stands for `datas` (`skt.StackOf`), and `docs` is `skt.live_of datas`.
  `mem_stack` now opens the files with an index loop; the behaviour is the same.
- **`Stack`'s `covers`**: some `datas` that the stack stands for, with `d` among
  `live_of datas` and found by `look key [] datas` for every key in `keys`
  (`skt.Covered`). `every_doc` and `posted` keep their promises under it.
- **`TrigramIndex::candidates`** (`complete`): in an index that stands for `datas`, a
  document `d` with `skt.Covered d (chars_keys f) datas` whose text satisfies the query
  is a candidate. This is for in-memory sources: a `FileSource`'s `holds` is `⊥`, so
  for an index read from a `RunDir` the clause promises nothing.

A swapped `difference(&shadow, run.ids())` in `Stack::new`, and a shadow off by one run in
`skt.ShadowsOf` (`cover (drop i datas)`), were planted; the first failed at the `live_of`
step, the second in both `Stack::new` and `Stack::lookup`.

The next section closes the step from batches to `skt.Covered`.

The differential test `stacks_match_the_model` checks `skt.live_of` and `skt.look`,
transcribed over sets, against both crates' `mem_stack` (documents and lookups of every
key the runs file, plus probes) and against `from_files`'s `docs`, on random stacks.

### The planner never under-selects

A plan never demands a trigram that a matching text lacks (a text matches a literal
search when it contains the literal, and a words search when it contains every word,
each on some line): the index may over-select
candidates, but it never under-selects, and `verify` makes the final decision. This is
proved for literal, words and regex mode (regex mode against a reading of the pattern
described in "Regex mode" below). In every mode a literal character beyond ASCII is pinned
only by its place, not by its fold (see "The fold beyond ASCII" below), so for such
characters the contracts constrain the shape of the plan, not which trigrams it asks for.

The semantics is `holds text q` in `specs/Plan.antt`: the folded text `text` (UTF-8 bytes)
has what `q` demands. `All` demands nothing, `Tri t` asks that the bytes `t` occur in
`text` (`Occurs text t`: `text ≡ before ++ t ++ after`), an `And` asks every part and an
`Or` one part. `TrigramQuery` is recursive, so its logic type is a ring
(`trigram-TrigramQuery`, `-list`, …); `holds`, `holds_all` and `holds_any` are one
`abbrev mutual` over it, and `every`/`some_of` say the same over the list a `Vec` holds.
`every_back`/`some_back` (`proofs/Plan.antt`) go between the two through `trigram-TrigramQuery-list-back`.

The six steps: the first is the spec above, and each of the others is a contract the
build checks.

1. `holds` itself, as above.
2. `accepts_at` (and `accepts_folded`): `holds folded self → result ≡ true`. The depth
   limit only answers `true`. A `Tri` goes through `str::contains`'s `IsFirstMatch`
   contract (`found`: a needle that occurs is found); the loops over the parts of
   an `And` and an `Or` carry `holds_all`/`holds_any` of what is left.
3. `and`, `or` and `from_set`. `from_set`: when every member of the set holds (`and`) or
   one does (`or`), the result holds, for an empty set (`All`), a single member (returned
   unwrapped) and the `And`/`Or` of them; its loop keeps `parts ++ left ≡ members flat`.
   `and`: `every text parts → holds text result`. `or`: `some_of text parts → holds text
   result`. Both go through the flattening into a `BTreeSet`: `BTreeSet::insert`'s
   `Alters` says that the set after is the set before with the key put in, or kept when
   an equal key was already there (`insert_every`, `insert_some`). An equal key is equal
   by `Ord`, and the step that carries `holds` across it is `same_query`:
   `qcmp p q ≡ Equal → p ≡ q`, where `qcmp` is the model of `TrigramQuery`'s `cmp`
   (`specs/Order.antt`, by mutual induction with `same_parts` over the ring:
   `And`/`And` and `Or`/`Or` compare the lists of parts, `Tri`/`Tri` the bytes, and
   different constructors are never `Equal`).
4. `literal`: `fold_str` has a contract now (`Folds text result` in `specs/Text.antt`: the
   text and the result are the UTF-8 of two lists of characters of the same length, and
   each ASCII character folds by `fold_ascii`). `literal(s)` is
   `literal_folded(&fold_str(s))`, and `literal_folded(f)` ensures `Occurs text f → holds
   text result`: each window of three characters of `f`, as UTF-8, occurs wherever `f`
   does (`occurs_window`), and `and` of the windows holds. `literal` ensures that there is
   a `folded` with `Folds s folded` and `Occurs text folded → holds text result`.
5. `limited`: `holds text self → holds text result`. The kept parts of an `And` are some
   of its parts (the trigrams picked evenly, then the other parts, in the order `sort_by`
   leaves them, which is a `Permᴰ` of them, while they fit), so each holds and so does
   the `And` of them; `All` always holds.
6. `plan`, from 3–5 and `query_words`. Literal mode: there is a `folded` with `Folds query folded`, and
   every text in which `folded` occurs satisfies the plan. Words mode: for the characters
   `chars` of the query (`Spells chars query`), there are folds, one per word of
   `words_from [] chars` (`FoldEach`, each word `Folds` to its fold), such that every text
   in which every fold occurs (`OccursAll`) satisfies the plan. The words are exactly
   `query_words`'s: `query_words` ensures `Spells chars query → map now result ≡ words_from [] chars`, where
   `words_from` splits at `is_break` (whitespace and control characters, which is
   `is_word_break`'s contract). Its loop over `char_indices` carries `WordsSoFar`: the
   words found so far, and the start of the word being read as a UTF-8 boundary.

7. `bare_word`: the word without the punctuation of a sentence is a piece of the word
   (`Occurs word result`), so a text that holds the word holds the result. Its loop
   carries the same, and each step (`without_one`) leaves a shorter text. That is all that
   is proved: which punctuation goes, and that `sentence_words` drops the empty ones, has no
   contract. `the_words_of_a_question_agree` compares `bare_word` and `sentence_words` with the twin's on 20,000 texts.

A false `ensures` planted next to `accepts_at`, `and`, `or`, `limited`, `literal_folded`,
`literal` and the literal and words clauses of `plan` fails, so those contracts are not
vacuous (the regex clause's plants are in "Regex mode" below). The differential test `folded_literals_and_words_agree` checks
the new pieces, on strings with non-ASCII, whitespace and control characters:
`literal_folded(fold_str(s))` equals `literal(s)` and the twin's, `fold_str` keeps the
number of characters and folds each one as `fold_char` does, `query_words` equals a
reference splitter and the twin's, and the literal and words plans equal the twin's and
accept (`accepts` and `accepts_folded`) a text with `s` inside it.

Two limits:

- **The fold beyond ASCII.** `Folds` pins a character beyond ASCII only by its place (the
  library's case tables have no contract there; see the library gaps), so the fold of
  one has no name in logic. For a query in ASCII, the `folded` in `literal`'s and `plan`'s
  contracts is the query's fold, and the contracts say exactly that every text containing
  it is selected. For a query beyond ASCII they say it for some fold that agrees with
  `fold_ascii` on ASCII and keeps the length. That this is the fold `fold_str` computes,
  which is what the index stores, is true of the code (`literal` calls `fold_str`), and
  `literal_folded(f)`'s own contract is about `f` itself, but `literal`'s and `plan`'s
  contracts cannot say it until `char::to_lowercase` and `char::to_uppercase` have full
  contracts in the library.
- **`accepts` on unfolded text** has no contract, because it folds first and the fold has
  no full spec; `accepts_folded` has one.

### Regex mode

`specs/Regex.antt` gives the regex syntax that `regex_query` reads a meaning of its own.
**Agreement with `exo_regex`'s parser (its `Hir`) is not claimed**: the spec is a reading
written for this crate, and nothing ties it to what the matcher in `exo_regex` runs.

- **The expressions.** `Rx` has `eps`, `lit d` (one folded character), `gap` (any text),
  `seq`, `alt` and `star`. `Matches r w` says that the bytes `w` (a run of the folded text) match `r`; for
  `star` there are pieces `ws` with `w ≡ joined ws`, each of which matches. A repeated
  item reads as itself, as `seq r (star r)` (at least once) or as `star r` (maybe absent).
- **The reading over-approximates the engine**: a class (`[...]`, `\d`, `\p{L}`, `.`)
  reads as `gap`, an assertion (`^`, `$`, `\b`, `\A`, …) as `eps`, a count `{n,m}` as
  "at least once" when `n ≥ 1` (and `m ≥ 1`) and as "maybe absent" otherwise, the lazy `?`
  changes nothing, and flags are ignored (literal characters are folded either way, as
  the index folds the text). This assumes the engine is not configured to ignore
  whitespace in the pattern (`RegexBuilder::ignore_whitespace`, `Config::ignore_whitespace`);
  exo_search does not set it, and an in-pattern `(?x)` is rejected by the reader. What is not proved is that each construct's meaning in the
  engine, on the folded text, is inside its reading here; the list above is that argument,
  made by hand. When matching ignores case (the search's own flag, or `(?i)`), beyond
  ASCII it also rests on `fold_char` giving every character the engine treats as equal
  (`ſ` and `s`, the Kelvin sign and `k`, …) one key, which its upper-then-lower mapping,
  with three pairs added by hand, is built for but which has no contract (see "The fold
  beyond ASCII" above).
- **The grammar.** `Reads cs r` (`AltFrom cs 0 (length cs) r`) is a grammar of the
  pattern's characters `cs`, as inductive families over positions (`Atom`, `CatFrom`,
  `AltFrom`, mutually, and `OpsFrom`, `Op`, `Class`, `Members`, `Escape`, `Braced`,
  `Opens`, `Flags`, `Name`), containing what the reader accepts (a little looser: a capture
  name may hold any character beyond ASCII, where the reader takes only alphanumeric
  ones, and groups may nest deeper than `MAX_DEPTH`; the reader gives `All` for both). The
  reader, and so the grammar, accepts some patterns the engine rejects, such as `(?)`,
  an empty name or `{3,1}`; the engine never matches those, so this costs nothing. A literal character `c` reads as
  `lit d` with `FoldChar c d`: `c < 128 → d ≡ fold_ascii c`. Beyond ASCII the fold is
  left open, as in literal mode, each occurrence on its own.
- **The claim.** `plan` ensures, in regex mode, for the characters `chars` of the query
  (`Spells chars query`): either the plan holds of every text (`All`, which is what the
  depth limit and patterns the reader rejects give), or there is a reading `r` with
  `Reads chars r` and `Implies r result`: every folded text in which some match of `r`
  occurs satisfies the plan. Like literal mode's `folded`, the reading is existential.
  On ASCII the reading is unique by the grammar's shape (each production is chosen by
  the next character; not proved), so for an ASCII pattern the claim is about its one
  reading. Beyond ASCII it is not unique: each literal character's `d` is open, so the
  claim would also hold of a plan built from other numbers of the same count (for
  `ééé`, a reading `lits eps [x, y, z]` and the plan `Tri "xyz"`; `d` need not even be
  a character). Closing that needs
  `fold_char` beyond ASCII in logic, which waits on the library's case tables.
- **How it is proved.** Each step of the reader has a contract in the grammar's terms:
  `alternation` and `concat` give an `AltFrom`/`CatFrom` from where they start to where
  they stop (at `)`, the end, or `|`) and `Implies` of their query; `repetition` gives the
  `OpsFrom` it read; `group`, `class` and `escape` give an `Atom`, `Class` or `Escape`
  from the opening character. For that, `peek`, `bump`, `eat` and `number` state what
  they read (`get_elem?` at the position, `is_at`, `past`, and `digits::number`), and
  `Folds` (`specs/Text.antt`) now also says that `chars` are characters (`AreScalars`),
  so that a run of literal characters is the same characters before and after
  `encode_all`. `concat`'s loop carries `CatSoFar`: the expression read so far as `lits`
  of the run being collected, and that every text with a match has every part.
  `regex_query`'s loop over the pattern's characters keeps `encode_all chars ++ rest ≡
  pattern`. The answers are in `proofs/Regex.antt`.

A false `ensures` planted in `plan`'s regex clause (regex mode returning
`TrigramQuery::literal` of the pattern) fails, and so does reading `*` and `?` as "at
least once". The model test `regex_plans_accept_every_text_that_contains_a_match` builds
random patterns from the reader's syntax (classes, including `[^..]`, a leading `]` and
escaped members; escapes, assertions and properties; groups with names and flags, empty
groups, settings such as `(?i)`; counts, including `{0}` and stacked and lazy operators;
empty branches; non-ASCII) together with a text that matches them, changes the case of its
characters at random, puts it between other text, and checks that the plan accepts it
(3,000 patterns; more than 1,000 of the plans are not `All`). A few fixed cases check `ſ`
and the Kelvin sign under `(?i)`. The same test also runs the regex engine (the
Rust-dialect `exo_regex`, a test dependency, configured as exo_search configures it: case
insensitive, `^` and `$` at line ends), which checks the plan against the engine end to
end, and so the reading only indirectly: on the built text (the engine matches it for
more than 95% of the patterns it compiles; the rest have assertions that do not hold
where they fall), and on
texts not built from the reading (the built text with a character dropped or added, and
random texts). Wherever the engine finds a match, the plan must accept; it does for
several thousand such matches, some hundreds of them under plans that are not `All`.

### Batches: what a batch run holds

`specs/Batch.antt` holds the model, `proofs/Batch.antt` the proofs. A builder's maps are
read through the `BTreeMap` model of the library (a map is its list of entries):
`at_id state d` is what `state` has for `d`, `posted_at posted k` the list posted under
`k` (empty if none).

- **`Sound state posted`**: the keys of both maps ascend, and only present documents
  are posted. Each contract below that changes the maps assumes it of the maps it starts
  from and gives it back; `data` and `encode` assume it; `unpost` needs and keeps only
  ascending keys.
- **`RunBuilder::unpost`** (`model`): a document is posted under a key afterwards
  exactly when it was before and is not `id`; the state and kind stay.
- **`RunBuilder::put`, `remove`** (`model`): `id` is present (removed) and posted under
  no key; every other document keeps its state and its keys (`Others`).
- **`RunBuilder::post`** (`model`): `id` is present and posted under `key` on top of the
  keys it had; every other document keeps its state and keys. Keys are compared with
  `list_cmp nat_cmp` (the order of `Vec<u8>`); `list_equal` turns a tie into `≡`.
- **`RunBuilder::new`, `Batch::new`**: sound, and nothing is said of any document.
  `Batch::default` calls `Batch::new`, but an impl of a trait method takes its contract
  from the trait, so it has none of its own: the chain starts from `Batch::new`.
- **`RunBuilder::data`, `Batch::data`** (`model`, `DataOf`): the run lists exactly the
  present documents in `ids`, exactly the removed ones in `removed`, and under each key,
  as a reader finds it (`skt.posted_of`), exactly the documents posted under it. (The
  code keeps the non-empty lists, sorted and deduplicated, in key order; `encode`'s
  `Valid` states that.) `posted_lookup` shows that `posted_of` on ascending keys is the map's look-up
  (`bytes_lt_cmp`: `bytes_lt` is `list_cmp nat_cmp`'s `Less`).
- **`RunBuilder::encode`, `Batch::encode`** (`model`): the bytes are `run_bytes` of a run
  that is `Valid`, `Fits` and `DataOf` the maps, so `parse_run`, `Run::open` and the
  stack read it back.
- **`text_keys`** (`windows`): for text that is the UTF-8 of the scalars `cs`, there are
  characters `f` that fold `cs` (`FoldsChars`), and the keys returned are exactly the
  window keys of `f` (`tri_list f`), as a set.
- **`Batch::add`** (`model`): an error changes nothing; on sound maps success is `Added`: `doc` is
  present, every other document keeps its state and keys, and `doc` is posted under
  exactly `chars_keys f` (the keys `candidates`' `complete` asks for). The fold past
  ASCII is not specified (see the library gaps), so `f` is only known to fold `cs`.
- **`Batch::remove`** (`model`): `Removed`, as for `RunBuilder::remove`.

On top of these, the model without maps: `BuilderOf state posted says keyed` says that
the maps hold `says : ℕ → Option Bool` (nothing, present, removed) and
`keyed : ℕ → List ℕ → Type` (the keys a present document is filed under).
`new_model` (nothing), `adds` (`said says d present`, and `d` keyed exactly by
`chars_keys f`: `keyed_as`), `removes` (`said says d gone`, `cleared`) and `model_data`
(the run lists what the model says) step it. `model_covered` is the composition with the
byte level: a document that run `j` of `datas` (a batch's run) holds present under each
of `keys`, and that no newer run names (`skt.LastSaid`), is `skt.Covered d keys datas`.
With `keys = chars_keys f` for the `f` of `adds`, `TrigramIndex::candidates`' `complete`
then makes it a candidate of every query that holds on `encode_all f`, its folded text
(past ASCII the fold is not specified, so for such text `f` is only known to exist;
`Added` gives the characters `cs` of the content, and `f` with `FoldsChars cs f` and
`AreScalars f`, which `complete` asks for).
Steps on other documents keep what the model says of `d` (`said_other`,
`keyed_as_keeps`, `cleared_keeps`).

The end-to-end statement is not one lemma: the reader composes, per batch, `Batch::new`
with `new_model`, each `add` or `remove` with `adds` or `removes`, and `Batch::encode`'s
`model` (the bytes are `run_bytes` of a `Valid`, `Fits` run with the batch's kind,
`DataOf` the maps); then `mem_stack`'s or `from_files`' contract (files that are
`run_bytes` of `datas`, each at most `2^30` bytes, give a stack that stands for `datas`,
`skt.StackOf`), `model_covered`, and `candidates`' `complete`. The size bound is not
given by `encode`.

`remove` writing `true` into `state` was planted and failed the build (`false` against
`true` in `remove`'s answer).

The test `builders_and_batches_match_the_model` checks the model: random `put`, `post`
and `remove` on a `RunBuilder`, and `add` and `remove` on a `Batch`, against sets of
what the batch says and the keys of each document (the windows of `fold_str`), then
files of up to four batches, where each document whose last word is an `add` must be
live and found under each key of its text, and each whose last word is a `remove` must
be neither; a failed `add` (bytes that are not UTF-8) leaves `data` as it was.

### `fold`, `keys`, `verify`

- `fold_char`: for `c < 128`, the result is `fold_ascii c` (ASCII lower case) and is
  below 128 again.
- `tri_key`: the result is `a * 2^42 + b * 2^21 + c`. `key_chars`: for three scalar
  values, `key_chars (tri_key a b c)` is `Some [a, b, c]`.
- `count_lines`: the result is `count_lines bytes` in the spec: the newlines, plus one
  when the text does not end with a newline.
- `split_lines`, `lines_at`, `term_bit`, `saturating_u32`: `#[total]`.

No contract was weakened to close a goal and no answer uses `proved = False`. Several
loop invariants are `⊤`: the entry and key loops of `merge_runs`, and `match_by_line`'s
last loop (`loop-n`, the scan of `term_lines`). Those loops need nothing beyond what their
own bounds give for totality, so the invariants say nothing about the data the loops walk.

The answers for `parse_run` in `proofs/Lib.antt` repeat one chain of steps (the header,
the layout, each section) in each of its twenty goals, because every goal sees a
different record of facts. They are long but uniform. Splitting `parse_run` into
helpers with their own contracts would shorten them.

## Open goals

These are properties the build does not check yet. The tests run each of these paths
(66 ported from the twin, 23 differential against it or a spec model), but a test
only samples inputs.

- **The planner in regex mode against `exo_regex`, and `needs_query`**: regex mode is
  proved against the reading in `specs/Regex.antt` (see "Regex mode" above), not against
  `exo_regex`'s `Hir`; that the reading's language contains the engine's is not claimed,
  and beyond ASCII the reading's literal folds are open (see "The claim" there). `needs_query` has no
  soundness contract: a semantics of `Needs` (what a matcher knows every match contains)
  is only meaningful against a matcher's semantics. `and`, `or`, `literal` and `limited`,
  which it is built from, are proved, so what is left is the step from `Needs` to those calls.
  The tests that check them are `regex_plans_accept_every_text_that_contains_a_match`, `a_planned_requirement_accepts_a_text_built_to_match`
  (texts from a small generator) and `noise_is_read_without_panic` (plans of random
  patterns are well formed and within the term limit). The differential tests
  `queries_and_plans_agree`, `combined_queries_and_needs_agree` and `plain_ports_agree`
  compare `regex_query` and `needs_query` with the twin.
- **`accepts` on unfolded text**: see the limits of the planner above.
- **`index`**: `candidates` is complete for a document that the stack's lookups find
  (`skt.Covered`), and a stack of batch runs covers each document whose last word is an
  `add` (see "Batches" above). The chain from a batch's steps and `Batch::encode`'s bytes
  to a candidate is composed by hand from several contracts and lemmas (listed there),
  not stated as one lemma, and needs the files to be at most `2^30` bytes. Not proved yet: that a merge keeps the latest posting,
  and that `Batch::encode` never fails (it returns `Err` only if the run breaks a rule,
  which the batch's maps should never give; the contract covers the `Ok` case). Nothing
  is proved of an index read from files (`FileSource`'s `holds` is `⊥`).
- **`rank`**: the order is total and stable. Paging is proved (`paging::page`); the
  scores have no functional contract (they are floating point, now free of NaN
  preconditions).
- **`store`**: `RunDir`'s rename protocol, and anything about `FileSource` (its
  `holds` is `⊥`). The section limit is proved where it is checked (`read_section`'s
  `refused`: a length past the limit is an error and the source is not touched); that
  every section is read through `read_section` is by reading the code (the header's
  112 bytes are read directly). `Run::read_all` and `Stack::merged` have no functional
  contract. `first ≤ next` in `RunDir` is kept by the code but not stated as a type invariant.
  The mode of the files `RunDir` writes (0600 however open the umask, as the twin's:
  `docs/CONTRACT.md`, section 1) is tested in `a_directory_of_runs`, not proved.
- **The run round trip needs `Fits`**: `parse_run`'s `round_trip` asks that the numbers
  of the run fit their types. `encode_run`'s `encodes` gives that, so the composition is
  closed, but a `RunData` built in a spec with ids past `2^64` is outside it.
- **`merge_runs`'s meaning**: later runs win per key and tombstones remove postings.
- **`verify`'s functions as a whole**: `terms_matching`, `match_by_line` and `verify`
  are generic over the matcher traits. Their loops have invariants, but there is no
  functional contract yet.
- **The fold beyond ASCII**: see the first library gap below.

## Rattle library gaps

- `char::to_lowercase` and `char::to_uppercase` (`library/core/src/char/unicode.rt`)
  promise only their ASCII case: `self < 0x80 → result ≡ [ to_ascii_lowercase self ]`,
  and `to_ascii_uppercase` for the other. Nothing is said about the rest of Unicode, so `fold_char`'s contract stops at ASCII too. Found by
  reading every `ensures` on `char` case functions in `library/core/src/char/`.
- The twin writes `f64::total_cmp` out by hand, because the library once lacked it. The
  library now has it with a contract (`library/core/src/num/float_values.rt`), so
  `rank::total_cmp` calls it. The differential test `total_orders_agree` compares it
  with the twin's hand-written order on signed zeros, NaNs of both signs, infinities,
  subnormals and 20,000 random bit patterns. The ported test
  `the_total_order_is_the_standard_one` compares it with the bit-level definition.
- `little_endian (length bytes) (of_little_endian bytes) ≡ bytes` for a list of bytes is
  proved twice in the library (`split_again` in `library/core/proofs/Values/Bits.antt`,
  `back` in `library/core/proofs/Numbers/Integers/Moving.antt`), but neither is `pub`,
  so a crate cannot cite it. `proofs/Current.antt` proves it again (`le-back`) for
  `parse_current`'s `canonical` clause.
- `Vec`'s and slices' `PartialEq`, `PartialOrd` and `Ord` are total only when the
  element's comparison is total on every pair of values (their `total_if`), while
  `Clone` and `Drop` ask it only of the elements held (`specs.vec.All`). For a type that
  holds a `Vec` of itself, such as `TrigramQuery`, the derived comparison would need its
  own totality on every pair before it is proved, so it cannot be proved total. The
  crate writes `TrigramQuery`'s comparisons out instead (see "Totality of the builders"
  above), and has to prove their laws itself (`specs/Order.antt`, about 260 lines,
  mostly generated cases). An element-wise `total_if` for `Vec`'s comparisons, as
  `Clone` has, would let the derives be used again.
- The derived `PartialEq`, `Eq` and `Ord` of a type give laws (an equivalence, a total
  order) but no lemma that their equality is `≡` when the fields' equalities are
  (`library/core/specs/Derive.antt` gives `IsPartialEquivalence`). The planner needs it
  for `TrigramQuery`, whose comparisons are now written out, so `specs/Order.antt`
  proves it for their model (`same_query`). A general lemma in the library would serve a
  derived `Ord`.
- The helpers that `from_chains` users need (`then_chains`, `then_reversed`,
  `less_first`, …, in the library's `Cmp` lemmas) are private, so `specs/Order.antt`
  copies them.
- A type-level `#[total]` covers the standard derives but not `Debug`'s, and a derived
  `Hash` gets no generated proof; both are written out for `TrigramQuery`. The library's
  `Vec` `Debug` and `Hash`, and `DebugTuple::field`, are total only when the element's
  impl is total on every value (as for the comparisons above), so the written-out impls
  recurse into the parts directly and write the derive's `{:?}` and `{:#?}` text by hand.
  An element-wise `total_if` would let them use `debug_tuple` and `Vec`'s `hash`.
- No other gap was hit. The `bytes_lt` helper in `run` compares byte strings by hand,
  so its loop invariant is local to this crate.

## Sizes

| Part | Lines (`wc -l`) |
|---|---|
| Code (`src/*.rt` but the tests), all plain Rattle | 4,916 |
| Tests (`*_tests.rt`, `differential.rt`) | 4,445 |
| Specs (`specs/*.antt`) | 2,049 (of which 278 are `specs/Regex.antt`, the regex reading, 250 `specs/Order.antt`, `TrigramQuery`'s order, 579 `specs/Index.antt`, the completeness lemmas, 257 `specs/Stack.antt`, the model of a stack of runs, and 106 `specs/Batch.antt`, the batch model) |
| Proofs (`proofs/*.antt`) | 8,648 (of which about 1,400 are the `parse_run` answers, 819 the planner's, in `proofs/Plan.antt`, 164 the index's, in `proofs/Index.antt`, 1,362 the byte level's, in `proofs/Store.antt`, 1,018 the batch model's, in `proofs/Batch.antt`, 224 `text_keys`'s, in `proofs/Keys.antt`, and 994 the regex reader's, in `proofs/Regex.antt`) |

A full proved build of `exo_text_rt` and `exo_search_rt` took 3 min 18 s after the last
change to the batch model, and the tests of `exo_text` and `exo_search`
(`--nocache_test_results`) under a minute, with dependencies in the disk cache, on the
build machine.

## Checking

From `rattle/`:

```
bazel run //rattle/crates/exo_text:exo_text_rt.dev        # quick recheck of what changed
bazel test //rattle/crates/exo_text/...                   # full proved build and all tests
```
