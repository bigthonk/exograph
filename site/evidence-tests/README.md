# Homepage evidence tests

From the repository root, with the [browser test setup](../../ui/e2e/README.md) of `ui/`:

```sh
node --test site/evidence-tests/*.test.mjs
```

`homepage.test.mjs` follows the Markdown and Benchmarks links in Chromium. Set
`SITE_URL=https://exograph.ai/` to ask the published page the same. To run just the
Back journey at desktop and phone widths with normal and reduced motion, use

```sh
node --test --test-name-pattern='Back reopens' site/evidence-tests/homepage.test.mjs
```

Follow **Benchmarks** in the footer, then **Install Exograph**, then go Back.
The test sets the comparison's `open` property to `false` on the Install entry
to exercise reopening it without scrolling back to the summary first.
Chromium can restore the position of the Install link even when the comparison
opens. The page scrolls to a newly opened comparison once. An already open
comparison keeps the browser's usual history behavior and you can scroll away.
Without JavaScript, open the summary yourself.

The test checks the full caption at the end of the scroll so passing through it
on the way elsewhere cannot count. On failure, compare the caption rectangle with
the viewport and check the fragment, scroll position and disclosure state.
`backScroll` records the offset before Back and the latest scroll end since then.
An `end` of `null` means no scroll end was observed. A missing
rectangle (`null`) means the element was absent. A rectangle outside the viewport
means it was present but off screen. If the whole snapshot is `null`, Chromium
couldn't supply the geometry.
These checks cover Chromium at the tested sizes and cannot reproduce every timing.

`installer.test.mjs` runs the check that the page gives for the installer. It downloads and
installs nothing. `v0.1.0/` holds the two files as published with
[v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0), byte for byte: do not
edit them. Nothing in this folder is a page.
