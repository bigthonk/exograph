# Checkpoints of saved views

- Date: 2026-12-26
- Decided by: the pull request for issue #888 ("Show what changed since I last checked a
  decision set"); open to review there
- Status: in effect from that merge; adds to `2026-12-23-saved-views.md`

## Decision

1. **A checkpoint is explicit.** Only the person's button sets or moves it. There is no
   automatic mark, and no reading in the background.
2. **It is kept in the browser**, one entry of `localStorage` for each bookmark, as a time
   and digests salted with the bookmark's own reference. It names nothing. The price is that
   an entry that is gone can only be counted.
3. **It is compared by line id, not by date.** A correction written later with an earlier
   date is new, because the checkpoint does not have it.
4. **A reading that is not whole sets no checkpoint** and never says "nothing changed", and
   what it did not reach is not called removed. A vault out of reach is told apart from a
   note that is gone.
5. **The root is recognised by its lines.** The session names no root, and this change adds
   nothing to the contract. A check that meets no line of the checkpoint, with the same
   write, claims nothing new and nothing removed. An empty view sets no checkpoint, since
   there would be nothing to meet. When no write is recorded for any line of the checkpoint,
   place and words have to do, and the panel says that this is weaker. An id of the root in
   `GET /api/session` would settle it, and needs a change of the contract.
