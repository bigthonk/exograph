# UI parity: original-x86_64-unknown-linux-gnu

**Passed.** 130 of 130 checks passed, 0 failed, 0 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --original` |
| Revision | `0ec6aff81c0fb2f7ead0e7e049782607934c18b1` (built from it by this run) |
| Journeys from | `0ec6aff81c0fb2f7ead0e7e049782607934c18b1` |
| Versions | exograph 0.1.0, Node 26.15.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 4 of 4 | 4 of 4 | — |
| graph | 10 of 10 | 10 of 10 | — |
| search | 6 of 6 | 6 of 6 | — |
| review | 5 of 5 | 5 of 5 | — |
| editing | 7 of 7 | 7 of 7 | 2 of 2 |
| attribution | 15 of 15 | 14 of 14 | 1 of 1 |
| live activity | 6 of 6 | 6 of 6 | — |
| keyboard | 20 of 20 | 17 of 17 | — |
| access | 7 of 7 | 7 of 7 | 2 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 1 of 1 | 1 of 1 |
| accessibility | 13 of 13 | 10 of 10 | — |
| performance | 8 of 8 | 8 of 8 | — |

A check can count in several areas.

## Journeys nobody has written

- **live activity**: A note that an agent touches lights up on the atlas. The journey to Live firing only turns it on. Checked by `ui/src/atlas/live/pulse.test.ts` and `useLiveFiring.test.ts`.
- **editing**: A correction of a note that changed after the composer opened (`stale_checksum`): the page reloads the note, keeps the draft and asks again. Checked by `ui/src/compose/Composer.test.tsx`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item: a line whose `code://` anchor no longer matches the code. Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
