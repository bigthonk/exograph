# Kestrel Atlas

Open [tests/index.html](tests/index.html) from the checkout. No build, model
or vault is needed. The explorer uses the [fictional Kestrel graph](../../demo/atlas-sample/README.md).
Scout and Relay are simulated clients.

**Which day did Alice choose, why, and what did her second assistant find?**
This adapts the [offline handoff question](../../eval/memory.md) with Kestrel’s
own evidence. Start with the finished graph or choose **Replay**.

1. Choose **Plan**, then **Correction**. Select **Friday** and follow
   **Rollout call** for the evidence. Thursday is still there as history.
2. Choose **Handoff** to see what Relay found in a new session. **Growth**
   adds the launch-week note. Select **Week** to see the links to trail reports
   and the first screen. Relay’s store text is an inference.
3. Tap a point or use Tab and Enter. Escape or **Back to atlas** restores
   the starting point, pan and zoom. Select the percentage to fit the map.
   **Reset** stops playback and returns to the finished graph.

**Install Exograph** leads to the homepage’s install section. **Try the
original demo** opens the separate [correction replay](../demo/index.html).
The [Pages export](../../docs/launch/pages.md) skips this preview under
`tests/`. For the homepage integration in #767, mount the four files
`index.html`, `atlas.css`, `atlas.js` and `kestrel.js` together, adjust the
relative links to the site root for the chosen route, and update discovery.
Keep screenshots and the preflight manifest out of the export.

## Check from the repository root

Use Node 22.12 or newer and Python 3.9 or newer. The browser tests run
from disk and on a temporary loopback server that serves only six assets.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
ATLAS_CAPTURE=1 node --test site/atlas/*.test.mjs
python3 scripts/launch-privacy/preflight.py check site/atlas/tests/manifest.json target/atlas
```

The tests validate the export, compare its exact bytes with the classic
script, and check the nine events and all 29 neighbourhoods. To regenerate
the script after a [verified seed change](../../demo/atlas-sample/README.md#check-it),
run this and repeat the checks.

```sh
(printf 'const kestrel = ' && cat demo/atlas-sample/graph.json) > site/atlas/tests/kestrel.js
```

The cold-load tests report Chromium’s navigation and resource `transferSize`
sum (uncompressed HTTP, estimated header cost). Each time runs from a
scripted click to the second animation frame with reduced motion. These
single local measurements vary with load. Capture writes the six assets,
the source graph and full-page PNGs at 390 and 1280 pixels to `target/atlas/`.
Without a human review, preflight status 3 means the automated checks
passed and the screenshots and icon still need a person. Follow the
[privacy checklist](../../scripts/launch-privacy/README.md) with a private
word list and human review before publication.
