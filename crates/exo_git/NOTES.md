# exo_git

A read-only reader of git repositories: object ids, loose objects, packs with deltas,
commits, trees, tags, refs, revisions, tree walks and diffs, commit walks. It replaces the
`gix` crate in the Rust reference (`src/git/mirror.rs`). Std only, no `unsafe`, no
recursion, no `mmap`. Depends on `exo_hash` (SHA-1, hex) and `exo_inflate` (zlib).

## What the server needs from git

Every in-process git read of the reference goes through `Mirror` in `src/git/mirror.rs`
(`src/history` and the rest call `Mirror`, never `gix`). The network and every write go
through the system `git` binary and are not this crate's business.

| Reference (`Mirror::`) | What it needs | Here |
|---|---|---|
| `open` | open a bare mirror, no user or system config; refuse SHA-256 with a message that says so | `Repo::open` |
| `object_format` | SHA-1 or SHA-256 | `Repo::hash_kind` (always SHA-1 today) |
| `head_branch` | the branch `HEAD` names (the reference reads the file itself) | `Repo::head` |
| `resolve_ref` | `HEAD` or a name by git's lookup rules, to (full name, commit), tags peeled | `Repo::resolve_ref` |
| `point_head_at` | does a ref exist | `Repo::read_ref` / `find_ref` |
| `resolve_rev` | what a user typed, to a commit | `Repo::resolve_rev`, `Repo::rev_parse` |
| `has_commit` | kind of an object from its header | `Repo::has_commit`, `object_header` |
| `commit` | tree, parents, author and committer (name, email, seconds), message | `Repo::commit`, `parse_signature` |
| `blob`, `blob_size` | content; size from the header alone | `Repo::blob`, `Repo::blob_size` |
| `tree` | every file of a commit: path, mode, blob id; bounded against "git bombs" | `Repo::list_files` |
| `entry_at` | one path in a commit's tree | `Repo::entry_at` |
| `first_parent_chain` | first parents from a head back to a stop commit | `Repo::first_parent_chain` |
| `reachable` | commits reachable from tips and not from hidden ones, newest first | `Repo::ancestry` |
| `is_ancestor` | `merge-base --is-ancestor` | `Repo::is_ancestor` |
| `changes`, `diff_commits` | tree-to-tree diff: A/M/D/T rows, no renames | `Repo::changes`, `diff_commits`, `diff_trees` |
| `note` | `entry_at` on the notes ref's commit at `<hex>`, `xx/<rest>`, `xx/yy/<rest>`, then `blob` | compose `resolve_ref` + `entry_at` + `blob` |
| `blame`, `blame_since` | `gix` blame; walks by commit time, `entry_at`, `blob` | **not here** (needs line diff) |
| `diff_lines` | histogram line diff of two blobs | **not here** |
| `is_binary` | a NUL in the first bytes | not git; belongs with the line diff |

`gix::date::Time::now_local_or_utc` in `src/util.rs` is a clock and time zone, not git.

The reference refuses a mirror that holds `commondir`, `.git` or `gitdir`, so it never
follows a `.git` file; this reader refuses them too (`Unsupported`). `gix` reads
`objects/info/alternates` and the reference only checks that file is not a link, so
alternates are followed here.

## Done

1. **Ids and discovery** (`id.rs`, `repo.rs`). `Oid` is 32 bytes and a `HashKind`, so
   SHA-256 ids already parse, print and compare; `Prefix` is an abbreviation of 4 to 64
   hex digits. `Repo::open` takes a bare repository, a git directory, or a working tree
   whose `.git` is a directory; it looks at no directory above. Refused with
   `Unsupported`: `objectformat = sha256` (the reference's message), `refstorage =
   reftable`, a `.git` file, a `commondir` file. Alternates are followed breadth first,
   relative paths against the objects directory that names them, cycles ended by
   comparing normalized text, at most `max_alternates`.
2. **Loose objects** (`loose.rs`, `odb.rs`): read, inflate, `kind size\0` header, size
   checked; `read_object_verified` hashes the content and compares with the id.
3. **Packs** (`index.rs`, `pack.rs`, `odb.rs`): index v2 (fanout, ids, CRC, 32-bit and
   64-bit offsets), binary search inside the fanout bucket, abbreviation lookup with
   ambiguity across packs and loose objects; entry headers; whole objects; OFS_DELTA and
   REF_DELTA (base in the same pack, another pack, or loose); chains followed in a loop
   to `max_delta_depth`, holding at most `max_chain_bytes` of deltas; a first-in
   first-out cache of delta bases (`cache_entries`, `cache_bytes`); any number of packs
   up to `max_packs`. Pack bytes are read with seek and read: the index's offsets are
   sorted once per pack, so an entry is exactly the bytes up to the next entry. Packs
   written after the reader opened are found when an object is missing or a pack file
   has gone.
4. **Objects** (`object.rs`): commits (tree, parents, author and committer with time
   and zone in minutes, `encoding`, other headers such as `gpgsig` and `mergetag` with
   their continuation lines, message), trees (mode, name, id, in stored order), tags
   (target, kind, name, tagger, message; `peel_tags`, `peel_to_commit`,
   `peel_to_tree`), blobs.
5. **Refs** (`refs.rs`, `refstore.rs`): `HEAD` symbolic, detached and unborn; loose refs;
   `packed-refs` with peeled lines (parsed again only when the file changed: its
   stamp, `stamp.rs`, or its bytes while that stamp is too young to answer for them); symbolic refs to `max_symref_depth`; git's short-name rules; a listing.
6. **Revisions** (`rev.rs`), see below.
7. **Tree walks** (`walk.rs`): path lookup, recursive listing, tree-to-tree diff.
8. **Commit walks** (`walk.rs`): first-parent chain with a stop commit, ancestry by
   commit time with hidden commits, `is_ancestor`; each bounded by the caller's limit.

### Revision forms

```text
rev    := base suffix*
base   := "@" | full id | ref name | <anything>-g<abbreviation> | abbreviation
suffix := "~" [n] | "^" [n] | "^{}" | "^{commit}" | "^{tree}" | "^{tag}" | "^{blob}" | "^{object}"
```

A base is tried in that order, as git does. Ref names follow git's rules: the name
itself when it is under `refs/` or a root name of capitals (`HEAD`, `FETCH_HEAD`), then
`refs/<n>`, `refs/tags/<n>`, `refs/heads/<n>`, `refs/remotes/<n>`,
`refs/remotes/<n>/HEAD`. Hex is taken in either case. `Repo::resolve_rev` is the
reference's `resolve_rev` on top: trimmed, a lowercase full id must be a commit or a
tag that leads to one, fewer than 7 hex digits name a commit only when a ref has that
name, and the answer is peeled to a commit.

`Unsupported`: reflog forms (`@{1}`, `@{upstream}`, `@{-1}`), searches (`:/text`,
`^{/text}`), `rev:path`, `:path`, ranges. `gix`'s `rev_parse_single` reads those
(ranges aside); nothing in the reference's tests or contract uses them.

## Not done, and what each needs

- **Line diff** (`diff_lines`, histogram): a pure crate over two byte slices (split into
  lines, intern them, histogram diff with a Myers fallback), and `is_binary`.
- **Blame**: the line diff, plus this crate's walk by commit time, `entry_at` and `blob`.
  The reference's `blame_since` budget ports directly onto `Repo`.
- **Pack index version 1**: refused as `Unsupported`. A second layout in `index.rs`
  (no magic, 24-byte entries of offset and id after the fanout).
- **multi-pack-index**: ignored, which is correct while every pack keeps its `.idx`
  (git keeps them). Reading it needs the chunk table (`OIDF`, `OIDL`, `OOFF`, `LOFF`,
  `PNAM`) and gives one binary search in place of one per pack.
- **commit-graph**: ignored. Reading `objects/info/commit-graph` (`OIDF`, `OIDL`,
  `CDAT`, `EDGE`) would give parents, time and generation numbers without inflating
  commits, and let `is_ancestor` stop at the ancestor's generation.
- **reftable**: refused. Needs the block format (ref blocks, restart points, index,
  varints) and the `tables.list` stack.
- **Shallow clones**: `shallow` is not read, so a walk that reaches a cut ends in
  `NotFound` on the wanted side (a missing commit on the hidden side is ignored).
  Needs the file's ids treated as commits without parents.
- **Partial clones**: a promised object is `NotFound`. Needs `extensions.partialclone`
  and `.promisor` packs recognised so "promised" can be told from "missing".
- **SHA-256 repositories**: refused. `Oid`, `Prefix`, the index and the entry parsers
  already take a `HashKind`; what is left is `hash_object` with `exo_hash::Sha256`,
  passing the kind from `check_config` to `Odb::open`, and fixtures.
- **Writing objects and refs**: the reference writes through system git. A loose write
  is `compress_to_vec` of header and body to a temporary file and a rename; refs need
  lock files.
- **Replacement refs and grafts** (`refs/replace/*`): not applied. A mirror fetches only
  heads, tags and notes, so it has none.
- **Quoted paths in `alternates`** are skipped.
- **The mirror's layout check** (`check_layout`: no links under `refs` and `objects`)
  is the mirror crate's; this reader follows whatever the file system gives it.

## Public API

```rust
pub enum Error { Io, NotFound, Ambiguous, Corrupt, TooLarge, Limit, Unsupported }  // each (String)
pub struct Limits { .. }            // Limits::DEFAULT; every size, depth and count below

pub enum HashKind { Sha1, Sha256 }  // byte_len, hex_len, name
pub enum Kind { Commit, Tree, Blob, Tag }          // name, from_name
pub struct Oid;                     // from_hex, from_hex_bytes, from_bytes, from_sha1, as_bytes, to_hex, kind; Ord, Hash, Display
pub struct Prefix;                  // from_hex (4..=64 digits), hex_len, to_hex, cmp_id, matches

// Pure parsers over bytes.
pub fn parse_loose_header(&[u8]) -> Result<(Kind, u64, usize)>
pub fn parse_loose(&[u8]) -> Result<(Kind, &[u8])>
pub fn hash_object(Kind, &[u8]) -> Oid
pub fn loose_path(&Oid) -> (String, String)
pub struct Index;                   // parse(Vec<u8>, HashKind), count, oid_at, crc_at, offset_at, find,
                                    // find_prefix, pack_checksum, sorted_offsets
pub fn parse_pack_header(&[u8]) -> Result<u32>
pub fn parse_entry_header(&[u8], HashKind) -> Result<EntryHeader>   // EntryKind::{Base, OfsDelta, RefDelta}
pub fn delta_sizes(&[u8]) -> Result<DeltaSizes>
pub fn apply_delta(base: &[u8], delta: &[u8], max_result: u64) -> Result<Vec<u8>>
pub fn parse_commit(&[u8]) -> Result<Commit>       // tree, parents, author, committer (raw), encoding, extra, message
pub fn parse_signature(&[u8]) -> Option<Signature> // name, email, time, tz_minutes
pub fn parse_tree(&[u8], HashKind) -> Result<Vec<TreeEntry>>        // name, mode, oid; is_tree, is_gitlink, ...
pub fn parse_tag(&[u8]) -> Result<Tag>
pub fn parse_ref_file(&[u8]) -> Result<RefValue>   // Direct(Oid) | Symbolic(String)
pub fn parse_packed_refs(&[u8]) -> Result<Vec<PackedRef>>
pub fn is_safe_ref_name(&str) -> bool
pub fn ref_candidates(&str) -> Vec<String>

// IO. Every read takes &mut self (open files and a cache, no interior mutability).
pub struct Odb;   // open(objects_dir, HashKind, Limits), read, read_verified, header, contains,
                  // find_prefix, refresh, pack_count
pub struct Repo;
  Repo::open(&Path) / open_with(&Path, Limits)
  git_dir, is_bare, hash_kind, limits, odb, refresh
  read_object, read_object_verified -> Result<(Kind, Vec<u8>)>
  object_header -> Result<Option<(Kind, u64)>>;  has_commit -> bool
  commit, tree, tag, blob, blob_size
  peel_tags -> (Oid, Kind);  peel_to_commit;  peel_to_tree;  find_prefix(&Prefix) -> Result<Oid>
  head -> Head::{Branch { name, target }, Detached};  read_ref;  ref_target;  find_ref
  resolve_ref(&str) -> Result<(String, Oid)>;  list_refs(prefix) -> Vec<(String, Oid)>
  rev_parse(&str) -> Result<Oid>;  resolve_rev(&str) -> Result<Oid>
  tree_entry_at(tree, path) / entry_at(commit, path) -> Result<Option<TreeEntry>>
  list_tree(tree) / list_files(commit) -> Result<TreeListing>       // FileEntry { path, mode, oid }
  diff_trees(old, new, skip_gitlinks) / diff_commits / changes -> Result<Vec<Change>>
  first_parent_chain(head, stop, limit) -> FirstParentChain { commits, reached_stop, truncated }
  ancestry(tips, hidden, limit) -> CommitWalk { commits, truncated }
  is_ancestor(ancestor, tip, limit) -> Result<bool>
```

## Differences from the Rust reference

- **Reads take `&mut self`.** `gix` hides its caches behind `&self`.
- **Paths, names and messages are bytes.** The reference's lossy UTF-8, its skipping of
  paths that are not UTF-8 and its count of submodules are the mirror layer's, over
  `TreeListing` (which lists submodule entries, mode 0160000) and `Change`.
- **`entry_at` returns directories and submodules too**; the reference answers `None`
  for both. The caller checks `is_tree` and `is_gitlink`.
- **Tree bounds.** The reference measures a tree before expanding it and answers
  `not_indexed`; here a listing or diff counts entries and path bytes as it reads and
  stops with `TooLarge` at the same limits (2,000,000 entries, 256 MiB of paths, twice
  that for a diff). Work is bounded either way; the bomb is found later here.
- **`TypeChanged`** is any change of the mode's type bits. With `skip_gitlinks` that is
  the reference's rule (file against symbolic link).
- **Abbreviations**: two objects sharing an abbreviation are `Ambiguous` whatever their
  kinds; git prefers a commit when the revision asks for one (`abc^{commit}`, `abc~1`).
  The reference turns every failure into `not_found`; here `Ambiguous`, `Limit` and
  `Corrupt` stay what they are for the caller to map.
- **`ancestry`** follows git's rule for hidden commits (a queue by commit time, five
  hidden commits of slack once nothing wanted is queued). With clocks that ran far
  backwards a commit can be listed that a hidden one reaches. Whether `gix` differs
  there was not checked.
- **`is_ancestor`** is a plain walk from the tip with a limit; the reference asks `gix`
  for a merge base and keeps answers in a process-wide cache.
- **SHA-1 without collision detection**, as `exo_hash` notes. Reads do not hash by
  default (nor does `gix`); `read_object_verified` does.
- **Commit parsing** asks for `tree` first and for `author` and `committer`, in any
  order after it. A signature whose time or zone cannot be read has 0 there, as in the
  reference; one without `<...>` is `None` (the reference: empty name and email, 0).
- **Loose objects** must be one whole zlib stream. `blob_size` of a loose object
  inflates it (`exo_inflate` cannot stop after the header); a packed one costs its
  entry headers, and one delta when it is deltified.
- **`packed-refs` entries whose name is not UTF-8 are left out.**

## Tests

38 tests, `cargo test -p exo_git` clean, no warnings.

- `tests/git.rs` (12). **cargo only**: they build repositories with the system `git`
  through `std::process::Command`, which Rattle cannot do. It is a cargo integration
  test outside `src/`, so Rattle never reads it (until 2026-12-19 it was
  `src/tests_git.rs`). Covered: a loose-only repository; after `git gc --aggressive` (OFS
  deltas, packed refs with peeled entries); `repack` with
  `repack.useDeltaBaseOffset=false` (REF deltas); two packs plus loose objects plus a
  loose ref over a packed one; annotated tags and tags of tags; a merge; a tree eight
  directories deep; a link, an executable, binary content, a file that becomes a
  directory; a commit with `gpgsig` and `encoding`; abbreviations two objects share;
  submodule entries; alternates; unborn and detached `HEAD`; packs and refs written
  after the reader opened; SHA-256 and linked worktrees refused. Every object's kind,
  size and content is compared with `git cat-file --batch`, listings with `git ls-tree
  -r`, first-parent chains with `git rev-list --first-parent`, ancestry with `git
  rev-list A ^B` for every pair of refs, `is_ancestor` with `git merge-base`, diffs
  with `git diff-tree -r --raw`, revisions with `git rev-parse`.
- `the_repository_this_crate_lives_in` (in `tests/git.rs`) reads the real repository
  read-only: the 869 objects reachable from `HEAD` (29 MB) against `git cat-file
  --batch` with each id checked by hashing, every commit's listing against `git ls-tree
  -r`, its changes against `git diff-tree`, and both walks against `git rev-list`.
- `tests_pure.rs` (15): no process, no file. Bytes git wrote, embedded in `fixtures.rs`
  as hex literals (a pack of 9 objects with one OFS delta, its index, a loose object
  file, `packed-refs`), and bytes written by hand.
- `tests_hostile.rs` (13): no process; repositories are written with plain file writes
  from parts (`testkit.rs` builds packs and indexes). Truncated packs (every length),
  bad fanouts, offsets past the end and into the header, 64-bit offset tables, deltas
  with out-of-range copies, REF_DELTA cycles, missing bases, declared sizes up to 2^60,
  one damaged byte at every position of a pack and its index, 28,000 mutated inputs to
  the parsers, malformed and 3000-deep trees, a "git bomb", broken histories, refs that
  would leave the git directory, clocks that ran backwards, a `packed-refs` that keeps its
  length and time, and when a stamp is settled.

`testkit.rs` uses `std::process::id` and `std::env::temp_dir` for directory names and
test code uses iterator adaptors freely; both were found in Rattle's library by name.

## Std APIs and Rattle

Searched by name in `rattle/library/{core,alloc,std}/src` (`find -L ... | xargs grep`;
plain `grep -r` does not follow that tree's links and reports nothing). Everything the
library code uses was found by name; signatures were not compared, so the first Rattle
build may still object. Used: `fs::File::open`, `File::metadata`, `Read::read`,
`Seek::seek`, `SeekFrom::Start`, `fs::read_dir`, `DirEntry::{file_name, file_type,
path}`, `fs::metadata`, `Metadata::{is_file, is_dir, len}`, `MetadataExt::{mtime,
mtime_nsec, ctime, ctime_nsec, dev, ino}`, `SystemTime::{now, duration_since}`, `io::ErrorKind::{NotFound, NotADirectory, Interrupted}`, `Path::{join,
display, to_str, to_path_buf}`, `HashMap`, `HashSet`, `BinaryHeap`, `Vec::{sort,
sort_by, sort_unstable, dedup, binary_search, swap_remove, remove, extend_from_slice}`,
`slice::{get, get_mut, split, split_first, split_last, strip_prefix, contains}`,
`str::{rfind, strip_prefix, strip_suffix, trim, trim_end_matches, split,
to_ascii_lowercase}`, `mem::{swap, take}`, `checked_*`, `saturating_*`, `try_from`.

Not found, or avoided on purpose:

- `mmap`: not in Rattle. Packs are read by seek and read, one entry at a time.
- Starting a process: tests only, and only in `tests/git.rs`, a cargo integration test
  that Rattle never reads.
- `usize::is_multiple_of` (it exists, `library/core/src/num/unsigned/dividing.rt:143`)
  and `if let` chains (clippy asks for both): written as `%`
  and nested `if`. Those clippy warnings are left standing.
- `RefCell`/`Cell`, `dyn`, recursion, closures that capture `&mut`: none in the library
  code. Match guards: none. Iterator chains only where they are one adaptor long.
- `fs::canonicalize` is not used: alternates are compared after a normalization of the
  text written here.
- Needed from a sibling: a way to inflate only the first bytes of a zlib stream
  (`exo_inflate` has none), which would let `object_header` of a loose object, and of a
  delta, stop after the header.

## Properties to prove first

1. **The pure parsers are total**: `parse_entry_header`, `delta_sizes`, `apply_delta`,
   `Index::parse` and its accessors, `parse_tree`, `parse_commit`, `parse_tag`,
   `parse_signature`, `parse_packed_refs`, `parse_ref_file`, `parse_loose`. Every index
   goes through `get` or follows a comparison with the length.
2. **`apply_delta`**: on `Ok(out)`, `out.len()` equals the declared result and is at
   most `max_result`; every copy lay inside `base`; `out` is the concatenation the
   instructions denote. No allocation passes `max_result` plus one instruction.
3. **`Index`**: after `parse`, for every `i < count` the id, CRC and 32-bit offset are
   inside the data (the length check is exactly this); `find(id) = Some(i)` implies
   `oid_at(i) = id`; when the table is sorted, `find` is `Some` exactly for the ids in
   it; `find_prefix` adds only matching ids and never more than `max`.
4. **`sorted_offsets`**: strictly ascending inside `[12, data_end)`. From it: an entry's
   length is positive and its read ends at or before `data_end`.
5. **Delta chains end**: each turn of the loop in `Odb::read_at` adds one delta and the
   count is bounded by `max_delta_depth`; an OFS base lies strictly before its delta.
6. **Ids**: `from_hex(to_hex(x)) = x`; `as_bytes` has the hash's length;
   `Prefix::matches(id)` exactly when `id`'s hex starts with the prefix's; `cmp_id` is
   monotone in the id, which the lower-bound search in `find_prefix` rests on.
7. **`is_safe_ref_name(n)`** implies no part of `n` is empty, `.` or `..` and `n` is
   relative: `git_dir.join(n)` stays under the git directory.
8. **Walks end**: `list_tree` and `diff_trees` spend budget on every tree read and stop
   at the limit; `ancestry` queues a commit at most twice (once per flag), so at most
   twice the commits are read, and never more than `limit`; `first_parent_chain` lists
   at most `limit`.
9. `hash_object(kind, body) = sha1("<kind> <len>\0" ++ body)`, and `parse_loose` of
   that header and body gives them back.

## Where to split

3,800 lines without tests (3,140 of code). Each module is written to stand alone; the
split, in dependency order:

| Crate | Files | Code lines | Depends on |
|---|---|---|---|
| `exo_git_id` | `error.rs`, `id.rs` | 291 | `exo_hash` |
| `exo_git_pack` | `loose.rs`, `index.rs`, `pack.rs` (pure) | 471 | id, `exo_hash` |
| `exo_git_object` | `object.rs`, `refs.rs` (pure) | 501 | id |
| `exo_git_odb` | `io.rs`, `odb.rs` | 732 | id, pack, `exo_inflate` |
| `exo_git_repo` | `repo.rs`, `refstore.rs`, `rev.rs` | 616 | all above |
| `exo_git_walk` | `walk.rs` | 487 | repo |

The first three hold everything worth proving and no IO. `refstore.rs`, `rev.rs` and
`walk.rs` are `impl Repo` blocks that reach `pub(crate)` fields (`git_dir`, `odb`,
`limits`, `packed`); on a split they become functions over `&mut Repo` with accessors.
`fixtures.rs` and `testkit.rs` go with the tests of pack and odb.
