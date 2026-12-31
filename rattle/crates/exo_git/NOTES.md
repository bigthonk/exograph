# exo_git_rt

The native Rattle rewrite of the git object model of `//crates/exo_git` (issue #10):
object ids and abbreviations, loose object headers, commits, tags, signatures, trees, ref
files, `packed-refs` and ref names, the pack index and the pack parsers, the object
database that reads loose objects and packs, repository discovery, refs on disk and
revisions, and the walks over trees and commits, written in plain Rattle (`.rt`) with
contracts, AnTT specs and proofs. Its crate and Bazel target are
`exo_git_rt`, so that its differential tests can link the Rust twin beside it. It depends
on `exo_hash_rt` (SHA-1) and `exo_inflate_rt` (zlib).

## Scope

The twin's `NOTES.md` ("Where to split") names the pure layers that hold everything worth
proving and no IO. This crate ports the ids, the objects and refs (the twin's `error.rs`,
`id.rs`, `loose.rs`, `object.rs`, `refs.rs`), the sorted view of a tree that its diffs walk
(`by_name` in `walk.rs`), the two steps of reading a loose object that call the sibling
crates (`hash_object`, and the inflation in `Odb::read_loose`), the pack index and pack
parsers (`index.rs`, `pack.rs`), the object database (`io.rs`, `odb.rs`), and repository
discovery, refs on disk and revisions (`repo.rs`, `refstore.rs`, `rev.rs`), the stamp
of a file (`stamp.rs`), and the
walks (`walk.rs`, apart from `by_name`, which was already here).

This is the sixth pull request of the stream. Every module of the twin is in this
crate. This change calls `exo_hash_rt` and `exo_inflate_rt` in place of the
Rust-dialect twins.

## What is proved

`bazel build //rattle/crates/exo_git:exo_git_rt` proves all of the following. No goal is left
open, no contract was weakened to close one, and nothing uses `proved = False`, `unproved`
or an axiom.

- **Totality of every parser.** The crate is `#![total]`: no function panics, every loop
  ends (each `while` has a measure in `proofs/Invariants.antt`), and plain Rattle makes
  every `+`, `-`, `*`, cast, index and slice a proof obligation, so nothing overflows and
  **nothing reads out of bounds on any input**: `parse_loose_header`, `parse_loose`,
  `parse_commit`, `parse_tag`, `parse_signature` (with its `i64` time and `i32` zone),
  `parse_tree`, `parse_ref_file`, `parse_packed_refs`, `Oid::from_hex_bytes`,
  `Oid::from_bytes`, `Prefix::from_hex`, `Prefix::cmp_id`, `Prefix::matches`, `to_hex`,
  `loose_path`, `is_safe_ref_name`, `ref_candidates`, `by_name`, `compare_names`,
  `parse_pack_header`, `parse_entry_header`, `delta_sizes`, `apply_delta`, `Index::parse`
  and every `Index` accessor.
- **Bounded output.** Each parser's `bounded` clause ties what it returns to the size of its
  input:
  - `parse_loose_header`: the header is 1 to 32 bytes long and within the input.
  - `parse_loose`: the content is exactly the input after the header, `drop h data`, so it
    is shorter than the input by 1 to 32 bytes.
  - `parse_tree`: `entries * 23 ≤ input length` (a mode digit, a space, a NUL and at least
    20 bytes of id per entry), so a tree of `n` bytes allocates at most `n / 23` entries.
  - `parse_headers`, under `parse_commit` and `parse_tag`: at most one header per byte,
    no header whose name and value together are longer than the input
    (`specs.FieldsWithin`), and a message no longer than the input. A continuation line
    adds to the header being read, which is kept aside until the next header shows that
    no more follow, so the list of headers only grows by `push`.
  - `parse_commit`: parents and other headers together are at most the input length; the
    author, committer, encoding, message and every other header are no longer than it.
  - `parse_tag`: the name, the tagger and the message are no longer than the input.
  - `parse_signature`: the name and the email together are no longer than the header.
  - `parse_ref_file`: a symbolic ref's name is no longer than the file.
  - `parse_packed_refs`: at most one ref per byte.
  - `Oid::as_bytes`: 20 to 32 bytes; `HashKind::byte_len` and `hex_len` are in range.
  - `parse_pack_header`: `Ok` only when the input is at least 12 bytes.
  - `parse_entry_header` and `delta_sizes`: the header length is in `(0, input length]`.
  - `apply_delta`: on `Ok(out)`, `out` is at most `max_result` bytes.
  - `Index::parse`: `count < 2^32`, `wide ≤ count`, `hl` is 20 or 32, and
    `1032 + count * (hl + 8) + 2 * hl + wide * 8 ≤` the file length. `oid_at` and
    `crc_at` are `Some` for every `i < count`; `id_bytes` returns a slice of length `hl`.
  - `sorted_offsets`: on `Ok`, the list has `count` offsets, each in `[12, data_end)`,
    and each strictly above the one before it.
  - `read_file`: on `Ok(Some(bytes))`, `bytes` is at most `max` bytes.
  - `read_range`: on `Ok(bytes)`, `bytes` has exactly the length asked for.
- **Tree entries stay sorted and unique.** `by_name` (the twin's private `walk.rs` helper:
  sound names only, sorted by name, one entry per name, the last one stored winning) has
  two clauses:
  - `sorted`: `specs.Rising result`, each name strictly before the next in the order of
    `specs.name_cmp`;
  - `unique`: for any `i < j`, entry `i`'s name comes strictly before entry `j`'s and the two
    names differ.

  `compare_names` is proved equal to `specs.name_cmp`, the order of bytes with a prefix
  first (the order of the twin's `Vec<u8>::cmp`). `proofs/Names.antt` proves that the order
  is transitive, that equal means equal (`name_cmp-eq`), that it flips (`name_cmp-flip`),
  and that `Rising` survives putting an entry in place of one with the same name
  (`rising-set`) or between the names below and above it (`rising-insert`), and that it
  holds pair by pair (`rising-pairwise`), which is the `unique` clause.
- **Ref name validation is the twin's rule.** `is_safe_ref_name` is proved equal to
  `specs.safe_ref_name`, which states the twin's rule as a function on the bytes: 1 to 4096
  bytes; no control byte, DEL, space or `~^:?*[\`; no `//` or `/.` (nor at the start); no
  `..`; no `@{`; no final `/` or `.`; and no part ending in `.lock` (`specs.has_lock`). Each
  piece has its own proved function (`byte_ok`, `bytes_ok`, `lock_here`, `has_lock`). The
  clause `stays_inside` adds what a safe name rules out, `specs.PartsOk 47 name`: after a
  `/`, and at the start, comes neither `/` nor `.`, and the name does not end in `/`. So a
  safe name is relative and has no part that is empty, `.` or `..`, and joined to the git
  directory it stays under it (the twin's `NOTES.md`, property 7). `ref_candidates` is
  empty exactly when the name is not safe.
- **Ids, kinds and loose headers have functional contracts** (`specs/Objects.antt`), stated
  against git's formats rather than the code:
  - `specs.IdOf raw o`: `o` is the id of the raw bytes `raw`, which means its hash has that length
    (`id_len`, 20 or 32) and it holds `raw` padded with zeros to 32 bytes. `Oid::from_bytes`
    is `exact` (`Some o` only for such an `o`) and `complete` (every such `o` is returned).
    `as_bytes` returns `specs.id_bytes o`, the first `id_len` bytes.
  - `specs.hex_of`: two lowercase digits per byte, high nibble first, as git writes ids.
    `Oid::from_hex_bytes` is `exact` (`Some o` gives `specs.HexId hex o`: the text is the
    `hex_of` of bytes that `o` is the id of) and `complete` (the `hex_of` of the bytes of an
    id reads back as that id). With `as_bytes` this is the round trip from bytes to hex
    and back.
  - `Kind::name` returns `specs.kind_name k`; `Kind::from_name` is `named` and `complete`
    against it.
  - `specs.HeaderIs bytes k n`: `bytes` is `<kind name> <digits>\0` with digits that are
    `specs.IsSize n`, meaning core's `IsNumeral` with no leading zero. `parse_decimal` is
    `exact` and `complete` for `IsSize` below 2^64. `parse_loose_header` is `exact` (the
    first `r.2` bytes are a header of kind `r.0` and size `r.1`) and `complete` (a header of
    a size below 2^64 that fits in 32 bytes, followed by anything, reads as that kind, size
    and length). `parse_loose` is `exact` (the bytes before the content are a header whose
    size is the content's length) and `complete`.
  - Round trip: `specs.header_of k n` is the header git writes, with core's `of_natural`
    for the size. The spec lemma `header_of-reads` proves that it is a `HeaderIs` of
    `k` and `n` and at most 32 bytes long when `n < 2^64`, so with `complete` it reads
    back.
  - `cut(data, b)` splits at the first `b` (`found`), or says that there is none
    (`missing`). `proofs/Bytes.antt` proves that the split is unique (`cut-at`).
  The hand proofs are in `proofs/Ids.antt` and `proofs/Loose.antt`. The loops of
  `unhex` and `size_digits` walk the bytes with `split_first`. Their hand-written
  invariants in `proofs/Invariants.antt` say that a recursive model
  (`specs.unhex_onto`, `specs.size_from`) gives the same answer on what is left; the
  default tactic proves their goals.
- **`hash_object` and `inflate_loose` are total.** They call `exo_hash_rt::Sha1` and
  `exo_inflate_rt::decompress_to_vec`, both total, so the two functions are no longer
  `#[unconfined]` or `#[partial]`.

## Open goals

- **Equality with the twin is tested, not proved, for everything but ref names, ids and
  loose headers.** The contracts of the commit, tag, signature and tree parsers give
  totality and the bounds above. They are not yet functional specs of each field; a spec
  of commit headers, signatures and trees as functions on lists would be the next step,
  as `exo_der_rt` did for DER. The differential tests compare every field and
  every error text with the twin (for `inflate_loose`, with `exo_inflate_rt` and this crate's
  two pinned texts; see "Deliberate differences").
- **`apply_delta` writes exactly the declared size, and each copy lies in the base.** The
  contract proves `out.len() ≤ max_result`. That `out.len()` equals the size the delta
  declares, that every copy lay inside `base`, and that `out` is the concatenation the
  instructions denote, are tested against the twin, not proved. A spec of the delta
  header would be needed to name the declared size in the contract: an `ensures` clause
  cannot call `delta_sizes`.
- **`Index::find` and `find_prefix`.** The contracts do not yet say that `find(id) =
  Some(i)` implies `oid_at(i) = id`, that a sorted table makes `find` succeed exactly for
  the ids in it, or that `find_prefix` adds only matching ids and never more than `max`.
  The differential tests compare both with the twin, including absent ids, the other
  hash kind, a prefix longer than a SHA-1 id, and the `max` cutoff. A prefix longer
  than a SHA-256 id cannot be built: `Prefix::from_hex` stops at 64 digits.
- **`sorted_offsets` returns the index's own offsets.** The contract proves the result
  has `count` offsets, each in `[12, data_end)`, strictly ascending. It does not yet say
  that those values are `offset_at(0..count)` sorted. The differential tests compare the
  list with the twin.
- **`by_name` keeps the last entry of each name and drops nothing else.** The contract says
  the result is sorted and unique, not that it is a permutation of the sound input entries
  with the last of each name kept. The differential tests compare it with the twin's
  algorithm on every tree they parse.
- **`to_hex` and abbreviations.** `Oid::from_hex_bytes(hex_of(bytes))` is proved to
  give back the id. That `to_hex` writes `hex_of(as_bytes)`, and what `Prefix` and
  `Prefix::matches` mean against the hex digits, are tested, not proved.
- **The tests are proved safe only.** `src/tests.rt`, `src/differential.rt` and
  `src/fixtures.rt` are in the Rust dialect (`#![dialect(Rust)]`), `#[partial]` and
  `#[unconfined]`: their arithmetic checks at run time, and `assert_eq!` prints its values.
- **The object database is proved memory safe, not equal to the twin.** `io.rt` and
  `odb.rt` call the operating system, so those functions are `#[unconfined]` and
  `#[partial]`. The loops that stay total (`normalize`, `alternates_lines`, the scans,
  `sort_oids`, the delta-base cache) have invariants and measures. `header_at` adds one
  to the delta depth with `checked_add`, then refuses a chain deeper than
  `max_delta_depth`, as the twin does after `depth += 1`. `PackFile` and `Odb` are `#[partial]` because they
  hold a `File`, whose drop is not total. The differential tests compare `open`, `read`,
  `read_verified`, `header`, `contains`, `find_prefix` and `refresh` with the twin on a
  pack git wrote, a loose object, a corrupt loose file, a tight size limit, a broken
  index, an alternate, and a pack that appears after `open`.
- **The repository, its refs and its revisions are proved memory safe, not equal to
  the twin.** `repo.rt`, `refstore.rt` and `rev.rt` read the disk, so those functions
  are `#[unconfined]` and `#[partial]`. `Repo` is `#[partial]` because it holds an
  `Odb`. `is_hex`, `leading_number` and `lower_hex` stay total, with invariants and
  measures. `peel_tags` and `ref_target` add the depth with `checked_add`, then refuse
  a chain past the limit. The differential tests compare opening a bare repository and
  a working tree, the typed reads, peeling, refs, `rev_parse` and `resolve_rev`, and
  the refusals of a missing path, a `.git` file, SHA-256, reftable and `commondir`.
  They also compare `packed-refs`: a loose ref hides the packed one of the same name, a
  packed-only ref and a peeled line are read, a rewrite refreshes the cache, also
  one that keeps the file's length and time, and a damaged file is an error. The revisions include an uppercase id, `git describe`
  output, `~0`, `^0`, a missing parent, both peel suffixes, an overflowed step count,
  a detached `HEAD`, an unborn branch, a symbolic chain, and the depth and step limits.
- **The walks are proved memory safe, not equal to the twin.** `list_tree`, `diff_trees`,
  `first_parent_chain`, `ancestry` and `is_ancestor` read objects through `Repo`, so they
  are `#[unconfined]` and `#[partial]`. Their loops have invariants and no measures,
  because a partial loop does not take one. The sorts, the path split and the flag lists
  are total, with measures. The differential test compares the walks on the pack git
  wrote: the two files, the path lookup, the changes of both commits, the first-parent
  chain, the ancestry with and without a hidden commit, and the ancestor check,
  including a limit of zero.

## Deliberate differences from the twin

Except for the OFS_DELTA overflow below, these give the same results on the same inputs; the differential tests check it.

- **`Error`** has the twin's seven cases, each holding a `String`, because the object
  database puts a path or an id into the text and the differential tests compare the
  texts. `Error::corrupt` builds a `Corrupt` from a fixed message. Pack and index texts
  match the twin. `inflate_loose` uses two pinned texts of its own, named below.
- **`by_name` puts each entry in place**, scanning back from the end, instead of a stable
  sort and a pass that keeps the last of each name. The result is the same: each name once,
  the last one stored, in the order of bytes. Entries that come in order (git's order
  differs from it only around directories) cost one comparison each; entries in reverse
  order cost quadratic time, where the twin's sort is `n log n`. The callers bound a tree's
  entries (`max_tree_entries`), and the proof needs only the neighbours of each insertion.
- **`parse_loose_header`** looks for the first NUL in the first 32 bytes and then the first
  space before it, both with `cut`; the twin scans for both in one loop and stops at the
  NUL. Same result. `parse_decimal` reads the digits with `split_first` (`size_digits`).
- **`Oid::from_hex_bytes`** checks for 40 or 64 digits, as the twin does, then reads
  pairs of digits into a `Vec` (`unhex`) and calls `from_bytes`, which picks the hash by
  length. The twin writes into the array. The results are the same: `None` unless there
  are 40 or 64 lowercase digits. `from_bytes` copies with `copy_from_slice` in place of a loop.
- **`parse_tree`** reads a mode with the twin's `(mode << 3) | digit` in a helper
  (`parse_mode`), and checks the room for the id by subtraction where the twin uses
  `saturating_add` and `get`.
- **`parse_zone`** reads four digits into a `u32` and casts once; the twin multiplies
  `i32`s by the sign. **`Prefix::from_hex`** packs pairs of digits and then an odd last
  digit; the twin ORs each digit into place. Same values.
- **`inflate_loose`** is new as a function: the twin does the same steps inside the private
  `Odb::read_loose`, after reading the file, with `max_object_bytes + 64` as the limit. Its
  error texts name no path, since it is given no file: `TooLarge("loose object: more than
  the limit")` when the stream inflates past the limit and `Corrupt("loose object: not a
  zlib stream")` when it is not zlib; after that, `parse_loose`'s texts, which are the
  twin's. The twin's own texts for those two steps start with the object's path, so the
  tests compare the zlib step to `exo_inflate_rt::decompress_to_vec` and check these two texts
  exactly, and compare the header step to the twin's `parse_loose`, text and all.
- **Pack parsers** use `checked_add` where the twin uses `+` or `saturating_add`, and
  build the `TooLarge` and `Unsupported` texts with `push_str` rather than `format!`.
  `Index` stores the file in a field named `bytes`, because `data` is reserved in AnTT.
  `sorted_offsets` rejects a previous offset that is not strictly below the next one;
  after `sort_unstable` that is the twin's check for two objects at one offset.
  `find_prefix` uses a local scan in place of `Vec::contains`.
- **The object database** follows the twin's steps. `normalize` and `alternates_lines`
  scan with an index below the length and finish the last part after the loop, so no
  index sits on the length. `sort_oids` is an insertion sort, because `Oid` has no `Ord`.
  A loose prefix is split on the hex bytes, then read back as text, because a `&str`
  slice also has to land on a character boundary. `in_file` is `#[partial]`: formatting
  a path is not proved not to panic.
- **The repository** follows the twin's steps. `Error` implements `Display` with the
  twin's prefixes, because `resolve_ref` puts the inner error into its text. A full id
  is lowercased byte by byte. Ref names are sorted with `sort_unstable`; the names are
  unique after `dedup`, so the order matches the twin's `sort`. `list_refs` walks the
  directory with `ReadDir::next`.
- **The walks** follow the twin's steps. `Oid` still has no `Ord` or `Hash`, so the file
  and change sorts are insertion sorts, the commit queue is a list that pops the newest
  time and then the larger id, and the walk's flags, parents and seen set are lists.
  The order of one repository's ids is the order of their bytes, then the hash kind.
  A directory's depth is added with `checked_add`. The skipped-entry counter and the
  tree budget use `saturating_add`, so a count at `u64::MAX` stops there; the twin's
  overflow checks would panic.
- **OFS_DELTA distance overflow.** The twin does `distance += 1`. In this workspace
  overflow checks are on, so an entry whose distance reaches `u64::MAX` and then
  continues panics there. Without those checks the twin would wrap. This crate uses
  `checked_add` and returns `Corrupt("pack entry: base distance does not fit 64 bits")`.
  The differential tests cannot run that input against the twin as this workspace builds
  it. A unit test checks the refusal. The twin's `pack.rs` is the place to fix the add.
- **Missing**: `Display` for `Oid` (the twin prints the hex; here use `to_hex`), and the
  derived `Hash`, `PartialOrd` and `Ord` of `Oid`, `HashKind` and `Kind`, and `Ord` of
  `TreeEntry`. The walks compare ids by their bytes instead. Nothing else in this crate
  needs those derives, and its users depend on the twin.

## Tests

`bazel test //rattle/crates/exo_git:exo_git_rt_test` runs 27 tests:

- `src/tests.rt` (17): the twin's unit tests of the ported layers
  (`rust/crates/exo_git/src/tests_pure.rs`: `ids_parse_print_and_order`,
  `abbreviations_compare_with_ids`, `loose_headers`, `a_loose_object_file_that_git_wrote`,
  `commits_parse`, `signatures_parse`, `tags_parse`, `trees_parse`, `ref_files_parse`,
  `packed_refs_parse`, `ref_names`, `a_pack_and_index_that_git_wrote`,
  `indexes_that_are_cut_or_lie`, `pack_and_entry_headers`, `deltas_apply`), case for case,
  minus the asserts on `Display` and `<` of ids; and two for `by_name` and
  `compare_names`, whose twins are private or absent. The loose object file git wrote,
  `packed-refs`, the pack and the index are copied from the twin's `git_bytes.rs` into
  `src/fixtures.rt`.
- `src/differential.rt` (10): the same inputs through this crate and through
  `//crates/exo_git` (`test_deps`), comparing every result, every field and every
  error's text:
  - ids and abbreviations: every string of one or two of 24 characters (hex digits of both
    cases, `g`, space), every cut of a 64-digit id, every listed digit changed to each of
    them, and 20,000 random strings at the lengths that matter; each abbreviation against
    ids that start with it, with one digit changed, and cut short (`matches`, `cmp_id`);
  - loose objects: every string of up to three of `b 0\01`, every cut of nine headers at
    the size limits, 40,000 mutated and random headers; `hash_object` and `loose_path` of
    300 bodies of each kind; `inflate_loose` of their zlib streams at three limits and
    damaged, and of every cut of the loose object file git wrote, against
    `exo_inflate_rt::decompress_to_vec` and the twin's `parse_loose`;
  - commits, tags and signatures: every cut of a commit (with `gpgsig`, repeated headers,
    `encoding`) and of a tag, and of a commit and a tag with SHA-256 ids, every byte of all
    four changed to seven bytes, every cut of ten signatures at the `i64` and zone limits,
    and 25,000 mutated and random inputs;
  - trees: every cut of a tree with odd names and repeated names, every byte changed to seven
    bytes and 5,000 mutations, for the tree with SHA-1 ids and with SHA-256 ids; 500 random
    trees with repeated names for each id length; each through `parse_tree` with both hash
    kinds and `by_name` (with and without submodules), against the twin's `parse_tree` and
    its `by_name` copied line for line (it is private);
  - refs: every cut of ten ref files and `packed-refs` (three with SHA-256 ids), every byte
    changed to seven bytes, and 10,000 mutations, through `parse_ref_file` and
    `parse_packed_refs`;
  - packs and indexes: the pack and index git wrote, every cut of the first 64 pack bytes,
    sampled cuts of the index, 4,000 mutated pack headers, entry headers taken from the
    pack and mutated, hand-built entry headers of each type, deltas with copy and insert
    instructions mutated against a matching base, 2,000 mutated indexes, a hand-built
    index whose offsets live in the 64-bit table, for SHA-1 and for SHA-256, a SHA-256
    ref-delta header, `Limits::DEFAULT` against the twin, the twin's hand-written
    header and delta cases, including successful copies, and `find`/`find_prefix`
    on absent ids, the other hash kind, a prefix longer than a SHA-1 id, the `max`
    cutoff, and an id that is already in the output;
  - ref names: every string of up to four of 14 characters (one of them two bytes long),
    every bad character (`^:?*[\~`, space, tab, NUL, 0x1f, DEL) alone, first, last and
    inside a path, every string of up to four of 11 pieces (`""`, `.lock`, `..`, `@{`,
    `refs/`, ...), the 4096 bound, and 20,000 random names, through `is_safe_ref_name` and
    `ref_candidates`;
  - the object database: the pack git wrote, a loose blob, a loose file that is not
    zlib, a size limit of 8 bytes, an index that is not an index, an alternate, and a
    pack written after `open`, each compared with the twin's `Odb`;
  - the repository: a bare repository and a working tree built from the pack git
    wrote, with `HEAD`, `refs/heads/main`, `refs/heads/alias` and `refs/tags/v1`,
    compared with the twin's `Repo` for the typed reads, peeling, refs, revisions,
    `packed-refs` (a loose ref hiding a packed one, a cache refresh, a refresh under
    the same length and time, a damaged file), when a stamp is settled,
    a detached `HEAD`, an unborn branch, a symbolic chain, the depth and step limits,
    and the refusals of a missing path, a `.git` file, SHA-256, reftable and
    `commondir`;
  - the walks: the files of both commits, a path with empty parts, a missing path, the
    changes of a commit and of two commits, an unchanged tree, the first-parent chain
    with a stop and a limit, the ancestry with a hidden commit and a limit, and
    `is_ancestor`, including a limit of zero.

Planted bugs were checked: a wrong replace test in `by_name` and a wrong `@{` rule in
`byte_ok` fail the proof, a false `PartsOk` fails `stays_inside`, and a sign dropped in
`parse_zone` and two candidates swapped in `ref_candidates` fail five tests. For the
bounds: `FieldsWithin (length data - 1)` in `parse_headers`, `name ≤ message` in
`parse_tag` and `name + 5 ≤ length data` in `parse_ref_file` each fail the proof (and
`name + 4`, which holds since `ref:` takes four bytes, passes).

## Proof layout

- `specs/Lib.antt`: `name_cmp`, `Rising`, the ref name rule (`bad_char`, `byte_ok`,
  `scan`, `end_or_slash`, `lock_here`, `has_lock`, `safe_ref_name`, `PartsOk`), and
  `FieldsWithin`.
- `proofs/Invariants.antt`: an invariant for each loop that needs one, and a measure for
  each `while`.
- `proofs/Fields.antt`: `fields-snoc` (a header within the bound, pushed after others
  within it), which the default tactic uses.
- `proofs/Names.antt`: the order of names and `Rising` (see above).
- `proofs/Refs.antt`: `scan-parts` and `safe-parts`, for `stays_inside`.
- `proofs/Lib.antt`: the default tactic, and the answers that it leaves:
  `insert_by_name`'s `returns` (replace or insert, by the two lemmas), `by_name`'s `unique`
  clause, `compare_names`'s `returns` (which name ran out first), `parse_entry_header`'s
  header bound, and `sorted_offsets`'s range and rising clauses, with the scan's
  preservation.

The default tactic proves everything else, including `is_safe_ref_name` against its spec,
from the loop invariants alone.

## Library gaps and surprises

- None blocked the port. Every std function used is in Rattle's library with a contract
  where one was needed: `Vec::insert` (`take k ++ x ∷ drop k`), `Vec::push`, indexing a
  `Vec` through `deref`/`deref_mut` (`has_elements` is list equality), `str::from_utf8`,
  `std::mem::replace`, `checked_mul`/`checked_add`/`checked_sub`, `u32::from_be_bytes`,
  and `sort_unstable` on a slice (`Vec::as_mut_slice`). Searched with
  `grep -RnE "fn (insert|push|extend_from_slice|replace|sort_unstable|from_be_bytes|as_mut_slice)\b" library/alloc/src library/core/src`
  and `grep -RnE -A8 "pub (const )?fn from_utf8\b" library/core/src`.
- `as` and `data` are reserved words in AnTT, so a spec cannot name a list `as`, and
  `Index` cannot name its bytes `data`.
- A loop keeps only what its invariant says, so the invariants repeat bounds the code
  checked before the loop (`limit ≤ 32`, `20 ≤ id_len`, `length bytes ≡ 32` for arrays).
  A `while a < x.len() && ...` loses what `len()` meant on the exit path; `compare_names`
  reads both lengths into locals first.
- The library's sorts have contracts (`IsSorted`, `Permutes`), but stating "sorted by name,
  last of each name kept" through a closure's `GoesBy` and `Vec<u8>`'s `Ord` would need the
  laws of that order in this crate's terms; an insertion whose proof needs only neighbours
  was shorter. `sorted_offsets` proves its order from the scan after the sort, not from
  `IsSorted`.
- An `ensures` clause cannot call a function of the crate, so `apply_delta` cannot name
  the size `delta_sizes` returns.
- A ghost clause cannot name `HashKind::Sha1`, so the `Index` invariant says `hl` is 20
  or 32 and does not also say that `hl` is `hash`'s length. `parse` sets both from the
  same `hash`, and the SHA-256 index tests read the tables at that length.

## Size

| | Lines |
|---|---|
| Code (`src/`, without tests) | 5,055 |
| Tests (`tests.rt`, `differential.rt`, `fixtures.rt`) | 3,239 |
| Specs (`specs/`) | 87 |
| Proofs (`proofs/`) | 971 |

The twin's ported files are 1,068 lines (`wc -l error.rs id.rs loose.rs object.rs
refs.rs`), 474 of `index.rs` and `pack.rs`, 849 of `io.rs` and `odb.rs`, 752 of
`repo.rs`, `refstore.rs` and `rev.rs`, and 595 of `walk.rs`. A proved build of this
crate takes about 25 seconds of Bazel time with the standard library's artifacts in the
shared cache, and the tests under a second.

### Where to split

The code is past the thousand lines that a crate here should aim for. It splits along the
twin's layers with no cycle: ids (`id.rs` with `error.rs`, about 310 lines, needed by
everything else), objects (`loose.rs`, `codec.rs`, `object.rs`, `order.rs`, about 700
lines, with `name_cmp`, `Rising` and `FieldsWithin` and their lemmas), refs (`refs.rs`,
about 300 lines, with the ref name rule and `proofs/Refs.antt`) and packs (`index.rs` and
`pack.rs`, about 650 lines). Each part's tests and differential checks are already
separate functions. It is one crate now because issue #10 asks for one `exo_git_rt`
target.

## Build

From `rattle/`: `bazel build //rattle/crates/exo_git:exo_git_rt` proves the crate,
`bazel test //rattle/crates/exo_git:exo_git_rt_test` runs the tests, and
`bazel run //rattle/crates/exo_git:exo_git_rt.dev` (and `exo_git_rt.tests.dev`) rechecks only
what changed.

## Public API

```rust
pub enum Error { Io(String), NotFound(String), Ambiguous(String), Corrupt(String), TooLarge(String), Limit(String), Unsupported(String) }
pub struct Limits;   // Limits::DEFAULT
pub enum HashKind { Sha1, Sha256 }   // byte_len, hex_len, name
pub enum Kind { Commit, Tree, Blob, Tag }   // name, from_name
pub struct Oid;      // from_bytes, from_sha1, from_hex, from_hex_bytes, kind, as_bytes, first_byte, to_hex
pub struct Prefix;   // from_hex (4..=64 digits), hex_len, first_byte, to_hex, cmp_id, matches
pub const SHA1_LEN, SHA256_LEN, MIN_PREFIX_HEX, MODE_TREE, MODE_SYMLINK, MODE_GITLINK;

pub fn parse_loose_header(&[u8]) -> Result<(Kind, u64, usize), Error>
pub fn parse_loose(&[u8]) -> Result<(Kind, &[u8]), Error>
pub fn loose_path(&Oid) -> (String, String)
pub fn hash_object(Kind, &[u8]) -> Oid                                 // exo_hash_rt
pub fn inflate_loose(&[u8], max_object_bytes: u64) -> Result<(Kind, Vec<u8>), Error>  // exo_inflate_rt
pub fn parse_commit(&[u8]) -> Result<Commit, Error>   // tree, parents, author, committer, encoding, extra, message
pub fn parse_signature(&[u8]) -> Option<Signature>     // name, email, time, tz_minutes
pub fn parse_tag(&[u8]) -> Result<Tag, Error>
pub fn parse_tree(&[u8], HashKind) -> Result<Vec<TreeEntry>, Error>    // name, mode, oid; is_tree, is_gitlink, is_symlink, has_sound_name
pub fn by_name(Vec<TreeEntry>, skip_gitlinks: bool) -> Vec<TreeEntry>
pub fn compare_names(&[u8], &[u8]) -> u8              // 0 less, 1 equal, 2 greater
pub fn parse_ref_file(&[u8]) -> Result<RefValue, Error>   // Direct(Oid) | Symbolic(String)
pub fn parse_packed_refs(&[u8]) -> Result<Vec<PackedRef>, Error>
pub fn is_safe_ref_name(&str) -> bool
pub fn ref_candidates(&str) -> Vec<String>
pub struct Index;    // parse, count, hash, oid_at, crc_at, offset_at, find, find_prefix, pack_checksum, sorted_offsets
pub fn parse_pack_header(&[u8]) -> Result<u32, Error>
pub fn parse_entry_header(&[u8], HashKind) -> Result<EntryHeader, Error>
pub fn delta_sizes(&[u8]) -> Result<DeltaSizes, Error>
pub fn apply_delta(&[u8], &[u8], max_result: u64) -> Result<Vec<u8>, Error>
pub struct Odb;      // open, hash, pack_count, refresh, contains, read, read_verified, header, find_prefix
pub struct Repo;     // open, open_with, git_dir, is_bare, hash_kind, limits, odb, refresh, read_object, read_object_verified, object_header, has_commit, commit, tree, tag, blob, blob_size, peel_tags, peel_to_commit, peel_to_tree, find_prefix, read_ref, ref_target, head, find_ref, resolve_ref, list_refs, rev_parse, resolve_rev, tree_entry_at, entry_at, list_tree, list_files, diff_trees, diff_commits, changes, first_parent_chain, ancestry, is_ancestor
pub enum Head { Branch { name: String, target: Option<Oid> }, Detached(Oid) }
pub struct FileEntry;   // path, mode, oid
pub struct TreeListing; // entries, skipped_malformed
pub enum ChangeStatus { Added, Modified, Deleted, TypeChanged }   // letter
pub struct Change;      // path, status, old, new, old_mode, new_mode
pub struct FirstParentChain; // commits, reached_stop, truncated
pub struct CommitWalk; // commits, truncated
```
