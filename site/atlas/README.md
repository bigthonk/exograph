# Kestrel Atlas preview

Open [tests/index.html](tests/index.html) straight from a checkout. Keep
`site/style.css` and `site/favicon.svg` in place. The [Pages export](../../docs/launch/pages.md)
skips `tests/`, so this preview can be reviewed offline before the production
links and seed are integrated.

**Which day did Alice choose, and does the checklist explain why?**
This adapts the [offline handoff question](../../eval/memory.md) with a fictional
project name. The preview starts after the correction. Replay adds Scout’s
inference, then Alice’s update. Pause or choose a moment to inspect it.
Select a point by touch or Tab and Enter, then follow any neighbour.
Escape or **Back to atlas** returns to the original point and zoom.
Use the + and − buttons to zoom, scroll to pan and select the percentage to fit.
The system’s reduced-motion setting skips the flights.

[The local fixture](tests/kestrel.js) groups each event’s new nodes in
`nodeIds`. A link appears once both ends exist. The page adapts the
[portable Atlas’s neighbourhood layout](../../ui/src/atlas/SelectionGraph.tsx)
and [zoom step](../../ui/src/atlas/camera.ts) to HTML buttons over SVG paths.
It needs no React bundle, server or network.

## Check from the repository root

With Node 22.12 or newer, prepare the existing [browser tools](../../ui/e2e/README.md)
once. The tests themselves run offline.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
node --test site/atlas/browser.test.mjs
```

At `864a426cc` the new tests failed to open the missing page. They compare
the dates and excerpts with the [public sample](../../demo/memory/replay-v1.json),
exercise the graph at 320, 390, 768 and 1280 pixels, and check the replay,
reduced motion and fallback text.
