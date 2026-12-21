# Agent Activity: `GET /api/activity`

- Date: 2026-12-21
- Decided by: the owner, in issue #34 ("Embedded Brain Inspector UI", owner-requested);
  the shape is that of `docs/ui/DESIGN.md` sections 8.5 and 16, and the choices below
  were made by the pull request that adds the route and are open to review there
- Status: in effect from that merge (milestone M3 of #34). Extends
  `docs/decisions/2026-12-21-api-read-routes.md`; contract row 103

## Why

Agent Activity lists what agents wrote into the vaults a person reads, newest first, with
the lines' text, so a person can see and check an agent's work. No tool answers it.
`search` orders by score and filters by a line's own date. `history` covers code, not
notes. Live activity (`/api/events`, `/api/trace`) records tool calls, not the lines a
write left, and holds no note text. The catalog's `write` table holds each `note_append`
the index read from the write log, with its author, time and note. The index attributes
each observation line to its write (`obs.write_id`).

## Decision

1. **A third read route.** `GET /api/activity` sits beside `/api/graph` and
   `/api/review` (`READ_ROUTES`), with their token, `Origin`, `Host`, method, query,
   error, 256 KiB and blocking-thread rules (decision 1 and 2 of the read routes note).
   It answers the `Activity` type of `docs/contract/api-v1.json`. The route is named
   `activity`, not `trace`: `/api/trace` is the paged call history of live activity.
2. **A write is a row of the `write` table.** That is a `note_append` the write log
   recorded and the index read, so a log entry for a write that never completed is not
   listed (DESIGN.md 8.5). It is an AI write when its author's kind is `ai` or `mixed`
   (an agent, alone or acting for a person). A person's own writes are not listed. Only
   the vaults the caller reads (`Ctx::vaults`, contract 7.3) are queried, so a write to
   any other vault is never counted, named or paged over.
3. **Its lines are those the index attributes to it, as `read` serves them now.** The
   line ids, categories and tags come from `obs`. The text comes from the vault
   module's `read` at `detailed` for the same caller, as `/api/review` reads it (the
   shared `review::scan`), once per note per page. A line the note no longer holds
   (edited or removed since) is left out, and the write stays in the list with the
   lines that remain. A write is listed only while the index attributes at least one
   observation line to it: the index keeps a write while one of its lines is still in
   its note at the path it wrote, so once all of them are gone, or the note moves, the
   write leaves the list at the next index (until then, if the file changed first, it
   may be listed with no lines). A write that added only relations is not listed: a row
   shows observation lines, and relation lines have none of their own in the index.
   The text is never taken from the write log, which
   holds only what was sent, not what the note says now.
4. **Filters.** All filters apply together.
   - `agent` matches the author's actor (`agent:juno`) or its name (`juno`), exactly.
   - `vault` is one vault the caller reads. Any other value is `not_found`, worded as
     for a vault that does not exist.
   - `provenance` keeps the writes with a line of that tag, and shows only those lines.
   - `since` and `until` take a day (`YYYY-MM-DD`, UTC; `since` from its first second,
     `until` through its last) or an RFC 3339 time, and include both ends. DESIGN.md
     8.5 has the live view ask for `since=<newest t>` and merge the rows; since the
     newest write comes again, `write_id` is the key to merge by.
   A filter that matches nothing gives an empty list, not an error.
5. **Pages are keyset pages.** The order is time (newest first), then vault, then write
   id. The cursor is the tools' (`crate::mcp::cursor`), bound to the filters (`limit`
   left free), and it holds the place of the last write sent. So writes made while a
   person pages back appear on the first page, not as a shift of later ones. Write times
   are whole seconds, so a write made in the very second of that place may sort after
   it. The cursor does not expire: the place it holds stays a place in the order
   whatever writes come or go, so a page after it neither repeats nor skips a write
   that is still listed. Limit 1 to 200,
   default 50 (the UI's page). A page holds fewer writes when the answer would pass
   256 KiB, and a write too long alone has its lines' text cut, with `cut: true`.

## The curation backend

The M3 curation backend (`src/vault/curation.rs`, pull request #80) writes for the
person and computes the review queue. It has no reader of agents' writes, so this route
reads the catalog and the vault directly, as `/api/review` does. It writes nothing.

## Not changed

No tool's arguments, answers or errors change. The catalog's schema does not change.
The `Activity` view in `ui/` (`ui/src/activity/`) already calls this route by name and
shows it once `activity` is among the generated routes.
