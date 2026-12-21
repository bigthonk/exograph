# Live activity events (issue 34, M4)

- Date: 2026-12-21
- Decided by: the implementer of issue 34's M4 backend, following the issue text; open
  to the owner's review on the pull request
- Status: in effect once merged

## Why

Issue 34's milestone M4 asks that the web UI show agents' tool calls live, over stdio
and HTTP alike, within 500 ms, filtered by the viewer's vault permissions exactly as MCP
filters them, without slowing MCP calls, and without weakening the rule that the index
is disposable. `docs/ui/DESIGN.md` section 18 asks for a decision note before the
server records live events outside the rebuilt catalog.

## Decision

1. **Where.** Every tool call a server runs, over stdio, over HTTP or for the web UI's
   `/api/<tool>`, is recorded by `Handler::run` (`src/mcp/server.rs`) into one SQLite
   file per root, `index/events-v1.sqlite` (`src/mcp/events/store.rs`). Every server
   process of the root appends to it, so one UI process sees them all. The issue asked
   for "a bounded, auto-pruned table in the disposable SQLite index"; it is a file of
   its own, not a table of the catalog, so that recording never waits on the indexer's
   transactions and a catalog rebuild does not touch it. The design spec's first draft
   had one JSON-lines file per process, merged by the UI process; one SQLite file gives
   a single order (`seq`, an `AUTOINCREMENT` key) with no merge and no file watching,
   and SQLite's locking already serves writers in several processes.
2. **Bounds.** The newest 1,000 events of each session, 5,000 in all, none older than
   24 hours, pruned in the transaction that appends. An event holds places, counts, the
   query or target cut to 200 characters, and the new line ids of a write. It never
   holds note text, `unsourced` text, or an answer's text.
3. **Disposable.** Nothing that answers a tool reads the file. Deleting it, or all of
   `index/`, loses live history only: the next call makes a new file with a new random
   epoch. `src/mcp/events/tests.rs` (`deleting_the_index_loses_live_history_only`)
   checks that recording leaves the vaults byte for byte as they were, that the file
   holds no note text, and that after `rm -rf index/` and a rebuild the vaults are
   unchanged and the answers the same.
4. **Never slower.** A call hands its event to one recorder thread per process through
   a bounded queue and returns; a full queue drops the event and counts it
   (`events::dropped`). The thread writes in batches.
5. **Who sees what.** A viewer is a chain and the config it is read under. The chain
   rule of `docs/ui/DESIGN.md` section 8.6 decides whose calls it sees. What is left is
   cut to the vaults `access::reach` says the viewer reads: the function every MCP
   call is checked with. Counts are recounted over the vaults read and search ranks
   renumbered, so a cut leaves no trace; the arguments' summary and a write are shown
   only when every vault they name is read; an error's message only to the caller's
   own chain. A viewer whose chain reaches nothing is refused, as MCP refuses it.
   `the_cut_of_an_event_matches_what_mcp_lets_the_same_chain_read` checks, for every
   chain of a test organisation and every vault, that an event's place is shown exactly
   when an MCP `read` of that vault by the same chain succeeds.
6. **Cursors and the stream.** A cursor is `<epoch>-<seq>`, the id of each server-sent
   event; `Last-Event-ID` resumes after it. A subscriber reads the file at its own pace
   from its cursor, so live and replay are one path, a slow subscriber holds one batch
   at most, and only events pruned before it read them are missed (`event: gap`). A file
   made anew is `event: reset`. The viewer is asked again before each batch, before any
   queued event once the last answer is a second old (`hub::RECHECK`; a viewer who
   changed gets the queue read and cut again), and at each 15-second heartbeat; a
   refusal ends the stream with `event: denied`. Asking before every event would read
   the credential files and the config once per event; a second bounds how long a
   revoked credential or a narrowed reach can still be served.

## What it costs, and what is left open

- `seq` counts every call of the root, so the gaps between the events one viewer sees
  say how many calls it did not see, and nothing else about them. Hiding that would
  take per-viewer cursors; not done.
- `GET /api/events` is served by the web UI's API (`src/mcp/api/events.rs`) and specified
  in `docs/contract/api-v1.json` under `streams`, with `$defs/Event`. The UI's own calls
  are marked `via: "ui"` by the API itself (a flag on the request's access that no
  client can set). A viewer's own such calls are hidden unless the stream asks for
  them with `?own=1`; anyone else's are always shown, since any token holder can
  call `/api/<tool>` and an agent must not hide its calls from its owner that way.
- `GET /api/trace` (`src/mcp/api/trace.rs`) pages back through the same events,
  newest first, for the Trace tab. `GET /api/activity` stays the catalog-writes route
  of `docs/ui/DESIGN.md` 8.5, since an event carries no line text.
