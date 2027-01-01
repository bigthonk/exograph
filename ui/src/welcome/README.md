# Welcome and disposable sample walkthrough

`ui/src/welcome/` greets a first-time user on an empty root and offers an optional
correction walkthrough in a local reconstruction of the [Exograph 0.2.0 release](https://github.com/bigthonk/exograph/releases/tag/v0.2.0) so a reader can see why
decision relationships matter without granting access to personal history.
The sample draws on the [tagged manifest](https://github.com/bigthonk/exograph/blob/v0.2.0/Cargo.toml)
and the [move to the root](https://github.com/bigthonk/exograph/pull/1555).
The notes and test plan are illustrative.

## Use from the existing workflow

1. **On a fresh, empty root**, open the UI as usual (`/` redirects to `/atlas`). Once the
   server confirms there are no readable notes, sources, unreadable files or repositories,
   `Welcome` opens automatically. Choose **Try the sample** to open the **Sample memory**
   walkthrough dialog, or choose **Open Atlas** to go straight to your project.
2. **Walk through a changed decision in three short steps**:
   - **Step 1 — Choose an action**: choose **Use release notes** to record the maintainer’s stated
     correction linked via `supersedes`, or choose **Keep original guess** to see why acting
     on an unverified AI inference leaves dependent work stale.
   - **Step 2 — Follow the correction**: choose **Follow the correction** to see how the
     linked **Release test plan** note (`depends_on`) changes which build the reader tests.
   - **Step 3 — Inspect why the old answer no longer holds**: choose **Compare build evidence** to compare the `supersedes` link, `Stated` human vs `Inferred` AI
     provenance, source excerpts and the missing-record note.
3. **Switch to an accessible text alternative**: toggle **Text alternative** at any step for
   a linear plain-text summary of the current sample state, relationships and evidence.
   Toggle **Text alternative** again to return to the visual view.
4. **Reset or exit to your current project**: choose **Reset sample** to restart from
   Step 1, **Close** / `Escape` to leave the dialog, or **Exit to current project** /
   **Return to current project** to return to your Atlas.
5. **Reopen in a populated root**: append `walkthrough=1` to the Atlas address — for
   example `/atlas?walkthrough=1`, or `/atlas?vault=eng&note=decisions.md&walkthrough=1`
   to keep your current selection (`walkthroughHref` in `useFirstRun.ts`). Reopening never
   claims the root is empty and returns to your Atlas view with its selection parameters
   and fragment preserved (and `walkthrough=1` removed) when you choose **Return to current
   project**. **Clear the search first**: an address with `q=` (for example
   `/atlas?q=disposable&walkthrough=1`) shows Atlas search results, which stay in front and
   do not open the walkthrough. Choose **Clear search** (or remove `q=` and `facets=` from
   the address), then append `walkthrough=1` to the address of the overview. **Clear
   search** drops `walkthrough=1` from the address, so add it afterwards.

## Loading

The welcome page and the walkthrough come in a chunk of their own (`LazyWelcome.tsx`),
fetched when one of them is first shown. An Atlas that shows neither does not fetch it, and
its own chunk stays within its size budget (`ui/e2e/shell.e2e.ts`). While the chunk loads,
the page says so in place of the Atlas. If it cannot be loaded, the reader sees an error
with **Try again** and the way to the Atlas: **Open Atlas** on a first run, **Return to
current project** under `?walkthrough=1`.

## Isolation and access boundaries

- **Disposable local data only**: all sample text and state live in React state inside
  `Sample.tsx` and `sample-data.ts`. Steps inside the walkthrough (choosing an action,
  following the correction, inspecting evidence, toggling the text alternative, resetting)
  initiate no `/api/*` reads or writes, open no write session, write nothing to
  `localStorage` or `sessionStorage`, and never record sample notes in the command palette’s
  recent items (`ui/src/command/recent.ts`). Leaving the Welcome dialog via **Exit to
  current project** navigates to the Atlas and refreshes the real graph just like **Open
  Atlas**. While reopened over an active Atlas session (`?walkthrough=1`), the underlying
  Atlas view’s own read-only background refreshes or selected-note reads may still run
  independently without receiving any sample data or sending any write.
- **Private history stays separate**: another person’s unreadable vaults or notes never
  appear in the walkthrough, and reopening in a populated root does not trigger extra
  `status` calls or alter the Atlas’s onboarding state.
- **Missing data is distinct from a negative result**:
  - The sample release notes do not report a speed comparison. No measurement means the relative speed remains unknown.
  - On real roots, `useFirstRun.ts` never treats an unavailable, refused (`401`/`403`),
    `not_indexed`, `cut`, failed vault listing, refused selected-note read or
    `as_of`-rejected response as an empty root. Reopening via `?walkthrough=1` waits for a
    ready overview with no overview, vault-listing, selected-note read, retained status or
    date errors, so real server errors and access refusals stay visible and retryable
    instead of being masked by sample data. It waits in the same way for the relations of
    the selected note and the evidence of the selected line (`links`): a refusal of either
    stays in front with its **Try again**.
  - Reopening also waits for what the Atlas has asked and not yet been told: the listing of
    the vault in the address (with or without a note), of the only vault that holds notes
    and of any other vault being listed, the selected note's read and `links`, and the
    count of repositories. The sample first appears once those have succeeded, so a late
    failure among them cannot discard a choice already made in the walkthrough. A request
    that starts after the walkthrough is open (for example the listing of a first note
    saved elsewhere) does not close it; if that request fails, the Atlas shows the failure
    in place of the walkthrough, and reopening after **Try again** starts at Step 1.

## Limitations

- The walkthrough demonstrates the Exograph build history with fixed sample lines
  and sources. It does not inspect, validate or modify your real vaults, MCP clients or
  permissions.
- Reopening with `?walkthrough=1` requires a signed-in, reachable Atlas overview with no
  active overview, vault-listing, selected-note read, relation, evidence, status or date
  errors, and nothing of those still on its way; when the server is unreachable or refuses
  access, the real sign-in or error state stays in front.
- `?walkthrough=1` applies to the Atlas overview and selection view only. It is not
  supported on Atlas search results (`?q=...`): clear the search first, as in step 5.
- Demonstration state is discarded whenever you reset, close the dialog or leave the page.
- **Try again** after a failed load asks the browser for the chunk once more. A browser
  that keeps a failed module fetch for the lifetime of the page needs a reload instead; the
  way to the Atlas works either way.
- No model calls or write calls are made during the walkthrough; interactions inside the
  walkthrough initiate no network requests, though exiting the Welcome dialog via **Exit to
  current project** refreshes the Atlas graph and the mounted Atlas session underneath
  `?walkthrough=1` may still perform its own read-only background refresh.

## Verification

From `ui/`:

```sh
npm test -- src/welcome/
npm run check
```

With a built binary (`ui/scripts/check-web.sh` or `EXOGRAPH_BIN`, Node 22.12+):

```sh
npm run e2e -- welcome.e2e.ts
EXOGRAPH_BIN="$PWD/../target/portable/debug/exograph" node --experimental-strip-types src/welcome/check-walkthrough.mjs
```
