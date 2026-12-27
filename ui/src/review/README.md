# Review: checking and resuming correction impact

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
5. Choose **Load more links** to resume checking later pages; items you previously marked
   on those pages restore once loaded if their revisions still match.
6. Choose **Mark unresolved** on a row to unmark it, or **Clear progress** to remove your
   saved marks for this correction in this browser.

## What reopens or stays unresolved

- **Changed dependents reopen automatically.** Progress is keyed by the dependent note's
  revision (checksum) as well as project (vault), caller, and correction. If a dependent
  changes, it returns to unresolved with a **Reopened · changed** badge until you inspect
  and mark the new revision.
- **Replacement corrections start fresh.** If the correction is later superseded by a
  newer correction, the panel warns that the correction was replaced and links to the
  replacement (when readable). Progress from the earlier correction never carries over.
- **Unread pages and incomplete paths stay visibly unresolved.** Unread pages, the
  4-page / 50-edge / 3-hop search bounds, cut edges, missing intermediates, shortened
  source notes, and mid-pagination note changes always keep the check visibly incomplete,
  even when every currently loaded dependent is marked inspected.
- **Missing data is distinct from a negative result.** Unavailable `links` data shows an
  error with **Try again**; an unreadable or unverified correction shows a verification
  notice without querying links; incomplete pages never report `"No matching links found"`.
  Only a complete walk with no matching edges reports a negative result.

## Privacy, access boundaries and limits

- **Personal and local to this browser.** Progress is stored only in `localStorage` under
  `exograph.review.impact` (with an in-page fallback if browser storage is blocked). It
  never calls `note_append` or any write endpoint and leaves graph decisions untouched.
- **No note text is stored.** Storage holds only caller identity metadata, project
  (vault), note paths, line identifiers (or line ranges) and SHA-256 note checksums. Note
  bodies, titles and auth tokens are never written to storage.
- **Per-caller and per-project isolation.** Different signed-in callers (actor, delegation
  chain, mode or trust) and different vaults keep separate progress. Unreadable vaults and
  cut or unreadable replacement pointers are never queried or displayed.
- **Browser-scoped limits.** Progress does not sync across browsers, devices or different
  origins/ports, and clearing browser storage removes it. Anyone with access to the same
  browser profile can inspect `localStorage` references until cleared. Stored entries are
  bounded (up to 100 corrections per caller and 250 dependents per correction, oldest
  evicted first). Server pagination cursors are not reused across restarts, so resuming a
  multi-page review reloads from page one before advancing with **Load more links**.
