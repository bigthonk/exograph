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

**shell-2.** I have just installed this and nothing is saved. Does the first screen lead
to Setup, and can I come back?

- By keyboard alone, at 1280px and at 390px: Connect a client, Open Setup, then Back.
- On a shared server the button is not there: Setup connects a local root only.

`journeys.e2e.ts` and `npm test -- src/welcome` cover it. Before the change the first-run
screen did not mention Setup.

**shell-3.** Nothing is saved yet. Can I get from the first screen to a decision of mine,
see why it holds and what it replaced, and find it on the map?

- Add a memory is one press from every view, and Correct a memory is in the palette.
- The earlier line stays on disk as it was. Cancel writes nothing, and gives focus back.
- A stale edit keeps the draft beside what changed, and writes nothing until saved again.

Run `cd ui && npm run e2e -- first-memory.e2e.ts`. Before the change no view, key or
command led to quick capture.
