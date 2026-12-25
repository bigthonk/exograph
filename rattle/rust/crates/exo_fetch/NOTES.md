# exo_fetch

Clones and fetches bare mirrors for `exograph sync` (issue #7). The Rust
reference does this with system git in `src/git/mirror.rs`: `Mirror::ensure`
(`git clone --bare --no-local`, then the remote's notes) and `Mirror::fetch_tracking`
(`git fetch --prune` of branches, tags and notes, tracked refs elsewhere on their own
refspecs). The tests compare complete SHA-1 mirrors with Git itself.

## System Git adapter (issue #348)

The Cargo-only `exo_platform` crate implements `Git` for listing refs and transferring objects.
`sync_with_git` uses the same temporary clone directory, layout checks, ref
selection, pack merging and publication as the in-process implementation.
`git ls-remote --symref` supplies the listing for sync and polling. A fetch
replaces the mirror's config with the minimal bare config before running Git
there. `git fetch --stdin` receives only missing object ids, without destination
refs, automatic tags, maintenance or a `FETCH_HEAD` write. Git writes into a
fresh object directory with the mirror's objects available as alternates.
A failed transfer leaves no pack for a retry to mistake
for a connected history. A successful transfer supplies a self-contained pack
to the same indexing and connectivity checks as smart HTTP. Both transports
require complete SHA-1 history, UTF-8 ref names and packs of at most 2 GiB.
An empty listing from Git gives no unborn branch name. A later fetch follows
the default branch once the remote advertises it.

Git downloads and indexes the pack on disk before the adapter enforces the
2 GiB limit. An oversized transfer can therefore use more disk and bandwidth
on each attempt. If a ref moves between listing and transfer, a server that no
longer serves the listed id can refuse it. The next sync lists refs again.
The indexer applies its usual retry delay.

## After a sync that was killed (issue #822)

Both ways of fetching first clear what a killed process left in the mirror
(`src/leftovers.rs`). The caller holds the root's sync lease, so no other exograph is
writing there. A git can be: 0.1.0 runs `git fetch --prune` in the same mirrors, under a
lease of its own.

- `packed-refs.lock`: `write_refs` makes it in every sync, and fails while it is there. A
  file that was left says nothing about who made it, and git keeps its own lock empty while
  it writes `packed-refs.new`. So a sync that finds the lock watches both files. When
  neither changes for 10 seconds, it removes them. While they change it waits, up to 60
  seconds, and then fails as before. A server that is asked to stop does not wait.
- `tmp_<file>_<process id>_<try>`: what `write_new` renames into place, for `HEAD`,
  `config`, a pack and its index. They never stopped a sync, but nothing removed them, a
  pack can be 2 GiB, and 101 of one process id would be the last (in a container every
  process can have the same id). They are removed at once.

Checked, and needing nothing: `<name>.cloning-<pid>` and `incoming-<pid>-<n>` are removed
by the next clone and the next transfer; a pack whose index is missing is not read, and is
written again under the same name when the same pack comes again; an old `HEAD` or loose
refs beside a new `packed-refs` are put right by the next sync, which always writes all
three. A `.lock` of another file (`HEAD.lock`, `refs/**.lock`), which only git makes, stops
no sync here.

Limits: a git that is stopped, or whose disk stalls, for over 10 seconds while it holds the
lock is taken for dead. It then ends with an error or puts its own refs in place, and the
next sync writes the remote's again. A pack without an index that never comes again stays:
removing it could take the pack of a git that is about to write the index.

## In-process implementation

- `ensure(path, url, connector, tracked, options)`: nothing if `<path>/HEAD` exists;
  otherwise removes leftovers of an earlier clone that stopped (`<name>.cloning-*`),
  initialises `<name>.cloning-<pid>` as a bare repository, fetches into it and renames
  it into place. A failure removes it: no half mirror is left at `path`.
- `fetch(path, url, connector, tracked, options)`: lists the remote's refs
  (`exo_smart`, with `ref-prefix` for the kept namespaces and the tracked refs elsewhere),
  chooses what to keep (`refs/heads/`, `refs/tags/`, `refs/notes/` and each tracked
  full ref name elsewhere; `refs/pull/...` and the rest are dropped, as `--prune` drops
  them), asks for the objects the mirror lacks with up to 1000 of its ref tips as haves,
  and refuses ref names git would refuse (`exo_git::is_safe_ref_name`) or that come
  twice.
- The pack, at most `max_pack_bytes` (2 GiB), is indexed (`exo_pack`) and written as
  `objects/pack/pack-<sum>.pack` and `.idx` through temporary files and renames. Then
  every object the new refs reach is checked to be there (commits, trees, blobs, tags;
  gitlinks skipped), walking only objects of the new pack and stopping at objects the
  mirror already had. A failure removes the new pack and leaves the refs as they were.
- Refs are then written as git writes them: all of them in one new `packed-refs`
  (`# pack-refs with: peeled fully-peeled sorted`, a `^` line for each annotated tag,
  naming what it peels to as read from the objects; what the server says a tag peels
  to is not taken), through `packed-refs.lock` (created new, so a running git or a
  second fetch is refused) and a rename; then `HEAD`, then the loose refs are removed.
  `HEAD` follows the remote's default branch when the mirror has it (the reference's
  `point_head_at`); in a new clone of an empty repository it names the remote's unborn
  default branch. When cloning a detached HEAD the Cargo adapter prefers a
  matching branch, as `git clone --bare` does. Without a match, or in the
  in-process build, it uses the detached object. A fetch preserves the mirror's
  HEAD if the remote names no branch for it.
- Packs: each fetch that brings objects adds one, and `exo_git` reads at most 4096.
  Once a mirror has 50 (`merge_packs_at`, git's `gc.autoPackLimit`), the fetch first
  merges every pack but the largest, smallest first, up to half of `max_pack_bytes`
  together: their entries are joined into one pack (`exo_pack::concatenate`), indexed
  and written, then the old packs' `.idx`, `.rev` and `.bitmap` and `.pack` are
  removed, so every object stays readable throughout. A pack with a `.keep`,
  `.promisor` or `.mtimes` is left as it is. If the new pack cannot be read with the
  others, it is removed before the refs are touched.
- The mirror's layout is checked first: git must take it for a repository (the
  reference's `is_git_directory`: `objects` and `refs` directories, and `HEAD` a
  regular file holding `ref: refs/...` or an object id); no `commondir`, `gitdir` or
  `.git` (a linked
  worktree or a file pointing elsewhere); no `objects/info/alternates` (objects found
  through it would pass the connectivity check without being in the mirror; the
  reference refuses only a link there); no link at `config`, `HEAD`, `packed-refs` or
  `FETCH_HEAD`, among the entries of `objects` and `objects/pack`, or anywhere under
  `refs` (the reference's `find_link`, plus `objects/pack`); refs nested no deeper than
  the 64 directories `exo_git` reads; and the directories it writes must be
  directories.
- 8 Rattle tests (`cargo test -p exo_fetch --lib`):
  - A clone and then a fetch recorded against `git http-backend` behind exo_smart's
    `gen/server.py` (`gen/record.sh`, git 2.43.0): replayed into a mirror, the refs
    equal git's after `clone --bare` and `fetch --prune` (a moved branch, a deleted
    branch and tag, a new tag, HEAD moved), every object reads back, and each `^`
    line names what its tag peels to.
  - A cut pack changes nothing; the choice of refs (the server's peeled ids not taken,
    an unborn or detached HEAD); `packed-refs` text and writing; foreign entries and
    clone leftovers; a `HEAD` git would not take, links, an alternates file and refs
    nested too deep.
  - A `packed-refs.lock` that nothing writes under goes, empty or not, and one under which
    a file grows for longer than the quiet time is waited for; the end of the wait and a
    stop leave it; which temporary names go and which stay.
- 9 cargo-only tests (`tests/git.rs`, skipped without git): a connector that runs
  `git http-backend` as CGI for each request. A clone equals `git clone --bare` (refs
  and the peeled ids git reads from `packed-refs`) and passes `git fsck --strict`; a
  fetch follows new, moved and deleted refs with one new pack; a mirror git cloned
  (loose refs, `refs/pull`) is fetched into and loses the refs git's `--prune` would
  drop; a failed fetch or clone leaves nothing behind; `max_pack_bytes`; a foreign
  entry is refused; an empty repository clones with its unborn default branch as
  `git clone` does; with `merge_packs_at` 4, eight fetches keep the mirror at 4 packs
  or fewer, merging a pack git wrote that repeats objects, and `git fsck --strict`
  passes after each; a remote whose HEAD is detached at a commit no ref reaches clones
  with that HEAD and object, as `git clone --bare` gives them; a fetch waits for a real git
  that holds the lock, and gets over one that was killed while it held it.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- The in-process transport shares exo_smart's limits (no ssh, file or git URLs,
  protocol v0, SHA-256 or shallow clones).
- No reflogs, no `git gc`: merged packs keep deltas as they came and keep repeated
  objects, and unreachable objects are never pruned.
- A second `exograph sync` on the same root is kept out by the sync lock; a git process
  writing the mirror at the same time is refused by `packed-refs.lock` only if it holds
  that lock.
