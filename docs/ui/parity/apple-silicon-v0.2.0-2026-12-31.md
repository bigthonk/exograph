# UI parity: rewrite-aarch64-apple-darwin

**Not passed.** 275 of 286 checks passed, 11 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --binary <path>` |
| Revision | `8f98e09245db7552a2be5c3d8576f72434e62238` (read from the binary) |
| Journeys from | `8f98e09245db7552a2be5c3d8576f72434e62238` |
| Versions | exograph 0.2.0, Node 26.13.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 4 of 5 | 4 of 5 | — |
| graph | 45 of 45 | 47 of 48 | — |
| search | 31 of 31 | 29 of 30 | — |
| review | 8 of 8 | 8 of 8 | — |
| editing | 13 of 14 | 11 of 12 | 2 of 2 |
| attribution | 28 of 28 | 27 of 27 | 1 of 1 |
| live activity | 22 of 22 | 29 of 29 | — |
| keyboard | 35 of 38 | 33 of 35 | — |
| access | 15 of 15 | 16 of 17 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 2 of 2 | 1 of 1 |
| accessibility | 40 of 44 | 40 of 42 | — |
| performance | 10 of 10 | 10 of 10 | — |

A check can count in several areas.

## Failed

- **hosted** ui/e2e/atlas-search.e2e.ts: search on the map of one vault › gives the overview back where it was panned and zoomed to (failed: `failed`)
- **local, hosted** ui/e2e/first-memory.e2e.ts: quick capture: Cancel writes nothing, and a stale edit keeps the draft beside what changed (failed: `failed`)
- **local** ui/e2e/journeys.e2e.ts: an empty root › by keyboard alone, from the first screen to Setup and back, at 1280px (failed: `failed`)
- **local** ui/e2e/journeys.e2e.ts: an empty root › by keyboard alone, from the first screen to Setup and back, at 390px (failed: `failed`)
- **local, hosted** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the light theme (failed: `failed`)
- **local** ui/e2e/motion-a11y.e2e.ts: axe-core, WCAG 2.2 AA › every view and overlay passes in the dark theme (failed: `failed`)
- **local, hosted** ui/e2e/welcome.e2e.ts: a clean install opens the welcome screen through the usual sign-in link (failed: `failed`)
- **hosted** ui/e2e/welcome.e2e.ts: first run by keyboard, reset leaves real vaults alone, existing memory opens as usual (failed: `failed`)

## Journeys nobody has written

- **review**: A drift item whose `code://` anchor resolves and no longer matches the code. (One that does not resolve has a journey.) Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
