# The review inbox's triage routes

- Date: 2026-12-21
- Decided by: the owner, in issue #34 ("Embedded Brain Inspector UI", owner-requested);
  the writes are those of `docs/ui/DESIGN.md` sections 8.4 and 8.5, and the choices
  below were made by the pull request that adds the routes and are open to review there
- Status: in effect from that merge (milestone M3 of #34). Extends
  `docs/decisions/2026-12-21-api-read-routes.md`; contract row 102

## Why

The Review Inbox lists defects, drifted anchors and unreviewed inferences. A person
accepts a line, corrects or supersedes it, or dismisses it. Those writes are
`note_append` of an `[endorsed]` or `[supersedes]` line, with human provenance. The
page needs the draft, the checksum it was shown, and one route per action, so the
server applies the curation rules rather than trusting the page to assemble the
`note_append`.

## Decision

1. **Four POST routes beside `GET /api/review`.** `POST /api/review/draft` reads one
   observation and returns the correction draft. `POST /api/review/accept`,
   `/correct` and `/dismiss` append the review. Each takes `Content-Type:
   application/json`. Any other method is 405 with `Allow: POST`. Errors are the
   body of contract 3.3, with the status `api-v1.json` gives each code.
2. **The write is `note_append`.** Accept, correct and dismiss call
   `vault::curation::triage`, which appends through `note_append` only. The line is
   `#stated`, the caller is a person chain of one, and `model` is absent. The call
   uses the same caller and lease as `POST /api/note_append`, and a successful write
   nudges the indexer. Hosted, the write lock is held around the `note_append` only,
   not around the checks before it, which read every vault the caller reads to find
   the inbox item. Other sessions' writes and the commit tick wait for the write
   alone.
3. **`Exograph-Session` names the write session.** A triage call with the header
   runs in that write session, as a tool call does, so the draft and the write
   share one read-set. An id that is not an open session of this credential is
   `not_found`. A successful accept, correct or dismiss ends the session; a
   refused or failed write leaves it open. Without the header the call runs in
   the credential's API session, as a tool call without the header does. The
   Review Inbox always opens a write session and sends it.
4. **Reach is the tools'.** A vault the caller cannot read is `not_found`, worded
   as for a vault that does not exist. A caller that is not a person chain of one
   may draft a line it can read, and is `refused` on a write. The checksum the
   person was shown is required on a write.
