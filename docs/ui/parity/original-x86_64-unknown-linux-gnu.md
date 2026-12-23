# UI parity: original-x86_64-unknown-linux-gnu

**Not passed.** 125 of 130 checks passed, 2 failed, 3 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md, which explains the codes).

| | |
|---|---|
| Command | `npm run parity -- --original` |
| Revision | `e3b3e093cfd0f5e48acc49fc25998537f7d94b75` (built from it by this run) |
| Journeys from | `e3b3e093cfd0f5e48acc49fc25998537f7d94b75` |
| Versions | exograph 0.1.0, Node 26.15.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 4 of 4 | 4 of 4 | — |
| graph | 8 of 10 | 10 of 10 | — |
| search | 6 of 6 | 6 of 6 | — |
| review | 5 of 5 | 5 of 5 | — |
| editing | 7 of 7 | 7 of 7 | 0 of 2 |
| attribution | 15 of 15 | 14 of 14 | 0 of 1 |
| live activity | 6 of 6 | 6 of 6 | — |
| keyboard | 19 of 20 | 17 of 17 | — |
| access | 7 of 7 | 7 of 7 | 0 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 1 of 1 | 0 of 1 |
| accessibility | 13 of 13 | 10 of 10 | — |
| performance | 7 of 8 | 8 of 8 | — |

A check can count in several areas.

## Failed

- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › pans and zooms with a p95 frame of at most 16.7ms (failed: `failed`)
- **local** ui/e2e/atlas.e2e.ts: the atlas at 1,200 notes › every pan and zoom action has a keyboard path, and the tree moves by arrows (failed: `failed`)

## Omitted: `tests/ui_acceptance.rs` runs only the binary cargo builds, not one it is given.

Tracked in #350. 3 checks:

- **process** tests/ui_acceptance.rs: a_ui_write_and_an_agent_write_survive_deleting_the_index (not run: `other-program`)
- **process** tests/ui_acceptance.rs: over_every_api_route_a_vault_bob_cannot_read_answers_as_one_that_does_not_exist (not run: `other-program`)
- **process** tests/ui_acceptance.rs: the_api_refuses_a_write_that_is_not_a_persons_stated_line (not run: `other-program`)

## Journeys nobody has written

- **live activity**: A note that an agent touches lights up on the atlas. The journey to Live firing only turns it on. Checked by `ui/src/atlas/live/pulse.test.ts` and `useLiveFiring.test.ts`.
- **editing**: A correction of a note that changed after the composer opened (`stale_checksum`): the page reloads the note, keeps the draft and asks again. Checked by `ui/src/compose/Composer.test.tsx`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item: a line whose `code://` anchor no longer matches the code. Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
