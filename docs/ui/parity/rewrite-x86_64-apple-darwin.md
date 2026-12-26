# UI parity: rewrite-x86_64-apple-darwin

**Not passed.** 281 of 286 checks passed, 5 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --binary <path>` |
| Revision | `8f98e09245db7552a2be5c3d8576f72434e62238` (read from the binary) |
| Journeys from | `8f98e09245db7552a2be5c3d8576f72434e62238` |
| Versions | exograph 0.2.0, Node 24.24.0, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 5 of 5 | 5 of 5 | — |
| graph | 44 of 45 | 47 of 48 | — |
| search | 31 of 31 | 30 of 30 | — |
| review | 8 of 8 | 8 of 8 | — |
| editing | 14 of 14 | 12 of 12 | 2 of 2 |
| attribution | 28 of 28 | 27 of 27 | 1 of 1 |
| live activity | 22 of 22 | 29 of 29 | — |
| keyboard | 38 of 38 | 35 of 35 | — |
| access | 15 of 15 | 17 of 17 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 2 of 2 | 1 of 1 |
| accessibility | 44 of 44 | 42 of 42 | — |
| performance | 8 of 10 | 7 of 10 | — |

A check can count in several areas.

## Failed

- **local, hosted** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › pans and zooms with a p95 frame of at most 16.7ms (failed: `failed`)
- **local, hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › palette open: the chord to the focused input within 50 ms (failed: `failed`)
- **hosted** ui/e2e/budgets.e2e.ts: performance budgets (spec 12) › local interactions: select, facet toggle and drawer reach the next paint within 100 ms (failed: `failed`)

## Journeys nobody has written

- **review**: A drift item whose `code://` anchor resolves and no longer matches the code. (One that does not resolve has a journey.) Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
