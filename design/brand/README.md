# Exograph identity proposals

**Owner decision pending.** Open [index.html](index.html) from a checkout and switch
between A and B. The same choice appears at favicon size, on a sample landing page,
over the Atlas sidebar and in the social card. Everything renders locally.
Approving this kit for review leaves the app, site and GitHub settings unchanged.

| A · Index | B · Orbit |
| --- | --- |
| [![Index social card](social-index.png)](social-index.png) | [![Orbit social card](social-orbit.png)](social-orbit.png) |
| Three lines of a note form an E. A dot takes the place of the end of the middle line. | Two arcs surround one note, like the islands on the Atlas. The open corners echo the cuts in the lettering. |

I recommend **Index**. The E connects the icon to the name when it stands alone in a
tab. Indigo already identifies Exograph in the sidebar. Orbit puts the map first,
but its teal also signals live activity in the app.

## Handoff after selection

- For the [website (#367)](https://github.com/bigthonk/exograph/issues/367), use
  `index-light.svg` or `orbit-light.svg` on white and the matching `-dark.svg` on
  dark surfaces. Pair it with `wordmark-light.svg` or `wordmark-dark.svg` respectively.
  At a mark height of 1 em, leave a 0.35 em gap and set the wordmark 4.7 em wide.
  Use the mark alone at 16–20 px. Give the pair one accessible name, “Exograph”.
- For the website and [GitHub (#369)](https://github.com/bigthonk/exograph/issues/369),
  use the corresponding `social-index.png` or `social-orbit.png` (1280 × 640).
  Suggested alt text is “Exograph — shared memory for people and AI assistants.
  A line connects notes across a contour map.” The map is an illustration.
  The [unmodified Atlas screenshot](atlas.png) is available separately.

## Palette and legibility

Colours come from the [UI tokens](../../ui/src/theme/tokens.css). Ratios below use
the [UI contrast calculation](../../ui/src/theme/tokens.test.ts) on solid fills.
The targets are 4.5:1 for text and 3:1 for meaningful graphics.

| Use | Light on `--surface` #ffffff | Dark on `--surface` #12151b | Card on `--bg` #0b0d11 |
| --- | --- | --- | --- |
| Wordmark and primary text · `--fg` | #12141a · 18.41 | #eef0f4 · 16.02 | #eef0f4 · 17.04 |
| Index · `--accent` | #4338ca · 7.90 | #a5a7ff · 8.33 | #a5a7ff · 8.86 |
| Orbit · `--firing` | #0b6e7a · 5.96 | #4fd0dc · 9.91 | #4fd0dc · 10.55 |
| Secondary text · `--fg-muted` | #3f4754 · 9.37 | — | #c2c8d4 · 11.58 |

Checked both themes in Chromium at 100% and 1× pixel density. At 16 px the
three Index bars have a clear pixel row between them and the 4 px dot stays
separate. Orbit retains a 6 px centre and two distinct arcs. Inspect the 16,
24 and 32 px samples in the first row and the wordmark on the sidebar.
The fine contours on the card are decorative.

## Editable sources and rights

The marks, hand-drawn wordmark paths, [contours](terrain.svg), HTML, CSS and
exports are original contributions under the repository’s [Apache-2.0
licence](../../LICENSE). The screenshot shows this project’s UI and synthetic
[test vaults](../../ui/e2e/support/vaults.ts). No stock artwork or font files
are bundled. Supporting copy uses system fonts, so line metrics can vary.
The licence grants no general trademark rights (section 6).

The social layout is the `.social` section of [index.html](index.html).
To regenerate both PNGs with the UI’s existing toolchain, run from the repo root
with Node 22.12 or newer and Chromium for Playwright installed.

```sh
(cd ui && npm ci && npx playwright install chromium)
node design/brand/export.mjs
```

The [Atlas capture](atlas.png) comes from revision `58a25c57b`. To repeat it,
build with `(cd ui && npm run build)` and `cargo build --locked --features ui`.
Use [the existing end-to-end helpers](../../ui/e2e/support/exograph.ts) to create
`makeFixtureRoot('brand', { atlasNotes: 72 })`, start the UI as `person:alice`
and visit `server.link('/atlas?vault=team%2Fplatform')` in dark mode at
1360 × 820 with reduced motion. Wait for 77 notes to load and capture the
viewport. Only the HTML preview places a logo over the header.
