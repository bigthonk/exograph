# Running servers follow the `[[repo]]` tables

- Date: 2026-12-23
- Decided by: the owner, in issue #329 ("Adding a repository to a running root takes a
  config edit and a restart of every server"); the choices below were made by the pull
  request that builds it and are open to review there
- Status: in effect from that merge; contract row 104

## Why

A root in use has several `exograph serve` processes, one per connected client. Each read
`exograph.toml` once, at start. A repository added later was indexed and served only after
every one of them was restarted, in apps the user may not want to touch.

## Decision

1. **Every process reads the file again:** a stdio server before each tool call, and the
   indexer thread of every process at each tick (at most 5 seconds apart). A hosted server
   already read it for each request; its sessions now take the `[[repo]]` list from that
   read, beside `[people]` and `[agents]`.
2. **Only the `[[repo]]` list follows.** A stdio session's identity is fixed when the
   process starts (contract 7.4), and `[index]`, `[fetch]` and `[hosted]` belong to the
   running process. Those still need a restart.
3. **The lease holder acts at that tick, not at the next poll.** It syncs each repository
   that was added or whose URL or refs changed, and the catalog pass drops the rows and the
   shard of each one removed. Mirrors stay, as before. A long fetch that is already running
   is finished first.
4. **The text is compared, not the modification time.** The file is small, and an edit can
   keep both its size and its time. A changed text counts only when a second read 50 ms
   later finds the same, so a file an editor is still writing does not make repositories
   look removed.
5. **A bad file changes nothing and is reported.** The last good list stays in force.
   `status` carries the reason as `server.config_error`: one line, at most 500 characters,
   without the lines of the file that the TOML parser quotes. Standard error has it too.
   The field is an addition to the answer of `status`; the tool file `tools-v2.json`, which
   describes arguments, does not change.
6. **A hosted server still refuses requests while the file is bad.** It checks each caller
   against `[people]` and `[agents]`, and answering from an older copy could let in someone
   the owner has just removed. So `config_error` never appears over HTTP, and the web UI's
   `api-v1.json` does not list it.

## Where to change it

`Root::refresh_repos` in `src/store/mod.rs` reads and compares; `Indexer::follow_config`
and `Indexer::sync_changed` in `src/mcp/server.rs` act on it.
