# The UI's read routes: `GET /api/graph` and `GET /api/review`

- Date: 2026-12-21
- Decided by: the owner, in issue #34 ("Embedded Brain Inspector UI", owner-requested);
  the shapes are those of `docs/ui/DESIGN.md` section 16, and the choices below were made
  by the pull request that adds the routes and are open to review there
- Status: in effect from that merge (milestones M2 and M3 of #34). Extends
  `docs/decisions/2026-12-21-embedded-ui.md`; contract row 99

## Why

The Brain Atlas draws every note of a vault at once, with counts per note (lines, lines
valid on a day, provenance, author kind, drift, superseded lines) and the edges between
notes. The Review Inbox lists the lines a person should look at: defects, drifted
anchors and unreviewed inferences. No tool answers either. `search` needs a query and
returns lines, `map` returns code structure, and `status` counts across vaults. Calling
`read` and `links` once per note from the page would make hundreds of requests per view.

## Decision

1. **Two read routes beside the tool routes.** `GET /api/graph` and `GET /api/review`
   take their parameters in the query string (each at most once and not empty; an
   unknown one is `invalid_argument`) and answer the `Graph` and `Review` types of
   `docs/contract/api-v1.json`. They take the same token, `Origin` and `Host` checks as
   every `/api` route. Any method but `GET` is 405 with `Allow: GET`. Errors are the
   body of contract 3.3, with the status `api-v1.json` gives each code. An answer is at
   most 256 KiB. A page holds fewer notes or items. A note or item too large alone has
   its longest parts halved until it fits (edges, then titles, sources, ticks, a line's
   text or reason), with `cut: true`. What names the page (paths, ids, the cursor) is
   never cut; an answer that still does not fit is `internal`.
2. **The caller and reach are the tools'.** Each request opens a reader session for the
   caller the server established (`Ctx::open_as`), with the config of the request, and
   reads only the vaults `Ctx::vaults` lists (contract 7.3). A vault outside them is
   `not_found`, worded as for a vault that does not exist. Nothing of it is counted,
   named or linked to: an edge to it, a pointer from it and a note in it are all left
   out. Errors lose root paths as tool errors do. A route runs on a blocking thread,
   at most four at once per server; the server's shutdown waits for them like a tool
   call.
3. **`/api/graph` reads the index.** Its notes, counts and edges come from the catalog's
   `note`, `obs`, `rel`, `link` and `author` tables, so the graph is as current as the
   index, like `search`, and with no catalog it is `not_indexed`. The fields:
   - `valid_lines` follows `search`'s `as_of` rule. Without `as_of` it counts the lines
     valid today, undated lines included.
   - `kinds.ai` counts AI authors, also when acting for a person (`mixed`); an unknown
     author counts in neither kind.
   - `cites` is true when a `src:` citation resolves, as citation edges need.
     `categories` read `[superseded]` as `supersedes`, as `read` does.
   - A relation edge is any note-to-note pointer except `src` (a citation edge),
     `supersedes` and `endorses`. The inspector loads those from `links`.
   - With `as_of`, an edge is kept when the line that carries it is valid that day; a
     relation needs a valid line in both notes.
   - Without `vault` the answer is the overview: each readable vault with its count of
     notes, and no notes or edges. With `vault`, notes come 200 to a page in path
     order, grouped by top folder.
   `tests/ui_api_graph.rs` checks, for every caller, that each note listed is one
   `read` serves with the same counts, and that its edges are those of `links`.
4. **`/api/review` applies the queue rule of DESIGN.md section 8.5 to what `read`
   serves.**
   - Each line's facts (tag, citations, unsourced marker, anchors and their drift, the
     lines that supersede it, its text) come from the vault module's `read` at
     `detailed`, as the `read` tool gives them to the same caller.
   - The `[endorsed]` and `[supersedes]` pointers at a line, and the anchors of the lines
     that carry them, come from the catalog. Only notes where the index holds something
     to review are read.
   - Defect means no tag, or no evidence (the rule `status.vault.defects` counts by).
     Drift means an anchor that is `changed`, `gone` or `unresolved`. Inference means an
     `#inferred` or `#hunch` line.
   - A readable `[endorsed]` or `[supersedes]` line at a line takes it out as a defect
     and as an inference. A drift item leaves when a `[supersedes]` line replaces the
     line, or when every drifted anchor has a reviewing line with an anchor to the same
     target whose drift is `none`.
   - `total` is the length of the queue the query names, for the sidebar badge.
5. **The UI calls them through one typed method.** `client.get(route, query)` in
   `ui/src/api/client.ts` builds the query string and shares the token, error and abort
   handling of `client.call`, so `client.ts` stays the UI's only `fetch` caller. Its
   types come from the routes of `api-v1.json` that have a `query` type
   (`GET_ROUTES`, `GetQuery`, `GetResult` in the generated `ui/src/api/generated.ts`),
   so a later read route is typed once its block is in the file.
6. **The cursor is the tools'.** It belongs to the route and its parameters (`limit`
   left free, as with the tools), and it is checked against the heads `links` uses:
   the indexed head of every tracked ref, each repository's derived head, and a digest
   of the indexed notes of the vaults the caller reads. A review cursor is also checked
   against the files the queue was read from. It expires (`cursor_expired`) when any of
   these changes: a sync that moves drift, a note changed in the index, or a file of the
   queue edited on disk. A change in a vault the caller cannot read never expires it,
   so the cursor says nothing of that vault.

## The review seam

The M3 curation backend (`src/vault/curation.rs`, pull request #80, open when this was
written) computes the same queue from the vault files, for its triage writes. Only one
function decides what is in the inbox: `review::queue`. When that backend merges, its
body becomes a call to the backend's queue, and the paging, size cap, JSON and tests
stay as they are. The rule and the order are the same in both (kind, then vault, note
and line), so the answers do not change.

## Not changed

No tool's arguments, answers or errors change. The routes write nothing. `/api/events`,
`/api/activity` and `/api/session/*` belong to other parts of #34.
