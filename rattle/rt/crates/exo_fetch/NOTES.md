# exo_fetch_rt

The native Rattle rewrite of `//rust/crates/exo_fetch` (issue #10). The crate is called
`exo_fetch_rt` so that its differential tests can link the Rust-dialect twin beside it.
`//rt/crates/exo_fetch` is an alias of `:exo_fetch_rt`.

It clones and fetches bare mirrors over git's smart HTTP protocol, in process, as the
twin does: the same refs, objects, files and error messages (the twin's `NOTES.md` says
what that is). Objects and packs come from `//rt/crates/exo_git:exo_git_rt` and
`//rt/crates/exo_pack:exo_pack_rt`, and the smart protocol from
`//rt/crates/exo_smart:exo_smart_rt` (on `exo_tls_rt`). No Rust-dialect crate is a
library dependency any more; the twins are test dependencies only. `exo_smart_rt`'s
`Remote::open`, `ls_refs` and `fetch` do network IO and are `#[unconfined]`, so every
function that talks to the remote stays `#[unconfined]` and `#[partial]`.

## Layout

| File | What | Kind |
|---|---|---|
| `src/names.rt` | ref names git takes, object ids, which listed refs a mirror keeps, name order | total, functional contracts |
| `src/choose.rt` | which refs a mirror takes (`choose_listed`), where HEAD points (`head_for`), the `ls-refs` prefixes (`prefixes`) | total, functional contracts |
| `src/text.rt` | the text of `packed-refs` | total, functional contract |
| `src/repack.rt` | `merge_count` (total, proved bound); merging small packs (IO) | mixed |
| `src/layout.rt` | the mirror's directory checks, `write_new`, clone leftovers | IO; `head_is_sound`, `space_*` and `is_clone_leftover` total |
| `src/refs.rt` | writing `packed-refs`, HEAD, removing loose refs | IO; `is_lock_name` total |
| `src/connect.rt` | the connectivity check | IO; `in_indexed` and `missing` total |
| `src/lib.rt` | `ensure`, `fetch`, `update`, `Error`, `Options` | IO; `choose`, `choose_native`, `to_listed`, `parse_oid` and `missing_object` total |
| `specs/Lib.antt` | the twins the contracts use | |
| `proofs/` | loop invariants and measures (`Invariants.antt`), lemmas (`Names.antt`), answers (`Lib.antt`) | |

File IO is unconfined. Those functions are still proved free of undefined behaviour,
overflow and out-of-bounds access, and carry the contracts below about bounds and the
order of steps.

## Proved

`bazel build //rt/crates/exo_fetch:exo_fetch_rt` checks every contract below. No
`proved = False`, no `unproved_tests`, no axioms.

**Ref update and prune: no ref lost or invented.**

- `choose_listed` (total): on `Ok w`, `Perm (specs.wanted tracked listed) w.refs`.
  `wanted` is every listed ref that is not `HEAD`, lies in `refs/heads/`, `refs/tags/`
  or `refs/notes/` or is tracked and outside them (`specs.keeps`), and has an object,
  with its name and id as listed and no peeled id. So the chosen refs are exactly those,
  each as often as listed: none lost, none invented, and the server's peeled ids never
  taken.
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
- `choose_listed`, `apart`: on `Ok`, neighbouring refs have different names.
- `choose_listed`, `rising`: on `Ok`, the refs rise strictly by name (`specs.rising`).
  `sort_by_name` calls `Vec::sort_by` with `by_name`, which equals `specs.by_name`.
  `compare_names` equals `specs.name_cmp` (0 when the first name comes first, 1 when
  they are equal, 2 when the second comes first; a prefix comes first). `sort_by` is a
  permutation and, because `by_name` is a total order, its result is sorted
  (`IsSorted by_name`, from `Rattle.core.specs.Traits.Cmp`). A sorted list is
  `specs.ordered` (`sorted-ordered`; `sort_by_name`'s clause `ordered`). The sort
  is O(n log n), so a remote that lists up to `exo_smart_rt`'s `MAX_REFS` out of order
  cannot make the choice quadratic. The twin sorts the same way (a stable `sort_by` on
  the name, the same byte order with a prefix first), so the order is the twin's; the
  differential tests compare the chosen refs.
- `choose_listed`, `unique`: on `Ok`, `specs.distinct w.refs`. Ordered neighbours whose
  names differ rise strictly, and a strictly rising list has distinct names
  (`ordered-apart-distinct`).
- `peel_all`: on `Ok`, `map id_of refs.new ≡ map id_of refs.old`; filling in peeled ids
  changes no name or id.
- `commit_refs`, the only caller of `write_refs` in a fetch, requires
  `Perm (map id_of (specs.wanted tracked listed)) (map id_of refs)` for the `listed` that
  `ls-refs` returned: `update` passes `to_listed`'s result, which is
  `specs.listed_of` of the refs `ls_refs` returned (below). `update` proves the
  requirement from the two contracts above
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
  `starts_with`, `same`, `compare_names` (total): each equals its twin in
  `specs/Lib.antt`.
- `prefixes` (total): `result ≡ specs.prefixes tracked`, the three kept namespaces and
  each tracked name that needs its own refspec and is not already listed.
- `holds` (total): `result ≡ specs.is_tracked items name`.
- `is_clone_leftover` (total): `result ≡ specs.clone_leftover file_name name`.
- `is_lock_name` (total): `result ≡ specs.lock_name name`.
- `to_listed` (total): `result ≡ specs.listed_of listed`, one `Listed` per ref
  `exo_smart_rt` returned, in order, with its name, id and symref target. Taking the
  id from the server's peeled id instead makes the build fail (checked).
- `choose` (total): on `Ok w`,
  `Perm (specs.wanted tracked (specs.listed_of listed)) w.refs`, `choose_listed`'s
  clause over what `exo_smart_rt` listed. `choose_native` (total), which `update`
  calls, states it over the `Listed` refs.
- `parse_oid`, `missing_object` and `connect::missing` are total, with no functional
  contract. The other error builders format a `Path` or an `io::Error`, which may fail
  (`format-allowed` goals), so they stay partial.

**Object writes are bounded.**

- `write_pack` requires `length pack ≤ max_pack_bytes`. Both callers prove it:
  `fetch_objects` checks the fetched pack's length before indexing it, and
  `merge_small_packs` checks the merged pack's.
- `write_pack` also refuses an index of more than 4294967295 entries before `idx_bytes`,
  which `exo_pack_rt` requires. `index_pack` already bounds the count by
  `Limits::max_objects`, a `u32`.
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

- **HEAD text.** `head_is_sound` is total and proved safe. It has no functional contract:
  the check trims Unicode White_Space on the bytes, then accepts `ref:` plus a `refs/`
  name or 40 hex digits. The differential tests compare it with the twin. `space_len`,
  `space_at` and `space_before` carry bounds only.
- **`in_indexed`.** Total and proved safe. `exo_pack_rt::Indexed::find` has no functional
  contract, so this crate states none for the lookup. A git id that is not 20 bytes is
  treated as absent from the pack.
- **What `exo_smart_rt` returns.** `Remote::ls_refs` is unconfined and carries no
  contract (its total reader, `ls_refs_response_within`, ensures only at most `max_refs`
  refs), so nothing is proved about which refs it returns. `Remote::fetch` ensures that
  the length it returns is at most the limit, but not that this is how many bytes went
  into the sink; `fetch_objects` ignores that length, and its own check of the pack's
  length is what bounds the write.
- **Pack hashes.** `exo_pack_rt::index_pack` and `index_merged_pack` ensure only
  `bounded`: on `Ok`, the entry count is at most `max_objects`. Neither contract says
  the pack's hashes were checked. This crate does not restate that check.
- **Connectivity walk.** `connect::check` is unconfined and partial. The `Connected`
  token is made only when the walk finds nothing missing, and `commit_refs` requires
  that token, so refs move only after the walk returned `Ok`. Nothing proves the walk
  visits every object the new refs reach.
- **IO.** The file operations (`write_refs`, `remove_loose_refs`, `write_new`, the layout
  checks, merging packs) have no contracts on their effects: Rattle's IO contracts are
  about system calls, and these go through `std::fs`. That `packed-refs` ends up holding
  the text and that the loose refs are gone is tested, not proved.

## Differences from the twin

- The ref types are native: a `Ref` is `(name, id as lowercase hex, peeled id as hex)`
  instead of `(String, Oid, Option<Oid>)`, and `Wanted::head_detached` is the hex id.
  Contracts cannot see into a foreign `Oid`, and the total core does not call its
  methods. `write_refs` and `packed_refs_text` take `&[Ref]`. `choose` takes
  `exo_smart_rt`'s `RemoteRef`s; `choose_listed` is the total core over `Listed`.
- `is_safe_ref_name` and the id check are written here (the twin calls `exo_git`), so
  that `choose_listed` can be total. The `.lock` rule is "no part ends in `.lock`", read
  as a scan instead of `split('/')`; the differential tests compare it with
  `exo_git::is_safe_ref_name` on every string of up to four pieces.
- HEAD's text is checked on its bytes (`head_is_sound`), with Unicode's White_Space
  characters trimmed as `str::trim_end` and `trim_start` trim them, instead of through
  `String::from_utf8_lossy`. The differential tests cover non-ASCII whitespace, bytes that
  are not UTF-8 and a HEAD longer than 256 bytes.
- The two pack size checks above are new. The fetched pack does not exceed the limit in
  practice, since `exo_smart_rt` stops there (its contract bounds only the length it
  returns, so `fetch_objects` checks the sink itself); a merged pack over the limit
  (only if a pack grew between listing and reading) is not merged, where the twin would
  write it.
- `write_pack` refuses an index of more than 4294967295 entries, which the twin does
  not check. It cannot happen: `index_pack` and `index_merged_pack` bound the count by
  `Limits::max_objects`, a `u32`; the check is what discharges `idx_bytes`'s
  requirement.
- `exo_pack_rt::Oid` is the 20-byte SHA-1 id. `in_indexed` converts a git id with
  `Oid::from_bytes` and treats any other length as absent.
- `peel` compares `kind != Kind::Tag`. `exo_git_rt::Kind` is a native enum.
- Sets of object ids are keyed by the id's bytes (`HashSet<Vec<u8>>`).
- `Error` and `Options` write their `Debug` out by hand, so the text stays the twin's
  field for field. `exo_smart_rt::FetchError` formats a TLS error in unconfined code,
  and `exo_git_rt::Error`'s `Display` is partial.
- `ensure` and `fetch` take an `exo_smart_rt::Connector + Drop`, where the twin takes an
  `exo_smart::Connector`: type parameters are linear in Rattle, and the connector is
  dropped with the remote. Each test connector (`Replay`, `Offline`, `Scripted`)
  implements both traits over the same streams, so both crates replay the same bytes.
- A remote's error (`Error::Fetch`) prints `exo_smart_rt`'s `Display`, which the
  differential tests compare with the twin's: cut responses, an `ls-refs` line it cannot
  read, a connector that fails.
- `connect::check` returns the `Connected` evidence instead of `()`.
- A pack error's `Display` is `exo_pack_rt`'s text. The twin's `exo_pack` wraps an
  `exo_git` parse error as `Corrupt(e.to_string())`, so a pack without the `PACK`
  signature prints "the pack is corrupt: corrupt: pack: no PACK signature" there and
  "the pack is corrupt: pack: no PACK signature" here (`exo_pack_rt`'s NOTES.md records
  that it does not wrap). `a_corrupt_pack_fails_with_the_same_message` flips bytes of
  the recorded clone pack (the signature, the count, the first object, the middle, the
  checksum; and body bytes again with the checksum rewritten, which reaches the zlib,
  size and count checks) and checks that both crates print the same `Display`, setting
  aside only that doubled `corrupt: `. A git error from opening or reading the mirror is
  not reached by a differential case: the layout checks refuse a broken mirror before
  `Repo::open`.

## Tests

`bazel test //rt/crates/exo_fetch:exo_fetch_rt_test`: passed.

- 6 ported from the twin's `src/tests.rs` (recorded clone and fetch, cut packs, the
  choice of refs, `packed-refs`, foreign entries, links and deep refs), and 2 added:
  `merge_count` and the HEAD text and clone leftover checks.
- 11 differential tests against `//rust/crates/exo_fetch` (`src/tests/differential.rt`):
  ref names (every string of up to four pieces over two alphabets, about 44,000) and
  4,000 generated ids against `exo_git` and `exo_git_rt`'s `Oid::from_hex`; 3,000
  generated listings through both `choose` (more than 300 kept and more than 300
  refused); 200 generated `packed-refs`; `write_refs` over loose refs and lock files at
  several depths, and with `packed-refs.lock` already there; a recorded clone and fetch
  into two mirrors leaving the same files, with cut packs and a pack over the limit
  failing with the same message; cut clones; 14 corrupt packs (one byte flipped, with
  and without the checksum rewritten), refused while they are indexed with the same
  `Display`; 24 HEAD texts and 22 broken layouts (foreign entries, alternates, links,
  deep refs, the mirror a link or a file) failing with the same message and leaving the
  same files; clone leftovers; and pack merges at six settings, with a `.keep` and at
  the budget's edge, leaving the same packs. A scripted server (the recorded
  capabilities and pack, a made-up `ls-refs`) checks that both crates send the same
  requests (so the same `ls-refs` prefixes, wants and haves), end the same way and leave
  the same files for: tracked refs (an exact name taken, a longer name under the same
  prefix and `refs/pull` dropped, a wrong server-peeled id ignored), a fetch that prunes
  them, a pack that leaves out a wanted object, four bad listings, a clone of an empty
  repository (unborn default branch), a detached HEAD in a clone and a fetch, and a HEAD
  naming a tag.

The twin's cargo-only `tests/git.rs` (system git) is not ported: Rattle's rules read only
`src/`, and the library cannot start a process.

## Library gaps

- Rattle's `std::fs` has no contracts on its effects, so the file steps are trusted.
- `exo_pack_rt::Indexed::find` has no functional contract (see "Open").
- `exo_smart_rt`'s `Remote::open`, `ls_refs` and `fetch` do network IO through the
  `Connector` and are unconfined, so `ensure`, `fetch` and `update` stay unconfined even
  apart from file IO. `ls_refs` has no contract on the refs it returns (see "Open").
- `exo_git_rt::compare_names` has the same body, and its `specs.name_cmp` has the same
  four clauses as this crate's `specs.name_cmp`. They are separate symbols. A bridge
  lemma that the two are equal was not written, so this crate keeps its own comparison
  and the proofs that cite it. Search: `rg 'fn compare_names' rattle/rt/crates`.
- Search run for a whitespace trim this crate could cite: `rg 'fn trim'` under `rattle/`
  finds helpers in other crates (`exo_git`'s `trim_end`, `exo_http`'s `trim_ows`) and no
  `str::trim` contract. `head_is_sound` stays without a functional twin.

## Size

The crate is 1,974 lines of library `.rt` (1,601 that are neither blank nor comments),
302 of spec, 689 of proof and 2,041 of tests. The library is above the thousand
lines `CONVENTIONS.md` asks for. If it grows, split the total core (`names`, `choose`,
`text`, `merge_count`) from the IO shell.
