# One app, one thread (#387)

**shell-1.** I found a line. Can I see where it sits on the map, look at something else,
and come back to the same line without searching for it again?

- By pointer, from the sidebar, then back through every step with the browser's Back.
- By keyboard alone, from the first page: the palette, `g` chords and Enter.
- On a 390px display, where the tab of the view shown must be in sight.

Run `cd ui && npm run e2e -- journeys.e2e.ts` for the real server over the suite's
invented vaults, and `npm test -- src/app` for the variants. Before the change all three
journeys failed: the Atlas and the Inspector opened empty from the sidebar and the
chords, and at 390px the Status tab stayed out of sight.
