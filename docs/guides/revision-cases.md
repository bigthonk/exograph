# Capture correction cases

The portable Rust service can retain the note graph just before an authorized
`note_append` supersedes a line. Capture defaults off. It works across stdio
and hosted MCP processes sharing a root and its write lock. The eight v2 tools
and their answers stay the same. This covers capture, authorized case reading
and explicit reviews of the
[correction case design](../decisions/2026-12-27-replayable-corrections.md).
Export is separate work.

## Enable one vault

As the project administrator, use a private root. Stop writers, including
local clients. Put a regular file named `revision-cases.json` beside
`exograph.toml`. Use at most 4096 bytes. For example, to keep seven days of cases for one project,
use the following file.

```json
{"project":"fair","scope":"org","retention_seconds":604800,"readers":["person:bea"],"reviewers":["person:bea"]}
```

- `project` must match the configured organisation. Use a separate root
  and a distinct name for each project.
- `scope` is one exact vault ID. A writer must have normal write access.
  Only that vault's decision graph and its same-vault served notes are in
  scope, even when the writer can read more.
- `retention_seconds` is a whole number from 1 through 31536000. Install
  policy changes atomically. Removing the file even briefly while a writer
  runs can purge all cases. Shortening retention also shortens the lifetime
  of existing cases. Increasing it cannot extend a recorded expiry.
- `readers` is optional (default `[]`). Each entry is a canonical caller chain
  (such as `"person:bea"` or `"person:bea > agent:helper"`) granted case read
  access. A vault read grant alone gives no case access, and a case read grant
  still requires current vault read access to `scope`.
- `reviewers` is optional (default `[]`). Submitting or amending a judgment
  requires both lists to include the exact chain and current vault read access.
  Remove a reviewer to stop further submissions, including retries. Removing
  a reader or their vault access also stops history reads. Changing grants
  preserves attributable history for remaining readers.

Run `exograph sync --root ROOT --no-fetch` with the service stopped to establish
a baseline, then restart. Use a single authoritative root with reliable file
locking, atomic rename and directory sync. Run all writers from the portable
Rust source with this feature. Older releases, the original Rust program and
the native Rattle programs bypass capture. Protect the root, policy and
service logs from other users.
Do not include the private store in vault Git, exports or unmanaged backups.

## Inspect and purge

The service owns `ROOT/.revision-cases/` (0700, files 0600). Access belongs
to the root administrator. A vault grant alone gives no case access. Stop
writers and run the sync command before inspecting the store. Capture
diagnostics go to standard error. Sync can exit successfully even when
capture fails. If the write lock is unavailable, sync reports that it
skipped maintenance. Stop remaining writers and retry. If sync reports
a gap, investigate it and run sync again. Treat an unverifiable store as
unavailable. Inspect only unexpired pins
listed in `head.json` matching the project and scope. Each pin's `id` is the
SHA-256 hex digest and filename of an immutable JSON batch.
Verify the digest before use. A missing or damaged pin means a gap. Never
read `next.json` as committed data.

Expiry runs on the next scoped write, indexer tick or sync with the write
lock available. A stopped root needs a sync to remove expired files.
A case is unavailable at its expiry even if physical cleanup is delayed.
To opt out and purge, stop all service processes, remove the policy and
run the sync command. Check that only the `format` marker remains. For an
immediate offline purge remove the private directory too. This leaves the
ordinary notes and their write logs alone. Purge before changing scope or
project and before deleting underlying material.

Look for `revision case gap` on service standard error and in the private
`gap` file. The file holds only the last reason and stays until purge. Its
presence means the history may be incomplete, even with no pins. It can
also indicate a failed attempt that never reached commit. When
storage itself fails, only standard error may be available. For a vault
scan failure check read access to the scoped vault and notes. For a private
storage error check permissions and space in the store. Invalid policy
includes links, oversized files and files the service cannot read. After
fixing a problem, stop writers and sync again. Missing targets, capture limits and
failed publication leave the normal append result intact. A pending commit
can recover only with its exact write log identity and expected vault state.

An import, manual edit, deletion or write that bypassed capture leaves a
gap. The next check keeps cases whose note versions are still present or
connected to the present by logged appends. It removes cases that depended
on lost versions. Invalid policy or a scan failure suspends capture while
stored expiry still applies. Torn log lines, repeated write IDs and missing
or rejected authors leave a gap and set `before.complete` to false on later
captures. These snapshots omit evidence tied to ambiguous IDs. This flag
covers the log and author inputs to that snapshot only. External edits racing
service writes and independent clones merged later are unsupported. Edits
made and undone between checks cannot be observed.

## What is retained

The service stages a batch under the root lock before logging the write.
Publication follows the durable note rename. All events in a batch share
one `before` graph. The service resolves new pointers against the planned
note and requires a matching occurrence in that earlier graph. A pointer
to a sibling with no prior occurrence leaves a gap. Repeating a pointer in
one line names the same relationship. Identical lines at different line
numbers give distinct occurrences. Use a supersedes observation with a line
pointer. A whole-note relation has no prior line and leaves a gap.

The private v1 batch carries project, scope, write ID, vault commit order,
server UTC `recorded_at` and events. Each event names a prior and a replacing
revision by note path, checksum, line ID and one-based line number. Observation
dates and effective intervals are separate. In `before`, note numbers index
the `notes` array from zero. Join `lines` and directed `relations` on note
number and line number. Whole-note destinations have no target line ID.
Join `served` to lines by write ID, keeping the served checksum. The
`writes` array gives write order and each write’s journal timestamp
(`log_time`, which can precede the lock wait). The case’s `recorded_at` is
taken under the lock. `through` is the highest numbered write represented
in this graph (zero if none). A failed write can spend an order.
The snapshot retains unlinked decisions too. It contains no note bodies,
bearer credentials or reviewer judgments. Hand-written brackets can contain
prose. The service stores a null category for a label outside the writer’s
category syntax and keeps the occurrence and its revision.

Each scoped append and maintenance pass scans at most 4096 vault entries
and 8 MiB of notes. Non-note entries count towards the traversal limit.
The scan leaves out symlinks, non-UTF-8 names and names with a backslash.
A link in place of the vault’s own `.exograph` prevents a trustworthy scan.
Maintenance also checks retained digests under the write lock on each pass.
To limit memory before parsing a correction, the service allows 100,000
combined file starts, newline bytes and `[[` pairs in each of the old and
planned vault states. Corrections, crash recovery
and external change checks may scan up to 8192 entries and 16 MiB under
the write logs and authors. Plan for this limit before enabling capture.
The log is append-only. Once it exceeds the limit, new cases stop even
after all cases expire. Do not truncate the journal to free space.
If the journal cannot be checked, an unpublished batch remains unavailable
until it can be verified or its pins expire.

Each batch holds at most 4096 events and 8 MiB. The store retains up to
128 batches and 32 MiB of batch data. At capacity a new batch is skipped
with a gap until space is available. The service also needs temporary
space for atomic writes. See the [live check](../../eval/revision_cases/README.md#live-capture).

## Read captured cases

When serving the HTTP API (`exograph serve --http <addr> --ui` or `exograph ui`),
authorized readers can list and paginate committed cases through `GET /api/cases`
(specified in the additive [cases-v1 contract](../contract/cases-v1.json))
without changing `docs/contract/api-v1.json` or the eight frozen v2 MCP tools:

- `GET /api/cases[?cursor=<c>&limit=<1..200>]` lists unexpired committed cases in
  commit order and reports store-level completeness (`complete`: boolean,
  `status`: `"partial"`, `"complete"`, or `"incomplete"`, optional `gap`
  diagnostic).
- `GET /api/cases?event=<id>[&cursor=<c>&limit=<1..200>]` returns the frozen
  pre-change eligible decision revisions (excluding the corrected source itself,
  preserving unlinked controls, historical validity and inclusion reason
  `"decision"`) and directed typed paths (`mentions`, `src`, `served`, etc.,
  keeping whole-note targets distinct from exact line occurrences).
- `before.complete` reports capture snapshot completeness only and stays
  invariant across page sizes and byte cuts. Page/chain `status` is `"partial"`
  on healthy intermediate pages (`more: true`), `"complete"` only on a terminal
  page (`more: false`) with no capture gap, graph/path limit, or response cut
  along the cursor chain, and `"incomplete"` with distinct `incomplete_reasons`
  (`"incomplete_capture"`, `"graph_limit"`, `"path_limit"`, `"response_cut"`)
  whenever an omission occurred. Because pagination is stateless, end-to-end
  delivery completeness still requires the client to verify every page once
  from `cursor = null` through `more = false`.
- Callers without both an explicit `readers` grant and current vault read access
  receive a generic `404 not_found` without revealing store state, counts,
  identifiers or query validation details. Both are read from
  `revision-cases.json` and `exograph.toml` when the reader starts, and again,
  with the time, after it has waited for the write lock to persist a shortened
  expiry. A grant or a team membership withdrawn while a request waits ends in
  the same `404`, and a case that expires during the wait is reported as
  expired by that request.
- Cursors are opaque and bound to the route, event, page size (`limit`), caller
  chain, immutable snapshot (including effective expiry), offset, prior
  cut/truncation flags, and caller permissions. Replaying another identity's
  cursor or changing `limit` returns `400 invalid_argument`; tampering with
  offset or flags, or changing permissions, snapshot, or retention, returns
  `410 cursor_expired`. Earlier response cuts propagate through subsequent pages
  as `"response_cut"` without conflating with `"path_limit"`.
- Store and expiry diagnostics:
  - Expired cases return `410 case_expired` while their pin remains on disk and
    when resumed with a cursor whose original expiry has elapsed. After
    maintenance physically purges expired pins, a fresh lookup without a cursor
    returns `404 not_found` on a clean store (or `503 case_unavailable` when a
    store gap or damaged boundary is present).
  - A damaged gap marker (truncated, unreadable, control characters, or empty
    detail after `revision case gap:`) makes both list and detail endpoints
    return `503 case_unavailable`, even when active pins exist.
  - A valid store gap marker causes list to return `200` with
    `status: "incomplete"`, `complete: false`, `incomplete_reasons: ["store_gap"]`,
    and `gap`; detail still serves matching digest-verified active pins and
    returns `503 case_unavailable` for any absent valid event ID.
  - Damaged manifests (including duplicate pin IDs, duplicate event IDs across
    pins, missing/invalid vault fingerprint, or aggregate retained bytes above
    32 MiB, counting what every pin line declares, a malformed one too) return
    `503 case_unavailable`. A pin whose manifest line gives another `at` than
    the `recorded_at` of its digest-verified batch, or whose batch lists one
    write twice, counts as corrupt. When a valid manifest mixes healthy
    active pins with missing or corrupt pins, list returns `200` with
    `status: "incomplete"`, `complete: false`, and
    `incomplete_reasons: ["missing_or_damaged_boundary"]`, while an all-damaged
    list or a detail request for a missing/corrupt case returns
    `503 case_unavailable`. The reader never reconstructs absent state from
    current vault files. See the
    [live reader check](../../eval/revision_cases/README.md#live-case-reader).

## Review a decision

Only an explicit submission writes a judgment. Viewing, inspecting or
skipping a decision leaves it unknown. A later edit does too. The graph,
personal progress and the eight MCP tools remain unchanged. Keep this
history separate from the evidence you show an independent reviewer.

Use the same bearer and origin as for `GET /api/cases`. See the
[cases-v1 request and response schemas](../contract/cases-v1.json). The examples use
shell variables for the service origin and token and require jq. In the
hall fixture the first case has a single page of candidates with the
default page size. For a larger case, follow the case cursors to find the
exact occurrence. Check its contents and the evidence before submitting.

```sh
get_case_json() { curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE$1"; }
event=$(get_case_json /api/cases | jq -er '.cases[0].event')
page=$(get_case_json "/api/cases?event=$event")
candidate=$(printf '%s' "$page" | jq -er '.items[].candidate.revision | select(.note=="seating.md") | .handle')
evidence=$(printf '%s' "$page" | jq -er '.correction.revision.handle')
key=$(openssl rand -hex 16)
body=$(jq -nc --arg event "$event" --arg candidate "$candidate" \
  --arg evidence "$evidence" --arg request_id "$key" \
  '{$event,$candidate,$evidence,$request_id,verdict:"revise"}')
curl -sS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  --data "$body" "$BASE/api/cases/review"
get_case_json "/api/cases/reviews?event=$event"
```

`POST /api/cases/review` accepts exactly those five fields plus optional
`amends` and `verifies` review IDs. Choose `revise`, `retain` or `uncertain`.
Use the decision handle captured for this event, even after later appends.
The decision must still have its captured line ID at the same line number
in the same note. The correction itself and unrelated appends can change
the note checksum without preventing review. A supersession of that decision
anywhere in the scoped vault prevents new judgments and amendments. The
service checks the current scoped notes under the write lock, with the same
100,000-row budget as capture. Saved judgments keep their original handles.

The review page shows the decision text only when it can verify that
occurrence. Until then, or if the decision was replaced, the card cannot
start a judgment or amendment. Unavailable decisions without a judgment
are counted separately from work still to do. Refresh the case to check
again after the index catches up.

As evidence use the correction line handle, a captured
pre-change line or note handle, or an exact pre-change note reference.
For the last form, take the checksum from a note read, for example

```json
{"project":"fair","vault":"org","note":"sources/plan.md","checksum":"sha256:<64 lowercase hex digits>"}
```

A successful POST returns the record with status 200. It includes the
event, candidate, verdict, resolved evidence revision (including handle),
any links, a stable `id`, the authenticated `reviewer` chain, `identity_trust`
(`credential` or `local`), server UTC `recorded_at` and `provenance`.

- A person records `human`, an agent `agent_reported`. Local identity comes
  from the server's startup flags.
- To explicitly corroborate another current record, send its ID as
  `verifies` with the same event, candidate, verdict and evidence. Both
  records must use hosted credentials. The verifier must be a person outside
  the original chain, and none of its agents may act for them under the
  current configuration. The new `independently_verified` record documents
  that second attestation at submission time. It cannot establish the truth
  of the evidence or resolve a disagreement automatically.

`GET /api/cases/reviews?event=<id>` returns `{"event":"…","reviews":[]}`
when nobody has judged the case. Otherwise the array holds all submissions
in commit order, including disagreements and superseded judgments. For
each candidate and (reviewer chain, trust) pair, use the last record as
current. Keep all reviewers separate. To amend your own latest judgment
include its ID as `amends` and generate a new key. A new client needs no
earlier session.

- On a lost acknowledgment retry the same submission with the same
  `request_id` (32 lowercase hex digits, unique per reviewer, trust and
  capture batch). Even after a later edit or amendment this returns the
  original record if access still holds.
- A reused key with different content, a changed candidate, a missing or
  outdated amendment link or invalid verification returns
  `409 review_conflict`. Fetch history again, check the latest revision and
  ask the reviewer to decide. Never silently retarget.
- Malformed fields can return 400. Denied grants, missing or out-of-scope
  targets and unavailable evidence return generic 404. Expired and damaged
  cases follow the case reader's errors. A busy lock, failed scan, damaged
  history or full history returns 503. Never interpret failure as no reviews.

The private store keeps one checksummed `reviews-<pin>` file per reviewed
batch, at most 255 KiB including metadata, so a history fits in one answer.
Only references and metadata are saved. Reads and writes take the root
write lock and check current vault access and the scoped versions through
the bounded note and journal scans described above. Loss of a required
version withholds the whole batch's history. Maintenance sweeps the file
with its pin on expiry, loss of underlying material or opt-out. Reviews
never extend the pin lifetime. Protect these files like the pins. A deleted
history file cannot be distinguished from a batch never reviewed.
