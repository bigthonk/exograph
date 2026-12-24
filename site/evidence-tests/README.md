# Homepage evidence tests

From the repository root, with the [browser test setup](../../ui/e2e/README.md) of `ui/`:

```sh
node --test site/evidence-tests/*.test.mjs
```

`homepage.test.mjs` follows "real output" and `#markdown` in Chromium. Set
`SITE_URL=https://exograph.ai/` to ask the published page the same.

`installer.test.mjs` runs the check that the page gives for the installer. It downloads and
installs nothing. `v0.1.0/` holds the two files as published with
[v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0), byte for byte: do not
edit them. Nothing in this folder is a page.
