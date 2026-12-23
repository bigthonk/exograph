# UI parity: original-x86_64-unknown-linux-gnu

**Not passed.** 125 of 128 checks passed, 0 failed, 3 omitted. Written by `ui/scripts/parity.mjs` (docs/ui/PARITY.md).

| | |
|---|---|
| When | 2026-12-23 |
| Command | `npm run parity -- --original` |
| Binary | built by this run, 46289832 bytes, SHA-256 `86ff9487dcc3a9ed7d3346fb79128fe3127a8d1efaff566ff42fbabdbe06c8f1` |
| Says it is | exograph 0.1.0 |
| Revision | `1070e7a359f589687e8a2667f091a322bb9bcdd7` (built from it by this run) |
| Journeys from | `1070e7a359f589687e8a2667f091a322bb9bcdd7` |
| Machine | linux x64; Node v26.15.1, Playwright 1.66.1 |

| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |
|---|---|---|---|
| sign-in | 4 of 4 | 4 of 4 | — |
| graph | 11 of 11 | 11 of 11 | — |
| search | 6 of 6 | 6 of 6 | — |
| review | 5 of 5 | 5 of 5 | — |
| editing | 7 of 7 | 7 of 7 | 0 of 2 |
| attribution | 15 of 15 | 14 of 14 | 0 of 1 |
| live activity | 7 of 7 | 7 of 7 | — |
| keyboard | 17 of 17 | 16 of 16 | — |
| access | 7 of 7 | 7 of 7 | 0 of 2 |
| assets | 3 of 3 | 3 of 3 | — |
| disposable index | 1 of 1 | 1 of 1 | 0 of 1 |
| accessibility | 11 of 11 | 10 of 10 | — |
| performance | 8 of 8 | 8 of 8 | — |

A check can count in several areas.

## Omitted: `tests/ui_acceptance.rs` runs only the binary cargo builds, not one it is given.

Tracked in #350. 3 checks:

- **process** tests/ui_acceptance.rs: a_ui_write_and_an_agent_write_survive_deleting_the_index (not run): it does not run only the binary in EXOGRAPH_UI_TEST_BIN
- **process** tests/ui_acceptance.rs: over_every_api_route_a_vault_bob_cannot_read_answers_as_one_that_does_not_exist (not run): it does not run only the binary in EXOGRAPH_UI_TEST_BIN
- **process** tests/ui_acceptance.rs: the_api_refuses_a_write_that_is_not_a_persons_stated_line (not run): it does not run only the binary in EXOGRAPH_UI_TEST_BIN

## Journeys nobody has written

- **editing**: A correction of a note that changed after the composer opened (`stale_checksum`): the page reloads the note, keeps the draft and asks again. Checked by `ui/src/compose/Composer.test.tsx`.
- **live activity**: The event stream is cut and Retry reconnects. Checked by `ui/src/live/live.test.tsx`.
- **review**: A drift item: a line whose `code://` anchor no longer matches the code. Checked by `tests/ui_api_review.rs`.
- **sign-in**: `exograph ui --open` hands the browser a signed-in page. Checked by `tests/ui_api.rs`.
