# exo_tools

The eight tools of the contract (`search`, `read`, `symbol`, `map`, `history`, `links`,
`note_append`, `status`) over the indexes of the sibling crates, behind `exo_cli`'s
seam (`ToolSource` / `ToolSet`), and `sync`, which writes those indexes. A port of the
reference's `src/mcp/tools/*.rs`, `src/mcp/{support,cursor,readset,views}.rs` and the
`sync` of `src/store/indexer.rs`, fetching through `exo_fetch`.

`exo_tools::Source` is the `ToolSource`; it opens one `Tools` per session and answers
`sync` (`ToolSource::sync`). The crate `exograph` is the three-line program around it.

## What is wired to what

| Piece | File | Uses |
|---|---|---|
| the seam, one call from validation to read set | `lib.rs` (`Source`, `Tools`, `Ctx`) | exo_cli (`ToolSet`, `fit::fit_or_size`), exo_mcp (`ToolError`, `CallContext`) |
| where the index lives; a repository opened for reading | `store.rs` (`RepoView`, `Views`, `RepoState`) | exo_git `Repo`, exo_code (`index_commit` through the facts cache, read only), exo_graph `decode`, exo_history `decode` + `Lookup`, exo_text `TrigramDir`, exo_search (`CodeIndex`, `RepoSource`) |
| the indexer of a server: the lease, polls, passes | `indexer.rs` (`start`, `Indexer`, `Background`) | `sync.rs`, `remote.rs`; `store::Lease` |
| commits of hosted writes, the end of writing | `commits.rs` (`start`, `Hosting`, `Pending`, `VaultGit`) | exo_write (`Root`, `RootState`, `WriteLock`), exo_notes `vaults_on_disk` |
| what the remotes were seen at; asking them | `remote.rs` (`RemoteState`, `record_sync`, `poll`, `Lister`, `asked`) | exo_smart (`Remote::ls_refs`), exo_git (`resolve_ref`, `head`) |
| `sync` | `sync.rs` | exo_code (`CacheDir`, `index_commit`, `build`), exo_graph `encode`, exo_search `sync_text_dir`, exo_history (`build`, `extend`, `encode`, `SyntaxExtractor`), exo_notes (`load_root`, `World::index`, `codec::encode`) |
| the notes of a session | `notes.rs` (`NotesState`) | exo_notes (`codec::decode`, `load_root`, `Snapshot::bind`), exo_write (`Root`, `walk_notes`) |
| arguments, `resolved`, `When` arguments, paging | `call.rs`, `support.rs` | exo_history (`resolve_when`, `WhenDate`), exo_git (`resolve_rev`, `is_ancestor`, `resolve_ref`) |
| cursors | `cursor.rs` | exo_hash (SHA-256), exo_json |
| Brain Inspector reads | `graph.rs`, `review.rs`, `activity.rs` | scoped notes and repository views, cursor paging |
| Brain Inspector review actions | `triage.rs` | evidence reads and the same checked append path as the tools |
| the read set | `readset.rs` | exo_vault (`anchor::format_parts`), exo_write (`ReadSet`) |
| errors of the siblings as contract errors | `err.rs` | every sibling's error type |
| `status` | `status.rs` | exo_cli `status::run` for `server` and `author`; the state and remote files; `Gate::counts` |
| `read` | `read.rs`, `read/diff.rs` | exo_git (blobs, `entry_at`, `diff_commits`), exo_diff, exo_graph, exo_notes (`read::read`, `names::named`, `readset::anchors`) |
| `symbol` | `symbol.rs` | exo_graph (`definitions`, `walk`, `outline`, ...), blobs for signatures and edge text |
| `map` | `map.rs`, `map/{node,entry,owners}.rs` | exo_graph, exo_code, exo_history (`churn`, `owners`), exo_notes `citing` |
| `history` | `history.rs` | exo_history (`log`, `signals`, `blame`, `pickaxe`, `activity`), exo_search `Matcher` for regex pickaxe |
| `links` | `links.rs` | exo_notes (`links`, `links_walk`, `link_groups`, `link_groups_by_drift`, `line_texts`, `names`); exo_code `derive_xedges` for `package`, `schema`, `route` edges, their `text` read from the mirror |
| drift of anchors | `drift.rs` (`DriftEngine`, `DriftCache`) | exo_git (`entry_at`, `commit`, `has_commit`, `resolve_rev`), blobs, exo_code `detect_lang`, exo_syntax `extract`, exo_notes `drift` |
| `search` | `search.rs`, `search/{code,notes,commits}.rs` | exo_search (code; an in-memory index for `as_of` at a commit that is no head), exo_notes `search` (notes), exo_history + git messages with bm25 computed here (commits, diffs) |
| [correction cases](../../../../docs/guides/revision-cases.md) | `capture.rs`, `capture/graph.rs`, `cases.rs`, `cases/graph.rs`, `cases/reviews.rs` | exo_write `Observer`, exo_notes `World` and `Tables` for one opted-in vault; authorized paginated `GET /api/cases` reader, pre-change graph projection and separate review history |
| `note_append` | `note_append.rs` | exo_write `append_observed` with `GitSkeleton` (a new vault gets a `.git` via `exo_write::GitSkeleton`), `localtime::LocalClock`, `OsRandom` |
| the local date of a stamp | `localtime.rs` (`LocalClock`, `Zone`, `Posix`) | std only: `TZ`, `TZDIR`, the TZif files |
| an observation line as `read` and `search` serve it | `noteline.rs` | exo_notes `out::ObsLine`, `drift.rs` |

**One call** (`Tools::run`): the tool runs on a `Ctx` (root, config, caller, the
session's `Views`, `NotesState`, read set, session id, write count); its answer is
key-sorted and cut to 256 KiB with `exo_cli::fit` (the same functions `exo_cli` applies
afterwards, where they then change nothing); then the read set records what the cut
answer still names. The reference records after the cut too, which is why the cut is
done here and not left to `exo_cli`.

**Access.** Every note leaves through an `exo_notes::Gate` made from
`exo_access::reach(org, caller.chain)`; a session without a caller has the empty reach
and reads no note. `out::note_loc` takes only the gate's `NoteLoc`, which nothing
outside `exo_notes::gate` can make. Code is read only from repositories of
`exograph.toml` (`Views::repo` refuses any other id with `not_found`), which is the
reference's rule: it does not limit code by caller either.

For hosted MCP, the gate uses the people and agents checked for this request.
That check is independent of the notes cache. An identity edit alone leaves a
cached index in place, so an implicit author's kind can still reflect the config
used to build the index.

## The index on disk

```text
<root>/mirrors/<repo id>.git                          the bare repository; never written here
<root>/index/rattle-v1/
    sync.lock                                         the indexer lease (flock): held by `sync` for its run, by a server while it serves
    repos/<repo id>/state                             indexed heads in tracked order, counts, max_text_bytes, rules version
    repos/<repo id>/remote                            which URL it is of (`source`, the SHA-256 of the URL), what that remote was last seen at, and the last failure (`lag_seconds`)
    repos/<repo id>/blobs                             the contents of all tracked trees (for new/removed counts)
    repos/<repo id>/facts/r<rules>/..                 exo_code's cache: one record per content
    repos/<repo id>/refs/<16 hex>/graph-<commit>      exo_graph::encode
    repos/<repo id>/refs/<16 hex>/history-<commit>    exo_history::encode (one index per tracked ref)
    repos/<repo id>/refs/<16 hex>/text-<commit>/      exo_text trigram runs
    vault/index                                       exo_notes::codec::encode
    vault/stamp                                       the vault files the index was built from, the SHA-256 of those too fresh for their stamp to answer for them, and that index's length and SHA-256
```

`<16 hex>` starts the SHA-256 of the full ref name. It sits beside the reference's
`index/catalog-v1.sqlite` and `index/shards/` without touching them, so one root can be
served by both programs (the differential harness does exactly that).

**Atomicity.** Files that a head names carry its commit in their name and are written
before `state`, which is replaced by rename; old files are swept after. A reader sees a
repository wholly at its old heads or wholly at its new ones. A reader that loaded the
old state just before the sweep can find a file gone: it answers `not_indexed` once,
and the next call re-reads `state`. The notes index and its stamp are two files. The
stamp names its index by digest, and a session that finds another index beside it builds
the notes index in memory. `rm -rf index/` under a running server takes the lease file
too, so until the server's next tick it and a new `sync` can both write there; for the
same reason a temporary name holds the process id (a process killed while writing the
notes index leaves one such file, until `index/` is deleted). The indexer writes the pair again when the
lengths differ. It does not read the index on every tick, so another index of the same
length stays until the vaults are next indexed, and sessions build theirs in memory until
then.

**Whether a file changed.** The server looks at the vaults before each call and at
every tick of the indexer, and reads no file that cannot have changed. `exo_git`'s
`FileStamp` has a file's length, modification and change times, device and inode: no
program can put a change time back, and a file renamed into place has another inode.
Two writes within one tick of the file system's clock still leave one stamp. So a stamp
answers for a file's bytes only when both its times were more than 3 whole seconds old
at the look (`is_settled`, the rule of git's index). Until then a note, an author record
or a write log is read again at each look and compared by SHA-256, for the last time at
the first look that finds it settled, or 3 seconds after the process first met the
stamp, for times that lie ahead of its clock. `vault/stamp` keeps the digests of the
files that were that fresh when the index was built, for a note that of the very bytes
that were indexed. A session that starts reads every note anyway, and
compares their checksums with the index it loads: it builds its own when one differs,
whatever the stamp says. `packed-refs` (`exo_git`) goes by the same rule. An open
view goes by the stamp of its state file and compares the heads as well: every build
writes that file anew and renames it into place, so it never changes under its inode.

What is left: a running server on a file system that keeps no change time does not
see an edit of the same length whose modification time is put back, once the file is
settled, and neither does one on a network file system whose clock is more than 2 seconds behind
the server's see a second write in one tick. And what is changed and put back within one tick, just while the index is built, stays
indexed as it was in between until the vaults are indexed again, when it is an author
record, a write log, or a folder of old notes that another took the place of. Notes
themselves are checked. To cover the folder, each write would have every note beside it
read again.

**After one append.** Keep the same `exograph serve` session open and use
`search`, `read` or `links` as usual. A separate `exograph call` starts cold.
Before the next sync the session still walks the vaults, reads the logs and
author records and builds a complete index in memory. It opens each note to
check access. It can reuse the current snapshot's bytes at the same vault and
path when the open file has the same device, inode, length, modification and
change times, with a nonzero inode and positive change time. Both reads must
start with settled times. A note first read while young needs another body
read on the next rebuild. The clock and file system limitations above apply.
A new stored index still has to match every document checksum.

The session keeps stamps for up to 131,072 documents in vault and path order.
It reads later documents normally and retains no earlier snapshots. An
incomplete walk, an unreadable or oversized note during a rebuild, or a failed
checksum check sends the session through the full loader. Check `status` for
`vault.skipped` before treating a missing result as evidence of absence.
The usual vault gates apply to every answer.

On Linux, from the repository root, run
`python3 rattle/rust/crates/exo_tools/tests/refresh.py rattle/rust/target/release/exograph`
after a release build. Add `--baseline` for a build without reuse. This uses
the synthetic `eval/memory_scale` vault and two readers with the indexer
lease held. It prints each reader's first search after the append (milliseconds,
process peak RSS in KiB, read calls and bytes including the stamp), then checks
search and outgoing links against a clean rebuild. Add `--young` to skip
the wait for timestamps to settle. The counters include cached reads and
EOF checks. They cannot measure physical disk traffic.

**Incremental.** A second `sync` with nothing moved reads only refs and `state`
(7 ms on the test root). When a head moves: contents already in the facts cache are
not read again; the text index of the new head starts as a copy of the old head's and
takes one new run; the history index is `extend`ed from the old head's file. The inputs
of a commit (file list and facts) are not stored: a session rebuilds them from the tree
and the facts cache on first use of a head (`RepoView::load_code`), with a cache that
never writes.

**Modes.** The index is open to the server's user only, as the reference's is
(`docs/CONTRACT.md`, section 1 and row 88): every directory made under `index/` is
made 0700 and every file 0600, the lock file and the temporary files too, and no
umask makes them wider. A umask that takes bits from the owner (0200, say) still
takes them, as it does in the reference. A file is written under its temporary name
with `O_EXCL`, after what a stopped run left under that name is removed, so it never
takes the mode of an older file and is never opened through a link. After a creation
that fails a call cleans nothing up: what is under the name then is not its own. The
copies of a head's text runs are new files (`copy_private`, which leaves what is
there already, and removes the file of a copy that fails part way if it can):
`fs::copy` would give them the mode of their source. `exo_code` (the facts cache), `exo_text` (the runs and `CURRENT`) and
`exo_search` (the text directory) do the same for what they make.

A directory or a file that is there already keeps its mode until a file is rewritten,
as section 1 says, and the mode of nothing is ever changed: not the vaults, the
mirrors, the config or the root, and not an `index/` that exists. Mirrors hold code
only, and the reference leaves them to the umask too. So an index made by an earlier,
unreleased build of this rewrite keeps its old modes (0755 and 0644 under umask 022),
and the files written into it from now on are 0600. With no server running, remove
`index/`: it is rebuilt private.

Two things differ from the reference and from row 88. The reference's lock file is
left to the umask (inside its 0700 `index/`). And the temporary names here are not
random: `write_replacing` uses `<name>.<process id>.tmp` (above), the facts cache and
the text runs `<name>.tmp`. They are made with `O_EXCL`. The lease keeps two writers
from one name. Two that both think they hold it (the owner removed `index/` under
one) shared a `<name>.tmp` before this, and still do: one may fail, remove the
other's temporary file after a failed write, or rename what the other has not
finished, which the checksums of the cache and of the runs catch. Before, both wrote
into one file, and a save to the cache that failed removed it (the writer of the text
runs removed nothing, as now).

## Missing and stale indexes (the decisions)

| Situation | Answer | Reference |
|---|---|---|
| repository not in the config | `not_found` "no such repository: X" | same |
| no mirror | `not_indexed` "repository X has not been fetched yet" | same |
| mirror, no state file (or one of another version, or damaged) | `not_indexed` "repository X has not been indexed yet" | same |
| state with no head | `not_indexed` "repository X has no indexed ref yet" | same |
| mirror moved since the last sync | tools answer from the **indexed** head; a commit the mirror has and no index holds resolves through `tracked_ref_reaching` as in the reference | same |
| an index file of a head missing or unreadable | `not_indexed` "the index of repository X cannot be read (...); run `exograph sync`" | the reference deletes and rebuilds a damaged shard when it is the indexer; a reader answers an error |
| `max_text_bytes` changed in the config | next sync rebuilds the repository's index, its history included, and reports its contents as new; also when the config then tracks no ref the mirror has, so that the index of the other limit does not stay | same idea (parser set / meta mismatch) |
| `exo_code::RULES_VERSION` differs from the state's | `not_indexed` "has not been indexed yet" until the next sync, which rebuilds | same idea |
| vault files changed since sync, or never synced | **the session builds the notes index in memory from the files as they are** and serves it; nothing is written | the reference reads its catalog as of the last sync and the files as they are now, and reports notes as unindexed before the first sync |

The last row is the one deliberate departure. exo_notes binds an index to the exact
bytes it was built from, so a stale index plus changed files would serve nothing for the
changed notes; building anew costs one parse of the vault and makes a `note_append`
visible to the session that wrote it. `status.vault` therefore counts the vault as it
is, and `search` never reports `unindexed.notes`.

## The indexer

A port of the reference's indexer thread (`src/mcp/server.rs`) and of the poller's part
of its catalog (`poll_remotes_except`, the `state` columns of `repo_ref`, the
`sync_error:` rows), issue #8.

- **The lease** is `store::Lease`, an exclusive `flock` on `index/rattle-v1/sync.lock`,
  the file `sync` already locked. `exo_cli` calls `Source::start_serving` before a
  server opens its first session: it takes the lease when it is free (the process is
  then the `indexer`: the `serving` line, `status.server.role`) and starts the indexer
  thread (`indexer::start`). `exograph sync` cannot take it while a server holds it and
  is refused in the reference's words since it has `exograph repo` (contract row 105,
  `sync::lease_held`): "another exograph process is indexing this root (it holds
  index/rattle-v1/sync.lock), so nothing was synced here. If that is a running server,
  there is no need to: it takes up a change of exograph.toml within seconds, ...".
  The lease is asked for before `--repo` is looked up, as in the reference, so beside
  a holder an id that is not configured is answered with the same refusal.
  `exograph call` never takes it. `Lease::still_held`
  compares the device and inode of the locked file with the path's: after
  `rm -rf index/` the holder gives the lease up and asks again, as the reference's does.
- **The loop** (`Indexer::tick`, every `[fetch] poll_seconds`, at most 5 s): without
  the lease, try to take it; with it, sync every repository and the vaults once (again
  at the pace of the poll until that works), then every `poll_seconds` ask the remotes
  (`remote::poll`) and sync the repositories that are behind (a pass that could not do
  all its work leaves a full pass owed, as the reference's `Indexer::poll` does), sync
  the first failing repository whose pause is over (`indexer::backoff_seconds`:
  `poll_seconds` times 2, 4, 8, ... up to 15 minutes, the poll itself counted as at
  most `LONGEST_POLL_SECONDS`, a year, as the reference clamps it; a failing
  repository is not polled), and index the vaults when a file in them changed
  ("Whether a file changed").
  Syncs fetch through `exo_fetch` as `exograph sync` does and log what the reference
  logs (`indexed <repo>: N ref(s) moved, M new file content(s)`, `could not sync ...`,
  `could not ask the remote of ...`, `took the indexer lease; ...`).
- **Following the config** (issue #329, contract row 104; the reference's
  `Indexer::follow_config`, `sync_changed` and `remove_unlisted_shards`). Every tick
  begins with `Follow::refresh` of `exo_cli`, which the process's sessions share: a
  changed `[[repo]]` list is in force from then on, and a file that cannot be used
  leaves the last good list (logged once: "exograph.toml changed and cannot be used, so
  the last good one stays in force: ...", then "exograph.toml can be used again"). The
  lease holder syncs each repository the file added or changed at that tick, not at the
  next poll, and deletes the index of each one it no longer lists
  (`sync::remove_unlisted`; a mirror is never touched). What it deletes under
  `repos/<repo id>/` is what the indexer writes there and nothing else: the files
  `state`, `remote` and `blobs`, the temporary file one of them is written through
  (`state.<process id>.tmp`, the id in decimal digits; `sync::is_repo_file`), the
  directories `facts` and `refs` with all that is in them, and then the directories
  left empty. `facts` and `refs` are an index's only in a directory that holds one of
  those files (`sync::holds_an_index`): an id may have a segment of that name
  (`a/refs/x`), and under a directory with no such file the two names are segments
  like any other, which the pass goes through. Only a regular file counts, and only a
  regular file of those names is deleted: the indexer writes no other, so a link (or a
  socket, a device) named `state`, `remote` or `blobs` says nothing of the directory
  it is in and stays where it is. `state` goes first, then the two
  directories, then the other files (`sync::state_first`): what a deletion that was
  cut short leaves is then no index that a reader opens, and still has the files by
  which the next pass knows its directories and finishes it. Where `state` is the only
  such file (no index the indexer wrote: it writes `blobs` before `state`), it goes
  after the directories instead, so that the next pass finishes that deletion too.
  (Directories that a first
  sync left with no file beside them, because it ended before it wrote one, are not
  taken for an index and stay when their repository is dropped.) The lease is asked
  again (`sync::Holding`) before each file and each directory that goes, also inside
  `facts` and `refs`: after `rm -rf index/` what is at a path may be the next
  holder's. What is a symbolic link when its directory is listed is not followed, and
  neither is `repos` when it is a link itself: nothing is deleted through it, be it
  an index kept elsewhere or anything else. (A directory that
  is replaced by a link after it was listed would be: `index/` is its owner's alone,
  and who can do that there can delete the link's target as well.) `exograph sync`
  deletes them too, and when an index could not be deleted
  its report has the reference's `catalog_error` (the JSON key only then) and is not
  `ok`; the repositories were synced all the same. Nothing is deleted in a pass whose
  vaults could not be indexed, by `sync` or by a server: the reference's pass ends at
  that failure, before it deletes, so a repository that is listed again before a pass
  works still has its index, and the pass that works deletes. A pass over a new list
  that fails leaves a full pass owed, at the pace of the poll. Because it deletes, a process that
  has the lease does not index before it has found its list to be that of the file,
  twice with `CONFIG_SETTLE` between (`Indexer::confirm_lease`; the pause is
  `between_looks`, which a test replaces by an edit of the file): until then it gives
  the lease back at every tick and is a reader. A session closes the repositories the
  list no longer has before each call (`Views::keep_listed`) and opens a repository
  anew when its index has other heads, also under a state file of the same length and
  time (`Views::repo` asks `RepoView::is_current`, as the reference compares the
  heads). A view that outlived a sync still answers from what it had loaded of the
  index it opened, and so still says of a commit of that index which of its refs it is
  on; a part it had not loaded and that the sync swept is `not_indexed`, once
  ("Atomicity").
  `support::tracked_ref_reaching` asks `is_current` before and after it looks a commit
  up in what is on disk now, so that a commit only the replacement index holds is not
  put on a ref of the index before, nor an error of files that went away under the
  view reported as one of the index. No test makes those two interleave: it would need
  a hook between the two reads, and the function is checked by reading.
- **Which URL** (`remote.rs`, the `source` line of the remote file; the reference's
  `url` column of `repo`). The record says which URL it is of, as the SHA-256 of the
  URL: a URL can hold a password, and the line only has to tell one URL from another.
  It is one record, written in one rename, so what is known of a remote and which
  remote that was cannot disagree. A writer keeps of the record on disk only what is
  of the URL it asked (`RemoteState::of_url`, in `record_sync`, `poll_one` and the
  record of a poll that failed): what a record of another URL saw of the refs tells
  it nothing, and neither does what one saw that has no such line, which an earlier
  build wrote while the config may have said any URL. So the answers of one remote
  are never written down under the URL of another: not when the first contact with
  the new one fails, and not when the record changed while the remote was asked (the
  poll reads it again when the remote has answered, and applies the same rule). A
  failure is not of a URL: it is the repository's, as the reference keeps its
  `sync_error:<repository>` row through a change of the URL and clears only what the
  refs were seen at. It stays, with the time it began, also through a `sync
  --no-fetch` of the new URL, and `status` goes on saying since when. Three things
  end it, whichever URL the record was of: a fetch that worked, a remote that answered
  a poll, and a sync that indexed the mirror of a URL this build cannot fetch from
  (`unfetched`: it did what this build can, and says nothing of the remote).
  The record is written after the heads and best effort (`record_sync`), as it was
  before this change: when that write fails the old record stays, under its old URL,
  beside the heads of the new sync. While the config has the new URL, `status` shows
  none of the refs that record holds; a failure in it is the repository's and goes on
  counting, as above. Should the config go back to the old URL before a record is
  written, `status` shows what that remote was last seen at beside the heads that were
  indexed from the other one, and counts the repository as behind where the two
  differ, until the sync that the change of URL brings
  (`a_record_that_could_not_be_written_stays_of_its_own_url`).
  A record that cannot be read (a mode that someone changed) is read as no record, as
  before this change, and the next writer replaces it: a failure it held is not
  carried over, since nothing of it could be read.
  While the config has another URL for the id than the record
  (`RemoteState::is_of_another`, `remote::moved`), the index of the old URL is served,
  `status` shows nothing of what the refs of the remote before were seen at and
  counts the repository as behind, and the poll says it is behind without asking: it
  leaves that record as it is, and the sync that follows replaces it. A record
  without the line has not moved, for `status` and for the poll, which asks its
  remote; the first sync or poll writes a record of its own URL in its place. A build
  from before the line reads a record that has it as no record: nothing checked yet,
  until it writes its own.
- **When a fetch was checked.** `record_sync` takes the time the remote answered
  (`sync_repo` notes it right after the fetch, the reference's `asked_at`), so
  `checked_at` and the lag are not later by the time the indexing took.
- **The remote file** (`remote.rs`): per indexed ref, the commit the remote was seen at,
  when, and since when it is ahead; and the last failure with the time the run of
  failures began. `sync::sync_one` records each repository's sync in it
  (`record_sync`): a fetch that worked sets every indexed ref's remote to its indexed
  commit and clears the failure; a failure is kept; a sync that was to fetch but
  indexed the mirror of a URL this build cannot fetch from as it is clears the failure
  too (it did what this build can), and says nothing of the remote. A sync that
  may fetch and fails once its server was told to stop leaves the record as it is: the stop may have
  cancelled the transfer, and a session closed during a server's first pass would leave
  the next one a repository that failed. `remote::poll` does the same. It lists each remote's
  tracked refs (`git ls-remote` in the Cargo binary, `exo_smart::Remote::ls_refs` in Rattle) and
  records what it saw. A repository is behind when it has no mirror or no index, a
  tracked ref's remote commit differs from the indexed one, the remote gained a tracked
  ref the mirror lacks or dropped one the index holds, or its `HEAD` names another
  branch than the mirror's.
- **`status`** reads the remote file as the reference reads those columns: `lag_seconds`
  is `null` for a ref never checked, 0 when the remote is at the indexed commit, the
  seconds since it was first seen ahead otherwise (at least 1); a repository whose last
  sync or check failed is behind, with a lag of at least the time since the failure,
  and says why and since when in `sync_error` (difference 13).
  `max_lag_seconds` and `behind` follow. At `detailed`, a checked ref also has `remote`
  and `checked_at`. Of a repository whose URL changed (above) the failure stays in
  force and only what its refs were seen at is hidden: the reference keeps a
  repository's failure (`sync_errors`) apart from its ref states, and drops only those.

## Hosted commits

`commits.rs` is the reference's `src/mcp/commits.rs`: the same git commands, message,
`Exograph-Write` trailers, log lines and failure counts. git is a function the program
passes in, `Source::new().with_vault_git(git)`; cargo's `exograph` passes
`exo_platform::vault_git`, and a Rattle build passes none.

- `ToolSource::start_hosting` (HTTP only) removes a `.git/index.lock` older than the
  server, marks every vault, and starts the thread that commits every
  `[hosted] commit_seconds`. A `note_append` marks its vault and those of the notes the
  session was served, and holds `Pending::writing` for the whole call, as a commit does.
- All sessions of one HTTP server share one `RootState`, and so one write gate.
  `ToolSource::stop_hosting` closes it, git or no git: a call left behind after the 35
  seconds makes no write it has not begun, and one under way gets 10 seconds more
  (`WRITE_GRACE`). Then the last commit is made. As in the reference, when a vault is
  waiting to be committed it first waits for a `note_append` that has not returned; when
  none is, a write that outlasts the 10 seconds is cut off by the exit.

## Deliberate differences from the reference

1. **Fetching depends on the adapter.** The Cargo binary supplies system Git with
   `Source::with_git` for sync and polling. It lists refs before cloning and
   reports the failing command with a short reason, keeping URLs and helper
   output out of diagnostics. The following limitations apply to
   `Source::new()`, the in-process HTTP(S) implementation used by Rattle. With fetching asked for,
   `sync` clones or fetches each mirror through `exo_fetch` (see
   `exograph/NOTES.md`) and reports `cloned` and `fetched` as the reference does. A
   repository at another URL is indexed as its mirror is, and `Source::sync` prints
   a note for it; without a mirror it is `not_indexed`. A clone or fetch failure is
   the repository's error, `git: ...`, as in the reference. The system trust store
   is read once, and only https needs it. Each connection has a
   30-second stall timeout and a total limit of `EXOGRAPH_GIT_TIMEOUT_SECONDS`
   (default 3600), as the reference gives git.
2. **Drift is checked when served, not stored.** `drift.rs` ports
   `src/vault/drift.rs` over `RepoView`; `read` (the `drift` list and each line's
   `anchors`), `links` (anchor edges, `group_by: "drift"`), `search` (anchors of note
   hits), `status` (`vault.drifted`, over the notes the caller may read) and the sync
   report (`drifted`, over every vault, against the heads just indexed) all go
   through one `DriftEngine`, so they cannot disagree. The reference checks every
   anchor at sync and stores the answer (and checks a note changed since on the spot);
   here a session checks an anchor the first time a tool serves it and keeps the
   answer in its `DriftCache` for as long as the repository's indexed default head is
   the one it was checked against. Answers are the same after a sync; they could part
   only where the reference's stored answer is older than its repository index.
   Verified against the reference on a root with 1,700 anchors pinning old commits of
   three repositories (every state and basis, abbreviated commits, unknown and
   unfetched repositories, directories, a note written after the sync): no anchor
   differs in `read`, `links`, `search`, `status` or the sync report.
3. **The notes index of a session is current**, not as of the last sync (above).
   Consequences when vault files changed after the last sync: `status.vault` counts
   (notes, lines, defects, drifted) are of the files as they are, `read`'s `cited_by`
   sees a new note, and the vault part of every cursor's scope digest differs from the
   reference's (which digests its catalog).
4. **The stamp date of a written line is the local date, read without a library.**
   std has no time-zone API, but the reference's `today_local`
   (`gix::date::Time::now_local_or_utc`, i.e. `jiff`) only reads files and the
   environment, which std can: `localtime.rs` follows `TZ` (unset: `/etc/localtime`;
   empty: UTC; `:` dropped; an absolute path; a zone name under `$TZDIR` and the
   zoneinfo directories; a POSIX rule), parses TZif v1-v4 and the POSIX TZ rule of its
   footer, and falls back to UTC when nothing can be read, as the reference does.
   Checked against Python's `zoneinfo` for all 598 zones of this machine at 477
   instants each (1970 to 2242, both sides of every 2026 change): no difference. Where
   it could still part from `jiff`: a `TZ` that is neither a readable file nor a valid
   rule (jiff's fallback was not checked), and zone files in directories other than
   those four.
5. **Only a program that can run git commits hosted writes**: see "Hosted commits". A
   Rattle build starts no process, so its HTTP server leaves the vaults uncommitted and
   its `status` has no `failed_commits`. A new vault gets a
   `.git` via `exo_write::GitSkeleton` (the skeleton of an empty repository, written
   as files), where the reference runs `git init`.
6. **One history index per tracked ref**, where the reference has one commits table per
   repository. `support::history_resolve_when` and `history::index_head` give the
   reference's answers for a name or commit that only another tracked ref holds; a
   range whose `since` is only in one ref's index and `until` only in another's is
   answered from the index that holds `until`.
7. **Cross-repository edges are derived when asked, not stored.** The reference
   writes its `xedge` table at the end of each sync. Here `links` derives the edges
   (`exo_code::derive_xedges`, from the facts at each repository's default head) the
   first time a session asks for a `package`, `schema` or `route` edge, and keeps them
   in `Views` until a default head moves; the answers are the same. The first such call
   of a session opens every indexed repository (for this repository about as long as
   opening it for `symbol`). `map` `routes` reads the `api` rows of the facts
   (`exo_code::RULES_VERSION` 6).
8. `map`: a `package.json` over 16 MiB names no entry points; `package.json` and
   `__main__.py` are matched by exact basename (the reference's SQL `LIKE` folds case).
9. `search`: commit messages have no stored index (the reference has FTS5): `words`
   and `literal` over commits read every message of the indexed heads from git, at
   most 20,000, and rank with bm25 computed in `search/commits.rs`; tokens follow
   `exo_notes::text::tokens`, an approximation of unicode61 folding. A strict subset
   of several vaults is ranked one pass per vault (exo_notes' `NoteQuery` takes one
   vault), so bm25 statistics are per vault there. The `partial` entry for notes is
   `{}`. When a
   head moves during a call the answer is `not_indexed` "the index changed under this
   search; make the call again" where the reference retries. `as_of` at a commit that
   is no indexed head builds its index in memory (about 1 s for this repository in a
   debug build; the reference takes 15-20 ms).
10. The facts cache keeps records of contents no tracked tree holds any more (exo_code's
   `CacheDir` has no removal). It only costs disk; `rm -rf index/` is always safe.
11. **The indexer** (above) differs from the reference's in these ways:
   - Its lease is this build's own lock file, `index/rattle-v1/sync.lock`, beside this
     build's index, not the reference's `index/lease.lock`: a root served by both
     programs has one indexer of each kind, and both fetch the shared mirrors. A
     harness that wants a reader of this build holds that file.
   - One thread does everything in turn. The reference syncs on a worker thread while
     it keeps checking the vault, and retries a failing repository on a thread of its
     own; here a long pass delays the next vault check (no answer depends on it: a
     session builds the notes index from the files whenever the stored one is not of
     the files as they are) and a stalled remote delays that thread until the transport
     times out.
   - A lease that cannot even be asked for (an `index/` that cannot be created) does not
     stop `serve`: it is logged, the process serves as a reader and asks again at every
     tick. The reference's `serve` fails then.
   - With the in-process transport, a local path or SSH repository is
     not polled: it is behind, and synced from its mirror, when the mirror's tracked
     refs are not the indexed heads, so a mirror another program fetches is followed.
     Its `lag_seconds` stays `null`. Its note ("indexed as it is on disk") is logged
     once per server.
   - No damaged-file repair: a file of the index that cannot be read is
     `not_indexed` for the tools (above), and a later pass writes it again when its
     head moves; `rm -rf index/` rebuilds everything.
12. **A running server follows the `[[repo]]` list of `exograph.toml`** ("The
   indexer", issue #329), as the reference does since its PR 339, which is after the
   tag `legacy-rust-final`: the tag serves the list it started with until it is
   restarted, and its `exograph sync` beside a server says only "another exograph
   process is indexing this root; it holds index/lease.lock". Against the reference as
   it is on `main`, what differs is:
   - The refusal of `exograph sync` names this build's lock file,
     `index/rattle-v1/sync.lock`, and leaves out the reference's aside on servers of
     its release 0.1.0, which this build never was.
   - A pass other than the deletion of an unlisted index does not ask whether the
     lease is still held before each write (see "Atomicity" above: after
     `rm -rf index/` a running pass may write files the next holder writes again).
     The deletion does, file by file.
   - There is no retry thread and no "given up" state: a repository the file added
     whose sync fails backs off like any other (11), and a change of its URL forgets
     how often it failed in a row and how long it waits, a change of its refs makes
     it due at once. (Since when it fails is in its record, and stays: "Which URL".)
   - A changed URL is known by the `source` line of the remote file, not by a catalog
     row. A record that an earlier build of this program wrote has none, so a URL
     changed while that build served is not seen as moved; the next sync or poll
     writes a record with the line and keeps of the one without only its failure
     ("Which URL").
   - A sync of one repository (`sync --repo`) writes nothing about another. So the
     record of a repository whose URL was changed and changed back with no sync of
     it in between still counts: it is of that URL, and says what that URL was seen
     at and when. The reference's catalog pass notes the URL of every repository at
     every sync, also of those `--repo` leaves out, so there the repository has
     moved once more and what was known of its remote is gone.
   - A server is handed the parsed file, and `Follow::new` reads the text for it a
     moment later, where the reference is handed the text it parsed. When the file
     changed in that moment to one with other repositories, or cannot be read, the
     server knows no text: its first look then takes a file that lists the
     repositories it started with for the one it started with at one read, and an
     edit taken back to the starting text between the two reads of that look is
     looked at once more, a tick or a call later (difference 19 of `exo_cli`).
   - `sync --repo` asks for the lease before it looks the id up, as the reference
     does. Its JSON has `catalog_error` when an index of an unlisted repository could
     not be deleted; there is no catalog, so that is all the key ever says.
   - The layout puts the index of `a/refs/x` inside the `refs` directory of `a`, and
     of `a/facts/x` inside its `facts`, where both ids were indexed. Where a config
     lists `a` and drops such an id, the pass leaves what is under the listed
     repository's `facts` and `refs` alone, and the sync of `a` sweeps its `refs` as
     it did before this change. The other way round, where it drops `a` and lists
     `a/refs/x`, it deletes `a`'s `state`, `remote`, `blobs` and `facts`, and leaves
     what was `a`'s in its `refs`, the directory that leads to the listed
     repository's index. And where it drops `a` while an unlisted `a/facts/x` is
     there, that index goes with `a`'s `facts`, whatever else its directory holds.
     Where no repository `a` was indexed, such ids are deleted as any other
     (`an_index_under_a_segment_named_refs_or_facts_is_deleted_as_any_other`). The
     layout is from before this change.
   - The layout also puts the index of `a/state/x` under the path of `a`'s file
     `state` (and so with `remote` and `blobs`). Where a config drops an indexed `a`
     and lists such an id in its place, the first sync of the new one fails, because
     the file is in the way; the pass then deletes `a`'s index, and the retry (or the
     next `exograph sync`) indexes it. The reference's shard files do not collide.
   - The record of a remote is written best effort after the heads, and one that
     cannot be read is read as none ("Which URL"): the reference keeps both in its
     catalog, in one transaction with the heads.
   - With the in-process transport (the Rattle build), a repository at a local path or
     an SSH URL is indexed from its mirror as it is on disk (1), whether the file
     added it or changed its URL.
13. **`status` says why a repository fails** (issue #555, contract row 106,
   `docs/decisions/2026-12-23-status-says-why-a-repository-fails.md`): every entry of
   a repository whose record holds a failure (its last clone, fetch, remote check or
   index pass) has `sync_error`, with the message and the time the first failure of
   that run was seen, at either verbosity. The reference, which is frozen, counts
   such a repository as behind and gives no reason: one that never answered is
   `lag_seconds: null`, as one that was never asked. What is shown is at most 500
   characters of the record's line, with `<root>` for the root's place on this
   machine and a space for a control character (`remote::shown_message`). The
   writers already keep URLs' passwords and a git helper's output out of that line
   (1, `exo_smart::redact`), since the sync report and the log show it too.
   - The record itself no longer says where the root is: `record_sync` and `poll`
     write the message with `<root>` for the directory, and what they return and log
     is the message as it was. They take it out of the whole message
     (`remote::placeless`) before its first line is kept, since a directory's name
     may hold a line break, and out of what the record already held
     (`remote::forget_place`). The record outlives a move of the root, and `status`
     can only take out the texts the root is known by on the day it answers. A
     record that a build before this one wrote with the place in it loses the place
     the root has now at the next sync or failed poll. A name of the root in such a
     record that no text of the root matches any more is known to nobody, and
     `status` shows it until a later failure replaces the message or the failure
     ends: the place of a root that was moved before that, a link the root was
     reached by then and is not now, the first line of a directory name with a line
     break, to name three. The place is
     taken out by `exo_cli::tools::without_root`, as from every tool's error: each
     text the root is known by in turn, the longest first, so a message in which
     two names of one root overlap is read as that helper reads it
     (`a_recorded_failure_does_not_say_where_the_root_is`,
     `a_recorded_failure_names_no_root_given_through_a_link_or_named_over_two_lines`).
   - The member can fill an answer: 500 characters are up to 2000 bytes an entry. An
     answer over the cap is cut as any other (contract 3.2): the `repos` list loses
     entries from its end and the answer says `cut`, the entries that stay keep the
     member whole, and the totals still count every repository
     (`a_status_answer_over_the_cap_loses_entries_and_keeps_each_failure_whole`).
14. **A name with a backslash is not a note's** (contract row 107,
   `docs/decisions/2026-12-23-names-a-note-can-have.md`): the walk leaves such a file or
   folder out and counts it as unreadable, so `status` and the sync report show it, and
   `not_found` for such a name says so. The reference indexes the file and counts it as a
   note, its search finds the row, cannot open the file and leaves the hit out without a
   mark. The rule is `exo_vault::path`, which the walk and the lookup share
   (`every_note_a_search_finds_can_be_opened`, `exo_write`'s `tests/names.rs`). The
   stamp changed to version 2 to exclude indexes made by the earlier walk
   (`an_index_of_the_earlier_walk_is_not_used`).
15. **`read` and `links` look for the name as given first** (row 107). They remove
   surrounding white space only when the name means no note by path (with or without
   `.md`) or title (case ignored last). The reference trims first, so a hit in
   ` pair.md` can open `pair.md` instead or give `not_found`.
16. **`status` counts symbolic links and non-UTF-8 note and folder names** under
   `vault.skipped.unreadable` in the caller's readable vaults (row 107). `sync`
   counts them over the whole root. The reference keeps a separate count internally.
   Stamp version 3 distinguishes raw names, links and empty folders
   (`docs/decisions/2026-12-24-vault-skipped-counts.md`).
17. **A second write within one tick of the file system's clock is noticed**, when it
   leaves the note's length, times and inode as they were, by a running server as well as
   by one that starts. The reference goes by those alone, and then answers with the first
   text until it next builds its vault index (`docs/ASSUMPTIONS.md`, "How often the vault
   is looked at"). Here a file is read
   again until its times are old ("Whether a file changed"), and a starting session
   compares every note with the index. Stamp version 4 has the change time, the device,
   the inode and the digests, so an index of an earlier build is built again.
18. **Notes are searched for the words of a question without its punctuation** (issue
   #626, contract row 108, `docs/decisions/2026-12-24-words-of-a-question.md`). For
   `When does Kestrel launch?` the reference looks for `launch?`, which no line holds.
   `Plan::note_pattern` has the words for notes and `Plan::pattern` the query as written,
   for code, commits and diffs.
19. **`note_append` says which corrections point at no line** (issue #663, contract row
   109, `docs/decisions/2026-12-25-corrections-that-point-at-no-line.md`). After a write
   with a `supersedes`, `endorsed` or `contradiction` line it reads the notes again, as
   the session's next call would, and lists under `unresolved` the pointers that `read`
   gives as `resolved: false` and the lines without one. The reference says nothing.
20. **An operator can opt in to correction cases** (issue #1076). The write
    observer stages the scoped graph under the root lock and publishes after
    note replacement. The indexer and sync check retention and recover interrupted
    publication. The reference has no capture store. The tool response is unchanged.
21. **Authorized readers can list and paginate captured revision cases** (issue #1077).
    `GET /api/cases` (specified in `docs/contract/cases-v1.json`) reads only committed
    pins from `.revision-cases/head.json`, enforces both the explicit `readers` grant in
    `revision-cases.json` and current vault reach before query validation, projects
    pre-change decision revisions and directed typed paths without reading current vault
    files, and binds opaque cursors to the route, event, page size, offset, caller chain,
    immutable snapshot and permissions. Callers without a grant receive a generic
    `not_found`. The frozen v2 MCP tools, `docs/contract/api-v1.json`, and reference are
    unchanged.

22. **Reviewers can record explicit verdicts** (issue #1078). The portable HTTP
    service reads and replaces a private `reviews-<pin>` history under the root
    lock. Reviews expire with that pin. They never enter the pre-change graph,
    MCP, personal progress or the rebuildable index. See the
    [review protocol](../../../../docs/guides/revision-cases.md#review-a-decision).

## The differential harness

What is kept of it is in the tree: `rust/compat/src/generate.rs` makes
calls of the same kinds, and what the reference answered to them is in
`fixtures/compat/tools-*.json` (its `README.md`), which `crates/exograph/tests/reference.rs`
compares with this build. The rest of this section is about the harness those came from.

It was outside the tree: `scratchpad/exo_tools_work/harness`. `mkroot.sh` makes a root (this
repository and a small synthetic one as mirrors, the fixture vault, a repository that
was never fetched); the reference's `sync --no-fetch` and this crate's `sync` index the
same root; `drive.py <generator> <count>` starts both binaries as stdio MCP servers on
a private copy of it (holding the reference's index lease, so that the reference
serves as a reader and does not fetch in the background), sends the same generated
calls to both and compares the answers as JSON values, classifying each difference.
Generators cover invalid arguments of every rule, paging by following returned
cursors, foreign and garbled cursors, unknown and unindexed repositories, several
identities, and for `note_append` two roots whose vault files are compared afterwards.

### After the `api` rows and cross-repository edges (2026-12-19, `RULES_VERSION` 6)

Templates resynced (`index/rattle-v1` deleted), harness copied to
`scratchpad/xedge_work/harness`, plus `multi/rootM`: eight repositories that depend on
each other by package (cargo, npm, PyPI, Maven, NuGet, Go, gem), share a `.proto`
(imported by path and by base name, gRPC method strings) and call each other's routes
(axum, Flask, actix attributes, Spring, Sinatra, Express, OpenAPI). Its reference
`xedge` table has 35 rows of all three kinds.

| Tool | Root | Calls | Equal |
|---|---|---|---|
| map | rootRMF | 4,000 | 4,000 |
| map | rootDF (diffy) | 1,500 | 1,500 |
| links (alex / agent) | rootTF | 4,000 / 2,000 | all |
| links (`gen_links_x`: kinds, directions, depth 1-5, paths, group_by, detailed, cursors) | multi, alex / agent | 1,500 / 1,000 | all (first run) |
| map (`gen_map_x`: every directory and file, budgets, detailed) | multi | 1,500 | all (first run) |

On the multi root the links calls returned 951 package, 768 schema and 1,197 route
edges (1,493 with `text`), and 173 map answers listed 795 routes.

### The run before (2026-12-19, after drift, the sync seam and the local date)

Templates resynced from scratch (`index/rattle-v1` deleted; `RULES_VERSION` 5), the
release binary `exograph`, `gaps_work/harness/run_all.sh`:

| Tool | Calls | Equal | Remaining differences |
|---|---|---|---|
| status | 4,000 | 3,537 | 463: `indexed_at` (the two syncs ran at different times) |
| history | 5,000 | 5,000 | |
| symbol | 5,000 | 5,000 | |
| read (alex / agent / diffy) | 4,000 / 2,000 / 3,000 | all | |
| map / map on diffy | 4,000 / 1,500 | 3,957 / 1,483 | `routes` (11 + 5 alone; 32 + 12 where the budget cut then keeps more entry points, languages or top modules here); all equal in the run above |
| links (alex / agent) | 4,000 / 2,000 | all | |
| note_append (two roots) | 3,000 | 1,312 | 1,688: the random session id in `write_id`; vault files equal |
| search (alex / agent) | 4,000 / 1,500 | all | |

Plus `cmp_drift.py` on `rootDR` (about 1,700 anchors in every drift state and basis):
no difference in `read`, `links`, `search`, `status`, `map` or the sync report.
`status` on a template whose reference index recorded a failed fetch (`rootRMF`,
`rootDF`) also differs in `lag_seconds` and `totals.behind` (the reference counts the
time since the failure; this build recorded no failed fetches then, so lag stayed
`null`). Since the indexer (issue #8) `sync` records failures and fetches too; the
harness has not been run again since.

## Not done

- Paths never reached by a differential call, ported line for line and unit-tested
  only where pure: `symbol` `ambiguous` past 1024 definitions; the 256 MiB pickaxe scan
  cap and its "stuck" cursor; `read` of a file over 64 MiB and the 200,000-line diff
  cap; the retry when a head moves during a call.
- `BUILD.bazel` was written by analogy with the siblings and not built with Bazel.

## Size, and where to split

About 13,900 lines with tests, far over one crate's 1000. The seams are already there:

| New crate | Files | Depends on |
|---|---|---|
| `exo_index` (store + sync) | `store.rs`, `sync.rs`, `notes.rs`, `drift.rs`, `remote.rs`, `indexer.rs` | the index crates; no tool |
| `exo_toolkit` | `call.rs`, `support.rs`, `cursor.rs`, `err.rs`, `out.rs`, `readset.rs`, `noteline.rs` | `exo_index` |
| one crate per tool | `status.rs`; `read.rs` + `read/`; `symbol.rs`; `map.rs` + `map/`; `history.rs`; `links.rs`; `search.rs`; `note_append.rs` | `exo_toolkit` |
| `exo_tools` | `lib.rs` | all of them |

`history.rs`, `read.rs` and `search.rs` are over 1000 lines on their own; their natural
cuts are the cursor state (`history`), the four targets (`read`), and the plan of
arguments against the merge of scopes (`search`).

## Properties worth proving first

1. **No note leaves but through the gate.** Every `note`/`vault` string in an answer
   comes from a `NoteLoc` or a gate view; with exo_notes' non-interference property
   this gives: an answer does not depend on vaults outside the caller's reach.
2. **Cursor round trip and scope.** `decode(encode(p)) == p` in the same scope; a
   cursor of another tool, other arguments (but for `cursor`, `limit`, `verbosity`) or
   other heads is refused with the right code; `base64url_decode` is total and inverse
   to `base64url_encode`.
3. **Paging partitions.** For each paged tool, concatenating the pages got by
   following cursors from offset 0, at any limits, is the unpaged list, each item once.
4. **`decode_state(encode_state(s)) == Some(s)`**, and `decode_state` is total and
   refuses every proper prefix (tested by exhaustion on one state); the same for
   `remote::decode` and `remote::encode`.
5. **Sync is idempotent and atomic**: a second run changes no file; at every point of
   a run, `state` names only files that exist (until the sweep of a later run).
6. **The read set only grows**, holds each location once, and records only what the
   cut answer names.
7. **Paths stay under the root**: `repo_dir` and `mirror_path` of any text are inside
   `index/rattle-v1/repos` and `mirrors`.
8. `search`: the merge comparator is a total order (score descending, then repository,
   then place; notes first at equal score); `normalise` gives a top score of 1.0 and
   keeps order; bm25 is finite and non-negative.
9. Per tool: `read::cut` and `slice_lines` stay in bounds; `map::largest_fitting` fits
   the budget; the `links` walk terminates and reports each edge at its least depth;
   `note_append` raises the write count exactly once per logged write.

## Tests

The modes of the index: `everything_made_under_the_index_is_its_owners_alone` (every
directory and file under `index/` after a first sync and after a head moved, the
bytes of the copied runs, and the owner's vault, mirror and root unchanged),
`an_index_of_an_earlier_build_keeps_its_modes_and_what_is_written_is_private` (an
index set to 0755 and 0644 with a temporary file left in it, then a sync: every
directory that was there keeps its mode, what is written is 0600 and what is made
0700; an `index/` the owner made at 0750), and
`a_copy_is_private_and_replaces_nothing`. A test cannot set its umask with the
standard library alone, so these check what the process's umask gives: under 022 or
002 they fail on a build that leaves the modes to it, and under 077 they cannot tell
it from this one. What fails under any umask is a build that writes into a looser
file that is there or copies its mode: the temporary file left behind (here, and in
`exo_code` and `exo_text`) and the copy of a 0644 file. `exograph/tests/modes.rs` (cargo only) starts the program from
a shell with umask 022, on a new root and on an index made at 0755, each with a
repository whose head moves. The `sync` and `sync-open-index` cases of
`//rt/crates/exograph:exograph_rt_vs_rust` do so for the two programs Rattle builds,
on roots without a repository (the rule has no git to make a mirror with): the lease
and the vault's pair, in a new `index/` and in one that is there at 0755.

`cargo test -p exo_tools`: unit tests of the pure parts in each module, and
`src/tests.rs` over whole roots written without the git program (`testkit.rs` writes
loose objects as stored-deflate zlib streams): sync (first run, idle run, a moved ref,
a ref that went), views and their `not_indexed`/`not_found` answers, `status`, and
each tool through `exo_cli::SessionTools` and `exo_mcp`'s validation as a server
session runs it, including a write that the same session then reads and links.
`drift_is_the_same_in_read_links_search_status_and_sync` covers every drift state and
basis and a head that moves; `search_read_and_links_serve_a_line_alike` checks that one
line (and a line written in the session, stamped with the local date) is the same JSON
in `search`, `read` and `links`; `localtime` has its own unit tests (rules on both
hemispheres, TZif files cut at every byte).
`links_follow_package_and_route_edges_between_repositories` checks repository edges
(ends, label, detailed text without its carriage return, `group_by: "tier"`, and a
provider head that moves under the same session); `map_lists_the_routes_a_repository_serves`
checks `routes` with method and handler.
The indexer (issue #8): `remote.rs` has unit tests of its file (round trip, every
proper prefix and malformed lines refused), the lag arithmetic ported from the
reference's `lag_arithmetic`, the ref-name rules and the listing. In `src/tests.rs`,
with a fake remote (`FakeRemote`, a `remote::Lister`):
`a_remote_is_asked_about_refs_as_the_config_writes_them` (`remote::asked`, which
`exograph repo add` warns with through `Source::remote_refs`: one question with every
prefix a name may stand for, and a name is there when a ref of the answer is one that
`names_ref` takes for it),
`a_poll_records_what_the_remote_says_and_status_reports_the_lag` (equal, ahead, a new
default branch, a failure, a skipped repository, a remote that cannot be asked and a
mirror another program moved), `a_sync_records_its_fetches_and_failures_for_status`,
`sync_is_refused_while_another_process_holds_the_lease`,
`the_indexer_syncs_follows_its_mirrors_and_the_vault_and_takes_the_lease_back` (ticks
called one by one: the first pass, the backoff, a moved mirror, a new note, `index/`
deleted, a reader that writes nothing) and
`a_server_is_the_indexer_until_it_stops_and_another_then_takes_over` (two `Source`s,
their threads, the role in `status`, the lease handed over and given back).
Following the config (issue #329) is in `src/tests/follow.rs`: the reference's
scenarios of PR 339 on the indexer and the tools (an added, a changed and a removed
repository, a file that is bad at a tick, the two looks before the lease with an edit
between them or the lease lost between them, over the index of a repository the
first look does not list, a moved URL and its one record, a writer that keeps of a
record only what is of its URL, also when the record is replaced while the remote is
asked, a moved repository that still fails, an index of another limit with no
tracked ref left, the names that are files of an index, a pass that loses the lease
part way and takes `state` first, a link named as a file of an index, an index with
nothing but its `state`, an index that cannot be deleted in `sync`'s report
and at a poll, a poll and a sync that fail while the server stops, a failing repository whose
refs change while a pass is owed, an indexer that goes on indexing under a bad file,
a record that could not be written, the pause of a confirmation as a server takes it,
the waits, a view under an unchanged stamp, files that change under an unchanged
length and time (`tests/same_stamp.rs`), and a `status` that
fails). The sessions of these tests are opened on the indexer's `Background`, so the
role they report is the process's. Four parts need a directory that the user cannot
delete from; where that cannot be had (root) they print `SKIPPED, not run: ...` and
the rest of the test runs. `crates/exograph/tests/follow.rs` runs the binary: three
stdio servers on one root through an added repository, a file that is no config
(twice, each with its own warning lines) and a removed one, where the first call
after each edit is `status` in one process, as in the reference's test, and a search
in the other two, and the searches are asked with no scope as the reference asks
them and with `code`; a `status` with a named pipe in the place of the record, which
shows that the record is read before the heads; a server that takes the lease over after a changed URL
and changed refs; refs that change alone, where the old ones are served until the
entry is synced; and one HTTP server with two sessions, its 503 and the refusal of
`sync`. `crates/exograph/tests/repo_command.rs` changes the file with
`exograph repo add` and `remove` under three running servers.
`tests/indexer.rs` (cargo only, skipped without git or python3) runs a server's
indexer against `git http-backend` behind exo_smart's `gen/server.py`: the first pass
clones, and after a push upstream a poll through the real `Fetcher` (`ls-refs`) sees
the remote ahead, the sync fetches and indexes the new head, and the remote file says
the remote is at the indexed commit.

## Standard library

Everything used was found in Rattle's library (`find -L library ... | xargs grep`):
`std::fs` (`read`, `write`, `rename`, `copy`, `read_dir`, `create_dir_all`,
`remove_file`, `remove_dir_all`, `metadata`, `symlink_metadata`, `File::try_lock` with
`TryLockError`), `std::os::unix::fs::PermissionsExt::mode`, `SystemTime::duration_since`, `std::process::id`, `BTreeMap`,
`BTreeSet`, `String::from_utf8`/`from_utf8_lossy`, `str::{split_once, rsplit_once,
splitn, strip_prefix, trim_matches, is_char_boundary}`, `slice::{sort_by, dedup,
binary_search_by, partition_point, chunks}`, `div_ceil`, the `checked_*` and
`saturating_*` integer methods, `core::mem::take`, `Ord::clamp`,
`io::ErrorKind::NotADirectory`, `env::var_os`, `OsString::into_string`,
`{u32,i64}::from_be_bytes`, `i64::{div_euclid, rem_euclid}`, `f64::ln` (bm25 over commit messages; float order goes
through `exo_text::rank::total_cmp`), `{:o}` formatting. Tests also use `AtomicU64` and `std::env::temp_dir`.
The indexer adds `std::thread::Builder` (`name`, `spawn`), `Mutex`, `Condvar::wait_timeout`,
`AtomicBool`, `Arc`, `Instant::{now, elapsed, checked_add}`, `Duration::{saturating_sub,
is_zero}`, `File::metadata` and `std::os::unix::fs::MetadataExt::{dev, ino}`; tests use
`std::thread::sleep`.
The optional Git adapter uses `&dyn Git` and a cancellation callback. This crate
uses no process spawning, mmap, `HashMap`, `RefCell` or `unsafe`.

## Gaps and oddities in sibling crates

- **exo_cli**: had no seam for `sync`; it now has `ToolSource::sync`, which `Source`
  implements (the report, and on standard error a note for each repository it could
  not fetch).
- **exo_git**: a ref name no file can have (a component over 255 bytes) comes back
  from `resolve_rev` / `resolve_ref` as `Error::Io` ("File name too long") where git
  says not found. Reproduction: `Repo::resolve_rev(&"a".repeat(300))`. Worked around in
  `support::can_name_a_ref` (found by the comparison: `search` with such an `until`
  answered `internal`).
- **exo_history**: `resolve_when` and `Walk` see one ref's index; the tool layer
  covers other tracked refs. No regex `LineMatch`: `history` wraps
  `exo_search::Matcher`.
- **exo_notes**: drift is split (the note side there, the check here). `Gate::str` is crate-private and there is no view of the
  anchors into one repository path with their fragments, so `read`'s `cited_by` walks
  `readset::anchors` of every readable vault on each detailed code read
  (`citing::notes_citing` counts a symbol anchor for the whole file, where the
  reference checks the symbol's lines).
- **exo_notes** (search): `Ranked.note` is private, so places are learned by building
  concise hits; `Ranking::stopped()` is a bool, so nothing can be said in `partial`.
- **exo_history / exo_text**: no index of commit messages (see difference 9).
- **exo_code**: `CacheDir` cannot remove a record;
  `Inputs` has no codec, so a session re-lists the tree and re-reads the cache.
- **exo_syntax**: reads all eleven languages since `RULES_VERSION` 5; an index synced
  under an older version answers `not_indexed` until the next sync rebuilds it.
- **exo_write**: `UtcClock` only. `localtime::LocalClock` here implements its `Clock`;
  it would sit better in exo_write beside `UtcClock` (a move of one file, std only).
- No sibling returned a wrong value in the comparison.
