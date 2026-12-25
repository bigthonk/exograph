# UI parity: rewrite-x86_64-unknown-linux-musl

**Passed.** 216 of 216 checks passed, 0 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --binary <path>` |
| Revision | `57d5d5685eea0df479f9e1d4ec7f440a34df5cda` (read from the binary) |
| Journeys from | `57d5d5685eea0df479f9e1d4ec7f440a34df5cda` |
| Versions | exograph 0.1.0, Node 24.24.0, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 5 of 5 | 5 of 5 | — |
| graph | 29 of 29 | 29 of 29 | — |
| search | 27 of 27 | 27 of 27 | — |
| review | 7 of 7 | 7 of 7 | — |
| editing | 12 of 12 | 11 of 11 | 2 of 2 |
| attribution | 21 of 21 | 19 of 19 | 1 of 1 |
| live activity | 10 of 10 | 10 of 10 | — |
| keyboard | 30 of 30 | 27 of 27 | — |
| access | 11 of 11 | 12 of 12 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 1 of 1 | 1 of 1 |
| accessibility | 30 of 30 | 28 of 28 | — |
| performance | 9 of 9 | 9 of 9 | — |

A check can count in several areas.

## Journeys nobody has written

- **live activity**: A note that an agent touches lights up on the atlas. The journey to Live firing only turns it on. Checked by `ui/src/atlas/live/pulse.test.ts` and `useLiveFiring.test.ts`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item whose `code://` anchor resolves and no longer matches the code. (One that does not resolve has a journey.) Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
