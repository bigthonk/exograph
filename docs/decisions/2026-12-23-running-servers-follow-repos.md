# Running servers follow the `[[repo]]` tables

- Date: 2026-12-23
- Decided by: the owner, in issue #329 ("Adding a repository to a running root takes a
  config edit and a restart of every server"); the choices below were made by the pull
  request that builds it and are open to review there
- Status: in effect from that merge; contract row 104

## Why

A root in use has several `exograph serve` processes, one per connected client. Each read
`exograph.toml` once, at start. A repository added later was indexed only after the process
that holds the lease was restarted, or another one that had read the new file took the lease,
and each other process served it only after its own restart. For every client to have the
repository, every process had to be restarted, in apps the user may not want to touch.

## Decision

1. **Every process reads the file again:** a stdio server before each tool call, and the
   indexer thread of every process at each tick. A hosted server already read it for each
   request, for `[people]` and `[agents]`, and still does; it looks for a new `[[repo]]`
   list before each tool call, as a stdio server does.
   The list is one per process, shared by its sessions and its indexer thread, so what one
   has taken the others take, even when the file is bad by the time they look.
2. **Only the `[[repo]]` list follows.** A stdio session's identity is fixed when the
   process starts (contract 7.4), and `[index]`, `[fetch]` and `[hosted]` belong to the
   running process. Those still need a restart.
3. **The lease holder acts at that tick, not at the next poll.** It syncs each repository
   that was added or whose URL or refs changed, and the catalog pass drops the rows and the
   shard of each one removed. Mirrors stay, as before. Between
   ticks the thread waits at most 5 seconds, but the work of a tick, such as a sync that
   is already running, is finished first. A retry that is running for an entry the file
   dropped or replaced is given up: it commits nothing from then on, and the new entry is
   synced once it has ended. The exception is one that had just replaced an index made
   under other `[index]` settings: it finishes, so that there is one to serve.
4. **The text is compared, not the modification time.** The file is small, and an edit can
   keep both its size and its time. A changed text counts only when a second read 50 ms
   later finds the same, so a file an editor is still writing does not make repositories
   look removed. This is a guard, not a proof: an editor that writes a valid first part,
   pauses for longer and then writes the rest can still make them look removed for that
   while. Their index is then built again, from the mirror but after a fetch, so not before
   the remote answers. Replacing the file whole (write another, rename it over) avoids it.
5. **A bad file changes nothing and is reported.** The last good list stays in force.
   `status` carries the reason as `server.config_error`: one line, at most 500 characters,
   without the lines of the file that the TOML parser quotes. The indexer thread also
   writes a bad file it meets at a tick to standard error. While the file is bad
   the process that indexes goes on. One that would take over from it does not begin
   until it has read the file: it may have missed the last good list, and would delete
   what its own lacks. Until then it leaves the lease to one that has.
   The field is an addition to the answer of `status`; the tool file `tools-v2.json`, which
   describes arguments, does not change.
6. **A hosted server still refuses requests while the file is bad.** It checks each caller
   against `[people]` and `[agents]`, and answering from an older copy could let in someone
   the owner has just removed. So `config_error` never appears over HTTP, and the web UI's
   `api-v1.json` does not list it. The caller is judged by the file as it is read when
   the request is authenticated, and the call uses the list in force when it runs, which can be newer:
   a repository carries no access rule, so the two need not come from one read. A file
   that goes bad in between is reported by the refusal of the next request.
7. **A repository is its id.** When the URL of an id changes, the index of the old URL is
   served until the sync of the new one is done, as it was after a restart. The usual
   reason is another way to reach the same repository (`https` to `ssh`), and hiding its
   code until the new URL answers would cost more than it saves. If that sync fails,
   `status` shows the repository as behind. (Not when the catalog took the new URL with
   the outcome of another repository, and then could not be written when this sync failed:
   `status` misses the failure until the catalog can be written, and standard error has
   it.) The same holds for refs: until
   the entry with the new `refs` has been synced, the refs of the old one are served, the
   first of them as the default. This holds while the old index can be used: one made by
   another version or under other `[index]` settings is deleted when the next sync opens
   it, and if that sync then fails (a full disk), there is none until one succeeds. An id that was removed is hidden at once, and its index is
   deleted by the next pass that succeeds; listed again before that, or before the lease
   holder has looked, it is the same repository still, and its index is served as above.
   Another repository should get another id.

8. **`exograph sync` repairs as the indexer does.** Both use `remove_damaged`, which now
   goes on past a file it cannot delete or look at. `sync` therefore builds again what was
   deleted, reports the other file as the catalog's error, and keeps the first error of a
   repository (a failed fetch) when its index could be built again from the mirror.

## Where to change it

`Root::refresh_repos` in `src/store/mod.rs` reads and compares; `Indexer::follow_config`
and `Indexer::sync_changed` in `src/mcp/server.rs` act on it.
