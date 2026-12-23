# UI parity: original-x86_64-unknown-linux-gnu

**Passed.** 144 of 144 checks passed, 0 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --original` |
| Revision | `b1c95e321b4d6fe7abe4c06664d0a4a29121b237` (built from it by this run) |
| Journeys from | `b1c95e321b4d6fe7abe4c06664d0a4a29121b237` |
| Versions | exograph 0.1.0, Node 26.15.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 4 of 4 | 4 of 4 | — |
| graph | 12 of 12 | 12 of 12 | — |
| search | 6 of 6 | 6 of 6 | — |
| review | 6 of 6 | 6 of 6 | — |
| editing | 10 of 10 | 9 of 9 | 2 of 2 |
| attribution | 17 of 17 | 15 of 15 | 1 of 1 |
| live activity | 6 of 6 | 6 of 6 | — |
| keyboard | 21 of 21 | 18 of 18 | — |
| access | 7 of 7 | 8 of 8 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 1 of 1 | 1 of 1 |
| accessibility | 17 of 17 | 15 of 15 | — |
| performance | 8 of 8 | 8 of 8 | — |

A check can count in several areas.

## Journeys nobody has written

- **live activity**: A note that an agent touches lights up on the atlas. The journey to Live firing only turns it on. Checked by `ui/src/atlas/live/pulse.test.ts` and `useLiveFiring.test.ts`.
- **editing**: A correction from Review of a note that changed after the composer opened (quick capture has a journey for it) (`stale_checksum`): the page reloads the note, keeps the draft and asks again. Checked by `ui/src/compose/Composer.test.tsx`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item whose `code://` anchor resolves and no longer matches the code. (One that does not resolve has a journey.) Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
