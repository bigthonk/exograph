# UI parity: rewrite-x86_64-unknown-linux-gnu

**Not passed.** 0 of 99 checks passed, 0 failed, 99 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md).

| | |
|---|---|
| When | 2026-12-23 |
| Command | `npm run parity -- --binary <path>` |
| Binary | given with --binary, 8089512 bytes, SHA-256 `4e7e77761c5bdc4015d9cb3045a70163bd23a5b4f764fa36f4cdccc60523a3c6` |
| Says it is | exograph 0.1.0 |
| Revision | `af076fa1ac896442fe38f4436c57e4b5d6540d77` (read from the binary) |
| Journeys from | `af076fa1ac896442fe38f4436c57e4b5d6540d77` |
| Machine | linux x64; Node v26.15.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 0 of 3 | 0 of 3 | — |
| graph | 0 of 8 | 0 of 8 | — |
| search | 0 of 4 | 0 of 4 | — |
| review | 0 of 5 | 0 of 5 | — |
| editing | 0 of 7 | 0 of 7 | 0 of 2 |
| attribution | 0 of 10 | 0 of 10 | 0 of 1 |
| live activity | 0 of 7 | 0 of 7 | — |
| keyboard | 0 of 11 | 0 of 11 | — |
| access | 0 of 6 | 0 of 6 | 0 of 2 |
| assets | 0 of 3 | 0 of 3 | — |
| disposable index | 0 of 1 | 0 of 1 | 0 of 1 |
| accessibility | 0 of 4 | 0 of 4 | — |
| performance | 0 of 8 | 0 of 8 | — |

A check can count in several areas.

## Problems

- the journeys: Error: exograph ui exited (2): exograph: unknown command "ui" exograph: an MCP-first, code-aware memory engine

## Omitted: the rewrite has no `exograph ui` and no `serve --http --ui` yet.

Tracked in #356, #357, #358, #359, #360, #361, #362, #363. 99 checks:

- **local** ui/e2e/activity.e2e.ts: Agent Activity › lists the AI writes of every readable vault with their lines, and filters them from the URL (not run)
- **hosted** ui/e2e/activity.e2e.ts: Agent Activity › lists the AI writes of every readable vault with their lines, and filters them from the URL (not run)
- **local** ui/e2e/activity.e2e.ts: Agent Activity › bob sees the agent’s write to a vault he reads, and nothing of the one he does not (not run)
- **hosted** ui/e2e/activity.e2e.ts: Agent Activity › bob sees the agent’s write to a vault he reads, and nothing of the one he does not (not run)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › lists every readable vault with its count, and loads the big vault in full (not run)
- **hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › lists every readable vault with its count, and loads the big vault in full (not run)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › pans and zooms with a p95 frame of at most 16.7ms (not run)
- **hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › pans and zooms with a p95 frame of at most 16.7ms (not run)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › every pan and zoom action has a keyboard path, and the tree moves by arrows (not run)
- **hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › every pan and zoom action has a keyboard path, and the tree moves by arrows (not run)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › focuses a note’s neighbourhood, and filters hide notes until none match (not run)
- **hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › focuses a note’s neighbourhood, and filters hide notes until none match (not run)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › the scrubber views the brain as of a date, with writes off, and Now returns (not run)
- **hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › the scrubber views the brain as of a date, with writes off, and Now returns (not run)
- **local** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › palette open: the chord to the focused input within 50 ms (not run)
- **hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › palette open: the chord to the focused input within 50 ms (not run)
- **local** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › search: results painted within 200 ms of the answer (not run)
- **hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › search: results painted within 200 ms of the answer (not run)
- **local** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › scrubber: the atlas redrawn within 300 ms of the as_of answers (not run)
- **hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › scrubber: the atlas redrawn within 300 ms of the as_of answers (not run)
- **local** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › local interactions: select, facet toggle and drawer reach the next paint within 100 ms (not run)
- **hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › local interactions: select, facet toggle and drawer reach the next paint within 100 ms (not run)
- **local** ui/e2e/disposable-index.e2e.ts: deleting the index and rebuilding it loses nothing a person or an agent wrote (not run)
- **hosted** ui/e2e/disposable-index.e2e.ts: deleting the index and rebuilding it loses nothing a person or an agent wrote (not run)
- **local** ui/e2e/keyboard.e2e.ts: keyboard only › the skip link is the first stop and lands on the content (not run)
- **hosted** ui/e2e/keyboard.e2e.ts: keyboard only › the skip link is the first stop and lands on the content (not run)
- **local** ui/e2e/keyboard.e2e.ts: keyboard only › g then a letter reaches every view and focuses its heading (Search: its field) (not run)
- **hosted** ui/e2e/keyboard.e2e.ts: keyboard only › g then a letter reaches every view and focuses its heading (Search: its field) (not run)
- **local** ui/e2e/keyboard.e2e.ts: keyboard only › Cmd+K opens the palette over a text field, runs a command, and Escape restores focus (not run)
- **hosted** ui/e2e/keyboard.e2e.ts: keyboard only › Cmd+K opens the palette over a text field, runs a command, and Escape restores focus (not run)
- **local** ui/e2e/keyboard.e2e.ts: keyboard only › ? opens the keyboard map; its switch turns single-key shortcuts off and on (not run)
- **hosted** ui/e2e/keyboard.e2e.ts: keyboard only › ? opens the keyboard map; its switch turns single-key shortcuts off and on (not run)
- **local** ui/e2e/keyboard.e2e.ts: keyboard only › every Tab stop in the frame and on each view shows the 2px focus ring (not run)
- **hosted** ui/e2e/keyboard.e2e.ts: keyboard only › every Tab stop in the frame and on each view shows the 2px focus ring (not run)
- **local** ui/e2e/live.e2e.ts: live agent activity › a stdio agent’s calls show in the trace drawer within 500ms (not run)
- **hosted** ui/e2e/live.e2e.ts: live agent activity › a stdio agent’s calls show in the trace drawer within 500ms (not run)
- **local** ui/e2e/live.e2e.ts: live agent activity › an HTTP agent’s calls show in the trace drawer within 500ms (not run)
- **hosted** ui/e2e/live.e2e.ts: live agent activity › an HTTP agent’s calls show in the trace drawer within 500ms (not run)
- **local** ui/e2e/live.e2e.ts: live agent activity › an agent’s calls through /api always show; the viewer’s own only when asked for (not run)
- **hosted** ui/e2e/live.e2e.ts: live agent activity › an agent’s calls through /api always show; the viewer’s own only when asked for (not run)
- **local** ui/e2e/live.e2e.ts: live agent activity › watching does not slow MCP calls, over stdio or HTTP (not run)
- **hosted** ui/e2e/live.e2e.ts: live agent activity › watching does not slow MCP calls, over stdio or HTTP (not run)
- **local** ui/e2e/live.e2e.ts: live agent activity › the atlas fires live: the Live firing toggle, l, lights the notes an agent touches (not run)
- **hosted** ui/e2e/live.e2e.ts: live agent activity › the atlas fires live: the Live firing toggle, l, lights the notes an agent touches (not run)
- **local** ui/e2e/live.e2e.ts: evidence trails › a write on the atlas runs trails back to its evidence, looked up as the viewer (not run)
- **hosted** ui/e2e/live.e2e.ts: evidence trails › a write on the atlas runs trails back to its evidence, looked up as the viewer (not run)
- **local** ui/e2e/motion-a11y.e2e.ts: reduced motion › the system setting sets every duration to 0 and nothing on any view moves (not run)
- **hosted** ui/e2e/motion-a11y.e2e.ts: reduced motion › the system setting sets every duration to 0 and nothing on any view moves (not run)
- **local** ui/e2e/motion-a11y.e2e.ts: reduced motion › the Motion switch reduces motion when the system does not, and is remembered (not run)
- **hosted** ui/e2e/motion-a11y.e2e.ts: reduced motion › the Motion switch reduces motion when the system does not, and is remembered (not run)
- **local** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the light theme (not run)
- **hosted** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the light theme (not run)
- **local** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the dark theme (not run)
- **hosted** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the dark theme (not run)
- **local** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › in the page and in every /api/* answer the page receives, while alice’s agent works (not run)
- **hosted** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › in the page and in every /api/* answer the page receives, while alice’s agent works (not run)
- **local** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › in the /api/events stream, while alice’s stream carries her agent’s calls (not run)
- **hosted** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › in the /api/events stream, while alice’s stream carries her agent’s calls (not run)
- **local** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › /api/* answers bob exactly what MCP answers him, and a hidden vault is a missing one (not run)
- **hosted** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › /api/* answers bob exactly what MCP answers him, and a hidden vault is a missing one (not run)
- **local** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › hosted: bob signs in with his own credential and is shown only his vaults (not run)
- **hosted** ui/e2e/permissions.e2e.ts: a person who cannot read a vault sees nothing of it › hosted: bob signs in with his own credential and is shown only his vaults (not run)
- **local** ui/e2e/review-compose.e2e.ts: Review triage › lists defects and unreviewed inferences of readable vaults, by queue, with j/k and Enter (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: Review triage › lists defects and unreviewed inferences of readable vaults, by queue, with j/k and Enter (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › Supersede on an AI #inferred line appends one #stated [supersedes] line under alice (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › Supersede on an AI #inferred line appends one #stated [supersedes] line under alice (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › Correct on a line with no provenance tag, with an unsourced marker, by keyboard (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › Correct on a line with no provenance tag, with an unsourced marker, by keyboard (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › Endorse on an AI #hunch line appends a #stated [endorsed] line (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › Endorse on an AI #hunch line appends a #stated [endorsed] line (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › Dismiss on an AI #inferred line appends a #stated [endorsed] line that records it (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › Dismiss on an AI #inferred line appends a #stated [endorsed] line that records it (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › New observation from the Inspector, by keyboard: one #stated line on disk under alice (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › New observation from the Inspector, by keyboard: one #stated line on disk under alice (not run)
- **local** ui/e2e/review-compose.e2e.ts: human writes from the browser › New note from the palette, by keyboard: a note made on disk under alice, opened on its line (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: human writes from the browser › New note from the palette, by keyboard: a note made on disk under alice, opened on its line (not run)
- **local** ui/e2e/review-compose.e2e.ts: the write rule on the server › refuses a write the UI must never make: another provenance, or an agent (not run)
- **hosted** ui/e2e/review-compose.e2e.ts: the write rule on the server › refuses a write the UI must never make: another provenance, or an agent (not run)
- **local** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Cmd+K finds a note line as it is typed, and Enter opens it in the Inspector (not run)
- **hosted** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Cmd+K finds a note line as it is typed, and Enter opens it in the Inspector (not run)
- **local** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Search lists hits with provenance, filters by prov:inferred, and Enter opens the hit (not run)
- **hosted** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Search lists hits with provenance, filters by prov:inferred, and Enter opens the hit (not run)
- **local** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Search facets narrow the server’s hits: by agent, by kind, by vault, to defects (not run)
- **hosted** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › Search facets narrow the server’s hits: by agent, by kind, by vault, to defects (not run)
- **local** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › the Inspector shows the lineage of an AI line: who, for whom, on what evidence, when (not run)
- **hosted** ui/e2e/search-inspect.e2e.ts: Cmd+K, Search and the Inspector › the Inspector shows the lineage of an AI line: who, for whom, on what evidence, when (not run)
- **local** ui/e2e/shell.e2e.ts: the single binary › serves every file of the UI itself, under its policy, and nothing from elsewhere (not run)
- **hosted** ui/e2e/shell.e2e.ts: the single binary › serves every file of the UI itself, under its policy, and nothing from elsewhere (not run)
- **local** ui/e2e/shell.e2e.ts: the single binary › takes the token out of the address bar and keeps it out of local storage (not run)
- **hosted** ui/e2e/shell.e2e.ts: the single binary › takes the token out of the address bar and keeps it out of local storage (not run)
- **local** ui/e2e/shell.e2e.ts: the single binary › without the token a fresh tab gets the sign-in page and no data (not run)
- **hosted** ui/e2e/shell.e2e.ts: the single binary › without the token a fresh tab gets the sign-in page and no data (not run)
- **local** ui/e2e/shell.e2e.ts: the single binary › first load: the shell answers the palette chord within 1.5s, the 1,200-note fit view within 3s (not run)
- **hosted** ui/e2e/shell.e2e.ts: the single binary › first load: the shell answers the palette chord within 1.5s, the 1,200-note fit view within 3s (not run)
- **local** ui/e2e/shell.e2e.ts: the single binary › JavaScript as sent: the shell within 180 KiB and the atlas chunk within 120 KiB, compressed (not run)
- **hosted** ui/e2e/shell.e2e.ts: the single binary › JavaScript as sent: the shell within 180 KiB and the atlas chunk within 120 KiB, compressed (not run)
- **process** tests/ui_acceptance.rs: a_ui_write_and_an_agent_write_survive_deleting_the_index (not run): tests/ui_acceptance.rs does not run the binary it is given (EXOGRAPH_UI_TEST_BIN)
- **process** tests/ui_acceptance.rs: over_every_api_route_a_vault_bob_cannot_read_answers_as_one_that_does_not_exist (not run): tests/ui_acceptance.rs does not run the binary it is given (EXOGRAPH_UI_TEST_BIN)
- **process** tests/ui_acceptance.rs: the_api_refuses_a_write_that_is_not_a_persons_stated_line (not run): tests/ui_acceptance.rs does not run the binary it is given (EXOGRAPH_UI_TEST_BIN)

## Journeys nobody has written

- **editing**: A correction of a note that changed after the composer opened (`stale_checksum`): the page reloads the note, keeps the draft and asks again. Checked by `ui/src/compose/Composer.test.tsx`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item: a line whose `code://` anchor no longer matches the code. Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
