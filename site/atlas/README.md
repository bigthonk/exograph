# Exograph Atlas

Open [Atlas](index.html) directly from the checkout. Search for SQLite, choose a
merge and follow a file back to an earlier change. Scrub the timeline to see
what had already landed when that decision was made.

[The snapshot](../history.js) covers 948 merges on the first-parent history of
[Exograph through e4bbdf52](https://github.com/bigthonk/exograph/commits/e4bbdf52/).
Each edge connects two changes to the same file. A shared path is evidence of
overlap. It cannot establish what an author knew. The replay runs locally
without a vault, model or network connection.

## Check from the repository root

With the [UI browser dependencies](../../ui/e2e/README.md) installed, run

```sh
node --test site/atlas/*.test.mjs
```

The checks cover chronology, named file links, search, keyboard navigation,
small screens, script failures and cold transfer size. When updating the
snapshot, review the public merge titles and paths before publishing.
