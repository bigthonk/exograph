# Resume a correction check in Review

After saving a **Correct** or **Supersede** write in **Review** (`g`, then `r`), the
**What needs review?** panel lists incoming note relations to the corrected note in the
same vault so you can inspect affected decisions. You can also reopen a correction check
later from its Review URL (`?vault=<vault>&note=<path>&line=<id>&correction=<id>`).

## Resuming across visits

1. Open any note in a direct or indirect path to inspect its line in Inspector.
2. When you have finished checking a dependent, choose **Mark inspected** on that row.
   Opening the panel or following a link does not mark a dependent automatically.
3. For long lists, choose **Load more links** to check up to four pages (50 incoming links
   per page, 3 hops). Press **Cancel** or **Escape** to stop a pending page.
4. If you leave and return later, the panel re-verifies your access and the correction,
   loads the first page fresh from the server, and restores your **Inspected** marks for
   any visible dependent still at the same revision.
5. Choose **Load more links** to resume checking later pages. Items you previously marked
   on those pages restore once loaded if their revisions still match.
6. Choose **Mark unresolved** on a row to unmark it, or **Clear progress** to remove your
   saved marks for this correction in this browser.

## What reopens or stays unresolved

- **Changed dependents reopen automatically.** Progress is keyed by project (vault),
  caller, correction, dependent identifier (note path plus `line_id` or line range) and
  the dependent note's SHA-256 checksum. When a dependent note changes while its dependent
  identifier stays stable (for example, an append to that note), it returns to unresolved
  with a **Reopened · changed** badge until you inspect and mark the new revision. If the
  dependent line itself is edited so its `line_id` or line span changes, it appears as a
  new **Unresolved** item while the older saved check remains unmatched until cleared.
- **Replacement corrections start fresh.** If the correction is later superseded by a
  newer correction, the panel warns that the correction was replaced and links to the
  replacement (when readable). Progress from the earlier correction never carries over.
- **Unread pages and incomplete paths stay visibly unresolved.** Unread pages, the
  4-page / 50-edge / 3-hop search bounds, cut edges, missing intermediates, shortened
  source notes, and mid-pagination note changes always keep the check visibly incomplete,
  even when every currently loaded dependent is marked inspected.
- **Missing data is distinct from a negative result.** Unavailable `links` data shows an
  error with **Try again**. An unreadable or unverified correction shows a verification
  notice without querying links. Incomplete pages never report `"No matching links found"`.
  Only a complete walk with no matching edges reports a negative result.

## Privacy, access boundaries and limits

- **Personal and local to this browser.** Progress is stored only in `localStorage` as one
  key per `(caller, correction, dependent)` under `exograph.review.impact.1.` (with a
  bounded in-page fallback if browser storage is blocked). It never calls `note_append` or
  any write endpoint and leaves graph decisions untouched.
- **No note text is stored.** Storage holds only caller identity metadata, project
  (vault), note paths, line identifiers (or line ranges) and SHA-256 note checksums. Note
  bodies, titles and auth tokens are never written to storage.
- **Per-caller and per-project isolation.** Different signed-in callers (actor, delegation
  chain, mode or trust) and different vaults keep separate progress. Unreadable vaults and
  cut or unreadable replacement pointers are never queried or displayed.
- **Browser-scoped limits.** Progress does not sync across browsers, devices or different
  origins/ports, and clearing browser storage removes it. Anyone with access to the same
  browser profile can inspect `localStorage` references until cleared. Stored entries are
  bounded across callers and UTF-8 size (up to 20 callers, 100 corrections per caller, 250
  dependents per correction, and a 256 KiB total UTF-8 byte budget across keys and values,
  favoring recent checks). The browser applies these limits on successful writes.
  Concurrent edits to the same dependent are not coordinated between tabs, so use one tab
  for that item.
- **When browser storage is blocked.** A warning appears. A mark that could not be saved
  lasts only for this page, and reloading drops it.
  **Mark unresolved** and **Clear progress** remove a saved check only when this page has
  read it. The page reads the saved checks when the panel opens, after each of its own
  saves, and again when you ask for a removal. What happens when storage fails at that
  moment depends on whether the page had read them before:
  - _It had._ The check is hidden, and the removal is retried on the next edit of the same
    correction while the page is open. The retry is for the one saved check the page had
    read before you asked, told by its revision and its time of saving, and the stored
    value is compared again directly before it is deleted. Any other saved check stays
    and shows as inspected. That holds for a check saved again later, in this tab or
    another, also at the same revision, whether or not the browser told this page of the
    other tab's save. It also holds for a check that another tab had saved again before
    you asked, if this page had not read it by then. If the page had read that nothing
    was saved for a dependent, undoing an unsaved mark on it just drops that mark.
  - _It had not._ This is a page opened while storage could not be read, a page that
    saved a check and could not read storage afterwards, or a correction that is no
    longer among the 100 this page read last. Nothing is removed and nothing is kept for
    later. Every mark stays, also an unsaved one made on this page, and the panel says:
    "Not removed. Your saved checks cannot be read right now, so what you marked stays.
    Try again once they can be read." Choose the same action again after storage
    recovers.

  Unsaved marks and waiting removals have the same limits as saved checks, and the newest
  are kept. Reloading drops waiting removals, so those checks show again. Two saves of one
  check in the same millisecond at the same revision are the same stored value and are
  not told apart. The browser has no single step that compares and deletes: a save by
  another tab that the browser has not yet shown to this page at the moment of the
  comparison is not seen. This is the lack of coordination named above.

- **Resuming long lists.** Server pagination cursors are not reused across restarts, so a multi-page review
  reloads from page one before advancing with **Load more links**.

## Evidence-backed decision review (captured cases)

When revision case capture (`revision-cases.json`) is enabled and the signed-in caller
has case read access (`readers`) and vault read access to the configured `scope`,
**Review** lists active captured correction cases (**Decision review cases**) and
**What needs review?** opens the captured pre-change case for a matching correction URL
(or `?event=<64-hex-event-id>`).

- **Separate states.** Personal browser inspection (**Inspected** / **Not inspected**)
  stays independent of service verdicts (**Unreviewed**, **Revise**, **Retain**,
  **Uncertain**). **Skip** defers a candidate locally without submitting a verdict.
  Viewing a page, following links, marking inspected, or skipping never submits a
  verdict and never edits graph notes.
- **Decision freshness.** A detailed read must confirm the same note, line number
  and line ID with no supersession. An unrelated append leaves that decision
  reviewable. Unavailable cards cannot start a judgment or amendment and do
  not add to the unreviewed count. Earlier verdicts and exact retries remain.
- **Explicit evidence and confirmation.** Choosing **Record judgment** or
  **Amend judgment** requires selecting a verdict, selecting or looking up an explicit
  evidence reference (a captured handle or a pre-change `{ project, vault, note, checksum }`
  reference — never note body text), and confirming before sending `POST /api/cases/review`.
- **Independent review.** Other reviewers' judgments, disagreements, and
  `agent_reported` verdicts remain hidden for each candidate until the signed-in reviewer
  submits their own judgment for that candidate.
- **Presentation order and exposure.** Assigned candidate presentation order, skipped
  handles, and which candidates actually entered the viewport or were interacted with
  (`shown`) are stored locally under `exograph.review.case-session.1.` using opaque
  64-hex handles only, strictly separate from service verdicts. Verdicts are never
  stored in browser storage and are recovered from `GET /api/cases/reviews` by any fresh
  authorized client.
- **Retries, conflicts, stale revisions and access loss.** Ambiguous submission failures
  (network, 429, 503, 500) mark the candidate **Unconfirmed** and keep the frozen
  confirmed payload and its 32-hex `request_id` in tab memory across editor close,
  pagination restarts, transient read failures, history checks and case refreshes.
  While a save is pending, the panel blocks navigation and incoming sign-in links
  for up to 30 seconds. A timeout leaves the outcome unknown and permits an exact
  retry or confirmed departure. Signing out always clears the panel and the retry
  immediately, even during a save. Reloading or closing the tab can discard the
  retry even if the browser cannot show its warning. Access loss and case expiry
  clear it immediately. A successful POST ends the wait to leave. History reads
  have their own 30-second limit and determine the current verdict, so a later
  amendment is never overwritten. `409 review_conflict` immediately
  invalidates cached verdicts and reloads history and note freshness without silently
  retargeting or overwriting history. On submission `404 not_found`, restricted case data
  is immediately withheld until read authorization is re-verified, and failed or revoked
  revalidation keeps it cleared.
