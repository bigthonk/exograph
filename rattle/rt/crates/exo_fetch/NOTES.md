# exo_fetch_rt

The native Rattle rewrite of `//rust/crates/exo_fetch` (issue #10). The crate is called
`exo_fetch_rt` so that its differential tests can link the Rust-dialect twin beside it.
`//rt/crates/exo_fetch` is an alias of `:exo_fetch_rt`.

It clones and fetches bare mirrors over git's smart HTTP protocol, in process, as the
twin does: the same refs, objects, files and error messages (the twin's `NOTES.md` says
what that is). Objects, packs and the protocol come from `//rust/crates/exo_git`,
`exo_pack` and `exo_smart` (which brings `exo_tls` and `exo_trust`, listed too). It
depends on no other stream's `rt` crate.

## Layout

| File | What | Kind |
|---|---|---|
| `src/names.rt` | ref names git takes, object ids, which listed refs a mirror keeps | total, functional contracts |
| `src/choose.rt` | which refs a mirror takes (`choose_listed`), where HEAD points (`head_for`), the `ls-refs` prefixes (`prefixes`) | total; functional contracts on `choose_listed` and `head_for` |
| `src/text.rt` | the text of `packed-refs` | total, functional contract |
| `src/repack.rt` | `merge_count` (total, proved bound); merging small packs (IO) | mixed |
| `src/layout.rt` | the mirror's directory checks, `write_new`, clone leftovers | IO; `head_is_sound` and `is_clone_leftover` total |
| `src/refs.rt` | writing `packed-refs`, HEAD, removing loose refs | IO |
| `src/connect.rt` | the connectivity check | IO |
| `src/lib.rt` | `ensure`, `fetch`, `update`, `Error`, `Options` | IO |
| `specs/Lib.antt` | the twins the contracts use | |
| `proofs/` | loop invariants and measures (`Invariants.antt`), lemmas and answers (`Lib.antt`) | |

Everything that calls a Rust-dialect crate or touches files is `#[unconfined]` and
`#[partial]`: confined code cannot call a crate whose root is a `.rs` file, and file IO is
unconfined. Those functions are still proved free of undefined behaviour, overflow and
out-of-bounds access, and carry the contracts below about bounds and the order of steps.

## Proved

`bazel build //rt/crates/exo_fetch:exo_fetch_rt` checks every contract below. No
`proved = False`, no `unproved_tests`, no axioms.

**Ref update and prune: no ref lost or invented.**

- `choose_listed` (total): on `Ok w`, `Perm (specs.wanted tracked listed) w.refs`. `wanted`
  is every listed ref that is not `HEAD`, lies in `refs/heads/`, `refs/tags/` or
  `refs/notes/` or is tracked and outside them (`specs.keeps`), and has an object, with its
  name and id as listed and no peeled id. So the chosen refs are exactly those, each as
  often as listed: none lost, none invented, and the server's peeled ids never taken.
- `choose_listed`, `sound`: on `Ok`, every such ref had a name git takes
  (`specs.safe_name`, the twin of `exo_git::is_safe_ref_name`) and a well-formed id
  (`specs.is_oid`), and a detached HEAD a well-formed id (`specs.all_sound`).
- `choose_listed`, `refused` and `twice`: on `Err`, either `all_sound` is false or the
  refusal is `Twice`; and a `Twice` refusal means the wanted refs' names are not distinct
  (`¬ specs.distinct (specs.wanted tracked listed)`, `distinct` being `Nodup` of the
  names). So a listing is refused only for a bad name, a bad id or a name that really
  comes twice, and a sound listing with distinct names is always taken (`proofs/Lib.antt`,
  `twice-not-distinct`).
- `choose_listed`, `head`: on `Ok`, `(head, head_unborn, head_detached)` is
  `specs.heads_of listed`, what the listing's HEAD entries say in turn.
- `choose_listed`, `apart`: on `Ok`, neighbouring refs have different names (the list is
  sorted, and a name listed twice is refused).
- `peel_all`: on `Ok`, `map id_of refs.new ≡ map id_of refs.old`; filling in peeled ids
  changes no name or id.
- `commit_refs`, the only caller of `write_refs` in a fetch, requires
  `Perm (map id_of (specs.wanted tracked listed)) (map id_of refs)` for the `listed` that
  `ls-refs` returned. `update` proves it from the two contracts above
  (`proofs/Lib.antt`, `update-commit_refs-requires-clause-exact`).
- `packed_refs_text` (total): `result ≡ specs.packed_text refs`, the header line and one
  `<id> <name>` line per ref, in order, each annotated tag followed by its `^` line.
  That `write_refs` then writes this text as the new `packed-refs` and removes every loose
  ref file is tested, not proved (see "Open"): the proof ends at the refs handed to it.
- `head_for` (total): HEAD is set only to the remote's default branch when the mirror has
  it, or (in a new clone) to that branch when unborn or to the object a detached HEAD
  names (`named`); and it is set in each of those cases (`follows`, `unborn`,
  `detached`).
- `is_safe_ref_name`, `is_oid`, `keeps`, `needs_own_refspec`, `in_kept_namespace`,
  `starts_with`, `same` (total): each equals its twin in `specs/Lib.antt`.

**Object writes are bounded.**

- `write_pack` requires `length pack ≤ max_pack_bytes`. Both callers prove it:
  `fetch_objects` checks the fetched pack's length before indexing it, and
  `merge_small_packs` checks the merged pack's.
- `merge_count` (total): `result ≡ specs.merge_count sizes budget`, the longest run of
  packs from the smallest that fits in `budget` (half of `max_pack_bytes`), or 0 when
  fewer than two fit. Also stated on their own: the packs merged add up to at most
  `budget` (`specs.sum (take result sizes) ≤ budget`), and the count is at most the
  number of packs.
- `haves`: on `Ok`, at most 1000 haves. That is all it states: which ids they are is not
  in the contract.
- The bound is on pack bytes. The index written beside a pack (`idx_bytes`) is not
  bounded by a contract; its size follows from the pack's object count.
- Not as contracts, but bounded in the code: `write_new` tries at most 101 temporary
  names, `peel` follows at most 64 tags, and the walks of `refs/` stop at 64 directories.

**Fails closed on network and verification errors.**

- `commit_refs` takes a `connect::Connected`. Its field is private to `connect.rt`, so
  only two places make one: the end of `connect::check`, reached when the walk finds no
  object missing; and `connect::nothing_new`, which requires `length wants ≡ 0` (no
  object was fetched). `fetch_objects` gets its `Connected` only from `check`, after the
  pack fetch (network), the size check, `index_pack` and writing the pack all returned
  `Ok`. So a network or verification failure returns its error before any ref is
  written. Calling `nothing_new` when objects were wanted makes the build fail
  (checked).
- A failed `ls-refs` or a refused listing returns earlier, and the `Perm` requirement
  above can only be met from a listing that succeeded.
- `fetch_objects` removes the pack it wrote when the connectivity check fails.

The contracts were checked not to be vacuous: pushing a wrong id in `choose_listed`,
dropping the pack size check, or making the `Connected` token without a check each makes
the build fail.

## Open

- **Distinct names.** On `Ok`, `apart` proves neighbouring names differ, and the library's
  `sort_unstable` proves the list sorted by the tuple order. That every two names differ
  (`specs.distinct w.refs`) follows, but proving it needs the lexicographic spec of the
  derived tuple order and of `String::cmp`; it is not stated as a contract. (The other
  direction is proved: a `Twice` refusal means the names are not distinct.)
- **What the Rust-dialect crates do.** `exo_smart`, `exo_pack` and `exo_git` have no
  functional contracts, so nothing is proved about what `ls-refs` returns, that
  `index_pack` checks a pack's hashes, that the connectivity walk is complete, or that a
  pack `exo_smart` returns is within its limit (the native check above is what bounds the
  write).
- **IO.** The file operations (`write_refs`, `remove_loose_refs`, `write_new`, the layout
  checks, merging packs) have no contracts on their effects: Rattle's IO contracts are
  about system calls, and these go through `std::fs`. That `packed-refs` ends up holding
  the text and that the loose refs are gone is tested, not proved.
- `head_is_sound`, `is_clone_leftover` and `prefixes` are total and proved safe, with no
  functional contract; the differential tests check them against the twin (`prefixes`
  through the `ls-refs` requests the scripted tests compare).

## Differences from the twin

- The ref types are native: a `Ref` is `(name, id as lowercase hex, peeled id as hex)`
  instead of `(String, Oid, Option<Oid>)`, and `Wanted::head_detached` is the hex id.
  Contracts cannot see into the Rust-dialect `Oid`, and total code cannot call its
  methods. `write_refs` and `packed_refs_text` take `&[Ref]`. `choose` still takes
  exo_smart's `RemoteRef`s; `choose_listed` is the total core over `Listed`.
- `is_safe_ref_name` and the id check are written here (the twin calls `exo_git`), so
  that `choose_listed` can be total. The `.lock` rule is "no part ends in `.lock`", read
  as a scan instead of `split('/')`; the differential tests compare it with
  `exo_git::is_safe_ref_name` on every string of up to four pieces.
- HEAD's text is checked on its bytes (`head_is_sound`), with Unicode's White_Space
  characters trimmed as `str::trim_end` and `trim_start` trim them, instead of through
  `String::from_utf8_lossy`. The differential tests cover non-ASCII whitespace, bytes that
  are not UTF-8 and a HEAD longer than 256 bytes.
- The two pack size checks above are new. The fetched pack cannot exceed the limit,
  since `exo_smart` stops there; a merged pack over the limit (only if a pack grew between
  listing and reading) is not merged, where the twin would write it.
- Sets of object ids are keyed by the id's bytes (`HashSet<Vec<u8>>`), since `Oid`
  implements only the dialect's loose `Eq` and `Hash`.
- `Error` and `Options` write their `Debug` out by hand: the derived `Debug` of
  `FetchError`, `PackError`, `exo_git::Error` and `exo_pack::Limits` may do IO.
- `ensure` and `fetch` take `C: Connector + Drop`, where the twin takes `C: Connector`:
  type parameters are linear in Rattle, and the connector is dropped with the remote.
- `connect::check` returns the `Connected` evidence instead of `()`.

## Tests

`bazel test //rt/crates/exo_fetch:exo_fetch_rt_test`: 17 passed.

- 6 ported from the twin's `src/tests.rs` (recorded clone and fetch, cut packs, the choice
  of refs, `packed-refs`, foreign entries, links and deep refs), and 2 added: `merge_count`
  and the HEAD text and clone leftover checks.
- 9 differential tests against `//rust/crates/exo_fetch` (`src/tests/differential.rt`):
  ref names (every string of up to four pieces over two alphabets, about 44,000) and
  4,000 generated ids against `exo_git`; 3,000 generated listings through both `choose`
  (more than 300 kept and more than 300 refused); 200 generated `packed-refs`; a recorded
  clone and fetch into two mirrors leaving the same files, with cut packs and a pack over
  the limit failing with the same message; cut clones; 24 HEAD texts and 22 broken
  layouts (foreign entries, alternates, links, deep refs, the mirror a link or a file)
  failing with the same message and leaving the same files; clone leftovers; and pack merges at six settings, with a
  `.keep` and at the budget's edge, leaving the same packs. A scripted server (the
  recorded capabilities and pack, a made-up `ls-refs`) checks that both crates send the
  same requests (so the same `ls-refs` prefixes, wants and haves), end the same way and
  leave the same files for: tracked refs (an exact name taken, a longer name under the
  same prefix and `refs/pull` dropped, a wrong server-peeled id ignored), a fetch that
  prunes them, a pack that leaves out a wanted object, four bad listings, a clone of an
  empty repository (unborn default branch), a detached HEAD in a clone and a fetch, and a
  HEAD naming a tag.

The twin's cargo-only `tests/git.rs` (system git) is not ported: Rattle's rules read only
`src/`, and the library cannot start a process.

## Library gaps

- Rattle's `std::fs` has no contracts on its effects, so the file steps are trusted.
- `exo_git::Kind` implements only the dialect's loose `PartialEq`, so `peel` matches on it.
- No contract relates a derived tuple `Ord` to its fields' orders (see "Distinct names").

## Size

The crate is 1,890 lines of library `.rt` (1,532 without comments or blank lines), 236
of spec, 311 of proof and 1,779 of tests (counted at the second review). The library is above the thousand
lines `CONVENTIONS.md` asks for. If it grows, split the total core (`names`, `choose`,
`text`, `merge_count`) from the IO shell.
