# Graph growth release check

[Issue 703](https://github.com/bigthonk/exograph/issues/703) follows one correction
from an evening's work to the next morning's map. Run
[the two browser journeys](../../ui/e2e/graph-growth.e2e.ts) against the embedded UI.
They use invented vaults, real writes over MCP and a human write through Review.
Both run locally and signed in to a shared server.

## Reproduce

From the repository root with the [web prerequisites](../../CONTRIBUTING.md), use
the portable Rust build and Node 24. The display check imports TypeScript directly.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
host=$(rustc --print host-tuple)
CARGO_PROFILE_DEV_OPT_LEVEL=1 cargo build --locked --manifest-path rattle/rust/Cargo.toml \
  --package exograph --bin exograph --features ui --target "$host" --target-dir target/portable
export EXOGRAPH_BIN="$PWD/target/portable/$host/debug/exograph"
export E2E_STRICT=1 E2E_WORKERS=1
(cd ui && npx playwright test -c e2e/playwright.config.ts graph-growth live-story)
(cd ui && node src/atlas/presentation/check.mjs 10)
```

For the entire web gate run `ui/scripts/check-web.sh` after installing the dependencies.
Keep the [Playwright output](../../ui/e2e/README.md) private. Even a failure log can
hold a sign-in link.

## What to check

Start in a clean browser. Alice opens **Briefing** and marks the evening recap as
seen. Bob has a separate session. Both can see the organisation's release train.
Only Alice can read her vendor notes. The registration of the second agent, the
older decision and the source documents are in `seed` in the journey.

| Production entry | What to look for |
| --- | --- |
| Atlas → Live firing | Alice's assistant adds a notice estimate to the existing shortlist and creates Renewal date with a new relation to Alice vendors. Checker reads the new note and endorses its exact line. The vendor call and the invoice give two origins. The trace session picker shows one read and two appends for the first agent, one read and one append for Checker. |
| Review → Supersede | Alice cites Terms and changes ten days to thirty. The original survives. The author's record identifies the new stated line as human. The agents agreed on the month, a separate claim. |
| Briefing → Watch your brain grow | Advance just the browser by ten hours. The recap counts two new notes, three agent observations including one append to an earlier note, four new connections including the named relation, and two agents. The human correction is outside those agent counts. Under reduced motion the player opens at the end. Home and Right step from before the changes into the first burst. |
| Activity → Knowledge reuse | A recorded read and a linked action each count once. Open **Show handoff**. Inspect the source, go back and inspect the endorsement. Bob's Live trace and transfer list stay empty. His Briefing still shows the shared release train. Check his API answers for private words too. |
| Atlas → Vendor shortlist → Compare | Check the estimate and the replacement side by side. Escape returns focus to Compare. Tab to **Timelapse**, step a day, switch from effective time to **When written down** and read **Every day in words**. |
| Briefing → Rediscover something older | The old procurement decision and the correction both cite Terms. Open the suggested connection and return with Escape. It remains a suggestion. |
| Briefing → Review a week or a year | Switch from the week to the year and choose a public picture. No vault starts selected. Select Alice's vault, choose SVG, approve, inspect and save once. Compare the drawing with the preview and the whole file with the public capture below. |
| Atlas → Display and sound | On 1,200 notes, opt into idle motion. Open the display. The idle layer goes away and an explicitly labelled illustration comes first. Show the private graph, turn on Sound and search. Interrupt the stream, search during the outage and reconnect after the step has aged. Search once more, then mute and search again. Expect a disconnected label, a resumed cursor, four searches and only two oscillators. |

The morning run uses a 390 × 844 viewport, reduced motion and keyboard controls.
Tab to a control in each open panel and check that the panel fits and the centre
of the control is uncovered.
Only the replay keeps the evening's browser state. Activity, history and discovery
each open in a fresh context on the same root. The test watches for requests outside
the UI origin and for writes, counts downloads and compares digests of every vault
file before and after the morning checks.

## Public captures

![Morning totals showing two new notes, three observations, four new connections and two contributors](../../ui/e2e/graph-growth/recap.png)

The journey captures only the totals from the synthetic recap.
The [saved SVG](../../ui/e2e/graph-growth/graph-portrait.svg) is the reviewed light
portrait for the 10–49 note band. Its six dots and six links are an illustration.
They disclose a size range. They do not reproduce the private topology. Review the
entire file before replacing this fixture if the public template changes.

## Measurements and limits

Both journeys passed in local and hosted mode on the portable build. All entries
above were reachable. On Linux in headless Chromium, the
[display check](../../ui/src/atlas/presentation/check.mjs)
measured renderer main-thread task time over ten seconds in each state. Idle motion
used 1.50%, private display at rest 0.35%, reduced motion 0.12%, simulated hidden tab
0.00% and after exit 0.01%. The listener count was 418 before and after 15 cycles.
These are samples on a shared runner. They measure neither GPU use nor system power.
The [live frame check](../../ui/e2e/live-story.e2e.ts) measured 2.60 ms p95 per
draw in both modes during pan and zoom under agent load (208 draws locally, 205
hosted, budget 16.7 ms). The separate benchmark
in [issue 592](https://github.com/bigthonk/exograph/issues/592) is unchanged.

- The night is compressed. The [morning replay](../../ui/src/recap/morning/README.md)
  reconstructs additions from two listings and recorded writes. A new edge has no
  exact creation time. The [timelapse](../../ui/src/timeline/playback/README.md)
  uses today's surviving lines and their dates. Stamps cannot prove when the vault
  first held a line.
- Two recorded origins can still share an unrecorded source. The endorsement
  identifies the cited line. A read alone cannot establish later use.
- The interruption aborts the browser's live fetch. The server stays up. The
  sound probe counts Web Audio oscillators and cannot measure speaker output.
- This journey saves one SVG. Other formats, cancelling and losing access
  during export have [separate checks](../../ui/src/sharing/export/SharePanel.test.tsx).
  A saved copy cannot be recalled.
- The wider release check at `3835acdd9` found a phone layout issue after
  selecting the first note. The footer covered part of the date slider. See
  [issue 812](https://github.com/bigthonk/exograph/issues/812) for the separate
  reproduction and [PR 811](https://github.com/bigthonk/exograph/pull/811) for
  the fix.
