# Atlas on another screen (#701)

**display-1.** Can I leave a fictional project on a second screen without
revealing its shape or hearing anything, choose my private graph and its sounds
for a while, then cover it and return to the same Atlas view by keyboard?

- Open Display and sound. Only the example can be saved as wallpaper.
  Confirming a size ring for a complete vault shows just a range and synthetic
  links. An unreadable vault cannot change that picture.
- Switch from the example to the private graph. Only a deliberate press enables
  audio. One search has one cue. A replay or an inaccessible note has none.
- Lose and regain the stream, cover the picture, uncover it, then press Escape.
  The example returns before the original Atlas does. Motion stops while hidden
  and respects reduced motion.

From `ui/`, run `npm test -- src/atlas/presentation`. With `EXOGRAPH_BIN` set
to the portable binary built with this UI, run
`node src/atlas/presentation/check.mjs` in Node 24 with Playwright Chromium.
Before integration, the first test stopped at the missing Display and sound button.
