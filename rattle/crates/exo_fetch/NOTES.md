# exo_fetch_rt

The native Rattle rewrite of `//crates/exo_fetch` (issue #10). The crate is called
`exo_fetch_rt` so that its differential tests can link the Rust-dialect twin beside it.
`//rattle/crates/exo_fetch` is an alias of `:exo_fetch_rt`.

It clones and fetches bare mirrors over git's smart HTTP protocol, in process, as the
twin does: the same refs, objects, files and error messages (the twin's `NOTES.md` says
what that is). Objects and packs come from `//rattle/crates/exo_git:exo_git_rt` and
`//rattle/crates/exo_pack:exo_pack_rt`, and the smart protocol from
`//rattle/crates/exo_smart:exo_smart_rt` (on `exo_tls_rt`). No Rust-dialect crate is a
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
| `src/leftovers.rt` | clearing what a killed sync left: `packed-refs.lock`, temporary files | IO; `is_write_leftover`, `before_number` and `ends_with` total |
| `src/refs.rt` | writing `packed-refs`, HEAD, removing loose refs | IO; `is_lock_name` total |
| `src/connect.rt` | the connectivity check | IO; `position`, `in_order`, `names_object`, `kind_name`, `queue`, `links_of`, `read_all` (the `AllRead` checkpoint) and `missing` total |
| `src/seal.rt` | whether a pack's trailer is the SHA-1 of its contents (`is_sealed`) | total, functional contract |
| `src/lib.rt` | `ensure`, `fetch`, `update`, `Error`, `Options` | IO; `choose`, `choose_native`, `to_listed`, `listing_checked`, `parse_oid` and `missing_object` total |
| `specs/Lib.antt` | the twins the contracts use | |
| `proofs/` | loop invariants and measures (`Invariants.antt`), lemmas (`Names.antt`), answers (`Lib.antt`; `Seal.antt` and `Connect.antt` for those two files) | |

File IO is unconfined. Those functions are still proved free of undefined behaviour,
overflow and out-of-bounds access, and carry the contracts below about bounds and the
order of steps.

## Proved

`bazel build //rattle/crates/exo_fetch:exo_fetch_rt` checks every contract below. No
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
- What `update` lists comes from `exo_smart_rt`'s contracts on `Remote::ls_refs`:
  on `Ok refs`, at most 1,000,000 refs (`bounded`, its `MAX_REFS`), and each ref
  `specs.ref_shaped` (`shaped`: a name of 1 to 4096 bytes with no control character,
  and an id and peeled id, when present, of 40 lower-case hex digits). The checkpoint
  `listing_checked` requires, of the `to_listed` result `update` goes on with,
  `specs.ids_ok` (each id absent or `specs.is_oid`) and the same bound; `update` proves
  both (`proofs/Lib.antt`: `shaped-ids`, `hex-lower`, `listed-length`). Nothing after
  the checkpoint uses these facts as a contract. Reading `choose_listed`, a `BadId`
  refusal then cannot happen in `update` (no clause of `choose_native` says so);
  `choose_listed` keeps its check, since `choose` takes any listing. Checked: requiring
  `length ≤ 999999`, or `ids_ok ≡ false`, makes the build fail.
- `parse_oid`, `missing_object`, `connect::missing` and `is_write_leftover` are total, with
  no functional contract. The other error builders format a `Path` or an `io::Error`, which may fail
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

**A pack is written only when its trailer is the SHA-1 of its contents.**

- `is_sealed` (total): `result ≡ true` exactly when `specs.Sealed pack`: the pack has at
  least 20 bytes, and its last 20 are `sha1` of the rest, where `sha1` is
  `exo_hash_rt`'s spec (`Rattle.exo_hash_rt.specs.Sha1`). The proof rests on
  `exo_hash_rt::sha1`'s contract, `result ≡ specs.sha1 bytes` (`proofs/Seal.antt`,
  clauses `sealed` and `complete`).
- `write_pack` requires `sealed`: `specs.Sealed pack`. Both callers prove it with an
  `is_sealed` check: `fetch_objects` after `index_pack`, and `merge_small_packs` after
  `index_merged_pack`. `exo_pack_rt` checks the trailer while indexing, but its contracts
  say only that the entry count is bounded, so this crate checks it again; that is a
  second SHA-1 pass over each pack written. Dropping the check in `fetch_objects`, or
  comparing the sum with the pack's first 20 bytes in `is_sealed`, makes the build fail
  (checked).

**The connectivity walk: what is proved, and what is tested.**

`connect::check` walks from the wants through the new pack (`src/connect.rt`). It runs
after the pack is written and the mirror refreshed, so the mirror's object store
already holds the new objects.

- `in_order` (total): on `true`, `specs.in_order entries`: no entry's id comes after
  the next one's (`specs.name_cmp`, byte order). `check` refuses a pack whose entries
  are not in order before the walk starts. `index_pack` sorts them, but its contract
  does not say so; this check is what makes it known.
- `position` (total): binary search of the new pack's entries for an id's bytes. On
  `Some k`, `specs.entry_has entries k key`: entry `k` exists and its id's bytes are
  `key`. Clause `complete`: when `specs.in_order entries`, `None` means no entry has
  those bytes (`specs.absent entries key`). The loop invariant keeps any such entry
  between `lo` and `hi`; in a sorted pack an entry is never after a later one
  (`proofs/Connect.antt`, `order-le`), so the middle entry's id coming before the key
  puts the key's entry after it, and coming after puts it before.
- `resolve`: looks an id up with `position`, else asks the mirror (`Odb::contains`),
  else fails with the twin's "the remote's pack leaves out ..." message. Its clause
  `found`: on `Ok (Some k)`, `entry_has entries k key`, and when `expand` is set, entry
  `k` is queued. Clause `mirror`: on `Ok None`, when the entries are in order, no entry
  of the new pack has those bytes, so an object is taken from the mirror only when the
  new pack does not have it. `check`'s `in_order` guard makes that premise true at run
  time; no contract of `check` carries it (`check` has no clause that would use it).
- `names_object` (total): on `true`, `specs.object_id kind data ≡ key`, where
  `object_id kind data` is `exo_hash_rt`'s `sha1` of `<kind> <length in decimal>\0`
  followed by `data`, git's object id. After `Repo::read_object` returns an entry's
  object, `check` refuses it unless it hashes to that entry's id. So the object the
  walk parses is the one the entry names, its kind included, whatever `read_object`
  does (SHA-1 collisions aside). The proof rests on `exo_hash_rt::sha1`'s contract and
  on std's `usize` `Display` (`specs.decimal.of_natural`).
- Both flag vectors start with every entry unset: the first loop's invariant
  (`loop-i`) says no entry is queued or `done` when the walk begins.
- `queue` (total) and the walk keep `specs.Pending queued done stack`: every index on
  the stack is in range, and every queued entry is either marked `done` or on the
  stack. The invariant holds after the wants are resolved, after each pop, and after
  each link is resolved (`proofs/Invariants.antt`, `connect-check`;
  `proofs/Connect.antt`).
- When the stack is empty, `Pending` gives `specs.AllRead queued done`, which the
  checkpoint `read_all` requires just before `Connected` is made.
- The code, not a contract, gives the rest of the reading: `done[k]` is set only where
  `k` is popped, just before it is read, so with `AllRead` every entry the walk queued
  was popped and read. `queue` sets a flag only when it was unset and `queued` is
  never cleared, so each entry is queued and read at most once. The walk keeps one
  `Vec<bool>` pair per pack entry.
- That is the extent of the proof. That every want and every link of each object read
  is passed to `resolve`, with `expand` set for wants, commits, subtrees and tags, is the
  code's structure, not a contract: the proof would still pass if the walk skipped the
  links (checked: resolving each object itself in place of its links, or passing
  `expand` false, keeps the build green). The differential test
  `the_walk_follows_every_link_the_twin_follows` is what catches those. Checked: those
  two, and setting `expand` false for just a commit's tree, a parent, a subtree or a
  tag's target, each make it fail.
- Trusted, not proved: that a git id's `as_bytes` are its bytes (`exo_git_rt`'s
  `Oid::as_bytes` ensures only a length from 20 to 32), which the links' keys come
  from; that `parse_commit`, `parse_tree` and `parse_tag` return the object's real
  links (their contracts are bounds only); and `Odb::contains` (no contract). The
  entries' order and what `read_object` returns are now checked at run time (above).
- Checked not vacuous at the level the proof covers: returning `Some(lo)` from
  `position` when not found, stopping the search with one entry left
  (`lo + 1 < hi`: only `complete` fails), comparing an entry with itself in
  `in_order`, framing an object with its length plus one in `names_object`, naming a
  blob `tree` in `kind_name`, pushing entry 0 instead of `k` in `queue`, marking a
  popped entry not done, starting `done` with every entry set, and queueing only
  entries after the first each make the build fail.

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
- **What `exo_smart_rt` returns.** `Remote::ls_refs` ensures a bound and each ref's
  shape (used above), and that it posted the `ls-refs` request; nothing yet ties the
  refs to the bytes the server sent (`exo_smart_rt`'s NOTES.md, and item 4 below).
  `Remote::fetch` ensures that the length it returns is at most the limit, but not
  that this is how many bytes went into the sink; `fetch_objects` ignores that length, and its own check of the pack's
  length is what bounds the write.
- **The pack's objects.** `is_sealed` proves the trailer. Each object the walk reads
  is checked against its entry's id (`names_object`); the blobs it does not read are
  not, and that the entries are the pack's objects is `index_pack`'s work, which its
  contract does not say.
- **The walk's links.** The walk's bookkeeping is proved (above): every entry it queues
  is handled before `Connected`. That it passes every want and link to `resolve` is
  tested, not proved: a ghost record of which ids were resolved would need history that
  Rattle's ghost state cannot accumulate. That the links are the objects' real links
  rests on `exo_git_rt`'s object reader and parsers, which carry no functional
  contracts (the objects themselves are checked against their ids).
  `connect::check` stays unconfined and partial (it reads the object store).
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
- `clear_refs_lock` has no stop signal. The twin takes one for the Cargo program's Git
  adapter, which this crate does not have; its in-process fetch passes none either.
- `exo_pack_rt::Oid` is the 20-byte SHA-1 id. `position` looks up a git id's bytes in
  the pack's entries, so an id of another length is never found in the pack.
- The walk resolves each link of an object when the object is read, where the twin
  pushes links and looks each up when it is popped (a blob link at once). Which objects
  are read, and whether the check passes, is the same. When more than one thing is
  wrong, the first error met may differ: another missing object may be named, or a
  missing object reported where the twin first hits a parse error in another new
  object (`Error::Refused` against `Error::Git`). With one fault the error is the
  same: the differential tests leave out each kind of object in turn.
- `is_sealed` is new; it is crate-private.
- `check` refuses a new pack whose index is not in id order ("the new pack's index is
  not in id order"), and an object the mirror returns for a new entry that does not
  hash to the entry's id ("the mirror's copy of <id>, a new object, does not hash to
  that id"). The store may return an older copy from another pack or a loose file.
  Neither can happen unless `index_pack` or the object store is wrong. The twin has
  neither check, and would parse a corrupt copy instead. The second costs one more
  SHA-1 over each new object the walk reads, and a framed copy of it: commits, trees,
  tags, and blobs that are wants or a tag's target (a tag of a large blob doubles that
  blob in memory while it is checked). No contract of `check` says that the two
  refusals are made (the guards' results are not carried into a clause); the test
  `the_walk_refuses_an_unsorted_index_or_an_object_that_is_not_its_id` checks both.
- The walk turns a pack entry's id into a git id with `Oid::from_bytes`, and fails with
  "a pack id that is not 20 bytes" if that gives none. It cannot happen (`exo_pack_rt`'s
  ids are 20 bytes, and `from_bytes` takes 20 or 32); the twin has no such case.
- A pack is checked against its trailer once more before it is written (`is_sealed`),
  which the twin leaves to `index_pack`. A pack `index_pack` accepted always passes.
- `peel` compares `kind != Kind::Tag`. `exo_git_rt::Kind` is a native enum.
- The walk marks the pack's entries in two `Vec<bool>`s (queued, read) instead of a
  `HashSet` of ids.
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

`bazel test //rattle/crates/exo_fetch:exo_fetch_rt_test`: passed.

- 8 ported from the twin's `src/tests.rs` (recorded clone and fetch, cut packs, the
  choice of refs, `packed-refs`, a lock and temporary files that a killed sync left,
  foreign entries, links and deep refs), and 4 added:
  `merge_count`, the HEAD text and clone leftover checks, and
  `new_pack_order_and_object_ids_are_checked` (`in_order` on sorted, equal and unsorted
  entries, `position` in a small sorted pack and an empty one, keys before, between and
  after the entries, and `names_object` against git's ids of the empty blob, `hello\n`,
  a 12-byte blob (a two-digit length) and the empty tree, and with the wrong kind or
  content), and
  `the_walk_refuses_an_unsorted_index_or_an_object_that_is_not_its_id` (`check` over a
  mirror whose loose object under one id holds another blob, written as a stored zlib
  stream: a sound entry passes, the wrong object and an unsorted index are refused).
- 15 differential tests against `//crates/exo_fetch` (`src/tests/differential.rt`):
  ref names (every string of up to four pieces over two alphabets, about 44,000) and
  4,000 generated ids against `exo_git` and `exo_git_rt`'s `Oid::from_hex`; 3,000
  generated listings through both `choose` (more than 300 kept and more than 300
  refused); 200 generated `packed-refs`; `write_refs` over loose refs and lock files at
  several depths, and with `packed-refs.lock` already there; a lock that is cleared, and one
  on which both give up with the same message; about 33,000 names through both
  `is_write_leftover`; a recorded clone and fetch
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
  naming a tag. `the_walk_follows_every_link_the_twin_follows` serves made-up packs
  (a tag of commit `two`, whose parent is `one`; each commit has its own tree, `two`'s
  holding a subtree with its own blob, a shared blob and a gitlink), so that each
  object that links on is the only way to some object: the whole pack is cloned, and
  leaving out any one object (the tag's target, each tree, the subtree, each blob, a
  wanted commit, and, with only `two` listed, its parent or the parent's tree) fails in
  both crates, naming that object, with the same files left. `pack_trailer_and_entry_lookup` checks `is_sealed` against `exo_hash::sha1` on
  random byte strings (almost never sealed), the same strings sealed, and each sealed
  one with one bit flipped; and that `position` finds every entry of the recorded
  clone's pack at its index, and no id one bit away from an entry or of 19 bytes.

The twin's cargo-only `tests/git.rs` (system git) is not ported: Rattle's rules read only
`src/`, and the library cannot start a process.

## Library gaps

- Rattle's `std::fs` has no contracts on its effects, so the file steps are trusted.
- `exo_pack_rt::Indexed::find` has no functional contract, so the walk searches the
  entries itself (`position`). `index_pack` and `index_merged_pack` ensure only the
  entry bound, not that the trailer or the object ids were checked.
- `exo_git_rt`: `Oid::as_bytes` ensures only `20 ≤ length ≤ 32` (where `exo_pack_rt`'s
  ensures the bytes themselves); `Repo::read_object` and `Odb::contains` have no
  contracts; `parse_commit`, `parse_tree` and `parse_tag` carry bounds only.
- `exo_smart_rt`'s `Remote::open`, `ls_refs` and `fetch` do network IO through the
  `Connector` and are unconfined, so `ensure`, `fetch` and `update` stay unconfined even
  apart from file IO. `ls_refs` has no functional contract on the refs it returns (see
  "Open").
- `exo_git_rt::compare_names` has the same body, and its `specs.name_cmp` has the same
  four clauses as this crate's `specs.name_cmp`. They are separate symbols. A bridge
  lemma that the two are equal was not written, so this crate keeps its own comparison
  and the proofs that cite it. Search: `rg 'fn compare_names' rattle/crates`.
- Search run for a whitespace trim this crate could cite: `rg 'fn trim'` under `rattle/`
  finds helpers in other crates (`exo_git`'s `trim_end`, `exo_http`'s `trim_ows`) and no
  `str::trim` contract. `head_is_sound` stays without a functional twin.

## What `ls_refs` would need from `exo_smart_rt`

Items 1 to 3 are now in `exo_smart_rt` (#224): `bounded`, `shaped` and `sent` on
`Remote::ls_refs`, and `update` uses the first two (`listing_checked`, above). `sent` is
existential over the connector's stream, which `ls_refs` makes and drops, so it states
what `post` writes but says nothing a caller can observe (`exo_smart_rt`'s NOTES.md).
Item 4 is the next series of `exo_smart_rt` changes. The list as it was written:

`update` proves that the refs it writes are exactly `specs.wanted` of the listing it
got, but nothing ties that listing to what the server sent. To carry the proof back to
the wire, `exo_smart_rt` would need these, in order of cost:

1. **A bound on `Remote::ls_refs`.** It ensures nothing. Its total reader
   `ls_refs_response_within` ensures `length refs ≤ max_refs`; lifting that to
   `ls_refs` (`Ok refs → length refs ≤ MAX_REFS`) needs the same clause on
   `ls_refs_response`, which calls it with `MAX_REFS` and has no ensures, and then on
   `ls_refs`.
2. **The shape of each ref.** `ref_line` already accepts only names of 1 to 4096 bytes
   (its `named` clause, which `ls_refs_response_within` does not pass on), and checks
   the id (unless `unborn`) and any peeled id with `is_oid`, 40 lowercase hex digits,
   whose contract states only the length. Stating per ref, on `ls_refs`'s and
   `ls_refs_response_within`'s results, that `name` is 1 to 4096 bytes and that `oid`
   and `peeled`, when present, satisfy an id spec that implies this crate's
   `specs.is_oid` (40 or 64 hex digits), would let `choose` state its id refusals as
   unreachable.
3. **The request.** That `ls_refs` sends `ls_refs_request prefixes caps` (which has an
   exact functional contract, `specs.ls_refs_of`) wrapped in the HTTP request.
   `write_request` already states what it writes (`sent`, through `write_all_gives`),
   but `post` and `ls_refs` do not pass that on, and the `Connector`'s stream has the
   default `write_all_gives` (`⊤`), so nothing about the bytes reaches `ls_refs`'s
   caller.
4. **A functional spec of the response.** That the refs are the response's ref lines in
   order, one `RemoteRef` per line, with the symref target and peeled id each line
   names. The parser could carry this as a total spec today
   (`ls_refs_response_within` over a byte list), but `Remote::ls_refs` reads through a
   generic `Read`, whose `read_gives` is the default `⊤`, so no contract can name the
   bytes it read. It would need a `Read` with a defined `read_gives` (or a recorded
   transcript in ghost state), and `Connector::connect` is itself `#[unconfined]`.

With 1 and 2 this crate could state bounds and well-formedness of what it lists from
the remote's own contract; with 4, `specs.wanted` would be stated over the server's
bytes.

## Size

The crate is 2,170 lines of library `.rt` (1,752 that are neither blank nor comments),
375 of spec, 1,135 of proof and 2,392 of tests. The library is above the thousand
lines `CONVENTIONS.md` asks for. If it grows, split the total core (`names`, `choose`,
`text`, `merge_count`) from the IO shell.
