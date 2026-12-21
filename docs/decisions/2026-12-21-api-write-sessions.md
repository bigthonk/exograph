# The UI's write sessions: `POST /api/session/new`, `DELETE /api/session/<id>`

- Date: 2026-12-21
- Decided by: the owner, in issue #34 ("Embedded Brain Inspector UI", owner-requested);
  the routes and the rule are those of `docs/ui/DESIGN.md` section 8.4. The choices
  below were made by the pull request that adds the routes and are open to review there
- Status: in effect from that merge (milestone M3 of #34). Extends
  `docs/decisions/2026-12-21-embedded-ui.md`; contract row 101

## Why

The write log records, with each write, what the server served that session before it
(contract 5.2). Until now every API call of a credential ran in one API session, so a
person's note written from the UI would record everything the tab had browsed: the
atlas, the inbox, notes opened and closed. The composer needs a read-set of its own,
holding the target note and the sources the person opened while writing. Design spec
8.4 also fixes what a UI write is: a person's, with stated lines only.

## Decision

1. **A write session is a session of its own.** `POST /api/session/new`, with `{}` or
   no body, answers `{ "session": "<id>" }`, 32 lowercase hex digits (128 random bits).
   A tool call with the header `Exograph-Session: <id>` runs in that session. It has its
   own read-set and its own write-log session, as an MCP session does, and its calls
   run one at a time. Without the header a call runs in the credential's one API
   session, as before.
2. **It ends with its write.** A `note_append` that succeeds in it ends it. A refused
   or failed one leaves it open, so the composer can read the note again after a
   `stale_checksum` and resubmit. One `note_append` runs in a session at a time:
   another sent while one runs is `403 refused`, so a session never writes twice (a
   double submit, or a retry after a timeout). A request abandoned during its
   `note_append` (the client went away) ends the session, since the write may still
   land; the composer opens a new one and reads the note again. `DELETE /api/session/<id>` ends it (a
   cancelled composer), answering `200 {}`. So does five minutes without a request,
   counted from the end of its last call, unless a call is still running in it. A
   reaper started with the first write session ends idle ones every minute, so an
   abandoned composer does not hold its catalog connection until the next request.
3. **It is its credential's.** Only the credential that opened it can use or end it.
   Any other credential, an id never opened and one that has ended all get the same
   `404 not_found`, so an id tells nothing about another credential's sessions. Under
   `exograph ui` the one person's token is the credential.
4. **It counts toward the session caps.** Hosted, as section 8.4 says, write sessions
   count toward the caps of MCP sessions (contract 7.4). A line of credentials (an
   issued credential and those exchanged from it) may have 32 sessions open, MCP and
   write sessions together, and one more of either is `429 refused`. The server's total
   (128) is shared the same way, and one more is `503 refused`. Both caps are the ones
   the server measured from its free file descriptors at start, so they are lower when
   few are free. A write session holds what an MCP session holds (a catalog connection
   once it has run a tool), so the descriptor budget covers both. A session idle past
   its time, and not in a call, makes room. One that has ended while a tool call still
   runs with it (after `DELETE`, or when its request was abandoned) keeps its place
   until that call ends. Under `exograph ui`, with one person, the person may have 32
   write sessions.
5. **A UI write is a person's stated lines.** `POST /api/note_append`, with or without
   the header, writes only for a person chain of one (`person:<name>`); any other chain
   is `403 refused` (an agent writes over MCP). Every observation's `provenance` must
   be `stated`, else `400 invalid_argument` on `observations[<i>].provenance`. A
   `model` field is dropped, because a person writing has no model. These checks come
   before the tool runs, so a refused write leaves no file and no log entry. It is
   the rule of the M3 curation module (`src/vault/curation.rs`: `require_person`, and
   `append_stated`'s `#stated` lines), applied where `/api/note_append` runs, in the
   one tool path every API call takes (`Handler::run`). The curation functions run on
   a session in process, for the routes built on them.
6. **The client.** `ui/src/api/client.ts` gains `openSession()`, `closeSession(id)` and
   `CallOptions.session`, which sends the header on a tool call; the other routes never
   send it. `closeSession` resolves for a session that has already ended, since either
   way it is gone. The contract's `Empty` type (`additionalProperties: false`, no
   properties) is generated as `Record<string, never>`.

## Not changed

MCP is not changed: an agent's `note_append` over `/mcp` is answered as before. Its
`429` and `503` for a full line or server now say that the count includes the web
UI's write sessions; without `--ui` there are none.
`tests/ui_api.rs` now compares a write over both transports for people only, and
checks that the API refuses every other chain in every vault. No tool's arguments,
answers or errors change. `GET /api/session` is unchanged; `/api/session/new` and
`/api/session/<id>` are new paths beside it.
