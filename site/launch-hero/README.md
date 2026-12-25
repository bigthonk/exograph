# Atlas homepage preview

Open [tests/preview.html](tests/preview.html) from disk. Keep it inside the
checkout so the shared styles, demo and install links resolve. The graph
illustrates the [fictional replay](../../demo/memory/replay-v1.json). With
JavaScript off, **Read the example** leads to the static account. **Early
access** jumps to local information only. There is no form or signup service.

From the repository root with Node 22.12 or newer, run

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
node --test site/launch-hero/hero.test.mjs
```

The browser tests run offline at 390, 768 and 1280 px. The export check
reads the committed tree. Pages skips this README, the test and everything
in `tests/`, including the preview.

## Mount point for integration

The marked `section.launch-hero` in the preview is the fragment. It would
replace `main#main > section.hero` in [the homepage](../index.html). Keep
`#promise`, load `hero.css` after `style.css`, and move the stylesheet and
poster into the public export only at integration. Rebase the image and
links for that page (`demo/index.html`, `#install`, `#file`). The
`[data-poster]` slot takes a still image with dimensions and alt text.
Keep any heavier media behind an explicit play action.

Carry the preview header’s pre-alpha label into the homepage and link it
to `#limits`. List the public stylesheet’s shared steps in the
[design inventory](../design/README.md#who-uses-what).

When integrating, retain the existing `.example` elsewhere or update
`copy.js`, which expects it. Revisit the homepage layout and story checks
with that change. The current homepage stays intact.
