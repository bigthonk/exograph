# UI parity: rewrite-aarch64-apple-darwin

**Not passed.** 277 of 286 checks passed, 9 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --binary <path>` |
| Revision | `8f98e09245db7552a2be5c3d8576f72434e62238` (read from the binary) |
| Journeys from | `8f98e09245db7552a2be5c3d8576f72434e62238` |
| Versions | exograph 0.2.0, Node 24.24.0, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 5 of 5 | 5 of 5 | — |
| graph | 43 of 45 | 47 of 48 | — |
| search | 31 of 31 | 30 of 30 | — |
| review | 8 of 8 | 8 of 8 | — |
| editing | 14 of 14 | 11 of 12 | 2 of 2 |
| attribution | 28 of 28 | 27 of 27 | 1 of 1 |
| live activity | 21 of 22 | 29 of 29 | — |
| keyboard | 36 of 38 | 35 of 35 | — |
| access | 15 of 15 | 17 of 17 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 2 of 2 | 1 of 1 |
| accessibility | 42 of 44 | 42 of 42 | — |
| performance | 7 of 10 | 7 of 10 | — |

A check can count in several areas.

## Failed

- **local, hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › pans and zooms with a p95 frame of at most 16.7ms (failed: `failed`)
- **local, hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › palette open: the chord to the focused input within 50 ms (failed: `failed`)
- **local, hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › local interactions: select, facet toggle and drawer reach the next paint within 100 ms (failed: `failed`)
- **local** ui/e2e/first-five-minutes/first-five-minutes.e2e.ts: the Atlas of a new memory on a phone › by keyboard alone, the first note takes the place of the steps, with no reload (failed: `failed`)
- **hosted** ui/e2e/first-memory.e2e.ts: quick capture: Cancel writes nothing, and a stale edit keeps the draft beside what changed (failed: `failed`)
- **local** ui/e2e/journeys.e2e.ts: an empty root › by keyboard alone, from the first screen to Setup and back, at 390px (failed: `failed`)

## Journeys nobody has written

- **review**: A drift item whose `code://` anchor resolves and no longer matches the code. (One that does not resolve has a journey.) Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
